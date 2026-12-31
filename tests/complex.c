// Compile both halves with each compiler to exercise the Darwin arm64 ABI.
#include <complex.h>
#include <math.h>
#include <stddef.h>
#include <stdarg.h>
#include <stdio.h>

#ifndef CMPLX
#define CMPLX(a,b) __builtin_complex((double)(a),(double)(b))
#define CMPLXF(a,b) __builtin_complex((float)(a),(float)(b))
#define CMPLXL(a,b) __builtin_complex((long double)(a),(long double)(b))
#endif

typedef float complex F;
typedef _Complex double D;
typedef long _Complex double L;
typedef struct { D a, b; } Block;
typedef struct { F a; float x; } Triple;
typedef struct { int tag; F z; } Mixed;
typedef D (*Map)(D, F);
_Static_assert(sizeof(F) == 8 && _Alignof(F) == 4, "float components");
_Static_assert(sizeof(D) == 16 && _Alignof(D) == 8, "double components");
_Static_assert(sizeof(L) == 16 && _Alignof(L) == 8, "long double components");
_Static_assert(offsetof(Mixed, z) == 4 && sizeof(Mixed) == 12, "struct layout");
_Static_assert(sizeof(Triple) == 12 && sizeof(Block) == 32, "HFA layout");
_Static_assert(_Generic(I, F: 1, default: 0), "unit type");
_Static_assert(_Generic(I + 1., D: 1, default: 0), "usual conversions");
_Static_assert(_Generic((D)0 + 1.L, L: 1, default: 0), "long double rank");
_Static_assert(sizeof(0.5i) == sizeof(D) && sizeof(0x1p4iF) == sizeof(F), "imaginary literals");

D rotate(D x, F w);
F step(F x, F w);
L shift(L z, int k);
D apply(Map fn, D x, F w);
Block transform(Block b, Triple v, Mixed m);
D spill(double a, F b, D c, double d, float e, F f, int g, D h, double i, long j);
D variadic(D initial, int count, ...);
extern const D roots[5];
extern const F table[3];

#ifdef PROVIDE

const D roots[5] = { 2 - I, (1.0+I) / (2-I), [2] = -I, 0x1.2p4i, [0] = (2 + 3*I) * (4 - I) };
const F table[3] = { CMPLXF(-0.0,-0.0), 2.5fi, 0.25 - 0.5*I };

D rotate(D x, F w) {
    return x * w + (1.0 - I) / x;
}
F step(F x, F w) {
    return (x + 2.0f*I) * w - w / x;
}
L shift(L z, int k) {
    __real__ z -= k;
    __imag__ z += k;
    return z;
}
D apply(Map fn, D x, F w) {
    D r = fn(x, w);
    return fn(r, w) + r;
}
Block transform(Block b, Triple v, Mixed m) {
    Block r = { b.a - v.a * v.x, b.b + m.tag * m.z };
    return r;
}
D spill(double a, F b, D c, double d, float e, F f, int g, D h, double i, long j) {
    return a + b*2 + c*3 + d*4 + e*5 + f*6 + g*7 + h*8 + i*9 + j*10;
}
D variadic(D initial, int count, ...) {
    va_list ap;
    D s = initial;
    va_start(ap, count);
    for (int k = 0; k < count; ++k) {
        F a = va_arg(ap, F);
        D b = va_arg(ap, D);
        L c = va_arg(ap, L);
        int d = va_arg(ap, int);
        s += a * d + b - c;
    }
    va_end(ap);
    return s;
}

#else

static void show(D z) {
    printf("%a %a\n", creal(z), cimag(z));
}
static D callback(D z, F w) {
    return w * conj(z) + 1;
}
static int work(int n) {
    D a[n];
    F b = 3 + 2*I;
    static const D c = (1. + 2.*I) * (2. - 3.*I);
    volatile D tmp = c;
    D *p = a;
    a[0] = 2 * b;
    a[1] = *p++ + tmp;
    if (p != &a[1] || &a[4] - a != 4 || sizeof a != n * sizeof(D)) return 1;
    show(*p += b);
    show(tmp *= *p);
    show(tmp /= b);
    show(tmp -= (L)2.0i);
    show(-tmp);
    show(~tmp);
    show(3 - *p);
    show(2.0 / *p);
    show(*p / 2.0);
    show((1.0 + I) / (1e300 + 1e300*I));
    show((1.0 + I) / (1e-300 + 1e-300*I));
    show((*p = b) + (a[3] = 4 + I));
    show(a[3]++);
    show(++a[3]);
    show(a[3]--);
    show(--a[3]);
    double *imag = &__imag__ a[3];
    *imag = -7;
    show(a[3]);
    int calls = 0;
    D choice = b ? (calls++, b) : (calls++, tmp);
    show(choice);
    show(calls > 1 ? (L)c : 5);
    show(calls == 1 ? 1.25 : (L)tmp);
    if (calls != 1 || !I || !(I && b) || !(_Bool)I || (_Bool)(a[3]-a[3]) ||
        b == 3 || !(b != 3) || (F)3 != 3 || -I == I || !((D)0 || tmp)) return 2;
    if ((int)b != 3 || (unsigned long)tmp != (unsigned long)__real__ tmp ||
        (float)c != 8 || (signed char)CMPLX(-2.2,99) != -2) return 3;
    D y = 0;
    int k = 0;
    while (k < 4) {
        y += k + (k + 1) * I;
        ++k;
    }
    show(y);
    show(variadic(y, 2, b, c, (L)*p, 3, (F)I, (D)b, 2.L+I, -7));
    show(spill(2.5, b, c, 4.5, -1, b+I, 3, a[1], 2.5, 100));
    show(rotate(c, b));
    show(step(b, table[2]));
    show(shift(c, -4));
    show(apply(callback, c, b));
    Block block = {c, 5*I};
    Triple triple = {b, -3};
    Mixed mixed = {5, 1+2*I};
    Block result = transform(block, triple, mixed);
    show(result.a);
    show(result.b);
    return 0;
}
int main(void) {
    int rc = work(7);
    if (rc) return rc;
    for (int j = 0; j < 5; ++j) show(roots[j]);
    for (int j = 0; j < 3; ++j) show(table[j]);
    F neg = CMPLXF(-0., -0.);
    if (!signbit(crealf(neg)) || !signbit(cimagf(neg)) || neg) return 4;
    if (cabs(3 + 4*I) != 5 || cabsf(-4.0f*I) != 4 || cabsl(CMPLXL(5,12)) != 13) return 5;
    show(csqrt(CMPLX(-4,-0.0)));
    show(cexp(CMPLX(1,2)));
    show(clogf(CMPLXF(3,-1)));
    show(cpowl(CMPLXL(2,0),CMPLXL(3,0)));
    show(csinl(CMPLXL(1.25,-2.25)));
    return 0;
}
#endif
