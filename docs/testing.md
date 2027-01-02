# Testing CMetal

[CMetal](../README.md) · [All guides](../README.md#documentation)

Run commands from the project root on an Apple silicon Mac with [Xcode and the Metal toolchain](guide.md#run-it). Use Python 3.9 or later. The test drivers use the standard library. Tests compile and execute local programs, so run them with trusted inputs.

- [Verify and measure](#verify-and-measure)
- [Stop or repeat a compiler test](#stop-or-repeat-a-compiler-test)
- [Test real C projects](#test-real-c-projects)
- [Build a SQLite shell](#build-a-sqlite-shell)

## Verify and measure

Start with `make test`. On a Mac with a visible GPU, follow with `make test-metal`. If the first compile takes several minutes, use `make test-metal-archive` to [prepare an archive](guide.md#precompile-metal-pipelines) before starting the suite. Xcode runs the same Python groups through [MetalTests](../tests/MetalTests.m) using `/usr/bin/python3`. Select the individual tests to avoid benchmarks. Hardware virtualization is only needed for the [boot suite](demos.md#boot-a-freestanding-arm64-program). See the [release checklist](releasing.md) for a repeatable verification order.

| Command | What it checks |
| --- | --- |
| `make demo` | Compiles and links Fibonacci with Metal, prints the CLI commands and compiler work counts, then checks the sequence. Xcode runs this as `testQuickStart` |
| `make test` | Builds the Metal library, runs the shared passes on the CPU, links and executes native code, and compares results with Clang |
| `make test-metal` | Runs the same suite with Metal and CPU object and diagnostic comparisons |
| `make test-archive` | Overlapping shader builds, recovery after a failed compile, standalone CLI, tool selection, corrupt cache recovery, pipeline validation and cancellation using simulated tools. Included in `make test` |
| `make test-sdk` | [C and Swift clients](sdk.md) on CPU, ABI, virtual sources, independent batches, object parity with the CLI, Clang linkage, concurrency and diagnostics |
| `make test-sdk-metal` | Same clients with Metal and CPU comparison. Xcode's `testSDK` also runs the Swift profiling clients in counts mode |
| `make sdk-stats` | File and in-memory requests with byte comparisons and no elapsed times. Use `CMETAL_MODE=--verify` on a GPU |
| `make sdk-batch-stats` | [Independent SDK requests](sdk.md#compare-separate-and-batched-requests) with CPU comparison, including mixed failures. Use `make profile-sdk-batch` for alternating measurements. |
| `make profile-sdk` | [Profile](sdk.md#metal-verification-and-profiling) a new and a resident SDK session on a quiet machine |
| `make test-sanitize` | Runs the CPU suite and C SDK client with AddressSanitizer and UndefinedBehaviorSanitizer. Use `make test-sdk-sanitize` for just the C client |
| `make test-tsan` | Runs the CPU frontend group under ThreadSanitizer, including parallel preprocessing, parsing, object generation and retries |
| `make test-boot` or `make test-boot-metal` | Links ELF64 images, verifies DWARF, boots C programs with one, two and four virtual CPUs and optionally decompresses data with zlib |
| `make test-metal-host` | Runs the Foundation checks, builds the sample with the CPU compiler and runs the scan if a GPU is available |
| `make test-metal-host-metal` | Requires the GPU for both C compilation and execution of the sample’s compute kernels |
| `make test-scan` | Checks normalized lines, parallel output copies, source locations and diagnostics, all 65,536 adjacent byte pairs at five offsets, all fifteen lexer states and every chunk prefix through 16 MiB |
| `make test-numeric` | Compares integer-based floating-point folding with native binary16, binary32 and binary64 operations |
| `make test-offline` | Uses the Metal translator to compile every [compute pipeline](../tests/pipelines.mtlp-json) for `applegpu_g16g` with a macOS 15 target |
| `make test-metal-archive` | Builds a device-specific archive and requires all Metal pipelines in the verification suite to load from it |
| `make test-reference-metal test-kernel-metal test-zlib-metal test-lua-metal test-zstd-metal test-mbedtls-metal test-sqlite-metal test-ffmpeg-metal test-tinycc-metal test-pcre2-metal test-libpng-metal` | Runs the optional [upstream integration checks](#test-real-c-projects) |
| `make header-work` or `make header-work-metal` | Compares preprocessing steps, rounds, object bytes and Make dependencies with and without shared includes and guard caching. Fetch zlib, Lua, Zstandard and Mbed TLS first. Xcode runs the Metal check as `testHeaderWork` |
| `make bench-stats` or Xcode's `testWorkCounts` | Reports thread counts and compiler buffer use for the same four workloads as `make bench`, checks object bytes and runs linked calls without timing them |
| `make bench` | Measures 2,048 functions in one file, 64 equal files, 64 uneven files and 64 files sharing a macro header. Checks object bytes and runs linked calls |
| `make bench-compare` or Xcode's `testCompareBackends` | Compares CPU and Metal on those four workloads and an 8,192 function batch across 256 files |
| `python3 tests/bench.py --cpu --files 64` | Measures the multi-file workload on the CPU |

To check how much work the compiler performs during a busy session, use `--stats`. It reports counts on stderr without collecting a benchmark sample. The preprocessor reports active visits, skipped visits, header cache hits, host requests, macro replacement cache hits, rescans and token moves. One move copies one existing token to make room for a replacement or close a gap in the expansion buffer. A preprocessing step counts a line or a token visited during expansion. Shared steps and guarded steps count work skipped by prefix copies and include guards. The preprocessor still charges these steps against each input's limit. The compiler reports object bytes, instruction bytes across all code sections, inlined calls, tail calls, new allocations, retained capacity and private definitions removed. The shared source count reports expanded bytes the compiler read directly from the Metal preprocessing buffer. It excludes plain inputs and any text copied into a separate source buffer. The shared scratch count shows how many bytes the current batch reuses for parser state and object output. Shared state and shared token counts report retained storage reused across preprocessing and compilation. The symbol slot count describes the final attempt of this batch. The symbol bytes avoided compare retained capacity with reserving the maximum number of symbols for every file. These figures measure buffer capacity, which may differ from physical memory use. For larger batches, Metal also reports the numbers of parse, initializer and symbol jobs. The scheduled thread count includes the GPU scheduler and padding in the final threadgroup. The direct count models the same passes with two threads per source chunk, capped at 4,096 for each parser pass. A thread can process several symbols. These counts describe grid sizes and cannot predict elapsed time. Run the same batch twice to see how the header cache and buffers behave on the second pass.

```sh
./build/cmetal --verify --stats --repeat 2 -c examples/polygon.c -o build/polygon.o
python3 tests/bench.py --stats --files 64 --headers
```

For a timing run, pass `--repeat 7 --profile -c`. Each batch runs seven times before the driver writes its final objects. Preprocessing reports root and header counts, rounds and elapsed time separately. The compilation line reports batch totals, compiler wall time, new or enlarged compiler buffers, retained buffer capacity and, on Metal, whole-command GPU time. The allocation count excludes allocations made during preprocessing and ordinary host bookkeeping. When a preprocessing buffer becomes a compiler buffer, its capacity counts toward the compiler total. The driver verifies and stages the final Mach-O bytes directly from the compiler’s object buffer.

When the Metal preprocessor indexes lines, `parallel line copies` counts queued copies of eight or more output bytes across all dispatches, including work repeated on a retry. The ordered worker copies shorter lines directly. These lines still count toward the step limit. The [scan test](../tests/normscan.cpp) runs the same kernels on the CPU in reverse order. It varies slice alignment and the output capacity, forces macro bucket collisions and verifies the first token over the step limit. On Metal, `--verify` also compares the original location of each expanded byte, including the end sentinel.

For CPU batches the `CPU worker slots` field appears above one slot. It reports the [concurrency limit](architecture.md#scheduling-files-on-the-cpu) for compilation or the highest limit across preprocessing rounds. The system decides how many workers run at once. The [batch tests](../tests/compiler_cases/batches.py) compare debug objects against single-file compilations, reverse the input order, exercise shared headers and expansion growth, exercise strided Metal jobs with 65 parser slots, force growth in both the symbol and type tables and check that errors leave existing output files untouched. The range tests compare one, three and eight slots, mix files with and without initializers, call through 161 functions across range boundaries and place eight large definitions in the reverse order of their declarations.

The same tests place densely packed prototypes at all 128 byte offsets within a chunk. A sparse file exercises the ordered fallback. Conflicting declarations and duplicate definitions must retain their diagnostics and leave earlier objects intact. In Metal verification the CPU implementation independently parses the additional headers in source order.

The layout tests compile the same sources individually and in a batch at `-O0`, `-O2` and `-O1 -g`. They compare the complete objects for 31 through 33, 63 through 65, 257 and 1,025 functions. Cases mix local and exported symbols and vary name lengths. A call, function name literal, data object or weak symbol at the end checks that a late exception still follows the ordinary layout.

The [differential test](../tests/compiler_cases/batches.py) links CMetal's objects at each optimization level to a common Clang harness. It compares 33,858 function results per level with a program compiled entirely by Clang, along with side effects and an eight argument call. It also checks that a repeated build at the default level produces exactly the same object as explicit `-O1`. It then compiles both the harness and candidates at `-O3` in one request, checks that cross-file inlining took place and compares the complete output with the Clang executable.

The [optimization tests](../tests/compiler_cases/optimization.py) compare [function reports](guide.md#inspect-function-output) against aggregate work counts, saved object bytes and per-file CPU results. They check direct branch offsets and targets against the Mach-O relocation table, including renamed symbols and a complex multiplication helper. They cover all four optimization levels, a Unicode path containing quotes, preprocessing, worker reuse, and a failure in a later batch. The [Swift SDK test](../tests/sdk/swift/CompilerTests.swift) checks that in-memory compilation returns one complete JSON object even with repeated passes. It also switches levels on one resident session and checks the per-file decisions when linking an ELF image.

The same suite exercises repeated arguments in local and imported calls. A Clang caller checks 1,331 input triples against code compiled at each level, including signed zero, subnormals, infinities, NaN payloads, branch joins and spills. Clang runs with contraction disabled so the reference rounds each operation separately. The tests also cover all 256 placements of eight arguments in the integer and floating point register banks and four nine-argument cases. They inspect the instructions of small functions with `otool`.

The `-O3` tests compare 3,960 loop results and 7,708 products against Clang. They cover short-circuit conditions, jumps into loop bodies, case tables, nested statement expressions, variable-length arrays and addressable labels. A 67-caller program varies declaration indices and group size, then compares every reported decision. Other fixtures check forwarding chains, cycles, live side effects, weak symbols, `noinline`, assembler names, address taking, incompatible declarations and recovery after an error. The [boot tests](../tests/boot.py) also link the [mix helper](../examples/mix/mix.c) into a freestanding guest.

The [worker tests](../tests/compiler_cases/batches.py) change a file while preserving its timestamp and size. They also add and remove an optional header checked only with `__has_include` and introduce an earlier match for a real include. The object and dependency file must reflect the current search and stay intact if the new header has an error.

## Comparing the backends

Run `make bench-compare` on a Mac with a Metal device. Xcode's `testCompareBackends` calls this target too, so both backends use the optimized `build/cmetal` even with a Debug test scheme. The XCTest launcher uses the selected Xcode SDK for Python and Make so Swift subprocesses see the same toolchain. To measure just one workload after building, run the script directly.

```sh
python3 -B tests/bench.py --compare --files 64 --runs 11
python3 -B tests/bench.py --compare --files 256 --functions 8192 --runs 11
python3 -B tests/bench.py --compare --files 2048 --functions 2048 --runs 11
```

For each workload, the [benchmark](../tests/bench.py) starts four compiler processes in CPU, Metal, Metal, CPU order. Each process compiles one batch repeatedly. The first pass warms the buffers and pipelines. Eleven passes leave 20 measured samples per backend. The script verifies every process's output against individually compiled CPU objects, then links and calls every generated function.

Wall time includes preprocessing where applicable, compilation, and waiting for the device. It excludes process startup and reading and writing the batch files. The report gives the median and the nearest rank 95th percentile. Process CPU time sums the work of the compiler's threads, so it can exceed wall time. Metal device time comes from the command buffers and overlaps the host interval. The CPU and device columns are medians. Do not add either to wall time.

The one minute system load at the start and end provides context for scheduling noise. A similar elapsed time with lower CPU use can leave capacity for other applications. Repeat on a quieter system before making latency claims. Use `make bench-stats` for deterministic work counts.

## Stop or repeat a compiler test

The [group driver](../tests/test.py) lists the cases in execution order. The [topic modules](../tests/compiler_cases) share a [worker harness](../tests/compiler_cases/harness.py). To add a regression, put it next to related cases and call it from the matching group.

Press **Ctrl+C** once to stop a running compiler suite. The [test driver](../tests/test.py) stops its worker, removes the test directory and scratch files, prints `CMetal tests interrupted.` and exits with status 130. Make can also print `Error 130` or an interrupt message. This means the run was canceled. Only a completed run establishes a pass.

Rerun `make test-metal-archive` to start the full suite again. A matching device archive is reused. If you stopped archive preparation, rerun the same command to finish it. You don’t need to clean the build directory.

To repeat just one group after preparing the archive, run

```sh
CMETAL_BINARY_ARCHIVE="$PWD/build/device.metallib" \
  python3 -B tests/test.py --verify frontend
```

| Group | Coverage | Xcode method |
| --- | --- | --- |
| `frontend` | Batching, preprocessing, linking, storage and record layouts | `testMetalAgainstCPUAndClang` |
| `language` | Types, calls, vectors, arithmetic and Apple ABI interoperability | `testLanguageAndABI` |
| `codegen` | Compiler workers, build sessions, instruction selection and diagnostics | `testCodegenAndDiagnostics` |
| `program` | Native executable linker and image layout | `testExecutableLinker` |
| `c23` | C23 syntax, macros, headers and embedded resources | `testC23` |

Use `--cpu` in place of `--verify` for the CPU implementation. Each invocation starts at the beginning of the selected group.

## Test real C projects

For the original gpucc checks, use [the tested revision](https://github.com/kklemon/gpucc/tree/15c7fcf6ddff818b627531815f4acb3fce88c94c) in `../reference/gpucc` or set `GPUCC` to its absolute checkout path. For the other projects, drop the `-metal` suffix from each `test-` target to run its CPU counterpart.

To exercise the larger portable suite, [the GPUCC comparison](../tests/gpucc.py) reads the [refactor revision](https://github.com/kklemon/gpucc/tree/4660f3ae4eb3992f4523ae1b13e5abe6e42abbc2) from the local Git object store. Have that commit available in the same clone. The runner extracts only the fixture directories into temporary storage. It leaves the checkout unchanged.

```sh
make test-gpucc
make test-gpucc-metal
# Run one level with both linkers
python3 -B tests/gpucc.py --verify --level 2 --linker apple metal
# Compare the language fixtures and mixed Clang calls
python3 -B tests/gpucc.py --cpu --suite c11_c23 abi
# Inspect a trusted checkout or an unpacked source archive
GPUCC=/path/to/gpucc python3 -B tests/gpucc.py --cpu --current --suite preprocessor
```

The pinned suite contains 260 programs. The default uses the Apple linker and all four levels from `-O0` through `-O3`. Each executable must exit successfully and print the same bytes as an arm64 Clang build with floating point contraction off. The Metal target also checks agreement between CMetal’s CPU and GPU backends.

| Suite | Programs | What runs |
| --- | ---: | --- |
| `opt` | 100 | Optimizer fixtures |
| `preprocessor` | 44 | Programs relying on preprocessor behavior |
| `opt_benchmarks` | 16 | Reduced code quality workloads with `SCALE_DIV=16` for correctness |
| `c11_c23` | 64 | Language and library fixtures with each file’s requested standard |
| `abi` | 36 | Caller and callee compiled as separate translation units |

For the ABI pairs the Apple linker runs three combinations. CMetal compiles both sides, the caller alone and the callee alone. Clang supplies the remaining object in each mixed build. The [Metal linker](guide.md#link-an-executable-on-metal) takes both C sources directly. The default suite therefore tests 1,328 executable runs against Clang. Adding `--linker apple metal` brings the total to 2,368.

If the Clang SDK has no `<uchar.h>`, the runner announces a temporary header containing just `char16_t` and `char32_t`, defined using Clang’s own target type macros. Only the Clang reference builds that include this header receive the extra include path. The original fixtures and CMetal inputs stay unchanged.

These runs test behavior. Measure performance separately. Only use `--current` for sources you trust, since the tests execute native code.

The optional downloads go under `build/upstream/`. [The fetch script](../scripts/fetch-upstream.sh) verifies each new archive with SHA-256 before extraction. It leaves existing trees alone. The test targets use temporary build directories and do not download anything.

```sh
# Uses ../reference/gpucc/tests/ or $GPUCC/tests/
make test-reference-metal test-kernel-metal

make fetch-zlib fetch-lua fetch-zstd fetch-mbedtls fetch-sqlite fetch-ffmpeg fetch-tinycc fetch-pcre2 fetch-libpng
make test-zlib-metal
make test-lua-metal
make test-zstd-metal
make test-mbedtls-metal
make test-sqlite-metal
make test-ffmpeg-metal
make test-tinycc-metal
make test-pcre2-metal
make test-libpng-metal
```

Remove the `-metal` suffix to use the shared CPU passes. The Xcode equivalents are `testGpuccReference`, `testGpuccKernel`, `testZlib`, `testLua`, `testZstd`, `testMbedTLS`, `testSQLite`, `testFFmpeg`, `testTinyCC`, `testPCRE2` and `testLibpng`. Metal verification compiles each batch twice, comparing preprocessing and object bytes against the CPU implementation. Clang independently builds and runs the portable programs. The kernel-feature fixture uses GNU aliases that Apple Clang rejects. Its test checks Mach-O metadata and links a replacement function compiled by Clang.

| Project | What the test checks |
| --- | --- |
| [gpucc](../tests/reference.py) | At `-O0` through `-O3`, all 39 C99 checks match Clang with each linker and the unmodified kernel-feature program passes with dead stripping and a strong override of a weak function |
| [zlib 1.3.1](../tests/zlib_check.py) | All 15 library files plus `example`, `infcover`, `minigzip` and an extra [round-trip test](../tests/zlib_roundtrip.c). Mix Clang and CMetal drivers with individual objects, a combined object and versioned dylibs in twelve builds. Compare 105 exports, gzip output, checksums and 40 compressed streams and decode them independently. Run the upstream parallel Make `teststatic` target through `--build` |
| [Lua 5.4.7](../tests/lua_check.py) | All 34 C files including `lua.c` and `luac.c`. Compare exports and bytecode for 33 upstream scripts across eight builds including the Metal linker, exchange stripped chunks and run the portable user suite with `_U=true` through both switch and computed-goto interpreters |
| [Zstandard 1.5.6](../tests/zstd_check.py) | All 32 non-legacy library files and 10 upstream examples. Compare 60 frames across six compression levels, decode upstream fixtures, train and use a dictionary, and run two clients on a shared pool |
| [Mbed TLS 2.28.9](../tests/mbedtls_check.py) | Build all 99 library files and the upstream self-test. Compare 1,171 exported definitions and all 26 non-timing suites across all 16 combinations of caller and three archives |
| [SQLite 3.47.2](../tests/sqlite_check.py) | Build the amalgamation and command-line shell, check exported names and exchange databases across all four compiler pairings and a fifth build linked on Metal. Compare database and dump bytes, restore from SQL and verify indexes, joins, triggers, window functions, JSON, savepoints, WAL and integrity checks |
| [libpng 1.6.59](../tests/libpng_check.py) | Compile the portable and NEON library with zlib. Run five upstream test programs, including 51 PNGSuite inputs. Compare 95 [image round trips](../tests/png_roundtrip.c) across nine builds, including a 34-source executable linked by CMetal |
| [PCRE2 10.50](../tests/pcre2_check.py) | Compile all 31 library files for each of the 8-, 16- and 32-bit interpreters. Compare 449 exports. Run the upstream library and grep suites in all four caller/library combinations. Check Unicode capture offsets and substitutions in [C11](../tests/pcre2_unicode.c) |
| [FFmpeg 7.1](../tests/ffmpeg_check.py) | Compile all 103 portable C files in `libavutil` and `libswscale`. Compare exports, run 25 upstream test programs, check 18 FATE references and compare [76 images](../tests/ffmpeg_pixels.c) across eight combinations of caller and libraries |
| [TinyCC](../tests/tinycc_check.py) | Build the split and single-file compilers, then use them to rebuild TinyCC. Compare the second and third compilers byte for byte and check 27 upstream programs, including arm64 assembly. Compare 94 programs compiled directly with Clang and CMetal, including generic selections, statement expressions, packed bit-fields, variable-length arrays and thread-local storage. Check 87 of these and two additional CMetal programs against upstream fixtures. Run two more upstream programs in eight mixed object and dylib builds |

For local copies, set `ZLIB_SRC` to the [zlib source tree](https://zlib.net/fossils/), `LUA_SRC` to the [Lua release](https://www.lua.org/ftp/)'s `src` directory, `LUA_TESTS` to the matching [test suite](https://www.lua.org/tests/) containing `all.lua` and `ZSTD_SRC` to a [Zstandard release](https://github.com/facebook/zstd/releases/tag/v1.5.6) containing `lib`, `examples` and `tests`. Set `SQLITE_SRC` to the [SQLite amalgamation](https://www.sqlite.org/releaselog/3_47_2.html) directory containing `sqlite3.c`, `sqlite3.h` and `shell.c`. These checks exercise correctness and binary compatibility. They have no speed thresholds.

Zstandard's test enables pthreads and checks that CMetal emits Arm64 `prfm` instructions from [Zstandard's prefetch macros](https://github.com/facebook/zstd/blob/v1.5.6/lib/common/compiler.h). It defines `ZSTD_NO_INTRINSICS` to keep [the choice of match finder](https://github.com/facebook/zstd/blob/v1.5.6/lib/compress/zstd_compress.c#L236-L254) consistent across Clang and CMetal.

Set `MBEDTLS_SRC` to the root of [Mbed TLS 2.28.9](https://github.com/Mbed-TLS/mbedtls/releases/tag/v2.28.9). This historical version matches gpucc's compiler fixture. The fetcher extracts the build inputs and the upstream self-test. The test runs offline with `--exclude timing` and compares the complete output with Clang. Treat this as a compiler compatibility check only.

Set `LIBPNG_SRC` to an unpacked [libpng 1.6.59 release](https://www.libpng.org/pub/png/libpng.html) and `ZLIB_SRC` to zlib 1.3.1. `make fetch-libpng` fetches both. The test selects `PNG_ARM_NEON_OPT=2` explicitly for the Arm version. It checks the object code for structure loads and stores and widening operations, then independently reconstructs the RGBA bytes of the output images.

Set `PCRE2_SRC` to an unpacked [PCRE2 10.50 release archive](https://github.com/PCRE2Project/pcre2/releases/tag/pcre2-10.50) with the generic headers and character tables. The test uses the C interpreter and Unicode property tables with JIT and shell callouts disabled. It builds the POSIX wrapper, `pcre2test` and `pcre2grep` with each compiler.

Set `FFMPEG_SRC` to an unpacked [FFmpeg 7.1 release](https://ffmpeg.org/releases/). The scaler test builds out of tree with pixel utilities, pthreads and native half precision enabled. It disables assembly, optional external libraries, codecs, other FFmpeg libraries and command-line programs. The Clang build uses `-ffp-contract=off` to match separate multiplies and adds. The test follows [FFmpeg’s reference test runner](https://github.com/FFmpeg/FFmpeg/blob/n7.1/tests/fate-run.sh) for whitespace in reference files. It compares actual program output and active pixel bytes exactly between builds.

The same test compiles FFmpeg's unmodified [Arm64 CABAC header](https://github.com/FFmpeg/FFmpeg/blob/n7.1/libavcodec/aarch64/cabac.h) separately. A [state comparison](../tests/ffmpeg_cabac_check.c) checks 524,288 H.264 bit decisions against FFmpeg's portable C code, including aligned and unaligned input and end-of-buffer refills. This leaves the configuration of the library builds unchanged.

The test also builds FFmpeg's [H.263 NEON implementation](https://github.com/FFmpeg/FFmpeg/blob/n7.1/libavcodec/neon/mpegvideo.c) with a separate configuration header. A [driver](../tests/ffmpeg_neon.c) enables the callbacks, varies the coefficient count and quantizer and checks unaligned 128-bit copy and zero operations. All four Clang and CMetal pairings must match a scalar model of the pinned kernel on 9,920 blocks.

FFmpeg uses `-Wno-pointer-sign`. This opt-in flag permits assignments, calls, initializers and returns between single pointers to corresponding signed and unsigned integer types. It includes plain `char`. Qualifier, rank and pointer-depth checks still apply. The default and `-Wpointer-sign` reject these conversions.

### Bootstrap TinyCC

Use `make fetch-tinycc` for the [pinned TinyCC sources](https://github.com/TinyCC/tinycc/tree/ec246b34fea6d0ff5851f954194a9cfa392067ce) or set `TINYCC_SRC` to that checkout. The check runs `configure` in separate build directories and leaves the source tree untouched. Apple Clang and CMetal each build the header generator, compiler and `libtcc.a`. The resulting compilers build their own runtime archives and compile and link the next two generations of TinyCC for AArch64 Darwin.

To inspect the products, run `python3 tests/tinycc_check.py --verify --keep` or substitute `--cpu`. The script prints the directory under `build/`. In its `cmetal` subdirectory, `tcc` and `single` are the compilers built by CMetal. Compare `second/tcc` with `third/tcc` using `cmp`. Both are native arm64 Mach-O executables. TinyCC uses ELF internally for its intermediate object files.

### Build FFmpeg and ffprobe

The [larger check](../tests/ffmpeg_full_check.py) starts with the portable library configuration in [gpucc’s build script](https://github.com/kklemon/gpucc/blob/15c7fcf/scripts/fetch_benchmarks.sh). It takes the list of C files and preprocessor flags from FFmpeg's own make rules. It enables `ffmpeg` and `ffprobe` and disables `ffplay`, assembly, networking and optional external dependencies. On the tested Mac this covers 1,881 library files and 16 program files, including generated tables.

```sh
make fetch-ffmpeg
make test-ffmpeg-full-metal    # or make test-ffmpeg-full for the CPU implementation
make test-ffmpeg-full-metal FFMPEG_OPT=-O2
make test-ffmpeg-full-metal FFMPEG_OPT=-O3
```

The [test program](../tests/ffmpeg_roundtrip.c) checks registration tables, cropping and flipping, sample-rate conversion and 33 lossless streams from ten encoders. It checks decoded timestamps and pixels against the input, compares container bytes with Clang and exercises each CMetal library linked to the other six Clang libraries.

The [command-line test](../tests/ffmpeg_cli_check.py) builds both tools with all four combinations of Clang and CMetal programs and libraries. It generates nine frames, crops and flips them, writes an FFV1 Matroska file and compares decoded pixels with an independent calculation. It also checks an exact three-frame seek and `ffprobe` JSON.

The FFmpeg 7.1 checks cover specific inputs. For example, the 16-bit `multiply`, `screen` and `softlight` modes in `libavfilter/blend_modes.c` can overflow a signed `int` when two `uint16_t` samples or their complements are multiplied. Clang’s signed overflow sanitizer reports this on full-range inputs. CMetal and optimized Clang can then produce different pixels. Widening the operands before multiplication in a separate test build gave identical pixels. The suite uses unmodified FFmpeg sources.

Floating point library calls can also change pixels. In a separate `v360` comparison on an M4 Max, optimized Apple Clang combined `sinf` and `cosf` into one call. Its results sometimes differed from separate calls by one unit in the last place. Compiling just `vf_v360.c` with Clang’s `-fno-builtin-sinf` kept the calls separate and reproduced CMetal’s output. Disabling floating point contraction alone did not prevent this transformation.

To keep the resulting tools, use `make prepare-ffmpeg-full` once, then run all 22 `testFFmpegFull*` tests in the `cmetal` scheme. Run `make check-ffmpeg-full-metal` to link the results, check the programs and print their directory. Each preparation creates a fresh reference build in `build/ffmpeg-full/`. Keep the upstream source tree unchanged between steps. Changes to compiler sources or the test driver require running all 22 groups again.

Pass `FFMPEG_OPT=-O2` or `FFMPEG_OPT=-O3` to `make prepare-ffmpeg-full` to select the level for Xcode. The preparation saves the level beside the build plan. Each group sends the level in its worker requests and checks the optimizer counters. Object directories separate CPU and Metal runs at each level. Without a saved setting the default is `-O1`. FFmpeg builds separate objects, so `-O3` exercises loop rotation and local optimization. The [mix example](guide.md#inline-across-source-files) exercises inlining across files.

### Run gpucc's kernel-feature test

The fixture is a user-space C program. It checks the language and object-file features some kernel code uses. CMetal produces a native macOS executable.

```sh
./build/cmetal --verify -std=gnu99 -funsigned-char \
    "${GPUCC:-../reference/gpucc}/tests/kernel_features_test.c" -o build/kernel-features
./build/kernel-features
# KERNEL FEATURES TEST: ALL PASSED
```

The fixture expects unsigned plain `char`. Use `-funsigned-char` consistently across translation units with a shared interface. It also defines `__CHAR_UNSIGNED__` and changes the limits in `<limits.h>`. The default is `-fsigned-char`. Plain `char` remains a distinct type in either mode.

The object writer supports file-scope `__attribute__((used))`, `weak`, `weak_import`, `alias("name")` and `section("name")`. A function or data alias needs a compatible definition in the same file. A single section name selects `__TEXT` for code, `__DATA_CONST` for nonvolatile constant objects and `__DATA` for other objects. An explicit pair such as `section("__DATA,__counters")` selects the segment too. Use a section name of 1–16 bytes, separate from the built-in sections. See [the layout and linker checks](architecture.md#mach-o-attributes).

A declaration can name an exact linker symbol with `__asm__`. For example, Darwin's `realpath` declaration uses `__asm__("_realpath$DARWIN_EXTSN")`. Include the leading underscore when the symbol needs one. In `-std=gnu99` a function pointer can also convert to and from `void *` for uses such as `dlsym`. The compiler accepts `format`, `noreturn`, `unused` and `warn_unused_result` annotations without issuing warnings based on them.

## Build a SQLite shell

This builds both SQLite translation units with CMetal, compares the objects with its CPU implementation and links them into a native executable. The [SQLite build options](https://www.sqlite.org/compile.html) keep thread safety enabled, omit dynamically loaded extensions and use the standard allocator on macOS.

```sh
make fetch-sqlite
src=build/upstream/sqlite-amalgamation-3470200
./build/cmetal --verify -D_GNU_SOURCE -DHAVE_STDINT_H=1 -DSQLITE_THREADSAFE=1 \
    -DSQLITE_OMIT_LOAD_EXTENSION -DSQLITE_WITHOUT_ZONEMALLOC -I "$src" \
    "$src/sqlite3.c" "$src/shell.c" -o build/sqlite3
./build/sqlite3 -batch -init /dev/null :memory: 'SELECT sqlite_version(), 6*7;'
# 3.47.2|42
```
