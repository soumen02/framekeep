import AVKit
import SwiftUI

/// Original and smaller copy, played and scrubbed together. Sound comes from the original.
struct VideoCompareView: View {
    @EnvironmentObject var store: Store
    @Environment(\.dismiss) var dismiss
    let pair: VideoPair
    @State private var a: AVPlayer?
    @State private var b: AVPlayer?
    @State private var playing = false
    @State private var position = 0.0
    @State private var note = ""
    private let clock = Timer.publish(every: 0.25, on: .main, in: .common).autoconnect()

    var body: some View {
        VStack(spacing: 8) {
            HStack {
                Text(pair.asset.key).font(.headline)
                Text(note).foregroundStyle(.orange)
                Spacer()
                Text("Space plays, ← → step 2 s, Return closes").font(.caption).foregroundStyle(.secondary)
                Button("Done") { dismiss() }.keyboardShortcut(.defaultAction)
            }
            HStack(spacing: 6) {
                side(a, "Original · \(sizeText(pair.asset.bytes))")
                side(b, "\(pair.asset.option(pair.job.preset)?.label ?? "Smaller") copy · \(sizeText(pair.job.out_bytes))")
            }
            HStack {
                Button { toggle() } label: { Image(systemName: playing ? "pause.fill" : "play.fill").frame(width: 22) }
                    .keyboardShortcut(.space, modifiers: [])
                Button("") { seek(max(0, position - 2)) }.keyboardShortcut(.leftArrow, modifiers: []).frame(width: 0).opacity(0)
                Button("") { seek(min(pair.asset.duration ?? 0, position + 2)) }.keyboardShortcut(.rightArrow, modifiers: []).frame(width: 0).opacity(0)
                Slider(value: Binding(get: { position }, set: { seek($0) }), in: 0...max(pair.asset.duration ?? 1, 0.1))
                Text(String(format: "%.1f s", position)).monospacedDigit().frame(width: 60, alignment: .trailing)
            }
        }
        .padding(12)
        .frame(minWidth: 1000, idealWidth: 1300, minHeight: 620, idealHeight: 760)
        .task {
            guard let files = await store.original(pair.asset.id, note: { note = $0 }), let v = files["video"],
                  let small = await store.derivedFile(pair.job) else { return }
            a = AVPlayer(url: URL(fileURLWithPath: v))
            let copy = AVPlayer(url: small)
            copy.isMuted = true
            b = copy
        }
        .onReceive(clock) { _ in
            guard let a, playing else { return }
            position = a.currentTime().seconds
            if a.rate == 0 { playing = false; b?.pause() }
        }
        .onDisappear { a?.pause(); b?.pause() }
    }

    func side(_ p: AVPlayer?, _ caption: String) -> some View {
        VStack(alignment: .leading, spacing: 4) {
            ZStack {
                Color.black
                if let p { PlayerSurface(player: p) } else { ProgressView() }
            }.clipShape(RoundedRectangle(cornerRadius: 6))
            Text(caption).font(.caption)
        }
    }

    func toggle() {
        guard let a, let b else { return }
        if playing { a.pause(); b.pause() } else {
            if let d = pair.asset.duration, position >= d - 0.1 { seek(0) }
            b.seek(to: a.currentTime(), toleranceBefore: .zero, toleranceAfter: .zero)
            a.play(); b.play()
        }
        playing.toggle()
    }

    func seek(_ t: Double) {
        position = t
        let time = CMTime(seconds: t, preferredTimescale: 600)
        a?.seek(to: time, toleranceBefore: .zero, toleranceAfter: .zero)
        b?.seek(to: time, toleranceBefore: .zero, toleranceAfter: .zero)
    }
}

/// A video surface. Without controls of its own, two of them can share one transport.
struct PlayerSurface: NSViewRepresentable {
    let player: AVPlayer
    var controls: AVPlayerViewControlsStyle = .none
    func makeNSView(context: Context) -> AVPlayerView {
        let v = AVPlayerView()
        v.controlsStyle = controls
        v.player = player
        return v
    }
    func updateNSView(_ v: AVPlayerView, context: Context) { v.player = player }
}
