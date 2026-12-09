import AppKit
import AVFoundation

// Everything the keyboard does. One place decides which screen a key belongs to,
// so every screen can be worked without the mouse.

extension NSEvent {
    var ch: String { (charactersIgnoringModifiers ?? "").lowercased() }
    var shift: Bool { modifierFlags.contains(.shift) }
}

extension Store {
    var usesBrowser: Bool {
        [.videos, .shots, .all].contains(screen)
    }

    func handleKey(_ e: NSEvent) -> Bool {
        if e.modifierFlags.contains(.command) {      // only ⌘A and ⌘C are passed in with a modifier
            if e.charactersIgnoringModifiers == "c" {
                let list: [Asset]
                if let r = review { list = r.current.members.indices.contains(r.focus) ? [r.current.members[r.focus]] : [] }
                else if usesBrowser { list = browser.targets }
                else if [.exact, .similar].contains(screen) {
                    let groups = visibleGroups(screen.rawValue)
                    list = groups.isEmpty ? [] : groups[min(groupCursor, groups.count - 1)].members
                } else { list = [] }
                guard !list.isEmpty else { return false }
                copyPictures(list)
                return true
            }
            guard review == nil, usesBrowser else { return false }
            browser.selectAll()
            return true
        }
        if review != nil { return reviewKey(e) }
        switch screen {
        case .videos, .shots, .all: return browser.key(e)
        case .exact, .similar: return groupsKey(e)
        case .overview: return overviewKey(e)
        case .tray:
            if e.ch == "z" { undo(); return true }
            return false
        case .phone: return false
        }
    }

    // MARK: review

    private func setReview(_ f: (inout ReviewSession) -> Void) {
        guard var r = review else { return }
        f(&r)
        review = r
    }

    func focusMember(_ i: Int) {
        setReview { r in r.focus = min(max(i, 0), r.current.members.count - 1) }
        activePlayer?.pause()
        activePlayer = nil
        playing = false
        showFrame(nil)
        note = ""
    }

    func moveFocus(_ d: Int) {
        guard let r = review else { return }
        let n = r.focus + d
        if n >= 0, n < r.current.members.count { return focusMember(n) }
        // Left and right stay inside the group. Only up, down, Return and A change group.
        if r.grouped { say(d > 0 ? "Last one in this group. ↓ goes to the next group." : "First one in this group. ↑ goes to the group before.") }
        else { say(d > 0 ? "That was the last one." : "This is the first one.") }
    }

    func moveUnit(_ d: Int, finish: Bool = false) {
        guard let r = review else { return }
        let receipt = d > 0 ? finishUnit(always: finish) : nil
        let n = r.index + d
        guard n >= 0, n < r.units.count else {
            say([receipt, d > 0 ? "That was the last group." : "This is the first group."].compactMap { $0 }.joined(separator: "  ·  "))
            return
        }
        if let receipt { say(receipt) }
        showUnit(n)
    }

    private func showUnit(_ n: Int) {
        guard let r = review, r.units.indices.contains(n) else { return }
        setReview { r in
            r.index = n
            r.focus = firstOther(r.current)
            r.touched = false
        }
        resume[r.key] = n
        activePlayer?.pause()
        activePlayer = nil
        zoomed = false
        pan = .zero
        playing = false
        showFrame(nil)
        note = ""
    }

    /// After Undo of a finished group: back to that group, so you see what came back.
    func returnTo(_ key: String, _ index: Int) {
        guard let r = review, r.key == key, r.index != index else { return }
        showUnit(index)
    }

    // MARK: choosing inside a group
    //
    // You mark either the winners or the losers, and moving on to the next group settles the rest:
    // star some and the unstarred go; only delete some and the others stay. The suggested one starts
    // out starred and stays kept unless you let go of it. Nothing is marked before you move on, so
    // starring one photo never condemns the ones you have not looked at yet, and leaving with Esc or
    // going back leaves them alone. A group you only pass through is not touched. Either way every
    // photo in the group ends up with a choice, which is what makes the group done.

    /// The ones you are keeping in this group: starred, locked, or to be compressed.
    func held(_ u: ReviewUnit) -> [Asset] {
        u.members.filter { ["keep", "protect", "shrink"].contains(action($0.id) ?? "") }
    }

    func undecided(_ u: ReviewUnit) -> [Asset] { u.members.filter { decisions[$0.id] == nil } }

    /// The suggested one, for as long as you have not chosen anything for it. It counts as starred.
    func soft(_ u: ReviewUnit) -> Asset? { u.members.first { $0.id == u.keeper && decisions[$0.id] == nil } }

    /// Everything starred, held on screen to compare against: your picks and the suggested one.
    func pinned(_ u: ReviewUnit) -> [Asset] {
        let ids = Set(held(u).map(\.id) + (soft(u).map { [$0.id] } ?? []))
        return u.members.filter { ids.contains($0.id) }
    }

