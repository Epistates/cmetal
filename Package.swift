// swift-tools-version: 5.9

import PackageDescription

// Run "make sdk" after checkout to build the local, arm64 macOS binary
// from the same C++ and Metal sources as the standalone CLI.
let package = Package(
    name: "MetalC",
    platforms: [.macOS(.v13)],
    products: [
        .library(name: "MetalC", targets: ["MetalC"])
    ],
    targets: [
        .binaryTarget(name: "CMetalC", path: "build/CMetalC.xcframework"),
        .target(
            name: "MetalC", dependencies: ["CMetalC"], path: "sdk/MetalC",
            linkerSettings: [
                .linkedFramework("Foundation"), .linkedFramework("Metal"), .linkedLibrary("c++")
            ]
        ),
        .executableTarget(name: "metalc-profile", dependencies: ["MetalC"], path: "examples/sdk/profile"),
        .testTarget(name: "MetalCTests", dependencies: ["MetalC"], path: "tests/sdk/swift")
    ]
)
