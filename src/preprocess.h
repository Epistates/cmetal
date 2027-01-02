#pragma once
#include "parser.h"
#include "normalize.h"

// The preprocessor shares the same code between Metal and the CPU oracle.
// Spelling offsets address packed files or a line's generated token bytes.
namespace mc {
namespace pp {
enum : uint {
    MaxMacros = 8192, MacroBuckets = 2048, MaxHides = 65535, MaxCachedParts = 16384,
    MaxSavedMacros = 128, MaxSavedName = 128,
    Parameters = 64, InitialTokens = 4096, MaxExpanded = 131072, MaxCalls = 32,
    MaxIncludes = 32, MaxConditions = 64, MaxOnce = 256, MaxFiles = 1024,
    MaxInputs = 2 * MaxFiles, // loaded sources followed by successful filesystem probes
    MaxSteps = 1 << 24, MaxGenerated = 1 << 16, Generated = 1u << 31
};

// Expansion grows independently of input and output byte counts. The
// high end holds one replacement and saved raw arguments for nested calls.
inline uint streamSpace(uint capacity) { return capacity + capacity / 4; }

// A token's spelling and its diagnostic location can differ. A nonempty
// hide set prevents a replacement from re-expanding itself during rescan.
struct Lexeme {
    Span text;
    uint site, expansionEnd, spaced;
    uint hidden;
};
struct Macro {
    Span name, replacement;
    U64 used, raw; // ordinary uses need prescan, # and ## need the original tokens
    U64 optional; // prescan these only if expanded __VA_ARGS__ has tokens
    uint parameters; // start of the immutable parameter spelling in the file
    uint arity, variadic; // None for object-like definitions, ... occupies one slot
    uint next; // one-based hash chain, or next free slot after #undef
    uint first, limit; // cached replacement range or None for rescan
};
struct SavedMacro {
    Macro descriptor;
    uint length; // nonzero only for a saved undefined name
    uchar name[MaxSavedName];
};
enum : uint {
    PartParameter = 127, PartSpace = 128, PartQuote = 256, PartPaste = 512, PartRaw = 1024,
    PartComma = 2048, PartOptional = 4096, PartEnd = 8192
};
struct OptionalRange { Span body; uint resume; };
struct Replacement {
    Span text;
    uint flags; // low seven bits are the one-based parameter index or zero
};
struct Call {
    uint start, end, macro, current, saved, omitted, optionalPass;
    Span args[Parameters], originals[Parameters];
};
// A guard can skip a later visit only when its name is still defined.
// Preserve the logical step budget and conditional nesting limit even
// when no bytes of the inactive body need to be scanned.
enum : uint { GuardSlots = 128 };
struct Guard { Span name; uint steps, depth; };
// Keep presumed coordinates separate from physical origins. Repeated
// includes of one file can have different directives on each visit.
enum : uint { MaxLineControls = 1024, MaxLineNames = 16384 };
struct LineControl {
    uint output, anchor, line; // line == 0 restores physical coordinates
    Span name; // decoded name in State, or {0,0} for the physical path
};
struct Input {
    uint file, at, floor, lineAt, number, foundAt, control;
    Guard guard;
};
struct Branch { uint outer, active, taken, sawElse, site; };
enum LineKind : uint { Ordinary, Consumed, Condition, Include, IncludeNext, Embed, SetLine };
struct Line { uint kind, begin, site; };
struct State {
    uint inputCount, conditionCount, macroCount, onceCount, steps;
    Input inputs[MaxIncludes];
    uint controlCount, nameBytes;
    LineControl controls[MaxLineControls];
    uchar lineNames[MaxLineNames];
    Guard guards[GuardSlots];
    Branch conditions[MaxConditions];
    uint once[MaxOnce];
    // Capture first visits in directive order, even when another root has
    // already resolved the include and no host request is needed.
    uint included[MaxInputs], includedCount, visited[(MaxInputs + 31) / 32];
    uint macroHeads[MacroBuckets], freeMacro;
    Macro macros[MaxMacros];
    uint savedCount, counter;
    uint packLimit, packDepth, packStack[MaxFrames];
    SavedMacro saved[MaxSavedMacros];
    Span parameters[Parameters]; // scratch for a single definition or rescan
    Replacement parts[MaxCachedParts];
    uint cachedCount;
    Call calls[MaxCalls + 1]; // active prescans plus the next invocation
    // Persistent per-line lists. Each word holds a macro ID and the
    // one-based tail index. Tokens in a replacement share the same tail.
    uint hides[MaxHides];
    uchar spelling[MaxGenerated];
    ConstantStack constants;
};

enum Status : uint {
    Start, Request, Probe, Done, Failed, Grow, GrowStream,
    FirstRequest, WaitPrefix, PrefixReady, CopyPrefix
};
// Output may fill between any two expanded tokens. Keep the separator
// decision and the original newline site until this line is complete.
struct PendingOutput {
    uint index, previous, count, end, required;
};
// During a filesystem probe the line has already been macro-expanded.
// Preserve the read and write cursors while compacting calls to 0 or 1.
struct PendingProbe {
    uint site, read, written, count, generated;
};
// C23 #embed keeps the expanded parameter tokens while the host
// resolves the path or grows output. The raw file never enters the
// replacement buffer, regardless of its size.
struct PendingEmbed {
    Span prefix, suffix, empty;
    uint limit, site, end, count;
};
struct Counters {
    uint expansions, cached, headerHits, steps, guards, guardedSteps;
    U64 tokenMoves;
};
struct Job {
    uint root, preamble, base, capacity, written, status, queued;
    uint parent, pathStart, pathLength, angled, site, target, startAfter, foundAt, resource;
    uint useCaches, guardCache, streamBase, streamCapacity, gnu, version, plainChar, standalone;
    // A nonzero rootLimit enables sharing. Raw roots precede headers.
    uint rootLimit, prefixKey, prefixDepth, prefixSteps, leader;
    uint history, resumeAt, prefixBytes; // last shared state, parent cursor, bytes already present
    PendingOutput pending;
    PendingProbe probe;
    PendingEmbed embed;
    Diagnostic diag;
    Counters work;
};

// Both literal and macro-generated includes use the same spelling table.
// The host inserts successful lookups between submissions. At most half
// the slots are occupied. A full entry or name store just causes misses.
enum : uint { HeaderSlots = 2 * MaxFiles };
struct ResolvedHeader { uint context, begin, length, file, foundAt; };
// Probe results may cache presence or absence, but never stand in for
// a loaded header. A next search skips all directories through foundAt.
inline uint headerContext(uint directory, bool angled, uint startAfter, bool probe, bool resource) {
    uint context = startAfter ? 2 * MaxFiles + startAfter : angled ? MaxFiles : directory;
    return context | (probe ? 0x80000000u : 0) | (resource ? 0x40000000u : 0);
}
struct HeaderCache {
    uint count, used;
    uint slots[HeaderSlots]; // one-based entry, or zero for an empty slot
    ResolvedHeader entries[MaxFiles];
    uchar names[MaxGenerated];
};
inline uint headerSlot(DEV const HeaderCache &cache, uint context,
                       DEV const uchar *path, uint length) {
    uint hash = 2166136261u ^ context;
    for (uint j = 0; j < length; ++j) hash = (hash ^ path[j]) * 16777619u;
    uint slot = hash & (HeaderSlots - 1);
    while (cache.slots[slot]) {
        ResolvedHeader h = cache.entries[cache.slots[slot] - 1];
        if (h.context == context && h.length == length) {
            uint j = 0;
            while (j < length && path[j] == cache.names[h.begin + j]) ++j;
            if (j == length) break;
        }
        slot = (slot + 1) & (HeaderSlots - 1);
    }
    return slot;
}

// Replicate the live state at a completed header boundary. Tokens and
// macro replacements use offsets in immutable shared files. Each root
// retains its own input cursor, line counter, step budget and root bit.
enum : uint { CopyWidth = 128, MinCopy = 8, LineWorkers = 512 };
inline void copyPrefix(DEV State *states, DEV Job *jobs, DEV uchar *out, DEV uint *origins,
                       uint index, uint lane) {
    DEV Job &dst = jobs[index];
    if (dst.status != CopyPrefix) return;
    DEV const Job &src = jobs[dst.leader];
    DEV State &to = states[index];
    DEV const State &from = states[dst.leader];
    if (!lane) {
        dst.written = src.written;
        to.steps += from.steps - src.prefixSteps;
        to.macroCount = from.macroCount;
        to.savedCount = from.savedCount;
        to.counter = from.counter;
        to.packLimit = from.packLimit;
        to.packDepth = from.packDepth;
        to.freeMacro = from.freeMacro;
        to.cachedCount = from.cachedCount;
        to.onceCount = from.onceCount;
        to.includedCount = from.includedCount;
        to.controlCount = from.controlCount;
        to.nameBytes = from.nameBytes;
    }
    for (uint j = lane; j < from.controlCount; j += CopyWidth) to.controls[j] = from.controls[j];
    for (uint j = lane; j < from.nameBytes; j += CopyWidth) to.lineNames[j] = from.lineNames[j];
    if (from.macroCount) {
        for (uint j = lane; j < MacroBuckets; j += CopyWidth) to.macroHeads[j] = from.macroHeads[j];
        for (uint j = lane; j < from.macroCount; j += CopyWidth) to.macros[j] = from.macros[j];
    }
    for (uint j = lane; j < from.cachedCount; j += CopyWidth) to.parts[j] = from.parts[j];
    for (uint j = lane; j < from.packDepth; j += CopyWidth) to.packStack[j] = from.packStack[j];
    for (uint j = lane; j < from.savedCount; j += CopyWidth) to.saved[j] = from.saved[j];
    for (uint j = lane; j < from.onceCount; j += CopyWidth) to.once[j] = from.once[j];
    if (dst.guardCache)
        for (uint j = lane; j < GuardSlots; j += CopyWidth) to.guards[j] = from.guards[j];
    for (uint j = lane; j < from.includedCount; j += CopyWidth) to.included[j] = from.included[j];
    if (lane < (MaxInputs + 31) / 32) {
        uint bits = from.visited[lane];
        if (lane == (src.root >> 5)) bits &= ~(1u << (src.root & 31));
        if (lane == (dst.root >> 5)) bits |= 1u << (dst.root & 31);
        to.visited[lane] = bits;
    }
    for (uint j = src.prefixBytes + lane; j < src.written; j += CopyWidth) {
        out[dst.base + j] = out[src.base + j];
        origins[dst.base + j] = origins[src.base + j];
    }
}

// Use the same token boundaries for original input and validating ##.
inline uint tokenLength(DEV const uchar *p, uint n, uint version) {
    uint c = p[0], i = 1;
    if (digit(c) || (c == '.' && n > 1 && digit(p[1]))) {
        // Preprocessing numbers include incomplete exponents. ## can
        // finish them before the compiler checks the numeric spelling.
        while (i < n && (numberPart(p[i], exponentLetter(p[i - 1])) ||
               (i + 1 < n && digitSeparator(p[i], p[i + 1], version)))) ++i;
        return i;
    }
    if (widePrefix(c, version)) {
        if (utf8Prefix(p, n, version)) { c = p[2]; i = 3; }
        else if (n > 1 && (p[1] == '"' || p[1] == '\'')) c = p[i++];
    }
    if (c == '\'' || c == '"') {
        while (i < n) {
            uint ch = p[i++];
            if (ch == c) break;
            if (ch == '\\' && i < n) ++i;
        }
    } else if (letter(c)) {
        while (i < n && word(p[i])) ++i;
    } else if (c == '#' && n > 1 && p[1] == '#') ++i;
    else i += operatorTail(multiOperator(p, n));
    return i;
}

inline uint nameBucket(DEV const uchar *p, uint n) {
    uint h = 2166136261u;
    for (uint j = 0; j < n; ++j) h = (h ^ p[j]) * 16777619u;
    return h & (MacroBuckets - 1);
}

// The caller has already found a nonempty preprocessing token.
inline bool identifier(DEV const uchar *p, uint n) {
    return letter(p[0]) && word(p[n - 1]);
}

// Both predefined macros and _Pragma need the ordered expander even
// when their hash bucket is empty. A false positive only costs a lookup.
inline bool specialName(DEV const uchar *p, uint n) {
    return n >= 7 && p[0] == '_' && (p[1] == '_' || p[1] == 'P');
}

// Each indexed line has one header (length, output bytes, token count)
// followed by one word per token (begin, end, lookup key). For a directive
// or empty line the output field holds its indentation. Both offsets
// are relative to the line start. Zero keys cannot expand. Other keys
// request a bucket check or unconditional expansion for special names.
struct LineWord {
    enum : uint { Bits = 10, Mask = (1u << Bits) - 1, Special = None >> (2 * Bits), HasSpecial = 1u << 31 };
    static uint pack(uint a, uint b, uint tag) { return a | (b << Bits) | (tag << (2 * Bits)); }
    static uint low(uint w) { return w & Mask; }
    static uint high(uint w) { return (w >> Bits) & Mask; }
    static uint tag(uint w) { return w >> (2 * Bits); }
    static uint count(uint w) { return tag(w) & Mask; }
};
static_assert(3 * LineWord::Bits < 32, "a line header also needs one flag bit");
static_assert(uint(MacroBuckets) < uint(LineWord::Special), "macro lookup keys must fit");
static_assert(uint(LineWord::Mask) <= uint(InitialTokens), "an indexed line must fit the initial stream");

// Both ordered expansion and the line workers use the same spacing and
// source map rules. Generated bytes all point to the invocation site.
inline uint writeToken(DEV uchar *out, DEV uint *origins, DEV const uint *location, uint at,
                       DEV const uchar *text, uint length, uint site, bool original, bool separate) {
    if (separate) {
        out[at] = ' ';
        origins[at++] = location[site];
    }
    for (uint j = 0; j < length; ++j) {
        out[at] = text[j];
        origins[at++] = location[original ? site + j : site];
    }
    return at;
}

// One lane owns a normalized line and its newline or EOF sentinel.
// Cache only immutable lexical facts. Macro state belongs to each root.
inline void indexLine(DEV const uchar *s, uint at, uint stop, uint version, DEV uint *words) {
    // Even a line of single byte tokens has room for its header because
    // the source slice includes the newline or the final sentinel.
    uint end = at;
    while (end < stop && end - at <= LineWord::Mask && s[end] != '\n') ++end;
    if (end - at > LineWord::Mask) { words[at] = 0; return; }
    uint i = at;
    while (i < end && space(s[i])) ++i;
    uint indent = i - at, count = 0, size = 0, flags = 0, previous = i;
    if (i < end && s[i] != '#') {
        while (i < end) {
            uint begin = i;
            i += tokenLength(s + begin, end - begin, version);
            size += i - begin + uint(previous != begin);
            previous = i;
            uint key = 0;
            if (identifier(s + begin, i - begin)) {
                key = specialName(s + begin, i - begin) ? uint(LineWord::Special)
                                                       : 1 + nameBucket(s + begin, i - begin);
            }
            if (key == LineWord::Special) flags = LineWord::HasSpecial;
            words[at + ++count] = LineWord::pack(begin - at, i - at, key);
            while (i < end && space(s[i])) ++i;
        }
    }
    words[at] = LineWord::pack(end - at, count ? size : indent, count) | flags;
}

// Each root reserves at most capacity / MinCopy disjoint ranges in the
// queue. The first origin in each output range temporarily holds the
// normalized source offset, then the worker replaces it with a real origin.
inline void copyLine(uint dst, DEV const uint *words, DEV const uchar *s, DEV const uint *location,
                     DEV uchar *out, DEV uint *origins) {
    uint at = origins[dst], length = LineWord::count(words[at]), previous = 0;
    for (uint j = 0; j < length; ++j) {
        uint t = words[at + j + 1];
        uint begin = at + LineWord::low(t), end = at + LineWord::high(t);
        dst = writeToken(out, origins, location, dst, s + begin, end - begin, begin, true,
                         j && previous != begin);
        previous = end;
    }
}

struct Processor {
    DEV const Source *files;
    DEV const uchar *s;
    DEV const uint *location;
    DEV State *state;
    DEV Job *job;
    DEV uchar *out;
    DEV uint *origins;
    DEV const HeaderCache *headers;
    DEV const uchar *raw;
    DEV const uint *words;
    DEV uint *copies;
    DEV Lexeme *stream, *replacement;
    uint count, generated, rawTop;
    uint hideCount = 0, front = 0, queued = 0;
    bool hasProbes = false;
    Counters work = {};

