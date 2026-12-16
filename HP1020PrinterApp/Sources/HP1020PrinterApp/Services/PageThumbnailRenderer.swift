import AppKit
import PDFKit

/// Draws one page as it will land on the paper — paper size, orientation and scaling
/// applied — for the page preview column.
enum PageThumbnailRenderer {
    struct Request: Hashable {
        let url: URL
        /// 1-based page number.
        let page: Int
        let paper: PrintPaperSize
        let orientation: PrintOrientation
        let scaling: PrintScaling
        /// Width of the rendered image in pixels.
        let pixelWidth: Int
        /// File modification date, so an edited document is drawn again.
        let modified: Date?
    }

    private static let images = NSCache<NSString, NSImage>()
    private static let documents = NSCache<NSURL, PDFDocument>()
    private static let lock = NSLock()

    static func cacheKey(_ request: Request) -> NSString {
        "\(request.url.path)|\(request.page)|\(request.paper.rawValue)|\(request.orientation.rawValue)|\(request.scaling.rawValue)|\(request.pixelWidth)|\(request.modified?.timeIntervalSince1970 ?? 0)" as NSString
    }

    static func cachedImage(for request: Request) -> NSImage? {
        images.object(forKey: cacheKey(request))
    }

    /// Renders the page, or nil when the document can't be read. Safe to call off the main thread.
    static func render(_ request: Request) -> NSImage? {
        if let cached = cachedImage(for: request) { return cached }

        guard let content = pageContent(request.url, page: request.page) else { return nil }
        let pageSize = content.size
        guard pageSize.width > 0, pageSize.height > 0 else { return nil }

        // The sheet: portrait paper, turned to landscape when asked or — on Automatic —
        // when the page itself is landscape (macOS "Auto Rotate").
        var sheet = request.paper.pointSize
        let landscape: Bool
        switch request.orientation {
        case .portrait: landscape = false
        case .landscape: landscape = true
        case .automatic: landscape = pageSize.width > pageSize.height
        }
        if landscape != (sheet.width > sheet.height) {
            sheet = CGSize(width: sheet.height, height: sheet.width)
        }

        let pixelWidth = max(request.pixelWidth, 16)
        let pixelHeight = max(Int((CGFloat(pixelWidth) * sheet.height / sheet.width).rounded()), 16)
        let scale = CGFloat(pixelWidth) / sheet.width

        guard let context = CGContext(
            data: nil, width: pixelWidth, height: pixelHeight, bitsPerComponent: 8, bytesPerRow: 0,
            space: CGColorSpaceCreateDeviceRGB(), bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue
        ) else { return nil }

        context.setFillColor(NSColor.white.cgColor)
        context.fill(CGRect(x: 0, y: 0, width: pixelWidth, height: pixelHeight))
        context.scaleBy(x: scale, y: scale)

        // The HP 1020 can't print to the edge; keep about 4 mm clear like the driver does.
        let margin: CGFloat = 12
        let printable = CGRect(origin: .zero, size: sheet).insetBy(dx: margin, dy: margin)
        let fitted: CGRect
        switch request.scaling {
        case .fit:
            let factor = min(printable.width / pageSize.width, printable.height / pageSize.height)
            fitted = centered(CGSize(width: pageSize.width * factor, height: pageSize.height * factor), in: printable)
        case .fill:
            let factor = max(sheet.width / pageSize.width, sheet.height / pageSize.height)
            fitted = centered(CGSize(width: pageSize.width * factor, height: pageSize.height * factor), in: CGRect(origin: .zero, size: sheet))
        case .actualSize:
            fitted = centered(pageSize, in: CGRect(origin: .zero, size: sheet))
        }

        context.saveGState()
        context.clip(to: request.scaling == .fill ? CGRect(origin: .zero, size: sheet) : printable)
        context.interpolationQuality = .high
        context.draw(content.image, in: fitted)
        context.restoreGState()

        guard let cgImage = context.makeImage() else { return nil }
        let image = NSImage(cgImage: cgImage, size: NSSize(width: sheet.width, height: sheet.height))
        images.setObject(image, forKey: cacheKey(request))
        return image
    }

    /// Number of pages, or nil when the file can't be read.
    static func pageCount(of url: URL) -> Int? {
        if PrintDocumentBuilder.imageExtensions.contains(url.pathExtension.lowercased()) {
            return NSImage(contentsOf: url)?.isValid == true ? 1 : nil
        }
        lock.lock()
        defer { lock.unlock() }
        guard let document = pdfDocument(url), !document.isLocked else { return nil }
        return document.pageCount
    }

    private static func centered(_ size: CGSize, in rect: CGRect) -> CGRect {
        CGRect(x: rect.midX - size.width / 2, y: rect.midY - size.height / 2, width: size.width, height: size.height)
    }

    /// The page as an image at a resolution good for a thumbnail, with its size in points.
    private static func pageContent(_ url: URL, page: Int) -> (image: CGImage, size: CGSize)? {
        if PrintDocumentBuilder.imageExtensions.contains(url.pathExtension.lowercased()) {
            guard page == 1, let image = NSImage(contentsOf: url), image.isValid,
                  let cgImage = image.cgImage(forProposedRect: nil, context: nil, hints: nil)
            else { return nil }
            return (cgImage, image.size)
        }

        lock.lock()
        defer { lock.unlock() }
        guard let document = pdfDocument(url), !document.isLocked,
              page >= 1, page <= document.pageCount,
              let pdfPage = document.page(at: page - 1)
        else { return nil }

        // Page size as displayed, with the page's own rotation applied.
        let box = pdfPage.bounds(for: .cropBox)
        let rotated = pdfPage.rotation % 180 != 0
        let size = rotated ? CGSize(width: box.height, height: box.width) : box.size
        let longest: CGFloat = 900
        let factor = min(longest / max(size.width, size.height), 2)
        let thumbnail = pdfPage.thumbnail(of: CGSize(width: size.width * factor, height: size.height * factor), for: .cropBox)
        guard let cgImage = thumbnail.cgImage(forProposedRect: nil, context: nil, hints: nil) else { return nil }
        return (cgImage, size)
    }

    private static func pdfDocument(_ url: URL) -> PDFDocument? {
        if let cached = documents.object(forKey: url as NSURL) { return cached }
        guard let document = PDFDocument(url: url) else { return nil }
        if document.isLocked { _ = document.unlock(withPassword: "") }
        documents.setObject(document, forKey: url as NSURL)
        return document
    }

    static func clearCaches() {
        lock.lock()
        defer { lock.unlock() }
        images.removeAllObjects()
        documents.removeAllObjects()
    }
}
