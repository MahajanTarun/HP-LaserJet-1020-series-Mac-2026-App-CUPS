import SwiftUI

struct ContentView: View {
    @EnvironmentObject private var manager: PrinterManager
    @Environment(\.scenePhase) private var scenePhase

    var body: some View {
        ZStack {
            VisualEffectView(material: .windowBackground, blendingMode: .behindWindow)
                .ignoresSafeArea()

            if let printer = manager.selectedPrinter {
                PrintWorkspace(printer: printer, isImporterPresented: $manager.isImporterPresented)
            } else {
                LoadingPrinterView()
            }

            if let message = manager.processingOverlayMessage {
                ProcessingOverlay(message: message)
                    .transition(.opacity.combined(with: .scale(scale: 0.98)))
                    .zIndex(10)
            }
        }
        .animation(.easeOut(duration: 0.16), value: manager.processingOverlayMessage)
        .frame(minWidth: 1080, minHeight: 640)
        .fileImporter(isPresented: $manager.isImporterPresented, allowedContentTypes: [.item, .folder], allowsMultipleSelection: true) { result in
            switch result {
            case .success(let urls):
                manager.addFilesToQueue(urls)
            case .failure(let error):
                manager.message = error.localizedDescription
            }
        }
        .onOpenURL { url in
            // Files opened with "Open With → HP1020 Printer" or dropped on the Dock icon.
            manager.addFilesToQueue([url])
        }
        .alert(item: $manager.alert) { alert in
            Alert(title: Text(alert.title), message: Text(alert.message), dismissButton: .default(Text("OK")))
        }
        .task {
            await manager.loadNetworkIdentity()
            await manager.loadPrinters()
            await manager.loadJobs()
            manager.startLiveStatusPolling()
        }
        .onChange(of: scenePhase) { phase in
            // Keep polling while the app is merely in the background so finished jobs
            // and printer errors are picked up; only stop when the window goes away.
            if phase == .active {
                manager.startLiveStatusPolling()
            }
        }
        .onDisappear {
            manager.stopLiveStatusPolling()
        }
    }
}

private struct LoadingPrinterView: View {
    var body: some View {
        VStack(spacing: 12) {
            ProgressView()
            Text("Checking for printers…")
                .foregroundStyle(.secondary)
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity)
    }
}
