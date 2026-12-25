// swift-tools-version: 6.2
import PackageDescription

let mainActor: [SwiftSetting] = [.defaultIsolation(MainActor.self)]

let package = Package(
    name: "Jarvis",
    platforms: [.macOS(.v14)],
    targets: [
        .executableTarget(name: "Jarvis", swiftSettings: mainActor),
        .testTarget(name: "JarvisTests", dependencies: ["Jarvis"], swiftSettings: mainActor),
    ]
)
