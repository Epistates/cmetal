import random
from pathlib import Path

from .harness import CC, CLANG, run, source


def attribute_objects():
    import struct

    unit = source("sections.c", r"""#include <stdio.h>
#define USED __attribute__((used))
#define TEXT __attribute__((section("__TEXT,__fn")))
#define DATA __attribute__((section("__DATA,__test_data")))
#define SAME(x) __attribute__((alias(#x)))
#define WEAK __attribute__((weak))
int alias(int) SAME(impl);
int alias2(int) SAME(alias);
extern int dataAlias SAME(data);
WEAK int weak_var=27;
int weak_func(int a) WEAK;
int weak_func(int a) {return a+2;}
TEXT int impl(int x){return x+10;}
DATA int z;
static __attribute__((section("__TEXT,__fn"))) int dead(void){return 21;}
static USED int live(void){return 22;}
int data DATA=44;
TEXT int extra(int x){return weak_func(x)+weak_var+dataAlias+z;}
int *table[] DATA={&weak_var,&dataAlias};
static const int nums[] __attribute__((section("__TEXT,__numbers")))={4,5,6};
static int (*const keep[])(int) __attribute__((used,section(".init_list")))={extra,alias2};
int last;
int main(void){
 dataAlias++;
 z=3;
 last=2;
 printf("%d %d %d %d %d %d %d %d %d\n",alias2(4),extra(10),keep[0](10),*table[0],data,*table[1],nums[1],last,99);
 return 0;
}
""")
    strong = source("provider.c", "int weak_func(int n){return 3;} int weak_var=12;\n")
    for opt in ("-O0", "-O1"):
        run(*CC, opt, "--repeat", "2", "-c", unit)
        obj = Path("sections.o").read_bytes()
        magic, cpu, _, kind, commands, size, flags, _ = struct.unpack_from("<8I", obj)
        assert (magic, cpu, kind) == (0xfeedfacf, 0x100000c, 1) and flags & 0x2000
        pos = 32
        sections, symtab = {}, None
        for _ in range(commands):
            cmd, n = struct.unpack_from("<II", obj, pos)
            if cmd == 0x19:
                count, = struct.unpack_from("<I", obj, pos+64)
                assert n == 72 + count * 80
                end = 0
                for j in range(count):
                    name, seg, start, length, offset, align, rel, nr, attr = struct.unpack_from(
                        "<16s16sQQ5I", obj, pos + 72 + 80*j)
                    key = seg.rstrip(b"\0"), name.rstrip(b"\0")
                    assert key not in sections and start >= end and start % (1 << align) == 0
                    end = start + length
                    if attr & 255 != 1:
                        assert offset == 32 + size + start and offset + length <= len(obj)
                    records = [struct.unpack_from("<II", obj, rel+8*k) for k in range(nr)]
                    assert all(addr < length for addr, _ in records)
                    assert [a for a, _ in records] == sorted((a for a, _ in records), reverse=True)
                    sections[key] = (j+1, start, length, attr, records)
            elif cmd == 2:
                symtab = struct.unpack_from("<4I", obj, pos+8)
            pos += n
        assert pos == 32 + size
        sym, count, strings, length = symtab
        names, symbols = [], {}
        for j in range(count):
            index, typ, sid, desc, value = struct.unpack_from("<IBBHQ", obj, sym + j * 16)
            assert index < length and sid <= len(sections)
            start = strings + index
            name = obj[start:obj.index(0, start, strings + length)].decode()
            assert name not in symbols
            names.append(name)
            symbols[name] = (sid, value, desc)
        assert symbols["_alias"] == symbols["_alias2"] == symbols["_impl"]
        assert symbols["_dataAlias"] == symbols["_data"]
        assert symbols["_weak_func"][2] == symbols["_weak_var"][2] == 0x80
        assert symbols["_live"][2] == symbols["_keep"][2] == 0x20
        code = sections[b"__TEXT", b"__fn"]
        assert code[0] == symbols["_extra"][0] == symbols["_impl"][0]
        assert code[3] == 0x80000400
        assert {r >> 28 for _, r in code[4]} >= {2, 3, 4, 5, 6}
        for key, expected in [((b"__DATA", b"__test_data"), ["_dataAlias", "_weak_var"]),
                              ((b"__DATA_CONST", b".init_list"), ["_alias2", "_extra"])]:
            records = sections[key][4]
            assert [names[r & 0xffffff] for _, r in records] == expected
            assert all(r >> 24 == 0xe for _, r in records)
        for files, expected in (([], "14 87 87 27 45 45 5 2 99\n"), ([strong], "14 63 63 12 45 45 5 2 99\n")):
            run(*CLANG, "-Wl,-dead_strip", "sections.o", *files, "-o", "sections")
            assert run("./sections").stdout == expected
            linked = run("xcrun", "nm", "-j", "sections").stdout.splitlines()
            assert "_live" in linked and "_dead" not in linked
    # The linker may coalesce multiple weak names on the same atom.
    # Each strong replacement must affect just the name it defines.
    twins = source("twins.c", r"""
#define WEAK __attribute__((weak))
#define ALIAS(x) __attribute__((weak,alias(#x)))
WEAK int real(void) { return "body"[0] - 86; }
int soft(void) ALIAS(real);
int through(void) ALIAS(soft);
WEAK int real_data __attribute__((section(".shared"))) = 14;
extern int soft_data ALIAS(real_data);
int values(void) {return real()*100+soft();}
int data(void) {return real_data*100+soft_data;}
int other(void) {return through();}
""")
    run(*CC, "-c", twins)
    listing = run("xcrun", "nm", "-nm", "twins.o").stdout
    assert listing.count("l_.def.") == 2, listing
    for choice, want, numbers in (("", 1212, 1414), ("soft", 1234, 1456), ("real", 3412, 5614)):
        replacement = f"int {choice}(void){{return 34;}} int {choice}_data=56;" if choice else ""
        host = source("replace.c", replacement + "int values(void),data(void),other(void);"
                      + f"int main(void){{return values()!={want} || data()!={numbers} || other()!=12;}}")
        run(*CLANG, "-c", host)
        for order in (["twins.o", "replace.o"], ["replace.o", "twins.o"]):
            run(*CLANG, "-Wl,-dead_strip", *order, "-o", "replace")
            run("./replace")
    weak = source("optional.c", "extern int opt(void) __attribute__((weak_import)); int f(void){return opt?opt():0;}")
    run(*CC, "-c", weak)
    assert "weak external _opt" in run("xcrun", "nm", "-nm", "optional.o").stdout
    parts = [f'int a{n} __attribute__((__section__("area{n:012d}")))={n};\n' for n in range(33)]
    run(*CC, "-c", source("limit.c", "".join(parts[:32])))
    assert "32 custom" in run(*CC, "-c", source("over.c", "".join(parts)), fails=True).stderr
    print("ok   Mach-O sections, alias chains, ordered fixups, weak imports, strong overrides and dead stripping")


