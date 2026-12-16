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

/// All pages, or only the odd / even ones (CUPS `page-set`).
enum PrintPageSet: String, CaseIterable, Identifiable, Codable {
    case all
    case odd
    case even

    var id: String { rawValue }

    var title: String {
        switch self {
        case .all: "All Pages"
        case .odd: "Odd Only"
        case .even: "Even Only"
        }
    }
}

/// How each page is fitted onto the paper, like the macOS print dialog's Scale options.
enum PrintScaling: String, CaseIterable, Identifiable, Codable {
    /// Shrink or grow the whole page to fit inside the paper ("Print Entire Image").
    case fit
    /// Cover the whole paper, cropping what doesn't fit ("Fill Entire Paper").
    case fill
    /// 100%: print at the document's own size.
    case actualSize

    var id: String { rawValue }

    var title: String {
        switch self {
        case .fit: "Fit to Paper"
        case .fill: "Fill Paper"
        case .actualSize: "Actual Size"
        }
    }

    var help: String {
        switch self {
        case .fit: "Shows the entire page, scaled to fit the paper."
        case .fill: "Covers the whole paper; edges that don't fit are cut off."
        case .actualSize: "Prints at 100%. Large pages may be cut off."
        }
    }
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
    /// Paper size in PostScript points, portrait.
    var pointSize: CGSize {
        switch self {
        case .letter: CGSize(width: 612, height: 792)
        case .legal: CGSize(width: 612, height: 1008)
        case .a5: CGSize(width: 420, height: 595)
        case .b5: CGSize(width: 499, height: 709)
        case .envelopeDL: CGSize(width: 312, height: 624)
        case .envelope10: CGSize(width: 297, height: 684)
        case .a4: CGSize(width: 595, height: 842)
        case .printerDefault: Self.localeDefault == .letter ? Self.letter.pointSize : Self.a4.pointSize
        }
    }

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
    /// Main input tray (driver InputSlot=Tray1, ZJS media source 1).
    case tray = "Tray1"
    /// Priority / manual feed slot (driver InputSlot=Manual, ZJS media source 4):
    /// the printer pauses before each page until a sheet is inserted.
    case manual = "Manual"

    var id: String { rawValue }

    var title: String {
        switch self {
        case .tray: "Main Tray"
        case .manual: "Manual Feed"
        }
    }

