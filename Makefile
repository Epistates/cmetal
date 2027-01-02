CXX = xcrun clang++
CXXFLAGS = -O2 -std=c++17 -fobjc-arc -Wall -Wextra -Wpedantic -mmacosx-version-min=13.0 -arch arm64
# Xcode exports SDKROOT. Naming the same SDK here keeps command-line and
# Xcode Metal libraries identical, including their module metadata.
METAL_SDK ?= $(shell xcrun --sdk macosx --show-sdk-path)
METALFLAGS = -std=metal3.0 -mmacosx-version-min=13.0 -isysroot "$(METAL_SDK)" -fmodules-cache-path=build/ModuleCache -Wall
METAL_TOOL = /bin/sh "$(CURDIR)/scripts/metal-tool.sh"
HEADERS = $(wildcard src/*.h)
SHADER_DEPS = build/compiler.metallib.d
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
.PHONY: test-numeric test-scan test-tsan bench-compare header-work header-work-metal
.PHONY: test-kernel test-kernel-metal test-gpucc test-gpucc-metal
.PHONY: metal-lines metal-lines-embedded test-metal-host test-metal-host-metal
.PHONY: boot boot-run test-boot test-boot-metal
.PHONY: check-docs dist test-archive demo
.PHONY: sdk test-sdk test-sdk-c test-sdk-swift test-sdk-metal test-sdk-sanitize sdk-stats profile-sdk
.PHONY: sdk-batch-stats profile-sdk-batch
all: build/cmetal

demo: build/cmetal
	python3 -B tests/quick_start.py

build:
	mkdir -p $@

metal-info:
	@$(METAL_TOOL) metal --version

metal-archive: build/cmetal
	$< --prepare-archive

test-metal-archive: metal-archive
	CMETAL_BINARY_ARCHIVE="$(CURDIR)/build/device.metallib" python3 tests/test.py --verify

# Keep older builds conservative until Metal has recorded its includes.
# Host-only changes should leave the device library and its archive alone.
# Xcode and the CLI can build the same target concurrently. Give each
# invocation private files and publish the finished library last.
build/compiler.metallib: src/compiler.metal $(if $(wildcard $(SHADER_DEPS)),,$(HEADERS)) scripts/metal-tool.sh Makefile | build
	@set -eu; tmp=$$(mktemp "$@.XXXXXXXX"); \
	    trap 'rm -f "$$tmp" "$$tmp.d"' EXIT; \
	    $(METAL_TOOL) metal $(METALFLAGS) -MMD -MP -MT $@ -MF "$$tmp.d" $< -o "$$tmp"; \
	    chmod +r "$$tmp"; \
	    mv "$$tmp.d" $(SHADER_DEPS); \
	    mv "$$tmp" $@

-include $(SHADER_DEPS)

build/cmetal: src/main.mm build/compiler.metallib $(CLI_ASSETS) $(HEADERS) Makefile
	$(CXX) $(CXXFLAGS) $< $(CLI_FLAGS) -o $@

sdk: build/libcmetal.dylib build/CMetalCore.xcframework/Info.plist build/swift/Compiler.o

# The SDK also compiles the shared grid entry points for CPU execution.
build/sdk.o: sdk/cmetal.mm include/cmetal.h src/compiler.metal $(HEADERS) Makefile | build
	$(CXX) $(CXXFLAGS) -Iinclude -Isrc -fvisibility=hidden -fvisibility-inlines-hidden -c $< -o $@

build/shaders.o: sdk/library.s build/compiler.metallib Makefile
	xcrun clang -arch arm64 -mmacosx-version-min=13.0 -c $< -o $@

SDK_OBJECTS = build/sdk.o build/shaders.o
SDK_ARCHIVE = xcrun libtool -static -D

build/libcmetal.dylib: $(SDK_OBJECTS)
	$(CXX) -arch arm64 -mmacosx-version-min=13.0 -dynamiclib -framework Metal -framework Foundation \
	    -install_name @rpath/libcmetal.dylib -compatibility_version 1.0 -current_version 1.0 $^ -o $@

build/libcmetal.a: $(SDK_OBJECTS)
	$(SDK_ARCHIVE) -o $@ $^

build/CMetalCore.xcframework/Info.plist: build/libcmetal.a include/cmetal.h include/module.modulemap scripts/pack-sdk.sh
	/bin/sh scripts/pack-sdk.sh

SDK_MODE = $(if $(CMETAL_MODE),$(CMETAL_MODE),--cpu)
SDK_SLICE = build/CMetalCore.xcframework/macos-arm64
SWIFTC = xcrun swiftc -module-cache-path build/SwiftModuleCache
SWIFT_TARGET = -target arm64-apple-macos13.0
SDK_LINK = -Ibuild/swift -I$(SDK_SLICE)/Headers -L$(SDK_SLICE) -framework Metal -framework Foundation -lc++
XCTEST_DEV = $(shell xcrun --sdk macosx --show-sdk-platform-path)/Developer
XCTEST_BUNDLE = build/CMetalTests.xctest

build/sdk-c: tests/sdk/client.c include/cmetal.h build/libcmetal.dylib Makefile
	xcrun clang -std=c11 -Wall -Wextra -Wpedantic -mmacosx-version-min=13.0 -arch arm64 \
	    -Iinclude -Lbuild -lcmetal -Wl,-rpath,@loader_path $< -o $@

test-sdk-c: build/sdk-c build/cmetal
	/bin/sh tests/sdk/check.sh $(SDK_MODE) "$(CURDIR)/build/sdk-c"

# Build against the public XCFramework slice. Keep the Make and Xcode
# checks independent of any SwiftPM workspace or a nested package build.
# swiftc preserves the mtime of an identical object. Mark it current so
# both static clients relink when only the embedded Metal library changes.
build/swift/Compiler.o: sdk/CMetal/Compiler.swift build/CMetalCore.xcframework/Info.plist Makefile
	mkdir -p build/swift
	$(SWIFTC) $(SWIFT_TARGET) -O -I$(SDK_SLICE)/Headers -parse-as-library -module-name CMetal \
	    -emit-module -emit-module-path build/swift/CMetal.swiftmodule -emit-object $< -o $@
	touch $@

$(XCTEST_BUNDLE)/Contents/MacOS/CMetalTests: tests/sdk/swift/CompilerTests.swift build/swift/Compiler.o
	mkdir -p "$(@D)"
	$(SWIFTC) $(SDK_LINK) -I"$(XCTEST_DEV)/usr/lib" -L"$(XCTEST_DEV)/usr/lib" \
	    -F"$(XCTEST_DEV)/Library/Frameworks" -framework XCTest \
	    -Xlinker -rpath -Xlinker "$(XCTEST_DEV)/usr/lib" \
	    -Xlinker -rpath -Xlinker "$(XCTEST_DEV)/Library/Frameworks" \
	    -parse-as-library -module-name CMetalTests -Xlinker -bundle $^ -o $@

test-sdk-swift: $(XCTEST_BUNDLE)/Contents/MacOS/CMetalTests
	CMETAL_SDK_MODE=$(SDK_MODE) xcrun xctest $(XCTEST_BUNDLE)

# Repack the same objects with other timestamps and check the shipped slice.
test-sdk: test-sdk-c test-sdk-swift
	@set -eu; tmp=$$(mktemp -d "$${TMPDIR:-/tmp}/cmetal-repack.XXXXXX"); \
	    trap 'rm -rf "$$tmp"' EXIT; \
	    cp $(SDK_OBJECTS) "$$tmp/"; touch -t 200001010000 "$$tmp"/*.o; \
	    (cd "$$tmp" && $(SDK_ARCHIVE) -o copy.a $(notdir $(SDK_OBJECTS))); \
	    cmp "$$tmp/copy.a" build/libcmetal.a; \
	    cmp build/libcmetal.a $(SDK_SLICE)/libcmetal.a; \
	    echo "ok   deterministic static SDK archive and XCFramework slice"

test-sdk-metal: SDK_MODE = --verify
test-sdk-metal: test-sdk

build/cmetal-profile: examples/sdk/profile/main.swift build/swift/Compiler.o
	$(SWIFTC) $(SWIFT_TARGET) -O $(SDK_LINK) $^ -o $@

SDK_INPUT ?= examples/primes/main.c
SDK_REPEATS ?= 5
sdk-stats: SDK_REPORT = --stats
profile-sdk: SDK_REPORT = --profile
sdk-stats profile-sdk: build/cmetal-profile build/cmetal
	$< $(SDK_MODE) $(SDK_REPORT) "$(SDK_INPUT)" $(SDK_REPEATS)

build/cmetal-batch: examples/sdk/batch/main.swift build/swift/Compiler.o
	$(SWIFTC) $(SWIFT_TARGET) -O $(SDK_LINK) $^ -o $@

sdk-batch-stats: SDK_REPORT = --stats
profile-sdk-batch: SDK_REPORT = --profile
sdk-batch-stats profile-sdk-batch: build/cmetal-batch
	$< $(SDK_MODE) $(SDK_REPORT) $(SDK_REPEATS)

build/lines.metallib: examples/metal/line_numbers.metal scripts/metal-tool.sh Makefile | build
	$(METAL_TOOL) metal $(METALFLAGS) $< -o $@

metal-lines: build/cmetal build/lines.metallib
	build/cmetal $(CMETAL_MODE) -O2 -std=c11 -fuse-ld=metal examples/metal/line_numbers.c \
	    -framework Metal -framework Foundation -lobjc -o build/metal-lines

metal-lines-embedded: build/cmetal build/lines.metallib
	build/cmetal $(CMETAL_MODE) -O2 -std=c23 -fuse-ld=metal --embed-dir=build \
	    -DEMBED_LIBRARY='"lines.metallib"' examples/metal/line_numbers.c \
	    -framework Metal -framework Foundation -lobjc -o build/metal-lines-embedded

# Both images are built from C sources. Only the host gets the local
# Hypervisor entitlement. The ELF guest does not use a system library.
boot: build/cmetal
	build/cmetal $(CMETAL_MODE) -std=c11 -O2 -fuse-ld=metal examples/boot/run.c \
	    -framework Hypervisor -o build/boot
	codesign --force -s - --entitlements examples/boot/hypervisor.plist build/boot
	build/cmetal $(CMETAL_MODE) -std=c23 -O2 -g --emit-elf build/kernel.elf \
	    --embed-dir=src examples/boot/kernel.c examples/boot/scan.c

CORES ?= 4
boot-run: boot
	build/boot build/kernel.elf $(CORES)

test-boot: build/cmetal
	python3 -B tests/boot.py --cpu

test-boot-metal: build/cmetal
	python3 -B tests/boot.py --verify

test-metal-host: build/cmetal
	python3 -B tests/metal_host.py --cpu

test-metal-host-metal: build/cmetal
	python3 -B tests/metal_host.py --verify

test-archive: build/cmetal
	python3 -B tests/metal_build.py
	python3 -B tests/metal_archive.py

test: build/cmetal test-scan test-archive
	python3 -B tests/quick_start.py --cpu
	python3 tests/test.py --cpu

test-metal: build/cmetal
	python3 tests/test.py --verify

test-reference: build/cmetal
	python3 tests/reference.py --cpu

test-reference-metal: build/cmetal
	python3 tests/reference.py --verify

test-gpucc: build/cmetal
	python3 -B tests/gpucc.py --cpu

test-gpucc-metal: build/cmetal
	python3 -B tests/gpucc.py --verify

test-kernel: build/cmetal
	python3 tests/reference.py --cpu --kernel

test-kernel-metal: build/cmetal
	python3 tests/reference.py --verify --kernel

fetch-zlib:
	/bin/sh scripts/fetch-upstream.sh zlib

test-zlib: build/cmetal
	python3 tests/zlib_check.py --cpu

test-zlib-metal: build/cmetal
	python3 tests/zlib_check.py --verify

fetch-lua:
	/bin/sh scripts/fetch-upstream.sh lua

test-lua: build/cmetal
	python3 tests/lua_check.py --cpu

test-lua-metal: build/cmetal
	python3 tests/lua_check.py --verify

fetch-zstd:
	/bin/sh scripts/fetch-upstream.sh zstd

test-zstd: build/cmetal
	python3 tests/zstd_check.py --cpu

test-zstd-metal: build/cmetal
	python3 tests/zstd_check.py --verify

fetch-mbedtls:
	/bin/sh scripts/fetch-upstream.sh mbedtls

test-mbedtls: build/cmetal
	python3 tests/mbedtls_check.py --cpu

test-mbedtls-metal: build/cmetal
	python3 tests/mbedtls_check.py --verify

fetch-sqlite:
	/bin/sh scripts/fetch-upstream.sh sqlite

test-sqlite: build/cmetal
	python3 tests/sqlite_check.py --cpu

test-sqlite-metal: build/cmetal
	python3 tests/sqlite_check.py --verify

fetch-libpng: fetch-zlib
	/bin/sh scripts/fetch-upstream.sh libpng

test-libpng: build/cmetal
	python3 tests/libpng_check.py --cpu

test-libpng-metal: build/cmetal
	python3 tests/libpng_check.py --verify

fetch-pcre2:
	/bin/sh scripts/fetch-upstream.sh pcre2

test-pcre2: build/cmetal
	python3 tests/pcre2_check.py --cpu

test-pcre2-metal: build/cmetal
	python3 tests/pcre2_check.py --verify

fetch-tinycc:
	/bin/sh scripts/fetch-upstream.sh tinycc

test-tinycc: build/cmetal
	python3 tests/tinycc_check.py --cpu

test-tinycc-metal: build/cmetal
	python3 tests/tinycc_check.py --verify

fetch-ffmpeg:
	/bin/sh scripts/fetch-upstream.sh ffmpeg

test-ffmpeg: build/cmetal
	python3 tests/ffmpeg_check.py --cpu

test-ffmpeg-metal: build/cmetal
	python3 tests/ffmpeg_check.py --verify

test-ffmpeg-full: build/cmetal
	python3 -B tests/ffmpeg_full_check.py --cpu $(FFMPEG_OPT)

test-ffmpeg-full-metal: build/cmetal
	python3 -B tests/ffmpeg_full_check.py --verify $(FFMPEG_OPT)

prepare-ffmpeg-full:
	python3 -B tests/ffmpeg_full_check.py --prepare $(FFMPEG_OPT)

check-ffmpeg-full-metal: build/cmetal
	python3 -B tests/ffmpeg_full_check.py --verify --combine $(FFMPEG_OPT)

SANITIZE = -O1 -g -fsanitize=address,undefined -fno-sanitize-recover=all
build/cmetal-sanitize: src/main.mm build/compiler.metallib $(CLI_ASSETS) $(HEADERS) Makefile
	$(CXX) $(CXXFLAGS) $(SANITIZE) $< $(CLI_FLAGS) -o $@

build/sdk-sanitize: sdk/cmetal.mm tests/sdk/client.c include/cmetal.h $(HEADERS) build/shaders.o Makefile
	xcrun clang -arch arm64 -mmacosx-version-min=13.0 $(SANITIZE) -Iinclude \
	    -c tests/sdk/client.c -o build/client-sanitize.o
	$(CXX) $(CXXFLAGS) $(SANITIZE) -Iinclude -Isrc $< build/client-sanitize.o build/shaders.o \
	    -framework Metal -framework Foundation -o $@

test-sdk-sanitize: build/sdk-sanitize build/cmetal
	/bin/sh tests/sdk/check.sh --cpu "$(CURDIR)/build/sdk-sanitize"

test-sanitize: build/cmetal-sanitize test-sdk-sanitize
	CMETAL=$< python3 tests/test.py --cpu

build/cmetal-tsan: src/main.mm build/compiler.metallib $(CLI_ASSETS) $(HEADERS) Makefile
	$(CXX) $(CXXFLAGS) -O1 -g -fsanitize=thread -fno-omit-frame-pointer $< $(CLI_FLAGS) -o $@

test-tsan: build/cmetal-tsan
	CMETAL=$< python3 -B tests/test.py --cpu frontend

build/numerics: tests/numerics.cpp src/core.h src/floating.h Makefile | build
	$(CXX) $(CXXFLAGS) -ffp-contract=off -Isrc $< -o $@

test-numeric: build/numerics
	$<

build/lexscan: tests/lexscan.cpp src/core.h src/floating.h src/lexer.h Makefile | build
	$(CXX) $(CXXFLAGS) -Isrc $< -o $@

build/normscan: tests/normscan.cpp src/compiler.metal $(HEADERS) Makefile | build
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

header-work: build/cmetal
	python3 tests/header_work.py --cpu

header-work-metal: build/cmetal
	python3 tests/header_work.py --verify

bench-stats: BENCH_OPTIONS = --stats
bench-compare: BENCH_OPTIONS = --compare
bench bench-stats bench-compare: build/cmetal
	python3 tests/bench.py $(BENCH_OPTIONS)
	python3 tests/bench.py $(BENCH_OPTIONS) --files 64
	python3 tests/bench.py $(BENCH_OPTIONS) --files 64 --skew
	python3 tests/bench.py $(BENCH_OPTIONS) --files 64 --headers
	$(if $(filter bench-compare,$@),python3 tests/bench.py --compare --files 256 --functions 8192)

check-docs:
	python3 -B scripts/check-docs.py

dist: check-docs
	python3 -B scripts/pack-source.py

clean:
	rm -rf build
