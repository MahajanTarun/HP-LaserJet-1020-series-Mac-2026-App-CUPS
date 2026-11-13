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

    var isHeld: Bool {
        let text = (state + " " + alerts).lowercased()
        return text.contains("held") || text.contains("hold")
    }

    var sizeTitle: String {
        guard let bytes = Int64(size) else { return size }
        return ByteCountFormatter.string(fromByteCount: bytes, countStyle: .file)
    }
}