def static_libraries():
    # Apple's independent archiver sees exactly the same generated members.
    # Compare every index entry, header and padding byte as well as payloads.
    folder = Path("libraries 雪")
    folder.mkdir()
    out = folder / "members"
    actual = folder / "generated.a"
    expected = folder / "reference.a"
    def compare(units, mode, *flags):
        before = run(*CC, *flags, "--stats", "--repeat", "2", "--batch-size", "7",
                     "--emit-archive", actual, *units).stderr
        assert "archive |" in before and mode + " index" in before, before[-360:]
        data = actual.read_bytes()
        run(*CC, *flags, "--batch-size", "16", "--outdir", out, *units)
        members = [out / f.with_suffix(".o").name for f in units]
        run("xcrun", "libtool", "-static", "-D", "-arch_only", "arm64",
            "-no_warning_for_no_symbols", "-o", expected, *members)
        assert data == expected.read_bytes(), (len(data), expected.stat().st_size, before[-400:])
        return data

    empty = source(folder / "unused.c", "static int unused(void){return 17;}\n")
    assert len(compare([empty], "sorted")) > 96
    # Member names of exactly eight bytes, just over a multiple of
    # eight and multibyte paths must align the following object.
    first = source(folder / "123456.c", """
static int secret=4;
int *get_secret(void){return &secret;}
int first_symbol __attribute__((weak))=3;
static int private_input(void){return 8;}
int exposed(void) __asm__("_custom_name");
int exposed(void){return private_input();}
""")
    next_unit = source(folder / "long name 雪.c", """
int first_symbol __attribute__((weak))=5;
int shadow __attribute__((visibility("hidden")))=16;
extern int twin __attribute__((alias("shadow")));
int external(void);
int use_external(void){return external();}
""")
    plain = source(folder / "1234567890123456.c", """
_Thread_local int local=9;
int tls_value(void){return ++local;}
""")
    compare([first, next_unit, plain, empty], "member-order", "-g", "-O0")
    compare([empty, plain, next_unit, first], "member-order", "-O1")
    compare([plain, first], "sorted", "-O1", "-g")
    # Explicit object inputs still use the system's general Mach-O reader.
    run(*CC, "-g", "--emit-archive", actual, plain, out / "123456.o")
    assert actual.read_bytes() == expected.read_bytes()

    # Randomize both runs and names, including prefix relationships. The
    # last merge has an incomplete right half. Exercise cross-member lookup
    # by pulling the final archive member from a function in the first.
    rng = random.Random(8141)
    ids = list(range(4097))
    rng.shuffle(ids)
    many = []
    for n in range(65):
        definitions = [f"int shared_prefix_{i}={i};\n" for i in ids[n::65]]
        if n == 0:
            definitions.append("int tail(void);int head(void){return tail()+1;}\n")
        if n == 64:
            definitions.append("int tail(void){return 40;}\n")
        many.append(source(folder / f"item{n}.c", "".join(definitions)))
    large = compare(many, "sorted", "-O1")
    assert int.from_bytes(large[88:92], "little") == 4099 * 8
    caller = source(folder / "archive.c", """
extern int shared_prefix_0, shared_prefix_4096;
int head(void);
int main(void){return head()!=41 || shared_prefix_0 || shared_prefix_4096!=4096;}
""")
    run(*CLANG, caller, actual, "-o", "archive-check")
    run("./archive-check")
    # The next request must not publish already-collected members if a
    # later group fails. Exercise a small library after that failure.
    bad = source(folder / "broken.c", "int broken(void){return undeclared;}\n")
    run(*CC, "--batch-size", "1", "--emit-archive", actual, first, bad, fails=True)
    assert actual.read_bytes() == large
    compare([plain], "sorted")
    print("ok   Darwin archives match libtool, 4,099 exports, weak duplicates, debug, TLS and mixed input")


