import json
import re
import os
import random
from pathlib import Path
from unittest.mock import patch

from .harness import CC, CLANG, MODE, ROOT, run, source, tokens, worker_for_test


def smoke():
    version = run(*CC, "--version").stdout
    assert re.fullmatch(r"cmetal \d+\.\d+\.\d+(?:-[a-z0-9.-]+)? \(arm64-apple-macos\)\n", version), version
    primes = ROOT / "examples/primes"
    run(*CC, primes / "main.c", primes / "prime.c", "-o", "primes")
    assert run("./primes").stdout == "2 3 5 7 11 13 17 19 23 29 31 37 41 43 47 53 59 61 67 71 73 79 83 89 97\n"
    fib = ROOT / "examples/fibonacci.c"
    run(*CC, fib, "-o", "fib")
    assert run("./fib").stdout == "0 1 1 2 3 5 8 13 21 34 55 89\n"
    mix = ROOT / "examples/mix"
    sizes = []
    for level in (2, 3):
        result = run(*CC, "--batch-size", "1", "--facts", f"-O{level}", "-fuse-ld=metal",
                     mix / "main.c", mix / "mix.c", "-o", "mix")
        row = json.loads(result.stdout.splitlines()[0])
        fingerprint = row["functions"][0]
        sizes.append(fingerprint["code_bytes"])
        assert row["cross_file_inlines"] == int(level == 3), row
        assert [b["target"] for b in fingerprint["direct_branches"]] == (["_mix_byte"] if level == 2 else [])
        assert run("./mix").stdout == "d40895c0\n"
        for text in ("", "雪", "shift" * 127):
            state = 17
            for byte in text.encode():
                state = ((state ^ byte) * 33) & 0xffffffff
            assert run("./mix", text).stdout == f"{state:08x}\n"
    assert sizes[1] < sizes[0], sizes
    polygon = ROOT / "examples/polygon.c"
    for cc in (CC, CLANG):
        run(*cc, polygon, "-o", "polygon")
        assert run("./polygon").stdout == "area 24.0  perimeter 24.0\n"
    a = source("part one.c", "static int f(int x){return x+1;} int next(int x){return f(x);}")
    b = source("part two.c", """int next(int);
        static int f(int x){return x*3;}
        int main(void) {return f(next(8)) != 27;}""")
    run(*CC, a, b, "-o", "two parts")
    run("./two parts")
    run(*CC, "-c", a, b)
    run(*CLANG, "part one.o", "part two.o", "-o", "linked")
    run("./linked")
    print("ok   recursion, libSystem, multiple objects and static linkage")


def expression(rng, depth):
    if not depth:
        return rng.choice(["x", "y", "0", "1", "0x35", "071", "100000", "2147483647"])
    a, b = expression(rng, depth - 1), expression(rng, depth - 1)
    op = rng.choice("+ - * / % < > <= >= == != || && | & ^ >> << ! ~".split())
    if op in ("!", "~"):
        return f"({op}({a}))"
    # Avoid signed overflow, invalid shifts and division by zero.
    if op in ("+", "-", "*"):
        a, b = f"({a} & 1023)", f"({b} & 1023)"
    elif op in ("/", "%"):
        b = f"(({b} & 63) + 1)"
    elif op in ("<<", ">>"):
        a, b = f"({a} & 1023)", f"({b} & 7)"
    return f"({a} {op} {b})"


def differential_sources():
    rng = random.Random(719)
    names = ["nested", "conditions", "loops", "assignments", "spill", "priority"]
    functions = [(ROOT / "tests/operations.c").read_text()]
    for i in range(128):
        name = f"case_{i}"
        names.append(name)
        functions.append(f"int {name}(int x, int y) {{return {expression(rng, 4)};}}")
    # Leave the nested conditionals unparenthesized to test associativity.
    for i in range(64):
        name = f"choice_{i}"
        names.append(name)
        a, b, c, d, e = (expression(rng, 2) for _ in range(5))
        test = f"x > y && {a} || y == 1"
        body = f"{test} ? {b} ? {c} : {d} : {e}" if i % 2 else f"{test} ? {b} : {c} ? {d} : {e}"
        functions.append(f"int {name}(int x, int y) {{return {body};}}")
    candidate = source("candidate.c", "\n".join(functions))
    declarations = "\n".join(f"int {n}(int, int);" for n in names)
    calls = "\n".join(f'printf("{n} %d %d %d\\n", x, y, {n}(x,y));' for n in names)
    harness = source("harness.c", f"""
#include <stdio.h>
{declarations}
int entry8(int,int,int,int,int,int,int,int);
static int count;
int tick(int n) {{ ++count; return n; }}
int external8(int a,int b,int c,int d,int e,int f,int g,int h) {{
    return a*2 - b*3 + c*5 - d*7 + e*11 - f*13 + g*17 - h*19;
}}
int main(void) {{
    printf("%d\\n", entry8(1,2,3,4,5,6,7,8));
    for (int x = -9; x <= 9; ++x) for (int y = -4; y <= 4; ++y) {{
        {calls}
        printf("tick %d\\n", count);
    }}
    return 0;
}}
""")
    return candidate, harness, len(names) * 19 * 9


def differential():
    candidate, harness, count = differential_sources()
    # The host object is identical across builds. A shared optimization
    # error can pass CPU/Metal verification and still fail at execution.
    run(*CLANG, "-c", harness, "-o", "harness.o")
    run(*CLANG, "harness.o", candidate, "-o", "expected")
    expected = run("./expected").stdout.splitlines()
    for level in ("-O0", "-O2", "-O3", "-O1"):
        run(*CC, level, "-c", candidate, "-o", "mc.o")
        run(*CLANG, "harness.o", "mc.o", "-o", "actual")
        actual = run("./actual").stdout.splitlines()
        assert len(actual) == len(expected), (level, len(actual), len(expected))
        for a, e in zip(actual, expected):
            assert a == e, f"{level} got {a}, Clang returned {e}"
    # Compile the entire program and exercise the same cases through
    # cross-file inlining and the CMetal calling convention at both ends.
    result = run(*CC, "-O3", "--facts", candidate, harness, "-o", "program")
    assert sum(json.loads(row)["cross_file_inlines"] for row in result.stdout.splitlines()) > 0
    assert run("./program").stdout.splitlines() == expected
    # The default level must match explicit -O1, even after a repeated build.
    run(*CC, "--repeat", "2", "-c", candidate, "-o", "again.o")
    assert Path("mc.o").read_bytes() == Path("again.o").read_bytes()
    info = run("otool", "-hrv", "mc.o").stdout
    assert "ARM64" in info and "BR26" in info and "_tick" in info
    assert "_unused" not in run("nm", "mc.o").stdout
    print(f"ok   {count:,} function results per level match Clang at -O0 through -O3, plus ABI and side effects")


