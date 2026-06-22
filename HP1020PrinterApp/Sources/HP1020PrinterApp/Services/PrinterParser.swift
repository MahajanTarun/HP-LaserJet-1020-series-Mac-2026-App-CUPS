import Foundation

func parsePrinters(lpstat: String, devices: String) -> [PrinterInfo] {
    var deviceByName: [String: String] = [:]
    for line in devices.split(separator: "\n") {
        let prefix = "device for "
        guard line.hasPrefix(prefix), let colon = line.firstIndex(of: ":") else { continue }
        let name = String(line[line.index(line.startIndex, offsetBy: prefix.count)..<colon])
        let uri = String(line[line.index(after: colon)...]).trimmingCharacters(in: .whitespaces)
        deviceByName[name] = uri
    }

    return lpstat.split(separator: "\n").compactMap { rawLine in
        let line = String(rawLine)
        guard line.hasPrefix("printer ") else { return nil }
        let parts = line.split(separator: " ")
        guard parts.count >= 2 else { return nil }

        let name = String(parts[1])
        let enabled = !line.localizedCaseInsensitiveContains("disabled")
        let uri = deviceByName[name]
        let isManaged = name == managedQueueName || uri?.localizedCaseInsensitiveContains("HP%20LaserJet%201020") == true

        return PrinterInfo(
            id: name,
            name: name,
            displayName: isManaged ? managedPrinterDisplayName : name.replacingOccurrences(of: "_", with: " "),
            status: line.replacingOccurrences(of: "printer \(name) ", with: ""),
            isEnabled: enabled,
            isConnected: false,
            isShared: false,
            deviceURI: uri,
            isManagedHP1020: isManaged
        )
    }
    .sorted { lhs, rhs in
        if lhs.isManagedHP1020 != rhs.isManagedHP1020 { return lhs.isManagedHP1020 }
        return lhs.displayName.localizedCaseInsensitiveCompare(rhs.displayName) == .orderedAscending
    }
}
