import re
import os
from pathlib import Path

from .harness import CC, CLANG, ROOT, run, source


def arm64_assembly():
    unit = ROOT / "tests/arm64_asm.c"
    for cc in (CLANG, CC):
        for opt in ("-O0", "-O1"):
            run(*cc, "-std=gnu99", opt, unit, "-o", "arm64-asm")
            assert run("./arm64-asm", timeout=10).stdout == "ARM64 INLINE ASSEMBLY: ALL PASSED\n"
    strict = source("strict_asm.c", r"""
        #ifndef __GCC_ASM_FLAG_OUTPUTS__
        #error missing asm flag support
        #endif
        int main(void) {
            int asm = 4;
            __asm__ volatile("add %w0,%w0,#3" : "+r"(asm));
            return asm != 7;
        }""")
    run(*CC, "-std=c99", strict, "-o", "strict_asm")
    run("./strict_asm")
    print("ok   arm64 operands, flags, memory, exclusive accesses, clobbers and asm goto")


def arm64_encodings():
    # Compare entire instruction streams with Apple's assembler. These
    # functions are only inspected. The executable cases use valid inputs.
    lines = []
    for prefix, bits in (("w", 32), ("x", 64)):
        a, b, c, d = (f"{prefix}{j}" for j in range(4))
        for op in "mov mvn neg negs clz cls rev rev16 rbit".split():
            lines.append(f"{op} {a},{b}")
        for op in "add adds sub subs adc adcs sbc sbcs and ands bic bics orr orn eor eon mul mneg sdiv udiv".split():
            lines.append(f"{op} {a},{b},{c}")
        for op in "lsl lsr asr ror".split():
            lines.extend([f"{op} {a},{b},{c}", f"{op} {a},{b},#{bits-1}"])
        for op in "madd msub".split():
            lines.append(f"{op} {a},{b},{c},{d}")
        for op in "csel csinc csinv csneg".split():
            lines.append(f"{op} {a},{b},{c},hi")
        for op in "cset csetm".split():
            lines.append(f"{op} {a},le")
        lines += [f"extr {a},{b},{c},#7", f"adds {a},{b},#4095", f"sub {b},{a},#17,lsl #12",
                  f"sub {a},{b},#-1", f"and {a},{b},#0x3fc0", f"orr {a},{b},#0x80000000",
                  f"eor {a},{b},{c},ror #13", f"cmp {a},{b},asr #6", f"cmn {a},#17",
                  f"tst {a},#31", f"mov {a},#-2", f"mov {b},#0xab0000", f"mov {c},#0x1ffff",
                  f"ldp {a},{b},[x3,#-16]", f"stp {b},{a},[x2,#32]",
                  f"0: cbnz {a},0b", f"cbz {c},2f", f"tbz {b},#{bits-1},0b",
                  f"tbnz {a},#7,2f", "b.hi 2f", "b 0b", "2: nop"]
        for suffix in (["", "b", "h"] if bits == 32 else [""]):
            for op in "ldr str".split():
                lines.extend([f"{op}{suffix} {a},[x3,#24]", f"{op}{suffix} {c},[x1,#-5]"])
            for op in "ldar stlr ldxr ldaxr".split():
                lines.append(f"{op}{suffix} {a},[x3]")
            for op in "stxr stlxr".split():
                lines.append(f"{op}{suffix} w2,{a},[x3]")
    lines += ["rev32 x1,x2", "umulh x0,x1,x2", "smulh x0,x1,x2", "sxtb x0,w1", "sxth w1,w2",
              "sxtw x1,w2", "uxtb w0,w1", "uxth w1,w2", "uxtw x1,w2", "ldrsw x0,[x2,#64]",
              "ldur x1,[x0,#-256]", "stur w0,[x1,#255]", "mov x1,#0xff00ff00ff00ff00",
              "add x0,x1,x2,lsl #63", "tst w0,w1,lsr #2", "clrex", "clrex #4", "isb", "isb sy",
              "yield", "nop", "dsb sy", "dmb ish", "dmb ishld", "dmb ishst", "dmb osh"]
    lines += ["prfm pldl1keep,[x0]", "prfm pldl2keep,[x1,#24]", "prfm pldl3strm,[x1,#8]",
              "prfm pstl1keep,[x0]", "prfm plil2strm,[x0]", "ldrb w0,[x1,w2,SXTW]",
              "ldr x0,[x1,w2,UXTW #3]", "ldrsw x0,[x1,x2,lsl #2]", "str w0,[x1,w2,sxtw]",
              "ldrh w0,[x1,x2]", "add x0,x1,w2,UXTW", "subs x0,x1,w2,SXTW #3",
              "cinv w1,w1,cc", "cinc x0,x1,hi", "cneg x0,x1,ge"]
    lines += ["mrs x0,CurrentEL", "mrs x1,MPIDR_EL1", "mrs x2,cntfrq_el0", "mrs x3,cntpct_el0",
              "mrs x0,cntvct_el0", "hvc #0", "hvc #65535", "brk #4660", "svc #1",
              "wfe", "wfi", "sev", "sevl"]
    # Do not split a set of numeric labels between templates.
    groups = []
    for line in lines:
        if not groups or len(groups[-1]) == 32 or line.startswith("0:"):
            groups.append([])
        groups[-1].append(line)
    blocks = ['__asm__ volatile("' + r'\n'.join(g) + '" ::: "x0","x1","x2","x3");' for g in groups]
    unit = source("asm_words.c", "void words(void){\n" + "\n".join(blocks) + "\n}")
    assembly = source("words.s", "\n".join(lines) + "\n")
    run(*CLANG, "-c", assembly, "-o", "expected.o")

    def words(obj):
        listing = run("xcrun", "otool", "-tvV", "-j", obj).stdout
        return re.findall(r'^[0-9a-f]{16}\s+([0-9a-f]{8})\s', listing, re.M)

    expected = words("expected.o")
    assert len(expected) == len(lines)
    for opt in ("-O0", "-O1"):
        run(*CC, opt, "-c", unit)
        actual = words("asm_words.o")
        assert len(actual) >= len(expected)
        for line, want, got in zip(lines, expected, actual):
            assert want == got, (opt, line, want, got)
    print(f"ok   {len(lines)} arm64 instruction encodings compared with Apple's assembler")


