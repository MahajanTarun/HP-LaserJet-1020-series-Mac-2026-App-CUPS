import AppKit
import ImageIO

/// Converts documents CUPS can't print directly into PDF files in a private temporary folder.
@MainActor
enum DocumentConverter {
    static let workDirectory: URL = {
        FileManager.default.temporaryDirectory.appendingPathComponent("HP1020Printer-Converted", isDirectory: true)
    }()

    enum ConversionError: LocalizedError {
        case unreadable
        case renderFailed

        var errorDescription: String? {
            switch self {
            case .unreadable: "Couldn't read this document — save it as PDF first"
            case .renderFailed: "Couldn't convert this document to PDF"
            }
        }
    }

    static func convertToPDF(_ source: URL, paperSize: NSSize) throws -> URL {
        let folder = workDirectory.appendingPathComponent(UUID().uuidString, isDirectory: true)
        try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
        let destination = folder
            .appendingPathComponent(source.deletingPathExtension().lastPathComponent)
            .appendingPathExtension("pdf")

        if DocumentSupport.convertibleImageExtensions.contains(source.pathExtension.lowercased()) {
            try renderImage(source, to: destination)
        } else {
            try renderText(source, to: destination, paperSize: paperSize)
        }

        guard FileManager.default.fileExists(atPath: destination.path) else {
            throw ConversionError.renderFailed
        }
        return destination
    }

    static func removeConvertedFiles() {
        try? FileManager.default.removeItem(at: workDirectory)
    }

    /// Paper size in points for laying out converted text documents.
    static func paperSize(for size: PrintPaperSize) -> NSSize {
        switch size {
        case .letter: NSSize(width: 612, height: 792)
        case .legal: NSSize(width: 612, height: 1008)
        case .a5: NSSize(width: 420, height: 595)
        case .b5: NSSize(width: 499, height: 709)
        case .envelopeDL: NSSize(width: 312, height: 624)
        case .envelope10: NSSize(width: 297, height: 684)
        case .a4: NSSize(width: 595, height: 842)
        case .printerDefault: PrintPaperSize.localeDefault == .letter ? NSSize(width: 612, height: 792) : NSSize(width: 595, height: 842)
        }
    }

    // MARK: - Images

    private static func renderImage(_ source: URL, to destination: URL) throws {
        guard let imageSource = CGImageSourceCreateWithURL(source as CFURL, nil),
              let image = CGImageSourceCreateImageAtIndex(imageSource, 0, [kCGImageSourceCreateThumbnailWithTransform: true] as CFDictionary)
        else { throw ConversionError.unreadable }

        let properties = CGImageSourceCopyPropertiesAtIndex(imageSource, 0, nil) as? [CFString: Any]
        let dpi = (properties?[kCGImagePropertyDPIWidth] as? Double).flatMap { $0 > 0 ? $0 : nil } ?? 72
        var box = CGRect(x: 0, y: 0, width: Double(image.width) * 72 / dpi, height: Double(image.height) * 72 / dpi)

        guard let context = CGContext(destination as CFURL, mediaBox: &box, nil) else {
            throw ConversionError.renderFailed
        }
        context.beginPDFPage(nil)
        context.draw(image, in: box)
        context.endPDFPage()
        context.closePDF()
    }

    // MARK: - Text documents (Word, RTF, OpenDocument, HTML, Markdown, plain text)

    private static func renderText(_ source: URL, to destination: URL, paperSize: NSSize) throws {
        let text = try loadAttributedText(source)

        let printInfo = NSPrintInfo()
        printInfo.paperSize = paperSize
        printInfo.topMargin = 54
        printInfo.bottomMargin = 54
        printInfo.leftMargin = 54
        printInfo.rightMargin = 54
        printInfo.horizontalPagination = .fit
        printInfo.verticalPagination = .automatic
        printInfo.isHorizontallyCentered = false
        printInfo.isVerticallyCentered = false
        printInfo.jobDisposition = .save
        printInfo.dictionary()[NSPrintInfo.AttributeKey.jobSavingURL] = destination

        let contentWidth = paperSize.width - printInfo.leftMargin - printInfo.rightMargin
        let textView = NSTextView(frame: NSRect(x: 0, y: 0, width: contentWidth, height: paperSize.height))
        textView.isVerticallyResizable = true
        textView.isHorizontallyResizable = false
        textView.textContainer?.widthTracksTextView = true
        textView.textContainer?.containerSize = NSSize(width: contentWidth, height: .greatestFiniteMagnitude)
        textView.textContainerInset = .zero
        textView.drawsBackground = false
        // Force light appearance so documents without explicit colours don't render
        // white-on-white when the Mac is in Dark Mode.
        textView.appearance = NSAppearance(named: .aqua)
        textView.textStorage?.setAttributedString(text)
        textView.sizeToFit()
        if let container = textView.textContainer, let layout = textView.layoutManager {
            layout.ensureLayout(for: container)
            let used = layout.usedRect(for: container)
            textView.setFrameSize(NSSize(width: contentWidth, height: max(used.height, 1)))
        }

        let operation = NSPrintOperation(view: textView, printInfo: printInfo)
        operation.showsPrintPanel = false
        operation.showsProgressPanel = false
        guard operation.run() else { throw ConversionError.renderFailed }
    }

    private static func loadAttributedText(_ source: URL) throws -> NSAttributedString {
        let ext = source.pathExtension.lowercased()
        let plainTextExtensions: Set<String> = ["md", "markdown", "csv", "log", "json", "xml", "txt"]

        if plainTextExtensions.contains(ext) {
            guard let string = try? String(contentsOf: source) else { throw ConversionError.unreadable }
            if ext == "md" || ext == "markdown",
               let markdown = try? AttributedString(
                   markdown: string,
                   options: .init(interpretedSyntax: .inlineOnlyPreservingWhitespace)
               ) {
                let result = NSMutableAttributedString(markdown)
                result.addAttribute(.font, value: NSFont.systemFont(ofSize: 11), range: NSRange(location: 0, length: result.length))
                return result
            }
            let isTabular = ext == "csv" || ext == "json" || ext == "xml" || ext == "log"
            let font = isTabular ? NSFont.monospacedSystemFont(ofSize: 9, weight: .regular) : NSFont.systemFont(ofSize: 11)
            return NSAttributedString(string: string, attributes: [.font: font, .foregroundColor: NSColor.black])
        }

        do {
            return try NSAttributedString(url: source, options: [:], documentAttributes: nil)
        } catch {
            throw ConversionError.unreadable
        }
    }
}
