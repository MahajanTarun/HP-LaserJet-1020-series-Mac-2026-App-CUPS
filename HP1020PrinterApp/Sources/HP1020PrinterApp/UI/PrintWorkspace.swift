import SwiftUI

struct PrintWorkspace: View {
    @EnvironmentObject private var manager: PrinterManager
    let printer: PrinterInfo
    @Binding var isImporterPresented: Bool
    @State private var isSharingExpanded = false
    @State private var isJobsExpanded = false
    @State private var isAdvancedExpanded = false

    private var selectedPrinter: PrinterInfo? {
        manager.printers.first { $0.id == manager.printSettings.printerID }
    }

    private var isReadyToPrint: Bool {
        selectedPrinter?.isEnabled == true && selectedPrinter?.isConnected == true
    }

    var body: some View {
        VStack(spacing: 0) {
            workspaceHeader
            Divider()

            HStack(spacing: 0) {
                documentWorkspace
                    .frame(maxWidth: .infinity, maxHeight: .infinity)

                Divider()

                settingsInspector
                    .frame(width: 350)
            }

            Divider()
            WorkspaceStatusBar()
        }
    }

    private var workspaceHeader: some View {
        HStack(spacing: 12) {
            ZStack {
                RoundedRectangle(cornerRadius: 9, style: .continuous)
                    .fill(Color.accentColor.opacity(0.12))
                Image(systemName: "printer.fill")
                    .font(.system(size: 24, weight: .medium))
                    .symbolRenderingMode(.hierarchical)
                    .foregroundStyle(Color.accentColor)
            }
            .frame(width: 44, height: 44)

            VStack(alignment: .leading, spacing: 3) {
                Text(printer.displayName)
                    .font(.title2.weight(.semibold))
                    .lineLimit(1)
                Label(isReadyToPrint ? "Ready to print" : printer.status, systemImage: "circle.fill")
                    .font(.callout)
                    .foregroundStyle(isReadyToPrint ? Color.green : Color.red)
                    .lineLimit(1)
            }

            Spacer()

            Button {
                manager.reconnectHP1020()
            } label: {
                Label("Connect / Repair", systemImage: "arrow.triangle.2.circlepath")
            }
            .controlSize(.large)
            .disabled(manager.isBusy)

            Menu {
                Button {
                    manager.setSharing(!printer.isShared, for: printer)
                } label: {
                    Label(printer.isShared ? "Stop Sharing" : "Share on Local Network", systemImage: "network")
                }

                Divider()

                Button(role: .destructive) {
                    manager.disconnect(printer)
                } label: {
                    Label("Disconnect Printer", systemImage: "xmark.circle")
                }
            } label: {
                Label("More", systemImage: "ellipsis.circle")
            }
            .menuStyle(.borderlessButton)
            .fixedSize()
            .disabled(manager.isBusy)
        }
        .padding(.horizontal, 22)
        .padding(.vertical, 14)
        .background(VisualEffectView(material: .headerView, blendingMode: .withinWindow))
    }

