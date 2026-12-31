import re
import random
from itertools import permutations

from .harness import CC, CLANG, ROOT, run, source


def records():
    run(*CC, ROOT / "examples/inventory.c", "-o", "inventory")
    assert run("./inventory").stdout == "Reorder\nmarkers\npaper\n"
    source("records.h", r"""
struct Node;
struct Triple { char a, b, c; };
struct Point { char mark; int x; char tail; };
struct Node {
    char name[5];
    struct Node *next;
    struct Point points[2];
    int *ref;
    int bins[3];
    char flag;
};
struct Link { const char *label; const struct Node *node; };
extern struct Node nodes[3];
extern int counter;
""")
    data = source("records.c", r"""
#include "records.h"
struct Node nodes[3] = {
    {"a\0b", &nodes[1], {{-1,11,3},{4,19,5}}, &counter, {2,7}, 'a'},
    {"be" "tas", nodes + 2, {{3,17,5}}, 0, {9}, 'b'},
};
const struct Link links[] = {{"start", nodes}, {"end", &nodes[2]}};
const struct Point origin = {1, 31, -5};
struct Node empty[5] = {0};
int *xptr = &nodes[1].points[0].x;
int *bin = nodes[0].bins + 1;
int sizes[] = {sizeof(struct Point), sizeof nodes, sizeof(nodes[0].points), sizeof origin.x};
""")
    use = source("visit.c", r"""
#include "records.h"
extern const struct Point origin;
int inspect(struct Node *, struct Point *, int *, char *);
struct Node *choose(struct Node *p);
int change(struct Node items[], int i) {
    struct Node *p = &items[i];
    p->points[0].x += choose(p)->points[1].x;
    (*p).bins[2] = ++*p->ref;
    p->next->flag++;
    return inspect(p, &p->points[1], &p->bins[2], &(*p).flag);
}
int local(struct Node *out, int seed) {
    struct Node tmp = {"one", 0, {{1,seed,2}}, &counter, {4}};
    struct Node list[] = {tmp, {"two", &tmp, {{3,4,5}}, 0, {9,10}}};
    static int bytes = sizeof(list[0].name) + sizeof(tmp.points) + sizeof(out->flag);
    if (bytes != 30) return 5;
    struct Node saved = list[1];
    *out = saved;
    out->next = 0;
    tmp.points[1] = origin;
    if (sizeof list != 2 * sizeof *out || sizeof tmp.name != 5 || tmp.name[4]) return 1;
    if (list[0].points[1].x || saved.next->points[1].x != 31) return 2;
    if (list[0].points[0].x != seed || tmp.bins[2] || list[0].flag) return 3;
    if (sizeof choose(out)->points != 2*sizeof(struct Point)) return 4;
    return 0;
}
int step(struct Point *p) {
    struct Point *q = p + 3;
    if ((q - p) != 3 || (p - q) != -3 || q[-1].x != 33 || (q-2)->x != 22) return 1;
    if ((--q)->x != 33 || (q++)->x != 33 || q != 3 + p) return 2;
    q -= 2;
    if ((q + sizeof(char))->x != 33 || (q - sizeof(char))->x != 11) return 3;
    if ((q++)->x != 22 || q->x != 33) return 4;
    struct Triple t[3] = {{1,2,3},{4,5,6}};
    struct Triple *r = t + 1;
    if ((r++)->b != 5 || r-t != 2 || r->c || (r-2)->a != 1) return 5;
    return 0;
}
int remember(void) {
    static struct Node state = {"x", 0, {{1,7}}, &counter};
    static int *value = &state.points[0].x;
    return ++*value;
}
struct Large { char pad[5001]; int value; };
struct Large big[3];
int large(void) {
    struct Large *p = big;
    (++p)->value = 57;
    p++;
    p[-1].value++;
    if (p - big != 2 || (--p)->value != 58) return 0;
    return sizeof big[0];
}
""")
    # An unrelated translation unit reuses the tag with a different size.
    other = source("other.c", "struct Node {char q[3];}; int other_size(){return sizeof(struct Node);}")
    harness = source("check_records.c", r"""
#include <stddef.h>
#include <stdint.h>
#include <string.h>
#include "records.h"
extern const struct Link links[];
extern struct Node empty[5];
extern int *xptr, *bin, sizes[];
int counter = 41;
int calls;
int change(struct Node *, int), local(struct Node *, int), step(struct Point *);
int remember(void), large(void), other_size(void);
struct Node *choose(struct Node *p) { ++calls; return p; }
int inspect(struct Node *p, struct Point *point, int *bin, char *flag) {
    if ((uintptr_t)p % _Alignof(struct Node)) return 1;
    if ((char *)point - (char *)p != offsetof(struct Node,points[1])) return 2;
    if ((char *)bin - (char *)p != offsetof(struct Node,bins[2])) return 3;
    if (flag - (char *)p != offsetof(struct Node,flag)) return 4;
    return 0;
}
int main(void) {
    if (sizes[0] != sizeof(struct Point) || sizes[1] != sizeof nodes ||
        sizes[2] != sizeof nodes[0].points || sizes[3] != sizeof(int)) return 1;
    if (nodes[0].next != nodes+1 || nodes[1].next != nodes+2 || nodes[2].next) return 2;
    if (memcmp(nodes[0].name,"a\0b\0",5) || memcmp(nodes[1].name,"betas",5)) return 3;
    if (xptr != &nodes[1].points[0].x || *xptr != 17 || bin != &nodes[0].bins[1]) return 4;
    if (links[1].node != nodes+2 || strcmp(links[0].label,"start") || strcmp(links[1].label,"end")) return 5;
    if (empty[4].bins[1] || nodes[1].points[1].tail || nodes[0].points[0].mark != -1) return 6;
    if (change(nodes,0) || nodes[0].points[0].x != 30 || nodes[1].flag != 'c') return 7;
    if (counter != 42 || nodes[0].bins[2] != 42 || calls != 1) return 8;
    struct Node out;
    if (local(&out,29) || calls != 1 || strcmp(out.name,"two") || out.bins[1] != 10 || out.next) return 9;
    struct Point points[4] = {{1,11},{2,22},{3,33},{4,44}};
    if (step(points) || remember() != 8 || remember() != 9 || other_size() != 3) return 10;
    if (large() != 5008) return 11;
    return 0;
}
""")
    files = [data, use, other]
    run(*CC, "-c", "--repeat", "2", *files)
    objects = [p.with_suffix(".o") for p in files]
    original = [o.read_bytes() for o in objects]
    run(*CC, "-c", "--batch-size", "1", *reversed(files))
    assert original == [o.read_bytes() for o in objects]
    for providers in [objects, [data, *objects[1:]], [objects[0], use, other], files]:
        run(*CLANG, harness, *providers, "-o", "record_check")
        run("./record_check")
    print("ok   struct layouts, nested initializers, member addresses, copies and Clang interoperability")


