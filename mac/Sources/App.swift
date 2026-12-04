import CoreImage.CIFilterBuiltins
import SwiftUI

@main
struct PhotoCleanerApp: App {
    @NSApplicationDelegateAdaptor(Quitter.self) var quitter
    @StateObject private var store = Store()

    var body: some Scene {
        Window("Photo Cleaner", id: "main") {
            RootView()
                .environmentObject(store)
                .frame(minWidth: 1100, minHeight: 700)
                .onAppear {
                    quitter.store = store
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
    }
}

final class Quitter: NSObject, NSApplicationDelegate {
    var store: Store?
    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool { true }
    func applicationWillTerminate(_ notification: Notification) {
        MainActor.assumeIsolated { store?.stop() }
    }
}

struct RootView: View {
    @EnvironmentObject var store: Store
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
            VStack(spacing: 0) {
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
                    case .event: EventsView()
                    case .videos, .shots, .all: ItemsView()
                    case .tray: TrayView()
                    case .phone: PhoneView()
                    }
                }
            }
            .frame(maxWidth: .infinity, maxHeight: .infinity)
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
        .alert("Photo Cleaner", isPresented: Binding(get: { store.problem != nil }, set: { if !$0 { store.problem = nil } })) {
            Button("OK") { store.problem = nil }
        } message: { Text(store.problem ?? "") }
        .alert(overrideTitle, isPresented: Binding(get: { store.overrideAsk != nil }, set: { if !$0 { store.overrideAsk = nil } })) {
            Button((store.overrideAsk?.edited.count ?? 0) == 1 ? "Keep only the edited version" : "Keep only the edited versions") { store.answerOverride(include: true) }
            if !(store.overrideAsk?.others.isEmpty ?? true) {
                Button("Leave the edited ones out") { store.answerOverride(include: false) }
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
        let n = store.overrideAsk?.edited.count ?? 0
        return n == 1 ? "This clip was edited in Photos" : "\(n) of these were edited in Photos"
    }

    /// What is given up, said before it is staged.
    var overrideText: String {
        let list = store.overrideAsk?.edited ?? []
        let whole = list.reduce(Int64(0)) { $0 + $1.bytes }
        let shown = list.reduce(Int64(0)) { $0 + ($1.rendered_bytes ?? $1.bytes) }
        let one = list.count == 1
        return "The phone keeps two files for \(one ? "it" : "each"): the unedited original and the edited version you see. Together \(one ? "they" : "these clips") take \(sizeText(whole)).\n\n"
            + "Saying yes keeps only the edited \(one ? "version" : "versions"), exactly as \(one ? "it looks" : "they look") now, with nothing re-encoded. About \(sizeText(whole - shown)) comes back. "
            + "What you give up: the edit can no longer be undone in Photos, because the unedited original goes.\n\n"
            + "Nothing changes on the phone until you apply. You can still pick a smaller size for any of them afterwards."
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
