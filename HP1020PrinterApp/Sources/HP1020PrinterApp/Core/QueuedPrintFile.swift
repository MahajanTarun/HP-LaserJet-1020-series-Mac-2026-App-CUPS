import Foundation

struct QueuedPrintFile: Identifiable, Equatable {
    let id = UUID()
    let url: URL
    var isPaused = false
    var isSubmitting = false

    init(url: URL, isPaused: Bool = false, isSubmitting: Bool = false) {
        self.url = url
        self.isPaused = isPaused
        self.isSubmitting = isSubmitting
    }

    var fileName: String {
        url.lastPathComponent
    }

    var filePath: String {
        url.path
    }

    var isPrintable: Bool {
        !isPaused && !isSubmitting
    }

    var stateTitle: String {
        if isSubmitting { return "Submitting..." }
        return isPaused ? "Paused" : "Ready"
    }
}
