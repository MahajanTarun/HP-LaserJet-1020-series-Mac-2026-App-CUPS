import SwiftUI

enum PrinterHealth {
    case ready
    case busy
    case warning
    case error

    init(_ printer: PrinterInfo?) {
        guard let printer, !printer.needsSetup else {
            self = .error
            return
        }
        if !printer.isConnected { self = .error }
        else if printer.attention != nil || !printer.isEnabled { self = .warning }
        else if printer.isPrinting { self = .busy }
        else { self = .ready }
    }

    var color: Color {
        switch self {
        case .ready: .green
        case .busy: .blue
        case .warning: .orange
        case .error: .red
        }
    }
}

struct StatusDot: View {
    let health: PrinterHealth

    var body: some View {
        Circle()
            .fill(health.color)
            .frame(width: 8, height: 8)
            .shadow(color: health.color.opacity(0.28), radius: 2, y: 1)
            .accessibilityHidden(true)
    }
}

/// Copies text to the clipboard and briefly shows a checkmark.
struct CopyButton: View {
    let text: String
    @StateObject private var state = CopyState()

    final class CopyState: ObservableObject {
        @Published var didCopy = false
    }

    var body: some View {
        Button {
            NSPasteboard.general.clearContents()
            NSPasteboard.general.setString(text, forType: .string)
            state.didCopy = true
            Task {
                try? await Task.sleep(nanoseconds: 1_500_000_000)
                state.didCopy = false
            }
        } label: {
            Image(systemName: state.didCopy ? "checkmark" : "doc.on.doc")
                .frame(width: 16)
        }
        .buttonStyle(.borderless)
        .help("Copy address")
        .accessibilityLabel(state.didCopy ? "Copied" : "Copy address")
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
