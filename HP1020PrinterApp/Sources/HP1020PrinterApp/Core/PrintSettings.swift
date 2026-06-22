import Foundation

enum PrintOrientation: String, CaseIterable, Identifiable {
    case automatic
    case portrait
    case landscape

    var id: String { rawValue }

    var title: String {
        switch self {
        case .automatic: "Automatic"
        case .portrait: "Portrait"
        case .landscape: "Landscape"
        }
    }

    var lpOption: String? {
        switch self {
        case .automatic: nil
        case .portrait: "orientation-requested=3"
        case .landscape: "orientation-requested=4"
        }
    }
}

struct PrintSettings: Equatable {
    var printerID = managedQueueName
    var copies = 1
    var orientation: PrintOrientation = .automatic
    var pageRange = ""
    var fitToPage = true
    var collate = false
}
