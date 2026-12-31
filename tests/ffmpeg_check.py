"""Build portable FFmpeg 7.1 out of tree and compare Clang and metalc objects."""
import argparse
import os
from pathlib import Path
import struct
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]
CLANG = ["xcrun", "clang", "-arch", "arm64"]
CONFIGURE = (
    "--cc=clang --disable-asm --disable-inline-asm --disable-x86asm --disable-doc "
    "--disable-programs --disable-network --disable-autodetect --disable-everything "
    "--disable-avcodec --disable-avdevice --disable-avformat --disable-avfilter "
    "--disable-swresample --disable-postproc --enable-swscale --enable-pixelutils "
    "--disable-debug --extra-cflags=-ffp-contract=off"
).split()
TESTS = {
    "swscale": ["colorspace", "floatimg_cmp", "pixdesc_query", "swscale"],
    "avutil": [
        "audio_fifo", "avstring", "base64", "bprint", "channel_layout", "color_utils",
        "dict", "display", "error", "eval", "fifo", "imgutils", "integer", "opt", "parseutils",
        "pixdesc", "pixelutils", "pixfmt_best", "side_data_array", "tree", "uuid",
    ],
}
PAIRS = [
    ("rgb24", "yuv420p"), ("yuv420p", "rgb24"), ("rgba", "nv12"), ("rgb565le", "gray"),
    ("gbrp", "yuv444p10le"), ("yuv422p10le", "bgr24"), ("gray16le", "yuv422p"), ("yuv420p", "bgra"),
]


def run(args, cwd, timeout=90):
    result = subprocess.run(args, cwd=cwd, capture_output=True, timeout=timeout)
    if result.returncode:
        detail = (result.stdout[-1200:] + result.stderr[-2000:]).decode(errors="replace")
        raise SystemExit(f"{args[0]} {args[1:4]} in {cwd} returned {result.returncode}\n{detail}")
    return result


def configure(src, build):
    build.mkdir()
    run([src / "configure", *CONFIGURE], build, timeout=240)
    config = (build / "config.h").read_text()
    for setting in ("CONFIG_PIXELUTILS", "CONFIG_SWSCALE", "HAVE_PTHREADS", "HAVE_FAST_FLOAT16"):
        if f"#define {setting} 1\n" not in config:
            raise SystemExit(f"FFmpeg did not enable {setting}")
    run(["make", "-j2", "libswscale/libswscale.a", "libavutil/libavutil.a"], build, timeout=480)


def exports(archive):
    lines = run(["xcrun", "nm", "-gjU", archive], archive.parent).stdout.splitlines()
    return sorted(line for line in lines if line.startswith(b"_"))


def check_cabac(src, build, output, metalc):
    # Select just the upstream AArch64 CABAC header. This does not change
    # the portable libavutil/libswscale configuration or source lists.
    wrapper = ROOT / "tests/ffmpeg_cabac.c"
    driver = ROOT / "tests/ffmpeg_cabac_check.c"
    args = ["-I", build, "-I", src, "-std=gnu99", "-Wno-pointer-sign"]
    clang = [*CLANG, *args, "-O2", "-fwrapv"]
    objects = []
    for name, cc in (("portable", clang), ("clang", clang),
                     ("metalc0", [*metalc, *args, "-O0"]), ("metalc1", [*metalc, *args, "-O1"])):
        obj = output / (name + ".o")
        variant = [] if name == "portable" else ["-DARM64_CABAC"]
        run([*cc, *variant, f"-DSTEP={name}_step", "-c", wrapper, "-o", obj], output, timeout=300)
        if name.startswith("metalc"):
            listing = run(["xcrun", "otool", "-tv", obj], output).stdout
            if not all(op in listing for op in (b"sxtw", b"uxtw", b"cinv")):
                raise SystemExit(f"missing AArch64 CABAC instructions in {obj}")
        objects.append(obj)
    exe = output / "cabac_steps"
    run([*clang, driver, src / "libavcodec/cabac.c", *objects, "-o", exe], output)
    result = run([exe], output).stdout.decode().strip()
    if result != "524288 CABAC decisions, 262661 set, 14955 refills, 47979 at buffer end":
        raise SystemExit(f"unexpected FFmpeg CABAC coverage: {result}")
    print(f"ok   FFmpeg arm64 vs portable, {result}", flush=True)