    bool fail(uint code, uint site) {
        if (job->status != Failed) {
            job->diag = Diagnostic{code, location[site]};
            job->status = Failed;
        }
        return false;
    }
    bool growStream(uint site) {
        if (job->streamCapacity >= MaxExpanded) return fail(PPLimit, site);
        job->status = GrowStream;
        return false;
    }
    bool tick(uint site) {
        return ++state->steps <= MaxSteps || fail(PPLimit, site);
    }
    void skip(REF uint &i, uint end) const { while (i < end && space(s[i])) ++i; }
    DEV const uchar *bytes(Span t) const {
        return t.begin & Generated ? state->spelling + (t.begin & ~Generated) : s + t.begin;
    }
    // A literal's length is known. Check it once and compare bytes
    // without branching on every character in the Metal kernel.
    template<U64 N>
    bool is(Span t, LIT char (&str)[N]) const {
        if (t.end - t.begin != N - 1) return false;
        DEV const uchar *p = bytes(t);
        uint diff = 0;
        for (uint i = 0; i < N - 1; ++i) diff |= p[i] ^ str[i];
        return !diff;
    }
    bool equal(Span a, Span b) const {
        if (a.end - a.begin != b.end - b.begin) return false;
        DEV const uchar *x = bytes(a), *y = bytes(b);
        for (uint i = 0; i < a.end - a.begin; ++i)
            if (x[i] != y[i]) return false;
        return true;
    }
    bool name(Span t) const {
        return t.begin != t.end && identifier(bytes(t), t.end - t.begin);
    }
    Span scan(REF uint &i, uint end) const {
        skip(i, end);
        if (i == end) return Span{i, i};
        uint start = i;
        i += tokenLength(s + start, end - start, job->version);
        return Span{start, i};
    }
    bool pasteNext(uint i, uint end) const {
        skip(i, end);
        return i + 1 < end && s[i] == '#' && s[i + 1] == '#';
    }
    uint macroBucket(Span t) const { return nameBucket(bytes(t), t.end - t.begin); }
    uint findIn(Span t, uint head) const {
        for (uint k = head; k; k = state->macros[k - 1].next)
            if (equal(t, state->macros[k - 1].name)) return k - 1;
        return None;
    }
    uint find(Span t) const {
        return state->macroCount ? findIn(t, state->macroHeads[macroBucket(t)]) : None;
    }
    // These names never occupy a user's macro slot. Target values can
    // be used in #if, generated by ## or expanded directly in source.
    enum : uint { FileName = 1, LineNumber, TargetOne, TargetZero, CVersion, PointerBytes,
                  LittleEndian, BigEndian, PdpEndian, WideBytes, WideBits, WideMax,
                  Counter, IncludeDepth, HasHeader, HasNextHeader, HasEmbed, HasCAttribute,
                  SignedCharName, UnsignedCharName, SignedShortName, UnsignedShortName,
                  SignedIntName, UnsignedIntName, SignedLongName, UnsignedLongName,
                  SignedLongLongName, UnsignedLongLongName,
                  UnsignedMax, LongMax, UnsignedLongMax, LongLongMax, UnsignedLongLongMax,
                  SmallNumber = 64 };
#define MC_PREDEFINED(X) \
    X("__LINE__", LineNumber) X("__FILE__", FileName) X("__STDC_VERSION__", CVersion) \
    X("__COUNTER__", Counter) X("__INCLUDE_LEVEL__", IncludeDepth) \
    X("__has_include", HasHeader) X("__has_include_next", HasNextHeader) \
    X("__has_embed", job->version >= C23 ? HasEmbed : 0u) \
    X("__has_c_attribute", job->version >= C23 ? HasCAttribute : 0u) \
    X("__STDC_EMBED_NOT_FOUND__", job->version >= C23 ? TargetZero : 0u) \
    X("__STDC_EMBED_FOUND__", job->version >= C23 ? TargetOne : 0u) \
    X("__STDC_EMBED_EMPTY__", job->version >= C23 ? SmallNumber + 2 : 0u) \
    X("__STDC_HOSTED__", TargetZero) X("__SIZEOF_POINTER__", PointerBytes) \
    X("__SIZEOF_WCHAR_T__", WideBytes) X("__SIZEOF_WINT_T__", WideBytes) X("__ARM_SIZEOF_WCHAR_T", WideBytes) \
    X("__WCHAR_MAX__", WideMax) X("__WINT_MAX__", WideMax) X("__WCHAR_WIDTH__", WideBits) X("__WINT_WIDTH__", WideBits) \
    X("__WCHAR_TYPE__", SignedIntName) X("__WINT_TYPE__", SignedIntName) \
    X("__CHAR16_TYPE__", UnsignedShortName) X("__CHAR32_TYPE__", UnsignedIntName) \
    X("__STDC_UTF_16__", TargetOne) X("__STDC_UTF_32__", TargetOne) \
    X("__SIZE_TYPE__", UnsignedLongName) X("__PTRDIFF_TYPE__", SignedLongName) \
    X("__INTPTR_TYPE__", SignedLongName) X("__UINTPTR_TYPE__", UnsignedLongName) \
    X("__INTMAX_TYPE__", SignedLongName) X("__UINTMAX_TYPE__", UnsignedLongName) \
    X("__INT8_TYPE__", SignedCharName) X("__UINT8_TYPE__", UnsignedCharName) \
    X("__INT16_TYPE__", SignedShortName) X("__UINT16_TYPE__", UnsignedShortName) \
    X("__INT32_TYPE__", SignedIntName) X("__UINT32_TYPE__", UnsignedIntName) \
    X("__INT64_TYPE__", SignedLongLongName) X("__UINT64_TYPE__", UnsignedLongLongName) \
    X("__SCHAR_MAX__", SmallNumber + 127) X("__SHRT_MAX__", SmallNumber + 32767) \
    X("__INT_MAX__", WideMax) X("__LONG_MAX__", LongMax) \
    X("__LONG_LONG_MAX__", LongLongMax) X("__INT8_MAX__", SmallNumber + 127) \
    X("__UINT8_MAX__", SmallNumber + 255) X("__INT16_MAX__", SmallNumber + 32767) \
    X("__UINT16_MAX__", SmallNumber + 65535) X("__INT32_MAX__", WideMax) \
    X("__UINT32_MAX__", UnsignedMax) X("__INT64_MAX__", LongLongMax) \
    X("__UINT64_MAX__", UnsignedLongLongMax) X("__INTMAX_MAX__", LongMax) \
    X("__UINTMAX_MAX__", UnsignedLongMax) X("__INTPTR_MAX__", LongMax) \
    X("__UINTPTR_MAX__", UnsignedLongMax) X("__SIZE_MAX__", UnsignedLongMax) \
    X("__PTRDIFF_MAX__", LongMax) X("__BOOL_WIDTH__", TargetOne) \
    X("__LLONG_WIDTH__", SmallNumber + 64) X("__POINTER_WIDTH__", SmallNumber + 64) \
    X("__UINTPTR_WIDTH__", SmallNumber + 64) X("__INTMAX_WIDTH__", SmallNumber + 64) \
    X("__UINTMAX_WIDTH__", SmallNumber + 64) X("__FLT16_MANT_DIG__", SmallNumber + 11) \
    X("__FLT_MANT_DIG__", SmallNumber + 24) X("__DBL_MANT_DIG__", SmallNumber + 53) \
    X("__LDBL_MANT_DIG__", SmallNumber + 53) \
    X("__SIZEOF_SHORT__", SmallNumber + 2) X("__SIZEOF_INT__", WideBytes) X("__SIZEOF_FLOAT__", WideBytes) \
    X("__SIZEOF_LONG__", PointerBytes) X("__SIZEOF_LONG_LONG__", PointerBytes) \
    X("__SIZEOF_DOUBLE__", PointerBytes) X("__SIZEOF_LONG_DOUBLE__", PointerBytes) \
    X("__SIZEOF_SIZE_T__", PointerBytes) X("__SIZEOF_PTRDIFF_T__", PointerBytes) \
    X("__CHAR_BIT__", SmallNumber + 8) X("__SHRT_WIDTH__", SmallNumber + 16) X("__INT_WIDTH__", WideBits) \
    X("__SIZE_WIDTH__", SmallNumber + 64) X("__LONG_WIDTH__", SmallNumber + 64) \
    X("__INTPTR_WIDTH__", SmallNumber + 64) X("__PTRDIFF_WIDTH__", SmallNumber + 64) \
    X("__ATOMIC_RELAXED", SmallNumber) X("__ATOMIC_CONSUME", SmallNumber + 1) \
    X("__ATOMIC_ACQUIRE", SmallNumber + 2) X("__ATOMIC_RELEASE", SmallNumber + 3) \
    X("__ATOMIC_ACQ_REL", SmallNumber + 4) X("__ATOMIC_SEQ_CST", SmallNumber + 5) \
    X("__CHAR_UNSIGNED__", job->plainChar == UnsignedPlainChar ? TargetOne : 0u) \
    X("__STDC__", TargetOne) X("__CMETAL__", TargetOne) X("__APPLE__", job->standalone ? 0u : TargetOne) \
    X("__ELF__", job->standalone ? TargetOne : 0u) X("__MACH__", job->standalone ? 0u : TargetOne) \
    X("__LP64__", TargetOne) X("__arm64__", TargetOne) \
    X("__aarch64__", TargetOne) X("__AARCH64EL__", TargetOne) X("__LITTLE_ENDIAN__", TargetOne) \
    X("__DYNAMIC__", job->standalone ? 0u : TargetOne) X("__PIC__", SmallNumber + 2) X("__pic__", SmallNumber + 2) \
    X("__GCC_ASM_FLAG_OUTPUTS__", TargetOne) \
    X("__BYTE_ORDER__", LittleEndian) X("__ORDER_LITTLE_ENDIAN__", LittleEndian) \
    X("__ORDER_BIG_ENDIAN__", BigEndian) X("__ORDER_PDP_ENDIAN__", PdpEndian)
#ifndef __METAL_VERSION__
    // Also use this list for the host's plain source check.
#define MC_SPELLING(name, value) name,
    static constexpr const char *predefinedNames[] = {MC_PREDEFINED(MC_SPELLING)};
#undef MC_SPELLING
#endif
    MC_NOINLINE uint predefined(Span t) const {
        if (t.begin == t.end || !specialName(bytes(t), t.end - t.begin)) return 0;
#define MC_MATCH(name, value) if (is(t, name)) return value;
        MC_PREDEFINED(MC_MATCH)
#undef MC_MATCH
#undef MC_PREDEFINED
        return 0;
    }
    bool definedMacro(Span t) const { return predefined(t) || find(t) != None; }
    Span nextParameter(REF uint &at, uint end) const {
        Span param = scan(at, end);
        skip(at, end);
        if (at < end && s[at] == ',') ++at;
        return param;
    }

