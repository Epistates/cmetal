from pathlib import Path

from .harness import CC, CLANG, ROOT, run, source


def memory():
    example = ROOT / "examples/uppercase.c"
    run(*CC, example, "-o", "upper")
    assert run("./upper").stdout == "HELLO, METAL!\n"
    assert run("./upper", "aZ9!").stdout == "AZ9!\n"
    assert run("./upper", "x" * 127).stdout == "X" * 127 + "\n"
    assert "127 bytes" in run("./upper", "x" * 128, fails=True).stdout

    # Test both directions of the native ABI. The last parameter spills
    # from the temporary register set while evaluating the nested call.
    functions = source("memory.c", r"""
#define GREETING "A\0" "B\t\n"
int *select_item(int *, int);
int effect(void);
int ghost(const char *);
int wide(int *, char, int, char *, int *, int, char, int *);
void swap(int *a, int *b) {
    if (a == b) return;
    int old = *a;
    *a = *b;
    *b = old;
}
int *step(int items[], int n) { return n + items; }
char next_char(char c) { return c + 1; }
int change(int a[], char *s) {
    int *p = &a[1];
    int **pp = &p;
    **pp += 5;
    p[-1] = *p - 1;
    *select_item(a, 2) += effect();
    s[0] = next_char(s[0]);
    return wide(p, 255, 5, s, &a[0], -1, 128, select_item(a, 2));
}
int sum(const int *begin, const int *end) {
    int total = 0;
    for (const int *p = begin; p < end; ++p) total += *p;
    return total;
}
int local(int value) {
    int a[6] = {value, 4, 9,};
    int b[] = {2, 1, 3};
    swap(&a[1], &a[2]);
    int *p = a + sizeof a / sizeof a[0];
    p -= 2;
    p[1] = b[2];
    ++p[0];
    (*p)++;
    int x = 7;
    int *r = &x;
    *r *= 3;
    if (&*p != a + 4 || p - a != 4 || a - p != -4 || p <= a) return -1;
    if (!(r && p) || r == 0 || !x) return -2;
    if (sizeof(a - p) != 8 || a - p >= 0 || (a - p) / 2 != -2) return -3;
    if (-1 < sizeof a || (~sizeof(char) >> 63) != 1) return -4;
    if (!((sizeof(int) << 32) / 2) || (sizeof(int) << 32) % 3 != 1) return -5;
    if (*(a + sizeof(int)) != p[0] || (p + (a - p)) != a) return -6;
    int *q = b;
    if (*q++ != 2 || q != b + 1 || b[0] != 2) return -7;
    if ((*q)++ != 1 || *q != 2 || ++*q != 3) return -8;
    if (*--q != 2 || q != b) return -9;
    int index = 0;
    b[index++] += effect();
    if (index != 1 || b[0] != 15) return -10;
    if (sizeof *q++ != 4 || q != b) return -11;
    return sum(a, a + 6) + x + sizeof b;
}
int sized(int *p) {
    return sizeof *p + sizeof p + sizeof(char *) + sizeof(int) + sizeof(char)
         + sizeof GREETING + sizeof ghost("unused") + sizeof sizeof(*p);
}
const char *word(int index) {
    const char *table[] = {"", GREETING, "\101\x42\"\\{}/*//", "last"};
    return table[index];
}
int text(void) {
    char padded[10] = "abc";
    char exact[2] = "de";
    char signed_bytes[] = "\377\x80";
    char c = 255;
    char *p = &c;
    *p += 2;
    return padded[8] + exact[1] + signed_bytes[0] + signed_bytes[1] + c;
}
""")
    harness = source("memory_check.c", r"""
#include <stdio.h>
#include <string.h>
void swap(int *, int *);
int *step(int *, int);
char next_char(char);
int change(int *, char *);
int local(int);
int sized(int *);
const char *word(int);
int text(void);
static int selections;
int *select_item(int *p, int i) { ++selections; return &p[i]; }
int effect(void) { return 13; }
int wide(int *p, char c, int k, char *s, int *q, int j, char d, int *r) {
    return *p + c + k + *s + *q + j + d + *r;
}
int main(void) {
    int a[3] = {1, 3, 4};
    char s[] = "abc";
    int result = change(a, s);
    if (selections != 2 || a[0] != 7 || a[1] != 8 || a[2] != 17 || *s != 'b') return 1;
    if (step(a, 1) != &a[1] || next_char(-8) != -7) return 2;
    swap(a, a + 1);
    if (a[0] != 8 || a[1] != 7) return 3;
    if (memcmp(word(1), "A\0B\t\n", 6) || *word(0) || strcmp(word(3), "last")) return 4;
    if (strcmp(word(2), "AB\"\\{}/*//")) return 5;
    if (local(11) != 62) return 6;
    printf("%d %d %d %d\n", result, local(11), sized(NULL), text());
    return 0;
}
""")
    run(*CC, "-c", functions, "-o", "memory.o")
    relocs = run("otool", "-rv", "memory.o").stdout
    assert relocs.count("PAGE21") == relocs.count("PAGOF12") == 7, relocs
    symbols = run("nm", "-nm", "memory.o").stdout
    assert "(__TEXT,__const)" in symbols and "_ghost" not in symbols, symbols
    run(*CLANG, harness, "memory.o", "-o", "mixed")
    run(*CLANG, harness, functions, "-o", "native")
    assert run("./mixed").stdout == run("./native").stdout

    # Cross chunk and page boundaries, mix local literal symbols with
    # functions from another object, and verify deterministic padding.
    long_text = "z" * 4101
    left = source("strings.c", 'const char *big(){return "' + long_text + '";}\n'
                  'const char *tail(){return "last";}\n')
    right = source("print.c", 'const char *big();const char *tail();int puts(const char *);\n'
                   'int main(){puts("first");puts(big());puts(tail());return 0;}')
    run(*CC, "-c", left, right)
    original = [p.with_suffix(".o").read_bytes() for p in (left, right)]
    run(*CC, "-c", "--repeat", "2", right, left)
    assert original == [p.with_suffix(".o").read_bytes() for p in (left, right)]
    run(*CLANG, "strings.o", "print.o", "-o", "print")
    assert run("./print").stdout == "first\n" + long_text + "\nlast\n"
    print("ok   typed Clang ABI, pointer writes, arrays, sizeof and Mach-O string relocations")


