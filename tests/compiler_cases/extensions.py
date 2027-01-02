from pathlib import Path

from .harness import CC, CLANG, ROOT, run, source


def gnu_expressions():
    choices = source("choose.c", r"""#include <stdio.h>
#define T __builtin_types_compatible_p
#define C __builtin_choose_expr
int bad(void);
typedef int A[3][4]; typedef long I;
enum Foo{F=9}; enum Bar{B=7}; struct S{int i;};
enum E { X=T(I,long), Y=C(X,9,0), Z=T(A,int[3][4]), W=C(T(int,unsigned),0,F) };
int selected=C(sizeof(void*)==8,C(T(int,signed),5,6),bad());
_Static_assert(C(T(A,int[][4]),1,bad()),"");
int main(void) {
 int a=5,b=1;
 C(1,a,b)=23; C(0,a,b)+=4;
 C(1,(a++,b++),bad());
 printf("%d %d %d %d %d %d %d %d\n",X,Y,Z,W,a,b,selected,C(T(int,signed int),8,(bad(),3)));
 printf("%d %d %d %d %d %d %d %d\n",T(int, signed int),T(long,int),T(enum Foo,unsigned),T(enum Foo,enum Bar),T(_Atomic int, int),T(const int *,int *),T(const int, int),T(void,void));
 printf("%d %d %d %d %d %d %d %d\n",T(const int [2],int [2]),T(int[],int[2]),T(A,int[2+1][4]),T(A,int[3][2]),T(int * const,int*), T(unsigned long,unsigned long long),T(char,signed char),T(struct S,const struct S));
 return 0;
}
""")
    constants = source("probe.c", r"""#include <stdio.h>
#define C __builtin_choose_expr
#define P __builtin_constant_p
int bad(void); extern int ext;
enum E { X=P(1+2), Y=P(2.0), Z=P(1?8:1/0), W=P(ext), V=P(sizeof(int)), U=P("str") };
static int selected=C(P(3u*4),C(P("yes"),6,7),bad());
int f(int x) {
  if(!P(3+5)) return bad();
  if(P(x))return bad();
  if(P(x++))return bad();
  if(!P((int)3.9))return bad();
  int res=P(1+4) ? 9 : bad();
  int inc=C(P(x),bad(),(x++));
  printf("%d %d %d %d %d %d %d %d %d %d\n",X,Y,Z,W,V,U,res,inc,x,selected);
  printf("%d %d %d %d %d %d %d %d %d\n", P(x+1),P((x+=1)),P(bad()),P(sizeof x),P("abc"),P((void*)0),P(3.14),P(1/0),P(__builtin_popcount(3)));
  return 0;
}
int main(void){return f(7);}
""")
    inferred = source("inferred.c", r"""#include <stdio.h>
struct S{long n,x,y;};
int inc(int n){return n+1;}
struct S init(int x){return (struct S){x,x+1,x+2};}
int main(void){
    const unsigned char x=191;
    { __auto_type y = x; ++y; printf("%d %zu\n",y,sizeof(y)); }
    __auto_type p = &x;
    __auto_type f = inc;
    int a[3]={5,6,7};
    __auto_type b = a;
    __auto_type s = init(f(4));
    __auto_type t = s;
    ++s.x;
    __auto_type real=3.5;
    __auto_type str="text";
    for (__auto_type i=0; i<3; i++) b[i]+=i;
    printf("%d %d %d %ld %ld %ld %.2f %s\n",*p,b[0],a[2],s.x,t.x,t.y,real,str);
    return 0;
}
""")
    for unit in (choices, constants, inferred):
        run(*CLANG, "-std=gnu99", unit, "-o", "gnu-clang")
        expected = run("./gnu-clang").stdout
        for opt in ("-O0", "-O1"):
            run(*CC, "-std=gnu99", opt, "-c", unit, "-o", "query.o")
            assert "_bad" not in run("xcrun", "nm", "-uj", "query.o").stdout
            run(*CLANG, "query.o", "-o", "query")
            assert run("./query").stdout == expected
    # GCC delays publishing the name until after the initializer.
    shadow = source("shadow-auto.c", "int main(){int x=7;{__auto_type x=x+2; if(x!=9)return 1;}return x!=7;}")
    run(*CC, "-std=gnu99", shadow, "-o", "shadow")
    run("./shadow")
    for code in ("__auto_type x;", "__auto_type x=1,y=2;", "__auto_type *p=&a;",
                 "__auto_type v=(void)1;", "__auto_type f=a.m;"):
        invalid = source("auto-bad.c", "struct A{unsigned m:3;}; void f(){struct A a={0};"+code+"}")
        assert "__auto_type" in run(*CC, "-std=gnu99", "-c", invalid, fails=True).stderr
    print("ok   type compatibility, constant probes, selected lvalues and single-evaluation local type inference")


