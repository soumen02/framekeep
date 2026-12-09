import AVFoundation
import CryptoKit
import Photos
import UIKit

/// Talks to the Mac. Everything above the "changes" section at the end of this file only reads the
/// photo library. The functions in that section are the only code that creates, changes or removes
/// anything, and each one runs only for a command the Mac sends after you press Apply there.
/// Removing items always goes through the system's own confirmation on this phone.
final class Agent: ObservableObject {
    @Published var paired = false
    @Published var status = "Not connected"
    @Published var detail = ""
    @Published var access = ""
    @Published var visibleItems = 0
    @Published var progress: CleanupProgress?
    let storageNotifications = StorageNotifications()

    private var hosts: [String] = []
    private var port = 0
    private var key: SymmetricKey?
    private var base: URL?
    private var running = false
    private var saidHello = false
    private var notes: [String] = []
    private let session: URLSession = {
        let c = URLSessionConfiguration.ephemeral
        c.timeoutIntervalForRequest = 60
        c.waitsForConnectivity = false
        return URLSession(configuration: c)
    }()

    struct Problem: LocalizedError {
        let text: String
        var errorDescription: String? { text }
    }

    init() {
        let d = UserDefaults.standard
        cleanTransferFiles()
        if let code = d.string(forKey: "pairing") ?? d.string(forKey: "pair") { _ = pair(code) }
    }

    // MARK: pairing

    @discardableResult
    func pair(_ code: String) -> Bool {
        guard let parts = URLComponents(string: code.trimmingCharacters(in: .whitespacesAndNewlines)),
              parts.scheme == "photocleaner",
              let h = parts.queryItems?.first(where: { $0.name == "h" })?.value,
              let p = parts.queryItems?.first(where: { $0.name == "p" })?.value, let portNumber = Int(p),
              var k = parts.queryItems?.first(where: { $0.name == "k" })?.value else { return false }
        k = k.replacingOccurrences(of: "-", with: "+").replacingOccurrences(of: "_", with: "/")
        while k.count % 4 != 0 { k += "=" }
        guard let raw = Data(base64Encoded: k), raw.count == 32 else { return false }
        hosts = h.split(separator: ",").map(String.init)
        port = portNumber
        key = SymmetricKey(data: raw)
        base = nil
        UserDefaults.standard.set(code, forKey: "pairing")
        UserDefaults.standard.removeObject(forKey: "pair")
        paired = true
        start()
        return true
    }

    func forget() {
        running = false
        key = nil
        UserDefaults.standard.removeObject(forKey: "pairing")
        UserDefaults.standard.removeObject(forKey: "pair")
        paired = false
        progress = nil
        storageNotifications.update(nil)
        say("Not connected")
    }

    // MARK: the loop

    func start() {
        guard !running, key != nil else { return }
        running = true
        saidHello = false
        Thread.detachNewThread { [weak self] in self?.loop() }
    }

    private func say(_ s: String, _ d: String = "") {
        DispatchQueue.main.async { self.status = s; self.detail = d }
    }

    private func loop() {
        DispatchQueue.main.async { UIApplication.shared.isIdleTimerDisabled = true }
        while running {
            // This detached thread has no run loop to drain temporary Foundation and PhotoKit objects.
            autoreleasepool {
                do {
                    guard try ensureAccess() else {
                        say("Photo access is off", "Allow access in Settings, then come back.")
                        Thread.sleep(forTimeInterval: 3)
                        return
                    }
                    if !saidHello { try hello() }
                    if !notes.isEmpty {   // what went wrong here since the last contact, for the Mac's log
                        _ = try call(["op": "note", "text": notes.suffix(8).joined(separator: " | ")])
                        notes = []
                    }
                    let cmd = try call(["op": "poll", "batch_room": batchRoom()], timeout: 60).0   // the Mac answers within about 20 s
                    switch cmd["cmd"] as? String {
                    case "hello": saidHello = false
                    case "manifest": try sendManifest()
                    case "renditions": try sendRenditions(cmd["ids"] as? [String] ?? [])
                    case "frames": try sendFrames(cmd["ids"] as? [String] ?? [])
                    case "hash": try sendHashes(cmd["items"] as? [[String: Any]] ?? [])
                    case "fetch": sendOriginal(cmd["id"] as? String ?? "", cmd["idx"] as? [Int] ?? [], bounded: cmd["bounded"] as? Bool == true)
                    case "apply": handleApply(cmd)
                    default: say("Connected", "Waiting for the Mac. Keep this screen open.")
                    }
                } catch {
                    saidHello = false
                    base = nil
                    notes.append("lost the Mac: \(error.localizedDescription)")
                    say("Looking for the Mac…", error.localizedDescription)
                    Thread.sleep(forTimeInterval: 3)
                }
            }
        }
        DispatchQueue.main.async { UIApplication.shared.isIdleTimerDisabled = false }
    }

    private func ensureAccess() throws -> Bool {
        var s = PHPhotoLibrary.authorizationStatus(for: .readWrite)
        if s == .notDetermined {
            let sem = DispatchSemaphore(value: 0)
            PHPhotoLibrary.requestAuthorization(for: .readWrite) { s = $0; sem.signal() }
            sem.wait()
        }
        let text = s == .authorized ? "full" : s == .limited ? "limited" : "none"
        DispatchQueue.main.async { self.access = text }
        return s == .authorized || s == .limited
    }

    // MARK: sealed calls

    private func call(_ header: [String: Any], payload: Data = Data(), timeout: TimeInterval = 60) throws -> ([String: Any], Data) {
        guard let key else { throw Problem(text: "Not paired") }
        var h = header
        h["ts"] = Date().timeIntervalSince1970
        let json = try JSONSerialization.data(withJSONObject: h)
        var plain = Data()
        var n = UInt32(json.count).bigEndian
        plain.append(Data(bytes: &n, count: 4))
        plain.append(json)
        plain.append(payload)
        let sealed = try AES.GCM.seal(plain, using: key).combined!

        let candidates = base.map { [$0] } ?? hosts.compactMap { URL(string: "http://\($0):\(port)/agent") }
        var last: Error = Problem(text: "The Mac did not answer")
        for url in candidates {
            var req = URLRequest(url: url, timeoutInterval: base == nil ? 5 : timeout)
            req.httpMethod = "POST"
            req.httpBody = sealed
            let sem = DispatchSemaphore(value: 0)
            var out: Data?
            var code = 0
            session.dataTask(with: req) { data, resp, err in
                out = data
                code = (resp as? HTTPURLResponse)?.statusCode ?? 0
                if let err { last = err }
                sem.signal()
            }.resume()
            sem.wait()
            guard code == 200, let out else {
                if code == 403 { last = Problem(text: "The Mac did not accept this pairing. Scan the code again.") }
                continue
            }
            base = url
            let opened = try AES.GCM.open(AES.GCM.SealedBox(combined: out), using: key)
            let len = Int(opened.prefix(4).reduce(0) { ($0 << 8) | UInt32($1) })
            guard opened.count >= 4, len <= opened.count - 4 else { throw Problem(text: "The Mac sent an incomplete reply.") }
            let reply = try JSONSerialization.jsonObject(with: opened.subdata(in: 4..<(4 + len))) as? [String: Any] ?? [:]
            let progress = (reply["batch_progress"] as? [String: Any]).map(CleanupProgress.init)
            if progress != nil || ["hello", "poll"].contains(header["op"] as? String ?? "") {
                DispatchQueue.main.async {
                    guard self.paired else { return }
                    self.progress = progress
                    self.storageNotifications.update(progress?.storageAlert)
                }
            }
            if let e = reply["error"] as? String { throw Problem(text: e) }
            return (reply, opened.subdata(in: (4 + len)..<opened.count))
        }
        throw last
    }

