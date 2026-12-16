import Foundation

struct PrintJob: Identifiable, Equatable {
    let id: String
    var printerName: String
    var owner: String
    var size: String
    var submittedAt: String
    var state: String
    var title: String
    var alerts = ""

    /// A job older than this is treated as left over: it was probably sent while the
    /// printer was off and forgotten, and printing it now would surprise the user.
    static let staleAge: TimeInterval = 2 * 60 * 60

    var isHeld: Bool {
        let text = (state + " " + alerts).lowercased()
        return text.contains("held") || text.contains("hold")
    }

    var sizeTitle: String {
        guard let bytes = Int64(size) else { return size }
        return ByteCountFormatter.string(fromByteCount: bytes, countStyle: .file)
    }

    /// When the job was submitted. `lpstat` runs with `LC_ALL=C`, so the date is in the
    /// C locale format, for example "Thu Nov 26 12:55:21 2026".
    var submittedDate: Date? {
        Self.lpstatDateFormatter.date(from: submittedAt)
    }

    func age(at now: Date = Date()) -> TimeInterval? {
        submittedDate.map { now.timeIntervalSince($0) }
    }

    func isStale(at now: Date = Date()) -> Bool {
        (age(at: now) ?? 0) > Self.staleAge
    }

    /// "Nov 26, 12:55" style date for showing how old a job is.
    var submittedTitle: String {
        guard let date = submittedDate else { return submittedAt }
        return date.formatted(.dateTime.month(.abbreviated).day().hour().minute())
    }

    private static let lpstatDateFormatter: DateFormatter = {
        let formatter = DateFormatter()
        formatter.locale = Locale(identifier: "en_US_POSIX")
        formatter.dateFormat = "EEE MMM d HH:mm:ss yyyy"
        return formatter
    }()
}
