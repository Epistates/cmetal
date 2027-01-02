import re
import random
import subprocess
from pathlib import Path

from .harness import CC, CLANG, ROOT, run, source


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


def c23_parameters_and_labels():
    unit = source("unused.c", r"""
#include <stdarg.h>
typedef int T;
struct Triple { long a,b,c; };
int combine(T, int, struct Triple, double, int, int, int, int, int, int, int, int last) {
    T x = 2;
    return last + x;
}
static int count;
static int size(int n) { ++count; return n; }
int array(int n, int [size(n)], int m, int [m][size(n)]) { return count; }
int anonymous(int (*)(int), int, ...) {
    va_list ap;
    va_start(ap);
    int n = va_arg(ap, int);
    va_end(ap);
    return n;
}
int blocks(int n) {
    int sum = 0;
    for (int i = 0; i < n; ++i) {
        if (i % 2 == 0) goto next;
        sum += i;
    next:
    }
    switch (n) {
    case 1:
        int k = sum + 8;
        sum = k;
        break;
    case 3:
    case 5:
        goto add;
    default:
    }
    return sum;
add:
    typedef int Local;
    Local term = sum + n;
    return term;
}
""")
    caller = source("unused-main.c", r"""
struct Triple { long a,b,c; };
int combine(int,int,struct Triple,double,int,int,int,int,int,int,int,int);
int array(int, int *, int m, int [m][3]);
int anonymous(int (*)(int),int,...);
int blocks(int);
int main(void) {
    struct Triple triple = {7,8,9};
    int a[3], b[2][3];
    if (combine(0,1,triple,4.,5,6,7,8,9,10,11,40) != 42) return 1;
    if (array(3,a,2,b) != 2) return 2;
    if (anonymous(blocks, 0, 91) != 91) return 3;
    if (blocks(1) != 8 || blocks(3) != 4 || blocks(5) != 9 || blocks(6) != 9) return 4;
    return 0;
}
""")
    for i, tool in enumerate((CLANG, [*CC, "-O0"], [*CC, "-O3"])):
        for path in (unit, caller):
            run(*tool, "-std=c23", "-c", path, "-o", f"{path.stem}{i}.o")
    for i, j in ((0,0), (1,0), (0,1), (2,0), (0,2), (2,2)):
        run(*CLANG, f"unused{i}.o", f"unused-main{j}.o", "-o", "unused")
        run("./unused")
    for text in ("int f(int){return 1;}", "void f(void){tail:}", "void f(void){here: int x=1;}"):
        run(*CC, "-std=c17", "-c", source("old.c", text), fails=True)
    print("ok   C23 unnamed parameters, evaluated bounds, ABI slots and labels as block items")


