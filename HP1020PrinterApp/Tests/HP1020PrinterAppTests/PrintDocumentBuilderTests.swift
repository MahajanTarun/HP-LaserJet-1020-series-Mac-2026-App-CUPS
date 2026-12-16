import Foundation
import PDFKit
import Testing
@testable import HP1020PrinterApp

@Suite struct PrintDocumentBuilderTests {
    typealias Part = PrintDocumentBuilder.Part

    @Test func picksPagesInOrder() throws {
        let source = Fixtures.pdf(pages: 5)
        let document = try PrintDocumentBuilder.makeDocument([Part(url: source, pages: [4, 1, 2])])
        #expect(Fixtures.labels(of: document) == ["PAGE-4", "PAGE-1", "PAGE-2"])
    }

    @Test func combinesDocuments() throws {
        let a = Fixtures.pdf(pages: 2)
        let b = Fixtures.pdf(pages: 3)
        let document = try PrintDocumentBuilder.makeDocument([
            Part(url: a, pages: [2]),
            Part(url: b, pages: [1, 3]),
        ])
        #expect(Fixtures.labels(of: document) == ["PAGE-2", "PAGE-1", "PAGE-3"])
    }

    @Test func blankPagesMatchTheirNeighbour() throws {
        let landscape = CGSize(width: 842, height: 595)
        let source = Fixtures.pdf(pages: 1, size: landscape)
        let document = try PrintDocumentBuilder.makeDocument([Part(url: source, pages: [1, nil])])
        #expect(Fixtures.labels(of: document) == ["PAGE-1", "blank"])
        #expect(document.page(at: 1)?.bounds(for: .mediaBox).size == landscape)
    }

    @Test func pagesOutsideTheDocumentAreSkipped() throws {
        let source = Fixtures.pdf(pages: 2)
        let document = try PrintDocumentBuilder.makeDocument([Part(url: source, pages: [0, 2, 3, -1])])
        #expect(Fixtures.labels(of: document) == ["PAGE-2"])
    }

    @Test func secondPassIsDrawnUpsideDown() throws {
        let source = Fixtures.pdf(pages: 2)
        let upright = try PrintDocumentBuilder.writeTemporaryPDF([Part(url: source, pages: [2])], name: "u.pdf")
        let turned = try PrintDocumentBuilder.writeTemporaryPDF([Part(url: source, pages: [2, nil])], name: "t.pdf", rotateBy180: true)
        let document = try #require(PDFDocument(url: turned))
        #expect(document.pageCount == 2)
        // No page-rotation flag (CUPS would undo it): the content itself is turned.
        #expect(document.page(at: 0)?.rotation == 0)
        #expect(document.page(at: 0)?.bounds(for: .mediaBox).size == CGSize(width: 595, height: 842))
        let top = try #require(textBounds("PAGE-2", in: upright))
        let bottom = try #require(textBounds("PAGE-2", in: turned))
        // The label sits near the top upright and near the bottom when turned.
        #expect(top.midY > 600)
        #expect(bottom.midY < 242)
        #expect(Fixtures.labels(of: document) == ["PAGE-2", "blank"])
    }

    private func textBounds(_ text: String, in url: URL) -> CGRect? {
        guard let document = PDFDocument(url: url), let page = document.page(at: 0),
              let selection = document.findString(text, withOptions: []).first
        else { return nil }
        return selection.bounds(for: page)
    }

    @Test func picturesBecomeAPage() throws {
        let document = try PrintDocumentBuilder.makeDocument([Part(url: Fixtures.png(), pages: [1])])
        #expect(document.pageCount == 1)
    }

    @Test func writesATemporaryPDF() throws {
        let source = Fixtures.pdf(pages: 3)
        let url = try PrintDocumentBuilder.writeTemporaryPDF([Part(url: source, pages: [3, 1])], name: "Report/2026.pdf")
        defer { try? FileManager.default.removeItem(at: url.deletingLastPathComponent()) }
        #expect(url.pathExtension == "pdf")
        #expect(url.path.hasPrefix(PrintDocumentBuilder.workDirectory.path))
        #expect(Fixtures.labels(of: url) == ["PAGE-3", "PAGE-1"])
    }

