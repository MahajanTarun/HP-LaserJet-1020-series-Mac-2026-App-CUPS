import Foundation
import AppKit

struct AppAlert: Identifiable, Equatable {
    let id = UUID()
    let title: String
    let message: String
}

@MainActor
final class PrinterManager: ObservableObject {
    @Published var printers: [PrinterInfo] = []
    @Published var jobs: [PrintJob] = []
    @Published var selectedPrinterID = managedQueueName
    @Published var isBusy = false
    @Published var processingMessage: String?
    @Published var isDropTargeted = false
    @Published var isImporterPresented = false
    @Published var message = "Ready."
    @Published var alert: AppAlert?
    @Published var queuedPrintFiles: [QueuedPrintFile] = []
    @Published var printSettings: PrintSettings {
        didSet {
            if printSettings != oldValue { saveSettings() }
            if printSettings.paperSize != oldValue.paperSize { reconvertDocuments() }
        }
    }
    @Published var lanHostName = ""
    @Published var lanIPAddress = ""
    @Published private(set) var hasLoadedPrinters = false

    private var liveStatusTask: Task<Void, Never>?
    private var isRefreshingStatus = false
    /// File names for jobs this app submitted, keyed by CUPS job ID. `lpstat` doesn't report titles.
    private var submittedJobTitles: [String: String] = [:]

    private static let settingsKey = "PrintSettings.v1"

    init() {
        if let data = UserDefaults.standard.data(forKey: Self.settingsKey),
           let saved = try? JSONDecoder().decode(PrintSettings.self, from: data) {
            printSettings = saved
        } else {
            printSettings = PrintSettings()
        }
        DocumentConverter.removeConvertedFiles()
    }

    var selectedPrinter: PrinterInfo? {
        printers.first { $0.id == selectedPrinterID } ?? printers.first
    }

    var queuedPrintFileURLs: [URL] {
        queuedPrintFiles.filter(\.isPrintable).compactMap(\.printURL)
    }

    var isConvertingDocuments: Bool {
        queuedPrintFiles.contains { $0.conversion == .converting }
    }

    var processingOverlayMessage: String? {
        processingMessage
    }

    func jobs(for printer: PrinterInfo) -> [PrintJob] {
        jobs.filter { $0.printerName == printer.name }
    }

    func refresh() {
        Task {
            await loadNetworkIdentity()
            await loadPrinters()
            await loadJobs()
            message = "Printer status refreshed."
        }
    }

    // MARK: - Live status

    func startLiveStatusPolling() {
        guard liveStatusTask == nil else { return }

        liveStatusTask = Task { [weak self] in
            while !Task.isCancelled {
                await self?.refreshLivePrinterStatus()
                await self?.loadJobs()
                try? await Task.sleep(nanoseconds: 3_000_000_000)
            }
        }
    }

    func stopLiveStatusPolling() {
        liveStatusTask?.cancel()
        liveStatusTask = nil
    }

    func refreshLivePrinterStatus() async {
        guard !isBusy, !isRefreshingStatus, !printers.isEmpty else { return }
        isRefreshingStatus = true
        defer { isRefreshingStatus = false }

        var updated = printers
        for index in updated.indices {
            await applyLiveStatus(to: &updated[index])
        }

        // Only publish when something changed so SwiftUI doesn't re-render every 3 seconds.
        if updated != printers {
            printers = updated
        }
    }

    // MARK: - Network

    func lanURLs(for printer: PrinterInfo) -> [String] {
        guard printer.isShared else { return [] }

        let queue = printer.name.addingPercentEncoding(withAllowedCharacters: .urlPathAllowed) ?? printer.name
        var urls: [String] = []

        if !lanHostName.isEmpty {
            urls.append("ipp://\(lanHostName).local/printers/\(queue)")
        }

        if !lanIPAddress.isEmpty {
            urls.append("ipp://\(lanIPAddress)/printers/\(queue)")
        }

        return urls
    }