    private var documentWorkspace: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 22) {
                DropPrintZone(isImporterPresented: $isImporterPresented)

                VStack(alignment: .leading, spacing: 10) {
                    HStack {
                        Text("Documents\(manager.queuedPrintFiles.isEmpty ? "" : " (\(manager.queuedPrintFiles.count))")")
                            .font(.headline)
                        Spacer()
                        Button {
                            isImporterPresented = true
                        } label: {
                            Label("Add Files…", systemImage: "plus.circle")
                        }
                        .disabled(manager.isBusy)

                        Button("Clear All") {
                            manager.clearQueuedFiles()
                        }
                        .disabled(manager.queuedPrintFiles.isEmpty || manager.isBusy)
                    }

                    DocumentQueueTable()
                }

                secondarySections
            }
            .padding(22)
        }
    }

    private var secondarySections: some View {
        VStack(spacing: 0) {
            DisclosureGroup(isExpanded: $isSharingExpanded) {
                SharingSummary(printer: printer)
                    .padding(.top, 12)
            } label: {
                Label {
                    VStack(alignment: .leading, spacing: 2) {
                        Text("Sharing & Network")
                            .font(.callout.weight(.medium))
                        Text(printer.isShared ? "Share on Local Network is on" : "Share on Local Network is off")
                            .font(.caption)
                            .foregroundStyle(.secondary)
                    }
                } icon: {
                    Image(systemName: "network")
                        .foregroundStyle(.secondary)
                }
            }
            .padding(14)

            Divider()

            DisclosureGroup(isExpanded: $isJobsExpanded) {
                CurrentJobsSummary(printer: printer)
                    .padding(.top, 12)
            } label: {
                Label {
                    VStack(alignment: .leading, spacing: 2) {
                        Text("Current Jobs")
                            .font(.callout.weight(.medium))
                        Text(jobSummary)
                            .font(.caption)
                            .foregroundStyle(.secondary)
                    }
                } icon: {
                    Image(systemName: "clock")
                        .foregroundStyle(.secondary)
                }
            }
            .padding(14)
        }
        .background(Color(nsColor: .controlBackgroundColor).opacity(0.62))
        .clipShape(RoundedRectangle(cornerRadius: 12, style: .continuous))
        .overlay(
            RoundedRectangle(cornerRadius: 12, style: .continuous)
                .strokeBorder(Color(nsColor: .separatorColor).opacity(0.5), lineWidth: 0.5)
        )
    }

    private var jobSummary: String {
        let count = manager.jobs.filter { $0.printerName == printer.name }.count
        return count == 0 ? "No active jobs" : "\(count) active job\(count == 1 ? "" : "s")"
    }

    private var settingsInspector: some View {
        VStack(alignment: .leading, spacing: 0) {
            ScrollView {
                VStack(alignment: .leading, spacing: 0) {
                    inspectorTitle("Printer")
                    printerPicker
                    inspectorDivider

                    settingRow("Presets") {
                        Picker("Presets", selection: Binding(
                            get: { manager.printSettings.inferredPreset },
                            set: { manager.printSettings.apply($0) }
                        )) {
                            ForEach(PrintPreset.allCases) { preset in
                                Text(preset.title).tag(preset)
                            }
                        }
                        .labelsHidden()
                        .frame(maxWidth: 190)
                    }
                    inspectorDivider

                    settingRow("Copies") {
                        HStack(spacing: 8) {
                            Text("\(manager.printSettings.copies)")
                                .monospacedDigit()
                                .frame(minWidth: 24, alignment: .trailing)
                            Stepper("Copies", value: $manager.printSettings.copies, in: 1...99)
                                .labelsHidden()
                        }
                    }
                    inspectorDivider

                    pageSettings
                    inspectorDivider

                    settingRow("Paper Size") {
                        Picker("Paper Size", selection: $manager.printSettings.paperSize) {
                            ForEach(PrintPaperSize.allCases) { size in
                                Text(size.title).tag(size)
                            }
                        }
                        .labelsHidden()
                        .frame(maxWidth: 180)
                    }
                    inspectorDivider

                    VStack(alignment: .leading, spacing: 10) {
                        Text("Orientation")
                            .font(.callout.weight(.medium))
                        Picker("Orientation", selection: $manager.printSettings.orientation) {
                            ForEach(PrintOrientation.allCases) { orientation in
                                Text(orientation.title).tag(orientation)
                            }
                        }
                        .pickerStyle(.segmented)
                        .labelsHidden()
                    }
                    .padding(.vertical, 13)
                    inspectorDivider

                    settingRow("Scale to Fit") {
                        Toggle("Scale to Fit", isOn: $manager.printSettings.fitToPage)
                            .labelsHidden()
                            .toggleStyle(.switch)
                    }
                    inspectorDivider

                    settingRow("Collate") {
                        Toggle("Collate", isOn: $manager.printSettings.collate)
                            .labelsHidden()
                            .toggleStyle(.switch)
                    }

                    inspectorDivider
                    advancedSettings
                }
                .padding(.horizontal, 20)
                .padding(.top, 18)
            }

            Divider()

            VStack(alignment: .leading, spacing: 12) {
                HStack(alignment: .top, spacing: 8) {
                    StatusDot(isHealthy: isReadyToPrint)
                        .padding(.top, 4)
                    VStack(alignment: .leading, spacing: 2) {
                        Text(isReadyToPrint ? "Ready to print" : "Printer needs attention")
                            .font(.callout.weight(.medium))
                        Text(selectedPrinter?.displayName ?? "No printer selected")
                            .font(.caption)
                            .foregroundStyle(.secondary)
                            .lineLimit(1)
                    }
                }

                Button {
                    manager.printQueuedFiles()
                } label: {
                    Text(printButtonTitle)
                        .font(.headline)
                        .frame(maxWidth: .infinity)
                        .padding(.vertical, 5)
                }
                .buttonStyle(.borderedProminent)
                .controlSize(.large)
                .keyboardShortcut(.defaultAction)
                .disabled(manager.isBusy || manager.queuedPrintFileURLs.isEmpty || !isReadyToPrint || invalidPageRange)

                if invalidPageRange {
                    Text(pageRangeErrorMessage)
                        .font(.caption)
                        .foregroundStyle(.red)
                }
            }
            .padding(20)
            .background(VisualEffectView(material: .underWindowBackground, blendingMode: .withinWindow))
        }
        .background(Color(nsColor: .controlBackgroundColor).opacity(0.45))
    }

    private var printerPicker: some View {
        Picker("Printer", selection: Binding(
            get: { manager.printSettings.printerID },
            set: { newValue in
                manager.printSettings.printerID = newValue
                manager.selectedPrinterID = newValue
            }
        )) {
            ForEach(manager.printers) { availablePrinter in
                Text(availablePrinter.displayName).tag(availablePrinter.id)
            }
        }
        .labelsHidden()
        .frame(maxWidth: .infinity)
    }

    private var pageSettings: some View {
        VStack(alignment: .leading, spacing: 10) {
            Text("Pages")
                .font(.callout.weight(.medium))

            Picker("Pages", selection: $manager.printSettings.pageSelection) {
                Text("All Pages").tag(PrintPageSelection.all)
                Text("From / To").tag(PrintPageSelection.fromTo)
                Text("Custom Range").tag(PrintPageSelection.range)
            }
            .pickerStyle(.radioGroup)
            .labelsHidden()

            if manager.printSettings.pageSelection == .fromTo {
                HStack(spacing: 8) {
                    Text("From")
                        .foregroundStyle(.secondary)
                    Stepper(value: $manager.printSettings.firstPage, in: 1...999) {
                        Text("\(manager.printSettings.firstPage)")
                            .monospacedDigit()
                            .frame(minWidth: 28)
                    }
                    Text("to")
                        .foregroundStyle(.secondary)
                    Stepper(value: $manager.printSettings.lastPage, in: 1...999) {
                        Text("\(manager.printSettings.lastPage)")
                            .monospacedDigit()
                            .frame(minWidth: 28)
                    }
                }
                .controlSize(.small)
            } else if manager.printSettings.pageSelection == .range {
                TextField("e.g. 1–5, 8, 11–13", text: $manager.printSettings.pageRange)
                    .textFieldStyle(.roundedBorder)
            }
        }
        .padding(.vertical, 13)
    }

    private var advancedSettings: some View {
        DisclosureGroup(isExpanded: $isAdvancedExpanded) {
            VStack(spacing: 0) {
                settingRow("Media Type") {
                    Picker("Media Type", selection: $manager.printSettings.mediaType) {
                        ForEach(PrintMediaType.allCases) { type in
                            Text(type.title).tag(type)
                        }
                    }
                    .labelsHidden()
                    .frame(maxWidth: 180)
                }

                inspectorDivider

                settingRow("Resolution") {
                    Picker("Resolution", selection: $manager.printSettings.resolution) {
                        ForEach(PrintResolution.allCases) { resolution in
                            Text(resolution.title).tag(resolution)
                        }
                    }
                    .labelsHidden()
                    .frame(maxWidth: 180)
                }

                inspectorDivider

                settingRow("Paper Source") {
                    Picker("Paper Source", selection: $manager.printSettings.paperSource) {
                        ForEach(PrintPaperSource.allCases) { source in
                            Text(source.title).tag(source)
                        }
                    }
                    .labelsHidden()
                    .frame(maxWidth: 180)
                }

                inspectorDivider

                settingRow("Pages per Sheet") {
                    Picker("Pages per Sheet", selection: $manager.printSettings.pagesPerSheet) {
                        ForEach([1, 2, 4, 6, 9, 16], id: \.self) { count in
                            Text("\(count)").tag(count)
                        }
                    }
                    .labelsHidden()
                    .frame(width: 82)
                }

                inspectorDivider

                settingRow("Save Toner") {
                    Toggle("Save Toner", isOn: $manager.printSettings.tonerSaver)
                        .labelsHidden()
                        .toggleStyle(.switch)
                }

                inspectorDivider

                settingRow("Jam Recovery") {
                    Toggle("Jam Recovery", isOn: $manager.printSettings.jamRecovery)
                        .labelsHidden()
                        .toggleStyle(.switch)
                }

                inspectorDivider

                settingRow("Print Density") {
                    HStack(spacing: 8) {
                        Text("\(manager.printSettings.printDensity)")
                            .monospacedDigit()
                            .frame(minWidth: 18, alignment: .trailing)
                        Stepper("Print Density", value: $manager.printSettings.printDensity, in: 1...5)
                            .labelsHidden()
                    }
                }
            }
        } label: {
            Label("Advanced Settings", systemImage: "slider.horizontal.3")
                .font(.callout.weight(.medium))
        }
        .padding(.vertical, 13)
    }

    private func inspectorTitle(_ title: String) -> some View {
        Text(title)
            .font(.callout.weight(.medium))
            .padding(.bottom, 8)
    }

    private func settingRow<Content: View>(_ title: String, @ViewBuilder content: () -> Content) -> some View {
        HStack {
            Text(title)
                .font(.callout.weight(.medium))
            Spacer()
            content()
        }
        .padding(.vertical, 13)
    }

    private var inspectorDivider: some View {
        Divider().opacity(0.75)
    }

    private var invalidPageRange: Bool {
        if manager.printSettings.pageSelection == .range {
            return manager.printSettings.pageRange.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
        }
        if manager.printSettings.pageSelection == .fromTo {
            return manager.printSettings.lastPage < manager.printSettings.firstPage
        }
        return false
    }

    private var pageRangeErrorMessage: String {
        manager.printSettings.pageSelection == .fromTo
            ? "The ending page must be after the starting page."
            : "Enter a page range, for example 1–3, 5."
    }

    private var printButtonTitle: String {
        let count = manager.queuedPrintFileURLs.count
        if count == 0 {
            return manager.queuedPrintFiles.isEmpty ? "Add Documents to Print" : "No Printable Documents"
        }
        if count == 1 { return "Print Document" }
        return "Print \(count) Documents"
    }
}

