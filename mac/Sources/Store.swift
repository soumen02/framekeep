import AppKit
import AVFoundation
import Foundation
import UserNotifications

/// Starts the engine if it is not already running, and holds everything the windows show.
@MainActor
final class Store: ObservableObject {
    /// The engine's address on this Mac. PHOTOCLEANER_PORT points a test copy of the app at another engine.
    nonisolated static let base = URL(string: "http://127.0.0.1:\(ProcessInfo.processInfo.environment["PHOTOCLEANER_PORT"] ?? "8765")/")!

    @Published var screen: Screen = .overview
    @Published var summary: Summary?
    @Published var plan: Plan?
    @Published var sitting: Sitting?      // the slice of the library being worked through, if any
    @Published var tray: Tray?
    @Published var link: LinkStatus?
    @Published var decisions: [Int: Decision] = [:]
    @Published var groups: [String: [MediaGroup]] = [:]
    @Published var items: [Asset] = []
    @Published var videoPool: [Asset] = []    // every video on the Videos screen, whatever stretch is picked: its timeline is drawn from these
    @Published var bulkAsk: Bulk?             // many clips waiting for one choice of how to compress them
    private var monthCache: [Int: String] = [:]
    @Published var months: [MonthRow] = []
    @Published var weeks: [MonthRow] = []     // the zoomed-in stretch of the timeline, week by week
    @Published var zoomFrom: String?
    @Published var zoomTo: String?
    @Published var from: String?
    @Published var to: String?
    @Published var sort = "bytes"
    @Published var review: ReviewSession?
    @Published var videoCompare: VideoPair?
    @Published var applying = false
    @Published private(set) var applyStatus: ApplyStatus?
    @Published private(set) var applyStatusUnavailable = false
    private var applyMonitor: Task<Void, Never>?
    private var applyGeneration = 0
    private var notificationPermission: Task<Bool, Never>?
    @Published var problem: String? { didSet { if let problem { Log.problem("alert", problem) } } }
    @Published var starting = true
    @Published var startHint: String?
    @Published var loading = false

    // Review: zoom and pan are shared by both pictures, so the same spot is compared in each.
    @Published var zoomed = false
    @Published var zoomScale: CGFloat = 3
    @Published var pan: CGSize = .zero
    @Published var playing = false
    @Published var frameAt: Int?        // which frame of the clip in front is shown; nil is its poster
    @Published var flipping = false     // the frames are being run through, like a flip book
    @Published var note = ""
    @Published var flash: String?
    @Published var groupCursor = 0
    @Published var hideResolved = false
    /// In the tile grids: leave out what already has a choice. Remembered between launches.
    @Published var hideReviewed = UserDefaults.standard.bool(forKey: "hideReviewed") {
        didSet { UserDefaults.standard.set(hideReviewed, forKey: "hideReviewed") }
    }
    @Published var listTotal = 0   // how many the grid would hold with nothing hidden
    @Published var albumFor: [Int]?
    @Published var detailsFor: Asset?         // the item whose details are being shown
    @Published var onlyEdited = false       // the Videos screen is showing just the flagged clips
    var flagKind = "edited"                 // which of them: every flagged kind, or "cropped" for the Camera's own crops
    @Published var overrideAsk: Override?   // a choice to compress flagged clips, waiting for a yes

    /// Flagged clips (edited in Photos, Cinematic, slow motion, ProRes) are never compressed without being asked about.
    struct Override {
        var edited: [Asset]     // the flagged clips in what was selected
        var others: [Int]       // the rest of the selection, which needs no question
    }
    let browser = BrowserModel()
    var resume: [String: Int] = [:]
    /// The group whose finishing was the last thing done, so Undo can take you back to it.
    var lastSettled: (key: String, index: Int)?
    weak var activePlayer: AVPlayer?
    private var flashCount = 0
    private var wasConnected: Bool?
    private var lastFill = Date.distantPast
    private var brain: Process?
    private var timer: Timer?
    private var polling = false
    private var chain: Task<Void, Never>?
    private var flipTask: Task<Void, Never>?
    private var monitor: Any?

    // MARK: starting up

