import Charts
import SwiftUI

// MARK: Overview and timeline

struct OverviewView: View {
    @EnvironmentObject var store: Store
    @State private var bySize = true
    @State private var dragFrom: String?

    private func picked(_ month: String) -> Bool {
        guard let f = store.from, let t = store.to else { return true }
        return month >= f && month <= t
    }

    var body: some View {
        VStack(spacing: 0) {
            Page {
                // For checking the timeline without scrolling: PHOTOCLEANER_TIMELINE_FIRST puts it at the top.
                if ProcessInfo.processInfo.environment["PHOTOCLEANER_TIMELINE_FIRST"] != nil { Card { timeline } }
                HomeView()
                if let s = store.summary {
                    Text("Your library over time").font(.title3.weight(.semibold)).padding(.top, 10)
                    Text("Drag across any run of bars to bring that stretch in together, or zoom into it week by week.")
                        .font(.callout).foregroundStyle(.secondary)
                    Card { timeline }
                    Card {
                        Text("Videos by type").font(.headline)
                        Text("Standard and HDR clips can be compressed; HDR stays HDR, with its Dolby Vision. Clips edited in Photos are flagged and left alone unless you choose to compress them. Slow motion, Cinematic and ProRes are left alone for now.")
                            .font(.caption).foregroundStyle(.secondary)
                        Grid(alignment: .leading, horizontalSpacing: 28, verticalSpacing: 6) {
                            ForEach(s.video_classes) { k in
                                GridRow {
                                    Text(classLabel(k.video_class))
                                    Text("\(k.items)").monospacedDigit().gridColumnAlignment(.trailing)
                                    Text(sizeText(k.bytes)).monospacedDigit().gridColumnAlignment(.trailing)
                                }
                            }
                        }
                    }
                    if s.unreadable > 0 {
                        Label("\(s.unreadable) item(s) could not be decoded. They are listed with size only.", systemImage: "exclamationmark.triangle")
                    }
                }
            }
            KeyLegend(keys: [("Return", "start where it says"), ("← →", "pick a month"), ("⇧ ← →", "widen"), ("Esc", "whole library"), ("⌘1–9", "screens")])
        }
    }

    /// The stretch being drawn: everything, or the months zoomed into.
    private var zoomed: Bool { store.zoomFrom != nil }
    private func inWindow(_ month: String) -> Bool {
        guard let f = store.zoomFrom, let t = store.zoomTo else { return true }
        return month >= f && month <= t
    }

    @ViewBuilder private var timeline: some View {
        let weekly = zoomed && !store.weeks.isEmpty
        let drawn = weekly ? store.weeks : store.months.filter { inWindow($0.month) }
        let big = (drawn.map(\.bytes).max() ?? 0) >= 2_000_000_000
        let rows = store.months.filter { picked($0.month) }
        let unread = rows.reduce(0) { $0 + $1.items - ($1.processed ?? $1.items) }
        HStack {
            Text(zoomed ? "\(monthLabel(store.zoomFrom ?? "")) to \(monthLabel(store.zoomTo ?? "")), week by week" : "When it was taken").font(.headline)
            Spacer()
            if zoomed { Button("Show all years") { store.zoomOut() } }
            else if store.from != nil { Button("Zoom in") { store.zoomIn() }.help("Fill the chart with the picked stretch, week by week") }
            Picker("", selection: $bySize) {
                Text("By size").tag(true)
                Text("By count").tag(false)
            }.pickerStyle(.segmented).labelsHidden().frame(width: 170)
        }
        Chart(drawn) { m in
            // Each bar in two parts: bright is already on the Mac, pale is still only on the phone.
            let whole = bySize ? Double(m.bytes) / (big ? 1e9 : 1e6) : Double(m.items)
            let done = whole * Double(m.processed ?? m.items) / Double(max(m.items, 1))
            BarMark(x: .value("When", m.date, unit: weekly ? .weekOfYear : .month), y: .value(bySize ? (big ? "GB" : "MB") : "Items", done))
                .foregroundStyle(by: .value("Kind", m.kind))
                .opacity(picked(m.month) ? 1 : 0.3)
            BarMark(x: .value("When", m.date, unit: weekly ? .weekOfYear : .month), y: .value(bySize ? (big ? "GB" : "MB") : "Items", max(0, whole - done)))
                .foregroundStyle(by: .value("Kind", m.kind))
                .opacity(picked(m.month) ? 0.35 : 0.12)
        }
        .chartForegroundStyleScale(["Photos": Color.blue, "Videos": Color.orange, "Screenshots": Color.gray])
        .chartYAxisLabel(bySize ? (big ? "GB" : "MB") : "items")
        .chartYScale(domain: .automatic(includesZero: true))
        .chartOverlay { proxy in
            GeometryReader { geo in
                Rectangle().fill(.clear).contentShape(Rectangle())
                    .gesture(DragGesture(minimumDistance: 0)
                        .onChanged { v in
                            guard let m = month(proxy, geo, v.location.x) else { return }
                            let start = dragFrom ?? month(proxy, geo, v.startLocation.x) ?? m
                            dragFrom = start
                            store.from = min(start, m)
                            store.to = max(start, m)
                        }
                        .onEnded { _ in dragFrom = nil })
            }
        }
        .frame(height: 250)
        HStack(spacing: 10) {
            VStack(alignment: .leading, spacing: 2) {
                Text("\(store.periodText ?? "Whole library"): \(rows.reduce(0) { $0 + $1.items }) items · \(sizeText(rows.reduce(0) { $0 + $1.bytes }))")
                    .font(.callout.weight(.medium)).monospacedDigit()
                Text(["Videos", "Photos", "Screenshots"].map { k in
                    "\(k) \(sizeText(rows.filter { $0.kind == k }.reduce(0) { $0 + $1.bytes }))"
                }.joined(separator: " · ")).font(.caption).monospacedDigit().foregroundStyle(.secondary)
            }
            Spacer()
            if let f = store.from, let t = store.to {
                // Pick any run of bars and bring it in as one: the early years together are often lighter than one late month.
                if unread > 0 {
                    Button("Read these · \(unread) items · \(readingTime(unread))") { store.read(["from": f, "to": t], what: store.periodText ?? "") }
                        .buttonStyle(.borderedProminent)
                        .disabled(store.link?.enabled != true)
                } else {
                    Label("All on this Mac", systemImage: "checkmark.circle.fill").font(.callout).foregroundStyle(.green)
                }
                Button("Open") { store.go(.all) }.help("Everything from this stretch")
                Button("Videos") { store.go(.videos) }
                Button("Clear") { store.clearPeriod() }
            } else {
                Text("Drag across the bars to pick a stretch. Bright is on this Mac, pale is still only on the phone.").font(.caption).foregroundStyle(.secondary)
            }
        }
        if !zoomed { stretches }
    }

