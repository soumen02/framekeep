import Foundation

// What the engine reports. Every field it may leave out is optional.

struct VideoOption: Codable, Identifiable, Hashable {
    var key: String
    var label: String
    var detail: String
    var est_bytes: Int64
    var saving: Double
    var worth: Bool
    var id: String { key }
}

struct Job: Codable, Identifiable, Hashable {
    var id: Int
    var preset: String
    var status: String
    var out_bytes: Int64?
    var seconds: Double?
    var detail: String?
}

struct Decision: Codable, Equatable {
    var action: String
    var source: String?
    var preset: String?
}

struct Asset: Codable, Identifiable, Hashable {
    var id: Int
    var key: String
    var kind: String
    var bytes: Int64
    var taken_at: Double?
    var width: Int?
    var height: Int?
    var duration: Double?
    var codec: String?
    var fps: Double?
    var video_class: String?
    var sharp: Double?
    var edited: Int?
    var favorite: Int?
    var albums: [String]?
    var source: String?
    var keeper: Int?
    var note: String?
    var options: [VideoOption]?
    var why_not: String?
    var suggested: String?
    var jobs: [Job]?
    var strip: Bool?
    var frames: String?     // larger frames from along a clip, held on this Mac: "count:across"
    var flag: String?       // "edited": can be compressed, but only when you say so
    var rendered_bytes: Int64?   // an edited clip's edited version; the rest of its size is the unedited original
    var origin: String?
    var analysed: Int?
    /// Listed by the phone, but its picture has not been brought to the Mac yet.
    var pending: Bool { origin == "phone" && analysed == 0 }

    static func == (a: Asset, b: Asset) -> Bool { a.id == b.id && a.jobs == b.jobs && a.analysed == b.analysed && a.frames == b.frames }
    func hash(into h: inout Hasher) { h.combine(id) }
    var thumb: URL { Store.base.appendingPathComponent("thumb/\(id)") }
    var view: URL { Store.base.appendingPathComponent("view/\(id)") }
    var stripURL: URL { Store.base.appendingPathComponent("strip/\(id)") }
    /// The frames to look through this clip with, without the clip: the larger ones once the phone
    /// has made them, otherwise the eight small ones that came with the preview.
    var sheet: (url: URL, count: Int, across: Int)? {
        guard isVideo else { return nil }
        let p = (frames ?? "").split(separator: ":").compactMap { Int($0) }
        if p.count == 2, p[0] > 0, p[1] > 0 { return (Store.base.appendingPathComponent("skim/\(id)"), p[0], p[1]) }
        return strip == true ? (stripURL, 8, 8) : nil
    }
    var isVideo: Bool { kind == "video" }
    func option(_ key: String?) -> VideoOption? { options?.first { $0.key == key } }
    /// What the suggested option would give back. An estimate until the clip is encoded.
    var potentialSaving: Int64 { option(suggested).map { max(0, bytes - $0.est_bytes) } ?? 0 }
    var facts: String {
        var parts = ["\(width ?? 0)×\(height ?? 0)", sizeText(bytes)]
        if isVideo {
            parts.append(durationText(duration))
            if let f = fps { parts.append("\(Int(f.rounded())) fps") }
        }
        return parts.joined(separator: " · ")
    }
}

struct MediaGroup: Codable, Identifiable {
    var id: Int
    var lens: String
    var title: String?
    var reason: String?
    var members: [Asset]
    var bytes: Int64
}

struct CountRow: Codable, Identifiable {
    var kind: String?
    var video_class: String?
    var items: Int
    var bytes: Int64?
    var id: String { kind ?? video_class ?? "" }
}

/// Where the space is and how far you have got. See plan.py.
struct Plan: Codable {
    var items: Int
    var bytes: Int64
    var phone_free: Int64?
    var phone_capacity: Int64?
    var freed_bytes: Int64
    var freed_items: Int
    var staged_bytes: Int64
    var kept_bytes: Int64
    var settled_items: Int
    var settled_bytes: Int64
    var could_bytes: Int64
    var videos_read: Int?
    var standard_share: Double?
    var hdr_locked_bytes: Int64?
    var edited_items: Int?
    var edited_bytes: Int64?
    var edited_spare: Int64?
    var sittings: [Sitting]
    var years: [YearRow]
}

