import random
from pathlib import Path

from .harness import CC, CLANG, run, source


def typedefs():
    source("aliases.h", r"""
#pragma once
#define COUNT_TYPE int
typedef COUNT_TYPE Count, *Ref;
typedef Count Score;
typedef Count Count;
typedef const Count *ReadRef;
typedef Ref Handle, *Slot;
typedef char Label[8];
typedef int Triple[3];
typedef void Done;
typedef struct Node Node, *Link;
struct Node { Label name; Link next; Score Count; };
typedef struct Range { Ref first, last; } Range, *RangePtr;
typedef struct { Count total; Label tag; } Report;
extern Node rows[2];
extern Triple weights;
extern const Label banner;
extern Ref selected;
Count sum(Triple);
Score visit(Link, Count);
Report report(Node, Range);
Done bump(Ref);
""")
    data = source("alias_data.c", r"""
#include "aliases.h"
#include "aliases.h"
Node rows[] = {{"first", &rows[1], 6}, {"second", 0, 11}};
Triple weights = {2, 3, 5};
const Label banner = "active";
Handle selected = &rows[1].Count;
Count sizes[] = {sizeof(Label), sizeof(Triple), sizeof(Node), sizeof(Link), sizeof(Report)};
""")
    code = source("alias_code.c", r"""
#include "aliases.h"
int sum(int *p) { return p[0]+p[1]+p[2]; }
int visit(struct Node *p, int Count) {
    if (!p) return Count;
    return visit(p->next, Count + p->Count);
}
void bump(int *p) { ++*p; }
Report report(struct Node input, struct Range range) {
    const Ref ptr = range.first;
    ReadRef read = range.last;
    Slot slot = &range.first;
    **slot += input.Count;
    bump(ptr);
    Report result = {*ptr + *read, "done"};
    return result;
}
Count scopes(Done) {
    typedef Label Name;
    typedef struct { Name id; Count score; } Local;
    static Local kept = {"item", 7};
    static Count bytes = sizeof(Name) + sizeof(Local);
    Count total = 0;
    for (Count Count = 0; Count < 3; ++Count) total += Count;
    if (total != 3 || sizeof(Count) != 4 || bytes != 20) return 1;
    {
        char Count = 3;
        static int width = sizeof(Count);
        if (sizeof(Count) != 1 || width != 1) return 2;
        { typedef Score Count; Count n = 9; if (sizeof(Count) != 4 || n != 9) return 3; }
        if (Count != 3) return 4;
    }
    {
        typedef char Count;
        typedef Count Byte;
        static Count seen = sizeof(Count);
        if (seen != 1 || sizeof(Byte) != 1) return 5;
    }
    Triple local = {kept.score, 2};
    Name text = "ok";
    if (sum(local) != 9 || sizeof(local) != 12 || text[7] || kept.id[3] != 'm') return 6;
    if (sizeof(Count) != 4 || sizeof(Count *) != 8 || sizeof(Ref *) != 8) return 7;
    return 0;
}
int shadow(char Score) {
    static int n = sizeof(Score);
    return Score + n + sizeof(Score);
}
""")
    other = source("alias_other.c", "typedef char Count; int width(){return sizeof(Count);}")
    harness = source("check_alias.c", r"""
#include "aliases.h"
#include <string.h>
extern int sizes[];
int scopes(void), shadow(char), width(void);
int main(void) {
    if (sizes[0]!=8 || sizes[1]!=12 || sizes[2]!=sizeof(Node) || sizes[3]!=8 || sizes[4]!=sizeof(Report)) return 1;
    if (selected!=&rows[1].Count || strcmp(banner,"active") || visit(rows,4)!=21) return 2;
    int a = 13, b = 9;
    Range r = {&a,&b};
    Report got = report(rows[0],r);
    if (got.total!=29 || a!=20 || b!=9 || strcmp(got.tag,"done")) return 3;
    if (sum(weights)!=10 || shadow(4)!=6 || width()!=1) return 4;
    return scopes();
}
""")
    files = [data, code, other]
    run(*CC, "-c", "--repeat", "2", *files)
    objects = [p.with_suffix(".o") for p in files]
    original = [o.read_bytes() for o in objects]
    run(*CC, "-c", "--batch-size", "1", *reversed(files))
    assert original == [o.read_bytes() for o in objects]
    for inputs in [objects, [data, *objects[1:]], [objects[0], code, other], files]:
        run(*CLANG, "-std=c11", harness, *inputs, "-o", "alias_check")
        run("./alias_check")

    # Aliases carry no linkage or storage. Even block aliases should not
    # change register choices, frame size, relocations or literal numbering.
    plain = "int f(int x){int v=x+3;return v+sizeof(int);}"
    named = "typedef int T; T f(T x){typedef T U; U v=x+3;return v+sizeof(U);}"
    run(*CC, "-c", source("named.c", named), source("plain.c", plain))
    assert Path("plain.o").read_bytes() == Path("named.o").read_bytes()
    print("ok   typedefs, shared headers, scope, pointer qualifiers, array decay and Clang objects")


