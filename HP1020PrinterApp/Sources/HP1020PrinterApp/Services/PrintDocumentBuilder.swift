import AppKit
import PDFKit

/// Makes print-ready PDFs: only the chosen pages of each document, the two passes of
/// manual two-sided printing, and pages redrawn to fill the paper.
///
/// Everything here is free of UI state so it can run off the main thread and be tested.
enum PrintDocumentBuilder {
    enum BuildError: LocalizedError, Equatable {
        case unreadable(String)
        case locked(String)
        case noPages(String)
        case writeFailed

        var errorDescription: String? {
            switch self {
            case .unreadable(let name): "\(name) couldn't be read. It may be damaged — open it and save it as PDF again."
            case .locked(let name): "\(name) is password-protected. Open it, unlock it and save an unprotected copy to choose pages or print two-sided."
            case .noPages(let name): "No pages of \(name) are selected."
            case .writeFailed: "Couldn't prepare the pages for printing. Check that the disk isn't full."
            }
        }
    }

    /// One document and the pages of it to use (1-based; nil is a blank page).
    struct Part {
        let url: URL
        let pages: [Int?]
    }

    static let workDirectory: URL = {
        FileManager.default.temporaryDirectory.appendingPathComponent("HP1020Printer-PrintReady", isDirectory: true)
    }()

    static let imageExtensions: Set<String> = ["png", "jpg", "jpeg", "jpe", "gif", "tif", "tiff", "bmp"]

    /// True when pages of this file can be shown and picked (PDFs and single images).
    static func canSelectPages(of url: URL) -> Bool {
        let ext = url.pathExtension.lowercased()
        return ext == "pdf" || imageExtensions.contains(ext)
    }

    /// The document as PDF pages: the PDF itself, or an image laid on one page.
    static func loadDocument(_ url: URL) throws -> PDFDocument {
        let name = url.lastPathComponent
        let ext = url.pathExtension.lowercased()
        if ext == "pdf" {
            guard let document = PDFDocument(url: url) else { throw BuildError.unreadable(name) }
            if document.isLocked && !document.unlock(withPassword: "") { throw BuildError.locked(name) }
            return document
        }
        if imageExtensions.contains(ext) {
            guard let image = NSImage(contentsOf: url), image.isValid, let page = PDFPage(image: image) else {
                throw BuildError.unreadable(name)
            }
            let document = PDFDocument()
            document.insert(page, at: 0)
            return document
        }
        throw BuildError.unreadable(name)
    }

    /// One PDF with the given pages of each part, in order.
    static func makeDocument(_ parts: [Part]) throws -> PDFDocument {
        let output = PDFDocument()
        for part in parts {
            let source = try loadDocument(part.url)
            guard !part.pages.isEmpty else {
                throw BuildError.noPages(part.url.lastPathComponent)
            }
            var lastBounds = source.page(at: 0)?.bounds(for: .mediaBox) ?? CGRect(x: 0, y: 0, width: 595, height: 842)
            var lastRotation = source.page(at: 0)?.rotation ?? 0
            for number in part.pages {
                let page: PDFPage
                if let number {
                    guard number >= 1, number <= source.pageCount,
                          let original = source.page(at: number - 1),
                          let copy = original.copy() as? PDFPage
                    else { continue }
                    page = copy
                    lastBounds = original.bounds(for: .mediaBox)
                    lastRotation = original.rotation
                } else {
                    // A blank side the same size and orientation as its neighbours.
                    page = PDFPage()
                    page.setBounds(lastBounds, for: .mediaBox)
                    page.rotation = lastRotation
                }
                output.insert(page, at: output.pageCount)
            }
        }
        return output
    }

    /// Writes the pages to a new PDF in the app's temporary folder and returns its URL.
    ///
    /// - Parameter rotateBy180: draw every page upside down (second pass of two-sided
    ///   printing). The turn is drawn into the page content: macOS's CUPS filter undoes a
    ///   PDF page-rotation flag when it fits pages to the paper.
    static func writeTemporaryPDF(_ parts: [Part], name: String, rotateBy180: Bool = false) throws -> URL {
        let document = try makeDocument(parts)
        guard document.pageCount > 0 else { throw BuildError.noPages(name) }
        let url = try temporaryURL(name)
        if rotateBy180 {
            try drawUpsideDown(document, to: url)
        } else {
            guard document.write(to: url) else { throw BuildError.writeFailed }
        }
        return url
    }

    private static func temporaryURL(_ name: String) throws -> URL {
        let folder = workDirectory.appendingPathComponent(UUID().uuidString, isDirectory: true)
        try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
        return folder.appendingPathComponent(safeFileName(name), isDirectory: false)
    }

