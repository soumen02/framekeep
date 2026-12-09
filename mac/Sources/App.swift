import CoreImage.CIFilterBuiltins
import SwiftUI
import UserNotifications

@main
struct PhotoCleanerApp: App {
    @NSApplicationDelegateAdaptor(Quitter.self) var quitter
    @Environment(\.openWindow) private var openWindow
    @StateObject private var store = Store()

    var body: some Scene {
        Window("Photo Cleaner", id: "main") {
            RootView()
                .environmentObject(store)
                .frame(minWidth: 1100, minHeight: 700)
                .onAppear {
                    quitter.store = store
                    quitter.openMainWindow = { openWindow(id: "main") }
                    store.start()
                }
        }
        .commands {
            CommandGroup(replacing: .newItem) {}
            CommandGroup(replacing: .undoRedo) {
                Button("Undo Last Choice") { store.undo() }.keyboardShortcut("z")
            }
            CommandMenu("Go") {
                ForEach(Array(Screen.allCases.enumerated()), id: \.element) { i, s in
                    Button(s.title) { store.go(s) }.keyboardShortcut(KeyEquivalent(Character("\(i + 1)")))
                }
                Divider()
                Button("Finish This Sitting, Keep the Rest") { store.finishSitting() }.keyboardShortcut(.return, modifiers: .command)
                Button("Choose Compression for Staged Videos") { store.reviewCompression() }.keyboardShortcut("k")
                Button("Refresh") { Task { await store.load() } }.keyboardShortcut("r")
            }
        }
        Window("Cleanup progress", id: "apply-progress") {
            if store.applyStatus != nil {
                ApplySheet().environmentObject(store)
            } else {
                Text("No cleanup is in progress.").padding()
            }
        }
        .defaultSize(width: 640, height: 500)
    }
}

final class Quitter: NSObject, NSApplicationDelegate, UNUserNotificationCenterDelegate {
    func applicationDidFinishLaunching(_ notification: Notification) {
        UNUserNotificationCenter.current().delegate = self
    }

    nonisolated func userNotificationCenter(_ center: UNUserNotificationCenter, willPresent notification: UNNotification,
                                            withCompletionHandler completion: @escaping (UNNotificationPresentationOptions) -> Void) {
        completion([.banner, .list, .sound])
    }

    var store: Store?
    var openMainWindow: (() -> Void)?

    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool {
        store?.applyStatus?.terminal != false
    }

    func applicationShouldHandleReopen(_ sender: NSApplication, hasVisibleWindows visible: Bool) -> Bool {
        guard !visible, let openMainWindow else { return true }
        openMainWindow()
        return false
    }
    func applicationWillTerminate(_ notification: Notification) {
        MainActor.assumeIsolated { store?.stop() }
    }
}

struct RootView: View {
    @EnvironmentObject var store: Store
    @Environment(\.openWindow) private var openWindow
    @State private var albumName = ""

