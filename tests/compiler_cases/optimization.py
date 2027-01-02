import json
import re
import random
from pathlib import Path

from .harness import CC, CLANG, run, source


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


def function_facts():
    # Compare JSON across backends, different group sizes, preprocessing
    # and warm repetitions. A discarded body has no retained counters.
    a = source('facts "雪".c', """#define K 3
static int plus(int x) { return x + K; }
static int unused(void) { return 87; }
int sum(int);
int sum(int x) { return plus(x); }
int folded(void) { int a=1, b=42+12, c=a+2*b+(b-2)/2; return c<150 ? c : 99; }
""")
    b = source("facts-other.c", """int sum(int);
int forwarded(int x) { return sum(x); }
inline int local_only(int x) { return x - 1; }
""")
    c = source("facts-empty.c", "int count = 3;")
    files = [a, b, c]
    for level in (0, 1, 2, 3):
        flags = [f"-O{level}", "-c", *files]
        baseline = run(*CC, *flags)
        assert not baseline.stdout
        objects = [p.with_suffix(".o").read_bytes() for p in files]
        result = run(*CC, "--facts", "--stats", "--repeat", "2", "--batch-size", "64", "-MMD", *flags)
        assert [p.with_suffix(".o").read_bytes() for p in files] == objects
        assert a.with_suffix(".d").is_file()
        assert result.stdout == run(CC[0], "--cpu", "--facts", "--batch-size", "1", *flags).stdout
        rows = [json.loads(line) for line in result.stdout.splitlines()]
        assert [r["input"] for r in rows] == list(map(str, files))
        assert all(r["cmetal_facts"] == 1 and r["opt"] == level for r in rows)
        assert rows[2]["functions"] == []
        first = {v["name"]: v for v in rows[0]["functions"]}
        assert list(first) == ["plus", "unused", "sum", "folded"], first
        assert first["sum"]["status"] == "emitted"
        assert first["unused"]["status"] == ("discarded" if level else "emitted"), first
        assert (first["folded"]["constant_folds"] > 0) == (level >= 2), first
        assert rows[0]["inlined_calls"] == int(level > 0), rows
        targets = [branch["target"] for branch in first["sum"]["direct_branches"]]
        assert targets == ([] if level else ["_plus"]), targets
        forward, local = rows[1]["functions"]
        assert forward["name"] == "forwarded" and forward["tail_calls"] == int(level > 0), forward
        branch, = forward["direct_branches"]
        assert branch["target"] == "_sum" and branch["defined_here"] is False, branch
        assert branch["op"] == ("b" if level else "bl"), branch
        assert local == {"name": "local_only", "status": "inline_only"}, local
        emitted = [v for r in rows for v in r["functions"] if v["status"] == "emitted"]
        assert all(v["code_bytes"] > 0 and not v["code_bytes"] % 4 for v in emitted)
        assert f'{sum(v["code_bytes"] for v in emitted)} code bytes' in result.stderr, result.stderr

    # Compare against the actual Mach-O relocation table. Use different
    # source and linker names and include a call with no fixed target.
    callee = source("facts-calls.c", """
int original(int) __asm__("_renamed");
int original(int x) { return x * 3; }
int imported(int) __asm__("_remote");
int call_both(int x) { return imported(original(x)); }
int indirect(int (*callback)(int), int x) { return callback(x); }
double _Complex product(double _Complex a, double _Complex b) { return a * b; }
""")
    facts = json.loads(run(*CC, "--facts", "-g", "-O2", "-c", callee).stdout)
    original, both, indirect, product = facts["functions"]
    assert original["name"] == "original" and original["symbol"] == "_renamed", original
    assert [r["defined_here"] for r in both["direct_branches"]] == [True, False], both
    assert indirect["calls"] == 1 and not indirect["direct_branches"], indirect
    assert product["direct_branches"][0]["target"] == "___muldc3", product
    relocs = run("otool", "-rv", "facts-calls.o").stdout
    actual = [(int(a, 16), b) for a, b in re.findall(r"(?m)^([0-9a-fA-F]+) .*\bBR26\s+False\s+(\S+)", relocs)]
    reported = []
    base = 0
    for f in facts["functions"]:
        for branch in f["direct_branches"]:
            assert 0 <= branch["offset"] < f["code_bytes"] and not branch["offset"] % 4
            reported.append((base + branch["offset"], branch["target"]))
        base += f["code_bytes"]
    assert reported == list(reversed(actual)), (reported, relocs)

    for flags in (["-E"], ["-M"], ["-MMD", "-MF", "-", "-c"]):
        bad = run(*CC, "--facts", *flags, b, fails=True)
        assert not bad.stdout and "--facts" in bad.stderr
    # No partial report if a later input fails in a separate batch.
    c.write_text("int broken(void) { return nope; }")
    error = run(*CC, "--facts", "--batch-size", "1", "-c", *files, fails=True)
    assert not error.stdout and "unknown variable" in error.stderr, error
    assert [p.with_suffix(".o").read_bytes() for p in files] == objects
    print("ok   deterministic function facts, optimization counts and failure isolation")