    func start() {
        guard monitor == nil else { return }
        browser.store = self
        monitor = NSEvent.addLocalMonitorForEvents(matching: .keyDown) { [weak self] e in
            guard let self, let window = NSApp.keyWindow, window.identifier?.rawValue == "main",
                  window.sheetParent == nil, window.attachedSheet == nil,
                  !(window.firstResponder is NSTextView) else { return e }
            let mods = e.modifierFlags.intersection([.command, .control, .option])
            if !mods.isEmpty, !(mods == .command && ["a", "c"].contains(e.charactersIgnoringModifiers ?? "")) { return e }
            return self.handleKey(e) ? nil : e
        }
        Log.write("app", "started, version \(Bundle.main.object(forInfoDictionaryKey: "CFBundleShortVersionString") ?? "?"), engine at \(Store.base)")
        Task {
            if await (try? get("api/summary", Summary.self)) == nil { launchBrain() }
            // Wait for as long as the engine is still coming up. macOS may first ask whether this app
            // may read the project folder, and the engine cannot start until that is answered.
            for i in 0..<1200 {
                if let s = try? await get("api/summary", Summary.self) {
                    summary = s
                    break
                }
                if i >= 60, brain?.isRunning != true { break }
                if i == 30 { startHint = "Still starting. If macOS is asking whether Photo Cleaner may use files in your Documents folder, choose Allow." }
                try? await Task.sleep(nanoseconds: 500_000_000)
            }
            starting = false
            startHint = nil
            guard summary != nil else {
                problem = "The analysis engine did not start. Run `uv sync` in the project folder and open the app again."
                return
            }
            link = try? await get("api/link", LinkStatus.self)
            if summary?.total_items == 0, link?.enabled == true { screen = .phone }
            if summary?.phone == true {
                applyMonitor = Task {
                    while !Task.isCancelled {
                        await refreshApplyStatus()
                        try? await Task.sleep(for: .seconds(applyStatus?.terminal == false ? 1 : 2))
                    }
                }
            }
            await load()
            playTestKeys()
            timer = Timer.scheduledTimer(withTimeInterval: 2, repeats: true) { [weak self] _ in
                Task { @MainActor in await self?.tick() }
            }
        }
    }

    private func launchBrain() {
        guard let project = Bundle.main.object(forInfoDictionaryKey: "BrainProject") as? String else { return }
        let home = NSHomeDirectory()
        guard let uv = ["\(home)/.local/bin/uv", "/opt/homebrew/bin/uv", "/usr/local/bin/uv"]
            .first(where: { FileManager.default.isExecutableFile(atPath: $0) }) else {
            problem = "The `uv` tool was not found, so the analysis engine cannot start."
            return
        }
        let p = Process()
        p.executableURL = URL(fileURLWithPath: uv)
        p.arguments = ["run", "-q", "photocleaner", "phone", "--no-open"]
        p.currentDirectoryURL = URL(fileURLWithPath: project)
        var env = ProcessInfo.processInfo.environment
        env["PATH"] = "/opt/homebrew/bin:/usr/local/bin:\(home)/.local/bin:" + (env["PATH"] ?? "/usr/bin:/bin")
        p.environment = env
        let out = Log.engineOutput()
        p.standardOutput = out
        p.standardError = out
        do { try p.run() } catch { Log.problem("app", "the engine could not be started: \(error)") }
        Log.write("app", "started the engine")
        brain = p
    }

    func stop() {
        applyMonitor?.cancel()
        brain?.terminate()
    }

    func applyStarted(_ reply: ApplyStatus.Started, automaticBatches: Bool) {
        applyGeneration += 1
        applyStatusUnavailable = false
        applyStatus = ApplyStatus(batch: reply.batch, run_id: reply.run_id, state: "starting",
                                  message: "Starting the approved work…")
        if automaticBatches { Task { _ = await storageNotificationsAllowed() } }
    }

    func dismissApplyReceipt() {
        if applyStatus?.terminal == true {
            applyGeneration += 1
            applyStatus = nil
        }
    }

    private func refreshApplyStatus() async {
        let generation = applyGeneration
        let next = try? await get("api/apply/status", ApplyStatus.self)
        guard generation == applyGeneration, !Task.isCancelled else { return }
        guard let next else {
            if applyStatus != nil, !applyStatusUnavailable { applyStatusUnavailable = true }
            return
        }
        if applyStatusUnavailable { applyStatusUnavailable = false }
        let wasRunning = applyStatus?.terminal == false
        if next.state == "idle" {
            if wasRunning {
                applyStatus = ApplyStatus(state: "failed", message: "The engine no longer reports an active run. Review the Tray before trying again.")
                await load()
            }
            return
        }
        // A status read at launch can be an old receipt. Show receipts for work observed here.
        if next.terminal && !wasRunning { return }
        if applyStatus != next { applyStatus = next }
        if let alert = next.storage_alert, !next.terminal {
            notifyAboutStorage(alert, runID: next.run_id)
        }
        if next.terminal { await load() }
    }

