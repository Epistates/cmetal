# Build and use CMetal

[CMetal](../README.md) · [All guides](../README.md#documentation)

Run commands from the project root.

- [Run it](#run-it)
- [Precompile Metal pipelines](#precompile-metal-pipelines)
- [Troubleshooting](#troubleshooting)
- [Choose the generated code](#choose-the-generated-code)
- [Inline across source files](#inline-across-source-files)
- [Inspect function output](#inspect-function-output)
- [Debug a compiled program](#debug-a-compiled-program)
- [Reuse the compiler between builds](#reuse-the-compiler-between-builds)
- [Use the object directly](#use-the-object-directly)
- [Link an executable on Metal](#link-an-executable-on-metal)
- [Combine files into one relocatable object](#combine-files-into-one-relocatable-object)
- [Build a static library and link it](#build-a-static-library-and-link-it)
- [Build a dynamic library](#build-a-dynamic-library)
- [Track Make dependencies](#track-make-dependencies)
- [Compile several files together](#compile-several-files-together)
- [Share state across files](#share-state-across-files)

## Run it

Use an Apple silicon Mac with Xcode and [Apple's Metal toolchain](https://developer.apple.com/documentation/xcode/downloading-and-installing-additional-xcode-components). The build targets macOS 13 or later and Metal 3.0. The tests use Python 3.9 or later. Run `./build/cmetal --help` after building for the full option list.

```sh
make metal-info
make
./build/cmetal --verify --stats examples/fibonacci.c -o build/fibonacci
./build/fibonacci
```

Expected output

```text
0 1 1 2 3 5 8 13 21 34 55 89
```

Metal is the default. `--verify` runs each input separately on the CPU too. It compares normalized bytes and offsets, expanded text, include lists, source maps, object bytes, generated static libraries and diagnostics. For larger files it also checks every lexical block against a direct byte scan. For a session without a visible Metal device, use `--cpu` explicitly. The first run after changing a kernel includes Metal pipeline compilation.

`make metal-info` prints the selected compiler and its location. The Makefile and Xcode project use `xcrun` first. If it cannot launch Metal, [the build helper](../scripts/metal-tool.sh) checks for a single mounted Metal toolchain matching Xcode's major and minor version. To select an installation explicitly, run `make METAL_TOOLS=/path/to/Metal.xctoolchain/usr/bin`.

In Xcode, open [cmetal.xcodeproj](../cmetal.xcodeproj) and choose **cmetal → My Mac**. Run `testMetalAgainstCPUAndClang`, `testC23`, `testLanguageAndABI`, `testCodegenAndDiagnostics` and `testExecutableLinker` in `MetalTests` for the self-contained correctness suite. The optional [integration tests](testing.md#test-real-c-projects) skip missing checkouts. **⌘U** also runs the benchmarks. **⌘R** compiles the example with verification and writes `fibonacci.o` in the build products directory. [project.yml](../project.yml) is the XcodeGen source for the checked-in project.

### Precompile Metal pipelines

The first build after changing a Metal kernel can spend minutes compiling GPU code. Precompiling is especially useful for test suites that start many compiler processes. To prepare a [binary archive](https://developer.apple.com/documentation/metal/compiling-binary-archives-from-a-custom-configuration-script) for the local GPU, run

```sh
make metal-archive
CMETAL_BINARY_ARCHIVE="$PWD/build/device.metallib" \
  ./build/cmetal --verify --stats examples/fibonacci.c -o build/fibonacci
```

A GPU run prints the selected device at the start of the compiler’s stats line, for example `Apple M4 Max |`. `--verify` requires Metal and compares the results against the CPU passes. The generated Fibonacci program executes on the CPU.

To test both GPU compilation and a generated program’s own GPU work, run

```sh
CMETAL_BINARY_ARCHIVE="$PWD/build/device.metallib" make test-metal-host-metal
```

For the [full compiler regression suite](testing.md#verify-and-measure), run `make test-metal-archive`. For a single Xcode check, select **cmetal-archive → My Mac** and run **MetalTests → testMetalAgainstCPUAndClang**. The scheme supplies the archive path.

`make metal-archive` runs `./build/cmetal --prepare-archive` and writes `build/device.metallib` with metadata in `build/device.json`. The executable embeds its compiler library, pipeline description and [tool selector](../scripts/metal-tool.sh). A copied executable can use this command without the checkout or Python. It still needs Apple's Metal tools. To use a separate directory, run

```sh
./build/cmetal --prepare-archive "build/local GPU/compiler-cache.metallib"
CMETAL_BINARY_ARCHIVE="$PWD/build/local GPU/compiler-cache.metallib" \
  ./build/cmetal --verify --stats -c examples/fibonacci.c -o build/fibonacci.o
```

Choose a dedicated output ending in `.metallib`. The name `device.metallib` keeps its sibling `device.json` for compatibility. Other names append `.json` to the entire path, for example `compiler-cache.metallib.json`. Reuse requires an exact match for the architecture, OS target, toolchain, embedded library, pipeline manifest and archive digest. Translation runs in a private directory. A failed validation leaves the previous pair usable. Ctrl+C stops the translator and exits with status 130.

The default architecture is the value of `./build/cmetal --metal-arch` on macOS 14 or later. The default OS target uses the running macOS major version with minor version zero. For a build session without access to a GPU, specify the destination explicitly. The tested M4 Max running macOS 27 uses `make metal-archive METAL_ARCH=applegpu_g16s METAL_OS=27.0`. Check the target Mac's architecture before using those settings on another machine.

The archive must match the embedded Metal library, GPU and OS. With `CMETAL_BINARY_ARCHIVE` set, a missing file or pipeline fails the compile. Unset it to let Metal build pipelines at runtime. `--cpu` ignores it. The build checks the pipeline list and remembers the inputs in `build/device.json`. Re-run `make metal-archive` after changing the compiler or toolchain.

Use **cmetal-archive → My Mac** in Xcode to run the same tests against the prepared archive. Both Xcode schemes embed the library produced by Make. The build selects the macOS SDK explicitly so the SDK metadata matches across builds. Set `METAL_SDK` to override the SDK directory. `make test-offline` remains a separate translation check with a fixed target.

## Troubleshooting

| Symptom | What to check |
| --- | --- |
| `make metal-info` fails | Run `xcode-select -p` and `xcodebuild -version`. Select a full Xcode installation and install the Metal toolchain in Xcode’s Components settings. To select Xcode for the current shell, use `export DEVELOPER_DIR=/Applications/Xcode.app/Contents/Developer`. |
| No Metal device is visible | Try the **cmetal → My Mac** scheme in Xcode or a local desktop terminal. For CPU checks use `make test` and `./build/cmetal --cpu`. The scan demo still needs a GPU to execute. |
| The first compile takes a long time | Metal may be compiling its pipelines. Prepare a [device archive](#precompile-metal-pipelines) once for repeated processes. |
| A test reports `worker did not respond` on its first input | Check the active Xcode scheme after regenerating or reopening the project. A cold Metal compile can exceed the test timeout on a busy machine. Run `make metal-archive`, select **cmetal-archive → My Mac** and repeat the test. From a terminal use `make test-metal-archive`. If the problem persists, compare the same input with `--cpu` and report the failing command. |
| A binary archive is missing or a pipeline fails to load | Run `unset CMETAL_BINARY_ARCHIVE`, then `make metal-archive` for the target machine. Use **cmetal-archive** only with the matching library and archive. |
| A header or declaration is missing | Use `-E` to inspect includes and macros. Check the [supported headers and limits](language.md#language-boundary). Many SDK headers require extensions outside this subset. |
| A library or object is rejected by `-fuse-ld=metal` | Omit the flag to use Apple’s linker. See [supported link inputs](#link-an-executable-on-metal). |
| The boot demo cannot create a virtual machine | Run the signed host produced by `make boot` on a Mac with hardware virtualization available. See [guest requirements](demos.md#boot-a-freestanding-arm64-program). |

For a clean rebuild, use a fresh checkout or source extraction. `make clean` removes the entire `build/` directory, including cached downloads, generated archives and any local release packages.

## Choose the generated code

At the default `-O1`, CMetal inlines short private helpers, selects arm64 immediates and scaled loads, combines comparisons with branches, uses `tbz` and `tbnz` for single-bit tests and favors frequently used loop variables when assigning registers. A loop can keep these variables in registers even when inlining removes its last call. For fixed lists of up to eight integer or pointer parameters, the compiler can compute arguments directly into x0 through x7. A call immediately returned without conversion can keep its result in the ABI registers. It skips private definitions unreachable from exports, `used` symbols or named sections. A helper whose address escapes retains a standalone copy.

Scalar math can keep values in floating point registers between operations. CMetal preserves individual rounding steps. For example, `x - y*z` can use one multiply and one subtraction directly on the incoming arguments. See [arm64 register selection](architecture.md#arm64-instruction-selection-and-registers) for the conditions.

At `-O2` the compiler runs an additional pass before inlining. It propagates integer constants inside basic blocks, evaluates constant arithmetic, drops unused stores to unaliased locals and simplifies forward jumps. For a count of folds and removed stores use `--stats`. Run `python3 -B tests/code_size.py --verify --levels` after fetching zlib, Lua, SQLite and Zstandard to [compare the generated code](architecture.md#checking-code-size-under-load). Xcode provides the same check as `testOptimizationLevels`.

Use `-O3` for loop rotation and another round of constant folding after inlining. An executable built from C sources can also [inline functions across files](#inline-across-source-files). Measure the resulting program on your inputs. A higher level can cost more compilation time or produce a larger function.

Eligible calls in return position can branch directly to the callee at `-O1` and above. A wrapper may disappear from a backtrace, including with `-g`. Pass `-fno-optimize-sibling-calls` to keep call frames, or `-foptimize-sibling-calls` to restore this optimization. Use `--stats` to count transformed call sites. A fixed signature, register arguments and no dependence on caller storage are required. See [the code generation checks](architecture.md#arm64-tail-calls) for tested cases and limits.

Use `-fno-inline` to disable inlining at any level, or mark an individual function with `__attribute__((noinline))`. The last of `-finline` and `-fno-inline` wins. Use `-O0` to keep all private definitions and disable both inlining and instruction optimization. All four levels run on Metal by default, check every definition and remove unreachable branches such as `if (0)` so a disabled feature can reference an absent library.

```sh
./build/cmetal --verify -O0 -c examples/polygon.c -o build/plain.o
./build/cmetal --verify -O1 -c examples/polygon.c -o build/optimized.o
xcrun size -m build/plain.o build/optimized.o
xcrun otool -tv build/optimized.o

# Compare emitted calls and code bytes independently of timing.
./build/cmetal --verify --stats -fno-inline -c tests/inline_calls.c -o build/calls.o
./build/cmetal --verify --stats -finline -c tests/inline_calls.c -o build/inlined.o
```

## Inline across source files

Compile [the loop](../examples/mix/main.c) and [its helper](../examples/mix/mix.c) in one request. Setting the batch size to one forces the two files into separate compiler submissions. Both programs print `d40895c0` for the default input.

```sh
for level in 2 3; do
    ./build/cmetal --verify --batch-size 1 -O"$level" --stats --facts -fuse-ld=metal \
        examples/mix/main.c examples/mix/mix.c -o "build/mix$level"
    "./build/mix$level"
done
xcrun otool -tvV build/mix3
```

Look for `fingerprint` in the first JSON line of each build. At `-O2`, its `direct_branches` list includes a `bl` to `_mix_byte`. At `-O3` this list is empty and the file reports one `cross_file_inlines` site. The loop uses an exclusive OR and a shifted add to compute the new state. The compiler still emits the externally visible helper. You can omit `-fuse-ld=metal` to use Apple’s linker.

The optimization applies when a single invocation links C sources into an executable or a freestanding ELF image. Supply all source files together. The compiler can inline strong definitions with matching, fixed signatures and short, straight-line bodies. It keeps the source files separate, including their macros, private names and header state. It can also follow a chain of single tail branches. A cycle supplies no inline body.

Debug information, `-fno-inline`, existing objects or archives, partial links, shared libraries and bundles disable this whole-program step. Separate `-c` builds still benefit from local optimizations. `-g` keeps the original loop layout and inline locations. See [what the optimizer checks](architecture.md#whole-program-optimization-at--o3) for the limits.

The driver first compiles all sources, then recompiles only callers with eligible matches using their original preprocessed text. It can take more time and retain more memory. Batch statistics include the work of both passes. The `whole program` summary counts files recompiled, files with substitutions, cross-file call sites and final code bytes. Use the final [function reports](#inspect-function-output) to inspect individual bodies.

## Inspect function output

Use `--facts` to see what changed in generated code without measuring elapsed time. For example, this reports the function that contains the tail call in the Fibonacci example.

```sh
./build/cmetal --verify --facts -O2 -c examples/fibonacci.c -o build/fibonacci.o
```

CMetal writes one JSON object per C input to stdout in command line order. It reports the objects selected for output on the last pass of `--repeat`, including any whole program substitutions. With `--verify` it compares each record against the CPU reference. You can also pass `--stats` or `--profile` for batch totals on stderr.

| Field | Meaning |
| --- | --- |
| `cmetal_facts` | Format version, currently 1 |
| `input`, `opt` | Input path and optimization level |
| `inlined_calls` | Number of call sites inlined in this source, including imported sequences |
| `cross_file_inlines` | Subset of `inlined_calls` supplied by a definition in another source |
| `functions` | Functions with bodies, in symbol order. Each has a C `name` and a `status` of `emitted`, `discarded` or `inline_only` |
| `symbol` | Mach-O name of the emitted function, including any assembler label |
| `code_bytes` | Bytes of arm64 instructions for an emitted function, excluding separate registration helpers, literal data and debug sections |
| `direct_branches` | Each direct branch with a relocation, in instruction order |
| `calls`, `tail_calls`, `constant_folds`, `dead_stores` | The emitted function's contributions to the corresponding compilation counts |

Each branch records the byte `offset` from the start of its function, the arm64 `op` (`bl` for a call or `b` for a tail branch), the Mach-O `target` and whether the object defines that symbol (`defined_here`). For example, `print_number` in the command above ends in a `b` to `_putchar` with `defined_here` false. This identifies calls that still need a definition at link time. Compiler helpers can appear here too. Indirect calls have no fixed target. Several call sites can share one tail branch, so the list length can differ from `calls`.

A discarded private function can have been inlined or simply unused. The report makes no assumption about which happened. An `inline_only` definition supplies no external definition in this translation unit. Both statuses omit the symbol, branches and counters. A file containing only objects has an empty function list.

A compile or link failure suppresses the report. It cannot share stdout with dependency rules (`-MF -`), and requires compilation, so omit `-E`, `-M` and `-MM`. In [worker mode](#reuse-the-compiler-between-builds), read the lines from the response's `stdout` string.

## Debug a compiled program

Use `-gline-tables-only` or its CMetal shorthand `-g` for DWARF v4 function names and statement locations. LLDB shows inlined helpers with their call sites when the optimization leaves instructions to step through. The executable gets a companion `.dSYM` bundle. Objects and static library members carry their own debug sections.

```sh
./build/cmetal --verify -g -O0 examples/polygon.c -o build/polygon-debug
xcrun dwarfdump --verify build/polygon-debug.dSYM
xcrun lldb --batch -o 'image lookup -n measure' \
  -o 'breakpoint set -f polygon.c -l 21' build/polygon-debug
```

All four optimization levels support debugging. Code removed by optimization has no address to stop at. Line records use the physical file, line and byte column of each surviving statement, including macro invocations and code in headers. A multiline expression can share a single location. Local variable values, types and macro definitions are outside this mode. Use `-g0` to disable debug output. The last debug option wins.

When linking directly, CMetal runs Apple's `dsymutil` before releasing its temporary objects. Keep the bundle beside the executable for LLDB. Debug builds record the working directory and source paths, so use the same input spellings and working directory to reproduce an object byte for byte.

## Reuse the compiler between builds

Start `./build/cmetal --worker` in a build tool or editor. It reads one JSON request per line on stdin and flushes one JSON response on stdout. Choose `--verify` or `--cpu` at startup. In a shell, try two compilations in the same process.

```sh
./build/cmetal --verify --worker <<'END'
["-c","examples/polygon.c","-o","build/polygon.o"]
{"id":2,"directory":"examples","args":["-c","polygon.c","-o","../build/polygon.o"]}
END
```

Each request provides a list of compiler arguments, without the executable name. The object form accepts an optional `id` and working `directory` relative to the launch directory. There is no shell expansion. A successful second build can report `"allocations":0`, meaning that none of the compilation buffers had to grow. The `pipelines` count reports retained Metal compute pipelines. Preprocessing buffers and the independent CPU check are excluded from `allocations`.

Read each response's `status`, `stdout` and `stderr` fields. The worker echoes a supplied `id`. A stream containing invalid UTF-8 is returned as `stdoutBase64` or `stderrBase64`. Linker messages go to `stderr`. A failed compilation reports a nonzero status and the next request can proceed. Closing stdin ends the worker and releases its memory. It listens only to its caller's input pipe, so pass it trusted build instructions.

### Share one compiler across parallel Make recipes

Run an existing build that uses `$(CC)` and the supported compiler flags. The command can launch independent compiler processes with the usual arguments.

```sh
./build/cmetal --verify --stats --build make -j8
# If a Makefile assigns CC explicitly, pass the session's CC on Make's command line.
./build/cmetal --build /bin/sh -c 'exec make -j8 "CC=$CC"'
```

`--build` sets `CC` for the command and returns its exit status. Metal is the default. Set `--verify` or `--cpu` **before** `--build`. The compiler reuses its Metal device, pipelines and working memory. Compatible single-source `-c` requests can share a dispatch. Each gets its own `-o`, [dependency file](#track-make-dependencies), stdout, stderr and status. On a compile error the group runs again individually, so successful recipes still get their objects. Queries, preprocessing, links and requests for individual reports run separately. `--stats` reports the number of requests, objects in successful groups, shared batches, retries, retained pipelines and compiler buffer allocations across the build.

Use a trusted local build. The temporary `CC` path and private socket live only for this command. Keep any configure step that caches that path inside the same session, or override `CC` at build time. The compiler sees the working directory and arguments of each invocation and inherits its environment from the original `cmetal` process. Supply SDK and toolchain settings when starting the build.

## Use the object directly

```sh
./build/cmetal -c examples/fibonacci.c -o build/fibonacci.o
file build/fibonacci.o
otool -tvV build/fibonacci.o
otool -rv build/fibonacci.o
xcrun clang -arch arm64 build/fibonacci.o -o build/fibonacci
```

For an executable or dynamic library, the driver passes temporary objects, explicit binary inputs and selected link options to Apple's Clang driver. The tool embeds its Metal library, so the executable can run from another directory.

## Link an executable on Metal

Pass `-fuse-ld=metal` to compile multiple C files and link them into one position-independent arm64 executable. For example, try the two-file primality example or use the flag on the [SQLite shell build](testing.md#build-a-sqlite-shell).

```sh
./build/cmetal --verify --stats -O2 -fuse-ld=metal \
    examples/primes/main.c examples/primes/prime.c -o build/primes
./build/primes
xcrun dyld_info -segments -imports -exports build/primes
codesign --verify --strict build/primes
```

The [experimental linker](architecture.md#executable-linking) uses the same symbol resolution as `-r`. Metal lays out the segments, creates the import stubs and export trie, applies relocations and writes the pointer chains for dyld. The host looks up system library names, adds an image identifier and runs Apple's `codesign` for a local ad hoc signature. `--verify` checks the merged object and the complete unsigned image against the CPU implementation before signing. `--cpu` runs those same linker passes without a GPU.

Use C inputs with libSystem, optionally `-lobjc`, `-framework Foundation`, `-framework Metal` and `-framework Hypervisor`. This mode requires a definition of `main`. Omit the flag to use the default Apple linker for external object files, archives, other libraries, dynamic library or bundle output, custom run paths or `-g`. Unsupported inputs to the Metal linker produce an error and leave an existing output in place. Ad hoc signing is for local execution.

## Combine files into one relocatable object

```sh
./build/cmetal --verify --stats -g -r examples/primes/main.c examples/primes/prime.c -o build/primes.o
xcrun nm -m build/primes.o
xcrun dwarfdump --verify build/primes.o
./build/cmetal -g build/primes.o -o build/primes
./build/primes
```

With C sources, `-r` combines translation units in Metal. It keeps private symbols local, resolves cross-file references, picks a strong definition over a weak one, reports duplicate strong definitions and leaves unresolved imports for the final link. The result is a regular arm64 Mach-O object. Pass it to Apple Clang or CMetal or put it in an archive. Unlike a static library, the object brings all its inputs into the link as one member.

`-g` retains the individual compilation units and their source locations. `--verify` checks the input objects and the entire combined object against the CPU passes. `--stats` reports section, symbol, relocation and byte counts. You can use `--batch-size`, `@files.txt` and `-MMD` with `-r`.

For an input list containing existing `.o` files, the driver uses Apple's `ld -r`. It also uses that path when the combined object exceeds the device buffer or layout limits. Libraries and dynamic-link options belong on the final link command.

## Build a static library and link it

```sh
./build/cmetal --verify --emit-archive build/libprime.a examples/primes/prime.c
./build/cmetal --verify --outdir build/obj -MMD -MP examples/primes/main.c
./build/cmetal build/obj/main.o -Lbuild -lprime -o build/primes
./build/primes
cat build/obj/main.d
```

With C sources, `--emit-archive` builds a deterministic Darwin static library directly from the compiler's Mach-O images. Metal writes the member headers, sorts the exports and packs the table of contents. There are no intermediate object files. Duplicate exports, including weak definitions, select a member-ordered index. `--verify` checks the complete archive against the CPU writer. `--stats` reports the number of members, exports, merge passes, index order and total bytes.

You can mix in existing `.o` files. That path uses Apple's `libtool -static -D` to read arbitrary objects. The driver also uses it when an archive would exceed the writer's 32-bit offsets or a Metal buffer limit. It reuses the objects already compiled.

The default linker accepts `.o`, `.a`, `.dylib` and `.tbd` inputs in argument order, plus `-L`, `-l`, `-F` and `-framework`. An invocation with only binary inputs can run without a Metal device.

`-c` writes one object per source in the current directory and rejects duplicate output names. `--outdir dir` implies `-c` and creates the directory. When several sources have the same basename, `--outdir` and `--emit-archive` prefix those members with the zero-based index among sources, as in `0000_common.o` and `0003_common.o`. For large jobs, `@files.txt` reads one input path per line relative to the working directory. Spaces are literal. Entries cannot add switches.

## Build a dynamic library

Use `-dynamiclib` or `-shared` to create an arm64 dylib. The following pair can move together to another directory. The library's install name starts with `@rpath`, and the client has a [run path](https://developer.apple.com/library/archive/documentation/DeveloperTools/Conceptual/DynamicLibraries/100-Articles/RunpathDependentLibraries.html) relative to its executable.

```sh
./build/cmetal --verify -g -dynamiclib -install_name @rpath/libprime.1.dylib \
    -current_version 1.2.3 -compatibility_version 1 examples/primes/prime.c -o build/libprime.1.dylib
./build/cmetal --verify examples/primes/main.c build/libprime.1.dylib \
    -rpath @executable_path -o build/shared-primes
xcrun otool -L build/shared-primes
./build/shared-primes
```

Without `-install_name`, the library records the final output path exactly as given. Use `-rpath` more than once for multiple search paths. The driver accepts the same options in paired forms such as `-Wl,-rpath,@loader_path`. Paths beginning with `@` must be comma-free. Arm64 output is position independent with or without `-fPIC` or `-fpic`.

To restrict the public API, compile each source with `-fvisibility=hidden` and put `__attribute__((visibility("default")))` on exported declarations. Hidden definitions remain available to other objects in the same link. The default is `-fvisibility=default`. Use `visibility("hidden")` on individual declarations to narrow it.

Use `-bundle -o plugin.bundle` to link a loadable Mach-O bundle. Add `-bundle_loader path/to/host` if the bundle references functions in that executable. With `-MD` or `-MMD`, the dependency file then includes the host. The [link tests](../tests/compiler_cases/darwin.py) load a bundle through `dlopen`, resolve its entry point and call back into the host.

### Run code at load and unload

```c
static int clients;

__attribute__((constructor(200)))
static void start(void) { clients = 1; }

__attribute__((destructor(200)))
static void finish(void) { clients = 0; }
```

Use parameterless `void` functions. A priority is optional and must be an integer literal from 101 through 65535 after preprocessing. Within an object file, constructors run in ascending priority and then definition order. Destructors run in reverse order on normal exit or when the loader unloads the image. The default priority is 65535. See [Mach-O initialization](architecture.md#image-initialization).

## Track Make dependencies

`-MD` writes a `.d` file next to the output. `-MMD` omits headers from `-isystem` directories. `-M` and `-MM` print the corresponding rules without compiling. Built-in declarations have no filesystem dependency. Use `-include file` to include a header before each source, after command-line macro definitions. The search order for quoted includes starts in the including file's directory, followed by `-I` paths, `-isystem` paths and the built-in headers.

```make
CC = ./build/cmetal
build/obj/%.o: examples/primes/%.c
	@mkdir -p $(@D)
	$(CC) -MMD -MP -c $< -o $@

-include build/obj/main.d build/obj/prime.d
```

`-MF path` collects all rules in one file. Use `-MF -` for standard output. `-MT` supplies a target verbatim and `-MQ` quotes it for Make. `-MP` adds empty rules for headers. A link or archive job emits one rule covering all sources, explicit binary inputs, input lists and selected headers. Track libraries found via `-l` separately in the Makefile.

## Compile several files together

Pass all the sources in one invocation. The [primes example](../examples/primes) calls a function defined in a separate translation unit.

```sh
./build/cmetal --verify --stats examples/primes/*.c -o build/primes
./build/primes
```

The default batch holds **up to 64 files and 1 MiB of combined source**. Set `--batch-size N` from 1 to 2,048 to change the file limit. Groups can include up to 256 files that require preprocessing. Other files can still join the group. If expansion takes the batch over 1 MiB, the driver splits the expanded files into smaller groups. A regular group normally runs in one Metal command buffer. Larger grids add a symbol scheduling pass, and `-g` adds a source mapping pass. For sources at least 256 KiB, two extra dispatches split the lexical scan across 16 KiB blocks. A single file over 1 MiB runs alone, up to 16 MiB. It uses a second command buffer so the driver can size the remaining allocations using the actual token count. Symbols, diagnostics and object bytes stay separate for each input. The driver reuses buffers across batches in the same process, growing them when necessary.

An unusually dense list of declarations can exceed a file's initial reservation for symbols or types. CMetal grows the affected tables to their full [limits](language.md#language-boundary) and compiles the group again before reporting any diagnostics or writing outputs. `--stats` shows symbol slots and type pages for each group and counts retries for each table. A single repeat can grow both. Subsequent compilations reuse the estimates for inputs of the same size at the same positions.

In `--cpu` mode CMetal uses up to eight worker slots for a batch. It can split a large file across several slots. Use `CMETAL_CPU_JOBS=1 ./build/cmetal --cpu -c examples/fibonacci.c -o build/fibonacci.o` to force serial compilation. The setting accepts decimal integers from 1 through 4294967295. Values above eight use eight slots. A resident worker or SDK session reads the setting when it starts. The CPU reference for `--verify` always runs serially.

`--verify` compares each result with an isolated CPU compilation. A compile error reports the first failed input in command-line order. The driver stages files until all batches and any link or archive step succeed. Compilation errors, missing headers and link errors leave previous outputs intact. Publication replaces each file with a separate rename.

## Share state across files

The [tally example](../examples/tally) keeps counters in a zero-initialized array and stores pointers to strings in a second array. Both files include the same declarations from [tally.h](../examples/tally/tally.h). A block-scope `static` tracks the total across calls to `record`.

```sh
./build/cmetal --verify examples/tally/*.c -o build/tally
./build/tally "Metal 3!"
```

```text
5 letters
1 digits
2 other bytes
8 total
```

Use `extern` declarations in headers and put each shared definition in one source file. Repeated tentative definitions such as `int count;` merge within a translation unit. A file-scope `static` stays private to its object. A translation unit can consist entirely of data definitions.

Static initializers support typed integer expressions and casts through 64 bits, literal strings, nested initializer lists, null pointers and addresses of objects, fields or array elements. Expressions such as `&items[2]` and `&items[2].stock` are resolved at link time. Casts can change the unit for an offset. For example, `(const unsigned char *)&items[2] + 1` points one byte into the third item. An automatic local cannot supply a static address.