def function_attributes():
    # Check names on both declarations and definitions. noipa excludes
    # inlining, while noclone alone can still allow ordinary inlining.
    provider = source("provider.c", """
int frozen(int) __attribute__((__noipa__));
int frozen(int x) { return x+11; }
__attribute__((noclone, no_icf, __const__, __nothrow__)) int plus(int x) { return x+13; }
""")
    caller = source("check-attrs.c", """
int frozen(int);
int plus(int) __attribute__((pure));
static int local(int x) __attribute__((noipa)) { return x+5; }
static int simple(int x) __attribute__((__noclone__, const)) { return x+7; }
int main(void) {
    int n = frozen(1) + plus(1) + local(1) + simple(1);
    return n != 40;
}
""")
    for provider_first in (True, False):
        inputs = [provider, caller] if provider_first else [caller, provider]
        result = run(*CC, "-std=gnu17", "-O3", "--facts", "--batch-size", "1", *inputs, "-o", "attrs")
        run("./attrs")
        rows = {r["input"]: r for r in map(json.loads, result.stdout.splitlines())}
        facts = rows[str(caller)]
        assert facts["cross_file_inlines"] == 1, facts
        main = next(f for f in facts["functions"] if f["name"] == "main")
        assert {b["target"] for b in main["direct_branches"]} == {"_frozen", "_local"}, main
    print("ok   noipa excludes local and cross-file inlining, noclone retains both")


