#pragma once
#include "parser.h"

namespace mc {

// A worker owns the header following each top-level ';' or '}' in its
// chunk. Allow a leading declaration and one that crosses the right edge.
enum : uint { HeadersPerChunk = ChunkSize / 4 + 2 };
struct Declaration {
    Symbol fn;
    Diagnostic diag;
    DeclSpec spec;
    Attributes prefix;
    uint slot, arrayParams, callbackParams; // one bit per adjusted parameter
    uint lateStatic; // the enclosing scope supplies the base type
};

// Preserve every start, including headers that overflow the parsed slots.
// The high bits distinguish block bindings and complete routines that
// can be installed directly if their hash slot is still empty.
enum : uint { BlockHeader = 1u << 31, ReadyHeader = 1u << 30 };
static_assert(MaxSource < ReadyHeader, "token offsets must leave room for header flags");
struct HeaderGroup {
    Declaration first;
    uint starts[HeadersPerChunk];
};

// Lowering does not use its code slice until indexing has finished.
// Borrow it for additional independently parsed headers per chunk, even
// when the backend was sized from exact token counts. Keep the original
// ordered path for pending type queries and the CPU reference.
struct ExtraHeaders {
    DEV Declaration *base;
    uint count;
};

inline ExtraHeaders extraHeaders(DEV const File &f, DEV const Records *records, DEV uint *code) {
#ifdef __METAL_VERSION__
    if (f.unit.diag.error || records->typeQueries) return {};
    uint words = codeBound(f.unit.tokens, functionLimit(f.unit.size));
    uint stride = uint(words * sizeof(uint) / sizeof(Declaration)) / chunksFor(f.unit.size);
    if (stride)
        return {reinterpret_cast<DEV Declaration *>(code + f.base.code), stride < 7 ? stride : 7u};
#else
    (void)f;
    (void)records;
    (void)code;
#endif
    return {};
}

// Both prototype parameters and separate parameter declarations apply
// the same array and function adjustments after the declarator name.
inline Diagnostic adjustParameter(DEV const Records *records, DEV const Token *ts,
                                  REF Declaration &d, REF uint &i, uint slot,
                                  uint type, uint extent, uint param) {
    REF Symbol &f = d.fn;
    if (isVoid(type) && ts[i].kind != '(') return issue(ts[i], ExpectedParam);
    if (param != None) f.params[slot] = param;
    if (ts[i].kind == '(') {
        // A function parameter adjusts to a pointer. Only the
        // ordered pass can intern its signature in Records.
        if (extent || functionType(type)) return issue(ts[i], BadCallback);
        d.callbackParams |= 1u << slot;
        if (param == None) f.params[slot] = i;
        if (!skipGroup(ts, i, '(', ')')) return issue(ts[i], ExpectedParen);
    } else if (variableRows(records, type) || (param != None && checkRowPointer(ts, i))) {
        if (ts[i].kind == '[') return issue(ts[i], BadArray);
        d.arrayParams |= 1u << slot;
    } else if (ts[i].kind == '[') {
        if (flexibleRecord(records, type)) return issue(ts[i], BadFlexible);
        if (extent) {
            type = arrayAlias(records, type, extent);
            if (type == None) return issue(ts[i], RowLimit);
        }
        d.arrayParams |= 1u << slot;
        uint pos = i + 1;
        uint q = parameterQualifiers(ts, pos);
        if (q == None || maxPointer(type) || !typeSize(records, type) ||
            !skipBound(ts, i))
            return issue(ts[i], BadArray);
        while (ts[i].kind == '[') if (!skipBound(ts, i)) return issue(ts[i], BadArray);
        type = qualify(type + Pointer, q);
    } else if (extent || functionType(type)) type += Pointer;
    finishDeclarator(ts, i, param);
    if (record(type) && !typeSize(records, type)) return issue(ts[i], IncompleteRecord);
    f.types[slot] = type;
    return Diagnostic{};
}

// C99 6.9.1. An identifier list fixes the calling order. The following
// declarations can use a different order or share a declaration specifier.
MC_NOINLINE inline Diagnostic identifierParameters(DEV const Records *records, DEV const uchar *src,
        DEV const Token *ts, REF Declaration &d, REF uint &i) {
    REF Symbol &f = d.fn;
    f.identifierList = i;
    for (;;) {
        if (f.arity == MaxArgs) return issue(ts[i], TooManyArgs);
        if (ts[i].kind != Ident || ts[i].alias) return issue(ts[i], IdentifierParameters);
        for (uint k = 0; k < f.arity; ++k)
            if (sameName(src, ts[i], ts[f.params[k]])) return issue(ts[i], DuplicateName);
        f.params[f.arity++] = i++;
        if (ts[i].kind != ',') break;
        ++i;
    }
    if (ts[i].kind != ')') return issue(ts[i], ExpectedParen);
    ++i;
    finishDeclarator(ts, i);

    uint remaining = None >> (MaxArgs - f.arity);
    while (ts[i].kind != '{') {
        bool reg = ts[i].kind == Register;
        if (reg) ++i;
        if (!typeStart(ts[i].kind) && !ts[i].alias) return issue(ts[i], IdentifierParameters);
        uint bound = 0;
        uint base = readBase(records, ts, i, bound);
        if (base == None) return issue(ts[i], ExpectedParam);
        for (;;) {
            uint extent = bound, type = pointers(records, ts, i, base, extent);
            if (type == None) return issue(ts[i], ExpectedParam);
            uint param = declaratorName(ts, i);
            if (param == None) return issue(ts[i], IdentifierParameters);
            uint slot = 0;
            while (slot < f.arity && !sameName(src, ts[param], ts[f.params[slot]])) ++slot;
            if (slot == f.arity) return issue(ts[param], IdentifierParameters);
            uint bit = 1u << slot;
            if (!(remaining & bit)) return issue(ts[param], DuplicateName);
            remaining &= ~bit;
            if (reg) f.registerParams |= bit;
            Diagnostic err = adjustParameter(records, ts, d, i, slot, type, extent, param);
            if (err.error) return err;
            if (ts[i].kind != ',') break;
            ++i;
        }
        if (ts[i].kind != ';') return issue(ts[i], IdentifierParameters);
        ++i;
    }
    if (remaining) return issue(ts[i], IdentifierParameters);
    return Diagnostic{};
}

MC_NOINLINE inline Diagnostic readHeader(DEV const uchar *src, DEV const Token *ts, DEV const Chunk *chunks,
                             DEV const Records *records,
                             uint i, uint n, bool first, REF Declaration &d) {
    REF Symbol &f = d.fn;
    if (first) {
        // Block bindings point at the storage word. Include any leading
        // attributes when indexing the same object for its data layout.
        if (f.block && (ts[i].kind == Static || ts[i].kind == Extern)) {
            while (i) {
                if (ts[i - 1].kind == ThreadSpec || functionSpecifier(ts[i - 1].kind)) { --i; continue; }
                if (ts[i - 1].kind == AttributeEnd) { i = ts[i - 1].high; continue; }
                if (ts[i - 1].kind != ')') break;
                uint j = i - 1, depth = 1;
                while (j && depth) {
                    uint k = ts[--j].kind;
                    depth += uint(k == ')');
                    depth -= uint(k == '(');
                }
                if (!j || depth || !attributeStart(ts[j - 1].kind)) break;
                i = j - 1;
            }
        }
        if (ts[i].kind == StaticAssert || ts[i].kind == Assembly) { f.name = i; return Diagnostic{}; }
        for (;;) {
            if (functionSpecifier(ts[i].kind)) {
                d.spec.functionSpecs |= ts[i++].kind == Inline ? SpecInline : SpecNoreturn;
            } else if (ts[i].kind == ThreadSpec) {
                if (d.prefix.flags & ThreadStorage) return issue(ts[i], BadThreadStorage);
                d.prefix.flags |= ThreadStorage;
                ++i;
            } else if (!d.spec.storage && (ts[i].kind == Static || ts[i].kind == Extern)) d.spec.storage = ts[i++].kind;
            else if (attributeStart(ts[i].kind)) {
                Diagnostic error = readAttributes(src, ts, i, d.prefix);
                if (error.error) return error;
            } else break;
        }
        // File-scope constexpr definitions have internal linkage even
        // without an explicit static storage specifier.
        if (ts[i].kind == ConstexprSpec) {
            if (d.spec.storage == Extern || (d.prefix.flags & ThreadStorage)) return issue(ts[i], BadConstexpr);
            if (!f.block) d.spec.storage = Static;
        }
        bool localStatic = f.block && d.spec.storage == Static;
        if (!typeStart(ts[i].kind) && !ts[i].alias &&
            !(localStatic && records->version >= C23 && ts[i].kind == Auto)) return issue(ts[i], BadTopLevel);
        if (localStatic) {
            Token spec = ts[skipQualifiers(ts, i)];
            d.lateStatic = typeQuery(spec.kind) || (spec.kind == Auto && records->version >= C23) ||
                           (spec.alias && typeAlias(records, spec.alias - 1).extent == DeferredBound);
        }
        d.spec.type = readBase(records, ts, i, d.spec.extent, d.lateStatic ? IntType : None);
        if (attributeStart(ts[i].kind)) {
            Diagnostic error = readAttributes(src, ts, i, d.prefix);
            if (error.error) return error;
        }
    } else {
        bool block = f.block != 0;
        f = Symbol{};
        if (block) f.block = i;
        ++i; // comma
        d.arrayParams = d.callbackParams = 0;
    }
    f.local = d.spec.storage == Static;
    f.attrs = d.prefix;
    if (attributeStart(ts[i].kind)) {
        Diagnostic error = readAttributes(src, ts, i, f.attrs);
        if (error.error) return error;
    }
    f.extent = d.spec.extent;
    f.type = pointers(records, ts, i, d.spec.type, f.extent);
    if (f.type == None) return issue(ts[i], BadType);
    if (incompleteEnum(f.type)) return issue(ts[i], UnknownEnum);
    if (variableRows(records, f.type)) return issue(ts[i], BadArray);
    f.name = declaratorName(ts, i);
    if (f.name == None) return issue(ts[i], ExpectedName);
    if (attributeStart(ts[i].kind)) {
        Diagnostic error = readAttributes(src, ts, i, f.attrs);
        if (error.error) return error;
    }
    if (!f.block) {
        // Functions and objects share the ordinary namespace with typedefs and enumerators.
        uint conflict = aliasAt(records, src, ts, ts[f.name], None - 1);
        if (conflict) {
            Alias a = typeAlias(records, conflict - 1);
            return issue(ts[a.name > f.name ? a.name : f.name], a.type == None ? EnumConflict : AliasConflict);
        }
    }
    if (functionType(f.type)) {
        Diagnostic label = readLinkLabel(src, ts, i, f.attrs);
        if (label.error) return label;
        if ((f.block && f.local) || f.extent || (ts[i].kind != ';' && ts[i].kind != ','))
            return issue(ts[i], BadType);
        uint name = f.name, local = f.local, block = f.block;
        Attributes attrs = f.attrs;
        f = callbackSignature(records, tagIndex(f.type));
        f.attrs = attrs;
        f.name = name;
        f.local = local;
        f.block = block;
        f.end = i;
        return Diagnostic{};
    }
    if (ts[i].kind != '(') {
        if (d.spec.functionSpecs & SpecInline) return issue(ts[f.name], BadInline);
        if (d.spec.functionSpecs & SpecNoreturn) return issue(ts[f.name], BadNoreturn);
        if (f.extent && ts[i].kind == '[') {
            f.type = arrayAlias(records, f.type, f.extent);
            if (f.type == None) return issue(ts[i], RowLimit);
            f.extent = 0;
        }
        // Keep the name, initializer interval and symbol ID stable. Only
        // the body can resolve a query involving a parameter or local.
        f.stride = d.lateStatic ? 0 : typeSize(records, f.type);
        Diagnostic err = readObject(src, ts, i, d.spec.storage == Extern, f, d.arrayParams,
                                    records->version, d.lateStatic);
        if (d.lateStatic) d.arrayParams = 0;
        return err;
    }
    if (f.extent) return issue(ts[f.name], BadType);
    f.inlineOnly = (d.spec.functionSpecs & SpecInline) && !d.spec.storage;
    if (indirectValue(f.type)) {
        f.stride = typeSize(records, f.type);
        if (!f.stride) return issue(ts[f.name], IncompleteRecord);
    }
    if (f.block && f.local) return issue(ts[i], BadStatement);
    f.type = signatureType(f.type);
    ++i;
    if (ts[i].kind == ')') f.paramList = records->version >= C23 ? FixedList : UnspecifiedList;
    else if (records->version >= C23 && ts[i].kind == Ellipsis) {
        f.paramList = VariadicList;
        ++i;
    } else if (records->version < C23 && ts[i].kind == Ident && !ts[i].alias && (ts[i + 1].kind == ')' || ts[i + 1].kind == ',')) {
        Diagnostic err = identifierParameters(records, src, ts, d, i);
        if (err.error) return err;
    } else {
        for (;;) {
            if (f.arity == MaxArgs) return issue(ts[i], TooManyArgs);
            i = skipAnnotations(ts, i);
            if (ts[i].kind == Register) {
                f.registerParams |= 1u << f.arity;
                ++i;
            }
            Token base = ts[skipQualifiers(ts, i)];
            if (base.alias) {
                for (uint k = 0; k < f.arity; ++k)
                    if (f.params[k] && sameName(src, base, ts[f.params[k]]))
                        return issue(base, ExpectedParam);
            }
            uint extent = 0;
            uint type = readType(records, ts, i, extent);
            if (type == VoidType && !f.arity && !f.registerParams && ts[i].kind == ')') break;
            if (type == None) return issue(ts[i], ExpectedParam);
            uint param = ts[i].kind == '(' && ts[i + 1].alias ? None : declaratorName(ts, i);
            if (param != None) {
                for (uint k = 0; k < f.arity; ++k)
                    if (f.params[k] && sameName(src, ts[param], ts[f.params[k]]))
                        return issue(ts[param], DuplicateName);
            }
            if (param != None) i = skipAnnotations(ts, i);
            Diagnostic err = adjustParameter(records, ts, d, i, f.arity, type, extent, param);
            if (err.error) return err;
            ++f.arity;
            if (ts[i].kind != ',') break;
            ++i;
            if (ts[i].kind == Ellipsis) {
                f.paramList = VariadicList;
                ++i;
                break;
            }
        }
    }
    if (!f.identifierList) {
        if (ts[i].kind != ')') return issue(ts[i], ExpectedParen);
        ++i;
        finishDeclarator(ts, i); // a function returning a callback or a row pointer
    }
    Diagnostic label = readLinkLabel(src, ts, i, f.attrs);
    if (label.error) return label;
    if (attributeStart(ts[i].kind)) {
        Diagnostic error = readAttributes(src, ts, i, f.attrs);
        if (error.error) return error;
    }
    if (ts[i].kind == ';' || ts[i].kind == ',') {
        f.end = i;
        return Diagnostic{};
    }
    if (ts[i].kind != '{') return issue(ts[i], MissingBody);
    if (f.block) return issue(ts[i], ExternDefinition);
    if (!first) return issue(ts[i], GroupedDefinition);
    if (records->version < C23)
        for (uint k = 0; k < f.arity; ++k)
            if (!f.params[k] || ts[f.params[k]].kind != Ident) return issue(ts[f.name], MissingParamName);
    // In a definition an empty list specifies zero parameters.
    if (f.paramList == UnspecifiedList) f.paramList = FixedList;
    f.begin = i;
    f.end = bodyEnd(ts, chunks, i + 1, n);
    if (f.end == None) return issue(ts[i], BadBrace);
    if (ts[f.end].kind == ',') return issue(ts[f.end], GroupedDefinition);
    if (literalSuffix(ts[f.end].kind)) return issue(ts[f.end], BadTopLevel);
    if (f.end - i > MaxBody) return issue(ts[f.name], LargeFunction);
    return Diagnostic{};
}

// A function prototype inside a block has external linkage by default.
// Parse just the return type and name here, leaving parameter validation
// and merging to the same path used by explicit extern declarations.
inline bool blockPrototype(DEV const Records *r, DEV const Token *ts, uint at) {
    if (!at || !(typeStart(ts[at].kind) || ts[at].alias || functionSpecifier(ts[at].kind))) return false;
    uint prev = ts[at - 1].kind;
    if (prev != '{' && prev != '}' && prev != ';') return false;
    uint i = at, extent = 0;
    while (functionSpecifier(ts[i].kind)) ++i;
    if (ts[i].kind == Extern || ts[i].kind == Static) return false;
    uint type = readBase(r, ts, i, extent);
    type = pointers(r, ts, i, type, extent);
    if (type == None || extent || declaratorName(ts, i) == None) return false;
    return functionType(type) || ts[i].kind == '(';
}

// An ordinary, complete routine declaration needs neither a deferred
// parameter adjustment nor a group continuation. Only the ordered worker
// can tell whether this name is new.
inline bool readyFunction(REF const Declaration &d, DEV const Token *ts) {
    REF const Symbol &f = d.fn;
    return !d.diag.error && !d.lateStatic && !d.arrayParams && !d.callbackParams &&
           !f.block && f.storage == Routine && !f.identifierList && !f.boundParams &&
           !f.extent && !f.init && !f.attrs.flags && !f.attrs.section && !f.attrs.alias &&
           !f.attrs.alignment.bytes && !f.attrs.alignment.standard &&
           ts[f.name].kind == Ident && (f.begin || ts[f.end].kind == ';');
}

inline void discover(DEV const Unit *u, DEV const uchar *src, DEV Chunk *chunks,
                     DEV const Token *ts, DEV HeaderGroup *decls, DEV uint *table, DEV const Records *records,
                     ExtraHeaders extra, uint id) {
    if (u->diag.error) return;
    uint slots = tableSize(u->symbolCapacity);
    uint blocks = chunksFor(u->size);
    for (uint j = id; j < slots; j += blocks) table[j] = None;

    int depth = chunks[id].depth;
    uint count = 0, first = chunks[id].first;
    // Iteration zero is the implicit boundary before the first source byte.
    for (uint k = 0; k <= chunks[id].count; ++k) {
        uint i = first + k;
        bool boundary = !id && !k;
        if (k) {
            uint kind = ts[i - 1].kind;
            depth += int(kind == '{') - int(kind == '}');
            boundary = !depth && (kind == ';' || kind == PackEnd || (kind == '}' && !ts[i - 1].value &&
                            ts[i].kind != ';' && ts[i].kind != ',' && !literalSuffix(ts[i].kind)));
        }
        if (i == u->tokens) break;
        if (boundary && ts[i].kind == Attribute) {
            uint next = skipAnnotations(ts, i);
            if (ts[next].kind == Typedef) i = next;
        }
        if (ts[i].kind == ';' || ts[i].kind == RecordDeclaration || (ts[i].kind == Typedef && !ts[i].high) ||
            ts[i].kind == PackPragma) continue;
        if (ts[i].kind == Enum && ts[ts[i].high].kind == ';') continue;
        // Only the chunk containing the storage specifier registers a
        // block declaration. Statics get private IDs, externs share IDs.
        bool block = depth > 0 && k < chunks[id].count &&
                     (ts[i].kind == Static || ts[i].kind == Extern || blockPrototype(records, ts, i));
        if (!boundary && !block) continue;
        if (count >= HeadersPerChunk) {
            decls[id].first.diag = issue(ts[i], Capacity);
            break;
        }
        // A semicolon may end a parameter declaration inside a file
        // header. Collect subsequent starts even if this candidate fails.
        decls[id].starts[count++] = i | (block ? BlockHeader : 0);
        if (count > extra.count + 1) continue;
        Declaration d = {};
        if (ts[i].kind != Typedef) {
            if (block) d.fn.block = i;
            d.diag = readHeader(src, ts, chunks, records, i, u->tokens, true, d);
            if (!d.diag.error) d.slot = bucket(src, ts[d.fn.name], slots);
            if (extra.count && readyFunction(d, ts)) decls[id].starts[count - 1] |= ReadyHeader;
        }
        if (count == 1) decls[id].first = d;
        else extra.base[id * extra.count + count - 2] = d;
    }
    chunks[id].headers = count;
}

// Turn each file-scope compound literal into an unnamed private object.
// The opening parenthesis carries its symbol ID. Parent initializers see a
// single lvalue and can skip the complete type and initializer in one step.
MC_NOINLINE inline Diagnostic staticCompounds(DEV Unit *u, DEV const uchar *src, DEV const Chunk *chunks,
                                              DEV Token *ts, DEV Symbol *fs, DEV Records *records,
                                              REF Parser &reader, uint parent) {
    uint first = u->symbols, start = fs[parent].init, end = fs[parent].end;
    reader.live = 0;
    for (uint brace = start + 1; brace < end; ++brace) {
        if (ts[brace].kind != '{' || ts[brace - 1].kind != ')') continue;
        uint open = brace - 1, depth = 1;
        while (open > start && depth) {
            uint k = ts[--open].kind;
            depth += uint(k == ')');
            depth -= uint(k == '(');
        }
        if (depth || !reader.startsType(open + 1)) return issue(ts[brace], StaticInit);
        uint i = open + 1;
        Symbol f = {};
        f.name = open;
        f.type = readType(records, ts, i, f.extent);
        if (f.type == None || isVoid(f.type) || functionType(f.type)) return issue(ts[open], BadType);
        if (ts[i].kind == '[' && ts[i + 1].kind == ']') {
            if (flexibleRecord(records, f.type)) return issue(ts[i], BadFlexible);
            if (maxPointer(f.type)) return issue(ts[i], BadArray);
            if (f.extent) f.type = defineRow(records, f.type, f.extent);
            if (f.type == None) return issue(ts[i], RowLimit);
            f.extent = None;
            i += 2;
            Diagnostic d = fixedRows(records, src, ts, i, f.type);
            if (d.error) return d;
        } else {
            Diagnostic d = fixedBound(records, src, ts, i, f.type, f.extent);
            if (d.error) return d;
        }
        if (i != brace - 1) return issue(ts[i], BadType);
        f.init = brace;
        f.end = bodyEnd(ts, chunks, brace + 1, end);
        if (f.end == None || f.end > end ||
            (f.end == brace + 2 && (records->version < C23 || f.extent == None))) return issue(ts[brace], StaticInit);
        f.local = 1;
        f.storage = Initialized;
        f.stride = typeSize(records, f.type);
        if (!f.stride) return issue(ts[open], IncompleteRecord);
        if (u->symbols >= u->symbolCapacity) return issue(ts[open], TooManySymbols);
        ts[open] = Token{StaticCompound, ts[open].pos, 0, 0, u->symbols, 0};
        fs[u->symbols++] = f;
    }

    // There is at least one token per initializer entry. Partition the
    // declaration's token-sized scratch slice among its object workers,
    // counting each nested literal as one token in its enclosing initializer.
    uint cursor = fs[parent].name;
    for (uint id = parent; id < u->symbols; id = id == parent ? first : id + 1) {
        DEV Symbol &f = fs[id];
        if (f.extent == None) {
            reader.unionCount = 0;
            f.extent = reader.inferredExtent(f);
            if (reader.result.diag.error) return reader.result.diag;
        }
        if (f.extent > MaxStaticBytes / f.stride) return issue(ts[f.name], StaticLimit);
        f.initialBase = cursor;
        for (uint i = f.init; i < f.end; ++cursor)
            i = ts[i].kind == StaticCompound ? fs[ts[i].high].end : i + 1;
        if (cursor > end) return issue(ts[f.name], Capacity);
        f.initialLimit = cursor;
    }
    return Diagnostic{};
}

inline Symbol libraryPrototype(uint k, uint character) {
    Symbol f = {};
    if (k >= LibAbort) {
        if (k == LibAbort || k == LibExit || k == LibFree) {
            f.type = VoidType;
            f.arity = uint(k != LibAbort);
            f.types[0] = k == LibFree ? Pointer : IntType;
        } else if (k >= LibAbs) {
            f.type = f.types[0] = k == LibAbs ? IntType : k == LibLabs ? LongType : LongLongType;
            f.arity = 1;
        } else {
            f.type = Pointer;
            f.arity = k == LibMalloc ? 1 : 2;
            f.types[0] = k == LibRealloc ? Pointer : SizeType;
            f.types[1] = SizeType;
        }
        return f;
    }
    uint p = k >= LibStrlen ? character + Pointer : Pointer;
    uint readOnly = p | ConstQual;
    f.type = k == LibStrlen ? SizeType : (k == LibMemcmp || k == LibStrcmp || k == LibStrncmp) ? IntType : p;
    f.arity = k == LibStrlen ? 1 : (k <= LibMemchr || k == LibStrncmp) ? 3 : 2;
    f.types[0] = k == LibMemcpy || k == LibMemmove || k == LibMemset || k == LibStrcpy ? p : readOnly;
    f.types[1] = k == LibMemset || k == LibMemchr || k == LibStrchr ? IntType : readOnly;
    f.types[2] = SizeType;
    return f;
}

// Merge in source order so symbol numbers, arena offsets and diagnostics
// are deterministic even when two headers declare the same function.
// File-scope assembly can precede its C declaration. Bind it only after
// indexing every prototype, before alias binding and definition counting.
MC_NOINLINE inline Diagnostic bindAssembly(DEV Unit *u, DEV const uchar *src, DEV Token *ts,
                                           DEV Symbol *fs, DEV uint *table, DEV Scratch *scratch,
                                           uint head, uint slots) {
    DEV a64::Block *b = &scratch->assembly;
    while (head != None) {
        uint at = head;
        head = ts[at].high;
        uint i = at + 1;
        if (ts[i].kind != '(') return issue(ts[i], BadAsm);
        uint begin = i++;
        uint error = a64::templateText(b, src, ts, i);
        if (error) return issue(ts[at], error);
        if (ts[i].kind != ')' || ts[i + 1].kind != ';') return issue(ts[i], BadAsm);
        uint end = i + 1;
        if (end - begin > MaxBody) return issue(ts[at], LargeFunction);
        a64::Reader reader = {b, src, ts, 0, 0, 0, true};
        uint start = 0, bytes = 0;
        bool exported = false;
        if (!reader.header(start, bytes, exported)) return issue(ts[begin + 1], BadAsmDefinition);
        uint pos = a64::sourceName(b, src, ts, begin + 1, start, bytes);
        if (pos == None) return issue(ts[begin + 1], BadAsmDefinition);
        Token name = {Ident, pos, bytes, 0, 0, 0};
        uint slot = bucket(src, name, slots);
        while (table[slot] != None && !sameName(src, name, ts[fs[table[slot]].name]))
            slot = (slot + 1) % slots;
        uint id = table[slot];
        if (id == None) {
            if (u->symbols >= u->symbolCapacity) return issue(name, TooManySymbols);
            table[slot] = id = u->symbols++;
            // Without a C prototype the symbol can be linked from another
            // object, but it is not an implicit C function declaration.
            ts[at] = name;
            fs[id] = Symbol{};
            fs[id].name = at;
            fs[id].local = !exported;
            fs[id].fileExtent = NoFileDeclaration;
        }
        DEV Symbol &f = fs[id];
        if (f.begin) return issue(name, DuplicateFunction);
        if (f.storage || f.attrs.alias || f.attrs.section || f.boundParams || bool(f.local) == exported)
            return issue(name, BadAsmDefinition);
        f.begin = begin;
        f.end = end;
        f.owner = reader.at;
        // A short template can never encode more words than source bytes.
        // Keep the whole-file arena bound valid even for a tiny malformed
        // definition, so the parser can report the actual assembly error.
        uint budget = 0;
        while (budget < MaxAsmWords && b->text[reader.at + budget]) ++budget;
        f.extent = budget;
        f.inlineOnly = 0;
        f.attrs.flags |= AssemblyBody | AttrUsed;
        f.irBase = u->irCapacity;
        f.codeBase = u->codeCapacity;
        u->irCapacity += irLimit(f);
        u->codeCapacity += codeLimit(f);
        ++u->definitions;
        u->localCount += f.local;
    }
    return Diagnostic{};
}

// Keep the ordered pass small. Resolving a bound can invoke the whole
// expression parser, whereas most declarations only need a symbol lookup.
// A file-level signature records fixed extents and wildcard VLA
// dimensions. The body parser instantiates private strides at entry.
MC_NOINLINE inline Diagnostic parameterRows(DEV Records *records, DEV Token *ts,
                                         REF Parser &reader, REF uint &type, bool definition) {
    uint first = reader.i, element = type;
    uint bounds[MaxDimensions - 1], count = 0;
    while (reader.kind() == '[') {
        uint open = reader.i++;
        if (count == MaxDimensions - 1) return issue(ts[open], RowLimit);
        if (reader.kind() == '*' && ts[reader.i + 1].kind == ']') {
            if (definition) return issue(ts[open], BadArray);
            bounds[count++] = DeferredBound;
            reader.i += 2;
            continue;
        }
        if (reader.kind() == ']') return issue(ts[open], BadArray);
        uint n = reader.integerConstant(true, None, false, true).low;
        if (reader.result.diag.error) return reader.result.diag;
        if (n == DeferredBound) {
            reader.i = open;
            skipBound(ts, reader.i);
        }
        bounds[count++] = n;
    }
    while (count) {
        type = defineRow(records, type, bounds[--count]);
        if (type == None) return issue(ts[first], RowLimit);
    }
    if (variableRows(records, type)) ts[first].value = element;
    return Diagnostic{};
}

MC_NOINLINE inline void declarationBounds(DEV Unit *u, DEV const uchar *src, DEV Token *ts,
        DEV Records *records, REF Parser &reader, REF Symbol &f, uint arrays,
        uint binding, REF uint &lastPrototype) {
    // The header pass has checked the brackets. Visit them in order,
    // even on unnamed parameters, using only preceding declarations.
    // Block statics need the enclosing function's live locals.
    reader.live = 0;
    reader.i = f.name + 1;
    uint checks = 0;
    for (uint rank = 0; arrays; ++rank) {
        uint p = f.identifierList ? ts[f.identifierList + 2 * rank].high : rank;
        if (arrays & (1u << p)) {
            arrays &= ~(1u << p);
            bool pointed = !f.storage && (variableRows(records, f.types[p]) ||
                (f.params[p] && checkRowPointer(ts, f.params[p] + 1)));
            if (f.params[p]) reader.i = f.params[p] + 1;
            while (reader.i < u->tokens && ts[reader.i].kind != '[') {
                if (ts[reader.i].kind == ')' && ts[reader.i].numberType &&
                    !(pointed && checkRowPointer(ts, reader.i)))
                    finishDeclarator(ts, reader.i);
                else ++reader.i;
            }
            if (reader.i == u->tokens) { u->diag = issue(ts[f.name], BadArray); return; }
            uint open = reader.i++, bound = 0, inner = 0;
            if (!f.storage && !pointed) parameterQualifiers(ts, reader.i);
            if (pointed) {
                if (!ts[open].high) { u->diag = issue(ts[open], BadArray); return; }
                uint element = ts[open].value;
                reader.i = open;
                u->diag = parameterRows(records, ts, reader, element, f.begin != 0);
                if (u->diag.error) return;
                if (variableRows(records, element) || binding) inner = open;
                f.types[p] = (f.types[p] & TypeMask) | (element & ~TypeMask);
            } else if (f.block) {
                reader.i = open;
                skipBound(ts, reader.i); // the body parser owns the outer bound
            } else if (!f.storage && reader.kind() == '*' && ts[reader.i + 1].kind == ']') {
                if (f.begin || ts[open + 1].kind == Static || ts[reader.i - 1].kind == Static) {
                    u->diag = issue(ts[open], BadArray);
                    return;
                }
                reader.i += 2;
            } else if (!reader.take(']')) {
                // An enclosing function can shadow an apparent constant.
                // Its parser has the live locals needed to decide.
                ConstValue size = {};
                if (binding && !f.storage) size.low = DeferredBound;
                else size = reader.integerConstant(true, None, false, !f.storage);
                if (reader.result.diag.error) { u->diag = reader.result.diag; return; }
                if (size.low == DeferredBound) {
                    bound = reader.i;
                    reader.i = open;
                    skipBound(ts, reader.i);
                } else if (f.storage) {
                    if (size.low > MaxStaticBytes / f.stride) {
                        u->diag = issue(ts[f.name], StaticLimit);
                        return;
                    }
                    f.extent = size.low;
                }
            }
            if (reader.kind() == '[') {
                if (f.storage) {
                    u->diag = fixedRows(records, src, ts, reader.i, f.type);
                    if (u->diag.error) return;
                    f.stride = typeSize(records, f.type);
                    if (f.extent < DeferredBound && f.extent > MaxStaticBytes / f.stride) {
                        u->diag = issue(ts[f.name], StaticLimit);
                        return;
                    }
                } else {
                    uint first = reader.i, element = pointee(f.types[p]);
                    u->diag = parameterRows(records, ts, reader, element, f.begin != 0);
                    if (u->diag.error) return;
                    if (variableRows(records, element)) inner = first;
                    f.types[p] = qualify(element + Pointer, qualifiers(f.types[p]));
                }
            }
            if (bound || inner) {
                if (f.begin) {
                    f.boundParams |= 1u << p;
                    // An unnamed C23 parameter still evaluates its bounds.
                    // Save the opening bracket in place of its missing name.
                    if (!f.params[p]) f.params[p] = open;
                } else {
                    // Preserve the parameter list through the last bound.
                    // A zero offset skips that part of the declarator.
                    for (uint k = checks; k <= p; ++k)
                        reader.initials[f.name + k + 1] = Initial{f.params[k], f.types[k],
                            k == p ? bound : 0, (f.registerParams >> k) & 1, k == p ? inner : 0};
                    checks = p + 1;
                }
            }
        }
        if (f.params[p] && ts[f.params[p]].kind == Ident)
            reader.scratch->locals[reader.live++] = Local{f.params[p], f.types[p], None, 0, None,
                                                 (f.registerParams >> p) & 1};
    }
    if (checks) {
        // A prototype has room for one record per parameter plus its
        // name. Preserve its own scope even across later redeclarations.
        reader.initials[f.name] = Initial{checks, 0, u->symbols, 0, 0};
        if (binding) ts[binding].alias = f.name;
        else {
            if (lastPrototype) reader.initials[lastPrototype].target = f.name;
            else u->prototypes = f.name;
            lastPrototype = f.name;
        }
    }
    if (!f.block && f.extent == None && f.init) {
        f.extent = reader.inferredExtent(f);
        if (reader.result.diag.error) { u->diag = reader.result.diag; return; }
    }
}

inline void reserveFunction(DEV Unit *u, DEV Symbol &f, uint id, REF uint &owner) {
    if (!f.begin) return;
    owner = id;
    f.irBase = u->irCapacity;
    f.codeBase = u->codeCapacity;
    u->irCapacity += irLimit(f);
    u->codeCapacity += codeLimit(f);
    ++u->definitions;
    u->localCount += f.local;
}

MC_NOINLINE inline void mergeDeclaration(DEV Unit *u, DEV const uchar *src, DEV Token *ts,
        DEV Symbol *fs, DEV uint *table, DEV Records *records, REF Symbol &f,
        uint slot, uint slots, uint binding, REF uint &owner) {
    Token name = ts[f.name];
    while (!f.block && table[slot] != None && !sameName(src, name, ts[fs[table[slot]].name]))
        slot = (slot + 1) % slots;
    uint id = f.block ? None : table[slot];
    if ((f.attrs.flags & ThreadStorage) && (!f.storage || f.attrs.section || f.attrs.alias)) {
        u->diag = issue(name, BadThreadStorage);
        return;
    }
    if (id != None && ((fs[id].attrs.flags ^ f.attrs.flags) & ThreadStorage)) {
        u->diag = issue(name, ThreadMismatch);
        return;
    }
    if (f.attrs.flags || f.attrs.section || f.attrs.alias) u->subsections = 1;
    if (id != None && (u->subsections || f.attrs.label || fs[id].attrs.label ||
                       f.attrs.alignment.bytes || fs[id].attrs.alignment.bytes)) {
        Alignment prior = fs[id].attrs.alignment, next = f.attrs.alignment;
        if (prior.standard && prior.bytes && ((next.standard && next.bytes && prior.bytes != next.bytes) ||
            (fs[id].storage == Imported && f.storage >= Tentative && (!next.standard || !next.bytes)))) {
            u->diag = issue(name, BadAlignment);
            return;
        }
        if (!mergeAttributes(src, ts, f.attrs, fs[id].attrs)) { u->diag = issue(name, AttributeConflict); return; }
        fs[id].attrs = f.attrs;
    }
    f.fileExtent = binding ? NoFileDeclaration : f.extent;
    if (binding) {
        // Keep the lexical declarator even when merging with a
        // stronger file declaration changes the symbol's tokens.
        ts[binding].value = id == None ? u->symbols : id;
        ts[binding].numberType = f.name;
        ts[binding].high = f.end;
        // An earlier file declaration can complete this bound.
        // An extern in another function cannot.
        uint bound = f.extent;
        if (bound == None && id != None && fs[id].fileExtent != NoFileDeclaration)
            bound = fs[id].fileExtent;
        ts[f.name].numberType = bound;
        if (id != None) f.local = fs[id].local;
    }
    if (id == None) {
        if (u->symbols >= u->symbolCapacity) { u->diag = issue(name, TooManySymbols); return; }
        id = u->symbols++;
        if (f.block) {
            if (owner == None || f.block >= fs[owner].end) {
                u->diag = issue(name, BadStatement);
                return;
            }
            f.owner = owner;
            ts[f.block].value = id;
        } else table[slot] = id;
    } else if (fs[id].storage || f.storage) {
        Symbol prior = fs[id];
        if (f.storage == Imported) f.local = prior.local;
        PointerContext{records}.complete(prior.type, f.type);
        if (!prior.storage || !f.storage || !compatibleType(prior.type, f.type) || prior.local != f.local ||
            bool(prior.extent) != bool(f.extent) ||
            (prior.extent != None && f.extent != None && prior.extent != f.extent)) {
            u->diag = issue(name, BadObject);
            return;
        }
        if (prior.storage == Initialized && f.storage == Initialized) {
            u->diag = issue(name, DuplicateObject);
            return;
        }
        uint extent = f.extent == None ? prior.extent : f.extent;
        uint visible = f.fileExtent;
        if (binding || (visible == None && prior.fileExtent != NoFileDeclaration))
            visible = prior.fileExtent;
        if (prior.storage >= f.storage) f = prior;
        f.extent = extent;
        f.fileExtent = visible;
    } else {
        // A function declaration with no storage specifier has
        // the same linkage rules as extern (C99 6.2.2p4-5).
        if (!f.local && fs[id].local) f.local = 1;
        if (fs[id].local != f.local || !compatiblePrototype(records, fs[id], f)) {
            u->diag = issue(name, BadSignature);
            return;
        }
        // C99 gives an inline definition external emission if any
        // file-scope declaration uses extern or omits inline.
        if (!binding) {
            fs[id].fileExtent = 0;
            fs[id].inlineOnly &= f.inlineOnly;
        }
        if (!f.begin) {
            // Retain the more informative list across redeclarations.
            // Preserve the original binding, attributes and linkage.
            if (fs[id].paramList == UnspecifiedList && f.paramList == FixedList) {
                fs[id].paramList = FixedList;
                fs[id].arity = f.arity;
                fs[id].type = f.type;
                for (uint k = 0; k < f.arity; ++k) fs[id].types[k] = f.types[k];
            }
            return;
        }
        f.inlineOnly = fs[id].inlineOnly;
        if (fs[id].begin) { u->diag = issue(name, DuplicateFunction); return; }
    }
    if (f.begin && f.end - codeStart(f) > MaxBody) { u->diag = issue(ts[f.name], LargeFunction); return; }
    fs[id] = f;
    reserveFunction(u, fs[id], id, owner);
}

MC_NOINLINE inline void bindBuiltins(DEV Unit *u, DEV const uchar *src, DEV const Chunk *chunks,
        DEV Token *ts, DEV Symbol *fs, DEV uint *table, uint slots) {
    // Share regular prototypes with library headers when available. Otherwise
    // install an import private to the builtin, without making the plain
    // C spelling visible. Unused imports never reach the object file.
    uint library[LastLibrary - LibMemcpy + 1] = {};
    for (uint b = 0; b * ChunkSize < u->size; ++b) {
        if (!(chunks[b].flags & HasLibcalls)) continue;
        uint end = chunks[b].first + chunks[b].count;
        for (uint i = chunks[b].first; i < end; ++i) {
            uint k = ts[i].kind;
            if (!libraryBuiltin(k)) continue;
            if (!library[k - LibMemcpy]) {
                Symbol f = libraryPrototype(k, u->plainChar);
                Token name = linkName(ts[i]);
                uint slot = bucket(src, name, slots);
                while (table[slot] != None && !sameName(src, name, ts[fs[table[slot]].name]))
                    slot = (slot + 1) % slots;
                uint id = table[slot];
                if (id != None) {
                    if (fs[id].storage || !sameSignature(fs[id], f)) { u->diag = issue(ts[i], BadSignature); return; }
                } else {
                    if (u->symbols >= u->symbolCapacity) { u->diag = issue(ts[i], TooManySymbols); return; }
                    id = u->symbols++;
                    f.name = i;
                    fs[id] = f;
                }
                library[k - LibMemcpy] = id + 1;
            }
            ts[i].high = library[k - LibMemcpy];
        }
    }
}

#ifdef __METAL_VERSION__
// For a file of independent routine headers the symbol order and both
// arenas are prefix sums. Fill the disjoint ranges in parallel, leaving
// just collision handling to the ordered lane. Until that succeeds the
// unit is unchanged and the ordered parser can replace all scratch data.
inline bool indexRoutines(DEV Unit *u, DEV const uchar *src, DEV const Token *ts,
                          DEV const Chunk *chunks, DEV const HeaderGroup *decls, ExtraHeaders extra,
                          DEV Symbol *fs, DEV uint *table, DEV Op *ir, uint lane, uint width) {
    if (!extra.count || u->symbols || u->subsections) return false;
    uint blocks = chunksFor(u->size), count = 0;
    bool valid = true;
    for (uint b = lane; b < blocks; b += width) {
        uint n = chunks[b].headers;
        count += n;
        if ((chunks[b].flags & HasLibcalls) || n > extra.count + 1 ||
            (n && decls[b].first.diag.error)) valid = false;
        for (uint j = 0; j < n; ++j)
            if (!(decls[b].starts[j] & ReadyHeader)) valid = false;
    }
    count = metal::simd_sum(count);
    if (!metal::simd_all(valid) || count < width || count > u->tokens || count > u->symbolCapacity)
        return false;

    uint symbols = 0, irWords = 0, codeWords = 0, definitions = 0, locals = 0;
    for (uint first = 0; first < blocks; first += width) {
        uint b = first + lane, n = b < blocks ? chunks[b].headers : 0;
        uint id = symbols + metal::simd_prefix_exclusive_sum(n);
        symbols += metal::simd_sum(n);
        uint moreIR = 0, moreCode = 0;
        for (uint j = 0; j < n; ++j) {
            DEV const Declaration &d = !j ? decls[b].first : extra.base[b * extra.count + j - 1];
            // The IR arena already holds at least one slot per token.
            // Body parsing will overwrite this temporary list of buckets.
            ir[id + j].arg = d.slot;
            DEV Symbol &f = fs[id + j];
            f = d.fn;
            if (f.inlineOnly || (f.local && !f.begin)) valid = false;
            if (!f.begin) continue;
            f.irBase = moreIR;
            f.codeBase = moreCode;
            moreIR += irLimit(f);
            moreCode += codeLimit(f);
            ++definitions;
            locals += f.local;
        }
        uint startIR = irWords + metal::simd_prefix_exclusive_sum(moreIR);
        uint startCode = codeWords + metal::simd_prefix_exclusive_sum(moreCode);
        irWords += metal::simd_sum(moreIR);
        codeWords += metal::simd_sum(moreCode);
        for (uint j = 0; j < n; ++j) {
            DEV Symbol &f = fs[id + j];
            if (!f.begin) continue;
            f.irBase += startIR;
            f.codeBase += startCode;
        }
    }
    metal::simdgroup_barrier(metal::mem_flags::mem_device);
    if (!metal::simd_all(valid)) return false;
    definitions = metal::simd_sum(definitions);
    locals = metal::simd_sum(locals);

    uint slots = tableSize(u->symbolCapacity);
    if (!lane) {
        for (uint id = 0; id < symbols; ++id) {
            uint slot = ir[id].arg;
            while (table[slot] != None && !sameName(src, ts[fs[id].name], ts[fs[table[slot]].name]))
                slot = (slot + 1) % slots;
            if (table[slot] != None) { valid = false; break; }
            table[slot] = id;
        }
    }
    if (!metal::simd_all(valid)) {
        // A repeated name needs the ordinary declaration merge, including
        // its linkage checks, prototype completion and diagnostic order.
        metal::simdgroup_barrier(metal::mem_flags::mem_device);
        for (uint i = lane; i < slots; i += width) table[i] = None;
        metal::simdgroup_barrier(metal::mem_flags::mem_device);
        return false;
    }
    if (!lane) {
        u->prototypes = 0;
        u->symbols = symbols;
        u->irCapacity = irWords;
        u->codeCapacity = codeWords;
        u->definitions = definitions;
        u->localCount = locals;
    }
    return true;
}
#endif

inline void declarations(DEV Unit *u, DEV const uchar *src, DEV const Chunk *chunks,
                         DEV Token *ts, DEV Symbol *fs, DEV uint *table,
                         DEV const HeaderGroup *decls, DEV Records *records, DEV Scratch *scratch,
                         DEV Initial *initials, DEV CustomSection *sections, DEV Op *ir,
                         ExtraHeaders extra) {
    if (u->diag.error) return;
    uint slots = tableSize(u->symbolCapacity);
    uint owner = None, assembly = None;
    Parser reader = {};
    reader.allowPointerSign = u->allowPointerSign;
    reader.src = src;
    reader.ts = ts;
    reader.fs = fs;
    reader.table = table;
    reader.slots = slots;
    reader.records = records;
    reader.scratch = scratch;
    reader.initials = initials;
    // The body workers have not started yet. A file-scope typeof can
    // borrow the file's IR reservation to type-check its operand.
    if (records->typeQueries) {
        reader.queries = ts;
        reader.fileTypes = records;
        reader.ir = ir;
        reader.limit = irBound(u->tokens, functionLimit(u->size));
    }
    u->prototypes = 0;
    uint lastPrototype = 0, afterHeader = 0;
    for (uint b = 0; b * ChunkSize < u->size; ++b) {
        // One header slot per declaration, independent of list length.
        // Capture the next separator before merging can replace f with
        // a stronger declaration from a different source position.
        Declaration d = {};
        uint comma = 0;
        for (uint j = 0; comma || j < chunks[b].headers;) {
            uint pos = comma;
            if (!comma) {
                uint start = decls[b].starts[j++];
                pos = start & ~(BlockHeader | ReadyHeader);
                if (pos < afterHeader) continue;
                if (j <= 1 + extra.count) {
                    DEV const Declaration &saved = j == 1 ? decls[b].first : extra.base[b * extra.count + j - 2];
                    // Publish straight from the header buffer. Repeated
                    // names, hash collisions and full tables take the
                    // normal merge and diagnostic path below.
                    if ((start & ReadyHeader) && !saved.diag.error && table[saved.slot] == None &&
                        u->symbols < u->symbolCapacity) {
                        uint id = u->symbols++;
                        table[saved.slot] = id;
                        fs[id] = saved.fn;
                        reserveFunction(u, fs[id], id, owner);
                        continue;
                    }
                    d = saved;
                } else {
                    d = Declaration{};
                    if (start & BlockHeader) d.fn.block = pos;
                }
            }
            bool rescan = false;
            if (reader.queries && !d.fn.block && ts[pos].kind != StaticAssert && ts[pos].kind != Assembly) {
                reader.live = 0;
                reader.i = pos;
                if (ts[pos].kind == Typedef) {
                    reader.instantiateAliases(ts[pos].value);
                    if (reader.result.diag.error) { u->diag = reader.result.diag; return; }
                    continue;
                }
                reader.resolveQueries(pos + uint(comma != 0), Parser::QueryHeader);
                if (!comma && !reader.result.diag.error && records->version >= C23)
                    reader.inferObject(pos);
                if (reader.result.diag.error) { u->diag = reader.result.diag; return; }
                // An earlier header worker may have seen a pending typedef
                // or a specifier which depended on preceding declarations.
                if (!comma && j == 1 && d.diag.error) {
                    d = Declaration{};
                    rescan = true;
                }
            }
            if (comma || j > extra.count + 1 || rescan) {
                d.diag = readHeader(src, ts, chunks, records, pos, u->tokens, !comma, d);
                if (!d.diag.error) d.slot = bucket(src, ts[d.fn.name], slots);
            }
            if (d.diag.error) { u->diag = d.diag; return; }
            Symbol f = d.fn;
            if (f.identifierList) afterHeader = f.begin + 1;
            if (ts[f.name].kind == Assembly) {
                ts[f.name].high = assembly;
                assembly = f.name;
                continue;
            }
            if (ts[f.name].kind == StaticAssert) {
                reader.live = 0;
                reader.i = f.name;
                reader.staticAssertion();
                if (reader.result.diag.error) { u->diag = reader.result.diag; return; }
                continue;
            }
            comma = !f.begin && ts[f.end].kind == ',' ? f.end : 0;
            if (d.lateStatic && f.attrs.section) { u->diag = issue(ts[f.name], BadSection); return; }
            if (!d.lateStatic && (f.attrs.alignment.bytes || f.attrs.alignment.standard)) {
                if (!f.storage || !validAlignment(f.attrs.alignment, typeAlignment(records, f.type))) {
                    u->diag = issue(ts[f.name], BadAlignment);
                    return;
                }
            }
            if (f.extent && flexibleRecord(records, f.type)) {
                u->diag = issue(ts[f.name], BadFlexible);
                return;
            }
            uint binding = 0;
            if (f.block && d.spec.storage != Static) {
                if (!d.spec.storage && f.storage) { u->diag = issue(ts[f.name], BadStatement); return; }
                if (f.init || f.begin) { u->diag = issue(ts[f.name], ExternDefinition); return; }
                if (owner == None || f.block >= fs[owner].end) {
                    u->diag = issue(ts[f.name], BadStatement);
                    return;
                }
                binding = f.block;
                ts[binding].alias = 0;
                if (!d.spec.storage && ts[binding].kind != ',') ts[binding].kind = Extern;
                f.block = 0;
            }
            if (d.callbackParams) {
                for (uint p = 0; p < f.arity; ++p) {
                    if (!(d.callbackParams & (1u << p))) continue;
                    uint pos = f.params[p];
                    if (ts[pos].kind == '(') f.params[p] = 0;
                    else {
                        ++pos;
                        while (ts[pos].kind == ')') ++pos;
                    }
                    u->diag = callbackParameters(records, src, ts, pos, f.types[p]);
                    if (u->diag.error) return;
                }
            }
            if (f.identifierList) {
                // Keep ABI slots in identifier order. Bounds and scope
                // follow declaration order, which can be different.
                for (uint p = 0; p < f.arity; ++p) {
                    uint rank = 0;
                    for (uint k = 0; k < f.arity; ++k) rank += uint(f.params[k] < f.params[p]);
                    ts[f.identifierList + 2 * rank].high = p;
                }
            }
            uint arrays = !f.block && f.extent == DeferredBound ? 1 : d.arrayParams;
            if (arrays || (!f.block && f.extent == None && f.init)) {
                declarationBounds(u, src, ts, records, reader, f, arrays, binding, lastPrototype);
                if (u->diag.error) return;
            }
            if (f.identifierList) {
                // Publish the incoming ABI types. The first list of
                // names has room to retain any narrower local types.
                for (uint p = 0; p < f.arity; ++p) {
                    uint t = f.types[p];
                    uint abi = defaultArgumentType(t);
                    ts[f.identifierList + 2 * p].numberType = abi != t ? t : 0;
                    f.types[p] = abi;
                }
            }
            mergeDeclaration(u, src, ts, fs, table, records, f, d.slot, slots, binding, owner);
            if (u->diag.error) return;
        }
    }
    if (assembly != None) {
        u->diag = bindAssembly(u, src, ts, fs, table, scratch, assembly, slots);
        if (u->diag.error) return;
    }
    if (u->subsections) {
        u->diag = bindAttributes(u, sections, src, ts, fs, table, records);
        if (u->diag.error) return;
    }
    for (uint k = 0; k < u->symbols; ++k) {
        if (fs[k].attrs.alias) {
            if (fs[k].storage == Routine) ++u->definitions;
            else ++u->objects;
            u->localCount += fs[k].local;
            continue;
        }
        if (fs[k].storage != Routine) {
            if (fs[k].initialBase == None) {
                u->diag = staticCompounds(u, src, chunks, ts, fs, records, reader, k);
                if (u->diag.error) return;
            }
            if (fs[k].block) fs[k].inlineOnly = fs[fs[k].owner].inlineOnly;
            if (fs[k].storage == Tentative && fs[k].extent == None) fs[k].extent = 1;
            if (definedHere(fs[k])) {
                // Keep natural record alignment on the symbol for data layout.
                uint align = typeAlignment(records, fs[k].type);
                if (align > 8 && align > fs[k].attrs.alignment.bytes) fs[k].attrs.alignment.bytes = align;
                ++u->objects;
                u->localCount += fs[k].local;
            }
            continue;
        }
        if (fs[k].local && !fs[k].begin) { u->diag = issue(ts[fs[k].name], MissingBody); return; }
        if (fs[k].inlineOnly && fs[k].begin) --u->definitions;
    }
    bindBuiltins(u, src, chunks, ts, fs, table, slots);
    // Declarations without definitions still produce an empty Mach-O
    // object. They are common when a configuration disables a module.
    if (!u->tokens) u->diag = Diagnostic{EmptyUnit, u->size};
}
} // namespace mc
