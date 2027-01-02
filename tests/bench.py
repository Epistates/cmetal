"""Report compile work or throughput. Verify the generated objects and calls."""
import argparse
import math
import os
from pathlib import Path
import re
import statistics
import subprocess
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
CC = Path(os.getenv("CMETAL", ROOT / "build/cmetal")).resolve()
parser = argparse.ArgumentParser()
parser.add_argument("--cpu", action="store_true")
parser.add_argument("--compare", action="store_true", help="compare the same batch on CPU and Metal in ABBA order")
parser.add_argument("--functions", type=int, default=2048)
parser.add_argument("--files", type=int, default=1)
parser.add_argument("--skew", action="store_true", help="place half the functions in the first file")
parser.add_argument("--headers", action="store_true", help="generate each function through a shared macro")
parser.add_argument("--stats", action="store_true", help="report work counts without timing the runs")
parser.add_argument("--runs", type=int)
options = parser.parse_args()
if options.compare and (options.cpu or options.stats):
    parser.error("--compare times both backends, omit --cpu and --stats")
if options.runs is None:
    options.runs = 2 if options.stats else 11 if options.compare else 7
file_limit = 256 if options.headers else 2048
if (not 2 <= options.runs <= 10000 or not 1 <= options.files <= min(options.functions, file_limit)
        or options.functions > 10000):
    parser.error(f"use 2–10000 runs, 1–10000 functions and up to {file_limit} nonempty files")