    // Store literal spellings, gap information, paste edges and parameter
    // uses. Argument tokens, expansion locations and hide sets stay dynamic.
    bool optionalName(Span t) const {
        return (job->version >= C23 || job->gnu) && is(t, "__VA_OPT__");
    }
    // C23 forbids nested __VA_OPT__. A single saved cursor is enough
    // to flatten its body into the ordinary replacement-part cache.
    MC_NOINLINE bool replacementPart(REF uint &i, Span source, uint arity, uint variadic,
                                      REF OptionalRange &group, REF Replacement &part) {
        if (group.resume) {
            source = group.body;
            if (i == source.end) {
                i = group.resume;
                group.resume = 0;
                part = Replacement{source, PartEnd};
                return true;
            }
        }
        uint before = i;
        Span t = scan(i, source.end);
        bool paste = is(t, "##");
        uint edge = before;
        if (paste) {
            if (t.begin == source.begin || i == source.end) return fail(PPPaste, t.begin);
            before = i;
            t = scan(i, source.end);
            if (is(t, "##")) return fail(PPPaste, t.begin);
        }
        uint site = t.begin;
        bool quote = arity != None && is(t, "#");
        if (quote) t = scan(i, source.end);
        if (optionalName(t)) {
            if (!variadic || group.resume || !is(scan(i, source.end), "(")) return fail(PPOptional, site);
            skip(i, source.end);
            uint begin = i, depth = 1;
            while (i < source.end) {
                Span item = scan(i, source.end);
                if (is(item, "(")) ++depth;
                if (is(item, ")") && !--depth) {
                    uint end = item.begin;
                    while (end > begin && space(s[end - 1])) --end;
                    group = OptionalRange{Span{begin, end}, i};
                    part.text = group.body;
                    part.flags = PartOptional | (site != before ? PartSpace : 0) |
                                 (paste ? PartPaste : 0) | (quote ? PartQuote : 0);
                    i = begin;
                    return true;
                }
            }
            return fail(PPOptional, site);
        }
        uint param = None;
        if (is(t, "__VA_ARGS__")) {
            if (!variadic) return fail(PPVariadic, t.begin);
            param = arity - 1;
        } else if (arity != None && name(t)) {
            for (uint j = 0; j < arity; ++j)
                if (equal(t, state->parameters[j])) { param = j; break; }
        }
        if (quote && param == None) return fail(PPHash, site);
        // GNU comma deletion applies only to a literal comma adjacent
        // to ## __VA_ARGS__. It is not an ordinary paste operation.
        bool comma = false;
        if (job->gnu && paste && variadic && param + 1 == arity && !quote) {
            while (edge > source.begin && space(s[edge - 1])) --edge;
            if (edge > source.begin && s[edge - 1] == ',') { comma = true; paste = false; }
        }
        bool raw = param != None && (quote || paste || comma || pasteNext(i, source.end));
        part.text = t;
        part.flags = (param + 1) | (site != before ? PartSpace : 0) | (quote ? PartQuote : 0) |
                     (paste ? PartPaste : 0) | (raw ? PartRaw : 0) | (comma ? PartComma : 0);
        return true;
    }

    void undefine(Span key, uint slot) {
        if (slot == None) return;
        DEV uint *link = &state->macroHeads[macroBucket(key)];
        while (*link != slot + 1) link = &state->macros[*link - 1].next;
        *link = state->macros[slot].next;
        state->macros[slot].next = state->freeMacro;
        state->freeMacro = slot + 1;
    }
    bool install(Macro m, uint site) {
        uint slot;
        if (state->freeMacro) {
            slot = state->freeMacro - 1;
            state->freeMacro = state->macros[slot].next;
        } else {
            if (state->macroCount == MaxMacros) return fail(PPLimit, site);
            slot = state->macroCount++;
        }
        uint bucket = macroBucket(m.name);
        m.next = state->macroHeads[bucket];
        state->macros[slot] = m;
        state->macroHeads[bucket] = slot + 1;
        return true;
    }

    // Replacements and parameter spellings refer to immutable header
    // bytes. Snapshot just the descriptor. An undefined name might be
    // generated by stringification, so keep its bytes past the next line.
    MC_NOINLINE bool saveMacro(Span key, bool push, uint site) {
        uint n = key.end - key.begin;
        if (!name(key)) return fail(PPName, site);
        DEV const uchar *p = bytes(key);
        for (uint j = 1; j < n; ++j) if (!word(p[j])) return fail(PPName, site);
        if (predefined(key)) return true;
        uint slot = find(key);
        if (push) {
            if (state->savedCount == MaxSavedMacros) return fail(PPLimit, site);
            DEV SavedMacro &save = state->saved[state->savedCount++];
            save = SavedMacro{};
            if (slot != None) save.descriptor = state->macros[slot];
            else {
                if (n > MaxSavedName) return fail(PPLimit, site);
                save.length = n;
                for (uint j = 0; j < n; ++j) save.name[j] = p[j];
            }
            return true;
        }
        // Independent stacks can be interleaved. The most recent matching
        // entry wins, even if other names have been pushed since then.
        for (uint j = state->savedCount; j; --j) {
            DEV SavedMacro &save = state->saved[j - 1];
            if (!save.length) {
                if (!equal(key, save.descriptor.name)) continue;
            } else {
                if (save.length != n) continue;
                uint k = 0;
                while (k < n && save.name[k] == p[k]) ++k;
                if (k != n) continue;
            }
            undefine(key, slot);
            if (!save.length && !install(save.descriptor, site)) return false;
            for (; j < state->savedCount; ++j) state->saved[j - 1] = state->saved[j];
            --state->savedCount;
            break;
        }
        return true;
    }
    MC_NOINLINE bool macroPragma(Span body, bool escaped, bool push, uint site) {
        if (!pragmaChar(body, '(')) return fail(PPDirective, site);
        if (escaped && !pragmaChar(body, '\\')) return fail(PPDirective, site);
        if (!pragmaChar(body, '"', !escaped)) return fail(PPDirective, site);
        Span key = {body.begin, body.begin};
        while (body.begin < body.end && word(*bytes(body))) ++body.begin;
        key.end = body.begin;
        if (escaped && !pragmaChar(body, '\\', false)) return fail(PPDirective, site);
        if (!pragmaChar(body, '"', false) || !pragmaChar(body, ')')) return fail(PPDirective, site);
        while (body.begin < body.end && space(*bytes(body))) ++body.begin;
        if (body.begin != body.end) return fail(PPDirective, site);
        return saveMacro(key, push, site);
    }
    bool pragmaChar(REF Span &body, uint c, bool skipSpace = true) const {
        while (skipSpace && body.begin < body.end && space(*bytes(body))) ++body.begin;
        if (body.begin == body.end || *bytes(body) != c) return false;
        ++body.begin;
        return true;
    }

    bool define(uint i, uint end, bool remove) {
        Span key = scan(i, end);
        if (!name(key)) return fail(PPName, key.begin);
        if (predefined(key)) return fail(PPPredefined, key.begin);
        if (is(key, "__VA_ARGS__")) return fail(PPVariadic, key.begin);
        if (optionalName(key)) return fail(PPOptional, key.begin);
        uint slot = find(key);
        if (remove) {
            skip(i, end);
            if (i != end) return fail(PPDirective, i);
            undefine(key, slot);
            return true;
        }
        Macro m = {};
        m.name = key;
        m.arity = None;
        // Whitespace between the macro name and '(' changes its meaning.
        if (i < end && s[i] == '(') {
            m.arity = 0;
            ++i;
            m.parameters = i;
            skip(i, end);
            if (i < end && s[i] != ')') {
                for (;;) {
                    Span param = scan(i, end);
                    m.variadic = is(param, "...");
                    if ((!m.variadic && !name(param)) || m.arity == Parameters)
                        return fail(PPParameters, param.begin);
                    if (is(param, "__VA_ARGS__")) return fail(PPVariadic, param.begin);
                    if (optionalName(param)) return fail(PPOptional, param.begin);
                    for (uint j = 0; j < m.arity; ++j)
                        if (equal(param, state->parameters[j])) return fail(PPParameters, param.begin);
                    state->parameters[m.arity++] = param;
                    skip(i, end);
                    if (m.variadic || i == end || s[i] != ',') break;
                    ++i;
                }
            }
            if (i == end || s[i] != ')') return fail(PPParameters, key.begin);
            ++i;
        }
        skip(i, end);
        while (end > i && space(s[end - 1])) --end;
        m.replacement = Span{i, end};
        m.first = m.limit = state->cachedCount;
        OptionalRange group = {};
        while (i < end) {
            Replacement part;
            if (!replacementPart(i, m.replacement, m.arity, m.variadic, group, part)) return false;
            if (part.flags & PartOptional) m.used |= 1ul << (m.arity - 1);
            uint param = (part.flags & PartParameter) - 1;
            if (param != None) {
                if (part.flags & PartRaw) m.raw |= 1ul << param;
                else if (group.resume) m.optional |= 1ul << param;
                else m.used |= 1ul << param;
            }
            if (job->useCaches && m.limit < MaxCachedParts) state->parts[m.limit] = part;
            ++m.limit;
        }
        m.optional &= ~m.used;
        if (slot != None) {
            DEV Macro &prior = state->macros[slot];
            if (m.arity != prior.arity || !equal(m.replacement, prior.replacement))
                return fail(PPRedefined, key.begin);
            uint at = prior.parameters;
            if (m.arity != None)
                for (uint j = 0; j < m.arity; ++j)
                    if (!equal(state->parameters[j], nextParameter(at, prior.replacement.begin)))
                        return fail(PPRedefined, key.begin);
            return true;
        }
        if (!job->useCaches || m.limit > MaxCachedParts) m.first = None;
        else state->cachedCount = m.limit;
        return install(m, key.begin);
    }