def boundaries():
    # Put every part of a source fragment at a chunk boundary in turn.
    chunks = []
    size = 0
    for i in range(128):
        padding = " " * ((i - size) % 128)
        fn = padding + f"""int align{i:03}(int argument) {{
    /* */ int value = 123456; // }} / *
    long unsigned long int wide = 0x89abcdef01234567uLL;
    if ((unsigned short)(wide >> 48) != 0x89ab || (unsigned)wide != 0x1234567) return 0;
    if ((argument ? wide ? 3 : 4 : 5) != 3) return 0;
    switch (wide) {{ case 0x89abcdef01234567ULL: break; default: return 0; }}
    /* {{{{ // **/ if (argument >= 1 && argument != 3) value++;
    if ('}}' != 125 || '\\n' != 10 || '\\'' != 39 || '\\\\' != 92) return 0;
    return value + argument;
}}
"""
        chunks.append(fn)
        size += len(fn)
    chunks.append("int main(void){")
    for i in range(128):
        chunks.append(f"if (align{i:03}(2) != 123459) return 1;")
    chunks.append("return 0;} // no newline")
    code = source("align.c", "".join(chunks))
    run(*CC, code, "-o", "align")
    run("./align")
    longname = "abcdefghijklmnopqrstuvwxyz" * 12
    exact = f"int main(void){{ int {longname}=7;return {longname} - 7;}}"
    run(*CC, source("long.c", exact.ljust(1024)), "-o", "long")
    run("./long")
    # Empty chunks, densely repeated prototypes and declarations in a
    # different order from the definitions stress the parallel header merge.
    dense = " " * 512 + "int f();" * 70 + """
        int odd(int); int even(int);
        int even(int x){if (x == 0) return 1; return odd(x - 1);}
        int odd(int x){if (x == 0) return 0; return even(x - 1);}
        int main(void){return f() != 1;}
        int f(void){return odd(11);}
    """
    run(*CC, source("dense.c", dense), "-o", "dense")
    run("./dense")
    print("ok   all 128 chunk alignments, long identifiers, dense headers and mutual recursion")


def declaration_headers():
    # Move every declaration across every chunk boundary. Mix more headers
    # than the cache can hold with prototypes, groups and block statics that
    # depend on earlier declarations.
    prototypes = "".join(f"int p{i}();" for i in range(28))
    body = prototypes + """
        int p0(void){return 1;} int left=4,right=6;
        int add(int,int); int twice(int x){static int n=3;return x+x+n;}
        int add(int x,int y){return x+y;} int call(int f(int),int x){return f(x);}
        int main(void){return call(twice,add(left,right))!=23 || p0()!=1;}
    """
    files = [source(f"headers-{i}.c", " " * i + body) for i in range(128)]
    run(*CC, "--batch-size", "64", "-O2", "-c", *files)
    objects = [f.with_suffix(".o") for f in files]
    expected = objects[0].read_bytes()
    assert expected and all(obj.read_bytes() == expected for obj in objects)
    run(*CLANG, objects[-1], "-o", "headers")
    run("./headers")

    # The token-sized backend of a sparse file can have less than one
    # extra declaration slot per chunk. No declaration may be dropped.
    sparse = source("sparse-headers.c", " " * (1 << 20) + body)
    run(*CC, "-O2", "-c", sparse)
    assert sparse.with_suffix(".o").read_bytes() == expected

    for n, bad, message in (
        (0, "int f(void){return 0;}int f(void){return 1;}", "duplicate function definition"),
        (6, "int f(int);int f(void);", "conflicting function declarations"),
        (11, "int f(int);int f(double);", "conflicting function declarations"),
    ):
        files[n].write_text("int z();" * n + bad)
        error = run(*CC, "-O2", "-c", files[n], fails=True).stderr
        assert message in error, error
        assert objects[n].read_bytes() == expected
    print("ok   cached and ordered headers at every chunk alignment, sparse input and redeclarations")


def routine_layout():
    # Compare the same file on its own and in a mixed batch. Reordering
    # changes the base offsets of the shared symbol, IR and code arenas.
    # Vary string lengths and local/export positions across group boundaries.
    units = []
    for n in (31, 32, 33, 63, 64, 65, 257, 1025):
        definitions = []
        for i in range(n):
            storage = "static " if n != 65 and i % 5 == 1 else ""
            name = "f" + "n" * (i % 23) + f"_{n}_{i}"
            definitions.append(f"{storage}int {name}(int x){{return x+{i};}}")
        units.append(source(f"layout-{n}.c", " " * 16384 + "\n".join(definitions)))

    # A disqualifying property can first appear in the last lane or
    # the last group. Check both the general layout and its diagnostics.
    prefix = " " * 16384 + "".join(f"int a{i}(int n){{return n+{i};}}" for i in range(95))
    for j, end in enumerate((
        "int last(int n){return a0(n)+1;}",
        "const char *last(void){return __func__;}",
        "int last = 42;",
        "int a0(int); extern int a42(int); int a94(int);",
        "int last(int); int last(int n){return a73(a94(n));}",
        "static int last(int); static int last(int n){return n;}",
        "inline int last(int n){return a43(n);}",
        "int last(void) __attribute__((weak)); int last(void){return 1;}",
    )):
        units.append(source(f"layout-other-{j}.c", prefix + end))

    for opts in (("-O0",), ("-O2",), ("-O1", "-g")):
        run(CC[0], "--cpu", *opts, "-c", *units)
        expected = [p.with_suffix(".o").read_bytes() for p in units]
        for size, inputs in (("1", units), ("64", list(reversed(units)))):
            run(*CC, *opts, "--batch-size", size, "-c", *inputs)
            for p, obj in zip(units, expected):
                assert obj and p.with_suffix(".o").read_bytes() == obj, (opts, p)
    # The ordered merge can encounter a duplicate after publishing many
    # symbols. No speculative buckets can survive the restart.
    saved = units[-1].with_suffix(".o").read_bytes()
    for end, message in (
        ("int a12(void);", "conflicting function declarations"),
        ("int a70(int n){return n;}", "duplicate function definition"),
        ("static int last(int);", "expected a function body"),
        ("int last(void){return unknown_name;}", "unknown variable"),
        ("int first_error(void){return missing_first;}\n"
         "int last(void){return missing_last;}", "unknown variable"),
    ):
        units[-1].write_text(prefix + end)
        expected = run(CC[0], "--cpu", "-c", units[-1], fails=True).stderr
        assert message in expected, expected
        for inputs in ([units[-1]], [units[0], units[-1], units[4]]):
            error = run(*CC, "-c", *inputs, fails=True).stderr
            assert error == expected, (error, expected)
            assert units[-1].with_suffix(".o").read_bytes() == saved
    program = source("layout-main.c", prefix + """
        int main(void) {
            return a73(a94(2)) != 169 || a0(a54(0)) != 54 || a2(a5(3)) != 10;
        }
    """)
    run(*CC, "-O1", program, "-o", "layout-main")
    run("./layout-main")
    print("ok   parallel symbol indexing, object layouts, partial groups and redeclarations")


