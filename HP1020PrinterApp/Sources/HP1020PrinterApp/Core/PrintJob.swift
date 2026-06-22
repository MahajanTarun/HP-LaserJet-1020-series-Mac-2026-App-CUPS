import Foundation

struct PrintJob: Identifiable, Equatable {
    let id: String
    var printerName: String
    var owner: String
    var size: String
    var submittedAt: String
    var state: String
    var title: String
}
