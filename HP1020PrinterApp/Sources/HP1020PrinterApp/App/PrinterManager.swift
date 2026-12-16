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
    /// A document the printer has received but not printed yet (it is waiting for paper).
    @Published private(set) var heldDocument: HeldDocument?
    @Published var isConfirmingReprint = false
    @Published var pendingSecondPass: PendingSecondPass?
    /// The last time the macOS print queue was read, and whether it could be read.
    @Published private(set) var queueCheck: QueueCheck = .notChecked
    @Published private(set) var isCheckingQueue = false

    enum QueueCheck: Equatable {
        case notChecked
        case succeeded(Date)
        case failed(Date, String)
    }

    private struct TrackedJob {
        let title: String
        let printerName: String
        /// Sent with Paper Source = Manual Feed: "media-empty" then means the printer
        /// is waiting for a sheet in the manual slot.
        let manualFeed: Bool
        let isHP1020: Bool
    }

    /// Jobs this app submitted, keyed by CUPS job ID. `lpstat` doesn't report titles.
    private var trackedJobs: [String: TrackedJob] = [:]
    /// Silent printer-status queries in the CUPS queue, with the time each was sent.
    private var statusCheckJobs: [String: Date] = [:]
    private var lastStatusCheck = Date.distantPast
    private var statusChecksDisabled = false
    private var heldCheckDeadline = Date.distantPast
    /// nil until the USB bus has been looked at once.
    private var usbAttached: Bool?
    /// Jobs this app put on hold because the printer was off, so each is held only once:
    /// if the user releases one, it is theirs to print.
    private var autoHeldJobIDs: Set<String> = []
    /// A waiting job is put on hold once the printer has been off this long.
    private static let absentPrinterHoldDelay: TimeInterval = 10 * 60

    private static let settingsKey = "PrintSettings.v1"

    init() {
        if let data = UserDefaults.standard.data(forKey: Self.settingsKey),
           var saved = try? JSONDecoder().decode(PrintSettings.self, from: data) {
            // Manual Feed is a per-print choice. Left switched on from last time, every
            // document would silently wait inside the printer for a hand-fed sheet.
            saved.paperSource = .tray
            printSettings = saved
        } else {
            printSettings = PrintSettings()
        }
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
            await refreshUSBState()
            await loadJobs()
            await loadPrinters()
            message = "Printer status refreshed."
            if heldDocument != nil { checkHeldDocumentNow() }
        }
    }

    // MARK: - Live status

    func startLiveStatusPolling() {
        guard liveStatusTask == nil else { return }

        liveStatusTask = Task { [weak self] in
            while !Task.isCancelled {
                await self?.pollOnce()
                try? await Task.sleep(nanoseconds: 3_000_000_000)
            }
        }
    }

    func stopLiveStatusPolling() {
        liveStatusTask?.cancel()
        liveStatusTask = nil
    }

    private func pollOnce() async {
        await refreshUSBState()
        // Jobs first: the printer status below is interpreted in the light of active jobs.
        await loadJobs()
        await holdJobsWaitingForAbsentPrinter()
        await refreshLivePrinterStatus()
        await monitorHeldDocument()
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

    /// Reads every waiting job from the macOS print queue. Returns false when the queue
    /// couldn't be read — then the job list is left as it was and must not be trusted.
    @discardableResult
    func loadJobs() async -> Bool {
        // C locale, so `PrintJob.submittedDate` can read the submission time.
        let result: CommandResult
        do {
            result = try await CommandRunner.run("LC_ALL=C /usr/bin/lpstat -W not-completed -l -o")
        } catch {
            queueCheck = .failed(Date(), error.localizedDescription)
            return false
        }
        guard result.status == 0 else {
            queueCheck = .failed(Date(), cleanError(result))
            return false
        }
        queueCheck = .succeeded(Date())

        var parsed = parsePrintJobs(result.output)
        let activeIDs = Set(parsed.map(\.id))
        autoHeldJobIDs.formIntersection(activeIDs)

        // The app's own status queries are not documents; keep them out of the list.
        parsed.removeAll { statusCheckJobs[$0.id] != nil }
        for index in parsed.indices {
            if let tracked = trackedJobs[parsed[index].id] {
                parsed[index].title = tracked.title
            }
        }
        if parsed != jobs {
            jobs = parsed
        }

        // Take finished jobs out of the books before the first `await`, so an overlapping
        // refresh can't report the same job twice.
        let finishedChecks = statusCheckJobs.keys.filter { !activeIDs.contains($0) }
        finishedChecks.forEach { statusCheckJobs.removeValue(forKey: $0) }
        let finishedJobs = trackedJobs.filter { !activeIDs.contains($0.key) }
        finishedJobs.keys.forEach { trackedJobs.removeValue(forKey: $0) }

        if !finishedChecks.isEmpty {
            await reevaluateHeldDocument()
        }
        for (id, job) in finishedJobs.sorted(by: { $0.key.localizedStandardCompare($1.key) == .orderedAscending }) {
            await jobDidLeaveQueue(id, job)
        }
        return true
    }

    // MARK: - Queue check

    /// Reads the print queue right now and says plainly whether anything is waiting to
    /// print — so nothing old comes out when the printer is switched on.
    func checkQueueNow() {
        guard !isCheckingQueue else { return }
        isCheckingQueue = true
        message = "Checking the print queue…"
        Task {
            defer { isCheckingQueue = false }
            // Long enough for the spinner to register as a real check.
            async let pause: Void = Task.sleep(nanoseconds: 400_000_000)
            await refreshUSBState()
            let succeeded = await loadJobs()
            await loadPrinters()
            try? await pause

            guard succeeded else {
                if case .failed(_, let reason) = queueCheck {
                    showError("Couldn't check the print queue", "macOS didn't answer: \(reason). Until it does, the app can't tell whether anything is waiting to print.")
                }
                return
            }
            message = queueSummary(at: Date())
        }
    }

    /// "Checked 12:41:05 — nothing is waiting to print." and the like.
    func queueSummary(at date: Date) -> String {
        let time = date.formatted(date: .omitted, time: .standard)
        let printer = selectedPrinter
        let waiting = printer.map { jobs(for: $0) } ?? jobs
        let others = jobs.count - waiting.count
        var parts: [String] = []
        if waiting.isEmpty {
            parts.append("nothing is waiting to print")
        } else {
            let stale = waiting.filter { $0.isStale(at: date) }.count
            let held = waiting.filter(\.isHeld).count
            var text = waiting.count == 1 ? "1 document is waiting" : "\(waiting.count) documents are waiting"
            var details: [String] = []
            if held > 0 { details.append("\(held) on hold") }
            if stale > 0 { details.append("\(stale) old") }
            if !details.isEmpty { text += " (\(details.joined(separator: ", ")))" }
            parts.append(text)
        }
        if others > 0 {
            parts.append("\(others) on other printers")
        }
        if let held = heldDocument {
            parts.append("\(held.title) may still be inside the printer")
        }
        if pendingSecondPass != nil {
            parts.append("side 2 of a two-sided print is waiting for you")
        }
        return "Checked \(time) — " + parts.joined(separator: "; ") + "."
    }

    /// CUPS removes a job once all of its data is inside the printer — which is not the
    /// same as the paper having come out. Work out what really happened.
    private func jobDidLeaveQueue(_ id: String, _ job: TrackedJob) async {
        switch await CUPSQueries.outcome(ofJob: id) {
        case .canceled:
            message = "Cancelled \(job.title)."
        case .aborted:
            showError(
                "Couldn't print \(job.title)",
                "macOS stopped this job because the printer driver reported an error. Check the printer, then print the document again."
            )
        case .completed, .unknown:
            guard job.isHP1020, let reasons = await stateReasons(for: job.printerName) else {
                message = "Finished printing \(job.title)."
                return
            }
            if let attention = printerAttention(for: reasons, manualFeed: job.manualFeed), attention.holdsPages {
                heldDocument = HeldDocument(
                    title: job.title,
                    printerName: job.printerName,
                    manualFeed: job.manualFeed,
                    attention: attention,
                    since: Date()
                )
                heldCheckDeadline = Date().addingTimeInterval(Self.heldCheckWindow)
                lastStatusCheck = Date()
                statusChecksDisabled = false
                message = "\(job.title) was sent, but hasn't printed yet: \(attention.title)."
            } else {
                // A clean finish means nothing older can still be waiting either.
                if heldDocument?.printerName == job.printerName {
                    heldDocument = nil
                }
                message = "Finished printing \(job.title)."
            }
        }
    }

    // MARK: - Documents held inside the printer

    /// How long the app keeps asking the printer by itself whether a held document printed.
    private static let heldCheckWindow: TimeInterval = 10 * 60

    /// The user says the held document came out (or no longer matters).
    func dismissHeldDocument() {
        guard let held = heldDocument else { return }
        heldDocument = nil
        message = "Okay — no longer waiting for \(held.title)."
        Task { await refreshLivePrinterStatus() }
    }

    /// Ask the printer right now whether it is still waiting.
    func checkHeldDocumentNow() {
        guard heldDocument != nil else { return }
        statusChecksDisabled = false
        heldCheckDeadline = Date().addingTimeInterval(Self.heldCheckWindow)
        lastStatusCheck = .distantPast
        message = "Checking the printer…"
        Task { await monitorHeldDocument() }
    }

    private func monitorHeldDocument() async {
        // A status query that never comes back must not block the queue.
        for (id, sentAt) in statusCheckJobs where Date().timeIntervalSince(sentAt) > 45 {
            statusCheckJobs.removeValue(forKey: id)
            _ = try? await CommandRunner.run("/usr/bin/cancel \(CommandRunner.shellQuote(id))")
            if usbAttached != false {
                statusChecksDisabled = true
            }
        }

        guard let held = heldDocument, !isBusy, processingMessage == nil else { return }
        // Ask every 10 seconds at first, then every 30.
        let interval: TimeInterval = Date().timeIntervalSince(held.since) < 120 ? 10 : 30
        guard !statusChecksDisabled,
              statusCheckJobs.isEmpty,
              trackedJobs.isEmpty,
              usbAttached != false,
              Date() < heldCheckDeadline,
              Date().timeIntervalSince(lastStatusCheck) >= interval,
              let printer = printers.first(where: { $0.name == held.printerName }),
              printer.isEnabled,
              jobs(for: printer).isEmpty
        else { return }

        lastStatusCheck = Date()
        if let id = await CUPSQueries.submitStatusCheck(queue: held.printerName) {
            statusCheckJobs[id] = Date()
        }
    }

    private func reevaluateHeldDocument() async {
        guard var held = heldDocument, let reasons = await stateReasons(for: held.printerName) else { return }
        // Something may have changed while the printer state was being read.
        guard heldDocument == held else { return }

        if let attention = printerAttention(for: reasons, manualFeed: held.manualFeed), attention.holdsPages {
            if attention != held.attention {
                held.attention = attention
                heldDocument = held
            }
        } else {
            heldDocument = nil
            message = "\(held.title) has printed."
        }
        await refreshLivePrinterStatus()
    }

    private func stateReasons(for printerName: String) async -> Set<String>? {
        guard let result = try? await CommandRunner.run("/usr/bin/lpoptions -p \(CommandRunner.shellQuote(printerName))"),
              result.status == 0, !result.output.isEmpty
        else { return nil }
        return optionValues("printer-state-reasons", in: result.output)
    }

    // MARK: - USB connection

    private func refreshUSBState() async {
        guard printers.contains(where: { $0.isManagedHP1020 }) else { return }
        let attached = await Task.detached { USBPrinterProbe.isAttached() }.value
        let previous = usbAttached
        usbAttached = attached
        guard let previous, previous != attached else { return }

        if attached {
            await printerDidAttach()
        } else if !isBusy {
            message = "The printer was switched off or unplugged."
        }
    }

    private func printerDidAttach() async {
        // Let the printer finish enumerating before talking to it.
        try? await Task.sleep(nanoseconds: 1_500_000_000)
        let snapshot = await Task.detached { USBPrinterProbe.snapshot() }.value

        guard let held = heldDocument else {
            if !isBusy { message = "The printer is connected." }
            announceLeftOverJobs()
            return
        }
        if snapshot.firmwareLoaded == false {
            // The firmware lives in RAM, so its absence proves the printer lost power —
            // and with it every page it was holding.
            heldDocument = nil
            message = "The printer was restarted, so \(held.title) was discarded. Print it again if you still need it."
        } else {
            // After a USB reconnect the 1020 stops waiting and prints what it holds from
            // the main tray. Give it a few seconds, then ask whether it did.
            statusChecksDisabled = false
            heldCheckDeadline = Date().addingTimeInterval(Self.heldCheckWindow)
            lastStatusCheck = Date().addingTimeInterval(-4)
            message = "The printer is connected again — checking whether \(held.title) printed…"
        }
    }

    /// Right after power-on the 1020 has no firmware. Sending page data in the same breath
    /// as the firmware can lose the page, so load the firmware first and let it start up.
    private func loadFirmwareIfNeeded(for printer: PrinterInfo) async {
        guard printer.isManagedHP1020, printer.isEnabled, jobs(for: printer).isEmpty else { return }
        let snapshot = await Task.detached { USBPrinterProbe.snapshot() }.value
        guard snapshot.isAttached, snapshot.firmwareLoaded == false else { return }

        processingMessage = "Starting the printer…"
        guard let id = await CUPSQueries.submitStatusCheck(queue: printer.name) else { return }
        statusCheckJobs[id] = Date()

        for _ in 0..<40 {
            try? await Task.sleep(nanoseconds: 1_000_000_000)
            await loadJobs()
            if statusCheckJobs[id] == nil { break }
        }
        let after = await Task.detached { USBPrinterProbe.snapshot() }.value
        if after.firmwareLoaded == true {
            try? await Task.sleep(nanoseconds: 3_000_000_000)
        }
    }

    // MARK: - Printer administration

    func reconnectHP1020() {
        Task { await runAdminAction("Connecting HP LaserJet 1020…", successMessage: "HP LaserJet 1020 is connected and set as the default printer.") {
            let assets = try Self.driverAssets()

            // HP's driver programs are Intel-only; on Apple silicon they need Rosetta.
            let rosetta = try await CommandRunner.run("""
            if [ "$(/usr/sbin/sysctl -n hw.optional.arm64 2>/dev/null)" = 1 ] && ! /usr/bin/arch -x86_64 /usr/bin/true 2>/dev/null; then exit 3; fi
            """)
            guard rosetta.status != 3 else {
                return CommandResult(
                    output: "",
                    error: "The HP LaserJet 1020 driver needs Rosetta on this Mac. Open Terminal, run “softwareupdate --install-rosetta”, then click Connect Printer again.",
                    status: 3
                )
            }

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
            let result = try await CommandRunner.runWithAdminFallback("/usr/sbin/lpadmin -x \(CommandRunner.shellQuote(printer.name))")
            if result.status == 0 {
                // Removing the queue cancels its jobs; forget them so they aren't reported.
                self.forgetJobs(onPrinter: printer.name)
            }
            return result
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
        trackedJobs.removeValue(forKey: job.id)
        Task {
            // CUPS sometimes refuses to let the owner cancel a job (HTTP 403, for example
            // for jobs that arrived through printer sharing); fall back to an administrator.
            await runJobAction(successMessage: "Cancelled \(job.title).") {
                try await CommandRunner.runWithAdminFallback("/usr/bin/cancel \(CommandRunner.shellQuote(job.id))")
            }
        }
    }

    func cancelAllJobs(for printer: PrinterInfo) {
        cancelJobs(jobs(for: printer), successMessage: "Cancelled all jobs on \(printer.displayName).")
    }

    func cancelStaleJobs(for printer: PrinterInfo) {
        let stale = jobs(for: printer).filter { $0.isStale() }
        cancelJobs(stale, successMessage: stale.count == 1 ? "Cancelled 1 old job." : "Cancelled \(stale.count) old jobs.")
    }

    private func cancelJobs(_ jobsToCancel: [PrintJob], successMessage: String) {
        let ids = jobsToCancel.map(\.id)
        guard !ids.isEmpty else { return }
        jobs.removeAll { ids.contains($0.id) }
        ids.forEach { trackedJobs.removeValue(forKey: $0) }
        // Cancel by job ID: `cancel -a` is a printer-operator request that CUPS always
        // refuses without an administrator, while each job can usually be cancelled by its owner.
        let command = "/usr/bin/cancel " + ids.map(CommandRunner.shellQuote).joined(separator: " ")
        Task {
            await runJobAction(successMessage: successMessage) {
                try await CommandRunner.runWithAdminFallback(command)
            }
        }
    }

    /// While the printer is off, CUPS keeps a document waiting and prints it the moment
    /// the printer comes back — possibly days later. Hold such documents instead, so
    /// reconnecting the printer never prints something old by surprise.
    private func holdJobsWaitingForAbsentPrinter() async {
        guard usbAttached == false, !isBusy,
              let printer = printers.first(where: { $0.isManagedHP1020 })
        else { return }

        let now = Date()
        let waiting = jobs(for: printer).filter { job in
            !job.isHeld
                && !autoHeldJobIDs.contains(job.id)
                && (job.age(at: now) ?? 0) > Self.absentPrinterHoldDelay
        }
        guard !waiting.isEmpty else { return }

        waiting.forEach { autoHeldJobIDs.insert($0.id) }
        var held = 0
        for job in waiting {
            let result = try? await CommandRunner.run("/usr/bin/lp -i \(CommandRunner.shellQuote(job.id)) -H hold")
            if result?.status == 0 { held += 1 }
        }
        guard held > 0 else { return }
        message = held == 1
            ? "The printer is off, so 1 waiting document was put on hold. Release it when you want it printed."
            : "The printer is off, so \(held) waiting documents were put on hold. Release them when you want them printed."
        await loadJobs()
    }

    /// Point out documents that have been waiting for a long time when the printer comes back.
    private func announceLeftOverJobs() {
        guard let printer = printers.first(where: { $0.isManagedHP1020 }) else { return }
        let stale = jobs(for: printer).filter { $0.isStale() }
        guard !stale.isEmpty else { return }
        let oldest = stale.compactMap(\.submittedDate).min()
        let since = oldest.map { " since \($0.formatted(.dateTime.month(.abbreviated).day()))" } ?? ""
        message = stale.count == 1
            ? "1 old document has been waiting\(since). Release or cancel it under Printing Now."
            : "\(stale.count) old documents have been waiting\(since). Release or cancel them under Printing Now."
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

    func printQueuedFiles(confirmedReprint: Bool = false) {
        guard let printer = printers.first(where: { $0.id == printSettings.printerID }) ?? selectedPrinter, !printer.needsSetup else {
            showError("No printer", "Connect the HP LaserJet 1020 first.")
            return
        }
        guard processingMessage == nil, !isBusy else { return }

        // A switched-off 1020 loses its firmware. A job left waiting in the queue is sent
        // the instant the printer powers up — before the firmware — and is then lost.
        if printer.isManagedHP1020, printer.deviceURI?.hasPrefix("usb:") != false, !USBPrinterProbe.isAttached() {
            usbAttached = false
            showError(
                "The printer is off or unplugged",
                "Switch the HP LaserJet 1020 on, check the USB cable and wait for its lights to settle, then click Print again. Your documents stay in the list."
            )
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
        guard !filesToPrint.isEmpty else {
            message = isConvertingDocuments ? "Still preparing documents — try again in a moment." : "There are no documents ready to print."
            return
        }

        let plan: PrintPlan
        do {
            plan = try makePrintPlan(filesToPrint, settings: printSettings, isHP1020: printer.isManagedHP1020)
        } catch {
            showError("Can't print yet", error.localizedDescription)
            return
        }

        // The printer still holds an earlier document: printing again would produce it twice.
        if heldDocument?.printerName == printer.name, !confirmedReprint {
            isConfirmingReprint = true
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

            await loadFirmwareIfNeeded(for: printer)
            processingMessage = progress

            do {
                let jobs = try await buildJobs(for: plan, title: title, settings: settings)
                for job in jobs.submissions {
                    try await submit(job, title: title, printer: printer, settings: settings)
                }
                queuedPrintFiles.removeAll { submittedIDs.contains($0.id) }

                if let secondPass = jobs.secondPass {
                    pendingSecondPass = PendingSecondPass(
                        url: secondPass,
                        title: title,
                        printerName: printer.name,
                        sheets: jobs.sheets,
                        settings: settings
                    )
                    message = "Printing side 1 of \(title). When it finishes, put the pages back for side 2."
                } else if !printer.isEnabled {
                    message = "\(title) is waiting — \(printer.displayName) is paused."
                } else if settings.paperSource == .manual && printer.isManagedHP1020 {
                    message = "Sent \(title). Insert one sheet into the manual feed slot now — and one more for each further page."
                } else {
                    message = "Sent \(title) to \(printer.displayName)."
                }
            } catch {
                setSubmitting(submittedIDs, false)
                showError("Couldn't print", error.localizedDescription)
            }

            await loadJobs()
            await refreshLivePrinterStatus()
        }
    }

    // MARK: - Print plan

    /// Documents sorted by how they reach CUPS.
    struct PrintPlan {
        /// PDFs and images with the pages to print, already chosen.
        var pickedPages: [(url: URL, pages: [Int], isWholeDocument: Bool)] = []
        /// Other formats (text, PostScript, …) that CUPS cuts down with `-P` itself.
        var passThrough: [URL] = []
        var twoSided = false
        var pagesPerSide = 1
        var copies = 1
    }

    enum PrintPlanError: LocalizedError, Equatable {
        case nothingSelected(String)
        case pagesOutOfRange(String, pageCount: Int)
        case twoSidedUnsupported(String)

        var errorDescription: String? {
            switch self {
            case .nothingSelected(let name):
                "No pages of \(name) are selected. Tick at least one page, or untick the document to skip it."
            case .pagesOutOfRange(let name, let pageCount):
                "\(name) has only \(pageCount) page\(pageCount == 1 ? "" : "s"), so none of the pages you chose exist in it."
            case .twoSidedUnsupported(let name):
                "Two-sided printing works with PDFs and pictures. Save \(name) as PDF first, or turn off Two-Sided."
            }
        }
    }

    func makePrintPlan(_ files: [QueuedPrintFile], settings: PrintSettings, isHP1020: Bool) throws -> PrintPlan {
        var plan = PrintPlan()
        plan.twoSided = settings.twoSidedManual
        plan.pagesPerSide = max(settings.pagesPerSheet, 1)
        plan.copies = max(settings.copies, 1)

        for file in files {
            guard let url = file.printURL else { continue }
            if file.canSelectPages, let pageCount = file.pageCount {
                let pages = PageSelection.effectivePages(custom: file.selectedPages, settings: settings, pageCount: pageCount)
                if pages.isEmpty {
                    if file.selectedPages != nil { throw PrintPlanError.nothingSelected(file.fileName) }
                    throw PrintPlanError.pagesOutOfRange(file.fileName, pageCount: pageCount)
                }
                plan.pickedPages.append((url, pages, pages == Array(1...pageCount)))
            } else {
                if settings.twoSidedManual { throw PrintPlanError.twoSidedUnsupported(file.fileName) }
                plan.passThrough.append(url)
            }
        }
        return plan
    }

    struct BuiltJobs {
        struct Submission {
            let urls: [URL]
            /// false when the pages were already picked into the files.
            let cupsPicksPages: Bool
            /// Two-sided passes carry the copies inside the file.
            let copiesInFile: Bool
        }
        var submissions: [Submission] = []
        var secondPass: URL?
        var sheets = 0
    }

    /// Turns the plan into files for `lp`, writing cut-down PDFs where needed.
    private func buildJobs(for plan: PrintPlan, title: String, settings: PrintSettings) async throws -> BuiltJobs {
        var jobs = try await buildUnscaledJobs(for: plan, title: title)
        guard settings.scaling == .fill else { return jobs }

        // Fill Paper is drawn by the app (CUPS on macOS ignores it) for every PDF it made or
        // passes on; other formats keep CUPS's own scaling.
        let paper = settings.paperSize.pointSize
        let orientation = settings.orientation
        func filled(_ url: URL) async throws -> URL {
            let name = url.lastPathComponent
            return try await Task.detached(priority: .userInitiated) {
                try PrintDocumentBuilder.fillPaper(url, paper: paper, orientation: orientation, name: name)
            }.value
        }
        for index in jobs.submissions.indices where !jobs.submissions[index].cupsPicksPages {
            var urls: [URL] = []
            for url in jobs.submissions[index].urls { urls.append(try await filled(url)) }
            let job = jobs.submissions[index]
            jobs.submissions[index] = .init(urls: urls, cupsPicksPages: job.cupsPicksPages, copiesInFile: job.copiesInFile)
        }
        if let second = jobs.secondPass {
            jobs.secondPass = try await filled(second)
        }
        return jobs
    }

    private func buildUnscaledJobs(for plan: PrintPlan, title: String) async throws -> BuiltJobs {
        var jobs = BuiltJobs()

        if plan.twoSided {
            let documents = plan.pickedPages.map { (url: $0.url, pages: $0.pages) }
            let passes = PrintDocumentBuilder.duplexParts(documents, pagesPerSide: plan.pagesPerSide, copies: plan.copies)
            let urls = try await Task.detached(priority: .userInitiated) {
                (
                    try PrintDocumentBuilder.writeTemporaryPDF(passes.fronts, name: "\(title) side 1"),
                    try PrintDocumentBuilder.writeTemporaryPDF(passes.backs, name: "\(title) side 2", rotateBy180: true)
                )
            }.value
            jobs.submissions.append(.init(urls: [urls.0], cupsPicksPages: false, copiesInFile: true))
            jobs.secondPass = urls.1
            jobs.sheets = passes.sheets
            return jobs
        }

        if !plan.pickedPages.isEmpty {
            var urls: [URL] = []
            for item in plan.pickedPages {
                if item.isWholeDocument {
                    urls.append(item.url)
                } else {
                    let part = PrintDocumentBuilder.Part(url: item.url, pages: item.pages.map(Optional.some))
                    let name = item.url.lastPathComponent
                    urls.append(try await Task.detached(priority: .userInitiated) {
                        try PrintDocumentBuilder.writeTemporaryPDF([part], name: name)
                    }.value)
                }
            }
            jobs.submissions.append(.init(urls: urls, cupsPicksPages: false, copiesInFile: false))
        }
        if !plan.passThrough.isEmpty {
            jobs.submissions.append(.init(urls: plan.passThrough, cupsPicksPages: true, copiesInFile: false))
        }
        return jobs
    }

    enum SubmitError: LocalizedError {
        case lpFailed(String)
        var errorDescription: String? {
            if case .lpFailed(let detail) = self { return detail }
            return nil
        }
    }

    private func submit(_ job: BuiltJobs.Submission, title: String, printer: PrinterInfo, settings: PrintSettings) async throws {
        var jobSettings = settings
        if job.copiesInFile {
            jobSettings.copies = 1
            // Reversing a two-sided pass would pair the wrong backs and fronts.
            jobSettings.reverseOrder = false
        }
        let files = job.urls.map { CommandRunner.shellQuote($0.path) }.joined(separator: " ")
        let options = makeLPOptions(for: jobSettings, includeHPDriverOptions: printer.isManagedHP1020, includePageSelection: job.cupsPicksPages)
        let command = "/usr/bin/lp -d \(CommandRunner.shellQuote(printer.name)) -t \(CommandRunner.shellQuote(title)) \(options) \(files)"

        let result = try await CommandRunner.run(command)
        guard result.status == 0 else { throw SubmitError.lpFailed(cleanError(result)) }
        if let jobID = lpJobID(fromOutput: result.output) {
            trackedJobs[jobID] = TrackedJob(
                title: title,
                printerName: printer.name,
                manualFeed: settings.paperSource == .manual && printer.isManagedHP1020,
                isHP1020: printer.isManagedHP1020
            )
        }
    }

    // MARK: - Two-sided printing

    /// Side 2 of a manual two-sided print, waiting for the user to put the pages back.
    struct PendingSecondPass: Equatable {
        let url: URL
        let title: String
        let printerName: String
        let sheets: Int
        let settings: PrintSettings
    }

    func printSecondPass() {
        guard let pass = pendingSecondPass,
              let printer = printers.first(where: { $0.name == pass.printerName })
        else {
            pendingSecondPass = nil
            return
        }
        guard !isBusy, processingMessage == nil else { return }
        if printer.isManagedHP1020, printer.deviceURI?.hasPrefix("usb:") != false, !USBPrinterProbe.isAttached() {
            showError("The printer is off or unplugged", "Switch the printer on, then click Print Side 2 again. The pages you put back stay in the tray.")
            return
        }
        guard FileManager.default.fileExists(atPath: pass.url.path) else {
            pendingSecondPass = nil
            showError("Side 2 is no longer available", "Print the documents again.")
            return
        }

        processingMessage = "Sending side 2 of \(pass.title)…"
        Task {
            defer { processingMessage = nil }
            do {
                try await submit(
                    .init(urls: [pass.url], cupsPicksPages: false, copiesInFile: true),
                    title: "\(pass.title) (side 2)",
                    printer: printer,
                    settings: pass.settings
                )
                pendingSecondPass = nil
                message = "Sent side 2 of \(pass.title)."
            } catch {
                showError("Couldn't print side 2", error.localizedDescription)
            }
            await loadJobs()
        }
    }

    func cancelSecondPass() {
        guard let pass = pendingSecondPass else { return }
        pendingSecondPass = nil
        try? FileManager.default.removeItem(at: pass.url)
        message = "Skipped side 2 of \(pass.title)."
    }

    // MARK: - Page selection

    func effectivePages(for file: QueuedPrintFile) -> [Int] {
        guard let pageCount = file.pageCount else { return [] }
        return PageSelection.effectivePages(custom: file.selectedPages, settings: printSettings, pageCount: pageCount)
    }

    /// The ticks before Odd/Even Only is applied: the user's own, or the Pages setting.
    private func baseSelection(for file: QueuedPrintFile) -> Set<Int> {
        if let custom = file.selectedPages { return custom }
        guard let pageCount = file.pageCount else { return [] }
        var settings = printSettings
        settings.pageSet = .all
        return Set(PageSelection.pages(for: settings, pageCount: pageCount))
    }

    func togglePage(_ page: Int, in file: QueuedPrintFile) {
        var pages = baseSelection(for: file)
        if pages.contains(page) { pages.remove(page) } else { pages.insert(page) }
        updateQueuedFile(file) { $0.selectedPages = pages }
    }

    func selectOnlyPage(_ page: Int, in file: QueuedPrintFile) {
        updateQueuedFile(file) { $0.selectedPages = [page] }
    }

    func selectAllPages(in file: QueuedPrintFile) {
        guard let pageCount = file.pageCount else { return }
        updateQueuedFile(file) { $0.selectedPages = Set(1...pageCount) }
    }

    func selectNoPages(in file: QueuedPrintFile) {
        updateQueuedFile(file) { $0.selectedPages = [] }
    }

    /// Back to the Pages setting in the inspector.
    func resetPageSelection(in file: QueuedPrintFile) {
        updateQueuedFile(file) { $0.selectedPages = nil }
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

    private func forgetJobs(onPrinter printerName: String) {
        trackedJobs = trackedJobs.filter { $0.value.printerName != printerName }
        statusCheckJobs.removeAll()
        if heldDocument?.printerName == printerName {
            heldDocument = nil
        }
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
        applyLiveStatus(options: options, status: status, activeJobs: jobs(for: printer), to: &printer)
    }

    private func applyLiveStatus(options: String, status: String, activeJobs: [PrintJob], to printer: inout PrinterInfo) {
        let reasons = optionValues("printer-state-reasons", in: options)
        let isPoweredOff = printer.isManagedHP1020
            && printer.deviceURI?.hasPrefix("usb:") != false
            && usbAttached == false
        let isOffline = isPoweredOff || reasons.contains("offline-report") || status.localizedCaseInsensitiveContains("offline")
        let hasMissingSoftware = status.localizedCaseInsensitiveContains("not available")
            || status.localizedCaseInsensitiveContains("software missing")
            || reasons.contains { $0.contains("missing") || $0.contains("filter") }
        // CUPS keeps the last error (and "now printing <job>") after that job is cancelled.
        // Without an active job those reasons are stale, so don't alarm the user with them.
        // The exception is a document the printer accepted and is still holding.
        let hasActiveJobs = !activeJobs.isEmpty
        let currentJobIsManualFeed = activeJobs.first.flatMap { trackedJobs[$0.id]?.manualFeed } ?? false
        let held = heldDocument.flatMap { $0.printerName == printer.name ? $0 : nil }
        let attention = hasActiveJobs ? printerAttention(for: reasons, manualFeed: currentJobIsManualFeed) : held?.attention
        let isPrinting = hasActiveJobs && status.localizedCaseInsensitiveContains("now printing")

        printer.isShared = options.contains("printer-is-shared=true")
        printer.isEnabled = !status.localizedCaseInsensitiveContains("disabled")
        printer.isConnected = !options.isEmpty && !isOffline && !hasMissingSoftware
        printer.isPrinting = isPrinting
        printer.isPoweredOff = isPoweredOff
        printer.attention = printer.isConnected ? attention : nil

        if options.isEmpty {
            printer.status = "Status unavailable"
        } else if hasMissingSoftware {
            printer.status = "Printer software needs repair — click Repair"
        } else if isPoweredOff {
            printer.status = "Printer is off or unplugged"
        } else if isOffline {
            printer.status = "Not connected — check the USB cable and power"
        } else if let attention = printer.attention {
            printer.status = attention.title
        } else if !printer.isEnabled {
            printer.status = "Paused — jobs are waiting"
        } else if isPrinting {
            printer.status = "Printing…"
        } else {
            printer.status = "Ready"
        }
    }

    private func printerAttention(for reasons: Set<String>, manualFeed: Bool) -> PrinterAttention? {
        if reasons.contains(where: { $0.contains("media-empty") || $0.contains("media-needed") }) {
            return manualFeed ? .waitingForManualFeed : .outOfPaper
        }
        if reasons.contains(where: { $0.contains("media-jam") }) {
            return .paperJam
        }
        if reasons.contains(where: { $0.contains("toner-empty") || $0.contains("marker-supply-empty") }) {
            return .tonerEmpty
        }
        if reasons.contains(where: { $0.contains("door-open") || $0.contains("cover-open") }) {
            return .coverOpen
        }
        if reasons.contains(where: { $0.hasSuffix("-error") }) {
            return .other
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
