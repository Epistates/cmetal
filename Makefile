CXX = xcrun clang++
CXXFLAGS = -O2 -std=c++17 -fobjc-arc -Wall -Wextra -Wpedantic -mmacosx-version-min=13.0 -arch arm64
# Xcode exports SDKROOT. Naming the same SDK here keeps command-line and
# Xcode Metal libraries identical, including their module metadata.
METAL_SDK ?= $(shell xcrun --sdk macosx --show-sdk-path)
METALFLAGS = -std=metal3.0 -mmacosx-version-min=13.0 -isysroot "$(METAL_SDK)" -fmodules-cache-path=build/ModuleCache -Wall
METAL_TOOL = /bin/sh "$(CURDIR)/scripts/metal-tool.sh"
HEADERS = $(wildcard src/*.h)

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
.PHONY: check-docs dist
all: build/metalc

build:
	mkdir -p $@

metal-info:
	@$(METAL_TOOL) metal --version

metal-archive: build/metalc
	python3 scripts/metal-archive.py

test-metal-archive: metal-archive
	METALC_BINARY_ARCHIVE="$(CURDIR)/build/device.metallib" python3 tests/test.py --verify

build/compiler.metallib: src/compiler.metal $(HEADERS) scripts/metal-tool.sh Makefile | build
	$(METAL_TOOL) metal $(METALFLAGS) $< -o $@

build/metalc: src/main.mm build/compiler.metallib $(HEADERS) Makefile
	$(CXX) $(CXXFLAGS) $< -framework Metal -framework Foundation \
	    -Wl,-sectcreate,__TEXT,__metallib,build/compiler.metallib -o $@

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

test: build/metalc test-scan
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

build/metalc-sanitize: src/main.mm build/compiler.metallib $(HEADERS) Makefile
	$(CXX) $(CXXFLAGS) -O1 -g -fsanitize=address,undefined -fno-sanitize-recover=all \
	    $< -framework Metal -framework Foundation \
	    -Wl,-sectcreate,__TEXT,__metallib,build/compiler.metallib -o $@

test-sanitize: build/metalc-sanitize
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