def declarator_lists():
    source("lists.h", r"""
typedef int T, *Ptr;
typedef char Label[5];
typedef struct { int x, y; } Point;
extern int values[], *pick, **chain, zero, add(int, int), first(int a[3]), n;
extern char left[], right[], *suffix;
extern Point points[], *last;
int check(int), next(void);
""")
    definitions = source("definitions.c", r"""
#include "lists.h"
#define PAIR(a, b) a, b
int values[] = {3, 8, 21,}, *pick = &values[1], **chain = &pick,
    zero, n = sizeof values / sizeof *values, mirror[sizeof values / sizeof *values];
extern int n, mirror[3], first(int a[3]), add(int, int), extra;
int extra = 12, zero;
char left[] = "ab" "cd", right[] = "ef", *suffix = &left[2];
Point points[] = {{1, 2}, {3, 4}}, *last = &points[1];
static int counter, *const cursor = &counter, bias = 1;
static void bump(void), reset(void);
static void bump(void) { ++*cursor; }
static void reset(void) { counter = 0; }
int add(int a, int b) { return a + b; }
int first(int a[3]) { return a[0]; }
enum { LEN = 3, END = 7 } low = LEN, high = END;
int next(void) {
    static int a[] = {9, 11}, *p = &a[1], copy[sizeof a / sizeof *a],
               size = sizeof copy, **q = &p;
    { static int a = 19, *p = &a; if (++*p < 20) return -1; }
    return ++**q + size;
}
int check(int flag) {
    reset();
    int x = add(2, 5), *p = &x, **pp = &p, list[] = {x, add(*p, 2), **pp},
        count = sizeof list / sizeof *list, more[sizeof list / sizeof *list];
    if (list[1] != 9 || count != 3 || sizeof more != 12 || first(list) != 7) return 1;
    int a = flag ? bump(), counter : 0, b = ++counter, c = ++counter;
    if (a != flag || b != flag + 1 || c != b + 1) return 2;
    Ptr one = &x, *two = &one, three = *two;
    int *const fixed = three, plain = 3, *slots[] = {fixed, &plain};
    plain += *slots[0];
    if (*slots[1] != 10 || sizeof plain != 4) return 3;
    Point firstPoint = {1, 2}, second = firstPoint, *where = &second;
    where->x += 9;
    if (firstPoint.x != 1 || second.x != 10 || second.y != 2) return 4;
    Label hello = "abcd", bye = "ef";
    char name[] = "cat", *end = name + 2, letter = *end;
    if (sizeof hello != 5 || sizeof bye != 5 || bye[4] || letter != 't') return 5;
    T T = 7, *ptr = &T, item = *ptr + 1;
    if (item != 8) return 6;
    int LEN[LEN], extent = sizeof LEN / sizeof *LEN;
    if (extent != 3) return 7;
    int PAIR(i = 42, sum = 0);
    for (int i = 0, stop = add(count, i), *v = list; i < stop; ++i) sum += v[i];
    if (i != 42 || sum != 23) return 8;
    if (extra != 12 || high - low != 4 || bias != 1 || sizeof mirror != 12) return 9;
    return 0;
}
""")
    caller = source("use_lists.c", r"""
#include "lists.h"
int main(void) {
    if (n != 3 || zero || pick != &values[1] || **chain != 8) return 10;
    if (last != &points[1] || last->y != 4) return 11;
    if (*suffix != 'c' || right[1] != 'f') return 12;
    if (next() != 20 || next() != 21) return 13;
    int rc = check(0), other = check(1);
    return rc ? rc : other;
}
""")
    run(*CC, "--repeat", "2", "-c", definitions, caller)
    for a in ("definitions.o", definitions):
        for b in ("use_lists.o", caller):
            run(*CLANG, "-O2", a, b, "-o", "lists")
            run("./lists")
    print("ok   declarator lists, mixed types, scopes, static lifetime and cross-file linkage with Clang")


