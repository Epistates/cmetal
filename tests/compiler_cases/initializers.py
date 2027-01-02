import re
import random

from .harness import CC, CLANG, run, source


def range_designators():
    data = source("table.c", r"""#include <stdio.h>
struct Pair{ int p[8]; };
struct Pair s={.p={[2 ... 6]=7,[4]=21,[1 ... 3]=14,3}};
int b[]={[2 ... 999]=7,[99]=21,[96 ... 97]=14,3};
enum{N=sizeof(b)/sizeof(b[0])};
char *names[]={[0 ... 6]="alpha",[1]="b",[4]="c",[2 ... 3]="d"};
int main(void){
   long a[]={[3 ... 50]=-9,[12 ... 14]=4,[24]=1,2};
   int *v=(int[]){ [1 ... 5]=3,8 };
   printf("%d %zu %ld %ld %ld %ld %ld %ld %d %d %d\n",N,sizeof(a),a[0],a[3],a[12],a[24],a[25],a[50],v[0],v[5],v[6]);
   for(int i=0;i<8;i++)printf("%d ",s.p[i]);
   for(int i=94;i<=100;i++)printf("%d ",b[i]);
   for(int i=0;i<7;i++)printf("%s ",names[i]);
   printf("%d %d\n",names[0]==names[5],names[2]==names[3]);
   return 0;
}
""")
    effects = source("range-effects.c", r"""int times;
long step(void){times++; return 0xffeebbddeeff0021UL;}
int main(void) {
    volatile long a[4900] = {[2 ... 4898]=step()};
    if(times!=1 || a[0] || a[1] || a[4899])return 1;
    for(int i=2;i<4899;i++) if (a[i]!=(long)0xffeebbddeeff0021UL) return 2;
    long *b=(long[]){[5 ... 18]=step()};
    if(times!=2 || b[18]!=a[2])return 3;
    unsigned char c[559]={[1 ... 557]=step()};
    if(times!=3 || c[557]!=33 || c[558]!=0)return 4;
    int t=7;
    int *p[]={[3 ... 8]=&t};
    double d[40]={[1 ... 39]=(double)t++};
    if(t!=8 || d[39]!=7 || *p[5]!=8) return 5;
    return 0;
}
""")
    ptrs = source("ranges.c", r"""extern int missing;
int backing[10]={11,22,33,44,55};
int *p[8000]={[0 ... 7999]=&backing[2],[20 ... 28]=&backing[1],[22 ... 26]=0,[88]=&missing,[88]=&backing[0]};
int main(void){
    for(int i=0;i<8000;i++){
        if(i>=22 && i<=26) {if(p[i])return 1;}
        else if(p[i]!=&backing[i==88?0:i>=20 && i<=28?1:2])return 2;
    }
    return 0;
}
""")
    # Interleave individual replacements with overlapping ranges. Also
    # construct the expected final array independently of the C compilers.
    rng = random.Random(13842)
    writes, result = [], [0] * 317
    for i in range(200):
        lo = rng.randrange(len(result))
        hi = rng.randrange(lo, min(len(result), lo + 31)) if i % 4 else lo
        value = rng.randrange(-32768, 32768)
        result[lo:hi+1] = [value] * (hi-lo+1)
        writes.append(f"[{lo} ... {hi}]={value}" if hi != lo else f"[{lo}]={value}")
    init = ",".join(writes)
    unit = source("overlap.c", f"""
static short a[317]={{{init}}};
static short expected[]={{{','.join(map(str, result))}}};
int main(void) {{
    volatile short b[317]={{{init}}};
    for(int i=0;i<317;i++) if(a[i]!=expected[i] || b[i]!=expected[i]) return 1;
    return 0;
}}
""")
    run(*CLANG, "-std=gnu99", data, "-o", "table-clang")
    expected = run("./table-clang").stdout
    for opt in ("-O0", "-O1"):
        cc = [*CC, "-std=gnu99", opt]
        run(*cc, data, "-o", "table")
        assert run("./table").stdout == expected
        run(*cc, effects, "-o", "range-effects")
        run("./range-effects")
        run(*cc, unit, "-o", "overlap")
        run("./overlap")
        run(*cc, "-c", ptrs)
        relocs = run("xcrun", "otool", "-rv", "ranges.o").stdout
        offsets = [int(n, 16) for n in re.findall(r"(?m)^([0-9a-f]+).*UNSIGND.*_backing$", relocs)]
        assert offsets == [40 + 8*i for i in reversed(range(8000)) if not 22 <= i <= 26]
        assert "_missing" not in run("xcrun", "nm", "-uj", "ranges.o").stdout
        run(*CLANG, "ranges.o", "-o", "ranges")
        run("./ranges")
    run(*CC, "-std=c99", "-c", data, fails=True)
    for code in ("int a[4]={[3 ... 1]=9};", "int a[4]={[0 ... 4]=1};",
                 "int a[]={[1 ... 2 ... 3]=4};", "int a[4]={[-1 ... 2]=0};",
                 "int f(void){int a[]={[1 ... 524288]=5};return 0;}"):
        run(*CC, "-std=gnu99", "-c", source("range-bad.c", code), fails=True)
    print("ok   GNU range cursors, single evaluation, 200 overlapping writes and 7,995 ordered relocations")