def whole_program():
    # Reorder inputs and force caller and provider into different batches.
    # The second pass must use the exact preprocessed bytes of the caller.
    source("program.h", """
int plus(int);
unsigned mix(unsigned, unsigned);
int fixed(int);
int weak_value(int);
int labeled(int) __asm__("_actual");
int observed(int);
""")
    provider = source("leaves.c", """
#include "program.h"
#define N 7
static int local(int x) { return x + N; }
int plus(int x) { return x + N; }
unsigned mix(unsigned x, unsigned y) { return (x ^ y) * 33u; }
__attribute__((noinline, section("__TEXT,__hot"))) int fixed(int x) { return x * 2; }
__attribute__((weak)) int weak_value(int x) { return x + 4; }
int labeled(int x) { return x - 3; }
int observed(int x) { return local(x); }
""")
    caller = source("program.c", r"""
#include <stdio.h>
#include "program.h"
#define N 11
static int local(int x) { return x - N; }
int (*address)(int) = plus;
__attribute__((section("__TEXT,__hot"))) int main(void) {
    unsigned x = 1;
    int v = 4;
    for (int j=0; j<17; ++j) x=mix(x, j);
    int a = plus(v++);
    printf("%u %d %d %d %d %d %d %d %d\n", x, a, v, address(v),
           local(v), fixed(v), weak_value(v), labeled(v), observed(v));
    return 0;
}
""")
    files = [caller, provider]
    run(*CLANG, *files, "-o", "oracle")
    expected = run("./oracle").stdout

    def compile_program(flags, inputs=files):
        result = run(*CC, "-O3", "--stats", "--facts", *flags, *inputs, "-o", "program")
        assert run("./program").stdout == expected
        rows = [json.loads(line) for line in result.stdout.splitlines()]
        assert [r["input"] for r in rows] == [str(p) for p in inputs if p.suffix == ".c"]
        return {r["input"]: r for r in rows}, result.stderr

    reference = None
    for flags, inputs in [([], files), (["--batch-size", "1", "--repeat", "2"], files[::-1]),
                          (["-fuse-ld=metal", "-MMD"], files)]:
        rows, stats = compile_program(flags, inputs)
        if reference is not None:
            assert rows == reference, rows
        reference = rows
        client = rows[str(caller)]
        assert client["cross_file_inlines"] == 3 and client["inlined_calls"] >= 3, client
        # Include named code sections in both a recompiled and a retained file.
        size = sum(f.get("code_bytes", 0) for row in rows.values() for f in row["functions"])
        assert f"1 recompiled, 1 changed, 3 cross-file inlines, {size} final code bytes" in stats, stats
        main = next(f for f in client["functions"] if f["name"] == "main")
        targets = {b["target"] for b in main["direct_branches"]}
        assert not targets.intersection({"_plus", "_mix", "_observed"}), targets
        assert {"_fixed", "_weak_value", "_actual"} <= targets, targets
        assert any(f.get("symbol") == "_plus" for f in rows[str(provider)]["functions"])
        assert "_plus" in run("nm", "program").stdout
    assert "program.h" in caller.with_suffix(".d").read_text()
    for flags in (["-O2"], ["-g"], ["-fno-inline"]):
        rows, stats = compile_program(flags)
        assert not any(r["cross_file_inlines"] for r in rows.values()) and "whole program" not in stats
    for flags in (["-c"], ["--emit-archive", "program.a"], ["-r", "-o", "merged.o"],
                  ["-dynamiclib", "-o", "program.dylib"]):
        result = run(*CC, "-O3", "--facts", *flags, *files)
        assert all(json.loads(line)["cross_file_inlines"] == 0 for line in result.stdout.splitlines())
    rows, stats = compile_program([], [caller, provider.with_suffix(".o")])
    assert not rows[str(caller)]["cross_file_inlines"] and "whole program" not in stats

    # A declaration alone cannot authorize substitution by spelling.
    # An incompatible signature is tested at link time only.
    mismatch = source("mismatched.c", "unsigned plus(unsigned); int main(void){return plus(4);}")
    result = run(*CC, "-O3", "--facts", provider, mismatch, "-o", "mismatch")
    assert all(json.loads(line)["cross_file_inlines"] == 0 for line in result.stdout.splitlines())
    stale = Path("program").read_bytes()
    broken = source("invalid-leaf.c", "int f(void){return nowhere;}")
    error = run(*CC, "-O3", "--facts", "--batch-size", "1", *files, broken, "-o", "program", fails=True)
    assert not error.stdout and "unknown variable" in error.stderr
    assert Path("program").read_bytes() == stale
    assert compile_program([])[0] == reference
    print("ok   cross-file inlining, names, signatures, side effects, linkage and failed build isolation")


def optimized_loops():
    unit = source("loop-layout.c", r"""
#include <stdio.h>
static unsigned step(unsigned x, unsigned k) { return (x ^ k) * 33u; }
unsigned straight(unsigned x, unsigned n) {
    for (unsigned i=0; i<n; i++) x=step(x,i);
    return x;
}
unsigned repeat(unsigned x, unsigned n) {
    while (n) x=step(x,--n);
    return x;
}
unsigned adjacent(int n) {
    unsigned x=13;
    int a=n, b=n, c=n;
    while (a-->0);
    while (b-->0) while (c-->0) {
        if (c==3) continue;
        if (c==5) break;
        x=step(x,c);
    }
    while (n>0) for (int i=0; i<4; i++) {
        x=step(x,n);
        if (i==3) --n;
    }
    while (0) return 99;
    return x;
}
unsigned walk(int n) {
    unsigned x=37;
    int i=0, j=0, steps=0;
    if (n==3) goto middle;
    for (; i<n; ++i, ++steps) {
        if (i==0) continue;
        middle:
        for (j=1; j<=i; ++j) {
            if (j%7==0) continue;
            switch ((i+j)%8) {
                case 0: x+=3; continue;
                case 1: x=step(x,j); break;
                case 2: x=x*3+1;
                case 3: x^=i; break;
                case 4: ++x; break;
                case 5: x-=j; break;
                case 6: if (i>12) goto done; break;
                default: x=7;
            }
            if (j==11) break;
        }
        for (j=0; j<2; ++j) for (int k=0; k<3; k++) x=step(x,j+k);
    }
    done:
    for (;;){ if (i--<=0) break; x=step(x,i); }
    for (; j<31; ++j);
    for (int k=0; k<n;) { x+=k++; }
    return x+steps+j;
}
int clauses(int n) {
    int x=0;
    for (int i=0; ({ int b=0; for (int j=0; j<n; ++j) b++; i<b; });
         ({ for (int j=0; j<2; ++j) x+=j; ++i; })) {
        if (i%3) continue;
        int a[i+1];
        a[i]=i*5;
        x+=a[i];
    }
    return x;
}
int label(int n) {
    void *p = &&add;
    int x=0;
    for (int i=0; i<n; ++i) {
        if (i==5) goto *p;
        x+=i;
        add: x++;
    }
    return x;
}
int main(void) {
    for (int i=0; i<64; ++i)
        printf("%u %u %u %u %d %d\n", straight(43,i), repeat(97,i), adjacent(i), walk(i), clauses(i), label(i));
    return 0;
}
""")
    run(*CLANG, "-std=gnu99", unit, "-o", "loops-oracle")
    expected = run("./loops-oracle").stdout
    for flags in ([], ["-fno-jump-tables"], ["-fno-inline"], ["-g"]):
        run(*CC, "-std=gnu99", "-O3", *flags, unit, "-o", "loops")
        assert run("./loops", timeout=10).stdout == expected, flags
        if not flags:
            asm = run("otool", "-tvV", "loops").stdout
            for name, end in [("straight", "repeat"), ("repeat", "adjacent")]:
                body = asm.split(f"_{name}:\n")[1].split(f"_{end}:")[0]
                assert len(re.findall(r"\sb\s", body)) <= 1 and "_step" not in body, body
                assert re.search(r"\b(b\.\w+|cbnz|cbz)\s", body), body
    print("ok   optimized loop layout, nested clauses, continues, switch tables, VLAs and goto targets")


