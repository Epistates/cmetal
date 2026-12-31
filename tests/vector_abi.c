#include <stdarg.h>
#include <stdio.h>

typedef short Half8 __attribute__((vector_size(16)));
typedef short __attribute__((__vector_size__(8))) Half4;
typedef __attribute__((neon_vector_type(8))) short V8;
typedef unsigned int U4 __attribute__((ext_vector_type(4)));
typedef float Float4 __attribute__((vector_size(16)));
typedef struct { Half8 x; Float4 y; U4 z; Half8 w; } Four;
typedef struct { Half4 a[3]; } Three;

_Static_assert(sizeof(Half8) == 16 && _Alignof(Half8) == 16, "q");
_Static_assert(sizeof(Half4) == 8 && _Alignof(Half4) == 8, "d");
_Static_assert(sizeof(Four) == 64 && sizeof(Three) == 24, "hva");
_Static_assert(__builtin_types_compatible_p(V8, Half8), "aliases");

Four wide(int, Half8, Four, double, Half8, Four, float, Half8);
Three narrow(double, Half4, Three, Three, Three, Half4);
Half8 take(int, ...);
V8 apply(Half8 (*fn)(Half8), V8);
#ifdef PROVIDE
Four wide(int k, Half8 a, Four h, double d, Half8 b, Four i, float f, Half8 c) {
    h.x[k] += b[2] + c[3];
    h.y[3] = d + f + i.y[2];
    h.z[0] = ((U4)a)[1] ^ i.z[2];
    h.w = i.x;
    return h;
}
Three narrow(double k, Half4 x, Three p, Three q, Three r, Half4 y) {
    p.a[0][0] += k + x[1] + y[3];
    p.a[1] = q.a[2];
    p.a[2][2] = r.a[1][1];
    return p;
}
Half8 take(int n, ...) {
    va_list ap;
    va_start(ap,n);
    int index = va_arg(ap,int);
    Half8 a = va_arg(ap,Half8);
    Half4 b = va_arg(ap,Half4);
    a[index] = b[n];
    va_end(ap);
    return a;
}
V8 apply(Half8 (*fn)(Half8), V8 x) { return fn(x); }
#else
static Half8 vary(Half8 x) {
    for (int j = 0; j < 8; ++j) x[j] += j;
    return x;
}
static const Four seed = {{1,2,3,4,5,6,7,8}, {1,2,3,4}, {9,8,7,6}, {-1,-2,-3,-4}};
static Three t = {{{1,2,3,4}, {5,6,7,8}, {9,10,11,12}}};
int main(void) {
    V8 a = apply(vary, seed.x);
    Half8 b = take(2, 5, a, t.a[2]);
    Four h = wide(6, a, seed, 2.5, b, seed, 1.25f, a);
    Three s = narrow(1, t.a[0], t, t, t, t.a[2]);
    for (int i = 0; i < 8; ++i) printf("%d %d %d %d\n",a[i],b[i],h.x[i],h.w[i]);
    for (int i = 0; i < 4; ++i)
        printf("%g %u %d %d %d\n",h.y[i],h.z[i],s.a[0][i],s.a[1][i],s.a[2][i]);
    return 0;
}
#endif