def h263_reference():
    """Model the pinned NEON source's 16-lane loop and one 4-lane tail."""
    expected = bytearray()
    for mode in range(5):
        for last in range(64):
            for q in range(1, 32):
                n = 64 if mode >= 3 else last + 1
                # The loop consumes 16 lanes whenever more than 8 remain.
                end = 16 * ((n + 7) // 16)
                if end < n:
                    end += 4
                if mode in (1, 2) and last == 0:
                    end = 0
                qadd = 0 if mode in (2, 4) else (q - 1) | 1
                values = []
                for j in range(64):
                    t = (j + q + last) % 9
                    x = ((j * 937 + last * 1747 - q * 3511 + 32768) & 65535) - 32768
                    if t < 3:
                        x = (0, 32767, -32768)[t]
                    if mode and j == 0:
                        if mode in (1, 3):
                            x *= 11 if (last + q) % 6 < 4 else 19
                    elif j < end and x:
                        x = 2 * q * x + (qadd if x > 0 else -qadd)
                    values.append(x & 65535)
                expected.extend(struct.pack("<64H", *values))
    return expected


def check_neon(src, build, output, flags, metalc):
    # Isolate the architecture-specific header selection from the portable
    # archives. Compile the upstream kernel itself without editing its source.
    arm = output / "neon"
    arm.mkdir()
    settings = (build / "config.h").read_text()
    for name in ("ARCH_AARCH64", "HAVE_NEON", "HAVE_INTRINSICS_NEON"):
        settings = settings.replace(f"#define {name} 0\n", f"#define {name} 1\n")
        if f"#define {name} 1\n" not in settings:
            raise SystemExit(f"missing FFmpeg setting {name}")
    (arm / "config.h").write_text(settings)
    kernel = src / "libavcodec/neon/mpegvideo.c"
    driver = ROOT / "tests/ffmpeg_neon.c"
    for label, compiler in (("clang", CLANG), ("metal", metalc)):
        for role, unit in (("kernel", kernel), ("driver", driver)):
            run([*compiler, "-O1", "-I", arm, *flags, "-c", unit, "-o", f"{label}-{role}.o"], arm)
    code = run(["xcrun", "otool", "-tvV", "metal-kernel.o"], arm).stdout
    for op in (b"mul.8h", b"mul.4h", b"cmgt.8h", b"cmeq.4h", b"bsl.16b", b"bsl.8b"):
        if op not in code:
            raise SystemExit(f"missing AArch64 NEON instruction {op!r}")
    expected = h263_reference()
    for caller in ("clang", "metal"):
        for provider in ("clang", "metal"):
            run([*CLANG, f"{caller}-driver.o", f"{provider}-kernel.o", "-o", "neon"], arm)
            result = run(["./neon"], arm).stdout
            if result != expected:
                index = next((i for i, (a, b) in enumerate(zip(result, expected)) if a != b),
                             min(len(result), len(expected)))
                raise SystemExit(f"{caller}/{provider} H.263 mismatch at block {index // 128}, byte {index % 128}")
    print(f"ok   FFmpeg NEON, {len(expected) // 128:,} H.263 blocks, four mixed builds, unaligned copy and zero",
          flush=True)


def build_all(src, root, metalc):
    build = root / "clang"
    output = root / "metalc"
    output.mkdir()
    configure(src, build)
    check_cabac(src, build, output, metalc)
    flags = ["-I", build, "-I", src, "-D_ISOC11_SOURCE", "-D_FILE_OFFSET_BITS=64",
             "-D_LARGEFILE_SOURCE", "-I", src / "compat/dispatch_semaphore", "-DPIC",
             "-I", src / "compat/stdbit", "-DHAVE_AV_CONFIG_H", "-Wno-pointer-sign"]
    check_neon(src, build, output, flags, metalc)
    libraries = {}
    for kind, tests in TESTS.items():
        name = "lib" + kind
        lib = build / name
        # Follow the upstream makefile's selection of generic C sources.
        units = [src / name / obj.with_suffix(".c").name for obj in sorted(lib.glob("*.o"))]
        if len(units) != {"swscale": 16, "avutil": 87}[kind] or not all(p.is_file() for p in units):
            raise SystemExit(f"unexpected set of {len(units)} files for {name}, expected FFmpeg 7.1")
        work = output / name
        work.mkdir()
        args = [*flags, f"-DBUILDING_{kind}"]
        expected, actual = lib / (name + ".a"), work / (name + ".a")
        built = run([*metalc, *args, "--stats", "--emit-archive", actual, "-MMD", *units], work, timeout=600)
        if f"archive | {len(units)} members,".encode() not in built.stderr:
            raise SystemExit(f"{name} did not use the compiler's archive writer")
        # Compare the complete symbol index, including offsets, with the
        # native archiver operating on the same underlying member bytes.
        pieces = work / "objects"
        pieces.mkdir()
        run(["xcrun", "ar", "-x", actual], pieces)
        rebuilt = work / "native.a"
        run(["xcrun", "libtool", "-static", "-D", "-arch_only", "arm64",
             "-no_warning_for_no_symbols", "-o", rebuilt,
             *(unit.with_suffix(".o").name for unit in units)], pieces)
        if actual.read_bytes() != rebuilt.read_bytes():
            raise SystemExit(f"{name} archive differs from Apple's libtool")
        deps = actual.with_suffix(".d").read_text()
        if not all(unit.name in deps for unit in units) or "config.h" not in deps:
            raise SystemExit(f"incomplete dependency file for {name}")
        names, reference = exports(actual), exports(expected)
        if not names or names != reference:
            raise SystemExit(f"{name} export mismatch {sorted(set(names) ^ set(reference))}")
        libraries[kind] = {"clang": expected, "metalc": actual}
        print(f"ok   FFmpeg {name}, {len(units)} files, {len(names)} exported definitions, identical archive", flush=True)
        drivers = [src / name / "tests" / (test + ".c") for test in tests]
        if kind == "swscale":
            drivers.append(ROOT / "tests/ffmpeg_pixels.c")
        for out, cc in ((build, [*CLANG, "-std=c17", "-O1", "-ffp-contract=off", "-w"]), (output, metalc)):
            directory = out / "drivers"
            directory.mkdir(exist_ok=True)
            mode = ["--outdir", directory] if out == output else ["-c"]
            run([*cc, *args, *mode, *drivers], directory, timeout=360)
    return libraries


def pixels(data):
    pos = count = 0
    while pos + 4 <= len(data):
        size, = struct.unpack_from("<I", data, pos)
        if not size or pos + size + 4 > len(data):
            raise SystemExit(f"invalid pixel record {count}")
        pos += 4 + size
        count += 1
    if pos != len(data) or count != 76 or len(data) - 4 * count != 1498104:
        raise SystemExit(f"incomplete pixel stream, {count} frames, {pos} bytes")


def check(src, root, libraries, metalc):
    outputs = {}
    combos = [("clang", "clang"), ("clang", "metalc"), ("metalc", "clang"), ("metalc", "metalc")]
    for test in [*TESTS["swscale"], *TESTS["avutil"], "ffmpeg_pixels"]:
        args = [("-src", a, "-dst", b) for a, b in PAIRS] if test == "swscale" else [()]
        builds = [(cc, lib, lib) for cc, lib in combos]
        if test == "ffmpeg_pixels":
            builds += [(cc, scale, util) for cc in ("clang", "metalc")
                       for scale, util in (("metalc", "clang"), ("clang", "metalc"))]
        for cc, scale, util in builds:
            exe = root / "exercise"
            obj = root / cc / "drivers" / (test + ".o")
            linker = CLANG if cc == "clang" else metalc
            run([*linker, obj, libraries["swscale"][scale], libraries["avutil"][util], "-o", exe], root)
            for options in args:
                try:
                    output = run([exe, *options], root)
                except SystemExit as failure:
                    raise SystemExit(f"{test} driver={cc} swscale={scale} avutil={util}\n{failure}") from failure
                data = output.stdout
                key = (test, options)
                if test == "colorspace" and b"36 converters passed, 0 converters" not in output.stderr:
                    raise SystemExit(output.stderr.decode(errors="replace"))
                if test == "swscale" and data.count(b" CRC=") != 63:
                    raise SystemExit(f"incomplete swscale matrix for {options}")
                if test == "ffmpeg_pixels":
                    pixels(data)
                if key not in outputs:
                    outputs[key] = data
                    name = {"pixdesc_query": "sws-pixdesc-query", "floatimg_cmp": "sws-floatimg-cmp"}.get(test, test)
                    ref = src / "tests/ref/fate" / name
                    if test not in ("colorspace", "swscale", "error", "integer", "pixdesc", "tree", "uuid", "ffmpeg_pixels"):
                        # FATE uses diff -b. The cross-compiler comparison below
                        # is stricter and includes every byte of stdout.
                        actual = root / "stdout"
                        actual.write_bytes(data)
                        run(["diff", "-u", "-b", ref, actual], root)
                elif data != outputs[key]:
                    expected = outputs[key]
                    pos = next((i for i, (a, b) in enumerate(zip(data, expected)) if a != b),
                               min(len(data), len(expected)))
                    raise SystemExit(f"{cc}/{scale}/{util} {key} differs at byte {pos} "
                                     f"{data[pos:pos+24]!r} vs {expected[pos:pos+24]!r}")
    print("ok   25 unmodified FFmpeg programs, 18 FATE references, 36 converters and 504 CRC/SSD comparisons")
    print("ok   76 images, 1,498,104 identical pixel bytes in eight builds, negative strides and threaded frames")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--cpu", action="store_true")
    modes.add_argument("--verify", action="store_true")
    args = parser.parse_args()
    src = Path(os.getenv("FFMPEG_SRC", ROOT / "build/upstream/ffmpeg-7.1")).resolve()
    if not (src / "configure").is_file() or not (src / "libswscale/swscale.c").is_file():
        parser.error(f"missing FFmpeg 7.1 at {src}. Run make fetch-ffmpeg or set FFMPEG_SRC.")
    cc = Path(os.getenv("METALC", ROOT / "build/metalc")).resolve()
    mode = "--verify" if args.verify else "--cpu"
    print(f"Testing {src} with {cc.name} {mode}", flush=True)
    with tempfile.TemporaryDirectory(prefix="metalc-ffmpeg-") as tmp:
        root = Path(tmp)
        libraries = build_all(src, root, [cc, mode, "--batch-size", "8"])
        check(src, root, libraries, [cc, mode])


if __name__ == "__main__":
    main()
