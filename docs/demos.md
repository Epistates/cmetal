# Metal and Hypervisor examples

[CMetal](../README.md) · [All guides](../README.md#documentation)

Run commands from the project root.

- [Compile a C program that uses Metal](#compile-a-c-program-that-uses-metal)
- [Boot a freestanding arm64 program](#boot-a-freestanding-arm64-program)
- [Link a freestanding ELF image](#link-a-freestanding-elf-image)

## Compile a C program that uses Metal

[This example](../examples/metal/line_numbers.c) uses the GPU twice. CMetal first generates an arm64 program. That program then submits its own compute work to find the line number at every byte offset in a file, including the position at EOF.

```sh
make metal-lines CMETAL_MODE=--verify
./build/metal-lines build/lines.metallib src/compiler.metal src/main.mm
```

Apple's `metal` tool [builds the two shaders](https://developer.apple.com/documentation/metal/building-a-shader-library-by-precompiling-source-files) in [line_numbers.metal](../examples/metal/line_numbers.metal). CMetal compiles and links the host with `-std=c11 -O2 -fuse-ld=metal -framework Metal -framework Foundation -lobjc`. It calls the Objective-C runtime through typed function pointers. The C parser does not accept Objective-C syntax.

For a standalone version, embed the compiled shader library in the executable with [C23 `#embed`](language.md#embed-a-file). The host copies the bytes with [`dispatch_data_create`](https://developer.apple.com/documentation/dispatch/dispatch_data_create) and calls [`newLibraryWithData:error:`](https://developer.apple.com/documentation/metal/mtldevice/makelibrary%28data%3A%29?language=objc).

```sh
make metal-lines-embedded CMETAL_MODE=--verify
./build/metal-lines-embedded src/compiler.metal src/main.mm
```

The program treats each LF byte as one line break, starts at line 1 and accepts up to 16 MiB per file. It checks every GPU result on the CPU before printing a summary. Run `make test-metal-host-metal` or Xcode’s `testMetalHost` to compare both hosts with Clang and CMetal at `-O0` through `-O3` on empty, binary and multi-group inputs.

## Boot a freestanding arm64 program

CMetal can compile both sides of a small virtual machine. The [macOS host](../examples/boot/run.c) creates virtual CPUs using Apple’s [Hypervisor framework](https://developer.apple.com/documentation/Hypervisor). The [guest](../examples/boot/kernel.c) starts at EL1 with private stacks and shared RAM. It distributes 127-byte chunks of the compiler’s own Metal source across the cores and [counts line feeds and set bits](../examples/boot/scan.c) with Arm NEON.

```sh
make boot-run CMETAL_MODE=--verify CORES=4
./build/boot build/kernel.elf 1
xcrun dwarfdump --verify build/kernel.elf
```

This requires an Apple silicon Mac with hardware virtualization available to the process. The Make target builds an ad hoc signed host with the [Hypervisor entitlement](../examples/boot/hypervisor.plist) and a separate static ELF64 guest. It starts no background service. Use the included loader for your own test images. It has a 15-second watchdog and a small console interface.

Use `make test-boot-metal` or Xcode’s `testFreestanding` to boot each of four CMetal guests with one, two and four virtual CPUs. The test uses nine hosts, one built with Clang and eight built with CMetal at `-O0` through `-O3` with both linkers. A separate `-O3` guest calls the [mixing function](../examples/mix/mix.c) across file boundaries. The test checks that the call was inlined, then verifies the result on one and four virtual CPUs.

If `ld.lld` is installed, the test also builds an independent Clang ELF guest. Run `make fetch-zlib` beforehand to add a guest that decompresses an embedded stream using six unmodified zlib sources in `Z_SOLO` mode. For the loader contract and limits see [Link a freestanding ELF image](#link-a-freestanding-elf-image).

## Link a freestanding ELF image

```sh
./build/cmetal --verify --emit-elf build/kernel.elf --image-base=0x40000000 \
    -O2 -std=c23 -g --embed-dir=src examples/boot/kernel.c examples/boot/scan.c
```

The entry point is the C function `_start`. The sample loader passes the zero-based CPU number in `x0`, the CPU count in `x1` and the top of a private 256 KiB stack in `sp`. Return an unsigned 64-bit result in `x0`. The loader prints the results in CPU order. An `hvc #1` with a printable ASCII byte or LF in `x0` writes one character.

- `--emit-elf path` requires C inputs and a definition for every referenced symbol. It defines `__ELF__`, omits `__MACH__`, `__APPLE__` and `__DYNAMIC__`, and keeps `__STDC_HOSTED__` at zero. C calls and types still follow the [Apple arm64 ABI](https://developer.apple.com/documentation/xcode/writing-arm64-code-for-apple-platforms). The image has no libc, dynamic loader, constructors, thread-local runtime or Linux startup environment.
- `--image-base` accepts a nonzero decimal or hexadecimal multiple of 16 KiB. The default is `0x40000000`. The complete image must fit in 48 address bits and the code segment must fit in 128 MiB.
- The sample loader maps up to eight load segments within a 36-bit address space. Leave the region beginning at `0x10000000` free for its return page, page table and stacks. Keep file size and total page-rounded segment memory at or below 128 MiB each.
- Use `-g` to include DWARF 4 function and line records in the ELF file. For a guest exception, try `xcrun dwarfdump --lookup=0xADDRESS build/kernel.elf` with the reported PC.
