"""Compare zlib's unmodified C library and drivers compiled by CMetal and Clang."""
import argparse
import gzip
import os
from pathlib import Path
import random
import re
import struct
import subprocess
import tempfile
import zlib

ROOT = Path(__file__).resolve().parents[1]
LIBRARY = "adler32 compress crc32 deflate gzclose gzlib gzread gzwrite infback inffast inflate inftrees trees uncompr zutil".split()
PROGRAMS = ("example", "infcover", "minigzip")
CLANG = ["xcrun", "clang", "-arch", "arm64", "-mmacosx-version-min=13.0"]


def build(directory, compiler, src):
    directory.mkdir()
    paths = [src / f"{name}.c" for name in LIBRARY]
    paths.extend(src / "test" / f"{name}.c" for name in PROGRAMS)
    paths.append(ROOT / "tests/zlib_roundtrip.c")
    subprocess.run([*compiler, "-DHAVE_UNISTD_H", "-D_LARGEFILE64_SOURCE=1",
                    "-I", src, "-c", *paths], cwd=directory, check=True, timeout=360)
    objects = [directory / f"{name}.o" for name in LIBRARY]
    symbols = subprocess.check_output(["xcrun", "nm", "-gjU", *objects], text=True, timeout=30)
    return sorted(line for line in symbols.splitlines() if line.startswith("_"))


def partial_link(directory, compiler, src, expected):
    directory.mkdir()
    units = [src / f"{name}.c" for name in LIBRARY]
    result = subprocess.run([*compiler, "-DHAVE_UNISTD_H", "-D_LARGEFILE64_SOURCE=1",
                             "-I", src, "--batch-size", "4", "--stats", "-r", *units, "-o", "zlib.o"],
                            cwd=directory, check=True, timeout=360, text=True, stderr=subprocess.PIPE)
    if "partial link |" not in result.stderr:
        raise SystemExit("zlib did not use the partial linker")
    exports = subprocess.check_output(["xcrun", "nm", "-gjU", directory / "zlib.o"], text=True, timeout=30)
    if sorted(exports.splitlines()) != expected:
        raise SystemExit("zlib export mismatch in combined object")
    print(f"ok   partial link of {len(units)} zlib inputs, {len(expected)} exported definitions", flush=True)


def library_objects(folder):
    if folder.name == "partial":
        return [folder / "zlib.o"]
    return [folder / f"{name}.o" for name in LIBRARY]


def execute(path, *args, data=b""):
    result = subprocess.run([path, *args], cwd=path.parent, input=data, capture_output=True, timeout=60)
    if result.returncode:
        raise SystemExit(f"{path} exited {result.returncode}\n{result.stderr[:4096].decode(errors='replace')}")
    return result.stdout, result.stderr


def samples():
    rng = random.Random(431)
    noise = rng.getrandbits(1 << 19).to_bytes(65536, "little")
    block = (b"CMetal" * 4096 + noise + bytes(3054)) * 12
    return [noise[:n] for n in (0, 1, 63, 64, 65, 32767, 32768, 65535, 65536)] + [block[:(1 << 20) + 17]]


def check_streams(data, packet):
    crc, adler = struct.unpack_from("<QQ", packet)
    if (crc, adler) != (zlib.crc32(data), zlib.adler32(data)):
        raise SystemExit(f"checksum mismatch for {len(data)} bytes")
    at = 16
    for level in (0, 1, 6, 9):
        size, = struct.unpack_from("<Q", packet, at)
        at += 8
        stream = packet[at:at + size]
        if len(stream) != size or zlib.decompress(stream) != data:
            raise SystemExit(f"invalid compressed data at level {level} for {len(data)} bytes")
        at += size
    if at != len(packet):
        raise SystemExit("unexpected trailing bytes")


DYLIB = "libz-metal.1.dylib"


def shared_library(folder, linker, exports):
    objects = library_objects(folder)
    path = folder / DYLIB
    subprocess.run([*linker, "-dynamiclib", "-install_name", "@rpath/" + DYLIB, "-current_version", "1.3.1",
                    "-compatibility_version", "1", *objects, "-o", path], check=True, timeout=60)
    symbols = subprocess.check_output(["xcrun", "nm", "-gjU", path], text=True, timeout=30)
    if sorted(symbols.splitlines()) != exports:
        raise SystemExit(f"unexpected exports from {path}")


