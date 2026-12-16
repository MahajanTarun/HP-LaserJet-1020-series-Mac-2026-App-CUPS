import Foundation
import Testing
@testable import HP1020PrinterApp

@Suite struct PrintSettingsCodingTests {
    @Test func roundTrip() throws {
        var settings = PrintSettings()
        settings.copies = 3
        settings.scaling = .fill
        settings.pageSet = .even
        settings.reverseOrder = true
        settings.pageBorder = true
        settings.twoSidedManual = true
        settings.pageRange = "1-2"
        let data = try JSONEncoder().encode(settings)
        #expect(try JSONDecoder().decode(PrintSettings.self, from: data) == settings)
    }

    @Test func settingsFromVersion1_3StillLoad() throws {
        // Saved by 1.3: no scaling/pageSet/… keys, scaling stored as fitToPage.
        let json = #"{"printerID":"HP_LaserJet_1020","copies":2,"pageSelection":"all","firstPage":1,"lastPage":1,"orientation":"landscape","pageRange":"","paperSize":"A4","fitToPage":false,"collate":true,"mediaType":"","resolution":"","paperSource":"Tray1","pagesPerSheet":2,"tonerSaver":true,"jamRecovery":false,"printDensity":3}"#
        let settings = try JSONDecoder().decode(PrintSettings.self, from: Data(json.utf8))
        #expect(settings.copies == 2)
        #expect(settings.orientation == .landscape)
        #expect(settings.pagesPerSheet == 2)
        #expect(settings.tonerSaver)
        #expect(settings.scaling == .actualSize)
        #expect(settings.pageSet == .all)
        #expect(!settings.twoSidedManual)
    }

    @Test func damagedValuesFallBackToDefaults() throws {
        let json = #"{"copies":"many","orientation":"diagonal","paperSize":"A0","paperSource":"","scaling":"zoom"}"#
        let settings = try JSONDecoder().decode(PrintSettings.self, from: Data(json.utf8))
        let defaults = PrintSettings()
        #expect(settings.copies == defaults.copies)
        #expect(settings.orientation == defaults.orientation)
        #expect(settings.paperSize == defaults.paperSize)
        #expect(settings.paperSource == .tray)
        #expect(settings.scaling == .fit)
    }

    @Test func emptyObjectGivesDefaults() throws {
        #expect(try JSONDecoder().decode(PrintSettings.self, from: Data("{}".utf8)) == PrintSettings())
    }
}

@Suite struct PrintSettingsValidationTests {
    @Test func validation() {
        var settings = PrintSettings()
        #expect(settings.validationError == nil)

        settings.pageSelection = .fromTo
        settings.firstPage = 5
        settings.lastPage = 2
        #expect(settings.validationError != nil)
        settings.lastPage = 5
        #expect(settings.validationError == nil)

        settings.pageSelection = .range
        settings.pageRange = "x"
        #expect(settings.validationError != nil)
        settings.pageRange = "1-2"
        #expect(settings.validationError == nil)

        settings.twoSidedManual = true
        settings.pageSet = .odd
        #expect(settings.validationError?.contains("Two-sided") == true)
        settings.pageSet = .all
        #expect(settings.validationError == nil)
    }
}

@Suite struct LPOptionTests {
    private func options(_ settings: PrintSettings, hp: Bool = true, pages: Bool = true) -> [String] {
        makeLPOptions(for: settings, includeHPDriverOptions: hp, includePageSelection: pages)
            .split(separator: " ").map(String.init)
    }

    @Test func defaults() {
        let opts = options(PrintSettings())
        #expect(opts.starts(with: ["-n", "1"]))
        #expect(opts.contains("fit-to-page"))
        #expect(opts.contains("print-scaling=fit"))
        #expect(!opts.contains("-P"))
        #expect(!opts.contains { $0.hasPrefix("page-set") })
        #expect(!opts.contains("outputorder=reverse"))
        #expect(opts.contains("InputSlot=Tray1"))
    }

    @Test func copiesAreClamped() {
        var settings = PrintSettings()
        settings.copies = 5000
        #expect(options(settings).starts(with: ["-n", "999"]))
        settings.copies = -3
        #expect(options(settings).starts(with: ["-n", "1"]))
    }

    @Test func scaling() {
        var settings = PrintSettings()
        settings.scaling = .fill
        #expect(options(settings).contains("print-scaling=fill"))
        #expect(!options(settings).contains("fit-to-page"))
        settings.scaling = .actualSize
        #expect(options(settings).contains("print-scaling=none"))
    }

    @Test func pageSelectionOnlyWhenCUPSPicksPages() {
        var settings = PrintSettings()
        settings.pageSelection = .range
        settings.pageRange = "1 - 3, 5"
        settings.pageSet = .odd
        let withPages = options(settings)
        #expect(withPages.contains("-P"))
        #expect(withPages.contains("'1-3,5'"))
        #expect(withPages.contains("page-set=odd"))

        // The app already cut the PDF down; CUPS must not pick pages a second time.
        let withoutPages = options(settings, pages: false)
        #expect(!withoutPages.contains("-P"))
        #expect(!withoutPages.contains { $0.hasPrefix("page-set") })
    }

    @Test func layoutOptions() {
        var settings = PrintSettings()
        settings.reverseOrder = true
        settings.pageBorder = true
        settings.pagesPerSheet = 4
        settings.copies = 2
        settings.collate = false
        let opts = options(settings)
        #expect(opts.contains("outputorder=reverse"))
        #expect(opts.contains("page-border=single"))
        #expect(opts.contains("number-up=4"))
        #expect(opts.contains("collate=false"))
    }

    @Test func hpOptionsOnlyForTheHPDriver() {
        let opts = options(PrintSettings(), hp: false)
        #expect(!opts.contains { $0.hasPrefix("InputSlot") || $0.hasPrefix("EconoMode") || $0.hasPrefix("PageSize") })
    }
}
