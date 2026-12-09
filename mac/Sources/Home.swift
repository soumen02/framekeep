import SwiftUI

// Home: how much room there is, where the space sits, what to look at first, how far you have got.
// Everything here is counted in space, because space is what you came for.

/// Sizes the way people say them: "297 GB", "54.1 GB", "1.61 GB", "840 MB".
func roomy(_ n: Int64?) -> String {
    guard let n else { return "unknown" }
    let g = Double(n) / 1e9
    if g >= 100 { return String(format: "%.0f GB", g) }
    if g >= 10 { return String(format: "%.1f GB", g) }
    if g >= 1 { return String(format: "%.2f GB", g) }
    return String(format: "%.0f MB", Double(n) / 1e6)
}

/// How long reading that many items from the phone takes, from the rate measured on a real library.
func readingTime(_ items: Int) -> String {
    let minutes = Double(items) / 14 / 60
    return minutes < 1 ? "under a minute" : "about \(Int(minutes.rounded(.up))) min"
}

struct HomeView: View {
    @EnvironmentObject var store: Store

    var body: some View {
        if let p = store.plan {
            hero(p)
            Ledger(plan: p)
            phoneLine
            Text("Where to start").font(.title3.weight(.semibold)).padding(.top, 10)
            let next = p.sittings.first { !$0.done }?.key
            ForEach(Array(p.sittings.enumerated()), id: \.element.id) { i, s in
                SittingRow(number: i + 1, sitting: s, first: s.key == next)
            }
            keepsakes
            if p.years.count > 1 { years(p) }
            everything(p)
        }
    }

    private func hero(_ p: Plan) -> some View {
        VStack(alignment: .leading, spacing: 6) {
            Text(p.phone_free.map { "\(roomy($0)) free on your iPhone" } ?? "\(roomy(p.bytes)) in this library")
                .font(.system(size: 34, weight: .semibold, design: .rounded))
            if p.could_bytes > p.bytes / 100 {
                Text("Your photos and videos take \(roomy(p.bytes)). Compressing videos and clearing extra copies could give back roughly \(roomy(p.could_bytes)), before you delete anything you care about.")
                    .font(.title3).foregroundStyle(.secondary).frame(maxWidth: 720, alignment: .leading).fixedSize(horizontal: false, vertical: true)
                Text("An estimate from sizes and lengths. It firms up as clips are read.")
                    .font(.caption).foregroundStyle(.tertiary)
            } else {
                Text("Your photos and videos take \(roomy(p.bytes)), in \(p.items) items.")
                    .font(.title3).foregroundStyle(.secondary)
            }
            if let n = p.cropped_items, n > 0, let whole = p.cropped_bytes, let spare = p.cropped_spare {
                // Nobody edited these. The Camera keeps the whole 4:3 frame behind every video shot from Photo mode.
                HStack(alignment: .firstTextBaseline, spacing: 10) {
                    Label("\(n) quick videos take \(roomy(whole)) because the phone holds each one twice. They were shot from Photo mode, where the camera records the full 4:3 frame and keeps it behind the 16:9 clip you see. Keeping one copy of each, the one you see, gives back about \(roomy(spare)) with nothing re-encoded.",
                          systemImage: "square.on.square")
                        .font(.callout).foregroundStyle(.secondary).frame(maxWidth: 640, alignment: .leading).fixedSize(horizontal: false, vertical: true)
                    Button("Keep one copy of each…") { store.keepOneCopy() }.controlSize(.small)
                        .help("You are told what goes and what comes back, then asked. Nothing changes on the phone until you apply.")
                    Button("Show them") { store.showEdited(kind: "cropped") }.controlSize(.small)
                }
                .padding(.top, 4)
            }
            if let n = p.edits_unread, n > 0 {
                Label("\(n) edited videos have not said yet what was edited in them. That comes over, a moment each, while Framekeep Link is open on the phone.",
                      systemImage: "hourglass")
                    .font(.callout).foregroundStyle(.secondary).padding(.top, 4)
            }
            if let n = p.edited_items, n > 0, let whole = p.edited_bytes, let spare = p.edited_spare {
                // Flagged, not hidden: these are yours to override.
                HStack(alignment: .firstTextBaseline, spacing: 10) {
                    Label("\(n) more clips take \(roomy(whole)) because the phone keeps an untouched original beside the version you see: clips you edited in Photos, Cinematic, and slow motion you adjusted. They are left alone unless you say otherwise. Keeping only the versions you see would give back about \(roomy(spare)) with nothing re-encoded."
                          + ((p.single_items ?? 0) > 0 ? " \(p.single_items ?? 0) more (ProRes and plain slow motion, \(roomy(p.single_bytes ?? 0))) can be converted when you say so." : ""),
                          systemImage: "flag")
                        .font(.callout).foregroundStyle(.secondary).frame(maxWidth: 640, alignment: .leading).fixedSize(horizontal: false, vertical: true)
                    Button("Show them") { store.showEdited() }.controlSize(.small)
                }
                .padding(.top, 4)
            }
            if let locked = p.hdr_locked_bytes, let share = p.standard_share, locked > p.could_bytes / 4 {
                Label("Roughly \(roomy(locked)) more is in clips that are left alone unless you say so: edited in Photos, Cinematic, slow motion and ProRes. Of the \(p.videos_read ?? 0) clips read so far, \(Int((share * 100).rounded()))% by size can be compressed.",
                      systemImage: "info.circle")
                    .font(.callout).foregroundStyle(.secondary).frame(maxWidth: 720, alignment: .leading).fixedSize(horizontal: false, vertical: true)
                    .padding(.top, 4)
            }
        }
        .padding(.top, 6)
    }

