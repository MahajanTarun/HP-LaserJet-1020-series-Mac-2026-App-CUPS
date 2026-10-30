import SwiftUI
import UniformTypeIdentifiers

struct DropPrintZone: View {
    @EnvironmentObject private var manager: PrinterManager
    @Binding var isImporterPresented: Bool

    var body: some View {
        HStack(spacing: 14) {
            ZStack {
                Circle()
                    .fill(Color(nsColor: .controlAccentColor).opacity(0.14))
                Image(systemName: "doc.badge.plus")
                    .font(.system(size: 26, weight: .medium))
                    .symbolRenderingMode(.hierarchical)
                    .foregroundStyle(Color.accentColor)
            }
            .frame(width: 54, height: 54)

            VStack(alignment: .leading, spacing: 4) {
                Text("Add Documents")
                    .font(.headline)
                Text("Drop PDF, image, or text files here, or choose files from Finder.")
                    .font(.callout)
                    .foregroundStyle(.secondary)
            }

            Spacer()

            Button {
                isImporterPresented = true
            } label: {
                Label("Add Files...", systemImage: "folder")
            }
            .controlSize(.large)
        }
        .padding(18)
        .frame(maxWidth: .infinity)
        .background(
            RoundedRectangle(cornerRadius: 12, style: .continuous)
                .fill(manager.isDropTargeted ? Color.accentColor.opacity(0.10) : Color(nsColor: .controlBackgroundColor).opacity(0.72))
        )
        .overlay(
            RoundedRectangle(cornerRadius: 12, style: .continuous)
                .strokeBorder(manager.isDropTargeted ? Color.accentColor.opacity(0.75) : Color(nsColor: .separatorColor).opacity(0.65), style: StrokeStyle(lineWidth: 1, dash: manager.isDropTargeted ? [] : [6, 5]))
        )
        .onDrop(of: [UTType.fileURL.identifier], isTargeted: $manager.isDropTargeted) { providers in
            loadDroppedFiles(providers)
            return true
        }
    }

    private func loadDroppedFiles(_ providers: [NSItemProvider]) {
        var urls: [URL] = []
        let group = DispatchGroup()

        for provider in providers {
            group.enter()
            provider.loadItem(forTypeIdentifier: UTType.fileURL.identifier, options: nil) { item, _ in
                defer { group.leave() }
                if let data = item as? Data,
                   let string = String(data: data, encoding: .utf8),
                   let url = URL(string: string) {
                    urls.append(url)
                } else if let url = item as? URL {
                    urls.append(url)
                }
            }
        }

        group.notify(queue: .main) {
            manager.printFiles(urls)
        }
    }
}
