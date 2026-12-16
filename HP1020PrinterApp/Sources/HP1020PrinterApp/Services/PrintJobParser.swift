import Foundation

func parsePrintJobs(_ output: String) -> [PrintJob] {
    var jobs: [PrintJob] = []
    var currentIndexByJobID: [String: Int] = [:]

    for rawLine in output.split(separator: "\n", omittingEmptySubsequences: false) {
        let line = String(rawLine)
        let trimmed = line.trimmingCharacters(in: .whitespaces)
        guard !trimmed.isEmpty else { continue }

        // Job lines start at the margin; their details are indented with a tab (or spaces).
        // Treating an indented "Status: Waiting for printer…" as a job made phantom jobs.
        let isIndented = line.first.map { $0 == " " || $0 == "\t" } ?? false
        if !isIndented, let job = parseJobHeader(trimmed) {
            currentIndexByJobID[job.id] = jobs.count
            jobs.append(job)
            continue
        }

        guard let lastID = jobs.last?.id, let index = currentIndexByJobID[lastID] else { continue }
        let lower = trimmed.lowercased()

        if lower.hasPrefix("status:") {
            jobs[index].state = value(afterColonIn: trimmed)
        } else if lower.hasPrefix("alerts:") {
            jobs[index].alerts = value(afterColonIn: trimmed)
        } else if lower.hasPrefix("job-sheets:") {
            continue
        } else if lower.contains("held") || lower.contains("paused") {
            jobs[index].state = trimmed
        } else if lower.hasPrefix("file") || lower.hasPrefix("document") {
            jobs[index].title = value(afterColonIn: trimmed)
        }
    }

    return jobs
}

private func parseJobHeader(_ line: String) -> PrintJob? {
    let parts = line.split(separator: " ", omittingEmptySubsequences: true).map(String.init)
    guard parts.count >= 4 else { return nil }

    let jobID = parts[0]
    // A job ID is "<queue>-<number>"; anything else (an lpstat message) is not a job.
    guard let number = jobID.split(separator: "-").last, Int(number) != nil, jobID.contains("-") else { return nil }
    let printerName = jobID.split(separator: "-").dropLast().joined(separator: "-")
    let owner = parts[1]
    let size = parts[2]
    let submittedAt = parts.dropFirst(3).joined(separator: " ")

    return PrintJob(
        id: jobID,
        printerName: printerName.isEmpty ? jobID : printerName,
        owner: owner,
        size: size,
        submittedAt: submittedAt,
        state: "Queued",
        title: jobID
    )
}

private func value(afterColonIn line: String) -> String {
    guard let colon = line.firstIndex(of: ":") else { return line }
    return String(line[line.index(after: colon)...]).trimmingCharacters(in: .whitespaces)
}