def type_queries():
    unit = ROOT / "tests/type_queries.c"
    expected = []
    for n in range(5, 69):
        row = (n + 1) * 2
        fresh = (n + 1) * (n + 2) * 2
        expected.append((n, n+2, n+3, n*row, n*row, row, 4, row, 0, 3*row, row, 8, fresh,
                         n+6, n+4, n+1, n+1, 8, 120))
    for tool in (CLANG, CLANG + ["-O2"], CC + ["-O0"], CC + ["-O1", "-g"]):
        run(*tool, "-std=gnu99", "-c", unit, "-o", "type-query.o")
        imports = run("xcrun", "nm", "-uj", "type-query.o").stdout.splitlines()
        assert not {"_probe", "_packet", "_unavailable"}.intersection(imports), imports
        run(*CLANG, "type-query.o", "-o", "type-query")
        actual = [tuple(map(int, line.split())) for line in run("./type-query").stdout.splitlines()]
        assert actual == expected, actual[:3]
    run("xcrun", "dwarfdump", "--verify", "type-query.o")

    # Exercise independent header and body workers at every chunk offset.
    # Nonvariable queries must produce exactly the same object as the
    # corresponding explicit declarations, even without IR optimization.
    probes, plain = "", ""
    for n in range(128):
        name = f"value{n}"
        probes += " " * ((n - len(probes)) % 128) + f"typeof((long){n}) "
        prefix = f"{name}={n}; long f{n}(int k){{"
        probes += prefix
        plain += "long " + prefix
        probes += " " * ((127 - n - len(probes)) % 128)
        probes += f"typedef __typeof__({name}) T; typeof((T*)0) p=&{name}; typeof(*p++) x=k;"
        plain += f"typedef long T; T *p=&{name}; long x=k;"
        suffix = "return x+*p;}\n"
        probes += suffix
        plain += suffix
    files = source("type-probes.c", probes), source("type-direct.c", plain)
    for opt in ("-O0", "-O1"):
        run(*CC, "-std=gnu99", opt, "-c", *files)
        assert Path("type-probes.o").read_bytes() == Path("type-direct.o").read_bytes()

    # The underscored keywords work in both modes. In C99 mode both
    # unprefixed spellings still belong to the ordinary namespace.
    run(*CC, "-std=c99", source("query-names.c", """
int main(void) {
    int typeof=2, typeof_unqual=3;
    __typeof__(typeof) a=typeof;
    __typeof_unqual__(const int) b=typeof_unqual;
    return a+b!=5;
}
"""), "-o", "query-names")
    run("./query-names")
    # The composite pointer needs a different dimension from each arm.
    nested = source("type-nested.c", """
typedef int Open[], Closed[7];
int sizes(int c, Open *(*p)[4], Closed *(*q)[]) {
    typeof(c ? p : q) r;
    typeof(c ? q : p) s;
    _Static_assert(sizeof *r == 32 && sizeof *s == 32, "outer");
    _Static_assert(sizeof *(*r)[0] == 28 && sizeof *(*s)[0] == 28, "inner");
    return sizeof *r + sizeof *(*s)[0];
}
int main(void) { return sizes(1,0,0)!=60 || sizes(0,0,0)!=60; }
""")
    for cc in (CLANG, CC):
        run(*cc, "-std=gnu99", nested, "-o", "type-nested")
        run("./type-nested")
    for code in ("typeof() x;", "typeof(int x) y;", "typeof(int x;", "typeof(unknown) x;",
                 "typeof(w) w;", "typeof(x) z=2; z++;", "typeof(a.b) y;",
                 "typeof(int[0]) t;", "typeof(int[1.0]) t;", "typeof(1+) y;",
                 "int n=2; int v[n]; static typeof(v) s;", "static typeof(x) z[2]={1,2,3};",
                 "double d; _Alignas(1) static typeof(d) bad;"):
        bad = source("type-bad.c", "int f(){const int x=1;struct{int b:3;}a;"+code+"return x;}")
        run(*CC, "-std=gnu99", "-c", bad, fails=True)
    print("ok   typeof, qualifiers, 64 variable shapes, nested bounds and 128 byte-identical offsets")


