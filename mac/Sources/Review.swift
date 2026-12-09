import AVKit
import SwiftUI

/// One thing at a time, worked entirely from the keyboard. The picture shown is already on this Mac,
/// so moving between items is instant; the original is fetched only when you zoom in or press play.
struct ReviewView: View {
    @EnvironmentObject var store: Store
    let session: ReviewSession
    @State private var panStart: CGSize?

    var body: some View {
        let unit = session.current, a = session.focused
        let choosing = session.grouped && unit.members.count > 1
        // On the left: what you are keeping from this group. It starts with the suggested one.
        let pins = choosing ? store.pinned(unit) : []
        let mine = Set(pins.map(\.id))
        let soft = choosing ? store.soft(unit)?.id : nil
        let chosen = choosing && !store.held(unit).isEmpty   // you have starred something yourself
        let beside = pins.filter { $0.id != a.id }
        VStack(spacing: 0) {
            header(unit)
            HStack(alignment: .top, spacing: 8) {
                if !beside.isEmpty {
                    HeldGrid(assets: beside, suggested: soft)
                        .transition(.opacity)
                }
                ReviewPane(asset: a, caption: a.id == soft ? "Suggested" : nil, active: true, star: mine.contains(a.id),
                           going: chosen && !mine.contains(a.id)).id(a.id)
                if a.isVideo { OptionsPanel(asset: a).frame(width: 310) }
            }
            .padding(.horizontal, 12)
            .animation(.easeOut(duration: 0.18), value: beside.map(\.id))
            .gesture(MagnifyGesture().onEnded { v in
                store.zoomScale = min(10, max(1.5, store.zoomScale * v.magnification))
                store.zoomed = true
            })
            .simultaneousGesture(DragGesture().onChanged { v in
                guard store.zoomed else { return }
                let from = panStart ?? store.pan
                panStart = from
                store.pan = CGSize(width: from.width + v.translation.width, height: from.height + v.translation.height)
            }.onEnded { _ in panStart = nil })
            if choosing { tally(unit) }
            filmstrip(unit)
            KeyLegend(keys: legend(a, choosing: choosing))
        }
        .background(Color(nsColor: .windowBackgroundColor))
    }

    /// The left hand's keys first, in the order they sit on the keyboard: A S D F, then W and E above.
    private func legend(_ a: Asset, choosing: Bool) -> [(String, String)] {
        var k: [(String, String)] = [("← →", choosing ? "photo" : "item")]
        if choosing {
            k += [("S", "star to keep"), ("D", "delete"),
                  ("A", "keep the starred, next group"),
                  ("W", "only this one"), ("E", "keep all"), ("↑ ↓", "group")]
        } else {
            k += [("S", "keep"), ("D", "delete")]
            if session.grouped { k += [("↑ ↓", "group")] }
        }
        k += [("L", "lock")]
        if a.isVideo {
            k += [("Space", "flip through the frames"), ("⇧ ← →", "frame"), ("P", "play the real clip"),
                  ("1–\(max(a.options?.count ?? 1, 1))", "compression"), ("0", "none"), ("T", "trial"), ("C", "compare")]
        }
        else { k += [("Space", a.kind == "live" ? "play" : "zoom"), ("⇧ arrows", "pan")] }
        return k + [("⌘C", "copy picture"), ("I", "copy ID"), ("Z", "undo"), ("Esc", "back")]
    }