def c23_empty_initializers():
    unit = source("empty23.c", r"""
#include <stdint.h>
#include <stddef.h>
struct Entry { unsigned a:3,b:5; int count; int *ptr; double weight; };
static struct Entry item = {.a=3,.b=27,.count=5,.ptr=&item.count,.a={},.count={},.ptr={}};
static int *p = {};
static bool ready = {};
static _Complex double pair = {};
static struct Entry *root = &(struct Entry){};
// Apple Clang cannot lower this static string override.
#ifdef __CMETAL__
static char text[1][6] = {"hello", [0][2]={}};
#else
static char text[1][6] = {"he\0lo"};
#endif
static int sizes;
static int size(int n) { ++sizes; return n; }
static int check(long a,long b,long c,long d,long e,long f,long g,long h,long i,long j) {
    return a+b+c+d+e+f+g+h+i+j != 55;
}
static int arrays(int n) {
    volatile long guard = 0xabcdef;
    int start = sizes;
    unsigned char a[size(n)] = {};
    int m[2][size(n)] = {};
    typedef int Row[n];
    Row q = {};
    struct Entry entries[n] = {};
    if (sizes - start != 2 || sizeof a != n || sizeof m != 8*n || sizeof q != 4*n) return 1;
#ifdef __CMETAL__
    if (((uintptr_t)a | (uintptr_t)m | (uintptr_t)entries) & 15) return 2;
#endif
    if (check(1,2,3,4,5,6,7,8,9,10)) return 3;
    unsigned char *bytes = (unsigned char *)entries;
    for (size_t j=0; j<sizeof entries; ++j) if (bytes[j]) return 4;
    for (int i=0;i<n;++i) {
        if (a[i] || m[0][i] || m[1][i] || q[i] || entries[i].a || entries[i].b ||
            entries[i].count || entries[i].ptr || entries[i].weight) return 4;
        a[i]=43; m[0][i]=17; m[1][i]=-2; q[i]=-1; entries[i].weight=1.;
    }
    return guard != 0xabcdef;
}
int main(void) {
    double d = {};
    bool b = {};
    int *ip = {};
    nullptr_t nil = {};
    volatile long x = {};
    _Alignas(16) double y = {};
    int m[3][2] = {{}, {3,5}, {}};
    static int internal[4] = {};
    struct Entry local = {.a=1,.b=12,.count=9,.ptr=&local.count,.a={},.count={},.ptr={}};
    struct Entry blank = {};
    int *q = (int[4]){};
    char msg[1][6] = {"hello", [0][2]={}};
    if (ready || p || pair || d || b || ip || nil || x || y || (int){} || internal[3]) return 6;
    if (item.a || item.b != 27 || item.count || item.ptr || local.a || local.b != 12 ||
        local.count || local.ptr || blank.b || root->count || root->ptr || blank.weight) return 7;
    if (m[0][0] || m[1][1] != 5 || m[2][1] || q[0] || q[3]) return 8;
    if (msg[0][2] || msg[0][3] != 'l' || text[0][2] || text[0][4] != 'o') return 9;
    for (int n = 1; n < 5000; n = n * 3 + 1)
        if (arrays(n) || arrays(n)) return 10;
    return 0;
}
""")
    for tool in (CLANG, *([*CC, f"-O{n}"] for n in range(4))):
        run(*tool, "-std=c23", unit, "-o", "empty23")
        run("./empty23")
    for code in ("int a[] = {};", "void f(void){int a[] = {};}", "int *p = (int[]){};",
                 "int f(void){return *(int[]){};}", "void f(int n){int a[n] = {0};}"):
        path = source("empty-reject.c", code)
        run(*CC, "-std=c23", "-c", path, fails=True)
    for code in ("int a = {};", "void f(void){int x = {};}", "void f(int n){int a[n] = {};}"):
        run(*CC, "-std=c17", "-c", source("empty-reject.c", code), fails=True)
    print("ok   C23 empty initialization, overrides, padding, variable rows and exact dynamic sizes")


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
        # -E inserts conservative token gaps in CMetal. Keep whitespace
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


