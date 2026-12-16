import Foundation
import Testing
@testable import HP1020PrinterApp

@MainActor
@Suite struct PrintPlanTests {
    let manager = PrinterManager()

    private func file(_ url: URL, selected: Set<Int>? = nil) -> QueuedPrintFile {
        var file = QueuedPrintFile(url: url)
        file.selectedPages = selected
        return file
    }

    @Test func wholeDocumentIsSentAsItIs() throws {
        let plan = try manager.makePrintPlan([file(Fixtures.pdf(pages: 3))], settings: PrintSettings(), isHP1020: true)
        #expect(plan.pickedPages.count == 1)
        #expect(plan.pickedPages[0].pages == [1, 2, 3])
        #expect(plan.pickedPages[0].isWholeDocument)
        #expect(plan.passThrough.isEmpty)
    }

    @Test func customSelection() throws {
        let plan = try manager.makePrintPlan([file(Fixtures.pdf(pages: 4), selected: [2, 4])], settings: PrintSettings(), isHP1020: true)
        #expect(plan.pickedPages[0].pages == [2, 4])
        #expect(!plan.pickedPages[0].isWholeDocument)
    }

    @Test func globalRangePerDocument() throws {
        var settings = PrintSettings()
        settings.pageSelection = .range
        settings.pageRange = "2-3"
        let plan = try manager.makePrintPlan([file(Fixtures.pdf(pages: 5)), file(Fixtures.pdf(pages: 2))], settings: settings, isHP1020: true)
        #expect(plan.pickedPages.map(\.pages) == [[2, 3], [2]])
    }

    @Test func otherFormatsLetCUPSPickPages() throws {
        let plan = try manager.makePrintPlan([file(Fixtures.text())], settings: PrintSettings(), isHP1020: true)
        #expect(plan.pickedPages.isEmpty)
        #expect(plan.passThrough.count == 1)
    }

    @Test func passwordProtectedPDFGoesToCUPSUnchanged() throws {
        let plan = try manager.makePrintPlan([file(Fixtures.lockedPDF())], settings: PrintSettings(), isHP1020: true)
        #expect(plan.passThrough.count == 1)
    }

    // MARK: Failures

    @Test func nothingTicked() {
        let pdf = Fixtures.pdf(pages: 3)
        #expect(throws: PrinterManager.PrintPlanError.nothingSelected(pdf.lastPathComponent)) {
            _ = try manager.makePrintPlan([file(pdf, selected: [])], settings: PrintSettings(), isHP1020: true)
        }
    }

    @Test func rangeBeyondTheDocument() throws {
        var settings = PrintSettings()
        settings.pageSelection = .fromTo
        settings.firstPage = 4
        settings.lastPage = 6
        let pdf = Fixtures.pdf(pages: 2, name: "short.pdf")
        let name = pdf.lastPathComponent
        #expect(throws: PrinterManager.PrintPlanError.pagesOutOfRange(name, pageCount: 2)) {
            _ = try manager.makePrintPlan([file(pdf)], settings: settings, isHP1020: true)
        }
    }

    @Test func twoSidedNeedsPDF() {
        var settings = PrintSettings()
        settings.twoSidedManual = true
        #expect(throws: PrinterManager.PrintPlanError.self) {
            _ = try manager.makePrintPlan([file(Fixtures.text())], settings: settings, isHP1020: true)
        }
    }

    // MARK: Ticking pages

    @Test func togglingPages() throws {
        let doc = file(Fixtures.pdf(pages: 4))
        manager.queuedPrintFiles = [doc]
        manager.togglePage(2, in: doc)
        #expect(manager.queuedPrintFiles[0].selectedPages == [1, 3, 4])
        manager.togglePage(2, in: manager.queuedPrintFiles[0])
        #expect(manager.queuedPrintFiles[0].selectedPages == [1, 2, 3, 4])
        manager.selectOnlyPage(3, in: manager.queuedPrintFiles[0])
        #expect(manager.effectivePages(for: manager.queuedPrintFiles[0]) == [3])
        manager.selectNoPages(in: manager.queuedPrintFiles[0])
        #expect(manager.effectivePages(for: manager.queuedPrintFiles[0]).isEmpty)
        manager.selectAllPages(in: manager.queuedPrintFiles[0])
        #expect(manager.effectivePages(for: manager.queuedPrintFiles[0]) == [1, 2, 3, 4])
        manager.resetPageSelection(in: manager.queuedPrintFiles[0])
        #expect(manager.queuedPrintFiles[0].selectedPages == nil)
    }

    @Test func firstTickStartsFromThePagesSetting() throws {
        let doc = file(Fixtures.pdf(pages: 5))
        manager.queuedPrintFiles = [doc]
        manager.printSettings.pageSelection = .range
        manager.printSettings.pageRange = "1-2"
        manager.togglePage(5, in: doc)
        #expect(manager.queuedPrintFiles[0].selectedPages == [1, 2, 5])
        manager.printSettings = PrintSettings()
    }
}