    private func header(_ unit: ReviewUnit) -> some View {
        HStack(spacing: 12) {
            Button { store.endReview() } label: { Label("Back", systemImage: "chevron.left") }
            VStack(alignment: .leading, spacing: 1) {
                HStack(spacing: 8) {
                    Text(session.grouped ? (unit.title.isEmpty ? session.title : unit.title) : session.title).font(.headline)
                    Text(session.grouped
                         ? "Group \(session.index + 1) of \(session.units.count) · item \(session.focus + 1) of \(unit.members.count)"
                         : "\(session.focus + 1) of \(unit.members.count)")
                        .font(.callout).monospacedDigit().foregroundStyle(.secondary)
                }
                if session.grouped, !unit.reason.isEmpty {
                    Text(unit.reason).font(.caption).foregroundStyle(.secondary).lineLimit(1)
                }
            }
            // How the clip in front was shot, where it is always in view.
            if let tags = session.focused.tags, !tags.isEmpty {
                HStack(spacing: 5) {
                    ForEach(tags, id: \.self) { t in
                        Badge(t, t == "cropped by camera" ? .orange : t.hasPrefix("edited") ? .purple : ["Quick video", "Cinematic", "Slo-mo", "Time-lapse", "Screen recording", "ProRes", "Spatial"].contains(t) ? .blue : .secondary)
                    }
                }
            }
            Spacer()
            if session.grouped, unit.members.allSatisfy({ store.removing($0.id) }) {
                Label("Every item here is marked for deletion. One has to stay.", systemImage: "exclamationmark.triangle.fill")
                    .font(.callout).foregroundStyle(.orange)
            }
            Text(store.note).font(.callout).foregroundStyle(.orange)
            if let t = store.tray {
                Text("\(t.remove_count) to delete · \(sizeText(t.remove_bytes))").font(.callout).monospacedDigit().foregroundStyle(.secondary)
            }
        }
        .padding(.horizontal, 14).padding(.vertical, 8)
    }

    /// What will happen to this group, said before it happens.
    private func tally(_ unit: ReviewUnit) -> some View {
        let chosen = !store.held(unit).isEmpty
        let kept = store.pinned(unit)
        let gone = unit.members.filter { store.removing($0.id) }
        let open = store.undecided(unit).filter { !chosen || $0.id != unit.keeper }
        let size = { (list: [Asset]) in sizeText(list.reduce(0) { $0 + $1.bytes }) }
        return HStack(spacing: 14) {
            if !chosen, gone.isEmpty {
                Text("Star the others worth keeping (S); the unstarred go when you move on. Or press A to keep just the starred one.")
                    .foregroundStyle(.secondary)
            } else {
                if chosen {
                    Label("Keeping \(kept.count)", systemImage: "star.fill").foregroundStyle(.yellow)
                }
                if !gone.isEmpty {
                    Label("\(gone.count) to delete · \(size(gone))", systemImage: "trash.fill").foregroundStyle(.red)
                }
                if !open.isEmpty {
                    // Moving on settles a group you chose in. One you are only passing through waits for A.
                    if chosen {
                        Label("\(open.count) not starred · \(size(open)) · they go \(session.touched ? "when you move on" : "if you press A")",
                              systemImage: "trash").foregroundStyle(.secondary)
                    } else {
                        Text(session.touched ? "The other \(open.count) stay, kept when you move on"
                             : "\(open.count) not chosen yet").foregroundStyle(.secondary)
                    }
                }
            }
            Spacer(minLength: 0)
        }
        .font(.callout).monospacedDigit().lineLimit(1)
        .padding(.horizontal, 14).padding(.top, 6)
    }

    private func filmstrip(_ unit: ReviewUnit) -> some View {
        let choosing = session.grouped && unit.members.count > 1
        let mine = choosing ? Set(store.pinned(unit).map(\.id)) : []
        let chosen = choosing && !store.held(unit).isEmpty
        return ScrollViewReader { proxy in
            ScrollView(.horizontal) {
                LazyHStack(spacing: 6) {
                    ForEach(Array(unit.members.enumerated()), id: \.element.id) { i, m in
                        MediaTile(asset: m, selected: i == session.focus,
                                  star: choosing ? mine.contains(m.id) : m.id == unit.keeper,
                                  going: chosen && !mine.contains(m.id), small: true)
                            .frame(width: 74, height: 74)
                            .id(m.id)
                            .onTapGesture { store.focusMember(i) }
                            .contextMenu {
                                if session.grouped, unit.members.count > 1 { KeepMenu(asset: m, members: unit.members) } else { ChoiceMenu(asset: m) }
                                Divider()
                                PictureMenu(asset: m)
                            }
                    }
                }
                .padding(.horizontal, 12).padding(.vertical, 8)
            }
            .frame(height: 92)
            .onChange(of: session.focus) { _, f in
                if unit.members.indices.contains(f) { withAnimation(.easeOut(duration: 0.15)) { proxy.scrollTo(unit.members[f].id, anchor: .center) } }
            }
            .onChange(of: session.index) { _, _ in proxy.scrollTo(session.focused.id, anchor: .center) }
            .onAppear { proxy.scrollTo(session.focused.id, anchor: .center) }
        }
    }
}

