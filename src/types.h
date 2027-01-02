#pragma once
#include "lexer.h"
#include "constants.h"
#ifndef __METAL_VERSION__
#include <new>
#endif

namespace mc {
inline Diagnostic issue(Token t, uint error) {
    uint lex = lexicalError(t.kind);
    return Diagnostic{lex ? lex : error, t.pos};
}

// Skip a chunk only when none of its closing braces can end this body.
inline uint bodyEnd(DEV const Token *ts, DEV const Chunk *chunks, uint i, uint n) {
    int depth = 1;
    while (i < n) {
        uint b = ts[i].pos / ChunkSize;
        if (chunks[b].first == i && depth + chunks[b].minimum > 0) {
            depth += chunks[b].net;
            i += chunks[b].count;
            continue;
        }
        uint k = ts[i++].kind;
        if (k == '{') ++depth;
        if (k == '}' && --depth == 0) return i;
    }
    return None;
}

// The bit cursor can add two full members before rejecting an oversized
// record. Keep that sum within 32 bits. Object allocation has separate caps.
enum : uint { MaxRecords = 512, MaxEnums = 128, MaxFields = 4096, MaxRecordBytes = 128u << 20, MaxAliases = 2048,
              MaxRows = 256, MaxLocalRows = 64, MaxDimensions = 8,
              MaxCallbacks = 512, IndirectCall = 1u << 31 };
struct Field {
    uint name, type, extent, offset;
    uint bits = 0; // width and low bit within the first byte
    uint outer = None, next = None; // enclosing anonymous field and next visible name
};
// A bit-field occupies just the bytes intersecting its bit range. Neither
// a read nor a read-modify-write may cover a neighboring ordinary field.
enum : uint {
    FieldRange = 1023, FieldUnsigned = 1u << 10, FieldBoolean = 1u << 11,
    FieldVolatile = 1u << 12, FieldTemporary = 1u << 13, FieldInitial = 1u << 14,
    BitPlace = 1u << 15
};
inline uint fieldWidth(uint bits) { return (bits & FieldRange) >> 3; }
inline uint fieldBytes(uint bits) { return ((bits & 7) + fieldWidth(bits) + 7) / 8; }
inline bool bitPlace(uint place) { return place != None && (place & BitPlace); }
inline uint bitLocation(uint bits, uint type) {
    return BitPlace | bits | (unsignedInteger(type) ? FieldUnsigned : 0) |
           (booleanType(type) ? FieldBoolean : 0) | (isVolatile(type) ? FieldVolatile : 0);
}
inline uint bitValueType(uint bits, uint type) {
    uint width = fieldWidth(bits);
    if (booleanType(type) || width > 32) return type;
    uint promoted = width == 32 && unsignedInteger(type) ? UIntType : IntType;
    return qualify(promoted, qualifiers(type));
}
// The ABI groups short vectors of equal width even when the lane types
// differ. Keep them distinct from floating scalars of the same size.
enum : uint { Vector64Class = 28, Vector128Class = 29 };
inline uint fpShift(uint fp) { return fp == Vector128Class ? 4 : widthShift(fp); }

struct Record {
    uint name, first, count, bytes, alignment, memberQualifiers;
    uint fp = 0; // scalar or short-vector class of a homogeneous aggregate
    uint isUnion = 0, end = None;
    uint firstVisible = None, lastVisible = None;
    uint flexible = 0;
    uint atomicAlignment = 0; // minimum alignment for embedded atomic objects
};
struct MemberAttrs {
    Alignment alignment;
    uint tight;
};
struct RecordFrame {
    uint start, head, open;
    MemberAttrs attrs;
};
// A constexpr object occupies the ordinary namespace but keeps its
// address and storage. Its extent slot points to the initializer token.
enum : uint { ConstantObject = None - 1, ObjectUse = 1u << 31, OrderedUse = 1u << 30 };
struct Alias {
    // For enumerators, type == None and extent holds the low word.
    // The name token holds the upper word and the final integer type.
    uint name, type, extent, end, previous;
};
// The slot itself identifies the tag. Use the bits above the rank for
// declaration state so fixed enums cost no additional per-file storage.
enum : uint { FixedDeclaration = 1u << 5, FixedDefinition = 1u << 6 };
struct EnumTag {
    uint name, end, representation;
};
inline uint enumType(uint id, uint representation) {
    return ((id + 1) << TagShift) | baseType(representation);
}
// Arrays keep their outer bound on the object. For each inner dimension,
// bytes holds a fixed stride or the parser's reference to a saved size.
// A variable row in a shared signature has no runtime storage yet.
struct Row {
    uint type, extent, bytes;
};
struct GenericType { uint type, extent; };
struct Selection { uint first, stop, after; };
struct GenericScratch {
    GenericType types[MaxValues];
    Selection spans[MaxOps];
};
// One header holds the scratch used for ordered declarations. The
// following pages hold only the tables a file can grow. Eight pages
// cover the language limits. A single page suffices for small units.
enum : uint {
    MaxTypePages = 8, PageAliases = MaxAliases / MaxTypePages, PageTags = MaxRecords / MaxTypePages,
    PageFields = MaxFields / MaxTypePages, PageCallbacks = MaxCallbacks / MaxTypePages
};
static_assert(PageAliases * MaxTypePages == MaxAliases && PageTags * MaxTypePages == MaxRecords &&
              PageFields * MaxTypePages == MaxFields && PageCallbacks * MaxTypePages == MaxCallbacks,
              "type pages must cover the exact language limits");
struct TypePage {
    Alias aliases[PageAliases];
    Record tags[PageTags];
    Field fields[PageFields];
    Symbol callbacks[PageCallbacks];
};
struct TypeWork {
    uint heads[MaxAliases];
    RecordFrame definitions[MaxFrames];
    uint vectors[2][RowType]; // by total width and unqualified lane type
    EnumTag enums[MaxEnums];
    // A nested function parameter suspends its parent's partially read signature.
    Symbol signatures[MaxFrames];
    Row rows[MaxRows];
    ConstantStack constants, indices;
    GenericScratch generic;
};
struct Records {
    uint gnu, version, plainChar, typeQueries, blockScope;
    uint aliasCount, tagCount, fieldCount, enumCount, callbackCount, rowCount, abstractRows;
    uint pages, overflow;
    union { TypeWork work; TypePage items; };