def bitfields():
    unit = source("packed.c", r"""
#include <stdio.h>
enum { LEN=5 };
struct S { char head; unsigned x:3; int y:LEN; unsigned z:10; int :0; short tail; };
typedef struct { unsigned a:1,b:3; int c:4; int d:5; _Bool e:1; } Tiny;
struct Wide { unsigned long lo:3; long hi:61; char other; unsigned long all:64; };
struct S glob={.head=9,.x=1,.y=-7,.z=777,.tail=-123,.x=6};
Tiny tiny={.a=1,.c=-8,.b=7,.e=1,.d=-9};
struct Wide big={3,-111111111111111L,55,0xcdef123456789abcUL};
void show(struct S a,Tiny b,struct Wide c){
    printf("%lu %lu %lu %d %d %d %d %d\n",sizeof a,sizeof b,sizeof c,a.head,a.x,a.y,a.z,a.tail);
    printf("%d %d %d %d %d %d %ld %d %lx\n",b.a,b.b,b.c,b.d,b.e,c.lo,c.hi,c.other,c.all);
}
int main(void){
    struct S s={9,6,-7,777,-123};
    Tiny t={.b=7,.d=-9,.c=-8,.e=1,.a=1};
    struct Wide w={.all=0xcdef123456789abcUL,.hi=-111111111111111L,.other=55,.lo=3};
    show(glob,tiny,big);show(s,t,w);
    int val=++s.x;
    int n=s.y++;
    int v=(s.z+=567);
    int m=(s.y=19);
    int q=t.e--;
    int z=++t.a;
    w.hi-=789;
    w.all+=777;
    printf("%d %d %d %d %d %d\n",val,n,v,m,q,z);
    show(s,t,w);
    unsigned counter=0;
    Tiny a[3]={{1,4,-6,2,1},{.a=1},{.c=-1}};
    int r=a[counter++].c+=7;
    int x=a[counter++].b++;
    int y=(a[counter].c=14);
    printf("%u %d %d %d %d %d %d %d\n",counter,r,x,y,a[0].c,a[1].b,a[2].c,(t.b-12)<0);
    return 0;
}
""")
    run(*CC, "--repeat", "2", unit, "-o", "packed")
    run(*CLANG, "-O2", unit, "-o", "packed_ref")
    assert run("./packed").stdout == run("./packed_ref").stdout
    print("ok   signed and unsigned bit-field updates, promotions, truncation and single evaluation")


