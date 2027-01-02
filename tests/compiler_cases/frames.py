import re
from pathlib import Path

from .harness import CC, CLANG, MODE, run, source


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
    # integer register while the CMetal code calls through Clang and uses a VLA.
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
unsigned long finish(unsigned long x){ return (x^4123)|1; }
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
    saved_leaf_registers(harness, check)


def saved_leaf_registers(harness, check):
    # With no regular calls, x0..x7 can hold eight live values. The
    # following slots still benefit from saved registers. Exercise both
    # a leaf after inlining and a remaining sibling call on one exit.
    for tail in (False, True):
        leaf = source("leaf.c", """
typedef unsigned long W;
W finish(W x);
static W step(W x, W y) { return x+y+y; }
W pressure(unsigned n) {
    W a=n+11,b=n+12,c=n+13,d=n+14,e=n+15,f=n+16,g=n+17;
    W u=n+1,v=n+2,w=n+3,x=n+4,y=n+5,z=n+6,p=n+7,q=n+8;
    if (!n) return q|1;
    do {
        u=step(u,v); v=step(v,w); w=step(w,x); x=step(x,y);
        y=step(y,z); z=step(z,p); p=step(p,q); q=step(q,u);
        if (n==13) return (u^b)|1;
    } while (--n);
    u=(u+v+w+x+y+z+p+q)^(a+b+c+d+e+f+g);
    return """ + ("finish(u)" if tail else "u|1") + """;
}
""")
        run(*CLANG, "-O2", leaf, harness, check, "-o", "leaf_ref")
        expected = run("./leaf_ref").stdout
        for level in ("-O1", "-O2", "-O3"):
            run(*CC, level, "-c", leaf)
            run(*CLANG, "-O2", "leaf.o", harness, check, "-o", "leaf")
            assert run("./leaf").stdout == expected
            body = run("otool", "-tv", "leaf.o").stdout.split("_pressure:", 1)[1].split("\n_", 1)[0]
            assert not re.search(r"\bbl\b", body), body
            assert ("_finish" in run("nm", "-u", "leaf.o").stdout) == tail, body
            # Only prologue and exit sequences should access the stack.
            accesses = [line for line in body.splitlines() if "[sp" in line]
            assert len(accesses) == (12 if tail else 8), body
            for r in range(20, 28, 2):
                assert len(re.findall(rf"\bstp\s+x{r}, x{r+1},", body)) == 1, body
                assert len(re.findall(rf"\bldp\s+x{r}, x{r+1},", body)) == 1 + tail, body
    print("ok   inlined loops keep hot locals in registers across early returns and sibling exits")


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
