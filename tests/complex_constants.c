// Constant arithmetic uses the same input and output convention as runtime C.
#include <stdio.h>
#include <math.h>
#include <complex.h>
#ifndef CMPLX
#define CMPLX(x,y) __builtin_complex((double)(x),(double)(y))
#endif
typedef double _Complex Z;
#define C CMPLX
static const Z fixed[] = {
    C(-0.,-0.), C(-0.,-0.) * 2., C(-0.,-0.) + 1, -1.+C(0,-0.), C(-0.,-0.) / -2.,
    (1+2*I) / (3-4*I), (1+I)/(1e-300+1e-300*I), (1+I)/(1e300+1e300*I),
    C(1,2)/C(INFINITY,-INFINITY), C(1,2)/C(INFINITY,0.), C(1,2)/C(0,INFINITY),
    C(INFINITY,1.)/C(1,2), C(1.,INFINITY)/C(1.,2.), C(INFINITY,INFINITY)/C(1,2),
    C(INFINITY,0)*C(1,1), C(INFINITY,INFINITY)*C(1,0), C(-INFINITY,INFINITY)*C(INFINITY,INFINITY),
    C(1,NAN)*C(2.,3.), C(INFINITY,NAN)*C(2,3), C(INFINITY,NAN)/C(2,3),
    C(1,2)/C(0.,0.), C(1,2)/C(-0.,0.), C(0,-3)/C(-0.,0.), C(0,0)/C(0,0),
    C(-0.,0.)/C(-2.,-4.), C(0.,-0.)/C(2.,3.),
    C(1.,2.)/C(INFINITY,NAN), C(1.,2.)/C(NAN,INFINITY), C(1.,2.)/C(NAN,1.),
    C(1.,2.)*C(3.,4.), C(1.,2.)/C(3.,4.)
};

int main(void) {
    for (int i = 0; i < sizeof(fixed) / sizeof(fixed[0]); ++i) {
        double x = creal(fixed[i]), y = cimag(fixed[i]);
        printf("%d %a %a\n", i, isnan(x) ? NAN : x, isnan(y) ? NAN : y);
    }
    return 0;
}
