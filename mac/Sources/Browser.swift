import AppKit
import SwiftUI

// MARK: pictures

/// Pictures come from the engine on this Mac. They are kept in memory so scrolling back is instant.
final class ImageCache {
    static let shared = ImageCache()
    private let cache = NSCache<NSURL, NSImage>()
    private let session: URLSession

    init() {
        cache.totalCostLimit = 600 << 20
        let c = URLSessionConfiguration.ephemeral
        c.httpMaximumConnectionsPerHost = 8
        c.timeoutIntervalForRequest = 20
        session = URLSession(configuration: c)
    }

    func cached(_ url: URL) -> NSImage? { cache.object(forKey: url as NSURL) }

    func load(_ url: URL) async -> NSImage? {
        if let hit = cached(url) { return hit }
        guard let (data, reply) = try? await session.data(from: url), (reply as? HTTPURLResponse)?.statusCode == 200,
              let image = NSImage(data: data), let rep = image.representations.first else { return nil }
        // A large view that came back small is a stand-in for one still on its way: use it, do not keep it.
        let standIn = url.path.hasPrefix("/view/") && max(rep.pixelsWide, rep.pixelsHigh) < 700
        if !standIn { cache.setObject(image, forKey: url as NSURL, cost: rep.pixelsWide * rep.pixelsHigh * 4) }
        return image
    }
}

/// A picture that always takes exactly the space it is given: it never spills over its neighbours.
struct RemoteImage: View {
    let url: URL
    var fill = true
    @State private var image: NSImage?

    var body: some View {
        Color.clear
            .overlay {
                if let image {
                    Image(nsImage: image).resizable().interpolation(.medium).aspectRatio(contentMode: fill ? .fill : .fit)
                } else if fill {
                    Color.gray.opacity(0.18)
                }
            }
            .clipped()
            .task(id: url) {
                image = ImageCache.shared.cached(url)
                var tries = 0
                while image == nil, tries < 6, !Task.isCancelled {
                    image = await ImageCache.shared.load(url)
                    if image == nil { try? await Task.sleep(nanoseconds: 2_500_000_000) }
                    tries += 1
                }
            }
    }
}

// MARK: one tile

struct MediaTile: View {
    @EnvironmentObject var store: Store
    let asset: Asset
    var selected = false
    var cursor = false
    var star = false
    var going = false       // in a group where something is starred, and this one is not
    var small = false       // a filmstrip tile: room for the size and little else
    @State private var frame: Int?
    @State private var strip: CGImage?

    var body: some View {
        let d = store.decisions[asset.id]
        Color.gray.opacity(0.12)
            .aspectRatio(1, contentMode: .fit)
            .overlay {
                if asset.pending {
                    // Known from the phone's listing only: size, date and kind, no picture yet.
                    VStack(spacing: 4) {
                        Image(systemName: asset.isVideo ? "video" : "photo").font(.title2)
                        Text("not read yet").font(.caption2)
                    }.foregroundStyle(.tertiary)
                } else if let frame, let cut = cut(frame) {
                    Image(decorative: cut, scale: 1).resizable().aspectRatio(contentMode: .fill)
                } else {
                    RemoteImage(url: asset.thumb)
                }
            }
            .overlay { if d?.action == "remove" { Color.red.opacity(0.3) } else if going, d == nil { Color.black.opacity(0.35) } }
            .clipped()
            .overlay(alignment: .topLeading) { kind }
            .overlay(alignment: .topTrailing) { if going, d == nil { mark("trash", Color.red.opacity(0.55), nil) } else { state(d) } }
            .overlay(alignment: .bottomLeading) { label(sizeText(asset.bytes)) }
            .overlay(alignment: .bottomTrailing) {
                if asset.isVideo, d == nil, !small, asset.potentialSaving > 0, let o = asset.option(asset.suggested) {
                    label("−\(Int((o.saving * 100).rounded()))%").help("About this much smaller if compressed (\(o.label)). An estimate.")
                } else if asset.flag != nil, d == nil, !small {
                    label(asset.flagLabel).help("Left alone unless you choose to compress it (C). " + (asset.flagText ?? ""))
                }
            }
            .overlay { if asset.isVideo, asset.strip == true { scrub } }
            .clipShape(RoundedRectangle(cornerRadius: 8))
            .overlay(RoundedRectangle(cornerRadius: 8)
                .strokeBorder(selected ? Color.accentColor : cursor ? Color.primary : .clear, lineWidth: selected ? 4 : 2))
            .overlay(RoundedRectangle(cornerRadius: 10).stroke(cursor && selected ? Color.primary : .clear, lineWidth: 1.5).padding(-3))
            .contentShape(Rectangle())
    }

