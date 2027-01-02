#pragma once
#include "core.h"
#include "floating.h"

namespace mc {

// A pending cast holds a complete pointer type, including the tag index.
enum : uint { ConstantEnd = 1u << 15, CastFlag = 1u << 31 };
struct Records;
struct Row;
inline uint typeSize(DEV const Records *r, uint type);

// The same pointer conversions apply in static and runtime expressions.
// Type-only constant expressions have no function or block-local tables.
struct PointerContext {
    DEV const Records *records;
    DEV const Symbol *symbols = nullptr;
    DEV const Row *rows = nullptr;
    uint count = 0;
    uint completeRows(REF uint &a, REF uint &b, REF uint *path = nullptr) const;
    void complete(REF uint &a, REF uint &b) const;
};
inline uint precedence(uint k) {
    if (k & CastFlag) return 11;
    switch (k) {
        case Or: return 1;
        case And: return 2;
        case '|': return 3;
        case '^': return 4;
        case '&': return 5;
        case Eq: case Ne: return 6;
        case '<': case '>': case Le: case Ge: return 7;
        case Shl: case Shr: return 8;
        case '+': case '-': return 9;
        case '*': case '/': case '%': return 10;
        case Neg: case Positive: case '!': case '~': case AddressOf: case Dereference: case RealPart: case ImagPart:
        case ScalarCast: case VoidCast: case SizeOf: case PreInc: case PreDec: return 11;
        default: return 0;
    }
}

inline bool assignmentOperator(uint k) { return k == '=' || (k >= AddEq && k <= ShrEq); }

// Below || come conditional, assignment and comma, in that order.
// '?' delimits the middle arm. Assignments associate to the right, while
// a second comma finishes the previous pair before starting the next.
inline bool reduceBefore(uint top, uint incoming, uint prec) {
    if (top == ':') return !prec && incoming != '?';
    if (top == ',' || assignmentOperator(top))
        return !prec && incoming != '?' && !assignmentOperator(incoming);
    uint rank = precedence(top);
    return rank && rank >= prec;
}

// All intermediate arithmetic uses unsigned bits. Canonical values are
// sign-extended or zero-extended to 64 bits according to the C result type.
inline U64 integerBits(U64 value, uint type) {
    if (floating(type)) return wideType(type) ? value : halfPrecision(type) ? value & 65535u : uint(value);
    if (booleanType(type)) return value != 0;
    uint scale = widthShift(type);
    if (scale == 3) return value;
    uint bits = 8u << scale;
    U64 sign = unsignedInteger(type) ? 0 : U64(1) << (bits - 1);
    value &= (U64(1) << bits) - 1;
    return (value ^ sign) - sign;
}

// A symbolic address uses low for the byte offset and high for the
// relocation target (None for null). Keep the original byte bounds across
// casts. The current pointee type supplies the stride for each operation.
struct ConstValue {
    uint low, high, type, invalid;
    uint begin, end;
    U64 bits() const { return (U64(high) << 32) | low; }
    // Only pointer constants need bounds. Reuse the same two words for
    // the second floating value, keeping every expression stack unchanged.
    U64 imaginary() const { return (U64(end) << 32) | begin; }
    bool truth() const {
        if (floating(type)) return ((bits() | imaginary()) & ~signBit(type)) != 0;
        // An absolute pointer has no relocation. Its high word occupies
        // begin, which is otherwise the start of a symbolic address range.
        return pointer(type) ? high != None || low || begin : bits() != 0;
    }
    uint armType() const {
        return !pointer(type) && !floating(type) && !bits() && !invalid ? type | ZeroFlag : type;
    }
};
inline ConstValue constantValue(U64 x, uint type, uint invalid = 0) {
    x = integerBits(x, type);
    return ConstValue{uint(x), uint(x >> 32), type, invalid, 0, 0};
}
inline ConstValue pairValue(U64 x, U64 y, uint type, uint invalid) {
    return ConstValue{uint(x), uint(x >> 32), type, invalid, uint(y), uint(y >> 32)};
}
MC_NOINLINE inline ConstValue numericConstant(ConstValue value, uint to) {
    U64 x = value.bits();
    if (booleanType(to)) return constantValue(value.truth(), to, value.invalid);
    if (floating(to)) {
        x = floating(value.type) ? resizeReal(to, x, value.type)
            : integerToReal(to, x, !unsignedInteger(value.type) && (x >> 63));
        if (complexType(to) && complexType(value.type))
            return pairValue(x, resizeReal(to, value.imaginary(), value.type), to, value.invalid);
    } else if (floating(value.type)) x = truncateReal(to, x, value.type, value.invalid);
    return constantValue(x, to, value.invalid);
}

// C99 G.5.1 represents a complex infinity by the direction of its
// infinite components. Retain signs even on components that become zero.
inline U64 pairDirection(uint type, U64 value, bool infinite) {
    U64 magnitude = value & ~signBit(type);
    if (!infinite && magnitude <= infinityBits(type)) return value;
    U64 unit = U64(exponentBias(type)) << fractionBits(type);
    return (value & signBit(type)) | (magnitude == infinityBits(type) ? unit : 0);
}
MC_NOINLINE inline ConstValue recoverPair(uint type, U64 x, U64 y, U64 u, U64 v, bool divide, uint invalid) {
    U64 sign = signBit(type), inf = infinityBits(type);
    bool left = (x & ~sign) == inf || (y & ~sign) == inf;
    bool right = (u & ~sign) == inf || (v & ~sign) == inf;
    U64 multiplier = inf;
    if (divide) {
        if (!((u | v) & ~sign)) {
            multiplier |= u & sign;
            return pairValue(realArithmetic('*', type, multiplier, x), realArithmetic('*', type, multiplier, y),
                             type, invalid);
        }
        bool zero = right && (x & ~sign) < inf && (y & ~sign) < inf;
        if (zero) multiplier = 0;
        else if (!left || (u & ~sign) >= inf || (v & ~sign) >= inf) {
            U64 nan = inf | (U64(1) << (fractionBits(type) - 1));
            return pairValue(nan, nan, type, invalid);
        }
    }
    x = pairDirection(type, x, left);
    y = pairDirection(type, y, left);
    u = pairDirection(type, u, right);
    v = pairDirection(type, v, right);
    U64 re = realArithmetic(divide ? '+' : '-', type, realArithmetic('*', type, x, u), realArithmetic('*', type, y, v));
    U64 im = realArithmetic(divide ? '-' : '+', type, realArithmetic('*', type, y, u), realArithmetic('*', type, x, v));
    return pairValue(realArithmetic('*', type, multiplier, re), realArithmetic('*', type, multiplier, im), type, invalid);
}

// Use the integer IEEE-754 evaluator for both components. Keep the real
// operand's domain in mixed expressions, including the sign of a zero
// imaginary part and any infinity in a component that is carried through.
MC_NOINLINE inline ConstValue pairArithmetic(uint op, uint type, ConstValue left, ConstValue right) {
    bool lhs = complexType(left.type), rhs = complexType(right.type);
    ConstValue a = numericConstant(left, type), b = numericConstant(right, type);
    U64 x = a.bits(), y = a.imaginary(), u = b.bits(), v = b.imaginary();
    uint invalid = a.invalid | b.invalid;
    U64 re = 0, im = 0;
    if (op == Eq || op == Ne) {
        bool same = realComparison(Eq, type, x, u) && realComparison(Eq, type, y, v);
        return constantValue(same == (op == Eq), IntType, invalid);
    }
    if (op == '+' || op == '-') {
        re = realArithmetic(op, type, x, u);
        im = !rhs ? y : !lhs ? (op == '-' ? v ^ signBit(type) : v) : realArithmetic(op, type, y, v);
    } else if (op == '*' && (!lhs || !rhs)) {
        re = realArithmetic('*', type, x, u);
        im = realArithmetic('*', type, lhs ? y : x, lhs ? u : v);
    } else if (op == '*') {
        U64 xu = realArithmetic('*', type, x, u), yv = realArithmetic('*', type, y, v);
        U64 xv = realArithmetic('*', type, x, v), yu = realArithmetic('*', type, y, u);
        re = realArithmetic('-', type, xu, yv);
        im = realArithmetic('+', type, xv, yu);
        U64 mask = ~signBit(type), inf = infinityBits(type);
        if ((re & mask) > inf && (im & mask) > inf &&
            ((x & mask) == inf || (y & mask) == inf || (u & mask) == inf || (v & mask) == inf ||
             (xu & mask) == inf || (yv & mask) == inf || (xv & mask) == inf || (yu & mask) == inf))
            return recoverPair(type, x, y, u, v, false, invalid);
    } else if (!rhs) {
        re = realArithmetic('/', type, x, u);
        im = realArithmetic('/', type, y, u);
    } else {
        // Scale the denominator by its largest binary exponent before
        // squaring, then undo that scale on the two quotients.
        U64 au = u & ~signBit(type), av = v & ~signBit(type);
        U64 large = au > av ? au : av;
        int exponent = large && large < infinityBits(type) ? splitReal(type, large).exponent : 0;
        u = scalePower(type, u, -exponent);
        v = scalePower(type, v, -exponent);
        U64 den = realArithmetic('+', type, realArithmetic('*', type, u, u), realArithmetic('*', type, v, v));
        U64 real = realArithmetic('+', type, realArithmetic('*', type, x, u), realArithmetic('*', type, y, v));
        U64 imag = realArithmetic('-', type, realArithmetic('*', type, y, u), realArithmetic('*', type, x, v));
        re = scalePower(type, realArithmetic('/', type, real, den), -exponent);
        im = scalePower(type, realArithmetic('/', type, imag, den), -exponent);
        if ((re & ~signBit(type)) > infinityBits(type) && (im & ~signBit(type)) > infinityBits(type))
            return recoverPair(type, x, y, u, v, true, invalid);
    }
    return pairValue(re, im, type, invalid);
}
// Extents are positive element counts. Check both halves before narrowing
// so a negative value or a large 64-bit result cannot wrap to a small array.
inline bool validBound(ConstValue value) {
    return !floating(value.type) && !pointerOrNull(value.type) && !value.high && value.low && value.low < DeferredBound;
}
struct ConstantStack {
    uint ops[MaxOps];
    ConstValue values[MaxValues];
};
struct ConstantExpression {
    DEV ConstantStack *stack;
    bool preprocessor = false, gnu = false;
    uint pending = 0, count = 0;
    bool need = true, full = false, checkRange = false, addresses = false;
    DEV const Records *records = nullptr;
    DEV const Symbol *symbols = nullptr;
    uint dimensions = 0, selections = 0;
    DEV const Row *rows = nullptr;
    uint rowCount = 0;

