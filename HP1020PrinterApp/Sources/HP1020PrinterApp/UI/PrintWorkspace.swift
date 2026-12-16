import SwiftUI
import UniformTypeIdentifiers

struct PrintWorkspace: View {
    @EnvironmentObject private var manager: PrinterManager
    let printer: PrinterInfo
    @Binding var isImporterPresented: Bool
    // The Command Line Tools toolchain lacks the SwiftUI @State macro plugin,
    // so view-local state lives in a small observable object instead.
    @StateObject private var ui = WorkspaceUIState()

    private var targetPrinter: PrinterInfo? {
        manager.printers.first { $0.id == manager.printSettings.printerID } ?? manager.selectedPrinter
    }

    private var isReadyToPrint: Bool {
        targetPrinter?.isReady == true
    }

    private var showsPageColumn: Bool {
        !manager.queuedPrintFiles.isEmpty && !ui.isPageColumnHidden
    }

    var body: some View {
        VStack(spacing: 0) {
            workspaceHeader
            Divider()

            HStack(spacing: 0) {
                if showsPageColumn {
                    PagePreviewColumn()
                        .frame(width: 236)
                        .transition(.move(edge: .leading).combined(with: .opacity))
                    Divider()
                }

                documentWorkspace
                    .frame(minWidth: 420, maxWidth: .infinity, maxHeight: .infinity)

                Divider()

                settingsInspector
                    .frame(width: 340)
            }

            Divider()
            WorkspaceStatusBar()
        }
        .confirmationDialog(
            "Remove \(printer.displayName) from this Mac?",
            isPresented: $ui.isConfirmingRemoval
        ) {
            Button("Remove Printer", role: .destructive) {
                manager.disconnect(printer)
            }
        } message: {
            Text("Waiting print jobs will be cancelled. You can add it again any time with Connect Printer.")
        }
        .confirmationDialog(
            "“\(manager.heldDocument?.title ?? "")” may still be waiting inside the printer",
            isPresented: $manager.isConfirmingReprint
        ) {
            Button("Print Anyway") {
                manager.printQueuedFiles(confirmedReprint: true)
            }
        } message: {
            Text("The printer reported a paper problem when it received that document. If you send the same document again it can come out twice. Other documents print after it.")
        }
    }

    // MARK: - Header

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
            .accessibilityHidden(true)

            VStack(alignment: .leading, spacing: 3) {
                Text(printer.displayName)
                    .font(.title2.weight(.semibold))
                    .lineLimit(1)
                HStack(spacing: 6) {
                    StatusDot(health: PrinterHealth(printer))
                    Text(printer.status)
                        .font(.callout)
                        .foregroundStyle(printer.isReady ? Color.secondary : PrinterHealth(printer).color)
                        .lineLimit(1)
                    if printer.isShared {
                        Text("· Shared")
                            .font(.callout)
                            .foregroundStyle(.secondary)
                    }
                }
                .accessibilityElement(children: .combine)
                .accessibilityLabel("Printer status: \(printer.status)")
            }

            Spacer()

            headerPrimaryAction

            if !manager.queuedPrintFiles.isEmpty {
                Button {
                    withAnimation(.easeOut(duration: 0.18)) { ui.isPageColumnHidden.toggle() }
                } label: {
                    Label(ui.isPageColumnHidden ? "Show Pages" : "Hide Pages", systemImage: "sidebar.left")
                }
                .help(ui.isPageColumnHidden ? "Show the page previews" : "Hide the page previews")
            }

