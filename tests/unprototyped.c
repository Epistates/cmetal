// Compile the caller and implementation separately to keep the
// definition's parameter types out of the caller's symbol table.
#include <stdio.h>

typedef struct { int n; long sum; } Pair;
typedef struct { float x, y, z; } Triple;
typedef struct { double a, b, c, d; } Quad;
typedef struct { long a, b, c, d, e; } Large;
typedef int (*Step)(int);

#ifdef PROVIDE

static int twice(int x) { return 2*x; }
Step select_step(int n) { return n == 2 ? twice : (Step)0; }

int add(int x, double f) { return x + (int)(4*f); }

Large mix(int a, double b, int c, double d, Pair pair, Triple t, Quad q,
          int e, int f, int g, int h, int i, int j, double k,
          Large large, Step step, const int *p) {
    // One FP aggregate fits the registers, the next spills as a unit.
    // The scalar stack parameters include adjacent four-byte integers.
    large.a += a + c + pair.n + pair.sum;
    large.b += (long)(b*4 + d*2 + t.x + t.y + t.z);
    large.c += (long)(q.a + q.b + q.c + q.d + k*2);
    large.d += e + 2*f + 3*g + 4*h + 5*i + 6*j;
    large.e += step(*p);
    return large;
}

Quad shift(Quad q, double d, Triple t) {
    q.a += t.x;
    q.b += t.y;
    q.c += t.z;
    q.d += d;
    return q;
}

#else

extern int add();
extern Large mix();
extern Quad shift();
extern Step select_step();
typedef Large Legacy();
typedef int (*Open)();
typedef int (*Known)(int, double);
typedef int (*FloatArg)(float);

static Legacy *table[] = { mix };
static Open callback = add;
static Known precise = add;
static int forward(int fn(), signed char a, float b) { return fn(a, b); }
static int inc(int i) { return i+1; }

_Static_assert(__builtin_types_compatible_p(Open, Known), "default promotions");
_Static_assert(!__builtin_types_compatible_p(Open, FloatArg), "float promotes to double");
_Static_assert(!__builtin_types_compatible_p(Open, int (*)(int, ...)), "ellipsis");
_Static_assert(__builtin_types_compatible_p(Open, int (*)(void)), "zero parameters");

int main(void) {
    signed char a = -7;
    unsigned short c = 64000;
    float b = 3.25f;
    int end = 41;
    Pair pair = {5, -4000000000L};
    Triple t = {7.f, 8.f, 9.f};
    Quad q = {1, 2, 3, 4};
    Large base = {10, 20, 30, 40, 50};
    for (int n = 0; n < 64; ++n) {
        Step step = select_step((unsigned char)2);
        if (!step || step(21)!=42 || select_step(1)) return 1;
        int value = forward(callback, a, b);
        if (value!=6 || (*callback)(a, b)!=6 || add(a,b)!=6) return 2;
        if ((n & 1 ? callback : precise)(a,b)!=6) return 3;
        if (callback!=precise || precise!=add || callback!=add) return 4;
        Quad r = shift(q, (float)n, t);
        if (r.a!=8 || r.b!=10 || r.c!=12 || r.d!=n+4) return 5;
#define ARGS a,b,c,1.5f,pair,t,q,(_Bool)33,2,3,4,(short)-5,add(n,b),0.5f,base,inc,&end
        Large direct = mix(ARGS);
        Large indirect = (*table[0])(ARGS);
#undef ARGS
        if (direct.a!=10+a+c+pair.n+pair.sum || direct.b!=60 || direct.c!=41 ||
            direct.d!=45+6*(n+13) || direct.e!=92) return 6;
        if (indirect.a!=direct.a || indirect.b!=direct.b || indirect.c!=direct.c ||
            indirect.d!=direct.d || indirect.e!=direct.e) return 7;
        printf("%d %ld %ld %ld %ld %ld\n",n,direct.a,direct.b,direct.c,direct.d,direct.e);
    }
    return 0;
}
#endif