def void_pointers():
    source("views.h", r"""
#include <stddef.h>
typedef void Any;
typedef const Any View;
typedef struct { void *data; View *source; } Buffer;
extern int values[3];
extern Buffer saved;
void *exchange(void **slot, void *next);
const void *choose(int flag, const int *a, void *b);
int *lookup(void *slots[], size_t index);
int verify(void);
""")
    provider = source("views.c", r"""
#include <string.h>
#include "views.h"
#include <stdlib.h>
Buffer saved = {&values[1], values};
static void *table[] = {values, values + 1, NULL};
enum { WIDTH = sizeof(const void *), N = sizeof(void **) };
Any *exchange(Any **slot, Any *next) {
    void *old = *slot;
    *slot = next;
    return old;
}
View *choose(int flag, const int *a, void *b) { return flag ? a : b; }
int *lookup(void **slots, size_t index) { return slots[index]; }
int verify(void) {
    static void *base = &values[0], **first = table;
    const volatile void *other = &values[2];
    if (base >= other || !(base < other) || !(other > base) || other <= base) return 30;
    if (WIDTH != 8 || N != 8 || sizeof table != 24 || sizeof(Buffer) != 16) return 1;
    void **cursor = first;
    int *p = *cursor++;
    ptrdiff_t distance = cursor - first;
    if (distance != 1 || p != base || *cursor != p + 1 || *++cursor != NULL) return 2;
    void *a = &p, **b = &a;
    int **pp = *b;
    if (a != pp || *pp != p || *p != 11 || !(_Bool)a) return 3;
    const int *read = p;
    void *slot = &read;
    const int **back = slot ? &read : slot;
    if (*back != p || slot != back) return 4;
    int *const locked = p;
    const void *addr = &locked;
    int *const *locked_slot = addr;
    if (*locked_slot != p || addr != &locked) return 5;
    // The conditional has type const void * in either order.
    const unsigned char *bytes = a ? read : base;
    const unsigned char *again = !a ? base : read;
    if (bytes != again || base != bytes) return 6;
    Buffer *copy = malloc(sizeof *copy);
    if (!copy) return 7;
    Buffer *result = memcpy(copy, &saved, sizeof *copy);
    const int *start = result->source;
    int *second = result->data;
    int ok = copy == result && start == values && second == start + 1 && *second == 22;
    free(copy);
    return ok ? 0 : 8;
}
""")
    caller = source("use_views.c", r"""
#include <stdlib.h>
#include <string.h>
#include "views.h"
int values[] = {11, 22, 33};
int main(void) {
    int status = verify();
    if (status) return status;
    void *slots[] = {NULL, values};
    if (exchange(&slots[0], saved.data) || lookup(slots, 0) != values + 1) return 9;
    const int *a = choose(0, values, slots[0]), *b = choose(1, values, slots[0]);
    if (*a != 22 || b != saved.source || b != values) return 10;
    int *old = exchange(slots + 1, NULL);
    if (old != values || slots[1] != NULL || 0 != slots[1]) return 11;
    char *text = calloc(5, sizeof *text);
    if (!text) return 12;
    memcpy(text, "abcd", 4);
    size_t length = strlen(text);
    char *longer = realloc(text, length + 2);
    if (!longer) { free(text); return 13; }
    char *moved = memmove(longer + 1, longer, length + 1);
    char *filled = memset(longer, '!', 1);
    int ok = moved == longer + 1 && filled == longer && length == 4 && !memcmp(longer, "!abcd", 6);
    free(longer);
    free(NULL);
    return ok ? 0 : 14;
}
""")
    run(*CC, "--repeat", "2", "-c", provider, caller)
    for a in ("views.o", provider):
        for b in ("use_views.o", caller):
            run(*CLANG, "-O2", a, b, "-o", "views")
            run("./views")
    print("ok   void * conversions, const, pointer tables, relocations and libSystem calls with Clang")