    /// Ready-made stretches: the lighter early years in one go, and the months that hold the most.
    @ViewBuilder private var stretches: some View {
        let totals = Dictionary(grouping: store.months, by: \.month).mapValues { $0.reduce(0) { $0 + $1.bytes } }
        let all = totals.keys.sorted()
        let top = totals.sorted { $0.value > $1.value }.prefix(4)
        let heaviest = top.first?.value ?? 0
        // "Through 2022": every year whose running total is still less than the single heaviest month.
        let years = Array(Set(all.map { String($0.prefix(4)) })).sorted()
        let light = years.last { y in all.filter { $0.prefix(4) <= y }.reduce(Int64(0)) { $0 + (totals[$1] ?? 0) } <= heaviest }
        if top.count > 1, let first = all.first {
            HStack(spacing: 6) {
                Text("Quick picks").font(.caption).foregroundStyle(.secondary)
                if let y = light, let last = all.last(where: { $0.prefix(4) <= y }), last != first {
                    let sum = all.filter { $0 <= last }.reduce(Int64(0)) { $0 + (totals[$1] ?? 0) }
                    Button("Everything through \(y) · \(sizeText(sum))") {
                        store.from = first
                        store.to = last
                    }.controlSize(.small).help("All of it together is lighter than your heaviest month")
                }
                ForEach(Array(top), id: \.key) { m in
                    Button("\(monthLabel(m.key)) · \(sizeText(m.value))") {
                        store.from = m.key
                        store.to = m.key
                    }.controlSize(.small)
                }
            }
        }
    }

    private func month(_ proxy: ChartProxy, _ geo: GeometryProxy, _ x: CGFloat) -> String? {
        guard let frame = proxy.plotFrame, let d = proxy.value(atX: x - geo[frame].origin.x, as: Date.self) else { return nil }
        let m = monthFormat.string(from: d)
        let all = store.monthList
        guard let first = store.zoomFrom ?? all.first, let last = store.zoomTo ?? all.last else { return nil }
        return min(max(m, first), last)
    }

    private func routes(_ s: Summary) -> some View {
        let video = s.kinds.first { $0.kind == "video" }
        return LazyVGrid(columns: [GridItem(.adaptive(minimum: 260), spacing: 12, alignment: .top)], spacing: 12) {
            route(.videos, "Find space in videos", "\(video?.items ?? 0) videos holding \(sizeText(video?.bytes)). Select the ones to compress or delete, then choose how per clip.")
            route(.exact, "Clear exact copies", "\(s.groups["exact"] ?? 0) sets of byte-identical items. Nothing is lost whichever one stays.")
            route(.similar, "Pick the best of similar shots", "\(s.groups["similar"] ?? 0) groups of near-identical shots to go through with the keyboard.")
            route(.shots, "Sweep screenshots", "\(s.screenshots) screenshots and screen recordings.")
            route(.event, "Organise events into albums", "\(s.groups["event"] ?? 0) events, split where time or place jumps.")
        }
    }

