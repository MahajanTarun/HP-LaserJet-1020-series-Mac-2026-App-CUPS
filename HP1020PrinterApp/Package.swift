// swift-tools-version: 5.9

import PackageDescription

let package = Package(
    name: "HP1020PrinterApp",
    platforms: [
        .macOS(.v13)
    ],
    products: [
        .executable(name: "HP1020PrinterApp", targets: ["HP1020PrinterApp"])
    ],
    targets: [
        .executableTarget(name: "HP1020PrinterApp"),
        // Swift Testing (ships with the Command Line Tools; XCTest does not).
        .testTarget(name: "HP1020PrinterAppTests", dependencies: ["HP1020PrinterApp"])
    ]
)
