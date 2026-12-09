import PhotosUI
import SwiftUI
import UserNotifications
import VisionKit

@main
struct CleanerLinkApp: App {
    @StateObject private var agent = Agent()
    @Environment(\.scenePhase) private var phase

    var body: some Scene {
        WindowGroup {
            ContentView().environmentObject(agent)
        }
        .onChange(of: phase) { _, now in
            if now == .active { agent.start() }
            // iOS stops an app shortly after it leaves the screen. Asking for the short grace it allows
            // (about half a minute) lets a quick glance at another app pass without losing the Mac.
            if now == .background { Grace.begin() } else if now == .active { Grace.end() }
        }
    }
}

enum Grace {
    private static var id = UIBackgroundTaskIdentifier.invalid
    static func begin() {
        guard id == .invalid else { return }
        id = UIApplication.shared.beginBackgroundTask(withName: "finish the current step") { end() }
    }
    static func end() {
        guard id != .invalid else { return }
        UIApplication.shared.endBackgroundTask(id)
        id = .invalid
    }
}

struct ContentView: View {
    @EnvironmentObject var agent: Agent
    @Environment(\.scenePhase) private var phase
    @State private var scanning = false
    @State private var code = ""
    @State private var bad = false

    var body: some View {
        NavigationStack {
            List {
                if agent.paired {
                    if let progress = agent.progress {
                        CleanupProgressView(progress: progress)
                    }
                    Section("Mac") {
                        LabeledContent("Status", value: agent.status)
                        if !agent.detail.isEmpty { Text(agent.detail).font(.footnote).foregroundStyle(.secondary) }
                    }
                    StorageNotificationSettings(notifications: agent.storageNotifications)
                    Section("Photos") {
                        LabeledContent("Access", value: agent.access == "full" ? "Whole library" : agent.access == "limited" ? "Selected photos only" : "None")
                        LabeledContent("Items the Mac can see", value: "\(agent.visibleItems)")
                        if agent.access == "limited" {
                            Button("Change selected photos") {
                                guard let scene = UIApplication.shared.connectedScenes.first as? UIWindowScene,
                                      let root = scene.keyWindow?.rootViewController else { return }
                                PHPhotoLibrary.shared().presentLimitedLibraryPicker(from: root)
                            }
                        }
                    }
                    Section {
                        Text("This app reads your library for the Mac. It changes something only when you press Apply on the Mac, and removing items always asks you here first. Shared albums and the Hidden album are never listed or touched. Keep this screen open while the Mac is working.")
                            .font(.footnote).foregroundStyle(.secondary)
                        Button("Forget this Mac", role: .destructive) { agent.forget() }
                    }
                } else {
                    Section("Connect to your Mac") {
                        Text("Open Framekeep on your Mac and scan the code it shows.")
                        if DataScannerViewController.isSupported {
                            Button("Scan the code") { scanning = true }
                        }
                        TextField("Or paste the pairing code", text: $code, axis: .vertical)
                            .textInputAutocapitalization(.never).autocorrectionDisabled()
                        Button("Connect") { bad = !agent.pair(code) }.disabled(code.isEmpty)
                        if bad { Text("That is not a Framekeep pairing code.").foregroundStyle(.red) }
                    }
                }
            }
            .onChange(of: agent.paired && ["full", "limited"].contains(agent.access) && phase == .active,
                      initial: true) { _, ready in
                if ready { Task { await agent.storageNotifications.refreshPermission() } }
            }
            .navigationTitle("Framekeep Link")
            .sheet(isPresented: $scanning) {
                Scanner { found in
                    scanning = false
                    bad = !agent.pair(found)
                }.ignoresSafeArea()
            }
        }
    }
}

struct Scanner: UIViewControllerRepresentable {
    let found: (String) -> Void

    func makeCoordinator() -> Coordinator { Coordinator(found: found) }

    func makeUIViewController(context: Context) -> DataScannerViewController {
        let vc = DataScannerViewController(recognizedDataTypes: [.barcode(symbologies: [.qr])], isHighlightingEnabled: true)
        vc.delegate = context.coordinator
        try? vc.startScanning()
        return vc
    }

    func updateUIViewController(_ vc: DataScannerViewController, context: Context) {}

    final class Coordinator: NSObject, DataScannerViewControllerDelegate {
        let found: (String) -> Void
        var done = false
        init(found: @escaping (String) -> Void) { self.found = found }

        func dataScanner(_ scanner: DataScannerViewController, didAdd added: [RecognizedItem], allItems: [RecognizedItem]) {
            for case let .barcode(b) in added {
                if let s = b.payloadStringValue, s.hasPrefix("photocleaner://"), !done {
                    done = true
                    scanner.stopScanning()
                    found(s)
                }
            }
        }
    }
}

struct StorageAlert: Equatable {
    let id: String
    let device: String
    let message: String

    init?(_ fields: [String: Any]) {
        guard let id = fields["id"] as? String, !id.isEmpty,
              let device = fields["device"] as? String,
              let message = fields["message"] as? String, !message.isEmpty else { return nil }
        self.id = id
        self.device = device
        self.message = message
    }

    var title: String { "\(device) storage is running low" }
    var notificationID: String { "storage.\(id)" }
}

struct CleanupProgress {
    let message: String
    let done: Int
    let total: Int
    let isRun: Bool
    let videoTiming: String?
    let waitingForStorage: Bool
    let storageAlert: StorageAlert?

