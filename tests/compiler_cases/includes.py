import re
from pathlib import Path

from .harness import CC, CLANG, run, source, tokens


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
