import Charts
import SwiftUI

// MARK: one choice for many clips

/// A way of compressing that can be given to many clips at once. Each clip gets the option of its
/// own that fits, and a clip the recipe would do little for is left out.
enum Recipe: String, CaseIterable, Identifiable {
    case suggested, same, p1080, p720
    var id: String { rawValue }

    var title: String {
        switch self {
        case .suggested: "Suggested for each"
        case .same: "Same size, re-encode only"
        case .p1080: "1080p at most"
        case .p720: "720p at most"
        }
    }

    var detail: String {
        switch self {
        case .suggested: "1080p for anything larger, otherwise the same size encoded again. HDR clips keep their size, frame rate and Dolby Vision."
        case .same: "Nothing changes but the encoding: same size, same frame rate. The gentlest, and the least saved."
        case .p1080: "4K comes down to 1080p, HDR clips too. Smaller clips keep their size and are encoded again. Frame rate kept."
        case .p720: "Everything larger comes down to 720p. Frame rate kept. The most saved, and the most given up."
        }
    }

    /// The option of this clip's own that the recipe means, or nil where it has none worth taking.
    func key(for a: Asset) -> String? {
        guard a.flag == nil, let opts = a.options, !opts.isEmpty else { return nil }
        func worth(_ k: String) -> String? { opts.first { $0.key == k && $0.worth }?.key }
        func has(_ k: String) -> Bool { opts.contains { $0.key == k } }
        switch self {
        case .suggested: return a.suggested
        case .same: return worth("source")
        case .p1080: return has("1080") ? worth("1080") : worth("source")
        case .p720: return has("720") ? worth("720") : worth("source")
        }
    }
}

extension Store {
    /// Many clips waiting for one choice of recipe.
    struct Bulk: Identifiable {
        let id = UUID()
        var clips: [Asset]
        var what: String            // "Jan 2020 to Dec 2022", "your selection"
        var askFlagged: Bool        // afterwards, ask about the flagged clips that were picked by hand
    }

    /// What one recipe would do to a set of clips: who takes part, and who is left as they are and why.
    struct BulkCount {
        var staged: [(Asset, String)] = []
        var before: Int64 = 0, after: Int64 = 0
        var deleting = 0, locked = 0, kept = 0, flagged = 0, little = 0
    }

    func count(_ bulk: Bulk, _ recipe: Recipe, includeKept: Bool) -> BulkCount {
        var c = BulkCount()
        for a in bulk.clips where a.isVideo {
            switch action(a.id) {
            case "remove": c.deleting += 1; continue
            case "protect": c.locked += 1; continue
            case "keep" where !includeKept: c.kept += 1; continue
            default: break
            }
            if a.flag != nil { c.flagged += 1; continue }
            guard let key = recipe.key(for: a), let o = a.option(key) else { c.little += 1; continue }
            c.staged.append((a, key))
            c.before += a.bytes
            c.after += o.est_bytes
        }
        return c
    }

    /// Stages every clip the recipe applies to, as one Undo step.
    func stage(_ bulk: Bulk, _ recipe: Recipe, includeKept: Bool) {
        let c = count(bulk, recipe, includeKept: includeKept)
        bulkAsk = nil
        guard !c.staged.isEmpty else { return say("Nothing to stage: none of these has anything to gain from that choice.") }
        let byKey = Dictionary(grouping: c.staged, by: { $0.1 })
        change(byKey.keys.sorted().map { k in Change(ids: byKey[k]!.map(\.0.id), action: "shrink", preset: k) })
        Log.write("choice", "bulk compress \(recipe.rawValue): \(c.staged.count) clips in \(bulk.what)")
        say("\(c.staged.count) videos set to compress (\(recipe.title.lowercased())), about \(sizeText(c.before - c.after)) comes back. Z undoes all of it.")
        let flagged = bulk.clips.filter { $0.flag != nil && action($0.id) == nil }
        if bulk.askFlagged, !flagged.isEmpty {
            Task {   // once the sheet has gone
                try? await Task.sleep(nanoseconds: 500_000_000)
                overrideAsk = Override(edited: flagged, others: [])
            }
        }
    }

    /// Open the chooser for every video in the picked stretch (or all of them).
    func bulkForPeriod() {
        let clips = videoPool.filter(inPeriod)
        guard !clips.isEmpty else { return say("No videos in this stretch.") }
        bulkAsk = Bulk(clips: clips, what: periodText ?? "all your videos", askFlagged: false)
    }
}

struct BulkSheet: View {
    @EnvironmentObject var store: Store
    let bulk: Store.Bulk
    @State private var recipe = Recipe.suggested
    @State private var includeKept = false

