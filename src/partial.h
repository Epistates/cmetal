#pragma once
#include "library.h"

// Relocatable linking for the arm64 MH_OBJECT files produced by macho.h.
// The caller owns the compiler's original object boundaries. Arbitrary
// input binaries stay on the native linker path.
namespace mc {
namespace partial {

using library::Member;
using library::Name;
using library::Order;

enum : uint {
    Width = 64, FirstSection = 26, SectionWords = 20, MaxSections = 255,
    Invalid = 1, TooLarge, SectionConflict, Duplicate
};
struct Plan {
    uint members, names, fragments, capacity;
    uint sections, locals, exports, imports, relocations;
    uint symbols, strings, stringBytes, size, error, first, second;
};
// Indices of the first fragment, local symbol and string for this object.
struct Object {
    uint first, local, strings, locals;
};
struct Fragment {
    uint section, start, reloc, padding;
};
// Only the first lane in each equal-name run has a nonzero count.
struct Binding {
    uint winner, count, flags, index;
};

inline uint start(Member m) { return m.offset + library::Header + m.nameBytes; }
inline DEV const uint *object(DEV const uchar *payload, Member m) {
    return reinterpret_cast<DEV const uint *>(payload + start(m));
}
inline uint sectionIndex(uint ordinal) { return FirstSection + (ordinal - 1) * SectionWords; }
inline DEV const uint *symbol(DEV const uchar *payload, Member m, uint id) {
    return reinterpret_cast<DEV const uint *>(payload + m.symbols) + 4 * (id - m.first);
}
inline bool zeroFill(uint flags) { return flags == 1 || flags == 0x12; }

// Strong definitions take precedence over weak definitions. A reference
// is optional only if every unresolved occurrence is a weak reference.
// The stable merge leaves equal-strength choices in command-line order.
inline uint strength(uint flags) {
    if ((flags & 15) == 15) return flags & 0x00800000u ? 2 : 3;
    return flags & 0x00400000u ? 0 : 1;
}
inline void resolve(DEV const library::Plan *sort, DEV const Member *members,
                    DEV const uchar *data, DEV const Name *names, DEV const Order *order,
                    DEV Binding *bindings, uint i) {
    if (sort->error) return;
    uint key = order[i].index;
    if (i && !library::compare(data, names[key], names[order[i - 1].index])) {
        bindings[i].count = 0;
        return;
    }
    uint winner = key, conflict = None, used = 0;
    uint flags = symbol(data, members[names[key].member], key)[1];
    uint j = i;
    for (; j < sort->names; ++j) {
        uint id = order[j].index;
        if (j != i && library::compare(data, names[key], names[id])) break;
        uint current = symbol(data, members[names[id].member], id)[1];
        used |= current & 0x00200000u;
        if (strength(current) > strength(flags)) {
            flags = current;
            winner = id;
        } else if (id != winner && strength(current) == 3 && strength(flags) == 3 && conflict == None)
            conflict = id;
    }
    bindings[i] = Binding{winner, j - i, flags | used, conflict};
}

// A section's 16-byte segment name and 16-byte section name form its key.
// The output section table itself holds the running sizes and alignment.
inline uint group(DEV uint *out, DEV const uint *src, REF Plan &p) {
    for (uint n = 1; n <= p.sections; ++n) {
        DEV const uint *s = out + sectionIndex(n);
        uint j = 0;
        while (j < 8 && src[j] == s[j]) ++j;
        if (j != 8) continue;
        if (src[16] != s[16]) p.error = SectionConflict;
        return n;
    }
    if (p.sections == MaxSections) { p.error = TooLarge; return 0; }
    uint n = ++p.sections;
    DEV uint *s = out + sectionIndex(n);
    for (uint j = 0; j < 8; ++j) s[j] = src[j];
    s[16] = src[16];
    return n;
}

// File-backed groups precede zero fill in the segment. Retain input
// order inside each group. An individual contribution only needs its
// own alignment even if a later object raises the section alignment.
inline void collect(REF Plan &p, DEV const Member *members, DEV const uchar *data,
                    DEV Object *objects, DEV Fragment *fragments, DEV uint *out, bool zeros) {
    uint first = 0;
    for (uint j = 0; j < p.members; ++j) {
        Member m = members[j];
        DEV const uint *obj = object(data, m);
        uint count = obj[24];
        if (!zeros) {
            DEV const uint *sym = obj + FirstSection + count * SectionWords + 6;
            if (sym[0] != 2 || count > p.fragments - first || sym[3] < m.count) {
                p.error = Invalid;
                return;
            }
            uint locals = sym[3] - m.count;
            objects[j] = Object{first, p.locals, p.stringBytes, locals};
            p.locals += locals;
            p.stringBytes += sym[5];
            // A weak definition needs a separately coalescible atom
            // even if another input had no attributes. All compiler
            // objects refer to functions and storage through symbols.
            out[6] |= obj[6] & 0x2000u; // MH_SUBSECTIONS_VIA_SYMBOLS
        }
        for (uint i = 0; i < count; ++i) {
            DEV const uint *src = obj + FirstSection + i * SectionWords;
            if (zeroFill(src[16]) != zeros) continue;
            uint n = group(out, src, p);
            if (p.error) return;
            DEV uint *s = out + sectionIndex(n);
            uint pos = alignTo(s[10], 1u << src[13]);
            if (pos > 0x7fffffffu || src[10] > 0x7fffffffu - pos) { p.error = TooLarge; return; }
            fragments[first + i] = Fragment{n, pos, s[15], pos - s[10]};
            s[10] = pos + src[10];
            if (src[13] > s[13]) s[13] = src[13];
            s[15] += src[15];
            p.relocations += src[15];
        }
        first += count;
    }
    if (first != p.fragments) p.error = Invalid;
}

inline uint headerSize(uint count) {
    return alignTo(4 * (FirstSection + SectionWords * count + 6 + 6 + 20), 16);
}
inline void layout(REF Plan &p, DEV const Member *members, DEV const uchar *data,
                   DEV Binding *bindings, DEV Object *objects, DEV Fragment *fragments, DEV uint *out) {
    uint bound = headerSize(p.fragments < MaxSections ? p.fragments : MaxSections);
    if (bound > p.capacity) { p.error = Invalid; return; }
    for (uint i = 0; i < bound / 4; ++i) out[i] = 0;
    collect(p, members, data, objects, fragments, out, false);
    if (p.error) return;
    collect(p, members, data, objects, fragments, out, true);
    if (p.error) return;
    for (uint i = 0; i < p.names; ++i) {
        DEV Binding &b = bindings[i];
        if (!b.count) continue;
        if (b.index != None) {
            p.first = b.winner;
            p.second = b.index;
            p.error = Duplicate;
            return;
        }
        b.index = (b.flags & 15) == 15 ? p.exports++ : p.imports++;
    }
    uint symbols = p.locals + p.exports + p.imports;
    if (symbols > (1u << 24)) { p.error = TooLarge; return; }

    uint alignment = 16;
    for (uint i = 1; i <= p.sections; ++i) {
        uint boundary = 1u << out[sectionIndex(i) + 13];
        if (boundary > alignment) alignment = boundary;
    }
    uint header = alignTo(headerSize(p.sections), alignment), pos = 0, fileBytes = 0;
    if (header > p.capacity) { p.error = TooLarge; return; }
    for (uint i = bound / 4; i < header / 4; ++i) out[i] = 0;
    DEV uchar *bytes = reinterpret_cast<DEV uchar *>(out);
    for (uint i = 1; i <= p.sections; ++i) {
        DEV uint *s = out + sectionIndex(i);
        uint addr = alignTo(pos, 1u << s[13]);
        if (addr > 0x7fffffffu || s[10] > 0x7fffffffu - addr) { p.error = TooLarge; return; }
        pos = addr + s[10];
        s[8] = addr;
        if (!zeroFill(s[16])) {
            if (pos > p.capacity - header) { p.error = Invalid; return; }
            s[12] = header + addr;
            for (uint k = fileBytes; k < addr; ++k) bytes[header + k] = 0;
            fileBytes = pos;
        }
    }
    uint rel = header + alignTo(fileBytes, 8);
    for (uint k = header + fileBytes; k < rel; ++k) bytes[k] = 0;
    for (uint i = 1; i <= p.sections; ++i) {
        DEV uint *s = out + sectionIndex(i);
        if (s[15]) s[14] = rel;
        rel += 8 * s[15];
    }
    p.symbols = rel;
    p.strings = rel + 16 * symbols;
    p.size = p.strings + p.stringBytes;
    if (p.size > p.capacity) { p.error = Invalid; return; }

    out[0] = 0xfeedfacfu;
    out[1] = 0x0100000cu;
    out[3] = 1;
    out[4] = 4;
    out[5] = 200 + 80 * p.sections;
    DEV uint *seg = out + 8;
    seg[0] = 0x19;
    seg[1] = 72 + p.sections * 80;
    seg[8] = pos;
    seg[10] = header;
    seg[12] = fileBytes;
    seg[14] = seg[15] = 7;
    seg[16] = p.sections;
    DEV uint *version = out + FirstSection + p.sections * SectionWords;
    DEV const uint *base = object(data, members[0]);
    for (uint k = 0; k < 6; ++k) {
        version[k] = base[FirstSection + base[24] * SectionWords + k];
    }
    DEV uint *sym = version + 6;
    sym[0] = 2; sym[1] = 24;
    sym[2] = p.symbols; sym[3] = symbols;
    sym[4] = p.strings; sym[5] = p.stringBytes;
    DEV uint *dyn = sym + 6;
    dyn[0] = 0xb; dyn[1] = 80;
    dyn[3] = dyn[4] = p.locals;
    dyn[5] = p.exports;
    dyn[6] = p.locals + p.exports;
    dyn[7] = p.imports;
}

// Rebase a section-relative offset into its contribution in the merged
// section. The original section address is already in n_value.
inline uint rebase(DEV const uint *obj, uint ordinal, Fragment f, DEV const uint *out, uint value) {
    return value - obj[sectionIndex(ordinal) + 8] + out[sectionIndex(f.section) + 8] + f.start;
}
inline void emitSymbol(DEV const uint *obj, Object origin, DEV const Fragment *fragments,
                       DEV const uint *src, uint flags, DEV uint *out, uint offset) {
    DEV uint *dst = out + offset / 4;
    dst[0] = origin.strings + src[0];
    uint ordinal = (flags >> 8) & 255;
    if (ordinal) {
        Fragment f = fragments[origin.first + ordinal - 1];
        flags = (flags & ~0xff00u) | (f.section << 8);
        dst[2] = rebase(obj, ordinal, f, out, src[2]);
    } else dst[2] = 0;
    dst[1] = flags;
    dst[3] = 0;
}

// Reuse the inactive merge buffer for the external symbol index map.
inline void emitBinding(DEV const Plan *p, DEV const Member *members, DEV const uchar *data,
                        DEV const Object *objects, DEV const Fragment *fragments,
                        DEV const Binding *bindings, DEV const Name *names, DEV const Order *order,
                        DEV Order *map, DEV uint *out, uint i) {
    if (p->error || !bindings[i].count) return;
    Binding b = bindings[i];
    uint number = p->locals + b.index + ((b.flags & 15) == 15 ? 0 : p->exports);
    for (uint j = i; j < i + b.count; ++j) map[order[j].index].index = number;
    uint id = names[b.winner].member;
    Member m = members[id];
    emitSymbol(object(data, m), objects[id], fragments, symbol(data, m, b.winner), b.flags,
               out, p->symbols + 16 * number);
}

// Keep each complete input string table. This also keeps duplicate
// private names distinct without hashing or spelling them on the host.
inline void copy(DEV const Plan *p, DEV const Member *members, DEV const uchar *data,
                 DEV const Object *objects, DEV const Fragment *fragments, DEV uint *out, uint i) {
    if (p->error) return;
    uint id = i / Width, lane = i % Width;
    Member m = members[id];
    Object origin = objects[id];
    DEV const uint *obj = object(data, m);
    DEV const uchar *bytes = data + start(m);
    DEV uchar *dest = reinterpret_cast<DEV uchar *>(out);
    for (uint j = 0; j < obj[24]; ++j) {
        DEV const uint *src = obj + FirstSection + j * SectionWords;
        if (zeroFill(src[16])) continue;
        Fragment f = fragments[origin.first + j];
        uint dst = out[sectionIndex(f.section) + 12] + f.start;
        for (uint k = lane; k < f.padding; k += Width) dest[dst - f.padding + k] = 0;
        for (uint k = lane; k < src[10]; k += Width)
            dest[dst + k] = bytes[src[12] + k];
    }
    DEV const uint *sym = obj + FirstSection + obj[24] * SectionWords + 6;
    for (uint j = lane; j < origin.locals; j += Width) {
        DEV const uint *src = obj + sym[2] / 4 + j * 4;
        emitSymbol(obj, origin, fragments, src, src[1], out, p->symbols + 16 * (origin.local + j));
    }
    for (uint j = lane; j < sym[5]; j += Width)
        dest[p->strings + origin.strings + j] = data[m.strings + j];
}

// DWARF fields can be at unaligned byte offsets. Address values in
// these objects are zero-extended from 32 bits, even in DW_FORM_addr.
inline void write32(DEV uchar *where, uint x) {
    for (uint j = 0; j < 4; ++j) where[j] = uchar(x >> (8 * j));
}
inline uint read32(DEV const uchar *where) {
    return where[0] | (uint(where[1]) << 8) | (uint(where[2]) << 16) | (uint(where[3]) << 24);
}

// dwarf::writeUnit emits these four sections consecutively. A merged
// compilation unit needs new abbrev, statement-list and range-list
// offsets. DW_FORM_ref4 remains relative to its own unit.
inline void debugOffsets(DEV uchar *info, DEV const Fragment *abbrev) {
    write32(info + 6, abbrev[0].start);
    uint at = 11 + 1 + sizeof("cmetal") + 2;
    for (uint name = 0; name < 2; ++name) while (info[at++]) {}
    write32(info + at, abbrev[2].start);
    write32(info + at + 12, abbrev[3].start);
}

inline void relocate(DEV const Plan *p, DEV const Member *members, DEV const uchar *data,
                     DEV const Object *objects, DEV const Fragment *fragments,
                     DEV const Order *map, DEV uint *out, uint i) {
    if (p->error) return;
    uint id = i / Width, lane = i % Width;
    Member m = members[id];
    Object origin = objects[id];
    DEV const uint *obj = object(data, m);
    DEV uchar *dest = reinterpret_cast<DEV uchar *>(out);
    for (uint j = 0; j < obj[24]; ++j) {
        DEV const uint *src = obj + FirstSection + j * SectionWords;
        if (zeroFill(src[16])) continue;
        Fragment f = fragments[origin.first + j];
        DEV const uint *s = out + sectionIndex(f.section);
        DEV uchar *block = dest + s[12] + f.start;
        if (!lane && src[16] == 0x02000000u && j + 3 < obj[24] &&
            src[3 * SectionWords + 16] == 0x02000000u) {
            Fragment info = fragments[origin.first + j + 1];
            debugOffsets(dest + out[sectionIndex(info.section) + 12] + info.start,
                         fragments + origin.first + j);
        }
        // Reverse the order of contributions, but retain the original
        // descending relocation order within each contribution.
        uint first = s[15] - f.reloc - src[15];
        for (uint k = lane; k < src[15]; k += Width) {
            DEV const uint *r = obj + src[14] / 4 + 2 * k;
            DEV uint *dst = out + s[14] / 4 + 2 * (first + k);
            uint target = r[1] & 0x00ffffffu;
            if (r[1] & 0x08000000u) {
                target = target < origin.locals ? origin.local + target
                                                : map[m.first + target - origin.locals].index;
            } else {
                // The only section-based fixups are 64-bit DWARF code
                // addresses. External fixups keep their original addends.
                Fragment to = fragments[origin.first + target - 1];
                DEV uchar *at = block + r[0];
                write32(at, rebase(obj, target, to, out, read32(at)));
                target = to.section;
            }
            dst[0] = r[0] + f.start;
            dst[1] = (r[1] & 0xff000000u) | target;
        }
    }
}

} // namespace partial
} // namespace mc