    /// Moving the pointer across a video steps through eight frames taken along it. No fetching.
    private var scrub: some View {
        GeometryReader { g in
            Color.clear.contentShape(Rectangle()).onContinuousHover { phase in
                switch phase {
                case .active(let p):
                    frame = min(7, max(0, Int(p.x / max(g.size.width, 1) * 8)))
                    if strip == nil {
                        Task { strip = await ImageCache.shared.load(asset.stripURL)?.cgImage(forProposedRect: nil, context: nil, hints: nil) }
                    }
                case .ended: frame = nil
                }
            }
        }
    }

    private func cut(_ i: Int) -> CGImage? {
        guard let strip else { return nil }
        let w = strip.width / 8
        return strip.cropping(to: CGRect(x: w * i, y: 0, width: w, height: strip.height))
    }

    private func label(_ text: String) -> some View {
        Text(text).font(.caption2.weight(.medium)).monospacedDigit().foregroundStyle(.white)
            .padding(.horizontal, 5).padding(.vertical, 2)
            .background(.black.opacity(0.6), in: RoundedRectangle(cornerRadius: 4)).padding(5)
    }

    @ViewBuilder private var kind: some View {
        HStack(spacing: 3) {
            if star { Image(systemName: "star.fill").foregroundStyle(.yellow) }
            if asset.isVideo {
                Image(systemName: "video.fill")
                Text(durationText(asset.duration) + ((asset.taken_at ?? 0) > 0 && !small ? " · " + tileMonth.string(from: Date(timeIntervalSince1970: asset.taken_at ?? 0)) : ""))
            }
            if asset.kind == "live" { Image(systemName: "livephoto") }
            if asset.favorite == 1 { Image(systemName: "heart.fill") }
        }
        .font(.caption2.weight(.medium)).monospacedDigit().foregroundStyle(.white)
        .padding(.horizontal, 5).padding(.vertical, 2)
        .background(.black.opacity(star || asset.kind != "photo" || asset.favorite == 1 ? 0.6 : 0), in: RoundedRectangle(cornerRadius: 4))
        .padding(5)
    }

    @ViewBuilder private func state(_ d: Decision?) -> some View {
        switch d?.action {
        case "remove": mark("trash.fill", .red, d?.source == "preticked" ? "copy" : nil)
        case "protect": mark("lock.fill", .green, nil)
        case "keep": mark("checkmark", .gray, nil)
        case "shrink":
            mark("arrow.down.right.and.arrow.up.left", .blue,
                 asset.option(store.chosenOption(asset)).map { sizeText($0.est_bytes) })
        default: EmptyView()
        }
    }

    private func mark(_ icon: String, _ color: Color, _ text: String?) -> some View {
        HStack(spacing: 3) {
            Image(systemName: icon)
            if let text { Text(text).lineLimit(1).fixedSize() }
        }
        .font(.caption2.weight(.bold)).foregroundStyle(.white)
        .padding(.horizontal, 6).padding(.vertical, 4)
        .background(color, in: Capsule()).padding(5)
    }
}

// MARK: a grid you can select in

@MainActor
final class BrowserModel: ObservableObject {
    @Published var items: [Asset] = []
    @Published var selection: Set<Int> = []
    @Published var cursor = 0
    var anchor = 0
    var columns = 5
    var title = ""
    var videoMode = false
    weak var store: Store?

    func set(_ list: [Asset]) {
        items = list
        let ids = Set(list.map(\.id))
        selection = selection.intersection(ids)
        cursor = min(cursor, max(list.count - 1, 0))
    }

    func reset() {
        selection = []
        cursor = 0
        anchor = 0
    }

