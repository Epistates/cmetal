#pragma once
#include "core.h"

namespace mc {
namespace pp {
struct Source {
    uint base, size, length;
    Diagnostic diag;
    uint firstChunk, chunkCount, directory, version;
};
struct Span { uint begin, end; };

inline bool space(uint c) { return c == ' ' || c == '\t' || c == '\v' || c == '\f'; }
inline bool newline(uint c) { return c == '\n' || c == '\r'; }

// Translation phases 2 and 3. Each file has a private slice of the same
// length as its raw input, so both compactions can run in place.
inline void normalize(DEV Source &file, DEV const uchar *raw, DEV uchar *s, DEV uint *location) {
    uint base = file.base, end = base + file.size, n = base;
    file.diag = Diagnostic{};
    for (uint i = base; i < end; ++i) {
        if (raw[i] == '\\' && newline(raw[i + 1])) {
            ++i;
            if (raw[i] == '\r' && raw[i + 1] == '\n') ++i;
            continue;
        }
        location[n] = i;
        s[n++] = newline(raw[i]) ? '\n' : raw[i];
        if (raw[i] == '\r' && raw[i + 1] == '\n') ++i;
    }
    s[n] = 0;
    uint out = base, quote = 0;
    for (uint i = base; i < n; ++i) {
        uint c = s[i];
        // C23 pp-numbers may contain apostrophes. Skip complete words
        // too, so the 8 in u8'c' never starts a number.
        if (!quote && file.version >= C23 && word(c)) {
            uint start = i, stop = i + 1;
            if (digit(c)) {
                while (stop < n && (numberPart(s[stop], exponentLetter(s[stop - 1])) ||
                       digitSeparator(s[stop], s[stop + 1], file.version))) ++stop;
            } else while (stop < n && word(s[stop])) ++stop;
            for (uint j = start; j < stop; ++j) {
                location[out] = location[j];
                s[out++] = s[j];
            }
            i = stop - 1;
            continue;
        }
        if (!quote && c == '/' && (s[i + 1] == '/' || s[i + 1] == '*')) {
            bool block = s[i + 1] == '*';
            location[out] = location[i];
            s[out++] = ' ';
            ++i;
            if (block) {
                ++i;
                while (i < n && !(s[i] == '*' && s[i + 1] == '/')) ++i;
                if (i == n) { file.diag = Diagnostic{UnclosedComment, end}; break; }
                ++i;
            } else {
                while (i + 1 < n && s[i + 1] != '\n') ++i;
            }
            continue;
        }
        location[out] = location[i];
        s[out++] = uchar(c);
        if (quote && c == '\\' && i + 1 < n) {
            ++i;
            location[out] = location[i];
            s[out++] = s[i];
        } else if (quote == c || c == '\n') quote = 0;
        else if (!quote && (c == '\'' || c == '"')) quote = c;
    }
    s[out] = 0;
    location[out] = end;
    file.length = out - base;
}

// Compose phase 2 and phase 3 into a streaming transducer. Delete splices
// using raw neighbors. Delay '/' by one surviving byte so a comment can
// start across an arbitrary number of fully deleted chunks.
enum : uint {
    NormPlain, NormSlash, NormLine, NormBlock, NormStar,
    NormSingle, NormSingleEscape, NormDouble, NormDoubleEscape,
    NormWord, NormNumber, NormExponent, NormApostrophe, NormStates
};
static_assert(NormStates <= 16, "normalization exit state uses four bits");
enum : uint {
    NormSize = 512, NormThreshold = 1024,
    EmitCurrent = 1, EmitSlash = 2, EmitSpace = 4, Deleted = 256
};

struct NormalChunk {
    uint base, begin, end, last, version;
    uint state, dest, pending;
    uint transitions[NormStates];
    uint file;
};

inline uint normalChunksFor(uint size) {
    return size < NormThreshold ? 0 : (size + NormSize - 1) / NormSize;
}

inline uint normalByte(DEV const uchar *raw, uint base, uint i) {
    uint c = raw[i];
    if (c == '\\' && newline(raw[i + 1])) return Deleted;
    if (!newline(c)) return c;
    uint prev = i == base ? 0 : raw[i - 1];
    if (prev == '\\' || (prev == '\r' && c == '\n')) return Deleted;
    return '\n';
}

inline uint normalStep(REF uint &state, uint c, uint version) {
    uint prior = 0;
    switch (state) {
        case NormSlash:
            if (c == '/' || c == '*') {
                state = c == '/' ? NormLine : NormBlock;
                return EmitSpace;
            }
            prior = EmitSlash;
            state = NormPlain;
            break;
        case NormLine:
            if (c != '\n') return 0;
            state = NormPlain;
            return EmitCurrent;
        case NormStar:
            if (c == '/') { state = NormPlain; return 0; }
            // fall through
        case NormBlock:
            state = c == '*' ? NormStar : NormBlock;
            return 0;
        case NormWord:
            if (word(c)) return EmitCurrent;
            state = NormPlain;
            break;
        case NormNumber: case NormExponent:
            if (numberPart(c, state == NormExponent)) {
                state = exponentLetter(c) ? NormExponent : NormNumber;
                return EmitCurrent;
            }
            // The following byte can be several spliced chunks away.
            if (c == '\'') { state = NormApostrophe; return EmitCurrent; }
            state = NormPlain;
            break;
        case NormSingleEscape: state = NormSingle; return EmitCurrent;
        case NormDoubleEscape: state = NormDouble; return EmitCurrent;
        case NormApostrophe:
            if (word(c)) {
                state = exponentLetter(c) ? NormExponent : NormNumber;
                return EmitCurrent;
            }
            state = NormSingle;
            // fall through
        case NormSingle: case NormDouble:
            if (c == '\\') state = state == NormSingle ? NormSingleEscape : NormDoubleEscape;
            else if (c == '\n' || c == (state == NormSingle ? '\'' : '"')) state = NormPlain;
            return EmitCurrent;
    }
    if (version >= C23 && word(c)) state = digit(c) ? NormNumber : NormWord;
    if (c == '/') { state = NormSlash; return prior; }
    if (c == '\'') state = NormSingle;
    if (c == '"') state = NormDouble;
    return prior | EmitCurrent;
}

inline void summarizeNormal(DEV NormalChunk &b, DEV const uchar *raw, uint entry) {
    if (entry >= NormWord && b.version < C23) return;
    uint state = entry, count = 0, last = None;
    for (uint i = b.begin; i < b.end; ++i) {
        uint c = normalByte(raw, b.base, i);
        if (c == Deleted) continue;
        uint action = normalStep(state, c, b.version);
        count += (action & EmitCurrent) + uint(action > EmitCurrent);
        last = i;
    }
    if (entry == NormPlain) b.last = last;
    b.transitions[entry] = (count << 4) | state;
}

inline void prefixNormal(DEV Source &file, DEV NormalChunk *chunks, DEV uchar *s, DEV uint *location) {
    uint out = file.base, state = NormPlain, pending = None;
    for (uint j = 0; j < file.chunkCount; ++j) {
        DEV NormalChunk &b = chunks[file.firstChunk + j];
        b.state = state;
        b.dest = out;
        b.pending = pending;
        uint transition = b.transitions[state];
        state = transition & 15;
        out += transition >> 4;
        if (b.last != None) pending = b.last;
    }
    uint end = file.base + file.size;
    file.diag = Diagnostic{};
    if (state == NormBlock || state == NormStar) file.diag = Diagnostic{UnclosedComment, end};
    if (state == NormSlash) {
        location[out] = pending;
        s[out++] = '/';
    }
    location[out] = end;
    s[out] = 0;
    file.length = out - file.base;
}

inline void emitNormal(DEV const NormalChunk &b, DEV const uchar *raw, DEV uchar *s, DEV uint *location) {
    uint state = b.state, out = b.dest, pending = b.pending;
    for (uint i = b.begin; i < b.end; ++i) {
        uint c = normalByte(raw, b.base, i);
        if (c == Deleted) continue;
        uint action = normalStep(state, c, b.version);
        if (action & (EmitSlash | EmitSpace)) {
            location[out] = pending;
            s[out++] = (action & EmitSpace) ? ' ' : '/';
        }
        if (action & EmitCurrent) {
            location[out] = i;
            s[out++] = uchar(c);
        }
        pending = i;
    }
}
} // namespace pp
} // namespace mc
