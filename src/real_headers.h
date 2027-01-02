#pragma once

// Fallback C declarations for Darwin arm64. Binary64 backs both double
// and long double. Keep distinct suffixes and prototypes for their C types.
namespace mc {
inline constexpr char floatHeader[] = R"c(#pragma once
#define FLT_RADIX 2
#define FLT_ROUNDS 1
#define FLT_EVAL_METHOD 0
#define DECIMAL_DIG 17
#define FLT_MANT_DIG 24
#define DBL_MANT_DIG 53
#define LDBL_MANT_DIG 53
#define FLT_DIG 6
#define DBL_DIG 15
#define LDBL_DIG 15
#define FLT_MIN_EXP (-125)
#define DBL_MIN_EXP (-1021)
#define LDBL_MIN_EXP (-1021)
#define FLT_MAX_EXP 128
#define DBL_MAX_EXP 1024
#define LDBL_MAX_EXP 1024
#define FLT_MIN_10_EXP (-37)
#define DBL_MIN_10_EXP (-307)
#define LDBL_MIN_10_EXP (-307)
#define FLT_MAX_10_EXP 38
#define DBL_MAX_10_EXP 308
#define LDBL_MAX_10_EXP 308
#define FLT_EPSILON 0x1p-23F
#define DBL_EPSILON 0x1p-52
#define LDBL_EPSILON 0x1p-52L
#define FLT_MIN 0x1p-126F
#define DBL_MIN 0x1p-1022
#define LDBL_MIN 0x1p-1022L
#define FLT_MAX 0x1.fffffep127F
#define DBL_MAX 0x1.fffffffffffffp1023
#define LDBL_MAX 0x1.fffffffffffffp1023L
)c";

inline constexpr char mathHeader[] = R"c(#pragma once
typedef float float_t;
typedef double double_t;
#if !defined(_POSIX_C_SOURCE) || _POSIX_C_SOURCE >= 199506L || defined(_DARWIN_C_SOURCE)
#define M_E 0x1.5bf0a8b145769p+1
#define M_LOG2E 0x1.71547652b82fep+0
#define M_LOG10E 0x1.bcb7b1526e50ep-2
#define M_LN2 0x1.62e42fefa39efp-1
#define M_LN10 0x1.26bb1bbb55516p+1
#define M_PI 0x1.921fb54442d18p+1
#define M_PI_2 0x1.921fb54442d18p+0
#define M_PI_4 0x1.921fb54442d18p-1
#define M_1_PI 0x1.45f306dc9c883p-2
#define M_2_PI 0x1.45f306dc9c883p-1
#define M_2_SQRTPI 0x1.20dd750429b6dp+0
#define M_SQRT2 0x1.6a09e667f3bcdp+0
#define M_SQRT1_2 0x1.6a09e667f3bcdp-1
#endif
#define HUGE_VAL __cmetal_inf
#define HUGE_VALF __cmetal_inff
#define HUGE_VALL __cmetal_infl
#define INFINITY HUGE_VALF
#define NAN __cmetal_nanf
#define FP_NAN 1
#define FP_INFINITE 2
#define FP_ZERO 3
#define FP_NORMAL 4
#define FP_SUBNORMAL 5
#define FP_ILOGB0 (-2147483647 - 1)
#define FP_ILOGBNAN FP_ILOGB0
#define fpclassify(x) __cmetal_fpclassify(x)
#define isnan(x) __builtin_isnan(x)
#define isinf(x) __builtin_isinf(x)
#define isfinite(x) __builtin_isfinite(x)
#define isnormal(x) __builtin_isnormal(x)
#define signbit(x) __builtin_signbit(x)
#define isunordered(x,y) __builtin_isunordered((x),(y))
)c"
// Generate all three C prototypes. These are ordinary external calls to
// libSystem and require no host-side symbol resolution during compilation.
#define MC_MATH_ONE(name) \
    "double " #name "(double); float " #name "f(float); long double " #name "l(long double);\n"