    // During rescan, stream[0..front) is contiguous and the rest of
    // the line hugs the high end of the same allocation. Keep that gap
    // near the expansion cursor, so changing the length of every macro
    // in a long line need not shift the whole suffix for each use.
    MC_NOINLINE void unpack(uint through) {
        uint freeSlots = job->streamCapacity - count;
        if (freeSlots) {
            work.tokenMoves += through - front;
            for (uint j = front; j < through; ++j)
                stream[j] = stream[j + freeSlots];
        }
        front = through;
    }
    void requirePrefix(uint through) {
        if (through > front) unpack(through);
    }
    // The old range ends at 'end', the new one ends at 'after'. All
    // call/argument indices are logical, never offsets into the tail.
    MC_NOINLINE void resizeRange(uint end, uint after) {
        if (after == end) return;
        uint following = count - end;
        bool compact = following <= 8 && front == count;
#ifndef __METAL_VERSION__
        // The independent verifier always uses the original flat stream.
        compact |= !job->useCaches;
#endif
        if (compact) {
            work.tokenMoves += following;
            if (after > end) {
                for (uint j = count; j > end; --j)
                    stream[j - 1 + after - end] = stream[j - 1];
            } else {
                for (uint j = end; j < count; ++j)
                    stream[j + after - end] = stream[j];
            }
            front = after + following;
        } else {
            // [end,front) joins the existing suffix. Shifting right
            // visits the final element first, even if the ranges overlap.
            uint freeSlots = job->streamCapacity - count;
            if (freeSlots) {
                work.tokenMoves += front - end;
                for (uint j = front; j > end; --j)
                    stream[j - 1 + freeSlots] = stream[j - 1];
            }
            front = after;
        }
        count = after + following;
    }

    // Macro bindings change between roots and even between visits to
    // the same header. Stop at the first possible expansion in this root.
    // Return None once output space is reserved for the whole line.
    MC_NOINLINE uint cachedTokens(uint at, uint header) {
        uint length = LineWord::count(header), first = 0;
        if (!state->macroCount && !(header & LineWord::HasSpecial)) first = length;
        while (first < length) {
            uint record = words[at + 1 + first], key = LineWord::tag(record);
            if (key == LineWord::Special) break;
            if (key) {
                uint head = state->macroHeads[key - 1];
                Span name = {at + LineWord::low(record), at + LineWord::high(record)};
                if (head && findIn(name, head) != None) break;
            }
            ++first;
        }
        // Retain the exact tick and diagnostic site at the step limit.
        if (first > MaxSteps - state->steps) first = 0;
        state->steps += first;
        uint size = LineWord::high(header) + 1;
        if (first == length && size <= job->capacity - job->written) {
            // The newline's origin must already be valid when run() writes
            // the sentinel. No other consumer reads the text this dispatch.
            uint dst = job->base + job->written;
            origins[dst] = at;
            if (size >= MinCopy) copies[job->base / MinCopy + queued++] = dst;
            else copyLine(dst, words, s, location, out, origins);
            out[dst + size - 1] = '\n';
            origins[dst + size - 1] = location[at + LineWord::low(header)];
            job->written += size;
            return None;
        }
        // A possible expansion or an output continuation needs the stream.
        uint previous = 0;
        for (uint j = 0; j < length; ++j) {
            uint record = words[at + 1 + j];
            uint begin = at + LineWord::low(record), end = at + LineWord::high(record);
            stream[j] = Lexeme{Span{begin, end}, begin, begin, uint(j && previous != begin), 0};
            previous = end;
        }
        front = count = length;
        return first;
    }

    MC_NOINLINE bool tokens(uint i, uint end, bool condition) {
        uint previous = count ? stream[count - 1].text.end : 0;
        skip(i, end);
        while (i < end) {
            if (count >= job->streamCapacity) return growStream(i);
            Lexeme t = {};
            t.site = t.expansionEnd = i;
            t.spaced = count && previous != i;
            t.text = scan(i, end);
            if (condition && is(t.text, "defined")) {
                Span key = scan(i, end);
                bool paren = is(key, "(");
                if (paren) key = scan(i, end);
                if (!name(key) || (paren && !is(scan(i, end), ")")))
                    return fail(PPExpression, t.site);
                // Input tokens can now outnumber generated spellings.
                if (MaxGenerated - generated < 2) return fail(PPLimit, t.site);
                uint start = Generated + generated;
                state->spelling[generated++] = definedMacro(key) ? '1' : '0';
                state->spelling[generated++] = 0;
                t.text = Span{start, start + 1};
            }
            previous = t.text.end;
            stream[count++] = t;
            skip(i, end);
        }
        front = count;
        return true;
    }

    // Ordinary C may put a newline anywhere between a macro name and
    // its closing parenthesis. Append only when the outer expansion
    // needs more input. Never cross a directive, file or prescan boundary.
    MC_NOINLINE bool continueLine(uint stop, REF uint &last, bool requireOpen) {
        DEV Input &input = state->inputs[state->inputCount - 1];
        uint start = input.at, lines = 1;
        while (start < stop && (space(s[start]) || s[start] == '\n')) {
            lines += uint(s[start] == '\n');
            ++start;
        }
        if (start >= stop || s[start] == '#' || (requireOpen && s[start] != '(')) return true;
        if (!tick(start)) return false;
        // In an inactive body even the blank continuation lines are
        // reached by the ordinary line loop, each with its own tick.
        input.guard.steps += lines;
        last = start;
        while (last < stop && s[last] != '\n') ++last;
        input.at = last + uint(last < stop);
        requirePrefix(count);
        return tokens(start, last, false);
    }

    bool arguments(DEV Call &call, uint end, uint stop, REF uint &last) {
        uint first = call.start + 2, nesting = 0, n = 0;
        DEV const Macro &m = state->macros[call.macro];
        uint arity = m.arity;
        call.saved = rawTop;
        call.omitted = 0;
        for (uint j = first;; ++j) {
            if (j == end) {
                if (!continueLine(stop, last, false)) return false;
                if (!stop || count == end) break;
                end = count;
            }
            requirePrefix(j + 1);
            Lexeme t = stream[j];
            if (is(t.text, "(")) { ++nesting; continue; }
            bool close = is(t.text, ")");
            if (nesting) {
                if (close) --nesting;
                continue;
            }
            if (!close && !is(t.text, ",")) continue;
            // The last slot collects all remaining arguments, including
            // their comma tokens and whitespace for #__VA_ARGS__.
            if (!close && m.variadic && n + 1 == arity) continue;
            if (arity || j != call.start + 2 || !close) {
                if (n >= arity) return fail(PPArity, t.site);
                // Only mixed uses need a backup. Preserve them at the high
                // end of the replacement buffer for this call's lifetime.
                if (((m.used | m.optional) & m.raw) & (1ul << n)) {
                    if (j - first > rawTop) return growStream(t.site);
                    call.originals[n] = Span{rawTop - (j - first), rawTop};
                    rawTop -= j - first;
                    for (uint k = first; k < j; ++k)
                        replacement[rawTop + k - first] = stream[k];
                }
                call.args[n++] = Span{first, j};
            }
            if (close) {
                if ((job->gnu || job->version >= C23) && m.variadic) {
                    if (n + 1 == arity) {
                        call.args[n] = Span{j, j};
                        call.originals[n] = Span{rawTop, rawTop};
                        call.omitted = 1;
                        ++n;
                    } else if (arity == 1 && j == call.start + 2) call.omitted = 1;
                }
                if (n != arity) return fail(PPArity, t.site);
                call.end = j + 1;
                return true;
            }
            first = j + 1;
        }
        return fail(PPUnclosedCall, stream[call.start].site);
    }

