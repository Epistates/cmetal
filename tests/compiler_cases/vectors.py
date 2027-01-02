import re
import random
from pathlib import Path

from .harness import CC, CLANG, ROOT, mixed_calls, run, source


def vector_boundaries():
    mixed_calls("vector_abi")
    run(*CC, "-O1", ROOT / "examples/neon.c", "-o", "brighten")
    assert run("./brighten").stdout == "24 40 56 72 88 104 120 136 152 168 184 200 216 232 248 255 255 255 255\n"
    unit = source("vector-memory.c", r"""
#include <arm_neon.h>
void copy8(uint8_t *out, const uint8_t *in) {
    vst1_u8(out, veor_u8(vld1_u8(in), vdup_n_u8(0xa5)));
}
void copy16(uint8_t *out, const uint8_t *in) {
    vst1q_u8(out, veorq_u8(vld1q_u8(in), vdupq_n_u8(0xa5)));
}
""")
    driver = source("vector-guard.c", r"""
#include <assert.h>
#include <string.h>
#include <sys/mman.h>
#include <unistd.h>
void copy8(unsigned char *,const unsigned char *);
void copy16(unsigned char *,const unsigned char *);
int main(void) {
    size_t n = sysconf(_SC_PAGESIZE);
    unsigned char *p = mmap(0, 5*n, PROT_NONE, MAP_ANON|MAP_PRIVATE, -1, 0);
    assert(p != MAP_FAILED && !mprotect(p+n,n,PROT_READ|PROT_WRITE));
    assert(!mprotect(p+3*n,n,PROT_READ|PROT_WRITE));
    for (int i = 0; i < n; ++i) p[n+i] = i*3+7;
    assert(!mprotect(p+n,n,PROT_READ));
    for (int w = 8; w <= 16; w += 8) for (int i = 0; i <= 16; ++i) {
        memset(p+3*n,0x4b,n);
        unsigned char *src = i == 16 ? p+2*n-w : p+n+i;
        unsigned char *dst = i == 16 ? p+3*n : p+4*n-w-i;
        if (w == 8) copy8(dst,src);
        else copy16(dst,src);
        for (int j = 0; j < w; ++j) assert(dst[j] == (src[j]^0xa5));
        if (dst > p+3*n) assert(dst[-1] == 0x4b);
        if (dst+w < p+4*n) assert(dst[w] == 0x4b);
    }
    return munmap(p,5*n);
}
""")
    run(*CLANG, "-D_DARWIN_C_SOURCE", "-c", driver)
    for flags in (["-O0"], ["-O1", "-g"]):
        run(*CC, *flags, "-c", unit)
        run(*CLANG, "vector-guard.o", "vector-memory.o", "-o", "vector-guard")
        run("./vector-guard")
    print("ok   nine mixed vector ABI builds, unaligned NEON loads and stores at protected page boundaries")


