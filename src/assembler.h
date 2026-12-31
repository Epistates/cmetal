#pragma once
#include "arm_fields.h"
#include "lexer.h"

// A bounded assembler shared by the CPU reference and Metal function workers.
// Read and write native words here, without an external assembler or an
// intermediate textual substitution pass. C expressions are evaluated first.
namespace mc {
namespace a64 {

enum : uint { MaxTemplate = 4096, MaxOperands = 16, MaxWords = MaxAsmWords };
enum OperandKind : uint { Reg, Mem, Imm, Flag, Tie, Function };
struct Operand {
    U64 bits;
    uint kind, name, tied, read, reg, slot, type, place;
};
struct Block {
    Operand operands[MaxOperands];
    uint count, outputs, clobbers, destinations, hidden;
    uchar text[MaxTemplate + 1];
    uint words[MaxWords], targets[MaxWords], labels[MaxWords + 1], length;
    uint calls, namedCount, namedLabels[MaxWords], positions[MaxWords];
};

inline uint templateText(DEV Block *b, DEV const uchar *src, DEV const Token *ts, REF uint &i) {
    uint n = 0;
    if (ts[i].kind != StringToken) return BadAsm;
    while (ts[i].kind == StringToken) {
        if (ts[i].numberType) return BadAsm;
        uint pos = ts[i].pos + 1;
        // The lexer has already validated the entire literal.
        for (uint j = 0; j < ts[i].value; ++j) {
            uint c = literalUnit(src, pos, None);
            if (!c || c > 127) return BadAsm;
            if (n == MaxTemplate) return AsmLimit;
            b->text[n++] = uchar(c);
        }
        ++i;
    }
    b->text[n] = 0;
    return OK;
}

// Symbol records refer to contiguous names in the original source. Find
// the byte corresponding to a decoded label, accounting for escapes and
// concatenated literals, and reject a name split across two literals.
inline uint sourceName(DEV const Block *b, DEV const uchar *src, DEV const Token *ts,
                       uint at, uint offset, uint bytes) {
    uint start = offset;
    while (ts[at].kind == StringToken && offset >= ts[at].value)
        offset -= ts[at++].value;
    if (ts[at].kind != StringToken || bytes > ts[at].value - offset) return None;
    uint pos = ts[at].pos + 1;
    for (uint j = 0; j < offset; ++j) literalUnit(src, pos, None);
    for (uint j = 0; j < bytes; ++j) if (src[pos + j] != b->text[start + j]) return None;
    return pos;
}

inline uint condition(DEV const uchar *p, uint n) {
    if (n != 2) return None;
    switch ((p[0] << 8) | p[1]) {
        case ('e' << 8) | 'q': return 0;
        case ('n' << 8) | 'e': return 1;
        case ('c' << 8) | 's': case ('h' << 8) | 's': return 2;
        case ('c' << 8) | 'c': case ('l' << 8) | 'o': return 3;
        case ('m' << 8) | 'i': return 4;
        case ('p' << 8) | 'l': return 5;
        case ('v' << 8) | 's': return 6;
        case ('v' << 8) | 'c': return 7;
        case ('h' << 8) | 'i': return 8;
        case ('l' << 8) | 's': return 9;
        case ('g' << 8) | 'e': return 10;
        case ('l' << 8) | 't': return 11;
        case ('g' << 8) | 't': return 12;
        case ('l' << 8) | 'e': return 13;
        default: return None;
    }
}
inline uint named(DEV const Block *b, DEV const uchar *src, DEV const Token *ts,
                  DEV const uchar *p, uint n) {
    for (uint j = 0; j < b->count + b->destinations; ++j) {
        uint name = b->operands[j].name;
        if (name == None || ts[name].value != n) continue;
        uint k = 0;
        while (k < n && src[ts[name].pos + k] == p[k]) ++k;
        if (k == n) return j;
    }
    return None;
}
inline uint decimalIndex(DEV const uchar *p, uint n) {
    if (!n || n > 2 || !digit(p[0])) return None;
    uint d = p[0] - '0';
    if (n == 1) return d;
    return d && digit(p[1]) ? 10 * d + p[1] - '0' : None;
}
inline uint physical(DEV const uchar *p, uint n) {
    if (n < 2 || (p[0] != 'x' && p[0] != 'w')) return None;
    uint r = decimalIndex(p + 1, n - 1);
    // x18 is reserved by Darwin. Keep FP, LR and SP under compiler control.
    return r < 29 && r != 18 ? r : None;
}
inline bool clobber(DEV Block *b, DEV const uchar *p, uint n) {
    if (matches(p, n, "memory") || matches(p, n, "cc")) return true;
    if (matches(p, n, "lr") || matches(p, n, "x30")) {
        b->clobbers |= 1u << 30;
        return true;
    }
    uint r = physical(p, n);
    if (r == None) return false;
    b->clobbers |= 1u << r;
    return true;
}

// Give every untied operand a distinct register. This also satisfies early
// clobber constraints, including addresses used late by a memory operand.
inline bool allocate(DEV Block *b) {
    uint next = 0;
    for (uint j = 0; j < b->count; ++j) {
        DEV Operand &op = b->operands[j];
        if (op.kind == Flag || op.kind == Imm || op.kind == Function) continue;
        if (op.kind == Tie) { op.reg = b->operands[op.tied].reg; continue; }
        // x8..14 hold expression slots and x15 handles spills. The other
        // two lowering temporaries are free until the first output store,
        // except for the x16 edge selector used by asm goto.
        while (next < 18) {
            if (next == 8) next = b->destinations ? 17 : 16;
            if (!((b->clobbers >> next) & 1)) break;
            ++next;
        }
        if (next == 18) return false;
        op.reg = next++;
    }
    return true;
}
inline bool constraint(DEV Block *b, DEV const uchar *src, DEV const Token *ts,
                       DEV const uchar *p, uint n, bool output, REF Operand &op) {
    op.tied = None;
    if (output) {
        if (n < 2 || (*p != '=' && *p != '+')) return false;
        op.read = *p++ == '+';
        --n;
        if (n == 5 && *p == '@' && p[1] == 'c' && p[2] == 'c') {
            op.kind = Flag;
            op.reg = condition(p + 3, 2);
            return !op.read && op.reg != None;
        }
        if (n == 2 && *p == '&' && p[1] == 'r') { ++p; --n; }
    } else {
        op.read = 1;
        if (n == 1 && (*p == 'i' || *p == 'n' || *p == 'I')) {
            op.kind = Imm;
            return true;
        }
        if (n && (digit(*p) || *p == '[')) {
            uint j = *p != '[' ? decimalIndex(p, n) :
                     n >= 3 && p[n - 1] == ']' ? named(b, src, ts, p + 1, n - 2) : None;
            if (j >= b->outputs || b->operands[j].kind != Reg ||
                b->operands[j].read || b->operands[j].tied != None) return false;
            b->operands[j].tied = b->count;
            op.tied = j;
            op.kind = Tie;
            return true;
        }
    }
    if (n == 1 && (*p == 'm' || *p == 'Q')) { op.kind = Mem; op.read = 1; return true; }
    op.kind = Reg;
    return n == 1 && *p == 'r';
}

// All supported mnemonics and barrier options fit in six characters.
// A five-bit alphabet gives them distinct integer keys. Comparing these
// keys keeps a separate string-scanning loop out of each GPU opcode test.
constexpr uint codePoint(uint c) {
    c |= 32u;
    return c >= 'a' && c <= 'z' ? c - 'a' + 1 :
           c == '1' ? 27 : c == '2' ? 28 : c == '3' ? 29 : c == '6' ? 30 : 0;
}
constexpr uint mnemonic(LIT char *s) {
    uint key = 0;
    for (uint i = 0; s[i]; ++i) key = (key << 5) | codePoint(s[i]);
    return key;
}
// Force literal evaluation at compile time even on AIR versions that
// preserve ordinary calls to a constexpr function in the shader.
template<uint Bits> struct Key { enum : uint { value = Bits }; };
#define MC_A64(s) Key<mnemonic(s)>::value
inline uint mnemonic(DEV const uchar *s, uint n) {
    if (n > 6) return 0;
    uint key = 0;
    for (uint i = 0; i < n; ++i) {
        uint c = codePoint(s[i]);
        if (!c) return 0;
        key = (key << 5) | c;
    }
    return key;
}

enum ItemKind : uint { Missing, W, X, NumberItem, Address, WordItem, Target, Callee, Indexed };
struct Item {
    uint kind, reg;
    U64 value;
    uint key = 0;
};
inline bool gpr(Item a) { return a.kind == X || a.kind == W; }
inline bool same(Item a, Item b) { return gpr(a) && a.kind == b.kind; }
inline uint sf(Item a) { return a.kind == X ? 1u << 31 : 0; }
inline uint width(Item a) { return a.kind == X ? 64 : 32; }

// One instruction may use up to four operands. The fifth is reserved for
// the amount in a shifted-register operand such as "add x0,x1,x2,lsl #3".
struct Reader {
    DEV Block *b;
    DEV const uchar *src;
    DEV const Token *ts;
    uint at, error, extended;
    bool fileScope;

