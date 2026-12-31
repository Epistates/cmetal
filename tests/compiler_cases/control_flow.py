import random

from .harness import CC, CLANG, ROOT, run, source


def comma_expressions():
    unit = source("comma.c", r"""
#define THEN(a,b) ((a), (b))
#if !(1 || (1 / 0, 0)) || (0 && (1, 0)) || !(0 ? 2, 3 : 1)
#error selection
#endif
enum { A = 0 ? 1, 2 : 3, B = sizeof(3, 4L), C = 1 || (4, 5) };
int value = 0 ? 1, 2 : 8, rest = 3;
static int items[] = {0 ? 1, 2 : 7, sizeof((4, 3u)), 1 || (1, 2)};
int more[sizeof(3, 2L)];
extern int absent(int);
static int trace;
static void stamp(int digit) { trace = trace * 10 + digit; }
static int add(int a, int b) { return a + b; }
static int pick(int *p) { return *p; }
static int run(int flag) {
    int table[1 ? 4 : (1, 2)];
    static int data[] = {1 ? 9 : (2, 4), 0 ? 3, 5 : 7};
    if (A != 3 || B != 8 || C != 1 || value != 8 || rest != 3) return 1;
    if (sizeof items != 12 || items[0] != 7 || items[1] != 4 || items[2] != 1) return 2;
    if (sizeof more != 32 || sizeof table != 16 || sizeof data != 8 || data[1] != 7) return 3;
    trace = 0;
    int x = (stamp(1), 3), y = THEN(stamp(2), x + 4);
    int a[] = {(x = 2, x + 3), add(y, 2), (stamp(3), 8)}, *p = a;
    if (trace != 123 || x != 2 || y != 7 || sizeof a != 12) return 4;
    if (pick((stamp(4), a)) != 5 || trace != 1234) return 5;
    int z = add(flag ? stamp(5), x = 4, x * 2 : 5, 3);
    if (trace != (flag ? 12345 : 1234) || z != (flag ? 11 : 8)) return 6;
    trace = 0;
    x = y = 7, z = x + y, x *= z;
    if (x != 98 || y != 7 || z != 14) return 7;
    if ((x = flag ? 1 : 0, x && (stamp(1), 1), stamp(2), x) != flag) return 8;
    if (trace != (flag ? 12 : 2)) return 9;
    int old = a[stamp(3), 1]++;
    if (old != 9 || a[1] != 10 || trace != (flag ? 123 : 23)) return 10;
    if ((*p++ += (stamp(4), add(1, 2))) != 8 || p != a+1 || a[0] != 8) return 11;
    if (trace != (flag ? 1234 : 234)) return 12;
    *(stamp(5), p) = 22;
    if (*p != 22 || trace != (flag ? 12345 : 2345)) return 13;
    if (sizeof(stamp(6), a) != sizeof(int *) || sizeof(0, "hello") != 8) return 14;
    if (sizeof(absent(1), x++, (unsigned char)1) != 1 || x != flag) return 15;
    if (trace != (flag ? 12345 : 2345)) return 16;
    trace = 0;
    switch (stamp(7), data[0]) {
        case 1 ? 9 : (2, 4): stamp(8), stamp(9); break;
        default: return 17;
    }
    return stamp(0), trace != 7890;
}
static int loops(void) {
    int a[] = {1,2,3,4,5,6}, i, j, tests = 0;
    for (i = 0, j = 5; ++tests, i < j; ++i, --j) {
        if (i == 1) continue;
        int saved = a[i];
        a[i] = a[j], a[j] = saved;
    }
    if (tests != 4 || i != 3 || j != 2 || a[0] != 6 || a[1] != 2 || a[2] != 4) return 18;
    while (i--, i > 0) j += i, ++tests;
    do j--, ++i; while (++tests, i < 3);
    if (tests != 9 || j != 2) return 19;
    return 0;
}
int main(void) {
    int rc = run(0);
    if (rc) return rc;
    if ((rc = run(1))) return rc;
    return loops();
}
""")
    run(*CC, "--repeat", "2", "-c", unit)
    assert "_absent" not in run("nm", "comma.o").stdout
    for obj in ("comma.o", unit):
        run(*CLANG, "-O2", obj, "-o", "comma")
        run("./comma", timeout=10)
    print("ok   comma sequencing in calls, assignments, initializers, loops and unevaluated branches")