def asm_linkage():
    leaf = source("leaf.c", r"""
        __asm__(".text\n"
                ".p2align 2\n"
                ".globl _sum\n"
                "_sum:\n"
                "add w0,w0,w1\n"
                "ret\n");
        extern int sum(int x, int y);
        static long times3(long);
        __asm(".text\n_times3:\nadd x0,x0,x0,lsl #1\nret");
        int combined(int x) { return (int)times3(sum(x,4)); }
        __asm__(".global _answer\n_answer:\nmov w0,#42\nret");
    """)
    caller = source("asm_call.c", r"""
        static int five(int x) { return x * 5; }
        extern int four(int);
        #define CALL(dst, src, f) __asm__ volatile( \
            "mov w0, %w1\n\t" \
            "b Lnext_%=\n\t" \
            "mov w0,#1\n" \
            "Lnext_%=:\n\t" \
            "bl %c[fn]\n\t" \
            "mov %w0,w0" \
            : "=r"(dst) : "r"(src),[fn]"i"(f) : "x0","lr","memory","cc")
        int calc(int x) {
            int a[2] = {0};
            CALL(a[0],x,five);
            CALL(a[1],x+2,&four);
            return a[0] + a[1];
        }
    """)
    main = source("asm_main.c", """
        int sum(int, int);
        int answer(void);
        int combined(int);
        int calc(int);
        int four(int x) { return x * 4; }
        int main(void) {
            return answer()!=42 || sum(3,8)!=11 || combined(5)!=27 || calc(9)!=89;
        }
    """)
    for producer in (CC, CLANG):
        for opt in ("-O0", "-O1"):
            run(*producer, opt, "-c", leaf, caller)
            listing = run("xcrun", "nm", "leaf.o").stdout
            for name in ("T _sum", "T _answer", "t _times3"):
                assert name in listing, (opt, name, listing)
            relocs = run("otool", "-rv", "asm_call.o").stdout
            for name in ("_five", "_four"):
                assert re.search(rf"BR26\s+False\s+{name}\b", relocs), relocs
            for consumer in (CC, CLANG):
                run(*consumer, opt, main, "leaf.o", "asm_call.o", "-o", "asm_link")
                run("./asm_link")
    print("ok   file-scope arm64 functions, local labels, branch relocations and 8 mixed Clang links")
    longest = source("long_asm.c", r'__asm__(".globl _longest\n_longest:\n' +
                     r'nop\n' * 62 + r'mov w0,#5\nret");')
    run(*CC, "-c", longest)
    listing = run("otool", "-tv", "long_asm.o").stdout
    assert len(re.findall(r"\bnop\b", listing)) == 62 and "ret" in listing, listing
    ten = source("many_regs.c", r"""
        int main(void) {
            int a[4];
            __asm__ volatile("add %w0,%w4,%w9\n\tadd %w1,%w5,%w8\n\t"
                             "sub %w2,%w6,%w7\n\tadd %w3,%w8,%w9"
                             : "=&r"(a[0]),"=&r"(a[1]),"=&r"(a[2]),"=&r"(a[3])
                             : "r"(2),"r"(5),"r"(8),"r"(4),"r"(3),"r"(6));
            return a[0]!=8 || a[1]!=8 || a[2]!=4 || a[3]!=9;
        }""")
    for level in ("-O0", "-O1"):
        run(*CC, level, ten, "-o", "ten")
        run("./ten")
    print("ok   full 64-instruction leaf and 10 assembly registers with spilled operands")