private struct DocumentQueueTable: View {
    @EnvironmentObject private var manager: PrinterManager

    var body: some View {
        VStack(spacing: 0) {
            if manager.queuedPrintFiles.isEmpty {
                VStack(spacing: 8) {
                    Image(systemName: "doc.badge.plus")
                        .font(.system(size: 28))
                        .symbolRenderingMode(.hierarchical)
                        .foregroundStyle(.secondary)
                    Text("No documents added")
                        .font(.callout.weight(.medium))
                    Text("Drop files above or choose Add Files.")
                        .font(.caption)
                        .foregroundStyle(.secondary)
                }
                .frame(maxWidth: .infinity)
                .padding(.vertical, 34)
            } else {
                HStack(spacing: 12) {
                    Text("Name").frame(maxWidth: .infinity, alignment: .leading)
                    Text("Kind").frame(width: 120, alignment: .leading)
                    Text("Size").frame(width: 72, alignment: .leading)
                    Color.clear.frame(width: 112, height: 1)
                }
                .font(.caption)
                .foregroundStyle(.secondary)
                .padding(.horizontal, 14)
                .padding(.vertical, 8)

                Divider()

                ForEach(Array(manager.queuedPrintFiles.enumerated()), id: \.element.id) { index, file in
                    DocumentQueueRow(file: file, index: index, total: manager.queuedPrintFiles.count)
                    if index < manager.queuedPrintFiles.count - 1 {
                        Divider().padding(.leading, 48)
                    }
                }
            }
        }
        .background(Color(nsColor: .controlBackgroundColor).opacity(0.72))
        .clipShape(RoundedRectangle(cornerRadius: 12, style: .continuous))
        .overlay(
            RoundedRectangle(cornerRadius: 12, style: .continuous)
                .strokeBorder(Color(nsColor: .separatorColor).opacity(0.55), lineWidth: 0.5)
        )
    }
}