    private func storageNotificationsAllowed() async -> Bool {
        if let notificationPermission { return await notificationPermission.value }
        let request = Task {
            let center = UNUserNotificationCenter.current()
            let settings = await center.notificationSettings()
            switch settings.authorizationStatus {
            case .authorized, .provisional:
                return true
            case .notDetermined:
                return (try? await center.requestAuthorization(options: [.alert, .sound])) == true
            default:
                return false
            }
        }
        notificationPermission = request
        let allowed = await request.value
        notificationPermission = nil
        return allowed
    }

    private func notifyAboutStorage(_ alert: ApplyStatus.StorageAlert, runID: Int?) {
        let key = "applyStorageAlerts." + Store.base.absoluteString
        let run = runID.map(String.init) ?? "legacy"
        let recorded = UserDefaults.standard.dictionary(forKey: key) as? [String: [String]]
        let episodes = recorded?[run] ?? []
        guard !episodes.contains(alert.id) else { return }
        UserDefaults.standard.set([run: episodes + [alert.id]], forKey: key)
        Task {
            guard await storageNotificationsAllowed(), let status = applyStatus,
                  status.storage_alert?.id == alert.id else { return }
            do {
                let content = UNMutableNotificationContent()
                content.title = status.state == "waiting_storage"
                    ? "Apply paused for low storage on the \(alert.device)"
                    : "Storage is running low on the \(alert.device)"
                content.body = alert.message
                content.sound = .default
                let request = UNNotificationRequest(identifier: "apply-storage-" + alert.id, content: content, trigger: nil)
                try await UNUserNotificationCenter.current().add(request)
            } catch { Log.problem("apply", "Could not deliver the storage notification: \(error)") }
        }
    }

    // MARK: talking to the engine

    func get<T: Decodable>(_ path: String, _ type: T.Type) async throws -> T {
        let started = Date()
        let (data, _) = try await URLSession.shared.data(from: URL(string: path, relativeTo: Store.base)!)
        return try decode(data, path, started)
    }

    /// An answer the app cannot read is the kind of fault nobody sees: write down exactly what and where.
    private func decode<T: Decodable>(_ data: Data, _ path: String, _ started: Date) throws -> T {
        let took = Date().timeIntervalSince(started)
        if took > 1.5 { Log.write("http", "slow: \(path) took \(String(format: "%.1f", took)) s, \(data.count) bytes") }
        do { return try JSONDecoder().decode(T.self, from: data) } catch {
            Log.problem("http", "\(path): answer not understood: \(error). First bytes: \(String(decoding: data.prefix(300), as: UTF8.self))")
            throw error
        }
    }

    func post<T: Decodable>(_ path: String, _ body: [String: Any], _ type: T.Type) async throws -> T {
        var req = URLRequest(url: URL(string: path, relativeTo: Store.base)!)
        req.httpMethod = "POST"
        req.setValue("application/json", forHTTPHeaderField: "Content-Type")
        req.httpBody = try JSONSerialization.data(withJSONObject: body)
        let started = Date()
        let (data, _) = try await URLSession.shared.data(for: req)
        return try decode(data, path, started)
    }

    struct Reply: Codable {
        var error: String?
        var refused: [Int]?
        var file: String?
    }

    /// Look closer at the picked stretch of the timeline: its months fill the chart, shown week by week.
    func zoomIn() {
        guard let f = from, let t = to else { return }
        zoomFrom = f
        zoomTo = t
        Log.write("ui", "timeline zoom \(f) to \(t)")
        Task { weeks = (try? await get("api/timeline?unit=week&from=\(f)&to=\(t)", [MonthRow].self)) ?? [] }
    }

    func zoomOut() {
        zoomFrom = nil
        zoomTo = nil
        weeks = []
    }

    private var scope: String { sitting.map { "&sitting=\($0.key)" } ?? "" }

    // MARK: sittings

    /// The sitting as it stands now: the copy held while working goes stale as choices are made.
    func current(_ s: Sitting) -> Sitting {
        plan?.sittings.first { $0.key == s.key } ?? plan?.years.first { $0.sitting.key == s.key }?.sitting ?? s
    }

    /// Start or pick up a sitting. Whatever in it is still on the phone is read now, largest first.
    func begin(_ s: Sitting) {
        struct Started: Codable { var error: String?; var reading: Int? }
        Log.write("ui", "begin sitting \(s.key)")
        Task {
            let r = try? await post("api/sitting/start", ["key": s.key], Started.self)
            if let e = r?.error { problem = e; return }
            if let n = r?.reading, n > 0 {
                say(link?.connected == true
                    ? "Reading \(n) from the phone, largest first (\(readingTime(n))). Start on what has arrived."
                    : "\(n) are still on the phone. Open Cleaner Link there to read them.")
            }
            if s.key.hasPrefix("year:") {
                from = "\(s.title)-01"
                to = "\(s.title)-12"
            } else {
                from = nil
                to = nil
            }
            sitting = s
            go(Screen(rawValue: s.screen) ?? .all, keepSitting: true)
        }
    }