if options.skew and (options.files < 2 or options.functions // 2 < options.files - 1):
    parser.error("--skew needs at least two files and enough functions for the remaining files")


def sample(*args):
    start = None if options.stats else time.perf_counter()
    # An on-demand Metal translation can exceed two minutes on a busy
    # machine. It runs before the compiler's own measured intervals.
    cold = args[0] == CC and "--cpu" not in args and not os.getenv("CMETAL_BINARY_ARCHIVE")
    result = subprocess.run(args, text=True, stderr=subprocess.PIPE, timeout=600 if cold else 120)
    elapsed = None if options.stats else (time.perf_counter() - start) * 1000
    if result.returncode:
        raise SystemExit(result.stderr)
    return elapsed, result.stderr


def report_counts(output, batches):
    # The CLI repeats each batch in place. Select one completed pass
    # per batch so repeat counts never multiply the corpus totals.
    rows = [row for row in output.splitlines() if " object bytes" in row]
    assert len(rows) == batches * options.runs and " ms " not in output, output
    rows = rows[options.runs - 1::options.runs]

    def values(pattern):
        return [int(re.search(pattern, row).group(1)) for row in rows]

    tokens = sum(values(r"(\d+) tokens"))
    size = sum(values(r"(\d+) object bytes"))
    code = sum(values(r"(\d+) code bytes"))
    inlined = sum(values(r"inlined (\d+) call"))
    capacity = max(values(r"(\d+) buffer bytes"))
    label = "batch" if batches == 1 else "batches"
    print(f"{batches} {label}, {tokens} tokens, {size} object bytes, peak compiler buffers {capacity} bytes")
    print(f"  {code} bytes of arm64 instructions, {inlined} calls inlined")
    if not options.cpu:
        actual = direct = 0
        for row in rows:
            small = re.search(r"direct symbol dispatch, (\d+) threads", row)
            if small:
                actual += int(small[1])
                direct += int(small[1])
            else:
                sizes = re.search(r"(\d+) scheduled threads, (\d+) direct threads", row)
                assert sizes, row
                actual += int(sizes[1])
                direct += int(sizes[2])
        scratch = max(values(r"(\d+) shared scratch bytes"))
        print(f"  symbol passes used {actual} threads, direct grids would use {direct}")
        print(f"  up to {scratch} bytes reused between parsing and object output")
        slots = sum(values(r"(\d+) symbol slots of"))
        bound = sum(values(r"symbol slots of (\d+)"))
        saved = values(r"(\d+) symbol bytes avoided")[-1]
        retries = sum(int(n) for n in re.findall(r"symbol retries (\d+)", output))
        pages = sum(values(r"(\d+) type pages of"))
        page_limit = sum(values(r"type pages of (\d+)"))
        type_retries = sum(int(n) for n in re.findall(r"type retries (\d+)", output))
        assert slots <= bound and pages <= page_limit
        print(f"  {slots} of {bound} symbol slots, {saved} fewer retained bytes for symbols and tables")
        print(f"  {pages} of {page_limit} type pages")
        print(f"  {retries} symbol retries, {type_retries} type retries across all repetitions")
        if options.headers:
            states = values(r"(\d+) shared state bytes")[-1]
            streams = values(r"(\d+) shared token bytes")[-1]
            assert states and streams
            print(f"  reused {states} bytes of macro state and {streams} bytes of token storage")
            shared = sum(int(n) for row in rows for n in re.findall(r"(\d+) shared source bytes", row))
            expanded = sum(values(r"(\d+) bytes, \d+ tokens"))
            if options.files // batches <= 64:
                assert shared == expanded, (shared, expanded)
            print(f"  {shared} of {expanded} source bytes read directly from the preprocessing buffer")
    if options.headers:
        preprocessing = [row for row in output.splitlines() if row.startswith("preprocess |")]
        assert len(preprocessing) == batches * options.runs, output
        # An immediate hit in the warm include cache can bypass the
        # shared prefix path. Keep both observations visible.
        for label, index in (("first", 0), ("last", options.runs - 1)):
            rows = preprocessing[index::options.runs]
            copies = sum(values(r"(\d+) header cop"))
            reused = sum(values(r"(\d+) reused bytes?"))
            hits = sum(values(r"(\d+) header hits?"))
            steps = sum(values(r"(\d+) preprocessing steps"))
            shared = sum(values(r"(\d+) shared steps"))
            guarded = sum(values(r"(\d+) guarded steps"))
            assert steps and (not copies or shared)
            print(f"  {label} pass used {copies} shared header copies, {reused} bytes reused, {hits} header hits")
            print(f"  {steps} preprocessing steps, {shared} shared steps, {guarded} avoided by guards")


def compare(files, expected):
    # Start a fresh compiler for each leg. Discard its first pass so pipeline
    # setup and buffer growth do not affect the warm measurements.
    rows = {"CPU": [], "Metal": []}
    load = os.getloadavg()[0]
    for backend in ("CPU", "Metal", "Metal", "CPU"):
        flags = ["--cpu"] if backend == "CPU" else []
        for src in files:
            src.with_suffix(".o").unlink(missing_ok=True)
        _, output = sample(CC, *flags, "--profile", "--repeat", str(options.runs),
                           "--batch-size", str(len(files)), "-c", *files)
        assert [src.with_suffix(".o").read_bytes() for src in files] == expected, backend

        # The fixture fits in one batch. Both phases report process CPU time
        # and Metal also reports GPU time. GPU time overlaps wall time.
        passes = rows[backend]
        phase = [0.0, 0.0, 0.0]
        count = 0
        for line in output.splitlines():
            if " ms wall" not in line and " ms preprocessing" not in line:
                continue
            values = {k: float(t) for t, k in re.findall(r"([0-9.]+) ms (wall|preprocessing|CPU|GPU)", line)}
            assert ("GPU" in values) == (backend == "Metal"), line
            phase[0] += values.get("wall", 0.0) + values.get("preprocessing", 0.0)
            phase[1] += values["CPU"]
            phase[2] += values.get("GPU", 0.0)
            if "wall" in values:
                if count:
                    passes.append(phase)
                phase = [0.0, 0.0, 0.0]
                count += 1
        assert count == options.runs and output.count(" ms preprocessing") == options.runs * options.headers, output

    samples = 2 * (options.runs - 1)
    print(f"CPU, Metal, Metal, CPU | {samples} warm samples each | 1 minute load {load:.1f} to {os.getloadavg()[0]:.1f}")
    for backend, passes in rows.items():
        wall, cpu, gpu = zip(*passes)
        p95 = sorted(wall)[math.ceil(samples * 0.95) - 1]
        device = f" | {statistics.median(gpu):.3f} ms GPU" if backend == "Metal" else ""
        print(f"{backend} | {statistics.median(wall):.3f} ms wall median | {p95:.3f} ms wall p95"
              f" | {statistics.median(cpu):.3f} ms process CPU{device}")


def measure(files, batches, *flags):
    args = [*flags, "-c", *files]
    cold, _ = sample(CC, *args)
    # A missing write must fail the comparison even if an older object had
    # exactly the expected bytes. Preserve the fresh-process result as well.
    for src in files:
        src.with_suffix(".o").replace(src.with_suffix(".fresh"))
    flag = "--stats" if options.stats else "--profile"
    _, output = sample(CC, flag, "--repeat", str(options.runs), *args)
    if options.stats:
        report_counts(output, batches)
        return
    times = [float(t) for t in re.findall(r"([0-9.]+) ms wall", output)]
    assert len(times) == options.runs * batches, output
    if options.headers:
        preprocessing = [float(t) for t in re.findall(r"([0-9.]+) ms preprocessing", output)]
        assert len(preprocessing) == len(times), output
        print(output.splitlines()[-2])
        warm = [sum(preprocessing[i::options.runs]) for i in range(1, options.runs)]
        print(f"median warm preprocessing: {statistics.median(warm):.3f} ms")
        times = [a + b for a, b in zip(times, preprocessing)]
    # The CLI repeats each batch in place. Sum the corresponding repetitions
    # across batches so each timed sample covers the entire input set.
    totals = [sum(times[i::options.runs]) for i in range(1, options.runs)]
    print(output.splitlines()[-1])
    print(f"{batches} batch{'es' if batches != 1 else ''}, fresh process including I/O: {cold:.3f} ms")
    print(f"median warm compile, excluding I/O ({len(totals)} runs): {statistics.median(totals):.3f} ms")


with tempfile.TemporaryDirectory(prefix="cmetal-bench-") as tmp:
    os.chdir(tmp)
    files = []
    def boundary(index):
        if not options.skew or index == 0:
            return options.functions * index // options.files
        tail = options.functions // 2
        return options.functions - tail + tail * (index - 1) // (options.files - 1)

    for j in range(options.files):
        src = Path(f"many{j}.c")
        begin, end = boundary(j), boundary(j + 1)
        src.write_text("".join(
            f"int fn_{i}(int x, int y) {{ int a = x + {i}; if (a < y) return y - a; return a ^ y; }}\n"
            for i in range(begin, end)))
        files.append(src)
    mode = ["--cpu"] if options.cpu else []
    objects = [s.with_suffix(".o") for s in files]
    shape = "skewed" if options.skew else "uniform"
    if options.headers:
        shape += ", shared header"
    print(f"{len(files)} file(s), {options.functions} functions, {shape}")
    sample(CC, "--cpu", "--batch-size", "1", "-c", *files)
    expected = [obj.rename(obj.with_suffix(".reference")).read_bytes() for obj in objects]
    if options.headers:
        # The reference corpus has no macros. Expansion must produce the same
        # instructions, symbol table and relocations as the literal functions.
        print("using a shared header and one macro invocation per function")
        Path("functions.h").write_text(
            "#pragma once\n#define ADD(x,y) ((x) + (y))\n"
            "#define DEFINE(name,k) int name(int x, int y) { int a = ADD(x,k); "
            "if (a < y) return y - a; return a ^ y; }\n")
        for j, src in enumerate(files):
            src.write_text('#include "functions.h"\n' + "".join(
                f"DEFINE(fn_{i},{i})\n" for i in range(boundary(j), boundary(j + 1))))
    if options.compare:
        compare(files, expected)
    else:
        for size in sorted({1, len(files)}):
            measure(files, len(files) // size, *mode, "--batch-size", str(size))
            assert [obj.with_suffix(".fresh").read_bytes() for obj in objects] == expected
            assert [obj.read_bytes() for obj in objects] == expected
            if size == 1 and len(files) > 1:
                for obj in objects:
                    obj.rename(obj.with_suffix(".individual"))

    # Exercise both branches of every generated function, including
    # symbols at the end of partially filled indirect threadgroups.
    harness = "".join(f"int fn_{i}(int, int);\n" for i in range(options.functions))
    harness += "static int (*const functions[])(int, int) = {\n"
    harness += "".join(f"    fn_{i},\n" for i in range(options.functions))
    harness += """};
int main(void) {
    for (int i = 0; i < (int)(sizeof functions / sizeof *functions); ++i) {
        if (functions[i](4, 2) != ((i + 4) ^ 2)) return 1;
        if (functions[i](-10001, 1) != 10002 - i) return 2;
    }
    return 0;
}
"""
    Path("main.c").write_text(harness)
    sample("xcrun", "clang", "-arch", "arm64", "main.c", *objects, "-o", "check")
    sample("./check")
    print("objects matched CPU output and linked calls passed")