    func loadNetworkIdentity() async {
        let host = try? await CommandRunner.run("/usr/sbin/scutil --get LocalHostName")
        // Use whichever interface carries the default route (Wi-Fi is not always en0,
        // and USB/Thunderbolt Ethernet adapters use higher numbers).
        let ip = try? await CommandRunner.run("""
        iface=$(/sbin/route -n get default 2>/dev/null | /usr/bin/awk '/interface:/ {print $2; exit}')
        if test -n "$iface"; then /usr/sbin/ipconfig getifaddr "$iface"; fi
        """)

        lanHostName = host?.output.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
        lanIPAddress = ip?.output.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
    }

    // MARK: - Printers and jobs

    func loadPrinters() async {
        async let statusResult = try? CommandRunner.run("/usr/bin/lpstat -p")
        async let devicesResult = try? CommandRunner.run("/usr/bin/lpstat -v")

        let status = await statusResult
        let devices = await devicesResult

        var parsed = parsePrinters(
            lpstat: status?.output ?? "",
            devices: devices?.output ?? ""
        )

        if parsed.isEmpty {
            parsed = [
                PrinterInfo(
                    id: managedQueueName,
                    name: managedQueueName,
                    displayName: managedPrinterDisplayName,
                    status: "Not set up yet — click Connect Printer",
                    isEnabled: false,
                    isConnected: false,
                    isShared: false,
                    deviceURI: nil,
                    isManagedHP1020: true,
                    needsSetup: true
                )
            ]
        } else {
            for index in parsed.indices {
                await applyLiveStatus(to: &parsed[index])
            }
        }

        printers = parsed
        hasLoadedPrinters = true
        if !printers.contains(where: { $0.id == selectedPrinterID }) {
            selectedPrinterID = printers.first?.id ?? managedQueueName
        }
        if printSettings.printerID != selectedPrinterID {
            printSettings.printerID = selectedPrinterID
        }
    }

    func selectPrinter(_ id: String) {
        selectedPrinterID = id
        printSettings.printerID = id
    }

    func loadJobs() async {
        let result = try? await CommandRunner.run("/usr/bin/lpstat -W not-completed -l -o")
        guard let result, result.status == 0 else { return }

        var parsed = parsePrintJobs(result.output)
        for index in parsed.indices {
            if let title = submittedJobTitles[parsed[index].id] {
                parsed[index].title = title
            }
        }

        // Tell the user when a job this app submitted has left the queue.
        let activeIDs = Set(parsed.map(\.id))
        let finished = submittedJobTitles.keys.filter { !activeIDs.contains($0) }
        for id in finished {
            if let title = submittedJobTitles.removeValue(forKey: id) {
                message = "Finished printing \(title)."
            }
        }

        if parsed != jobs {
            jobs = parsed
        }
    }

    // MARK: - Printer administration

    func reconnectHP1020() {
        Task { await runAdminAction("Connecting HP LaserJet 1020…", successMessage: "HP LaserJet 1020 is connected and set as the default printer.") {
            let assets = try Self.driverAssets()

            // Look for the USB device first, without asking for a password, so an unplugged
            // printer gets a clear message instead of an administrator prompt.
            let probe = try await CommandRunner.run("/usr/sbin/lpinfo --include-schemes usb -v")
            guard probe.output.localizedCaseInsensitiveContains(hp1020USBNeedle) else {
                return CommandResult(
                    output: "",
                    error: "The HP LaserJet 1020 wasn't found on USB. Make sure it's switched on and the USB cable is plugged into this Mac, then try again.",
                    status: 2
                )
            }

            let command = """
            set -e
            uri=$(/usr/sbin/lpinfo --include-schemes usb -v | /usr/bin/grep -i '\(hp1020USBNeedle)' | /usr/bin/head -n 1 | /usr/bin/sed 's/^direct //')
            if test -z "$uri"; then
              echo "The HP LaserJet 1020 wasn't found on USB. Check its power and USB cable." >&2
              exit 2
            fi
            /usr/bin/install -d -o root -g wheel -m 755 \(CommandRunner.shellQuote(Self.driverMacOSDirectory)) \(CommandRunner.shellQuote(Self.driverResourcesDirectory))
            /usr/bin/install -o root -g wheel -m 755 \(CommandRunner.shellQuote(assets.rasterFilter)) \(CommandRunner.shellQuote(Self.driverMacOSDirectory + "/rasterToHPZJS"))
            /usr/bin/install -o root -g wheel -m 755 \(CommandRunner.shellQuote(assets.commandFilter)) \(CommandRunner.shellQuote(Self.driverMacOSDirectory + "/commandToHPZJS"))
            /usr/bin/install -o root -g wheel -m 644 \(CommandRunner.shellQuote(assets.firmware)) \(CommandRunner.shellQuote(Self.driverResourcesDirectory + "/hp1020.acl"))
            /usr/bin/install -o root -g wheel -m 644 \(CommandRunner.shellQuote(assets.icon)) \(CommandRunner.shellQuote(Self.driverResourcesDirectory + "/HP LaserJet 1022.icns"))
            /usr/sbin/lpadmin -p \(CommandRunner.shellQuote(managedQueueName)) -E -v "$uri" -P \(CommandRunner.shellQuote(assets.ppd)) -D \(CommandRunner.shellQuote(managedPrinterDisplayName))
            /usr/sbin/lpadmin -d \(CommandRunner.shellQuote(managedQueueName))
            /usr/sbin/cupsaccept \(CommandRunner.shellQuote(managedQueueName))
            /usr/sbin/cupsenable \(CommandRunner.shellQuote(managedQueueName))
            """
            // Installing driver files into /Library always needs root, so ask once up front.
            return try await CommandRunner.run(command, asAdmin: true)
        }}
    }

