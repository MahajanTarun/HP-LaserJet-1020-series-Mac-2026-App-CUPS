import Testing
@testable import HP1020PrinterApp

@Suite struct PageSelectionTests {
    @Test func rangeParsing() {
        #expect(PageSelection.pages(inRange: "1-3, 5", pageCount: 10) == [1, 2, 3, 5])
        #expect(PageSelection.pages(inRange: "5,1-2,2", pageCount: 10) == [1, 2, 5])
        #expect(PageSelection.pages(inRange: "2 – 4", pageCount: 10) == [2, 3, 4])
        // Ranges past the end are cut at the last page; pages past the end are dropped.
        #expect(PageSelection.pages(inRange: "4-99", pageCount: 6) == [4, 5, 6])
        #expect(PageSelection.pages(inRange: "8,9", pageCount: 6) == [])
    }

    @Test(arguments: ["", "abc", "3-1", "0", "1--2", "1-2-3", "-1", "1,,x"])
    func invalidRangesAreRejected(_ text: String) {
        #expect(PageSelection.pages(inRange: text, pageCount: 10) == nil)
    }

    @Test func pagesFromSettings() {
        var settings = PrintSettings()
        #expect(PageSelection.pages(for: settings, pageCount: 3) == [1, 2, 3])
        #expect(PageSelection.pages(for: settings, pageCount: 0) == [])

        settings.pageSelection = .fromTo
        settings.firstPage = 2
        settings.lastPage = 9
        #expect(PageSelection.pages(for: settings, pageCount: 4) == [2, 3, 4])
        settings.firstPage = 7
        #expect(PageSelection.pages(for: settings, pageCount: 4) == [])

        settings.pageSelection = .range
        settings.pageRange = "1,3-4"
        #expect(PageSelection.pages(for: settings, pageCount: 5) == [1, 3, 4])
        settings.pageRange = "nonsense"
        #expect(PageSelection.pages(for: settings, pageCount: 5) == [])
    }

    @Test func oddAndEvenPages() {
        var settings = PrintSettings()
        settings.pageSet = .odd
        #expect(PageSelection.pages(for: settings, pageCount: 5) == [1, 3, 5])
        settings.pageSet = .even
        #expect(PageSelection.pages(for: settings, pageCount: 5) == [2, 4])
        #expect(PageSelection.pages(for: settings, pageCount: 1) == [])
    }

    @Test func customSelectionWinsButKeepsOddEven() {
        var settings = PrintSettings()
        settings.pageSelection = .range
        settings.pageRange = "1"
        #expect(PageSelection.effectivePages(custom: [2, 4, 5], settings: settings, pageCount: 5) == [2, 4, 5])
        #expect(PageSelection.effectivePages(custom: nil, settings: settings, pageCount: 5) == [1])
        settings.pageSet = .odd
        #expect(PageSelection.effectivePages(custom: [2, 4, 5], settings: settings, pageCount: 5) == [5])
        // Ticks for pages that no longer exist (the document got shorter) are ignored.
        settings.pageSet = .all
        #expect(PageSelection.effectivePages(custom: [1, 7], settings: settings, pageCount: 3) == [1])
        #expect(PageSelection.effectivePages(custom: [1], settings: settings, pageCount: 0) == [])
        #expect(PageSelection.effectivePages(custom: [], settings: settings, pageCount: 3) == [])
    }

    @Test func compactRanges() {
        #expect(PageSelection.compactRange([Int]()) == "")
        #expect(PageSelection.compactRange([4]) == "4")
        #expect(PageSelection.compactRange([5, 1, 2, 3, 8, 9, 3]) == "1-3,5,8-9")
    }

    @Test func sheetCounts() {
        #expect(PageSelection.sheets(pages: 0, pagesPerSheet: 1, twoSided: false) == 0)
        #expect(PageSelection.sheets(pages: 5, pagesPerSheet: 1, twoSided: false) == 5)
        #expect(PageSelection.sheets(pages: 5, pagesPerSheet: 2, twoSided: false) == 3)
        #expect(PageSelection.sheets(pages: 5, pagesPerSheet: 1, twoSided: true) == 3)
        #expect(PageSelection.sheets(pages: 9, pagesPerSheet: 4, twoSided: true) == 2)
        #expect(PageSelection.sheets(pages: 3, pagesPerSheet: 0, twoSided: false) == 3)
    }
}

@Suite struct ManualDuplexPlanTests {
    @Test func evenPageCount() {
        let plan = ManualDuplexPlan(pages: [1, 2, 3, 4])
        #expect(plan.fronts == [1, 3])
        // The stack goes back with the last sheet on top, so backs print last-first.
        #expect(plan.backs == [4, 2])
        #expect(plan.sheetCount == 2)
    }

    @Test func oddPageCountGetsABlankBack() {
        let plan = ManualDuplexPlan(pages: [1, 2, 3, 4, 5])
        #expect(plan.fronts == [1, 3, 5])
        #expect(plan.backs == [nil, 4, 2])
        #expect(plan.sheetCount == 3)
    }

    @Test func singlePage() {
        let plan = ManualDuplexPlan(pages: [7])
        #expect(plan.fronts == [7])
        #expect(plan.backs == [nil])
    }

    @Test func emptyDocument() {
        let plan = ManualDuplexPlan(pages: [])
        #expect(plan.fronts.isEmpty && plan.backs.isEmpty && plan.sheetCount == 0)
    }

    @Test func selectedPagesKeepTheirNumbers() {
        let plan = ManualDuplexPlan(pages: [2, 5, 9])
        #expect(plan.fronts == [2, 9])
        #expect(plan.backs == [nil, 5])
    }

    @Test func twoPagesPerSide() {
        // Sides: [1,2] [3,4] [5]. Sheet 1 = [1,2]/[3,4], sheet 2 = [5,–]/[–,–].
        let plan = ManualDuplexPlan(pages: [1, 2, 3, 4, 5], pagesPerSide: 2)
        #expect(plan.fronts == [1, 2, 5, nil])
        // Backs are printed upside down, so the pages on a side swap places too.
        #expect(plan.backs == [nil, nil, 4, 3])
        #expect(plan.sheetCount == 2)
        #expect(plan.fronts.count % 2 == 0 && plan.backs.count % 2 == 0)
    }
}