    bool put(uchar c, uint site) {
        if (generated == MaxGenerated) return fail(PPLimit, site);
        state->spelling[generated++] = c;
        return true;
    }
    // Count physical newlines lazily. Argument prescan can visit a later
    // line before the outer replacement is rescanned, so allow backtracking.
    uint lineNumber(DEV Input &input, Lexeme t) const {
        uint base = files[input.file].base;
        uint at = location[t.expansionEnd];
        // Clang starts a replacement's expansion range at the leading
        // splice of its final token. Direct uses keep their physical site.
        if (t.text.begin != t.site) {
            while (at > base && newline(raw[at - 1])) {
                uint p = at - 1;
                if (raw[p] == '\n' && p > base && raw[p - 1] == '\r') --p;
                if (p == base || raw[p - 1] != '\\') break;
                at = p - 1;
            }
        }
        while (input.lineAt != at) {
            bool forward = input.lineAt < at;
            uint p = forward ? input.lineAt++ : --input.lineAt;
            if (raw[p] == '\r' || (raw[p] == '\n' && (p == base || raw[p - 1] != '\r')))
                input.number = forward ? input.number + 1 : input.number - 1;
        }
        return input.number;
    }
    bool recordLine(LineControl control, uint site) {
        if (state->controlCount == MaxLineControls) return fail(PPLimit, site);
        control.output = job->written;
        state->controls[state->controlCount++] = control;
        return true;
    }
    LineControl currentLine(uint id) const {
        return id ? state->controls[id - 1] : LineControl{};
    }
    MC_NOINLINE bool setLine(DEV Input &input, uint end, uint site) {
        if (!count || count > 2) return fail(PPLine, site);
        Span token = stream[0].text;
        DEV const uchar *p = bytes(token);
        uint n = 0;
        for (uint i = 0; i < token.end - token.begin; ++i) {
            if (!digit(p[i]) || n > (2147483647u - (p[i] - '0')) / 10) return fail(PPLine, site);
            n = n * 10 + (p[i] - '0');
        }
        if (!n) return fail(PPLine, site);
        Span name = currentLine(input.control).name;
        if (count == 2) {
            token = stream[1].text;
            p = bytes(token);
            uint size = token.end - token.begin;
            if (size < 2 || p[0] != '"' || p[size - 1] != '"') return fail(PPLine, site);
            // Generated tokens disappear on the next line. Own the decoded
            // bytes for later __FILE__ expansions, diagnostics and DWARF.
            uint at = state->nameBytes;
            for (uint i = 1; i < size - 1;) {
                uint value;
                if (!readLiteral(p, i, size - 1, CharType, value) || !value) return fail(PPLine, site);
                while (value) {
                    if (at == MaxLineNames) return fail(PPLimit, site);
                    state->lineNames[at++] = uchar(value);
                    value >>= 8;
                }
            }
            name = Span{state->nameBytes, at};
            state->nameBytes = at;
        }
        // Anchor just past the directive's physical newline. The next
        // token can be several spliced lines or a comment further on.
        uint anchor = location[end];
        if (newline(raw[anchor])) {
            if (raw[anchor] == '\r' && raw[anchor + 1] == '\n') ++anchor;
            ++anchor;
        }
        if (!recordLine(LineControl{0, anchor, n, name}, site)) return false;
        input.control = state->controlCount;
        input.lineAt = anchor;
        input.number = n;
        return true;
    }
    bool expandPredefined(DEV Lexeme &t, uint which) {
        DEV Input &input = state->inputs[state->inputCount - 1];
        uint start = Generated + generated;
        if (which == FileName) {
            Source file = files[input.file];
            if (!put('"', t.site)) return false;
            Span name = currentLine(input.control).name;
            for (uint j = name.begin ? name.begin : file.base + file.size + 1;
                 name.begin ? j < name.end : raw[j] != 0; ++j) {
                uchar c = name.begin ? state->lineNames[j] : raw[j];
                if ((c == '\\' || c == '"' || newline(c)) && !put('\\', t.site)) return false;
                if (!put(c == '\n' ? 'n' : c == '\r' ? 'r' : c, t.site)) return false;
            }
            if (!put('"', t.site)) return false;
        } else if (which >= UnsignedMax && which <= UnsignedLongLongMax) {
            // Keep each suffix on the original token for _Generic and #.
            LIT char *digits = which == UnsignedMax ? "4294967295U" :
                               which == LongMax ? "9223372036854775807L" :
                               which == UnsignedLongMax ? "18446744073709551615UL" :
                               which == LongLongMax ? "9223372036854775807LL" : "18446744073709551615ULL";
            for (uint i = 0; digits[i]; ++i) if (!put(uchar(digits[i]), t.site)) return false;
        } else {
            uint level = state->inputCount - 1;
            if (level && state->inputs[1].file == job->preamble) --level;
            uint value = which >= SmallNumber ? which - SmallNumber :
                         which == Counter ? state->counter++ : which == IncludeDepth ? level :
                         which == LineNumber ? lineNumber(input, t) : which == CVersion ? job->version :
                         which == WideBytes ? 4 : which == WideBits ? 32 : which == WideMax ? 2147483647 :
                         which == PointerBytes ? 8 : which == LittleEndian ? 1234 :
                         which == BigEndian ? 4321 : which == PdpEndian ? 3412 : uint(which == TargetOne);
            uint divisor = 1;
            while (value / divisor >= 10) divisor *= 10;
            do {
                if (!put(uchar('0' + value / divisor % 10), t.site)) return false;
                divisor /= 10;
            } while (divisor);
            if (which == CVersion && !put('L', t.site)) return false;
        }
        t.text = Span{start, Generated + generated};
        return put(0, t.site);
    }
    bool stringify(DEV const Lexeme *input, Span arg, REF Lexeme &result) {
        uint site = result.site, start = Generated + generated;
        if (!put('"', site)) return false;
        bool started = false, gap = false;
        for (uint j = arg.begin; j < arg.end; ++j) {
            Lexeme t = input[j];
            if (t.text.begin == None) { gap |= t.spaced != 0; continue; }
            if (started && (gap || t.spaced) && !put(' ', site)) return false;
            started = true;
            gap = false;
            DEV const uchar *p = bytes(t.text);
            for (uint k = 0; k < t.text.end - t.text.begin; ++k) {
                if ((p[k] == '"' || p[k] == '\\') && !put('\\', site)) return false;
                if (!put(p[k], site)) return false;
            }
        }
        if (!put('"', site)) return false;
        result.text = Span{start, Generated + generated};
        return put(0, site);
    }
    bool hidden(uint set, uint id) const {
        while (set) {
            uint entry = state->hides[set - 1];
            if ((entry >> 16) == id) return true;
            set = entry & 65535;
        }
        return false;
    }
    uint hide(uint set, uint id, uint site) {
        if (hideCount == MaxHides) { fail(PPLimit, site); return 0; }
        state->hides[hideCount++] = (id << 16) | set;
        return hideCount;
    }
    MC_NOINLINE uint mergeHides(uint a, uint b, bool intersect, uint site) {
        if (a == b) return a;
        if (!a || !b) return intersect ? 0 : a | b;
        uint result = intersect ? 0 : b;
        while (a) {
            uint entry = state->hides[a - 1], id = entry >> 16;
            if (hidden(b, id) == intersect) {
                result = hide(result, id, site);
                if (!result) return 0;
            }
            a = entry & 65535;
        }
        return result;
    }
    bool pasteTokens(DEV Lexeme &left, Lexeme right, uint site) {
        // Empty arguments are placemarkers until a whole ## chain finishes.
        if (right.text.begin == None) return true;
        if (left.text.begin == None) {
            right.spaced = left.spaced;
            left = right;
            return true;
        }
        Span a = left.text, b = right.text;
        uint n = a.end - a.begin, m = b.end - b.begin;
        if (n + m >= MaxGenerated - generated) return fail(PPLimit, site);
        DEV uchar *dst = state->spelling + generated;
        DEV const uchar *x = bytes(a), *y = bytes(b);
        for (uint j = 0; j < n; ++j) dst[j] = x[j];
        for (uint j = 0; j < m; ++j) dst[n + j] = y[j];
        dst[n + m] = 0;
        if (tokenLength(dst, n + m, job->version) != n + m) return fail(PPBadPaste, site);
        uint start = Generated + generated;
        generated += n + m + 1;
        left.text = Span{start, start + n + m};
        left.site = site;
        left.hidden = mergeHides(left.hidden, right.hidden, true, site);
        return job->status != Failed;
    }

    // Keep any placemarkers in the body until both paste edges of the
    // group are resolved. Only stringification removes them early.
    MC_NOINLINE bool finishOptional(uint first, uint flags, Lexeme use, REF uint &length) {
        if ((flags & PartQuote) || first == length) {
            if (first == rawTop) return growStream(use.site);
            if (flags & PartQuote) {
                if (!stringify(replacement, Span{first, length}, use)) return false;
            } else use.text = Span{None, None};
            replacement[first] = use;
            length = first + 1;
        }
        replacement[first].spaced = uint((flags & PartSpace) != 0);
        if (flags & PartPaste) {
            if (!first) return fail(PPPaste, use.site);
            if (!pasteTokens(replacement[first - 1], replacement[first], use.site)) return false;
            replacement[first - 1].expansionEnd = use.expansionEnd;
            for (uint j = first + 1; j < length; ++j) replacement[j - 1] = replacement[j];
            --length;
        }
        return true;
    }
    bool substitute(DEV const Call &call, uint depth) {
        requirePrefix(call.end);
        DEV Macro &m = state->macros[call.macro];
        Lexeme use = stream[call.start];
        if (m.arity != None) {
            // The diagnostic stays at the invocation. __LINE__ in the
            // replacement tracks the closing token of the function call.
            use.expansionEnd = stream[call.end - 1].expansionEnd;
            use.hidden = mergeHides(use.hidden, stream[call.end - 1].hidden, true, use.site);
        }
        use.hidden = hide(use.hidden, call.macro, use.site);
        if (!use.hidden) return false;
        bool cached = m.first != None;
        ++work.expansions;
        work.cached += cached;
        // A cached object macro with one token preserves the stream shape.
        // Replace its spelling and hide set in place. The caller rescans it.
        if (cached && m.arity == None && m.limit == m.first + 1 && rawTop) {
            use.text = m.replacement;
            stream[call.start] = use;
            return true;
        }
        uint i = cached ? m.first : m.replacement.begin, length = 0;
        uint limit = cached ? m.limit : m.replacement.end;
        if (!cached && m.arity != None) {
            uint at = m.parameters;
            for (uint j = 0; j < m.arity; ++j)
                state->parameters[j] = nextParameter(at, m.replacement.begin);
        }
        bool placeholders = false, gap = false, skipBody = false;
        OptionalRange group = {};
        uint first = 0, flags = 0;
        while (i < limit) {
            Replacement token;
            if (cached) token = state->parts[i++];
            else if (!replacementPart(i, m.replacement, m.arity, m.variadic, group, token)) return false;
            if (token.flags & PartOptional) {
                Span va = call.args[m.arity - 1];
                first = length;
                flags = token.flags | (gap ? PartSpace : 0);
                skipBody = va.begin == va.end;
                gap = false;
                continue;
            }
            if (token.flags & PartEnd) {
                if (!finishOptional(first, flags, use, length)) return false;
                placeholders = true;
                skipBody = false;
                continue;
            }
            if (skipBody) continue;
            Span part = token.text;
            bool spaced = gap || (token.flags & PartSpace);
            gap = false;
            bool quote = token.flags & PartQuote;
            bool paste = token.flags & PartPaste;
            if ((token.flags & PartComma) && call.omitted) {
                if (!length) return fail(PPPaste, use.site);
                --length;
                gap = spaced || replacement[length].spaced;
                continue;
            }
            uint param = (token.flags & PartParameter) - 1;
            Span arg = {};
            DEV const Lexeme *input = stream;
            uint parts = 1;
            if (param != None) {
                bool raw = token.flags & PartRaw;
                bool saved = raw && ((m.used | m.optional) & (1ul << param));
                if (saved) input = replacement;
                arg = saved ? call.originals[param] : call.args[param];
                if (!quote) {
                    parts = arg.end - arg.begin;
                    if (!parts && !raw) { gap = spaced; continue; }
                }
            }
            for (uint j = 0; j < (parts ? parts : 1); ++j) {
                Lexeme t = use;
                if (quote) {
                    if (!stringify(input, arg, t)) return false;
                } else if (param == None) t.text = part;
                else if (!parts) {
                    t.text = Span{None, None};
                    placeholders = true;
                } else {
                    t = input[arg.begin + j];
                    t.hidden = mergeHides(use.hidden, t.hidden, false, use.site);
                    if (!t.hidden) return false;
                }
                if (!j) t.spaced = spaced;
                if (paste) {
                    if (!length) return fail(PPPaste, use.site);
                    if (!pasteTokens(replacement[length - 1], t, use.site)) return false;
                    replacement[length - 1].expansionEnd = use.expansionEnd;
                    paste = false;
                } else {
                    if (length == rawTop) return growStream(use.site);
                    replacement[length++] = t;
                }
            }
        }
        if (placeholders) {
            uint kept = 0, skippedSpace = 0;
            for (uint j = 0; j < length; ++j) {
                Lexeme t = replacement[j];
                if (t.text.begin == None) { skippedSpace |= t.spaced; continue; }
                t.spaced |= skippedSpace;
                replacement[kept++] = t;
                skippedSpace = 0;
            }
            gap |= skippedSpace != 0;
            length = kept;
        }
        // Later stringification can observe whitespace across an empty
        // parameter or an entire invocation that disappeared on rescan.
        if (length) replacement[0].spaced = use.spaced;
        if (call.end < count && (gap || (!length && use.spaced))) {
            requirePrefix(call.end + 1);
            stream[call.end].spaced = 1;
        }
        if (m.arity != None) rawTop = call.saved;

        return splice(call.start, call.end, length, depth, use.site);
    }

    MC_NOINLINE bool splice(uint start, uint end, uint length, uint depth, uint site) {
        // Splice the replacement into the surrounding stream, then rescan
        // from its first token. This also handles aliases followed by '('.
        uint after = start + length;
        if (after + count - end > job->streamCapacity) return growStream(site);
        resizeRange(end, after);
        for (uint j = 0; j < length; ++j)
            stream[start + j] = replacement[j];

        for (uint d = 0; d < depth; ++d) {
            DEV Call &outer = state->calls[d];
            outer.end = outer.end + after - end;
            uint n = state->macros[outer.macro].arity;
            for (uint j = outer.current; j < n; ++j) {
                if (j != outer.current) outer.args[j].begin = outer.args[j].begin + after - end;
                outer.args[j].end = outer.args[j].end + after - end;
            }
        }
        return true;
    }

    // Keep target types as individual tokens so argument prescan, token
    // pasting and stringification see the Darwin compiler's exact spelling.
    MC_NOINLINE bool expandType(uint i, uint depth, uint which) {
        Lexeme use = stream[i];
        LIT char *text = which == SignedCharName ? "signed char" :
                         which == UnsignedCharName ? "unsigned char" :
                         which == SignedShortName ? "short" :
                         which == UnsignedShortName ? "unsigned short" :
                         which == SignedIntName ? "int" :
                         which == UnsignedIntName ? "unsigned int" :
                         which == SignedLongName ? "long int" :
                         which == UnsignedLongName ? "long unsigned int" :
                         which == SignedLongLongName ? "long long int" : "long long unsigned int";
        uint length = 0;
        for (uint j = 0; text[j];) {
            if (length == rawTop) return growStream(use.site);
            uint start = Generated + generated;
            while (text[j] && text[j] != ' ') if (!put(uchar(text[j++]), use.site)) return false;
            use.text = Span{start, Generated + generated};
            if (!put(0, use.site)) return false;
            replacement[length++] = use;
            use.spaced = 1;
            if (text[j]) ++j;
        }
        return splice(i, i + 1, length, depth, use.site);
    }

