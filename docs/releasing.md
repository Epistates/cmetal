# Preparing a CMetal source release

[CMetal](../README.md) · [All guides](../README.md#documentation)

**0.2.0-rc.1** targets Apple silicon Macs. The Makefile sets macOS 13 as the deployment target and Metal 3.0 as the shader language. The validation machine is an M4 Max running macOS 27.3.1, Xcode 27.2 and Apple Clang 21.0.0. Other hardware, the oldest deployment target and other Xcode releases need separate validation.

A release contains source, tests, examples, documentation, both licenses, the Xcode project and a per-file SHA-256 manifest. Compilation takes place on the recipient’s Mac. Device archives, downloaded test corpora, machine-specific build products and signing identities stay outside the package.

## Verify the published source

Download the two named assets `cmetal-0.2.0-rc.1.tar.gz` and `cmetal-0.2.0-rc.1.tar.gz.sha256` from the [GitHub prerelease](https://github.com/epistates/cmetal/releases/tag/v0.2.0-rc.1). GitHub also creates automatic source snapshots with different archive contents. The supplied checksum applies only to the named asset. Run these commands in a fresh directory with the two downloads.

```sh
shasum -a 256 -c cmetal-0.2.0-rc.1.tar.gz.sha256
tar -xzf cmetal-0.2.0-rc.1.tar.gz
cd cmetal-0.2.0-rc.1
shasum -a 256 -c MANIFEST.sha256
make check-docs
make demo
```

## Check a candidate

Use a fresh checkout. Run the following from its root and record the commands, versions, device and any skips. See [the build guide](guide.md#troubleshooting) for setup issues.

```sh
sw_vers
xcodebuild -version
xcrun clang --version
swift --version
python3 --version
make metal-info
make
./build/cmetal --version
./build/cmetal --help
make check-docs
make test test-numeric test-sanitize
make test-sdk sdk-stats
make test-offline
```

The CPU tests exercise native programs and Clang interoperability. Check [archive preparation](guide.md#precompile-metal-pipelines) and [SDK embedding](sdk.md) from a clean extraction. The SDK builds its local XCFramework on the recipient’s machine. Check that the version string and ABI declarations match the SDK guide. A change to the C ABI requires compatibility review before release. The sanitizer target instruments the host implementation. Offline translation checks every kernel for a fixed GPU family. Run the following on hardware to cover Metal execution, pipeline loading, the C host and the freestanding guest.

```sh
make test-metal-archive
CMETAL_BINARY_ARCHIVE="$PWD/build/device.metallib" make test-sdk-metal test-metal-host-metal test-boot-metal bench-stats
```

The archive requires the [matching GPU and OS](guide.md#precompile-metal-pipelines). The **cmetal-archive → My Mac** scheme runs the same checks in Xcode. Confirm that this scheme is still selected after regenerating the project. If the first test times out, follow the [troubleshooting steps](guide.md#troubleshooting). For a run without a precompiled archive, unset `CMETAL_BINARY_ARCHIVE` and use `make test-metal`. For the guest, ensure hardware virtualization is available. Install `ld.lld` for the additional Clang guest and fetch zlib for the compressed input check.

## Integration coverage

Use the [upstream test instructions](testing.md#test-real-c-projects) to obtain the exact inputs. Run the CPU and Metal variants for each available project. For the complete FFmpeg configuration use `make test-ffmpeg-full-metal FFMPEG_OPT=-O2` or follow the staged Xcode procedure in the testing guide. Run all 22 groups with the same compiler revision before combining them.

For the current source tree, review the following results alongside the normal regression output. The published prerelease predates the expanded checks.

- The gpucc reference fixture reports 39 passing checks at each optimization level with each linker.
- The [portable GPUCC comparison](testing.md#test-real-c-projects) covers 260 programs. Include all four optimization levels and both supported linkers, and record whether Clang needed the Unicode header supplement.
- The portable FFmpeg build on the test Mac comprises 1,881 library files and 16 command-line program files. Check all seven libraries and both programs, including the 33 lossless streams and 231 decoded frames.
- With Clang, LLD and zlib available, the [guest matrix](../tests/boot.py) covers 135 multicore boots across nine hosts, five guests and three core counts, plus 16 decompression boots. Check the reported counts and CRC.
- The [Metal host check](../tests/metal_host.py) executes the ordinary and embedded-shader applications. On a headless machine the CPU version can skip GPU execution. Record that distinction.

Use `--stats` when other processes are active. Keep wall-clock comparisons out of release claims until repeated under controlled conditions. [Historical measurements](architecture.md#historical-measurements-and-limitations) describe earlier builds.

## Package the reviewed source

Update [the version constant](../src/version.h), [README](../README.md), [changelog](../CHANGELOG.md) and this page together. Review [notices and licensing](../NOTICE.md). Regenerate the project with XcodeGen if the file list changed. Review new files with `git status --short --untracked-files=all` and stage the intended source changes.

```sh
git diff --cached --check
git diff --cached --stat
make dist
```

[The packer](../scripts/pack-source.py) reads the Git index. It refuses unstaged changes to tracked files and excludes untracked files. In a clean checkout it packages the checked-out revision. It uses sorted paths, fixed timestamps, normalized ownership and the executable bit from Git. The archive name comes from the version constant. A second run with the same index and toolchain should give the same SHA-256.

## Verify the package independently

Run this block from the repository root. The checksum file contains a relative filename. Check it in the release directory before unpacking, then check every file in the extracted directory. Keep the package outside any build tree you plan to clean.

```sh
(
    set -eu
    cd build/release
    name=cmetal-0.2.0-rc.1
    shasum -a 256 -c "$name.tar.gz.sha256"
    scratch=$(mktemp -d)
    tar -xzf "$name.tar.gz" -C "$scratch"
    cd "$scratch/$name"
    shasum -a 256 -c MANIFEST.sha256
    make check-docs
    make
    ./build/cmetal --version
    ./build/cmetal --cpu examples/fibonacci.c -o build/fibonacci
    ./build/fibonacci
    make test test-sdk
)
```

Check for the [expected Fibonacci output](../README.md#build-and-run). Repeat the GPU quick start on a Mac with a visible Metal device. The source extraction needs no Git metadata to build or test. Packaging itself requires a Git checkout.

## Publication boundary

`make dist` writes the archive and its checksum under `build/release/`. It does not commit, tag, publish, sign or notarize anything. Before publication, record the final commit and checksums, confirm the changelog and supported configurations and review any skipped checks. Treat a tag, public upload or binary distribution as a separate release decision.
