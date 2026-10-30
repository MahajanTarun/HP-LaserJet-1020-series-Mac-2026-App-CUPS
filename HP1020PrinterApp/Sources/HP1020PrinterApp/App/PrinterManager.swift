import Foundation
import AppKit

@MainActor
final class PrinterManager: ObservableObject {
    @Published var printers: [PrinterInfo] = []
    @Published var jobs: [PrintJob] = []
    @Published var selectedPrinterID = managedQueueName
    @Published var isBusy = false
    @Published var processingMessage: String?
    @Published var isDropTargeted = false
    @Published var message = "Ready."
    @Published var queuedPrintFiles: [QueuedPrintFile] = []
    @Published var pendingPrintURLs: [URL] = []
    @Published var printSettings = PrintSettings()
    @Published var isPrintSettingsPresented = false
    @Published var lanHostName = ""
    @Published var lanIPAddress = ""
    private var liveStatusTask: Task<Void, Never>?

    var selectedPrinter: PrinterInfo? {
        printers.first { $0.id == selectedPrinterID } ?? printers.first
    }

    var pendingPrintFileNames: [String] {
        pendingPrintURLs.map { $0.lastPathComponent }
    }

    var queuedPrintFileURLs: [URL] {
        queuedPrintFiles.filter(\.isPrintable).map(\.url)
    }

    var processingOverlayMessage: String? {
        if let processingMessage {
            return processingMessage
        }

        return isBusy ? message : nil
    }

    func refresh() {
        Task {
            await loadNetworkIdentity()
            await loadPrinters()
            await loadJobs()
        }
    }

    func startLiveStatusPolling() {
        guard liveStatusTask == nil else { return }

        liveStatusTask = Task { [weak self] in
            await self?.refreshLivePrinterStatus()

            while !Task.isCancelled {
                try? await Task.sleep(nanoseconds: 3_000_000_000)
                if Task.isCancelled { break }
                await self?.refreshLivePrinterStatus()
            }
        }
    }

    func stopLiveStatusPolling() {
        liveStatusTask?.cancel()
        liveStatusTask = nil
    }

    func refreshLivePrinterStatus() async {
        guard !isBusy, !printers.isEmpty else { return }

        var updated = printers
        for index in updated.indices {
            let printerName = updated[index].name
            let quotedName = CommandRunner.shellQuote(printerName)
            async let optionsResult = try? CommandRunner.run("/usr/bin/lpoptions -p \(quotedName)")
            async let statusResult = try? CommandRunner.run("/usr/bin/lpstat -p \(quotedName)")

            let options = await optionsResult?.output ?? ""
            let status = await statusResult?.output ?? ""
            applyLiveStatus(options: options, status: status, to: &updated[index])
        }

        printers = updated
    }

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
        let ip = try? await CommandRunner.run("/sbin/ifconfig en0 | /usr/bin/awk '/inet / {print $2; exit}'")