    private func route(_ to: Screen, _ title: String, _ text: String) -> some View {
        Button { store.go(to) } label: {
            HStack(alignment: .top, spacing: 10) {
                Image(systemName: to.icon).font(.title2).foregroundStyle(Color.accentColor).frame(width: 30)
                VStack(alignment: .leading, spacing: 3) {
                    Text(title).font(.headline)
                    Text(text).font(.caption).foregroundStyle(.secondary).multilineTextAlignment(.leading).fixedSize(horizontal: false, vertical: true)
                }
                Spacer(minLength: 0)
            }
            .padding(14)
            .background(.background.secondary, in: RoundedRectangle(cornerRadius: 10))
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
    }
}

// MARK: Exact copies and similar shots

struct GroupsView: View {
    @EnvironmentObject var store: Store

    var body: some View {
        let lens = store.screen.rawValue
        let list = store.visibleGroups(lens)
        let all = store.groups[lens] ?? []
        VStack(spacing: 0) {
            HStack(alignment: .top, spacing: 12) {
                Hint(lens == "exact"
                     ? "Every file that makes up these items is byte-identical, so nothing is lost whichever copy stays. All but one are ticked for you."
                     : "Shots that look alike. A keeper is suggested with its reason and nothing is ticked: deleting is your choice. Click any picture to open it.")
                Spacer()
                Text("\(all.filter(store.resolved).count) of \(all.count) done").font(.callout).monospacedDigit().foregroundStyle(.secondary)
                Toggle("Hide done", isOn: $store.hideResolved).toggleStyle(.checkbox)
                Button("Review all") { store.reviewGroups(lens, title: store.screen.title) }.disabled(list.isEmpty)
            }
            .padding(.horizontal, 20).padding(.vertical, 10)
            if list.isEmpty {
                Text(store.loading ? "Loading…" : all.isEmpty ? "Nothing found for this grouping." : "Nothing left to show here.")
                    .foregroundStyle(.secondary).frame(maxWidth: .infinity, maxHeight: .infinity)
            } else {
                ScrollViewReader { proxy in
                    ScrollView {
                        LazyVStack(spacing: 10) {
                            ForEach(Array(list.enumerated()), id: \.element.id) { i, g in
                                GroupCard(group: g, focused: i == min(store.groupCursor, list.count - 1))
                                    .id(g.id)
                                    .onTapGesture { store.groupCursor = i }
                            }
                        }
                        .padding(.horizontal, 20).padding(.bottom, 20)
                    }
                    .onChange(of: store.groupCursor) { _, c in
                        if list.indices.contains(c) { withAnimation(.easeOut(duration: 0.15)) { proxy.scrollTo(list[c].id, anchor: .center) } }
                    }
                    .onAppear { if list.indices.contains(store.groupCursor) { proxy.scrollTo(list[store.groupCursor].id, anchor: .center) } }
                }
            }
            KeyLegend(keys: [("↑ ↓", "group"), ("Return", "open"), ("A", "keep suggested, delete rest"), ("E", "keep all"), ("H", "hide done"), ("Z", "undo")])
        }
    }
}

struct GroupCard: View {
    @EnvironmentObject var store: Store
    let group: MediaGroup
    let focused: Bool

    var body: some View {
        let going = group.members.filter { store.removing($0.id) }
        VStack(alignment: .leading, spacing: 8) {
            HStack(alignment: .firstTextBaseline, spacing: 8) {
                Text(group.title ?? "").font(.headline)
                Text("\(group.members.count) items · \(sizeText(group.bytes))").font(.caption).monospacedDigit().foregroundStyle(.secondary)
                if !going.isEmpty { Badge("\(going.count) to delete · frees \(sizeText(going.reduce(0) { $0 + $1.bytes }))", .red) }
                if store.resolved(group) { Badge("done", .green) }
                Spacer()
                Button("Keep suggested, delete rest") {
                    store.settle(group.members, keep: group.members.first { $0.keeper == 1 }?.id ?? group.members[0].id)
                }
                Button("Keep all") { store.keepAll(group.members) }
            }
            .controlSize(.small)
            .help("To keep a different one: right-click it, or open the group and star the ones you want with S.")
            if let r = group.reason, !r.isEmpty { Text(r).font(.caption).foregroundStyle(.secondary) }
            if going.count == group.members.count {
                Label("Every item is marked for deletion. One has to stay.", systemImage: "exclamationmark.triangle.fill").font(.caption).foregroundStyle(.orange)
            }
            ScrollView(.horizontal) {
                LazyHStack(spacing: 8) {
                    ForEach(group.members) { a in
                        MediaTile(asset: a, star: a.keeper == 1)
                            .frame(width: 112, height: 112)
                            .onTapGesture { store.reviewGroups(group.lens, title: store.screen.title, at: group.id, member: a.id) }
                            .contextMenu { KeepMenu(asset: a, members: group.members) }
                            .help("\(a.key)\n\(a.facts)" + (a.note.map { "\n\($0)" } ?? ""))
                    }
                }
            }
            .frame(height: 112)
        }
        .padding(12)
        .background(.background.secondary, in: RoundedRectangle(cornerRadius: 10))
        .overlay(RoundedRectangle(cornerRadius: 10).strokeBorder(focused ? Color.accentColor : .clear, lineWidth: 2))
        .contentShape(Rectangle())
    }
}

// MARK: Events, as piles

struct EventsView: View {
    @EnvironmentObject var store: Store