def pointer_casts():
    example = ROOT / "examples/bytes.c"
    run(*CC, example, "-o", "show_bytes")
    assert run("./show_bytes").stdout == "78 56 34 12\n"
    source("casts.h", r"""
typedef unsigned char Byte;
typedef struct Row { unsigned x, y, z; } Row;
typedef void *Address;
extern unsigned words[4];
extern Row rows[3];
extern const Byte *byte, *last;
extern const unsigned *middle, *back, *chosen, *nothing;
extern Row *row;
extern const Byte *text;
unsigned change(const unsigned *p);
int casts(void);
""")
    provider = source("casts.c", r"""
#include "casts.h"
extern int absent;
const Byte *byte = (const Byte *)&words[1] + 1;
const Byte *last = (const Byte *)&words[2] + sizeof(unsigned) - 1;
const unsigned *middle = (const unsigned *)(void *)words + 2;
const unsigned *back = (unsigned *)(Address)(words + 4) - 3;
const unsigned *chosen = (1 ? words : (void *)0) + 3;
const unsigned *nothing = 1 ? (void *)0 : (const unsigned *)&absent;
Row *row = 1 + (Row *)(void *)rows;
const Byte *text = (const Byte *)(Address)"zero" " one" + 5;
enum { ROW_BYTES = sizeof *(Row *)0, PTR_BYTES = sizeof((void *)0) };
static int sizes[] = {sizeof **(unsigned **)0, sizeof *(const Row *)0};
static _Bool flags[] = {(_Bool)(void *)0, !(unsigned *)0, (Byte *)&absent, (void *)0 == 0};
unsigned change(const unsigned *p) {
    // The caller supplies a writable object through a read-only view.
    return ++*(unsigned *)p;
}
static int calls;
static Address next(void) { ++calls; return words; }
int casts(void) {
    static const unsigned *local = (const unsigned *)(void *)&words[2] + -1;
    static const Byte *edge = (const Byte *)(0 ? (void *)0 : &words[2]) + 4;
    if (local != words + 1 || edge != last + 1 || PTR_BYTES != 8 || ROW_BYTES != 12) return 1;
    if (sizes[0] != 4 || sizes[1] != 12 || flags[0] || !flags[1] || !flags[2] || !flags[3]) return 2;
    unsigned *p = (unsigned *)next();
    if (calls != 1 || p != words || sizeof *(unsigned *)next() != 4 || calls != 1) return 3;
    unsigned **pp = (unsigned **)(void *)&p;
    if (*(p ? *pp : (void *)0) != words[0] || **(p ? pp : (void *)0) != *p) return 4;
    if ((0 ? (Address)0U : p)[1] != words[1] || *(1 ? p : (void *)(2 - 2)) != *p) return 5;
    if ((void *)0 != 0 || 0 != (void *)0 || (int *)0 || (const void *)0) return 6;
    // A 32-bit zero can have stale high bits before conversion to a pointer.
    if ((void *)(unsigned)(1ULL << 32) || (Byte *)(int)4294967296UL) return 7;
    if (sizeof((unsigned *)words) != 8 || ((Row *)(Address)rows + 2)->z != 33) return 8;
    if (((const Byte *)&words[1])[1] != *byte || (Byte *)(p + 2) + 3 != last) return 9;
    unsigned *cursor = words;
    if (((const Byte *)cursor++)[0] != 4 || cursor != words + 1) return 10;
    // Deferred zero checks share temporary space with the switch labels.
    switch (calls + ((void *)(sizeof(int) - 4) != 0)) {
        case 0: return 15;
        case 1: {
            void *list[] = {(void *)(8-8), (void *)(0U << 3)}, *end = (void *)(1 ? 0 : 42);
            if (list[0] || list[1] || end) return 16;
            break;
        }
        default: return 17;
    }
    return 0;
}
""")
    caller = source("use_casts.c", r"""
#include "casts.h"
unsigned words[] = {0x01020304, 0x55667788, 0xaabbccdd, 0x11223344};
Row rows[] = {{11, 12, 13}, {21, 22, 23}, {31, 32, 33}};
int main(void) {
    if (*byte != 0x77 || *last != 0xaa || middle != words + 2 || back != words + 1) return 11;
    if (row != rows + 1 || row->y != 22 || chosen != words + 3 || nothing) return 12;
    if (text[0] != 'o' || text[1] != 'n' || text[2] != 'e' || text[3]) return 13;
    int result = casts();
    if (result) return result;
    if (change(&words[3]) != 0x11223345 || *chosen != 0x11223345) return 14;
    return 0;
}
""")
    run(*CC, "--repeat", "2", "-c", provider, caller)
    assert "_absent" not in run("nm", "casts.o").stdout
    for a in ("casts.o", provider):
        for b in ("use_casts.o", caller):
            run(*CLANG, "-O2", a, b, "-o", "casts")
            run("./casts")
    print("ok   pointer casts, null constants, byte offsets, struct strides and mixed Clang objects")