    /// Close the sitting: what you saw and left alone is kept, and counts as looked at.
    func finishSitting() {
        guard let s = sitting else { return }
        struct Finished: Codable { var error: String?; var kept: Int?; var unread: Int? }
        Log.write("ui", "finish sitting \(s.key)")
        Task {
            let r = try? await post("api/sitting/finish", ["key": s.key], Finished.self)
            if let e = r?.error { problem = e; return }
            await reloadDecisions()
            go(.overview)
            let kept = r?.kept ?? 0, unread = r?.unread ?? 0
            say(unread > 0
                ? "\(kept) kept as they are. \(unread) in \(s.title) are not read yet, so it stays open."
                : "\(s.title): done. \(kept) kept as they are. Undo with Z.")
        }
    }

    private var range: String {
        (from.map { "&from=\($0)" } ?? "") + (to.map { "&to=\($0)" } ?? "")
    }

    private func tick() async {
        guard !polling else { return }
        polling = true
        defer { polling = false }
        link = try? await get("api/link", LinkStatus.self)
        let before = (summary?.total_items, summary?.processed)
        if let s = try? await get("api/summary", Summary.self) { summary = s }
        if link?.connected != wasConnected {
            wasConnected = link?.connected
            Log.write("link", "phone \(link?.connected == true ? "connected" : "not connected"), stage \(link?.stage ?? "?")")
        }
        // While the phone is being read the screen fills in, but not so often that a big library crawls.
        let changed = before.0 != summary?.total_items || before.1 != summary?.processed
        if changed, review == nil, Date().timeIntervalSince(lastFill) > (summary?.total_items ?? 0 > 5000 ? 12 : 3) {
            lastFill = Date()
            await load()
        }
        if let r = review, r.focused.isVideo, (r.focused.jobs ?? []).contains(where: { $0.status == "running" }) {
            await reloadAsset(r.focused.id)
        }
    }

    /// Loads what the current screen shows, plus the counts in the sidebar.
    func load() async {
        loading = true
        defer { loading = false }
        do {
            summary = try await get("api/summary", Summary.self)
            await reloadDecisions()
            switch screen {
            case .overview:
                plan = try await get("api/plan", Plan.self)
                months = try await get("api/timeline", [MonthRow].self)
                if let f = zoomFrom, let t = zoomTo {
                    weeks = (try? await get("api/timeline?unit=week&from=\(f)&to=\(t)", [MonthRow].self)) ?? []
                }
            case .exact, .similar:
                groups[screen.rawValue] = try await get("api/groups?lens=\(screen.rawValue)", [MediaGroup].self)
            case .videos:
                // All of them, so the timeline above the grid can show every month; the grid takes the picked stretch.
                videoPool = try await get("api/items?kind=video&limit=9000&sort=\(sort == "save" ? "bytes" : sort)\(scope)\(onlyEdited ? "&flag=\(flagKind)" : "")", [Asset].self)
                fillVideos()
            case .shots:
                items = unreviewed(try await get("api/items?source=screens&sort=\(sort == "save" ? "bytes" : sort)\(range)\(scope)", [Asset].self))
            case .all:
                items = unreviewed(try await get("api/items?sort=\(sort == "save" ? "bytes" : sort)&limit=\(sitting == nil ? 4000 : 6000)\(range)\(scope)", [Asset].self))
            case .tray, .phone:
                break
            }
        } catch {
            problem = "The analysis engine stopped answering."
        }
    }

    func reloadDecisions() async {
        if let d = try? await get("api/decisions", [String: Decision].self) {
            decisions = Dictionary(uniqueKeysWithValues: d.compactMap { k, v in Int(k).map { ($0, v) } })
        }
        tray = try? await get("api/tray", Tray.self)
        if sitting != nil || plan != nil, let p = try? await get("api/plan", Plan.self) { plan = p }
    }

    func reloadAsset(_ id: Int) async {
        guard let fresh = try? await get("api/items?ids=\(id)", [Asset].self).first else { return }
        if let i = items.firstIndex(where: { $0.id == id }) { items[i] = fresh }
        if let i = videoPool.firstIndex(where: { $0.id == id }) { videoPool[i] = fresh }
        if var r = review {
            for u in r.units.indices {
                if let m = r.units[u].members.firstIndex(where: { $0.id == id }) { r.units[u].members[m] = fresh }
            }
            review = r
        }
    }