    func disconnect(_ printer: PrinterInfo) {
        Task { await runAdminAction("Removing \(printer.displayName)…", successMessage: "\(printer.displayName) was removed from this Mac.") {
            try await CommandRunner.runWithAdminFallback("/usr/sbin/lpadmin -x \(CommandRunner.shellQuote(printer.name))")
        }}
    }

    func setSharing(_ enabled: Bool, for printer: PrinterInfo) {
        Task { await runAdminAction(
            enabled ? "Turning on printer sharing…" : "Turning off printer sharing…",
            successMessage: enabled ? "\(printer.displayName) is shared on your local network." : "\(printer.displayName) is no longer shared."
        ) {
            await self.loadNetworkIdentity()
            let shared = enabled ? "true" : "false"
            // --share-printers publishes shared queues to the local subnet only.
            let cupsctl = enabled ? "/usr/sbin/cupsctl --share-printers" : "/usr/bin/true"
            let command = """
            \(cupsctl)
            /usr/sbin/lpadmin -p \(CommandRunner.shellQuote(printer.name)) -o printer-is-shared=\(shared)
            /usr/sbin/cupsenable \(CommandRunner.shellQuote(printer.name)) 2>/dev/null || true
            /usr/sbin/cupsaccept \(CommandRunner.shellQuote(printer.name)) 2>/dev/null || true
            """
            return try await CommandRunner.runWithAdminFallback(command)
        }}
    }

    func pauseQueue(_ printer: PrinterInfo) {
        Task { await runAdminAction("Pausing \(printer.displayName)…", successMessage: "\(printer.displayName) is paused. Jobs will wait until you resume it.") {
            try await CommandRunner.runWithAdminFallback("/usr/sbin/cupsdisable \(CommandRunner.shellQuote(printer.name))")
        }}
    }

    func resumeQueue(_ printer: PrinterInfo) {
        Task { await runAdminAction("Resuming \(printer.displayName)…", successMessage: "\(printer.displayName) is accepting and printing jobs.") {
            let queue = CommandRunner.shellQuote(printer.name)
            return try await CommandRunner.runWithAdminFallback("/usr/sbin/cupsaccept \(queue) && /usr/sbin/cupsenable \(queue)")
        }}
    }

    // MARK: - CUPS jobs

    func cancelJob(_ job: PrintJob) {
        jobs.removeAll { $0.id == job.id }
        submittedJobTitles.removeValue(forKey: job.id)
        Task {
            await runJobAction(successMessage: "Cancelled \(job.title).") {
                try await CommandRunner.run("/usr/bin/cancel \(CommandRunner.shellQuote(job.id))")
            }
        }
    }

