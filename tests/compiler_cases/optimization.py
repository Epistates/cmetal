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
    for level in (0, 1, 2):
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
        assert (first["folded"]["constant_folds"] > 0) == (level == 2), first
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
    for level in ("-O1", "-O2"):
        result = run(*CC, level, "--stats", "-c", unit)
        if level == "-O2":
            assert int(re.search(r"(\d+) constant folds", result.stderr)[1]) > 10*count
        run(*CLANG, "fold.o", "fold-main.o", "-o", "check")
        actual = run("./check").stdout.splitlines()
        assert len(actual) == len(expected)
        for row,(a,b) in enumerate(zip(expected,actual)):
            assert a==b,(row//count,source_text[row%count+1],a,b)
    print(f"ok   -O2 integer expressions, {count*trials} shuffled branch, loop, goto and switch results")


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