def c23_enumerations():
    unit = source("fixed23.c", r"""
typedef unsigned short Word;
enum Stamp : Word;
struct Message { enum Stamp stamp; unsigned char seq; };
static_assert(sizeof(struct Message)==4 && alignof(enum Stamp)==2);
enum Stamp : unsigned short { Low = 1, Size = sizeof(enum Stamp), High = 65535 };
enum Stamp : Word;
enum Delta : signed char { Min = -128, Next, Max = 127 };
enum Flag : bool { Off, On };
enum Count : unsigned long long { Last = 18446744073709551615ULL };
enum Debt : long long { First = -9223372036854775807LL - 1 };
enum Other : unsigned short { OtherHigh = 65535 };
typedef enum : unsigned char { ByteZero = 0, ByteMax = 255 } Byte;
enum Ordinary { Extended = 1ULL << 40 };
static_assert(_Generic(Low, unsigned short: 1, default: 0));
static_assert(_Generic(Next, enum Delta: 1, default: 0));
static_assert(_Generic((enum Stamp)High, enum Other: 0, default: 1));
#ifdef __CMETAL__
static_assert(_Generic(High, enum Other: 0, default: 1));
#endif
static_assert(_Generic(+High, int: 1, default: 0));
static_assert(_Generic(Last, unsigned long long: 1, default: 0));
static_assert(_Generic(On, bool: 1, default: 0));
static_assert(sizeof(Extended) == 8 && Size == 2 && Next == -127);
static_assert(sizeof(Byte) == 1 && sizeof(enum Debt) == 8);
struct Wrap { enum Inner : unsigned char { Token = 7 } tag; Byte data; };
static_assert(sizeof(struct Wrap) == 2);
enum Delta adjust(enum Delta, enum Stamp, enum Count, Byte, enum Flag, enum Debt);
struct Message update(struct Message, enum Stamp);
#ifdef CALLER
int main(void) {
    struct Message m = { High, ByteMax };
    if (adjust(Next, m.stamp, Last, m.seq, On, First) != Min) return 1;
    m = update(m, Low);
    if (m.stamp != Low || m.seq != 1 || m.stamp + High != 65536) return 2;
    enum Local : signed short;
    enum Local : short { Start = -9, Continue };
    enum Local l = Continue;
    if (l + 8 != 0 || sizeof l != 2) return 3;
    enum Stamp value = High;
    Word *p = &value;
    if (*p != 65535) return 4;
    if (_Generic((enum Stamp)value, enum Other: 1, default: 0)) return 5;
    return 0;
}
#else
enum Delta adjust(enum Delta d, enum Stamp s, enum Count n, Byte b, enum Flag f, enum Debt debt) {
    if (s != High || n != Last || debt != First || !f || b != ByteMax) return Max;
    return d - 1;
}
struct Message update(struct Message m, enum Stamp s) {
    m.stamp = s;
    m.seq += Size;
    return m;
}
#endif
""")
    compilers = [[*CLANG, "-std=c23", "-O2"], [*CC, "-std=c23", "-O0"], [*CC, "-std=gnu23", "-O3"]]
    for i, cc in enumerate(compilers):
        run(*cc, "-c", unit, "-o", f"base{i}.o")
        run(*cc, "-DCALLER", "-c", unit, "-o", f"call{i}.o")
    for i in range(len(compilers)):
        for j in range(len(compilers)):
            run(*CLANG, f"base{i}.o", f"call{j}.o", "-o", "fixed23")
            run("./fixed23")
    for invalid in (
        "enum E : float { A };", "enum E : void { A };", "typedef int *P; enum E : P { A };",
        "typedef short T[2]; enum E : T { A };", "enum E : bool { A = 2 };",
        "enum E : unsigned char { A = -1 };", "enum E : unsigned char { A = 256 };",
        "enum E : unsigned char { A = 255, B };", "enum E : signed char { A = -129 };",
        "enum E : short { A = 32767, B };", "enum E : bool { A, B, C };",
        "enum E : long long { A = 9223372036854775808ULL };",
        "enum E : long long { A = 9223372036854775807LL, B };",
        "enum E : unsigned long long { A = -1 };",
        "enum E : unsigned long long { A = 18446744073709551615ULL, B };",
        "enum E : short; enum E : unsigned short { A };", "enum E : int; enum E { A };",
        "enum E { A }; enum E : unsigned;", "enum E : int x;", "typedef enum E : int U;",
        "enum E : int { A }; enum E : int { B };", "enum E : int { X }; enum F : enum E { Y };",
    ):
        run(*CC, "-std=c23", "-c", source("reject-fixed.c", invalid + " int sink;"), fails=True)
    run(*CC, "-std=c17", "-c", source("before23.c", "enum E : char { A }; int object;"), fails=True)
    print("ok   C23 fixed enums, signed limits, forward declarations and nine cross compiler call pairs")