def scaled_products():
    # All shifted-add and shifted-subtract factors, including a high bit
    # that makes both encodings equivalent under unsigned wraparound.
    funcs, calls = [], []
    for bits, typ, suffix in [(32, "unsigned", "u"), (64, "unsigned long", "ul")]:
        mask = (1 << bits) - 1
        for power in range(1, bits):
            for op, sign in (("add", 1), ("sub", -1)):
                factor = (1 + sign * (1 << power)) & mask
                name = f"{op}{bits}_{power}"
                funcs.append(f"{typ} {name}({typ} x){{return x * {hex(factor)}{suffix};}}")
                calls.append(f'printf("%lu\\n", (unsigned long){name}(v));')
    code = source("scaled.c", "\n".join(funcs))
    # Use a Clang caller to check the standalone functions, then compile
    # both translation units together and check every expanded sequence.
    harness = source("check-scaled.c", """
#include <stdio.h>
""" + "\n".join(f.split("{")[0] + ";" for f in funcs) + """
int main(void){
    unsigned long v=0;
    for (int i=0; i<41; ++i) {
""" + "\n".join(calls) + """
        v = v * 6364136223846793005ul + 1442695040888963407ul;
    }
    return 0;
}
""")
    run(*CLANG, "-c", harness)
    run(*CLANG, "check-scaled.o", code, "-o", "products-oracle")
    expected = run("./products-oracle").stdout
    run(*CC, "-O1", "-c", code)
    listing = run("otool", "-tv", "scaled.o").stdout
    instructions = re.findall(r"^[0-9a-f]{16}\s+(\w+)", listing, re.MULTILINE)
    assert len(instructions) == 2 * len(funcs) and set(instructions) == {"add", "sub", "ret"}, listing
    run(*CLANG, "check-scaled.o", "scaled.o", "-o", "products")
    assert run("./products").stdout == expected
    result = run(*CC, "--facts", "-O3", harness, code, "-o", "products")
    assert json.loads(result.stdout.splitlines()[0])["cross_file_inlines"] == len(funcs)
    assert run("./products").stdout == expected
    print(f"ok   {len(funcs)} shifted products and {41 * len(funcs):,} results match Clang")