    @Test(arguments: [
        "x.pdf – side 1", "Report: Q4/2026.pdf", "  spaced  ", ".hidden", "", "émoji 📄 file.PDF",
        String(repeating: "long name ", count: 60), "tab\tand\nnewline",
    ])
    func awkwardTitlesStillWrite(_ title: String) throws {
        let url = try PrintDocumentBuilder.writeTemporaryPDF([Part(url: Fixtures.pdf(pages: 2), pages: [2])], name: title)
        #expect(url.pathExtension == "pdf")
        #expect(url.lastPathComponent.utf8.count <= 255)
        #expect(!url.lastPathComponent.hasPrefix("."))
        #expect(Fixtures.labels(of: url) == ["PAGE-2"])
        let turned = try PrintDocumentBuilder.writeTemporaryPDF([Part(url: Fixtures.pdf(pages: 1), pages: [1])], name: title, rotateBy180: true)
        #expect(FileManager.default.fileExists(atPath: turned.path))
        let filled = try PrintDocumentBuilder.fillPaper(Fixtures.pdf(pages: 1), paper: PrintPaperSize.a4.pointSize, orientation: .automatic, name: title)
        #expect(FileManager.default.fileExists(atPath: filled.path))
    }

    @Test func damagedPDF() {
        #expect(throws: PrintDocumentBuilder.BuildError.unreadable("broken.pdf")) {
            _ = try PrintDocumentBuilder.loadDocument(renamed(Fixtures.garbage(), to: "broken.pdf"))
        }
    }

    @Test func damagedPicture() {
        #expect(throws: PrintDocumentBuilder.BuildError.self) {
            _ = try PrintDocumentBuilder.loadDocument(Fixtures.garbage(name: "photo.png"))
        }
    }

    @Test func missingFile() {
        let url = Fixtures.url("gone.pdf")
        #expect(throws: PrintDocumentBuilder.BuildError.self) {
            _ = try PrintDocumentBuilder.loadDocument(url)
        }
    }

    @Test func passwordProtectedPDF() {
        #expect(throws: PrintDocumentBuilder.BuildError.self) {
            _ = try PrintDocumentBuilder.loadDocument(Fixtures.lockedPDF())
        }
        let error = try? { () throws -> PrintDocumentBuilder.BuildError? in
            do { _ = try PrintDocumentBuilder.loadDocument(Fixtures.lockedPDF()); return nil }
            catch let error as PrintDocumentBuilder.BuildError { return error }
        }()
        if case .locked = error {} else { Issue.record("Expected .locked, got \(String(describing: error))") }
    }

    @Test func unsupportedFormat() {
        #expect(throws: PrintDocumentBuilder.BuildError.self) {
            _ = try PrintDocumentBuilder.loadDocument(Fixtures.text())
        }
    }

    @Test func noPagesAtAll() {
        #expect(throws: PrintDocumentBuilder.BuildError.self) {
            _ = try PrintDocumentBuilder.writeTemporaryPDF([Part(url: Fixtures.pdf(pages: 2), pages: [])], name: "x")
        }
        #expect(throws: PrintDocumentBuilder.BuildError.self) {
            _ = try PrintDocumentBuilder.writeTemporaryPDF([Part(url: Fixtures.pdf(pages: 2), pages: [9])], name: "x")
        }
    }

    @Test func duplexPassesForOneDocument() throws {
        let source = Fixtures.pdf(pages: 5)
        let passes = PrintDocumentBuilder.duplexParts([(source, [1, 2, 3, 4, 5])], pagesPerSide: 1, copies: 1)
        #expect(passes.sheets == 3)
        let fronts = try PrintDocumentBuilder.makeDocument(passes.fronts)
        let backs = try PrintDocumentBuilder.makeDocument(passes.backs)
        #expect(Fixtures.labels(of: fronts) == ["PAGE-1", "PAGE-3", "PAGE-5"])
        #expect(Fixtures.labels(of: backs) == ["blank", "PAGE-4", "PAGE-2"])
        #expect(fronts.pageCount == backs.pageCount)
    }

    @Test func duplexWithSeveralDocumentsAndCopies() throws {
        let a = Fixtures.pdf(pages: 3)
        let b = Fixtures.pdf(pages: 2)
        let passes = PrintDocumentBuilder.duplexParts([(a, [1, 2, 3]), (b, [1, 2])], pagesPerSide: 1, copies: 2)
        // Each copy: A = 2 sheets, B = 1 sheet.
        #expect(passes.sheets == 6)
        let fronts = try PrintDocumentBuilder.makeDocument(passes.fronts)
        let backs = try PrintDocumentBuilder.makeDocument(passes.backs)
        #expect(fronts.pageCount == 6 && backs.pageCount == 6)
        // Fronts in printing order; backs are the exact reverse sheet order.
        #expect(Fixtures.labels(of: fronts) == ["PAGE-1", "PAGE-3", "PAGE-1", "PAGE-1", "PAGE-3", "PAGE-1"])
        #expect(Fixtures.labels(of: backs) == ["PAGE-2", "blank", "PAGE-2", "PAGE-2", "blank", "PAGE-2"])
    }

    @Test func duplexSkipsEmptyDocuments() {
        let passes = PrintDocumentBuilder.duplexParts([(Fixtures.pdf(pages: 1), [])], pagesPerSide: 1, copies: 1)
        #expect(passes.fronts.isEmpty && passes.backs.isEmpty && passes.sheets == 0)
    }

    private func renamed(_ url: URL, to name: String) -> URL {
        let target = url.deletingLastPathComponent().appendingPathComponent(UUID().uuidString, isDirectory: true)
        try? FileManager.default.createDirectory(at: target, withIntermediateDirectories: true)
        let destination = target.appendingPathComponent(name)
        try? FileManager.default.moveItem(at: url, to: destination)
        return destination
    }
}

