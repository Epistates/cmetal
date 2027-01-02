"""Run unmodified portable GPUCC programs with CMetal and Darwin Clang."""
import argparse
import os
import re
import subprocess
import tempfile
from pathlib import Path

from compiler_cases.harness import CC, CLANG, ROOT, running_worker

REVISION = "4660f3ae4eb3992f4523ae1b13e5abe6e42abbc2"
SUITES = {"opt": 100, "preprocessor": 44, "opt_benchmarks": 16}


def fixtures(repo, work, current):
    if current:
        return repo / "tests"
    # The default checkout can stay on master. Read a pinned tree from
    # the local object store and extract only the three fixture directories.
    names = [f"tests/{name}" for name in SUITES]
    archive = subprocess.run(["git", "-C", repo, "archive", REVISION, *names],
                             capture_output=True, check=False, timeout=60)
    if archive.returncode:
        raise SystemExit(f"GPUCC {REVISION} is missing from {repo}. Fetch the refactor branch "
                         "or pass --current with GPUCC set to an extracted tree.")
    subprocess.run(["tar", "-xf", "-"], input=archive.stdout, cwd=work, check=True, timeout=60)
    return work / "tests"


def inputs(path, suite):
    flags = ["-std=c17" if suite == "opt" else "-std=gnu17"]
    sources = [path]
    # Read the fixture metadata without executing commands from a source
    # comment. Darwin provides pthread support in libSystem.
    for line in path.read_text(errors="replace").splitlines()[:25]:
        match = re.match(r"^\s*//\s*(FLAGS|EXTRA_SOURCES):\s*(.+)", line)
        if not match:
            continue
        for word in match[2].split():
            if match[1] == "EXTRA_SOURCES" and re.fullmatch(r"helpers/\w+\.c", word):
                sources.append(path.parent / word)
            elif match[1] == "FLAGS" and re.fullmatch(r"-std=(c|gnu)(99|11|17|23|2x)", word):
                flags[0] = word
            elif match[1] == "FLAGS" and word == "-pthread":
                flags.append("-D_REENTRANT=1")
            else:
                raise SystemExit(f"{path}: unrecognized {match[1]} entry {word!r}")
    if suite == "opt_benchmarks":
        flags.append("-DSCALE_DIV=16")
    return [*flags, *map(str, sources)]


def execute(program, label):
    result = subprocess.run([program], cwd=program.parent, capture_output=True, check=False, timeout=30)
    if result.returncode:
        raise SystemExit(f"{label} exited {result.returncode}\n{result.stdout!r}\n{result.stderr!r}")
    return result.stdout


def compare(send, source, suite, work, levels, linkers):
    args = inputs(source, suite)
    reference, actual = work / "reference", work / "actual"
    subprocess.run([*CLANG, "-ffp-contract=off", *args, "-o", reference],
                   cwd=work, check=True, timeout=60)
    expected = execute(reference, f"{source} Clang")
    for level in levels:
        for linker in linkers:
            extra = ["-fuse-ld=metal"] if linker == "metal" else []
            label = f"{source} -O{level} {linker}"
            actual.unlink(missing_ok=True)
            try:
                send([f"-O{level}", *extra, *args, "-o", str(actual)], timeout=300)
            except AssertionError as error:
                raise SystemExit(f"{label} compilation failed\n{error}") from error
            observed = execute(actual, label)
            if observed != expected:
                raise SystemExit(f"{label} stdout differs from Clang\n{observed!r}\n{expected!r}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--cpu", action="store_true")
    mode.add_argument("--verify", action="store_true")
    parser.add_argument("--current", action="store_true", help="read trusted sources directly from $GPUCC/tests")
    parser.add_argument("--suite", nargs="+", choices=list(SUITES), default=list(SUITES))
    parser.add_argument("--level", type=int, nargs="+", choices=range(4), default=list(range(4)))
    parser.add_argument("--linker", nargs="+", choices=["apple", "metal"], default=["apple"])
    args = parser.parse_args()
    repo = Path(os.getenv("GPUCC", ROOT.parent / "reference/gpucc")).resolve()
    backend = "--verify" if args.verify else "--cpu"
    with tempfile.TemporaryDirectory(prefix="cmetal-gpucc-") as tmp:
        work = Path(tmp)
        tests = fixtures(repo, work, args.current)
        print("GPUCC", repo if args.current else REVISION, backend, flush=True)
        with running_worker(command=[CC[0], backend], cwd=work) as send:
            for suite in args.suite:
                paths = [p for p in sorted((tests / suite).rglob("*.c")) if "helpers" not in p.relative_to(tests).parts]
                if not paths or (not args.current and len(paths) != SUITES[suite]):
                    raise SystemExit(f"Unexpected {suite} program count in {tests}: {len(paths)}")
                for path in paths:
                    compare(send, path, suite, work, args.level, args.linker)
                print(f"ok   {len(paths)} {suite} programs match Clang at "
                      f"{', '.join(f'-O{k}' for k in args.level)} with {', '.join(args.linker)}", flush=True)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        raise SystemExit(130) from None