/// The photos you are keeping from a group, side by side, so each new one is judged against all of them.
struct HeldGrid: View {
    let assets: [Asset]
    let suggested: Int?   // the one starred by the app rather than by you

    var body: some View {
        let shown = Array(assets.prefix(6))
        let tall = shown.filter { ($0.height ?? 0) > ($0.width ?? 0) }.count * 2 > shown.count
        let cols = shown.count == 1 ? 1 : shown.count == 2 ? (tall ? 2 : 1) : shown.count <= 4 ? 2 : (tall ? 3 : 2)
        let rows = stride(from: 0, to: shown.count, by: cols).map { Array(shown[$0 ..< min($0 + cols, shown.count)]) }
        VStack(alignment: .leading, spacing: 6) {
            ForEach(rows, id: \.first?.id) { row in
                HStack(alignment: .top, spacing: 6) {
                    ForEach(row) { a in
                        ReviewPane(asset: a, caption: a.id == suggested ? "Suggested" : nil, active: false, star: true, compact: shown.count > 1)
                            .id(a.id)
                            .transition(.scale(scale: 0.9).combined(with: .opacity))
                    }
                }
            }
            if assets.count > shown.count {
                Text("and \(assets.count - shown.count) more starred, in the strip below").font(.caption).foregroundStyle(.secondary)
            }
        }
    }
}

struct ReviewPane: View {
    @EnvironmentObject var store: Store
    let asset: Asset
    let caption: String?
    let active: Bool
    var star = false
    var going = false     // not starred, in a group where something is
    var compact = false   // one of several held side by side: the picture and little else
    @State private var full: NSImage?
    @State private var player: AVPlayer?
    @State private var frames: CGImage?   // the clip's frames, tiled in one image

    private var moving: Bool { asset.kind != "photo" }
    private var want: Bool { (moving && active && store.playing) || (!asset.isVideo && store.zoomed) }

