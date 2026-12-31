"""Native end-to-end tests. Both modes use Clang as a separate execution oracle."""
from contextlib import contextmanager, nullcontext
from itertools import permutations
from pathlib import Path
import os
import random
import re
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
MODE = sys.argv[1] if len(sys.argv) > 1 else "--cpu"
CC = [Path(os.getenv("METALC", ROOT / "build/metalc")).resolve(), MODE]
CLANG = ["xcrun", "clang", "-arch", "arm64", "-std=c99", "-O0", "-w"]
INTEGER_TYPES = ("_Bool", "char", "signed char", "unsigned char", "short", "unsigned short", "int",
                 "unsigned", "long", "unsigned long", "long long", "unsigned long long")


first_metal = True
group_worker = None


def compiler_timeout(timeout):
    global first_metal
    # Any test group may be the first one run after changing a kernel.
    # Pipeline caches can also turn cold partway through a group.
    if MODE == "--verify":
        timeout = max(240 if first_metal else 120, timeout)
        first_metal = False
    return timeout


def run(*args, fails=False, timeout=60):
    if args[:2] == tuple(CC):
        if group_worker:
            reply = group_worker([str(arg) for arg in args[2:]], fails, timeout)
            return subprocess.CompletedProcess(args, reply["status"], reply["stdout"], reply["stderr"])
        timeout = compiler_timeout(timeout)
    result = subprocess.run(args, capture_output=True, text=True, timeout=timeout)
    if (result.returncode != 0) != fails or result.returncode < 0:
        raise AssertionError(f"{args} returned {result.returncode}\n{result.stdout}\n{result.stderr}")
    return result


def source(name, code):
    path = Path(name)
    path.write_text(code)
    return path


def smoke():
    version = run(*CC, "--version").stdout
    assert re.fullmatch(r"metalc \d+\.\d+\.\d+(?:-[a-z0-9.-]+)? \(arm64-apple-macos\)\n", version), version
    primes = ROOT / "examples/primes"
    run(*CC, primes / "main.c", primes / "prime.c", "-o", "primes")
    assert run("./primes").stdout == "2 3 5 7 11 13 17 19 23 29 31 37 41 43 47 53 59 61 67 71 73 79 83 89 97\n"
    fib = ROOT / "examples/fibonacci.c"
    run(*CC, fib, "-o", "fib")
    assert run("./fib").stdout == "0 1 1 2 3 5 8 13 21 34 55 89\n"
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


def differential():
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
    run(*CC, "-c", candidate, "-o", "mc.o")
    run(*CC, "--repeat", "2", "-c", candidate, "-o", "again.o")
    assert Path("mc.o").read_bytes() == Path("again.o").read_bytes()
    info = run("otool", "-hrv", "mc.o").stdout
    assert "ARM64" in info and "BR26" in info and "_tick" in info
    assert "_unused" not in run("nm", "mc.o").stdout
    run(*CLANG, harness, "mc.o", "-o", "actual")
    run(*CLANG, harness, candidate, "-o", "expected")
    actual = run("./actual").stdout.splitlines()
    expected = run("./expected").stdout.splitlines()
    assert len(actual) == len(expected)
    for a, e in zip(actual, expected):
        assert a == e, f"got {a}, Clang returned {e}"
    print(f"ok   {len(names)*19*9:,} function results match Clang, plus ABI, side effects and object checks")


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

    # A short name list exceeds the initial bound. On retry the GPU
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
    if MODE == "--verify":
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
    for count in ("0", "-1", "257", "2x"):
        assert "invalid batch size" in run(*CC, "--batch-size", count, good, fails=True).stderr
    os.link(good, "alias.o")
    assert "overwrite input" in run(*CC, "-c", good, "-o", "alias.o", fails=True).stderr
    assert "duplicate output" in run(*CC, "-c", good, good, fails=True).stderr
    print("ok   mixed errors, input order, batch output protection and CLI limits")


def tokens(text):
    # Compare tokens rather than presentation whitespace or blank lines.
    return re.findall(r'''"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|\w+|##|->|\+\+|--|&&|\|\||<<=?|>>=?|[-+*/%&|^!<>=]=|\S''', text)


def attribute_objects():
    import struct

    unit = source("sections.c", r"""#include <stdio.h>
#define USED __attribute__((used))
#define TEXT __attribute__((section("__TEXT,__fn")))
#define DATA __attribute__((section("__DATA,__test_data")))
#define SAME(x) __attribute__((alias(#x)))
#define WEAK __attribute__((weak))
int alias(int) SAME(impl);
int alias2(int) SAME(alias);
extern int dataAlias SAME(data);
WEAK int weak_var=27;
int weak_func(int a) WEAK;
int weak_func(int a) {return a+2;}
TEXT int impl(int x){return x+10;}
DATA int z;
static __attribute__((section("__TEXT,__fn"))) int dead(void){return 21;}
static USED int live(void){return 22;}
int data DATA=44;
TEXT int extra(int x){return weak_func(x)+weak_var+dataAlias+z;}
int *table[] DATA={&weak_var,&dataAlias};
static const int nums[] __attribute__((section("__TEXT,__numbers")))={4,5,6};
static int (*const keep[])(int) __attribute__((used,section(".init_list")))={extra,alias2};
int last;
int main(void){
 dataAlias++;
 z=3;
 last=2;
 printf("%d %d %d %d %d %d %d %d %d\n",alias2(4),extra(10),keep[0](10),*table[0],data,*table[1],nums[1],last,99);
 return 0;
}
""")
    strong = source("provider.c", "int weak_func(int n){return 3;} int weak_var=12;\n")
    for opt in ("-O0", "-O1"):
        run(*CC, opt, "--repeat", "2", "-c", unit)
        obj = Path("sections.o").read_bytes()
        magic, cpu, _, kind, commands, size, flags, _ = struct.unpack_from("<8I", obj)
        assert (magic, cpu, kind) == (0xfeedfacf, 0x100000c, 1) and flags & 0x2000
        pos = 32
        sections, symtab = {}, None
        for _ in range(commands):
            cmd, n = struct.unpack_from("<II", obj, pos)
            if cmd == 0x19:
                count, = struct.unpack_from("<I", obj, pos+64)
                assert n == 72 + count * 80
                end = 0
                for j in range(count):
                    name, seg, start, length, offset, align, rel, nr, attr = struct.unpack_from(
                        "<16s16sQQ5I", obj, pos + 72 + 80*j)
                    key = seg.rstrip(b"\0"), name.rstrip(b"\0")
                    assert key not in sections and start >= end and start % (1 << align) == 0
                    end = start + length
                    if attr & 255 != 1:
                        assert offset == 32 + size + start and offset + length <= len(obj)
                    records = [struct.unpack_from("<II", obj, rel+8*k) for k in range(nr)]
                    assert all(addr < length for addr, _ in records)
                    assert [a for a, _ in records] == sorted((a for a, _ in records), reverse=True)
                    sections[key] = (j+1, start, length, attr, records)
            elif cmd == 2:
                symtab = struct.unpack_from("<4I", obj, pos+8)
            pos += n
        assert pos == 32 + size
        sym, count, strings, length = symtab
        names, symbols = [], {}
        for j in range(count):
            index, typ, sid, desc, value = struct.unpack_from("<IBBHQ", obj, sym + j * 16)
            assert index < length and sid <= len(sections)
            start = strings + index
            name = obj[start:obj.index(0, start, strings + length)].decode()
            assert name not in symbols
            names.append(name)
            symbols[name] = (sid, value, desc)
        assert symbols["_alias"] == symbols["_alias2"] == symbols["_impl"]
        assert symbols["_dataAlias"] == symbols["_data"]
        assert symbols["_weak_func"][2] == symbols["_weak_var"][2] == 0x80
        assert symbols["_live"][2] == symbols["_keep"][2] == 0x20
        code = sections[b"__TEXT", b"__fn"]
        assert code[0] == symbols["_extra"][0] == symbols["_impl"][0]
        assert code[3] == 0x80000400
        assert {r >> 28 for _, r in code[4]} >= {2, 3, 4, 5, 6}
        for key, expected in [((b"__DATA", b"__test_data"), ["_dataAlias", "_weak_var"]),
                              ((b"__DATA_CONST", b".init_list"), ["_alias2", "_extra"])]:
            records = sections[key][4]
            assert [names[r & 0xffffff] for _, r in records] == expected
            assert all(r >> 24 == 0xe for _, r in records)
        for files, expected in (([], "14 87 87 27 45 45 5 2 99\n"), ([strong], "14 63 63 12 45 45 5 2 99\n")):
            run(*CLANG, "-Wl,-dead_strip", "sections.o", *files, "-o", "sections")
            assert run("./sections").stdout == expected
            linked = run("xcrun", "nm", "-j", "sections").stdout.splitlines()
            assert "_live" in linked and "_dead" not in linked
    # The linker may coalesce multiple weak names on the same atom.
    # Each strong replacement must affect just the name it defines.
    twins = source("twins.c", r"""
#define WEAK __attribute__((weak))
#define ALIAS(x) __attribute__((weak,alias(#x)))
WEAK int real(void) { return "body"[0] - 86; }
int soft(void) ALIAS(real);
int through(void) ALIAS(soft);
WEAK int real_data __attribute__((section(".shared"))) = 14;
extern int soft_data ALIAS(real_data);
int values(void) {return real()*100+soft();}
int data(void) {return real_data*100+soft_data;}
int other(void) {return through();}
""")
    run(*CC, "-c", twins)
    listing = run("xcrun", "nm", "-nm", "twins.o").stdout
    assert listing.count("l_.def.") == 2, listing
    for choice, want, numbers in (("", 1212, 1414), ("soft", 1234, 1456), ("real", 3412, 5614)):
        replacement = f"int {choice}(void){{return 34;}} int {choice}_data=56;" if choice else ""
        host = source("replace.c", replacement + "int values(void),data(void),other(void);"
                      + f"int main(void){{return values()!={want} || data()!={numbers} || other()!=12;}}")
        run(*CLANG, "-c", host)
        for order in (["twins.o", "replace.o"], ["replace.o", "twins.o"]):
            run(*CLANG, "-Wl,-dead_strip", *order, "-o", "replace")
            run("./replace")
    weak = source("optional.c", "extern int opt(void) __attribute__((weak_import)); int f(void){return opt?opt():0;}")
    run(*CC, "-c", weak)
    assert "weak external _opt" in run("xcrun", "nm", "-nm", "optional.o").stdout
    parts = [f'int a{n} __attribute__((__section__("area{n:012d}")))={n};\n' for n in range(33)]
    run(*CC, "-c", source("limit.c", "".join(parts[:32])))
    assert "32 custom" in run(*CC, "-c", source("over.c", "".join(parts)), fails=True).stderr
    print("ok   Mach-O sections, alias chains, ordered fixups, weak imports, strong overrides and dead stripping")


def static_libraries():
    # Apple's independent archiver sees exactly the same generated members.
    # Compare every index entry, header and padding byte as well as payloads.
    folder = Path("libraries 雪")
    folder.mkdir()
    out = folder / "members"
    actual = folder / "generated.a"
    expected = folder / "reference.a"
    def compare(units, mode, *flags):
        before = run(*CC, *flags, "--stats", "--repeat", "2", "--batch-size", "7",
                     "--emit-archive", actual, *units).stderr
        assert "archive |" in before and mode + " index" in before, before[-360:]
        data = actual.read_bytes()
        run(*CC, *flags, "--batch-size", "16", "--outdir", out, *units)
        members = [out / f.with_suffix(".o").name for f in units]
        run("xcrun", "libtool", "-static", "-D", "-arch_only", "arm64",
            "-no_warning_for_no_symbols", "-o", expected, *members)
        assert data == expected.read_bytes(), (len(data), expected.stat().st_size, before[-400:])
        return data

    empty = source(folder / "unused.c", "static int unused(void){return 17;}\n")
    assert len(compare([empty], "sorted")) > 96
    # Member names of exactly eight bytes, just over a multiple of
    # eight and multibyte paths must align the following object.
    first = source(folder / "123456.c", """
static int secret=4;
int *get_secret(void){return &secret;}
int first_symbol __attribute__((weak))=3;
static int private_input(void){return 8;}
int exposed(void) __asm__("_custom_name");
int exposed(void){return private_input();}
""")
    next_unit = source(folder / "long name 雪.c", """
int first_symbol __attribute__((weak))=5;
int shadow __attribute__((visibility("hidden")))=16;
extern int twin __attribute__((alias("shadow")));
int external(void);
int use_external(void){return external();}
""")
    plain = source(folder / "1234567890123456.c", """
_Thread_local int local=9;
int tls_value(void){return ++local;}
""")
    compare([first, next_unit, plain, empty], "member-order", "-g", "-O0")
    compare([empty, plain, next_unit, first], "member-order", "-O1")
    compare([plain, first], "sorted", "-O1", "-g")
    # Explicit object inputs still use the system's general Mach-O reader.
    run(*CC, "-g", "--emit-archive", actual, plain, out / "123456.o")
    assert actual.read_bytes() == expected.read_bytes()

    # Randomize both runs and names, including prefix relationships. The
    # last merge has an incomplete right half. Exercise cross-member lookup
    # by pulling the final archive member from a function in the first.
    rng = random.Random(8141)
    ids = list(range(4097))
    rng.shuffle(ids)
    many = []
    for n in range(65):
        definitions = [f"int shared_prefix_{i}={i};\n" for i in ids[n::65]]
        if n == 0:
            definitions.append("int tail(void);int head(void){return tail()+1;}\n")
        if n == 64:
            definitions.append("int tail(void){return 40;}\n")
        many.append(source(folder / f"item{n}.c", "".join(definitions)))
    large = compare(many, "sorted", "-O1")
    assert int.from_bytes(large[88:92], "little") == 4099 * 8
    caller = source(folder / "archive.c", """
extern int shared_prefix_0, shared_prefix_4096;
int head(void);
int main(void){return head()!=41 || shared_prefix_0 || shared_prefix_4096!=4096;}
""")
    run(*CLANG, caller, actual, "-o", "archive-check")
    run("./archive-check")
    # The next request must not publish already-collected members if a
    # later group fails. Exercise a small library after that failure.
    bad = source(folder / "broken.c", "int broken(void){return undeclared;}\n")
    run(*CC, "--batch-size", "1", "--emit-archive", actual, first, bad, fails=True)
    assert actual.read_bytes() == large
    compare([plain], "sorted")
    print("ok   Darwin archives match libtool, 4,099 exports, weak duplicates, debug, TLS and mixed input")


def inspect_relocatable(obj):
    import struct
    magic, cpu, _, kind, commands, size, _, _ = struct.unpack_from("<8I", obj)
    assert (magic, cpu, kind, commands) == (0xfeedfacf, 0x100000c, 1, 4)
    pos, sections, relocations = 32, {}, []
    for _ in range(commands):
        cmd, n = struct.unpack_from("<II", obj, pos)
        if cmd == 0x19:
            segment, files, count = struct.unpack_from("<QQ8xI", obj, pos + 40)
            assert n == 72 + count * 80 and segment % 16 == 0 and segment >= 32 + size
            end = 0
            for j in range(count):
                name, seg, start, length, offset, align, rel, nr, attr = struct.unpack_from(
                    "<16s16sQQ5I", obj, pos + 72 + 80*j)
                key = seg.rstrip(b"\0"), name.rstrip(b"\0")
                assert key not in sections and start >= end and start % (1 << align) == 0
                if attr & 255 in (1, 0x12):
                    assert not offset and not nr and start >= files
                else:
                    assert offset == segment + start and start + length <= files
                    assert not any(obj[segment+end:offset]), key
                end = start + length
                records = [struct.unpack_from("<II", obj, rel+8*k) for k in range(nr)]
                assert all(addr < length for addr, _ in records)
                assert [a for a, _ in records] == sorted((a for a, _ in records), reverse=True)
                sections[key] = (start, length, align)
                relocations.extend(r for _, r in records)
        elif cmd == 2:
            sym, total, strings, length = struct.unpack_from("<4I", obj, pos+8)
            assert strings == sym + 16*total and strings + length == len(obj)
        elif cmd == 0xb:
            local, nlocal, public, npublic, imports, nimports = struct.unpack_from("<6I", obj, pos+8)
        pos += n
    assert pos == 32 + size
    assert (local, public, imports, total) == (0, nlocal, public+npublic, imports+nimports)
    for r in relocations:
        index = r & 0xffffff
        if r & 0x08000000:
            assert index < total
        else:
            assert r >> 24 == 6 and 0 < index <= len(sections)
    names = []
    regions = list(sections.values())
    for j in range(total):
        index, typ, sid, desc, value = struct.unpack_from("<IBBHQ", obj, sym + j*16)
        assert index < length and sid <= len(sections)
        start = strings + index
        names.append(obj[start:obj.index(0, start, strings + length)])
        if j < imports:
            assert sid and typ & 15 == (14 if j < public else 15)
            base, span, _ = regions[sid-1]
            assert base <= value <= base+span
        else:
            assert typ == 1 and sid == value == 0
    assert len(set(names[public:])) == npublic + nimports
    assert names[public:imports] == sorted(names[public:imports])
    assert names[imports:] == sorted(names[imports:])
    return sections, names[:public], names[public:imports], names[imports:]


def relocatable_objects():
    # Each input has distinct private symbols with identical names. Cross
    # references also cover the GOT, TLV descriptors, pointer addends,
    # aliases, custom sections and __mod_init_func.
    folder = Path("partial link 雪")
    (folder / "first").mkdir(parents=True)
    (folder / "second").mkdir()
    left = source(folder / "first/common.c", r'''
extern int right(int), winner(int), missing(int) __attribute__((weak_import));
extern int values[], extra;
extern __thread int per, lazy;
static int shift=3;
static const char label[]="first";
static int used;
int *pick=values+2;
int (*callback)(int)=right;
static inline int helper(int n){return n*2+3;}
int inc(int n) __attribute__((section("__TEXT,__helpers")));
int inc(int n){return helper(n)+shift;}
int before __attribute__((section("__DATA,__shared")))=4;
__attribute__((constructor)) static void setup(void){used=19;}
__attribute__((visibility("hidden"))) int left(int n) {
    int data[]={label[0],*pick,**(int*[]){&before}};
    int x = callback(n)+data[0]+data[1]+data[2]+used+extra+winner(n);
    if (missing) x+=missing(n);
    return x + ++per + ++lazy;
}
''')
    right = source(folder / "second/common.c", r'''
extern int inc(int);
static int shift=9;
static const char label[]="second";
int values[4]={12,13,17,21};
int extra;
__thread int per=8, lazy;
static __thread int step=2;
int after __attribute__((aligned(16),section("__DATA,__shared")))=6;
int times(int n) __attribute__((section("__TEXT,__helpers")));
int times(int n){return n*2;}
int right(int n){return times(n)+inc(n)+shift+label[1]+step++;}
__attribute__((constructor)) static void setup(void){extra=after+3;}
''')
    weak = source(folder / "weak.c", r'''
__attribute__((weak)) int winner(int n){return 5+n;}
int value(void){return winner(27);}
''')
    strong = source(folder / "strong.c", r'''
int winner(int n){return 8*n;}
extern int other(int) __attribute__((alias("winner")));
''')
    plain = source(folder / "decls.c", "typedef int unused;\n")
    unit = source(folder / "check.c", r'''
#include <stdio.h>
int left(int), other(int), value(void);
extern int after;
extern __thread int per, lazy;
int missing(int n){return 7;}
int main(void){
    if (((unsigned long)&after&15) || per!=8 || lazy || value()!=216 || other(7)!=56) return 1;
    for (int n=0;n<257;++n) {
        int x=left(n);
        if (x!=15*n+286) { printf("%d %d\n",n,x); return 2; }
    }
    return 0;
}
''')
    parts = [left, plain, right, weak, strong]
    result = folder / "combined.o"
    for level in ("-O0", "-O1"):
        options = [level, "-g", "-r", "-o", result]
        stats = run(*CC, "--repeat", "2", "--batch-size", "1", "--stats", *options, *parts).stderr
        assert stats.count("partial link | 5 objects") == 1, stats
        data = result.read_bytes()
        run(*CC, *options, *parts)
        assert result.read_bytes() == data
        sections, local, public, imports = inspect_relocatable(data)
        assert sections[b"__DATA", b"__shared"][2] == 4
        assert (b"__TEXT", b"__helpers") in sections and (b"__DATA", b"__thread_vars") in sections
        assert local.count(b"_setup") == 2 and b"_missing" in imports and b"_left" in public
        run("xcrun", "dwarfdump", "--verify", result)
        syms = run("xcrun", "nm", "-m", result).stdout
        assert syms.count(" _winner\n") == 1 and "weak external _missing" in syms, syms
        assert any("private external" in s and " _left" in s for s in syms.splitlines())
        run(*CLANG, "-O2", unit, result, "-o", "plink")
        run("./plink")
        run(*CC, "-g", result, unit, "-o", "ptest")
        run("./ptest")
        verify = run("xcrun", "dwarfdump", "--verify", "ptest.dSYM").stdout
        assert "check.c" in verify and verify.count("common.c") == 2, verify
    # Relocatable links must preserve source order for multiple weak
    # definitions, and allow one strong definition in either position.
    alt = source(folder / "alternate.c", "__attribute__((weak)) int winner(int n){return n-7;}\n")
    host = source(folder / "weakcheck.c", """int value(void),winner(int);
int main(void){ return value()!=EXPECT || winner(27)!=EXPECT; }
""")
    for units, expected in (([weak, alt], 32), ([alt, weak], 20),
                            ([strong, weak, alt], 216), ([alt, strong, weak], 216)):
        run(*CC, "-r", *units, "-o", result)
        run(*CLANG, f"-DEXPECT={expected}", host, result, "-Wl,-dead_strip", "-o", "weakcheck")
        run("./weakcheck")
    # A later strong definition must replace a weak symbol even when
    # the same partial link includes an object with no attributes.
    plain_body = source(folder / "ordinary.c", "int ordinary(void){return 13;}\n")
    replacement = source(folder / "replacement.c", "int winner(int n){return n+42;}\n")
    for units in ([weak, plain_body], [plain_body, weak]):
        run(*CC, "-r", *units, "-o", result)
        for order in ((result, replacement), (replacement, result)):
            run(*CLANG, "-DEXPECT=69", host, *order, "-Wl,-dead_strip", "-o", "later")
            run("./later")
    # One non-weak import must prevail over an optional import.
    required = source(folder / "required.c", "int missing(int);int need(int i){return missing(i);}\n")
    for units in ([left, required], [required, left]):
        run(*CC, "-r", *units, "-o", result)
        syms = run("xcrun", "nm", "-m", result).stdout
        assert "external _missing" in syms and "weak external _missing" not in syms
    # No external names, no definitions, and no relocation records.
    private = source(folder / "private.c", "static int also_private=33;\n")
    for units in ([plain], [private, plain, private]):
        run(*CC, "-O0", "-r", *units, "-o", result)
        _, _, public, imports = inspect_relocatable(result.read_bytes())
        assert public == imports == []

    # Mixed and binary-only links delegate general object reading to ld.
    run(*CLANG, "-mmacosx-version-min=13.0", "-c", alt, "-o", "native.o")
    run(*CC, "-c", weak, "-o", "weak.o")
    for units in (["native.o", weak], ["native.o", "weak.o"]):
        msg = run(*CC, "-r", "-o", result, "--stats", *units).stderr
        assert "partial link |" not in msg
        run(*CLANG, "-DEXPECT=20", host, result, "-o", "mixed")
        run("./mixed")

    run(*CC, "-MMD", "-MF", "link.d", "-r", left, right, "-o", result)
    dep = Path("link.d").read_text()
    assert "combined.o:" in dep and "first/common.c" in dep and "second/common.c" in dep, dep
    saved = result.read_bytes()
    code = source(folder / "code.c", 'int fn(void) __attribute__((section("__TEXT,__both")));'
                  'int fn(void){return 2;}\n')
    data = source(folder / "data.c", 'const int n __attribute__((section("__TEXT,__both")))=4;\n')
    err = run(*CC, "-r", "-o", result, code, data, fails=True).stderr
    assert "incompatible section" in err and result.read_bytes() == saved, err
    another = source(folder / "another.c", "int winner(int i){return i;}\n")
    err = run(*CC, "-r", "-o", result, "--batch-size", "1", strong, weak, another, fails=True).stderr
    assert "duplicate symbol _winner" in err and "strong.o" in err and "another.o" in err, err
    assert result.read_bytes() == saved
    for extra in (["-c"], ["-E"], ["-M"], ["-dynamiclib"], ["-bundle"], ["-lfoo"],
                  ["-Wl,-no_fixup_chains"], ["--emit-archive", result]):
        run(*CC, "-r", *extra, left, fails=True)
    assert result.read_bytes() == saved
    print("ok   relocatable objects, sections, fixups, private symbols, weak resolution, TLS and DWARF")


def relocatable_matrix():
    # Equal-name runs can cross sorted block boundaries. Exercise 65
    # translation units with local duplicates, fan-in, fan-out, recursion,
    # and a public symbol resolved by the final file.
    rng = random.Random(719)
    ids = list(range(4097))
    rng.shuffle(ids)
    files = []
    for j in range(65):
        declarations = [f"int name_{n}={n};\n" for n in ids[j::65]]
        declarations.append(f"static int stride={j};\n")
        if j < 64:
            declarations.append(f"int fn{j+1}(int); extern int name_4096;\n")
            call = f"fn{j+1}(n+stride)+name_4096"
        else:
            declarations.append("int fn0(int);\n")
            call = "n<0 ? fn0(-n) : n+stride"
        declarations.append(f"int fn{j}(int n){{return {call};}}\n")
        files.append(source(f"link{j}.c", "".join(declarations)))
    caller = source("chain.c", """
int fn0(int), fn64(int);
extern int name_0, name_4096;
int main(void){
    return name_0 || name_4096!=4096 || fn0(0)!=264224 || fn64(-5)!=264229;
}
""")
    path = Path("chain.o")
    run(*CC, "-r", "--batch-size", "7", *files, "-o", path)
    data = path.read_bytes()
    _, _, public, imports = inspect_relocatable(data)
    assert len(public) == 4097+65 and not imports
    run(*CC, "-r", "--batch-size", "32", *files, "-o", path)
    assert path.read_bytes() == data
    run(*CLANG, caller, path, "-o", "chain")
    run("./chain")
    print("ok   65 inputs, 4,162 exports, recursive references and stable partial links across batches")


def native_driver():
    for folder in ("pack a", "pack b"):
        Path(folder).mkdir()
    a = source("pack a/same.c", "int alpha(int n){return n*2;}\n")
    b = source("pack b/same.c", "int alpha(int); int beta(int n){return 2 + alpha(n);}\n")
    main = source("run package.c", """int beta(int); int tail(void);
        void *CFStringCreateWithCString(void *, const char *, unsigned);
        long CFStringGetLength(const void *); void CFRelease(const void *);
        int main(void) {
            void *s = CFStringCreateWithCString(0, "Mac", 0x08000100);
            long n = CFStringGetLength(s);
            CFRelease(s);
            return beta(tail()) != 42 || n != 3;
        }""")
    tail = source("last.c", "int tail(void){return 20;}\n")
    out = Path("obj dir/sub")
    lib = out / "libpaired.a"
    run(*CC, "--outdir", out, "--batch-size", "1", "-MMD", a, b, main)
    left, right = (out / f"000{i}_same.o" for i in range(2))
    obj = out / "run package.o"
    assert all(p.exists() and p.with_suffix(".d").exists() for p in (left, right, obj))
    run(*CLANG, "-c", tail)
    run(*CC, "--emit-archive", lib, "-MMD", "-MP", a, b)
    first = lib.read_bytes()
    assert first.startswith(b"!<arch>\n")
    assert set(run("xcrun", "ar", "t", lib).stdout.splitlines()) >= {left.name, right.name}
    assert run("xcrun", "nm", "-gjU", lib).stdout.split().count("_beta") == 1
    run(*CC, "--batch-size", "1", "--emit-archive", lib, a, b)
    assert lib.read_bytes() == first
    run(CC[0], "--emit-archive", lib, left, right)
    assert lib.read_bytes() == first

    # Exercise pure relinking, mixed sources and objects, the library search
    # path, explicit archives and a real Apple framework. Spaces stay literal.
    framework = ["-framework", "CoreFoundation"]
    for args in ([CC[0], obj, "last.o", lib],
                 [*CC, main, "-L", out, "-lpaired", "last.o"],
                 [*CC, obj, tail, "-L" + str(out), "-l", "paired"],
                 [*CC, main, left, right, "last.o"]):
        run(*args, *framework, "-o", "paired app")
        run("./paired app")

    # A failed link/compile or a header found in a later batch must leave
    # every previous output intact, even through a hard link.
    executable = Path("paired app").read_bytes()
    old = source("preserved.d", "keep\n")
    run(*CC, obj, "-MMD", "-MF", old, "-o", "paired app", fails=True)
    assert Path("paired app").read_bytes() == executable and old.read_text() == "keep\n"
    good = source("older.c", "int old(void){return 1;}")
    saved = source("older.o", "#define MARK 4\n")
    os.link(saved, "readLater.h")
    later = source("later.c", '#include "readLater.h"\nint later(void){return MARK;}\n')
    failure = run(*CC, "-c", "--batch-size", "1", good, later, fails=True)
    assert "overwrite input" in failure.stderr and saved.read_text() == "#define MARK 4\n"
    later.write_text("int later(void){return typo;}\n")
    run(*CC, "-c", "--batch-size", "1", good, later, fails=True)
    assert saved.read_text() == "#define MARK 4\n"
    assert not Path("later.o").exists() and not list(out.glob(".metalc.*"))
    for args in ([obj, "-o", obj], [main, lib, "-o", lib], ["-c", lib],
                 ["--outdir", out, main, "-o", obj], ["--emit-archive", lib, "-lz", main],
                 ["--emit-archive", lib, lib], ["-framework", "-o", main]):
        assert run(*CC, *args, fails=True).stderr
    assert lib.read_bytes() == first
    listing = source("inputs with spaces.txt", f"{obj}\r\n\nlast.o\r\n{lib}")
    run(CC[0], "@" + str(listing), *framework, "-o", "from-list")
    run("./from-list")
    run(CC[0], "@" + str(listing), *framework, "-o", listing, fails=True)
    assert listing.read_text().endswith(str(lib))
    group = [source(f"member {i}.c", f"int member{i}(void){{return {i};}}") for i in range(68)]
    group.append(source("listmain.c", "int member0(void);int member67(void);"
                        "int main(void){return member0()+member67()!=67;}"))
    listing.write_text("\n".join(map(str, group)))
    run(*CC, "@" + str(listing), "-MMD", "-o", "from-list")
    run("./from-list")
    assert r"inputs\ with\ spaces.txt" in Path("from-list.d").read_text()
    listing.write_bytes(b"a\0b\n")
    assert "embedded NUL" in run(*CC, "@" + str(listing), fails=True).stderr
    print("ok   ordered native links, Apple framework, deterministic archives and cross-batch output safety")


def dynamic_links():
    folder = Path("relocatable")
    libs = folder / "Shared Libraries"
    libs.mkdir(parents=True)
    common = source("common.c", """#if __PIC__ != 2 || __pic__ != 2 || !__DYNAMIC__
#error wrong Apple target
#endif
int counter = 4;
int advance(int n) { return counter += n; }
int (*op)(int) = advance;
""")
    layer = source("layer.c", """extern int counter;
extern int (*op)(int);
int *share = &counter;
int wrap(int v) { int a = op(v); return a + *share * 2; }
""")
    client = source("dynamic.c", """int wrap(int);
extern int counter, *share;
int advance(int);
int main(void) {
    if (counter != 4 || &counter != share || wrap(3) != 21) return 1;
    if (counter != 7 || advance(4) != 11) return 2;
    return *share != 11;
}
""")
    base = libs / "libcommon.dylib"
    wrapper = libs / "liblayer.dylib"
    app = folder / "client"
    run(*CC, "-g", "-fPIC", "-dynamiclib", "-install_name", "@rpath/libcommon.dylib",
        "-current_version", "4.5.6", "-compatibility_version", "3.1", common, "-o", base)
    info = run("xcrun", "otool", "-L", base).stdout
    assert "@rpath/libcommon.dylib (compatibility version 3.1.0, current version 4.5.6)" in info, info
    run("xcrun", "dwarfdump", "--verify", str(base) + ".dSYM")
    run(*CC, "-shared", "-Wl,-install_name,@rpath/liblayer.dylib,-rpath,@loader_path",
        layer, base, "-o", wrapper)
    info = run("xcrun", "otool", "-L", wrapper).stdout
    assert "@rpath/liblayer.dylib" in info and "@rpath/libcommon.dylib" in info, info
    assert "path @loader_path " in run("xcrun", "otool", "-l", wrapper).stdout
    args = [client, "-L", libs, "-llayer", "-lcommon", "-rpath", "@executable_path/Shared Libraries"]
    run(*CC, *args, "-o", app)
    run(*CLANG, *args, "-o", folder / "other")
    info = run("xcrun", "otool", "-L", app).stdout
    assert all(f"@rpath/{path.name}" in info for path in (base, wrapper)), info
    moved = folder.rename("relocated app")
    run(moved / "client")
    run(moved / "other")

    # A pure relink uses the published name by default. Test the
    # reverse direction with data imports from a Clang-built library.
    run(*CLANG, "-mmacosx-version-min=13.0", "-fpic", "-c", common)
    native = Path("lib common.dylib").resolve()
    run(CC[0], "-dynamiclib", "common.o", "-o", native)
    assert run("xcrun", "otool", "-D", native).stdout.splitlines()[1] == str(native)
    run(*CLANG, "-mmacosx-version-min=13.0", "-dynamiclib", layer, native, "-o", "liblayer.dylib")
    run(*CC, "-fpic", client, "liblayer.dylib", native, "-o", "mixed")
    run("./mixed")

    # The bundle imports a function provided by the executable. Loading
    # and unloading it exercises both the resolver and the arm64 ABI.
    host = source("host.c", """#include <dlfcn.h>
#include <stdio.h>
int provided(int v) {return v+2;}
int main(int argc, char **argv) {
    void *h = dlopen(argv[1], RTLD_NOW | RTLD_LOCAL);
    if (!h) { puts(dlerror()); return 1; }
    int (*fn)(int) = (int (*)(int))dlsym(h,"process");
    if (!fn || fn(5) != 14) return 2;
    return dlclose(h) != 0;
}
""")
    plugin = source("plugin.c", "int provided(int); int process(int v){return 2 * provided(v);}\n")
    run(*CC, "-std=gnu99", host, "-o", "tool host")
    bundle = Path("helper.bundle")
    run(*CC, "-bundle", "-bundle_loader", "tool host", plugin, "-o", bundle, "-MD")
    assert Path("helper.d").read_text() == "helper.bundle: plugin.c tool\\ host\n"
    run("./tool host", "./helper.bundle")
    old = bundle.read_bytes()
    for flags in (["-bundle"], ["-bundle", "-dynamiclib"], ["-bundle_loader", "tool host"],
                  ["-dynamiclib", "-c"], ["-E", "-rpath", "here"], ["-install_name", "lib.dylib"],
                  ["-dynamiclib", "-current_version", "1.256"], ["-dynamiclib", "-current_version", "0"],
                  ["-dynamiclib", "-compatibility_version", "2.3.4.5"], ["-rpath", "-o"],
                  ["-dynamiclib", "-install_name", "x", "-install_name", "y"],
                  ["-Wl,-rpath,"], ["-Wl,-unknown,name"], ["-Wl,-rpath,a,-o,out"]):
        assert run(*CC, *flags, plugin, "-o", bundle, fails=True).stderr
        assert bundle.read_bytes() == old
    original = Path("tool host").read_bytes()
    run(*CC, "-bundle", "-bundle_loader", "tool host", plugin, "-o", "tool host", fails=True)
    assert Path("tool host").read_bytes() == original
    print("ok   relocatable macOS dylibs, versions, data imports, bundle loader and Clang clients")


def symbol_visibility():
    # Visibility comes from a prior declaration, an explicit definition,
    # or the driver default. None of these make an external name static.
    source("api.h", """#pragma once
#define PUBLIC __attribute__((visibility("default")))
#define PRIVATE __attribute__((__visibility__("hidden")))
PUBLIC int api(int);
PUBLIC extern int *accessor;
PRIVATE int inner(int);
extern int hidden_data PRIVATE;
""")
    left = source("left.c", """#include "api.h"
int hidden_data = 11;
int inner(int x) { return x + hidden_data; }
int other(int v) { return 4*v; }
int *accessor = &hidden_data;
__attribute__((weak, visibility("hidden"))) int unused_flag = 3;
""")
    right = source("right.c", """#include "api.h"
int other(int);
int api(int n) { return inner(n) + other(n) + hidden_data; }
""")
    # Default visibility on the API overrides the command line. The
    # same header also provides exact relocation modes for imports.
    for flag, private in (("default", False), ("hidden", True)):
        flags = ["-fvisibility=hidden", "-fvisibility=" + flag]
        for name, cc in (("native", CLANG), ("generated", CC)):
            obj = Path(f"left-{name}.o")
            target = ["-mmacosx-version-min=13.0"] if cc == CLANG else []
            run(*cc, *target, *flags, "-c", left, "-o", obj)
            info = run("xcrun", "nm", "-m", obj).stdout
            for symbol in ("inner", "hidden_data", "unused_flag", "other", "accessor"):
                line = next(line for line in info.splitlines() if line.endswith(" _" + symbol))
                hidden = private if symbol == "other" else symbol != "accessor"
                assert ("private external" in line) == hidden, line
        run(*CC, *flags, "-c", right)
        relocs = run("xcrun", "otool", "-rv", "right.o").stdout
        data = [s for s in relocs.splitlines() if s.endswith("_hidden_data")]
        assert data and "PAGE21" in "".join(data) and "GOT" not in "".join(data), relocs
        for name in ("native", "generated"):
            lib = Path(f"lib{name}.dylib")
            run(CC[0], "-dynamiclib", f"left-{name}.o", "right.o", "-o", lib)
            exports = set(run("xcrun", "nm", "-gjU", lib).stdout.split())
            assert exports == {"_api", "_accessor"} | (set() if private else {"_other"}), exports
    client = source("public.c", """#include "api.h"
int main(void) {
    if (api(3) != 37) return 1;
    *accessor = 5;
    return api(2) != 20;
}
""")
    for lib in ("libnative.dylib", "libgenerated.dylib"):
        for cc in (CC, CLANG):
            run(*cc, client, lib, "-o", "public")
            run("./public")
    # Aliases and their targets can have independent export policies.
    alias = source("expose.c", """#include "api.h"
int inner(int x) {return x + 5;}
PUBLIC int api(int) __attribute__((alias("inner")));
""")
    run(*CC, "-fvisibility=hidden", "-dynamiclib", alias, "-o", "alias.dylib")
    assert run("xcrun", "nm", "-gjU", "alias.dylib").stdout.split() == ["_api"]
    print("ok   hidden and exported symbols, private external data references, aliases and mixed object files")


def image_hooks():
    src = source("hooks.c", """#include <stdio.h>
static int counter;
__attribute__((aligned(16))) int storage;
static void later(void) __attribute__((constructor));
static void end(void) __attribute__((destructor));
static void __attribute__((constructor(305))) middle(void) { putchar('B'); }
__attribute__((__destructor__(101))) static void last(void) { putchar('Z'); }
__attribute__((constructor)) static void next(void) { putchar('C'); }
__attribute__((constructor(101))) static void first(void) { putchar('A'); }
static void later(void) { putchar('D'); }
__attribute__((destructor(305), section("__TEXT,__close"))) static void finish(void) { putchar('Y'); }
__attribute__((destructor)) static void third(void) { putchar('X'); }
static void end(void) { putchar('W'); }
__attribute__((constructor(501), destructor(201))) static void both(void) { putchar('0' + ++counter); }
int query(void) {return counter;}
""")
    app = source("live.c", """#include <stdio.h>
int query(void);
int main(void) { putchar('*'); return query() != 1; }
""")
    host = source("open.c", """#include <stdio.h>
#include <dlfcn.h>
int main(int argc, char **argv) {
    putchar('[');
    void *h = dlopen(argv[1], RTLD_NOW | RTLD_LOCAL);
    if (!h) { puts(dlerror()); return 1; }
    putchar('*');
    if (dlclose(h)) return 2;
    putchar(']');
    return 0;
}
""")
    run(*CC, host, "-o", "open-image")
    expected = "AB1CD*WXY2Z"
    for args in (CLANG, CC + ["-g", "-O1"], CC + ["-O0"]):
        run(*args, "-c", src)
        if args[-1] == "-O1":
            run("xcrun", "dwarfdump", "--verify", "hooks.o")
            info = run("xcrun", "otool", "-rv", "hooks.o").stdout
            assert "(__DATA,__mod_init_func) 10 entries" in info, info
            assert info.count("___cxa_atexit") == 5 and info.count("___dso_handle") == 10, info
        run(*args, "hooks.o", app, "-o", "hooks")
        assert run("./hooks").stdout == expected
        run(*CLANG, "-Wl,-dead_strip", "hooks.o", app, "-o", "stripped-hooks")
        assert run("./stripped-hooks").stdout == expected
        run(*args, "-dynamiclib", "hooks.o", "-o", "libhooks.dylib")
        assert run("./open-image", "./libhooks.dylib").stdout == "[" + expected + "]"

    # Many equal priorities, prototypes in reverse order and a mix of
    # private constructors and finalizers. Check the full ordered trace.
    count = 257
    rng = random.Random(381)
    priority = [rng.choice([101, 102, 5001, 65535, rng.randint(101, 65535)]) for _ in range(count)]
    pieces = ["int printf(const char *, ...);"]
    for k in reversed(range(count)):
        pieces.append(f"static void h{k}(void) __attribute__((constructor({priority[k]}),"
                      f"destructor({priority[k]})));")
    for k in range(count):
        pieces.append(f'static void h{k}(void) {{ printf("%d ", {k}); }}')
    pieces.append('int main(void){printf("-1 ");return 0;}')
    unit = source("order.c", "\n".join(pieces))
    order = sorted(range(count), key=priority.__getitem__)
    run(*CC, "--repeat", "2", "-O1", unit, "-o", "ordered")
    assert list(map(int, run("./ordered").stdout.split())) == order + [-1] + order[::-1]
    print("ok   Mach-O startup and shutdown, 514 ordered registrations, dead stripping and dlclose")


def c11_threads():
    # Xcode ships pthreads but no threads.h. Compile the same adapters over
    # the SDK's declarations to check Darwin layouts independently.
    include = Path("thread-sdk")
    include.mkdir()
    raw = (ROOT / "src/thread_headers.h").read_text()
    source(include / "threads.h", raw.split('R"c(', 1)[1].split(')c";', 1)[0])
    fixture = ROOT / "tests/threads.c"
    sdk = [*CLANG, "-std=c11", "-O2", "-I", include]
    run(*sdk, fixture, "-o", "thread-clang")
    expected = run("./thread-clang").stdout
    assert expected == "48 workers, 14400 increments, 192 destructor calls\n"
    for opt in ("-O0", "-O1", "-O2"):
        for link in ([], ["-fuse-ld=metal"]):
            run(*CC, "-std=c11", opt, *link, fixture, "-o", "thread-c")
            assert run("./thread-c").stdout == expected

    source("thread-api.h", r"""
#pragma once
#include <time.h>
#include <threads.h>
#include <threads.h>
#ifdef __METALC__
# if defined(__STDC_NO_THREADS__) || !__has_include(<threads.h>)
#  error threads should be available
# endif
#endif
typedef struct { mtx_t m; cnd_t changed; once_flag once; tss_t key; thrd_t id; int step; } Shared;
extern Shared common;
extern thread_local int slot;
int start(void *);
""")
    worker = source("thread-worker.c", r"""
#include "thread-api.h"
static void init(void) { common.step = 1; }
int start(void *p) {
    Shared *s = p;
    if (slot != 15 || tss_get(s->key) || tss_set(s->key, &slot)) return 1;
    slot = 22;
    struct timespec ts;
    if (timespec_get(&ts, TIME_UTC) != TIME_UTC) return 2;
    ts.tv_sec += 60;
    if (mtx_timedlock(&s->m, &ts)) return 3;
    if (!thrd_equal(s->id, thrd_current())) return 4;
    call_once(&s->once, init);
    s->step += *(int *)tss_get(s->key);
    cnd_signal(&s->changed);
    mtx_unlock(&s->m);
    return -1;
}
""")
    main = source("thread-main.c", r"""
#include "thread-api.h"
Shared common = {.once=ONCE_FLAG_INIT};
thread_local int slot = 15;
static void wrong(void) { common.step = -1; }
int main(void) {
    Shared *s = &common;
    slot = 38;
    int result;
    if (tss_create(&s->key, 0) || cnd_init(&s->changed) || mtx_init(&s->m, mtx_timed)) return 5;
    if (mtx_lock(&s->m) || thrd_create(&s->id, start, s)) return 6;
    while (!s->step) if (cnd_wait(&s->changed, &s->m)) return 7;
    if (mtx_unlock(&s->m) || thrd_join(s->id, &result)) return 8;
    call_once(&s->once, wrong);
    mtx_destroy(&s->m);
    cnd_destroy(&s->changed);
    tss_delete(s->key);
    return s->step != 23 || slot != 38 || result != -1;
}
""")
    for stem, path in (("thread-worker", worker), ("thread-main", main)):
        run(*sdk, "-c", path, "-o", stem + "-sdk.o")
        run(*CC, "-std=c17", "-O2", "-c", path, "-o", stem + "-metal.o")
    for driver in ("sdk", "metal"):
        for callback in ("sdk", "metal"):
            run(*CLANG, f"thread-main-{driver}.o", f"thread-worker-{callback}.o", "-o", "mixed-threads")
            run("./mixed-threads")
    run(*CC, "-std=gnu11", "-fuse-ld=metal", main, worker, "-o", "linked-threads")
    run("./linked-threads")
    print("ok   C11 threads, mutex and condition timeouts, recursive locks, destructor iterations and mixed objects")


def thread_local_objects():
    src = ROOT / "tests/thread_local.c"
    for tool in (CLANG, CC + ["-O0"], CC + ["-O1", "-g", "--repeat", "2"]):
        run(*tool, "-c", src, "-o", "thread.o")
        symbols = run("xcrun", "nm", "-nm", "thread.o").stdout
        assert "(__DATA,__thread_vars) external _number" in symbols, symbols
        assert "(__DATA,__thread_vars) external _zero" in symbols, symbols
        assert "(__DATA,__thread_vars) private external _hidden" in symbols, symbols
        assert "(__DATA,__thread_data)" in symbols and "(__DATA,__thread_bss)" in symbols
        info = run("xcrun", "otool", "-rv", "thread.o").stdout
        assert info.count("TLVLDP ") == info.count("TLVLDPOF") > 5, info
        assert "(__DATA,__thread_vars) 24 entries" in info and info.count("__tlv_bootstrap") == 12, info
        if "-g" in tool:
            run("xcrun", "dwarfdump", "--verify", "thread.o")
        run(*CLANG, "-Wl,-dead_strip", "thread.o", "-o", "threads")
        assert run("./threads").stdout == "24 workers passed\n"

    # Imported TLS has no local template or bootstrap symbol. Exercise
    # each kind of template on its own and the driver's dylib path.
    provider = source("tlv-data.c", """_Thread_local int data[3] = { 12, 3, 91 };
int *first(void) { return data; }
""")
    app = source("tlv-app.c", """extern __thread int data[3];
int *first(void);
int next(void);
int main(void) {
    if (&data[1] != first()+1 || data[1]++ != 3 || next() != 4) return 1;
    return next() != 8;
}
""")
    counter = source("tlv-zero.c", """static _Thread_local int count;
int next(void) { extern _Thread_local int data[3]; return count += data[1]; }
""")
    for name, tool in (("mc", CC + ["-O1"]), ("cc", CLANG)):
        for src in (provider, app, counter):
            obj = f"{name}-{src.stem}.o"
            run(*tool, "-c", src, "-o", obj)
            if src == app:
                table = run("xcrun", "nm", "-m", obj).stdout
                assert "__thread_" not in table and "__tlv_bootstrap" not in table, table
        run(*tool, "-dynamiclib", name + "-tlv-data.o", "-o", Path(name + "-tlv.dylib").resolve())
    for a, b in (("mc", "cc"), ("cc", "mc"), ("mc", "mc")):
        run(*CC, a + "-tlv-app.o", b + "-tlv-zero.o", b + "-tlv.dylib", "-o", "tlv-app")
        run("./tlv-app")
    # Move the storage words and alignment through every chunk offset.
    forms = ("__attribute__((aligned(16))) _Thread_local static",
             "static __attribute__((aligned(16))) _Thread_local",
             "_Thread_local __attribute__((aligned(16))) static",
             "_Alignas(16) static _Thread_local", "static _Thread_local _Alignas(16)",
             "static _Alignas(16) _Thread_local")
    unit = ""
    for k in range(128):
        unit += f"int align{k}(void) {{"
        unit += " " * ((k - len(unit)) % 128) + forms[k % len(forms)]
        unit += f" int v = {k}; return ++v + ((unsigned long)&v & 15); }}\n"
    checks = " + ".join(f"align{k}()" for k in range(128))
    unit += f"int main(void) {{ return {checks} != {sum(range(1, 129))}; }}\n"
    alignment = source("tlv-align.c", unit)
    for tool in (CLANG, CC + ["-O1"]):
        run(*tool, "-c", alignment)
        symbols = run("xcrun", "nm", "-nm", "tlv-align.o").stdout
        assert symbols.count("(__DATA,__thread_vars) non-external _") == 128, symbols[-600:]
        run(*tool, "tlv-align.o", "-o", "aligned-tlv")
        run("./aligned-tlv")

    # Odd counts exercise the padding before a 16-byte template.
    lines = ["_Alignas(16) _Thread_local int wide = 1;"]
    calls = []
    for k in range(256):
        init = f" = {k}" if k % 2 else ""
        lines.append(f"_Thread_local int v{k}{init};")
        lines.append(f"static int get{k}(void) {{ return ++v{k}; }}")
        calls.append(f"get{k}()")
    pieces = [" + ".join(calls[i:i+16]) for i in range(0, len(calls), 16)]
    lines.append("int main(void) { return wide + " + " + ".join(pieces) + f" != {1 + 256 + 128**2}; }}")
    many = source("many-tlv.c", "\n".join(lines))
    run(*CC, "-O1", "--repeat", "2", many, "-o", "many-tlv")
    run("./many-tlv")
    print("ok   Darwin thread-local storage, 24 workers, mixed dylibs, 128 offsets and 257 descriptors")


def shared_runtime_imports():
    code = source("register.c", r"""#include <stdio.h>
#include <complex.h>
extern void *__dso_handle;
extern void *_tlv_bootstrap(void *);
_Thread_local int code = 19;
void *(*bootstrap)(void *) = _tlv_bootstrap;
int subscribe(void (*)(void *), void *, void *) __asm__("___cxa_atexit");
double _Complex multiply(double,double,double,double) __asm__("___muldc3");
static char letter = 'A';
static void via_pointer(void *ptr) { putchar(*(char *)ptr); }
static void __attribute__((destructor)) done(void) { putchar('B'); }
int main(void) {
    if (!bootstrap || code++ != 19) return 1;
    double _Complex product = multiply(1,2,3,4);
    double _Complex a = 1 + 2*I, b = 3 + 4*I;
    if (product != a*b || creal(product) != -5 || cimag(product) != 10) return 1;
    return subscribe(via_pointer, &letter, &__dso_handle);
}
""")
    run(*CC, "-g", "--repeat", "2", "-c", code)
    names = run("xcrun", "nm", "-ju", "register.o").stdout.split()
    for name in ("___muldc3", "___cxa_atexit", "___dso_handle", "__tlv_bootstrap"):
        assert names.count(name) == 1, names
    run(*CC, "register.o", "-o", "registered")
    assert run("./registered").stdout == "AB"
    print("ok   explicit and implicit references share compiler-rt and C runtime imports")


def dependency_files():
    inc, sysdir = Path("dep headers"), Path("sysroot")
    inc.mkdir()
    sysdir.mkdir()
    source(inc / "pick.h", "#pragma once\n#define PICK 7\n")
    source(sysdir / "pick.h", "#error -I must precede -isystem\n")
    source(sysdir / "host.h", '#include "detail.h"\n')
    source(sysdir / "detail.h", "#define HOST 8\n")
    chosen = source(inc / "chosen #$.h", "#define NUMBER 12\n")
    dormant = source(inc / "dormant.h", "#error this path is inactive\n")
    source(inc / "force.h", """#if FLAG != 73
#error -D and -U must precede -include
#endif
#include <stdint.h>
#include <host.h>
#include <pick.h>
""")
    shared = source(inc / "shared.h", """#pragma once
#include <pick.h>
#if USE_A
#define PATH "chosen #$.h"
#else
#define PATH "other.h"
#endif
#include PATH
#if 0
#include "dormant.h"
#endif
""")
    source(inc / "other.h", "#define NUMBER 13\n")
    def unit(name, branch):
        return source(name, f"""#define USE_A {branch}
#include "shared.h"
#include "shared.h"
int part{branch}(void){{return PICK + HOST + NUMBER;}}
""")
    a, b = unit("unit #$.c", 1), unit("dep-b.c", 0)
    plain = source("dep-plain.c", "int bare(void){return 12;}")
    flags = ["-isystem", sysdir, "-I", inc, "-include", "force.h", "-DFLAG=73"]
    out = Path("dir #$/obj")
    run(*CC, *flags, "-MMD", "-MP", "--repeat", "2", "--outdir", out, a, b, plain)
    def deps(path):
        return path.read_text().replace(" \\\n ", "")
    arule = deps(out / a.with_suffix(".d"))
    assert arule == (r"dir\ \#$$/obj/unit\ \#$$.o: unit\ \#$$.c dep\ headers/force.h dep\ headers/pick.h "
                     r"dep\ headers/shared.h dep\ headers/chosen\ \#$$.h" "\n"
                     "dep\\ headers/force.h:\ndep\\ headers/pick.h:\ndep\\ headers/shared.h:\n"
                     "dep\\ headers/chosen\\ \\#$$.h:\n"), repr(arule)
    brule = deps(out / b.with_suffix(".d"))
    assert "chosen" not in brule and brule.count("other.h") == 2, brule
    prule = deps(out / plain.with_suffix(".d"))
    assert "force.h" in prule and "shared" not in prule, prule

    # Let make interpret the escaped paths, loaded through a real include,
    # with no timestamp assumptions. Only selected dependencies cause a rebuild.
    makefile = source("deps.mk", "include check.d\n" + r"dir\ \#$$/obj/unit\ \#$$.o:" + "\n\t@echo touched\n")
    Path("check.d").write_text(arule)
    for header in (chosen, dormant, shared):
        printed = run("make", "-f", makefile, "-n", "-W", header).stdout
        assert ("echo touched" in printed) == (header != dormant), (header, printed)

    full = run(*CC, *flags, "-M", "-MT", "$(OBJS)", "-MQnext #$.o", a).stdout
    assert full.startswith(r"$(OBJS) next\ \#$$.o: unit\ \#$$.c") and "sysroot/host.h" in full
    assert "sysroot/detail.h" in full and "stdint.h" not in full and "dormant" not in full
    # Dependency-only jobs stop after preprocessing, even on invalid C.
    unfinished = source("not-yet.c", "#include <pick.h>\n!!!\n")
    run(*CC, "-I" + str(inc), "-MM", "-o", "only.mk", unfinished)
    assert deps(Path("only.mk")) == "not-yet.o: not-yet.c dep\\ headers/pick.h\n"
    run(*CC, "-MD", "-c", "-I", inc, "-DHOST=8", "-MFcombined.mk", "--batch-size", "1", plain, a, b)
    all_rules = deps(Path("combined.mk")).splitlines()
    assert all_rules[0] == "dep-plain.o: dep-plain.c"
    assert "chosen" in all_rules[1] and "other.h" in all_rules[2]
    result = run(*CC, *flags, "-E", "-MD", "-MF", "-", "-o", "a.i", a)
    assert result.stdout.startswith("a.i: ") and "sysroot/detail.h" in result.stdout
    assert "return 7 + 8 + 12" in " ".join(tokens(Path("a.i").read_text()))
    main = source("dep-main.c", "int part0(void);int part1(void);int main(void){return part0()+part1()!=55;}")
    run(*CC, *flags, "-MD", "--batch-size", "1", a, b, main, "-o", "dep-app")
    run("./dep-app")
    linked = deps(Path("dep-app.d"))
    assert linked.startswith(r"dep-app: unit\ \#$$.c dep-b.c dep-main.c ") and linked.count("shared.h") == 1
    assert "other.h" in linked and "chosen" in linked and "sysroot/host.h" in linked, linked

    before = shared.read_bytes()
    for args in (["-MF", "stray.d"], ["-MMD", "-MF", shared], ["-MMD", "-MF", a],
                 ["-MD", "-MF", "double.o", "-o", "double.o"], ["-M", "-o", a],
                 ["-E", "-MMD", "-MF", "-"], ["-M", "-MQ", "two\nlines"]):
        run(*CC, *flags, *args, a, fails=True)
    assert shared.read_bytes() == before and not Path("double.o").exists()
    print("ok   Make dependencies, active include lists, system search, forced headers and filename quoting")


def normalization_chunks():
    # All 9 comment/quote states, then splices that completely erase
    # several adjacent raw chunks between the bytes of a delimiter.
    lines = [
        "#define A |21\r\n", "#define B 21 /|* } */\n", "// body |/*ignored\n",
        "/* body | // ignored */\n", "/* end *|/\r", "#define C '|x'\n",
        "#define D '\\|n'\r\n", '#define E "v|alue"\n', '#define F "\\|t"\n',
    ]
    header = "#pragma once\n"
    for index, line in enumerate(lines, 1):
        before, after = line.split("|")
        header = header.ljust(index * 512 - len(before)) + before + after
    splices = "\\\r\n" * 23000
    header += "/"+splices+"* #error hidden *"+splices+"/\n"
    header += "#define JOINED (A + " + splices + "B)\n"
    header += "#if 0\n" + "X /* skipped */\r\n" * 4800 + "#endif\n"
    h = source("chunk-normal.h", header)
    text = '#include "chunk-normal.h"\n#include "chunk-normal.h"\n'
    text += """int main(void) {
    return JOINED != 42 || C != 'x' || D != 10 || E[0] != 'v' || F[0] != 9;
}
"""
    main = source("chunk-normal.c", text)
    baseline = run(*CLANG, "-E", "-P", main).stdout
    assert tokens(run(*CC, "--repeat", "2", "-E", main).stdout) == tokens(baseline)
    other = source("other-chunks.c", "/*" + "q"*71000 + "*/\n" +
                   '#include "chunk-normal.h"\nint chosen(void){return JOINED;}\n')
    small = source("tiny-header.c", "#define N 3\nint tiny(void){return N;}\n")
    run(*CC, "--repeat", "2", "-MMD", small, main, other, "-o", "normalized")
    run("./normalized")
    assert Path("normalized.d").read_text().count(h.name) == 1
    # Force another store upload and include resumption after a large header.
    source("late-normal.h", "/*" + "s" * 131072 + "*/\n#define LATE 42\n")
    h.write_text(h.read_text() + '#include "late-normal.h"\n')
    main.write_text(text.replace("!= 42", "!= LATE"))
    run(*CC, "--repeat", "2", main, other, "-o", "normalized")
    run("./normalized")
    bad = source("chunk-map.c", "/*"+splices+"*/\nint broken(void){return missing;}\n")
    message = run(*CC, "-c", bad, fails=True).stderr
    assert "chunk-map.c:23002:25:" in message, message[-300:]
    bad.write_text("/"+splices+"* still open")
    message = run(*CC, "-c", bad, fails=True).stderr
    assert "chunk-map.c:23001:" in message and "unterminated" in message, message[-300:]
    print("ok   parallel preprocessing through spliced delimiters, skipped branches and growing header stores")


def preprocessing():
    fixture = source("macros.c", r"""#define TWICE(x) ((x) + \
                                       (x))
#define ALIAS TWICE
#define PAIR(a,b) ((a) * 10 + (b))
#define ANSWER() 42
#define ERASE(x)
#define ID(x) x
#define COMMA 1, 2
#define SELF SELF
#define ONE TWO
#define TWO ONE
#if defined REMOVED
#error command-line -U failed
#elif defined(V) && TWICE(V) == 12 && !MISSING && (1 << 2 + 1) == 010
TWICE(TWICE(V)) ALIAS(3) ID(ALIAS)(7) PAIR(ANSWER(), TWICE(2))
ID(COMMA) SELF ONE TWO ERASE(PAIR(1)) EMPTY
#define LEFT <<=
#define RIGHT >>\
=
#define SHIFT >>
x LEFT 2; y RIGHT 3; z ID(<<=) 4; x SHIFT= 1; y <</**/= 2;
#else
#error wrong branch
#endif
#if 0 && 1 / 0
#include "unused.h"
#elif (1 || (1 / 0)) && ('a' == 97) && (~0 < 0) && -5 % 2 == -1
'V' "V // /*" V/**/V + + - -
#endif
#undef V
#ifndef V
V
#endif
""")
    flags = ["-DREMOVED", "-U", "REMOVED", "-D", "V=6", "-DEMPTY="]
    expected = run(*CLANG, "-E", "-P", *flags, fixture).stdout
    actual = run(*CC, "-E", "--repeat", "2", *flags, fixture).stdout
    assert tokens(actual) == tokens(expected), (actual, expected)
    run(*CC, "-E", *flags, fixture, "-o", "expanded.i")
    assert Path("expanded.i").read_text() == actual
    # Keep each compound assignment intact when replaying the input.
    shifts = "<<= >>= " * 4096
    dense = source("dense.c", "#define ID(x) x\nID(" + shifts + ")\n")
    assert tokens(run(*CC, "-E", dense).stdout) == tokens(shifts)
    splice = source("splice.c", "int ma\\\r\nin(void){ // \\\r\n#error spliced\r\nreturn 0;}")
    run(*CC, splice, "-o", "splice")
    run("./splice")

    Path("inc").mkdir()
    source("inc/common.h", """#ifndef COMMON_H
#define COMMON_H
#include "common.h"
#include "helper.h"
#include "./helper.h"
#endif
""")
    source("inc/helper.h", """#pragma once
#if VALUE & 1
#define ADJUST(x) ((x) - 1)
#else
#define ADJUST(x) ((x) + 1)
#endif
static int shared(void){return ADJUST(VALUE);}
""")
    units = []
    for i in range(19):
        units.append(source(f"pp{i}.c", f"""#define VALUE {i}
#include <common.h>
#include "common.h"
int u{i}(void){{return shared();}}
"""))
    calls = " || ".join(f"u{i}() != {i ^ 1}" for i in range(len(units)))
    main = source("ppmain.c", "".join(f"int u{i}(void);" for i in range(len(units))) +
                  "int main(void){return " + calls + ";}")
    log = run(*CC, "--profile", "--repeat", "2", "-Iinc", main, *units, "-o", "shared").stderr
    assert log.count("19 roots, 2 headers") == 2, log
    run("./shared")
    run(*CC, "--batch-size", "2", "-I", "inc", *reversed(units), main, "-o", "regrouped")
    run("./regrouped")
    # Force two or more grows on a tiny root, then check the complete output.
    header = source("long.h", "int f(void);\n" * 1400)
    root = source("grow.c", '#include "long.h"\n')
    assert run(*CC, "-E", root).stdout == header.read_text()
    assert "overwrite input" in run(*CC, "-E", root, "-o", header, fails=True).stderr
    plain = source("plain.c", "int plain(void){" + ";" * 4200 + "return 0;}")
    run(*CC, "-c", "-Iinc", plain, units[0])
    # Both small roots fit in one input batch. Their expanded versions must
    # be compiled separately, even on the second pass with cached capacities.
    source("large.h", "#define PARAM " + "x" * 1024 + "\n" + "int unused(int PARAM);\n" * 520)
    big = [source(f"big{i}.c", '#include "large.h"\n' + f"int big{i}(){{return {i};}}") for i in range(2)]
    log = run(*CC, "--repeat", "2", "--profile", "-c", *big).stderr
    assert re.findall(r"(\d+) files?,", log) == ["1"] * 4, log
    assert "2 roots, 1 header, 1 round " in log, log
    print("ok   Clang macro expansion, conditionals, line splicing, shared headers and growth")


def macro_operators():
    header = source("ops.h", r"""#pragma once
#define STR(a) # a
#define WRAP(a) STR(a)
#define CAT(a,b) a ## b
#define JOIN(a,b) CAT(a,b)
#define THREE(a,b,c) a##b##c
#define BOTH(a) STR(a) #a a ## suffix a
#define PLUS(a) a+a
#define NUM 42
#define TEXT foo
#define foobar 123
#define foo42 512
#define TWO(a,b) a
#define HEX 0x ## ff
#define MAX(x) (x ## ULL)
#define CALL(x) CAT(PL,US)(x)
#define DUAL(x) x + #x + x##tail
#define MIX(a,b) #a #b a b a##b
#define COMMA a,b
#define LOOP(x) L ## OOP(x)
#define HASH_HASH # ## #
#define EMPTY()
#define WIDE(x) L ## #x
""")
    fixture = source("joins.c", r"""
#include "ops.h"
#include "./ops.h"
#if MAX(18446744073709551615) == ~0ULL && HEX == 255 && CAT(foo,bar) == 123
STR(a  /**/    + "word\n"  + '\t') STR(NUM) WRAP(NUM)
BOTH(NUM) BOTH(TEXT) MIX(NUM,TEXT)
CAT(TEXT,bar) JOIN(TEXT,bar) JOIN(TEXT,NUM) CAT(12,uL)
CAT(foo,) CAT(,bar) CAT(,) THREE(,foo,bar) THREE(foo,,bar) THREE(foo,bar,) THREE(,,)
CAT(x+y,z+3) CAT(1,2) CAT(<,<=) CAT(/,=) CAT(+,=) CAT(!,=) CALL(NUM)
WRAP(PLUS(1)) WRAP(PLUS( 2 + 3 )) WRAP(STR("hello\\hey"))
WRAP(JOIN(TEXT,bar)) STR(TWO(a)) DUAL(NUM)
STR() WRAP(EMPTY()) MIX(COMMA,TEXT) LOOP(NUM) WRAP(a HASH_HASH b)
WRAP(CAT(1,.5)) WRAP(CAT(.,4)) WRAP(CAT(1e+,2)) WRAP(CAT(0x1p,2))
WRAP(WIDE(text)) WRAP(CAT(L,'Z'))
STR(line \
    + continued) WRAP(CAT(12,34)) STR("a" /* folded */ "b")
#else
#error wrong condition
#endif
""")
    expected = run(*CLANG, "-E", "-P", fixture).stdout
    actual = run(*CC, "-E", "--repeat", "2", fixture).stdout
    assert tokens(actual) == tokens(expected), (actual, expected)
    # Exercise both sides of a join and the raw/expanded forms of a name
    # at every source alignment, using separate macro state in each root.
    pasted = '#include "ops.h"\n#define BUILD(x) int CAT(f,x)(void){return x;}\n'
    literal = ""
    for n in range(128):
        prefix = f"#define VALUE{n} {n}\n"
        pasted += prefix + " " * ((n - len(pasted) - len(prefix)) % 128)
        pasted += f"BUILD(VALUE{n})\n#undef VALUE{n}\n"
        literal += f"int f{n}(void){{return {n};}}\n"
    run(*CC, "-c", "--repeat", "2", source("built.c", pasted), source("literal.c", literal))
    assert Path("built.o").read_bytes() == Path("literal.o").read_bytes()
    unit = source("report.c", r"""
#include "ops.h"
int puts(const char *);
#define DECLARE(x) int x ## _value = x; const char *x ## _label = #x;
DECLARE(NUM)
int main(void) {
    puts(NUM_label);
    puts(WRAP(NUM));
    puts(STR(a  + /**/ "word" '\\'));
    return NUM_value != 42 || CALL(NUM) != 84 || JOIN(TEXT,bar) != 123;
}
""")
    run(*CC, unit, "-o", "report")
    run(*CLANG, unit, "-o", "reference")
    assert run("./report").stdout == run("./reference").stdout == "NUM\n42\na + \"word\" '\\\\'\n"
    assert "overwrite input" in run(*CC, "-E", unit, "-o", header, fails=True).stderr
    print("ok   macro stringification, raw arguments, paste chains, rescanning and 128 source alignments")


def multiline_macros():
    unit = source("multiline.c", r"""#define PAIR(x,y) ((x) + (y))
#define NAME PAIR
#define APPLY(f,...) f(__VA_ARGS__)
#define QUOTE(x) #x
#define BOTH(x) #x, x
#define FIRST(a,b) a
#define SHOW(x,y) __LINE__, x, y
#define EMPTY()
int a = NAME
    /* comments and blank lines are whitespace */

    (PAIR(1,
      2),
      APPLY(
          PAIR,
          3,
          4));
int b = PAIR(
    FIRST(5, PAIR(
            1,2,3)),
    6)+PAIR(7,8);
char *c = QUOTE(one
       + two);
void report(void) {
    values(BOTH(
        PAIR(9,
            10)
    ));
    values(SHOW(__LINE__,
        __LINE__
    ));
    EMPTY(
    )
}
""")
    want = tokens(run(*CLANG, "-E", "-P", unit).stdout)
    got = tokens(run(*CC, "-E", unit).stdout)
    assert got == want, (got, want)
    bad = source("macro_error.c", "#define ID(x) (x)\nint f(){return ID(\n  missing\n);}\n")
    assert "macro_error.c:3:3: error: unknown variable" in run(*CC, "-c", bad, fails=True).stderr
    for text in ("#if ID(\n1)\n#endif", "ID(\n#undef ID\n2)", "ID(\n42"):
        source("unclosed.c", "#define ID(x) x\n" + text)
        assert "unterminated macro call" in run(*CC, "-E", "unclosed.c", fails=True).stderr
    for code in ("int a = __SIZEOF_POINTER__;", "long b = __STDC_VERSION__;", "int c = __arm64__;"):
        unit = source("target.c", code)
        run(*CC, "-c", unit, "-o", "predefined.o")
        unit.write_text(run(*CLANG, "-E", "-P", unit).stdout)
        run(*CC, "-c", unit, "-o", "literal.o")
        assert Path("predefined.o").read_bytes() == Path("literal.o").read_bytes()
    print("ok   multiline invocations, prescan, stringification, physical positions and target macros")


def file_descriptors():
    unit = source("descriptors.c", r"""
#include <sys/types.h>
#include <unistd.h>
#include <fcntl.h>
#include <errno.h>
#include <string.h>
#include <stdio.h>
#if !defined(__APPLE__) || !defined(__MACH__) || !defined(__LP64__) || !defined(__aarch64__)
#error wrong platform
#endif
#if __STDC_VERSION__ != 199901L || __SIZEOF_POINTER__ != 8 || !__LITTLE_ENDIAN__
#error wrong target
#endif
#if !__AARCH64EL__ || __BYTE_ORDER__ != __ORDER_LITTLE_ENDIAN__ || __BYTE_ORDER__ != 1234
#error wrong byte order
#endif
int main(void) {
    const char *path = "descriptor.dat";
    int fd = open(path,O_RDWR|O_CREAT|O_EXCL|O_CLOEXEC,0600);
    if (fd < 0) return 1;
    errno = 0;
    if (open(path,O_WRONLY|O_CREAT|O_EXCL,0600) >= 0 || errno != EEXIST || !strerror(errno)) return 2;
    off_t pos = 3;
    ssize_t n = write(fd,"abc123",6);
    if (n != 6 || sizeof n != 8 || sizeof pos != 8 || sizeof(mode_t) != 2) return 3;
    if (lseek(fd,pos,SEEK_SET) != 3 || pwrite(fd,"xyz",3,0) != 3) return 4;
    char buf[8] = {0};
    if (read(fd,buf,3) != 3 || strcmp(buf,"123")) return 5;
    if (pread(fd,buf,6,0) != 6 || strcmp(buf,"xyz123")) return 6;
    if (memchr(buf,'z',n) != buf+2 || strchr(buf,'1') != buf+3 || strstr(buf,"12") != buf+3) return 7;
    if (close(fd) || unlink(path)) return 8;
    if (open(path,O_RDONLY) >= 0 || errno != ENOENT) return 9;
    return 0;
}
""")
    for cc in (CLANG, CC):
        run(*cc, unit, "-o", "descriptors")
        run("./descriptors")
    print("ok   Darwin file descriptors, variadic open, 64-bit offsets, thread-local errno and string searches")


def macro_prescan():
    # Stringify the fully rescanned expansion so even a one-space change
    # inside a nested call is visible in the resulting program.
    header = r"""#define S(x) #x
#define D(x) S(x)
#define V 17
#define NEG -1
#define TXT "a\"bc"
#define CAT(x,y) x##y
#define J(x,y) CAT(x,y)
#define REPEAT(x) (x+x)
#define BOX(x) [ x ]
#define Q(x) x + #x
#define C(x) x/* a gap */-1
#define MIX(x,y) x+y x##y #x #y x + x
#define NUM88 123
#define F(a,b) a +b / a+ b
#define G(a,b) a b
#define EMPTY(x)
#define ID(x) x
#define W1(x) a x+1
#define W2(x) a+x  b
#define W3(x,y) a x##y+1
"""
    rng = random.Random(299)

    def nested(depth):
        if not depth:
            return rng.choice(["", "EMPTY(1)", "EMPTY(V)", "V", "NEG", "TXT", "'x'", "hello", "42",
                               "CAT(4,2)", "J(NUM,88)", "MIX(V,TXT)", "x/* gap */-2"])
        one = rng.randrange(3)
        left = nested(depth - 1)
        if one:
            op = rng.choice(["S", "D", "REPEAT", "Q", "C", "BOX", "ID", "W1", "W2", "EMPTY"])
            return f"{op}({left})"
        right = nested(depth - 1)
        return rng.choice(["F", "G"]) + f"({left},{right})"

    lines = ["D(W1(EMPTY(V)))", "D(W3(,))", "D(a EMPTY(1)+1)", "D(Q(Q(Q(Q(V)))))"]
    lines += [f"D({nested(rng.randint(1, 4))})" for _ in range(700)]
    unit = source("nested_macros.c", header + "\n".join(lines) + "\n")
    actual = run(*CC, "-E", unit).stdout.splitlines()
    expected = [s.strip() for s in run(*CLANG, "-E", "-P", unit).stdout.splitlines() if s.strip()]
    assert len(actual) == len(expected) == len(lines)
    for line, a, b in zip(lines, actual, expected):
        assert a == b, (line, a, b)
    print(f"ok   {len(lines)} nested macro spellings and empty argument gaps match Clang")


def macro_limits():
    # Exercise the last slot, name collisions, recycled slots and the
    # recursion guards for identifiers at both ends of the macro table.
    def two_lines(word):
        return "\n".join(" ".join(word(n) for n in range(base, base + 4096))
                         for base in (0, 4096))
    defines = "".join(f"#define M{n} M{n}\n" for n in range(8192))
    line = two_lines(lambda n: f"M{n}")
    full = source("all_macros.c", defines + line + "\n")
    assert run(*CC, "-E", full).stdout.strip() == line
    extra = source("extra_macro.c", defines + "#define EXTRA 1\n")
    assert "resource limit" in run(*CC, "-E", extra, fails=True).stderr
    changes = "".join(f"#undef M{n}\n#define R{n} {n}\n" for n in range(0,8192,3))
    inputs = two_lines(lambda n: f"R{n}" if n%3==0 else f"M{n}")
    result = two_lines(lambda n: str(n) if n%3==0 else f"M{n}")
    recycled = source("recycled.c", defines + changes + inputs + "\n")
    assert run(*CC, "--repeat", "2", "-E", recycled).stdout.strip() == result
    cycle = "".join(f"#define R{n} R{(n+1)%600}\n" for n in range(600))
    unit = source("cycle.c", cycle + "R0 R51 R599\n")
    assert run(*CC, "-E", unit).stdout.strip() == "R0 R51 R599"

    # The storage for generated spellings includes a trailing sentinel per
    # token. A fresh line can reuse all of it, also after output growth.
    name, text = "a" * 65534, "b" * 65533
    source("long_ops.h", f"#define NAME {name} ## z\n#define S(x) #x\n#define TEXT S({text})\n")
    unit = source("large_tokens.c", '#include "long_ops.h"\nNAME\nTEXT\nNAME\n')
    actual = run(*CC, "--repeat", "2", "-E", unit).stdout.splitlines()
    assert actual == [name + "z", '"' + text + '"', name + "z"]
    unit = source("grow_words.c", '#include "long_ops.h"\nNAME NAME\n')
    assert "grow_words.c:2:6: error: preprocessor resource limit" in run(*CC, "-E", unit, fails=True).stderr

    # Raw arguments for mixed uses share storage with replacement tokens.
    # 2,047 originals, fifteen expanded copies, a string and 15 extras.
    both = "#define BOTH(x) #x " + "x " * 15 + "z " * 15 + "\nBOTH("
    raw = " ".join(["x"] * 2047)
    unit = source("raw_exact.c", both + raw + ")\n")
    assert run(*CC, "-E", unit).stdout == " ".join([f'"{raw}"'] + [raw] * 15 + ["z"] * 15) + "\n"
    unit = source("raw_full.c", both + raw + " x)\n")
    assert "resource limit" in run(*CC, "-E", unit, fails=True).stderr

    # The expanded line has room for multiple full-size replacements.
    macro = "#define BLOCK " + "v " * 1024 + "\n"
    unit = source("expanded.c", macro + "BLOCK " * 128)
    assert run(*CC, "-E", unit).stdout.split() == ["v"] * 131072
    unit = source("expanded_over.c", macro + "BLOCK " * 128 + "v")
    assert "resource limit" in run(*CC, "-E", unit, fails=True).stderr

    source("concat.h", "#define JOIN(a,b) a##b\n#define BAD JOIN(1,UU)\n")
    wrong = source("bad_join.c", '#include "concat.h"\nint x = BAD;\n')
    assert "bad_join.c:2:9: error: invalid or out-of-range" in run(*CC, "-c", wrong, fails=True).stderr
    print("ok   generated spelling capacity, shared replacement space and source mapping through pasted tokens")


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


def long_macro_lines():
    # Every PAIR grows the stream and every DROP shrinks it. Repeatedly
    # sliding a flat suffix would move n*(n-1)/2 lexemes on the final pass.
    pairs = 8192
    dense = source("many-macros.c", "#define PAIR a b c\n#define DROP\n" + "PAIR DROP " * pairs)
    result = run(*CC, "--stats", "-E", "--repeat", "2", dense)
    assert result.stdout.split() == ["a", "b", "c"] * pairs
    moves = [int(n) for n in re.findall(r"(\d+) token moves", result.stderr)]
    assert len(moves) == 2 and 0 < moves[-1] <= 8 * pairs, result.stderr
    print(f"ok   {pairs * 2:,} length-changing macro expansions, {moves[-1]:,} token moves on repeat")

    # Fill the final token and spelling slots separately. Test the
    # diagnostic site even when the failure follows several replays.
    unit = source("long-line.c", "v " * 131072)
    assert run(*CC, "-E", unit).stdout.split() == ["v"] * 131072
    unit.write_text("v " * 131072 + "z\n")
    assert "long-line.c:1:262145: error: preprocessor resource limit" in run(*CC, "-E", unit, fails=True).stderr
    unit.write_text("#if 0\n" + "v " * 131073 + "\n#endif\nok\n")
    assert run(*CC, "-E", unit).stdout.strip() == "ok"
    cond = "#define M\n#if " + "defined(M)&&" * 32767 + "defined(M)"
    unit.write_text(cond + "\nyes\n#endif\n")
    assert run(*CC, "-E", unit).stdout.strip() == "yes"
    unit.write_text(cond + "&&defined(M)\nyes\n#endif\n")
    assert "resource limit" in run(*CC, "-E", unit, fails=True).stderr

    # Revisit prescanned arguments in a different order, collect a
    # continuation line, stringify original tokens, and resume after #if.
    source("has-line.h", "")
    unit.write_text(r"""
#define ID(...) __VA_ARGS__
#define SELECT(a,b,...) (__VA_ARGS__ __VA_OPT__(,) a, b)
#define QUOTE(x) #x, x
#define LEFT check(
#define check(...) SELECT(__VA_ARGS__)
#define TWO 1 + 1
#define TEST 0 || 1
#define EMPTY
#define AGAIN ID
#if TEST && __has_include(<has-line.h>) && TEST
""" + ("EMPTY TWO " * 64) + " LEFT QUOTE(TWO), ID(TWO), " +
                    "ID(TWO) " * 1100 + "\n" + "EMPTY TWO " * 1800 + r"""
) AGAIN
(ID(TWO)) TWO EMPTY _Pragma("clang diagnostic push") _Pragma("clang diagnostic pop") TWO
#endif
""")
    expected = run(*CLANG, "-std=c23", "-I.", "-E", "-P", unit).stdout
    actual = run(*CC, "-std=c23", "-I.", "-E", unit).stdout
    expected = "\n".join(line for line in expected.splitlines() if not line.lstrip().startswith("#pragma"))
    assert tokens(actual) == tokens(expected), (actual[-200:], expected[-200:])

    # Growth can happen during initial input scanning while another
    # root waits on an include or a filesystem probe.
    source("long-list.h", "#define TAKE(x) (x)\n")
    sources = []
    for i, n in enumerate((4097, 3, 16385, 17, 32767)):
        code = ('#include "long-list.h"' + '\n#if __has_include("long-list.h")\n' +
                f'unsigned char x{i}[] = ' + '{' + '1,' * n + 'TAKE(99)};\n#endif\n' +
                f'int f{i}(void){{return sizeof x{i} != {n+1} || x{i}[{n}] != 99;}}\n')
        sources.append(source(f"list{i}.c", code))
    protos = "".join(f"int f{i}(void);\n" for i in range(len(sources)))
    calls = " || ".join(f"f{i}()" for i in range(len(sources)))
    sources.append(source("list.c", protos + "int main(void){return " + calls + ";}"))
    run(*CC, "--repeat", "2", "--batch-size", "6", *sources, "-o", "long-list")
    run("./long-list")
    print("ok   131,072 input tokens, spelling limits, nested arguments, multiline growth and batch replays")


def stream_batches():
    # Seven large lines exceed the shared token budget. Smaller roots on
    # either side and include requests after growth must retain their order.
    source("stream.h", "#define BLOCK " + "; " * 1024 + "\n")
    roots = []
    for i in range(9):
        count = 1 if i == 0 or i == 6 else 65
        source(f"tail{i}.h", f"int tail_{i};\n")
        roots.append(source(f"stream{i}.c", '#include "stream.h"\n' + "BLOCK " * count +
                            f'\n#include "tail{i}.h"\n'))
    rules = run(*CC, "-M", "--batch-size", "9", "--repeat", "2", *roots).stdout
    for i, line in enumerate(rules.splitlines()):
        assert line.split() == [f"stream{i}.o:", f"stream{i}.c", "stream.h", f"tail{i}.h"], line
    assert len(rules.splitlines()) == 9
    exact = source("stream_fn.c", '#include "stream.h"\nint main(void){\n' + "BLOCK " * 127 +
                   ";" * 1019 + "\nreturn 0;}")
    run(*CC, exact, "-o", "stream_fn")
    run("./stream_fn")
    print("ok   independent macro growth, subdivided batches and a 131,072-token function")


def gnu_extensions():
    macro = r"""#define X 17
#define EMPTY
#define A(x,...) test(x , ## __VA_ARGS__)
#define MIXED(first,...) first , ##__VA_ARGS__ #__VA_ARGS__ __VA_ARGS__
#define B(x,...) start x __VA_ARGS__ end
#define C(...) g(x,##__VA_ARGS__)
#define D(...) h(__VA_ARGS__)
#define NEST(f,...) f(y, ##__VA_ARGS__)
#define P(x,...) x ## __VA_ARGS__
A(X)
A(X,)
A(X, EMPTY)
A(X,(X), X)
MIXED(X)
MIXED(x,)
MIXED(x,X)
B(x)
C()
C(X)
D()
NEST(A)
NEST(MIXED,X,Z)
P(test)
P(test,ZZ)
"""
    unit = source("gnu.c", macro)
    expected = tokens(run(*CLANG, "-std=gnu99", "-E", "-P", unit).stdout)
    for flags in ([], ["-std=c99"], ["-std=gnu99", "-std=c99"]):
        assert "number of macro arguments" in run(*CC, *flags, "-E", unit, fails=True).stderr
    for pad in ("", ("#define Pad " + "x " * 128 + "\n#undef Pad\n") * 128):
        unit = source("gnu.c", pad + macro)
        observed = tokens(run(*CC, "-std=c99", "-std=gnu99", "--repeat", "2", "-E", unit).stdout)
        assert expected == observed, observed
    values = source("wide_enums.c", r"""#include <stdio.h>
#define P(x) printf(#x " %lu %d 0x%llx\n",sizeof(x),(0*(x)-1)<0,(unsigned long long)(x))
enum A { A1=0u,A2=0x7fffffffu,A3=0x80000000,A4,A5=A3>>1 };
enum B { B1=-1,B2=0xffffffffU, B3 };
enum C { C1=0xffffffffu, C2 = 0x100000000llu,C3=-1,C4=1 };
enum D { D1=1,D2=0x80000000u,D3=0xffffffffu,D4,D5=1ull<<63 };
enum E { E1=-2147483649LL,E2=0xff000000U };
enum F { F1=2147483647,F2,F3=1 };
int main(){P((enum A)0);P(A1);P(A2);P(A3);P(A4);P(A5);P((enum B)0);P(B1);P(B2);P(B3);P((enum C)0);P(C1);P(C2);P(C3);P(C4);P((enum D)0);P(D1);P(D2);P(D3);P(D4);P(D5);P((enum E)0);P(E1);P(E2);P((enum F)0);P(F1);P(F2);P(F3);}
""")
    run(*CLANG, "-std=gnu99", values, "-o", "expected-enums")
    expected = run("./expected-enums").stdout
    for level in ("-O0", "-O1"):
        run(*CC, "-std=gnu99", level, values, "-o", "enums")
        assert run("./enums").stdout == expected
    for body in ("A=~0UL,B", "A=-1,B=~0UL"):
        assert "wider than 64 bits" in run(*CC, "-std=gnu99", "-c",
                                            source("too_big.c", f"enum E {{{body}}}; int x;"), fails=True).stderr
    print("ok   GNU omitted arguments, comma deletion, nested raw uses and 32/64-bit enum ranges match Clang")


def macro_replacements():
    # Exhaust the replacement cache through #undef. A definition straddling
    # its end must fall back as a unit and leave room for a later short one.
    padding = ("#define FILL " + "item " * 127 + "\n#undef FILL\n") * 129
    names = ",".join(f"x{i}" for i in range(64))
    args = ",".join(str(i) for i in range(63)) + ",ARG"
    head = f"""#define JOIN64({names}) #x63 x63 x0##x63 x31##x32 x63##x1 x62
#define JOIN64({names}) #x63 x63 x0##x63 x31##x32 x63##x1 x62
#define ARG 9
#define V64({names.rsplit(',', 1)[0]},...) #__VA_ARGS__ __VA_ARGS__
#define SPACE(A,B,C) A B C
#define STRING(A) #A
#define TEXT(A) STRING(A)
#define CAT(A,B) A##B
#define V 1
#define F(x,y) (x)*(y)
#define Q(x) TEXT(x) x #x
"""
    body = f"""JOIN64({args})
V64({args},2,3)
TEXT(SPACE(a,,b))
Q(CAT(A,RG))
TEXT(F(1 + 3, 4))
#define V 1
#undef CAT
#define CAT(a,b) b##a
CAT(RG,A)
"""
    reference = source("macro_baseline.c", head + body)
    expected = run(*CLANG, "-E", "-P", reference).stdout
    for prefix in ("", padding, padding + "#define LAST end\n"):
        actual = source("macro_cache.c", prefix + head + body)
        result = run(*CC, "-E", "--stats", "--repeat", "2", actual)
        assert tokens(result.stdout) == tokens(expected), (result.stdout, expected)
        counts = re.findall(r"(\d+) cached expansions?, (\d+) rescans?", result.stderr)
        assert len(counts) == 2 and counts[0] == counts[1], result.stderr
        cached, rescanned = map(int, counts[0])
        assert cached + rescanned and bool(rescanned) == bool(prefix), result.stderr
    print("ok   64 macro parameters, cached and rescanned replacements, exhausted cache and mixed raw uses")


def variadic_macros():
    # Preserving commas inside a variadic argument also preserves the
    # spaces around them when the argument is used with #.
    source("arguments.h", r"""#pragma once
#define V(...) __VA_ARGS__
#define V(...) __VA_ARGS__
#define RAW(...) #__VA_ARGS__
#define SHOW(...) RAW(__VA_ARGS__)
#define PREFIX(x,...) x##__VA_ARGS__
#define SUFFIX(x,...) __VA_ARGS__##x
#define BOTH(k,...) #k #__VA_ARGS__ k __VA_ARGS__ #__VA_ARGS__
#define CHOOSE(a,b,c,d,e,f,g,...) __VA_ARGS__ a g
#define TWICE(...) (__VA_ARGS__) + (__VA_ARGS__)
#define FORWARD(f,...) f(__VA_ARGS__)
#define IGNORE(x,...) x
#define ONE(x) x
#define PAIR 4, 5
#define X 6
#define startX 18
#define Xend 20
""")
    fixture = source("va.c", r"""#define INCLUDE(...) #__VA_ARGS__
#include INCLUDE(arguments.h)
#if FORWARD(TWICE, X) != 12
#error bad expansion
#endif
RAW() RAW(,,) RAW( , ,,, ) SHOW() V() PREFIX(a,) SUFFIX(end,)
RAW(X,  PAIR, (,), "a,b" /* gap */ , 'c') SHOW(X,  PAIR, (,), "a,b" /* gap */ , 'c')
BOTH(X, X, PAIR, (X,PAIR)) BOTH(,) BOTH(K,,X,,) BOTH(X, BOTH(PAIR,X,PAIR), PAIR)
PREFIX(start,X, other) SUFFIX(end, other, X)
FORWARD(RAW,X,PAIR) FORWARD(BOTH,X,V(1,2),V(3,4)) FORWARD(V,)
CHOOSE(1,2,3,4,5,6,7,8,9,10,11,12,13,14,15)
IGNORE(X,ONE(1,2)) RAW(ONE(1,2),ONE(3,4))
""")
    # Give the variable argument many more tokens than the parameter limit.
    with fixture.open("a") as f:
        f.write("SHOW(" + ", ".join(["X", "PAIR"] * 100) + ")\n")
    expected = run(*CLANG, "-pedantic-errors", "-E", "-P", fixture).stdout
    actual = run(*CC, "--repeat", "2", "-E", fixture).stdout
    assert tokens(actual) == tokens(expected), (actual, expected)

    program = source("va_run.c", r"""#include "arguments.h"
#include <stdint.h>
#define TABLE(type,name,...) static const type name[] = { __VA_ARGS__ };
TABLE(uint8_t, sequence, PAIR, X, V(7, 8), PREFIX(start,X), SUFFIX(end,X))
int puts(const char *);
int add(int a, int b) { return a + b; }
int main(void) {
    puts(RAW(PAIR, X));
    puts(SHOW(PAIR, X));
    return sizeof sequence != 7 || sequence[1] != 5 || sequence[5] != 18 ||
           sequence[6] != 20 || FORWARD(add, PAIR) != 9;
}
""")
    run(*CC, program, "-o", "va_run")
    run(*CLANG, "-pedantic-errors", program, "-o", "va_ref")
    assert run("./va_run").stdout == run("./va_ref").stdout == "PAIR, X\n4, 5, 6\n"
    print("ok   C99 variadic macros, comma forwarding, stringification, token pasting and empty tails")


def platform_macros():
    types = ["__INT8_TYPE__", "__UINT8_TYPE__", "__INT16_TYPE__", "__UINT16_TYPE__",
             "__INT32_TYPE__", "__UINT32_TYPE__", "__INT64_TYPE__", "__UINT64_TYPE__",
             "__INTMAX_TYPE__", "__UINTMAX_TYPE__", "__PTRDIFF_TYPE__", "__SIZE_TYPE__",
             "__INTPTR_TYPE__", "__UINTPTR_TYPE__", "__WCHAR_TYPE__", "__WINT_TYPE__"]
    numbers = ["__CHAR_BIT__", "__INT_WIDTH__", "__SIZE_WIDTH__", "__SHRT_WIDTH__",
               "__LONG_WIDTH__", "__PTRDIFF_WIDTH__", "__INTPTR_WIDTH__", "__SIZEOF_SHORT__",
               "__SIZEOF_FLOAT__", "__SIZEOF_DOUBLE__", "__SIZEOF_INT__", "__SIZEOF_LONG__",
               "__SIZEOF_LONG_LONG__", "__SIZEOF_LONG_DOUBLE__", "__SIZEOF_SIZE_T__",
               "__SIZEOF_PTRDIFF_T__", "__ATOMIC_RELAXED", "__ATOMIC_CONSUME",
               "__ATOMIC_ACQUIRE", "__ATOMIC_RELEASE", "__ATOMIC_ACQ_REL", "__ATOMIC_SEQ_CST"]
    text = '''#include <stdio.h>
#define SPELL(a) #a
#define TEXT(a) SPELL(a)
#define DATA(a,b) printf("%s=%zu:%d\\n", TEXT(a),sizeof(a),b)
#define JOIN(a,b) a##b
#define COUNT(a) ((a) + 100*(a))
#define DISCARD(x)
int main(void) {
    DISCARD(__COUNTER__)
    printf("%s\\n", SPELL(__COUNTER__));
    printf("%d\\n", COUNT(__COUNTER__));
    printf("%d\\n", __COUNTER__);
    DATA(JOIN(__SIZE_,TYPE__),__COUNTER__);
    DATA(__INT64_TYPE__, COUNT(__COUNTER__));
'''
    for name in types:
        text += f'    DATA({name}, ((__COUNTER__)));' + "\n"
    for name in numbers:
        text += f'    printf("%d\\n", {name});' + "\n"
    text += r'''    int $ = 0b101, cost$ = 0B1101u;
#define $(x) ((x)*2)
    printf("%d %d %llu\n", $, $(cost$), 0B1111111111111111111111111111111111111111111111111111111111111111ULL);
    return 0;
}
#if 0b110u != 6 || 0B10101 != 21
#error binary
#endif
'''
    file = source("builtin-types.c", text)
    for name, tool in (("target-clang", CLANG), ("target-mc", CC)):
        run(*tool, "-std=gnu99", file, "-o", name)
    expected = run("./target-clang").stdout
    assert expected.startswith("__COUNTER__\n0\n1\nlong unsigned int=8:2\nlong long int=8:303\n")
    assert run("./target-mc").stdout == expected
    for i, literal in enumerate(["0b", "0B202", "0b" + "1" * 65, "0b010uu", "0b10lL"]):
        file = source("bad-binary.c", "unsigned long long x = " + literal + ";")
        assert "integer literal" in run(*CC, "-c", file, fails=True).stderr
    plain = source("predef.c", '__SIZE_TYPE__ f(void){return sizeof(__UINT64_TYPE__)+__COUNTER__;}')
    run(*CC, "-c", plain)
    print("ok   target type spellings, widths, nested counters, binary constants and dollar identifiers")


def header_queries():
    area = Path("header-query-files")
    area.mkdir()
    inputs = []
    for j in range(1, 4):
        directory = area / f"dir{j}"
        directory.mkdir()
        code = f"enum {{ call{j}=__COUNTER__, level{j}=__INCLUDE_LEVEL__ }};\n"
        if j < 3:
            code += '''#if !__has_include_next(<chain.h>) || !__has_include_next("chain.h")
#error missing wrapper
#endif
#define NEXT_CHAIN <chain.h>
#include_next NEXT_CHAIN
'''
        else:
            code += '''#if __has_include_next("chain.h")
#error found too much
#endif
'''
        source(directory / "chain.h", code)
    source(area / "check only.h", "#error must not read this file\n")
    source(area / "used.h", "enum { answer = 42 };\n")
    source(area / "dir2" / "optional.h", "#error must not include\n")
    source(area / "dir3" / "system-only.h", "#error system probe only\n")
    for i in range(9):
        text = '''#include <chain.h>
#define TEST(name) __has_include(name)
#define HERE "check only.h"
#define optional replaced
#if !defined(__has_include) || !defined(__has_include_next)
#error missing
#endif
#if __COUNTER__ != 3 || !TEST(HERE) || __has_include(<missing.h>) || __COUNTER__ != 4
#error probe
#elif __has_include("absent.h")
#error should not find
#elif !__has_include(<stdint.h>) || !__has_include(<optional.h>) || !__has_include(<system-only.h>)
#error macro probe
#endif
#if __has_include("used.h") && __has_include("./used.h")
#include "used.h"
#endif
_Static_assert(__COUNTER__ == 5 && __INCLUDE_LEVEL__ == 0 && answer == 42, "current");
_Static_assert(call1 == 0 && call2 == 1 && call3 == 2, "counter");
_Static_assert(level1 == 1 && level2 == 2 && level3 == 3, "level");
'''
        inputs.append(source(area / f"entry{i}.c", text + f"int value{i}(void){{return __COUNTER__+{i};}}\n"))
    (area / "alias").symlink_to("dir1", target_is_directory=True)
    opts = ["-I", area / "dir1", "-I", area / "alias", "-I", area / "dir3",
            "-I", area / "dir2", "-I", area / "dir2", "-isystem", area / "dir3"]
    run(*CLANG, *opts, "-fsyntax-only", *inputs)
    shared = area / "shared"
    solo = area / "solo"
    stats = run(*CC, *opts, "--outdir", shared, "-MMD", "--stats", *inputs).stderr
    assert "8 header copies" in stats, stats
    run(*CC, *opts, "--outdir", solo, "-MD", "--no-share-headers", *inputs)
    for i in range(len(inputs)):
        a = (shared / f"entry{i}.d").read_text()
        b = (solo / f"entry{i}.d").read_text()
        for dep in ("check\\ only.h", "used.h", "optional.h", "dir1/chain.h", "dir2/chain.h"):
            assert a.count(dep) == b.count(dep) == 1, (dep, a, b)
        for dep in ("dir3/chain.h", "system-only.h"):
            assert dep not in a and dep in b
        assert "absent.h" not in b and "missing.h" not in b and "stdint.h" not in b
        assert (shared / f"entry{i}.o").read_bytes() == (solo / f"entry{i}.o").read_bytes()
    run(*CC, *opts, "-g", "--repeat", "2", "-c", inputs[0], "-o", area / "debug.o")
    target = area / "check only.h"
    old = target.read_bytes()
    run(*CC, *opts, "-c", inputs[0], "-o", target, fails=True)
    assert target.read_bytes() == old
    print("ok   present and absent header queries, wrapper order, counters, shared prefixes and dependencies")


def header_query_resumption():
    root = Path("qgrow")
    root.mkdir()
    # While an earlier slice replays with a larger token buffer, a later
    # one is waiting in the middle of a line containing three header tests.
    grow = source(root / "grow.c", "#define PACK " + "; " * 1024 + "\n"
                  + "int grow(void) {\n" + "PACK " * 6 + "\nreturn 3;}\n")
    source(root / "checked.h", "/* intentionally unfinished")
    probe = source(root / "probe.c", '''#define HAS(x) __has_include(x)
#if __COUNTER__ != 0 || !HAS("checked.h") || HAS("absent.h") || !HAS(<stdint.h>) || __COUNTER__ != 1
#error invalid probe
#endif
_Static_assert(__COUNTER__ == 2, "no replay");
int probe(void){return __COUNTER__;}
''')
    out = root / "multi"
    stats = run(*CC, "--outdir", out, "--stats", "--repeat", "2", "-MMD", grow, probe).stderr
    assert "1 root replays" in stats and "0 root replays" in stats, stats
    run(*CC, "-c", probe, "-o", root / "alone.o")
    assert (out / "probe.o").read_bytes() == (root / "alone.o").read_bytes()
    deps = (out / "probe.d").read_text()
    assert "checked.h" in deps and "absent.h" not in deps, deps
    # A cached negative result must not affect a sibling's quoted
    # search. A cached success must not satisfy a real include request.
    dirs = (root / "a", root / "b")
    for d in dirs:
        d.mkdir()
    source(dirs[1] / "inside.h", "#error probe must not open\n")
    checks = [source(d / f"unit{i}.c", '#if __has_include("inside.h") != ' + str(i) +
                     '\n#error wrong directory\n#endif\nint f' + str(i) + ';\n') for i, d in enumerate(dirs)]
    run(*CC, "--outdir", out, "-MD", *checks)
    assert "inside.h" not in (out / "unit0.d").read_text()
    assert "inside.h" in (out / "unit1.d").read_text()
    file = source(root / "real.c", '#if __has_include("checked.h")\n#include "checked.h"\n#endif\n')
    assert "unterminated" in run(*CC, "-E", file, fails=True).stderr
    for expr in ['__has_include()', '__has_include(<>)', '__has_include(42)',
                 '__has_include("a", "b")', '__has_include(<no.h)', '__has_include_next']:
        file = source(root / "bad.c", "#if " + expr + "\n#endif\n")
        assert "header name" in run(*CC, "-E", file, fails=True).stderr
    print("ok   resumed header probes across stream growth and isolated positive and negative checks")


def computed_includes():
    # The very same directive in route.h sees a different replacement
    # list in each root, and can select another file on the next inclusion.
    Path("routes").mkdir()
    Path("routes/local").mkdir()
    Path("choices").mkdir()
    source("routes/route.h", "#include SELECT\n")
    source("routes/helpers.h", r"""#pragma once
#define HEADER(x) <x>
#define STRING(x) #x
#define QUOTE(x) STRING(x)
#define MERGE(x,y) x##y
#define GLUE(x,y) MERGE(x,y)
#define CONFIG(i) QUOTE(GLUE(config,i).h)
""")
    for n in range(4):
        source(f"routes/config{n}.h", f"#define INPUT {10 + n}\n")
        source(f"choices/config{n}.h", f"#define INPUT {20 + n}\n")
    source("routes/local/route.h", "#include SELECT\n")
    source("routes/local/config0.h", "#define INPUT 37\n")
    source("choices/SELECT", "#define LITERAL 8\n")
    common = r"""
#include <helpers.h>
#define SELECT CONFIG(ID)
#include <route.h>
enum { LOCAL = INPUT };
#undef INPUT
#undef SELECT
#define SELECT HEADER(GLUE(config,ID).h)
#include <route.h>
enum { SEARCH = INPUT };
#undef INPUT
#undef SELECT
#define SELECT "config0.h"
#include <local/route.h>
#include <SELECT>
#include HEADER(stdint.h)
#if 0
#include CONFIG(999)
#endif
"""
    units, checks = [], []
    for n in range(67):
        units.append(source(f"choice{n}.c", f"#define ID {n%4}\n" + common +
                            f"uint32_t pick{n}(void){{return 1000*LOCAL+10*SEARCH+INPUT+LITERAL;}}\n"))
        checks.append(f"pick{n}() != {1000*(10+n%4)+10*(20+n%4)+37+8}")
    main = source("pick.c", "".join(f"unsigned pick{n}(void);\n" for n in range(len(units))) +
                  "int main(void){return " + "||".join(checks) + ";}\n")
    flags = ["-Ichoices", "-Iroutes"]
    run(*CC, "--batch-size", "128", "--repeat", "2", *flags, *units, main, "-o", "chosen")
    run("./chosen")
    run(*CC, "--batch-size", "11", *flags, *reversed(units), main, "-o", "reversed")
    run("./reversed")
    run(*CLANG, *flags, "-fsyntax-only", *units[:4])

    source("routes/shared.h", "int proto(void);\n" * 1550)
    large = source("expanding.c", '#define HEADER "shared.h"\n#include HEADER\n')
    assert run(*CC, "-Iroutes", "--repeat", "2", "-E", large).stdout == "int proto(void);\n" * 1550
    assert "overwrite input" in run(*CC, "-Iroutes", "-E", large, "-o", "routes/shared.h", fails=True).stderr
    print("ok   computed quoted and angle includes across 67 roots, repeat expansion, output growth and regrouping")


def header_guards():
    area = Path("guards")
    area.mkdir()

    def compare(body, skips, *, fails=False):
        unit = source(area / "main.c", body)
        base = run(*CC, "--no-guard-cache", "--stats", "-E", unit, fails=fails)
        fast = run(*CC, "--stats", "-E", unit, fails=fails)
        assert fast.stdout == base.stdout
        if fails:
            assert fast.stderr.split("error:")[-1] == base.stderr.split("error:")[-1]
            return fast.stderr
        def counts(log):
            values = re.search(r"(\d+) preprocessing steps, \d+ shared steps \| (\d+) guard skips, "
                               r"(\d+) guarded steps", log)
            assert values, log
            return tuple(map(int, values.groups()))
        work, hits, saved = counts(fast.stderr)
        total, zero, none = counts(base.stderr)
        assert hits == skips and zero == none == 0 and work + saved == total, (fast.stderr, base.stderr)
        return fast.stdout

    head = '#include "whole.h"\n'
    for test in ("#ifndef GUARD", "#if !defined(GUARD)", "#if ! defined GUARD"):
        source(area / "whole.h", "\n /* blank */\n" + test + """
#define GUARD 123
#define APPLY(x) ((x)+3)
#if GUARD
int x=APPLY(

    55);
#else
#error unexpected
#endif
int v=__COUNTER__;
#endif /* GUARD */""")
        out = compare(head*3 + "#undef GUARD\n" + head*2, 3)
        assert out.count("int") == 4 and out.count("55") == 2
        out = compare("#define GUARD 11\n" + head*2 + "#undef GUARD\n" + head, 1)
        assert out.count("55") == 1
        # The shortcut must not conceal nesting errors in the inactive body.
        error = compare(head + "#if 1\n"*63 + head + "#endif\n"*63, 0, fails=True)
        assert "whole.h:6:" in error, error

    # An earlier token, trailing directive, alternative branch or more
    # complicated condition disqualifies the whole-file optimization.
    simple = "#ifndef SEEN\n#define SEEN\nint first;\n#endif\n"
    cases = [
        ("int before;\n" + simple, "before"),
        (simple + "int after;\n", "after"),
        (simple + "#define POST __COUNTER__\n", "first"),
        ("#ifndef SEEN\n#define SEEN\n#else\nint second;\n#endif\n", "second"),
        ("#ifndef SEEN\n#define SEEN\n#elif 1\nint third;\n#endif\n", "third"),
        ("#if !defined(SEEN) || 1\n#define SEEN\nint either;\n#endif\n", "either"),
        ("#if !defined(SEEN)\n#define SEEN\n#endif\n#ifdef SEEN\nint tail;\n#endif\n", "tail"),
    ]
    for text, marker in cases:
        source(area / "whole.h", text)
        assert marker in compare(head*3, 0)

    # Inclusion via a second spelling shares the file identity. A
    # direct-mapped slot collision must never skip another header.
    source(area / "whole.h", simple)
    assert compare(head + '#include "./whole.h"\n', 1).count("first") == 1
    includes = []
    for i in range(145):
        source(area / f"h{i}.h", f"#ifndef H{i}\n#define H{i}\nint value{i};\n#endif\n")
        includes.append(f'#include "h{i}.h"\n')
    out = compare("".join(includes + list(reversed(includes))), 128)
    assert out.count("int") == 145
    # A recognized guard can be absent or be restored by pop_macro.
    out = compare(head + '#pragma push_macro("SEEN")\n#undef SEEN\n' + head
                  + '#pragma pop_macro("SEEN")\n' + head, 1)
    assert out.count("first") == 2
    print("ok   include guards, step accounting, inactive branches, cache collisions and restored macros")


def header_chains():
    area = Path("chains")
    area.mkdir()
    source(area / "common.h", """#pragma once
#define COMBINE(x) ((x)+31)
enum {A=__COUNTER__};
""" + "extern int early(int);\n"*60)
    for i, value in enumerate((17, 95)):
        source(area / f"family{i}.h", f"#define FAMILY {value}\n")
    source(area / "leaf.h", "#pragma once\nenum {B=__COUNTER__};\n")
    source(area / "values.h", """#include "leaf.h"
enum {C=COMBINE(FAMILY),D=__COUNTER__};
""" + "extern int late(int);\n"*380)
    source(area / "finish.h", "enum {E=UNIQUE+__COUNTER__};\n")
    roots = []
    for i in range(24):
        program = ("/* start */\n"*i + '#include "common.h"\n'
                   + f' /* group */ #include "family{i%2}.h"\n'
                   + '\n /* a shared path with different macro states */\n#include "values.h"\n'
                   + '#include "./common.h"\n'
                   + f'#define UNIQUE {i}\n#include "finish.h"\n'
                   + f'int value{i}(void){{return A+B+C+D+E+__LINE__;}}\n')
        roots.append(source(area / f"unit{i}.c", program))
    def build(name, *flags):
        out = area / name
        stats = run(*CC, "-g", "-MMD", "--stats", "--outdir", out, *flags, *roots).stderr
        objects = {p.name: p.read_bytes() for p in out.glob("*.o")}
        deps = {p.name: p.read_text().replace(str(out), "<out>", 1) for p in out.glob("*.d")}
        assert len(objects) == len(deps) == len(roots)
        match = re.search(r"(\d+) preprocessing steps, (\d+) shared steps", stats)
        assert match, stats
        return (objects, deps), stats, int(match[1]), int(match[2])
    shared, stats, steps, reused = build("shared")
    basic, solo, total, none = build("solo", "--no-share-headers")
    assert shared == basic
    # All roots share common.h. They split by family, then return to
    # values.h with distinct macro states despite equal output lengths.
    assert "67 header copies" in stats and "0 header copies" in solo, (stats, solo)
    assert steps + reused == total and reused > steps and none == 0, (stats, solo)
    for i in range(24):
        deps = shared[1][f"unit{i}.d"]
        assert deps.count("common.h") == 1 and deps.count("leaf.h") == 1
        assert f"family{i%2}.h" in deps and f"family{1-i%2}.h" not in deps
    host = source(area / "host.c", "".join(f"int value{i}(void);\n" for i in range(24))
                  + "int main(void){return " + "||".join(
                      f"value{i}()!={6+31+(17 if i%2==0 else 95)+i+roots[i].read_text().count(chr(10))}"
                      for i in range(24)) + ";}\n")
    run(*CLANG, host, *(area / "shared").glob("*.o"), "-o", area / "combined")
    run(area / "combined")
    print(f"ok   24 roots, three consecutive includes and two macro states, {steps} of {total} steps executed")


def shared_headers():
    # Two groups stop at different depths. Make one header grow the
    # output, copy a freed macro slot and carry both #pragma once and
    # an ordinary include guard past the prefix boundary.
    area = Path("prefix")
    area.mkdir()
    source(area / "inner.h", r'''#pragma once
#define WRAP(a,b) ((a)+(b))
#define SITE __LINE__
#define HERE __FILE__
#define TMP 123
#undef TMP
#define SEED 7
''')
    source(area / "outer.h", '#ifndef OUTER\n#define OUTER\n#include "inner.h"\n'
           + 'static int helper(void){return WRAP(SEED,2);}\n' + "int proto(void);\n" * 800 + "#endif\n")
    source(area / "other.h", '#include "inner.h"\nstatic int helper(void){return WRAP(SEED,4);}\n')
    roots, checks = [], []
    for i in range(49):
        first = "outer.h" if i % 2 else "other.h"
        code = ("/*leading*/\n" * i + f' # include "{first}"\n#include "inner.h"\n'
                + f"#undef SEED\n#define SEED {i}\n#define NEW {2*i}\n")
        line = code.count("\n") + 1
        path = area / f"p{i}.c"
        code += (f"int value{i}(void){{return SITE + WRAP(SEED,NEW) + helper();}}\n"
                 + f"const char *name{i}(void){{return HERE;}}\n")
        roots.append(source(path, code))
        checks.append(f'value{i}()!={line+3*i+(9 if i%2 else 11)} || strcmp(name{i}(),"{path}")')
    host = source(area / "host.c", "#include <string.h>\n" +
                  "".join(f"int value{i}(void); const char *name{i}(void);\n" for i in range(49)) +
                  "int main(void){return " + "||".join(checks) + ";}\n")

    def build(inputs, name, *opts):
        target = area / name
        res = run(*CC, "--stats", "-MMD", "--outdir", target, *opts, *inputs)
        objects = {p.name: p.read_bytes() for p in target.glob("*.o")}
        deps = {p.name: p.read_text().replace(str(target), "<out>", 1) for p in target.glob("*.d")}
        assert len(objects) == len(deps) == len(inputs)
        return (objects, deps), res.stderr

    actual, stats = build(roots, "team")
    other, solo = build(roots, "solo", "--no-share-headers")
    assert "47 header copies" in stats and "0 header copies" in solo, (stats, solo)
    assert actual == other
    for i in range(49):
        deps = actual[1][f"p{i}.d"]
        assert deps.count("inner.h") == 1 and ("outer.h" if i % 2 else "other.h") in deps
    run(*CLANG, host, *(area / "team").glob("*.o"), "-o", area / "check-exe")
    run(area / "check-exe")
    repeated, log = build(list(reversed(roots)), "more", "--repeat", "2")
    assert repeated == actual and "47 header copies" in log and "0 header copies" in log

    # Consecutive forced includes can share their common preamble state.
    # Each recipient still resumes with its own source and definitions.
    source(area / "forced.h", "#define GET(x) WRAP(x,SEED)\n")
    forced = [source(area / f"forced{i}.c", f"#undef SEED\n#define SEED {i}\nint forced{i}=GET(5);\n")
              for i in range(4)]
    args = ["-DARG=7", "-include", area / "inner.h", "-include", area / "forced.h"]
    actual, log = build(forced, "force", *args)
    assert "6 header copies" in log and actual == build(forced, "check", *args, "--no-share-headers")[0]

    # Earlier definitions and computed spellings must remain independent.
    local = [source(area / f"own{i}.c", f'#define BASE {i}\n#include "values.h"\nint own{i}=V;\n')
             for i in range(5)]
    source(area / "values.h", "#define V (2*BASE)\n")
    actual, log = build(local, "left")
    assert "0 header copies" in log and actual == build(local, "also", "--no-share-headers")[0]
    for i, path in enumerate(local):
        source(path, f'#define HEAD "inner.h"\n#include HEAD\nint own{i}=SITE;\n')
    assert "0 header copies" in build(local, "computed")[1]

    # A root included by the prefix changes the per-root visited set.
    # Resume waiting requests independently instead of copying that set.
    source(area / "loop.h", '#pragma once\n#include "cycle.c"\n')
    cross = [source(area / name, '#include "loop.h"\nint shared_value;\n') for name in ("cycle.c", "peer.c")]
    actual, log = build(cross, "from")
    assert "0 header copies" in log and actual == build(cross, "base", "--no-share-headers")[0]
    assert actual[1]["cycle.d"].count("cycle.c") == 1 and "cycle.c" in actual[1]["peer.d"]

    # A token-stream restart also releases the waiting jobs.
    source(area / "huge.h", "#define PACK " + "; " * 1024 + "\nstatic int f(void){\n" + "PACK " * 6 +
           "\nreturn 5;}\n")
    restart = [source(area / f"r{i}.c", f'#include "huge.h"\nint v{i}(void){{return f();}}') for i in range(3)]
    actual, log = build(restart, "busy")
    assert "3 root replays" in log and actual == build(restart, "free", "--no-share-headers")[0], log

    source(roots[-1], '\n\n#include "other.h"\nint x(void){return bad_name;}\n')
    result = run(*CC, "--stats", "-c", roots[0], roots[-1], fails=True)
    assert "1 header copy" in result.stderr and "prefix/p48.c:4:20:" in result.stderr, result.stderr
    source(area / "inner.h", '#error failed opening header\n')
    result = run(*CC, "-c", roots[0], roots[-1], fails=True)
    assert "prefix/inner.h:1:" in result.stderr, result.stderr
    print("ok   49 independent source maps and macro states after shared headers, replay and fallback")


def active_includes():
    # One file walks a long chain while all its siblings finish. Resuming
    # by compacted index must keep the original job, map and dependencies.
    depth = 20
    for i in range(depth):
        body = f'#include "depth{i+1}.h"\n' if i + 1 < depth else "#define LAST 42\n"
        source(f"depth{i}.h", "#pragma once\n" + body)
    roots = []
    for i in range(64):
        lead = '#include "depth0.h"\n#include "depth0.h"\n' if i == 37 else f"#define LAST {i}\n"
        roots.append(source(f"deep{i}.c", lead + f"int x{i}=LAST;\n"))
    args = ["--stats", "--repeat", "2", "-c", "-MMD", "--outdir", "nested", *roots]
    log = run(*CC, *args).stderr
    first, repeat = [s for s in log.splitlines() if s.startswith("preprocess ")]
    assert " ms " not in log
    assert "mutually exclusive" in run(*CC, "--stats", "--profile", "-E", roots[0], fails=True).stderr
    assert "64 roots, 20 headers, 21 rounds" in first and "84 root visits, 1260 skipped" in first, first
    assert "1 header hit, 20 requests" in first and "64 cached expansions, 0 rescans" in first, first
    assert "64 root visits, 0 skipped" in repeat and "21 header hits, 0 requests" in repeat, repeat
    for i in range(64):
        dep = Path(f"nested/deep{i}.d").read_text()
        assert dep.count("depth") == (depth if i == 37 else 0), dep
    source("depth19.h", "#pragma once\n#define LAST missing\n")
    result = run(*CC, *args, fails=True)
    assert "deep37.c:3:9: error:" in result.stderr, result.stderr

    # Different quote directories and the angle search path share a
    # spelling. Literal and computed names in the same directory share a key.
    for name, value in [("first", 11), ("second", 22), ("system", 33)]:
        folder = Path("search") / name
        folder.mkdir(parents=True)
        source(folder / "local.h", f"{value}\n")
        source(folder / "route.h", '#include "local.h"\n#include Q\n#include <local.h>\n#include A\n')
    unit = source("routes.c", '#define Q "local.h"\n#define A <local.h>\n'
                  '#include "search/first/route.h"\n#include "search/second/route.h"\n')
    out = run(*CC, "--stats", "-isystem", "search/system", "-E", unit)
    assert out.stdout.split() == "11 11 33 33 22 22 33 33".split()
    assert "5 header hits, 5 requests" in out.stderr, out.stderr

    # Eight different fixed-length names collide in the last hash slot
    # for the root's quote directory, exercising wraparound and full keys.
    collisions = []
    for i in range(100000):
        name = f"slot{i:05d}.h"
        h = 2166136261
        for c in name.encode():
            h = ((h ^ c) * 16777619) & 2047
        if h == 2047:
            collisions.append(name)
            if len(collisions) == 9:
                break
    assert len(collisions) == 9
    for i, name in enumerate(collisions[:-1]):
        source(name, f"{i}\n")
    lines = "".join(f'#include "{s}"\n' for s in collisions[:-1])
    unit = source("slots.c", lines * 2)
    out = run(*CC, "--stats", "-E", unit)
    assert out.stdout.split() == [str(i) for i in range(8)] * 2
    assert "8 header hits, 8 requests" in out.stderr, out.stderr
    source(unit, lines + f'#include "{collisions[-1]}"\n')
    assert "slots.c:9:" in run(*CC, "-E", unit, fails=True).stderr
    print("ok   1,260 idle root visits skipped, stable maps and dependency order, include path collisions")


def include_capacity():
    # Generate 1,088 different names for one header, with room to spare
    # in the byte store. At 1,024 entries every other lookup must fall back.
    source("bounded.h", "#pragma once\n#define VAL 42\n")
    roots = []
    for i in range(64):
        lines = []
        for k in range(17):
            name = "".join(".//" if (k*64+i) & (1 << j) else "./" for j in range(11)) + "bounded.h"
            lines.append(f'#include "{name}"\n')
        roots.append(source(f"bounded{i}.c", "".join(lines) + f"int y{i}=VAL;\n"))
    log = run(*CC, "--stats", "--repeat", "2", "-c", *roots).stderr
    first, repeat = [s for s in log.splitlines() if s.startswith("preprocess ")]
    assert "18 rounds" in first and "0 header hits, 1088 requests" in first, first
    assert "2 rounds" in repeat and "1024 header hits, 64 requests" in repeat, repeat
    print("ok   1,088 literal include spellings with fallback beyond 1,024 cached names")


def computed_include_cache():
    source("once.h", "#pragma once\n#define NUMBER 42\n")
    unit = source("cached.c", '#define HEAD "once.h"\n' + '#include "once.h"\n#include HEAD\n' * 64 + "NUMBER\n")
    result = run(*CC, "--profile", "--repeat", "2", "-E", unit)
    assert result.stdout == "42\n"
    assert re.findall(r"(\d+) rounds? ", result.stderr) == ["2", "1"], result.stderr
    assert "127 header hits, 1 request " in result.stderr and "128 header hits, 0 requests" in result.stderr

    # 88 distinct spellings of one canonical header fill the shared
    # 64 KiB name store. Uncached lookups must still enter the right file.
    source("echo.h", "#define VALUE 17\n")
    roots, checks = [], []
    for i in range(88):
        path = "./" * (350 + i) + "echo.h"
        roots.append(source(f"echo{i}.c", f'#define HEAD <{path}>\n#include HEAD\n'
                            f'int get{i}(void){{return VALUE;}}\n'))
        checks.append(f"get{i}() != 17")
    main = source("echo.c", "".join(f"int get{i}(void);\n" for i in range(len(roots))) +
                  "int main(void){return " + "||".join(checks) + ";}\n")
    result = run(*CC, "-I.", "--profile", "--batch-size", "128", "--repeat", "2",
                 *roots, main, "-o", "echo")
    assert re.findall(r"88 roots, 1 header, (\d+) rounds", result.stderr) == ["4", "3"], result.stderr
    run("./echo")
    print("ok   repeated computed includes in two rounds then one, with correct fallback beyond 64 KiB")


def source_locations():
    # A direct use, a name pasted together and the token at the end of
    # a macro invocation can occupy different physical lines after splicing.
    definitions = r"""#define F(x) __LINE__ x __LINE__
#define L __LINE__
#define JOIN(x,y) x##y
#define STR(x) #x
#define TEXT(x) STR(x)
#if !defined __LINE__ || !defined(__FILE__)
#error missing predefined macros
#endif
#ifndef __FILE__
#error no file
#endif
"""
    lines = [
        "F( \\\n 1 )", "F(1\\\n)", "F(1 \\\n )", "F(\\\n1)", "F(\\\n __LINE__ \\\n   )",
        "F(F(1\\\n)\\\n)", "F(__LINE__ + \\\n __LINE__ \\\n )", "L \\\nL",
        "__LINE__ \\\n __LINE__", "__LI\\\nNE__", "JOIN(__LI,NE__)", "JOIN(__FI,LE__)",
        "TEXT(__LINE__) STR(__LINE__) STR(__FILE__) TEXT(__FILE__)",
        "/* starts\nacross\nlines */ __LINE__", "__FILE__ __LINE__",
    ]
    for sep in ["\n", "\r\n"]:
        text = (definitions + "\n".join(lines) + "\n").replace("\n", sep)
        path = source('loc "quoted"\\name.c', text)
        actual = run(*CC, "--repeat", "2", "-E", path).stdout
        expected = run(*CLANG, "-E", "-P", path).stdout
        assert tokens(actual) == tokens(expected), (actual, expected)

    # Absolute names remove any differences from relative path normalization.
    source("where.h", r"""#pragma once
#define TRACE(x) printf("%s %d %s\n", __FILE__, __LINE__, #x)
static void helper(void) { TRACE(from_header); }
""")
    unit = source("where.c", r"""#include <stdio.h>
#define HEADER "where.h"
#include HEADER
#if __LINE__ != 4
#error incorrect line after nested includes
#endif
int main(void) {
    helper();
    TRACE(from_main);
    return 0;
}
""").resolve()
    run(*CC, "--repeat", "2", unit, "-o", "where")
    run(*CLANG, unit, "-o", "where_ref")
    expected = f"{Path('where.h').resolve()} 3 from_header\n{unit} 9 from_main\n"
    assert run("./where").stdout == run("./where_ref").stdout == expected

    # A plain input with no directives still needs these expansions.
    plain = source("physical.c", "/* first\r\nsecond */\rint line = __LINE__;\n" +
                   "\n" * 9997 + "int last = __LINE__;\nconst char *name=__FILE__;\n")
    harness = source("read_location.c", r"""#include <string.h>
extern int line, last;
extern const char *name;
int main(void) {return line != 3 || last != 10001 || strcmp(name,"physical.c");}
""")
    run(*CC, plain, harness, "-o", "physical")
    run("./physical")
    print("ok   __FILE__ and __LINE__ through shared headers, nested macros, splices and escaped paths")


def preprocessing_errors():
    source("problem.h", "#pragma once\nint broken(){return missing;}\n")
    source("cycle.h", '#include "cycle.h"\n')
    source("computed-cycle.h", "#include CHAIN\n")
    source("end.h", "#endif\n")
    cases = [
        ('#include "problem.h"', "problem.h:2:21: error: unknown variable"),
        ('#include "cycle.h"', "include nesting limit"),
        ('#if 1\n#include "end.h"\n#endif', "end.h:1:2: error: misplaced"),
        ('#include "missing.h"', ":1:10: error: preprocessor could not find"),
        ("#include NAME", "literal header"),
        ("#define __LINE__ 2", "predefined macro"),
        ("#undef __FILE__", "predefined macro"),
        ('#define H "problem.h"\n#include H', "problem.h:2:21: error: unknown variable"),
        ('#define CHAIN "computed-cycle.h"\n#include CHAIN', "include nesting limit"),
        ("#define H <no-such-file.h>\n#include H", ":2:10: error: preprocessor could not find"),
        ("#define H\n#include H", ":2:10: error: expected a literal header"),
        ('#define H ""\n#include H', "literal header"),
        ('#define H "a.h" "b.h"\n#include H', "literal header"),
        ("#define H < >\n#include H", "literal header"),
        ("#define H <a.h> <b.h>\n#include H", "literal header"),
        ("#define H <a.h>\n#include H trailing", "literal header"),
        ("#define BAD nope\nint f(){return BAD;}", ":2:16: error: unknown variable"),
        ("#define ID(x) x\nint f(){return ID(who);}", ":2:19: error: unknown variable"),
        ("#define A 1\nint f(){return A + \\\r\n  wrong;}", ":3:3: error: unknown variable"),
        ("#if 1 / 0\n#endif", "preprocessor expression"),
        ("#if 1ULL << 64\n#endif", "preprocessor expression"),
        ("#if 1 <<= 2\n#endif", "preprocessor expression"),
        ("#if 1 >>= 2\n#endif", "preprocessor expression"),
        ("#if (1, 2)\n#endif", "preprocessor expression"),
        ("#if 0x10000000000000000\n#endif", "preprocessor expression"),
        ("#if 9UU\n#endif", "preprocessor expression"),
        ("#if 1.0\n#endif", "preprocessor expression"),
        ("#define JOIN(a,b) a##b\n#if JOIN(1e+,2)\n#endif", "preprocessor expression"),
        ("#if 0 ? 1 : (1 / 0)\n#endif", "preprocessor expression"),
        ("#if 1 ? (1 << 64) : 0\n#endif", "preprocessor expression"),
        ("#if 0 ? 1\n#endif", "preprocessor expression"),
        ("#if 1 ? 2 : (3 + )\n#endif", "preprocessor expression"),
        ("#if 1 : 2\n#endif", "preprocessor expression"),
        ("#if 0\n#else\n#else\n#endif", "misplaced"),
        ("#ifdef FLAG", "unterminated conditional"),
        ("#error failure", "active #error"),
        ("#define F(a, a) a", "macro parameter"),
        ("#define F(...,a) a", "macro parameter"),
        ("#define F(a...) a", "macro parameter"),
        ("#define F(" + ",".join(f"a{i}" for i in range(64)) + ",...) 0", "macro parameter"),
        ("#define __VA_ARGS__ 0", "requires a variadic macro"),
        ("#define F(__VA_ARGS__) 0", "requires a variadic macro"),
        ("#define F __VA_ARGS__", "requires a variadic macro"),
        ("#define F(x) #__VA_ARGS__", "requires a variadic macro"),
        ("#define F(x,...) 0\n#define F(x,y) 0", "redefinition"),
        ("#define F(x,...) x\nF(1)", "number of macro arguments"),
        ("#define F(...) __VA_ARGS__\nint f(){return F(1,who);}", ":2:20: error: unknown variable"),
        ("#define F(a) #b", "stringification"),
        ("#define F(a) #", "stringification"),
        ("#define F(a) ## a", "each side of ##"),
        ("#define F(a) a ##", "each side of ##"),
        ("#define F(a,b) a ## ## b", "each side of ##"),
        ("#define CAT(a,b) a##b\nCAT(x,+)", ":2:1: error: token paste"),
        ("#define CAT(a,b) a##b\nCAT(/,*)", "single preprocessing token"),
        ("#define CAT(a,b) a##b\nint x(){return CAT(ba,d);}", ":2:16: error: unknown variable"),
        ('#define S(a) #a\nS(' + 'x' * 65534 + ')', "resource limit"),
        ("#define X 3\n#define X 4", "redefinition"),
        ("#define F(x) x\nF(1,2)", "number of macro arguments"),
        ("#define F(x) x\nF(", "unterminated macro call"),
        ("#define C 0\n" + "v " * 131073, "resource limit"),
        ("#define LONG " + "z" * 4096 + "\n" + "LONG\n" * 4097, "exceeds 16 MiB"),
    ]
    obj = source("protected.o", "unchanged")
    for code, message in cases:
        err = run(*CC, "-c", source("problem.c", code), "-o", obj, fails=True).stderr
        assert message in err, (message, err)
        assert obj.read_text() == "unchanged"
    first = source("before.c", "int f(){return who;}")
    last = source("after.c", '#error stop')
    assert 'before.c:1:16' in run(*CC, "-c", first, last, fails=True).stderr
    assert 'overwrite input' in run(*CC, "-E", "-o", first, first, fails=True).stderr
    assert 'invalid macro' in run(*CC, "-Dbad-flag", first, fails=True).stderr
    print(f"ok   {len(cases)} preprocessor errors, physical source maps and output protection")


def memory():
    example = ROOT / "examples/uppercase.c"
    run(*CC, example, "-o", "upper")
    assert run("./upper").stdout == "HELLO, METAL!\n"
    assert run("./upper", "aZ9!").stdout == "AZ9!\n"
    assert run("./upper", "x" * 127).stdout == "X" * 127 + "\n"
    assert "127 bytes" in run("./upper", "x" * 128, fails=True).stdout

    # Test both directions of the native ABI. The last parameter spills
    # from the temporary register set while evaluating the nested call.
    functions = source("memory.c", r"""
#define GREETING "A\0" "B\t\n"
int *select_item(int *, int);
int effect(void);
int ghost(const char *);
int wide(int *, char, int, char *, int *, int, char, int *);
void swap(int *a, int *b) {
    if (a == b) return;
    int old = *a;
    *a = *b;
    *b = old;
}
int *step(int items[], int n) { return n + items; }
char next_char(char c) { return c + 1; }
int change(int a[], char *s) {
    int *p = &a[1];
    int **pp = &p;
    **pp += 5;
    p[-1] = *p - 1;
    *select_item(a, 2) += effect();
    s[0] = next_char(s[0]);
    return wide(p, 255, 5, s, &a[0], -1, 128, select_item(a, 2));
}
int sum(const int *begin, const int *end) {
    int total = 0;
    for (const int *p = begin; p < end; ++p) total += *p;
    return total;
}
int local(int value) {
    int a[6] = {value, 4, 9,};
    int b[] = {2, 1, 3};
    swap(&a[1], &a[2]);
    int *p = a + sizeof a / sizeof a[0];
    p -= 2;
    p[1] = b[2];
    ++p[0];
    (*p)++;
    int x = 7;
    int *r = &x;
    *r *= 3;
    if (&*p != a + 4 || p - a != 4 || a - p != -4 || p <= a) return -1;
    if (!(r && p) || r == 0 || !x) return -2;
    if (sizeof(a - p) != 8 || a - p >= 0 || (a - p) / 2 != -2) return -3;
    if (-1 < sizeof a || (~sizeof(char) >> 63) != 1) return -4;
    if (!((sizeof(int) << 32) / 2) || (sizeof(int) << 32) % 3 != 1) return -5;
    if (*(a + sizeof(int)) != p[0] || (p + (a - p)) != a) return -6;
    int *q = b;
    if (*q++ != 2 || q != b + 1 || b[0] != 2) return -7;
    if ((*q)++ != 1 || *q != 2 || ++*q != 3) return -8;
    if (*--q != 2 || q != b) return -9;
    int index = 0;
    b[index++] += effect();
    if (index != 1 || b[0] != 15) return -10;
    if (sizeof *q++ != 4 || q != b) return -11;
    return sum(a, a + 6) + x + sizeof b;
}
int sized(int *p) {
    return sizeof *p + sizeof p + sizeof(char *) + sizeof(int) + sizeof(char)
         + sizeof GREETING + sizeof ghost("unused") + sizeof sizeof(*p);
}
const char *word(int index) {
    const char *table[] = {"", GREETING, "\101\x42\"\\{}/*//", "last"};
    return table[index];
}
int text(void) {
    char padded[10] = "abc";
    char exact[2] = "de";
    char signed_bytes[] = "\377\x80";
    char c = 255;
    char *p = &c;
    *p += 2;
    return padded[8] + exact[1] + signed_bytes[0] + signed_bytes[1] + c;
}
""")
    harness = source("memory_check.c", r"""
#include <stdio.h>
#include <string.h>
void swap(int *, int *);
int *step(int *, int);
char next_char(char);
int change(int *, char *);
int local(int);
int sized(int *);
const char *word(int);
int text(void);
static int selections;
int *select_item(int *p, int i) { ++selections; return &p[i]; }
int effect(void) { return 13; }
int wide(int *p, char c, int k, char *s, int *q, int j, char d, int *r) {
    return *p + c + k + *s + *q + j + d + *r;
}
int main(void) {
    int a[3] = {1, 3, 4};
    char s[] = "abc";
    int result = change(a, s);
    if (selections != 2 || a[0] != 7 || a[1] != 8 || a[2] != 17 || *s != 'b') return 1;
    if (step(a, 1) != &a[1] || next_char(-8) != -7) return 2;
    swap(a, a + 1);
    if (a[0] != 8 || a[1] != 7) return 3;
    if (memcmp(word(1), "A\0B\t\n", 6) || *word(0) || strcmp(word(3), "last")) return 4;
    if (strcmp(word(2), "AB\"\\{}/*//")) return 5;
    if (local(11) != 62) return 6;
    printf("%d %d %d %d\n", result, local(11), sized(NULL), text());
    return 0;
}
""")
    run(*CC, "-c", functions, "-o", "memory.o")
    relocs = run("otool", "-rv", "memory.o").stdout
    assert relocs.count("PAGE21") == relocs.count("PAGOF12") == 7, relocs
    symbols = run("nm", "-nm", "memory.o").stdout
    assert "(__TEXT,__const)" in symbols and "_ghost" not in symbols, symbols
    run(*CLANG, harness, "memory.o", "-o", "mixed")
    run(*CLANG, harness, functions, "-o", "native")
    assert run("./mixed").stdout == run("./native").stdout

    # Cross chunk and page boundaries, mix local literal symbols with
    # functions from another object, and verify deterministic padding.
    long_text = "z" * 4101
    left = source("strings.c", 'const char *big(){return "' + long_text + '";}\n'
                  'const char *tail(){return "last";}\n')
    right = source("print.c", 'const char *big();const char *tail();int puts(const char *);\n'
                   'int main(){puts("first");puts(big());puts(tail());return 0;}')
    run(*CC, "-c", left, right)
    original = [p.with_suffix(".o").read_bytes() for p in (left, right)]
    run(*CC, "-c", "--repeat", "2", right, left)
    assert original == [p.with_suffix(".o").read_bytes() for p in (left, right)]
    run(*CLANG, "strings.o", "print.o", "-o", "print")
    assert run("./print").stdout == "first\n" + long_text + "\nlast\n"
    print("ok   typed Clang ABI, pointer writes, arrays, sizeof and Mach-O string relocations")


def void_pointers():
    source("views.h", r"""
#include <stddef.h>
typedef void Any;
typedef const Any View;
typedef struct { void *data; View *source; } Buffer;
extern int values[3];
extern Buffer saved;
void *exchange(void **slot, void *next);
const void *choose(int flag, const int *a, void *b);
int *lookup(void *slots[], size_t index);
int verify(void);
""")
    provider = source("views.c", r"""
#include <string.h>
#include "views.h"
#include <stdlib.h>
Buffer saved = {&values[1], values};
static void *table[] = {values, values + 1, NULL};
enum { WIDTH = sizeof(const void *), N = sizeof(void **) };
Any *exchange(Any **slot, Any *next) {
    void *old = *slot;
    *slot = next;
    return old;
}
View *choose(int flag, const int *a, void *b) { return flag ? a : b; }
int *lookup(void **slots, size_t index) { return slots[index]; }
int verify(void) {
    static void *base = &values[0], **first = table;
    const volatile void *other = &values[2];
    if (base >= other || !(base < other) || !(other > base) || other <= base) return 30;
    if (WIDTH != 8 || N != 8 || sizeof table != 24 || sizeof(Buffer) != 16) return 1;
    void **cursor = first;
    int *p = *cursor++;
    ptrdiff_t distance = cursor - first;
    if (distance != 1 || p != base || *cursor != p + 1 || *++cursor != NULL) return 2;
    void *a = &p, **b = &a;
    int **pp = *b;
    if (a != pp || *pp != p || *p != 11 || !(_Bool)a) return 3;
    const int *read = p;
    void *slot = &read;
    const int **back = slot ? &read : slot;
    if (*back != p || slot != back) return 4;
    int *const locked = p;
    const void *addr = &locked;
    int *const *locked_slot = addr;
    if (*locked_slot != p || addr != &locked) return 5;
    // The conditional has type const void * in either order.
    const unsigned char *bytes = a ? read : base;
    const unsigned char *again = !a ? base : read;
    if (bytes != again || base != bytes) return 6;
    Buffer *copy = malloc(sizeof *copy);
    if (!copy) return 7;
    Buffer *result = memcpy(copy, &saved, sizeof *copy);
    const int *start = result->source;
    int *second = result->data;
    int ok = copy == result && start == values && second == start + 1 && *second == 22;
    free(copy);
    return ok ? 0 : 8;
}
""")
    caller = source("use_views.c", r"""
#include <stdlib.h>
#include <string.h>
#include "views.h"
int values[] = {11, 22, 33};
int main(void) {
    int status = verify();
    if (status) return status;
    void *slots[] = {NULL, values};
    if (exchange(&slots[0], saved.data) || lookup(slots, 0) != values + 1) return 9;
    const int *a = choose(0, values, slots[0]), *b = choose(1, values, slots[0]);
    if (*a != 22 || b != saved.source || b != values) return 10;
    int *old = exchange(slots + 1, NULL);
    if (old != values || slots[1] != NULL || 0 != slots[1]) return 11;
    char *text = calloc(5, sizeof *text);
    if (!text) return 12;
    memcpy(text, "abcd", 4);
    size_t length = strlen(text);
    char *longer = realloc(text, length + 2);
    if (!longer) { free(text); return 13; }
    char *moved = memmove(longer + 1, longer, length + 1);
    char *filled = memset(longer, '!', 1);
    int ok = moved == longer + 1 && filled == longer && length == 4 && !memcmp(longer, "!abcd", 6);
    free(longer);
    free(NULL);
    return ok ? 0 : 14;
}
""")
    run(*CC, "--repeat", "2", "-c", provider, caller)
    for a in ("views.o", provider):
        for b in ("use_views.o", caller):
            run(*CLANG, "-O2", a, b, "-o", "views")
            run("./views")
    print("ok   void * conversions, const, pointer tables, relocations and libSystem calls with Clang")


def pointer_casts():
    example = ROOT / "examples/bytes.c"
    run(*CC, example, "-o", "show_bytes")
    assert run("./show_bytes").stdout == "78 56 34 12\n"
    source("casts.h", r"""
typedef unsigned char Byte;
typedef struct Row { unsigned x, y, z; } Row;
typedef void *Address;
extern unsigned words[4];
extern Row rows[3];
extern const Byte *byte, *last;
extern const unsigned *middle, *back, *chosen, *nothing;
extern Row *row;
extern const Byte *text;
unsigned change(const unsigned *p);
int casts(void);
""")
    provider = source("casts.c", r"""
#include "casts.h"
extern int absent;
const Byte *byte = (const Byte *)&words[1] + 1;
const Byte *last = (const Byte *)&words[2] + sizeof(unsigned) - 1;
const unsigned *middle = (const unsigned *)(void *)words + 2;
const unsigned *back = (unsigned *)(Address)(words + 4) - 3;
const unsigned *chosen = (1 ? words : (void *)0) + 3;
const unsigned *nothing = 1 ? (void *)0 : (const unsigned *)&absent;
Row *row = 1 + (Row *)(void *)rows;
const Byte *text = (const Byte *)(Address)"zero" " one" + 5;
enum { ROW_BYTES = sizeof *(Row *)0, PTR_BYTES = sizeof((void *)0) };
static int sizes[] = {sizeof **(unsigned **)0, sizeof *(const Row *)0};
static _Bool flags[] = {(_Bool)(void *)0, !(unsigned *)0, (Byte *)&absent, (void *)0 == 0};
unsigned change(const unsigned *p) {
    // The caller supplies a writable object through a read-only view.
    return ++*(unsigned *)p;
}
static int calls;
static Address next(void) { ++calls; return words; }
int casts(void) {
    static const unsigned *local = (const unsigned *)(void *)&words[2] + -1;
    static const Byte *edge = (const Byte *)(0 ? (void *)0 : &words[2]) + 4;
    if (local != words + 1 || edge != last + 1 || PTR_BYTES != 8 || ROW_BYTES != 12) return 1;
    if (sizes[0] != 4 || sizes[1] != 12 || flags[0] || !flags[1] || !flags[2] || !flags[3]) return 2;
    unsigned *p = (unsigned *)next();
    if (calls != 1 || p != words || sizeof *(unsigned *)next() != 4 || calls != 1) return 3;
    unsigned **pp = (unsigned **)(void *)&p;
    if (*(p ? *pp : (void *)0) != words[0] || **(p ? pp : (void *)0) != *p) return 4;
    if ((0 ? (Address)0U : p)[1] != words[1] || *(1 ? p : (void *)(2 - 2)) != *p) return 5;
    if ((void *)0 != 0 || 0 != (void *)0 || (int *)0 || (const void *)0) return 6;
    // A 32-bit zero can have stale high bits before conversion to a pointer.
    if ((void *)(unsigned)(1ULL << 32) || (Byte *)(int)4294967296UL) return 7;
    if (sizeof((unsigned *)words) != 8 || ((Row *)(Address)rows + 2)->z != 33) return 8;
    if (((const Byte *)&words[1])[1] != *byte || (Byte *)(p + 2) + 3 != last) return 9;
    unsigned *cursor = words;
    if (((const Byte *)cursor++)[0] != 4 || cursor != words + 1) return 10;
    // Deferred zero checks share temporary space with the switch labels.
    switch (calls + ((void *)(sizeof(int) - 4) != 0)) {
        case 0: return 15;
        case 1: {
            void *list[] = {(void *)(8-8), (void *)(0U << 3)}, *end = (void *)(1 ? 0 : 42);
            if (list[0] || list[1] || end) return 16;
            break;
        }
        default: return 17;
    }
    return 0;
}
""")
    caller = source("use_casts.c", r"""
#include "casts.h"
unsigned words[] = {0x01020304, 0x55667788, 0xaabbccdd, 0x11223344};
Row rows[] = {{11, 12, 13}, {21, 22, 23}, {31, 32, 33}};
int main(void) {
    if (*byte != 0x77 || *last != 0xaa || middle != words + 2 || back != words + 1) return 11;
    if (row != rows + 1 || row->y != 22 || chosen != words + 3 || nothing) return 12;
    if (text[0] != 'o' || text[1] != 'n' || text[2] != 'e' || text[3]) return 13;
    int result = casts();
    if (result) return result;
    if (change(&words[3]) != 0x11223345 || *chosen != 0x11223345) return 14;
    return 0;
}
""")
    run(*CC, "--repeat", "2", "-c", provider, caller)
    assert "_absent" not in run("nm", "casts.o").stdout
    for a in ("casts.o", provider):
        for b in ("use_casts.o", caller):
            run(*CLANG, "-O2", a, b, "-o", "casts")
            run("./casts")
    print("ok   pointer casts, null constants, byte offsets, struct strides and mixed Clang objects")


def pointer_cast_addends():
    # With only imports and one initialized array, its section contains
    # exactly the in-place addends of the unsigned arm64 relocations.
    code = "struct Triple { int a,b,c; };\n"
    entries = []
    for i, (kind, stride) in enumerate((("unsigned short", 2), ("unsigned", 4),
                                        ("long", 8), ("struct Triple", 12))):
        code += f"extern {kind} src{i}[8];\n"
        for n in range(8):
            for offset in range(stride):
                entries.append(f"(const unsigned char *)(({kind} *)(void *)src{i} + {n}) + {offset}")
            entries.append(f"(const unsigned char *)(({kind} *)(void *)(src{i} + 8) - {8 - n})")
    unit = source("addends.c", code + "const unsigned char *table[]={\n" + ",\n".join(entries) + "};")
    sections = []
    for compiler, obj in ((CC, "addends.o"), (CLANG, "clang_addends.o")):
        run(*compiler, "-c", unit, "-o", obj)
        data = run("otool", "-s", "__DATA", "__data", obj).stdout
        words = [word for line in data.splitlines()[2:] for word in line.split()[1:]]
        assert sum(map(len, words)) == 16 * len(entries)
        sections.append(words)
    assert sections[0] == sections[1]
    print(f"ok   {len(entries)} pointer cast relocation addends match Clang")


def pointer_cast_boundaries():
    # Reach every tag ID, including the bits once used for operator flags.
    # Each cast must preserve the relocation target and the struct stride.
    code = ""
    plain = ""
    for n in range(128):
        tag = f"struct S{n}"
        decl = f"{tag} {{int v[3];}}; {tag} data{n}[3]; {tag} *next{n}="
        code += decl
        code += " " * ((n - len(code)) % 128)
        code += f"({tag} *)(void *)data{n}+1;\n"
        plain += decl + f"&data{n}[1];\n"
        signature = f"const {tag} *view{n}({tag} *p){{return "
        code += signature + f"(const {tag} *)(void *)p;}}\n"
        plain += signature + "p;}\n"
    run(*CC, "-c", source("explicit.c", code), source("direct.c", plain))
    assert Path("explicit.o").read_bytes() == Path("direct.o").read_bytes()
    print("ok   pointer casts at all 128 chunk offsets and tag IDs match direct object bytes")


def void_boundaries():
    # Replacing a typed intermediate with a void pointer must preserve the
    # machine code. Split the declarators across every lexical chunk offset.
    code = ""
    for n in range(128):
        code += f"const int *view{n}(const int *p){{const "
        code += " " * ((n - len(code)) % 128)
        code += "void *v=p, *const w=v;return w;}\n"
    generic = source("generic.c", code)
    typed = source("typed.c", code.replace("void", "int"))
    run(*CC, "-c", generic, typed)
    assert Path("generic.o").read_bytes() == Path("typed.o").read_bytes()
    print("ok   void * conversions at all 128 chunk offsets match typed pointer object bytes")


def integer_headers():
    includes = """#include <limits.h>
#include <stdint.h>
#include <stdint.h>
#include "limits.h"
"""
    aliases = {}
    values = {}
    for bits, signed in ((8, "signed char"), (16, "short"), (32, "int"), (64, "long long")):
        unsigned = "unsigned char" if bits == 8 else "unsigned " + signed
        for prefix in ("", "_fast", "_least"):
            aliases[f"int{prefix}{bits}_t"] = signed
            aliases[f"uint{prefix}{bits}_t"] = unsigned
            stem = f"INT{prefix.upper()}{bits}"
            values[stem + "_MIN"] = values[stem + "_MAX"] = "int" if bits < 32 else signed
            values["U" + stem + "_MAX"] = "int" if bits < 32 else unsigned
        values[f"INT{bits}_C({2**(bits-1)-1})"] = "int" if bits < 32 else signed
        values[f"UINT{bits}_C({2**bits-1})"] = "int" if bits < 32 else unsigned
    for suffix in ("ptr", "max"):
        aliases[f"int{suffix}_t"] = "long"
        aliases[f"uint{suffix}_t"] = "unsigned long"
    values["INTMAX_C(9223372036854775807)"] = "long"
    values["UINTMAX_C(18446744073709551615)"] = "unsigned long"
    values["CHAR_BIT"] = values["MB_LEN_MAX"] = "int"
    for stem in ("CHAR", "SCHAR", "SHRT", "INT", "SIG_ATOMIC", "WCHAR", "WINT"):
        values[stem + "_MIN"] = values[stem + "_MAX"] = "int"
    for stem in ("LONG", "LLONG", "INTPTR", "INTMAX", "PTRDIFF"):
        values[stem + "_MIN"] = values[stem + "_MAX"] = "long long" if stem == "LLONG" else "long"
    values.update(UCHAR_MAX="int", USHRT_MAX="int", UINT_MAX="unsigned int", ULONG_MAX="unsigned long",
                  ULLONG_MAX="unsigned long long", UINTPTR_MAX="unsigned long", UINTMAX_MAX="unsigned long",
                  SIZE_MAX="unsigned long")
    # Type checks distinguish long from long long even at the same width.
    # Have Clang check the SDK and MetalC's expanded headers independently.
    types = {**aliases, **values}
    probes = source("types.c", includes + "".join(
        f"_Static_assert(__builtin_types_compatible_p(__typeof__({expr}), {t}), \"{expr}\");\n"
        for expr, t in types.items()))
    run(*CC, "-E", probes, "-o", "types_expanded.c")
    run(*CC, "-c", probes, "-o", "types.o")
    run(*CLANG, "-std=c11", "-fsyntax-only", probes, "types_expanded.c")

    # Compile all declarations and initializers with MetalC. The harness
    # uses the SDK's constants, including the full unsigned 64-bit range.
    checks = "".join(f"extern {name} *type{i}; extern {t} *type{i};\n"
                     for i, (name, t) in enumerate(aliases.items()))
    entries = ",\n".join(values)
    unit = source("limits.c", includes + checks + r"""
#if CHAR_BIT != 8 || INT8_MIN != -128 || INT32_MAX != INT_MAX || INT64_MIN != LLONG_MIN
#error signed
#endif
#if UINT64_C(18446744073709551615) != UINTMAX_MAX || UINT32_C(0xffffffff) + 1 != 0x100000000LL
#error unsigned
#endif
uint64_t all_bits(void) { return UINT64_C(0xffffffffffffffff); }
uint32_t wrap(void) { return UINT32_C(4294967295) + 1; }
uintmax_t actual[] = {
""" + entries + "\n};\n")
    harness = source("limits_main.c", includes + r"""
extern uintmax_t actual[];
uint64_t all_bits(void);
uint32_t wrap(void);
static uintmax_t expected[] = {
""" + entries + r"""
};
int main(void) {
    if (all_bits() != UINT64_MAX || wrap()) return 1;
    for (int i=0; i<sizeof expected / sizeof expected[0]; ++i)
        if (actual[i] != expected[i]) return 2+i;
    return 0;
}
""")
    run(*CC, "-c", unit, harness)
    for src in (harness, "limits_main.o"):
        run(*CLANG, "limits.o", src, "-o", "test_limits")
        run("./test_limits")
    Path("custom_numbers").mkdir()
    source("custom_numbers/stdint.h", "typedef short MyType;\n")
    source("custom_numbers/limits.h", "#define CUSTOM 17\n")
    override = source("custom_numbers.c", includes + "MyType n = CUSTOM;\n")
    expanded = run(*CC, "-Icustom_numbers", "-E", override).stdout
    assert "uint64_t" not in expanded and "MyType n = 17" in expanded, expanded
    print(f"ok   {len(aliases)} integer aliases and {len(values)} limits and constants match Apple Clang")


def memory_headers():
    example = ROOT / "examples/sort.c"
    run(*CC, example, "-o", "sort_words")
    for words in ([], ["one"], ["pear", "plum", "apple", "apple"], ["z", "", "hello world", "A"]):
        assert run("./sort_words", *words).stdout.splitlines() == sorted(words)
    unit = source("inc.c", '#include <string.h>\n#include <stdlib.h>\n#include "stddef.h"\n'
                  '#include "string.h"\n#include <stdlib.h>\nvoid *p = NULL;\n')
    expanded = run(*CC, "-E", unit).stdout
    assert expanded.split()[-2:] == ["0L", ";"]
    for declaration in ("typedef unsigned long size_t;", "void *malloc(", "void *memcpy("):
        assert expanded.count(declaration) == 1
    Path("custom_memory").mkdir()
    override = source("custom_memory/stddef.h", "#pragma once\ntypedef unsigned long size_t;\n#define NULL 0\n")
    assert run(*CC, "-E", "-Icustom_memory", unit).stdout.split()[-2:] == ["0", ";"]
    assert "overwrite input" in run(*CC, "-E", "-Icustom_memory", unit, "-o", override, fails=True).stderr
    print("ok   sort example, memory header guards, nested include precedence and input protection")


def storage():
    example = ROOT / "examples/tally"
    run(*CC, example / "main.c", example / "tally.c", "-o", "tally")
    assert run("./tally", "Metal 3!").stdout == "5 letters\n1 digits\n2 other bytes\n8 total\n"
    assert run("./tally", "").stdout == "0 letters\n0 digits\n0 other bytes\n0 total\n"
    assert run("./tally", "a" * 101 + "9" * 20).stdout == "101 letters\n20 digits\n0 other bytes\n121 total\n"

    # A data-only object owns each kind of storage, including references
    # into another section and one provider implemented by the Clang harness.
    data = source("data.c", r"""
extern int shared;
int shared;
int shared = (3 + 4) * 2 - 5;
int shared;
int samples[5] = {3, -7, 0x20,};
const int weights[] = {1 << 2, sizeof(int), 1 || (1 / 0)};
char label[12] = "a\0" "bc";
const char fixed[3] = "xyz";
const char *names[] = {"one", "two", "three" + 2, 0};
int *refs[] = {samples + 1, &shared, 0};
extern int provider;
int *foreign = &provider;
char byte = -1;
""")
    zeros = source("zeros.c", "int reservoir[1048576];\nint untouched = 0;\n")
    use = source("use.c", r"""
extern int missing_but_unused;
extern int shared;
extern int samples[];
extern int provider;
extern char label[];
extern char byte;
extern const int weights[3];
extern const char *names[];
extern int *refs[];
extern int reservoir[];
int *middle = &samples[2];
static int hidden = 100;
int *get_shared(void) { return &shared; }
int bump(void) {
    static int n = -3;
    static int *alias = &n;
    { static int n = 2; *alias += n++; }
    ++hidden;
    ++shared;
    *refs[0] -= 2;
    label[2]++;
    ++byte;
    ++provider;
    reservoir[1048575] += weights[2];
    return n + hidden;
}
int scoped(void) { static int n; return ++n; }
int shadow(int shared) { return ++shared; }
const char *choice(int i) { return names[i]; }
""")
    extra = source("extra.c", "static int hidden=17; int other(){return ++hidden;}")
    harness = source("check_globals.c", r"""
#include <string.h>
int provider = 30;
extern int shared, samples[], *middle, *foreign, *refs[], reservoir[], untouched;
extern const int weights[];
extern char label[], byte;
extern const char fixed[];
int bump(void), scoped(void), other(void), shadow(int);
int *get_shared(void);
const char *choice(int);
int main(void) {
    if (shared != 9 || get_shared() != &shared || middle != samples + 2) return 1;
    if (*middle != 32 || foreign != &provider || refs[1] != &shared || refs[2]) return 2;
    if (memcmp(fixed,"xyz",3) || memcmp(label,"a\0bc",5) || label[11]) return 3;
    if (strcmp(choice(0),"one") || strcmp(choice(1),"two") || strcmp(choice(2),"ree") || choice(3)) return 4;
    if (untouched || reservoir[1048575] || samples[4] || byte != -1) return 5;
    if (weights[0] != 4 || weights[1] != 4 || weights[2] != 1) return 6;
    if (bump() != 100 || scoped() != 1 || other() != 18 || bump() != 104 || scoped() != 2) return 7;
    if (shadow(30) != 31 || shared != 11 || samples[1] != -11 || byte != 1) return 8;
    if (provider != 32 || label[2] != 'd' || reservoir[1048575] != 2) return 9;
    return 0;
}
""")
    files = [data, zeros, use, extra]
    run(*CC, "-c", "--repeat", "2", *files)
    objects = [p.with_suffix(".o") for p in files]
    original = [o.read_bytes() for o in objects]
    assert len(original[1]) < 4096
    run(*CC, "-c", "--batch-size", "1", *reversed(files))
    assert original == [o.read_bytes() for o in objects]
    names = run("nm", "-nm", *objects).stdout
    for expected in ("(__DATA,__bss)", "(__DATA,__data)", "(__TEXT,__const)", "non-external _hidden"):
        assert expected in names, names
    assert "missing_but_unused" not in names
    relocs = run("otool", "-rv", *objects).stdout
    assert "GOTLDP" in relocs and "UNSIGND" in relocs and "PAGE21" in relocs, relocs
    # Swap the compiler of the data provider and its consumer independently.
    for providers in [objects, [data, zeros, *objects[2:]], [*objects[:2], use, extra], files]:
        run(*CLANG, "-fno-common", harness, *providers, "-o", "globals")
        run("./globals")
    # A block static belongs to the chunk containing its keyword. Place
    # that keyword at every possible byte offset, including a chunk start.
    aligned = "int same=999;\n"
    checks = []
    for n in range(128):
        aligned += f"int slot{n}(){{char buf[7];"
        aligned += " " * ((n - len(aligned)) % 128)
        aligned += f"static int same={n};static int *p=&same;static int bytes=sizeof buf;"
        aligned += "return (*p)++ + bytes;}\n"
        checks.append(f"if(slot{n}()!={n+7} || slot{n}()!={n+8})return 1;")
    aligned += "int main(){" + "".join(checks) + "return same!=999;}"
    run(*CC, source("static_align.c", aligned), "-o", "static_align")
    run("./static_align")
    print("ok   static lifetime, shared data, zero fill, pointer relocations and mixed Clang objects")


def records():
    run(*CC, ROOT / "examples/inventory.c", "-o", "inventory")
    assert run("./inventory").stdout == "Reorder\nmarkers\npaper\n"
    source("records.h", r"""
struct Node;
struct Triple { char a, b, c; };
struct Point { char mark; int x; char tail; };
struct Node {
    char name[5];
    struct Node *next;
    struct Point points[2];
    int *ref;
    int bins[3];
    char flag;
};
struct Link { const char *label; const struct Node *node; };
extern struct Node nodes[3];
extern int counter;
""")
    data = source("records.c", r"""
#include "records.h"
struct Node nodes[3] = {
    {"a\0b", &nodes[1], {{-1,11,3},{4,19,5}}, &counter, {2,7}, 'a'},
    {"be" "tas", nodes + 2, {{3,17,5}}, 0, {9}, 'b'},
};
const struct Link links[] = {{"start", nodes}, {"end", &nodes[2]}};
const struct Point origin = {1, 31, -5};
struct Node empty[5] = {0};
int *xptr = &nodes[1].points[0].x;
int *bin = nodes[0].bins + 1;
int sizes[] = {sizeof(struct Point), sizeof nodes, sizeof(nodes[0].points), sizeof origin.x};
""")
    use = source("visit.c", r"""
#include "records.h"
extern const struct Point origin;
int inspect(struct Node *, struct Point *, int *, char *);
struct Node *choose(struct Node *p);
int change(struct Node items[], int i) {
    struct Node *p = &items[i];
    p->points[0].x += choose(p)->points[1].x;
    (*p).bins[2] = ++*p->ref;
    p->next->flag++;
    return inspect(p, &p->points[1], &p->bins[2], &(*p).flag);
}
int local(struct Node *out, int seed) {
    struct Node tmp = {"one", 0, {{1,seed,2}}, &counter, {4}};
    struct Node list[] = {tmp, {"two", &tmp, {{3,4,5}}, 0, {9,10}}};
    static int bytes = sizeof(list[0].name) + sizeof(tmp.points) + sizeof(out->flag);
    if (bytes != 30) return 5;
    struct Node saved = list[1];
    *out = saved;
    out->next = 0;
    tmp.points[1] = origin;
    if (sizeof list != 2 * sizeof *out || sizeof tmp.name != 5 || tmp.name[4]) return 1;
    if (list[0].points[1].x || saved.next->points[1].x != 31) return 2;
    if (list[0].points[0].x != seed || tmp.bins[2] || list[0].flag) return 3;
    if (sizeof choose(out)->points != 2*sizeof(struct Point)) return 4;
    return 0;
}
int step(struct Point *p) {
    struct Point *q = p + 3;
    if ((q - p) != 3 || (p - q) != -3 || q[-1].x != 33 || (q-2)->x != 22) return 1;
    if ((--q)->x != 33 || (q++)->x != 33 || q != 3 + p) return 2;
    q -= 2;
    if ((q + sizeof(char))->x != 33 || (q - sizeof(char))->x != 11) return 3;
    if ((q++)->x != 22 || q->x != 33) return 4;
    struct Triple t[3] = {{1,2,3},{4,5,6}};
    struct Triple *r = t + 1;
    if ((r++)->b != 5 || r-t != 2 || r->c || (r-2)->a != 1) return 5;
    return 0;
}
int remember(void) {
    static struct Node state = {"x", 0, {{1,7}}, &counter};
    static int *value = &state.points[0].x;
    return ++*value;
}
struct Large { char pad[5001]; int value; };
struct Large big[3];
int large(void) {
    struct Large *p = big;
    (++p)->value = 57;
    p++;
    p[-1].value++;
    if (p - big != 2 || (--p)->value != 58) return 0;
    return sizeof big[0];
}
""")
    # An unrelated translation unit reuses the tag with a different size.
    other = source("other.c", "struct Node {char q[3];}; int other_size(){return sizeof(struct Node);}")
    harness = source("check_records.c", r"""
#include <stddef.h>
#include <stdint.h>
#include <string.h>
#include "records.h"
extern const struct Link links[];
extern struct Node empty[5];
extern int *xptr, *bin, sizes[];
int counter = 41;
int calls;
int change(struct Node *, int), local(struct Node *, int), step(struct Point *);
int remember(void), large(void), other_size(void);
struct Node *choose(struct Node *p) { ++calls; return p; }
int inspect(struct Node *p, struct Point *point, int *bin, char *flag) {
    if ((uintptr_t)p % _Alignof(struct Node)) return 1;
    if ((char *)point - (char *)p != offsetof(struct Node,points[1])) return 2;
    if ((char *)bin - (char *)p != offsetof(struct Node,bins[2])) return 3;
    if (flag - (char *)p != offsetof(struct Node,flag)) return 4;
    return 0;
}
int main(void) {
    if (sizes[0] != sizeof(struct Point) || sizes[1] != sizeof nodes ||
        sizes[2] != sizeof nodes[0].points || sizes[3] != sizeof(int)) return 1;
    if (nodes[0].next != nodes+1 || nodes[1].next != nodes+2 || nodes[2].next) return 2;
    if (memcmp(nodes[0].name,"a\0b\0",5) || memcmp(nodes[1].name,"betas",5)) return 3;
    if (xptr != &nodes[1].points[0].x || *xptr != 17 || bin != &nodes[0].bins[1]) return 4;
    if (links[1].node != nodes+2 || strcmp(links[0].label,"start") || strcmp(links[1].label,"end")) return 5;
    if (empty[4].bins[1] || nodes[1].points[1].tail || nodes[0].points[0].mark != -1) return 6;
    if (change(nodes,0) || nodes[0].points[0].x != 30 || nodes[1].flag != 'c') return 7;
    if (counter != 42 || nodes[0].bins[2] != 42 || calls != 1) return 8;
    struct Node out;
    if (local(&out,29) || calls != 1 || strcmp(out.name,"two") || out.bins[1] != 10 || out.next) return 9;
    struct Point points[4] = {{1,11},{2,22},{3,33},{4,44}};
    if (step(points) || remember() != 8 || remember() != 9 || other_size() != 3) return 10;
    if (large() != 5008) return 11;
    return 0;
}
""")
    files = [data, use, other]
    run(*CC, "-c", "--repeat", "2", *files)
    objects = [p.with_suffix(".o") for p in files]
    original = [o.read_bytes() for o in objects]
    run(*CC, "-c", "--batch-size", "1", *reversed(files))
    assert original == [o.read_bytes() for o in objects]
    for providers in [objects, [data, *objects[1:]], [objects[0], use, other], files]:
        run(*CLANG, harness, *providers, "-o", "record_check")
        run("./record_check")
    print("ok   struct layouts, nested initializers, member addresses, copies and Clang interoperability")


def bitfields():
    unit = source("packed.c", r"""
#include <stdio.h>
enum { LEN=5 };
struct S { char head; unsigned x:3; int y:LEN; unsigned z:10; int :0; short tail; };
typedef struct { unsigned a:1,b:3; int c:4; int d:5; _Bool e:1; } Tiny;
struct Wide { unsigned long lo:3; long hi:61; char other; unsigned long all:64; };
struct S glob={.head=9,.x=1,.y=-7,.z=777,.tail=-123,.x=6};
Tiny tiny={.a=1,.c=-8,.b=7,.e=1,.d=-9};
struct Wide big={3,-111111111111111L,55,0xcdef123456789abcUL};
void show(struct S a,Tiny b,struct Wide c){
    printf("%lu %lu %lu %d %d %d %d %d\n",sizeof a,sizeof b,sizeof c,a.head,a.x,a.y,a.z,a.tail);
    printf("%d %d %d %d %d %d %ld %d %lx\n",b.a,b.b,b.c,b.d,b.e,c.lo,c.hi,c.other,c.all);
}
int main(void){
    struct S s={9,6,-7,777,-123};
    Tiny t={.b=7,.d=-9,.c=-8,.e=1,.a=1};
    struct Wide w={.all=0xcdef123456789abcUL,.hi=-111111111111111L,.other=55,.lo=3};
    show(glob,tiny,big);show(s,t,w);
    int val=++s.x;
    int n=s.y++;
    int v=(s.z+=567);
    int m=(s.y=19);
    int q=t.e--;
    int z=++t.a;
    w.hi-=789;
    w.all+=777;
    printf("%d %d %d %d %d %d\n",val,n,v,m,q,z);
    show(s,t,w);
    unsigned counter=0;
    Tiny a[3]={{1,4,-6,2,1},{.a=1},{.c=-1}};
    int r=a[counter++].c+=7;
    int x=a[counter++].b++;
    int y=(a[counter].c=14);
    printf("%u %d %d %d %d %d %d %d\n",counter,r,x,y,a[0].c,a[1].b,a[2].c,(t.b-12)<0);
    return 0;
}
""")
    run(*CC, "--repeat", "2", unit, "-o", "packed")
    run(*CLANG, "-O2", unit, "-o", "packed_ref")
    assert run("./packed").stdout == run("./packed_ref").stdout
    print("ok   signed and unsigned bit-field updates, promotions, truncation and single evaluation")


def bitfield_layouts():
    # Mix unit sizes, unnamed gaps and zero-width separators. A Clang
    # caller independently checks the fields of MetalC's static objects
    # and returned records, and supplies its own records for reading.
    rng = random.Random(20261230)
    kinds = [("signed char",8), ("unsigned char",8), ("short",16),
             ("unsigned short",16), ("int",32), ("unsigned",32),
             ("long",64), ("unsigned long",64), ("_Bool",1)]
    for group in range(6):
        header, unit, driver = "", '#include "fields.h"\n', '#include "fields.h"\n#include <stdio.h>\n'
        checks = []
        for j in range(64):
            n = group*64+j
            if group >= 4:
                header += f"#pragma pack({[1, 2, 4, 8, 16][j % 5]})\n"
            prefix = "__attribute__((packed)) " if group == 2 else ""
            suffix = " __attribute__((__packed__))" if group == 3 else ""
            header += f"struct {prefix}B{n} {{ char lead;\n"
            header += " " * ((n - len(header)) % 128)
            names = ["lead"]
            for k in range(9):
                t, limit = rng.choice(kinds)
                if k == 0:
                    t, limit = ("long" if group % 2 else "unsigned long"), 64
                    width = j+1
                else:
                    width = rng.randint(1, limit)
                if k in (2, 5):
                    pad, size = rng.choice(kinds[:-1])
                    header += f"{pad} :{rng.choice((0,rng.randrange(1,size+1)))};\n"
                if k == 4:
                    header += "short middle;\n"
                    names.append("middle")
                header += f"{t} f{k}:{width};\n"
                names.append(f"f{k}")
            names.append("tail")
            header += f"char tail; }}{suffix};\nextern struct B{n} stored{n};\n"
            header += f"struct B{n} make{n}(unsigned long);\nunsigned long read{n}(struct B{n});\n"
            header += f"void change{n}(volatile struct B{n} *, unsigned long);\n"
            fields = names[:]
            rng.shuffle(fields)
            values = [f".{field}=0x{rng.getrandbits(64):x}UL" for field in fields[:-2]]
            values.append(f".{fields[0]}=7")
            init = "{" + ",".join(values) + "}"
            unit += f"struct B{n} stored{n}={init};\n"
            unit += f"struct B{n} make{n}(unsigned long x){{struct B{n} t={init};"
            for field in fields[:6]:
                unit += f"t.{field}=(x>>{rng.randrange(32)})+{rng.randrange(100)};"
            unit += "return t;}\n"
            unit += f"void change{n}(volatile struct B{n} *p, unsigned long x){{"
            for field in fields[4:]:
                unit += f"p->{field}^=x>>{rng.randrange(32)};"
            unit += "}\n"
            body = "unsigned long h=sizeof t;"
            for name in names:
                body += f"h=h*33+(unsigned long)t.{name};"
            body += "return h;}\n"
            unit += f"unsigned long read{n}(struct B{n} t){{" + body
            driver += f"static unsigned long hash{n}(struct B{n} t){{" + body
            driver += f"void verify{n}(void){{struct B{n} a={init}, b=make{n}(0xf31387182fc0e114UL);"
            driver += f'printf("%lu %lu %lu %lu ",read{n}(a),hash{n}(stored{n}),read{n}(b),hash{n}(b));'
            driver += f"change{n}(&a,0x2307abcd345987abUL);"
            driver += f'printf("%lu %lu\\n",hash{n}(a),read{n}(a));}}\n'
            checks.append(f"verify{n}();")
        if group >= 4:
            header += "#pragma pack()\n"
        source("fields.h", header)
        values = source("fields.c", unit)
        main = source("field_driver.c", driver+"int main(void){"+"".join(checks)+"return 0;}\n")
        run(*CC, "-c", values, main)
        run(*CLANG, values, main, "-o", "fields_ref")
        expected = run("./fields_ref").stdout.splitlines()
        for a, b in [("fields.o", main), (values, "field_driver.o"), ("fields.o", "field_driver.o")]:
            run(*CLANG, a, b, "-o", "fields")
            result = run("./fields").stdout.splitlines()
            assert len(result) == len(expected) == 64
            for i, pair in enumerate(zip(result, expected)):
                assert pair[0] == pair[1], (64*group+i, a, b, pair)
    print("ok   384 natural, packed and pragma-controlled bit-field records, widths 1–64, mixed Clang calls")


def crossing_fields():
    # All 28 ways for a field of up to 64 bits to occupy nine bytes.
    # Put each object at both ends of a page with inaccessible neighbors.
    header, body, checks = [], [], []
    for signed in (False, True):
        for low in range(1, 8):
            for width in range(65-low, 65):
                n = len(header)
                typ = "long" if signed else "unsigned long"
                name = f"struct Wide{n}"
                high = 72 - low - width
                value = "-0x12345678abcdefL" if signed else hex((1 << width) - 37) + "UL"
                init = "{.h=%d,.v=%s,.l=%d}" % ((1 << high) - 1, value, (1 << low) - 1)
                header.append(f"""
struct __attribute__((packed)) Wide{n} {{ unsigned l:{low}; {typ} v:{width}; unsigned h:{high}; }};
extern {name} global{n};
{name} local{n}(void);
unsigned long mutate{n}(volatile {name} *, {typ});
""")
                body.append(f"""
{name} global{n} = {init};
{name} local{n}(void) {{ {name} t = {init}; return t; }}
unsigned long mutate{n}(volatile {name} *p, {typ} value) {{
    unsigned long x=p->v++;
    unsigned long y=--p->v;
    unsigned long z=(p->v=value);
    p->v ^= 0x334455;
    return x*3+y*5+z*7+(unsigned long)p->v;
}}
""")
                checks.append(f"""
    {{
        {name} original={init}, copy=local{n}();
        assert(sizeof(original)==9 && !memcmp(&original,&global{n},9) && !memcmp(&original,&copy,9));
        {name} *p=({name}*)bytes;
        memcpy(p,&original,9);
        unsigned long x=copy.v++;
        unsigned long y=--copy.v;
        {typ} v=({typ})0xfdd0db9ee011d293UL;
        unsigned long z=(copy.v=v);
        copy.v ^= 0x334455;
        unsigned long actual=mutate{n}(p,v);
        assert(actual==x*3+y*5+z*7+(unsigned long)copy.v);
        assert(!memcmp(p,&copy,9));
    }}
""")
    source("crossing.h", "".join(header))
    unit = source("crossing.c", '#include "crossing.h"\n' + "".join(body))
    driver = source("guard.c", r"""
#include <assert.h>
#include <string.h>
#include <sys/mman.h>
#include <unistd.h>
#include "crossing.h"
static void check(unsigned char *bytes) {
""" + "".join(checks) + r"""
}
int main(void) {
    size_t n=sysconf(_SC_PAGESIZE);
    unsigned char *p=mmap(0,3*n,PROT_NONE,MAP_ANON|MAP_PRIVATE,-1,0);
    assert(p!=MAP_FAILED && mprotect(p+n,n,PROT_READ|PROT_WRITE)==0);
    check(p+n);
    check(p+2*n-9);
    return munmap(p,3*n);
}
""")
    run(*CLANG, "-D_DARWIN_C_SOURCE", "-c", driver)
    for flags in (["-O0"], ["-O1", "-g"]):
        run(*CC, *flags, "-c", unit)
        run(*CLANG, "guard.o", "crossing.o", "-o", "guard")
        run("./guard")
    print("ok   56 signed and unsigned nine-byte bit-fields at both boundaries of a guarded page")


def packed_records():
    source("packed.h", r"""
#include <stddef.h>
#define P __attribute__((__packed__))
#define A(n) __attribute__((aligned(n)))
struct Part { char id; int value; };
struct Wire;
typedef struct P Wire {
    char tag;
    long total;
    struct Part nested;
    double measure;
    unsigned short words[3];
    char end;
} Wire;
typedef union { int x; unsigned char bytes[5]; } P Bytes;
typedef struct { float one, two, three; } P Triple;
struct Members { char tag; int a P; long b P A(2); double c; };
struct P A(8) Tight { char c; int i; short n; };
struct Bits { char x; unsigned a:5; unsigned long b:64 P; unsigned c:3; unsigned :0; char t; };
struct P Anonymous { char c; union P { struct P { char type; int data; }; long bits; }; };
struct P Tail { char n; unsigned short sizes[]; };
struct P Node { char tag; int *ptr; };
struct P Locked { char c; _Alignas(8) _Atomic(int) ready; };
extern int counter;
extern Wire global;
extern struct Node link;
extern struct Bits stored;
extern struct Anonymous named;
Wire update(Wire, Bytes, Triple);
Triple add(Triple, Triple);
long run(int,int,int,int,int,int,int,int,char,Bytes,struct Tight,Wire,long);
_Static_assert(sizeof(Wire)==32 && _Alignof(Wire)==1, "wire layout");
_Static_assert(offsetof(Wire,nested.value)==13 && offsetof(Wire,measure)==17, "nested");
_Static_assert(sizeof(Bytes)==5 && _Alignof(Bytes)==1, "union");
_Static_assert(sizeof(Triple)==12 && _Alignof(Triple)==1, "hfa");
_Static_assert(offsetof(struct Members,a)==1 && offsetof(struct Members,b)==6, "member layout");
_Static_assert(sizeof(struct Members)==24 && _Alignof(struct Members)==8, "remaining alignment");
_Static_assert(sizeof(struct Tight)==8 && _Alignof(struct Tight)==8 && offsetof(struct Tight,i)==1,"combined");
_Static_assert(sizeof(struct Anonymous)==9 && offsetof(struct Anonymous,data)==2, "anonymous");
_Static_assert(sizeof(struct Tail)==1 && offsetof(struct Tail,sizes)==1, "flexible");
_Static_assert(sizeof(struct Locked)==16 && offsetof(struct Locked,ready)==8, "aligned atomic");
""")
    impl = source("wire.c", r"""
#include "packed.h"
int counter=54;
Wire global={9,823,{'x',-31},2.75,{71,32,11},10};
struct Node link={9,&counter};
struct Anonymous named={.c=1,.type=8,.data=401};
struct Bits stored={34,19,0xaef121451c873245UL,3,11};
Wire update(Wire w, Bytes b, Triple t){
    w.tag+=b.bytes[4];
    w.total+=w.nested.value;
    w.nested.value=(int)(w.measure+t.one);
    w.measure+=t.two;
    w.words[2]+=2;
    ++*link.ptr;
    return w;
}
Triple add(Triple x, Triple y) {
    Triple t={x.one+y.one,x.two+y.two,x.three+y.three};
    return t;
}
long run(int a,int b,int c,int d,int e,int f,int g,int h,char i,Bytes j,struct Tight k,Wire w,long end){
    return a+b+c+d+e+f+g+h+i+j.bytes[4]*7+k.i*11+w.total+end;
}
""")
    main = source("wire_main.c", r"""
#include "packed.h"
#include <assert.h>
int main(void){
    Bytes b={.bytes={1,2,3,4,5}};
    Triple t={1.5,1.25,4}, r=add(t,t);
    Wire w=update(global,b,t);
    struct Tight k={1,3,2};
    assert(w.tag==14 && w.total==792 && w.measure==4 && w.words[2]==13 && w.end==10);
    assert(w.nested.value==4 && global.nested.value==-31 && global.measure==2.75);
    assert(counter==55 && link.tag==9 && link.ptr==&counter);
    assert(named.c==1 && named.type==8 && named.data==401 && named.bits==0x19108);
    assert(stored.x==34 && stored.a==19 && stored.b==0xaef121451c873245UL && stored.c==3 && stored.t==11);
    assert(r.one==3 && r.two==2.5 && r.three==8);
    assert(run(1,2,3,4,5,6,7,8,9,b,k,w,19)==924);
    return 0;
}
""")
    for cc in (CC+["-O0"], CC+["-O1", "-g"]):
        run(*cc, "-c", impl, main)
        for left, right in (("wire.o", main), (impl, "wire_main.o"), ("wire.o", "wire_main.o")):
            run(*CLANG, left, right, "-Wl,-no_fixup_chains", "-o", "wire")
            run("./wire")
    # ld requires naturally aligned sites for chained pointers. The driver
    # knows which source files produced an unaligned relocation even when
    # a later batch contains only normally aligned objects.
    run(*CC, "--batch-size", "1", impl, main, "-o", "wire")
    run("./wire")
    run(*CC, "-Wl,-no_fixup_chains", "wire.o", "wire_main.o", "-o", "wire")
    run("./wire")
    run(*CC, "-Wl,-no_fixup_chains", "-c", main, fails=True)
    offsets = source("strides.c", """
struct __attribute__((packed)) Link { int id; int *ptr; };
static int a=66, b=13;
static struct Link entries[2]={{2,&a},{4,&b}};
int main(void){ return *entries[0].ptr-entries[0].id + *entries[1].ptr-entries[1].id != 73; }
""")
    run(*CC, offsets, "-o", "strides")
    run("./strides")
    for text in ("int x P;", "struct P Missing;", "struct P X { char pad; _Atomic(int) a; };",
                 "struct Inner{_Atomic(long) n;};struct P X{char p;struct Inner sub;};",
                 "struct X{int a __attribute__((packed(1)));};",
                 "struct P X{char c; _Alignas(2) int v;};"):
        unit = source("bad-pack.c", "#define P __attribute__((packed))\n"+text)
        run(*CC, "-c", unit, fails=True)
    print("ok   packed members, nested structs, arrays, relocations, stack arguments and HFA results")


def packing_state():
    # Pragma state survives a prefix cloned to another unit. Each file
    # then pops and pushes independently, even after output growth.
    source("shared-pack.h", r"""
#pragma pack(push, 2)
#if 0
#pragma pack(8)
#endif
#define PACK_OP(x) _Pragma(#x)
typedef struct { char c; int n; } Pair;
#pragma pack(push)
#pragma pack(1)
struct Shared { char c; long n; };
""")
    a = source("pack-a.c", r"""
#include "shared-pack.h"
#include <stddef.h>
_Static_assert(sizeof(Pair)==6 && _Alignof(Pair)==2, "pair");
_Static_assert(sizeof(struct Shared)==9, "shared");
PACK_OP(pack(pop))
struct Restored { char c; int n; };
_Static_assert(offsetof(struct Restored, n)==2, "first pop");
#pragma pack(push, 4)
struct Four { char c; long n; };
_Static_assert(sizeof(struct Four)==12 && _Alignof(struct Four)==4, "new top");
#pragma pack(pop)
#pragma pack(pop)
struct Normal { char c; long n; };
_Static_assert(sizeof(struct Normal)==16, "second pop");
int second(void);
int main(void){
    _Pragma("pack(push, 1)")
    struct Local { char c; int value; } item={'a',11};
    _Pragma("pack(pop)")
    return second()!=1 || sizeof(item)!=5 || item.value!=11;
}
""")
    b = source("pack-b.c", r"""
#include "shared-pack.h"
struct One { char lead; double d; };
#pragma pack()
struct Natural { char lead; double d; };
#pragma pack(pop)
struct Again { char lead; double d; };
_Pragma("pack(pop)")
int second(void) {
    return sizeof(struct One)==9 && sizeof(struct Natural)==16 && sizeof(struct Again)==10;
}
""")
    run(*CLANG, a, b, "-o", "ref-state")
    run("./ref-state")
    for flags in ([], ["--no-share-headers"]):
        stats = run(*CC, *flags, "--stats", "--repeat", "2", a, b, "-o", "pack-state").stderr
        assert ("1 header copy" in stats) == (not flags), stats
        run("./pack-state")
    expanded = []
    for unit in (a,b):
        out = run(*CC, "-E", unit).stdout
        expanded.append(source("expanded-" + str(unit), out))
    for compiler in (CC, CLANG):
        run(*compiler, *expanded, "-o", "pack-state")
        run("./pack-state")
    # Force one or more output resizes in a file of generated markers.
    source("directives.h", ("#pragma pack(push, 1)\n_Pragma(\"pack(pop)\")\n" * 1024))
    grow = source("grow-pack.c", '#include "directives.h"\nint done;')
    result = run(*CC, "--stats", "-E", grow)
    assert result.stdout.count('_Pragma("pack(1)")')==1024
    assert result.stdout.count('_Pragma("pack(0)")')==1024
    assert re.search(r"[1-9]\d* output resumes, 0 root replays", result.stderr), result.stderr
    too_deep = source("limit-pack.c", "#pragma pack(push)\n"*65+"int x;")
    run(*CC, "-E", too_deep, fails=True)
    for pragma in ("pack(3)", "pack(32)", "pack(push,)", "pack(pop)", "pack(1) extra"):
        unit = source("invalid-pack.c", "#pragma " + pragma + "\nint x;")
        run(*CC, "-c", unit, fails=True)
    print("ok   pragma pack across shared headers, state restoration and preprocessed source")


def record_layouts():
    # Embed each tag after a byte so the offset of row[0] exposes alignment.
    # Two batches reach the per-unit cap of 128 tags, with different layouts.
    orders = list(permutations(("char c;", "int x;", "int *p;", "char a[3];")))
    files, declarations, checks = [], [], []
    for start in (0, 64):
        body = ""
        for n in range(start, start + 64):
            tag = f"struct R{n}"
            wrapper = f"struct W{n}"
            spec = (f"{tag} {{" + "".join(orders[n % len(orders)]) + "};"
                    f"{wrapper} {{char lead; {tag} row[2];}};\n")
            prototype = f"int match{n}({wrapper} *v,int size,char *c,int *x,int **p,char *a)"
            declarations.append(spec + prototype + ";")
            body += " " * ((n - len(body)) % 128)
            body += spec + prototype + "{return sizeof(*v)==size && &v"
            body += " " * ((n - len(body)) % 128)
            body += "->row[1].c==c && &v->row[1].x==x && &v->row[1].p==p && v->row[1].a==a;}\n"
            checks.append(f"{{{wrapper} v; {tag} *r=&v.row[1];"
                          f"if(!match{n}(&v,sizeof v,&r->c,&r->x,&r->p,r->a))return {n+1};}}")
        files.append(source(f"layout{start}.c", body))
    harness = source("offsets.c", "\n".join(declarations + ["int main(void){"] + checks + ["return 0;}"]))
    run(*CC, "-c", *files)
    run(*CLANG, harness, *(path.with_suffix(".o") for path in files), "-o", "offsets")
    run("./offsets")
    print("ok   128 struct layouts across chunk offsets and all 24 field orders match Clang")


def flexible_arrays():
    source("packet.h", r"""#include <stddef.h>
struct Packet { unsigned long tag; unsigned char marker; unsigned short data[]; };
struct Matrix { int n; double a[][3]; };
struct Floats { float first; float more[]; };
struct Blob { unsigned long id[3]; char text[]; };
union Value { struct Packet p; struct Floats f; long align; };
struct Packet edit(struct Packet);
struct Floats inc(struct Floats, float);
struct Blob shift(struct Blob);
double total(const struct Matrix *);
int fill(struct Packet *, int);
""")
    lib = source("packet.c", r"""#include "packet.h"
struct Packet edit(struct Packet p) { ++p.tag; p.marker+=4; return p; }
struct Floats inc(struct Floats p, float step) { p.first+=step; return p; }
struct Blob shift(struct Blob b) { b.id[1]+=b.id[2]; return b; }
double total(const struct Matrix *m) {
    double sum=0;
    for (int i=0;i<m->n;i++) sum+=m->a[i][1]+m->a[i][2];
    return sum;
}
int fill(struct Packet *p, int n) {
    unsigned short (*v)[]=&p->data;
    for (int i=0;i<n;i++) (*v)[i]=p->marker+i*5;
    return (char *)&(*v)[n-1]-(char *)p;
}
""")
    caller = source("packet-main.c", r"""#include "packet.h"
#include <stdio.h>
#include <stdlib.h>
static struct Packet initial={.tag=37,.marker=5};
static union Value u={.p={40,3}};
int main(void) {
    struct Packet *p=malloc(sizeof(*p)+19*sizeof(p->data[0]));
    struct Matrix *m=malloc(sizeof(*m)+5*sizeof(m->a[0]));
    if (!p || !m) return 1;
    *p=initial;
    if (fill(p,19)!=offsetof(struct Packet,data[18]) || p->data[18]!=95) return 2;
    struct Packet v=edit(*p);
    if (v.tag!=38 || v.marker!=9 || p->marker!=5 || u.p.tag!=40) return 3;
    struct Floats f={0.75f};
    if (inc(f,0.5f).first!=1.25f) return 4;
    struct Blob b={{7,8,9}};
    if (shift(b).id[1]!=17 || b.id[1]!=8) return 5;
    m->n=5;
    for (int i=0;i<m->n;i++) for (int j=0;j<3;j++) m->a[i][j]=i*3+j;
    if (total(m)!=75) return 6;
    printf("%zu %zu %zu %zu %zu %zu %zu %zu %zu %zu\n",
        sizeof(*p),offsetof(struct Packet,data),sizeof(p->data[0]),sizeof(*m),sizeof(m->a[0]),
        offsetof(struct Matrix,a[2][1]),_Alignof(struct Matrix),sizeof(f),sizeof(b),sizeof(u));
    free(p); free(m);
    return 0;
}
""")
    for name, cc in (("native", CLANG), ("plain", [*CC, "-O0"]), ("opt", CC)):
        for unit in (caller, lib):
            run(*cc, "-c", unit, "-o", f"{name}-{unit.stem}.o")
    expected = None
    for client in ("native", "plain", "opt"):
        for library in ("native", "plain", "opt"):
            run(*CLANG, f"{client}-packet-main.o", f"{library}-packet.o", "-o", "packet")
            result = run("./packet").stdout
            if expected is None:
                expected = result
            assert result == expected
    print("ok   flexible arrays, trailing padding, row strides, union layout and Clang aggregate ABI")


def record_abi():
    # Exercise every partial register width and both sides of the 16-byte
    # boundary. Larger inputs also force stack adjustments beyond 12 bits.
    sizes = [*range(1, 18), 24, 31, 4097, 65535, 65536, 131079]
    shared, functions, oracle, checks = [], [], [], []
    for n in sizes:
        tag = f"struct Bytes{n}"
        shared.append(f"""
{tag} {{ char a[{n}]; }};
{tag} read{n}(const {tag} *p);
{tag} edit{n}({tag} t, int delta);
{tag} forward{n}(const {tag} *p);
{tag} external{n}({tag} t, int delta);
""")
        functions.append(f"""
{tag} read{n}(const {tag} *p) {{ return *p; }}
{tag} edit{n}({tag} t, int delta) {{
    t.a[0] += delta;
    t.a[{n-1}] -= 2;
    return t;
}}
{tag} forward{n}(const {tag} *p) {{ return external{n}(*p, 7); }}
""")
        oracle.append(f"""
{tag} external{n}({tag} t, int delta) {{
    t.a[0] += delta;
    t.a[{n-1}] -= 2;
    return t;
}}
""")
        checks.append(f"""
    {{
        const {tag} *p = (const {tag} *)(end - {n});
        {tag} a = read{n}(p);
        if (memcmp(&a, p, {n})) return 1;
        {tag} expected = external{n}(a, 7);
        {tag} edited = edit{n}(a, 7);
        if (memcmp(&edited, &expected, {n}) || memcmp(&a, p, {n})) return 2;
        {tag} b = forward{n}(p);
        if (memcmp(&b, &expected, {n}) || memcmp(&a, p, {n})) return 3;
    }}
""")
    source("bytes.h", "".join(shared))
    code = source("bytes.c", '#include "bytes.h"\n' + "".join(functions))
    harness = source("byte_check.c", r"""
#define _DARWIN_C_SOURCE
#include <sys/mman.h>
#include <unistd.h>
#include <string.h>
#include "bytes.h"
""" + "".join(oracle) + r"""
int main(void) {
    size_t page = getpagesize(), len = (131079 + page - 1) / page * page;
    char *base = mmap(0, len + page, PROT_READ | PROT_WRITE, MAP_PRIVATE | MAP_ANON, -1, 0);
    if (base == MAP_FAILED) return 10;
    char *end = base + len;
    for (size_t i = 0; i < len; ++i) base[i] = (i % 183) - 91;
    if (mprotect(base, len, PROT_READ) || mprotect(end, page, PROT_NONE)) return 11;
""" + "".join(checks) + """
    return munmap(base, len + page);
}
""")
    run(*CC, "-c", code)
    for opt in ["-O0", "-O2"]:
        run(*CLANG, opt, harness, "bytes.o", "-o", "byte_check")
        run("./byte_check")
    print(f"ok   {len(sizes)} by-value struct sizes from 1 to {sizes[-1]} bytes, guard pages and Clang calls")


def byte_swaps():
    rng = random.Random(2702)
    values = [0, 1, 0xa1b2c3d4, (1 << 64)-1, 1 << 63, 0x0123456789abcdef]
    values += [rng.getrandbits(64) for _ in range(250)]
    fixtures = ",\n".join(f"ROW({x}ULL)" for x in values)
    code = source("byte_swaps.c", r"""
#include <stdint.h>
enum { COUNT = __builtin_bswap16(0x300) };
struct Results { uint16_t a; uint32_t b; uint64_t c; };
#define ROW(v) {__builtin_bswap16(v), __builtin_bswap32(v), __builtin_bswap64(v)}
struct Results table[] = {
""" + fixtures + r"""
};
int sizes[__builtin_bswap32(0x03000000U)];
uint16_t swap16(uint64_t n) { return __builtin_bswap16(n); }
uint32_t swap32(uint64_t n) { return __builtin_bswap32(n); }
uint64_t swap64(uint64_t n) { return __builtin_bswap64(n); }
int side_effect(void) {
    int i = -2;
    int a[__builtin_bswap16(0x0200)];
    return __builtin_bswap64(i++) == 0xfeffffffffffffffULL && i == -1 &&
           sizeof(__builtin_bswap16(i++)) == 2 && i == -1 &&
           sizeof(a) == 8 && sizeof(sizes) == COUNT * sizeof(int) &&
           __builtin_bswap32(__builtin_bswap32((++i, 123))) == 123 && i == 0;
}
""")
    harness = source("test_swaps.c", r"""
#include <stdint.h>
#include <assert.h>
struct Results { uint16_t a; uint32_t b; uint64_t c; };
extern struct Results table[];
uint16_t swap16(uint64_t);
uint32_t swap32(uint64_t);
uint64_t swap64(uint64_t);
int side_effect(void);
#define ROW(v) (v)
static const uint64_t values[] = {
""" + fixtures + r"""
};
int main(void) {
    assert(side_effect());
    for (unsigned i=0; i<sizeof(values)/sizeof(*values); ++i) {
        uint64_t v=values[i];
        assert(table[i].a == __builtin_bswap16(v) && table[i].a == swap16(v));
        assert(table[i].b == __builtin_bswap32(v) && table[i].b == swap32(v));
        assert(table[i].c == __builtin_bswap64(v) && table[i].c == swap64(v));
    }
}
""")
    run(*CC, "-c", code)
    run(*CLANG, harness, "byte_swaps.o", "-o", "test_swaps")
    run("./test_swaps")
    asm = run("otool", "-tv", "byte_swaps.o").stdout
    assert re.search(r"rev16\s+w", asm) and re.search(r"rev\s+w", asm) and re.search(r"rev\s+x", asm), asm
    print("ok   768 constant and runtime byte swaps, side effects and native arm64 rev instructions")


def function_pointers():
    source("types.h",r"""
typedef int (*Op)(int,int), (*Getter)(void);
typedef int (*Another)(int x,const int y);
typedef int (*Printer)(const char *, ...);
typedef struct { Op run; int x; } Bind;
typedef struct { long a,b,c; } Large;
typedef Large (*Builder)(int, int, int, int, int, int, int, int, int, int);
typedef int (*Consumer)(Large);
typedef int (*List[3])(int,int);
Op select_op(int);
int add(int,int);
int mul(int,int);
int apply(Op,int,int);
extern Op table[];
extern List fixed;
extern Bind bound;
Large build(int,int,int,int,int,int,int,int,int,int);
int consume(Large);
int run(Builder, Consumer, Op);
int answer(void);
""")
    host = source("host.c",r"""
#include "types.h"
int add(int a,int b){return a+b;}
int mul(int a,int b){return a*b;}
Op select_op(int flag){return flag?add:&mul;}
static int sub(int a,int b){return a-b;}
Op table[] = { [2]=sub, [0]=&add, mul };
List fixed = {sub,0,mul};
Bind bound = {.run=mul, .x=7};
int answer(void){return 42;}
int apply(Op f,int a,int b){return (*f)(a,b);}
Large build(int a,int b,int c,int d,int e,int f,int g,int h,int i,int j){
    Large v = {a+b+c+d,e+f+g+h,i+j};
    return v;
}
int consume(Large v){return v.a+v.b+v.c;}
""")
    code = source("calls.c",r"""
#include "types.h"
#include <stdio.h>
static Op local = &add;
int run(Builder b, Consumer c, Op op) {
    Large result = b(1,2,3,4,5,6,7,8,9,10);
    (void)b(10,9,8,7,6,5,4,3,2,1);
    return 1000+c(result) + op(3,c((*b)(1,2,3,4,5,6,7,8,9,10)));
}
int main(void){
    static Bind saved = {&mul,5};
    Op *a = table;
    volatile Op t = select_op(1);
    Op v = *a, *slot = &v;
    Op other = (Op)(void *)0;
    Getter get = &answer;
    Another sum = *add;
    int n = 1;
    if (sizeof *slot != 8 || sizeof &mul != 8 || v!=t || other || !local || other!=(void*)0) return 1;
    if (sum(1,2)!=3 || get()!=42 || (0?*add:*mul)(2,3)!=6 || (&*get)()!=42) return 2;
    if (t(2,3)!=5 || (*t)(5,6)!=11 || (***slot)(7,5)!=12 || (&add)(4,7)!=11) return 3;
    if ((*slot=mul)(3,4)!=12 || v!=mul || *a!=add || a[2](3,4)!=-1) return 4;
    if (fixed[1] || fixed[0](8,7)!=1 || fixed[2](2,8)!=16) return 5;
    if (bound.run(bound.x,9)!=63 || saved.run(saved.x,10)!=50 || (n?local:v)(50,60)!=110) return 6;
    if (apply(mul,8,9)!=72 || select_op(0)(9,9)!=81 || (&**slot)(5,4)!=20) return 7;
    int result = run(&build, consume, mul);
    if(result!=1220) return 8;
    Printer print = printf;
    return print("%s %d %d %d\n", "ok", result, table[n++](1,2), get()) < 0 || n!=2;
}
""")
    run(*CC, "-c", host, code)
    for h, c in [(host, code), ("host.o", code), (host, "calls.o"), ("host.o", "calls.o")]:
        run(*CLANG, h, c, "-o", "app")
        assert run("./app").stdout == "ok 1220 2 42\n"
    entries = run("otool", "-rv", "calls.o").stdout.splitlines()
    assert any("GOTLDP" in e and "_printf" in e for e in entries)
    assert any("BR26" in e and "_run" in e for e in entries)
    assert any("UNSIGN" in e and "_add" in e for e in entries)
    print("ok   function pointers, imported addresses, tables and indirect struct and variadic calls with Clang")


def callback_declarations():
    unit = source("direct.c", r"""
#include <stdio.h>
int add(int x, int y) {return x+y;}
int mul(int x, int y) {return x*y;}
int (*start)(int,int) = add, (*other)(int,int) = mul;
int (*const ops[])(int,int) = { add, &mul };
typedef int (*Op)(int,int);
struct Action { int (*op)(int left, int right); unsigned int k; };
int apply(int (*)(int,int), int, int);
int apply(int (*op)(int a,int b), int x, int y) {return op(x,y);}
int indirect(int (**ptr)(int,int)) {return (**ptr)(5,9);}
struct Action pick(int n) {struct Action a = {.op=ops[n], .k=7}; return a;}
int invoke(int (*t[2])(int,int), int n) {return t[n](4, 8);}
int main(void) {
    int (*f)(int,int)=start;
    int (*table[2])(int,int)={f, other};
    int (**ptr)(int,int) = &f;
    static int (*t[])(int,int) = { [1]=add, [0]=mul };
    int (*volatile v)(int,int) = (*ptr);
    if (apply(f,7,9)!=16 || pick(1).op(2,3)!=6 || indirect(&f)!=14 || invoke(table,1)!=32) return 1;
    if (((int (*)(int,int))mul)(3,7)!=21 || t[1](8,9)!=17 || v(5,6)!=11) return 2;
    Op typed = table[1];
    return typed(8,9)!=72 || sizeof(int (*)(int,int))!=8 || sizeof ops!=16;
}
""")
    run(*CC, "--repeat", "2", unit, "-o", "direct")
    run("./direct")
    run(*CLANG, unit, "-o", "direct_ref")
    run("./direct_ref")

    # The parameter F hides a typedef. Its call is not a declarator.
    unit = source("shadow.c", r"""
typedef int F;
int call(int (*F)(int), int *p) { return F(*p); }
int id(int x) { return x; }
int value = 7;
int *choose(int x) { return &value; }
int *(*first)(int) = choose, (*second)(int) = id, *(*third)(int) = choose;
int main(void) {
    int x = 3;
    return call(id, &x) != 3 || *first(1) != 7 || second(9) != 9 || *third(2) != 7;
}
""")
    run(*CC, unit, "-o", "shadow")
    run("./shadow")

    # Each pair of equivalent declarations shares one signature, including
    # the final available tag. Place the star at every possible chunk offset.
    code = ""
    checks = []
    for n in range(512):
        types = ["unsigned" if n & (1 << j) else "int" for j in range(9)]
        params = ",".join(types)
        code += f"typedef int (*Type{n})({params});\n"
        code += f"int op{n}(" + ",".join(f"{t} x{j}" for j, t in enumerate(types)) + "){"
        code += f"return x0+x8+{n};}}\n"
        code += "int ("
        code += " " * ((n - len(code)) % 128)
        code += f"*fn{n})({params}) = &op{n};\n"
        code += f"int run{n}(int (*f)({params})){{Type{n} copy = f;return (*copy)(1,2,3,4,5,6,7,8,9);}}\n"
        checks.append(f"if(run{n}(fn{n})!={n+10})return 1;")
    code += "int main(void){" + "".join(checks) + "return 0;}\n"
    unit = source("callbacks.c", code)
    run(*CC, unit, "-o", "callbacks")
    run("./callbacks")
    excess = source("excess.c", code + "void (*excess)(void);\n")
    assert "512 function pointer signatures" in run(*CC, "-c", excess, fails=True).stderr
    print("ok   direct callback declarators, abstract casts and 512 signature types across all chunk offsets")


def function_labels():
    code = source("labels.c", r"""
typedef int End;
#define OUT goto End
int path(int n) {
    int top = 0, result = 0;
    if (n < 0) OUT;
    if (n & 1) goto inside;
    else goto top;
top:
    switch (n % 3) {
        case 0: result += 3; break;
        case 1: result += 2; goto step;
        default: {
inside:     result += 5;
            if (n == 3) OUT;
        }
    }
step:
    ++top;
    if (--n > 0) goto top;
End: return result + top;
}
int across(int n) {
    int sum = 0;
    if (n == 1) goto skip;
    for (int i=0; i<7; ++i) {
        if (n == i) goto cleanup;
        sum += i;
    }
    goto done;
    {
        int hidden = 5;
        if (n == 3) return hidden;
skip:   sum += 99;
    }
cleanup: sum += 7;
done: return sum;
}
int single(int x) {
    if (x) one: two: return 5;
    else if (x == 0) goto two;
    return 0;
}
int end_label(void) { goto done; return 99; done: ; return 0; }
""")
    harness = source("read_labels.c", r"""
#include <stdio.h>
int path(int), across(int), single(int), end_label(void);
int main(void) {
    for (int x = -10; x <= 50; ++x) printf("%d %d %d\n", path(x), across(x), single(x));
    return end_label();
}
""")
    run(*CC, "-c", code)
    run(*CLANG, harness, "labels.o", "-o", "branches")
    run(*CLANG, "-O2", harness, code, "-o", "ref_branches")
    assert run("./branches", timeout=10).stdout == run("./ref_branches").stdout
    # Every label is visited exactly once in a deliberately unsorted chain.
    order = list(range(500))
    random.Random(901).shuffle(order)
    successors = dict(zip(order, order[1:] + ["end"]))
    expected = 0
    for n in order:
        expected = (expected * 17 + n) & 0xffffffff
    body = f"unsigned jumps(){{unsigned n=0;goto L{order[0]};\n"
    for n in range(len(order)):
        body += " " * ((n - len(body)) % 128)
        body += f"L{n}: n=n*17+{n}; goto L{successors[n]};\n"
    body += f"Lend: return n;}} int main(void){{return jumps()!={expected}U;}}"
    run(*CC, "--repeat", "2", source("chain.c", body), "-o", "chain")
    run("./chain", timeout=10)
    print("ok   function-scoped goto, nested blocks and switches, 500 shuffled labels at all 128 offsets")


def function_names():
    unit = source("func.c", r"""
#include <stdio.h>
#include <string.h>
#ifdef __func__
#error not a macro
#endif
#define IDENT() (__func__)
static const char *only_static(void) {
    static const char *p = __func__;
    return p;
}
static const char *describe(unsigned n) {
    static const char *names[] = {__func__, __func__ + 2, &__func__[3], "end"};
    static unsigned bytes = sizeof __func__;
    int a[sizeof __func__];
    if (__func__ != names[0] || IDENT() + 2 != names[1] || &__func__[3] != names[2]) return "alias";
    if (sizeof __func__ != 9 || bytes != 9 || sizeof a != 36) return "size";
    return names[n];
}
int main(void) {
    printf("%s %s %s %s %s %s\n", __func__, only_static(),
           describe(0), describe(1), describe(2), describe(3));
    return strcmp(__func__, "main");
}
""")
    run(*CC, unit, "-o", "func")
    run(*CLANG, unit, "-o", "func_ref")
    assert run("./func").stdout == run("./func_ref").stdout == "main only_static describe scribe cribe end\n"
    # The name is an array but sizeof and a discarded pointer use no storage.
    run(*CC, "-c", source("name.c", "int f(){(void)__func__;return sizeof __func__;}"),
        source("size.c", "int f(){return 2UL;}"))
    assert Path("name.o").read_bytes() == Path("size.o").read_bytes()
    print("ok   one __func__ array per function, pointer identity, static relocations and sizeof")


def variadic_calls():
    example = ROOT / "examples/summary.c"
    run(*CC, example, "-o", "summary")
    run(*CLANG, "-O2", example, "-o", "summary_ref")
    expected = "north  count=5  range=-4..9  sum=15\nsouth  count=3  range=8..11  sum=29\n"
    assert run("./summary").stdout == run("./summary_ref").stdout == expected

    source("varargs.h", r"""#pragma once
#include <stdarg.h>
#include <stdio.h>
#include <stdint.h>
struct Five { unsigned char data[5]; };
struct Pair { long a; short b; };
struct Large { long a, b, c; };
int total(int, ...);
int check(int, ...);
int mixed(int,int,int,int,int,int,int,int,char,int,...);
struct Large collect(struct Pair, int, ...);
int capture(char *, size_t, const char *, ...);
int lists(int tag, ...);
""")
    callee = source("variadic.c", r"""#include "varargs.h"
int total(int n, ...) {
    va_list ap;
    va_start(ap, n);
    int result = 0;
    for (int i = 0; i < n; ++i) result += va_arg(ap, int);
    va_end(ap);
    return result;
}
int check(int tag, ...) {
    va_list args, copy;
    va_start(args, tag);
    va_copy(copy, args);
    int one = va_arg(args, int);
    int c = va_arg(args, int);
    int s = va_arg(args, int);
    int u = va_arg(args, int);
    unsigned big = va_arg(args, unsigned);
    long neg = va_arg(args, long);
    uint64_t bits = va_arg(args, uint64_t);
    const int *p = va_arg(args, const int *);
    int **pp = va_arg(args, int **);
    void *nil = va_arg(args, void *);
    int ok = one == 1 && c == -93 && s == -30001 && u == 65535 && big == UINT32_MAX &&
             neg == -4294967297L && bits == UINT64_MAX && p == *pp && *p == 77 && !nil;
    (void)va_arg(copy, int);
    int again = va_arg(copy, int);
    va_end(copy);
    va_end(args);
    return ok && again == c;
}
int mixed(int a,int b,int c,int d,int e,int f,int g,int h,char i,int last,...) {
    va_list ap;
    va_start(ap, last);
    struct Five s = va_arg(ap, struct Five);
    struct Pair p = va_arg(ap, struct Pair);
    struct Large l = va_arg(ap, struct Large);
    long y = va_arg(ap, long);
    int z = va_arg(ap, int);
    va_end(ap);
    return a+b+c+d+e+f+g+h+i+last == 55 && s.data[4] == 99 && p.a == 5000000000L &&
           p.b == -3000 && l.a == 11 && l.b == 12 && l.c == 13 && y == -7000000000L && z == -17;
}
struct Large collect(struct Pair p, int n, ...) {
    va_list ap;
    va_start(ap, n);
    struct Large value = va_arg(ap, struct Large);
    value.b += va_arg(ap, struct Pair).a;
    value.c += va_arg(ap, long) + p.b + total(2, 8, 9);
    va_end(ap);
    return value;
}
int capture(char *dest, size_t len, const char *fmt, ...) {
    va_list ap;
    va_start(ap, fmt);
    int n = vsnprintf(dest, len, fmt, ap);
    va_end(ap);
    return n;
}
int lists(int tag, ...) {
    va_list slots[2];
    va_start(slots[0], tag);
    va_copy(slots[1], slots[0]);
    va_list *next = slots;
    int bytes = sizeof va_arg(*next++, int);
    int a = va_arg(*next++, int);
    int b = va_arg(*next, int);
    int c = va_arg(slots[0], int);
    va_end(slots[1]);
    va_end(slots[0]);
    return bytes == 4 && a == 13 && b == 13 && c == 42 && next == slots + 1;
}
""")
    caller = source("call_variadic.c", r"""#include "varargs.h"
#include <string.h>
#define REPORT(tag, ...) printf(tag " %d %s\n", __VA_ARGS__)
int main(void) {
    int x = 77;
    int *ptr = &x;
    const int *cp = ptr;
    if (total(0) || total(15,1,2,3,4,5,6,7,8,9,10,11,12,13,14,15) != 120) return 1;
    if (!check(0, (_Bool)19, (signed char)-93, (short)-30001, (unsigned short)-1,
               UINT32_MAX, -4294967297L, UINT64_MAX, cp, &ptr, (void *)0)) return 2;
    struct Five s = {{1,2,3,4,99}};
    struct Pair p = {5000000000L, -3000};
    struct Large l = {11,12,13};
    if (!mixed(1,2,3,4,5,6,7,8,9,10,s,p,l,-7000000000L,-17)) return 3;
    struct Large k = collect(p,3,l,p,7000000000L);
    if (k.a != 11 || k.b != 5000000012L || k.c != 6999997030L || l.c != 13) return 4;
    char text[64];
    if (capture(text, sizeof text, "%s=%d/%llu", "n", total(2,-96,3), UINT64_MAX) != 26) return 5;
    if (strcmp(text,"n=-93/18446744073709551615")) return 6;
    if (!lists(0, 13, 42)) return 7;
    if (snprintf(text,5,"%u-%s", 123u,"hello") != 9 || strcmp(text,"123-")) return 8;
    REPORT("value", total(3, total(2,1,2), total(2,3,4), 5), text);
    return 0;
}
""")
    run(*CC, "-c", "--repeat", "2", callee, caller)
    for a in [callee, "variadic.o"]:
        for b in [caller, "call_variadic.o"]:
            run(*CLANG, "-O2", a, b, "-o", "va_exec")
            assert run("./va_exec").stdout == "value 15 123-\n"
    print("ok   Darwin variadic calls, promotion, copies, va_list traversal, struct returns and libSystem")


def variadic_layout():
    # The last named parameter stays an int. The preceding parameters
    # vary register use and the natural alignment of the named stack tail.
    sizes = [1, 2, 3, 5, 7, 8, 9, 11, 13, 15, 16, 17, 23, 24, 65, 257]
    structs = "".join(f"struct S{n} {{ unsigned char data[{n}]; }};\n" for n in sizes)
    callee = "#include <stdarg.h>\n" + structs
    caller = structs + "".join(f"struct S{n} v{n} = {{{{1}}}};\n" for n in sizes)
    checks = [f"v{n}.data[{n-1}] = {n % 250 + 2};\n" for n in sizes if n != 1]
    for i in range(128):
        size = sizes[i % len(sizes)]
        count = i % 13
        params, args, expected = [], [], []
        for j in range(count):
            if j == 7 and i % 3 == 0:
                t, v, test = "struct S13", "v13", f"p{j}.data[0] == 1"
            elif j == 2 and i % 5 == 0:
                t, v, test = "struct S24", "v24", f"p{j}.data[0] == 1"
            else:
                t = ["int", "short", "long", "unsigned char"][(i + j) % 4]
                v, test = str(j + 1), f"p{j} == {j+1}"
            params.append(f"{t} p{j}")
            args.append(v)
            expected.append(test)
        params.append("int tag")
        args.extend([str(i), f"v{size}", "-1234567890123L", "-19"])
        decl = f'int use{i}(' + ",".join(params) + ","
        # The caller goes straight to the lexer, so the three dots stay
        # at this exact offset even as the callee expands <stdarg.h>.
        caller += decl
        caller += " " * ((i - len(caller)) % 128) + "...);\n"
        callee += decl
        expected += [f"tag == {i}", "v.data[0] == 1", f"v.data[{size-1}] == {1 if size == 1 else size % 250 + 2}",
                     "n == -1234567890123L", "x == -19"]
        callee += f"""...){{
            va_list list;
            va_start(list, tag);
            struct S{size} v = va_arg(list, struct S{size});
            long n = va_arg(list, long);
            int x = va_arg(list, int);
            va_end(list);
            return {" && ".join(expected)};
        }}
"""
        checks.append(f'if (!use{i}(' + ",".join(args) + f")) return {i+1};\n")
    a = source("va_layout.c", callee)
    b = source("va_caller.c", caller + "int main(void){\n" + "".join(checks) + "return 0;}\n")
    run(*CC, "-c", a, b)
    for left, right in [(a, "va_caller.o"), ("va_layout.o", b), ("va_layout.o", "va_caller.o")]:
        run(*CLANG, "-O2", left, right, "-o", "va_layout")
        run("./va_layout")
    print("ok   variadic stack layouts at all 128 ellipsis offsets and 16 aggregate sizes with Clang")


def stack_abi():
    source("calls.h", r"""
struct Tiny { char c[3]; };
struct Point { int x, y, z; };
struct Entry { int *value; struct Point p; char code; };
struct Point shift(struct Point p, int dx);
struct Point ext_shift(struct Point p, int dx);
struct Entry reset(struct Entry e, int n);
struct Entry ext_reset(struct Entry e, int n);
struct Entry ghost(struct Entry e);
int modify(struct Point *p);
int snapshot(struct Point p, int tag);
int overlap(struct Point *p);
int exercise(struct Entry e);
int many(int a,int b,int c,int d,int e,int f,int g,int h,char i,char j,int k,int *p,char q);
#define MIXED int a,int b,int c,int d,int e,int f,int g,struct Point h,char i,char j,int k,struct Tiny t,struct Entry v,int *p,struct Point w,char tail
struct Point inbound(MIXED);
struct Point outbound(MIXED);
""")
    code = source("calls.c", r"""
#include "calls.h"
struct Point shift(struct Point p, int dx) {
    p.x += dx;
    p.y -= dx;
    return p;
}
struct Entry reset(struct Entry e, int n) {
    if (!n) return e;
    e.p = ext_shift(e.p, n);
    e.code++;
    return reset(e, n-1);
}
int overlap(struct Point *p) { return snapshot(*p, modify(p)); }
int many(int a,int b,int c,int d,int e,int f,int g,int h,char i,char j,int k,int *p,char q) {
    *p += i-j;
    return a+b+c+d+e+f+g+h+k+q;
}
struct Point inbound(MIXED) {
    h.x += a+2*b+3*c+4*d+5*e+6*f+7*g;
    h.y += i + j*2 + k*3 + t.c[2]*4 + v.p.x + w.y + tail;
    *p += v.code;
    v.code = 0;
    return ext_shift(h, 3);
}
int exercise(struct Entry e) {
    struct Tiny t = {"xyz"};
    int local = 17;
    struct Point p = outbound(1,2,3,4,5,6,7,shift(e.p,2),-8,9,10,t,e,&local,ext_shift(e.p,5),-12);
    if (local != 21 || p.x != 155 || p.y != 556 || p.z != 30) return 1;
    if (e.p.x != 10 || e.code != 4 || t.c[0] != 'x') return 2;
    if (many(1,2,3,4,5,6,7,8,-8,9,10,&local,-12) != 34 || local != 4) return 3;
    if (sizeof ghost(e) != sizeof(e) || sizeof ghost(e).p != 12) return 4;
    struct Entry copy = ext_reset(reset(e, 2), 5);
    if (copy.p.x != 18 || copy.p.y != 12 || copy.code != 11 || e.p.x != 10) return 5;
    if (10 + ext_reset(e, 2).p.x + ext_reset(e, 3).p.y != 39) return 6;
    if (ext_reset(e, 1).value != e.value) return 7;
    return 0;
}
""")
    harness = source("check_calls.c", r"""
#include "calls.h"
struct Point ext_shift(struct Point p, int dx) {
    p.x += dx;
    p.y -= dx;
    return p;
}
struct Entry ext_reset(struct Entry e, int n) {
    e.p = shift(e.p,n);
    e.code += n;
    return e;
}
int modify(struct Point *p) { p->x += 100; return 5; }
int snapshot(struct Point p, int tag) { return p.x + tag; }
struct Point outbound(MIXED) {
    h.x += a+2*b+3*c+4*d+5*e+6*f+7*g;
    h.y += i + j*2 + k*3 + t.c[2]*4 + v.p.x + w.y + tail;
    *p += v.code;
    v.code = 0;
    return ext_shift(h, 3);
}
int main(void) {
    int counter = 11;
    struct Tiny t = {"xyz"};
    struct Entry e = {&counter,{10,20,30},4};
    struct Point p = inbound(1,2,3,4,5,6,7,shift(e.p,2),-8,9,10,t,e,&counter,ext_shift(e.p,5),-12);
    if (p.x != 155 || p.y != 556 || p.z != 30 || counter != 15 || e.code != 4) return 10;
    if (many(1,2,3,4,5,6,7,8,-8,9,10,&counter,-12) != 34 || counter != -2) return 11;
    struct Entry result = reset(e, 4);
    if (result.value != e.value || result.p.x != 20 || result.p.y != 10 || result.code != 8) return 12;
    if (e.p.x != 10 || e.code != 4) return 13;
    struct Point q = {17,1,2};
    if (overlap(&q) != 22 || q.x != 117) return 14;
    return exercise(e);
}
""")
    run(*CC, "-c", code)
    assert "ghost" not in run("nm", "-nm", "calls.o").stdout
    for opt in ["-O0", "-O2"]:
        run(*CLANG, opt, harness, "calls.o", "-o", "check_calls")
        run("./check_calls")
    print("ok   arm64 stack packing, register exhaustion, snapshots, nested calls and indirect results")


def argument_positions():
    # Slide a two-word argument past x0..x7. The following char, small
    # struct and indirect argument must move with it, even on the stack.
    header = """
struct Pair { int *ptr; int x; };
struct Tag { char bytes[3]; };
struct Message { struct Pair pair; struct Tag tag; int y; };
"""
    caller = callee = '#include "positions.h"\n'
    main = "int main(void){\n"
    for n in range(9):
        prefix = "".join(f"int a{j}," for j in range(n))
        args = "".join(f"{j+1}," for j in range(n))
        total = "".join(f"a{j}+" for j in range(n)) + "p.x"
        proto = (f"struct Message send{n}({prefix}struct Pair p,char delta,struct Tag t,"
                 "int *dst,struct Message m,char last)")
        header += proto + ";\n"
        callee += proto + f""" {{
    p.x = {total};
    m.pair = p;
    m.tag = t;
    m.tag.bytes[1] += delta;
    m.y += last;
    *dst += *p.ptr;
    return m;
}}
"""
        caller += f"""
int check{n}(void) {{
    int a = 17;
    int b = 5;
    struct Pair p = {{&a,19}};
    struct Tag t = {{"abc"}};
    struct Message m = {{{{&b,31}},{{"xyz"}},47}};
    struct Message r = send{n}({args}p,-3,t,&b,m,-4);
    return r.pair.ptr != &a || r.pair.x != {19 + n*(n+1)//2} || r.y != 43 ||
           r.tag.bytes[0] != 'a' || r.tag.bytes[1] != 'b'-3 || r.tag.bytes[2] != 'c' ||
           b != 22 || p.x != 19 || m.pair.x != 31 || m.y != 47 || t.bytes[1] != 'b';
}}
"""
        main += f"if(check{n}())return {n+1};\n"
    source("positions.h", header)
    a = source("sender.c", caller + main + "return 0;}\n")
    b = source("receiver.c", callee)
    run(*CC, "-c", a, b)
    for files in [("sender.o", "receiver.o"), (a, "receiver.o"), ("sender.o", b), (a, b)]:
        run(*CLANG, "-O2", *files, "-o", "positions")
        run("./positions")
    print("ok   two-word structs at all eight register positions and on the stack across mixed objects")


def typedefs():
    source("aliases.h", r"""
#pragma once
#define COUNT_TYPE int
typedef COUNT_TYPE Count, *Ref;
typedef Count Score;
typedef Count Count;
typedef const Count *ReadRef;
typedef Ref Handle, *Slot;
typedef char Label[8];
typedef int Triple[3];
typedef void Done;
typedef struct Node Node, *Link;
struct Node { Label name; Link next; Score Count; };
typedef struct Range { Ref first, last; } Range, *RangePtr;
typedef struct { Count total; Label tag; } Report;
extern Node rows[2];
extern Triple weights;
extern const Label banner;
extern Ref selected;
Count sum(Triple);
Score visit(Link, Count);
Report report(Node, Range);
Done bump(Ref);
""")
    data = source("alias_data.c", r"""
#include "aliases.h"
#include "aliases.h"
Node rows[] = {{"first", &rows[1], 6}, {"second", 0, 11}};
Triple weights = {2, 3, 5};
const Label banner = "active";
Handle selected = &rows[1].Count;
Count sizes[] = {sizeof(Label), sizeof(Triple), sizeof(Node), sizeof(Link), sizeof(Report)};
""")
    code = source("alias_code.c", r"""
#include "aliases.h"
int sum(int *p) { return p[0]+p[1]+p[2]; }
int visit(struct Node *p, int Count) {
    if (!p) return Count;
    return visit(p->next, Count + p->Count);
}
void bump(int *p) { ++*p; }
Report report(struct Node input, struct Range range) {
    const Ref ptr = range.first;
    ReadRef read = range.last;
    Slot slot = &range.first;
    **slot += input.Count;
    bump(ptr);
    Report result = {*ptr + *read, "done"};
    return result;
}
Count scopes(Done) {
    typedef Label Name;
    typedef struct { Name id; Count score; } Local;
    static Local kept = {"item", 7};
    static Count bytes = sizeof(Name) + sizeof(Local);
    Count total = 0;
    for (Count Count = 0; Count < 3; ++Count) total += Count;
    if (total != 3 || sizeof(Count) != 4 || bytes != 20) return 1;
    {
        char Count = 3;
        static int width = sizeof(Count);
        if (sizeof(Count) != 1 || width != 1) return 2;
        { typedef Score Count; Count n = 9; if (sizeof(Count) != 4 || n != 9) return 3; }
        if (Count != 3) return 4;
    }
    {
        typedef char Count;
        typedef Count Byte;
        static Count seen = sizeof(Count);
        if (seen != 1 || sizeof(Byte) != 1) return 5;
    }
    Triple local = {kept.score, 2};
    Name text = "ok";
    if (sum(local) != 9 || sizeof(local) != 12 || text[7] || kept.id[3] != 'm') return 6;
    if (sizeof(Count) != 4 || sizeof(Count *) != 8 || sizeof(Ref *) != 8) return 7;
    return 0;
}
int shadow(char Score) {
    static int n = sizeof(Score);
    return Score + n + sizeof(Score);
}
""")
    other = source("alias_other.c", "typedef char Count; int width(){return sizeof(Count);}")
    harness = source("check_alias.c", r"""
#include "aliases.h"
#include <string.h>
extern int sizes[];
int scopes(void), shadow(char), width(void);
int main(void) {
    if (sizes[0]!=8 || sizes[1]!=12 || sizes[2]!=sizeof(Node) || sizes[3]!=8 || sizes[4]!=sizeof(Report)) return 1;
    if (selected!=&rows[1].Count || strcmp(banner,"active") || visit(rows,4)!=21) return 2;
    int a = 13, b = 9;
    Range r = {&a,&b};
    Report got = report(rows[0],r);
    if (got.total!=29 || a!=20 || b!=9 || strcmp(got.tag,"done")) return 3;
    if (sum(weights)!=10 || shadow(4)!=6 || width()!=1) return 4;
    return scopes();
}
""")
    files = [data, code, other]
    run(*CC, "-c", "--repeat", "2", *files)
    objects = [p.with_suffix(".o") for p in files]
    original = [o.read_bytes() for o in objects]
    run(*CC, "-c", "--batch-size", "1", *reversed(files))
    assert original == [o.read_bytes() for o in objects]
    for inputs in [objects, [data, *objects[1:]], [objects[0], code, other], files]:
        run(*CLANG, "-std=c11", harness, *inputs, "-o", "alias_check")
        run("./alias_check")

    # Aliases carry no linkage or storage. Even block aliases should not
    # change register choices, frame size, relocations or literal numbering.
    plain = "int f(int x){int v=x+3;return v+sizeof(int);}"
    named = "typedef int T; T f(T x){typedef T U; U v=x+3;return v+sizeof(U);}"
    run(*CC, "-c", source("named.c", named), source("plain.c", plain))
    assert Path("plain.o").read_bytes() == Path("named.o").read_bytes()
    print("ok   typedefs, shared headers, scope, pointer qualifiers, array decay and Clang objects")


def declarator_lists():
    source("lists.h", r"""
typedef int T, *Ptr;
typedef char Label[5];
typedef struct { int x, y; } Point;
extern int values[], *pick, **chain, zero, add(int, int), first(int a[3]), n;
extern char left[], right[], *suffix;
extern Point points[], *last;
int check(int), next(void);
""")
    definitions = source("definitions.c", r"""
#include "lists.h"
#define PAIR(a, b) a, b
int values[] = {3, 8, 21,}, *pick = &values[1], **chain = &pick,
    zero, n = sizeof values / sizeof *values, mirror[sizeof values / sizeof *values];
extern int n, mirror[3], first(int a[3]), add(int, int), extra;
int extra = 12, zero;
char left[] = "ab" "cd", right[] = "ef", *suffix = &left[2];
Point points[] = {{1, 2}, {3, 4}}, *last = &points[1];
static int counter, *const cursor = &counter, bias = 1;
static void bump(void), reset(void);
static void bump(void) { ++*cursor; }
static void reset(void) { counter = 0; }
int add(int a, int b) { return a + b; }
int first(int a[3]) { return a[0]; }
enum { LEN = 3, END = 7 } low = LEN, high = END;
int next(void) {
    static int a[] = {9, 11}, *p = &a[1], copy[sizeof a / sizeof *a],
               size = sizeof copy, **q = &p;
    { static int a = 19, *p = &a; if (++*p < 20) return -1; }
    return ++**q + size;
}
int check(int flag) {
    reset();
    int x = add(2, 5), *p = &x, **pp = &p, list[] = {x, add(*p, 2), **pp},
        count = sizeof list / sizeof *list, more[sizeof list / sizeof *list];
    if (list[1] != 9 || count != 3 || sizeof more != 12 || first(list) != 7) return 1;
    int a = flag ? bump(), counter : 0, b = ++counter, c = ++counter;
    if (a != flag || b != flag + 1 || c != b + 1) return 2;
    Ptr one = &x, *two = &one, three = *two;
    int *const fixed = three, plain = 3, *slots[] = {fixed, &plain};
    plain += *slots[0];
    if (*slots[1] != 10 || sizeof plain != 4) return 3;
    Point firstPoint = {1, 2}, second = firstPoint, *where = &second;
    where->x += 9;
    if (firstPoint.x != 1 || second.x != 10 || second.y != 2) return 4;
    Label hello = "abcd", bye = "ef";
    char name[] = "cat", *end = name + 2, letter = *end;
    if (sizeof hello != 5 || sizeof bye != 5 || bye[4] || letter != 't') return 5;
    T T = 7, *ptr = &T, item = *ptr + 1;
    if (item != 8) return 6;
    int LEN[LEN], extent = sizeof LEN / sizeof *LEN;
    if (extent != 3) return 7;
    int PAIR(i = 42, sum = 0);
    for (int i = 0, stop = add(count, i), *v = list; i < stop; ++i) sum += v[i];
    if (i != 42 || sum != 23) return 8;
    if (extra != 12 || high - low != 4 || bias != 1 || sizeof mirror != 12) return 9;
    return 0;
}
""")
    caller = source("use_lists.c", r"""
#include "lists.h"
int main(void) {
    if (n != 3 || zero || pick != &values[1] || **chain != 8) return 10;
    if (last != &points[1] || last->y != 4) return 11;
    if (*suffix != 'c' || right[1] != 'f') return 12;
    if (next() != 20 || next() != 21) return 13;
    int rc = check(0), other = check(1);
    return rc ? rc : other;
}
""")
    run(*CC, "--repeat", "2", "-c", definitions, caller)
    for a in ("definitions.o", definitions):
        for b in ("use_lists.o", caller):
            run(*CLANG, "-O2", a, b, "-o", "lists")
            run("./lists")
    print("ok   declarator lists, mixed types, scopes, static lifetime and cross-file linkage with Clang")


def declarator_boundaries():
    # Put a separator after each kind of initializer at every chunk offset.
    # Compare the entire object, including static names and data relocations.
    grouped, separate = "", ""
    for j in range(128):
        for scope, spec, a, b, offset in [
            ("", "int", f"v{j}[]={{1,2,3}}", f"*p{j}=&v{j}[2]", j),
            (f"int f{j}(void){{", "static int", "a[]={3,4}", "*p=&a[1]", 127 - j),
            ("", "int", "x=*p", f"y=*p{j}+x", (j + 65) % 128),
        ]:
            prefix = f"{scope}{spec} {a}"
            grouped += prefix
            grouped += " " * ((offset - len(grouped)) % 128) + f",{b};"
            separate += prefix + f";{spec} {b};"
        grouped += "return y;}\n"
        separate += "return y;}\n"
    run(*CC, "-c", source("grouped.c", grouped), source("separate.c", separate))
    assert Path("grouped.o").read_bytes() == Path("separate.o").read_bytes()

    # A list can exceed both the per-chunk header count and one name per
    # four bytes. Repeat tentative definitions to span several more chunks.
    names = "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ"
    dense = source("dense_list.c", "int " + ",".join(names) + ";")
    repeated = source("repeated_list.c", "int " + ",".join(names * 12) + ";")
    run(*CC, "--repeat", "2", "-c", dense, repeated)
    assert Path("dense_list.o").read_bytes() == Path("repeated_list.o").read_bytes()
    assert len(run("xcrun", "nm", "-gU", "dense_list.o").stdout.splitlines()) == len(names)
    locals64 = ",".join(f"v{j}={j}" for j in range(64))
    run(*CC, source("locals64.c", f"int main(){{int {locals64};return v63 != 63;}}"), "-o", "locals64")
    run("./locals64")
    print("ok   declaration separators at all 128 chunk offsets and dense lists match separate declarations")


def declarator_capacity():
    names = [f"sym{j}" for j in range(16384)]
    decl = "int " + ",".join(names)
    run(*CC, "-c", source("capacity.c", decl + ";"))
    symbols = run("xcrun", "nm", "-gU", "capacity.o").stdout.splitlines()
    assert {line.split()[-1] for line in symbols} == {"_" + name for name in names}
    obj = Path("capacity.o").read_bytes()
    err = run(*CC, "-c", source("capacity.c", decl + ",past_limit;"), fails=True).stderr
    assert "too many symbols" in err, err[:200]
    assert Path("capacity.o").read_bytes() == obj
    print("ok   16,384 symbols in one declaration and output preservation at the limit")


def typedef_boundaries():
    # One typedef per alignment, with a declarator immediately after a
    # closing brace. Only the following function starts another header.
    code, checks = "", []
    for n in range(128):
        code += " " * ((n - len(code)) % 128)
        code += f"typedef struct T{n} {{char c;int x;}}"
        code += " " * ((127 - n - len(code)) % 128)
        code += f"V{n},*P{n};int f{n}(){{V{n} v={{1,{n}}};P{n} p=&v;return p->x+sizeof(V{n});}}\n"
        checks.append(f"if(f{n}()!={n+8})return {n+1};")
    run(*CC, source("type_align.c", code+"int main(){"+"".join(checks)+"return 0;}"), "-o", "type_align")
    run("./type_align")
    # A single-letter alias allows 32 declarations in a 128-byte chunk.
    code = "typedef int T;" + " " * (128 - len("typedef int T;"))
    code += "T a;" * 64 + "int main(){return a;}"
    run(*CC, source("short.c", code), "-o", "short")
    run("./short")
    print("ok   typedefs across all 128 chunk offsets and dense alias declarations")


def enumerations():
    source("colors.h", r"""
#pragma once
#define BIT(k) (1U << (k))
typedef enum Color { RED, GREEN, BLUE, COLORS, } Color, *ColorPtr;
enum Change { LOWER = -9, NEXT, ZERO = 0, RAISE = BIT(BLUE), SAME = RAISE };
typedef enum Change Change;
typedef int Counts[COLORS];
typedef struct { char tag; enum Color RED; Change history[COLORS]; } Event;
extern Event event;
extern Color colors[COLORS];
extern ColorPtr chosen;
extern long values[];
Color rotate(enum Color);
Change adjust(Change);
long widen(Color);
long signed_value(enum Change);
int choose(Change, int[COLORS]);
int scopes(char);
int bounds(void);
""")
    data = source("enum_data.c", r"""
#include "colors.h"
enum { MINIMUM = -2147483648, MAXIMUM = 2147483647, LINE = 'A' + 1,
       WIDTH = sizeof(Event) + sizeof(enum Color) + sizeof NEXT,
       CAST = (unsigned char) -1, PICK = BLUE ? (LOWER + NEXT) : (3 / 0),
       FLAG = (int)(1ULL << 40) | BIT(COLORS), MASK = (1 << COLORS) - 1 };
enum Color colors[] = {RED, GREEN, BLUE};
Event event = {'e', BLUE, {LOWER, NEXT, RAISE}};
ColorPtr chosen = &colors[GREEN];
long values[] = {MINIMUM, MAXIMUM, LINE, WIDTH, CAST, PICK, FLAG, MASK,
                 sizeof(colors[RED]), (enum Color)-1, (Change)-1, RED - 1};
""")
    code = source("enum_code.c", r"""
#include "colors.h"
enum Color rotate(Color c) { return (Color)((c + 1) % COLORS); }
enum Change adjust(Change n) { return n + NEXT; }
long widen(Color c) { return c; }
long signed_value(Change c) { return c; }
int choose(Change c, int a[COLORS]) {
    switch (c) {
        case LOWER: return a[RED];
        case LOWER + 1: return a[GREEN];
        case SAME: return a[BLUE];
        default: return -1;
    }
}
int scopes(char BLUE) {
    static int byte = sizeof(BLUE);
    int total = BLUE + byte;
    {
        enum Color { BLUE = 9, GREEN = GREEN + 3, MIX = GREEN * BLUE } local = MIX;
        static enum Color saved = MIX + sizeof(BLUE);
        enum Color *p = &local;
        total += *p + saved;
        switch (local) { case MIX: total += GREEN; break; default: return -1; }
        { typedef char MIX; MIX m = 2; total += sizeof(MIX) + m; }
        total += MIX;
    }
    { typedef enum { Color = 7, LAST } Local; Local c = LAST; total += c; }
    { int GREEN = 11; total += GREEN; }
    Color after = GREEN;
    return total + BLUE + after;
}
int bounds(void) {
    enum { N = COLORS, M = (N + 1) };
    typedef int Row[M];
    static int keep[N] = {GREEN, BLUE, N};
    Row row = {RAISE};
    int a[N] = {0, 1, 2};
    int *nil = ZERO;
    for (int BLUE = 0; BLUE < N; ++BLUE) row[BLUE] += a[BLUE];
    return sizeof(row) + sizeof(keep) + sizeof(a) + row[RED] + keep[BLUE] + (nil == ZERO);
}
""")
    harness = source("check_enums.c", r"""
#include <assert.h>
#include "colors.h"
int main(void) {
    long want[] = {-2147483648L, 2147483647L, 'B', sizeof(Event) + sizeof(Color) + sizeof NEXT,
                   255, -17, 8, 7, sizeof(colors[RED]), (Color)-1, (Change)-1, RED - 1};
    for (int i = 0; i < sizeof(want)/sizeof(*want); ++i) assert(values[i] == want[i]);
    assert(event.tag == 'e' && event.RED == BLUE && event.history[GREEN] == NEXT);
    assert(chosen == colors + GREEN && *chosen == GREEN);
    assert(rotate(*chosen) == BLUE && rotate(BLUE) == RED && adjust(LOWER) == -17);
    assert(widen((Color)-1) == 4294967295L && signed_value((Change)-1) == -1);
    Counts a = {7, 11, 13};
    assert(choose(LOWER, a) == 7 && choose(NEXT, a) == 11);
    assert(choose(RAISE, a) == 13 && choose(ZERO, a) == -1);
    assert(scopes(5) == 5+1+36+40+4+3+36+8+11+5+1);
    assert(bounds() == 16+12+12+4+3+1);
}
""")
    run(*CC, "-c", data, code)
    for a, b in [(data, code), ("enum_data.o", code), (data, "enum_code.o"), ("enum_data.o", "enum_code.o")]:
        run(*CLANG, harness, a, b, "-o", "enums")
        run("./enums")
    print("ok   enum ABI, initializers, shadowing, arrays and switch labels with Clang in both directions")


def enum_boundaries():
    code, checks = "", []
    for n in range(128):
        code += " " * ((n - len(code)) % 128)
        code += f"enum E{n} {{ A{n} = -{n}, B{n}, C{n} = B{n} + {n} + 1, }}"
        code += " " * ((127 - n - len(code)) % 128)
        code += f"v{n} = B{n};int f{n}(){{int x[C{n}];return v{n} + sizeof(x);}}\n"
        checks.append(f"if(f{n}()!={9-n})return {n+1};")
    run(*CC, source("enum_align.c", code+"int main(){"+"".join(checks)+"return 0;}"), "-o", "enum_align")
    run("./enum_align")
    # An enum alone adds neither a symbol nor any code to the object.
    run(*CC, "-c", source("named.c", "enum {A=2,B}; int f(){return B+3;}"),
        source("plain.c", "int f(){return 3+3;}"))
    assert Path("plain.o").read_bytes() == Path("named.o").read_bytes()
    print("ok   enum declarations at every chunk offset and equivalent literal object bytes")


def enum_constants():
    # Fill the ordinary binding table. Later values refer to arbitrary
    # earlier members, so errors propagate across chunks and hash buckets.
    rng = random.Random(8675309)
    members = ["K0 = -15"]
    for j in range(1, 2048):
        x, y = (f"K{rng.randrange(j)}" for _ in range(2))
        n = rng.randrange(1, 512)
        op = rng.choice(["+", "-", "*", "^", "&", "|"])
        expr = rng.choice([f"(short)({x} {op} {y})", f"{x} ? {y} : -{n}",
                           f"(unsigned char)({y} - {n})", f"{x} < {y} ? {n} : {x}",
                           f"(short)(((unsigned){x} << 2) + {n}U)"])
        members.append(f"K{j} = {expr}")
    values = ",".join(f"K{j}" for j in range(2048))
    unit = source("enum_fold.c", "enum {\n" + ",\n".join(members) + "\n};\nlong results[]={" + values + "};")
    harness = source("enum_read.c", r"""
#include <stdio.h>
extern long results[2048];
int main(void) { for (int i = 0; i < 2048; ++i) printf("%ld\n", results[i]); }
""")
    run(*CC, "-c", unit)
    run(*CLANG, harness, "enum_fold.o", "-o", "enum_fold")
    run(*CLANG, harness, unit, "-o", "ref_fold")
    assert run("./enum_fold").stdout == run("./ref_fold").stdout
    print("ok   2,048 dependent enum values with casts, shifts and conditionals match Clang")


def range_designators():
    data = source("table.c", r"""#include <stdio.h>
struct Pair{ int p[8]; };
struct Pair s={.p={[2 ... 6]=7,[4]=21,[1 ... 3]=14,3}};
int b[]={[2 ... 999]=7,[99]=21,[96 ... 97]=14,3};
enum{N=sizeof(b)/sizeof(b[0])};
char *names[]={[0 ... 6]="alpha",[1]="b",[4]="c",[2 ... 3]="d"};
int main(void){
   long a[]={[3 ... 50]=-9,[12 ... 14]=4,[24]=1,2};
   int *v=(int[]){ [1 ... 5]=3,8 };
   printf("%d %zu %ld %ld %ld %ld %ld %ld %d %d %d\n",N,sizeof(a),a[0],a[3],a[12],a[24],a[25],a[50],v[0],v[5],v[6]);
   for(int i=0;i<8;i++)printf("%d ",s.p[i]);
   for(int i=94;i<=100;i++)printf("%d ",b[i]);
   for(int i=0;i<7;i++)printf("%s ",names[i]);
   printf("%d %d\n",names[0]==names[5],names[2]==names[3]);
   return 0;
}
""")
    effects = source("range-effects.c", r"""int times;
long step(void){times++; return 0xffeebbddeeff0021UL;}
int main(void) {
    volatile long a[4900] = {[2 ... 4898]=step()};
    if(times!=1 || a[0] || a[1] || a[4899])return 1;
    for(int i=2;i<4899;i++) if (a[i]!=(long)0xffeebbddeeff0021UL) return 2;
    long *b=(long[]){[5 ... 18]=step()};
    if(times!=2 || b[18]!=a[2])return 3;
    unsigned char c[559]={[1 ... 557]=step()};
    if(times!=3 || c[557]!=33 || c[558]!=0)return 4;
    int t=7;
    int *p[]={[3 ... 8]=&t};
    double d[40]={[1 ... 39]=(double)t++};
    if(t!=8 || d[39]!=7 || *p[5]!=8) return 5;
    return 0;
}
""")
    ptrs = source("ranges.c", r"""extern int missing;
int backing[10]={11,22,33,44,55};
int *p[8000]={[0 ... 7999]=&backing[2],[20 ... 28]=&backing[1],[22 ... 26]=0,[88]=&missing,[88]=&backing[0]};
int main(void){
    for(int i=0;i<8000;i++){
        if(i>=22 && i<=26) {if(p[i])return 1;}
        else if(p[i]!=&backing[i==88?0:i>=20 && i<=28?1:2])return 2;
    }
    return 0;
}
""")
    # Interleave individual replacements with overlapping ranges. Also
    # construct the expected final array independently of the C compilers.
    rng = random.Random(13842)
    writes, result = [], [0] * 317
    for i in range(200):
        lo = rng.randrange(len(result))
        hi = rng.randrange(lo, min(len(result), lo + 31)) if i % 4 else lo
        value = rng.randrange(-32768, 32768)
        result[lo:hi+1] = [value] * (hi-lo+1)
        writes.append(f"[{lo} ... {hi}]={value}" if hi != lo else f"[{lo}]={value}")
    init = ",".join(writes)
    unit = source("overlap.c", f"""
static short a[317]={{{init}}};
static short expected[]={{{','.join(map(str, result))}}};
int main(void) {{
    volatile short b[317]={{{init}}};
    for(int i=0;i<317;i++) if(a[i]!=expected[i] || b[i]!=expected[i]) return 1;
    return 0;
}}
""")
    run(*CLANG, "-std=gnu99", data, "-o", "table-clang")
    expected = run("./table-clang").stdout
    for opt in ("-O0", "-O1"):
        cc = [*CC, "-std=gnu99", opt]
        run(*cc, data, "-o", "table")
        assert run("./table").stdout == expected
        run(*cc, effects, "-o", "range-effects")
        run("./range-effects")
        run(*cc, unit, "-o", "overlap")
        run("./overlap")
        run(*cc, "-c", ptrs)
        relocs = run("xcrun", "otool", "-rv", "ranges.o").stdout
        offsets = [int(n, 16) for n in re.findall(r"(?m)^([0-9a-f]+).*UNSIGND.*_backing$", relocs)]
        assert offsets == [40 + 8*i for i in reversed(range(8000)) if not 22 <= i <= 26]
        assert "_missing" not in run("xcrun", "nm", "-uj", "ranges.o").stdout
        run(*CLANG, "ranges.o", "-o", "ranges")
        run("./ranges")
    run(*CC, "-std=c99", "-c", data, fails=True)
    for code in ("int a[4]={[3 ... 1]=9};", "int a[4]={[0 ... 4]=1};",
                 "int a[]={[1 ... 2 ... 3]=4};", "int a[4]={[-1 ... 2]=0};",
                 "int f(void){int a[]={[1 ... 524288]=5};return 0;}"):
        run(*CC, "-std=gnu99", "-c", source("range-bad.c", code), fails=True)
    print("ok   GNU range cursors, single evaluation, 200 overlapping writes and 7,995 ordered relocations")


def designated_initializers():
    # Later positional items continue within the selected subobject.
    # The same initializer must infer three elements at both storage durations.
    unit = source("designated.c", r"""
#include <stdio.h>
struct A { int x; long y; };
struct B { struct A p; int a[3]; struct A q; char end; };
struct B stat[] = { [2].p.y = 5, {1,2,3}, {88,7}, 8, [0].a[1]=9,10, [1].q.x=20,30,40, [0].p.y=55 };
int g[] = { [4] = 7, 18, [1] = 2, 3, 4, [1] = 11 };
int n = sizeof(g);
void show(struct B *b){
    for(int i=0;i<3;++i) printf("%d %ld | %d %d %d | %d %ld %d\n", b[i].p.x, b[i].p.y,b[i].a[0],b[i].a[1],b[i].a[2],b[i].q.x,b[i].q.y,b[i].end);
}
int main(){
    struct B local[] = { [2].p.y = 5, {1,2,3}, {88,7}, 8, [0].a[1]=9,10, [1].q.x=20,30,40, [0].p.y=55 };
    static int h[] = { [sizeof local / sizeof(struct B)] = 42, [1] = 9 };
    int k[] = { [4] = 7, 18, [1] = 2, 3, 4, [1] = 11 };
    if (sizeof stat != sizeof local || sizeof stat != 3 * sizeof(struct B)) return 1;
    show(stat); show(local);
    for (int i=0;i<sizeof(g)/sizeof(*g);++i) printf("%d %d\n", g[i], k[i]);
    printf("%d %lu %lu %d %d\n", n,sizeof k, sizeof h,h[1],h[3]);
}
""")

    run(*CC, "--repeat", "2", unit, "-o", "designated")
    run(*CLANG, "-O2", unit, "-o", "reference")
    assert run("./designated").stdout == run("./reference").stdout

    # Replacing a whole subobject clears previously specified fields.
    # A superseded external address must leave no unresolved symbol.
    unit = source("overrides.c", r"""
#include <stdio.h>
struct P { const char *s; int i; };
struct R { char line[10]; struct P p; int bins[3]; };
extern int missing;
int known;
int *relocs[] = { [9] = &known, [4] = &missing, [1] = &known, [4] = 0, [7] = &known, [0] = &known };
#define T { .p.s = "old", .p = {.i=7}, .bins = {1,2,3}, .bins = {[1] = 9}, .line="longer", .line="ok" }
struct R stored = T;
int main(void) {
  struct R local = T;
  static struct R inner = T;
  struct R *a[] = {&stored, &local, &inner};
  for(int i=0;i<3;++i) {
      struct R *p=a[i];
      printf("%s %d %d %d %d %d %d\n", p->line, p->line[4], !p->p.s, p->p.i, p->bins[0], p->bins[1], p->bins[2]);
  }
  return relocs[4] != 0 || relocs[7]!=&known;
}
""")

    run(*CC, "-c", unit)
    undefined = run("nm", "-u", "overrides.o").stdout
    assert "_missing" not in undefined, undefined
    run(*CLANG, "overrides.o", "-o", "overrides")
    run(*CLANG, "-O2", unit, "-o", "reference")
    assert run("./overrides").stdout == run("./reference").stdout == "ok 0 1 7 0 9 0\n" * 3
    print("ok   nested designators, positional continuation, inferred array bounds and overridden relocations")


def static_compound_literals():
    definitions = source("constant-literals.c", r"""struct Table {
    int n;
    const int *p;
    int *q;
    const char *name;
};
enum Kind { One=1, Two=2, Three=3 };
#define KINDS(...) ((const enum Kind[]){__VA_ARGS__, 0})
const enum Kind *const kinds=KINDS(One,Two,Three);
const enum Kind *const second=KINDS(Three,One)+1;
int *direct=&(int){31}, *interior=&((int[]){1,2,42,4})[2];
int (*matrix)[3]=(int[][3]){{1,2,3},[2]={4,5,6}};
int (*whole)[3]=&(int[3]){5,8,13};
const char *text=(const char[]){"apple"};
int total = sizeof (int[]){1,2,3,4} + sizeof((int[]){[6]=7});
struct Table *mutable=&(struct Table){
    .n=2, .p=(const int[]){[3]=7,[0]=5},
    .q=&(int){42}, .name="before"
};
int *field=&((struct Table){.n=13}).n;
struct Table *tables[]={
    &(struct Table){3,(int[]){1,3,5},&(int){11},"first"},
    &(struct Table){.n=5,.p=(const int[]){7,9},.q=(int[]){12,13},.name="second"}
};
struct Nest {const struct Table *p;};
const struct Nest *nests=(const struct Nest[]){
    {&(const struct Table){41,(int[]){101,202},&(int){303},"inside"}},
    {&(const struct Table){43,(const int[]){99},&(int){404},"other"}}
};
int *different[] = {&(int){1}, &(int){1}, &(int){0}};
int change(void){return ++*direct + ++*tables[1]->q + ++*different[0];}
""")
    main = source("constant-main.c", r"""#include <string.h>
struct Table { int n; const int *p; int *q; const char *name; };
enum Kind { One=1, Two=2, Three=3 };
struct Nest { const struct Table *p; };
extern const enum Kind *const kinds, *const second;
extern int *direct,*interior,*field,*different[],total;
extern int (*matrix)[3];
extern int (*whole)[3];
extern struct Table *mutable,*tables[];
extern const struct Nest *nests;
extern const char *text;
int change(void);
int main(void){
    if (kinds[2]!=Three || kinds[3]!=0 || second[0]!=One || second[-1]!=Three) return 1;
    if (*direct!=31 || *interior!=42 || interior[-1]!=2 || *field!=13 || total!=44) return 2;
    if (matrix[0][1]!=2 || matrix[1][1]!=0 || matrix[2][2]!=6 || (*whole)[1]!=8) return 3;
    if (strcmp(text,"apple") || mutable->n!=2 || mutable->p[3]!=7 || *mutable->q!=42) return 4;
    if (tables[0]->p[2]!=5 || strcmp(tables[1]->name,"second") || tables[1]->q[1]!=13) return 5;
    if (nests[0].p->p[1]!=202 || *nests[1].p->q!=404 || strcmp(nests[0].p->name,"inside")) return 6;
    if (different[0]==different[1] || *different[2]!=0 || change()!=47) return 7;
    return *direct!=32 || *tables[1]->q!=13 || *different[1]!=1;
}""")
    for compiler, suffix in ((CC, "mc"), (CLANG, "clang")):
        for name, path in (("definitions", definitions), ("main", main)):
            run(*compiler, "-c", path, "-o", f"compound-{name}-{suffix}.o")
    exports = [run("xcrun", "nm", "-gjU", f"compound-definitions-{cc}.o").stdout.split()
               for cc in ("mc", "clang")]
    assert sorted(exports[0]) == sorted(exports[1])
    for caller in ("mc", "clang"):
        for callee in ("mc", "clang"):
            run(*CLANG, f"compound-main-{caller}.o", f"compound-definitions-{callee}.o", "-o", "constant-literals")
            run("./constant-literals")
    print("ok   file-scope literals, nested static relocations, inferred rows and distinct writable identities")


def compound_literals():
    program = source("compound.c", r"""
#include <string.h>
typedef struct {double x, y;} Pair;
typedef struct {char label[8]; Pair pos; unsigned tag:5; int delta:5; int data[4];} Item;
typedef int Row[5];
static int calls;
static int tick(void) { return ++calls; }
static Pair add(Pair a, Pair b) { return (Pair){a.x+b.x,a.y+b.y}; }
static int verify(int a,int b,int c,int d,int e,int f,int g,int h,Item v, int *p) {
    return a+b+c+d+e+f+g+h == 36 && !strcmp(v.label,"payload") && v.tag == 19 &&
           v.pos.x == 1.5 && v.pos.y == -4.5 && v.data[2] == 17 && p[0] == 6 && p[2] == 4;
}
int main(void) {
    Pair p = add((Pair){1.5, 2.5}, (Pair){.y=4.0, .x=3.0});
    if (p.x != 4.5 || p.y != 6.5) return 1;
    int n = 0;
    int *prev = 0, *current = 0;
again:
    prev = current;
    current = &(int){++n};
    if (n < 3) goto again;
    if (current != prev || *prev != 3 || ++(int){2} != 3) return 2;
    Pair *q = &(Pair){.y = tick()};
    Pair *r = &(Pair){tick()};
    if (q == r || q->x || q->y != 1 || r->x != 2 || r->y) return 3;
    (q->x = (Pair){4,5}.y);
    if (q->x != 5 || (Pair){3,2}.x++ != 3) return 4;
    if (sizeof (Pair){tick(),tick()}.x != 8 || sizeof (int[]){[9]=tick()} != 40 ||
        sizeof ((Item){.label="abc",.pos=(Pair){tick()}}).label != 8 || calls != 2) return 5;
    int *a = (int[]){[4]=7, [1]=8, 9};
    if (a[0] || a[1] != 8 || a[2] != 9 || a[3] || a[4] != 7) return 6;
    if ((Row){[2]=7}[2] != 7 || (int[4]){3,4,5}[3]) return 7;
    char small[] = {"hi"};
    if (sizeof small != 3 || strcmp(small,"hi") || strcmp((char[]){"a" "bc"},"abc")) return 8;
    if (!verify(1,2,3,4,5,6,7,8,(Item){.label="payload",.pos=(Pair){1.5,-4.5},
                .data[2]=17,.tag=19},(int[]){6,5,4})) return 9;
    Item items[] = {[2]=(Item){.label="row",.pos=(Pair){.x=1},.tag=9,.delta=-5},
                    [0].data[3]=(int[]){[2]=5}[2], [1].pos=(Pair){7,8}};
    if (sizeof items != sizeof(Item)*3 || strcmp(items[2].label,"row") || items[2].pos.y ||
        items[2].tag != 9 || items[2].delta != -5 || items[0].data[3] != 5 ||
        items[1].pos.y != 8 || items[1].tag || items[0].pos.y || items[0].data[0]) return 10;
    Item j = (Item){.pos = {1,2}, .label = {"ab"}, .data = {4,5}, .data[1] = 8};
    if (j.data[0] != 4 || j.data[1] != 8 || j.pos.y != 2 || strcmp(j.label,"ab")) return 11;
    if ((0 && (int){tick()}) || (1 ? (int){42} : (int){tick()}) != 42 || calls != 2) return 12;
    return 0;
}
""")
    for cc in (CLANG, CC):
        run(*cc, program, "-o", "compound")
        run("./compound")
    print("ok   block compound literals, lvalue lifetime, nested calls, inferred arrays and sparse initializers")


def designated_matrix():
    rng = random.Random(201905)
    code = """#include <stdio.h>
typedef struct { int a[4]; int b; } Row;
unsigned long hash(Row *a, unsigned long n) {
    unsigned long h = n;
    for (unsigned i = 0; i < n / sizeof(Row); ++i) {
        for (int j = 0; j < 4; ++j) h = h * 31 + a[i].a[j];
        h = h * 31 + a[i].b;
    }
    return h;
}
"""
    calls = []
    for n in range(128):
        elements = []
        for j in range(12):
            k, m = rng.randrange(7), rng.randrange(3)
            x = rng.randrange(-10000, 10000)
            elements.append(rng.choice([
                f"[{k}].a[{m}]={x},{x+1}", f"[{k}].b={x}",
                f"[{k}].a={{[{m}]={x}}}", f"[{k}]={{.b={x}}}",
                f"[{k}].a[3]={x},{x+1}",
            ]))
        values = ",".join(elements)
        code += f"static Row g{n}[]={{"
        code += " " * ((n - len(code)) % 128)
        code += values + "};\n"
        code += f"void f{n}(void){{ Row a[]={{"
        code += " " * ((127 - n - len(code)) % 128)
        code += values + "};\n"
        code += f"static Row b[]={{{values}}};\n"
        code += f'printf("%lu %lu %lu\\n", hash(g{n}, sizeof g{n}), hash(a, sizeof a), hash(b, sizeof b));}}\n'
        calls.append(f"f{n}();")
    code += """int main(void) {
        enum { LAST = 2047 };
        volatile unsigned char a[LAST + 1] = {[sizeof a - 1] = 3, [0] = 7, [50] = 99};
        static int b[] = {[sizeof a / (LAST + 1)] = 8, [0] = 5};
        if (sizeof b != 8 || b[1] != 8 || a[0] != 7 || a[50] != 99 || a[LAST] != 3) return 1;
        for (int j = 1; j < LAST; ++j) if (j != 50 && a[j]) return 2;
    """ + "".join(calls) + "return 0;}\n"
    unit = source("matrix.c", code)
    run(*CC, "--repeat", "2", unit, "-o", "matrix")
    run(*CLANG, unit, "-o", "matrix_ref")
    result = run("./matrix").stdout.splitlines()
    assert len(result) == 128 and all(len(set(line.split())) == 1 for line in result)
    assert result == run("./matrix_ref").stdout.splitlines()
    print("ok   1,536 reordered and repeated designators at all 128 chunk offsets match Clang")


def array_parameter_bounds():
    # A prototype must not emit calls or imports. The matching definition
    # evaluates its own expressions exactly once on entry.
    unit = source("parameter_sizes.c", r"""
#include <stdio.h>
enum { N = 21 };
int absent(int);
int adjust(int n, int a[restrict absent(n)], const int b[*]);
int sum(int x, int a[1 + x]);
int sum(int x, int a[1 + x]) { return a[x] + sizeof a; }
int calls;
int counted(int n) { ++calls; return n; }
int adjust(int N, int a[restrict static counted(N)], const int b[static N++]) {
    int local[2*N+3];
    local[N]=a[N-2]+b[N-2];
    return local[N]+N+sizeof a+sizeof b;
}
int shadow(int N, int a[N]) { return a[N-1]; }
int mixed(int *p, int a[*p], int (*cb)(int), int b[cb(*p)]) {
    return a[0]+b[*p-1];
}
int main(void) {
    int x[4]={1,2,3,4}, y[4]={5,6,7,8};
    int k=4;
    int r=adjust(k,x,y);
    int s=mixed(&k,x,counted,y);
    printf("%d %d %d %d %d\n",calls,r,s,sum(3,x),shadow(k,y));
}
""")
    run(*CC, "-c", unit)
    assert "_absent" not in run("nm", "-u", "parameter_sizes.o").stdout
    run(*CLANG, "parameter_sizes.o", "-o", "sizes")
    run(*CLANG, unit, "-o", "sizes_ref")
    assert run("./sizes").stdout == run("./sizes_ref").stdout == "2 33 9 12 8\n"
    print("ok   runtime array parameter bounds, prototype-only expressions and side effects on entry")


def prototype_bounds():
    # A repeated declaration can have different parameter names and
    # expressions each time. File and block scopes are independent.
    code = r"""
int initialized = 20;
int absent(int);
int declared(int rows, int cols, int a[rows], int b[absent(cols)], int c[rows + b[0]]);
int declared(int m, int n, int x[absent(m)], int y[m+n], int z[y[0]]);
int unnamed(int n, int [n], int [static n+1]);
int declared(int a, int b, int *x, int *y, int *z) {
    return a + b + *x + *y + *z;
}
int main(void) {
    int count = initialized;
    int data[2] = {1, 2};
    extern int other(int n, int buf[n + count++]);
    int missing(int buf[absent(count)]);
    switch (count) {
        case 20: {
            extern int again(int a[count], int b[a[0]]);
            ++count;
            break;
        }
        default: return 2;
    }
    return count != 21 || declared(1, 2, data, data, data) != 6;
}
"""
    unit = source("prototype_bounds.c", code)
    run(*CC, "-c", "--repeat", "2", unit)
    imports = run("nm", "-u", "prototype_bounds.o").stdout
    for name in ("_absent", "_other", "_missing", "_again"):
        assert name not in imports, imports
    run(*CLANG, "prototype_bounds.o", "-o", "prototype_bounds")
    run(*CLANG, unit, "-o", "prototype_bounds_ref")
    run("./prototype_bounds")
    run("./prototype_bounds_ref")
    print("ok   repeated and unnamed prototype bounds, block locals, nested switches and discarded calls")


def mixed_calls(name):
    """Compile the caller and provider independently and link every pair."""
    path = ROOT / "tests" / (name + ".c")
    tools = {"clang": CLANG, "plain": [*CC, "-O0"], "optimized": [*CC, "-O1", "-g"]}
    for tag, compiler in tools.items():
        run(*compiler, "-c", path, "-o", tag + "-caller.o")
        run(*compiler, "-c", "-DPROVIDE", path, "-o", tag + "-provider.o")
    expected = None
    for caller in tools:
        for provider in tools:
            run(*CLANG, caller + "-caller.o", provider + "-provider.o", "-o", name)
            actual = run("./" + name).stdout
            if expected is None:
                expected = actual
            assert actual == expected, (name, caller, provider)
    return expected


def unprototyped_calls():
    output = mixed_calls("unprototyped")
    assert output.splitlines() == [f"{n} -3999935992 60 41 {123 + 6*n} 92" for n in range(64)]
    declarations = source("prototypes.c", r"""
#include <stdio.h>
typedef int Value;
typedef int Callback();
typedef int Strict(int);
typedef int (*Runner)(int cb(int), int);
typedef void Sink(void report(int), int);
static int result;
static int plus();
static int plus(int x) { return x+3; }
static int twice(int);
static int twice();
static int twice(int x) { return 2*x; }
static void save(int x) { result = x; }
static void send(void fn(), int v) { fn(v); }
static int apply(int(Value), int);
static int apply(int (cb)(int), int x) { return cb(x); }
static int dispatch(int run(int cb(), int), Callback fn, int x) { return run(fn,x); }
static int combine(int (), int(int));
static int combine(int left(), int right(int)) { return left((short)7)+right(8); }
int main(void) {
    Runner run = apply;
    Sink *report = send;
    Strict *a = plus;
    Callback *b = twice;
    Callback *const *c = &a;
    Strict *volatile *d = &b;
    int putchar();
    if ((*(1 ? c : &a))(5)!=8 || (*d)(11)!=22) return 1;
    report(save, dispatch(run,a,1)+combine(b,plus));
    printf("%d %d %d", result, (1 ? a : b)(4), (0 ? b : a)(5));
    putchar((unsigned char)'\n');
    return 0;
}
""")
    for tool in (CLANG, [*CC, "-O0"], [*CC, "-O1"]):
        run(*tool, declarations, "-o", "prototypes")
        assert run("./prototypes").stdout == "29 7 8\n"
    # Repeating a callback as three parameters at each level creates
    # exponentially many paths to the same small set of signature pairs.
    graph = ["typedef int (*U0)();", "typedef int (*P0)(int);", "typedef int (*Q0)(short);"]
    for i in range(85):
        for t in "UPQ":
            graph.append(f"typedef int (*{t}{i+1})({t}{i},{t}{i},{t}{i});")
    graph.extend(['_Static_assert(__builtin_types_compatible_p(U85,P85), "int");',
                  '_Static_assert(!__builtin_types_compatible_p(U85,Q85), "short");'])
    run(*CC, "-c", source("callback-tree.c", "\n".join(graph)))

    # The fixed signature table has 32 slots. Default argument promotions
    # apply to the actual arguments all the way to the expression limit.
    for count, callee in ((128, "wide"), (127, "ptr")):
        params = ", ".join(f"{'int' if i % 2 else 'double'} v{i}" for i in range(count))
        checks = " || ".join(f"v{i} != {i if i % 2 else i + 0.25}" for i in range(count))
        actuals = ", ".join(f"(signed char){i}" if i % 2 else f"{i}.25f" for i in range(count))
        provider = source("many.c", f"int wide({params}) {{ return {checks}; }}")
        caller = source("promote.c", "extern int wide(); int (*ptr)() = wide;\n"
                        f"int main(void) {{ return {callee}({actuals}); }}")
        run(*CLANG, "-c", provider)
        for tool in (CLANG, [*CC, "-O0"], [*CC, "-O1", "-g"]):
            run(*tool, caller, "many.o", "-o", "promote")
            run("./promote")
    print("ok   non-prototype calls, adjusted function parameters, register and stack arguments in nine mixed builds")


def identifier_parameters():
    output = mixed_calls("identifier_parameters")
    expected = [f"{n} 134217755 {-158 + 6*(n&1)} 55 {n + (459 if n&1 else 455)}" for n in range(80)]
    assert output.splitlines() == expected, output[:160]

    # Spread the first semicolon across every possible position in a
    # chunk. A candidate following it can be the first header in the
    # next chunk. Keep the following block and file declarations visible.
    body = "static int inc(int n){return n+1;}\n"
    checks = []
    for k in range(128):
        head = f"int test{k}(a,b,c) register unsigned char a"
        body += " " * ((k - len(body) - len(head)) % 128)
        body += head + "; float b; int c(int); { static int n=3; return a+n+c((int)b); }\n"
        body += f"int after{k}={k+1};\n"
        checks.append(f"if (test{k}({k+257},5.75,inc)!=after{k}+9) return {k+1};")
    body += "int main(void) {\n" + "\n".join(checks) + "\nreturn 0;\n}\n"
    path = source("identifier-offsets.c", body)
    for tool in (CLANG, [*CC, "-O0"], [*CC, "-g"]):
        run(*tool, path, "-o", "identifier-offsets")
        run("./identifier-offsets")

    # C99 6.9.1p10 and 6.3.1.2 require a comparison against zero.
    # Some versions of Apple Clang truncate to the low bit in the older
    # definition form. Use a normal assignment as the independent oracle.
    function = source("truth.c", r"""
#include <stdio.h>
#ifdef ASSIGN
static int truth(int v) { _Bool b = v; return b; }
#else
static int truth(b) _Bool b; { return b; }
#endif
int main(void){
    printf("%d%d%d%d%d%d\n",truth(0),truth(1),truth(2),truth(255),truth(256),truth(-4));
    return 0;
}
""")
    for tool in ([*CLANG, "-DASSIGN"], [*CC, "-O0"], [*CC, "-O1"]):
        run(*tool, function, "-o", "truth")
        assert run("./truth").stdout == "011111\n"
    print("ok   C99 identifier-list definitions, 128 chunk offsets and nine mixed caller and provider builds")


def dynamic_rows():
    output = mixed_calls("dynamic_rows")
    assert len(output.splitlines()) == 126
    print("ok   126 variable shapes, row and plane pointers, nested casts and sizeof effects in nine mixed builds")


def variable_typedefs():
    output = mixed_calls("vla_typedef")
    expected = []
    for h in range(1, 10):
        for w in range(1, 40, 2):
            total = sum(103 * i + 2 * j for i in range(h) for j in range(w))
            expected.append(f"{h} {w} {total} {103*(h-1) + 2*(w-1)}")
    assert output.splitlines() == expected

    # A backward goto re-enters the typedef and evaluates its bound again.
    # The 4 GiB shape is a type alone. Allocating it on the stack would fail.
    functions = [r"""
static int count;
static int value(int n) { ++count; return n; }
static int loop(int n, unsigned long big) {
    typedef double Huge[big];
    unsigned char alive[n];
    alive[n-1] = 71;
    if(sizeof(Huge) != 4294967296UL || sizeof(Huge*) != 8) return 1;
    int i = 0;
again: ;
    typedef int T[value(++i)], U[sizeof(T)];
    T a, b;
    U c;
    a[i-1] = i;
    b[0] = a[i-1];
    if(sizeof(a) != 4*i || sizeof b != sizeof(T) || sizeof(c) != 16*i ||
       sizeof(T[3]) != 12*i || b[0] != i || count != i) return 2;
    if (i < n) goto again;
    return alive[n-1] != 71;
}
"""]
    main = ["int main(void){if(loop(128, 1UL<<29)) return 1;"]
    for rank in range(1, 9):
        bounds = "".join("[n]" if i % 2 == 0 else "[2]" for i in range(rank))
        indices = "[1]" * rank
        functions.append(f"""
int rank{rank}(int n){{
    typedef short T{bounds};
    typedef T *P;
    ++n;
    T x;
    P p = &x;
    (*p){indices} = 19;
    return sizeof(T) != {2 << rank} || sizeof x != sizeof(T) ||
           sizeof(*p) != sizeof(T) || x{indices} != 19 || (p+1)-p != 1;
}}
""")
        main.append(f"if(rank{rank}(2)) return {rank+1};")
    unit = source("vla-scope.c", "".join(functions + main) + "return 0;}")
    for tool in (CLANG, CC + ["-O0"], CC + ["-O1", "-g"]):
        run(*tool, unit, "-o", "vla-scope")
        run("./vla-scope")
    for body, message in (
        ("goto x;typedef char R[n];x:;", "jump enters"),
        ("switch(n){typedef char R[n];case 0:break;}", "jump enters"),
        ("typedef int R[n];goto x;R *p;x:;", "jump enters"),
        ("goto x;typedef int (*P)[n];x:;", "jump enters"),
        ("typedef int R[n];goto x;typedef R *P;x:;", "jump enters"),
        ("typedef int R[n];R a={0};", "initializer"),
        ("typedef int R[n];(void)(R){0};", "initializer"),
        ("typedef int R[n];static R a;", "unsupported type"),
        ("typedef int R[n];extern R a;", "unsupported type"),
        ("typedef int R[n];struct S{R a;};", "typed fields"),
        ("typedef int R[n];typedef int R[n];", "conflicting"),
        ("typedef int R[n];static int x=sizeof(R);", "constant initializer"),
        ("typedef int R[n];const R a;a[0]=1;", "modifiable"),
        ("typedef int R[unknown];", "unknown variable"),
        ("typedef int R[n]" + "[2]" * 8 + ";", "row type limit"),
        ("typedef int R[n];" + "".join(f"typedef R V{i};" for i in range(64)), "row type limit"),
    ):
        unit = source("invalid.c", "void f(int n){" + body + "}")
        err = run(*CC, "-c", unit, fails=True).stderr
        assert message in err, (body, err)
    print("ok   180 variable typedef shapes in nine mixed builds, ranks 1 to 8, jumps and a 4 GiB type")


def row_ranks():
    # Keep the per-file table below its 256 distinct row types while
    # varying which subset of the dimensions needs runtime strides.
    units, main, calls = [], ["#include <stdio.h>"], []
    types = ("char", "signed char", "short", "unsigned", "long", "long long", "double", "float")
    for rank in range(2, 9):
        masks = {0, 1 << (rank - 1)}
        masks.update((1 << j) - 1 for j in range(1, rank + 1))
        masks.update(random.Random(rank).sample(range(1 << rank), min(1 << rank, 16)))
        cases = []
        for mask in sorted(masks):
            idx = len(calls)
            typ = types[idx % len(types)]
            sizes = [2 + (idx + j) % 2 for j in range(rank)]
            dims = [f"[d{j}]" if mask >> j & 1 else f"[{n}]" for j, n in enumerate(sizes)]
            indices = [f"[{n-1}]" for n in sizes]
            row, last = "".join(dims[1:]), "".join(indices)
            main.append(f"unsigned long shape{idx}(int);")
            calls.append(f'printf("{rank} {mask} %lu\\n", shape{idx}(2));')
            code = [f"unsigned long shape{idx}(int b) {{"]
            code.extend(f"int d{j}=b+{n-2};" for j, n in enumerate(sizes))
            code += [f"{typ} a{''.join(dims)};", f"a{last}={20 + idx % 90};", "void *v=a;",
                     f"unsigned long s=(({typ} (*){row})v){last};", "int seen=0;"]
            for k in range(rank):
                item = "a" + "".join(indices[:k])
                code.append(f"s=s*19+sizeof {item}+sizeof({typ}{''.join(dims[k:])});")
                code.append(f"s+=(&{item}+1)-&{item}; s+=({item}+1)-{item};")
                if k:
                    code.append("s+=sizeof a[seen++]" + "[0]" * (k-1) + "; seen%=2;")
            code += [f"{typ} (*p){row}=a;", "++p; s+=sizeof *p+(p-a); p-=1;",
                     "s+=sizeof *p++; return s+(p-a)+seen; }"]
            cases.append("\n".join(code))
        for j in range(0, len(cases), 12):
            units.append(source(f"rank-{rank}-{j}.c", "\n".join(cases[j:j+12])))
    units.append(source("ranks.c", "\n".join(main + ["int main(void) {", *calls, "return 0; }"])))
    expected = None
    for compiler in (CLANG, [*CLANG, "-O2"], [*CC, "-O0"], [*CC, "-O1", "-g"]):
        run(*compiler, *units, "-o", "rank-test")
        actual = run("./rank-test").stdout
        if expected is None:
            assert len(actual.splitlines()) == len(calls)
            expected = actual
        assert actual == expected, compiler
    print(f"ok   {len(calls)} fixed and variable array layouts from two to eight dimensions at both optimization levels")


def variable_array_abi():
    source("stack.h", r"""
#include <stdarg.h>
struct Big { long a, b, c, d; };
struct Pair { int a, b; };
typedef struct Big (*Combine)(int,int,int,int,int,int,int,int,int,int,struct Big);
struct Big combine(int,int,int,int,int,int,int,int,int,int,struct Big);
struct Big work(Combine, int, struct Pair, short, int, long, int, char, char, long, ...);
""")
    caller = source("stack_caller.c", r"""
#include "stack.h"
struct Big combine(int a,int b,int c,int d,int e,int f,int g,int h,int i,int j,struct Big b0) {
    int tmp[a+5];
    tmp[a]=a+b+c+d+e;
    b0.a+=tmp[a]; b0.b+=f+g+h+i+j;
    b0.c=tmp[a]+b0.b; b0.d+=j;
    return b0;
}
int main(void) {
    int n=5000;
    long outer[n];
    outer[n-1]=73;
    struct Pair p={11,17};
    struct Big b=work(combine,n,p,-13,99,457,31,-87,96,299,5L,11L,p);
    if (b.a!=104 || b.b!=146 || b.c!=161 || b.d!=21 || outer[n-1]!=73) return 1;
    return 0;
}
""")
    callee = source("stack_callee.c", r"""
#include "stack.h"
struct Big work(Combine fn,int n,struct Pair p,short a,int b,long c,int d,char e,char f,long g,...) {
    long data[n], fixed[4]={1,2,3,4};
    data[0]=17; data[n-1]=72;
    va_list ap;
    va_start(ap,g);
    long first=va_arg(ap,long);
    int more[n+first];
    more[n+4]=99;
    long second=va_arg(ap,long);
    struct Pair h=va_arg(ap,struct Pair);
    va_end(ap);
    struct Big t={data[0]+data[n-1],more[n+4]+fixed[2]+fixed[3],0,second};
    if (p.a!=h.a || p.b!=h.b || first!=5 || a!=-13 || b!=99 || c!=457 || d!=31 ||
        e!=-87 || f!=96 || g!=299 || sizeof more!=(n+5)*sizeof(int)) t.a=-1;
    {
        struct Big values[n];
        values[n-1]=fn(1,2,3,4,5,6,7,8,9,10,t);
        if (values[n-1].a==104) return values[n-1];
    }
    return t;
}
""")
    run(*CC, "-c", caller, callee)
    for a, b in [(caller, callee), ("stack_caller.o", callee), (caller, "stack_callee.o"),
                 ("stack_caller.o", "stack_callee.o")]:
        run(*CLANG, a, b, "-o", "array_abi")
        run("./array_abi")
    print("ok   dynamic stack frames, variadics, indirect calls, packed stack arguments and struct results with Clang")


def variable_arrays():
    # One live outer array survives every control-flow exit below. A
    # missing stack restore in any loop would consume hundreds of MiB.
    unit = source("variable.c", r"""
#include <stdio.h>
static int calls;
static int count(int n) { ++calls; return n; }
struct Cell { char b[3]; };
int check(int n) {
    int original=n;
    volatile int length=n;
    int dynamic[length];
    length=1;
    if (sizeof dynamic != original * sizeof(int)) return 8;
    volatile unsigned char a[count(n++)], b[sizeof a + 1];
    int c[(n+3)*2], d[1 ? 4 : n];
    struct Cell cells[n];
    int first = 42;
    int *refs[n];
    int size[sizeof *refs];
    int mirror[sizeof(c[0])];
    static int fixed = sizeof *a + sizeof *cells + sizeof *refs;
    if (calls != 1 || sizeof a != original || sizeof b != n || sizeof c != (n+3)*8) return 1;
    if (sizeof d != 16 || sizeof cells != 3*n || sizeof refs != 8*n || sizeof size != 32) return 2;
    if (sizeof(0, a) != 8 || sizeof mirror != 16 || fixed != 12) return 3;
    for (int i=0; i<n; ++i) {
        if (i<original) a[i]=i+2;
        b[i]=original-i;
        c[i]=i*i;
        cells[i].b[2]=i;
        refs[i]=&first;
    }
    for (int i=0; i<original; ++i) {
        if (a[i]+b[i]!=original+2 || c[i]!=i*i || cells[i].b[2]!=i || *refs[i]!=42) return 4;
    }
    n=1;
    return sizeof a!=original || sizeof cells!=3*(original+1) || calls!=1;
}
int loops(int n, int runs) {
    int a[n];
    a[0]=11;
    a[n-1]=97;
    int j=0, total=0;
again:
    if (j<runs) {
        int b[n];
        b[0]=17; b[n-1]=5;
        int same=0;
inner:
        if (!same++) goto inner;
        ++j;
        total+=b[0]+b[n-1];
        goto again;
    }
    int k=0;
    for (int p[n]; k<runs; ++k) {
        if (k==0) p[n-1]=19;
        short q[n];
        q[n-1]=3;
        if (k%2) continue;
        switch (k%4) {
        case 0: {
            int temp[n];
            temp[0]=5;
            total+=temp[0];
            break;
        }
        default: continue;
        }
        total+=p[n-1]+q[n-1];
    }
    for (int i=0; i<runs; ++i) {
        do {
            int r[n];
            r[0]=3;
            total+=r[0];
            if (i%2) break;
            continue;
        } while (0);
    }
    if (total!=runs*25+runs/4*27) return 5;
    return a[0]!=11 || a[n-1]!=97;
}
int recur(int n) {
    if (!n) return 0;
    int a[n*3072+3];
    a[0]=n; a[n*3072+2]=n;
    int sub=recur(n-1);
    return sub+a[0]+a[n*3072+2];
}
int shadow(int n) {
    int a[n];
    {
        int a[sizeof a+1];
        if (sizeof a!=4*(4*n+1)) return 7;
    }
    return sizeof a!=4*n;
}
int main(void) {
    printf("%d %d %d %d\n",check(37),loops(4097,8192),recur(6),shadow(31));
    return 0;
}
""")
    run(*CC, "--repeat", "2", unit, "-o", "variable")
    run(*CLANG, unit, "-o", "variable_ref")
    assert run("./variable").stdout == run("./variable_ref").stdout == "0 0 42 0\n"
    print("ok   variable array sizes and lifetime across goto, case, break, continue, recursion and shadowing")


def array_expressions():
    source("bounds.h", r"""
#pragma once
#define COUNT(a) (sizeof(a) / sizeof((a)[0]))
#define SLOTS(n) ((n) * 2 + 1)
enum { N = 3, SMALL = N > 1 ? N - 1 : 1 };
typedef unsigned short Cell;
typedef Cell Row[SLOTS(N)], Pair[sizeof(Cell)];
typedef struct Grid {
    Row first;
    Cell second[sizeof(Row) / sizeof(Cell)], flags[(1U << SMALL) - 1];
    char label[sizeof("a" "bc") + ('b' - 'a')];
} Grid;
extern int data[SLOTS(N)];
int read_at(int, int[2 * N + 1], Cell[(unsigned char)259]);
int multi(int[], int[1 + N], int, int[COUNT(data)], Cell[2]);
""")
    unit = source("bounds.c", r"""
#include "bounds.h"
int data[1 + (N << 1)] = {1, 2, 3, 4, 5, 6, 7};
char mirror[COUNT(data)];
static char banner[sizeof("Hi") - 1] = "Hi";
Grid grid[!0 && (0 || SMALL) ? 2 : 1 / 0];
int *last = &data[sizeof(mirror) - 1];
int read_at(int pos, int a[sizeof(pos) + N], Cell b[sizeof(a) / 4 + 1]) {
    return a[pos] + b[pos] + sizeof a + sizeof b;
}
int local(int arg) {
    Row values = {10, 11, 12};
    int copy[COUNT(values)] = {20, 21, 22};
    static int hold[sizeof copy / sizeof copy[0] + 1] = {7, 8};
    char note[sizeof(grid[0].label) + sizeof(char *)] = "ok";
    int sum = sizeof note + sizeof hold + sizeof copy;
    {
        enum { N = N + 1 };
        int N2[N * (N > 3 ? 2 : 1)];
        sum += sizeof N2;
    }
    {
        int N[(N + 1)] = {5};
        static int b[sizeof N / sizeof(int)];
        sum += sizeof b + N[0];
    }
    for (int cursor[1 + (N == 3)] = {0, 2}; cursor[0] < 3; ++cursor[0])
        sum += copy[cursor[0]] + cursor[1];
    return sum + read_at(arg, data, values) + banner[1];
}
int conversions(void) {
    char a[(unsigned char)257 + (short)65538];
    char b[((1ULL << 40) >> 39) + (0 && 1 / 0)];
    char c[(0xffffffffU + 3U) * 2];
    char d[(int)(0x100000000UL + 3) + (1 ? 4 : 1 << 40)];
    char e[sizeof data / sizeof *data];
    char f[1 ? N : 2147483647 + 2];
    if (sizeof e != 7 || sizeof f != N) return -1;
    return sizeof a * 1000 + sizeof b * 100 + sizeof c * 10 + sizeof d;
}
""")
    harness = source("check_bounds.c", r"""
#include "bounds.h"
#include <assert.h>
extern char mirror[7];
extern Grid grid[2];
extern int *last;
int local(int);
int conversions(void);
int main(void) {
    assert(sizeof(Row) == 14 && sizeof(Pair) == 4 && sizeof(Grid) == 40);
    assert(last == &data[6] && *last == 7 && mirror[6] == 0);
    assert(grid[1].flags[2] == 0 && conversions() == 3247);
    for (int j = 0; j < 3; ++j)
        assert(local(j) == 13+32+28+32+16+5+69+(1+j)+(10+j)+16+'i');
}
""")
    run(*CC, "-c", unit)
    for obj in (unit, "bounds.o"):
        run(*CLANG, harness, obj, "-o", "check_bounds")
        run("./check_bounds")
    print("ok   array expressions in fields, aliases, parameters, globals, locals and block statics match Clang")


def bound_boundaries():
    # Move both the opening bracket and the end of the expression through
    # every position in a chunk. Compare the full objects to literal bounds.
    expressions, literals = "", ""
    for n in range(128):
        prefix = f"int a{n}"
        expressions += prefix + " " * ((n - len(expressions) - len(prefix)) % 128)
        expressions += f"[(({n}ULL << 34) >> 34) % 5 + 2"
        expressions += " " * ((127 - n - len(expressions)) % 128)
        body = f"]={{1,2}};int n{n}(){{return sizeof a{n};}}\n"
        expressions += body
        literals += prefix + f"[{n % 5 + 2}" + body
    run(*CC, "-c", source("bound_expr.c", expressions), source("bound_literal.c", literals))
    assert Path("bound_expr.o").read_bytes() == Path("bound_literal.o").read_bytes()
    print("ok   folded and literal bounds give identical objects at all 128 chunk offsets")


def real_literals():
    rng = random.Random(70061)
    def midpoint(m, k):
        # Exact m / 2**k, one decimal unit below it and another unit
        # above it, with the differing digit past the retained prefix.
        units = m * 5**k * 10**900
        return [str(units + delta) + "e-" + str(k + 900) for delta in (-1, 0, 1)]

    values = ["0.", ".125", "1.e+02", "012.00", "1E0", "9.0e18", "1e-10000000000",
              "1e10000000000", "0x0p0", "0X.8P+1", "0xABC.DEFp-4",
              "0x1.00000000000008p0", "0x1.fffffffffffffp+1023", "0x1p-1074",
              "0x1p-1075", "0x1.00000000000000000000000000001p-1075",
              "1.7976931348623157e308", "2.2250738585072014e-308", "4.9406564584124654e-324",
              "1.1754943508222875e-38", "1.401298464324817e-45", "3.4028234663852886e38"]
    for m, k in [(1, 1075), (3, 1075), (2**53-1, 1075), (2**54-1, 1075),
                 (2**53+1, 53), (2**24+1, 24), (1, 150), (2**24-1, 150)]:
        values.extend(midpoint(m, k))
    for i in range(512):
        width = rng.choice([1, 2, 8, 17, 19, 27, 53, 90])
        digits = str(rng.randrange(10**(width-1), 10**width))
        power = rng.randint(-326, 309) if i%2 else rng.randint(-48, 40)
        values.append(digits[0]+"."+digits[1:]+"e"+str(power))
        values.append("0x" + format(rng.getrandbits(100), "x") + "p" + str(rng.randint(-1177, 930)))

    code = "#define SUFFIX(v,s) v ## s\n"
    refs, harness = [], "#include <stdio.h>\n"
    for j, (kind, suffix) in enumerate([("double",""), ("float","f"), ("long double","L")]):
        code += f"{kind} a{j}[]={{\n"
        for i, v in enumerate(values):
            if i < 128:
                code += " " * ((i - len(code)) % 128)
            code += v + suffix + ",\n"
            refs.append(kind + " " + v + suffix)
        code += "};\n"
        harness += f"extern {kind} a{j}[{len(values)}];\n"
    code += "float pasted[] = {SUFFIX(.5,f), SUFFIX(0x1.8p+1,F)};\n"
    harness += "extern float pasted[2];\nint main(void){\n"
    for name in ("a0","a1","a2","pasted"):
        harness += f"""for(int i=0;i<sizeof {name}/sizeof {name}[0];++i){{
            for(int j=0;j<sizeof {name}[0];++j)printf("%02x", ((unsigned char*)&{name}[i])[j]);
            puts("");
        }}\n"""
    unit = source("real_literals.c", code)
    main = source("dump_reals.c", harness + "return 0;}\n")
    run(*CC, "-c", unit)
    run(*CLANG, unit, main, "-o", "literal_ref")
    run(*CLANG, "real_literals.o", main, "-o", "literal_bits")
    actual = run("./literal_bits").stdout.splitlines()
    expected = run("./literal_ref").stdout.splitlines()
    assert len(actual) == len(expected) == len(refs) + 2
    for label, a, b in zip(refs + [".5f", "0x1.8p+1F"], actual, expected):
        assert a == b, (label, a, b)
    print(f"ok   {len(actual):,} decimal and hex literals, rounding ties, subnormals and chunk offsets match Clang")


def real_arithmetic():
    unit = source("real_ops.c", r"""
#include <stdio.h>
#include <stdint.h>
static double constants[] = {
    -0., 0.0 / -2, -0x1p-1074, 1.0/3, 7.75L / 1.25, 1.25f * -7 + 1.0,
    (double)((1ULL<<63) + 1025), (float)0xffffffffU, (float)-9223372036854775807LL,
    0x1.fffffffffffffp1023 / 2.0, 0x1p-1022 * 0x1p-52, 0x1p-126f / 0x1p23f,
    0x1.fffffep+127f - 0x1p+127f, (float)0x1.000003p0, (_Bool)-0.0, !(-0.0),
    -0.0 ? 3.0 : -2, 0.1f ? -3 : 1.0, -1.0 < -2.0, 0.0 == -0.0, -.25 && -1.0,
    (long)-3.999 + (unsigned)7.9, (signed char)-65.75, (unsigned short)64000.5
};
static unsigned long folded = 0x1.fffffffffffffp63;
enum { Three = (int)3.99 };
static int lengths[(int)2.8];
static int calls;
float tick(float x) { ++calls; return x; }
double choose(int t, float x, unsigned long y) { return t ? x : y; }
double other(int t, float x, long y) { return t ? y : x; }
int compare(double x, double y) {
    return (x == y) | (x != y)<<1 | (x < y)<<2 | (x > y)<<3 | (x <= y)<<4 | (x >= y)<<5;
}
int main(void) {
    for (int i=0; i<sizeof constants / sizeof(double); ++i) printf("%a\n",constants[i]);
    if (folded != UINT64_MAX - 2047 || Three != 3 || sizeof lengths != 8) return 1;
    float f = 1.5f;
    volatile float *p = &f;
    double d = 3.25;
    long double e = -2.5L;
    if ((*p)++ != 1.5f || ++*p != 3.5f || d-- != 3.25 || --e != -3.5L) return 2;
    if ((*p *= 1.5) != 5.25f || (d -= e) != 5.75 || (e /= -2) != 1.75L) return 3;
    if ((*p += tick(.5f)) != 5.75f || *p != d || calls != 1) return 4;
    int n = -7;
    if ((n /= 1.5) != -4 || (n *= 1.75f) != -7 || (n += .6) != -6) return 5;
    double tiny = 0x1p-1074, neg = -0.;
    if (neg || !tiny || (_Bool)neg || !(_Bool)tiny || !!-0.f) return 6;
    if ((neg && tick(f)) || !(tiny || tick(f)) || calls != 1) return 7;
    while (neg) return 8;
    if ((neg ? tick(1) : 3) != 3 || (tiny ? -5 : tick(2)) != -5 || calls != 1) return 9;
    while (tiny) tiny = -0.;
    double values[] = {-1, 0, -0., 1, 1.0/neg, -1.0/neg, neg/neg};
    for (int i=0;i<7;++i) {
        for (int j=0;j<7;++j) printf("%d ",compare(values[i],values[j]));
        printf("%d %d %d\n", !values[i], (_Bool)values[i], values[i] ? 1 : 0);
    }
    unsigned long u = (1UL << 63) + 1025;
    for (int t = 0; t < 2; ++t) printf("%a %a\n", choose(t, f, u), other(t, f, -17));
    printf("%a %a %a %a %a\n", (double)u, (float)u, (float)-1, (double)-1, (float)0xffffffffU);
    printf("%lu %ld %u %d\n", (unsigned long)(double)u, (long)-1.9, (unsigned)4294967295., (int)-2.5f);
    printf("%d %d %d %d\n", (short)-1.5, (unsigned short)65535.99, (signed char)-128.5, (unsigned char)255.99f);
    int len = 7;
    double arr[len];
    for (int i=0;i<len;++i) arr[i] = i * 1.25;
    if (sizeof arr != 56 || &arr[6]-arr != 6 || arr[6] != 7.5) return 10;
    printf("%a %a\n", d + (d - (d + (d * (d - (d + (d * (d - tick(f)))))))), -e);
    return 0;
}
""")
    run(*CLANG, "-ffp-contract=off", unit, "-o", "real_oracle")
    run(*CC, unit, "-o", "real_ops")
    want, got = run("./real_oracle").stdout, run("./real_ops").stdout
    assert got == want, (got, want)
    print("ok   real constants, arithmetic, casts, negative zero, unordered comparisons and short-circuiting")


def real_headers():
    unit = source("math_test.c", r"""
#include <float.h>
#include <math.h>
#include <limits.h>
#include <stdint.h>
#include <stdbool.h>
#include <stdio.h>
#include <math.h>
#if FLT_RADIX != 2 || FLT_MANT_DIG != 24 || DBL_MANT_DIG != 53 || LDBL_MANT_DIG != DBL_MANT_DIG
#error wrong precision
#endif
#if FLT_MIN_EXP != -125 || DBL_MAX_EXP != 1024 || LDBL_DIG != 15 || DECIMAL_DIG != 17
#error wrong limits
#endif
static double values[] = {0.,-0., DBL_MIN / 2, -DBL_MIN, DBL_MAX, HUGE_VAL,-HUGE_VAL, NAN};
static float singles[] = {0.f,-0.f, FLT_MIN / 2,-FLT_MIN, FLT_MAX, INFINITY,-HUGE_VALF,NAN};
static int calls;
static double pick(int i) { ++calls; return values[i]; }
int main(void) {
    int folded[] = {fpclassify(-0.), fpclassify(0x1p-149F), isfinite(HUGE_VALL), signbit(-0.0L),
                    isnan(NAN), isinf(-HUGE_VAL), isnormal(LDBL_MIN)};
    int classes[] = {FP_ZERO,FP_ZERO,FP_SUBNORMAL,FP_NORMAL,FP_NORMAL,FP_INFINITE,FP_INFINITE,FP_NAN};
    for (int i=0;i<8;++i) {
        if (fpclassify(pick(i)) != classes[i] || fpclassify(singles[i]) != classes[i]) return 1;
        if (isnan(values[i]) != (i==7) || !!isinf(singles[i]) != (i==5 || i==6)) return 2;
        if (!!signbit(values[i]) != (i==1 || i==3 || i==6) || !!signbit(singles[i]) != !!signbit(values[i])) return 3;
        if (!!isfinite(values[i]) != (i<5) || !!isnormal(singles[i]) != (i==3 || i==4)) return 4;
    }
    if (calls != 8 || folded[0] != FP_ZERO || folded[1] != FP_SUBNORMAL || folded[2] ||
        !folded[3] || !folded[4] || !folded[5] || !folded[6]) return 5;
    if (nextafterf(1,2) - 1 != FLT_EPSILON || nextafter(1,2) - 1 != DBL_EPSILON ||
        nextafterl(1,2)-1 != LDBL_EPSILON || DBL_MAX != LDBL_MAX) return 6;
    float_t x = -3.5f;
    double_t y = 4;
    if (fabsf(x) != 3.5 || sqrt(y) != 2 || hypot(3,y) != 5 || fmal(1,2,3) != 5) return 7;
    int e;
    double v = frexp(10, &e), base;
    if (e != 4 || v != .625 || ldexp(v,e) != 10 || modf(-3.75,&base) != -.75 || base != -3) return 8;
    if (roundf(x) != -4 || lround(y) != 4 || pow(2,6) != 64 || cosl(0) != 1) return 9;
    printf("limits %a %a %La\n",FLT_MAX,DBL_MIN,LDBL_MAX);
    return 0;
}
""")
    run(*CLANG, "-fno-builtin", unit, "-o", "math_ref")
    # Darwin's fpclassify header calls a runtime function. MetalC's
    # classification builtins can also be evaluated in static storage.
    static = source("math_static.c", unit.read_text().replace("int folded[]", "static int folded[]"))
    run(*CC, static, "-o", "math_mc")
    assert run("./math_ref").stdout == run("./math_mc").stdout
    print("ok   float.h, math.h, classification, single evaluation and native libSystem calls")


def complex_abi():
    file = ROOT / "tests" / "complex.c"
    for compiler, tool in (("clang", CLANG), ("plain", CC + ["-O0"]), ("optimized", CC + ["-O1"])):
        run(*tool, "-c", file, "-o", compiler + "-client.o")
        run(*tool, "-DPROVIDE", "-c", file, "-o", compiler + "-library.o")
    reference = ""
    for client in ("clang", "plain", "optimized"):
        for library in ("clang", "plain", "optimized"):
            run(*CLANG, client + "-client.o", library + "-library.o", "-o", "complex")
            actual = run("./complex").stdout
            if not reference:
                reference = actual
            assert actual == reference, (client, library, actual, reference)
    assert len(reference.splitlines()) == 42
    print("ok   complex arithmetic, variadic calls, stack arguments and HFA returns in nine mixed builds")


def complex_matrix():
    # Each operand is evaluated at its actual rank. The binary operators
    # then select their usual common precision and result domain.
    types = ["int", "unsigned", "long", "unsigned long long", "float", "double", "long double",
             "float _Complex", "double _Complex", "long double _Complex"]
    lines = ["#include <stdio.h>", "#include <complex.h>",
             "typedef double _Complex Z;",
             'void out(Z a) { printf("%a,%a\\n", __real__ a, __imag__ a); }']
    names = []
    for i, a in enumerate(types):
        for j, b in enumerate(types):
            if i < 7 and j < 7:
                continue
            name = f"test_{i}_{j}"
            names.append(name)
            lines.append(f"void {name}(void) {{")
            lines.append(f"{a} a = " + ("1.25 - 1.75*I" if i >= 7 else "-13") + ";")
            lines.append(f"{b} b = " + ("-0.625 + 0.75*I" if j >= 7 else "5") + ";")
            for op in ("+", "-", "*", "/", "==", "!=", "&&", "||"):
                lines.append(f"out(a {op} b);")
            lines.append("out(a ? a : b); out(!a ? a : b);")
            lines.append("}")
    lines.append("int main(void){")
    lines.extend(f"{name}();" for name in names)
    lines.append("return 0;}")
    program = source("complex-matrix.c", "\n".join(lines))
    run(*CLANG, program, "-o", "reference")
    reference = run("./reference").stdout.splitlines()
    assert len(reference) == 510
    for opt in ("-O0", "-O1"):
        run(*CC, opt, program, "-o", "matrix")
        actual = run("./matrix").stdout.splitlines()
        if actual != reference:
            bad = [(i//10,i%10,x,y) for i,(x,y) in enumerate(zip(reference, actual)) if x != y]
            raise AssertionError((opt, len(actual), len(bad), bad[:12]))
    print("ok   510 mixed real and complex operations at both optimization levels")


def complex_constants():
    program = ROOT / "tests" / "complex_constants.c"
    run(*CLANG, program, "-o", "constants")
    reference = run("./constants").stdout
    assert len(reference.splitlines()) == 31
    run(*CC, program, "-o", "constants")
    assert run("./constants").stdout == reference
    print("ok   complex static initializers, signed zero, tiny and large divisors, infinities and NaNs")

    invalid = [
        ("int _Complex x;", "unsupported type"),
        ("_Complex x;", "unsupported type"),
        ("unsigned double _Complex x;", "unsupported type"),
        ("double _Complex _Complex x;", "unsupported type"),
        ("_Float16 _Complex z;", "unsupported type"),
        ("_Atomic(double _Complex) z;", "unsupported type"),
        ("struct A { double _Complex a: 4; };", "bit-field"),
        ("double _Complex a[1.0i];", "array bound"),
        ("double a; double _Complex z = &a;", "unsupported type"),
        ("double _Complex z = { 3.0, 4.0 };", "constant initializer"),
        ("void f(double _Complex z){ z %= 1; }", "unsupported type"),
        ("void f(double _Complex z){ z <<= 2; }", "unsupported type"),
        ("void f(double _Complex z){ z &= 4; }", "unsupported type"),
        ("int f(double _Complex z){ return z < 0; }", "unsupported type"),
        ("int f(double _Complex z){ return z >= z; }", "unsupported type"),
        ("void f(double _Complex z){switch(z){case 1:return;}}", "switch requires"),
        ("void f(double _Complex z){int v[3]; v[z]=0;}", "invalid pointer"),
        ("void f(double _Complex z){ double *p=&z; }", "unsupported type"),
        ("void f(double _Complex z){void *p=(void*)z;}", "unsupported type"),
        ("void f(double _Complex *p){double _Complex z=(double _Complex)p;}", "unsupported type"),
        ("void f(const double _Complex z){__real__ z=1;}", "modifiable lvalue"),
        ("void f(double _Complex z){__imag__ (z+z) = 3;}", "modifiable lvalue"),
        ("double f(void){return __builtin_complex(1,2);}", "unsupported type"),
        ("double f(void){return __builtin_complex(2.0,2.f);}", "unsupported type"),
        ("void f(void){__builtin_complex(1.);}", "wrong number"),
        ("void f(void){__builtin_complex(1.,2.,3.);}", "wrong number"),
        ("double _Complex z=__builtin_complex(1,2);", "constant initializer"),
        ("double _Complex z=1.0ii;", "floating-point literal"),
        ("double _Complex z=1.0if16;", "floating-point literal"),
        ("double _Complex z=1.0f16i;", "floating-point literal"),
        ("void f(void){int *p;double z=__imag__ p;}", "invalid pointer"),
        ("int a[sizeof(_Complex int)];", "array bound"),
        ("int f(int x){return __builtin_complex(x,1.);}", "unsupported type"),
    ]
    for code, message in invalid:
        result = run(*CC, "-c", source("complex-invalid.c", code), "-o", "invalid.o", fails=True)
        assert message in result.stderr, (code, result.stderr)
    print(f"ok   {len(invalid)} diagnostics for complex declarations, operations and literals")


def real_abi():
    # Compile each half with each compiler. Compiling both sides with the
    # same register allocation mistake would hide an ABI mismatch.
    source("real_calls.h", r"""
#include <stdarg.h>
#include <stdio.h>
typedef struct { float v[3]; } Triple;
typedef struct { double x, y; } Point;
typedef struct { Point p; long double z; } Wide;
typedef struct { Wide w; double t; } Quad;
typedef struct { float a; int tag; double b; } Mix;
typedef struct { float f[5]; } Big;
typedef Wide (*Mapper)(Wide, Point, float);
float shift(float, int, double, short);
long double many(double,float,long double,float,double,float,double,float,double,float,float,int);
Triple compose(Triple,Triple,Triple,float,int,float);
Wide map(Wide, Point, float);
Quad four(Quad,Quad,Quad);
double exhausted(Triple,Triple,float,float,float,Triple,Wide,int);
Mix blend(Mix, Wide, int, Triple);
Big extra(Big, float);
double packed(int,int,int,int,int,int,int,int,char,Quad,Quad,float,Triple,double,int);
double vari(Triple,Triple,Triple,int,...);
""")
    callee = source("real_callee.c", r"""
#include "real_calls.h"
float shift(float x, int n, double y, short m) { return x*n - y*m; }
long double many(double a,float b,long double c,float d,double e,float f,
                 double g,float h,double i,float j,float k,int l) {
    return a+b*2+c*3+d*4+e*5+f*6+g*7+h*8+i*9+j*10+k*11+l*12;
}
Triple compose(Triple a, Triple b, Triple c, float d, int i, float e) {
    c.v[0] += a.v[2] + b.v[1];
    c.v[1] += d;
    c.v[2] += i*e;
    return c;
}
Wide map(Wide v, Point p, float scale) {
    v.p.x += p.x * scale;
    v.p.y += p.y * scale;
    v.z += scale;
    return v;
}
Quad four(Quad x, Quad y, Quad z) {
    z.w.p.x += x.w.p.y;
    z.w.p.y += y.w.p.x;
    z.w.z += x.t;
    z.t += y.w.z;
    return z;
}
double exhausted(Triple a,Triple b,float c,float d,float e,Triple f,Wide g,int n) {
    return a.v[0]+b.v[1]+c+d+e+f.v[2]+g.z+n;
}
Mix blend(Mix x, Wide y, int n, Triple z) {
    x.a += y.p.x;
    x.tag += n;
    x.b += z.v[1];
    return x;
}
Big extra(Big x, float y) { x.f[4] += y; return x; }
double packed(int a,int b,int c,int d,int e,int f,int g,int h,char i,
              Quad q,Quad r,float j,Triple s,double k,int l) {
    return a+b+c+d+e+f+g+h+i+q.w.z+r.t+j+s.v[2]+k+l;
}
double vari(Triple x,Triple y,Triple z,int n,...) {
    va_list ap;
    va_start(ap, n);
    double a = va_arg(ap, double);
    Wide b = va_arg(ap, Wide);
    Triple c = va_arg(ap, Triple);
    Quad d = va_arg(ap, Quad);
    Big f = va_arg(ap, Big);
    double g = va_arg(ap, double);
    va_end(ap);
    return x.v[1]+y.v[2]+z.v[0]+n+a+b.z+c.v[1]+d.t+f.f[4]+g;
}
""")
    caller = source("real_caller.c", r"""
#include "real_calls.h"
int main(void) {
    Triple a = {{1,2,3}}, b = {{4,5,6}}, c = {{7,8,9}};
    Wide w = {{1,2},3};
    Quad q = {{{4,5},6},7}, r = {{{8,9},10},11};
    Point p = {3,4};
    Mapper fn = map;
    Mix m = {1,7,4};
    Big large = {{1,2,3,4,5}};
    if (shift(1.25f,4,2.5,-3) != 12.5f) return 1;
    if (many(1,2,3,4,5,6,7,8,9,10,11,12) != 650) return 2;
    Triple t = compose(a,b,c,.25,3,2.5);
    if (t.v[0] != 15 || t.v[1] != 8.25 || t.v[2] != 16.5 || c.v[0] != 7) return 3;
    Wide v = fn(map(w,p,0.5),p,2);
    if (v.p.x != 8.5 || v.p.y != 12 || v.z != 5.5 || w.p.y != 2) return 4;
    Quad u = four(q,r,q);
    if (u.w.p.x != 9 || u.w.p.y != 13 || u.w.z != 13 || u.t != 17 || q.t != 7) return 5;
    if (exhausted(a,b,4,5,6,c,w,11) != 44) return 6;
    Mix mix = blend(m,w,9,b);
    if (mix.a != 2 || mix.tag != 16 || mix.b != 9) return 7;
    if (extra(large,2.25f).f[4] != 7.25 || large.f[4] != 5) return 8;
    if (packed(1,2,3,4,5,6,7,8,-9,q,r,1.5,b,3.75,10) != 65.25) return 9;
    double n = vari(a,b,c,4,1.5f,v,b,u,large,-1.5L);
    if (n != 51.5) return 10;
    printf("%.2f %.2f %.2Lf\n", n, t.v[1], v.z);
    return 0;
}
""")
    run(*CC, "-c", "--repeat", "2", caller, callee)
    for a in (caller, "real_caller.o"):
        for b in (callee, "real_callee.o"):
            run(*CLANG, "-O2", a, b, "-o", "real_abi")
            assert run("./real_abi").stdout == "51.50 8.25 5.50\n"
    print("ok   mixed Clang/MetalC FP register banks, nested homogeneous aggregates, stack spills and variadics")


def row_arrays():
    unit = source("rows.c", r"""
#include <string.h>
enum { C = 3, BYTES = sizeof(int[2][1 + 2]), SIDE = sizeof(short[sizeof(int[2])]) };
typedef int Row[C];
typedef int (*Reader)(int (*)[3]);
typedef int (*RowPtr)[C];
struct Table { int cells[2][C]; Row *cursor; };
Row data[] = {1,2,3,4,5,6};
Row *p = data + 1;
int *cell = &data[1][1];
int (*all)[2][C] = &data;
char names[][5] = {"abc","de","fghi"};
static int sparse[][2][3] = {[2][0][1]=41, 42, 43, [0][1][2]=7};
static int *base = &sparse[2][0][0];
int sum(int (*)[3]);
int sum(int a[][C]) { return a[0][1] + a[1][2] + sizeof *a; }
int dynamic(int n, int a[static restrict n][C]) {
    int saved[n++][C];
    for (int i=0; i<n-1; ++i)
        for (int j=0; j<C; ++j) saved[i][j] = a[i][j] * (i+1);
    return n + sizeof saved + sizeof(*saved) + saved[1][2];
}
int main(void) {
    if (sizeof data != BYTES || BYTES != 24 || SIDE != 16 || sizeof *p != 12) return 1;
    if (p != &data[1] || *cell != 5 || (*p)[0]!=4 || (*all)[0][2]!=3) return 2;
    if (sizeof names != 15 || strcmp(names[1],"de") || names[0][4]) return 3;
    if (sizeof sparse!=72 || sparse[0][1][2]!=7 || sparse[2][1][0]!=43 ||
        sparse[2][1][1] || base[1]!=41 || base[2]!=42) return 4;
    int local[3][2][5] = {[1][0][4]=9,10,11,[2][1][3]=21};
    static int bytes = sizeof local, layer = sizeof local[0], line = sizeof local[1][1];
    if (bytes!=120 || layer!=40 || line!=20 || sizeof local[0][0][0]!=4 ||
        local[1][1][1]!=11 || local[1][1][2] || local[2][0][3] || local[2][1][3]!=21) return 5;
    Row a = {2,4,6}, *q=&a, m[2] = {{3,2,1},{7,8,9}};
    int (*r)[C] = m, (*s)[C] = r+2;
    if (s-r!=2 || (*--s)[2]!=9 || (*q)[2]!=6 || sizeof m!=24) return 6;
    int (*vectors[2])[3] = {data,&m[1]};
    if ((*vectors[0])[2]!=3 || (*vectors[1])[0]!=7) return 7;
    Reader reader=sum;
    if (reader(m)!=23 || dynamic(2,m)!=57 || dynamic(2,data)!=51) return 8;
    struct Table t={.cells={{1,2,3},{4,5,6}},.cursor=data};
    RowPtr ptr = &t.cells[1];
    if ((*ptr)[1]!=5 || t.cursor[1][0]!=4 || sizeof t!=32) return 9;
    const Row *view = (const int (*)[C])data;
    int (*literal)[2]=(int[][2]){1,2,3,4};
    if (view[0][1]!=2 || literal[1][1]!=4 || sizeof(int (*)[3])!=8) return 10;
    int sized[sizeof(short[2][C]) + 1];
    if (sizeof sized!=52 || sizeof(int[2][sizeof(char[4])])!=32) return 11;
    return 0;
}
""")
    for cc in (CLANG, CC):
        run(*cc, unit, "-o", "rows")
        run("./rows")
    print("ok   multidimensional arrays, row pointers, VLAs, nested designators and static sizes")


def unions():
    unit = source("unions.c", r"""
#include <stdint.h>
#include <string.h>
typedef struct { int lo, hi; } Pair;
typedef union Value {
    int number;
    char *text;
    Pair pair;
    char bytes[8];
    struct { unsigned a:4; unsigned b:5; } bits;
} Value;
struct Item { char tag; Value v; unsigned short id; };
extern char never_link[];
struct Item items[] = {
    [0].v.text=never_link, [1].v.pair.lo=4,
    [0].v.pair.hi=17, [2].v.pair.hi=41, [1].v.pair.hi=8,
    [2].v.text="kept", [1].tag='a', [0].id=11
};
union Value flag = {.bits.a=7, .bits.b=19};
union Value select(int n, union Value a, Value b) {return n?a:b;}
int main(void) {
    if (sizeof(Value)!=8 || sizeof(struct Item)!=24 || sizeof items!=72) return 1;
    if (items[0].v.pair.lo || items[0].v.pair.hi!=17 || items[0].id!=11 ||
        items[1].v.pair.lo!=4 || items[1].v.pair.hi!=8 || strcmp(items[2].v.text,"kept")) return 2;
    if (flag.bits.a!=7 || flag.bits.b!=19) return 3;
    struct Item x={.v.text="discarded",.v.pair.hi=39,.tag='x'};
    if (x.v.pair.lo || x.v.pair.hi!=39 || x.tag!='x' || x.id) return 4;
    Value array[]={{11},{.pair={1,2}},{.bytes="abc"}};
    Value copy=select(0,array[0],array[1]);
    copy.pair.hi++;
    if (copy.pair.hi!=3 || array[1].pair.hi!=2 || strcmp(array[2].bytes,"abc")) return 5;
    union {uint32_t word; unsigned char bytes[4];} raw={.word=0x12456789U};
    if (raw.bytes[0]!=0x89 || raw.bytes[3]!=0x12) return 6;
    struct Outer { union { long x; double y; } member; struct { int n; } count; };
    struct Outer a={.count.n=3,.member.y=2.5};
    if (a.member.y*a.count.n!=7.5 || sizeof a!=16) return 7;
    { union Value { char x; char y; } inner={.y=17}; if (inner.y!=17 || sizeof inner!=1) return 8; }
    return sizeof(union Value)!=8;
}
""")
    for cc in (CLANG, CC):
        run(*cc, unit, "-o", "unions")
        run("./unions")
    print("ok   union layout, nested tags, designated member replacement and discarded relocations")


def union_abi():
    source("union_abi.h", r"""
typedef union { double v[3]; double x; } H;
typedef union { float m[2][2]; float v[3]; } Grid;
typedef union { unsigned long i; double d; } Cell;
typedef union { unsigned char raw[17]; long v[3]; } Big;
typedef struct { long a,b; } Pair;
H shift(H,Grid,double);
Grid rotate(Grid,Cell,H);
Cell plus(Cell,Cell);
Big build(Pair,H,Cell,int);
int all_bytes(void);
""")
    callee = source("union_callee.c", r"""
#include "union_abi.h"
H shift(H a,Grid b,double n) {
    for (int i=0; i<3; ++i) a.v[i] += b.m[i/2][i%2] * n;
    return a;
}
Grid rotate(Grid g,Cell x,H h) {
    g.m[0][0]+=x.d;
    g.m[1][1]-=h.v[2];
    return g;
}
Cell plus(Cell x,Cell y) { x.i += y.i; return x; }
Big build(Pair p,H h,Cell x,int count) {
    /* Mixing a >32 KiB array, incoming record words, VLA stack restores
       and a saved result pointer exercises both address encodings. */
    volatile char block[49152] = {[49151]=9, [23]=2};
    int dyn[count];
    dyn[count-1]=block[23]+block[49151]+block[49150];
    Big b={.v={p.a+h.v[0],p.b+h.v[2],x.i+dyn[count-1]}};
    return b;
}
int all_bytes(void) {
    volatile unsigned char bytes[65528] = {[65527]=31,[1]=17};
    return bytes[65527]+bytes[1]+bytes[0]+bytes[32768]+bytes[65526];
}
""")
    caller = source("union_caller.c", r"""
#include "union_abi.h"
int main(void) {
    H h={.v={1,2,3}};
    Grid g={.m={{1,2},{3,4}}};
    Cell c={.d=0.5}, a={.i=7}, b={.i=5};
    H h2=shift(h,g,2);
    Grid g2=rotate(g,c,h2);
    if (h2.v[0]!=3 || h2.v[1]!=6 || h2.v[2]!=9 || h.v[1]!=2) return 1;
    if (g2.m[0][0]!=1.5 || g2.m[0][1]!=2 || g2.m[1][0]!=3 || g2.m[1][1]!=-5) return 2;
    Cell s=plus(a,b);
    if (s.i!=12 || a.i!=7) return 3;
    Big r=build((Pair){11,29},h2,s,33);
    if (r.v[0]!=14 || r.v[1]!=38 || r.v[2]!=23 || sizeof r!=24) return 4;
    return all_bytes()!=48;
}
""")
    run(*CC, "-c", "--repeat", "2", caller, callee)
    for a in (caller, "union_caller.o"):
        for b in (callee, "union_callee.o"):
            run(*CLANG, "-O2", a, b, "-o", "union_abi")
            run("./union_abi")
    print("ok   Clang/MetalC unions, homogeneous rows, indirect returns and large fixed and dynamic frames")


def address_integer_casts():
    unit = source("addresses.c", r"""
#include <stdint.h>
#include <stddef.h>
static uintptr_t save(void *p) {return (uintptr_t)p;}
static int read(register const int *ptr, register int count) {
    auto int total=0;
    for (register int i=0; i<count; ++i) total+=ptr[i];
    return total;
}
int main(void) {
    int a[]={1,3,5,7};
    uintptr_t address = save(a);
    void *again = (void *)address;
    if (again!=a || (int *)(intptr_t)(a+3)!=a+3) return 1;
    if ((unsigned long)(a+2)-address!=8 || read(again,4)!=16) return 2;
    int *slot=(int *)(address+sizeof(int));
    *slot+=21;
    if (a[1]!=24 || (uintptr_t)NULL || (intptr_t)(void *)0) return 3;
    return (uintptr_t)(void *)(uintptr_t)&a[1]!=address+sizeof(int);
}
""")
    for cc in (CLANG, CC):
        run(*cc, unit, "-o", "addresses")
        run("./addresses")
    print("ok   LP64 integer and object address casts, register parameters and automatic storage")


def streams():
    unit = source("streams.c", r"""
#include <stdlib.h>
#include <string.h>
#include <stdio.h>
#define NDEBUG
#include <assert.h>
int off(void) { int n=0; assert(++n); return n; }
#undef NDEBUG
#include <assert.h>
int cmp(const void *a,const void *b) {
    int x=*(const int *)a, y=*(const int *)b;
    return (x>y)-(x<y);
}
int main(void) {
    assert(off()==0);
    int n=0;
    assert(++n);
    assert(n==1);
    FILE *tmp=tmpfile();
    assert(tmp);
    int data[5]={9,3,-4,1,20};
    qsort(data,5,sizeof *data,cmp);
    int key=9;
    assert(bsearch(&key,data,5,sizeof *data,cmp)==data+3);
    assert(fprintf(tmp,"%d %d %d\n",data[0],data[1],data[4])==8);
    assert(ftell(tmp)==8);
    rewind(tmp);
    char buf[16];
    assert(fgets(buf,sizeof buf,tmp) && !strcmp(buf,"-4 1 20\n"));
    assert(fgetc(tmp)==EOF && feof(tmp) && !ferror(tmp));
    clearerr(tmp);
    assert(!feof(tmp) && fclose(tmp)==0);
    char *end;
    assert(strtol(buf,&end,10)==-4 && abs(atoi(end))==1);
    assert(strtod("12.5x",&end)==12.5 && *end=='x');
    assert(fputs(buf,stdout)>=0);
    fprintf(stderr,"last=%d\n",data[4]);
    return EXIT_SUCCESS;
}
""")
    for cc in (CLANG, CC):
        run(*cc, unit, "-o", "streams")
        result = run("./streams")
        assert (result.stdout, result.stderr) == ("-4 1 20\n", "last=20\n")
    print("ok   libSystem streams, assert reinclusion, callback sort/search and numeric parsing")


def inline_definitions():
    # A plain inline body is not the external definition. It can appear
    # in multiple translation units that all call the same external body.
    source("functions.h", r"""
#define step(n) missing(n)
inline int (step)(int (n)) { return n + 1; }
inline const char *name(void) { return __func__; }
inline int unused(void) { return "unused"[0]; }
#pragma message("Testing alternate inline spellings")
static int __inline bump(int v) { return v+2; }
""")
    definitions = source("definitions.c", r"""
#include "functions.h"
extern int (step)(int);
extern const char *name(void);
extern inline int mix(int a,int b) { return bump(a)+b; }
""")
    use = source("caller.c", r"""
#include "functions.h"
#include <stdint.h>
#include <string.h>
typedef int (Integer);
typedef Integer (*Fn)(Integer);
extern int mix(int,int);
int prior(int);
inline int prior(int n) {return n+3;}
int main(void) {
    auto int (n)=7;
    Integer ((v))=4;
    uintptr_t raw=(uintptr_t)&step;
    Fn f=(Fn)raw;
    if (f!=step || f(v)!=5 || (step)(n)!=8 || strcmp(name(),"name")) return 1;
    if (prior(n)!=10 || mix(n,v)!=13 || bump(n)!=9) return 2;
    return 0;
}
""")
    run(*CC, "-c", use, definitions)
    exports = lambda name: set(run("xcrun", "nm", "-gjU", name).stdout.splitlines())
    assert exports("caller.o") == {"_main", "_prior"}
    assert exports("definitions.o") == {"_step", "_name", "_mix"}
    assert b"unused" not in Path("caller.o").read_bytes()
    for a in (use, "caller.o"):
        for b in (definitions, "definitions.o"):
            run(*CLANG, a, b, "-o", "inline")
            run("./inline")
    print("ok   C99 inline linkage, grouped names, macro suppression and function address round trips")


def layout_constants():
    unit = source("layout.c", r"""
#include <stddef.h>
typedef struct { char code; float v[2]; } Entry;
struct Set { unsigned short n; Entry a[2][3]; union { int id; void *p; } tail; };
typedef struct Set Table;
enum { K=2, OFFSET=offsetof(Table,a[1][K].v[1]), STRIDE=_Alignof(Table) };
static size_t offsets[]={offsetof(Entry,v),OFFSET,offsetof(struct Set,tail.p),
                         _Alignof(float[2][3]),_Alignof(Entry),_Alignof(void *),STRIDE};
int check(int k) {
    switch (k) {
        case offsetof(struct Set,a[1][1+1].v[1]): return 1;
        case _Alignof(const double): return 2;
        default: return 0;
    }
}
int main(void) {
    struct Set table;
    char bytes[1 + offsetof(struct Set,a[1][0])];
    static size_t here=offsetof(Table,a[1][1+1].v[0]);
    if ((char *)&table.a[1][2].v[1]-(char *)&table!=OFFSET) return 1;
    if (sizeof bytes!=41 || here!=68 || sizeof table!=88 || STRIDE!=8) return 2;
    size_t expected[]={4,72,80,4,4,8,8};
    for (int i=0; i<7; ++i) if (offsets[i]!=expected[i]) return 3;
    return check(72)!=1 || check(8)!=2 || check(16)!=0;
}
""")
    for cc in (CLANG, CC):
        run(*cc, unit, "-o", "layout")
        run("./layout")
    print("ok   offsetof paths, matrix indices and alignments in enums, bounds, cases and static data")


def darwin_runtime():
    unit = source("darwin.c", r"""
#include <ctype.h>
#include <locale.h>
#include <setjmp.h>
#include <signal.h>
#include <stdio.h>
#include <string.h>
#include <sys/wait.h>
#include <time.h>

static jmp_buf env;
static void leave(int x) { if (x>0) longjmp(env,x); }
static int unwind(void) {
    volatile int v=2;
    if (!setjmp(env)) { v=43; leave(v); return 0; }
    return v;
}
int main(void) {
    if (unwind()!=43 || sizeof env!=192 || sizeof(sigjmp_buf)!=196) return 1;
    sigset_t mask;
    if (sigemptyset(&mask) || sigaddset(&mask,SIGINT) || sigismember(&mask,SIGINT)!=1) return 2;
    if (sizeof(struct sigaction)!=16 || sizeof mask!=4 || sizeof(sig_atomic_t)!=4) return 3;
    int status=0x2c00, interrupted=SIGINT;
    if (!WIFEXITED(status) || WEXITSTATUS(status)!=44 || !WIFSIGNALED(interrupted)) return 4;
    if (!setlocale(LC_ALL,"C") || strcmp(localeconv()->decimal_point,".")) return 5;
    if (!isalpha('A') || !isxdigit('b') || !isspace('\t') || isprint('\0') || toupper('q')!='Q') return 6;
    time_t epoch=0;
    struct tm utc;
    if (!gmtime_r(&epoch,&utc) || utc.tm_year!=70 || utc.tm_mday!=1 || sizeof(utc)!=56) return 7;
    char date[32];
    if (strftime(date,sizeof date,"%Y-%m-%d",&utc)!=10 || strcmp(date,"1970-01-01")) return 8;
    printf("%lu %lu %ld\n",sizeof(struct lconv),sizeof(time_t),(long)CLOCKS_PER_SEC);
    return 0;
}
""")
    outputs = []
    for cc in (CLANG, CC):
        run(*cc, unit, "-o", "darwin")
        outputs.append(run("./darwin").stdout)
    assert outputs[0] == outputs[1] == "96 8 1000000\n"
    print("ok   Darwin signal and jump buffers, wait status, locale, character classification and UTC time")


def long_branches():
    # More than 2^18 arm64 words between the test and the end of its
    # body. The switch keeps flags live from one branch to the next.
    # __func__ is a compiler identifier and does not need preprocessing.
    unit = source("large_branches.c", """
struct X { long pad; unsigned long v:55; };
int giant(int x) {
    volatile struct X a={0,71};
    if (x) {
        switch (x) {
        case 1: a.v+=0;
        case 2 ... 3: a.v+=0;
        case 4: a.v+=0;
        case 5 ... 7: a.v+=0;
        case 8: a.v+=0;
        case 9: a.v+=0;
        case 10:
            """ + "a.v^=0xabcdef1200fedcbaul;" * 10800 + """
            break;
        default: return -1;
        }
    }
    if (__func__[0]!='g') return -2;
    return a.v==71;
}
""")
    # This second file starts beyond the first 4096 logical parser
    # workers. Both body parsing and storage initialization must reach it.
    main = source("after_large.c", """
int giant(int x);
int main(void) {
    for (int i=0; i<=10; ++i) if (giant(i)!=1) return i+1;
    return giant(11)!=-1 || giant(-1)!=-1;
}
""")
    run(*CC, "-std=gnu99", "--repeat", "2", "-c", unit, main, timeout=120)
    assert Path("large_branches.o").stat().st_size > 1 << 20
    run(*CLANG, "large_branches.o", "after_large.o", "-o", "big_branches")
    run("./big_branches")
    print("ok   conditional branches over 1 MiB of arm64 code and parser stack reuse across files")


def wide_calls():
    # Position 31 exercises the high bits in the array and register masks.
    # Both banks spill, including unaligned-width integer parameters.
    types = ["signed char", "float", "short", "double", "int", "long long"] * 5
    names = [f"p{i}" for i in range(30)]
    params = ", ".join(f"{t} {n}" for t, n in zip(types, names))
    values = list(range(-13, 17))
    args = ", ".join(map(str, values))
    total = " + ".join(f"{n}*{i + 1}" for i, n in enumerate(names))
    expected = sum(v*(i + 1) for i, v in enumerate(values))
    source("many.h", f"""
typedef long (*Wide)({params},int,int *);
long wide({params}, int length, int last[static length]);
long sums(int count,...);
""")
    functions = source("many.c", f"""
#include "many.h"
#include <stdarg.h>
long wide({params}, int length, register int last[static ++length]) {{
    return {total} + last[length-1];
}}
long sums(int count,...) {{
    va_list ap;
    va_start(ap,count);
    long total=0;
    for (int i=0;i<count;i++) total+=va_arg(ap,int)*(i+1);
    va_end(ap);
    return total;
}}
""")
    caller = source("many_calls.c", f"""
#include "many.h"
int main(void) {{
    int a[2]={{-11,23}};
    Wide fn=wide;
    if (wide({args},1,a)!={expected+23}) return 1;
    if (fn({args},1,a)!={expected+23}) return 2;
    if (sums(31,{args},17)!={expected+31*17}) return 3;
    return 0;
}}
""")
    run(*CC, "-c", functions, caller)
    for f in (functions, "many.o"):
        for c in (caller, "many_calls.o"):
            run(*CLANG, c, f, "-o", "many")
            run("./many")
    print("ok   32 arguments through direct, indirect and variadic calls across Clang objects")


def file_and_thread_headers():
    Path("info.bin").write_bytes(bytes(range(101)) * 47)
    Path("info-link").symlink_to("info.bin")
    c = source("system.c", r"""
#include <stdio.h>
#include <stddef.h>
#include <sys/stat.h>
#include <pthread.h>
#include <fcntl.h>
#include <unistd.h>
#include <time.h>

static pthread_mutex_t gate = PTHREAD_MUTEX_INITIALIZER;
static pthread_cond_t done = PTHREAD_COND_INITIALIZER;
static pthread_once_t once = PTHREAD_ONCE_INIT;
static int count, value;
static void setup(void) { value=40; }
static void *work(void *arg) {
    pthread_once(&once,setup);
    pthread_mutex_lock(&gate);
    value+=*(int*)arg;
    count++;
    pthread_cond_signal(&done);
    pthread_mutex_unlock(&gate);
    return arg;
}

int main(void) {
    struct stat s, t;
    int fd=open("info.bin",O_RDONLY);
    if (fd<0 || stat("info-link",&s) || fstat(fd,&t) || close(fd)) return 1;
    if (!S_ISREG(s.st_mode) || s.st_ino!=t.st_ino || s.st_dev!=t.st_dev || t.st_size!=4747) return 2;
    if (s.st_mtime!=t.st_mtime || s.st_mtimespec.tv_nsec!=t.st_mtimespec.tv_nsec) return 3;
    if (lstat("info-link",&s) || !S_ISLNK(s.st_mode) || stat(".",&s) || !S_ISDIR(s.st_mode)) return 4;
    printf("%zu %zu %zu %zu %zu %zu %zu %zu %zu %zu %zu %zu %zu %zu %zu %zu\n",
           sizeof(s),_Alignof(struct stat),offsetof(struct stat,st_nlink),offsetof(struct stat,st_ino),
           offsetof(struct stat,st_mtime),offsetof(struct stat,st_size),offsetof(struct stat,st_blksize),
           offsetof(struct stat,st_flags),sizeof(struct timespec),sizeof(pthread_t),sizeof(pthread_attr_t),
           sizeof(gate),sizeof(done),sizeof(once),sizeof(pthread_mutexattr_t),sizeof(pthread_condattr_t));
    pthread_t a,b;
    void *ra=0,*rb=0;
    int x=8,y=-6;
    if (pthread_create(&a,NULL,work,&x) || pthread_create(&b,NULL,work,&y)) return 5;
    if (pthread_mutex_lock(&gate)) return 6;
    while(count<2) if (pthread_cond_wait(&done,&gate)) return 7;
    if (pthread_mutex_unlock(&gate)) return 8;
    if (pthread_join(a,&ra) || pthread_join(b,&rb) || ra!=&x || rb!=&y || value!=42) return 9;
    return pthread_mutex_destroy(&gate) || pthread_cond_destroy(&done);
}
""")
    run(*CLANG, c, "-o", "native_headers")
    run(*CC, c, "-o", "local_headers")
    assert run("./native_headers", timeout=15).stdout == run("./local_headers", timeout=15).stdout
    print("ok   Darwin stat layout, file descriptors, symlinks, pthread callbacks, mutexes and conditions")


def large_rows():
    c = source("large.c", r"""
#include <stddef.h>
enum { N = 65536, Last = 2 };
typedef struct { char payload[N+5]; unsigned int link; } Item;
static Item items[3], *second = &items[1];
static unsigned char table[3][N+3];
static unsigned char (*row)[N+3] = table+2;

int run(int n) {
    static unsigned char weights[2][Last+1]={{1,2,3},{5,8,13}};
    Item *p=items;
    Item a[n];
    int k=1;
    static const int len=sizeof(items[k+1].payload);
    (void)sizeof(char[(sizeof(a[k++].payload)==N+5)?1:-1]);
    if (len!=N+5 || k!=1 || sizeof a != n*sizeof(Item)) return 1;
    if (p++!=items || p!=second || p+1!=items+2 || p[-1].link) return 2;
    p->link=17;
    if ((1u+p)-items!=2 || ++p!=&items[2] || (p-2)-second!=-1) return 3;
    if ((--p)->link!=17 || p--!=second || p!=items) return 4;
    a[n-1]=*second;
    if (a[n-1].link!=17 || (char *)&a[n-1].link-(char *)a!=(long)((n-1)*sizeof(Item)+offsetof(Item,link))) return 5;
    row[-1][N+2]=weights[1][Last];
    if (table[1][N+2]!=13 || row-table!=2 || --row!=table+1) return 6;
    return 0;
}
int main(void) { return run(2); }
""")
    for cc in (CC, CLANG):
        run(*cc, c, "-o", "large")
        run("./large")
    print("ok   large fields, copies, pointer updates, variable-length records and static row bounds")


def socket_headers():
    unit = source("socket.c", r"""#include <string.h>
#include <stdio.h>
#include <stddef.h>
#include <sys/socket.h>
#include <netinet/in.h>
#include <arpa/inet.h>
#include <netdb.h>
#include <errno.h>
#include <signal.h>
#include <unistd.h>
#define SHOW(t,f) printf(#t"."#f" %zu %zu %zu\n",sizeof(struct t),_Alignof(struct t),offsetof(struct t,f))
#define C(n) printf(#n" %d\n",(int)(n))
int main(void) {
    SHOW(sockaddr,sa_family); SHOW(sockaddr,sa_data); SHOW(sockaddr_storage,ss_family);
    SHOW(sockaddr_in,sin_port); SHOW(sockaddr_in,sin_addr); SHOW(sockaddr_in,sin_zero);
    SHOW(in_addr,s_addr); SHOW(in6_addr,s6_addr);
    SHOW(sockaddr_in6,sin6_addr); SHOW(sockaddr_in6,sin6_flowinfo); SHOW(sockaddr_in6,sin6_scope_id);
    SHOW(addrinfo,ai_addrlen); SHOW(addrinfo,ai_canonname); SHOW(addrinfo,ai_addr); SHOW(addrinfo,ai_next);
    C(sizeof(sa_family_t)); C(sizeof(socklen_t)); C(sizeof(in_port_t)); C(sizeof(in_addr_t));
    C(AF_UNIX);C(AF_UNSPEC);C(AF_INET);C(AF_INET6);C(SOCK_STREAM);C(SOCK_DGRAM); C(SOL_SOCKET);
    C(SO_TYPE);C(SO_REUSEADDR);C(SO_NOSIGPIPE); C(MSG_PEEK); C(MSG_WAITALL);
    C(IPPROTO_TCP); C(IPPROTO_UDP);C(AI_PASSIVE);C(AI_NUMERICHOST);C(AI_NUMERICSERV);
    C(SHUT_RD);C(SHUT_WR);C(SHUT_RDWR);C(INADDR_ANY);C(INADDR_LOOPBACK);C(INET6_ADDRSTRLEN);C(INET_ADDRSTRLEN);
    C(ECONNRESET);C(ECONNREFUSED);C(EINPROGRESS);C(EALREADY);C(ETIMEDOUT);C(ENOTCONN);C(ENOSYS);C(SIGALRM);
    int fd[2], type=0;
    socklen_t size=sizeof(type);
    if (socketpair(AF_UNIX,SOCK_STREAM,0,fd)) return 1;
    if (getsockopt(fd[0],SOL_SOCKET,SO_TYPE,&type,&size) || size!=sizeof(type) || type!=SOCK_STREAM) return 2;
    const char msg[]="local pair";
    char buf[INET6_ADDRSTRLEN];
    if (send(fd[0],msg,sizeof(msg),0)!=sizeof(msg) || shutdown(fd[0],SHUT_WR)) return 3;
    if (recv(fd[1],buf,1,MSG_PEEK)!=1 || buf[0]!='l') return 4;
    if (recv(fd[1],buf,sizeof(msg),MSG_WAITALL)!=sizeof(msg) || memcmp(msg,buf,sizeof(msg))) return 5;
    if (recv(fd[1],buf,1,0)!=0 || close(fd[0]) || close(fd[1])) return 6;
    struct in_addr ipv4;
    struct in6_addr ipv6;
    if (inet_pton(AF_INET,"192.0.2.1",&ipv4)!=1 || ntohl(ipv4.s_addr)!=0xc0000201u) return 7;
    if (!inet_ntop(AF_INET,&ipv4,buf,sizeof(buf)) || strcmp(buf,"192.0.2.1")) return 8;
    if (inet_pton(AF_INET6,"2001:db8::1",&ipv6)!=1 || ipv6.s6_addr[15]!=1) return 9;
    if (!inet_ntop(AF_INET6,&ipv6,buf,sizeof(buf)) || strcmp(buf,"2001:db8::1")) return 10;
    if (htonl(0xc0000201u)!=ipv4.s_addr || ntohs(htons(4321))!=4321) return 11;
    return 0;
}
""")
    run(*CLANG, "-D_DARWIN_C_SOURCE", unit, "-o", "socket-clang")
    expected = run("./socket-clang").stdout
    for compiler in (CC, [*CC, "-O0"]):
        run(*compiler, unit, "-o", "socket-test")
        assert run("./socket-test").stdout == expected
    print("ok   Darwin socket and resolver layouts, offline IPv4/IPv6 conversion and local socket pairs")


def terminal_headers():
    unit = source("terminal.c", r"""#include <signal.h>
#include <stddef.h>
#include <stdio.h>
#include <string.h>
#include <sys/select.h>
#include <sys/time.h>
#include <sys/resource.h>
#include <termios.h>
#include <unistd.h>
#define SHOW(t,f) printf("%zu %zu %zu\n",sizeof(t),_Alignof(t),offsetof(t,f))
int main(void) {
    SHOW(fd_set,fds_bits);
    SHOW(struct rlimit,rlim_max);
    SHOW(struct termios,c_cc);
    SHOW(struct termios,c_ispeed);
    SHOW(struct termios,c_ospeed);
    printf("%d %d %d %d %d %d %d %llu\n",SIGQUIT,SIGPIPE,SIGXCPU,RLIMIT_CPU,RLIMIT_NOFILE,
           FD_SETSIZE,NCCS,(unsigned long long)RLIM_INFINITY);
    printf("%d %d %d %d %d %d %d %d %d %d %d %d %d\n",VMIN,VTIME,IGNBRK|BRKINT|PARMRK|ISTRIP,
           INLCR|IGNCR|ICRNL|IXON,OPOST,CSIZE,PARENB,CS8,ECHO|ECHONL|ICANON|IEXTEN,
           TCSANOW,TCSADRAIN,TCSAFLUSH,(int)sizeof(speed_t));
    struct rlimit limits;
    if (getrlimit(RLIMIT_NOFILE,&limits) || limits.rlim_max<limits.rlim_cur) return 1;
    struct termios tty;
    if (tcgetattr(-1,&tty)==0 || SIG_DFL==SIG_IGN || SIG_ERR==SIG_IGN) return 2;
    fd_set set,other;
    FD_ZERO(&set);
    for (int n=0;n<FD_SETSIZE;n+=31) FD_SET(n,&set);
    FD_SET(1023,&set);
    FD_COPY(&set,&other);
    for (int n=0;n<FD_SETSIZE;n++) {
        if (!!FD_ISSET(n,&other)!=(n%31==0 || n==1023)) return 3;
        FD_CLR(n,&other);
        if (FD_ISSET(n,&other)) return 4;
    }
    int ends[2];
    if (pipe(ends) || ends[0]>=FD_SETSIZE) return 5;
    FD_ZERO(&other);
    FD_SET(ends[0],&other);
    struct timeval now={0,0};
    if (select(ends[0]+1,&other,0,0,&now)!=0 || FD_ISSET(ends[0],&other)) return 6;
    if (write(ends[1],"z",1)!=1) return 7;
    FD_SET(ends[0],&other);
    struct timespec poll={0,0};
    if (pselect(ends[0]+1,&other,0,0,&poll,0)!=1 || !FD_ISSET(ends[0],&other)) return 8;
    char c;
    if (read(ends[0],&c,1)!=1 || c!='z' || close(ends[0]) || close(ends[1])) return 9;
    return 0;
}
""")
    run(*CLANG, "-D_DARWIN_C_SOURCE", unit, "-o", "terminal-clang")
    expected = run("./terminal-clang").stdout
    for compiler in (CC, [*CC, "-O0"]):
        run(*compiler, unit, "-o", "terminal")
        assert run("./terminal").stdout == expected
    print("ok   Darwin terminal and resource layouts, fd_set bit boundaries and pipe readiness")


def platform_headers():
    unit = source("platform.c", r"""#include <TargetConditionals.h>
#include <stddef.h>
#include <stdio.h>
#include <memory.h>
#include <dirent.h>
#include <pwd.h>
#include <sys/param.h>
#include <sys/file.h>
#include <sys/ioctl.h>
#include <sys/mount.h>
#include <sys/mman.h>
#include <sys/resource.h>
#include <sys/time.h>
#include <utime.h>
#include <unistd.h>
#if !TARGET_CPU_ARM64 || !TARGET_OS_OSX || !TARGET_RT_LITTLE_ENDIAN || TARGET_OS_IPHONE
#error wrong platform
#endif
#define SHOW(t,field) printf(#t " " #field " %zu %zu\n",sizeof(struct t),offsetof(struct t,field))
int main(void) {
    SHOW(dirent,d_name);
    SHOW(dirent,d_type);
    SHOW(passwd,pw_dir);
    SHOW(passwd,pw_expire);
    SHOW(statfs,f_fsid);
    SHOW(statfs,f_mntfromname);
    SHOW(timeval,tv_usec);
    SHOW(rusage,ru_nvcsw);
    SHOW(utimbuf,modtime);
    SHOW(winsize,ws_col);
    SHOW(flock,l_type);
    printf("%u %u %u %u\n",(unsigned)FIONREAD,(unsigned)TIOCGWINSZ,MAP_ANON,MAXPATHLEN);
    DIR *dir=opendir(".");
    if (!dir) return 1;
    int found=0;
    struct dirent *it;
    while ((it=readdir(dir))!=0) if (!strcmp(it->d_name,"platform.c")) found++;
    if (closedir(dir) || found!=1) return 2;
    struct statfs fs;
    if (statfs(".",&fs) || !fs.f_bsize || !fs.f_fstypename[0]) return 3;
    struct timeval now;
    struct rusage ru;
    if (gettimeofday(&now,0) || getrusage(RUSAGE_SELF,&ru) || !now.tv_sec) return 4;
    unsigned char *b=mmap(0,16384,PROT_READ|PROT_WRITE,MAP_ANON|MAP_PRIVATE,-1,0);
    if (b==MAP_FAILED || b[4096]) return 5;
    b[16383]=173;
    if (mprotect(b,16384,PROT_READ) || b[16383]!=173 || munmap(b,16384)) return 6;
    return 0;
}
""")
    run(*CC, unit, "-o", "platform")
    run(*CLANG, "-D_DARWIN_C_SOURCE", unit, "-o", "platform_ref")
    assert run("./platform").stdout == run("./platform_ref").stdout
    print("ok   Darwin filesystem, memory and time APIs and SDK struct layouts")


def pointer_sentinels():
    unit = source("sentinels.c", r"""#include <stdint.h>
#include <stddef.h>
typedef void (*Release)(void *);
static void *all = (void *)-1;
static const void *tag = (void *)0x123456789ABCDEF0ULL;
static Release marker = (Release)-1;
static int *table[] = {(int *)1, (int *)(1ULL<<32), (int *)(1u<<31), 0};
static int same(unsigned x, int y, signed char z) {
    if ((uintptr_t)(void *)x != 0x80000000ULL) return 1;
    if ((uintptr_t)(void *)y != UINTPTR_MAX) return 2;
    if ((intptr_t)(int *)z != -127) return 3;
    if ((int *)(x-x) != NULL || (int *)(y=0) || y) return 4;
    int count = 0;
    void *p = (void *)(++count, count + 7);
    if (count != 1 || (uintptr_t)p != 8) return 5;
    Release copy = (Release)(long)-1;
    return copy != marker || !copy;
}
int main(void) {
    if (same(1u<<31,-1,-127)) return 10;
    if ((uintptr_t)all != UINTPTR_MAX || (uintptr_t)tag != 0x123456789ABCDEF0ULL) return 11;
    if ((uintptr_t)table[0] != 1 || (uintptr_t)table[1] != 1ULL<<32) return 12;
    if ((uintptr_t)table[2] != 1u<<31 || table[3]) return 13;
    return sizeof((void *)1) != sizeof(uintptr_t) || (void *)(0,0) != NULL;
}
""")
    for cc in (CC, CLANG):
        run(*cc, unit, "-o", "sentinels")
        run("./sentinels")

    # Inspect the complete Darwin slot, including the upper four bytes.
    # A pointer-sized value should not leave stale bits above a later int.
    slots = source("slot.c", r"""#include <stdarg.h>
#include <string.h>
unsigned long bits(int tag, ...) {
    va_list ap;
    va_start(ap,tag);
    unsigned long value;
    memcpy(&value,ap,sizeof value);
    va_end(ap);
    return value;
}
int main(void) {
    unsigned long high = 0x12345678ffffffffUL;
    if (bits(1,high) != high) return 1;
    if (bits(2,0) != 0) return 2;
    if (bits(3,high) != high) return 3;
    if (bits(4,(int)high) != 0xffffffffUL) return 4;
    return bits(5,(short)-2) != 0xfffffffeUL;
}
""")
    run(*CC, slots, "-o", "slot")
    run("./slot")
    print("ok   static and runtime pointer sentinels, signed casts and variadic slot reuse")


def gnu_expressions():
    choices = source("choose.c", r"""#include <stdio.h>
#define T __builtin_types_compatible_p
#define C __builtin_choose_expr
int bad(void);
typedef int A[3][4]; typedef long I;
enum Foo{F=9}; enum Bar{B=7}; struct S{int i;};
enum E { X=T(I,long), Y=C(X,9,0), Z=T(A,int[3][4]), W=C(T(int,unsigned),0,F) };
int selected=C(sizeof(void*)==8,C(T(int,signed),5,6),bad());
_Static_assert(C(T(A,int[][4]),1,bad()),"");
int main(void) {
 int a=5,b=1;
 C(1,a,b)=23; C(0,a,b)+=4;
 C(1,(a++,b++),bad());
 printf("%d %d %d %d %d %d %d %d\n",X,Y,Z,W,a,b,selected,C(T(int,signed int),8,(bad(),3)));
 printf("%d %d %d %d %d %d %d %d\n",T(int, signed int),T(long,int),T(enum Foo,unsigned),T(enum Foo,enum Bar),T(_Atomic int, int),T(const int *,int *),T(const int, int),T(void,void));
 printf("%d %d %d %d %d %d %d %d\n",T(const int [2],int [2]),T(int[],int[2]),T(A,int[2+1][4]),T(A,int[3][2]),T(int * const,int*), T(unsigned long,unsigned long long),T(char,signed char),T(struct S,const struct S));
 return 0;
}
""")
    constants = source("probe.c", r"""#include <stdio.h>
#define C __builtin_choose_expr
#define P __builtin_constant_p
int bad(void); extern int ext;
enum E { X=P(1+2), Y=P(2.0), Z=P(1?8:1/0), W=P(ext), V=P(sizeof(int)), U=P("str") };
static int selected=C(P(3u*4),C(P("yes"),6,7),bad());
int f(int x) {
  if(!P(3+5)) return bad();
  if(P(x))return bad();
  if(P(x++))return bad();
  if(!P((int)3.9))return bad();
  int res=P(1+4) ? 9 : bad();
  int inc=C(P(x),bad(),(x++));
  printf("%d %d %d %d %d %d %d %d %d %d\n",X,Y,Z,W,V,U,res,inc,x,selected);
  printf("%d %d %d %d %d %d %d %d %d\n", P(x+1),P((x+=1)),P(bad()),P(sizeof x),P("abc"),P((void*)0),P(3.14),P(1/0),P(__builtin_popcount(3)));
  return 0;
}
int main(void){return f(7);}
""")
    inferred = source("inferred.c", r"""#include <stdio.h>
struct S{long n,x,y;};
int inc(int n){return n+1;}
struct S init(int x){return (struct S){x,x+1,x+2};}
int main(void){
    const unsigned char x=191;
    { __auto_type y = x; ++y; printf("%d %zu\n",y,sizeof(y)); }
    __auto_type p = &x;
    __auto_type f = inc;
    int a[3]={5,6,7};
    __auto_type b = a;
    __auto_type s = init(f(4));
    __auto_type t = s;
    ++s.x;
    __auto_type real=3.5;
    __auto_type str="text";
    for (__auto_type i=0; i<3; i++) b[i]+=i;
    printf("%d %d %d %ld %ld %ld %.2f %s\n",*p,b[0],a[2],s.x,t.x,t.y,real,str);
    return 0;
}
""")
    for unit in (choices, constants, inferred):
        run(*CLANG, "-std=gnu99", unit, "-o", "gnu-clang")
        expected = run("./gnu-clang").stdout
        for opt in ("-O0", "-O1"):
            run(*CC, "-std=gnu99", opt, "-c", unit, "-o", "query.o")
            assert "_bad" not in run("xcrun", "nm", "-uj", "query.o").stdout
            run(*CLANG, "query.o", "-o", "query")
            assert run("./query").stdout == expected
    # GCC delays publishing the name until after the initializer.
    shadow = source("shadow-auto.c", "int main(){int x=7;{__auto_type x=x+2; if(x!=9)return 1;}return x!=7;}")
    run(*CC, "-std=gnu99", shadow, "-o", "shadow")
    run("./shadow")
    for code in ("__auto_type x;", "__auto_type x=1,y=2;", "__auto_type *p=&a;",
                 "__auto_type v=(void)1;", "__auto_type f=a.m;"):
        invalid = source("auto-bad.c", "struct A{unsigned m:3;}; void f(){struct A a={0};"+code+"}")
        assert "__auto_type" in run(*CC, "-std=gnu99", "-c", invalid, fails=True).stderr
    print("ok   type compatibility, constant probes, selected lvalues and single-evaluation local type inference")


def type_queries():
    unit = ROOT / "tests/type_queries.c"
    expected = []
    for n in range(5, 69):
        row = (n + 1) * 2
        fresh = (n + 1) * (n + 2) * 2
        expected.append((n, n+2, n+3, n*row, n*row, row, 4, row, 0, 3*row, row, 8, fresh,
                         n+6, n+4, n+1, n+1, 8, 120))
    for tool in (CLANG, CLANG + ["-O2"], CC + ["-O0"], CC + ["-O1", "-g"]):
        run(*tool, "-std=gnu99", "-c", unit, "-o", "type-query.o")
        imports = run("xcrun", "nm", "-uj", "type-query.o").stdout.splitlines()
        assert not {"_probe", "_packet", "_unavailable"}.intersection(imports), imports
        run(*CLANG, "type-query.o", "-o", "type-query")
        actual = [tuple(map(int, line.split())) for line in run("./type-query").stdout.splitlines()]
        assert actual == expected, actual[:3]
    run("xcrun", "dwarfdump", "--verify", "type-query.o")

    # Exercise independent header and body workers at every chunk offset.
    # Nonvariable queries must produce exactly the same object as the
    # corresponding explicit declarations, even without IR optimization.
    probes, plain = "", ""
    for n in range(128):
        name = f"value{n}"
        probes += " " * ((n - len(probes)) % 128) + f"typeof((long){n}) "
        prefix = f"{name}={n}; long f{n}(int k){{"
        probes += prefix
        plain += "long " + prefix
        probes += " " * ((127 - n - len(probes)) % 128)
        probes += f"typedef __typeof__({name}) T; typeof((T*)0) p=&{name}; typeof(*p++) x=k;"
        plain += f"typedef long T; T *p=&{name}; long x=k;"
        suffix = "return x+*p;}\n"
        probes += suffix
        plain += suffix
    files = source("type-probes.c", probes), source("type-direct.c", plain)
    for opt in ("-O0", "-O1"):
        run(*CC, "-std=gnu99", opt, "-c", *files)
        assert Path("type-probes.o").read_bytes() == Path("type-direct.o").read_bytes()

    # The underscored keywords work in both modes. In C99 mode both
    # unprefixed spellings still belong to the ordinary namespace.
    run(*CC, "-std=c99", source("query-names.c", """
int main(void) {
    int typeof=2, typeof_unqual=3;
    __typeof__(typeof) a=typeof;
    __typeof_unqual__(const int) b=typeof_unqual;
    return a+b!=5;
}
"""), "-o", "query-names")
    run("./query-names")
    # The composite pointer needs a different dimension from each arm.
    nested = source("type-nested.c", """
typedef int Open[], Closed[7];
int sizes(int c, Open *(*p)[4], Closed *(*q)[]) {
    typeof(c ? p : q) r;
    typeof(c ? q : p) s;
    _Static_assert(sizeof *r == 32 && sizeof *s == 32, "outer");
    _Static_assert(sizeof *(*r)[0] == 28 && sizeof *(*s)[0] == 28, "inner");
    return sizeof *r + sizeof *(*s)[0];
}
int main(void) { return sizes(1,0,0)!=60 || sizes(0,0,0)!=60; }
""")
    for cc in (CLANG, CC):
        run(*cc, "-std=gnu99", nested, "-o", "type-nested")
        run("./type-nested")
    for code in ("typeof() x;", "typeof(int x) y;", "typeof(int x;", "typeof(unknown) x;",
                 "typeof(w) w;", "typeof(x) z=2; z++;", "typeof(a.b) y;",
                 "typeof(int[0]) t;", "typeof(int[1.0]) t;", "typeof(1+) y;",
                 "int n=2; int v[n]; static typeof(v) s;", "static typeof(x) z[2]={1,2,3};",
                 "double d; _Alignas(1) static typeof(d) bad;"):
        bad = source("type-bad.c", "int f(){const int x=1;struct{int b:3;}a;"+code+"return x;}")
        run(*CC, "-std=gnu99", "-c", bad, fails=True)
    print("ok   typeof, qualifiers, 64 variable shapes, nested bounds and 128 byte-identical offsets")


def builtin_library_calls():
    body = r"""int main(void) {
    char a[32], b[32];
    if (__builtin_memset(a,0,sizeof(a))!=a || __builtin_memcpy(a,"dir/entry",10)!=a) return 1;
    if (__builtin_strcpy(b,a)!=b || __builtin_strcmp(a,b) || __builtin_strlen(a)!=9) return 2;
    if (__builtin_strchr(a,'/')!=a+3 || __builtin_memchr(b,'y',9)!=b+8) return 3;
    if (__builtin_memmove(a+1,a,10)!=a+1 || __builtin_memcmp(a+1,b,10)) return 4;
    if (__builtin_strncmp(a,"ddir",4) || __builtin_strcmp(a,b)>=0) return 5;
#ifdef MIXED
    if (strcmp(a,"ddir/entry") || memcmp(a+1,b,10) || strlen(b)!=9) return 6;
#endif
    return 0;
}
"""
    expected = {"_" + f for f in ("memcpy","memmove","memset","memcmp","memchr",
                                   "strlen","strcmp","strncmp","strcpy","strchr")}
    for header in ("", "#include <string.h>\n#define MIXED\n"):
        unit = source("builtin.c", header + body)
        run(*CC, "-funsigned-char", "-c", unit, "-o", "builtin.o")
        imports = run("xcrun", "nm", "-uj", "builtin.o").stdout.splitlines()
        assert sorted(imports) == sorted(expected), imports
        run(*CLANG, "builtin.o", "-o", "builtin")
        run("./builtin")
    print("ok   libSystem memory and string builtins, one import per name with and without string.h")


def generic_selection():
    unit = source("generic.c", r"""#include <stdio.h>
#include <stdatomic.h>
typedef unsigned long Size;
typedef int (*Callback)(int);
typedef int (*ArrayPointer)[];
typedef int Row[4];
struct Count { int value; };
static int calls;
static int choose(int x) { ++calls; return x+1; }
static int unused(int x) { calls += 500; return 0; }
extern int absent(const char *);
enum { E = _Generic(2.0, float: 8, double: _Generic(1UL, default: 99, Size: 14)), F=E+3 };
struct A { int a[_Generic((char)1, char:4, default:7)]; };
static int a[4] = {_Generic(123, unsigned:0, default:6),3,5,7};
static int x = _Generic((float)1, int:33, float:_Generic('A', int:42, default:9));
static const char *t = _Generic(2, int: "yes", default: "no");
static int *p = _Generic(1, int: a + 1, default: &x);
_Static_assert(_Generic(0, int: 1, default:0), "");
_Static_assert(_Generic("str", char *:1, default:0),"");
_Static_assert(_Generic(x, int:1, default:0),"");
_Static_assert(_Generic(a, int*:1, default:0),"");
_Static_assert(_Generic(1, default:unused(2), int:11)==11, "");
#define WHICH(v) _Generic((v), char:1, unsigned char:2, unsigned short:3, int:4, unsigned:5, \
    unsigned long:6, float:7, double:8, int*:9, const int*:10, Callback:11, struct Count:12, default:13)
int main(void) {
    float local = 7;
    _Static_assert(_Generic(local,float:3,default:-2)==3,"");
    int arr[_Generic((int*)0, int*:4, default:5)];
    int v = 0;
    switch (E) {case _Generic(1, int:14): v=13;break;default:break;}
    printf("%d %d %d %d %d %d %s %zu %zu\n", E,F,a[0],x,*p,v,t,sizeof(arr),sizeof(struct A));
    const int n = 3;
    _Atomic unsigned q=0;
    struct Count obj={17};
    const int *ptr=&n;
    int *const u=&v;
    printf("%d %d %d %d %d %d %d %d %d %d %d %d %d\n",WHICH((char)2),
        WHICH((unsigned char)8),WHICH((unsigned short)2),WHICH(n),WHICH(q++),WHICH(2UL),
        WHICH(local),WHICH(local+1.0),WHICH(u),WHICH(ptr),WHICH(choose),WHICH(obj),WHICH("x"));
    _Generic((v++), int:v, default:x) += 2;
    _Generic(obj, struct Count:obj, default:((struct Count){77})).value++;
    _Generic(q, unsigned:a, int:arr)[0] += 3;
    int *out=&_Generic(0, int:obj.value, default:x);
    int z=_Generic(choose(1), default:unused, int:choose)(12);
    int y=_Generic(n, default:absent("unused"), int: n ? choose(1), choose(2) : -1);
    int s=_Generic(0, double:unused(4), int:_Generic(0, unsigned:unused(5), int:v), default:unused(3));
    int w=_Generic(&arr,ArrayPointer:15,default:16);
    Size bytes=sizeof _Generic(a, int*:a, default:t);
    Size literal=sizeof _Generic(0, int:"hello", default:"some unused string");
    int array=_Generic(a, Row:1, int*:2, default:3);
    printf("%d %d %d %d %d %d %d %d %d %zu %zu %d %d\n",v,x,*out,a[0],z,y,s,w,calls,bytes,literal,array,(int)q);
    return 0;
}
""")
    expected = ("14 17 6 42 3 13 yes 16 16\n"
                "1 2 3 4 5 6 7 8 9 10 11 12 13\n"
                "15 42 18 9 13 3 15 15 3 16 6 2 0\n")
    for compiler in (CC, [*CC, "-O0"], [*CLANG, "-std=c11"]):
        run(*compiler, unit, "-o", "generic")
        assert run("./generic").stdout == expected
    print("ok   nested generic selections preserve types, lvalues, side effects and constant expressions")


def open_rows():
    source("row.h", """typedef int (*Any)(int (*)[]);
typedef int (*Five)(int (*)[5]);
typedef Any (*OpenFactory)(int);
typedef Five (*FixedFactory)(int);
extern int values[];
extern int (*view)[];
extern Any publicFn;
Any choose(int flag);
int total(int (*)[]);""")
    p = source("factory.c", """#include "row.h"
int values[5]={1,3,5,7,9};
int (*view)[5]=&values;
int total(int (*p)[5]){int n=0;for(int j=0;j<5;j++)n+=(*p)[j];return n;}
static int last(int (*p)[5]){return (*p)[4];}
Any publicFn=total;
Any choose(int flag){return flag?total:last;}""")
    c = source("caller.c", """#include "row.h"
struct Context { Five load; OpenFactory factory; };
static int (*opaque)[]=&values;
static int table[2][5]={{1,2,3,4,5},{9,8,7,6,5}};
static int (*raw)[]=table;
static int (*full)[5]=1?&values:table;
static int get(int (*p)[]){return (*p)[1];}
static int invoke(FixedFactory f){return f(0)(table);}
int main(void) {
    int a[]={2,4,6,8,10};
    int (*open)[]=&a;
    int (*complete)[5]=view;
    int (*whole)[][5]=&table;
    struct Context c={choose(1),choose};
    FixedFactory f=c.factory;
    Any callback=c.load;
    if (sizeof *(1?open:&a)!=20 || sizeof *complete!=20) return 1;
    if (opaque!=&values || view!=full || &*view!=&values || raw!=table) return 2;
    if (total(&a)!=30 || c.load(complete)!=25 || get(raw)!=2 || (*whole)[1][1]!=8) return 3;
    if (invoke(choose)!=5 || callback(open)!=30 || f(1)(table+1)!=35) return 4;
    if (publicFn(&a)!=30 || c.factory(0)(view)!=9) return 5;
    return 0;
}""")
    for compiler, mode in ((CC, "opt"), ([*CC, "-O0"], "plain"), (CLANG, "clang")):
        run(*compiler, "-c", p, "-o", f"factory-{mode}.o")
        run(*compiler, "-c", c, "-o", f"caller-{mode}.o")
    for lib, main in (("opt", "plain"), ("plain", "opt"), ("opt", "clang"), ("clang", "opt")):
        run(*CLANG, f"factory-{lib}.o", f"caller-{main}.o", "-o", "rows")
        run("./rows")
    print("ok   pointers to unknown-length arrays, conditional bounds and nested callback factories with Clang")


def saved_macros():
    nested = source("restore.c", r'''#define X 11
#pragma push_macro("X")
#undef X
#define X 22
#pragma push_macro("ABSENT")
#define ABSENT 1
#define DO(n) _Pragma(#n)
int a = X;
DO(push_macro("X"))
#undef X
#define X 33
int b = X + DO(pop_macro("X")) X;
#pragma pop_macro("ABSENT")
#ifdef ABSENT
#error should remain undefined
#endif
int c = _Pragma("pop_macro(\"X\")") X;
#pragma pop_macro("X")
int main(void) {return a!=22||b!=55||c!=11||X!=11;}''')
    for tool in (CLANG, CC):
        run(*tool, nested, "-o", "restore")
        run("./restore")

    header = '''#define V2 32
#define ADD(n,...) (V##n + (__VA_ARGS__))
#pragma push_macro("ADD")
#pragma push_macro("EMPTY")
#undef ADD
#define USED_SLOT 33
#define EMPTY whatever
#define ADD(n) (-1)
'''
    suffix = '''#pragma pop_macro("ADD")
#pragma pop_macro("EMPTY")
#ifdef EMPTY
#error EMPTY leaked
#endif
_Static_assert(ADD(2, 10) == 42 && USED_SLOT == 33, "macro descriptor");
'''
    # Save a function-like replacement on both sides of cache exhaustion.
    padding = ("#define FILL " + "a " * 127 + "\n#undef FILL\n") * 130
    for i, pad in enumerate(("", padding)):
        run(*CC, "-c", source(f"macro{i}.c", pad + header + suffix + "int answer;"))

    area = Path("saved")
    area.mkdir()
    source(area / "push.h", header)
    roots = [source(area / f"r{i}.c", '#include "push.h"\n' + suffix +
                    f"int f{i}(void){{return ADD(2,{i});}}") for i in range(7)]
    res = run(*CC, "--stats", "--outdir", area / "shared", *roots)
    assert "6 header copies" in res.stderr, res.stderr
    run(*CC, "--no-share-headers", "--outdir", area / "solo", *roots)
    for root in roots:
        obj = root.with_suffix(".o").name
        assert (area / "shared" / obj).read_bytes() == (area / "solo" / obj).read_bytes()

    push, pop = '#pragma push_macro("N")\n', '#pragma pop_macro("N")\n'
    run(*CC, "-c", source("full.c", push * 128 + pop * 128 + push + pop + "int ok;"))
    for text, error in [(push * 129, "resource limit"),
                        (push.replace("N", "N" * 129), "resource limit"),
                        ('#pragma push_macro("x ")', "directive"),
                        ('#pragma push_macro("123")', "identifier"),
                        ('#pragma pop_macro(x)', "directive")]:
        assert error in run(*CC, "-E", source("bad-push.c", text), fails=True).stderr
    print("ok   nested macro restoration, same-line _Pragma, slot reuse, shared prefixes and stack limits")


def darwin_linkage():
    program = ROOT / "tests" / "darwin_runtime.c"
    for tool in (CLANG, CC, CC + ["-O0"]):
        run(*tool, "-std=gnu99", program, "-o", "darwin-runtime")
        run("./darwin-runtime")
        assert "_realpath$DARWIN_EXTSN" in run("xcrun", "nm", "-u", "darwin-runtime").stdout

    lib = source("renamed.c", '''extern int delta __asm__("Delta$raw");
int delta = 9;
int adjust(int) __asm__("_adjust$native");
int adjust(int n){return n + delta;}
int twice(int n){return 2*n;}
int less(int n){return n - 1;}
int more(int n){return n + 1;}''')
    main = source("bindings.c", '''#include <string.h>
typedef int F(int);
typedef int (*Callback)(int);
extern int imported __asm__("Delta$raw");
void report(const char *,...) __attribute__((format(__printf__, (1), (2)), unused));
__attribute__((warn_unused_result)) int call(void) {
    int plus(int) __asm__("_adjust$native");
    F twice;
    int less(int), more(int);
    void *entry = plus;
    Callback cb = entry;
    if (entry != cb || (1 ? cb : entry) != entry) return 0;
    if (strcmp(__FUNCTION__, "call") || strcmp(__func__, "call")) return 0;
    return twice(less(more(cb(imported))));
}
int main(void){return call()!=36;}''')
    for tag, tool in (("clang", CLANG), ("metalc", CC)):
        run(*tool, "-std=gnu99", "-c", lib, "-o", tag + "-lib.o")
        run(*tool, "-std=gnu99", "-c", main, "-o", tag + "-main.o")
        names = run("xcrun", "nm", "-g", tag + "-lib.o").stdout.split()
        assert {"Delta$raw", "_adjust$native"} <= set(names), names
        assert not set(names) & {"_Delta$raw", "_adjust", "_delta"}
    for lib, main in (("clang", "metalc"), ("metalc", "clang"), ("metalc", "metalc")):
        run(*CLANG, lib + "-lib.o", main + "-main.o", "-o", "bound")
        run("./bound")
    print("ok   Darwin runtime, raw linker names, block prototypes, function names and GNU callback conversions")


def vector_boundaries():
    mixed_calls("vector_abi")
    run(*CC, "-O1", ROOT / "examples/neon.c", "-o", "brighten")
    assert run("./brighten").stdout == "24 40 56 72 88 104 120 136 152 168 184 200 216 232 248 255 255 255 255\n"
    unit = source("vector-memory.c", r"""
#include <arm_neon.h>
void copy8(uint8_t *out, const uint8_t *in) {
    vst1_u8(out, veor_u8(vld1_u8(in), vdup_n_u8(0xa5)));
}
void copy16(uint8_t *out, const uint8_t *in) {
    vst1q_u8(out, veorq_u8(vld1q_u8(in), vdupq_n_u8(0xa5)));
}
""")
    driver = source("vector-guard.c", r"""
#include <assert.h>
#include <string.h>
#include <sys/mman.h>
#include <unistd.h>
void copy8(unsigned char *,const unsigned char *);
void copy16(unsigned char *,const unsigned char *);
int main(void) {
    size_t n = sysconf(_SC_PAGESIZE);
    unsigned char *p = mmap(0, 5*n, PROT_NONE, MAP_ANON|MAP_PRIVATE, -1, 0);
    assert(p != MAP_FAILED && !mprotect(p+n,n,PROT_READ|PROT_WRITE));
    assert(!mprotect(p+3*n,n,PROT_READ|PROT_WRITE));
    for (int i = 0; i < n; ++i) p[n+i] = i*3+7;
    assert(!mprotect(p+n,n,PROT_READ));
    for (int w = 8; w <= 16; w += 8) for (int i = 0; i <= 16; ++i) {
        memset(p+3*n,0x4b,n);
        unsigned char *src = i == 16 ? p+2*n-w : p+n+i;
        unsigned char *dst = i == 16 ? p+3*n : p+4*n-w-i;
        if (w == 8) copy8(dst,src);
        else copy16(dst,src);
        for (int j = 0; j < w; ++j) assert(dst[j] == (src[j]^0xa5));
        if (dst > p+3*n) assert(dst[-1] == 0x4b);
        if (dst+w < p+4*n) assert(dst[w] == 0x4b);
    }
    return munmap(p,5*n);
}
""")
    run(*CLANG, "-D_DARWIN_C_SOURCE", "-c", driver)
    for flags in (["-O0"], ["-O1", "-g"]):
        run(*CC, *flags, "-c", unit)
        run(*CLANG, "vector-guard.o", "vector-memory.o", "-o", "vector-guard")
        run("./vector-guard")
    print("ok   nine mixed vector ABI builds, unaligned NEON loads and stores at protected page boundaries")


def vector_transfers():
    # Generate independently of the builtin table. Every load or arithmetic
    # result is copied as bytes. Include guard bytes around every store so a
    # full-width write in place of a single-lane operation is observable.
    code = [r"""#include <arm_neon.h>
#include <stdio.h>
#include <string.h>
static FILE *out;
static unsigned char source[160] __attribute__((aligned(16)));
static unsigned char dest[96] __attribute__((aligned(16)));
static void dump(const void *p, unsigned n) { fwrite(p,1,n,out); }
"""]
    layout, functions, names = [], [], set()
    for prefix, stem in (("s", "int"), ("u", "uint"), ("f", "float")):
        for bits in (8, 16, 32, 64):
            if prefix == "f" and bits < 32:
                continue
            for size, q in ((8, ""), (16, "q")):
                lanes = size * 8 // bits
                suffix = prefix + str(bits)
                scalar = f"{stem}{bits}_t"
                vec = f"{stem}{bits}x{lanes}"
                name = f"test_{suffix}{q}"
                functions.append(name)
                code.append(f"static void {name}(void) {{")
                code.append(f"  const {scalar} *p = (const {scalar} *)source + 1;")
                code.append(f"  {scalar} *d = ({scalar} *)(dest + 16);")
                code.append(f"  {vec}_t a = vld1{q}_{suffix}(p), b = vld1{q}_{suffix}(p + {lanes});")

                def record(op, args, typ, count):
                    names.add(op)
                    label = f"{op}({args})"
                    if typ:
                        code.append(f"  {{ {typ}_t x = {label}; dump(&x,sizeof x); }}")
                    else:
                        code.append(f"  memset(dest,165,sizeof dest); {label}; dump(dest,sizeof dest);")
                    layout.append((count, label))

                for i in sorted({0, lanes // 2, lanes - 1}):
                    record(f"vext{q}_{suffix}", f"a,b,{i}", vec, size)
                if bits < 64 or prefix == "f":
                    record(f"vabd{q}_{suffix}", "a,b", vec, size)
                if prefix != "f" and bits < 64:
                    for op in ("vhadd", "vrhadd", "vhsub"):
                        record(f"{op}{q}_{suffix}", "a,b", vec, size)
                    wider = f"{stem}{bits * 2}x{64 // bits}"
                    for op in ("vaddl", "vsubl", "vmull", "vabdl", "vmovl"):
                        high = "_high" if q else ""
                        record(f"{op}{high}_{suffix}", "a" if op == "vmovl" else "a,b", wider, 16)
                if prefix != "f" and q and bits > 8:
                    for op in ("vmovn", "vqmovn", "vqmovun"):
                        if op == "vqmovun" and prefix != "s":
                            continue
                        target = "uint" if op == "vqmovun" else stem
                        record(f"{op}_{suffix}", "a", f"{target}{bits // 2}x{lanes}", 8)
                for n in range(1, 5):
                    typ = vec if n == 1 else f"{vec}x{n}"
                    total = n * size
                    code.append(f"  {typ}_t x{n} = vld{n}{q}_{suffix}(p);")
                    if n > 1:
                        record(f"vld{n}{q}_{suffix}", "p", typ, total)
                        record(f"vst{n}{q}_{suffix}", f"d,x{n}", None, 96)
                        record(f"vld1{q}_{suffix}_x{n}", "p", typ, total)
                        record(f"vst1{q}_{suffix}_x{n}", f"d,x{n}", None, 96)
                    record(f"vld{n}{q}_dup_{suffix}", "p", typ, total)
                    for i in sorted({0, lanes // 2, lanes - 1}):
                        record(f"vld{n}{q}_lane_{suffix}", f"p+3,x{n},{i}", typ, total)
                        record(f"vst{n}{q}_lane_{suffix}", f"d,x{n},{i}", None, 96)
                code.append("}")
    repeat = 17
    code.append(r"""int main(int argc,char **argv) {
    unsigned state = 17;
    if (argc!=2 || !(out=fopen(argv[1],"wb"))) return 1;
    for (int t=0;t<17;++t) {
        for (unsigned i=0;i<sizeof source;++i) {
            state = state * 1664525u + 1013904223u;
            unsigned x = state >> 24;
            if (t == 0) x = i;
            if (t == 1) x = 255;
            // Keep FP input lanes finite without constraining low bytes.
            source[i] = i%4==3 ? x&254 : x;
        }
""")
    code.extend(f"        {name}();" for name in functions)
    code.append("    }\n    return fclose(out)!=0;\n}")
    path = source("transfers.c", "\n".join(code))
    stride = sum(n for n, label in layout)
    for compiler in ([*CLANG, "-O2"], [*CC, "-O0"], [*CC, "-O1"], [*CC, "-O2", "-fuse-ld=metal"]):
        run(*compiler, path, "-o", "transfers")
        run("./transfers", "transfers.bin")
        result = Path("transfers.bin").read_bytes()
        assert len(result) == stride * repeat, (compiler, len(result), stride * repeat)
        if compiler[0] == CLANG[0]:
            reference = result
        elif result != reference:
            at = next(i for i,(x,y) in enumerate(zip(reference,result)) if x!=y)
            pos = at // stride * stride
            for length,label in layout:
                if at < pos + length:
                    raise AssertionError((compiler, label, at // stride, at - pos,
                                          reference[pos:pos+length].hex(), result[pos:pos+length].hex()))
                pos += length
    assert len(names) == 627
    print(f"ok   {len(names)} additional NEON names, {len(layout) * repeat:,} arithmetic and memory results")


def vector_structure_abi():
    source("struct-vector.h", r"""#include <arm_neon.h>
uint8x16x3_t shuffle3(uint8x16x3_t);
uint32x2x4_t rotate4(uint32x2x4_t);
void pixel(unsigned char *, const unsigned char *);
void row(unsigned char *, const unsigned char *);
void line(unsigned char *, const unsigned char *);
""")
    ops = source("struct-vector.c", r"""#include "struct-vector.h"
uint8x16x3_t shuffle3(uint8x16x3_t x) {
    uint8x16_t t=x.val[0]; x.val[0]=x.val[2]; x.val[2]=t;
    return x;
}
uint32x2x4_t rotate4(uint32x2x4_t x) {
    uint32x2_t t=x.val[0];
    for (int i=0;i<3;++i) x.val[i]=x.val[i+1];
    x.val[3]=t;
    return x;
}
void pixel(unsigned char *d, const unsigned char *s) {
    enum { LANE=5 };
    uint8x16x3_t x=vld3q_dup_u8(s);
    x=vld3q_lane_u8(s,x,LANE*3);
    vst3q_lane_u8(d,shuffle3(x),15);
}
void row(unsigned char *d, const unsigned char *s) {
    vst3q_u8(d,shuffle3(vld3q_u8(s)));
}
void line(unsigned char *d, const unsigned char *s) {
    vst4_u32((uint32_t *)d,rotate4(vld4_u32((const uint32_t *)s)));
}
""")
    driver = source("struct-driver.c", r"""#include "struct-vector.h"
#include <assert.h>
#include <sys/mman.h>
#include <unistd.h>
#include <string.h>
int main(void) {
    int n = (int)sysconf(_SC_PAGESIZE);
    unsigned char *p = mmap(0,5*n,PROT_NONE,MAP_ANON|MAP_PRIVATE,-1,0);
    assert(p!=MAP_FAILED);
    assert(!mprotect(p+n,n,PROT_READ|PROT_WRITE));
    assert(!mprotect(p+3*n,n,PROT_READ|PROT_WRITE));
    for(int i=0;i<n;i++) p[i+n]=(i*5+23);
    assert(!mprotect(p+n,n,PROT_READ));
    for(int mode=0;mode<3;mode++) for(int off=0;off<=16;off++) {
        int w=mode==0 ? 3 : mode==1 ? 48 : 32;
        int delta=mode==2 ? 4*off : off;
        unsigned char *s=off==16 ? p+n : p+2*n-w-delta;
        unsigned char *d=off==16 ? p+3*n : p+4*n-w-delta;
        memset(p+3*n, 0x96, n);
        if(mode==0) pixel(d,s);
        if(mode==1) row(d,s);
        if(mode==2) line(d,s);
        for(int j=0;j<w;j++) {
            int k=mode==2 ? (j&~15)+((j+4)&15) : (j/3)*3+2-j%3;
            assert(d[j]==s[k]);
        }
        if(d>p+3*n) assert(d[-1]==0x96);
        if(d+w<p+4*n) assert(d[w]==0x96);
    }
    uint8x16x3_t a=shuffle3(vld3q_u8(p+n));
    uint32x2x4_t b=rotate4(vld4_u32((const uint32_t *)(p+n)));
    assert(a.val[1][12]==p[n+37] && a.val[0][15]==p[n+47]);
    assert(b.val[3][1]==((uint32_t *)(p+n))[4]);
    return munmap(p,5*n);
}
""")
    for cc, label in (([*CLANG, "-D_DARWIN_C_SOURCE", "-O2"], "clang"), ([*CC, "-O0"], "zero"), ([*CC, "-O2"], "two")):
        run(*cc, "-c", ops, "-o", f"struct-ops-{label}.o")
        run(*cc, "-c", driver, "-o", f"struct-driver-{label}.o")
    for first in ("clang", "zero", "two"):
        for second in ("clang", "zero", "two"):
            run(*CLANG, f"struct-driver-{first}.o", f"struct-ops-{second}.o", "-o", "vector-guard")
            run("./vector-guard")
    invalid = [
        "void f(uint8_t *p, int i){vld3_lane_u8(p,vld3_u8(p),i);}",
        "void f(uint8_t *p){vld3_lane_u8(p,vld3_u8(p),8);}",
        "void f(uint8_t *p){vst3q_lane_u8(p,vld3q_u8(p),-1);}",
        "void f(uint8x8_t a){vext_u8(a,a,8);}",
        "void f(uint16x8_t a){vextq_u16(a,a,16);}",
        "void f(uint8_t *p){vld3_lane_u8(p,vld2_u8(p),0);}",
        "void f(uint8_t *p){vst3_u8(p,vld3q_u8(p));}",
        "void f(const uint8_t *p){vst3_u8(p,vld3_u8(p));}",
        "void f(uint8_t *p){vld4q_s32(p);}",
        "void f(uint8_t *p){__metalc_neon(uint8x16_t,599,p);}",
        "void f(uint8_t *p){__metalc_neon(uint8x8x3_t,512,p);}",
        "void f(uint8_t *p){__metalc_neon(uint8x8x3_t,597,p);}",
    ]
    for bad in invalid:
        run(*CC, "-c", source("vector-invalid.c", '#include <arm_neon.h>\n' + bad), fails=True)
    print("ok   NEON structure arguments and results, exact transfers at page ends, invalid lanes and tuple types")


def vector_matrix():
    # Construct the expected families independently of the compiler header.
    # Save every result, including comparison masks and reinterpreted floats.
    types = [(s + str(w), w, t + str(w)) for s, t in
             (("s", "int"), ("u", "uint"), ("f", "float"))
             for w in (8, 16, 32, 64) if s != "f" or w >= 32]
    code = ["""#include <arm_neon.h>
#include <stdio.h>
static FILE *out;
static uint64_t state = 1;
static uint64_t next(void) {
    state = state * 6364136223846793005ULL + 1442695040888963407ULL;
    return state;
}
static void save8(uint8x8_t x) { fwrite(&x, 8, 1, out); }
static void save16(uint8x16_t x) { fwrite(&x, 16, 1, out); }"""]
    calls = []
    layout = []
    macros = set()
    for q, size in (("", 8), ("q", 16)):
        for name, bits, base in types:
            count = size * 8 // bits
            vec = f"{base}x{count}_t"
            signed, fp = name[0] == "s", name[0] == "f"
            function = f"test{q}_{name}"
            calls.append(function + "();")
            code.append(f"""static void {function}(void) {{
    {base}_t a[{count}], b[{count}];
    uint{bits}x{count}_t mask = {{0}};
    int{bits}x{count}_t shift = {{0}};
    for (int j = 0; j < {count}; ++j) {{""")
            if fp:
                code.append("""        a[j] = (int)next() / 1536.0;
        b[j] = (1.0 + (unsigned)next()) / 1792.0;""")
            else:
                code.append("        a[j] = next(); b[j] = next();")
            code.append(f"""        mask[j] = next(); shift[j] = (int)(next() % {2*bits+1}) - {bits};
    }}
    {vec} x = vld1{q}_{name}(a), y = vld1{q}_{name}(b);
    vst1{q}_{name}(a, y);""")
            macros.update([f"vld1{q}_{name}", f"vst1{q}_{name}"])

            def save(expr):
                code.append(f"    save{size}((uint8x{size}_t)({expr}));")
                layout.append((size, f"{name} {expr}"))

            def intrinsic(op, args):
                tag = "" if op in ("vget_low", "vget_high", "vcombine") else q
                variant = "_n" if op in ("vmov", "vdup") else ""
                macro = op + tag + variant + "_" + name
                macros.add(macro)
                return macro + "(" + args + ")"

            save(intrinsic("vld1", "a"))
            for op in ("vdup", "vmov"):
                save(intrinsic(op, "x[0]"))
            pairs = ["vadd", "vsub", "vceq", "vcgt", "vcge", "vclt", "vcle"]
            unary = []
            if fp or bits < 64:
                pairs += ["vmul", "vmin", "vmax"]
            if signed or fp:
                unary += ["vneg", "vabs"]
            if fp:
                pairs.append("vdiv")
                save(intrinsic("vsqrt", "y"))
                for op in ("vfma", "vfms"):
                    save(intrinsic(op, "x,y,x"))
            else:
                pairs += ["vand", "vorr", "veor", "vbic", "vorn", "vtst", "vqadd", "vqsub"]
                if signed:
                    unary += ["vqneg", "vqabs"]
                if bits < 64:
                    unary += ["vclz", "vmvn"]
                    if signed:
                        unary.append("vcls")
                if bits == 8:
                    unary.append("vcnt")
                unary += ["vrev" + str(w) for w in (16, 32, 64) if w > bits]
                save(intrinsic("vshl", "x,shift"))
            for op in unary:
                save(intrinsic(op, "x"))
            for op in pairs:
                save(intrinsic(op, "x,y"))
            save(intrinsic("vbsl", "mask,x,y"))
            if q:
                low, high = intrinsic("vget_low", "x"), intrinsic("vget_high", "y")
                save(intrinsic("vcombine", high + "," + low))
            for other, _, _ in types:
                if other == name:
                    continue
                macro = f"vreinterpret{q}_{other}_{name}"
                macros.add(macro)
                save(macro + "(x)")
            for expr in ("x + y", "x - y", "x * y", "-x", "x != y", "x <= y"):
                save(expr)
            if not fp:
                save("x ^ ~y")
                save("x >> 1")
            code.append("    x += y;")
            save("x")
            code.append("}")
    iterations = 64
    code += ['int main(void) { out = fopen("vectors.bin", "wb"); if (!out) return 1;',
             f"for (int i = 0; i < {iterations}; ++i) {{", *calls, "}", "return fclose(out); }"]
    unit = source("vectors.c", "\n".join(code))
    stride = sum(size for size, _ in layout)
    expected = None
    for cc in (CLANG, [*CC, "-O0"], [*CC, "-O1"]):
        run(*cc, unit, "-o", "vectors")
        run("./vectors")
        actual = Path("vectors.bin").read_bytes()
        assert len(actual) == stride * iterations
        if expected is None:
            expected = actual
        elif actual != expected:
            offset = next(i for i, (x, y) in enumerate(zip(actual, expected)) if x != y)
            pos = offset // stride * stride
            for size, label in layout:
                if offset < pos + size:
                    raise AssertionError((cc, label, offset // stride, expected[pos:pos+size].hex(),
                                          actual[pos:pos+size].hex()))
                pos += size
    assert len(macros) == 756
    print(f"ok   {len(macros)} NEON names, {len(layout)*iterations:,} vector results at both optimization levels")


def vector_registers():
    # Give the allocator aliases, live ranges across joins, more locals
    # than available SIMD registers and destructive three-input operations.
    rng = random.Random(712913)
    code = ["""#include <arm_neon.h>
#include <stdio.h>
typedef uint16x8_t V;
typedef float32x4_t F;
typedef uint64x2_t W;
static V values[32];
static void pressure(uint16_t *data, int n) {"""]
    for j in range(24):
        qual = "volatile " if j == 0 else ""
        code.append(f"    {qual}V v{j} = vld1q_u16(data + {j * 8});")
    code += ["""    V *alias = &v1;
    for (int i = 0; i < n; ++i) {
        *alias = vaddq_u16(*alias, v0);
        v2[i & 7] ^= v1[3];
        v0 = vaddq_u16(v1, v2);"""]
    for j in range(120):
        d, a, b, c = [f"v{rng.randrange(24)}" for _ in range(4)]
        expr = rng.choice([f"vaddq_u16({a},{b})", f"vmulq_u16({a},{b})",
                           f"vsubq_u16({a},{b})", f"vbslq_u16({a},{d},{c})",
                           f"vminq_u16({a},{b})", f"vbslq_u16({a},{b},{d})",
                           f"({a} ^ {b}) + {c}", f"vrev64q_u16({b})",
                           f"((i & 1) ? {c} + {b} : {a} * {c})"])
        code.append(f"        {d} = {expr};")
    code.append("    }")
    for j in range(24):
        code.append(f"    vst1q_u16(data + {j * 8}, v{j});")
    code.append("""}
static void fixed(float *p, uint64_t *r) {
    F a = vld1q_f32(p), b = vld1q_f32(p+4), c = vld1q_f32(p+8);
    W x = vld1q_u64(r), y = vld1q_u64(r+2);
    for (int i = 0; i < 5; ++i) {
        b = vfmaq_f32(a,b,c);
        c = vfmsq_f32(a,b,c);
        a = vaddq_f32(a,b);
        y = x*y;
        x = y >> 3;
    }
    vst1q_f32(p,a); vst1q_f32(p+4,b); vst1q_f32(p+8,c);
    vst1q_u64(r,x); vst1q_u64(r+2,y);
}
static int calls;
static V once(uint16_t *p) { ++calls; return vld1q_u16(p); }
static V combine(uint16_t *p) {
    V v = vdupq_n_u16(4);
    V *ptr = &v;
    *ptr++ += once(p);
    if (ptr != &v+1) calls = -100;
    return vbslq_u16(v, vaddq_u16(v,v), vmulq_u16(v,v));
}
int main(void) {
    uint16_t buffer[192];
    float f[12];
    uint64_t r[4];
    FILE *out = fopen("pressure.bin","wb");
    if (!out) return 1;
    for (unsigned round = 0; round < 64; ++round) {
        for (int j = 0; j < 192; ++j) buffer[j] = j*3127u + round*599u;
        for (int j = 0; j < 12; ++j) f[j] = (j + round) / 512.0f;
        for (int j = 0; j < 4; ++j) r[j] = (0x987654321abcde01ULL + round + j*137) | 1;
        pressure(buffer, round % 9);
        fixed(f,r);
        values[round%32] = combine(buffer);
        fwrite(buffer, sizeof(buffer), 1, out);
        fwrite(f, sizeof(f), 1, out);
        fwrite(r, sizeof(r), 1, out);
    }
    fwrite(values, sizeof(values), 1, out);
    return calls != 64 || fclose(out);
}""")
    unit = source("pressure.c", "\n".join(code))
    expected = None
    for compiler in (CLANG, [*CC, "-O0"], [*CC, "-O1", "-g"]):
        run(*compiler, "-c", unit)
        run(*CLANG, "pressure.o", "-o", "pressure")
        run("./pressure")
        result = Path("pressure.bin").read_bytes()
        if expected is None:
            expected = result
        assert result == expected and len(result) == 30208
    disassembly = run("xcrun", "otool", "-tvV", "pressure.o").stdout
    assert re.search(r"\bv(?:1[89]|2\d|3[01])\b", disassembly)
    print("ok   24 live vectors, destructive operations, aliased and volatile lanes, spills and calls")


def vector_conversions():
    unit = source("vector-convert.c", r"""
#include <arm_neon.h>
typedef char Chars __attribute__((vector_size(16)));
typedef long Longs __attribute__((vector_size(16)));
static int16x8_t words;
_Static_assert(sizeof(words[0]) == 2, "lane");
int main(void) {
    int8x16_t a = vdupq_n_s8(-1);
    uint8x16_t b = vdupq_n_u8(129);
    Longs z = {0,1};
    Chars c = a < a;
    int64x2_t d = z == z;
    _Static_assert(_Generic(c, Chars: 1, default: 0), "char mask");
    _Static_assert(_Generic(d, int64x2_t: 1, default: 0), "wide mask");
    if (!_Generic(a != a, Chars: 1, default: 0) ||
        !_Generic(b == b, Chars: 1, default: 0) ||
        !_Generic(z <= z, int64x2_t: 1, default: 0)) return 1;
    int16x8_t p = vdupq_n_s16(12);
    int16x8_t q = (p + 65535) - 2;
    int16x8_t t = (-32768) + p;
    uint16x8_t r = vdupq_n_u16(0) + (-1);
    int bits = 1;
    if (q[7] != 9 || t[3] != -32756 || (r >> bits)[4] != 32767) return 2;
    float32x4_t f = vdupq_n_f32(0.25f);
    float32x4_t g = 1.25 + f + 16777218;
    if (g[2] != 16777220.0f) return 3;
    uint32x4_t raw = {0x7fc00001,0x80000000,0x7f800000,0xff800000};
    float32x4_t specials = vreinterpretq_f32_u32(raw);
    int32x4_t different = specials != specials;
    int32x4_t le = specials <= f;
    if (different[0] != -1 || different[1] || le[0] || le[1] != -1 || le[2] || le[3] != -1) return 4;
    return c[0] != 0 || d[0] != -1;
}
""")
    for char in ("-fsigned-char", "-funsigned-char"):
        for cc in (CLANG, [*CC, "-O0"], [*CC, "-O1"]):
            run(*cc, char, unit, "-o", "vector-convert")
            run("./vector-convert")
    print("ok   vector comparison types, NaNs, signed zeros and scalar broadcasts in both char modes")


def vector_diagnostics():
    prefix = """typedef short V __attribute__((vector_size(16)));
typedef float F __attribute__((ext_vector_type(4)));
typedef short D __attribute__((neon_vector_type(4)));
"""
    invalid = (
        "typedef int A __attribute__((vector_size(0)));",
        "typedef int A __attribute__((vector_size(12)));",
        "typedef float A __attribute__((vector_size(32)));",
        "typedef int *A __attribute__((vector_size(16)));",
        "typedef void A __attribute__((vector_size(16)));",
        "typedef _Bool A __attribute__((neon_vector_type(16)));",
        "typedef int A __attribute__((ext_vector_type(4294967300UL)));",
        "typedef V A __attribute__((vector_size(16)));",
        "typedef int A __attribute__((vector_size(-1)));",
        "typedef int A __attribute__((neon_vector_type(3)));",
        "V f(V a,F b){return a+b;}",
        "int f(V a){return a?1:0;}",
        "V f(D a){return (V)a;}",
        "V f(V a){return a + (void*)0;}",
        "V f(V a){return a + 65536;}",
        "V f(V a){return -32769 + a;}",
        "V f(V a, int x){return a + x;}",
        "V f(V a, unsigned short x){return x + a;}",
        "F f(F a){return a + 0.1;}",
        "F f(F a){return a + 16777217;}",
        "F f(F a, double x){return x - a;}",
        "F f(F a, int x){return a * x;}",
        "V f(V a){return a / a;}",
        "F f(F a){return ~a;}",
        "F f(F a,F b){return a & b;}",
        "V f(V a){return a << (float)2;}",
        "void f(const V a){a[1]=0;}",
        "void f(V a){(a+a)[0]=0;}",
        "short *f(V *a){return &(*a)[2];}",
        "V f(V a){return __metalc_neon(V,999,a);}",
        "V f(V a){return __metalc_neon(V,43,a);}",
        "V f(V a){return __metalc_neon(V,43,a,a,a);}",
        "V f(V a){return __metalc_neon(V,512,a);}",
        "V f(V a){return __metalc_neon(V,514,a);}",
        "V f(V a){return __metalc_neon(V,43,a,1);}",
        "void f(V a, const short *p){__metalc_neon(V,513,p,a);}",
        "void f(V a){__metalc_neon(int,43,a,a);}",
        "V f(V a){return __metalc_neon(V,43.0,a,a);}",
    )
    for i, case in enumerate(invalid):
        src = source("bad-vector.c", prefix + "int active;\n" + case + "\n")
        result = run(*CC, "-c", src, fails=True)
        assert "error:" in result.stderr, (i, case)
    print(f"ok   {len(invalid)} malformed vector attributes, types, lvalues and intrinsic calls rejected")


def alignment_abi():
    mixed_calls("alignment")
    print("ok   16-byte static and automatic storage, integer and HFA spills and variadic calls in nine mixed builds")


def block_externs():
    provider = source("external.c", """struct Data {long n;};
const struct Data foreign={12};
int sum(int x,int y){return x+y;}
int var=6;
int data[4]={2,5,9,4};
int next[5];
int twice(int n){return n*2;}
int (*cb)(int)=twice;
int matrix[3][4]={{3},{7},{9}};""")
    caller = source("imports.c", """struct Data {long n;};
static int internal=42;
static int plus(int n) {return n+1;}
extern int next[5];
int get(void){extern const struct Data foreign;return foreign.n;}
int later(void){extern int arr[3];return sizeof arr+arr[1];}
int arr[]={7,3,5};
int read_data(void) {
    extern int data[4], var, sum(int,int);
    extern int data[];
    static const int *tail=&data[3];
    static unsigned long bytes=sizeof data;
    if(sizeof data!=16 || *tail!=4 || bytes!=16) return 0;
    return sum(data[2],var);
}
int main(void){
    int var=19;
    if(get()!=12 || read_data()!=15 || later()!=15 || sizeof arr!=12) return 1;
    {
        extern int var;
        extern int sum(int,int),(*cb)(int);
        extern int matrix[][4];
        extern int next[];
        if(cb(var)!=12 || sum(var,1)!=7 || matrix[1][0]!=7 || sizeof matrix[1]!=16 || sizeof next!=20) return 2;
        var=8;
    }
    if(var!=19 || read_data()!=17) return 3;
    extern int internal,plus(int);
    if (plus(internal)!=43) return 4;
    extern int data[];
    extern int data[4];
    if(sizeof data !=16) return 5;
    return 0;
}""")
    for cc, mode in ((CC, "opt"), ([*CC, "-O0"], "plain"), (CLANG, "clang")):
        run(*cc, "-c", provider, "-o", f"external-{mode}.o")
        run(*cc, "-c", caller, "-o", f"imports-{mode}.o")
    for lib, main in (("opt", "plain"), ("plain", "opt"), ("opt", "clang"), ("clang", "opt")):
        run(*CLANG, f"external-{lib}.o", f"imports-{main}.o", "-o", "scoped")
        run("./scoped")
    print("ok   block extern visibility, composite bounds, callbacks and shared linkage with Clang")


def universal_characters():
    rng = random.Random(789)
    values = [0x24, 0x40, 0x60, 0xa0, 0xff, 0x7ff, 0x800, 0x20ac, 0xd7ff, 0xe000,
              0xffff, 0x10000, 0x1f34e, 0x10ffff]
    values += [cp for cp in (rng.randrange(0xa0, 0x110000) for _ in range(2000))
               if cp < 0xd800 or cp > 0xdfff]
    escapes = "".join(f"\\u{cp:04x}" if cp <= 0xffff else f"\\U{cp:08X}" for cp in values)
    encoded = "".join(map(chr, values)).encode()
    test = source("ucn.c", r'''#include <stdio.h>
#define TEXT "''' + escapes + r'''"
#if '\u0024' != '$' || '\U00000040' != '@'
#error bad single byte
#endif
static const char bytes[]=TEXT "\0Z";
const char *ptr=TEXT;
struct P { char x[sizeof("\u20ac")]; };
static char one[3]="\u20ac";
int main(void) {
    char local[] = "\U0001F34e" "\u00A0A" "\0" "\\u00ff" "\377";
    if (sizeof(struct P)!=4 || sizeof "\U0010FFFF"!=5 || '\u0060'!=96) return 1;
    if (sizeof bytes != sizeof(TEXT)+2) return 2;
    fwrite(bytes,1,sizeof bytes,stdout);
    fwrite(ptr,1,sizeof(TEXT),stdout);
    fwrite(one,1,sizeof one,stdout);
    fwrite(local,1,sizeof local,stdout);
    return 0;
}
''')
    expected = (encoded + b"\0Z\0" + encoded + b"\0" + "€🍎\u00a0A".encode() +
                b"\0\\u00ff\xff\0")
    for compiler in (CLANG, [*CC, "-O0"], CC):
        run(*compiler, test, "-o", "ucn")
        assert subprocess.check_output(["./ucn"]) == expected
    print(f"ok   {len(values)} universal character names, signed bytes and UTF-8 object contents match Clang")


def wide_characters():
    fixture = ROOT / "tests/wide.c"
    for compiler in (CLANG, [*CC, "-O0", "-funsigned-char"], CC):
        run(*compiler, fixture, "-o", "wide")
        assert run("./wide").stdout == "e9 6c e8 76 65 20 1f600 5c04 e9 1f680 ffffffff 0 "

    # The 32-bit unit stream is checked against an independent scalar
    # list, including raw multibyte source, UCNs and embedded zeros.
    rng = random.Random(32206)
    values = [0xa0, 0x7ff, 0x800, 0x20ac, 0xd7ff, 0xe000, 0xffff, 0x10000, 0x10ffff]
    values += [v for v in (rng.randrange(0xa0, 0x110000) for _ in range(2048))
               if not 0xd800 <= v <= 0xdfff]
    raw = "".join(chr(v) for v in values)
    escaped = "".join(f"\\U{v:08x}" for v in values)
    text = source("wide-stream.c", f'''#include <stdio.h>
static const int a[]=L"{raw}" "\\0!" ;
static const int *p="{escaped}" L"\\0!";
int main(void) {{
    int b[]={{ "{raw}" L"\\0!" }};
    fwrite(a,1,sizeof a,stdout);
    fwrite(p,1,sizeof a,stdout);
    fwrite(b,1,sizeof b,stdout);
    return 0;
}}
''')
    expected = b"".join(v.to_bytes(4, "little") for v in values + [0, 33, 0])
    for compiler in (CLANG, CC):
        run(*compiler, text, "-o", "wide-stream")
        assert subprocess.check_output(["./wide-stream"]) == expected * 3

    # Split before and inside the prefix, quotes, multibyte sequences,
    # escapes and terminator. Preserve array sizes through concatenation.
    units = []
    for j in range(128):
        prefix = f'const int *s{j}="x" '
        units.append(prefix + " " * ((j - len(prefix)) % 128) + 'L"雪😀" "\\x100";' +
                     f"int c{j}(void){{return L'🍎' + s{j}[1];}}")
    files = [source(f"wide{j}.c", unit) for j, unit in enumerate(units)]
    run(*CC, "--repeat", "2", "-c", *files)
    checks = [f"extern const int *s{j}; int c{j}(void);" for j in range(128)]
    checks.append("int main(void){")
    for j in range(128):
        checks.append(f"if ((unsigned long)s{j}%4 || s{j}[0]!='x'|| s{j}[2]!=128512 ||"
                      f"s{j}[3]!=256 || s{j}[4] || c{j}()!=0x1f34e + 0x96ea) return 1;")
    caller = source("wide-check.c", "\n".join(checks) + "return 0;}")
    run(*CLANG, caller, *(p.with_suffix(".o") for p in files), "-o", "wide-edges")
    run("./wide-edges")

    errors = [b"int c=L'';", b"int c=L'xy';", br"int c=L'\uD800';", br"int c=L'\U00110000';",
              br"int c=L'\x100000000';", br'int *s=L"\x";', br'int *s=L"\x100000000";',
              b'int *s=L"\xc0\x80";', b'int *s=L"\xe0\x80\x80";', b'int *s=L"\xed\xa0\x80";',
              b'int *s=L"\xf4\x90\x80\x80";', b'int *s=L"\xe2";', b'int *s="\xff" L"";',
              b'char bad[]=L"x";', b'int bad[]="s";', b'unsigned bad[]=L"s";',
              b'int *p=L"abc"+5;', b'int small[2]=L"abc";', b'int x(void){__asm__(L"nop");return 0;}']
    for code in errors:
        Path("bad-wide.c").write_bytes(code)
        assert "error:" in run(*CC, "-c", "bad-wide.c", fails=True).stderr
    print(f"ok   {len(values)} wide scalars, 128 chunk offsets, {len(errors)} diagnostics and Darwin wide APIs")


def unicode_literals():
    fixture = ROOT / "tests/unicode.c"
    for cc in (CLANG + ["-std=c11"], CC + ["-O0", "-std=c11"],
               CC + ["-O1", "-std=gnu17", "-funsigned-char"]):
        run(*cc, fixture, "-o", "unicode")
        run("./unicode")

    # In C99 all three spellings can still be macro names adjacent
    # to an ordinary literal. Change modes within a resident worker.
    modes = source("mode.c", r'''#define u "x"
#define U "y"
#define u8 "z"
#if __STDC_VERSION__ < 201112L
_Static_assert(sizeof(u"a") == 3 && sizeof(U"a") == 3 && sizeof(u8"a") == 3, "plain");
#else
_Static_assert(sizeof(u"a") == 4 && sizeof(U"a") == 8 && sizeof(u8"a") == 2, "prefixed");
#endif
long version = __STDC_VERSION__;
''')
    for mode, version in [("c11", 201112), ("gnu99", 199901), ("c17", 201710), ("gnu11", 201112),
                          ("c18", 201710), ("gnu18", 201710), ("c99", 199901), ("c23", 202311),
                          ("gnu23", 202311), ("gnu2x", 202311), ("c2x", 202311)]:
        flags = ["-std=gnu17", "-std=" + mode]
        run(*CC, *flags, "-c", modes)
        assert str(version) + "L" in run(*CC, *flags, "-E", modes).stdout
    run(*CC, "-c", modes)
    run(*CC, "-std=gnu11", "-c", source("gnu-mode.c", "int g(){return ({int x=u'A';x;});}"))
    run(*CC, "-std=gnu11", "-std=c17", "-c", "gnu-mode.c", fails=True)

    # Generate code units independently. Test raw vs escaped text,
    # numeric escapes, zeroes, concatenation in either direction,
    # bounded arrays, an address constant and stack initialization.
    rng = random.Random(271828)
    values = [0xa0, 0x7ff, 0x800, 0x20ac, 0xd7ff, 0xe000, 0xffff, 0x10000, 0x10ffff]
    values += [v for v in (rng.randrange(0xa0, 0x110000) for _ in range(2048))
               if not 0xd800 <= v <= 0xdfff]
    raw = "".join(chr(v) for v in values)
    escaped = "".join(f"\\U{v:08x}" for v in values)
    streams = [("u8", "char", "utf-8"), ("u", "unsigned short", "utf-16-le"),
               ("U", "unsigned", "utf-32-le")]
    for prefix, typ, encoding in streams:
        text = source("utf-stream.c", f'''#include <stdio.h>
static const {typ} a[]={prefix}"{raw}" "\\0!" ;
static const {typ} *p="{escaped}" {prefix}"\\0!";
int main(void) {{
    {typ} b[]={{ "{raw}" {prefix}"\\0!" }};
    fwrite(a,1,sizeof a,stdout);
    fwrite(p,1,sizeof a,stdout);
    fwrite(b,1,sizeof b,stdout);
    return 0;
}}
''')
        expected = (raw + "\0!\0").encode(encoding)
        for compiler in (CLANG, CC):
            run(*compiler, "-std=c11", text, "-o", "utf-stream")
            assert subprocess.check_output(["./utf-stream"]) == expected * 3

    # Place all five kinds of prefix at each possible byte in a chunk.
    # Pad one file across 16 KiB blocks to exercise the composed scan.
    files = []
    for j in range(128):
        text = " " * (262144 - 128 if j == 127 else 0)
        def at(start, literal):
            return start + " " * ((j - len(start.encode())) % 128) + literal
        text = at(text + f'const char *x{j} = ', 'u8"雪🌊";\n')
        text = at(text + f'const unsigned short *y{j} = "A" ', 'u"雪🌊";\n')
        text = at(text + f'const unsigned *z{j} = ', 'U"雪🌊";\n')
        text = at(text + f'int f{j}(void) {{ return ', "u'雪' + ")
        text = at(text, "U'🌊'; }\n")
        files.append(source(f"utf{j}.c", text))
    run(*CC, "-std=c17", "--repeat", "2", "-c", *files)
    checks = [f"extern const char *x{j}; extern const unsigned short *y{j}; "
              f"extern const unsigned *z{j}; int f{j}(void);" for j in range(128)]
    checks.append("int main(void){")
    for j in range(128):
        checks.append(f"if ((unsigned char)x{j}[6]!=138 || x{j}[7] || y{j}[1]!=0x96ea || "
                      f"y{j}[2]!=0xd83c || y{j}[3]!=0xdf0a || y{j}[4] || z{j}[1]!=0x1f30a || "
                      f"z{j}[2] || f{j}()!=0x96ea+0x1f30a) return 1;")
    caller = source("unicode-check.c", "\n".join(checks) + "return 0;}")
    run(*CLANG, caller, *(p.with_suffix(".o") for p in files), "-o", "unicode-edges")
    run("./unicode-edges")

    for a, b in permutations(("u8", "u", "U", "L"), 2):
        bad = source("utf-mixed.c", f'int x=sizeof({a}"1" "2" {b}"3");')
        error = run(*CC, "-std=c11", "-c", bad, fails=True)
        assert "incompatible string encoding prefixes" in error.stderr
    errors = [br"int c=u'\U00010000';", "int c=u'🌊';".encode(), br"int c=u'\x10000';",
              br"int c=U'\x100000000';", br"int c=u8'x';", br"int c=u'\udfff';",
              br'unsigned short a[]=u"\x10000";', br'unsigned a[]=U"\U00110000";',
              br'char a[]=u8"\x100";', b'unsigned short a[]=u"\xc0\x80";',
              b'unsigned a[]=U"\xed\xa0\x80";', b'char a[]=u8"\xf4\x90\x80\x80";',
              b'int a[]=U"x";', b'unsigned a[]=u"x";', b'char a[]=u"x";',
              b'unsigned short a[1]=u"ab";', b'unsigned short *p=u"x"+3;']
    for code in errors:
        Path("utf-bad.c").write_bytes(code)
        assert "error:" in run(*CC, "-std=c11", "-c", "utf-bad.c", fails=True).stderr
    print(f"ok   C11 and C17, {len(values)} Unicode scalars in three encodings, 128 chunk offsets and 12 prefix conflicts")


def c23_abi():
    test = ROOT / "tests/c23.c"
    compilers = [CLANG + ["-std=c23", "-O2"], CC + ["-std=c23", "-O0"],
                 CC + ["-std=gnu2x", "-O1"], CC + ["-std=c2x", "-O2"]]
    expected = "".join(f"{i + 5} 37.500 {1047 + i}\n" for i in range(4))
    for k, cc in enumerate(compilers):
        run(*cc, "-c", test, "-o", f"callee{k}.o")
        run(*cc, "-DCALLER", "-c", test, "-o", f"caller{k}.o")
    for i in range(len(compilers)):
        for j in range(len(compilers)):
            run(*CLANG, f"caller{i}.o", f"callee{j}.o", "-o", "c23-call")
            result = run("./c23-call")
            assert result.stdout == expected, (i, j, result)
    print("ok   C23 bool, nullptr_t, auto, typeof, UTF-8, and variadic calls across 16 ABI pairings")


def c23_preprocessing():
    macros = r"""
#define EMPTY
#define ONLY(x, ...) __VA_OPT__(x)
#define BAD(x,y) x
#define TEXT(...) #__VA_ARGS__
#define EXPAND(...) TEXT(__VA_ARGS__)
#define TWO(prefix,...) prefix __VA_OPT__(, __VA_ARGS__)
#define STR(x,...) #__VA_OPT__(x + __VA_ARGS__)
#define JOIN(x,...) left ## __VA_OPT__(x) ## right
#define CHAIN(x,...) __VA_OPT__(a x ## x) ## b
#define RAW(x,...) __VA_OPT__(x ## __VA_ARGS__) #__VA_ARGS__
#define WORD 34
#define FAKE(...) EMPTY
#define STR2(x,...) #__VA_OPT__(x##x x##x)
#define XSEP(...) __VA_OPT__((1, 2)) __VA_OPT__(= 17) __VA_OPT__()
#define RECURSE(n,...) n __VA_OPT__(RECURSE(__VA_ARGS__))
ONLY(BAD())
ONLY(BAD(), EMPTY)
ONLY(__COUNTER__, FAKE(aa))
__COUNTER__
TWO(5,EMPTY)
TWO(6,1,2)
STR(WORD)
STR(WORD, WORD)
JOIN(WORD, )
JOIN(WORD, EMPTY)
JOIN(WORD, YES)
CHAIN(, 2)
STR2(, 3)
STR2(a, 3)
RAW(abc, WORD)
RAW(WORD, EMPTY)
XSEP(0)
XSEP()
RECURSE(1,2,3)
EXPAND(TWO(hello, world))
EXPAND(TWO(hello))
EXPAND(TWO(hello, EMPTY))
EXPAND(TWO(hello, ,))
#define TEST(a,...) __VA_OPT__(a, __VA_ARGS__)
TEST(__COUNTER__,__COUNTER__)
#define CALL(...) __VA_OPT__(TWO(17,__VA_ARGS__))
CALL(1,
     2)
#define OTHER(...)
#if false
#error false
#elifndef WORD
#error present
#elifdef WORD
    twenty_three
#else
#error missed
#endif
"""
    def normalized(text):
        # -E inserts conservative token gaps in MetalC. Keep whitespace
        # within stringified arguments significant.
        return re.findall(r'"(?:\\.|[^"\\])*"|\w+|[^\s]', text)
    path = source("vopt.c", macros)
    oracle = normalized(run(*CLANG, "-std=c23", "-E", "-P", path).stdout)
    for full in (False, True):
        prefix = ""
        if full:
            # Consume the 16,384-entry replacement cache before these macros.
            prefix = "".join(f"#define F{i} 0 + 1 + 2 + 3 + 4\n" for i in range(1900))
        source("vopt.c", prefix + macros)
        for mode in ["c23", "gnu23"]:
            actual = normalized(run(*CC, "-std=" + mode, "-E", path).stdout)
            assert actual == oracle, (full, mode, actual, oracle)

    # A top-level elifdef disables the usual #ifndef include-guard shortcut.
    source("branch23.h", "#ifndef HIT\n#define HIT\nint a;\n#elifdef HIT\nint b;\n#endif\n")
    path = source("branch23.c", '#include "branch23.h"\n#include "branch23.h"\nint main(){return a+b;}\n')
    run(*CC, "-std=c23", path, "-o", "branch23")
    run("./branch23")

    # Cross line-splice and normalization chunk boundaries in both a
    # digit separator and a prefixed character. Retain original spelling.
    lines = ["#define SPELL(x) #x\n", "int main(){\n"]
    for i in range(512):
        lines.append(" " * (i % 512) + "if (0xA'\\\nB/**/ != 171 || u8'/'!=47 || 4'0!=40) return 1;\n")
    lines.append("return SPELL(4'32)[1] != '\\'';\n}\n")
    path = source("chunks23.c", "".join(lines))
    for cc in (CLANG, CC):
        run(*cc, "-std=c23", path, "-o", "chunks23")
        run("./chunks23")
    print("ok   C23 optional arguments, token pasting, stringification, cached and rescanned macros, literal edges")


def c23_bits():
    import struct
    # The macOS SDK in Xcode 27.2 has no stdbit.h. Check the semantics
    # with integer bit lengths, avoiding the compiler's own bit builtins.
    ranks = [("unsigned char", "uc", 8), ("unsigned short", "us", 16), ("unsigned", "ui", 32),
             ("unsigned long", "ul", 64), ("unsigned long long", "ull", 64)]
    names = ("leading_zeros leading_ones trailing_zeros trailing_ones first_leading_zero "
             "first_leading_one first_trailing_zero first_trailing_one count_zeros count_ones "
             "has_single_bit bit_width bit_floor bit_ceil").split()
    source_lines = [r"""
#include <limits.h>
#include <stdint.h>
#include <stdio.h>
#include <stdbit.h>
#include <stdckdint.h>
#include <assert.h>
#include <stdalign.h>
#include <stdbool.h>
#include <uchar.h>
#include <threads.h>
#if defined(bool) || defined(true) || defined(false) || defined(alignas) || defined(alignof) || \
    defined(static_assert) || defined(thread_local)
#error keyword shadowed by a macro
#endif
#if __STDC_ENDIAN_NATIVE__ != __STDC_ENDIAN_LITTLE__ || __STDC_ENDIAN_NATIVE__ == __STDC_ENDIAN_BIG__
#error endian
#endif
#if __STDC_VERSION_STDBIT_H__ != 202311L || __STDC_VERSION_STDCKDINT_H__ != 202311L
#error headers
#endif
static_assert(BOOL_WIDTH == 1 && INT_WIDTH == 32 && UINT_WIDTH == INT_WIDTH);
static_assert(UINT_FAST64_WIDTH == 64 && INT_LEAST16_WIDTH == 16 && WCHAR_WIDTH == 32);
static_assert(SIZE_WIDTH == 64 && PTRDIFF_WIDTH == 64 && WINT_WIDTH == 32);
static_assert(_Generic(u8'Z', char8_t: 1, default: 0));
typedef unsigned long long U;
int main(void) {
    int n = 0, a = INT_MAX;
    short result[2];
    assert((int[]){1, 3}[1] == 3);
    assert(ckd_add(result+n++, a, 1) && result[0] == 0 && n == 1);
    assert(ckd_mul(result+1, 256, 256) && result[1] == 0);
    assert(!ckd_sub(result, 3u, 50ll) && result[0] == -47);
    U v;
"""]
    data, expected = bytearray(), bytearray()
    rng = random.Random(49236)
    for typ, suffix, bits in ranks:
        maximum = (1 << bits) - 1
        values = range(1 << bits) if bits <= 16 else [
            *(rng.getrandbits(bits) for _ in range(4096)),
            *(max(0, min(maximum, (1 << k) + delta)) for k in range(bits + 1) for delta in (-1, 0, 1))
        ]
        source_lines.append(f"    for (int j=0;j<{len(values)};++j) {{")
        source_lines.append(f"        assert(fread(&v, sizeof v, 1, stdin)==1); {typ} x=({typ})v;")
        source_lines.append(f"        {typ} y=7; assert(stdc_count_ones(y++)==3 && y==8);")
        source_lines.append("        U r[14];")
        for k, name in enumerate(names):
            expr = f"stdc_{name}(x)"
            result = typ if k >= 12 else "bool" if k == 10 else "unsigned"
            source_lines.append(f"        assert(_Generic({expr}, {result}:1, default:0));")
            if k == 13:
                # An unrepresentable power of two is outside the C23 domain.
                source_lines.append(f"        if (v > {1 << (bits - 1)}ULL) r[13]=0; else {{")
            source_lines.append(f"        r[{k}]={expr}; assert(r[{k}]==(&stdc_{name}_{suffix})(x));")
            if k == 13:
                source_lines.append("        }")
        source_lines.append("        assert(fwrite(r,sizeof r,1,stdout)==1); }")
        for v in values:
            inv = v ^ maximum
            leading0 = bits - v.bit_length()
            leading1 = bits - inv.bit_length()
            trailing0 = (v & -v).bit_length() - 1 if v else bits
            trailing1 = (inv & -inv).bit_length() - 1 if inv else bits
            ones = bin(v).count("1")
            floor = 1 << (v.bit_length() - 1) if v else 0
            ceil = 1 << max(0, v - 1).bit_length()
            data.extend(struct.pack("<Q", v))
            expected.extend(struct.pack("<14Q", leading0, leading1, trailing0, trailing1,
                                        leading1 + 1 if inv else 0, leading0 + 1 if v else 0,
                                        trailing1 + 1 if inv else 0, trailing0 + 1 if v else 0,
                                        bits - ones, ones, ones == 1, v.bit_length(), floor, ceil & maximum))
    path = source("bits23.c", "\n".join(source_lines) + "\n    return fflush(stdout)!=0;\n}\n")
    for opts in (["-std=c23", "-O0"], ["-std=gnu23", "-O2", "-fuse-ld=metal"]):
        run(*CC, *opts, path, "-o", "bits23")
        result = subprocess.run(["./bits23"], input=bytes(data), capture_output=True, timeout=60)
        assert result.returncode == 0, result.stderr
        if result.stdout != expected:
            pos = next((i for i, (x, y) in enumerate(zip(result.stdout, expected)) if x != y),
                       min(len(result.stdout), len(expected)))
            raise AssertionError((opts, names[pos // 8 % 14], pos // 112, len(result.stdout)))
    print(f"ok   C23 checked arithmetic and {len(expected)//8:,} results from stdbit.h across five ranks")


def c23_diagnostics():
    for code in (
        "const auto a=3; int main(){a=4;}", "int f(){const auto s=\"a\"; s=\"b\";return 0;}",
        "int x=nullptr;", "double x=nullptr;", "nullptr_t x=1;", "nullptr_t x=(int*)0;",
        "int main(){return nullptr;}", "int main(){return (int)nullptr;}",
        "int main(){return nullptr+1;}", "int main(){return 0==nullptr?1:nullptr;}",
        "int main(){int x=0;return x==nullptr;}", "int main(){return (nullptr_t)(int*)0!=nullptr;}",
        "int main(){int x=0;nullptr_t y=x;return !!y;}", "int main(){nullptr_t x=0;x++;}",
        "int main(){switch(nullptr){default:return 1;}}", "int main(){return +nullptr;}",
        "int main(){return nullptr<nullptr;}", "int main(){int x=0;return *(nullptr+&x);}",
        "int f();int main(){return f(5);}", "int f(x) int x; {return x;}",
        "void g(void (*f)()){f(3);}", "int f(...){return 1;} int f();",
        "int x=1'u;", "int x=0x'2a;", "int x=0b'1;", "int x=1''2;",
        "double x=12.'3;", "double x=1e'2;", "double x=1e2'f;", "double x=0xA'p3;",
        "int x=u8'\\u00e9';", "int f(){auto v=(void)0;}",
        "#include <stdarg.h>\nint main(){va_list a;va_start(a);}"
    ):
        path = source("reject23.c", "#include <stddef.h>\n" + code)
        run(*CLANG, "-std=c23", "-c", path, fails=True)
        run(*CC, "-std=c23", "-c", path, fails=True)
    for code in ("#define A(x) __VA_OPT__(x)", "#define A(...) __VA_OPT__",
                 "#define A(...) __VA_OPT__((1)", "#define A(...) __VA_OPT__(__VA_OPT__(x))",
                 "#define A(...) __VA_OPT__(## x)", "#define A(...) __VA_OPT__(x ##)",
                 "#define __VA_OPT__ 23", "#define A(__VA_OPT__,...) 2",
                 "#elifdef X", "#if 0\n#elifndef X Y\n#endif", "#if 0\n#elifdef\n#endif"):
        run(*CC, "-std=c23", "-E", source("reject23.c", code), fails=True)
    earlier = source("before23.c", "int bool,true,false,nullptr,typeof,alignas,alignof,static_assert,thread_local;")
    run(*CC, "-std=c23", "-std=c17", "-c", earlier)
    run(*CC, "-std=c17", "-std=c23", "-c", earlier, fails=True)
    print("ok   C23 conversion, declaration, variadic, literal and directive diagnostics, C17 isolation")


def c23_embed():
    includes = Path("embed-includes")
    data = Path("binary data")
    includes.mkdir()
    data.mkdir()
    (includes / "token.h").write_bytes(b"#define N 3\n")
    (data / "token.h").write_bytes(b"xyz")
    (data / "empty.bin").write_bytes(b"")
    (data / "probe only").write_bytes(b"?")
    payload = b"/* \x00\xff\\\r\n'// \"\n" + bytes(range(256)) * 256 + b"\xff\x00/*"
    (data / "scan.bin").write_bytes(payload)
    quoted = source("both.h", "#define B 7 /* comment */\n")
    path = source("resource.c", r"""
#include <stdio.h>
#include <token.h>
#include "both.h"
#define scan different
#define FILE_MACRO "scan.bin"
#define LEN(x) ((x) * 2)
#if !defined(__has_embed) || __STDC_EMBED_FOUND__ != 1 || __STDC_EMBED_EMPTY__ != 2 || \
    __STDC_EMBED_NOT_FOUND__ != 0
#error feature macros
#endif
#if !__has_embed("probe only") || __has_embed("missing") || __has_embed("both.h" some::extension(5))
#error resource lookup
#endif
#if __has_embed(<scan.bin> limit(0)) != __STDC_EMBED_EMPTY__ || \
    __has_embed(FILE_MACRO limit(1)) != __STDC_EMBED_FOUND__ || \
    __has_embed("empty.bin") != __STDC_EMBED_EMPTY__
#error resource sizes
#endif
#if 0
#embed "ignored"
#endif
static const unsigned char a[] = {
#embed <scan.bin> prefix(B, ) suffix(, N)
};
static const unsigned char b[] = {
#embed FILE_MACRO __limit__(LEN(13) + N) __suffix__(, 4) __prefix__(5, )
};
static const unsigned char c[] = {
#embed "empty.bin" prefix(3) suffix(8) if_empty(7, 8)
};
static const unsigned char d[] = {
#embed "scan.bin" limit(0) __if_empty__(42)
};
static const unsigned char e[] = {
#embed <token.h>
};
static const unsigned char f[] = {
#embed "both.h"
};
#define OUT(x) if (fwrite(x,1,sizeof x,stdout)!=sizeof x) return 1
int main() {
    OUT(a); OUT(b); OUT(c); OUT(d); OUT(e); OUT(f);
    return fflush(stdout)!=0;
}
""")
    expected = b"\x07" + payload + b"\x03\x05" + payload[:29] + b"\x04\x07\x08*xyz" + quoted.read_bytes()
    flags = ["-std=c23", "-I", includes, f"--embed-dir={data}"]
    for cc in (CLANG, CC + ["-O0"], CC + ["-O2", "-fuse-ld=metal"]):
        run(*cc, *flags, "-MD", "-MF", "resource.d", path, "-o", "output")
        actual = subprocess.check_output(["./output"], timeout=30)
        assert actual == expected, (cc, len(actual), len(expected))
        if cc[0] == CC[0]:
            deps = Path("resource.d").read_text().replace("\\ ", " ")
            for name in ("scan.bin", "probe only", "empty.bin", "embed-includes/token.h", "binary data/token.h", "both.h"):
                assert deps.count(name) == 1, (name, deps)
            assert "missing" not in deps and "ignored" not in deps, deps

    # A shared header with a growing resource and a fresh spelling store
    # following the include must be equivalent to independent processing.
    source("resource.h", r"""
#pragma once
#if __has_embed("scan.bin")
static const unsigned char shared[] = {
#embed "scan.bin" prefix(__COUNTER__,) suffix(, __COUNTER__)
};
#endif
""")
    paths = [source(f"r{i}.c", '#include "resource.h"\nint v%d = __COUNTER__;\n' % i) for i in range(4)]
    out = run(*CC, *flags, "--repeat", "2", "-E", paths[0]).stdout
    assert re.search(r"=\s*2\s*;", out) and out.count("0,1,2,3,4,5,6,7") == 256
    run(*CC, *flags, "--stats", "--outdir", "embed-group", *paths)
    run(*CC, *flags, "--no-share-headers", "--outdir", "embed-solo", *paths)
    for path in paths:
        obj = path.with_suffix(".o")
        assert (Path("embed-group") / obj).read_bytes() == (Path("embed-solo") / obj).read_bytes()

    # A successful probe records an input even without a following #embed.
    # The store is per build. The same worker must notice resource changes.
    p = source("change.c", '#if __has_embed("change") == 1\n#embed "change"\n#else\nabsent\n#endif\n')
    for raw, expected_text in [(b"abc", "97,98,99"), (b"", "absent"), (b"\0\xff", "0,255")]:
        (data / "change").write_bytes(raw)
        assert run(*CC, *flags, "-E", p).stdout.strip() == expected_text
    conflict = data / "change"
    run(*CC, *flags, "-E", p, "-o", conflict, fails=True)
    assert conflict.read_bytes() == b"\0\xff"
    for params in ('"absent"', '"empty.bin" bogus(23)', '"scan.bin" limit(-3)',
                   '"scan.bin" limit(4) limit(2)', '"scan.bin" limit()', '"scan.bin" limit(1/0)',
                   '"scan.bin" prefix', '"scan.bin" suffix([1})', '"scan.bin" if_empty((3)',
                   '"scan.bin" limit(1) suffix(2) __suffix__(3)', '<token.h',
                   '"scan.bin" if_empty({1,2)', '"scan.bin" impl::mode(x)'):
        path = source("invalid-resource.c", "#embed " + params + "\n")
        result = run(*CC, *flags, "-E", path, fails=True)
        assert "invalid-resource.c:1:" in result.stderr, result.stderr
    path = source("bad-search.c", "#embed <scan.bin>\n")
    run(*CC, "-std=c23", "-I", data, "-E", path, fails=True)
    run(*CC, "-std=c17", "--embed-dir", data, "-E", path, fails=True)
    print(f"ok   C23 #embed, {len(expected):,} raw bytes, resource probes, limits, dependencies and source protection")


def c23_tests():
    c23_abi()
    c23_preprocessing()
    c23_embed()
    c23_bits()
    c23_diagnostics()


def c11_library():
    unit = source("c11.c", r'''#include <stddef.h>
#include <stdnoreturn.h>
#include <stdlib.h>
#include <time.h>
#include <unistd.h>
#include <wchar.h>
#ifdef __METALC__
#include <uchar.h>
#endif
_Static_assert(_Generic((max_align_t)1, long double:1, default:0), "maximum alignment type");
_Static_assert(sizeof(max_align_t)==8 && _Alignof(max_align_t)==8, "Darwin ABI");
static void a(void){write(1,"a",1);}
static void b(void){write(1,"b",1);}
_Noreturn void finished(int);
void noreturn finished(int code) { quick_exit(code); }
static inline noreturn void terminate(void) {
    noreturn void finished(int);
    finished(0);
}
int main(void) {
    extern noreturn void finished(int);
    noreturn extern void finished(int);
    struct timespec ts;
    if (timespec_get(&ts,TIME_UTC)!=TIME_UTC || ts.tv_nsec<0 || ts.tv_nsec>=1000000000L) return 1;
    void *p=aligned_alloc(256,1024);
    if (!p || (unsigned long)p%256) return 2;
    free(p);
    if (at_quick_exit(a) || at_quick_exit(b) || atexit(a)) return 3;
    terminate();
}
''')
    for cc in (CLANG + ["-std=c11"], CC + ["-std=c11", "-O0"], CC + ["-std=c17", "-O1"]):
        run(*cc, unit, "-o", "c11")
        assert run("./c11").stdout == "ba"
    for text in ("_Noreturn int a;", "const int _Noreturn x=1;", "_Noreturn int f(void),x;",
                 "_Noreturn void (*p)(int);", "int f(void){extern _Noreturn int bad;return 0;}"):
        invalid = source("bad-noreturn.c", text)
        assert "_Noreturn" in run(*CC, "-std=c11", "-c", invalid, fails=True).stderr
    immediate = source("immediate.c", """#include <stdlib.h>
static void normal(void){abort();}
int main(void){if(atexit(normal)) return 1; _Exit(0);}
""")
    for cc in (CLANG, CC):
        run(*cc, "-std=c99", immediate, "-o", "immediate")
        run("./immediate")
    print("ok   C11 function specifiers, max_align_t, aligned_alloc, timespec_get and quick exit handlers")


def initializer_order():
    # Model a large designated codec table. Reversing aggregate order
    # should leave the entire Mach-O image unchanged.
    groups, size = 64, 256
    rows = [f"[{j}]={{" + ",".join(str(j * 100 + i) for i in range(size)) + "}"
            for j in range(groups)]
    table = f"int grid[{groups}][{size}]={{"
    checks = """};
int main(void) {
    for (int j=0; j<64; ++j)
        for (int i=0; i<256; ++i)
            if (grid[j][i]!=j*100+i) return 1;
    return 0;
}
"""
    images = []
    for order in (rows, rows[::-1], rows[1::2] + rows[::2]):
        path = source("grid.c", table + ",".join(order) + checks)
        run(*CC, "-c", path)
        images.append(Path("grid.o").read_bytes())
    assert images[0] == images[1] == images[2]
    run(*CLANG, "grid.o", "-o", "grid")
    run("./grid")

    # Out-of-order block statics share their storage with later bindings.
    # Splitting a pointer run must retain the address of its literal.
    unit = source("block-gap.c", r'''
struct S { const char *name; int count; unsigned x:3, y:3; };
static int global[9];
int main(void) {
    int local[18];
    enum {N = 3};
    static int a[20] = {[16]=N, sizeof global, sizeof local, [9]=12, [7]=5, [3]=61,
                        [0]=1,2,3,4,5,6,7,8,9,10,11,12,13,14,15,16, [19]=sizeof local};
    static const char *p[64] = {[0 ... 63]="item", [25 ... 41]=__func__, [33]="third",
                                [8 ... 20]="first", [0]=__func__, [6]=0};
    static struct S v[5] = {[4].x=7,[3].count=9,[2].name="old",[1].count=N,
                           [2]={.count=sizeof local, .name=__func__},[4].y=4,[4].x=3};
    for (int i=0; i<16; ++i) if (a[i]!=i+1) return 1;
    if(a[16]!=3 || a[17]!=36 || a[18]!=72 || a[19]!=72) return 2;
    if(p[1]!=p[7] || p[7]!=p[21] || p[24]!=p[63] || p[6] || p[33][0]!='t') return 3;
    if(p[0]!=p[25] || p[25]!=p[41] || p[9][0]!='f' || p[26]!=v[2].name) return 4;
    if(v[4].x!=3 || v[4].y!=4 || v[2].count!=72 || v[1].count!=3) return 5;
    return 0;
}
''')
    for compiler in (CLANG, CC):
        run(*compiler, "-std=gnu99", unit, "-o", "block-gap")
        run("./block-gap")
    print("ok   16,384 out-of-order static elements, block bindings, bit-fields and split pointer runs")


def early_sizes():
    code = r"""#include <stddef.h>
#define COUNT(a) (sizeof(a)/sizeof((a)[0]))
enum { SIZE=5 };
typedef struct Item {char key[SIZE];int weight;} Item;
extern const Item items[];
_Static_assert(sizeof(items->key)==SIZE,"unknown array");
static long n1=3, numbers[]={1,2,3}, *dummy;
static const short indexed[] = {[1]=2,7,[8]=9,3};
static const Item slots[]={{"a",1},{"b",2},{"c",3}};
static const char text[]="ab" "c";
int func(void){short numbers[10];return sizeof numbers;}
extern long matrix[3][SIZE];
extern short base[SIZE], copy[SIZE*2];
enum { WIDTH=sizeof *base, CELLS=COUNT(matrix)*COUNT(matrix[0]), SPAN=COUNT(indexed), S=COUNT(slots), TXT=sizeof text, B=COUNT(numbers) };
typedef int Col[COUNT(matrix[0])];
struct Summary {
    unsigned char bits : sizeof(text);
    Col cols[COUNT(matrix)];
    Item objs[S];
    char padding[sizeof(slots->key)];
    int z[sizeof copy / sizeof *copy];
    _Static_assert(sizeof(*items)==12,"layout");
};
long matrix[3][5];
int main(void) {
    struct Summary x;
    x.cols[2][4]=73;
    if(WIDTH!=2||CELLS!=15||SPAN!=10||S!=3||TXT!=4||B!=3)return 1;
    if(sizeof x.cols!=60||sizeof x.objs!=36||sizeof x.padding!=SIZE || sizeof x.z!=40) return 2;
    if(COUNT(matrix)!=3||COUNT(matrix[0])!=5||sizeof copy!=20||func()!=20) return 3;
    return x.cols[2][4]!=73;
}
"""
    # Declarations in completed blocks and member names must never shadow
    # ordinary identifiers. Active blocks can shadow both globals and parameters.
    scoped = [
        "int a[2]; int f(void){short a[9]; struct C{int x[sizeof a];}; return sizeof(struct C);} int main(void){return f()!=72;}",
        "int arr[2];void f(){int arr[3];}struct C{int x[sizeof arr];};int main(){return sizeof(struct C)!=32;}",
        "char a[7]; int f(int a){enum {X=sizeof(a)};return X;}int main(){return f(1)!=4;}",
        "char a[7]; int f(int a[][6]){enum {X=sizeof(*a),Y=sizeof(a)};return X+Y;}int main(){return f(0)!=32;}",
        "char a[7];int main(){for(short a=0;a<1;a++){enum{D=sizeof a};if(D!=2)return 1;}enum{N=sizeof a};return N!=7;}",
        "char a[7];int main(){int b=0; {int a[4];b+=sizeof a;} struct S{char a[11];char z[sizeof a];};return sizeof(struct S)!=18||b!=16;}",
    ]
    for idx, program in enumerate([code, *scoped]):
        test = source(f"early_{idx}.c", program)
        for compiler in (CLANG, CC, [*CC, "-O0"]):
            run(*compiler, test, "-o", "early")
            run("./early")
    print("ok   sizeof in struct layouts, enum values and typedefs, array decay, nested scopes and sparse bounds")


def deep_pointers():
    source("deep.h", """struct Value {long n;};
typedef struct Value ****Grid;
struct Box { Grid view; struct Value ***base; };
extern Grid const volatile shared;
Grid expose(struct Box *p);
long read_grid(struct Value ****restrict g);
long fill(Grid g, struct Value *value);
void clear(void *p);
""")
    provider = source("deep.c", """#include "deep.h"
static struct Value first={37}, *a=&first, **b=&a, ***c=&b;
Grid const volatile shared=&c;
Grid expose(struct Box *p){p->view=&p->base;return p->view;}
long read_grid(Grid const volatile restrict g){return (****g).n;}
long fill(struct Value ****g,struct Value *x){***g=x; return (****g).n;}
void clear(void *p){Grid g=p; *g=0;}
""")
    caller = source("deep-main.c", """#include "deep.h"
int main(void){
    struct Value val={42}, *a=&val, **b=&a, ***c=&b;
    struct Box box={&c,c};
    Grid const volatile restrict local=&c;
    struct Value *** const *v=local;
    struct Value *restrict table[1][2]={{&val,&val}};
    if ((****local).n!=42 || sizeof(Grid)!=8) return 7;
    if(read_grid(shared)!=37 || read_grid(&c)!=42 || *v!=c || local!=box.view)return 1;
    if(expose(&box)!=&box.base || box.view!=&box.base || read_grid(box.view)!=42)return 2;
    if(fill(shared,&val)!=42 || ***shared!=&val)return 3;
    clear(&box.base);
    if(box.base || *box.view || ***local!=table[0][1]) return 4;
    return 0;
}
""")
    for compiler, mode in ((CC, "opt"), ([*CC, "-O0"], "plain"), (CLANG, "clang")):
        for path in (provider, caller):
            run(*compiler, "-c", path, "-o", f"{path.stem}-{mode}.o")
    for lib, main in (("opt", "plain"), ("plain", "opt"), ("opt", "clang"), ("clang", "opt")):
        run(*CLANG, f"deep-{lib}.o", f"deep-main-{main}.o", "-o", "deep")
        run("./deep")
    print("ok   four pointer levels, aggregate members, outer qualifiers and void pointer calls with Clang")


def large_frames():
    names = ",".join(f"v{i}" for i in range(190))
    provider = source("frame-provider.c", """#include <stdarg.h>
struct Incomplete;
extern struct Incomplete foreign;
struct Incomplete *address(void){return &*(&(foreign));}
struct Incomplete *const fixed=&foreign;
long add(int n,...) {
    va_list ap; va_start(ap,n); long value=0;
    for(int i=1;i<=n;i++) value+=(long)i*va_arg(ap,int);
    va_end(ap); return value;
}
int increment(int);
int high(int x){
    int """ + names + """;
    volatile int top=11;
    v189=x; v131=x+1; v98=x+2; v70=x+3;
    v189+=increment(v131); v131+=increment(v98);
    v98+=increment(v70); v70+=increment(top);
    return v189+v131+v98+v70+top;
}
int wide(void) {
    volatile unsigned char area[180000]={1,2,3};
    unsigned char last[65536]={[65535]=9,[1]=4};
    char text[]=\"""" + "k"*70000 + """\";
    int tail[16384]={[16383]=42, [1]=56};
    if(area[0]!=1 || area[65537] || area[179999] || last[1]!=4 || last[65535]!=9 || last[60000])return 1;
    if(text[69999]!='k' || text[70000] || tail[1]!=56 || tail[16383]!=42 || tail[16000])return 2;
    return 0;
}
int complete(void){
    unsigned char x[524288]={1};
    return x[1]+x[262145]+x[524287];
}
int nested(void){
    char pad[70000]={3};
    char a[65520]={[23]=7,[65519]=(char[16]){[14]=42}[14],[2]=11};
    return a[23]+a[65519]+a[2]+a[3]+a[4]+pad[0]+pad[69999];
}""")
    caller = source("frame-main.c", """struct Incomplete { long field; };
struct Incomplete foreign={42};extern struct Incomplete *const fixed;
struct Incomplete *address(void);
long add(int,...);int high(int);int wide(void);int nested(void);int complete(void);
int increment(int n){return n+1;}
int main(void){
    if(fixed!=&foreign || address()->field!=42) return 1;
    if(add(127,""" + ",".join(str(i) for i in range(1,128)) + """)!=690880L) return 2;
    if(high(2)!=52) return 3;
    if(wide() || complete()) return 4;
    if(nested()!=63) return 5;
    return 0;
}""")
    for compiler, suffix in ((CC + ["-O0"], "plain"), (CC, "opt"), (CLANG, "clang")):
        for path in (provider, caller):
            run(*compiler, "-c", path, "-o", f"{path.stem}-{suffix}.o")
    for left, right in (("plain", "opt"), ("opt", "plain"), ("opt", "clang"), ("clang", "opt")):
        run(*CLANG, f"frame-provider-{left}.o", f"frame-main-{right}.o", "-o", "wide-frame")
        run("./wide-frame")
    print("ok   192 local slots, 128 variadic call slots, 512 KiB frames and incomplete external objects")


def grouped_tables():
    source("grouped.h", """#include <stddef.h>
typedef int Item;
typedef int (*Calls[2][3])(int);
struct Dispatch {
    int (*ops[2][3])(int);
    Item (*rows[3][4])[5];
    Item (*base);
    Calls more;
};
struct Large { unsigned char prefix[3]; int data[4096][4096]; double end; };
struct Limit { char payload[134217728]; };
extern int *one,*two, (*picked)[5];
void prepare(struct Dispatch *, struct Large *);
""")
    provider = source("grouped-def.c", """#include "grouped.h"
int *one, *two, (*picked)[5];
int next(int n){return n+1;}
int twice(int n){return n*2;}
static int storage[2][5] = {{1,2,3,4,5},{10,11,12,13,14}};
static int (*callbacks[2][3])(int) = {{next,twice,next},{twice,next,twice}};
void prepare(struct Dispatch *d, struct Large *l) {
    Item (*plain) = &storage[1][4];
    int copy[2][5], (*p)[5]=copy;
    p[0][2]=13;
    d->base=plain;
    d->rows[2][3]=storage;
    d->ops[1][2]=callbacks[1][2];
    d->more[1][0]=callbacks[0][2];
    picked = &storage[1];
    l->prefix[2]=18;
    l->data[4095][4095]=p[0][2]+d->ops[1][2](12);
    l->end = 42.5;
}""")
    caller = source("grouped-use.c", """#include "grouped.h"
#include <stdlib.h>
int main(void) {
    struct Dispatch d = {0};
    struct Large *p = malloc(sizeof *p);
    if(!p)return 1;
    prepare(&d,p);
    if(sizeof d!=200 || sizeof(struct Limit)!=134217728 || sizeof *p!=67108880) return 2;
    if(offsetof(struct Large,end)!=67108872 || p->end!=42.5 || p->prefix[2]!=18) return 3;
    if(p->data[4095][4095]!=37 || d.ops[1][2](21)!=42 || d.more[1][0](6)!=7) return 4;
    if(d.rows[2][3][1][2]!=12 || *d.base!=14 || picked[0][3]!=13) return 5;
    free(p);
    return 0;
}""")
    for compiler, suffix in ((CC, "mc"), (CLANG, "clang")):
        for path in (provider, caller):
            run(*compiler, "-c", path, "-o", f"{path.stem}-{suffix}.o")
    for x in ("mc", "clang"):
        for y in ("mc", "clang"):
            run(*CLANG, f"grouped-def-{x}.o", f"grouped-use-{y}.o", "-o", "grouped")
            run("./grouped")
    print("ok   multidimensional callbacks, pointers to rows, mixed declarators and 128 MiB type layouts")


def nested_declarators():
    source("factory.h", """typedef int (*Unary)(int);
typedef int (*(*Choose)(int))(int);
struct Ops {
    int (*(*factory)(int))(int);
    int (*run)(int (*)(int),int);
};
int (*choose(int x))(int);
int run(int (*)(int),int);
int twice(int (*)(int (*)(int),int),int (*)(int),int);
int helper(int (*)(int (*)(int (*)(int),int),int (*)(int),int),int);
""")
    lib = source("factory.c", r"""#include "factory.h"
int plus(int i){return i+1;}
int minus(int i){return i-1;}
int (*choose(int x))(int){return x?plus:minus;}
int run(int (*f)(int),int i){return f(i);}
int twice(int (*cb)(int (*)(int),int),int (*f)(int),int x){return cb(f,cb(f,x));}
int helper(int (*cb)(int (*)(int (*)(int),int),int (*)(int),int), int x){
    return cb(run,choose(1),x);
}
""")
    user = source("use_factory.c", r"""#include "factory.h"
int main(void){
    struct Ops ops={choose,run};
    Choose c=choose;
    if (ops.factory(1)(40)!=41 || c(0)(40)!=39) return 1;
    return helper(twice,40)!=42 || ops.run(ops.factory(0),43)!=42;
}
""")
    run(*CC, "--repeat", "2", "-c", lib, user)
    for first in [lib, "factory.o"]:
        for second in [user, "use_factory.o"]:
            run(*CLANG, first, second, "-o", "factory")
            run("./factory")

    for program in [r"""typedef int T;
T plus(T x){return x+2;}
T (*choose(T i))(T);
T (*choose(T i))(T) {return plus;}
T (*(*maker)(T))(T)=choose;
T rows[2][3]={{1,2,3},{4,5,6}};
T (*row(T i))[3]{return &rows[i];}
int main(void){return maker(2)(40)!=42 || (*row(1))[0]!=4;}
""", r"""typedef int (Triple[3]);
struct Box {int (cells[3]);};
static const char *(names[])={"north","south"};
int read(int (a[3])) {return a[2];}
int main(void){
    Triple u = {2,6,18};
    struct Box box = {{1,2,3}};
    int (local[3])={5,6,7};
    int n=3; int (dyn[n]);dyn[2]=10;
    return read(local)+read(dyn)+read(u)+read(box.cells)!=38 || names[1][0]!='s';
}
""", r"""#include <string.h>
int ***triple;
static void put(int ***p, int *newValue) {**p=newValue;}
static int get(int *const *volatile *restrict p){return ***p;}
static int first(char ***p){return strcmp(**p,"hi");}
int main(void){
    int a=4,b=12;
    int *p=&a,**q=&p;
    triple=&q;
    put(triple,&b);
    if (***triple!=12 || *p!=12) return 1;
    int *const *volatile r=&p;
    if (get(&r)!=12) return 2;
    char *args[]={"hi",0}; char **av=args;
    return first(&av);
}
"""]:
        unit = source("decl.c", program)
        for cc in (CC, CLANG):
            run(*cc, unit, "-o", "decl")
            run("./decl")

    # Function designators without an explicit callback typedef use
    # symbol IDs. Force one beyond the space available in a tag.
    prefix = "extern int " + ",".join(f"z{i}" for i in range(5000)) + ";\n"
    unit = source("late.c", prefix + """
int more(int i){return i+2;}
int main(void){return (*(&more))(40)!=42 || (*more)(2)!=4;}
""")
    run(*CC, unit, "-o", "late")
    run("./late")
    print("ok   nested callback factories with Clang, returned rows, grouped arrays and triple pointers")


def lexical_blocks():
    # Put each possible entry state exactly at a 16 KiB block boundary.
    fragments = [
        "v += |1;", "v| += 2;", "v += 1|2;", "v += (int)1e|+1;",
        "v += 3; // }| ignored\n", "v += 5; /|* } */", "v += 6; /*| } */",
        "v += 7; /* *|/", "v <|<= 1;", "v <<|= 1;", "v += '|x';", r"v += '\|n';",
        'v += "mo|re"[0];', r'v += "\|r"[0];',
    ]
    start, end = "int calculate(int v) {", "return v;}\n"
    pad = start
    for i, s in enumerate(fragments, 1):
        before, after = s.split("|")
        pad = pad.ljust(i * 16384 - len(before)) + before + after
    compact = start + "".join(s.replace("|", "") for s in fragments) + end
    padded = (pad + end).ljust(256 << 10)
    files = [source(f"scan{k}.c", code) for k, code in enumerate(
        [compact, padded, padded[:-1], padded + " ", compact])]
    log = run(*CC, "--profile", "--repeat", "2", "-c", *files).stderr
    assert log.count("33 lexical blocks") == (2 if MODE == "--verify" else 0), log
    assert len({p.with_suffix(".o").read_bytes() for p in files}) == 1
    harness = source("scan-main.c", """int calculate(int);
int main(void){return calculate(0) != (1+2+12+10+3+5+6+7)*4+'x'+10+'m'+13;}""")
    run(*CLANG, harness, files[3].with_suffix(".o"), "-o", "scan-check")
    run("./scan-check")
    for i, invalid in enumerate(["/*", '"unterminated', "'x"]):
        bad = source("scan-error.c", padded[:-1] + "\n" + invalid)
        out = run(*CC, "-c", bad, fails=True)
        assert "scan-error.c:4:" in out.stderr, (i, out.stderr[-300:])
    print("ok   all 14 entry states at 16 KiB boundaries, mixed block scans and end-of-file diagnostics")


def large_translation_units():
    macros = source("wide.c", r"""#define TAKE(a,b,c,d,e,f,g,h,i,j,k,l,m,n,o,p) ((a)+(h)+(o)+(p))
#define JOIN(a,b,c,d,e,f,g,h,i,j,k,l,m,n,o,p) o##p
#define TEXT(a,b,c,d,e,f,g,h,i,j,k,l,m,n,o,p) #p
#define TAIL(a,b,c,d,e,f,g,h,i,j,k,l,m,n,o,...) TAKE(a,b,c,d,e,f,g,h,i,j,k,l,m,n,o,__VA_ARGS__)
#define N 16
#if '\301' != -63 || '\377' != -1 || '\200' >= 0 || '\177' != 127
#error byte sign
#endif
static int upper = '\xFF';
int main(void){
    int slot42=TAIL(1,2,3,4,5,6,7,8,9,10,11,12,13,14,15,N);
    if (JOIN(1,2,3,4,5,6,7,8,9,10,11,12,13,14,slot,42)!=40) return 1;
    if (TEXT(1,2,3,4,5,6,7,8,9,10,11,12,13,14,slot,N)[0]!='N') return 2;
    return upper!=-1 || '\200'!=-128 || '\xC1'!=-63;
}
""")
    for cc in (CC, CLANG):
        run(*cc, macros, "-o", "wide")
        run("./wide")

    # The two calls to the same function need identical native bytes
    # whether a whole translation unit fits a regular batch or runs alone.
    small = "int test(int x){return x*31+2;}\n"
    a = source("before.c", small)
    b = source("large.c", " " * (1 << 20) + small)
    c = source("after.c", small)
    run(*CC, "--repeat", "2", "-c", a, b, c)
    assert Path("before.o").read_bytes() == Path("large.o").read_bytes() == Path("after.o").read_bytes()

    # More arms than there are nesting frames, including exits from a VLA
    # scope and an inner if/else in the penultimate arm.
    arms = "".join(f"if(n=={i}) value+={i+2};else " for i in range(214))
    code = """int route(int n) {
    int value=0;
    for(int i=0; i<2; ++i){
        """ + arms + """if (n==214) { int a[n];a[0]=5;value+=a[0];continue; }
        else if (n==215) { value=31;break; }
        else if (n==216) { if (i) value+=2; else value+=4; }
        else value+=42;
        value+=1;
    }
    return value;
}
int main(void){
    for(int i=0;i<214;i++) if(route(i)!=2*(i+3)) return 1;
    return route(214)!=10 || route(215)!=31 || route(216)!=8 || route(217)!=86;
}
"""
    unit = source("chain.c", code)
    for cc in (CC, CLANG):
        run(*cc, unit, "-o", "chain")
        run("./chain")
    print("ok   16 macro parameters, signed character escapes, oversized batches and long else-if chains")


def instruction_selection():
    # Generate every distinct A64 logical immediate independently from
    # its element size, rotation and run length, including wraparound.
    expected, pieces, calls = [], [], []
    seed = 0x913d7a062ef5c84b
    for width, ctype, suffix in [(32, "unsigned", "u"), (64, "unsigned long", "ul")]:
        full = (1 << width) - 1
        masks = set()
        for size in [2, 4, 8, 16, 32, 64]:
            if size > width:
                break
            element = (1 << size) - 1
            for ones in range(1, size):
                bits = (1 << ones) - 1
                for rotation in range(size):
                    value = (bits >> rotation) | ((bits << (size - rotation)) & element)
                    masks.add(value * (full // element))
        assert len(masks) == (1302 if width == 32 else 5334)
        mask_list = sorted(masks) + [0, full, 0x13579bdf, 0xc001cafe]
        for i in range(0, len(mask_list), 256):
            name = f"apply{width}_{i}"
            pieces.append(f"void {name}(unsigned long *p, {ctype} x){{\n")
            calls.append(f"{name}(out+{len(expected)},0x{seed & full:x}{suffix});")
            for k, mask in enumerate(mask_list[i:i+256]):
                operation = "&|^"[k % 3]
                pieces.append(f"*p++ = x {operation} 0x{mask:x}{suffix};\n")
                x = seed & full
                expected.append([x & mask, x | mask, x ^ mask][k % 3])
            pieces.append("}\n")
    pieces.append(f"unsigned long out[{len(expected)}];\nint printf(const char *,...);\n")
    pieces.append("int main(void){" + "".join(calls))
    pieces.append(f'for (int i=0;i<{len(expected)};i++) printf("%lx\\n",out[i]);return 0;}}')
    program = source("masks.c", "".join(pieces))
    sizes = []
    for level in ("-O0", "-O1"):
        run(*CC, level, "-c", program)
        sizes.append(Path("masks.o").stat().st_size)
        run(*CLANG, "masks.o", "-o", "masks")
        assert [int(s, 16) for s in run("./masks").stdout.splitlines()] == expected
    assert sizes[1] < sizes[0]
    asm = run("otool", "-tv", "masks.o").stdout
    assert len(re.findall(r"\b(?:eor|and|orr)\s+[wx]\d+, [wx]\d+, #", asm)) >= 6636
    print("ok   all 6,636 arm64 logical masks and unencodable operands with -O0 and -O1")


def saved_registers():
    # Place the heavily used locals above bit 31 in the allocation mask. The address-taken local and volatile object must remain in memory.
    names = [f"v{j}" for j in range(10)]
    program = source("saved.c", """
unsigned long mix(unsigned long,int *);
unsigned long pressure(unsigned n) {
    int """ + ",".join(f"pad{i}" for i in range(47)) + """;
    int observed=0;
    volatile unsigned long sample=n;
    unsigned long """ + ",".join(f"{v}={j+10}" for j, v in enumerate(names)) + """;
    if (!n) return sample+1;
    unsigned long data[n];
    for (unsigned i=0;i<n;++i) {
        data[i]=mix(i+sample,&observed);
        """ + "\n".join(f"{v} += (data[i] ^ ({v} << {j+1})) + observed;"
                         for j, v in enumerate(names)) + """
        sample+=i;
        if (observed==91 && n==99) return v7+sample;
    }
    if (observed!=n*7) return 0;
    return """ + "+".join(names) + """+observed+sample+data[n-1];
}
""")
    # Independent ABI harness. Keep unique values live in every callee-saved
    # integer register while the MetalC code calls through Clang and uses a VLA.
    pairs = [(r, 16 + 8 * (r - 19)) for r in range(19, 29, 2)]
    assembly = [".text", ".globl _check_saved", ".p2align 2", "_check_saved:",
                "stp x29, x30, [sp, #-96]!", "mov x29, sp"]
    assembly.extend(f"stp x{r}, x{r+1}, [sp, #{at}]" for r, at in pairs)
    assembly.extend(f"mov x{r}, #{r*17}" for r in range(19, 29))
    assembly.append("bl _pressure")
    for r in range(19, 29):
        assembly.extend([f"cmp x{r}, #{r*17}", "b.ne Lbad"])
    assembly.extend(["b Ldone", "Lbad:", "mov x0, #0", "Ldone:"])
    assembly.extend(f"ldp x{r}, x{r+1}, [sp, #{at}]" for r, at in pairs)
    assembly.extend(["ldp x29, x30, [sp], #96", "ret"])
    check = source("check_saved.s", "\n".join(assembly) + "\n")
    harness = source("pressure.c", r"""
#include <stdio.h>
unsigned long mix(unsigned long x,int *p){ *p+=7; return x*4123+*p; }
unsigned long check_saved(unsigned n);
int main(void) {
    unsigned inputs[]={0,1,4,17,99,1025};
    for (int i=0;i<6;i++) {
        unsigned long x=check_saved(inputs[i]);
        if (!x) return 1;
        printf("%lu\n",x);
    }
    return 0;
}
""")
    run(*CLANG, "-O2", program, harness, check, "-o", "pressure_ref")
    expected = run("./pressure_ref").stdout
    for level in ["-O0", "-O1"]:
        run(*CC, level, "-c", program)
        run(*CLANG, "-O2", "saved.o", harness, check, "-o", "pressure")
        assert run("./pressure").stdout == expected
    asm = run("otool", "-tv", "saved.o").stdout
    saves, restores = [], []
    for op, first, second, slot in re.findall(
            r"\b(str|stp|ldr|ldp)\s+(x2[0-7])(?:, (x2[0-7]))?, (\[x19[^]]*\])", asm):
        assert bool(second) == op.endswith("p")
        (saves if op.startswith("st") else restores).append((first, second, slot))
    assert sorted(saves) == sorted(restores) and len(saves) < 8
    assert sorted(r for a, b, _ in saves for r in (a, b) if r) == [f"x{r}" for r in range(20, 28)]
    assert len(re.findall(r"\bret\b", asm)) == 1
    print("ok   x19 through x28 preserved across mixed Clang calls, early returns, VLAs and register pressure")


def loop_registers():
    # Eight cold locals have four static accesses each. The limit has
    # only one use, in the condition visited on every iteration.
    loops = [
        "for (W i=0;i<n;++i) acc = step(acc+i);",
        "W i=0; while(i<n){ acc=step(acc+i); ++i; }",
        "W i=0; do { acc=step(acc+i); } while(++i<n);",
        "W i=0; do { acc=step(acc+i); if (++i>=n) break; } while(1);",
    ]
    unit = ["typedef unsigned long W; W step(W); W many(W,...);"]
    functions = []
    for index, body in enumerate(loops):
        name = f"hot{index}"
        functions.append(name)
        unit.append(f"""
W {name}(W n, W seed) {{
    W a=1,b=2,c=3,d=4,e=5,f=6,g=7,h=8;
    W acc = step(seed);
    {body}
    return acc + (a+b+c+d+e+f+g+h) + (a^b^c^d^e^f^g^h) + (a*b+c*d+e*f+g*h);
}}
""")
    # STP and LDP of X registers allow a positive offset through
    # 504 bytes. Include the outgoing variadic area in the calculation.
    for slots, outgoing in ((63, 0), (64, 0), (55, 8), (56, 8)):
        name = f"pair{slots}"
        functions.append(name)
        padding = ",".join(f"pad{i}" for i in range(slots-2))
        call = "many(u+v,1,2,3,4,5,6,7,8)" if outgoing else "step(u+v)"
        unit.append(f"""
W {name}(W n, W seed) {{
    W {padding};
    W u=seed+13, v=n+17;
    u={call};
    return u^v;
}}
""")
    src = source("loops.c", "\n".join(unit))
    check = source("loopcheck.c", """
#include <stdio.h>
typedef unsigned long W;
W step(W x){return (x*314159u) ^ (x>>6);}
W many(W x,...){return step(x);}
""" + "".join(f"W {name}(W,W);\n" for name in functions) + """
int main(void) {
    for (W i=0;i<=256;++i) {
""" + "".join(f'        printf("%lu\\n", {name}(i,~(i*91)));\n' for name in functions) + """
    }
    return 0;
}
""")
    run(*CLANG, src, check, "-o", "loopref")
    expected = run("./loopref").stdout
    for level in ("-O0", "-O1"):
        run(*CC, level, "-c", src)
        run(*CLANG, "-O2", "loops.o", check, "-o", "loopcheck")
        assert run("./loopcheck").stdout == expected
    asm = run("otool", "-tv", "loops.o").stdout
    for name in functions:
        body = asm.split("_" + name + ":", 1)[1].split("\n_", 1)[0]
        if name.startswith("hot"):
            # Cover all backward edges including a for loop's step and
            # test. The only call on the repeated path is step(acc+i).
            insns = {int(pc, 16): text for pc, text in re.findall(
                r"^([0-9a-f]+)\s+(.+)$", body, re.M)}
            spans = [(int(m[1], 16), pc) for pc, text in insns.items()
                     if (m := re.search(r"^b(?:\.\w+)?\s+0x([0-9a-f]+)", text))
                     and int(m[1], 16) < pc]
            assert spans, body
            repeated = [text for pc, text in insns.items() if any(lo <= pc <= hi for lo, hi in spans)]
            assert any(text.startswith("bl") for text in repeated)
            assert not any("[sp" in text for text in repeated), repeated
        elif name in ("pair63", "pair55"):
            assert re.search(r"\bstp\s+x20, x21, \[sp, #0x1f8\]", body), body
            assert re.search(r"\bldp\s+x20, x21, \[sp, #0x1f8\]", body), body
        else:
            for reg, offset in ((20, "200"), (21, "208")):
                assert re.search(rf"\bstr\s+x{reg}, \[sp, #0x{offset}\]", body), body
                assert re.search(rf"\bldr\s+x{reg}, \[sp, #0x{offset}\]", body), body
    print("ok   four loops without stack accesses, paired saves at 504 bytes and single saves at 512")


def call_registers():
    declarations = """
typedef unsigned long W;
typedef struct { W a,b; } Pair;
typedef struct { double x,y,z,w; } Rect;
typedef struct { W a,b,c; } Big;
typedef W (*Eight)(W,W,W,W,W,W,W,W);
W mix(W);
W eight(W,W,W,W,W,W,W,W);
Pair pair(W);
Rect rect(W);
Big big(W);
double real(W);
extern __thread W state;
W backend(W, W *, W);
"""
    unit = source("calls.c", declarations + r"""
W literals(void){ return eight(1UL,2UL,3UL,4UL,5UL,6UL,7UL,8UL); }
W identity(W x){ return mix(x); }
double fp(W x){ return real(x); }
Pair two(W x){ return pair(x); }
Rect four(W x){ return rect(x); }
Big three(W x){ return big(x); }
W indirect(Eight f, W x){ return f(x+1,2,3,4,5,6,7,8); }
W convert(W x){ return (W) real(x); }
W exercise(Eight f, W n) {
    W p = mix(n), q = mix(p+3);
    W a = eight(mix(p),q,2,3,4,5,6,7);
    W b = eight(q,p,mix(q),n,4,5,6,7);
    W c = eight(p,q,n,3,4,5,6,mix(a));
    W d = f(1,2,3,4,5,6,7,8);
    W e = f(n,p,q,n&1 ? mix(n) : q,4,5,6,7);
    W g = backend(a,&state,b);
    W h = eight(q,p,c,d,e,g,mix(n+1),3);
    W i = eight(q,p,c,d,e,g,h,(n&2 ? mix(n+2) : 41));
    W j = eight(n+2,q+1,~p,a!=b,c<<3,e/5,g*2,i^h);
    W k = eight(1,2,3,4,5,6,7,f(p,q,a,b,c,d,e,n));
    W m = eight(p,q,a,b,c,d,(n&4 ? q : a),k);
    for (int z=0;z<5;z++) p = mix(q+p+z);
    return eight(a,b,c^k,d,e^m,g^p,h+i,j);
}
""")
    runner = source("callcheck.c", declarations + r"""
#include <stdio.h>
W literals(void); W identity(W); double fp(W);
Pair two(W); Rect four(W); Big three(W); W indirect(Eight,W);
W convert(W); W exercise(Eight,W);
__thread W state = 129;
W mix(W x) { return (x * 173893 + 201) ^ (x >> 13); }
W eight(W a,W b,W c,W d,W e,W f,W g,W h) {
    return a+23*b-41*c+91*d-317*e+1157*f-7291*g+19819*h;
}
W backend(W a,W *x,W b){ *x += a; return *x ^ b; }
Pair pair(W x){return (Pair){x+819,x*x+1};}
Rect rect(W x){return (Rect){x/2.,x+0.25,2.*x+1,x*4.};}
Big big(W x){return (Big){x+17,2*x+31,~x};}
double real(W x){return x+1.75;}
int main(void) {
    for(W x=0;x<=256;x++) {
        Pair p=two(x); Rect r=four(x); Big b=three(x);
        printf("%lu %lu %lu %lu %lu %lu %lu %lu %lu %lu %.2f %.2f %.2f %.2f %.2f\n",
               literals(), identity(x), convert(x), indirect(eight,x), exercise(eight,x),
               p.a,p.b,b.a,b.b,b.c,fp(x),r.x,r.y,r.z,r.w);
    }
    return 0;
}
""")
    run(*CLANG, unit, runner, "-o", "callref")
    expected = run("./callref").stdout
    for level in ("-O0", "-O1"):
        run(*CC, level, "-c", unit)
        run(*CLANG, "-O2", "calls.o", runner, "-o", "callcheck")
        assert run("./callcheck").stdout == expected
    asm = run("otool", "-tv", "calls.o").stdout
    for name in ("literals", "identity", "fp", "two", "four", "indirect"):
        body = asm.split("_" + name + ":", 1)[1].split("\n_", 1)[0]
        # No return copy is needed when the callee returns directly
        # to the original caller in x0, x0/x1 or v0..v3.
        assert re.search(r"\bbr?\s+\S+\s*$", body) and not re.search(r"\bblr?\s", body), body
        if name == "literals":
            for j in range(8):
                assert re.search(rf"\bmov\s+[wx]{j}, #0x{j+1}\b", body), body
            assert not re.search(r"\b[wx](?:8|9|1[0-7])\b", body), body
    print("ok   direct and indirect calls, eight integer arguments, TLS, nested calls and scalar and aggregate returns")


def tail_calls():
    declarations = """
typedef unsigned long W;
typedef struct { W a[2]; } Pair;
typedef struct { W a[3]; } Triple;
typedef W (*Fn)(W,W);
W step(W);
W sum(W,W);
W nine(W,W,W,W,W,W,W,W,W);
W var(int,...);
void sink(W);
W inspect(const W *);
Pair make(W);
Triple large(W);
W ping(W,W);
W pong(W,W);
W count(W,W);
"""
    a = source("bounce.c", declarations + """
W count(W n, W v) { if (!n) return v; return count(n-1, v+3); }
W ping(W n, W v) { if (!n) return v; return pong(n-1, v+5); }
W swap(W a, W b) { return sum(b+3,a-7); }
W nested(W a, W b) { return sum(step(b),step(a)); }
W passthrough(W x) { return step(x); }
void done(W n) { sink(n); }
void early(W n) { sink(n); return; }
W frame(W x) { return inspect(&x); }
W vla(W n) { W a[n]; a[0]=n+7; return inspect(a); }
W temp(W n) { return inspect(make(n).a); }
W stack(W n) { return nine(n,1,2,3,4,5,6,7,8); }
W variable(W n) { return var(1,n); }
unsigned narrow(W n) { return (unsigned char)step(n); }
Triple triple(W n) { return large(n); }
W choose(W n) { return n & 1 ? step(n) : step(n+4); }
""")
    b = source("other.c", declarations + """
Fn volatile callback = ping;
W pong(W n,W v){ if (!n) return v; return callback(n-1,v+7); }
""")
    host = source("bounce-check.c", declarations + r"""
#include <stdarg.h>
#include <stdlib.h>
W swap(W,W); W nested(W,W); W passthrough(W); void done(W); void early(W);
W frame(W); W vla(W); W temp(W); W stack(W); W variable(W); unsigned narrow(W);
Triple triple(W); W choose(W);
W state;
W step(W x){ return 13*x+11; }
W sum(W a,W b){ return 5*a+7*b; }
W nine(W a,W b,W c,W d,W e,W f,W g,W h,W i){ return a+b+c+d+e+f+g+h+i; }
W var(int n,...){ va_list v; va_start(v,n); W x=va_arg(v,W); va_end(v); return x; }
void sink(W x){ state=x; }
W inspect(const W *p){
    volatile W pad[128];
    for(int i=0;i<128;i++) pad[i]=0;
    return *p+pad[0];
}
Pair make(W n){return (Pair){{n+33,7}};}
Triple large(W n){return (Triple){{n,7,n+101}};}
int main(int argc,char **argv){
    W n=strtoul(argv[1],0,10);
    if(count(n,13)!=3*n+13 || ping(n,7)!=12*(n/2)+5*(n&1)+7) return 1;
    for(W i=1;i<=511;i++){
        W a=step(i+1), b=i*113;
        if(swap(a,b)!=sum(b+3,a-7) || nested(a,b)!=sum(step(b),step(a))) return 2;
        if(passthrough(a)!=step(a) || choose(i)!=step(i+(i&1 ? 0:4))) return 3;
        done(a); if(state!=a)return 4;
        early(b); if(state!=b)return 5;
        if(frame(a)!=a || vla(i)!=i+7 || temp(b)!=b+33) return 6;
        if(stack(a)!=a+36 || variable(b)!=b || narrow(a)!=(unsigned char)step(a)) return 7;
        if(triple(a).a[2]!=a+101) return 8;
    }
    return 0;
}
""")
    run(*CLANG, host, a, b, "-o", "oracle")
    run("./oracle", "129")
    for level in ("-O0", "-O1", "-O2"):
        run(*CC, level, "-c", a, b)
        asm = run("otool", "-tv", "bounce.o", "other.o").stdout
        def body(name):
            return asm.split(f"_{name}:", 1)[1].split("\n_", 1)[0].split("\nother.o:", 1)[0]
        for name in ("frame", "vla", "temp", "stack", "variable", "narrow", "triple"):
            assert re.search(r"\bbl\s", body(name)), body(name)
        assert len(re.findall(r"\bbl\s", body("temp"))) == 2
        assert bool(re.search(r"\bbl\s", body("choose"))) == (level != "-O2"), body("choose")
        if level != "-O0":
            for name in ("count", "ping", "pong", "swap", "passthrough", "done", "early"):
                code = body(name)
                assert not re.search(r"\b(?:bl|blr|sp)\b", code), code
                assert re.search(r"\bbr?\s+\S+\s*$", code), code
            assert len(body("passthrough").strip().splitlines()) == 1
            assert "br\tx17" in body("pong")
            assert re.search(r"ldp\s+x29, x30, .*\n\w+\s+b\s+", body("nested")), body("nested")
        run(*CLANG, "-O2", host, "bounce.o", "other.o", "-o", "bounce")
        run("./bounce", "3000001" if level != "-O0" else "129")
    run(*CC, "-g", "-O1", "-r", a, b, "-o", "bounce-all.o")
    run("xcrun", "dwarfdump", "--verify", "bounce-all.o")
    run(*CLANG, "-O2", host, "bounce-all.o", "-o", "both")
    run("./both", "3000000")
    print("ok   direct and indirect tail calls, three million iterations, stack lifetimes and merged debug objects")


def implicit_tail_exit():
    unit = source("implicit.c", r"""
typedef void (*Action)(unsigned);
unsigned transform(unsigned);
void push(unsigned);
void direct(unsigned n) {
    if(!n) { push(7); return; }
    if(n==1) return;
    push(transform(n));
}
void indirect(unsigned n, Action a, Action b) {
    if(!n) { a(7); return; }
    if(n==1) return;
    b(transform(n));
}
""")
    host = source("implicit-check.c", r"""
typedef void (*Action)(unsigned);
void direct(unsigned);
void indirect(unsigned,Action,Action);
static unsigned state;
unsigned transform(unsigned n){return n*3;}
void push(unsigned n){state = n;}
void second(unsigned n){state = n+100;}
int main(void) {
    direct(0); if (state!=7) return 1;
    direct(1); if (state!=7) return 2;
    direct(2); if (state!=6) return 3;
    indirect(0,push,second); if (state!=7) return 4;
    indirect(1,push,second); if (state!=7) return 5;
    indirect(3,push,second); if (state!=109) return 6;
    return 0;
}
""")
    on, off = "-foptimize-sibling-calls", "-fno-optimize-sibling-calls"
    for options, expected in [(("-O0", on), 0), (("-O1", on, off), 0), (("-O1", off, on), 4), ((), 4)]:
        stats = run(*CC, *options, "--stats", "-c", unit).stderr
        assert f"{expected} tail calls" in stats, stats
        code = run("otool", "-tv", "implicit.o").stdout
        assert ("br\tx17" in code) == bool(expected), code
        # A backward jump can occupy the implicit return's final IR
        # slot even if the ordinary returns have an appended epilogue.
        if expected:
            edges = re.findall(r"^([0-9a-f]+)\s+b\s+0x([0-9a-f]+)", code, re.M)
            assert sum(int(pc,16) > int(dest,16) for pc, dest in edges) == 2, code
        run(*CLANG, host, "implicit.o", "-o", "implicit")
        run("./implicit", timeout=5)
    print("ok   direct and indirect implicit tail exits, return branches and optimization flags")


def shared_tail_exits():
    # Several transfer sites can reach one restore sequence. Force
    # both shortened and long branches and relocate a call after them.
    cases = "".join(f"if(n=={i})return finish(x+{i});\n" for i in range(1,17))
    unit = source("multi.c", """
typedef unsigned long W;
typedef W (*Fn)(W);
W mix(W);
W finish(W);
W shared(W x, W n) {
    x=mix(x);
""" + cases + """
    if (n&32) {
""" + "x^=x<<7; x+=3;\n"*4200 + """
        return finish(x+33);
    }
    return x;
}
W exits(W x, W n, Fn a, Fn b) {
    x=mix(x);
    if(n<5)return a(x+5);
    if(n<9)return b(x+9);
    if(n<13)return a(x+13);
    if(n<17)return b(x+17);
    return mix(x+101);
}
""")
    host = source("multi-check.c", r"""
#include <stdio.h>
typedef unsigned long W;
typedef W (*Fn)(W);
W shared(W,W);
W exits(W,W,Fn,Fn);
W mix(W n){return n*13+9;}
W finish(W n){return n*7-42;}
int main(void) {
    for (W i=0; i<256; ++i)
        printf("%lu %lu %lu\n",shared(i,i),exits(i,i,mix,finish),exits(i,i,finish,mix));
    return 0;
}
""")
    run(*CLANG, host, unit, "-o", "oracle")
    run(*CC, "-O1", "-c", unit)
    asm = run("otool", "-tv", "multi.o").stdout
    direct, indirect = asm.split("_exits:")
    assert re.search(r"\btbnz\s+.*\n\w+\s+b\s+", direct), direct[:4000]
    assert direct.count("ldp\tx29, x30") == 2
    assert indirect.count("br\tx17") == 1
    run(*CLANG, "-O2", host, "multi.o", "-o", "multi")
    assert run("./multi").stdout == run("./oracle").stdout
    print("ok   17 direct and four indirect transfers share restores across long branches")


def tail_permutations(count=256, trials=31):
    # Late arguments can still read x0..x7 when the wrapper has no
    # frame. Shuffle, duplicate and fold those inputs in the same call.
    rng = random.Random(53755)
    units, wrappers = [], []
    signature = ",".join("W x"+str(i) for i in range(8))
    args = ",".join("x"+str(i) for i in range(8))
    common = f"typedef unsigned long W; typedef W (*Fn)({signature}); W combine({signature});\n"
    code = [common]
    for i in range(count):
        order = rng.sample(range(8),8) if i%2 else rng.choices(range(8),k=8)
        exprs = []
        for n in order:
            a = f"x{n}"
            b = f"x{rng.randrange(8)}"
            exprs.append(a if i%3==0 else rng.choice((a,a,f"{a}+3",f"{a}*{b}",f"{a}^{b}",
                                                      f"{a}-42",f"~{a}",f"{a}>>4",f"({a}?{b}:1)")))
        decl = f"W t{i}({signature})"
        code.append(decl + "{return combine(" + ",".join(exprs) + ");}")
        wrappers.append(decl+";")
        units.append(f"t{i}")
    unit = source("shuffle.c", "\n".join(code))
    host = source("shuffle-check.c", common + "\n".join(wrappers) + f"""
#include <stdio.h>
W combine({signature}){{return x0*101+x1*5+x2*13+x3*19+x4*37+x5*43+x6*53+x7*73;}}
Fn functions[]={{{",".join(units)}}};
int main(void){{
    for(int t=0;t<{trials};t++){{
        W seed=(W)t*0x9687b46deae92a11UL;
        {''.join(f'W x{i}=(seed ^ (seed>>{i+1}))+{i};' for i in range(8))}
        for(int i=0;i<{count};i++) printf("%lu\\n", functions[i]({args}));
    }}
    return 0;
}}
""")
    run(*CLANG, "-O2", "-c", host)
    run(*CLANG, unit, "shuffle-check.o", "-o", "oracle")
    expected = run("./oracle").stdout.splitlines()
    run(*CC, "-O1", "-c", unit)
    run(*CLANG, "shuffle.o", "shuffle-check.o", "-o", "shuffle")
    actual = run("./shuffle").stdout.splitlines()
    assert len(actual) == len(expected) == count*trials
    for i, (a,b) in enumerate(zip(expected,actual)):
        assert a == b, (code[i%count+1], i//count, a, b)
    print(f"ok   {count} eight-argument permutations, {count*trials} results against Clang")


def argument_matrix(seed=31053, count=160, trials=23):
    """Pure argument producers may be evaluated in any order."""
    rng = random.Random(seed)
    common = ["typedef unsigned long W; W mix(W); extern __thread W local; extern W data[8];"]
    library, src = [], []
    signature = "W x, W y, W z"
    names = []
    for n in range(1, 10):
        args = ", ".join(f"W a{i}" for i in range(n))
        common.append(f"W take{n}({args}); typedef W (*F{n})({args});")
        value = " + ".join(f"a{i}*{2*i*i+17*i+5}" for i in range(n))
        library.append(f"W take{n}({args}){{return {value};}}")
    def expr(depth):
        if not depth:
            return rng.choice(("x", "y", "z", "23", "17UL", "data[y&7]", "local",
                               "mix(z)", "(W)&data[x&3]-(W)data", "(W)&local-(W)&local"))
        a = expr(depth-1)
        b = expr(depth-1)
        return rng.choice((f"mix({a})", f"(W)({a})+({b})", f"(x&4?({a}):({b}))",
                           f"(W)({a})>>3", f"~(W)({a})", f"(unsigned char)({a})",
                           f"(W)({a})<({b})", f"take2({a},{b})",
                           f"__builtin_bswap64({a})", f"(int)({a})", f"({a},{b})"))
    for i in range(count):
        n = 1 + i % 9
        name = f"row{i}"
        names.append(name)
        target = f"take{n}" if i%2 else "fp"
        args = ",".join(expr(rng.randrange(3)) for _ in range(n))
        call = f"{target}({args})"
        if i % 4 == 1: call = f"take3(mix(x),{call},z)"
        if i % 4 == 2: call = f"y + {call} + mix(z)"
        if i % 4 == 3: call = f"(x & 2 ? {call} : mix(z))"
        common.append(f"W {name}({signature}, F{n} fp);")
        src.append(f"W {name}({signature}, F{n} fp){{return {call};}}")
    functions = source("matrix.c","\n".join(common+src))
    main = source("matrixcheck.c", "\n".join(common+library) + r"""
#include <stdio.h>
__thread W local=0x13579bdf02468aceUL;
W data[8]={12,34,56,78,90,111,222,333};
W mix(W x){return x*0x7309318ddd112529UL ^ (x>>31);}
int main(void){
    W x=0,y=~0UL,z=1;
""" + f"    for(int i=0;i<{trials};++i){{\n" + "\n".join(
        f'        printf("%lu\\n",{name}(x,y,z,take{1+i%9}));' for i,name in enumerate(names)) + """
        x=mix(z+37);y=mix(x+51);z=mix(y+31);local=mix(local);
    }
    return 0;
}
""")
    run(*CLANG, "-O2", "-c", main)
    run(*CLANG, functions, "matrixcheck.o", "-o", "matrixref")
    expected = run("./matrixref").stdout.splitlines()
    assert len(expected) == count * trials
    for level in ("-O0", "-O1"):
        run(*CC, level, "-c", functions)
        run(*CLANG, "matrix.o", "matrixcheck.o", "-o", "matrix")
        actual = run("./matrix").stdout.splitlines()
        assert len(actual) == len(expected)
        for i, (a, b) in enumerate(zip(actual, expected)):
            assert a == b, (level, src[i % count], i // count, a, b)
    print(f"ok   {count} nested argument lists with {count*trials} results including indirect calls")


def private_reachability():
    # Some functions are reachable only by following the contents of a
    # live table. Others form a private cycle with imports of their own.
    unit = source("graph.c", r'''
typedef int (*Callback)(int);
struct Node {struct Node *next; Callback f;};
extern int unavailable(int);
extern int absent_data;
static int hidden_a(int);
static int hidden_b(int n){return n ? hidden_a(n-1) : unavailable("unreachable bytes"[0]);}
static int hidden_a(int n){return hidden_b(n);}
static int (*unused_table[])(int) = {hidden_a, hidden_b};
static int *unused_import = &absent_data;
static struct Node dead_node = {&dead_node, hidden_a};
static int side(int n){static int state=5; return state++ + n;}
static int backward(int n){return n?side(n):0;}
static struct Node second;
static struct Node first={&second,backward}, second={&first,side};
struct Node *root=&first;
static int address_only(int n){static const char *s=__func__;return n+s[0]-'a';}
Callback get(void){return address_only;}
static int actual(int n){return n*2;}
int exported(int) __attribute__((alias("actual")));
static int forced(void) __attribute__((used));
static int forced(void){return 99;}
static int slot __attribute__((section(".members")))=3;
int entry(int n) {
    static int *unused_local=&absent_data;
    if(0) return unused_table[0](n)+dead_node.f(n)+*unused_import;
    return root->next->f(n);
}
''')
    base = Path("unpruned.o")
    run(*CC, "-O0", "-c", unit, "-o", base)
    dead = {"_hidden_a", "_hidden_b", "_unused_table", "_unused_import", "_dead_node",
            "_unavailable", "_absent_data"}
    assert dead <= set(run("xcrun", "nm", "-j", base).stdout.split())
    live = Path("pruned.o")
    result = run(*CC, "-O1", "--stats", "--repeat", "2", "-c", unit, "-o", live)
    assert result.stderr.count("removed 2 private functions, 4 private objects") == 2, result.stderr
    names = set(run("xcrun", "nm", "-j", live).stdout.split())
    assert names.isdisjoint(dead) and not any(k.startswith("_unused_local.") for k in names), names
    assert {"_forced", "_first", "_second", "_side", "_actual", "_exported", "_slot",
            "_address_only", "_backward", "_get", "_root", "_entry"} <= names, names
    assert b"unreachable bytes" not in live.read_bytes() and live.stat().st_size < base.stat().st_size
    host = source("graph_host.c", r'''
struct Node {struct Node *next; int (*f)(int);};
extern struct Node *root;
int (*get(void))(int);
int entry(int),exported(int);
int main(void) {
    if (entry(4)!=9 || root->f(2)!=8 || root->next->next!=root) return 1;
    return get()(13)!=13 || exported(9)!=18;
}
''')
    run(*CLANG, host, live, "-o", "graph")
    run("./graph")

    # Leave a valid empty object when every definition is private.
    empty = source("no_roots.c", "int absent(void); static int a(void){return absent();} static int b;")
    run(*CC, "-c", empty)
    assert not run("xcrun", "nm", "-j", "no_roots.o").stdout
    bad = source("still_checked.c", "static int unused(void){return missing;} int ok;")
    assert "missing" in run(*CC, "-c", bad, fails=True).stderr

    # More symbols than physical parsers. The last live definition can
    # reach the whole chain and none of its interleaved dead neighbors.
    n = 2304
    parts = ["static int live0(void){return 1;}"]
    for i in range(1, n):
        parts.append(f"static int live{i}(void){{return live{i-1}()+1;}}")
        parts.append(f"static int never{i}(void){{return never{i}();}}")
    parts.append(f"int main(void){{return live{n-1}()!={n};}}")
    chain = source("private_chain.c", "\n".join(parts))
    for flags, inlined in ((["-fno-inline"], 0), ([], 1)):
        # The only leaf is live0. Its caller becomes a leaf after
        # replacement, but the inliner never follows an expanded call.
        log = run(*CC, "--stats", *flags, chain, "-o", "private_chain").stderr
        assert f"removed {n-1+inlined} private functions, 0 private objects" in log, log
        assert f"inlined {inlined} call" in log, log
        run("./private_chain")
    print("ok   private call and data cycles, aliases, retained sections and a 2,304-function chain")


def inline_calls():
    program = ROOT / "tests/inline_calls.c"
    run(*CLANG, program, "-o", "baseline")
    expected = run("./baseline").stdout
    flags = [("-O0", "-finline"), ("-O1", "-finline", "-fno-inline"),
             ("-fno-inline", "-O1", "-finline"), ()]
    sizes, calls = [], []
    for i, options in enumerate(flags):
        obj = Path(f"leaves{i}.o")
        result = run(*CC, *options, "--stats", "-c", program, "-o", obj)
        count = int(re.search(r"inlined (\d+) call", result.stderr)[1])
        calls.append(int(re.search(r"functions, (\d+) calls", result.stderr)[1]))
        sizes.append(obj.stat().st_size)
        run(*CLANG, obj, "-o", "leaves")
        assert run("./leaves").stdout == expected
        names = set(run("xcrun", "nm", "-j", obj).stdout.split())
        assert {"_square", "_once", "_retained", "_required", "_external_name", "_modify",
                "_read_volatile", "_choose", "_visible"} <= names, names
        small = {"_id", "_sub", "_inc", "_total", "_linear", "_compare", "_field",
                 "_high", "_round32", "_widen", "_fixed", "_truth", "_narrow"}
        if i < 2:
            assert not count and small <= names, (result.stderr, names)
        else:
            assert count >= 28 and calls[1] - calls[i] == count, result.stderr
            assert small.isdisjoint(names), names
            asm = run("xcrun", "otool", "-tv", obj).stdout
            body = asm.split("_calculate:", 1)[1].split("_main:", 1)[0]
            assert not re.search(r"\bbl[r]?\s", body), body
    assert sizes[2] < sizes[1] and Path("leaves2.o").read_bytes() == Path("leaves3.o").read_bytes()
    print("ok   inline calls, address-taken functions, side effects, displacements, noinline and flags")


def inline_matrix(seed=7729, n=192, trials=13):
    rng = random.Random(seed)
    headers = ["int printf(const char *, ...);", "typedef unsigned long word;"]
    calls = []
    for index in range(n):
        # Unsigned arithmetic plus integer promotions from narrow formals.
        # Repetition and shuffled order require preserving live arguments.
        width = rng.choice(("unsigned", "word"))
        result = rng.choice((width, "short", "unsigned char", "_Bool", "int", "word"))
        types = [rng.choice((width, "long", "short", "unsigned char", "_Bool"))
                 for _ in range(rng.randint(1, 4))]
        names = "abcd"[:len(types)]
        formals = ", ".join(t + " " + name for t, name in zip(types, names))
        operands = [f"({width}){rng.choice(names)}" for _ in range(rng.randint(1, 4))]
        expr = operands[0]
        for term in operands[1:]:
            k = rng.choice(["+", "-", "*", "^", "|", "&", "/", "%", "<<", ">>", "<", ">="])
            if k in ("/", "%"):
                term = f"({term} | 1)"
            if k in ("<<", ">>"):
                term = f"({term} & 31)"
            expr = f"(({width})({expr}) {k} {term})"
        headers.append(f"static {result} f{index}({formals}) {{ return {expr}; }}")
        args = ", ".join(f"x ^ {rng.getrandbits(64)}ul" for _ in names)
        calls.append(f"(word)f{index}({args})")
    # High outgoing slots in a variadic call stress frame growth after
    # a call is replaced by a sequence needing its own scratch slots.
    body = ["int main(void) { word x=0; for(int i=0;i<" + str(trials) + ";++i) {"]
    for i in range(0, len(calls), 12):
        group = calls[i:i+12]
        body.append('printf("' + '%lx ' * len(group) + r'\n", ' + ", ".join(group) + ");")
    body.append("x = x*2862933555777941757ul + 3037000493ul; }return 0;}")
    program = source("matrix.c", "\n".join(headers + body))
    run(*CLANG, program, "-o", "oracle")
    expected = run("./oracle").stdout.split()
    assert len(expected) == n * trials
    for flag in ("-fno-inline", "-finline"):
        r = run(*CC, "-O1", "--stats", flag, program, "-o", "matrix")
        values = run("./matrix").stdout.split()
        if values != expected:
            i = next(i for i, v in enumerate(values) if v != expected[i])
            raise AssertionError((flag, i, headers[2+i%n], calls[i%n], expected[i], values[i]))
        if flag == "-finline":
            count = int(re.search(r"inlined (\d+) call", r.stderr)[1])
            assert count >= n // 3, r.stderr
    print(f"ok   {count} inlined helpers, {n*trials:,} mixed-width results, argument reuse and spills")


def inline_debug():
    # Three nonempty ranges in a single statement. Two share a
    # declaration with an address-taken out-of-line copy. The third
    # follows a forward declaration. The identity emits no words.
    source("small.h", """static int increment(int);
static int keep(int x) {
    return x * 3;
}
static int identity(int n) { return n; }
""")
    program = source("combine.c", """#include "small.h"
int (*ptr)(int)=keep;
int combine(int x) {
    return identity(increment(keep(x))) + keep(x - 1);
}
static int increment(int n) {
    return n + 1;
}
int main(void) {return combine(4) != 22 || ptr(7) != 21;}
""")
    r = run(*CC, "-O1", "-g", "--stats", "-c", program)
    assert "inlined 4 calls" in r.stderr
    run(*CC, "-g", "combine.o", "-o", "combined")
    run("./combined")
    for path in ("combine.o", "combined.dSYM"):
        run("xcrun", "dwarfdump", "--verify", path)
        info = run("xcrun", "dwarfdump", "--debug-info", path).stdout
        assert info.count("DW_TAG_inlined_subroutine") == 3, info
        assert re.findall(r'DW_AT_abstract_origin\s+\(\S+ "(\w+)"', info) == [
            "keep", "keep", "increment", "keep"], info
        assert re.findall(r"DW_AT_call_column\s+\((\d+)\)", info) == ["31", "21", "43"], info
    lookup = run("xcrun", "lldb", "--no-lldbinit", "--batch",
                 "-o", "image lookup -f small.h -l 3",
                 "-o", "image lookup -f combine.c -l 7", "./combined").stdout
    assert lookup.count("[inlined] keep at small.h:3:5") == 2, lookup
    assert "[inlined] increment at combine.c:7:5" in lookup, lookup
    assert all(f"combine.c:4:{col}" in lookup for col in (21, 31, 43)), lookup
    print("ok   DWARF inline origins, adjacent ranges and a standalone function pointer target")


def arm64_assembly():
    unit = ROOT / "tests/arm64_asm.c"
    for cc in (CLANG, CC):
        for opt in ("-O0", "-O1"):
            run(*cc, "-std=gnu99", opt, unit, "-o", "arm64-asm")
            assert run("./arm64-asm", timeout=10).stdout == "ARM64 INLINE ASSEMBLY: ALL PASSED\n"
    strict = source("strict_asm.c", r"""
        #ifndef __GCC_ASM_FLAG_OUTPUTS__
        #error missing asm flag support
        #endif
        int main(void) {
            int asm = 4;
            __asm__ volatile("add %w0,%w0,#3" : "+r"(asm));
            return asm != 7;
        }""")
    run(*CC, "-std=c99", strict, "-o", "strict_asm")
    run("./strict_asm")
    print("ok   arm64 operands, flags, memory, exclusive accesses, clobbers and asm goto")


def arm64_encodings():
    # Compare entire instruction streams with Apple's assembler. These
    # functions are only inspected. The executable cases use valid inputs.
    lines = []
    for prefix, bits in (("w", 32), ("x", 64)):
        a, b, c, d = (f"{prefix}{j}" for j in range(4))
        for op in "mov mvn neg negs clz cls rev rev16 rbit".split():
            lines.append(f"{op} {a},{b}")
        for op in "add adds sub subs adc adcs sbc sbcs and ands bic bics orr orn eor eon mul mneg sdiv udiv".split():
            lines.append(f"{op} {a},{b},{c}")
        for op in "lsl lsr asr ror".split():
            lines.extend([f"{op} {a},{b},{c}", f"{op} {a},{b},#{bits-1}"])
        for op in "madd msub".split():
            lines.append(f"{op} {a},{b},{c},{d}")
        for op in "csel csinc csinv csneg".split():
            lines.append(f"{op} {a},{b},{c},hi")
        for op in "cset csetm".split():
            lines.append(f"{op} {a},le")
        lines += [f"extr {a},{b},{c},#7", f"adds {a},{b},#4095", f"sub {b},{a},#17,lsl #12",
                  f"sub {a},{b},#-1", f"and {a},{b},#0x3fc0", f"orr {a},{b},#0x80000000",
                  f"eor {a},{b},{c},ror #13", f"cmp {a},{b},asr #6", f"cmn {a},#17",
                  f"tst {a},#31", f"mov {a},#-2", f"mov {b},#0xab0000", f"mov {c},#0x1ffff",
                  f"ldp {a},{b},[x3,#-16]", f"stp {b},{a},[x2,#32]",
                  f"0: cbnz {a},0b", f"cbz {c},2f", f"tbz {b},#{bits-1},0b",
                  f"tbnz {a},#7,2f", "b.hi 2f", "b 0b", "2: nop"]
        for suffix in (["", "b", "h"] if bits == 32 else [""]):
            for op in "ldr str".split():
                lines.extend([f"{op}{suffix} {a},[x3,#24]", f"{op}{suffix} {c},[x1,#-5]"])
            for op in "ldar stlr ldxr ldaxr".split():
                lines.append(f"{op}{suffix} {a},[x3]")
            for op in "stxr stlxr".split():
                lines.append(f"{op}{suffix} w2,{a},[x3]")
    lines += ["rev32 x1,x2", "umulh x0,x1,x2", "smulh x0,x1,x2", "sxtb x0,w1", "sxth w1,w2",
              "sxtw x1,w2", "uxtb w0,w1", "uxth w1,w2", "uxtw x1,w2", "ldrsw x0,[x2,#64]",
              "ldur x1,[x0,#-256]", "stur w0,[x1,#255]", "mov x1,#0xff00ff00ff00ff00",
              "add x0,x1,x2,lsl #63", "tst w0,w1,lsr #2", "clrex", "clrex #4", "isb", "isb sy",
              "yield", "nop", "dsb sy", "dmb ish", "dmb ishld", "dmb ishst", "dmb osh"]
    lines += ["prfm pldl1keep,[x0]", "prfm pldl2keep,[x1,#24]", "prfm pldl3strm,[x1,#8]",
              "prfm pstl1keep,[x0]", "prfm plil2strm,[x0]", "ldrb w0,[x1,w2,SXTW]",
              "ldr x0,[x1,w2,UXTW #3]", "ldrsw x0,[x1,x2,lsl #2]", "str w0,[x1,w2,sxtw]",
              "ldrh w0,[x1,x2]", "add x0,x1,w2,UXTW", "subs x0,x1,w2,SXTW #3",
              "cinv w1,w1,cc", "cinc x0,x1,hi", "cneg x0,x1,ge"]
    lines += ["mrs x0,CurrentEL", "mrs x1,MPIDR_EL1", "mrs x2,cntfrq_el0", "mrs x3,cntpct_el0",
              "mrs x0,cntvct_el0", "hvc #0", "hvc #65535", "brk #4660", "svc #1",
              "wfe", "wfi", "sev", "sevl"]
    # Do not split a set of numeric labels between templates.
    groups = []
    for line in lines:
        if not groups or len(groups[-1]) == 32 or line.startswith("0:"):
            groups.append([])
        groups[-1].append(line)
    blocks = ['__asm__ volatile("' + r'\n'.join(g) + '" ::: "x0","x1","x2","x3");' for g in groups]
    unit = source("asm_words.c", "void words(void){\n" + "\n".join(blocks) + "\n}")
    assembly = source("words.s", "\n".join(lines) + "\n")
    run(*CLANG, "-c", assembly, "-o", "expected.o")

    def words(obj):
        listing = run("xcrun", "otool", "-tvV", "-j", obj).stdout
        return re.findall(r'^[0-9a-f]{16}\s+([0-9a-f]{8})\s', listing, re.M)

    expected = words("expected.o")
    assert len(expected) == len(lines)
    for opt in ("-O0", "-O1"):
        run(*CC, opt, "-c", unit)
        actual = words("asm_words.o")
        assert len(actual) >= len(expected)
        for line, want, got in zip(lines, expected, actual):
            assert want == got, (opt, line, want, got)
    print(f"ok   {len(lines)} arm64 instruction encodings compared with Apple's assembler")


def asm_linkage():
    leaf = source("leaf.c", r"""
        __asm__(".text\n"
                ".p2align 2\n"
                ".globl _sum\n"
                "_sum:\n"
                "add w0,w0,w1\n"
                "ret\n");
        extern int sum(int x, int y);
        static long times3(long);
        __asm(".text\n_times3:\nadd x0,x0,x0,lsl #1\nret");
        int combined(int x) { return (int)times3(sum(x,4)); }
        __asm__(".global _answer\n_answer:\nmov w0,#42\nret");
    """)
    caller = source("asm_call.c", r"""
        static int five(int x) { return x * 5; }
        extern int four(int);
        #define CALL(dst, src, f) __asm__ volatile( \
            "mov w0, %w1\n\t" \
            "b Lnext_%=\n\t" \
            "mov w0,#1\n" \
            "Lnext_%=:\n\t" \
            "bl %c[fn]\n\t" \
            "mov %w0,w0" \
            : "=r"(dst) : "r"(src),[fn]"i"(f) : "x0","lr","memory","cc")
        int calc(int x) {
            int a[2] = {0};
            CALL(a[0],x,five);
            CALL(a[1],x+2,&four);
            return a[0] + a[1];
        }
    """)
    main = source("asm_main.c", """
        int sum(int, int);
        int answer(void);
        int combined(int);
        int calc(int);
        int four(int x) { return x * 4; }
        int main(void) {
            return answer()!=42 || sum(3,8)!=11 || combined(5)!=27 || calc(9)!=89;
        }
    """)
    for producer in (CC, CLANG):
        for opt in ("-O0", "-O1"):
            run(*producer, opt, "-c", leaf, caller)
            listing = run("xcrun", "nm", "leaf.o").stdout
            for name in ("T _sum", "T _answer", "t _times3"):
                assert name in listing, (opt, name, listing)
            relocs = run("otool", "-rv", "asm_call.o").stdout
            for name in ("_five", "_four"):
                assert re.search(rf"BR26\s+False\s+{name}\b", relocs), relocs
            for consumer in (CC, CLANG):
                run(*consumer, opt, main, "leaf.o", "asm_call.o", "-o", "asm_link")
                run("./asm_link")
    print("ok   file-scope arm64 functions, local labels, branch relocations and 8 mixed Clang links")
    longest = source("long_asm.c", r'__asm__(".globl _longest\n_longest:\n' +
                     r'nop\n' * 62 + r'mov w0,#5\nret");')
    run(*CC, "-c", longest)
    listing = run("otool", "-tv", "long_asm.o").stdout
    assert len(re.findall(r"\bnop\b", listing)) == 62 and "ret" in listing, listing
    ten = source("many_regs.c", r"""
        int main(void) {
            int a[4];
            __asm__ volatile("add %w0,%w4,%w9\n\tadd %w1,%w5,%w8\n\t"
                             "sub %w2,%w6,%w7\n\tadd %w3,%w8,%w9"
                             : "=&r"(a[0]),"=&r"(a[1]),"=&r"(a[2]),"=&r"(a[3])
                             : "r"(2),"r"(5),"r"(8),"r"(4),"r"(3),"r"(6));
            return a[0]!=8 || a[1]!=8 || a[2]!=4 || a[3]!=9;
        }""")
    for level in ("-O0", "-O1"):
        run(*CC, level, ten, "-o", "ten")
        run("./ten")
    print("ok   full 64-instruction leaf and 10 assembly registers with spilled operands")


def debug_lines():
    folder = Path("debug 雪")
    folder.mkdir()
    header = source(folder / "step.h", """#pragma once
static int twice(int x) {
    return x * 2;
}
#define ADD(X) total += twice(X)
""")
    body = source(folder / "measure.c", """#include "step.h"
int total;
int *address = &total;
static int unused(void) { return 333; }
__attribute__((section("__TEXT,__cold"))) int measure(int n) {
    total = 0;
    if (0)
        total = 10000;
    for (int i = 0; i < n; ++i)
        ADD(i);
    return *address;
}
""")
    main = source(folder / "entry.c", """int measure(int);
int main(void) {
    return measure(4) != 12;
}
""")
    pair = source(folder / "pair.c", '#include "step.h"\nint pair(int x) { return twice(x); }\n')
    data = source(folder / "only.c", "int storage;\n")
    units = [pair, main, data, body]
    dump = ["xcrun", "dwarfdump"]

    def verify(path):
        result = run(*dump, "--verify", path)
        assert "No errors." in result.stdout, result.stdout + result.stderr

    def section(path, name):
        return run("xcrun", "otool", "-s", "__TEXT", name, path).stdout.splitlines()[1:]

    for opt in ("-O0", "-O1"):
        run(*CC, opt, "-g", "--repeat", "2", "-c", *units)
        objects = [Path(p.name).with_suffix(".o") for p in units]
        together = [p.read_bytes() for p in objects]
        run(*CC, opt, "-gline-tables-only", "--batch-size", "1", "-c", *reversed(units))
        assert together == [p.read_bytes() for p in objects]
        for obj in (objects[0], objects[1], objects[-1]):
            verify(obj)
        assert b"__DWARF" not in objects[2].read_bytes()
        obj = objects[-1]
        info = run(*dump, "--debug-info", "--debug-line", "--debug-ranges", obj).stdout
        assert '"measure"' in info and '"twice"' in info
        assert "step.h" in info and "measure.c" in info
        assert ('"unused"' in info) == (opt == "-O0")
        assert info.count("end_sequence") == (3 if opt == "-O0" else 1), info
        assert info.count("DW_TAG_inlined_subroutine") == int(opt == "-O1"), info
        if opt == "-O1":
            assert 'DW_AT_abstract_origin' in info and 'DW_AT_call_line' in info, info
        rows = [tuple(int(x, 16 if i == 0 else 10) for i, x in enumerate(m))
                for m in re.findall(r"^(0x[0-9a-f]+)\s+(\d+)\s+(\d+)\s+(\d+)", info, re.M)]
        assert (10, 9, 1) in [r[1:] for r in rows] and (3, 5, 2) in [r[1:] for r in rows], info
        assert not any(line == 8 and file == 1 for pc, line, column, file in rows)
        address = next(pc for pc, line, column, file in rows if file == 1 and line == 10)
        lookup = run(*dump, "--lookup", hex(address), obj).stdout
        assert 'measure' in lookup and 'measure.c' in lookup, lookup
        plain = run(*CC, opt, "--stats", "-c", body, "-o", "plain.o")
        text = run("xcrun", "otool", "-l", obj).stdout
        sections = re.findall(r"sectname __(?:text|cold)\s+segname __TEXT\s+addr \S+\s+size (0x[\da-f]+)", text)
        code_bytes = sum(int(s, 16) for s in sections)
        assert code_bytes and f"{code_bytes} code bytes" in plain.stderr, plain.stderr
        run(*CC, opt, "-g", "-g0", "-c", body, "-o", "stripped.o")
        assert Path("plain.o").read_bytes() == Path("stripped.o").read_bytes()
        for name in ("__text", "__cold"):
            assert section(obj, name) == section("plain.o", name)
        run(*CC, opt, "-g", *units, "-o", "symbols")
        run("./symbols")
        bundle = Path("symbols.dSYM")
        verify(bundle)
        uuids = [run(*dump, "--uuid", p).stdout.split()[1] for p in ("symbols", bundle)]
        assert uuids[0] == uuids[1]
        # The linked executable no longer has its temporary input objects.
        # LLDB must find the dSYM and resolve a header and a macro call.
        lookup = run("xcrun", "lldb", "--no-lldbinit", "--batch",
                     "-o", "image lookup -f step.h -l 3",
                     "-o", "image lookup -f measure.c -l 10",
                     "-o", "breakpoint set -f entry.c -l 3", "./symbols").stdout
        assert "step.h:3:5" in lookup and "measure.c:10:9" in lookup and "entry.c:3" in lookup, lookup
        if opt == "-O1":
            assert lookup.count("[inlined] twice at step.h:3:5") == 2, lookup
        if opt == "-O0":
            source(bundle / "keep", "keep")
        else:
            assert (bundle / "keep").read_text() == "keep"

    # Rebase the contribution from a static library next to a Clang CU.
    run(*CC, "-g", "--emit-archive", "debug.a", body)
    run(*CLANG, "-gdwarf-4", "-gline-tables-only", "-c", main, "-o", "external.o")
    run(*CC, "-g", "external.o", "debug.a", "-o", "mixed debug")
    run("./mixed debug")
    verify("mixed debug.dSYM")
    info = run(*dump, "--debug-info", "mixed debug.dSYM").stdout
    assert '"measure"' in info and '"main"' in info and '"twice"' in info
    print("ok   DWARF v4, optimized PCs, macro and header locations, LLDB, mixed Clang and library dSYMs")


def debug_boundaries():
    # Two files with the same name, plus a byte immediately beyond one
    # MiB in the main file. Exercise both lexical scan paths and the
    # variable-length file, column, line and instruction deltas.
    roots = [Path("line-first"), Path("line-second")]
    for folder in roots:
        folder.mkdir()
    a, b = [folder / "same.c" for folder in roots]
    a.write_bytes(b" " * (1 << 20) + b"\rint compact(void) {\r\n" + b"\n" * 8192 +
                  b" " * 200 + b"return 7;\r}\n")
    b.write_text("int second(int n){\n" + "    n += 1;\n" * 1024 + "    return n;\n}\n")
    run(*CC, "-g", "-c", a, b, "--outdir", "line-objects")
    for index, line, column in [(0, 8195, 201), (1, 1026, 5)]:
        obj = Path("line-objects") / f"{index:04}_same.o"
        run("xcrun", "dwarfdump", "--verify", obj)
        rows = run("xcrun", "dwarfdump", "--debug-line", obj).stdout
        assert f"{roots[index]}/same.c" in rows
        assert re.search(rf"^0x\w+\s+{line}\s+{column}\s+1\s", rows, re.M), rows[-600:]
    for j in range(130):
        source(f"seq{j}.h", f"static int fn{j}(void){{return {j};}}\n")
    headers = source("many_headers.c", "".join(f'#include "seq{j}.h"\n' for j in range(130)) +
                     "int main(void) { return fn129() != 129; }\n")
    run(*CC, "-g", "-c", headers)
    dump = run("xcrun", "dwarfdump", "--debug-line", "many_headers.o").stdout
    assert re.search(r"^0x\w+\s+1\s+\d+\s+131\s", dump, re.M), dump[-400:]
    run(*CC, "-g", "many_headers.o", "-o", "many_headers")
    run("./many_headers")
    run("xcrun", "dwarfdump", "--verify", "many_headers.dSYM")

    # File-scope assembly has no C statement records. Its first address
    # must belong to the assembly definition, even with a C prototype.
    unit = source("raw.c", r"""int raw(void);

__asm__(".text\n.globl _raw\n_raw:\nmov w0, #9\nret");
int main(void) { return raw() != 9; }
""")
    run(*CC, "-g", unit, "-o", "raw")
    run("./raw")
    raw = run("xcrun", "dwarfdump", "--debug-line", "raw.dSYM").stdout
    assert re.search(r"^0x\w+\s+3\s+1\s+1\s", raw, re.M), raw

    # Protect existing artifacts if the debug output collides, is a
    # symlink, or aliases an input through the filesystem.
    old = Path("raw").read_bytes()
    dwarf = Path("raw.dSYM/Contents/Resources/DWARF/raw")
    prior = dwarf.read_bytes()
    source("change.c", "int main(void){return 1;}\n")
    dwarf.write_bytes(unit.read_bytes())
    os.link(dwarf, "keep.c")
    result = run(*CC, "-g", "keep.c", "-o", "raw", fails=True)
    assert "overwrite input" in result.stderr and dwarf.read_bytes() == unit.read_bytes()
    dwarf.write_bytes(prior)
    assert Path("raw").read_bytes() == old
    Path("protected.dSYM").symlink_to("raw.dSYM", target_is_directory=True)
    result = run(*CC, "-g", "change.c", "-o", "protected", fails=True)
    assert "debug bundle" in result.stderr and not Path("protected").exists()
    assert dwarf.read_bytes() == prior
    print("ok   DWARF large files, CRLF, file 131, assembly entries and staged bundle safety")


def asm_diagnostics():
    forms = [
        ('asm(""); asm("nop")', "expected"),
        ('asm volatile volatile("nop");', 'invalid inline assembly statement'),
        ('asm (42);', 'invalid inline assembly statement'),
        (r'asm ("bad\0text");', 'invalid inline assembly statement'),
        ('asm("mov %w0,#1":"r"(x));', 'constraint'),
        ('asm("" : "+r"(x) : "0"(x));', 'constraint'),
        ('asm("" : "=r"(x) : "0"(x), "0"(x));', 'constraint'),
        ('asm("" : "=r"(x) : "0"(1L));', 'constraint'),
        ('asm("" : "=z"(x));', 'constraint'),
        ('asm("" : "=@ccxy"(x));', 'constraint'),
        ('asm("" : "=r"(x) : "[bad]"(x));', 'constraint'),
        ('asm("" : : "I"(4097));', 'constraint'),
        ('asm("" : : "i"(x));', 'assembly operand'),
        ('asm("mov %w2, #0" : "=r"(x));', 'assembly operand'),
        ('asm("mov %w[m],#1" : [n]"=r"(x));', 'assembly operand'),
        ('asm("" : [n]"=r"(x) : [n]"r"(x));', 'assembly operand'),
        ('asm("" : "=r"(1));', 'lvalue'),
        ('asm("" : : "r"(1.0));', 'assembly operand'),
        ('asm("mov %w0, #1" : "=@cceq"(x));', 'assembly operand'),
        ('asm("" ::: "v0");', 'clobber'),
        ('asm("mov x8,#4");', 'clobber'),
        ('asm("add %w0, %x0, #2" : "+r"(x));', 'assembly instruction'),
        ('asm("hvc #65536");', 'assembly instruction'),
        ('asm("svc #-1");', 'assembly instruction'),
        ('asm("brk");', 'assembly instruction'),
        ('asm("mrs %w0,CurrentEL":"=r"(x));', 'assembly instruction'),
        ('asm("mrs %0,unknown":"=r"(x));', 'assembly instruction'),
        ('asm("sub %w0,%w0,#4097" : "+r"(x));', 'assembly instruction'),
        ('asm("str %w0,[%x1,#99999]" :: "r"(x), "r"(&x));', 'assembly instruction'),
        ('asm("add xzr,xzr,#1");', 'assembly instruction'),
        ('asm("mov xzr,#0xff00ff00");', 'assembly instruction'),
        ('asm("stxr w0,w0,[x1]" ::: "x0","x1");', 'assembly instruction'),
        ('asm("ldp x1,x1,[x0]" ::: "x0","x1");', 'assembly instruction'),
        ('asm("lsl %w0,%w0,#32" : "+r"(x));', 'assembly instruction'),
        ('asm("unknown");', 'assembly instruction'),
        ('asm("b.eq 1f");', 'assembly instruction'),
        ('asm("1: b 2b");', 'assembly instruction'),
        ('asm goto ("b %l[missing]" : : : : here); here: x++;', 'assembly operand'),
        ('asm goto ("b %l0" : : : : missing);', 'label'),
        ('asm goto ("b %l1" : "+r"(x) : : : ok); ok: x++;', 'assembly operand'),
        ('asm goto ("b %l0" : : : : to); int a[x]; to: a[0]=2;', 'variable'),
        ('asm("' + r'nop\n'*65 + '");', 'assembly exceeds'),
        ('asm("' + ' ' * 4097 + '");', 'assembly exceeds'),
        ('asm("" : : ' + ','.join(['"r"(x)'] * 11) + ');', 'assembly exceeds'),
        ('asm("" : : ' + ','.join(['"i"(1)'] * 17) + ');', 'assembly exceeds'),
        ('asm("nop" ::: '+','.join(['"x0"']*5)+', "x30");', 'clobber'),
    ]
    forms += [
        ('asm("ldr w0, [x1, w2]" ::: "x0","x1","x2");', "assembly operand"),
        ('asm("str w0, [x1, w2, sxtw #3]" ::: "x0","x1","x2");', "assembly instruction"),
        ('asm("add x0, x1, w2, uxtw #5" ::: "x0","x1","x2");', "assembly instruction"),
        ('asm("prfm pldl4keep, [x0]" ::: "x0");', "assembly instruction"),
        ('asm("prfm pldl1keep, [x0,#9]" ::: "x0");', "assembly instruction"),
    ]
    forms += [(f'asm("" ::: "{r}");', 'clobber') for r in ("x18","w18","fp","x29","x30","x31","sp","lr")]
    for j, (body, reason) in enumerate(forms):
        unit = source("bad_asm.c", f"int f(int x){{{body} return x;}}")
        err = run(*CC, "-std=gnu99", "-c", unit, fails=True).stderr
        assert reason in err, (j, body, reason, err)
    top = [
        ('asm("_sum:");', "file-scope"),
        (r'asm("_sum:\nmov w0,#2");', "file-scope"),
        (r'asm(".globl _x\n_y:\nret");', "file-scope"),
        (r'asm("_x:\nret"); int x(void);', "file-scope"),
        (r'asm("_x:\nret"); asm("_x:\nret");', "duplicate function"),
        (r'asm(".globl _x\n_x:\nret"); int x;', "file-scope"),
        (r'asm("_x:\nb 1f\nret\n1:");', "assembly instruction"),
        (r'asm("_x:\nmov x19,#1\nret");', "clobber"),
        (r'asm("_x:\nret\n_y:\nret");', "file-scope"),
        (r'asm(".data\n_x:\nret");', "file-scope"),
        (r'asm("_x:\nbl _y\nret");', "assembly instruction"),
        (r'asm("_x:\nsub sp,sp,#16\nret");', "assembly instruction"),
        ('int f(int x){asm("ret");return x;}', "assembly instruction"),
        (r'int f(void){asm("b Lgone_%=" ::: "cc");return 0;}', "assembly instruction"),
        (r'int f(void){asm("Ldup: nop\nLdup: nop");return 0;}', "assembly instruction"),
        ('int g(void);int f(void){asm("mov %w0,#0"::"i"(g));return 0;}', "assembly operand"),
        (r'int g(void);int f(void){asm("' + r'bl %c0\n' * 30 +
         '"::"i"(g):"lr");return 0;}', "capacity"),
    ]
    for body, reason in top:
        unit = source("bad_def.c", body)
        err = run(*CC, "-std=gnu99", "-c", unit, fails=True).stderr
        assert reason in err, (body, reason, err)
    print(f"ok   {len(forms)+len(top)} arm64 constraint, clobber, instruction and branch diagnostics")


def reachable_imports():
    unit = source("reach.c", r"""#include <stdio.h>
extern int missing(const char *);
extern int disabled;
static int route(int i) {
    int n=0;
    if (0) { n=missing("never"); n+=disabled; }
    if (0x100000000ULL) n++;
    else n+=missing("dead else");
    if (0.0) n+=missing("real");
    if (!1) n+=missing("bang");
    while (0) missing("loop");
    for (;0;) ++disabled;
    do { n+=3; } while (0);
    n += 1 || missing("or");
    n += 0 && missing("and");
    n += 0 ? missing("conditional") : (i ? 7 : 11);
    if (i) goto inside;
    if (0) {
        n += missing("before label");
      inside:
        n+=100;
    }
    switch (i) {
        if (0) {
        case 1: n+=6; break;
        case 4: n+=13; break;
        }
        default: n+=14;
    }
    if (i ? 0 : 1) n+=37;
    if (i ? 1 : 0) n+=54;
    switch (i) {
        case 2: return n + 200;
        default: break;
    }
    goto end;
    missing("after goto");
  end:
    printf("%s %d %s\n",__func__,n,i?"ok":"zero");
    return n;
    missing("after return");
}
static int count(int n) {
    int i=0;
    while (1) {
        if (i==n) return i;
        ++i;
    }
    return missing("after endless loop");
}
int main(void) {
    for(int j=0;j<5;++j) printf("got %d %d\n",route(j),count(j));
    return 0;
}
""")
    # Clang -O0 may import targets of constant-false loops. Make any
    # accidental call in the reference terminate the test.
    stubs = source("stubs.c", "#include <stdlib.h>\nint disabled; int missing(const char *s){abort();}")
    run(*CLANG, unit, stubs, "-o", "clang-reach")
    expected = run("./clang-reach").stdout
    for compiler in (CC, [*CC, "-O0"]):
        run(*compiler, "-c", unit, "-o", "reach.o")
        imports = run("xcrun", "nm", "-u", "reach.o").stdout
        assert "_missing" not in imports and "_disabled" not in imports
        assert b"after goto" not in Path("reach.o").read_bytes()
        run(*CLANG, "reach.o", "-o", "reach")
        assert run("./reach").stdout == expected
    print("ok   unreachable imports and literals, switch and goto entry, joins and short-circuit results")


def value_optimization():
    unit = source("values.c", r"""
typedef unsigned long W;
int side(int);
int absent(void);
int folded(void){
    int a=1, b=42+12, c=a+2*b+(b-2)/2;
    return c<150 ? c : 99;
}
long divide(void){long x=-27; long q=x/11; long r=x%11; return q*100+r;}
int never(int x){int a=4; if(a*3==17) return absent(); return x+a;}
int choose(int x){return x ? side(x):side(x+4);}
int effects(int x){int a=side(x); a=42; return a;}
int keep(void){volatile int x=1; x=8; return x;}
int move(int x){int y=5; int *p=&y; *p+=x; return y*3;}
W widths(void){
    unsigned char x=257U; signed char y=-5; unsigned short z=65538U;
    _Bool b=256; W g=0x8123456789abcdefUL;
    return (g>>51) + x + (W)(long)y*3 + ((W)z<<34) + b;
}
int arms(int x){
    int a=9;
    if(x==0)goto done;
    if(x<0)a=side(x);
    else a=x*5;
done:
    return a;
}
""")
    host = source("values-main.c", r"""
#include <stdio.h>
int folded(void),never(int),choose(int),effects(int),keep(void),move(int),arms(int);
unsigned long widths(void);
long divide(void);
int calls;
int side(int x){ ++calls; return x*3+1; }
#ifndef CHECK_ABSENT
int absent(void){return -5;}
#endif
int main(void) {
    if(folded()!=135||divide()!=-205||keep()!=8)return 1;
    printf("%lu\n",widths());
    for(int x=-512;x<=512;x++){
        calls=0;
        int a=choose(x),b=effects(x),c=arms(x);
        printf("%d %d %d %d %d %d\n",never(x),a,b,move(x),c,calls);
        if(calls!=2+(x<0))return 2;
    }
    return 0;
}
""")
    run(*CLANG, unit, host, "-o", "oracle")
    expected = run("./oracle").stdout
    def build(*options):
        result = run(*CC, "--stats", "-c", *options, unit)
        return result.stderr, Path("values.o").read_bytes()
    _, normal = build("-O1")
    assert build("-O2", "-O1")[1] == normal
    assert "_absent" in run("nm", "-u", "values.o").stdout
    stats, optimized = build("-O0", "-O2")
    assert optimized == build("-O2")[1] and len(optimized)<len(normal)
    folds = re.search(r"(\d+) constant folds, (\d+) dead stores", stats)
    assert folds and int(folds[1])>=20 and int(folds[2])>=8, stats
    assert "_absent" not in run("nm", "-u", "values.o").stdout
    asm = run("otool", "-tv", "values.o").stdout
    def body(name):
        return asm.split("_"+name+":",1)[1].split("\n_",1)[0]
    for name in ("folded","divide","never"):
        assert len(body(name).strip().splitlines()) == 2, body(name)
    assert body("keep").count("\tstr\t") == 2 and "\tldr\t" in body("keep")
    assert "\tbl\t" in body("effects")
    assert not re.search(r"\bbl\s", body("choose")), body("choose")
    for flags in ([], ["-g", "-fno-inline", "-fno-optimize-sibling-calls"]):
        build("-O2", *flags)
        if flags:
            run("xcrun", "dwarfdump", "--verify", "values.o")
        run(*CLANG, "-O2", "-DCHECK_ABSENT", "values.o", host, "-o", "values")
        assert run("./values").stdout == expected
    print("ok   -O2 folds and stores, dead imports, signed division, volatile access, aliases and call effects")


def value_matrix(seed=447313, count=180, trials=53):
    rng = random.Random(seed)
    source_text = ["typedef unsigned long W;"]
    outputs = []
    for index in range(count):
        wide = index % 2
        t, suffix, width = ("W", "UL", 64) if wide else ("unsigned", "U", 32)
        def constant():
            return f"0x{rng.getrandbits(width):x}{suffix}"
        def expr(depth):
            if depth == 0:
                return rng.choice(("p", "q", "r", constant()))
            op = rng.choice(("+", "-", "*", "&", "|", "^", ">>", "<<", "%", "/",
                             "==", "!=", ">", "<", ">=", "<="))
            left, right = expr(depth-1), expr(depth-1)
            if op in ("<<", ">>"):
                right = f"(({right}) & {width-1})"
            if op in ("/", "%"):
                right = f"(({right}) | 1{suffix})"
            return f"(({t})(({left}) {op} ({right})))"
        # Every leaf is unsigned. This permits intentional wrapping even
        # when two subexpressions would otherwise both have type int.
        terms = [expr(3) for _ in range(3)]
        name = f"fold{index}"
        source_text.append(f"""
W {name}(W x, W y) {{
    {t} p={constant()},q={constant()},r={constant()};
    {t} a={terms[0]},b={terms[1]},c={terms[2]};
    {t} z=p;
    if(x&1)z=b; else z=a;
    if(y&2)goto join;
    z^=c;
join:
    for(unsigned i=0;i<(x&3);i++)z=z*33+(y^i);
    switch(y&3){{
        case 0: z+=a;break;
        case 1: z^=b;break;
        default: z-=c;
    }}
    return (W)z*0x8187abcdefffffffUL ^ (W)a*73UL ^ (W)b*101UL ^ c;
}}
""")
        outputs.append(f"    printf(\"%lu\\n\",{name}(x,y));")
    unit = source("fold.c","\n".join(source_text))
    driver = source("fold-main.c", "#include <stdio.h>\ntypedef unsigned long W;\n"
                    + "".join(f"W fold{i}(W,W);\n" for i in range(count))
                    + f"int main(void){{for(W i=0;i<{trials};i++){{W x=17*i,y=i*0x77eab44579100359UL;"
                    + "\n".join(outputs) + "}return 0;}\n")
    run(*CLANG, "-O2", "-c", driver)
    run(*CLANG, unit, "fold-main.o", "-o", "oracle")
    expected = run("./oracle").stdout.splitlines()
    assert len(expected) == count*trials
    for level in ("-O1", "-O2"):
        result = run(*CC, level, "--stats", "-c", unit)
        if level == "-O2":
            assert int(re.search(r"(\d+) constant folds", result.stderr)[1]) > 10*count
        run(*CLANG, "fold.o", "fold-main.o", "-o", "check")
        actual = run("./check").stdout.splitlines()
        assert len(actual) == len(expected)
        for row,(a,b) in enumerate(zip(expected,actual)):
            assert a==b,(row//count,source_text[row%count+1],a,b)
    print(f"ok   -O2 integer expressions, {count*trials} shuffled branch, loop, goto and switch results")


def optimized_conditions():
    # Every condition code in both directions, including unordered FP
    # comparisons, and joins where either predecessor supplies the value.
    program = ["#include <math.h>\n#include <stdio.h>\n"]
    loop = []
    ops = ["==", "!=", "<", ">", "<=", ">="]
    for index, kind in enumerate(["int", "unsigned", "long", "unsigned long", "float", "double"]):
        number = kind in ("float", "double")
        values = "0,-0.0,1,-1,-7,3.5,INFINITY,-INFINITY,NAN" if number else (
            "0,1,-1,4095,4096,4097,-4095,-4096,-4097,0x80000000u,0x7fffffff,0x12345678")
        if "long" in kind:
            values += ",0x8000000000000000ul,0x7fffffffffffffffl,0xfecba9876543210ul"
        n = len(values.split(","))
        program.append(f"int case{index}({kind} x,{kind} y,int select){{unsigned r=0;\n")
        for j, op in enumerate(ops):
            program.append(f"if(x{op}y) r|={1<<j};\n")
            program.append(f"r|=(x{op}-4096)?{64<<j}:0;\n")
            program.append(f"if(x{op}4095) r|={4096<<j};\n")
            program.append(f"r|=(((select?x:y){op}4096) && (x{op}y || !select))?{262144<<j}:0;\n")
        program.append("""
    if ((select ? x : 0) == 0) r|=1u<<24;
    if ((select ? x<y : y<x)) r|=1u<<25;
    if (!x || (y && !select)) r|=1u<<26;
    int t=0;
    do { if (++t>1) {r|=1u<<27;break;} } while (x>y);
    return r;
}
""")
        loop.append(f"""{{
    {kind} a[]={{{values}}};
    for(int i=0;i<{n};++i) for(int j=0;j<{n};++j)
        printf("%x %x\\n",case{index}(a[i],a[j],0),case{index}(a[i],a[j],1));
}}
""")
    program.append("int main(void){" + "".join(loop) + "return 0;}\n")
    unit = source("conditions.c", "".join(program))
    run(*CLANG, "-O2", unit, "-o", "cond_ref")
    expected = run("./cond_ref").stdout
    for level in ("-O0", "-O1"):
        run(*CC, level, "--repeat", "2", unit, "-o", "cond")
        assert run("./cond").stdout == expected

    unit = source("arithmetic.c", """int add(int x){return x+42;}
int pair(int x, int y){return x-y;}
long times(long x){return x*16;}
unsigned quotient(unsigned x){return x/128u;}
unsigned modulo(unsigned x){return x%128u;}
unsigned mask(unsigned x){return x^0x00ff00ffu;}
""")
    run(*CC, "-O1", "-c", unit)
    asm = run("otool", "-tv", "arithmetic.o").stdout
    instructions = re.findall(r"^[0-9a-f]{16}\s+(\w+)", asm, re.MULTILINE)
    assert instructions == [op for name in ("add", "sub", "lsl", "lsr", "and", "eor")
                            for op in (name, "ret")], asm
    print("ok   optimized comparison branches, NaNs, short-circuit joins and scalar arm64 instruction shapes")


def bit_branches():
    # Test every possible W and X bit index, both branch directions and
    # equality folds that leave a gap between the mask and its test.
    funcs, checks = [], []
    for width in (32, 64):
        typ = "unsigned" if width == 32 else "unsigned long"
        for bit in range(width):
            name = f"m{width}_{bit}"
            literal = hex(1 << bit) + ("u" if width == 32 else "ul")
            value = f"(x & {literal})"
            pred = [value, "!" + value, value + "!=0", value + "==0"][bit % 4]
            funcs.append(f"int {name}({typ} x){{if({pred})return 13;return -5;}}")
            checks.append(f"if ({name}(v) != (((v>>{bit}) & 1) ^ {bit%2} ? 13 : -5)) return 1;")
    unit = source("bits.c", "\n".join(funcs))
    main = source("bit-main.c", "\n".join(f.split("{")[0]+";" for f in funcs) + """
int main(void){
    for(int i=0;i<130;i++){
        unsigned long v=i==128?0:i==129?~0ul:(1ul<<(i/2)) ^ (0ul-(i&1));
""" + "\n".join(checks) + """
    }
    return 0;
}
""")
    for level in ("-O0", "-O1"):
        run(*CC, level, "--repeat", "2", "-c", unit)
        run(*CLANG, main, "bits.o", "-o", "bits")
        run("./bits")
        asm = run("otool", "-tv", "bits.o").stdout
        tests = re.findall(r"^[0-9a-f]{16}\s+(tbn?z)\s", asm, re.M)
        assert tests == (["tbz", "tbnz"] * 48 if level == "-O1" else []), tests

    # Sign bits, saved input registers, inlined tests, operator joins,
    # short-circuit values and repeated masks with a one-bit period.
    unit = source("mask.c", r'''#include <stdio.h>
static unsigned low(unsigned v){return v & 128;}
static long side;
long touch(long n){side+=n;return n;}
static int test(long x, unsigned long y, int c) {
    int n=0;
    if(x<0)n|=1;
    if((int)x>=0)n|=2;
    if(y%2)n|=4;
    if(y & 0x0000000100000001ul)n|=8;
    if((y & 0x8080808080808080ul)!=0)n|=16;
    if(c ? y&1 : x&8)n|=32;
    if(low(y))n|=64;
    int u=(x & 4) && touch(c);
    int v=(y & 2) || touch(c);
    if(u)n|=128;
    if(v)n|=256;
    if(!(x & 0x100))n|=512;
    return n;
}
int main(void){
    unsigned long v=17;
    for(int i=0;i<1024;i++){
        v=v*6364136223846793005ul+1;
        int a=test((long)v,v>>1,i&1);
        int b=test((long)(v>>2),v,i&2);
        printf("%d %d %ld\n",a,b,side);
    }
    return 0;
}
''')
    run(*CLANG, unit, "-o", "ref-masks")
    expected = run("./ref-masks").stdout
    for level in ("-O0", "-O1"):
        run(*CC, level, unit, "-o", "masks")
        assert run("./masks").stdout == expected
    print("ok   12,480 bit tests, 2,048 sign, join, repeated-mask and short-circuit cases")


def bit_branch_limits():
    # At +8191 and -8192 words a bit test reaches its destination.
    # One more word in either direction requires the inverted test over B.
    def nops(n):
        full, rest = divmod(n, 24)
        def block(count):
            return '__asm__ volatile("' + r"nop\n" * count + '");\n'
        return block(24) * full + (block(rest) if rest else "")

    code = "".join(f"int ahead{j}(unsigned x){{if(x&8u){{" + nops(8188+j) + "return 7;}return 9;}\n" +
                   f"int back{j}(unsigned x){{do{{" + nops(8191+j) + "x--;}while(x&1u);return x;}\n"
                   for j in range(2))
    unit = source("edges.c", code)
    run(*CC, "-O1", "-g", "-c", unit)
    asm = run("otool", "-tv", "edges.o").stdout
    jumps = re.findall(r"^[0-9a-f]{16}\s+(tbn?z|b)\s", asm, re.M)
    assert jumps == ["tbz", "tbnz", "tbnz", "b", "tbz", "b"], jumps
    main = source("edges-main.c", """
int ahead0(unsigned), back0(unsigned), ahead1(unsigned), back1(unsigned);
int main(void) {
    for(unsigned x=1;x<=16;x++){
        int y=(x&8)?7:9, z=(x-1)&~1u;
        if(ahead0(x)!=y || ahead1(x)!=y || back0(x)!=z || back1(x)!=z) return 1;
    }
    return 0;
}
""")
    run(*CLANG, main, "edges.o", "-o", "edges")
    run("./edges")
    print("ok   Arm64 bit branch range at both endpoints and one word beyond")


def optimized_addresses():
    # A64 scales a 12-bit unsigned offset by the memory access width.
    # Test the last encodable index, the first two outside and negative indexing.
    unit = source("offsets.c", r"""
#include <stdio.h>
struct Word { int low, high; };
struct Record { long id; struct Word pair; };
static struct Record cells[4100];
static unsigned char bytes[4100];
static long words[4100];
long pick(long *p) { return p[4095]; }
long fields(struct Record *p){return p[30].pair.high+p[29].pair.low;}
unsigned long choose(int i) {
    switch(i) {
        case 0: return 0;
        case 1: return 0xfffffffffffffffful;
        case 2: return 0xfffffff0u;
        case 3: return 0xffffffff0000fffful;
        case 4: return 0x0000ff00ff00ff00ul;
        case 5: return 0x8ead123400002345ul;
        case 6: return 0xff00ff00ff00ff00ul;
        case 7: return 0x8000000000000000ul;
        default: return 0xfffffffful;
    }
}
long total(unsigned char *p, long *q) {
    return p[-1]+p[4095]+p[4096]+p[4097]+q[4095]+q[4096]+q[4097]+q[-1];
}
int steps(int n) {
    int k=0, sum=0;
    for (int i=0; i<n; ++i) {
        sum+=k++; k++; ++k; --k;
        if (i%4==0) sum+=++k;
        sum+=k; k--;
    }
    return sum+k;
}
int main(void) {
    for (int i=0;i<4100;++i) {
        words[i]=i*1234567891L; bytes[i]=(unsigned char)(i^97);
        cells[i].pair.low=3*i; cells[i].pair.high=5*i;
    }
    printf("%ld %ld %ld %d\n",pick(words),total(bytes+1,words+1),fields(cells),steps(31));
    for (int i=0;i<9;++i) printf("%lx\n",choose(i));
    return 0;
}
""")
    run(*CLANG, "-O2", unit, "-o", "offsets_ref")
    expected = run("./offsets_ref").stdout
    for level in ("-O0", "-O1"):
        run(*CC, level, "-c", unit)
        run(*CLANG, "offsets.o", "-o", "offsets")
        assert run("./offsets").stdout == expected
    asm = run("otool", "-tv", "offsets.o").stdout
    pick = asm.split("_pick:")[1].split("_fields:")[0]
    assert re.search(r"ldr\s+x0, \[x0, #(?:0x7ff8|32760)\]", pick), pick
    print("ok   arm64 scaled address boundaries, wide constants and live and discarded updates")


@contextmanager
def running_worker():
    import json
    import select

    with subprocess.Popen([*CC, "--worker"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE) as child:
        def send(request, failure=False, timeout=90):
            child.stdin.write((request if isinstance(request, bytes) else json.dumps(request).encode()) + b"\n")
            child.stdin.flush()
            if not select.select([child.stdout], [], [], compiler_timeout(timeout))[0]:
                raise AssertionError(f"worker did not respond to {request}")
            data = child.stdout.readline()
            assert data, child.stderr.read()
            response = json.loads(data)
            assert (response["status"] != 0) == failure, response
            assert isinstance(response["stdout"], str) and isinstance(response["stderr"], str)
            return response

        try:
            yield send
            child.stdin.close()
            assert child.wait(timeout=20) == 0 and not child.stdout.read()
        finally:
            if child.poll() is None:
                child.kill()
                # Reap the worker before deleting its working directory on Ctrl+C.
                child.wait()


def worker_for_test():
    return nullcontext(group_worker) if group_worker else running_worker()


def executable_images():
    flag = "-fuse-ld=metal"
    path = Path("linked program")
    exe = "./" + path.name

    def check():
        run("codesign", "--verify", "--strict", path)
        run("xcrun", "dyld_info", "-validate_only", path)
        header = run("xcrun", "otool", "-hlv", path).stdout
        for field in ("EXECUTE", "PIE", "LC_MAIN", "LC_CODE_SIGNATURE", "LC_DYLD_CHAINED_FIXUPS",
                      "LC_DYLD_EXPORTS_TRIE", "LC_UUID", "LC_BUILD_VERSION", "/usr/lib/libSystem.B.dylib"):
            assert field in header, field
        assert "maxprot rwx" not in header and "initprot rwx" not in header
        return header

    # Nothing imported, no data segment or fixup pages.
    bare = source("standalone.c", "int main(int n,char**v){return n!=2 || v[1][0]!='Q';}\n")
    result = run(*CC, flag, "--stats", bare, "-o", path)
    assert "0 imports, 0 stubs, 0 fixup pages" in result.stderr
    check()
    run(exe, "Q")

    a = source("image first.c", r"""
#include <stdio.h>
#include <dlfcn.h>
extern int dispatch(int), replaceable(void);
extern int buffer[20000], *alias;
extern _Thread_local int current, delta;
extern int (*external_function)(const char *);
extern int hidden, visible;
extern char _mh_execute_header;
int replaceable(void) { return 73; }
static int (*const table[])(int) = {dispatch, dispatch};
static int n;
__attribute__((constructor)) static void start(void) { n = 41; puts("start"); }
__attribute__((destructor)) static void stop(void) { printf("stop %d\n", n); }
int main(int argc, char **argv) {
    if (argc != 3 || argv[2][0] != 'b' || buffer[19999] || alias != buffer + 19999) return 1;
    if (dlsym(RTLD_DEFAULT, "hidden") || dlsym(RTLD_DEFAULT, "visible") != &visible) return 2;
    if (dlsym(RTLD_DEFAULT, "_mh_execute_header") != &_mh_execute_header) return 3;
    if (current != 11 || delta || !external_function || external_function != puts) return 4;
    delta = 7;
    *alias = 9;
    external_function("callback");
    n += table[argc & 1](hidden);
    printf("%d %d %d %d\n", n, current, delta, replaceable());
    return 0;
}
""")
    b = source("image second.c", r"""
#include <stdio.h>
int buffer[20000];
int *alias = &buffer[19999];
int visible = 3;
__attribute__((visibility("hidden"))) int hidden = 2;
_Thread_local int current = 11, delta;
int (*external_function)(const char *) = puts;
__attribute__((weak)) int replaceable(void){ return 1; }
int dispatch(int k){ current += delta; return buffer[19999] + k + current + visible; }
""")
    run(*CLANG, "-std=c11", a, b, "-o", "image-clang")
    expected = run("./image-clang", "a", "b").stdout
    assert expected == "start\ncallback\n73 18 7 73\nstop 73\n", expected
    for level in ("-O0", "-O1", "-O2"):
        flags = [flag, "--stats", "-std=c11", level, "-lm", "-ldl", "-lpthread"]
        result = run(*CC, *flags, "--batch-size", "1", a, b, "-o", path)
        assert "partial link | 2 objects" in result.stderr and "executable |" in result.stderr
        assert run(exe, "a", "b").stdout == expected
        header = check()
        assert all(name in header for name in ("__got", "__stubs", "__mod_init_func", "__thread_vars"))
        exports = run("xcrun", "dyld_info", "-exports", path).stdout
        assert all(name in exports for name in ("__mh_execute_header", "_visible", "_current", "_dispatch"))
        assert "_hidden" not in exports
        before = path.read_bytes()
        run(*CC, *flags, "--batch-size", "2", a, b, "-o", path)
        assert path.read_bytes() == before
    result = run(*CC, flag, "-O2", ROOT / "tests/thread_local.c", "-o", path)
    assert run(exe).stdout == "24 workers passed\n"
    old = path.read_bytes()

    missing = source("undefined.c", "int needed(void); int main(void){return needed();}\n")
    absent = source("no-entry.c", "int exported(void){return 2;}\n")
    run(*CC, "-c", bare, "-o", "image-other.o")
    for diagnostic, args in (
        ("undefined symbol _needed", [missing]),
        ("entry point _main", [absent]),
        ("duplicate symbol _main", [bare, bare]),
        ("does not support -g", ["-g", bare]),
        ("requires an executable link", [bare, "image-other.o"]),
        ("requires an executable link", ["-c", bare]),
        ("requires an executable link", ["-dynamiclib", bare]),
        ("requires an executable link", ["-r", bare]),
        ("requires an executable link", ["-Wl,-no_fixup_chains", bare]),
        ("unsupported Metal linker option", ["-lunknown", bare]),
        ("unsupported Metal linker framework", ["-framework", "Unknown", bare]),
    ):
        result = run(*CC, flag, *args, "-o", path, fails=True)
        assert diagnostic in result.stderr, (diagnostic, result.stderr)
        assert path.read_bytes() == old
    print("ok   signed executable images, imports, hidden symbols, constructors, TLS and staged errors")


def executable_tables():
    # Several pages of rebases, exported-name prefix splits, exact prefix
    # terminals and offsets requiring multi-byte ULEBs in dyld's trie.
    names = ["item", "item0", "item000", "item0000tail", "_mh", "_mh_execute_header_end"]
    names += [f"item{i:04d}" for i in range(4096)]
    count = len(names)
    parts = []
    for k in range(0, count, 64):
        text = "".join(f"int {name} = {i + 1};\n" for i, name in enumerate(names[k:k + 64], k))
        parts.append(source(f"exports{k}.c", text))
    top = source("image-tables.c", r"""
#include <stdio.h>
#include <dlfcn.h>
""" + "".join(f"extern int {name};\n" for name in names) + """
static int *addr[] = {""" + ",\n".join("&" + name for name in names) + """};
static const char *labels[] = {""" + ",\n".join('"' + name + '"' for name in names) + r"""};
int main(void) {
    unsigned count = sizeof addr / sizeof addr[0];
    for (unsigned i = 0; i < count; ++i)
        if (*addr[i] != i + 1 || dlsym(RTLD_DEFAULT,labels[i]) != addr[i]) return 1;
    printf("%u\n", count);
    return 0;
}
""")
    path = Path("image-tables")
    cmd = [*CC, "-O2", "-fuse-ld=metal", "-o", path, top, *parts]
    run(*cmd, "--batch-size", "9")
    assert run("./image-tables").stdout == f"{count}\n"
    run("xcrun", "dyld_info", "-validate_only", path)
    exports = run("xcrun", "dyld_info", "-exports", path).stdout.splitlines()
    assert sorted(line.split()[1] for line in exports if line.lstrip().startswith("0x")) == \
        sorted(["_" + name for name in names] + ["_main", "__mh_execute_header"])
    before = path.read_bytes()
    run(*cmd, "--batch-size", "128")
    assert path.read_bytes() == before
    print(f"ok   {count} dynamic symbol lookups, {2*count} chained pointers and stable signed bytes")


def compiler_worker():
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
        assert first["pipelines"] == (15 if MODE == "--verify" else 0)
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
        # This batch initializes the wide lexer and symbol scheduling
        # pipelines. Check both the work reduction and pipeline reuse.
        assert wide["pipelines"] == (20 if MODE == "--verify" else 0), wide
        if MODE == "--verify":
            counts = re.search(r"(\d+) scheduled threads, (\d+) direct threads", wide["stderr"])
            assert counts and 0 < int(counts[1]) < int(counts[2]), wide
        assert not job(large_args)["allocations"]
        source(directory / "prefix1.c", '#include "first/choice.h"\nint a=VALUE;\n')
        source(directory / "prefix2.c", '#include "first/choice.h"\nint b=VALUE;\n')
        shared_args = ["--stats", "-c", "prefix1.c", "prefix2.c"]
        shared = job(shared_args)
        assert shared["pipelines"] == (21 if MODE == "--verify" else 0), shared
        assert "1 header copy" in shared["stderr"]
        assert "0 header copies" in job(["--no-share-headers", *shared_args])["stderr"]
        assert "1 header copy" in job(shared_args)["stderr"]

        debug_args = ["-g", "-c", *args, "-o", obj.name]
        symbols = job(debug_args)
        assert symbols["pipelines"] == (22 if MODE == "--verify" else 0), symbols
        assert b"__debug_line" in obj.read_bytes()
        assert not job(debug_args)["allocations"]
        archive_args = ["--stats", "--emit-archive", "source.a", *args]
        packed = job(archive_args)
        assert packed["pipelines"] == (26 if MODE == "--verify" else 0), packed
        assert "sorted index" in packed["stderr"]
        snapshot = (directory / "source.a").read_bytes()
        assert not job(archive_args)["allocations"]
        assert (directory / "source.a").read_bytes() == snapshot
        partial_args = ["--stats", "-r", "-o", "combined.o", *args, "prefix2.c"]
        linked = job(partial_args)
        assert linked["pipelines"] == (31 if MODE == "--verify" else 0), linked
        assert "partial link |" in linked["stderr"]
        snapshot = (directory / "combined.o").read_bytes()
        assert not job(partial_args)["allocations"]
        assert (directory / "combined.o").read_bytes() == snapshot
        job(["-r", "-o", "combined.o", "prefix1.c", "prefix1.c", "-Ifirst"], True)
        assert (directory / "combined.o").read_bytes() == snapshot
        values = ["--stats", "-O2", "-c", *args, "-o", obj.name]
        optimized = job(values)
        assert "constant folds" in optimized["stderr"]
        assert optimized["pipelines"] == (32 if MODE == "--verify" else 0), optimized
        assert not job(values)["allocations"]
        program_args = ["--stats", "-O2", "-fuse-ld=metal", *args, "-o", "native program"]
        program = job(program_args)
        assert program["pipelines"] == (39 if MODE == "--verify" else 0), program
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
        assert "usage:" in send(["--help"])["stdout"]
    print("ok   resident compiler reuse, fresh headers and macros, isolated diagnostics and recovery after errors")


def anonymous_members():
    unit = source("members.c", r'''
#include <stddef.h>
#include <stdio.h>
#include <stdint.h>
typedef enum Sample Sample;
typedef Sample (*Change)(Sample *p);
struct Before { Sample *p; };
enum Sample { Red = -1, Green = 2 };
typedef enum Opaque Opaque;
static const Opaque *identity(const Opaque *p) { return p; }
typedef int Filter(int x);
typedef Filter *Callback;
typedef int Fold(Filter convert, int x);
Filter twice;
int twice(int x) { return x * 2; }
int apply(int ((*f)(int)), int x) { return f(x) + 1; }
int invoke(Filter f, int x) { return (*f)(x); }
struct Info {
    unsigned char prefix;
    union {
        uint64_t packed;
        struct {
            int x;
            union { int y; unsigned bits:13; };
        };
    };
    enum Choice { A = 5, B = A+2 } choice;
    struct { unsigned char data[4]; int end; };
};
struct Info info = { .prefix=7, .x=-10, .y=21, .choice=B, .data={1,2,3,4}, .end=-1 };
int *ptr = &info.y;
static Sample get(Sample *p) { return *p; }
static struct Info alter(struct Info in) {
    in.bits += 4; in.data[3]++; in.x -= 7;
    return in;
}
int main(void) {
    Sample s = Red;
    struct Before first = { &s };
    Callback cb = twice;
    Change read_sample = get;
    Fold *f = invoke;
    if (identity(0) || read_sample(first.p) != -1 || f(cb,3) != 6 || apply(twice,9) != 19) return 1;
    struct Info a = { .packed=UINT64_MAX, .y=-2, .choice=A, .end=9 };
    struct Info b = alter(info);
    struct Info c = { 4, {12}, B, {{1,2,3,4},5} };
    printf("%lu %lu %lu %lu %lu %lu\n", sizeof(a), _Alignof(struct Info),
           offsetof(struct Info,x), offsetof(struct Info,y), offsetof(struct Info,data[2]),
           offsetof(struct Info,end));
    printf("%d %d %d %d %d %d %d %d %d %d\n", *ptr, info.x, a.x, a.y, b.x, b.bits,
           b.data[3], b.end, c.data[0], c.end);
    return 0;
}
''')
    for cc in ([*CLANG, "-std=c11"], [*CC, "-O0"], CC):
        run(*cc, unit, "-o", "members")
        assert run("./members").stdout == "32 8 8 12 22 24\n21 -10 0 -2 -17 25 5 -1 1 5\n"
    print("ok   anonymous records, promoted designators, function typedefs and completed enum tags")


def darwin_glob():
    folder = Path("glob fixture")
    folder.mkdir()
    for name in ("one.c", "two.c", "extra.h", "ignored.txt"):
        source(folder / name, "")
    unit = source("path-match.c", r"""#include <glob.h>
#include <dirent.h>
#include <sys/stat.h>
#include <stddef.h>
#include <math.h>
#include <stdio.h>
#include <string.h>
#include <errno.h>
int main(void) {
    glob_t g = {0};
    g.gl_offs=1;
    if (glob("glob fixture/*.c",GLOB_DOOFFS,0,&g)) return 10;
    if (g.gl_pathc!=2 || g.gl_pathv[0] || g.gl_pathv[3]) return 11;
    if (glob("glob fixture/*.h",GLOB_DOOFFS|GLOB_APPEND,0,&g)) return 12;
    printf("%zu %zu %zu %zu %zu %zu %d\n",sizeof g,offsetof(glob_t,gl_flags),
           offsetof(glob_t,gl_pathv),offsetof(glob_t,gl_errfunc),offsetof(glob_t,gl_stat),g.gl_pathc,ESPIPE);
    for(size_t i=1;i<=g.gl_pathc;i++) printf("%s\n",g.gl_pathv[i]);
    globfree(&g);
    glob_t missing = {0};
    int result = glob("glob fixture/*.m",GLOB_NOESCAPE,0,&missing);
    if (result!=GLOB_NOMATCH) return 13;
    globfree(&missing);
    double constants[]={M_E,M_LOG2E,M_LOG10E,M_LN2,M_LN10,M_PI,M_PI_2,M_PI_4,M_1_PI,
                        M_2_PI,M_2_SQRTPI,M_SQRT2,M_SQRT1_2};
    for (int i=0;i<13;i++) printf("%a\n",constants[i]);
    return 0;
}
""")
    run(*CLANG, unit, "-o", "glob-sdk")
    run(*CC, unit, "-o", "glob-builtins")
    output = run("./glob-builtins").stdout
    assert output == run("./glob-sdk").stdout, output
    assert output.splitlines()[1:4] == ["glob fixture/" + name for name in ("one.c", "two.c", "extra.h")]
    print("ok   Darwin glob_t layout, glob and globfree with libSystem and 13 exact math constants")


def static_assertions():
    path = source("layout.c", r'''#include <assert.h>
#include <stdint.h>
#include <stddef.h>
struct Row { unsigned short key; _Static_assert(sizeof(int64_t)==8,"integer " "width"); long payload; };
enum { Width = 3, N = 13 };
static_assert(sizeof(struct Row) == 16 && offsetof(struct Row, payload) == 8, "row layout");
int table[N];
_Static_assert(sizeof(table)/sizeof(*table)==N, "array length");
_Static_assert((1ULL << 40), "high bit is set");
_Static_assert(1);
int main(void) {
    int row[Width];
    static_assert(sizeof(row) == Width * sizeof(int), "local array");
    { enum { N = 7 }; static_assert(N==7, "inner name"); }
    static_assert(N==13, "outer name");
    return 0;
}
''')
    source("once.h", r'''
#define NOTE(x) _Pragma(#x)
NOTE(once)
#pragma clang diagnostic push
NOTE(GCC diagnostic ignored "-Wdeprecated-declarations")
enum { Marker = 23 };
_Pragma("clang diagnostic pop")
''')
    pragmas = source("pragmas.c", r'''
#include "once.h"
#include "once.h"
int main(void) {
    NOTE(GCC diagnostic push)
    int _Pragma("message(\"layout check\")") value = Marker;
    NOTE(GCC diagnostic pop)
    return value != 23;
}
''')
    for cc in ([*CLANG, "-std=c11"], CC):
        for unit in (path, pragmas):
            run(*cc, unit, "-o", "check")
            run("./check")
    result = run(*CC, "-E", pragmas).stdout
    assert "_Pragma" not in result and result.count("enum") == 1
    print("ok   file, field and block assertions, diagnostic pragmas and macro-expanded once")


def pointer_sign_mode():
    test = source("sign.c", r'''
const unsigned char *bytes = "AB";
static unsigned *pass(int *ptr) { return ptr; }
static int f(const int *a, const char *text) { return *a + text[1]; }
int main(void) {
    int a = 5;
    unsigned *b = &a;
    signed char s = 1;
    unsigned char *q = &s;
    return f(b, bytes) != 71 || *pass(&a) != 5 || *q != 1;
}
''')
    for flags in ([], ["-Wno-pointer-sign", "-Wpointer-sign"]):
        assert "incompatible" in run(*CC, *flags, "-c", test, fails=True).stderr
    for cc in (CLANG, CC):
        run(*cc, "-Wno-pointer-sign", test, "-o", "sign")
        run("./sign")
    for decl in ("const int *a = 0; unsigned *b = a;", "long *a = 0; unsigned long long *b = a;",
                 "int **a = 0; unsigned **b = a;", "int *a = 0; unsigned char *b = a;",
                 "_Atomic int *a = 0; unsigned *b = a;", "float *a = 0; unsigned *b = a;"):
        bad = source("sign-bad.c", "void test(void) {" + decl + "}")
        assert "incompatible" in run(*CC, "-Wno-pointer-sign", "-c", bad, fails=True).stderr
    print("ok   opt-in pointer signedness conversions preserve qualifiers, rank and pointer depth")


def half_precision():
    source("halves.h", r'''
typedef _Float16 H;
#ifdef EXPLICIT_DOUBLE
#define VARIADIC_TYPE double
#else
#define VARIADIC_TYPE H
#endif
typedef struct { H x, y, z; } Triple;
typedef union { H h; unsigned short bits; } Bits;
Triple transform(Triple a, H b, H c, H d, H e, H f, H g, H h, H i);
H variadic(int n, ...);
unsigned classify(H a);
double widen(H a);
H narrow(double x);
H calc(H a, H b);
extern const H constants[9];
''')
    provider = source("halves.c", r'''
#include "halves.h"
#include <stdarg.h>
#include <math.h>
const H constants[9] = { -0.0f16, 0x1p-24f16, 0x1p-14F16, 65504.0f16,
                         1.00048828125f16, 1.0004882812500000000001f16,
                         0x1.006p0f16, (H)0.75 + 2, 2.0f16 / 3.0f16 };
Triple transform(Triple a, H b, H c, H d, H e, H f, H g, H h, H i) {
    a.x += b * c;
    a.y -= d / e;
    a.z = f + g - h + i;
    return a;
}
H variadic(int n, ...) {
    va_list args;
    va_start(args, n);
    H a = va_arg(args, VARIADIC_TYPE);
    double b = va_arg(args, double);
    va_end(args);
    return a + (H)b;
}
unsigned classify(H a) {
#ifdef __METALC__
    int kind = isnan(a) ? 1 : isinf(a) ? 2 : !a ? 3 : isnormal(a) ? 4 : 5;
    return kind + (signbit(a) ? 8 : 0);
#else
    Bits b = { a };
    int m = b.bits & 32767;
    return (m > 31744 ? 1 : m == 31744 ? 2 : !m ? 3 : m >= 1024 ? 4 : 5) + (b.bits >> 15) * 8;
#endif
}
double widen(H a) { return (double)a; }
H narrow(double x) { return (H)x; }
H calc(H a, H b) {
    if (a < b) { a++; return (a * b) - b; }
    if (a == b) return -(H)(a + 3);
    return (H)(a - b) / b;
}
''')
    consumer = source("halfmain.c", r'''
#include "halves.h"
#include <stdio.h>
int main(void) {
    if (sizeof(H) != 2 || sizeof(Triple) != 6 || sizeof(1.0f16 + 1) != 2) return 1;
    Triple a = {1, 2, 3};
    a = transform(a, 2, 3, 4, 8, 7, 9, 5, 1);
    if (a.x != 7 || a.y != 1.5 || a.z != 12 || variadic(2, (VARIADIC_TYPE)a.y, (double)a.x) != 8.5) return 2;
    if (fwrite(constants, 2, 9, stdout) != 9) return 3;
    for (int j = 0; j < 65536; ++j) {
        Bits u;
        u.bits = (unsigned short)j;
        double x = widen(u.h);
        volatile float y = u.h;
        Bits v = { narrow(x) };
        Bits z = { (H)y };
        Bits r = { calc(u.h, 0.75f16) };
        unsigned short row[5] = { v.bits, z.bits, r.bits, classify(u.h),
                                  (unsigned short)((!u.h || x < -30000 || x > 30000 || x != x) ? 0 : (int)u.h) };
        if (fwrite(row, 2, 5, stdout) != 5 || fwrite(&x, 8, 1, stdout) != 1) return 4;
    }
    return 0;
}
''')
    compilers = ([*CLANG, "-ffp-contract=off"], [*CC, "-O1"], [*CC, "-O0"])
    for index, cc in enumerate(compilers):
        for path in (provider, consumer):
            run(*cc, "-c", path, "-o", f"{path.stem}{index}.o")
    expected = None
    for a, b in ((0, 0), (1, 0), (0, 1), (1, 1), (2, 2)):
        run(*CLANG, f"halves{a}.o", f"halfmain{b}.o", "-o", "halves")
        data = subprocess.run(["./halves"], capture_output=True, check=True, timeout=60).stdout
        assert len(data) == 18 * 65537
        if expected is None:
            expected = data
        elif data != expected:
            pos = next(i for i, (x, y) in enumerate(zip(data, expected)) if x != y)
            start = pos - pos % 18
            raise AssertionError((a, b, start // 18 - 1, data[start:start+18].hex(), expected[start:start+18].hex()))
    # Optimizing Apple Clang builds can widen bare half varargs. An
    # explicit double gives one ABI at every optimization level.
    for index, cc in enumerate(([*CLANG, "-O2", "-ffp-contract=off"], CC)):
        for path in (provider, consumer):
            run(*cc, "-DEXPLICIT_DOUBLE", "-c", path, "-o", f"{path.stem}{index}.o")
    for a, b in ((0, 1), (1, 0)):
        run(*CLANG, f"halves{a}.o", f"halfmain{b}.o", "-o", "halves")
        data = subprocess.run(["./halves"], capture_output=True, check=True, timeout=60).stdout
        assert data == expected
    print("ok   all 65,536 binary16 patterns, literals, arithmetic, HFA and variadic ABI match Apple Clang")


def gnu_atomics():
    path = ROOT / "tests" / "gnu_atomics.c"
    tools = {"clang": CLANG, "plain": CC + ["-O0"], "optimized": CC + ["-O1"]}
    for tag, compiler in tools.items():
        run(*compiler, "-std=gnu99", "-c", path, "-o", tag + "-thread.o")
        run(*compiler, "-std=gnu99", "-DPROVIDE", "-c", path, "-o", tag + "-provider.o")
    reference = ""
    for caller in tools:
        for provider in tools:
            run(*CLANG, caller + "-thread.o", provider + "-provider.o", "-o", "gnu-atomics")
            output = run("./gnu-atomics").stdout
            assert len(output.split()) == 64
            if not reference:
                reference = output
            assert output == reference, (caller, provider, output, reference)
    print("ok   GNU integer and pointer atomics, 4 threads, fences, byte locks and 64 bitwise updates in nine mixed builds")


def atomic_integers():
    source("atom.h", r'''
#include <stdatomic.h>
#include <stdint.h>
struct Shared {
    unsigned marker;
    atomic_uint count;
    atomic_size_t other;
    atomic_int_least64_t total;
    _Atomic(unsigned long long) compare;
    atomic_flag lock;
    unsigned protected_sum;
};
void *work(void *);
int check(void);
''')
    provider = source("atom.c", r'''
#include "atom.h"
static volatile atomic_int index_value = ATOMIC_VAR_INIT(-1);
static int called;
static memory_order order(void) { ++called; return memory_order_relaxed; }
static int sum(int a, int b, int c, int d, int e, int f, int g, int h) {
    return a + b + c + d + e + f + g + h;
}
void *work(void *data) {
    struct Shared *s = data;
    for (int i = 0; i < 3000; ++i) {
        s->count++;
        atomic_fetch_add_explicit(&s->other, 2, memory_order_relaxed);
        s->total += 0x100000003LL;
        unsigned long long expected = atomic_load(&s->compare);
        while (!atomic_compare_exchange_weak_explicit(&s->compare, &expected, expected + 7,
                                                       memory_order_acq_rel, memory_order_acquire)) {}
        while (atomic_flag_test_and_set_explicit(&s->lock, memory_order_acquire)) {}
        s->protected_sum += 5;
        atomic_flag_clear_explicit(&s->lock, memory_order_release);
    }
    return 0;
}
int check(void) {
    _Atomic int n;
    atomic_init(&n, 3);
    if (!atomic_is_lock_free(&n) || atomic_load_explicit(&n, order()) != 3 || called != 1) return 1;
    if ((n = 8) != 8 || n++ != 8 || ++n != 10 || n-- != 10 || --n != 8) return 2;
    if ((n -= 2) != 6 || (n |= 9) != 15 || (n &= 7) != 7 || (n ^= 3) != 4) return 3;
    if (atomic_fetch_sub(&n, 1) != 4 || atomic_fetch_and(&n, 1) != 3 ||
        atomic_fetch_or(&n, 32) != 1 || atomic_fetch_xor(&n, 8) != 33 || n != 41) return 4;
    int e = 42;
    if (atomic_compare_exchange_strong(&n, &e, 99) || e != 41 || n != e) return 5;
    if (!atomic_compare_exchange_strong(&n, &e, -9) || n != -9 || e != 41) return 6;
    if (sum(1, 2, 3, 4, 5, 6, 7, atomic_exchange(&n, 11)) != 19 || n != 11) return 7;
    if (atomic_exchange_explicit(&index_value, -2, memory_order_relaxed) != -1) return 8;
    (void)atomic_fetch_add_explicit(&index_value, 2, order());
    if (called != 2 || index_value != 0) return 9;
    atomic_schar a = -127;
    atomic_ushort b = 65535;
    atomic_short c = -1250;
    signed char old = -1;
    if (atomic_compare_exchange_strong(&a, &old, 1) || old != -127) return 10;
    if (atomic_fetch_add(&a, 3) != -127 || a != -124 || ++b != 0 || b != 0) return 11;
    if (atomic_load(&c) != -1250 || atomic_exchange(&c, -4) != -1250 || c != -4) return 12;
    atomic_int list[2] = { 1, 10 };
    int pos = 0;
    if ((list[pos++] += 2) != 3 || pos != 1 || list[1] != 10) return 13;
    const atomic_int *p = &list[0];
    if (atomic_load(p) != 3) return 14;
    (void)*p;
    atomic_thread_fence(memory_order_seq_cst);
    atomic_signal_fence(memory_order_acquire);
    return 0;
}
''')
    consumer = source("threads.c", r'''
#include "atom.h"
#include <pthread.h>
int main(void) {
    int result = check();
    if (result) return result;
    struct Shared s = { 77, 0, 0, 0, 0, ATOMIC_FLAG_INIT, 0 };
    pthread_t threads[4];
    for (int i = 0; i < 4; ++i) if (pthread_create(&threads[i], 0, work, &s)) return 15;
    for (int i = 0; i < 4; ++i) if (pthread_join(threads[i], 0)) return 16;
    if (s.marker != 77 || s.count != 12000 || s.other != 24000) return 17;
    if (s.total != 12000 * 0x100000003LL || s.compare != 84000 || s.protected_sum != 60000) return 18;
    return 0;
}
''')
    compilers = ([*CLANG, "-std=c11"], [*CC, "-O1"], [*CC, "-O0"])
    for i, cc in enumerate(compilers):
        for path in (provider, consumer):
            run(*cc, "-c", path, "-o", f"{path.stem}{i}.o")
        if i:
            asm = run("otool", "-tv", f"atom{i}.o").stdout
            for inst in ("ldar", "stlr", "ldaxr", "stlxr", "clrex", "dmb"):
                assert re.search(rf"\b{inst}\b", asm), inst
    for a, b in ((0, 0), (0, 1), (1, 0), (1, 1), (2, 2)):
        run(*CLANG, f"atom{a}.o", f"threads{b}.o", "-o", "atomic")
        run("./atomic")
    print("ok   integer atomics, CAS retries, flags and four pthreads with mixed Clang objects")


def integer_formats():
    suffixes = [rank + str(bits) for rank in ("", "LEAST", "FAST") for bits in (8, 16, 32, 64)]
    names = [family + spec + suffix for family, specs in (("PRI", "diouxX"), ("SCN", "dioux"))
             for spec in specs for suffix in suffixes + ["MAX", "PTR"]]
    path = source("formats.c", r'''
#include <stdio.h>
#include <inttypes.h>
int main(void) {
    puts(''' + ' " " '.join(names) + r''');
    int64_t i = 0;
    uintptr_t ptr = 0;
    int16_t small = 0;
    if (sscanf("-9876543210 12345678abcd -114", "%" SCNd64 " %" SCNxPTR " %" SCNdFAST16,
               &i, &ptr, &small) != 3) return 1;
    imaxdiv_t d = imaxdiv(strtoimax("-17000000001", 0, 10), 5);
    printf("%" PRId64 " %" PRIxPTR " %" PRIdLEAST16 " %" PRIuMAX " %" PRIdMAX " %" PRIdMAX "\n",
           i, ptr, small, strtoumax("9000000000000", 0, 10), imaxabs(d.quot), d.rem);
    return 0;
}
''')
    results = []
    for cc in (CLANG, CC):
        run(*cc, path, "-o", "formats")
        results.append(run("./formats").stdout)
    assert results[0] == results[1], results
    assert results[1].endswith("-9876543210 12345678abcd -114 9000000000000 3400000000 -1\n")
    print(f"ok   {len(names)} Darwin integer formats, scanning, printing and intmax_t conversions")


def declaration_units():
    source("declarations.h", """typedef void (*Action)(void);
extern int global;
int sum(int,int);
""")
    empty = source("disabled.c", """#include "declarations.h"
#if ENABLE_MODULE
int global=3;
#endif
""")
    proto = source("onlyproto.c", "extern long elsewhere(int);")
    body = source("inherited.c", """#include "declarations.h"
static int first(int);
static int second(int);
extern int first(int x) { return x+1; }
int second(int x) { return x+2; }
int sum(int a,int b) { return first(a)+second(b); }
""")
    main = source("use-decls.c", """#include "declarations.h"
int first(int x) { return x+100; }
int second(int x) { return x+200; }
int main(void) { return sum(10,15)!=28 || first(5)!=105 || second(9)!=209; }
""")
    run(*CC, "--outdir", "decls", "-MMD", empty, proto, body)
    assert "declarations.h" in Path("decls/disabled.d").read_text()
    objects = sorted(Path("decls").glob("*.o"))
    assert len(objects) == 3
    for obj in objects:
        exports = run("xcrun", "nm", "-gjU", obj).stdout.splitlines()
        assert exports == (["_sum"] if obj.stem == "inherited" else []), exports
    run(*CLANG, main, *objects, "-o", "decl-mix")
    run("./decl-mix")
    print("ok   declaration-only objects, dependency output and inherited internal function linkage")


def plain_char():
    source("chars.h", """char echo(char);
int va(int,...);
int get(const char *);
""")
    lib = source("chars.c", r"""#include "chars.h"
#include <stdarg.h>
char echo(char c) { return c; }
int get(const char *s) { return *s; }
int va(int n, ...) {
    va_list ap;
    va_start(ap,n);
    int sum=0;
    for(int i=0;i<n;i++) sum+=va_arg(ap,int);
    va_end(ap);
    return sum;
}
""")
    main = source("plain.c", r"""#include "chars.h"
#include <limits.h>
#include <stdio.h>
#ifdef __CHAR_UNSIGNED__
#if __CHAR_UNSIGNED__ != 1 || '\377' != 255 || CHAR_MIN != 0 || CHAR_MAX != 255
#error unsigned
#endif
#else
#if '\xFF' != -1 || CHAR_MIN != -128 || CHAR_MAX != 127
#error signed
#endif
#endif
typedef char Byte;
struct Cell { char c; char field:6; signed char s; unsigned char u; };
static struct Cell x={255,63,255,255};
static int literal='\x80';
#define KIND(c) _Generic((c),char:1,signed char:2,unsigned char:3,default:0)
int main(void) {
    volatile Byte local=200;
    printf("%d %d %d %d %d %d %d %d %d %d\n",CHAR_MIN,CHAR_MAX,'\xFE',literal,x.c,x.field,
           x.s,x.u,(int)local,get("\xC0"));
    if (KIND(local)!=1 || KIND(x.s)!=2 || KIND(x.u)!=3 ||
        _Generic("test",char *:1,default:0)!=1 || get(__func__)!='m') return 2;
    for(int i=0;i<256;i++){
        char c=(char)i;
        printf("%d %d %d\n",echo(c),get(&c),va(3,x.c,local,c));
    }
    return 0;
}
""")
    for flags in (["-fsigned-char", "-funsigned-char"], ["-funsigned-char", "-fsigned-char"]):
        run(*CLANG, *flags, lib, main, "-o", "plain-native")
        expected = run("./plain-native").stdout
        for cc in (CLANG, CC):
            for unit in (lib, main):
                run(*cc, *flags, "-c", unit, "-o", ("c-" if cc == CLANG else "m-") + unit.stem + ".o")
        for caller, library in (("c", "m"), ("m", "c"), ("m", "m")):
            run(*CLANG, f"{caller}-plain.o", f"{library}-chars.o", "-o", "char-mix")
            assert run("./char-mix").stdout == expected
    print("ok   plain char identity, literals, limits, preprocessor signedness and all 256 byte calls")


def bit_queries():
    unit = source("bit-queries.c", r"""#include <stdio.h>
#include <stdint.h>
#define Q(S,N,Z) __builtin_ffs##S(N),__builtin_clz##S(Z),__builtin_ctz##S(Z), \
                 __builtin_clrsb##S(N),__builtin_popcount##S(N),__builtin_parity##S(N)
#define ROW(N) Q(,N,(unsigned)(N)?(N):1),Q(l,N,(N)?(N):1),Q(ll,N,(N)?(N):1)
enum { COUNT=__builtin_popcountll(0xff03ULL), TOP=__builtin_ffsll(1ULL<<63) };
static int table[][18]={{ROW(0)},{ROW(-1)},{ROW(1ULL<<63)},{ROW(0xa01100000830f011ULL)}};
static void show(uint64_t n) {
    printf("%d %d %d %d %d %d %d %d %d %d %d %d %d %d %d %d %d %d\n",ROW(n));
}
int main(void) {
    printf("%d %d\n",COUNT,TOP);
    for(int i=0;i<4;i++) for(int j=0;j<18;j++) printf("%d\n",table[i][j]);
    for(int i=0;i<64;i++) {
        uint64_t p=1ULL<<i;
        show(p); show(p-1); show(~p); show(0-p);
    }
    uint64_t n=381291;
    for(int i=0;i<2048;i++) {
        n=n*6364136223846793005ULL+1;
        show(n);
    }
    int x=-2;
    if (__builtin_ffsll(x++)!=2 || x!=-1 || __builtin_clrsbl(x)!=63) return 1;
    return 0;
}
""")
    run(*CLANG, unit, "-o", "bit-clang")
    expected = run("./bit-clang").stdout
    for opt in ("-O0", "-O1"):
        run(*CC, opt, unit, "-o", "bit-mc")
        assert run("./bit-mc").stdout == expected
    print("ok   18 integer bit queries, constant initializers and 2,304 runtime inputs agree with Clang")


def checked_arithmetic():
    import struct

    # Check all three operations against Python's unbounded integers.
    types = INTEGER_TYPES[2:]
    mask = (1 << 64) - 1
    rows = [(0, 0), (0, -1), (-1, 0), (1, -1), (-1, -1), (-1, 2), (3, 7), (-5, 7)]
    for width in (8, 16, 32, 64):
        half = 1 << (width - 1)
        rows.extend([(half-1, 1), (-half, 1), (-half, -1), (half, half), (half, half-1),
                     (0, half), (half-1, 2), (1, 2*half-1), (half, 2*half-1), (half+1, -2)])
    rng = random.Random(57129)
    rows.extend((rng.getrandbits(64), rng.getrandbits(64)) for _ in range(32))

    def as_type(x, i):
        width = (8, 16, 32, 64, 64)[i // 2]
        sign = 0 if i % 2 else 1 << (width - 1)
        return ((x & ((1 << width) - 1)) ^ sign) - sign

    code = [r"""#include <stdint.h>
#include <stdio.h>
static uint64_t args[][2]={"""]
    code.extend(f"{{{x&mask}ULL,{y&mask}ULL}}," for x, y in rows)
    code.append(r"""};
static uint64_t out[60];
#define CHECK(T,F) { T v; out[k++]=__builtin_##F##_overflow(a,b,&v); out[k++]=v; }
""")
    main = ["int main(void) {"]
    expected = bytearray()
    for i, first in enumerate(types):
        for j, second in enumerate(types):
            code.append(f"static void f{i}{j}({first} a,{second} b) {{ int k=0;")
            for dest in types:
                code.append(f"CHECK({dest},add) CHECK({dest},sub) CHECK({dest},mul)")
            code.append("}")
            main.append(f"for(int n=0;n<{len(rows)};n++) {{ f{i}{j}(args[n][0],args[n][1]); "
                        "if(fwrite(out,sizeof(out),1,stdout)!=1) return 1; }")
            for x, y in rows:
                a, b = as_type(x, i), as_type(y, j)
                for dest in range(len(types)):
                    for exact in (a + b, a - b, a * b):
                        result = as_type(exact, dest)
                        expected.extend(struct.pack("<QQ", int(result != exact), result & mask))
    main.append("return 0; }")
    unit = source("checked.c", "\n".join(code + main))
    for compiler in (CLANG, [*CC, "-O0"], CC):
        run(*compiler, unit, "-o", "checked", timeout=180)
        got = subprocess.check_output(["./checked"], timeout=60)
        if got != expected:
            offset = next((i for i, (a, b) in enumerate(zip(got, expected)) if a != b), len(got))
            pair, row = divmod(offset // 16 // 30, len(rows))
            dest, op = divmod(offset // 16 % 30, 3)
            raise AssertionError((compiler, "wrong result", divmod(pair, 10), row, dest, op))
    fixed = []
    for n, typ in enumerate(types[4:]):
        prefix = "u" if n % 2 else "s"
        suffix = "l" * (n // 2)
        for op in ("add", "sub", "mul"):
            fixed.append(f"{{ {typ} a=x,b=y,v,w; int ov=__builtin_{prefix}{op}{suffix}_overflow(a,b,&v); "
                         f"if(ov!=__builtin_{op}_overflow(a,b,&w) || v!=w) return 9; }}")
    unit = source("checked-typed.c", r"""#include <limits.h>
int sink(int a,int b,int c,int d,int e,int f,int g,int h,int i) {
    return a+b+c+d+e+f+g+h+i;
}
static int test(long x, long y) {
    int a=INT_MAX, b=2, count=0;
    volatile int v[2]={13,17};
    if (!__builtin_add_overflow(a,b++,&v[count++])) return 1;
    if (count!=1 || v[0]!=INT_MIN+1 || v[1]!=17 || b!=3 || a!=INT_MAX) return 2;
    unsigned char data[3]={9,0,4};
    if (sink(1,2,3,4,5,6,7,8,__builtin_mul_overflow(x,y,&data[1]))!=37) return 3;
    if (data[0]!=9 || data[2]!=4 || data[1]!=(unsigned char)((unsigned long)x*y)) return 4;
    if (!__builtin_add_overflow(a,1,&a) || a!=INT_MIN) return 5;
    if (sizeof(__builtin_add_overflow(x++,y,&a))!=1 || a!=INT_MIN) return 6;
""" + "\n".join(fixed) + """
    return 0;
}
int main(void) {return test(LONG_MIN,-1) || test(LONG_MAX,3) || test(-97,73);}
""")
    for compiler in (CLANG, [*CC, "-O0"], CC):
        run(*compiler, unit, "-o", "typed")
        run("./typed")
    print("ok   240,000 checked operations against Python and Clang, 18 typed forms and single evaluation")


def integers():
    header = r"""
        #if (1U << 63) != 0x8000000000000000ULL || 0xffffffff == -1 || ~0U != 18446744073709551615U
        #error preprocessor widths
        #endif
        #if (0xffffffffffffffffULL / 3) != 0x5555555555555555 || (0 && (1 << 64))
        #error preprocessor arithmetic
        #endif
        typedef long unsigned long Word;
        typedef short unsigned int Half;
        typedef struct {
            unsigned char byte;
            signed char delta;
            Half half;
            short offset;
            unsigned count;
            unsigned long mask;
            long long total;
        } Counters;
        extern Counters counters;
        extern Word high;
        extern const Word values[];
        extern Half *selected;
        extern unsigned char label[];
        unsigned char byteResult(Word);
        signed char deltaResult(int);
        Half halfResult(long);
        short offsetResult(unsigned);
        long long signedResult(int);
        unsigned long countResult(unsigned);
        int update(Counters *, Word);
        int fromMetal(void);
    """
    signature = """(unsigned char a, short b, unsigned c, long d, long long e, Half f,
                    int g, Word h, signed char i, unsigned char j, Half k, short l,
                    unsigned m, unsigned long n, long long o, unsigned short p)"""
    args = """(255, -32000, 4294967295u, -4294967297L, 1LL << 56, 65535, -2, ~0ull,
               -128, 254, 65534, -29999, 1U << 31, 0x123456789abcdef0ul, -1LL, 44444)"""
    validate = """{
        return a == 255 && b == -32000 && c == 4294967295u && d == -4294967297L &&
               e == 1LL << 56 && f == 65535 && g == -2 && h == ~0ull && i == -128 &&
               j == 254 && k == 65534 && l == -29999 && m == 1U << 31 &&
               n == 0x123456789abcdef0ul && o == -1LL && p == 44444;
    }"""
    header += f"int receiveMetal{signature}; int receiveClang{signature};"
    source("integers.h", header)
    unit = source("integers.c", r"""
        #include "integers.h"
        Counters counters = {0xff, -128, 65535U, -30000, ~0U, 1ul << 63, -4294967297ll};
        Word high = 0x100000000;
        const Word values[] = {
            (unsigned char)-1, (short)0xffff, (Half)-2, 0xffffffff + 1, -1L < 1U,
            18446744073709551615uLL / 7U, ~0Lu % 11, 01777777777777777777777ULL,
            (unsigned)-1, (long)-2147483648, ((long long)-1) >> 35, 1ULL << 63,
            0x8765432101234567lu, -1 < 1u, (unsigned int)0xffffffffULL >> 31,
            (unsigned short)0xffff + (signed char)0xff,
            sizeof(2147483648), sizeof(0xffffffff), sizeof 0x100000000U
        };
        static Half halves[] = {0xffff, 0x8000, 0x1234};
        Half *selected = &halves[(unsigned char)257] + 1ULL;
        unsigned char label[] = "\xff" "abc";
        unsigned char byteResult(Word x) { return x; }
        signed char deltaResult(int x) { return x; }
        Half halfResult(long x) { return x; }
        short offsetResult(unsigned x) { return x; }
        long long signedResult(int x) { return x; }
        unsigned long countResult(unsigned x) { return x; }
        int update(Counters *p, Word x) {
            static Word top = (Word)1 << 63;
            int short const *offset = &p->offset;
            unsigned char bytes[] = "\xfeZ";
            short local = x;
            short *alias = &local;
            Half *null = 0UL;
            if (null != 0U || sizeof(Counters) != 32 || sizeof(1L) != 8) return 1;
            if (sizeof(2147483648) != 8 || sizeof(0xffffffff) != 4 || sizeof(1U << 2L) != 4) return 2;
            if (sizeof((Half)x) != 2 || sizeof(+local) != 4 || sizeof(1 + 1ll) != 8) return 3;
            if (0xffffffff != -1 || !(1U > -1L) || -1LL < 1UL || (1ULL << 63) != top) return 4;
            if (local != -2 || ++*alias != -1 || local != -1 || bytes[0] != 254) return 5;
            if (p->byte++ != 255 || ++p->half != 0 || *offset != -30000) return 6;
            p->delta += 129;
            p->offset -= 5;
            p->count += 1U;
            p->mask /= 3;
            p->total *= -2;
            if (&halves[0] - selected != -2L || *(selected - 1u) != 32768) return 7;
            if (*(2U + halves) != 4660 || --*selected != 4659) return 8;
            return 0;
        }
    """ + f"int receiveMetal{signature}{validate} int fromMetal(void){{return receiveClang{args};}}")
    harness = source("check-integers.c", r"""
        #include <assert.h>
        #include "integers.h"
        int main(void) {
            const Word want[] = {255, -1, 65534, 0, 1, ~0ull / 7, ~0ull % 11, ~0ull, ~0u,
                                 -2147483648LL, -1, 1ULL << 63, 0x8765432101234567ull, 0, 1, 65534,
                                 8, 4, 8};
            for (int i = 0; i < sizeof want / sizeof *want; ++i) assert(values[i] == want[i]);
            assert(high == 4294967296ULL && *selected == 0x1234 && label[0] == 255 && label[1] == 'a');
            assert(byteResult(-2) == 254 && deltaResult(128) == -128);
            assert(halfResult(-1) == 65535 && offsetResult(0x8001) == -32767);
            assert(signedResult(-1) == -1LL && countResult(~0u) == 4294967295L);
            assert(update(&counters, ~1ull) == 0 && *selected == 4659);
            assert(!counters.byte && counters.delta == 1 && !counters.half && counters.offset == -30005);
            assert(!counters.count && counters.mask == (1UL << 63) / 3 && counters.total == 8589934594LL);
    """ + f"assert(receiveMetal{args}); assert(fromMetal()); return 0; }} int receiveClang{signature}{validate}")
    run(*CC, "-c", unit)
    for opt in ("-O0", "-O2"):
        run(*CLANG, opt, harness, "integers.o", "-o", "integers")
        run("./integers")
    print("ok   integer literals, #if, static data, casts, pointer strides and 16-argument Clang calls")


def booleans():
    source("flags.h", r"""
#include <stdbool.h>
#include <stdbool.h>
#if !defined(bool) || !true || false || __bool_true_false_are_defined != 1
#error boolean macros
#endif
typedef _Bool Flag;
typedef struct { unsigned char tag; bool ready, mask[3]; short count; Flag last; } Flags;
extern const bool folded[10];
extern Flags shared;
Flag truth(unsigned long long x);
bool present(const int *p);
Flags change(Flags v);
int updates(void);
#define ARGS bool a, bool b, int c, bool d, bool e, unsigned f, bool g, bool h, \
             bool i, bool j, short k, bool l, int m, bool n, bool o, long p
bool packed(ARGS);
""")
    # Symbol ID zero with offset zero is a non-null address. Conversion
    # must not leave an import or a string relocation in the boolean data.
    provider = source("flags.c", r"""
extern int absent;
#include "flags.h"
const bool folded[] = {0, 256, -2, 1ULL << 60, &absent, (_Bool)&absent,
    (bool)(0 ? &absent : 0), "folded address", (int)(1ULL << 40), (_Bool)(1ULL << 40)};
Flags shared = {0x89, 256, {0, -128, 1ULL << 40}, -123, &absent};
enum { OFF = (_Bool)0, ON = (bool)256, WIDTH = sizeof(Flag), SUM = sizeof(+(_Bool)1) };
int sizes[ON + (_Bool)-4];
Flag truth(unsigned long long x) { return x; }
bool present(const int *p) { return p; }
Flags change(Flags v) {
    v.ready = !v.ready;
    v.mask[1] ^= 3;
    --v.last;
    return v;
}
bool packed(ARGS) {
    if (a != 1 || b != 0 || c != -12 || d != 1 || e != 0 || f != 31 || g != 1 || h != 0) return false;
    if (i != 1 || j != 0 || k != -222 || l != 1 || m != 17 || n != 0 || o != 1 || p != -9876L) return false;
    return 256;
}
int updates(void) {
    static bool persistent = &absent, other = (bool)(1ULL << 35);
    if (OFF || ON != 1 || WIDTH != 1 || SUM != 4 || sizeof sizes != 8 || !persistent || !other) return 1;
    bool x = false, y = true;
    if (x++ || !x || !x++ || !x || --x || x || !--x || !x) return 2;
    if (!y-- || y || y-- || !y || !++y) return 3;
    if (x + y != 2 || ~x != -2 || sizeof(x ? x : y) != 4 || sizeof(x++) != 1) return 4;
    int n = 2, result = x = y = n << 8;
    if (result != 1 || x != 1 || y != 1 || (x += y) != 1 || (x -= y) != 0) return 5;
    Flag v[] = {true, false, 256, 0}, *q = v + 1;
    if ((*q++ = 1ULL << 40) != 1 || q - v != 2 || !v[1]) return 6;
    if (!(*q)-- || *q || !--*q || !++*q || !v[1] || v[3]) return 7;
    if (sizeof v != 4 || (v[0] <<= 7) != 1 || (v[2] >>= 1) != 0) return 8;
    int *p = &n;
    bool ptr = p, array = v;
    if (!ptr || !array || !(_Bool)p || (_Bool)(p = 0) || (x = p)) return 9;
    if ((bool)(int)(1ULL << 40) || !(bool)(1ULL << 40) || !(bool)-256) return 10;
    if (sizeof((_Bool)1) != 1 || sizeof((_Bool)0 + 1) != 4 || sizeof((_Bool)1 == 1) != 4) return 11;
    switch (y) { case true: return 0; default: return 12; }
}
""")
    caller = source("use_flags.c", r"""
#include "flags.h"
int main(void) {
    int expected[] = {0,1,1,1,1,1,0,1,0,1};
    for (int i = 0; i < 10; ++i) if (folded[i] != expected[i]) return 13;
    if (sizeof(_Bool) != 1 || sizeof(true) != 4 || sizeof(Flags) != 10) return 14;
    if (shared.tag != 0x89 || !shared.ready || shared.mask[0] || !shared.mask[1] ||
        !shared.mask[2] || shared.count != -123 || !shared.last) return 15;
    Flags out = change(shared);
    if (out.ready || out.last || !out.mask[1] || out.count != -123 || !shared.ready) return 16;
    if (truth(0) || truth(256) != 1 || truth(1ULL << 63) != 1 || present(0) || !present(expected)) return 17;
    if (packed(256, 0, -12, expected, false, 31, -3, 0,
               1ULL << 55, false, -222, &shared, 17, 0, -256, -9876L) != 1) return 18;
    return updates();
}
""")
    run(*CC, "--repeat", "2", "-c", provider, caller)
    assert "_absent" not in run("nm", "flags.o").stdout
    assert b"folded address" not in Path("flags.o").read_bytes()
    for a in ("flags.o", provider):
        for b in ("use_flags.o", caller):
            run(*CLANG, "-O2", a, b, "-o", "flags")
            run("./flags")
    print("ok   _Bool conversions, updates, static data, struct layout and 16-argument calls with Clang")


def boolean_headers():
    # A project-supplied header wins over the fallback and remains subject
    # to the same input/output alias checks as any other physical header.
    Path("custom_bool").mkdir()
    override = source("custom_bool/stdbool.h", "#define bool int\n#define true 42\n")
    unit = source("bool_override.c", "#include <stdbool.h>\nbool value = true;\n")
    assert run(*CC, "-E", unit).stdout.split() == ["_Bool", "value", "=", "1", ";"]
    assert run(*CC, "-E", "-Icustom_bool", unit).stdout.split() == ["int", "value", "=", "42", ";"]
    assert "overwrite input" in run(*CC, "-E", "-Icustom_bool", unit, "-o", override, fails=True).stderr
    # bool, true and false remain available as identifiers in a sibling
    # translation unit that has not included the header.
    plain = source("no_bool_header.c", "int bool(int true,int false){return true-false;}")
    run(*CC, "-c", "--repeat", "2", unit, plain)
    print("ok   stdbool.h fallback, user include precedence and per-file macro scope")


def boolean_boundaries():
    # Every start offset of the keyword, including each split across chunks.
    code = ""
    for n in range(128):
        code += " " * ((n - len(code)) % 128)
        code += f"_Bool test{n}(unsigned long x){{return x;}}\n"
    direct = source("bool_align.c", code)
    alias = source("bool_alias.c", "typedef _Bool Flag;\n" + code.replace("_Bool", "Flag"))
    run(*CC, "-c", direct, alias)
    assert Path("bool_align.o").read_bytes() == Path("bool_alias.o").read_bytes()
    print("ok   _Bool at all 128 chunk offsets matches typedef object bytes")


def integer_pairs():
    # Exercise every ordered pair. Division by +/-3 avoids zero and MIN/-1.
    # The last two operations force unsigned wrapping before conversion to Word.
    exprs = ["a / b", "a % b", "a ^ b", "a < b", "a >= b", "a == b", "a >> 3ULL",
             "1 ? a : b", "0 ? a : b", "(a < b ? a : b) >> 1",
             "a / 4 + b / 4", "(Word)a - 1U - b", "(unsigned)a * (unsigned)b"]
    header = "typedef unsigned long long Word;\n"
    functions, checks, constants = [], [], []
    for left in INTEGER_TYPES:
        for right in INTEGER_TYPES:
            name = f"pair{len(functions)}"
            signature = f"void {name}({left} a, {right} b, Word *out)"
            body = "".join(f"out[{j}] = {expr};" for j, expr in enumerate(exprs))
            functions.append(signature + "{" + body + "}\n")
            # The final input with divisor -3 also runs through the static evaluator.
            values = {"a": f"(({left})0xfedcba9876543210ULL)", "b": f"(({right})-3)"}
            folded = [re.sub(r"\b[ab]\b", lambda m: values[m[0]], expr) for expr in exprs]
            constants.append(f"const Word {name}_data[] = {{" + ",".join(folded) + "};\n")
            oracle = "".join(f"assert(out[{j}] == (Word)({expr}));" for j, expr in enumerate(exprs))
            checks.append(signature + ";\n{" + f"{left} a = inputs[i]; {right} b = divisor; "
                          + f"{name}(a, b, out);" + oracle + f"""
                          if (inputs[i] == 0xfedcba9876543210ULL && divisor == -3) {{
                              extern const Word {name}_data[];
                              for (int j = 0; j < {len(exprs)}; ++j) assert(out[j] == {name}_data[j]);
                          }}
                          }}
                          """)
    run(*CC, "-c", source("pairs.c", header + "".join(functions + constants)))
    inputs = [0, 1, 3, -3, 127, 128, 255, 32767, 32768, 65535, 2**31 - 1, 2**31, 2**32 - 1,
              2**32, 2**63 - 1, 2**63, 2**64 - 1, 0xFEDCBA9876543210]
    literals = ",".join(f"{x}ULL" for x in inputs)
    harness = source("pair-check.c", "#include <assert.h>\n" + header + f"""
        int main(void) {{
            Word inputs[] = {{{literals}}}, out[{len(exprs)}];
            for (int i = 0; i < {len(inputs)}; ++i)
                for (int divisor = -3; divisor <= 3; divisor += 6) {{
                    {"".join(checks)}
                }}
            return 0;
        }}
    """)
    run(*CLANG, harness, "pairs.o", "-o", "pair-check")
    run("./pair-check")
    total = len(functions) * len(inputs) * 2 * len(exprs)
    print(f"ok   {total:,} runtime and {len(constants)*len(exprs):,} static results "
          f"across {len(functions)} ordered integer type pairs match Clang")


def shift_assignments():
    # Use a wide unsigned count even when shifting a negative signed int.
    # Limit signed left shifts to nonnegative, representable results.
    header = "typedef unsigned long long Word;\n"
    functions, checks = [], []
    total = 0
    for j, t in enumerate(INTEGER_TYPES):
        width = 64 if "long" in t else 32
        wrap = t in ("unsigned", "unsigned long", "unsigned long long")
        initial = "x" if wrap else "x & 63"
        amount = "n" if wrap else f"n % {width - 6}"
        signature = f"void shift{j}({t} x, Word n, Word *out)"
        functions.append(signature + f"""{{
            {t} y = {initial};
            x >>= n;
            y <<= {amount};
            out[0] = x;
            out[1] = y;
        }}
        """)
        checks.append(signature + f""";
            for (Word n = 0; n < {width}; ++n) {{
                {t} x = inputs[i];
                {t} y = {initial};
                shift{j}(x, n, out);
                assert(out[0] == (Word)({t})(x >> n));
                assert(out[1] == (Word)({t})(y << ({amount})));
            }}
        """)
        total += 2 * width
    destinations = r"""
#define APPLY(x, op, count) do { (x) op (count); } while (0)
#define SHR >>=
typedef struct { unsigned char tag; short delta; Word bits; } Item;
static int locations;
static int counts;
static Item *select_item(Item *p) { ++locations; return p; }
static unsigned count(unsigned n) { ++counts; return n; }
static Word mask = 1;
int destinations(void) {
    Item items[] = {{0x81, -30001, 3}, {0x11, -1, 7}};
    int i = 0;
    items[i++].bits <<= count(1 + 32);
    if (i != 1 || counts != 1 || items[0].bits != (3ULL << 33) || items[1].bits != 7) return 1;
    select_item(items)->delta >>= count(3);
    if (locations != 1 || counts != 2 || items[0].delta != -3751) return 2;
    APPLY(select_item(items)->tag, <<=, count(2));
    if (locations != 2 || counts != 3 || items[0].tag != 4) return 3;
    Word *p = &items[0].bits;
    *p SHR 32UL;
    if (*p != 6) return 4;
    unsigned a[] = {0x80000000u, 3};
    unsigned *q = a;
    *q++ >>= 31;
    if (q != a + 1 || a[0] != 1 || a[1] != 3) return 5;
    int loops = 0;
    for (mask <<= 63; mask && loops < 65; mask >>= 1) ++loops;
    if (loops != 64 || mask != 0) return 6;
    int x = 5;
    x <<\
= 1 + 2;
    x >>= i == 1 ? 1 : 3;
    return x != 20;
}
"""
    unit = source("shifts.c", header + "".join(functions) + destinations)
    inputs = [0, 1, 3, 63, 127, 128, 255, 32767, 32768, 65535, 1 << 31, 1 << 32,
              1 << 63, 2**64 - 1, 0xFEDCBA9876543210]
    literals = ",".join(f"{x}ULL" for x in inputs)
    harness = source("check_shifts.c", "#include <assert.h>\n" + header + f"""
        int destinations(void);
        int main(void) {{
            Word inputs[] = {{{literals}}}, out[2];
            for (int i = 0; i < {len(inputs)}; ++i) {{
                {"".join(checks)}
            }}
            return destinations();
        }}
    """)
    run(*CC, "--repeat", "2", "-c", unit)
    for obj in ("shifts.o", unit):
        run(*CLANG, "-O2", harness, obj, "-o", "check_shifts")
        run("./check_shifts")
    print(f"ok   {total * len(inputs):,} compound shifts match Clang, including single evaluation of destinations")


def shift_boundaries():
    # Each operator begins at every possible offset, including both ways
    # to split a three-byte token. Simple locals have identical expanded IR.
    compound, expanded = "", ""
    for j in range(128):
        prefix = f"unsigned long bits{j}(unsigned long x){{x"
        compound += prefix
        compound += " " * ((j - len(compound)) % 128)
        compound += f"<<={j % 64};x"
        compound += " " * ((127 - j - len(compound)) % 128)
        compound += f">>={j % 31};return x;}}\n"
        expanded += prefix + f"=x<<{j % 64};x=x>>{j % 31};return x;}}\n"
    run(*CC, "-c", source("shift_ops.c", compound), source("shift_plain.c", expanded))
    assert Path("shift_ops.o").read_bytes() == Path("shift_plain.o").read_bytes()
    print("ok   both shift assignments at all 128 chunk offsets match expanded object bytes")


def conditionals():
    unit = source("choose.c", r"""
#define PICK(c, a, b) ((c) ? (a) : (b))
#if !PICK(1, 1, 3 / 0) || (0 ? 1 << 64 : 1 ? 17 : 9) != 17
#error selection
#endif
#if (1 ? -1 : 1U) < 0 || (1 ? 0 ? 4 : 3 : 2) != 3 || (1 || 0 ? 0 : 1)
#error conversion or precedence
#endif
typedef unsigned long long Word;
typedef struct { int x; int y; } Point;
typedef struct { Word a; Word b; Point p; } Large;
extern int absent;
extern int external;
int data[] = {11, 22, 33, 44};
const int *links[] = {
    1 ? &external : &absent, 0 ? &absent : 0, (0 ? data : data + 1) + 1,
    1 ? &data[0 ? 3 : 1] : &data[1/0], 0 ? &data[2] : &data[3]
};
const char *word = 0 ? "unselected literal" : "choose" + 2;
Word folded[] = {0 ? 1/0 : 99, 1 ? -1 : 1U, 0 ? 1U : -1L, 1 ? 7 : 1 << 32,
                 1 || 0 ? 8 : 9, 0 ? 1 : 1 ? 3 : 4, 1 ? 0 ? 5 : 6 : 7,
                 sizeof(1 ? 1 : 2L), sizeof(0 ? (short)2 : 1/0)};
static int trace;
static int tap(int x) { trace = trace * 10 + x; return x; }
static void mark(int x) { tap(x); }
static Word sum9(int a,int b,int c,int d,int e,int f,int g,Word h,Word i) {
    return a+b+c+d+e+f+g+h+i;
}
Word spill(int c, unsigned x, int y) {
    return sum9(1,2,3,4,5,6,7, c ? x : 0x123456789abcdef0ULL, c ? -9L : y);
}
static Large build(int x) {
    Large v = {x, 9, {tap(x), 4}};
    return v;
}
Large selectLarge(int c, Large a, Large b) { return c ? a : b; }
const int *choosePointer(int c, int *a, const int *b) { return c ? a : b; }
int *nullable(int *p) { return p ? p : 0UL; }
int unevaluated(int);
int exercise(int c) {
    static int *ref = 0 ? &absent : data + (1 ? 1 : 0);
    int x = 0;
    int y = 0;
    int *p = c ? &x : &y;
    trace = 0;
    int value = tap(c + 1) == 2 ? tap(3) : tap(4);
    if (trace != (c ? 23 : 14) || value != (c ? 3 : 4)) return 1;
    c ? mark(5) : mark(6);
    if (trace != (c ? 235 : 146)) return 2;
    *(c ? &x : &y) += c ? 100 : 200;
    if (x != (c ? 100 : 0) || y != (c ? 0 : 200) || *p != x + y) return 3;
    if ((c ? *p : 8) != (c ? 100 : 8) || *ref != 22) return 4;
    if ((c ? 1 : 0 ? 2 : 3) != (c ? 1 : 3)) return 5;
    if ((c ? c ? 4 : 5 : 6) != (c ? 4 : 6)) return 6;
    if ((c && tap(7) ? 1 : 0) != c || trace != (c ? 2357 : 146)) return 7;
    if ((c ? 0 || 2 : 1 && 0) != c) return 8;
    if (sizeof(c ? (short)1 : (unsigned char)2) != 4 || sizeof(c ? x : 2L) != 8) return 9;
    if (sizeof(c ? data : data) != sizeof(int *) || sizeof(c ? unevaluated(x) : y++) != 4) return 10;
    if (y != (c ? 0 : 200) || ((1ULL << 48) ? 4 : 3) != 4) return 11;
    trace = 0;
    Large chosen = c ? build(1) : build(2);
    if (trace != (c ? 1 : 2) || chosen.a != trace || chosen.p.x != trace) return 12;
    if ((c ? build(3) : chosen).p.y != 4 || trace != (c ? 13 : 2)) return 13;
    Point point = c ? chosen.p : build(4).p;
    if (point.x != (c ? 1 : 4) || trace != (c ? 13 : 24)) return 14;
    if ((c ? "true" : "false")[0] != (c ? 't' : 'f')) return 15;
    trace = 0;
    if (tap(c ? mark(1), 2 : 3) != (c ? 2 : 3) || trace != (c ? 12 : 3)) return 16;
    if (c ? 0 : (c && tap(8))) return 17;
    return 0;
}
""")
    harness = source("check-choose.c", r"""
#include <assert.h>
#include <string.h>
typedef unsigned long long Word;
typedef struct { int x; int y; } Point;
typedef struct { Word a; Word b; Point p; } Large;
int external = 7;
extern int data[];
extern const int *links[];
extern const char *word;
extern Word folded[];
int exercise(int);
Word spill(int, unsigned, int);
Large selectLarge(int, Large, Large);
const int *choosePointer(int, int *, const int *);
int *nullable(int *);
int main(void) {
    Word expected[] = {99, 4294967295U, ~0ULL, 7, 8, 3, 6, 8, 4};
    assert(!memcmp(folded, expected, sizeof expected) && !strcmp(word, "oose"));
    assert(links[0] == &external && !links[1] && links[2] == data + 2);
    assert(links[3] == data + 1 && links[4] == data + 3);
    assert(!nullable(0) && nullable(data) == data);
    Large a = {1, 2, {3, 4}}, b = {5, 6, {7, 8}};
    for (int c = 0; c < 2; ++c) {
        assert(exercise(c) == 0);
        assert(choosePointer(c, data, data + 1) == (c ? data : data + 1));
        assert(spill(c, ~0U, -3) == 28ULL + (c ? ~0U : 0x123456789abcdef0ULL) + (c ? -9L : -3));
        Large r = selectLarge(c, a, b);
        assert(!memcmp(&r, c ? &a : &b, sizeof r));
    }
}
""")
    run(*CC, "--repeat", "2", "-c", unit)
    symbols = run("nm", "choose.o").stdout
    assert "_external" in symbols and "_absent" not in symbols and "_unevaluated" not in symbols
    assert b"unselected literal" not in Path("choose.o").read_bytes()
    for obj in ("choose.o", unit):
        run(*CLANG, "-O2", harness, obj, "-o", "choose")
        run("./choose")
    print("ok   conditional evaluation, nested branches, spills, Clang calls and static relocations")


def volatile_accesses():
    run(*CC, ROOT / "examples/ports.c", "-o", "ports")
    assert run("./ports").stdout == "OK\n"

    # Each leaf has exactly one access path. Compare ordered access widths,
    # allowing registers and sign extension to differ between compilers.
    functions, expected = [], {}

    def leaf(name, params, body, accesses):
        functions.append(f"void {name}({params}) {{ {body} }}")
        expected[name] = accesses

    for index, t in enumerate(INTEGER_TYPES):
        width = (1, 1, 1, 1, 2, 2, 4, 4, 8, 8, 8, 8)[index]
        r, w = f"r{width}", f"w{width}"
        address = f"volatile {t} *p"
        leaf(f"read{index}", address, "*p; (void)*p; (void)(*p, *p);", r * 4)
        leaf(f"skip{index}", address, "(void)&*p; (void)sizeof *p; (void)sizeof ++*p;", "")
        leaf(f"write{index}", address, "(void)(*p = 1); *p = 0;", w * 2)
        leaf(f"change{index}", address, "(*p)++; --*p; (void)(*p += 1);", (r + w) * 3)
        leaf(f"compound{index}", address,
             "*p -= 1; *p *= 2; *p /= 3; *p %= 5; *p <<= 1; *p >>= 1; *p &= 3; *p ^= 7; *p |= 5;",
             (r + w) * 9)
        leaf(f"local{index}", "void", f"volatile {t} x = 1; (void)x; x++;", w + r * 2 + w)
        leaf(f"param{index}", f"{t} volatile x", "(void)x; --x;", w + r * 2 + w)

    leaf("cast", "int *p", "(void)*(const volatile int *)p;", "r4")
    leaf("cursor", "int *volatile *p", "(void)&**p; ++*p; (*p)--;", "r8r8w8r8w8")
    leaf("both", "volatile int *volatile *p", "(void)**p; (**p)++;", "r8r4r8r4w4")
    leaf("advance", "volatile int *volatile p", "(void)*p++;", "w8r8w8r4")
    leaf("indexed", "volatile int *p, int i", "(void)(p[i++] += 2);", "r4w4")
    leaf("members", "volatile struct Sample *p", "(void)p->byte; ++p->count; (void)p->links[0];", "r1r2w2r8")
    leaf("field", "struct Sample *p", "(void)p->flag; (void)p->byte;", "r4")
    leaf("alias", "const volatile Word *p", "(void)*p; (void)&p[0];", "r8")
    leaf("qualified", "volatile int p[static const volatile restrict 2]", "(void)p; (void)*p;", "w8r8r8r4")
    leaf("element", "volatile unsigned short p[const restrict 2]", "++p[1];", "r2w2")
    leaf("direct", "void", "volatile int x; x = 0; (void)&x; ++x;", "w4r4w4")
    leaf("indirect", "volatile int *restrict p", "(void)(*p = (*p, 42)); (void)(*p -= 1);", "r4w4r4w4")
    unit = source("access.c", "struct Sample {char byte; short count; volatile int flag; int *links[2];};\n"
                  "typedef unsigned long Word;\n" + "\n".join(functions))
    run(*CC, "-c", unit)
    run(*CLANG, "-O2", "-c", unit, "-o", "access_clang.o")
    for obj in ("access.o", "access_clang.o"):
        found = {}
        for line in run("otool", "-tv", obj).stdout.splitlines():
            label = re.fullmatch(r"_(\w+):", line)
            if label:
                name = label[1]
                found[name] = ""
            elif "[" in line:
                op = re.search(r"\b(ld|st)u?r(s?[bhw]?)\s+([wx])", line)
                assert op, (obj, name, line)
                width = {"b": 1, "h": 2, "w": 4, "x": 8}[(op[2] or op[3])[-1]]
                found[name] += ("r" if op[1] == "ld" else "w") + str(width)
        for name, sequence in expected.items():
            assert found.get(name) == sequence, (obj, name, found.get(name), sequence)
    print(f"ok   {len(expected)} arm64 volatile load and store sequences match Clang at every scalar width")


def volatile_values():
    shared = r"""
typedef volatile int Cell;
typedef Cell *Cursor;
typedef Cell Row[4];
typedef struct { short code; int values[3]; unsigned long large; Cursor p; } Packet;
typedef volatile const struct { int a; } Status;
typedef const volatile enum Level { LOW, HIGH, SIZE = sizeof(const volatile short) } Reading;
extern Cell cells[];
extern volatile Packet port;
extern volatile int calls;
extern const volatile int version, idle;
extern const volatile int *version_ref;
extern volatile Cursor *link;
extern Cell *field;
extern volatile Cursor *port_link;
extern Status status;
extern Reading state;
Cursor locate(int);
int advance(Cursor);
int visit(int, int, int, int, int, int, int, int, signed char, unsigned short, unsigned long);
Packet fetch(volatile const Packet *);
int consume(Packet, int);
"""
    provider = source("devices.c", shared + r"""
Cell cells[] = {3, 5, 7, 11};
volatile Packet port = {-3, {1, 2, 3}, 0x100000002UL, cells + 1};
volatile int calls;
volatile const int version = 7, idle;
volatile const int *version_ref = &version;
static Cursor volatile current = cells;
volatile Cursor *link = &current;
Cell *field = &port.values[1];
volatile Cursor *port_link = &port.p;
Status status = { 9 };
Reading state = HIGH;
Cursor locate(int i) { ++calls; return cells + i; }
int advance(int volatile *volatile p) { (void)*p++; return *p; }
int visit(int a,int b,int c,int d,int e,int f,int g,int h,
          volatile signed char i, unsigned volatile short j, unsigned long volatile k) {
    i--; ++j; k += j;
    if (i != -8 || j != 65535 || k != 0x10000ffffUL) return -1;
    return a+b+c+d+e+f+g+h;
}
Packet fetch(const volatile Packet *p) { (void)*p; return *p; }
int consume(volatile Packet copy, int extra) {
    (void)copy;
    copy.code += extra;
    return copy.code + copy.values[1];
}
""")
    caller = source("sample.c", shared + r"""
extern Cell absent, *unused;
extern volatile Packet absent_packet;
extern volatile int *volatile absent_cursor;
extern volatile int observed;
extern volatile Packet observed_packet;
extern volatile int *volatile observed_cursor;
void inspect(void) {
    (void)observed;
    (void)observed_packet;
    (void)&*observed_cursor;
    (void)&absent;
    (void)unused;
    (void)&absent_packet.values[1];
    (void)sizeof absent_packet;
    (void)sizeof ++*absent_cursor;
}
static const volatile void *view = &port.values[0];
static const volatile void *merge(int choice, const int *p, volatile void *q) {
    return choice ? p : q;
}
static int tick(void) {
    static volatile int n = 2;
    static volatile int *volatile ref = &n;
    return ++*ref;
}
static int local(int a) {
    volatile unsigned short x[4] = {a, a + 1};
    Row y = {a, a + 1};
    volatile long z[4] = {a, a + 1};
    volatile char s[6] = "ok";
    volatile Packet q[2] = { { -1, {a}, 4 } };
    volatile Cursor ptrs[4] = {y};
    unsigned volatile long long int wide = 0x200000000ULL;
    volatile signed char c = -11;
    volatile _Bool b = 3;
    if (!b-- || b || c++ != -11 || c != -10 || ++wide != 0x200000001ULL) return 1;
    if (x[0]!=a || x[1]!=a+1 || x[2] || x[3]) return 2;
    if (y[0]!=a || y[1]!=a+1 || y[2] || y[3]) return 3;
    if (z[0]!=a || z[1]!=a+1 || z[2] || z[3]) return 4;
    if (s[0]!='o' || s[1]!='k' || s[2] || s[5]) return 5;
    if (q[0].values[0]!=a || q[0].values[1] || q[0].p || q[1].values[2] || q[1].large) return 6;
    if (*ptrs[0]!=a || ptrs[1] || ptrs[2] || ptrs[3]) return 7;
    return 0;
}
int main(void) {
    int n = 17;
    inspect();
    if (version != 7 || *version_ref != 7 || idle || SIZE != 2 || state != HIGH || status.a != 9) return 10;
    if (merge(1, &n, cells) != &n || merge(0, &n, cells) != cells) return 11;
    if (view != &port.values[0] || field != &port.values[1] || *port_link != cells+1) return 12;
    if ((*locate(1) += 2) != 7 || calls != 1 || cells[1] != 7) return 13;
    if ((*locate(2))++ != 7 || calls != 2 || cells[2] != 8) return 14;
    if (sizeof ++*locate(1) != 4 || calls != 2 || advance(cells) != 7) return 15;
    if (0 && *locate(3)) return 16;
    (void)(1 || *locate(3));
    (void)(calls == 2 ? cells[0] : *locate(3));
    if (calls != 2 || *(*link)++ != 3 || **link != 7) return 17;
    if (++**link != 8 || port.p[0] != 8 || (*port_link)++ != cells+1 || port.p != cells+2) return 18;
    if (++*field != 3 || port.values[1] != 3 || tick() != 3 || tick() != 4) return 19;
    Packet p = fetch(&port);
    if (p.large != 0x100000002UL || p.p != cells+2 || consume(port, 9) != 9 || port.code != -3) return 20;
    volatile Packet other = p;
    other.code = 6;
    (void)(other, port);
    if ((calls ? other : port).code != 6 || (calls ? port : other).code != -3) return 21;
    port = other;
    if (port.code != 6 || port.values[1] != 3 || port.p != cells+2) return 22;
    if (visit(1,2,3,4,5,6,7,8, -7,65534,0x100000000UL) != 36) return 23;
    for (volatile int j=0; j<12; ++j) if (local(j)) return 24;
    return 0;
}
""")
    readings = source("readings.c", shared + r"""
volatile int observed;
volatile Packet observed_packet;
volatile int *volatile observed_cursor = cells;
""")
    run(*CC, "--repeat", "2", "-c", provider, caller, readings)
    run(*CLANG, "-O2", "-c", caller, "-o", "sample_clang.o")
    for obj in ("sample.o", "sample_clang.o"):
        imports = run("nm", "-u", obj).stdout.split()
        for sym in ("_observed", "_observed_packet", "_observed_cursor"):
            assert sym in imports, imports
        for sym in ("_absent", "_absent_packet", "_absent_cursor", "_unused"):
            assert sym not in imports, imports
    symbols = run("nm", "-m", "devices.o").stdout
    assert re.search(r"\(__DATA,__data\).* _version$", symbols, re.M), symbols
    assert re.search(r"\(__DATA,__bss\).* _idle$", symbols, re.M), symbols
    for a in ("devices.o", provider):
        for b in ("sample.o", "sample_clang.o"):
            run(*CLANG, "-O2", a, b, "readings.o", "-o", "check_volatile")
            run("./check_volatile")
    print("ok   volatile locals, aliases, arrays, structs, imports and mixed arm64 calls with Clang")


def restricted_pointers():
    code = r"""
#include <string.h>
#undef memcpy
typedef unsigned char Byte;
typedef volatile Byte *Output;
typedef const Byte *Input;
struct Channel { Output restrict dst; Input restrict src; };
void *memcpy(void *, const void *, size_t);
void transform(Output, Input, size_t);
void transform(volatile Byte dst[static restrict 4], const Byte src[restrict static 4], size_t n) {
    for (size_t i=0; i<n; ++i) dst[i] = src[i] ^ 3;
}
static int total(restrict Output volatile p, size_t n) {
    unsigned sum = 0;
    for (size_t i = 0; i < n; ++i) sum += *p++;
    return sum;
}
static Output choose(int flag, Output *a, Output restrict *b) {
    Output restrict *p = flag ? a : b;
    return *p;
}
int main(void) {
    Byte raw[] = {1, 2, 3, 4};
    Byte data[4];
    memcpy(data, raw, sizeof raw);
    volatile Byte out[4] = {0};
    struct Channel c = { out, data };
    transform(c.dst, c.src, 4);
    Output q = out;
    if (choose(1, &q, &c.dst) != out || choose(0, &q, &c.dst) != out) return 1;
    return total(c.dst, 4) != 10;
}
"""
    unit = source("restrict.c", code)
    run(*CC, "-c", unit, source("unrestricted.c", code.replace("restrict", "")))
    assert Path("restrict.o").read_bytes() == Path("unrestricted.o").read_bytes()
    for src in ("restrict.o", unit):
        run(*CLANG, "-O2", src, "-o", "channel")
        run("./channel")
    print("ok   restrict pointer aliases, parameters and struct fields preserve volatile object code")


def qualifier_conversions():
    # One declaration per line lets Clang check the full conversion table
    # in a single invocation. A void target still requires all the immediate
    # qualifiers. Matching non-void targets also have to agree deeper down.
    qualifiers = ("", "const", "volatile", "const volatile",
                  "restrict", "const restrict", "volatile restrict", "const volatile restrict")
    types = [(f"{base} {q} *", base, bits)
             for base in ("int", "void", "int *", "volatile int *", "const int *", "const volatile int *")
             for bits, q in enumerate(qualifiers) if bits < 4 or "*" in base]
    cases, invalid = [], set()
    for to, dest, q in types:
        for fr, src, p in types:
            cases.append(f"{to}convert{len(cases)}({fr}p) {{ {to}v = p; v = p; return v; }}")
            if (p & ~q) or (dest != src and "void" not in (dest, src)):
                invalid.add(len(cases))
    unit = source("pairs.c", "\n".join(cases) + "\n")
    result = run("xcrun", "clang", "-arch", "arm64", "-std=c99", "-Werror", "-pedantic-errors",
                 "-ferror-limit=0", "-fsyntax-only", unit, fails=True)
    rejected = {int(n) for n in re.findall(r"pairs.c:(\d+):\d+: error:", result.stderr)}
    assert rejected == invalid, rejected ^ invalid
    good = [c for n, c in enumerate(cases, 1) if n not in invalid]
    run(*CC, "-c", source("qualified.c", "\n".join(good)))
    for n in sorted(invalid):
        error = run(*CC, "-c", source("reject.c", cases[n - 1]), fails=True).stderr
        assert "incompatible" in error, (n, error)
    print(f"ok   {len(cases)} qualified pointer conversions match Clang, including {len(invalid)} rejections")


def storage_specifiers():
    # Move the keyword across every possible chunk split. The identifier
    # used as an alias or tag must retain its original spelling and scope.
    fixed = mixed = "struct S { int v; }; enum E { A=1 }; typedef short Half;\n"
    for n in range(128):
        declarations = [
            ("", "const volatile unsigned", "typedef", f"long T{n};"),
            ("", f"T{n}", "extern", f"g{n};"),
            ("", "volatile struct S", "static", f"s{n} = {{ {n} }};"),
            ("", "const enum E", "static", f"e{n} = A;"),
            (f"int test{n}(void) {{ ", "volatile Half", "static", f"v={n}, w=1;"),
        ]
        for prefix, spec, keyword, rest in declarations:
            mixed += prefix + spec + " "
            mixed += " " * ((n - len(mixed)) % 128) + f"{keyword} {rest}\n"
            fixed += f"{prefix}{keyword} {spec} {rest}\n"
        body = f"return s{n}.v + e{n} + v++ + w + sizeof g{n}; }}\n"
        mixed += body
        fixed += body
    unit = source("mixed_storage.c", mixed)
    run(*CLANG, "-fsyntax-only", unit)
    run(*CC, "-c", unit, source("fixed_storage.c", fixed))
    assert Path("mixed_storage.o").read_bytes() == Path("fixed_storage.o").read_bytes()
    print("ok   storage classes among qualifiers, aliases and tag references across 128 chunk offsets")


def array_parameter_qualifiers():
    # Put '[' at every byte offset and compare each definition with its
    # adjusted pointer type. Prototypes omit the top-level qualifiers.
    arrays = pointers = "typedef int Value; enum { N=3 };\n"
    for n in range(128):
        q = ("const", "volatile", "const volatile", "volatile const")[n % 4]
        bound = (q, q + " N", "static " + q + " (N+1)", q + " static sizeof(Value)")[n // 4 % 4]
        base = ("int", "volatile Value", "Value *", "volatile Value *volatile")[n // 16 % 4]
        arrays += f"int f{n}({base} *); int f{n}({base} a"
        arrays += " " * ((n - len(arrays)) % 128) + f"[{bound}]"
        pointers += f"int f{n}({base} *); int f{n}({base} *{q} a"
        body = ") { (void)a; (void)*a; return sizeof a; }\n"
        arrays += body
        pointers += body
    unit = source("brackets.c", arrays)
    run(*CC, "-c", unit, source("adjusted.c", pointers))
    run(*CLANG, "-fsyntax-only", unit)
    assert Path("brackets.o").read_bytes() == Path("adjusted.o").read_bytes()
    caller = source("supply.c", r"""
int scan(volatile int [const static 3], int [volatile], int *[static volatile 1]);
int main(void) {
    volatile int a[] = {2, 5, 7};
    int b[] = {1, 3, 5};
    int *p[] = { b + 2 };
    if (scan(a, b, p) != 14) return 1;
    return a[0] != 2 || a[1] != 6 || a[2] != 7 || b[2] != 6;
}
""")
    provider = source("scan.c", r"""
int scan(volatile int *, int *, int **);
int scan(volatile int a[static const 3], int b[volatile], int *p[volatile static sizeof *b / 4]) {
    ++b;
    if (sizeof a != sizeof(void *) || sizeof p != sizeof(int **)) return -1;
    int first = ++a[1];
    return first + b[0] + (**p)++;
}
""")
    run(*CC, "-c", caller, provider)
    for left, right in (("supply.o", "scan.o"), (caller, "scan.o"), ("supply.o", provider)):
        run(*CLANG, left, right, "-o", "scan")
        run("./scan")
    print("ok   qualified array parameters at all 128 offsets match adjusted pointers and Clang calls")


def volatile_boundaries():
    # Check repeated and interleaved qualifiers, including the ones after
    # a star, against the same types expressed through aliases.
    direct = code = "typedef const volatile unsigned long Word; typedef Word *volatile Cursor;\n"
    for n in range(128):
        signature = f"unsigned long read{n}("
        code += signature + " " * ((n - len(code) - len(signature)) % 128)
        body = "p) { (void)*p; ++p; return *p; }\n"
        code += "volatile unsigned const long volatile *volatile volatile " + body
        direct += signature + "Cursor " + body
    run(*CC, "-c", source("repeated.c", code), source("aliases.c", direct))
    assert Path("repeated.o").read_bytes() == Path("aliases.o").read_bytes()

    # The largest tag and both pointer levels must survive IR packing.
    tags = "".join(f"struct R{n} {{ int a; }};\n" for n in range(512))
    unit = source("highest.c", tags + r"""
typedef volatile struct R511 Device;
Device device = {23};
Device *volatile current = &device;
Device *volatile *volatile link = &current;
int main(void) {
    Device *volatile *volatile p = link;
    (void)**p;
    (*p)->a += 2;
    return device.a != 25 || (volatile struct R511 *)*p != &device;
}
""")
    run(*CC, unit, "-o", "highest")
    run("./highest")
    print("ok   volatile across all 128 chunk offsets and two pointer levels at the maximum tag ID")


def void_casts():
    source("discard.h", r"""
typedef void Ignore;
typedef const void AlsoIgnore;
typedef struct { long first, last; } Pair;
typedef struct { long words[5]; } Packet;
extern int trace;
int mark(int);
void note(int);
int *pick(int *, int);
Pair pair(int);
Packet packet(int, int, int, int, int, int, int, int, int, int);
int check(int);
""")
    provider = source("effects.c", r"""
#include "discard.h"
int trace;
void note(int n) { trace = trace * 10 + n; }
int mark(int n) { note(n); return n; }
int *pick(int *p, int n) { note(n); return p; }
Pair pair(int n) { Pair p = {n, 2*n}; note(n); return p; }
Packet packet(int a,int b,int c,int d,int e,int f,int g,int h,int i,int j) {
    Packet p = {{a+b,c+d,e+f,g+h,i+j}};
    note(a+b+c+d+e+f+g+h+i+j == 55 ? i : 0);
    return p;
}
""")
    caller = source("discard.c", r"""
#include "discard.h"
extern int absent, absent_array[];
extern Pair absent_pair;
Packet absent_call(int);
enum { WIDTH = sizeof(((void)0, (short)2)), LONG_BYTES = sizeof((1 ? (void)0 : (void)1, 2L)) };
static int bytes = sizeof(((Ignore)&absent, (void)"never emitted", 4U));
static int sum9(int a,int b,int c,int d,int e,int f,int g,int h,int i) {
    return a+b+c+d+e+f+g+h+i;
}
int check(int flag) {
    (void)absent;
    (void)&absent;
    (void)absent_array;
    (void)absent_array[1];
    (void)absent_pair;
    (void)absent_pair.first;
    (void)&"discarded " "literal"[1];
    if (WIDTH != 2 || LONG_BYTES != 8 || bytes != 4) return 1;
    trace = 0;
    (void)mark(1);
    (Ignore)note(2);
    (AlsoIgnore)(void)mark(3);
    flag ? (void)mark(4) : note(5);
    if (trace != (flag ? 1234 : 1235)) return 2;
    trace = 0;
    int n = ((void)mark(1), mark(2));
    (void)(flag && mark(3));
    (void)(flag || mark(4));
    flag ? (void)0 : (void)mark(5);
    if (n != 2 || trace != (flag ? 123 : 1245)) return 3;
    trace = 0;
    (void)*pick(&n,1);
    (void)(*pick(&n,2) += 3);
    (void)++n;
    int a[] = {7,8,9}, i = 0;
    (void)a[i++];
    (void)(a[i++] = n);
    if (trace != 12 || i != 2 || n != 6 || a[1] != 6) return 4;
    trace = 0;
    for ((void)mark(1); i < 5; (void)i++) (void)mark(i);
    if (trace != 1234 || i != 5) return 5;
    trace = 0;
    Pair p = {0,0};
    (void)pair(1);
    (void)(p = pair(2));
    (void)packet(1,2,3,4,5,6,7,8,9,10);
    if (p.last != 4 || trace != 129) return 6;
    // Preserve the eight live arguments across a discarded indirect result.
    n = sum9(1,2,3,4,5,6,7,8, ((void)packet(1,2,3,4,5,6,7,8,9,10), 9));
    if (n != 45 || trace != 1299) return 7;
    if (sizeof((void)absent_call(1), (void)mark(5), 1ULL) != 8 || trace != 1299) return 8;
    const char *s = "kept literal";
    return s[0] != 'k' || s[11] != 'l';
}
int main(void) {
    int rc = check(0);
    return rc ? rc : check(1);
}
""")
    run(*CC, "--repeat", "2", "-c", provider, caller)
    run(*CLANG, "-c", caller, "-o", "discard_clang.o")
    for obj in ("discard.o", "discard_clang.o"):
        imports = run("nm", "-u", obj).stdout
        assert "_absent" not in imports and "_mark" in imports and "_packet" in imports, imports
    data = Path("discard.o").read_bytes()
    assert b"discarded literal" not in data and b"never emitted" not in data and b"kept literal" in data
    for a in ("effects.o", provider):
        for b in ("discard.o", caller):
            run(*CLANG, "-O2", a, b, "-o", "discard")
            run("./discard")
    print("ok   casts to void, side effects, imports and discarded arm64 results with Clang")


def void_cast_boundaries():
    # A cast of a pure expression can drop all of its instructions. Verify
    # address-taken state and string accounting across every chunk boundary.
    direct = code = "extern int absent[8]; typedef void Ignore;\n"
    for n in range(128):
        signature = f"int skip{n}(int x){{"
        code += signature + " " * ((n - len(code) - len(signature)) % 128)
        code += '(void)&x;(Ignore)(x ? absent[2] : absent[3]);(void)"drop";return x;}\n'
        direct += signature + "return x;}\n"
    run(*CC, "-c", source("skip.c", code), source("empty.c", direct))
    assert Path("skip.o").read_bytes() == Path("empty.o").read_bytes()
    print("ok   pure void casts at all 128 chunk offsets match empty statements byte for byte")


def comma_expressions():
    unit = source("comma.c", r"""
#define THEN(a,b) ((a), (b))
#if !(1 || (1 / 0, 0)) || (0 && (1, 0)) || !(0 ? 2, 3 : 1)
#error selection
#endif
enum { A = 0 ? 1, 2 : 3, B = sizeof(3, 4L), C = 1 || (4, 5) };
int value = 0 ? 1, 2 : 8, rest = 3;
static int items[] = {0 ? 1, 2 : 7, sizeof((4, 3u)), 1 || (1, 2)};
int more[sizeof(3, 2L)];
extern int absent(int);
static int trace;
static void stamp(int digit) { trace = trace * 10 + digit; }
static int add(int a, int b) { return a + b; }
static int pick(int *p) { return *p; }
static int run(int flag) {
    int table[1 ? 4 : (1, 2)];
    static int data[] = {1 ? 9 : (2, 4), 0 ? 3, 5 : 7};
    if (A != 3 || B != 8 || C != 1 || value != 8 || rest != 3) return 1;
    if (sizeof items != 12 || items[0] != 7 || items[1] != 4 || items[2] != 1) return 2;
    if (sizeof more != 32 || sizeof table != 16 || sizeof data != 8 || data[1] != 7) return 3;
    trace = 0;
    int x = (stamp(1), 3), y = THEN(stamp(2), x + 4);
    int a[] = {(x = 2, x + 3), add(y, 2), (stamp(3), 8)}, *p = a;
    if (trace != 123 || x != 2 || y != 7 || sizeof a != 12) return 4;
    if (pick((stamp(4), a)) != 5 || trace != 1234) return 5;
    int z = add(flag ? stamp(5), x = 4, x * 2 : 5, 3);
    if (trace != (flag ? 12345 : 1234) || z != (flag ? 11 : 8)) return 6;
    trace = 0;
    x = y = 7, z = x + y, x *= z;
    if (x != 98 || y != 7 || z != 14) return 7;
    if ((x = flag ? 1 : 0, x && (stamp(1), 1), stamp(2), x) != flag) return 8;
    if (trace != (flag ? 12 : 2)) return 9;
    int old = a[stamp(3), 1]++;
    if (old != 9 || a[1] != 10 || trace != (flag ? 123 : 23)) return 10;
    if ((*p++ += (stamp(4), add(1, 2))) != 8 || p != a+1 || a[0] != 8) return 11;
    if (trace != (flag ? 1234 : 234)) return 12;
    *(stamp(5), p) = 22;
    if (*p != 22 || trace != (flag ? 12345 : 2345)) return 13;
    if (sizeof(stamp(6), a) != sizeof(int *) || sizeof(0, "hello") != 8) return 14;
    if (sizeof(absent(1), x++, (unsigned char)1) != 1 || x != flag) return 15;
    if (trace != (flag ? 12345 : 2345)) return 16;
    trace = 0;
    switch (stamp(7), data[0]) {
        case 1 ? 9 : (2, 4): stamp(8), stamp(9); break;
        default: return 17;
    }
    return stamp(0), trace != 7890;
}
static int loops(void) {
    int a[] = {1,2,3,4,5,6}, i, j, tests = 0;
    for (i = 0, j = 5; ++tests, i < j; ++i, --j) {
        if (i == 1) continue;
        int saved = a[i];
        a[i] = a[j], a[j] = saved;
    }
    if (tests != 4 || i != 3 || j != 2 || a[0] != 6 || a[1] != 2 || a[2] != 4) return 18;
    while (i--, i > 0) j += i, ++tests;
    do j--, ++i; while (++tests, i < 3);
    if (tests != 9 || j != 2) return 19;
    return 0;
}
int main(void) {
    int rc = run(0);
    if (rc) return rc;
    if ((rc = run(1))) return rc;
    return loops();
}
""")
    run(*CC, "--repeat", "2", "-c", unit)
    assert "_absent" not in run("nm", "comma.o").stdout
    for obj in ("comma.o", unit):
        run(*CLANG, "-O2", obj, "-o", "comma")
        run("./comma", timeout=10)
    print("ok   comma sequencing in calls, assignments, initializers, loops and unevaluated branches")


def comma_spills():
    # Force each destination into register and stack slots. Odd-sized
    # records use post-indexed copies, so the result needs its original address.
    functions, checks = [], []
    for size in (1, 3, 8, 12, 16, 21):
        for depth in range(13):
            name = f"spill{size}_{depth}"
            prefix = "".join(f"{n} - (" for n in range(1, depth + 1))
            suffix = ")" * depth
            functions.append(f"""
int {name}(int x) {{
    typedef struct {{ char bytes[{size}]; }} R;
    R a = {{0}}, b = {{0}}, c = {{0}};
    unsigned char v[2] = {{250, 4}};
    int i = 0;
    c.bytes[{size-1}] = x;
    int copy = {prefix}(a = b = c).bytes[{size-1}]{suffix};
    int sum = {prefix}(v[i++] += 13, v[i++] <<= 2){suffix};
    if (i != 2 || v[0] != 7 || v[1] != 16 || b.bytes[{size-1}] != x) return 1;
    return copy != {prefix}x{suffix} || sum != {prefix}16{suffix};
}}
""")
            checks.append(f"if ({name}(37)) return 1;")
    # A chain reuses one operand slot and one pending comma.
    chain = "x++," * 700
    main = "int main(void){int x=0;" + "".join(checks) + f"return {chain}x != 700;}}"
    unit = source("comma_spills.c", "".join(functions) + main)
    for cc in (CC, CLANG):
        run(*cc, unit, "-o", "comma_spills")
        run("./comma_spills")
    print(f"ok   {len(functions)} nested assignment and comma expressions across spills and a 700-comma chain")


def do_loops():
    unit = source("do_loops.c", r"""
#define ACCUMULATE(n) do { v += (n); ++v; } while (0)
static int tests;
static int more(int n) { ++tests; return tests < n; }
int exits(int n, int cut) {
    int v = 0;
    int i = 0;
    tests = 0;
    do {
        if (++i > 40) return -1;
        if (i == cut) break;
        if (i % 5 == 0) continue;
        switch (i % 3) {
            case 0: v += 10; continue;
            case 1: v += 20; break;
            default:
                switch (i % 4) {
                    case 2: continue;
                    default: ++v;
                }
        }
        v += 3;
    } while (i < 32 && more(n));
    return 1000000 * tests + 10000 * i + v;
}
int single(int n, int pick) {
    int v = 0;
    int i = 0;
    if (pick)
        do if (i & 1) v += 3; else ++v; while (++i < n);
    else
        do v += 5; while (++i < n);
    if (n > 2) ACCUMULATE(i); else --v;
    do ; while (++i < 10);
    return v * 100 + i;
}
int nested(int n) {
    int total = 0;
    for (int i = 0; i < n; ++i) {
        int j = 0;
        do {
            int k = 0;
            do {
                ++k;
                if (k == 2) continue;
                if (k == 4) break;
                total += k;
            } while (k <= j);
            while (k > 0) {
                --k;
                if (k == 1) continue;
                ++total;
            }
            if (j == i) break;
            if (j % 2) continue;
            total += j;
        } while (++j < 8);
    }
    int x = 0;
    do do ++x; while (x < 2); while (x < n);
    do while (x > n) --x; while (0);
    return total + x;
}
int grouped(int n) {
    int v = 0;
    int rounds = (n + 3) / 4;
    if (n <= 0) return 0;
    // A switch may enter at a label inside a do body.
    switch (n % 4) {
        case 0: do { v += 1000;
        case 3:      v += 100;
        case 2:      v += 10;
        case 1:      ++v;
                } while (--rounds);
    }
    return v;
}
int wide_test(unsigned long x) {
    int i = 0;
    do {
        if (++i > 6) break;
        if (i == 1) continue;
        x >>= 16;
    } while (x);
    return i;
}
int pointer_test(int *p) {
    int i = 0;
    do { if (++i == 3) p = 0; } while (p);
    return i;
}
int scope_test(int n) {
    int i = 0;
    do {
        int n = 2;
        i += n;
        if (i > 100) break;
    } while (i < n);
    do { if (n < 1) return i; } while (0);
    return i + 1;
}
""")
    harness = source("check_do.c", r"""
#include <stdio.h>
int exits(int,int), single(int,int), nested(int), grouped(int), scope_test(int);
int wide_test(unsigned long), pointer_test(int *);
int main(void) {
    for (int n = -3; n <= 35; ++n) {
        for (int cut = 0; cut <= 35; ++cut)
            printf("%d ", exits(n, cut));
        printf("%d %d %d %d %d\n", single(n,0), single(n,1), nested(n), grouped(n), scope_test(n));
    }
    unsigned long values[] = {0, 1, 1UL << 32, 1UL << 48, 1UL << 63, ~0UL};
    for (int i = 0; i < 6; ++i) printf("%d ", wide_test(values[i]));
    int x = 1;
    printf("%d %d\n", pointer_test(0), pointer_test(&x));
}
""")
    run(*CC, "--repeat", "2", "-c", unit)
    run(*CLANG, harness, "do_loops.o", "-o", "do_loops")
    actual = run("./do_loops", timeout=10).stdout
    for opt in ("-O0", "-O2"):
        run(*CLANG, opt, harness, unit, "-o", "ref_do")
        assert run("./ref_do").stdout == actual, opt
    print("ok   do/while control flow, switch entry, side effects and 64-bit conditions match Clang")


def do_boundaries():
    code, checks = "", []
    for n in range(128):
        code += f"int loop{n}(int i){{int j=0;"
        code += " " * ((n - len(code)) % 128)
        code += "do {++j;if (j==1) continue; if (j==3) break;}"
        code += " " * ((127 - n - len(code)) % 128)
        code += "while (--i>0);return i*10+j;}\n"
        checks.append(f"if(loop{n}(5)!=33 || loop{n}(1)!=1)return {n+1};")
    code += "int deep(){int n=0;" + "do " * 63 + "++n;" + "while(0);" * 63 + "return n;}"
    code += "int main(){" + "".join(checks) + "return deep()!=1;}"
    run(*CC, source("do_align.c", code), "-o", "do_align")
    run("./do_align", timeout=10)
    print("ok   do and trailing while at all 128 chunk offsets and 63 nested loops")


def switches():
    run(*CC, ROOT / "examples/quote.c", "-o", "quote")
    assert run("./quote").stdout == '"Hello,\\nMetal!"\n'
    assert run("./quote", '"\\\t\r\n\x019').stdout == '"\\"\\\\\\t\\r\\n\\0019"\n'
    assert run("./quote", "é").stdout == '"\\303\\251"\n'
    assert run("./quote", "").stdout == '""\n'
    unit = source("switches.c", r"""
#define OPCODE(n) ((n) * 3 + 1)
static int reads;
static int selector(int x) { ++reads; return x; }
int flow(int x, int y) {
    int v = 0;
    reads = 0;
    switch (selector(x)) {
        v = 10000;
        case -2:
        case -1: v += 7;
        case 0: v += 1; break;
        default: v = 8;
        case 1: v += 2; break;
        case 2: {
            switch (y) {
                case 1: v = 22; break;
                case 2: v = 32;
                default: v += 2;
            }
            v += 3;
            break;
        }
        case 0 ? 1/0 : 1 ? 3 : 2: v = 34;
        case OPCODE(1): v += 4;
    }
    switch (selector(y)) case 1: v += 12;
    switch (selector(x)) { v = 9999; }
    switch (selector(y)) { default: ++v; }
    switch (selector(x)) {}
    return reads * 1000 + v;
}
int loops(int x) {
    int v = 0;
    for (int i = 0; i < 10; ++i) {
        switch ((x + i) & 3) {
            case 0: continue;
            case 1: {
                int j = 0;
                while (j++ < 6) {
                    if (j == 3) break;
                    v += j;
                }
                break;
            }
            case 2: if (i < 6) break; else v += 5;
            default: v += 3;
        }
        v += 100;
    }
    while (x > 0) {
        switch (--x) {
            case 1: continue;
            default: break;
        }
        ++v;
    }
    return v;
}
int labels(int x) {
    int v = 1;
    switch (x) {
        case 1: if (x > 0) {
            v = 10;
            case 2: v += 2;
        } else v = 80;
        break;
        case 3: while (v < 6) {
            ++v;
            case 4: v += 2;
        }
        break;
        case 5: switch (x - 1) case 4: v += 20;
    }
    return v;
}
int typed(unsigned char x, short y) {
    typedef unsigned short Key;
    Key table[5];
    int v = 0;
    switch (x) {
        case -1: v = 1; break;
        case 255: v = 2; break;
        case (Key)65539: v = 3; break;
        case sizeof table: v = 4; break;
        case sizeof(y): v = 5; break;
        case 'A': v = 6; break;
    }
    switch (y) {
        case -1: v += 10; break;
        case 65535: v += 20; break;
        case (signed char)0x80: v += 30; break;
        case sizeof(Key) + 2: v += 40; break;
        default: v += 50;
    }
    return v;
}
int wide(long long x) {
    switch (x) {
        case -1: return 1;
        case 0xffffffffU: return 2;
        case -4294967296LL: return 3;
        case 1LL << 32: return 4;
        case 0: return 5;
        case -9223372036854775807LL - 1: return 6;
        case 9223372036854775807LL: return 7;
    }
    return 8;
}
""")
    harness = source("check-switches.c", r"""
#include <stdio.h>
int flow(int, int), loops(int), labels(int), typed(unsigned char, short), wide(long long);
int main(void) {
    for (int x = -8; x <= 10; ++x)
        for (int y = -3; y <= 4; ++y)
            printf("%d %d %d %d %d\n", x, y, flow(x,y), loops(x), labels(x));
    for (int x = 0; x < 256; ++x)
        printf("%d %d %d %d\n", typed(x,-1), typed(x,-128), typed(x,4), typed(x,8));
    long long keys[] = {-1, 0xffffffffU, -4294967296LL, 1LL << 32, 0,
                        -9223372036854775807LL - 1, 9223372036854775807LL, 42};
    for (int i = 0; i < 8; ++i) printf("%d\n", wide(keys[i]));
}
""")
    run(*CC, "--repeat", "2", "-c", unit)
    run(*CLANG, harness, "switches.o", "-o", "switches")
    actual = run("./switches").stdout
    for opt in ("-O0", "-O2"):
        run(*CLANG, opt, harness, unit, "-o", "ref-switches")
        assert run("./ref-switches").stdout == actual, opt
    print("ok   switch selection, promotions, nested labels, fallthrough, break and continue match Clang")


def switch_tables():
    # Cover both sides of each partition and misses immediately beside keys.
    # The larger function is close to the per-body token budget.
    rng = random.Random(98231)
    functions, checks = [], []
    total = 0
    for n in (1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 15, 16, 17, 31, 32, 63, 128, 257, 1024):
        width = 32 if n % 2 else 64
        ctype = "unsigned" if width == 32 else "unsigned long long"
        suffix = "U" if width == 32 else "ULL"
        mask = (1 << width) - 1
        keys = [0, mask, 1 << (width - 1), 4095, 4096][:n]
        while len(keys) < n:
            value = rng.getrandbits(width)
            if value not in keys:
                keys.append(value)
        rng.shuffle(keys)
        name = f"dispatch{n}"
        signature = f"int {name}({ctype} x)"
        labels = "".join(f"case {key}{suffix}:return {j+1};" for j, key in enumerate(keys))
        fallback = -2 if n % 3 else -1
        default = "default:return -2;" if fallback == -2 else ""
        functions.append(signature + "{switch(x){" + labels + default + "}return -1;}\n")
        results = {key: j + 1 for j, key in enumerate(keys)}
        inputs = sorted({(k + delta) & mask for k in keys for delta in (-1, 0, 1)})
        values = ",".join(f"{x}{suffix}" for x in inputs)
        answers = ",".join(str(results.get(x, fallback)) for x in inputs)
        checks.append(f"""
            {signature};
            {{
                static const {ctype} input[] = {{{values}}};
                static const int expected[] = {{{answers}}};
                for (int j = 0; j < {len(inputs)}; ++j)
                    assert({name}(input[j]) == expected[j]);
            }}
        """)
        total += len(inputs)
    run(*CC, "-c", source("dispatch.c", "".join(functions)))
    harness = source("check-dispatch.c", "#include <assert.h>\nint main(void) {" + "".join(checks) + "}")
    run(*CLANG, harness, "dispatch.o", "-o", "dispatch")
    run("./dispatch")
    print(f"ok   {total:,} switch hits and misses in shuffled tables with up to 1,024 labels")


def statement_expressions():
    unit = ROOT / "tests/statement_expr.c"
    expected = []
    carried = 1 + sum(i + i % 3 + 1 for i in range(8) if i != 2)
    for n in range(1, 258):
        exits = carried
        if n % 5 and n % 3:
            exits += 7 + (2 if n % 2 else 5) + n
        expected.append((n, 15*n+113, 11*n+18, 5*n+24, 7*n+22, exits))
    for tool in (CLANG, CLANG + ["-O2"], CC + ["-O0"], CC + ["-O1", "-g", "--repeat", "2"]):
        run(*tool, "-std=gnu99", "-c", unit, "-o", "statement.o")
        imports = run("xcrun", "nm", "-uj", "statement.o").stdout.splitlines()
        assert "_unavailable" not in imports, imports
        run(*CLANG, "statement.o", "-o", "statement")
        rows = [tuple(map(int, line.split())) for line in run("./statement").stdout.splitlines()]
        assert rows == expected, rows[:3]
    run("xcrun", "dwarfdump", "--verify", "statement.o")

    # Shift the compound opening across every lexical chunk offset.
    # These functions are independent parser jobs in the same input.
    definitions, checks = "", ""
    for j in range(128):
        definitions += f"int f{j}(int k){{return k+"
        definitions += " " * ((j-len(definitions)) % 128)
        definitions += f"({{int x=k+{j}; x+({{int y=k*2; y+1;}});}});}}\n"
        checks += f"if(f{j}({j+3})!={5*j+13})return 1;\n"
    shifted = source("shifted.c", definitions + "int main(void){\n" + checks + "return 0;}\n")
    for level in ("-O0", "-O1"):
        run(*CC, "-std=gnu99", "-g", level, shifted, "-o", "shifted")
        run("./shifted")

    # GCC specifies that break in a statement expression in the test
    # of a nested for-loop exits the enclosing loop. Apple Clang instead
    # exits just the for-loop. Check the documented GCC result directly.
    scope = source("scope.c", """
static long stress(int n) {
    long sum = 0;
    for (int j=0; j<2048; ++j) {
        sum += ({ volatile char buf[n+j+1]; buf[n]=1;
                  if (j%2) continue;
                  buf[n]+j; });
    }
    return sum;
}
int main(void) {
    int x=1, i=1;
    while(i++<4) {
        for(int j=0;j<({if(i==3)break; 1;});j++) x+=6;
    }
    return x!=7 || stress(70000)!=1048576;
}
""")
    for level in ("-O0", "-O1"):
        run(*CC, "-std=gnu99", level, scope, "-o", "scope")
        run("./scope")

    for program, message in (
        ("int x=({1;});", "constant initializer"),
        ("int f(void){return ({});}", "return value"),
        ("int f(void){return ({int x=3;});}", "return value"),
        ("int f(void){return ({1;;});}", "return value"),
        ("int f(int x){({x;})=1;return x;}", "modifiable lvalue"),
        ("int f(void){goto L; return ({L:1;});}", "jump enters"),
        ("int f(void){goto *&&L; return ({L:1;});}", "jump enters"),
        ("int f(int x){switch(x){case 2:return ({case 3:1;});}return 0;}", "jump enters"),
        ("int f(void){return ({int a=1;a;})+a;}", "unknown variable"),
        ("int f(void){return ({1;};}", "matching parentheses"),
        ("int f(void){return __builtin_expect(1);}", "number of arguments"),
        ("int f(void){return __builtin_expect(1,2,3);}", "number of arguments"),
        ("int f(int n){int a[n];return sizeof(({goto L;1;}));L:return 0;}", "unsupported"),
        ("int f(int n){int a[n];return sizeof(({L:1;}));}", "unsupported"),
        ('int f(int n){int a[n];return sizeof(({__asm__ goto(""::::L);1;}));L:return 0;}', "unsupported"),
        ("enum { Q=_Generic(({1;}),int:1) };", "integer constant"),
        ("int f(void){return " + "({1+"*85 + "1" + ";})"*85 + ";}", "nesting limit"),
        ("int f(void){return " + "1+("*95 + "({1+(2+(3));})" + ")"*95 + ";}", "nesting limit"),
    ):
        bad = source("invalid-statement.c", program)
        err = run(*CC, "-std=gnu99", "-g", "-O1", "-c", bad, fails=True).stderr
        assert message in err, (program, err)
    simple = source("gnu-only.c", "int f(void){return ({1;});}")
    assert "gnu99" in run(*CC, "-std=c99", "-c", simple, fails=True).stderr
    print("ok   GNU statement expressions, 257 input rows, 128 chunk offsets, nested calls and VLA exits")


def computed_goto():
    expected = ["0 17"]
    v, mask = 17, (1 << 64) - 1
    for i in range(256):
        op = (i * i + i // 5 + 1) % 6
        v = (v + i + 2, v * 7, v ^ (v >> 9), v - 3 * (i + 1),
             v ^ 101, (v << 11) | (v >> 53))[op] & mask
        expected.append(f"{i+1} {v}")
    unit = ROOT / "tests/threaded.c"
    for tool in (CLANG, CLANG + ["-O2"], CC + ["-O0"], CC + ["-O1", "-g"]):
        # Apple's Clang at -O0 can skip stackrestore on the indirect
        # back edge. Stress stack reuse separately on both MetalC passes.
        stress = ["-DSCOPE_JUMPS=2048"] if tool[0] == CC[0] else []
        run(*tool, "-std=gnu99", *stress, "-c", unit, "-o", "threaded.o")
        run(*CLANG, "threaded.o", "-o", "threaded")
        assert run("./threaded").stdout.splitlines() == expected
    run("xcrun", "dwarfdump", "--verify", "threaded.o")
    relocations = run("xcrun", "otool", "-rv", "threaded.o").stdout
    data = relocations.split("(__DATA,__data)", 1)[1].split("Relocation information")[0]
    assert data.count("UNSIGN") == 11, data[:720]
    # Force the long address sequence with both forward and backward
    # references. The unused reference in sizeof still needs name lookup.
    unit = source("long-label.c", """
int work(int n){
    void *start=&&begin;
    if (sizeof &&finish != sizeof(void*)) return -1;
    goto *start;
finish:
    return n;
begin:
    if(0){""" + ";" * 33000 + """}
    n+=3;
    goto *&&finish;
}
int main(void){return work(17)!=20;}
""")
    for level in ("-O0", "-O1"):
        run(*CC, level, "-std=gnu99", "-c", unit)
        run(*CLANG, "long-label.o", "-o", "long-label")
        run("./long-label")
        asm = run("xcrun", "otool", "-tv", "long-label.o").stdout
        assert asm.count("w15, sxtw") >= 2, asm[:840]
    for body, message in (
        ("goto *1;", "object pointer"),
        ("goto *p;", "requires a label address"),
        ("goto *&&missing;", "undefined label"),
        ("static void *p=&&bad;", "undefined label"),
        ("sizeof &&missing;", "undefined label"),
        ("goto *&&L; int a[n];L:;", "jump enters"),
        ("goto *&&L;typedef int A[n];L:;", "jump enters"),
        ("static void *t[]={&&L};goto *t[0];int (*a)[n];L:;", "jump enters"),
        ("static int t=&&L;L:;", "incompatible"),
        ("static void *t=&&L-&&L;L:;", "incompatible"),
    ):
        bad = source("bad-label.c", "void f(void *p,int n){{" + body + "}}")
        err = run(*CC, "-std=gnu99", "-c", bad, fails=True).stderr
        assert message in err, (body, err)
    run(*CC, "-std=c99", "-c", unit, fails=True)
    print("ok   computed goto, 257 interpreter states, static and relative tables, long addresses and VLA exits")


def dense_switches():
    rng = random.Random(7241)
    functions, checks = [], []
    total = 0
    # Include wrapped tables, a zero base, both ADD/SUB immediate forms
    # and bases that require materializing a full 32- or 64-bit constant.
    for count, (ctype, bits, start) in enumerate([
            ("int", 32, -19), ("unsigned", 32, 0), ("unsigned", 32, -8),
            ("long", 64, -7), ("unsigned long", 64, -1), ("int", 32, 0x80000000),
            ("long", 64, 0x8000000000000000), ("unsigned", 32, 0x10203040),
            ("long", 64, 0x123456789abcdef0), ("unsigned long", 64, -4096 * 37),
            ("unsigned", 32, 4096 * 43), ("unsigned long", 64, 0x123400000000)]):
        mask = (1 << bits) - 1
        keys = [(start + k) & mask for k in range(45) if k not in (1, 4, 5, 6, 31, 43)]
        rng.shuffle(keys)
        name = f"pick{count}"
        signature = f"int {name}({ctype} x)"
        labels = "".join(f"case ({ctype})0x{k:x}UL:return {i};" for i, k in enumerate(keys))
        fallback = -1 if count % 2 else -2
        default = "default:return -2;" if fallback == -2 else ""
        functions.append(signature + "{switch(x){" + default + labels + "}return -1;}\n")
        expected = {key: i for i, key in enumerate(keys)}
        points = sorted({(start + k) & mask for k in range(-8, 50)} |
                        {0, 1, mask, mask - 1, 1 << (bits - 1), (start + (1 << 32)) & mask})
        cases = ",".join(f"0x{key:x}UL" for key in points)
        answers = ",".join(str(expected.get(k, fallback)) for k in points)
        checks.append(f"""
            {signature};
            {{
                static const {ctype} input[] = {{{cases}}};
                static const int expected[] = {{{answers}}};
                for (int j = 0; j < {len(points)}; ++j)
                    assert({name}(input[j]) == expected[j]);
            }}
        """)
        total += len(points)

    # Ranges, grouped labels, fallthrough and a default label inside the
    # table all need the original body addresses. The selector has a side effect.
    labels = "".join(f"case {j}:r+={j};break;" for j in range(2, 44) if j != 5)
    functions.append("int flow(int x){int r=0;switch(x++){case -6 ... -3:r+=8;"
                     "case -2:case -1:r+=3;break;case 0 ... 1:r+=9;break;"
                     + labels + "default:r+=7;}return r+x*100;}\n")
    checks.append("""
        int flow(int);
        for(int x=-10;x<50;x++) {
            int r = x < -6 || x > 43 || x == 5 ? 7 : x < -2 ? 11 : x < 0 ? 3 : x < 2 ? 9 : x;
            assert(flow(x) == r + (x+1)*100);
        }
    """)
    total += 60
    # Larger than one CMP immediate. The tree must split before forming
    # sub-tables. An empty block also forces the long-branch encoding.
    for n in (4096, 4097):
        labels = "".join(f"case {j}:return {j ^ 197};" for j in range(n))
        padding = ";" * 8300 if n == 4096 else ""
        functions.append(f"int wide{n}(unsigned x){{if(0){{{padding}}}switch(x){{{labels}}}return -1;}}\n")
        checks.append(f"""
            int wide{n}(unsigned);
            for(int x=-2; x<{n+2}; x++)
                assert(wide{n}(x) == ((unsigned)x < {n} ? x^197 : -1));
        """)
        total += n + 4
    unit = source("dense.c", "".join(functions))
    harness = source("check-dense.c", "#include <assert.h>\nint main(void){" + "".join(checks) + "}")
    run(*CLANG, "-c", harness)
    for compiler in (CLANG, CC + ["-O0"], CC + ["-O1", "-fno-jump-tables"],
                     CC + ["-O1", "-g", "-fno-jump-tables", "-fjump-tables"]):
        run(*compiler, "-std=gnu99", "-c", unit)
        run(*CLANG, "check-dense.o", "dense.o", "-o", "dense")
        run("./dense")
        if compiler == CLANG:
            continue
        asm = run("xcrun", "otool", "-tv", "dense.o").stdout
        lines = len(asm.splitlines())
        tables = asm.count("br\tx15")
        if compiler[-1] == "-fjump-tables":
            assert tables == 16 and asm.count("adr\tx15, #12") == tables, tables
            assert lines < tree, (lines, tree)
        else:
            assert not tables
            tree = lines
    run("xcrun", "dwarfdump", "--verify", "dense.o")
    print(f"ok   {total:,} dense switch probes, {tables} branch tables, holes, 64-bit wrap and long branches")


def case_ranges():
    rng = random.Random(29171)
    functions, checks = [], []
    total = 0
    for name, ctype, width, signed in (
            ("s32", "int", 32, True), ("u32", "unsigned", 32, False),
            ("s64", "long", 64, True), ("u64", "unsigned long", 64, False)):
        minimum = -(1 << (width - 1)) if signed else 0
        maximum = minimum + (1 << width) - 1

        def literal(x):
            if not signed:
                return f"{x}UL"
            return "(-9223372036854775807L-1)" if x == -(1 << 63) else f"({x}L)"

        # Include intervals crossing zero, both integer boundaries,
        # isolated keys, adjacent intervals, and hits between endpoints.
        ranges = [(minimum, minimum + 8), (maximum - 300, maximum), (19, 31), (32, 56), (57, 57)]
        if signed:
            ranges.extend([(-65539, -50000), (-11, 8)])
        while len(ranges) < 257:
            lo = rng.randint(minimum, maximum)
            hi = min(maximum, lo + rng.choice([0, 2, 31, 500, rng.randint(0, 1 << 20)]))
            if not any(lo <= b and a <= hi for a, b in ranges):
                ranges.append((lo, hi))
        rng.shuffle(ranges)
        signature = f"int {name}({ctype} x)"
        functions.append(signature + "{switch(x){")
        points = {minimum, maximum, 0, 17, 4096}
        for key, (lo, hi) in enumerate(ranges):
            second = "" if lo == hi and key % 2 else " ... " + literal(hi)
            functions.append(f"case {literal(lo)}{second}:return {key};")
            points.update([lo - 1, lo, (lo + hi) // 2, hi, hi + 1])
        functions.append("default:return -1;}}\n")
        inputs = sorted(v for v in points if minimum <= v <= maximum)
        expected = [next((j for j, (lo, hi) in enumerate(ranges) if lo <= x <= hi), -1) for x in inputs]
        values = ",".join(map(literal, inputs))
        answers = ",".join(map(str, expected))
        checks.append(f"""{signature};
        {{
            static const {ctype} probes[] = {{{values}}};
            static const int answers[] = {{{answers}}};
            for (int i=0;i<{len(inputs)};++i) assert({name}(probes[i]) == answers[i]);
        }}
        """)
        total += len(inputs)
    functions.append("""
int choose(int n, unsigned long m) {
    int result=0;
    switch (n++) {
    case -3 ... (1 ? 2 : 3):
        result += 4;
    case 9 ... 4:
        result += 8;
        switch(m) {
        case 1 ... 0xffffffffffffffffUL: result += 16; break;
        default: result += 32;
        }
        break;
    case 3 ... 3: return -5;
    default: return -6;
    }
    return result+n;
}
int narrow(unsigned char x){switch(x){case -5 ... -1:return 0;case 0 ... 255:return 1;}return 2;}
int full(unsigned long x){switch(x){case 0 ... ~0UL:return 1;}return 0;}
""")
    checks.append("""
    int choose(int, unsigned long), narrow(unsigned char), full(unsigned long);
    assert(choose(-3,0)==42 && choose(2,~0UL)==31 && choose(3,0)==-5 && choose(9,1)==-6);
    assert(narrow(255)==1 && full(0) && full(~0UL));
    """)
    unit = source("intervals.c", "\n".join(functions))
    harness = source("check-ranges.c", "#include <assert.h>\nint main(void) {" + "".join(checks) + "}")
    run(*CLANG, "-c", harness)
    for compiler in (CLANG, CC + ["-O0"], CC + ["-O1", "-g"]):
        run(*compiler, "-std=gnu99", "-c", unit)
        run(*CLANG, "check-ranges.o", "intervals.o", "-o", "intervals")
        run("./intervals")
    asm = run("xcrun", "otool", "-tv", "intervals.o").stdout
    assert "ccmp\tw8" in asm and "ccmp\tx8" in asm, asm[:800]
    run("xcrun", "dwarfdump", "--verify", "intervals.o")
    for ctype, first, second in [
            ("int", "2 ... 8", "8 ... 12"), ("int", "2", "-4 ... 4"),
            ("int", "-8 ... 5", "-5 ... -3"), ("unsigned", "-4 ... -1", "0xffffffffU"),
            ("unsigned", "3 ... 19", "0x100000004UL ... 0x100000009UL"),
            ("long", "-11 ... 11", "0 ... 11"), ("unsigned long", "0 ... ~0UL", "18")]:
        unit = source("collision.c", f"int check({ctype} x){{switch(x){{\ncase {first}: return 1;\n"
                      f"case {second}:return 2;}}return 0;}}")
        err = run(*CC, "-std=gnu99", "-c", unit, fails=True).stderr
        assert ":3:1: error: duplicate case value" in err, err
    for text in ("3 ...", "... 4", "0 ... 1.5", "2 ... x", "1 ... 3 ... 8"):
        unit = source("no_range.c", "void bad(int x){switch(x){case " + text + ":break;}}")
        run(*CC, "-std=gnu99", "-c", unit, fails=True)
    unit = source("gnu_only.c", "void bad(int x){switch(x){case 1 ... 2:break;}}")
    run(*CC, "-std=c99", "-c", unit, fails=True)
    # Chained labels need just one interval check, independent of run length.
    labels = list(range(256, 1280))
    rng.shuffle(labels)
    chain = "".join("case %d:" % v for v in labels)
    src = source("chain.c", "int chain(int x){switch(x){" + chain + "return 4;}return 9;}")
    run(*CC, "-std=c99", "-O1", "-c", src)
    code = run("xcrun", "otool", "-tv", "chain.o").stdout
    assert len(code.splitlines()) < 32 and code.count("ccmp\tw8") == 1, code[:600]
    driver = source("check-chain.c", """
int chain(int);
int main(void){
    for(int x=-100;x<1560;++x) if(chain(x)!=(x>=256 && x<1280 ? 4 : 9)) return 1;
    return 0;
}
""")
    run(*CLANG, driver, "chain.o", "-o", "check-chain")
    run("./check-chain")
    print(f"ok   {total:,} GNU case range probes, 32- and 64-bit limits, overlaps and nested fallthrough")


def diagnostics():
    va = "#include <stdarg.h>\n"
    cases = [
        ("", "function definition"), ("/*", "unterminated"),
        ("int main(){return 0;/*/", "unterminated"), ("#include <missing.h>", "preprocessor"),
        ("int main(){\nreturn x;\n}", ":2:8: error: unknown variable"),
        ("int f(int x, int x){return x;}", "duplicate name"),
        ("int f(int); int f(void){return 0;}", "conflicting"),
        ("int f(){return 1;} int f(){return 2;}", "duplicate function"),
        ("int f(int){return 0;}", "named parameters"),
        ("int f(){_Thread_local int n;return n;}", "invalid thread-local"),
        ("int f(){__thread int n;return n;}", "invalid thread-local"),
        ("_Thread_local int f(void);", "invalid thread-local"),
        ("_Thread_local int f(){return 9;}", "invalid thread-local"),
        ("_Thread_local _Thread_local int v;", "invalid thread-local"),
        ("int f(){static _Thread_local _Thread_local int v; return v;}", "invalid thread-local"),
        ("int v; extern __thread int v;", "conflicting thread-local"),
        ("_Thread_local int v; extern int v;", "conflicting thread-local"),
        ("int v;int f(){extern _Thread_local int v;return v;}", "conflicting thread-local"),
        ("_Thread_local int v;int f(){extern int v;return v;}", "conflicting thread-local"),
        ("_Thread_local int v;static int *p=&v;", "constant initializer"),
        ("__thread int a[5]; int *p=a+1;", "constant initializer"),
        ("static __thread int a[5]; _Thread_local void *s=&a;", "constant initializer"),
        ("extern __thread int v; int f(){static int *p=&v;return *p;}", "constant initializer"),
        ("struct Foo { _Thread_local int x; };", "typed fields"),
        ("typedef __thread int x;", "typedef declaration"),
        ("_Thread_local int m __attribute__((section(\"__DATA,__foo\")));", "invalid thread-local"),
        ("_Thread_local int v; extern int y __attribute__((alias(\"v\")));", "alias requires"),
        ("int f(_Thread_local int x){return x;}", "typed parameter"),
        ("int v __attribute__((section(\"__DATA,__thread_vars\")));", "section"),
        ("int v __attribute__((section(\"__DATA,__thread_data\")));", "section"),
        ("int v __attribute__((section(\"__DATA,__thread_bss\")));", "section"),
        ("_Thread_local int a[3000000];int b[3000000];", "static storage"),
        ("int f(void) __attribute__((alias(\"undefined\")));", "alias requires"),
        ("int a(int); int b(int) __attribute__((alias(\"a\")));", "alias requires"),
        ("int f(void) __attribute__((alias(\"g\"))); int g(void) __attribute__((alias(\"f\")));", "cyclic alias"),
        ("int f(void){return 0;} long g(int x) __attribute__((alias(\"f\")));", "alias requires"),
        ("int a; long b __attribute__((alias(\"a\")));", "alias requires"),
        ("int f(void){return 0;} int g(void) __attribute__((alias(\"f\"))){return 1;}", "alias requires"),
        ("int f(void){return 0;} int g(void) __attribute__((alias(\"f\"),section(\".a\")));", "alias requires"),
        ("static int x __attribute__((weak));", "weak linkage"),
        ("__attribute__((weak)) static int f(void){return 1;}", "weak linkage"),
        ("__attribute__((weak_import)) int n=1;", "weak linkage"),
        ("extern int a __attribute__((section(\"a\")));int a __attribute__((section(\"b\")));", "conflicting declaration attributes"),
        ("int n __attribute__((section(\"__DATA,__a,extra\")));", "Mach-O section name"),
        ("int n __attribute__((section(\"__TEXT,__bad\")));", "Mach-O section name"),
        ("int n __attribute__((section(\"abcdefghijklmnopq\")));", "Mach-O section name"),
        ('int n __attribute__((visibility("internal")));', "declaration attribute"),
        ('int n __attribute__((visibility()));', "declaration attribute"),
        ('int n __attribute__((visibility(1)));', "declaration attribute"),
        ('int n __attribute__((visibility("hidden"),visibility("default")));', "conflicting declaration attributes"),
        ('extern int n __attribute__((visibility("hidden")));'
         'int n __attribute__((visibility("default")));', "conflicting declaration attributes"),
        ("int n __attribute__((constructor));", "declaration attribute"),
        ("int f(void) __attribute__((destructor));", "declaration attribute"),
        ("void f(int) __attribute__((constructor));", "declaration attribute"),
        ("void f(void) __attribute__((constructor(100)));", "declaration attribute"),
        ("void f(void) __attribute__((destructor(65536)));", "declaration attribute"),
        ("void f(void) __attribute__((constructor(301),constructor(302)));", "conflicting declaration attributes"),
        ("void f(void) __attribute__((destructor(301)));"
         "void f(void) __attribute__((destructor(302)));", "conflicting declaration attributes"),
        ('int n __attribute__((section("__DATA,__mod_init_func")));', "section"),
        ("int n __attribute__((noinline));", "declaration attribute"),
        ("int n __attribute__((section(7)));", "declaration attribute"),
        ("int n __attribute__((section(\"\")));", "declaration attribute"),
        ("int v __asm__(\"\");", "assembler label"),
        ("int f(int) __asm__(\"bad name\");", "assembler label"),
        ("int f(int) __asm__(\"_foo\"); int f(int) __asm__(\"_bar\");", "conflicting declaration attributes"),
        ("static int f(void){static int x __asm__(\"_x\");return x;}", "assembler label"),
        ("int f(void){int hidden(int);return 0;} int g(void){return hidden(1);}", "unknown function"),
        ("int f(void){int pre(int);double pre(double);return 0;}", "conflicting function declarations"),
        ("int (*cb)(int); void *p; int main(void){p=cb;return !p;}", "incompatible"),
        ("int (*cb)(int); void *p; int main(void){cb=p;return !cb;}", "incompatible"),
        ("int (*cb)(int); void *p; int main(void){return cb==p;}", "invalid pointer"),
        ("int (*cb)(int); void *p; int main(void){return !!(1?cb:p);}", "incompatible"),
        ("int (*cb)(int); void *p; int main(void){cb=(int (*)(int))p;return !!cb;}", "incompatible"),
        ("void log(int,...) __attribute__((format(something,1,2)));", "declaration attribute"),
        ("void log(int,...) __attribute__((format(printf,0,1)));", "declaration attribute"),
        ("void log(int,...) __attribute__((format(scanf,1)));", "declaration attribute"),
        ("_Alignas(2) int x;", "invalid alignment"),
        ("extern _Alignas(16) int x; _Alignas(8) int x;", "invalid alignment"),
        ("_Alignas(16) extern int x; int x;", "invalid alignment"),
        ("_Alignas(3) int x;", "invalid alignment"),
        ("_Alignas(32) int x;", "invalid alignment"),
        ("_Alignas(int) double x;", "invalid alignment"),
        ("_Alignas(0) int f(void);", "invalid alignment"),
        ("int f(void){_Alignas(16) register int x;return 0;}", "invalid alignment"),
        ("struct A{_Alignas(16) int x:1;};", "invalid alignment"),
        ("struct A{_Alignas(3) int x;};", "invalid alignment"),
        ("int g(void){_Alignas(1) long x[2];return 1;}", "invalid alignment"),
        ("void f(void) __attribute__((aligned(16)));", "invalid alignment"),
        ("int f(void){ int local; void local(void); return 0; }", "duplicate name"),
        ("int f(void){ int local(int); int local; return 0; }", "duplicate name"),
        ("int f(void){int g(int); return g(1);} static int g(int a){return a;}", "conflicting function declarations"),
        ("typedef int F(int); int f(void){F a = 0;return 1;}", "incompatible"),
        ("int n __attribute__((aligned(3)));", "invalid alignment"),
        ("int n __attribute__((used);", "declaration attribute"),
        ("int n __attribute__((section(\"__DATA,__x\"))); int f(void) __attribute__((section(\"__DATA,__x\"))){return 1;}", "Mach-O section name"),
        ("const int a __attribute__((section(\"__TEXT,__x\")));int f(void) __attribute__((section(\"__TEXT,__x\"))){return 0;}", "Mach-O section name"),
        ("int x;int *const a __attribute__((section(\"__TEXT,__x\")))=&x;", "Mach-O section name"),
        ("int f(int x){return __builtin_choose_expr(x,1,2);}", "integer constant condition"),
        ("int f(){return __builtin_choose_expr(1,2);}", "integer constant condition"),
        ("int f(){return __builtin_choose_expr(1,2,3,4);}", "integer constant condition"),
        ("int f(){return __builtin_choose_expr(1,2,unknown);}", "unknown variable"),
        ("int f(){return __builtin_choose_expr(0.1,1,2);}", "integer constant condition"),
        ("int f(){return __builtin_types_compatible_p(int,1);}", "two type names"),
        ("int f(){return __builtin_types_compatible_p(int);}", "two type names"),
        ("int f(){return __builtin_types_compatible_p(int[0],int[]);}", "two type names"),
        ("int f(){return __builtin_constant_p(undeclared);}", "unknown variable"),
        ("int f(){return __builtin_constant_p(1,2);}", "number of arguments"),
        ("int f(){return __builtin_memcmp(1,2,3);}", "incompatible"),
        ("int f(){return __builtin_strlen(1);}", "incompatible"),
        ("int f(){return __builtin_memcpy(0,0,0)!=0 || memcpy(0,0,0)!=0;}", "unknown function"),
        ("int f(){__auto_type x=1;return x;}", "__auto_type"),
        ("int f(double x,int *r){return __builtin_add_overflow(x,1,r);}", "overflow builtin"),
        ("int f(int *r){return __builtin_sub_overflow(r,1,r);}", "overflow builtin"),
        ("int f(int *r){return __builtin_add_overflow(1,2,*r);}", "overflow builtin"),
        ("int f(unsigned *r){return __builtin_smul_overflow(1,2,r);}", "overflow builtin"),
        ("int f(const int *r){return __builtin_add_overflow(1,2,r);}", "overflow builtin"),
        ("int f(_Bool *r){return __builtin_add_overflow(1,2,r);}", "overflow builtin"),
        ("int f(_Atomic int *r){return __builtin_mul_overflow(1,2,r);}", "overflow builtin"),
        ("enum E{A}; int f(enum E *out){return __builtin_sub_overflow(1,2,out);}", "overflow builtin"),
        ("int f(int **p){return __builtin_mul_overflow(1,2,p);}", "overflow builtin"),
        ("int f(void){return __builtin_sub_overflow(1,2);}", "number of arguments"),
        ("int f(void){return __builtin_ffs(1,2);}", "number of arguments"),
        ("int a[__builtin_ctz(0)];", "array bound"),
        ("int a[__builtin_clzll(0)];", "array bound"),
        ("struct F{int a[];};", "flexible array"),
        ("union U{int n; int a[];};", "flexible array"),
        ("struct F{int n; int a[]; int m;};", "flexible array"),
        ("struct F{int n; int a[], b;};", "flexible array"),
        ("struct F{int :3; int a[];};", "flexible array"),
        ("struct F{int n; char data[];}; struct F x[2];", "flexible array"),
        ("struct F{int n; char data[];}; struct F x[]={{1},{2}};", "flexible array"),
        ("struct F{int n; char data[];}; typedef struct F FA[3];", "flexible array"),
        ("struct F{int n; char data[];}; int f(void){struct F a[3]; return 1;}", "flexible array"),
        ("struct F{int n; char data[];}; int f(int n){struct F a[n]; return 2;}", "flexible array"),
        ("struct F{int n; char data[];}; struct B{struct F x;};", "flexible array"),
        ("struct F{int n; char data[];}; union V{struct F x; int n;}; struct B{union V u;};", "flexible array"),
        ("struct F{int n; char data[];}; struct F x={1,{1}};", "flexible array"),
        ("struct F{int n; char data[];}; struct F x={.data=\"a\"};", "flexible array"),
        ("struct F{int n; char data[];}; int f(void){struct F x={1,{1}};return 1;}", "flexible array"),
        ("struct F{int n; char data[];}; int f(struct F *p){return sizeof p->data;}", "incomplete array"),
        ("struct F{int n; char data[];}; int f(void){return sizeof(struct F[2]);}", "flexible array"),
        ("struct F{int n; char data[];}; int a[sizeof(struct F[2])];", "flexible array"),
        ("struct F{int n; char data[];}; int a[_Alignof(struct F[2])];", "flexible array"),
        ("struct F{int n; char data[];}; struct F x={.data[0]=1};", "flexible array"),
        ("struct F{int n; char data[];}; struct F x={.n=1,2};", "flexible array"),
        ("struct F{int n; char data[];}; struct F x; int a[sizeof x.data];", "array bound"),
        ("struct F{int n; char tail[];}; int f(struct F p[]);", "flexible array"),
        ("int f(void); static int f(void){return 0;}", "conflicting function"),
        ("int f(void){return _Generic(1, float:2);}", "no matching association"),
        ("int f(void){return _Generic(1, int:2, signed:3);}", "duplicate or ambiguous"),
        ("int f(void){return _Generic(1, default:2, default:3);}", "duplicate or ambiguous"),
        ("int f(void){return _Generic(1, double:2, double:3, default:4);}", "duplicate or ambiguous"),
        ("typedef int *P; int f(void){return _Generic(2,P:1,int*:2,default:3);}", "duplicate or ambiguous"),
        ("enum A{A=9}; int f(void){return _Generic(3,int:1,enum A:2,unsigned:3);}", "duplicate or ambiguous"),
        ("struct A; int f(void){return _Generic(1, struct A:7,default:0);}", "complete object type"),
        ("int f(void){return _Generic(2, void:1, int:2);}", "complete object type"),
        ("int f(void){return _Generic(1,int:1,default:);}", "complete object type"),
        ("int f(void){return _Generic(1,);}", "complete object type"),
        ("int f(void){return _Generic(1,int:1, default:unknown);}", "unknown variable"),
        ("int f(void){return _Generic(1,int:1,default:*(3+5));}", "invalid pointer"),
        ("int f(void){return _Generic(1,int:1,default:1(2));}", "unknown function"),
        ("int f(void){return _Generic(1,int:1,default:3)=4;}", "modifiable lvalue"),
        ("int f(void){return _Generic(1);}", "complete object type"),
        ("int f(void){return _Generic(1,int 2);}", "complete object type"),
        ("int f(void){return _Generic(1,int:1, float:3;}", "complete object type"),
        ("int f(void){return _Generic(1,int[]:1, default:2);}", "complete object type"),
        ("int f(void){return _Generic(1,int[0]:1, default:2);}", "complete object type"),
        ("int f(int n){return _Generic(1,int[n]:1,default:2);}", "complete object type"),
        ("enum{K=_Generic(1,int:2,int:3)}; int x;", "duplicate or ambiguous"),
        ("_Static_assert(_Generic(2, double:1),\"bad\"); int x;", "no matching association"),
        ("int f(void){return _Generic((int (*)[])0,int(*)[2]:1,int(*)[3]:0);}", "duplicate or ambiguous"),
        ("int f(int(*p)[]){return sizeof *p;}", "incomplete array"),
        ("int f(int(*p)[]){return p[0][0];}", "incomplete array"),
        ("int f(int(*p)[]){return *(++p)[0];}", "incomplete array"),
        ("int f(int(*p)[],int(*q)[4]){return p-q;}", "invalid pointer"),
        ("int f(int (*p)[2]){int(*q)[3]=p;return 1;}", "incompatible"),
        ("int f(int (*p)[]){short (*q)[]=p;return 0;}", "incompatible"),
        ("typedef int(*A)(int (*)[]); typedef int(*B)(int (*)[2]);typedef int(*C)(int (*)[3]);int g(B b){C c=b;return 2;}", "incompatible"),
        ("int f(int (*)[]);int f(short (*)[3]);int n;", "conflicting function"),
        ("int f(const int (*p)[]){int (*q)[2]=p;return 0;}", "incompatible"),
        ("int f(int (*p)[3][]){return 0;}", "array bound"),
        ("int g(int (*)[]);int f(){return g((int *)0);}", "incompatible"),
        ("int f(int a[][]){return 0;}", "array bound"),
        ("int f(){extern int a;return a;} int main(){return a;}", "unknown variable"),
        ("int f(){{extern int a;}return a;}", "unknown variable"),
        ("int f(){extern int a=4;return a;}", "block-scope extern"),
        ("int f(){extern int a;int a=4;return a;}", "duplicate name"),
        ("int f(){extern int a;extern long a;return a;}", "conflicting declarations"),
        ("int f(){extern int a(int x){return x;}return a(1);}", "block-scope extern"),
        ("int f(){for(extern int a;a<1;a++);return 0;}", "automatic storage"),
        ("int f(){extern int g(void);return g();} int h(){return g();}", "unknown function"),
        ("int f(){extern int a;return a;}static int a=1;", "conflicting declarations"),
        ("int f(){extern int aa[4];return sizeof aa;}int g(){extern int aa[]; return sizeof aa;}", "incomplete array"),
        ("extern int aa[];int f(){extern int aa[4];return sizeof aa;}int g(){ return sizeof aa;}", "incomplete array"),
        ("int f(){extern int aa[];return sizeof aa;}int aa[9];", "incomplete array"),
        ("int f(){extern int aa[4];return sizeof aa;}extern int aa[];int g(){return sizeof aa;}", "incomplete array"),
        ("int f(){extern int aa[4]; return sizeof aa;}int g(){extern int aa[]; static int m=sizeof aa; return m;}", "constant initializer"),
        ("int f(){extern int *q; {extern int q[2];}return 0;}", "conflicting declarations"),
        ("int f(){return sizeof \"\\u\";}", "string escape"),
        ("int f(){return sizeof \"\\u01a\";}", "string escape"),
        ("int f(){return sizeof \"\\u00fg\";}", "string escape"),
        ("int f(){return sizeof \"\\u0041\";}", "string escape"),
        ("int f(){return sizeof \"\\u009f\";}", "string escape"),
        ("int f(){return sizeof \"\\ud800\";}", "string escape"),
        ("int f(){return sizeof \"\\U0000DFFF\";}", "string escape"),
        ("int f(){return sizeof \"\\U00110000\";}", "string escape"),
        ("int f(){return sizeof \"\\Uffffffff\";}", "string escape"),
        ("int x='\\u00ff';", "single byte character"),
        ("struct C{char a[sizeof(b)];}; char b[10];", "array bound"),
        ("extern char xs[]; typedef char S[sizeof(xs)];", "array bound"),
        ("struct Data{int b:2;}val;struct H{int count[sizeof(val.b)];};", "array bound"),
        ("int f(void){int b[2];return b[1];} struct C{int x[sizeof b];};", "array bound"),
        ("int arr[20]; struct C{int a[sizeof(arr.x)];};", "array bound"),
        ("void fn(void);struct C{int n[sizeof fn];};", "array bound"),
        ("int v[9]; int f(int n){int v[n];enum {N=sizeof v};return N;}", "integer constant expression"),
        ("int f(int ****const q){q=0;return 0;}", "modifiable lvalue"),
        ("int f(int ***const *q){*q=0;return 0;}", "modifiable lvalue"),
        ("int f(int ****p){const int ****r=p;return 0;}", "incompatible"),
        ("int f(int ****p){return sizeof &p;}", "invalid pointer"),
        ("int f(){char a[65537]={[0]=1};return a[2];}", "active designated"),
        ("int f(){char a[65536]={[0]=(char[]){[0]=7}[0]};return a[2];}", "active designated"),
        ("extern struct S o; int f(){return sizeof o;}", "incomplete struct"),
        ("int *p=(int[]){1,unknown};", "constant initializer"),
        ("int *p=(int[1]){1,2};", "excess array"),
        ("int *p=&(void){1};", "unsupported type"),
        ("int *p=(const int[]){7};", "unsupported type"),
        ("int *p=&(int){3}+2;", "constant initializer"),
        ("int *p=(int[]){[0-1]=7};", "designator"),
        ("int *p=(int[]){1,2} + 3;", "constant initializer"),
        ("int x=1;int *p=(int[]){1,x};", "constant initializer"),
        ("int n;int *p=(int[n]){3};", "constant array bound"),
        ("int *p=&(int){};", "constant initializer"),
        ("int *p=(int[6000000]){1};", "static storage limit"),
        ("int *p=&((int[]){3,4};", "constant initializer"),
        ("int *p=(int[]){4;", "constant initializer"),
        ("struct A{int x;union {int x;int y;};};int g;", "duplicate struct"),
        ("struct B{struct {int x;};struct {int x;};};int g;", "duplicate struct"),
        ("struct B{struct{union{int x;int z;};};int z;}; int g;", "duplicate struct"),
        ("struct S{const struct{int x;};};int f(struct S *s){s->x=1;return 0;}", "modifiable lvalue"),
        ("typedef int F(int);int f(F cb){return cb();}", "wrong number"),
        ("typedef int F(int); F f; int f(double x){return 0;}", "conflicting function"),
        ("typedef int F(int); F f[2];", "incompatible"),
        ("typedef enum Tag Tag; Tag object;", "previously defined enum"),
        ("typedef enum Token Token; int f(Token *p){return *p;}", "previously defined enum"),
        ("enum E; struct E {int x;}; int a;", "conflicting declaration of tag"),
        ("struct A;typedef enum A A;int x;", "conflicting declaration of tag"),
        ("int f(void){return sizeof(enum Missing);}", "previously defined enum"),
        ("_Float16 f(void){return 3.0f15;}", "invalid floating-point literal"),
        ("int x;_Static_assert(0,\"bad\");", "static assertion failed"),
        ("int x; _Static_assert((1-1));", "static assertion failed"),
        ("struct S { int a; _Static_assert(0,\"bad\"); }; int g;", "static assertion failed"),
        ("int f(){_Static_assert(0,\"bad\");return 0;}", "static assertion failed"),
        ("int f(int n){_Static_assert(n>0,\"positive\");return n;}", "in static assertion"),
        ("_Static_assert(1,0);int x;", "in static assertion"),
        ("_Static_assert(1 < 2,\"bad\"; int x;", "in static assertion"),
        ("int f(void) { _Static_assert(1/0);return 1;}", "in static assertion"),
        ("_Pragma(\"pack(3)\") int x;", "preprocessor directive"),
        ("_Pragma(message) int x;", "preprocessor directive"),
        ("_Pragma(\"once\" int x;", "preprocessor directive"),
        ("#include <stdatomic.h>\nint f(int *p){return atomic_load(p);}", "incompatible"),
        ("#include <stdatomic.h>\nvoid f(const atomic_int *p){atomic_store(p,1);}", "modifiable lvalue"),
        ("#include <stdatomic.h>\nvoid f(atomic_int *p,long *e){atomic_compare_exchange_strong(p,e,2);}", "incompatible"),
        ("#include <stdatomic.h>\nint f(atomic_int *p){return atomic_load_explicit(p,\"x\");}", "incompatible"),
        ("#include <stdatomic.h>\nint f(atomic_int *p){int *x=p;return *x;}", "incompatible"),
        ("int f(_Atomic int *p){return *p/=2;}", "incompatible"),
        ("int f(void){_Atomic(float) f;return 0;}", "incompatible"),
        ("int f(void){int * _Atomic p;return 0;}", "incompatible"),
        ("struct M{_Atomic int x:3;};int v;", "bit-field"),
        ("int f(void){return __atomic_load_n(1,0);}", "incompatible"),
        ("int f(void){float a; return __atomic_load_n(&a,0);}", "incompatible"),
        ("int f(void){_Atomic int a; return __atomic_load_n(&a,0);}", "incompatible"),
        ("int f(void){const int a=3; __atomic_store_n(&a,1,0);return a;}", "modifiable lvalue"),
        ("int f(void){int a=0;short e=0;return __atomic_compare_exchange_n(&a,&e,1,0,0,0);}", "incompatible"),
        ("int f(void){_Bool a=0;return __atomic_fetch_add(&a,1,0);}", "incompatible"),
        ("int f(void){int *p;__atomic_store_n(&p,7,0);return 0;}", "incompatible"),
        ("int f(void){int v;return __atomic_fetch_xor(&v,1);}", "wrong number"),
        ("int f(void){int v;return __atomic_exchange_n(&v,1,&v);}", "incompatible"),
        ("int f(void){const char lock=0;__atomic_clear(&lock,3);return 0;}", "modifiable lvalue"),
        ("int f(void){int arr[2];return __atomic_load_n(&arr,5)!=0;}", "incompatible"),
        ("struct A{int a;};int f(void){struct A a;return __atomic_load_n(&a,0);}", "incompatible"),
        ("int f(void){return __metalc_atomic_cas(1);}", "wrong number"),
        ("int f(void){_Atomic(const int) x;return 1;}", "incompatible"),
        ("inline int a;", "inline requires"),
        ("extern inline int b[3];", "inline requires"),
        ("inline int f(){return missing;}", "unknown variable"),
        ("inline int f(){return 1;} inline int f(){return 2;}", "duplicate function"),
        ("int (f)(int); int f(long x){return 1;}", "conflicting"),
        ("int f(){int (x),x;return x;}", "duplicate name"),
        ("int f(){return _Alignof(void);}", "incompatible"),
        ("int f(){return _Alignof(int[0]);}", "array bound"),
        ("int f(){return _Alignof(struct Incomplete);}", "incompatible"),
        ("int f(){return __builtin_offsetof(int,x);}", "offsetof"),
        ("struct S{int x:5;};int i=__builtin_offsetof(struct S,x);", "bit-field"),
        ("struct S{int x;};int i=__builtin_offsetof(struct S,x[1]);", "offsetof"),
        ("struct S{int x;};int i=__builtin_offsetof(struct S,no);", "unknown struct or union field"),
        ("struct S{int x[2];};enum{N=__builtin_offsetof(struct S,x[-1])};int i;", "offsetof"),
        ("struct S{int x;};enum{N=__builtin_offsetof(struct S,x.y)};int i;", "offsetof"),
        ("typedef struct{int x;} T;int f(int T){return __builtin_offsetof(T,x);}", "offsetof"),
        ("struct S{int x[2];};enum{N=1};int f(int N){return __builtin_offsetof(struct S,x[N]);}", "array bound"),
        ("struct S{int x[2];};int f(){return __builtin_offsetof(struct S,x[0x100000000UL]);}", "offsetof"),
        ("int (*f)(int);int test(){return (unsigned)f;}", "incompatible"),
        ("int f(){return __builtin_offsetof(", "offsetof"),
        ("int f(register int n){return *&n;}", "register variable"),
        ("int f(){register int n=2;int *p=&n;return *p;}", "register variable"),
        ("int f(){register int a[3];return !!&a;}", "register variable"),
        ("int f(){int m[2][3]; int (*p)[2]=m;return 0;}", "incompatible"),
        ("int f(){int m[2][3]; int **p=m;return 0;}", "incompatible"),
        ("int f(){int m[2][3]; m[0]=m[1];return 0;}", "modifiable lvalue"),
        ("int m[2][3];int (*p)[3]=&m;", "incompatible"),
        ("int m[2][3];int *p=&m[0];", "incompatible"),
        ("int m[2][3];int *p=&m[2][0];", "constant initializer"),
        ("int m[2][3];int *p=&m[0][4];", "constant initializer"),
        ("int m[2][3];int (*p)[3]=m+3;", "constant initializer"),
        ("int m[2][3];int f(){const int (*p)[3]=m; return p[0][0]++;}", "modifiable lvalue"),
        ("int f(int m[][3]);int f(int m[][4]){return **m;}", "conflicting"),
        ("int f(int (*p)[3]);int f(int (*p)[2]){return **p;}", "conflicting"),
        ("int f(int *n){int m[3][n];return sizeof m;}", "array bound"),
        ("int f(int n){int m[3][n]={{0}};return sizeof m;}", "cannot have an initializer"),
        ("int f(int n){goto bad; int (*p)[n]; bad: return 0;}", "jump enters"),
        ("int f(int n){switch(n) {int (*p)[n]; case 1: ;}return 0;}", "jump enters"),
        ("int f(int n, int a[3][*]){return 0;}", "array bound"),
        ("int f(int n, int(*p)[*]){return 0;}", "array bound"),
        ("int x; int (*p)[x];", "array bound"),
        ("int f(int n,int (*p)[n]){int (**bad)[4]=p;return 0;}", "incompatible"),
        ("int f(int n,int (*a)[3][n],int (*b)[4][n]){return a==b;}", "invalid pointer operation"),
        ("int f(int n,int a[][n][3]);int f(int n,int a[][n][4]);", "conflicting function"),
        ("int f(int n,int a[][n][missing]);", "unknown variable"),
        ("int f(int n,int (*p)[n][missing]);", "unknown variable"),
        ("int f(float n,int (*p)[n]);", "array bound"),
        ("int f(int *n,int a[][*][n]);", "array bound"),
        ("int f(int n){int a[n][0];return 1;}", "array bound"),
        ("int f(int n){int a[2][n][3];return sizeof(int[n][0]);}", "array bound"),
        ("int f(int n){return sizeof(int[n][1.5]);}", "array bound"),
        ("int f(int n){return sizeof(int[n][1,2]);}", "array bound"),
        ("int f(void){return sizeof(int(*)[0]);}", "array bound"),
        ("int f(int n){return sizeof(int(*)[n][missing]);}", "unknown variable"),
        ("int f(int n){return sizeof(int(*)[n++][(void)0]);}", "array bound"),
        ("int f(int n, void *p){return ((int(*)[n,2])p)[2][3];}", "array bound"),
        ("int f(int n, void *p){return ((int(*)[1+n][p])p)[2][3][4];}", "array bound"),
        ("int f(int n, void *p){return ((int(*)[n][*])p)[2][3][4];}", "integer expression"),
        ("int f(int n){return sizeof(int[n][n][n][n][n][n][n][n][n]);}", "array row type limit exceeded"),
        ("int f(int n){return sizeof(int[n]){1};}", "cannot have an initializer"),
        ("int f(int n){int a[][n];return 0;}", "array bound"),
        ("int f(int n){int (*p)[n];return sizeof p[2][n] + n[0];}", "invalid pointer operation"),
        ("int f(int n){int v[3][n];static int a[sizeof *v];return 0;}", "array bound"),
        ("int f(int n){int v[3][n];enum{X=sizeof *v};return 0;}", "integer constant expression"),
        ("int f(int n,int b[2][n],int (*p)[static n]);", "expected an integer expression"),
        ("int f(){return sizeof(int[4][0]);}", "array bound"),
        ("int m[2][33554433];", "row type limit"),
        ("int (*p)[0];", "array bound"),
        ("int f(){int (*p)[1];int (**q)[2]=&p;return 1;}", "incompatible"),
        ("int m[][3]={{1,2,3,4}};", "array initializer"),
        ("int m[3][2]={[2][2]=1};", "designator"),
        ("int m[1][1][1][1][1][1][1][1][1];", "row type limit"),
        ("union T{int x;}; struct T s;", "tag"),
        ("struct T{int x;}; union T s;", "tag"),
        ("union T{int x;int x;};int main(){return 0;}", "duplicate"),
        ("union T{int x;int y;};union T t={1,2};", "initializer"),
        ("union T{int x;int y;};int f(){union T t={.bad=1};return t.x;}", "unknown struct or union field"),
        ("union T{const int x;int y;};int f(union T a,union T b){a=b;return 0;}", "modifiable lvalue"),
        ("union T{int value;};struct U{int value;};int f(){union T x;struct U y; x=y; return 0;}", "compatible struct or union"),
        ("int f(float f){return (int *)(double)f!=0;}", "incompatible"),
        ("int f(void *p){return (double)p;}", "incompatible"),
        ("int f(){return (int){};}", "initializer"),
        ("int f(){return (int){1,2};}", "initializer"),
        ("int f(){return (void){1};}", "incompatible"),
        ("int f(){return ++(const int){7};}", "modifiable"),
        ("int f(){return (int[1]){1,2}[0];}", "initializer"),
        ("int f(){return (int[]){[-1]=3}[0];}", "designator"),
        ("int f(){return (int[4]){[4]=3}[0];}", "designator"),
        ("int f(int n){return (int[n]){1}[0];}", "array bound"),
        ("int f(){return (char[2]){\"abc\"}[0];}", "initializer"),
        ("int f(){return sizeof(int[]);}", "incomplete"),
        ("int f(){return (int[131073]){1}[0];}", "524288"),
        ("int f(){int a[131072]={(int){1}};return a[0];}", "524288"),
        ("struct S; int f(){return (struct S){0}.x;}", "incomplete"),
        ("struct S{int x;};int f(){return (struct S){.bad=2}.x;}", "unknown"),
        ("struct S{int x;};int f(){return (struct S){.x=2,3}.x;}", "initializer"),
        ("int f(){return (int){1);}", "unmatched brace"),
        ("int f(){return " + "(int){"*65 + "1" + "}"*65 + ";}", "nesting limit"),
        ("#include <math.h>\nint f(){return fpclassify(2);}", "incompatible"),
        ("#include <math.h>\nint f(int *p){return signbit(p);}", "incompatible"),
        ("double v=1.1.1;", "literal"),
        ("float v=1.e+;", "literal"),
        ("float v=0x1.4;", "literal"),
        ("float v=0x.p2;", "literal"),
        ("float v=1.0ff;", "literal"),
        ("float v=1.fL;", "literal"),
        ("float v=1f;", "literal"),
        ("double v=0x1p;", "literal"),
        ("double v=0x1p+2u;", "literal"),
        ("int f(double x){return ~x;}", "incompatible"),
        ("int f(float x){return 1&x;}", "incompatible"),
        ("int f(double x){return 4%x;}", "incompatible"),
        ("int f(double x){return x<<1;}", "incompatible"),
        ("int f(float x){x>>=2;return 0;}", "incompatible"),
        ("int f(int *p){return p[0.5];}", "invalid pointer"),
        ("int f(int *p){return p==0.0;}", "invalid pointer"),
        ("int f(int *p){return (double)p;}", "incompatible"),
        ("int *f(){return (int*)0.0;}", "incompatible"),
        ("int f(float x){switch(x){case 1:return 1;}return 0;}", "switch"),
        ("int f(double n){int a[n];return 0;}", "array"),
        ("int a[4.0];", "array"),
        ("enum E{A=1.5};", "constant"),
        ("struct S{float x:1;};", "bit-field"),
        ("long float v;", "type"),
        ("unsigned double v;", "type"),
        ("long long double v;", "type"),
        ("float double v;", "type"),
        ("int v=(int)1e300;", "initializer"),
        ("int v=(int)(0.0/0.0);", "initializer"),
        ("#include <stdarg.h>\nfloat f(int x, ...){va_list a;va_start(a,x);return va_arg(a,float);}", "va_arg"),
        ('struct S{int a:0;};int x;', 'bit-field'),
        ('struct S{int a:-1;};int x;', 'bit-field'),
        ('struct S{int a:33;};int x;', 'bit-field'),
        ('struct S{unsigned long a:65;};int x;', 'bit-field'),
        ('struct S{_Bool a:2;};int x;', 'bit-field'),
        ('struct S{int a:0x100000001UL;};int x;', 'bit-field'),
        ('struct S{int a:1/0;};int x;', 'bit-field'),
        ('int n; struct S{int a:n;};', 'bit-field'),
        ('struct S{int *p:1;};int x;', 'bit-field'),
        ('struct S{int a[1]:1;};int x;', 'bit-field'),
        ('struct S{int x:1;int x:2;};int x;', 'duplicate struct or union field'),
        ('struct A{int x;};struct S{struct A a:4;};int x;', 'bit-field'),
        ('struct S{int a:3;};struct S t;int *p=&t.a;', 'bit-field'),
        ('struct S{int a:3;};struct S t;int n=sizeof t.a;', 'bit-field'),
        ('struct S{int a:3;}; int f(struct S s){return sizeof(s.a);}', 'bit-field'),
        ('struct S{int a:3;}; int *f(struct S *s){return &s->a;}', 'bit-field'),
        ('struct S{int a:3;}; int f(const struct S *s){return ++s->a;}', 'modifiable lvalue'),
        ('struct S{const int a:3;}; int f(struct S s){return s.a=2;}', 'modifiable lvalue'),
        ('struct S{int a:3;};struct S get(void); int f(void){return get().a=1;}', 'modifiable lvalue'),
        ('struct S{int a:1;int :6;int b:1;};struct S s={0,1,0};', 'array initializer'),
        ('struct S{int a:3;};struct S t;int f(){int a[sizeof t.a];return 0;}', 'bit-field'),
        ('struct S{int a:3;};struct S t;int f(){switch(1){case sizeof t.a:return 0;}}', 'bit-field'),
        ("int f(int n,int a[*]){return *a;}", "array bound"),
        ("int f(int n,int a[static *]);int x;", "array bound"),
        ("int f(int n,int a[const static *]);int x;", "array bound"),
        ("int f(int n,int a[static]);int x;", "array bound"),
        ("int f(int *n,int a[n]);int x;", "array bound"),
        ("int x=1; int read(int *p,int data[p]);", "array bound"),
        ("int x=1; int read(int n,int data[n]); int read(int m,int data[bad]); int read(int n,int *p){return *p;}", "unknown variable"),
        ("int read(int n, int data[later(n)]); int later(int);", "unknown function"),
        ("int read(int n, int data[last]); int last;", "unknown variable"),
        ("int read(int n, int data[0]);", "array bound"),
        ("int body(void){int *n; extern int f(int a[n]); return 0;}", "array bound"),
        ("int body(void){int n; int f(int a[bad]); return 0;}", "unknown variable"),
        ("int body(void){int n; int f(int a[0]); return 0;}", "array bound"),
        ("int body(void){int n; int f(int a[n],int b[a]); return 0;}", "array bound"),
        ("int body(void){int n; int f(int a[n],int b[n]); return a[0];}", "unknown variable"),
        ("int x=1; int bad(int n,int a[n],int b[absent(n)]);", "unknown function"),
        ("int x=1; int read(int n,int a[n]); int read(int n,int a[n++],int b[n]);", "conflicting function"),
        ("int x=0; int a(int n, int [n]); int b(int n,int p[n],int [p]);", "array bound"),
        ("int x=0; int world(void){extern int g(int arr[kk]);return 4;} int kk;", "unknown variable"),
        ("int f(int *n,int a[n]){return 0;}", "array bound"),
        ("int f(int a[n], int n);int x;", "unknown variable"),
        ("int f(int a[n], int n){return 1;}", "unknown variable"),
        ("int f(int n,int a[n+]);int x;", "expected an integer"),
        ("int f(int n,int a[n+]){return *a;}", "expected an integer"),
        ('int f(int n){int a[n]= {0};return 0;}', 'cannot have an initializer'),
        ('int f(int n){int a[n][];return 0;}', 'array bound'),
        ('int f(int n){int a[&n];return 0;}', 'array bound'),
        ('int f(void); int x(void){int a[(void)f()];return 0;}', 'array bound'),
        ('int f(int n){goto L; int a[n]; L: return n;}', 'jump enters'),
        ('int f(int n){goto L; { int a[n]; L: return n; }}', 'jump enters'),
        ('int f(int n){{int a[n]; goto L;} { int b[n]; L:return n;}}', 'jump enters'),
        ('int f(int n){int a[n];goto L; int b[n]; L: return n;}', 'jump enters'),
        ('int f(int n){goto L; for(int a[n];n;--n) { L: return n; } return 0;}', 'jump enters'),
        ('int f(int n){switch(n){int a[n];case 1:return n;}}', 'jump enters'),
        ('int f(int n){switch(n){case 1: {int a[n];default: return n;}}}', 'jump enters'),
        ('int f(int n){int a[n];static int b[sizeof a];return 0;}', 'array bound'),
        ('int f(int n){int a[n];static int b = sizeof a;return b;}', 'constant initializer'),
        ('int f(int n){int a[n];int b[] = {[sizeof a]=1}; return 0;}', 'designator'),
        ('int f(int n){int a[n];switch(n){case sizeof a:return 1;} return 0;}', 'expression for case'),
        ('int f(int n){int a[n];a=0;return 0;}', 'modifiable lvalue'),
        ('int f(int n){int a[n];int **b=&a;return 0;}', 'incompatible'),
        ('int f(int n){int a[n];return sizeof(a) + missing;}', 'unknown variable'),
        ('int x(int n){int b[0*5];return n;}', 'array bound'),
        ('int x(int n){int b[sizeof n - sizeof n];return n;}', 'array bound'),
        ('int x(int n){int b[1/0];return n;}', 'array bound'),
        ('int x(int n){int b[2+];return n;}', 'array bound'),
        ('int x(int n){int b[n,4];return n;}', 'array bound'),
        ('int x(int n){int b[n;return n;}', 'array bound'),
        ('int x(int n){int b[n];int *z = b; static int *p=b;return n;}', 'constant initializer'),
        ('int (*x)(int); long f(int); int g(void){x=f;return 0;}', 'incompatible'),
        ('int (*tbl[2])(int); int g(void){return tbl[0](1,2);}', 'wrong number'),
        ('int (*const x)(int)=0; int g(void){x=0;return 0;}', 'modifiable lvalue'),
        ('int f(void); int (*ptr)(int)=f;', 'incompatible'),
        ('int x(void); int (*bad[2])(void)={x,&bad};','incompatible'),
        ('int (*p)(int); int f(int (*const cb)(int)){cb=p;return 0;}', 'modifiable lvalue'),
        ('void (*p)(int); int f(){return sizeof *p;}','incompatible'),
        ("int (*x)(" + ",".join(["int"] * 33) + ");", "32 parameters"),
        ('int (*x)(int,);','typed parameter'),
        ('int (*x)(void,int);','typed parameter'),
        ('int (*restrict x)(int);','function pointer declaration'),
        ('int (*x[1])(int); int f(){return x(2);}', 'unknown function'),
        ('int (*f)(int); int f(int);', 'conflicting declarations'),
        ('int (*p)(int); int (*p)(long);', 'conflicting declarations'),
        ('int (*p)(int); int (*p)(int,...);', 'conflicting declarations'),
        ('int (*p)(int); int test(){return ((void (*)(int))p)(2);}', 'return value'),
        ('int (*p)(int); int test(){return ((int (*)(int))1.0)(2);}', 'incompatible'),
        ('int (*p)(int); int test(){return ((int (*)(int))&p)(2);}', 'incompatible'),
        ('int (*p)(int); int test(){return ((int (*)(int))p)(2,3);}', 'wrong number'),
        ('int (*f)(int', 'matching parentheses'),
        ('int (*f', 'function pointer declaration'),
        ('int (*f[', 'positive constant'),
        ('typedef int (*F)(int); long g(int); F f=g;', "incompatible"),
        ('typedef int (*F)(int); int g(long); int test(){F f=&g;return f(4);}', "incompatible"),
        ('typedef int (*F)(int, ...); int g(int); F f=g;', "incompatible"),
        ('typedef int (*F)(int); int test(F f){return f();}', "wrong number"),
        ('typedef int (*F)(int); int test(F f){return (*f)(1,2);}', "wrong number"),
        ('typedef int (*F)(int *); int test(F f){return f(4);}', "incompatible"),
        ('typedef int (*F)(int); int g(int); void *p=g;', "incompatible"),
        ('typedef int (*F)(int); int g(int); F f=(void *)g;', "constant initializer"),
        ('typedef int (*F)(int); int test(void *p){F f=p; return !!f;}', "incompatible"),
        ('typedef int (*F)(int); int test(F f){return f==(void*)1;}', "pointer operation"),
        ('typedef int (*F)(int); int test(F f,void *p){return f==p;}', "invalid pointer"),
        ('typedef int (*F)(int); int test(F f,void *p){return !!(1?f:p);}', "incompatible"),
        ('typedef int (*F)(int); int test(F f){return !!(f+1);}', "invalid pointer"),
        ('typedef int (*F)(int); int test(F f){f++;return 0;}', "invalid pointer"),
        ('typedef int (*F)(int); int test(F f){return f-f;}', "invalid pointer"),
        ('typedef int (*F)(int); int test(F f){return f<f;}', "invalid pointer"),
        ('typedef int (*F)(int); int test(F f){return sizeof *f;}', "incompatible"),
        ('int g(int); int test(){return sizeof g;}', "incompatible"),
        ('int g(int); int test(){g=0; return 0;}', "modifiable lvalue"),
        ('typedef int (*F)(int); int test(F f){*f=0;return 0;}', "modifiable lvalue"),
        ('typedef int (*F)(int); int test(const F f){f=0;return 0;}', "modifiable lvalue"),
        ('typedef int (*F)(int); restrict F value;', "incompatible"),
        ('typedef int (*restrict F)(int); int x;', "typedef declaration"),
        ('typedef int (*F)(int a,int a); int x;', "duplicate name"),
        ('typedef int (*F)(...); int x;', "typed parameter"),
        ('typedef int (*F)(int,void); int x;', "typed parameter"),
        ('typedef int (*F)(int); typedef int (*F)(void); int x;', "conflicting declaration"),
        ('typedef int (*F)(int); int a; F b=&a;', "incompatible"),
        ('typedef int (*F)(int); int g(int); F f=g+1;', "constant initializer"),
        ('int g(int); int test(){ int g=1; return g(2);}', "unknown function"),
        ('int g(int); int test(){return (g(2))(2);}', "unknown function"),
        ("int a[2]={[2]=1};", "designator"),
        ("int a[]={[-1]=1};", "designator"),
        ("int a[]={[1ULL<<32]=1};", "designator"),
        ("int a[]={[1/0]=3};", "designator"),
        ("int a[3]={[1]2};", "designator"),
        ("int a[3]={.field=2};", "designator"),
        ("int a[3]={[0][1]=2};", "designator"),
        ("int a[3]={[0]=3,[2]=2,4};", "array initializer"),
        ("struct P{int x;};struct P a={.y=1};", "unknown struct or union field"),
        ("struct P{int x;};struct P a={[0]=1};", "designator"),
        ("struct P{int x;};struct P a={.x.y=1};", "designator"),
        ("struct P{int x;};struct P a={.x=1,2};", "array initializer"),
        ("int f(int n){int a[]={[n]=3}; return 0;}", "designator"),
        ("int f(int n){static int a[]={[n]=3}; return 0;}", "designator"),
        ("int f(){int a[4]={[4]=1}; return 0;}", "designator"),
        ("int f(){char a[]={[524288]=1};return 0;}", "524288 bytes"),
        ("int f(){char a[]={[524287]=1,2};return 0;}", "524288 bytes"),
        ("int f(){int a[3]={[1]=1,[2]=2,3};return 0;}", "array initializer"),
        ("struct S{int a[2];};int f(){struct S x={.a[2]=1};return 0;}", "designator"),
        ("int f(){goto ;}", "expected an identifier"),
        ("int f(){goto missing;}", ":1:14: error: goto refers to an undefined label"),
        ("int f(){goto x;} int g(){x:return 1;}", "undefined label"),
        ("int f(){x:; {x:;} return 0;}", "duplicate statement label"),
        ("int f(){x:}", "expected a statement"),
        ("int f(){x: int y; return y;}", "expected a statement"),
        ("int f(){goto x x: return 0;}", "expected ';'"),
        ("int f(){goto *p;}", "expected an identifier"),
        ("int f(){__func__[0]='x';}", "modifiable lvalue"),
        ("char *f(){return __func__;}", "return value"),
        ("const char *name=__func__;", "constant initializer"),
        ("int f(){return __builtin_bswap32(1,2);}", "number of arguments"),
        ("int f(){return __builtin_bswap64();}", "expected an integer expression"),
        ("int f(int *p){return __builtin_bswap16(p);}", "incompatible"),
        ("unsigned x=__builtin_bswap32(1,2);", "constant initializer"),
        ("enum {X=__builtin_bswap16(1,2)}; int a;", "integer constant expression"),
        ("int f(...);", "typed parameter"),
        ("int f(int,...,int);", "matching parentheses"),
        ("int f(int,..);", "typed parameter"),
        ("int f(int, . . .);", "typed parameter"),
        ("typedef int (*P)(); typedef int (*Q)(int); P *read(Q const *q) { return q; }", "return value"),
        ("typedef int (*P)(); typedef int (*Q)(int); P *read(Q volatile *q) { return q; }", "return value"),
        ("typedef int (*P)(); typedef int (*Q)(int); P const **read(Q **q) { return q; }", "return value"),
        ("typedef int (*P)(); typedef int (*Q)(int); int f(P const *p); int f(Q *q);", "conflicting function"),
        ("typedef int (*P)(); typedef int (*Q)(int); int f(P const *p,Q *q){return (*(1?p:q)=*q)(1);}", "modifiable lvalue"),
        ("typedef int (*P)(); typedef int (*Q)(int); int f(P **p,Q *q){return (p==q);}", "pointer operation"),
        ("int f(a){return a;}", "identifier list"),
        ("int f(a);", "identifier list"),
        ("int f(a,b) int a; {return a+b;}", "identifier list"),
        ("int f(a,b) int a, c;int b; {return a;}", "identifier list"),
        ("int f(a,a) int a; {return a;}", "duplicate name"),
        ("int f(x,y) int x;float y;int y; {return x;}", "duplicate name"),
        ("int f(a) int a = 2; {return a;}", "identifier list"),
        ("int f(a) static int a; {return a;}", "identifier list"),
        ("int f(a) extern int a; {return a;}", "identifier list"),
        ("int f(a) void a; {return 0;}", "typed parameter"),
        ("typedef int T; int f(a,T) int a; int T; {return a;}", "identifier list"),
        ("int f(a,b) int a;float b; int; {return a;}", "identifier list"),
        ("int f(a,) int a; {return a;}", "identifier list"),
        ("int f(a,b) int a,b { return a; }", "identifier list"),
        ("int f(int a) int a; {return a;}", "function body"),
        ("int f(float); int f(x) float x; {return x;}", "conflicting function"),
        ("int f(char);int f(x) char x; {return x;}", "conflicting function"),
        ("int f(int,...);int f(x) int x; {return x;}", "conflicting function"),
        ("int f(x) int x; {return x;} int f(double);", "conflicting function"),
        ("int f(x) register short x; {return *&x;}", "register variable"),
        ("int f(x) const float x;{x=4; return x;}", "modifiable lvalue"),
        ("int f(x) int x; {return x;} int f(y) int y; {return y;}", "duplicate function"),
        ("int f(x,y) int x[0],y; {return y;}", "positive constant array bound"),
        ("int f(x,y) int x[*],y; {return y;}", "positive constant array bound"),
        ("int f(a,b) int a;int b; {return a;} int x=;", "constant initializer"),
        ("int f(a,b) int a;int b; {return a;} int g(int x,x) {return 0;}", "typed parameter"),
        ("int x, f(a) int a; {return a;}", "stand alone"),
        ("int wrapper(void){int f(a) int a; {return a;} return 0;}", "block-scope extern"),
        ("int f(a) auto int a;{return a;}", "identifier list"),
        ("int f();int f(float);", "conflicting function"),
        ("int f(char x); int f();", "conflicting function"),
        ("int f(); int f(_Bool x);", "conflicting function"),
        ("int f(); int f(int,...);", "conflicting function"),
        ("int f(); int f(short x){return x;}", "conflicting function"),
        ("int f(float);int (*p)()=f;", "incompatible"),
        ("int f(int,...);int main(void){int (*p)()=f;return p(0);}", "incompatible"),
        ("int f(void);int main(void){return f(1);}", "wrong number of arguments"),
        ("int f(); int f(int);int main(void){return f();}", "wrong number of arguments"),
        ("int f(int); int f(); int main(void){return f(1,2);}", "wrong number of arguments"),
        ("int use(int cb(float));int use(int cb());", "conflicting function"),
        ("int use(int cb(int));int use(int cb());int a(float);int main(void){return use(a);}", "incompatible"),
        ("int f(int()) {return 0;}", "named parameters"),
        ("int h(void cb(void),int cb){return 1;}", "duplicate name"),
        ("typedef int (*Old)(); typedef int (*Foo)(int,...); int h(Old *p,Foo *q){return p==q;}", "pointer operation"),
        ("int (*f)(); int (*g)(int);int main(void){return (1?f:g)();}", "wrong number of arguments"),
        ("typedef int F(); int f(F fn(int));", "invalid function pointer"),
        ("typedef int A[2]; int f(A fn(int));", "invalid function pointer"),
        ("int f() {return 1;} int f(int);", "conflicting function"),
        ("int f() {return 1;} int g(void){return f(2);}", "wrong number of arguments"),
        ("int f(); int f(int); int f(unsigned);", "conflicting function"),
        ("int f(int,...); int f(int);", "conflicting function"),
        ("int f(int); int f(int,...);", "conflicting function"),
        ("int f(int,...); int test(){return f();}", "wrong number of arguments"),
        ("int f(int,int,...); int test(){return f(1);}", "wrong number of arguments"),
        ("int f(int,...); int test(){return f(1,(void)1);}", "incompatible"),
        ("int f(int,...); int test(){return f(" + "1," * 128 + "1);}", "nesting limit"),
        (va + "int f(int n){va_list ap; va_start(ap,n); return 0;}", "last named parameter"),
        (va + "int f(int a,int n,...){va_list ap; va_start(ap,a);return 0;}", "last named parameter"),
        (va + "int f(int n,...){va_list ap; {int n=0; va_start(ap,n);}return 0;}", "last named parameter"),
        (va + "int f(int n,...){va_list ap; va_start(ap,n+1);return 0;}", "matching parentheses"),
        (va + "int f(int n,...){va_list ap; return va_arg(ap,char);}", "va_arg requires"),
        (va + "int f(int n,...){va_list ap; return va_arg(ap,unsigned short);}", "va_arg requires"),
        (va + "int f(int n,...){va_list ap; return va_arg(ap,void);}", "va_arg requires"),
        (va + "int f(int n,...){va_list ap; return va_arg(ap,struct Missing);}", "va_arg requires"),
        (va + "int f(int n,...){return va_arg(n,int);}", "va_arg requires"),
        (va + "int f(int n,...){const va_list ap=0; return va_arg(ap,int);}", "va_arg requires"),
        (va + "int f(int n,...){va_list ap; return va_arg(ap + 1,int);}", "va_arg requires"),
        (va + "int f(int n,...){va_list ap; va_arg(ap,int)=3; return 0;}", "modifiable lvalue"),
        (va + "int f(int n,...){va_list ap; int *p = &va_arg(ap,int); return 0;}", "invalid pointer"),
        ("volatile int a; extern int a;", "conflicting declarations"),
        ("extern const volatile char data[]; const char data[2];", "conflicting declarations"),
        ("int f(volatile int *); int f(int *);", "conflicting function"),
        ("int f(int *volatile *); int f(int **);", "conflicting function"),
        ("volatile int *f(void); int *f(void);", "conflicting function"),
        ("int f(volatile void);", "typed parameter"),
        ("volatile void x;", "incompatible"),
        ("int f(){volatile const int x=0; return ++x;}", "modifiable lvalue"),
        ("int f(int *const volatile p){return *p++;}", "modifiable lvalue"),
        ("int f(int *volatile const p){return *p++;}", "modifiable lvalue"),
        ("int f(volatile const int *p){return --*p;}", "modifiable lvalue"),
        ("int f(int *const volatile *p){return *(*p)++;}", "modifiable lvalue"),
        ("int *f(volatile int *p){return p;}", "return value"),
        ("int *f(int n,volatile int *p,int *q){return n?p:q;}", "return value"),
        ("const int *f(int n,volatile int *p,const int *q){return n?p:q;}", "return value"),
        ("const void *f(int n,volatile int *p,void *q){return n?p:q;}", "return value"),
        ("volatile void *f(int n,volatile int *p,const void *q){return n?p:q;}", "return value"),
        ("int *f(int n,volatile int *p){return n?p:(void *)0;}", "return value"),
        ("int f(int **p, volatile int **q){return p==q;}", "pointer"),
        ("int f(volatile int *p){int **q; *q=p;}", "incompatible"),
        ("void set(int *); void f(volatile int *p){set(p);}", "incompatible"),
        ("volatile int a; int *p=&a;", "incompatible"),
        ("volatile int a; int f(){static int *p=&a;}", "incompatible"),
        ("struct T {int a[2];}; volatile struct T s; int *p=&s.a[0];", "incompatible"),
        ("struct T {int *p;}; int **f(volatile struct T *s){return &s->p;}", "return value"),
        ("struct T {int *p;}; volatile struct T s; int **p=&s.p;", "incompatible"),
        ("typedef int *P; void f(volatile P x){int **p=&x;}", "incompatible"),
        ("typedef int Row[2]; void f(volatile Row x){int *p=x;}", "incompatible"),
        ("typedef int I; int f(int I,volatile const I *p);", "typed parameter"),
        ("int f(volatile int *p){return *(volatile void *)p;}", "pointer"),
        ("int f(){volatile int n=1; static int x[n];}", "array"),
        ("volatile int n=1; int y=n;", "constant initializer"),
        ("int f(int a[const]){return *a++;}", "modifiable lvalue"),
        ("int f(int a[static const volatile 3]){a=0;}", "modifiable lvalue"),
        ("int f(const int a[volatile 4]){return ++*a;}", "modifiable lvalue"),
        ("int f(volatile int a[const]); int f(int *);", "conflicting function"),
        ("int f(volatile int a[static]);", "array"),
        ("int f(int a[const static]);", "array"),
        ("int f(int a[static volatile]);", "array"),
        ("int f(int a[static volatile 0]);", "array"),
        ("int f(int a[const static volatile 2]);", "array"),
        ("int f(int a[static static 2]);", "array"),
        ("int f(int a[3 volatile]);", "array"),
        ("struct S; int f(struct S a[volatile]);", "array"),
        ("int f(int a[volatile][]);", "array"),
        ("int object[volatile 3];", "array"),
        ("int f(){int a[const 2];}", "array"),
        ("restrict int a;", "incompatible"),
        ("int restrict *p;", "incompatible"),
        ("unsigned restrict long x;", "incompatible"),
        ("const restrict void *p;", "incompatible"),
        ("typedef int Number; restrict Number x;", "incompatible"),
        ("typedef int Row[2]; restrict Row a;", "incompatible"),
        ("typedef int *Row[2]; restrict Row a;", "incompatible"),
        ("typedef restrict struct { int v; } S;", "typedef"),
        ("struct S { int v; }; struct S restrict x;", "incompatible"),
        ("enum E { A }; restrict enum E e;", "incompatible"),
        ("int f(restrict int p);", "typed parameter"),
        ("int f(int a[static restrict]);", "array"),
        ("void f(int *p){(void)(restrict int *)p;}", "incompatible"),
        ("int *restrict p; extern int *p;", "conflicting declarations"),
        ("int f(int *restrict *p); int f(int **p);", "conflicting function"),
        ("int **f(int *restrict *p){return p;}", "return value"),
        ("void *f(int *restrict *p){return p;}", "return value"),
        ("int **f(int *restrict *p,int **q,int n){return n?p:q;}", "return value"),
        ("void f(int *restrict const p){++p;}", "modifiable lvalue"),
        ("void f(int *volatile restrict const p){p=0;}", "modifiable lvalue"),
        ("int f(){return 0x;}", "integer literal"),
        ("int f(){return 078;}", "integer literal"),
        ("int f(){return 'ab';}", "byte character"),
        ("int f(){return 'x;}", "byte character"),
        (r"int f(){return '\q';}", "byte character"),
        ("int f(){return 18446744073709551616ULL;}", "integer literal"),
        ("int f(){return 0x10000000000000000;}", "integer literal"),
        ("int f(){return 02000000000000000000000;}", "integer literal"),
        ("int f(){return 9223372036854775808L;}", "integer literal"),
        ("int f(){return 1uU;}", "integer literal"),
        ("int f(){return 3lL;}", "integer literal"),
        ("int f(){return 0XULL;}", "integer literal"),
        ("int f(){return 12lul;}", "integer literal"),
        ("unsigned signed x;", "incompatible"),
        ("unsigned _Bool x;", "incompatible"),
        ("_Bool signed x;", "incompatible"),
        ("_Bool long x;", "incompatible"),
        ("short _Bool x;", "incompatible"),
        ("_Bool _Bool x;", "incompatible"),
        ("_Bool int x;", "incompatible"),
        ("char _Bool x;", "incompatible"),
        ("_Bool x;unsigned char x;", "conflicting declarations"),
        ("int f(_Bool);int f(unsigned char x){return x;}", "conflicting function declarations"),
        ('_Bool x[2]="a";', "constant initializer"),
        ('int f(){_Bool x[]="a";return *x;}', "array initializer"),
        ("int f(_Bool *b){unsigned char *p=b;return 0;}", "incompatible"),
        ("int f(unsigned char *p){_Bool *q=p;return 0;}", "incompatible"),
        ("int f(_Bool b){int *p=b;return 0;}", "incompatible"),
        ("int f(int *p){_Bool b=0;b+=p;return b;}", "pointer operation"),
        ("int f(const _Bool *p){++*p;return 0;}", "modifiable lvalue"),
        ("struct S{int n;};_Bool f(struct S s){return s;}", "return value"),
        ("struct S{int n;};int f(struct S s){return (_Bool)s;}", "incompatible"),
        ("void g();int f(){return (_Bool)g();}", "incompatible"),
        ("int f(){int x;static _Bool y=&x;return y;}", "constant initializer"),
        ("short long x;", "incompatible"),
        ("int char x;", "incompatible"),
        ("long long long x;", "incompatible"),
        ("int f(char); int f(signed char c){return c;}", "conflicting"),
        ("long f(); long long f(){return 0;}", "conflicting"),
        ("int f(unsigned *p){int *q=p;return 0;}", "incompatible"),
        ("int f(int *p){return (unsigned)p;}", "incompatible"),
        ("int *f(){return 1;}", "return value"),
        ("int *f(int n){return n-n;}", "return value"),
        ("int *f(int x){return (x=0);}", "return value"),
        ("int *f(){return (0,0);}", "return value"),
        ("int *f(){return (int *)1.0;}", "incompatible"),
        ("int *f(){return (int *)(1/2.0f);}", "incompatible"),
        ("void *f(){return (void *)(2.0-1);}", "incompatible"),
        ("void f(){void *p=(void *)(1-1),*q=2-1;}", "incompatible"),
        ("void f(){void *p[]={(void *)(1+1),2-1};}", "incompatible"),
        ("void f(){sizeof((void *)1.0);}", "incompatible"),
        ("void g(void);void *f(){return (void *)g();}", "incompatible"),
        ("struct S{int x;};int *f(struct S s){return (int *)s;}", "incompatible"),
        ("void f(void *p){(int *)p=0;}", "modifiable lvalue"),
        ("void f(void *p){((int *)p)++;}", "modifiable lvalue"),
        ("void f(void *p){*(const int *)p=0;}", "modifiable lvalue"),
        ("void f(void *p){&(int *)p;}", "pointer operation"),
        ("int f(void *p){return *(void *)p;}", "pointer operation"),
        ("int f(void *p){return ((void *)p)[1];}", "pointer operation"),
        ("int f(){return (void *)0==1;}", "pointer operation"),
        ("int f(){return 1!=(void *)0;}", "pointer operation"),
        ("int f(int *p){return *(1?p:(const void *)0);}", "pointer operation"),
        ("int f(int *p){return *(1?p:(void *)(void *)0);}", "pointer operation"),
        ("int f(int *p){void *n=(void *)0;return *(1?p:n);}", "pointer operation"),
        ("int f(int *p){return *(1?p:(0,(void *)0));}", "pointer operation"),
        ("int f(int *p){return *(1?p:(1?(void *)0:(void *)0));}", "pointer operation"),
        ("int f(int *p){return *(1?p:(char *)0);}", "incompatible"),
        ("void f(char *p){p=(int *)0;}", "incompatible"),
        ("int f(void *p){return (int)p;}", "incompatible"),
        ("void f(){switch(0){case (int *)0:;}}", "integer constant expression"),
        ("enum {A=(int *)0};int x;", "integer constant expression"),
        ("int n=sizeof *(void *)0;", "constant initializer"),
        ("struct S;int n=sizeof *(struct S *)0;", "constant initializer"),
        ("struct S{int n;};int n=sizeof(+*(struct S *)0);", "constant initializer"),
        ("struct S{int n;};int n=sizeof(1+*(struct S *)0);", "constant initializer"),
        ("struct S{int n;};int n=sizeof(*(struct S *)0+1);", "constant initializer"),
        ("struct S{int n;};int n=sizeof((int)*(struct S *)0);", "constant initializer"),
        ("struct S{int n;};enum {N=sizeof(*(struct S *)0?1:0)};int n;", "integer constant expression"),
        ("int *p=(int *)1.0;", "constant initializer"),
        ("int *p=(int *)(double)(1ULL<<32);", "constant initializer"),
        ("char *p=(int *)0;", "incompatible"),
        ("int a;void *p=(void *)&a+1;", "constant initializer"),
        ("int a;int *p=(int *)0+1;", "constant initializer"),
        ("int a;int *p=(int *)&a-1;", "constant initializer"),
        ("int a[2];char *p=(char *)a+9;", "constant initializer"),
        ("int a[2];int *p=(int *)(char *)a+3;", "constant initializer"),
        ("int a[2];char *p=(char *)(void *)(a+2)+1;", "constant initializer"),
        ("int a[2];int *p=(int *)&a[1]-2;", "constant initializer"),
        ("int a[2];char *p=(char *)a+0xffffffffffffffffULL;", "constant initializer"),
        ("int a[2];char *p=(char *)a-(-9223372036854775807L-1);", "constant initializer"),
        ("struct S{int a,b;};struct S s;char *p=(char *)&s.b-1;", "constant initializer"),
        ("struct S;int x;struct S *p=(struct S *)&x+1;", "constant initializer"),
        ("const char *s=(const char *)(void *)\"hi\"+4;", "constant initializer"),
        ("int f(){unsigned short a[4294967297UL];return 0;}", "array bound"),
        ("int a[0x100000001];", "array bound"),
        ("int *p = 0x100000000UL;", "constant initializer"),
        ("int a[2]; int *p = &a[4294967297U];", "constant initializer"),
        ("unsigned x = 1U << 32;", "constant initializer"),
        ("long x = 1L >> 64;", "constant initializer"),
        ("long x = 1L << -1;", "constant initializer"),
        ("int x = (-2147483647 - 1) / -1;", "constant initializer"),
        ("long x = (-9223372036854775807L - 1) % -1;", "constant initializer"),
        ("int f(){return 1 + ;}", "integer expression"),
        ("int f(){return 1 ? 2;}", "expected ':'"),
        ("int f(){return (1 ? 2) : 3;}", "expected ':'"),
        ("int f(){return 1 : 2;}", "unexpected ':'"),
        ("int f(){return 1 ? 2 : 3 : 4;}", "unexpected ':'"),
        ("int f(){return 1 ? : 3;}", "integer expression"),
        ("int f(){return 1 ? 3 : ;}", "integer expression"),
        ("int f(){return 0 ? missing : 1;}", "unknown variable"),
        ("int f(){return " + "0 ? 1 : " * 97 + "2;}", "nesting"),
        ("int f(int x,int y){(1 ? x : y) = 4;return x;}", "modifiable lvalue"),
        ("int f(int x){return (x,);}", "integer expression"),
        ("int f(int x){return ,x;}", "integer expression"),
        ("int f(int x){x++,,--x;return x;}", "integer expression"),
        ("int f(int x){for(;;x++,)break;}", "integer expression"),
        ("int f(int *a){return a[1,];}", "integer expression"),
        ("int f(int x){return (x,x)++;}", "modifiable lvalue"),
        ("int f(int x){(x,x)=2;return x;}", "modifiable lvalue"),
        ("int f(int x){return *&(x,x);}", "pointer operation"),
        ("int f(int x){(x=1)=2;return x;}", "modifiable lvalue"),
        ("int f(int x){return ++(x+=1);}", "modifiable lvalue"),
        ("int f(int x){return x=;}", "integer expression"),
        ("int f(const int x){return 1,(x=3);}", "modifiable lvalue"),
        ("int *f(int x){return (x++,0);}", "return value"),
        ("int g(int);int f(int x){return g(x,x);}", "wrong number of arguments"),
        ("int f(int x){return " + "x=" * 97 + "2;}", "nesting limit"),
        ("typedef struct {int x;} S;int f(S a,S b){(a=b).x=5;return a.x;}", "modifiable lvalue"),
        ("typedef struct {int x;} S;int f(S a,S b){(a,b).x=5;return a.x;}", "modifiable lvalue"),
        ("int a=(1,2);", "constant initializer"),
        ("enum {X=(1,2)};int a;", "integer constant expression"),
        ("int a[(1,3)];", "array bound"),
        ("int f(int x){switch(x){case (1,2):return 1;}return 0;}", "integer constant expression"),
        ("int f(){static int a[]={1,(2,3)};return *a;}", "constant initializer"),
        ("int f(int x,int y){return (x ? x : y)++;}", "modifiable lvalue"),
        ("int *f(int x,int y){return &(1 ? x : y);}", "invalid pointer"),
        ("int *f(int *x, const int *y){return 1 ? x : y;}", "return value"),
        ("int f(int *x,const int *y){*(1 ? x : y)=0;return 0;}", "modifiable lvalue"),
        ("int *f(int *p){return 1 ? p : 1;}", "incompatible"),
        ("int *f(int *p,short *s){return 0 ? p : s;}", "incompatible"),
        ("int **f(int **p,const int **q){return 1 ? p : q;}", "incompatible"),
        ("void g();int f(){return 1 ? 1 : g();}", "incompatible"),
        ("void g();int f(){return g() ? 1 : 2;}", "incompatible"),
        ("struct S{int a;};int f(struct S s){return s ? 0 : 1;}", "incompatible"),
        ("struct S{int a;};struct T{int a;};struct S f(struct S s,struct T t){return 0?s:t;}", "incompatible"),
        ("struct S{int x;};int f(struct S a,struct S b){(1?a:b).x=0;return 1;}", "modifiable lvalue"),
        ("int x = 1 ? 1/0 : 0;", "constant initializer"),
        ("int x = 0 ? 0 : 1U << 32;", "constant initializer"),
        ("int x = 1 / 0 ? 2 : 3;", "constant initializer"),
        ("int x = 1 ? 2 : (3+);", "constant initializer"),
        ("int x = 0 ? 2;", "constant initializer"),
        ("int x = 1 ? (3 : 4);", "constant initializer"),
        ("int a;char b;int *p = 1 ? &a : &b;", "constant initializer"),
        ("int a;int *p = 1 ? &a : 42;", "constant initializer"),
        ("int a[2];int *p = &a[0 ? 1 : 3];", "constant initializer"),
        ("int a[2];int *p = (1 ? a + 1 : a) + 2;", "constant initializer"),
        ("int a[2];int *p = &a[0 ? 1];", "constant initializer"),
        ("int f(int,int);int g(){return f(1 ! 2);}", "integer expression"),
        ("int g(" + ",".join(["int"] * 33) + ");", "32 parameters"),
        ("static int f(int); int g(){return 0;}", "function body"),
        ("int f(){return 1;} /*" + "x"*500 + "*/ int g(){return x;}", "unknown variable"),
        ("int f(){return 1;} } int g(){return 0;}", "function declaration"),
        ("int f(){return (3+2;}", "parentheses"),
        ("int f(){return f(1);}", "number of arguments"),
        ("int f(){return unknown();}", "unknown function"),
        ("int f(){break;}", "outside a loop"),
        ("int f(){do{} return 0;}", "expected 'while' after do body"),
        ("int f(){do;}", "expected 'while' after do body"),
        ("int f(){do while(0);}", "expected 'while' after do body"),
        ("int f(){do {} while 1;}", "parentheses"),
        ("int f(){do {} while(1;}", "parentheses"),
        ("int f(){do {} while();}", "integer expression"),
        ("int f(){do {} while(0)}", "expected ';'"),
        ("int f(){do int x; while(0);}", "expected a statement"),
        ("int f(){do {int x=1;} while(x);}", "unknown variable"),
        ("void g();int f(){do {} while(g());}", "incompatible"),
        ("struct S{int x;};int f(struct S s){do;while(s);}", "incompatible"),
        ("int f(){do {continue;} while(0);continue;}", "continue outside a loop"),
        ("int f(){do break;while(1);break;}", "break outside a loop"),
        ("int f(){" + "do " * 64 + ";" + "while(0);" * 64 + "}", "nesting limit"),
        ("#define LOOP do {}\nint f(){LOOP\nreturn 0;}", ":3:1: error: expected 'while'"),
        ("int f(){case 1: return 1;}", "outside a switch"),
        ("int f(){while(1){default:break;}}", "outside a switch"),
        ("int f(int *p){switch(p){case 0:break;}}", "switch requires an integer"),
        ("struct S{int a;};int f(struct S s){switch(s){}}", "switch requires an integer"),
        ("void g();int f(){switch(g()){}}", "switch requires an integer"),
        ("int f(){switch(0){continue;}}", "continue outside a loop"),
        ("int f(int x){switch(x){case x:return 0;}}", "integer constant expression"),
        ("int f(){switch(1){case f():break;}}", "integer constant expression"),
        ("int x;int f(){switch(1){case &x:break;}}", "integer constant expression"),
        ("int f(){switch(1){case 1/0:break;}}", "integer constant expression"),
        ("int f(){switch(1){case 1U<<32:break;}}", "integer constant expression"),
        ("int f(){switch(0){case :break;}}", "integer constant expression"),
        ("int f(){switch(0){case (2+):break;}}", "integer constant expression"),
        ("int f(){switch(0){case 42;}}", "expected ':' after switch label"),
        ("int f(){switch(0){case 1 return 0;}}", "expected ':' after switch label"),
        ("int f(){switch(0){default;}}", "expected ':' after switch label"),
        ("int f(){switch(0){default:}}", "expected a statement"),
        ("int f(){switch(0){default:;{default:break;}}}", "multiple default labels"),
        ("int f(){switch(0){case 1:;case 1:break;}}", "duplicate case value"),
        ("int f(unsigned x){switch(x){case -1:;case 0xffffffffU:;}}", "duplicate case value"),
        ("int f(unsigned x){switch(x){case 1:;case 0x100000001UL:;}}", "duplicate case value"),
        ("int f(long x){switch(x){case -1:;case ~0ULL:;}}", "duplicate case value"),
        ("int f(int x){switch(x){case sizeof x:;case (2+2):;}}", "duplicate case value"),
        ("int f(){switch(0){case 2:;case 1?2:3:;}}", "duplicate case value"),
        ("int f(){switch(0){case 4: switch(1){case 4:break;}case 4:;}}", "duplicate case value"),
        ("#define KEY 7\nint f(){switch(0){case KEY:;\ncase 7:;}}", ":3:1: error: duplicate case"),
        ("int f(){if (1) }", "statement"),
        ("int f(){", "brace"),
        ("int f(){int a;int a;}", "duplicate name"),
        ("int f(){return 1}", "expected ';'"),
        ("int f(){ {int x=1;} return x;}", "unknown variable"),
        ("int f(){return " + "(" * 98 + "1" + ")" * 98 + ";}", "nesting"),
        ("int f(){" + "{" * 65 + "}" * 65 + "}", "nesting"),
        ("int f(){" + "".join(f"int x{i};" for i in range(193)) + "}", "local variables"),
        ("int f(){" + ";" * 131071 + "}", "131072"),
        ("int f(){return 0;}" + " " * (16 << 20), "16 MiB"),
        ('int f(){return "oops;}', "unterminated string"),
        (r'int f(){return "\q"[0];}', "string escape"),
        ('int f(){int a[2]={1,2,3};return 0;}', "array initializer"),
        ('int f(){char s[2]="abc";return 0;}', "array initializer"),
        ('int f(){int a[0];return 0;}', "array bound"),
        ('int f(){int a[131073];return 0;}', "524288 bytes"),
        ('int f(){int a[];return 0;}', "array bound"),
        ('int f(int x){return *x;}', "pointer operation"),
        ('int f(int *x){return x+x;}', "pointer operation"),
        ('int f(int *x){return x==1;}', "pointer operation"),
        ('int f(unsigned *p){p >>= 3;return 0;}', "pointer operation"),
        ('int f(int x,int *p){x <<= p;return x;}', "pointer operation"),
        ('int f(const short *p){*p >>= 2;return 0;}', "modifiable lvalue"),
        ('int f(int x){(x + 1) <<= 1;return 0;}', "modifiable lvalue"),
        ('int f(int x){x >>=;return x;}', "integer expression"),
        ('int f(int x){x << =2;return x;}', "integer expression"),
        ('int f(int x){x >>/**/=2;return x;}', "integer expression"),
        ('#define SHIFT >>\nint f(int x){x SHIFT=2;return x;}', "integer expression"),
        ('int x = 1 <<', "constant initializer"),
        ('int x = 1 >>', "constant initializer"),
        ('enum {A=1<<=2};int x;', "integer constant expression"),
        ('int f(const int *p){*p=2;return 0;}', "modifiable lvalue"),
        ('int f(){int a[2];a=0;return 0;}', "modifiable lvalue"),
        ('int f(int *);int f(char *p){return 0;}', "conflicting"),
        ('int *f(){return 42;}', "return value"),
        ('void f(){return 1;}', "return value"),
        ("int f(){return (void)1;}", "return value"),
        ("void f(){return (void)0;}", "return value"),
        ("int f(){int a=(void)0;return a;}", "incompatible"),
        ("int f(){int n;n=(void)1;return n;}", "incompatible"),
        ("int f(){void *p=(void)0;return !p;}", "incompatible"),
        ("int f(){_Bool b=(void)0;return b;}", "incompatible"),
        ("int f(){return (int)(void)0;}", "incompatible"),
        ("int f(){return (int *)(void)0==0;}", "incompatible"),
        ("int f(){return (void)1+2;}", "incompatible"),
        ("int f(){return 2+(void)1;}", "incompatible"),
        ("int f(){return !(void)0;}", "incompatible"),
        ("int f(){return (void)0==0;}", "incompatible"),
        ("int f(){return (void)0&&1;}", "incompatible"),
        ("int f(){return 1||(void)0;}", "incompatible"),
        ("int f(){if((void)0)return 1;return 0;}", "incompatible"),
        ("int f(){return (void)0?1:2;}", "incompatible"),
        ("void f(int n){n?(void)n:1;}", "incompatible"),
        ("void f(int n){n?0:(void)n;}", "incompatible"),
        ("int f(){return (1?(void)0:(void)1);}", "return value"),
        ("int f(){return sizeof((void)0);}", "incompatible"),
        ("typedef void V;int f(){return sizeof((V)1);}", "incompatible"),
        ("void f(int n){switch((void)n){case 0:;}}", "switch requires"),
        ("void f(int n){((void)n)++;}", "modifiable lvalue"),
        ("void f(int n){(void)n=1;}", "modifiable lvalue"),
        ("void f(int n){&(void)n;}", "pointer operation"),
        ("void g(int);void f(){g((void)1);}", "incompatible"),
        ("void f(){(void)unknown();}", "unknown function"),
        ("void f(){(void)(1+);}", "integer expression"),
        ("void f(){(void);}", "integer expression"),
        ("int x=(void)0;", "constant initializer"),
        ("int *x=(void)0;", "constant initializer"),
        ("int x=(int)(void)0;", "constant initializer"),
        ("int x=sizeof((void)0);", "constant initializer"),
        ("int x=sizeof(1+(void)0);", "constant initializer"),
        ("int x=sizeof((void)0+1);", "constant initializer"),
        ("int x=sizeof((void)0?1:2);", "constant initializer"),
        ("int x=sizeof(0?3:(void)0);", "constant initializer"),
        ("int x=1?2:(void)0;", "constant initializer"),
        ("enum {N=(void)0};int x;", "integer constant expression"),
        ("int a[(void)1];", "array bound"),
        ("int f(int n){switch(n){case (void)0:;}}", "integer constant expression"),
        ('int f(){int *p="text";return 0;}', "incompatible"),
        ('int f(const char *s){char *p=s;return 0;}', "incompatible"),
        ('int g(int *);int f(){return g(3);}', "incompatible"),
        ('int f(){return sizeof(void);}', "incompatible"),
        ('const void x;', "incompatible"),
        ('void *p, bad;', "incompatible"),
        ('int f(){void *p, bad;}', "incompatible"),
        ('typedef const void V; int f(){V bad;}', "incompatible"),
        ('typedef const void V[2]; int x;', "array bound"),
        ('struct S{void *p, bad;}; int x;', "typed fields"),
        ('void f(const void x); int x;', "typed parameter"),
        ('void f(void a[]); int x;', "typed parameter"),
        ('int f(){return sizeof(const void);}', "incompatible"),
        ('int f(void *p){return sizeof(*p);}', "pointer operation"),
        ('const void *p; int n=sizeof *p;', "constant initializer"),
        ('int f(void *p){*p;}', "pointer operation"),
        ('int f(const void *p){return p[0];}', "pointer operation"),
        ('int f(void *p){return 0[p];}', "pointer operation"),
        ('int f(void *p){p++;}', "pointer operation"),
        ('int f(const void *p){--p;}', "pointer operation"),
        ('int f(void **p){(*p)++;}', "pointer operation"),
        ('int f(void *p){p+=1;}', "pointer operation"),
        ('int f(void *p){1+p;}', "pointer operation"),
        ('int f(void *p){p-1;}', "pointer operation"),
        ('long f(void *a,const void *b){return a-b;}', "pointer operation"),
        ('int f(void *a,int *b){return a<b;}', "pointer operation"),
        ('int f(void *a,void **b){return a>=b;}', "pointer operation"),
        ('int f(void *p){return p==1;}', "pointer operation"),
        ('void *f(int x){return x;}', "return value"),
        ('int f(void *p){return p;}', "return value"),
        ('int f(void *p){void *const q=p;q=0;}', "modifiable lvalue"),
        ('int f(const int *p){void *q=p;}', "incompatible"),
        ('int f(const void *p){int *q=p;}', "incompatible"),
        ('const int x=1; void *p=&x;', "incompatible"),
        ('void *f(const void *p){return p;}', "return value"),
        ('int f(void **p){int **q=p;}', "incompatible"),
        ('int f(int **p){void **q=p;}', "incompatible"),
        ('int f(void **p,int **q){return p==q;}', "pointer operation"),
        ('int f(int *const *p){void *q=p;}', "incompatible"),
        ('int f(const void *p){const int **q=p;}', "incompatible"),
        ('void *f(int n,void *a,const int *b){return n?a:b;}', "return value"),
        ('void *f(int n,int *const *a,void *b){return n?a:b;}', "return value"),
        ('int f(int n,int *a,void *b){return *(n?a:b);}', "pointer operation"),
        ('void **f(int n,int **a,void **b){return n?a:b;}', "incompatible"),
        ('int f(void *);int f(int *p){return 0;}', "conflicting function"),
        ('extern void *p; int *p;', "conflicting declarations"),
        ('#include <stdlib.h>\nvoid f(const int *p){free(p);}', "incompatible"),
        ('#include <string.h>\nvoid f(const char *p){memcpy(p,"x",2);}', "incompatible"),
        ('int x=1;int x=2;', "duplicate object"),
        ('int a,;', ":1:7: error: expected an identifier"),
        ('int a,,b;', "expected an identifier"),
        ('int a=,b;', "constant initializer"),
        ('int a=1,b=;', "constant initializer"),
        ('int a, b[0];', "array bound"),
        ('int a, b[sizeof c], c;', "array bound"),
        ('int a[]={3}, b[2]={1,2,3};', "array initializer"),
        ('int a, a=1, a=2;', "duplicate object"),
        ('int x=0,*x;', "conflicting declarations"),
        ('int f(int a[2]), b(char), f(char);', "conflicting function declarations"),
        ('int a, f(int x){return x;}', "function definition must stand alone"),
        ('int f(void){return 0;}, a;', "function definition must stand alone"),
        ('typedef int T;int x,T;', "conflicting declaration of typedef"),
        ('enum {A};int x,A;', "conflicting declaration of enumerator"),
        ('typedef int V[2];V x,*p=x;', "incompatible"),
        ('typedef int V[2];int f(){V x,y[0];}', "array bound"),
        ('int f(){int x=2,y=,z=4;}', "integer expression"),
        ('int f(){int a=b,b=4;return a;}', "unknown variable"),
        ('int f(int n){int a=2,n;return a;}', "duplicate name"),
        ('int f(){static int a=1,b=3,a;return a;}', "duplicate name"),
        ('int f(){static int x=3,*p=&x,y=*p;return y;}', "constant initializer"),
        ('int f(){int *p,**q,***r,****s,*****t;}', "incompatible"),
        ('int f(){const int x=0,*p=&x;*p=1;}', "modifiable lvalue"),
        ('int f(){int x=2,*const p=&x;p=0;}', "modifiable lvalue"),
        ('int f(){int ' + ','.join(f'v{j}' for j in range(193)) + ';}', "too many live"),
        ('int f(){for(int a=0,b=1;a<b;++a){}return b;}', "unknown variable"),
        ('int f(){for(int a=0,;a<1;++a);}', "expected an identifier"),
        ('int f(){for(static int a=0,b=1;a<b;++a);}', "automatic storage"),
        ('int x;char x;', "conflicting declarations"),
        ('int x;int x(void);', "conflicting declarations"),
        ('int x;static int x;', "conflicting declarations"),
        ('extern int a[3];int a[2];', "conflicting declarations"),
        ('int a[2]={1,2,3};', "array initializer"),
        ('int f(){return 2;}int x=f();', "constant initializer"),
        ('int x=1/0;', "constant initializer"),
        ('int f(int x){static int n=x;return n;}', "constant initializer"),
        ('int f(){int a;static int *p=&a;return 0;}', "constant initializer"),
        ('const int limit=2;int f(){return ++limit;}', "modifiable lvalue"),
        ('int *p="string";', "incompatible"),
        ('extern char label[];int f(){return sizeof label;}', "incomplete array"),
        ('int x[4194305];', "static storage limit"),
        ('char x[200000]={1};', "static storage limit"),
        ('struct {int x} value;', "expected ';'"),
        ('struct S {};int x;', "struct or union with typed fields"),
        ('struct S {int a;char a;};int x;', "duplicate struct or union field"),
        ('struct S {int a;};struct S {int b;};int x;', "duplicate struct or union definition"),
        ('struct S {struct S nested;};int n;', "incomplete struct"),
        ('struct S;struct S array[2];', "incomplete struct"),
        ('int f(){struct Missing m;return 0;}', "incomplete struct"),
        ('int f(){return sizeof(struct Unknown);}', "incomplete struct"),
        ('int f(struct S *p){return (p+1)==p;}', "incomplete struct"),
        ('int f(struct S *p){return p->x;}', "incomplete struct"),
        ('struct S {char data[134217729];};int x;', "struct or union layout limit"),
        ('struct S {int x;};int f(struct S *p){return p->y;}', "unknown struct or union field"),
        ('struct S {int x;};int f(struct S *p){return p.x;}', "use '.'"),
        ('struct S {int x;};struct S s;int f(){return s->x;}', "use '.'"),
        ('struct S; int f(struct S p){return 0;}', "incomplete struct"),
        ('struct S; struct S f(void); int x;', "incomplete struct"),
        ('struct S {int x;};struct S f(){return 7;}', "return value"),
        ('struct S {int x;};struct S f(){return;}', "return value"),
        ('struct S {int x;};struct S f();int g(){f().x=1;return 0;}', "modifiable lvalue"),
        ('struct S {int x;};struct S f();int *g(){return &f().x;}', "invalid pointer"),
        ('struct S {int x;};struct S f();int g(){return f();}', "return value"),
        ('struct S {int x;};int f(const struct S s){return ++s.x;}', "modifiable lvalue"),
        ('struct S {int x;};int f(struct S);int g(){return f(1);}', "incompatible"),
        ('struct S {int x;};struct T {int x;};int f(struct S);int g(struct T a){return f(a);}', "incompatible"),
        ('struct S {int x;};struct T {int x;};struct S f(struct T a){return a;}', "return value"),
        ('struct S {int x;};struct T {int x;};struct S f();struct T f();int x;', "conflicting"),
        ('struct S {int x;};struct T {int x;};int f(struct S);int f(struct T);int x;', "conflicting"),
        ('struct S {char a[65535];};struct S f(struct S);struct S g(struct S x){return '
         + 'f(' * 9 + 'x' + ')' * 9 + ';}', "temporaries exceed"),
        ('struct S {int x;};struct S s={1,2};', "array initializer"),
        ('struct S {char a[2];};struct S s={"abc"};', "array initializer"),
        ('struct S {int a[2];};int f(){struct S s={{0,1,2}};return 0;}', "array initializer"),
        ('struct S {int x;};int f(){struct S a[131073];return 0;}', "524288 bytes"),
        ('struct S {int x;};int f(const struct S *p){p->x=4;return 0;}', "modifiable lvalue"),
        ('struct S {int *x;};const struct S s;int f(){s.x=0;return 0;}', "modifiable lvalue"),
        ('struct S {const int x;};struct S s;int f(){s=s;return 0;}', "modifiable lvalue"),
        ('struct S {int x;};struct S s;int f(){return s+1;}', "incompatible"),
        ('struct S {int x;};struct T {int x;};struct S s;struct T t;int f(){s=t;return 0;}', "compatible struct"),
        ('struct S {int x;};struct S s;char *p=&s.x;', "incompatible"),
        ('struct S {int x;};struct S a[2];int *p=&a[2].x;', "constant initializer"),
        ('struct S {int x;};int f(){struct S s;static int *p=&s.x;return 0;}', "constant initializer"),
        (''.join(f'struct T{n};' for n in range(513)) + 'int x;', "struct or union layout limit"),
        ('struct S {' + ''.join(f'int a{n};' for n in range(4097)) + '};int x;', "struct or union layout limit"),
        ('typedef int;', "typedef declaration"),
        ('typedef Unknown T; int x;', "typedef declaration"),
        ('typedef int T = 3; int x;', "typedef declaration"),
        ('typedef int (*Callback)(int; int x;', "matching parentheses"),
        ('typedef int T; typedef char T; int x;', "conflicting declaration of typedef"),
        ('typedef int T; int T;', "conflicting declaration of typedef"),
        ('int T; typedef int T;', "conflicting declaration of typedef"),
        ('typedef int T; int T(void){return 1;}', "conflicting declaration of typedef"),
        ('typedef int T; int f(){return T;}', "typedef name used as a value"),
        ('int f(){return sizeof(T);} typedef int T;', "unknown variable"),
        ('int f(){ {typedef char X;} return sizeof(X);}', "unknown variable"),
        ('typedef int T; int f(char T, T next){return 1;}', "typed parameter"),
        ('int f(int x){typedef char x;return 1;}', "conflicting declaration of typedef"),
        ('int f(){typedef char x;int x;return 1;}', "conflicting declaration of typedef"),
        ('typedef int T;int f(int T){typedef T U; return 0;}', "typedef declaration"),
        ('typedef int T;int f(int T){typedef struct {T x;} U;return 0;}', "typedef declaration"),
        ('typedef int T;int f(char T){static T x; return 0;}', "incompatible"),
        ('typedef char T;int f(T);int f(int x){return x;}', "conflicting"),
        ('typedef struct A A;typedef struct B B;A *f(A *);A *f(B *x){return 0;}', "conflicting"),
        ('typedef struct A A;A x;', "incomplete struct"),
        ('typedef struct A A;typedef A Table[3];int x;', "incomplete struct"),
        ('typedef int *P;int f(int *q){const P p=q;p=q;return 0;}', "modifiable lvalue"),
        ('typedef int *P;const P p=0;int f(){p++;return 0;}', "modifiable lvalue"),
        ('typedef const int *P;int f(P p){*p=7;return 0;}', "modifiable lvalue"),
        ('typedef int *P;typedef const P Q;int f(Q *q){*q=0;return 0;}', "modifiable lvalue"),
        ('typedef int *P;int f(const P p){P *q=&p;return 0;}', "incompatible"),
        ('typedef int **PP;typedef PP ***PPPPP;int x;', "typedef declaration"),
        ('typedef char A[2];typedef char A[3];int x;', "conflicting declaration of typedef"),
        ('typedef char A[0];int x;', "array bound"),
        ('typedef char A[3];A a[0];', "array bound"),
        ('typedef int A[3];A f(void);int x;', "incompatible"),
        ('typedef char A[3];const A label="ok";int f(){label[0]=1;return 0;}', "modifiable lvalue"),
        (''.join(f'typedef int V{n};' for n in range(2049)) + 'int x;', "too many typedefs"),
        ('enum {}; int x;', "enum declaration"),
        ('enum E {A B}; int x;', "enum declaration"),
        ('enum E {A,,B}; int x;', "enum declaration"),
        ('enum E {A', "enum declaration"),
        ('enum E {A = (', "integer constant expression"),
        ('enum E {A = }; int x;', "integer constant expression"),
        ('enum E {A = B, B}; int x;', "integer constant expression"),
        ('enum {A = A}; int x;', "integer constant expression"),
        ('int x; enum {A = x};', "integer constant expression"),
        ('enum {A = 1/0}; int x;', "integer constant expression"),
        ('enum {A = 0 ? 1 : 2 << 64}; int x;', "integer constant expression"),
        ('enum {A = 2147483647, B}; int x;', "range of int"),
        ('enum {A = 2147483648}; int x;', "range of int"),
        ('enum {A = -2147483649}; int x;', "range of int"),
        ('enum {A = 0xffffffffu}; int x;', "range of int"),
        ('enum {A = ~0ULL}; int x;', "range of int"),
        ('enum NoSuch x;', "previously defined enum"),
        ('enum E { A = sizeof(enum E) }; int x;', "previously defined enum"),
        ('enum E {A}; enum E {B}; int x;', "conflicting declaration of tag"),
        ('struct E; enum E {A}; int x;', "conflicting declaration of tag"),
        ('enum E {A}; struct E {int a;}; int x;', "conflicting declaration of tag"),
        ('enum E {A}; enum F {B}; int f(enum E); int f(enum F x){return x;}', "conflicting"),
        ('enum E {A}; enum F {B}; enum E x; enum F *p=&x;', "incompatible"),
        ('enum {A, A}; int x;', "conflicting declaration of enumerator"),
        ('enum {A}; enum {A=0}; int x;', "conflicting declaration of enumerator"),
        ('enum {A}; typedef int A; int x;', "conflicting declaration of enumerator"),
        ('typedef int A; enum {A}; int x;', "conflicting declaration of enumerator"),
        ('enum {A}; int A;', "conflicting declaration of enumerator"),
        ('int A(void){return 1;} enum {A};', "conflicting declaration of enumerator"),
        ('int f(int x){enum {x};return x;}', "conflicting declaration of enumerator"),
        ('int f(){char x;typedef enum {x} T;return x;}', "conflicting declaration of enumerator"),
        ('int f(){enum {x};int x;return x;}', "conflicting declaration of enumerator"),
        ('int f(){enum {x} x;return x;}', "conflicting declaration of enumerator"),
        ('int f(){return x;} enum {x};', "unknown variable"),
        ('int f(){{enum {x};}return x;}', "unknown variable"),
        ('int f(){{enum T {x};}enum T t;return t;}', "previously defined enum"),
        ('enum {A}; int f(){A++;return A;}', "modifiable lvalue"),
        ('enum {A}; int f(){return *&A;}', "pointer operation"),
        ('enum {A=4};int f(int A){enum {B=A};return B;}', "integer constant expression"),
        ('enum {A=4};int f(int A){static int x=A;return x;}', "constant initializer"),
        ('enum {A=4};int f(int A){int a[A]={0};return sizeof(a);}', "cannot have an initializer"),
        ('enum {A=4};int f(int A){static int a[A];return sizeof(a);}', "array bound"),
        ('enum {A=4};int f(int *A,int a[A]){return *a;}', "array bound"),
        ('enum {A=0};int a[A];', "array bound"),
        ('enum {A=-1};typedef int B[A];int x;', "array bound"),
        ('int x[2 - 2];', "array bound"),
        ('int x[-1 + 0L];', "array bound"),
        ('int x[0 ? 4 : (3 - 9)];', "array bound"),
        ('int x[1 + ];', "array bound"),
        ('int x[1 ? 2];', "array bound"),
        ('int x[(1,2)];', "array bound"),
        ('int x[1 + 2;', "array bound"),
        ('int x[1 + 3][0];', "array bound"),
        ('int x[(1ULL << 32) + 1];', "array bound"),
        ('int x[65536 * 65536 + 2];', "array bound"),
        ('int x[2147483647 + 2147483647 + 3];', "array bound"),
        ('int x[(-2147483647-1) - 2];', "array bound"),
        ('int x[(9223372036854775807L * 2) + 4];', "array bound"),
        ('int x[-(-2147483647-1) ? 3 : 2];', "array bound"),
        ('int x[3 + (1u << 32)];', "array bound"),
        ('typedef int T[sizeof(int) - 4]; int x;', "array bound"),
        ('typedef int T[1 / 0]; int x;', "array bound"),
        ('int x; struct S {short a[2 + x];};', "array bound"),
        ('struct S {char a[2 + (1 << 27)];}; int x;', "layout limit"),
        ('int f(int x){int a[x + 1]={1};return 0;}', "cannot have an initializer"),
        ('int f(int x){static int a[3 * x];return 0;}', "array bound"),
        ('int f(int x, int a[1 + x][x]){return *a;}', "return value"),
        ('enum {N=3};int f(int N, int a[1 + N][]){return *a;}', "array bound"),
        ('enum {N=3};int f(int N){typedef int T[N+1];T a={0};return 0;}', "variable length array"),
        ('int f(int[],int[2+2],int[3/0]);int x;', "array bound"),
        ('int f(int n){int a[1 ? 4 : n]={0};return 0;}', "cannot have an initializer"),
        ('int f(void);int a[2 + f()];', "array bound"),
        ('int a[sizeof later];int later;', "array bound"),
        ('extern int a[];int x[sizeof a / sizeof *a];', "array bound"),
        ('int f(){int a[1 + 131072];return sizeof a;}', "524288 bytes"),
        ('int f(){static int a[1 + (1 << 22)];return 0;}', "static storage limit"),
        ('int a[2+1]={1,2,3,4};', "array initializer"),
        ('int f(){static int a[1+1]={1,2,3};return 0;}', "array initializer"),
        ('extern int a[2+2]; int a[5-2];', "conflicting declarations"),
        ('enum {A};int f(int A){switch(0){case A:;}}', "integer constant expression"),
        ('enum {A=-1,B=A};int f(long n){switch(n){case A:;case B:;}}', "duplicate case"),
        ('enum {A=-1};int f(unsigned n){switch(n){case A:;case ~0U:;}}', "duplicate case"),
        ('int f(enum E {A} x){return x;}', "enum declaration"),
        ('enum {' + ','.join(f'A{n}' for n in range(2049)) + '};int x;', "too many typedefs or enumerators"),
        (''.join(f'enum {{A{n}}};' for n in range(129)) + 'int x;', "too many enum types"),
    ]
    obj = source("old.o", "keep me")
    # Reuse the compiler and overwrite the same input on every request.
    # Stale source, diagnostic or pipeline state will affect the next case.
    args = ["-c", "bad.c", "-o", str(obj)]
    with worker_for_test() as send:
        for code, expected in cases:
            source("bad.c", code)
            try:
                response = send(args, failure=True)
                assert expected in response["stderr"], response
                assert obj.read_text() == "keep me"
            except AssertionError as exc:
                raise AssertionError(f"expected {expected!r} for {code[:240]!r}") from exc
        source("bad.c", "int recovered(void){return 42;}\n")
        assert not send(args)["stderr"]
    run(CC[0], "--cpu", "-c", "bad.c", "-o", "fresh.o")
    assert obj.read_bytes() == Path("fresh.o").read_bytes()
    print(f"ok   {len(cases)} diagnostics, bounds and preservation of existing output")


def frontend_tests():
    # Exercise fresh compiler and preprocessor buffers before growing them.
    batches()
    output_resume()
    shared_sources()
    expanded_groups()
    smoke()
    differential()
    boundaries()
    batch_errors()
    symbol_grids()
    batch_storage()
    attribute_objects()
    native_driver()
    static_libraries()
    relocatable_objects()
    relocatable_matrix()
    dynamic_links()
    symbol_visibility()
    image_hooks()
    thread_local_objects()
    c11_threads()
    shared_runtime_imports()
    dependency_files()
    normalization_chunks()
    preprocessing()
    macro_operators()
    saved_macros()
    multiline_macros()
    file_descriptors()
    macro_prescan()
    macro_limits()
    long_macro_lines()
    stream_batches()
    gnu_extensions()
    macro_replacements()
    variadic_macros()
    computed_includes()
    platform_macros()
    header_queries()
    header_query_resumption()
    shared_headers()
    header_chains()
    header_guards()
    active_includes()
    include_capacity()
    computed_include_cache()
    source_locations()
    preprocessing_errors()
    memory()
    void_pointers()
    pointer_casts()
    pointer_cast_addends()
    pointer_cast_boundaries()
    void_boundaries()
    integer_headers()
    memory_headers()
    storage()
    records()
    bitfields()
    bitfield_layouts()
    crossing_fields()
    packed_records()
    packing_state()
    record_layouts()
    flexible_arrays()
    record_abi()


def language_tests():
    byte_swaps()
    function_pointers()
    callback_declarations()
    function_labels()
    function_names()
    unprototyped_calls()
    identifier_parameters()
    variadic_calls()
    variadic_layout()
    stack_abi()
    alignment_abi()
    vector_boundaries()
    vector_matrix()
    vector_transfers()
    vector_structure_abi()
    vector_registers()
    vector_conversions()
    vector_diagnostics()
    argument_positions()
    typedefs()
    typedef_boundaries()
    declarator_lists()
    declarator_boundaries()
    declarator_capacity()
    enumerations()
    enum_boundaries()
    enum_constants()
    range_designators()
    designated_initializers()
    static_compound_literals()
    compound_literals()
    designated_matrix()
    array_parameter_bounds()
    prototype_bounds()
    dynamic_rows()
    variable_typedefs()
    row_ranks()
    variable_array_abi()
    variable_arrays()
    array_expressions()
    bound_boundaries()
    real_literals()
    real_arithmetic()
    real_headers()
    real_abi()
    complex_abi()
    complex_matrix()
    complex_constants()
    row_arrays()
    unions()
    union_abi()
    address_integer_casts()
    streams()
    inline_definitions()
    layout_constants()
    darwin_runtime()
    long_branches()
    wide_calls()
    file_and_thread_headers()
    large_rows()
    socket_headers()
    terminal_headers()
    platform_headers()
    pointer_sentinels()


def program_tests():
    executable_images()
    executable_tables()


def codegen_tests():
    compiler_worker()
    sessions = run(sys.executable, "-B", ROOT / "tests/build_session.py", MODE, timeout=900)
    print(sessions.stdout.strip(), flush=True)
    builtin_library_calls()
    gnu_expressions()
    type_queries()
    generic_selection()
    open_rows()
    block_externs()
    darwin_linkage()
    universal_characters()
    wide_characters()
    unicode_literals()
    c11_library()
    initializer_order()
    early_sizes()
    deep_pointers()
    large_frames()
    grouped_tables()
    nested_declarators()
    lexical_blocks()
    large_translation_units()
    instruction_selection()
    saved_registers()
    loop_registers()
    call_registers()
    tail_calls()
    shared_tail_exits()
    implicit_tail_exit()
    tail_permutations()
    argument_matrix()
    private_reachability()
    inline_calls()
    inline_matrix()
    arm64_assembly()
    asm_linkage()
    arm64_encodings()
    asm_diagnostics()
    debug_lines()
    debug_boundaries()
    inline_debug()
    reachable_imports()
    optimized_conditions()
    value_optimization()
    value_matrix()
    bit_branches()
    bit_branch_limits()
    optimized_addresses()
    anonymous_members()
    darwin_glob()
    static_assertions()
    pointer_sign_mode()
    half_precision()
    atomic_integers()
    gnu_atomics()
    integer_formats()
    declaration_units()
    plain_char()
    bit_queries()
    checked_arithmetic()
    integers()
    booleans()
    boolean_headers()
    boolean_boundaries()
    integer_pairs()
    shift_assignments()
    shift_boundaries()
    conditionals()
    volatile_accesses()
    volatile_values()
    restricted_pointers()
    qualifier_conversions()
    storage_specifiers()
    array_parameter_qualifiers()
    volatile_boundaries()
    void_casts()
    void_cast_boundaries()
    comma_expressions()
    comma_spills()
    do_loops()
    do_boundaries()
    switches()
    switch_tables()
    dense_switches()
    statement_expressions()
    computed_goto()
    case_ranges()
    diagnostics()


def main():
    global first_metal, group_worker
    groups = {"frontend": frontend_tests, "language": language_tests, "codegen": codegen_tests,
              "program": program_tests, "c23": c23_tests}
    selected = [sys.argv[2]] if len(sys.argv) > 2 else groups
    with tempfile.TemporaryDirectory(prefix="metalc-tests-") as tmp:
        # Resolve relative compiler paths before changing directory. Keep
        # scratch files here too, in case a compiler is interrupted mid-write.
        os.environ["METALC"] = str(CC[0])
        scratch = Path(tmp).resolve() / ".scratch"
        scratch.mkdir()
        os.environ["TMPDIR"] = str(scratch)
        os.chdir(tmp)
        for name in selected:
            first_metal = True
            # Reuse one Metal CLI process per group. The CPU suite also
            # exercises standalone compiler invocations.
            with (running_worker() if MODE == "--verify" else nullcontext()) as group_worker:
                groups[name]()


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\nMetalC tests interrupted.", file=sys.stderr)
        raise SystemExit(130)
