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

enum PrintPageSelection: String, CaseIterable, Identifiable {
    case all
    case fromTo
    case range

    var id: String { rawValue }
}

enum PrintPreset: String, CaseIterable, Identifiable {
    case defaultSettings
    case draft
    case highQuality
    case custom

    var id: String { rawValue }

    var title: String {
        switch self {
        case .defaultSettings: "Default Settings"
        case .draft: "Draft — Save Toner"
        case .highQuality: "High Quality"
        case .custom: "Custom"
        }
    }
}

enum PrintPaperSize: String, CaseIterable, Identifiable {
    case printerDefault = ""
    case a4 = "A4"
    case letter = "Letter"
    case legal = "Legal"
    case a5 = "A5"
    case b5 = "B5"
    case envelopeDL = "EnvDL"
    case envelope10 = "Env10"

    var id: String { rawValue }

    var title: String {
        switch self {
        case .printerDefault: "Printer Default"
        case .a4: "A4"
        case .letter: "US Letter"
        case .legal: "US Legal"
        case .a5: "A5"
        case .b5: "B5"
        case .envelopeDL: "DL Envelope"
        case .envelope10: "#10 Envelope"
        }
    }
}

enum PrintMediaType: String, CaseIterable, Identifiable {
    case printerDefault = ""
    case plain = "Plain"
    case letterhead = "Letterhead"
    case labels = "Labels"
    case envelope = "Envelope"
    case cardstock = "Cardstock_106_176"
    case transparency = "Transparency"
    case recycled = "Recycled"

    var id: String { rawValue }

    var title: String {
        switch self {
        case .printerDefault: "Printer Default"
        case .plain: "Plain Paper"
        case .letterhead: "Letterhead"
        case .labels: "Labels"
        case .envelope: "Envelope"
        case .cardstock: "Cardstock"
        case .transparency: "Transparency"
        case .recycled: "Recycled"
        }
    }
}

enum PrintResolution: String, CaseIterable, Identifiable {
    case printerDefault = ""
    case dpi600 = "600dpi"
    case dpi1200x600 = "1200x600dpi"
    case dpi1200 = "1200dpi"

    var id: String { rawValue }

    var title: String {
        switch self {
        case .printerDefault: "Printer Default"
        case .dpi600: "600 dpi"
        case .dpi1200x600: "1200 × 600 dpi"
        case .dpi1200: "1200 dpi"
        }
    }
}

enum PrintPaperSource: String, CaseIterable, Identifiable {
    case printerDefault = ""
    case tray = "Tray1"
    case manual = "Manual"

    var id: String { rawValue }

    var title: String {
        switch self {
        case .printerDefault: "Printer Default"
        case .tray: "Main Tray"
        case .manual: "Manual Feed"
        }
    }
}

struct PrintSettings: Equatable {
    var printerID = managedQueueName
    var copies = 1
    var pageSelection: PrintPageSelection = .all
    var firstPage = 1
    var lastPage = 1
    var orientation: PrintOrientation = .automatic
    var pageRange = ""
    var paperSize: PrintPaperSize = .printerDefault
    var fitToPage = true
    var collate = false
    var mediaType: PrintMediaType = .printerDefault
    var resolution: PrintResolution = .printerDefault
    var paperSource: PrintPaperSource = .printerDefault
    var pagesPerSheet = 1
    var tonerSaver = false
    var jamRecovery = false
    var printDensity = 3

    var inferredPreset: PrintPreset {
        if resolution == .dpi600 && tonerSaver && printDensity == 2 {
            return .draft
        }
        if resolution == .dpi1200 && !tonerSaver && printDensity == 4 {
            return .highQuality
        }
        if resolution == .printerDefault && !tonerSaver && !jamRecovery && printDensity == 3 {
            return .defaultSettings
        }
        return .custom
    }

    mutating func apply(_ preset: PrintPreset) {
        switch preset {
        case .defaultSettings:
            resolution = .printerDefault
            tonerSaver = false
            jamRecovery = false
            printDensity = 3
        case .draft:
            resolution = .dpi600
            tonerSaver = true
            printDensity = 2
        case .highQuality:
            resolution = .dpi1200
            tonerSaver = false
            printDensity = 4
        case .custom:
            break
        }
    }
}

func makeLPOptions(for settings: PrintSettings) -> String {
    var options = ["-n", "\(max(settings.copies, 1))"]

    if let orientation = settings.orientation.lpOption {
        options += ["-o", orientation]
    }

    let trimmedPageRange = settings.pageRange.trimmingCharacters(in: .whitespacesAndNewlines)
    if settings.pageSelection == .fromTo {
        let firstPage = max(settings.firstPage, 1)
        let lastPage = max(settings.lastPage, firstPage)
        options += ["-P", "\(firstPage)-\(lastPage)"]
    } else if settings.pageSelection == .range, !trimmedPageRange.isEmpty {
        options += ["-P", CommandRunner.shellQuote(trimmedPageRange)]
    }

    if !settings.paperSize.rawValue.isEmpty {
        options += ["-o", "PageSize=\(settings.paperSize.rawValue)"]
    }

    if settings.fitToPage {
        options += ["-o", "fit-to-page"]
    }

    if settings.collate {
        options += ["-o", "Collate=True"]
    }

    if !settings.mediaType.rawValue.isEmpty {
        options += ["-o", "MediaType=\(settings.mediaType.rawValue)"]
    }

    if !settings.resolution.rawValue.isEmpty {
        options += ["-o", "HPResolution=\(settings.resolution.rawValue)"]
    }

    if !settings.paperSource.rawValue.isEmpty {
        options += ["-o", "InputSlot=\(settings.paperSource.rawValue)"]
    }

    if settings.pagesPerSheet > 1 {
        options += ["-o", "number-up=\(settings.pagesPerSheet)"]
    }

    options += ["-o", "EconoMode=\(settings.tonerSaver ? "True" : "False")"]
    options += ["-o", "JamRecovery=\(settings.jamRecovery ? "True" : "False")"]
    options += ["-o", "PrintDensity=\(min(max(settings.printDensity, 1), 5))"]

    return options.joined(separator: " ")
}