def record_brace_elision():
    flat = source("flat.c", """
        #include <stdio.h>
        typedef long I;
        typedef struct { I columns[2]; I row, count; } Entry;
        typedef struct { Entry entry; int tag; } Item;
        Entry table[] = { ((I)8 + (I)9), (I)2, -1, 4, 5, 6, 7, 8, 9, 10 };
        Entry fixed[2] = { 1, 2, 3, 4, { {5,6}, 7, 8 } };
        Item nested[] = { 1, 2, 3, 4, 5, [2].entry = {6,7,8,9}, 10 };
        struct Pair { int a, b; };
        struct Pair selected[] = { [2] = 5, 6, 7, 8 };
        static Entry make(void) { return table[1]; }
        int main(void) {
            Entry mixed[] = { table[2], make(), 1 ? table[0] : table[2], 3, 5, 7, 9 };
            Entry local[] = { 1, 2, 3, 4, 5, 6 };
            if (sizeof table != 3*sizeof(Entry) || sizeof nested != 3*sizeof(Item)) return 1;
            if (sizeof mixed != 4*sizeof(Entry) || sizeof local != 2*sizeof(Entry)) return 2;
            if (sizeof selected != 4*sizeof(struct Pair)) return 3;
            printf("%ld %ld %ld %ld %ld %ld %ld %ld %ld %ld %d %d %d %d\\n",
                table[0].columns[0], table[0].row, table[1].count, table[2].count, fixed[1].row,
                mixed[0].columns[1], mixed[1].count, mixed[2].columns[0], mixed[3].row,
                local[1].count, nested[0].tag, nested[2].tag, selected[2].b, selected[3].a);
            return 0;
        }
    """)
    for tool in (CLANG, CC + ["-O0"], CC + ["-O3", "-fuse-ld=metal"]):
        run(*tool, "-std=c11", flat, "-o", "flat")
        assert run("./flat").stdout == "17 -1 8 0 7 10 8 17 7 0 5 10 6 7\n"
    for code in ("struct P p[1]={1,2,3};", "struct P p[]={{1,2,3}};",
                 "int main(void){struct P p[1]={1,2,3};return p[0].a;}"):
        run(*CC, "-c", source("excess.c", "struct P { int a,b; };" + code), fails=True)
    print("ok   omitted record braces, inferred counts, nested arrays, designators and whole record expressions")