def bitfield_layouts():
    # Mix unit sizes, unnamed gaps and zero-width separators. A Clang
    # caller independently checks the fields of MetalC's static objects
    # and returned records, and supplies its own records for reading.
    rng = random.Random(20261230)
    kinds = [("signed char",8), ("unsigned char",8), ("short",16),
             ("unsigned short",16), ("int",32), ("unsigned",32),
             ("long",64), ("unsigned long",64), ("_Bool",1)]
    for group in range(6):
        header, unit, driver = "", '#include "fields.h"\n', '#include "fields.h"\n#include <stdio.h>\n'
        checks = []
        for j in range(64):
            n = group*64+j
            if group >= 4:
                header += f"#pragma pack({[1, 2, 4, 8, 16][j % 5]})\n"
            prefix = "__attribute__((packed)) " if group == 2 else ""
            suffix = " __attribute__((__packed__))" if group == 3 else ""
            header += f"struct {prefix}B{n} {{ char lead;\n"
            header += " " * ((n - len(header)) % 128)
            names = ["lead"]
            for k in range(9):
                t, limit = rng.choice(kinds)
                if k == 0:
                    t, limit = ("long" if group % 2 else "unsigned long"), 64
                    width = j+1
                else:
                    width = rng.randint(1, limit)
                if k in (2, 5):
                    pad, size = rng.choice(kinds[:-1])
                    header += f"{pad} :{rng.choice((0,rng.randrange(1,size+1)))};\n"
                if k == 4:
                    header += "short middle;\n"
                    names.append("middle")
                header += f"{t} f{k}:{width};\n"
                names.append(f"f{k}")
            names.append("tail")
            header += f"char tail; }}{suffix};\nextern struct B{n} stored{n};\n"
            header += f"struct B{n} make{n}(unsigned long);\nunsigned long read{n}(struct B{n});\n"
            header += f"void change{n}(volatile struct B{n} *, unsigned long);\n"
            fields = names[:]
            rng.shuffle(fields)
            values = [f".{field}=0x{rng.getrandbits(64):x}UL" for field in fields[:-2]]
            values.append(f".{fields[0]}=7")
            init = "{" + ",".join(values) + "}"
            unit += f"struct B{n} stored{n}={init};\n"
            unit += f"struct B{n} make{n}(unsigned long x){{struct B{n} t={init};"
            for field in fields[:6]:
                unit += f"t.{field}=(x>>{rng.randrange(32)})+{rng.randrange(100)};"
            unit += "return t;}\n"
            unit += f"void change{n}(volatile struct B{n} *p, unsigned long x){{"
            for field in fields[4:]:
                unit += f"p->{field}^=x>>{rng.randrange(32)};"
            unit += "}\n"
            body = "unsigned long h=sizeof t;"
            for name in names:
                body += f"h=h*33+(unsigned long)t.{name};"
            body += "return h;}\n"
            unit += f"unsigned long read{n}(struct B{n} t){{" + body
            driver += f"static unsigned long hash{n}(struct B{n} t){{" + body
            driver += f"void verify{n}(void){{struct B{n} a={init}, b=make{n}(0xf31387182fc0e114UL);"
            driver += f'printf("%lu %lu %lu %lu ",read{n}(a),hash{n}(stored{n}),read{n}(b),hash{n}(b));'
            driver += f"change{n}(&a,0x2307abcd345987abUL);"
            driver += f'printf("%lu %lu\\n",hash{n}(a),read{n}(a));}}\n'
            checks.append(f"verify{n}();")
        if group >= 4:
            header += "#pragma pack()\n"
        source("fields.h", header)
        values = source("fields.c", unit)
        main = source("field_driver.c", driver+"int main(void){"+"".join(checks)+"return 0;}\n")
        run(*CC, "-c", values, main)
        run(*CLANG, values, main, "-o", "fields_ref")
        expected = run("./fields_ref").stdout.splitlines()
        for a, b in [("fields.o", main), (values, "field_driver.o"), ("fields.o", "field_driver.o")]:
            run(*CLANG, a, b, "-o", "fields")
            result = run("./fields").stdout.splitlines()
            assert len(result) == len(expected) == 64
            for i, pair in enumerate(zip(result, expected)):
                assert pair[0] == pair[1], (64*group+i, a, b, pair)
    print("ok   384 natural, packed and pragma-controlled bit-field records, widths 1–64, mixed Clang calls")


