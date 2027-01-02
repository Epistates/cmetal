import re
import random
from pathlib import Path

from .harness import CC, CLANG, ROOT, run, source


def compound_call_order():
    # The call can modify the target itself. Its write must precede
    # the single read/modify/write operation, even across a join.
    program = source("compound-order.c", """
typedef int Vec __attribute__((vector_size(16)));
static unsigned cells[2] = {2, 77};
static int indices, calls;
static int index_once(void) { ++indices; return 0; }
static unsigned set(void) { ++calls; cells[0] |= 128u; return 1; }
static int replace(int *p) { *p = 9; return 3; }
static volatile struct Bits { unsigned b:6, rest:8; } bits;
static int reset_bits(void) { bits.b = 31; bits.rest = 217; return 2; }
static int inner, outer;
static int change_both(void) { inner = 11; outer = 20; return 3; }
static double _Complex z;
static double reset_z(void) { z = __builtin_complex(2.,3.); return 4.; }
static Vec v;
static Vec reset_v(void) { v = (Vec){4,5,6,7}; return (Vec){9,8,7,6}; }
int main(int argc, char **argv) {
    unsigned (*fn)(void) = set;
    unsigned got = (cells[index_once()] |= argc ? fn() : 5);
    if (got != 131 || cells[0] != got || cells[1] != 77 || indices != 1 || calls != 1) return 1;
    int local = 2;
    int result = (local -= replace(&local));
    if (result != 6 || local != 6) return 2;
    bits.b = 8;
    if ((bits.b >>= reset_bits()) != 7 || bits.b != 7 || bits.rest != 217) return 3;
    outer += inner *= change_both();
    if (outer != 53 || inner != 33) return 4;
    local += ({ int value = replace(&local); value + 1; });
    if (local != 13) return 5;
    z *= reset_z();
    if (__real__ z != 8. || __imag__ z != 12.) return 6;
    v += reset_v();
    for (int i=0;i<4;++i) if (v[i]!=13) return 7;
    cells[index_once()] += sizeof(set());
    if (cells[0] != 135 || indices != 2 || calls != 1) return 8;
    return 0;
}
""")
    run(*CLANG, "-std=gnu17", program, "-o", "order-clang")
    run("./order-clang")
    for level in range(4):
        run(*CC, "-g", "-std=gnu17", f"-O{level}", program, "-o", "order")
        run("./order")
    print("ok   compound assignment after calls, one address, branches, bit-fields, nested, complex and vector targets")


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
