"""Link and boot freestanding arm64 images on Apple silicon."""
import argparse
import json
import os
from pathlib import Path
import shutil
import struct
import subprocess
import tempfile
import zlib

ROOT = Path(__file__).resolve().parents[1]
BOOT = ROOT / "examples/boot"
GUEST = [BOOT / "kernel.c", BOOT / "scan.c"]
PAGE = 16384
CC = Path(os.getenv("CMETAL", ROOT / "build/cmetal")).resolve()
CLANG = ["xcrun", "clang", "-arch", "arm64", "-Wall", "-Wextra", "-Werror", "-O2"]


def run(*args, failure=None):
    p = subprocess.run(args, text=True, capture_output=True, timeout=300)
    if failure is None:
        assert p.returncode == 0, (p.args, p.stdout, p.stderr)
    else:
        assert p.returncode == 1 and failure in p.stderr, (p.args, p.returncode, p.stderr)
    return p


def check_elf(image, base):
    raw = image.read_bytes()
    head = struct.unpack_from("<16sHHIQQQIHHHHHH", raw)
    magic, kind, arch, version, entry, ph, sh, flags, size, ps, pn, ss, sn, names = head
    assert magic == b"\x7fELF\x02\x01\x01" + bytes(9)
    assert (kind, arch, version, flags, size, ph, ps, ss, names) == (2, 183, 1, 0, 64, 64, 56, 64, sn - 1)
    assert 1 <= pn <= 3 and sh % 8 == 0 and sh + sn * ss == len(raw)
    end = 0
    segments = {}
    for i in range(pn):
        t, access, start, va, pa, file, mem, align = struct.unpack_from("<IIQQQQQQ", raw, ph + ps * i)
        assert t == 1 and access in (4, 5, 6) and access not in segments
        assert start == end and start % PAGE == 0 and va == pa == base + start
        assert align == PAGE and file <= mem and mem % PAGE == file % PAGE == 0
        assert start + file <= len(raw)
        end = start + mem
        segments[access] = (va, va + file, va + mem)
    assert segments[5][0] <= entry < segments[5][1] and entry % 4 == 0
    sections = [struct.unpack_from("<IIQQQQIIQQ", raw, sh + ss * i) for i in range(sn)]
    assert sections[0] == (0,) * 10

    def name_at(table, n):
        off, length = table[4:6]
        assert 0 <= n < length and off + length <= len(raw)
        return raw[off + n:raw.index(b"\0", off + n, off + length)].decode("ascii")

    byname = {name_at(sections[names], s[0]): s for s in sections[1:]}
    for s in sections[1:-3]:
        _, t, attrs, addr, off, length, _, _, alignment, _ = s
        if not attrs:
            assert name_at(sections[names], s[0]).startswith(".debug_")
            assert t == 1 and addr == 0 and off + length <= sh
            assert off >= max(loaded for _, loaded, _ in segments.values()) - base
            continue
        lo, loaded, limit = segments[{6: 5, 3: 6, 2: 4}[attrs]]
        assert alignment > 0 and addr % alignment == 0
        assert lo <= addr and addr + length <= limit
        if t == 1:
            assert addr + length <= loaded and addr == base + off
        else:
            assert t == 8 and attrs == 3
    sym = byname[".symtab"]
    assert sym[1] == 2 and sym[6] == sn - 2 and sym[9] == 24
    assert sections[sym[6]] == byname[".strtab"] and sections[names] == byname[".shstrtab"]
    assert raw[sym[4]:sym[4] + 24] == bytes(24)
    symbols = {}
    for i in range(1, sym[5] // 24):
        name, info, visibility, index, value, _ = struct.unpack_from("<IBBHQQ", raw, sym[4] + i * 24)
        assert 1 <= index < sn - 3 and (info >> 4 == 0) == (i < sym[7])
        s = sections[index]
        assert s[3] <= value <= s[3] + s[5]
        assert info & 15 == (2 if s[2] & 4 else 1)
        symbols[name_at(sections[sym[6]], name)] = (value, info, visibility)
    assert symbols["_start"][0] == entry
    return symbols, byname


def runners(cc, folder):
    hosts = []
    builds = [("clang", CLANG)]
    for opt in ("-O0", "-O1", "-O2", "-O3"):
        builds += [(opt + "-apple", [*cc, opt]), (opt + "-metal", [*cc, opt, "-fuse-ld=metal"])]
    for label, compiler in builds:
        host = folder / ("vm-" + label)
        run(*compiler, "-std=c11", BOOT / "run.c", "-framework", "Hypervisor", "-o", host)
        run("codesign", "--force", "-s", "-", "--entitlements", BOOT / "hypervisor.plist", host)
        run("codesign", "--verify", host)
        hosts.append(host)
    return hosts


def clang_guest(folder):
    lld = shutil.which("ld.lld") or next(Path("/opt/homebrew/opt").glob("lld*/bin/ld.lld"), None)
    if not lld:
        print("skip optional Clang ELF guest, ld.lld unavailable")
        return None
    script = folder / "reference.ld"
    script.write_text("""ENTRY(_start)
PHDRS {
    code PT_LOAD FLAGS(5);
    constant PT_LOAD FLAGS(4);
    data PT_LOAD FLAGS(6);
}
SECTIONS {
    . = 0x40000000;
    .text : { *(.text*) } :code
    . = ALIGN(16384);
    .rodata : { *(.rodata*) } :constant
    . = ALIGN(16384);
    .data : { *(.data*) } :data
    .bss (NOLOAD) : { *(.bss*) *(COMMON) } :data
}
""")
    objects = []
    for unit in GUEST:
        obj = folder / (unit.stem + ".o")
        run("xcrun", "clang", "-target", "aarch64-none-elf", "-std=c23", "-O2", "-ffreestanding",
            "-mno-outline-atomics", "-fno-stack-protector", f"--embed-dir={ROOT / 'src'}", "-c", unit, "-o", obj)
        objects.append(obj)
    guest = folder / "reference.elf"
    run(lld, "-z", "max-page-size=16384", "-T", script, *objects, "-o", guest)
    return guest


def expected(data, n):
    feeds = data.count(b"\n")
    bits = sum(bin(b).count("1") for b in data)
    value = (feeds << 32) | bits
    noun = "core" if n == 1 else "cores"
    line = f"EL1 boot, {n} {noun}, {len(data)} bytes, {feeds} line feeds, {bits} set bits\n"
    return line + returns(n, value)


def returns(n, value):
    return "".join(f"cpu {cpu} returned {value}\n" for cpu in range(n))


def multicore(cc, hosts, folder):
    data = (ROOT / "src/compiler.metal").read_bytes()
    guests = []
    for opt, base in (("-O0", 0x40000000), ("-O1", 0x40004000), ("-O2", 0x140000000), ("-O3", 0x150000000)):
        image = folder / (opt[1:] + ".elf")
        dep = image.with_suffix(".d")
        args = [*cc, opt, "-std=c23", "--stats", "--embed-dir", ROOT / "src", "--emit-elf", image,
                "-MD", "-MF", dep, *GUEST]
        args.append(f"--image-base={base:#x}")
        if opt in ("-O1", "-O2"):
            args.append("-g" if opt == "-O2" else "-gline-tables-only")
        p = run(*args, "--batch-size", "1")
        assert "ELF64 | 3 load segments" in p.stderr and "0 imports" in p.stderr, p.stderr
        symbols, byname = check_elf(image, base)
        assert "count_bytes" in symbols and "input" in symbols and ".bss" in byname
        if opt in ("-O1", "-O2"):
            assert {".debug_info", ".debug_line", ".debug_abbrev", ".debug_ranges"} <= byname.keys()
            run("xcrun", "dwarfdump", "--verify", image)
            for function, filename in (("_start", "kernel.c"), ("count_bytes", "scan.c")):
                address = symbols[function][0]
                lookup = run("xcrun", "dwarfdump", f"--lookup={address:#x}", image).stdout
                assert filename in lookup and function in lookup and "Line info" in lookup, lookup
        else:
            assert ".debug_info" not in byname
        raw = image.read_bytes()
        assert data in raw
        assert "compiler.metal" in dep.read_text() and "kernel.h" in dep.read_text()
        run(*args, "--batch-size", "2", "--repeat", "2")
        assert image.read_bytes() == raw
        guests.append(image)
    baseline = clang_guest(folder)
    if baseline:
        guests.append(baseline)
    checks = 0
    for guest in guests:
        for n in (1, 2, 4):
            output = expected(data, n)
            for host in hosts:
                result = run(host, guest, str(n))
                assert result.stdout == output, (host, guest, output, result)
                checks += 1
    print("ok   ELF64 structure, source lines for both files, identical bytes across batch sizes")
    print(f"ok   {checks} boots, {len(hosts)} hosts, {len(guests)} guests, 1/2/4 cores, "
          f"{len(data):,} embedded bytes and identical NEON counts")
    return guests[0]


def freestanding_zlib(cc, hosts, folder, root):
    data = ((ROOT / "src/compiler.metal").read_bytes() + bytes(range(256))) * 65
    resource = folder / "input.z"
    resource.write_bytes(zlib.compress(data, 6))
    names = "adler32 crc32 inffast inflate inftrees zutil".split()
    units = [root / (name + ".c") for name in names]
    image = folder / "zlib.elf"
    value = zlib.crc32(data) << 32 | len(data)
    checks = 0
    for opt in ("-O0", "-O1", "-O2", "-O3"):
        run(*cc, opt, "-std=c23", "-DZ_SOLO", "-I", root, "--embed-dir", folder,
            "--emit-elf", image, ROOT / "tests/boot_zlib.c", *units)
        symbols, sections = check_elf(image, 0x40000000)
        assert {"inflate", "inflateEnd", "crc32"} <= symbols.keys()
        assert sections[".bss"][5] > len(image.read_bytes())
        for host in (hosts[0], hosts[-1]):
            for n in (1, 4):
                result = run(host, image, str(n))
                assert result.stdout == returns(n, value), result
                checks += 1
    print(f"ok   {checks} zlib boots, 6 Z_SOLO sources, {len(data):,} bytes and CRC per core")


def linked_guest(cc, hosts, folder):
    mix = ROOT / "examples/mix"
    guest = folder / "mix-start.c"
    guest.write_text("""
#include "mix.h"
unsigned long _start(unsigned long id, unsigned long cores) {
    return mix_byte(17, (unsigned)cores);
}
""")
    image = folder / "mix.elf"
    result = run(*cc, "-O3", "--batch-size", "1", "--facts", "-I", mix, "--emit-elf", image,
                 guest, mix / "mix.c")
    assert json.loads(result.stdout.splitlines()[0])["cross_file_inlines"] == 1
    for n in (1, 4):
        for host in hosts:
            assert run(host, image, str(n)).stdout == returns(n, (17 ^ n) * 33)
    print("ok   cross-file ELF inlining on one and four cores")


def addresses(cc, hosts, folder):
    # A call and a function pointer resolve to the same strong definition.
    # The unaligned pointer carries into the high word at one load base.
    left = folder / "left.c"
    right = folder / "right.c"
    left.write_text(r"""
#if !defined(__ELF__) || __STDC_HOSTED__ || defined(__APPLE__) || defined(__MACH__) || defined(__DYNAMIC__)
#error wrong target
#endif
unsigned plus(unsigned);
_Alignas(4096) static unsigned char scratch[50000];
struct __attribute__((packed)) Record {
    char tag;
    unsigned char *at;
    unsigned (*call)(unsigned);
};
_Alignas(256) static struct Record table = { 5, scratch + 49999, plus };
__attribute__((weak)) unsigned plus(unsigned n) { return n - 1; }
__attribute__((visibility("hidden"))) unsigned long address(void) {
    return (unsigned long)table.at;
}
unsigned long _start(unsigned long id, unsigned long cores) {
    if (table.at != scratch + 49999 || *table.at || table.call != plus) return 1;
    *table.at = table.tag;
    if (table.call(5) != 6 || plus(5) != 6 || scratch[49999] != 5) return 2;
    return address();
}
""")
    right.write_text('unsigned plus(unsigned n){return n + 1;}\n')
    for base in (0xffff4000, 0x140000000, 0x7fff00000000):
        image = folder / "addresses.elf"
        run(*cc, "-O2", "--image-base", str(base), "--emit-elf", image, left, right)
        symbols, byname = check_elf(image, base)
        assert symbols["plus"][1] == 0x12 and symbols["address"][2] == 2
        assert not symbols["scratch"][0] % 4096 and not symbols["table"][0] % 256
        address = symbols["scratch"][0] + 49999
        offset = symbols["table"][0] - base
        pointer, callback = struct.unpack_from("<QQ", image.read_bytes(), offset + 1)
        assert pointer == address and callback == symbols["plus"][0]
        if base < (1 << 36):
            for host in (hosts[0], hosts[-1]):
                assert run(host, image).stdout == returns(1, address)
    print("ok   strong and weak definitions, visibility, aligned storage, packed pointers and 48-bit image addresses")


def invalid_links(cc, folder):
    source = folder / "problem.c"
    dest = folder / "protected.elf"
    dep = folder / "protected.d"
    dest.write_bytes(b"previous image")
    dep.write_text("previous rule")
    good = "int _start(void){return 42;}"
    for code, options, error in [
        ("int main(){return 42;}", [], "missing freestanding entry"),
        ("int _start = 3;", [], "missing freestanding entry"),
        ("extern void f(void); int _start(){ f(); return 42;}", [], "undefined freestanding symbol _f"),
        ("extern int x; int _start(){return x;}", [], "undefined freestanding symbol _x"),
        ("__attribute__((constructor)) void f(void){}" + good, [], "constructors"),
        (good, ["-lc"], "freestanding link"),
        (good, ["-framework", "Foundation"], "freestanding link"),
        (good, ["-c"], "freestanding link"),
        (good, ["-dynamiclib"], "freestanding link"),
        (good, ["-r"], "freestanding link"),
        (good, ["--image-base", "0x1000000000000"], "invalid image base"),
        (good, ["--image-base", "0"], "invalid image base"),
        (good, ["--image-base", "0x1001"], "invalid image base"),
        (good, ["--image-base=-16384"], "invalid image base"),
        (good, ["--image-base=0x4000x"], "invalid image base"),
        ("int a[32768];" + good, ["--image-base=0xffffffffc000"], "48-bit address"),
    ]:
        source.write_text(code)
        run(*cc, "--emit-elf", dest, "-MD", "-MF", dep, *options, source, failure=error)
        assert dest.read_bytes() == b"previous image" and dep.read_text() == "previous rule"
    source.write_text(good)
    run(*cc, "--image-base=0x10000", "-c", source, "-o", dest, failure="requires --emit-elf")
    run(*cc, "--emit-elf", source, source, failure="overwrite input")
    assert source.read_text() == good
    print("ok   ELF link errors preserve sources, images and dependency files")


def loader_errors(hosts, image, folder):
    # Reject invalid sizes, file mappings, permissions and entry points
    # before handing control to a virtual CPU.
    raw = image.read_bytes()
    bad = folder / "malformed.elf"
    for field, offset, value, message in [
        ("H", 18, 62, "AArch64 ELF64"),
        ("Q", 24, 0, "entry point"),
        ("Q", 32, (1 << 64) - 1, "AArch64 ELF64"),
        ("I", 64, 3, "dynamic linking"),
        ("I", 68, 7, "invalid load"),
        ("Q", 72, 1 << 48, "invalid load"),
        ("Q", 96, 1 << 48, "invalid load"),
        ("Q", 104, 1 << 48, "invalid load"),
    ]:
        data = bytearray(raw)
        struct.pack_into("<" + field, data, offset, value)
        bad.write_bytes(data)
        for host in (hosts[0], hosts[-1]):
            run(host, bad, failure=message)
    print("ok   both VM loaders reject invalid segments, permissions and entry points")


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    group = ap.add_mutually_exclusive_group(required=True)
    group.add_argument("--cpu", action="store_true")
    group.add_argument("--verify", action="store_true")
    ap.add_argument("--zlib", type=Path, default=ROOT / "build/upstream/zlib-1.3.1")
    args = ap.parse_args()
    cc = [CC, "--verify" if args.verify else "--cpu"]
    with tempfile.TemporaryDirectory(prefix="cmetal-boot-") as tmp:
        folder = Path(tmp)
        hosts = runners(cc, folder)
        image = multicore(cc, hosts, folder)
        loader_errors(hosts, image, folder)
        invalid_links(cc, folder)
        addresses(cc, hosts, folder)
        linked_guest(cc, hosts, folder)
        if (args.zlib / "zlib.h").is_file():
            freestanding_zlib(cc, hosts, folder, args.zlib)
        else:
            print("skip optional Z_SOLO guest, run make fetch-zlib to include it")


if __name__ == "__main__":
    main()
