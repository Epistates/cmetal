#pragma once
#include "program.h"

// A freestanding AArch64 ELF64 executable uses the same resolved fragments
// and arm64 instructions as the native linker. Addresses are absolute and
// there is no dynamic loader. See AAELF64 and the ELF gABI, chapters 3-7.
namespace mc {
namespace elf {
using program::Plan;

enum : uint { FileHeader = 64, ProgramHeader = 56, SectionHeader = 64, SymbolBytes = 24, NameBytes = 20 };

inline void put64(DEV uint *dst, U64 x) {
    dst[0] = uint(x);
    dst[1] = uint(x >> 32);
}
inline uint symbols(DEV const Plan &p) { return program::firstImport(p) + 1; }
inline uint sectionCount(DEV const Plan &p) { return p.input.sections + 4; }

inline void layout(DEV Plan &p, DEV const uint *obj, DEV program::Import *map) {
    if (p.input.size > program::Limit / 2) { p.error = program::TooLarge; return; }
    if (p.input.imports) { p.error = program::BadImport; return; }
    uint error = program::inspect(p, obj, map);
    p.header = FileHeader + ProgramHeader * program::SegmentCount;
    if (!error) error = program::arrange(p, obj);
    if (error) { p.error = error; return; }
    if (p.elfBase % program::Page || p.elfBase > (U64(1) << 48) - p.linkVM) {
        p.error = program::GuestAddress;
        return;
    }
    for (uint i = 0; i < program::SegmentCount; ++i)
        p.segments += uint(p.seg[i].size != 0);

    // Non-loadable metadata follows the file-backed part of the image.
    // The zero-filled tail of the last segment consumes no file space.
    uint file = p.link;
    for (uint i = 1; i <= p.input.sections; ++i) {
        DEV const uint *s = program::section(obj, i);
        if (s[16] != 0x02000000u) continue;
        for (uint j = 0; j < s[15]; ++j) {
            DEV const uint *r = obj + s[14] / 4 + 2 * j;
            uint target = r[1] & 0xffffff;
            if (r[1] >> 24 != 0x06 || !target || target > p.input.sections ||
                !(program::section(obj, target)[16] & 0x80000000u) ||
                r[0] > s[10] || s[10] - r[0] < 8) {
                p.error = program::BadRelocation;
                return;
            }
        }
        file = alignTo(file, 1u << s[13]);
        p.section[i] = program::Section{file, i};
        file += s[10];
    }
    p.symbols = alignTo(file, 8);
    p.strings = p.symbols + symbols(p) * SymbolBytes;
    p.elfSectionNames = alignTo(p.strings + p.input.stringBytes, 4);
    p.elfSectionHeaders = alignTo(p.elfSectionNames + sectionCount(p) * NameBytes, 8);
    p.size = p.elfSectionHeaders + sectionCount(p) * SectionHeader;
    if (p.size > program::Limit) p.error = program::TooLarge;
}

inline DEV uint *sectionHeader(DEV const Plan &p, DEV uint *out, uint n, uint type,
                               uint offset, uint size, uint align) {
    DEV uint *s = out + (p.elfSectionHeaders + n * SectionHeader) / 4;
    s[0] = NameBytes * n;
    s[1] = type;
    s[6] = offset;
    s[8] = size;
    s[12] = align;
    return s;
}

inline void writeHeader(DEV const Plan &p, DEV uint *out) {
    out[0] = 0x464c457fu;
    out[1] = 0x00010102u; // ELFCLASS64, little endian, current version, System V
    out[4] = 2 | (183u << 16); // ET_EXEC, EM_AARCH64
    out[5] = 1;
    put64(out + 6, p.elfBase + p.entry);
    out[8] = FileHeader;
    out[10] = p.elfSectionHeaders;
    out[13] = FileHeader | (ProgramHeader << 16);
    out[14] = p.segments | (SectionHeader << 16);
    uint n = sectionCount(p);
    out[15] = n | ((n - 1) << 16);
    DEV uint *ph = out + FileHeader / 4;
    for (uint k = 0; k < program::SegmentCount; ++k) {
        program::Segment seg = p.seg[k];
        if (!seg.size) continue;
        ph[0] = 1; // PT_LOAD
        ph[1] = k == program::Text ? 5 : k == program::ReadOnly ? 4 : 6;
        ph[2] = seg.start;
        put64(ph + 4, p.elfBase + seg.start);
        put64(ph + 6, p.elfBase + seg.start);
        ph[8] = seg.fileSize;
        ph[10] = seg.size;
        ph[12] = program::Page;
        ph += ProgramHeader / 4;
    }
    DEV uint *names = out + p.elfSectionNames / 4;
    DEV uint *sym = sectionHeader(p, out, n - 3, 2, p.symbols, symbols(p) * SymbolBytes, 8);
    sym[10] = n - 2;
    sym[11] = p.input.locals + 1;
    sym[14] = SymbolBytes;
    sectionHeader(p, out, n - 2, 3, p.strings, p.input.stringBytes, 1);
    sectionHeader(p, out, n - 1, 3, p.elfSectionNames, n * NameBytes, 1);
    program::literal(names + (n - 3) * NameBytes / 4, ".symtab");
    program::literal(names + (n - 2) * NameBytes / 4, ".strtab");
    program::literal(names + (n - 1) * NameBytes / 4, ".shstrtab");
}

inline void describeSection(DEV const Plan &p, DEV const uint *obj, DEV uint *out, uint n) {
    DEV const uint *src = program::section(obj, n);
    uint group = program::segment(src, true);
    bool bss = partial::zeroFill(src[16]);
    uint addr = p.section[n].addr;
    DEV uint *s = sectionHeader(p, out, n, bss ? 8 : 1, addr, src[10], 1u << src[13]);
    if (group != program::SegmentCount) {
        s[2] = group == program::Text ? 6 : group == program::ReadOnly ? 2 : 3;
        put64(s + 4, p.elfBase + addr);
    }

    DEV uint *slot = out + (p.elfSectionNames + NameBytes * n) / 4;
    DEV const uchar *name = reinterpret_cast<DEV const uchar *>(src);
    if (program::equal(name, "__const")) program::literal(slot, ".rodata");
    else {
        DEV uchar *dst = reinterpret_cast<DEV uchar *>(slot);
        uint first = name[0] == '_' && name[1] == '_' ? 2 : 0;
        uint used = 0;
        if (name[first] != '.') dst[used++] = '.';
        for (uint j = first; j < 16 && name[j]; ++j) dst[used++] = name[j];
    }
}

inline void copy(DEV const Plan &p, DEV const uint *obj, DEV uint *out, uint i) {
    program::copySection(p, obj, out, i);
    if (i < p.input.sections) describeSection(p, obj, out, i + 1);
    uint workers = p.input.sections * program::Width;
    DEV const uchar *strings = reinterpret_cast<DEV const uchar *>(obj) + p.input.strings;
    DEV uchar *dst = reinterpret_cast<DEV uchar *>(out) + p.strings;
    for (uint j = i; j < p.input.stringBytes; j += workers) dst[j] = strings[j];
    // The null symbol precedes locals and definitions. Keep stable input
    // order, with section indices referring to the input section order.
    for (uint j = i; j < program::firstImport(p); j += workers) {
        DEV const uint *sym = program::symbol(p, obj, j);
        uint n = program::ordinal(sym);
        uint type = program::section(obj, n)[16] & 0x80000000u ? 2 : 1;
        uint bind = j < p.input.locals ? 0 : sym[1] & 0x00800000u ? 2 : 1;
        uint visibility = sym[1] & 0x10u ? 2 : 0;
        DEV uint *outSym = out + (p.symbols + SymbolBytes * (j + 1)) / 4;
        outSym[0] = sym[0] + uint(strings[sym[0]] == '_');
        outSym[1] = type | (bind << 4) | (visibility << 8) | (n << 16);
        put64(outSym + 2, p.elfBase + program::address(p, obj, sym));
    }
}
} // namespace elf
} // namespace mc