    // Prescan arguments before substitution. The explicit stack preserves
    // original argument boundaries even when a macro expands to a comma.
    MC_NOINLINE bool expand(uint stop, REF uint &last, bool condition, uint i = 0) {
        uint depth = 0;
        while (depth || i < count) {
            bool finished = false;
            uint end = count;
            if (depth) {
                DEV Call &outer = state->calls[depth - 1];
                end = outer.args[outer.current].end;
                // An unused argument is balanced by arguments() but its
                // tokens must not trigger any nested macro expansions.
                DEV const Macro &descriptor = state->macros[outer.macro];
                U64 used = outer.optionalPass ? descriptor.optional : descriptor.used;
                if (i == end || !(used & (1ul << outer.current))) {
                    if (++outer.current < descriptor.arity) {
                        i = outer.args[outer.current].begin;
                        continue;
                    }
                    if (descriptor.optional && !outer.optionalPass) {
                        Span va = outer.args[descriptor.arity - 1];
                        if (va.begin != va.end) {
                            outer.optionalPass = 1;
                            outer.current = 0;
                            i = outer.args[0].begin;
                            continue;
                        }
                    }
                    --depth;
                    i = outer.start;
                    finished = true;
                }
            }
            // Parse directly into scratch. A call can hold 128 spans,
            // and neither plain tokens nor rescan require copying them.
            DEV Call &call = state->calls[depth];
            if (!finished) {
                requirePrefix(i + 1);
                Lexeme t = stream[i];
                if (!tick(t.site)) return false;
                // At top-level rescan the pragma's string argument has
                // been expanded by the time we see its closing parenthesis.
                // Restore the macro before expanding later tokens on this
                // line. Remove the operator so output growth cannot replay it.
                if (stop && !depth && i >= 3 && is(t.text, ")") && is(stream[i - 3].text, "_Pragma")) {
                    uint op = i - 3;
                    bool keep = false;
                    if (!pragmaOperator(op, state->inputs[state->inputCount - 1].file, stream[op].site, keep))
                        return false;
                    uint removed = 4 - uint(keep);
                    i = op + uint(keep);
                    resizeRange(i + removed, i);
                    continue;
                }
                if (!name(t.text)) { ++i; continue; }
                uint which = specialName(bytes(t.text), t.text.end - t.text.begin) ? predefined(t.text) : 0;
                if (which == HasHeader || which == HasNextHeader || which == HasEmbed || which == HasCAttribute) {
                    if (!condition) return fail(PPExpression, t.site);
                    hasProbes = true;
                    ++i;
                    // A literal <...> is a header name. Its components
                    // are not separate macro invocations.
                    if (i + 1 < end) requirePrefix(i + 2);
                    if (i + 1 < end && is(stream[i].text, "(") && is(stream[i + 1].text, "<")) {
                        i += 2;
                        while (i < end) {
                            requirePrefix(i + 1);
                            if (is(stream[i].text, ">")) break;
                            ++i;
                        }
                    }
                    continue;
                }
                if (which >= SignedCharName && which <= UnsignedLongLongName) {
                    if (!expandType(i, depth, which)) return false;
                    continue;
                }
                if (which) {
                    if (!expandPredefined(stream[i++], which)) return false;
                    continue;
                }
                uint id = find(t.text);
                if (id == None || hidden(t.hidden, id)) { ++i; continue; }
                call.macro = id;
                call.current = call.optionalPass = 0;
                call.start = i;
                call.end = i + 1;
                if (state->macros[id].arity != None) {
                    if (!depth && i + 1 == end && stop) {
                        if (!continueLine(stop, last, true)) return false;
                        end = count;
                    }
                    if (i + 1 < end) requirePrefix(i + 2);
                    if (i + 1 == end || !is(stream[i + 1].text, "(")) { ++i; continue; }
                    if (!arguments(call, end, depth ? 0 : stop, last)) return false;
                    if (state->macros[id].arity) {
                        if (depth == MaxCalls) return fail(PPLimit, t.site);
                        ++depth;
                        i = call.args[0].begin;
                        continue;
                    }
                }
            }
            if (!substitute(call, depth)) return false;
        }
        // Probes, output suspension and host repacking all consume a
        // contiguous line. The gap is private to this expansion.
        requirePrefix(count);
        return true;
    }

    void write(uchar byte, uint site) {
        uint dst = job->base + job->written++;
        out[dst] = byte;
        origins[dst] = location[site];
    }
    bool once(uint file, uint site) {
        for (uint k = 0; k < state->onceCount; ++k)
            if (state->once[k] == file) return true;
        if (state->onceCount == MaxOnce) return fail(PPLimit, site);
        state->once[state->onceCount++] = file;
        return true;
    }
    Span pragmaWord(REF Span &body) const {
        while (body.begin < body.end && space(*bytes(body))) ++body.begin;
        uint start = body.begin;
        while (body.begin < body.end && word(*bytes(body))) ++body.begin;
        return Span{start, body.begin};
    }
    // Resolve the stack before emission so growth and shared prefixes
    // never repeat a push or pop. Preserve the effective alignment in
    // preprocessed C as a single generated spelling.
    MC_NOINLINE bool packPragma(Span body, uint site, uint slot) {
        if (!pragmaChar(body, '(')) return fail(PPDirective, site);
        Span arg = pragmaWord(body);
        bool push = is(arg, "push"), pop = is(arg, "pop");
        uint limit = 0;
        if (push || pop) {
            if (push) {
                if (state->packDepth == MaxFrames) return fail(PPLimit, site);
                state->packStack[state->packDepth++] = state->packLimit;
                limit = state->packLimit;
            } else {
                if (!state->packDepth) return fail(PPDirective, site);
                limit = state->packStack[--state->packDepth];
            }
            if (pragmaChar(body, ',')) {
                arg = pragmaWord(body);
                if (arg.begin == arg.end) return fail(PPDirective, site);
            } else arg.end = arg.begin;
        }
        if (arg.begin != arg.end) {
            if (is(arg, "16")) limit = 16;
            else if (arg.end - arg.begin == 1 && digit(*bytes(arg))) {
                limit = *bytes(arg) - '0';
                if (limit & (limit - 1)) return fail(PPDirective, site);
            } else return fail(PPDirective, site);
        }
        if (!pragmaChar(body, ')')) return fail(PPDirective, site);
        while (body.begin < body.end && space(*bytes(body))) ++body.begin;
        if (body.begin != body.end) return fail(PPDirective, site);
        state->packLimit = limit;
        LIT char *prefix = "_Pragma(\"pack(";
        if (MaxGenerated - generated < 20) return fail(PPLimit, site);
        uint start = Generated + generated;
        for (uint j = 0; prefix[j]; ++j) state->spelling[generated++] = prefix[j];
        if (limit == 16) state->spelling[generated++] = '1';
        state->spelling[generated++] = uchar('0' + limit % 10);
        state->spelling[generated++] = ')';
        state->spelling[generated++] = '"';
        state->spelling[generated++] = ')';
        stream[slot] = Lexeme{Span{start, Generated + generated}, site, site, 0, 0};
        state->spelling[generated++] = 0;
        return true;
    }
    // Consume _Pragma after macro substitution, including strings created by
    // #. Only inspect directive words, never the escaped diagnostic payload.
    MC_NOINLINE bool pragmaOperator(uint i, uint file, uint site, REF bool &keep) {
        if (i + 3 >= count || !is(stream[i + 1].text, "(") || !is(stream[i + 3].text, ")"))
            return fail(PPDirective, site);
        Span body = stream[i + 2].text;
        if (widePrefix(*bytes(body), job->version))
            body.begin += utf8Prefix(bytes(body), body.end - body.begin, job->version) ? 2 : 1;
        if (body.end - body.begin < 2 || *bytes(body) != '"' || bytes(body)[body.end - body.begin - 1] != '"')
            return fail(PPDirective, site);
        ++body.begin;
        --body.end;
        Span what = pragmaWord(body);
        if (is(what, "pack")) {
            keep = true;
            return packPragma(body, site, i);
        }
        if (is(what, "push_macro") || is(what, "pop_macro"))
            return macroPragma(body, true, is(what, "push_macro"), site);
        if (is(what, "message")) return true;
        if ((is(what, "GCC") || is(what, "clang")) && is(pragmaWord(body), "diagnostic")) return true;
        if (is(what, "once")) {
            while (body.begin < body.end && space(*bytes(body))) ++body.begin;
            if (body.begin == body.end) return once(file, site);
        }
        return fail(PPDirective, site);
    }
    MC_NOINLINE bool emit(uint end, uint first = 0, uint previous = None) {
        if (!count) return true;
        uint base = job->base, at = base + job->written, limit = base + job->capacity;
        for (uint i = first; i < count; ++i) {
            Lexeme t = stream[i];
            // Well-formed operators were already consumed by expand().
            if (is(t.text, "_Pragma")) return fail(PPDirective, t.site);
            uint length = t.text.end - t.text.begin;
            bool separate = previous != None && previous != t.text.begin;
            uint required = at + length + uint(separate) + 1;
            if (required > limit) {
                if (job->capacity == MaxSource) return fail(PPTooLarge, t.site);
                job->written = at - base;
                job->pending = PendingOutput{i, previous, count, end, required - base};
                job->status = Grow;
                return false;
            }
            at = writeToken(out, origins, location, at, bytes(t.text), length, t.site,
                            t.site == t.text.begin, separate);
            previous = t.text.end;
        }
        if (previous != None) {
            out[at] = '\n';
            origins[at++] = location[end];
        }
        job->written = at - base;
        return true;
    }

    MC_NOINLINE bool evaluate(uint site, Span range, REF ConstValue &result) {
        ConstantExpression expression = {&state->constants, true};
        for (uint i = range.begin; i < range.end; ++i) {
            Lexeme t = stream[i];
            Span text = t.text;
            uint length = text.end - text.begin;
            DEV const uchar *p = bytes(text);
            uint c = p[0];
            uint k = Number, type = LongType;
            U64 value = 0;
            if (digit(c) || c == '\'' || (widePrefix(c, job->version) && length > 1 && p[1] == '\'') ||
                (utf8Prefix(p, length, job->version) && p[2] == '\'')) {
                if (digit(c)) {
                    for (uint j = 1; j < length; ++j)
                        if (!word(p[j]) && !(j + 1 < length && digitSeparator(p[j], p[j + 1], job->version)))
                            return fail(PPExpression, t.site);
                }
                Token number = digit(c) ? lexWord(p, 0, Number, job->version, true)
                                        : lexCharacter(p, 0, length, job->plainChar, job->version);
                if (number.kind != Number) return fail(PPExpression, t.site);
                value = numberBits(number);
                if (unsignedInteger(number.numberType)) type = ULongType;
            } else if (!letter(c)) {
                k = length == 1 ? c : multiOperator(p, length);
            } else if (!name(text)) return fail(PPExpression, t.site);
            else if (job->version >= C23 && is(text, "true")) value = 1;
            // Other identifiers remaining after expansion have value zero.
            if (!expression.add(k, value, type)) return fail(expression.full ? PPLimit : PPExpression, t.site);
        }
        if (!expression.add(ConstantEnd, 0)) return fail(PPExpression, site);
        result = state->constants.values[0];
        return true;
    }