def debug_lines():
    folder = Path("debug 雪")
    folder.mkdir()
    header = source(folder / "step.h", """#pragma once
static int twice(int x) {
    return x * 2;
}
#define ADD(X) total += twice(X)
""")
    body = source(folder / "measure.c", """#include "step.h"
int total;
int *address = &total;
static int unused(void) { return 333; }
__attribute__((section("__TEXT,__cold"))) int measure(int n) {
    total = 0;
    if (0)
        total = 10000;
    for (int i = 0; i < n; ++i)
        ADD(i);
    return *address;
}
""")
    main = source(folder / "entry.c", """int measure(int);
int main(void) {
    return measure(4) != 12;
}
""")
    pair = source(folder / "pair.c", '#include "step.h"\nint pair(int x) { return twice(x); }\n')
    data = source(folder / "only.c", "int storage;\n")
    units = [pair, main, data, body]
    dump = ["xcrun", "dwarfdump"]

    def verify(path):
        result = run(*dump, "--verify", path)
        assert "No errors." in result.stdout, result.stdout + result.stderr

    def section(path, name):
        return run("xcrun", "otool", "-s", "__TEXT", name, path).stdout.splitlines()[1:]

    for opt in ("-O0", "-O1"):
        run(*CC, opt, "-g", "--repeat", "2", "-c", *units)
        objects = [Path(p.name).with_suffix(".o") for p in units]
        together = [p.read_bytes() for p in objects]
        run(*CC, opt, "-gline-tables-only", "--batch-size", "1", "-c", *reversed(units))
        assert together == [p.read_bytes() for p in objects]
        for obj in (objects[0], objects[1], objects[-1]):
            verify(obj)
        assert b"__DWARF" not in objects[2].read_bytes()
        obj = objects[-1]
        info = run(*dump, "--debug-info", "--debug-line", "--debug-ranges", obj).stdout
        assert '"measure"' in info and '"twice"' in info
        assert "step.h" in info and "measure.c" in info
        assert ('"unused"' in info) == (opt == "-O0")
        assert info.count("end_sequence") == (3 if opt == "-O0" else 1), info
        assert info.count("DW_TAG_inlined_subroutine") == int(opt == "-O1"), info
        if opt == "-O1":
            assert 'DW_AT_abstract_origin' in info and 'DW_AT_call_line' in info, info
        rows = [tuple(int(x, 16 if i == 0 else 10) for i, x in enumerate(m))
                for m in re.findall(r"^(0x[0-9a-f]+)\s+(\d+)\s+(\d+)\s+(\d+)", info, re.M)]
        assert (10, 9, 1) in [r[1:] for r in rows] and (3, 5, 2) in [r[1:] for r in rows], info
        assert not any(line == 8 and file == 1 for pc, line, column, file in rows)
        address = next(pc for pc, line, column, file in rows if file == 1 and line == 10)
        lookup = run(*dump, "--lookup", hex(address), obj).stdout
        assert 'measure' in lookup and 'measure.c' in lookup, lookup
        plain = run(*CC, opt, "--stats", "-c", body, "-o", "plain.o")
        text = run("xcrun", "otool", "-l", obj).stdout
        sections = re.findall(r"sectname __(?:text|cold)\s+segname __TEXT\s+addr \S+\s+size (0x[\da-f]+)", text)
        code_bytes = sum(int(s, 16) for s in sections)
        assert code_bytes and f"{code_bytes} code bytes" in plain.stderr, plain.stderr
        run(*CC, opt, "-g", "-g0", "-c", body, "-o", "stripped.o")
        assert Path("plain.o").read_bytes() == Path("stripped.o").read_bytes()
        for name in ("__text", "__cold"):
            assert section(obj, name) == section("plain.o", name)
        run(*CC, opt, "-g", *units, "-o", "symbols")
        run("./symbols")
        bundle = Path("symbols.dSYM")
        verify(bundle)
        uuids = [run(*dump, "--uuid", p).stdout.split()[1] for p in ("symbols", bundle)]
        assert uuids[0] == uuids[1]
        # The linked executable no longer has its temporary input objects.
        # LLDB must find the dSYM and resolve a header and a macro call.
        lookup = run("xcrun", "lldb", "--no-lldbinit", "--batch",
                     "-o", "image lookup -f step.h -l 3",
                     "-o", "image lookup -f measure.c -l 10",
                     "-o", "breakpoint set -f entry.c -l 3", "./symbols").stdout
        assert "step.h:3:5" in lookup and "measure.c:10:9" in lookup and "entry.c:3" in lookup, lookup
        if opt == "-O1":
            assert lookup.count("[inlined] twice at step.h:3:5") == 2, lookup
        if opt == "-O0":
            source(bundle / "keep", "keep")
        else:
            assert (bundle / "keep").read_text() == "keep"

    # Rebase the contribution from a static library next to a Clang CU.
    run(*CC, "-g", "--emit-archive", "debug.a", body)
    run(*CLANG, "-gdwarf-4", "-gline-tables-only", "-c", main, "-o", "external.o")
    run(*CC, "-g", "external.o", "debug.a", "-o", "mixed debug")
    run("./mixed debug")
    verify("mixed debug.dSYM")
    info = run(*dump, "--debug-info", "mixed debug.dSYM").stdout
    assert '"measure"' in info and '"main"' in info and '"twice"' in info
    print("ok   DWARF v4, optimized PCs, macro and header locations, LLDB, mixed Clang and library dSYMs")