    /// Leaving a group forwards after choosing in it: whatever has no choice yet gets one.
    /// One Undo step. Returns a line saying what happened, or nil when there was nothing to do.
    private func finishUnit(always: Bool) -> String? {
        guard let r = review, r.grouped, r.current.members.count > 1, r.touched || always else { return nil }
        let u = r.current, open = undecided(u)
        guard !open.isEmpty else { return nil }
        if held(u).isEmpty {
            // Nothing starred by you: only what you deleted goes, the others stay.
            let gone = u.members.filter { removing($0.id) }
            guard !gone.isEmpty else { return nil }
            change([Change(ids: open.map(\.id), action: "keep")])
            lastSettled = (r.key, r.index)
            return "\(gone.count) to delete, the other \(open.count) kept · Z undoes"
        }
        let kept = pinned(u), rest = open.filter { $0.id != u.keeper }
        var changes = [Change(ids: open.filter { $0.id == u.keeper }.map(\.id), action: "keep"),
                       Change(ids: rest.map(\.id), action: "remove")]
        changes.removeAll { $0.ids.isEmpty }
        change(changes)
        lastSettled = (r.key, r.index)
        return rest.isEmpty ? nil
            : "Kept \(kept.count), \(rest.count) to delete · \(sizeText(rest.reduce(0) { $0 + $1.bytes })) · Z brings them back"
    }

    /// Keep one, remove the rest of the group, move on. Locked items are never touched.
    func settle(_ members: [Asset], keep: Int) {
        let rest = members.map(\.id).filter { $0 != keep && !locked($0) }
        var changes = [Change(ids: rest, action: "remove")]
        if !locked(keep) { changes.insert(Change(ids: [keep], action: "keep"), at: 0) }
        change(changes)
        if let r = review, r.grouped { lastSettled = (r.key, r.index) }
    }

    func keepAll(_ members: [Asset]) {
        change([Change(ids: members.map(\.id).filter { !locked($0) }, action: "keep")])
        if let r = review, r.grouped { lastSettled = (r.key, r.index) }
    }

    /// After a choice: on to the next one. In a group that is the next photo still without a choice.
    private func afterChoice() {
        guard let r = review else { return }
        let m = r.current.members
        if r.grouped, m.count > 1 {
            let order = Array(m.indices.dropFirst(r.focus + 1)) + Array(m.indices.prefix(r.focus))
            if let i = order.first(where: { decisions[m[$0].id] == nil }) { focusMember(i) }
        } else if r.focus + 1 < m.count { focusMember(r.focus + 1) }
        else if !r.grouped { say("That was the last one.") }
    }

    /// S: keep this one. In a group it joins the ones held on the left; pressed again, it lets go.
    private func star(_ a: Asset) {
        guard let r = review else { return }
        let choosing = r.grouped && r.current.members.count > 1
        setReview { $0.touched = true }
        if choosing, soft(r.current)?.id == a.id {
            // The suggested one is starred to begin with. S on it lets go of it, like any other star.
            setReview { $0.units[$0.index].keeper = nil }
            return say("No longer starred.")
        }
        switch action(a.id) {
        case "keep" where choosing: return decide([a.id], nil)
        case "protect": say("Locked, so it is kept whatever happens.")
        case "shrink": say("Already kept: it is set to be compressed.")
        default: decide([a.id], "keep")
        }
        afterChoice()
    }

    private func nudge(_ dx: CGFloat, _ dy: CGFloat) {
        if zoomed {
            pan = CGSize(width: pan.width - dx * 120, height: pan.height - dy * 120)
        } else if let p = activePlayer, dx != 0 {
            let t = max(0, p.currentTime().seconds + Double(dx) * 5)
            p.seek(to: CMTime(seconds: t, preferredTimescale: 600), toleranceBefore: .zero, toleranceAfter: .zero)
        } else if dx != 0 {
            stepFrame(Int(dx))   // no clip fetched: step through its frames instead
        }
    }

    func chooseOption(_ a: Asset, _ key: String?) {
        guard a.isVideo else { return }
        guard let key else {
            if action(a.id) == "shrink" { decide([a.id], nil) }
            return
        }
        decide([a.id], "shrink", preset: key)
    }

    func trial(_ a: Asset) {
        guard a.isVideo, let key = chosenOption(a) ?? a.suggested ?? a.options?.first?.key else {
            say(a.why_not ?? "This clip cannot be compressed.")
            return
        }
        say("Making a trial copy on this Mac…")
        simple("api/shrink", ["asset_id": a.id, "preset": key]) { [weak self] in await self?.reloadAsset(a.id) }
    }