def designated_initializers():
    # Later positional items continue within the selected subobject.
    # The same initializer must infer three elements at both storage durations.
    unit = source("designated.c", r"""
#include <stdio.h>
struct A { int x; long y; };
struct B { struct A p; int a[3]; struct A q; char end; };
struct B stat[] = { [2].p.y = 5, {1,2,3}, {88,7}, 8, [0].a[1]=9,10, [1].q.x=20,30,40, [0].p.y=55 };
int g[] = { [4] = 7, 18, [1] = 2, 3, 4, [1] = 11 };
int n = sizeof(g);
void show(struct B *b){
    for(int i=0;i<3;++i) printf("%d %ld | %d %d %d | %d %ld %d\n", b[i].p.x, b[i].p.y,b[i].a[0],b[i].a[1],b[i].a[2],b[i].q.x,b[i].q.y,b[i].end);
}
int main(){
    struct B local[] = { [2].p.y = 5, {1,2,3}, {88,7}, 8, [0].a[1]=9,10, [1].q.x=20,30,40, [0].p.y=55 };
    static int h[] = { [sizeof local / sizeof(struct B)] = 42, [1] = 9 };
    int k[] = { [4] = 7, 18, [1] = 2, 3, 4, [1] = 11 };
    if (sizeof stat != sizeof local || sizeof stat != 3 * sizeof(struct B)) return 1;
    show(stat); show(local);
    for (int i=0;i<sizeof(g)/sizeof(*g);++i) printf("%d %d\n", g[i], k[i]);
    printf("%d %lu %lu %d %d\n", n,sizeof k, sizeof h,h[1],h[3]);
}
""")

    run(*CC, "--repeat", "2", unit, "-o", "designated")
    run(*CLANG, "-O2", unit, "-o", "reference")
    assert run("./designated").stdout == run("./reference").stdout

    # Replacing a whole subobject clears previously specified fields.
    # A superseded external address must leave no unresolved symbol.
    unit = source("overrides.c", r"""
#include <stdio.h>
struct P { const char *s; int i; };
struct R { char line[10]; struct P p; int bins[3]; };
extern int missing;
int known;
int *relocs[] = { [9] = &known, [4] = &missing, [1] = &known, [4] = 0, [7] = &known, [0] = &known };
#define T { .p.s = "old", .p = {.i=7}, .bins = {1,2,3}, .bins = {[1] = 9}, .line="longer", .line="ok" }
struct R stored = T;
int main(void) {
  struct R local = T;
  static struct R inner = T;
  struct R *a[] = {&stored, &local, &inner};
  for(int i=0;i<3;++i) {
      struct R *p=a[i];
      printf("%s %d %d %d %d %d %d\n", p->line, p->line[4], !p->p.s, p->p.i, p->bins[0], p->bins[1], p->bins[2]);
  }
  return relocs[4] != 0 || relocs[7]!=&known;
}
""")

    run(*CC, "-c", unit)
    undefined = run("nm", "-u", "overrides.o").stdout
    assert "_missing" not in undefined, undefined
    run(*CLANG, "overrides.o", "-o", "overrides")
    run(*CLANG, "-O2", unit, "-o", "reference")
    assert run("./overrides").stdout == run("./reference").stdout == "ok 0 1 7 0 9 0\n" * 3
    print("ok   nested designators, positional continuation, inferred array bounds and overridden relocations")


