"""Compare arm64 __text bytes using identical source lists and compilation flags."""
import argparse
import os
import re
from pathlib import Path
import struct
import subprocess
import tempfile

import sqlite_check
import zlib_check
import zstd_check

ROOT = Path(__file__).resolve().parents[1]
UPSTREAM = ROOT / "build/upstream"


def inputs():
    src = Path(os.getenv("ZLIB_SRC", UPSTREAM / "zlib-1.3.1")).resolve()
    yield "zlib", ["-DHAVE_UNISTD_H", "-D_LARGEFILE64_SOURCE=1", "-I", src], [
        src / f"{name}.c" for name in zlib_check.LIBRARY]
    src = Path(os.getenv("LUA_SRC", UPSTREAM / "lua-5.4.7/src")).resolve()
    yield "Lua", ["-DLUA_USE_POSIX", "-I", src], sorted(src.glob("*.c"))
    src = Path(os.getenv("SQLITE_SRC", UPSTREAM / "sqlite-amalgamation-3470200")).resolve()
    yield "SQLite", [*sqlite_check.FLAGS, "-I", src], [src / "sqlite3.c"]
    src = Path(os.getenv("ZSTD_SRC", UPSTREAM / "zstd-1.5.6")).resolve() / "lib"
    yield "Zstd", [*zstd_check.FLAGS, "-I", src, "-I", src / "common"], sorted(
        p for p in src.glob("*/*.c") if p.parent.name != "legacy")


def text_section(path):
    data = path.read_bytes()
    magic, arch, _, kind, commands = struct.unpack_from("<5I", data)
    assert (magic, arch, kind) == (0xfeedfacf, 0x100000c, 1), path
    at = 32
    for _ in range(commands):
        cmd, length = struct.unpack_from("<II", data, at)
        if cmd == 0x19:  # LC_SEGMENT_64
            count, = struct.unpack_from("<I", data, at + 64)
            for i in range(count):
                section = at + 72 + i * 80
                if data[section:section+7] == b"__text\0":
                    size, offset = struct.unpack_from("<QI", data, section + 40)
                    assert offset + size <= len(data) and size % 4 == 0, path
                    return data[offset:offset + size]
        at += length
    raise AssertionError(f"no __text in {path}")


def measure(compiler, options, directory, flags, files):
    directory.mkdir()
    result = subprocess.run([*compiler, "-O1", *options, *flags, "-c", *files], cwd=directory,
                            stderr=subprocess.PIPE, text=True, timeout=900)
    if result.returncode:
        raise SystemExit(result.stderr)
    sections = [text_section(directory / f.with_suffix(".o").name) for f in files]
    # ADR x15, .+12 / ADD x15, x15, w8, UXTW #2 / BR x15
    dispatch = struct.pack("<3I", 0x1000006f, 0x8b2849ef, 0xd61f01e0)
    if any(level in options for level in ("-O1", "-O2", "-O3")):
        counts = re.findall(r"(\d+) constant folds, (\d+) dead stores", result.stderr)
        assert bool(counts) == ("-O1" not in options), result.stderr
        sites = tuple(sum(map(int, col)) for col in zip(*counts))
    elif "--stats" in options:
        counts = re.findall(r"(\d+) tail calls?\b", result.stderr)
        assert counts, result.stderr
        sites = sum(map(int, counts))
    else:
        sites = sum(s.count(dispatch) for s in sections)
    return [len(section) for section in sections], sites


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--verify", action="store_true")
    mode.add_argument("--cpu", action="store_true")
    comparison = parser.add_mutually_exclusive_group()
    comparison.add_argument("--baseline", type=Path,
                            help="compare -O1 against an earlier CMetal executable running its CPU passes")
    comparison.add_argument("--tail-calls", action="store_true",
                            help="compare -O1 with and without sibling call optimization")
    comparison.add_argument("--levels", action="store_true", help="compare adjacent levels from -O1 through -O3")
    args = parser.parse_args()
    cc = Path(os.getenv("CMETAL", ROOT / "build/cmetal")).resolve()
    compiler = [cc, "--verify" if args.verify else "--cpu"]
    with tempfile.TemporaryDirectory(prefix="cmetal-size-") as tmp:
        baseline = [args.baseline.resolve(), "--cpu"] if args.baseline else compiler
        options = ([], []) if args.baseline else (["-fno-jump-tables"], ["-fjump-tables"])
        headings = "    old     new" if args.baseline else "   tree   table"
        label = "tables"
        if args.tail_calls:
            options = (["--stats", "-fno-optimize-sibling-calls"], ["--stats", "-foptimize-sibling-calls"])
            headings, label = "    off      on", " sites"
        elif args.levels:
            options = [["--stats", level] for level in ("-O1", "-O2", "-O3")]
            headings, label = "from to   before   after", " folds stores"
        print(f"project objects {headings}    delta   smaller equal larger {label}", flush=True)
        for name, flags, files in inputs():
            if not files or not all(p.is_file() for p in files):
                parser.error(f"missing {name} sources, see the README for fetch targets")
            before, old_sites = measure(baseline, options[0], Path(tmp) / (name + "-before"), flags, files)
            if not args.baseline:
                assert not old_sites
            for i, changes in enumerate(options[1:], start=1):
                after, sites = measure(compiler, changes, Path(tmp) / f"{name}-{i}", flags, files)
                info = " ".join(f"{n:6}" for n in sites) if args.levels else f"{sites:6}"
                deltas = [b - a for a, b in zip(before, after)]
                smaller = sum(d < 0 for d in deltas)
                larger = sum(d > 0 for d in deltas)
                step = f"-O{i} -O{i+1} " if args.levels else ""
                print(f"{name:7} {len(files):7} {step}{sum(before):7} {sum(after):7} {sum(deltas):+8} "
                      f"{smaller:9} {deltas.count(0):5} {larger:6} {info}", flush=True)
                before = after


if __name__ == "__main__":
    main()
