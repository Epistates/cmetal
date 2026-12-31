#pragma once
#include <string>

// Darwin arm64 has 64-bit long and long long, with distinct C ranks.
// Keep the fallback headers as C so the GPU sees normal declarations,
// macro expansion, integer promotions and suffixes.
namespace mc {
inline constexpr char limitsHeader[] = R"c(#pragma once
#if __STDC_VERSION__ >= 202311L
#define __STDC_VERSION_LIMITS_H__ 202311L
#define BOOL_WIDTH 1
#define CHAR_WIDTH 8
#define SCHAR_WIDTH 8
#define UCHAR_WIDTH 8
#define SHRT_WIDTH 16
#define USHRT_WIDTH 16
#define INT_WIDTH 32
#define UINT_WIDTH 32
#define LONG_WIDTH 64
#define ULONG_WIDTH 64
#define LLONG_WIDTH 64
#define ULLONG_WIDTH 64
#endif
#define CHAR_BIT 8
#define MB_LEN_MAX 6
#define SCHAR_MAX 127
#define SCHAR_MIN (-SCHAR_MAX - 1)
#define UCHAR_MAX 255
#ifdef __CHAR_UNSIGNED__
#define CHAR_MIN 0
#define CHAR_MAX UCHAR_MAX
#else
#define CHAR_MIN SCHAR_MIN
#define CHAR_MAX SCHAR_MAX
#endif
#define SHRT_MAX 32767
#define SHRT_MIN (-SHRT_MAX - 1)
#define USHRT_MAX 65535
#define INT_MAX 2147483647
#define INT_MIN (-INT_MAX - 1)
#define UINT_MAX 4294967295U
#define LONG_MAX 9223372036854775807L
#define LONG_MIN (-LONG_MAX - 1L)
#define ULONG_MAX 18446744073709551615UL
#define LLONG_MAX 9223372036854775807LL
#define LLONG_MIN (-LLONG_MAX - 1LL)
#define ULLONG_MAX 18446744073709551615ULL
)c";

inline constexpr char stdintHeader[] = R"c(#pragma once
typedef signed char int8_t, int_least8_t, int_fast8_t;
typedef unsigned char uint8_t, uint_least8_t, uint_fast8_t;
typedef short int16_t, int_least16_t, int_fast16_t;
typedef unsigned short uint16_t, uint_least16_t, uint_fast16_t;
typedef int int32_t, int_least32_t, int_fast32_t;
typedef unsigned int uint32_t, uint_least32_t, uint_fast32_t;
typedef long long int64_t, int_least64_t, int_fast64_t;
typedef unsigned long long uint64_t, uint_least64_t, uint_fast64_t;
typedef long intptr_t, intmax_t;
typedef unsigned long uintptr_t, uintmax_t;

#if __STDC_VERSION__ >= 202311L
#define __STDC_VERSION_STDINT_H__ 202311L
#define INT8_WIDTH 8
#define UINT8_WIDTH 8
#define INT_LEAST8_WIDTH 8
#define UINT_LEAST8_WIDTH 8
#define INT_FAST8_WIDTH 8
#define UINT_FAST8_WIDTH 8
#define INT16_WIDTH 16
#define UINT16_WIDTH 16
#define INT_LEAST16_WIDTH 16
#define UINT_LEAST16_WIDTH 16
#define INT_FAST16_WIDTH 16
#define UINT_FAST16_WIDTH 16
#define INT32_WIDTH 32
#define UINT32_WIDTH 32
#define INT_LEAST32_WIDTH 32
#define UINT_LEAST32_WIDTH 32
#define INT_FAST32_WIDTH 32
#define UINT_FAST32_WIDTH 32
#define INT64_WIDTH 64
#define UINT64_WIDTH 64
#define INT_LEAST64_WIDTH 64
#define UINT_LEAST64_WIDTH 64
#define INT_FAST64_WIDTH 64
#define UINT_FAST64_WIDTH 64
#define INTPTR_WIDTH 64
#define UINTPTR_WIDTH 64
#define INTMAX_WIDTH 64
#define UINTMAX_WIDTH 64
#define PTRDIFF_WIDTH 64
#define SIZE_WIDTH 64
#define SIG_ATOMIC_WIDTH 32
#define WCHAR_WIDTH 32
#define WINT_WIDTH 32
#endif

