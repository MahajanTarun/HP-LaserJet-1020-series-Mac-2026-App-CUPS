import SwiftUI

struct JobQueuePanel: View {
    @EnvironmentObject private var manager: PrinterManager
    let printer: PrinterInfo

    private var jobs: [PrintJob] {
        manager.jobs.filter { $0.printerName == printer.name }
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            header
            queuedFilesSection

            if jobs.isEmpty {
                emptyState
            } else {
                Text("CUPS Jobs")
                    .font(.caption.weight(.semibold))
                    .foregroundStyle(.secondary)
                    .textCase(.uppercase)

                VStack(spacing: 10) {
                    ForEach(jobs) { job in
                        PrintJobRow(job: job)
                    }
                }
            }

            Spacer(minLength: 0)
        }
        .padding(14)
        .frame(width: 310)
        .background(
            RoundedRectangle(cornerRadius: 12, style: .continuous)
                .fill(Color(nsColor: .controlBackgroundColor).opacity(0.78))
        )
        .overlay(
            RoundedRectangle(cornerRadius: 12, style: .continuous)
                .strokeBorder(Color(nsColor: .separatorColor).opacity(0.55), lineWidth: 0.5)
        )
    }

    private var header: some View {
        VStack(alignment: .leading, spacing: 10) {
            HStack {
                Text("Job Queue")
                    .font(.headline)
                Spacer()
                Button {
                    Task { await manager.loadJobs() }
                } label: {
                    Image(systemName: "arrow.clockwise")
                }
                .buttonStyle(.borderless)
                .help("Refresh jobs")
            }

            HStack(spacing: 8) {
                Button {
                    manager.printQueuedFiles()
                } label: {
                    Label("Print Queue", systemImage: "printer.fill")
                        .frame(maxWidth: .infinity)
                }
                .controlSize(.small)
                .disabled(manager.isBusy || manager.queuedPrintFileURLs.isEmpty || !printer.isEnabled)

                Button(role: .destructive) {
                    manager.clearQueuedFiles()
                } label: {
                    Label("Clear", systemImage: "xmark")
                        .frame(maxWidth: .infinity)
                }
                .controlSize(.small)
                .disabled(manager.isBusy || manager.queuedPrintFiles.isEmpty)
            }

            HStack(spacing: 8) {
                Button {
                    manager.pauseQueue(printer)
                } label: {
                    Label("Pause", systemImage: "pause.fill")
                        .frame(maxWidth: .infinity)
                }
                .controlSize(.small)
                .disabled(manager.isBusy || !printer.isEnabled)

                Button {
                    manager.resumeQueue(printer)
                } label: {
                    Label("Resume", systemImage: "play.fill")
                        .frame(maxWidth: .infinity)
                }
                .controlSize(.small)
                .disabled(manager.isBusy)
            }
        }
    }

    private var queuedFilesSection: some View {
        VStack(alignment: .leading, spacing: 8) {
            Text("Ready to Print")
                .font(.caption.weight(.semibold))
                .foregroundStyle(.secondary)
                .textCase(.uppercase)

            if manager.queuedPrintFiles.isEmpty {
                Text("Drop or add files to stage them here before printing.")
                    .font(.caption)
                    .foregroundStyle(.secondary)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .padding(10)
                    .background(
                        RoundedRectangle(cornerRadius: 9, style: .continuous)
                            .fill(Color(nsColor: .windowBackgroundColor).opacity(0.55))
                    )
            } else {
                VStack(spacing: 8) {
                    ForEach(manager.queuedPrintFiles) { file in
                        QueuedPrintFileRow(file: file)
                    }
                }
            }
        }
    }

    private var emptyState: some View {
        VStack(spacing: 8) {
            Image(systemName: "tray")
                .font(.system(size: 28))
                .symbolRenderingMode(.hierarchical)
                .foregroundStyle(.secondary)
            Text("No Active Jobs")
                .font(.callout.weight(.medium))
            Text("New print jobs will appear here while queued, held, or printing.")
                .font(.caption)
                .foregroundStyle(.secondary)
                .multilineTextAlignment(.center)
        }
        .frame(maxWidth: .infinity)
        .padding(.vertical, 26)
    }
}

