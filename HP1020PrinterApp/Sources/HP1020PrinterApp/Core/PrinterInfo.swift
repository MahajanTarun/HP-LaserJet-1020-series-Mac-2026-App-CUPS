import Foundation

/// A problem the printer itself reports (paper, jam, toner). Unlike a lost USB
/// connection these are fixed at the printer, never by reinstalling the driver.
enum PrinterAttention: Equatable {
    case outOfPaper
    case waitingForManualFeed
    case paperJam
    case tonerEmpty
    case coverOpen
    case other

    var title: String {
        switch self {
        case .outOfPaper: "Out of paper — load the main tray"
        case .waitingForManualFeed: "Waiting for a sheet in the manual feed slot"
        case .paperJam: "Paper jam — open the printer and remove it"
        case .tonerEmpty: "Toner is empty — replace the cartridge"
        case .coverOpen: "Close the printer cover"
        case .other: "Printer needs attention"
        }
    }

    var guidance: String {
        switch self {
        case .outOfPaper:
            "Add paper to the main input tray. Printing continues by itself — there's no need to repair or reconnect."
        case .waitingForManualFeed:
            "Insert one sheet into the priority (manual) feed slot above the main tray — side to print facing up, top edge first. The printer pulls it in and prints by itself."
        case .paperJam:
            "Switch the printer off, open the toner door, gently pull the stuck paper out, close the door and switch it back on. The job will restart."
        case .tonerEmpty:
            "Replace the toner cartridge, or take it out and shake it gently side to side to get a few more pages."
        case .coverOpen:
            "Make sure the toner door is fully closed. Printing continues automatically."
        case .other:
            "Check the lights on the printer. Switching it off and on again usually clears the error."
        }
    }

    /// With these problems the printer keeps the page in its memory and prints it by
    /// itself as soon as the problem is fixed.
    var holdsPages: Bool {
        switch self {
        case .outOfPaper, .waitingForManualFeed, .paperJam, .coverOpen: true
        case .tonerEmpty, .other: false
        }
    }
}

/// A document macOS has finished sending, but which the printer has not put on paper yet.
///
/// CUPS drops a job as soon as its data is inside the printer. If the HP 1020 is then
/// waiting for paper, the job vanishes from the queue while the page is still pending —
/// and it prints later, when paper arrives or the USB cable is reconnected.
struct HeldDocument: Equatable {
    let title: String
    let printerName: String
    let manualFeed: Bool
    var attention: PrinterAttention
    let since: Date

    var bannerTitle: String {
        switch attention {
        case .waitingForManualFeed: "The printer is waiting for a hand-fed sheet"
        case .outOfPaper: "The printer is out of paper"
        case .paperJam: "Paper jam in the printer"
        case .coverOpen: "The printer cover is open"
        case .tonerEmpty, .other: "The printer needs attention"
        }
    }

    /// Worded for both possibilities: the host cannot see whether the last page came out.
    var guidance: String {
        let fix: String
        switch attention {
        case .waitingForManualFeed:
            fix = "“\(title)” was sent with Manual Feed and is inside the printer. Insert one sheet at a time into the priority slot above the main tray — print side up, top edge first. Each sheet is pulled in and printed by itself."
        case .outOfPaper:
            fix = "If “\(title)” hasn't come out completely, the rest is waiting inside the printer: load paper into the main tray and it finishes by itself."
        case .paperJam:
            fix = "“\(title)” hasn't finished. Open the toner door, pull the stuck sheet out gently and close the door."
        case .coverOpen:
            fix = "“\(title)” is waiting inside the printer. Close the toner door fully and it prints by itself."
        case .tonerEmpty, .other:
            fix = "“\(title)” may not have finished. Check the lights on the printer."
        }
        return fix + " Don't send it again — it would print twice. To discard what the printer is holding, switch the printer off and on; unplugging only the USB cable makes it print from the main tray."
    }
}

struct PrinterInfo: Identifiable, Equatable {
    let id: String
    var name: String
    var displayName: String
    var status: String
    var isEnabled: Bool
    /// The USB device and its driver are reachable.
    var isConnected: Bool
    var isShared: Bool
    var deviceURI: String?
    var isManagedHP1020: Bool
    /// True when no CUPS queue exists yet and the user must run Connect first.
    var needsSetup = false
    var isPrinting = false
    var attention: PrinterAttention?
    /// The USB device is not on the bus at all: switched off or unplugged.
    var isPoweredOff = false

    var isReady: Bool {
        isEnabled && isConnected && attention == nil && !needsSetup
    }
}