        lanHostName = host?.output.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
        lanIPAddress = ip?.output.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
    }

    func loadPrinters() async {
        isBusy = true
        defer { isBusy = false }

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
                    status: "No local CUPS queue found",
                    isEnabled: false,
                    isConnected: false,
                    isShared: false,
                    deviceURI: nil,
                    isManagedHP1020: true
                )
            ]
        } else {
            for index in parsed.indices {
                let printerName = parsed[index].name
                let quotedName = CommandRunner.shellQuote(printerName)
                async let optionsResult = try? CommandRunner.run("/usr/bin/lpoptions -p \(quotedName)")
                async let statusResult = try? CommandRunner.run("/usr/bin/lpstat -p \(quotedName)")

                let options = await optionsResult?.output ?? ""
                let status = await statusResult?.output ?? ""
                applyLiveStatus(options: options, status: status, to: &parsed[index])
            }
        }

        printers = parsed
        if !printers.contains(where: { $0.id == selectedPrinterID }) {
            selectedPrinterID = printers.first?.id ?? managedQueueName
        }
        if !printers.contains(where: { $0.id == printSettings.printerID }) {
            printSettings.printerID = selectedPrinterID
        }

        message = "Printer list refreshed."
    }

    func loadJobs() async {
        let result = try? await CommandRunner.run("/usr/bin/lpstat -W not-completed -l -o")
        jobs = parsePrintJobs(result?.output ?? "")
    }

    func reconnectHP1020() {
        Task { await runAdminAction("Reconnecting HP LaserJet 1020 Plus...") {
            let assets = try Self.driverAssets()
            let command = """
            set -e
            uri=$(/usr/sbin/lpinfo -v | /usr/bin/grep -i '\(hp1020USBNeedle)' | /usr/bin/head -n 1 | /usr/bin/sed 's/^direct //')
            if test -z "$uri"; then
              echo "HP LaserJet 1020 USB device was not found. Check its power and USB cable." >&2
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
            return try await CommandRunner.runWithAdminFallback(command)
        }}
    }

    func disconnect(_ printer: PrinterInfo) {
        Task { await runAdminAction("Removing \(printer.displayName)...") {
            try await CommandRunner.runWithAdminFallback("/usr/sbin/lpadmin -x \(CommandRunner.shellQuote(printer.name))")
        }}
    }

    func setSharing(_ enabled: Bool, for printer: PrinterInfo) {
        cancelPendingPrintJob()

        Task { await runAdminAction(enabled ? "Enabling LAN sharing..." : "Disabling LAN sharing...") {
            await self.loadNetworkIdentity()
            let shared = enabled ? "true" : "false"
            let cupsctl = enabled ? "/usr/sbin/cupsctl --share-printers --remote-any" : "/usr/bin/true"
            let command = """
            \(cupsctl)
            /usr/sbin/lpadmin -p \(CommandRunner.shellQuote(printer.name)) -o printer-is-shared=\(shared)
            /usr/sbin/cupsenable \(CommandRunner.shellQuote(printer.name)) 2>/dev/null || true
            /usr/sbin/cupsaccept \(CommandRunner.shellQuote(printer.name)) 2>/dev/null || true
            """
            return try await CommandRunner.runWithAdminFallback(command)
        }}
    }

    func cancelJob(_ job: PrintJob) {
        jobs.removeAll { $0.id == job.id }
        message = "Cancelling \(job.id)..."

        Task {
            await runJobAction {
                try await CommandRunner.run("/usr/bin/cancel \(CommandRunner.shellQuote(job.id))")
            }
        }
    }

    func holdJob(_ job: PrintJob) {
        updateJob(job) { $0.state = "Paused" }
        message = "Pausing \(job.id)..."

        Task {
            await runJobAction {
                try await CommandRunner.run("/usr/bin/lp -i \(CommandRunner.shellQuote(job.id)) -H hold")
            }
        }
    }

    func resumeJob(_ job: PrintJob) {
        updateJob(job) { $0.state = "Resuming..." }
        message = "Resuming \(job.id)..."

        Task {
            await runJobAction {
                try await CommandRunner.run("/usr/bin/lp -i \(CommandRunner.shellQuote(job.id)) -H resume")
            }
        }
    }

    func pauseQueue(_ printer: PrinterInfo) {
        Task { await runAdminAction("Pausing \(printer.displayName)...") {
            try await CommandRunner.runWithAdminFallback("/usr/sbin/cupsdisable \(CommandRunner.shellQuote(printer.name))")
        }}
    }

    func resumeQueue(_ printer: PrinterInfo) {
        Task { await runAdminAction("Resuming \(printer.displayName)...") {
            let queue = CommandRunner.shellQuote(printer.name)
            return try await CommandRunner.runWithAdminFallback("/usr/sbin/cupsaccept \(queue) && /usr/sbin/cupsenable \(queue)")
        }}
    }

    func printFiles(_ urls: [URL]) {
        addFilesToQueue(urls)
    }

    func addFilesToQueue(_ urls: [URL]) {
        let filePaths = urls.map(\.path).filter { !$0.isEmpty }
        guard !filePaths.isEmpty else {
            message = "No printable files were selected."
            return
        }

        let existingPaths = Set(queuedPrintFiles.map(\.filePath))
        let newFiles = urls
            .filter { !$0.path.isEmpty }
            .filter { !existingPaths.contains($0.path) }
            .map { QueuedPrintFile(url: $0) }

        queuedPrintFiles.append(contentsOf: newFiles)
        let unsupportedCount = newFiles.filter { !$0.isSupported }.count
        if newFiles.isEmpty {
            message = "Selected file(s) are already in the queue."
        } else if unsupportedCount > 0 {
            message = "Added \(newFiles.count) file(s). \(unsupportedCount) must be converted to PDF or an image before printing."
        } else {
            message = "Added \(newFiles.count) file(s) to the print queue."
        }
    }

    func removeQueuedFile(_ file: QueuedPrintFile) {
        queuedPrintFiles.removeAll { $0.id == file.id }
        message = "Cancelled \(file.fileName)."
    }

    func moveQueuedFile(_ file: QueuedPrintFile, by offset: Int) {
        guard let source = queuedPrintFiles.firstIndex(where: { $0.id == file.id }) else { return }
        let destination = min(max(source + offset, queuedPrintFiles.startIndex), queuedPrintFiles.index(before: queuedPrintFiles.endIndex))
        guard source != destination else { return }
        let movedFile = queuedPrintFiles.remove(at: source)
        queuedPrintFiles.insert(movedFile, at: destination)
        message = "Updated print order."
    }

    func previewQueuedFile(_ file: QueuedPrintFile) {
        guard FileManager.default.fileExists(atPath: file.filePath) else {
            message = "The selected document is no longer available."
            return
        }
        NSWorkspace.shared.open(file.url)
        message = "Opened \(file.fileName) for preview."
    }

    func pauseQueuedFile(_ file: QueuedPrintFile) {
        updateQueuedFile(file) { $0.isPaused = true }
        message = "Paused \(file.fileName)."
    }

    func resumeQueuedFile(_ file: QueuedPrintFile) {
        updateQueuedFile(file) { $0.isPaused = false }
        message = "Resumed \(file.fileName)."
    }

    func clearQueuedFiles() {
        queuedPrintFiles.removeAll()
        message = "Print queue cleared."
    }

    func printQueuedFiles() {
        guard !queuedPrintFiles.isEmpty else {
            message = "No files are queued for printing."
            return
        }

        guard !queuedPrintFileURLs.isEmpty else {
            message = queuedPrintFiles.allSatisfy(\.isPaused) ? "All queued files are paused." : "No ready files are available to print."
            return
        }

        pendingPrintURLs = queuedPrintFileURLs
        printSettings.printerID = selectedPrinter?.id ?? selectedPrinterID
        submitPendingPrintJob()
    }

    func cancelPendingPrintJob() {
        pendingPrintURLs = []
        isPrintSettingsPresented = false
    }

    func submitPendingPrintJob() {
        selectedPrinterID = printSettings.printerID
        guard let printer = selectedPrinter else { return }
        let filePaths = pendingPrintURLs.map(\.path).filter { !$0.isEmpty }
        guard !filePaths.isEmpty else {
            message = "No printable files were selected."
            return
        }

        let submittedURLs = pendingPrintURLs
        let settings = printSettings
        setQueuedFilesSubmitting(submittedURLs, true)
        pendingPrintURLs = []
        isPrintSettingsPresented = false
        let progress = "Sending \(filePaths.count) file(s) to \(printer.displayName)..."
        message = progress
        processingMessage = progress

        Task {
            defer { processingMessage = nil }

            let files = filePaths.map(CommandRunner.shellQuote).joined(separator: " ")
            let options = makeLPOptions(for: settings)
            let command = "/usr/bin/lp -d \(CommandRunner.shellQuote(printer.name)) \(options) \(files)"

            do {
                let result = try await CommandRunner.run(command)
                if result.status == 0 {
                    message = "Queued \(filePaths.count) file(s) for \(printer.displayName)."
                    removeSubmittedQueuedFiles(submittedURLs)
                } else {
                    setQueuedFilesSubmitting(submittedURLs, false)
                    message = cleanError(result)
                }
            } catch {
                setQueuedFilesSubmitting(submittedURLs, false)
                message = error.localizedDescription
            }

            await loadJobs()
            await refreshLivePrinterStatus()
        }
    }

    private func removeSubmittedQueuedFiles(_ urls: [URL]) {
        let submittedPaths = Set(urls.map(\.path))
        queuedPrintFiles.removeAll { submittedPaths.contains($0.filePath) }
    }

    private func setQueuedFilesSubmitting(_ urls: [URL], _ isSubmitting: Bool) {
        let submittedPaths = Set(urls.map(\.path))
        for index in queuedPrintFiles.indices where submittedPaths.contains(queuedPrintFiles[index].filePath) {
            queuedPrintFiles[index].isSubmitting = isSubmitting
            if isSubmitting {
                queuedPrintFiles[index].isPaused = false
            }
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

    private func runAdminAction(_ progress: String, action: @escaping () async throws -> CommandResult) async {
        isBusy = true
        processingMessage = progress
        message = progress
        defer {
            isBusy = false
            processingMessage = nil
        }

        do {
            let result = try await action()
            if result.status == 0 {
                message = "Done."
            } else {
                message = cleanError(result)
            }
        } catch {
            message = error.localizedDescription
        }

        await loadPrinters()
        await loadJobs()
    }

    private func runJobAction(_ action: @escaping () async throws -> CommandResult) async {
        processingMessage = message
        defer { processingMessage = nil }

        do {
            let result = try await action()
            if result.status == 0 {
                message = "Done."
            } else {
                message = cleanError(result)
            }
        } catch {
            message = error.localizedDescription
        }

        await loadJobs()
        await refreshLivePrinterStatus()
    }

    private func cleanError(_ result: CommandResult) -> String {
        let text = [result.error, result.output]
            .joined(separator: "\n")
            .trimmingCharacters(in: .whitespacesAndNewlines)
        return text.isEmpty ? "Command failed with status \(result.status)." : text
    }

    private func optionValue(_ key: String, in options: String) -> String {
        options
            .split(separator: " ")
            .first { $0.hasPrefix("\(key)=") }
            .map { String($0.dropFirst(key.count + 1)) } ?? ""
    }

    private func applyLiveStatus(options: String, status: String, to printer: inout PrinterInfo) {
        let reasons = optionValues("printer-state-reasons", in: options)
        let isOffline = reasons.contains("offline-report") || status.localizedCaseInsensitiveContains("offline")
        let hasMissingSoftware = status.localizedCaseInsensitiveContains("not available")
            || status.localizedCaseInsensitiveContains("software missing")
            || reasons.contains { $0.contains("missing") || $0.contains("filter") }
        let attentionMessage = printerAttentionMessage(for: reasons)

        printer.isShared = options.contains("printer-is-shared=true")
        printer.isEnabled = !status.localizedCaseInsensitiveContains("disabled")
        printer.isConnected = !options.isEmpty && !isOffline && !hasMissingSoftware && attentionMessage == nil

        if options.isEmpty {
            printer.status = "Status unavailable"
        } else if hasMissingSoftware {
            printer.status = "Printer software needs repair. Click Connect / Reconnect."
        } else if isOffline {
            printer.status = "Offline (USB disconnected)"
        } else if let attentionMessage {
            printer.status = attentionMessage
        } else if let line = status.split(separator: "\n").first {
            printer.status = String(line).replacingOccurrences(of: "printer \(printer.name) ", with: "")
        }
    }

    private func printerAttentionMessage(for reasons: Set<String>) -> String? {
        if reasons.contains(where: { $0.contains("media-empty") }) {
            return "Load paper"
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
                userInfo: [NSLocalizedDescriptionKey: "The bundled driver asset \(filename) is missing. Reinstall the HP1020 Printer app."]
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
