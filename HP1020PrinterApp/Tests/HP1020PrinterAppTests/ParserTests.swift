import Foundation
import Testing
@testable import HP1020PrinterApp

@Suite struct ParserTests {
    static let lpstat = """
    HP_LaserJet_1020-69     tarunmahajan    155648   Thu Nov 26 12:55:21 2026
    \tStatus: Waiting for printer to become available.
    \tAlerts: job-hold-until-specified
    \tqueued for HP_LaserJet_1020
    HP_LaserJet_1020-70     2312DRA50I      558080   Thu Dec 3 19:57:45 2026
    \tAlerts: job-printing
    """

    @Test func parsesJobs() throws {
        let jobs = parsePrintJobs(Self.lpstat)
        #expect(jobs.map(\.id) == ["HP_LaserJet_1020-69", "HP_LaserJet_1020-70"])
        #expect(jobs[0].printerName == "HP_LaserJet_1020")
        #expect(jobs[0].isHeld)
        #expect(!jobs[1].isHeld)
        #expect(jobs[1].owner == "2312DRA50I")
        let date = try #require(jobs[0].submittedDate)
        let parts = Calendar.current.dateComponents([.year, .month, .day, .hour, .minute], from: date)
        #expect(parts.year == 2026 && parts.month == 11 && parts.day == 26 && parts.hour == 12 && parts.minute == 55)
        #expect(jobs[1].submittedDate != nil)
    }

    @Test func staleJobs() throws {
        let job = try #require(parsePrintJobs(Self.lpstat).first)
        let date = try #require(job.submittedDate)
        #expect(!job.isStale(at: date.addingTimeInterval(60)))
        #expect(job.isStale(at: date.addingTimeInterval(PrintJob.staleAge + 1)))
    }

    @Test func unreadableDateIsNeverStale() {
        let job = PrintJob(id: "Q-1", printerName: "Q", owner: "me", size: "1", submittedAt: "sometime", state: "", title: "x")
        #expect(job.submittedDate == nil)
        #expect(!job.isStale())
        #expect(job.submittedTitle == "sometime")
    }

    @Test func spaceIndentedDetailsToo() {
        let output = "Q-5   me   10   Thu Dec 3 19:57:45 2026\n    Status: Waiting for printer to become available.\n"
        let jobs = parsePrintJobs(output)
        #expect(jobs.count == 1)
        #expect(jobs.first?.state == "Waiting for printer to become available.")
    }

    @Test func emptyAndJunkOutput() {
        #expect(parsePrintJobs("").isEmpty)
        #expect(parsePrintJobs("lpstat: No destinations added.").isEmpty)
    }

    @Test func lpOutput() {
        #expect(lpJobID(fromOutput: "request id is HP_LaserJet_1020-77 (1 file(s))\n") == "HP_LaserJet_1020-77")
        #expect(lpJobID(fromOutput: "lp: The printer or class does not exist.") == nil)
    }

    @Test func jobOutcomes() {
        #expect(parseJobOutcome("  job-state (enum) = canceled\n") == .canceled)
        #expect(parseJobOutcome("job-state (enum) = completed") == .completed)
        #expect(parseJobOutcome("job-state (enum) = aborted") == .aborted)
        #expect(parseJobOutcome("garbage") == .unknown)
    }
}