    func cancelAllJobs(for printer: PrinterInfo) {
        let ids = jobs(for: printer).map(\.id)
        jobs.removeAll { ids.contains($0.id) }
        ids.forEach { submittedJobTitles.removeValue(forKey: $0) }
        Task {
            await runJobAction(successMessage: "Cancelled all jobs on \(printer.displayName).") {
                try await CommandRunner.run("/usr/bin/cancel -a \(CommandRunner.shellQuote(printer.name))")
            }
        }
    }

    func holdJob(_ job: PrintJob) {
        updateJob(job) { $0.state = "Held" }
        Task {
            await runJobAction(successMessage: "Held \(job.title).") {
                try await CommandRunner.run("/usr/bin/lp -i \(CommandRunner.shellQuote(job.id)) -H hold")
            }
        }
    }

    func resumeJob(_ job: PrintJob) {
        updateJob(job) { $0.state = "Resuming…" }
        Task {
            await runJobAction(successMessage: "Released \(job.title).") {
                try await CommandRunner.run("/usr/bin/lp -i \(CommandRunner.shellQuote(job.id)) -H resume")
            }
        }
    }

    // MARK: - Document list

    func addFilesToQueue(_ urls: [URL]) {
        let files = Self.expandFolders(urls)
        guard !files.isEmpty else {
            message = "No documents were found in the selection."
            return
        }

        let existingPaths = Set(queuedPrintFiles.map(\.filePath))
        let newFiles = files
            .filter { !existingPaths.contains($0.path) }
            .map { QueuedPrintFile(url: $0) }

        queuedPrintFiles.append(contentsOf: newFiles)
        convertPendingDocuments()

        let unsupported = newFiles.filter { $0.support == .unsupported }
        if newFiles.isEmpty {
            message = files.count == 1 ? "That document is already in the list." : "Those documents are already in the list."
        } else if !unsupported.isEmpty {
            message = "Added \(newFiles.count) document\(newFiles.count == 1 ? "" : "s"). \(unsupported.count) can't be printed directly — save as PDF first."
        } else {
            message = "Added \(newFiles.count) document\(newFiles.count == 1 ? "" : "s")."
        }
    }

    func removeQueuedFile(_ file: QueuedPrintFile) {
        queuedPrintFiles.removeAll { $0.id == file.id }
        message = "Removed \(file.fileName)."
    }

    func removeProblemFiles() {
        let count = queuedPrintFiles.filter(\.hasProblem).count
        queuedPrintFiles.removeAll(where: \.hasProblem)
        message = "Removed \(count) document\(count == 1 ? "" : "s") that can't be printed."
    }

    func moveQueuedFile(_ file: QueuedPrintFile, by offset: Int) {
        guard let source = queuedPrintFiles.firstIndex(where: { $0.id == file.id }) else { return }
        let destination = min(max(source + offset, queuedPrintFiles.startIndex), queuedPrintFiles.index(before: queuedPrintFiles.endIndex))
        guard source != destination else { return }
        let movedFile = queuedPrintFiles.remove(at: source)
        queuedPrintFiles.insert(movedFile, at: destination)
    }

    func moveQueuedFiles(from source: IndexSet, to destination: Int) {
        queuedPrintFiles.move(fromOffsets: source, toOffset: destination)
    }

    func previewQueuedFile(_ file: QueuedPrintFile) {
        guard !file.isMissing else {
            message = "\(file.fileName) was moved or deleted."
            return
        }
        // Preview the PDF that will actually be printed when the document was converted.
        NSWorkspace.shared.open(file.printURL ?? file.url)
    }

    func revealQueuedFile(_ file: QueuedPrintFile) {
        NSWorkspace.shared.activateFileViewerSelecting([file.url])
    }

    func setIncluded(_ included: Bool, for file: QueuedPrintFile) {
        updateQueuedFile(file) { $0.isIncluded = included }
    }

    func clearQueuedFiles() {
        queuedPrintFiles.removeAll { !$0.isSubmitting }
        message = "Document list cleared."
    }

    // MARK: - Printing

