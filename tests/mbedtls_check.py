"""Cross-link Mbed TLS's three upstream archives and run its offline self-test."""
import argparse
from collections import Counter
from itertools import product
import os
from pathlib import Path
import shlex
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]
CLANG = ["xcrun", "clang", "-arch", "arm64"]
COUNTS = {"libmbedcrypto.a": 79, "libmbedx509.a": 9, "libmbedtls.a": 11}


def run(args, cwd, timeout=90):
    result = subprocess.run(args, cwd=cwd, capture_output=True, timeout=timeout)
    if result.returncode:
        raise SystemExit(f"{args[:6]} exited {result.returncode}\n"
                         + (result.stdout + result.stderr)[-4096:].decode(errors="replace"))
    return result.stdout


def plan(src):
    # Use the release Makefile to pick the C files (including Everest) and
    # their archive order. Redirect all real builds to separate directories.
    lines = run(["make", "-nB", "VERBOSE=1", "CC=clang", "AR=ar"], src / "library")
    files, flags, libs = {}, set(), {}
    for line in lines.decode().splitlines():
        if line.startswith("clang "):
            args = shlex.split(line)
            file = Path(args[args.index("-c") + 1])
            name = Path(args[args.index("-o") + 1]).name
            if name != file.with_suffix(".o").name or name in files:
                raise SystemExit(f"Unexpected or duplicate object {name}")
            files[name] = file
            flags.add(tuple(arg for arg in args if arg.startswith(("-D", "-I", "-U"))))
        elif line.startswith("ar "):
            args = shlex.split(line)
            libs[args[2]] = [Path(obj).name for obj in args[3:]]
    if (len(flags) != 1 or {name: len(members) for name, members in libs.items()} != COUNTS
            or Counter(obj for members in libs.values() for obj in members) != Counter(files.keys())):
        raise SystemExit("Unexpected Mbed TLS 2.28.9 build plan")
    return list(files.values()), flags.pop(), libs


def exports(a):
    names = run(["xcrun", "nm", "-gjU", a], a.parent)
    return Counter(n for n in names.splitlines() if n.startswith(b"_"))


def build(src, work, cmetal):
    files, flags, libs = plan(src)
    native, metal = work / "clang", work / "cmetal"
    native.mkdir()
    # Keep include search paths relative to library/ in both builds.
    run([*cmetal, "--batch-size", "32", "--outdir", metal, *flags, *files],
        src / "library", timeout=600)
    for file in files:
        run([*CLANG, "-O2", *flags, "-c", file, "-o", native / file.with_suffix(".o").name],
            src / "library")
    for out, compiler in ((native, [*CLANG, "-O2"]), (metal, cmetal)):
        run([*compiler, "-Iinclude", "-D_FILE_OFFSET_BITS=64", "-c", "programs/test/selftest.c",
             "-o", out / "selftest.o"], src, timeout=180)
    for name, members in libs.items():
        run(["xcrun", "libtool", "-static", "-D", "-o", name, *members], native)
        run([*cmetal, "--emit-archive", name, *members], metal)
        expected = exports(native / name)
        actual = exports(metal / name)
        if not expected or actual != expected:
            raise SystemExit(f"{name} missing {expected-actual}, unexpected {actual-expected}")
        print(f"ok   {name}, {len(members)} objects, {sum(actual.values())} matching definitions", flush=True)
    return native, metal


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_mutually_exclusive_group(required=True)
    modes.add_argument("--cpu", action="store_true")
    modes.add_argument("--verify", action="store_true")
    args = parser.parse_args()
    src = Path(os.getenv("MBEDTLS_SRC", ROOT / "build/upstream/mbedtls-2.28.9")).resolve()
    if not (src / "programs/test/selftest.c").is_file():
        parser.error(f"Missing Mbed TLS 2.28.9 at {src}. Run make fetch-mbedtls or set MBEDTLS_SRC.")
    cc = Path(os.getenv("CMETAL", ROOT / "build/cmetal")).resolve()
    with tempfile.TemporaryDirectory(prefix="cmetal-mbedtls-") as directory:
        work = Path(directory)
        builds = build(src, work, [cc, "--verify" if args.verify else "--cpu"])
        expected = None
        for caller, crypto, x509, tls in product(builds, repeat=4):
            # Force-load even configuration-disabled translation units.
            exe = work / "-".join(p.name for p in (caller, crypto, x509, tls))
            run([*CLANG, "-Wl,-all_load", caller / "selftest.o", tls / "libmbedtls.a",
                 x509 / "libmbedx509.a", crypto / "libmbedcrypto.a", "-o", exe], work)
            output = run([exe, "--exclude", "timing"], work, timeout=180)
            if expected is None:
                if (b"Executed 26 test suites" not in output or b"Skip: timing" not in output
                        or b"[ All tests PASS ]" not in output):
                    raise SystemExit(f"Unexpected upstream self-test output {output[-300:]!r}")
                expected = output
            if output != expected:
                raise SystemExit(f"Self-test output differs from Clang in {exe.name}")
        print("ok   26 non-timing self-test suites, identical output across 16 caller/archive combinations")


if __name__ == "__main__":
    main()
