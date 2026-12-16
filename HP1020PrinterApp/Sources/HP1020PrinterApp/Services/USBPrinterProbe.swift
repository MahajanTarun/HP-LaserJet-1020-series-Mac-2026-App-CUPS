import Foundation
import IOKit
import IOKit.usb
import IOUSBHost

/// Looks at the HP LaserJet 1020 directly on the USB bus, independent of CUPS.
///
/// CUPS only notices an unplugged or switched-off printer when a job tries to print,
/// and it cannot tell whether the printer still has its firmware. The 1020 keeps its
/// firmware in RAM: after every power-on it must be uploaded again before it can print.
enum USBPrinterProbe {
    struct Snapshot: Equatable, Sendable {
        /// The printer is powered on and plugged into this Mac.
        var isAttached: Bool
        /// nil when the printer didn't answer; false right after power-on, before the
        /// driver has uploaded the firmware.
        var firmwareLoaded: Bool?
    }

    /// Checks only the I/O registry — no traffic is sent to the printer.
    static func isAttached() -> Bool {
        withPrinterService { _ in true } ?? false
    }

    /// Asks the printer for its IEEE-1284 device ID (a read-only request on the control
    /// pipe, the same one CUPS sends when it lists USB printers).
    static func snapshot() -> Snapshot {
        let deviceID: String?? = withPrinterService { service in readDeviceID(service) }
        guard let deviceID else { return Snapshot(isAttached: false, firmwareLoaded: nil) }
        return Snapshot(isAttached: true, firmwareLoaded: deviceID.map { $0.contains("FWVER:") })
    }

    private static func withPrinterService<T>(_ body: (io_service_t) -> T) -> T? {
        var iterator: io_iterator_t = 0
        guard IOServiceGetMatchingServices(kIOMainPortDefault, IOServiceMatching("IOUSBHostDevice"), &iterator) == KERN_SUCCESS else {
            return nil
        }
        defer { IOObjectRelease(iterator) }

        var result: T?
        var service = IOIteratorNext(iterator)
        while service != 0 {
            if result == nil, isHP1020(service) {
                result = body(service)
            }
            IOObjectRelease(service)
            service = IOIteratorNext(iterator)
        }
        return result
    }

    private static func isHP1020(_ service: io_service_t) -> Bool {
        let product = IORegistryEntryCreateCFProperty(service, "USB Product Name" as CFString, kCFAllocatorDefault, 0)?
            .takeRetainedValue() as? String
        return product?.localizedCaseInsensitiveContains("LaserJet 1020") == true
    }

    private static func readDeviceID(_ service: io_service_t) -> String? {
        guard let device = try? IOUSBHostDevice(__ioService: service, options: [], queue: nil, interestHandler: nil) else {
            return nil
        }
        defer { device.destroy() }

        // USB printer class request GET_DEVICE_ID: the reply starts with a 2-byte length.
        let length = 1023
        guard let buffer = NSMutableData(length: length) else { return nil }
        var transferred = 0
        let request = IOUSBDeviceRequest(bmRequestType: 0xA1, bRequest: 0, wValue: 0, wIndex: 0, wLength: UInt16(length))
        do {
            try device.__send(request, data: buffer, bytesTransferred: &transferred, completionTimeout: 3)
        } catch {
            return nil
        }
        guard transferred > 2 else { return nil }
        return String(decoding: (buffer as Data).prefix(transferred).dropFirst(2), as: UTF8.self)
    }
}