/// One sitting: a slice of the library worth going through in one go.
struct Sitting: Codable, Identifiable, Equatable {
    var key: String
    var title: String
    var line: String
    var screen: String
    var saving: Int64?
    var saving_note: String?
    var items: Int
    var bytes: Int64
    var unread: Int
    var reading: Int
    var settled: Int
    var settled_bytes: Int64
    var id: String { key }
    var done: Bool { items > 0 && settled >= items }
}

struct YearRow: Codable, Identifiable {
    var year: String
    var items: Int
    var bytes: Int64
    var unread: Int
    var reading: Int
    var settled: Int
    var settled_bytes: Int64
    var id: String { year }
    var sitting: Sitting {
        Sitting(key: "year:\(year)", title: year, line: "", screen: "all", saving: nil, saving_note: nil,
                items: items, bytes: bytes, unread: unread, reading: reading, settled: settled, settled_bytes: settled_bytes)
    }
}

struct Summary: Codable {
    var root: String?
    var phone: Bool
    var screenshots: Int
    var kinds: [CountRow]
    var video_classes: [CountRow]
    var total_items: Int
    var processed: Int?
    var total_bytes: Int64
    var unreadable: Int
    var exact_copy_bytes: Int64
    var shrink_estimate_bytes: Int64
    var groups: [String: Int]
}

struct MonthRow: Codable, Identifiable {
    var month: String
    var kind: String
    var items: Int
    var bytes: Int64
    var processed: Int?
    var day: String?          // set when the rows are weeks: the Monday the week starts on
    var id: String { (day ?? month) + kind }
    var date: Date { day.flatMap { dayFormat.date(from: $0) } ?? monthFormat.date(from: month) ?? .distantPast }
}

let dayFormat: DateFormatter = {
    let f = DateFormatter()
    f.dateFormat = "yyyy-MM-dd"
    return f
}()

struct Device: Codable {
    var name: String?
    var os: String?
    var access: String?
    var free: Int64?
    var capacity: Int64?
}

struct LinkStatus: Codable {
    var enabled: Bool
    var connected: Bool?
    var device: Device?
    var stage: String?
    var items: Int?
    var analysed: Int?
    var queued: Int?
    var held: Int?
    var frames_left: Int?
    var policy: String?
    var pairing: String?
    var scratch_bytes: Int64?
    var scratch_budget: Int64?
}

struct TrayItem: Codable, Identifiable {
    var id: Int
    var key: String
    var kind: String
    var bytes: Int64
    var action: String
    var source: String
    var preset: String?
}

struct NamedRow: Codable, Identifiable {
    var id: Int
    var title: String?
    var name: String?
    var items: Int?
}

struct Tray: Codable {
    var items: [TrayItem]
    var remove_count: Int
    var remove_bytes: Int64
    var preticked_count: Int
    var shrink_count: Int
    var shrink_bytes_measured: Int64
    var protected_count: Int
    var blocked_groups: [NamedRow]
    var albums: [NamedRow]
    var can_undo: Bool
}

struct OriginalState: Codable {
    var state: String
    var received: Int64?
    var total: Int64?
    var error: String?
    var files: [String: String]?
}

struct VideoPair: Identifiable {
    var asset: Asset
    var job: Job
    var id: Int { job.id }
}

// One thing to decide in review: a group of look-alikes, or a run of single items.
struct ReviewUnit: Identifiable {
    var id: Int
    var title: String
    var reason: String
    var members: [Asset]
    var keeper: Int?
}

struct ReviewSession: Identifiable {
    let id = UUID()
    var key: String          // remembers where you stopped
    var title: String
    var units: [ReviewUnit]
    var index = 0
    var focus = 0
    var videoMode = false
    var grouped = false      // look-alike groups, as opposed to one run of single items
    var touched = false      // a choice was made in this group since it came on screen
    var current: ReviewUnit { units[index] }
    var focused: Asset { current.members[min(focus, current.members.count - 1)] }
}