    // Photos can report unchanged free space immediately after a save. Keep an estimate until
    // the volume reflects that save. Only observed free capacity can release space again.
    private func storageWindow(starting: Bool = false) -> (room: Int64, observed: Int64, estimated: Int64) {
        let home = URL(fileURLWithPath: NSHomeDirectory())
        guard let capacity = try? home.resourceValues(forKeys: [.volumeAvailableCapacityKey]).volumeAvailableCapacity else {
            return (0, 0, 0)
        }
        let available = Int64(capacity)
        let defaults = UserDefaults.standard
        let baselineKey = "smallBatchInitialFree"
        let baseline = (defaults.object(forKey: baselineKey) as? NSNumber)?.int64Value ?? available
        if starting && defaults.object(forKey: baselineKey) == nil { defaults.set(baseline, forKey: baselineKey) }
        var estimate = available
        if let prior = defaults.dictionary(forKey: "pendingPhotosBytes") as? [String: NSNumber],
           let observed = prior["observed"]?.int64Value, let projected = prior["estimated"]?.int64Value {
            if available <= projected {
                defaults.removeObject(forKey: "pendingPhotosBytes")
            } else {
                estimate = min(available, projected + max(0, available - observed))
            }
        }
        let limit: Int64 = 9_000_000_000
        let floor = max(1_000_000_000, baseline - limit)
        return (max(0, min(limit, estimate - floor)), available, estimate)
    }

    private func batchRoom() -> Int64 { storageWindow().room }

    private func hello() throws {
        let home = URL(fileURLWithPath: NSHomeDirectory())
        let v = try? home.resourceValues(forKeys: [.volumeAvailableCapacityForImportantUsageKey, .volumeTotalCapacityKey])
        var a = ""
        DispatchQueue.main.sync { a = self.access }
        _ = try call([
            "op": "hello", "name": UIDevice.current.name, "model": UIDevice.current.model,
            "os": UIDevice.current.systemVersion, "access": a, "app": "0.6.1",
            "batch_protocol": 1, "batch_room": batchRoom(),
            "stamp": libraryStamp(),
            "free": v?.volumeAvailableCapacityForImportantUsage ?? 0, "capacity": v?.volumeTotalCapacity ?? 0,
        ])
        saidHello = true
        say("Connected", "Waiting for the Mac. Keep this screen open.")
    }

    // MARK: listing the library

    /// Your own library only. Shared albums and synced items are never listed, so the Mac never learns of them.
    private func libraryAssets() -> PHFetchResult<PHAsset> {
        let o = PHFetchOptions()
        o.includeAssetSourceTypes = [.typeUserLibrary]
        o.includeHiddenAssets = false
        return PHAsset.fetchAssets(with: o)
    }

    /// Changes whenever something is added, removed or edited, so the Mac can skip listing a library it already has.
    private func libraryStamp() -> String {
        let o = PHFetchOptions()
        o.includeAssetSourceTypes = [.typeUserLibrary]
        o.includeHiddenAssets = false
        o.sortDescriptors = [NSSortDescriptor(key: "modificationDate", ascending: false)]
        o.fetchLimit = 1
        let latest = PHAsset.fetchAssets(with: o).firstObject?.modificationDate?.timeIntervalSince1970 ?? 0
        let count = libraryAssets().count
        DispatchQueue.main.async { self.visibleItems = count }
        return "\(count):\(Int(latest))"
    }

    private func asset(_ id: String) -> PHAsset? {
        let o = PHFetchOptions()
        o.includeAssetSourceTypes = [.typeUserLibrary]
        return PHAsset.fetchAssets(withLocalIdentifiers: [id], options: o).firstObject
    }

    private static let roles: [PHAssetResourceType: String] = [
        .photo: "photo", .video: "video", .audio: "audio", .alternatePhoto: "alternate_photo",
        .fullSizePhoto: "full_size_photo", .fullSizeVideo: "full_size_video", .adjustmentData: "adjustment_data",
        .adjustmentBasePhoto: "adjustment_base_photo", .pairedVideo: "paired_video",
        .fullSizePairedVideo: "full_size_paired_video", .adjustmentBasePairedVideo: "adjustment_base_paired_video",
        .adjustmentBaseVideo: "adjustment_base_video", .photoProxy: "photo_proxy",
    ]

    private func size(_ r: PHAssetResource) -> Int64 {
        if #available(iOS 27.0, *), let n = r.dataSize { return Int64(n) }
        return (r.value(forKey: "fileSize") as? NSNumber)?.int64Value ?? 0
    }

    /// Your own albums only (never shared or synced ones), by item: the album's id, title, and whether items may be added.
    private func albumMap() -> [String: [[String: Any]]] {
        var albums: [String: [[String: Any]]] = [:]
        PHAssetCollection.fetchAssetCollections(with: .album, subtype: .albumRegular, options: nil).enumerateObjects { c, _, _ in
            let ref: [String: Any] = ["id": c.localIdentifier, "title": c.localizedTitle ?? "Untitled",
                                      "can_add": c.canPerform(.addContent)]
            PHAsset.fetchAssets(in: c, options: nil).enumerateObjects { a, _, _ in
                albums[a.localIdentifier, default: []].append(ref)
            }
        }
        return albums
    }