def declarator_boundaries():
    # Put a separator after each kind of initializer at every chunk offset.
    # Compare the entire object, including static names and data relocations.
    grouped, separate = "", ""
    for j in range(128):
        for scope, spec, a, b, offset in [
            ("", "int", f"v{j}[]={{1,2,3}}", f"*p{j}=&v{j}[2]", j),
            (f"int f{j}(void){{", "static int", "a[]={3,4}", "*p=&a[1]", 127 - j),
            ("", "int", "x=*p", f"y=*p{j}+x", (j + 65) % 128),
        ]:
            prefix = f"{scope}{spec} {a}"
            grouped += prefix
            grouped += " " * ((offset - len(grouped)) % 128) + f",{b};"
            separate += prefix + f";{spec} {b};"
        grouped += "return y;}\n"
        separate += "return y;}\n"
    run(*CC, "-c", source("grouped.c", grouped), source("separate.c", separate))
    assert Path("grouped.o").read_bytes() == Path("separate.o").read_bytes()

    # A list can exceed both the per-chunk header count and one name per
    # four bytes. Repeat tentative definitions to span several more chunks.
    names = "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ"
    dense = source("dense_list.c", "int " + ",".join(names) + ";")
    repeated = source("repeated_list.c", "int " + ",".join(names * 12) + ";")
    run(*CC, "--repeat", "2", "-c", dense, repeated)
    assert Path("dense_list.o").read_bytes() == Path("repeated_list.o").read_bytes()
    assert len(run("xcrun", "nm", "-gU", "dense_list.o").stdout.splitlines()) == len(names)
    locals64 = ",".join(f"v{j}={j}" for j in range(64))
    run(*CC, source("locals64.c", f"int main(){{int {locals64};return v63 != 63;}}"), "-o", "locals64")
    run("./locals64")
    print("ok   declaration separators at all 128 chunk offsets and dense lists match separate declarations")


def declarator_capacity():
    names = [f"sym{j}" for j in range(16384)]
    decl = "int " + ",".join(names)
    run(*CC, "-c", source("capacity.c", decl + ";"))
    symbols = run("xcrun", "nm", "-gU", "capacity.o").stdout.splitlines()
    assert {line.split()[-1] for line in symbols} == {"_" + name for name in names}
    obj = Path("capacity.o").read_bytes()
    err = run(*CC, "-c", source("capacity.c", decl + ",past_limit;"), fails=True).stderr
    assert "too many symbols" in err, err[:200]
    assert Path("capacity.o").read_bytes() == obj
    print("ok   16,384 symbols in one declaration and output preservation at the limit")


def typedef_boundaries():
    # One typedef per alignment, with a declarator immediately after a
    # closing brace. Only the following function starts another header.
    code, checks = "", []
    for n in range(128):
        code += " " * ((n - len(code)) % 128)
        code += f"typedef struct T{n} {{char c;int x;}}"
        code += " " * ((127 - n - len(code)) % 128)
        code += f"V{n},*P{n};int f{n}(){{V{n} v={{1,{n}}};P{n} p=&v;return p->x+sizeof(V{n});}}\n"
        checks.append(f"if(f{n}()!={n+8})return {n+1};")
    run(*CC, source("type_align.c", code+"int main(){"+"".join(checks)+"return 0;}"), "-o", "type_align")
    run("./type_align")
    # A single-letter alias allows 32 declarations in a 128-byte chunk.
    code = "typedef int T;" + " " * (128 - len("typedef int T;"))
    code += "T a;" * 64 + "int main(){return a;}"
    run(*CC, source("short.c", code), "-o", "short")
    run("./short")
    print("ok   typedefs across all 128 chunk offsets and dense alias declarations")