def builtin_library_calls():
    body = r"""int main(void) {
    char a[32], b[32];
    if (__builtin_memset(a,0,sizeof(a))!=a || __builtin_memcpy(a,"dir/entry",10)!=a) return 1;
    if (__builtin_strcpy(b,a)!=b || __builtin_strcmp(a,b) || __builtin_strlen(a)!=9) return 2;
    if (__builtin_strchr(a,'/')!=a+3 || __builtin_memchr(b,'y',9)!=b+8) return 3;
    if (__builtin_memmove(a+1,a,10)!=a+1 || __builtin_memcmp(a+1,b,10)) return 4;
    if (__builtin_strncmp(a,"ddir",4) || __builtin_strcmp(a,b)>=0) return 5;
#ifdef MIXED
    if (strcmp(a,"ddir/entry") || memcmp(a+1,b,10) || strlen(b)!=9) return 6;
#endif
    return 0;
}
"""
    expected = {"_" + f for f in ("memcpy","memmove","memset","memcmp","memchr",
                                   "strlen","strcmp","strncmp","strcpy","strchr")}
    for header in ("", "#include <string.h>\n#define MIXED\n"):
        unit = source("builtin.c", header + body)
        run(*CC, "-funsigned-char", "-c", unit, "-o", "builtin.o")
        imports = run("xcrun", "nm", "-uj", "builtin.o").stdout.splitlines()
        assert sorted(imports) == sorted(expected), imports
        run(*CLANG, "builtin.o", "-o", "builtin")
        run("./builtin")
    extra = """int main(int argc, char **argv) {
    int *zero = __builtin_calloc(4, sizeof(int));
    if (!zero || zero[2]) return 1;
    __builtin_free(zero);
    int *p = __builtin_malloc(sizeof(int));
    if (!p) return 2;
    p[0] = __builtin_abs(-argc);
    int *next = __builtin_realloc(p, 2 * sizeof(int));
    if (!next || next[0] != argc) __builtin_abort();
    __builtin_free(next);
    if (__builtin_labs(-12345678901L) != 12345678901L ||
        __builtin_llabs(-98765432109LL) != 98765432109LL) return 3;
#ifdef MIXED
    if (abs(-argc) != argc) abort();
#endif
    if (argc > 1) __builtin_exit(19);
    return 0;
}
"""
    expected = {"_" + f for f in ("malloc", "calloc", "realloc", "free", "abs", "labs", "llabs", "abort", "exit")}
    for header in ("", "#include <stdlib.h>\n#define MIXED\n"):
        unit = source("stdlib-builtins.c", header + extra)
        run(*CC, "-O3", "-c", unit, "-o", "stdlib-builtins.o")
        imports = run("xcrun", "nm", "-uj", "stdlib-builtins.o").stdout.splitlines()
        assert sorted(imports) == sorted(expected), imports
        run(*CLANG, "stdlib-builtins.o", "-o", "stdlib-builtins")
        run("./stdlib-builtins")
        assert run("./stdlib-builtins", "exit", fails=True).returncode == 19
    print("ok   typed libSystem builtins, shared imports with string.h and stdlib.h and headerless calls")


