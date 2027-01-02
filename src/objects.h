#pragma once
#include "types.h"
#include "attributes.h"

namespace mc {

// Only outer conditionals can hide a comma at the current level. A colon
// inside parentheses may belong to a nested _Generic association.
struct Delimiters {
    uint groups = 0, questions = 0;
    bool empty() const { return !groups && !questions; }
    bool advance(uint k) {
        if (k == '(' || k == '[' || k == '{') ++groups;
        if (k == ')' || k == ']' || k == '}') {
            if (!groups) return false;
            --groups;
        }
        if (!groups && k == '?') ++questions;
        if (!groups && k == ':') {
            if (!questions) return false;
            --questions;
        }
        return true;
    }
};

// A generic selection performs lvalue, array and function conversions,
// without the integer promotions. Array and function expressions already
// have pointer types. Pointee qualifiers must survive this conversion.
inline uint genericControl(uint type) {
    return signatureType(type) & ~(ZeroFlag | (isAtomic(type) ? AtomicQual : 0u));
}
inline bool genericMatch(PointerContext context, uint a, uint b) {
    context.complete(a, b);
    return compatibleType(a, b);
}
struct Local {
    uint name, type, arrayOffset, arraySize, symbol;
    uint registered = 0;
};
struct TypeInstance {
    uint name, type;
};
inline bool earlyIndex(DEV const Records *r, DEV const uchar *src, DEV Token *ts,
                       REF uint &pos, DEV ConstantStack *indices, REF uint &value) {
    for (uint j = pos + 1; ts[j].kind != ']'; ++j) {
        if (ts[j].kind == End || ts[j].kind == ';') return false;
        if (ts[j].kind == Ident) bindName(r, src, ts, j, false);
    }
    return pathIndex(r, ts, pos, indices, value);
}

// Enum and field bounds are evaluated before parallel alias binding.
// Only the ordered type worker supplies mutable tokens here.
struct GenericBindings {
    DEV Records *records = nullptr;
    DEV const uchar *src = nullptr;
    DEV Token *tokens = nullptr;
    DEV const Local *locals = nullptr;
    DEV const TypeInstance *instances = nullptr;
    uint live = 0, count = 0;

    MC_NOINLINE uint instance(DEV const Records *r, DEV const Token *ts, uint at) const {
        if (!count) return None;
        uint id = ts[skipQualifiers(ts, at)].alias;
        if (!id) return None;
        uint name = typeAlias(r, id - 1).name;
        for (uint j = count; j; --j)
            if (instances[j - 1].name == name) return instances[j - 1].type;
        return None;
    }

    // A variable dimension is compatible with every specified bound.
    // Check the integer expression without reading the local or assigning
    // storage for a runtime size in this unevaluated operand.
    MC_NOINLINE bool dimension(DEV const Records *r, DEV const Token *ts, REF uint &i,
                               DEV ConstantStack *indices, REF uint &n) const {
        uint start = i;
        if (pathIndex(r, ts, i, indices, n)) return n && n < DeferredBound;
        if (!live) return false;
        ConstantExpression e = {indices};
        e.records = r;
        if (!e.add(SizeOf, 0) || !e.add('(', 0)) return false;
        bool variable = false;
        i = start + 1;
        while (ts[i].kind != ']') {
            Token t = ts[i++];
            if (t.kind == Ident) {
                uint j = live;
                while (j && !sameName(src, t, ts[locals[j - 1].name])) --j;
                if (enumerator(t) && (!j || typeAlias(r, t.high - 1).name > locals[j - 1].name)) {
                    if (!e.push(enumLiteral(r, ts, t))) return false;
                    continue;
                }
                if (!j) return false;
                uint type = locals[j - 1].type;
                if (pointer(type) || record(type) || isVoid(type) || floating(type)) return false;
                if (!e.push(constantValue(0, type, 1))) return false;
                variable = true;
            } else if (t.kind == End || t.kind == SizeOf || t.kind == Subscript ||
                       !e.add(t.kind, numberBits(t), t.numberType)) return false;
        }
        if (!variable || !e.add(')', 0) || e.pending != 1 || e.count != 1 ||
            floating(indices->values[0].type)) return false;
        n = DeferredBound;
        ++i;
        return true;
    }