    /// The phone link, said once and quietly. Reading is something the app does for you, not a job of yours.
    @ViewBuilder private var phoneLine: some View {
        if let l = store.link, l.enabled {
            let on = l.connected == true
            if (l.queued ?? 0) > 0 {
                Label(on ? "Reading from the phone: \(l.queued ?? 0) to go, largest first. Keep Framekeep Link open there. You can work on what has arrived."
                                  : "\(l.queued ?? 0) items are waiting to be read. Open Framekeep Link on the phone.",
                      systemImage: on ? "arrow.down.circle" : "iphone.slash")
                    .font(.callout).foregroundStyle(on ? Color.secondary : Color.orange)
            } else if !on, (l.held ?? 0) > 0 {
                Label("The iPhone is not connected. Open Framekeep Link there before starting something new.", systemImage: "iphone.slash")
                    .font(.callout).foregroundStyle(.orange)
            } else if let n = l.edits_left, n > 0, on {
                Label("Everything is read. Now asking the phone what was edited in \(n) videos, to tell the camera's own crops from your edits.", systemImage: "wand.and.stars")
                    .font(.callout).foregroundStyle(.secondary)
            } else if let n = l.frames_left, n > 0, l.stage == "making video frames" || !on {
                Label(on ? "Everything is read. Now fetching larger frames for \(n) videos, biggest first, so you can look through them with the phone away."
                         : "Everything is read, so you can work with the phone away. \(n) videos still have only small frames to look through; the larger ones come next time Framekeep Link is open.",
                      systemImage: on ? "film.stack" : "checkmark.circle")
                    .font(.callout).foregroundStyle(.secondary)
            }
        }
    }

    /// Albums run across every year and every sitting: the things you want kept together wherever they turn up.
    private var keepsakes: some View {
        VStack(alignment: .leading, spacing: 8) {
            Text("Things to keep together").font(.title3.weight(.semibold)).padding(.top, 10)
            Text("Bank screenshots, documents, baby photos: they turn up in every year. Press B on anything, on any screen, to file it in a running album. What you file is kept and counts as looked at.")
                .font(.callout).foregroundStyle(.secondary).frame(maxWidth: 720, alignment: .leading).fixedSize(horizontal: false, vertical: true)
            let albums = store.tray?.albums ?? []
            if !albums.isEmpty {
                HStack(spacing: 8) {
                    ForEach(albums) { a in
                        Label("\(a.name ?? "") · \(a.items ?? 0)", systemImage: "rectangle.stack")
                            .font(.callout).padding(.horizontal, 10).padding(.vertical, 6)
                            .background(.background.secondary, in: Capsule())
                    }
                }
            }
        }
    }

