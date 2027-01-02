import random
import subprocess

from .harness import CC, CLANG, ROOT, run, source


def real_literals():
    rng = random.Random(70061)
    def midpoint(m, k):
        # Exact m / 2**k, one decimal unit below it and another unit
        # above it, with the differing digit past the retained prefix.
        units = m * 5**k * 10**900
        return [str(units + delta) + "e-" + str(k + 900) for delta in (-1, 0, 1)]

    values = ["0.", ".125", "1.e+02", "012.00", "1E0", "9.0e18", "1e-10000000000",
              "1e10000000000", "0x0p0", "0X.8P+1", "0xABC.DEFp-4",
              "0x1.00000000000008p0", "0x1.fffffffffffffp+1023", "0x1p-1074",
              "0x1p-1075", "0x1.00000000000000000000000000001p-1075",
              "1.7976931348623157e308", "2.2250738585072014e-308", "4.9406564584124654e-324",
              "1.1754943508222875e-38", "1.401298464324817e-45", "3.4028234663852886e38"]
    for m, k in [(1, 1075), (3, 1075), (2**53-1, 1075), (2**54-1, 1075),
                 (2**53+1, 53), (2**24+1, 24), (1, 150), (2**24-1, 150)]:
        values.extend(midpoint(m, k))
    for i in range(512):
        width = rng.choice([1, 2, 8, 17, 19, 27, 53, 90])
        digits = str(rng.randrange(10**(width-1), 10**width))
        power = rng.randint(-326, 309) if i%2 else rng.randint(-48, 40)
        values.append(digits[0]+"."+digits[1:]+"e"+str(power))
        values.append("0x" + format(rng.getrandbits(100), "x") + "p" + str(rng.randint(-1177, 930)))

    code = "#define SUFFIX(v,s) v ## s\n"
    refs, harness = [], "#include <stdio.h>\n"
    for j, (kind, suffix) in enumerate([("double",""), ("float","f"), ("long double","L")]):
        code += f"{kind} a{j}[]={{\n"
        for i, v in enumerate(values):
            if i < 128:
                code += " " * ((i - len(code)) % 128)
            code += v + suffix + ",\n"
            refs.append(kind + " " + v + suffix)
        code += "};\n"
        harness += f"extern {kind} a{j}[{len(values)}];\n"
    code += "float pasted[] = {SUFFIX(.5,f), SUFFIX(0x1.8p+1,F)};\n"
    harness += "extern float pasted[2];\nint main(void){\n"
    for name in ("a0","a1","a2","pasted"):
        harness += f"""for(int i=0;i<sizeof {name}/sizeof {name}[0];++i){{
            for(int j=0;j<sizeof {name}[0];++j)printf("%02x", ((unsigned char*)&{name}[i])[j]);
            puts("");
        }}\n"""
    unit = source("real_literals.c", code)
    main = source("dump_reals.c", harness + "return 0;}\n")
    run(*CC, "-c", unit)
    run(*CLANG, unit, main, "-o", "literal_ref")
    run(*CLANG, "real_literals.o", main, "-o", "literal_bits")
    actual = run("./literal_bits").stdout.splitlines()
    expected = run("./literal_ref").stdout.splitlines()
    assert len(actual) == len(expected) == len(refs) + 2
    for label, a, b in zip(refs + [".5f", "0x1.8p+1F"], actual, expected):
        assert a == b, (label, a, b)
    print(f"ok   {len(actual):,} decimal and hex literals, rounding ties, subnormals and chunk offsets match Clang")