    func trialJob(_ a: Asset) -> Job? {
        let ready = (a.jobs ?? []).filter { $0.status == "ready" }
        return ready.first { $0.preset == chosenOption(a) } ?? ready.first
    }

    func reviewKey(_ e: NSEvent) -> Bool {
        guard let r = review else { return false }
        let unit = r.current, a = r.focused
        switch e.keyCode {
        case 53: endReview(); return true
        case 123: if e.shift { nudge(-1, 0) } else { moveFocus(-1) }; return true
        case 124: if e.shift { nudge(1, 0) } else { moveFocus(1) }; return true
        case 126: if e.shift { nudge(0, -1) } else if r.grouped { moveUnit(-1) } else { moveFocus(-1) }; return true
        case 125: if e.shift { nudge(0, 1) } else if r.grouped { moveUnit(1) } else { moveFocus(1) }; return true
        case 36, 76: if r.grouped { moveUnit(1) } else { moveFocus(1) }; return true
        case 49:
            if a.kind == "photo" {
                zoomed.toggle()
                if !zoomed { pan = .zero }
            } else if a.isVideo, activePlayer == nil, a.sheet != nil {
                flip()               // nothing is fetched for this; P plays the real clip
            } else { playing.toggle() }
            return true
        case 51, 117: markRemove(a); return true
        default: break
        }
        if let n = Int(e.ch), a.isVideo {
            if n == 0 { chooseOption(a, nil) }
            else if let opts = a.options, n <= opts.count { chooseOption(a, opts[n - 1].key) }
            else { NSSound.beep() }
            return true
        }
        if !["", " "].contains(e.ch) { Log.write("key", "review \(e.ch) on item \(a.id)") }
        switch e.ch {
        // The left hand rests on A S D F while the right stays on the arrows. The older letters still work.
        case "d", "x": markRemove(a)
        case "s", "k", "r": star(a)
        case "a":
            // Done with this group. With nothing starred, the suggested one is kept.
            guard r.grouped, unit.members.count > 1 else { return true }
            if held(unit).isEmpty {
                let pick = pinned(unit).first ?? (removing(a.id) ? unit.members.first { !removing($0.id) } : nil) ?? a
                settle(unit.members, keep: pick.id)
            }
            moveUnit(1, finish: true)
        case "w", "o":
            guard r.grouped, unit.members.count > 1 else { return true }
            settle(unit.members, keep: a.id)
            moveUnit(1)
        case "e", "u":
            guard r.grouped else { return true }
            keepAll(unit.members)
            moveUnit(1)
        case "l": toggleLock([a.id])
        case "i": copyID([a])
        case "z": undo()
        case "f":
            zoomed.toggle()
            if !zoomed { pan = .zero }
        case "=", "+":
            zoomScale = zoomed ? min(10, zoomScale * 1.4) : zoomScale
            zoomed = true
        case "-":
            zoomScale = max(1.5, zoomScale / 1.4)
        case "p":
            stopFlip()
            playing.toggle()
        case "t": trial(a)
        case "c":
            if let j = trialJob(a) { videoCompare = VideoPair(asset: a, job: j) }
            else if a.isVideo { say("No trial copy yet. Press T to make one.") }
        default: return false
        }
        return true
    }

    private func markRemove(_ a: Asset) {
        setReview { $0.touched = true }
        if removing(a.id) { return decide([a.id], "keep") }   // pressed twice, delete turns into keep
        guard !locked(a.id) else { return say("Locked. Press L to unlock it first.") }
        decide([a.id], "remove")
        afterChoice()
    }

    // MARK: lists of groups

    func groupsKey(_ e: NSEvent) -> Bool {
        let lens = screen.rawValue
        if e.ch == "h" {   // before the empty check: with every group done and hidden, this brings them back
            hideResolved.toggle()
            groupCursor = 0
            return true
        }
        let list = visibleGroups(lens)
        guard !list.isEmpty else { return false }
        let cur = min(groupCursor, list.count - 1)
        switch e.keyCode {
        case 126: groupCursor = max(cur - 1, 0); return true
        case 125: groupCursor = min(cur + 1, list.count - 1); return true
        case 36, 76, 49: reviewGroups(lens, title: screen.title, at: list[cur].id); return true
        default: break
        }
        let g = list[cur]
        let next = min(cur + (hideResolved ? 0 : 1), list.count - 1)
        // A group you have already been part of the way through keeps every choice you made in it:
        // only the photos with no choice yet are filled in.
        let open = g.members.filter { decisions[$0.id] == nil }
        let partly = !open.isEmpty && open.count < g.members.count
        switch e.ch {
        case "a":
            let keeper = g.members.first { $0.keeper == 1 }?.id ?? g.members[0].id
            if partly {
                var changes = [Change(ids: open.map(\.id).filter { $0 != keeper }, action: "remove")]
                if open.contains(where: { $0.id == keeper }) { changes.insert(Change(ids: [keeper], action: "keep"), at: 0) }
                change(changes.filter { !$0.ids.isEmpty })
            } else {
                settle(g.members, keep: keeper)
            }
            groupCursor = next
        case "e", "u":
            keepAll(partly ? open : g.members)
            groupCursor = next
        case "z": undo()
        default: return false
        }
        return true
    }

