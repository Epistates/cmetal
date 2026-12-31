"""Compile a strict, device-specific Metal binary archive from the embedded IR."""
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
BUILD = ROOT / "build"
TOOL = ["/bin/sh", ROOT / "scripts/metal-tool.sh"]
LIBRARY = BUILD / "compiler.metallib"
PIPELINES = ROOT / "tests/pipelines.mtlp-json"
ARCHIVE = BUILD / "device.metallib"
STAMP = BUILD / "device.json"


def run(*args, cwd=ROOT):
    result = subprocess.run(args, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    if result.returncode:
        raise SystemExit(result.stdout or f"{args[0]} exited with {result.returncode}")
    return result.stdout


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def identity(arch, version):
    return dict(architecture=arch, target=version, compiler=run(*TOOL, "metal", "--version").strip(),
                library=digest(LIBRARY), pipelines=digest(PIPELINES))


def publish(source, destination):
    # A system temporary directory can live on a different volume. Copy
    # through a private file on the destination volume for an atomic rename.
    with tempfile.NamedTemporaryFile(dir=BUILD, prefix=".archive-", delete=False) as out:
        staged = Path(out.name)
    try:
        shutil.copyfile(source, staged)
        staged.replace(destination)
    finally:
        staged.unlink(missing_ok=True)


def validate(output, arch, log):
    # Some translator versions still write a complete table on a backend
    # control-flow overflow, and return a successful process status.
    if "Max Unstruct ID" in log:
        raise SystemExit("Metal translator exceeded its supported control-flow limit")
    slices = run(*TOOL, "metal-lipo", output, "-archs").split()
    if arch not in slices:
        raise SystemExit(f"Expected {arch} in {output}, got {slices}")
    declared = json.loads(PIPELINES.read_text())["pipelines"]["compute_pipelines"]
    names = sorted(p["compute_function"].split("#")[-1] for p in declared)
    symbols = run(*TOOL, "metal-objdump", "--syms", LIBRARY)
    actual = sorted(re.findall(r"FUNCTION_LIST\s+(\w+)", symbols))
    table = run(*TOOL, "metal-objdump", "--build-table=pipeline", output)
    count = len(re.findall(r"^\[\d+\]\s+compute\s", table, re.M))
    if not count or count != len(names) or names != actual:
        raise SystemExit(f"Pipeline mismatch. Requested {names}, library has {actual}, translated {count}")
    return count


def main():
    arch = os.environ.get("METAL_ARCH") or run(BUILD / "metalc", "--metal-arch").strip()
    version = os.environ.get("METAL_OS") or platform.mac_ver()[0].split(".")[0] + ".0"
    if not re.fullmatch(r"applegpu_[a-zA-Z0-9_]+", arch) or not re.fullmatch(r"\d+\.\d+(\.\d+)?", version):
        raise SystemExit("Expected METAL_ARCH=applegpu_... and METAL_OS=major.minor")
    info = identity(arch, version)
    if ARCHIVE.is_file() and STAMP.is_file():
        try:
            cache = json.loads(STAMP.read_text())
        except (ValueError, OSError):
            cache = None
        if cache == dict(info, archive=digest(ARCHIVE)):
            print(f"Reusing {ARCHIVE} for {arch} macOS {version}")
            return
    print(f"Compiling for {arch} macOS {version}", flush=True)
    with tempfile.TemporaryDirectory(prefix="metalc-archive-") as tmp:
        tmp = Path(tmp)
        shutil.copy2(LIBRARY, tmp / LIBRARY.name)
        shutil.copy2(PIPELINES, tmp / PIPELINES.name)
        output = tmp / ARCHIVE.name
        log = run(*TOOL, "metal-tt", "-target", "air64-apple-macos" + version, "-arch", arch,
                  "-disable-disk-cache", PIPELINES.name, "-o", output, cwd=tmp)
        if log:
            print(log, end="")
        count = validate(output, arch, log)
        if (digest(tmp / LIBRARY.name) != info["library"] or digest(tmp / PIPELINES.name) != info["pipelines"]
                or info != identity(arch, version)):
            raise SystemExit("Compiler inputs changed during translation. Run make metal-archive again.")
        marker = tmp / STAMP.name
        marker.write_text(json.dumps(dict(info, archive=digest(output)), indent=2) + "\n")
        publish(output, ARCHIVE)
        publish(marker, STAMP)
        print(f"Wrote {count} compute pipelines to {ARCHIVE}")


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\nMetal archive preparation interrupted.", file=sys.stderr)
        raise SystemExit(130)