    /// What the Mac is told about one item. The same record is sent when listing and when re-checking before a change.
    private func record(_ a: PHAsset, _ albums: [String: [[String: Any]]]) -> [String: Any] {
        let refs = albums[a.localIdentifier] ?? []
        var sub: [String] = []
        let m = a.mediaSubtypes
        if m.contains(.photoScreenshot) { sub.append("screenshot") }
        if m.contains(.photoLive) { sub.append("live") }
        if m.contains(.photoHDR) { sub.append("photo_hdr") }
        if m.contains(.photoPanorama) { sub.append("panorama") }
        if m.contains(.photoDepthEffect) { sub.append("portrait") }
        if m.contains(.spatialMedia) { sub.append("spatial") }
        if m.contains(.videoHighFrameRate) { sub.append("slomo") }
        if m.contains(.videoTimelapse) { sub.append("timelapse") }
        if m.contains(.videoScreenRecording) { sub.append("screen_recording") }
        if m.contains(.videoCinematic) { sub.append("cinematic") }
        var rec: [String: Any] = [
            "id": a.localIdentifier,
            "type": a.mediaType == .image ? "image" : a.mediaType == .video ? "video" : "other",
            "subtypes": sub, "w": a.pixelWidth, "h": a.pixelHeight, "duration": a.duration,
            "favorite": a.isFavorite, "edited": a.hasAdjustments, "albums": refs.compactMap { $0["title"] as? String }, "album_refs": refs,
            "resources": PHAssetResource.assetResources(for: a).map {
                ["type": Agent.roles[$0.type] ?? "other_\($0.type.rawValue)", "name": $0.originalFilename, "size": size($0)] as [String: Any]
            },
        ]
        if let d = a.creationDate { rec["created"] = d.timeIntervalSince1970 }
        if let d = a.modificationDate { rec["modified"] = d.timeIntervalSince1970 }
        if let l = a.location { rec["lat"] = l.coordinate.latitude; rec["lon"] = l.coordinate.longitude }
        if let b = a.burstIdentifier { rec["burst"] = b }
        return rec
    }

    private func sendManifest() throws {
        say("Listing your library…")
        let albums = albumMap()
        let all = libraryAssets()
        DispatchQueue.main.async { self.visibleItems = all.count }
        var page: [[String: Any]] = []
        var sent = false
        let stamp = libraryStamp()   // taken before listing: a change made meanwhile shows as a different stamp next time
        func flush(last: Bool) throws {
            var a = ""
            DispatchQueue.main.sync { a = self.access }
            _ = try call(["op": "manifest", "last": last, "access": a, "stamp": stamp], payload: try JSONSerialization.data(withJSONObject: page))
            page = []
            sent = true
        }
        let started = Date()
        for i in 0..<all.count {
            autoreleasepool { page.append(record(all.object(at: i), albums)) }   // a big library must not pile up in memory
            if page.count >= 300 {
                try flush(last: false)
                say("Listing your library…", "\(i + 1) of \(all.count)")
            }
        }
        try flush(last: true)
        notes.append("listed \(all.count) items in \(Int(Date().timeIntervalSince(started))) s")
        _ = sent
        say("Connected", "Library listed: \(all.count) items.")
    }

    // MARK: previews and video facts

    private func sendRenditions(_ ids: [String]) throws {
        for id in ids {
            try autoreleasepool {
                guard let a = asset(id) else {
                    _ = try call(["op": "rendition", "id": id, "error": "No longer in the library."])
                    return
                }
                var header: [String: Any] = ["op": "rendition", "id": id]
                let o = PHImageRequestOptions()
                o.isSynchronous = true
                o.deliveryMode = .highQualityFormat
                o.resizeMode = .exact
                o.isNetworkAccessAllowed = false
                var jpeg = Data()
                PHImageManager.default().requestImage(for: a, targetSize: CGSize(width: 1280, height: 1280), contentMode: .aspectFit, options: o) { img, _ in
                    jpeg = img?.jpegData(compressionQuality: 0.8) ?? Data()
                }
                var strip = Data()
                if a.mediaType == .video {
                    let (facts, frames) = videoFacts(a)
                    header["video"] = facts
                    strip = frames
                }
                if jpeg.isEmpty { header["error"] = "No preview could be made on the phone." }
                header["preview_bytes"] = jpeg.count
                _ = try call(header, payload: jpeg + strip)
            }
            say("Working", "Sending previews to the Mac.")
        }
    }

    /// Facts about the clip, plus eight frames from along it tiled into one small image for scrubbing.
    private func videoFacts(_ a: PHAsset) -> ([String: Any], Data) {
        let o = PHVideoRequestOptions()
        o.version = .original
        o.deliveryMode = .highQualityFormat
        o.isNetworkAccessAllowed = false
        let sem = DispatchSemaphore(value: 0)
        var facts: [String: Any] = [:]
        var strip = Data()
        PHImageManager.default().requestAVAsset(forVideo: a, options: o) { av, _, _ in
            defer { sem.signal() }
            guard let av else { return }
            let videos = av.tracks(withMediaType: .video)
            facts["video_tracks"] = videos.count
            facts["audio_tracks"] = av.tracks(withMediaType: .audio).count
            guard let t = videos.first else { return }
            if let f = t.formatDescriptions.first {
                let code = CMFormatDescriptionGetMediaSubType(f as! CMFormatDescription)
                let bytes = [24, 16, 8, 0].map { UInt8((code >> $0) & 0xff) }
                facts["codec"] = String(bytes: bytes, encoding: .ascii) ?? ""
            }
            facts["fps"] = Double(t.nominalFrameRate)
            facts["bitrate"] = Int(t.estimatedDataRate)
            facts["hdr"] = t.hasMediaCharacteristic(.containsHDRVideo)
            let s = t.naturalSize.applying(t.preferredTransform)
            facts["width"] = Int(abs(s.width).rounded())
            facts["height"] = Int(abs(s.height).rounded())

            let gen = AVAssetImageGenerator(asset: av)
            gen.appliesPreferredTrackTransform = true
            gen.maximumSize = CGSize(width: 240, height: 240)
            let total = av.duration.seconds
            var frames: [CGImage] = []
            for i in 0..<8 where total.isFinite && total > 0 {
                let t = CMTime(seconds: total * (Double(i) + 0.5) / 8, preferredTimescale: 600)
                if let f = try? gen.copyCGImage(at: t, actualTime: nil) { frames.append(f) }
            }
            if frames.count == 8, let first = frames.first {
                let w = CGFloat(first.width), h = CGFloat(first.height)
                let format = UIGraphicsImageRendererFormat()
                format.scale = 1
                let sheet = UIGraphicsImageRenderer(size: CGSize(width: w * 8, height: h), format: format).image { _ in
                    for (i, f) in frames.enumerated() {
                        UIImage(cgImage: f).draw(in: CGRect(x: CGFloat(i) * w, y: 0, width: w, height: h))
                    }
                }
                strip = sheet.jpegData(compressionQuality: 0.7) ?? Data()
            }
        }
        _ = sem.wait(timeout: .now() + 60)
        return (facts, strip)
    }

    // MARK: larger frames, for looking through a clip on the Mac without sending the clip

    private func sendFrames(_ ids: [String]) throws {
        for id in ids {
            try autoreleasepool {
                var header: [String: Any] = ["op": "frames", "id": id]
                var sheet = Data()
                if let a = asset(id), a.mediaType == .video {
                    let made = frameSheet(a)
                    sheet = made.sheet
                    header["count"] = made.count
                    header["cols"] = made.across
                }
                if sheet.isEmpty { header["error"] = "No frames could be made on the phone." }
                _ = try call(header, payload: sheet)
            }
            say("Working", "Sending video frames to the Mac. The videos themselves stay here.")
        }
    }

