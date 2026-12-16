import SwiftUI

/// The column of page previews, like the left side of the macOS print dialog: every page
/// of every document as it will land on the paper, with a tick to include or skip it.
struct PagePreviewColumn: View {
    @EnvironmentObject private var manager: PrinterManager

    private var files: [QueuedPrintFile] {
        manager.queuedPrintFiles.filter { $0.isIncluded && !$0.hasProblem }
    }

    var body: some View {
        VStack(spacing: 0) {
            header
            Divider()
            if files.isEmpty {
                emptyState("No documents to preview", systemImage: "doc.on.doc")
            } else {
                ScrollView {
                    LazyVStack(alignment: .center, spacing: 18, pinnedViews: [.sectionHeaders]) {
                        ForEach(files) { file in
                            Section {
                                DocumentPages(file: file)
                            } header: {
                                if files.count > 1 || file.selectedPages != nil {
                                    DocumentPagesHeader(file: file)
                                }
                            }
                        }
                    }
                    .padding(.vertical, 14)
                    .padding(.horizontal, 12)
                }
            }
        }
        .background(Color(nsColor: .underPageBackgroundColor).opacity(0.55))
    }

    private var header: some View {
        HStack(spacing: 6) {
            Text("Pages")
                .font(.headline)
            Spacer()
            Text(selectionSummary)
                .font(.caption)
                .foregroundStyle(.secondary)
                .lineLimit(1)
        }
        .padding(.horizontal, 14)
        .padding(.vertical, 11)
    }

    private var selectionSummary: String {
        let selectable = files.filter(\.canSelectPages)
        guard !selectable.isEmpty else { return "" }
        let total = selectable.compactMap(\.pageCount).reduce(0, +)
        let chosen = selectable.map { manager.effectivePages(for: $0).count }.reduce(0, +)
        return chosen == total ? "\(total) page\(total == 1 ? "" : "s")" : "\(chosen) of \(total) selected"
    }

    private func emptyState(_ title: String, systemImage: String) -> some View {
        VStack(spacing: 8) {
            Image(systemName: systemImage)
                .font(.system(size: 26))
                .foregroundStyle(.tertiary)
            Text(title)
                .font(.callout)
                .foregroundStyle(.secondary)
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity)
    }
}

private struct DocumentPagesHeader: View {
    @EnvironmentObject private var manager: PrinterManager
    let file: QueuedPrintFile

    var body: some View {
        HStack(spacing: 6) {
            Text(file.fileName)
                .font(.caption.weight(.semibold))
                .lineLimit(1)
                .truncationMode(.middle)
            Spacer(minLength: 4)
            if file.canSelectPages {
                Menu {
                    Button("Select All Pages") { manager.selectAllPages(in: file) }
                    Button("Select No Pages") { manager.selectNoPages(in: file) }
                    Divider()
                    Button("Use Pages Setting") { manager.resetPageSelection(in: file) }
                        .disabled(file.selectedPages == nil)
                } label: {
                    Image(systemName: "ellipsis.circle")
                }
                .menuStyle(.borderlessButton)
                .menuIndicator(.hidden)
                .fixedSize()
                .accessibilityLabel("Page selection for \(file.fileName)")
            }
        }
        .padding(.horizontal, 8)
        .padding(.vertical, 5)
        .background(.regularMaterial, in: RoundedRectangle(cornerRadius: 7, style: .continuous))
    }
}

private struct PageID: Hashable, Identifiable {
    let file: UUID
    let page: Int
    var id: Self { self }
}

private struct DocumentPages: View {
    @EnvironmentObject private var manager: PrinterManager
    let file: QueuedPrintFile

    var body: some View {
        if let pageCount = file.pageCount, file.canSelectPages, let url = file.printURL {
            let selected = Set(manager.effectivePages(for: file))
            // IDs must be unique across documents: the lazy stack reuses views by ID, and
            // plain page numbers made one document's pages show up in another's section.
            ForEach((1...pageCount).map { PageID(file: file.id, page: $0) }) { pageID in
                let page = pageID.page
                PageThumbnail(
                    file: file,
                    url: url,
                    page: page,
                    pageCount: pageCount,
                    isSelected: selected.contains(page),
                    isAllowedByPageSet: PageSelection.applying(manager.printSettings.pageSet, to: [page]) == [page]
                )
            }
        } else {
            VStack(spacing: 6) {
                Image(nsImage: NSWorkspace.shared.icon(forFile: file.filePath))
                    .resizable()
                    .frame(width: 48, height: 48)
                Text(file.conversion == .converting ? "Preparing preview…" : "No page preview for this format")
                    .font(.caption)
                    .foregroundStyle(.secondary)
                    .multilineTextAlignment(.center)
                if file.pageCount == nil, file.printURL?.pathExtension.lowercased() == "pdf" {
                    Text("The PDF may be password-protected or damaged. It is sent to the printer as it is.")
                        .font(.caption2)
                        .foregroundStyle(.secondary)
                        .multilineTextAlignment(.center)
                }
            }
            .padding(.vertical, 14)
            .frame(maxWidth: .infinity)
        }
    }
}