#define INT8_C(v) (v)
#define UINT8_C(v) (v)
#define INT16_C(v) (v)
#define UINT16_C(v) (v)
#define INT32_C(v) (v)
#define UINT32_C(v) (v ## U)
#define INT64_C(v) (v ## LL)
#define UINT64_C(v) (v ## ULL)
#define INTMAX_C(v) (v ## L)
#define UINTMAX_C(v) (v ## UL)

#define INT8_MAX 127
#define INT8_MIN (-INT8_MAX - 1)
#define UINT8_MAX 255
#define INT16_MAX 32767
#define INT16_MIN (-INT16_MAX - 1)
#define UINT16_MAX 65535
#define INT32_MAX 2147483647
#define INT32_MIN (-INT32_MAX - 1)
#define UINT32_MAX 4294967295U
#define INT64_MAX 9223372036854775807LL
#define INT64_MIN (-INT64_MAX - 1)
#define UINT64_MAX 18446744073709551615ULL

#define INT_LEAST8_MIN INT8_MIN
#define INT_LEAST8_MAX INT8_MAX
#define UINT_LEAST8_MAX UINT8_MAX
#define INT_LEAST16_MIN INT16_MIN
#define INT_LEAST16_MAX INT16_MAX
#define UINT_LEAST16_MAX UINT16_MAX
#define INT_LEAST32_MIN INT32_MIN
#define INT_LEAST32_MAX INT32_MAX
#define UINT_LEAST32_MAX UINT32_MAX
#define INT_LEAST64_MIN INT64_MIN
#define INT_LEAST64_MAX INT64_MAX
#define UINT_LEAST64_MAX UINT64_MAX

#define INT_FAST8_MIN INT8_MIN
#define INT_FAST8_MAX INT8_MAX
#define UINT_FAST8_MAX UINT8_MAX
#define INT_FAST16_MIN INT16_MIN
#define INT_FAST16_MAX INT16_MAX
#define UINT_FAST16_MAX UINT16_MAX
#define INT_FAST32_MIN INT32_MIN
#define INT_FAST32_MAX INT32_MAX
#define UINT_FAST32_MAX UINT32_MAX
#define INT_FAST64_MIN INT64_MIN
#define INT_FAST64_MAX INT64_MAX
#define UINT_FAST64_MAX UINT64_MAX

#define INTPTR_MAX 9223372036854775807L
#define INTPTR_MIN (-INTPTR_MAX - 1)
#define UINTPTR_MAX 18446744073709551615UL
#define INTMAX_MAX INTMAX_C(9223372036854775807)
#define INTMAX_MIN (-INTMAX_MAX - 1)
#define UINTMAX_MAX UINTMAX_C(18446744073709551615)
#define PTRDIFF_MIN INTMAX_MIN
#define PTRDIFF_MAX INTMAX_MAX
#define SIZE_MAX UINTPTR_MAX
#define SIG_ATOMIC_MIN INT32_MIN
#define SIG_ATOMIC_MAX INT32_MAX
#define WCHAR_MIN INT32_MIN
#define WCHAR_MAX INT32_MAX
#define WINT_MIN INT32_MIN
#define WINT_MAX INT32_MAX
)c";

inline constexpr char stdckdintHeader[] = R"c(#pragma once
#define __STDC_VERSION_STDCKDINT_H__ 202311L
#define ckd_add(r,a,b) __builtin_add_overflow((a),(b),(r))
#define ckd_sub(r,a,b) __builtin_sub_overflow((a),(b),(r))
#define ckd_mul(r,a,b) __builtin_mul_overflow((a),(b),(r))
)c";