    /// Frames from evenly along the clip, more of them for a longer clip, tiled into one image.
    /// Each is taken at the nearest point the clip can be opened at, which keeps this quick.
    private func frameSheet(_ a: PHAsset) -> (sheet: Data, count: Int, across: Int) {
        let o = PHVideoRequestOptions()
        o.version = .current
        o.deliveryMode = .highQualityFormat
        o.isNetworkAccessAllowed = false
        let sem = DispatchSemaphore(value: 0)
        var out = (sheet: Data(), count: 0, across: 0)
        PHImageManager.default().requestAVAsset(forVideo: a, options: o) { av, _, _ in
            defer { sem.signal() }
            guard let av else { return }
            let total = av.duration.seconds
            guard total.isFinite, total > 0 else { return }
            let n = min(30, max(8, Int(total / 2.5)))
            let gen = AVAssetImageGenerator(asset: av)
            gen.appliesPreferredTrackTransform = true
            gen.maximumSize = CGSize(width: 480, height: 480)
            var frames: [CGImage] = []
            for i in 0..<n {
                let t = CMTime(seconds: total * (Double(i) + 0.5) / Double(n), preferredTimescale: 600)
                // A moment that cannot be read is shown as the one before it, so the count stays right.
                if let f = (try? gen.copyCGImage(at: t, actualTime: nil)) ?? frames.last { frames.append(f) }
            }
            guard frames.count == n, let first = frames.first else { return }
            let across = n <= 12 ? 4 : n <= 20 ? 5 : 6
            let down = (n + across - 1) / across
            let w = CGFloat(first.width), h = CGFloat(first.height)
            let format = UIGraphicsImageRendererFormat()
            format.scale = 1
            format.opaque = true
            let sheet = UIGraphicsImageRenderer(size: CGSize(width: w * CGFloat(across), height: h * CGFloat(down)), format: format).image { _ in
                for (i, f) in frames.enumerated() {
                    UIImage(cgImage: f).draw(in: CGRect(x: CGFloat(i % across) * w, y: CGFloat(i / across) * h, width: w, height: h))
                }
            }
            if let data = sheet.jpegData(compressionQuality: 0.6) { out = (data, n, across) }
        }
        _ = sem.wait(timeout: .now() + 90)
        return out
    }

    // MARK: checksums and originals

    private func resource(_ id: String, _ idx: Int) -> PHAssetResource? {
        guard let a = asset(id) else { return nil }
        let all = PHAssetResource.assetResources(for: a)
        return all.indices.contains(idx) ? all[idx] : nil
    }

    private func sendHashes(_ items: [[String: Any]]) throws {
        var results: [[String: Any]] = []
        for item in items {
            let id = item["id"] as? String ?? ""
            let idx = item["idx"] as? Int ?? 0
            var out: [String: Any] = ["id": id, "idx": idx]
            if let r = resource(id, idx) {
                var hasher = SHA256()
                var count: Int64 = 0
                var failure: Error?
                let o = PHAssetResourceRequestOptions()
                o.isNetworkAccessAllowed = false
                let sem = DispatchSemaphore(value: 0)
                PHAssetResourceManager.default().requestData(for: r, options: o, dataReceivedHandler: { d in
                    hasher.update(data: d)
                    count += Int64(d.count)
                }, completionHandler: { e in failure = e; sem.signal() })
                sem.wait()
                if let failure { out["error"] = failure.localizedDescription } else {
                    out["sha256"] = hasher.finalize().map { String(format: "%02x", $0) }.joined()
                    out["bytes"] = count
                }
            } else {
                out["error"] = "No longer in the library."
            }
            results.append(out)
            say("Working", "Checking for exact copies.")
        }
        _ = try call(["op": "hashes", "results": results])
    }

    private func cleanTransferFiles() {
        let fm = FileManager.default
        // Older versions staged outgoing resources under UUID names and imports under incoming-<tag>.
        let tmp = fm.temporaryDirectory
        for url in (try? fm.contentsOfDirectory(at: tmp, includingPropertiesForKeys: nil)) ?? [] {
            let name = url.lastPathComponent
            if UUID(uuidString: name) != nil || name.hasPrefix("incoming-") || name == "CleanerLinkTransfers" {
                try? fm.removeItem(at: url)
            }
        }
    }

    /// Stream local PhotoKit bytes with one network block of backpressure. Keep the final block
    /// until PhotoKit confirms success, so a partial resource cannot be acknowledged as complete.
    private func sendOriginal(_ id: String, _ indexes: [Int], bounded: Bool) {
        var problem: String?
        for idx in indexes {
            do {
                guard let r = resource(id, idx) else { throw Problem(text: "No longer in the library.") }
                let expected = size(r)
                if bounded && expected <= 0 { throw Problem(text: "The resource size is unknown.") }
                let blockSize = 4 << 20
                var block = Data()
                var hasher = SHA256()
                var offset: Int64 = 0
                func send(last: Bool) throws {
                    let end = offset + Int64(block.count)
                    if expected > 0 && (end > expected || (last && end != expected)) {
                        throw Problem(text: "The original changed size during transfer.")
                    }
                    hasher.update(data: block)
                    var h: [String: Any] = ["op": "chunk", "id": id, "idx": idx, "offset": offset,
                                            "total": last ? end : expected, "last": last]
                    if last { h["sha256"] = hasher.finalize().map { String(format: "%02x", $0) }.joined() }
                    _ = try call(h, payload: block)
                    offset = end
                    block.removeAll(keepingCapacity: true)
                    say("Sending original", "\(r.originalFilename) · \(ByteCountFormatter.string(fromByteCount: end, countStyle: .file))")
                }
                let options = PHAssetResourceRequestOptions()
                options.isNetworkAccessAllowed = false
                let done = DispatchSemaphore(value: 0)
                var failure: Error?
                PHAssetResourceManager.default().requestData(for: r, options: options) { data in
                    guard failure == nil else { return }
                    do {
                        var i = data.startIndex
                        while i < data.endIndex {
                            if block.count == blockSize { try autoreleasepool { try send(last: false) } }
                            let j = i + min(blockSize - block.count, data.endIndex - i)
                            block.append(data[i..<j])
                            i = j
                        }
                    } catch { failure = error }
                } completionHandler: { error in
                    if let error { failure = error }
                    done.signal()
                }
                done.wait()
                if let failure { throw failure }
                try autoreleasepool { try send(last: true) }
            } catch {
                problem = error.localizedDescription
                break
            }
        }
        var done: [String: Any] = ["op": "fetched", "id": id]
        if let problem { done["error"] = problem }
        _ = try? call(done)
        say("Connected", "Waiting for the Mac. Keep this screen open.")
    }
}

// MARK: - changes

