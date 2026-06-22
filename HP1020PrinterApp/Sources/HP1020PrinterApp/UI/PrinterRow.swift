import SwiftUI

struct PrinterRow: View {
    let printer: PrinterInfo

    var body: some View {
        HStack(spacing: 10) {
            ZStack {
                RoundedRectangle(cornerRadius: 7)
                    .fill(Color(nsColor: .controlAccentColor).opacity(printer.isManagedHP1020 ? 0.16 : 0.08))
                Image(systemName: printer.isManagedHP1020 ? "printer.fill" : "printer")
                    .font(.system(size: 17, weight: .medium))
                    .symbolRenderingMode(.hierarchical)
                    .foregroundStyle(printer.isManagedHP1020 ? Color.accentColor : .secondary)
            }
            .frame(width: 32, height: 32)

            VStack(alignment: .leading, spacing: 2) {
                Text(printer.displayName)
                    .font(.body.weight(.medium))
                    .lineLimit(1)
                Text(printer.isEnabled ? "Idle" : "Disabled")
                    .font(.caption)
                    .foregroundStyle(.secondary)
                    .lineLimit(1)
            }

            Spacer(minLength: 8)
            StatusDot(isHealthy: printer.isEnabled && printer.isConnected)
        }
        .padding(.vertical, 4)
    }
}