@Suite struct FillPaperTests {
    @Test func portraitPageFillsA4() throws {
        let url = try PrintDocumentBuilder.fillPaper(Fixtures.pdf(pages: 2, size: CGSize(width: 400, height: 400)), paper: PrintPaperSize.a4.pointSize, orientation: .automatic, name: "x.pdf")
        let document = try #require(PDFDocument(url: url))
        #expect(document.pageCount == 2)
        #expect(document.page(at: 0)?.bounds(for: .mediaBox).size == CGSize(width: 595, height: 842))
        #expect(Fixtures.labels(of: document).allSatisfy { $0.hasPrefix("PAGE-") })
    }

    @Test func landscapePageGetsALandscapeSheet() throws {
        let url = try PrintDocumentBuilder.fillPaper(Fixtures.pdf(pages: 1, size: CGSize(width: 842, height: 595)), paper: PrintPaperSize.letter.pointSize, orientation: .automatic, name: "x.pdf")
        let document = try #require(PDFDocument(url: url))
        #expect(document.page(at: 0)?.bounds(for: .mediaBox).size == CGSize(width: 792, height: 612))
    }

    @Test func forcedPortrait() throws {
        let url = try PrintDocumentBuilder.fillPaper(Fixtures.pdf(pages: 1, size: CGSize(width: 842, height: 595)), paper: PrintPaperSize.a4.pointSize, orientation: .portrait, name: "x.pdf")
        #expect(PDFDocument(url: url)?.page(at: 0)?.bounds(for: .mediaBox).size == CGSize(width: 595, height: 842))
    }

    @Test func upsideDownPagesStayUpsideDownAndKeepTheirText() throws {
        let rotated = try PrintDocumentBuilder.writeTemporaryPDF([.init(url: Fixtures.pdf(pages: 1), pages: [1])], name: "r.pdf", rotateBy180: true)
        let url = try PrintDocumentBuilder.fillPaper(rotated, paper: PrintPaperSize.a4.pointSize, orientation: .automatic, name: "x.pdf")
        let document = try #require(PDFDocument(url: url))
        #expect(document.page(at: 0)?.bounds(for: .mediaBox).size == CGSize(width: 595, height: 842))
        #expect(Fixtures.labels(of: document) == ["PAGE-1"])
    }

    @Test func failures() {
        #expect(throws: PrintDocumentBuilder.BuildError.self) {
            _ = try PrintDocumentBuilder.fillPaper(Fixtures.garbage(), paper: PrintPaperSize.a4.pointSize, orientation: .automatic, name: "x.pdf")
        }
        #expect(throws: PrintDocumentBuilder.BuildError.self) {
            _ = try PrintDocumentBuilder.fillPaper(Fixtures.lockedPDF(), paper: PrintPaperSize.a4.pointSize, orientation: .automatic, name: "x.pdf")
        }
    }
}