// Emit real functions for the five unsigned ranks, so their addresses
// work too. The _Generic controlling expression is unevaluated.
inline const char *stdbitHeader() {
    static const std::string text = [] {
        std::string s = R"c(#pragma once
#define __STDC_VERSION_STDBIT_H__ 202311L
#define __STDC_ENDIAN_LITTLE__ 1234
#define __STDC_ENDIAN_BIG__ 4321
#define __STDC_ENDIAN_NATIVE__ __STDC_ENDIAN_LITTLE__
)c";
        struct Rank { std::string type, suffix, builtin; unsigned bits; };
        const Rank ranks[] = {
            {"unsigned char","uc","",8}, {"unsigned short","us","",16}, {"unsigned int","ui","",32},
            {"unsigned long","ul","l",64}, {"unsigned long long","ull","ll",64}
        };
        for (const auto &r : ranks) {
            auto define = [&](std::string name, std::string expr, std::string result = "unsigned int") {
                s += "static inline " + result + " stdc_" + name + "_" + r.suffix +
                     "(" + r.type + " x) { return " + expr + "; }\n";
            };
            auto call = [&](std::string name, std::string arg = "x") {
                return "stdc_" + name + "_" + r.suffix + "(" + arg + ")";
            };
            std::string w = std::to_string(r.bits), pad = std::to_string(r.bits >= 32 ? 0 : 32 - r.bits);
            define("leading_zeros", "x ? __builtin_clz" + r.builtin + "(x) - " + pad + " : " + w);
            define("trailing_zeros", "x ? __builtin_ctz" + r.builtin + "(x) : " + w);
            for (std::string end : {"leading_", "trailing_"}) {
                define(end + "ones", call(end + "zeros", "(" + r.type + ")~x"));
                define("first_" + end + "zero", "(" + r.type + ")~x ? 1 + " + call(end + "ones") + " : 0");
                define("first_" + end + "one", "x ? 1 + " + call(end + "zeros") + " : 0");
            }
            define("count_ones", "__builtin_popcount" + r.builtin + "(x)");
            define("count_zeros", w + " - " + call("count_ones"));
            define("has_single_bit", "x && !(x & (x - 1))", "_Bool");
            define("bit_width", w + " - " + call("leading_zeros"));
            define("bit_floor", "x ? 1ULL << (" + call("bit_width") + " - 1) : 0", r.type);
            define("bit_ceil", "x <= 1 ? 1 : x > (1ULL << " + std::to_string(r.bits - 1) +
                               ") ? 0 : 1ULL << " + call("bit_width", "x - 1"), r.type);
        }
        for (std::string name : {"leading_zeros", "leading_ones", "trailing_zeros", "trailing_ones",
             "first_leading_zero", "first_leading_one", "first_trailing_zero", "first_trailing_one",
             "count_zeros", "count_ones", "has_single_bit", "bit_width", "bit_floor", "bit_ceil"}) {
            s += "#define stdc_" + name + "(x) _Generic((x)";
            for (const auto &r : ranks) s += "," + r.type + ":stdc_" + name + "_" + r.suffix;
            s += ")((x))\n";
        }
        return s;
    }();
    return text.c_str();
}

// All fast and least types on this target use the exact-width modifier.
// Generate the repetitive C99 macro families once in the host file store.
inline const char *inttypesHeader() {
    static const std::string text = [] {
        std::string s = R"c(#pragma once
#include <stdint.h>
typedef struct { intmax_t quot, rem; } imaxdiv_t;
intmax_t imaxabs(intmax_t);
imaxdiv_t imaxdiv(intmax_t,intmax_t);
intmax_t strtoimax(const char *restrict,char **restrict,int);
uintmax_t strtoumax(const char *restrict,char **restrict,int);
intmax_t wcstoimax(const int *restrict,int **restrict,int);
uintmax_t wcstoumax(const int *restrict,int **restrict,int);
)c";
        struct Modifier { const char *width, *prefix; };
        const Modifier types[] = {{"8","hh"}, {"16","h"}, {"32",""}, {"64","ll"}, {"PTR","l"}, {"MAX","j"}};
        for (const auto &type : types) {
            for (char spec : std::string("diouxX")) {
                for (const char *family : {"PRI", "SCN"}) {
                    if (family[0] == 'S' && spec == 'X') continue;
                    std::string name = std::string(family) + spec;
                    std::string key = name + type.width;
                    s += "#define " + key + " \"" + type.prefix + spec + "\"\n";
                    if (type.width[0] >= '0' && type.width[0] <= '9')
                        for (const char *rank : {"LEAST", "FAST"})
                            s += "#define " + name + rank + type.width + " " + key + "\n";
                }
            }
        }
        return s;
    }();
    return text.c_str();
}
} // namespace mc