    var body: some View {
        let d = store.decisions[asset.id]
        VStack(alignment: .leading, spacing: 5) {
            ZStack {
                Color.black
                if let player, active, store.playing || asset.isVideo {
                    PlayerSurface(player: player, controls: asset.isVideo ? .inline : .none)
                } else if active, let at = store.frameAt, let f = frame(at) {
                    // Looking through the clip by its frames. Nothing is fetched for this.
                    Image(decorative: f, scale: 1).resizable().interpolation(.high).aspectRatio(contentMode: .fit)
                } else {
                    Group {
                        if let full, store.zoomed { Image(nsImage: full).resizable().interpolation(.high).aspectRatio(contentMode: .fit) }
                        else { RemoteImage(url: asset.view, fill: false) }
                    }
                    .scaleEffect(store.zoomed && !asset.isVideo ? store.zoomScale : 1)
                    .offset(store.zoomed && !asset.isVideo ? store.pan : .zero)
                }
            }
            .clipShape(RoundedRectangle(cornerRadius: 8))
            .contextMenu { ChoiceMenu(asset: asset); Divider(); PictureMenu(asset: asset) }
            .overlay { if active, player == nil, frames != nil { skim } }
            .overlay(alignment: .topLeading) { banner(d) }
            .overlay(alignment: .bottomLeading) { if active, player == nil { place } }
            .overlay(RoundedRectangle(cornerRadius: 8).strokeBorder(edge(d), lineWidth: 3))
            if active, player == nil, frames != nil, let s = asset.sheet {
                filmRow(s.count)
            } else if asset.isVideo, asset.strip == true, !compact {
                // Eight frames from along the clip: enough to tell what it is without fetching it.
                RemoteImage(url: asset.stripURL, fill: false).frame(height: 62).frame(maxWidth: .infinity)
            }
            if compact {
                HStack(spacing: 5) {
                    if star { Image(systemName: "star.fill").foregroundStyle(.yellow) }
                    Text(([caption?.lowercased(), sizeText(asset.bytes)] + [asset.sharp.map { "sharpness \(Int($0))" }])
                        .compactMap { $0 }.joined(separator: " · "))
                        .foregroundStyle(.secondary)
                }
                .font(.caption).monospacedDigit().lineLimit(1)
            } else {
                HStack(spacing: 6) {
                    if star { Image(systemName: "star.fill").foregroundStyle(.yellow) }
                    Text(asset.key).font(.callout.weight(.medium)).lineLimit(1).truncationMode(.middle)
                    Button { store.copyID([asset]) } label: {
                        Text(verbatim: "#\(asset.id)").font(.caption.monospaced()).foregroundStyle(.secondary)
                            .padding(.horizontal, 6).padding(.vertical, 2)
                            .background(Color.gray.opacity(0.16), in: Capsule())
                    }
                    .buttonStyle(.plain).help("This item's ID. Click to copy it (I), then paste it wherever you want to point at this one.")
                    if let caption { Badge(caption, .yellow) }
                    if let n = asset.note { Badge(n, .green) }
                    if asset.favorite == 1 { Badge("favourite", .pink) }
                    if asset.edited == 1, !asset.isVideo { Badge("edited") }
                    ForEach(asset.albums ?? [], id: \.self) { Badge($0) }
                }
                Text([asset.facts, asset.codec?.uppercased(), dateText(asset.taken_at), asset.sharp.map { "sharpness \(Int($0))" }]
                    .compactMap { $0 }.filter { !$0.isEmpty }.joined(separator: " · "))
                    .font(.caption).monospacedDigit().foregroundStyle(.secondary).lineLimit(1)
            }
        }
        .padding(.bottom, 4)
        .opacity(active ? 1 : 0.92)
        .task(id: asset.sheet?.url) {
            guard active, let s = asset.sheet else { return }
            frames = await ImageCache.shared.load(s.url)?.cgImage(forProposedRect: nil, context: nil, hints: nil)
        }
        .task(id: want) {
            guard want else { return }
            guard let files = await store.original(asset.id, note: { s in if active { store.note = s } }) else { return }
            if !asset.isVideo, full == nil, let p = files["photo"] { full = NSImage(contentsOfFile: p) }
            if moving, active, player == nil, let v = files[asset.isVideo ? "video" : "paired_video"] {
                let p = AVPlayer(url: URL(fileURLWithPath: v))
                player = p
                store.activePlayer = p
                if store.playing { p.play() }
            }
        }
        .onChange(of: store.playing) { _, on in
            guard active, let player else { return }
            if on {
                if let end = player.currentItem?.duration.seconds, end.isFinite, player.currentTime().seconds >= end - 0.1 { player.seek(to: .zero) }
                player.play()
            } else { player.pause() }
        }
        .onDisappear { player?.pause() }
    }

    // MARK: the clip's frames

    private func frame(_ i: Int) -> CGImage? {
        guard let frames, let s = asset.sheet, i >= 0, i < s.count else { return nil }
        let down = (s.count + s.across - 1) / s.across
        let w = frames.width / s.across, h = frames.height / down
        return frames.cropping(to: CGRect(x: (i % s.across) * w, y: (i / s.across) * h, width: w, height: h))
    }