    var body: some View {
        let c = store.count(bulk, recipe, includeKept: includeKept)
        let keptHere = bulk.clips.filter { store.action($0.id) == "keep" && $0.flag == nil }.count
        VStack(alignment: .leading, spacing: 12) {
            Text("Compress \(bulk.clips.count) videos").font(.title2.weight(.semibold))
            Text("\(bulk.what.prefix(1).uppercased() + bulk.what.dropFirst()) · \(sizeText(bulk.clips.reduce(0) { $0 + $1.bytes })) on the phone now. Pick one way of compressing; each clip gets the version of it that fits.")
                .font(.callout).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
            VStack(spacing: 4) {
                ForEach(Array(Recipe.allCases.enumerated()), id: \.element.id) { i, r in
                    row(i + 1, r, store.count(bulk, r, includeKept: includeKept))
                }
            }
            if keptHere > 0 {
                Toggle("Also the \(keptHere) you marked Keep. (Lock is the mark that means never compress.)", isOn: $includeKept)
                    .toggleStyle(.checkbox).font(.callout)
            }
            let left = [c.deleting > 0 ? "\(c.deleting) marked to delete" : nil,
                        c.kept > 0 ? "\(c.kept) marked Keep" : nil,
                        c.locked > 0 ? "\(c.locked) locked" : nil,
                        c.flagged > 0 ? "\(c.flagged) flagged (edited in Photos, Cinematic, slow motion, ProRes)" : nil,
                        c.little > 0 ? "\(c.little) with little to gain from this choice" : nil].compactMap { $0 }
            if !left.isEmpty {
                Label("Left as they are: " + left.joined(separator: " · ") + "."
                      + (c.flagged > 0 ? (bulk.askFlagged ? " You are asked about the flagged ones next." : " Flagged clips are never part of a bulk choice: use Show them on Home.") : ""),
                      systemImage: "hand.raised")
                    .font(.caption).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
            }
            Text("Nothing changes on the phone until you apply. Applying brings these clips over to this Mac one at a time (\(sizeText(c.before)) in all) and sends back about \(sizeText(c.after)). Any clip can still be given a different option afterwards, and Z undoes this whole step.")
                .font(.caption).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
            HStack {
                Spacer()
                Button("Cancel") { store.bulkAsk = nil }.keyboardShortcut(.cancelAction)
                Button(c.staged.isEmpty ? "Nothing to stage" : "Stage \(c.staged.count) videos") { store.stage(bulk, recipe, includeKept: includeKept) }
                    .buttonStyle(.borderedProminent).keyboardShortcut(.defaultAction).disabled(c.staged.isEmpty)
            }
        }
        .padding(22)
        .frame(width: 620)
    }

    private func row(_ n: Int, _ r: Recipe, _ c: Store.BulkCount) -> some View {
        let on = recipe == r
        return HStack(alignment: .top, spacing: 10) {
            Text("\(n)").font(.callout.weight(.bold).monospaced()).frame(width: 22, height: 22)
                .background(on ? Color.white.opacity(0.25) : Color.gray.opacity(0.2), in: RoundedRectangle(cornerRadius: 5))
            VStack(alignment: .leading, spacing: 2) {
                Text(r.title).font(.callout.weight(.medium))
                Text(r.detail).font(.caption).opacity(0.8).fixedSize(horizontal: false, vertical: true)
            }
            Spacer(minLength: 12)
            VStack(alignment: .trailing, spacing: 2) {
                Text(c.staged.isEmpty ? "nothing to gain" : "\(sizeText(c.before - c.after)) back").font(.callout.weight(.semibold)).monospacedDigit()
                if !c.staged.isEmpty {
                    Text("\(c.staged.count) videos · \(sizeText(c.before)) → \(sizeText(c.after))").font(.caption).monospacedDigit().opacity(0.8)
                }
            }
        }
        .padding(9)
        .foregroundStyle(on ? Color.white : Color.primary)
        .background(on ? Color.blue : Color.gray.opacity(0.08), in: RoundedRectangle(cornerRadius: 8))
        .contentShape(Rectangle())
        .onTapGesture { recipe = r }
        .background(Button("") { recipe = r }.keyboardShortcut(KeyEquivalent(Character("\(n)")), modifiers: []).opacity(0))
    }
}

// MARK: the videos over time

/// Where the video storage sits, month by month, above the grid. Drag across the bars to narrow the
/// grid to that stretch: sorted largest first, it then shows what is both old and large.
struct VideoTimeline: View {
    @EnvironmentObject var store: Store
    @State private var dragFrom: String?

    static let parts = ["Can be compressed", "Flagged", "Little to gain", "Set to compress", "Kept or deleting"]

    struct Bar: Identifiable {
        var month: String
        var part: String
        var bytes: Int64
        var id: String { month + part }
        var date: Date { monthFormat.date(from: month) ?? .distantPast }
    }