    uint logicalType() const { return preprocessor ? LongType : IntType; }

    // A comma can terminate an enumerator or an initializer only outside
    // parentheses, subscripts and the middle operand of a conditional.
    bool listSeparator() const {
        for (uint j = pending; j; --j) {
            uint k = stack->ops[j - 1];
            if (k == '(' || k == Subscript || k == '?' || k == Generic || k == ChooseExpr || groupedBuiltin(k)) return false;
        }
        return true;
    }

    bool probing() const {
        for (uint j = pending; j; --j)
            if (stack->ops[j - 1] == ConstantP) return true;
        return false;
    }
    bool controlling() const {
        for (uint j = pending; j; --j)
            if (stack->ops[j - 1] == Generic || stack->ops[j - 1] == ConstantP) return true;
        return false;
    }
    bool selecting() const {
        return pending && (stack->ops[pending - 1] == Generic || stack->ops[pending - 1] == ChooseExpr);
    }
    bool unevaluated() const {
        for (uint j = pending; j; --j)
            if (stack->ops[j - 1] == SizeOf || stack->ops[j - 1] == Generic ||
                stack->ops[j - 1] == ConstantP) return true;
        return false;
    }

    // Keep arithmetic faults with the value until the expression is reduced.
    // Unselected operands of &&, || and ?: discard division and shift errors.
    ConstValue binary(uint op, ConstValue a, ConstValue b) const {
        bool shift = op == Shl || op == Shr;
        uint type = shift ? promotedType(a.type) : arithmeticType(a.type, b.type);
        bool u = unsignedInteger(type);
        U64 x = integerBits(a.bits(), type);
        U64 y = shift ? b.bits() : integerBits(b.bits(), type);
        uint invalid = a.invalid | b.invalid;
        U64 value = 0;
        switch (op) {
            case And: return constantValue(x && y, logicalType(), x ? invalid : a.invalid);
            case Or: return constantValue(x || y, logicalType(), x ? a.invalid : invalid);
            case '+': value = x + y; break;
            case '-': value = x - y; break;
            case '*': value = x * y; break;
            case '/': case '%': {
                U64 minimum = wideType(type) ? (U64(1) << 63) : 0xffffffff80000000ul;
                if (!y || (!u && x == minimum && y == ~U64(0))) invalid = 1;
                else if (u) value = op == '/' ? x / y : x % y;
                else value = U64(op == '/' ? long(x) / long(y) : long(x) % long(y));
                break;
            }
            case Shl: case Shr:
                if (y >= (wideType(type) ? 64u : 32u)) invalid = 1;
                else if (op == Shl) value = x << uint(y);
                else value = u ? x >> uint(y) : U64(long(x) >> uint(y));
                break;
            case Eq: value = x == y; break;
            case Ne: value = x != y; break;
            case Ge: value = u ? x >= y : long(x) >= long(y); break;
            case Le: value = u ? x <= y : long(x) <= long(y); break;
            case '<': value = u ? x < y : long(x) < long(y); break;
            case '>': value = u ? x > y : long(x) > long(y); break;
            case '&': value = x & y; break;
            case '|': value = x | y; break;
            case '^': value = x ^ y; break;
            default: invalid = 1;
        }
        // Do not let signed overflow turn an oversized bound into a
        // plausible allocation. Unsigned operations still wrap in C.
        if (checkRange && !u) {
            U64 sign = U64(1) << (wideType(type) ? 63 : 31);
            if (op == '+') invalid |= ((x ^ value) & (y ^ value) & sign) != 0;
            if (op == '-') invalid |= ((x ^ y) & (x ^ value) & sign) != 0;
            if (op == Shl && !invalid) invalid |= x > ((sign - 1) >> uint(y));
            if (op == '*' && x) {
                U64 magnitude = sign - 1 + uint(((x ^ y) & sign) != 0);
                U64 lhs = x & sign ? U64(0) - x : x;
                U64 rhs = y & sign ? U64(0) - y : y;
                invalid |= rhs > magnitude / lhs;
            }
        }
        return constantValue(value, comparison(op) ? logicalType() : type, invalid);
    }