    uint peek() const { return b->text[at]; }
    void spaces() {
        while (peek() == ' ' || peek() == '\t' || peek() == '\r') ++at;
    }
    bool eat(uint c) {
        if (peek() != c) return false;
        ++at;
        return true;
    }
    Item invalid() {
        error = BadAsmOperand;
        return Item{};
    }
    uint cond(Item name) const {
        return name.kind == WordItem ? condition(b->text + name.reg, uint(name.value)) : None;
    }
    Item reference() {
        uint mod = letter(peek()) ? b->text[at++] : 0;
        uint j;
        if (eat('[')) {
            uint start = at;
            while (word(peek())) ++at;
            j = named(b, src, ts, b->text + start, at - start);
            if (!eat(']')) return invalid();
        } else {
            uint start = at;
            while (digit(peek())) ++at;
            j = decimalIndex(b->text + start, at - start);
            // A read/write output adds a tied input before the goto labels.
            if (mod == 'l' && j != None) {
                if (j < b->hidden) return invalid();
                j -= b->hidden;
            }
        }
        if (mod == 'l') {
            if (j < b->count || j >= b->count + b->destinations) return invalid();
            return Item{Target, 32 + j - b->count, 0};
        }
        if (j >= b->count) return invalid();
        Operand op = b->operands[j];
        if (op.kind == Imm && (!mod || mod == 'c')) return Item{NumberItem, 0, op.bits};
        if (op.kind == Function && (!mod || mod == 'c')) return Item{Callee, op.reg, 0};
        if (op.kind == Mem && !mod) return Item{Address, op.reg, 0};
        if ((op.kind == Reg || op.kind == Tie) && (!mod || mod == 'w' || mod == 'x'))
            return Item{mod == 'w' ? W : X, op.reg, 0};
        return invalid();
    }
    Item number() {
        bool negative = eat('-');
        if (!negative) eat('+');
        uint base = 10;
        if (peek() == '0' && (b->text[at + 1] | 32u) == 'x') { at += 2; base = 16; }
        uint start = at;
        U64 value = 0;
        for (;;) {
            uint c = peek() | 32u;
            uint d = digit(c) ? c - '0' : c >= 'a' && c <= 'f' ? c - 'a' + 10 : None;
            if (d >= base) break;
            if (value > (~U64(0) - d) / base) return invalid();
            value = value * base + d;
            ++at;
        }
        if (at == start) return invalid();
        return Item{NumberItem, 0, negative ? 0 - value : value};
    }
    // A local label never escapes its template. Matching the literal %=
    // marker inside that scope gives every statement its own identity,
    // without a global counter or a symbol in the object file.
    void scanName() {
        for (;;) {
            if (word(peek()) || peek() == '.') ++at;
            else if (extended && peek() == '%' && b->text[at + 1] == '=') at += 2;
            else break;
        }
    }
    bool nameEqual(uint left, uint right) const {
        if ((left >> 16) != (right >> 16)) return false;
        for (uint j = 0; j < (left >> 16); ++j)
            if (b->text[(left & 65535) + j] != b->text[(right & 65535) + j]) return false;
        return true;
    }
    uint labelAt(uint name) const {
        for (uint j = 0; j < b->namedCount; ++j)
            if (nameEqual(b->namedLabels[j], name)) return b->positions[j];
        return None;
    }
    MC_NOINLINE Item atom() {
        spaces();
        bool hash = eat('#');
        if (eat('%')) {
            Item x = reference();
            if (!hash || x.kind == NumberItem) return x;
            return invalid();
        }
        if (digit(peek()) && !hash && (b->text[at + 1] == 'b' || b->text[at + 1] == 'f')) {
            uint index = b->text[at++] - '0';
            uint forward = b->text[at++] == 'f';
            return Item{Target, index | (forward << 4), 0};
        }
        if (digit(peek()) || peek() == '-' || peek() == '+') return number();
        if (hash || (!letter(peek()) && peek() != '.')) return invalid();
        uint start = at;
        scanName();
        DEV const uchar *p = b->text + start;
        uint n = at - start;
        uint r = physical(p, n);
        if (matches(p, n, "xzr") || matches(p, n, "wzr")) r = 31;
        else if (r != None && !(b->clobbers & (1u << r))) {
            error = BadAsmClobber;
            return Item{};
        }
        if (r != None) return Item{*p == 'w' ? W : X, r, 0};
        return Item{WordItem, start, n, mnemonic(p, n)};
    }
    uint extendIndex(Item mode) const {
        if (mode.key == MC_A64("uxtw")) return 2;
        if (mode.key == MC_A64("lsl")) return 3;
        if (mode.key == MC_A64("sxtw")) return 6;
        if (mode.key == MC_A64("sxtx")) return 7;
        return None;
    }
    MC_NOINLINE Item argument() {
        spaces();
        if (!eat('[')) return atom();
        Item base = atom();
        if (base.kind != X || base.reg == 31) return invalid();
        spaces();
        U64 offset = 0;
        if (eat(',')) {
            Item imm = atom();
            if (gpr(imm)) {
                uint option = 3, scale = 0;
                spaces();
                if (eat(',')) {
                    option = extendIndex(atom());
                    if (option == None) return invalid();
                    spaces();
                    if (peek() != ']') {
                        Item amount = atom();
                        if (amount.kind != NumberItem || amount.value > 3) return invalid();
                        scale = uint(amount.value) + 1;
                        spaces();
                    }
                }
                if ((option & 1) != uint(imm.kind == X) || !eat(']')) return invalid();
                uint bits = (imm.reg << 16) | (option << 13);
                return Item{Indexed, base.reg, bits, scale};
            }
            if (imm.kind != NumberItem) return invalid();
            offset = imm.value;
            spaces();
        }
        if (!eat(']')) return invalid();
        return Item{Address, base.reg, offset};
    }

