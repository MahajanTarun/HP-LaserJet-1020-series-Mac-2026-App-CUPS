import Foundation
import Testing
@testable import HP1020PrinterApp

@MainActor
@Suite struct QueueCheckTests {
    let manager = PrinterManager()
    let now = Date()

    private func job(_ number: Int, queue: String = managedQueueName, age: TimeInterval = 60, held: Bool = false) -> PrintJob {
        let formatter = DateFormatter()
        formatter.locale = Locale(identifier: "en_US_POSIX")
        formatter.dateFormat = "EEE MMM d HH:mm:ss yyyy"
        return PrintJob(id: "\(queue)-\(number)", printerName: queue, owner: "me", size: "1024",
                        submittedAt: formatter.string(from: now.addingTimeInterval(-age)),
                        state: held ? "Held" : "Queued", title: "doc \(number)")
    }

    @Test func emptyQueue() {
        manager.jobs = []
        let summary = manager.queueSummary(at: now)
        #expect(summary.hasPrefix("Checked "))
        #expect(summary.hasSuffix("nothing is waiting to print."))
    }

    @Test func waitingHeldAndOldDocuments() {
        manager.jobs = [job(1), job(2, age: PrintJob.staleAge + 60, held: true)]
        let summary = manager.queueSummary(at: now)
        #expect(summary.contains("2 documents are waiting (1 on hold, 1 old)"))
    }

    @Test func singleDocument() {
        manager.jobs = [job(7)]
        #expect(manager.queueSummary(at: now).contains("1 document is waiting."))
    }

    @Test func liveQueueReadSucceeds() async {
        // Reads the real macOS queue (read-only); it must answer.
        let ok = await manager.loadJobs()
        #expect(ok)
        if case .succeeded = manager.queueCheck {} else { Issue.record("Expected a successful queue check") }
    }
}