    func go(_ s: Screen, keepSitting: Bool = false) {
        Log.write("ui", "screen \(s.rawValue)" + (periodText.map { ", period \($0)" } ?? ""))
        if !keepSitting, sitting != nil {
            if sitting?.key.hasPrefix("year:") == true { from = nil; to = nil }
            sitting = nil
        }
        review = nil
        onlyEdited = false
        screen = s
        items = []
        groupCursor = 0
        browser.reset()
        Task { await load() }
    }

    // MARK: the period being looked at

    func pick(month: String, extend: Bool) {
        if extend, let f = from, let t = to {
            from = min(f, month)
            to = max(t, month)
        } else if from == month, to == month {
            from = nil
            to = nil
        } else {
            from = month
            to = month
        }
        Task { await load() }
    }

    /// The month an item was taken in, as the timeline names it.
    func month(_ a: Asset) -> String {
        if let m = monthCache[a.id] { return m }
        let m = monthFormat.string(from: Date(timeIntervalSince1970: a.taken_at ?? 0))
        monthCache[a.id] = m
        return m
    }

    /// The Videos grid: the videos of the picked stretch, in the chosen order.
    private func fillVideos() {
        let list = videoPool.filter(inPeriod)
        items = unreviewed(sort == "save" ? list.sorted { $0.potentialSaving > $1.potentialSaving } : list)
    }

    /// A stretch picked on the Videos timeline. Nothing is fetched: the grid is cut from what is already here.
    func pickVideos(from f: String?, to t: String?) {
        guard f != from || t != to else { return }
        from = f
        to = t
        fillVideos()
    }

    func clearPeriod() {
        from = nil
        to = nil
        Task { await load() }
    }

    var periodText: String? {
        guard let f = from, let t = to else { return nil }
        return f == t ? monthLabel(f) : "\(monthLabel(f)) to \(monthLabel(t))"
    }

    func inPeriod(_ a: Asset) -> Bool {
        guard let f = from, let t = to else { return true }
        let m = month(a)
        return m >= f && m <= t
    }

    func visibleGroups(_ lens: String) -> [MediaGroup] {
        (groups[lens] ?? []).filter { g in
            g.members.contains(where: inPeriod) && !(hideResolved && resolved(g))
        }
    }

    /// A group is dealt with once every item in it has a choice (an exact-copy group's keeper needs none).
    func resolved(_ g: MediaGroup) -> Bool {
        g.members.filter { decisions[$0.id] == nil }.count <= (g.lens == "exact" ? 1 : 0)
    }

    // MARK: choices

    func action(_ id: Int) -> String? { decisions[id]?.action }
    func removing(_ id: Int) -> Bool { decisions[id]?.action == "remove" }
    func locked(_ id: Int) -> Bool { decisions[id]?.action == "protect" }

    struct Change {
        var ids: [Int]
        var action: String?
        var preset: String? = nil
    }

    func decide(_ ids: [Int], _ action: String?, preset: String? = nil) {
        change([Change(ids: ids, action: action, preset: preset)])
    }

    /// Records choices at once on screen, then tells the engine. A `nil` action clears a choice.
    /// Everything passed in one call is one Undo step.
    func change(_ changes: [Change]) {
        lastSettled = nil
        var body: [[String: Any]] = []
        var refused = false
        for c in changes {
            var send: [Int] = []
            for id in c.ids {
                if locked(id), c.action == "remove" || c.action == "shrink" {
                    refused = true
                    continue
                }
                if let a = c.action { decisions[id] = Decision(action: a, source: "user", preset: c.preset) } else { decisions[id] = nil }
                send.append(id)
            }
            guard !send.isEmpty else { continue }
            var one: [String: Any] = ["asset_ids": send, "action": c.action.map { $0 as Any } ?? NSNull()]
            if let p = c.preset { one["preset"] = p }
            body.append(one)
        }
        if refused { say("Locked items were left alone. Unlock them first (L).") }
        guard !body.isEmpty else { return }
        Log.write("choice", changes.map { "\($0.action ?? "clear")\($0.preset.map { "(\($0))" } ?? "") ×\($0.ids.count)" }.joined(separator: ", ")
                  + (review.map { " in review \($0.key)" } ?? " on \(screen.rawValue)"))
        enqueue { [weak self] in
            guard let self else { return }
            let r = try? await self.post("api/decide", ["changes": body], Reply.self)
            if r == nil || r?.refused?.isEmpty == false { await self.reloadDecisions() }
            else {
                self.tray = try? await self.get("api/tray", Tray.self)
                if let p = try? await self.get("api/plan", Plan.self) { self.plan = p }   // the progress shown moves with every choice
            }
        }
    }