def pointer_cast_addends():
    # With only imports and one initialized array, its section contains
    # exactly the in-place addends of the unsigned arm64 relocations.
    code = "struct Triple { int a,b,c; };\n"
    entries = []
    for i, (kind, stride) in enumerate((("unsigned short", 2), ("unsigned", 4),
                                        ("long", 8), ("struct Triple", 12))):
        code += f"extern {kind} src{i}[8];\n"
        for n in range(8):
            for offset in range(stride):
                entries.append(f"(const unsigned char *)(({kind} *)(void *)src{i} + {n}) + {offset}")
            entries.append(f"(const unsigned char *)(({kind} *)(void *)(src{i} + 8) - {8 - n})")
    unit = source("addends.c", code + "const unsigned char *table[]={\n" + ",\n".join(entries) + "};")
    sections = []
    for compiler, obj in ((CC, "addends.o"), (CLANG, "clang_addends.o")):
        run(*compiler, "-c", unit, "-o", obj)
        data = run("otool", "-s", "__DATA", "__data", obj).stdout
        words = [word for line in data.splitlines()[2:] for word in line.split()[1:]]
        assert sum(map(len, words)) == 16 * len(entries)
        sections.append(words)
    assert sections[0] == sections[1]
    print(f"ok   {len(entries)} pointer cast relocation addends match Clang")