    private func years(_ p: Plan) -> some View {
        VStack(alignment: .leading, spacing: 8) {
            Text("Or go year by year").font(.title3.weight(.semibold)).padding(.top, 10)
            Text("For when the big wins are done and you want to tidy a stretch of your life. Whatever you settle here counts above too.")
                .font(.callout).foregroundStyle(.secondary)
            LazyVGrid(columns: [GridItem(.adaptive(minimum: 150), spacing: 10)], spacing: 10) {
                ForEach(p.years) { y in
                    Button { store.begin(y.sitting) } label: {
                        VStack(alignment: .leading, spacing: 5) {
                            HStack {
                                Text(y.year).font(.headline)
                                Spacer()
                                if y.settled >= y.items { Image(systemName: "checkmark.circle.fill").foregroundStyle(.green) }
                            }
                            Text("\(roomy(y.bytes)) · \(y.items) items").font(.caption).monospacedDigit().foregroundStyle(.secondary)
                            Meter(done: Double(y.settled_bytes) / Double(max(y.bytes, 1)))
                        }
                        .padding(10)
                        .background(.background.secondary, in: RoundedRectangle(cornerRadius: 10))
                        .contentShape(Rectangle())
                    }
                    .buttonStyle(.plain)
                    .help(y.unread > 0 ? "\(y.unread) still on the phone. Opening this reads them, \(readingTime(y.unread))." : "All read. Open to look through it.")
                }
            }
        }
    }

    @ViewBuilder private func everything(_ p: Plan) -> some View {
        if let l = store.link, l.enabled, (l.held ?? 0) + (l.queued ?? 0) > 0 {
            HStack(spacing: 10) {
                Text("Rather have it all here at once? That is \(readingTime(l.held ?? 0)) with the phone open, and about \(roomy(Int64(l.held ?? 0) * 270_000)) on this Mac.")
                    .font(.caption).foregroundStyle(.secondary)
                Button("Read the whole library") { store.read(["policy": "all"], what: "the whole library") }.controlSize(.small)
                if (l.queued ?? 0) > 0 {
                    Button("Pause reading") { store.read(["all": true, "hold": true, "policy": "chosen"], what: "") }.controlSize(.small)
                }
            }
            .padding(.top, 4)
        }
    }
}

/// One bar for the whole library: what is back, what is waiting for Apply, what you have looked at and kept, what is left.
struct Ledger: View {
    let plan: Plan

    private var parts: [(String, Int64, Color, String)] {
        let rest = max(0, plan.bytes - plan.settled_bytes)
        return [
            ("freed", plan.freed_bytes, .green, "freed so far"),
            ("staged", plan.staged_bytes, .orange, "staged, waiting for Apply"),
            ("kept", plan.kept_bytes, Color.primary.opacity(0.45), "looked at and kept"),
            ("rest", rest, Color.primary.opacity(0.1), "without a saved choice"),
        ]
    }

    var body: some View {
        let total = Double(max(parts.reduce(0) { $0 + $1.1 }, 1))
        VStack(alignment: .leading, spacing: 8) {
            GeometryReader { geo in
                HStack(spacing: 2) {
                    ForEach(parts, id: \.0) { p in
                        if p.1 > 0 {
                            Rectangle().fill(p.2)
                                .frame(width: p.0 == "rest" ? nil : max(4, geo.size.width * Double(p.1) / total))
                        }
                    }
                }
                .clipShape(RoundedRectangle(cornerRadius: 6))
            }
            .frame(height: 16)
            HStack(spacing: 22) {
                ForEach(parts, id: \.0) { p in
                    HStack(spacing: 6) {
                        Circle().fill(p.2).frame(width: 8, height: 8)
                        Text(roomy(p.1)).font(.callout.weight(.medium)).monospacedDigit()
                        Text(p.3).font(.callout).foregroundStyle(.secondary)
                    }
                }
            }
        }
        .padding(.vertical, 6)
    }
}

struct Meter: View {
    let done: Double
    var body: some View {
        GeometryReader { geo in
            ZStack(alignment: .leading) {
                Capsule().fill(Color.primary.opacity(0.1))
                Capsule().fill(done >= 1 ? Color.green : Color.accentColor).frame(width: done <= 0 ? 0 : max(4, geo.size.width * min(done, 1)))
            }
        }
        .frame(height: 4)
    }
}