    init(from decoder: Decoder) throws {
        // Earlier versions also stored "" (Printer Default), which was the main tray.
        let raw = try decoder.singleValueContainer().decode(String.self)
        self = PrintPaperSource(rawValue: raw) ?? .tray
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
    var scaling: PrintScaling = .fit
    var collate = true
    var pageSet: PrintPageSet = .all
    var reverseOrder = false
    var pageBorder = false
    /// Print the fronts, then ask the user to put the stack back for the backs.
    var twoSidedManual = false
    var mediaType: PrintMediaType = .printerDefault
    var resolution: PrintResolution = .printerDefault
    var paperSource: PrintPaperSource = .tray
    var pagesPerSheet = 1
    var tonerSaver = false
    var jamRecovery = false
    var printDensity = 3

    init() {}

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

extension PrintSettings {
    private enum CodingKeys: String, CodingKey {
        case printerID, copies, pageSelection, firstPage, lastPage, orientation, pageRange
        case paperSize, scaling, collate, pageSet, reverseOrder, pageBorder, twoSidedManual
        case mediaType, resolution, paperSource, pagesPerSheet, tonerSaver, jamRecovery, printDensity
        /// Before 1.4 scaling was a single on/off switch.
        case fitToPage
    }

    /// Reads settings saved by any earlier version: a missing or unknown value falls back
    /// to its default instead of discarding every saved setting.
    init(from decoder: Decoder) throws {
        let container = try decoder.container(keyedBy: CodingKeys.self)
        func value<T: Decodable>(_ key: CodingKeys, _ fallback: T) -> T {
            (try? container.decodeIfPresent(T.self, forKey: key)) ?? fallback
        }
        let defaults = PrintSettings()
        printerID = value(.printerID, defaults.printerID)
        copies = value(.copies, defaults.copies)
        pageSelection = value(.pageSelection, defaults.pageSelection)
        firstPage = value(.firstPage, defaults.firstPage)
        lastPage = value(.lastPage, defaults.lastPage)
        orientation = value(.orientation, defaults.orientation)
        pageRange = value(.pageRange, defaults.pageRange)
        paperSize = value(.paperSize, defaults.paperSize)
        if let scaling = try? container.decodeIfPresent(PrintScaling.self, forKey: .scaling) {
            self.scaling = scaling
        } else if let fit = try? container.decodeIfPresent(Bool.self, forKey: .fitToPage) {
            scaling = fit ? .fit : .actualSize
        }
        collate = value(.collate, defaults.collate)
        pageSet = value(.pageSet, defaults.pageSet)
        reverseOrder = value(.reverseOrder, defaults.reverseOrder)
        pageBorder = value(.pageBorder, defaults.pageBorder)
        twoSidedManual = value(.twoSidedManual, defaults.twoSidedManual)
        mediaType = value(.mediaType, defaults.mediaType)
        resolution = value(.resolution, defaults.resolution)
        paperSource = value(.paperSource, defaults.paperSource)
        pagesPerSheet = value(.pagesPerSheet, defaults.pagesPerSheet)
        tonerSaver = value(.tonerSaver, defaults.tonerSaver)
        jamRecovery = value(.jamRecovery, defaults.jamRecovery)
        printDensity = value(.printDensity, defaults.printDensity)
    }

    func encode(to encoder: Encoder) throws {
        var container = encoder.container(keyedBy: CodingKeys.self)
        try container.encode(printerID, forKey: .printerID)
        try container.encode(copies, forKey: .copies)
        try container.encode(pageSelection, forKey: .pageSelection)
        try container.encode(firstPage, forKey: .firstPage)
        try container.encode(lastPage, forKey: .lastPage)
        try container.encode(orientation, forKey: .orientation)
        try container.encode(pageRange, forKey: .pageRange)
        try container.encode(paperSize, forKey: .paperSize)
        try container.encode(scaling, forKey: .scaling)
        try container.encode(collate, forKey: .collate)
        try container.encode(pageSet, forKey: .pageSet)
        try container.encode(reverseOrder, forKey: .reverseOrder)
        try container.encode(pageBorder, forKey: .pageBorder)
        try container.encode(twoSidedManual, forKey: .twoSidedManual)
        try container.encode(mediaType, forKey: .mediaType)
        try container.encode(resolution, forKey: .resolution)
        try container.encode(paperSource, forKey: .paperSource)
        try container.encode(pagesPerSheet, forKey: .pagesPerSheet)
        try container.encode(tonerSaver, forKey: .tonerSaver)
        try container.encode(jamRecovery, forKey: .jamRecovery)
        try container.encode(printDensity, forKey: .printDensity)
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
            break
        case .fromTo:
            if lastPage < firstPage { return "The ending page must be on or after the starting page." }
        case .range:
            if normalizedPageRange(pageRange) == nil { return "Enter pages like 1-3, 5, 8-10." }
        }
        if twoSidedManual && pageSet != .all {
            return "Two-sided printing already prints the odd and even pages — set Print to All Pages."
        }
        return nil
    }
}

/// `lp` options for the settings.
///
/// - Parameter includePageSelection: false when the documents were already cut down to the
///   chosen pages (see `PrintDocumentBuilder`), so CUPS must print every page it gets.
func makeLPOptions(for settings: PrintSettings, includeHPDriverOptions: Bool = true, includePageSelection: Bool = true) -> String {
    var options = ["-n", "\(min(max(settings.copies, 1), 999))"]

    if let orientation = settings.orientation.lpOption {
        options += ["-o", orientation]
    }

    if !includePageSelection {
        // Pages were chosen when the print-ready PDF was made.
    } else if settings.pageSelection == .fromTo {
        let firstPage = max(settings.firstPage, 1)
        let lastPage = max(settings.lastPage, firstPage)
        options += ["-P", "\(firstPage)-\(lastPage)"]
    } else if settings.pageSelection == .range, let range = normalizedPageRange(settings.pageRange) {
        options += ["-P", CommandRunner.shellQuote(range)]
    }

    if !settings.paperSize.rawValue.isEmpty {
        options += ["-o", "media=\(settings.paperSize.rawValue)"]
    }

    if includePageSelection, settings.pageSet != .all {
        options += ["-o", "page-set=\(settings.pageSet.rawValue)"]
    }

    switch settings.scaling {
    case .fit:
        options += ["-o", "fit-to-page", "-o", "print-scaling=fit"]
    case .fill:
        // PDFs arrive already drawn at the paper size (see PrintDocumentBuilder.fillPaper);
        // the option is for CUPS filters that understand it.
        options += ["-o", "print-scaling=fill"]
    case .actualSize:
        // macOS's filter passes pages through at their own size when not asked to fit.
        options += ["-o", "print-scaling=none"]
    }

    if settings.reverseOrder {
        options += ["-o", "outputorder=reverse"]
    }

    if settings.pageBorder {
        options += ["-o", "page-border=single"]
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

    // Always state the input explicitly so a queue default can never pick the other one.
    options += ["-o", "InputSlot=\(settings.paperSource.rawValue)"]

    options += ["-o", "EconoMode=\(settings.tonerSaver ? "True" : "False")"]
    options += ["-o", "JamRecovery=\(settings.jamRecovery ? "True" : "False")"]
    options += ["-o", "PrintDensity=\(min(max(settings.printDensity, 1), 5))"]

    return options.joined(separator: " ")
}
