#pragma once
#include "core.h"

namespace mc {

// Store target IEEE binary16, binary32 and binary64 values as integers. Metal
// workers and the CPU reference use exactly the same rounding operations.
inline uint fractionBits(uint t) { return halfPrecision(t) ? 10 : componentType(t) == FloatType ? 23 : 52; }
inline int exponentBias(uint t) { return halfPrecision(t) ? 15 : componentType(t) == FloatType ? 127 : 1023; }
inline U64 signBit(uint t) { return U64(1) << ((8u << widthShift(t)) - 1); }
inline U64 infinityBits(uint t) { return U64(2 * exponentBias(t) + 1) << fractionBits(t); }
inline uint leadingZeros(U64 n) {
    if (!n) return 64;
    uint top = uint(n >> 32);
    uint v = top ? top : uint(n);
#ifdef __METAL_VERSION__
    return (top ? 0 : 32) + metal::clz(v);
#else
    return (top ? 0 : 32) + uint(__builtin_clz(v));
#endif
}

// The leading one is bit 63, with the exponent of that bit supplied
// separately. Bit zero includes all discarded nonzero digits. Perform
// a single nearest-even rounding, including the subnormal boundary.
inline U64 roundReal(uint type, int exponent, U64 significand) {
    int bias = exponentBias(type);
    if (exponent > bias) return infinityBits(type);
    uint fraction = fractionBits(type);
    uint shift = 63 - fraction;
    if (exponent < 1 - bias) {
        shift += uint(1 - bias - exponent);
        if (shift > 64) return 0;
        exponent = 1 - bias;
    }
    U64 high = shift == 64 ? 0 : significand >> shift;
    U64 low = significand << (64 - shift);
    U64 midpoint = U64(1) << 63;
    if (low > midpoint || (low == midpoint && (high & 1))) ++high;
    // The implicit bit supplies the final increment of the biased
    // exponent. Rounding can carry into the next exponent or infinity.
    return (U64(exponent + bias - 1) << fraction) + high;
}
inline U64 scaledReal(uint type, int exponent, U64 n, bool sticky = false) {
    if (!n) return 0;
    uint shift = leadingZeros(n);
    return roundReal(type, exponent + 63 - int(shift), (n << shift) | uint(sticky));
}

// Quotient of two normalized integers. Only the high fraction bits, the
// rounding bit and a sticky bit can affect the target representation.
inline U64 ratioReal(uint type, int exponent, U64 n, U64 d) {
    if (n < d) { n <<= 1; --exponent; }
    n -= d;
    U64 result = U64(1) << 63;
    for (uint i = 1; n && i <= fractionBits(type) + 1; ++i) {
        bool take = (n >> 63) || (n << 1) >= d;
        n <<= 1;
        if (take) { n -= d; result |= U64(1) << (63 - i); }
    }
    return roundReal(type, exponent, result | uint(n != 0));
}

// A binary64 rounding midpoint has the form m * 2^k, where m has at
// most 54 bits and k >= -1075. Even m * 5^1075 has fewer than 800
// decimal digits. Further digits can only move an exact tie upward.
// 800 decimal digits require 2,658 bits. The aligned divisor and twice
// the remainder fit in 84 words, including the last subnormal interval.
struct DecimalInteger {
    uint words[84], count;
    void set(uint n) { words[0] = n; count = uint(n != 0); }
    U64 small() const { return words[0] | (count == 2 ? U64(words[1]) << 32 : 0); }
    int bits() const { return int(32 * count + 32 - leadingZeros(words[count - 1])); }
    void scale(uint factor, uint extra) {
        U64 carry = extra;
        for (uint i = 0; i < count; ++i) {
            carry += U64(words[i]) * factor;
            words[i] = uint(carry);
            carry >>= 32;
        }
        if (carry) words[count++] = uint(carry);
    }
    void power5(uint n) {
        while (n >= 13) { scale(1220703125, 0); n -= 13; }
        uint scaleBy = 1;
        while (n) { scaleBy *= 5; --n; }
        if (scaleBy != 1) scale(scaleBy, 0);
    }
    void shift(uint by) {
        uint whole = by / 32;
        if (whole) {
            for (uint i = count; i; --i) words[i - 1 + whole] = words[i - 1];
            for (uint i = 0; i < whole; ++i) words[i] = 0;
            count += whole;
        }
        if (by & 31) scale(1u << (by & 31), 0);
    }
    bool less(REF const DecimalInteger &d) const {
        if (count != d.count) return count < d.count;
        for (uint i = count; i; --i)
            if (words[i - 1] != d.words[i - 1]) return words[i - 1] < d.words[i - 1];
        return false;
    }
    void subtract(REF const DecimalInteger &d) {
        U64 borrow = 0;
        for (uint i = 0; i < count; ++i) {
            U64 diff = U64(words[i]) - (i < d.count ? d.words[i] : 0) - borrow;
            words[i] = uint(diff);
            borrow = diff >> 63;
        }
        while (count && !words[count - 1]) --count;
    }
};

// digits * 10^power = (numerator / denominator) * 2^power.
// Most spellings need just two machine words and no long division.
MC_NOINLINE inline U64 decimalReal(uint type, REF DecimalInteger &n, int kept, int power, bool sticky) {
    if (!n.count || kept + power < -323) return 0;
    if (kept + power > 309) return infinityBits(type);
    DecimalInteger d;
    d.set(1);
    if (power >= 0) n.power5(uint(power));
    else d.power5(uint(-power));
    if (n.count <= 2 && d.count <= 2) {
        U64 a = n.small(), b = d.small();
        if (b == 1) return scaledReal(type, power, a);
        uint left = leadingZeros(a), right = leadingZeros(b);
        return ratioReal(type, power + int(right) - int(left), a << left, b << right);
    }
    int shift = n.bits() - d.bits();
    int exponent = power + shift;
    if (shift < 0) n.shift(uint(-shift));
    else d.shift(uint(shift));
    if (n.less(d)) { n.scale(2, 0); --exponent; }
    U64 result = 0;
    for (uint i = 0; n.count && i <= fractionBits(type) + 1; ++i) {
        if (!n.less(d)) {
            n.subtract(d);
            result |= U64(1) << (63 - i);
        }
        n.scale(2, 0);
    }
    return roundReal(type, exponent, result | uint(sticky || n.count));
}

MC_NOINLINE inline Token realLiteral(DEV const uchar *src, uint pos, uint end, bool hex) {
    Token bad = {InvalidReal, pos, 0, 0, 0, 0};
    uint i = pos + (hex ? 2 : 0);
    bool point = false, digitSeen = false, sticky = false;
    int kept = 0, discarded = 0, fraction = 0;
    U64 binary = 0;
    DecimalInteger decimal;
    decimal.set(0);
    while (i < end) {
        uint c = src[i], lower = c | 32u;
        if (c == '.' && !point) { point = true; ++i; continue; }
        if (c == '\'') {
            if (!digitSeen || src[i - 1] == '.' || ++i >= end) return bad;
            c = src[i];
            lower = c | 32u;
            if (!digit(c) && !(hex && lower >= 'a' && lower <= 'f')) return bad;
        }
        if (!(c >= '0' && c <= '9') && !(hex && lower >= 'a' && lower <= 'f')) break;
        uint value = c <= '9' ? c - '0' : lower - 'a' + 10;
        ++i;
        digitSeen = true;
        if (point) ++fraction;
        if (!kept && !value) continue;
        if (kept < (hex ? 16 : 800)) {
            if (hex) binary = (binary << 4) | value;
            else decimal.scale(10, value);
            ++kept;
        } else {
            sticky |= value != 0;
            ++discarded;
        }
    }
    if (!digitSeen) return bad;
    int exponent = 0;
    if (i < end && (src[i] | 32u) == uint(hex ? 'p' : 'e')) {
        ++i;
        bool negative = i < end && src[i] == '-';
        if (i < end && (negative || src[i] == '+')) ++i;
        uint start = i;
        while (i < end && digit(src[i])) {
            // Even a hexadecimal input can shift by at most four bits per digit.
            if (exponent < 100000000) exponent = exponent * 10 + int(src[i]) - '0';
            ++i;
            if (i < end && src[i] == '\'' && (++i >= end || !digit(src[i]))) return bad;
        }
        if (i == start) return bad;
        if (negative) exponent = -exponent;
    } else if (hex || !point) return bad;
    uint type = DoubleType;
    // Both 1.0fi and Apple's 1.0iF spelling carry an imaginary part only.
    bool imaginary = i < end && ((src[i] | 32u) == 'i' || (src[i] | 32u) == 'j');
    if (imaginary) ++i;
    if (i + 3 == end && (src[i] | 32u) == 'f' && src[i+1] == '1' && src[i+2] == '6') {
        type = HalfType;
        i += 3;
    } else if (i < end && (src[i] | 32u) == 'f') { type = FloatType; ++i; }
    else if (i < end && (src[i] | 32u) == 'l') { type = LongDoubleType; ++i; }
    if (!imaginary && i < end && ((src[i] | 32u) == 'i' || (src[i] | 32u) == 'j')) {
        imaginary = true;
        ++i;
    }
    if (i != end || (imaginary && type == HalfType)) return bad;
    U64 value = hex ? scaledReal(type, exponent + 4 * (discarded - fraction), binary, sticky)
                    : decimalReal(type, decimal, kept, exponent + discarded - fraction, sticky);
    return Token{Number, pos, uint(value), 0, uint(value >> 32), type | uint(imaginary)};
}


// Normalize finite, nonzero magnitudes, retaining the exponent of the
// leading one even for a subnormal input.
struct RealParts {
    U64 significand;
    int exponent;
};
inline RealParts splitReal(uint type, U64 magnitude) {
    uint fraction = fractionBits(type);
    U64 one = U64(1) << fraction;
    int biased = int(magnitude >> fraction);
    U64 digits = (magnitude & (one - 1)) | (biased ? one : 0);
    uint shift = leadingZeros(digits);
    int exponent = (biased ? biased : 1) - exponentBias(type);
    return RealParts{digits << shift, exponent + 63 - int(fraction + shift)};
}
inline U64 scalePower(uint type, U64 bits, int power) {
    U64 magnitude = bits & ~signBit(type);
    if (!power || !magnitude || magnitude >= infinityBits(type)) return bits;
    RealParts p = splitReal(type, magnitude);
    return (bits & signBit(type)) | roundReal(type, p.exponent + power, p.significand);
}
inline U64 integerToReal(uint type, U64 bits, bool negative) {
    return (negative ? signBit(type) : 0) | scaledReal(type, 0, negative ? U64(0) - bits : bits);
}
inline U64 resizeReal(uint type, U64 bits, uint from) {
    if (widthShift(type) == widthShift(from)) return bits;
    U64 sign = bits & signBit(from) ? signBit(type) : 0;
    U64 magnitude = bits & ~signBit(from);
    if (!magnitude) return sign;
    if (magnitude >= infinityBits(from)) {
        U64 payload = magnitude - infinityBits(from);
        if (payload) {
            uint dst = fractionBits(type), src = fractionBits(from);
            payload = dst > src ? payload << (dst - src) : payload >> (src - dst);
            payload |= U64(1) << (fractionBits(type) - 1);
        }
        return sign | infinityBits(type) | payload;
    }
    RealParts p = splitReal(from, magnitude);
    return sign | roundReal(type, p.exponent, p.significand);
}
inline U64 truncateReal(uint type, U64 bits, uint from, REF uint &invalid) {
    U64 magnitude = bits & ~signBit(from);
    if (booleanType(type)) return magnitude != 0;
    // A binary16 all-ones exponent is smaller than a 32-bit integer's
    // range. Reject infinities and NaNs before treating it as a scale.
    if (magnitude >= infinityBits(from)) { invalid = 1; return 0; }
    if (magnitude < (U64(exponentBias(from)) << fractionBits(from))) return 0;
    bool negative = (bits & signBit(from)) != 0;
    RealParts p = splitReal(from, magnitude);
    uint width = 8u << widthShift(type);
    if (p.exponent >= int(width) || (negative && unsignedInteger(type))) {
        invalid = 1;
        return 0;
    }
    U64 value = p.significand >> (63 - p.exponent);
    if (!unsignedInteger(type) && value > (U64(1) << (width - 1)) - uint(!negative)) invalid = 1;
    return negative ? U64(0) - value : value;
}

// Round the full product only once. Four 32-bit products supply its
// upper word and whether any discarded bit in the lower word was set.
inline U64 productDigits(U64 a, U64 b) {
    U64 low = U64(uint(a)) * uint(b);
    U64 x = (a >> 32) * uint(b) + (low >> 32);
    U64 y = (b >> 32) * uint(a) + uint(x);
    U64 high = (a >> 32) * (b >> 32) + (x >> 32) + (y >> 32);
    return high | uint(uint(low) || uint(y));
}
inline U64 alignDigits(U64 digits, uint distance) {
    if (!distance) return digits;
    if (distance >= 64) return uint(digits != 0);
    return (digits >> distance) | uint((digits << (64 - distance)) != 0);
}
inline bool realComparison(uint op, uint type, U64 x, U64 y) {
    U64 sign = signBit(type);
    U64 a = x & ~sign, b = y & ~sign;
    if (a > infinityBits(type) || b > infinityBits(type)) return op == Ne;
    bool equal = x == y || !(a | b);
    if (op == Eq) return equal;
    if (op == Ne) return !equal;
    if (equal) return op == Le || op == Ge;
    bool less = ((x ^ y) & sign) ? (x & sign) != 0 : (x & sign) ? a > b : a < b;
    return (op == '<' || op == Le) ? less : !less;
}

// Arithmetic for static initializers. Runtime expressions use native
// arm64 FP instructions. No host floating-point environment is involved.
MC_NOINLINE inline U64 realArithmetic(uint op, uint type, U64 x, U64 y) {
    U64 sign = signBit(type), infinity = infinityBits(type);
    U64 quiet = U64(1) << (fractionBits(type) - 1);
    U64 a = x & ~sign, b = y & ~sign;
    if (a > infinity) return x | quiet;
    if (b > infinity) return y | quiet;
    if (op == '+' || op == '-') {
        if (op == '-') y ^= sign;
        if (a < b) {
            U64 tmp = x; x = y; y = tmp;
            tmp = a; a = b; b = tmp;
        }
        bool subtract = ((x ^ y) & sign) != 0;
        if (a == infinity) return subtract && b == infinity ? infinity | quiet : x;
        if (a == b && subtract) return 0;
        if (!b) return x;
        RealParts left = splitReal(type, a);
        RealParts right = splitReal(type, b);
        // Leave a carry bit for addition. Each source initially has at
        // least eleven zero low bits, so cancellation remains exact.
        U64 upper = left.significand >> 1;
        U64 lower = alignDigits(right.significand, uint(left.exponent - right.exponent + 1));
        U64 digits = subtract ? upper - lower : upper + lower;
        return (x & sign) | scaledReal(type, left.exponent - 62, digits);
    }
    U64 resultSign = (x ^ y) & sign;
    if (op == '*') {
        if ((!a && b == infinity) || (!b && a == infinity)) return infinity | quiet;
        if (a == infinity || b == infinity) return resultSign | infinity;
        if (!a || !b) return resultSign;
        RealParts left = splitReal(type, a);
        RealParts right = splitReal(type, b);
        U64 product = productDigits(left.significand, right.significand);
        return resultSign | scaledReal(type, left.exponent + right.exponent - 62, product);
    }
    if ((!a && !b) || (a == infinity && b == infinity)) return infinity | quiet;
    if (!b || a == infinity) return resultSign | infinity;
    if (!a || b == infinity) return resultSign;
    RealParts left = splitReal(type, a);
    RealParts right = splitReal(type, b);
    return resultSign | ratioReal(type, left.exponent - right.exponent, left.significand, right.significand);
}

} // namespace mc