def crossing_fields():
    # All 28 ways for a field of up to 64 bits to occupy nine bytes.
    # Put each object at both ends of a page with inaccessible neighbors.
    header, body, checks = [], [], []
    for signed in (False, True):
        for low in range(1, 8):
            for width in range(65-low, 65):
                n = len(header)
                typ = "long" if signed else "unsigned long"
                name = f"struct Wide{n}"
                high = 72 - low - width
                value = "-0x12345678abcdefL" if signed else hex((1 << width) - 37) + "UL"
                init = "{.h=%d,.v=%s,.l=%d}" % ((1 << high) - 1, value, (1 << low) - 1)
                header.append(f"""
struct __attribute__((packed)) Wide{n} {{ unsigned l:{low}; {typ} v:{width}; unsigned h:{high}; }};
extern {name} global{n};
{name} local{n}(void);
unsigned long mutate{n}(volatile {name} *, {typ});
""")
                body.append(f"""
{name} global{n} = {init};
{name} local{n}(void) {{ {name} t = {init}; return t; }}
unsigned long mutate{n}(volatile {name} *p, {typ} value) {{
    unsigned long x=p->v++;
    unsigned long y=--p->v;
    unsigned long z=(p->v=value);
    p->v ^= 0x334455;
    return x*3+y*5+z*7+(unsigned long)p->v;
}}
""")
                checks.append(f"""
    {{
        {name} original={init}, copy=local{n}();
        assert(sizeof(original)==9 && !memcmp(&original,&global{n},9) && !memcmp(&original,&copy,9));
        {name} *p=({name}*)bytes;
        memcpy(p,&original,9);
        unsigned long x=copy.v++;
        unsigned long y=--copy.v;
        {typ} v=({typ})0xfdd0db9ee011d293UL;
        unsigned long z=(copy.v=v);
        copy.v ^= 0x334455;
        unsigned long actual=mutate{n}(p,v);
        assert(actual==x*3+y*5+z*7+(unsigned long)copy.v);
        assert(!memcmp(p,&copy,9));
    }}
""")
    source("crossing.h", "".join(header))
    unit = source("crossing.c", '#include "crossing.h"\n' + "".join(body))
    driver = source("guard.c", r"""
#include <assert.h>
#include <string.h>
#include <sys/mman.h>
#include <unistd.h>
#include "crossing.h"
static void check(unsigned char *bytes) {
""" + "".join(checks) + r"""
}
int main(void) {
    size_t n=sysconf(_SC_PAGESIZE);
    unsigned char *p=mmap(0,3*n,PROT_NONE,MAP_ANON|MAP_PRIVATE,-1,0);
    assert(p!=MAP_FAILED && mprotect(p+n,n,PROT_READ|PROT_WRITE)==0);
    check(p+n);
    check(p+2*n-9);
    return munmap(p,3*n);
}
""")
    run(*CLANG, "-D_DARWIN_C_SOURCE", "-c", driver)
    for flags in (["-O0"], ["-O1", "-g"]):
        run(*CC, *flags, "-c", unit)
        run(*CLANG, "guard.o", "crossing.o", "-o", "guard")
        run("./guard")
    print("ok   56 signed and unsigned nine-byte bit-fields at both boundaries of a guarded page")


