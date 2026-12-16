import Foundation
import Testing
@testable import HP1020PrinterApp

@Suite struct PageThumbnailRendererTests {
    private func request(_ url: URL, page: Int = 1, paper: PrintPaperSize = .a4, orientation: PrintOrientation = .automatic, scaling: PrintScaling = .fit) -> PageThumbnailRenderer.Request {
        .init(url: url, page: page, paper: paper, orientation: orientation, scaling: scaling, pixelWidth: 200, modified: nil)
    }

    @Test func portraitPageOnA4() throws {
        let image = try #require(PageThumbnailRenderer.render(request(Fixtures.pdf(pages: 1))))
        #expect(abs(image.size.height / image.size.width - 842.0 / 595.0) < 0.01)
    }

    @Test func landscapePageTurnsTheSheetOnAutomatic() throws {
        let url = Fixtures.pdf(pages: 1, size: CGSize(width: 842, height: 595))
        let auto = try #require(PageThumbnailRenderer.render(request(url)))
        #expect(auto.size.width > auto.size.height)
        let portrait = try #require(PageThumbnailRenderer.render(request(url, orientation: .portrait)))
        #expect(portrait.size.height > portrait.size.width)
    }

    @Test func forcedLandscape() throws {
        let image = try #require(PageThumbnailRenderer.render(request(Fixtures.pdf(pages: 1), orientation: .landscape)))
        #expect(image.size.width > image.size.height)
    }

    @Test func letterPaper() throws {
        let image = try #require(PageThumbnailRenderer.render(request(Fixtures.pdf(pages: 1), paper: .letter)))
        #expect(abs(image.size.height / image.size.width - 792.0 / 612.0) < 0.01)
    }

    @Test(arguments: PrintScaling.allCases)
    func everyScalingRenders(_ scaling: PrintScaling) {
        #expect(PageThumbnailRenderer.render(request(Fixtures.pdf(pages: 1), scaling: scaling)) != nil)
    }

    @Test func pictures() {
        #expect(PageThumbnailRenderer.render(request(Fixtures.png())) != nil)
        #expect(PageThumbnailRenderer.render(request(Fixtures.png(), page: 2)) == nil)
        #expect(PageThumbnailRenderer.pageCount(of: Fixtures.png()) == 1)
    }

    @Test func secondRenderComesFromTheCache() throws {
        let req = request(Fixtures.pdf(pages: 2), page: 2)
        let first = try #require(PageThumbnailRenderer.render(req))
        #expect(PageThumbnailRenderer.cachedImage(for: req) === first)
    }

    // MARK: Failures

    @Test func failuresGiveNoImage() {
        #expect(PageThumbnailRenderer.render(request(Fixtures.garbage())) == nil)
        #expect(PageThumbnailRenderer.render(request(Fixtures.lockedPDF())) == nil)
        #expect(PageThumbnailRenderer.render(request(Fixtures.url("missing.pdf"))) == nil)
        #expect(PageThumbnailRenderer.render(request(Fixtures.pdf(pages: 2), page: 3)) == nil)
        #expect(PageThumbnailRenderer.render(request(Fixtures.pdf(pages: 2), page: 0)) == nil)
        #expect(PageThumbnailRenderer.pageCount(of: Fixtures.garbage()) == nil)
        #expect(PageThumbnailRenderer.pageCount(of: Fixtures.lockedPDF()) == nil)
    }

    @Test func manyPagesInParallel() async {
        let url = Fixtures.pdf(pages: 40)
        let rendered = await withTaskGroup(of: Bool.self) { group in
            for page in 1...40 {
                group.addTask { PageThumbnailRenderer.render(self.request(url, page: page)) != nil }
            }
            var count = 0
            for await ok in group where ok { count += 1 }
            return count
        }
        #expect(rendered == 40)
    }
}