def real_arithmetic():
    unit = source("real_ops.c", r"""
#include <stdio.h>
#include <stdint.h>
static double constants[] = {
    -0., 0.0 / -2, -0x1p-1074, 1.0/3, 7.75L / 1.25, 1.25f * -7 + 1.0,
    (double)((1ULL<<63) + 1025), (float)0xffffffffU, (float)-9223372036854775807LL,
    0x1.fffffffffffffp1023 / 2.0, 0x1p-1022 * 0x1p-52, 0x1p-126f / 0x1p23f,
    0x1.fffffep+127f - 0x1p+127f, (float)0x1.000003p0, (_Bool)-0.0, !(-0.0),
    -0.0 ? 3.0 : -2, 0.1f ? -3 : 1.0, -1.0 < -2.0, 0.0 == -0.0, -.25 && -1.0,
    (long)-3.999 + (unsigned)7.9, (signed char)-65.75, (unsigned short)64000.5
};
static unsigned long folded = 0x1.fffffffffffffp63;
enum { Three = (int)3.99 };
static int lengths[(int)2.8];
static int calls;
float tick(float x) { ++calls; return x; }
double choose(int t, float x, unsigned long y) { return t ? x : y; }
double other(int t, float x, long y) { return t ? y : x; }
int compare(double x, double y) {
    return (x == y) | (x != y)<<1 | (x < y)<<2 | (x > y)<<3 | (x <= y)<<4 | (x >= y)<<5;
}
int main(void) {
    for (int i=0; i<sizeof constants / sizeof(double); ++i) printf("%a\n",constants[i]);
    if (folded != UINT64_MAX - 2047 || Three != 3 || sizeof lengths != 8) return 1;
    float f = 1.5f;
    volatile float *p = &f;
    double d = 3.25;
    long double e = -2.5L;
    if ((*p)++ != 1.5f || ++*p != 3.5f || d-- != 3.25 || --e != -3.5L) return 2;
    if ((*p *= 1.5) != 5.25f || (d -= e) != 5.75 || (e /= -2) != 1.75L) return 3;
    if ((*p += tick(.5f)) != 5.75f || *p != d || calls != 1) return 4;
    int n = -7;
    if ((n /= 1.5) != -4 || (n *= 1.75f) != -7 || (n += .6) != -6) return 5;
    double tiny = 0x1p-1074, neg = -0.;
    if (neg || !tiny || (_Bool)neg || !(_Bool)tiny || !!-0.f) return 6;
    if ((neg && tick(f)) || !(tiny || tick(f)) || calls != 1) return 7;
    while (neg) return 8;
    if ((neg ? tick(1) : 3) != 3 || (tiny ? -5 : tick(2)) != -5 || calls != 1) return 9;
    while (tiny) tiny = -0.;
    double values[] = {-1, 0, -0., 1, 1.0/neg, -1.0/neg, neg/neg};
    for (int i=0;i<7;++i) {
        for (int j=0;j<7;++j) printf("%d ",compare(values[i],values[j]));
        printf("%d %d %d\n", !values[i], (_Bool)values[i], values[i] ? 1 : 0);
    }
    unsigned long u = (1UL << 63) + 1025;
    for (int t = 0; t < 2; ++t) printf("%a %a\n", choose(t, f, u), other(t, f, -17));
    printf("%a %a %a %a %a\n", (double)u, (float)u, (float)-1, (double)-1, (float)0xffffffffU);
    printf("%lu %ld %u %d\n", (unsigned long)(double)u, (long)-1.9, (unsigned)4294967295., (int)-2.5f);
    printf("%d %d %d %d\n", (short)-1.5, (unsigned short)65535.99, (signed char)-128.5, (unsigned char)255.99f);
    int len = 7;
    double arr[len];
    for (int i=0;i<len;++i) arr[i] = i * 1.25;
    if (sizeof arr != 56 || &arr[6]-arr != 6 || arr[6] != 7.5) return 10;
    printf("%a %a\n", d + (d - (d + (d * (d - (d + (d * (d - tick(f)))))))), -e);
    return 0;
}
""")
    run(*CLANG, "-ffp-contract=off", unit, "-o", "real_oracle")
    run(*CC, unit, "-o", "real_ops")
    want, got = run("./real_oracle").stdout, run("./real_ops").stdout
    assert got == want, (got, want)
    print("ok   real constants, arithmetic, casts, negative zero, unordered comparisons and short-circuiting")