def pointer_cast_boundaries():
    # Reach every tag ID, including the bits once used for operator flags.
    # Each cast must preserve the relocation target and the struct stride.
    code = ""
    plain = ""
    for n in range(128):
        tag = f"struct S{n}"
        decl = f"{tag} {{int v[3];}}; {tag} data{n}[3]; {tag} *next{n}="
        code += decl
        code += " " * ((n - len(code)) % 128)
        code += f"({tag} *)(void *)data{n}+1;\n"
        plain += decl + f"&data{n}[1];\n"
        signature = f"const {tag} *view{n}({tag} *p){{return "
        code += signature + f"(const {tag} *)(void *)p;}}\n"
        plain += signature + "p;}\n"
    run(*CC, "-c", source("explicit.c", code), source("direct.c", plain))
    assert Path("explicit.o").read_bytes() == Path("direct.o").read_bytes()
    print("ok   pointer casts at all 128 chunk offsets and tag IDs match direct object bytes")


def void_boundaries():
    # Replacing a typed intermediate with a void pointer must preserve the
    # machine code. Split the declarators across every lexical chunk offset.
    code = ""
    for n in range(128):
        code += f"const int *view{n}(const int *p){{const "
        code += " " * ((n - len(code)) % 128)
        code += "void *v=p, *const w=v;return w;}\n"
    generic = source("generic.c", code)
    typed = source("typed.c", code.replace("void", "int"))
    run(*CC, "-c", generic, typed)
    assert Path("generic.o").read_bytes() == Path("typed.o").read_bytes()
    print("ok   void * conversions at all 128 chunk offsets match typed pointer object bytes")


def integer_headers():
    includes = """#include <limits.h>
#include <stdint.h>
#include <stdint.h>
#include "limits.h"
"""
    aliases = {}
    values = {}
    for bits, signed in ((8, "signed char"), (16, "short"), (32, "int"), (64, "long long")):
        unsigned = "unsigned char" if bits == 8 else "unsigned " + signed
        for prefix in ("", "_fast", "_least"):
            aliases[f"int{prefix}{bits}_t"] = signed
            aliases[f"uint{prefix}{bits}_t"] = unsigned
            stem = f"INT{prefix.upper()}{bits}"
            values[stem + "_MIN"] = values[stem + "_MAX"] = "int" if bits < 32 else signed
            values["U" + stem + "_MAX"] = "int" if bits < 32 else unsigned
        values[f"INT{bits}_C({2**(bits-1)-1})"] = "int" if bits < 32 else signed
        values[f"UINT{bits}_C({2**bits-1})"] = "int" if bits < 32 else unsigned
    for suffix in ("ptr", "max"):
        aliases[f"int{suffix}_t"] = "long"
        aliases[f"uint{suffix}_t"] = "unsigned long"
    values["INTMAX_C(9223372036854775807)"] = "long"
    values["UINTMAX_C(18446744073709551615)"] = "unsigned long"
    values["CHAR_BIT"] = values["MB_LEN_MAX"] = "int"
    for stem in ("CHAR", "SCHAR", "SHRT", "INT", "SIG_ATOMIC", "WCHAR", "WINT"):
        values[stem + "_MIN"] = values[stem + "_MAX"] = "int"
    for stem in ("LONG", "LLONG", "INTPTR", "INTMAX", "PTRDIFF"):
        values[stem + "_MIN"] = values[stem + "_MAX"] = "long long" if stem == "LLONG" else "long"
    values.update(UCHAR_MAX="int", USHRT_MAX="int", UINT_MAX="unsigned int", ULONG_MAX="unsigned long",
                  ULLONG_MAX="unsigned long long", UINTPTR_MAX="unsigned long", UINTMAX_MAX="unsigned long",
                  SIZE_MAX="unsigned long")
    # Type checks distinguish long from long long even at the same width.
    # Have Clang check the SDK and CMetal's expanded headers independently.
    types = {**aliases, **values}
    probes = source("types.c", includes + "".join(
        f"_Static_assert(__builtin_types_compatible_p(__typeof__({expr}), {t}), \"{expr}\");\n"
        for expr, t in types.items()))
    run(*CC, "-E", probes, "-o", "types_expanded.c")
    run(*CC, "-c", probes, "-o", "types.o")
    run(*CLANG, "-std=c11", "-fsyntax-only", probes, "types_expanded.c")

    # Compile all declarations and initializers with CMetal. The harness
    # uses the SDK's constants, including the full unsigned 64-bit range.
    checks = "".join(f"extern {name} *type{i}; extern {t} *type{i};\n"
                     for i, (name, t) in enumerate(aliases.items()))
    entries = ",\n".join(values)
    unit = source("limits.c", includes + checks + r"""
#if CHAR_BIT != 8 || INT8_MIN != -128 || INT32_MAX != INT_MAX || INT64_MIN != LLONG_MIN
#error signed
#endif
#if UINT64_C(18446744073709551615) != UINTMAX_MAX || UINT32_C(0xffffffff) + 1 != 0x100000000LL
#error unsigned
#endif
uint64_t all_bits(void) { return UINT64_C(0xffffffffffffffff); }
uint32_t wrap(void) { return UINT32_C(4294967295) + 1; }
uintmax_t actual[] = {
""" + entries + "\n};\n")
    harness = source("limits_main.c", includes + r"""
extern uintmax_t actual[];
uint64_t all_bits(void);
uint32_t wrap(void);
static uintmax_t expected[] = {
""" + entries + r"""
};
int main(void) {
    if (all_bits() != UINT64_MAX || wrap()) return 1;
    for (int i=0; i<sizeof expected / sizeof expected[0]; ++i)
        if (actual[i] != expected[i]) return 2+i;
    return 0;
}
""")
    run(*CC, "-c", unit, harness)
    for src in (harness, "limits_main.o"):
        run(*CLANG, "limits.o", src, "-o", "test_limits")
        run("./test_limits")
    Path("custom_numbers").mkdir()
    source("custom_numbers/stdint.h", "typedef short MyType;\n")
    source("custom_numbers/limits.h", "#define CUSTOM 17\n")
    override = source("custom_numbers.c", includes + "MyType n = CUSTOM;\n")
    expanded = run(*CC, "-Icustom_numbers", "-E", override).stdout
    assert "uint64_t" not in expanded and "MyType n = 17" in expanded, expanded
    print(f"ok   {len(aliases)} integer aliases and {len(values)} limits and constants match Apple Clang")