def debug_boundaries():
    # Two files with the same name, plus a byte immediately beyond one
    # MiB in the main file. Exercise both lexical scan paths and the
    # variable-length file, column, line and instruction deltas.
    roots = [Path("line-first"), Path("line-second")]
    for folder in roots:
        folder.mkdir()
    a, b = [folder / "same.c" for folder in roots]
    a.write_bytes(b" " * (1 << 20) + b"\rint compact(void) {\r\n" + b"\n" * 8192 +
                  b" " * 200 + b"return 7;\r}\n")
    b.write_text("int second(int n){\n" + "    n += 1;\n" * 1024 + "    return n;\n}\n")
    run(*CC, "-g", "-c", a, b, "--outdir", "line-objects")
    for index, line, column in [(0, 8195, 201), (1, 1026, 5)]:
        obj = Path("line-objects") / f"{index:04}_same.o"
        run("xcrun", "dwarfdump", "--verify", obj)
        rows = run("xcrun", "dwarfdump", "--debug-line", obj).stdout
        assert f"{roots[index]}/same.c" in rows
        assert re.search(rf"^0x\w+\s+{line}\s+{column}\s+1\s", rows, re.M), rows[-600:]
    for j in range(130):
        source(f"seq{j}.h", f"static int fn{j}(void){{return {j};}}\n")
    headers = source("many_headers.c", "".join(f'#include "seq{j}.h"\n' for j in range(130)) +
                     "int main(void) { return fn129() != 129; }\n")
    run(*CC, "-g", "-c", headers)
    dump = run("xcrun", "dwarfdump", "--debug-line", "many_headers.o").stdout
    assert re.search(r"^0x\w+\s+1\s+\d+\s+131\s", dump, re.M), dump[-400:]
    run(*CC, "-g", "many_headers.o", "-o", "many_headers")
    run("./many_headers")
    run("xcrun", "dwarfdump", "--verify", "many_headers.dSYM")

    # File-scope assembly has no C statement records. Its first address
    # must belong to the assembly definition, even with a C prototype.
    unit = source("raw.c", r"""int raw(void);

__asm__(".text\n.globl _raw\n_raw:\nmov w0, #9\nret");
int main(void) { return raw() != 9; }
""")
    run(*CC, "-g", unit, "-o", "raw")
    run("./raw")
    raw = run("xcrun", "dwarfdump", "--debug-line", "raw.dSYM").stdout
    assert re.search(r"^0x\w+\s+3\s+1\s+1\s", raw, re.M), raw

    # Protect existing artifacts if the debug output collides, is a
    # symlink, or aliases an input through the filesystem.
    old = Path("raw").read_bytes()
    dwarf = Path("raw.dSYM/Contents/Resources/DWARF/raw")
    prior = dwarf.read_bytes()
    source("change.c", "int main(void){return 1;}\n")
    dwarf.write_bytes(unit.read_bytes())
    os.link(dwarf, "keep.c")
    result = run(*CC, "-g", "keep.c", "-o", "raw", fails=True)
    assert "overwrite input" in result.stderr and dwarf.read_bytes() == unit.read_bytes()
    dwarf.write_bytes(prior)
    assert Path("raw").read_bytes() == old
    Path("protected.dSYM").symlink_to("raw.dSYM", target_is_directory=True)
    result = run(*CC, "-g", "change.c", "-o", "protected", fails=True)
    assert "debug bundle" in result.stderr and not Path("protected").exists()
    assert dwarf.read_bytes() == prior
    print("ok   DWARF large files, CRLF, file 131, assembly entries and staged bundle safety")