    /// With "Hide reviewed" on, a grid leaves out whatever had a choice when it was loaded. What you
    /// mark while working stays where it is, mark showing, and is gone the next time the grid loads:
    /// tiles do not jump about under the cursor, and a slip is still there to be seen and undone.
    private func unreviewed(_ list: [Asset]) -> [Asset] {
        listTotal = list.count
        return hideReviewed ? list.filter { decisions[$0.id] == nil } : list
    }

    func toggleHideReviewed() {
        hideReviewed.toggle()
        say(hideReviewed ? "Hiding what you have already reviewed." : "Showing everything again.")
        Task { await load() }
    }

    /// An item's ID on the clipboard, with its name: something to paste when pointing at one item.
    func copyID(_ list: [Asset]) {
        guard !list.isEmpty else { return }
        let text = list.prefix(50).map { "#\($0.id) (\($0.key))" }.joined(separator: ", ")
        NSPasteboard.general.clearContents()
        NSPasteboard.general.setString(text, forType: .string)
        say(list.count == 1 ? "Copied \(text). Paste it wherever you want to point at this one." : "Copied \(min(list.count, 50)) IDs.")
    }

    /// The pictures themselves on the clipboard, to paste into a chat or a document. The full picture when its
    /// original is on this Mac, otherwise the smaller copy kept here. A video gives its still. Nothing is changed.
    func copyPictures(_ list: [Asset]) {
        let picks = Array(list.prefix(30))
        guard !picks.isEmpty else { return }
        Task {
            var images: [NSImage] = [], small = 0
            for a in picks {
                if !a.isVideo, picks.count <= 5,
                   let r = try? await post("api/original", ["asset_id": a.id], OriginalState.self), r.state == "ready",
                   let p = r.files?["photo"], let big = Store.upright(p) {
                    images.append(big)
                } else if let v = await ImageCache.shared.load(a.view) {
                    images.append(v)
                    small += 1
                }
            }
            guard !images.isEmpty else { say("Nothing copied: no picture of it is on this Mac yet."); return }
            NSPasteboard.general.clearContents()
            NSPasteboard.general.writeObjects(images)
            let what = images.count == 1 ? (picks[0].isVideo ? "a still of the video" : "the picture") : "\(images.count) pictures"
            let left = list.count > picks.count ? " Only the first \(picks.count) of \(list.count)." : ""
            let none = picks.count - images.count
            say("Copied \(what)" + (small > 0 ? ", at the size kept on this Mac." : ", full size.") + left
                + (none > 0 ? " \(none) had no picture on this Mac." : ""))
            Log.write("ui", "copied \(images.count) picture(s), \(small) at preview size")
        }
    }

    /// A photo file as a picture the right way up, whatever way the camera was held.
    static func upright(_ path: String) -> NSImage? {
        guard let src = CGImageSourceCreateWithURL(URL(fileURLWithPath: path) as CFURL, nil) else { return nil }
        let o: [CFString: Any] = [kCGImageSourceCreateThumbnailFromImageAlways: true, kCGImageSourceCreateThumbnailWithTransform: true,
                                  kCGImageSourceThumbnailMaxPixelSize: 12000]
        guard let cg = CGImageSourceCreateThumbnailAtIndex(src, 0, o as CFDictionary) else { return nil }
        return NSImage(cgImage: cg, size: NSSize(width: cg.width, height: cg.height))
    }

    /// The Videos screen, showing only the clips that are left alone unless you say so.
    func showEdited(_ on: Bool = true, kind: String = "edited") {
        if screen != .videos { go(.videos) }
        flagKind = kind
        onlyEdited = on
        browser.reset()
        Task { await load() }
    }

    /// One answer for every quick video the Camera cropped: you are told what it means, then asked.
    func keepOneCopy() {
        Task {
            guard let list = try? await get("api/items?kind=video&flag=cropped&limit=9000", [Asset].self) else { return }
            let open = list.filter { action($0.id) == nil }
            guard !open.isEmpty else { return say("Every one of them already has a choice.") }
            overrideAsk = Override(edited: open, others: [])
        }
    }