    var body: some View {
        ZStack {
            if let g = store.openEvent {
                EventOpen(group: g).transition(.scale(scale: 0.55).combined(with: .opacity))
            } else {
                piles.transition(.opacity)
            }
        }
        .animation(.spring(duration: 0.32, bounce: 0.18), value: store.openEvent?.id)
    }

    private var piles: some View {
        let list = store.visibleGroups("event")
        return VStack(spacing: 0) {
            Hint("Things that happened together, split where there is a long gap in time or a jump in place. Open a pile to see it spread out, then file it into an album or clear it out.")
                .frame(maxWidth: .infinity, alignment: .leading).padding(.horizontal, 20).padding(.vertical, 10)
            GeometryReader { geo in
                let cols = max(2, Int((geo.size.width - 40 + 14) / (210 + 14)))
                ScrollViewReader { proxy in
                    ScrollView {
                        LazyVGrid(columns: Array(repeating: GridItem(.flexible(), spacing: 14), count: cols), spacing: 18) {
                            ForEach(Array(list.enumerated()), id: \.element.id) { i, g in
                                Pile(group: g, focused: i == store.pileCursor)
                                    .id(g.id)
                                    .onTapGesture {
                                        store.pileCursor = i
                                        store.openPile(g)
                                    }
                            }
                        }
                        .padding(.horizontal, 20).padding(.bottom, 20)
                    }
                    .onChange(of: store.pileCursor) { _, c in if list.indices.contains(c) { proxy.scrollTo(list[c].id) } }
                }
                .onAppear { store.pileColumns = cols }
                .onChange(of: cols) { _, c in store.pileColumns = c }
            }
            if list.isEmpty { Text(store.loading ? "Loading…" : "No events here.").foregroundStyle(.secondary).frame(maxHeight: .infinity) }
            KeyLegend(keys: [("← ↑ ↓ →", "move"), ("Return", "open the pile")])
        }
    }
}

struct Pile: View {
    @EnvironmentObject var store: Store
    let group: MediaGroup
    let focused: Bool
    @State private var hover = false
    private let turn: [Double] = [0, -7, 6, -3]
    private let shift: [CGFloat] = [0, -12, 13, 4]

    var body: some View {
        let top = Array(group.members.prefix(4))
        let fan: CGFloat = hover || focused ? 2.3 : 1
        VStack(spacing: 6) {
            ZStack {
                ForEach(Array(top.enumerated()).reversed(), id: \.element.id) { i, a in
                    RemoteImage(url: a.thumb)
                        .frame(width: 124, height: 124)
                        .clipShape(RoundedRectangle(cornerRadius: 7))
                        .overlay(RoundedRectangle(cornerRadius: 7).strokeBorder(.white, lineWidth: 3))
                        .shadow(color: .black.opacity(0.28), radius: 3, y: 1)
                        .rotationEffect(.degrees(turn[i] * Double(fan)))
                        .offset(x: shift[i] * fan, y: CGFloat(i) * -2)
                }
            }
            .frame(width: 200, height: 160)
            Text(group.title ?? "").font(.callout.weight(.medium)).lineLimit(1)
            Text("\(group.members.count) items · \(sizeText(group.bytes))").font(.caption).monospacedDigit().foregroundStyle(.secondary)
        }
        .padding(8)
        .frame(maxWidth: .infinity)
        .background(focused ? Color.accentColor.opacity(0.14) : .clear, in: RoundedRectangle(cornerRadius: 12))
        .contentShape(Rectangle())
        .onHover { h in withAnimation(.spring(duration: 0.25)) { hover = h } }
        .animation(.spring(duration: 0.25), value: focused)
        .help(group.reason ?? "")
    }
}

struct EventOpen: View {
    @EnvironmentObject var store: Store
    let group: MediaGroup

    var body: some View {
        VStack(spacing: 0) {
            HStack(spacing: 10) {
                Button { store.openEvent = nil } label: { Label("Events", systemImage: "chevron.left") }
                VStack(alignment: .leading, spacing: 1) {
                    Text(group.title ?? "").font(.headline)
                    if let r = group.reason, !r.isEmpty { Text(r).font(.caption).foregroundStyle(.secondary).lineLimit(1) }
                }
                Spacer()
                Button("File all into an album…") { store.albumFor = group.members.map(\.id) }
            }
            .padding(.horizontal, 20).padding(.top, 10)
            BrowserBar(model: store.browser, video: group.members.contains(where: \.isVideo), sorting: false)
            BrowserView(model: store.browser, items: group.members, title: group.title ?? "Event")
            KeyLegend(keys: browserKeys + [("Esc", "back to piles")])
        }
    }
}

// MARK: Videos, screenshots, everything

struct ItemsView: View {
    @EnvironmentObject var store: Store

