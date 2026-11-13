import SwiftUI
import UniformTypeIdentifiers

struct DropPrintZone: View {
    @EnvironmentObject private var manager: PrinterManager
    @Binding var isImporterPresented: Bool
    /// Shows a slimmer banner once documents have been added.
    var isCompact: Bool

    var body: some View {
        HStack(spacing: 14) {
            ZStack {
                Circle()
                    .fill(Color(nsColor: .controlAccentColor).opacity(0.14))
                Image(systemName: manager.isDropTargeted ? "arrow.down.doc.fill" : "doc.badge.plus")
                    .font(.system(size: isCompact ? 18 : 26, weight: .medium))
                    .symbolRenderingMode(.hierarchical)
                    .foregroundStyle(Color.accentColor)
            }
            .frame(width: isCompact ? 36 : 54, height: isCompact ? 36 : 54)

            VStack(alignment: .leading, spacing: 4) {
                Text(manager.isDropTargeted ? "Release to add" : (isCompact ? "Drop more documents here" : "Add documents to print"))
                    .font(.headline)
                if !isCompact {
                    Text("Drag files or folders anywhere in this window. PDF, images, text, Word, RTF and HTML are supported.")
                        .font(.callout)
                        .foregroundStyle(.secondary)
                        .fixedSize(horizontal: false, vertical: true)
                }
            }

            Spacer()

            Button {
                isImporterPresented = true
            } label: {
                Label("Choose Files…", systemImage: "folder")
            }
            .controlSize(isCompact ? .regular : .large)
        }
        .padding(isCompact ? 12 : 18)
        .frame(maxWidth: .infinity)
        .background(
            RoundedRectangle(cornerRadius: 12, style: .continuous)
                .fill(manager.isDropTargeted ? Color.accentColor.opacity(0.10) : Color(nsColor: .controlBackgroundColor).opacity(0.72))
        )
        .overlay(
            RoundedRectangle(cornerRadius: 12, style: .continuous)
                .strokeBorder(
                    manager.isDropTargeted ? Color.accentColor.opacity(0.75) : Color(nsColor: .separatorColor).opacity(0.65),
                    style: StrokeStyle(lineWidth: manager.isDropTargeted ? 2 : 1, dash: manager.isDropTargeted ? [] : [6, 5])
                )
        )
        .animation(.easeOut(duration: 0.15), value: manager.isDropTargeted)
    }
}

enum DroppedFileLoader {
    /// Resolves dropped item providers to file URLs and delivers them on the main thread,
    /// preserving the order in which they were dropped.
    static func load(_ providers: [NSItemProvider], completion: @escaping ([URL]) -> Void) {
        var results = [URL?](repeating: nil, count: providers.count)
        let lock = NSLock()
        let group = DispatchGroup()

        for (index, provider) in providers.enumerated() {
            group.enter()
            _ = provider.loadObject(ofClass: URL.self) { url, _ in
                if let url, url.isFileURL {
                    lock.lock()
                    results[index] = url
                    lock.unlock()
                }
                group.leave()
            }
        }

        group.notify(queue: .main) {
            completion(results.compactMap { $0 })
        }
    }
}