def packed_records():
    source("packed.h", r"""
#include <stddef.h>
#define P __attribute__((__packed__))
#define A(n) __attribute__((aligned(n)))
struct Part { char id; int value; };
struct Wire;
typedef struct P Wire {
    char tag;
    long total;
    struct Part nested;
    double measure;
    unsigned short words[3];
    char end;
} Wire;
typedef union { int x; unsigned char bytes[5]; } P Bytes;
typedef struct { float one, two, three; } P Triple;
struct Members { char tag; int a P; long b P A(2); double c; };
struct P A(8) Tight { char c; int i; short n; };
struct Bits { char x; unsigned a:5; unsigned long b:64 P; unsigned c:3; unsigned :0; char t; };
struct P Anonymous { char c; union P { struct P { char type; int data; }; long bits; }; };
struct P Tail { char n; unsigned short sizes[]; };
struct P Node { char tag; int *ptr; };
struct P Locked { char c; _Alignas(8) _Atomic(int) ready; };
extern int counter;
extern Wire global;
extern struct Node link;
extern struct Bits stored;
extern struct Anonymous named;
Wire update(Wire, Bytes, Triple);
Triple add(Triple, Triple);
long run(int,int,int,int,int,int,int,int,char,Bytes,struct Tight,Wire,long);
_Static_assert(sizeof(Wire)==32 && _Alignof(Wire)==1, "wire layout");
_Static_assert(offsetof(Wire,nested.value)==13 && offsetof(Wire,measure)==17, "nested");
_Static_assert(sizeof(Bytes)==5 && _Alignof(Bytes)==1, "union");
_Static_assert(sizeof(Triple)==12 && _Alignof(Triple)==1, "hfa");
_Static_assert(offsetof(struct Members,a)==1 && offsetof(struct Members,b)==6, "member layout");
_Static_assert(sizeof(struct Members)==24 && _Alignof(struct Members)==8, "remaining alignment");
_Static_assert(sizeof(struct Tight)==8 && _Alignof(struct Tight)==8 && offsetof(struct Tight,i)==1,"combined");
_Static_assert(sizeof(struct Anonymous)==9 && offsetof(struct Anonymous,data)==2, "anonymous");
_Static_assert(sizeof(struct Tail)==1 && offsetof(struct Tail,sizes)==1, "flexible");
_Static_assert(sizeof(struct Locked)==16 && offsetof(struct Locked,ready)==8, "aligned atomic");
""")
    impl = source("wire.c", r"""
#include "packed.h"
int counter=54;
Wire global={9,823,{'x',-31},2.75,{71,32,11},10};
struct Node link={9,&counter};
struct Anonymous named={.c=1,.type=8,.data=401};
struct Bits stored={34,19,0xaef121451c873245UL,3,11};
Wire update(Wire w, Bytes b, Triple t){
    w.tag+=b.bytes[4];
    w.total+=w.nested.value;
    w.nested.value=(int)(w.measure+t.one);
    w.measure+=t.two;
    w.words[2]+=2;
    ++*link.ptr;
    return w;
}
Triple add(Triple x, Triple y) {
    Triple t={x.one+y.one,x.two+y.two,x.three+y.three};
    return t;
}
long run(int a,int b,int c,int d,int e,int f,int g,int h,char i,Bytes j,struct Tight k,Wire w,long end){
    return a+b+c+d+e+f+g+h+i+j.bytes[4]*7+k.i*11+w.total+end;
}
""")
    main = source("wire_main.c", r"""
#include "packed.h"
#include <assert.h>
int main(void){
    Bytes b={.bytes={1,2,3,4,5}};
    Triple t={1.5,1.25,4}, r=add(t,t);
    Wire w=update(global,b,t);
    struct Tight k={1,3,2};
    assert(w.tag==14 && w.total==792 && w.measure==4 && w.words[2]==13 && w.end==10);
    assert(w.nested.value==4 && global.nested.value==-31 && global.measure==2.75);
    assert(counter==55 && link.tag==9 && link.ptr==&counter);
    assert(named.c==1 && named.type==8 && named.data==401 && named.bits==0x19108);
    assert(stored.x==34 && stored.a==19 && stored.b==0xaef121451c873245UL && stored.c==3 && stored.t==11);
    assert(r.one==3 && r.two==2.5 && r.three==8);
    assert(run(1,2,3,4,5,6,7,8,9,b,k,w,19)==924);
    return 0;
}
""")
    for cc in (CC+["-O0"], CC+["-O1", "-g"]):
        run(*cc, "-c", impl, main)
        for left, right in (("wire.o", main), (impl, "wire_main.o"), ("wire.o", "wire_main.o")):
            run(*CLANG, left, right, "-Wl,-no_fixup_chains", "-o", "wire")
            run("./wire")
    # ld requires naturally aligned sites for chained pointers. The driver
    # knows which source files produced an unaligned relocation even when
    # a later batch contains only normally aligned objects.
    run(*CC, "--batch-size", "1", impl, main, "-o", "wire")
    run("./wire")
    run(*CC, "-Wl,-no_fixup_chains", "wire.o", "wire_main.o", "-o", "wire")
    run("./wire")
    run(*CC, "-Wl,-no_fixup_chains", "-c", main, fails=True)
    offsets = source("strides.c", """
struct __attribute__((packed)) Link { int id; int *ptr; };
static int a=66, b=13;
static struct Link entries[2]={{2,&a},{4,&b}};
int main(void){ return *entries[0].ptr-entries[0].id + *entries[1].ptr-entries[1].id != 73; }
""")
    run(*CC, offsets, "-o", "strides")
    run("./strides")
    for text in ("int x P;", "struct P Missing;", "struct P X { char pad; _Atomic(int) a; };",
                 "struct Inner{_Atomic(long) n;};struct P X{char p;struct Inner sub;};",
                 "struct X{int a __attribute__((packed(1)));};",
                 "struct P X{char c; _Alignas(2) int v;};"):
        unit = source("bad-pack.c", "#define P __attribute__((packed))\n"+text)
        run(*CC, "-c", unit, fails=True)
    print("ok   packed members, nested structs, arrays, relocations, stack arguments and HFA results")