    func printQueuedFiles() {
        guard let printer = printers.first(where: { $0.id == printSettings.printerID }) ?? selectedPrinter else {
            showError("No printer", "Connect the HP LaserJet 1020 first.")
            return
        }

        if let problem = printSettings.validationError {
            showError("Check the page range", problem)
            return
        }

        let missing = queuedPrintFiles.filter { $0.isPrintable && $0.isMissing }
        if !missing.isEmpty {
            showError(
                "Document not found",
                "\(missing.map(\.fileName).joined(separator: ", ")) was moved or deleted since it was added. Remove it and add it again."
            )
            return
        }

        let filesToPrint = queuedPrintFiles.filter(\.isPrintable)
        let printURLs = filesToPrint.compactMap(\.printURL)
        guard !printURLs.isEmpty else {
            message = isConvertingDocuments ? "Still preparing documents — try again in a moment." : "There are no documents ready to print."
            return
        }

        let submittedIDs = Set(filesToPrint.map(\.id))
        setSubmitting(submittedIDs, true)
        let settings = printSettings
        let title = filesToPrint.count == 1 ? filesToPrint[0].fileName : "\(filesToPrint[0].fileName) + \(filesToPrint.count - 1) more"
        let progress = "Sending \(filesToPrint.count == 1 ? "document" : "\(filesToPrint.count) documents") to \(printer.displayName)…"
        message = progress
        processingMessage = progress

        Task {
            defer { processingMessage = nil }

            let files = printURLs.map { CommandRunner.shellQuote($0.path) }.joined(separator: " ")
            let options = makeLPOptions(for: settings, includeHPDriverOptions: printer.isManagedHP1020)
            let jobTitle = CommandRunner.shellQuote(title)
            let command = "/usr/bin/lp -d \(CommandRunner.shellQuote(printer.name)) -t \(jobTitle) \(options) \(files)"

            do {
                let result = try await CommandRunner.run(command)
                if result.status == 0 {
                    if let jobID = Self.jobID(fromLPOutput: result.output) {
                        submittedJobTitles[jobID] = title
                    }
                    queuedPrintFiles.removeAll { submittedIDs.contains($0.id) }
                    message = printer.isEnabled
                        ? "Sent \(title) to \(printer.displayName)."
                        : "\(title) is waiting — \(printer.displayName) is paused."
                } else {
                    setSubmitting(submittedIDs, false)
                    showError("Couldn't print", cleanError(result))
                }
            } catch {
                setSubmitting(submittedIDs, false)
                showError("Couldn't print", error.localizedDescription)
            }

            await loadJobs()
            await refreshLivePrinterStatus()
        }
    }

    // MARK: - Helpers

    private func showError(_ title: String, _ detail: String) {
        message = detail
        alert = AppAlert(title: title, message: detail)
    }

    private func saveSettings() {
        if let data = try? JSONEncoder().encode(printSettings) {
            UserDefaults.standard.set(data, forKey: Self.settingsKey)
        }
    }

    private func convertPendingDocuments() {
        let pending = queuedPrintFiles.filter { $0.support == .convertible && $0.conversion == .converting }
        guard !pending.isEmpty else { return }
        let paperSize = DocumentConverter.paperSize(for: printSettings.paperSize)

        Task { @MainActor in
            for file in pending {
                // Give SwiftUI a chance to draw the "Preparing…" state first.
                await Task.yield()
                let state: ConversionState
                do {
                    let pdf = try DocumentConverter.convertToPDF(file.url, paperSize: paperSize)
                    state = .converted(pdf)
                } catch {
                    state = .failed(error.localizedDescription)
                }
                updateQueuedFile(file) {
                    $0.conversion = state
                    if case .converted(let pdf) = state {
                        $0.pageCount = QueuedPrintFile.countPages(at: pdf)
                    }
                }
            }
        }
    }

    /// Text documents are laid out for a specific paper size, so redo them when it changes.
    private func reconvertDocuments() {
        var changed = false
        for index in queuedPrintFiles.indices where queuedPrintFiles[index].support == .convertible && !queuedPrintFiles[index].isSubmitting {
            let ext = queuedPrintFiles[index].url.pathExtension.lowercased()
            guard !DocumentSupport.convertibleImageExtensions.contains(ext) else { continue }
            queuedPrintFiles[index].conversion = .converting
            changed = true
        }
        if changed { convertPendingDocuments() }
    }