    var body: some View {
        NavigationSplitView {
            List(selection: Binding(get: { store.screen }, set: { if let s = $0 { store.go(s) } })) {
                ForEach(Array(Screen.allCases.enumerated()), id: \.element) { i, s in
                    if s != .phone || store.summary?.phone != false {
                        Label(s.title, systemImage: s.icon)
                            .badge(store.count(s) ?? 0)
                            .help("⌘\(i + 1)")
                            .tag(s)
                    }
                }
            }
            .navigationSplitViewColumnWidth(min: 190, ideal: 210)
            .safeAreaInset(edge: .bottom) { staged }
        } detail: {
            GeometryReader { viewport in
                libraryContent
                    .frame(width: viewport.size.width, height: viewport.size.height, alignment: .topLeading)
            }
            .navigationTitle(store.review?.title ?? store.screen.title)
            .toolbar {
                ToolbarItemGroup {
                    if let p = store.periodText {
                        Button { store.clearPeriod() } label: { Label("\(p)  ✕", systemImage: "calendar").labelStyle(.titleAndIcon) }
                            .help("Only this period is shown. Click to show everything again.")
                    }
                    Button { store.undo() } label: { Label("Undo", systemImage: "arrow.uturn.backward") }
                        .disabled(store.tray?.can_undo != true)
                        .help("Undo the last choice (Z)")
                }
            }
        }
        .overlay(alignment: .bottom) {
            if let f = store.flash {
                Text(f).font(.callout.weight(.medium)).foregroundStyle(.white)
                    .padding(.horizontal, 14).padding(.vertical, 8)
                    .background(.black.opacity(0.8), in: Capsule())
                    .padding(.bottom, 44)
                    .transition(.opacity)
            }
        }
        .animation(.easeOut(duration: 0.15), value: store.flash)
        .sheet(item: $store.videoCompare) { VideoCompareView(pair: $0).environmentObject(store) }
        .sheet(isPresented: $store.applying) { ApplySheet().environmentObject(store) }
        .sheet(item: $store.bulkAsk) { BulkSheet(bulk: $0).environmentObject(store) }
        .sheet(item: $store.detailsFor) { DetailsSheet(asset: $0).environmentObject(store) }
        .alert("Photo Cleaner", isPresented: Binding(get: { store.problem != nil }, set: { if !$0 { store.problem = nil } })) {
            Button("OK") { store.problem = nil }
        } message: { Text(store.problem ?? "") }
        .alert(overrideTitle, isPresented: Binding(get: { store.overrideAsk != nil }, set: { if !$0 { store.overrideAsk = nil } })) {
            Button(overrideYes) { store.answerOverride(include: true) }
            if !(store.overrideAsk?.others.isEmpty ?? true) {
                Button("Leave these out, compress the rest") { store.answerOverride(include: false) }
            }
            Button("Cancel", role: .cancel) { store.overrideAsk = nil }
        } message: { Text(overrideText) }
        .alert("Add to a draft album", isPresented: Binding(get: { store.albumFor != nil }, set: { if !$0 { store.albumFor = nil } })) {
            TextField("New album name", text: $albumName)
            ForEach((store.tray?.albums ?? []).prefix(5)) { album in
                Button("Add to “\(album.name ?? "")” (\(album.items ?? 0))") {
                    if let ids = store.albumFor, let name = album.name {
                        store.simple("api/album", ["name": name, "asset_ids": ids])
                        store.say("\(ids.count) added to “\(name)”. They are kept.")
                    }
                    store.albumFor = nil
                }
            }
            Button("Add to new album") {
                if let ids = store.albumFor, !albumName.trimmingCharacters(in: .whitespaces).isEmpty {
                    store.simple("api/album", ["name": albumName, "asset_ids": ids])
                    store.say("\(ids.count) added to the draft album “\(albumName)”.")
                }
                store.albumFor = nil
            }
            Button("Cancel", role: .cancel) { store.albumFor = nil }
        } message: {
            Text("\(store.albumFor?.count ?? 0) items. Albums run across the whole library: add to one from any screen, any year. What you file is kept. The album is a draft on this Mac until you apply it.")
        }
    }

    private var libraryContent: some View {
        VStack(spacing: 0) {
            if let status = store.applyStatus {
                HStack {
                    Image(systemName: status.state == "waiting_storage" ? "externaldrive.badge.exclamationmark" : "iphone")
                    VStack(alignment: .leading) {
                        Text(status.title).font(.headline)
                        if !status.detail.isEmpty {
                            Text(status.detail).font(.callout).lineLimit(3).help(status.detail)
                        }
                        if store.applyStatusUnavailable { Text("Reconnecting to the engine…").font(.caption) }
                    }
                    Spacer()
                    Button(status.terminal ? "View result" : "View progress") { openWindow(id: "apply-progress") }
                    if status.terminal { Button("Dismiss") { store.dismissApplyReceipt() } }
                }
                .padding(12)
                Divider()
            }
            if let s = store.sitting, !store.starting, store.review == nil, store.screen != .overview { SittingBar(sitting: s) }
            if store.starting {
                VStack(spacing: 14) {
                    ProgressView("Starting…")
                    if let h = store.startHint { Text(h).font(.callout).foregroundStyle(.secondary).multilineTextAlignment(.center).frame(maxWidth: 420) }
                }
                .frame(maxWidth: .infinity, maxHeight: .infinity)
            } else if let r = store.review {
                ReviewView(session: r)
            } else {
                switch store.screen {
                case .overview: OverviewView()
                case .exact, .similar: GroupsView()
                case .videos, .shots, .all: ItemsView()
                case .tray: TrayView()
                case .phone: PhoneView()
                }
            }
        }
    }