def packing_state():
    # Pragma state survives a prefix cloned to another unit. Each file
    # then pops and pushes independently, even after output growth.
    source("shared-pack.h", r"""
#pragma pack(push, 2)
#if 0
#pragma pack(8)
#endif
#define PACK_OP(x) _Pragma(#x)
typedef struct { char c; int n; } Pair;
#pragma pack(push)
#pragma pack(1)
struct Shared { char c; long n; };
""")
    a = source("pack-a.c", r"""
#include "shared-pack.h"
#include <stddef.h>
_Static_assert(sizeof(Pair)==6 && _Alignof(Pair)==2, "pair");
_Static_assert(sizeof(struct Shared)==9, "shared");
PACK_OP(pack(pop))
struct Restored { char c; int n; };
_Static_assert(offsetof(struct Restored, n)==2, "first pop");
#pragma pack(push, 4)
struct Four { char c; long n; };
_Static_assert(sizeof(struct Four)==12 && _Alignof(struct Four)==4, "new top");
#pragma pack(pop)
#pragma pack(pop)
struct Normal { char c; long n; };
_Static_assert(sizeof(struct Normal)==16, "second pop");
int second(void);
int main(void){
    _Pragma("pack(push, 1)")
    struct Local { char c; int value; } item={'a',11};
    _Pragma("pack(pop)")
    return second()!=1 || sizeof(item)!=5 || item.value!=11;
}
""")
    b = source("pack-b.c", r"""
#include "shared-pack.h"
struct One { char lead; double d; };
#pragma pack()
struct Natural { char lead; double d; };
#pragma pack(pop)
struct Again { char lead; double d; };
_Pragma("pack(pop)")
int second(void) {
    return sizeof(struct One)==9 && sizeof(struct Natural)==16 && sizeof(struct Again)==10;
}
""")
    run(*CLANG, a, b, "-o", "ref-state")
    run("./ref-state")
    for flags in ([], ["--no-share-headers"]):
        stats = run(*CC, *flags, "--stats", "--repeat", "2", a, b, "-o", "pack-state").stderr
        assert ("1 header copy" in stats) == (not flags), stats
        run("./pack-state")
    expanded = []
    for unit in (a,b):
        out = run(*CC, "-E", unit).stdout
        expanded.append(source("expanded-" + str(unit), out))
    for compiler in (CC, CLANG):
        run(*compiler, *expanded, "-o", "pack-state")
        run("./pack-state")
    # Force one or more output resizes in a file of generated markers.
    source("directives.h", ("#pragma pack(push, 1)\n_Pragma(\"pack(pop)\")\n" * 1024))
    grow = source("grow-pack.c", '#include "directives.h"\nint done;')
    result = run(*CC, "--stats", "-E", grow)
    assert result.stdout.count('_Pragma("pack(1)")')==1024
    assert result.stdout.count('_Pragma("pack(0)")')==1024
    assert re.search(r"[1-9]\d* output resumes, 0 root replays", result.stderr), result.stderr
    too_deep = source("limit-pack.c", "#pragma pack(push)\n"*65+"int x;")
    run(*CC, "-E", too_deep, fails=True)
    for pragma in ("pack(3)", "pack(32)", "pack(push,)", "pack(pop)", "pack(1) extra"):
        unit = source("invalid-pack.c", "#pragma " + pragma + "\nint x;")
        run(*CC, "-c", unit, fails=True)
    print("ok   pragma pack across shared headers, state restoration and preprocessed source")