def batches():
    # Reuse the same private name in all files. End a line comment exactly
    # at EOF so a missing sentinel could swallow the following input.
    units = []
    for i, padding in enumerate([3, 0, 41, 1003, 198, 21, 0, 0, 0, 5]):
        code = " " * padding + f"""
static int shared(int x) {{ return x + {i}; }}
int unit{i}(int x) {{ return shared(x) * 3; }} // EOF"""
        if i == 4:
            # Far more symbols than workers. Each worker must process more
            # than one function without reusing its previous locals or IR.
            code = "".join(f"int dense{j}(){{return {j};}}" for j in range(100)) + code
        units.append(source(f"unit{i}.c", code))
    calls = " || ".join(f"unit{i}(7) != {(7+i)*3}" for i in range(len(units)))
    decls = "".join(f"int unit{i}(int);" for i in range(len(units)))
    main = source("combined.c", decls + "int dense99(void);int main(void){return "
                  + calls + " || dense99() != 99;}")
    objects = [path.with_suffix(".o") for path in units]
    log = run(*CC, "--profile", "--batch-size", "3", "--repeat", "3", "-c", *units).stderr
    expected = [obj.read_bytes() for obj in objects]
    for obj in objects:
        obj.rename(obj.with_suffix(".baseline"))
    run(*CC, "--batch-size", "1", "-c", *units)
    entries = re.findall(r"(\d+) files?, .*?\| (\d+) buffer allocations,", log)
    assert [int(n) for n, _ in entries] == [3]*9 + [1]*3, log
    assert int(entries[0][1]) > 0 and int(entries[3][1]) > 0
    assert all(growth == "0" for _, growth in entries[1:3] + entries[4:]), log
    assert [obj.read_bytes() for obj in objects] == expected
    run(*CC, "--batch-size", "4", main, *reversed(units), "-o", "combined")
    run("./combined")

    # Fill the one-MiB budget exactly, then force a new submission.
    left = source("left.c", "int left(){return 4;}".ljust(1 << 19))
    right = source("right.c", "int right(){return 5;}".ljust(1 << 19))
    log = run(*CC, "--profile", "-c", left, right, units[0]).stderr
    assert re.findall(r"(\d+) files?,", log) == ["2", "1"], log
    assert objects[0].read_bytes() == expected[0]
    print("ok   unequal batches, buffer growth and reuse, dense symbols and byte-budget splits")


@patch.dict(os.environ, CMETAL_CPU_JOBS="8")
def cpu_file_workers():
    if MODE != "--cpu":
        return

    # More files than worker slots, each with the same private names.
    # Include uneven slices and a dense file that forces a full retry.
    files = []
    for i in range(17):
        # The largest file starts last in input order and first in the
        # work queue. Keep it below the threshold for splitting a batch.
        padding = " " * (70000 if i == 16 else 4096 + (i * 3209) % 12288)
        files.append(source(f"lane{i}.c", padding + f"""
struct Pair {{ int lo, hi; }};
static struct Pair p = {{ {i}, {i + 1} }};
static int helper(int x) {{ return x ? p.lo + x : p.hi; }}
int entry{i}(int x) {{ return helper(x) + {i}; }}
"""))
    files.insert(5, source("dense-lane.c", "int " + ",".join(f"a{n}" for n in range(512)) + ";\n"
                           "int end(void) { return a511; }\n"))
    objects = [p.with_suffix(".o") for p in files]
    flags = ["-g", "-O2", "-c"]
    log = run(*CC, *flags, "--stats", *files).stderr
    assert "8 CPU worker slots" in log and "symbol retries 1" in log and " ms " not in log, log
    expected = [obj.replace(obj.with_suffix(".batch")).read_bytes() for obj in objects]
    run(*CC, *flags, "--batch-size", "1", *files)
    assert [obj.replace(obj.with_suffix(".serial")).read_bytes() for obj in objects] == expected
    log = run(*CC, *flags, "--profile", "--repeat", "3", *reversed(files)).stderr
    assert log.count(" ms CPU") == log.count(" ms wall") == 3 and " ms GPU" not in log, log
    assert [obj.read_bytes() for obj in objects] == expected

    # Parallel work must still diagnose the first bad input and leave
    # earlier output files untouched.
    files[3].write_text("int fail(void) { return missing; }")
    files[-1].write_text(" " * 70000 + "int later(void) { /*")
    error = run(*CC, *flags, *files, fails=True).stderr
    assert "lane3.c:" in error and "unknown variable" in error, error
    assert [obj.read_bytes() for obj in objects] == expected
    print("ok   CPU worker scratch, debug objects, retry, input order and error isolation")
    cpu_preprocessor_workers()
    cpu_range_workers()


def cpu_range_workers():
    # A single large file can use several workers, including in a batch.
    # Include imports, initializers, private names, cross-range calls and
    # a file with no initializer jobs between files that have them.
    large = source("ranges.c", " " * 131072 + """
struct Pair { int a, b; };
static struct Pair data = { 2, 3 };
extern int other(int);
int range0(int x) { return data.a + x; }
""" + "".join(
        f"static int value{i} = {i};\n"
        f"int range{i}(int x) {{ return range{i - 1}(x) + value{i}; }}\n"
        for i in range(1, 161)) +
        "int total(void) { return other(range160(1)); }\n")
    # A cluster of longer functions splits inside a regular group of 16.
    # Deliberately put their declarations and definitions in opposite orders.
    declarations = "".join(f"unsigned step{i}(unsigned);\n" for i in range(8))
    bodies = "".join(f"unsigned step{i}(unsigned x) {{\n" + f"x += {i + 1};\n" * 300 +
                     "return x; }\n" for i in reversed(range(8)))
    large.write_text(large.read_text() + declarations + bodies)
    other = source("other.c", "int other(int x) { return x * 2; }")
    small = source("small.c", "static int data = 5; int extra(void) { return data; }")
    for args in ([large], [small, other, large], [large, other, small]):
        for jobs in (1, 3, 32):
            with patch.dict(os.environ, CMETAL_CPU_JOBS=str(jobs)):
                report = run(*CC, "-g", "-O2", "--stats", "--repeat", "2", "-c", *args).stderr
            actual = [p.with_suffix(".o").read_bytes() for p in args]
            if jobs == 1:
                assert "CPU worker slots" not in report, report
                expected = actual
            else:
                assert f"{min(8, jobs)} CPU worker slots" in report, report
                assert actual == expected, (args, jobs)
    main = source("range-main.c", declarations + "int total(void); int extra(void);"
                  "int main(void) { return total() != 25766 || extra() != 5 || step7(step0(1)) != 2701; }")
    run(*CLANG, main, "ranges.o", "other.o", "small.o", "-o", "ranges")
    run("./ranges")
    saved = large.with_suffix(".o").read_bytes()
    for invalid in ("0", "-1", "2x", "4294967296"):
        with patch.dict(os.environ, CMETAL_CPU_JOBS=invalid):
            error = run(*CC, "-c", large, fails=True).stderr
        assert "CMETAL_CPU_JOBS must be a positive integer" in error, error
        assert large.with_suffix(".o").read_bytes() == saved
    large.write_text(large.read_text() + "int bad(void) { return missing_range; }")
    for jobs in (1, 8):
        with patch.dict(os.environ, CMETAL_CPU_JOBS=str(jobs)):
            error = run(*CC, "-c", large, other, fails=True).stderr
        if jobs == 1:
            assert "unknown variable" in error, error
            first = error
        assert error == first and large.with_suffix(".o").read_bytes() == saved
    print("ok   CPU worker limits, parallel ranges, private storage, calls and diagnostics")