def enumerations():
    source("colors.h", r"""
#pragma once
#define BIT(k) (1U << (k))
typedef enum Color { RED, GREEN, BLUE, COLORS, } Color, *ColorPtr;
enum Change { LOWER = -9, NEXT, ZERO = 0, RAISE = BIT(BLUE), SAME = RAISE };
typedef enum Change Change;
typedef int Counts[COLORS];
typedef struct { char tag; enum Color RED; Change history[COLORS]; } Event;
extern Event event;
extern Color colors[COLORS];
extern ColorPtr chosen;
extern long values[];
Color rotate(enum Color);
Change adjust(Change);
long widen(Color);
long signed_value(enum Change);
int choose(Change, int[COLORS]);
int scopes(char);
int bounds(void);
""")
    data = source("enum_data.c", r"""
#include "colors.h"
enum { MINIMUM = -2147483648, MAXIMUM = 2147483647, LINE = 'A' + 1,
       WIDTH = sizeof(Event) + sizeof(enum Color) + sizeof NEXT,
       CAST = (unsigned char) -1, PICK = BLUE ? (LOWER + NEXT) : (3 / 0),
       FLAG = (int)(1ULL << 40) | BIT(COLORS), MASK = (1 << COLORS) - 1 };
enum Color colors[] = {RED, GREEN, BLUE};
Event event = {'e', BLUE, {LOWER, NEXT, RAISE}};
ColorPtr chosen = &colors[GREEN];
long values[] = {MINIMUM, MAXIMUM, LINE, WIDTH, CAST, PICK, FLAG, MASK,
                 sizeof(colors[RED]), (enum Color)-1, (Change)-1, RED - 1};
""")
    code = source("enum_code.c", r"""
#include "colors.h"
enum Color rotate(Color c) { return (Color)((c + 1) % COLORS); }
enum Change adjust(Change n) { return n + NEXT; }
long widen(Color c) { return c; }
long signed_value(Change c) { return c; }
int choose(Change c, int a[COLORS]) {
    switch (c) {
        case LOWER: return a[RED];
        case LOWER + 1: return a[GREEN];
        case SAME: return a[BLUE];
        default: return -1;
    }
}
int scopes(char BLUE) {
    static int byte = sizeof(BLUE);
    int total = BLUE + byte;
    {
        enum Color { BLUE = 9, GREEN = GREEN + 3, MIX = GREEN * BLUE } local = MIX;
        static enum Color saved = MIX + sizeof(BLUE);
        enum Color *p = &local;
        total += *p + saved;
        switch (local) { case MIX: total += GREEN; break; default: return -1; }
        { typedef char MIX; MIX m = 2; total += sizeof(MIX) + m; }
        total += MIX;
    }
    { typedef enum { Color = 7, LAST } Local; Local c = LAST; total += c; }
    { int GREEN = 11; total += GREEN; }
    Color after = GREEN;
    return total + BLUE + after;
}
int bounds(void) {
    enum { N = COLORS, M = (N + 1) };
    typedef int Row[M];
    static int keep[N] = {GREEN, BLUE, N};
    Row row = {RAISE};
    int a[N] = {0, 1, 2};
    int *nil = ZERO;
    for (int BLUE = 0; BLUE < N; ++BLUE) row[BLUE] += a[BLUE];
    return sizeof(row) + sizeof(keep) + sizeof(a) + row[RED] + keep[BLUE] + (nil == ZERO);
}
""")
    harness = source("check_enums.c", r"""
#include <assert.h>
#include "colors.h"
int main(void) {
    long want[] = {-2147483648L, 2147483647L, 'B', sizeof(Event) + sizeof(Color) + sizeof NEXT,
                   255, -17, 8, 7, sizeof(colors[RED]), (Color)-1, (Change)-1, RED - 1};
    for (int i = 0; i < sizeof(want)/sizeof(*want); ++i) assert(values[i] == want[i]);
    assert(event.tag == 'e' && event.RED == BLUE && event.history[GREEN] == NEXT);
    assert(chosen == colors + GREEN && *chosen == GREEN);
    assert(rotate(*chosen) == BLUE && rotate(BLUE) == RED && adjust(LOWER) == -17);
    assert(widen((Color)-1) == 4294967295L && signed_value((Change)-1) == -1);
    Counts a = {7, 11, 13};
    assert(choose(LOWER, a) == 7 && choose(NEXT, a) == 11);
    assert(choose(RAISE, a) == 13 && choose(ZERO, a) == -1);
    assert(scopes(5) == 5+1+36+40+4+3+36+8+11+5+1);
    assert(bounds() == 16+12+12+4+3+1);
}
""")
    run(*CC, "-c", data, code)
    for a, b in [(data, code), ("enum_data.o", code), (data, "enum_code.o"), ("enum_data.o", "enum_code.o")]:
        run(*CLANG, harness, a, b, "-o", "enums")
        run("./enums")
    print("ok   enum ABI, initializers, shadowing, arrays and switch labels with Clang in both directions")


