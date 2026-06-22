import Foundation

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

        message = "Printer list refreshed."
    }

    func loadJobs() async {
        let result = try? await CommandRunner.run("/usr/bin/lpstat -W not-completed -l -o")
        jobs = parsePrintJobs(result?.output ?? "")
    }

    func reconnectHP1020() {
        Task { await runAdminAction("Reconnecting HP LaserJet 1020 Plus...") {
            let ppd = Self.ppdPath()
            let command = """
            set -e
            uri=$(/usr/sbin/lpinfo -v | /usr/bin/grep -i '\(hp1020USBNeedle)' | /usr/bin/head -n 1 | /usr/bin/sed 's/^direct //')
            test -n "$uri"
            /usr/sbin/lpadmin -x \(CommandRunner.shellQuote(managedQueueName)) 2>/dev/null || true
            /bin/sleep 0.5
            /usr/sbin/lpadmin -p \(CommandRunner.shellQuote(managedQueueName)) -E -v "$uri" -P \(CommandRunner.shellQuote(ppd)) -D \(CommandRunner.shellQuote(managedPrinterDisplayName))
            /usr/sbin/lpadmin -d \(CommandRunner.shellQuote(managedQueueName))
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
            try await CommandRunner.runWithAdminFallback("/usr/sbin/cupsenable \(CommandRunner.shellQuote(printer.name))")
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
        message = newFiles.isEmpty ? "Selected file(s) are already in the queue." : "Added \(newFiles.count) file(s) to the print queue."
    }

    func removeQueuedFile(_ file: QueuedPrintFile) {
        queuedPrintFiles.removeAll { $0.id == file.id }
        message = "Cancelled \(file.fileName)."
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
        printSettings = PrintSettings(printerID: selectedPrinter?.id ?? selectedPrinterID)
        isPrintSettingsPresented = true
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
            let options = lpOptions(for: settings)
            let command = "/usr/bin/lp -d \(CommandRunner.shellQuote(printer.name)) \(options) \(files)"

            do {
                let result = try await CommandRunner.run(command)
                if result.status == 0 {
                    message = "Sent \(filePaths.count) file(s) to \(printer.displayName)."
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

    private func lpOptions(for settings: PrintSettings) -> String {
        var options = ["-n", "\(max(settings.copies, 1))"]

        if let orientation = settings.orientation.lpOption {
            options += ["-o", orientation]
        }

        let trimmedPageRange = settings.pageRange.trimmingCharacters(in: .whitespacesAndNewlines)
        if !trimmedPageRange.isEmpty {
            options += ["-P", CommandRunner.shellQuote(trimmedPageRange)]
        }

        if settings.fitToPage {
            options += ["-o", "fit-to-page"]
        }

        if settings.collate {
            options += ["-o", "Collate=True"]
        }

        return options.joined(separator: " ")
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

        printer.isShared = options.contains("printer-is-shared=true")
        printer.isEnabled = !status.localizedCaseInsensitiveContains("disabled")
        printer.isConnected = !options.isEmpty && !isOffline

        if options.isEmpty {
            printer.status = "Status unavailable"
        } else if isOffline {
            printer.status = "Offline (USB disconnected)"
        } else if let line = status.split(separator: "\n").first {
            printer.status = String(line).replacingOccurrences(of: "printer \(printer.name) ", with: "")
        }
    }

    private func optionValues(_ key: String, in options: String) -> Set<String> {
        Set(
            optionValue(key, in: options)
                .split(separator: ",")
                .map { $0.trimmingCharacters(in: .whitespacesAndNewlines).lowercased() }
                .filter { !$0.isEmpty }
        )
    }

    private static func ppdPath() -> String {
        if let bundled = Bundle.main.url(forResource: "HP LaserJet 1022", withExtension: "gz", subdirectory: "Drivers") {
            return bundled.path
        }

        let local = FileManager.default.currentDirectoryPath + "/../hp1020-driver-mac/HP LaserJet 1022.gz"
        if FileManager.default.fileExists(atPath: local) {
            return local
        }

        return "/Library/Printers/PPDs/Contents/Resources/HP LaserJet 1022.gz"
    }
}