    var body: some View {
        let video = store.screen == .videos
        VStack(spacing: 0) {
            HStack(alignment: .top, spacing: 12) {
                Hint(lead)
                Spacer()
                if video, store.onlyEdited { Button("Show all videos") { store.showEdited(false) } }
                if video {
                    let n = store.tray?.shrink_count ?? 0
                    Button("Choose compression for \(n) staged…") { store.reviewCompression() }
                        .buttonStyle(.borderedProminent).disabled(n == 0).help("Step 2: go through the staged videos and choose how each is compressed (⌘K)")
                }
            }
            .padding(.horizontal, 20).padding(.top, 10)
            BrowserBar(model: store.browser, video: video || store.screen == .all)
            BrowserView(model: store.browser, items: store.items, title: store.screen.title, videoMode: video)
                .overlay {
                    if store.items.isEmpty {
                        Text(store.loading ? "Loading…"
                             : store.hideReviewed && store.listTotal > 0 ? "All \(store.listTotal) here are reviewed. Untick Hide reviewed (H) to see them again."
                             : "Nothing here" + (store.from != nil ? " in this period." : "."))
                            .foregroundStyle(.secondary)
                    }
                }
            KeyLegend(keys: browserKeys + (video || store.screen == .all ? [("C", "compress")] : [])
                      + ((store.link?.held ?? 0) > 0 ? [("R", "read from phone")] : []))
        }
    }

    private var lead: String {
        switch store.screen {
        case .videos where store.onlyEdited: "Clips edited in Photos. The phone keeps two files for each: the unedited original and the edited version you see. Select some, or all (⌘A), and press C to keep only the edited versions; you are told what that gives back and what it gives up before anything is staged. Open one (Return) to pick a smaller size instead."
        case .videos: "Step 1: pick. Move the pointer across a tile to skim it. Select what to compress (C), delete (D) or lock (L); nothing here is ticked for you. Step 2: choose how each staged clip is compressed."
        case .shots: "Screenshots and screen recordings. Nothing is ticked for you: some of these are tickets, receipts and codes you want. Select many at once, or walk the grid with S to keep and D to delete."
        default: "Everything the Mac has read" + (store.items.count >= 4000 ? ", first 4,000 by the current sort. Pick a period on the Overview to narrow it." : ".")
        }
    }
}

// MARK: Tray

struct TrayView: View {
    @EnvironmentObject var store: Store
    @State private var confirming = false
    @State private var waiting: [ApplyPlan.Replaced] = []

    var body: some View {
        Page {
            if !waiting.isEmpty {
                Label("\(waiting.count) original video(s) now have a smaller copy saved and checked on the phone. Removing them frees \(sizeText(waiting.reduce(0) { $0 + $1.bytes - ($1.out_bytes ?? 0) })): press Apply and tick that line. The phone asks you to confirm.",
                      systemImage: "checkmark.seal.fill").foregroundStyle(.green)
            }
            Lead("Everything you have staged. Nothing on the phone changes until you press Apply, and then you see exactly what will happen first. Videos marked Compress are encoded and saved when you apply. Locked items need nothing: the lock only stops them being deleted or compressed by mistake.")
            if let t = store.tray {
                LazyVGrid(columns: tileColumns, spacing: 12) {
                    Tile(value: "\(t.remove_count)", caption: "items to delete, \(sizeText(t.remove_bytes)) (\(t.preticked_count) ticked for you as exact copies)")
                    Tile(value: "\(t.shrink_count)", caption: "videos to compress" + (t.shrink_bytes_measured > 0 ? ", \(sizeText(t.shrink_bytes_measured)) measured saving once the originals are removed" : ""))
                    Tile(value: "\(t.protected_count)", caption: "locked items. A locked item cannot be marked for deletion or compression anywhere until you unlock it.")
                    Tile(value: "\(t.albums.count)", caption: "draft albums" + (t.albums.isEmpty ? "" : ": " + t.albums.map { "\($0.name ?? "") (\($0.items ?? 0))" }.joined(separator: ", ")))
                }
                if !t.blocked_groups.isEmpty {
                    Label("\(t.blocked_groups.count) group(s) have every item marked for deletion. Those are held back until one item in each is kept.", systemImage: "exclamationmark.triangle.fill").foregroundStyle(.orange)
                }
                HStack {
                    if store.summary?.phone == true {
                        Button("Apply to iPhone…") { store.applying = true }
                            .buttonStyle(.borderedProminent).keyboardShortcut(.defaultAction)
                    }
                    if t.shrink_count > 0 {
                        Button("Choose compression…") { store.reviewCompression() }
                    }
                    Spacer()
                    Button("Undo last choice") { store.undo() }.disabled(!t.can_undo)
                    Button("Discard everything", role: .destructive) { confirming = true }
                }
                Card {
                    if t.items.isEmpty { Text("Nothing staged.").foregroundStyle(.secondary) }
                    ForEach(t.items) { i in
                        HStack(spacing: 10) {
                            RemoteImage(url: Store.base.appendingPathComponent("thumb/\(i.id)")).frame(width: 34, height: 34).clipShape(RoundedRectangle(cornerRadius: 4))
                            Badge(["remove": "Delete", "shrink": "Compress", "protect": "Locked"][i.action] ?? i.action,
                                  i.action == "remove" ? .red : i.action == "protect" ? .green : .blue).frame(width: 84, alignment: .leading)
                            Text(i.key).lineLimit(1).truncationMode(.middle)
                            if i.source == "preticked" { Text("exact copy").font(.caption).foregroundStyle(.secondary) }
                            if let p = i.preset { Text(p).font(.caption).foregroundStyle(.secondary) }
                            Spacer()
                            Text(sizeText(i.bytes)).monospacedDigit().foregroundStyle(.secondary)
                            Button("Clear") { store.decide([i.id], i.action == "remove" ? "keep" : nil) }.controlSize(.small)
                        }
                        Divider()
                    }
                }
            }
        }
        .task(id: store.applying) {
            await store.reloadDecisions()
            waiting = (try? await store.get("api/apply/plan", ApplyPlan.self))?.replaced ?? []
        }
        .confirmationDialog("Discard every choice and draft album?", isPresented: $confirming) {
            Button("Discard everything", role: .destructive) { store.simple("api/discard") }
        } message: { Text("Exact copies will be ticked again. Nothing on the phone is affected.") }
    }
}

/// The last look before anything on the phone changes, then progress, then a receipt.
struct ApplySheet: View {
    @EnvironmentObject var store: Store
    @Environment(\.dismiss) var dismiss
    @State private var plan: ApplyPlan?
    @State private var status: ApplyStatus?
    @State private var running = false
    @State private var problem: String?
    @State private var albums = true
    @State private var copies = true
    @State private var removals = true
    @State private var replaced = false
    @State private var archive = true