def comma_spills():
    # Force each destination into register and stack slots. Odd-sized
    # records use post-indexed copies, so the result needs its original address.
    functions, checks = [], []
    for size in (1, 3, 8, 12, 16, 21):
        for depth in range(13):
            name = f"spill{size}_{depth}"
            prefix = "".join(f"{n} - (" for n in range(1, depth + 1))
            suffix = ")" * depth
            functions.append(f"""
int {name}(int x) {{
    typedef struct {{ char bytes[{size}]; }} R;
    R a = {{0}}, b = {{0}}, c = {{0}};
    unsigned char v[2] = {{250, 4}};
    int i = 0;
    c.bytes[{size-1}] = x;
    int copy = {prefix}(a = b = c).bytes[{size-1}]{suffix};
    int sum = {prefix}(v[i++] += 13, v[i++] <<= 2){suffix};
    if (i != 2 || v[0] != 7 || v[1] != 16 || b.bytes[{size-1}] != x) return 1;
    return copy != {prefix}x{suffix} || sum != {prefix}16{suffix};
}}
""")
            checks.append(f"if ({name}(37)) return 1;")
    # A chain reuses one operand slot and one pending comma.
    chain = "x++," * 700
    main = "int main(void){int x=0;" + "".join(checks) + f"return {chain}x != 700;}}"
    unit = source("comma_spills.c", "".join(functions) + main)
    for cc in (CC, CLANG):
        run(*cc, unit, "-o", "comma_spills")
        run("./comma_spills")
    print(f"ok   {len(functions)} nested assignment and comma expressions across spills and a 700-comma chain")


def do_loops():
    unit = source("do_loops.c", r"""
#define ACCUMULATE(n) do { v += (n); ++v; } while (0)
static int tests;
static int more(int n) { ++tests; return tests < n; }
int exits(int n, int cut) {
    int v = 0;
    int i = 0;
    tests = 0;
    do {
        if (++i > 40) return -1;
        if (i == cut) break;
        if (i % 5 == 0) continue;
        switch (i % 3) {
            case 0: v += 10; continue;
            case 1: v += 20; break;
            default:
                switch (i % 4) {
                    case 2: continue;
                    default: ++v;
                }
        }
        v += 3;
    } while (i < 32 && more(n));
    return 1000000 * tests + 10000 * i + v;
}
int single(int n, int pick) {
    int v = 0;
    int i = 0;
    if (pick)
        do if (i & 1) v += 3; else ++v; while (++i < n);
    else
        do v += 5; while (++i < n);
    if (n > 2) ACCUMULATE(i); else --v;
    do ; while (++i < 10);
    return v * 100 + i;
}
int nested(int n) {
    int total = 0;
    for (int i = 0; i < n; ++i) {
        int j = 0;
        do {
            int k = 0;
            do {
                ++k;
                if (k == 2) continue;
                if (k == 4) break;
                total += k;
            } while (k <= j);
            while (k > 0) {
                --k;
                if (k == 1) continue;
                ++total;
            }
            if (j == i) break;
            if (j % 2) continue;
            total += j;
        } while (++j < 8);
    }
    int x = 0;
    do do ++x; while (x < 2); while (x < n);
    do while (x > n) --x; while (0);
    return total + x;
}
int grouped(int n) {
    int v = 0;
    int rounds = (n + 3) / 4;
    if (n <= 0) return 0;
    // A switch may enter at a label inside a do body.
    switch (n % 4) {
        case 0: do { v += 1000;
        case 3:      v += 100;
        case 2:      v += 10;
        case 1:      ++v;
                } while (--rounds);
    }
    return v;
}
int wide_test(unsigned long x) {
    int i = 0;
    do {
        if (++i > 6) break;
        if (i == 1) continue;
        x >>= 16;
    } while (x);
    return i;
}
int pointer_test(int *p) {
    int i = 0;
    do { if (++i == 3) p = 0; } while (p);
    return i;
}
int scope_test(int n) {
    int i = 0;
    do {
        int n = 2;
        i += n;
        if (i > 100) break;
    } while (i < n);
    do { if (n < 1) return i; } while (0);
    return i + 1;
}
""")
    harness = source("check_do.c", r"""
#include <stdio.h>
int exits(int,int), single(int,int), nested(int), grouped(int), scope_test(int);
int wide_test(unsigned long), pointer_test(int *);
int main(void) {
    for (int n = -3; n <= 35; ++n) {
        for (int cut = 0; cut <= 35; ++cut)
            printf("%d ", exits(n, cut));
        printf("%d %d %d %d %d\n", single(n,0), single(n,1), nested(n), grouped(n), scope_test(n));
    }
    unsigned long values[] = {0, 1, 1UL << 32, 1UL << 48, 1UL << 63, ~0UL};
    for (int i = 0; i < 6; ++i) printf("%d ", wide_test(values[i]));
    int x = 1;
    printf("%d %d\n", pointer_test(0), pointer_test(&x));
}
""")
    run(*CC, "--repeat", "2", "-c", unit)
    run(*CLANG, harness, "do_loops.o", "-o", "do_loops")
    actual = run("./do_loops", timeout=10).stdout
    for opt in ("-O0", "-O2"):
        run(*CLANG, opt, harness, unit, "-o", "ref_do")
        assert run("./ref_do").stdout == actual, opt
    print("ok   do/while control flow, switch entry, side effects and 64-bit conditions match Clang")