def generic_selection():
    unit = source("generic.c", r"""#include <stdio.h>
#include <stdatomic.h>
typedef unsigned long Size;
typedef int (*Callback)(int);
typedef int (*ArrayPointer)[];
typedef int Row[4];
struct Count { int value; };
static int calls;
static int choose(int x) { ++calls; return x+1; }
static int unused(int x) { calls += 500; return 0; }
extern int absent(const char *);
enum { E = _Generic(2.0, float: 8, double: _Generic(1UL, default: 99, Size: 14)), F=E+3 };
struct A { int a[_Generic((char)1, char:4, default:7)]; };
static int a[4] = {_Generic(123, unsigned:0, default:6),3,5,7};
static int x = _Generic((float)1, int:33, float:_Generic('A', int:42, default:9));
static const char *t = _Generic(2, int: "yes", default: "no");
static int *p = _Generic(1, int: a + 1, default: &x);
_Static_assert(_Generic(0, int: 1, default:0), "");
_Static_assert(_Generic("str", char *:1, default:0),"");
_Static_assert(_Generic(x, int:1, default:0),"");
_Static_assert(_Generic(a, int*:1, default:0),"");
_Static_assert(_Generic(1, default:unused(2), int:11)==11, "");
#define WHICH(v) _Generic((v), char:1, unsigned char:2, unsigned short:3, int:4, unsigned:5, \
    unsigned long:6, float:7, double:8, int*:9, const int*:10, Callback:11, struct Count:12, default:13)
int main(void) {
    float local = 7;
    _Static_assert(_Generic(local,float:3,default:-2)==3,"");
    int arr[_Generic((int*)0, int*:4, default:5)];
    int v = 0;
    switch (E) {case _Generic(1, int:14): v=13;break;default:break;}
    printf("%d %d %d %d %d %d %s %zu %zu\n", E,F,a[0],x,*p,v,t,sizeof(arr),sizeof(struct A));
    const int n = 3;
    _Atomic unsigned q=0;
    struct Count obj={17};
    const int *ptr=&n;
    int *const u=&v;
    printf("%d %d %d %d %d %d %d %d %d %d %d %d %d\n",WHICH((char)2),
        WHICH((unsigned char)8),WHICH((unsigned short)2),WHICH(n),WHICH(q++),WHICH(2UL),
        WHICH(local),WHICH(local+1.0),WHICH(u),WHICH(ptr),WHICH(choose),WHICH(obj),WHICH("x"));
    _Generic((v++), int:v, default:x) += 2;
    _Generic(obj, struct Count:obj, default:((struct Count){77})).value++;
    _Generic(q, unsigned:a, int:arr)[0] += 3;
    int *out=&_Generic(0, int:obj.value, default:x);
    int z=_Generic(choose(1), default:unused, int:choose)(12);
    int y=_Generic(n, default:absent("unused"), int: n ? choose(1), choose(2) : -1);
    int s=_Generic(0, double:unused(4), int:_Generic(0, unsigned:unused(5), int:v), default:unused(3));
    int w=_Generic(&arr,ArrayPointer:15,default:16);
    Size bytes=sizeof _Generic(a, int*:a, default:t);
    Size literal=sizeof _Generic(0, int:"hello", default:"some unused string");
    int array=_Generic(a, Row:1, int*:2, default:3);
    printf("%d %d %d %d %d %d %d %d %d %zu %zu %d %d\n",v,x,*out,a[0],z,y,s,w,calls,bytes,literal,array,(int)q);
    return 0;
}
""")
    expected = ("14 17 6 42 3 13 yes 16 16\n"
                "1 2 3 4 5 6 7 8 9 10 11 12 13\n"
                "15 42 18 9 13 3 15 15 3 16 6 2 0\n")
    for compiler in (CC, [*CC, "-O0"], [*CLANG, "-std=c11"]):
        run(*compiler, unit, "-o", "generic")
        assert run("./generic").stdout == expected
    print("ok   nested generic selections preserve types, lvalues, side effects and constant expressions")