    // The caller has checked the word budget. Defer label resolution until
    // forward references and repeated local label definitions are all known.
    bool put(uint value) {
        b->words[b->length++] = value;
        return true;
    }
    bool jump(uint code, Item label) {
        if (label.kind == Target) b->targets[b->length] = label.reg;
        else if (label.kind == WordItem) b->targets[b->length] = label.reg | (uint(label.value) << 16);
        else return false;
        return put(code);
    }
    bool resolve() {
        for (uint j = 0; j < b->length; ++j) {
            uint target = b->targets[j];
            if (target == None) continue;
            uint mask = 1u << (target & 15);
            uint k = j;
            if (target >> 16) {
                k = labelAt(target);
                if (k == None) return false;
            } else if (target >= 32) {
                // Each C destination has a two-word entry just beyond the
                // fallthrough entry. All paths share one exit sequence.
                k = b->length + 2 * (target - 32 + 1);
            } else if (target & 16) {
                do { ++k; } while (k <= b->length && !(b->labels[k] & mask));
                if (k > b->length) return false;
            } else {
                while (k && !(b->labels[k] & mask)) --k;
                if (!(b->labels[k] & mask)) return false;
            }
            uint code = b->words[j], delta = k - j;
            if (fileScope && k >= b->length) return false;
            if ((code >> 26) == 5) code |= delta & 0x03ffffffu;
            else code |= (delta & ((code & 0x02000000u) ? 0x3fffu : 0x7ffffu)) << 5;
            b->words[j] = code;
        }
        return true;
    }