/// The only code in this app that changes the photo library. Each function runs for one command
/// from the Mac, sent after you press Apply there, and reports what the library looks like afterwards
/// rather than what it hoped to do. Nothing here is ever repeated on a guess: a change whose outcome
/// is not known is reported as such.
extension Agent {
    private struct Refusal: Error {
        let text: String
        var cancelled = false
        var ambiguous = false
        var storageRoom: Int64?
    }

    private final class Beat {
        private let lock = NSLock()
        private var on = true
        var isOn: Bool { lock.lock(); defer { lock.unlock() }; return on }
        func stop() { lock.lock(); on = false; lock.unlock() }
    }

    private func exactText(_ error: Error) -> String {
        if let r = error as? Refusal { return r.text }
        if let p = error as? Problem { return p.text }
        let ns = error as NSError
        return "\(ns.localizedDescription) [\(ns.domain) \(ns.code)]"
    }

    private var limitedAccess: Bool { PHPhotoLibrary.authorizationStatus(for: .readWrite) == .limited }

    /// Persist the intent before entering PhotoKit, then the placeholder ID inside the change block.
    /// If the process dies between those writes, the old intent prevents another creation.
    private struct ChangeJournal {
        let file: URL
        let legacyKey: String

        init(_ tag: String) throws {
            let fm = FileManager.default
            let root = try fm.url(for: .applicationSupportDirectory, in: .userDomainMask, appropriateFor: nil, create: true)
                .appendingPathComponent("PhotoChanges", isDirectory: true)
            try fm.createDirectory(at: root, withIntermediateDirectories: true)
            let key = SHA256.hash(data: Data(tag.utf8)).map { String(format: "%02x", $0) }.joined()
            file = root.appendingPathComponent(key)
            legacyKey = "change.\(tag)"
        }

        func read() throws -> [String: String]? {
            do { return try JSONDecoder().decode([String: String].self, from: Data(contentsOf: file)) }
            catch let error as CocoaError where error.code == .fileReadNoSuchFile {
                return UserDefaults.standard.dictionary(forKey: legacyKey)?.compactMapValues { $0 as? String }
            } catch { throw Refusal(text: "The saved change record cannot be read.", ambiguous: true) }
        }

        func save(_ entry: [String: String]) throws {
            try JSONEncoder().encode(entry).write(to: file, options: .atomic)
        }

        func refused() throws {
            try FileManager.default.removeItem(at: file)
        }
    }

    private func handleApply(_ cmd: [String: Any]) {
        var reply: [String: Any] = ["op": "applied", "step": cmd["step"] as? String ?? ""]
        var payload = Data()
        // A change can take a while, and removing waits for your tap. Tell the Mac we are still here.
        let beat = Beat()
        if let url = base {
            Thread.detachNewThread { [weak self] in
                while beat.isOn {
                    Thread.sleep(forTimeInterval: 10)
                    if beat.isOn { self?.ping(url) }
                }
            }
        }
        do {
            switch cmd["op"] as? String {
            case "check": (reply, payload) = try check(cmd, reply)
            case "album": reply.merge(try makeAlbum(cmd)) { $1 }
            case "merge": (reply, payload) = try mergeInto(cmd, reply)
            case "import_video": reply.merge(try importVideo(cmd)) { $1 }
            case "delete": reply.merge(try remove(cmd)) { $1 }
            default: throw Refusal(text: "This version of Framekeep Link does not know that change.")
            }
            if reply["ok"] == nil { reply["ok"] = true }
        } catch {
            reply["ok"] = false
            reply["error"] = exactText(error)
            if cmd["op"] as? String == "import_video", let tag = cmd["tag"] as? String {
                // The Mac may assign a fresh tag after an ordinary failure. Retain the tag whenever
                // this request could already have created a Photos item, including on a later retry.
                do {
                    if try ChangeJournal(tag).read() != nil { reply["ambiguous"] = true }
                } catch { reply["ambiguous"] = true }
            }
            if let r = error as? Refusal {
                if r.cancelled { reply["cancelled"] = true }
                if r.ambiguous { reply["ambiguous"] = true }
                if let room = r.storageRoom, reply["ambiguous"] as? Bool != true {
                    reply["storage_device"] = "iPhone"
                    reply["batch_room"] = room
                }
            }
        }
        beat.stop()
        reply["access"] = limitedAccess ? "limited" : "full"
        // Only the answer is sent again if the Mac does not hear it. The change itself is never repeated.
        for attempt in 0..<6 {
            if (try? call(reply, payload: payload)) != nil { break }
            if attempt >= 1 { base = nil }
            Thread.sleep(forTimeInterval: 3)
        }
        say("Connected", "Waiting for the Mac. Keep this screen open.")
    }

    private func ping(_ url: URL) {
        guard let key,
              let json = try? JSONSerialization.data(withJSONObject: ["op": "ping", "ts": Date().timeIntervalSince1970])
        else { return }
        var plain = Data()
        var n = UInt32(json.count).bigEndian
        plain.append(Data(bytes: &n, count: 4))
        plain.append(json)
        guard let sealed = try? AES.GCM.seal(plain, using: key).combined else { return }
        var req = URLRequest(url: url, timeoutInterval: 8)
        req.httpMethod = "POST"
        req.httpBody = sealed
        session.dataTask(with: req).resume()
    }

    private func assets(_ ids: [String]) -> [String: PHAsset] {
        let o = PHFetchOptions()
        o.includeAssetSourceTypes = [.typeUserLibrary]
        var out: [String: PHAsset] = [:]
        PHAsset.fetchAssets(withLocalIdentifiers: ids, options: o).enumerateObjects { a, _, _ in out[a.localIdentifier] = a }
        return out
    }

    private func members(_ c: PHAssetCollection) -> Set<String> {
        var out = Set<String>()
        PHAsset.fetchAssets(in: c, options: nil).enumerateObjects { a, _, _ in out.insert(a.localIdentifier) }
        return out
    }

    private func change(_ block: @escaping () -> Void) throws {
        try PHPhotoLibrary.shared().performChangesAndWait(block)
    }

    // MARK: check (reads only)

    /// The current state of the items a change is about to touch, in the same form as the listing.
    private func check(_ cmd: [String: Any], _ reply: [String: Any]) throws -> ([String: Any], Data) {
        say("Working", "Checking items before a change.")
        let ids = cmd["ids"] as? [String] ?? []
        let found = assets(ids)
        let albums = albumMap()
        var out = reply
        out["missing"] = ids.filter { found[$0] == nil }
        let records = ids.compactMap { id in found[id].map { record($0, albums) } }
        return (out, try JSONSerialization.data(withJSONObject: records))
    }

    // MARK: a new album