def do_boundaries():
    code, checks = "", []
    for n in range(128):
        code += f"int loop{n}(int i){{int j=0;"
        code += " " * ((n - len(code)) % 128)
        code += "do {++j;if (j==1) continue; if (j==3) break;}"
        code += " " * ((127 - n - len(code)) % 128)
        code += "while (--i>0);return i*10+j;}\n"
        checks.append(f"if(loop{n}(5)!=33 || loop{n}(1)!=1)return {n+1};")
    code += "int deep(){int n=0;" + "do " * 63 + "++n;" + "while(0);" * 63 + "return n;}"
    code += "int main(){" + "".join(checks) + "return deep()!=1;}"
    run(*CC, source("do_align.c", code), "-o", "do_align")
    run("./do_align", timeout=10)
    print("ok   do and trailing while at all 128 chunk offsets and 63 nested loops")


def switches():
    run(*CC, ROOT / "examples/quote.c", "-o", "quote")
    assert run("./quote").stdout == '"Hello,\\nMetal!"\n'
    assert run("./quote", '"\\\t\r\n\x019').stdout == '"\\"\\\\\\t\\r\\n\\0019"\n'
    assert run("./quote", "é").stdout == '"\\303\\251"\n'
    assert run("./quote", "").stdout == '""\n'
    unit = source("switches.c", r"""
#define OPCODE(n) ((n) * 3 + 1)
static int reads;
static int selector(int x) { ++reads; return x; }
int flow(int x, int y) {
    int v = 0;
    reads = 0;
    switch (selector(x)) {
        v = 10000;
        case -2:
        case -1: v += 7;
        case 0: v += 1; break;
        default: v = 8;
        case 1: v += 2; break;
        case 2: {
            switch (y) {
                case 1: v = 22; break;
                case 2: v = 32;
                default: v += 2;
            }
            v += 3;
            break;
        }
        case 0 ? 1/0 : 1 ? 3 : 2: v = 34;
        case OPCODE(1): v += 4;
    }
    switch (selector(y)) case 1: v += 12;
    switch (selector(x)) { v = 9999; }
    switch (selector(y)) { default: ++v; }
    switch (selector(x)) {}
    return reads * 1000 + v;
}
int loops(int x) {
    int v = 0;
    for (int i = 0; i < 10; ++i) {
        switch ((x + i) & 3) {
            case 0: continue;
            case 1: {
                int j = 0;
                while (j++ < 6) {
                    if (j == 3) break;
                    v += j;
                }
                break;
            }
            case 2: if (i < 6) break; else v += 5;
            default: v += 3;
        }
        v += 100;
    }
    while (x > 0) {
        switch (--x) {
            case 1: continue;
            default: break;
        }
        ++v;
    }
    return v;
}
int labels(int x) {
    int v = 1;
    switch (x) {
        case 1: if (x > 0) {
            v = 10;
            case 2: v += 2;
        } else v = 80;
        break;
        case 3: while (v < 6) {
            ++v;
            case 4: v += 2;
        }
        break;
        case 5: switch (x - 1) case 4: v += 20;
    }
    return v;
}
int typed(unsigned char x, short y) {
    typedef unsigned short Key;
    Key table[5];
    int v = 0;
    switch (x) {
        case -1: v = 1; break;
        case 255: v = 2; break;
        case (Key)65539: v = 3; break;
        case sizeof table: v = 4; break;
        case sizeof(y): v = 5; break;
        case 'A': v = 6; break;
    }
    switch (y) {
        case -1: v += 10; break;
        case 65535: v += 20; break;
        case (signed char)0x80: v += 30; break;
        case sizeof(Key) + 2: v += 40; break;
        default: v += 50;
    }
    return v;
}
int wide(long long x) {
    switch (x) {
        case -1: return 1;
        case 0xffffffffU: return 2;
        case -4294967296LL: return 3;
        case 1LL << 32: return 4;
        case 0: return 5;
        case -9223372036854775807LL - 1: return 6;
        case 9223372036854775807LL: return 7;
    }
    return 8;
}
""")
    harness = source("check-switches.c", r"""
#include <stdio.h>
int flow(int, int), loops(int), labels(int), typed(unsigned char, short), wide(long long);
int main(void) {
    for (int x = -8; x <= 10; ++x)
        for (int y = -3; y <= 4; ++y)
            printf("%d %d %d %d %d\n", x, y, flow(x,y), loops(x), labels(x));
    for (int x = 0; x < 256; ++x)
        printf("%d %d %d %d\n", typed(x,-1), typed(x,-128), typed(x,4), typed(x,8));
    long long keys[] = {-1, 0xffffffffU, -4294967296LL, 1LL << 32, 0,
                        -9223372036854775807LL - 1, 9223372036854775807LL, 42};
    for (int i = 0; i < 8; ++i) printf("%d\n", wide(keys[i]));
}
""")
    run(*CC, "--repeat", "2", "-c", unit)
    run(*CLANG, harness, "switches.o", "-o", "switches")
    actual = run("./switches").stdout
    for opt in ("-O0", "-O2"):
        run(*CLANG, opt, harness, unit, "-o", "ref-switches")
        assert run("./ref-switches").stdout == actual, opt
    print("ok   switch selection, promotions, nested labels, fallthrough, break and continue match Clang")