def program_batches():
    # Cross the default group boundary with independent caller snapshots.
    # The same symbol name appears at a different index in each caller.
    common = source("adjust.c", "unsigned adjust(unsigned n){return n*5u+1u;}\n")
    clients, prototypes, calls = [], [], []
    for i in range(67):
        name = f"value_{i}"
        prefix = "".join(f"int unused{j}(void);\n" for j in range(i % 13))
        clients.append(source(name + ".c", prefix + f"""
#define K {i}u
unsigned adjust(unsigned);
unsigned {name}(unsigned n) {{ return K ^ adjust(n+K); }}
"""))
        prototypes.append(f"unsigned {name}(unsigned);")
        calls.append(f"v+={name}(43);")
    main = source("gather.c", "#include <stdio.h>\n" + "\n".join(prototypes)
                  + "\nint main(void) { unsigned v=0;\n" + "\n".join(calls)
                  + '\nprintf("%u\\n",v);return 0;}\n')
    expected = sum(i ^ ((43+i)*5+1) for i in range(len(clients)))
    files = [*clients, main, common]
    results = []
    for size in (17, 128):
        result = run(*CC, "--batch-size", str(size), "--repeat", "2", "--facts", "-O3", "-fuse-ld=metal",
                     *files, "-o", "gather")
        assert run("./gather").stdout == f"{expected}\n"
        rows = [json.loads(line) for line in result.stdout.splitlines()]
        assert [r["input"] for r in rows] == list(map(str, files))
        assert [r["cross_file_inlines"] for r in rows] == [1]*len(clients)+[0, 0]
        results.append(rows)
    assert results[0] == results[1]

    guest = source("guest.c", """
unsigned adjust(unsigned);
unsigned long _start(unsigned long id, unsigned long count) { return adjust(id)+count; }
""")
    result = run(*CC, "-O3", "--facts", "--emit-elf", "guest.elf", guest, common)
    assert json.loads(result.stdout.splitlines()[0])["cross_file_inlines"] == 1
    assert Path("guest.elf").read_bytes().startswith(b"\x7fELF")
    print("ok   67 recompiled callers across batch boundaries and a freestanding ELF image")


def folded_calls():
    # One helper only becomes a leaf after a private call is eliminated.
    # Its result should flow into another import, then into the branch.
    leaf = source("fold-leaf.c", """
unsigned scale(unsigned x) { return x*33u + 7u; }
static unsigned plus(unsigned x) { return x+1; }
unsigned inc(unsigned x) { return plus(x); }
int check(int x) { return x<0; }
int pass(int x) { return x; }
""")
    app = source("fold-app.c", r"""
#include <stdio.h>
unsigned scale(unsigned);
unsigned inc(unsigned);
int check(int);
int pass(int);
static volatile int calls;
int tick(void) { ++calls; return -3; }
unsigned magic(void) { return scale(inc(4)); }
int folded(void) { if (check(7)) return tick(); return 10; }
int main(void) {
    int live = check(pass(tick()));
    unsigned r = magic();
    int s = folded();
    printf("%u %d %d %d\n", r, s, live, calls);
    return 0;
}
""")
    for flags in ([], ["-fuse-ld=metal", "--batch-size", "1", "--repeat", "2"]):
        result = run(*CC, "-O3", "--facts", *flags, leaf, app, "-o", "fold-app")
        assert run("./fold-app").stdout == "172 10 1 1\n"
        row = json.loads(result.stdout.splitlines()[1])
        assert row["cross_file_inlines"] == 5, row
        functions = {f["name"]: f for f in row["functions"]}
        for name in ["magic", "folded"]:
            f = functions[name]
            assert f["constant_folds"] and not f["calls"] and f["code_bytes"] == 8, f
        assert any(b["target"] == "_tick" for b in functions["main"]["direct_branches"])
    print("ok   constants across nested calls, dead branches and live side effects")


def forwarding_chains():
    # The forwarding bodies remain single tail branches. Resolve the
    # terminal leaf into main, even across reordered batches and a chain
    # including the caller's file. Cycles never supply a leaf.
    caller = source("chain.c", r"""
#include <stdio.h>
unsigned second(unsigned, unsigned);
unsigned first(unsigned x, unsigned y) { return second(x,y); }
unsigned twice(unsigned x) { return second(x,2) + second(x,3); }
unsigned cycle1(unsigned);
unsigned (*keep)(unsigned, unsigned) = first;
unsigned maybe(unsigned v) { return v ? cycle1(v) : 0; }
int main(void) {
    for (unsigned i=0; i<30; ++i)
        printf("%u %u %u %u %u\n", first(i,7), keep(i,4), maybe(0), second(i,5), twice(i));
    return 0;
}
""")
    middle = source("middle.c", """
unsigned last(unsigned, unsigned);
unsigned second(unsigned x,unsigned y) { return last(x,y); }
unsigned cycle2(unsigned);
unsigned cycle1(unsigned x) { return cycle2(x); }
""")
    leaf = source("leaf.c", """
unsigned last(unsigned x,unsigned y) { return (x^y)*33u; }
unsigned cycle1(unsigned);
unsigned cycle2(unsigned x) { return cycle1(x); }
""")
    files = [caller, middle, leaf]
    run(*CLANG, *files, "-o", "chain-oracle")
    expected = run("./chain-oracle").stdout
    for flags, inputs in [([], files), (["--batch-size", "1", "-fuse-ld=metal"], files[::-1])]:
        result = run(*CC, "-O3", "--facts", *flags, *inputs, "-o", "chain")
        assert run("./chain").stdout == expected
        rows = [json.loads(line) for line in result.stdout.splitlines()]
        # Two ordinary callers share the same import. The third caller
        # is first(), whose one-instruction tail jump must remain intact.
        assert sum(row["cross_file_inlines"] for row in rows) == 4, rows
        functions = {f["name"]: f for row in rows for f in row["functions"]}
        for name, target in [("first", "second"), ("second", "last"), ("cycle1", "cycle2"), ("cycle2", "cycle1")]:
            f = functions[name]
            assert f["code_bytes"] == 4 and f["tail_calls"] == 1, f
            assert f["direct_branches"][0]["target"] == "_" + target, f
        for name in ["main", "twice"]:
            targets = {b["target"] for b in functions[name]["direct_branches"]}
            assert not targets.intersection({"_first", "_second"}), targets
        assert "_cycle1" in {b["target"] for b in functions["maybe"]["direct_branches"]}
    print("ok   transitive inlining through tail branches, preserved addresses and cycle rejection")


