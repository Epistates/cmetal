"""Build libpng with zlib and compare its portable and arm64 NEON paths."""
import argparse
import os
from pathlib import Path
import shutil
import struct
import subprocess
import tempfile
import zlib

ROOT = Path(__file__).resolve().parents[1]
UPSTREAM = ROOT / "build/upstream"
CLANG = ["xcrun", "clang", "-arch", "arm64"]
PNG = "png pngerror pngget pngmem pngpread pngread pngrio pngrtran pngrutil pngset pngtrans pngwio pngwrite pngwtran pngwutil"
ARM = "arm_init filter_neon_intrinsics palette_neon_intrinsics"
ZLIB = "adler32 compress crc32 deflate gzclose gzlib gzread gzwrite infback inffast inflate inftrees trees uncompr zutil"
SIGNATURE = b"\x89PNG\r\n\x1a\n"


def run(*args, cwd=None, timeout=300):
    result = subprocess.run(args, cwd=cwd, capture_output=True, timeout=timeout)
    if result.returncode:
        text = result.stdout[-1000:] + result.stderr[-3000:]
        raise SystemExit(f"{args[0]} returned {result.returncode}\n{text.decode(errors='replace')}")
    return result.stdout


def chunk(tag, data):
    return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data))


def predict(kind, left, up, corner):
    if kind < 4:
        return (0, left, up, (left + up) // 2)[kind]
    target = left + up - corner
    return min((left, up, corner), key=lambda value: abs(target - value))


def fixture(width, color, alpha):
    # Every scanline filter occurs twice. Exercise the last partial vector
    # on both sides of the palette and RGB(A) fast path thresholds.
    height = 10
    stride = {0: 1, 2: 3, 3: 1, 6: 4}[color]
    palette = bytes((i * 173 + (i // 3) * 21 + 11) % 256 for i in range(3 * 256))
    opacity = bytes((i * 137) % 256 for i in range(256))
    png = SIGNATURE + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, color, 0, 0, 0))
    png += chunk(b"sRGB", b"\0")
    if color == 3:
        png += chunk(b"PLTE", palette)
        if alpha:
            png += chunk(b"tRNS", opacity)
    raw, expected = bytearray(), bytearray()
    prev = bytes(width * stride)
    for y in range(height):
        row = bytes((j * 83 + y * 131 + j * y * 7 + width) % 256 for j in range(width * stride))
        kind = y % 5
        raw.append(kind)
        for i, value in enumerate(row):
            left = row[i - stride] if i >= stride else 0
            corner = prev[i - stride] if i >= stride else 0
            raw.append((value - predict(kind, left, prev[i], corner)) & 255)
        for i in range(0, len(row), stride):
            if color == 3:
                index = row[i]
                expected.extend(palette[index * 3:index * 3 + 3])
                expected.append(opacity[index] if alpha else 255)
            elif color == 0:
                expected.extend([row[i]] * 3 + [255])
            else:
                expected.extend(row[i:i + stride])
                if color == 2:
                    expected.append(255)
        prev = row
    png += chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b"")
    return png, bytes(expected)


def decode(image, width, height):
    # Independent reader for the 8-bit non-interlaced RGBA the client emits.
    assert image.startswith(SIGNATURE)
    pos, compressed = 8, bytearray()
    while pos < len(image):
        size, tag = struct.unpack_from(">I4s", image, pos)
        data = image[pos + 8:pos + 8 + size]
        assert chunk(tag, data) == image[pos:pos + 12 + size]
        pos += size + 12
        if tag == b"IHDR":
            assert struct.unpack(">IIBBBBB", data) == (width, height, 8, 6, 0, 0, 0)
        elif tag == b"IDAT":
            compressed.extend(data)
        elif tag == b"IEND":
            break
    assert tag == b"IEND" and pos == len(image)
    raw = zlib.decompress(compressed)
    span = width * 4
    assert len(raw) == (span + 1) * height
    pixels = bytearray()
    prev = bytes(span)
    for pos in range(0, len(raw), span + 1):
        kind = raw[pos]
        assert kind <= 4
        row = bytearray(raw[pos + 1:pos + 1 + span])
        for i in range(span):
            value = predict(kind, row[i-4] if i >= 4 else 0, prev[i], prev[i-4] if i >= 4 else 0)
            row[i] = (row[i] + value) & 255
        pixels.extend(row)
        prev = row
    return pixels


def round_trips(directory, clients):
    files, answers = [], []
    for width in (1, 2, 3, 4, 5, 7, 8, 9, 15, 16, 17, 31, 32, 33, 63, 64, 65, 257, 1025):
        for color, alpha in ((0, False), (2, False), (3, False), (3, True), (6, True)):
            image, answer = fixture(width, color, alpha)
            path = directory / f"{width}-{color}-{int(alpha)}.png"
            path.write_bytes(image)
            files.append(path)
            answers.append(answer)
    oracle = run(clients[0], *files)
    pos = 0
    for path, expected in zip(files, answers):
        w, h, n = struct.unpack_from("<III", oracle, pos)
        pos += 12
        assert w * h * 4 == len(expected) and oracle[pos:pos + len(expected)] == expected, path
        pos += len(expected)
        assert decode(oracle[pos:pos + n], w, h) == expected, path
        pos += n
    assert pos == len(oracle)
    for client in clients[1:]:
        actual = run(client, *files)
        if actual != oracle:
            i = next((i for i, (x, y) in enumerate(zip(actual, oracle)) if x != y), min(len(actual), len(oracle)))
            raise SystemExit(f"{client.name} differs at byte {i} of {len(oracle)}")
    print(f"ok   {len(files)} inputs, five filters, {sum(map(len, answers)):,} RGBA bytes and "
          f"identical re-encoded PNGs across {len(clients)} builds", flush=True)


def suite(directory, src):
    # Upstream programs and their own public test inputs.
    run(directory / "pngtest", "--strict", src / "pngtest.png", cwd=directory)
    run(directory / "pnggetset", cwd=directory)
    run(directory / "pngunknown", "--strict", "default=discard", "IDAT=save",
        src / "pngtest.png", cwd=directory)
    for flags in (["--standard"], ["--standard", "--progressive-read", "--interlace"], ["--transform"]):
        output = run(directory / "pngvalid", "--strict", *flags, cwd=directory)
        if b"PASS" not in output:
            raise SystemExit(f"pngvalid {flags} did not report success")
    paths = sorted((src / "contrib/pngsuite").glob("*.png"))
    output = run(directory / "pngimage", "--list-combos", "--log", *paths, cwd=directory)
    assert paths and output.count(b"PASS:") == len(paths)
    print(f"ok   {directory.name}, pngtest, pnggetset, pngunknown, three pngvalid modes "
          f"and {len(paths)} PNGSuite images", flush=True)


def build(root, src, zsrc, cc, mode):
    shutil.copyfile(src / "scripts/pnglibconf.h.prebuilt", root / "pnglibconf.h")
    flags = ["-std=gnu11", "-O2", "-DZ_HAVE_UNISTD_H", "-I", root, "-I", src, "-I", zsrc]
    plain = [src / (name + ".c") for name in PNG.split()]
    neon = [src / "arm" / (name + ".c") for name in ARM.split()]
    compression = [zsrc / (name + ".c") for name in ZLIB.split()]
    drivers = [src / "pngtest.c", ROOT / "tests/png_roundtrip.c"]
    drivers += [src / "contrib/libtests" / (name + ".c") for name in ("pngvalid", "pngimage", "pnggetset", "pngunknown")]
    objects = {}
    archives = {}
    for arm in (False, True):
        tag = "neon" if arm else "portable"
        sources = plain + (neon if arm else []) + compression
        options = [*flags, "-DPNG_ARM_NEON_OPT=" + ("2" if arm else "0")]
        for name, compiler in (("clang", CLANG), ("metalc", [cc, mode])):
            work = root / f"{name}-{tag}"
            work.mkdir()
            archive = work / "libpng-z.a"
            if name == "clang":
                run(*compiler, *options, "-c", *sources, cwd=work)
                run("xcrun", "libtool", "-static", "-o", archive, *sorted(work.glob("*.o")))
            else:
                run(*compiler, *options, "--emit-archive", archive, *sources, cwd=work)
            archives[name, arm] = archive
            exports = sorted(line for line in run("xcrun", "nm", "-gjU", archive).splitlines()
                             if line.startswith(b"_"))
            if name == "clang":
                expected = exports
            if not exports or exports != expected:
                raise SystemExit(f"{name}-{tag} export mismatch: {set(exports) ^ set(expected)}")
            if name == "metalc" and arm:
                listing = run("xcrun", "otool", "-tv", archive)
                for mnemonic in (b"ld3.16b", b"ld3r.8b", b"ld4.2s", b"st3.8b", b"st4.s",
                                 b"uaddl.8h", b"uabdl.8h", b"uhadd.8b", b"xtn.8b"):
                    assert mnemonic in listing, mnemonic
            if arm:
                run(*compiler, *options, "-c", *drivers, cwd=work)
                objects[name] = work
            if name == "metalc":
                print(f"ok   libpng and zlib {tag}, {len(sources)} sources and {len(exports)} exports", flush=True)
    clients = []
    for (library, arm), archive in archives.items():
        for name, work in objects.items():
            client = root / f"{name}-{library}-{'neon' if arm else 'portable'}"
            run(*CLANG, work / "png_roundtrip.o", archive, "-o", client)
            clients.append(client)
        if arm:
            directory = root / f"{library}-upstream"
            directory.mkdir()
            for driver in drivers:
                if driver.stem == "png_roundtrip":
                    continue
                run(*CLANG, objects[library] / driver.with_suffix(".o").name, archive, "-o", directory / driver.stem)
            suite(directory, src)
    # Link from the 34 sources in memory without an intermediate archive.
    client = root / "metal-linked"
    run(cc, mode, *flags, "-DPNG_ARM_NEON_OPT=2", "-fuse-ld=metal", *plain, *neon, *compression,
        ROOT / "tests/png_roundtrip.c", "-o", client)
    run("xcrun", "dyld_info", "-validate_only", client)
    clients.append(client)
    round_trips(root, clients)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_mutually_exclusive_group(required=True)
    modes.add_argument("--cpu", dest="mode", action="store_const", const="--cpu")
    modes.add_argument("--verify", dest="mode", action="store_const", const="--verify")
    args = parser.parse_args()
    src = Path(os.getenv("LIBPNG_SRC", UPSTREAM / "libpng-1.6.59")).resolve()
    zsrc = Path(os.getenv("ZLIB_SRC", UPSTREAM / "zlib-1.3.1")).resolve()
    if not (src / "pngtest.c").is_file() or not (zsrc / "zlib.h").is_file():
        parser.error("Run make fetch-libpng or set LIBPNG_SRC and ZLIB_SRC")
    cc = Path(os.getenv("METALC", ROOT / "build/metalc")).resolve()
    print(f"Testing {src} with {cc.name} {args.mode}", flush=True)
    with tempfile.TemporaryDirectory(prefix="metalc-png-") as tmp:
        build(Path(tmp), src, zsrc, cc, args.mode)


if __name__ == "__main__":
    main()
