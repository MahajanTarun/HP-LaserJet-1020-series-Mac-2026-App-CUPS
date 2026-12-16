import AppKit
import CoreText
import Foundation
import PDFKit

/// Test documents written to a private temporary folder.
enum Fixtures {
    static let folder: URL = {
        let url = FileManager.default.temporaryDirectory
            .appendingPathComponent("HP1020PrinterTests-\(ProcessInfo.processInfo.processIdentifier)", isDirectory: true)
        try? FileManager.default.createDirectory(at: url, withIntermediateDirectories: true)
        return url
    }()

    static func url(_ name: String) -> URL {
        folder.appendingPathComponent("\(UUID().uuidString)-\(name)")
    }

    /// A PDF whose page N shows the text "PAGE-N".
    static func pdf(pages: Int, size: CGSize = CGSize(width: 595, height: 842), name: String = "doc.pdf") -> URL {
        let url = url(name)
        var box = CGRect(origin: .zero, size: size)
        let context = CGContext(url as CFURL, mediaBox: &box, nil)!
        for page in 1...max(pages, 1) {
            context.beginPDFPage(nil)
            let text = NSAttributedString(string: "PAGE-\(page)", attributes: [.font: NSFont.systemFont(ofSize: 24)])
            let line = CTLineCreateWithAttributedString(text)
            context.textPosition = CGPoint(x: 72, y: size.height - 96)
            CTLineDraw(line, context)
            context.endPDFPage()
        }
        context.closePDF()
        return url
    }

    static func lockedPDF() -> URL {
        let source = PDFDocument(url: pdf(pages: 2))!
        let url = url("locked.pdf")
        _ = source.write(to: url, withOptions: [
            PDFDocumentWriteOption.userPasswordOption: "secret",
            PDFDocumentWriteOption.ownerPasswordOption: "secret",
        ])
        return url
    }

    static func garbage(name: String = "broken.pdf") -> URL {
        let url = url(name)
        try! Data("this is not a pdf at all".utf8).write(to: url)
        return url
    }

    static func png(width: Int = 300, height: Int = 200) -> URL {
        let url = url("picture.png")
        let image = NSImage(size: NSSize(width: width, height: height))
        image.lockFocus()
        NSColor.systemBlue.setFill()
        NSRect(x: 0, y: 0, width: width, height: height).fill()
        image.unlockFocus()
        let rep = NSBitmapImageRep(data: image.tiffRepresentation!)!
        try! rep.representation(using: .png, properties: [:])!.write(to: url)
        return url
    }

    static func text(_ contents: String = "hello\n") -> URL {
        let url = url("notes.txt")
        try! Data(contents.utf8).write(to: url)
        return url
    }

    /// The "PAGE-N" labels of a PDF, in page order; "blank" for a page without text.
    static func labels(of url: URL) -> [String] {
        guard let document = PDFDocument(url: url) else { return [] }
        return labels(of: document)
    }

    static func labels(of document: PDFDocument) -> [String] {
        (0..<document.pageCount).map { index in
            let text = document.page(at: index)?.string?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
            return text.isEmpty ? "blank" : text
        }
    }
}
