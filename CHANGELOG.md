# MetalC changelog

## 0.1.0-rc.1

First source release candidate for Apple silicon Macs. Start with the [build instructions](README.md#build-and-run).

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
