#pragma once
#include "lexer.h"
#include "dwarf.h"

namespace mc {

// One MH_OBJECT segment. File-backed sections precede __bss, which has
// virtual addresses and symbols but occupies no space in the file.
enum : uint { HeaderBytes = 32 + 152 + 24 + 24 + 80, LabelBytes = 14 };
inline uint aligned(uint n) { return (n + 7u) & ~7u; }
// Carry the largest object boundary through the file and section layout.
// Within a section only the object requesting extra alignment needs padding.
inline uint storageBoundary(Unit u, uint n) { return alignTo(n, 8u << u.dataShift); }
inline uint storageSize(Unit u, uint n) { return alignTo(n, u.dataShift ? 16u : 8u); }
inline uint constSize(Unit u) { return u.constBytes + u.literalBytes; }
inline uint constAddr(Unit u) { return storageBoundary(u, u.textSize); }
inline uint dataAddr(Unit u) { return constAddr(u) + storageBoundary(u, constSize(u)); }
inline uint customAddr(Unit u) { return dataAddr(u) + storageBoundary(u, u.dataBytes); }
inline uint initAddr(Unit u) { return customAddr(u) + u.customBytes; }
inline uint tlvAddr(Unit u) { return initAddr(u) + storageBoundary(u, 8 * u.initCount); }
inline uint tlvDataAddr(Unit u) { return tlvAddr(u) + storageBoundary(u, 24 * u.tlvCount); }
inline uint debugAddr(Unit u) { return tlvDataAddr(u) + storageBoundary(u, u.tlvData); }
inline uint bssAddr(Unit u) { return debugAddr(u) + u.debugBytes; }
inline uint tlvBssAddr(Unit u) { return bssAddr(u) + storageBoundary(u, u.bssBytes); }
inline uint firstNamedSection(Unit u) { return 2 + uint(constSize(u) != 0) + uint(u.dataBytes != 0); }
inline uint tlvSection(Unit u) { return firstNamedSection(u) + u.customCount + uint(u.initCount != 0); }
inline uint sectionCount(Unit u) {
    return tlvSection(u) - 1 + uint(u.tlvCount != 0) + uint(u.tlvData != 0)
        + (u.debugBytes ? 4 : 0) + uint(u.bssBytes != 0) + uint(u.tlvBss != 0);
}
inline uint commandEnd(Unit u) { return HeaderBytes + (sectionCount(u) - 1) * 80; }
inline uint headerBytes(Unit u) { return storageBoundary(u, commandEnd(u)); }
inline uint relocStart(Unit u) { return headerBytes(u) + bssAddr(u); }
inline uint dataRelocStart(Unit u) { return relocStart(u) + 8 * u.relocCount; }
inline uint customRelocStart(Unit u) { return dataRelocStart(u) + 8 * u.dataRelocs; }
inline uint initRelocStart(Unit u) { return customRelocStart(u) + 8 * u.customRelocs; }
inline uint tlvRelocStart(Unit u) { return initRelocStart(u) + 8 * u.initCount; }
inline uint tlvDataRelocStart(Unit u) { return tlvRelocStart(u) + 16 * u.tlvCount; }
inline uint debugRelocStart(Unit u) { return tlvDataRelocStart(u) + 8 * u.tlvRelocs; }
inline uint symbolStart(Unit u) { return debugRelocStart(u) + 8 * u.debugRelocs; }
inline uint stringStart(Unit u) { return symbolStart(u) + 16 * u.symbolCount; }

inline uint debugBudget(SourceIndex s, uint size) {
    // Section descriptors, fixed headers, one range with two relocations
    // per code section, filenames, function names and per-function records.
    // An inlined leaf may also have an out-of-line instance. The name
    // appears only once. Variable records are bounded separately below.
    return aligned(512 + 32 * (MaxCustomSections + 1) + s.mainBytes + s.dirBytes + s.nameBytes
                   + 3 * (s.count + s.virtualFiles) + size + 96 * functionLimit(size));
}
inline uint objectCapacity(Unit u) {
    // Text can use two relocations per token. A GNU initializer can
    // repeat a pointer, adding one relocation per eight data bytes.
    // Each literal takes at least two source bytes. Each private label
    // for a weak definition or a TLS template also has a declarator.
    // A TLS name token covers two descriptor relocations.
    uint labels = u.size / 2;
    // Reserve ordinary 16-byte section padding up front. Extended gaps
    // use the available file budget, checked before any writes in finishLayout.
    // A wide string can expand each source byte into a four-byte unit.
    // Its prefix and quotes cover the terminator and alignment allowance.
    // Four compiler-rt imports, an initializer section with up to eight
    // padding bytes and two extra runtime imports for finalizers.
    // Up to three TLS sections, eight bytes of padding and a bootstrap import.
    return HeaderBytes + 240 + 32 + 4 * 26 + aligned(88 + 2 * 30) + 280 + 92 * MaxCustomSections
        + aligned(4 * u.codeCapacity) + aligned(4 * u.size)
        + 16 * u.initCount + 64 * u.finalizers
        + (1 + u.gnu) * fileDataLimit(u.size)
        + 16 * u.tokens + 16 * (u.symbols + labels)
        + aligned(1 + u.size + 9 * u.symbols + LabelBytes * labels)
        // Each token can contribute a line row. A pair reserved by
        // a call can also add a 29-byte DIE and an 8-byte relocation.
        + (u.debugBudget ? u.debugBudget + 48 * u.tokens : 0);
}

inline uint objectWords(uint n, uint tokens, uint gnu, uint debug) {
    Unit bound = {};
    bound.gnu = gnu;
    bound.debugBudget = debug;
    bound.size = n;
    bound.tokens = tokens;
    bound.symbols = symbolLimit(n);
    // Includes declaration tokens outside the body. The name and
    // parentheses of each void hook alone reserve 3 * 8 * 4 bytes,
    // covering two pointers with relocations and a registration stub.
    bound.codeCapacity = codeBound(tokens, functionLimit(n));
    return objectCapacity(bound) / 4;
}

// The first four IDs encode the operation and complex precision bits.
// The rest implement Darwin destructor registration and thread-local storage.
LIT char helperNames[HelperCount][16] = {
    "___mulsc3", "___muldc3", "___divsc3", "___divdc3", "___cxa_atexit", "___dso_handle", "__tlv_bootstrap"
};
inline uint helperBytes(uint id) { return id < AtExitHelper ? 10 : id == ThreadHelper ? 16 : 14; }

// Bind to existing symbol table entries before adding implicit imports.
// A source may also refer to a helper through an assembler label.
MC_NOINLINE inline void reserveHelpers(REF Unit &u, DEV const Symbol *fs, DEV const Body *bodies,
                           DEV const Token *ts, DEV const uchar *src) {
    if (u.finalizers) u.runtimeHelpers |= (1u << AtExitHelper) | (1u << DSOHelper);
    for (uint i = 0; u.runtimeHelpers && i < u.symbols; ++i) {
        if (!bodies[i].used || fs[i].local) continue;
        uint label = fs[i].attrs.label;
        Token name = label ? attributeName(ts[label]) : linkName(ts[fs[i].name]);
        if (!name.value || src[name.pos] != '_') continue;
        uint skip = uint(!label);
        for (uint id = 0; id < HelperCount; ++id) {
            if (!(u.runtimeHelpers & (1u << id)) || name.value + skip + 1 != helperBytes(id)) continue;
            if (matches(src + name.pos, name.value, helperNames[id] + skip)) {
                u.helperSymbols[id] = bodies[i].symbol;
                u.runtimeHelpers &= ~(1u << id);
                break;
            }
        }
    }
    for (uint id = 0; id < HelperCount; ++id) {
        if (!(u.runtimeHelpers & (1u << id))) continue;
        u.helperSymbols[id] = u.symbolCount++;
        u.stringSize += helperBytes(id);
    }
}

inline void threadSection(DEV uint *sec, LIT char *name, uint kind, uint addr, uint size,
                          uint start, uint alignment, uint relocs, uint relocOffset) {
    DEV uchar *bytes = reinterpret_cast<DEV uchar *>(sec);
    for (uint j = 0; name[j]; ++j) bytes[j] = name[j];
    sec[4] = 0x41445f5fu; sec[5] = 0x4154u; // __DATA
    sec[8] = addr;
    sec[10] = size;
    sec[12] = kind == 0x12 ? 0 : start + addr;
    sec[13] = alignment;
    sec[14] = relocs ? relocOffset : 0;
    sec[15] = relocs;
    sec[16] = kind;
}

MC_NOINLINE inline void header(DEV uint *out, Unit u, uint locals, uint exports, DEV const CustomSection *sections,
                   DebugLayout debug, SourceIndex sources, DEV const uchar *names) {
    uint start = headerBytes(u);
    for (uint i = 0; i < start / 4; ++i) out[i] = 0;
    out[0] = 0xfeedfacfu;
    out[1] = 0x0100000cu; // CPU_TYPE_ARM64
    out[3] = 1;           // MH_OBJECT
    out[4] = 4;
    out[5] = commandEnd(u) - 32;
    if (u.subsections) out[6] = 0x2000u; // MH_SUBSECTIONS_VIA_SYMBOLS

    DEV uint *seg = out + 8;
    seg[0] = 0x19;
    seg[1] = 72 + sectionCount(u) * 80;
    seg[8] = tlvBssAddr(u) + u.tlvBss;
    seg[10] = start;
    seg[12] = bssAddr(u);
    seg[14] = seg[15] = 7;
    seg[16] = sectionCount(u);

    DEV uint *sec = seg + 18;
    sec[0] = 0x65745f5f; sec[1] = 0x7478; // __text
    sec[4] = 0x45545f5f; sec[5] = 0x5458; // __TEXT
    sec[10] = u.textSize;
    sec[12] = start;
    sec[13] = 2;
    sec[14] = u.relocCount ? relocStart(u) : 0;
    sec[15] = u.relocCount;
    sec[16] = 0x80000400u;

    DEV uint *version = sec + 20;
    if (constSize(u)) {
        DEV uint *data = version;
        data[0] = 0x6f635f5fu; data[1] = 0x74736eu; // __const
        data[4] = sec[4]; data[5] = sec[5];
        data[8] = constAddr(u);
        data[10] = constSize(u);
        data[12] = start + constAddr(u);
        data[13] = 3 + u.dataShift;
        version += 20;
    }
    if (u.dataBytes) {
        DEV uint *data = version;
        data[0] = 0x61645f5fu; data[1] = 0x6174u; // __data
        data[4] = 0x41445f5fu; data[5] = 0x4154u; // __DATA
        data[8] = dataAddr(u);
        data[10] = u.dataBytes;
        data[12] = start + dataAddr(u);
        data[13] = 3 + u.dataShift;
        data[14] = u.dataRelocs ? dataRelocStart(u) : 0;
        data[15] = u.dataRelocs;
        version += 20;
    }
    for (uint j = 0; j < u.customCount; ++j) {
        CustomSection s = sections[j];
        DEV uint *data = version;
        for (uint k = 0; k < 4; ++k) data[k] = s.name[k];
        if (s.segment == SegmentText) {
            data[4] = sec[4]; data[5] = sec[5];
        } else {
            data[4] = 0x41445f5fu;
            data[5] = s.segment == SegmentData ? 0x4154u : 0x435f4154u;
            if (s.segment == SegmentConst) data[6] = 0x54534e4fu; // __DATA_CONST
        }
        data[8] = customAddr(u) + s.offset;
        data[10] = s.size;
        data[12] = start + data[8];
        data[13] = alignmentShift(s.alignment);
        data[14] = s.relocs ? customRelocStart(u) + 8 * s.firstReloc : 0;
        data[15] = s.relocs;
        if (codeSection(s)) data[16] = 0x80000400u;
        uint end = j + 1 == u.customCount ? u.customBytes : sections[j + 1].offset;
        for (uint k = s.size; k < end - s.offset; k += 4) out[(data[12] + k) / 4] = 0;
        version += 20;
    }
    if (u.initCount) {
        DEV uint *data = version;
        DEV uchar *name = reinterpret_cast<DEV uchar *>(data);
        for (uint j = 0; j < sizeof("__mod_init_func"); ++j) name[j] = "__mod_init_func"[j];
        data[4] = 0x41445f5fu; data[5] = 0x4154u; // __DATA
        data[8] = initAddr(u);
        data[10] = 8 * u.initCount;
        data[12] = start + data[8];
        data[13] = 3;
        data[14] = initRelocStart(u);
        data[15] = u.initCount;
        data[16] = 9; // S_MOD_INIT_FUNC_POINTERS
        for (uint k = data[8] + data[10]; k < tlvAddr(u); k += 4) out[(start + k) / 4] = 0;
        version += 20;
    }
    if (u.tlvCount) {
        threadSection(version, "__thread_vars", 0x13, tlvAddr(u), 24 * u.tlvCount, start, 3,
                      2 * u.tlvCount, tlvRelocStart(u));
        for (uint k = tlvAddr(u) + 24 * u.tlvCount; k < tlvDataAddr(u); k += 4) out[(start + k) / 4] = 0;
        version += 20;
    }
    if (u.tlvData) {
        threadSection(version, "__thread_data", 0x11, tlvDataAddr(u), u.tlvData, start, u.dataShift ? 4 : 3,
                      u.tlvRelocs, tlvDataRelocStart(u));
        version += 20;
    }
    if (u.debugBytes) {
        dwarf::writeUnit(out, version, u, debug, sources, names + sources.names, sections, start,
                         customAddr(u), firstNamedSection(u), debugAddr(u), debugRelocStart(u));
        version += 80;
    }
    if (u.bssBytes) {
        DEV uint *data = version;
        data[0] = 0x73625f5fu; data[1] = 0x73u; // __bss
        data[4] = 0x41445f5fu; data[5] = 0x4154u;
        data[8] = bssAddr(u);
        data[10] = u.bssBytes;
        data[13] = 3 + u.dataShift;
        data[16] = 1; // S_ZEROFILL
        version += 20;
    }
    if (u.tlvBss) {
        threadSection(version, "__thread_bss", 0x12, tlvBssAddr(u), u.tlvBss, start, u.dataShift ? 4 : 3, 0, 0);
        version += 20;
    }
    version[0] = 0x32;
    version[1] = 24;
    version[2] = 1;
    version[3] = 13 << 16;

    DEV uint *sym = version + 6;
    sym[0] = 2;
    sym[1] = 24;
    sym[2] = symbolStart(u);
    sym[3] = u.symbolCount;
    sym[4] = stringStart(u);
    sym[5] = aligned(u.stringSize);
    DEV uint *dyn = sym + 6;
    dyn[0] = 0xb;
    dyn[1] = 80;
    dyn[3] = dyn[4] = locals;
    dyn[5] = exports;
    dyn[6] = locals + exports;
    dyn[7] = u.symbolCount - locals - exports;

    DEV uchar *bytes = reinterpret_cast<DEV uchar *>(out);
    for (uint i = u.textSize; i < constAddr(u); ++i) bytes[start + i] = 0;
    for (uint i = constAddr(u) + constSize(u); i < dataAddr(u); ++i) bytes[start + i] = 0;
    for (uint i = dataAddr(u) + u.dataBytes; i < customAddr(u); ++i) bytes[start + i] = 0;
    for (uint i = tlvDataAddr(u) + u.tlvData; i < debugAddr(u); ++i) bytes[start + i] = 0;
    bytes[stringStart(u)] = 0;
    for (uint i = stringStart(u) + u.stringSize; i < u.objectSize; ++i) bytes[i] = 0;
    uint nameOffset = u.stringSize;
    for (uint n = HelperCount; n; --n) {
        uint id = n - 1;
        if (!(u.runtimeHelpers & (1u << id))) continue;
        DEV uint *entry = out + symbolStart(u) / 4 + 4 * u.helperSymbols[id];
        nameOffset -= helperBytes(id);
        entry[0] = nameOffset;
        entry[1] = 1; // N_UNDF | N_EXT
        entry[2] = entry[3] = 0;
        for (uint j = 0; j < helperBytes(id); ++j)
            bytes[stringStart(u) + nameOffset + j] = helperNames[id][j];
    }
}

inline void importSymbol(REF Unit &u, DEV const Symbol *fs, DEV Body *bodies,
                         DEV const Token *ts, uint target) {
    if (definedHere(fs[target]) || bodies[target].used) return;
    bodies[target].used = 1;
    bodies[target].symbol = u.symbolCount++;
    bodies[target].stringOffset = u.stringSize;
    u.stringSize += linkerBytes(fs[target], ts);
}

// The packing worker owns the bytes before its symbol as well as the
// symbol itself. Record their combined size in the object's storage count.
inline uint reserveStorage(DEV Body &b, uint start, uint size, uint alignment) {
    b.dataOffset = alignment > 16 ? alignTo(start, alignment) : start;
    b.arrayBytes = b.dataOffset - start + size;
    return b.dataOffset + size;
}

inline bool reserveData(REF Unit &u, Symbol f, DEV Body &b, DEV const Token *ts,
                        DEV Initial *initials, DEV CustomSection *sections, REF uint &namedBytes,
                        DEV const Op *ir, DEV const Symbol *fs) {
    bool zero = true;
    uint relocs = 0;
    for (uint j = 0; j < b.initialCount; ++j) {
        Initial entry = initials[f.initialBase + j];
        if (!(entry.target & LiteralFlag) && (entry.high & LabelFixup)) {
            // Addresses use the ordinary function relocation with a byte
            // addend. Differences have no relocation and may remain const.
            DEV const Op *body = ir + fs[entry.target].irBase;
            uint from = entry.high & ~LabelFixup;
            uint offset = body[entry.value].pc;
            entry.value = 4 * (from ? offset - body[from - 1].pc : offset);
            entry.high = from && (entry.value >> 31) ? None : 0;
            if (from) entry.target = None;
            initials[f.initialBase + j] = entry;
        }
        if (entry.value || entry.high || entry.target != None) zero = false;
        if (entry.target == None) continue;
        // Apple ld requires naturally aligned pointers with chained
        // fixups. Each object starts aligned, but a packed member or
        // array stride can misalign a pointer within that object.
        if (entry.offset & 7) u.unalignedFixups = 1;
        relocs += entry.copies;
        if ((entry.target & LiteralFlag) && entry.target != FunctionNameTarget && !entry.high) {
            uint at = entry.target & ~LiteralFlag;
            ++b.literals;
            uint width = stringWidth(ts[at]);
            b.literalBytes += width * stringExtent(ts, at) + width - 1;
        }
    }
    uint bytes = storageSize(u, storageBytes(f)), alignment = f.attrs.alignment.bytes;
    if (f.attrs.flags & ThreadStorage) {
        // An object has no text. Use its text offset for the descriptor
        // and its data offset for the template copied by the runtime.
        b.textOffset = 24 * u.tlvCount++;
        if (zero) {
            b.section = ZeroFill;
            u.tlvBss = reserveStorage(b, u.tlvBss, bytes, alignment);
        } else {
            b.section = Writable;
            b.firstReloc = u.tlvRelocs;
            u.tlvData = reserveStorage(b, u.tlvData, bytes, alignment);
            u.tlvRelocs += relocs;
        }
    } else if (f.attrs.section) {
        // Named zeroes need file bytes as well. There is no implicit
        // zerofill companion for an arbitrary user section.
        DEV CustomSection &s = sections[f.attrs.section - 1];
        b.section = Writable;
        b.firstReloc = s.relocs;
        if (alignment > s.alignment) s.alignment = alignment;
        s.size = reserveStorage(b, s.size, bytes, alignment);
        s.relocs += relocs;
        namedBytes += b.arrayBytes;
    } else if (isConst(f.type) && !isVolatile(f.type) && !relocs) {
        b.section = ReadOnly;
        u.constBytes = reserveStorage(b, u.constBytes, bytes, alignment);
    } else if (zero) {
        b.section = ZeroFill;
        u.bssBytes = reserveStorage(b, u.bssBytes, bytes, alignment);
    } else {
        b.section = Writable;
        b.firstReloc = u.dataRelocs;
        u.dataBytes = reserveStorage(b, u.dataBytes, bytes, alignment);
        u.dataRelocs += relocs;
    }
    return u.constBytes + u.dataBytes + namedBytes + 24 * u.tlvCount + u.tlvData <= fileDataLimit(u.size)
        && u.bssBytes + u.tlvBss <= MaxStaticBytes;
}

// Sort the initializer list in its own section before replacing the
// keys with relocated pointers. Equal priorities follow definition
// order, including forward declarations. Finalizers register after
// constructors of the same priority and run in reverse at unload.
enum : uint { RegisterFinalizer = 1u << 15, HookIndex = RegisterFinalizer - 1 };
static_assert(MaxSymbols <= RegisterFinalizer, "hook key needs a free registration bit");
inline bool laterHook(DEV const Symbol *fs, uint a, uint b) {
    return (a >> 15) == (b >> 15) ? fs[a & HookIndex].begin > fs[b & HookIndex].begin : a > b;
}

inline void siftHooks(DEV const Symbol *fs, DEV uint *keys, uint root, uint count) {
    uint value = keys[root];
    while (2 * root + 1 < count) {
        uint child = 2 * root + 1;
        if (child + 1 < count && laterHook(fs, keys[child + 1], keys[child])) ++child;
        if (!laterHook(fs, keys[child], value)) break;
        keys[root] = keys[child];
        root = child;
    }
    keys[root] = value;
}

MC_NOINLINE inline void writeHooks(Unit u, DEV const Symbol *fs, DEV const Body *bodies, DEV uint *out) {
    DEV uint *keys = out + (headerBytes(u) + initAddr(u)) / 4;
    uint count = 0;
    for (uint i = 0; i < u.symbols; ++i) {
        DEV const Symbol &f = fs[i];
        if (!(f.attrs.flags & AttrHook) || !definedHere(f)) continue;
        if (f.attrs.initPriority) keys[count++] = (f.attrs.initPriority << 16) | i;
        if (f.attrs.finiPriority) keys[count++] = (f.attrs.finiPriority << 16) | RegisterFinalizer | i;
    }
    for (uint j = count / 2; j; --j) siftHooks(fs, keys, j - 1, count);
    for (uint j = count; j > 1; --j) {
        uint last = keys[j - 1];
        keys[j - 1] = keys[0];
        keys[0] = last;
        siftHooks(fs, keys, 0, j - 1);
    }
    DEV uint *relocs = out + initRelocStart(u) / 4;
    for (uint j = 0; j < count; ++j) {
        uint key = keys[j];
        DEV const Body &b = bodies[key & HookIndex];
        uint symbol = key & RegisterFinalizer ? b.firstLiteral + b.literals : b.symbol;
        keys[j] = keys[count + j] = 0;
        uint r = 2 * (count - 1 - j);
        relocs[r] = 8 * j;
        relocs[r + 1] = 0x0e000000u | symbol;
    }
}

inline void finishLayout(DEV Unit *unit, Unit u, DEV const CustomSection *sections,
                         DebugLayout debug, SourceIndex sources, DEV const uchar *names,
                         DEV const Symbol *fs, DEV const Body *bodies, DEV uint *out) {
    u.objectSize = stringStart(u) + aligned(u.stringSize);
    if (u.objectSize > objectCapacity(u)) { unit->diag = Diagnostic{Capacity, 0}; return; }
    header(out, u, u.localCount + u.labelCount, u.definitions + u.objects - u.localCount, sections,
           debug, sources, names);
    if (u.initCount) writeHooks(u, fs, bodies, out);
    *unit = u;
}

#ifdef __METAL_VERSION__
// One SIMD group owns a large single file. With only defined routines,
// no literal data and no relocations, the layout is a set of prefix
// sums. Check the entire file before writing any offsets so the general
// path can still issue diagnostics and handle all other object shapes.
inline bool layoutRoutines(DEV File &file, DEV const Symbol *fs, DEV Body *bodies,
                           DEV const Token *ts, DEV uint *out, DEV const uchar *names,
                           uint lane, uint width) {
    Unit u = file.unit;
    if (u.symbols < width || u.symbols != u.definitions || u.objects || u.debugBudget ||
        u.subsections || u.customCount || u.runtimeHelpers) return false;
    bool ok = true;
    for (uint i = lane; i < u.symbols; i += width) {
        DEV const Body &b = bodies[i];
        DEV const Symbol &f = fs[i];
        if (b.diag.error || !b.used || b.relocs || b.literals || b.functionName ||
            f.storage || f.attrs.flags || f.attrs.section || f.attrs.alias || !f.begin)
            ok = false;
    }
    if (!metal::simd_all(ok)) return false;

    uint locals = 0, strings = 1, text = 0;
    uint calls = 0, tail = 0, folds = 0, dead = 0;
    for (uint base = 0; base < u.symbols; base += width) {
        uint i = base + lane;
        uint local = 0, bytes = 0, code = 0;
        if (i < u.symbols) {
            DEV const Body &b = bodies[i];
            local = fs[i].local;
            bytes = linkerBytes(fs[i], ts);
            code = 4 * b.words;
            calls += b.calls;
            tail += b.tailCalls;
            folds += b.folds;
            dead += b.deadStores;
        }
        uint prior = locals + metal::simd_prefix_exclusive_sum(local);
        uint stringOffset = strings + metal::simd_prefix_exclusive_sum(bytes);
        uint textOffset = text + metal::simd_prefix_exclusive_sum(code);
        if (i < u.symbols) {
            DEV Body &b = bodies[i];
            b.symbol = local ? prior : u.localCount + i - prior;
            b.stringOffset = stringOffset;
            b.textOffset = textOffset;
            b.firstLiteral = b.literalOffset = b.firstReloc = b.originInfo = 0;
        }
        locals += metal::simd_sum(local);
        strings += metal::simd_sum(bytes);
        text += metal::simd_sum(code);
    }
    u.symbolCount = u.symbols;
    u.stringSize = strings;
    u.textSize = text;
    u.calls += metal::simd_sum(calls);
    u.tailCalls += metal::simd_sum(tail);
    u.folds += metal::simd_sum(folds);
    u.deadStores += metal::simd_sum(dead);
    metal::simdgroup_barrier(metal::mem_flags::mem_device);
    if (!lane) finishLayout(&file.unit, u, file.sections, DebugLayout{}, file.sources, names, fs, bodies, out);
    return true;
}
#endif

inline void layout(DEV Unit *unit, DEV const Symbol *fs, DEV Body *bodies,
                   DEV const Token *ts, DEV const Reloc *relocs, DEV uint *out,
                   DEV Initial *initials, DEV CustomSection *sections,
                   DEV DebugLayout &result, SourceIndex sources, DEV const uchar *names, DEV const uchar *src,
                   DEV const Op *ir) {
    Unit u = *unit;
    DebugLayout debug = {};
    if (u.debugBudget) {
        debug.infoBytes = dwarf::infoHeader(sources);
        debug.lineBytes = dwarf::lineHeader(sources);
    }
    uint namedBytes = 0;
    // Do not read initializer records until every owning parser succeeded.
    for (uint i = 0; i < u.symbols; ++i) {
        Diagnostic d = bodies[i].diag;
        if (d.error && (!u.diag.error || d.pos < u.diag.pos)) u.diag = d;
        // A block static's final type is available only after its body.
        uint alignment = fs[i].attrs.alignment.bytes;
        if (alignment > 16 && (fs[i].attrs.flags & ThreadStorage)) {
            unit->diag = issue(ts[fs[i].name], ThreadAlignment);
            return;
        }
        if (alignment > (8u << u.dataShift) && fs[i].storage && definedHere(fs[i]))
            u.dataShift = alignmentShift(alignment) - 3;
        // Block statics can be the only reference to the enclosing name.
        // Transfer their requests here, after all initializer workers finish.
        if (bodies[i].used && fs[i].block && bodies[i].functionName) {
            bodies[fs[i].owner].functionName = 1;
            bodies[i].functionName = 0;
        }
    }
    if (u.diag.error) { unit->diag = u.diag; return; }
    for (uint i = 0; i < u.symbols; ++i) {
        DEV const Symbol &f = fs[i];
        // Inline-only definitions can still become imports below.
        // Allocate all abstract origins first so callers can refer to
        // them in source order, even across a forward declaration.
        uint origin = 0;
        if (u.debugBudget && bodies[i].originInfo) {
            origin = debug.infoBytes;
            debug.infoBytes += ts[f.name].value + 15;
        }
        if (!bodies[i].used) bodies[i] = Body{};
        bodies[i].originInfo = origin;
        if (!bodies[i].used) continue;
        if (bodies[i].functionName) {
            ++bodies[i].literals;
            bodies[i].literalBytes += ts[f.name].value + 1;
        }
        if (f.storage && definedHere(f) && !f.attrs.alias) {
            if (!reserveData(u, f, bodies[i], ts, initials, sections, namedBytes, ir, fs)) {
                unit->diag = Diagnostic{StaticLimit, ts[f.name].pos};
                return;
            }
            if (f.attrs.section && sections[f.attrs.section - 1].segment == SegmentText &&
                sections[f.attrs.section - 1].relocs) {
                unit->diag = issue(ts[f.name], BadSection);
                return;
            }
        }
        u.labelCount += bodies[i].literals + uint((f.attrs.flags & (WeakBody | ThreadStorage)) != 0);
        if (f.attrs.flags & AttrHook) {
            u.initCount += uint(f.attrs.initPriority != 0) + uint(f.attrs.finiPriority != 0);
            u.finalizers += uint(f.attrs.finiPriority != 0);
            u.labelCount += uint(f.attrs.finiPriority != 0);
        }
    }
    uint nextLabel = 0, nextLocal = u.labelCount, nextExport = nextLocal + u.localCount;
    u.symbolCount = u.definitions + u.objects + u.labelCount;
    u.stringSize = 1 + LabelBytes * u.labelCount;
    for (uint i = 0; i < u.symbols; ++i) {
        DEV const Symbol &f = fs[i];
        if (!bodies[i].used || !definedHere(f)) continue;
        DEV Body &b = bodies[i];
        b.symbol = f.local ? nextLocal++ : nextExport++;
        b.stringOffset = u.stringSize;
        u.stringSize += linkerBytes(f, ts) + (f.block || ts[f.name].kind == StaticCompound ? 7 : 0);
        b.firstLiteral = nextLabel;
        b.literalOffset = u.literalBytes;
        nextLabel += b.literals + uint(f.attrs.finiPriority != 0) + uint((f.attrs.flags & (WeakBody | ThreadStorage)) != 0);
        u.literalBytes += b.literalBytes;
        if (f.attrs.alias) continue;
        if (f.storage) {
            for (uint j = 0; j < b.initialCount; ++j) {
                uint target = initials[f.initialBase + j].target;
                if (!(target & LiteralFlag)) importSymbol(u, fs, bodies, ts, target);
            }
            continue;
        }
        if (u.debugBudget && b.words) dwarf::reserveFunction(debug, b, ts[f.name].value);
        u.calls += b.calls;
        u.tailCalls += b.tailCalls;
        u.folds += b.folds;
        u.deadStores += b.deadStores;
        // A finalizer needs a six-instruction registration routine.
        // Give it a separate local label just beyond the original body.
        uint size = 4 * b.words + (f.attrs.finiPriority ? 24 : 0);
        uint count = f.attrs.finiPriority ? 5 : 0;
        for (uint j = 0; j < b.relocs; ++j) {
            uint target = relocs[codeStart(f) + j].target;
            count += (target & (LiteralFlag | ObjectFlag)) ? 2 : 1;
            if (target & RuntimeFlag) u.runtimeHelpers |= 1u << (target & 3);
            else if (!(target & LiteralFlag)) importSymbol(u, fs, bodies, ts, target & ~ObjectFlag);
        }
        if (f.attrs.section) {
            DEV CustomSection &s = sections[f.attrs.section - 1];
            b.textOffset = s.size;
            b.firstReloc = s.relocs;
            s.size += size;
            s.relocs += count;
        } else {
            b.textOffset = u.textSize;
            b.firstReloc = u.relocCount;
            u.textSize += size;
            u.relocCount += count;
        }
    }
    for (uint j = 0; j < u.customCount; ++j) {
        DEV CustomSection &s = sections[j];
        // A page-aligned object does not force a page of padding for
        // every unrelated named section in the same file.
        if (s.alignment == 8 && u.dataShift) s.alignment = 16;
        s.offset = alignTo(u.customBytes, s.alignment);
        s.firstReloc = u.customRelocs;
        if (codeSection(s) && s.size) ++debug.ranges;
        u.customBytes = s.offset + storageSize(u, s.size);
        u.customRelocs += s.relocs;
    }
    u.customBytes = storageBoundary(u, u.customBytes);
    if (debug.functions) {
        debug.ranges += uint(u.textSize != 0);
        ++debug.infoBytes; // end of CU children
        u.debugBytes = storageBoundary(u, dwarf::totalSize(debug));
        u.debugRelocs = 2 * (debug.functions + debug.ranges) + debug.sites;
        result = debug;
    }
    if (u.tlvCount) u.runtimeHelpers |= 1u << ThreadHelper;
    if (u.runtimeHelpers || u.finalizers) reserveHelpers(u, fs, bodies, ts, src);
    finishLayout(unit, u, sections, debug, sources, names, fs, bodies, out);
}

inline uint packString(DEV const uchar *src, uint size, Token t, DEV uchar *data, uint dst) {
    uint i = stringStartByte(src, t.pos), end = dst + t.value * stringWidth(t);
    while (dst < end) {
        uint unit = 0;
        if (!readLiteral(src, i, size, t.numberType, unit)) return dst;
        uint n = encodedBytes(unit, t.numberType);
        for (uint j = 0; j < n; ++j) data[dst++] = uchar(unit >> (8 * j));
    }
    return dst;
}

inline void packLabel(Unit u, DEV uint *out, uint symbol, uint section, uint address, LIT char *prefix) {
    uint name = 1 + LabelBytes * symbol;
    DEV uint *sym = out + symbolStart(u) / 4 + symbol * 4;
    sym[0] = name;
    sym[1] = (section << 8) | 0xeu; // local N_SECT
    sym[2] = address;
    sym[3] = 0;
    DEV uchar *bytes = reinterpret_cast<DEV uchar *>(out);
    DEV uchar *label = bytes + stringStart(u) + name;
    for (uint j = 0; j < 7; ++j) label[j] = prefix[j];
    for (uint j = 0; j < 6; ++j) label[7 + j] = "0123456789abcdef"[(symbol >> (20 - 4 * j)) & 15];
    label[13] = 0;
}

inline uint packLiteral(Unit u, DEV const uchar *src, DEV const Token *ts, DEV uint *out,
                        uint first, uint symbol, uint offset) {
    DEV uchar *bytes = reinterpret_cast<DEV uchar *>(out);
    DEV uchar *data = bytes + headerBytes(u) + constAddr(u) + u.constBytes;
    uint width = ts[first].kind == StringToken ? stringWidth(ts[first]) : 1;
    // Each worker knows its byte count before it knows the final offset.
    // Split the alignment allowance between the two ends of the literal.
    uint pad = (0u - offset) & (width - 1);
    for (uint j = 0; j < pad; ++j) data[offset++] = 0;
    packLabel(u, out, symbol, 2, constAddr(u) + u.constBytes + offset, "l_.str.");
    if (ts[first].kind == Ident) {
        Token t = ts[first];
        for (uint j = 0; j < t.value; ++j) data[offset++] = src[t.pos + j];
    } else do {
        offset = packString(src, u.size, ts[first++], data, offset);
    } while (ts[first].kind == StringToken);
    for (uint j = pad; j < 2 * width - 1; ++j) data[offset++] = 0;
    return offset;
}

inline void packStorage(Unit u, Symbol f, Body b, DEV const uchar *src, DEV const Token *ts,
                        DEV const Body *bodies, DEV const Initial *initials, DEV uint *out,
                        DEV const CustomSection *sections) {
    uint base = b.section == ReadOnly ? constAddr(u) : dataAddr(u);
    uint relocBase = dataRelocStart(u), relocCount = u.dataRelocs;
    if (f.attrs.flags & ThreadStorage) {
        base = tlvDataAddr(u);
        relocBase = tlvDataRelocStart(u);
        relocCount = u.tlvRelocs;
    } else if (f.attrs.section) {
        CustomSection s = sections[f.attrs.section - 1];
        base = customAddr(u) + s.offset;
        relocBase = customRelocStart(u) + 8 * s.firstReloc;
        relocCount = s.relocs;
    }
    DEV uchar *data = reinterpret_cast<DEV uchar *>(out) + headerBytes(u) + base + b.dataOffset;
    uint size = storageBytes(f);
    DEV uchar *first = data - (b.arrayBytes - storageSize(u, size));
    for (uint k = 0; k < b.arrayBytes; ++k) first[k] = 0;
    if (!f.init) return;
    uint next = b.firstReloc, literal = b.firstLiteral, offset = b.literalOffset;
    for (uint j = 0; j < b.initialCount; ++j) {
        Initial entry = initials[f.initialBase + j];
        if (bitPlace(entry.width)) {
            uint shift = entry.width & 7, width = fieldWidth(entry.width);
            U64 mask = (~U64(0) >> (64 - width)) << shift;
            U64 value = (U64(entry.high) << 32) | entry.value;
            U64 bits = (value << shift) & mask;
            uint bytes = fieldBytes(entry.width);
            // A packed 64-bit field can extend into a ninth byte.
            if (bytes == 9) {
                uint tail = (1u << (shift + width - 64)) - 1;
                uint at = entry.offset + 8;
                data[at] = uchar((data[at] & ~tail) | (uint(value >> (64 - shift)) & tail));
                bytes = 8;
            }
            for (uint k = 0; k < bytes; ++k) {
                uint at = entry.offset + k;
                data[at] = uchar((data[at] & ~uint(mask >> (k * 8))) | uint(bits >> (k * 8)));
            }
            continue;
        }
        if (!entry.width) {
            // A character array owns its bytes. Its terminator and remaining
            // elements have already been zeroed, including the padding.
            uint at = entry.value, dst = entry.offset;
            while (ts[at].kind == StringToken)
                dst = packString(src, u.size, ts[at++], data, dst);
            continue;
        }
        uint target = None;
        if (entry.target != None) {
            if (entry.target == FunctionNameTarget) target = bodies[f.owner].firstLiteral;
            else if (entry.target & LiteralFlag) {
                if (entry.high) target = b.firstLiteral + entry.high - 1;
                else {
                    target = literal++;
                    offset = packLiteral(u, src, ts, out, entry.target & ~LiteralFlag, target, offset);
                }
                entry.high = 0;
            } else target = bodies[entry.target].symbol;
        }
        // The in-place addend of a pointer relocation is a byte offset.
        for (uint copy = 0; copy < entry.copies; ++copy) {
            uint dest = entry.offset + copy * entry.width;
            for (uint k = 0; k < entry.width; ++k) {
                uint word = k < 4 ? entry.value : entry.high;
                data[dest + k] = uchar(word >> (8 * (k & 3)));
            }
            if (target == None) continue;
            uint pos = relocBase / 4 + 2 * (relocCount - 1 - next++);
            out[pos] = b.dataOffset + dest;
            out[pos + 1] = 0x0e000000u | target; // ARM64_RELOC_UNSIGNED, external, 8 bytes
        }
    }
}

// Darwin arm64 registers destructors with the image handle. Tail-call
// __cxa_atexit(fn, 0, &__dso_handle) so dyld can finalize this image
// on dlclose as well as normal process exit.
inline void registration(Unit u, DEV uint *out, Body b, uint section, uint address,
                         bool got, uint relocBase, uint remaining) {
    uint offset = b.textOffset + 4 * b.words;
    address += 4 * b.words;
    packLabel(u, out, b.firstLiteral + b.literals, section, address, "l_.fin.");
    DEV uint *code = out + (headerBytes(u) + address) / 4;
    code[0] = 0x90000000u; // adrp x0, fn
    code[1] = got ? 0xf9400000u : 0x91000000u; // ldr or add
    code[2] = 0x90000002u; // adrp x2, ___dso_handle
    code[3] = 0x91000042u; // add x2, x2, #0
    code[4] = 0xd2800001u; // mov x1, #0
    code[5] = 0x14000000u; // b ___cxa_atexit
    DEV uint *r = out + relocBase / 4 + 2 * (remaining - 5);
    r[0] = offset + 20; r[1] = 0x2d000000u | u.helperSymbols[AtExitHelper];
    r[2] = offset + 12; r[3] = 0x4c000000u | u.helperSymbols[DSOHelper];
    r[4] = offset + 8;  r[5] = 0x3d000000u | u.helperSymbols[DSOHelper];
    r[6] = offset + 4;  r[7] = (got ? 0x6c000000u : 0x4c000000u) | b.symbol;
    r[8] = offset;      r[9] = (got ? 0x5d000000u : 0x3d000000u) | b.symbol;
}

inline void pack(Unit u, DEV const uchar *src, DEV const Token *ts,
                 DEV const Symbol *fs, DEV const Body *bodies, DEV const uint *code,
                 DEV const Reloc *relocs, DEV uint *out, DEV const Initial *initials, uint id,
                 DEV const CustomSection *sections, DebugLayout debug, DEV const LineRow *trace) {
    Symbol f = fs[id];
    Body b = bodies[id];
    bool defined = definedHere(f);
    if (b.originInfo) {
        DEV uchar *data = reinterpret_cast<DEV uchar *>(out) + headerBytes(u) + debugAddr(u);
        dwarf::writeAbstract(data, b.originInfo, ts[f.name], src, trace[f.name]);
    }
    if (!b.used) return;
    if (defined && f.storage && !f.attrs.alias && b.section != ZeroFill)
        packStorage(u, f, b, src, ts, bodies, initials, out, sections);
    uint base = 0, relocBase = relocStart(u), relocCount = u.relocCount;
    if (f.attrs.section) {
        CustomSection s = sections[f.attrs.section - 1];
        base = customAddr(u) + s.offset;
        relocBase = customRelocStart(u) + 8 * s.firstReloc;
        relocCount = s.relocs;
    }
    for (uint j = 0; j < b.words; ++j)
        out[(headerBytes(u) + base + b.textOffset) / 4 + j] = code[f.codeBase + j];
    uint next = b.firstReloc, literal = b.firstLiteral, offset = b.literalOffset;
    if (b.functionName) offset = packLiteral(u, src, ts, out, f.name, literal++, offset);
    for (uint j = 0; j < b.relocs; ++j) {
        Reloc r = relocs[codeStart(f) + j];
        // Darwin orders section relocations by descending instruction offset.
        uint pos = relocBase / 4 + 2 * (relocCount - 1 - next++);
        out[pos] = b.textOffset + 4 * r.word;
        if (!(r.target & (LiteralFlag | ObjectFlag))) {
            uint index = r.target & RuntimeFlag ? u.helperSymbols[r.target & 3]
                                                : bodies[r.target].symbol;
            out[pos + 1] = 0x2d000000u | index;
            continue;
        }
        uint target;
        bool got = false, tls = false;
        if (r.target == FunctionNameTarget) target = b.firstLiteral;
        else if (r.target & LiteralFlag) {
            target = literal++;
            offset = packLiteral(u, src, ts, out, r.target & ~LiteralFlag, target, offset);
        } else {
            uint object = r.target & ~ObjectFlag;
            target = bodies[object].symbol;
            got = needsGOT(fs[object]);
            tls = (fs[object].attrs.flags & ThreadStorage) != 0;
        }
        out[pos + 1] = (tls ? 0x8d000000u : got ? 0x5d000000u : 0x3d000000u) | target;
        out[pos - 2] = out[pos] + 4;
        out[pos - 1] = (tls ? 0x9c000000u : got ? 0x6c000000u : 0x4c000000u) | target;
        ++next;
    }
    // Aliases have distinct descriptors and strings, but no duplicate
    // contents. Match the section and address of the defining symbol.
    uint idOfDefinition = f.attrs.alias ? f.attrs.alias - 1 : id;
    DEV const Body &location = bodies[idOfDefinition];
    uint custom = fs[idOfDefinition].attrs.section;
    uint section = 1, address = location.textOffset;
    if (defined && (f.attrs.flags & ThreadStorage)) {
        // The public symbol names a tlv_descriptor { thunk, key, offset }.
        // ld resolves the template symbol to its per-thread offset.
        section = tlvSection(u);
        address = tlvAddr(u) + b.textOffset;
        bool zero = b.section == ZeroFill;
        uint label = b.firstLiteral + b.literals;
        packLabel(u, out, label, zero ? sectionCount(u) : section + 1,
                  (zero ? tlvBssAddr(u) : tlvDataAddr(u)) + b.dataOffset, "l_.tlv.");
        for (uint j = 0; j < 6; ++j) out[(headerBytes(u) + address) / 4 + j] = 0;
        DEV uint *r = out + tlvRelocStart(u) / 4 + 4 * (u.tlvCount - 1 - b.textOffset / 24);
        r[0] = b.textOffset + 16; r[1] = 0x0e000000u | label;
        r[2] = b.textOffset;      r[3] = 0x0e000000u | u.helperSymbols[ThreadHelper];
    } else if (custom) {
        CustomSection s = sections[custom - 1];
        section = firstNamedSection(u) + custom - 1;
        address = customAddr(u) + s.offset + (codeSection(s) ? location.textOffset : location.dataOffset);
    } else if (location.section == ReadOnly) {
        section = 2;
        address = constAddr(u) + location.dataOffset;
    } else if (location.section == Writable) {
        section = 2 + uint(constSize(u) != 0);
        address = dataAddr(u) + location.dataOffset;
    } else if (location.section == ZeroFill) {
        section = sectionCount(u) - uint(u.tlvBss != 0);
        address = bssAddr(u) + location.dataOffset;
    }
    if (u.debugBytes && b.words) {
        DEV uchar *data = reinterpret_cast<DEV uchar *>(out) + headerBytes(u) + debugAddr(u);
        dwarf::writeFunction(data, out + debugRelocStart(u) / 4, debug, b, section, address,
                             ts[f.name], src, trace + codeStart(f), trace + f.end, bodies);
    }
    if (defined && f.attrs.finiPriority)
        registration(u, out, b, section, address, needsGOT(f), relocBase, relocCount - next);
    if (f.attrs.flags & WeakBody) {
        packLabel(u, out, b.firstLiteral + b.literals + uint(f.attrs.finiPriority != 0),
                  section, address, "l_.def.");
    }
    DEV uint *sym = out + symbolStart(u) / 4 + b.symbol * 4;
    sym[0] = b.stringOffset;
    sym[1] = defined ? (section << 8) | (f.local ? 0xeu : 0xfu) : 1u;
    // A private external can still satisfy a reference from another
    // object in this link. Only the final image hides it from clients.
    if (defined && !f.local && ((f.attrs.flags & AttrHidden) ||
        (u.hidden && !(f.attrs.flags & AttrDefault)))) sym[1] |= 0x10u; // N_PEXT
    if (defined && (f.attrs.flags & AttrUsed)) sym[1] |= 0x00200000u; // N_NO_DEAD_STRIP
    if (f.attrs.flags & (AttrWeak | AttrWeakImport))
        sym[1] |= defined ? 0x00800000u : 0x00400000u; // N_WEAK_DEF or N_WEAK_REF
    sym[2] = defined ? address : 0;
    sym[3] = 0;
    Token name = f.attrs.label ? attributeName(ts[f.attrs.label]) : linkName(ts[f.name]);
    DEV uchar *str = reinterpret_cast<DEV uchar *>(out) + stringStart(u) + b.stringOffset;
    uint end = 0;
    if (!f.attrs.label) str[end++] = '_';
    for (uint k = 0; k < name.value; ++k) str[end++] = src[name.pos + k];
    if (f.block || name.kind == StaticCompound) {
        str[end++] = '.';
        for (uint j = 0; j < 6; ++j) str[end++] = "0123456789abcdef"[(id >> (20 - 4 * j)) & 15];
    }
    str[end] = 0;
}
} // namespace mc