def open_rows():
    source("row.h", """typedef int (*Any)(int (*)[]);
typedef int (*Five)(int (*)[5]);
typedef Any (*OpenFactory)(int);
typedef Five (*FixedFactory)(int);
extern int values[];
extern int (*view)[];
extern Any publicFn;
Any choose(int flag);
int total(int (*)[]);""")
    p = source("factory.c", """#include "row.h"
int values[5]={1,3,5,7,9};
int (*view)[5]=&values;
int total(int (*p)[5]){int n=0;for(int j=0;j<5;j++)n+=(*p)[j];return n;}
static int last(int (*p)[5]){return (*p)[4];}
Any publicFn=total;
Any choose(int flag){return flag?total:last;}""")
    c = source("caller.c", """#include "row.h"
struct Context { Five load; OpenFactory factory; };
static int (*opaque)[]=&values;
static int table[2][5]={{1,2,3,4,5},{9,8,7,6,5}};
static int (*raw)[]=table;
static int (*full)[5]=1?&values:table;
static int get(int (*p)[]){return (*p)[1];}
static int invoke(FixedFactory f){return f(0)(table);}
int main(void) {
    int a[]={2,4,6,8,10};
    int (*open)[]=&a;
    int (*complete)[5]=view;
    int (*whole)[][5]=&table;
    struct Context c={choose(1),choose};
    FixedFactory f=c.factory;
    Any callback=c.load;
    if (sizeof *(1?open:&a)!=20 || sizeof *complete!=20) return 1;
    if (opaque!=&values || view!=full || &*view!=&values || raw!=table) return 2;
    if (total(&a)!=30 || c.load(complete)!=25 || get(raw)!=2 || (*whole)[1][1]!=8) return 3;
    if (invoke(choose)!=5 || callback(open)!=30 || f(1)(table+1)!=35) return 4;
    if (publicFn(&a)!=30 || c.factory(0)(view)!=9) return 5;
    return 0;
}""")
    for compiler, mode in ((CC, "opt"), ([*CC, "-O0"], "plain"), (CLANG, "clang")):
        run(*compiler, "-c", p, "-o", f"factory-{mode}.o")
        run(*compiler, "-c", c, "-o", f"caller-{mode}.o")
    for lib, main in (("opt", "plain"), ("plain", "opt"), ("opt", "clang"), ("clang", "opt")):
        run(*CLANG, f"factory-{lib}.o", f"caller-{main}.o", "-o", "rows")
        run("./rows")
    print("ok   pointers to unknown-length arrays, conditional bounds and nested callback factories with Clang")