    private var finished: Bool { ["done", "failed", "cancelled"].contains(status?.state ?? "") }

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            Text(running ? (finished ? "Finished" : "Applying to the iPhone") : "Apply to the iPhone").font(.title2.weight(.semibold))
            if running, let s = status { progress(s) } else if let p = plan { choices(p) } else { ProgressView().frame(maxWidth: .infinity, minHeight: 200) }
            if let problem { Label(problem, systemImage: "exclamationmark.triangle.fill").foregroundStyle(.orange) }
            HStack {
                Spacer()
                if running, !finished {
                    Button("Stop after this step") { Task { _ = try? await store.post("api/apply/cancel", [:], Store.Reply.self) } }
                } else {
                    Button(running ? "Done" : "Cancel") { close() }.keyboardShortcut(.cancelAction)
                    if !running, let p = plan {
                        Button("Apply") { start() }
                            .buttonStyle(.borderedProminent)
                            .disabled(!p.connected || p.needs_phone_update == true || kinds(p).isEmpty)
                    }
                }
            }
        }
        .padding(20)
        .frame(width: 640)
        .frame(minHeight: 420)
        .task {
            archive = UserDefaults.standard.object(forKey: "archive") as? Bool ?? true
            if let s = try? await store.get("api/apply/status", ApplyStatus.self), !["idle", "done", "failed", "cancelled"].contains(s.state) {
                status = s
                running = true
                await watch()
            }
            await loadPlan()
        }
    }

    private func loadPlan() async {
        do {
            let p = try await store.get("api/apply/plan", ApplyPlan.self)
            plan = p
        } catch { problem = "The plan could not be read from the engine." }
    }

    private func kinds(_ p: ApplyPlan) -> [String] {
        var k: [String] = []
        if albums, !p.albums.isEmpty { k.append("album") }
        if copies, !p.shrinks.isEmpty { k.append("shrink") }
        if removals, p.removals.contains(where: { $0.blocked != true }) { k.append("remove") }
        if replaced, !p.replaced.isEmpty { k.append("replaced") }
        return k
    }

    @ViewBuilder private func choices(_ p: ApplyPlan) -> some View {
        if !p.connected {
            Label("The phone is not connected. Open Cleaner Link on the phone and keep it on screen.", systemImage: "iphone.slash").foregroundStyle(.orange)
        }
        if p.needs_phone_update == true {
            Label("The Cleaner Link app on the phone is an older version that can only read. Install the current one before applying.", systemImage: "arrow.down.app").foregroundStyle(.orange)
        }
        ScrollView {
            VStack(alignment: .leading, spacing: 14) {
                let live = p.removals.filter { $0.blocked != true }
                section($removals, "Delete \(live.count) items · \(sizeText(p.remove_bytes))", live.isEmpty,
                        "The phone asks you to confirm. Deleted items go to Recently Deleted on the phone for 30 days; the space comes back when you empty it there. An exact copy's albums and favourite mark are passed to the copy that stays.") {
                    names(live.map { "\($0.key) · \(sizeText($0.bytes)) · \($0.reason ?? "")" })
                }
                let unmade = p.shrinks.filter { !$0.ready }.count
                section($copies, "Compress \(p.shrinks.count) videos", p.shrinks.isEmpty,
                        "Each smaller copy is saved next to its original with the original's date, place and albums, then checked. The original stays until you approve removing it in a second step: press Apply again afterwards and tick that line."
                        + (unmade > 0 ? " \(unmade) still have to be encoded on this Mac first, which happens as part of this and can take a few minutes for long clips." : "")) {
                    names(p.shrinks.map { "\($0.key) · \(sizeText($0.src_bytes))" + ($0.ready ? " → \(sizeText($0.out_bytes))" : " · to be encoded") })
                }
                if !p.replaced.isEmpty {
                    section($replaced, "Remove \(p.replaced.count) originals whose smaller copy is saved and checked", false,
                            "This is the second approval. It frees \(sizeText(p.replaced.reduce(0) { $0 + $1.bytes - ($1.out_bytes ?? 0) })).") {
                        names(p.replaced.map { "\($0.key) · \(sizeText($0.bytes))" })
                    }
                }
                section($albums, "Create \(p.albums.count) albums", p.albums.isEmpty, "Adds albums only. Nothing is moved or removed, and an existing album with the same name is never reused.") {
                    names(p.albums.map { "\($0.name) · \($0.count) items" + ($0.same_title_exists == true ? " · an album with this name already exists; a new one is made" : "") })
                }
                Divider()
                Toggle(isOn: $archive) {
                    VStack(alignment: .leading, spacing: 2) {
                        Text("Keep a backup on this Mac of everything removed (\(sizeText(p.archive.bytes_needed)))")
                        Text("Saved to \(p.archive.path ?? "") and checked against the phone before each removal. It is only a safety net: delete that folder whenever you are happy with the result. Turn off to skip it: Recently Deleted on the phone (30 days) is then the only way back.")
                            .font(.caption).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
                    }
                }
                .disabled(!(removals || replaced))
                if !p.blocked.isEmpty {
                    Label("\(p.blocked.count) group(s) are held back because every item in them is marked for deletion.", systemImage: "exclamationmark.triangle.fill")
                        .font(.callout).foregroundStyle(.orange)
                }
                if let free = p.phone_free { Text("Free on the phone now: \(sizeText(free)).").font(.caption).foregroundStyle(.secondary) }
            }
        }
        .frame(maxHeight: 440)
    }

    private func section<C: View>(_ on: Binding<Bool>, _ title: String, _ empty: Bool, _ text: String, @ViewBuilder list: () -> C) -> some View {
        VStack(alignment: .leading, spacing: 4) {
            Toggle(isOn: on) { Text(title).font(.headline) }.disabled(empty)
            if !empty {
                Text(text).font(.caption).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
                list()
            }
        }
        .opacity(empty ? 0.5 : 1)
    }

    private func names(_ rows: [String]) -> some View {
        VStack(alignment: .leading, spacing: 1) {
            ForEach(Array(rows.prefix(6).enumerated()), id: \.offset) { _, r in Text(r).font(.caption).monospacedDigit().lineLimit(1).truncationMode(.middle) }
            if rows.count > 6 { Text("and \(rows.count - 6) more").font(.caption).foregroundStyle(.secondary) }
        }
        .padding(.leading, 20)
    }

    @ViewBuilder private func progress(_ s: ApplyStatus) -> some View {
        if s.state == "confirm_on_phone" {
            Label("Confirm on your iPhone", systemImage: "iphone.radiowaves.left.and.right").font(.title3.weight(.semibold)).foregroundStyle(Color.accentColor)
        }
        if finished, s.state == "done", (plan?.replaced.isEmpty == false || (s.results?.imported ?? 0) > 0), (s.results?.removed ?? 0) == 0 {
            Label("The smaller copies are on the phone. Their originals are still there: open Apply again and tick “Remove originals” to free the space.", systemImage: "info.circle")
                .font(.callout).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
        }
        Text(s.message ?? "").fixedSize(horizontal: false, vertical: true)
        if !finished, let p = s.progress { ProgressView(value: Double(p.done), total: Double(max(p.total, 1))) }
        if let r = s.results {
            Grid(alignment: .leading, horizontalSpacing: 20, verticalSpacing: 4) {
                GridRow { Text("Deleted"); Text("\(r.removed ?? 0)").monospacedDigit() }
                GridRow { Text("Smaller copies saved"); Text("\(r.imported ?? 0)").monospacedDigit() }
                GridRow { Text("Albums created"); Text("\(r.albums ?? 0)").monospacedDigit() }
                GridRow { Text("Copied to this Mac first"); Text("\(r.archived ?? 0)").monospacedDigit() }
            }
            if let failed = r.failed, !failed.isEmpty {
                Text("\(failed.count) left as they were").font(.headline).padding(.top, 4)
                ScrollView {
                    VStack(alignment: .leading, spacing: 3) {
                        ForEach(Array(failed.enumerated()), id: \.offset) { _, f in
                            Text("\(f.key ?? "?"): \(f.why ?? "")").font(.caption).fixedSize(horizontal: false, vertical: true)
                        }
                    }.frame(maxWidth: .infinity, alignment: .leading)
                }.frame(maxHeight: 160)
            }
        }
    }

    private func start() {
        guard let p = plan else { return }
        problem = nil
        UserDefaults.standard.set(archive, forKey: "archive")   // your last answer is the next default
        Log.write("apply", "start: \(kinds(p).joined(separator: ",")), backup \(archive)")
        Task {
            guard let r = try? await store.post("api/apply", ["kinds": kinds(p), "archive": archive], ApplyStatus.Started.self) else {
                problem = "The engine did not accept the request."
                return
            }
            if let e = r.error {
                problem = e
                return
            }
            running = true
            await watch()
        }
    }

    private func watch() async {
        while !Task.isCancelled {
            if let s = try? await store.get("api/apply/status", ApplyStatus.self) {
                if s.state != status?.state { Log.write("apply", "\(s.state): \(s.message ?? "")") }
                status = s
                if finished {
                    for f in s.results?.failed ?? [] { Log.write("apply", "left as it was: \(f.key ?? "?"): \(f.why ?? "")") }
                    break
                }
            }
            try? await Task.sleep(nanoseconds: 700_000_000)
        }
    }

    private func close() {
        dismiss()
        Task { await store.load() }
    }
}