    MC_NOINLINE bool memory(Item m, Item a, Item x, Item y, Item z) {
        if (!gpr(a) || z.kind) return false;
        bool load = b->text[m.reg] == 'l';
        uint size = a.kind == X ? 3 : 2;
        if (m.key == MC_A64("stp") || m.key == MC_A64("ldp")) {
            if (!same(a, x) || y.kind != Address || (load && a.reg == x.reg)) return false;
            U64 offset = y.value, scale = U64(1) << size;
            if ((offset & (scale - 1)) || offset + 64 * scale >= 128 * scale) return false;
            return put(0x29000000u | sf(a) | (uint(load) << 22) |
                       (uint((offset >> size) & 127) << 15) | (x.reg << 10) | (y.reg << 5) | a.reg);
        }
        bool signedWord = m.key == MC_A64("ldrsw");
        uint last = b->text[m.reg + uint(m.value) - 1];
        if (last == 'b' || last == 'h') {
            size = last == 'b' ? 0 : 1;
            --m.value;
            m.key >>= 5;
        } else if (signedWord) {
            if (a.kind != X) return false;
            size = 2;
        }
        bool unscaled = m.key == MC_A64("ldur") || m.key == MC_A64("stur");
        if (unscaled || m.key == MC_A64("ldr") || m.key == MC_A64("str") || signedWord) {
            if (y.kind || (size < 2 && a.kind != W)) return false;
            uint code = (size << 30) | ((signedWord ? 2u : uint(load)) << 22) | (x.reg << 5) | a.reg;
            if (!unscaled && x.kind == Indexed) {
                if (x.key > 1 && x.key != size + 1) return false;
                return put(code | 0x38200800u | uint(x.value) | (uint(x.key == size + 1) << 12));
            }
            if (x.kind != Address) return false;
            if (!unscaled && !(x.value & ((1u << size) - 1)) && (x.value >> size) < 4096)
                return put(code | 0x39000000u | (uint(x.value >> size) << 10));
            if (x.value + 256 > 511) return false;
            return put(code | 0x38000000u | ((uint(x.value) & 511) << 12));
        }
        uint code = 0;
        if (m.key == MC_A64("ldar")) code = 0x08dffc00u;
        else if (m.key == MC_A64("stlr")) code = 0x089ffc00u;
        else if (m.key == MC_A64("ldxr")) code = 0x085f7c00u;
        else if (m.key == MC_A64("ldaxr")) code = 0x085ffc00u;
        else if (m.key == MC_A64("stxr") || m.key == MC_A64("stlxr")) {
            // Overlapping status, data or address registers here can be
            // constrained-unpredictable. Never emit such a store.
            if (a.kind != W || !gpr(x) || a.reg == x.reg || a.reg == y.reg) return false;
            code = (m.key == MC_A64("stxr") ? 0x08007c00u : 0x0800fc00u) | (a.reg << 16);
            if (size >= 2) size = x.kind == X ? 3 : 2;
            a = x;
            x = y;
            y = Item{};
        } else return false;
        if (x.kind != Address || x.value || y.kind || (size < 2 && a.kind != W)) return false;
        return put(code | (size << 30) | (x.reg << 5) | a.reg);
    }

    bool prefetch(Item mode, Item addr) {
        if (mode.kind != WordItem || mode.value != 9 || addr.kind != Address ||
            (addr.value & 7) || (addr.value >> 3) > 4095) return false;
        DEV const uchar *p = b->text + mode.reg;
        uint op = matches(p, 3, "pld") ? 0 : matches(p, 3, "pli") ? 8 : matches(p, 3, "pst") ? 16 : None;
        if (op == None || p[3] != 'l' || p[4] < '1' || p[4] > '3') return false;
        if (matches(p + 5, 4, "strm")) ++op;
        else if (!matches(p + 5, 4, "keep")) return false;
        op |= (p[4] - '1') << 1;
        return put(0xf9800000u | (uint(addr.value >> 3) << 10) | (addr.reg << 5) | op);
    }

