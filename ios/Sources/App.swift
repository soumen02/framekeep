import PhotosUI
import SwiftUI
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
    @State private var scanning = false
    @State private var code = ""
    @State private var bad = false

    var body: some View {
        NavigationStack {
            List {
                if agent.paired {
                    Section("Mac") {
                        LabeledContent("Status", value: agent.status)
                        if !agent.detail.isEmpty { Text(agent.detail).font(.footnote).foregroundStyle(.secondary) }
                    }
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
                        Text("Open Photo Cleaner on your Mac and scan the code it shows.")
                        if DataScannerViewController.isSupported {
                            Button("Scan the code") { scanning = true }
                        }
                        TextField("Or paste the pairing code", text: $code, axis: .vertical)
                            .textInputAutocapitalization(.never).autocorrectionDisabled()
                        Button("Connect") { bad = !agent.pair(code) }.disabled(code.isEmpty)
                        if bad { Text("That is not a Photo Cleaner pairing code.").foregroundStyle(.red) }
                    }
                }
            }
            .navigationTitle("Cleaner Link")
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