    /// Always a new album, even when one with the same name exists. Never touches a shared album.
    private func makeAlbum(_ cmd: [String: Any]) throws -> [String: Any] {
        let name = cmd["name"] as? String ?? "", tag = cmd["tag"] as? String ?? ""
        let ids = cmd["ids"] as? [String] ?? []
        guard !name.isEmpty, !tag.isEmpty else { throw Refusal(text: "The album has no name.") }
        let found = assets(ids)
        let wanted = ids.compactMap { found[$0] }
        guard !wanted.isEmpty else { throw Refusal(text: "None of its items are in the library this app can see.") }
        say("Working", "Creating the album \(name).")

        guard wanted.count == ids.count else { throw Refusal(text: "Some reviewed album members are no longer visible.") }
        let journal = try ChangeJournal(tag)
        let album: PHAssetCollection
        let reused: Bool
        if let entry = try journal.read() {
            guard let id = entry["id"],
                  let previous = PHAssetCollection.fetchAssetCollections(withLocalIdentifiers: [id], options: nil).firstObject,
                  previous.assetCollectionSubtype == .albumRegular else {
                throw Refusal(text: "The album from the earlier attempt cannot be confirmed by its Photos ID.", ambiguous: true)
            }
            album = previous
            reused = true
            let have = members(album)
            let rest = wanted.filter { !have.contains($0.localIdentifier) }
            if !rest.isEmpty {
                try change { PHAssetCollectionChangeRequest(for: album)?.addAssets(rest as NSArray) }
            }
        } else {
            try journal.save(["state": "pending"])
            var placeholder: PHObjectPlaceholder?
            do {
                try change {
                    let r = PHAssetCollectionChangeRequest.creationRequestForAssetCollection(withTitle: name)
                    r.addAssets(wanted as NSArray)
                    placeholder = r.placeholderForCreatedAssetCollection
                    if let id = placeholder?.localIdentifier { try? journal.save(["id": id]) }
                }
            } catch {
                try journal.refused()
                throw error
            }
            guard let id = placeholder?.localIdentifier else {
                throw Refusal(text: "Photos accepted the album but its ID is unknown.", ambiguous: true)
            }
            try journal.save(["id": id])
            guard let made = PHAssetCollection.fetchAssetCollections(withLocalIdentifiers: [id], options: nil).firstObject else {
                throw Refusal(text: "The saved album is currently unavailable.", ambiguous: true)
            }
            album = made
            reused = false
        }
        guard Set(ids).isSubset(of: members(album)) else {
            throw Refusal(text: "Photos did not confirm every reviewed album member. The same album will be checked on retry.")
        }
        return ["album_id": album.localIdentifier, "reused": reused, "wanted": ids.count, "added": ids.count]
    }

    // MARK: carry albums and favourite over to the copy that stays

    /// Only ever adds: the surviving copy joins albums and may become a favourite. Safe to repeat.
    private func mergeInto(_ cmd: [String: Any], _ reply: [String: Any]) throws -> ([String: Any], Data) {
        guard let keep = asset(cmd["survivor"] as? String ?? "") else {
            throw Refusal(text: "The copy that should stay is no longer in the library.")
        }
        let favourite = cmd["favorite"] as? Bool ?? false
        let ids = cmd["album_ids"] as? [String] ?? []
        var albums: [PHAssetCollection] = []
        PHAssetCollection.fetchAssetCollections(withLocalIdentifiers: ids, options: nil).enumerateObjects { c, _, _ in
            if c.assetCollectionType == .album, c.assetCollectionSubtype == .albumRegular { albums.append(c) }
        }
        say("Working", "Moving albums onto the copy that stays.")
        try change {
            if favourite, !keep.isFavorite { PHAssetChangeRequest(for: keep).isFavorite = true }
            for c in albums where c.canPerform(.addContent) {
                PHAssetCollectionChangeRequest(for: c)?.addAssets([keep] as NSArray)
            }
        }
        var out = reply
        out["added"] = albums.filter { members($0).contains(keep.localIdentifier) }.map(\.localIdentifier)
        guard let fresh = asset(keep.localIdentifier) else { throw Refusal(text: "The survivor is no longer visible.") }
        out["favorite"] = fresh.isFavorite
        if favourite, !fresh.isFavorite { throw Refusal(text: "The favourite mark could not be set on the copy that stays.") }
        return (out, try JSONSerialization.data(withJSONObject: [record(fresh, albumMap())]))
    }

    // MARK: a smaller copy of a video

