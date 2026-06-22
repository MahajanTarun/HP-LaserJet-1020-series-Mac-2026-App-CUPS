import SwiftUI

struct ContentView: View {
    @EnvironmentObject private var manager: PrinterManager
    @Environment(\.scenePhase) private var scenePhase
    @State private var isImporterPresented = false

    var body: some View {
        ZStack {
            NavigationSplitView {
                List(selection: $manager.selectedPrinterID) {
                    Section("Available Printers") {
                        ForEach(manager.printers) { printer in
                            PrinterRow(printer: printer)
                                .tag(printer.id)
                        }
                    }
                }
                .listStyle(.sidebar)
                .navigationTitle("Printers")
                .toolbar {
                    ToolbarItem(placement: .primaryAction) {
                        Button {
                            manager.refresh()
                        } label: {
                            Image(systemName: "arrow.clockwise")
                        }
                        .help("Refresh printers")
                    }
                }
            } detail: {
                ZStack {
                    VisualEffectView(material: .windowBackground, blendingMode: .behindWindow)
                        .ignoresSafeArea()

                    if let printer = manager.selectedPrinter {
                        PrinterDetail(printer: printer, isImporterPresented: $isImporterPresented)
                    } else {
                        EmptyPrinterView()
                    }
                }
            }
            .navigationSplitViewStyle(.balanced)

            if let message = manager.processingOverlayMessage {
                ProcessingOverlay(message: message)
                    .transition(.opacity.combined(with: .scale(scale: 0.98)))
                    .zIndex(10)
            }
        }
        .animation(.easeOut(duration: 0.16), value: manager.processingOverlayMessage)
        .frame(minWidth: 920, minHeight: 620)
        .fileImporter(isPresented: $isImporterPresented, allowedContentTypes: [.item], allowsMultipleSelection: true) { result in
            if case let .success(urls) = result {
                manager.printFiles(urls)
            }
        }
        .sheet(isPresented: $manager.isPrintSettingsPresented) {
            PrintSettingsSheet()
                .environmentObject(manager)
        }
        .task {
            await manager.loadNetworkIdentity()
            await manager.loadPrinters()
            await manager.loadJobs()
            manager.startLiveStatusPolling()
        }
        .onChange(of: scenePhase) { phase in
            if phase == .active {
                manager.startLiveStatusPolling()
            } else {
                manager.stopLiveStatusPolling()
            }
        }
    }
}

struct EmptyPrinterView: View {
    var body: some View {
        VStack(spacing: 10) {
            Image(systemName: "printer")
                .font(.system(size: 52, weight: .regular))
                .symbolRenderingMode(.hierarchical)
                .foregroundStyle(.secondary)
            Text("No Printer Selected")
                .font(.title2.weight(.semibold))
            Text("Select a printer in the sidebar or reconnect the HP LaserJet queue.")
                .foregroundStyle(.secondary)
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity)
    }
}
