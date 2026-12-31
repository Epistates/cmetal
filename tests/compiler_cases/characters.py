import random
import subprocess
from pathlib import Path
from itertools import permutations

from .harness import CC, CLANG, ROOT, run, source


def universal_characters():
    rng = random.Random(789)
    values = [0x24, 0x40, 0x60, 0xa0, 0xff, 0x7ff, 0x800, 0x20ac, 0xd7ff, 0xe000,
              0xffff, 0x10000, 0x1f34e, 0x10ffff]
    values += [cp for cp in (rng.randrange(0xa0, 0x110000) for _ in range(2000))
               if cp < 0xd800 or cp > 0xdfff]
    escapes = "".join(f"\\u{cp:04x}" if cp <= 0xffff else f"\\U{cp:08X}" for cp in values)
    encoded = "".join(map(chr, values)).encode()
    test = source("ucn.c", r'''#include <stdio.h>
#define TEXT "''' + escapes + r'''"
#if '\u0024' != '$' || '\U00000040' != '@'
#error bad single byte
#endif
static const char bytes[]=TEXT "\0Z";
const char *ptr=TEXT;
struct P { char x[sizeof("\u20ac")]; };
static char one[3]="\u20ac";
int main(void) {
    char local[] = "\U0001F34e" "\u00A0A" "\0" "\\u00ff" "\377";
    if (sizeof(struct P)!=4 || sizeof "\U0010FFFF"!=5 || '\u0060'!=96) return 1;
    if (sizeof bytes != sizeof(TEXT)+2) return 2;
    fwrite(bytes,1,sizeof bytes,stdout);
    fwrite(ptr,1,sizeof(TEXT),stdout);
    fwrite(one,1,sizeof one,stdout);
    fwrite(local,1,sizeof local,stdout);
    return 0;
}
''')
    expected = (encoded + b"\0Z\0" + encoded + b"\0" + "€🍎\u00a0A".encode() +
                b"\0\\u00ff\xff\0")
    for compiler in (CLANG, [*CC, "-O0"], CC):
        run(*compiler, test, "-o", "ucn")
        assert subprocess.check_output(["./ucn"]) == expected
    print(f"ok   {len(values)} universal character names, signed bytes and UTF-8 object contents match Clang")