def real_headers():
    unit = source("math_test.c", r"""
#include <float.h>
#include <math.h>
#include <limits.h>
#include <stdint.h>
#include <stdbool.h>
#include <stdio.h>
#include <math.h>
#if FLT_RADIX != 2 || FLT_MANT_DIG != 24 || DBL_MANT_DIG != 53 || LDBL_MANT_DIG != DBL_MANT_DIG
#error wrong precision
#endif
#if FLT_MIN_EXP != -125 || DBL_MAX_EXP != 1024 || LDBL_DIG != 15 || DECIMAL_DIG != 17
#error wrong limits
#endif
static double values[] = {0.,-0., DBL_MIN / 2, -DBL_MIN, DBL_MAX, HUGE_VAL,-HUGE_VAL, NAN};
static float singles[] = {0.f,-0.f, FLT_MIN / 2,-FLT_MIN, FLT_MAX, INFINITY,-HUGE_VALF,NAN};
static int calls;
static double pick(int i) { ++calls; return values[i]; }
int main(void) {
    int folded[] = {fpclassify(-0.), fpclassify(0x1p-149F), isfinite(HUGE_VALL), signbit(-0.0L),
                    isnan(NAN), isinf(-HUGE_VAL), isnormal(LDBL_MIN)};
    int classes[] = {FP_ZERO,FP_ZERO,FP_SUBNORMAL,FP_NORMAL,FP_NORMAL,FP_INFINITE,FP_INFINITE,FP_NAN};
    for (int i=0;i<8;++i) {
        if (fpclassify(pick(i)) != classes[i] || fpclassify(singles[i]) != classes[i]) return 1;
        if (isnan(values[i]) != (i==7) || !!isinf(singles[i]) != (i==5 || i==6)) return 2;
        if (!!signbit(values[i]) != (i==1 || i==3 || i==6) || !!signbit(singles[i]) != !!signbit(values[i])) return 3;
        if (!!isfinite(values[i]) != (i<5) || !!isnormal(singles[i]) != (i==3 || i==4)) return 4;
    }
    if (calls != 8 || folded[0] != FP_ZERO || folded[1] != FP_SUBNORMAL || folded[2] ||
        !folded[3] || !folded[4] || !folded[5] || !folded[6]) return 5;
    if (nextafterf(1,2) - 1 != FLT_EPSILON || nextafter(1,2) - 1 != DBL_EPSILON ||
        nextafterl(1,2)-1 != LDBL_EPSILON || DBL_MAX != LDBL_MAX) return 6;
    float_t x = -3.5f;
    double_t y = 4;
    if (fabsf(x) != 3.5 || sqrt(y) != 2 || hypot(3,y) != 5 || fmal(1,2,3) != 5) return 7;
    int e;
    double v = frexp(10, &e), base;
    if (e != 4 || v != .625 || ldexp(v,e) != 10 || modf(-3.75,&base) != -.75 || base != -3) return 8;
    if (roundf(x) != -4 || lround(y) != 4 || pow(2,6) != 64 || cosl(0) != 1) return 9;
    printf("limits %a %a %La\n",FLT_MAX,DBL_MIN,LDBL_MAX);
    return 0;
}
""")
    run(*CLANG, "-fno-builtin", unit, "-o", "math_ref")
    # Darwin's fpclassify header calls a runtime function. CMetal's
    # classification builtins can also be evaluated in static storage.
    static = source("math_static.c", unit.read_text().replace("int folded[]", "static int folded[]"))
    run(*CC, static, "-o", "math_mc")
    assert run("./math_ref").stdout == run("./math_mc").stdout
    print("ok   float.h, math.h, classification, single evaluation and native libSystem calls")