    bool active() const {
        return !state->conditionCount || state->conditions[state->conditionCount - 1].active;
    }
    bool elifDefined(Span key) const {
        return job->version >= C23 && (is(key, "elifdef") || is(key, "elifndef"));
    }
    bool conditional(Span key, uint i, uint end, uint floor, REF Line &line) {
        uint depth = state->conditionCount;
        bool start = is(key, "if") || is(key, "ifdef") || is(key, "ifndef");
        if (start) {
            if (depth == MaxConditions) return fail(PPLimit, key.begin);
            uint outer = active();
            state->conditions[depth] = Branch{outer, 0, 0, 0, key.begin};
            ++state->conditionCount;
        } else {
            if (depth == floor) return fail(PPBranch, key.begin);
            if (is(key, "endif") || is(key, "else")) {
                skip(i, end);
                if (i != end) return fail(PPDirective, i);
            }
            if (is(key, "endif")) { --state->conditionCount; return true; }
            if (state->conditions[depth - 1].sawElse) return fail(PPBranch, key.begin);
        }
        DEV Branch &b = state->conditions[state->conditionCount - 1];
        b.sawElse = is(key, "else");
        bool take = b.outer && !b.taken;
        if (take && !b.sawElse) {
            if (is(key, "ifdef") || is(key, "ifndef") || elifDefined(key)) {
                Span id = scan(i, end);
                skip(i, end);
                if (!name(id) || i != end) return fail(PPName, id.begin);
                take = definedMacro(id) != (is(key, "ifndef") || is(key, "elifndef"));
            } else {
                line = Line{Condition, i, key.begin};
                return true;
            }
        }
        b.active = take;
        b.taken |= take;
        return true;
    }

    Input newInput(uint id, uint floor, uint foundAt = 0) const {
        uint base = files[id].base;
        return Input{id, base, floor, base, 1, foundAt, 0, {}};
    }
    void visit(uint id) {
        uint bit = 1u << (id & 31);
        if (!(state->visited[id >> 5] & bit)) {
            state->visited[id >> 5] |= bit;
            state->included[state->includedCount++] = id;
        }
    }
    bool enterHeader(uint id, uint site, uint foundAt) {
        // A prefix that includes a root can have a root-specific visit
        // list, including a self-include. Resume the other jobs separately.
        if (id < job->rootLimit) job->prefixDepth = 0;
        visit(id);
        for (uint k = 0; k < state->onceCount; ++k)
            if (state->once[k] == id) return true;
        if (state->inputCount == MaxIncludes) return fail(PPIncludeDepth, site);
        if (job->guardCache) {
            Guard g = state->guards[id % GuardSlots];
            uint base = files[id].base;
            // Normalized slices are disjoint. Checking both ends also
            // handles collisions in the direct-mapped guard table.
            if (g.depth && g.name.begin >= base && g.name.end <= base + files[id].length &&
                g.depth <= MaxConditions - state->conditionCount &&
                g.steps <= MaxSteps - state->steps && definedMacro(g.name)) {
                state->steps += g.steps;
                ++work.guards;
                work.guardedSteps += g.steps;
                return true;
            }
        }
        if (state->inputs[state->inputCount - 1].control && !recordLine(LineControl{}, site)) return false;
        state->inputs[state->inputCount++] = newInput(id, state->conditionCount, foundAt);
        return true;
    }
    MC_NOINLINE bool includeHeader(uint site, uint parent, uint begin, uint length, bool angled,
                                    uint startAfter, bool probe = false, bool resource = false) {
        job->resource = resource;
        if (job->useCaches) {
            DEV const uchar *path = begin & Generated ? state->spelling + (begin & ~Generated) : s + begin;
            uint context = headerContext(files[parent].directory, angled, startAfter, probe, resource);
            uint entry = headers->slots[headerSlot(*headers, context, path, length)];
            if (entry) {
                ++work.headerHits;
                ResolvedHeader h = headers->entries[entry - 1];
                if (!probe && !resource) return enterHeader(h.file, site, h.foundAt);
                job->target = h.file;
                job->foundAt = h.foundAt;
                return true;
            }
        }
        job->status = probe ? Probe : Request;
        job->startAfter = startAfter;
        job->parent = parent;
        job->pathStart = begin;
        job->pathLength = length;
        job->angled = angled;
        job->site = site;
        job->diag = Diagnostic{OK, location[site]};
        return false;
    }
    bool literalHeader(uint i, uint end, uint parent, uint hash, uint startAfter) {
        uint open = i++, closing = s[open] == '"' ? '"' : '>';
        uint begin = i;
        while (i < end && s[i] != closing) ++i;
        if (i == end || i == begin) return fail(PPInclude, open);
        uint length = i - begin;
        ++i;
        skip(i, end);
        if (i != end) return fail(PPInclude, i);
        if (includeHeader(open, parent, begin, length, closing == '>', startAfter)) return true;
        if (job->rootLimit && job->status == Request && !state->conditionCount) {
            bool preamble = parent == job->preamble && state->inputCount == 2;
            bool root = parent == job->root && state->inputCount == 1;
            bool initial = !state->includedCount && !job->written;
            if ((preamble || root) && (initial || job->history)) {
                // Before the first header, preamble directives are identical
                // in all roots. After a copy, permit only normalized whitespace
                // from the saved parent cursor to the next literal include.
                uint base = files[parent].base;
                uint p = initial ? (preamble ? hash : base) : job->resumeAt;
                if (p >= base && p <= hash) {
                    while (p < hash && (space(s[p]) || s[p] == '\n')) ++p;
                    if (p == hash) job->status = FirstRequest;
                }
            }
        }
        return false;
    }
    // A shared directive can yield different paths in different roots.
    // Keep each computed spelling in this worker's scratch until resolution.
    MC_NOINLINE bool expandedHeader(uint site, Input input, uint first, uint end, bool next, bool probe,
                                     bool resource = false) {
        if (first >= end) return fail(PPInclude, site);
        bool angled = end - first > 2 && is(stream[first].text, "<") && is(stream[end - 1].text, ">");
        if (!angled && first + 1 != end) return fail(PPInclude, site);
        uint start = generated;
        for (uint j = first + uint(angled); j < end - uint(angled); ++j) {
            Lexeme t = stream[j];
            DEV const uchar *p = bytes(t.text);
            uint n = t.text.end - t.text.begin;
            if (!angled) {
                if (n < 3 || p[0] != '"' || p[n - 1] != '"') return fail(PPInclude, site);
                ++p;
                n -= 2;
            } else if (t.spaced && !put(' ', site)) return false;
            for (uint k = 0; k < n; ++k) {
                if (p[k] == (angled ? '>' : '"')) return fail(PPInclude, site);
                if (!put(p[k], site)) return false;
            }
        }
        if (angled && stream[end - 1].spaced && !put(' ', site)) return false;
        uint length = generated - start;
        return includeHeader(site, input.file, Generated + start, length, angled, next ? input.foundAt : 0, probe, resource);
    }

    // Consume one balanced pp-token clause. The expression stack is
    // idle until we know the exact token range of a limit argument.
    MC_NOINLINE bool embedClause(REF uint &at, REF Span &body, uint site) {
        if (at >= count || !is(stream[at++].text, "(")) return fail(PPEmbed, site);
        uint depth = 1;
        state->constants.ops[0] = ')';
        body.begin = at;
        while (at < count) {
            Lexeme t = stream[at++];
            if (t.text.end - t.text.begin != 1) continue;
            uint c = *bytes(t.text);
            if (c == '(' || c == '[' || c == '{') {
                if (depth == MaxOps) return fail(PPLimit, t.site);
                state->constants.ops[depth++] = c == '(' ? ')' : c == '[' ? ']' : '}';
            } else if (c == ')' || c == ']' || c == '}') {
                if (state->constants.ops[--depth] != c) return fail(PPEmbed, t.site);
                if (!depth) { body.end = at - 1; return true; }
            }
        }
        return fail(PPEmbed, site);
    }

    MC_NOINLINE bool embedParameters(uint site, Input input, REF uint &at, uint end, bool probe) {
        if (at >= count) return fail(PPEmbed, site);
        uint first = at, seen = 0;
        if (is(stream[at].text, "<")) {
            while (at < count && !is(stream[at].text, ">")) ++at;
            if (at == count || at == first + 1) return fail(PPEmbed, site);
        } else {
            Span t = stream[at].text;
            if (t.end - t.begin < 3 || *bytes(t) != '"' || bytes(t)[t.end - t.begin - 1] != '"')
                return fail(PPEmbed, site);
        }
        uint after = ++at;
        PendingEmbed item = {};
        item.limit = None;
        item.site = site;
        item.end = end;
        item.count = count;
        bool available = true;
        while (at < count && !(probe && is(stream[at].text, ")"))) {
            Lexeme t = stream[at++];
            Span key = t.text;
            if (!name(key)) return fail(PPEmbed, t.site);
            uint kind = is(key, "limit") || is(key, "__limit__") ? 1 :
                        is(key, "prefix") || is(key, "__prefix__") ? 2 :
                        is(key, "suffix") || is(key, "__suffix__") ? 4 :
                        is(key, "if_empty") || is(key, "__if_empty__") ? 8 : 0;
            if (at + 1 < count && is(stream[at].text, ":") && is(stream[at + 1].text, ":")) {
                at += 2;
                if (at >= count || !name(stream[at++].text)) return fail(PPEmbed, t.site);
                kind = 0;
            }
            if (!kind) {
                if (!probe) return fail(PPEmbed, t.site);
                available = false;
                if (at >= count || !is(stream[at].text, "(")) continue;
            }
            if (kind & seen) return fail(PPEmbed, t.site);
            seen |= kind;
            Span body = {};
            if (!embedClause(at, body, t.site)) return false;
            if (kind == 1) {
                ConstValue n;
                if (body.begin == body.end) return fail(PPEmbed, t.site);
                if (!evaluate(t.site, body, n)) return false;
                if (n.invalid || (!unsignedInteger(n.type) && (n.high >> 31))) return fail(PPEmbed, t.site);
                item.limit = n.high ? None : n.low;
            } else if (kind == 2) item.prefix = body;
            else if (kind == 4) item.suffix = body;
            else if (kind == 8) item.empty = body;
        }
        if (probe && (at >= count || !is(stream[at].text, ")"))) return fail(PPEmbed, site);
        job->embed = item;
        if (!available) {
            job->resource = 1;
            job->target = 0;
            return true;
        }
        return expandedHeader(site, input, first, after, false, probe, true);
    }

    // Reserve a whole directive before writing. For a long resource we
    // can grow straight to the four-byte upper bound, counting the exact
    // spelling only if that estimate crosses the translation-unit limit.
    uint embedTextBytes(Span range) const {
        uint n = 0;
        for (uint j = range.begin; j < range.end; ++j) {
            Span text = stream[j].text;
            n += 1 + text.end - text.begin;
            if (n > MaxSource) break;
        }
        return n;
    }
    void embedText(Span range) {
        for (uint j = range.begin; j < range.end; ++j) {
            Lexeme t = stream[j];
            DEV const uchar *p = bytes(t.text);
            for (uint k = 0; k < t.text.end - t.text.begin; ++k)
                write(p[k], t.site == t.text.begin ? t.site + k : t.site);
            write(' ', t.site);
        }
    }
    MC_NOINLINE bool emitEmbed() {
        PendingEmbed item = job->embed;
        uint id = job->target;
        uint n = files[id].size < item.limit ? files[id].size : item.limit;
        DEV const uchar *data = raw + files[id].base;
        if (id < job->rootLimit) job->prefixDepth = 0;
        visit(id);
        Span head = n ? item.prefix : item.empty;
        Span tail = n ? item.suffix : Span{};
        uint required = job->written + embedTextBytes(head) + embedTextBytes(tail);
        if (required + 4 * n > MaxSource) {
            for (uint j = 0; j < n && required <= MaxSource; ++j)
                required += 2 + uint(data[j] >= 10) + uint(data[j] >= 100);
        } else required += 4 * n;
        if (required > MaxSource) return fail(PPTooLarge, item.site);
        if (required > job->capacity) {
            job->pending = PendingOutput{0, None, item.count, item.end, required};
            job->status = Grow;
            return false;
        }
        embedText(head);
        for (uint j = 0; j < n; ++j) {
            uint v = data[j];
            if (v >= 100) write(uchar('0' + v / 100), item.site);
            if (v >= 10) write(uchar('0' + v / 10 % 10), item.site);
            write(uchar('0' + v % 10), item.site);
            write(j + 1 < n ? ',' : ' ', item.site);
        }
        embedText(tail);
        if (n || head.begin != head.end) {
            --job->written; // replace the last separator with the line terminator
            write('\n', item.end);
        }
        job->resource = 0;
        return true;
    }

