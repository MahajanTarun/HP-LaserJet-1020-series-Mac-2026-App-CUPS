import Foundation

enum PrintOrientation: String, CaseIterable, Identifiable, Codable {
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

enum PrintPageSelection: String, CaseIterable, Identifiable, Codable {
    case all
    case fromTo
    case range

    var id: String { rawValue }
}

enum PrintPreset: String, CaseIterable, Identifiable, Codable {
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

enum PrintPaperSize: String, CaseIterable, Identifiable, Codable {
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

    /// The HP 1020 driver defaults to US Letter. Outside the US/Canada that misplaces
    /// output on A4 paper, so start from the paper size people in this region actually load.
    static var localeDefault: PrintPaperSize {
        let region = Locale.current.region?.identifier
        let letterRegions: Set<String> = ["US", "CA", "MX", "PH", "CL", "CO", "VE", "PR"]
        return letterRegions.contains(region ?? "") ? .letter : .a4
    }
}

enum PrintMediaType: String, CaseIterable, Identifiable, Codable {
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

enum PrintResolution: String, CaseIterable, Identifiable, Codable {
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

enum PrintPaperSource: String, CaseIterable, Identifiable, Codable {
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

struct PrintSettings: Equatable, Codable {
    var printerID = managedQueueName
    var copies = 1
    var pageSelection: PrintPageSelection = .all
    var firstPage = 1
    var lastPage = 1
    var orientation: PrintOrientation = .automatic
    var pageRange = ""
    var paperSize: PrintPaperSize = PrintPaperSize.localeDefault
    var fitToPage = true
    var collate = true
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

/// Normalises a user-typed page range ("1 – 3, 5") into the CUPS form ("1-3,5").
/// Returns nil when the text is not a valid list of pages and ascending ranges.
func normalizedPageRange(_ text: String) -> String? {
    let cleaned = text
        .replacingOccurrences(of: "–", with: "-")
        .replacingOccurrences(of: "—", with: "-")
        .replacingOccurrences(of: " ", with: "")
        .trimmingCharacters(in: CharacterSet(charactersIn: ","))
    guard !cleaned.isEmpty else { return nil }

    for part in cleaned.split(separator: ",", omittingEmptySubsequences: false) {
        let bounds = part.split(separator: "-", omittingEmptySubsequences: false)
        guard (1...2).contains(bounds.count) else { return nil }
        let numbers = bounds.compactMap { Int($0) }
        guard numbers.count == bounds.count, numbers.allSatisfy({ $0 >= 1 }) else { return nil }
        if numbers.count == 2, numbers[1] < numbers[0] { return nil }
    }
    return cleaned
}

extension PrintSettings {
    /// A human-readable problem with the current settings, or nil when they can be printed.
    var validationError: String? {
        switch pageSelection {
        case .all:
            return nil
        case .fromTo:
            return lastPage < firstPage ? "The ending page must be on or after the starting page." : nil
        case .range:
            return normalizedPageRange(pageRange) == nil ? "Enter pages like 1-3, 5, 8-10." : nil
        }
    }
}

func makeLPOptions(for settings: PrintSettings, includeHPDriverOptions: Bool = true) -> String {
    var options = ["-n", "\(min(max(settings.copies, 1), 999))"]

    if let orientation = settings.orientation.lpOption {
        options += ["-o", orientation]
    }

    if settings.pageSelection == .fromTo {
        let firstPage = max(settings.firstPage, 1)
        let lastPage = max(settings.lastPage, firstPage)
        options += ["-P", "\(firstPage)-\(lastPage)"]
    } else if settings.pageSelection == .range, let range = normalizedPageRange(settings.pageRange) {
        options += ["-P", CommandRunner.shellQuote(range)]
    }

    if !settings.paperSize.rawValue.isEmpty {
        options += ["-o", "media=\(settings.paperSize.rawValue)"]
    }

    if settings.fitToPage {
        options += ["-o", "fit-to-page"]
    }

    if settings.copies > 1 {
        // `collate` is the documented CUPS option; the HP PPD has no "Collate" keyword.
        options += ["-o", "collate=\(settings.collate ? "true" : "false")"]
    }

    if settings.pagesPerSheet > 1 {
        options += ["-o", "number-up=\(settings.pagesPerSheet)"]
    }

    // These keywords exist only in the HP LaserJet 1020/1022 PPD.
    guard includeHPDriverOptions else {
        return options.joined(separator: " ")
    }

    if !settings.paperSize.rawValue.isEmpty {
        options += ["-o", "PageSize=\(settings.paperSize.rawValue)"]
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

    options += ["-o", "EconoMode=\(settings.tonerSaver ? "True" : "False")"]
    options += ["-o", "JamRecovery=\(settings.jamRecovery ? "True" : "False")"]
    options += ["-o", "PrintDensity=\(min(max(settings.printDensity, 1), 5))"]

    return options.joined(separator: " ")
}