def vector_transfers():
    # Generate independently of the builtin table. Every load or arithmetic
    # result is copied as bytes. Include guard bytes around every store so a
    # full-width write in place of a single-lane operation is observable.
    code = [r"""#include <arm_neon.h>
#include <stdio.h>
#include <string.h>
static FILE *out;
static unsigned char source[160] __attribute__((aligned(16)));
static unsigned char dest[96] __attribute__((aligned(16)));
static void dump(const void *p, unsigned n) { fwrite(p,1,n,out); }
"""]
    layout, functions, names = [], [], set()
    for prefix, stem in (("s", "int"), ("u", "uint"), ("f", "float")):
        for bits in (8, 16, 32, 64):
            if prefix == "f" and bits < 32:
                continue
            for size, q in ((8, ""), (16, "q")):
                lanes = size * 8 // bits
                suffix = prefix + str(bits)
                scalar = f"{stem}{bits}_t"
                vec = f"{stem}{bits}x{lanes}"
                name = f"test_{suffix}{q}"
                functions.append(name)
                code.append(f"static void {name}(void) {{")
                code.append(f"  const {scalar} *p = (const {scalar} *)source + 1;")
                code.append(f"  {scalar} *d = ({scalar} *)(dest + 16);")
                code.append(f"  {vec}_t a = vld1{q}_{suffix}(p), b = vld1{q}_{suffix}(p + {lanes});")

                def record(op, args, typ, count):
                    names.add(op)
                    label = f"{op}({args})"
                    if typ:
                        code.append(f"  {{ {typ}_t x = {label}; dump(&x,sizeof x); }}")
                    else:
                        code.append(f"  memset(dest,165,sizeof dest); {label}; dump(dest,sizeof dest);")
                    layout.append((count, label))

                for i in sorted({0, lanes // 2, lanes - 1}):
                    record(f"vext{q}_{suffix}", f"a,b,{i}", vec, size)
                if bits < 64 or prefix == "f":
                    record(f"vabd{q}_{suffix}", "a,b", vec, size)
                if prefix != "f" and bits < 64:
                    for op in ("vhadd", "vrhadd", "vhsub"):
                        record(f"{op}{q}_{suffix}", "a,b", vec, size)
                    wider = f"{stem}{bits * 2}x{64 // bits}"
                    for op in ("vaddl", "vsubl", "vmull", "vabdl", "vmovl"):
                        high = "_high" if q else ""
                        record(f"{op}{high}_{suffix}", "a" if op == "vmovl" else "a,b", wider, 16)
                if prefix != "f" and q and bits > 8:
                    for op in ("vmovn", "vqmovn", "vqmovun"):
                        if op == "vqmovun" and prefix != "s":
                            continue
                        target = "uint" if op == "vqmovun" else stem
                        record(f"{op}_{suffix}", "a", f"{target}{bits // 2}x{lanes}", 8)
                for n in range(1, 5):
                    typ = vec if n == 1 else f"{vec}x{n}"
                    total = n * size
                    code.append(f"  {typ}_t x{n} = vld{n}{q}_{suffix}(p);")
                    if n > 1:
                        record(f"vld{n}{q}_{suffix}", "p", typ, total)
                        record(f"vst{n}{q}_{suffix}", f"d,x{n}", None, 96)
                        record(f"vld1{q}_{suffix}_x{n}", "p", typ, total)
                        record(f"vst1{q}_{suffix}_x{n}", f"d,x{n}", None, 96)
                    record(f"vld{n}{q}_dup_{suffix}", "p", typ, total)
                    for i in sorted({0, lanes // 2, lanes - 1}):
                        record(f"vld{n}{q}_lane_{suffix}", f"p+3,x{n},{i}", typ, total)
                        record(f"vst{n}{q}_lane_{suffix}", f"d,x{n},{i}", None, 96)
                code.append("}")
    repeat = 17
    code.append(r"""int main(int argc,char **argv) {
    unsigned state = 17;
    if (argc!=2 || !(out=fopen(argv[1],"wb"))) return 1;
    for (int t=0;t<17;++t) {
        for (unsigned i=0;i<sizeof source;++i) {
            state = state * 1664525u + 1013904223u;
            unsigned x = state >> 24;
            if (t == 0) x = i;
            if (t == 1) x = 255;
            // Keep FP input lanes finite without constraining low bytes.
            source[i] = i%4==3 ? x&254 : x;
        }
""")
    code.extend(f"        {name}();" for name in functions)
    code.append("    }\n    return fclose(out)!=0;\n}")
    path = source("transfers.c", "\n".join(code))
    stride = sum(n for n, label in layout)
    for compiler in ([*CLANG, "-O2"], [*CC, "-O0"], [*CC, "-O1"], [*CC, "-O2", "-fuse-ld=metal"]):
        run(*compiler, path, "-o", "transfers")
        run("./transfers", "transfers.bin")
        result = Path("transfers.bin").read_bytes()
        assert len(result) == stride * repeat, (compiler, len(result), stride * repeat)
        if compiler[0] == CLANG[0]:
            reference = result
        elif result != reference:
            at = next(i for i,(x,y) in enumerate(zip(reference,result)) if x!=y)
            pos = at // stride * stride
            for length,label in layout:
                if at < pos + length:
                    raise AssertionError((compiler, label, at // stride, at - pos,
                                          reference[pos:pos+length].hex(), result[pos:pos+length].hex()))
                pos += length
    assert len(names) == 627
    print(f"ok   {len(names)} additional NEON names, {len(layout) * repeat:,} arithmetic and memory results")


def vector_structure_abi():
    source("struct-vector.h", r"""#include <arm_neon.h>
uint8x16x3_t shuffle3(uint8x16x3_t);
uint32x2x4_t rotate4(uint32x2x4_t);
void pixel(unsigned char *, const unsigned char *);
void row(unsigned char *, const unsigned char *);
void line(unsigned char *, const unsigned char *);
""")
    ops = source("struct-vector.c", r"""#include "struct-vector.h"
uint8x16x3_t shuffle3(uint8x16x3_t x) {
    uint8x16_t t=x.val[0]; x.val[0]=x.val[2]; x.val[2]=t;
    return x;
}
uint32x2x4_t rotate4(uint32x2x4_t x) {
    uint32x2_t t=x.val[0];
    for (int i=0;i<3;++i) x.val[i]=x.val[i+1];
    x.val[3]=t;
    return x;
}
void pixel(unsigned char *d, const unsigned char *s) {
    enum { LANE=5 };
    uint8x16x3_t x=vld3q_dup_u8(s);
    x=vld3q_lane_u8(s,x,LANE*3);
    vst3q_lane_u8(d,shuffle3(x),15);
}
void row(unsigned char *d, const unsigned char *s) {
    vst3q_u8(d,shuffle3(vld3q_u8(s)));
}
void line(unsigned char *d, const unsigned char *s) {
    vst4_u32((uint32_t *)d,rotate4(vld4_u32((const uint32_t *)s)));
}
""")
    driver = source("struct-driver.c", r"""#include "struct-vector.h"
#include <assert.h>
#include <sys/mman.h>
#include <unistd.h>
#include <string.h>
int main(void) {
    int n = (int)sysconf(_SC_PAGESIZE);
    unsigned char *p = mmap(0,5*n,PROT_NONE,MAP_ANON|MAP_PRIVATE,-1,0);
    assert(p!=MAP_FAILED);
    assert(!mprotect(p+n,n,PROT_READ|PROT_WRITE));
    assert(!mprotect(p+3*n,n,PROT_READ|PROT_WRITE));
    for(int i=0;i<n;i++) p[i+n]=(i*5+23);
    assert(!mprotect(p+n,n,PROT_READ));
    for(int mode=0;mode<3;mode++) for(int off=0;off<=16;off++) {
        int w=mode==0 ? 3 : mode==1 ? 48 : 32;
        int delta=mode==2 ? 4*off : off;
        unsigned char *s=off==16 ? p+n : p+2*n-w-delta;
        unsigned char *d=off==16 ? p+3*n : p+4*n-w-delta;
        memset(p+3*n, 0x96, n);
        if(mode==0) pixel(d,s);
        if(mode==1) row(d,s);
        if(mode==2) line(d,s);
        for(int j=0;j<w;j++) {
            int k=mode==2 ? (j&~15)+((j+4)&15) : (j/3)*3+2-j%3;
            assert(d[j]==s[k]);
        }
        if(d>p+3*n) assert(d[-1]==0x96);
        if(d+w<p+4*n) assert(d[w]==0x96);
    }
    uint8x16x3_t a=shuffle3(vld3q_u8(p+n));
    uint32x2x4_t b=rotate4(vld4_u32((const uint32_t *)(p+n)));
    assert(a.val[1][12]==p[n+37] && a.val[0][15]==p[n+47]);
    assert(b.val[3][1]==((uint32_t *)(p+n))[4]);
    return munmap(p,5*n);
}
""")
    for cc, label in (([*CLANG, "-D_DARWIN_C_SOURCE", "-O2"], "clang"), ([*CC, "-O0"], "zero"), ([*CC, "-O2"], "two")):
        run(*cc, "-c", ops, "-o", f"struct-ops-{label}.o")
        run(*cc, "-c", driver, "-o", f"struct-driver-{label}.o")
    for first in ("clang", "zero", "two"):
        for second in ("clang", "zero", "two"):
            run(*CLANG, f"struct-driver-{first}.o", f"struct-ops-{second}.o", "-o", "vector-guard")
            run("./vector-guard")
    invalid = [
        "void f(uint8_t *p, int i){vld3_lane_u8(p,vld3_u8(p),i);}",
        "void f(uint8_t *p){vld3_lane_u8(p,vld3_u8(p),8);}",
        "void f(uint8_t *p){vst3q_lane_u8(p,vld3q_u8(p),-1);}",
        "void f(uint8x8_t a){vext_u8(a,a,8);}",
        "void f(uint16x8_t a){vextq_u16(a,a,16);}",
        "void f(uint8_t *p){vld3_lane_u8(p,vld2_u8(p),0);}",
        "void f(uint8_t *p){vst3_u8(p,vld3q_u8(p));}",
        "void f(const uint8_t *p){vst3_u8(p,vld3_u8(p));}",
        "void f(uint8_t *p){vld4q_s32(p);}",
        "void f(uint8_t *p){__cmetal_neon(uint8x16_t,599,p);}",
        "void f(uint8_t *p){__cmetal_neon(uint8x8x3_t,512,p);}",
        "void f(uint8_t *p){__cmetal_neon(uint8x8x3_t,597,p);}",
    ]
    for bad in invalid:
        run(*CC, "-c", source("vector-invalid.c", '#include <arm_neon.h>\n' + bad), fails=True)
    print("ok   NEON structure arguments and results, exact transfers at page ends, invalid lanes and tuple types")


def vector_matrix():
    # Construct the expected families independently of the compiler header.
    # Save every result, including comparison masks and reinterpreted floats.
    types = [(s + str(w), w, t + str(w)) for s, t in
             (("s", "int"), ("u", "uint"), ("f", "float"))
             for w in (8, 16, 32, 64) if s != "f" or w >= 32]
    code = ["""#include <arm_neon.h>
#include <stdio.h>
static FILE *out;
static uint64_t state = 1;
static uint64_t next(void) {
    state = state * 6364136223846793005ULL + 1442695040888963407ULL;
    return state;
}
static void save8(uint8x8_t x) { fwrite(&x, 8, 1, out); }
static void save16(uint8x16_t x) { fwrite(&x, 16, 1, out); }"""]
    calls = []
    layout = []
    macros = set()
    for q, size in (("", 8), ("q", 16)):
        for name, bits, base in types:
            count = size * 8 // bits
            vec = f"{base}x{count}_t"
            signed, fp = name[0] == "s", name[0] == "f"
            function = f"test{q}_{name}"
            calls.append(function + "();")
            code.append(f"""static void {function}(void) {{
    {base}_t a[{count}], b[{count}];
    uint{bits}x{count}_t mask = {{0}};
    int{bits}x{count}_t shift = {{0}};
    for (int j = 0; j < {count}; ++j) {{""")
            if fp:
                code.append("""        a[j] = (int)next() / 1536.0;
        b[j] = (1.0 + (unsigned)next()) / 1792.0;""")
            else:
                code.append("        a[j] = next(); b[j] = next();")
            code.append(f"""        mask[j] = next(); shift[j] = (int)(next() % {2*bits+1}) - {bits};
    }}
    {vec} x = vld1{q}_{name}(a), y = vld1{q}_{name}(b);
    vst1{q}_{name}(a, y);""")
            macros.update([f"vld1{q}_{name}", f"vst1{q}_{name}"])

            def save(expr):
                code.append(f"    save{size}((uint8x{size}_t)({expr}));")
                layout.append((size, f"{name} {expr}"))

            def intrinsic(op, args):
                tag = "" if op in ("vget_low", "vget_high", "vcombine") else q
                variant = "_n" if op in ("vmov", "vdup") else ""
                macro = op + tag + variant + "_" + name
                macros.add(macro)
                return macro + "(" + args + ")"

            save(intrinsic("vld1", "a"))
            for op in ("vdup", "vmov"):
                save(intrinsic(op, "x[0]"))
            pairs = ["vadd", "vsub", "vceq", "vcgt", "vcge", "vclt", "vcle"]
            unary = []
            if fp or bits < 64:
                pairs += ["vmul", "vmin", "vmax"]
            if signed or fp:
                unary += ["vneg", "vabs"]
            if fp:
                pairs.append("vdiv")
                save(intrinsic("vsqrt", "y"))
                for op in ("vfma", "vfms"):
                    save(intrinsic(op, "x,y,x"))
            else:
                pairs += ["vand", "vorr", "veor", "vbic", "vorn", "vtst", "vqadd", "vqsub"]
                if signed:
                    unary += ["vqneg", "vqabs"]
                if bits < 64:
                    unary += ["vclz", "vmvn"]
                    if signed:
                        unary.append("vcls")
                if bits == 8:
                    unary.append("vcnt")
                unary += ["vrev" + str(w) for w in (16, 32, 64) if w > bits]
                save(intrinsic("vshl", "x,shift"))
            for op in unary:
                save(intrinsic(op, "x"))
            for op in pairs:
                save(intrinsic(op, "x,y"))
            save(intrinsic("vbsl", "mask,x,y"))
            if q:
                low, high = intrinsic("vget_low", "x"), intrinsic("vget_high", "y")
                save(intrinsic("vcombine", high + "," + low))
            for other, _, _ in types:
                if other == name:
                    continue
                macro = f"vreinterpret{q}_{other}_{name}"
                macros.add(macro)
                save(macro + "(x)")
            for expr in ("x + y", "x - y", "x * y", "-x", "x != y", "x <= y"):
                save(expr)
            if not fp:
                save("x ^ ~y")
                save("x >> 1")
            code.append("    x += y;")
            save("x")
            code.append("}")
    iterations = 64
    code += ['int main(void) { out = fopen("vectors.bin", "wb"); if (!out) return 1;',
             f"for (int i = 0; i < {iterations}; ++i) {{", *calls, "}", "return fclose(out); }"]
    unit = source("vectors.c", "\n".join(code))
    stride = sum(size for size, _ in layout)
    expected = None
    for cc in (CLANG, [*CC, "-O0"], [*CC, "-O1"]):
        run(*cc, unit, "-o", "vectors")
        run("./vectors")
        actual = Path("vectors.bin").read_bytes()
        assert len(actual) == stride * iterations
        if expected is None:
            expected = actual
        elif actual != expected:
            offset = next(i for i, (x, y) in enumerate(zip(actual, expected)) if x != y)
            pos = offset // stride * stride
            for size, label in layout:
                if offset < pos + size:
                    raise AssertionError((cc, label, offset // stride, expected[pos:pos+size].hex(),
                                          actual[pos:pos+size].hex()))
                pos += size
    assert len(macros) == 756
    print(f"ok   {len(macros)} NEON names, {len(layout)*iterations:,} vector results at both optimization levels")


def vector_registers():
    # Give the allocator aliases, live ranges across joins, more locals
    # than available SIMD registers and destructive three-input operations.
    rng = random.Random(712913)
    code = ["""#include <arm_neon.h>
#include <stdio.h>
typedef uint16x8_t V;
typedef float32x4_t F;
typedef uint64x2_t W;
static V values[32];
static void pressure(uint16_t *data, int n) {"""]
    for j in range(24):
        qual = "volatile " if j == 0 else ""
        code.append(f"    {qual}V v{j} = vld1q_u16(data + {j * 8});")
    code += ["""    V *alias = &v1;
    for (int i = 0; i < n; ++i) {
        *alias = vaddq_u16(*alias, v0);
        v2[i & 7] ^= v1[3];
        v0 = vaddq_u16(v1, v2);"""]
    for j in range(120):
        d, a, b, c = [f"v{rng.randrange(24)}" for _ in range(4)]
        expr = rng.choice([f"vaddq_u16({a},{b})", f"vmulq_u16({a},{b})",
                           f"vsubq_u16({a},{b})", f"vbslq_u16({a},{d},{c})",
                           f"vminq_u16({a},{b})", f"vbslq_u16({a},{b},{d})",
                           f"({a} ^ {b}) + {c}", f"vrev64q_u16({b})",
                           f"((i & 1) ? {c} + {b} : {a} * {c})"])
        code.append(f"        {d} = {expr};")
    code.append("    }")
    for j in range(24):
        code.append(f"    vst1q_u16(data + {j * 8}, v{j});")
    code.append("""}
static void fixed(float *p, uint64_t *r) {
    F a = vld1q_f32(p), b = vld1q_f32(p+4), c = vld1q_f32(p+8);
    W x = vld1q_u64(r), y = vld1q_u64(r+2);
    for (int i = 0; i < 5; ++i) {
        b = vfmaq_f32(a,b,c);
        c = vfmsq_f32(a,b,c);
        a = vaddq_f32(a,b);
        y = x*y;
        x = y >> 3;
    }
    vst1q_f32(p,a); vst1q_f32(p+4,b); vst1q_f32(p+8,c);
    vst1q_u64(r,x); vst1q_u64(r+2,y);
}
static int calls;
static V once(uint16_t *p) { ++calls; return vld1q_u16(p); }
static V combine(uint16_t *p) {
    V v = vdupq_n_u16(4);
    V *ptr = &v;
    *ptr++ += once(p);
    if (ptr != &v+1) calls = -100;
    return vbslq_u16(v, vaddq_u16(v,v), vmulq_u16(v,v));
}
int main(void) {
    uint16_t buffer[192];
    float f[12];
    uint64_t r[4];
    FILE *out = fopen("pressure.bin","wb");
    if (!out) return 1;
    for (unsigned round = 0; round < 64; ++round) {
        for (int j = 0; j < 192; ++j) buffer[j] = j*3127u + round*599u;
        for (int j = 0; j < 12; ++j) f[j] = (j + round) / 512.0f;
        for (int j = 0; j < 4; ++j) r[j] = (0x987654321abcde01ULL + round + j*137) | 1;
        pressure(buffer, round % 9);
        fixed(f,r);
        values[round%32] = combine(buffer);
        fwrite(buffer, sizeof(buffer), 1, out);
        fwrite(f, sizeof(f), 1, out);
        fwrite(r, sizeof(r), 1, out);
    }
    fwrite(values, sizeof(values), 1, out);
    return calls != 64 || fclose(out);
}""")
    unit = source("pressure.c", "\n".join(code))
    expected = None
    for compiler in (CLANG, [*CC, "-O0"], [*CC, "-O1", "-g"]):
        run(*compiler, "-c", unit)
        run(*CLANG, "pressure.o", "-o", "pressure")
        run("./pressure")
        result = Path("pressure.bin").read_bytes()
        if expected is None:
            expected = result
        assert result == expected and len(result) == 30208
    disassembly = run("xcrun", "otool", "-tvV", "pressure.o").stdout
    assert re.search(r"\bv(?:1[89]|2\d|3[01])\b", disassembly)
    print("ok   24 live vectors, destructive operations, aliased and volatile lanes, spills and calls")


def vector_conversions():
    unit = source("vector-convert.c", r"""
#include <arm_neon.h>
typedef char Chars __attribute__((vector_size(16)));
typedef long Longs __attribute__((vector_size(16)));
static int16x8_t words;
_Static_assert(sizeof(words[0]) == 2, "lane");
int main(void) {
    int8x16_t a = vdupq_n_s8(-1);
    uint8x16_t b = vdupq_n_u8(129);
    Longs z = {0,1};
    Chars c = a < a;
    int64x2_t d = z == z;
    _Static_assert(_Generic(c, Chars: 1, default: 0), "char mask");
    _Static_assert(_Generic(d, int64x2_t: 1, default: 0), "wide mask");
    if (!_Generic(a != a, Chars: 1, default: 0) ||
        !_Generic(b == b, Chars: 1, default: 0) ||
        !_Generic(z <= z, int64x2_t: 1, default: 0)) return 1;
    int16x8_t p = vdupq_n_s16(12);
    int16x8_t q = (p + 65535) - 2;
    int16x8_t t = (-32768) + p;
    uint16x8_t r = vdupq_n_u16(0) + (-1);
    int bits = 1;
    if (q[7] != 9 || t[3] != -32756 || (r >> bits)[4] != 32767) return 2;
    float32x4_t f = vdupq_n_f32(0.25f);
    float32x4_t g = 1.25 + f + 16777218;
    if (g[2] != 16777220.0f) return 3;
    uint32x4_t raw = {0x7fc00001,0x80000000,0x7f800000,0xff800000};
    float32x4_t specials = vreinterpretq_f32_u32(raw);
    int32x4_t different = specials != specials;
    int32x4_t le = specials <= f;
    if (different[0] != -1 || different[1] || le[0] || le[1] != -1 || le[2] || le[3] != -1) return 4;
    return c[0] != 0 || d[0] != -1;
}
""")
    for char in ("-fsigned-char", "-funsigned-char"):
        for cc in (CLANG, [*CC, "-O0"], [*CC, "-O1"]):
            run(*cc, char, unit, "-o", "vector-convert")
            run("./vector-convert")
    print("ok   vector comparison types, NaNs, signed zeros and scalar broadcasts in both char modes")


def vector_diagnostics():
    prefix = """typedef short V __attribute__((vector_size(16)));
typedef float F __attribute__((ext_vector_type(4)));
typedef short D __attribute__((neon_vector_type(4)));
"""
    invalid = (
        "typedef int A __attribute__((vector_size(0)));",
        "typedef int A __attribute__((vector_size(12)));",
        "typedef float A __attribute__((vector_size(32)));",
        "typedef int *A __attribute__((vector_size(16)));",
        "typedef void A __attribute__((vector_size(16)));",
        "typedef _Bool A __attribute__((neon_vector_type(16)));",
        "typedef int A __attribute__((ext_vector_type(4294967300UL)));",
        "typedef V A __attribute__((vector_size(16)));",
        "typedef int A __attribute__((vector_size(-1)));",
        "typedef int A __attribute__((neon_vector_type(3)));",
        "V f(V a,F b){return a+b;}",
        "int f(V a){return a?1:0;}",
        "V f(D a){return (V)a;}",
        "V f(V a){return a + (void*)0;}",
        "V f(V a){return a + 65536;}",
        "V f(V a){return -32769 + a;}",
        "V f(V a, int x){return a + x;}",
        "V f(V a, unsigned short x){return x + a;}",
        "F f(F a){return a + 0.1;}",
        "F f(F a){return a + 16777217;}",
        "F f(F a, double x){return x - a;}",
        "F f(F a, int x){return a * x;}",
        "V f(V a){return a / a;}",
        "F f(F a){return ~a;}",
        "F f(F a,F b){return a & b;}",
        "V f(V a){return a << (float)2;}",
        "void f(const V a){a[1]=0;}",
        "void f(V a){(a+a)[0]=0;}",
        "short *f(V *a){return &(*a)[2];}",
        "V f(V a){return __cmetal_neon(V,999,a);}",
        "V f(V a){return __cmetal_neon(V,43,a);}",
        "V f(V a){return __cmetal_neon(V,43,a,a,a);}",
        "V f(V a){return __cmetal_neon(V,512,a);}",
        "V f(V a){return __cmetal_neon(V,514,a);}",
        "V f(V a){return __cmetal_neon(V,43,a,1);}",
        "void f(V a, const short *p){__cmetal_neon(V,513,p,a);}",
        "void f(V a){__cmetal_neon(int,43,a,a);}",
        "V f(V a){return __cmetal_neon(V,43.0,a,a);}",
    )
    for i, case in enumerate(invalid):
        src = source("bad-vector.c", prefix + "int active;\n" + case + "\n")
        result = run(*CC, "-c", src, fails=True)
        assert "error:" in result.stderr, (i, case)
    print(f"ok   {len(invalid)} malformed vector attributes, types, lvalues and intrinsic calls rejected")


def alignment_abi():
    mixed_calls("alignment")
    print("ok   16-byte static and automatic storage, integer and HFA spills and variadic calls in nine mixed builds")


def extended_alignment():
    mixed_calls("overalign")
    # An earlier VLA and the caller's outgoing area can each displace
    # SP from the alignment requested for a later dynamic object.
    unit = source("aligned-vla.c", r"""
#include <stdint.h>
int many(int a,int b,int c,int d,int e,int f,int g,int h,int i,int j) {
    return a+b+c+d+e+f+g+h+i+j;
}
int test(int n) {
    int a[n];
    a[0] = n;
    for (int k = n; k > 0; k -= 127) {
        alignas(1024) unsigned char data[k] = {};
        if ((uintptr_t)data % 1024 || sizeof data != k || a[0] != n) return 1;
        for (int i = 0; i < k; ++i) if (data[i]) return 2;
        data[k-1] = 91;
        if (many(1,2,3,4,5,6,7,8,9,10)!=55 || data[k-1]!=91) return 3;
    }
    return 0;
}
int main(void) { return test(1) || test(33) || test(8237); }
""")
    for opt in ("-O0", "-O3"):
        run(*CC, "-std=c23", opt, "-fuse-ld=metal", unit, "-o", "aligned-vla")
        run("./aligned-vla")
    print("ok   extended alignment, realigned frames, stack arguments, variadics and variable arrays")
