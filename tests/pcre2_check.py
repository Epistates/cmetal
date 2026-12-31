"""Build all three PCRE2 interpreters and run their own regression drivers."""
import argparse
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
CLANG = ["xcrun", "clang", "-arch", "arm64"]
WIDTHS = (8, 16, 32)
HAVE = ("ASSERT_H DIRENT_H INTTYPES_H LIMITS_H STDATOMIC_H STDINT_H STDIO_H STDLIB_H "
        "STRINGS_H STRING_H SYS_STAT_H SYS_TYPES_H UNISTD_H WCHAR_H").split()


def run(directory, args, env=None, timeout=120):
    result = subprocess.run(args, cwd=directory, env=env, capture_output=True, timeout=timeout)
    if result.returncode:
        details = (result.stdout[-1600:] + result.stderr[-2000:]).decode(errors="replace")
        raise SystemExit(f"{args[:5]} in {directory} returned {result.returncode}\n{details}")
    return result.stdout


def inputs(src, output):
    # Use the generic headers and table from the release, not a generated
    # configuration tied to just one of the two compilers.
    source = src / "src"
    for name in ("config.h", "pcre2.h"):
        shutil.copyfile(source / (name + ".generic"), output / name)
    table = output / "pcre2_chartables.c"
    shutil.copyfile(source / (table.name + ".dist"), table)
    makefile = (src / "Makefile.am").read_text()
    common = makefile.split("\nCOMMON_SOURCES =", 1)[1].split("\n\n", 1)[0]
    units = [src / f for f in re.findall(r"src/pcre2_\w+\.c\b", common)]
    if len(set(units)) != 30 or len(units) != 30 or not all(f.is_file() for f in units):
        raise SystemExit("Unexpected PCRE2 library source list")
    # JIT and shell callouts stay disabled. Test the C interpreter and DFA.
    flags = ["-std=c11", "-O1", "-DHAVE_CONFIG_H", "-DPCRE2_STATIC", "-DSUPPORT_UNICODE",
             *(f"-DSUPPORT_PCRE2_{n}" for n in WIDTHS), *(f"-DHAVE_{name}" for name in HAVE),
             "-I", output, "-I", source]
    return [table, *units], flags


def compile_all(src, directory, units, flags, compiler):
    directory.mkdir()
    cc = [*(compiler or [*CLANG, "-w"]), *flags]
    images, exports = [], []
    for width in WIDTHS:
        batch = directory / str(width)
        batch.mkdir()
        library = directory / f"libpcre2-{width}.a"
        args = [*cc, f"-DPCRE2_CODE_UNIT_WIDTH={width}"]
        if compiler:
            run(batch, [*args, "--batch-size", "6", "--emit-archive", library, *units], timeout=480)
        else:
            run(batch, [*args, "-c", *units])
            run(batch, ["xcrun", "libtool", "-static", "-D", "-arch_only", "arm64", "-o", library,
                        *(f.with_suffix(".o").name for f in units)])
        images.append(library)
        names = run(batch, ["xcrun", "nm", "-gjU", library]).splitlines()
        exports.append(sorted(s for s in names if s.startswith(b"_")))
        run(batch, [*args, "-c", ROOT / "tests/pcre2_unicode.c"])
    run(directory, [*cc, "-DPCRE2_CODE_UNIT_WIDTH=8", "-c", src / "src/pcre2posix.c"])
    run(directory, [*cc, "-c", src / "src/pcre2test.c", src / "src/pcre2grep.c"], timeout=480)
    return images, exports


def exercise(src, directory, programs, libraries):
    directory.mkdir()
    run(directory, [*CLANG, programs / "pcre2test.o", programs / "pcre2posix.o", *libraries,
                    "-o", "pcre2test"])
    run(directory, [*CLANG, programs / "pcre2grep.o", libraries[0], "-o", "pcre2grep"])
    for width, library in zip(WIDTHS, libraries):
        run(directory, [*CLANG, programs / str(width) / "pcre2_unicode.o", library, "-o", "unicode"])
        run(directory, ["./unicode"])
    env = dict(os.environ, LC_ALL="C", srcdir=str(src), pcre2test=str(directory / "pcre2test"),
               pcre2grep=str(directory / "pcre2grep"), MESON_EXE_WRAPPER="", testdatatar="")
    # Both upstream drivers compare output files to the release fixtures.
    engine = run(directory, [sys.executable, "-B", src / "RunTest.py"], env)
    grep = run(directory, [sys.executable, "-B", src / "RunGrepTest.py"], env)
    if (b"All tests passed." not in engine or b"Testing pcre2grep UTF-8 features" not in grep or
            any(f"Testing {width}-bit library".encode() not in engine for width in WIDTHS)):
        raise SystemExit(f"Incomplete PCRE2 test coverage in {directory}")
    # Include the separate "OK with DFA" lines. Locale-dependent
    # groups may be unavailable on a particular macOS installation.
    count = sum(line.startswith(b"  OK") for line in engine.splitlines())
    if len(re.findall(rb"(?m)^Test 27: [^\n]*\n  OK", engine)) != 3:
        raise SystemExit("Missing Unicode property groups")
    print(f"ok   {directory.name}, {count} upstream groups, pcre2grep, capture offsets and substitutions",
          flush=True)
    return engine, grep


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--cpu", action="store_true")
    modes.add_argument("--verify", action="store_true")
    args = parser.parse_args()
    src = Path(os.getenv("PCRE2_SRC", ROOT / "build/upstream/pcre2-10.50")).resolve()
    if not (src / "RunTest.py").is_file() or not (src / "src/config.h.generic").is_file():
        parser.error(f"Missing PCRE2 10.50 release at {src}. Run make fetch-pcre2 or set PCRE2_SRC.")
    cc = Path(os.getenv("METALC", ROOT / "build/metalc")).resolve()
    mode = "--verify" if args.verify else "--cpu"
    print(f"Testing {src} with {cc.name} {mode}", flush=True)
    with tempfile.TemporaryDirectory(prefix="metalc-pcre2-") as tmp:
        root = Path(tmp)
        units, flags = inputs(src, root)
        builds = {"clang": None, "metalc": [cc, mode]}
        libs = {}
        for name, compiler in builds.items():
            libs[name], symbols = compile_all(src, root / name, units, flags, compiler)
            if name == "clang":
                expected = symbols
            elif symbols != expected or not all(symbols):
                raise SystemExit("PCRE2 library export mismatch")
        print(f"ok   PCRE2, {len(units)} files per width, {sum(map(len, expected))} matching exports", flush=True)
        reference = None
        for caller in builds:
            for library in builds:
                results = exercise(src, root / (caller + "-" + library), root / caller, libs[library])
                if reference is None:
                    reference = results
                elif reference != results:
                    raise SystemExit(f"PCRE2 test logs differ for {caller} programs and {library} libraries")


if __name__ == "__main__":
    main()
