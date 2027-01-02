// swift-tools-version: 5.9

import PackageDescription

// Run "make sdk" after checkout to build the local, arm64 macOS binary
// from the same C++ and Metal sources as the standalone CLI.
let package = Package(
    name: "CMetal",
    platforms: [.macOS(.v13)],
    products: [
        .library(name: "CMetal", targets: ["CMetal"])
    ],
    targets: [
        .binaryTarget(name: "CMetalCore", path: "build/CMetalCore.xcframework"),
        .target(
            name: "CMetal", dependencies: ["CMetalCore"], path: "sdk/CMetal",
            linkerSettings: [
                .linkedFramework("Foundation"), .linkedFramework("Metal"), .linkedLibrary("c++")
            ]
        ),
        .executableTarget(name: "cmetal-profile", dependencies: ["CMetal"], path: "examples/sdk/profile"),
        .executableTarget(name: "cmetal-batch", dependencies: ["CMetal"], path: "examples/sdk/batch"),
        .testTarget(name: "CMetalTests", dependencies: ["CMetal"], path: "tests/sdk/swift")
    ]
)