def record_layouts():
    # Embed each tag after a byte so the offset of row[0] exposes alignment.
    # Two batches reach the per-unit cap of 128 tags, with different layouts.
    orders = list(permutations(("char c;", "int x;", "int *p;", "char a[3];")))
    files, declarations, checks = [], [], []
    for start in (0, 64):
        body = ""
        for n in range(start, start + 64):
            tag = f"struct R{n}"
            wrapper = f"struct W{n}"
            spec = (f"{tag} {{" + "".join(orders[n % len(orders)]) + "};"
                    f"{wrapper} {{char lead; {tag} row[2];}};\n")
            prototype = f"int match{n}({wrapper} *v,int size,char *c,int *x,int **p,char *a)"
            declarations.append(spec + prototype + ";")
            body += " " * ((n - len(body)) % 128)
            body += spec + prototype + "{return sizeof(*v)==size && &v"
            body += " " * ((n - len(body)) % 128)
            body += "->row[1].c==c && &v->row[1].x==x && &v->row[1].p==p && v->row[1].a==a;}\n"
            checks.append(f"{{{wrapper} v; {tag} *r=&v.row[1];"
                          f"if(!match{n}(&v,sizeof v,&r->c,&r->x,&r->p,r->a))return {n+1};}}")
        files.append(source(f"layout{start}.c", body))
    harness = source("offsets.c", "\n".join(declarations + ["int main(void){"] + checks + ["return 0;}"]))
    run(*CC, "-c", *files)
    run(*CLANG, harness, *(path.with_suffix(".o") for path in files), "-o", "offsets")
    run("./offsets")
    print("ok   128 struct layouts across chunk offsets and all 24 field orders match Clang")


def flexible_arrays():
    source("packet.h", r"""#include <stddef.h>
struct Packet { unsigned long tag; unsigned char marker; unsigned short data[]; };
struct Matrix { int n; double a[][3]; };
struct Floats { float first; float more[]; };
struct Blob { unsigned long id[3]; char text[]; };
union Value { struct Packet p; struct Floats f; long align; };
struct Packet edit(struct Packet);
struct Floats inc(struct Floats, float);
struct Blob shift(struct Blob);
double total(const struct Matrix *);
int fill(struct Packet *, int);
""")
    lib = source("packet.c", r"""#include "packet.h"
struct Packet edit(struct Packet p) { ++p.tag; p.marker+=4; return p; }
struct Floats inc(struct Floats p, float step) { p.first+=step; return p; }
struct Blob shift(struct Blob b) { b.id[1]+=b.id[2]; return b; }
double total(const struct Matrix *m) {
    double sum=0;
    for (int i=0;i<m->n;i++) sum+=m->a[i][1]+m->a[i][2];
    return sum;
}
int fill(struct Packet *p, int n) {
    unsigned short (*v)[]=&p->data;
    for (int i=0;i<n;i++) (*v)[i]=p->marker+i*5;
    return (char *)&(*v)[n-1]-(char *)p;
}
""")
    caller = source("packet-main.c", r"""#include "packet.h"
#include <stdio.h>
#include <stdlib.h>
static struct Packet initial={.tag=37,.marker=5};
static union Value u={.p={40,3}};
int main(void) {
    struct Packet *p=malloc(sizeof(*p)+19*sizeof(p->data[0]));
    struct Matrix *m=malloc(sizeof(*m)+5*sizeof(m->a[0]));
    if (!p || !m) return 1;
    *p=initial;
    if (fill(p,19)!=offsetof(struct Packet,data[18]) || p->data[18]!=95) return 2;
    struct Packet v=edit(*p);
    if (v.tag!=38 || v.marker!=9 || p->marker!=5 || u.p.tag!=40) return 3;
    struct Floats f={0.75f};
    if (inc(f,0.5f).first!=1.25f) return 4;
    struct Blob b={{7,8,9}};
    if (shift(b).id[1]!=17 || b.id[1]!=8) return 5;
    m->n=5;
    for (int i=0;i<m->n;i++) for (int j=0;j<3;j++) m->a[i][j]=i*3+j;
    if (total(m)!=75) return 6;
    printf("%zu %zu %zu %zu %zu %zu %zu %zu %zu %zu\n",
        sizeof(*p),offsetof(struct Packet,data),sizeof(p->data[0]),sizeof(*m),sizeof(m->a[0]),
        offsetof(struct Matrix,a[2][1]),_Alignof(struct Matrix),sizeof(f),sizeof(b),sizeof(u));
    free(p); free(m);
    return 0;
}
""")
    for name, cc in (("native", CLANG), ("plain", [*CC, "-O0"]), ("opt", CC)):
        for unit in (caller, lib):
            run(*cc, "-c", unit, "-o", f"{name}-{unit.stem}.o")
    expected = None
    for client in ("native", "plain", "opt"):
        for library in ("native", "plain", "opt"):
            run(*CLANG, f"{client}-packet-main.o", f"{library}-packet.o", "-o", "packet")
            result = run("./packet").stdout
            if expected is None:
                expected = result
            assert result == expected
    print("ok   flexible arrays, trailing padding, row strides, union layout and Clang aggregate ABI")