    bool reduce(uint op) {
        if (!count) return false;
        ConstValue b = stack->values[--count];
        if (op == ConstantP) {
            // A variable has a known type but carries the invalid-value
            // flag. Relocations also depend on values outside this unit.
            bool known = !b.invalid && !record(b.type) && !isVoid(b.type) &&
                         (!pointer(b.type) || (b.high == None && !b.low && !b.begin));
            stack->values[count++] = constantValue(known, IntType);
            return true;
        }
        if (op == (CastFlag | VoidType)) {
            // Keep a type for comma, conditional and nested void casts.
            // No evaluated initializer or integer constant can use it.
            stack->values[count++] = ConstValue{0, 0, VoidType, 1, 0, 0};
            return true;
        }
        if ((isVoid(b.type) || record(b.type)) && op != SizeOf && op != ',' && op != ':') return false;
        if (op == ',') {
            // Only unevaluated subexpressions may contain this operator.
            // sizeof or a skipped branch can discard the invalid flag.
            if (!count) return false;
            b.invalid = 1;
            stack->values[count - 1] = b;
        } else if (op == ':') {
            if (count < 2) return false;
            ConstValue a = stack->values[--count];
            ConstValue test = stack->values[count - 1];
            if (isVoid(test.type) || record(test.type)) return false;
            uint left = a.armType(), right = b.armType();
            if (records && pointer(left) && pointer(right)) PointerContext{records, symbols, rows, rowCount}.complete(left, right);
            uint type = preprocessor ? arithmeticType(a.type, b.type) : conditionalType(left, right, gnu);
            if (type == None) return false;
            ConstValue chosen = test.truth() ? a : b;
            if (pointer(type)) {
                if (!pointer(chosen.type)) { chosen.begin = chosen.high; chosen.high = None; }
                chosen.type = type;
            } else chosen = numericConstant(chosen, type);
            chosen.invalid |= test.invalid;
            stack->values[count - 1] = chosen;
        } else if (op == UnorderedComma) {
            if (!count) return false;
            ConstValue a = stack->values[count - 1];
            if (!unorderedPair(a.type, b.type)) return false;
            bool x = floating(a.type) && (a.bits() & ~signBit(a.type)) > infinityBits(a.type);
            bool y = floating(b.type) && (b.bits() & ~signBit(b.type)) > infinityBits(b.type);
            stack->values[count - 1] = constantValue(uint(x || y), IntType, a.invalid | b.invalid);
        } else if (op == ComplexComma) {
            if (!count || !floating(b.type) || complexType(b.type) || halfPrecision(b.type)) return false;
            ConstValue a = stack->values[count - 1];
            if (signatureType(a.type) != signatureType(b.type)) return false;
            stack->values[count - 1] = pairValue(a.bits(), b.bits(), baseType(b.type) | 1, a.invalid | b.invalid);
        } else if (op == RealPart || op == ImagPart) {
            if (pointerOrNull(b.type)) return false;
            stack->values[count++] = constantValue(op == RealPart ? b.bits() : b.imaginary(),
                                                    componentType(b.type), b.invalid);
        } else if (realPredicate(op)) {
            if (!floating(b.type) || complexType(b.type)) return false;
            U64 sign = signBit(b.type), magnitude = b.bits() & ~sign;
            uint category = magnitude > infinityBits(b.type) ? 1 : magnitude == infinityBits(b.type) ? 2 :
                            !magnitude ? 3 : (magnitude >> fractionBits(b.type)) ? 4 : 5;
            uint value = op == RealSign ? uint((b.bits() & sign) != 0) :
                         op == RealNaN ? uint(category == 1) : op == RealInfinite ? uint(category == 2) :
                         op == RealFinite ? uint(category > 2) : op == RealNormal ? uint(category == 4) : category;
            stack->values[count++] = constantValue(value, IntType, b.invalid);
        } else if (bitQuery(op)) {
            if (pointerOrNull(b.type) || record(b.type)) return false;
            b = numericConstant(b, queryType(op));
            uint width = wideType(b.type) ? 64 : 32;
            U64 x = width == 64 ? b.bits() : b.low;
            uint k = queryKind(op), n = 0;
            if (k == Popcount || k == Parity) {
                while (x) { ++n; x &= x - 1; }
                if (k == Parity) n &= 1;
            } else if (k == Ctz || k == Ffs) {
                if (x) {
                    while (!(x & 1)) { x >>= 1; ++n; }
                    n += uint(k == Ffs);
                } else if (k == Ctz) b.invalid = 1;
            } else {
                U64 bit = U64(1) << (width - 1);
                if (k == Clrsb) {
                    if (x & bit) x = ~x;
                    bit >>= 1;
                } else if (!x) b.invalid = 1;
                while (bit && !(x & bit)) { bit >>= 1; ++n; }
            }
            stack->values[count++] = constantValue(n, IntType, b.invalid);
        } else if (byteSwap(op)) {
            if (pointerOrNull(b.type)) return false;
            uint type = byteSwapType(op);
            if (floating(b.type)) b = numericConstant(b, type);
            U64 x = b.bits(), reversed = 0;
            for (uint j = 0; j < (1u << widthShift(type)); ++j) {
                reversed = (reversed << 8) | (x & 255);
                x >>= 8;
            }
            stack->values[count++] = constantValue(reversed, type, b.invalid);
        } else if (op == SizeOf) {
            uint bytes = typeSize(records, b.type);
            if (!bytes) return false;
            stack->values[count++] = constantValue(bytes, SizeType);
        } else if (op == Dereference) {
            // Only sizeof may consume this type. Never read the address.
            if (!objectPointer(b.type) || voidPointer(b.type)) return false;
            uint type = pointee(b.type);
            if (!typeSize(records, type)) return false;
            stack->values[count++] = ConstValue{0, 0, type, 1, 0, 0};
        } else if (op == (CastFlag | NullptrType)) {
            if (!nullLiteral(b.armType())) return false;
            stack->values[count++] = constantValue(0, NullptrType, b.invalid);
        } else if ((op & CastFlag) && pointer(op)) {
            uint type = pointerCast(op & ~CastFlag, b.armType(), gnu);
            if (type == None) return false;
            if (!pointer(b.type)) { b.begin = b.high; b.high = None; }
            b.type = type;
            stack->values[count++] = b;
        } else if (precedence(op) == 11) {
            if (!preprocessor && pointerOrNull(b.type) && op != '!' && !((op & CastFlag) && booleanType(op)))
                return false;
            if (!preprocessor && (floating(b.type) || ((op & CastFlag) && floating(op)))) {
                if (op & CastFlag) b = numericConstant(b, op & ~CastFlag);
                else if (op == '!') b = constantValue(!b.truth(), IntType, b.invalid);
                else if (op == Neg || (op == '~' && complexType(b.type))) {
                    U64 sign = signBit(b.type);
                    b = pairValue(b.bits() ^ (op == Neg ? sign : 0), b.imaginary() ^ (complexType(b.type) ? sign : 0),
                                  b.type, b.invalid);
                }
                else if (op != Positive) return false;
                stack->values[count++] = b;
                return true;
            }
            uint type = promotedType(b.type);
            U64 value = pointer(b.type) ? b.truth() : b.bits();
            if (op & CastFlag) type = op & ~CastFlag;
            if (op == Neg) {
                if (checkRange && !unsignedInteger(type))
                    b.invalid |= value == (wideType(type) ? (U64(1) << 63) : 0xffffffff80000000ul);
                value = U64(0) - value;
            }
            if (op == '!') { value = !b.truth(); type = logicalType(); }
            if (op == '~') value = ~value;
            stack->values[count++] = constantValue(value, type, b.invalid);
        } else {
            if (!count) return false;
            ConstValue a = stack->values[count - 1];
            if (isVoid(a.type) || record(a.type)) return false;
            if (!preprocessor && (pointerOrNull(a.type) || pointerOrNull(b.type))) {
                if (op == And || op == Or) {
                    a = constantValue(a.truth(), IntType, a.invalid);
                    b = constantValue(b.truth(), IntType, b.invalid);
                } else if (op == Eq || op == Ne) {
                    uint left = a.armType(), right = b.armType();
                    if (records && pointer(left) && pointer(right)) PointerContext{records, symbols, rows, rowCount}.complete(left, right);
                    if (!pointerEquality(left, right, gnu) || (a.truth() && b.truth())) return false;
                    bool equal = a.truth() == b.truth();
                    stack->values[count - 1] = constantValue(op == Eq ? equal : !equal, IntType, a.invalid | b.invalid);
                    return true;
                } else {
                    if (nullType(a.type) || nullType(b.type) ||
                        (op != '+' && op != '-') || pointer(a.type) == pointer(b.type) ||
                        (op == '-' && pointer(b.type))) return false;
                    ConstValue address = pointer(a.type) ? a : b;
                    ConstValue index = pointer(a.type) ? b : a;
                    if (voidPointer(address.type) || functionPointer(address.type) || floating(index.type)) return false;
                    uint stride = typeSize(records, pointee(address.type));
                    if (!stride) return false;
                    U64 n = index.bits();
                    bool negative = !unsignedInteger(index.type) && long(n) < 0;
                    if (negative) n = U64(0) - n;
                    bool subtract = (op == '-') != negative;
                    uint room = subtract ? address.low - address.begin : address.end - address.low;
                    if (address.high == None || index.invalid || n > room / stride) address.invalid = 1;
                    else if (subtract) address.low -= uint(n) * stride;
                    else address.low += uint(n) * stride;
                    stack->values[count - 1] = address;
                    return true;
                }
            }
            if (!preprocessor && (floating(a.type) || floating(b.type))) {
                if (op == And || op == Or) {
                    a = constantValue(a.truth(), IntType, a.invalid);
                    b = constantValue(b.truth(), IntType, b.invalid);
                } else {
                    if (!comparison(op) && op != '+' && op != '-' && op != '*' && op != '/') return false;
                    uint type = arithmeticType(a.type, b.type);
                    if (complexType(type)) {
                        if (comparison(op) && op != Eq && op != Ne) return false;
                        stack->values[count - 1] = pairArithmetic(op, type, a, b);
                        return true;
                    }
                    U64 x = numericConstant(a, type).bits(), y = numericConstant(b, type).bits();
                    U64 bits = comparison(op) ? U64(realComparison(op, type, x, y)) : realArithmetic(op, type, x, y);
                    stack->values[count - 1] = constantValue(bits, comparison(op) ? IntType : type, a.invalid | b.invalid);
                    return true;
                }
            }
            stack->values[count - 1] = binary(op, a, b);
        }
        return true;
    }