    // Called only by ordered type and declaration passes, before an
    // insertion. Never let a dense input spill into the next file.
    bool fits(uint count, uint perPage) DEV {
        if (count <= pages * perPage) return true;
        overflow = 1;
        return false;
    }
#ifndef __METAL_VERSION__
    // CPU storage is reused. Start the lifetime of the correct union
    // member whenever a page changes roles between compilations.
    Records() : pages(None) {}
    void activate(uint n) {
        if (n && (!pages || pages == None)) ::new (&work) TypeWork;
        if (!n && pages) ::new (&items) TypePage;
        pages = n;
    }
#endif
};
template<class T> inline DEV auto &typeAlias(DEV T *r, uint i) {
    return r[1 + i / PageAliases].items.aliases[i % PageAliases];
}
template<class T> inline DEV auto &recordTag(DEV T *r, uint i) {
    return r[1 + i / PageTags].items.tags[i % PageTags];
}
template<class T> inline DEV auto &recordField(DEV T *r, uint i) {
    return r[1 + i / PageFields].items.fields[i % PageFields];
}
template<class T> inline DEV auto &callbackSignature(DEV T *r, uint i) {
    return r[1 + i / PageCallbacks].items.callbacks[i % PageCallbacks];
}
inline uint tagIndex(uint type) { return ((type & ~(ZeroFlag | AtomicQual)) >> TagShift) - 1; }
inline uint vectorLane(DEV const Records *r, uint type) {
    return recordField(r, recordTag(r, tagIndex(type)).first).type;
}
inline uint signedLane(uint lane) {
    uint width = widthShift(lane);
    return width == 3 ? LongLongType : width == 2 ? IntType : width ? ShortType : SCharType;
}
inline uint comparisonLane(DEV const Records *r, uint lane) {
    // Apple Clang forms C comparison masks by element width. One-byte
    // masks use plain char, distinct from NEON's signed int8_t counts.
    return widthShift(lane) ? signedLane(lane) : r->plainChar;
}
inline bool flexibleRecord(DEV const Records *r, uint type) {
    return record(type) && recordTag(r, tagIndex(type)).flexible;
}
inline uint typeSize(DEV const Records *r, uint type) {
    if (isVoid(type) || functionType(type) || incompleteEnum(type)) return 0;
    if (row(type)) return tagIndex(type) < r->rowCount ? r->work.rows[tagIndex(type)].bytes : 0;
    return record(type) ? recordTag(r, tagIndex(type)).bytes : (complexType(type) ? 2u : 1u) << widthShift(type);
}
// const and volatile also qualify the array. restrict applies to the
// pointer element alone, so preserve it in the shared shape.
inline uint rowElement(uint type) {
    return type & ~qualifierBits(type, ConstQual | VolatileQual);
}
inline uint rowId(uint index, uint element) {
    return ((index + 1) << TagShift) | RowType | (qualifiers(element) & (ConstQual | VolatileQual));
}
inline uint findRow(DEV const Row *rows, uint count, uint type, uint extent) {
    for (uint j = 0; j < count; ++j)
        if (rows[j].type == rowElement(type) && rows[j].extent == extent) return j;
    return count;
}
inline bool variableRows(DEV const Records *r, uint type) {
    if (baseType(type) != RowType || tagIndex(type) >= r->rowCount) return false;
    Row shape = r->work.rows[tagIndex(type)];
    return !shape.bytes && shape.extent != None;
}
inline uint defineRow(DEV Records *r, uint type, uint extent) {
    if (flexibleRecord(r, type)) return None;
    uint index = findRow(r->work.rows, r->rowCount, type, extent);
    if (index == MaxRows) return None;
    if (index == r->rowCount) {
        uint size = typeSize(r, type);
        bool variable = row(type) && variableRows(r, type);
        if ((!size && !variable) || !extent || (extent < DeferredBound &&
                (extent > MaxRecordBytes || (size && extent > MaxRecordBytes / size)))) return None;
        uint bytes = extent >= DeferredBound ? 0 : size * extent;
        r->work.rows[r->rowCount++] = Row{rowElement(type), extent, bytes};
    }
    return rowId(index, type);
}
inline uint leafType(DEV const Records *r, uint type) {
    while (row(type)) type = qualify(r->work.rows[tagIndex(type)].type, qualifiers(type));
    return type;
}
inline uint typeAlignment(DEV const Records *r, uint type) {
    type = leafType(r, type);
    return record(type) && !isAtomic(type) ? recordTag(r, tagIndex(type)).alignment :
           typeSize(r, type) >> uint(complexType(type));
}
// Object and section alignments are validated powers of two.
inline uint alignmentShift(uint bytes) {
    uint shift = 0;
    while (bytes > 1) { bytes >>= 1; ++shift; }
    return shift;
}
inline bool validAlignment(Alignment requested, uint natural) {
    return !requested.standard || !requested.bytes || requested.bytes >= natural;
}
// Darwin's long double and double use the same representation and ABI.
// Use this class for register forwarding as well as argument placement.
inline uint scalarFPClass(uint type) {
    return floating(type) ? (wideType(type) ? DoubleType : componentType(type)) : 0;
}
inline uint fpClass(DEV const Records *r, uint type) {
    // An atomic record is passed as one integer even when all its
    // fields would ordinarily travel in floating point registers.
    return record(type) && !isAtomic(type) ? recordTag(r, tagIndex(type)).fp : scalarFPClass(type);
}
inline uint alignTo(uint n, uint alignment) { return (n + alignment - 1) & ~(alignment - 1); }

// Function designators adopt a matching declared callback signature. If
// no alias names that type, the first compatible function can describe it
// directly, e.g. in (flag ? f : g)(x). Ordinary direct calls skip this scan.
inline uint callbackType(uint index) { return ((index + 1) << TagShift) | (FunctionType + Pointer); }
// A designator without a matching callback declaration is always a single
// pointer. Its unused outer qualifiers can hold the larger symbol index.
enum : uint { SymbolShift = 16 };
inline uint callIndex(uint type) {
    return baseType(type) == FunctionSymbol ? MaxCallbacks + (type >> SymbolShift) : tagIndex(type);
}
inline uint functionAddressType(DEV const Records *r, DEV const Symbol *fs, uint id) {
    Symbol f = fs[id];
    for (uint j = 0; j < r->callbackCount; ++j)
        if (sameSignature(callbackSignature(r, j), f)) return callbackType(j);
    uint j = 0;
    while (j < id && (fs[j].storage || !sameSignature(fs[j], f))) ++j;
    return (j << SymbolShift) | (FunctionSymbol + Pointer);
}
inline DEV const Symbol &callTarget(DEV const Records *r, DEV const Symbol *fs, uint arg) {
    if (!(arg & IndirectCall)) return fs[arg];
    uint index = arg & ~IndirectCall;
    return index < MaxCallbacks ? callbackSignature(r, index) : fs[index - MaxCallbacks];
}

// Compatibility with an incomplete array is not transitive. Keep every
// shape interned separately and complete a copy at each conversion site.
// Match every dimension. Two specified constant bounds must agree.
// Keep an available stride for pointer arithmetic after type checking.
inline uint PointerContext::completeRows(REF uint &a, REF uint &b, REF uint *path) const {
    if (baseType(a) != RowType || baseType(b) != RowType) return 0;
    uint x = tagIndex(a), y = tagIndex(b);
    if (x == y) return 0;
    uint preferred = 0, depth = 0;
    for (;;) {
        if ((x >= records->rowCount && x - MaxRows >= count) ||
            (y >= records->rowCount && y - MaxRows >= count)) return 0;
        Row left = x < records->rowCount ? records->work.rows[x] : rows[x - MaxRows];
        Row right = y < records->rowCount ? records->work.rows[y] : rows[y - MaxRows];
        if (left.extent != right.extent && left.extent < DeferredBound && right.extent < DeferredBound)
            return 0;
        // A known bound wins over a VLA, and a VLA wins over [].
        bool second = left.extent == None || (left.extent == DeferredBound && right.extent < DeferredBound);
        if (!preferred) preferred = second ? 2 : 1;
        if (path) {
            if (depth == MaxDimensions) return 0;
            path[++depth] = rowId(second ? y : x, 0);
        }
        if (left.type == right.type) break;
        if (baseType(left.type) != RowType || baseType(right.type) != RowType ||
            ((left.type ^ right.type) & TypeMask)) return 0;
        x = tagIndex(left.type);
        y = tagIndex(right.type);
    }
    if (path) path[0] = depth;
    if (preferred == 2) a = (a & TypeMask) | (b & ~TypeMask);
    else b = (b & TypeMask) | (a & ~TypeMask);
    return preferred;
}

// Each call target is either a callback table index or a symbol ID
// biased by MaxCallbacks. Keep a pair in one word.
inline uint callbackPair(uint x, uint y) {
    static_assert(MaxCallbacks + MaxSymbols <= 65536, "call target index exceeds 16 bits");
    return callIndex(x) | (callIndex(y) << 16);
}

inline uint callbackShape(uint t) {
    // Compare pointer depth and inner qualifiers independently of the
    // encoding used to identify a callback or a function designator.
    uint mask = baseType(t) == FunctionSymbol ? (1u << SymbolShift) - 1 : TypeMask;
    return signatureType(t) & (mask & ~BaseMask);
}

// Two typedefs can refer to the same nested callback many times.
// Check each pair once, even for a branching chain of typedefs.
MC_NOINLINE inline uint compatibleCallbacks(PointerContext context, uint a, uint b) {
    uint pairs[MaxCallbacks];
    uint count = 1, preferred = 0;
    pairs[0] = callbackPair(a, b);
    for (uint i = 0; i < count; ++i) {
        uint l = pairs[i] & 65535, r = pairs[i] >> 16;
        if (!context.symbols && (l >= MaxCallbacks || r >= MaxCallbacks)) return 0;
        DEV const Symbol &left = callTarget(context.records, context.symbols, l | IndirectCall);
        DEV const Symbol &right = callTarget(context.records, context.symbols, r | IndirectCall);
        if (left.paramList == UnspecifiedList) {
            if (!acceptsPromotions(right)) return 0;
            if (right.paramList != UnspecifiedList) preferred |= 2;
        } else if (right.paramList == UnspecifiedList) {
            if (!acceptsPromotions(left)) return 0;
            preferred |= 1;
        } else if (left.arity != right.arity || left.paramList != right.paramList) return 0;
        for (uint slot = 0; slot <= left.arity && slot <= right.arity; ++slot) {
            uint x = slot ? signatureType(left.types[slot - 1]) : left.type;
            uint y = slot ? signatureType(right.types[slot - 1]) : right.type;
            if (compatibleType(x, y)) continue;
            if (functionBase(x) && functionBase(y) && callbackShape(x) == callbackShape(y)) {
                uint pair = callbackPair(x, y);
                uint j = 0;
                while (j < count && pairs[j] != pair) ++j;
                if (j == count) {
                    if (count == MaxCallbacks) return 0;
                    pairs[count++] = pair;
                }
                continue;
            }
            preferred |= context.completeRows(x, y);
            if (!compatibleType(x, y)) return 0;
        }
    }
    return preferred == 2 ? 2 : 1;
}

inline void PointerContext::complete(REF uint &a, REF uint &b) const {
    if (a == b) return;
    if (baseType(a) == RowType && baseType(b) == RowType) completeRows(a, b);
    else if (functionBase(a) && functionBase(b)) {
        if (((signatureType(a) ^ signatureType(b)) & PointerMask) || callIndex(a) == callIndex(b)) return;
        // Replace only the target. Preserve qualifiers at every pointer
        // level for the subsequent assignment or composite-type check.
        uint shape = (baseType(a) == FunctionSymbol || baseType(b) == FunctionSymbol
                      ? (1u << SymbolShift) - 1 : TypeMask) & ~BaseMask;
        uint choice = compatibleCallbacks(*this, a, b);
        if (choice == 1) b = (b & shape) | (a & ~shape);
        if (choice == 2) a = (a & shape) | (b & ~shape);
    }
}

inline bool compatiblePrototype(DEV const Records *records, DEV const Symbol &a, REF const Symbol &b) {
    if (sameSignature(a, b)) return true;
    if (a.paramList == UnspecifiedList) {
        if (!acceptsPromotions(b)) return false;
    } else if (b.paramList == UnspecifiedList) {
        if (!acceptsPromotions(a)) return false;
    } else if (a.arity != b.arity || a.paramList != b.paramList) return false;
    for (uint i = 0; i <= a.arity && i <= b.arity; ++i) {
        uint x = i ? signatureType(a.types[i - 1]) : a.type;
        uint y = i ? signatureType(b.types[i - 1]) : b.type;
        PointerContext{records}.complete(x, y);
        if (!compatibleType(x, y)) return false;
    }
    return true;
}

// Bucket chains run newest first. The token interval keeps lookup independent
// of chunk scheduling and excludes both future names and completed blocks.
inline uint bindingAt(DEV const Records *r, DEV const uchar *src, DEV const Token *ts,
                      Token name, uint at) {
    if (!r->aliasCount) return 0;
    uint id = r->work.heads[bucket(src, name, MaxAliases)];
    while (id) {
        Alias a = typeAlias(r, id - 1);
        if (a.name < at && at < a.end && sameName(src, name, ts[a.name])) return id;
        id = a.previous;
    }
    return 0;
}

inline uint aliasAt(DEV const Records *r, DEV const uchar *src, DEV const Token *ts,
                    Token name, uint at) {
    uint id = bindingAt(r, src, ts, name, at);
    return id && typeAlias(r, id - 1).type == ConstantObject ? 0 : id;
}

inline bool arithmeticWord(uint k) {
    return k == Int || k == Char || k == Bool || k == Short || k == Long || k == Signed ||
           k == Unsigned || k == Float16 || k == Float || k == Double || k == ComplexSpec;
}
inline uint qualifierWord(uint k) {
    return k == Const ? ConstQual : k == Volatile ? VolatileQual :
           k == Restrict ? RestrictQual : k == AtomicSpec ? AtomicQual : 0;
}
inline uint readQualifiers(DEV const Token *ts, REF uint &i) {
    uint q = 0;
    while (qualifierWord(ts[i].kind)) q |= qualifierWord(ts[i++].kind);
    return q;
}
inline uint skipQualifiers(DEV const Token *ts, uint i) {
    uint q = readQualifiers(ts, i);
    if ((q & AtomicQual) && ts[i].kind == '(' && ts[i - 1].kind == AtomicSpec) {
        ++i;
        readQualifiers(ts, i);
    }
    return i;
}
inline bool typeStart(uint k) {
    return arithmeticWord(k) || qualifierWord(k) || k == Void || recordWord(k) || k == Enum || k == ConstexprSpec || typeQuery(k);
}

// C permits the sign, length and int specifiers in any order.
inline uint arithmeticSpec(DEV const Token *ts, REF uint &i, REF uint &q, uint plainChar) {
    uint sign = 0, length = 0, base = 0, pair = 0;
    while (arithmeticWord(ts[i].kind) || qualifierWord(ts[i].kind)) {
        uint k = ts[i++].kind;
        if (qualifierWord(k)) q |= qualifierWord(k);
        else if (k == ComplexSpec) {
            if (pair) return None;
            pair = 1;
        } else if (k == Signed || k == Unsigned) {
            if (sign) return None;
            sign = k;
        } else if (k == Short || k == Long) {
            if (!length) length = k == Short ? ShortType : LongType;
            else if (length == LongType && k == Long) length = LongLongType;
            else return None;
        } else {
            if (base) return None;
            base = k;
        }
    }
    if (pair && base != Float && base != Double) return None;
    if (base == Bool) return sign || length ? None : BoolType;
    if (base == Float16) return sign || length ? None : HalfType;
    if (base == Float) return sign || length ? None : FloatType + pair;
    if (base == Double) {
        if (sign || (length && length != LongType)) return None;
        return (length ? LongDoubleType : DoubleType) + pair;
    }
    if (base == Char) {
        if (length) return None;
        return !sign ? plainChar : sign == Signed ? SCharType : UCharType;
    }
    return (length ? length : IntType) + uint(sign == Unsigned);
}

// Resolve arithmetic specifiers once. Workers read only immutable token kinds
// across chunk boundaries and write the type and end index at their own token.
inline void bindArithmetic(DEV Token *ts, uint at, uint plainChar) {
    uint end = at, q = 0;
    uint type = arithmeticSpec(ts, end, q, plainChar);
    ts[at].numberType = type | q;
    ts[at].value = end;
}

// Preserve the identifier spelling for field lookup and local shadowing.
// Mark uses consumed in source order so the parallel pass cannot rebind
// a name in its own initializer to the newly defined constant.
inline void bindName(DEV const Records *r, DEV const uchar *src, DEV Token *ts, uint at, bool ordered) {
    uint id = bindingAt(r, src, ts, ts[at], at);
    if (!id) return;
    Alias a = typeAlias(r, id - 1);
    if (a.type == None) {
        ts[at].high = id;
        ts[at].numberType = a.extent;
        if (ordered) ts[at].kind = EnumUse;
    } else if (a.type == ConstantObject) {
        Token init = ts[a.extent];
        if (!init.numberType && (!init.high || ts[at + 1].kind != '.')) return;
        // Keep the name available as an ordinary lvalue, e.g. &object.
        // Preserve uses folded before the owning body was parsed.
        if (ordered || !ts[at].numberType)
            ts[at].numberType = ObjectUse | (ordered ? OrderedUse : 0) | id;
    } else {
        ts[at].alias = id;
        if (ordered) ts[at].kind = AliasSpec;
    }
}

inline void bindSpecifier(DEV const Records *r, DEV const uchar *src, DEV Token *ts, uint at) {
    if (arithmeticWord(ts[at].kind)) { bindArithmetic(ts, at, r->plainChar); return; }
    if (ts[at].kind == Ident) bindName(r, src, ts, at, true);
}

inline ConstValue enumLiteral(DEV const Records *r, DEV const Token *ts, Token use) {
    Token name = ts[typeAlias(r, use.high - 1).name];
    return ConstValue{use.numberType, name.high, name.numberType, 0, 0, 0};
}

inline bool constantAggregate(Token t) {
    return t.kind == '=' && !t.numberType && t.value == ConstantObject;
}
inline uint objectBinding(Token t) {
    uint id = t.numberType & ~(ObjectUse | OrderedUse);
    return t.kind == Ident && !t.high && (t.numberType & ObjectUse) && id <= MaxAliases ? id : 0;
}
inline ConstValue objectLiteral(DEV const Records *r, DEV const Token *ts, uint id) {
    Token init = ts[typeAlias(r, id - 1).extent];
    return ConstValue{init.value, init.high, init.numberType, 0, 0, 0};
}

inline void bindAliases(DEV const Records *r, DEV const uchar *src, DEV Token *ts, Chunk chunk) {
    for (uint i = chunk.first; i < chunk.first + chunk.count; ++i) {
        // AliasName and EnumName spelling tokens are immutable across workers.
        if (arithmeticWord(ts[i].kind)) bindArithmetic(ts, i, r->plainChar);
        else if (r->aliasCount && ts[i].kind == Ident) bindName(r, src, ts, i, false);
    }
}

inline uint arrayAlias(DEV const Records *r, uint type, uint extent) {
    uint id = findRow(r->work.rows, r->rowCount, type, extent);
    return id < r->rowCount ? rowId(id, type) : None;
}

// A declarator marker skips the parenthesized star and qualifiers. The
// normal name and array parser can then consume an ordinary declarator.
inline uint pointers(DEV const Records *r, DEV const Token *ts, REF uint &i, uint type, REF uint &extent) {
    if (type == None) return None;
    if (extent && (ts[i].kind == '*' || (ts[i].kind == '(' && ts[i].numberType))) {
        type = arrayAlias(r, type, extent);
        if (type == None) return None;
        extent = 0;
    }
    while (ts[i].kind == '*') {
        if (maxPointer(type)) return None;
        ++i;
        uint q = readQualifiers(ts, i);
        if (q & AtomicQual) {
            if (pointer(type) || functionType(type)) return None;
            type |= AtomicPointerQual;
        }
        type = qualify(type + Pointer, q);
    }
    if (ts[i].kind == '(' && ts[i].numberType) {
        if (extent || signatureType(type) != ts[i].high) return None;
        type = ts[i].numberType;
        i = ts[i].value;
    }
    return type;
}
inline bool checkRowPointer(DEV const Token *ts, uint close) {
    return ts[close].kind == ')' && ts[close].numberType &&
           ts[close + 1].kind == '[' && ts[close + 1].high;
}
inline void finishDeclarator(DEV const Token *ts, REF uint &i, uint name = None) {
    if (ts[i].kind != ')') return;
    if (ts[i].numberType) { i = ts[i].numberType; return; }
    if (name != None && ts[name + 1].kind == '[')
        while (name && ts[name - 1].kind == '(' && ts[i].kind == ')') { --name; ++i; }
}

// Beyond a GNU statement expression. A declaration scanner must not
// interpret its semicolons or braces as part of the enclosing declaration.
inline uint afterStatementBlock(DEV const Token *ts, uint open) {
    uint depth = 1;
    while (depth) {
        uint k = ts[++open].kind;
        if (k == End) return None;
        depth += uint(k == '{') - uint(k == '}');
    }
    return ts[open + 1].kind == ')' ? open + 2 : None;
}

// Skip nested parameter lists and array bounds before binding their
// contents. The caller has checked the opening delimiter.
inline bool skipGroup(DEV const Token *ts, REF uint &i, uint open, uint close, bool literal = false) {
    uint depth = 1;
    while (depth) {
        uint k = ts[++i].kind;
        if (k == End || k == ';' || (!literal && (k == '{' || k == '}'))) return false;
        if (k == open) ++depth;
        if (k == close) --depth;
    }
    ++i;
    return true;
}
inline bool skipBound(DEV const Token *ts, REF uint &i) { return skipGroup(ts, i, '[', ']'); }


// A parenthesized name can suppress a function-like macro at the
// declaration site, for example int (getc)(FILE *). Keep the identifier
// token as the symbol's spelling and advance past the whole group.
inline uint declaratorName(DEV const Token *ts, REF uint &i) {
    uint at = i;
    while (ts[at].kind == '(') ++at;
    if (ts[at].kind != Ident) return None;
    uint end = at + 1;
    if (at != i && ts[end].kind == '[') {
        uint close = end;
        while (ts[close].kind == '[') if (!skipBound(ts, close)) return None;
        for (uint j = i; j < at; ++j) if (ts[close++].kind != ')') return None;
        i = end;
        return at;
    }
    for (uint j = i; j < at; ++j) if (ts[end++].kind != ')') return None;
    i = end;
    return at;
}

// Keep the shared specifier separate from the stars on each declarator.
// In "typedef P A, *B", the pointer levels already in P belong to both.
inline uint readBase(DEV const Records *r, DEV const Token *ts, REF uint &i, REF uint &extent,
                     uint instance = None) {
    extent = 0;
    uint q = readQualifiers(ts, i);
    bool wrapped = (q & AtomicQual) && ts[i].kind == '(' && ts[i - 1].kind == AtomicSpec;
    uint inner = 0;
    if (wrapped) {
        ++i;
        inner = readQualifiers(ts, i);
        if (inner & (RestrictQual | AtomicQual)) return None;
    }
    Token t = ts[i];
    uint type;
    if (recordWord(t.kind)) {
        type = t.value;
        i = t.high ? t.high : i + 2;
    } else if (t.kind == Enum) {
        if (!t.high) return None;
        type = t.value;
        i = t.high;
    } else if (t.kind == Auto && r->version >= C23 && instance != None) {
        // An inferred block static is typed by its enclosing body.
        ++i;
        type = instance;
    } else if (t.kind == ConstexprSpec) {
        if (!t.high) return None;
        type = t.numberType;
        extent = t.value;
        i = t.high;
    } else if (typeQuery(t.kind)) {
        // A query is bound once by its owning parser. The earlier typedef
        // pass only needs the end of the specifier to find its declarators.
        if (t.high) {
            type = t.numberType;
            extent = t.value;
            i = t.high;
        } else {
            if (instance == None || ts[++i].kind != '(' || !skipGroup(ts, i, '(', ')', true)) return None;
            type = instance;
        }
    } else if (t.alias) {
        Alias a = typeAlias(r, t.alias - 1);
        if (instance != None) type = instance;
        else {
            // Only the owning body knows this typedef's saved sizes.
            if (a.extent == DeferredBound) return None;
            type = a.type;
            extent = a.extent;
        }
        ++i;
    } else if (arithmeticWord(t.kind)) {
        type = t.numberType;
        i = t.value;
        if (type == None) return None;
    } else if (t.kind == Void) {
        ++i;
        type = VoidType;
    } else return None;
    // The type pass can complete a forward declaration after it binds a
    // use. Recover the final representation without changing the tag ID.
    if (baseType(type) == ForwardEnum) {
        uint completed = r->work.enums[tagIndex(type)].representation;
        if (completed) type = (type & ~BaseMask) | baseType(completed);
    }
    if (wrapped) {
        // The enclosed type must be unqualified. Qualifiers on the
        // pointed-to type survive, as in _Atomic(const int *).
        type = pointers(r, ts, i, qualify(type, inner), extent);
        if (type == None || ts[i].kind != ')' || qualifiers(type) || isAtomic(type)) return None;
        ++i;
    }
    q |= readQualifiers(ts, i);
    if (pointer(type)) {
        if (q & AtomicQual) {
            if (extent || (type & PointerMask) != Pointer || functionPointer(type)) return None;
            type |= AtomicPointerQual;
        }
    } else if ((type | q) & AtomicQual) {
        if ((q & AtomicQual) && extent) return None;
        if (record(type)) {
            // Only layouts with a single naturally aligned instruction
            // width are lock free here. Do not round up or read padding
            // outside the actual record.
            uint bytes = typeSize(r, type);
            if (!bytes || bytes > 8 || (bytes & (bytes - 1)) || shortVector(type) || flexibleRecord(r, type))
                return None;
        } else if (!baseType(type) || baseType(type) > ULongLongType || (type & ~(TypeMask | AtomicQual)))
            return None;
        type |= AtomicQual;
    }
    // An atomic pointer and a pointer typedef can already contain a star.
    // A restrict qualifier at the unpointed base remains invalid.
    if (!pointer(type) && (type & RestrictQual)) return None;
    if ((q & RestrictQual) && (!objectPointer(type) || extent)) return None;
    return qualify(type, q);
}

MC_NOINLINE inline uint readType(DEV const Records *r, DEV const Token *ts, REF uint &i, REF uint &extent,
                                 uint instance = None) {
    uint type = readBase(r, ts, i, extent, instance);
    type = pointers(r, ts, i, type, extent);
    return incompleteEnum(type) ? None : type;
}

enum : uint { SpecInline = 1, SpecNoreturn = 2 };
struct DeclSpec {
    uint type, extent, storage; // common base, typedef bound and storage-class keyword
    uint functionSpecs = 0;
    Alignment alignment = {};
};

inline uint fieldIndex(DEV const Records *r, DEV const uchar *src, DEV const Token *ts,
                       uint type, Token name) {
    Record tag = recordTag(r, tagIndex(type));
    for (uint j = tag.firstVisible; j != None; j = recordField(r, j).next) {
        if (sameName(src, name, ts[recordField(r, j).name])) return j;
        if (j == tag.lastVisible) break;
    }
    return None;
}

// Anonymous subrecords are laid out before their parent and each has
// exactly one containing field. Climb to the requested record, keeping
// the leaf's bit range and accumulating offsets and inherited qualifiers.
inline Field visibleField(DEV const Records *r, uint type, uint index) {
    uint first = recordTag(r, tagIndex(type)).first;
    Field value = recordField(r, index);
    while (index < first) {
        index = recordField(r, index).outer;
        Field parent = recordField(r, index);
        value.offset += parent.offset;
        value.type = qualify(value.type, qualifiers(parent.type));
    }
    return value;
}

// A member path inside offsetof may itself occur in a constant
// expression. Use an independent stack for its array indices so the
// outer reducer can resume without recursion or an implicit call stack.
MC_NOINLINE inline bool pathIndex(DEV const Records *r, DEV const Token *ts, REF uint &i,
                                  DEV ConstantStack *indices, REF uint &index) {
    ConstantExpression e = {indices};
    e.records = r;
    e.checkRange = true;
    ++i;
    while (ts[i].kind != ']') {
        Token t = ts[i++];
        if (enumerator(t)) {
            if (!e.push(enumLiteral(r, ts, t))) return false;
        } else if (objectBinding(t)) {
            ConstValue v = objectLiteral(r, ts, objectBinding(t));
            if (!v.type || !e.push(v)) return false;
        } else if (!e.add(t.kind, numberBits(t), t.numberType)) return false;
    }
    if (!e.add(ConstantEnd, 0, 0)) return false;
    ConstValue value = indices->values[0];
    if (value.high || pointer(value.type) || floating(value.type)) return false;
    index = value.low;
    ++i;
    return true;
}

MC_NOINLINE inline Diagnostic layoutValue(DEV const Records *r, DEV const uchar *src, DEV const Token *ts,
                                         REF uint &i, DEV ConstantStack *indices, REF uint &value) {
    bool align = ts[i].kind == AlignOf;
    uint error = align ? BadType : BadOffset;
    if (ts[++i].kind != '(') return issue(ts[i], error);
    ++i;
    uint extent = 0;
    uint type = readType(r, ts, i, extent);
    if (type == None || !typeSize(r, type)) return issue(ts[i], error);
    if (align) {
        if (ts[i].kind == '[' && flexibleRecord(r, type)) return issue(ts[i], BadFlexible);
        while (ts[i].kind == '[')
            if (!pathIndex(r, ts, i, indices, extent) || !extent) return issue(ts[i], BadArray);
        if (ts[i].kind != ')') return issue(ts[i], ExpectedParen);
        value = typeAlignment(r, type);
        ++i;
        return Diagnostic{};
    }
    if (ts[i].kind != ',') return issue(ts[i], BadOffset);
    value = 0;
    for (;;) {
        ++i;
        if (extent || !record(type) || ts[i].kind != Ident) return issue(ts[i], BadOffset);
        uint id = fieldIndex(r, src, ts, type, ts[i]);
        if (id == None) return issue(ts[i], UnknownField);
        Field field = visibleField(r, type, id);
        if (field.bits) return issue(ts[i], BitFieldAddress);
        value += field.offset;
        type = field.type;
        extent = field.extent;
        ++i;
        while (ts[i].kind == '[') {
            uint index = 0;
            if (!extent || !pathIndex(r, ts, i, indices, index) || index >= extent) return issue(ts[i], BadOffset);
            value += index * typeSize(r, type);
            extent = 0;
            if (row(type)) {
                Row shape = r->work.rows[tagIndex(type)];
                type = shape.type;
                extent = shape.extent;
            }
        }
        if (ts[i].kind == ')') { ++i; return Diagnostic{}; }
        if (ts[i].kind != '.') return issue(ts[i], BadOffset);
    }
}

inline uint enumAt(DEV const Records *r, DEV const uchar *src, DEV const Token *ts, uint at) {
    for (uint j = r->enumCount; j; --j) {
        EnumTag tag = r->work.enums[j - 1];
        if (tag.name != None && at < tag.end && sameName(src, ts[at], ts[tag.name])) return j - 1;
    }
    return None;
}

inline Diagnostic enumReference(DEV const Records *r, DEV const uchar *src, DEV Token *ts, uint at) {
    if (ts[at + 1].kind != Ident) return issue(ts[at + 1], BadEnum);
    uint id = enumAt(r, src, ts, at + 1);
    if (id == None || !r->work.enums[id].representation) return issue(ts[at + 1], UnknownEnum);
    ts[at].value = enumType(id, r->work.enums[id].representation);
    ts[at].high = at + 2;
    return Diagnostic{};
}

// A fixed declaration is already complete. A plain forward declaration
// is an extension and only usable through pointers until its definition.
inline Diagnostic forwardEnum(DEV Records *r, DEV const uchar *src, DEV Token *ts,
                              uint at, uint end, uint after, uint fixed) {
    uint name = at + 1;
    if (ts[name].kind != Ident) return issue(ts[name], BadEnum);
    uint prior = enumAt(r, src, ts, name);
    if (prior == None || (ts[after].kind == ';' && r->work.enums[prior].end != end)) {
        for (uint j = 0; j < r->tagCount; ++j) {
            Record tag = recordTag(r, j);
            if (tag.name != None && tag.end == end && sameName(src, ts[name], ts[tag.name]))
                return issue(ts[name], TagConflict);
        }
        if (r->enumCount == MaxEnums) return issue(ts[name], EnumLimit);
        uint id = r->enumCount++;
        r->work.enums[id] = EnumTag{name, end, fixed ? fixed | FixedDeclaration : ForwardEnum};
        prior = id;
    } else if (fixed) {
        uint rep = r->work.enums[prior].representation;
        if (!(rep & (FixedDeclaration | FixedDefinition)) || baseType(rep) != fixed) return issue(ts[name], TagConflict);
    }
    ts[at].value = enumType(prior, r->work.enums[prior].representation);
    ts[at].high = after;
    return Diagnostic{};
}

// Intern tags before reading fields so pointers to an enclosing type
// are legal. A definition in an inner block can hide a visible outer tag.
// Anonymous definitions always receive a fresh identity.
MC_NOINLINE inline Diagnostic bindTag(DEV Records *r, DEV const uchar *src, DEV Token *ts, uint at,
                                      uint end = None, bool definition = false, uint head = None) {
    if (ts[at].high) return Diagnostic{}; // already laid out as a nested definition
    if (head == None) head = at + 1;
    bool anonymous = ts[head].kind == '{';
    uint name = anonymous ? None : head;
    uint id = r->tagCount;
    if (!anonymous) {
        if (ts[name].kind != Ident) return issue(ts[name], BadRecord);
        uint e = enumAt(r, src, ts, name);
        if (e != None && (!definition || r->work.enums[e].end == end)) return issue(ts[name], TagConflict);
        for (uint j = id; j; --j) {
            Record prior = recordTag(r, j - 1);
            if (prior.name == None || prior.end <= at || (definition && prior.end != end) ||
                !sameName(src, ts[name], ts[prior.name])) continue;
            if (prior.isUnion != (ts[at].kind == Union)) return issue(ts[name], TagConflict);
            id = j - 1;
            break;
        }
    } else if (!definition) return issue(ts[at + 1], BadRecord);
    if (!r->fits(id + 1, PageTags)) return issue(ts[at], RecordLimit);
    if (id == r->tagCount)
        recordTag(r, r->tagCount++) = Record{name, 0, 0, 0, 1, 0, 0, uint(ts[at].kind == Union), end};
    ts[at].value = ((id + 1) << TagShift) | RecordType;
    return Diagnostic{};
}

// Find the first comma or ')' at the outer level. Leave the expression
// to the scope's ordinary integer evaluator, including sizeof and casts.
inline uint assertionEnd(DEV const Token *ts, uint start, REF uint &stop) {
    if (ts[start + 1].kind != '(') return None;
    uint depth = 0, pos = start + 2;
    for (;;) {
        uint k = ts[pos].kind;
        if (k == '(' && ts[pos + 1].kind == '{') {
            pos = afterStatementBlock(ts, pos + 1);
            if (pos == None) return None;
            continue;
        }
        if (k == End || k == ';' || k == '{' || k == '}') return None;
        if (!depth && (k == ',' || k == ')')) break;
        if (k == '(') ++depth;
        if (k == ')') --depth;
        ++pos;
    }
    if (pos == start + 2) return None;
    stop = pos;
    if (ts[pos].kind == ',') {
        if (ts[++pos].kind != StringToken) return None;
        while (ts[pos].kind == StringToken) ++pos;
    }
    return ts[pos].kind == ')' && ts[pos + 1].kind == ';' ? pos + 2 : None;
}

} // namespace mc