def c23_attributes():
    unit = source("attr23.c", r"""
#define USE(x) __has_c_attribute(x)
#define MARK maybe_unused
#if !defined(__has_c_attribute) || USE(MARK) < 201904L || !USE(__deprecated__)
#error failed macro expansion in attribute query
#endif
#if USE(x::unused) || USE(zero) || !USE(fallthrough) || !USE(_Noreturn)
#error failed feature check
#endif
#if USE(nodiscard) < 202003L || !__has_c_attribute(noreturn)
#error missing standard attribute
#endif
[[__maybe_unused__]] typedef int T;
[[noreturn]] void stop(int);
[[nodiscard("use " "this")]] static int bump(int v) { return v + 1; }
[[deprecated("replaced")]] [[maybe_unused]] static int old(void) { return 0; }
struct [[nodiscard]] Value { [[maybe_unused]] int n; };
enum [[maybe_unused]] Color { Red [[deprecated]], Green = 3 };
static int evaluate([[MARK]] int spare, T value [[maybe_unused]]) {
    [[maybe_unused, deprecated,]] int local = spare;
    [[MARK]] static int limit = 3;
    struct Value x = { value };
    switch (x.n) {
    case Green: {
        x.n = bump(x.n);
        [[__fallthrough__]];
    }
    default:
        x.n += limit;
    }
    return x.n;
}
int main(void) { return evaluate(2, 3) != 7 || evaluate(3, 1) != 4; }
""")
    for args in ([*CLANG, "-std=c23"], [*CC, "-std=c23", "-O0"], [*CC, "-std=gnu23", "-O3", "-fuse-ld=metal"]):
        run(*args, unit, "-o", "attr23")
        run("./attr23")

    # Start the first bracket in every byte lane, including the final
    # byte of the lexer chunk. The identifier is also a typedef name.
    parts = ["typedef int maybe_unused;\n"]
    pos = len(parts[0])
    for i in range(128):
        line = " " * ((i - pos) % 128) + f"[[maybe_unused]] int unused{i};\n"
        parts.append(line)
        pos += len(line)
    run(*CC, "-std=c23", "-c", source("lanes23.c", "".join(parts)))
    for invalid in (
        "[[noreturn]] int x;", "[[nodiscard]] int x;", "int f([[noreturn]] int p);",
        "[[maybe_unused(1)]] int x;", "[[deprecated()]] void g(void);",
        "[[nodiscard(7)]] int h(void);", "[[maybe_unused deprecated]] int x;",
        "[[maybe_unused] int x;", "[[", "[[not_supported]] int x;", "int x; [[maybe_unused]]",
        "void f(void) { [[fallthrough]]; }", "int f(void){return [[maybe_unused]] 1;}",
        "int f(int x){switch(x){case 0: [[fallthrough]]; x++; default: break;}return x;}",
        "int f(int x){switch(x){case 0: [[fallthrough(1)]]; default: break;}return x;}",
    ):
        run(*CC, "-std=c23", "-c", source("bad-attr.c", invalid), fails=True)
    for probe in ("()", "(77)", "(a:b)", "(a::)", "(a, b)", "(maybe_unused", ""):
        run(*CC, "-std=c23", "-E", source("probe.c", "#if __has_c_attribute" + probe + "\n#endif\n"),
            fails=True)
    run(*CC, "-std=c17", "-c", source("probe.c", "#ifdef __has_c_attribute\n#error C23 only\n#endif\nint object;\n"))
    run(*CC, "-std=c17", "-c", source("probe.c", "[[maybe_unused]] int x;"), fails=True)
    print("ok   C23 attribute queries, declaration and switch annotations, split ranges and invalid uses")