    bool barrier(Item m, Item option) {
        if (m.key == MC_A64("clrex")) {
            if (!option.kind) return put(0xd5033f5fu);
            if (option.kind != NumberItem || option.value > 15) return false;
            return put(0xd503305fu | (uint(option.value) << 8));
        }
        if (m.key == MC_A64("isb")) return (!option.kind || option.key == MC_A64("sy")) && put(0xd5033fdfu);
        bool sync = m.key == MC_A64("dsb");
        if (!sync && m.key != MC_A64("dmb")) return false;
        uint mode;
        if (option.key == MC_A64("sy")) mode = 15;
        else if (option.key == MC_A64("st")) mode = 14;
        else if (option.key == MC_A64("ld")) mode = 13;
        else if (option.key == MC_A64("ish")) mode = 11;
        else if (option.key == MC_A64("ishst")) mode = 10;
        else if (option.key == MC_A64("ishld")) mode = 9;
        else if (option.key == MC_A64("nsh")) mode = 7;
        else if (option.key == MC_A64("nshst")) mode = 6;
        else if (option.key == MC_A64("nshld")) mode = 5;
        else if (option.key == MC_A64("osh")) mode = 3;
        else if (option.key == MC_A64("oshst")) mode = 2;
        else if (option.key == MC_A64("oshld")) mode = 1;
        else return false;
        return put((sync ? 0xd503309fu : 0xd50330bfu) | (mode << 8));
    }

    bool moveImmediate(Item a, U64 value) {
        uint n = width(a);
        if (n == 32) {
            if (value > None && (value >> 31) != ((U64(1) << 33) - 1)) return false;
            value = uint(value);
        }
        U64 mask = ~U64(0) >> (64 - n);
        for (uint shift = 0; shift < n; shift += 16) {
            U64 other = mask ^ (U64(0xffff) << shift);
            if (!(value & other) || (value & other) == other) {
                bool inv = (value & other) != 0;
                uint bits = uint((inv ? ~value : value) >> shift) & 65535;
                return put(sf(a) | (inv ? 0x12800000u : 0x52800000u) |
                           (shift << 17) | (bits << 5) | a.reg);
            }
        }
        uint field = logicalMask(value, n);
        return field != None && a.reg != 31 && put(sf(a) | 0x320003e0u | field | a.reg);
    }