def real_predicates():
    unit = source("predicates.c", r"""
#include <math.h>
_Static_assert(__builtin_signbit(-0.) && !__builtin_isnormal(0x1p-149F), "signed zero and subnormal");
_Static_assert(__builtin_isfinite(3.5) && !__builtin_isinf(-2.), "finite");
_Static_assert(!__builtin_isunordered(2, -3.25f), "ordered");
#ifdef __CMETAL__
_Static_assert(isunordered(NAN, HUGE_VAL) && isinf(-INFINITY) && isnan(NAN), "nonfinite");
static int folded = isunordered(0, NAN) + isunordered(HUGE_VAL, 1) + isunordered(NAN, NAN);
#endif
static int first, second;
static float left(void) { ++first; return NAN; }
static int right(void) { ++second; return 4; }
int main(void) {
    union { unsigned u; float f; } a;
    union { unsigned long u; double f; } b;
    // Include both signs and signaling payloads. Compare with the
    // integer encoding so the oracle never quiets a signaling NaN.
    unsigned words[] = {0,1,0x7fffff,0x800000,0x7f7fffff,0x7f800000,0x7f800001,0x7fc00000};
    unsigned long wide[] = {0,1,0xfffffffffffffUL,0x10000000000000UL,0x7fefffffffffffffUL,
                            0x7ff0000000000000UL,0x7ff0000000000001UL,0x7ff8000000000000UL};
    for (int i = 0; i < 16; ++i) {
        unsigned m = words[i & 7];
        a.u = m | (unsigned)(i >> 3) << 31;
        int k = i & 7;
        if (!!__builtin_signbit(a.f) != i / 8 || !!__builtin_isnan(a.f) != (k > 5) ||
            !!__builtin_isinf(a.f) != (k == 5) || !!__builtin_isfinite(a.f) != (k < 5) ||
            !!__builtin_isnormal(a.f) != (k == 3 || k == 4)) return 1;
        for (int j = 0; j < 16; ++j) {
            b.u = wide[j & 7] | (unsigned long)(j >> 3) << 63;
            unsigned long v = b.u & 0x7fffffffffffffffUL;
            int nan = v > 0x7ff0000000000000UL;
            int inf = v == 0x7ff0000000000000UL;
            if (!!__builtin_isunordered(a.f,b.f) != (k > 5 || nan) ||
                !!isunordered(b.f,2) != nan || !!isunordered(0,a.f) != (k > 5)) return 2;
            if (!!signbit(b.f) != (int)(b.u >> 63) || !!isnan(b.f) != nan ||
                !!isinf(b.f) != inf || !!isfinite(b.f) != !(nan || inf) ||
                !!isnormal(b.f) != (!nan && !inf && v >= 0x10000000000000UL)) return 3;
        }
    }
    if (!isunordered(left(), right()) || first != 1 || second != 1) return 4;
#ifdef __CMETAL__
    if (folded != 2) return 5;
#endif
    return 0;
}
""")
    for tool in (CLANG, *([*CC, f"-O{level}"] for level in range(4))):
        run(*tool, unit, "-o", "predicates")
        run("./predicates")
    print("ok   floating predicates, signaling NaNs, mixed unordered operands and constant evaluation")


def complex_abi():
    file = ROOT / "tests" / "complex.c"
    for compiler, tool in (("clang", CLANG), ("plain", CC + ["-O0"]), ("optimized", CC + ["-O1"])):
        run(*tool, "-c", file, "-o", compiler + "-client.o")
        run(*tool, "-DPROVIDE", "-c", file, "-o", compiler + "-library.o")
    reference = ""
    for client in ("clang", "plain", "optimized"):
        for library in ("clang", "plain", "optimized"):
            run(*CLANG, client + "-client.o", library + "-library.o", "-o", "complex")
            actual = run("./complex").stdout
            if not reference:
                reference = actual
            assert actual == reference, (client, library, actual, reference)
    assert len(reference.splitlines()) == 42
    print("ok   complex arithmetic, variadic calls, stack arguments and HFA returns in nine mixed builds")


