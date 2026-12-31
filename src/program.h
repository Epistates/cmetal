#pragma once
#include "export_trie.h"

// A position-independent MH_EXECUTE built from a *compiler-owned* partial
// link. Never map an external file as one of these trusted, bounded objects.
namespace mc {
namespace program {

enum : uint {
    Page = 16384, Width = 128, Limit = 1u << 30,
    Text = 0, ReadOnly, Data, SegmentCount,
    MissingMain = 1, TooLarge, BadSection, BadRelocation, BadPointer,
    BadThread, BadImport, BadBranch, ReservedName, BadExport, Invalid,
    MissingStart, GuestSection, GuestAddress, MaxLibraries = 8, PathBytes = 128
};

// Addresses here are relative to the image base (4 GiB). Until __LINKEDIT
// they also equal the file offset for all file-backed bytes.
struct Section {
    uint addr, ordinal;
};
struct Segment {
    uint start, size, fileSize, sections, index, chains;
};
struct Import {
    uint library, index, stub, name;
};
struct Dylib {
    uint bytes;
    uchar path[PathBytes];
};
struct Plan {
    partial::Plan input;
    U64 elfBase; // nonzero for a statically linked freestanding ELF image
    uint elfSectionNames, elfSectionHeaders;
    uint libraries, error, entry, flags;
    uint bound, stubs, got, stubStart, threadBase;
    uint commands, header, segments, uuid, size;
    uint link, linkVM, starts, imports, names, nameBytes, fixupSize;
    uint symbols, indirect, strings, pages;
    uint trie, hidden, headerRank;
    exports::Tree tree;
    Segment seg[SegmentCount];
    Section section[partial::MaxSections + 1];
    Dylib dylib[MaxLibraries];
};

inline DEV const uint *section(DEV const uint *obj, uint i) {
    return obj + partial::sectionIndex(i);
}
inline DEV const uint *symbol(DEV const Plan &p, DEV const uint *obj, uint id) {
    return obj + p.input.symbols / 4 + id * 4;
}
inline uint ordinal(DEV const uint *sym) { return (sym[1] >> 8) & 255; }
inline uint address(DEV const Plan &p, DEV const uint *obj, DEV const uint *sym) {
    uint n = ordinal(sym);
    return n ? p.section[n].addr + (sym[2] - section(obj, n)[8]) : 0;
}
inline uint segment(DEV const uint *s, bool standalone = false) {
    if (standalone && s[16] == 0x02000000u) return SegmentCount;
    if (s[4] == 0x45545f5fu)
        return standalone && !(s[16] & 0x80000000u) ? ReadOnly : Text;
    return s[5] == 0x435f4154u || s[16] == 9 ? ReadOnly : Data;
}
inline uint order(DEV const uint *s) {
    // Keep the thread template contiguous, with zero fill last.
    return s[16] == 1 ? 3 : s[16] == 0x12 ? 2 : s[16] == 0x11 ? 1 : 0;
}
inline bool equal(DEV const uchar *src, LIT char *name) {
    for (uint i = 0;; ++i) {
        if (src[i] != uchar(name[i])) return false;
        if (!src[i]) return true;
    }
}
inline uint firstImport(DEV const Plan &p) { return p.input.locals + p.input.exports; }

// The only undefined symbols with a local interpretation name the
// executable header. They consume no dyld import or GOT entry.
inline uint imports(DEV Plan &p, DEV const uint *obj, DEV Import *map) {
    DEV const uchar *strings = reinterpret_cast<DEV const uchar *>(obj) + p.input.strings;
    uint start = firstImport(p);
    for (uint j = 0; j < p.input.imports; ++j) {
        DEV const uint *sym = symbol(p, obj, start + j);
        DEV Import &m = map[j];
        m.stub = m.index = None;
        if (!m.library) continue;
        if (m.library > p.libraries || p.nameBytes >= (1u << 23)) return BadImport;
        m.index = p.bound++;
        m.name = p.nameBytes;
        for (uint k = sym[0]; k < p.input.stringBytes; ++k) {
            ++p.nameBytes;
            if (!strings[k]) break;
        }
    }
    if (p.bound >= (1u << 24)) return TooLarge;
    return 0;
}

// Validate the small set of relocation forms emitted by macho.h. This
// pass assigns one eager stub per *called* import in deterministic order.
// Relocation application itself is parallel and has disjoint word ranges.
MC_NOINLINE inline uint inspect(DEV Plan &p, DEV const uint *obj, DEV Import *map) {
    uint start = firstImport(p);
    uint total = start + p.input.imports;
    for (uint i = 1; i <= p.input.sections; ++i) {
        DEV const uint *s = section(obj, i);
        uint group = segment(s, p.elfBase != 0);
        if (group == SegmentCount) continue; // ELF debug metadata is outside PT_LOAD
        if (p.elfBase && (s[16] == 9 || (s[16] >= 0x11 && s[16] <= 0x13))) return GuestSection;
        DEV const uchar *name = reinterpret_cast<DEV const uchar *>(s);
        if (equal(name, "__stubs") || equal(name, "__got")) return ReservedName;
        if (s[16] == 0x02000000u) return BadSection;
        if (s[16] == 0x13) p.flags |= 0x800000u; // MH_HAS_TLV_DESCRIPTORS
        ++p.seg[group].sections;
        for (uint j = 0; j < s[15]; ++j) {
            DEV const uint *r = obj + s[14] / 4 + 2 * j;
            uint target = r[1] & 0xffffffu, kind = r[1] >> 24;
            if (target >= total || r[0] >= s[10]) return BadRelocation;
            bool external = target >= start && map[target - start].library;
            if (kind == 0x0e) {
                if (group == Text || (!p.elfBase && r[0] % 4) || s[10] - r[0] < 8) return BadPointer;
                if (external) {
                    DEV const uchar *at = reinterpret_cast<DEV const uchar *>(obj) + s[12] + r[0];
                    if (partial::read32(at) > 255 || partial::read32(at + 4)) return BadPointer;
                }
            } else {
                if (group != Text || !(s[16] & 0x80000000u) || r[0] % 4 || s[10] - r[0] < 4)
                    return BadRelocation;
                if (kind == 0x2d) {
                    if (external && map[target - start].stub == None)
                        map[target - start].stub = p.stubs++;
                } else if (kind == 0x3d || kind == 0x4c) {
                    if (external) return BadRelocation;
                } else if (kind == 0x8d || kind == 0x9c) {
                    if (external) return BadThread;
                } else if (kind != 0x5d && kind != 0x6c) return BadRelocation;
            }
        }
    }
    if (p.stubs) ++p.seg[Text].sections;
    if (p.bound) ++p.seg[ReadOnly].sections;
    return 0;
}

inline uint dylibSize(DEV const Dylib &d) { return alignTo(24 + d.bytes, 8); }

// Account for headers and leave space for Apple's signing tool to add
// LC_CODE_SIGNATURE. No section contains the Mach header itself.
inline uint headers(DEV Plan &p) {
    uint count = 0;
    p.segments = 2; // __PAGEZERO and __LINKEDIT
    for (uint i = 0; i < SegmentCount; ++i) {
        if (p.seg[i].sections) p.seg[i].index = p.segments++ - 1;
        count += p.seg[i].sections;
    }
    if (count > 255 || !p.seg[Text].sections) return BadSection;
    p.commands = p.segments + 8 + p.libraries;
    p.header = 32 + p.segments * 72 + count * 80 + 16 + 16 + 24 + 80 + 32 + 24 + 24 + 24;
    for (uint i = 0; i < p.libraries; ++i) p.header += dylibSize(p.dylib[i]);
    return 0;
}

MC_NOINLINE inline uint arrange(DEV Plan &p, DEV const uint *obj) {
    uint next = 0, n = 0;
    for (uint kind = 0; kind < SegmentCount; ++kind) {
        DEV Segment &seg = p.seg[kind];
        if (!seg.sections) continue;
        seg.start = next;
        if (kind == Text) next = alignTo(p.header + 64, 16);
        if (kind == ReadOnly && p.bound) {
            ++n;
            p.got = next;
            next += 8 * p.bound;
        }
        uint file = next;
        for (uint group = 0; group <= (kind == Data ? 3u : 0u); ++group) {
            for (uint j = 1; j <= p.input.sections; ++j) {
                DEV const uint *s = section(obj, j);
                if (segment(s, p.elfBase != 0) != kind || order(s) != group) continue;
                uint align = 1u << s[13];
                if (group == 1 && !p.threadBase) {
                    // A subsequent zero-filled thread object can require
                    // a larger alignment than the first initialized one.
                    align = 16;
                }
                next = alignTo(next, align);
                if ((group == 1 || group == 2) && !p.threadBase) p.threadBase = next;
                p.section[j] = Section{next, ++n};
                if (next > Limit || s[10] > Limit - next) return TooLarge;
                next += s[10];
                if (!partial::zeroFill(s[16])) file = next;
            }
        }
        if (kind == Text && p.stubs) {
            ++n;
            p.stubStart = alignTo(next, 4);
            file = next = p.stubStart + 12 * p.stubs;
        }
        if (kind == Text && next > (1u << 27)) return BadBranch;
        seg.fileSize = alignTo(file, Page) - seg.start;
        next = alignTo(next, Page);
        seg.size = next - seg.start;
        p.link = seg.start + seg.fileSize;
    }
    p.linkVM = next;
    DEV const uchar *strings = reinterpret_cast<DEV const uchar *>(obj) + p.input.strings;
    for (uint i = p.input.locals; i < firstImport(p); ++i) {
        DEV const uint *sym = symbol(p, obj, i);
        if (equal(strings + sym[0], p.elfBase ? "__start" : "_main")) {
            uint number = ordinal(sym);
            if (number && (section(obj, number)[16] & 0x80000000u))
                p.entry = address(p, obj, sym);
        }
    }
    if (!p.entry) return p.elfBase ? MissingStart : MissingMain;
    return 0;
}

// External symbols arrive in spelling order. Keep hidden definitions
// locally addressable while excluding them from both public name tables.
// Reserve one extra external definition for the executable's Mach header.
MC_NOINLINE inline uint publicNames(DEV Plan &p, DEV const uint *obj,
                                    DEV Import *map, DEV exports::Node *nodes) {
    DEV const uchar *str = reinterpret_cast<DEV const uchar *>(obj) + p.input.strings;
    exports::begin(p.tree, nodes);
    uint visible = 0;
    p.headerRank = None;
    for (uint j = 0; j < p.input.exports; ++j) {
        DEV const uint *sym = symbol(p, obj, p.input.locals + j);
        DEV Import &item = map[p.input.imports + j];
        if (sym[1] & 0x10) {
            item.index = p.hidden++;
            continue;
        }
        int cmp = exports::compareHeader(str + sym[0]);
        if (!cmp) return ReservedName;
        if (cmp > 0 && p.headerRank == None) {
            if (!exports::insert(p.tree, nodes, str, None, 0, 0)) return BadExport;
            p.headerRank = visible++;
        }
        item.index = visible++;
        uint flags = section(obj, ordinal(sym))[16] == 0x13 ? 1 : 0;
        if (sym[1] & 0x00800000u) {
            flags |= 4; // EXPORT_SYMBOL_FLAGS_WEAK_DEFINITION
            p.flags |= 0x8000; // MH_WEAK_DEFINES
        }
        if (!exports::insert(p.tree, nodes, str, sym[0], address(p, obj, sym), flags)) return BadExport;
    }
    if (p.headerRank == None) {
        if (!exports::insert(p.tree, nodes, str, None, 0, 0)) return BadExport;
        p.headerRank = visible;
    }
    if (!exports::layout(p.tree, nodes)) return BadExport;
    return 0;
}

inline uint linkedit(DEV Plan &p) {
    // dyld_chained_fixups_header, starts-in-image, then one optional
    // starts-in-segment record for each segment containing writable pages.
    p.starts = p.link + 32;
    uint pos = alignTo(p.starts + 4 + 4 * p.segments, 8);
    for (uint i = ReadOnly; i <= Data; ++i) {
        DEV Segment &s = p.seg[i];
        if (!s.fileSize) continue;
        uint pages = s.fileSize / Page;
        if (pages > 65535) return TooLarge;
        p.pages += pages;
        s.chains = pos;
        pos += alignTo(22 + 2 * pages, 8);
    }
    p.imports = pos;
    p.names = pos + 4 * p.bound;
    p.trie = alignTo(p.names + p.nameBytes, 8);
    p.symbols = p.trie + alignTo(p.tree.size, 8);
    p.fixupSize = p.trie - p.link;
    p.indirect = p.symbols + 16 * (firstImport(p) + 1 + p.bound);
    p.strings = alignTo(p.indirect + 4 * (p.stubs + p.bound), 8);
    p.size = alignTo(p.strings + p.input.stringBytes + sizeof("__mh_execute_header"), 16);
    return p.size > Limit ? TooLarge : 0;
}

inline void layout(DEV Plan &p, DEV const uint *obj, DEV Import *map, DEV exports::Node *nodes) {
    if (p.input.size > Limit / 2) { p.error = TooLarge; return; }
    uint error = imports(p, obj, map);
    if (!error) error = inspect(p, obj, map);
    if (!error) error = headers(p);
    if (!error) error = arrange(p, obj);
    if (!error) error = publicNames(p, obj, map, nodes);
    if (!error) error = linkedit(p);
    p.error = error;
}

// All output words are cleared before emission. Reserved fields, padding
// and the high halves of bounded file offsets therefore start at zero.
inline void literal(DEV uint *dst, LIT char *src) {
    DEV uchar *text = reinterpret_cast<DEV uchar *>(dst);
    for (uint i = 0; src[i]; ++i) text[i] = uchar(src[i]);
}
inline void segmentCommand(DEV uint *s, LIT char *name, uint vm, uint size,
                           uint file, uint bytes, uint access, uint sections) {
    s[0] = 0x19; s[1] = 72 + 80 * sections; // LC_SEGMENT_64
    literal(s + 2, name);
    s[6] = vm; s[7] = 1;
    s[8] = size;
    s[10] = file; s[12] = bytes;
    s[14] = s[15] = access;
    s[16] = sections;
}
inline void generated(DEV uint *s, LIT char *name, LIT char *seg, uint at,
                      uint bytes, uint align, uint flags, uint first, uint stride) {
    literal(s, name);
    literal(s + 4, seg);
    s[8] = s[12] = at;
    s[9] = 1; s[10] = bytes; s[13] = align; s[16] = flags;
    s[17] = first; s[18] = stride;
}
inline uint emitSegment(DEV const Plan &p, DEV const uint *obj, DEV uint *out, uint kind) {
    Segment seg = p.seg[kind];
    if (!seg.sections) return 0;
    LIT char *name = kind == Text ? "__TEXT" : kind == ReadOnly ? "__DATA_CONST" : "__DATA";
    segmentCommand(out, name, seg.start, seg.size, seg.start, seg.fileSize, kind == Text ? 5 : 3,
                   seg.sections);
    if (kind == ReadOnly) out[17] = 0x10; // SG_READ_ONLY after binding
    DEV uint *dest = out + 18;
    if (kind == ReadOnly && p.bound) {
        generated(dest, "__got", name, p.got, p.bound * 8, 3, 6, p.stubs, 0);
        dest += 20;
    }
    for (uint group = 0; group <= (kind == Data ? 3u : 0u); ++group) {
        for (uint j = 1; j <= p.input.sections; ++j) {
            DEV const uint *src = section(obj, j);
            if (segment(src) != kind || order(src) != group) continue;
            for (uint k = 0; k < 4; ++k) dest[k] = src[k];
            literal(dest + 4, name);
            dest[8] = p.section[j].addr;
            dest[9] = 1;
            dest[10] = src[10];
            if (!partial::zeroFill(src[16])) dest[12] = dest[8];
            dest[13] = src[13];
            dest[16] = src[16];
            dest += 20;
        }
    }
    if (kind == Text && p.stubs)
        generated(dest, "__stubs", name, p.stubStart, 12 * p.stubs, 2, 0x80000408u, 0, 12);
    return out[1] / 4;
}

inline void halfword(DEV uint *out, uint offset, uint x) {
    DEV uchar *bytes = reinterpret_cast<DEV uchar *>(out) + offset;
    bytes[0] = uchar(x); bytes[1] = uchar(x >> 8);
}
inline void fixupHeader(DEV const Plan &p, DEV uint *out) {
    DEV uint *h = out + p.link / 4;
    h[1] = p.starts - p.link;
    h[2] = p.imports - p.link;
    h[3] = p.names - p.link;
    h[4] = p.bound;
    h[5] = 1; // DYLD_CHAINED_IMPORT
    DEV uint *start = out + p.starts / 4;
    start[0] = p.segments;
    for (uint i = ReadOnly; i <= Data; ++i) {
        Segment seg = p.seg[i];
        if (!seg.chains) continue;
        start[seg.index + 1] = seg.chains - p.starts;
        DEV uint *s = out + seg.chains / 4;
        uint count = seg.fileSize / Page;
        s[0] = 22 + 2 * count;
        s[1] = Page | (6u << 16); // DYLD_CHAINED_PTR_64_OFFSET
        s[2] = seg.start;
        halfword(s, 20, count);
    }
}

MC_NOINLINE inline void writeHeader(DEV Plan &p, DEV const uint *obj, DEV uint *out) {
    out[0] = 0xfeedfacfu; out[1] = 0x0100000cu;
    out[3] = 2; // MH_EXECUTE
    out[4] = p.commands; out[5] = p.header - 32;
    out[6] = 0x200085u | p.flags; // PIE, TWOLEVEL, DYLDLINK, NOUNDEFS
    DEV uint *zero = out + 8;
    zero[0] = 0x19; zero[1] = 72;
    literal(zero + 2, "__PAGEZERO");
    zero[9] = 1;
    uint pos = 26;
    for (uint i = 0; i < SegmentCount; ++i) pos += emitSegment(p, obj, out + pos, i);
    uint len = p.size - p.link;
    segmentCommand(out + pos, "__LINKEDIT", p.linkVM, alignTo(len, Page), p.link, len, 1, 0);
    pos += 18;
    DEV uint *cmd = out + pos;
    cmd[0] = 0x80000034u; cmd[1] = 16; // LC_DYLD_CHAINED_FIXUPS
    cmd[2] = p.link; cmd[3] = p.fixupSize;
    cmd += 4;
    cmd[0] = 0x80000033u; cmd[1] = 16; // LC_DYLD_EXPORTS_TRIE
    cmd[2] = p.trie; cmd[3] = p.symbols - p.trie;
    cmd += 4;
    cmd[0] = 2; cmd[1] = 24; // LC_SYMTAB
    cmd[2] = p.symbols; cmd[3] = firstImport(p) + 1 + p.bound;
    cmd[4] = p.strings; cmd[5] = p.size - p.strings;
    cmd += 6;
    cmd[0] = 0xb; cmd[1] = 80; // LC_DYSYMTAB
    cmd[3] = cmd[4] = p.input.locals + p.hidden;
    cmd[5] = p.input.exports - p.hidden + 1;
    cmd[6] = firstImport(p) + 1; cmd[7] = p.bound;
    cmd[14] = p.bound ? p.indirect : 0;
    cmd[15] = p.stubs + p.bound;
    cmd += 20;
    cmd[0] = 0xe; cmd[1] = 32; cmd[2] = 12;
    literal(cmd + 3, "/usr/lib/dyld");
    cmd += 8;
    cmd[0] = 0x1b; cmd[1] = 24; // LC_UUID, filled from the complete image
    p.uuid = uint(cmd + 2 - out) * 4;
    cmd += 6;
    cmd[0] = 0x32; cmd[1] = 24; cmd[2] = 1; // LC_BUILD_VERSION, macOS
    cmd[3] = cmd[4] = 13u << 16;
    cmd += 6;
    cmd[0] = 0x80000028u; cmd[1] = 24; cmd[2] = p.entry; // LC_MAIN
    cmd += 6;
    for (uint i = 0; i < p.libraries; ++i) {
        DEV const Dylib &lib = p.dylib[i];
        uint size = dylibSize(lib);
        cmd[0] = 0xc; cmd[1] = size; cmd[2] = 24; cmd[3] = 2; // LC_LOAD_DYLIB
        cmd[4] = cmd[5] = 1u << 16;
        DEV uchar *name = reinterpret_cast<DEV uchar *>(cmd + 6);
        for (uint j = 0; j < lib.bytes; ++j) name[j] = lib.path[j];
        cmd += size / 4;
    }
    if (cmd != out + p.header / 4) p.error = Invalid;
    fixupHeader(p, out);
    uint headerIndex = p.input.locals + p.hidden + p.headerRank;
    DEV uint *sym = out + p.symbols / 4 + headerIndex * 4;
    sym[0] = p.input.stringBytes;
    sym[1] = 0x0010010fu; // referenced dynamically, external, section 1
    sym[3] = 1;
    DEV uchar *str = reinterpret_cast<DEV uchar *>(out) + p.strings + sym[0];
    for (uint i = 0; i < sizeof("__mh_execute_header"); ++i) str[i] = "__mh_execute_header"[i];
}

// The architectural ADRP page is 4 KiB, independent of dyld's 16 KiB
// chain pages. Branch deltas are in instruction words.
inline uint pageInstruction(uint code, uint from, uint target) {
    uint pages = (target >> 12) - (from >> 12);
    return (code & 0x9f00001fu) | ((pages & 3) << 29) | (((pages >> 2) & 0x7ffff) << 5);
}
inline uint loadInstruction(uint code, uint address) {
    return (code & ~0x3ffc00u) | (((address & 4095) >> 3) << 10);
}
inline uint addInstruction(uint code, uint address) {
    return 0x91000000u | (code & 1023) | ((address & 4095) << 10);
}
inline void bind(DEV const Plan &p, DEV uint *out, DEV uchar *sites, uint at,
                 uint number, uint addend) {
    sites[(at - p.seg[Text].size) / 4] = 1;
    out[at / 4] = number | (addend << 24);
    out[at / 4 + 1] = 0x80000000u;
}
inline void emitName(DEV const Plan &p, DEV const uint *obj, DEV const Import *map,
                     DEV uint *out, DEV uchar *sites, uint i) {
    DEV const uint *sym = symbol(p, obj, i);
    uint flags = sym[1];
    if (i < firstImport(p)) {
        uint dest = i;
        if (i >= p.input.locals) {
            uint rank = map[p.input.imports + (i - p.input.locals)].index;
            if (flags & 0x10) {
                dest = p.input.locals + rank;
                flags &= ~1u;
            } else dest = p.input.locals + p.hidden + rank;
        }
        DEV uint *dst = out + p.symbols / 4 + 4 * dest;
        dst[0] = sym[0];
        dst[1] = (flags & 0x008000ffu) | (p.section[ordinal(sym)].ordinal << 8);
        dst[2] = address(p, obj, sym);
        dst[3] = 1;
        return;
    }
    Import m = map[i - firstImport(p)];
    if (!m.library) return;
    uint index = firstImport(p) + 1 + m.index;
    DEV uint *dst = out + p.symbols / 4 + 4 * index;
    dst[0] = sym[0];
    dst[1] = 1 | (flags & 0x00400000u) | (m.library << 24);
    DEV const uchar *name = reinterpret_cast<DEV const uchar *>(obj) + p.input.strings + sym[0];
    DEV uchar *text = reinterpret_cast<DEV uchar *>(out) + p.names + m.name;
    for (uint j = 0; name[j]; ++j) text[j] = name[j];
    out[p.imports / 4 + m.index] = m.library | ((flags & 0x00400000u) ? 256u : 0u) | (m.name << 9);
    DEV uint *indirect = out + p.indirect / 4;
    indirect[p.stubs + m.index] = index;
    uint got = p.got + m.index * 8;
    bind(p, out, sites, got, m.index, 0);
    if (m.stub == None) return;
    indirect[m.stub] = index;
    uint stub = p.stubStart + m.stub * 12;
    DEV uint *code = out + stub / 4;
    code[0] = pageInstruction(0x90000010u, stub, got); // adrp x16
    code[1] = loadInstruction(0xf9400210u, got);       // ldr x16, [x16, ...]
    code[2] = 0xd61f0200u;                            // br x16
}

inline void copySection(DEV const Plan &p, DEV const uint *obj, DEV uint *out, uint i) {
    uint n = i / Width + 1, lane = i % Width;
    DEV const uint *s = section(obj, n);
    DEV const uchar *src = reinterpret_cast<DEV const uchar *>(obj);
    DEV uchar *dst = reinterpret_cast<DEV uchar *>(out);
    if (!partial::zeroFill(s[16])) {
        uint at = p.section[n].addr;
        for (uint j = lane; j < s[10]; j += Width) dst[at + j] = src[s[12] + j];
    }
}

inline void copy(DEV const Plan &p, DEV const uint *obj, DEV const Import *map,
                 DEV uint *out, DEV uchar *sites, uint i) {
    copySection(p, obj, out, i);
    DEV const uchar *src = reinterpret_cast<DEV const uchar *>(obj);
    DEV uchar *dst = reinterpret_cast<DEV uchar *>(out);
    uint workers = p.input.sections * Width;
    for (uint j = i; j < firstImport(p) + p.input.imports; j += workers)
        emitName(p, obj, map, out, sites, j);
    for (uint j = i; j < p.input.stringBytes; j += workers)
        dst[p.strings + j] = src[p.input.strings + j];
}

// A GOT load becomes ADRP+ADD when its target was resolved internally.
// This includes TLV descriptors. The third field of a descriptor is a
// byte offset in the thread template, never a pointer to be slid by dyld.
inline void relocate(DEV const Plan &p, DEV const uint *obj, DEV const Import *map,
                     DEV uint *out, DEV uchar *sites, uint i) {
    uint n = i / Width + 1, lane = i % Width;
    DEV const uint *s = section(obj, n);
    uint first = firstImport(p);
    for (uint j = lane; j < s[15]; j += Width) {
        DEV const uint *r = obj + s[14] / 4 + j * 2;
        uint kind = r[1] >> 24, id = r[1] & 0xffffffu;
        uint at = p.section[n].addr + r[0];
        // The merged DWARF record contains an address relative to the
        // partial object's section. Rebase the full, often unaligned
        // field to the final code address before the symbol-based path.
        if (kind == 0x06) {
            DEV uchar *field = reinterpret_cast<DEV uchar *>(out) + at;
            uint offset = partial::read32(field) - section(obj, id)[8];
            U64 value = p.elfBase + p.section[id].addr + offset;
            partial::write32(field, uint(value));
            partial::write32(field + 4, uint(value >> 32));
            continue;
        }
        DEV uint *where = out + at / 4;
        uint value = address(p, obj, symbol(p, obj, id));
        bool external = id >= first && map[id - first].library;
        if (external) {
            Import m = map[id - first];
            value = kind == 0x2d ? p.stubStart + 12 * m.stub : p.got + 8 * m.index;
        }
        if (kind == 0x0e) {
            if (p.elfBase) {
                // Static images have ordinary 64-bit pointers, including
                // unaligned fields and signed addends. No dyld chain.
                DEV uchar *field = reinterpret_cast<DEV uchar *>(out) + at;
                U64 v = partial::read32(field) | (U64(partial::read32(field + 4)) << 32);
                v += p.elfBase + value;
                partial::write32(field, uint(v));
                partial::write32(field + 4, uint(v >> 32));
            } else if (external) bind(p, out, sites, at, map[id - first].index, where[0]);
            else if (s[16] == 0x13 && r[0] % 24 == 16) {
                where[0] = value - p.threadBase;
                where[1] = 0;
            } else {
                sites[(at - p.seg[Text].size) / 4] = 1;
                where[0] += value;
                where[1] = 0;
            }
        } else if (kind == 0x2d) {
            *where = (*where & 0xfc000000u) | (((value - at) >> 2) & 0x3ffffff);
        } else if (kind == 0x3d || kind == 0x5d || kind == 0x8d) {
            *where = pageInstruction(*where, at, value);
        } else *where = external ? loadInstruction(*where, value) : addInstruction(*where, value);
    }
}

// Each page has one writer. A 12-bit stride in units of four bytes can
// span every pair of pointer starts on the page, with zero marking the end.
inline void chain(DEV const Plan &p, DEV uint *out, DEV const uchar *sites, uint i) {
    uint ro = p.seg[ReadOnly].fileSize / Page;
    Segment seg = p.seg[i < ro ? ReadOnly : Data];
    uint page = i < ro ? i : i - ro;
    uint base = seg.start / 4 + page * (Page / 4);
    uint first = 0xffff, previous = 0;
    for (uint j = 0; j < Page / 4; ++j) {
        if (!sites[base - p.seg[Text].size / 4 + j]) continue;
        if (first == 0xffff) first = j * 4;
        else out[base + previous + 1] |= (j - previous) << 19;
        previous = j;
    }
    halfword(out, seg.chains + 22 + 2 * page, first);
}

} // namespace program
} // namespace mc
