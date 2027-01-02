"""Run gpucc's original C99 or kernel feature suite from a neighboring checkout."""
import argparse
import os
from pathlib import Path
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]


def reference(kernel):
    root = Path(os.getenv("GPUCC", ROOT.parent / "reference/gpucc")).resolve()
    return root / "tests" / ("kernel_features_test.c" if kernel else "c99_torture.c")


def kernel_features(cc, mode, source, work):
    # Apple's Clang does not implement the fixture's GNU alias declaration
    # or its single-name sections. Check the native Mach-O semantics and
    # link the unmodified program with and without a strong replacement.
    expected = "KERNEL FEATURES TEST: ALL PASSED\n"
    override = work / "override.c"
    override.write_text('#include <stdio.h>\nint weak_func(void){puts("strong");return 111;}\n')
    obj, exe = work / "features.o", work / "features"
    for opt in ("-O0", "-O1", "-O2", "-O3"):
        subprocess.run([cc, mode, "-std=gnu99", "-funsigned-char", opt, "--repeat", "2",
                        "-c", source, "-o", obj], check=True, timeout=300)
        listing = subprocess.check_output(["xcrun", "nm", "-nm", obj], text=True, timeout=30)
        symbols = {line.split()[-1]: line for line in listing.splitlines() if line.strip()}
        assert "___compiletime_assert_999" not in symbols
        assert "weak external" in symbols["_weak_func"]
        assert symbols["_alias_target"].split()[:2] == symbols["_real_target"].split()[:2]
        assert "(__TEXT,.init.text)" in symbols["_init_fn"]
        assert "(__DATA,.init.data)" in symbols["_init_var"]
        assert "(__DATA_CONST,.initcall6.init)" in symbols["___used_initcall"]
        assert "[no dead strip]" in symbols["___used_initcall"]
        relocs = subprocess.check_output(["xcrun", "otool", "-rv", obj], text=True, timeout=30)
        table = relocs.split("(__DATA_CONST,.initcall6.init) 1 entries")
        assert len(table) == 2 and "_init_fn" in table[1].splitlines()[2]
        for extra in ([], [override]):
            subprocess.run(["xcrun", "clang", "-arch", "arm64", "-Wl,-dead_strip",
                            obj, *extra, "-o", exe], check=True, timeout=60)
            actual = subprocess.check_output([exe], text=True, timeout=30)
            assert actual == ("strong\n" if extra else "") + expected, actual
        print(f"ok   {opt} {expected.strip()}, three sections, alias, retention and strong override")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_mutually_exclusive_group(required=True)
    modes.add_argument("--cpu", action="store_true")
    modes.add_argument("--verify", action="store_true")
    parser.add_argument("--kernel", action="store_true")
    args = parser.parse_args()
    source = reference(args.kernel)
    if not source.is_file():
        parser.error(f"missing {source}. Set GPUCC to the root of a gpucc checkout.")
    cc = Path(os.getenv("CMETAL", ROOT / "build/cmetal")).resolve()
    mode = "--verify" if args.verify else "--cpu"
    print(f"Testing {source} with {cc.name} {mode}", flush=True)
    with tempfile.TemporaryDirectory(prefix="cmetal-gpucc-") as folder:
        if args.kernel:
            kernel_features(cc, mode, source, Path(folder))
            return
        expected = Path(folder) / "clang"
        subprocess.run(["xcrun", "clang", "-arch", "arm64", "-std=c99", "-O0",
                        source, "-o", expected], check=True, timeout=60)
        programs = [expected]
        for opt in ("-O0", "-O1", "-O2", "-O3"):
            for label, options in (("apple", []), ("metal", ["-fuse-ld=metal"])):
                actual = Path(folder) / (label + opt)
                subprocess.run([cc, mode, opt, *options, "--repeat", "2", source, "-o", actual],
                               check=True, timeout=300)
                programs.append(actual)
        outputs = []
        for program in programs:
            result = subprocess.run([program], text=True, capture_output=True, timeout=30)
            print(f"{program.name}  {result.stdout.strip()}", flush=True)
            if result.stderr:
                print(result.stderr)
            result.check_returncode()
            outputs.append(result.stdout)
        if len(set(outputs)) != 1 or outputs[0].strip() != "C99 TORTURE SUITE: 39 PASSED, 0 FAILED":
            raise SystemExit("Expected all 39 gpucc checks to pass with identical output")


if __name__ == "__main__":
    main()