def record_abi():
    # Exercise every partial register width and both sides of the 16-byte
    # boundary. Larger inputs also force stack adjustments beyond 12 bits.
    sizes = [*range(1, 18), 24, 31, 4097, 65535, 65536, 131079]
    shared, functions, oracle, checks = [], [], [], []
    for n in sizes:
        tag = f"struct Bytes{n}"
        shared.append(f"""
{tag} {{ char a[{n}]; }};
{tag} read{n}(const {tag} *p);
{tag} edit{n}({tag} t, int delta);
{tag} forward{n}(const {tag} *p);
{tag} external{n}({tag} t, int delta);
""")
        functions.append(f"""
{tag} read{n}(const {tag} *p) {{ return *p; }}
{tag} edit{n}({tag} t, int delta) {{
    t.a[0] += delta;
    t.a[{n-1}] -= 2;
    return t;
}}
{tag} forward{n}(const {tag} *p) {{ return external{n}(*p, 7); }}
""")
        oracle.append(f"""
{tag} external{n}({tag} t, int delta) {{
    t.a[0] += delta;
    t.a[{n-1}] -= 2;
    return t;
}}
""")
        checks.append(f"""
    {{
        const {tag} *p = (const {tag} *)(end - {n});
        {tag} a = read{n}(p);
        if (memcmp(&a, p, {n})) return 1;
        {tag} expected = external{n}(a, 7);
        {tag} edited = edit{n}(a, 7);
        if (memcmp(&edited, &expected, {n}) || memcmp(&a, p, {n})) return 2;
        {tag} b = forward{n}(p);
        if (memcmp(&b, &expected, {n}) || memcmp(&a, p, {n})) return 3;
    }}
""")
    source("bytes.h", "".join(shared))
    code = source("bytes.c", '#include "bytes.h"\n' + "".join(functions))
    harness = source("byte_check.c", r"""
#define _DARWIN_C_SOURCE
#include <sys/mman.h>
#include <unistd.h>
#include <string.h>
#include "bytes.h"
""" + "".join(oracle) + r"""
int main(void) {
    size_t page = getpagesize(), len = (131079 + page - 1) / page * page;
    char *base = mmap(0, len + page, PROT_READ | PROT_WRITE, MAP_PRIVATE | MAP_ANON, -1, 0);
    if (base == MAP_FAILED) return 10;
    char *end = base + len;
    for (size_t i = 0; i < len; ++i) base[i] = (i % 183) - 91;
    if (mprotect(base, len, PROT_READ) || mprotect(end, page, PROT_NONE)) return 11;
""" + "".join(checks) + """
    return munmap(base, len + page);
}
""")
    run(*CC, "-c", code)
    for opt in ["-O0", "-O2"]:
        run(*CLANG, opt, harness, "bytes.o", "-o", "byte_check")
        run("./byte_check")
    print(f"ok   {len(sizes)} by-value struct sizes from 1 to {sizes[-1]} bytes, guard pages and Clang calls")