def wide_characters():
    fixture = ROOT / "tests/wide.c"
    for compiler in (CLANG, [*CC, "-O0", "-funsigned-char"], CC):
        run(*compiler, fixture, "-o", "wide")
        assert run("./wide").stdout == "e9 6c e8 76 65 20 1f600 5c04 e9 1f680 ffffffff 0 "

    # The 32-bit unit stream is checked against an independent scalar
    # list, including raw multibyte source, UCNs and embedded zeros.
    rng = random.Random(32206)
    values = [0xa0, 0x7ff, 0x800, 0x20ac, 0xd7ff, 0xe000, 0xffff, 0x10000, 0x10ffff]
    values += [v for v in (rng.randrange(0xa0, 0x110000) for _ in range(2048))
               if not 0xd800 <= v <= 0xdfff]
    raw = "".join(chr(v) for v in values)
    escaped = "".join(f"\\U{v:08x}" for v in values)
    text = source("wide-stream.c", f'''#include <stdio.h>
static const int a[]=L"{raw}" "\\0!" ;
static const int *p="{escaped}" L"\\0!";
int main(void) {{
    int b[]={{ "{raw}" L"\\0!" }};
    fwrite(a,1,sizeof a,stdout);
    fwrite(p,1,sizeof a,stdout);
    fwrite(b,1,sizeof b,stdout);
    return 0;
}}
''')
    expected = b"".join(v.to_bytes(4, "little") for v in values + [0, 33, 0])
    for compiler in (CLANG, CC):
        run(*compiler, text, "-o", "wide-stream")
        assert subprocess.check_output(["./wide-stream"]) == expected * 3

    # Split before and inside the prefix, quotes, multibyte sequences,
    # escapes and terminator. Preserve array sizes through concatenation.
    units = []
    for j in range(128):
        prefix = f'const int *s{j}="x" '
        units.append(prefix + " " * ((j - len(prefix)) % 128) + 'L"雪😀" "\\x100";' +
                     f"int c{j}(void){{return L'🍎' + s{j}[1];}}")
    files = [source(f"wide{j}.c", unit) for j, unit in enumerate(units)]
    run(*CC, "--repeat", "2", "-c", *files)
    checks = [f"extern const int *s{j}; int c{j}(void);" for j in range(128)]
    checks.append("int main(void){")
    for j in range(128):
        checks.append(f"if ((unsigned long)s{j}%4 || s{j}[0]!='x'|| s{j}[2]!=128512 ||"
                      f"s{j}[3]!=256 || s{j}[4] || c{j}()!=0x1f34e + 0x96ea) return 1;")
    caller = source("wide-check.c", "\n".join(checks) + "return 0;}")
    run(*CLANG, caller, *(p.with_suffix(".o") for p in files), "-o", "wide-edges")
    run("./wide-edges")

    errors = [b"int c=L'';", b"int c=L'xy';", br"int c=L'\uD800';", br"int c=L'\U00110000';",
              br"int c=L'\x100000000';", br'int *s=L"\x";', br'int *s=L"\x100000000";',
              b'int *s=L"\xc0\x80";', b'int *s=L"\xe0\x80\x80";', b'int *s=L"\xed\xa0\x80";',
              b'int *s=L"\xf4\x90\x80\x80";', b'int *s=L"\xe2";', b'int *s="\xff" L"";',
              b'char bad[]=L"x";', b'int bad[]="s";', b'unsigned bad[]=L"s";',
              b'int *p=L"abc"+5;', b'int small[2]=L"abc";', b'int x(void){__asm__(L"nop");return 0;}']
    for code in errors:
        Path("bad-wide.c").write_bytes(code)
        assert "error:" in run(*CC, "-c", "bad-wide.c", fails=True).stderr
    print(f"ok   {len(values)} wide scalars, 128 chunk offsets, {len(errors)} diagnostics and Darwin wide APIs")