    MC_NOINLINE bool unary(Item m, Item a, Item x) {
        if (!gpr(a)) return false;
        if (m.key == MC_A64("mov") && x.kind == NumberItem) return moveImmediate(a, x.value);
        uint base = sf(a) | (x.reg << 5) | a.reg;
        if (x.kind == W) {
            if (m.key == MC_A64("sxtb")) return put(base | 0x13001c00u | (sf(a) >> 9));
            if (m.key == MC_A64("sxth")) return put(base | 0x13003c00u | (sf(a) >> 9));
            if (m.key == MC_A64("sxtw") && a.kind == X) return put(base | 0x13407c00u);
            if (m.key == MC_A64("uxtb")) return put((base & 0x7fffffffu) | 0x53001c00u);
            if (m.key == MC_A64("uxth")) return put((base & 0x7fffffffu) | 0x53003c00u);
            if (m.key == MC_A64("uxtw") && a.kind == X) return put(base | 0x53407c00u);
        }
        if (!same(a, x)) return false;
        if (m.key == MC_A64("rbit")) return put(base | 0x5ac00000u);
        if (m.key == MC_A64("rev16")) return put(base | 0x5ac00400u);
        if (m.key == MC_A64("rev32") && a.kind == X) return put(base | 0x5ac00800u);
        if (m.key == MC_A64("rev")) return put(base | (a.kind == X ? 0x5ac00c00u : 0x5ac00800u));
        if (m.key == MC_A64("clz")) return put(base | 0x5ac01000u);
        if (m.key == MC_A64("cls")) return put(base | 0x5ac01400u);
        uint right = sf(a) | (x.reg << 16) | a.reg;
        if (m.key == MC_A64("mov")) return put(right | 0x2a0003e0u);
        if (m.key == MC_A64("mvn")) return put(right | 0x2a2003e0u);
        if (m.key == MC_A64("neg")) return put(right | 0x4b0003e0u);
        if (m.key == MC_A64("negs")) return put(right | 0x6b0003e0u);
        return false;
    }
    uint shift(Item m) const {
        return m.key == MC_A64("lsl") ? 0 : m.key == MC_A64("lsr") ? 1 : m.key == MC_A64("asr") ? 2 : m.key == MC_A64("ror") ? 3 : None;
    }
    bool shiftOp(uint op, Item a, Item x, Item y) {
        if (!same(a, x)) return false;
        uint base = sf(a) | (x.reg << 5) | a.reg;
        if (same(a, y)) return put(base | 0x1ac02000u | (y.reg << 16) | (op << 10));
        if (y.kind != NumberItem || y.value >= width(a)) return false;
        uint amount = uint(y.value);
        base |= sf(a) >> 9;
        if (op == 3) return put(base | 0x13800000u | (x.reg << 16) | (amount << 10));
        uint immr = op ? amount : (0u - amount) & (width(a) - 1);
        uint imms = width(a) - 1 - (op ? 0 : amount);
        return put(base | (op == 2 ? 0x13000000u : 0x53000000u) | (immr << 16) | (imms << 10));
    }
    MC_NOINLINE bool arithmetic(Item m, Item a, Item x, Item y, Item z, Item amount) {
        if (!same(a, x)) return false;
        uint base = sf(a) | (x.reg << 5) | a.reg;
        bool extendedReg = z.key == MC_A64("uxtw") || z.key == MC_A64("sxtw") || z.key == MC_A64("sxtx");
        uint mode = z.kind && !extendedReg ? shift(z) : 0;
        if (extendedReg && !amount.kind) amount.kind = NumberItem;
        if (z.kind && (mode == None || amount.kind != NumberItem || amount.value >= width(a))) return false;
        if (m.key == MC_A64("add") || m.key == MC_A64("adds") || m.key == MC_A64("sub") || m.key == MC_A64("subs") || m.key == MC_A64("cmp") || m.key == MC_A64("cmn")) {
            bool sub = m.key == MC_A64("sub") || m.key == MC_A64("subs") || m.key == MC_A64("cmp");
            bool flags = m.key != MC_A64("add") && m.key != MC_A64("sub");
            base |= (uint(sub) << 30) | (uint(flags) << 29);
            if (extendedReg) {
                uint option = extendIndex(z);
                if (x.reg == 31 || (!flags && a.reg == 31) || amount.value > 4 ||
                    !gpr(y) || (option & 1) != uint(y.kind == X) ||
                    (y.kind == X && a.kind != X)) return false;
                return put(base | 0x0b200000u | (y.reg << 16) | (option << 13) | (uint(amount.value) << 10));
            }
            if (y.kind == NumberItem) {
                // In this form register 31 denotes SP, except for Rd with S.
                if (x.reg == 31 || (a.reg == 31 && !flags)) return false;
                uint field;
                if (z.kind) {
                    if (mode || (amount.value && amount.value != 12) || y.value > 4095) return false;
                    field = (uint(y.value) << 10) | (uint(amount.value != 0) << 22);
                } else {
                    field = addField(y.value);
                    if (field == None) { field = addField(0 - y.value); base ^= 1u << 30; }
                    if (field == None) return false;
                }
                return put(base | 0x11000000u | field);
            }
            if (!same(a, y) || mode == 3) return false;
            base |= 0x0b000000u;
        } else {
            bool inv = m.key == MC_A64("bic") || m.key == MC_A64("bics") || m.key == MC_A64("orn") || m.key == MC_A64("eon");
            uint op;
            if (m.key == MC_A64("and") || m.key == MC_A64("bic")) op = 0;
            else if (m.key == MC_A64("orr") || m.key == MC_A64("orn")) op = 1;
            else if (m.key == MC_A64("eor") || m.key == MC_A64("eon")) op = 2;
            else if (m.key == MC_A64("ands") || m.key == MC_A64("bics") || m.key == MC_A64("tst")) op = 3;
            else return false;
            base |= op << 29;
            if (y.kind == NumberItem) {
                if (z.kind || (a.reg == 31 && op != 3)) return false;
                if (a.kind == W && y.value > None && (y.value >> 31) != ((U64(1) << 33) - 1)) return false;
                U64 value = inv ? ~y.value : y.value;
                uint field = logicalMask(a.kind == W ? uint(value) : value, width(a));
                return field != None && put(base | 0x12000000u | field);
            }
            if (extendedReg || !same(a, y)) return false;
            base |= 0x0a000000u | (uint(inv) << 21);
        }
        return put(base | (mode << 22) | (y.reg << 16) | (uint(amount.value) << 10));
    }

