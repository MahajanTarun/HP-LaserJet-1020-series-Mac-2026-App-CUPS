import Foundation

let managedQueueName = "HP_LaserJet_1020"
let managedPrinterDisplayName = "HP LaserJet 1020 Plus"
let hp1020USBNeedle = "usb://Hewlett-Packard/HP%20LaserJet%201020"

enum AppInfo {
    static let fallbackVersion = "1.2.1"
    static let eminentAILabsURL = URL(string: "https://www.eminentailabs.com/")!

    static var versionLabel: String {
        let version = Bundle.main.object(forInfoDictionaryKey: "CFBundleShortVersionString") as? String ?? fallbackVersion
        let build = Bundle.main.object(forInfoDictionaryKey: "CFBundleVersion") as? String

        if let build, !build.isEmpty {
            return "v\(version) (\(build))"
        }

        return "v\(version)"
    }
}