    /// What an action applies to: the selection, or the item under the cursor when nothing is selected.
    var targets: [Asset] {
        if selection.isEmpty { return items.indices.contains(cursor) ? [items[cursor]] : [] }
        return items.filter { selection.contains($0.id) }
    }

    func selectAll() { selection = Set(items.map(\.id)) }

    func click(_ i: Int) {
        guard items.indices.contains(i) else { return }
        let mods = NSEvent.modifierFlags
        if mods.contains(.shift) {
            selection = Set(items[min(anchor, i)...max(anchor, i)].map(\.id))
        } else if mods.contains(.command) {
            selection.formSymmetricDifference([items[i].id])
            anchor = i
        } else {
            selection = [items[i].id]
            anchor = i
        }
        cursor = i
    }

    /// A right-click on an item outside the selection acts on that item alone.
    func aim(_ i: Int) {
        guard items.indices.contains(i), !selection.contains(items[i].id) else { return }
        selection = [items[i].id]
        anchor = i
        cursor = i
    }

    func move(_ d: Int, extend: Bool) {
        guard !items.isEmpty else { return }
        let n = min(max(cursor + d, 0), items.count - 1)
        if extend {
            selection = Set(items[min(anchor, n)...max(anchor, n)].map(\.id))
        } else {
            selection = []
            anchor = n
        }
        cursor = n
    }

    /// With nothing selected, a choice moves to the next item so a row can be worked through quickly.
    private func step() {
        if selection.isEmpty, cursor + 1 < items.count {
            cursor += 1
            anchor = cursor
        }
    }

    func remove() {
        guard let store else { return }
        let t = targets.map(\.id)
        let undo = !t.isEmpty && t.allSatisfy(store.removing)
        store.decide(t, undo ? "keep" : "remove")
        if !undo { step() }
    }

    func keep() {
        guard let store else { return }
        store.decide(targets.map(\.id).filter { !store.locked($0) }, "keep")
        step()
    }

    func lock() { store?.toggleLock(targets.map(\.id)) }

    /// Bring the pictures of the chosen items over from the phone.
    func read() {
        let ids = targets.filter(\.pending).map(\.id)
        guard !ids.isEmpty else { store?.say("These are already on the Mac."); return }
        store?.read(["ids": ids], what: "your selection")
    }

    func compress() {
        guard let store else { return }
        // In a bulk selection, clips with little to gain are left out. One clip on its own is your call.
        // Flagged clips (edited, Cinematic, slow motion, ProRes) are always asked about first: each gives something up.
        let many = targets.count > 1
        let able = targets.filter { $0.isVideo && !($0.options ?? []).isEmpty && (many || $0.suggested != nil || $0.flag != nil || targets.count == 1) }
        let skipped = targets.count - able.count
        guard !able.isEmpty else { return store.say(targets.first?.why_not ?? "Only videos can be compressed.") }
        let ids = able.map(\.id)
        if ids.allSatisfy({ store.action($0) == "shrink" }) { return store.decide(ids, nil) }
        // Several at once: you choose one way of compressing for all of them first.
        if many, able.contains(where: { $0.flag == nil }) {
            store.bulkAsk = Store.Bulk(clips: able, what: "your selection", askFlagged: true)
            return
        }
        let fresh = able.filter { store.action($0.id) != "shrink" }
        let edited = fresh.filter { $0.flag != nil }
        if !edited.isEmpty {
            store.overrideAsk = Store.Override(edited: edited, others: fresh.filter { $0.flag == nil }.map(\.id))
            return
        }
        store.decide(fresh.map(\.id), "shrink")
        if skipped > 0 { store.say("\(skipped) left out: little to gain, or a kind that cannot be compressed safely yet.") }
        step()
    }

    func open() {
        guard let store, items.indices.contains(cursor) else { return }
        let picked = selection.count > 1 ? items.filter { selection.contains($0.id) } : items
        let at = picked.contains { $0.id == items[cursor].id } ? items[cursor].id : picked.first?.id
        store.reviewItems(picked, title: title, at: at, videoMode: videoMode)
    }

