import re
import random
import subprocess
from pathlib import Path

from .harness import CC, CLANG, INTEGER_TYPES, ROOT, run, source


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


def atomic_pointers():
    path = ROOT / "tests/atomic_pointers.c"
    for i, tool in enumerate((CLANG + ["-O2"], CC + ["-O0"], CC + ["-O3"])):
        run(*tool, "-std=c11", "-c", path, "-o", f"claim{i}.o")
        run(*tool, "-std=c11", "-DDRIVER", "-c", path, "-o", f"driver{i}.o")
    for i in range(3):
        for j in range(3):
            run(*CLANG, f"driver{i}.o", f"claim{j}.o", "-o", "pointers")
            run("./pointers")
    # Apple Clang rejects pointer compound assignments on atomic lvalues.
    unit = source("compound.c", """int main(void) {
        int a[5];
        _Atomic(int *) p = &a[2];
        if ((p += -1) != a+1 || (p -= -2) != a+3) return 1;
        return p != a+3;
    }""")
    run(*CC, "-std=c11", "-O3", "-fuse-ld=metal", unit, "-o", "compound")
    run("./compound")
    for code in (
        "void f(_Atomic(int *) *p){atomic_fetch_or(p,1);}",
        "void f(_Atomic(int *) *p){atomic_store(p,1);}",
        "void f(_Atomic(int *) *p){atomic_fetch_sub(p, p);}",
        "void f(_Atomic(int *) *p){long *v;atomic_compare_exchange_strong(p,&v,0);}",
        "void f(const _Atomic(int *) *p){atomic_exchange(p,0);}",
        "struct S; void f(_Atomic(struct S *) *p){++*p;}",
        "void f(int **p){atomic_fetch_add(p,1);}",
        "void f(int * _Atomic p){p+=0.5;}",
        "void f(){_Atomic(int *const) x;}",
        "int *p; _Atomic(int *) *q=&p;",
        "_Atomic(int *) p; int **q=&p;",
    ):
        run(*CC, "-std=c11", "-c", source("bad.c", "#include <stdatomic.h>\n" + code), fails=True)
    print("ok   atomic pointer strides, signed displacements, compare exchange and concurrent mixed callers")


def atomic_records():
    path = ROOT / "tests/atomic_records.c"
    for i, tool in enumerate((CLANG + ["-O2"], CC + ["-O0"], CC + ["-O3"])):
        run(*tool, "-std=c11", "-c", path, "-o", f"record{i}.o")
        run(*tool, "-std=c11", "-DDRIVER", "-c", path, "-o", f"driver{i}.o")
    for i in range(3):
        for j in range(3):
            run(*CLANG, f"driver{i}.o", f"record{j}.o", "-o", "records")
            run("./records")
    header = "#include <stdatomic.h>\nstruct S { int a, b; }; typedef _Atomic(struct S) Pair;\n"
    for code in (
        "struct A { char x[3]; }; _Atomic(struct A) a;",
        "struct A { char x[16]; }; _Atomic(struct A) a;",
        "struct A { int n; char data[]; }; _Atomic(struct A) a;",
        "_Atomic(struct Unknown) a;",
        "struct __attribute__((packed)) A { char b; Pair a; };",
        "int f(Pair *p){return p->a;}",
        "void f(Pair *p){atomic_fetch_add(p,1);}",
        "void f(Pair *p){atomic_store(p,3);}",
        "struct T { long n; }; void f(Pair *p, struct T t){atomic_store(p,t);}",
        "void f(Pair *p, long *e, struct S v){atomic_compare_exchange_strong(p,e,v);}",
        "void f(const Pair *p, struct S v){atomic_store(p,v);}",
    ):
        run(*CC, "-std=c11", "-c", source("bad.c", header + code), fails=True)
    print("ok   atomic records at four widths, alignment, snapshots and concurrent CAS across nine mixed builds")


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