def inspect_relocatable(obj):
    import struct
    magic, cpu, _, kind, commands, size, _, _ = struct.unpack_from("<8I", obj)
    assert (magic, cpu, kind, commands) == (0xfeedfacf, 0x100000c, 1, 4)
    pos, sections, relocations = 32, {}, []
    for _ in range(commands):
        cmd, n = struct.unpack_from("<II", obj, pos)
        if cmd == 0x19:
            segment, files, count = struct.unpack_from("<QQ8xI", obj, pos + 40)
            assert n == 72 + count * 80 and segment % 16 == 0 and segment >= 32 + size
            end = 0
            for j in range(count):
                name, seg, start, length, offset, align, rel, nr, attr = struct.unpack_from(
                    "<16s16sQQ5I", obj, pos + 72 + 80*j)
                key = seg.rstrip(b"\0"), name.rstrip(b"\0")
                assert key not in sections and start >= end and start % (1 << align) == 0
                if attr & 255 in (1, 0x12):
                    assert not offset and not nr and start >= files
                else:
                    assert offset == segment + start and start + length <= files
                    assert not any(obj[segment+end:offset]), key
                end = start + length
                records = [struct.unpack_from("<II", obj, rel+8*k) for k in range(nr)]
                assert all(addr < length for addr, _ in records)
                assert [a for a, _ in records] == sorted((a for a, _ in records), reverse=True)
                sections[key] = (start, length, align)
                relocations.extend(r for _, r in records)
        elif cmd == 2:
            sym, total, strings, length = struct.unpack_from("<4I", obj, pos+8)
            assert strings == sym + 16*total and strings + length == len(obj)
        elif cmd == 0xb:
            local, nlocal, public, npublic, imports, nimports = struct.unpack_from("<6I", obj, pos+8)
        pos += n
    assert pos == 32 + size
    assert (local, public, imports, total) == (0, nlocal, public+npublic, imports+nimports)
    for r in relocations:
        index = r & 0xffffff
        if r & 0x08000000:
            assert index < total
        else:
            assert r >> 24 == 6 and 0 < index <= len(sections)
    names = []
    regions = list(sections.values())
    for j in range(total):
        index, typ, sid, desc, value = struct.unpack_from("<IBBHQ", obj, sym + j*16)
        assert index < length and sid <= len(sections)
        start = strings + index
        names.append(obj[start:obj.index(0, start, strings + length)])
        if j < imports:
            assert sid and typ & 15 == (14 if j < public else 15)
            base, span, _ = regions[sid-1]
            assert base <= value <= base+span
        else:
            assert typ == 1 and sid == value == 0
    assert len(set(names[public:])) == npublic + nimports
    assert names[public:imports] == sorted(names[public:imports])
    assert names[imports:] == sorted(names[imports:])
    return sections, names[:public], names[public:imports], names[imports:]