def static_compound_literals():
    definitions = source("constant-literals.c", r"""struct Table {
    int n;
    const int *p;
    int *q;
    const char *name;
};
enum Kind { One=1, Two=2, Three=3 };
#define KINDS(...) ((const enum Kind[]){__VA_ARGS__, 0})
const enum Kind *const kinds=KINDS(One,Two,Three);
const enum Kind *const second=KINDS(Three,One)+1;
int *direct=&(int){31}, *interior=&((int[]){1,2,42,4})[2];
int (*matrix)[3]=(int[][3]){{1,2,3},[2]={4,5,6}};
int (*whole)[3]=&(int[3]){5,8,13};
const char *text=(const char[]){"apple"};
int total = sizeof (int[]){1,2,3,4} + sizeof((int[]){[6]=7});
struct Table *mutable=&(struct Table){
    .n=2, .p=(const int[]){[3]=7,[0]=5},
    .q=&(int){42}, .name="before"
};
int *field=&((struct Table){.n=13}).n;
struct Table *tables[]={
    &(struct Table){3,(int[]){1,3,5},&(int){11},"first"},
    &(struct Table){.n=5,.p=(const int[]){7,9},.q=(int[]){12,13},.name="second"}
};
struct Nest {const struct Table *p;};
const struct Nest *nests=(const struct Nest[]){
    {&(const struct Table){41,(int[]){101,202},&(int){303},"inside"}},
    {&(const struct Table){43,(const int[]){99},&(int){404},"other"}}
};
int *different[] = {&(int){1}, &(int){1}, &(int){0}};
int change(void){return ++*direct + ++*tables[1]->q + ++*different[0];}
""")
    main = source("constant-main.c", r"""#include <string.h>
struct Table { int n; const int *p; int *q; const char *name; };
enum Kind { One=1, Two=2, Three=3 };
struct Nest { const struct Table *p; };
extern const enum Kind *const kinds, *const second;
extern int *direct,*interior,*field,*different[],total;
extern int (*matrix)[3];
extern int (*whole)[3];
extern struct Table *mutable,*tables[];
extern const struct Nest *nests;
extern const char *text;
int change(void);
int main(void){
    if (kinds[2]!=Three || kinds[3]!=0 || second[0]!=One || second[-1]!=Three) return 1;
    if (*direct!=31 || *interior!=42 || interior[-1]!=2 || *field!=13 || total!=44) return 2;
    if (matrix[0][1]!=2 || matrix[1][1]!=0 || matrix[2][2]!=6 || (*whole)[1]!=8) return 3;
    if (strcmp(text,"apple") || mutable->n!=2 || mutable->p[3]!=7 || *mutable->q!=42) return 4;
    if (tables[0]->p[2]!=5 || strcmp(tables[1]->name,"second") || tables[1]->q[1]!=13) return 5;
    if (nests[0].p->p[1]!=202 || *nests[1].p->q!=404 || strcmp(nests[0].p->name,"inside")) return 6;
    if (different[0]==different[1] || *different[2]!=0 || change()!=47) return 7;
    return *direct!=32 || *tables[1]->q!=13 || *different[1]!=1;
}""")
    for compiler, suffix in ((CC, "mc"), (CLANG, "clang")):
        for name, path in (("definitions", definitions), ("main", main)):
            run(*compiler, "-c", path, "-o", f"compound-{name}-{suffix}.o")
    exports = [run("xcrun", "nm", "-gjU", f"compound-definitions-{cc}.o").stdout.split()
               for cc in ("mc", "clang")]
    assert sorted(exports[0]) == sorted(exports[1])
    for caller in ("mc", "clang"):
        for callee in ("mc", "clang"):
            run(*CLANG, f"compound-main-{caller}.o", f"compound-definitions-{callee}.o", "-o", "constant-literals")
            run("./constant-literals")
    print("ok   file-scope literals, nested static relocations, inferred rows and distinct writable identities")


def compound_literals():
    program = source("compound.c", r"""
#include <string.h>
typedef struct {double x, y;} Pair;
typedef struct {char label[8]; Pair pos; unsigned tag:5; int delta:5; int data[4];} Item;
typedef int Row[5];
static int calls;
static int tick(void) { return ++calls; }
static Pair add(Pair a, Pair b) { return (Pair){a.x+b.x,a.y+b.y}; }
static int verify(int a,int b,int c,int d,int e,int f,int g,int h,Item v, int *p) {
    return a+b+c+d+e+f+g+h == 36 && !strcmp(v.label,"payload") && v.tag == 19 &&
           v.pos.x == 1.5 && v.pos.y == -4.5 && v.data[2] == 17 && p[0] == 6 && p[2] == 4;
}
int main(void) {
    Pair p = add((Pair){1.5, 2.5}, (Pair){.y=4.0, .x=3.0});
    if (p.x != 4.5 || p.y != 6.5) return 1;
    int n = 0;
    int *prev = 0, *current = 0;
again:
    prev = current;
    current = &(int){++n};
    if (n < 3) goto again;
    if (current != prev || *prev != 3 || ++(int){2} != 3) return 2;
    Pair *q = &(Pair){.y = tick()};
    Pair *r = &(Pair){tick()};
    if (q == r || q->x || q->y != 1 || r->x != 2 || r->y) return 3;
    (q->x = (Pair){4,5}.y);
    if (q->x != 5 || (Pair){3,2}.x++ != 3) return 4;
    if (sizeof (Pair){tick(),tick()}.x != 8 || sizeof (int[]){[9]=tick()} != 40 ||
        sizeof ((Item){.label="abc",.pos=(Pair){tick()}}).label != 8 || calls != 2) return 5;
    int *a = (int[]){[4]=7, [1]=8, 9};
    if (a[0] || a[1] != 8 || a[2] != 9 || a[3] || a[4] != 7) return 6;
    if ((Row){[2]=7}[2] != 7 || (int[4]){3,4,5}[3]) return 7;
    char small[] = {"hi"};
    if (sizeof small != 3 || strcmp(small,"hi") || strcmp((char[]){"a" "bc"},"abc")) return 8;
    if (!verify(1,2,3,4,5,6,7,8,(Item){.label="payload",.pos=(Pair){1.5,-4.5},
                .data[2]=17,.tag=19},(int[]){6,5,4})) return 9;
    Item items[] = {[2]=(Item){.label="row",.pos=(Pair){.x=1},.tag=9,.delta=-5},
                    [0].data[3]=(int[]){[2]=5}[2], [1].pos=(Pair){7,8}};
    if (sizeof items != sizeof(Item)*3 || strcmp(items[2].label,"row") || items[2].pos.y ||
        items[2].tag != 9 || items[2].delta != -5 || items[0].data[3] != 5 ||
        items[1].pos.y != 8 || items[1].tag || items[0].pos.y || items[0].data[0]) return 10;
    Item j = (Item){.pos = {1,2}, .label = {"ab"}, .data = {4,5}, .data[1] = 8};
    if (j.data[0] != 4 || j.data[1] != 8 || j.pos.y != 2 || strcmp(j.label,"ab")) return 11;
    if ((0 && (int){tick()}) || (1 ? (int){42} : (int){tick()}) != 42 || calls != 2) return 12;
    return 0;
}
""")
    for cc in (CLANG, CC):
        run(*cc, program, "-o", "compound")
        run("./compound")
    print("ok   block compound literals, lvalue lifetime, nested calls, inferred arrays and sparse initializers")