def darwin_linkage():
    program = ROOT / "tests" / "darwin_runtime.c"
    for tool in (CLANG, CC, CC + ["-O0"]):
        run(*tool, "-std=gnu99", program, "-o", "darwin-runtime")
        run("./darwin-runtime")
        assert "_realpath$DARWIN_EXTSN" in run("xcrun", "nm", "-u", "darwin-runtime").stdout

    lib = source("renamed.c", '''extern int delta __asm__("Delta$raw");
int delta = 9;
int adjust(int) __asm__("_adjust$native");
int adjust(int n){return n + delta;}
int twice(int n){return 2*n;}
int less(int n){return n - 1;}
int more(int n){return n + 1;}''')
    main = source("bindings.c", '''#include <string.h>
typedef int F(int);
typedef int (*Callback)(int);
extern int imported __asm__("Delta$raw");
void report(const char *,...) __attribute__((format(__printf__, (1), (2)), unused));
__attribute__((warn_unused_result)) int call(void) {
    int plus(int) __asm__("_adjust$native");
    F twice;
    int less(int), more(int);
    void *entry = plus;
    Callback cb = entry;
    if (entry != cb || (1 ? cb : entry) != entry) return 0;
    if (strcmp(__FUNCTION__, "call") || strcmp(__func__, "call")) return 0;
    return twice(less(more(cb(imported))));
}
int main(void){return call()!=36;}''')
    for tag, tool in (("clang", CLANG), ("cmetal", CC)):
        run(*tool, "-std=gnu99", "-c", lib, "-o", tag + "-lib.o")
        run(*tool, "-std=gnu99", "-c", main, "-o", tag + "-main.o")
        names = run("xcrun", "nm", "-g", tag + "-lib.o").stdout.split()
        assert {"Delta$raw", "_adjust$native"} <= set(names), names
        assert not set(names) & {"_Delta$raw", "_adjust", "_delta"}
    for lib, main in (("clang", "cmetal"), ("cmetal", "clang"), ("cmetal", "cmetal")):
        run(*CLANG, lib + "-lib.o", main + "-main.o", "-o", "bound")
        run("./bound")
    print("ok   Darwin runtime, raw linker names, block prototypes, function names and GNU callback conversions")


def block_externs():
    provider = source("external.c", """struct Data {long n;};
const struct Data foreign={12};
int sum(int x,int y){return x+y;}
int var=6;
int data[4]={2,5,9,4};
int next[5];
int twice(int n){return n*2;}
int (*cb)(int)=twice;
int matrix[3][4]={{3},{7},{9}};""")
    caller = source("imports.c", """struct Data {long n;};
static int internal=42;
static int plus(int n) {return n+1;}
extern int next[5];
int get(void){extern const struct Data foreign;return foreign.n;}
int later(void){extern int arr[3];return sizeof arr+arr[1];}
int arr[]={7,3,5};
int read_data(void) {
    extern int data[4], var, sum(int,int);
    extern int data[];
    static const int *tail=&data[3];
    static unsigned long bytes=sizeof data;
    if(sizeof data!=16 || *tail!=4 || bytes!=16) return 0;
    return sum(data[2],var);
}
int main(void){
    int var=19;
    if(get()!=12 || read_data()!=15 || later()!=15 || sizeof arr!=12) return 1;
    {
        extern int var;
        extern int sum(int,int),(*cb)(int);
        extern int matrix[][4];
        extern int next[];
        if(cb(var)!=12 || sum(var,1)!=7 || matrix[1][0]!=7 || sizeof matrix[1]!=16 || sizeof next!=20) return 2;
        var=8;
    }
    if(var!=19 || read_data()!=17) return 3;
    extern int internal,plus(int);
    if (plus(internal)!=43) return 4;
    extern int data[];
    extern int data[4];
    if(sizeof data !=16) return 5;
    return 0;
}""")
    for cc, mode in ((CC, "opt"), ([*CC, "-O0"], "plain"), (CLANG, "clang")):
        run(*cc, "-c", provider, "-o", f"external-{mode}.o")
        run(*cc, "-c", caller, "-o", f"imports-{mode}.o")
    for lib, main in (("opt", "plain"), ("plain", "opt"), ("opt", "clang"), ("clang", "opt")):
        run(*CLANG, f"external-{lib}.o", f"imports-{main}.o", "-o", "scoped")
        run("./scoped")
    print("ok   block extern visibility, composite bounds, callbacks and shared linkage with Clang")


