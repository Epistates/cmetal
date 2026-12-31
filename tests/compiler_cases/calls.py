import re
import random
from pathlib import Path

from .harness import CC, CLANG, ROOT, run, source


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