enum Screen: String, CaseIterable, Identifiable {
    case overview, exact, similar, shots, videos, event, all, tray, phone
    var id: String { rawValue }
    var title: String {
        switch self {
        case .overview: "Home"
        case .exact: "Exact Copies"
        case .similar: "Similar Shots"
        case .shots: "Screenshots"
        case .videos: "Videos"
        case .event: "Events"
        case .all: "All Items"
        case .tray: "Tray"
        case .phone: "iPhone"
        }
    }
    var icon: String {
        switch self {
        case .overview: "house"
        case .exact: "doc.on.doc"
        case .similar: "square.stack.3d.up"
        case .shots: "camera.viewfinder"
        case .videos: "film"
        case .event: "calendar"
        case .all: "square.grid.3x3"
        case .tray: "tray.full"
        case .phone: "iphone"
        }
    }
}

let monthFormat: DateFormatter = {
    let f = DateFormatter()
    f.dateFormat = "yyyy-MM"
    return f
}()

func sizeText(_ n: Int64?) -> String {
    guard let n else { return "unknown" }
    if n >= 1_000_000_000 { return String(format: "%.2f GB", Double(n) / 1e9) }
    if n >= 1_000_000 { return String(format: "%.1f MB", Double(n) / 1e6) }
    return n == 0 ? "0 MB" : "\(max(1, n / 1000)) KB"
}

func dateText(_ t: Double?) -> String {
    guard let t, t > 0 else { return "" }
    let f = DateFormatter()
    f.dateFormat = "d MMM yyyy, HH:mm"
    return f.string(from: Date(timeIntervalSince1970: t))
}

func durationText(_ d: Double?) -> String {
    let s = Int((d ?? 0).rounded())
    return s >= 3600 ? String(format: "%d:%02d:%02d", s / 3600, s / 60 % 60, s % 60) : String(format: "%d:%02d", s / 60, s % 60)
}

func monthLabel(_ m: String) -> String {
    guard let d = monthFormat.date(from: m) else { return m }
    let f = DateFormatter()
    f.dateFormat = "MMM yyyy"
    return f.string(from: d)
}

struct ApplyPlan: Codable {
    struct Removal: Codable, Identifiable {
        var id: Int
        var key: String
        var kind: String?
        var bytes: Int64
        var reason: String?
        var blocked: Bool?
    }
    struct Album: Codable, Identifiable {
        var name: String
        var count: Int
        var same_title_exists: Bool?
        var id: String { name }
    }
    struct Shrink: Codable, Identifiable {
        var id: Int
        var key: String
        var preset: String?
        var src_bytes: Int64?
        var out_bytes: Int64?
        var ready: Bool
    }
    struct Replaced: Codable, Identifiable {
        var id: Int
        var key: String
        var bytes: Int64
        var out_bytes: Int64?
    }
    struct Blocked: Codable {
        var reason: String?
        var group: String?
    }
    struct Archive: Codable {
        var default_on: Bool?
        var path: String?
        var bytes_needed: Int64?
    }
    var connected: Bool
    var needs_phone_update: Bool?
    var removals: [Removal]
    var remove_bytes: Int64
    var albums: [Album]
    var shrinks: [Shrink]
    var replaced: [Replaced]
    var blocked: [Blocked]
    var archive: Archive
    var phone_free: Int64?
}

struct ApplyStatus: Codable {
    struct Progress: Codable {
        var done: Int
        var total: Int
    }
    struct Failure: Codable, Hashable {
        var key: String?
        var why: String?
    }
    struct Results: Codable {
        var removed: Int?
        var albums: Int?
        var imported: Int?
        var archived: Int?
        var merged: Int?
        var failed: [Failure]?
    }
    struct Started: Codable {
        var batch: Int?
        var error: String?
    }
    var batch: Int?
    var state: String
    var message: String?
    var progress: Progress?
    var results: Results?
}

func classLabel(_ c: String?) -> String {
    ["sdr": "Standard range", "hdr": "HDR / Dolby Vision", "prores": "ProRes", "slomo": "Slow motion",
     "cinematic": "Cinematic", "spatial": "Spatial", "edited": "Edited in Photos", "multitrack": "Multi-track",
     "unknown": "Not recognised", "unread": "Not read from the phone yet"][c ?? ""] ?? "Unreadable"
}