def scalar_leaves():
    source("leaf-types.h", """
int read_at(const int *, unsigned);
double scale(double, double);
float convert(float);
int folded(int);
signed char narrow(unsigned long);
int touch(volatile int *);
int sum5(int,int,int,int,int);
""")
    provider = source("leaf-types.c", """
#include "leaf-types.h"
int read_at(const int *p, unsigned i) { return p[i]; }
double scale(double x, double y) { return x*y+1.0; }
float convert(float x) { return x-2.5f; }
int folded(int x) { int k = 3 + 4; return x+k; }
signed char narrow(unsigned long x) { return (signed char)x; }
int touch(volatile int *p) { return *p; }
int sum5(int a,int b,int c,int d,int e) { return a+b+c+d+e; }
""")
    caller = source("scalar-client.c", r"""
#include <stdio.h>
#include "leaf-types.h"
int main(void) {
    int v[4] = {2,-7,9,31};
    volatile int z=9;
    for (int i=0; i<150; ++i) {
        z += 1;
        printf("%d %g %g %d %d %d %d\n", read_at(v,i%4), scale(i*0.25,0.75),
               convert(i*0.125f), folded(i), narrow(5*i), touch(&z), sum5(i,7,1,2,3));
    }
    return 0;
}
""")
    run(*CLANG, provider, caller, "-o", "scalar-oracle")
    expected = run("./scalar-oracle").stdout
    for flag in ("-fuse-ld=metal", "-fno-optimize-sibling-calls"):
        result = run(*CC, "-O3", "--facts", flag, caller, provider, "-o", "scalar")
        assert run("./scalar").stdout == expected
        client = json.loads(result.stdout.splitlines()[0])
        targets = {b["target"] for b in client["functions"][0]["direct_branches"]}
        assert {"_touch", "_sum5"} <= targets and client["cross_file_inlines"] == 5, client
    print("ok   cross-file pointer, real, narrow and folded values, volatile reads and arity limits")


def reused_arguments():
    # A later reference can read the right operand after its first
    # consumer. An expanded leaf must preserve the original argument,
    # even if the first consumer bypasses its virtual slot entirely.
    leaf = source("reuse-leaf.c", """
int twice(int x,int y){return x+y+y;}
double cancel(double x,double y){return x-y+y;}
""")
    app = source("reuse-app.c", r"""
#include <stdio.h>
int twice(int,int);
double cancel(double,double);
static int add(int x,int y){return x+y+y;}
static double more(double x,double y){return x+y+y;}
int local(int a,int b){return add(a,b);}
int imported(int a,int b){return twice(a,b);}
double weighted(double x,double a,double b){return more(x,a*b);}
double mixed(double x,int y){return more(x,y);}
double unchanged(double x,double a,double b){return cancel(x,a*b);}
int main(void){
    for(int i=-25;i<46;++i){
        int x=3*i+2, y=5-i;
        printf("%d %d %a %a %a\n",local(x,y),imported(x,y),weighted(x,y,0.25),
               mixed(x,y),unchanged(x,y,4.0));
    }
    return 0;
}
""")
    run(*CLANG, "-ffp-contract=off", app, leaf, "-o", "reuse-ref")
    expected = run("./reuse-ref").stdout
    for level in (1, 2, 3):
        result = run(*CC, f"-O{level}", "--facts", "--batch-size", "1", app, leaf, "-o", "reuse")
        assert run("./reuse").stdout == expected
        info = json.loads(result.stdout.splitlines()[0])
        assert info["cross_file_inlines"] == (2 if level == 3 else 0), info
        assert info["inlined_calls"] >= 3, info
    print("ok   repeated integer and floating arguments, products, conversions and cross-file calls")


