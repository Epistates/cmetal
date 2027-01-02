#pragma once
#include "parser.h"

namespace mc {
namespace dwarf {
// DWARF32 v4. Each section uses byte offsets and little-endian fields,
// including unaligned 64-bit addresses in the middle of line programs.
struct Stream {
    DEV uchar *data;
    uint size;

    void byte(uint value) {
        if (data) data[size] = uchar(value);
        ++size;
    }
    void word(uint value) {
        for (uint i = 0; i < 4; ++i) byte(value >> (8 * i));
    }
    void address(uint value) { word(value); word(0); }
    void copy(DEV const uchar *s, uint length) {
        for (uint j = 0; j < length; ++j) byte(s[j]);
    }
    void uleb(uint n) {
        while (n >= 128) { byte(n | 128); n >>= 7; }
        byte(n);
    }
    void sleb(long n) {
        while (n < -64 || n > 63) { byte(uint(n) | 128); n >>= 7; }
        byte(uint(n) & 127);
    }
};

// DW_TAG_compile_unit with inline strings, a statement list and a range
// list. Concrete inlined and out-of-line instances share one abstract
// subprogram, even if the original private symbol is no longer needed.
// A constant zero CU base lets the ranges refer to multiple Mach-O sections.
LIT uchar abbreviations[] = {
    1, 0x11, 1, 0x25, 0x08, 0x13, 0x05, 0x03, 0x08, 0x1b, 0x08,
    0x10, 0x17, 0x11, 0x01, 0x55, 0x17, 0, 0,
    // Ordinary subprograms without and with inlined children.
    2, 0x2e, 0, 0x11, 0x01, 0x12, 0x06, 0x03, 0x08, 0, 0,
    3, 0x2e, 1, 0x11, 0x01, 0x12, 0x06, 0x03, 0x08, 0, 0,
    // Abstract subprogram with name, DW_AT_inline and declaration.
    4, 0x2e, 0, 0x03, 0x08, 0x20, 0x0b, 0x3a, 0x06, 0x3b, 0x06, 0x39, 0x06, 0, 0,
    // DW_TAG_inlined_subroutine with origin, extent and call site.
    5, 0x1d, 0, 0x31, 0x13, 0x11, 0x01, 0x12, 0x06, 0x58, 0x06, 0x59, 0x06, 0x57, 0x06, 0, 0,
    // An out-of-line instance of the same leaf.
    6, 0x2e, 0, 0x11, 0x01, 0x12, 0x06, 0x31, 0x13, 0, 0,
    0
};
LIT uchar lineParameters[] = {
    4, 1, 1, 251, 14, 13, // arm64 instruction width, max ops, is_stmt, line base -5, range, opcode base
    0, 1, 1, 1, 1, 0, 0, 0, 1, 0, 0, 1, // operand counts of standard opcodes 1 to 12
    0 // no include directories, file paths relative to DW_AT_comp_dir or absolute
};

inline void emitRow(REF Stream &out, REF LineRow &last, LineRow row, bool prologue) {
    if (row.file != last.file) { out.byte(4); out.uleb(row.file); }
    if (row.column != last.column) { out.byte(5); out.uleb(row.column); }
    if (prologue) out.byte(10); // DW_LNS_set_prologue_end
    long delta = long(row.line) - long(last.line);
    uint pc = row.pc - last.pc;
    // A special opcode can advance both counters and append a row.
    uint op = 13 + pc * 14 + uint(delta + 5);
    if (delta >= -5 && delta <= 8 && op <= 255) out.byte(op);
    else {
        if (pc) { out.byte(2); out.uleb(pc); }
        if (delta) { out.byte(3); out.sleb(delta); }
        out.byte(1); // DW_LNS_copy
    }
    last = row;
}

// Merge inlined ranges and statements in PC order. Restore the
// enclosing statement only when it still has code after the call.
inline uint lineProgram(DEV uchar *data, uint address, DEV const LineRow *rows, uint count,
                        uint words, DEV const LineRow *end, uint sites) {
    Stream out = {data, 0};
    out.byte(0); out.byte(9); out.byte(2); // DW_LNE_set_address
    out.address(address);
    LineRow last = {0, 1, 1, 0};
    for (uint j = 0; j < count; ++j) {
        LineRow row = rows[j];
        uint next = j + 1 < count ? rows[j + 1].pc : words;
        bool prologue = j == 1 && !last.column;
        if (!sites || row.pc < end[-1].pc) {
            emitRow(out, last, row, prologue);
            prologue = false;
        }
        while (sites && end[-1].pc < next) {
            LineRow body = end[-1];
            emitRow(out, last, body, prologue);
            prologue = false;
            row.pc = body.pc + (end[-2].pc >> 16);
            end -= 2;
            --sites;
            if (row.pc < next && (!sites || row.pc < end[-1].pc)) emitRow(out, last, row, false);
        }
    }
    out.byte(2); out.uleb(words - last.pc);
    out.byte(0); out.byte(1); out.byte(1); // DW_LNE_end_sequence
    return out.size;
}

inline LineRow locate(SourceIndex source, DEV const SourceDocument *docs, DEV const uint *positions,
                      uint pc, uint pos) {
    uint output = pos;
    if (source.origins != None) pos = positions[source.origins + pos];
    uint low = source.documents, high = low + source.count;
    while (low + 1 < high) {
        uint mid = (low + high) / 2;
        if (docs[mid].base <= pos) low = mid;
        else high = mid;
    }
    SourceDocument doc = docs[low];
    low = doc.lines; high = low + doc.count;
    while (low + 1 < high) {
        uint mid = (low + high) / 2;
        if (positions[mid] <= pos) low = mid;
        else high = mid;
    }
    LineRow row{pc, doc.number, low - doc.lines + 1, pos - positions[low] + 1};
    if (source.controlCount) {
        low = 0; high = source.controlCount;
        while (low < high) {
            uint mid = (low + high) / 2;
            if (positions[source.controls + mid * 3] <= output) low = mid + 1;
            else high = mid;
        }
        if (low) {
            uint at = source.controls + (low - 1) * 3;
            row.line += positions[at + 1];
            if (positions[at + 2]) row.file = positions[at + 2];
        }
    }
    return row;
}

inline void mapFunction(SourceIndex source, DEV const SourceDocument *docs, DEV const uint *positions,
                        DEV const Token *ts, Symbol f, DEV Body &b, DEV const Op *ir, DEV LineRow *trace) {
    // Only fixed, unbound leaves have origins, so the function name
    // precedes its private statement interval even if it was discarded.
    if (b.originInfo) trace[f.name] = locate(source, docs, positions, 0, ts[f.name].pos);
    if (!b.used || b.diag.error || !b.words) return;
    DEV LineRow *rows = trace + codeStart(f);
    uint entry = f.attrs.flags & AssemblyBody ? f.begin - 1 : f.name;
    rows[0] = locate(source, docs, positions, 0, ts[entry].pos);
    // A real entry sequence belongs to the declaration as a whole. A
    // frameless leaf's first statement replaces this row at address zero.
    if (!(f.attrs.flags & AssemblyBody)) rows[0].column = 0;
    uint count = 1;
    // An optimization may have folded every instruction in a statement.
    // Keep the final statement at each PC and never describe an empty tail.
    for (uint j = 1; j <= b.rows; ++j) {
        LineRow mark = rows[j];
        if (mark.pc >= b.ops || (mark.pc + 1 == b.ops && ir[f.irBase + mark.pc].kind == NoOp)) continue;
        uint pc = ir[f.irBase + mark.pc].pc;
        if (pc >= b.words) continue;
        if (j < b.rows && rows[j + 1].pc < b.ops && ir[f.irBase + rows[j + 1].pc].pc == pc) continue;
        LineRow row = locate(source, docs, positions, pc, mark.file);
        LineRow prior = rows[count - 1];
        if (row.file == prior.file && row.line == prior.line && row.column == prior.column) continue;
        if (prior.pc == pc) --count;
        rows[count++] = row;
    }
    b.rows = count;
    // The next IR op delimits the expansion. Ignore identities and
    // folded calls that emitted no instructions. Each surviving call
    // uses two rows, one for its range and one for its caller. Store
    // the short length and symbol index in the caller's unused PC.
    static_assert(MaxSymbols <= 65536, "inline symbol must fit in a halfword");
    DEV LineRow *end = trace + f.end;
    uint kept = 0;
    for (uint j = 0; j < b.inlineCount; ++j) {
        LineRow body = (end - 2 * j)[-1], call = (end - 2 * j)[-2];
        if (body.pc + 1 >= b.ops) continue;
        uint pc = ir[f.irBase + body.pc].pc, stop = ir[f.irBase + body.pc + 1].pc;
        if (stop <= pc || stop > b.words || stop - pc > 65535) continue;
        (end - 2 * kept)[-1] = locate(source, docs, positions, pc, body.file);
        (end - 2 * kept)[-2] = locate(source, docs, positions, ((stop - pc) << 16) | call.pc, call.file);
        ++kept;
    }
    b.inlineCount = kept;
    // Layout turns this byte count into a section-relative offset.
    b.lineOffset = lineProgram(nullptr, 0, rows, count, b.words, end, kept);
}

inline uint infoHeader(SourceIndex s) {
    return 11 + 1 + sizeof("cmetal") + 2 + s.mainBytes + s.dirBytes + 4 + 8 + 4;
}
inline uint lineHeader(SourceIndex s) {
    return 10 + sizeof(lineParameters) + s.nameBytes + 3 * (s.count + s.virtualFiles) + 1;
}
inline void reserveFunction(REF DebugLayout &d, DEV Body &b, uint nameSize) {
    b.infoIndex = d.functions + d.sites;
    b.debugIndex = d.functions++;
    b.infoOffset = d.infoBytes;
    d.infoBytes += 1 + 8 + 4 + (b.originInfo ? 4 : nameSize + 1);
    if (b.inlineCount) {
        d.infoBytes += 29 * b.inlineCount + 1; // children and terminator
        d.sites += b.inlineCount;
    }
    uint length = b.lineOffset;
    b.lineOffset = d.lineBytes;
    d.lineBytes += length;
}
inline uint infoStart() { return sizeof(abbreviations); }
inline uint lineStart(DebugLayout d) { return infoStart() + d.infoBytes; }
inline uint rangeStart(DebugLayout d) { return lineStart(d) + d.lineBytes; }
inline uint totalSize(DebugLayout d) { return rangeStart(d) + 16 * (d.ranges + 1); }

// ARM64_RELOC_UNSIGNED, local section ordinal, 8-byte address. Relocations
// within a section are ordered by descending byte offset.
inline void relocate(DEV uint *out, uint count, uint index, uint offset, uint section) {
    uint at = 2 * (count - 1 - index);
    out[at] = offset;
    out[at + 1] = 0x06000000u | section;
}

inline void section(DEV uint *sec, LIT char *name, uint base, uint header, uint offset, uint length,
                    uint reloc, uint count) {
    DEV uchar *bytes = reinterpret_cast<DEV uchar *>(sec);
    for (uint i = 0; name[i]; ++i) bytes[i] = name[i];
    for (uint i = 0; i < 7; ++i) bytes[16 + i] = "__DWARF"[i];
    sec[8] = base + offset;
    sec[10] = length;
    sec[12] = header + sec[8];
    sec[14] = count ? reloc : 0;
    sec[15] = count;
    sec[16] = 0x02000000; // S_ATTR_DEBUG
}

inline void writeRange(REF Stream &out, DEV uint *relocs, uint ranges, uint section,
                       uint start, uint size) {
    relocate(relocs, 2 * ranges, out.size / 8, out.size, section);
    out.address(start);
    relocate(relocs, 2 * ranges, out.size / 8, out.size, section);
    out.address(start + size);
}

inline void writeUnit(DEV uint *out, DEV uint *sec, Unit u, DebugLayout d, SourceIndex s,
                      DEV const uchar *names, DEV const CustomSection *sections, uint header,
                      uint custom, uint firstSection, uint base, uint reloc) {
    DEV uchar *data = reinterpret_cast<DEV uchar *>(out) + header + base;
    section(sec, "__debug_abbrev", base, header, 0, sizeof(abbreviations), 0, 0);
    uint infoRelocs = d.functions + d.sites;
    section(sec + 20, "__debug_info", base, header, infoStart(), d.infoBytes, reloc, infoRelocs);
    section(sec + 40, "__debug_line", base, header, lineStart(d), d.lineBytes,
            reloc + 8 * infoRelocs, d.functions);
    section(sec + 60, "__debug_ranges", base, header, rangeStart(d), 16 * (d.ranges + 1),
            reloc + 8 * (infoRelocs + d.functions), 2 * d.ranges);
    for (uint i = 0; i < sizeof(abbreviations); ++i) data[i] = abbreviations[i];

    Stream info = {data + infoStart(), 0};
    info.word(d.infoBytes - 4);
    info.byte(4); info.byte(0); info.word(0); info.byte(8);
    info.byte(1);
    for (uint i = 0; i < sizeof("cmetal"); ++i) info.byte("cmetal"[i]);
    info.byte(0x0c); info.byte(0); // DW_LANG_C99
    info.copy(names, s.mainBytes);
    info.copy(names + s.nameBytes, s.dirBytes);
    info.word(0); info.address(0); info.word(0);
    info.data[d.infoBytes - 1] = 0; // end of children

    Stream line = {data + lineStart(d), 0};
    line.word(d.lineBytes - 4); line.byte(4); line.byte(0);
    line.word(lineHeader(s) - 10);
    for (uint i = 0; i < sizeof(lineParameters); ++i) line.byte(lineParameters[i]);
    for (uint i = 0; i < s.nameBytes; ++i) {
        line.byte(names[i]);
        if (!names[i]) { line.byte(0); line.byte(0); line.byte(0); }
    }
    line.byte(0); // end of file table

    Stream ranges = {data + rangeStart(d), 0};
    DEV uint *r = out + reloc / 4 + 2 * (infoRelocs + d.functions);
    if (u.textSize) writeRange(ranges, r, d.ranges, 1, 0, u.textSize);
    for (uint i = 0; i < u.customCount; ++i) {
        CustomSection c = sections[i];
        if (codeSection(c) && c.size) writeRange(ranges, r, d.ranges, firstSection + i, custom + c.offset, c.size);
    }
    ranges.address(0); ranges.address(0);
    for (uint i = totalSize(d); i < u.debugBytes; ++i) data[i] = 0;
}

inline void writeAbstract(DEV uchar *data, uint offset, Token name, DEV const uchar *src, LineRow decl) {
    Stream info = {data + infoStart() + offset, 0};
    info.byte(4);
    info.copy(src + name.pos, name.value);
    info.byte(0);
    info.byte(1); // DW_INL_inlined
    info.word(decl.file); info.word(decl.line); info.word(decl.column);
}

inline void writeFunction(DEV uchar *data, DEV uint *relocs, DebugLayout d, Body b, uint section,
                          uint address, Token name, DEV const uchar *src, DEV const LineRow *rows,
                          DEV const LineRow *end, DEV const Body *bodies) {
    uint total = d.functions + d.sites;
    Stream info = {data + infoStart() + b.infoOffset, 0};
    info.byte(b.inlineCount ? 3 : b.originInfo ? 6 : 2);
    info.address(address);
    info.word(4 * b.words);
    if (b.originInfo) info.word(b.originInfo);
    else { info.copy(src + name.pos, name.value); info.byte(0); }
    relocate(relocs, total, b.infoIndex, b.infoOffset + 1, section);
    for (uint j = 0; j < b.inlineCount; ++j) {
        LineRow body = (end - 2 * j)[-1], call = (end - 2 * j)[-2];
        info.byte(5);
        info.word(bodies[call.pc & 65535].originInfo);
        relocate(relocs, total, b.infoIndex + 1 + j, b.infoOffset + info.size, section);
        info.address(address + 4 * body.pc);
        info.word(4 * (call.pc >> 16));
        info.word(call.file); info.word(call.line); info.word(call.column);
    }
    if (b.inlineCount) info.byte(0);
    lineProgram(data + lineStart(d) + b.lineOffset, address, rows, b.rows, b.words, end, b.inlineCount);
    relocate(relocs + 2 * total, d.functions, b.debugIndex, b.lineOffset + 3, section);
}
} // namespace dwarf
} // namespace mc