    private func setSubmitting(_ ids: Set<UUID>, _ isSubmitting: Bool) {
        for index in queuedPrintFiles.indices where ids.contains(queuedPrintFiles[index].id) {
            queuedPrintFiles[index].isSubmitting = isSubmitting
        }
    }

    private func updateQueuedFile(_ file: QueuedPrintFile, update: (inout QueuedPrintFile) -> Void) {
        guard let index = queuedPrintFiles.firstIndex(where: { $0.id == file.id }) else { return }
        update(&queuedPrintFiles[index])
    }

    private func updateJob(_ job: PrintJob, update: (inout PrintJob) -> Void) {
        guard let index = jobs.firstIndex(where: { $0.id == job.id }) else { return }
        update(&jobs[index])
    }

    private func runAdminAction(
        _ progress: String,
        successMessage: String,
        action: @escaping () async throws -> CommandResult
    ) async {
        isBusy = true
        processingMessage = progress
        message = progress

        do {
            let result = try await action()
            if result.status == 0 {
                message = successMessage
            } else if CommandRunner.isUserCancelled(result) {
                message = "Cancelled — administrator permission is needed for this change."
            } else {
                showError("Something went wrong", cleanError(result))
            }
        } catch {
            showError("Something went wrong", error.localizedDescription)
        }

        await loadPrinters()
        await loadJobs()
        isBusy = false
        processingMessage = nil
    }

    private func runJobAction(successMessage: String, _ action: @escaping () async throws -> CommandResult) async {
        do {
            let result = try await action()
            if result.status == 0 {
                message = successMessage
            } else {
                showError("Couldn't update the job", cleanError(result))
            }
        } catch {
            showError("Couldn't update the job", error.localizedDescription)
        }

        await loadJobs()
        await refreshLivePrinterStatus()
    }

    private func cleanError(_ result: CommandResult) -> String {
        let text = [result.error, result.output]
            .joined(separator: "\n")
            .replacingOccurrences(of: "execution error: ", with: "")
            .trimmingCharacters(in: .whitespacesAndNewlines)
        return text.isEmpty ? "The command failed with status \(result.status)." : text
    }

    private static func jobID(fromLPOutput output: String) -> String? {
        // "request id is HP_LaserJet_1020-34 (2 file(s))"
        guard let range = output.range(of: "request id is ") else { return nil }
        return output[range.upperBound...].split(separator: " ").first.map(String.init)
    }

    /// Replaces dropped folders with the documents directly inside them.
    private static func expandFolders(_ urls: [URL]) -> [URL] {
        urls.flatMap { url -> [URL] in
            var isDirectory: ObjCBool = false
            guard FileManager.default.fileExists(atPath: url.path, isDirectory: &isDirectory) else { return [] }
            // .rtfd is a package; treat it as a single document.
            guard isDirectory.boolValue, url.pathExtension.lowercased() != "rtfd" else { return [url] }
            let contents = (try? FileManager.default.contentsOfDirectory(
                at: url,
                includingPropertiesForKeys: [.isRegularFileKey],
                options: [.skipsHiddenFiles]
            )) ?? []
            return contents
                .filter { (try? $0.resourceValues(forKeys: [.isRegularFileKey]).isRegularFile) == true }
                .sorted { $0.lastPathComponent.localizedStandardCompare($1.lastPathComponent) == .orderedAscending }
        }
    }

    private func optionValue(_ key: String, in options: String) -> String {
        options
            .split(separator: " ")
            .first { $0.hasPrefix("\(key)=") }
            .map { String($0.dropFirst(key.count + 1)) } ?? ""
    }

    private func applyLiveStatus(to printer: inout PrinterInfo) async {
        let quotedName = CommandRunner.shellQuote(printer.name)
        async let optionsResult = try? CommandRunner.run("/usr/bin/lpoptions -p \(quotedName)")
        async let statusResult = try? CommandRunner.run("/usr/bin/lpstat -p \(quotedName)")
        let options = await optionsResult?.output ?? ""
        let status = await statusResult?.output ?? ""
        applyLiveStatus(options: options, status: status, to: &printer)
    }