def scalar_chains():
    # Keep each rounding point. Include subnormals, a NaN payload and
    # a product whose rounded value differs from a fused multiply-add.
    unit = source("chains.c", """
double right(double x,double y,double z){return x-y*z;}
long double mixed(double x,long double y,double z){return y-(x/z);}
float left(float x,float y,float z){return x*y+z;}
double convert(int n,double y){return (double)(float)(n*y);}
double spill(double x,double y,double z){
    return x-(y-(z-(x-(y-(z-(x-(y-(z-x*y))))))));
}
double join(int n,double x,double y,double z){return (n?x+y:y-z)*x;}
int branch(double x,double y,double z){return x*y<z?3:4;}
int compare(double x,double y,double z){return x>y-z;}
double identity(double x){return x;}
float second(int n,float x,float y){return y;}
_Float16 third(_Float16 x,int n,_Float16 y,_Float16 z){return z;}
""")
    caller = source("check-chains.c", r"""
#include <stdio.h>
double right(double,double,double), convert(int,double);
long double mixed(double,long double,double);
double spill(double,double,double), join(int,double,double,double);
float left(float,float,float), second(int,float,float);
double identity(double);
_Float16 third(_Float16,int,_Float16,_Float16);
int branch(double,double,double), compare(double,double,double);
int main(void){
    double data[]={0.,-0.,1.,-1.,0x1p-1074,0x1p-149,0x1.000002p0,0x1.fffffcp-1,
                   0x1.fffffffffffffp100, __builtin_inf(), __builtin_nan("123")};
    for(int i=0;i<11;++i) for(int j=0;j<11;++j) for(int k=0;k<11;++k){
        double a=data[i], b=data[j], c=data[k];
        union {double d; unsigned long u;} r={right(a,b,c)}, v={convert(i,b)},
            s={spill(a,b,c)}, t={join(k&1,a,b,c)}, u={mixed(a,b,c)};
        union {float f; unsigned u;} l={left(a,b,c)};
        printf("%lx %x %lx %lx %lx %lx %d %d %a %a %a\n",r.u,l.u,v.u,s.u,t.u,u.u,
               branch(a,b,c),compare(a,b,c),identity(a),second(i,b,c),(double)third(a,j,b,c));
    }
    return 0;
}
""")
    run(*CLANG, "-c", caller)
    run(*CLANG, "-ffp-contract=off", "check-chains.o", unit, "-o", "chains-ref")
    expected = run("./chains-ref").stdout
    for level in (0, 1, 2, 3):
        run(*CC, f"-O{level}", "-c", unit)
        run(*CLANG, "check-chains.o", "chains.o", "-o", "scalar-chains")
        assert run("./scalar-chains").stdout == expected
        if level == 1:
            listing = run("otool", "-tv", "chains.o").stdout
            for name, expected_ops in (("right", ["fmul", "fsub", "ret"]),
                                       ("mixed", ["fdiv", "fsub", "ret"]),
                                       ("identity", ["ret"])):
                body = listing.split(f"_{name}:\n")[1].split("\n_", 1)[0]
                ops = re.findall(r"^[0-9a-f]{16}\s+(\w+)", body, re.MULTILINE)
                assert ops == expected_ops, body
                if "fsub" in ops:
                    assert re.search(r"fsub\s+d0,", body), body
    print("ok   1,331 scalar input triples, bitwise Clang results, separate rounding and register forwarding")


