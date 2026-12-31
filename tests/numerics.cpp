// Differential checks for the compiler's integer-only IEEE constant folder.
// Compare exact bit patterns including signed zeros. Quiet NaN payloads may
// differ across implementations, so require NaN classification for those.
#include "floating.h"
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <random>

template<typename To, typename From>
To bits(From input) {
    static_assert(sizeof(To) == sizeof(From));
    To output;
    std::memcpy(&output, &input, sizeof input);
    return output;
}

template<typename FP, typename Word, typename Other, typename OtherWord>
bool check(unsigned type, unsigned other) {
    std::mt19937_64 rng(3451);
    constexpr unsigned samples = 500000;
    for (unsigned i = 0; i < samples; ++i) {
        Word a = rng(), b = rng();
        if (i % 503 == 0) b = a;
        if (i % 631 == 0) b = 0;
        if (i % 317 == 0) a = 0;
        if (i % 257 == 0) a = mc::infinityBits(type);
        if (i % 199 == 0) a = mc::signBit(type);
        if (i % 113 == 0) b = 1; // smallest positive subnormal
        FP x = bits<FP>(a), y = bits<FP>(b);
        auto mismatch = [&](const char *operation) {
            std::fprintf(stderr, "binary%zu sample %u, %s mismatch with %a and %a\n",
                         8 * sizeof(Word), i, operation, double(x), double(y));
            return false;
        };
        for (char op : {'+', '-', '*', '/'}) {
            FP expected = op == '+' ? x+y : op == '-' ? x-y : op == '*' ? x*y : x/y;
            Word got = mc::realArithmetic(op, type, a, b);
            if (bits<Word>(expected) != got && !(std::isnan(double(expected)) && std::isnan(double(bits<FP>(got))))) {
                std::fprintf(stderr, "%c expected %a got %a\n", op, double(expected), double(bits<FP>(got)));
                return mismatch("arithmetic");
            }
        }
        if (mc::realComparison(mc::Eq, type, a, b) != (x == y) ||
            mc::realComparison(mc::Ne, type, a, b) != (x != y) ||
            mc::realComparison(mc::Le, type, a, b) != (x <= y) ||
            mc::realComparison(mc::Ge, type, a, b) != (x >= y) ||
            mc::realComparison('<', type, a, b) != (x < y) ||
            mc::realComparison('>', type, a, b) != (x > y)) return mismatch("comparison");
        OtherWord resized = mc::resizeReal(other, a, type);
        if (std::isnan(double(x)) ? !std::isnan(double(bits<Other>(resized))) : resized != bits<OtherWord>(Other(x)))
            return mismatch("precision conversion");
        uint64_t r = rng();
        if (mc::integerToReal(type, r, false) != bits<Word>(FP(r)) ||
            mc::integerToReal(type, r, r >> 63) != bits<Word>(FP(bits<int64_t>(r))))
            return mismatch("integer to floating point");
        // Only use the native casts when the result is representable.
        unsigned invalid = 0;
        auto s = mc::truncateReal(mc::LongType, a, type, invalid);
        bool inRange = x >= -0x1p63 && x < 0x1p63;
        if (bool(invalid) == inRange || (inRange && s != uint64_t(int64_t(x)))) return mismatch("signed cast");
        invalid = 0;
        auto u = mc::truncateReal(mc::ULongType, a, type, invalid);
        inRange = x > -1 && x < 0x1p64;
        if (bool(invalid) == inRange || (inRange && u != uint64_t(x))) return mismatch("unsigned cast");
    }
    std::printf("ok   binary%zu, %u input pairs, arithmetic, comparisons and conversion to binary%zu\n",
                8 * sizeof(Word), samples, 8 * sizeof(OtherWord));
    return true;
}

int main() {
    return !(check<_Float16, uint16_t, float, uint32_t>(mc::HalfType, mc::FloatType) &&
             check<float, uint32_t, double, uint64_t>(mc::FloatType, mc::DoubleType) &&
             check<double, uint64_t, _Float16, uint16_t>(mc::DoubleType, mc::HalfType) &&
             check<double, uint64_t, float, uint32_t>(mc::DoubleType, mc::FloatType));
}