    // A type in an enum or field width may precede the normal declarator
    // pass. Fold fixed pointer-to-array casts and associations on the
    // separate index stack without recursing into the current expression.
    MC_NOINLINE uint abstractRows(REF uint &i, uint type, uint extent) const {
        if (extent) type = arrayAlias(records, type, extent);
        if (type == None || isVoid(type) || flexibleRecord(records, type)) return None;
        i += 2;
        uint q = readQualifiers(tokens, i);
        if ((q & AtomicQual) || tokens[i].kind != ')' || tokens[i + 1].kind != '[') return None;
        ++i;
        uint bounds[MaxDimensions - 1], count = 0;
        while (tokens[i].kind == '[') {
            if (count == MaxDimensions - 1) return None;
            uint n = None;
            if (!count && tokens[i + 1].kind == ']') i += 2;
            else if (!earlyIndex(records, src, tokens, i, &records->work.indices, n) || !n || n >= DeferredBound)
                return None;
            bounds[count++] = n;
        }
        while (count) {
            type = defineRow(records, type, bounds[--count]);
            if (type == None) return None;
        }
        return qualify(type + Pointer, q);
    }

    uint read(DEV const Records *r, DEV const Token *ts, REF uint &i, REF uint &extent) const {
        uint t = readType(r, ts, i, extent, instance(r, ts, i));
        if (records && t != None && ts[i].kind == '(' && ts[i + 1].kind == '*') {
            t = abstractRows(i, t, extent);
            extent = 0;
        }
        return t;
    }