def asm_diagnostics():
    forms = [
        ('asm(""); asm("nop")', "expected"),
        ('asm volatile volatile("nop");', 'invalid inline assembly statement'),
        ('asm (42);', 'invalid inline assembly statement'),
        (r'asm ("bad\0text");', 'invalid inline assembly statement'),
        ('asm("mov %w0,#1":"r"(x));', 'constraint'),
        ('asm("" : "+r"(x) : "0"(x));', 'constraint'),
        ('asm("" : "=r"(x) : "0"(x), "0"(x));', 'constraint'),
        ('asm("" : "=r"(x) : "0"(1L));', 'constraint'),
        ('asm("" : "=z"(x));', 'constraint'),
        ('asm("" : "=@ccxy"(x));', 'constraint'),
        ('asm("" : "=r"(x) : "[bad]"(x));', 'constraint'),
        ('asm("" : : "I"(4097));', 'constraint'),
        ('asm("" : : "i"(x));', 'assembly operand'),
        ('asm("mov %w2, #0" : "=r"(x));', 'assembly operand'),
        ('asm("mov %w[m],#1" : [n]"=r"(x));', 'assembly operand'),
        ('asm("" : [n]"=r"(x) : [n]"r"(x));', 'assembly operand'),
        ('asm("" : "=r"(1));', 'lvalue'),
        ('asm("" : : "r"(1.0));', 'assembly operand'),
        ('asm("mov %w0, #1" : "=@cceq"(x));', 'assembly operand'),
        ('asm("" ::: "v0");', 'clobber'),
        ('asm("mov x8,#4");', 'clobber'),
        ('asm("add %w0, %x0, #2" : "+r"(x));', 'assembly instruction'),
        ('asm("hvc #65536");', 'assembly instruction'),
        ('asm("svc #-1");', 'assembly instruction'),
        ('asm("brk");', 'assembly instruction'),
        ('asm("mrs %w0,CurrentEL":"=r"(x));', 'assembly instruction'),
        ('asm("mrs %0,unknown":"=r"(x));', 'assembly instruction'),
        ('asm("sub %w0,%w0,#4097" : "+r"(x));', 'assembly instruction'),
        ('asm("str %w0,[%x1,#99999]" :: "r"(x), "r"(&x));', 'assembly instruction'),
        ('asm("add xzr,xzr,#1");', 'assembly instruction'),
        ('asm("mov xzr,#0xff00ff00");', 'assembly instruction'),
        ('asm("stxr w0,w0,[x1]" ::: "x0","x1");', 'assembly instruction'),
        ('asm("ldp x1,x1,[x0]" ::: "x0","x1");', 'assembly instruction'),
        ('asm("lsl %w0,%w0,#32" : "+r"(x));', 'assembly instruction'),
        ('asm("unknown");', 'assembly instruction'),
        ('asm("b.eq 1f");', 'assembly instruction'),
        ('asm("1: b 2b");', 'assembly instruction'),
        ('asm goto ("b %l[missing]" : : : : here); here: x++;', 'assembly operand'),
        ('asm goto ("b %l0" : : : : missing);', 'label'),
        ('asm goto ("b %l1" : "+r"(x) : : : ok); ok: x++;', 'assembly operand'),
        ('asm goto ("b %l0" : : : : to); int a[x]; to: a[0]=2;', 'variable'),
        ('asm("' + r'nop\n'*65 + '");', 'assembly exceeds'),
        ('asm("' + ' ' * 4097 + '");', 'assembly exceeds'),
        ('asm("" : : ' + ','.join(['"r"(x)'] * 11) + ');', 'assembly exceeds'),
        ('asm("" : : ' + ','.join(['"i"(1)'] * 17) + ');', 'assembly exceeds'),
        ('asm("nop" ::: '+','.join(['"x0"']*5)+', "x30");', 'clobber'),
    ]
    forms += [
        ('asm("ldr w0, [x1, w2]" ::: "x0","x1","x2");', "assembly operand"),
        ('asm("str w0, [x1, w2, sxtw #3]" ::: "x0","x1","x2");', "assembly instruction"),
        ('asm("add x0, x1, w2, uxtw #5" ::: "x0","x1","x2");', "assembly instruction"),
        ('asm("prfm pldl4keep, [x0]" ::: "x0");', "assembly instruction"),
        ('asm("prfm pldl1keep, [x0,#9]" ::: "x0");', "assembly instruction"),
    ]
    forms += [(f'asm("" ::: "{r}");', 'clobber') for r in ("x18","w18","fp","x29","x30","x31","sp","lr")]
    for j, (body, reason) in enumerate(forms):
        unit = source("bad_asm.c", f"int f(int x){{{body} return x;}}")
        err = run(*CC, "-std=gnu99", "-c", unit, fails=True).stderr
        assert reason in err, (j, body, reason, err)
    top = [
        ('asm("_sum:");', "file-scope"),
        (r'asm("_sum:\nmov w0,#2");', "file-scope"),
        (r'asm(".globl _x\n_y:\nret");', "file-scope"),
        (r'asm("_x:\nret"); int x(void);', "file-scope"),
        (r'asm("_x:\nret"); asm("_x:\nret");', "duplicate function"),
        (r'asm(".globl _x\n_x:\nret"); int x;', "file-scope"),
        (r'asm("_x:\nb 1f\nret\n1:");', "assembly instruction"),
        (r'asm("_x:\nmov x19,#1\nret");', "clobber"),
        (r'asm("_x:\nret\n_y:\nret");', "file-scope"),
        (r'asm(".data\n_x:\nret");', "file-scope"),
        (r'asm("_x:\nbl _y\nret");', "assembly instruction"),
        (r'asm("_x:\nsub sp,sp,#16\nret");', "assembly instruction"),
        ('int f(int x){asm("ret");return x;}', "assembly instruction"),
        (r'int f(void){asm("b Lgone_%=" ::: "cc");return 0;}', "assembly instruction"),
        (r'int f(void){asm("Ldup: nop\nLdup: nop");return 0;}', "assembly instruction"),
        ('int g(void);int f(void){asm("mov %w0,#0"::"i"(g));return 0;}', "assembly operand"),
        (r'int g(void);int f(void){asm("' + r'bl %c0\n' * 30 +
         '"::"i"(g):"lr");return 0;}', "capacity"),
    ]
    for body, reason in top:
        unit = source("bad_def.c", body)
        err = run(*CC, "-std=gnu99", "-c", unit, fails=True).stderr
        assert reason in err, (body, reason, err)
    print(f"ok   {len(forms)+len(top)} arm64 constraint, clobber, instruction and branch diagnostics")