def anonymous_members():
    unit = source("members.c", r'''
#include <stddef.h>
#include <stdio.h>
#include <stdint.h>
typedef enum Sample Sample;
typedef Sample (*Change)(Sample *p);
struct Before { Sample *p; };
enum Sample { Red = -1, Green = 2 };
typedef enum Opaque Opaque;
static const Opaque *identity(const Opaque *p) { return p; }
typedef int Filter(int x);
typedef Filter *Callback;
typedef int Fold(Filter convert, int x);
Filter twice;
int twice(int x) { return x * 2; }
int apply(int ((*f)(int)), int x) { return f(x) + 1; }
int invoke(Filter f, int x) { return (*f)(x); }
struct Info {
    unsigned char prefix;
    union {
        uint64_t packed;
        struct {
            int x;
            union { int y; unsigned bits:13; };
        };
    };
    enum Choice { A = 5, B = A+2 } choice;
    struct { unsigned char data[4]; int end; };
};
struct Info info = { .prefix=7, .x=-10, .y=21, .choice=B, .data={1,2,3,4}, .end=-1 };
int *ptr = &info.y;
static Sample get(Sample *p) { return *p; }
static struct Info alter(struct Info in) {
    in.bits += 4; in.data[3]++; in.x -= 7;
    return in;
}
int main(void) {
    Sample s = Red;
    struct Before first = { &s };
    Callback cb = twice;
    Change read_sample = get;
    Fold *f = invoke;
    if (identity(0) || read_sample(first.p) != -1 || f(cb,3) != 6 || apply(twice,9) != 19) return 1;
    struct Info a = { .packed=UINT64_MAX, .y=-2, .choice=A, .end=9 };
    struct Info b = alter(info);
    struct Info c = { 4, {12}, B, {{1,2,3,4},5} };
    printf("%lu %lu %lu %lu %lu %lu\n", sizeof(a), _Alignof(struct Info),
           offsetof(struct Info,x), offsetof(struct Info,y), offsetof(struct Info,data[2]),
           offsetof(struct Info,end));
    printf("%d %d %d %d %d %d %d %d %d %d\n", *ptr, info.x, a.x, a.y, b.x, b.bits,
           b.data[3], b.end, c.data[0], c.end);
    return 0;
}
''')
    for cc in ([*CLANG, "-std=c11"], [*CC, "-O0"], CC):
        run(*cc, unit, "-o", "members")
        assert run("./members").stdout == "32 8 8 12 22 24\n21 -10 0 -2 -17 25 5 -1 1 5\n"
    print("ok   anonymous records, promoted designators, function typedefs and completed enum tags")


def darwin_glob():
    folder = Path("glob fixture")
    folder.mkdir()
    for name in ("one.c", "two.c", "extra.h", "ignored.txt"):
        source(folder / name, "")
    unit = source("path-match.c", r"""#include <glob.h>
#include <dirent.h>
#include <sys/stat.h>
#include <stddef.h>
#include <math.h>
#include <stdio.h>
#include <string.h>
#include <errno.h>
int main(void) {
    glob_t g = {0};
    g.gl_offs=1;
    if (glob("glob fixture/*.c",GLOB_DOOFFS,0,&g)) return 10;
    if (g.gl_pathc!=2 || g.gl_pathv[0] || g.gl_pathv[3]) return 11;
    if (glob("glob fixture/*.h",GLOB_DOOFFS|GLOB_APPEND,0,&g)) return 12;
    printf("%zu %zu %zu %zu %zu %zu %d\n",sizeof g,offsetof(glob_t,gl_flags),
           offsetof(glob_t,gl_pathv),offsetof(glob_t,gl_errfunc),offsetof(glob_t,gl_stat),g.gl_pathc,ESPIPE);
    for(size_t i=1;i<=g.gl_pathc;i++) printf("%s\n",g.gl_pathv[i]);
    globfree(&g);
    glob_t missing = {0};
    int result = glob("glob fixture/*.m",GLOB_NOESCAPE,0,&missing);
    if (result!=GLOB_NOMATCH) return 13;
    globfree(&missing);
    double constants[]={M_E,M_LOG2E,M_LOG10E,M_LN2,M_LN10,M_PI,M_PI_2,M_PI_4,M_1_PI,
                        M_2_PI,M_2_SQRTPI,M_SQRT2,M_SQRT1_2};
    for (int i=0;i<13;i++) printf("%a\n",constants[i]);
    return 0;
}
""")
    run(*CLANG, unit, "-o", "glob-sdk")
    run(*CC, unit, "-o", "glob-builtins")
    output = run("./glob-builtins").stdout
    assert output == run("./glob-sdk").stdout, output
    assert output.splitlines()[1:4] == ["glob fixture/" + name for name in ("one.c", "two.c", "extra.h")]
    print("ok   Darwin glob_t layout, glob and globfree with libSystem and 13 exact math constants")