def switch_tables():
    # Cover both sides of each partition and misses immediately beside keys.
    # The larger function is close to the per-body token budget.
    rng = random.Random(98231)
    functions, checks = [], []
    total = 0
    for n in (1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 15, 16, 17, 31, 32, 63, 128, 257, 1024):
        width = 32 if n % 2 else 64
        ctype = "unsigned" if width == 32 else "unsigned long long"
        suffix = "U" if width == 32 else "ULL"
        mask = (1 << width) - 1
        keys = [0, mask, 1 << (width - 1), 4095, 4096][:n]
        while len(keys) < n:
            value = rng.getrandbits(width)
            if value not in keys:
                keys.append(value)
        rng.shuffle(keys)
        name = f"dispatch{n}"
        signature = f"int {name}({ctype} x)"
        labels = "".join(f"case {key}{suffix}:return {j+1};" for j, key in enumerate(keys))
        fallback = -2 if n % 3 else -1
        default = "default:return -2;" if fallback == -2 else ""
        functions.append(signature + "{switch(x){" + labels + default + "}return -1;}\n")
        results = {key: j + 1 for j, key in enumerate(keys)}
        inputs = sorted({(k + delta) & mask for k in keys for delta in (-1, 0, 1)})
        values = ",".join(f"{x}{suffix}" for x in inputs)
        answers = ",".join(str(results.get(x, fallback)) for x in inputs)
        checks.append(f"""
            {signature};
            {{
                static const {ctype} input[] = {{{values}}};
                static const int expected[] = {{{answers}}};
                for (int j = 0; j < {len(inputs)}; ++j)
                    assert({name}(input[j]) == expected[j]);
            }}
        """)
        total += len(inputs)
    run(*CC, "-c", source("dispatch.c", "".join(functions)))
    harness = source("check-dispatch.c", "#include <assert.h>\nint main(void) {" + "".join(checks) + "}")
    run(*CLANG, harness, "dispatch.o", "-o", "dispatch")
    run("./dispatch")
    print(f"ok   {total:,} switch hits and misses in shuffled tables with up to 1,024 labels")