def cpu_preprocessor_workers():
    # Roots can share one header, then must resume in separate output spans.
    # Use macros that expand past the initial estimate for every root.
    source("lane-macros.h", """#pragma once
#define GEN(name, n) int name(int x) { int y = x * (n); return x > y ? y : x + (n); }
""")
    roots = []
    for i in range(17):
        body = '#include "lane-macros.h"\n' + "".join(
            f"GEN(f{i}_{k},{k})\n" for k in range(180 + i))
        roots.append(source(f"macro-lane{i}.c", body))
    flags = ["-g", "-O2", "-c"]
    objects = [p.with_suffix(".o") for p in roots]
    report = run(*CC, *flags, "--stats", *roots).stderr
    first = next(line for line in report.splitlines() if line.startswith("preprocess |"))
    assert "CPU worker slots" in first and "16 header copies" in first, first
    assert int(re.search(r"(\d+) output resumes", first)[1]) >= len(roots), first
    expected = [p.replace(p.with_suffix(".batch")).read_bytes() for p in objects]
    run(*CC, *flags, "--batch-size", "1", *roots)
    assert [p.replace(p.with_suffix(".serial")).read_bytes() for p in objects] == expected
    report = run(*CC, *flags, "--profile", "--repeat", "3", *reversed(roots)).stderr
    assert report.count(" ms preprocessing") == report.count(" ms wall") == 3, report
    assert report.count(" ms CPU") == 6 and " ms GPU" not in report, report
    assert [p.read_bytes() for p in objects] == expected
    for j in (7, 11):
        with roots[j].open("a") as output:
            output.write("#error bad_root\n")
    error = run(*CC, *flags, *roots, fails=True).stderr
    assert "macro-lane7.c:" in error and "bad_root" in error, error
    assert [p.read_bytes() for p in objects] == expected
    print("ok   CPU preprocessor workers, shared headers, growth and diagnostics")


def batch_storage():
    # Each root's preprocessor state is dead before parsing starts. A
    # shared header, then a literal large enough to grow the workspace,
    # then a second preprocessing pass exercise both directions of reuse.
    source("state.h", "#define ADDEND 23\n")
    sources = []
    for n in range(64):
        body = '#include "state.h"\nstatic const char table[]="' + "a"*3072 + '";\n'
        body += f"int entry{n}(void){{return table[{n}]+ADDEND+{n};}}\n"
        sources.append(source(f"state{n}.c", body))
    log = run(*CC, "--stats", "--batch-size", "64", "--repeat", "2", "-c", *sources).stderr
    if MODE == "--verify":
        shared = list(map(int, re.findall(r"(\d+) shared state bytes", log)))
        assert len(shared) == 2 and shared[0] == shared[1] >= 64 * (1 << 20), log
        tokens = list(map(int, re.findall(r"(\d+) shared token bytes", log)))
        assert len(tokens) == 2 and tokens[0] == tokens[1] >= 4 * (1 << 20), log
    plans = [tuple(map(int, row)) for row in re.findall(
        r"(\d+) symbol slots of (\d+), (\d+) symbol bytes avoided, symbol retries (\d+)", log)]
    assert len(plans) == 2
    for slots, bound, saved, retries in plans:
        assert slots * 4 < bound and saved > 0 and not retries, log
    declarations = "".join(f"int entry{n}(void);\n" for n in range(64))
    checks = "".join(f"if(entry{n}()!={120+n})return 1;\n" for n in range(64))
    main = source("check-state.c", declarations + "int main(void){\n" + checks + "return 0;}\n")
    run(*CLANG, main, *(s.with_suffix(".o") for s in sources), "-o", "check-state")
    run("./check-state")

    # A short name list exceeds the initial bound. On retry the compiler
    # must preserve the earlier unit and move the following unit's base.
    def names(prefix, count):
        return "".join("int " + ",".join(f"{prefix}{j}" for j in range(at, min(at+96, count)))
                       + ";\n" for at in range(0, count, 96))

    packed = source("packed-slots.c", '#include "state.h"\n' + names("p", 4096) +
                    "int last(void){p4095=ADDEND;return p4095;}\n")
    other = source("more-slots.c", names("w", 2777))
    batch = [sources[3], packed, other, sources[-1]]
    flags = ["-g", "-O1", "--stats", "-c"]
    report = run(*CC, *flags, "--repeat", "2", *batch).stderr
    assert re.findall(r"symbol retries (\d+)", report) == ["1", "0"], report
    objects = [s.with_suffix(".o") for s in batch]
    expected = [obj.read_bytes() for obj in objects]
    run(*CC, *flags, "--batch-size", "1", *reversed(batch))
    assert [obj.read_bytes() for obj in objects] == expected
    caller = source("check-slots.c", "int last(void);int main(void){return last()!=23;}")
    run(*CLANG, caller, *objects, "-o", "check-slots")
    run("./check-slots")

    # A true limit error and a later diagnostic both remain visible.
    # No partially compiled sibling may be staged over an existing file.
    overflow = source("too-many.c", names("m", 16385))
    invalid = source("later-error.c", names("n", 1201) + "int bad(void){return missing;}")
    saved = objects[0]
    saved.write_bytes(b"keep")
    for bad, message in ((overflow, "too many symbols"), (invalid, "unknown variable")):
        error = run(*CC, "-c", batch[0], bad, fails=True).stderr
        assert message in error and bad.name in error, error[:240]
        assert not bad.with_suffix(".o").exists() and saved.read_bytes() == b"keep"
    print("ok   storage reuse for 64 roots, dense symbol retry, shifted offsets and diagnostic recovery")