    private func at(_ x: CGFloat, of width: CGFloat) -> Int {
        let n = asset.sheet?.count ?? 1
        return min(n - 1, max(0, Int(x / max(width, 1) * CGFloat(n))))
    }

    /// Moving the pointer across the picture moves through the clip, the same as on a tile.
    private var skim: some View {
        GeometryReader { g in
            Color.clear.contentShape(Rectangle()).onContinuousHover { phase in
                if case .active(let p) = phase { store.showFrame(at(p.x, of: g.size.width)) }
            }
        }
    }

    /// Where in the clip the frame on screen is from.
    @ViewBuilder private var place: some View {
        if let i = store.frameAt, let n = asset.sheet?.count, let d = asset.duration {
            Text("\(durationText(d * (Double(i) + 0.5) / Double(n))) of \(durationText(d)) · frame \(i + 1) of \(n)"
                 + (store.flipping ? "" : " · nothing fetched"))
                .font(.caption.weight(.medium)).monospacedDigit().foregroundStyle(.white)
                .padding(.horizontal, 8).padding(.vertical, 4)
                .background(.black.opacity(0.6), in: Capsule()).padding(10)
        }
    }

    /// Every frame in a row under the picture: point at one, or click it, to see it large.
    private func filmRow(_ n: Int) -> some View {
        GeometryReader { g in
            let w = max(1, (g.size.width - CGFloat(n - 1)) / CGFloat(n))
            HStack(spacing: 1) {
                ForEach(0..<n, id: \.self) { i in
                    Group {
                        if let f = frame(i) { Image(decorative: f, scale: 1).resizable().aspectRatio(contentMode: .fill) } else { Color.gray.opacity(0.2) }
                    }
                    .frame(width: w, height: 62).clipped()
                    .overlay(Rectangle().strokeBorder(store.frameAt == i ? Color.accentColor : .clear, lineWidth: 2))
                    .opacity(store.frameAt == nil || store.frameAt == i ? 1 : 0.7)
                }
            }
            .contentShape(Rectangle())
            .onContinuousHover { phase in
                if case .active(let p) = phase { store.showFrame(at(p.x, of: g.size.width)) }
            }
        }
        .frame(height: 62)
        .clipShape(RoundedRectangle(cornerRadius: 5))
    }

    private func edge(_ d: Decision?) -> Color {
        switch d?.action {
        case "remove": .red
        case "protect": .green
        case "shrink": .blue
        default: active ? Color.accentColor.opacity(0.7) : .clear
        }
    }

    @ViewBuilder private func banner(_ d: Decision?) -> some View {
        let text: String? = switch d?.action {
        case "remove": d?.source == "preticked" ? "DELETE · exact copy, ticked for you" : "DELETE"
        case "protect": "LOCKED"
        case "keep": compact ? nil : "KEEP"
        case "shrink": (store.chosenOption(asset) != "asis" ? "COMPRESS" : asset.flag == "edited" ? "EDITED VERSION ONLY" : "ONLY THE VERSION YOU SEE")
            + (asset.option(store.chosenOption(asset)).map { " → \(sizeText($0.est_bytes))" } ?? "")
        default: going ? "NOT STARRED · on its way out" : nil
        }
        if let text {
            Text(text).font(.caption.weight(.bold)).foregroundStyle(.white)
                .padding(.horizontal, 9).padding(.vertical, 5)
                .background(d?.action == "remove" ? Color.red : d?.action == "shrink" ? .blue : d?.action == "protect" ? .green
                            : d == nil ? Color.black.opacity(0.65) : .gray, in: Capsule())
                .padding(10)
        }
    }
}

/// The ways one clip can be made smaller, with what each would save. Number keys choose.
struct OptionsPanel: View {
    @EnvironmentObject var store: Store
    let asset: Asset