def statement_expressions():
    unit = ROOT / "tests/statement_expr.c"
    expected = []
    carried = 1 + sum(i + i % 3 + 1 for i in range(8) if i != 2)
    for n in range(1, 258):
        exits = carried
        if n % 5 and n % 3:
            exits += 7 + (2 if n % 2 else 5) + n
        expected.append((n, 15*n+113, 11*n+18, 5*n+24, 7*n+22, exits))
    for tool in (CLANG, CLANG + ["-O2"], CC + ["-O0"], CC + ["-O1", "-g", "--repeat", "2"]):
        run(*tool, "-std=gnu99", "-c", unit, "-o", "statement.o")
        imports = run("xcrun", "nm", "-uj", "statement.o").stdout.splitlines()
        assert "_unavailable" not in imports, imports
        run(*CLANG, "statement.o", "-o", "statement")
        rows = [tuple(map(int, line.split())) for line in run("./statement").stdout.splitlines()]
        assert rows == expected, rows[:3]
    run("xcrun", "dwarfdump", "--verify", "statement.o")

    # Shift the compound opening across every lexical chunk offset.
    # These functions are independent parser jobs in the same input.
    definitions, checks = "", ""
    for j in range(128):
        definitions += f"int f{j}(int k){{return k+"
        definitions += " " * ((j-len(definitions)) % 128)
        definitions += f"({{int x=k+{j}; x+({{int y=k*2; y+1;}});}});}}\n"
        checks += f"if(f{j}({j+3})!={5*j+13})return 1;\n"
    shifted = source("shifted.c", definitions + "int main(void){\n" + checks + "return 0;}\n")
    for level in ("-O0", "-O1"):
        run(*CC, "-std=gnu99", "-g", level, shifted, "-o", "shifted")
        run("./shifted")

    # GCC specifies that break in a statement expression in the test
    # of a nested for-loop exits the enclosing loop. Apple Clang instead
    # exits just the for-loop. Check the documented GCC result directly.
    scope = source("scope.c", """
static long stress(int n) {
    long sum = 0;
    for (int j=0; j<2048; ++j) {
        sum += ({ volatile char buf[n+j+1]; buf[n]=1;
                  if (j%2) continue;
                  buf[n]+j; });
    }
    return sum;
}
int main(void) {
    int x=1, i=1;
    while(i++<4) {
        for(int j=0;j<({if(i==3)break; 1;});j++) x+=6;
    }
    return x!=7 || stress(70000)!=1048576;
}
""")
    for level in ("-O0", "-O1"):
        run(*CC, "-std=gnu99", level, scope, "-o", "scope")
        run("./scope")

    for program, message in (
        ("int x=({1;});", "constant initializer"),
        ("int f(void){return ({});}", "return value"),
        ("int f(void){return ({int x=3;});}", "return value"),
        ("int f(void){return ({1;;});}", "return value"),
        ("int f(int x){({x;})=1;return x;}", "modifiable lvalue"),
        ("int f(void){goto L; return ({L:1;});}", "jump enters"),
        ("int f(void){goto *&&L; return ({L:1;});}", "jump enters"),
        ("int f(int x){switch(x){case 2:return ({case 3:1;});}return 0;}", "jump enters"),
        ("int f(void){return ({int a=1;a;})+a;}", "unknown variable"),
        ("int f(void){return ({1;};}", "matching parentheses"),
        ("int f(void){return __builtin_expect(1);}", "number of arguments"),
        ("int f(void){return __builtin_expect(1,2,3);}", "number of arguments"),
        ("int f(int n){int a[n];return sizeof(({goto L;1;}));L:return 0;}", "unsupported"),
        ("int f(int n){int a[n];return sizeof(({L:1;}));}", "unsupported"),
        ('int f(int n){int a[n];return sizeof(({__asm__ goto(""::::L);1;}));L:return 0;}', "unsupported"),
        ("enum { Q=_Generic(({1;}),int:1) };", "integer constant"),
        ("int f(void){return " + "({1+"*85 + "1" + ";})"*85 + ";}", "nesting limit"),
        ("int f(void){return " + "1+("*95 + "({1+(2+(3));})" + ")"*95 + ";}", "nesting limit"),
    ):
        bad = source("invalid-statement.c", program)
        err = run(*CC, "-std=gnu99", "-g", "-O1", "-c", bad, fails=True).stderr
        assert message in err, (program, err)
    simple = source("gnu-only.c", "int f(void){return ({1;});}")
    assert "gnu99" in run(*CC, "-std=c99", "-c", simple, fails=True).stderr
    print("ok   GNU statement expressions, 257 input rows, 128 chunk offsets, nested calls and VLA exits")


