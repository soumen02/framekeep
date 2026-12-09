// Makes a smaller copy of a video with Apple's own encoder. An HDR clip stays HDR (10-bit, with
// Dolby Vision); a standard clip stays standard. Colour is whatever the source says it is.
// usage: hdrcopy <source> <output> <video bits per second> [max frames per second, 0 = keep] [shorter side, 0 = keep]
// Every track that is not the picture (sound, the phone's own data tracks) is copied across untouched.
import AVFoundation
import VideoToolbox

let args = CommandLine.arguments
let src = URL(fileURLWithPath: args[1]), dst = URL(fileURLWithPath: args[2])
let bitrate = Int(args[3]) ?? 6_000_000
let maxFps = Double(args.count > 4 ? args[4] : "0") ?? 0
let shortSide = Double(args.count > 5 ? args[5] : "0") ?? 0
try? FileManager.default.removeItem(at: dst)
let asset = AVURLAsset(url: src)
let done = DispatchSemaphore(value: 0)
var report: [String: Any] = [:]

func pump(_ input: AVAssetWriterInput, _ output: AVAssetReaderTrackOutput, _ group: DispatchGroup, _ name: String, keep: @escaping (Int) -> Bool = { _ in true }) {
    group.enter()
    var n = 0
    input.requestMediaDataWhenReady(on: DispatchQueue(label: name)) {
        while input.isReadyForMoreMediaData {
            guard let s = output.copyNextSampleBuffer() else { input.markAsFinished(); group.leave(); return }
            n += 1
            if keep(n) { input.append(s) }
        }
    }
}

Task {
    do {
        let tracks = try await asset.load(.tracks)
        guard let vtrack = tracks.first(where: { $0.mediaType == .video }) else { throw NSError(domain: "hdrcopy", code: 1) }
        let size = try await vtrack.load(.naturalSize)
        let fps = Double(try await vtrack.load(.nominalFrameRate))
        let reader = try AVAssetReader(asset: asset)
        let writer = try AVAssetWriter(outputURL: dst, fileType: .mov)

        // The date, camera and place written into the file travel with it.
        var meta = try await asset.load(.metadata)
        for format in try await asset.load(.availableMetadataFormats) where format != .unknown {
            for item in try await asset.loadMetadata(for: format) where !meta.contains(where: { $0.identifier == item.identifier }) { meta.append(item) }
        }
        writer.metadata = meta
        report["container_metadata_items"] = meta.count

        // What the source says about its own colour decides everything: nothing is assumed.
        let desc = try await vtrack.load(.formatDescriptions).first!
        func ext(_ key: CFString) -> String? { CMFormatDescriptionGetExtension(desc, extensionKey: key) as? String }
        let primaries = ext(kCMFormatDescriptionExtension_ColorPrimaries)
        let transfer = ext(kCMFormatDescriptionExtension_TransferFunction)
        let matrix = ext(kCMFormatDescriptionExtension_YCbCrMatrix)
        let hdr = transfer == (kCMFormatDescriptionTransferFunction_ITU_R_2100_HLG as String)
            || transfer == (kCMFormatDescriptionTransferFunction_SMPTE_ST_2084_PQ as String)
        let depth = (CMFormatDescriptionGetExtension(desc, extensionKey: kCMFormatDescriptionExtension_BitsPerComponent) as? Int) ?? (hdr ? 10 : 8)
        let deep = hdr || depth > 8
        report["hdr"] = hdr
        report["bits"] = deep ? 10 : 8
        var scale = 1.0
        if shortSide > 0, Double(min(size.width, size.height)) > shortSide * 1.05 { scale = shortSide / Double(min(size.width, size.height)) }
        let outW = Int((Double(size.width) * scale / 2).rounded()) * 2, outH = Int((Double(size.height) * scale / 2).rounded()) * 2
        report["size"] = "\(outW)x\(outH)"

        let vout = AVAssetReaderTrackOutput(track: vtrack, outputSettings: [
            kCVPixelBufferPixelFormatTypeKey as String: deep ? kCVPixelFormatType_420YpCbCr10BiPlanarVideoRange
                                                             : kCVPixelFormatType_420YpCbCr8BiPlanarVideoRange])
        vout.alwaysCopiesSampleData = false
        reader.add(vout)
        var settings: [String: Any] = [
            AVVideoCodecKey: AVVideoCodecType.hevc,
            AVVideoWidthKey: outW, AVVideoHeightKey: outH,
            AVVideoScalingModeKey: AVVideoScalingModeResizeAspect,
            AVVideoCompressionPropertiesKey: [
                AVVideoAverageBitRateKey: bitrate,
                AVVideoProfileLevelKey: (deep ? kVTProfileLevel_HEVC_Main10_AutoLevel : kVTProfileLevel_HEVC_Main_AutoLevel) as String],
        ]
        if let primaries, let transfer, let matrix {
            settings[AVVideoColorPropertiesKey] = [AVVideoColorPrimariesKey: primaries, AVVideoTransferFunctionKey: transfer,
                                                   AVVideoYCbCrMatrixKey: matrix]
        }
        let vin = AVAssetWriterInput(mediaType: .video, outputSettings: settings)
        vin.transform = try await vtrack.load(.preferredTransform)
        vin.expectsMediaDataInRealTime = false
        vin.metadata = try await vtrack.load(.metadata)
        writer.add(vin)

        var copies: [(AVAssetWriterInput, AVAssetReaderTrackOutput, String)] = []
        var carried: [String] = [], dropped: [String] = []
        for t in tracks where t.trackID != vtrack.trackID {
            let kind = t.mediaType.rawValue
            let hint = try await t.load(.formatDescriptions).first
            let o = AVAssetReaderTrackOutput(track: t, outputSettings: nil)
            let i = AVAssetWriterInput(mediaType: t.mediaType, outputSettings: nil, sourceFormatHint: hint)
            if reader.canAdd(o), writer.canAdd(i) {
                reader.add(o); writer.add(i)
                copies.append((i, o, "t\(t.trackID)"))
                carried.append(kind)
            } else { dropped.append(kind) }
        }
        report["tracks_copied"] = carried
        report["tracks_not_copied"] = dropped

        guard reader.startReading(), writer.startWriting() else {
            throw reader.error ?? writer.error ?? NSError(domain: "hdrcopy", code: 2)
        }
        writer.startSession(atSourceTime: .zero)
        // Down to the asked frame rate by keeping one frame in every `step`: 60 to 30 keeps every other
        // one, 240 to 30 every eighth. Each kept frame stays at its own moment.
        let step = maxFps > 0 && fps > maxFps * 1.5 ? max(2, Int((fps / maxFps).rounded())) : 1
        let halve = step > 1
        let group = DispatchGroup()
        pump(vin, vout, group, "video") { n in step == 1 || n % step == 1 }
        for (i, o, name) in copies { pump(i, o, group, name) }
        await withCheckedContinuation { c in group.notify(queue: .global()) { c.resume() } }
        await writer.finishWriting()
        report["status"] = writer.status == .completed && reader.status == .completed ? "ok" : "failed"
        report["error"] = (writer.error ?? reader.error)?.localizedDescription ?? ""
        report["source_fps"] = fps
        report["halved"] = halve
        report["step"] = step
    } catch { report["status"] = "failed"; report["error"] = "\(error)" }
    done.signal()
}
done.wait()
print(String(data: try! JSONSerialization.data(withJSONObject: report, options: [.sortedKeys]), encoding: .utf8)!)
