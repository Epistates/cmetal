#pragma once
#include "core.h"
#include "floating.h"
#ifndef __METAL_VERSION__
#include <cstring>
#if defined(__aarch64__) && __BYTE_ORDER__ == __ORDER_LITTLE_ENDIAN__
#include <arm_neon.h>
#include <array>
#endif
#endif

namespace mc {

// Lookahead lets a chunk own the whole token whose first byte it contains.
// Tail2 and Tail consume the remaining bytes, even across a chunk boundary.
enum LexState : uint {
    Plain, Word, Numeric, Exponent, Line, OpenBlock, Block, Star, Tail2, Tail, Character, Escape,
    StringBody, StringEscape, UTF8CharacterTail, States
};
enum : uint { HasTypes = 1, HasStorage = 2, HasLibcalls = 4, HasWide = 8, HasPack = 16,
              HasTypeQueries = 32, HasBrackets = 64 };
struct Chunk {
    // Bits 16..31 hold the biased brace delta, 8..15 the token count
    // and 0..7 the exit state for each possible entry state.
    uint transition[States];
    uint state, first, count, headers, flags;
    int depth, net, minimum;
};

// Match the longest operator within a file or preprocessing span. A chunk
// boundary never terminates the span, but a macro argument boundary does.
inline uint multiOperator(DEV const uchar *s, uint remaining) {
    if (remaining < 2) return 0;
    uint c = s[0], next = s[1];
    if (c == '-' && next == '>') return Arrow;
    if (next == '=') {
        switch (c) {
            case '=': return Eq;
            case '!': return Ne;
            case '<': return Le;
            case '>': return Ge;
            case '+': return AddEq;
            case '-': return SubEq;
            case '*': return MulEq;
            case '/': return DivEq;
            case '%': return ModEq;
            case '&': return BitAndEq;
            case '|': return BitOrEq;
            case '^': return XorEq;
        }
    }
    if (next == c) {
        switch (c) {
            case '.': return remaining >= 3 && s[2] == '.' ? Ellipsis : 0;
            case '<': return remaining >= 3 && s[2] == '=' ? ShlEq : Shl;
            case '>': return remaining >= 3 && s[2] == '=' ? ShrEq : Shr;
            case '&': return And;
            case '|': return Or;
            case '+': return Inc;
            case '-': return Dec;
        }
    }
    return 0;
}
inline uint operatorTail(uint k) {
    return k == ShlEq || k == ShrEq || k == Ellipsis ? 2 : uint(k != 0);
}

inline bool widePrefix(uint c, uint version) { return c == 'L' || ((c | 32u) == 'u' && version >= 201112); }
inline bool utf8Prefix(DEV const uchar *s, uint n, uint version) {
    return n >= 3 && s[0] == 'u' && s[1] == '8' && (s[2] == '"' || (version >= C23 && s[2] == '\''));
}

// Return zero for trivia and continuation bytes.
inline uint step(REF uint &state, DEV const uchar *s, uint remaining, uint version = 199901) {
    uint c = s[0], next = s[1]; // Each source has one trailing sentinel.
    if (c == '\\' && (next == '\n' || next == '\r')) return Invalid;
    switch (state) {
        case Character:
            if (c == '\\') state = Escape;
            if (c == '\'') state = Plain;
            return 0;
        case Escape: state = Character; return 0;
        case StringBody:
            if (c == '\\') state = StringEscape;
            if (c == '"') state = Plain;
            return 0;
        case StringEscape: state = StringBody; return 0;
        case Line:
            if (c == '\n' || c == '\r') state = Plain;
            return 0;
        case OpenBlock: state = Block; return 0;
        case Star: if (c == '/') { state = Plain; return 0; } // fall through
        case Block: state = c == '*' ? Star : Block; return 0;
        case Tail2: state = Tail; return 0;
        case UTF8CharacterTail: state = Escape; return 0;
        // No multi-byte operator ends in a digit. After the 8 of u8,
        // consume the opening quote through the ordinary escape state.
        case Tail: state = c == '8' ? StringEscape : Plain; return 0;
        case Word: if (word(c)) return 0; state = Plain; break;
        case Numeric: case Exponent:
            if (numberPart(c, state == Exponent) || digitSeparator(c, next, version)) {
                state = exponentLetter(c) ? Exponent : Numeric;
                return 0;
            }
            state = Plain;
            break;
    }
    if (c == ' ' || (c >= 9 && c <= 13)) return 0;
    if (c == '/' && next == '/') { state = Line; return 0; }
    if (c == '/' && next == '*') { state = OpenBlock; return 0; }
    if (c == '\'') { state = Character; return CharStart; }
    if (c == '"') { state = StringBody; return StringToken; }
    // Own a wide literal at the prefix. The escape state consumes the
    // opening quote even when it is the first byte of the next chunk.
    if (widePrefix(c, version)) {
        if (next == '\'') { state = Escape; return CharStart; }
        if (next == '"') { state = StringEscape; return StringToken; }
        if (utf8Prefix(s, remaining, version)) {
            state = s[2] == '"' ? Tail : UTF8CharacterTail;
            return state == Tail ? StringToken : CharStart;
        }
    }
    if (digit(c) || (c == '.' && digit(next))) { state = Numeric; return Number; }
    if (letter(c)) {
        state = Word;
        // This marker only suppresses pedantic diagnostics. Keep it in
        // preprocessor tokens, then omit it from both lexical scans.
        if (c == '_' && next == '_' && remaining >= 13 && !word(s[13])) {
            uint n = 2;
            while (n < 13 && s[n] == "__extension__"[n]) ++n;
            if (n == 13) return 0;
        }
        return Ident;
    }
    uint op = multiOperator(s, remaining);
    if (op) { state = operatorTail(op) == 2 ? Tail2 : Tail; return op; }
    if (c == '#') return Directive;
    switch (c) {
        case '+': case '-': case '*': case '/': case '%': case '&': case '|':
        case '^': case '~': case '!': case '<': case '>': case '=': case '(':
        case ')': case '{': case '}': case '[': case ']': case ',': case ';': case '.':
        case '?': case ':': return c;
        default: return Invalid;
    }
}

inline uint transition(DEV const Unit *u, DEV const uchar *src, uint begin, uint end, uint state,
                       DEV uchar *kinds = nullptr) {
    uint count = 0, delta = ChunkSize;
    for (uint i = begin; i < end; ++i) {
        uint k = step(state, src + i, u->size - i, u->version);
#ifndef __METAL_VERSION__
        if (kinds) std::memcpy(kinds + (i - begin) * sizeof(uint), &k, sizeof(k));
#endif
        count += k != 0;
        delta += int(k == '{') - int(k == '}');
    }
    return (delta << 16) | (count << 8) | state;
}

inline void summarize(DEV const Unit *u, DEV const uchar *src, DEV Chunk *chunks, uint id) {
    uint begin = id * ChunkSize;
    uint end = begin + ChunkSize < u->size ? begin + ChunkSize : u->size;
    // After a few bytes many entry states have converged. Compute each
    // distinct suffix once, keeping the prefix counts for each entry.
    uint split = begin + 4 < end ? begin + 4 : end;
    uint head[States], tail[States], pending = 0;
    static_assert(States <= 32 && ChunkSize < 256, "packed lexical transition bounds");
    for (uint entry = 0; entry < States; ++entry) {
        head[entry] = transition(u, src, begin, split, entry);
        pending |= 1u << (head[entry] & 255);
    }
    while (pending) {
#ifdef __METAL_VERSION__
        uint state = metal::ctz(pending);
#else
        uint state = __builtin_ctz(pending);
#endif
        tail[state] = transition(u, src, split, end, state);
        pending &= pending - 1;
    }
    for (uint entry = 0; entry < States; ++entry) {
        // Drop the intermediate state and one copy of the brace bias.
        // The combined token count fits in eight bits, so it cannot carry.
        uint t = head[entry];
        chunks[id].transition[entry] = (t & ~255u) + tail[t & 255] - (ChunkSize << 16);
    }
}

// For larger files compose runs of 128 chunk transitions in parallel.
// The entry state selects a different token count and brace delta, so
// neither additive component can be scanned independently of the state.
enum : uint { ChunksPerBlock = 128, BlockThreshold = 256 * 1024 };
struct LexCursor { uint state, count; int depth; };
struct LexBlock {
    uint firstChunk, chunkCount;
    LexCursor start, exits[States];
};

inline uint blocksFor(uint size) {
    return size < BlockThreshold ? 0 : (chunksFor(size) + ChunksPerBlock - 1) / ChunksPerBlock;
}

inline void summarizeBlock(DEV const Chunk *chunks, DEV LexBlock &block, uint entry) {
    LexCursor pos = {entry, 0, 0};
    for (uint j = 0; j < block.chunkCount; ++j) {
        uint t = chunks[block.firstChunk + j].transition[pos.state];
        pos.state = t & 255;
        pos.count += (t >> 8) & 255;
        pos.depth += int(t >> 16) - int(ChunkSize);
    }
    block.exits[entry] = pos;
}

// Also used directly for small files and the independent linear CPU scan.
inline LexCursor scanRange(DEV Chunk *chunks, uint n, LexCursor pos) {
    for (uint i = 0; i < n; ++i) {
        uint t = chunks[i].transition[pos.state];
        chunks[i].state = pos.state;
        chunks[i].first = pos.count;
        chunks[i].depth = pos.depth;
        chunks[i].count = (t >> 8) & 255;
        pos.state = t & 255;
        pos.count += (t >> 8) & 255;
        pos.depth += int(t >> 16) - int(ChunkSize);
    }
    return pos;
}

inline void finishPrefix(DEV Unit *u, LexCursor pos) {
    if (!u->size) { u->diag = Diagnostic{EmptyUnit, 0}; return; }
    uint state = pos.state;
    u->tokens = pos.count;
    if (state == Block || state == Star || state == OpenBlock)
        u->diag = Diagnostic{UnclosedComment, u->size};
    if (state == Character || state == Escape)
        u->diag = Diagnostic{BadLiteral, u->size};
    if (state == StringBody || state == StringEscape)
        u->diag = Diagnostic{BadString, u->size};
}

inline void prefix(DEV Unit *u, DEV Chunk *chunks, DEV LexBlock *blocks, uint n) {
    LexCursor pos = {Plain, 0, 0};
    if (!n) pos = scanRange(chunks, chunksFor(u->size), pos);
    for (uint i = 0; i < n; ++i) {
        blocks[i].start = pos;
        LexCursor next = blocks[i].exits[pos.state];
        pos.state = next.state;
        pos.count += next.count;
        pos.depth += next.depth;
    }
    finishPrefix(u, pos);
}

#ifndef __METAL_VERSION__
#if defined(__aarch64__) && __BYTE_ORDER__ == __ORDER_LITTLE_ENDIAN__
// Encode only the unambiguous subset of C. The escape value zero also
// catches non-ASCII input outside the lookup table. Ambiguous pairs and
// nontrivial incoming states use the ordinary automaton for the vector.
inline uint cachedTransition(const Unit *u, const uchar *src, uint begin, uint end,
                             uint state, uchar *kinds) {
    using V = uint8x16_t;
    constexpr uchar Name = 1, Digit = 2, Punct = 4, White = 8, Same = 16, Equal = 32, Sign = 64;
    static_assert(Ident == 256 && Number == 257 && sizeof(uint) == 4);
    static const auto table = [] {
        std::array<uchar, 128> t = {};
        for (uint c = 0; c < t.size(); ++c) {
            uchar probe[] = {uchar(c), 0};
            uint start = Plain;
            uint kind = step(start, probe, 1);
            if (word(c)) {
                t[c] = Name | (digit(c) ? Digit : 0) | (exponentLetter(c) ? Sign : 0);
                if (c == '_') t[c] |= Same; // __extension__
            } else if (!kind) t[c] = White;
            else if (kind == c && c != '/' && c != '.') {
                t[c] = Punct;
                probe[1] = uchar(c);
                if (multiOperator(probe, 2)) t[c] |= Same;
                probe[1] = '=';
                if (multiOperator(probe, 2)) t[c] |= Equal;
            }
        }
        return t;
    }();
    const auto low = vld1q_u8_x4(table.data()), high = vld1q_u8_x4(table.data() + 64);
    uint count = 0, delta = ChunkSize;
    for (uint i = begin; i < end; i += 16, kinds += 16 * sizeof(uint)) {
        const uchar *p = src + i;
        // The sentinel makes one byte of lookahead safe. A trailing
        // literal prefix or exponent sign can change the preceding token.
        if (end - i >= 16 && state <= Exponent &&
            !(state == Exponent && (p[0] == '+' || p[0] == '-')) &&
            p[16] != '"' && p[16] != '\'' && !(p[15] == 'u' && p[16] == '8')) {
            V x = vld1q_u8(p), next = vld1q_u8(p + 1);
            V tag = vqtbx4q_u8(vqtbl4q_u8(low, x), high, x - 64);
            V signs = vceqq_u8(next, vdupq_n_u8('+')) | vceqq_u8(next, vdupq_n_u8('-'));
            V pair = (vceqq_u8(x, next) & Same) | (vceqq_u8(next, vdupq_n_u8('=')) & Equal)
                   | (signs & Sign);
            V arrow = vceqq_u8(x, vdupq_n_u8('-')) & vceqq_u8(next, vdupq_n_u8('>'));
            if (!vmaxvq_u8(vceqzq_u8(tag) | (tag & pair) | arrow)) {
                // Each word run has one head. Store the low two bytes
                // of the token kind in separate lanes of a 4-way store.
                V wordBytes = tag & Name;
                V prior = vextq_u8(vdupq_n_u8(state != Plain), wordBytes, 15);
                V heads = wordBytes & ~prior;
                V punct = vtstq_u8(tag, vdupq_n_u8(Punct));
                V value = (x & punct) | (heads & (tag >> 1));
                uint8x16x4_t output = {{value, heads, vdupq_n_u8(0), vdupq_n_u8(0)}};
                vst4q_u8(kinds, output);
                count += vaddvq_u8(heads | (punct & 1));
                delta += vaddvq_u8(vceqq_u8(x, vdupq_n_u8('{')) & 1);
                delta -= vaddvq_u8(vceqq_u8(x, vdupq_n_u8('}')) & 1);
                // Carry the kind of the final run across the next boundary.
                if (!word(p[15])) state = Plain;
                else {
                    uint j = 15;
                    while (j && word(p[j - 1])) --j;
                    bool number = !j && state != Plain ? state != Word : digit(p[j]);
                    state = !number ? Word : exponentLetter(p[15]) ? Exponent : Numeric;
                }
                continue;
            }
        }
        uint n = end - i < 16 ? end : i + 16;
        uint t = transition(u, src, i, n, state, kinds);
        state = t & 255;
        count += (t >> 8) & 255;
        delta += (t >> 16) - ChunkSize;
    }
    return (delta << 16) | (count << 8) | state;
}
#endif

// The CPU knows each chunk's incoming state. When scratch is available,
// retain the result of step for each byte until token emission.
template<class Group = uint[ChunkSize]>
inline void serialPrefix(Unit *u, const uchar *src, Chunk *chunks, Group *scratch = nullptr) {
    static_assert(sizeof(Group) >= ChunkSize * sizeof(uint));
    LexCursor pos = {Plain, 0, 0};
    for (uint begin = 0; begin < u->size; begin += ChunkSize, ++chunks) {
        uint end = begin + ChunkSize < u->size ? begin + ChunkSize : u->size;
        auto *kinds = scratch ? reinterpret_cast<uchar *>(scratch++) : nullptr;
#if defined(__aarch64__) && __BYTE_ORDER__ == __ORDER_LITTLE_ENDIAN__
        if (kinds) chunks->transition[pos.state] = cachedTransition(u, src, begin, end, pos.state, kinds);
        else
#endif
        chunks->transition[pos.state] = transition(u, src, begin, end, pos.state, kinds);
        pos = scanRange(chunks, 1, pos);
    }
    finishPrefix(u, pos);
}
#endif

inline bool matches(DEV const uchar *s, uint length, LIT char *literal) {
    for (uint i = 0; i < length; ++i)
        if (!literal[i] || s[i] != literal[i]) return false;
    return literal[length] == 0;
}

// Keep the large built-in families off the common identifier path.
// Separate functions also bound the control-flow graph of each Metal
// function when translating the pipeline to an Apple GPU binary.
#define KEY(text, kind) if (length == sizeof(text) - 1 && matches(s, length, text)) return kind
MC_NOINLINE inline uint builtinKeyword(DEV const uchar *s, uint length) {
    KEY("choose_expr", ChooseExpr);
    KEY("constant_p", ConstantP);
    KEY("expect", Expect);
    KEY("signbit", RealSign);
    KEY("isnan", RealNaN);
    KEY("isinf", RealInfinite);
    KEY("isfinite", RealFinite);
    KEY("isnormal", RealNormal);
    KEY("isunordered", Unordered);
    KEY("types_compatible_p", TypesCompatible);
    KEY("offsetof", OffsetOf);
    KEY("complex", MakeComplex);
    KEY("bswap16", BSwap16);
    KEY("bswap32", BSwap32);
    KEY("bswap64", BSwap64);
    KEY("memcpy", LibMemcpy);
    KEY("memmove", LibMemmove);
    KEY("memset", LibMemset);
    KEY("memcmp", LibMemcmp);
    KEY("memchr", LibMemchr);
    KEY("strlen", LibStrlen);
    KEY("strcmp", LibStrcmp);
    KEY("strncmp", LibStrncmp);
    KEY("strcpy", LibStrcpy);
    KEY("strchr", LibStrchr);
    KEY("abort", LibAbort);
    KEY("exit", LibExit);
    KEY("malloc", LibMalloc);
    KEY("calloc", LibCalloc);
    KEY("realloc", LibRealloc);
    KEY("free", LibFree);
    KEY("abs", LibAbs);
    KEY("labs", LibLabs);
    KEY("llabs", LibLLabs);
#define MC_BIT_QUERY(name, k) KEY(name, k); KEY(name "l", k##L); KEY(name "ll", k##LL)
    MC_BIT_QUERY("ffs", Ffs);
    MC_BIT_QUERY("clz", Clz);
    MC_BIT_QUERY("ctz", Ctz);
    MC_BIT_QUERY("clrsb", Clrsb);
    MC_BIT_QUERY("popcount", Popcount);
    MC_BIT_QUERY("parity", Parity);
#undef MC_BIT_QUERY
#define MC_OVERFLOW(name, k) \
    KEY(name "_overflow", k##Overflow); \
    KEY("s" name "_overflow", S##k##Overflow); \
    KEY("u" name "_overflow", U##k##Overflow); \
    KEY("s" name "l_overflow", S##k##LOverflow); \
    KEY("u" name "l_overflow", U##k##LOverflow); \
    KEY("s" name "ll_overflow", S##k##LLOverflow); \
    KEY("u" name "ll_overflow", U##k##LLOverflow)
    MC_OVERFLOW("add", Add);
    MC_OVERFLOW("sub", Sub);
    MC_OVERFLOW("mul", Mul);
#undef MC_OVERFLOW
    return Ident;
}

MC_NOINLINE inline uint reservedKeyword(DEV const uchar *s, uint length) {
    KEY("thread", ThreadSpec);
    KEY("auto_type", AutoType);
    KEY("typeof", TypeOf);
    KEY("typeof__", TypeOf);
    KEY("typeof_unqual", TypeOfUnqual);
    KEY("typeof_unqual__", TypeOfUnqual);
    KEY("attribute__", Attribute);
    KEY("attribute", Attribute);
    KEY("asm__", Assembly);
    KEY("asm", Assembly);
    KEY("inline", Inline);
    KEY("inline__", Inline);
    KEY("alignof__", AlignOf);
    KEY("volatile__", Volatile);
    KEY("volatile", Volatile);
    KEY("cmetal_atomic_load", AtomicLoad);
    KEY("cmetal_atomic_store", AtomicStore);
    KEY("cmetal_atomic_exchange", AtomicExchange);
    KEY("cmetal_atomic_add", AtomicAdd);
    KEY("cmetal_atomic_sub", AtomicSub);
    KEY("cmetal_atomic_and", AtomicAnd);
    KEY("cmetal_atomic_or", AtomicOr);
    KEY("cmetal_atomic_xor", AtomicXor);
    KEY("cmetal_atomic_cas", AtomicCAS);
    KEY("cmetal_atomic_fence", AtomicFence);
    KEY("cmetal_atomic_is_lock_free", AtomicLockFree);
    KEY("atomic_load_n", GnuLoad);
    KEY("atomic_store_n", GnuStore);
    KEY("atomic_exchange_n", GnuExchange);
    KEY("atomic_compare_exchange_n", GnuCAS);
    KEY("atomic_test_and_set", AtomicTestSet);
    KEY("atomic_clear", AtomicClear);
    KEY("atomic_thread_fence", AtomicFence);
    KEY("atomic_signal_fence", AtomicFence);
#define MC_FETCH(name, kind) \
    KEY("atomic_fetch_" name, GnuFetch##kind); \
    KEY("atomic_" name "_fetch", Gnu##kind##Fetch)
    MC_FETCH("add", Add);
    MC_FETCH("sub", Sub);
    MC_FETCH("and", And);
    MC_FETCH("or", Or);
    MC_FETCH("xor", Xor);
    MC_FETCH("nand", Nand);
#undef MC_FETCH
    KEY("complex__", ComplexSpec);
    KEY("complex", ComplexSpec);
    KEY("real__", RealPart);
    KEY("real", RealPart);
    KEY("imag__", ImagPart);
    KEY("imag", ImagPart);
    KEY("cmetal_va_start", VaStart);
    KEY("cmetal_va_arg", VaArg);
    KEY("cmetal_fpclassify", ClassifyReal);
    KEY("cmetal_neon", NeonBuiltin);
    KEY("func__", FuncName);
    KEY("FUNCTION__", FuncName);
    return Ident;
}

MC_NOINLINE inline uint keyword(DEV const uchar *s, uint length) {
    if (length > 2 && s[0] == '_' && s[1] == '_') {
        if (length > 10 && matches(s + 2, 8, "builtin_")) return builtinKeyword(s + 10, length - 10);
        return reservedKeyword(s + 2, length - 2);
    }
    KEY("int", Int);
    KEY("void", Void);
    KEY("return", Return);
    KEY("static", Static);
    KEY("_Thread_local", ThreadSpec);
    KEY("_Noreturn", NoreturnSpec);
    KEY("_Static_assert", StaticAssert);
    KEY("_Pragma", PackPragma);
    KEY("_Generic", Generic);
    KEY("extern", Extern);
    KEY("if", If);
    KEY("else", Else);
    KEY("while", While);
    KEY("do", Do);
    KEY("for", For);
    KEY("break", Break);
    KEY("continue", Continue);
    KEY("auto", Auto);
    KEY("typeof", TypeOf);
    KEY("typeof_unqual", TypeOfUnqual);
    KEY("case", Case);
    KEY("char", Char);
    KEY("const", Const);
    KEY("default", Default);
    KEY("double", Double);
    KEY("enum", Enum);
    KEY("float", Float);
    KEY("_Float16", Float16);
    KEY("goto", Goto);
    KEY("inline", Inline);
    KEY("asm", Assembly);
    KEY("_Alignas", AlignSpec);
    KEY("_Alignof", AlignOf);
    KEY("long", Long);
    KEY("register", Register);
    KEY("restrict", Restrict);
    KEY("short", Short);
    KEY("signed", Signed);
    KEY("sizeof", SizeOf);
    KEY("struct", Struct);
    KEY("switch", Switch);
    KEY("typedef", Typedef);
    KEY("union", Union);
    KEY("unsigned", Unsigned);
    KEY("volatile", Volatile);
    KEY("_Bool", Bool);
    KEY("_Atomic", AtomicSpec);
    KEY("_Complex", ComplexSpec);
    KEY("_Imaginary", Unsupported);
#undef KEY
    return Ident;
}

MC_NOINLINE inline Token lexWord(DEV const uchar *src, uint pos, uint kind, uint version, bool preprocessor = false) {
    uint end = pos + 1;
    if (kind == Ident || preprocessor) {
        while (word(src[end]) || (preprocessor && src[end] == '\'' &&
               digitSeparator(src[end], src[end + 1], version))) ++end; // the host appends a sentinel
        uint len = end - pos;
        // The math header's special values are constant expressions.
        // Do not generate arithmetic that would raise FP exceptions.
        if (kind == Ident && src[pos] == '_' && (len == 12 || len == 13)) {
            if (matches(src + pos, len, "__cmetal_inff")) return Token{Number, pos, 0x7f800000u, 0, 0, FloatType};
            if (matches(src + pos, len, "__cmetal_nanf")) return Token{Number, pos, 0x7fc00000u, 0, 0, FloatType};
            if (matches(src + pos, len, "__cmetal_inf")) return Token{Number, pos, 0, 0, 0x7ff00000u, DoubleType};
            if (matches(src + pos, len, "__cmetal_infl")) return Token{Number, pos, 0, 0, 0x7ff00000u, LongDoubleType};
        }
        if (kind == Ident) {
            uint k = keyword(src + pos, len);
            if (version >= C23 && k == Ident) {
                DEV const uchar *p = src + pos;
                if (len == 4 && matches(p, len, "bool")) k = Bool;
                else if (len == 4 && matches(p, len, "true")) return Token{Number, pos, 1, 0, 0, BoolType};
                else if (len == 5 && matches(p, len, "false")) return Token{Number, pos, 0, 0, 0, BoolType};
                else if (len == 7 && matches(p, len, "nullptr")) return Token{Number, pos, 0, 0, 0, NullptrType};
                else if (len == 9 && matches(p, len, "constexpr")) k = ConstexprSpec;
                else if (len == 7 && matches(p, len, "alignas")) k = AlignSpec;
                else if (len == 7 && matches(p, len, "alignof")) k = AlignOf;
                else if (len == 13 && matches(p, len, "static_assert")) k = StaticAssert;
                else if (len == 12 && matches(p, len, "thread_local")) k = ThreadSpec;
            }
            return Token{k, pos, len, 0, 0, 0};
        }
    } else {
        bool hex = src[pos] == '0' && (src[end] | 32u) == 'x';
        bool real = src[pos] == '.';
        while (numberPart(src[end], exponentLetter(src[end - 1])) ||
               (src[end] == '\'' && digitSeparator(src[end], src[end + 1], version))) {
            uint c = src[end++];
            real |= c == '.' || (c | 32u) == uint(hex ? 'p' : 'e');
        }
        if (real) return realLiteral(src, pos, end, hex);
    }
    Token bad = {InvalidNumber, pos, 0, 0, 0, 0};
    uint base = 10, i = pos;
    if (src[i] == '0') {
        base = 8;
        if ((src[i + 1] | 32u) == 'x') { base = 16; i += 2; }
        else if ((src[i + 1] | 32u) == 'b') { base = 2; i += 2; }
    }
    U64 value = 0;
    uint first = i;
    while (i < end) {
        uint c = src[i], lower = c | 32u;
        if (c == '\'') {
            if (i == first || ++i >= end) return bad;
            c = src[i];
            lower = c | 32u;
            if (!digit(c) && (lower < 'a' || lower > 'f')) return bad;
        }
        if (!digit(c) && (lower < 'a' || lower > 'f')) break;
        uint n = digit(c) ? c - '0' : lower - 'a' + 10;
        if (n >= base) return bad;
        // Compare before accumulating so even a value past UINT64_MAX
        // cannot wrap into a valid literal or array extent.
        U64 limit = base == 10 ? 1844674407370955161ul : (~U64(0) >> (base == 2 ? 1 : base == 8 ? 3 : 4));
        if (value > limit || (base == 10 && value == limit && n > 5)) return bad;
        value = value * base + n;
        ++i;
    }
    if (i == first) return bad;
    bool u = i < end && (src[i] | 32u) == 'u';
    if (u) ++i;
    uint longs = 0;
    if (i < end && (src[i] | 32u) == 'l') {
        uint l = src[i++];
        longs = 1;
        if (i < end && src[i] == l) { ++longs; ++i; }
    }
    if (!u && i < end && (src[i] | 32u) == 'u') { u = true; ++i; }
    if (i != end) return bad;
    // Unsuffixed decimal candidates are signed. Other bases also
    // consider the unsigned type at each rank before advancing.
    uint type;
    if (!preprocessor && !longs && value <= 0xffffffffu &&
        (u || base != 10 || value <= 0x7fffffffu)) {
        type = u || value > 0x7fffffffu ? UIntType : IntType;
    } else {
        if (!u && base == 10 && value >> 63) return bad;
        type = (longs == 2 ? LongLongType : LongType) + uint(u || (value >> 63));
    }
    return Token{Number, pos, uint(value), 0, uint(value >> 32), type};
}

// C99 universal character names denote scalar values.
inline uint universalScalar(DEV const uchar *src, REF uint &i, uint size, uint digits) {
    if (size - i < digits) return None;
    uint value = 0;
    for (uint j = 0; j < digits; ++j) {
        uint d = src[i++], lower = d | 32u;
        if (digit(d)) d -= '0';
        else if (lower >= 'a' && lower <= 'f') d = lower - 'a' + 10;
        else return None;
        value = (value << 4) | d;
    }
    if (value < 0xa0) return value == '$' || value == '@' || value == 0x60 ? value : None;
    if (value > 0x10ffff || (value >= 0xd800 && value <= 0xdfff)) return None;
    return value;
}

inline uint packUTF8(uint value) {
    if (value < 0x80) return value;
    uint tail = 0x80 | (value & 63);
    if (value < 0x800) return 0xc0 | (value >> 6) | (tail << 8);
    tail = (tail << 8) | 0x80 | ((value >> 6) & 63);
    if (value < 0x10000) return 0xe0 | (value >> 12) | (tail << 8);
    tail = (tail << 8) | 0x80 | ((value >> 12) & 63);
    return 0xf0 | (value >> 18) | (tail << 8);
}

inline uint decodeUTF8(DEV const uchar *src, REF uint &i, uint size, uint lead) {
    if (lead < 0xc2 || lead > 0xf4) return None;
    uint extra = lead < 0xe0 ? 1 : lead < 0xf0 ? 2 : 3;
    if (size - i < extra) return None;
    uint value = lead & (63 >> extra);
    for (uint j = 0; j < extra; ++j) {
        uint c = src[i++];
        if ((c & 0xc0) != 0x80) return None;
        value = (value << 6) | (c & 63);
    }
    if (value < (extra == 1 ? 0x80u : extra == 2 ? 0x800u : 0x10000u) ||
        value > 0x10ffff || (value >= 0xd800 && value <= 0xdfff)) return None;
    return value;
}

// Pack one scalar in target byte order. Two UTF-16 code units fit
// in the same word as four UTF-8 bytes or one UTF-32 code unit.
inline uint encodeScalar(uint scalar, uint type) {
    if (type <= UCharType) return packUTF8(scalar);
    if (type != UShortType || scalar < 0x10000) return scalar;
    uint rest = scalar - 0x10000;
    return (0xd800 + (rest >> 10)) | ((0xdc00 + (rest & 1023)) << 16);
}
inline uint unitLimit(uint type) { return type <= UCharType ? 255 : type == UShortType ? 65535 : None; }
inline uint stringStartByte(DEV const uchar *src, uint pos) {
    return pos + (src[pos] == '"' ? 1 : src[pos + 1] == '8' ? 3 : 2);
}
inline uint encodedBytes(uint packed, uint type) {
    if (type == UShortType) return packed > 65535 ? 4 : 2;
    if (type > UCharType) return 4;
    return 1 + uint(packed > 0xff) + uint(packed > 0xffff) + uint(packed > 0xffffff);
}

// Numeric escapes name code units directly, including all 32 bits of
// L'\xFFFFFFFF'. Keep failure separate from the value it returns.
inline bool readLiteral(DEV const uchar *src, REF uint &i, uint size, uint type, REF uint &value) {
    if (i >= size) return false;
    uint c = src[i++];
    if (c != '\\') {
        value = c;
        if (type && c >= 0x80) {
            uint scalar = decodeUTF8(src, i, size, c);
            if (scalar == None) return false;
            value = encodeScalar(scalar, type);
        }
        return c && c != '\n' && c != '\r';
    }
    if (i >= size) return false;
    c = src[i++];
    switch (c) {
        case 'a': value = 7; return true;
        case 'b': value = 8; return true;
        case 'f': value = 12; return true;
        case 'n': value = 10; return true;
        case 'r': value = 13; return true;
        case 't': value = 9; return true;
        case 'v': value = 11; return true;
        case '\\': case '\'': case '"': case '?': value = c; return true;
        case 'u': case 'U':
            value = universalScalar(src, i, size, c == 'u' ? 4 : 8);
            if (value == None) return false;
            value = encodeScalar(value, type);
            return true;
    }
    bool hex = c == 'x';
    uint count = 0, shift = hex ? 4 : 3, max = unitLimit(type);
    value = 0;
    if (!hex) --i;
    while (i < size && (hex || count < 3)) {
        uint d = src[i], lower = d | 32u;
        if (digit(d)) d -= '0';
        else if (hex && lower >= 'a' && lower <= 'f') d = lower - 'a' + 10;
        else break;
        if (!hex && d >= 8) break;
        if (value > (max >> shift)) return false;
        value = (value << shift) | d;
        ++count;
        ++i;
    }
    return count != 0;
}

inline uint literalUnit(DEV const uchar *src, REF uint &i, uint size) {
    uint c;
    return readLiteral(src, i, size, 0, c) ? c : None;
}

inline uint literalType(DEV const uchar *src, uint pos, uint version) {
    uint c = src[pos];
    if (c == 'L') return IntType;
    if (c == 'U') return UIntType;
    if (c == 'u') return src[pos + 1] == '8' ? (version >= C23 ? UCharType : CharType) : UShortType;
    return 0;
}

inline Token lexCharacter(DEV const uchar *src, uint pos, uint size, uint plainChar, uint version) {
    uint type = literalType(src, pos, version);
    uint i = pos + 1 + uint(type != 0) + uint(type == UCharType), c;
    Token bad = {InvalidChar, pos, 0, 0, 0, 0};
    if (i >= size || src[i] == '\'' || !readLiteral(src, i, size, type, c) ||
        c > unitLimit(type) || i >= size || src[i] != '\'') return bad;
    if (!type) {
        if (plainChar != UnsignedPlainChar) c = (c ^ 128u) - 128u;
        type = IntType;
    }
    return Token{Number, pos, c, 0, type == IntType && c >> 31 ? None : 0u, type};
}

inline Token lexString(DEV const uchar *src, uint pos, uint size, uint type) {
    uint i = stringStartByte(src, pos), bytes = 0;
    while (i < size && src[i] != '"') {
        uint unit;
        if (!readLiteral(src, i, size, type, unit)) return Token{InvalidString, pos, 0, 0, 0, type};
        bytes += encodedBytes(unit, type);
    }
    return Token{i == size ? InvalidString : StringToken, pos, bytes >> widthShift(type), 0, 0, type};
}

inline void tokenize(DEV const Unit *u, DEV const uchar *src, DEV Chunk *chunks,
                     DEV Token *tokens, uint id, DEV const uchar *kinds = nullptr) {
    uint begin = id * ChunkSize;
    uint end = begin + ChunkSize < u->size ? begin + ChunkSize : u->size;
    if (u->diag.error) return;
    uint state = chunks[id].state, out = chunks[id].first;
    int depth = 0, lowest = 0;
    uint flags = 0;
    for (uint i = begin; i < end; ++i) {
        uint kind;
#ifndef __METAL_VERSION__
        if (kinds) std::memcpy(&kind, kinds + (i - begin) * sizeof(uint), sizeof(kind));
        else
#endif
            kind = step(state, src + i, u->size - i, u->version);
        if (!kind) continue;
        Token t = {kind, i, 0, 0, 0, 0};
        if (kind == Ident || kind == Number) t = lexWord(src, i, kind, u->version);
        if (t.kind == Assembly && t.value == 3 && !u->gnu) t.kind = Ident;
        if (typeQuery(t.kind)) {
            if (!u->gnu && u->version < C23 && (t.value == 6 || t.value == 13)) t.kind = Ident;
            else flags |= HasTypeQueries;
        }
        if (kind == CharStart) t = lexCharacter(src, i, u->size, u->plainChar, u->version);
        if (kind == StringToken) {
            uint type = literalType(src, i, u->version);
            t = lexString(src, i, u->size, type);
            if (type) flags |= HasWide;
        }
        if (recordWord(t.kind) || t.kind == Typedef || t.kind == Enum || t.kind == '*' ||
            t.kind == AlignSpec || t.kind == ConstexprSpec) flags |= HasTypes;
        if (t.kind == '[' && u->version >= C23) flags |= HasBrackets;
        if (t.kind == PackPragma) flags |= HasPack;
        if (t.kind == Auto && u->version >= C23) flags |= HasTypeQueries;
        if (libraryBuiltin(t.kind)) flags |= HasLibcalls;
        if (t.kind == Typedef || t.kind == Static || t.kind == Extern || t.kind == ThreadSpec ||
            functionSpecifier(t.kind) || automaticWord(t.kind) || t.kind == ConstexprSpec) flags |= HasStorage;
        tokens[out++] = t;
        depth += int(kind == '{') - int(kind == '}');
        if (depth < lowest) lowest = depth;
    }
    chunks[id].flags = flags;
    chunks[id].net = depth;
    chunks[id].minimum = lowest;
    if (end == u->size) tokens[out] = Token{End, end, 0, 0, 0, 0};
}

// An encoding prefix applies to every ordinary fragment in the group.
// Only a chunk with a prefix can start work here. The ordered type pass
// owns each sequence across all chunks before reading sizeof or bounds.
// A narrow-looking fragment such as "\\x100" may be valid after widening.
inline bool stringFragment(uint k) { return k == StringToken || k == InvalidString; }
inline void combineWide(DEV const uchar *src, DEV Token *ts, DEV Unit *u,
                        uint start, uint count, REF uint &next) {
    for (uint j = start; j < start + count; ++j) {
        if (j < next || ts[j].kind != StringToken || !ts[j].numberType) continue;
        uint type = ts[j].numberType;
        next = j;
        while (next && stringFragment(ts[next - 1].kind)) --next;
        while (stringFragment(ts[next].kind)) {
            uint pos = ts[next].pos;
            if (!ts[next].numberType) ts[next] = lexString(src, pos, u->size, type);
            else if (ts[next].numberType != type) {
                u->diag = Diagnostic{MixedEncoding, pos};
                return;
            }
            ++next;
        }
    }
}

inline uint lexicalError(uint k) {
    switch (k) {
        case Invalid: return BadChar;
        case InvalidChar: return BadLiteral;
        case InvalidString: return BadString;
        case InvalidNumber: return BadNumber;
        case InvalidReal: return BadReal;
        case Directive: return NoPreprocessor;
        case Unsupported: return Reserved;
        default: return OK;
    }
}
} // namespace mc