            Menu {
                Button {
                    manager.refresh()
                } label: {
                    Label("Refresh Status", systemImage: "arrow.clockwise")
                }

                if !printer.needsSetup {
                    if printer.isEnabled {
                        Button {
                            manager.pauseQueue(printer)
                        } label: {
                            Label("Pause Printer", systemImage: "pause.circle")
                        }
                    } else {
                        Button {
                            manager.resumeQueue(printer)
                        } label: {
                            Label("Resume Printer", systemImage: "play.circle")
                        }
                    }

                    Button {
                        manager.setSharing(!printer.isShared, for: printer)
                    } label: {
                        Label(printer.isShared ? "Stop Sharing on Network" : "Share on Local Network", systemImage: "network")
                    }
                }

                if printer.isManagedHP1020 {
                    Button {
                        manager.reconnectHP1020()
                    } label: {
                        Label("Reinstall Driver & Reconnect", systemImage: "wrench.and.screwdriver")
                    }
                }

                if !printer.needsSetup {
                    Divider()
                    Button(role: .destructive) {
                        ui.isConfirmingRemoval = true
                    } label: {
                        Label("Remove Printer…", systemImage: "trash")
                    }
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

    /// One obvious next step, depending on what's wrong with the printer.
    @ViewBuilder
    private var headerPrimaryAction: some View {
        if printer.needsSetup {
            Button {
                manager.reconnectHP1020()
            } label: {
                Label("Connect Printer", systemImage: "cable.connector")
            }
            .buttonStyle(.borderedProminent)
            .controlSize(.large)
            .disabled(manager.isBusy)
        } else if !printer.isConnected && printer.isManagedHP1020 && !printer.isPoweredOff {
            Button {
                manager.reconnectHP1020()
            } label: {
                Label("Repair Connection", systemImage: "arrow.triangle.2.circlepath")
            }
            .controlSize(.large)
            .disabled(manager.isBusy)
            .help("Reinstalls the HP 1020 driver and reconnects the USB printer. Requires an administrator password.")
        } else if !printer.isEnabled {
            Button {
                manager.resumeQueue(printer)
            } label: {
                Label("Resume Printer", systemImage: "play.fill")
            }
            .buttonStyle(.borderedProminent)
            .controlSize(.large)
            .disabled(manager.isBusy)
        }
    }

    // MARK: - Documents

    private var documentWorkspace: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 22) {
                if let pass = manager.pendingSecondPass {
                    SecondPassBanner(pass: pass)
                }

                if let held = manager.heldDocument, held.printerName == printer.name, printer.isConnected {
                    HeldDocumentBanner(held: held)
                } else if let banner = attentionBanner {
                    banner
                }

                DropPrintZone(isImporterPresented: $isImporterPresented, isCompact: !manager.queuedPrintFiles.isEmpty)

                if !manager.queuedPrintFiles.isEmpty {
                    VStack(alignment: .leading, spacing: 10) {
                        HStack {
                            Text("Documents (\(manager.queuedPrintFiles.count))")
                                .font(.headline)
                            Spacer()
                            if manager.queuedPrintFiles.contains(where: \.hasProblem) {
                                Button("Remove Unprintable") {
                                    manager.removeProblemFiles()
                                }
                            }
                            Button("Clear All") {
                                manager.clearQueuedFiles()
                            }
                            .disabled(manager.isBusy)
                        }

                        DocumentQueueTable()
                    }
                }

                CurrentJobsSection(printer: printer)

                if !printer.needsSetup {
                    sharingSection
                }
            }
            .padding(22)
        }
        .onDrop(of: [UTType.fileURL], isTargeted: $manager.isDropTargeted) { providers in
            DroppedFileLoader.load(providers) { manager.addFilesToQueue($0) }
            return true
        }
    }

    private var attentionBanner: AttentionBanner? {
        if printer.needsSetup {
            return AttentionBanner(
                icon: "cable.connector",
                title: "Set up your HP LaserJet 1020",
                message: "Plug the printer into this Mac with USB, switch it on, then click Connect Printer. You'll be asked for your Mac password once to install the driver."
            )
        }
        if printer.isConnected, let attention = printer.attention {
            return AttentionBanner(
                icon: attention == .waitingForManualFeed ? "tray.and.arrow.down.fill" : "exclamationmark.triangle.fill",
                title: attention.title,
                message: attention.guidance
            )
        }
        if printer.isPoweredOff {
            return AttentionBanner(
                icon: "power",
                title: "The printer is off or unplugged",
                message: "Switch the HP LaserJet 1020 on and check the USB cable. It reconnects by itself — there's nothing to repair or reinstall. Your documents stay in the list until you print."
            )
        }
        if !printer.isConnected {
            return AttentionBanner(
                icon: "exclamationmark.triangle.fill",
                title: printer.status,
                message: printer.isManagedHP1020
                    ? "Documents you print now will wait in the queue. If the printer is on and plugged in but still shows this, click Repair Connection."
                    : "Documents you print now will wait in the queue until the printer is available."
            )
        }
        if !printer.isEnabled {
            return AttentionBanner(
                icon: "pause.circle.fill",
                title: "Printer is paused",
                message: "macOS pauses a printer after a printing error. Fix the problem (paper, cable), then click Resume Printer."
            )
        }
        return nil
    }

    private var sharingSection: some View {
        DisclosureGroup(isExpanded: $ui.isSharingExpanded) {
            SharingSummary(printer: printer)
                .padding(.top, 12)
        } label: {
            Label {
                VStack(alignment: .leading, spacing: 2) {
                    Text("Sharing & Network")
                        .font(.callout.weight(.medium))
                    Text(printer.isShared ? "Other devices on your network can print here" : "Only this Mac can print")
                        .font(.caption)
                        .foregroundStyle(.secondary)
                }
            } icon: {
                Image(systemName: "network")
                    .foregroundStyle(.secondary)
            }
        }
        .padding(14)
        .cardBackground()
    }

    // MARK: - Settings inspector

    private var settingsInspector: some View {
        VStack(alignment: .leading, spacing: 0) {
            ScrollView {
                VStack(alignment: .leading, spacing: 0) {
                    if manager.printers.count > 1 {
                        inspectorTitle("Printer")
                        printerPicker
                            .padding(.bottom, 13)
                        inspectorDivider
                    }

                    settingRow("Preset") {
                        Picker("Preset", selection: Binding(
                            get: { manager.printSettings.inferredPreset },
                            set: { manager.printSettings.apply($0) }
                        )) {
                            ForEach(PrintPreset.allCases) { preset in
                                Text(preset.title).tag(preset)
                            }
                        }
                        .labelsHidden()
                        .frame(maxWidth: 190)
                        .disabled(!isHPDriver)
                    }
                    inspectorDivider

                    settingRow("Copies") {
                        HStack(spacing: 6) {
                            TextField("Copies", value: $manager.printSettings.copies, format: .number)
                                .labelsHidden()
                                .multilineTextAlignment(.trailing)
                                .frame(width: 44)
                                .textFieldStyle(.roundedBorder)
                                .onChange(of: manager.printSettings.copies) { value in
                                    let clamped = min(max(value, 1), 999)
                                    if clamped != value { manager.printSettings.copies = clamped }
                                }
                            Stepper("Copies", value: $manager.printSettings.copies, in: 1...999)
                                .labelsHidden()
                        }
                    }

                    if manager.printSettings.copies > 1 {
                        Toggle("Collate copies (1, 2, 3 … 1, 2, 3)", isOn: $manager.printSettings.collate)
                            .toggleStyle(.checkbox)
                            .font(.callout)
                            .padding(.bottom, 12)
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
                        .frame(maxWidth: 170)
                    }
                    inspectorDivider

                    settingRow("Paper Source") {
                        Picker("Paper Source", selection: $manager.printSettings.paperSource) {
                            ForEach(PrintPaperSource.allCases) { source in
                                Text(source.title).tag(source)
                            }
                        }
                        .labelsHidden()
                        .frame(maxWidth: 170)
                        .disabled(!isHPDriver)
                    }

                    if isHPDriver {
                        Label {
                            Text(manager.printSettings.paperSource == .manual
                                 ? "The printer waits for you before each page. Insert one sheet into the priority slot above the main tray (print side up, top edge first) and it prints. This switches back to Main Tray the next time you open the app."
                                 : "Prints from the main tray. Keep the priority slot above it empty — the HP 1020 takes a sheet waiting there first, and paper in both can feed two sheets at once.")
                        } icon: {
                            Image(systemName: manager.printSettings.paperSource == .manual ? "hand.point.up.left" : "tray")
                        }
                        .font(.caption)
                        .foregroundStyle(.secondary)
                        .fixedSize(horizontal: false, vertical: true)
                        .padding(.bottom, 10)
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

                    VStack(alignment: .leading, spacing: 8) {
                        Text("Scale")
                            .font(.callout.weight(.medium))
                        Picker("Scale", selection: $manager.printSettings.scaling) {
                            ForEach(PrintScaling.allCases) { scaling in
                                Text(scaling.title).tag(scaling)
                            }
                        }
                        .pickerStyle(.segmented)
                        .labelsHidden()
                        Text(manager.printSettings.scaling.help)
                            .font(.caption)
                            .foregroundStyle(.secondary)
                    }
                    .padding(.vertical, 13)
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
                    if manager.printSettings.pagesPerSheet > 1 {
                        Toggle("Draw a border around each page", isOn: $manager.printSettings.pageBorder)
                            .toggleStyle(.checkbox)
                            .font(.callout)
                            .padding(.bottom, 12)
                    }
                    inspectorDivider

                    paperHandlingSettings
                    inspectorDivider

                    advancedSettings

                    Button("Reset to Defaults") {
                        let printerID = manager.printSettings.printerID
                        manager.printSettings = PrintSettings()
                        manager.printSettings.printerID = printerID
                    }
                    .buttonStyle(.link)
                    .font(.caption)
                    .padding(.bottom, 16)
                    .disabled(manager.printSettings == {
                        var defaults = PrintSettings()
                        defaults.printerID = manager.printSettings.printerID
                        return defaults
                    }())
                }
                .padding(.horizontal, 20)
                .padding(.top, 14)
            }

            Divider()
            printFooter
        }
        .background(Color(nsColor: .controlBackgroundColor).opacity(0.45))
    }

    private var printFooter: some View {
        VStack(alignment: .leading, spacing: 10) {
            if let summary = printSummary {
                Text(summary)
                    .font(.caption)
                    .foregroundStyle(.secondary)
            }

            Button {
                    manager.printQueuedFiles()
                } label: {
                    Label(printButtonTitle, systemImage: "printer.fill")
                        .font(.headline)
                        .frame(maxWidth: .infinity)
                        .padding(.vertical, 5)
                }
                .buttonStyle(.borderedProminent)
                .controlSize(.large)
                .keyboardShortcut("p", modifiers: .command)
                .disabled(manager.isBusy || manager.queuedPrintFileURLs.isEmpty || settingsError != nil || targetPrinter?.needsSetup != false || manager.pendingSecondPass != nil)
                .help(manager.pendingSecondPass != nil ? "Finish or skip side 2 of the two-sided print first" : "Print (⌘P)")

            if let settingsError {
                Label(settingsError, systemImage: "exclamationmark.circle")
                    .font(.caption)
                    .foregroundStyle(.red)
            } else if manager.isConvertingDocuments {
                Label("Preparing documents for printing…", systemImage: "hourglass")
                    .font(.caption)
                    .foregroundStyle(.secondary)
            } else if targetPrinter?.isPoweredOff == true, !manager.queuedPrintFileURLs.isEmpty {
                Label("Switch the printer on to print.", systemImage: "power")
                    .font(.caption)
                    .foregroundStyle(.orange)
            } else if !isReadyToPrint, !manager.queuedPrintFileURLs.isEmpty, targetPrinter?.needsSetup == false {
                Label("The printer isn't ready — jobs will wait until it is.", systemImage: "info.circle")
                    .font(.caption)
                    .foregroundStyle(.orange)
            }
        }
        .padding(20)
        .background(VisualEffectView(material: .underWindowBackground, blendingMode: .withinWindow))
    }

    private var isHPDriver: Bool {
        targetPrinter?.isManagedHP1020 ?? true
    }

    private var printerPicker: some View {
        Picker("Printer", selection: Binding(
            get: { manager.printSettings.printerID },
            set: { manager.selectPrinter($0) }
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
                HStack(spacing: 6) {
                    Text("From")
                        .foregroundStyle(.secondary)
                    pageField(value: $manager.printSettings.firstPage, label: "First page")
                    Text("to")
                        .foregroundStyle(.secondary)
                    pageField(value: $manager.printSettings.lastPage, label: "Last page")
                }
                .onChange(of: manager.printSettings.firstPage) { first in
                    // Keep the range valid as the user raises the start page.
                    if manager.printSettings.lastPage < first {
                        manager.printSettings.lastPage = first
                    }
                }
            } else if manager.printSettings.pageSelection == .range {
                VStack(alignment: .leading, spacing: 4) {
                    TextField("e.g. 1-3, 5, 8-10", text: $manager.printSettings.pageRange)
                        .textFieldStyle(.roundedBorder)
                    Text("Applies to every document in the list.")
                        .font(.caption)
                        .foregroundStyle(.secondary)
                }
            }
        }
        .padding(.vertical, 13)
    }

    private func pageField(value: Binding<Int>, label: String) -> some View {
        HStack(spacing: 2) {
            TextField(label, value: value, format: .number)
                .labelsHidden()
                .multilineTextAlignment(.trailing)
                .frame(width: 46)
                .textFieldStyle(.roundedBorder)
            Stepper(label, value: value, in: 1...9999)
                .labelsHidden()
        }
    }

    private var paperHandlingSettings: some View {
        VStack(alignment: .leading, spacing: 10) {
            Text("Paper Handling")
                .font(.callout.weight(.medium))

            HStack {
                Text("Print")
                    .font(.callout)
                Spacer()
                Picker("Print", selection: $manager.printSettings.pageSet) {
                    ForEach(PrintPageSet.allCases) { set in
                        Text(set.title).tag(set)
                    }
                }
                .labelsHidden()
                .frame(maxWidth: 140)
                .disabled(manager.printSettings.twoSidedManual)
            }

            Toggle("Reverse page order", isOn: $manager.printSettings.reverseOrder)
                .toggleStyle(.checkbox)
                .font(.callout)
                .disabled(manager.printSettings.twoSidedManual)

            Toggle("Two-sided (turn the pages over by hand)", isOn: $manager.printSettings.twoSidedManual)
                .toggleStyle(.checkbox)
                .font(.callout)

            if manager.printSettings.twoSidedManual {
                Label {
                    Text("The HP 1020 can't print both sides by itself. The app prints the fronts first, then tells you how to put the pages back for the backs. Try it with a 2-page document the first time.")
                } icon: {
                    Image(systemName: "arrow.triangle.2.circlepath")
                }
                .font(.caption)
                .foregroundStyle(.secondary)
                .fixedSize(horizontal: false, vertical: true)
            }
        }
        .padding(.vertical, 13)
    }

    private var advancedSettings: some View {
        DisclosureGroup(isExpanded: $ui.isAdvancedExpanded) {
            VStack(spacing: 0) {
                if !isHPDriver {
                    Text("These options apply to the HP LaserJet 1020 only.")
                        .font(.caption)
                        .foregroundStyle(.secondary)
                        .frame(maxWidth: .infinity, alignment: .leading)
                        .padding(.top, 8)
                }

                settingRow("Paper Type") {
                    Picker("Paper Type", selection: $manager.printSettings.mediaType) {
                        ForEach(PrintMediaType.allCases) { type in
                            Text(type.title).tag(type)
                        }
                    }
                    .labelsHidden()
                    .frame(maxWidth: 170)
                }

                inspectorDivider

                settingRow("Quality") {
                    Picker("Quality", selection: $manager.printSettings.resolution) {
                        ForEach(PrintResolution.allCases) { resolution in
                            Text(resolution.title).tag(resolution)
                        }
                    }
                    .labelsHidden()
                    .frame(maxWidth: 170)
                }

                inspectorDivider

                settingRow("Save Toner") {
                    Toggle("Save Toner", isOn: $manager.printSettings.tonerSaver)
                        .labelsHidden()
                        .toggleStyle(.switch)
                }

                inspectorDivider

                settingRow("Darkness") {
                    HStack(spacing: 8) {
                        Text("Light")
                            .font(.caption)
                            .foregroundStyle(.secondary)
                        Slider(
                            value: Binding(
                                get: { Double(manager.printSettings.printDensity) },
                                set: { manager.printSettings.printDensity = Int($0.rounded()) }
                            ),
                            in: 1...5,
                            step: 1
                        )
                        .frame(width: 100)
                        .accessibilityLabel("Print darkness")
                        .accessibilityValue("\(manager.printSettings.printDensity) of 5")
                        Text("Dark")
                            .font(.caption)
                            .foregroundStyle(.secondary)
                    }
                }

                inspectorDivider

                settingRow("Reprint After Jam") {
                    Toggle("Reprint After Jam", isOn: $manager.printSettings.jamRecovery)
                        .labelsHidden()
                        .toggleStyle(.switch)
                }
            }
            .disabled(!isHPDriver)
        } label: {
            Label("Advanced", systemImage: "slider.horizontal.3")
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
        .padding(.vertical, 11)
    }

    private var inspectorDivider: some View {
        Divider().opacity(0.75)
    }

    private var settingsError: String? {
        manager.printSettings.validationError
    }

    private var printButtonTitle: String {
        let count = manager.queuedPrintFileURLs.count
        if count == 0 {
            return manager.queuedPrintFiles.isEmpty ? "Add Documents to Print" : "Nothing Ready to Print"
        }
        let title = manager.printSettings.twoSidedManual
            ? "Print Side 1"
            : (count == 1 ? "Print" : "Print \(count) Documents")
        return isHPDriver && manager.printSettings.paperSource == .manual ? title + " — Manual Feed" : title
    }

    /// "12 pages · 2 copies · 12 sheets of paper" when page counts are known.
    private var printSummary: String? {
        let files = manager.queuedPrintFiles.filter(\.isPrintable)
        guard !files.isEmpty else { return nil }
        let settings = manager.printSettings
        var parts: [String] = []

        // Pages per document as they will print; nil when CUPS works it out itself.
        let pageCounts: [Int?] = files.map { file in
            guard file.pageCount != nil else { return nil }
            if file.canSelectPages { return manager.effectivePages(for: file).count }
            return settings.pageSelection == .all && settings.pageSet == .all ? file.pageCount : nil
        }
        if pageCounts.allSatisfy({ $0 != nil }) {
            let counts = pageCounts.compactMap { $0 }
            let pages = counts.reduce(0, +)
            parts.append(pages == 1 ? "1 page" : "\(pages) pages")
            if settings.copies > 1 {
                parts.append("\(settings.copies) copies")
            }
            let sheetsPerCopy = counts
                .map { PageSelection.sheets(pages: $0, pagesPerSheet: settings.pagesPerSheet, twoSided: settings.twoSidedManual) }
                .reduce(0, +)
            let sheets = sheetsPerCopy * max(settings.copies, 1)
            parts.append("\(sheets) sheet\(sheets == 1 ? "" : "s") of paper")
        } else if settings.copies > 1 {
            parts.append("\(settings.copies) copies each")
        }

        return parts.isEmpty ? nil : parts.joined(separator: " · ")
    }
}

final class WorkspaceUIState: ObservableObject {
    @Published var isSharingExpanded = false
    @Published var isAdvancedExpanded = false
    @Published var isConfirmingRemoval = false
    @Published var isPageColumnHidden = false
}

// MARK: - Two-sided printing

private struct SecondPassBanner: View {
    @EnvironmentObject private var manager: PrinterManager
    let pass: PrinterManager.PendingSecondPass

    var body: some View {
        HStack(alignment: .top, spacing: 12) {
            Image(systemName: "arrow.triangle.2.circlepath")
                .font(.title2)
                .foregroundStyle(Color.accentColor)
                .frame(width: 28)

            VStack(alignment: .leading, spacing: 8) {
                Text("Side 1 of \(pass.title) is printing")
                    .font(.headline)
                VStack(alignment: .leading, spacing: 3) {
                    Text("When every page has come out (\(pass.sheets) sheet\(pass.sheets == 1 ? "" : "s")):")
                    Text("1. Take any blank paper out of the main tray.")
                    Text("2. Take the printed stack from the output bin without turning it over or around.")
                    Text("3. Put it in the main tray just as it lay: printed side down, the edge that came out last goes in first.")
                    Text("4. Click Print Side 2.")
                }
                .font(.callout)
                .foregroundStyle(.secondary)
                .fixedSize(horizontal: false, vertical: true)

                HStack {
                    Button("Print Side 2") { manager.printSecondPass() }
                        .buttonStyle(.borderedProminent)
                        .disabled(manager.isBusy || manager.processingMessage != nil)
                    Button("Skip Side 2") { manager.cancelSecondPass() }
                }
            }
            Spacer(minLength: 0)
        }
        .padding(16)
        .background(Color.accentColor.opacity(0.08), in: RoundedRectangle(cornerRadius: 12, style: .continuous))
        .overlay(
            RoundedRectangle(cornerRadius: 12, style: .continuous)
                .strokeBorder(Color.accentColor.opacity(0.25), lineWidth: 1)
        )
    }
}

// MARK: - Attention banner

private struct AttentionBanner: View {
    let icon: String
    let title: String
    let message: String

    var body: some View {
        HStack(alignment: .top, spacing: 12) {
            Image(systemName: icon)
                .font(.title2)
                .foregroundStyle(.orange)
            VStack(alignment: .leading, spacing: 4) {
                Text(title)
                    .font(.callout.weight(.semibold))
                Text(message)
                    .font(.callout)
                    .foregroundStyle(.secondary)
                    .fixedSize(horizontal: false, vertical: true)
            }
            Spacer(minLength: 0)
        }
        .padding(14)
        .background(
            RoundedRectangle(cornerRadius: 12, style: .continuous)
                .fill(Color.orange.opacity(0.10))
        )
        .overlay(
            RoundedRectangle(cornerRadius: 12, style: .continuous)
                .strokeBorder(Color.orange.opacity(0.35), lineWidth: 0.5)
        )
        .accessibilityElement(children: .combine)
    }
}

/// Shown while the printer has a document in memory that hasn't come out on paper.
private struct HeldDocumentBanner: View {
    @EnvironmentObject private var manager: PrinterManager
    let held: HeldDocument

    var body: some View {
        HStack(alignment: .top, spacing: 12) {
            Image(systemName: held.attention == .waitingForManualFeed ? "tray.and.arrow.down.fill" : "exclamationmark.triangle.fill")
                .font(.title2)
                .foregroundStyle(.orange)
            VStack(alignment: .leading, spacing: 8) {
                Text(held.bannerTitle)
                    .font(.callout.weight(.semibold))
                    .fixedSize(horizontal: false, vertical: true)
                Text(held.guidance)
                    .font(.callout)
                    .foregroundStyle(.secondary)
                    .fixedSize(horizontal: false, vertical: true)
                HStack(spacing: 8) {
                    Button("Check Again") {
                        manager.checkHeldDocumentNow()
                    }
                    .help("Ask the printer whether it is still waiting")
                    Button("It Has Printed") {
                        manager.dismissHeldDocument()
                    }
                    .help("Hide this message")
                }
                .controlSize(.small)
            }
            Spacer(minLength: 0)
        }
        .padding(14)
        .background(
            RoundedRectangle(cornerRadius: 12, style: .continuous)
                .fill(Color.orange.opacity(0.10))
        )
        .overlay(
            RoundedRectangle(cornerRadius: 12, style: .continuous)
                .strokeBorder(Color.orange.opacity(0.35), lineWidth: 0.5)
        )
    }
}

// MARK: - Document list

private struct DocumentQueueTable: View {
    @EnvironmentObject private var manager: PrinterManager

    var body: some View {
        VStack(spacing: 0) {
            ForEach(Array(manager.queuedPrintFiles.enumerated()), id: \.element.id) { index, file in
                DocumentQueueRow(file: file, index: index, total: manager.queuedPrintFiles.count)
                if index < manager.queuedPrintFiles.count - 1 {
                    Divider().padding(.leading, 76)
                }
            }
        }
        .cardBackground()
    }
}

private struct DocumentQueueRow: View {
    @EnvironmentObject private var manager: PrinterManager
    let file: QueuedPrintFile
    let index: Int
    let total: Int

    private var stateColor: Color {
        if file.hasProblem { return .orange }
        if file.isSubmitting { return .accentColor }
        return .secondary
    }

    var body: some View {
        HStack(spacing: 12) {
            Toggle("Include \(file.fileName)", isOn: Binding(
                get: { file.isIncluded },
                set: { manager.setIncluded($0, for: file) }
            ))
            .toggleStyle(.checkbox)
            .labelsHidden()
            .disabled(file.hasProblem || file.isSubmitting)
            .help(file.isIncluded ? "Skip this document" : "Include this document")

            Image(nsImage: NSWorkspace.shared.icon(forFile: file.filePath))
                .resizable()
                .frame(width: 28, height: 28)
                .opacity(file.isIncluded && !file.hasProblem ? 1 : 0.45)
                .accessibilityHidden(true)

            VStack(alignment: .leading, spacing: 2) {
                Text(file.fileName)
                    .font(.callout.weight(.medium))
                    .lineLimit(1)
                    .truncationMode(.middle)
                    .foregroundStyle(file.isIncluded ? .primary : .secondary)
                HStack(spacing: 4) {
                    if file.conversion == .converting || file.isSubmitting {
                        ProgressView().controlSize(.mini)
                    }
                    Text(file.stateTitle)
                        .font(.caption)
                        .foregroundStyle(stateColor)
                        .lineLimit(1)
                }
            }
            .frame(maxWidth: .infinity, alignment: .leading)

            VStack(alignment: .trailing, spacing: 2) {
                Text(file.kindTitle)
                    .lineLimit(1)
                Text(file.sizeTitle)
            }
            .font(.caption)
            .foregroundStyle(.secondary)
            .frame(width: 120, alignment: .trailing)

            HStack(spacing: 2) {
                Button { manager.previewQueuedFile(file) } label: {
                    Image(systemName: "eye")
                        .frame(width: 22, height: 22)
                }
                .help("Preview")
                .accessibilityLabel("Preview \(file.fileName)")

                Button(role: .destructive) { manager.removeQueuedFile(file) } label: {
                    Image(systemName: "xmark.circle.fill")
                        .foregroundStyle(.secondary)
                        .frame(width: 22, height: 22)
                }
                .help("Remove from list")
                .accessibilityLabel("Remove \(file.fileName)")
                .disabled(file.isSubmitting)
            }
            .buttonStyle(.borderless)
        }
        .padding(.horizontal, 14)
        .padding(.vertical, 9)
        .contentShape(Rectangle())
        .contextMenu {
            Button("Preview") { manager.previewQueuedFile(file) }
            Button("Show in Finder") { manager.revealQueuedFile(file) }
            Divider()
            Button("Move Up") { manager.moveQueuedFile(file, by: -1) }
                .disabled(index == 0)
            Button("Move Down") { manager.moveQueuedFile(file, by: 1) }
                .disabled(index == total - 1)
            Divider()
            Button("Remove from List", role: .destructive) { manager.removeQueuedFile(file) }
                .disabled(file.isSubmitting)
        }
    }
}

// MARK: - Jobs

private struct CurrentJobsSection: View {
    @EnvironmentObject private var manager: PrinterManager
    let printer: PrinterInfo

    var body: some View {
        let jobs = manager.jobs(for: printer)
        let staleCount = jobs.filter { $0.isStale() }.count
        VStack(alignment: .leading, spacing: 10) {
            HStack(spacing: 8) {
                Text(jobs.isEmpty ? "Print Queue" : "Print Queue (\(jobs.count))")
                    .font(.headline)
                Spacer()
                if staleCount > 0 && staleCount < jobs.count {
                    Button("Cancel Old Jobs", role: .destructive) {
                        manager.cancelStaleJobs(for: printer)
                    }
                }
                if jobs.count > 1 || staleCount > 0 {
                    Button("Cancel All", role: .destructive) {
                        manager.cancelAllJobs(for: printer)
                    }
                }
                QueueCheckButton()
            }

            if staleCount > 0 {
                Label(
                    staleCount == 1
                        ? "One document has been waiting for hours. It will print as soon as it is released or the printer is ready — cancel it if you no longer need it."
                        : "\(staleCount) documents have been waiting for hours. They will print as soon as they are released or the printer is ready — cancel them if you no longer need them.",
                    systemImage: "exclamationmark.triangle.fill"
                )
                .font(.caption)
                .foregroundStyle(.orange)
                .fixedSize(horizontal: false, vertical: true)
            }

            VStack(spacing: 0) {
                if jobs.isEmpty {
                    EmptyQueueRow(otherPrinterJobs: manager.jobs.count)
                } else {
                    ForEach(Array(jobs.enumerated()), id: \.element.id) { index, job in
                        PrintJobRow(job: job, isFirst: index == 0, printerIsPrinting: printer.isPrinting)
                        if index < jobs.count - 1 {
                            Divider().padding(.leading, 48)
                        }
                    }
                }
            }
            .cardBackground()

            QueueCheckStatus()
        }
    }
}

/// Reads the macOS print queue again on demand (⇧⌘R).
private struct QueueCheckButton: View {
    @EnvironmentObject private var manager: PrinterManager

    var body: some View {
        Button {
            manager.checkQueueNow()
        } label: {
            HStack(spacing: 5) {
                if manager.isCheckingQueue {
                    ProgressView().controlSize(.small)
                        .frame(width: 14, height: 14)
                } else {
                    Image(systemName: "arrow.clockwise")
                        .frame(width: 14, height: 14)
                }
                Text("Check Now")
            }
        }
        .disabled(manager.isCheckingQueue)
        .help("Check the macOS print queue again for anything waiting to print (⇧⌘R)")
        .accessibilityLabel("Check the print queue now")
    }
}

private struct EmptyQueueRow: View {
    @EnvironmentObject private var manager: PrinterManager
    /// Jobs waiting on all printers; non-zero means other printers have some.
    let otherPrinterJobs: Int

    private var canTrustEmpty: Bool {
        if case .succeeded = manager.queueCheck { return true }
        return false
    }

    var body: some View {
        HStack(spacing: 12) {
            Image(systemName: canTrustEmpty ? "checkmark.circle.fill" : "questionmark.circle")
                .font(.title3)
                .foregroundStyle(canTrustEmpty ? Color.green : Color.secondary)
                .frame(width: 22)
            VStack(alignment: .leading, spacing: 2) {
                Text(canTrustEmpty ? "Nothing is waiting to print" : "Queue not checked yet")
                    .font(.callout.weight(.medium))
                Text(canTrustEmpty
                     ? "No old or pending pages will come out when the printer is switched on."
                     : "Click Check Now to read the macOS print queue.")
                    .font(.caption)
                    .foregroundStyle(.secondary)
                    .fixedSize(horizontal: false, vertical: true)
                if otherPrinterJobs > 0 {
                    Text(otherPrinterJobs == 1 ? "1 document is waiting on another printer." : "\(otherPrinterJobs) documents are waiting on other printers.")
                        .font(.caption)
                        .foregroundStyle(.orange)
                }
            }
            Spacer(minLength: 0)
        }
        .padding(.horizontal, 14)
        .padding(.vertical, 11)
        .accessibilityElement(children: .combine)
    }
}

/// When the queue was last read, or why it couldn't be.
private struct QueueCheckStatus: View {
    @EnvironmentObject private var manager: PrinterManager

    var body: some View {
        switch manager.queueCheck {
        case .notChecked:
            EmptyView()
        case .succeeded(let date):
            Text("Checked \(date.formatted(date: .omitted, time: .standard)) · updates every few seconds")
                .font(.caption)
                .foregroundStyle(.tertiary)
        case .failed(let date, let reason):
            Label("Couldn't read the print queue at \(date.formatted(date: .omitted, time: .standard)): \(reason). The list above may be out of date.", systemImage: "exclamationmark.triangle.fill")
                .font(.caption)
                .foregroundStyle(.red)
                .fixedSize(horizontal: false, vertical: true)
        }
    }
}

/// View-local state for a job row (see `WorkspaceUIState` for why this isn't `@State`).
private final class JobRowState: ObservableObject {
    @Published var confirmRelease = false
}

private struct PrintJobRow: View {
    @EnvironmentObject private var manager: PrinterManager
    let job: PrintJob
    let isFirst: Bool
    let printerIsPrinting: Bool
    @StateObject private var rowState = JobRowState()

    private var stateTitle: String {
        if job.isStale() { return job.isHeld ? "On hold since \(job.submittedTitle)" : "Waiting since \(job.submittedTitle)" }
        if job.isHeld { return "On hold" }
        if isFirst && printerIsPrinting { return "Printing…" }
        return "Waiting"
    }

    var body: some View {
        HStack(spacing: 12) {
            Group {
                if isFirst && printerIsPrinting && !job.isHeld {
                    ProgressView().controlSize(.small)
                } else {
                    Image(systemName: job.isHeld ? "pause.circle.fill" : "clock")
                        .foregroundStyle(job.isHeld ? Color.orange : Color.secondary)
                }
            }
            .frame(width: 22)

            VStack(alignment: .leading, spacing: 2) {
                Text(job.title)
                    .font(.callout.weight(.medium))
                    .lineLimit(1)
                    .truncationMode(.middle)
                Text("\(stateTitle) · \(job.sizeTitle) · \(job.owner) · \(job.id)")
                    .font(.caption)
                    .foregroundStyle(job.isStale() ? AnyShapeStyle(Color.orange) : AnyShapeStyle(.secondary))
                    .lineLimit(1)
            }
            .frame(maxWidth: .infinity, alignment: .leading)

            if job.isHeld {
                Button("Release") {
                    if job.isStale() { rowState.confirmRelease = true } else { manager.resumeJob(job) }
                }
                .help("Let this job print")
                .confirmationDialog(
                    "Print \(job.title)?",
                    isPresented: $rowState.confirmRelease
                ) {
                    Button("Print It Now") { manager.resumeJob(job) }
                    Button("Cancel Job", role: .destructive) { manager.cancelJob(job) }
                } message: {
                    Text("This document was sent on \(job.submittedTitle) and has been waiting since then.")
                }
            } else {
                Button("Hold") { manager.holdJob(job) }
                    .help("Keep this job from printing until released")
            }

            Button(role: .destructive) {
                manager.cancelJob(job)
            } label: {
                Image(systemName: "xmark.circle.fill")
                    .foregroundStyle(.secondary)
            }
            .buttonStyle(.borderless)
            .help("Cancel this job")
            .accessibilityLabel("Cancel \(job.title)")
        }
        .controlSize(.small)
        .padding(.horizontal, 14)
        .padding(.vertical, 10)
    }
}

// MARK: - Sharing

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
            .disabled(manager.isBusy)

            if printer.isShared {
                let urls = manager.lanURLs(for: printer)
                if urls.isEmpty {
                    Text("Looking up this Mac's network address…")
                        .font(.caption)
                        .foregroundStyle(.secondary)
                } else {
                    Text("Other Macs and iPhones on the same Wi-Fi usually find the printer automatically. If not, add it using one of these addresses:")
                        .font(.caption)
                        .foregroundStyle(.secondary)
                        .fixedSize(horizontal: false, vertical: true)
                    ForEach(urls, id: \.self) { url in
                        HStack {
                            Text(url)
                                .font(.system(.caption, design: .monospaced))
                                .textSelection(.enabled)
                                .lineLimit(1)
                            Spacer()
                            CopyButton(text: url)
                        }
                    }
                    Text("This Mac must stay awake and connected for others to print.")
                        .font(.caption)
                        .foregroundStyle(.secondary)
                }
            }
        }
    }
}