    bool push(ConstValue value) {
        if (!need) return false;
        if (count == MaxValues) { full = true; return false; }
        stack->values[count++] = value;
        need = false;
        return true;
    }

    // Keep each sizeof(T[...]) on the existing expression stack. The
    // pending subscript separates the running byte count from its bound.
    bool beginSize(uint bytes) {
        if (!push(constantValue(bytes, SizeType))) return false;
        ++dimensions;
        need = true;
        return add(Subscript, 0, 0);
    }
    bool finishSize(uint next) {
        if (!add(']', 0, 0) || count < 2 || (next != '[' && next != ')')) return false;
        ConstValue n = stack->values[--count];
        DEV ConstValue &bytes = stack->values[count - 1];
        if (n.invalid || !validBound(n) || !bytes.low || n.low > None / bytes.low) return false;
        bytes.low *= n.low;
        if (next == ')') { --dimensions; return true; }
        need = true;
        return add(Subscript, 0, 0);
    }

    bool add(uint k, U64 value, uint type = IntType) {
        if (k == Number) {
            // Also fold real predicates in integer contexts such as
            // static assertions. Keep the ordinary cast rule elsewhere.
            if (floating(type) && !addresses && !unevaluated()) {
                uint j = pending;
                while (j && stack->ops[j - 1] == '(') --j;
                if (!j || !(stack->ops[j - 1] & CastFlag) || floating(stack->ops[j - 1])) {
                    while (j && !realPredicate(stack->ops[j - 1]) &&
                           stack->ops[j - 1] != Unordered && stack->ops[j - 1] != UnorderedComma) --j;
                    if (!j) return false;
                }
            }
            return push(complexType(type) ? pairValue(0, value, type, 0) : constantValue(value, type));
        }
        if (need) {
            if (k == '-') k = Neg;
            if (k == '+') k = Positive;
            if (k == '*' && unevaluated()) k = Dereference;
            if ((k & CastFlag) && pointer(k) && !addresses && !unevaluated()) return false;
            if (k != '(' && k != Generic && k != ChooseExpr && k != Subscript && k != SizeOf && k != Dereference && k != Neg && k != Positive &&
                k != '!' && k != '~' && k != RealPart && k != ImagPart && !pairedBuiltin(k) &&
                !unaryBuiltin(k) && !(k & CastFlag)) return false;
        } else {
            uint prec = precedence(k);
            if (k != ')' && k != ']' && k != '?' && k != ':' && k != ',' && k != ConstantEnd &&
                (!prec || prec == 11)) return false;
            while (pending && reduceBefore(stack->ops[pending - 1], k, prec)) {
                if (!reduce(stack->ops[--pending])) return false;
            }
            if (k == ConstantEnd) return !pending && count == 1 && !stack->values[0].invalid;
            if (k == ',' && selecting()) return true;
            if (pending && pairedBuiltin(stack->ops[pending - 1])) {
                if (k != ',') return false;
                stack->ops[pending - 1] = stack->ops[pending - 1] == MakeComplex ? ComplexComma : UnorderedComma;
                need = true;
                return true;
            }
            if (pending && groupedBuiltin(stack->ops[pending - 1])) {
                if (k == ')') return reduce(stack->ops[--pending]);
                if (k == ',') return false;
            }
            if (k == ')' || k == ']') {
                if (!pending || stack->ops[pending - 1] != (k == ')' ? uint('(') : uint(Subscript))) return false;
                --pending;
                return true;
            }
            if (k == ':') {
                if (!pending || stack->ops[pending - 1] != '?') return false;
                --pending;
            }
        }
        if (pending == MaxOps) { full = true; return false; }
        stack->ops[pending++] = k;
        need = true;
        return true;
    }
};
} // namespace mc