    @ViewBuilder private var staged: some View {
        if let t = store.tray {
            VStack(alignment: .leading, spacing: 3) {
                if let p = store.plan, p.bytes > 0 {
                    Text("Looked at").font(.caption).foregroundStyle(.secondary)
                    Text("\(roomy(p.settled_bytes)) of \(roomy(p.bytes))").font(.callout.weight(.medium)).monospacedDigit()
                    Meter(done: Double(p.settled_bytes) / Double(p.bytes)).padding(.bottom, 2)
                    if p.freed_bytes > 0 { Text("\(roomy(p.freed_bytes)) freed so far").font(.callout).foregroundStyle(.green).monospacedDigit() }
                    Divider().padding(.vertical, 4)
                }
                Text("Staged").font(.caption).foregroundStyle(.secondary)
                Text("\(t.remove_count) to delete · \(sizeText(t.remove_bytes))").font(.callout.weight(.medium)).monospacedDigit()
                if t.shrink_count > 0 { Text("\(t.shrink_count) to compress").font(.callout).monospacedDigit() }
                let filing = t.albums.filter { ($0.items ?? 0) > 0 }.count
                if filing > 0 { Text("\(filing) album\(filing == 1 ? "" : "s") with new items").font(.callout) }
                Button("Review and apply…") { store.go(.tray) }.controlSize(.small).padding(.top, 3)
            }
            .frame(maxWidth: .infinity, alignment: .leading)
            .padding(12)
        }
    }
}

// MARK: shared pieces

struct Page<Content: View>: View {
    @ViewBuilder var content: Content
    var body: some View {
        ScrollView {
            LazyVStack(alignment: .leading, spacing: 14) { content }.padding(20)
        }
    }
}

let tileColumns = [GridItem(.adaptive(minimum: 200), spacing: 12, alignment: .top)]

struct Tile: View {
    let value: String
    let caption: String
    var body: some View {
        VStack(alignment: .leading, spacing: 4) {
            Text(value).font(.title2.weight(.semibold)).monospacedDigit()
            Text(caption).font(.caption).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
        }
        .frame(maxWidth: .infinity, alignment: .topLeading)
        .padding(14)
        .background(.background.secondary, in: RoundedRectangle(cornerRadius: 10))
    }
}

struct Card<Content: View>: View {
    @ViewBuilder var content: Content
    var body: some View {
        VStack(alignment: .leading, spacing: 10) { content }
            .frame(maxWidth: .infinity, alignment: .leading)
            .padding(14)
            .background(.background.secondary, in: RoundedRectangle(cornerRadius: 10))
    }
}

extension RootView {
    var overrideTitle: String {
        let list = store.overrideAsk?.edited ?? []
        guard list.count == 1, let a = list.first else {
            return list.allSatisfy { $0.flag == "cropped" } ? "\(list.count) quick videos, each held twice" : "\(list.count) of these are left alone unless you say so"
        }
        switch a.flag {
        case "cropped": return "The camera cropped this clip"
        case "cinematic": return "This is a Cinematic clip"
        case "slomo": return "This is a slow-motion clip"
        case "prores": return "This is a ProRes clip"
        default: return "This clip was edited in Photos"
        }
    }

    var overrideYes: String {
        let list = store.overrideAsk?.edited ?? []
        let one = list.count == 1
        if list.allSatisfy(\.twoFiles) { return one ? "Keep only the version I see" : "Keep only the versions I see" }
        return one ? "Compress it" : "Compress them"
    }