def static_assertions():
    path = source("layout.c", r'''#include <assert.h>
#include <stdint.h>
#include <stddef.h>
struct Row { unsigned short key; _Static_assert(sizeof(int64_t)==8,"integer " "width"); long payload; };
enum { Width = 3, N = 13 };
static_assert(sizeof(struct Row) == 16 && offsetof(struct Row, payload) == 8, "row layout");
int table[N];
_Static_assert(sizeof(table)/sizeof(*table)==N, "array length");
_Static_assert((1ULL << 40), "high bit is set");
_Static_assert(1);
int main(void) {
    int row[Width];
    static_assert(sizeof(row) == Width * sizeof(int), "local array");
    { enum { N = 7 }; static_assert(N==7, "inner name"); }
    static_assert(N==13, "outer name");
    return 0;
}
''')
    source("once.h", r'''
#define NOTE(x) _Pragma(#x)
NOTE(once)
#pragma clang diagnostic push
NOTE(GCC diagnostic ignored "-Wdeprecated-declarations")
enum { Marker = 23 };
_Pragma("clang diagnostic pop")
''')
    pragmas = source("pragmas.c", r'''
#include "once.h"
#include "once.h"
int main(void) {
    NOTE(GCC diagnostic push)
    int _Pragma("message(\"layout check\")") value = Marker;
    NOTE(GCC diagnostic pop)
    return value != 23;
}
''')
    for cc in ([*CLANG, "-std=c11"], CC):
        for unit in (path, pragmas):
            run(*cc, unit, "-o", "check")
            run("./check")
    result = run(*CC, "-E", pragmas).stdout
    assert "_Pragma" not in result and result.count("enum") == 1
    print("ok   file, field and block assertions, diagnostic pragmas and macro-expanded once")


def pointer_sign_mode():
    test = source("sign.c", r'''
const unsigned char *bytes = "AB";
static unsigned *pass(int *ptr) { return ptr; }
static int f(const int *a, const char *text) { return *a + text[1]; }
int main(void) {
    int a = 5;
    unsigned *b = &a;
    signed char s = 1;
    unsigned char *q = &s;
    return f(b, bytes) != 71 || *pass(&a) != 5 || *q != 1;
}
''')
    for flags in ([], ["-Wno-pointer-sign", "-Wpointer-sign"]):
        assert "incompatible" in run(*CC, *flags, "-c", test, fails=True).stderr
    for cc in (CLANG, CC):
        run(*cc, "-Wno-pointer-sign", test, "-o", "sign")
        run("./sign")
    for decl in ("const int *a = 0; unsigned *b = a;", "long *a = 0; unsigned long long *b = a;",
                 "int **a = 0; unsigned **b = a;", "int *a = 0; unsigned char *b = a;",
                 "_Atomic int *a = 0; unsigned *b = a;", "float *a = 0; unsigned *b = a;"):
        bad = source("sign-bad.c", "void test(void) {" + decl + "}")
        assert "incompatible" in run(*CC, "-Wno-pointer-sign", "-c", bad, fails=True).stderr
    print("ok   opt-in pointer signedness conversions preserve qualifiers, rank and pointer depth")
