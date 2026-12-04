// swift-tools-version: 5.10
import PackageDescription

let package = Package(
    name: "TrofeoStream",
    platforms: [.macOS(.v14)],
    products: [
        .executable(name: "TrofeoStream", targets: ["TrofeoStream"]),
    ],
    targets: [
        // CGVirtualDisplay is private API; this shim looks its classes up at runtime.
        .target(
            name: "VirtualDisplay",
            path: "Sources/VirtualDisplay",
            cSettings: [.unsafeFlags(["-fobjc-arc"])],
            linkerSettings: [.linkedFramework("CoreGraphics"), .linkedFramework("AppKit")]
        ),
        // Baseline JPEG for FRAME_JPEG: ImageIO always writes restart markers, which the firmware rejects.
        .target(name: "StbJPEG", path: "Sources/StbJPEG", cSettings: [.unsafeFlags(["-O3"])]),
        .target(
            name: "TrofeoCore",
            dependencies: ["VirtualDisplay", "StbJPEG"],
            path: "Sources/TrofeoCore",
            linkerSettings: [
                .linkedFramework("IOUSBHost"), .linkedFramework("ScreenCaptureKit"),
                .linkedFramework("Accelerate"), .linkedFramework("CoreImage"),
            ]
        ),
        .executableTarget(name: "TrofeoStream", dependencies: ["TrofeoCore"], path: "Sources/TrofeoStream"),
        .executableTarget(name: "trofeo-selftest", dependencies: ["TrofeoCore"], path: "Sources/SelfTest"),
    ]
)