def check_drivers(folder, driver, library, inputs, linker, shared):
    directory = folder / (f"{driver}-{library}" + ("-shared" if shared else ""))
    directory.mkdir()
    if shared:
        objects = [folder / library / DYLIB, "-rpath", "@loader_path/../" + library]
    else:
        objects = library_objects(folder / library)
    for program in (*PROGRAMS, "zlib_roundtrip"):
        subprocess.run([*linker, folder / driver / f"{program}.o", *objects, "-o", program],
                       cwd=directory, check=True, timeout=60)
    if shared:
        loads = subprocess.check_output(["xcrun", "otool", "-L", directory / "zlib_roundtrip"],
                                        text=True, timeout=30)
        if "@rpath/" + DYLIB not in loads:
            raise SystemExit("driver did not load the test library")
    output = {}
    for program in ("example", "infcover"):
        output[program] = execute(directory / program)
    if b"inflate with dictionary: hello, hello!" not in output["example"][0] or \
            b"inflate_table not enough errors" not in output["infcover"][1]:
        raise SystemExit("upstream driver did not finish its checks")
    data = inputs[-1]
    out = execute(directory / "minigzip", data=data)
    output["minigzip"] = out
    if out[1] or gzip.decompress(out[0]) != data or execute(directory / "minigzip", "-d", data=out[0]) != (data, b""):
        raise SystemExit("minigzip round trip failed")
    for data in inputs:
        packet, err = execute(directory / "zlib_roundtrip", data=data)
        if err:
            raise SystemExit(err)
        check_streams(data, packet)
        output[f"compress2({len(data)})"] = packet
    return output


def check_make(folder, src, cc, mode):
    # zlib's configure script uses unquoted source paths. Keep a relative
    # alias inside the out-of-tree build even if ZLIB_SRC contains spaces.
    folder.mkdir()
    (folder / "source").symlink_to(src, target_is_directory=True)
    env = dict(os.environ, CC="clang")
    subprocess.run(["/bin/sh", "source/configure", "--static"], env=env, cwd=folder,
                   stdout=subprocess.PIPE, check=True, timeout=90)
    # The generated Makefile assigns CC explicitly, so pass it as a Make
    # variable. No source, build rule or configured header is patched.
    command = ('exec /usr/bin/make -j8 "CC=$CC" '
               '"CFLAGS=-O1 -DHAVE_UNISTD_H -D_LARGEFILE64_SOURCE=1 -I. -Isource" teststatic')
    result = subprocess.run([cc, mode, "--stats", "--build", "/bin/sh", "-c", command],
                            cwd=folder, text=True, capture_output=True, timeout=600)
    counts = re.search(r"build \| (\d+) requests, (\d+) objects in (\d+) shared batches, (\d+) retries",
                       result.stderr)
    if (result.returncode or "*** zlib test OK ***" not in result.stdout or not counts or
            int(counts[1]) < len(LIBRARY) + 4 or int(counts[4]) != 0):
        raise SystemExit(f"zlib teststatic failed\n{result.stdout[-1024:]}\n{result.stderr[-1024:]}")
    print(f"ok   upstream Make teststatic, {counts[0]}", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_mutually_exclusive_group(required=True)
    modes.add_argument("--cpu", action="store_true")
    modes.add_argument("--verify", action="store_true")
    args = parser.parse_args()
    src = Path(os.getenv("ZLIB_SRC", ROOT / "build/upstream/zlib-1.3.1")).resolve()
    if not (src / "test/infcover.c").is_file():
        parser.error(f"missing zlib at {src}. Run make fetch-zlib or set ZLIB_SRC.")
    cc = Path(os.getenv("CMETAL", ROOT / "build/cmetal")).resolve()
    mode = "--verify" if args.verify else "--cpu"
    print(f"Testing {src} with {cc.name} {mode}", flush=True)
    with tempfile.TemporaryDirectory(prefix="cmetal-zlib-") as tmp:
        root = Path(tmp)
        expected = build(root / "clang", [*CLANG, "-std=c99", "-O2"], src)
        actual = build(root / "cmetal", [cc, mode, "--repeat", "2"], src)
        if not expected or actual != expected:
            raise SystemExit(f"library exports differ: {sorted(set(actual) ^ set(expected))}")
        print(f"ok   {len(LIBRARY)} zlib objects, {len(actual)} exported definitions", flush=True)
        check_make(root / "make", src, cc, mode)
        inputs = samples()
        oracle = None
        tools = {"clang": CLANG, "cmetal": [cc]}
        partial_link(root / "partial", [cc, mode], src, expected)
        libraries = {**tools, "partial": [cc]}
        for library, linker in libraries.items():
            shared_library(root / library, linker, expected)
        for shared in (False, True):
            for driver, linker in tools.items():
                for library in libraries:
                    outputs = check_drivers(root, driver, library, inputs, linker if shared else CLANG, shared)
                    if oracle is None:
                        oracle = outputs
                    kind = "dylib" if shared else "objects"
                    for name, output in outputs.items():
                        if output != oracle[name]:
                            raise SystemExit(f"{driver} driver with {library} {kind} differs from Clang for {name}")
                    print(f"ok   {driver} drivers / {library} {kind}, example, infcover, minigzip, "
                          f"{len(inputs) * 4} exact streams and checksums", flush=True)


if __name__ == "__main__":
    main()