private struct DocumentQueueRow: View {
    @EnvironmentObject private var manager: PrinterManager
    let file: QueuedPrintFile
    let index: Int
    let total: Int

    var body: some View {
        HStack(spacing: 12) {
            Image(systemName: "doc.fill")
                .font(.title3)
                .symbolRenderingMode(.hierarchical)
                .foregroundStyle(Color.accentColor)
                .frame(width: 22)

            VStack(alignment: .leading, spacing: 2) {
                Text(file.fileName)
                    .font(.callout.weight(.medium))
                    .lineLimit(1)
                Text(file.stateTitle)
                    .font(.caption)
                    .foregroundStyle(file.isSupported ? Color.secondary : Color.orange)
            }
            .frame(maxWidth: .infinity, alignment: .leading)

            Text(file.kindTitle)
                .font(.caption)
                .foregroundStyle(.secondary)
                .lineLimit(1)
                .frame(width: 120, alignment: .leading)

            Text(file.sizeTitle)
                .font(.caption)
                .foregroundStyle(.secondary)
                .frame(width: 72, alignment: .leading)

            HStack(spacing: 4) {
                Button { manager.previewQueuedFile(file) } label: {
                    Image(systemName: "eye")
                }
                .help("Preview document")

                Button { manager.moveQueuedFile(file, by: -1) } label: {
                    Image(systemName: "chevron.up")
                }
                .disabled(index == 0 || file.isSubmitting)
                .help("Move earlier")

                Button { manager.moveQueuedFile(file, by: 1) } label: {
                    Image(systemName: "chevron.down")
                }
                .disabled(index == total - 1 || file.isSubmitting)
                .help("Move later")

                Button(role: .destructive) { manager.removeQueuedFile(file) } label: {
                    Image(systemName: "trash")
                }
                .disabled(file.isSubmitting)
                .help("Remove document")
            }
            .buttonStyle(.borderless)
            .frame(width: 112, alignment: .trailing)
        }
        .padding(.horizontal, 14)
        .padding(.vertical, 11)
    }
}