def enum_boundaries():
    code, checks = "", []
    for n in range(128):
        code += " " * ((n - len(code)) % 128)
        code += f"enum E{n} {{ A{n} = -{n}, B{n}, C{n} = B{n} + {n} + 1, }}"
        code += " " * ((127 - n - len(code)) % 128)
        code += f"v{n} = B{n};int f{n}(){{int x[C{n}];return v{n} + sizeof(x);}}\n"
        checks.append(f"if(f{n}()!={9-n})return {n+1};")
    run(*CC, source("enum_align.c", code+"int main(){"+"".join(checks)+"return 0;}"), "-o", "enum_align")
    run("./enum_align")
    # An enum alone adds neither a symbol nor any code to the object.
    run(*CC, "-c", source("named.c", "enum {A=2,B}; int f(){return B+3;}"),
        source("plain.c", "int f(){return 3+3;}"))
    assert Path("plain.o").read_bytes() == Path("named.o").read_bytes()
    print("ok   enum declarations at every chunk offset and equivalent literal object bytes")


def enum_constants():
    # Fill the ordinary binding table. Later values refer to arbitrary
    # earlier members, so errors propagate across chunks and hash buckets.
    rng = random.Random(8675309)
    members = ["K0 = -15"]
    for j in range(1, 2048):
        x, y = (f"K{rng.randrange(j)}" for _ in range(2))
        n = rng.randrange(1, 512)
        op = rng.choice(["+", "-", "*", "^", "&", "|"])
        expr = rng.choice([f"(short)({x} {op} {y})", f"{x} ? {y} : -{n}",
                           f"(unsigned char)({y} - {n})", f"{x} < {y} ? {n} : {x}",
                           f"(short)(((unsigned){x} << 2) + {n}U)"])
        members.append(f"K{j} = {expr}")
    values = ",".join(f"K{j}" for j in range(2048))
    unit = source("enum_fold.c", "enum {\n" + ",\n".join(members) + "\n};\nlong results[]={" + values + "};")
    harness = source("enum_read.c", r"""
#include <stdio.h>
extern long results[2048];
int main(void) { for (int i = 0; i < 2048; ++i) printf("%ld\n", results[i]); }
""")
    run(*CC, "-c", unit)
    run(*CLANG, harness, "enum_fold.o", "-o", "enum_fold")
    run(*CLANG, harness, unit, "-o", "ref_fold")
    assert run("./enum_fold").stdout == run("./ref_fold").stdout
    print("ok   2,048 dependent enum values with casts, shifts and conditionals match Clang")