    func key(_ e: NSEvent) -> Bool {
        guard let store else { return false }
        if e.ch == "h" { store.toggleHideReviewed(); return true }   // works on an empty grid too: that is when you need it back
        guard !items.isEmpty else { return false }
        switch e.keyCode {
        case 123: move(-1, extend: e.shift); return true
        case 124: move(1, extend: e.shift); return true
        case 126: move(-columns, extend: e.shift); return true
        case 125: move(columns, extend: e.shift); return true
        case 36, 76, 49: open(); return true
        case 51, 117: remove(); return true
        case 53:
            if !selection.isEmpty { selection = [] } else { return false }
            return true
        default: break
        }
        switch e.ch {
        case "d", "x": remove()
        case "s", "k": keep()
        case "l": lock()
        case "r": read()
        case "c": compress()
        case "b": store.albumFor = targets.map(\.id)
        case "i": store.copyID(targets)
        case "z": store.undo()
        default: return false
        }
        return true
    }
}

struct BrowserView: View {
    @EnvironmentObject var store: Store
    @ObservedObject var model: BrowserModel
    let items: [Asset]
    let title: String
    var videoMode = false
    var size: CGFloat = 150

    var body: some View {
        GeometryReader { geo in
            let cols = max(2, Int((geo.size.width - 40 + 8) / (size + 8)))
            ScrollViewReader { proxy in
                ScrollView {
                    LazyVGrid(columns: Array(repeating: GridItem(.flexible(), spacing: 8), count: cols), spacing: 8) {
                        ForEach(Array(model.items.enumerated()), id: \.element.id) { i, a in
                            MediaTile(asset: a, selected: model.selection.contains(a.id), cursor: i == model.cursor)
                                .id(a.id)
                                .onTapGesture { model.click(i) }
                                .simultaneousGesture(TapGesture(count: 2).onEnded {
                                    model.selection = []
                                    model.cursor = i
                                    model.open()
                                })
                                .contextMenu { menu(i, a) }
                                .help("\(a.key)\n\(a.facts)\n\(dateText(a.taken_at))")
                        }
                    }
                    .padding(.horizontal, 20).padding(.bottom, 20)
                }
                .onChange(of: model.cursor) { _, c in
                    if model.items.indices.contains(c) { proxy.scrollTo(model.items[c].id) }
                }
            }
            .onAppear { model.columns = cols }
            .onChange(of: cols) { _, c in model.columns = c }
        }
        .onAppear { sync() }
        .onChange(of: items) { _, _ in sync() }
    }

    private func sync() {
        model.title = title
        model.videoMode = videoMode
        model.set(items)
    }

    @ViewBuilder private func menu(_ i: Int, _ a: Asset) -> some View {
        // The menu acts on the whole selection when the item is part of it.
        let n = model.selection.contains(a.id) ? model.selection.count : 1
        let many = n > 1 ? " \(n) items" : ""
        Button(store.removing(a.id) ? "Keep\(many) (do not delete)" : "Delete\(many)") { model.aim(i); model.remove() }
        Button("Keep\(many)") { model.aim(i); model.keep() }
        Button(store.locked(a.id) ? "Unlock\(many)" : "Lock\(many) (cannot be deleted or compressed)") { model.aim(i); model.lock() }
        if a.isVideo {
            Divider()
            Button(store.action(a.id) == "shrink" ? "Do not compress\(many)" : "Compress\(many)…") { model.aim(i); model.compress() }
        }
        Divider()
        if a.pending { Button("Read\(many) from the phone") { model.aim(i); model.read() } }
        Button("Add\(many) to a draft album…") { model.aim(i); store.albumFor = model.targets.map(\.id) }
        Button(n > 1 ? "Copy \(n) pictures" : a.isVideo ? "Copy a still of it" : "Copy picture") { model.aim(i); store.copyPictures(model.targets) }
        Button(n > 1 ? "Copy \(n) IDs" : "Copy ID  #\(a.id)") { model.aim(i); store.copyID(model.targets) }
        if n == 1 {
            Button("Copy details") { store.copyDetails(a) }
            Button("Show details…") { store.detailsFor = a }
        }
        Divider()
        Button(n > 1 ? "Review these \(n)" : "Open in review") {
            model.aim(i)
            model.cursor = i
            model.open()
        }
    }
}