struct QueuedPrintFileRow: View {
    @EnvironmentObject private var manager: PrinterManager
    let file: QueuedPrintFile

    var body: some View {
        HStack(spacing: 8) {
            Image(systemName: "doc")
                .foregroundStyle(Color.accentColor)
                .frame(width: 18)

            VStack(alignment: .leading, spacing: 2) {
                Text(file.fileName)
                    .font(.callout.weight(.medium))
                    .lineLimit(1)
                Text(file.stateTitle)
                    .font(.caption)
                    .foregroundStyle(file.isSubmitting ? Color.accentColor : (file.isPaused ? .orange : .secondary))
            }

            Spacer(minLength: 0)

            Button {
                manager.pauseQueuedFile(file)
            } label: {
                Image(systemName: "pause.fill")
            }
            .buttonStyle(.borderless)
            .disabled(file.isPaused || file.isSubmitting)
            .help("Pause queued file")

            Button {
                manager.resumeQueuedFile(file)
            } label: {
                Image(systemName: "play.fill")
            }
            .buttonStyle(.borderless)
            .disabled(!file.isPaused || file.isSubmitting)
            .help("Resume queued file")

            Button(role: .destructive) {
                manager.removeQueuedFile(file)
            } label: {
                Image(systemName: "trash")
            }
            .buttonStyle(.borderless)
            .disabled(file.isSubmitting)
            .help("Cancel/delete queued file")
        }
        .padding(10)
        .background(
            RoundedRectangle(cornerRadius: 9, style: .continuous)
                .fill(Color(nsColor: .windowBackgroundColor).opacity(0.72))
        )
        .overlay(
            RoundedRectangle(cornerRadius: 9, style: .continuous)
                .strokeBorder(Color(nsColor: .separatorColor).opacity(0.45), lineWidth: 0.5)
        )
    }
}

struct PrintJobRow: View {
    @EnvironmentObject private var manager: PrinterManager
    let job: PrintJob

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            HStack(alignment: .top, spacing: 8) {
                Image(systemName: "doc.text")
                    .foregroundStyle(Color.accentColor)
                    .frame(width: 18)

                VStack(alignment: .leading, spacing: 3) {
                    Text(job.title)
                        .font(.callout.weight(.medium))
                        .lineLimit(1)
                    Text("\(job.id) • \(job.owner)")
                        .font(.caption)
                        .foregroundStyle(.secondary)
                        .lineLimit(1)
                }

                Spacer(minLength: 0)
            }

            VStack(alignment: .leading, spacing: 2) {
                Text(job.state)
                    .font(.caption)
                    .foregroundStyle(.secondary)
                    .lineLimit(2)
                Text("\(job.size) bytes • \(job.submittedAt)")
                    .font(.caption2)
                    .foregroundStyle(.tertiary)
                    .lineLimit(1)
            }

            HStack(spacing: 6) {
                Button {
                    manager.holdJob(job)
                } label: {
                    Image(systemName: "pause.fill")
                }
                .help("Pause job")

                Button {
                    manager.resumeJob(job)
                } label: {
                    Image(systemName: "play.fill")
                }
                .help("Resume job")

                Spacer()

                Button(role: .destructive) {
                    manager.cancelJob(job)
                } label: {
                    Image(systemName: "trash")
                }
                .help("Cancel/delete job")
            }
            .buttonStyle(.borderless)
            .controlSize(.small)
            .disabled(manager.isBusy)
        }
        .padding(10)
        .background(
            RoundedRectangle(cornerRadius: 9, style: .continuous)
                .fill(Color(nsColor: .windowBackgroundColor).opacity(0.72))
        )
        .overlay(
            RoundedRectangle(cornerRadius: 9, style: .continuous)
                .strokeBorder(Color(nsColor: .separatorColor).opacity(0.45), lineWidth: 0.5)
        )
    }
}
