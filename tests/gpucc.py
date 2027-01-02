"""Run unmodified portable GPUCC programs with CMetal and Darwin Clang."""
import argparse
import os
import re
import subprocess
import tempfile
from pathlib import Path

from compiler_cases.harness import CC, CLANG, ROOT, running_worker

REVISION = "4660f3ae4eb3992f4523ae1b13e5abe6e42abbc2"
SUITES = {"opt": 100, "preprocessor": 44, "opt_benchmarks": 16, "c11_c23": 64, "abi": 36}


def fixtures(repo, work, current):
    if current:
        return repo / "tests"
    # The default checkout can stay on master. Read a pinned tree from
    # the local object store and extract only the fixture directories.
    names = [f"tests/{name}" for name in SUITES]
    archive = subprocess.run(["git", "-C", repo, "archive", REVISION, *names],
                             capture_output=True, check=False, timeout=60)
    if archive.returncode:
        raise SystemExit(f"GPUCC {REVISION} is missing from {repo}. Fetch the refactor branch "
                         "or pass --current with GPUCC set to an extracted tree.")
    subprocess.run(["tar", "-xf", "-"], input=archive.stdout, cwd=work, check=True, timeout=60)
    return work / "tests"


def inputs(path, suite):
    flags = ["-std=c17" if suite in ("opt", "c11_c23") else "-std=gnu17"]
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
    if suite == "abi":
        callee = path.with_name("callee.c")
        if len(sources) != 1 or not callee.is_file():
            raise SystemExit(f"{path}: expected one caller and one callee")
        sources.append(callee)
    return flags, sources


def execute(program, label):
    result = subprocess.run([program], cwd=program.parent, capture_output=True, check=False, timeout=30)
    if result.returncode:
        raise SystemExit(f"{label} exited {result.returncode}\n{result.stdout!r}\n{result.stderr!r}")
    return result.stdout


def unicode_fallback(work):
    """Use Clang's own target types if the SDK omits the C11 header."""
    check = subprocess.run([*CLANG, "-std=c11", "-E", "-P", "-x", "c", "-"],
                           input=b"#if __has_include(<uchar.h>)\nfound\n#endif\n",
                           cwd=work, capture_output=True, check=True, timeout=30)
    if b"found" in check.stdout.split():
        return []
    headers = work / "clang-include"
    headers.mkdir(exist_ok=True)
    (headers / "uchar.h").write_text("typedef __CHAR16_TYPE__ char16_t;\n"
                                    "typedef __CHAR32_TYPE__ char32_t;\n")
    print("     Clang has no <uchar.h>. Using its character type macros for the Unicode cases.", flush=True)
    return ["-I", headers]


def compile_cmetal(send, label, args, dest):
    dest.unlink(missing_ok=True)
    try:
        send([*map(str, args), "-o", str(dest)], timeout=300)
    except AssertionError as error:
        raise SystemExit(f"{label} compilation failed\n{error}") from error


def compare(send, source, suite, work, levels, linkers, fallback):
    flags, sources = inputs(source, suite)
    reference, actual = work / "reference", work / "actual"
    pair = suite == "abi"
    oracle = [*CLANG, "-ffp-contract=off", *flags]
    if pair:
        # Build independent objects so either side can be replaced without
        # changing the other side's code generation or linker.
        clang = [work / "clang-caller.o", work / "clang-callee.o"]
        cmetal = [work / "caller.o", work / "callee.o"]
        for path, obj in zip(sources, clang):
            subprocess.run([*oracle, "-c", path, "-o", obj], cwd=work, check=True, timeout=60)
        oracle = [*CLANG, *clang]
    else:
        if fallback and b"<uchar.h>" in source.read_bytes():
            oracle.extend(fallback)
        oracle.extend(sources)
    subprocess.run([*oracle, "-o", reference], cwd=work, check=True, timeout=60)
    expected = execute(reference, f"{source} Clang")
    for level in levels:
        label = f"{source} -O{level}"
        options = [f"-O{level}", *flags]
        if pair and "apple" in linkers:
            for path, obj in zip(sources, cmetal):
                compile_cmetal(send, f"{path} -O{level}", [*options, "-c", path], obj)
        for linker in linkers:
            # The Metal linker accepts only source inputs. Exercise the
            # object boundary in both directions with the Apple linker.
            if pair and linker == "apple":
                variants = [("CMetal", cmetal), ("Clang caller", [clang[0], cmetal[1]]),
                            ("Clang callee", [cmetal[0], clang[1]])]
            else:
                variants = [("CMetal", [*options, *sources])]
            extra = ["-fuse-ld=metal"] if linker == "metal" else []
            for name, files in variants:
                run = f"{label} {linker} {name}"
                compile_cmetal(send, run, [*extra, *files], actual)
                observed = execute(actual, run)
                if observed != expected:
                    raise SystemExit(f"{run} stdout differs from Clang\n{observed!r}\n{expected!r}")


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
                if suite == "abi":
                    paths = [p for p in paths if p.name == "caller.c"]
                if not paths or (not args.current and len(paths) != SUITES[suite]):
                    raise SystemExit(f"Unexpected {suite} program count in {tests}: {len(paths)}")
                fallback = unicode_fallback(work) if suite == "c11_c23" else []
                for path in paths:
                    compare(send, path, suite, work, args.level, args.linker, fallback)
                extra_runs = 2 * args.linker.count("apple") if suite == "abi" else 0
                runs = len(paths) * len(args.level) * (len(args.linker) + extra_runs)
                print(f"ok   {len(paths)} {suite} programs, {runs} runs match Clang at "
                      f"{', '.join(f'-O{k}' for k in args.level)} with {', '.join(args.linker)}", flush=True)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        raise SystemExit(130) from None