// MARK: - Status bar

private struct WorkspaceStatusBar: View {
    @EnvironmentObject private var manager: PrinterManager

    var body: some View {
        HStack(spacing: 7) {
            if manager.isBusy {
                ProgressView()
                    .controlSize(.small)
            } else {
                Image(systemName: "info.circle")
                    .foregroundStyle(.secondary)
            }

            Text(manager.message)
                .font(.caption)
                .foregroundStyle(.secondary)
                .lineLimit(1)
                .truncationMode(.tail)
                .help(manager.message)

            Spacer()

            Text(AppInfo.versionLabel)
                .font(.caption)
                .foregroundStyle(.tertiary)
        }
        .padding(.horizontal, 18)
        .padding(.vertical, 7)
        .background(VisualEffectView(material: .underWindowBackground, blendingMode: .withinWindow))
        .accessibilityElement(children: .combine)
    }
}

// MARK: - Styling

private extension View {
    func cardBackground() -> some View {
        background(Color(nsColor: .controlBackgroundColor).opacity(0.72))
            .clipShape(RoundedRectangle(cornerRadius: 12, style: .continuous))
            .overlay(
                RoundedRectangle(cornerRadius: 12, style: .continuous)
                    .strokeBorder(Color(nsColor: .separatorColor).opacity(0.55), lineWidth: 0.5)
            )
    }
}