def type_storage():
    # Each dense file outgrows just one type table. Its neighbor uses
    # names at the same indices, with different sizes and layouts.
    def member_names(prefix, n):
        return ",".join(f"{prefix}{i}" for i in range(n))

    tags = "".join(f"struct T{i};" for i in range(65))
    signatures = "".join(
        f"typedef int (*P{i})(" + ",".join("ABCDE"[i // (5**j) % 5] for j in range(3)) + ");"
        for i in range(65))
    inputs = [
        source("tp-a.c", "typedef short N; N a(N x){return x-1;}"),
        source("tp-fields.c", "struct S{int " + member_names("m", 513) +
               ";};int get(struct S *s){return s->m512;}"),
        source("tp-enum.c", "enum E{" + member_names("e", 257) + "};int f(void){return e256;}"),
        source("tp-tags.c", tags + "struct T64{long a;};long get(struct T64 t){return t.a;}"),
        source("tp-fn.c", "typedef int A;typedef float B;typedef double C;typedef long D;typedef short E;" +
               signatures + "int invoke(P64 p){return p(1,2,3);}"),
        source("tp-b.c", "typedef long N; N b(N x){return x+1;}"),
    ]
    flags = ["--stats", "-O2", "-g", "-c"]
    log = run(*CC, *flags, "--repeat", "2", *inputs).stderr
    assert re.findall(r"type retries (\d+)", log) == ["1", "0"], log
    objects = [s.with_suffix(".o") for s in inputs]
    expected = [s.read_bytes() for s in objects]
    run(CC[0], "--cpu", *flags, "--batch-size", "1", *reversed(inputs))
    assert [s.read_bytes() for s in objects] == expected

    # Type growth can expose a dense name list on the second pass.
    both = source("tp-both.c", "enum E{" + member_names("e", 257) + "};int " +
                  member_names("s", 300) + ";int f(void){return s299+e256;}")
    log = run(*CC, *flags, "--repeat", "2", both, inputs[0]).stderr
    for table in ("type", "symbol"):
        assert re.findall(table + r" retries (\d+)", log) == ["1", "0"], log
    assert objects[0].read_bytes() == expected[0]
    print("ok   private type tables, shifted field and callback indices, type and symbol retries")


def symbol_grids():
    def scheduled(log, expected, sparse=False):
        if MODE != "--verify":
            return
        counts = re.findall(r"(\d+) parse jobs, (\d+) initializer jobs, (\d+) symbol jobs", log)
        assert counts and all(tuple(map(int, v)) == expected for v in counts), log
        if sparse:
            sizes = re.findall(r"(\d+) scheduled threads, (\d+) direct threads", log)
            assert sizes and all(int(compact) < int(direct) for compact, direct in sizes), log
            assert re.search(r"[1-9]\d* shared scratch bytes", log), log

    # Cover empty queues, an imported symbol and an initializer in slot
    # zero that also owns a prototype check. Pad the last input to make
    # a source-sized dispatch much larger than the work it contains.
    edge = source("grid-direct.c", "int edge(void){return 5;}".ljust(8192))
    result = run(*CC, "--stats", "-c", edge)
    if MODE == "--verify":
        assert "direct symbol dispatch, 512 threads" in result.stderr, result.stderr
        assert re.search(r"[1-9]\d* shared scratch bytes", result.stderr), result.stderr
    empty = source("grid-empty.c", "typedef int Scalar;\n".ljust(8193))
    external = source("grid-extern.c", "extern int value;\n".ljust(8303))
    sparse = source("grid-sparse.c", """
int value=29;
int pending(int n, int row[n]);
int entry(void){return value;}
""".ljust(1 << 19))
    for paths, jobs in [([empty], (0, 0, 0)), ([external], (0, 0, 1)),
                        ([empty, external, sparse], (2, 1, 4))]:
        result = run(*CC, "--stats", "--repeat", "2", "-c", *paths)
        scheduled(result.stderr, jobs, sparse in paths)
    assert "_entry" in run("nm", "grid-sparse.o").stdout

    # Every file fits one chunk. Both queues outgrow the 65 scratch
    # slots and the last group has unused lanes. Compare against
    # direct, single-file CPU jobs in reverse order.
    short = [source(f"slot{i}.c", f"int a={i},b={i + 1},c={i + 2};"
                    f"int x(void){{return a+{i};}}int y(void){{return b+c+{i + 3};}}")
             for i in range(65)]
    result = run(*CC, "--stats", "--batch-size", "65", "--repeat", "2", "-c", *short)
    scheduled(result.stderr, (130, 195, 325))
    before = [s.with_suffix(".o").read_bytes() for s in short]
    run(CC[0], "--cpu", "--batch-size", "1", "-c", *reversed(short))
    assert [s.with_suffix(".o").read_bytes() for s in short] == before

    # Both lists exceed the pool of 4096 parser stacks. Include holes
    # between data and functions and change the input order on reuse.
    n = 4137
    units = []
    for group in range(3):
        lines = []
        for j in range(group, n, 3):
            lines.append(f"int v{j}={j+1}; int f{j}(void){{return v{j};}}")
        units.append(source(f"grid-{group}.c", "\n".join(lines).ljust(112000)))
    first = None
    for order in (units, units[::-1]):
        result = run(*CC, "-g", "--stats", "--repeat", "2", "-c", *order)
        scheduled(result.stderr, (n, n, 2*n))
        actual = [path.with_suffix(".o").read_bytes() for path in units]
        if first is not None:
            assert first == actual
        first = actual
    samples = (0, 1, 31, 32, 127, 128, 1023, 4095, 4096, n-1)
    declarations = "".join(f"int f{j}(void);" for j in samples)
    condition = "||".join(f"f{j}()!={j+1}" for j in samples)
    probe = source("grid-client.c", declarations + "int main(void){return " + condition + ";}")
    run(*CLANG, probe, *(path.with_suffix(".o") for path in units), "-o", "grid-test")
    run("./grid-test")
    print("ok   empty and sparse symbol lists, 4137 functions and initializers across reordered debug builds")


def batch_errors():
    good = source("good.c", "int good(int x){ return x + 1; }")
    bad = source("wrong.c", "int wrong(){\nreturn missing;}")
    empty = source("empty.c", "")
    lexical = source("lexical.c", "int fail(){/*")
    sentinels = [source(p.with_suffix(".o"), "existing") for p in (good, bad, empty, lexical)]
    for inputs, msg in [
        ([good, bad, empty, lexical], "wrong.c:2:8: error: unknown variable"),
        ([good, empty, bad], "empty.c:1:1: error: expected at least one function"),
        ([lexical, good, bad], "lexical.c:1:14: error: unterminated"),
    ]:
        result = run(*CC, "-c", *inputs, fails=True)
        assert msg in result.stderr, result.stderr
        assert all(obj.read_text() == "existing" for obj in sentinels)
    for count in ("0", "-1", "2049", "2x"):
        assert "invalid batch size" in run(*CC, "--batch-size", count, good, fails=True).stderr
    os.link(good, "alias.o")
    assert "overwrite input" in run(*CC, "-c", good, "-o", "alias.o", fails=True).stderr
    assert "duplicate output" in run(*CC, "-c", good, good, fails=True).stderr
    print("ok   mixed errors, input order, batch output protection and CLI limits")


def indexed_lines():
    # Dense lines need one descriptor per byte plus the newline or EOF.
    # Exercise both sides of the packed length limit and chunk boundaries.
    sizes = [*range(10), 511, 512, 513, 1022, 1023, 1024, 1025]
    rows = [";" * n for n in sizes]
    for size in (1023, 1024, 1025):
        unit = source("dense.c", "#define Q 1\r\n" + "\r\n".join([*rows, ";" * size]))
        result = run(*CC, "--stats", "-E", unit)
        assert result.stdout.split() == [*rows[1:], ";" * size]
        if MODE == "--verify":
            assert re.search(r"[1-9]\d* parallel line copies", result.stderr), result.stderr
    # A cached object replacement still participates in argument prescan,
    # function invocation across lines and later stringification.
    unit = source("aliases.c", r'''#define A B
#define B  7  /**/
#define F PLUS
#define PLUS(x) ((x)+A)
#define QUOTE(x) #x
#define SHOW(x) QUOTE(x)
#define DUP(x) x x
#define C ' '
#define S "a b"
#define COUNT __COUNTER__
#define LINE __LINE__
DUP(F(A)) SHOW(A+C/**/S)
F
(A) COUNT DUP(COUNT) LINE
''')
    expected = run(*CLANG, "-E", "-P", unit).stdout
    assert tokens(run(*CC, "-E", unit).stdout) == tokens(expected)
    # The same lexical spans have different live macro bindings in each
    # root and after restoring a macro in the middle of a line.
    header = r'''#define ADD(a,b) ((a)+(b))
int ENTRY(void) {
#pragma push_macro("VALUE")
#undef VALUE
#define VALUE 19
    int a = VALUE + _Pragma("pop_macro(\"VALUE\")") VALUE;
    int b = __COUNTER__ + 4;
    int _local = 'x' /**/ - 'x' + 1\
0;
    int c = ADD(
        __COUNTER__, 1'0);
    int d = 0;
'''
    header += "\n".join([*rows, " " * 1023, "\t" * 1024]) + "\n"
    header += "    d += " + " " * 1009 + "VALUE;\n"
    header += "    return a + b + c + _local + d;\n}"
    source("indexed.h", header.replace("\n", "\r\n"))
    roots = []
    for name, value in (("left", 7), ("right", 31)):
        unit = source(name + ".c", f'#define ENTRY {name}\n#define VALUE {value}\n#include "indexed.h"\n')
        roots.append(unit)
        expected = run(*CLANG, "-std=c23", "-E", "-P", unit).stdout
        result = run(*CC, "-std=c23", "-E", unit).stdout
        assert tokens(result) == tokens(expected)
    main = source("index-main.c", "int left(void), right(void);\n"
                  "int main(void){return left()!=58 || right()!=106;}\n")
    # Compilation can reuse the scratch occupied by the line index. A warm
    # repeat has to produce the same answers after that reuse.
    run(*CC, "-std=c23", "--repeat", "2", "-MMD", *roots, main, "-o", "indexed")
    run("./indexed")
    assert Path("indexed.d").read_text().split().count("indexed.h") == 1
    bad = source("index-map.c", "#define K 1\r\n" + (" \r\n" * 360) +
                 "int missing(void){return K + \\\r\n   unknown;}\r\n")
    result = run(*CC, "-c", bad, fails=True)
    assert "index-map.c:363:4:" in result.stderr, result.stderr
    print("ok   dense normalized lines, shared header macro changes, scratch reuse and spliced origins")


def output_resume():
    # All three roots first request a header. In the next dispatch
    # one fills the macro stream, one finishes, and the third stops in
    # the middle of a line containing generated strings and _Pragma.
    source("many.h", "#define PACK " + "; " * 1024 + "\n")
    many = source("many.c", '#include "many.h"\nint many(void){\n' + "PACK " * 6 + "\nreturn 7;}\n")
    source("short.h", "#define INC 1\n")
    short = source("short.c", '#include "short.h"\nint small(void){return 11+INC;}\n')
    pieces = [chr(97 + i) * (935 + i * 47) for i in range(18)]
    line = " ".join(f"TEXT({s})" for s in pieces[:5]) + ' _Pragma("once") '
    line += " ".join(f"TEXT({s})" for s in pieces[5:])
    source("resume.h", "#define TEXT(x) #x\nconst char text[] = " + line + ";\n")
    source("later.h", "#define LATER 13\n")
    wide = source("wide.c", '#include "resume.h"\n#include "resume.h"\n#include "later.h"\n'
                  'int wide(void){return LATER + sizeof text + text[0] + text[sizeof(text)-2];}\n')
    main = source("main.c", "int wide(void),small(void),many(void);\n"
                  f"int main(void){{return wide()!={13+sum(map(len,pieces))+1+97+114} || many()!=7 || small()!=12;}}\n")
    # Move output to a fresh buffer, then repeat with the high-water
    # allocations in place. Change which roots move in the second batch.
    jobs = [["--profile", "--repeat", "2", "-MMD", *map(str, roots), str(main), "-o", f"resume{j}"]
            for j, roots in enumerate(((many, short, wide), (wide, many, short)))]
    with worker_for_test() as send:
        replies = [send(job) for job in jobs]
    assert len(replies) == 2
    for j, reply in enumerate(replies):
        assert reply["status"] == 0, reply
        events = re.findall(r"(\d+) output resumes, (\d+) root replays", reply["stderr"])
        assert len(events) == 2 and int(events[0][0]) >= 3 and events[0][1] == "1", reply
        assert events[1] == ("0", "0"), reply
        expected = ["many.h", "short.h", "resume.h", "later.h"]
        if j:
            expected = expected[2:] + expected[:2]
        assert Path(f"resume{j}.d").read_text().split()[5:] == expected
        run(f"./resume{j}")

    # The next token by itself exceeds the entire initial slice.
    big = "x" * 23000
    source("big.h", big + "\n")
    tiny = source("tiny.c", '#include "big.h"\n')
    result = run(*CC, "--profile", "-E", tiny)
    assert result.stdout == big + "\n" and "1 output resumes, 0 root replays" in result.stderr
    source("bad.h", '#define JOIN(a,b) a##b\n' + " " * 5 + "int bad = " + "00+" * 1950 + "JOIN(7,UU);\n")
    bad = source("bad.c", '#include "bad.h"\n')
    result = run(*CC, "--profile", "-c", bad, fails=True)
    assert "bad.h:2:5866: error: invalid or out-of-range" in result.stderr, result.stderr
    print("ok   simultaneous output and macro stream growth, header continuation and diagnostic origins")


def shared_sources():
    # The first expansion fills a 4096-byte slot exactly. Put the growing
    # input on both sides of it to exercise both sentinel moves and reuse.
    prefix, suffix = 'const char exactly[]="', '";\n'
    width = 4096 - len(prefix) - len(suffix)
    source("exact.h", prefix + "x"*width + suffix)
    exact = source("exact.c", '#include "exact.h"\n')
    source("long-header.h", "int shared_proto(int);\n"*1300 + "#define N 73\n")
    grow = source("grow.c", '#include "long-header.h"\nint grow(void){ return N; }\n')
    small = source("small.c", "#define VALUE 18\nint little(void){return VALUE;}\n")
    plain = source("plain-tail.c", f"""
extern const char exactly[];
int grow(void),little(void);
int main(void){{
    return grow()!=73 || little()!=18 || exactly[{width}-1]!='x' || exactly[{width}]!=0;
}} // plain bytes to EOF""")
    lengths = {root: len(run(*CC, "-E", root).stdout) for root in (exact, grow, small)}
    assert lengths[exact] == 4096 and lengths[grow] > 16384
    reference = {}
    for order in ([exact, grow, small], [grow, plain, small, exact], [small, exact, grow, plain]):
        log = run(*CC, "--stats", "-g", "--repeat", "2", "-c", *order).stderr
        if MODE == "--verify":
            assert re.findall(r"(\d+) shared source bytes", log) == [str(sum(lengths.values()))]*2, log
        else:
            assert "shared source bytes" not in log, log
        for unit in order:
            obj = unit.with_suffix(".o")
            data = obj.read_bytes()
            assert reference.setdefault(unit, data) == data, unit
    run(*CLANG, "exact.o", "grow.o", "small.o", "plain-tail.o", "-o", "shared-source")
    run("./shared-source")
    run("xcrun", "dwarfdump", "--verify", "grow.o")
    # A 65th input reuses the preprocessing buffer. Materialize the
    # earlier group before that happens, even with an input-order error.
    roots = [source(f"split{i}.c", f"#define V {i}\nint split{i}(void){{return V;}}") for i in range(65)]
    for batch, dest in ((64, "aligned"), (65, "split")):
        run(*CC, "--batch-size", str(batch), "--outdir", dest, *roots)
    for unit in roots:
        obj = unit.with_suffix(".o")
        assert (Path("aligned")/obj).read_bytes() == (Path("split")/obj).read_bytes()
    source("late.h", "#define BAD not_defined\nint missing(void){return BAD;}\n")
    error = source("middle.c", '#include "late.h"\n')
    roots[27] = error
    log = run(*CC, "--batch-size", "65", "--outdir", "errors", *roots, fails=True).stderr
    assert "late.h:2:26: error: unknown variable" in log, log
    print("ok   shared source slices, exact capacity, mixed inputs, debug maps and 65-file batches")


def expanded_groups():
    # The raw sources fit one batch. Each expanded source fills more
    # than half of it, forcing the next group to reuse object storage.
    source("volume.h", 'static const char table[]="' + 'b'*((1 << 19)+149) + '";\n')
    def write(name, expression):
        return source(name+".c", '#include "volume.h"\n'
                      f'int {name}(int i){{return table[i]+({expression});}}\n')
    a, b = write("alpha_view", "11"), write("beta_view", "12")
    args = ["--stats", "--repeat", "2", "-MMD", "-c", a, b]
    log = run(*CC, *args).stderr
    rows = [row for row in log.splitlines() if " object bytes" in row]
    assert len(rows) == 4 and all(re.search(r"1 file, 52\d\d\d\d bytes,", row) for row in rows), rows
    if MODE == "--verify":
        assert all("shared source bytes" in row for row in rows), rows
    before = {unit.with_suffix(suffix): unit.with_suffix(suffix).read_bytes()
              for unit in (a,b) for suffix in (".o", ".d")}
    assert before[a.with_suffix(".o")] != before[b.with_suffix(".o")]
    driver = source("views-main.c", """
int alpha_view(int), beta_view(int);
int main(void){
    return alpha_view(0)!=109 || beta_view(524289)!=110;
}
""")
    run(*CLANG, driver, "alpha_view.o", "beta_view.o", "-o", "check-views")
    run("./check-views")
    # The bad second input must leave the first object's previous
    # contents and dependencies intact, even after a staging write.
    write("alpha_view", "88")
    write("beta_view", "unknown_var")
    err = run(*CC, *args, fails=True).stderr
    assert "beta_view.c:2:" in err and "unknown variable" in err, err
    for path, contents in before.items():
        assert path.read_bytes() == contents, path
    print("ok   expanded batches reuse object storage and publish only on complete success")


def worker_header_probes(directory, job):
    # The input and flags remain unchanged. The filesystem changes both
    # an existence-only probe and the first match on an include path.
    source(directory / "probe.c", """#include <choice.h>
#if __has_include(<optional.h>)
int answer(void){return VALUE+1;}
#else
int answer(void){return VALUE;}
#endif
""")
    args = ["-c", "-MMD", "-Ifirst", "-Isecond", "probe.c"]
    obj = directory / "probe.o"
    dep = directory / "probe.d"

    def build(choice, present):
        job(args)
        deps = dep.read_text()
        assert f"{choice}/choice.h" in deps and deps.count("choice.h") == 1, deps
        assert ("first/optional.h" in deps) == present, deps
        return obj.read_bytes(), deps

    absent = build("second", False)
    flag = source(directory / "first/optional.h", "#error only tested for existence\n")
    enabled = build("second", True)
    assert enabled[0] != absent[0]
    shadow = source(directory / "first/choice.h", "#define VALUE 7\n")
    preferred = build("first", True)
    assert preferred[0] != enabled[0]
    shadow.write_text("#error bad shadow\n")
    assert "bad shadow" in job(args, True)["stderr"]
    assert (obj.read_bytes(), dep.read_text()) == preferred
    shadow.unlink()
    assert build("second", True) == enabled
    flag.unlink()
    assert build("second", False) == absent


def compiler_worker():
    # Counts are cumulative for this worker. Check each feature's cost
    # separately and make sure the sequence exercises the full archive.
    expected_pipelines = 0

    def check_pipelines(result, added):
        nonlocal expected_pipelines
        expected_pipelines += added
        assert result["pipelines"] == (expected_pipelines if MODE == "--verify" else 0), result

    directory = Path("worker 雪")
    directory.mkdir()
    (directory / "first").mkdir()
    (directory / "second").mkdir()
    source(directory / "main file.c", r"""#include <choice.h>
#ifndef EXTRA
#define EXTRA 0
#endif
int printf(const char *,...);
int add(int x){return x+VALUE+EXTRA;}
int main(void){printf("%d\n",add(1));return 0;}
""")
    header = source(directory / "first/choice.h", "#pragma once\n#define VALUE 34\n")
    source(directory / "second/choice.h", "#pragma once\n#define VALUE 41\n")
    source(directory / "bad.c", "int main(void){return missing;}\n")
    source(directory / "link.c", "int missing(void);int main(void){return missing();}\n")
    plain = source("next.c", "int next(void){return 42;}\n")

    with worker_for_test() as send:
        def job(args, failure=False):
            response = send({"directory": str(directory), "args": args, "id": "request α"}, failure)
            assert response["id"] == "request α"
            return response

        args = ["-I", "first", "-Isecond", "main file.c"]
        obj = directory / "example.o"
        first = job(["-c", *args, "-o", obj.name])
        original = obj.read_bytes()
        assert first["allocations"] > 0
        check_pipelines(first, 15)
        again = job(["-c", "--repeat", "2", *args, "-o", obj.name])
        assert not again["allocations"] and again["pipelines"] == first["pipelines"]
        assert original == obj.read_bytes()
        job(["-O0", "-c", *args, "-o", obj.name])
        assert original != obj.read_bytes()
        job(["-c", *args, "-o", obj.name])
        assert original == obj.read_bytes()

        deps = job(["-MM", *args])["stdout"]
        assert deps == "main\\ file.o: main\\ file.c first/choice.h\n", deps
        deps = job(["-MM", "-Isecond", "main file.c"])["stdout"]
        assert deps == "main\\ file.o: main\\ file.c second/choice.h\n", deps
        job(["--emit-archive", "bundle.a", obj.name])
        assert (directory / "bundle.a").read_bytes().startswith(b"!<arch>\n")
        job([obj.name, "-o", "relinked"])
        assert run(directory / "relinked").stdout == "35\n"
        source(directory / "pp-padded.c", "#define N 42\n/*" + "p" * 66000 + "*/\nint pp=N;")
        source(directory / "lex-padded.c", " " * 262144 + "int lex=3;")
        large_args = ["-c", "pp-padded.c", "lex-padded.c"]
        wide = job(["--stats", *large_args])
        # Two normalization passes, line indexing and copying, two
        # block scans and symbol scheduling are new to this worker.
        check_pipelines(wide, 7)
        if MODE == "--verify":
            counts = re.search(r"(\d+) scheduled threads, (\d+) direct threads", wide["stderr"])
            assert counts and 0 < int(counts[1]) < int(counts[2]), wide
        assert not job(large_args)["allocations"]
        source(directory / "prefix1.c", '#include "first/choice.h"\nint a=VALUE;\n')
        source(directory / "prefix2.c", '#include "first/choice.h"\nint b=VALUE;\n')
        shared_args = ["--stats", "-c", "prefix1.c", "prefix2.c"]
        shared = job(shared_args)
        check_pipelines(shared, 1)
        assert "1 header copy" in shared["stderr"]
        assert "0 header copies" in job(["--no-share-headers", *shared_args])["stderr"]
        assert "1 header copy" in job(shared_args)["stderr"]

        debug_args = ["-g", "-c", *args, "-o", obj.name]
        symbols = job(debug_args)
        check_pipelines(symbols, 1)
        assert b"__debug_line" in obj.read_bytes()
        assert not job(debug_args)["allocations"]
        archive_args = ["--stats", "--emit-archive", "source.a", *args]
        packed = job(archive_args)
        check_pipelines(packed, 4)
        assert "sorted index" in packed["stderr"]
        snapshot = (directory / "source.a").read_bytes()
        assert not job(archive_args)["allocations"]
        assert (directory / "source.a").read_bytes() == snapshot
        partial_args = ["--stats", "-r", "-o", "combined.o", *args, "prefix2.c"]
        linked = job(partial_args)
        check_pipelines(linked, 5)
        assert "partial link |" in linked["stderr"]
        snapshot = (directory / "combined.o").read_bytes()
        assert not job(partial_args)["allocations"]
        assert (directory / "combined.o").read_bytes() == snapshot
        job(["-r", "-o", "combined.o", "prefix1.c", "prefix1.c", "-Ifirst"], True)
        assert (directory / "combined.o").read_bytes() == snapshot
        values = ["--stats", "-O2", "-c", *args, "-o", obj.name]
        optimized = job(values)
        assert "constant folds" in optimized["stderr"]
        check_pipelines(optimized, 1)
        assert not job(values)["allocations"]
        program_args = ["--stats", "-O2", "-fuse-ld=metal", *args, "-o", "native program"]
        program = job(program_args)
        check_pipelines(program, 7)
        archive = json.loads((ROOT / "tests/pipelines.mtlp-json").read_bytes())
        assert expected_pipelines == len(archive["pipelines"]["compute_pipelines"])
        assert "executable |" in program["stderr"]
        binary = directory / "native program"
        snapshot = binary.read_bytes()
        assert run(binary).stdout == "35\n"
        assert not job(program_args)["allocations"]
        assert "undefined symbol" in job(["-fuse-ld=metal", "link.c", "-o", binary.name], True)["stderr"]
        assert binary.read_bytes() == snapshot
        assert not job(program_args)["allocations"]
        assert binary.read_bytes() == snapshot
        job(["-c", *args, "-o", obj.name])
        assert original == obj.read_bytes()

        source(directory / "extension.c", "#define V(n,...) n\nenum E{X=V(0x80000000)}; enum E e=X;\n")
        job(["-std=gnu99", "-c", "extension.c"])
        assert "macro arguments" in job(["-c", "extension.c"], True)["stderr"]
        source(directory / "extension.c", "enum E{X=0x80000000}; enum E e=X;\n")
        job(["-std=gnu99", "-c", "extension.c"])
        assert "range of int" in job(["-c", "extension.c"], True)["stderr"]
        source(directory / "character.c", "int main(void){return (char)255!='\\377';}\n"
               "#ifdef __CHAR_UNSIGNED__\nint mode=1;\n#else\nint mode=2;\n#endif\n")
        job(["-c", "-funsigned-char", "character.c"])
        unsigned = (directory / "character.o").read_bytes()
        job(["-c", "character.c"])
        assert (directory / "character.o").read_bytes() != unsigned
        job(["-c", "-funsigned-char", "character.c"])
        assert (directory / "character.o").read_bytes() == unsigned

        # A failed command must not write the result, terminate the
        # worker or affect subsequent include, macro or directory state.
        assert "missing" in job(["-c", "bad.c", "-o", obj.name], True)["stderr"]
        assert original == obj.read_bytes()
        assert "overwrite" in job(["-c", *args, "-o", "first/choice.h"], True)["stderr"]
        assert "missing" in job(["link.c", "-o", "fail"], True)["stderr"]
        for request in (b"{", [None], {"args": [42], "directory": str(directory)},
                        ["--worker"], ["--verify"], ["--cpu"], ["-c", "bad\0name.c"],
                        {"args": ["--help"], "directory": "absent"}):
            assert send(request, True)["stderr"]
        assert send(["-E", str(plain)])["stdout"] == run(CC[0], "--cpu", "-E", plain).stdout

        job(["-DEXTRA=7", *args, "-o", "worker-exec"])
        assert run(directory / "worker-exec").stdout == "42\n"
        job([*args, "-o", "worker-exec"])
        assert run(directory / "worker-exec").stdout == "35\n"
        stat = header.stat()
        header.write_text("#pragma once\n#define VALUE 98\n")
        os.utime(header, ns=(stat.st_atime_ns, stat.st_mtime_ns))
        assert "98" in job(["-E", *args])["stdout"]
        job([*args, "-o", "worker-exec"])
        assert run(directory / "worker-exec").stdout == "99\n"
        header.unlink()
        job([*args, "-o", "worker-exec"])
        assert run(directory / "worker-exec").stdout == "42\n"
        worker_header_probes(directory, job)
        assert "usage:" in send(["--help"])["stdout"]
    print("ok   resident compiler reuse, fresh headers and macros, isolated diagnostics and recovery after errors")