def c11_library():
    unit = source("c11.c", r'''#include <stddef.h>
#include <stdnoreturn.h>
#include <stdlib.h>
#include <time.h>
#include <unistd.h>
#include <wchar.h>
#ifdef __METALC__
#include <uchar.h>
#endif
_Static_assert(_Generic((max_align_t)1, long double:1, default:0), "maximum alignment type");
_Static_assert(sizeof(max_align_t)==8 && _Alignof(max_align_t)==8, "Darwin ABI");
static void a(void){write(1,"a",1);}
static void b(void){write(1,"b",1);}
_Noreturn void finished(int);
void noreturn finished(int code) { quick_exit(code); }
static inline noreturn void terminate(void) {
    noreturn void finished(int);
    finished(0);
}
int main(void) {
    extern noreturn void finished(int);
    noreturn extern void finished(int);
    struct timespec ts;
    if (timespec_get(&ts,TIME_UTC)!=TIME_UTC || ts.tv_nsec<0 || ts.tv_nsec>=1000000000L) return 1;
    void *p=aligned_alloc(256,1024);
    if (!p || (unsigned long)p%256) return 2;
    free(p);
    if (at_quick_exit(a) || at_quick_exit(b) || atexit(a)) return 3;
    terminate();
}
''')
    for cc in (CLANG + ["-std=c11"], CC + ["-std=c11", "-O0"], CC + ["-std=c17", "-O1"]):
        run(*cc, unit, "-o", "c11")
        assert run("./c11").stdout == "ba"
    for text in ("_Noreturn int a;", "const int _Noreturn x=1;", "_Noreturn int f(void),x;",
                 "_Noreturn void (*p)(int);", "int f(void){extern _Noreturn int bad;return 0;}"):
        invalid = source("bad-noreturn.c", text)
        assert "_Noreturn" in run(*CC, "-std=c11", "-c", invalid, fails=True).stderr
    immediate = source("immediate.c", """#include <stdlib.h>
static void normal(void){abort();}
int main(void){if(atexit(normal)) return 1; _Exit(0);}
""")
    for cc in (CLANG, CC):
        run(*cc, "-std=c99", immediate, "-o", "immediate")
        run("./immediate")
    print("ok   C11 function specifiers, max_align_t, aligned_alloc, timespec_get and quick exit handlers")


def initializer_order():
    # Model a large designated codec table. Reversing aggregate order
    # should leave the entire Mach-O image unchanged.
    groups, size = 64, 256
    rows = [f"[{j}]={{" + ",".join(str(j * 100 + i) for i in range(size)) + "}"
            for j in range(groups)]
    table = f"int grid[{groups}][{size}]={{"
    checks = """};
int main(void) {
    for (int j=0; j<64; ++j)
        for (int i=0; i<256; ++i)
            if (grid[j][i]!=j*100+i) return 1;
    return 0;
}
"""
    images = []
    for order in (rows, rows[::-1], rows[1::2] + rows[::2]):
        path = source("grid.c", table + ",".join(order) + checks)
        run(*CC, "-c", path)
        images.append(Path("grid.o").read_bytes())
    assert images[0] == images[1] == images[2]
    run(*CLANG, "grid.o", "-o", "grid")
    run("./grid")

    # Out-of-order block statics share their storage with later bindings.
    # Splitting a pointer run must retain the address of its literal.
    unit = source("block-gap.c", r'''
struct S { const char *name; int count; unsigned x:3, y:3; };
static int global[9];
int main(void) {
    int local[18];
    enum {N = 3};
    static int a[20] = {[16]=N, sizeof global, sizeof local, [9]=12, [7]=5, [3]=61,
                        [0]=1,2,3,4,5,6,7,8,9,10,11,12,13,14,15,16, [19]=sizeof local};
    static const char *p[64] = {[0 ... 63]="item", [25 ... 41]=__func__, [33]="third",
                                [8 ... 20]="first", [0]=__func__, [6]=0};
    static struct S v[5] = {[4].x=7,[3].count=9,[2].name="old",[1].count=N,
                           [2]={.count=sizeof local, .name=__func__},[4].y=4,[4].x=3};
    for (int i=0; i<16; ++i) if (a[i]!=i+1) return 1;
    if(a[16]!=3 || a[17]!=36 || a[18]!=72 || a[19]!=72) return 2;
    if(p[1]!=p[7] || p[7]!=p[21] || p[24]!=p[63] || p[6] || p[33][0]!='t') return 3;
    if(p[0]!=p[25] || p[25]!=p[41] || p[9][0]!='f' || p[26]!=v[2].name) return 4;
    if(v[4].x!=3 || v[4].y!=4 || v[2].count!=72 || v[1].count!=3) return 5;
    return 0;
}
''')
    for compiler in (CLANG, CC):
        run(*compiler, "-std=gnu99", unit, "-o", "block-gap")
        run("./block-gap")
    print("ok   16,384 out-of-order static elements, block bindings, bit-fields and split pointer runs")


