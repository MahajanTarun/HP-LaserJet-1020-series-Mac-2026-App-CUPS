import Foundation
import PDFKit
import UniformTypeIdentifiers

/// How a document reaches the printer.
enum DocumentSupport: Equatable {
    /// CUPS on macOS can print this format directly (PDF, PostScript, common images, plain text).
    case native
    /// The app converts this format to PDF first (Word, RTF, OpenDocument, HTML, HEIC, …).
    case convertible
    /// Nothing on this Mac can print it without another app (Excel, PowerPoint, Pages, …).
    case unsupported

    static let nativeExtensions: Set<String> = [
        "pdf", "ps", "eps", "png", "jpg", "jpeg", "jpe", "gif", "tif", "tiff", "bmp", "txt"
    ]
    static let convertibleTextExtensions: Set<String> = [
        "doc", "docx", "rtf", "rtfd", "odt", "html", "htm", "webarchive", "md", "markdown", "csv", "log", "json", "xml"
    ]
    static let convertibleImageExtensions: Set<String> = [
        "heic", "heif", "webp", "jp2", "psd", "tga"
    ]

    init(pathExtension: String) {
        let ext = pathExtension.lowercased()
        if Self.nativeExtensions.contains(ext) {
            self = .native
        } else if Self.convertibleTextExtensions.contains(ext) || Self.convertibleImageExtensions.contains(ext) {
            self = .convertible
        } else {
            self = .unsupported
        }
    }
}

enum ConversionState: Equatable {
    case notNeeded
    case converting
    case converted(URL)
    case failed(String)
}

struct QueuedPrintFile: Identifiable, Equatable {
    let id = UUID()
    let url: URL
    let kindTitle: String
    let sizeTitle: String
    let support: DocumentSupport
    /// Excluded documents stay in the list but are skipped when printing.
    var isIncluded = true
    var isSubmitting = false
    var conversion: ConversionState
    var pageCount: Int?
    /// Pages the user ticked in the page preview column; nil follows the Pages setting.
    var selectedPages: Set<Int>?

    init(url: URL) {
        self.url = url
        self.support = DocumentSupport(pathExtension: url.pathExtension)
        self.conversion = support == .convertible ? .converting : .notNeeded

        if let type = UTType(filenameExtension: url.pathExtension), let description = type.localizedDescription {
            kindTitle = description.prefix(1).uppercased() + description.dropFirst()
        } else {
            kindTitle = url.pathExtension.isEmpty ? "Document" : url.pathExtension.uppercased()
        }

        if let size = try? url.resourceValues(forKeys: [.fileSizeKey]).fileSize {
            sizeTitle = ByteCountFormatter.string(fromByteCount: Int64(size), countStyle: .file)
        } else {
            sizeTitle = "—"
        }

        pageCount = Self.countPages(at: url)
    }

    var fileName: String { url.lastPathComponent }
    var filePath: String { url.path }

    var isMissing: Bool {
        !FileManager.default.fileExists(atPath: url.path)
    }

    /// The file actually handed to CUPS: the original, or the PDF it was converted into.
    var printURL: URL? {
        switch (support, conversion) {
        case (.native, _): url
        case (.convertible, .converted(let pdf)): pdf
        default: nil
        }
    }

    /// True when the page preview column can show and pick this document's pages.
    var canSelectPages: Bool {
        guard let printURL, pageCount != nil else { return false }
        return PrintDocumentBuilder.canSelectPages(of: printURL)
    }

    var isPrintable: Bool {
        isIncluded && !isSubmitting && printURL != nil
    }

    var stateTitle: String {
        if isSubmitting { return "Sending to printer…" }
        switch support {
        case .unsupported:
            return "Can't print this format — save it as PDF first"
        case .convertible:
            switch conversion {
            case .converting: return "Preparing for print…"
            case .failed(let reason): return reason
            default: break
            }
        case .native:
            break
        }
        if !isIncluded { return "Skipped" }
        var parts = ["Ready"]
        if let pageCount { parts.append(pageCount == 1 ? "1 page" : "\(pageCount) pages") }
        if support == .convertible { parts.append("converted to PDF") }
        return parts.joined(separator: " · ")
    }

    var hasProblem: Bool {
        if support == .unsupported { return true }
        if case .failed = conversion { return true }
        return false
    }

    static func countPages(at url: URL) -> Int? {
        switch url.pathExtension.lowercased() {
        case "pdf":
            // A password-protected or damaged PDF has no countable pages; CUPS still gets
            // the file as it is.
            guard let document = PDFDocument(url: url), !document.isLocked || document.unlock(withPassword: ""),
                  document.pageCount > 0
            else { return nil }
            return document.pageCount
        case "png", "jpg", "jpeg", "jpe", "gif", "bmp", "heic", "heif", "webp":
            return 1
        default:
            return nil
        }
    }
}