    /// Saves a smaller copy made on the Mac as a new item beside the original: same capture date,
    /// place, favourite mark and albums. The original is not touched here.
    private func importVideo(_ cmd: [String: Any]) throws -> [String: Any] {
        let tag = cmd["tag"] as? String ?? ""
        let token = cmd["token"] as? String ?? tag
        let name = cmd["name"] as? String ?? "video-\(tag).mov"
        let total = (cmd["total"] as? NSNumber)?.int64Value ?? 0
        guard !tag.isEmpty, let orig = asset(cmd["original"] as? String ?? ""), !orig.isHidden else {
            throw Refusal(text: "The original is no longer in the library.")
        }
        guard orig.mediaType == .video else { throw Refusal(text: "The original is not a video.") }
        if let want = (cmd["expect_modified"] as? NSNumber)?.doubleValue,
           abs((orig.modificationDate?.timeIntervalSince1970 ?? 0) - want) > 0.001 {
            throw Refusal(text: "The original changed on the phone after you reviewed it.")
        }

        let journal = try ChangeJournal(tag)
        var copy: PHAsset?
        if let entry = try journal.read() {
            guard entry["original"] == nil || entry["original"] == orig.localIdentifier else {
                throw Refusal(text: "This change record belongs to another original.", ambiguous: true)
            }
            if let id = entry["id"] {
                copy = asset(id)
            } else {
                let found = strays(name: name, like: orig)
                if found.count == 1 { copy = found[0] }
            }
            guard let copy, copy.localIdentifier != orig.localIdentifier, !copy.isHidden,
                  let digest = cmd["sha256"] as? String, matchesReplacement(copy, original: orig, sha256: digest) else {
                throw Refusal(text: "The earlier save cannot be verified against the reviewed copy. Check its result in Photos.", ambiguous: true)
            }
            do { try journal.save(["id": copy.localIdentifier, "original": orig.localIdentifier]) }
            catch { throw Refusal(text: "The earlier save record could not be updated.", ambiguous: true) }
        }
        let reused = copy != nil

        if copy == nil {
            guard total > 0 else { throw Refusal(text: "The smaller copy has no size.") }
            let space = storageWindow(starting: true)
            guard total <= space.room / 2 else {
                throw Refusal(text: "Paused because the iPhone needs more space for the smaller copy.", storageRoom: space.room)
            }
            let fm = FileManager.default
            let dir = fm.temporaryDirectory.appendingPathComponent("CleanerLinkTransfers", isDirectory: true)
            try fm.createDirectory(at: dir, withIntermediateDirectories: true)
            let file = dir.appendingPathComponent(UUID().uuidString).appendingPathExtension("mov")
            defer { try? fm.removeItem(at: file) }
            guard fm.createFile(atPath: file.path, contents: nil) else {
                throw Refusal(text: "Unable to stage the smaller copy.")
            }
            var hasher = SHA256()
            var offset: Int64 = 0
            do {
                let out = try FileHandle(forWritingTo: file)
                defer { try? out.close() }
                while offset < total {
                    try autoreleasepool {
                        let (h, block) = try call(["op": "download", "token": token, "offset": offset], timeout: 120)
                        guard (h["total"] as? NSNumber)?.int64Value == total,
                              (h["offset"] as? NSNumber)?.int64Value == offset,
                              !block.isEmpty, block.count <= 4 << 20, Int64(block.count) <= total - offset,
                              h["last"] as? Bool == (offset + Int64(block.count) == total) else {
                            throw Refusal(text: "The download no longer matches its reviewed size.")
                        }
                        try out.write(contentsOf: block)
                        hasher.update(data: block)
                        offset += Int64(block.count)
                        say("Working", "Receiving a smaller copy from the Mac: \(offset * 100 / max(total, 1))%")
                    }
                }
            }
            let digest = hasher.finalize().map { String(format: "%02x", $0) }.joined()
            guard offset == total, digest == cmd["sha256"] as? String else {
                throw Refusal(text: "The smaller copy did not arrive intact, so it was not saved.")
            }

            guard let source = asset(orig.localIdentifier), !source.isHidden,
                  source.modificationDate == orig.modificationDate, source.isFavorite == orig.isFavorite else {
                throw Refusal(text: "The original changed while its smaller copy was transferring.")
            }
            say("Working", "Saving the smaller copy to your library.")
            try journal.save(["state": "pending", "original": orig.localIdentifier])
            // Charge the persistent Photos copy before the mutation, even if our process is killed.
            let defaults = UserDefaults.standard
            let previousCharge = defaults.dictionary(forKey: "pendingPhotosBytes")
            defaults.set(["observed": space.observed, "estimated": space.estimated - total], forKey: "pendingPhotosBytes")
            guard defaults.synchronize() else {
                try journal.refused()
                throw Refusal(text: "The iPhone could not save the storage reservation.")
            }
            var placeholder: PHObjectPlaceholder?
            do {
                try change {
                    let r = PHAssetCreationRequest.forAsset()
                    let o = PHAssetResourceCreationOptions()
                    o.originalFilename = name
                    o.shouldMoveFile = true          // no second temporary copy on the phone
                    r.addResource(with: .video, fileURL: file, options: o)
                    r.creationDate = orig.creationDate   // so it sits where the original sits, not at "today"
                    r.location = orig.location
                    r.isFavorite = orig.isFavorite
                    placeholder = r.placeholderForCreatedAsset
                    if let id = placeholder?.localIdentifier { try? journal.save(["id": id, "original": orig.localIdentifier]) }
                }
            } catch {
                defaults.set(previousCharge, forKey: "pendingPhotosBytes")
                try journal.refused()
                throw error
            }
            guard let id = placeholder?.localIdentifier else {
                throw Refusal(text: "Photos saved the copy but did not say which item it is.", ambiguous: true)
            }
            do { try journal.save(["id": id, "original": orig.localIdentifier]) }
            catch { throw Refusal(text: "The copy was saved but its ID could not be recorded.", ambiguous: true) }
            guard let a = asset(id) else {
                throw Refusal(text: "The copy was saved but this app cannot see it. With limited photo access, allow full access or add it to the selection.", ambiguous: true)
            }
            copy = a
        }
        guard let copy else { throw Refusal(text: "The copy could not be found.", ambiguous: true) }

        // The original's own albums. A failure here leaves the copy in place and is reported by name.
        let albums = regularAlbums(orig)
        let existing = regularAlbumIDs(copy)
        let missing = albums.filter { !existing.contains($0.localIdentifier) && $0.canPerform(.addContent) }
        if !missing.isEmpty {
            // Report even a refused change by reading back the actual memberships below.
            try? change {
                for c in missing { PHAssetCollectionChangeRequest(for: c)?.addAssets([copy] as NSArray) }
            }
        }

        // Read it back from the library, as a fresh fetch, and report what is actually there.
        guard let fresh = asset(copy.localIdentifier) else {
            throw Refusal(text: "The saved copy is no longer visible.", ambiguous: true)
        }
        guard let source = asset(orig.localIdentifier), source.modificationDate == orig.modificationDate,
              !source.isHidden, !fresh.isHidden else {
            throw Refusal(text: "The source or its saved copy changed during verification.", ambiguous: true)
        }
        let finalAlbums = regularAlbumIDs(fresh)
        let currentAlbums = regularAlbums(source)
        let added = currentAlbums.filter { finalAlbums.contains($0.localIdentifier) }.map { $0.localizedTitle ?? "Untitled" }
        let failedTitles = currentAlbums.filter { !finalAlbums.contains($0.localIdentifier) }.map { $0.localizedTitle ?? "Untitled" }
        let opened = reopen(fresh)
        var new: [String: Any] = [
            "id": fresh.localIdentifier, "duration": fresh.duration, "w": fresh.pixelWidth, "h": fresh.pixelHeight,
            "favorite": fresh.isFavorite, "playable": opened.playable, "audio_tracks": opened.audio,
            "size": PHAssetResource.assetResources(for: fresh).reduce(Int64(0)) { $0 + size($1) },
            "name": PHAssetResource.assetResources(for: fresh).first?.originalFilename ?? "",
        ]
        if let t = fresh.creationDate { new["created"] = t.timeIntervalSince1970 }
        if let t = fresh.modificationDate { new["modified"] = t.timeIntervalSince1970 }
        if let l = fresh.location { new["lat"] = l.coordinate.latitude; new["lon"] = l.coordinate.longitude }
        return ["new": new, "reused": reused, "albums_added": added, "albums_failed": failedTitles]
    }

    /// Videos carrying this job's tag in their file name, taken at the original's moment.
    private func strays(name: String, like orig: PHAsset) -> [PHAsset] {
        let o = PHFetchOptions()
        o.includeAssetSourceTypes = [.typeUserLibrary]
        if let t = orig.creationDate {
            o.predicate = NSPredicate(format: "creationDate >= %@ AND creationDate <= %@",
                                      t.addingTimeInterval(-1) as NSDate, t.addingTimeInterval(1) as NSDate)
        }
        var out: [PHAsset] = []
        PHAsset.fetchAssets(with: .video, options: o).enumerateObjects { a, _, _ in
            if a.localIdentifier != orig.localIdentifier,
               PHAssetResource.assetResources(for: a).contains(where: { $0.originalFilename == name }) {
                out.append(a)
            }
        }
        return out
    }

