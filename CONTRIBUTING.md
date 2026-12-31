# Contributing to CMetal

Use an Apple silicon Mac with full Xcode, the Metal toolchain and Python 3.9 or later. The [build guide](docs/guide.md) covers toolchain selection and pipeline caching. The default build and core tests use local sources.

## Reproduce a problem

1. Record `./build/cmetal --version`, `sw_vers`, `xcodebuild -version`, `make metal-info` and the Mac’s chip. Include the exact flags and relevant environment settings.
2. Reduce the case to the smallest C input or group of files that still fails. Make sure the expected behavior is defined for the chosen language mode and Apple ABI.
3. Compare `--cpu`, `--verify` and Apple Clang. Include stderr, exit status and expected output. For a linker problem, specify which linker was used. Remove private file paths and inputs before sharing a report.

## Develop and test

Run commands from the repository root.

```sh
make
make test
make test-sanitize
make check-docs
```

- Start in the [architecture guide](docs/architecture.md#data-flow). The [CLI](src/main.mm) and [C API](sdk/cmetal.mm) share the [host driver](src/commands.h). [src/compiler.metal](src/compiler.metal) dispatches the passes implemented in shared headers. Keep the CPU and Metal paths consistent and check bounds before writing compiler buffers.
- Add a focused regression in a [topic module](tests/compiler_cases) and register it in the matching group in [tests/test.py](tests/test.py), or update the corresponding integration driver. The [harness](tests/compiler_cases/harness.py) owns the persistent worker and Clang helpers. Compare with Clang when both implementations share code. Include a failing input for diagnostic changes and check whether a previous output survives the failure.
- Iterate with a group such as `python3 -B tests/test.py --cpu c23`, then repeat with `--verify` on a Metal device. Run `make test-metal` for the full device suite. For changes to kernels, update the [pipeline list](tests/pipelines.mtlp-json) as needed, run `make test-offline`, rebuild any local device archive and run the archive checks.
- For API work, read the [SDK guide](docs/sdk.md), update [the C client](tests/sdk/client.c) and [Swift tests](tests/sdk/swift/CompilerTests.swift), then run `make test-sdk` and `make test-sdk-metal`. Keep compiler behavior in the shared driver. Use `make sdk` before resolving the local Swift package.
- For a new source file, keep [project.yml](project.yml) and the checked-in Xcode project in sync. Run `xcodegen generate` from the root with [XcodeGen](https://github.com/yonaskolb/XcodeGen) and review the project diff. XcodeGen is optional for normal builds.
- Document flags in `--help` and the relevant [guide](README.md#documentation). Update the [changelog](CHANGELOG.md) for user-visible behavior.

Describe the change, the inputs tested, the actual results and any skipped hardware or integration tests. For performance work, include work counts and report machine load. See [testing](docs/testing.md) for the optional suites and [releasing](docs/releasing.md) for source packaging.

Contributions are intended for distribution under the same [MIT or Apache-2.0 terms](NOTICE.md) as CMetal. Keep downloaded test projects and generated artifacts out of the source tree.