def unicode_literals():
    fixture = ROOT / "tests/unicode.c"
    for cc in (CLANG + ["-std=c11"], CC + ["-O0", "-std=c11"],
               CC + ["-O1", "-std=gnu17", "-funsigned-char"]):
        run(*cc, fixture, "-o", "unicode")
        run("./unicode")

    # In C99 all three spellings can still be macro names adjacent
    # to an ordinary literal. Change modes within a resident worker.
    modes = source("mode.c", r'''#define u "x"
#define U "y"
#define u8 "z"
#if __STDC_VERSION__ < 201112L
_Static_assert(sizeof(u"a") == 3 && sizeof(U"a") == 3 && sizeof(u8"a") == 3, "plain");
#else
_Static_assert(sizeof(u"a") == 4 && sizeof(U"a") == 8 && sizeof(u8"a") == 2, "prefixed");
#endif
long version = __STDC_VERSION__;
''')
    for mode, version in [("c11", 201112), ("gnu99", 199901), ("c17", 201710), ("gnu11", 201112),
                          ("c18", 201710), ("gnu18", 201710), ("c99", 199901), ("c23", 202311),
                          ("gnu23", 202311), ("gnu2x", 202311), ("c2x", 202311)]:
        flags = ["-std=gnu17", "-std=" + mode]
        run(*CC, *flags, "-c", modes)
        assert str(version) + "L" in run(*CC, *flags, "-E", modes).stdout
    run(*CC, "-c", modes)
    run(*CC, "-std=gnu11", "-c", source("gnu-mode.c", "int g(){return ({int x=u'A';x;});}"))
    run(*CC, "-std=gnu11", "-std=c17", "-c", "gnu-mode.c", fails=True)

    # Generate code units independently. Test raw vs escaped text,
    # numeric escapes, zeroes, concatenation in either direction,
    # bounded arrays, an address constant and stack initialization.
    rng = random.Random(271828)
    values = [0xa0, 0x7ff, 0x800, 0x20ac, 0xd7ff, 0xe000, 0xffff, 0x10000, 0x10ffff]
    values += [v for v in (rng.randrange(0xa0, 0x110000) for _ in range(2048))
               if not 0xd800 <= v <= 0xdfff]
    raw = "".join(chr(v) for v in values)
    escaped = "".join(f"\\U{v:08x}" for v in values)
    streams = [("u8", "char", "utf-8"), ("u", "unsigned short", "utf-16-le"),
               ("U", "unsigned", "utf-32-le")]
    for prefix, typ, encoding in streams:
        text = source("utf-stream.c", f'''#include <stdio.h>
static const {typ} a[]={prefix}"{raw}" "\\0!" ;
static const {typ} *p="{escaped}" {prefix}"\\0!";
int main(void) {{
    {typ} b[]={{ "{raw}" {prefix}"\\0!" }};
    fwrite(a,1,sizeof a,stdout);
    fwrite(p,1,sizeof a,stdout);
    fwrite(b,1,sizeof b,stdout);
    return 0;
}}
''')
        expected = (raw + "\0!\0").encode(encoding)
        for compiler in (CLANG, CC):
            run(*compiler, "-std=c11", text, "-o", "utf-stream")
            assert subprocess.check_output(["./utf-stream"]) == expected * 3

    # Place all five kinds of prefix at each possible byte in a chunk.
    # Pad one file across 16 KiB blocks to exercise the composed scan.
    files = []
    for j in range(128):
        text = " " * (262144 - 128 if j == 127 else 0)
        def at(start, literal):
            return start + " " * ((j - len(start.encode())) % 128) + literal
        text = at(text + f'const char *x{j} = ', 'u8"雪🌊";\n')
        text = at(text + f'const unsigned short *y{j} = "A" ', 'u"雪🌊";\n')
        text = at(text + f'const unsigned *z{j} = ', 'U"雪🌊";\n')
        text = at(text + f'int f{j}(void) {{ return ', "u'雪' + ")
        text = at(text, "U'🌊'; }\n")
        files.append(source(f"utf{j}.c", text))
    run(*CC, "-std=c17", "--repeat", "2", "-c", *files)
    checks = [f"extern const char *x{j}; extern const unsigned short *y{j}; "
              f"extern const unsigned *z{j}; int f{j}(void);" for j in range(128)]
    checks.append("int main(void){")
    for j in range(128):
        checks.append(f"if ((unsigned char)x{j}[6]!=138 || x{j}[7] || y{j}[1]!=0x96ea || "
                      f"y{j}[2]!=0xd83c || y{j}[3]!=0xdf0a || y{j}[4] || z{j}[1]!=0x1f30a || "
                      f"z{j}[2] || f{j}()!=0x96ea+0x1f30a) return 1;")
    caller = source("unicode-check.c", "\n".join(checks) + "return 0;}")
    run(*CLANG, caller, *(p.with_suffix(".o") for p in files), "-o", "unicode-edges")
    run("./unicode-edges")

    for a, b in permutations(("u8", "u", "U", "L"), 2):
        bad = source("utf-mixed.c", f'int x=sizeof({a}"1" "2" {b}"3");')
        error = run(*CC, "-std=c11", "-c", bad, fails=True)
        assert "incompatible string encoding prefixes" in error.stderr
    errors = [br"int c=u'\U00010000';", "int c=u'🌊';".encode(), br"int c=u'\x10000';",
              br"int c=U'\x100000000';", br"int c=u8'x';", br"int c=u'\udfff';",
              br'unsigned short a[]=u"\x10000";', br'unsigned a[]=U"\U00110000";',
              br'char a[]=u8"\x100";', b'unsigned short a[]=u"\xc0\x80";',
              b'unsigned a[]=U"\xed\xa0\x80";', b'char a[]=u8"\xf4\x90\x80\x80";',
              b'int a[]=U"x";', b'unsigned a[]=u"x";', b'char a[]=u"x";',
              b'unsigned short a[1]=u"ab";', b'unsigned short *p=u"x"+3;']
    for code in errors:
        Path("utf-bad.c").write_bytes(code)
        assert "error:" in run(*CC, "-std=c11", "-c", "utf-bad.c", fails=True).stderr
    print(f"ok   C11 and C17, {len(values)} Unicode scalars in three encodings, 128 chunk offsets and 12 prefix conflicts")
