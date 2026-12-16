import Foundation
import Testing
@testable import HP1020PrinterApp

/// Drives the app's real print flow into a throwaway CUPS queue whose output goes to a
/// local socket that saves it to files — nothing reaches paper.
///
/// Opt-in: set HP1020_TEST_QUEUE (queue name) and HP1020_TEST_SINK (folder the socket
/// writes job files to). `Scripts/e2e_test.sh` sets both up and tears them down.
@MainActor
@Suite(.enabled(if: EndToEndConfig.isConfigured), .serialized)
struct EndToEndTests {
    @Test func customPageSelection() async throws {
        let manager = try await EndToEnd.manager()
        var doc = QueuedPrintFile(url: Fixtures.pdf(pages: 5))
        doc.selectedPages = [2, 4]
        let pages = try await EndToEnd.print([doc], with: manager)
        #expect(pages == [2])
    }

    @Test func globalRangeAcrossDocuments() async throws {
        let manager = try await EndToEnd.manager()
        manager.printSettings.pageSelection = .range
        manager.printSettings.pageRange = "2-3"
        let files = [QueuedPrintFile(url: Fixtures.pdf(pages: 5)), QueuedPrintFile(url: Fixtures.pdf(pages: 2))]
        // One job; document 2 has only page 2 of the range.
        #expect(try await EndToEnd.print(files, with: manager) == [3])
    }

    @Test func oddPagesOfWholeDocument() async throws {
        let manager = try await EndToEnd.manager()
        manager.printSettings.pageSet = .odd
        #expect(try await EndToEnd.print([QueuedPrintFile(url: Fixtures.pdf(pages: 5))], with: manager) == [3])
    }

    @Test func fillPaper() async throws {
        let manager = try await EndToEnd.manager()
        manager.printSettings.scaling = .fill
        let doc = QueuedPrintFile(url: Fixtures.pdf(pages: 2, size: CGSize(width: 300, height: 300)))
        #expect(try await EndToEnd.print([doc], with: manager) == [2])
    }

    @Test func pictureAndTextTogether() async throws {
        let manager = try await EndToEnd.manager()
        let files = [QueuedPrintFile(url: Fixtures.png()), QueuedPrintFile(url: Fixtures.text("one\ntwo\n"))]
        // The picture goes in the "pages picked" job, the text file in a CUPS job of its own.
        let jobs = try await EndToEnd.print(files, with: manager)
        #expect(jobs.count == 2)
        #expect(jobs.allSatisfy { $0 >= 1 })
    }

    @Test func twoSidedPrintsBothPasses() async throws {
        let manager = try await EndToEnd.manager()
        manager.printSettings.twoSidedManual = true
        #expect(try await EndToEnd.print([QueuedPrintFile(url: Fixtures.pdf(pages: 5))], with: manager) == [3])
        let pass = try #require(manager.pendingSecondPass)
        #expect(pass.sheets == 3)

        let before = EndToEnd.jobFiles()
        manager.printSecondPass()
        try await EndToEnd.waitUntil { manager.processingMessage == nil && manager.pendingSecondPass == nil }
        #expect(manager.alert == nil)
        #expect(try await EndToEnd.newJobPageCounts(since: before, expected: 1) == [3])
    }

    @Test func skippingSideTwo() async throws {
        let manager = try await EndToEnd.manager()
        manager.printSettings.twoSidedManual = true
        _ = try await EndToEnd.print([QueuedPrintFile(url: Fixtures.pdf(pages: 2))], with: manager)
        let pass = try #require(manager.pendingSecondPass)
        manager.cancelSecondPass()
        #expect(manager.pendingSecondPass == nil)
        #expect(!FileManager.default.fileExists(atPath: pass.url.path))
    }

    // MARK: Failures — no job may be sent

    @Test func nothingSelectedSendsNothing() async throws {
        let manager = try await EndToEnd.manager()
        var doc = QueuedPrintFile(url: Fixtures.pdf(pages: 3))
        doc.selectedPages = []
        try await EndToEnd.expectRefusal([doc], with: manager, title: "Can't print yet")
    }

    @Test func missingFileSendsNothing() async throws {
        let manager = try await EndToEnd.manager()
        let url = Fixtures.pdf(pages: 1)
        let doc = QueuedPrintFile(url: url)
        try FileManager.default.removeItem(at: url)
        try await EndToEnd.expectRefusal([doc], with: manager, title: "Document not found")
    }

    @Test func invalidRangeSendsNothing() async throws {
        let manager = try await EndToEnd.manager()
        manager.printSettings.pageSelection = .range
        manager.printSettings.pageRange = "5-1"
        try await EndToEnd.expectRefusal([QueuedPrintFile(url: Fixtures.pdf(pages: 3))], with: manager, title: "Check the page range")
    }

    @Test func twoSidedTextIsRefused() async throws {
        let manager = try await EndToEnd.manager()
        manager.printSettings.twoSidedManual = true
        try await EndToEnd.expectRefusal([QueuedPrintFile(url: Fixtures.text())], with: manager, title: "Can't print yet")
    }