private struct SharingSummary: View {
    @EnvironmentObject private var manager: PrinterManager
    let printer: PrinterInfo

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            Toggle("Share this printer on the local network", isOn: Binding(
                get: { printer.isShared },
                set: { manager.setSharing($0, for: printer) }
            ))
            .toggleStyle(.switch)

            if printer.isShared {
                ForEach(manager.lanURLs(for: printer), id: \.self) { url in
                    Text(url)
                        .font(.system(.caption, design: .monospaced))
                        .foregroundStyle(.secondary)
                        .textSelection(.enabled)
                }
            }
        }
    }
}

private struct CurrentJobsSummary: View {
    @EnvironmentObject private var manager: PrinterManager
    let printer: PrinterInfo

    private var jobs: [PrintJob] {
        manager.jobs.filter { $0.printerName == printer.name }
    }

    var body: some View {
        if jobs.isEmpty {
            Text("New print jobs will appear here while queued or printing.")
                .font(.caption)
                .foregroundStyle(.secondary)
        } else {
            VStack(spacing: 8) {
                ForEach(jobs) { job in
                    PrintJobRow(job: job)
                }
            }
        }
    }
}

private struct WorkspaceStatusBar: View {
    @EnvironmentObject private var manager: PrinterManager

    var body: some View {
        HStack(spacing: 7) {
            if manager.isBusy {
                ProgressView()
                    .controlSize(.small)
            } else {
                Image(systemName: "checkmark.circle")
                    .foregroundStyle(.secondary)
            }

            Text(manager.message)
                .font(.caption)
                .foregroundStyle(.secondary)
                .lineLimit(1)

            Spacer()

            Text(AppInfo.versionLabel)
                .font(.caption)
                .foregroundStyle(.tertiary)
        }
        .padding(.horizontal, 18)
        .padding(.vertical, 7)
        .background(VisualEffectView(material: .underWindowBackground, blendingMode: .withinWindow))
    }
}