// MARK: iPhone

struct PhoneView: View {
    @EnvironmentObject var store: Store

    var body: some View {
        Page {
            if let l = store.link, l.enabled {
                if let d = l.device {
                    LazyVGrid(columns: tileColumns, spacing: 12) {
                        Tile(value: l.connected == true ? "Connected" : "Not responding", caption: "\(d.name ?? "iPhone"), iOS \(d.os ?? "?")")
                        Tile(value: d.access == "full" ? "Whole library" : d.access == "limited" ? "Selected photos" : "No access",
                             caption: "\(l.items ?? 0) items visible to the Mac. Shared albums and the Hidden album are never listed.")
                        Tile(value: sizeText(d.free), caption: "free on the phone, of \(sizeText(d.capacity))")
                        Tile(value: sizeText(l.scratch_bytes), caption: "of originals on this Mac right now (limit \(sizeText(l.scratch_budget)); oldest are dropped first)")
                    }
                    if l.connected != true {
                        Label("The companion app has stopped answering. Open Cleaner Link on the phone and keep it on screen. Everything analysed so far is kept.", systemImage: "exclamationmark.triangle")
                            .foregroundStyle(.orange)
                    }
                    Card {
                        Text(l.stage == "ready" ? "Analysis complete" : "Working: \(l.stage ?? "")").font(.headline)
                        ProgressView(value: Double(l.analysed ?? 0), total: Double(max(l.items ?? 1, 1)))
                        Text("\(l.analysed ?? 0) of \(l.items ?? 0) items analysed. You can start reviewing before it finishes.")
                            .font(.caption).foregroundStyle(.secondary)
                    }
                }
                if l.device == nil || l.connected != true { pairing(l) }
            } else {
                Lead("This workspace holds a folder scan, so there is no phone to connect.")
            }
        }
    }

