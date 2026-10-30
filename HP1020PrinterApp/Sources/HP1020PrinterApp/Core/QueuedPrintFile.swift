import Foundation
import UniformTypeIdentifiers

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

    var kindTitle: String {
        guard let type = UTType(filenameExtension: url.pathExtension) else {
            return url.pathExtension.isEmpty ? "Document" : url.pathExtension.uppercased()
        }
        return type.localizedDescription ?? "Document"
    }

    var sizeTitle: String {
        guard let values = try? url.resourceValues(forKeys: [.fileSizeKey]),
              let size = values.fileSize else {
            return "—"
        }
        return ByteCountFormatter.string(fromByteCount: Int64(size), countStyle: .file)
    }

    var isSupported: Bool {
        let supportedExtensions: Set<String> = ["pdf", "png", "jpg", "jpeg", "tif", "tiff", "gif", "txt"]
        return supportedExtensions.contains(url.pathExtension.lowercased())
    }

    var isPrintable: Bool {
        isSupported && !isPaused && !isSubmitting
    }

    var stateTitle: String {
        if !isSupported { return "Convert to PDF or an image before printing" }
        if isSubmitting { return "Submitting..." }
        return isPaused ? "Paused" : "Ready"
    }
}
