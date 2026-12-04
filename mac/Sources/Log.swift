import Foundation

/// What the app did and what went wrong, written to ~/Library/Logs/PhotoCleaner/app.log on this Mac.
/// The engine writes engine.log beside it. Lines carry screen names, counts and file names, never pictures.
enum Log {
    static let dir = FileManager.default.homeDirectoryForCurrentUser.appendingPathComponent("Library/Logs/PhotoCleaner")
    private static let queue = DispatchQueue(label: "log")
    private static let stamp: DateFormatter = {
        let f = DateFormatter()
        f.dateFormat = "yyyy-MM-dd HH:mm:ss.SSS"
        return f
    }()
    private static let handle: FileHandle? = {
        try? FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
        let file = dir.appendingPathComponent("app.log")
        if let size = (try? FileManager.default.attributesOfItem(atPath: file.path))?[.size] as? Int, size > 4 << 20 {
            let old = dir.appendingPathComponent("app.1.log")
            try? FileManager.default.removeItem(at: old)
            try? FileManager.default.moveItem(at: file, to: old)
        }
        if !FileManager.default.fileExists(atPath: file.path) { FileManager.default.createFile(atPath: file.path, contents: nil) }
        let h = try? FileHandle(forWritingTo: file)
        _ = try? h?.seekToEnd()
        return h
    }()

    static func write(_ area: String, _ what: String, level: String = "INFO") {
        let line = "\(stamp.string(from: Date())) \(level.padding(toLength: 5, withPad: " ", startingAt: 0)) \(area.padding(toLength: 6, withPad: " ", startingAt: 0)) \(what)\n"
        queue.async { try? handle?.write(contentsOf: Data(line.utf8)) }
    }

    static func problem(_ area: String, _ what: String) { write(area, what, level: "ERROR") }

    /// Where the engine's own complaints go when the app starts it.
    static func engineOutput() -> FileHandle {
        try? FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
        let file = dir.appendingPathComponent("engine-stderr.log")
        FileManager.default.createFile(atPath: file.path, contents: nil)
        return (try? FileHandle(forWritingTo: file)) ?? .nullDevice
    }
}