#define MC_MATH_TWO(name) \
    "double " #name "(double,double); float " #name "f(float,float); " \
    "long double " #name "l(long double,long double);\n"
    MC_MATH_ONE(acos) MC_MATH_ONE(asin) MC_MATH_ONE(atan) MC_MATH_TWO(atan2)
    MC_MATH_ONE(cos) MC_MATH_ONE(sin) MC_MATH_ONE(tan)
    MC_MATH_ONE(acosh) MC_MATH_ONE(asinh) MC_MATH_ONE(atanh)
    MC_MATH_ONE(cosh) MC_MATH_ONE(sinh) MC_MATH_ONE(tanh)
    MC_MATH_ONE(exp) MC_MATH_ONE(exp2) MC_MATH_ONE(expm1)
    MC_MATH_ONE(log) MC_MATH_ONE(log10) MC_MATH_ONE(log1p) MC_MATH_ONE(log2) MC_MATH_ONE(logb)
    MC_MATH_ONE(cbrt) MC_MATH_ONE(fabs) MC_MATH_TWO(hypot) MC_MATH_TWO(pow) MC_MATH_ONE(sqrt)
    MC_MATH_ONE(erf) MC_MATH_ONE(erfc) MC_MATH_ONE(lgamma) MC_MATH_ONE(tgamma)
    MC_MATH_ONE(ceil) MC_MATH_ONE(floor) MC_MATH_ONE(nearbyint) MC_MATH_ONE(rint)
    MC_MATH_ONE(round) MC_MATH_ONE(trunc)
    MC_MATH_TWO(fmod) MC_MATH_TWO(remainder) MC_MATH_TWO(copysign) MC_MATH_TWO(nextafter)
    MC_MATH_TWO(fdim) MC_MATH_TWO(fmax) MC_MATH_TWO(fmin)
#undef MC_MATH_ONE
#undef MC_MATH_TWO
R"c(double frexp(double,int *); float frexpf(float,int *); long double frexpl(long double,int *);
int ilogb(double); int ilogbf(float); int ilogbl(long double);
double ldexp(double,int); float ldexpf(float,int); long double ldexpl(long double,int);
double modf(double,double *); float modff(float,float *); long double modfl(long double,long double *);
double scalbn(double,int); float scalbnf(float,int); long double scalbnl(long double,int);
double scalbln(double,long); float scalblnf(float,long); long double scalblnl(long double,long);
long lrint(double); long lrintf(float); long lrintl(long double);
long long llrint(double); long long llrintf(float); long long llrintl(long double);
long lround(double); long lroundf(float); long lroundl(long double);
long long llround(double); long long llroundf(float); long long llroundl(long double);
double remquo(double,double,int *); float remquof(float,float,int *);
long double remquol(long double,long double,int *);
double nan(const char *); float nanf(const char *); long double nanl(const char *);
double nexttoward(double,long double); float nexttowardf(float,long double);
long double nexttowardl(long double,long double);
double fma(double,double,double); float fmaf(float,float,float);
long double fmal(long double,long double,long double);
)c";
inline constexpr char complexHeader[] = R"c(#pragma once
#define complex _Complex
#define _Complex_I (1.0iF)
#define I _Complex_I
#define CMPLX(x,y) __builtin_complex((double)(x),(double)(y))
#define CMPLXF(x,y) __builtin_complex((float)(x),(float)(y))
#define CMPLXL(x,y) __builtin_complex((long double)(x),(long double)(y))
float _Complex cpowf(float _Complex,float _Complex);
double _Complex cpow(double _Complex,double _Complex);
long double _Complex cpowl(long double _Complex,long double _Complex);
)c"
#define MC_COMPLEX_ONE(name, result) \
    "float " result #name "f(float _Complex); double " result #name "(double _Complex); " \
    "long double " result #name "l(long double _Complex);\n"
#define MC_COMPLEX(name) MC_COMPLEX_ONE(name, "_Complex ")
    MC_COMPLEX(cacos) MC_COMPLEX(casin) MC_COMPLEX(catan)
    MC_COMPLEX(ccos) MC_COMPLEX(csin) MC_COMPLEX(ctan)
    MC_COMPLEX(cacosh) MC_COMPLEX(casinh) MC_COMPLEX(catanh)
    MC_COMPLEX(ccosh) MC_COMPLEX(csinh) MC_COMPLEX(ctanh)
    MC_COMPLEX(cexp) MC_COMPLEX(clog) MC_COMPLEX(csqrt)
    MC_COMPLEX(conj) MC_COMPLEX(cproj)
    MC_COMPLEX_ONE(cabs, "") MC_COMPLEX_ONE(carg, "")
    MC_COMPLEX_ONE(creal, "") MC_COMPLEX_ONE(cimag, "");
#undef MC_COMPLEX
#undef MC_COMPLEX_ONE
} // namespace mc
