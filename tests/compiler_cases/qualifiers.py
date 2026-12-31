import re
from pathlib import Path

from .harness import CC, CLANG, INTEGER_TYPES, ROOT, run, source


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
