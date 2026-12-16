import SwiftUI

@main
struct HP1020PrinterApp: App {
    @NSApplicationDelegateAdaptor(AppDelegate.self) private var appDelegate
    @StateObject private var manager = PrinterManager()

    var body: some Scene {
        // A single window: opening documents from Finder adds them to this window
        // instead of spawning a new one each time.
        Window("HP1020 Printer", id: "main") {
            ContentView()
                .environmentObject(manager)
                .handlesExternalEvents(preferring: ["*"], allowing: ["*"])
        }
        .defaultSize(width: 1100, height: 760)
        .commands {
            CommandGroup(replacing: .newItem) {
                Button("Add Documents…") {
                    manager.isImporterPresented = true
                }
                .keyboardShortcut("o", modifiers: [.command])
            }
            CommandGroup(replacing: .printItem) {
                Button("Print Documents") {
                    manager.printQueuedFiles()
                }
                .keyboardShortcut("p", modifiers: [.command])
                .disabled(manager.queuedPrintFileURLs.isEmpty || manager.isBusy)
            }
            CommandMenu("Printer") {
                Button("Refresh Status") {
                    manager.refresh()
                }
                .keyboardShortcut("r", modifiers: [.command])

                Button("Check Print Queue") {
                    manager.checkQueueNow()
                }
                .keyboardShortcut("r", modifiers: [.command, .shift])

                Button("Connect / Repair HP LaserJet 1020") {
                    manager.reconnectHP1020()
                }
                .keyboardShortcut("k", modifiers: [.command])
                .disabled(manager.isBusy)
            }
        }
    }
}

final class AppDelegate: NSObject, NSApplicationDelegate {
    func applicationDidFinishLaunching(_ notification: Notification) {
        // Leftovers from the last run. Done here rather than in PrinterManager.init, so
        // creating a manager (as the tests do) never deletes files that are in use.
        DocumentConverter.removeConvertedFiles()
        PrintDocumentBuilder.removeTemporaryFiles()
    }

    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool {
        true
    }

    func applicationWillTerminate(_ notification: Notification) {
        MainActor.assumeIsolated {
            DocumentConverter.removeConvertedFiles()
        }
    }
}
