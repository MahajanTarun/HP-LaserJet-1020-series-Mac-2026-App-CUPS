import Foundation

/// How CUPS says a job ended. "Completed" only means every byte reached the printer —
/// the HP 1020 can still be holding the page while it waits for paper.
enum JobOutcome: Equatable {
    case completed
    case canceled
    case aborted
    case unknown
}

/// Small CUPS helpers that `lpstat` has no equivalent for.
enum CUPSQueries {
    static let statusCheckTitle = "HP1020 status check"

    private static let supportDirectory: URL = {
        FileManager.default.temporaryDirectory.appendingPathComponent("HP1020Printer-Support", isDirectory: true)
    }()

    private static func supportFile(_ name: String, contents: String) throws -> String {
        try FileManager.default.createDirectory(at: supportDirectory, withIntermediateDirectories: true)
        let url = supportDirectory.appendingPathComponent(name)
        if (try? String(contentsOf: url, encoding: .utf8)) != contents {
            try contents.write(to: url, atomically: true, encoding: .utf8)
        }
        return url.path
    }

    /// The final state of a job that has left the active queue.
    static func outcome(ofJob jobID: String) async -> JobOutcome {
        // "HP_LaserJet_1020-34" → 34
        guard let number = jobID.split(separator: "-").last.flatMap({ Int($0) }),
              let test = try? supportFile("job-state.test", contents: """
              {
              OPERATION Get-Job-Attributes
              GROUP operation-attributes-tag
              ATTR charset attributes-charset utf-8
              ATTR language attributes-natural-language en
              ATTR uri job-uri $uri
              ATTR keyword requested-attributes job-state
              }

              """),
              let result = try? await CommandRunner.run("/usr/bin/ipptool -tv ipp://localhost/jobs/\(number) \(CommandRunner.shellQuote(test))")
        else { return .unknown }

        return parseJobOutcome(result.output)
    }

    /// Asks the HP driver to read the printer's real state (paper, jam, cover) and publish
    /// it as `printer-state-reasons`. This is the same query macOS sends for supply levels;
    /// it prints nothing. Returns the CUPS job ID of the query.
    static func submitStatusCheck(queue: String) async -> String? {
        guard let command = try? supportFile("status.cmd", contents: "#CUPS-COMMAND\nReportStatus\n"),
              let result = try? await CommandRunner.run(
                "/usr/bin/lp -d \(CommandRunner.shellQuote(queue)) -t \(CommandRunner.shellQuote(statusCheckTitle)) -o document-format=application/vnd.cups-command \(CommandRunner.shellQuote(command))"
              ),
              result.status == 0
        else { return nil }
        return lpJobID(fromOutput: result.output)
    }
}

func parseJobOutcome(_ ipptoolOutput: String) -> JobOutcome {
    for line in ipptoolOutput.split(separator: "\n") {
        let trimmed = line.trimmingCharacters(in: .whitespaces)
        guard trimmed.hasPrefix("job-state (enum) = ") else { continue }
        switch trimmed.dropFirst("job-state (enum) = ".count) {
        case "completed": return .completed
        case "canceled": return .canceled
        case "aborted": return .aborted
        default: return .unknown
        }
    }
    return .unknown
}

/// "request id is HP_LaserJet_1020-34 (2 file(s))" → "HP_LaserJet_1020-34"
func lpJobID(fromOutput output: String) -> String? {
    guard let range = output.range(of: "request id is ") else { return nil }
    return output[range.upperBound...].split(whereSeparator: { $0 == " " || $0 == "\n" }).first.map(String.init)
}
