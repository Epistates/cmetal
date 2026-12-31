"""Compile Zstandard, cross-link its examples, and compare all outputs with Clang."""
import argparse
import os
from pathlib import Path
import random
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]
CLANG = ["xcrun", "clang", "-arch", "arm64"]
# The row match finder switches algorithms at a different window size
# when NEON is enabled. Select the same portable C algorithm in both builds.
FLAGS = ["-DXXH_NAMESPACE=ZSTD_", "-DZSTD_NO_INTRINSICS", "-DZSTD_MULTITHREAD"]
PROGRAMS = (
    "simple_compression", "simple_decompression", "multiple_simple_compression",
    "streaming_compression", "streaming_decompression", "multiple_streaming_compression",
    "streaming_compression_thread_pool", "streaming_memory_usage",
    "dictionary_compression", "dictionary_decompression",
)


def build(out, compiler, src, files):
    out.mkdir()
    args = [*compiler, *FLAGS, "-I", src / "lib", "-I", src / "lib/common", "-c"]
    subprocess.run([*args, *files], cwd=out, check=True, timeout=480)
    examples = [src / "examples" / (name + ".c") for name in PROGRAMS]
    # This flag enables the example's shared pool, so its two clients use
    # just two worker threads between them.
    subprocess.run([*args, "-DZSTD_STATIC_LINKING_ONLY=", *examples, ROOT / "tests/zstd_roundtrip.c"],
                   cwd=out, check=True, timeout=240)
    objects = [out / f.with_suffix(".o").name for f in files]
    names = subprocess.check_output(["xcrun", "nm", "-gjU", *objects], text=True, timeout=30)
    return objects, sorted(line for line in names.splitlines() if line.startswith("_"))


def link(out, drivers, objects):
    out.mkdir()
    for name in (*PROGRAMS, "zstd_roundtrip"):
        subprocess.run([*CLANG, drivers / f"{name}.o", *objects, "-o", out / name],
                       check=True, timeout=60)


def execute(binary, *args, data=b""):
    result = subprocess.run([binary, *args], input=data, cwd=binary.parent,
                            capture_output=True, timeout=90)
    if result.returncode:
        error = result.stderr[:4096].decode(errors="replace")
        raise SystemExit(f"{binary.name} {args} exited {result.returncode} in {binary.parent.name}\n{error}")
    return result.stdout


def inputs(src):
    rng = random.Random(59043)
    noise = rng.getrandbits(131073 * 8).to_bytes(131073, "little")
    data = [noise[:n] for n in (0, 1, 64, 131071, 131072, 131073)]
    data.extend(p.read_bytes() for p in sorted((src / "tests/golden-compression").iterdir()) if p.is_file())
    return data


def samples():
    # 256 fixed-size records with a shared vocabulary for dictionary training.
    rows = []
    for i in range(256):
        text = "".join(f"report/{(i+k)%13}/station {i%29} reading {i*k%157} unit {k%7}\n" for k in range(18))
        rows.append(text.encode()[:512])
    return b"".join(rows)


