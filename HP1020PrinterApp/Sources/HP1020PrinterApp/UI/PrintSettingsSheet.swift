import SwiftUI

struct PrintSettingsSheet: View {
    @EnvironmentObject private var manager: PrinterManager

    private var selectedPrinter: PrinterInfo? {
        manager.printers.first { $0.id == manager.printSettings.printerID }
    }

    var body: some View {
        VStack(spacing: 0) {
            header
            Divider()

            Form {
                Section {
                    Picker("Queue", selection: $manager.printSettings.printerID) {
                        ForEach(manager.printers) { printer in
                            Text(printer.displayName)
                                .tag(printer.id)
                        }
                    }

                    LabeledContent("Status") {
                        HStack(spacing: 6) {
                            StatusDot(isHealthy: selectedPrinter?.isEnabled == true && selectedPrinter?.isConnected == true)
                            Text(selectedPrinter?.status ?? "Not available")
                                .foregroundStyle(.secondary)
                                .lineLimit(1)
                        }
                    }
                }

                Section("Copies & Pages") {
                    Stepper(value: $manager.printSettings.copies, in: 1...99) {
                        LabeledContent("Copies") {
                            Text("\(manager.printSettings.copies)")
                                .monospacedDigit()
                        }
                    }

                    TextField("All pages, or example: 1-3, 5", text: $manager.printSettings.pageRange)
                        .textFieldStyle(.roundedBorder)
                        .labeledContent("Pages")
                }

                Section("Layout") {
                    Picker("Orientation", selection: $manager.printSettings.orientation) {
                        ForEach(PrintOrientation.allCases) { orientation in
                            Text(orientation.title)
                                .tag(orientation)
                        }
                    }
                    .pickerStyle(.segmented)

                    Toggle("Scale to Fit", isOn: $manager.printSettings.fitToPage)
                    Toggle("Collate Copies", isOn: $manager.printSettings.collate)
                }

                Section("Files") {
                    VStack(alignment: .leading, spacing: 8) {
                        ForEach(manager.pendingPrintFileNames, id: \.self) { fileName in
                            Label(fileName, systemImage: "doc")
                                .lineLimit(1)
                        }
                    }
                    .padding(.vertical, 2)
                }
            }
            .formStyle(.grouped)
            .padding(.horizontal, 18)
            .padding(.vertical, 14)

            Divider()
            footer
        }
        .frame(width: 520)
        .frame(minHeight: 560)
    }

    private var header: some View {
        HStack(spacing: 14) {
            Image(systemName: "printer.fill")
                .font(.system(size: 34, weight: .regular))
                .symbolRenderingMode(.hierarchical)
                .foregroundStyle(Color.accentColor)

            VStack(alignment: .leading, spacing: 3) {
                Text("Print")
                    .font(.title2.weight(.semibold))
                Text("\(manager.pendingPrintURLs.count) file(s) selected")
                    .font(.callout)
                    .foregroundStyle(.secondary)
            }

            Spacer()
        }
        .padding(20)
        .background(VisualEffectView(material: .headerView, blendingMode: .withinWindow))
    }

    private var footer: some View {
        HStack {
            Text("Settings are applied through macOS CUPS before the job is queued.")
                .font(.caption)
                .foregroundStyle(.secondary)
                .lineLimit(2)

            Spacer()

            Button("Cancel") {
                manager.cancelPendingPrintJob()
            }
            .keyboardShortcut(.cancelAction)

            Button {
                manager.submitPendingPrintJob()
            } label: {
                Text("Print")
                    .frame(minWidth: 64)
            }
            .buttonStyle(.borderedProminent)
            .keyboardShortcut(.defaultAction)
            .disabled(manager.isBusy || selectedPrinter == nil)
        }
        .padding(16)
        .background(VisualEffectView(material: .underWindowBackground, blendingMode: .withinWindow))
    }
}

private extension View {
    func labeledContent(_ title: String) -> some View {
        LabeledContent(title) {
            self
        }
    }
}