    /// A file name ending in ".pdf" that any volume accepts, built from a document title.
    /// (URL extension handling mangles titles such as "Report.pdf – side 2".)
    static func safeFileName(_ name: String) -> String {
        var base = name
            .components(separatedBy: CharacterSet(charactersIn: "/:\\\0").union(.controlCharacters))
            .joined(separator: "-")
            .trimmingCharacters(in: .whitespacesAndNewlines)
        if base.lowercased().hasSuffix(".pdf") { base = String(base.dropLast(4)) }
        while base.hasPrefix(".") { base.removeFirst() }
        // Stay well inside the 255-byte limit for a file name.
        while base.utf8.count > 180 { base.removeLast() }
        return (base.isEmpty ? "Document" : base) + ".pdf"
    }

    /// Each page as it appears, turned 180° inside an upright page of the same size.
    private static func drawUpsideDown(_ document: PDFDocument, to url: URL) throws {
        var defaultBox = CGRect(x: 0, y: 0, width: 595, height: 842)
        guard let context = CGContext(url as CFURL, mediaBox: &defaultBox, nil) else { throw BuildError.writeFailed }
        for index in 0..<document.pageCount {
            guard let page = document.page(at: index) else { continue }
            let box = page.bounds(for: .cropBox)
            let size = page.rotation % 180 != 0 ? CGSize(width: box.height, height: box.width) : box.size
            var mediaBox = CGRect(origin: .zero, size: size)
            context.beginPage(mediaBox: &mediaBox)
            context.translateBy(x: size.width, y: size.height)
            context.rotate(by: .pi)
            page.draw(with: .cropBox, to: context)
            context.endPage()
        }
        context.closePDF()
        guard FileManager.default.fileExists(atPath: url.path) else { throw BuildError.writeFailed }
    }

    /// The two passes of manual two-sided printing for documents and their chosen pages.
    /// Each document starts on a new sheet; copies are repeated inside the passes because
    /// CUPS copies would break the front/back pairing.
    static func duplexParts(_ documents: [(url: URL, pages: [Int])], pagesPerSide: Int, copies: Int) -> (fronts: [Part], backs: [Part], sheets: Int) {
        var fronts: [Part] = []
        var backs: [Part] = []
        var sheets = 0
        for _ in 0..<max(copies, 1) {
            for document in documents where !document.pages.isEmpty {
                let plan = ManualDuplexPlan(pages: document.pages, pagesPerSide: pagesPerSide)
                fronts.append(Part(url: document.url, pages: plan.fronts))
                backs.append(Part(url: document.url, pages: plan.backs))
                sheets += plan.sheetCount
            }
        }
        // The stack goes back in reverse: the last document's backs print first.
        return (fronts, backs.reversed(), sheets)
    }

    /// Redraws every page at the paper size so it covers the whole sheet, cutting off what
    /// doesn't fit ("Fill Paper"). macOS's CUPS filter ignores `print-scaling=fill`, so the
    /// app does it before the document reaches CUPS.
    static func fillPaper(_ url: URL, paper: CGSize, orientation: PrintOrientation, name: String) throws -> URL {
        let source = try loadDocument(url)
        guard source.pageCount > 0 else { throw BuildError.noPages(name) }

        let destination = try temporaryURL(name)

        var defaultBox = CGRect(origin: .zero, size: paper)
        guard let context = CGContext(destination as CFURL, mediaBox: &defaultBox, nil) else {
            throw BuildError.writeFailed
        }
        for index in 0..<source.pageCount {
            guard let page = source.page(at: index) else { continue }
            let box = page.bounds(for: .cropBox)
            let size = page.rotation % 180 != 0 ? CGSize(width: box.height, height: box.width) : box.size
            guard size.width > 0, size.height > 0 else { continue }

            let landscape: Bool
            switch orientation {
            case .portrait: landscape = false
            case .landscape: landscape = true
            case .automatic: landscape = size.width > size.height
            }
            let sheet = landscape == (paper.width > paper.height) ? paper : CGSize(width: paper.height, height: paper.width)
            let factor = max(sheet.width / size.width, sheet.height / size.height)

            var mediaBox = CGRect(origin: .zero, size: sheet)
            context.beginPage(mediaBox: &mediaBox)
            context.saveGState()
            context.clip(to: mediaBox)
            context.translateBy(x: (sheet.width - size.width * factor) / 2, y: (sheet.height - size.height * factor) / 2)
            context.scaleBy(x: factor, y: factor)
            // Draws the crop box with the page's own rotation applied, origin at (0, 0).
            page.draw(with: .cropBox, to: context)
            context.restoreGState()
            context.endPage()
        }
        context.closePDF()

        guard FileManager.default.fileExists(atPath: destination.path) else { throw BuildError.writeFailed }
        return destination
    }

    static func removeTemporaryFiles() {
        try? FileManager.default.removeItem(at: workDirectory)
    }
}