def check(out, oracle, src, data):
    results = {}
    for i, raw in enumerate(data):
        compressed = execute(out / "zstd_roundtrip", data=raw)
        results[f"levels {i}"] = compressed
        batch = out / "batch.zst"
        batch.write_bytes(compressed)
        if execute(oracle / "streaming_decompression", batch) != raw * 6:
            raise SystemExit(f"independent decode mismatch for input {i}")
    for frame in sorted((src / "tests/golden-decompression").glob("*.zst")):
        results[frame.name] = execute(out / "streaming_decompression", frame)
    results["stream sizes"] = execute(out / "streaming_memory_usage", "14")

    corpus = samples()
    a, b = "small", "large"
    (out / a).write_bytes(corpus)
    (out / b).write_bytes((corpus + data[5]) * 16)
    # The 1.5.6 multiple-stream example sends ZSTD_e_end only after
    # a short, nonempty read. Exercise exact chunks with the other drivers.
    (out / "partial").write_bytes(corpus[:-1])
    for name, args, paths in [
        ("simple_compression", [a], [a]),
        ("multiple_simple_compression", [a, b], [a, b]),
        ("streaming_compression", [b, "7", "1"], [b]),
        ("multiple_streaming_compression", ["partial", b], ["partial", b]),
        ("streaming_compression_thread_pool", ["2", "3", a, b], [a, b]),
    ]:
        execute(out / name, *args)
        for path in paths:
            compressed = out / (path + ".zst")
            results[f"{name} {path}"] = compressed.read_bytes()
            if name == "simple_compression":
                execute(out / "simple_decompression", compressed)
            if execute(out / "streaming_decompression", compressed) != (out / path).read_bytes():
                raise SystemExit(f"{name} round trip failed for {path}")
            # A previous frame must never satisfy a later check.
            compressed.unlink()

    dictionary = execute(out / "zstd_roundtrip", "train", data=corpus)
    results["dictionary"] = dictionary
    (out / "trained.dict").write_bytes(dictionary)
    execute(out / "dictionary_compression", a, "trained.dict")
    execute(out / "dictionary_decompression", a + ".zst", "trained.dict")
    frame = (out / (a + ".zst")).read_bytes()
    results["dictionary frame"] = frame
    if execute(oracle / "zstd_roundtrip", "trained.dict", data=frame) != corpus:
        raise SystemExit("independent dictionary decode mismatch")
    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_mutually_exclusive_group(required=True)
    modes.add_argument("--cpu", action="store_true")
    modes.add_argument("--verify", action="store_true")
    args = parser.parse_args()
    src = Path(os.getenv("ZSTD_SRC", ROOT / "build/upstream/zstd-1.5.6")).resolve()
    if not (src / "lib/zstd.h").is_file() or not (src / "tests/golden-compression").is_dir():
        parser.error(f"missing Zstandard source or test data at {src}. Run make fetch-zstd or set ZSTD_SRC.")
    files = sorted(p for p in (src / "lib").glob("*/*.c") if p.parent.name != "legacy")
    cc = Path(os.getenv("METALC", ROOT / "build/metalc")).resolve()
    mode = "--verify" if args.verify else "--cpu"
    print(f"Testing {src} with {cc.name} {mode}", flush=True)
    with tempfile.TemporaryDirectory(prefix="metalc-zstd-") as tmp:
        root = Path(tmp)
        clang, expected = build(root / "clang", [*CLANG, "-std=c99", "-O2"], src, files)
        metalc, actual = build(root / "metalc", [cc, mode, "--repeat", "2"], src, files)
        listing = subprocess.check_output(["xcrun", "otool", "-tv", *metalc], timeout=60)
        if b"prfm" not in listing or b"pldl1keep" not in listing:
            raise SystemExit("missing Zstandard arm64 inline prefetch instructions")
        if not expected or actual != expected:
            raise SystemExit(f"library exports differ: {sorted(set(actual) ^ set(expected))}")
        print(f"ok   {len(files)} Zstandard objects, {len(actual)} exported definitions", flush=True)
        oracle = root / "clang-clang"
        data = inputs(src)
        reference = None
        for driver in ("clang", "metalc"):
            for library, objects in (("clang", clang), ("metalc", metalc)):
                out = root / f"{driver}-{library}"
                link(out, root / driver, objects)
                results = check(out, oracle, src, data)
                if reference is None:
                    reference = results
                for key, value in results.items():
                    if reference[key] != value:
                        raise SystemExit(f"{out.name} differs from Clang for {key}")
                print(f"ok   {driver} drivers / {library} library, {len(PROGRAMS)} examples, "
                      f"{len(data)*6} exact frames, golden files, dictionary and shared pool", flush=True)


if __name__ == "__main__":
    main()
