import AppKit

let output = CommandLine.arguments.dropFirst().first ?? "Resources/AppIcon.iconset"
let outputURL = URL(fileURLWithPath: output)
try FileManager.default.createDirectory(at: outputURL, withIntermediateDirectories: true)

let sizes: [(String, CGFloat)] = [
    ("icon_16x16.png", 16),
    ("icon_16x16@2x.png", 32),
    ("icon_32x32.png", 32),
    ("icon_32x32@2x.png", 64),
    ("icon_128x128.png", 128),
    ("icon_128x128@2x.png", 256),
    ("icon_256x256.png", 256),
    ("icon_256x256@2x.png", 512),
    ("icon_512x512.png", 512),
    ("icon_512x512@2x.png", 1024)
]

for (name, size) in sizes {
    let image = NSImage(size: NSSize(width: size, height: size))
    image.lockFocus()

    NSColor(calibratedRed: 0.10, green: 0.34, blue: 0.78, alpha: 1).setFill()
    NSBezierPath(roundedRect: NSRect(x: 0, y: 0, width: size, height: size), xRadius: size * 0.22, yRadius: size * 0.22).fill()

    let body = NSRect(x: size * 0.18, y: size * 0.23, width: size * 0.64, height: size * 0.38)
    NSColor.white.setFill()
    NSBezierPath(roundedRect: body, xRadius: size * 0.06, yRadius: size * 0.06).fill()

    let paper = NSRect(x: size * 0.27, y: size * 0.50, width: size * 0.46, height: size * 0.26)
    NSColor(calibratedWhite: 0.94, alpha: 1).setFill()
    NSBezierPath(roundedRect: paper, xRadius: size * 0.025, yRadius: size * 0.025).fill()

    let tray = NSRect(x: size * 0.28, y: size * 0.15, width: size * 0.44, height: size * 0.20)
    NSColor(calibratedWhite: 0.90, alpha: 1).setFill()
    NSBezierPath(roundedRect: tray, xRadius: size * 0.025, yRadius: size * 0.025).fill()

    NSColor(calibratedRed: 0.15, green: 0.72, blue: 0.30, alpha: 1).setFill()
    NSBezierPath(ovalIn: NSRect(x: size * 0.63, y: size * 0.41, width: size * 0.10, height: size * 0.10)).fill()

    image.unlockFocus()

    guard
        let tiff = image.tiffRepresentation,
        let bitmap = NSBitmapImageRep(data: tiff),
        let png = bitmap.representation(using: .png, properties: [:])
    else {
        throw NSError(domain: "Icon", code: 1)
    }

    try png.write(to: outputURL.appendingPathComponent(name))
}