    bool registerName(Item x, LIT char *name) const {
        for (uint j = 0; j < x.value; ++j) {
            uint c = b->text[x.reg + j];
            if (c >= 'A' && c <= 'Z') c += 'a' - 'A';
            if (!name[j] || c != uint(name[j])) return false;
        }
        return !name[x.value];
    }
    MC_NOINLINE bool readSystem(Item a, Item x) {
        if (a.kind != X || x.kind != WordItem) return false;
        if (registerName(x, "currentel")) return put(0xd5384240u | a.reg);
        if (registerName(x, "mpidr_el1")) return put(0xd53800a0u | a.reg);
        if (registerName(x, "cntfrq_el0")) return put(0xd53be000u | a.reg);
        if (registerName(x, "cntvct_el0")) return put(0xd53be040u | a.reg);
        if (registerName(x, "cntpct_el0")) return put(0xd53be020u | a.reg);
        return false;
    }
    MC_NOINLINE bool encode(Item m, Item a, Item x, Item y, Item z, Item amount) {
        if (!a.kind) {
            if (m.key == MC_A64("nop")) return put(0xd503201fu);
            if (m.key == MC_A64("yield")) return put(0xd503203fu);
            if (m.key == MC_A64("wfe")) return put(0xd503205fu);
            if (m.key == MC_A64("wfi")) return put(0xd503207fu);
            if (m.key == MC_A64("sev")) return put(0xd503209fu);
            if (m.key == MC_A64("sevl")) return put(0xd50320bfu);
            if (fileScope && m.key == MC_A64("ret")) return put(0xd65f03c0u);
            return barrier(m, a);
        }
        if (!x.kind) {
            if (a.kind == NumberItem && a.value <= 65535) {
                uint imm = uint(a.value) << 5;
                if (m.key == MC_A64("hvc")) return put(0xd4000002u | imm);
                if (m.key == MC_A64("svc")) return put(0xd4000001u | imm);
                if (m.key == MC_A64("brk")) return put(0xd4200000u | imm);
            }
            if (m.key == MC_A64("b")) return jump(0x14000000u, a);
            if (m.key == MC_A64("bl") && a.kind == Callee) {
                ++b->calls;
                return put(0x94000000u | a.reg);
            }
            if (m.value == 4 && b->text[m.reg] == 'b' && b->text[m.reg + 1] == '.') {
                uint cc = condition(b->text + m.reg + 2, 2);
                return cc != None && jump(0x54000000u | cc, a);
            }
            return barrier(m, a);
        }
        if (m.key == MC_A64("mrs")) return !y.kind && readSystem(a, x);
        if (m.key == MC_A64("prfm")) return !y.kind && prefetch(a, x);
        if (!gpr(a)) return false;
        uint prefix = (b->text[m.reg] << 8) | b->text[m.reg + 1];
        if (prefix == (('l' << 8) | 'd') || prefix == (('s' << 8) | 't'))
            return memory(m, a, x, y, z);
        if (m.key == MC_A64("cmp") || m.key == MC_A64("cmn") || m.key == MC_A64("tst")) {
            if (z.kind) return false;
            return arithmetic(m, Item{a.kind, 31, 0}, a, x, y, amount);
        }
        if (!y.kind) {
            if (m.key == MC_A64("cbz") || m.key == MC_A64("cbnz"))
                return jump(sf(a) | 0x34000000u | (uint(m.key == MC_A64("cbnz")) << 24) | a.reg, x);
            if (m.key == MC_A64("cset") || m.key == MC_A64("csetm")) {
                uint cc = cond(x);
                uint code = m.key == MC_A64("cset") ? 0x1a9f07e0u : 0x5a9f03e0u;
                return cc != None && put(code | sf(a) | ((cc ^ 1) << 12) | a.reg);
            }
            return unary(m, a, x);
        }
        if (!z.kind && (m.key == MC_A64("tbz") || m.key == MC_A64("tbnz"))) {
            if (x.kind != NumberItem || x.value >= width(a)) return false;
            uint bit = uint(x.value);
            return jump(0x36000000u | (uint(m.key == MC_A64("tbnz")) << 24) | ((bit >> 5) << 31) |
                        ((bit & 31) << 19) | a.reg, y);
        }
        if (!same(a, x)) return false;
        if (!z.kind && cond(y) != None &&
            (m.key == MC_A64("cinv") || m.key == MC_A64("cneg") || m.key == MC_A64("cinc"))) {
            uint code = m.key == MC_A64("cinv") ? 0x5a800000u :
                        m.key == MC_A64("cneg") ? 0x5a800400u : 0x1a800400u;
            return put(sf(a) | code | (x.reg << 16) | ((cond(y) ^ 1) << 12) | (x.reg << 5) | a.reg);
        }
        if (!z.kind && shift(m) != None) return shiftOp(shift(m), a, x, y);
        if (same(a, y) && !amount.kind) {
            uint base = sf(a) | (y.reg << 16) | (x.reg << 5) | a.reg;
            if (!z.kind) {
                if (m.key == MC_A64("adc")) return put(base | 0x1a000000u);
                if (m.key == MC_A64("adcs")) return put(base | 0x3a000000u);
                if (m.key == MC_A64("sbc")) return put(base | 0x5a000000u);
                if (m.key == MC_A64("sbcs")) return put(base | 0x7a000000u);
                if (m.key == MC_A64("mul")) return put(base | 0x1b007c00u);
                if (m.key == MC_A64("mneg")) return put(base | 0x1b00fc00u);
                if (a.kind == X && m.key == MC_A64("umulh")) return put(base | 0x1bc07c00u);
                if (a.kind == X && m.key == MC_A64("smulh")) return put(base | 0x1b407c00u);
                if (m.key == MC_A64("sdiv")) return put(base | 0x1ac00c00u);
                if (m.key == MC_A64("udiv")) return put(base | 0x1ac00800u);
            } else if (same(a, z)) {
                if (m.key == MC_A64("madd")) return put(base | 0x1b000000u | (z.reg << 10));
                if (m.key == MC_A64("msub")) return put(base | 0x1b008000u | (z.reg << 10));
            } else if (cond(z) != None) {
                base |= cond(z) << 12;
                if (m.key == MC_A64("csel")) return put(base | 0x1a800000u);
                if (m.key == MC_A64("csinc")) return put(base | 0x1a800400u);
                if (m.key == MC_A64("csinv")) return put(base | 0x5a800000u);
                if (m.key == MC_A64("csneg")) return put(base | 0x5a800400u);
            } else if (m.key == MC_A64("extr") && z.kind == NumberItem && z.value < width(a)) {
                return put(base | 0x13800000u | (sf(a) >> 9) | (uint(z.value) << 10));
            }
        }
        return arithmetic(m, a, x, y, z, amount);
    }