    @Test func vanishedQueueReportsTheError() async throws {
        let manager = try await EndToEnd.manager()
        var ghost = try #require(manager.printers.first { $0.name == EndToEnd.queue })
        ghost = PrinterInfo(id: "Claude_Missing_Queue", name: "Claude_Missing_Queue", displayName: "Gone", status: "Idle",
                            isEnabled: true, isConnected: true, isShared: false, deviceURI: "socket://127.0.0.1:1", isManagedHP1020: false)
        manager.printers.append(ghost)
        manager.printSettings.printerID = ghost.id
        let doc = QueuedPrintFile(url: Fixtures.pdf(pages: 1))
        manager.queuedPrintFiles = [doc]
        manager.printQueuedFiles()
        try await EndToEnd.waitUntil { manager.processingMessage == nil && (manager.alert != nil || manager.queuedPrintFiles.isEmpty) }
        #expect(manager.alert?.title == "Couldn't print")
        // The document stays in the list, ready to try again.
        #expect(manager.queuedPrintFiles.count == 1)
        #expect(manager.queuedPrintFiles.first?.isSubmitting == false)
    }
}

enum EndToEndConfig {
    static var isConfigured: Bool {
        let environment = ProcessInfo.processInfo.environment
        return environment["HP1020_TEST_QUEUE"] != nil && environment["HP1020_TEST_SINK"] != nil
    }
}

@MainActor
enum EndToEnd {
    static let environment = ProcessInfo.processInfo.environment
    static var queue: String { environment["HP1020_TEST_QUEUE"] ?? "" }
    static var sink: URL { URL(fileURLWithPath: environment["HP1020_TEST_SINK"] ?? "/nonexistent") }

    struct Refused: Error {}

    static func manager() async throws -> PrinterManager {
        // Never the real printer.
        guard queue != managedQueueName, !queue.isEmpty else { throw Refused() }
        let manager = PrinterManager()
        manager.printSettings = PrintSettings()
        await manager.loadPrinters()
        let printer = try #require(manager.printers.first { $0.name == queue })
        guard !printer.isManagedHP1020, printer.deviceURI?.hasPrefix("socket://127.0.0.1") == true else { throw Refused() }
        manager.printSettings.printerID = printer.id
        manager.printSettings.paperSize = .a4
        return manager
    }

    static func jobFiles() -> Set<String> {
        Set((try? FileManager.default.contentsOfDirectory(atPath: sink.path)) ?? [])
    }

    /// Prints and returns the page count of each job that came out, in order.
    static func print(_ files: [QueuedPrintFile], with manager: PrinterManager) async throws -> [Int] {
        let before = jobFiles()
        manager.queuedPrintFiles = files
        manager.printQueuedFiles()
        do {
            try await waitUntil { manager.processingMessage == nil && (manager.alert != nil || manager.queuedPrintFiles.isEmpty) }
        } catch {
            Issue.record("Timed out: processing=\(manager.processingMessage ?? "nil") message=\(manager.message) files=\(manager.queuedPrintFiles.map(\.stateTitle))")
            throw error
        }
        if let alert = manager.alert { Issue.record("Unexpected alert: \(alert.title) — \(alert.message)") }
        let expectedJobs = Set(files.map { $0.canSelectPages }).count
        return try await newJobPageCounts(since: before, expected: expectedJobs)
    }

    static func expectRefusal(_ files: [QueuedPrintFile], with manager: PrinterManager, title: String) async throws {
        let before = jobFiles()
        manager.queuedPrintFiles = files
        manager.printQueuedFiles()
        try await waitUntil { manager.alert != nil }
        #expect(manager.alert?.title == title)
        #expect(manager.queuedPrintFiles.count == files.count)
        try await Task.sleep(nanoseconds: 3_000_000_000)
        #expect(jobFiles() == before, "A refused print must not reach the printer")
    }

    /// Waits for `expected` new job files and returns their page counts.
    static func newJobPageCounts(since before: Set<String>, expected: Int) async throws -> [Int] {
        var names: [String] = []
        for _ in 0..<120 {
            names = jobFiles().subtracting(before).sorted()
            if names.count >= expected { break }
            try await Task.sleep(nanoseconds: 250_000_000)
        }
        // Let the last file finish writing.
        try await Task.sleep(nanoseconds: 1_000_000_000)
        return names.map { name in
            let data = (try? Data(contentsOf: sink.appendingPathComponent(name))) ?? Data()
            let text = String(decoding: data, as: UTF8.self)
            return text.components(separatedBy: "\n%%Page:").count - 1
        }
    }

    static func waitUntil(timeout: TimeInterval = 30, _ condition: () -> Bool) async throws {
        let deadline = Date().addingTimeInterval(timeout)
        while !condition() {
            guard Date() < deadline else { throw Refused() }
            try await Task.sleep(nanoseconds: 100_000_000)
        }
    }
}