    bool probeValue(uint written) {
        // A successful filesystem check is a Make prerequisite, even
        // when this root never opens the file. Built-ins have no path.
        if (job->target >= MaxFiles && job->target < MaxInputs) visit(job->target);
        DEV Lexeme &t = stream[written];
        uint start = Generated + generated;
        uint value = job->target ? 1 : 0;
        if (value && job->resource && (!job->foundAt || !job->embed.limit)) value = 2;
        job->resource = 0;
        if (!put(uchar('0' + value), t.site) || !put(0, t.site)) return false;
        t.text = Span{start, start + 1};
        return true;
    }

    // All argument prescans are complete. The prefix contains the answered
    // probes and the suffix keeps its original spelling and token indices.
    MC_NOINLINE bool conditionValue(uint site, Input input, bool resume = false) {
        if (hasProbes || resume) {
            uint read = 0, written = 0;
            if (resume) {
                PendingProbe q = job->probe;
                read = q.read;
                written = q.written;
                count = q.count;
                generated = q.generated;
                if (!probeValue(written++)) return false;
            }
            while (read < count) {
                Lexeme t = stream[read++];
                stream[written] = t;
                bool next = is(t.text, "__has_include_next");
                if (job->version >= C23 && is(t.text, "__has_c_attribute")) {
                    if (read == count || !is(stream[read++].text, "(") ||
                        read == count || !name(stream[read].text)) return fail(PPExpression, t.site);
                    Span attr = stream[read++].text;
                    uint flag = standardAttribute(bytes(attr), attr.end - attr.begin);
                    if (read < count && is(stream[read].text, ":")) {
                        ++read;
                        if (read == count || !is(stream[read++].text, ":") ||
                            read == count || !name(stream[read++].text)) return fail(PPExpression, t.site);
                        flag = 0; // No vendor namespaces in the standard attribute parser.
                    }
                    if (read == count || !is(stream[read++].text, ")")) return fail(PPExpression, t.site);
                    if (!expandPredefined(stream[written], flag ? CVersion : TargetZero)) return false;
                } else if (job->version >= C23 && is(t.text, "__has_embed")) {
                    if (read == count || !is(stream[read++].text, "(")) return fail(PPEmbed, t.site);
                    if (!embedParameters(t.site, input, read, 0, true)) {
                        job->probe = PendingProbe{site, read + 1, written, count, generated};
                        return false;
                    }
                    ++read;
                    if (!probeValue(written)) return false;
                } else if (next || is(t.text, "__has_include")) {
                    if (read == count || !is(stream[read++].text, "(")) return fail(PPInclude, t.site);
                    uint first = read;
                    if (read < count && is(stream[read].text, "<")) {
                        while (read < count && !is(stream[read].text, ">")) ++read;
                    }
                    if (read < count) ++read;
                    if (read == count || !is(stream[read].text, ")")) return fail(PPInclude, t.site);
                    if (!expandedHeader(t.site, input, first, read, next, true)) {
                        job->probe = PendingProbe{site, read + 1, written, count, generated};
                        return false;
                    }
                    ++read;
                    if (!probeValue(written)) return false;
                }
                ++written;
            }
            count = written;
        }
        ConstValue value;
        if (!evaluate(site, Span{0, count}, value)) return false;
        bool take = value.truth();
        DEV Branch &b = state->conditions[state->conditionCount - 1];
        b.active = take;
        b.taken |= take;
        return true;
    }
    // Recognize only a literal, whole-file #ifndef or #if !defined.
    // A second top-level directive or an alternative outer branch
    // invalidates the candidate. An empty name is still undecided.
    MC_NOINLINE void trackGuard(Span key, uint i, uint end, uint floor) {
        DEV Guard &g = state->inputs[state->inputCount - 1].guard;
        if (g.name.end == None) return;
        uint level = state->conditionCount - floor;
        if (!level) {
            bool first = !g.name.end;
            g.name.end = None;
            if (!first) return;
            bool paren = false;
            if (is(key, "if")) {
                if (!is(scan(i, end), "!") || !is(scan(i, end), "defined")) return;
                skip(i, end);
                paren = i < end && s[i] == '(';
                if (paren) ++i;
            } else if (!is(key, "ifndef")) return;
            Span id = scan(i, end);
            if (!name(id) || (paren && !is(scan(i, end), ")"))) return;
            skip(i, end);
            if (i != end) return;
            g.name = id;
            g.depth = 1;
        } else if (level == 1 && (is(key, "else") || is(key, "elif") || elifDefined(key))) g.name.end = None;
        else if (level >= g.depth && (is(key, "if") || is(key, "ifdef") || is(key, "ifndef")))
            g.depth = level + 1;
    }

    MC_NOINLINE bool directive(uint hash, uint end, Input input, REF Line &line) {
        line.kind = Consumed;
        uint i = hash + 1;
        Span key = scan(i, end);
        if (job->guardCache && input.guard.name.end != None) trackGuard(key, i, end, input.floor);
        if (key.begin == key.end) return true;
        if (is(key, "if") || is(key, "ifdef") || is(key, "ifndef") ||
            is(key, "elif") || elifDefined(key) || is(key, "else") || is(key, "endif"))
            return conditional(key, i, end, input.floor, line);
        if (!active()) return true;
        if (is(key, "define") || is(key, "undef")) return define(i, end, is(key, "undef"));
        if (job->version >= C23 && is(key, "embed")) {
            line = Line{Embed, i, hash};
            return true;
        }
        bool next = is(key, "include_next");
        if (next || is(key, "include")) {
            skip(i, end);
            if (i == end) return fail(PPInclude, i);
            if (s[i] == '"' || s[i] == '<')
                return literalHeader(i, end, input.file, hash, next ? input.foundAt : 0);
            line = Line{next ? IncludeNext : Include, i, i};
            return true;
        }
        if (is(key, "line")) {
            line = Line{SetLine, i, hash};
            return true;
        }
        if (is(key, "error")) return fail(PPError, hash);
        if (is(key, "pragma")) {
            Span what = scan(i, end);
            skip(i, end);
            if (is(what, "push_macro") || is(what, "pop_macro"))
                return macroPragma(Span{i, end}, false, is(what, "push_macro"), hash);
            if (is(what, "pack")) {
                count = 1;
                generated = 0;
                return packPragma(Span{i, end}, hash, 0) && emit(end);
            }
            // Informational only. This compiler has no warning stream.
            if (is(what, "message")) return true;
            if ((is(what, "GCC") || is(what, "clang")) && is(scan(i, end), "diagnostic")) return true;
            if (is(what, "once") && i == end) return once(input.file, hash);
        }
        return fail(PPDirective, hash);
    }

    void run() {
        if (job->status == Start) {
            job->resource = 0;
            job->prefixDepth = job->history = job->prefixBytes = 0;
            state->conditionCount = state->onceCount = state->macroCount = state->steps = 0;
            state->savedCount = state->counter = 0;
            state->packDepth = state->packLimit = 0;
            state->includedCount = 0;
            if (job->guardCache)
                for (uint j = 0; j < GuardSlots; ++j) state->guards[j] = Guard{};
            for (uint j = 0; j < (MaxInputs + 31) / 32; ++j) state->visited[j] = 0;
            state->visited[job->root >> 5] = 1u << (job->root & 31);
            state->cachedCount = state->freeMacro = 0;
            for (uint j = 0; j < MacroBuckets; ++j) state->macroHeads[j] = 0;
            state->controlCount = 0;
            state->nameBytes = 1; // offset zero denotes the physical name
            state->lineNames[0] = 0;
            state->inputCount = 1;
            state->inputs[0] = newInput(job->root, 0);
            if (job->preamble != None)
                state->inputs[state->inputCount++] = newInput(job->preamble, 0);
        } else if (job->resource && (job->status == Request || job->status == Grow)) {
            if (!emitEmbed()) return;
        } else if (job->status == Request) {
            // The parent already advanced past the directive. Resuming
            // never expands its arguments twice or charges extra steps.
            if (!enterHeader(job->target, job->site, job->foundAt)) return;
        } else if (job->status == Probe) {
            if (!conditionValue(job->probe.site, state->inputs[state->inputCount - 1], true)) return;
        } else if (job->status == PrefixReady || job->status == CopyPrefix) {
            job->resumeAt = state->inputs[state->inputCount - 1].at;
            job->prefixDepth = 0;
        } else if (job->status == Grow) {
            // The input cursor and macro state already point past this
            // line. Its token and spelling stores are still live.
            PendingOutput saved = job->pending;
            count = saved.count;
            if (!emit(saved.end, saved.index, saved.previous)) return;
        } else return;
        while (state->inputCount) {
            DEV Input &input = state->inputs[state->inputCount - 1];
            Source file = files[input.file];
            if (file.diag.error) { job->diag = file.diag; job->status = Failed; return; }
            uint stop = file.base + file.length;
            if (input.at == stop) {
                if (state->conditionCount != input.floor) {
                    fail(PPUnclosedIf, state->conditions[state->conditionCount - 1].site);
                    return;
                }
                if (job->guardCache && input.guard.depth && input.guard.name.end != None)
                    state->guards[input.file % GuardSlots] = input.guard;
                --state->inputCount;
                if (state->inputCount) {
                    uint parent = state->inputs[state->inputCount - 1].control;
                    if ((input.control || parent) && !recordLine(currentLine(parent), stop)) return;
                }
                if (job->prefixDepth && state->inputCount == job->prefixDepth) {
                    job->status = PrefixReady;
                    return;
                }
                continue;
            }
            uint i = input.at, end = i;
            if (!tick(i)) return;
            ++input.guard.steps;
            uint at = i, header = file.chunkCount ? words[at] : 0;
            if (header) {
                end += LineWord::low(header);
                if (!LineWord::count(header)) i += LineWord::high(header);
            } else {
                while (end < stop && s[end] != '\n') ++end;
                skip(i, end);
            }
            input.at = end + uint(end < stop);
            Line line = {Ordinary, i, i};
            if (i < end && s[i] == '#') {
                if (!directive(i, end, input, line)) return;
                if (line.kind == Consumed) continue;
            } else {
                if (i == end || !active()) continue;
                if (state->conditionCount == input.floor) input.guard.name.end = None;
            }
            // A single expansion path keeps the Metal backend from
            // duplicating the prescan and replacement loops in #if.
            count = generated = hideCount = 0;
            rawTop = job->streamCapacity / 4;
            hasProbes = false;
            uint before = state->steps;
            uint first = 0;
            if (LineWord::count(header)) {
                first = cachedTokens(at, header);
                if (first == None) continue;
            } else if (!tokens(line.begin, end, line.kind == Condition)) return;
            // An angle-delimited literal is a single resource name, even
            // if one component happens to be a live macro.
            if (line.kind == Embed && count && is(stream[0].text, "<")) {
                while (first < count && !is(stream[first].text, ">")) ++first;
                if (first < count) ++first;
            }
            if (first < count && !expand(line.kind == Ordinary ? stop : 0, end, line.kind == Condition, first)) return;
            if (line.kind == Condition) {
                // Only the outer !defined expression is evaluated on
                // the skipped path. Its two tokens do not expand macros.
                if (state->conditionCount == input.floor + 1)
                    input.guard.steps += state->steps - before;
                if (!conditionValue(line.site, input)) return;
            } else if (line.kind == SetLine) {
                if (!setLine(input, end, line.site)) return;
            } else if (line.kind == Embed) {
                uint at = 0;
                if (!embedParameters(line.site, input, at, end, false) || !emitEmbed()) return;
            } else if (line.kind == Include || line.kind == IncludeNext) {
                if (!expandedHeader(line.site, input, 0, count, line.kind == IncludeNext, false)) return;
            } else if (!emit(end)) return;
        }
        // The lexer reads one sentinel and diagnostics can point at EOF.
        // Both arrays reserve an extra element outside the output budget.
        uint end = job->base + job->written;
        out[end] = 0;
        origins[end] = job->written ? origins[end - 1] : files[job->root].base + files[job->root].size;
        job->diag = Diagnostic{};
        job->status = Done;
    }
};
} // namespace pp
} // namespace mc