def overaligned_sections():
    import struct
    # Force a gap larger than the partial linker's copy group. Check
    # initialized data, custom sections, BSS and an aligned object with
    # internal padding in the same translation unit.
    left = source("lead.c", r"""
int head __attribute__((section("__DATA,__wide"))) = 11;
int seed = 12;
int first;
""")
    right = source("aligned.c", r"""
#include <stdalign.h>
int tail __attribute__((aligned(4096), section("__DATA,__wide"))) = 13;
int middle = 14;
alignas(4096) int after = 15;
int end = 16;
alignas(1024) int last;
alignas(64) const short item = 17;
""")
    main = source("entry.c", r"""
#include <stdint.h>
extern int head, seed, first, tail, middle, after, end, last;
extern const short item;
int main(void) {
    if (((uintptr_t)&tail | (uintptr_t)&after) & 4095) return 1;
    if ((uintptr_t)&last % 1024 || (uintptr_t)&item % 64) return 2;
    if (first || last || head!=11 || seed!=12 || tail!=13) return 3;
    return middle!=14 || after!=15 || end!=16 || item!=17;
}
""")
    target = Path("assembled.o")
    for level in ("-O0", "-O3"):
        run(*CC, level, "-g", "-r", "--batch-size", "1", left, right, "-o", target)
        data = target.read_bytes()
        sections, _, _, _ = inspect_relocatable(data)
        start, length, shift = sections[b"__DATA", b"__wide"]
        base = struct.unpack_from("<Q", data, 32 + 40)[0]
        assert shift == 12 and not (base + start) % 4096 and length >= 4100
        assert not any(data[base+start+4:base+start+4096])
        assert struct.unpack_from("<I", data, base + start + 4096)[0] == 13
        run(*CLANG, main, target, "-o", "placed")
        run("./placed")
        run(*CC, level, "-fuse-ld=metal", left, right, main, "-o", "placed")
        run("./placed")
    # Keep one large alignment from consuming the file budget of all
    # 32 independent sections. Include an interior gap.
    fields = ["_Alignas(4096) int value = 1;"]
    for i in range(32):
        align = "aligned(1024)," if i == 13 else ""
        fields.append(f'int v{i} __attribute__(({align}section("__DATA,__v{i}"))) = {i+1};')
    run(*CC, "-std=c11", "-r", source("sections.c", "\n".join(fields)),
        source("sentinel.c", "int sentinel = 1;"), "-o", target)
    data = target.read_bytes()
    sections, _, _, _ = inspect_relocatable(data)
    assert len(data) < 65536 and sections[b"__DATA", b"__v13"][2] == 10
    assert sections[b"__DATA", b"__v14"][2] == 4
    print("ok   4 KiB section boundaries and zeroed partial link gaps through both linkers")


