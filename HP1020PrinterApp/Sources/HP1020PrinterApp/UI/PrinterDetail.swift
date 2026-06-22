import SwiftUI
import AppKit

struct PrinterDetail: View {
    @EnvironmentObject private var manager: PrinterManager
    let printer: PrinterInfo
    @Binding var isImporterPresented: Bool

    var body: some View {
        VStack(spacing: 0) {
            detailToolbar
            Divider()

            ScrollView {
                HStack(alignment: .top, spacing: 18) {
                    VStack(spacing: 18) {
                        PrinterHero(printer: printer)
                        actions
                        DropPrintZone(isImporterPresented: $isImporterPresented)
                        sharing
                        details
                    }
                    .frame(maxWidth: 720)

                    JobQueuePanel(printer: printer)
                }
                .padding(24)
                .frame(maxWidth: .infinity)
            }

            Divider()
            StatusBar()
        }
    }

    private var detailToolbar: some View {
        HStack(spacing: 12) {
            Text(printer.displayName)
                .font(.headline)
                .lineLimit(1)

            StatusBadge(isHealthy: printer.isEnabled && printer.isConnected)
            Spacer()

            Button {
                manager.refresh()
            } label: {
                Label("Refresh", systemImage: "arrow.clockwise")
            }
            .controlSize(.small)
            .disabled(manager.isBusy)
        }
        .padding(.horizontal, 18)
        .padding(.vertical, 10)
        .background(VisualEffectView(material: .headerView, blendingMode: .withinWindow))
    }

    private var actions: some View {
        SettingsSection {
            HStack(spacing: 10) {
                PrimaryActionButton(
                    title: printer.isManagedHP1020 ? "Connect / Reconnect" : "Create HP 1020 Queue",
                    systemImage: "arrow.triangle.2.circlepath"
                ) {
                    manager.reconnectHP1020()
                }
                .disabled(manager.isBusy)

                Button(role: .destructive) {
                    manager.disconnect(printer)
                } label: {
                    Label("Disconnect", systemImage: "xmark.circle")
                        .frame(maxWidth: .infinity)
                }
                .controlSize(.large)
                .disabled(manager.isBusy || printer.name.isEmpty)
            }
        }
    }

    private var sharing: some View {
        SettingsSection(header: "Sharing") {
            VStack(alignment: .leading, spacing: 12) {
                Toggle(isOn: Binding(
                    get: { printer.isShared },
                    set: { manager.setSharing($0, for: printer) }
                )) {
                    VStack(alignment: .leading, spacing: 3) {
                        Text("Share on Local Network")
                        Text("Allows devices on this LAN to discover the printer through macOS printer sharing.")
                            .font(.caption)
                            .foregroundStyle(.secondary)
                    }
                }
                .toggleStyle(.switch)
                .disabled(manager.isBusy || !printer.isEnabled)

                if printer.isShared {
                    Divider()
                    LANAddressPanel(urls: manager.lanURLs(for: printer))
                }
            }
        }
    }

    private var details: some View {
        SettingsSection(header: "Details") {
            DetailRow(title: "Queue", value: printer.name)
            Divider()
            DetailRow(title: "Device URI", value: printer.deviceURI ?? "Not available", monospaced: true)
            Divider()
            DetailRow(title: "Status", value: printer.status)
        }
    }
}

struct LANAddressPanel: View {
    let urls: [String]

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            Label("LAN Print URL", systemImage: "network")
                .font(.callout.weight(.medium))

            if urls.isEmpty {
                Text("URL will appear after the app detects this Mac's LAN address.")
                    .font(.caption)
                    .foregroundStyle(.secondary)
            } else {
                ForEach(urls, id: \.self) { url in
                    HStack(spacing: 8) {
                        Text(url)
                            .font(.system(.caption, design: .monospaced))
                            .textSelection(.enabled)
                            .lineLimit(1)

                        Spacer(minLength: 8)

                        Button {
                            copy(url)
                        } label: {
                            Image(systemName: "doc.on.doc")
                        }
                        .buttonStyle(.borderless)
                        .help("Copy URL")
                    }
                    .padding(8)
                    .background(
                        RoundedRectangle(cornerRadius: 7, style: .continuous)
                            .fill(Color(nsColor: .windowBackgroundColor).opacity(0.72))
                    )
                }

                Text("Use this IPP address from another device on the same Wi-Fi/LAN. Some mobile devices may require an IPP-capable print app if the printer is not discovered automatically.")
                    .font(.caption)
                    .foregroundStyle(.secondary)
            }
        }
    }

    private func copy(_ text: String) {
        NSPasteboard.general.clearContents()
        NSPasteboard.general.setString(text, forType: .string)
    }
}

struct PrinterHero: View {
    let printer: PrinterInfo

    var body: some View {
        HStack(spacing: 18) {
            ZStack {
                RoundedRectangle(cornerRadius: 16, style: .continuous)
                    .fill(.linearGradient(
                        colors: [
                            Color(nsColor: .controlAccentColor).opacity(0.22),
                            Color(nsColor: .controlBackgroundColor).opacity(0.72)
                        ],
                        startPoint: .topLeading,
                        endPoint: .bottomTrailing
                    ))
                    .overlay(
                        RoundedRectangle(cornerRadius: 16, style: .continuous)
                            .strokeBorder(Color.white.opacity(0.28), lineWidth: 1)
                    )

                Image(systemName: "printer.fill")
                    .font(.system(size: 52, weight: .regular))
                    .symbolRenderingMode(.hierarchical)
                    .foregroundStyle(Color.accentColor)
            }
            .frame(width: 92, height: 92)

            VStack(alignment: .leading, spacing: 8) {
                Text(printer.displayName)
                    .font(.system(size: 30, weight: .semibold, design: .default))
                    .lineLimit(2)

                HStack(spacing: 8) {
                    StatusBadge(isHealthy: printer.isEnabled && printer.isConnected)
                    if printer.isShared {
                        Label("Shared", systemImage: "network")
                            .font(.caption.weight(.medium))
                            .foregroundStyle(.secondary)
                    }
                }
            }

            Spacer()
        }
        .padding(.top, 2)
    }
}
