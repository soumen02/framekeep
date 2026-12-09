import SwiftUI

// What right-clicking a picture offers besides choosing: copying it, and everything known about it.

extension Asset {
    private static let when: DateFormatter = {
        let f = DateFormatter()
        f.dateStyle = .full
        f.timeStyle = .medium
        return f
    }()

    var kindName: String { kind == "live" ? "Live Photo" : isVideo ? "Video" : "Photo" }

    var codecName: String? {
        switch codec ?? "" {
        case "": nil
        case "hvc1", "hev1", "hevc", "dvh1", "dvhe": "HEVC"
        case "avc1", "h264": "H.264"
        case let c where c.hasPrefix("ap"): "ProRes"
        case let c: c
        }
    }

    /// Everything known about one item, as label and value. With `share`, for text that is about to
    /// leave the app, where it was taken is left out.
    func details(choice: Decision?, share: Bool = false) -> [(String, String)] {
        var rows: [(String, String)] = [("Name", key), ("ID", "#\(id)"), ("Kind", kindName)]
        if let t = tags, !t.isEmpty { rows.append(("Shot as", t.joined(separator: " · "))) }
        if let s = subtypes, !s.isEmpty {
            rows.append(("Marked by the phone as", s.replacingOccurrences(of: "_", with: " ").replacingOccurrences(of: ",", with: ", ")))
        }
        if let t = taken_at, t > 0 { rows.append(("Taken", Self.when.string(from: Date(timeIntervalSince1970: t)))) }
        if let w = width, let h = height, w > 0, h > 0 {
            rows.append(("Frame", "\(w) × \(h)" + (isVideo ? "" : String(format: " · %.1f megapixels", Double(w * h) / 1e6))))
        }
        rows.append(("Size on the phone", sizeText(bytes)))
        if let r = rendered_bytes, r > 0, r < bytes {
            rows.append(("Held twice", "the version you see is \(sizeText(r)), the original behind it \(sizeText(bytes - r))"))
        }
        if isVideo {
            rows.append(("Length", durationText(duration)))
            if let f = fps, f > 0 { rows.append(("Frames a second", f.rounded() == f ? "\(Int(f))" : String(format: "%.2f", f))) }
            if let c = codecName { rows.append(("Format", c)) }
            if let b = bitrate, b > 0 { rows.append(("Data rate", String(format: "%.1f Mbit/s", Double(b) / 1e6))) }
        } else if let s = sharp {
            rows.append(("Sharpness", "\(Int(s))"))
        }
        if let s = source, !s.isEmpty, s != "library" { rows.append(("Came from", s)) }
        if let c = camera, !c.isEmpty { rows.append(("Camera", c)) }
        if edited == 1 {
            rows.append(("Edited", edit_by == "camera" ? "yes, cropped by the camera" : edit_by == "photos" ? "yes, by you in Photos" : "yes"))
        }
        if favorite == 1 { rows.append(("Favourite", "yes")) }
        if let a = albums, !a.isEmpty { rows.append(("In your albums", a.joined(separator: ", "))) }
        if let la = lat, let lo = lon {
            rows.append(("Place", share ? "has a location" : String(format: "%.5f, %.5f", la, lo)))
        }
        if pending { rows.append(("On this Mac", "listed only: not read from the phone yet")) }
        if let n = note { rows.append(("In its group", n)) }
        let chosen: String
        switch choice?.action {
        case "keep": chosen = "keep"
        case "remove": chosen = choice?.source == "preticked" ? "delete (ticked for you: an exact copy)" : "delete"
        case "protect": chosen = "locked: cannot be deleted or compressed"
        case "shrink":
            let k = choice?.preset ?? suggested
            chosen = "compress" + (option(k).map { ": \($0.label), about \(sizeText($0.est_bytes)) after" } ?? "")
        default: chosen = "none yet"
        }
        rows.append(("Your choice", chosen))
        return rows
    }
}

extension Store {
    func copyDetails(_ a: Asset) {
        let text = a.details(choice: decisions[a.id], share: true).map { "\($0.0): \($0.1)" }.joined(separator: "\n")
        NSPasteboard.general.clearContents()
        NSPasteboard.general.setString(text, forType: .string)
        say("Copied the details of \(a.key).")
    }
}

/// The part of every right-click menu that is about the picture itself, not about keeping or deleting it.
struct PictureMenu: View {
    @EnvironmentObject var store: Store
    let asset: Asset

    var body: some View {
        Button(asset.isVideo ? "Copy a still of it" : "Copy picture") { store.copyPictures([asset]) }
        Button("Copy ID  #\(asset.id)") { store.copyID([asset]) }
        Button("Copy details") { store.copyDetails(asset) }
        Button("Show details…") { store.detailsFor = asset }
    }
}

/// Keep, delete or lock one item, where it is not being chosen against the others in a group.
struct ChoiceMenu: View {
    @EnvironmentObject var store: Store
    let asset: Asset

    var body: some View {
        Button("Keep") { store.decide([asset.id], "keep") }
        Button(store.removing(asset.id) ? "Do not delete" : "Delete") { store.toggleRemove(asset.id) }
        Button(store.locked(asset.id) ? "Unlock" : "Lock (cannot be deleted or compressed)") { store.toggleLock([asset.id]) }
    }
}

struct DetailsSheet: View {
    @EnvironmentObject var store: Store
    let asset: Asset

    var body: some View {
        let rows = asset.details(choice: store.decisions[asset.id])
        VStack(alignment: .leading, spacing: 14) {
            HStack(alignment: .top, spacing: 18) {
                RemoteImage(url: asset.view, fill: false)
                    .frame(width: 240, height: 240)
                    .background(Color.black, in: RoundedRectangle(cornerRadius: 8))
                    .clipShape(RoundedRectangle(cornerRadius: 8))
                Grid(alignment: .leadingFirstTextBaseline, horizontalSpacing: 14, verticalSpacing: 6) {
                    ForEach(Array(rows.enumerated()), id: \.offset) { _, row in
                        GridRow {
                            Text(row.0).foregroundStyle(.secondary).gridColumnAlignment(.trailing)
                            Text(row.1).textSelection(.enabled).fixedSize(horizontal: false, vertical: true)
                        }
                    }
                }
                .font(.callout).monospacedDigit()
                .frame(maxWidth: .infinity, alignment: .leading)
            }
            HStack {
                Button(asset.isVideo ? "Copy a Still of It" : "Copy Picture") { store.copyPictures([asset]) }
                Button("Copy Details") { store.copyDetails(asset) }
                Spacer()
                Button("Done") { store.detailsFor = nil }.keyboardShortcut(.defaultAction)
            }
        }
        .padding(20)
        .frame(width: 720)
    }
}