    private func applyLiveStatus(options: String, status: String, to printer: inout PrinterInfo) {
        let reasons = optionValues("printer-state-reasons", in: options)
        let isOffline = reasons.contains("offline-report") || status.localizedCaseInsensitiveContains("offline")
        let hasMissingSoftware = status.localizedCaseInsensitiveContains("not available")
            || status.localizedCaseInsensitiveContains("software missing")
            || reasons.contains { $0.contains("missing") || $0.contains("filter") }
        let attentionMessage = printerAttentionMessage(for: reasons)
        let isPrinting = status.localizedCaseInsensitiveContains("now printing")

        printer.isShared = options.contains("printer-is-shared=true")
        printer.isEnabled = !status.localizedCaseInsensitiveContains("disabled")
        printer.isConnected = !options.isEmpty && !isOffline && !hasMissingSoftware && attentionMessage == nil
        printer.isPrinting = isPrinting

        if options.isEmpty {
            printer.status = "Status unavailable"
        } else if hasMissingSoftware {
            printer.status = "Printer software needs repair — click Repair"
        } else if isOffline {
            printer.status = "Not connected — check the USB cable and power"
        } else if let attentionMessage {
            printer.status = attentionMessage
        } else if !printer.isEnabled {
            printer.status = "Paused — jobs are waiting"
        } else if isPrinting {
            printer.status = "Printing…"
        } else {
            printer.status = "Ready"
        }
    }

    private func printerAttentionMessage(for reasons: Set<String>) -> String? {
        if reasons.contains(where: { $0.contains("media-empty") || $0.contains("media-needed") }) {
            return "Load paper into the tray"
        }
        if reasons.contains(where: { $0.contains("media-jam") }) {
            return "Clear the paper jam"
        }
        if reasons.contains(where: { $0.contains("toner-empty") || $0.contains("marker-supply-empty") }) {
            return "Replace the toner cartridge"
        }
        if reasons.contains(where: { $0.contains("door-open") || $0.contains("cover-open") }) {
            return "Close the printer cover"
        }
        if reasons.contains(where: { $0.hasSuffix("-error") }) {
            return "Printer needs attention"
        }
        return nil
    }

    private func optionValues(_ key: String, in options: String) -> Set<String> {
        Set(
            optionValue(key, in: options)
                .split(separator: ",")
                .map { $0.trimmingCharacters(in: .whitespacesAndNewlines).lowercased() }
                .filter { !$0.isEmpty }
        )
    }

    // MARK: - Driver assets

    private static let driverBundleDirectory = "/Library/Printers/hp/laserjet/hplaserjetzjs.bundle/Contents"
    private static let driverMacOSDirectory = driverBundleDirectory + "/MacOS"
    private static let driverResourcesDirectory = driverBundleDirectory + "/Resources"

    private struct DriverAssets {
        let ppd: String
        let rasterFilter: String
        let commandFilter: String
        let firmware: String
        let icon: String
    }

    private static func driverAssets() throws -> DriverAssets {
        func path(_ name: String, extension fileExtension: String? = nil, subdirectory: String? = "Drivers") throws -> String {
            if let bundled = Bundle.main.url(forResource: name, withExtension: fileExtension, subdirectory: subdirectory) {
                return bundled.path
            }

            let filename = fileExtension.map { "\(name).\($0)" } ?? name
            let candidates = [
                FileManager.default.currentDirectoryPath + "/Resources/Drivers/" + filename,
                FileManager.default.currentDirectoryPath + "/../" + filename
            ]
            if let candidate = candidates.first(where: { FileManager.default.fileExists(atPath: $0) }) {
                return candidate
            }

            throw NSError(
                domain: "HP1020PrinterApp.DriverAssets",
                code: 1,
                userInfo: [NSLocalizedDescriptionKey: "The bundled driver file \(filename) is missing. Reinstall the HP1020 Printer app."]
            )
        }

        return try DriverAssets(
            ppd: path("HP LaserJet 1022", extension: "gz"),
            rasterFilter: path("rasterToHPZJS"),
            commandFilter: path("commandToHPZJS"),
            firmware: path("hp1020", extension: "acl"),
            icon: path("AppIcon", extension: "icns", subdirectory: nil)
        )
    }
}
