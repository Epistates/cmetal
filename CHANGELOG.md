# CMetal changelog

## Unreleased

- Compile [independent in-memory sources](docs/sdk.md#independent-inputs) in C or Swift. Each input gets its own object or diagnostic, with optional function facts and shared work counts.
- Extend the [C23 subset](docs/language.md#use-c23) with scalar and aggregate `constexpr` objects, constant structure members, fixed enum types, empty initializers, unnamed parameters, labels before declarations and standard attribute queries.
- Implement [C11 atomic pointers and small atomic records](docs/examples.md#atomic-objects) on arm64. C11 pointer updates count elements. GNU built-ins on ordinary pointers count bytes.
- Support alignment through 4,096 bytes for objects and members, including stack allocations and partial links. Thread-local storage retains its 16 byte maximum.
- Preserve logical file names and line numbers from `#line` in diagnostics and debug information. Classify real floating point values and compare unordered operands from their IEEE representations.
- Add a [portable GPUCC comparison](docs/testing.md#test-real-c-projects) with 260 pinned programs and mixed Clang calls.
- Add [`-O3`](docs/guide.md#inline-across-source-files) with loop rotation, another pass over constants after inlining and cross-file inlining for executables built from C sources. `-O1` remains the default.
- Add [`--facts`](docs/guide.md#inspect-function-output) to report function sizes, optimization counts and direct branch targets as JSON Lines in the CLI, worker and SDK.
- Keep scalar floating point operands and results in arm64 registers across eligible operations. Preserve each rounding step, including conversions between precisions.
- Keep frequently used local variables in saved registers when inlining or a tail call removes the last ordinary call in a function.
- Read the target of a compound assignment after a call on the right that can modify it. Evaluate the target address once.
- Support GNU function attributes including `noipa` and `noclone`, and [typed library calls](docs/language.md#gnu-extensions-and-built-ins) for allocation, termination and absolute values without headers.
- Fix argument reuse in expanded inline calls when a parameter appears again after a binary operation.
- Scan normalized lines and copy independent output ranges in parallel on Metal. Copy short lines directly and expand single token object macros in place. Preserve macro order and the physical origin of every byte.
- Parallelize more of declaration indexing and object layout on Metal. Add SIMD scanning and work sharing on the CPU, including large individual files. Use `CMETAL_CPU_JOBS` to limit CPU workers.
- Raise the `--batch-size` limit to 2,048 inputs. Use it by default for independent Metal and Verify SDK batches. Limit preprocessing to 256 root files per group.
- Size type tables per source file and share parser scratch across successive jobs in batches of short files. Report table usage and retries in `--stats`.
- Keep concurrent Xcode and Make shader builds from overwriting each other's temporary files. Preserve the previous library when compilation fails.
- Make the [static SDK library](docs/sdk.md#build-the-sdk) independent of object timestamps and owner IDs.
- Extend checks for mixed compiler builds, custom sections, freestanding guests and host applications with both external and embedded Metal libraries.

## 0.2.0-rc.1

First public source prerelease of [epistates/cmetal](https://github.com/epistates/cmetal). The earlier **MetalC** name appears in local development history.

- The compiler is now `./build/cmetal` and the Xcode schemes are `cmetal` and `cmetal-archive`. For local builds from before the rename, change `METALC_*` settings to `CMETAL_*`, the test driver override to `CMETAL` and the compiler macro to `__CMETAL__`. Rebuild the device archive on the destination Mac.
- The SDK uses `import CMetal`, `<cmetal.h>`, `libcmetal` and the `cmetal_*` C symbols. Rebuild existing clients against this release. The Swift package lets Swift programs compile C source.
- `make demo` and the Xcode `testQuickStart` case compile and link Fibonacci on Metal and verify the program output.

- [Archive preparation](docs/guide.md#precompile-metal-pipelines) is now a native `cmetal --prepare-archive` command. The executable carries the pipeline manifest, tool selector and Metal IR. `make metal-archive` still uses the existing cache. The old Python archive script has been removed.
- [C ABI 1 and a Swift package](docs/sdk.md) expose reusable sessions, in-memory Mach-O objects, file requests, diagnostics and work counts. `make sdk` builds the native libraries and local SwiftPM dependency.
- `make test-sdk` exercises C and Swift clients. `make test-sdk-metal` compares GPU and CPU results. `make sdk-stats` checks object identity and reuse, and `make profile-sdk` separates first and resident requests.
- Compiler regressions now live in [topic modules](tests/compiler_cases). The five [test groups](docs/testing.md#stop-or-repeat-a-compiler-test), command line, execution order and interrupt handling are unchanged.

## 0.1.0-rc.1

Earlier local candidate for Apple silicon Macs. The examples below use current names. Start with the [build instructions](README.md#build-and-run).

### Compiler

- Metal kernels preprocess C, parse functions, generate arm64 instructions and write Mach-O objects. The same passes run on the CPU for comparison with `--verify` and for standalone compilation with `--cpu`.
- The [language subset](docs/language.md) includes C99 through C23 modes, selected GNU extensions, C23 `#embed`, Arm NEON intrinsics, inline assembly, atomics and thread-local storage.
- Choose `-O0`, `-O1` (default) or `-O2`. Generate DWARF line and function records with `-g`. Reuse a compiler with `--worker` or `--build` and inspect work counts with `--stats`.

### Output and examples

- Create individual or combined arm64 objects and static libraries. Use Apple’s linker by default for applications, dylibs and bundles. The experimental `-fuse-ld=metal` path builds native executables from C inputs with a limited set of system libraries.
- [Run a Metal application](docs/demos.md#compile-a-c-program-that-uses-metal) with a shader library embedded in its executable, or [boot a freestanding ELF64 guest](docs/demos.md#boot-a-freestanding-arm64-program) on one or more virtual CPUs with Hypervisor.framework.
- The [test suite](docs/testing.md) compares generated programs with Clang, exercises mixed-compiler calls and builds optional upstream C projects.
- The compiler suite [handles Ctrl+C](docs/testing.md#stop-or-repeat-a-compiler-test) with a short interruption message, worker cleanup and exit status 130. Individual test groups can be run separately.

### Known limitations

- This is an experimental compiler with [bounded inputs and incomplete language and header coverage](docs/language.md#language-boundary). CPU and GPU passes share code and can agree on an incorrect result. Check programs against a separate compiler.
- The build requires the Metal toolchain even for CPU use. The first device run can take several minutes. Precompiled Metal archives depend on the device, OS and embedded library.
- The native Metal linker supports a [subset of link jobs](docs/guide.md#link-an-executable-on-metal). The freestanding ELF target uses Apple arm64 calling conventions and supplies no OS or C runtime.
- The release contains source only. Local ad hoc signatures let the examples run on the build Mac. No signed installer, binary distribution or performance guarantee is included.