/// The strip above a grid: what is selected, what you can do to it, and how the grid is sorted.
struct BrowserBar: View {
    @EnvironmentObject var store: Store
    @ObservedObject var model: BrowserModel
    var video = false
    var sorting = true

    var body: some View {
        let picked = model.items.filter { model.selection.contains($0.id) }
        HStack(spacing: 8) {
            if picked.isEmpty {
                Text("\(model.items.count) items · \(sizeText(model.items.reduce(0) { $0 + $1.bytes }))").foregroundStyle(.secondary)
            } else {
                Text("\(picked.count) selected · \(sizeText(picked.reduce(0) { $0 + $1.bytes }))").fontWeight(.medium)
            }
            if sorting {
                // Counted live: what was hidden when the grid loaded, plus what you have marked since.
                let reviewed = max(0, store.listTotal - model.items.count) + model.items.filter { store.decisions[$0.id] != nil }.count
                Text("· \(reviewed) of \(max(store.listTotal, model.items.count)) reviewed").monospacedDigit().foregroundStyle(.secondary)
                Toggle("Hide reviewed", isOn: Binding(get: { store.hideReviewed }, set: { _ in store.toggleHideReviewed() }))
                    .toggleStyle(.checkbox)
                    .help("Leave out everything that already has a choice: kept, deleted, compressed or locked (H)")
            }
            Spacer()
            Group {
                Button { model.remove() } label: { Label("Delete", systemImage: "trash") }.help("Mark for deletion, or take the mark off (D)")
                Button { model.keep() } label: { Label("Keep", systemImage: "checkmark") }.help("Mark as kept (S)")
                Button { model.lock() } label: { Label("Lock", systemImage: "lock") }
                    .help("A locked item cannot be marked for deletion or compression from any screen (L)")
                if video {
                    Button { model.compress() } label: { Label("Compress", systemImage: "arrow.down.right.and.arrow.up.left") }
                        .help("Stage for compression. You choose how in the next step (C)")
                }
                Button { model.open() } label: { Label("Review", systemImage: "rectangle.inset.filled") }.help("Look at them one by one (Return)")
                if model.items.contains(where: \.pending) {
                    Button { model.read() } label: { Label("Read", systemImage: "arrow.down.circle") }
                        .help("Bring the pictures of the selected items over from the phone, so they can be reviewed (R)")
                }
            }
            .disabled(model.items.isEmpty)
            if sorting {
                Picker("Sort", selection: Binding(get: { store.sort }, set: { v in
                    store.sort = v
                    Task { await store.load() }
                })) {
                    Text("Largest first").tag("bytes")
                    if video { Text("Most to save").tag("save") }
                    Text("Newest first").tag("new")
                    Text("Oldest first").tag("old")
                }
                .labelsHidden().frame(width: 140)
            }
        }
        .padding(.horizontal, 20).padding(.vertical, 8)
    }
}

/// The keys that work on the screen in front, always in view.
struct KeyLegend: View {
    let keys: [(String, String)]
    var body: some View {
        HStack(spacing: 12) {
            ForEach(keys, id: \.0) { k in
                HStack(spacing: 4) {
                    Text(k.0).font(.caption2.weight(.semibold).monospaced())
                        .padding(.horizontal, 5).padding(.vertical, 2)
                        .background(.quaternary, in: RoundedRectangle(cornerRadius: 4))
                    Text(k.1).font(.caption2).foregroundStyle(.secondary)
                }
                .fixedSize()
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .padding(.horizontal, 20).padding(.vertical, 7)
        .background(.bar)
        .clipped()
    }
}

/// The year on a video tile: old and large can then be told apart at a glance.
let tileMonth: DateFormatter = {
    let f = DateFormatter()
    f.dateFormat = "yyyy"
    return f
}()

let browserKeys: [(String, String)] = [
    ("← ↑ ↓ →", "move"), ("⇧ arrows", "select"), ("⌘A", "all"), ("S", "keep"), ("D", "delete"), ("L", "lock"),
    ("B", "album"), ("Return", "review"), ("H", "hide reviewed"), ("I", "copy ID"), ("Z", "undo"),
]
