// Mix Clang and CMetal in both directions. A fixed integer pair spills at
// a 16-byte boundary. A floating-point pair spills by component alignment.
#include <stdalign.h>
#include <stddef.h>
#include <stdint.h>
#include <stdarg.h>

enum { ALIGN_BITS = 4 };
typedef struct { alignas(1 << ALIGN_BITS) long a; long b; } Pair;
typedef struct { alignas(Pair) double a; double b; } Hfa;
typedef struct { int before; long items[2] __attribute__((aligned(16))); char after; } Large;
typedef union { char x[19]; alignas(16) double y; } U;
typedef struct { char lead; Pair pair[2]; char tail; } Nested;
_Static_assert(sizeof(Pair) == 16 && alignof(Pair) == 16, "pair");
_Static_assert(sizeof(Hfa) == 16 && alignof(Hfa) == 16, "homogeneous pair");
_Static_assert(sizeof(Large) == 48 && offsetof(Large, items) == 16, "large");
_Static_assert(sizeof(U) == 32 && alignof(U) == 16, "union");
_Static_assert(sizeof(Nested) == 64 && offsetof(Nested, tail) == 48, "nested");
#define ALIGNED(p) (((uintptr_t)(p) & 15) == 0)

Pair swap(long, Pair, long);
Large grow(long, Pair, Large);
long stack(long,long,long,long,long,long,long,long,long,Pair,long);
double simd(double,double,double,double,double,double,double,double,double,Hfa,double);
long variadic(int,...);
int aligned(const volatile void *);
extern Pair writable;
extern const Pair ro;
extern Pair zeros[2];
extern long custom;
extern long named;
extern char small;

#ifdef PROVIDE
char small = 1;
Pair writable = {11, 19};
const Pair ro = {17, 23};
Pair zeros[2];
long custom __attribute__((section("__DATA,__fixtures"), aligned(16))) = 12;
alignas(16) long named = 37;
int aligned(const volatile void *p) { return ALIGNED(p); }

Pair swap(long l, Pair p, long r) {
    Pair out = {p.b + l, p.a + r};
    if (!aligned(&p) || !aligned(&out)) out.a = 0;
    return out;
}
Large grow(long n, Pair p, Large l) {
    if (!aligned(&p) || !aligned(&l)) l.before = -1;
    l.items[0] += p.a;
    l.items[1] += p.b + n;
    return l;
}
long stack(long a,long b,long c,long d,long e,long f,long g,long h,long i,Pair p,long j) {
    if (!aligned(&p)) return -1;
    return a+b+c+d+e+f+g+h+i+j+p.a+p.b;
}
double simd(double a,double b,double c,double d,double e,double f,double g,double h,
            double i,Hfa p,double j) {
    if (!aligned(&p)) return -1;
    return a+b+c+d+e+f+g+h+i+j+p.a+p.b;
}
long variadic(int n,...) {
    va_list args;
    va_start(args,n);
    long first = va_arg(args,long);
    Pair p = va_arg(args,Pair);
    long second = va_arg(args,long);
    Large q = va_arg(args,Large);
    long last = va_arg(args,long);
    va_end(args);
    return first+p.a+p.b+second+q.items[0]+q.items[1]+last+n;
}
#else
int local(int n) {
    char narrow[3] = {9};
    alignas(0) alignas(16) volatile int value = 2;
    alignas(long) alignas(16) int a = 3, b = 4;
    long post __attribute__((__aligned__(16))) = 7;
    alignas(Pair) static char block[3] = {12};
    static _Alignas(16) short word;
    alignas(16) int vla[n];
    Nested group = {1, {{2, 3}, {4, 5}}, 6};
    const Pair *constant = &(Pair){7, 8};
    if (!aligned(&value) || !aligned(&a) || !aligned(&b) || !aligned(&post)) return 1;
    if (!aligned(&word) || !aligned(block) || !aligned(vla) || !aligned(constant)) return 2;
    if (!aligned(&group) || !aligned(&group.pair[1])) return 3;
    vla[n - 1] = narrow[0];
    word = block[0];
    ++value;
    post += a;
    b += (int)constant->a;
    if (value != 3 || post != 10 || b != 11 || vla[n - 1] != 9 || word != 12) return 4;
    return group.pair[1].b != 5 || group.tail != 6;
}
int main(void) {
    if (!aligned(&writable) || !aligned(&ro) || !aligned(zeros) || !aligned(&zeros[1])) return 1;
    if (!aligned(&custom) || !aligned(&named) || custom != 12 || named != 37 || small != 1) return 2;
    if (zeros[1].a || zeros[0].b || ro.a != 17 || ro.b != 23) return 3;
    Pair p = swap(3,writable,5);
    if (p.a != 22 || p.b != 16) return 4;
    Large l = {4,{1,2},5};
    Large out = grow(3,swap(3,writable,5),l);
    if (out.before != 4 || out.items[0] != 23 || out.items[1] != 21 || out.after != 5) return 5;
    if (stack(1,2,3,4,5,6,7,8,9,p,10) != 93) return 6;
    Hfa fp = {23.25, 12.5};
    if (simd(1,2,3,4,5,6,7,8,9,fp,10) != 90.75) return 7;
    if (variadic(2,1L,p,3L,l,4L) != 51) return 8;
    int rc = local(11);
    return rc ? 10 + rc : 0;
}
#endif