    /// Opens the saved item the way a player would, and says whether it can play and how many sound tracks it has.
    private func reopen(_ a: PHAsset) -> (playable: Bool, audio: Int) {
        let o = PHVideoRequestOptions()
        o.version = .current
        o.isNetworkAccessAllowed = false
        let sem = DispatchSemaphore(value: 0)
        var ok = false
        var audio = 0
        PHImageManager.default().requestAVAsset(forVideo: a, options: o) { av, _, _ in
            ok = (av?.isPlayable ?? false) && !(av?.tracks(withMediaType: .video).isEmpty ?? true)
            audio = av?.tracks(withMediaType: .audio).count ?? 0
            sem.signal()
        }
        _ = sem.wait(timeout: .now() + 60)
        return (ok, audio)
    }

    /// Read the replacement on the phone before retiring its original. No media goes over the link.
    private func matchesReplacement(_ copy: PHAsset, original: PHAsset, sha256: String) -> Bool {
        let resources = PHAssetResource.assetResources(for: copy)
        guard copy.mediaType == .video, resources.count == 1, let file = resources.first, file.type == .video,
              copy.creationDate == original.creationDate,
              copy.location?.coordinate.latitude == original.location?.coordinate.latitude,
              copy.location?.coordinate.longitude == original.location?.coordinate.longitude,
              !original.isFavorite || copy.isFavorite else { return false }
        var hash = SHA256()
        let done = DispatchSemaphore(value: 0)
        var failure: Error?
        let manager = PHAssetResourceManager.default()
        let request = manager.requestData(for: file, options: nil) { hash.update(data: $0) } completionHandler: { error in
            failure = error
            done.signal()
        }
        guard done.wait(timeout: .now() + 120) == .success else {
            manager.cancelDataRequest(request)
            return false
        }
        return failure == nil && hash.finalize().map { String(format: "%02x", $0) }.joined() == sha256
    }

    private func regularAlbums(_ asset: PHAsset) -> [PHAssetCollection] {
        var albums: [PHAssetCollection] = []
        PHAssetCollection.fetchAssetCollectionsContaining(asset, with: .album, options: nil).enumerateObjects { c, _, _ in
            if c.assetCollectionSubtype == .albumRegular { albums.append(c) }
        }
        return albums
    }

    private func regularAlbumIDs(_ asset: PHAsset) -> Set<String> {
        Set(regularAlbums(asset).map(\.localIdentifier))
    }

    // MARK: removing

    /// One request for the whole batch, so the system asks you once. Declining removes nothing.
    /// Removed items go to Recently Deleted, where they stay until you empty it.
    private func remove(_ cmd: [String: Any]) throws -> [String: Any] {
        let ids = cmd["ids"] as? [String] ?? []
        let expect = cmd["expect"] as? [String: Any] ?? [:]
        let survivors = cmd["survivors"] as? [String: String] ?? [:]
        let digests = cmd["digests"] as? [String: String] ?? [:]
        let bounded = cmd["bounded"] as? Bool == true
        guard !bounded || (cmd["group_survivors"] is [String: [String]]
                           && cmd["survivor_expect"] is [String: Any]
                           && cmd["survivors"] is [String: String] && cmd["digests"] is [String: String]) else {
            throw Refusal(text: "The Mac's batch is missing its reviewed survivor checks.")
        }
        let groups = cmd["group_survivors"] as? [String: [String]] ?? [:]
        let survivorExpect = cmd["survivor_expect"] as? [String: Any] ?? [:]
        let survivorIDs = Set(survivors.values).union(groups.values.flatMap { $0 }).subtracting(ids)
        // Hash first. A large batch can take time, so fetch source and survivor state again
        // once every digest is known and immediately before preparing the deletion request.
        var verified = Set<String>()
        for (id, digest) in digests {
            if let target = survivors[id], survivorIDs.contains(target),
               let source = asset(id), let replacement = asset(target),
               matchesReplacement(replacement, original: source, sha256: digest) {
                verified.insert(id)
            }
        }
        let staying = assets(Array(survivorIDs))
        func current(_ asset: PHAsset, _ expected: Any?) -> Bool {
            guard let expected else { return !bounded }
            if expected is NSNull { return asset.modificationDate == nil }
            guard let number = expected as? NSNumber, let date = asset.modificationDate else { return false }
            return abs(date.timeIntervalSince1970 - number.doubleValue) <= 0.001
        }
        func checkedSurvivor(_ id: String) -> PHAsset? {
            guard let a = staying[id], !a.isHidden else { return nil }
            if cmd["survivor_expect"] != nil && !current(a, survivorExpect[id]) { return nil }
            return a
        }
        let found = assets(ids)
        var go: [PHAsset] = []
        var skipped: [[String: Any]] = []
        for id in ids {
            guard let a = found[id] else {
                skipped.append(["id": id, "why": "It is no longer in the library this app can see."])
                continue
            }
            if a.isHidden || !current(a, expect[id]) {
                skipped.append(["id": id, "why": "It changed on the phone after you reviewed it."])
                continue
            }
            if let witnesses = groups[id], witnesses.isEmpty || !witnesses.allSatisfy({ checkedSurvivor($0) != nil }) {
                skipped.append(["id": id, "why": "A reviewed group survivor is unavailable, changed or also selected."])
                continue
            }
            if let survivor = survivors[id] {
                guard let copy = checkedSurvivor(survivor) else {
                    skipped.append(["id": id, "why": "The item that should stay is missing or also selected."])
                    continue
                }
                guard (!a.isFavorite || copy.isFavorite), regularAlbumIDs(a).isSubset(of: regularAlbumIDs(copy)) else {
                    skipped.append(["id": id, "why": "The surviving copy is missing an album or favourite mark."])
                    continue
                }
                if digests[id] != nil && !verified.contains(id) {
                    skipped.append(["id": id, "why": "The smaller copy could not be verified on the phone."])
                    continue
                }
            } else if digests[id] != nil {
                skipped.append(["id": id, "why": "The verified replacement is missing."])
                continue
            }
            guard a.canPerform(.delete) else {
                skipped.append(["id": id, "why": "The phone does not allow this item to be removed."])
                continue
            }
            go.append(a)
        }
        guard !go.isEmpty else { return ["deleted": [String](), "skipped": skipped] }

        say("Confirm on this phone", "Tap Delete to remove \(go.count) item\(go.count == 1 ? "" : "s"). They go to Recently Deleted.")
        var failure: Error?
        do { try change { PHAssetChangeRequest.deleteAssets(go as NSArray) } } catch { failure = error }

        // Whatever Photos answered, look again and report what is really gone.
        let still = assets(go.map(\.localIdentifier))
        let deleted = go.map(\.localIdentifier).filter { still[$0] == nil }
        if deleted.isEmpty, let failure {
            let ns = failure as NSError
            let declined = ns.domain == PHPhotosErrorDomain && ns.code == PHPhotosError.Code.userCancelled.rawValue
            throw Refusal(text: exactText(failure), cancelled: declined)
        }
        for a in go where still[a.localIdentifier] != nil {
            skipped.append(["id": a.localIdentifier, "why": "The phone did not remove it."])
        }
        return ["deleted": deleted, "skipped": skipped]
    }
}
