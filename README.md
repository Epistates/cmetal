# MetalC

MetalC is an experimental C compiler for Apple silicon inspired by [gpucc](https://github.com/kklemon/gpucc). Metal compute kernels preprocess C, parse declarations and functions, optimize the code and write arm64 Mach-O objects. Programs run on the CPU. The default linker is Apple’s. An optional GPU linker builds native executables and freestanding ELF64 images.

**0.2.0-dev** is the development version. **0.1.0-rc.1** is the previous source release candidate. Read the [release notes](CHANGELOG.md) and [language limits](docs/language.md#language-boundary) before using it on a new project.

## Build and run

Use an Apple silicon Mac, full Xcode with [the Metal toolchain](https://developer.apple.com/documentation/xcode/downloading-and-installing-additional-xcode-components), and Python 3.9 or newer for tests. The deployment target is macOS 13 and the shaders use Metal 3.0. Run these commands from the project root.

```sh
make metal-info
make
./build/metalc --version
./build/metalc --verify --stats examples/fibonacci.c -o build/fibonacci
./build/fibonacci
```

The `--stats` line starts with the GPU name, for example `Apple M4 Max |`. The program prints the following sequence.

```text
0 1 1 2 3 5 8 13 21 34 55 89
```

The first Metal run may spend several minutes compiling pipelines. For repeated runs on macOS 14 or later, [precompile the pipelines](docs/guide.md#precompile-metal-pipelines) on the target Mac.

```sh
make metal-archive
METALC_BINARY_ARCHIVE="$PWD/build/device.metallib" \
  ./build/metalc --verify --stats examples/fibonacci.c -o build/fibonacci
./build/fibonacci
```

If the current session cannot see a GPU, use `./build/metalc --cpu examples/fibonacci.c -o build/fibonacci`. Building the compiler still requires the Metal toolchain. See [troubleshooting](docs/guide.md#troubleshooting) if a build or run fails.

| Mode | Behavior |
| --- | --- |
| Default | Compile on Metal and report a device error if Metal is unavailable |
| `--verify` | Also run the CPU implementation and compare preprocessing, diagnostics and output bytes |
| `--cpu` | Run the shared passes on the CPU |
| `--stats` | Report work counts without timing |
| `--profile` | Report counts and timings, which depend on system load |

## Embed the compiler

Use the [C ABI or Swift package](docs/sdk.md) to compile source buffers to Mach-O objects and reuse pipelines across calls. Building the CLI, preparing an archive and using the SDK require no Python. Regression and integration tests use Python to drive native executables.

```sh
make sdk
make test-sdk
make sdk-stats
```

Run `make sdk` before adding the local Swift package to your app. The [Swift client](examples/sdk/profile/main.swift) compares the SDK and CLI. A minimal [C client](examples/sdk/compile.c) links directly to `libmetalc`.

```swift
import MetalC

let compiler = try Compiler(mode: .cpu)
let result = try compiler.compile("int square(int x) { return x * x; }", arguments: ["-O2"])
print(result.object.count)
```

Use `.verify` to compare the CPU and GPU. To run the SDK checks with precompiled pipelines, use `METALC_BINARY_ARCHIVE="$PWD/build/device.metallib" make test-sdk-metal`.

## Try the examples

```sh
# Compile and link two translation units on Metal
./build/metalc --verify -fuse-ld=metal examples/primes/main.c examples/primes/prime.c -o build/primes
./build/primes

# Build a C23 host with its Metal shaders embedded in the executable
make metal-lines-embedded METALC_MODE=--verify
./build/metal-lines-embedded src/compiler.metal src/main.mm

# Boot a small freestanding guest on four virtual CPUs
make boot-run METALC_MODE=--verify CORES=4
```

The last example requires hardware virtualization. It signs a local host with the Hypervisor entitlement and runs the included C guest. See [Metal and Hypervisor examples](docs/demos.md) for its entry point, memory map and debugging commands.

## Scope and verification

MetalC accepts subsets of C99, C11, C17 and C23 and selected GNU extensions. It uses built-in headers and a bounded compiler workspace. macOS programs use the Apple arm64 ABI. The ELF target retains that ABI and has no operating system or C runtime. Treat this as a research compiler and check your programs against Clang.

```sh
make test
make test-metal-archive
make check-docs
```

`make test-metal-archive` runs the GPU compiler suite. To run the generated program’s own Metal kernels as well, use `METALC_BINARY_ARCHIVE="$PWD/build/device.metallib" make test-metal-host-metal`. Use `make test-metal` to run the compiler suite without a device archive. See [testing](docs/testing.md) for the sanitizer, offline translation and hardware checks.

The [integration suite](docs/testing.md#test-real-c-projects) covers gpucc’s reference tests, zlib, Lua, Zstandard, SQLite, Mbed TLS, libpng, PCRE2, TinyCC and FFmpeg. Optional downloads stay under `build/`. The tests compare executed results, binary data, symbols and diagnostics. Use work counts for comparisons while other jobs are running.

## Documentation

| Guide | Contents |
| --- | --- |
| [Build and use MetalC](docs/guide.md) | Xcode, command-line options, optimization, debugging, worker mode, linking and Make |
| [C and Swift SDK](docs/sdk.md) | Embedding, object bytes, session ownership, errors and profiling |
| [C language support](docs/language.md) | Standards, headers, C23, preprocessing, extensions and limits |
| [C examples](docs/examples.md) | Types, control flow, data layout, threads, atomics, NEON and assembly |
| [Metal and Hypervisor demos](docs/demos.md) | Embedded shaders and multi-core arm64 guests |
| [Testing](docs/testing.md) | Reproducible checks, upstream sources and measurement caveats |
| [Architecture](docs/architecture.md) | GPU passes, memory ownership, ABI, code generation and file formats |
| [Contributing](CONTRIBUTING.md) | Development workflow and regression tests |
| [Release checklist](docs/releasing.md) | Verification, packaging and publication decisions |
| [Sources and acknowledgments](NOTICE.md) | Inspiration, specifications and optional external projects |

## License

Copyright (c) 2026 Epistates, Inc

Choose either the [MIT License](LICENSE-MIT) or the [Apache License, Version 2.0](LICENSE-APACHE) for MetalC. The SPDX expression is `MIT OR Apache-2.0`. See [NOTICE.md](NOTICE.md) for the reference compiler and external test inputs.
