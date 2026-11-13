import Foundation

struct PrinterInfo: Identifiable, Equatable {
    let id: String
    var name: String
    var displayName: String
    var status: String
    var isEnabled: Bool
    var isConnected: Bool
    var isShared: Bool
    var deviceURI: String?
    var isManagedHP1020: Bool
    /// True when no CUPS queue exists yet and the user must run Connect first.
    var needsSetup = false
    var isPrinting = false

    var isReady: Bool {
        isEnabled && isConnected && !needsSetup
    }
}