    private func part(_ a: Asset) -> Int {
        switch store.action(a.id) {
        case "shrink": 3
        case .some: 4
        default: a.suggested != nil ? 0 : a.flag != nil ? 1 : 2
        }
    }

    private func picked(_ month: String) -> Bool {
        guard let f = store.from, let t = store.to else { return true }
        return month >= f && month <= t
    }

    var body: some View {
        let dated = store.videoPool.filter { ($0.taken_at ?? 0) > 0 }
        var sums: [String: [Int64]] = [:]
        for a in dated { sums[store.month(a), default: [0, 0, 0, 0, 0]][part(a)] += a.bytes }
        let bars = sums.keys.sorted().flatMap { m in (0..<5).map { Bar(month: m, part: Self.parts[$0], bytes: sums[m]![$0]) } }
        let months = sums.keys.sorted()
        let inside = dated.filter { picked(store.month($0)) }
        let open = inside.filter { store.action($0.id) == nil }
        let could = open.filter { $0.suggested != nil }
        let flagged = open.filter { $0.flag != nil }
        return VStack(alignment: .leading, spacing: 6) {
            Chart(bars) { b in
                BarMark(x: .value("When", b.date, unit: .month), y: .value("GB", Double(b.bytes) / 1e9))
                    .foregroundStyle(by: .value("What", b.part))
                    .opacity(picked(b.month) ? 1 : 0.28)
            }
            .chartForegroundStyleScale(domain: Self.parts,
                                       range: [Color.orange, Color.purple.opacity(0.75), Color.gray.opacity(0.55), Color.blue, Color.green.opacity(0.7)])
            .chartYAxisLabel("GB")
            .chartLegend(position: .top, alignment: .leading, spacing: 4)
            .chartOverlay { proxy in
                GeometryReader { geo in
                    Rectangle().fill(.clear).contentShape(Rectangle())
                        .gesture(DragGesture(minimumDistance: 0)
                            .onChanged { v in
                                guard let m = month(proxy, geo, v.location.x, months) else { return }
                                let start = dragFrom ?? month(proxy, geo, v.startLocation.x, months) ?? m
                                dragFrom = start
                                store.pickVideos(from: min(start, m), to: max(start, m))
                            }
                            .onEnded { _ in dragFrom = nil })
                }
            }
            .frame(height: 132)
            HStack(alignment: .firstTextBaseline, spacing: 10) {
                VStack(alignment: .leading, spacing: 2) {
                    Text("\(store.periodText ?? "All years"): \(inside.count) videos · \(sizeText(inside.reduce(0) { $0 + $1.bytes }))")
                        .font(.callout.weight(.medium)).monospacedDigit()
                    Text("\(could.count) can be compressed, about \(sizeText(could.reduce(0) { $0 + $1.potentialSaving })) back"
                         + (flagged.isEmpty ? "" : " · \(flagged.count) flagged, \(sizeText(flagged.reduce(0) { $0 + $1.bytes }))")
                         + " · \(inside.count - open.count) already have a choice")
                        .font(.caption).monospacedDigit().foregroundStyle(.secondary)
                }
                Spacer()
                if store.from == nil {
                    Text("Drag across the bars to pick a stretch.").font(.caption).foregroundStyle(.secondary)
                }
                oldest(months, sums)
                if store.from != nil { Button("All years") { store.pickVideos(from: nil, to: nil) }.controlSize(.small) }
                Button("Compress these…") { store.bulkForPeriod() }
                    .controlSize(.small).buttonStyle(.borderedProminent).disabled(inside.isEmpty)
                    .help("Choose one way of compressing for every video in this stretch that it applies to")
            }
        }
        .padding(.horizontal, 20).padding(.top, 8)
    }

    /// The oldest years in one go: everything up to the end of a year.
    @ViewBuilder private func oldest(_ months: [String], _ sums: [String: [Int64]]) -> some View {
        let years = Array(Set(months.map { String($0.prefix(4)) })).sorted()
        if years.count > 1, let first = months.first {
            Menu("Oldest…") {
                ForEach(years.dropLast(), id: \.self) { y in
                    let upTo = months.filter { $0.prefix(4) <= y }
                    let size = upTo.reduce(Int64(0)) { $0 + (sums[$1]?.reduce(0, +) ?? 0) }
                    Button("Everything through \(y) · \(sizeText(size))") { store.pickVideos(from: first, to: upTo.last ?? first) }
                }
            }
            .controlSize(.small).fixedSize()
        }
    }

    private func month(_ proxy: ChartProxy, _ geo: GeometryProxy, _ x: CGFloat, _ months: [String]) -> String? {
        guard let frame = proxy.plotFrame, let d = proxy.value(atX: x - geo[frame].origin.x, as: Date.self),
              let first = months.first, let last = months.last else { return nil }
        return min(max(monthFormat.string(from: d), first), last)
    }
}