    /// The answer to the question about flagged clips. A yes means the gentlest thing that can be done
    /// to each (its first option: the version you see kept as it is, or a re-encode with nothing dropped)
    /// until you choose otherwise.
    func answerOverride(include: Bool) {
        guard let ask = overrideAsk else { return }
        overrideAsk = nil
        var changes: [Change] = []
        if !ask.others.isEmpty { changes.append(Change(ids: ask.others, action: "shrink")) }
        if include {
            for (key, clips) in Dictionary(grouping: ask.edited, by: { $0.gentle?.key ?? "source" }).sorted(by: { $0.key < $1.key }) {
                changes.append(Change(ids: clips.map(\.id), action: "shrink", preset: key))
            }
        }
        guard !changes.isEmpty else { return }
        change(changes)
        if include {
            let back = ask.edited.reduce(Int64(0)) { $0 + max(0, $1.bytes - Int64($1.gentle?.est_bytes ?? $1.bytes)) }
            say("\(ask.edited.count) clip\(ask.edited.count == 1 ? "" : "s") staged, about \(sizeText(back)) comes back. Z undoes.")
        }
    }

    func say(_ text: String) {
        Log.write("said", text)
        flash = text
        flashCount += 1
        let mine = flashCount
        Task {
            try? await Task.sleep(nanoseconds: 2_400_000_000)
            if mine == flashCount { flash = nil }
        }
    }

    func toggleRemove(_ id: Int) { decide([id], removing(id) ? "keep" : "remove") }
    func toggleLock(_ ids: [Int]) {
        let allLocked = ids.allSatisfy(locked)
        decide(ids, allLocked ? nil : "protect")
    }

    func undo() {
        Log.write("choice", "undo")
        let back = lastSettled
        lastSettled = nil
        enqueue { [weak self] in
            guard let self else { return }
            _ = try? await self.post("api/undo", [:], Reply.self)
            await self.reloadDecisions()
            if let back { self.returnTo(back.key, back.index) }   // undoing a finished group shows it again
        }
    }

    func simple(_ path: String, _ body: [String: Any] = [:], then: (() async -> Void)? = nil) {
        enqueue { [weak self] in
            guard let self else { return }
            if let e = (try? await self.post(path, body, Reply.self))?.error { self.problem = e }
            await self.reloadDecisions()
            await then?()
        }
    }

    /// Changes are sent one after another, in the order they were made, so Undo steps back correctly.
    private func enqueue(_ work: @escaping () async -> Void) {
        let before = chain
        chain = Task {
            await before?.value
            await work()
        }
    }

    // MARK: review

    func startReview(key: String, title: String, units: [ReviewUnit], unit: Int? = nil, member: Int? = nil,
                     videoMode: Bool = false, grouped: Bool = false) {
        let units = units.filter { !$0.members.isEmpty }
        guard !units.isEmpty else { return }
        zoomed = false
        pan = .zero
        playing = false
        note = ""
        Log.write("ui", "review \(key): \(units.count) group(s), \(units.reduce(0) { $0 + $1.members.count }) items")
        var s = ReviewSession(key: key, title: title, units: units, videoMode: videoMode, grouped: grouped)
        s.index = min(unit ?? resume[key] ?? 0, units.count - 1)
        s.focus = member ?? firstOther(s.current)
        review = s
    }

    /// Where to start in a group: the first photo still to be judged, not one already held on the left.
    // MARK: looking through a clip by its frames, with nothing fetched

    func showFrame(_ i: Int?) {
        stopFlip()
        frameAt = i
    }

    func stepFrame(_ d: Int) {
        guard let n = review?.focused.sheet?.count else { return }
        stopFlip()
        frameAt = min(max((frameAt ?? (d > 0 ? -1 : n)) + d, 0), n - 1)
    }

    func stopFlip() {
        flipTask?.cancel()
        flipTask = nil
        flipping = false
    }

    /// Space on a clip: run through its frames from where you are, and stop on the last.
    func flip() {
        if flipping { return stopFlip() }
        guard let n = review?.focused.sheet?.count else { return }
        if (frameAt ?? n) >= n - 1 { frameAt = 0 }
        flipping = true
        flipTask = Task { [weak self] in
            while !Task.isCancelled {
                try? await Task.sleep(nanoseconds: 320_000_000)
                guard let self, !Task.isCancelled, self.flipping else { return }
                let at = (self.frameAt ?? -1) + 1
                if at >= n { return self.stopFlip() }
                self.frameAt = at
            }
        }
    }

    func firstOther(_ u: ReviewUnit) -> Int {
        guard u.members.count > 1 else { return 0 }
        let pins = Set(pinned(u).map(\.id))
        return u.members.firstIndex { !pins.contains($0.id) && decisions[$0.id] == nil }
            ?? u.members.firstIndex { !pins.contains($0.id) } ?? 0
    }

    func endReview() {
        if let r = review {
            resume[r.key] = r.index
            if r.grouped { groupCursor = r.index }
        }
        activePlayer?.pause()
        playing = false
        review = nil
        Task { await load() }
    }

