"""Count preprocessing work on unmodified libraries and compare every object and dependency."""
import argparse
import os
from pathlib import Path
import re
import subprocess
import tempfile
from typing import NamedTuple

from code_size import ROOT, UPSTREAM, inputs


def libraries():
    for name, flags, files in inputs():
        if name != "SQLite":  # A single amalgamated file has no cross-file sharing.
            yield name, flags, files
    src = Path(os.getenv("MBEDTLS_SRC", UPSTREAM / "mbedtls-2.28.9")).resolve()
    yield "MbedTLS", ["-I", src / "include", "-I", src / "library"], sorted((src / "library").glob("*.c"))


class Counts(NamedTuple):
    steps: int
    shared: int
    skipped: int
    rounds: int
    copies: int
    guards: int


def measure(directory, cc, mode, flags, files, *options):
    directory.mkdir()
    result = subprocess.run([cc, mode, "-c", "-MMD", "--stats", "--batch-size", "128",
                             *options, *flags, *files], cwd=directory, stderr=subprocess.PIPE,
                            text=True, timeout=900)
    if result.returncode:
        raise RuntimeError(result.stderr)
    rows = [line for line in result.stderr.splitlines() if line.startswith("preprocess |")]
    assert rows, result.stderr

    def count(key):
        return sum(int(re.search(r"(\d+) " + key, line)[1]) for line in rows)

    counts = Counts(*(count(key) for key in (
        "preprocessing steps", "shared steps", "guarded steps", "round", "header cop", "guard skips")))
    outputs = {p.name: p.read_bytes() for p in directory.iterdir()}
    assert len(outputs) == 2 * len(files)
    for path in files:
        for suffix in (".d", ".o"):
            assert outputs[path.with_suffix(suffix).name], path
    return counts, outputs


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--verify", action="store_true")
    mode.add_argument("--cpu", action="store_true")
    args = parser.parse_args()
    cc = Path(os.getenv("METALC", ROOT / "build/metalc")).resolve()
    print("library files     separate   shared    guarded    copies  skips    rounds (all three)")
    totals = []
    for name, flags, files in libraries():
        if not files or not all(p.is_file() for p in files):
            parser.error(f"missing {name} sources, see the README for fetch targets")
        with tempfile.TemporaryDirectory(prefix="metalc-headers-") as tmp:
            def build(label, *options, mode="--cpu"):
                return measure(Path(tmp) / label, cc, mode, flags, files, *options)

            plain, expected = build("separate", "--no-share-headers", "--no-guard-cache")
            shared, control = build("shared", "--no-guard-cache")
            fast, outputs = build("guarded", mode="--verify" if args.verify else "--cpu")
            assert plain.copies == plain.shared == plain.guards == plain.skipped == 0
            assert shared.guards == shared.skipped == 0
            assert fast.steps + fast.skipped == shared.steps, (name, fast, shared)
            for path, data in expected.items():
                assert data == control[path] == outputs[path], (name, path)
            totals.append([len(files), plain.steps, shared.steps, fast.steps, fast.copies, fast.guards,
                           plain.rounds, shared.rounds, fast.rounds])
            print_row(name, totals[-1])
    total = [sum(column) for column in zip(*totals)]
    assert total[3] < total[2] < total[1] and total[4] and total[5], total
    print_row("total", total)
    print(f"ok   {total[0]} identical object and dependency pairs across all three settings")


def print_row(name, values):
    files, separate, shared, guarded, copies, skips, *rounds = values
    print(f"{name:7} {files:5} {separate:11} {shared:9} {guarded:10} {copies:9} {skips:6}    "
          + " / ".join(map(str, rounds)), flush=True)


if __name__ == "__main__":
    main()
