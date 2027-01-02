#pragma once
#include "types.h"

namespace mc {

// Keep preprocessing probes and the declaration parser in agreement.
// Double underscores on both sides are an alternative spelling.
enum : uint { MaybeUnused = 1, Deprecated = 2, NoDiscard = 4, NoReturn = 8, FallThrough = 16 };
inline uint standardAttribute(DEV const uchar *p, uint n) {
    if (n > 4 && p[0] == '_' && p[1] == '_' && p[n-2] == '_' && p[n-1] == '_') {
        p += 2;
        n -= 4;
    }
    if (matches(p, n, "maybe_unused")) return MaybeUnused;
    if (matches(p, n, "deprecated")) return Deprecated;
    if (matches(p, n, "nodiscard")) return NoDiscard;
    if (matches(p, n, "noreturn") || matches(p, n, "_Noreturn")) return NoReturn;
    if (matches(p, n, "fallthrough")) return FallThrough;
    return 0;
}

// Mark the range once, even when it spans chunks. Keep the inner brackets
// balanced for walks over expressions and all source indices intact.
MC_NOINLINE inline Diagnostic markAttribute(DEV const uchar *src, DEV Token *ts, uint start) {
    uint i = start + 2, flags = 0;
    while (ts[i].kind != ']') {
        if (ts[i].kind == ',') { ++i; continue; }
        Token name = ts[i++];
        if (name.kind != Ident && name.kind != NoreturnSpec) return issue(name, BadAttribute);
        uint flag = standardAttribute(src + name.pos, name.value);
        if (!flag) return issue(name, BadAttribute);
        flags |= flag;
        if (ts[i].kind == '(') {
            if (!(flag & (Deprecated | NoDiscard))) return issue(ts[i], BadAttribute);
            ++i;
            if (ts[i].kind != StringToken) return issue(ts[i], BadAttribute);
            while (ts[i].kind == StringToken && !ts[i].numberType) ++i;
            if (ts[i].kind != ')') return issue(ts[i], BadAttribute);
            ++i;
        }
        if (ts[i].kind != ',') break;
        ++i;
    }
    if (ts[i].kind != ']' || ts[++i].kind != ']') return issue(ts[i], BadAttribute);
    if (flags & FallThrough) {
        if (flags != FallThrough || ts[i + 1].kind != ';') return issue(ts[start], BadAttribute);
    }
    ts[start].kind = Attribute;
    ts[start].value = flags;
    ts[start].high = i + 1;
    ts[i].kind = AttributeEnd;
    ts[i].high = start;
    return Diagnostic{};
}

inline uint skipAnnotations(DEV const Token *ts, uint i, uint allowed = MaybeUnused | Deprecated) {
    while (ts[i].kind == Attribute && ts[i].high && !(ts[i].value & ~allowed)) i = ts[i].high;
    return i;
}

inline bool attributeStart(uint k) { return k == Attribute || k == AlignSpec; }
inline void requestAlignment(REF Alignment &a, uint bytes, bool standard = false) {
    if (bytes > a.bytes) a.bytes = bytes;
    a.standard |= uint(standard);
}

// Attribute arguments retain their spelling until all declarations of
// the symbol have merged. Names in the Mach-O tables contain raw bytes.
inline Token attributeName(Token t) { ++t.pos; return t; }
inline bool mergeArgument(DEV const uchar *src, DEV const Token *ts, REF uint &dest, uint arg) {
    if (!arg) return true;
    if (dest && !sameName(src, attributeName(ts[dest]), attributeName(ts[arg]))) return false;
    dest = arg;
    return true;
}

inline bool mergePriority(REF uint &prior, uint value) {
    if (!value) return true;
    if (prior && prior != value) return false;
    prior = value;
    return true;
}

inline bool mergeAttributes(DEV const uchar *src, DEV const Token *ts, REF Attributes &a, Attributes b) {
    a.flags |= b.flags;
    if ((a.flags & AttrVisibility) == AttrVisibility) return false;
    requestAlignment(a.alignment, b.alignment.bytes, b.alignment.standard != 0);
    return mergePriority(a.initPriority, b.initPriority) && mergePriority(a.finiPriority, b.finiPriority) &&
           mergeArgument(src, ts, a.section, b.section) && mergeArgument(src, ts, a.alias, b.alias) &&
           mergeArgument(src, ts, a.label, b.label);
}

// A declarator asm label spells the exact linker name, including any
// Darwin leading underscore. C lookup continues to use the identifier.
inline Diagnostic readLinkLabel(DEV const uchar *src, DEV const Token *ts,
                                REF uint &i, REF Attributes &attrs) {
    if (ts[i].kind != Assembly) return Diagnostic{};
    if (ts[++i].kind != '(' || ts[++i].kind != StringToken || ts[i].numberType || !ts[i].value)
        return issue(ts[i], BadLinkLabel);
    Token text = attributeName(ts[i]);
    for (uint j = 0; j < text.value; ++j) {
        uint c = src[text.pos + j];
        if (!(word(c) || c == '$' || c == '.')) return issue(ts[i], BadLinkLabel);
    }
    if (attrs.label || ts[i + 1].kind != ')') return issue(ts[i], BadLinkLabel);
    attrs.label = i;
    i += 2;
    return Diagnostic{};
}

inline uint linkerBytes(Symbol f, DEV const Token *ts) {
    return f.attrs.label ? ts[f.attrs.label].value + 1 : linkName(ts[f.name]).value + 2;
}

// Diagnostic annotations have no code-generation effect. Check their
// spelling without making a "format" declaration an emission root.
inline bool formatIndex(DEV const Token *ts, REF uint &i, bool first) {
    uint parens = 0;
    while (ts[i].kind == '(') { ++i; ++parens; }
    Token t = ts[i];
    if (t.kind != Number || floating(t.numberType) || t.high || (first && !t.value)) return false;
    ++i;
    while (parens) {
        if (ts[i].kind != ')') return false;
        --parens;
        ++i;
    }
    return true;
}
inline bool formatAttribute(DEV const uchar *src, DEV const Token *ts, REF uint &i) {
    if (ts[i].kind != '(' || ts[++i].kind != Ident) return false;
    Token what = ts[i++];
    DEV const uchar *p = src + what.pos;
    uint n = what.value;
    if (n > 4 && p[0] == '_' && p[1] == '_' && p[n-2] == '_' && p[n-1] == '_') {
        p += 2;
        n -= 4;
    }
    if (!matches(p, n, "printf") && !matches(p, n, "scanf") && !matches(p, n, "strftime") &&
        !matches(p, n, "strfmon") && !matches(p, n, "gnu_printf") && !matches(p, n, "gnu_scanf")) return false;
    if (ts[i].kind != ',') return false;
    ++i;
    if (!formatIndex(ts, i, true) || ts[i].kind != ',') return false;
    ++i;
    if (!formatIndex(ts, i, false) || ts[i].kind != ')') return false;
    ++i;
    return true;
}

MC_NOINLINE inline Diagnostic readAttributes(DEV const uchar *src, DEV const Token *ts,
                                             REF uint &i, REF Attributes &attrs, bool member = false) {
    while (attributeStart(ts[i].kind)) {
        if (ts[i].kind == AlignSpec) {
            if (ts[i].high <= i) return issue(ts[i], BadAlignment);
            requestAlignment(attrs.alignment, ts[i].value, true);
            i = ts[i].high;
            continue;
        }
        if (ts[i].high) {
            uint flags = ts[i].value;
            if (flags & FallThrough) return issue(ts[i], BadAttribute);
            if ((flags & NoReturn) || ((flags & NoDiscard) &&
                (!i || !recordWord(ts[i - 1].kind)))) attrs.flags |= AttrFunctionOnly;
            i = ts[i].high;
            continue;
        }
        if (ts[++i].kind != '(' || ts[++i].kind != '(') return issue(ts[i], BadAttribute);
        ++i;
        while (ts[i].kind != ')') {
            Token name = ts[i++];
            if (name.kind != Ident && name.kind != Const) return issue(name, BadAttribute);
            DEV const uchar *p = src + name.pos;
            uint len = name.value;
            if (len > 4 && p[0] == '_' && p[1] == '_' && p[len-2] == '_' && p[len-1] == '_') {
                p += 2;
                len -= 4;
            }
            if (member && matches(p, len, "packed")) attrs.flags |= AttrPacked;
            else if (matches(p, len, "used")) attrs.flags |= AttrUsed;
            // No cloning or identical code folding pass runs in CMetal.
            // noipa also excludes these functions from both inliners.
            else if (matches(p, len, "noinline") || matches(p, len, "noipa")) attrs.flags |= AttrNoInline;
            else if (matches(p, len, "noclone") || matches(p, len, "no_icf") ||
                     matches(p, len, "nothrow") || matches(p, len, "pure") || matches(p, len, "const"))
                attrs.flags |= AttrFunctionOnly;
            else if (matches(p, len, "weak")) attrs.flags |= AttrWeak;
            else if (matches(p, len, "weak_import")) attrs.flags |= AttrWeakImport;
            else if (matches(p, len, "constructor") || matches(p, len, "destructor")) {
                uint priority = 65535;
                if (ts[i].kind == '(') {
                    ++i;
                    if (ts[i].kind != ')') {
                        Token amount = ts[i++];
                        priority = amount.value;
                        if (amount.kind != Number || amount.high || floating(amount.numberType) ||
                            priority < 101 || priority > 65535) return issue(amount, BadAttribute);
                    }
                    if (ts[i++].kind != ')') return issue(ts[i - 1], BadAttribute);
                }
                attrs.flags |= AttrHook;
                if (!mergePriority(p[0] == 'c' ? attrs.initPriority : attrs.finiPriority, priority))
                    return issue(name, AttributeConflict);
            } else if (matches(p, len, "visibility")) {
                if (ts[i].kind != '(' || ts[++i].kind != StringToken || ts[i].numberType)
                    return issue(ts[i], BadAttribute);
                Token arg = attributeName(ts[i]);
                if (matches(src + arg.pos, arg.value, "hidden")) attrs.flags |= AttrHidden;
                else if (matches(src + arg.pos, arg.value, "default")) attrs.flags |= AttrDefault;
                else return issue(ts[i], BadAttribute);
                if ((attrs.flags & AttrVisibility) == AttrVisibility) return issue(name, AttributeConflict);
                if (ts[++i].kind != ')') return issue(ts[i], BadAttribute);
                ++i;
            } else if (matches(p, len, "aligned")) {
                uint bytes = 16;
                if (ts[i].kind == '(') {
                    Token amount = ts[++i];
                    bytes = amount.value;
                    if (amount.kind != Number || amount.high || floating(amount.numberType) || !bytes ||
                        bytes > MaxAlignment || (bytes & (bytes - 1)) || ts[++i].kind != ')')
                        return issue(amount, BadAlignment);
                    ++i;
                }
                requestAlignment(attrs.alignment, bytes);
            } else if (matches(p, len, "format")) {
                if (!formatAttribute(src, ts, i)) return issue(name, BadAttribute);
            } else if (matches(p, len, "noreturn") || matches(p, len, "unused") ||
                       matches(p, len, "warn_unused_result")) {
                // CMetal has no fallthrough, unused or result-discard warnings.
            } else {
                bool section = matches(p, len, "section");
                if (!section && !matches(p, len, "alias")) return issue(name, BadAttribute);
                if (ts[i].kind != '(' || ts[++i].kind != StringToken || ts[i].numberType || !ts[i].value)
                    return issue(ts[i], BadAttribute);
                Token arg = attributeName(ts[i]);
                for (uint j = 0; j < arg.value; ++j) {
                    uint c = src[arg.pos + j];
                    if (section ? !(word(c) || c == '.' || c == '-' || c == '$' || c == ',')
                                : !(j ? word(c) : letter(c)))
                        return issue(ts[i], section ? BadSection : BadAlias);
                }
                if (!mergeArgument(src, ts, section ? attrs.section : attrs.alias, i)) return issue(ts[i], AttributeConflict);
                if (ts[++i].kind != ')') return issue(ts[i], BadAttribute);
                ++i;
            }
            if (ts[i].kind != ',') break;
            ++i;
        }
        if (ts[i].kind != ')' || ts[++i].kind != ')') return issue(ts[i], BadAttribute);
        ++i;
    }
    return Diagnostic{};
}

// Only record definitions and fields accept the packed attribute.
MC_NOINLINE inline Diagnostic memberAttributes(DEV const uchar *src, DEV const Token *ts,
                                              REF uint &i, REF MemberAttrs &layout) {
    Attributes attrs = {};
    Diagnostic d = readAttributes(src, ts, i, attrs, true);
    if (d.error) return d;
    if (attrs.alias || attrs.section || (attrs.flags & ~AttrPacked)) return issue(ts[i - 1], BadAttribute);
    layout.tight |= uint((attrs.flags & AttrPacked) != 0);
    requestAlignment(layout.alignment, attrs.alignment.bytes, attrs.alignment.standard != 0);
    return Diagnostic{};
}

// Automatic objects have no linker name or section.
MC_NOINLINE inline Diagnostic localAttributes(DEV const uchar *src, DEV const Token *ts, REF uint &i, REF Alignment &a) {
    Attributes attrs = {};
    Diagnostic d = readAttributes(src, ts, i, attrs);
    if (d.error) return d;
    if (attrs.alias || attrs.section || attrs.flags) return issue(ts[i - 1], BadAttribute);
    requestAlignment(a, attrs.alignment.bytes, attrs.alignment.standard != 0);
    return Diagnostic{};
}

// Match the common prefix once. The section field can occupy all 16
// bytes and the source slice does not include a terminator.
MC_NOINLINE inline bool reservedThreadSection(DEV const uchar *name, uint n) {
    if ((n != 12 && n != 13) || !matches(name, 9, "__thread_")) return false;
    return n == 12 ? matches(name + 9, 3, "bss") :
           (matches(name + 9, 4, "data") || matches(name + 9, 4, "vars"));
}

// A single name selects the usual Darwin segment for the entity. Also
// accept the native "segment,section" syntax. Section names occupy a
// fixed 16-byte field, with no trailing NUL for a full-length name.
MC_NOINLINE inline Diagnostic assignSection(DEV Unit *u, DEV CustomSection *sections,
        DEV const uchar *src, Token token, DEV Symbol &f) {
    DEV const uchar *name = src + token.pos + 1;
    uint n = token.value;
    bool code = f.storage == Routine;
    uint seg = code ? SegmentText : isConst(f.type) && !isVolatile(f.type) ? SegmentConst : SegmentData;
    uint split = 0;
    while (split < n && name[split] != ',') ++split;
    if (split < n) {
        if (matches(name, split, "__TEXT")) seg = SegmentText;
        else if (matches(name, split, "__DATA")) seg = SegmentData;
        else if (matches(name, split, "__DATA_CONST")) seg = SegmentConst;
        else return issue(token, BadSection);
        n -= split + 1;
        name += split + 1;
    }
    if (!n || n > 16 || (code && seg != SegmentText) ||
        (!code && seg != SegmentData && (!isConst(f.type) || isVolatile(f.type))))
        return issue(token, BadSection);
    if ((seg == SegmentText && (matches(name, n, "__text") || matches(name, n, "__const"))) ||
        (seg == SegmentData && (matches(name, n, "__data") || matches(name, n, "__bss") ||
                                matches(name, n, "__mod_init_func") || reservedThreadSection(name, n))))
        return issue(token, BadSection);

    CustomSection s = {};
    s.segment = seg;
    s.alignment = code ? 4 : 8;
    for (uint j = 0; j < n; ++j) {
        if (name[j] == ',') return issue(token, BadSection);
        s.name[j / 4] |= uint(name[j]) << ((j & 3) * 8);
    }
    for (uint j = 0; j < u->customCount; ++j) {
        DEV const CustomSection &other = sections[j];
        if (other.segment != seg || other.name[0] != s.name[0] || other.name[1] != s.name[1] ||
            other.name[2] != s.name[2] || other.name[3] != s.name[3]) continue;
        if (codeSection(other) != code) return issue(token, BadSection);
        f.attrs.section = j + 1;
        return Diagnostic{};
    }
    if (u->customCount == MaxCustomSections) return issue(token, SectionLimit);
    sections[u->customCount++] = s;
    f.attrs.section = u->customCount;
    return Diagnostic{};
}

// Resolve aliases after declarations have merged, so forward targets
// work and each alias receives its own nlist entry at the target address.
MC_NOINLINE inline Diagnostic bindAttributes(DEV Unit *u, DEV CustomSection *sections,
        DEV const uchar *src, DEV Token *ts, DEV Symbol *fs, DEV const uint *table,
        DEV const Records *records) {
    uint slots = tableSize(u->symbolCapacity);
    for (uint j = 0; j < u->symbols; ++j) {
        DEV Symbol &f = fs[j];
        Attributes a = f.attrs;
        if (!(a.flags || a.section || a.alias)) continue;
        if ((a.flags & (AttrNoInline | AttrFunctionOnly)) && f.storage) return issue(ts[f.name], BadAttribute);
        // These hints require a function declaration. Once checked they
        // neither inhibit ordinary inlining nor license removing calls.
        f.attrs.flags &= ~AttrFunctionOnly;
        if ((a.flags & AttrHook) && (f.storage || a.alias || !isVoid(f.type) || f.arity ||
                                     f.paramList == VariadicList || (a.flags & AssemblyBody)))
            return issue(ts[f.name], BadAttribute);
        u->subsections = 1;
        if ((a.flags & (AttrWeak | AttrWeakImport)) &&
            (f.local || ((a.flags & AttrWeakImport) && definedHere(f)))) return issue(ts[f.name], BadWeak);
        if (a.alias) {
            if (a.section || f.begin || f.block || f.storage > Imported || f.inlineOnly)
                return issue(ts[f.name], BadAlias);
            Token name = attributeName(ts[a.alias]);
            uint slot = bucket(src, name, slots);
            while (table[slot] != None && !sameName(src, name, ts[fs[table[slot]].name]))
                slot = (slot + 1) % slots;
            uint id = table[slot];
            if (id == None || !definedHere(fs[id]) || (fs[id].attrs.flags & ThreadStorage))
                return issue(ts[a.alias], BadAlias);
            Symbol current = f;
            DEV const Symbol &target = fs[id];
            if (f.storage == Routine ? (target.storage != Routine || !compatiblePrototype(records, target, current))
                                     : (target.storage == Routine || !compatibleType(f.type, target.type) ||
                                        (f.extent != target.extent && f.extent != None)))
                return issue(ts[a.alias], BadAlias);
            f.attrs.alias = id + 1;
        } else if (a.section) {
            if (!definedHere(f)) f.attrs.section = 0;
            else {
                Diagnostic d = assignSection(u, sections, src, ts[a.section], f);
                if (d.error) return d;
            }
        }
    }
    // Flatten chains in place. One complete walk is enough to detect a
    // cycle even if it does not contain the first name in the chain.
    for (uint j = 0; j < u->symbols; ++j) {
        uint target = fs[j].attrs.alias;
        if (!target) continue;
        for (uint n = 0; fs[target - 1].attrs.alias; ++n) {
            if (n >= u->symbols) return issue(ts[fs[j].name], AliasCycle);
            target = fs[target - 1].attrs.alias;
        }
        fs[j].attrs.alias = target;
        // Give a shared weak definition a non-coalescing local name.
        // Otherwise the linker can replace every name at this address
        // when just one of the weak names has a strong replacement.
        if (fs[j].attrs.flags & fs[target - 1].attrs.flags & AttrWeak)
            fs[target - 1].attrs.flags |= WeakBody;
    }
    return Diagnostic{};
}
} // namespace mc
