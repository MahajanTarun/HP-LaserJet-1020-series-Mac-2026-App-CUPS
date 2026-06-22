import SwiftUI

struct SettingsSection<Content: View>: View {
    var header: String?
    @ViewBuilder var content: Content

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            if let header {
                Text(header)
                    .font(.caption.weight(.semibold))
                    .foregroundStyle(.secondary)
                    .textCase(.uppercase)
                    .padding(.horizontal, 2)
            }

            VStack(spacing: 0) {
                content
            }
            .padding(14)
            .frame(maxWidth: .infinity, alignment: .leading)
            .background(
                RoundedRectangle(cornerRadius: 12, style: .continuous)
                    .fill(Color(nsColor: .controlBackgroundColor).opacity(0.82))
            )
            .overlay(
                RoundedRectangle(cornerRadius: 12, style: .continuous)
                    .strokeBorder(Color(nsColor: .separatorColor).opacity(0.55), lineWidth: 0.5)
            )
        }
    }
}

struct DetailRow: View {
    let title: String
    let value: String
    var monospaced = false

    var body: some View {
        HStack(alignment: .firstTextBaseline, spacing: 16) {
            Text(title)
                .foregroundStyle(.secondary)
                .frame(width: 94, alignment: .leading)

            Text(value)
                .font(monospaced ? .system(.callout, design: .monospaced) : .callout)
                .textSelection(.enabled)
                .lineLimit(3)

            Spacer(minLength: 0)
        }
        .font(.callout)
        .padding(.vertical, 5)
    }
}

struct PrimaryActionButton: View {
    let title: String
    let systemImage: String
    let action: () -> Void

    var body: some View {
        Button(action: action) {
            Label(title, systemImage: systemImage)
                .frame(maxWidth: .infinity)
        }
        .buttonStyle(.borderedProminent)
        .controlSize(.large)
    }
}

struct StatusBadge: View {
    let isHealthy: Bool

    var body: some View {
        Label(isHealthy ? "Connected" : "Needs Attention", systemImage: "circle.fill")
            .font(.caption.weight(.semibold))
            .foregroundStyle(isHealthy ? .green : .red)
            .padding(.horizontal, 8)
            .padding(.vertical, 4)
            .background(
                Capsule()
                    .fill((isHealthy ? Color.green : Color.red).opacity(0.12))
            )
    }
}

struct StatusDot: View {
    let isHealthy: Bool

    var body: some View {
        Circle()
            .fill(isHealthy ? Color.green : Color.red)
            .frame(width: 8, height: 8)
            .shadow(color: (isHealthy ? Color.green : Color.red).opacity(0.28), radius: 2, y: 1)
            .help(isHealthy ? "Connected and enabled" : "Needs attention")
    }
}

struct StatusBar: View {
    @EnvironmentObject private var manager: PrinterManager

    var body: some View {
        VStack(spacing: 0) {
            HStack(spacing: 8) {
                if manager.isBusy {
                    ProgressView()
                        .controlSize(.small)
                } else {
                    Image(systemName: "checkmark.circle")
                        .foregroundStyle(.secondary)
                }

                Text(manager.message)
                    .font(.callout)
                    .foregroundStyle(.secondary)
                    .lineLimit(2)

                Spacer()
            }
            .padding(.horizontal, 18)
            .padding(.top, 9)
            .padding(.bottom, 6)

            Divider()
                .opacity(0.65)

            HStack(spacing: 6) {
                Text("HP1020 Printer \(AppInfo.versionLabel)")
                    .foregroundStyle(.secondary)

                Spacer()

                Text("A product by")
                    .foregroundStyle(.secondary)
                Link("Eminent AI Labs", destination: AppInfo.eminentAILabsURL)
                Text("- INDIA")
                    .foregroundStyle(.secondary)
            }
            .font(.caption)
            .padding(.horizontal, 18)
            .padding(.vertical, 6)
        }
        .background(VisualEffectView(material: .underWindowBackground, blendingMode: .withinWindow))
    }
}

struct ProcessingOverlay: View {
    let message: String

    var body: some View {
        ZStack {
            Color.black.opacity(0.08)
                .ignoresSafeArea()

            VStack(spacing: 12) {
                ProgressView()
                    .controlSize(.large)

                Text(message.isEmpty ? "Working..." : message)
                    .font(.callout.weight(.medium))
                    .foregroundStyle(.primary)
                    .multilineTextAlignment(.center)
                    .lineLimit(3)
            }
            .padding(.horizontal, 24)
            .padding(.vertical, 20)
            .frame(width: 300)
            .background(
                VisualEffectView(material: .hudWindow, blendingMode: .withinWindow)
                    .clipShape(RoundedRectangle(cornerRadius: 12, style: .continuous))
            )
            .overlay(
                RoundedRectangle(cornerRadius: 12, style: .continuous)
                    .strokeBorder(Color(nsColor: .separatorColor).opacity(0.5), lineWidth: 0.5)
            )
            .shadow(color: .black.opacity(0.16), radius: 18, y: 8)
        }
    }
}

struct VisualEffectView: NSViewRepresentable {
    var material: NSVisualEffectView.Material
    var blendingMode: NSVisualEffectView.BlendingMode

    func makeNSView(context: Context) -> NSVisualEffectView {
        let view = NSVisualEffectView()
        view.material = material
        view.blendingMode = blendingMode
        view.state = .active
        return view
    }

    func updateNSView(_ view: NSVisualEffectView, context: Context) {
        view.material = material
        view.blendingMode = blendingMode
    }
}