def relocatable_objects():
    # Each input has distinct private symbols with identical names. Cross
    # references also cover the GOT, TLV descriptors, pointer addends,
    # aliases, custom sections and __mod_init_func.
    folder = Path("partial link 雪")
    (folder / "first").mkdir(parents=True)
    (folder / "second").mkdir()
    left = source(folder / "first/common.c", r'''
extern int right(int), winner(int), missing(int) __attribute__((weak_import));
extern int values[], extra;
extern __thread int per, lazy;
static int shift=3;
static const char label[]="first";
static int used;
int *pick=values+2;
int (*callback)(int)=right;
static inline int helper(int n){return n*2+3;}
int inc(int n) __attribute__((section("__TEXT,__helpers")));
int inc(int n){return helper(n)+shift;}
int before __attribute__((section("__DATA,__shared")))=4;
__attribute__((constructor)) static void setup(void){used=19;}
__attribute__((visibility("hidden"))) int left(int n) {
    int data[]={label[0],*pick,**(int*[]){&before}};
    int x = callback(n)+data[0]+data[1]+data[2]+used+extra+winner(n);
    if (missing) x+=missing(n);
    return x + ++per + ++lazy;
}
''')
    right = source(folder / "second/common.c", r'''
extern int inc(int);
static int shift=9;
static const char label[]="second";
int values[4]={12,13,17,21};
int extra;
__thread int per=8, lazy;
static __thread int step=2;
int after __attribute__((aligned(16),section("__DATA,__shared")))=6;
int times(int n) __attribute__((section("__TEXT,__helpers")));
int times(int n){return n*2;}
int right(int n){return times(n)+inc(n)+shift+label[1]+step++;}
__attribute__((constructor)) static void setup(void){extra=after+3;}
''')
    weak = source(folder / "weak.c", r'''
__attribute__((weak)) int winner(int n){return 5+n;}
int value(void){return winner(27);}
''')
    strong = source(folder / "strong.c", r'''
int winner(int n){return 8*n;}
extern int other(int) __attribute__((alias("winner")));
''')
    plain = source(folder / "decls.c", "typedef int unused;\n")
    unit = source(folder / "check.c", r'''
#include <stdio.h>
int left(int), other(int), value(void);
extern int after;
extern __thread int per, lazy;
int missing(int n){return 7;}
int main(void){
    if (((unsigned long)&after&15) || per!=8 || lazy || value()!=216 || other(7)!=56) return 1;
    for (int n=0;n<257;++n) {
        int x=left(n);
        if (x!=15*n+286) { printf("%d %d\n",n,x); return 2; }
    }
    return 0;
}
''')
    parts = [left, plain, right, weak, strong]
    result = folder / "combined.o"
    for level in ("-O0", "-O1"):
        options = [level, "-g", "-r", "-o", result]
        stats = run(*CC, "--repeat", "2", "--batch-size", "1", "--stats", *options, *parts).stderr
        assert stats.count("partial link | 5 objects") == 1, stats
        data = result.read_bytes()
        run(*CC, *options, *parts)
        assert result.read_bytes() == data
        sections, local, public, imports = inspect_relocatable(data)
        assert sections[b"__DATA", b"__shared"][2] == 4
        assert (b"__TEXT", b"__helpers") in sections and (b"__DATA", b"__thread_vars") in sections
        assert local.count(b"_setup") == 2 and b"_missing" in imports and b"_left" in public
        run("xcrun", "dwarfdump", "--verify", result)
        syms = run("xcrun", "nm", "-m", result).stdout
        assert syms.count(" _winner\n") == 1 and "weak external _missing" in syms, syms
        assert any("private external" in s and " _left" in s for s in syms.splitlines())
        run(*CLANG, "-O2", unit, result, "-o", "plink")
        run("./plink")
        run(*CC, "-g", result, unit, "-o", "ptest")
        run("./ptest")
        verify = run("xcrun", "dwarfdump", "--verify", "ptest.dSYM").stdout
        assert "check.c" in verify and verify.count("common.c") == 2, verify
    # Relocatable links must preserve source order for multiple weak
    # definitions, and allow one strong definition in either position.
    alt = source(folder / "alternate.c", "__attribute__((weak)) int winner(int n){return n-7;}\n")
    host = source(folder / "weakcheck.c", """int value(void),winner(int);
int main(void){ return value()!=EXPECT || winner(27)!=EXPECT; }
""")
    for units, expected in (([weak, alt], 32), ([alt, weak], 20),
                            ([strong, weak, alt], 216), ([alt, strong, weak], 216)):
        run(*CC, "-r", *units, "-o", result)
        run(*CLANG, f"-DEXPECT={expected}", host, result, "-Wl,-dead_strip", "-o", "weakcheck")
        run("./weakcheck")
    # A later strong definition must replace a weak symbol even when
    # the same partial link includes an object with no attributes.
    plain_body = source(folder / "ordinary.c", "int ordinary(void){return 13;}\n")
    replacement = source(folder / "replacement.c", "int winner(int n){return n+42;}\n")
    for units in ([weak, plain_body], [plain_body, weak]):
        run(*CC, "-r", *units, "-o", result)
        for order in ((result, replacement), (replacement, result)):
            run(*CLANG, "-DEXPECT=69", host, *order, "-Wl,-dead_strip", "-o", "later")
            run("./later")
    # One non-weak import must prevail over an optional import.
    required = source(folder / "required.c", "int missing(int);int need(int i){return missing(i);}\n")
    for units in ([left, required], [required, left]):
        run(*CC, "-r", *units, "-o", result)
        syms = run("xcrun", "nm", "-m", result).stdout
        assert "external _missing" in syms and "weak external _missing" not in syms
    # No external names, no definitions, and no relocation records.
    private = source(folder / "private.c", "static int also_private=33;\n")
    for units in ([plain], [private, plain, private]):
        run(*CC, "-O0", "-r", *units, "-o", result)
        _, _, public, imports = inspect_relocatable(result.read_bytes())
        assert public == imports == []

    # Mixed and binary-only links delegate general object reading to ld.
    run(*CLANG, "-mmacosx-version-min=13.0", "-c", alt, "-o", "native.o")
    run(*CC, "-c", weak, "-o", "weak.o")
    for units in (["native.o", weak], ["native.o", "weak.o"]):
        msg = run(*CC, "-r", "-o", result, "--stats", *units).stderr
        assert "partial link |" not in msg
        run(*CLANG, "-DEXPECT=20", host, result, "-o", "mixed")
        run("./mixed")

    run(*CC, "-MMD", "-MF", "link.d", "-r", left, right, "-o", result)
    dep = Path("link.d").read_text()
    assert "combined.o:" in dep and "first/common.c" in dep and "second/common.c" in dep, dep
    saved = result.read_bytes()
    code = source(folder / "code.c", 'int fn(void) __attribute__((section("__TEXT,__both")));'
                  'int fn(void){return 2;}\n')
    data = source(folder / "data.c", 'const int n __attribute__((section("__TEXT,__both")))=4;\n')
    err = run(*CC, "-r", "-o", result, code, data, fails=True).stderr
    assert "incompatible section" in err and result.read_bytes() == saved, err
    another = source(folder / "another.c", "int winner(int i){return i;}\n")
    err = run(*CC, "-r", "-o", result, "--batch-size", "1", strong, weak, another, fails=True).stderr
    assert "duplicate symbol _winner" in err and "strong.o" in err and "another.o" in err, err
    assert result.read_bytes() == saved
    for extra in (["-c"], ["-E"], ["-M"], ["-dynamiclib"], ["-bundle"], ["-lfoo"],
                  ["-Wl,-no_fixup_chains"], ["--emit-archive", result]):
        run(*CC, "-r", *extra, left, fails=True)
    assert result.read_bytes() == saved
    print("ok   relocatable objects, sections, fixups, private symbols, weak resolution, TLS and DWARF")


