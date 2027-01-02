# Embed CMetal in C or Swift

[CMetal](../README.md) · [All guides](../README.md#documentation)

Use the SDK to keep one compiler alive inside a macOS app, build tool or editor. The session owns the Metal device, queue, pipelines and reusable compiler buffers. A request takes either a source buffer or a list of file-based compiler arguments. Each result owns its output. The CLI, C API and Swift module use the [same compilation and linking code](../src/commands.h).

## Build the SDK

Use an Apple silicon Mac with full Xcode, the Metal toolchain and Swift 5.9 or newer. Run the following commands from the checkout or an extracted [source archive](releasing.md). The compiler and SDK target arm64 macOS 13 or later.

```sh
make sdk
make test-sdk
```

| Output | Purpose |
| --- | --- |
| [include/cmetal.h](../include/cmetal.h) | Public C ABI, version 1 |
| `build/libcmetal.dylib` | Dynamic library with install name `@rpath/libcmetal.dylib` |
| `build/libcmetal.a` | Static library for direct linking |
| `build/CMetalCore.xcframework` | Static library and C module used by the [Swift package](../Package.swift) |
| [CMetal](../sdk/CMetal/Compiler.swift) | Swift types, validation, owned results and errors |

Run `make sdk` before opening the Swift package, and again after changing the native sources or shaders. The local binary target is generated from this checkout. A fresh remote SwiftPM checkout by itself has no binary target. Use a **local package dependency** pointing at the prepared directory. The SDK build uses local Xcode tools without Python, network access or third-party packages. The Make targets compile the Swift clients against the generated XCFramework with `swiftc` and run the test bundle with `xcrun xctest`. They work independently of SwiftPM. To exercise package resolution after `make sdk`, use `swift test` or the local dependency described below.

The static archive uses deterministic metadata. Given identical `sdk.o` and `shaders.o` bytes, file timestamps and owner IDs do not affect `libcmetal.a`. `make test-sdk` repacks copies with different timestamps and compares the archive with the library inside the XCFramework. Compiler and shader toolchain versions can still change the objects.

## Swift

In Xcode, add the prepared CMetal directory as a local package and select the `CMetal` product. For a Swift package alongside a directory named `cmetal`, add `.package(path: "../cmetal")` to the package dependencies and `.product(name: "CMetal", package: "cmetal")` to the target dependencies. Set the consuming package's macOS platform to at least `.v13`.

```swift
import Foundation
import CMetal

let compiler = try Compiler(mode: .cpu)
let output = try compiler.compile(
    "int square(int x) { return x * x; }",
    filename: "math.c",
    arguments: ["-O2", "-std=c11"]
)
try output.object.write(to: URL(fileURLWithPath: "math.o"))
print(output.bufferAllocations, output.pipelineCount)
```

The default is `.metal`. Choose `.verify` to run the Metal and CPU implementations together. Use `.cpu` without a visible GPU. No mode silently switches to another implementation.

`compile` accepts a UTF-8 `String` or raw `Data`. The filename supplies the spelling for diagnostics, debug information and `__FILE__`, and the starting directory for quoted includes. The root buffer shadows an on-disk file with the same normalized path, even for self-includes. Other headers and embedded resources come from the normal file search. The [language limits](language.md#language-boundary) still apply. A single source is limited to 16 MiB.

For file-based operations, pass the same trusted argument array you would use after `cmetal`. This example reads the [primes example](../examples/primes) from the checkout.

```swift
let expanded = try compiler.run(["-E", "examples/primes/main.c"])
print(String(decoding: expanded.standardOutput, as: UTF8.self))

do {
    let link = try compiler.run(["-O2", "examples/primes/main.c", "examples/primes/prime.c",
                                 "-o", "build/primes"])
    FileHandle.standardError.write(link.standardError)
} catch CompilerError.failed(let result) {
    print(result.status, result.diagnostics)
}
```

Pass [`--facts`](guide.md#inspect-function-output) to get the per-source JSON report in `standardOutput` or `cmetal_result_stdout`. In-memory compilation still returns the Mach-O object separately. A CPU session reads [`CMETAL_CPU_JOBS`](guide.md#compile-several-files-together) when the session is created.

For [whole program optimization](guide.md#inline-across-source-files), pass `-O3` and all C input paths together to Swift `run` or C `cmetal_run`. Read `cross_file_inlines` in each report to see how many substitutions came from other files. Single-buffer object compilation applies only the local optimizations.

A failed request throws `CompilerError.failed` with a complete `Compilation`. Inspect `standardOutput` and `standardError` as bytes to preserve non-UTF-8 data. The `diagnostics` convenience property decodes stderr as UTF-8. Swift checks for embedded NULs in C strings and reports invalid arguments before passing them to C. The result data belongs to Swift and stays valid after the next request or session destruction.

## C

The [complete C client](../examples/sdk/compile.c) compiles an in-memory program to stdout, closes the session and uses the object bytes. Build the client with Clang, then link and run its output.

```sh
make sdk
xcrun clang -Iinclude examples/sdk/compile.c -Lbuild -lcmetal \
  -Wl,-rpath,@loader_path -o build/embed
./build/embed --cpu > build/hello.o
xcrun clang build/hello.o -o build/hello
./build/hello
```

The program prints `Hello from CMetal`. The example keeps the dynamic library beside the client. When embedding in a macOS app, include and sign the library in your app's frameworks directory and configure its run path, or link the static archive with `-lc++ -framework Metal -framework Foundation`. The static and dynamic SDKs both embed the compiler's shaders separately from any Metal library the host uses.

Use [cmetal.h](../include/cmetal.h) as the ABI reference.

1. Compare `cmetal_abi_version()` with `CMETAL_ABI_VERSION`. The compiler's release string from `cmetal_version()` is independent of ABI compatibility.
2. Call `cmetal_session_create` once per compiler. If it returns `NULL`, inspect and destroy the optional error result.
3. Use `cmetal_compile` with source bytes and compilation flags, such as `-O2`, `-DNAME=1` and `-Iheaders`. Use `cmetal_run` for preprocessing to stdout, multiple inputs, dependency files, archives, file outputs and linking. Pass the argument count without a program name. A zero count accepts a null argument vector.
4. Check `cmetal_result_status`. Zero means success. A null result indicates allocation failure. Only a successful `cmetal_compile` returns object bytes. The output and diagnostic views are length-delimited. Copy them before destroying the result if they need to live longer.
5. Destroy every owned result, including errors, with `cmetal_result_destroy`. Call `cmetal_session_destroy` after the last request has finished.

## Sessions and files

Each call is synchronous. A session serializes concurrent calls, and independent sessions can run concurrently. Use a background task when compiling in a GUI. Coordinate any writes to shared paths yourself. Relative paths use the process working directory. Keep that directory stable while requests are running. The SDK leaves the working directory, environment, signal handlers and standard streams under the host's control.

Treat source, flags and filenames as trusted. Includes and C23 resources may read files, and file requests may create outputs or invoke Apple's linker, signer and debug tools. The SDK provides no isolation from the calling process. Execution mode is selected at creation. `--worker`, `--build`, `--prepare-archive` and device selection are CLI operations.

## Metal verification and profiling

[Prepare the archive](guide.md#precompile-metal-pipelines) on the target Mac. With no explicit SDK override, a session reads `CMETAL_BINARY_ARCHIVE` once at creation.

```sh
make metal-archive
CMETAL_BINARY_ARCHIVE="$PWD/build/device.metallib" make test-sdk-metal
CMETAL_BINARY_ARCHIVE="$PWD/build/device.metallib" make sdk-stats CMETAL_MODE=--verify
```

| Swift archive argument | C archive argument | Effect |
| --- | --- | --- |
| `.environment` | `NULL` | Use the environment setting if present |
| `.disabled` | `""` | Allow runtime compilation without an archive |
| `.file(path)` | Nonempty path | Require that archive, with no fallback on a pipeline miss |

CPU sessions ignore the archive. The archive is device and toolchain specific. Keep it separate from the portable source package.

Use the [Swift profiling client](../examples/sdk/profile/main.swift) to compare object bytes between the standalone CLI, a new session, repeated in-memory compiles and a resident file request. All use `-O2`. `make sdk-stats` reports counts only. `pipelineCount` is the number of cached pipelines after the request. `bufferAllocations` counts new compiler buffers for that request, excluding the C result and the Swift copies.

```sh
make sdk-stats
make profile-sdk SDK_REPEATS=10 SDK_INPUT=examples/fibonacci.c
make profile-sdk CMETAL_MODE=--metal
```

Profiling defaults to the CPU. `--metal` here selects the SDK's Metal mode and runs the CLI with its default mode. `--verify` includes reference work. The CLI sample includes launch and file I/O. Session creation is separate. The first in-memory call can create pipelines. The median covers only subsequent in-memory requests, including the Swift result copy. The resident file request includes file I/O. The final compiler report describes the last in-memory request. Use a quiet machine for comparisons.