    Diagnostic bind(uint pos) const {
        if (!records) return Diagnostic{};
        uint at = skipQualifiers(tokens, pos);
        uint k = tokens[at].kind;
        if (k == Enum) return enumReference(records, src, tokens, at);
        if (recordWord(k)) return bindTag(records, src, tokens, at);
        bindSpecifier(records, src, tokens, at);
        return Diagnostic{};
    }
};

// An abstract array type may add dimensions to an array typedef. Keep
// the two shapes local so concurrent body workers never intern new rows.
MC_NOINLINE inline Diagnostic compatibleTypes(PointerContext context, DEV const Token *ts, REF uint &i,
        DEV ConstantStack *indices, REF uint &value, GenericBindings early = {}) {
    if (ts[++i].kind != '(') return issue(ts[i], BadTypeQuery);
    uint types[2], dimensions[MaxDimensions], rank = 0;
    bool same = true;
    for (uint side = 0; side < 2; ++side) {
        ++i;
        Diagnostic d = early.bind(i);
        if (d.error) return d;
        uint extent = 0, t = early.read(context.records, ts, i, extent);
        if (t == None) return issue(ts[i], BadTypeQuery);
        uint count = 0;
        while (ts[i].kind == '[' || extent || row(t)) {
            if (count == MaxDimensions || isVoid(t) || functionType(t) || flexibleRecord(context.records, t))
                return issue(ts[i], BadTypeQuery);
            uint n = 0;
            if (ts[i].kind == '[') {
                if (ts[i + 1].kind == ']') {
                    n = None;
                    i += 2;
                } else {
                    if (early.records)
                        for (uint j = i + 1; ts[j].kind != ']' && ts[j].kind != End; ++j)
                            if (ts[j].kind == Ident) bindName(early.records, early.src, early.tokens, j, true);
                    if (!early.dimension(context.records, ts, i, indices, n))
                        return issue(ts[i], BadTypeQuery);
                }
            } else if (extent) {
                n = extent;
                extent = 0;
            } else {
                uint id = tagIndex(t);
                if (id >= context.records->rowCount && id - MaxRows >= context.count)
                    return issue(ts[i], BadTypeQuery);
                Row r = id < context.records->rowCount ? context.records->work.rows[id] : context.rows[id - MaxRows];
                t = r.type;
                n = r.extent;
            }
            if (count && n == None) return issue(ts[i], BadTypeQuery);
            if (!side) dimensions[count] = n;
            else if (count >= rank || (dimensions[count] != n && dimensions[count] < DeferredBound && n < DeferredBound)) same = false;
            ++count;
        }
        if (ts[i].kind != (side ? ')' : ',')) return issue(ts[i], BadTypeQuery);
        if (!side) rank = count;
        else if (count != rank) same = false;
        types[side] = signatureType(t);
    }
    ++i;
    value = same && genericMatch(context, types[0], types[1]);
    return Diagnostic{};
}

inline uint argumentEnd(DEV const Token *ts, uint start) {
    Delimiters nesting;
    for (uint i = start;; ++i) {
        uint k = ts[i].kind;
        if (nesting.empty() && (k == ',' || k == ')')) return i == start ? None : i;
        if (k == End || (k == ';' && !nesting.groups) || !nesting.advance(k)) return None;
    }
}

// In an integer initializer, an unevaluated operand can contain a call
// or mutation outside the constant grammar. Answer conservatively.
inline bool skipRuntimeProbe(DEV const Token *ts, REF uint &i) {
    if (ts[i + 1].kind != '(') return false;
    uint stop = argumentEnd(ts, i + 2);
    if (stop == None || ts[stop].kind != ')') return false;
    for (uint j = i + 2; j < stop; ++j) {
        uint k = ts[j].kind;
        if (assignmentOperator(k) || k == Inc || k == Dec || (k == Ident && ts[j + 1].kind == '(')) {
            i = stop + 1;
            return true;
        }
    }
    return false;
}

inline Diagnostic chooseExpression(DEV const Token *ts, uint first, ConstValue test, REF Selection &choice) {
    uint comma = argumentEnd(ts, first);
    if (test.invalid || pointerOrNull(test.type) || floating(test.type) || !baseType(test.type) ||
        baseType(test.type) > ULongLongType || comma == None || ts[comma].kind != ',')
        return issue(ts[first], BadChoice);
    uint end = argumentEnd(ts, comma + 1);
    if (end == None || ts[end].kind != ')') return issue(ts[comma], BadChoice);
    choice = test.truth() ? Selection{first, comma, end + 1} : Selection{comma + 1, end, end + 1};
    return Diagnostic{};
}
// Scan just the association headers before emitting any arm. This lets
// default appear first and diagnoses compatible duplicate types even
// when neither one matches the controlling expression.
MC_NOINLINE inline Diagnostic selectGeneric(PointerContext context, DEV const Token *ts,
        uint i, uint type, DEV GenericType *types, REF Selection &selection,
        GenericBindings early = {}) {
    uint count = 0, control = genericControl(type);
    Selection fallback = {};
    for (;;) {
        Token name = ts[i];
        bool other = name.kind == Default;
        bool matches = false;
        if (other) {
            if (fallback.first) return issue(name, DuplicateGeneric);
            ++i;
        } else {
            Diagnostic d = early.bind(i);
            if (d.error) return d;
            uint extent = 0;
            uint t = early.read(context.records, ts, i, extent);
            if (t == None || !typeSize(context.records, t)) return issue(name, BadGeneric);
            if (!extent && ts[i].kind == '[') {
                Token bound = ts[++i];
                if (bound.kind != Number || floating(bound.numberType) || bound.high || !bound.value ||
                    ts[++i].kind != ']') return issue(name, BadGeneric);
                extent = bound.value;
                ++i;
            }
            if (extent == None) return issue(name, BadGeneric);
            if (count >= MaxValues) return issue(name, DeepNesting);
            for (uint j = 0; j < count; ++j)
                if (types[j].extent == extent && genericMatch(context, types[j].type, t))
                    return issue(name, DuplicateGeneric);
            types[count++] = GenericType{t, extent};
            matches = !extent && genericMatch(context, control, t);
            if (matches && selection.first) return issue(name, DuplicateGeneric);
        }
        if (ts[i].kind != ':') return issue(ts[i], BadGeneric);
        uint first = ++i;
        i = argumentEnd(ts, first);
        if (i == None) return issue(ts[first], BadGeneric);
        if (other) fallback = Selection{first, i, 0};
        if (matches) selection = Selection{first, i, 0};
        if (ts[i].kind == ')') break;
        ++i;
    }
    if (!selection.first) selection = fallback;
    if (!selection.first) return issue(ts[i], NoGeneric);
    selection.after = i + 1;
    return Diagnostic{};
}

// Within a constant expression only the selected arm must itself be
// constant. Consume its token range as a parenthesized expression, then
// resume after the selection. A nested selection shares the same reducer.
MC_NOINLINE inline Diagnostic selectConstant(REF ConstantExpression &e, DEV const Token *ts,
        REF uint &i, DEV GenericScratch &scratch, GenericBindings early = {}) {
    if (!e.count || e.need || e.selections == MaxOps) return issue(ts[i], BadGeneric);
    ConstValue control = e.stack->values[--e.count];
    Selection choice = {};
    Diagnostic d = e.stack->ops[e.pending - 1] == ChooseExpr
        ? chooseExpression(ts, i, control, choice)
        : selectGeneric(PointerContext{e.records, e.symbols}, ts, i, control.type, scratch.types, choice, early);
    if (d.error) return d;
    e.stack->ops[e.pending - 1] = '(';
    e.need = true;
    scratch.spans[e.selections++] = choice;
    i = choice.first;
    return Diagnostic{};
}
// Early integer contexts do not have a function parser. In an
// unevaluated operand they can still type a single expression statement
// using the reducer. The selection stack resumes after the closing brace.
inline bool constantBlock(REF ConstantExpression &e, DEV const Token *ts,
                          REF uint &i, DEV GenericScratch &scratch) {
    if (!e.gnu || !e.unevaluated() || e.selections == MaxOps || !e.add('(', 0)) return false;
    uint start = i + 2, stop = start;
    Delimiters nesting;
    while (ts[stop].kind != ';' || !nesting.empty()) {
        if (ts[stop].kind == End || !nesting.advance(ts[stop].kind)) return false;
        ++stop;
    }
    if (start == stop || ts[stop + 1].kind != '}' || ts[stop + 2].kind != ')') return false;
    scratch.spans[e.selections++] = Selection{start, stop, stop + 3};
    i = start;
    return true;
}

inline bool resumeConstant(REF ConstantExpression &e, REF uint &i, DEV const GenericScratch &scratch) {
    while (e.selections) {
        Selection choice = scratch.spans[e.selections - 1];
        if (i < choice.stop) break;
        if (i != choice.stop || !e.add(')', 0)) return false;
        --e.selections;
        i = choice.after;
    }
    return true;
}

// Capture the initializer range and array extent before parsing any uses.
// The parser will evaluate the elements after all file names are known.
inline Diagnostic readObject(DEV const uchar *src, DEV const Token *ts, uint i, bool external,
                             REF Symbol &f, REF uint &rows, uint version, bool pending = false) {
    if (isVoid(f.type)) return issue(ts[f.name], BadType);
    f.storage = external ? Imported : Tentative;
    f.initialBase = f.name;
    if (ts[i].kind == '[') {
        if (f.extent) return issue(ts[i], BadArray);
        if (maxPointer(f.type)) return issue(ts[i], BadType);
        f.extent = ts[i + 1].kind == ']' ? None : DeferredBound;
        if (!skipBound(ts, i)) return issue(ts[i], BadArray);
        rows = ts[i].kind == '[';
        while (ts[i].kind == '[') if (!skipBound(ts, i)) return issue(ts[i], BadArray);
    }
    finishDeclarator(ts, i, f.name);
    Diagnostic label = readLinkLabel(src, ts, i, f.attrs);
    if (label.error) return label;
    if (f.attrs.label && f.block && !external) return issue(ts[f.attrs.label], BadLinkLabel);
    if (ts[i].kind == Attribute) {
        Diagnostic d = readAttributes(src, ts, i, f.attrs);
        if (d.error) return d;
    }
    if (ts[i].kind == '=') {
        f.storage = Initialized;
        f.init = ++i;
        uint count = 0;
        bool indexed = pending || rows || row(f.type);
        if (ts[i].kind == '{') {
            ++i;
            Delimiters nesting;
            bool start = true;
            while (!nesting.empty() || ts[i].kind != '}') {
                uint k = ts[i].kind;
                if (k == End || k == ';' || k == Static) return issue(ts[i], StaticInit);
                if (!f.block && k == '{' && ts[i - 1].kind == ')') f.initialBase = None;
                if (nesting.empty() && k == ',') {
                    if (start) return issue(ts[i], StaticInit);
                    start = true;
                } else if (start) {
                    // In an array of records several scalar expressions
                    // can contribute to the same element.
                    indexed |= k == '[' || (f.extent && record(f.type) && k != '{');
                    ++count;
                    start = false;
                }
                if (!nesting.advance(k)) return issue(ts[i], StaticInit);
                ++i;
            }
            ++i;
            if ((!count && (version < C23 || f.extent == None)) ||
                (!pending && !f.extent && !record(f.type) && count > 1))
                return issue(ts[f.init], StaticInit);
        } else if (f.extent && stringInit(f.type, ts[i])) {
            count = stringExtent(ts, i) - 1;
            if (count != f.extent) ++count;
        } else {
            if ((!pending && (f.extent || record(f.type))) || ts[i].kind == ';' || ts[i].kind == ',')
                return issue(ts[i], StaticInit);
            Delimiters nesting;
            while (ts[i].kind != ';') {
                uint k = ts[i].kind;
                if (k == End || k == Static) return issue(ts[i], StaticInit);
                if (k == '{' && (f.block || (nesting.empty() && ts[i - 1].kind != ')')))
                    return issue(ts[i], StaticInit);
                if (k == '{' && ts[i - 1].kind == ')') f.initialBase = None;
                if (nesting.empty() && k == ',') break;
                if (!nesting.advance(k)) return issue(ts[i], StaticInit);
                ++i;
            }
        }
        // A sparse array's length depends on the indices, including
        // constants from earlier declarations. Resolve it in scope.
        if (!indexed && f.extent == None && !(ts[f.init].kind == '{' && stringInit(f.type, ts[f.init + 1])))
            f.extent = count;
        if (!indexed && f.extent && count > f.extent) return issue(ts[f.init], ArrayInit);
    }
    if (ts[i].kind != ';' && ts[i].kind != ',') return issue(ts[i], ExpectedSemi);
    if (f.extent == None && f.local && !f.init) return issue(ts[f.name], IncompleteObject);
    if (!pending && !f.stride && !(f.storage == Imported && !f.extent && record(f.type)))
        return issue(ts[f.name], IncompleteRecord);
    if (f.stride && f.extent < DeferredBound && f.extent > MaxStaticBytes / f.stride)
        return issue(ts[f.name], StaticLimit);
    f.end = i;
    f.initialLimit = i;
    return Diagnostic{};
}

// A closing top-level brace can also belong to a compound literal. The
// caller must keep consuming its postfix operators and enclosing expression.
inline bool literalSuffix(uint k) {
    return k == ')' || k == ']' || k == '[' || k == '.' || k == Arrow ||
           k == '?' || k == ':' || precedence(k);
}

// Struct layout and enum definitions precede the parallel header pass.
// A sizeof operand can still refer to an earlier visible object. Read
// the same declarator and initializer as the header pass, using the spare
// index stack for bounds so the enclosing constant expression stays live.
MC_NOINLINE inline bool earlyShape(DEV Records *r, DEV const uchar *src, DEV Token *ts,
                                   uint first, uint stop, Token name, REF Field &object) {
    bool external = ts[first].kind == Extern;
    uint i = first + uint(external || ts[first].kind == Static || automaticWord(ts[first].kind));
    uint spec = skipQualifiers(ts, i);
    if (spec >= stop || ts[spec].kind == Typedef) return false;
    bindSpecifier(r, src, ts, spec);
    uint extent = 0, base = readBase(r, ts, i, extent);
    if (base == None) return false;
    while (i < stop) {
        Symbol f = {};
        f.extent = extent;
        f.type = pointers(r, ts, i, base, f.extent);
        if (f.type == None || functionType(f.type)) return false;
        f.name = declaratorName(ts, i);
        if (f.name == None || ts[i].kind == '(') return false;
        bool match = sameName(src, name, ts[f.name]);
        Field previous = object;
        // A local VLA or another unsupported bound shadows any complete
        // object of the same name. Do not silently use the outer size.
        if (match) object = Field{f.name, None, 0, 0};
        if (f.extent && ts[i].kind == '[') {
            f.type = defineRow(r, f.type, f.extent);
            if (f.type == None) return false;
            f.extent = 0;
        }
        f.stride = typeSize(r, f.type);
        uint rows = 0;
        if (readObject(src, ts, i, external, f, rows, r->version).error || f.end > stop) return false;
        if (!match) {
            i = f.end + 1;
            continue;
        }
        uint bounds[MaxDimensions], count = 0;
        while (ts[i].kind == '[') {
            if (count == MaxDimensions) return false;
            if (!count && ts[i + 1].kind == ']') {
                bounds[0] = f.extent;
                i += 2;
            } else if (!earlyIndex(r, src, ts, i, &r->work.indices, bounds[count]) ||
                       !bounds[count] || bounds[count] >= DeferredBound) return false;
            ++count;
        }
        while (count > 1) {
            f.type = defineRow(r, f.type, bounds[--count]);
            if (f.type == None) return false;
        }
        if (count) f.extent = bounds[0];
        if (f.extent == None && f.init) {
            // A sparse initializer starts each subsequent element after
            // the most recent designator, regardless of its previous peak.
            if (ts[f.init].kind != '{') return false;
            uint next = 0;
            Delimiters nesting;
            f.extent = 0;
            bool start = true;
            for (uint j = f.init + 1; j < f.end - 1; ++j) {
                uint k = ts[j].kind;
                if (nesting.empty() && k == ',') { start = true; continue; }
                if (start) {
                    uint pos = j;
                    if (k == '[') {
                        // A range advances the outer cursor through the
                        // upper index. The initializer pass checks both.
                        if (r->gnu)
                            for (uint j2 = pos + 1; j2 < f.end && ts[j2].kind != ']'; ++j2)
                                if (ts[j2].kind == Ellipsis) { pos = j2; break; }
                        if (!earlyIndex(r, src, ts, pos, &r->work.indices, next)) return false;
                    }
                    if (next >= MaxStaticBytes) return false;
                    if (++next > f.extent) f.extent = next;
                    start = false;
                }
                if (!nesting.advance(k)) return false;
            }
        }
        object = f.extent == None && previous.name != None ? previous : Field{f.name, f.type, f.extent, 0};
        return true;
    }
    return false;
}

// Check complete declarations in one enclosing scope. A closed block
// cannot supply a name. Member names have their own namespace.
MC_NOINLINE inline void earlyScope(DEV Records *r, DEV const uchar *src, DEV Token *ts,
                                  uint first, uint stop, Token name, REF Field &cached) {
    uint depth = 0, groups = 0;
    bool match = false;
    for (uint j = first; j < stop; ++j) {
        uint k = ts[j].kind;
        if (k == '{') ++depth;
        if (k == '}' && depth) --depth;
        if (depth) continue;
        if (k == '(') ++groups;
        if (k == ')' && groups) --groups;
        if (k == Ident && sameName(src, ts[j], name)) match = true;
        if (groups) continue;
        if (k == ';' || (k == '}' && !ts[j].value && ts[j + 1].kind != ';' &&
                         ts[j + 1].kind != ',' && !literalSuffix(ts[j + 1].kind))) {
            if (match && k == ';') earlyShape(r, src, ts, first, j, name, cached);
            first = j + 1;
            match = false;
        }
    }
}

// A parenthesized header immediately preceding the block may introduce
// parameter names or a for-init declaration. Apply parameter array decay
// without evaluating an outer bound, which may depend on another argument.
MC_NOINLINE inline void earlyParameters(DEV Records *r, DEV const uchar *src, DEV Token *ts,
                                       uint open, Token name, REF Field &cached) {
    if (!open || ts[open - 1].kind != ')') return;
    uint i = open - 1, depth = 1;
    while (i && depth) {
        uint k = ts[--i].kind;
        if (k == '(') --depth;
        if (k == ')') ++depth;
    }
    if (!i) return;
    if (ts[i - 1].kind == For) {
        uint end = i + 1;
        while (end < open && ts[end].kind != ';') ++end;
        if (end < open) earlyShape(r, src, ts, i + 1, end, name, cached);
        return;
    }
    if (ts[i - 1].kind != Ident) return;
    uint first = ++i;
    for (; i < open; ++i) {
        uint k = ts[i].kind;
        if (k == '(' || k == '[') ++depth;
        if (!depth && (k == ',' || k == ')')) {
            uint at = first + uint(ts[first].kind == Register);
            if (at >= i) return;
            bindSpecifier(r, src, ts, skipQualifiers(ts, at));
            uint extent = 0, type = readType(r, ts, at, extent);
            if (type == None) return;
            uint id = declaratorName(ts, at);
            if (id != None && sameName(src, ts[id], name)) {
                cached = Field{id, None, 0, 0};
                if (ts[at].kind == '[') {
                    if (extent) type = defineRow(r, type, extent);
                    if (type == None || !skipBound(ts, at)) return;
                    uint bounds[MaxDimensions], count = 0;
                    while (ts[at].kind == '[') {
                        if (count == MaxDimensions ||
                            !earlyIndex(r, src, ts, at, &r->work.indices, bounds[count])) return;
                        ++count;
                    }
                    while (count) {
                        type = defineRow(r, type, bounds[--count]);
                        if (type == None) return;
                    }
                    extent = 1;
                }
                if (extent && maxPointer(type)) return;
                cached.type = type + (extent ? Pointer : 0);
                return;
            }
            first = i + 1;
        } else if (depth && (k == ')' || k == ']')) --depth;
    }
}

// There is no symbol table yet. Start with the innermost active block
// and work outwards, skipping completed braces and record definitions.
// Both sizeof operands in a typical array count can reuse one lookup.
MC_NOINLINE inline bool earlyObject(DEV Records *r, DEV const uchar *src, DEV Token *ts,
                                    uint use, REF Field &cached) {
    Token name = ts[use];
    if (cached.name != None && sameName(src, name, ts[cached.name])) return cached.type != None;
    cached.name = None;
    uint end = use, depth = 0;
    for (uint j = use; j;) {
        uint k = ts[--j].kind;
        if (k == '}') ++depth;
        if (k != '{') continue;
        if (depth) { --depth; continue; }
        uint at = j - uint(j && ts[j - 1].kind == Ident);
        uint prev = at ? ts[at - 1].kind : 0;
        if (!recordWord(prev) && prev != Enum) {
            earlyScope(r, src, ts, j + 1, end, name, cached);
            if (cached.name == None) earlyParameters(r, src, ts, j, name, cached);
            if (cached.name != None) return cached.type != None;
        }
        end = j;
    }
    earlyScope(r, src, ts, 0, end, name, cached);
    return cached.name != None && cached.type != None;
}

MC_NOINLINE inline bool earlySize(DEV Records *r, DEV const uchar *src, DEV Token *ts,
                                 REF uint &at, REF Field &cache, REF uint &bytes) {
    uint i = at + 1;
    bool paren = ts[i].kind == '(';
    i += uint(paren);
    uint groups = 0, derefs = 0;
    while (ts[i].kind == '*') { ++derefs; ++i; }
    while ((paren || derefs) && ts[i].kind == '(') { ++groups; ++i; }
    Field object = {};
    if (ts[i].kind == StringToken) {
        object.type = stringType(ts[i], r->plainChar);
        object.extent = stringExtent(ts, i);
    } else if (ts[i].kind == Number) object.type = ts[i++].numberType;
    else {
        if (ts[i].kind != Ident || aliasAt(r, src, ts, ts[i], i)) return false;
        if (!earlyObject(r, src, ts, i, cache)) return false;
        object = cache;
        ++i;
    }
    while (groups || derefs || ts[i].kind == '[' || ts[i].kind == '.' || ts[i].kind == Arrow) {
        if (groups && ts[i].kind == ')') { --groups; ++i; continue; }
        if (ts[i].kind == '[' || (derefs && !groups && ts[i].kind != '.' && ts[i].kind != Arrow)) {
            if (ts[i].kind == '[') {
                uint index = 0;
                if (!earlyIndex(r, src, ts, i, &r->work.indices, index)) return false;
            } else --derefs;
            if (object.extent) object.extent = 0;
            else if (objectPointer(object.type)) object.type = pointee(object.type);
            else return false;
            if (row(object.type)) {
                Row info = r->work.rows[tagIndex(object.type)];
                object.type = info.type;
                object.extent = info.extent;
            }
        } else {
            if (ts[i].kind == Arrow) {
                if (object.extent) object.extent = 0;
                else if (objectPointer(object.type)) object.type = pointee(object.type);
                else return false;
            } else if (ts[i].kind != '.') return false;
            ++i;
            if (object.extent || !record(object.type) || ts[i].kind != Ident) return false;
            uint index = fieldIndex(r, src, ts, object.type, ts[i++]);
            if (index == None) return false;
            object = visibleField(r, object.type, index);
            if (object.bits) return false;
        }
    }
    if (paren && ts[i++].kind != ')') return false;
    bytes = typeSize(r, object.type);
    if (!bytes || object.extent > None / bytes) return false;
    if (object.extent) bytes *= object.extent;
    at = i - 1;
    return true;
}

} // namespace mc