    func reviewGroups(_ lens: String, title: String, at group: Int? = nil, member: Int? = nil) {
        let list = visibleGroups(lens)
        let units = list.map { g in
            ReviewUnit(id: g.id, title: g.title ?? "", reason: g.reason ?? "", members: g.members,
                       keeper: g.members.first { $0.keeper == 1 }?.id)
        }
        let u = group.flatMap { id in list.firstIndex { $0.id == id } }
        let m = u.flatMap { ui in member.flatMap { id in list[ui].members.firstIndex { $0.id == id } } }
        startReview(key: lens, title: title, units: units, unit: u, member: m, grouped: true)
    }

    func reviewItems(_ list: [Asset], title: String, at id: Int? = nil, videoMode: Bool = false) {
        let unit = ReviewUnit(id: 0, title: title, reason: "", members: list, keeper: nil)
        startReview(key: "items-" + title, title: title, units: [unit], unit: 0,
                    member: id.flatMap { i in list.firstIndex { $0.id == i } } ?? 0, videoMode: videoMode)
    }

    func reviewCompression() {
        Task {
            guard let list = try? await get("api/items?kind=video&action=shrink", [Asset].self), !list.isEmpty else {
                problem = "No videos are staged to compress yet. Select some and choose Compress."
                return
            }
            reviewItems(list, title: "Compression settings", videoMode: true)
        }
    }

    /// Encodes every staged video that has no finished copy for its chosen option. One at a time, on this Mac.
    func encodeStaged() {
        Task {
            guard let list = try? await get("api/items?kind=video&action=shrink", [Asset].self) else { return }
            var started = 0
            for a in list {
                guard let key = chosenOption(a), !(a.jobs ?? []).contains(where: { $0.preset == key && ["ready", "running"].contains($0.status) }) else { continue }
                _ = try? await post("api/shrink", ["asset_id": a.id, "preset": key], Reply.self)
                started += 1
            }
            say(started == 0 ? "Every staged video already has its smaller copy." : "Making \(started) smaller copies. The Tray shows the measured saving as each finishes.")
        }
    }

    /// The option a staged video will use: the one you chose, otherwise the suggested one.
    func chosenOption(_ a: Asset) -> String? {
        guard let d = decisions[a.id], d.action == "shrink" else { return nil }
        return d.preset ?? a.suggested ?? a.options?.first?.key
    }

    // MARK: originals

    /// Asks for an item's original. For a phone item this fetches it; `note` reports progress.
    func original(_ id: Int, note: @escaping (String) -> Void) async -> [String: String]? {
        while !Task.isCancelled {
            guard let r = try? await post("api/original", ["asset_id": id], OriginalState.self) else { return nil }
            switch r.state {
            case "ready":
                note("")
                return r.files ?? [:]
            case "offline":
                note("Phone not connected: showing the preview only.")
                Log.write("fetch", "item \(id): phone not connected")
                return nil
            case "failed":
                note("Could not fetch the original: \(r.error ?? "unknown problem")")
                Log.problem("fetch", "item \(id): \(r.error ?? "unknown problem")")
                return nil
            default:
                if let t = r.total, t > 0 {
                    note("Fetching original: \(Int(100 * Double(r.received ?? 0) / Double(t)))%")
                } else {
                    note("Fetching original…")
                }
            }
            try? await Task.sleep(nanoseconds: 400_000_000)
        }
        return nil
    }

    func derivedFile(_ job: Job) async -> URL? {
        guard let f = (try? await post("api/derived", ["job_id": job.id], Reply.self))?.file else { return nil }
        return URL(fileURLWithPath: f)
    }

    // MARK: choosing what is read from the phone

    /// With a big library the phone is only listed at first. This asks for the pictures of part of it.
    func read(_ body: [String: Any], what: String) {
        Task {
            guard let r = try? await post("api/process", body, ReadReply.self) else { return }
            if let e = r.error { problem = e } else if body["hold"] != nil { say("Paused. What is already read stays.") }
            else { say(r.chosen == 0 ? "Nothing new to read there." : "Reading \(r.chosen ?? 0) items from the phone: \(what). Keep Cleaner Link open on the phone.") }
            link = try? await get("api/link", LinkStatus.self)
        }
    }

    struct ReadReply: Codable {
        var error: String?
        var chosen: Int?
    }

    func count(_ s: Screen) -> Int? {
        switch s {
        case .exact, .similar: summary?.groups[s.rawValue]
        case .shots: summary?.screenshots
        case .videos: summary?.kinds.first { $0.kind == "video" }?.items
        case .all: summary?.total_items
        case .tray: tray.map { $0.remove_count + $0.shrink_count }
        default: nil
        }
    }
}