def early_sizes():
    code = r"""#include <stddef.h>
#define COUNT(a) (sizeof(a)/sizeof((a)[0]))
enum { SIZE=5 };
typedef struct Item {char key[SIZE];int weight;} Item;
extern const Item items[];
_Static_assert(sizeof(items->key)==SIZE,"unknown array");
static long n1=3, numbers[]={1,2,3}, *dummy;
static const short indexed[] = {[1]=2,7,[8]=9,3};
static const Item slots[]={{"a",1},{"b",2},{"c",3}};
static const char text[]="ab" "c";
int func(void){short numbers[10];return sizeof numbers;}
extern long matrix[3][SIZE];
extern short base[SIZE], copy[SIZE*2];
enum { WIDTH=sizeof *base, CELLS=COUNT(matrix)*COUNT(matrix[0]), SPAN=COUNT(indexed), S=COUNT(slots), TXT=sizeof text, B=COUNT(numbers) };
typedef int Col[COUNT(matrix[0])];
struct Summary {
    unsigned char bits : sizeof(text);
    Col cols[COUNT(matrix)];
    Item objs[S];
    char padding[sizeof(slots->key)];
    int z[sizeof copy / sizeof *copy];
    _Static_assert(sizeof(*items)==12,"layout");
};
long matrix[3][5];
int main(void) {
    struct Summary x;
    x.cols[2][4]=73;
    if(WIDTH!=2||CELLS!=15||SPAN!=10||S!=3||TXT!=4||B!=3)return 1;
    if(sizeof x.cols!=60||sizeof x.objs!=36||sizeof x.padding!=SIZE || sizeof x.z!=40) return 2;
    if(COUNT(matrix)!=3||COUNT(matrix[0])!=5||sizeof copy!=20||func()!=20) return 3;
    return x.cols[2][4]!=73;
}
"""
    # Declarations in completed blocks and member names must never shadow
    # ordinary identifiers. Active blocks can shadow both globals and parameters.
    scoped = [
        "int a[2]; int f(void){short a[9]; struct C{int x[sizeof a];}; return sizeof(struct C);} int main(void){return f()!=72;}",
        "int arr[2];void f(){int arr[3];}struct C{int x[sizeof arr];};int main(){return sizeof(struct C)!=32;}",
        "char a[7]; int f(int a){enum {X=sizeof(a)};return X;}int main(){return f(1)!=4;}",
        "char a[7]; int f(int a[][6]){enum {X=sizeof(*a),Y=sizeof(a)};return X+Y;}int main(){return f(0)!=32;}",
        "char a[7];int main(){for(short a=0;a<1;a++){enum{D=sizeof a};if(D!=2)return 1;}enum{N=sizeof a};return N!=7;}",
        "char a[7];int main(){int b=0; {int a[4];b+=sizeof a;} struct S{char a[11];char z[sizeof a];};return sizeof(struct S)!=18||b!=16;}",
    ]
    for idx, program in enumerate([code, *scoped]):
        test = source(f"early_{idx}.c", program)
        for compiler in (CLANG, CC, [*CC, "-O0"]):
            run(*compiler, test, "-o", "early")
            run("./early")
    print("ok   sizeof in struct layouts, enum values and typedefs, array decay, nested scopes and sparse bounds")
