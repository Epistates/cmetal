"""Check overlapping shader builds and interrupted publication without a Metal compiler."""
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

# Start the second build before the first can publish. Both tools have
# written their files, so a shared temporary name loses the first result.
TOOL = """#!/bin/sh
set -eu
while [ "$#" -gt 0 ]; do
    case "$1" in
        -MF) shift; deps=$1 ;;
        -MT) shift; target=$1 ;;
        -o) shift; output=$1 ;;
    esac
    shift
done
echo "$BUILD" > "$output"
echo "$target: src/compiler.metal # $BUILD" > "$deps"
case "$BUILD" in
    outer)
        BUILD=inner make -s -W src/compiler.metal "$target"
        test "$(cat "$target")" = inner
        ;;
    fail) exit 1 ;;
esac
"""

with tempfile.TemporaryDirectory(prefix="cmetal-build-") as tmp:
    root = Path(tmp)
    for rel in ("Makefile", "src/compiler.metal", "scripts/metal-tool.sh"):
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT / rel, root / rel)
    tools = root / "fake tools"
    tools.mkdir()
    tool = tools / "metal"
    tool.write_text(TOOL)
    tool.chmod(0o755)
    library = root / "build/compiler.metallib"
    deps = library.with_suffix(".metallib.d")
    env = dict(os.environ, METAL_SDK="/test", METAL_TOOLS=str(tools))
    for key in ("MAKEFLAGS", "MFLAGS", "MAKEOVERRIDES"):
        env.pop(key, None)

    def build(name):
        return subprocess.run(["make", "-s", "-W", "src/compiler.metal", "build/compiler.metallib"],
                              cwd=root, env=dict(env, BUILD=name), text=True, capture_output=True, timeout=20, check=False)

    for name in ("outer", "fail"):
        result = build(name)
        assert (result.returncode == 0) == (name == "outer"), result.stderr
        assert library.read_text() == "outer\n"
        assert deps.read_text() == "build/compiler.metallib: src/compiler.metal # outer\n"
        assert set(library.parent.iterdir()) == {library, deps}

print("ok   concurrent Metal builds, complete dependency files and failed build recovery")