def c23_constexpr():
    header = """
        #include <stddef.h>
        #include <stdint.h>
        constexpr int width = 7, columns = width + 2;
        constexpr static unsigned long long mask = (1ull << 55) | 17;
        constexpr auto scale = 0.125;
        constexpr void *nothing = nullptr;
        constexpr bool active = true;
        constexpr unsigned align = 32;
        typedef signed char byte;
        static constexpr byte delta = -8;
        enum { count = columns * 2 };
        struct S { int n : width; byte bytes[columns]; };
        static_assert(count == 18 && delta == -8 && mask >> 55 == 1);
        static_assert(active && sizeof(struct S) >= columns);
        static_assert(_Generic(&width, const int *: 1, default: 0));
        static_assert(_Generic(&nothing, void *const *: 1, default: 0));
        const int *peer(void);
    """
    left = source("values.c", header + """
        static const int *p = &width;
        int cache[columns];
        static int shadow(int width) {
            int a[width];
            return (int)(sizeof a / sizeof *a);
        }
        static int unique(const int *p) {
            constexpr int local = width + 1;
            if (p) return &local != p && *p == 8;
            return unique(&local);
        }
        int main(void) {
            static constexpr int zero = {};
            constexpr int n = { count - 1 };
            auto constexpr limit = mask + n;
            constexpr double weight = scale * 4;
            static constexpr long long val = (long long)limit + delta;
            static int stored = n * 3;
            static_assert(n == 17 && limit - mask == 17);
            static_assert(val - mask == 9);
            int a[n];
            alignas(align) int target;
            struct S s = { -3 };
            if (scale != .125 || weight != .5 || nothing != nullptr || zero) return 1;
            if ((uintptr_t)&target % 32 || sizeof(a) != 17*sizeof(int)) return 2;
            if (p != &width || peer() == p || *peer() != *p || !unique(nullptr)) return 3;
            if (s.n != -3 || shadow(5) != 5 || stored != 51) return 4;
            { int width = 2; { constexpr int width = 101; static_assert(width == 101); } }
            static_assert(width == 7);
            switch (n) { case count-1: return 0; default: return 5; }
        }
    """)
    right = source("peer.c", header + "const int *peer(void) { return &width; }")
    for tool in (CLANG + ["-O2"], CC + ["-O0"], CC + ["-O3", "-fuse-ld=metal"]):
        run(*tool, "-std=c23", left, right, "-o", "values")
        run("./values")
    for code in (
        "constexpr int i;", "int i; constexpr int n=i;", "int f(); constexpr int i=f();",
        "extern constexpr int i=3;", "thread_local constexpr int i=3;",
        "volatile constexpr int x=42;", "constexpr _Atomic(int) x=0;",
        "constexpr bool x=2;", "constexpr unsigned long long x=-1;",
        "constexpr int x=3.5;", "constexpr float f=16777217;", "constexpr short x=32768;",
        "int i; constexpr int *p=&i;", "constexpr int *p=(int*)1;",
        "constexpr int *p=0; void f(){p=0;}", "constexpr int x=2; void f(){x++;}",
        "int f(int x){constexpr int y=x; return y;}",
        "constexpr int x=1; int f(int x){constexpr int y=x; return y;}",
        "constexpr int x=1; void f(int x){static_assert(x);}",
        "constexpr int x=8; void f(int x){alignas(x) int a;}",
        "constexpr int x=8; void f(int x){struct S { int a[x]; };}",
        "constexpr int x=8; void f(int x){struct S { int a:x; };}",
        "constexpr int x=1; void f(){constexpr int x=x;}",
        "constexpr int x=1; constexpr int x=1;",
    ):
        path = source("invalid.c", code)
        run(*CLANG, "-std=c23", "-c", path, fails=True)
        run(*CC, "-std=c23", "-c", path, fails=True)
    run(*CC, "-std=c17", "-c", source("earlier.c", "int constexpr = 1;"))
    print("ok   C23 scalar constexpr types, scopes, constant expressions, storage and exact conversions")