def scalar_banks():
    # Eight arguments cover all 256 ways of interleaving the two
    # independent banks. A ninth also exercises the frame fallback
    # when neither incoming bank has spilled a parameter.
    funcs, calls = [], []
    real = ["_Float16", "float", "double", "long double"]
    integer = ["int", "long", "signed char", "unsigned short"]
    for mask in range(260):
        n = 8 if mask < 256 else 9
        bits = mask if n == 8 else (0x055, 0x1aa, 0x001, 0x1ff)[mask-256]
        types = [(real if bits & (1 << j) else integer)[j % 4] for j in range(n)]
        signature = ", ".join(f"{t} x{j}" for j, t in enumerate(types))
        value = " + ".join(f"(double)x{j}*{3**j}" for j in range(n))
        funcs.append(f"double bank{mask}({signature}){{return {value};}}")
        args = ",".join(f"i+{7*j}" for j in range(n))
        calls.append(f'printf("%a\\n",bank{mask}({args}));')
    code = source("banks.c", "\n".join(funcs))
    caller = source("call-banks.c", "#include <stdio.h>\n" + "\n".join(f.split("{")[0]+";" for f in funcs)
                    + "\nint main(void){for(int i=-53;i<=53;i+=7){\n" + "\n".join(calls) + "\n}return 0;}\n")
    run(*CLANG, "-c", caller)
    run(*CLANG, "call-banks.o", code, "-o", "banks-ref")
    expected = run("./banks-ref").stdout
    for level in (1, 3):
        run(*CC, f"-O{level}", "-c", code)
        run(*CLANG, "call-banks.o", "banks.o", "-o", "banks")
        assert run("./banks").stdout == expected
        body = run("otool", "-tv", "banks.o").stdout.split("_bank256:")[0]
        assert not re.search(r"\bsp\b", body), body[:600]
    print("ok   256 scalar argument bank layouts without frames and four nine-argument fallbacks")


def loop_matrix():
    # Vary both ends of the loop independently. Include joins on the
    # first and last operations of a clause, zero trips and empty bodies.
    tests = ["i<n", "n-i && i<n", "i<n && (v%7 || i<2)", "i<n ? i%5!=4 : 0",
             "i<n || i<2", "(v+=3, i<n)", "(double)i+0.25<n", "(long)i-(long)n<0",
             "(unsigned long)(i<n)<<52", "i<n && (i==0 || v&1)"]
    steps = ["++i", "i+=2", "(i&1)?(i+=2):++i", "v=next(v,i), ++i"]
    bodies = [";", """{
        if ((i&7)==1) continue;
        v=next(v,i);
        if ((v&7)==5 && i>8) break;
    }""", """{
        for (unsigned j=0; j<i; ++j) if (j%3) v=next(v,j);
        v ^= i;
    }"""]
    functions, calls = [], []
    for test in tests:
        for step in steps:
            for body in bodies:
                name = f"loop_{len(calls)}"
                functions.append(f"""
unsigned {name}(unsigned v, unsigned n) {{
    unsigned i=0;
    for (; {test}; {step}) {body}
    i=0;
    while ({test}) {{ {step}; {body} }}
    for (unsigned j=0; j<n%5; ++j) v=next(v,i+j);
    return v ^ i;
}}
""")
                calls.append(f'printf("%u\\n", {name}(n*123456789u,n));')
    kernel = source("loop-matrix.c", "unsigned next(unsigned,unsigned);\n" + "\n".join(functions))
    driver = source("loop-driver.c", "#include <stdio.h>\n" + "\n".join(f.split("{")[0] + ";" for f in functions) + """
unsigned next(unsigned x,unsigned k){return (x^k)*33u;}
int main(void) {
    for (unsigned n=0; n<33; ++n) {
""" + "\n".join(calls) + """
    }
    return 0;
}
""")
    run(*CLANG, driver, kernel, "-o", "matrix-oracle")
    expected = run("./matrix-oracle").stdout
    for flags in ([], ["-fno-inline"]):
        run(*CC, "-O3", *flags, kernel, driver, "-o", "loop-matrix")
        result = run("./loop-matrix", timeout=10).stdout
        assert result == expected, flags
    print(f"ok   {len(calls) * 33:,} loop results for short circuits, wide tests and final step joins")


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
    for level in ("-O1", "-O2", "-O3"):
        result = run(*CC, level, "--stats", "-c", unit)
        if level in ("-O2", "-O3"):
            assert int(re.search(r"(\d+) constant folds", result.stderr)[1]) > 10*count
        run(*CLANG, "fold.o", "fold-main.o", "-o", "check")
        actual = run("./check").stdout.splitlines()
        assert len(actual) == len(expected)
        for row,(a,b) in enumerate(zip(expected,actual)):
            assert a==b,(row//count,source_text[row%count+1],a,b)
    print(f"ok   -O2 and -O3 integer expressions, {count*trials} shuffled branch, loop, goto and switch results")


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
