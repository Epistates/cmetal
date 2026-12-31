"""Exercise the installed CLI and its cache without a GPU or Apple translator."""
import hashlib
import json
import os
from pathlib import Path
import shlex
import shutil
import signal
import subprocess
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
CLI = Path(os.environ.get("METALC", ROOT / "build/metalc")).resolve()
MANIFEST = ROOT / "tests/pipelines.mtlp-json"


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def toolchain(root):
    tools = root / "fake tools"
    tools.mkdir()
    pipelines = json.loads(MANIFEST.read_bytes())["pipelines"]["compute_pipelines"]
    entries = [item["compute_function"].split("#")[-1] for item in pipelines]
    symbols = "\n".join("F FUNCTION_LIST " + name for name in entries)
    table = "\n".join(f"[{i}]  compute   {i+1}" for i in range(len(entries)))
    program = r'''#!/bin/sh
set -eu
case "$(basename "$0")" in
    metal)
        test "$1" = --version
        echo "Test compiler $VERSION"
        ;;
    metal-tt)
        test "$*" = "-target air64-apple-macos$METAL_OS -arch $METAL_ARCH -disable-disk-cache pipelines.mtlp-json -o device.metallib"
        test -s compiler.metallib && test -s pipelines.mtlp-json
        echo called >> "$TRACE"
        echo "translated $VERSION" > device.metallib
        case "$FAKE" in
            overflow) echo 'Max Unstruct ID' >&2 ;;
            fail) echo 'translator failed' >&2; exit 9 ;;
            wait) echo "$$" > "$PIDFILE"; exec /bin/sleep 60 ;;
            change) echo changed >> compiler.metallib ;;
            empty) : > device.metallib ;;
            verbose) /usr/bin/yes abc | /usr/bin/head -n 50000 ;;
        esac
        ;;
    metal-lipo)
        test "$*" = "device.metallib -archs"
        if test "$FAKE" = slice; then echo "$METAL_ARCH"x; else echo "$METAL_ARCH"; fi
        ;;
    metal-objdump)
        case "$*" in
            "--syms compiler.metallib")
                if test "$FAKE" = symbols; then echo 'F FUNCTION_LIST extra'; fi
                echo SYMBOLS
                ;;
            "--build-table=pipeline device.metallib")
                if test "$FAKE" = count; then echo '[99] compute extra'; fi
                echo TABLE
                ;;
            *) exit 3 ;;
        esac
        ;;
    *) exit 4 ;;
esac
'''
    program = program.replace("echo SYMBOLS", "echo " + shlex.quote(symbols))
    program = program.replace("echo TABLE", "echo " + shlex.quote(table))
    for name in ("metal", "metal-tt", "metal-lipo", "metal-objdump"):
        path = tools / name
        path.write_text(program)
        path.chmod(0o755)
    return tools, len(entries)


def check(root):
    tools, count = toolchain(root)
    scratch, trace, pidfile = root / "scratch", root / "trace", root / "pid"
    scratch.mkdir()
    compiler = root / "standalone compiler"
    shutil.copy2(CLI, compiler)
    env = dict(os.environ, METAL_TOOLS=tools.name, TMPDIR=str(scratch), TRACE=str(trace), PIDFILE=str(pidfile),
               VERSION="1", FAKE="", METAL_ARCH="applegpu_sample", METAL_OS="15.2")
    command = [str(compiler), "--prepare-archive"]

    def run(*args, error=None, **changes):
        result = subprocess.run([*command, *args], cwd=root, env={**env, **changes}, text=True,
                                capture_output=True, timeout=20)
        if error:
            assert result.returncode == 1 and error in result.stderr, result
        else:
            assert result.returncode == 0 and not result.stderr, result
        assert not list(scratch.glob(".metalc.*")), "leaked private staging directory"
        return result.stdout

    archive, stamp = root / "build/device.metallib", root / "build/device.json"
    assert f"Wrote {count} compute pipelines" in run()
    assert json.loads(stamp.read_bytes()) == {
        "architecture": env["METAL_ARCH"], "target": env["METAL_OS"], "compiler": "Test compiler 1",
        "library": digest(ROOT / "build/compiler.metallib"), "pipelines": digest(MANIFEST), "archive": digest(archive),
    }
    dates = archive.stat().st_mtime_ns, stamp.stat().st_mtime_ns
    assert "Reusing" in run() and trace.read_text() == "called\n"
    assert dates == (archive.stat().st_mtime_ns, stamp.stat().st_mtime_ns)
    archive.write_bytes(b"damaged")
    assert "Wrote" in run() and archive.read_text() == "translated 1\n"
    stamp.write_bytes(b"not json")
    assert "Wrote" in run()
    for change in ({"METAL_OS": "15.3.1"}, {"METAL_ARCH": "applegpu_OTHER_2"}, {"VERSION": "2"}):
        assert "Wrote" in run(**change) and "Reusing" in run(**change)
        assert "Wrote" in run()
    print("ok   standalone archive, embedded assets, cache identity and corruption recovery")

    original = archive.read_bytes(), stamp.read_bytes()
    run("bad", error="ending in .metallib")
    run("compiler.metallib", error="compiler.metallib")
    run("first", "second", error="usage")
    run(METAL_ARCH="applegpu_a\n", error="expected METAL_ARCH")
    run(METAL_OS="15.2;false", error="expected METAL_ARCH")
    for fake, error in (("overflow", "control-flow"), ("slice", "archive slice"), ("symbols", "pipeline mismatch"),
                        ("count", "pipeline mismatch"), ("change", "inputs changed"), ("fail", "translator failed"),
                        ("empty", "empty Metal archive")):
        run(FAKE=fake, VERSION="3", error=error)
        assert original == (archive.read_bytes(), stamp.read_bytes())
    custom = root / "with spaces" / "one;two.metallib"
    assert "Wrote" in run(custom, FAKE="verbose") and "Reusing" in run(custom)
    custom_stamp = Path(str(custom) + ".json")
    custom_stamp.unlink()
    custom_stamp.symlink_to(stamp)
    run(custom, error="regular archive file")
    assert original == (archive.read_bytes(), stamp.read_bytes())
    print("ok   translator and manifest validation, private staging, paths and diagnostics")

    with subprocess.Popen(command, cwd=root, env={**env, "VERSION": "4", "FAKE": "wait"},
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True) as parent:
        try:
            start = time.monotonic()
            while not pidfile.exists() or not pidfile.stat().st_size:
                assert parent.poll() is None and time.monotonic() - start < 10
                time.sleep(.02)
            parent.send_signal(signal.SIGINT)
            _, err = parent.communicate(timeout=5)
            assert parent.returncode == 130 and "interrupted" in err and "Traceback" not in err, err
        finally:
            if parent.poll() is None:
                parent.kill()
                parent.wait()
    try:
        os.kill(int(pidfile.read_text()), 0)
    except ProcessLookupError:
        pass
    else:
        raise AssertionError("cancelled archive left the translator running")
    assert original == (archive.read_bytes(), stamp.read_bytes()) and "Reusing" in run()
    print("ok   parent-only SIGINT stops the translator, reaps it and preserves the prior archive")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(prefix="metalc-archive-") as tmp:
        check(Path(tmp).resolve())