def complex_matrix():
    # Each operand is evaluated at its actual rank. The binary operators
    # then select their usual common precision and result domain.
    types = ["int", "unsigned", "long", "unsigned long long", "float", "double", "long double",
             "float _Complex", "double _Complex", "long double _Complex"]
    lines = ["#include <stdio.h>", "#include <complex.h>",
             "typedef double _Complex Z;",
             'void out(Z a) { printf("%a,%a\\n", __real__ a, __imag__ a); }']
    names = []
    for i, a in enumerate(types):
        for j, b in enumerate(types):
            if i < 7 and j < 7:
                continue
            name = f"test_{i}_{j}"
            names.append(name)
            lines.append(f"void {name}(void) {{")
            lines.append(f"{a} a = " + ("1.25 - 1.75*I" if i >= 7 else "-13") + ";")
            lines.append(f"{b} b = " + ("-0.625 + 0.75*I" if j >= 7 else "5") + ";")
            for op in ("+", "-", "*", "/", "==", "!=", "&&", "||"):
                lines.append(f"out(a {op} b);")
            lines.append("out(a ? a : b); out(!a ? a : b);")
            lines.append("}")
    lines.append("int main(void){")
    lines.extend(f"{name}();" for name in names)
    lines.append("return 0;}")
    program = source("complex-matrix.c", "\n".join(lines))
    run(*CLANG, program, "-o", "reference")
    reference = run("./reference").stdout.splitlines()
    assert len(reference) == 510
    for opt in ("-O0", "-O1"):
        run(*CC, opt, program, "-o", "matrix")
        actual = run("./matrix").stdout.splitlines()
        if actual != reference:
            bad = [(i//10,i%10,x,y) for i,(x,y) in enumerate(zip(reference, actual)) if x != y]
            raise AssertionError((opt, len(actual), len(bad), bad[:12]))
    print("ok   510 mixed real and complex operations at both optimization levels")


def complex_constants():
    program = ROOT / "tests" / "complex_constants.c"
    run(*CLANG, program, "-o", "constants")
    reference = run("./constants").stdout
    assert len(reference.splitlines()) == 31
    run(*CC, program, "-o", "constants")
    assert run("./constants").stdout == reference
    print("ok   complex static initializers, signed zero, tiny and large divisors, infinities and NaNs")

    invalid = [
        ("int _Complex x;", "unsupported type"),
        ("_Complex x;", "unsupported type"),
        ("unsigned double _Complex x;", "unsupported type"),
        ("double _Complex _Complex x;", "unsupported type"),
        ("_Float16 _Complex z;", "unsupported type"),
        ("_Atomic(double _Complex) z;", "unsupported type"),
        ("struct A { double _Complex a: 4; };", "bit-field"),
        ("double _Complex a[1.0i];", "array bound"),
        ("double a; double _Complex z = &a;", "unsupported type"),
        ("double _Complex z = { 3.0, 4.0 };", "constant initializer"),
        ("void f(double _Complex z){ z %= 1; }", "unsupported type"),
        ("void f(double _Complex z){ z <<= 2; }", "unsupported type"),
        ("void f(double _Complex z){ z &= 4; }", "unsupported type"),
        ("int f(double _Complex z){ return z < 0; }", "unsupported type"),
        ("int f(double _Complex z){ return z >= z; }", "unsupported type"),
        ("void f(double _Complex z){switch(z){case 1:return;}}", "switch requires"),
        ("void f(double _Complex z){int v[3]; v[z]=0;}", "invalid pointer"),
        ("void f(double _Complex z){ double *p=&z; }", "unsupported type"),
        ("void f(double _Complex z){void *p=(void*)z;}", "unsupported type"),
        ("void f(double _Complex *p){double _Complex z=(double _Complex)p;}", "unsupported type"),
        ("void f(const double _Complex z){__real__ z=1;}", "modifiable lvalue"),
        ("void f(double _Complex z){__imag__ (z+z) = 3;}", "modifiable lvalue"),
        ("double f(void){return __builtin_complex(1,2);}", "unsupported type"),
        ("double f(void){return __builtin_complex(2.0,2.f);}", "unsupported type"),
        ("void f(void){__builtin_complex(1.);}", "wrong number"),
        ("void f(void){__builtin_complex(1.,2.,3.);}", "wrong number"),
        ("double _Complex z=__builtin_complex(1,2);", "constant initializer"),
        ("double _Complex z=1.0ii;", "floating-point literal"),
        ("double _Complex z=1.0if16;", "floating-point literal"),
        ("double _Complex z=1.0f16i;", "floating-point literal"),
        ("void f(void){int *p;double z=__imag__ p;}", "invalid pointer"),
        ("int a[sizeof(_Complex int)];", "array bound"),
        ("int f(int x){return __builtin_complex(x,1.);}", "unsupported type"),
    ]
    for code, message in invalid:
        result = run(*CC, "-c", source("complex-invalid.c", code), "-o", "invalid.o", fails=True)
        assert message in result.stderr, (code, result.stderr)
    print(f"ok   {len(invalid)} diagnostics for complex declarations, operations and literals")


def real_abi():
    # Compile each half with each compiler. Compiling both sides with the
    # same register allocation mistake would hide an ABI mismatch.
    source("real_calls.h", r"""
#include <stdarg.h>
#include <stdio.h>
typedef struct { float v[3]; } Triple;
typedef struct { double x, y; } Point;
typedef struct { Point p; long double z; } Wide;
typedef struct { Wide w; double t; } Quad;
typedef struct { float a; int tag; double b; } Mix;
typedef struct { float f[5]; } Big;
typedef Wide (*Mapper)(Wide, Point, float);
float shift(float, int, double, short);
long double many(double,float,long double,float,double,float,double,float,double,float,float,int);
Triple compose(Triple,Triple,Triple,float,int,float);
Wide map(Wide, Point, float);
Quad four(Quad,Quad,Quad);
double exhausted(Triple,Triple,float,float,float,Triple,Wide,int);
Mix blend(Mix, Wide, int, Triple);
Big extra(Big, float);
double packed(int,int,int,int,int,int,int,int,char,Quad,Quad,float,Triple,double,int);
double vari(Triple,Triple,Triple,int,...);
""")
    callee = source("real_callee.c", r"""
#include "real_calls.h"
float shift(float x, int n, double y, short m) { return x*n - y*m; }
long double many(double a,float b,long double c,float d,double e,float f,
                 double g,float h,double i,float j,float k,int l) {
    return a+b*2+c*3+d*4+e*5+f*6+g*7+h*8+i*9+j*10+k*11+l*12;
}
Triple compose(Triple a, Triple b, Triple c, float d, int i, float e) {
    c.v[0] += a.v[2] + b.v[1];
    c.v[1] += d;
    c.v[2] += i*e;
    return c;
}
Wide map(Wide v, Point p, float scale) {
    v.p.x += p.x * scale;
    v.p.y += p.y * scale;
    v.z += scale;
    return v;
}
Quad four(Quad x, Quad y, Quad z) {
    z.w.p.x += x.w.p.y;
    z.w.p.y += y.w.p.x;
    z.w.z += x.t;
    z.t += y.w.z;
    return z;
}
double exhausted(Triple a,Triple b,float c,float d,float e,Triple f,Wide g,int n) {
    return a.v[0]+b.v[1]+c+d+e+f.v[2]+g.z+n;
}
Mix blend(Mix x, Wide y, int n, Triple z) {
    x.a += y.p.x;
    x.tag += n;
    x.b += z.v[1];
    return x;
}
Big extra(Big x, float y) { x.f[4] += y; return x; }
double packed(int a,int b,int c,int d,int e,int f,int g,int h,char i,
              Quad q,Quad r,float j,Triple s,double k,int l) {
    return a+b+c+d+e+f+g+h+i+q.w.z+r.t+j+s.v[2]+k+l;
}
double vari(Triple x,Triple y,Triple z,int n,...) {
    va_list ap;
    va_start(ap, n);
    double a = va_arg(ap, double);
    Wide b = va_arg(ap, Wide);
    Triple c = va_arg(ap, Triple);
    Quad d = va_arg(ap, Quad);
    Big f = va_arg(ap, Big);
    double g = va_arg(ap, double);
    va_end(ap);
    return x.v[1]+y.v[2]+z.v[0]+n+a+b.z+c.v[1]+d.t+f.f[4]+g;
}
""")
    caller = source("real_caller.c", r"""
#include "real_calls.h"
int main(void) {
    Triple a = {{1,2,3}}, b = {{4,5,6}}, c = {{7,8,9}};
    Wide w = {{1,2},3};
    Quad q = {{{4,5},6},7}, r = {{{8,9},10},11};
    Point p = {3,4};
    Mapper fn = map;
    Mix m = {1,7,4};
    Big large = {{1,2,3,4,5}};
    if (shift(1.25f,4,2.5,-3) != 12.5f) return 1;
    if (many(1,2,3,4,5,6,7,8,9,10,11,12) != 650) return 2;
    Triple t = compose(a,b,c,.25,3,2.5);
    if (t.v[0] != 15 || t.v[1] != 8.25 || t.v[2] != 16.5 || c.v[0] != 7) return 3;
    Wide v = fn(map(w,p,0.5),p,2);
    if (v.p.x != 8.5 || v.p.y != 12 || v.z != 5.5 || w.p.y != 2) return 4;
    Quad u = four(q,r,q);
    if (u.w.p.x != 9 || u.w.p.y != 13 || u.w.z != 13 || u.t != 17 || q.t != 7) return 5;
    if (exhausted(a,b,4,5,6,c,w,11) != 44) return 6;
    Mix mix = blend(m,w,9,b);
    if (mix.a != 2 || mix.tag != 16 || mix.b != 9) return 7;
    if (extra(large,2.25f).f[4] != 7.25 || large.f[4] != 5) return 8;
    if (packed(1,2,3,4,5,6,7,8,-9,q,r,1.5,b,3.75,10) != 65.25) return 9;
    double n = vari(a,b,c,4,1.5f,v,b,u,large,-1.5L);
    if (n != 51.5) return 10;
    printf("%.2f %.2f %.2Lf\n", n, t.v[1], v.z);
    return 0;
}
""")
    run(*CC, "-c", "--repeat", "2", caller, callee)
    for a in (caller, "real_caller.o"):
        for b in (callee, "real_callee.o"):
            run(*CLANG, "-O2", a, b, "-o", "real_abi")
            assert run("./real_abi").stdout == "51.50 8.25 5.50\n"
    print("ok   mixed Clang/CMetal FP register banks, nested homogeneous aggregates, stack spills and variadics")


def half_precision():
    source("halves.h", r'''
typedef _Float16 H;
#ifdef EXPLICIT_DOUBLE
#define VARIADIC_TYPE double
#else
#define VARIADIC_TYPE H
#endif
typedef struct { H x, y, z; } Triple;
typedef union { H h; unsigned short bits; } Bits;
Triple transform(Triple a, H b, H c, H d, H e, H f, H g, H h, H i);
H variadic(int n, ...);
unsigned classify(H a);
double widen(H a);
H narrow(double x);
H calc(H a, H b);
extern const H constants[9];
''')
    provider = source("halves.c", r'''
#include "halves.h"
#include <stdarg.h>
#include <math.h>
const H constants[9] = { -0.0f16, 0x1p-24f16, 0x1p-14F16, 65504.0f16,
                         1.00048828125f16, 1.0004882812500000000001f16,
                         0x1.006p0f16, (H)0.75 + 2, 2.0f16 / 3.0f16 };
Triple transform(Triple a, H b, H c, H d, H e, H f, H g, H h, H i) {
    a.x += b * c;
    a.y -= d / e;
    a.z = f + g - h + i;
    return a;
}
H variadic(int n, ...) {
    va_list args;
    va_start(args, n);
    H a = va_arg(args, VARIADIC_TYPE);
    double b = va_arg(args, double);
    va_end(args);
    return a + (H)b;
}
unsigned classify(H a) {
#ifdef __CMETAL__
    int kind = isnan(a) ? 1 : isinf(a) ? 2 : !a ? 3 : isnormal(a) ? 4 : 5;
    if (!!isfinite(a) != (kind > 2) || !!isunordered(a, 0.0) != (kind == 1)) return 0;
    return kind + (signbit(a) ? 8 : 0);
#else
    Bits b = { a };
    int m = b.bits & 32767;
    return (m > 31744 ? 1 : m == 31744 ? 2 : !m ? 3 : m >= 1024 ? 4 : 5) + (b.bits >> 15) * 8;
#endif
}
double widen(H a) { return (double)a; }
H narrow(double x) { return (H)x; }
H calc(H a, H b) {
    if (a < b) { a++; return (a * b) - b; }
    if (a == b) return -(H)(a + 3);
    return (H)(a - b) / b;
}
''')
    consumer = source("halfmain.c", r'''
#include "halves.h"
#include <stdio.h>
int main(void) {
    if (sizeof(H) != 2 || sizeof(Triple) != 6 || sizeof(1.0f16 + 1) != 2) return 1;
    Triple a = {1, 2, 3};
    a = transform(a, 2, 3, 4, 8, 7, 9, 5, 1);
    if (a.x != 7 || a.y != 1.5 || a.z != 12 || variadic(2, (VARIADIC_TYPE)a.y, (double)a.x) != 8.5) return 2;
    if (fwrite(constants, 2, 9, stdout) != 9) return 3;
    for (int j = 0; j < 65536; ++j) {
        Bits u;
        u.bits = (unsigned short)j;
        double x = widen(u.h);
        volatile float y = u.h;
        Bits v = { narrow(x) };
        Bits z = { (H)y };
        Bits r = { calc(u.h, 0.75f16) };
        unsigned short row[5] = { v.bits, z.bits, r.bits, classify(u.h),
                                  (unsigned short)((!u.h || x < -30000 || x > 30000 || x != x) ? 0 : (int)u.h) };
        if (fwrite(row, 2, 5, stdout) != 5 || fwrite(&x, 8, 1, stdout) != 1) return 4;
    }
    return 0;
}
''')
    compilers = ([*CLANG, "-ffp-contract=off"], [*CC, "-O1"], [*CC, "-O0"])
    for index, cc in enumerate(compilers):
        for path in (provider, consumer):
            run(*cc, "-c", path, "-o", f"{path.stem}{index}.o")
    expected = None
    for a, b in ((0, 0), (1, 0), (0, 1), (1, 1), (2, 2)):
        run(*CLANG, f"halves{a}.o", f"halfmain{b}.o", "-o", "halves")
        data = subprocess.run(["./halves"], capture_output=True, check=True, timeout=60).stdout
        assert len(data) == 18 * 65537
        if expected is None:
            expected = data
        elif data != expected:
            pos = next(i for i, (x, y) in enumerate(zip(data, expected)) if x != y)
            start = pos - pos % 18
            raise AssertionError((a, b, start // 18 - 1, data[start:start+18].hex(), expected[start:start+18].hex()))
    # Optimizing Apple Clang builds can widen bare half varargs. An
    # explicit double gives one ABI at every optimization level.
    for index, cc in enumerate(([*CLANG, "-O2", "-ffp-contract=off"], CC)):
        for path in (provider, consumer):
            run(*cc, "-DEXPLICIT_DOUBLE", "-c", path, "-o", f"{path.stem}{index}.o")
    for a, b in ((0, 1), (1, 0)):
        run(*CLANG, f"halves{a}.o", f"halfmain{b}.o", "-o", "halves")
        data = subprocess.run(["./halves"], capture_output=True, check=True, timeout=60).stdout
        assert data == expected
    print("ok   all 65,536 binary16 patterns, literals, arithmetic, HFA and variadic ABI match Apple Clang")
