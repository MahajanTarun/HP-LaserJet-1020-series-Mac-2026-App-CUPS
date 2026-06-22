import SwiftUI

@main
struct HP1020PrinterApp: App {
    @StateObject private var manager = PrinterManager()

    var body: some Scene {
        WindowGroup {
            ContentView()
                .environmentObject(manager)
        }
        .commands {
            CommandGroup(replacing: .newItem) {}
            CommandMenu("Printer") {
                Button("Refresh") {
                    manager.refresh()
                }
                .keyboardShortcut("r", modifiers: [.command])

                Button("Connect / Reconnect HP 1020") {
                    manager.reconnectHP1020()
                }
                .keyboardShortcut("k", modifiers: [.command])
            }
        }
    }
}