def computed_goto():
    expected = ["0 17"]
    v, mask = 17, (1 << 64) - 1
    for i in range(256):
        op = (i * i + i // 5 + 1) % 6
        v = (v + i + 2, v * 7, v ^ (v >> 9), v - 3 * (i + 1),
             v ^ 101, (v << 11) | (v >> 53))[op] & mask
        expected.append(f"{i+1} {v}")
    unit = ROOT / "tests/threaded.c"
    for tool in (CLANG, CLANG + ["-O2"], CC + ["-O0"], CC + ["-O1", "-g"]):
        # Apple's Clang at -O0 can skip stackrestore on the indirect
        # back edge. Stress stack reuse separately on both CMetal passes.
        stress = ["-DSCOPE_JUMPS=2048"] if tool[0] == CC[0] else []
        run(*tool, "-std=gnu99", *stress, "-c", unit, "-o", "threaded.o")
        run(*CLANG, "threaded.o", "-o", "threaded")
        assert run("./threaded").stdout.splitlines() == expected
    run("xcrun", "dwarfdump", "--verify", "threaded.o")
    relocations = run("xcrun", "otool", "-rv", "threaded.o").stdout
    data = relocations.split("(__DATA,__data)", 1)[1].split("Relocation information")[0]
    assert data.count("UNSIGN") == 11, data[:720]
    # Force the long address sequence with both forward and backward
    # references. The unused reference in sizeof still needs name lookup.
    unit = source("long-label.c", """
int work(int n){
    void *start=&&begin;
    if (sizeof &&finish != sizeof(void*)) return -1;
    goto *start;
finish:
    return n;
begin:
    if(0){""" + ";" * 33000 + """}
    n+=3;
    goto *&&finish;
}
int main(void){return work(17)!=20;}
""")
    for level in ("-O0", "-O1"):
        run(*CC, level, "-std=gnu99", "-c", unit)
        run(*CLANG, "long-label.o", "-o", "long-label")
        run("./long-label")
        asm = run("xcrun", "otool", "-tv", "long-label.o").stdout
        assert asm.count("w15, sxtw") >= 2, asm[:840]
    for body, message in (
        ("goto *1;", "object pointer"),
        ("goto *p;", "requires a label address"),
        ("goto *&&missing;", "undefined label"),
        ("static void *p=&&bad;", "undefined label"),
        ("sizeof &&missing;", "undefined label"),
        ("goto *&&L; int a[n];L:;", "jump enters"),
        ("goto *&&L;typedef int A[n];L:;", "jump enters"),
        ("static void *t[]={&&L};goto *t[0];int (*a)[n];L:;", "jump enters"),
        ("static int t=&&L;L:;", "incompatible"),
        ("static void *t=&&L-&&L;L:;", "incompatible"),
    ):
        bad = source("bad-label.c", "void f(void *p,int n){{" + body + "}}")
        err = run(*CC, "-std=gnu99", "-c", bad, fails=True).stderr
        assert message in err, (body, err)
    run(*CC, "-std=c99", "-c", unit, fails=True)
    print("ok   computed goto, 257 interpreter states, static and relative tables, long addresses and VLA exits")


def dense_switches():
    rng = random.Random(7241)
    functions, checks = [], []
    total = 0
    # Include wrapped tables, a zero base, both ADD/SUB immediate forms
    # and bases that require materializing a full 32- or 64-bit constant.
    for count, (ctype, bits, start) in enumerate([
            ("int", 32, -19), ("unsigned", 32, 0), ("unsigned", 32, -8),
            ("long", 64, -7), ("unsigned long", 64, -1), ("int", 32, 0x80000000),
            ("long", 64, 0x8000000000000000), ("unsigned", 32, 0x10203040),
            ("long", 64, 0x123456789abcdef0), ("unsigned long", 64, -4096 * 37),
            ("unsigned", 32, 4096 * 43), ("unsigned long", 64, 0x123400000000)]):
        mask = (1 << bits) - 1
        keys = [(start + k) & mask for k in range(45) if k not in (1, 4, 5, 6, 31, 43)]
        rng.shuffle(keys)
        name = f"pick{count}"
        signature = f"int {name}({ctype} x)"
        labels = "".join(f"case ({ctype})0x{k:x}UL:return {i};" for i, k in enumerate(keys))
        fallback = -1 if count % 2 else -2
        default = "default:return -2;" if fallback == -2 else ""
        functions.append(signature + "{switch(x){" + default + labels + "}return -1;}\n")
        expected = {key: i for i, key in enumerate(keys)}
        points = sorted({(start + k) & mask for k in range(-8, 50)} |
                        {0, 1, mask, mask - 1, 1 << (bits - 1), (start + (1 << 32)) & mask})
        cases = ",".join(f"0x{key:x}UL" for key in points)
        answers = ",".join(str(expected.get(k, fallback)) for k in points)
        checks.append(f"""
            {signature};
            {{
                static const {ctype} input[] = {{{cases}}};
                static const int expected[] = {{{answers}}};
                for (int j = 0; j < {len(points)}; ++j)
                    assert({name}(input[j]) == expected[j]);
            }}
        """)
        total += len(points)

    # Ranges, grouped labels, fallthrough and a default label inside the
    # table all need the original body addresses. The selector has a side effect.
    labels = "".join(f"case {j}:r+={j};break;" for j in range(2, 44) if j != 5)
    functions.append("int flow(int x){int r=0;switch(x++){case -6 ... -3:r+=8;"
                     "case -2:case -1:r+=3;break;case 0 ... 1:r+=9;break;"
                     + labels + "default:r+=7;}return r+x*100;}\n")
    checks.append("""
        int flow(int);
        for(int x=-10;x<50;x++) {
            int r = x < -6 || x > 43 || x == 5 ? 7 : x < -2 ? 11 : x < 0 ? 3 : x < 2 ? 9 : x;
            assert(flow(x) == r + (x+1)*100);
        }
    """)
    total += 60
    # Larger than one CMP immediate. The tree must split before forming
    # sub-tables. An empty block also forces the long-branch encoding.
    for n in (4096, 4097):
        labels = "".join(f"case {j}:return {j ^ 197};" for j in range(n))
        padding = ";" * 8300 if n == 4096 else ""
        functions.append(f"int wide{n}(unsigned x){{if(0){{{padding}}}switch(x){{{labels}}}return -1;}}\n")
        checks.append(f"""
            int wide{n}(unsigned);
            for(int x=-2; x<{n+2}; x++)
                assert(wide{n}(x) == ((unsigned)x < {n} ? x^197 : -1));
        """)
        total += n + 4
    unit = source("dense.c", "".join(functions))
    harness = source("check-dense.c", "#include <assert.h>\nint main(void){" + "".join(checks) + "}")
    run(*CLANG, "-c", harness)
    for compiler in (CLANG, CC + ["-O0"], CC + ["-O1", "-fno-jump-tables"],
                     CC + ["-O1", "-g", "-fno-jump-tables", "-fjump-tables"]):
        run(*compiler, "-std=gnu99", "-c", unit)
        run(*CLANG, "check-dense.o", "dense.o", "-o", "dense")
        run("./dense")
        if compiler == CLANG:
            continue
        asm = run("xcrun", "otool", "-tv", "dense.o").stdout
        lines = len(asm.splitlines())
        tables = asm.count("br\tx15")
        if compiler[-1] == "-fjump-tables":
            assert tables == 16 and asm.count("adr\tx15, #12") == tables, tables
            assert lines < tree, (lines, tree)
        else:
            assert not tables
            tree = lines
    run("xcrun", "dwarfdump", "--verify", "dense.o")
    print(f"ok   {total:,} dense switch probes, {tables} branch tables, holes, 64-bit wrap and long branches")


def case_ranges():
    rng = random.Random(29171)
    functions, checks = [], []
    total = 0
    for name, ctype, width, signed in (
            ("s32", "int", 32, True), ("u32", "unsigned", 32, False),
            ("s64", "long", 64, True), ("u64", "unsigned long", 64, False)):
        minimum = -(1 << (width - 1)) if signed else 0
        maximum = minimum + (1 << width) - 1

        def literal(x):
            if not signed:
                return f"{x}UL"
            return "(-9223372036854775807L-1)" if x == -(1 << 63) else f"({x}L)"

        # Include intervals crossing zero, both integer boundaries,
        # isolated keys, adjacent intervals, and hits between endpoints.
        ranges = [(minimum, minimum + 8), (maximum - 300, maximum), (19, 31), (32, 56), (57, 57)]
        if signed:
            ranges.extend([(-65539, -50000), (-11, 8)])
        while len(ranges) < 257:
            lo = rng.randint(minimum, maximum)
            hi = min(maximum, lo + rng.choice([0, 2, 31, 500, rng.randint(0, 1 << 20)]))
            if not any(lo <= b and a <= hi for a, b in ranges):
                ranges.append((lo, hi))
        rng.shuffle(ranges)
        signature = f"int {name}({ctype} x)"
        functions.append(signature + "{switch(x){")
        points = {minimum, maximum, 0, 17, 4096}
        for key, (lo, hi) in enumerate(ranges):
            second = "" if lo == hi and key % 2 else " ... " + literal(hi)
            functions.append(f"case {literal(lo)}{second}:return {key};")
            points.update([lo - 1, lo, (lo + hi) // 2, hi, hi + 1])
        functions.append("default:return -1;}}\n")
        inputs = sorted(v for v in points if minimum <= v <= maximum)
        expected = [next((j for j, (lo, hi) in enumerate(ranges) if lo <= x <= hi), -1) for x in inputs]
        values = ",".join(map(literal, inputs))
        answers = ",".join(map(str, expected))
        checks.append(f"""{signature};
        {{
            static const {ctype} probes[] = {{{values}}};
            static const int answers[] = {{{answers}}};
            for (int i=0;i<{len(inputs)};++i) assert({name}(probes[i]) == answers[i]);
        }}
        """)
        total += len(inputs)
    functions.append("""
int choose(int n, unsigned long m) {
    int result=0;
    switch (n++) {
    case -3 ... (1 ? 2 : 3):
        result += 4;
    case 9 ... 4:
        result += 8;
        switch(m) {
        case 1 ... 0xffffffffffffffffUL: result += 16; break;
        default: result += 32;
        }
        break;
    case 3 ... 3: return -5;
    default: return -6;
    }
    return result+n;
}
int narrow(unsigned char x){switch(x){case -5 ... -1:return 0;case 0 ... 255:return 1;}return 2;}
int full(unsigned long x){switch(x){case 0 ... ~0UL:return 1;}return 0;}
""")
    checks.append("""
    int choose(int, unsigned long), narrow(unsigned char), full(unsigned long);
    assert(choose(-3,0)==42 && choose(2,~0UL)==31 && choose(3,0)==-5 && choose(9,1)==-6);
    assert(narrow(255)==1 && full(0) && full(~0UL));
    """)
    unit = source("intervals.c", "\n".join(functions))
    harness = source("check-ranges.c", "#include <assert.h>\nint main(void) {" + "".join(checks) + "}")
    run(*CLANG, "-c", harness)
    for compiler in (CLANG, CC + ["-O0"], CC + ["-O1", "-g"]):
        run(*compiler, "-std=gnu99", "-c", unit)
        run(*CLANG, "check-ranges.o", "intervals.o", "-o", "intervals")
        run("./intervals")
    asm = run("xcrun", "otool", "-tv", "intervals.o").stdout
    assert "ccmp\tw8" in asm and "ccmp\tx8" in asm, asm[:800]
    run("xcrun", "dwarfdump", "--verify", "intervals.o")
    for ctype, first, second in [
            ("int", "2 ... 8", "8 ... 12"), ("int", "2", "-4 ... 4"),
            ("int", "-8 ... 5", "-5 ... -3"), ("unsigned", "-4 ... -1", "0xffffffffU"),
            ("unsigned", "3 ... 19", "0x100000004UL ... 0x100000009UL"),
            ("long", "-11 ... 11", "0 ... 11"), ("unsigned long", "0 ... ~0UL", "18")]:
        unit = source("collision.c", f"int check({ctype} x){{switch(x){{\ncase {first}: return 1;\n"
                      f"case {second}:return 2;}}return 0;}}")
        err = run(*CC, "-std=gnu99", "-c", unit, fails=True).stderr
        assert ":3:1: error: duplicate case value" in err, err
    for text in ("3 ...", "... 4", "0 ... 1.5", "2 ... x", "1 ... 3 ... 8"):
        unit = source("no_range.c", "void bad(int x){switch(x){case " + text + ":break;}}")
        run(*CC, "-std=gnu99", "-c", unit, fails=True)
    unit = source("gnu_only.c", "void bad(int x){switch(x){case 1 ... 2:break;}}")
    run(*CC, "-std=c99", "-c", unit, fails=True)
    # Chained labels need just one interval check, independent of run length.
    labels = list(range(256, 1280))
    rng.shuffle(labels)
    chain = "".join("case %d:" % v for v in labels)
    src = source("chain.c", "int chain(int x){switch(x){" + chain + "return 4;}return 9;}")
    run(*CC, "-std=c99", "-O1", "-c", src)
    code = run("xcrun", "otool", "-tv", "chain.o").stdout
    assert len(code.splitlines()) < 32 and code.count("ccmp\tw8") == 1, code[:600]
    driver = source("check-chain.c", """
int chain(int);
int main(void){
    for(int x=-100;x<1560;++x) if(chain(x)!=(x>=256 && x<1280 ? 4 : 9)) return 1;
    return 0;
}
""")
    run(*CLANG, driver, "chain.o", "-o", "check-chain")
    run("./check-chain")
    print(f"ok   {total:,} GNU case range probes, 32- and 64-bit limits, overlaps and nested fallthrough")