def relocatable_matrix():
    # Equal-name runs can cross sorted block boundaries. Exercise 65
    # translation units with local duplicates, fan-in, fan-out, recursion,
    # and a public symbol resolved by the final file.
    rng = random.Random(719)
    ids = list(range(4097))
    rng.shuffle(ids)
    files = []
    for j in range(65):
        declarations = [f"int name_{n}={n};\n" for n in ids[j::65]]
        declarations.append(f"static int stride={j};\n")
        if j < 64:
            declarations.append(f"int fn{j+1}(int); extern int name_4096;\n")
            call = f"fn{j+1}(n+stride)+name_4096"
        else:
            declarations.append("int fn0(int);\n")
            call = "n<0 ? fn0(-n) : n+stride"
        declarations.append(f"int fn{j}(int n){{return {call};}}\n")
        files.append(source(f"link{j}.c", "".join(declarations)))
    caller = source("chain.c", """
int fn0(int), fn64(int);
extern int name_0, name_4096;
int main(void){
    return name_0 || name_4096!=4096 || fn0(0)!=264224 || fn64(-5)!=264229;
}
""")
    path = Path("chain.o")
    run(*CC, "-r", "--batch-size", "7", *files, "-o", path)
    data = path.read_bytes()
    _, _, public, imports = inspect_relocatable(data)
    assert len(public) == 4097+65 and not imports
    run(*CC, "-r", "--batch-size", "32", *files, "-o", path)
    assert path.read_bytes() == data
    run(*CLANG, caller, path, "-o", "chain")
    run("./chain")
    print("ok   65 inputs, 4,162 exports, recursive references and stable partial links across batches")