    /// What is given up, said before it is staged. One paragraph for each kind in the selection.
    var overrideText: String {
        let list = store.overrideAsk?.edited ?? []
        var parts: [String] = []
        func total(_ g: [Asset]) -> Int64 { g.reduce(Int64(0)) { $0 + $1.bytes } }
        func after(_ g: [Asset]) -> Int64 { g.reduce(Int64(0)) { $0 + Int64($1.gentle?.est_bytes ?? $1.bytes) } }
        func count(_ g: [Asset], _ what: String) -> String {
            g.count == 1 ? "One \(what)" : "\(g.count) " + (what.hasPrefix("quick video") ? "quick videos" + what.dropFirst(11) : what + "s")
        }
        let pairs: [(String, String, String, String)] = [
            ("cropped", "quick video the camera cropped", "the full 4:3 frame the camera recorded", "the strips outside the 16:9 crop, and un-cropping in Photos"),
            ("edited", "clip edited in Photos", "the unedited original", "the edit can no longer be undone in Photos"),
            ("cinematic", "Cinematic clip", "the original with its depth data", "the focus and blur can no longer be changed in Photos"),
            ("slomo", "slow-motion clip", "the full-speed original", "the slow part can no longer be moved or removed in Photos"),
        ]
        for (flag, what, original, gone) in pairs {
            let g = list.filter { ($0.flag ?? "edited") == flag && $0.twoFiles }
            guard !g.isEmpty else { continue }
            let one = g.count == 1
            parts.append("\(count(g, what)), \(sizeText(total(g))). The phone keeps two files for \(one ? "it" : "each"): \(original) and the version you see. "
                + "Yes keeps only the version you see, exactly as it is now, with nothing re-encoded. About \(sizeText(total(g) - after(g))) comes back. "
                + "What you give up: \(gone).")
        }
        let slow = list.filter { $0.flag == "slomo" && !$0.twoFiles }
        if !slow.isEmpty {
            parts.append("\(count(slow, "slow-motion clip")), \(sizeText(total(slow))). Yes encodes \(slow.count == 1 ? "it" : "each") again at a lower rate with every frame kept, "
                + "so it can still be slowed down. About \(sizeText(total(slow) - after(slow))) comes back. "
                + "What you give up: a little fine detail, and the slow part as you set it in Photos. Whether Photos lists the new copy under Slo-mo has not been tried on your phone yet.")
        }
        let pro = list.filter { $0.flag == "prores" }
        if !pro.isEmpty {
            parts.append("\(count(pro, "ProRes clip")), \(sizeText(total(pro))). Yes turns \(pro.count == 1 ? "it" : "each") into HEVC, the format the phone normally records in, "
                + "at the same size and frame rate. About \(sizeText(total(pro) - after(pro))) comes back. "
                + "What you give up: the extra room ProRes leaves for heavy colour work in an editor. Played back it should look the same.")
        }
        return parts.joined(separator: "\n\n")
            + "\n\nNothing changes on the phone until you apply. You can still pick a different option for any of them afterwards."
    }
}

struct Lead: View {
    let text: String
    init(_ t: String) { text = t }
    var body: some View {
        Text(text).foregroundStyle(.secondary).frame(maxWidth: 760, alignment: .leading).fixedSize(horizontal: false, vertical: true)
    }
}

/// The same, for a fixed strip above a list. It must not insist on its full height, or a narrow
/// window would be asked to grow to fit it.
struct Hint: View {
    let text: String
    init(_ t: String) { text = t }
    var body: some View {
        Text(text).font(.callout).foregroundStyle(.secondary).lineLimit(3).frame(maxWidth: 760, alignment: .leading)
    }
}

struct Badge: View {
    let text: String
    var color: Color = .secondary
    init(_ t: String, _ c: Color = .secondary) { text = t; color = c }
    var body: some View {
        Text(text).font(.caption2).foregroundStyle(color).lineLimit(1)
            .padding(.horizontal, 6).padding(.vertical, 2)
            .background(color.opacity(0.14), in: Capsule())
    }
}

func qrImage(_ text: String) -> NSImage? {
    let f = CIFilter.qrCodeGenerator()
    f.message = Data(text.utf8)
    f.correctionLevel = "M"
    guard let out = f.outputImage?.transformed(by: CGAffineTransform(scaleX: 6, y: 6)) else { return nil }
    let rep = NSCIImageRep(ciImage: out)
    let img = NSImage(size: rep.size)
    img.addRepresentation(rep)
    return img
}
