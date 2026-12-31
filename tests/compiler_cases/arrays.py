import random
from pathlib import Path

from .harness import CC, CLANG, mixed_calls, run, source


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
    print("ok   Clang/CMetal unions, homogeneous rows, indirect returns and large fixed and dynamic frames")
