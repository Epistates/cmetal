import re
import random
from pathlib import Path

from .harness import CC, CLANG, run, source, tokens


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


def line_directives():
    source("again.h", r'''
#line BASE AS_TEXT(FILE)
const char *NAME = __FILE__;
int LINE = __LINE__;
''')
    unit = source("generated.c", r'''
#define TEXT(x) #x
#define AS_TEXT(x) TEXT(x)
#define BASE 600
#define FILE first.idl
#define NAME first
#define LINE a
#define NUMBER 300
#line NUMBER "dir/na\u00efve\\schema\".c"
const char *p = __FILE__;
int p1 = __LINE__;
#include "again.h"
int p2 = __LINE__;
#undef BASE
#undef FILE
#undef NAME
#undef LINE
#define BASE 900
#define FILE second.idl
#define NAME second
#define LINE b
#include "again.h"
#line __LINE__
int p3 = __LINE__;
const char *q = __FILE__;
#line 00042
int p4 = __LINE__;
#if 0
#line BOOM
#endif
#line 12 "end.c"
\
int p5 = __LINE__;
int same(const char *x,const char *y) {
    while (*x && *x == *y) { ++x; ++y; }
    return *x == *y;
}
int main(void) {
    if (a != 601 || b != 901 || p1 != 301 || p2 != 303 || p4 != 42 || p5 != 13) return 1;
    if (!same(p,q) || !same(first,"first.idl") || !same(second,"second.idl")) return 2;
    return 0;
}
''')
    expected = run(*CLANG, "-E", "-P", unit).stdout
    actual = run(*CC, "-E", unit).stdout
    assert tokens(actual) == tokens(expected), (actual, expected)
    run(*CC, "-MD", "-MF", "generated.d", unit, "-o", "generated")
    run("./generated")
    dependencies = Path("generated.d").read_text()
    assert "again.h" in dependencies and ".idl" not in dependencies and "schema" not in dependencies
    source("bad-line.h", '#line 41 "header.in"\nint value = 1;\n')
    for code, target in (
        ('int f(){return lost;}', "src/recipe.in:72:16:"),
        ('#error failure', "src/recipe.in:72:1:"),
        ('#include "does-not-exist.h"', "src/recipe.in:72:10:"),
        ('#line 90\nint bad(){return missing;}', "src/recipe.in:90:18:"),
        ('#line 0', "src/recipe.in:72:1:"),
    ):
        unit = source("bad-line.c", '#line 70 "src/recipe.in"\r\n#include "bad-line.h"\r\n\r\n' + code + "\r\n")
        result = run(*CC, "-c", unit, fails=True)
        assert target in result.stderr and code.splitlines()[-1] in result.stderr, result.stderr
    source("bad-line.h", '#line 61 "input.idl"\nint f(){return unknown;}\n')
    result = run(*CC, "-c", "bad-line.c", fails=True)
    assert "src/recipe.in:72:1:" in result.stderr, result.stderr
    unit = source("bad-line.c", '#include "bad-line.h"\n#line 50 "late.c"\nint x;\n')
    result = run(*CC, "-c", unit, fails=True)
    assert "input.idl:61:16:" in result.stderr, result.stderr
    for arg in ("", "-1", "0x20", "33U", "2147483648", "429496729743", '22 L"a"', "9 extra",
                '1 "unterminated', '2 "x" "y"', '3 "bad\\0name"'):
        unit = source("bad-line.c", f"#line {arg}\n")
        assert "#line" in run(*CC, "-E", unit, fails=True).stderr
    print("ok   #line macros, escaped names, physical include lookup, repeated visits and diagnostics")


def line_debug_info():
    source("shared-line.h", '#line 401 "first.gen"\nstatic int f(int a) { return a + __LINE__; }\n')
    paths = [source(f"unit{i}.c", f'''#include "shared-line.h"
#line 201 "unit{i}.gen"
int run{i}(int a) {{
    int x = f(a);
#line 940
    return x + 2;
}}
''') for i in range(3)]
    objects = [p.with_suffix(".o") for p in paths]
    run(*CC, "-g", "-O0", "-c", "--repeat", "2", *paths)
    before = [p.read_bytes() for p in objects]
    run(*CC, "-g", "-O0", "-c", "--no-share-headers", *reversed(paths))
    for i, path in enumerate(objects):
        assert before[i] == path.read_bytes()
        info = run("xcrun", "dwarfdump", "--debug-line", path).stdout
        rows = set(re.findall(r"^0x[0-9a-f]+\s+(\d+)\s+\d+\s+(\d+)", info, re.M))
        assert "first.gen" in info and f"unit{i}.gen" in info, info
        assert {("401","3"), ("202","4"), ("940","4")} <= rows, info
        run("xcrun", "dwarfdump", "--verify", path)
    unit = source("large-line.c", '#line 2147483647 "large.in"\nint f(void) {\nreturn 1;\n}\n#line 1 "small.in"\nint g(void){return 2;}\n')
    run(*CC, "-g", "-c", unit)
    run("xcrun", "dwarfdump", "--verify", "large-line.o")
    print("ok   #line maps in DWARF, shared headers and large line deltas")


def target_limits():
    names = """
__SCHAR_MAX__ __SHRT_MAX__ __INT_MAX__ __LONG_MAX__ __LONG_LONG_MAX__
__INT8_MAX__ __UINT8_MAX__ __INT16_MAX__ __UINT16_MAX__ __INT32_MAX__ __UINT32_MAX__
__INT64_MAX__ __UINT64_MAX__ __INTMAX_MAX__ __UINTMAX_MAX__ __INTPTR_MAX__ __UINTPTR_MAX__
__SIZE_MAX__ __PTRDIFF_MAX__ __BOOL_WIDTH__ __LLONG_WIDTH__ __POINTER_WIDTH__
__UINTPTR_WIDTH__ __INTMAX_WIDTH__ __UINTMAX_WIDTH__
__FLT16_MANT_DIG__ __FLT_MANT_DIG__ __DBL_MANT_DIG__ __LDBL_MANT_DIG__
"""
    # Compare literal suffixes as well as values. A source with no
    # directives must take the same path as a header or macro expansion.
    unit = source("limits_target.c", names)
    expected = run(*CLANG, "-E", "-P", unit).stdout.split()
    assert len(expected) == len(names.split()) and all(item[0].isdigit() for item in expected)
    assert run(*CC, "-E", unit).stdout.split() == expected
    unit = source("limits_plain.c", "unsigned long long limits[] = {" + ",".join(names.split()) + "};")
    run(*CC, "-c", unit, "-o", "limits_predefined.o")
    unit.write_text("unsigned long long limits[] = {" + ",".join(expected) + "};")
    run(*CC, "-c", unit, "-o", "limits_literal.o")
    assert Path("limits_predefined.o").read_bytes() == Path("limits_literal.o").read_bytes()
    typed = source("limits_types.c", """
#if !defined(__LONG_LONG_MAX__) || __INT_MAX__ != 2147483647 || __DBL_MANT_DIG__ != 53
#error wrong target limits
#endif
#define LIMIT(T) __ ## T ## _MAX__
#define CHECK(T, type) _Static_assert(_Generic(LIMIT(T), type: 1, default: 0), "wrong type")
CHECK(UINT32, unsigned int);
CHECK(INT64, long long);
CHECK(INTMAX, long);
CHECK(SIZE, unsigned long);
CHECK(UINT64, unsigned long long);
""")
    run(*CC, "-std=c11", "-c", typed, "-o", "limit_types.o")
    print("ok   Darwin integer limits, literal suffixes, widths and floating precision match Clang")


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