    // MARK: timeline

    var monthList: [String] { Array(Set(months.map(\.month))).sorted() }

    func overviewKey(_ e: NSEvent) -> Bool {
        let list = monthList
        guard !list.isEmpty else { return false }
        switch e.keyCode {
        case 123, 124:
            let d = e.keyCode == 123 ? -1 : 1
            guard let f = from, let t = to, let fi = list.firstIndex(of: f), let ti = list.firstIndex(of: t) else {
                let m = d > 0 ? list[0] : list[list.count - 1]
                from = m
                to = m
                return true
            }
            if e.shift {
                if d > 0 { to = list[min(ti + 1, list.count - 1)] } else { from = list[max(fi - 1, 0)] }
            } else {
                let n = min(max((d > 0 ? ti : fi) + d, 0), list.count - 1)
                from = list[n]
                to = list[n]
            }
            return true
        case 53:
            guard from != nil else { return false }
            from = nil
            to = nil
            return true
        case 36, 76:
            // With a period picked, open it. Otherwise do what Home says to do next.
            if from == nil, let next = plan?.sittings.first(where: { !$0.done }) { begin(next) } else { go(.all) }
            return true
        default: return false
        }
    }
}

// MARK: self-test

extension Store {
    /// For checking the app without touching the keyboard: PHOTOCLEANER_KEYS="go:videos 124 s124 c wait cmd:a"
    /// plays those keys into the screen in front, one every 0.4 s. Numbers are key codes, `s` adds Shift.
    func playTestKeys() {
        guard let script = ProcessInfo.processInfo.environment["PHOTOCLEANER_KEYS"] else { return }
        Task {
            for step in script.split(separator: " ").map(String.init) {
                try? await Task.sleep(nanoseconds: 400_000_000)
                if step == "wait" { try? await Task.sleep(nanoseconds: 3_000_000_000); continue }
                if step.hasPrefix("go:") {
                    if let s = Screen(rawValue: String(step.dropFirst(3))) { go(s) }
                    try? await Task.sleep(nanoseconds: 800_000_000)
                    continue
                }
                if step == "compress" { reviewCompression(); continue }
                if step == "apply" { applying = true; continue }
                if step == "finish" { finishSitting(); continue }
                if step == "zoom" { zoomIn(); continue }
                if step == "edited" { showEdited(); try? await Task.sleep(nanoseconds: 800_000_000); continue }
                if step == "yes" { answerOverride(include: true); continue }
                if step.hasPrefix("through:") {    // through:2022 picks everything up to the end of that year on the Videos timeline
                    let first = videoPool.filter { ($0.taken_at ?? 0) > 0 }.map { month($0) }.min()
                    pickVideos(from: first, to: String(step.dropFirst(8)) + "-12")
                    continue
                }
                if step == "bulk" { bulkForPeriod(); continue }
                if step == "details" || step == "copydetails" {   // for the item in front: its details window, or its details as text
                    let a = review.map { $0.focused } ?? browser.targets.first
                    if let a { if step == "details" { detailsFor = a } else { copyDetails(a) } }
                    continue
                }
                if step == "onecopy" { keepOneCopy(); try? await Task.sleep(nanoseconds: 800_000_000); continue }
                if step.hasPrefix("recipe:"), let b = bulkAsk, let r = Recipe(rawValue: String(step.dropFirst(7))) { stage(b, r, includeKept: false); continue }
                var flags: NSEvent.ModifierFlags = []
                var body = step
                if body.hasPrefix("cmd:") { flags.insert(.command); body = String(body.dropFirst(4)) }
                if body.count > 1, body.hasPrefix("s"), Int(body.dropFirst()) != nil { flags.insert(.shift); body = String(body.dropFirst()) }
                let code = body.count > 1 ? UInt16(body) ?? 0 : 0
                let chars = body.count > 1 ? "" : body
                if let e = NSEvent.keyEvent(with: .keyDown, location: .zero, modifierFlags: flags, timestamp: 0, windowNumber: 0,
                                            context: nil, characters: chars, charactersIgnoringModifiers: chars, isARepeat: false,
                                            keyCode: code == 0 && chars.isEmpty ? 0 : code == 0 ? 200 : code) {
                    _ = handleKey(e)
                }
            }
        }
    }
}