    init(_ fields: [String: Any]) {
        message = fields["message"] as? String ?? ""
        total = max(0, fields["total"] as? Int ?? 0)
        done = min(total, max(0, fields["done"] as? Int ?? 0))
        isRun = fields["run_id"] as? Int != nil
        waitingForStorage = fields["state"] as? String == "waiting_storage"
        if let v = fields["video_estimate"] as? [String: Any], let clips = v["remaining_clips"] as? Int, clips > 0 {
            let timing = (v["seconds"] as? Int).map {
                let time = Duration.seconds($0).formatted(.units(allowed: [.hours, .minutes], width: .abbreviated))
                return "About \(time) of processing, plus refreshes, pauses and original removal."
            } ?? "Measuring processing time."
            videoTiming = "\(clips) videos at the last batch boundary. " + timing
        } else { videoTiming = nil }
        storageAlert = (fields["storage_alert"] as? [String: Any]).flatMap(StorageAlert.init)
    }
}

private struct CleanupProgressView: View {
    let progress: CleanupProgress

    var body: some View {
        if let alert = progress.storageAlert {
            Section {
                Label(alert.title, systemImage: "externaldrive.badge.exclamationmark")
                    .font(.headline)
                Text(alert.message)
                if alert.device == "iPhone" {
                    Text("To free space manually, open Photos → Recently Deleted and review the items. Permanently deleting them there is irreversible.")
                }
                Text(progress.waitingForStorage
                     ? "Cleanup is paused. Keep Framekeep Link open after freeing space so the Mac can resume automatically."
                     : "Keep Framekeep Link open. If cleanup pauses, it resumes automatically once enough space is available.")
                    .font(.footnote)
            }
        }
        Section(progress.isRun ? "Run progress" : "Cleanup progress") {
            if !progress.message.isEmpty && progress.message != progress.storageAlert?.message {
                Text(progress.message)
            }
            if let timing = progress.videoTiming { Text(timing).font(.caption) }
            if progress.total > 0 {
                ProgressView(value: Double(progress.done), total: Double(progress.total))
                Text("\(progress.done) of \(progress.total)").font(.caption).monospacedDigit()
            }
        }
    }
}

final class StorageNotifications: NSObject, ObservableObject, UNUserNotificationCenterDelegate {
    @Published private(set) var authorization: UNAuthorizationStatus?
    @Published private(set) var deliveryFailed = false
    private let center = UNUserNotificationCenter.current()
    private let historyKey = "deliveredStorageAlerts"
    private var alert: StorageAlert?
    private var sending = Set<String>()
    private var requestingPermission = false

    override init() {
        super.init()
        center.delegate = self
    }

    // iOS normally silences notifications from the app that is on screen.
    func userNotificationCenter(_ center: UNUserNotificationCenter,
                                willPresent notification: UNNotification) async -> UNNotificationPresentationOptions {
        [.banner, .list, .sound]
    }

    @MainActor
    func refreshPermission() async {
        guard !requestingPermission else { return }
        requestingPermission = true
        defer { requestingPermission = false }
        var settings = await center.notificationSettings()
        if settings.authorizationStatus == .notDetermined, UIApplication.shared.applicationState == .active {
            _ = try? await center.requestAuthorization(options: [.alert, .sound])
            settings = await center.notificationSettings()
        }
        authorization = settings.authorizationStatus
        deliverIfAllowed()
    }

    // Called on the main queue for each authenticated progress update, including during
    // the short background execution period. Only a connected, running app can receive it.
    func update(_ next: StorageAlert?) {
        if alert?.id != next?.id {
            if let previous = alert {
                center.removeDeliveredNotifications(withIdentifiers: [previous.notificationID])
            }
            alert = next
            deliveryFailed = false
        }
        deliverIfAllowed()
    }

    private func deliverIfAllowed() {
        guard let alert, let authorization, [.authorized, .provisional, .ephemeral].contains(authorization),
              !(UserDefaults.standard.stringArray(forKey: historyKey) ?? []).contains(alert.id),
              sending.insert(alert.id).inserted else { return }
        let content = UNMutableNotificationContent()
        content.title = alert.title
        content.body = alert.message
        content.sound = .default
        let request = UNNotificationRequest(identifier: alert.notificationID, content: content, trigger: nil)
        center.add(request) { error in
            DispatchQueue.main.async {
                self.sending.remove(alert.id)
                if self.alert?.id == alert.id { self.deliveryFailed = error != nil }
                guard error == nil else { return }
                let defaults = UserDefaults.standard
                var delivered = defaults.stringArray(forKey: self.historyKey) ?? []
                delivered.append(alert.id)
                defaults.set(delivered, forKey: self.historyKey)
                defaults.synchronize()
                if self.alert?.id != alert.id {
                    self.center.removeDeliveredNotifications(withIdentifiers: [alert.notificationID])
                }
            }
        }
    }
}

private struct StorageNotificationSettings: View {
    @ObservedObject var notifications: StorageNotifications
    @Environment(\.openURL) private var openURL

    var body: some View {
        Section("Storage alerts") {
            if notifications.authorization == .denied {
                Text("Notifications are off. Storage warnings appear here while Framekeep Link is open.")
                Button("Open notification settings") {
                    if let url = URL(string: UIApplication.openNotificationSettingsURLString) { openURL(url) }
                }
            } else if notifications.deliveryFailed {
                Text("iOS couldn’t deliver the notification. Check the storage warning above.")
            } else if notifications.authorization == .notDetermined {
                Button("Enable storage notifications") {
                    Task { await notifications.refreshPermission() }
                }
            } else {
                Text("Keep Framekeep Link open to receive updates from the Mac. If iOS suspends the app, it checks for storage warnings when you return.")
                    .font(.footnote).foregroundStyle(.secondary)
            }
        }
    }
}