    // One Mach-O leaf per file-scope template. Directives can only name
    // the normal text section and an explicitly declared symbol. The
    // instruction reader never accepts arbitrary assembler directives.
    uint directive(REF uint &start) {
        spaces();
        start = at;
        if (eat('.')) {
            while (word(peek())) ++at;
        } else {
            if (!letter(peek())) return 0;
            while (word(peek())) ++at;
        }
        return at - start;
    }
    bool header(REF uint &name, REF uint &bytes, REF bool &exported) {
        exported = false;
        uint global = None, size = 0;
        for (;;) {
            spaces();
            if (!peek()) return false;
            if (eat('\n')) continue;
            if (peek() == ';' || (peek() == '/' && b->text[at + 1] == '/')) {
                while (peek() && peek() != '\n') ++at;
                continue;
            }
            uint start, n = directive(start);
            if (!n) return false;
            DEV const uchar *p = b->text + start;
            if (*p != '.') {
                if (n < 2 || *p != '_' || !eat(':')) return false;
                name = start + 1;
                bytes = n - 1;
                if (global != None) {
                    if (n != size) return false;
                    for (uint k = 0; k < n; ++k) if (p[k] != b->text[global + k]) return false;
                    exported = true;
                }
                return true;
            }
            if (matches(p, n, ".globl") || matches(p, n, ".global")) {
                if (global != None) return false;
                size = directive(global);
                if (!size) return false;
            } else if (matches(p, n, ".p2align") || matches(p, n, ".align")) {
                spaces();
                if (!eat('2')) return false;
            } else if (!matches(p, n, ".text")) return false;
            spaces();
            if (peek() != '\n' && peek() != ';' &&
                !(peek() == '/' && b->text[at + 1] == '/')) return false;
        }
    }

    // Darwin uses ';' for a comment and '%%' between instructions.
    // Extended templates escape each literal percent with a second one.
    bool separator() const {
        return peek() == '%' && b->text[at + 1] == '%' &&
               (!extended || (b->text[at + 2] == '%' && b->text[at + 3] == '%'));
    }
    MC_NOINLINE uint assemble() {
        b->length = b->calls = b->namedCount = 0;
        b->labels[0] = 0;
        for (;;) {
            spaces();
            if (!peek()) break;
            if (eat('\n')) continue;
            if (separator()) { at += extended ? 4 : 2; continue; }
            if (peek() == ';' || (peek() == '/' && b->text[at + 1] == '/')) {
                while (peek() && peek() != '\n') ++at;
                continue;
            }
            if (digit(peek()) && b->text[at + 1] == ':') {
                b->labels[b->length] |= 1u << (peek() - '0');
                at += 2;
                continue;
            }
            if (!letter(peek()) && peek() != '.') return BadAsmInstruction;
            uint start = at;
            scanName();
            if (peek() == ':') {
                if (b->namedCount >= MaxWords) return AsmLimit;
                if (fileScope && b->text[start] == '_') return BadAsmDefinition;
                uint name = start | ((at - start) << 16);
                if (labelAt(name) != None) return BadAsmInstruction;
                b->namedLabels[b->namedCount] = name;
                b->positions[b->namedCount++] = b->length;
                ++at;
                continue;
            }
            if (b->length == MaxWords) return AsmLimit;
            Item m = {WordItem, start, at - start, mnemonic(b->text + start, at - start)};
            Item args[4] = {}, amount = {};
            spaces();
            if (peek() && peek() != '\n' && peek() != ';' && peek() != '/' && !separator()) {
                for (uint j = 0; ; ++j) {
                    if (j >= 4) return BadAsmInstruction;
                    args[j] = argument();
                    if (error) return error;
                    spaces();
                    if (j >= 2 && args[j].kind == WordItem && shift(args[j]) != None) {
                        amount = atom();
                        if (error) return error;
                        spaces();
                        break;
                    }
                    if (j >= 2 && args[j].kind == WordItem && extendIndex(args[j]) != None && peek() == '#') {
                        amount = atom();
                        if (error) return error;
                        spaces();
                        break;
                    }
                    if (!eat(',')) break;
                }
            }
            if (peek() && peek() != '\n' && peek() != ';' && !separator() &&
                !(peek() == '/' && b->text[at + 1] == '/')) return BadAsmInstruction;
            b->targets[b->length] = None;
            if (!encode(m, args[0], args[1], args[2], args[3], amount)) return BadAsmInstruction;
            b->labels[b->length] = 0;
        }
        return resolve() ? OK : BadAsmInstruction;
    }
};

#undef MC_A64
} // namespace a64
} // namespace mc
