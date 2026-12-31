CXX = xcrun clang++
CXXFLAGS = -O2 -std=c++17 -fobjc-arc -Wall -Wextra -Wpedantic -mmacosx-version-min=13.0 -arch arm64
# Xcode exports SDKROOT. Naming the same SDK here keeps command-line and
# Xcode Metal libraries identical, including their module metadata.
METAL_SDK ?= $(shell xcrun --sdk macosx --show-sdk-path)
METALFLAGS = -std=metal3.0 -mmacosx-version-min=13.0 -isysroot "$(METAL_SDK)" -fmodules-cache-path=build/ModuleCache -Wall
METAL_TOOL = /bin/sh "$(CURDIR)/scripts/metal-tool.sh"
HEADERS = $(wildcard src/*.h)
CLI_ASSETS = tests/pipelines.mtlp-json scripts/metal-tool.sh
COMPILER_FLAGS = -framework Metal -framework Foundation -Wl,-sectcreate,__TEXT,__metallib,build/compiler.metallib
CLI_FLAGS = $(COMPILER_FLAGS) -Wl,-sectcreate,__TEXT,__mcpipelines,tests/pipelines.mtlp-json \
    -Wl,-sectcreate,__TEXT,__mctools,scripts/metal-tool.sh

.PHONY: all metal-info metal-archive test-metal-archive test test-metal test-reference test-reference-metal test-sanitize test-offline bench bench-stats clean
.PHONY: fetch-zlib test-zlib test-zlib-metal
.PHONY: fetch-lua test-lua test-lua-metal
.PHONY: fetch-zstd test-zstd test-zstd-metal
.PHONY: fetch-mbedtls test-mbedtls test-mbedtls-metal
.PHONY: fetch-sqlite test-sqlite test-sqlite-metal
.PHONY: fetch-ffmpeg test-ffmpeg test-ffmpeg-metal
.PHONY: fetch-tinycc test-tinycc test-tinycc-metal
.PHONY: fetch-libpng test-libpng test-libpng-metal
.PHONY: fetch-pcre2 test-pcre2 test-pcre2-metal
.PHONY: test-ffmpeg-full test-ffmpeg-full-metal prepare-ffmpeg-full check-ffmpeg-full-metal
.PHONY: test-numeric test-scan header-work header-work-metal
.PHONY: test-kernel test-kernel-metal
.PHONY: metal-lines metal-lines-embedded test-metal-host test-metal-host-metal
.PHONY: boot boot-run test-boot test-boot-metal
.PHONY: check-docs dist test-archive
.PHONY: sdk test-sdk test-sdk-c test-sdk-swift test-sdk-metal test-sdk-sanitize sdk-stats profile-sdk
all: build/metalc

build:
	mkdir -p $@

metal-info:
	@$(METAL_TOOL) metal --version

metal-archive: build/metalc
	$< --prepare-archive

test-metal-archive: metal-archive
	METALC_BINARY_ARCHIVE="$(CURDIR)/build/device.metallib" python3 tests/test.py --verify

build/compiler.metallib: src/compiler.metal $(HEADERS) scripts/metal-tool.sh Makefile | build
	$(METAL_TOOL) metal $(METALFLAGS) $< -o $@

build/metalc: src/main.mm build/compiler.metallib $(CLI_ASSETS) $(HEADERS) Makefile
	$(CXX) $(CXXFLAGS) $< $(CLI_FLAGS) -o $@

sdk: build/libmetalc.dylib build/CMetalC.xcframework/Info.plist build/swift/Compiler.o

build/sdk.o: sdk/metalc.mm include/metalc.h $(HEADERS) Makefile | build
	$(CXX) $(CXXFLAGS) -Iinclude -Isrc -fvisibility=hidden -fvisibility-inlines-hidden -c $< -o $@

build/shaders.o: sdk/library.s build/compiler.metallib Makefile
	xcrun clang -arch arm64 -mmacosx-version-min=13.0 -c $< -o $@

build/libmetalc.dylib: build/sdk.o build/shaders.o
	$(CXX) -arch arm64 -mmacosx-version-min=13.0 -dynamiclib -framework Metal -framework Foundation \
	    -install_name @rpath/libmetalc.dylib -compatibility_version 1.0 -current_version 1.0 $^ -o $@

build/libmetalc.a: build/sdk.o build/shaders.o
	xcrun libtool -static -o $@ $^

build/CMetalC.xcframework/Info.plist: build/libmetalc.a include/metalc.h include/module.modulemap scripts/pack-sdk.sh
	/bin/sh scripts/pack-sdk.sh

SDK_MODE = $(if $(METALC_MODE),$(METALC_MODE),--cpu)
SDK_SLICE = build/CMetalC.xcframework/macos-arm64
SWIFTC = xcrun swiftc -module-cache-path build/SwiftModuleCache
SWIFT_TARGET = -target arm64-apple-macos13.0
SDK_LINK = -Ibuild/swift -I$(SDK_SLICE)/Headers -L$(SDK_SLICE) -framework Metal -framework Foundation -lc++
XCTEST_DEV = $(shell xcrun --sdk macosx --show-sdk-platform-path)/Developer
XCTEST_BUNDLE = build/MetalCTests.xctest

build/sdk-c: tests/sdk/client.c include/metalc.h build/libmetalc.dylib Makefile
	xcrun clang -std=c11 -Wall -Wextra -Wpedantic -mmacosx-version-min=13.0 -arch arm64 \
	    -Iinclude -Lbuild -lmetalc -Wl,-rpath,@loader_path $< -o $@

test-sdk-c: build/sdk-c build/metalc
	/bin/sh tests/sdk/check.sh $(SDK_MODE) "$(CURDIR)/build/sdk-c"

# Build against the public XCFramework slice. Keep the Make and Xcode
# checks independent of any SwiftPM workspace or a nested package build.
build/swift/Compiler.o: sdk/MetalC/Compiler.swift build/CMetalC.xcframework/Info.plist Makefile
	mkdir -p build/swift
	$(SWIFTC) $(SWIFT_TARGET) -O -I$(SDK_SLICE)/Headers -parse-as-library -module-name MetalC \
	    -emit-module -emit-module-path build/swift/MetalC.swiftmodule -emit-object $< -o $@

$(XCTEST_BUNDLE)/Contents/MacOS/MetalCTests: tests/sdk/swift/CompilerTests.swift build/swift/Compiler.o
	mkdir -p "$(@D)"
	$(SWIFTC) $(SDK_LINK) -I"$(XCTEST_DEV)/usr/lib" -L"$(XCTEST_DEV)/usr/lib" \
	    -F"$(XCTEST_DEV)/Library/Frameworks" -framework XCTest \
	    -Xlinker -rpath -Xlinker "$(XCTEST_DEV)/usr/lib" \
	    -Xlinker -rpath -Xlinker "$(XCTEST_DEV)/Library/Frameworks" \
	    -parse-as-library -module-name MetalCTests -Xlinker -bundle $^ -o $@

test-sdk-swift: $(XCTEST_BUNDLE)/Contents/MacOS/MetalCTests
	METALC_SDK_MODE=$(SDK_MODE) xcrun xctest $(XCTEST_BUNDLE)

test-sdk: test-sdk-c test-sdk-swift

test-sdk-metal: SDK_MODE = --verify
test-sdk-metal: test-sdk

build/metalc-profile: examples/sdk/profile/main.swift build/swift/Compiler.o
	$(SWIFTC) $(SWIFT_TARGET) -O $(SDK_LINK) $^ -o $@

SDK_INPUT ?= examples/primes/main.c
SDK_REPEATS ?= 5
sdk-stats: SDK_REPORT = --stats
profile-sdk: SDK_REPORT = --profile
sdk-stats profile-sdk: build/metalc-profile build/metalc
	$< $(SDK_MODE) $(SDK_REPORT) "$(SDK_INPUT)" $(SDK_REPEATS)

build/lines.metallib: examples/metal/line_numbers.metal scripts/metal-tool.sh Makefile | build
	$(METAL_TOOL) metal $(METALFLAGS) $< -o $@

metal-lines: build/metalc build/lines.metallib
	build/metalc $(METALC_MODE) -O2 -std=c11 -fuse-ld=metal examples/metal/line_numbers.c \
	    -framework Metal -framework Foundation -lobjc -o build/metal-lines

metal-lines-embedded: build/metalc build/lines.metallib
	build/metalc $(METALC_MODE) -O2 -std=c23 -fuse-ld=metal --embed-dir=build \
	    -DEMBED_LIBRARY='"lines.metallib"' examples/metal/line_numbers.c \
	    -framework Metal -framework Foundation -lobjc -o build/metal-lines-embedded

# Both images are built from C sources. Only the host gets the local
# Hypervisor entitlement. The ELF guest does not use a system library.
boot: build/metalc
	build/metalc $(METALC_MODE) -std=c11 -O2 -fuse-ld=metal examples/boot/run.c \
	    -framework Hypervisor -o build/boot
	codesign --force -s - --entitlements examples/boot/hypervisor.plist build/boot
	build/metalc $(METALC_MODE) -std=c23 -O2 -g --emit-elf build/kernel.elf \
	    --embed-dir=src examples/boot/kernel.c examples/boot/scan.c

CORES ?= 4
boot-run: boot
	build/boot build/kernel.elf $(CORES)

test-boot: build/metalc
	python3 -B tests/boot.py --cpu

test-boot-metal: build/metalc
	python3 -B tests/boot.py --verify

test-metal-host: build/metalc
	python3 -B tests/metal_host.py --cpu

test-metal-host-metal: build/metalc
	python3 -B tests/metal_host.py --verify

test-archive: build/metalc
	python3 -B tests/metal_archive.py

test: build/metalc test-scan test-archive
	python3 tests/test.py --cpu

test-metal: build/metalc
	python3 tests/test.py --verify

test-reference: build/metalc
	python3 tests/reference.py --cpu

test-reference-metal: build/metalc
	python3 tests/reference.py --verify

test-kernel: build/metalc
	python3 tests/reference.py --cpu --kernel

test-kernel-metal: build/metalc
	python3 tests/reference.py --verify --kernel

fetch-zlib:
	/bin/sh scripts/fetch-upstream.sh zlib

test-zlib: build/metalc
	python3 tests/zlib_check.py --cpu

test-zlib-metal: build/metalc
	python3 tests/zlib_check.py --verify

fetch-lua:
	/bin/sh scripts/fetch-upstream.sh lua

test-lua: build/metalc
	python3 tests/lua_check.py --cpu

test-lua-metal: build/metalc
	python3 tests/lua_check.py --verify

fetch-zstd:
	/bin/sh scripts/fetch-upstream.sh zstd

test-zstd: build/metalc
	python3 tests/zstd_check.py --cpu

test-zstd-metal: build/metalc
	python3 tests/zstd_check.py --verify

fetch-mbedtls:
	/bin/sh scripts/fetch-upstream.sh mbedtls

test-mbedtls: build/metalc
	python3 tests/mbedtls_check.py --cpu

test-mbedtls-metal: build/metalc
	python3 tests/mbedtls_check.py --verify

fetch-sqlite:
	/bin/sh scripts/fetch-upstream.sh sqlite

test-sqlite: build/metalc
	python3 tests/sqlite_check.py --cpu

test-sqlite-metal: build/metalc
	python3 tests/sqlite_check.py --verify

fetch-libpng: fetch-zlib
	/bin/sh scripts/fetch-upstream.sh libpng

test-libpng: build/metalc
	python3 tests/libpng_check.py --cpu

test-libpng-metal: build/metalc
	python3 tests/libpng_check.py --verify

fetch-pcre2:
	/bin/sh scripts/fetch-upstream.sh pcre2

test-pcre2: build/metalc
	python3 tests/pcre2_check.py --cpu

test-pcre2-metal: build/metalc
	python3 tests/pcre2_check.py --verify

fetch-tinycc:
	/bin/sh scripts/fetch-upstream.sh tinycc

test-tinycc: build/metalc
	python3 tests/tinycc_check.py --cpu

test-tinycc-metal: build/metalc
	python3 tests/tinycc_check.py --verify

fetch-ffmpeg:
	/bin/sh scripts/fetch-upstream.sh ffmpeg

test-ffmpeg: build/metalc
	python3 tests/ffmpeg_check.py --cpu

test-ffmpeg-metal: build/metalc
	python3 tests/ffmpeg_check.py --verify

test-ffmpeg-full: build/metalc
	python3 -B tests/ffmpeg_full_check.py --cpu $(FFMPEG_OPT)

test-ffmpeg-full-metal: build/metalc
	python3 -B tests/ffmpeg_full_check.py --verify $(FFMPEG_OPT)

prepare-ffmpeg-full:
	python3 -B tests/ffmpeg_full_check.py --prepare $(FFMPEG_OPT)

check-ffmpeg-full-metal: build/metalc
	python3 -B tests/ffmpeg_full_check.py --verify --combine $(FFMPEG_OPT)

SANITIZE = -O1 -g -fsanitize=address,undefined -fno-sanitize-recover=all
build/metalc-sanitize: src/main.mm build/compiler.metallib $(CLI_ASSETS) $(HEADERS) Makefile
	$(CXX) $(CXXFLAGS) $(SANITIZE) $< $(CLI_FLAGS) -o $@

build/sdk-sanitize: sdk/metalc.mm tests/sdk/client.c include/metalc.h $(HEADERS) build/shaders.o Makefile
	xcrun clang -arch arm64 -mmacosx-version-min=13.0 $(SANITIZE) -Iinclude \
	    -c tests/sdk/client.c -o build/client-sanitize.o
	$(CXX) $(CXXFLAGS) $(SANITIZE) -Iinclude -Isrc $< build/client-sanitize.o build/shaders.o \
	    -framework Metal -framework Foundation -o $@

test-sdk-sanitize: build/sdk-sanitize build/metalc
	/bin/sh tests/sdk/check.sh --cpu "$(CURDIR)/build/sdk-sanitize"

test-sanitize: build/metalc-sanitize test-sdk-sanitize
	METALC=$< python3 tests/test.py --cpu

build/numerics: tests/numerics.cpp src/core.h src/floating.h Makefile | build
	$(CXX) $(CXXFLAGS) -ffp-contract=off -Isrc $< -o $@

test-numeric: build/numerics
	$<

build/lexscan: tests/lexscan.cpp src/core.h src/floating.h src/lexer.h Makefile | build
	$(CXX) $(CXXFLAGS) -Isrc $< -o $@

build/normscan: tests/normscan.cpp src/core.h src/normalize.h Makefile | build
	$(CXX) $(CXXFLAGS) -Isrc $< -o $@

test-scan: build/lexscan build/normscan
	build/lexscan
	build/normscan

# Compile through the GPU-specific backend even on a headless builder.
test-offline: build/compiler.metallib
	mkdir -p build/offline
	cp tests/pipelines.mtlp-json $< build/offline/
	cd build/offline && $(METAL_TOOL) metal-tt -target air64-apple-macos15.0 -arch applegpu_g16g \
	    -disable-disk-cache pipelines.mtlp-json -o ../offline.metallib >../metal-tt.log 2>&1 \
	    || { cat ../metal-tt.log; exit 1; }
	@cat build/metal-tt.log
	@! grep -q 'Max Unstruct ID' build/metal-tt.log
	$(METAL_TOOL) metal-objdump --build-table=pipeline build/offline.metallib >build/pipeline-table.txt
	@cat build/pipeline-table.txt
	@awk '/^\[[0-9]+\] +compute / {n++} END {exit n != $(shell grep -c 'compute_function' tests/pipelines.mtlp-json)}' build/pipeline-table.txt

header-work: build/metalc
	python3 tests/header_work.py --cpu

header-work-metal: build/metalc
	python3 tests/header_work.py --verify

bench-stats: BENCH_OPTIONS = --stats
bench bench-stats: build/metalc
	python3 tests/bench.py $(BENCH_OPTIONS)
	python3 tests/bench.py $(BENCH_OPTIONS) --files 64
	python3 tests/bench.py $(BENCH_OPTIONS) --files 64 --skew
	python3 tests/bench.py $(BENCH_OPTIONS) --files 64 --headers

check-docs:
	python3 -B scripts/check-docs.py

dist: check-docs
	python3 -B scripts/pack-source.py

clean:
	rm -rf build