/// NSImage is only marked Sendable from macOS 14; a finished image is never mutated.
private struct RenderedImage: @unchecked Sendable {
    let image: NSImage?
}

/// Loads one rendered page off the main thread.
@MainActor
private final class ThumbnailLoader: ObservableObject {
    @Published var image: NSImage?
    @Published var failed = false
    private var request: PageThumbnailRenderer.Request?
    private var task: Task<Void, Never>?

    func load(_ request: PageThumbnailRenderer.Request) {
        guard request != self.request else { return }
        self.request = request
        task?.cancel()
        if let cached = PageThumbnailRenderer.cachedImage(for: request) {
            image = cached
            failed = false
            return
        }
        task = Task { [weak self] in
            let rendered = await Task.detached(priority: .utility) {
                RenderedImage(image: PageThumbnailRenderer.render(request))
            }.value.image
            guard !Task.isCancelled, let self, self.request == request else { return }
            self.image = rendered
            self.failed = rendered == nil
        }
    }
}

private struct PageThumbnail: View {
    @EnvironmentObject private var manager: PrinterManager
    @StateObject private var loader = ThumbnailLoader()
    let file: QueuedPrintFile
    let url: URL
    let page: Int
    let pageCount: Int
    let isSelected: Bool
    let isAllowedByPageSet: Bool

    private static let width: CGFloat = 196

    private var request: PageThumbnailRenderer.Request {
        let modified = (try? url.resourceValues(forKeys: [.contentModificationDateKey]))?.contentModificationDate
        return PageThumbnailRenderer.Request(
            url: url,
            page: page,
            paper: manager.printSettings.paperSize,
            orientation: manager.printSettings.orientation,
            scaling: manager.printSettings.scaling,
            pixelWidth: Int(Self.width * 2),
            modified: modified
        )
    }

    private var sheetAspect: CGFloat {
        guard let image = loader.image, image.size.width > 0 else {
            let paper = manager.printSettings.paperSize.pointSize
            return paper.height / paper.width
        }
        return image.size.height / image.size.width
    }

    var body: some View {
        Button {
            manager.togglePage(page, in: file)
        } label: {
            ZStack(alignment: .bottom) {
                sheet
                badge
                    .padding(.bottom, 8)
            }
        }
        .buttonStyle(.plain)
        .disabled(!isAllowedByPageSet || file.isSubmitting)
        .help(helpText)
        .contextMenu {
            Button(isSelected ? "Skip This Page" : "Print This Page") { manager.togglePage(page, in: file) }
            Button("Print Only This Page") { manager.selectOnlyPage(page, in: file) }
            Divider()
            Button("Select All Pages") { manager.selectAllPages(in: file) }
            Button("Use Pages Setting") { manager.resetPageSelection(in: file) }
                .disabled(file.selectedPages == nil)
            Divider()
            Button("Open in Preview") { manager.previewQueuedFile(file) }
        }
        .accessibilityElement(children: .ignore)
        .accessibilityLabel("Page \(page) of \(pageCount), \(file.fileName)")
        .accessibilityValue(isSelected ? "Will print" : "Skipped")
        .accessibilityAddTraits(isSelected ? [.isButton, .isSelected] : .isButton)
        // `children: .ignore` replaces the button's own element, so give back its press.
        .accessibilityAction {
            guard isAllowedByPageSet, !file.isSubmitting else { return }
            manager.togglePage(page, in: file)
        }
        .onAppear { loader.load(request) }
        .onChange(of: request) { loader.load($0) }
    }

    private var sheet: some View {
        Group {
            if let image = loader.image {
                Image(nsImage: image)
                    .resizable()
                    .interpolation(.high)
            } else {
                ZStack {
                    Color.white
                    if loader.failed {
                        VStack(spacing: 4) {
                            Image(systemName: "exclamationmark.triangle")
                            Text("Can't show this page")
                                .font(.caption2)
                        }
                        .foregroundStyle(.secondary)
                    } else {
                        ProgressView().controlSize(.small)
                    }
                }
            }
        }
        .frame(width: Self.width, height: Self.width * sheetAspect)
        .opacity(isSelected ? 1 : 0.38)
        .overlay(
            Rectangle()
                .strokeBorder(isSelected ? Color.accentColor.opacity(0.0) : Color(nsColor: .separatorColor), lineWidth: 1)
        )
        .shadow(color: .black.opacity(isSelected ? 0.22 : 0.08), radius: 3, y: 1)
    }

    private var badge: some View {
        HStack(spacing: 6) {
            Image(systemName: isSelected ? "checkmark.circle.fill" : "circle")
                .foregroundStyle(isSelected ? Color.accentColor : Color.secondary)
            Text("Page \(page) of \(pageCount)")
                .font(.caption.weight(.medium))
                .foregroundStyle(.primary)
        }
        .padding(.horizontal, 10)
        .padding(.vertical, 5)
        .background(.regularMaterial, in: Capsule())
    }

    private var helpText: String {
        if !isAllowedByPageSet {
            return "Not printed: Print is set to \(manager.printSettings.pageSet.title)."
        }
        return isSelected ? "Click to skip this page" : "Click to print this page"
    }
}