    @ViewBuilder func pairing(_ l: LinkStatus) -> some View {
        Card {
            Text("Connect your iPhone").font(.headline)
            HStack(alignment: .center, spacing: 28) {
                if let code = l.pairing, let img = qrImage(code) {
                    Image(nsImage: img).interpolation(.none).resizable().frame(width: 210, height: 210)
                        .padding(8).background(.white, in: RoundedRectangle(cornerRadius: 8))
                }
                VStack(alignment: .leading, spacing: 8) {
                    Text("1. Open **Cleaner Link** on the iPhone.")
                    Text("2. Tap **Scan the code** and point it here.")
                    Text("3. For photo access, choose **Limit Access** to try a few items, or full access for the whole library.")
                    Text("4. Keep the app open on the phone while the Mac works.")
                    Text("Reading changes nothing on the phone. Changes happen only when you press Apply in the Tray, and deletions are confirmed on the phone itself.")
                        .font(.caption).foregroundStyle(.secondary)
                }.frame(maxWidth: 420, alignment: .leading)
            }
        }
    }
}

/// Right-click on one of a group: the quick way to keep a different one from the suggestion.
struct KeepMenu: View {
    @EnvironmentObject var store: Store
    let asset: Asset
    let members: [Asset]
    var body: some View {
        Button("Keep only this one, delete the rest") { store.settle(members, keep: asset.id) }
        Button("Keep this one too") { store.decide([asset.id], "keep") }
        Button(store.removing(asset.id) ? "Do not delete this one" : "Delete this one") { store.toggleRemove(asset.id) }
        Button(store.locked(asset.id) ? "Unlock" : "Lock") { store.toggleLock([asset.id]) }
    }
}