def designated_matrix():
    rng = random.Random(201905)
    code = """#include <stdio.h>
typedef struct { int a[4]; int b; } Row;
unsigned long hash(Row *a, unsigned long n) {
    unsigned long h = n;
    for (unsigned i = 0; i < n / sizeof(Row); ++i) {
        for (int j = 0; j < 4; ++j) h = h * 31 + a[i].a[j];
        h = h * 31 + a[i].b;
    }
    return h;
}
"""
    calls = []
    for n in range(128):
        elements = []
        for j in range(12):
            k, m = rng.randrange(7), rng.randrange(3)
            x = rng.randrange(-10000, 10000)
            elements.append(rng.choice([
                f"[{k}].a[{m}]={x},{x+1}", f"[{k}].b={x}",
                f"[{k}].a={{[{m}]={x}}}", f"[{k}]={{.b={x}}}",
                f"[{k}].a[3]={x},{x+1}",
            ]))
        values = ",".join(elements)
        code += f"static Row g{n}[]={{"
        code += " " * ((n - len(code)) % 128)
        code += values + "};\n"
        code += f"void f{n}(void){{ Row a[]={{"
        code += " " * ((127 - n - len(code)) % 128)
        code += values + "};\n"
        code += f"static Row b[]={{{values}}};\n"
        code += f'printf("%lu %lu %lu\\n", hash(g{n}, sizeof g{n}), hash(a, sizeof a), hash(b, sizeof b));}}\n'
        calls.append(f"f{n}();")
    code += """int main(void) {
        enum { LAST = 2047 };
        volatile unsigned char a[LAST + 1] = {[sizeof a - 1] = 3, [0] = 7, [50] = 99};
        static int b[] = {[sizeof a / (LAST + 1)] = 8, [0] = 5};
        if (sizeof b != 8 || b[1] != 8 || a[0] != 7 || a[50] != 99 || a[LAST] != 3) return 1;
        for (int j = 1; j < LAST; ++j) if (j != 50 && a[j]) return 2;
    """ + "".join(calls) + "return 0;}\n"
    unit = source("matrix.c", code)
    run(*CC, "--repeat", "2", unit, "-o", "matrix")
    run(*CLANG, unit, "-o", "matrix_ref")
    result = run("./matrix").stdout.splitlines()
    assert len(result) == 128 and all(len(set(line.split())) == 1 for line in result)
    assert result == run("./matrix_ref").stdout.splitlines()
    print("ok   1,536 reordered and repeated designators at all 128 chunk offsets match Clang")