struct SittingRow: View {
    @EnvironmentObject var store: Store
    let number: Int
    let sitting: Sitting
    let first: Bool

    var body: some View {
        let s = sitting
        HStack(alignment: .top, spacing: 14) {
            ZStack {
                Circle().fill(s.done ? Color.green : first ? Color.accentColor : Color.primary.opacity(0.12)).frame(width: 30, height: 30)
                if s.done { Image(systemName: "checkmark").font(.callout.weight(.bold)).foregroundStyle(.white) }
                else { Text("\(number)").font(.callout.weight(.semibold)).foregroundStyle(first ? .white : .primary) }
            }
            VStack(alignment: .leading, spacing: 5) {
                HStack(alignment: .firstTextBaseline, spacing: 8) {
                    Text(s.title).font(.headline)
                    Text(roomy(s.bytes)).font(.headline).monospacedDigit().foregroundStyle(.secondary)
                }
                Text(s.line).font(.callout).foregroundStyle(.secondary)
                if let saving = s.saving, saving > 0 {
                    Text("About \(roomy(saving)) back \(s.saving_note ?? "")").font(.callout.weight(.medium)).foregroundStyle(.green)
                } else if let note = s.saving_note, s.saving == nil {
                    Text(note.prefix(1).uppercased() + note.dropFirst()).font(.callout).foregroundStyle(.secondary)
                }
                HStack(spacing: 10) {
                    Meter(done: Double(s.settled) / Double(max(s.items, 1))).frame(width: 180)
                    Text(status(s)).font(.caption).monospacedDigit().foregroundStyle(.secondary)
                }
                .padding(.top, 2)
            }
            Spacer(minLength: 10)
            if first {
                Button(s.settled > 0 ? "Continue" : "Start") { store.begin(s) }.buttonStyle(.borderedProminent).controlSize(.large)
                    .keyboardShortcut(.defaultAction)
            } else {
                Button(s.done ? "Reopen" : s.settled > 0 ? "Continue" : "Start") { store.begin(s) }.controlSize(.large)
            }
        }
        .padding(16)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(.background.secondary, in: RoundedRectangle(cornerRadius: 12))
        .overlay { if first { RoundedRectangle(cornerRadius: 12).strokeBorder(Color.accentColor.opacity(0.5), lineWidth: 1.5) } }
    }

    private func status(_ s: Sitting) -> String {
        var t = s.done ? "All \(s.items) looked at" : "\(s.settled) of \(s.items) looked at"
        if s.reading > 0 { t += " · reading \(s.reading) now" }
        else if s.unread > 0 { t += " · \(s.unread) still on the phone, read when you start (\(readingTime(s.unread)))" }
        return t
    }
}

/// Shown above whatever screen a sitting is being worked in: where you are, and the way out.
struct SittingBar: View {
    @EnvironmentObject var store: Store
    let sitting: Sitting

    var body: some View {
        let s = store.current(sitting)
        VStack(spacing: 0) {
            HStack(spacing: 12) {
                Button { store.go(.overview) } label: { Image(systemName: "chevron.left") }.buttonStyle(.borderless).help("Back to Home. Your place is kept.")
                Text(s.title).font(.headline)
                Text("\(s.settled) of \(s.items) looked at" + (s.reading > 0 ? " · \(s.reading) still arriving from the phone" : ""))
                    .font(.callout).monospacedDigit().foregroundStyle(.secondary)
                Spacer()
                if let t = store.tray, t.remove_count + t.shrink_count > 0 {
                    Text("\(t.remove_count + t.shrink_count) staged").font(.callout).monospacedDigit().foregroundStyle(.orange)
                }
                Button("Done · keep the rest") { store.finishSitting() }
                    .help("Everything here you have not marked is kept as it is, and this counts as looked at. One step, undo with Z. (⌘Return)")
            }
            .padding(.horizontal, 20).padding(.vertical, 8)
            Meter(done: Double(s.settled) / Double(max(s.items, 1))).padding(.horizontal, 20).padding(.bottom, 6)
            Divider()
        }
        .background(.bar)
    }
}