    var body: some View {
        let chosen = store.chosenOption(asset)
        ScrollView {
            VStack(alignment: .leading, spacing: 6) {
                Text("Compression").font(.headline)
                Text("Now \(sizeText(asset.bytes)) · \(asset.flag == "cropped" ? "Quick video, cropped by the camera" : classLabel(asset.video_class))").font(.caption).foregroundStyle(.secondary)
                if let text = asset.flagText {
                    Label(text, systemImage: "flag.fill")
                        .font(.caption).foregroundStyle(.orange).fixedSize(horizontal: false, vertical: true).padding(.vertical, 4)
                }
                if (asset.options ?? []).isEmpty {
                    Label(asset.why_not ?? "This clip is left as it is.", systemImage: "hand.raised")
                        .font(.callout).foregroundStyle(.secondary).padding(.top, 6)
                } else {
                    row(key: "0", title: "Leave as it is", detail: nil, size: nil, on: chosen == nil, dim: false) { store.chooseOption(asset, nil) }
                    ForEach(Array((asset.options ?? []).enumerated()), id: \.element.key) { i, o in
                        row(key: "\(i + 1)", title: o.label + (o.key == asset.suggested ? "  · suggested" : ""),
                            detail: o.detail + (o.worth ? "" : " Little to gain."),
                            size: "about \(sizeText(o.est_bytes)) · \(Int((o.saving * 100).rounded()))% smaller",
                            on: chosen == o.key, dim: !o.worth) { store.chooseOption(asset, o.key) }
                        job(o)
                    }
                    Text("Sizes are estimates until a trial copy is made. Apply keeps the original unless you select removal after the copy is verified.")
                        .font(.caption2).foregroundStyle(.secondary).padding(.top, 4)
                    Button("Make a trial copy (T)") { store.trial(asset) }.controlSize(.small)
                }
            }
            .padding(12)
            .frame(maxWidth: .infinity, alignment: .leading)
        }
        .background(.background.secondary, in: RoundedRectangle(cornerRadius: 8))
    }

    private func row(key: String, title: String, detail: String?, size: String?, on: Bool, dim: Bool, pick: @escaping () -> Void) -> some View {
        HStack(alignment: .top, spacing: 8) {
            Text(key).font(.callout.weight(.bold).monospaced()).frame(width: 22, height: 22)
                .background(on ? Color.white.opacity(0.25) : Color.gray.opacity(0.2), in: RoundedRectangle(cornerRadius: 5))
            VStack(alignment: .leading, spacing: 2) {
                Text(title).font(.callout.weight(.medium))
                if let size { Text(size).font(.caption).monospacedDigit() }
                if let detail { Text(detail).font(.caption2).opacity(0.8).fixedSize(horizontal: false, vertical: true) }
            }
            Spacer(minLength: 0)
        }
        .padding(8)
        .foregroundStyle(on ? Color.white : dim ? Color.secondary : Color.primary)
        .background(on ? Color.blue : Color.clear, in: RoundedRectangle(cornerRadius: 8))
        .contentShape(Rectangle())
        .onTapGesture(perform: pick)
    }

    @ViewBuilder private func job(_ o: VideoOption) -> some View {
        if let j = asset.jobs?.first(where: { $0.preset == o.key }) {
            HStack(spacing: 6) {
                switch j.status {
                case "running":
                    ProgressView().controlSize(.small)
                    Text("Making a trial copy…")
                case "ready":
                    Image(systemName: "checkmark.seal.fill").foregroundStyle(.green)
                    Text("Measured \(sizeText(j.out_bytes)), \(Int(100 * (1 - Double(j.out_bytes ?? 0) / Double(max(asset.bytes, 1)))))% smaller")
                    Button("Compare (C)") { store.videoCompare = VideoPair(asset: asset, job: j) }.controlSize(.small)
                default:
                    Image(systemName: "exclamationmark.triangle").foregroundStyle(.orange)
                    Text(j.detail ?? j.status).lineLimit(3)
                }
            }
            .font(.caption).padding(.leading, 38)
        }
    }
}
