#pragma once

// Shared compiler records use 32-bit scalar fields and indices, never pointers.
#ifdef __METAL_VERSION__
#define DEV device
#define REF thread
#define LIT constant
// Keep large evaluators out of the caller's control-flow graph on Apple
// GPUs. The translator can report Max Unstruct ID even on a successful exit.
#define MC_NOINLINE __attribute__((noinline))
#else
#define DEV
#define REF
#define LIT const
#define MC_NOINLINE
#endif

namespace mc {
#ifndef __METAL_VERSION__
using uint = unsigned int;
using uchar = unsigned char;
static_assert(sizeof(uint) == 4 && sizeof(long) == 8);
#endif
using U64 = unsigned long;
enum : uint { C23 = 202311 };

inline bool digit(uint c) { return c >= '0' && c <= '9'; }
inline bool letter(uint c) { return ((c | 32u) >= 'a' && (c | 32u) <= 'z') || c == '_' || c == '$'; }
inline bool word(uint c) { return letter(c) || digit(c); }
inline bool exponentLetter(uint c) { return (c | 32u) == 'e' || (c | 32u) == 'p'; }
inline bool numberPart(uint c, bool exponent) {
    return word(c) || c == '.' || (exponent && (c == '-' || c == '+'));
}

inline bool digitSeparator(uint c, uint next, uint version) {
    return version >= C23 && c == '\'' && word(next);
}

enum : uint {
    ChunkSize = 128, BatchBytes = 1 << 20, MaxSource = 16 << 20, MaxSymbols = 16384,
    // Parameter properties are stored as one bit per position in a uint.
    MaxBody = 131072, MaxArgs = 32, MaxLocals = 192, MaxFrames = 64,
    MaxOps = 96, MaxValues = 128, None = 0xffffffffu,
    MaxBatchFiles = 2048, WorkersPerChunk = 2, MaxParsers = 4096,
    // Only active designated initializers need a byte map. An unrelated
    // large fixed buffer or a finished initializer consumes no map space.
    MaxArrayBytes = 512 << 10, MaxSparseBytes = 64 << 10, MaxAlignment = 4096,
    MaxCallBytes = 1 << 20, MaxAsmWords = 64
};

enum Error : uint {
    OK, BadChar, BadNumber, UnclosedComment, NoPreprocessor, BadTopLevel,
    ExpectedName, ExpectedParam, TooManyArgs, BadSignature, DuplicateFunction,
    MissingParamName, IdentifierParameters, DuplicateName, MissingBody, BadBrace, TooManySymbols,
    LargeFunction, ExpectedSemi, ExpectedParen, ExpectedExpr, UnknownName,
    BadCall, Arity, BadStatement, BadLoopExit, TooManyLocals, DeepNesting,
    Capacity, EmptyUnit, Reserved, BadLiteral, BadLinkLabel,
    PPDirective, PPLine, PPName, PPParameters, PPVariadic, PPOptional, PPHash, PPPaste, PPBadPaste, PPRedefined, PPPredefined,
    PPArity, PPUnclosedCall,
    PPExpression, PPBranch, PPUnclosedIf, PPInclude, PPIncludeDepth, PPNotFound, PPEmbed, PPResource,
    PPError, PPLimit, PPTooLarge, BadString, MixedEncoding, BadType, BadPointer, BadLvalue,
    BadArray, ArrayLimit, SparseLimit, ArrayInit, BadReturn, BadObject, DuplicateObject, StaticInit,
    StaticLimit, IncompleteObject, BadRecord, RedefinedRecord, IncompleteRecord, DuplicateField,
    UnknownField, BadMember, RecordLimit, CallLimit, RecordCopy,
    BadTypedef, AliasConflict, AliasLimit, AliasAsValue, ExpectedColon, UnexpectedColon,
    BadSwitch, OutsideSwitch, BadCaseValue, MissingCaseColon, DuplicateCase, DuplicateDefault, BadBreak,
    BadEnum, UnknownEnum, EnumConflict, TagConflict, EnumValue, EnumRange, EnumLimit, ExpectedWhile,
    GroupedDefinition, StaticForInit, BadVaStart, BadVaArg, DuplicateLabel, UnknownLabel, BadDesignator,
    CallbackLimit, BadCallback, VariableInit, VariableJump, BadBitField, BitFieldAddress, BadReal, RegisterAddress,
    RowLimit, UnionLimit, BadInline, BadNoreturn, BadOffset, BadAssertion, AssertionFailed, ExternDefinition, EnumWidth,
    BadGeneric, DuplicateGeneric, NoGeneric, BadFlexible, BadOverflow, BadChoice, BadTypeQuery, BadTypeOf, BadAutoType, BadRange,
    BadAlignment, BadAttribute, AttributeConflict, BadSection, SectionLimit, BadWeak, BadAlias, AliasCycle,
    BadAsm, BadAsmConstraint, BadAsmOperand, BadAsmClobber, BadAsmInstruction, AsmLimit, BadAsmDefinition,
    BadLabelPointer, MissingLabelAddress, UnknownLabelAddress, BadThreadStorage, ThreadMismatch, BadStmtExpr, StmtExprContext,
    BadEnumBase, FixedEnumRange, ThreadAlignment, BadConstexpr
};

struct Diagnostic {
    uint error, pos;
};

enum : uint { AtExitHelper = 4, DSOHelper, ThreadHelper, HelperCount };
struct Unit {
    Diagnostic diag;
    uint allowPointerSign, gnu, version, plainChar, hidden;
    uint size, tokens, symbols, symbolCapacity, definitions, localCount, irCapacity, codeCapacity;
    uint textSize, relocCount, symbolCount, stringSize, objectSize;
    uint labelCount, literalBytes;
    uint objects, calls, constBytes, dataBytes, bssBytes, dataRelocs;
    uint tlvCount, tlvData, tlvBss, tlvRelocs;
    uint droppedFunctions, droppedObjects, inlinedCalls, tailCalls, folds, deadStores;
    uint wholeProgram, importBase, importCount, importedCalls;
    uint customCount, customBytes, customRelocs, subsections;
    uint initCount, finalizers, unalignedFixups;
    uint debugBudget, debugBytes, debugRelocs;
    uint runtimeHelpers, helperSymbols[HelperCount], dataShift; // log2 of section alignment above 8 bytes
    uint prototypes; // first file-scope declaration with unevaluated bounds
};

// The optional line table uses one record per statement, plus one for
// the function's entry. Parsing records an IR index and a source byte.
// After lowering these become an instruction index and a file number.
// Inlined calls use two records each at the other end of the interval.
struct LineRow {
    uint pc, file, line, column;
};
struct SourceDocument {
    uint base, lines, count, number;
};
struct SourceIndex {
    uint documents, count, origins;
    uint controls, controlCount, virtualFiles;
    uint names, nameBytes, mainBytes, dirBytes;
};
struct DebugLayout {
    uint functions, ranges, infoBytes, lineBytes, sites;
};

enum : uint { MaxCustomSections = 32, SegmentText = 1, SegmentData, SegmentConst };
struct CustomSection {
    uint name[4], segment, alignment;
    uint size, offset, relocs, firstReloc;
};
// Named instructions have 4-byte alignment. Named data starts at 8.
inline bool codeSection(CustomSection s) { return s.alignment == 4; }

// All offsets count elements of their respective typed buffers. Tokens,
// initializers and relocations use compact source offsets. The actual
// source text can still live in the preprocessor's larger output slices.
struct Offsets {
    uint source, chunk, block, symbol, table, ir, code, object, scheduler, types;
};
struct File {
    Unit unit;
    Offsets base;
    uint textBase, blockCount, typePages;
    uint optimize, inlineLeaves, jumpTables, siblingCalls;
    CustomSection sections[MaxCustomSections];
    SourceIndex sources;
    DebugLayout debug;
};

inline uint chunksFor(uint n) { return n ? (n + ChunkSize - 1) / ChunkSize : 1; }
// The scheduler only examines the finished symbol table. Give even
// the smallest file one lane and loop over dense tables at a stride.
inline uint schedulerLanes(uint n) {
    uint lanes = (chunksFor(n) + 3) / 4;
    return lanes < 1024 ? lanes : 1024;
}

// Single-character operators and punctuation use their ASCII values.
enum Kind : uint {
    End = 0, Ident = 256, Number, Int, Void, Static, Extern, Return, If, Else,
    While, Do, DoTest, For, Break, Continue, Unsupported, Invalid, Directive, InvalidNumber,
    Eq, Ne, Le, Ge, Shl, Shr, And, Or, Inc, Dec, AddEq, SubEq, MulEq, DivEq,
    ModEq, BitAndEq, BitOrEq, XorEq, ShlEq, ShrEq,
    Neg, Positive, CallOpen, CharStart, InvalidChar, Char, Const, Volatile, Restrict, StringToken,
    InvalidString, AddressOf, Dereference, Subscript, SizeOf, PreInc, PreDec,
    Struct, Union, RecordDeclaration, PackPragma, PackEnd, Arrow, Typedef, AliasName, AliasSpec,
    Signed, Unsigned, Short, Long, Bool, ScalarCast, VoidCast, Switch, Case, Default, Enum, EnumName, EnumUse,
    Ellipsis, VaStart, VaArg, FuncName, BSwap16, BSwap32, BSwap64, Goto,
    Float16, Float, Double, ComplexSpec, RealPart, ImagPart, MakeComplex, ComplexComma,
    InvalidReal, CompoundOpen, ClassifyReal, RealSign, RealNaN, RealInfinite, RealFinite, RealNormal,
    Unordered, UnorderedComma, Auto, Register, Inline, OffsetOf, AlignOf,
    StaticAssert, AtomicSpec, AtomicLoad, AtomicStore, AtomicExchange, AtomicAdd, AtomicSub, AtomicAnd, AtomicOr,
    AtomicXor, AtomicNand, AtomicCAS, AtomicFence, AtomicTestSet, AtomicClear, AtomicLockFree,
    // Keep the GNU load through CAS range parallel to the IR operations.
    GnuLoad, GnuStore, GnuExchange, GnuFetchAdd, GnuFetchSub, GnuFetchAnd, GnuFetchOr, GnuFetchXor,
    GnuFetchNand, GnuCAS, GnuAddFetch, GnuSubFetch, GnuAndFetch, GnuOrFetch, GnuXorFetch, GnuNandFetch,
    StaticCompound, Generic, GenericArm, ChooseArm, GenericSkip,
    ChooseExpr, TypesCompatible, ConstantP, AutoType, TypeOf, TypeOfUnqual, Attribute, AlignSpec, Assembly,
    LibMemcpy, LibMemmove, LibMemset, LibMemcmp, LibMemchr, LibStrlen, LibStrcmp, LibStrncmp, LibStrcpy, LibStrchr,
    LibAbort, LibExit, LibMalloc, LibCalloc, LibRealloc, LibFree, LibAbs, LibLabs, LibLLabs, LastLibrary = LibLLabs,
    // GNU integer queries, each in int, long and long long variants.
    Ffs, FfsL, FfsLL, Clz, ClzL, ClzLL, Ctz, CtzL, CtzLL, Clrsb, ClrsbL, ClrsbLL,
    Popcount, PopcountL, PopcountLL, Parity, ParityL, ParityLL,
    AddOverflow, SubOverflow, MulOverflow,
    // Typed forms follow the six integer IDs starting at IntType.
    SAddOverflow, UAddOverflow, SAddLOverflow, UAddLOverflow, SAddLLOverflow, UAddLLOverflow,
    SSubOverflow, USubOverflow, SSubLOverflow, USubLOverflow, SSubLLOverflow, USubLLOverflow,
    SMulOverflow, UMulOverflow, SMulLOverflow, UMulLOverflow, SMulLLOverflow, UMulLLOverflow,
    NeonBuiltin, ThreadSpec, Expect, NoreturnSpec, AttributeEnd, ConstexprSpec
};
inline bool functionSpecifier(uint k) { return k == Inline || k == NoreturnSpec; }
inline bool typeQuery(uint k) { return k == TypeOf || k == TypeOfUnqual; }
inline bool atomicBuiltin(uint k) { return k >= AtomicLoad && k <= AtomicLockFree; }
inline bool gnuAtomic(uint k) { return k >= GnuLoad && k <= GnuNandFetch; }
static_assert(GnuCAS - GnuLoad == AtomicCAS - AtomicLoad && GnuNandFetch - GnuAddFetch == AtomicNand - AtomicAdd,
              "GNU atomic operation order");
inline bool overflowBuiltin(uint k) { return k >= AddOverflow && k <= UMulLLOverflow; }
inline bool libraryBuiltin(uint k) { return k >= LibMemcpy && k <= LastLibrary; }

// Odd integer IDs are unsigned. _Bool has the lowest rank. Plain char
// has a separate identity under both signed and unsigned representations.
// The remaining integer ranks increase in signed/unsigned pairs.
// ZeroFlag distinguishes integer zero and (void *)0 from ordinary values
// of the same type, including null pointers held in variables.
enum Type : uint {
    VoidType = 0, BoolType = 1, CharType = 2, UnsignedPlainChar = 3, SCharType = 4, UCharType = 5,
    ShortType = 6, UShortType = 7, IntType = 8, UIntType = 9,
    LongType = 10, ULongType = 11, LongLongType = 12, ULongLongType = 13,
    SizeType = ULongType, DifferenceType = LongType, RecordType = 14, FunctionType = 15,
    // A complex type is the corresponding real type with bit zero set.
    // Its component determines its rank, memory alignment and FP registers.
    HalfType = 16, FloatType = 18, DoubleType = 20, LongDoubleType = 22, RowType = 24,
    FunctionSymbol = 25, ForwardEnum = 26, VectorType = 27, NullptrType = 28, BaseMask = 31,
    // AtomicQual identifies an atomic base, including through pointers.
    // Tags and function symbol indices occupy at most bits 16 through 29.
    AtomicQual = 1u << 30, ZeroFlag = 1u << 31, Pointer = 32, MaxPointer = 4 * Pointer, PointerMask = 7 * Pointer,
    ConstQual = 256, VolatileQual = 512, RestrictQual = 1024,
    // An object base cannot be restrict qualified. Use that bit to
    // identify an atomic first star, independently of an atomic base.
    AtomicPointerQual = RestrictQual,
    QualMask = ConstQual | VolatileQual | RestrictQual, TagShift = 20, TypeMask = (1u << TagShift) - 1
};
inline uint baseType(uint t) { return t & BaseMask; }
inline bool pointer(uint t) { return (t & PointerMask) != 0; }
inline bool fourthPointer(uint t) { return (t & PointerMask) >= MaxPointer; }
inline bool maxPointer(uint t) {
    // At depth four the encoding needs the base restrict bit again.
    return fourthPointer(t) || ((t & PointerMask) == 3 * Pointer && (t & AtomicPointerQual));
}
inline bool isVoid(uint t) { return (t & ~QualMask) == VoidType; }
// Only a single star gives void its generic pointer conversions. A void **
// points at a pointer object and follows the usual typed pointer rules.
inline bool voidPointer(uint t) { return (t & (BaseMask | PointerMask)) == Pointer; }
inline bool functionBase(uint t) { return baseType(t) == FunctionType || baseType(t) == FunctionSymbol; }
inline bool functionType(uint t) { return !pointer(t) && functionBase(t); }
inline bool functionPointer(uint t) { return (t & PointerMask) == Pointer && functionBase(t); }
inline bool objectPointer(uint t) { return pointer(t) && !functionPointer(t); }
// A short vector has a record layout for initialization, copies and the
// calling convention. Only vector expressions have lane operators.
inline bool shortVector(uint t) { return !pointer(t) && baseType(t) == VectorType; }
inline bool record(uint t) { return !pointer(t) && (baseType(t) == RecordType || baseType(t) == VectorType); }
inline bool incompleteEnum(uint t) { return !pointer(t) && baseType(t) == ForwardEnum; }
inline bool row(uint t) { return !pointer(t) && baseType(t) == RowType; }
inline bool recordWord(uint k) { return k == Struct || k == Union; }
inline bool automaticWord(uint k) { return k == Auto || k == Register; }
// C23 nullptr_t has the size and alignment of char * on Darwin. It
// remains distinct in generic selection, arithmetic and pointer-to-object types.
inline bool nullType(uint t) { return !pointer(t) && baseType(t) == NullptrType; }
inline bool pointerOrNull(uint t) { return pointer(t) || nullType(t); }
inline bool booleanType(uint t) { return !pointer(t) && baseType(t) == BoolType; }
inline bool halfPrecision(uint t) { return !pointer(t) && baseType(t) == HalfType; }
inline bool floating(uint t) { return !pointer(t) && baseType(t) >= HalfType && baseType(t) < RowType; }
inline bool complexType(uint t) { return floating(t) && (t & 1); }
inline uint componentType(uint t) { return complexType(t) ? baseType(t) - 1 : baseType(t); }
// Complex scalars and records share the same address-based ABI lowering.
inline bool indirectValue(uint t) { return record(t) || complexType(t); }
// Levels 0..3 use three bits each. At level 4 the high depth bit
// identifies the level by itself. Reuse the two low depth bits for
// const/volatile and the otherwise invalid base restrict bit for restrict.
// This keeps the full tag and every type in one 32-bit word.
inline uint qualifierShift(uint t) { return 3 * ((t & PointerMask) / Pointer); }
inline uint qualifiers(uint t) {
    if (fourthPointer(t)) return ((t & (3 * Pointer)) << 3) | (t & RestrictQual);
    return (t >> qualifierShift(t)) & QualMask;
}
inline uint qualifierBits(uint t, uint q) {
    if (fourthPointer(t)) return ((q & (ConstQual | VolatileQual)) >> 3) | (q & RestrictQual);
    return (q & QualMask) << qualifierShift(t);
}
inline uint qualify(uint t, uint q) { return t | qualifierBits(t, q); }
inline bool isConst(uint t) { return (qualifiers(t) & ConstQual) != 0; }
inline bool atomicPointer(uint t) { return (t & PointerMask) == Pointer && (t & AtomicPointerQual); }
inline bool isAtomic(uint t) { return pointer(t) ? atomicPointer(t) : (t & AtomicQual) != 0; }
inline uint nonAtomic(uint t) {
    return !pointer(t) ? t & ~AtomicQual : atomicPointer(t) ? t & ~AtomicPointerQual : t;
}
inline bool isVolatile(uint t) { return (qualifiers(t) & VolatileQual) != 0 || isAtomic(t); }
inline uint signatureType(uint t) { return t & ~qualifierBits(t, QualMask); }
inline uint pointee(uint t) { return nonAtomic(signatureType(t)) - Pointer; }
// An enum is compatible with its integer representation. Two different
// enumerations retain distinct identities even when the widths agree.
inline bool compatibleType(uint a, uint b) {
    uint smaller = a < b ? a : b;
    uint rank = baseType(smaller);
    bool plainInt = !(smaller & ~(TypeMask | AtomicQual)) && rank >= BoolType && rank <= ULongLongType;
    uint mask = plainInt ? TypeMask | AtomicQual : None;
    return ((a ^ b) & mask) == 0;
}
inline bool samePointee(uint a, uint b) {
    return compatibleType(signatureType(pointee(a)), signatureType(pointee(b)));
}
inline bool unsignedInteger(uint t) { return t & 1; }
inline bool wideType(uint t) {
    return pointer(t) || (baseType(t) >= LongType && baseType(t) < RecordType) || baseType(t) >= DoubleType;
}
inline uint widthShift(uint type) {
    return wideType(type) ? 3 : baseType(type) == HalfType ? 1 :
           baseType(type) >= IntType ? 2 : baseType(type) >= ShortType ? 1 : 0;
}
// Bit 2 selects zero extension for byte and halfword loads.
inline uint loadMode(uint t) { return widthShift(t) | (uint(unsignedInteger(t) || halfPrecision(t)) << 2); }
inline bool characterType(uint t) { return !pointer(t) && baseType(t) >= CharType && baseType(t) <= UCharType; }
inline uint promotedType(uint t) { return baseType(t) < IntType ? IntType : baseType(t); }
inline bool byteSwap(uint k) { return k >= BSwap16 && k <= BSwap64; }
inline bool bitQuery(uint k) { return k >= Ffs && k <= ParityLL; }
inline uint queryKind(uint k) { return k - (k - Ffs) % 3; }
inline uint queryType(uint k) {
    uint base = queryKind(k);
    return IntType + 2 * (k - base) + uint(base != Ffs && base != Clrsb);
}
inline bool realPredicate(uint k) { return k >= ClassifyReal && k <= RealNormal; }
inline bool realOperand(uint t) {
    return (!pointer(t) && baseType(t) >= BoolType && baseType(t) <= ULongLongType) ||
           (floating(t) && !complexType(t));
}
inline bool unorderedPair(uint a, uint b) {
    return (floating(a) || floating(b)) && realOperand(a) && realOperand(b);
}
inline bool unaryBuiltin(uint k) {
    return byteSwap(k) || bitQuery(k) || realPredicate(k) || k == ConstantP;
}
inline bool pairedBuiltin(uint k) { return k == MakeComplex || k == Unordered; }
inline bool groupedBuiltin(uint k) {
    return unaryBuiltin(k) || pairedBuiltin(k) || k == ComplexComma || k == UnorderedComma || k == NeonBuiltin;
}
inline uint byteSwapType(uint k) { return k == BSwap16 ? UShortType : k == BSwap32 ? UIntType : ULongLongType; }
inline uint arithmeticType(uint a, uint b) {
    a = promotedType(a);
    b = promotedType(b);
    // A signed 64-bit operand represents every unsigned 32-bit value.
    // At equal widths, either unsigned operand makes the result unsigned.
    uint rank = a > b ? a : b;
    if (rank >= HalfType) return rank | uint(complexType(a) || complexType(b));
    return wideType(a) == wideType(b) ? (rank | ((a | b) & 1)) : rank;
}
inline bool comparison(uint k) {
    return k == Eq || k == Ne || k == '<' || k == '>' || k == Le || k == Ge;
}
inline bool nullLiteral(uint t) { return (t & ZeroFlag) != 0 || nullType(t); }
// Strip top-level qualifiers without losing the identity of an enum
// or vector. Pointer casts retain every qualifier below the outer star.
inline uint castTarget(uint t) { return nonAtomic(signatureType(t)); }
// An explicit object pointer cast can change the pointee and its qualifiers.
// Only an integer zero cast directly to void * is itself a null constant.
inline bool functionVoidPair(uint a, uint b) {
    return (functionPointer(a) && voidPointer(b)) || (functionPointer(b) && voidPointer(a));
}
inline uint pointerCast(uint to, uint from, bool gnu) {
    if (pointer(from))
        return nullLiteral(from) || functionPointer(to) == functionPointer(from) ||
               (gnu && functionVoidPair(to, from)) ? to : None;
    if (isVoid(from) || record(from) || floating(from)) return None;
    if (nullType(from)) return to;
    return to == Pointer && nullLiteral(from) ? to | ZeroFlag : to;
}
inline bool pointerEquality(uint a, uint b, bool gnu) {
    if (nullType(a)) return pointer(b) || nullLiteral(b);
    if (nullType(b)) return pointer(a) || nullLiteral(a);
    if (gnu && functionVoidPair(a, b)) return true;
    if (functionPointer(a) || functionPointer(b))
        return nullLiteral(a) || nullLiteral(b) || (functionPointer(a) && functionPointer(b) && samePointee(a, b));
    if (pointer(a) && pointer(b)) return voidPointer(a) || voidPointer(b) || samePointee(a, b);
    return (pointer(a) && nullLiteral(b)) || (pointer(b) && nullLiteral(a));
}
// Both arms undergo lvalue conversion. Merge only the qualifiers of the
// immediate pointees, keeping deeper pointer types compatible.
inline uint conditionalType(uint a, uint b, bool gnu) {
    a = nonAtomic(signatureType(a));
    b = nonAtomic(signatureType(b));
    if (a == VoidType || b == VoidType) return gnu || a == b ? VoidType : None;
    if (record(a) || record(b)) return a == b ? a : None;
    if (pointer(a) && nullLiteral(b)) return a & ~ZeroFlag;
    if (pointer(b) && nullLiteral(a)) return b & ~ZeroFlag;
    if (nullType(a) || nullType(b)) return nullType(a) && nullType(b) ? NullptrType : None;
    if (pointer(a) && pointer(b)) {
        if (functionPointer(a) != functionPointer(b))
            return gnu && functionVoidPair(a, b) ? (voidPointer(a) ? a : b) : None;
        if (voidPointer(a) || voidPointer(b))
            return Pointer | qualifiers(pointee(a)) | qualifiers(pointee(b));
        return samePointee(a, b) ? (a | b) : None;
    }
    if (pointer(a) || pointer(b)) {
        if (!gnu || floating(a) || floating(b)) return None;
        return (pointer(a) ? a : b) & ~ZeroFlag;
    }
    return arithmeticType(a, b);
}
// -Wno-pointer-sign is limited to assignment conversions between the
// signed and unsigned versions of one integer rank (including plain char).
// Preserve the checks for qualifiers, enums, atomics and all extra stars.
inline bool pointerSignPair(uint a, uint b) {
    a = signatureType(pointee(a));
    b = signatureType(pointee(b));
    if (a != baseType(a) || b != baseType(b)) return false;
    if (characterType(a) && characterType(b)) return true;
    return a >= ShortType && a <= ULongLongType && (a ^ b) == 1;
}
inline bool compatible(uint to, uint from, bool allowPointerSign) {
    if (isVoid(to) || isVoid(from)) return false;
    if (record(to) || record(from)) return nonAtomic(signatureType(to)) == signatureType(from);
    if (nullType(to)) return nullLiteral(from);
    if (!pointer(to)) return !pointerOrNull(from) || baseType(to) == BoolType;
    if (nullLiteral(from)) return true;
    if (!pointer(from)) return false;
    if (functionPointer(to) != functionPointer(from)) return false;
    uint dest = pointee(to), src = pointee(from);
    if (qualifiers(src) & ~qualifiers(dest)) return false;
    return voidPointer(to) || voidPointer(from) || samePointee(to, from) ||
           (allowPointerSign && pointerSignPair(to, from));
}

struct Token {
    uint kind, pos, value; // value holds literal bits, identifier length or end of type
    uint alias; // one-based candidate typedef, subject to ordinary-name shadowing
    uint high, numberType; // literal high word and type, or enumerator binding ID and bits
};
inline U64 numberBits(Token t) { return (U64(t.high) << 32) | t.value; }
// Strings count elements, excluding the terminator. Keep u8 distinct
// from an ordinary fragment until adjacent prefixes have been checked.
// Before C23 both become plain char arrays. In C23 u8 uses unsigned char.
inline uint stringType(Token t, uint plainChar) { return t.numberType <= CharType ? plainChar : t.numberType; }
inline uint stringWidth(Token t) { return 1u << widthShift(t.numberType); }
inline bool stringInit(uint type, Token t) {
    return t.kind == StringToken && (t.numberType <= UCharType ? characterType(type)
                                         : compatibleType(signatureType(type), t.numberType));
}
inline uint stringExtent(DEV const Token *ts, REF uint &i) {
    uint elements = 1;
    while (ts[i].kind == StringToken) elements += ts[i++].value;
    return elements;
}
inline bool enumerator(Token t) { return (t.kind == Ident || t.kind == EnumUse) && t.high; }
inline Token linkName(Token t) {
    if (libraryBuiltin(t.kind)) {
        t.pos += 10; // __builtin_
        t.value -= 10;
    }
    return t;
}
// An object and a function share the ordinary C identifier namespace.
// The three object states are ordered by the strength of a declaration.
enum Storage : uint { Routine, Imported, Tentative, Initialized };
enum : uint { AttrUsed = 1, AttrWeak = 2, AttrWeakImport = 4, WeakBody = 8, AssemblyBody = 16,
              AttrNoInline = 32, AttrDefault = 64, AttrHidden = 128,
              AttrVisibility = AttrDefault | AttrHidden, AttrHook = 256, AttrPacked = 512, ThreadStorage = 1024,
              AttrFunctionOnly = 2048 };
struct Alignment {
    uint bytes, standard;
};
struct Attributes {
    uint flags;
    // Token indices until the full set of declarations is visible.
    // Thereafter, one-based section and target symbol indices.
    uint section, alias;
    uint label; // token index of a raw linker name, if present
    uint initPriority, finiPriority; // zero means no constructor or destructor
    Alignment alignment;
};
// C99 distinguishes a declaration with () from a (void) prototype.
enum : uint { FixedList, VariadicList, UnspecifiedList };
struct Symbol {
    // An object needs no function signature. For a block static whose
    // typeof used private rows, params[] and types[] carry the element
    // types and extents to its initializer worker.
    uint name, arity, paramList, params[MaxArgs];
    uint boundParams; // array parameter bounds evaluated on entry
    uint registerParams;
    uint identifierList; // first name in a definition with separate parameter declarations
    uint type, types[MaxArgs];
    uint local, begin, end; // [begin, end) includes both braces, begin == 0 for imports
    uint irBase, codeBase;
    uint storage, extent, init; // extent 0 for scalars, None for incomplete arrays, word budget for file asm
    uint initialBase, initialLimit; // private scratch interval for a static initializer
    uint block; // block statics use the static or comma token as their ID slot
    uint fileExtent; // file-scope type of an import, or NoFileDeclaration
    uint stride; // object element width, or function result size for structs
    uint owner; // enclosing function of a block static, or first instruction byte in a file asm
    uint inlineOnly; // no external definition in this translation unit
    Attributes attrs;
};
inline bool definedHere(Symbol s) {
    return s.attrs.alias || (!s.inlineOnly && (s.storage == Routine ? s.begin != 0 : s.storage != Imported));
}
inline bool needsGOT(Symbol s) {
    // An explicitly hidden import must resolve inside this image.
    // The command-line visibility default only affects definitions.
    return (s.attrs.flags & (AttrWeak | AttrWeakImport)) ||
           (!definedHere(s) && !(s.attrs.flags & AttrHidden));
}
inline uint defaultArgumentType(uint t) {
    if (pointer(t) || record(t)) return t;
    uint base = baseType(t);
    if (base == FloatType) return DoubleType | qualifiers(t);
    if (base < IntType) return IntType | qualifiers(t);
    return t;
}
// A prototype compatible with an empty declaration must accept each
// parameter unchanged after the default argument promotions.
inline bool acceptsPromotions(Symbol f) {
    if (f.paramList == VariadicList) return false;
    for (uint j = 0; j < f.arity; ++j) {
        uint t = f.types[j];
        if (defaultArgumentType(t) != t) return false;
    }
    return true;
}
// Intern exact signatures only. Compatibility with () is not transitive.
inline bool sameSignature(DEV const Symbol &a, Symbol b) {
    if (a.arity != b.arity || a.paramList != b.paramList || !compatibleType(a.type, b.type)) return false;
    for (uint j = 0; j < b.arity; ++j)
        if (!compatibleType(signatureType(a.types[j]), signatureType(b.types[j]))) return false;
    return true;
}
inline uint storageBytes(Symbol s) { return (s.extent ? s.extent : 1) * s.stride; }
enum : uint { MaxStaticBytes = 16 << 20, MaxDataBytes = 1 << 20, DeferredBound = None - 1 };
enum : uint { NoFileDeclaration = None - 2 };
inline uint visibleExtent(Symbol s) {
    return s.storage == Imported && s.fileExtent != NoFileDeclaration ? s.fileExtent : s.extent;
}
inline uint fileDataLimit(uint size) {
    uint bytes = 65536 + 8 * size;
    return bytes < MaxDataBytes ? bytes : MaxDataBytes;
}
// Prototype declarators and static initializers occupy disjoint token
// ranges. The index pass uses the former for deferred parameter checks.
// During parsing, block-scope bindings use value and offset for the
// declared element type and array extent. A nonzero width marks a local
// hiding any typedef candidate. Evaluation replaces the bindings in order.
// For a block static with a code address, target is the owner, value
// is its label IR index, and high encodes an optional subtracted label.
// The layout pass replaces the indices with final byte offsets.
enum : uint { LabelFixup = 1u << 31 };
struct Initial {
    uint value, target; // None for integers, otherwise a symbol ID or a string token
    uint offset, width; // zero for inline strings, BitPlace plus a bit range for bit-fields
    uint high; // upper 32 bits, or one-based reused literal ordinal for a split run
    uint copies = 1; // contiguous scalar elements from one range designator
};
enum Section : uint { Text, ReadOnly, Writable, ZeroFill };

struct Body {
    Diagnostic diag;
    uint ops, locals, temps, calls, words, relocs, references, tailCalls, folds, deadStores;
    uint textOffset, firstReloc, symbol, stringOffset, used;
    uint addressed, arrayBytes, literals, literalBytes, firstLiteral, literalOffset, functionName;
    uint section, dataOffset, initialCount, dynamicArrays, rowSizes, stackAlignment;
    uint rows, lineOffset, infoOffset, debugIndex;
    uint inlineCount, originInfo, infoIndex;
    uint leaf; // number of temporary slots and operations in the immutable inline sequence
    uint volatileSlots[(MaxLocals + 31) / 32]; // a volatile object in any scope
};

// Each direct call or shared tail exit has a relocation. A literal describes the pair of
// page relocations starting at 'word' and indexes its first string token.
enum : uint {
    LiteralFlag = 0x80000000u, ObjectFlag = 0x40000000u, RuntimeFlag = 0x20000000u,
    FunctionNameTarget = LiteralFlag | ObjectFlag // one shared __func__ array per function
};
struct Reloc {
    uint word, target;
};

inline bool sameName(DEV const uchar *src, Token a, Token b) {
    if (a.value != b.value) return false;
    for (uint i = 0; i < a.value; ++i)
        if (src[a.pos + i] != src[b.pos + i]) return false;
    return true;
}

inline uint bucket(DEV const uchar *src, Token name, uint slots) {
    uint hash = 2166136261u;
    for (uint i = 0; i < name.value; ++i)
        hash = (hash ^ src[name.pos + i]) * 16777619u;
    return hash % slots;
}

inline uint symbolLimit(uint size) {
    uint bound = size / 2 + 1; // a list can add a symbol in two bytes: ",x"
    return bound < MaxSymbols ? bound : MaxSymbols;
}
inline uint tableSize(uint symbols) { return symbols * 2 + 1; }
inline uint irBound(uint tokens, uint functions) { return 3 * tokens + 4 * functions; }
inline uint codeBound(uint tokens, uint functions) { return 8 * tokens + 32 * functions; }
// Runtime bounds and conversions on entry to an identifier-list
// definition need IR and relocation space for the parameter declarations.
inline uint codeStart(Symbol f) { return f.boundParams || f.identifierList ? f.name : f.begin; }
inline uint irLimit(Symbol f) {
    return f.attrs.flags & AssemblyBody ? (f.extent + 2) / 3 : irBound(f.end - codeStart(f), 1);
}
inline uint codeLimit(Symbol f) {
    return f.attrs.flags & AssemblyBody ? f.extent : codeBound(f.end - codeStart(f), 1);
}

// A byte starts at most one token. Function bodies never overlap, so the
// sum of the per-function bounds fits even before we know the token counts.
inline uint functionLimit(uint n) {
    uint bound = n / 7; // even "T f(){}" needs seven bytes
    return bound < MaxSymbols ? bound : MaxSymbols;
}
inline uint maxIR(uint n) { return irBound(n, functionLimit(n)); }
inline uint maxCode(uint n) { return codeBound(n, functionLimit(n)); }

} // namespace mc