def c23_constexpr_aggregates():
    unit = source("tree.c", """
        #include <stddef.h>
        #include <stdint.h>
        constexpr int count = 3;
        enum { A = 2 };
        struct Pt { long x; unsigned char y; };
        struct Box { struct Pt lo, hi; int *link; double scale; };
        struct Flags { int small:4; unsigned part:3; };
        constexpr struct Box bounds = { .lo = { -1, 3 }, .hi = { 1LL<<40, count+2 },
                                        .link = nullptr, .scale = 0.125 };
        constexpr int sizes[count] = { 3, A, 9 };
        constexpr int matrix[][2] = { { 1, 2 }, [2] = { 9, 10 } };
        constexpr char word[] = "tree";
        static const long *edge = &bounds.hi.x;
        static const int *middle = &sizes[1];
        int main(void) {
            constexpr int scale = count + 4;
            constexpr struct Box local = { .lo.y = scale + 1, .hi = { 8, 16 }, .scale = 0.25 };
            static constexpr struct Flags flags = { -8, scale };
            constexpr struct Pt points[] = { { 5, 6 }, [2] = { -1, 255 } };
            constexpr long long offsets[3] = { [1] = -2, 1LL << 48 };
            constexpr int more[3] = {};
            constexpr char value[6] = { "tree" };
            const struct Pt *p = &points[2];
            const struct Box *b = &local;
            if (bounds.lo.x != -1 || *edge != 1LL << 40 || bounds.hi.y != 5 || *middle != A) return 1;
            if (bounds.link || bounds.scale != 0.125 || b->lo.y != 8 || b->hi.x != 8 || b->link) return 2;
            if (local.scale != 0.25 || flags.small != -8 || flags.part != 7) return 3;
            if (points[1].x || p->x != -1 || p->y != 255 || sizeof points != 3*sizeof *p) return 4;
            if (offsets[0] || offsets[1] != -2 || offsets[2] != 1LL << 48 || more[1]) return 5;
            if (sizeof matrix != 6*sizeof(int) || matrix[1][1] || matrix[2][1] != 10) return 6;
            if (sizeof word != 5 || word[3] != 'e' || value[4] || value[5]) return 7;
            if (!_Generic(&local, const struct Box *: 1, default: 0)) return 8;
            return 0;
        }
    """)
    for tool in (CLANG + ["-O2"], CC + ["-O0"], CC + ["-O3", "-fuse-ld=metal"]):
        run(*tool, "-std=c23", unit, "-o", "tree")
        run("./tree")
    for code in (
        "int n; constexpr int v[2]={1,n};",
        "int n; constexpr int *v[2]={0,&n};",
        "int f(int n){constexpr int v[]={n}; return v[0];}",
        "int f(int n){constexpr int v[n]={}; return v[0];}",
        "typedef unsigned char T; constexpr T t[2]={1,256};",
        "constexpr float v[]={0.1};",
        r'constexpr unsigned char v[]="ok" "\xff";',
        r'int f(){constexpr signed char v[]=u8"\xff";return v[0];}',
        "constexpr int v[]={1,2}; int f(){return ++v[1];}",
        "struct P { int a; }; constexpr struct P x={1}; void f(){x.a=1;}",
        "struct S { volatile int x; }; struct P { struct S a; }; constexpr struct P p={};",
        "struct S { _Atomic int x; }; constexpr struct S s={};",
        "struct S { int *restrict x; }; constexpr struct S s={};",
        "struct S { unsigned char x; }; int f(){constexpr struct S s={-1};return s.x;}",
    ):
        path = source("invalid.c", code)
        run(*CLANG, "-std=c23", "-c", path, fails=True)
        run(*CC, "-std=c23", "-c", path, fails=True)
    print("ok   C23 constexpr arrays and records, nested designators, exact values and recursive qualifications")


def c23_constexpr_members():
    unit = source("members.c", """
        struct Range { int start, end; };
        struct Box { struct Range x, y; double scale; };
        constexpr int base = 2;
        constexpr struct Box limits = { .y = { -base, 9 }, .x = { .end = base * 4 }, .scale = 0.5 };
        constexpr struct Range derived = { limits.y.end, limits.x.end };
        constexpr double scale = limits.scale * 3;
        static_assert(limits.x.start == 0);
        static_assert(derived.end == 8 && derived.start == 9);
        static const int *p = &limits.y.start;
        static int check(int base) {
            constexpr int n = limits.y.start;
            static_assert(n == -2);
            constexpr struct Range copy = { .start = n, .end = limits.x.end };
            static int value = copy.start + 1;
            switch (base) {
                case copy.end: return value;
                default: return base;
            }
        }
        int main(void) {
            if (check(8)!=-1 || check(3)!=3 || *p!=-2 || scale!=1.5) return 1;
            if (limits.x.end != derived.end || limits.y.end != 9) return 2;
            return 0;
        }
    """)
    for tool in (CLANG + ["-O2"], CC + ["-O0"], CC + ["-O3", "-fuse-ld=metal"]):
        run(*tool, "-std=c23", unit, "-o", "members")
        run("./members")
    header = "struct S { int x; }; constexpr struct S s={2};"
    for code in (
        "constexpr int m=s.missing;",
        "constexpr struct S t={.x=t.x};",
        "int f(struct S s){constexpr int k=s.x; return k;}",
        "int f(struct S s){static_assert(s.x==2);return 0;}",
        "int f(struct S s){enum{M=s.x};return M;}",
    ):
        path = source("invalid.c", header + code)
        run(*CLANG, "-std=c23", "-c", path, fails=True)
        run(*CC, "-std=c23", "-c", path, fails=True)
    print("ok   C23 nested constexpr fields, omitted members, conversions and definition scope")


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
        "void g(int a){if(a) label: int x=0;}", "int f(int n){goto L; int a[n]; L: return n;}",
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
