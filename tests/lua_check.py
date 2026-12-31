"""Build Lua and luac, compare bytecode and run Lua's upstream portable user tests."""
import argparse
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]
UPSTREAM = ROOT / "build/upstream"
CLANG = ["xcrun", "clang", "-arch", "arm64"]
DRIVERS = ("lua", "luac")


def compile_all(out, compiler, src, files):
    out.mkdir()
    subprocess.run([*compiler, "-DLUA_USE_POSIX", "-DLUA_USE_JUMPTABLE=0", "-I", src, "-c", *files],
                   cwd=out, check=True, timeout=480)
    objects = sorted(out.glob("*.o"))
    if len(objects) != len(files):
        raise SystemExit("missing Lua objects")
    symbols = subprocess.check_output(["xcrun", "nm", "-gjU", *objects], text=True, timeout=30)
    return sorted(line for line in symbols.splitlines() if line.startswith("_"))


def link(out, drivers, library, vm=None):
    out.mkdir()
    objects = sorted(p for p in library.glob("*.o") if p.stem not in DRIVERS)
    if vm is not None:
        objects[objects.index(library / "lvm.o")] = vm
    for program in DRIVERS:
        subprocess.run([*CLANG, drivers / (program + ".o"), *objects, "-o", out / program],
                       check=True, timeout=60)


def execute(directory, program, *args, timeout=60):
    result = subprocess.run([program, *args], cwd=directory, capture_output=True, timeout=timeout)
    if result.returncode:
        print(result.stdout[-1024:].decode(errors="replace"))
        print(result.stderr[-1024:].decode(errors="replace"))
        raise SystemExit(f"{program} exited {result.returncode}")
    return result.stdout


def user_suite(program, tests):
    # all.lua creates and removes test files. Never run it in the checkout.
    work = program.parent / "user-tests"
    shutil.copytree(tests, work)
    output = execute(work, program, "-E", "-e", "_U=true", "all.lua", timeout=240)
    # Finalizers may print a closing-state marker after the last assertion.
    if b"final OK !!!" not in output.splitlines():
        print(output[-1024:].decode(errors="replace"))
        raise SystemExit(f"{program} did not complete the Lua user suite")
    print(f"ok   {program.parent.name} portable user suite, final OK", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_mutually_exclusive_group(required=True)
    modes.add_argument("--cpu", action="store_true")
    modes.add_argument("--verify", action="store_true")
    args = parser.parse_args()
    src = Path(os.getenv("LUA_SRC", UPSTREAM / "lua-5.4.7/src")).resolve()
    tests = Path(os.getenv("LUA_TESTS", UPSTREAM / "lua-5.4.7-tests")).resolve()
    if not (src / "luac.c").is_file() or not (tests / "all.lua").is_file():
        parser.error("Run make fetch-lua or set LUA_SRC to the src directory and LUA_TESTS to the Lua tests.")
    files = sorted(src.glob("*.c"))
    names = sorted(p.name for p in tests.glob("*.lua"))
    cc = Path(os.getenv("CMETAL", ROOT / "build/cmetal")).resolve()
    mode = "--verify" if args.verify else "--cpu"
    print(f"Testing {src} with {cc.name} {mode}", flush=True)
    with tempfile.TemporaryDirectory(prefix="cmetal-lua-") as tmp:
        root = Path(tmp)
        clang, cmetal = root / "clang", root / "cmetal"
        expected = compile_all(clang, [*CLANG, "-std=c99", "-O2"], src, files)
        actual = compile_all(cmetal, [cc, mode, "--repeat", "2"], src, files)
        if not expected or actual != expected:
            raise SystemExit(f"symbol mismatch: {sorted(set(expected) ^ set(actual))}")
        print(f"ok   {len(files)} Lua objects, {len(actual)} exported definitions", flush=True)
        binaries = []
        for driver, library in ((clang, clang), (clang, cmetal), (cmetal, clang), (cmetal, cmetal)):
            out = root / f"{driver.name}-{library.name}"
            link(out, driver, library)
            binaries.append(out)

        # Replace only the interpreter object to exercise the computed
        # goto path. Keep both the switch objects and the upstream header.
        entries = sum(line.lstrip().startswith("&&L_OP_") for line in (src / "ljumptab.h").read_text().splitlines())
        for tag, compiler, library in (("clang", [*CLANG, "-O2"], clang),
                                       ("plain", [cc, mode, "-O0"], clang),
                                       ("cmetal", [cc, mode, "-O1"], cmetal)):
            vm = root / f"vm-{tag}.o"
            subprocess.run([*compiler, "-std=gnu99", "-DLUA_USE_POSIX", "-DLUA_USE_JUMPTABLE=1",
                            "-I", src, "-c", src / "lvm.c", "-o", vm], check=True, timeout=480)
            if tag != "clang":
                reloc = subprocess.check_output(["xcrun", "otool", "-rv", vm], text=True, timeout=30)
                actual = sum("UNSIGN" in line and line.rstrip().endswith("_luaV_execute")
                             for line in reloc.splitlines())
                if not entries or actual != entries:
                    raise SystemExit(f"{tag} label table has {actual} relocations for {entries} opcodes")
            out = root / f"threaded-{tag}"
            link(out, library, library, vm)
            binaries.append(out)
        print(f"ok   Lua computed goto, all {entries} opcode label relocations at -O0 and -O1", flush=True)

        out = root / "metal-linked"
        out.mkdir()
        for driver in DRIVERS:
            units = [f for f in files if f.stem not in DRIVERS or f.stem == driver]
            subprocess.run([cc, mode, "-std=gnu99", "-O2", "-fuse-ld=metal", "-DLUA_USE_POSIX",
                            "-DLUA_USE_JUMPTABLE=1", "-I", src, *units, "-o", out / driver],
                           check=True, timeout=480)
            subprocess.run(["xcrun", "dyld_info", "-validate_only", out / driver],
                           check=True, timeout=30)
        binaries.append(out)

        # Use identical relative source names in the debug records.
        for folder in binaries:
            execute(tests, folder / "luac", "-o", folder / "all.luac", *names)
            if (folder / "all.luac").read_bytes() != (binaries[0] / "all.luac").read_bytes():
                raise SystemExit(f"{folder.name} bytecode differs from Clang")
        size = (binaries[0] / "all.luac").stat().st_size
        print(f"ok   identical {size} bytes of luac output for {len(names)} scripts in {len(binaries)} builds", flush=True)

        # Exercise binary chunk interchange separately from text loading.
        work = root / "exchange"
        work.mkdir()
        (work / "reader.lua").write_text("""
local f = coroutine.wrap(function ()
    for i=1,32 do coroutine.yield(i*i) end
end)
local t = {}
for i=1,32 do t[i] = f() end
local ok, value = pcall(function() error("expected") end)
assert(not ok and value:match("expected"))
assert(string.unpack("<i8",string.pack("<i8",math.maxinteger))==math.maxinteger)
local total = 0
for i=1,32 do total=total+t[i] end
print(_VERSION, total)
""")
        for writer in (binaries[0], binaries[-1]):
            execute(work, writer / "luac", "-s", "-o", "reader.luac", "reader.lua")
            for reader in binaries:
                result = execute(work, reader / "lua", "-E", "reader.luac")
                if result != b"Lua 5.4\t11440\n":
                    raise SystemExit(f"{writer.name} -> {reader.name} returned {result!r}")
        print("ok   exchanged bytecode across Clang and CMetal interpreters and libraries", flush=True)
        for folder in (binaries[0], *binaries[3:]):
            user_suite(folder / "lua", tests)


if __name__ == "__main__":
    main()
