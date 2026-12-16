import Foundation

/// Which pages of a document get printed, worked out from the print settings and any
/// pages the user ticked or unticked in the page preview column.
enum PageSelection {
    /// Pages named by a CUPS-style range ("1-3,5"), limited to `pageCount`, in ascending
    /// order and without duplicates. Returns nil when the range text is invalid.
    static func pages(inRange text: String, pageCount: Int) -> [Int]? {
        guard let normalized = normalizedPageRange(text) else { return nil }
        var result = Set<Int>()
        for part in normalized.split(separator: ",") {
            let bounds = part.split(separator: "-").compactMap { Int($0) }
            guard let first = bounds.first else { continue }
            let last = bounds.count == 2 ? bounds[1] : first
            guard first <= pageCount else { continue }
            result.formUnion(first...min(last, pageCount))
        }
        return result.sorted()
    }

    /// The pages the global page settings choose from a document of `pageCount` pages.
    static func pages(for settings: PrintSettings, pageCount: Int) -> [Int] {
        guard pageCount > 0 else { return [] }
        var pages: [Int]
        switch settings.pageSelection {
        case .all:
            pages = Array(1...pageCount)
        case .fromTo:
            let first = max(settings.firstPage, 1)
            let last = max(settings.lastPage, first)
            pages = first > pageCount ? [] : Array(first...min(last, pageCount))
        case .range:
            pages = Self.pages(inRange: settings.pageRange, pageCount: pageCount) ?? []
        }
        return applying(settings.pageSet, to: pages)
    }

    /// Keeps every page, only the odd or only the even pages — counted by page number,
    /// like CUPS `page-set`.
    static func applying(_ pageSet: PrintPageSet, to pages: [Int]) -> [Int] {
        switch pageSet {
        case .all: pages
        case .odd: pages.filter { $0 % 2 == 1 }
        case .even: pages.filter { $0 % 2 == 0 }
        }
    }

    /// The pages that will print: the user's own ticks when they made any, otherwise the
    /// global settings. A custom selection still respects Odd/Even Only.
    static func effectivePages(custom: Set<Int>?, settings: PrintSettings, pageCount: Int) -> [Int] {
        guard let custom else { return pages(for: settings, pageCount: pageCount) }
        let valid = custom.filter { (1...max(pageCount, 1)).contains($0) && pageCount > 0 }
        return applying(settings.pageSet, to: valid.sorted())
    }

    /// "1-3,5,8-10" for a set of pages; empty for no pages.
    static func compactRange<S: Sequence>(_ pages: S) -> String where S.Element == Int {
        let sorted = Set(pages).sorted()
        guard var start = sorted.first else { return "" }
        var parts: [String] = []
        var previous = start
        for page in sorted.dropFirst() {
            if page == previous + 1 {
                previous = page
                continue
            }
            parts.append(start == previous ? "\(start)" : "\(start)-\(previous)")
            start = page
            previous = page
        }
        parts.append(start == previous ? "\(start)" : "\(start)-\(previous)")
        return parts.joined(separator: ",")
    }

    /// Sheets of paper used by `pageCount` pages, one side only.
    static func sheets(pages pageCount: Int, pagesPerSheet: Int, twoSided: Bool) -> Int {
        guard pageCount > 0 else { return 0 }
        let sides = Int((Double(pageCount) / Double(max(pagesPerSheet, 1))).rounded(.up))
        return twoSided ? Int((Double(sides) / 2).rounded(.up)) : sides
    }
}

/// The two passes of manual two-sided printing on a printer without a duplexer.
///
/// The HP LaserJet 1020 delivers sheets face down, so after the first pass the stack lies
/// with the last front on top. HP's instructions put it back in the tray just as it lies —
/// printed side down, bottom edge into the printer. The last sheet is then fed first, so
/// the backs print in reverse order, upside down (rotated 180°), with a blank back for an
/// odd last sheet so every back lands on its own front.
///
/// With several pages per sheet, a side holds `pagesPerSide` pages; a back side is padded
/// with blank pages so CUPS groups the second pass exactly like the first.
struct ManualDuplexPlan: Equatable {
    /// Pages for the first pass, in order; nil is a blank page.
    let fronts: [Int?]
    /// Pages for the second pass, in order; nil is a blank page.
    let backs: [Int?]
    let sheetCount: Int

    init(pages: [Int], pagesPerSide: Int = 1) {
        let perSide = max(pagesPerSide, 1)
        let sides: [[Int]] = stride(from: 0, to: pages.count, by: perSide).map {
            Array(pages[$0..<min($0 + perSide, pages.count)])
        }
        var fronts: [[Int?]] = []
        var backs: [[Int?]] = []
        var index = 0
        while index < sides.count {
            let front = sides[index].map(Optional.some)
            let back = index + 1 < sides.count ? sides[index + 1].map(Optional.some) : []
            // Pad to a full side, so a following document starts on a side of its own.
            fronts.append(front + Array(repeating: nil, count: perSide - front.count))
            // The second pass is printed rotated 180° (see `PrintDocumentBuilder`), which
            // also reverses where each page sits on a side with several pages.
            backs.append(Array((back + Array(repeating: nil, count: perSide - back.count)).reversed()))
            index += 2
        }
        self.fronts = fronts.flatMap { $0 }
        self.backs = backs.reversed().flatMap { $0 }
        self.sheetCount = fronts.count
    }
}