def memory_headers():
    example = ROOT / "examples/sort.c"
    run(*CC, example, "-o", "sort_words")
    for words in ([], ["one"], ["pear", "plum", "apple", "apple"], ["z", "", "hello world", "A"]):
        assert run("./sort_words", *words).stdout.splitlines() == sorted(words)
    unit = source("inc.c", '#include <string.h>\n#include <stdlib.h>\n#include "stddef.h"\n'
                  '#include "string.h"\n#include <stdlib.h>\nvoid *p = NULL;\n')
    expanded = run(*CC, "-E", unit).stdout
    assert expanded.split()[-2:] == ["0L", ";"]
    for declaration in ("typedef unsigned long size_t;", "void *malloc(", "void *memcpy("):
        assert expanded.count(declaration) == 1
    Path("custom_memory").mkdir()
    override = source("custom_memory/stddef.h", "#pragma once\ntypedef unsigned long size_t;\n#define NULL 0\n")
    assert run(*CC, "-E", "-Icustom_memory", unit).stdout.split()[-2:] == ["0", ";"]
    assert "overwrite input" in run(*CC, "-E", "-Icustom_memory", unit, "-o", override, fails=True).stderr
    print("ok   sort example, memory header guards, nested include precedence and input protection")


def storage():
    example = ROOT / "examples/tally"
    run(*CC, example / "main.c", example / "tally.c", "-o", "tally")
    assert run("./tally", "Metal 3!").stdout == "5 letters\n1 digits\n2 other bytes\n8 total\n"
    assert run("./tally", "").stdout == "0 letters\n0 digits\n0 other bytes\n0 total\n"
    assert run("./tally", "a" * 101 + "9" * 20).stdout == "101 letters\n20 digits\n0 other bytes\n121 total\n"

    # A data-only object owns each kind of storage, including references
    # into another section and one provider implemented by the Clang harness.
    data = source("data.c", r"""
extern int shared;
int shared;
int shared = (3 + 4) * 2 - 5;
int shared;
int samples[5] = {3, -7, 0x20,};
const int weights[] = {1 << 2, sizeof(int), 1 || (1 / 0)};
char label[12] = "a\0" "bc";
const char fixed[3] = "xyz";
const char *names[] = {"one", "two", "three" + 2, 0};
int *refs[] = {samples + 1, &shared, 0};
extern int provider;
int *foreign = &provider;
char byte = -1;
""")
    zeros = source("zeros.c", "int reservoir[1048576];\nint untouched = 0;\n")
    use = source("use.c", r"""
extern int missing_but_unused;
extern int shared;
extern int samples[];
extern int provider;
extern char label[];
extern char byte;
extern const int weights[3];
extern const char *names[];
extern int *refs[];
extern int reservoir[];
int *middle = &samples[2];
static int hidden = 100;
int *get_shared(void) { return &shared; }
int bump(void) {
    static int n = -3;
    static int *alias = &n;
    { static int n = 2; *alias += n++; }
    ++hidden;
    ++shared;
    *refs[0] -= 2;
    label[2]++;
    ++byte;
    ++provider;
    reservoir[1048575] += weights[2];
    return n + hidden;
}
int scoped(void) { static int n; return ++n; }
int shadow(int shared) { return ++shared; }
const char *choice(int i) { return names[i]; }
""")
    extra = source("extra.c", "static int hidden=17; int other(){return ++hidden;}")
    harness = source("check_globals.c", r"""
#include <string.h>
int provider = 30;
extern int shared, samples[], *middle, *foreign, *refs[], reservoir[], untouched;
extern const int weights[];
extern char label[], byte;
extern const char fixed[];
int bump(void), scoped(void), other(void), shadow(int);
int *get_shared(void);
const char *choice(int);
int main(void) {
    if (shared != 9 || get_shared() != &shared || middle != samples + 2) return 1;
    if (*middle != 32 || foreign != &provider || refs[1] != &shared || refs[2]) return 2;
    if (memcmp(fixed,"xyz",3) || memcmp(label,"a\0bc",5) || label[11]) return 3;
    if (strcmp(choice(0),"one") || strcmp(choice(1),"two") || strcmp(choice(2),"ree") || choice(3)) return 4;
    if (untouched || reservoir[1048575] || samples[4] || byte != -1) return 5;
    if (weights[0] != 4 || weights[1] != 4 || weights[2] != 1) return 6;
    if (bump() != 100 || scoped() != 1 || other() != 18 || bump() != 104 || scoped() != 2) return 7;
    if (shadow(30) != 31 || shared != 11 || samples[1] != -11 || byte != 1) return 8;
    if (provider != 32 || label[2] != 'd' || reservoir[1048575] != 2) return 9;
    return 0;
}
""")
    files = [data, zeros, use, extra]
    run(*CC, "-c", "--repeat", "2", *files)
    objects = [p.with_suffix(".o") for p in files]
    original = [o.read_bytes() for o in objects]
    assert len(original[1]) < 4096
    run(*CC, "-c", "--batch-size", "1", *reversed(files))
    assert original == [o.read_bytes() for o in objects]
    names = run("nm", "-nm", *objects).stdout
    for expected in ("(__DATA,__bss)", "(__DATA,__data)", "(__TEXT,__const)", "non-external _hidden"):
        assert expected in names, names
    assert "missing_but_unused" not in names
    relocs = run("otool", "-rv", *objects).stdout
    assert "GOTLDP" in relocs and "UNSIGND" in relocs and "PAGE21" in relocs, relocs
    # Swap the compiler of the data provider and its consumer independently.
    for providers in [objects, [data, zeros, *objects[2:]], [*objects[:2], use, extra], files]:
        run(*CLANG, "-fno-common", harness, *providers, "-o", "globals")
        run("./globals")
    # A block static belongs to the chunk containing its keyword. Place
    # that keyword at every possible byte offset, including a chunk start.
    aligned = "int same=999;\n"
    checks = []
    for n in range(128):
        aligned += f"int slot{n}(){{char buf[7];"
        aligned += " " * ((n - len(aligned)) % 128)
        aligned += f"static int same={n};static int *p=&same;static int bytes=sizeof buf;"
        aligned += "return (*p)++ + bytes;}\n"
        checks.append(f"if(slot{n}()!={n+7} || slot{n}()!={n+8})return 1;")
    aligned += "int main(){" + "".join(checks) + "return same!=999;}"
    run(*CC, source("static_align.c", aligned), "-o", "static_align")
    run("./static_align")
    print("ok   static lifetime, shared data, zero fill, pointer relocations and mixed Clang objects")
