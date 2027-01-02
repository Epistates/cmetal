"""Compile an arm64 C host, call Foundation and check a real Metal scan."""
import argparse
import os
from pathlib import Path
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = ROOT / "examples/metal"
LINK = ["-framework", "Foundation", "-framework", "Metal", "-lobjc"]
RUNTIME = r"""
#include <objc/objc.h>
#include <objc/runtime.h>
#include <objc/message.h>
#include <string.h>

typedef struct { unsigned long start, length; } Range;
typedef id (*Get)(id, SEL);
typedef id (*Make)(id, SEL, const char *);
typedef Range (*Find)(id, SEL, id);
typedef id (*Box)(id, SEL, double);
typedef double (*Unbox)(id, SEL);
typedef void (*Drain)(id, SEL);

int main(void) {
    Class c = objc_getClass("NSString");
    SEL make = sel_registerName("stringWithUTF8String:");
    if (c == Nil || c != objc_lookUpClass("NSString") || objc_lookUpClass("NoSuchCMetalClass") ||
        strcmp(class_getName(c), "NSString") || strcmp(sel_getName(make), "stringWithUTF8String:") ||
        !sel_isEqual(make, sel_registerName(sel_getName(make)))) return 1;
    Class meta = object_getClass((id)c);
    if (!object_isClass((id)c) || !class_isMetaClass(meta) || class_isMetaClass(c) ||
        meta != objc_getMetaClass("NSString") || !class_respondsToSelector(meta, make) ||
        !class_getSuperclass(c) || !class_getInstanceSize(c)) return 2;
    id pool = ((Get)objc_msgSend)((id)objc_getClass("NSAutoreleasePool"), sel_registerName("new"));
    id s = ((Make)objc_msgSend)((id)c, make, "apple silicon");
    id sub = ((Make)objc_msgSend)((id)c, make, "silicon");
    if (s == nil || object_isClass(s) != NO || !object_getClassName(s)) return 3;
    Range r = ((Find)objc_msgSend)(s, sel_registerName("rangeOfString:"), sub);
    id n = ((Box)objc_msgSend)((id)objc_getClass("NSNumber"), sel_registerName("numberWithDouble:"), 12.75);
    double d = ((Unbox)objc_msgSend)(n, sel_registerName("doubleValue"));
    ((Drain)objc_msgSend)(pool, sel_registerName("drain"));
    return r.start != 6 || r.length != 7 || d != 12.75 || YES != 1;
}
"""


def inputs(folder):
    files = []
    expected = []
    pattern = b"\x00\nx\n\n\r\n" + bytes(range(256)) + b"\x80"
    for size in (0, 1, 2, 31, 32, 33, 255, 256, 257, 65535, 65536, 65537, 1048583, 16777216):
        path = folder / f"case {size}.bin"
        data = (pattern * (size // len(pattern) + 1))[:size]
        path.write_bytes(data)
        n, dispatches = size + 1, 1
        while n > 256:
            n = (n + 255) // 256
            dispatches += 2
        line = data.count(b"\n") + 1
        files.append(path)
        expected.append(f"{path}: {size} bytes, EOF on line {line}, {dispatches} dispatches\n")
    return files, "".join(expected)


def check(folder, mode):
    cc = Path(os.getenv("CMETAL", ROOT / "build/cmetal")).resolve()
    sdk = subprocess.check_output(["xcrun", "--sdk", "macosx", "--show-sdk-path"], text=True).strip()
    lib = folder / "scan test.metallib"
    subprocess.run(["/bin/sh", ROOT / "scripts/metal-tool.sh", "metal", "-std=metal3.0",
                    "-mmacosx-version-min=13.0", "-isysroot", sdk, f"-fmodules-cache-path={folder}/cache",
                    "-Wall", "-Werror", EXAMPLE / "line_numbers.metal", "-o", lib], check=True, timeout=120)
    runtime = folder / "runtime.c"
    runtime.write_text(RUNTIME)
    files, expected = inputs(folder)
    large = folder / "too-large"
    with large.open("wb") as f:
        f.truncate(16777217)
    device = None
    compilers = [("clang", ["xcrun", "clang", "-arch", "arm64", "-O2", "-Wall", "-Wextra", "-Werror"])]
    for opt in ("-O0", "-O1", "-O2", "-O3"):
        compilers.append((f"{opt} Apple linker", [cc, mode, opt]))
        compilers.append((f"{opt} Metal linker", [cc, mode, opt, "-fuse-ld=metal"]))
    for label, compiler in compilers:
        for source in (runtime, EXAMPLE / "line_numbers.c"):
            exe = folder / source.stem
            subprocess.run([*compiler, "-std=c11", source, *LINK, "-o", exe], check=True, timeout=300)
            if source == runtime:
                subprocess.run([exe], check=True, timeout=30)
        standalone = folder / "embedded"
        subprocess.run([*compiler, "-std=c23", f"--embed-dir={folder}", f'-DEMBED_LIBRARY="{lib.name}"',
                        EXAMPLE / "line_numbers.c", *LINK, "-o", standalone], check=True, timeout=300)
        assert lib.read_bytes() in standalone.read_bytes(), label
        # Make it impossible to load the external .metallib while this
        # process is running. Both programs must scan the same inputs.
        hidden = lib.rename(folder / "moved")
        try:
            embedded = subprocess.run([standalone, *files], text=True, capture_output=True, timeout=120)
        finally:
            hidden.rename(lib)
        result = subprocess.run([exe, lib, *files], text=True, capture_output=True, timeout=120)
        if device is None:
            device = result.returncode != 1 or "no Metal device available" not in result.stderr
        if not device and mode == "--cpu":
            for check_result in (result, embedded):
                assert check_result.returncode == 1 and "no Metal device available" in check_result.stderr, check_result
            print(f"ok   {label} runtime and Foundation calls, both Metal hosts linked (no device)")
            continue
        assert result.returncode == 0 and result.stdout == expected, result
        assert embedded.returncode == 0 and embedded.stdout == expected, embedded
        invalid = subprocess.run([exe, lib, large, files[0]], text=True, capture_output=True, timeout=30)
        assert invalid.returncode == 1 and "at most 16 MiB" in invalid.stderr, invalid
        assert invalid.stdout == expected.splitlines(keepends=True)[0], invalid
        missing = folder / "missing.metallib"
        bad = subprocess.run([exe, missing, files[0]], text=True, capture_output=True, timeout=30)
        assert bad.returncode == 1 and str(missing) in bad.stderr, bad
        print(f"ok   {label} external and embedded Metal libraries, {len(files)} inputs, all byte positions through 16 MiB")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_mutually_exclusive_group(required=True)
    modes.add_argument("--cpu", dest="mode", action="store_const", const="--cpu")
    modes.add_argument("--verify", dest="mode", action="store_const", const="--verify")
    with tempfile.TemporaryDirectory(prefix="cmetal-host-") as tmp:
        check(Path(tmp), parser.parse_args().mode)
