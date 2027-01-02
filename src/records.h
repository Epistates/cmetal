#pragma once
#include "objects.h"

namespace mc {

// The initializer must preserve the value before implicit conversion.
// A round trip alone misses opposite signedness at 64 bits, where both
// conversions can leave the representation unchanged.
MC_NOINLINE inline bool exactInitializer(REF ConstValue &v, uint type) {
    type = signatureType(type);
    if (v.invalid || complexType(v.type) || complexType(type)) return false;
    if (pointerOrNull(type)) {
        if (v.truth() || !compatible(type, v.armType(), false)) return false;
        v = ConstValue{0, pointer(type) ? None : 0, type, 0, 0, 0};
        return true;
    }
    if (pointerOrNull(v.type) || (floating(v.type) && !floating(type))) return false;
    ConstValue converted = numericConstant(v, type);
    if (floating(type)) {
        ConstValue back = numericConstant(converted, v.type);
        if (back.invalid || back.bits() != v.bits()) return false;
    } else if (converted.bits() != v.bits() ||
               ((v.bits() >> 63) && unsignedInteger(v.type) != unsignedInteger(type))) return false;
    v = converted;
    return true;
}

inline uint initializerEnd(DEV const Token *ts, uint at) {
    Delimiters d;
    for (uint i = at; ; ++i) {
        uint k = ts[i].kind;
        if (d.empty() && (k == ';' || k == ',' || k == '}')) return i;
        if (k == End || k == ';' || !d.advance(k)) return None;
    }
}

// For a named structure constant, find the selected member in its
// initializer. A later designator supersedes an earlier value. Only
// explicit sublists are addressable here. Never guess the position after
// brace elision, an anonymous member or a change of union alternative.
MC_NOINLINE inline bool constantMember(DEV const Records *r, DEV const uchar *src, DEV const Token *ts,
                                        uint id, REF uint &i, REF ConstValue &value) {
    uint init = typeAlias(r, id - 1).extent;
    uint type = ts[init].high;
    uint pos = init + 1;
    ++i;
    while (ts[i].kind == '.') {
        if (!record(type) || ts[i + 1].kind != Ident) return false;
        Record tag = recordTag(r, tagIndex(type));
        uint field = fieldIndex(r, src, ts, type, ts[i + 1]);
        if (field == None || field < tag.first || tag.isUnion) return false;
        Field target = recordField(r, field);
        if (target.extent) return false;
        i += 2;
        if (pos != None) {
            if (ts[pos].kind != '{') return false;
            uint selected = None, cursor = tag.first;
            for (uint j = pos + 1; ts[j].kind != '}';) {
                if (ts[j].kind == '.') {
                    if (ts[j + 1].kind != Ident || ts[j + 2].kind != '=') return false;
                    cursor = fieldIndex(r, src, ts, type, ts[j + 1]);
                    if (cursor < tag.first) return false;
                    j += 3;
                }
                if (cursor >= tag.first + tag.count) return false;
                Field item = recordField(r, cursor);
                if (item.name == None || ((item.extent || record(item.type)) && ts[j].kind != '{' &&
                                          !(item.extent && stringInit(item.type, ts[j])))) return false;
                if (cursor++ == field) selected = j;
                uint next = initializerEnd(ts, j);
                if (next == None || next == j) return false;
                if (ts[next].kind == '}') break;
                if (ts[next].kind != ',') return false;
                j = next + 1;
            }
            pos = selected;
        }
        type = target.type;
    }
    if (record(type)) return false;
    value = constantValue(0, IntType);
    if (pos != None) {
        while (ts[pos].kind == '{') ++pos;
        if (ts[pos].kind != '}') {
            Token t = ts[pos - 1];
            if (!t.numberType) return false;
            value = ConstValue{t.value, t.high, t.numberType, 0, 0, 0};
        }
    }
    return exactInitializer(value, type);
}

// Enum members, field bounds and array aliases must be folded before
// publishing the new name or computing the next field offset.
MC_NOINLINE inline Diagnostic typeConstant(DEV Records *r, DEV const uchar *src, DEV Token *ts,
                                          REF uint &i, REF uint &bits, bool bound, bool field = false, uint stop = None,
                                          uint purpose = StaticAssert) {
    uint error = purpose == ConstexprSpec ? BadConstexpr : stop != None ? BadAssertion : field ? BadBitField : bound ? BadArray : EnumValue;
    ConstantExpression expression = {&r->work.constants};
    expression.records = r;
    expression.gnu = r->gnu;
    expression.checkRange = bound || field || stop != None;
    expression.addresses = purpose == ConstexprSpec;
    Field lastObject = {None, 0, 0, 0};
    uint start = i;
    for (;;) {
        if (!resumeConstant(expression, i, r->work.generic)) return issue(ts[i], error);
        Token t = ts[i];
        uint k = t.kind;
        U64 value = numberBits(t);
        uint type = t.numberType, objectBytes = 0;
        if (k == ']' && expression.dimensions) {
            if (!expression.finishSize(ts[i + 1].kind)) return issue(t, error);
            i += 2;
            continue;
        }
        if (stop != None ? i >= stop :
            bound ? k == ']' : (k == (field ? ';' : '}') || (field && k == Attribute) ||
                                (k == ',' && expression.listSeparator())))
            k = ConstantEnd;
        else if (k == '(' && ts[i + 1].kind == '{') {
            if (!r->blockScope || !constantBlock(expression, ts, i, r->work.generic)) return issue(t, error);
            continue;
        } else if (k == OffsetOf || k == AlignOf) {
            if (ts[i + 1].kind != '(') return issue(t, error);
            uint base = skipQualifiers(ts, i + 2);
            if (recordWord(ts[base].kind) || ts[base].kind == Enum) {
                Diagnostic d = recordWord(ts[base].kind) ? bindTag(r, src, ts, base) : enumReference(r, src, ts, base);
                if (d.error) return d;
            } else bindSpecifier(r, src, ts, base);
            // The ordered pass can encounter offsetof inside an enum
            // before the other workers have seen its index constants.
            uint groups = 1, subscripts = 0;
            for (uint j = base; groups && ts[j].kind != End && ts[j].kind != ';'; ++j) {
                uint token = ts[j].kind;
                if (token == '(') ++groups;
                if (token == ')') --groups;
                if (token == '[') ++subscripts;
                if (token == ']' && subscripts) --subscripts;
                if (subscripts && token == Ident) bindName(r, src, ts, j, true);
            }
            uint bytes = 0;
            Diagnostic d = layoutValue(r, src, ts, i, &r->work.indices, bytes);
            if (d.error) return d;
            if (!expression.push(constantValue(bytes, SizeType))) return issue(t, error);
            continue;
        } else if (k == ConstantP && skipRuntimeProbe(ts, i)) {
            if (!expression.push(constantValue(0, IntType))) return issue(t, error);
            continue;
        } else if (k == TypesCompatible) {
            uint same = 0;
            Diagnostic d = compatibleTypes(PointerContext{r, nullptr}, ts, i, &r->work.indices, same, GenericBindings{r, src, ts});
            if (d.error) return d;
            if (!expression.push(constantValue(same, IntType))) return issue(t, error);
            continue;
        } else if (k == Generic || k == ChooseExpr || groupedBuiltin(k)) {
            if (ts[++i].kind != '(') return issue(t, error);
        } else if (k == StringToken && expression.controlling()) {
            do { ++i; } while (ts[i].kind == StringToken);
            if (!expression.push(ConstValue{0, None, stringType(t, r->plainChar) + Pointer, 0, 0, 0}))
                return issue(t, error);
            continue;
        } else if (k == Ident || k == EnumUse) {
            if (k == Ident) bindName(r, src, ts, i, true);
            uint id = objectBinding(ts[i]);
            if (id) {
                ConstValue v = objectLiteral(r, ts, id);
                if (v.type) ++i;
                else if (!constantMember(r, src, ts, id, i, v)) return issue(t, error);
                if (!expression.push(v)) return issue(t, error);
                continue;
            }
            if (!enumerator(ts[i]) && expression.probing()) {
                if (!expression.push(constantValue(0, IntType, 1))) return issue(t, error);
                ++i;
                continue;
            }
            if (!enumerator(ts[i]) && expression.controlling()) {
                if (!earlyObject(r, src, ts, i, lastObject) ||
                    (lastObject.extent && maxPointer(lastObject.type))) return issue(t, error);
                uint control = lastObject.type + (lastObject.extent ? Pointer : 0);
                if (!expression.push(ConstValue{0, 0, control, 1, 0, 0})) return issue(t, error);
                ++i;
                continue;
            }
            if (!enumerator(ts[i])) return issue(t, error);
            ConstValue member = enumLiteral(r, ts, ts[i]);
            k = Number;
            type = member.type;
            value = member.bits();
        } else if (k == SizeOf && earlySize(r, src, ts, i, lastObject, objectBytes)) {
            value = objectBytes;
            type = SizeType;
            k = Number;
        } else if (k == '(' || (k == SizeOf && ts[i + 1].kind == '(')) {
            uint pos = i + 1 + uint(k == SizeOf);
            uint base = skipQualifiers(ts, pos);
            bindSpecifier(r, src, ts, base);
            if (typeStart(ts[base].kind) || ts[base].alias) {
                if (ts[base].kind == Enum || recordWord(ts[base].kind)) {
                    Diagnostic d = ts[base].kind == Enum ? enumReference(r, src, ts, base)
                                                         : bindTag(r, src, ts, base);
                    if (d.error) return d;
                }
                uint extent = 0;
                uint spec = GenericBindings{r, src, ts}.read(r, ts, pos, extent);
                if (spec == None) return issue(t, error);
                if (k == SizeOf) {
                    k = Number;
                    type = SizeType;
                    value = typeSize(r, spec) * (extent ? extent : 1);
                    if (!value) return issue(t, error);
                    if (ts[pos].kind == '[') {
                        if (flexibleRecord(r, spec)) return issue(ts[pos], BadFlexible);
                        if (!expression.beginSize(uint(value))) return issue(t, error);
                        i = pos + 1;
                        continue;
                    }
                } else {
                    if (extent || record(spec)) return issue(t, error);
                    k = CastFlag | castTarget(spec);
                }
                if (ts[pos].kind != ')') return issue(t, error);
                i = pos;
            }
        }
        if (!expression.add(k, value, type)) return issue(t, expression.full ? DeepNesting : error);
        if (k == ConstantEnd) break;
        ++i;
        if (k == ',' && expression.selecting()) {
            Diagnostic d = selectConstant(expression, ts, i, r->work.generic, GenericBindings{r, src, ts});
            if (d.error) return d;
        }
    }
    ConstValue result = r->work.constants.values[0];
    if (purpose == ConstexprSpec) {
        if (i != stop || result.invalid) return issue(ts[start], BadConstexpr);
    } else if (stop != None) {
        if (i != stop || pointerOrNull(result.type) || floating(result.type)) return issue(ts[start], BadAssertion);
        if (purpose == AlignSpec) {
            if (result.high || result.low > MaxAlignment || (result.low & (result.low - 1)))
                return issue(ts[start], BadAlignment);
        } else if (!result.truth()) return issue(ts[start], AssertionFailed);
    } else if (field) {
        if (result.high || result.low > 64) return issue(ts[start], BadBitField);
    } else if (bound) {
        if (!validBound(result)) return issue(ts[start], BadArray);
        ++i;
    } else if (pointerOrNull(result.type) || floating(result.type)) return issue(ts[start], EnumValue);
    else if (!r->gnu && r->version < C23 && result.bits() > 0x7ffffffful &&
        (unsignedInteger(result.type) || result.bits() != integerBits(result.low, IntType)))
        return issue(ts[start], EnumRange);
    bits = result.low;
    return Diagnostic{};
}

// Fold _Alignas before splitting declarations across workers. A typedef,
// tag or enum used here must already be in scope at this point.
MC_NOINLINE inline Diagnostic foldAlignment(DEV Records *r, DEV const uchar *src, DEV Token *ts, uint at) {
    if (ts[at + 1].kind != '(') return issue(ts[at], BadAlignment);
    uint i = at + 2, base = skipQualifiers(ts, i);
    if (recordWord(ts[base].kind) || ts[base].kind == Enum) {
        Diagnostic d = recordWord(ts[base].kind) ? bindTag(r, src, ts, base) : enumReference(r, src, ts, base);
        if (d.error) return d;
    } else bindSpecifier(r, src, ts, base);
    uint bytes = 0;
    if (typeStart(ts[i].kind) || ts[i].kind == AliasSpec) {
        uint extent = 0;
        uint type = readType(r, ts, i, extent);
        if (type == None || !typeSize(r, type) || ts[i].kind != ')') return issue(ts[at], BadAlignment);
        bytes = typeAlignment(r, type);
    } else {
        uint stop = i, depth = 1;
        for (;;) {
            uint k = ts[stop].kind;
            if (k == End || k == ';' || k == '{' || k == '}') return issue(ts[at], BadAlignment);
            if (k == '(') ++depth;
            if (k == ')' && !--depth) break;
            ++stop;
        }
        Diagnostic d = typeConstant(r, src, ts, i, bytes, false, false, stop, AlignSpec);
        if (d.error) return issue(ts[at], BadAlignment);
    }
    ts[at].value = bytes;
    ts[at].high = i + 1;
    return Diagnostic{};
}

// Read fixed inner bounds left to right, then construct types from the
// inside out. int a[n][3][4] has an outer stride of 3 * 4 * sizeof(int).
MC_NOINLINE inline Diagnostic fixedRows(DEV Records *r, DEV const uchar *src, DEV Token *ts,
                                        REF uint &i, REF uint &type, bool behindPointer = false,
                                        bool allowVariable = false) {
    if (ts[i].kind == '[' && flexibleRecord(r, type)) return issue(ts[i], BadFlexible);
    uint bounds[MaxDimensions - 1], count = 0, first = i, element = type;
    while (ts[i].kind == '[') {
        if (count == MaxDimensions - 1) return issue(ts[i], RowLimit);
        ++i;
        // Only the first dimension immediately beneath a pointer can
        // be incomplete. An array cannot contain incomplete elements.
        if (behindPointer && !count && ts[i].kind == ']') {
            bounds[count++] = None;
            ++i;
            continue;
        }
        uint open = i - 1;
        Diagnostic d = typeConstant(r, src, ts, i, bounds[count], true);
        if (d.error) {
            if (!allowVariable || d.error != BadArray || ts[open + 1].kind == ']') return d;
            i = open;
            if (!skipBound(ts, i)) return d;
            bounds[count] = DeferredBound;
        }
        ++count;
    }
    while (count) {
        uint extent = bounds[--count];
        if (extent == None && variableRows(r, type)) return issue(ts[first], BadArray);
        type = defineRow(r, type, extent);
        if (type == None) return issue(ts[i - 1], RowLimit);
    }
    if (allowVariable && ts[first + 1].kind != ']') {
        // The type pass cannot see automatic names. Even a successful
        // fold can refer to an enum hidden by a preceding parameter.
        bool recheck = variableRows(r, type);
        for (uint j = first + 1; j < i; ++j) {
            if (ts[j].kind == EnumUse || ts[j].kind == AliasSpec) ts[j].kind = Ident;
            if (ts[j].kind == Ident) recheck = true;
        }
        if (recheck) {
            ts[first].value = element;
            ts[first].high = 1;
        }
    }
    return Diagnostic{};
}

// A plain type-name needs no expression stack. Publish it now so later
// fields, callbacks and typedefs can use it during the ordered type pass.
// A block-local name may shadow a typedef. Leave that decision to its
// body worker, which owns the live object bindings.
inline void earlyQuery(DEV Records *r, DEV const uchar *src, DEV Token *ts, uint at, bool fileScope) {
    if (ts[at + 1].kind != '(' || ts[at].high) return;
    uint i = at + 2, spec = skipQualifiers(ts, i);
    uint k = ts[spec].kind;
    if (spec == i && k == Number && ts[i + 1].kind == ')') {
        ts[at].numberType = ts[i].numberType;
        ts[at].value = 0;
        ts[at].high = i + 2;
        return;
    }
    if (arithmeticWord(k)) bindArithmetic(ts, spec, r->plainChar);
    else if (k == Ident && fileScope) {
        uint id = aliasAt(r, src, ts, ts[spec], spec);
        if (!id || typeAlias(r, id - 1).type == None) return;
        ts[spec].alias = id;
    } else if (k != Void) return;
    uint extent = 0;
    uint type = readType(r, ts, i, extent);
    if (type == None || ts[i].kind != ')') return;
    ts[at].numberType = ts[at].kind == TypeOfUnqual ? genericControl(type) : type;
    ts[at].value = extent;
    ts[at].high = i + 1;
}

inline Diagnostic fixedBound(DEV Records *r, DEV const uchar *src, DEV Token *ts,
                             REF uint &i, REF uint &type, REF uint &extent) {
    if (ts[i].kind != '[') return Diagnostic{};
    if (flexibleRecord(r, type)) return issue(ts[i], BadFlexible);
    if (isVoid(type) || maxPointer(type)) return issue(ts[i], BadArray);
    if (extent) {
        type = defineRow(r, type, extent);
        if (type == None) return issue(ts[i], RowLimit);
    }
    ++i;
    if (ts[i].kind == ']') {
        ++i;
        extent = None;
        return ts[i].kind == '[' ? fixedRows(r, src, ts, i, type) : Diagnostic{};
    }
    Diagnostic d = typeConstant(r, src, ts, i, extent, true);
    if (d.error || ts[i].kind != '[') return d;
    return fixedRows(r, src, ts, i, type);
}

// In an array parameter the bracket qualifiers apply to the adjusted
// pointer. A minimum bound can have static before or after the qualifiers.
inline uint parameterQualifiers(DEV const Token *ts, REF uint &i) {
    bool minimum = ts[i].kind == Static;
    if (minimum) ++i;
    uint q = readQualifiers(ts, i);
    if (q & AtomicQual) return None;
    if (!minimum && ts[i].kind == Static) { minimum = true; ++i; }
    if ((minimum && ts[i].kind == ']') || ts[i].kind == Static || qualifierWord(ts[i].kind)) return None;
    return q;
}

// Read a callback's parameter list without recursing in a Metal kernel.
// The child type is interned before it is added to the parent's signature.
MC_NOINLINE inline Diagnostic callbackParameters(DEV Records *r, DEV const uchar *src, DEV Token *ts,
                                                REF uint &i, REF uint &type) {
    uint start = i++, depth = 0;
    Symbol f = {};
    f.type = signatureType(type);
    if (indirectValue(type)) {
        f.stride = typeSize(r, type);
        if (!f.stride) return issue(ts[start], IncompleteRecord);
    }
    bool complete = ts[i].kind == ')';
    if (complete && r->version < C23) f.paramList = UnspecifiedList;
    if (r->version >= C23 && ts[i].kind == Ellipsis) { f.paramList = VariadicList; ++i; complete = true; }
    for (;;) {
        uint param = 0;
        if (complete) {
            if (ts[i].kind != ')') return issue(ts[i], ExpectedParen);
            ++i;
            uint j = 0;
            while (j < r->callbackCount && !sameSignature(callbackSignature(r, j), f)) ++j;
            if (!r->fits(j + 1, PageCallbacks)) return issue(ts[start], CallbackLimit);
            if (j == r->callbackCount) callbackSignature(r, r->callbackCount++) = f;
            param = callbackType(j);
            if (!depth) { type = param; return Diagnostic{}; }
            f = r->work.signatures[--depth];
            // An extra star points at a (possibly qualified) callback.
            uint saved = f.types[f.arity];
            if (saved) param = qualify(param, saved & QualMask) + Pointer;
        } else {
            if (f.arity == MaxArgs) return issue(ts[i], TooManyArgs);
            i = skipAnnotations(ts, i);
            if (ts[i].kind == Register) ++i;
            uint base = skipQualifiers(ts, i);
            Diagnostic d = {};
            if (recordWord(ts[base].kind) || ts[base].kind == Enum) {
                d = recordWord(ts[base].kind) ? bindTag(r, src, ts, base) : enumReference(r, src, ts, base);
                if (d.error) return d;
            } else bindSpecifier(r, src, ts, base);
            uint bound = 0;
            param = readType(r, ts, i, bound);
            if (param == VoidType && !f.arity && ts[i].kind == ')') { complete = true; continue; }
            bool nested = ts[i].kind == '(' && ts[i + 1].kind == '*';
            if (param == None) return issue(ts[i], ExpectedParam);
            uint pointerQualifiers = 0;
            bool indirect = false;
            if (nested) {
                if (bound) param = defineRow(r, param, bound);
                if (param == None) return issue(ts[i], BadArray);
                i += 2;
                pointerQualifiers = readQualifiers(ts, i);
                if (pointerQualifiers & AtomicQual) return issue(ts[i], BadCallback);
                if (ts[i].kind == '*') {
                    ++i;
                    if (readQualifiers(ts, i) & AtomicQual) return issue(ts[i], BadCallback);
                    indirect = true;
                }
            }
            if (ts[i].kind == Ident) {
                for (uint j = 0; j < f.arity; ++j)
                    if (f.params[j] && sameName(src, ts[i], ts[f.params[j]])) return issue(ts[i], DuplicateName);
                f.params[f.arity] = i++;
                i = skipAnnotations(ts, i);
            }
            if (nested) {
                if (ts[i].kind == '[') {
                    if (indirect || !skipBound(ts, i)) return issue(ts[i], BadArray);
                    indirect = true;
                }
                if (ts[i].kind != ')') return issue(ts[i], ExpectedParen);
                ++i;
            } else if (isVoid(param) && ts[i].kind != '(') return issue(ts[i], ExpectedParam);
            if (ts[i].kind == '(') {
                if (bound || functionType(param)) return issue(ts[i], BadCallback);
                if ((pointerQualifiers & RestrictQual) || row(param)) return issue(ts[i], BadCallback);
                if (depth == MaxFrames) return issue(ts[i], DeepNesting);
                f.types[f.arity] = indirect ? Pointer | pointerQualifiers : 0;
                r->work.signatures[depth++] = f;
                f = Symbol{};
                f.type = signatureType(param);
                if (indirectValue(param)) {
                    f.stride = typeSize(r, param);
                    if (!f.stride) return issue(ts[i], IncompleteRecord);
                }
                complete = ts[++i].kind == ')';
                if (complete && r->version < C23) f.paramList = UnspecifiedList;
                if (r->version >= C23 && ts[i].kind == Ellipsis) {
                    f.paramList = VariadicList;
                    ++i;
                    complete = true;
                }
                continue;
            }
            if (nested) {
                if (ts[i].kind != '[' || maxPointer(param) || isVoid(param)) return issue(ts[i], ExpectedParen);
                d = fixedRows(r, src, ts, i, param, true);
                if (d.error) return d;
                if (indirect) param = qualify(param + Pointer, pointerQualifiers);
                bound = 1; // same adjusted signature as param[][N]
            } else if (ts[i].kind == '[') {
                if (flexibleRecord(r, param)) return issue(ts[i], BadFlexible);
                if (bound) param = defineRow(r, param, bound);
                if (param == None || maxPointer(param) || !typeSize(r, param)) return issue(ts[i], BadArray);
                ++i;
                if (parameterQualifiers(ts, i) == None) return issue(ts[i], BadArray);
                if (ts[i].kind == ']') { bound = 1; ++i; }
                else {
                    d = typeConstant(r, src, ts, i, bound, true);
                    if (d.error) return d;
                }
                if (ts[i].kind == '[') {
                    d = fixedRows(r, src, ts, i, param);
                    if (d.error) return d;
                }
            }
            finishDeclarator(ts, i);
            if (bound || functionType(param)) param += Pointer;
            if (!typeSize(r, param)) return issue(ts[i], IncompleteRecord);
        }
        f.types[f.arity++] = signatureType(param);
        complete = ts[i].kind != ',';
        if (!complete && ts[++i].kind == Ellipsis) { f.paramList = VariadicList; ++i; complete = true; }
    }
}

// Parentheses around the name may contain another parameter list.
// In int (*(*choose)(int))(long) the (long) list describes the result
// of choose. Resolve it first, then return to the (int) list.
MC_NOINLINE inline Diagnostic nestedDeclarator(DEV Records *r, DEV const uchar *src, DEV Token *ts,
                                                REF uint &i, REF uint &type, REF uint &name,
                                                REF uint &extent, bool direct = false, bool blockAlias = false) {
    if (ts[i + 1].kind != '*') return issue(ts[i], BadTypedef);
    if (extent) {
        type = arrayAlias(r, type, extent);
        if (type == None) return issue(ts[i], RowLimit);
        extent = 0;
    }
    uint open = i, baseTypeId = signatureType(type);
    i += 2;
    uint q = readQualifiers(ts, i), outer = None;
    if (ts[i].kind == '*') { ++i; outer = readQualifiers(ts, i); }
    if ((q & AtomicQual) || (outer != None && (outer & AtomicQual))) return issue(ts[i], BadCallback);
    bool nested = ts[i].kind == '(' && ts[i + 1].kind == '*';
    uint inner = 0;
    if (nested) {
        i += 2;
        inner = readQualifiers(ts, i);
        if (inner & (RestrictQual | AtomicQual)) return issue(ts[i], BadCallback);
    }
    if (!direct && ts[i].kind != Ident) return issue(ts[i], BadTypedef);
    name = ts[i].kind == Ident ? i++ : None;
    // The dimensions inside (*table[X][Y]) belong to the array of
    // pointers. Finish the pointed-to row or callback before wrapping
    // that pointer in its inner array dimensions.
    uint innerBounds = None;
    if (direct) {
        while (ts[i].kind == '[')
            if (name == None || !skipBound(ts, i)) return issue(ts[i], BadArray);
    } else if (ts[i].kind == '[') {
        ++i;
        Diagnostic d = typeConstant(r, src, ts, i, extent, true);
        if (d.error) return d;
        if (ts[i].kind == '[') innerBounds = i;
        while (ts[i].kind == '[') if (!skipBound(ts, i)) return issue(ts[i], BadArray);
    }

    uint marker = i, prototype = 0;
    if (nested) {
        if (ts[i].kind != ')' || ts[i + 1].kind != '(') return issue(ts[i], ExpectedParen);
        ++i;
    }
    if (ts[i].kind == '(') {
        if (!nested && (!direct || name == None || i != name + 1)) return issue(ts[i], BadTypedef);
        prototype = i;
        if (!skipGroup(ts, i, '(', ')')) return issue(ts[i], ExpectedParen);
        if (!nested) marker = i;
    }
    if (ts[i].kind != ')') return issue(ts[i], BadTypedef);
    uint close = i++;
    if (ts[i].kind == '[') {
        if (isVoid(type) || maxPointer(type)) return issue(ts[i], BadArray);
        Diagnostic d = fixedRows(r, src, ts, i, type, true, (direct || blockAlias) && !prototype && !nested);
        if (d.error) return d;
        type = qualify(type + Pointer, q);
    } else if (ts[i].kind == '(') {
        if ((q & RestrictQual) || row(type)) return issue(ts[close], BadTypedef);
        Diagnostic d = callbackParameters(r, src, ts, i, type);
        if (d.error) return d;
        type = qualify(type, q);
    } else {
        if (nested || prototype || name == None || maxPointer(type)) return issue(ts[close], BadTypedef);
        type = qualify(type + Pointer, q);
    }
    if (outer != None) {
        if (maxPointer(type)) return issue(ts[close], BadType);
        type = qualify(type + Pointer, outer);
    }
    if (nested) {
        Diagnostic d = callbackParameters(r, src, ts, prototype, type);
        if (d.error) return d;
        if (prototype != close) return issue(ts[prototype], ExpectedParen);
        type = qualify(type, inner);
    }
    if (innerBounds != None) {
        Diagnostic d = fixedRows(r, src, ts, innerBounds, type);
        if (d.error) return d;
    }
    if (direct || (blockAlias && ts[close + 1].kind == '[' && ts[close + 1].high)) {
        ts[open].value = name == None ? i : name;
        ts[open].numberType = type;
        ts[open].high = baseTypeId;
        ts[marker].numberType = i;
        // A cast or sizeof has no identifier to lead the body parser
        // back to the bounds. Link the last bracket to the first.
        if (name == None && checkRowPointer(ts, close)) {
            ts[i - 1].high = close + 1;
            r->abstractRows = 1;
        }
    }
    return Diagnostic{};
}

// Bind (*name)(...) or (*name)[...] after a declaration specifier. Parentheses
// keep their token positions, including across a chunk boundary. An
// identifier can still hide a typedef and be called as F(*p).
MC_NOINLINE inline Diagnostic bindDeclarator(DEV Records *r, DEV const uchar *src, DEV Token *ts,
                                          uint open, REF uint &skip) {
    // Redundant grouping can surround the entire pointer declarator,
    // e.g. int ((*transform)(const char *)). Bind the outermost opener.
    uint group = open;
    while (group && ts[group - 1].kind == '(') --group;
    uint stars = group;
    while (stars && (qualifierWord(ts[stars - 1].kind) || ts[stars - 1].kind == '*')) --stars;
    if (!stars) return Diagnostic{};
    uint at = stars;
    if (ts[at - 1].kind == ',') {
        // Find the specifiers of the *first* declarator in the list. It
        // may be an ordinary scalar or array, with no callback marker.
        uint nesting = 0;
        --at;
        while (at) {
            uint k = ts[at - 1].kind;
            if (!nesting && (k == ';' || k == '{' || k == '}')) break;
            if (k == '(' || k == '[') {
                if (!nesting) {
                    if (k == '(' && at > 1 && ts[at - 2].kind == For) break;
                    return Diagnostic{};
                }
                --nesting;
            }
            if (k == ')' || k == ']') ++nesting;
            --at;
        }
        while (ts[at].kind == Static || ts[at].kind == Extern || functionSpecifier(ts[at].kind) ||
               ts[at].kind == Auto || ts[at].kind == Register) ++at;
        at = skipQualifiers(ts, at);
        if (recordWord(ts[at].kind) || ts[at].kind == Enum) ++at;
        if (ts[at].kind == Ident || ts[at].kind == Void) ++at;
        else if (arithmeticWord(ts[at].kind)) {
            while (arithmeticWord(ts[at].kind) || qualifierWord(ts[at].kind)) ++at;
            while (at && qualifierWord(ts[at - 1].kind)) --at;
        } else return Diagnostic{};
        if (!at || at >= stars - 1) return Diagnostic{};
    }
    bool shared = at != stars;
    uint last = ts[at - 1].kind;
    if (last == Ident) {
        --at;
        if (at && (recordWord(ts[at - 1].kind) || ts[at - 1].kind == Enum)) --at;
        else {
            uint alias = aliasAt(r, src, ts, ts[at], at);
            if (!alias || typeAlias(r, alias - 1).type == None) return Diagnostic{};
            uint j = skipQualifiers(ts, open + 2);
            if (ts[j].kind == '*') j = skipQualifiers(ts, j + 1);
            // A typedef can be the result of a function returning a
            // callback, or of a pointer to that kind of function.
            if (ts[j].kind == '(' && ts[j + 1].kind == '*' && !skipGroup(ts, j, '(', ')'))
                return Diagnostic{};
            bool named = ts[j].kind == Ident;
            if (named) ++j;
            while (ts[j].kind == '[') if (!skipBound(ts, j)) return Diagnostic{};
            if (ts[j].kind == '(' && !skipGroup(ts, j, '(', ')')) return Diagnostic{};
            if (ts[j].kind != ')') return Diagnostic{};
            uint next = ts[j + 1].kind;
            bool grouped = named && (next == '=' || next == ';' || next == ',' || next == ')');
            if (!grouped && next != '(' && next != '[') return Diagnostic{};
            ts[at].alias = alias;
        }
    } else if (arithmeticWord(last)) {
        while (at && (arithmeticWord(ts[at - 1].kind) || qualifierWord(ts[at - 1].kind))) --at;
        bindArithmetic(ts, skipQualifiers(ts, at), r->plainChar);
    } else if (last == Void) --at;
    else return Diagnostic{};
    while (at && qualifierWord(ts[at - 1].kind)) --at;
    uint extent = 0;
    uint type = readBase(r, ts, at, extent);
    if (shared) at = stars;
    type = pointers(r, ts, at, type, extent);
    if (at != group || type == None) return issue(ts[open], BadType);
    uint name = None;
    skip = open;
    Diagnostic d = nestedDeclarator(r, src, ts, skip, type, name, extent, true);
    if (!d.error && group != open) {
        uint close = skip;
        for (uint j = group; j < open; ++j) {
            if (ts[skip].kind != ')') return issue(ts[skip], ExpectedParen);
            ++skip;
        }
        ts[group].numberType = ts[open].numberType;
        ts[group].high = ts[open].high;
        ts[group].value = name == None ? skip : name;
        if (name == None && ts[close - 1].kind == ']' && ts[close - 1].high) {
            uint first = ts[close - 1].high;
            ts[skip - 1].high = first;
            ts[first - 1].numberType = skip;
        }
        if (name != None) {
            uint marker = name + 1;
            while (ts[marker].kind == '[') if (!skipBound(ts, marker)) return issue(ts[marker], BadArray);
            if (ts[marker].numberType != close) return issue(ts[marker], BadCallback);
            ts[marker].numberType = skip;
        }
    }
    // A function returning a pointer still has ordinary parameters.
    // Let the type pass bind any nested types in its own parameter list.
    if (!d.error && name != None && ts[name + 1].kind == '(') skip = name + 1;
    // Bounds can contain further type names, including a cast with
    // another variably modified row pointer. Visit their stars too.
    if (!d.error && baseType(type) == RowType) skip = open + 2;
    if (d.error == BadTypedef) d.error = BadCallback;
    return d;
}

// GNU layout attributes can precede the tag name or follow the closing
// brace. Keep both with the definition until its nested tags are complete.
inline Diagnostic recordHead(DEV const uchar *src, DEV const Token *ts, uint at, REF RecordFrame &frame) {
    frame = RecordFrame{};
    frame.start = at;
    frame.head = at + 1;
    if (ts[frame.head].kind == Attribute) {
        Diagnostic d = memberAttributes(src, ts, frame.head, frame.attrs);
        if (d.error) return d;
    }
    frame.open = frame.head + uint(ts[frame.head].kind == Ident);
    if (frame.head != at + 1 && ts[frame.open].kind != '{') return issue(ts[at + 1], BadAttribute);
    return Diagnostic{};
}

MC_NOINLINE inline Diagnostic layoutFields(DEV Records *r, DEV const uchar *src, DEV Token *ts,
                                           RecordFrame frame, uint close) {
    uint type = ts[frame.start].value, i = frame.open;
    uint cap = ts[frame.start].numberType;
    DEV Record &tag = recordTag(r, tagIndex(type));
    if (tag.bytes) return issue(ts[i - 1], RedefinedRecord);
    tag.first = r->fieldCount;
    if (frame.attrs.alignment.standard) return issue(ts[i], BadAlignment);
    if (frame.attrs.alignment.bytes) tag.alignment = frame.attrs.alignment.bytes;
    uint cursor = 0; // in bits until the final tail padding
    uint components = 0, maximum = 0;
    ++i;
    while (ts[i].kind != '}') {
        if (ts[i].kind == PackPragma) { i += 4; continue; }
        if (ts[i].kind == StaticAssert) {
            uint stop = 0, unused = 0;
            uint next = assertionEnd(ts, i, stop);
            if (next == None) return issue(ts[i], BadAssertion);
            i += 2;
            Diagnostic d = typeConstant(r, src, ts, i, unused, false, false, stop);
            if (d.error) return d;
            i = next;
            continue;
        }
        MemberAttrs prefix = {};
        if (attributeStart(ts[i].kind)) {
            Diagnostic d = memberAttributes(src, ts, i, prefix);
            if (d.error) return d;
        }
        uint base = skipQualifiers(ts, i);
        if (recordWord(ts[base].kind) || ts[base].kind == Enum) {
            Diagnostic d = recordWord(ts[base].kind) ? bindTag(r, src, ts, base, tag.end)
                           : ts[base].high ? Diagnostic{} : enumReference(r, src, ts, base);
            if (d.error) return d;
        } else if (typeQuery(ts[base].kind)) earlyQuery(r, src, ts, base, tag.end == None);
        else bindSpecifier(r, src, ts, base);
        uint bound = 0;
        uint spec = readBase(r, ts, i, bound);
        if (spec == None) return issue(ts[i], BadRecord);
        if (attributeStart(ts[i].kind)) {
            Diagnostic d = memberAttributes(src, ts, i, prefix);
            if (d.error) return d;
        }
        for (;;) {
            if (tag.flexible && !tag.isUnion) return issue(ts[i], BadFlexible);
            if (tag.isUnion) cursor = 0;
            uint name = None, extent = bound;
            uint member = pointers(r, ts, i, spec, extent);
            if (member == None || functionType(member)) return issue(ts[i], BadType);
            bool anonymous = ts[i].kind == ';' && record(member) && recordWord(ts[base].kind) &&
                             recordTag(r, tagIndex(member)).name == None && ts[base].high == i;
            if (anonymous) name = base;
            else if (ts[i].kind == '(' && ts[i + 1].kind == '*') {
                Diagnostic d = nestedDeclarator(r, src, ts, i, member, name, extent);
                if (d.error) return d;
            } else if (ts[i].kind != ':') {
                name = declaratorName(ts, i);
                if (isVoid(member) || name == None) return issue(ts[i], BadRecord);
                Diagnostic sizeError = fixedBound(r, src, ts, i, member, extent);
                if (sizeError.error) return sizeError;
                finishDeclarator(ts, i, name);
            }
            if (!anonymous && name != None && fieldIndex(r, src, ts, type, ts[name]) != None)
                return issue(ts[name], DuplicateField);
            MemberAttrs attrs = prefix;
            if (ts[i].kind == Attribute) {
                Diagnostic d = memberAttributes(src, ts, i, attrs);
                if (d.error) return d;
            }
            uint width = typeSize(r, member);
            bool tight = frame.attrs.tight || attrs.tight;
            uint alignment = width, bits = 0, count = 0;
            if (ts[i].kind == ':') {
                uint colon = i++;
                if (!width || pointer(member) || record(member) || floating(member) || isAtomic(member) || extent)
                    return issue(ts[colon], BadBitField);
                Diagnostic d = typeConstant(r, src, ts, i, count, false, true);
                if (d.error) return d;
                if (ts[i].kind == Attribute) {
                    d = memberAttributes(src, ts, i, attrs);
                    if (d.error) return d;
                    tight = tight || attrs.tight;
                }
                if (attrs.alignment.standard) return issue(ts[colon], BadAlignment);
                uint unit = width * 8;
                if ((!count && name != None) || count > (booleanType(member) ? 1 : unit))
                    return issue(ts[colon], BadBitField);
                // A packed nonempty bit-field may cross a natural storage
                // unit. An unnamed zero-width field still starts a new unit.
                uint boundary = tight && count && !cap ? 1 : unit;
                uint requested = 8 * attrs.alignment.bytes;
                if (requested > boundary) boundary = requested;
                // Any active pragma cap suppresses automatic unit breaks.
                // Zero-width separators still use their natural boundary.
                if (cap && count && boundary > cap * 8) boundary = cap * 8;
                if (!count || (!cap && (cursor % boundary) + count > unit)) cursor = alignTo(cursor, boundary);
                else if (requested && (!cap || requested <= cap * 8)) cursor = alignTo(cursor, requested);
                alignment = boundary < 8 ? 1 : boundary / 8;
                bits = (count << 3) | (cursor & 7);
            } else {
                if (!width) return issue(ts[name], IncompleteRecord);
                uint leaf = leafType(r, member);
                alignment = typeSize(r, leaf) >> uint(complexType(leaf));
                if (record(leaf)) {
                    Record inner = recordTag(r, tagIndex(leaf));
                    if (inner.flexible) {
                        if (!tag.isUnion || extent) return issue(ts[name], BadFlexible);
                        tag.flexible = 1;
                    }
                    if (!isAtomic(leaf)) alignment = inner.alignment;
                    tag.memberQualifiers |= inner.memberQualifiers;
                }
                if (!validAlignment(attrs.alignment, alignment)) return issue(ts[name], BadAlignment);
                uint atomicAlign = isAtomic(leaf) ? alignment :
                                   record(leaf) ? recordTag(r, tagIndex(leaf)).atomicAlignment : 0;
                if (tight) alignment = 1;
                if (attrs.alignment.bytes > alignment) alignment = attrs.alignment.bytes;
                if (cap && alignment > cap) alignment = cap;
                if (alignment < atomicAlign) return issue(ts[name], BadAlignment);
                if (atomicAlign > tag.atomicAlignment) tag.atomicAlignment = atomicAlign;
                cursor = alignTo(cursor, alignment * 8);
                if (extent == None) {
                    // Trailing storage contributes alignment, but no
                    // elements, to sizeof. Its offset can precede the
                    // trailing padding of the fixed part.
                    if (tag.isUnion || !tag.count || ts[i].kind != ';') return issue(ts[name], BadFlexible);
                    tag.flexible = 1;
                } else {
                    if (extent > MaxRecordBytes / width) return issue(ts[name], RecordLimit);
                    count = width * (extent ? extent : 1) * 8;
                }
            }
            if (name != None) {
                if (!r->fits(r->fieldCount + 1, PageFields)) return issue(ts[name], RecordLimit);
                uint fp = fpClass(r, leafType(r, member));
                if (!tag.count) tag.fp = fp;
                else if (tag.fp != fp) tag.fp = 0;
                if (fp) {
                    uint n = count >> (3 + fpShift(fp));
                    if (!tag.isUnion) components += n;
                    else if (n > components) components = n;
                }
                tag.memberQualifiers |= qualifiers(member);
                if (isAtomic(leafType(r, member))) tag.memberQualifiers |= AtomicQual;
                if (alignment > tag.alignment) tag.alignment = alignment;
                // Keep real subobjects contiguous for positional initialization
                // and union changes. Splice just the names for lookup.
                uint id = r->fieldCount++, first = id, last = id;
                recordField(r, id) = Field{anonymous ? None : name, member, extent, cursor / 8, bits};
                if (anonymous) {
                    Record child = recordTag(r, tagIndex(member));
                    first = child.firstVisible;
                    last = child.lastVisible;
                    for (uint j = first; j != None; j = recordField(r, j).next) {
                        uint token = recordField(r, j).name;
                        if (fieldIndex(r, src, ts, type, ts[token]) != None) return issue(ts[token], DuplicateField);
                        if (j == last) break;
                    }
                    for (uint j = child.first; j < child.first + child.count; ++j) recordField(r, j).outer = id;
                }
                if (tag.lastVisible != None) recordField(r, tag.lastVisible).next = first;
                else tag.firstVisible = first;
                tag.lastVisible = last;
                ++tag.count;
            }
            cursor += count;
            if (cursor > maximum) maximum = cursor;
            if (cursor > MaxRecordBytes * 8) return issue(ts[i], RecordLimit);
            if (ts[i].kind != ',') break;
            ++i;
        }
        if (ts[i].kind != ';') return issue(ts[i], ExpectedSemi);
        ++i;
    }
    if (i != close || !tag.count) return issue(ts[i], BadRecord);
    tag.bytes = alignTo((maximum + 7) / 8, tag.alignment);
    if (tag.bytes > MaxRecordBytes) return issue(ts[i], RecordLimit);
    // Flatten arrays and nested records. Padding, including space taken by
    // an unnamed bit-field, breaks homogeneity.
    if (tag.fp && (tag.flexible || components > 4 || tag.bytes != components << fpShift(tag.fp))) tag.fp = 0;
    return Diagnostic{};
}

// A colon can instead begin an unnamed bit-field or separate a generic
// association from its expression. Only consume an actual type name.
inline Diagnostic enumHead(DEV Records *r, DEV const uchar *src, DEV Token *ts, uint at,
                           REF uint &open, REF uint &fixed, bool member = false) {
    uint head = skipAnnotations(ts, at + 1, MaybeUnused | Deprecated | NoDiscard);
    open = head + uint(ts[head].kind == Ident);
    if (ts[open].kind != ':' || r->version < C23) return Diagnostic{};
    uint i = open + 1, spec = skipQualifiers(ts, i);
    if (!typeStart(ts[spec].kind)) {
        if (ts[spec].kind != Ident) return Diagnostic{};
        uint id = aliasAt(r, src, ts, ts[spec], spec);
        if (!id || typeAlias(r, id - 1).type == None) return Diagnostic{};
    }
    if (typeQuery(ts[spec].kind)) earlyQuery(r, src, ts, spec, !r->blockScope);
    else bindSpecifier(r, src, ts, spec);
    uint extent = 0;
    uint type = readBase(r, ts, i, extent) & ~(QualMask | AtomicQual);
    if (extent || type < BoolType || type > ULongLongType) return issue(ts[spec], BadEnumBase);
    if (ts[i].kind != '{' && (member || ts[i].kind != ';' || head != at + 1 || head == open))
        return issue(ts[i], BadEnum);
    fixed = type;
    open = i;
    return Diagnostic{};
}

inline Diagnostic defineEnum(DEV Records *r, DEV const uchar *src, DEV Token *ts,
                             uint at, uint end, REF uint &i, uint fixed);

// Resolve enclosed definitions from the inside out. A finished definition
// points past its closing brace, so the parent's fields remain contiguous
// even when a member defines another nested struct or union.
MC_NOINLINE inline Diagnostic defineRecord(DEV Records *r, DEV const uchar *src, DEV Token *ts,
                                           RecordFrame outer, uint end, REF uint &i) {
    uint depth = 1;
    r->work.definitions[0] = outer;
    i = outer.open + 1;
    while (depth) {
        uint k = ts[i].kind;
        if (k == '{' && ts[i - 1].kind == '(' && end != None && r->gnu) {
            uint next = afterStatementBlock(ts, i);
            if (next == None) return issue(ts[i], BadBrace);
            i = next;
            continue;
        }
        if (k == End || k == '{') return issue(ts[i], BadRecord);
        if (k == AlignSpec) {
            Diagnostic d = foldAlignment(r, src, ts, i);
            if (d.error) return d;
            i = ts[i].high;
            continue;
        }
        if (k == Enum) {
            uint open = 0, fixed = 0;
            Diagnostic d = enumHead(r, src, ts, i, open, fixed, true);
            if (d.error) return d;
            if (ts[open].kind == '{') {
                d = defineEnum(r, src, ts, i, end, open, fixed);
                if (d.error) return d;
                i = open;
                continue;
            }
        }
        if (recordWord(k)) {
            RecordFrame nested;
            Diagnostic d = recordHead(src, ts, i, nested);
            if (d.error) return d;
            if (ts[nested.open].kind == '{') {
                if (depth == MaxFrames) return issue(ts[i], DeepNesting);
                d = bindTag(r, src, ts, i, end, true, nested.head);
                if (d.error) return d;
                r->work.definitions[depth++] = nested;
                i = nested.open + 1;
                continue;
            }
        }
        if (k != '}') { ++i; continue; }
        RecordFrame frame = r->work.definitions[--depth];
        uint close = i++;
        if (ts[i].kind == Attribute) {
            Diagnostic d = memberAttributes(src, ts, i, frame.attrs);
            if (d.error) return d;
        }
        Diagnostic d = layoutFields(r, src, ts, frame, close);
        if (d.error) return d;
        ts[frame.start].high = i;
        ts[close].value = 1; // inside a declaration, never a function boundary
    }
    return Diagnostic{};
}

inline Diagnostic addAlias(DEV Records *r, DEV const uchar *src, DEV Token *ts,
                           uint name, uint type, uint extent, uint end) {
    uint prior = bindingAt(r, src, ts, ts[name], name);
    if (prior) {
        Alias a = typeAlias(r, prior - 1);
        if (a.end == end) {
            if (a.type == None || type == None) return issue(ts[name], EnumConflict);
            if (a.type == ConstantObject || type == ConstantObject) return issue(ts[name], BadConstexpr);
            if (a.type != type || a.extent != extent || extent == DeferredBound)
                return issue(ts[name], AliasConflict);
            ts[name].kind = AliasName;
            return Diagnostic{};
        }
    }
    if (!r->aliasCount)
        for (uint j = 0; j < MaxAliases; ++j) r->work.heads[j] = 0;
    if (!r->fits(r->aliasCount + 1, PageAliases)) return issue(ts[name], AliasLimit);
    uint slot = bucket(src, ts[name], MaxAliases);
    typeAlias(r, r->aliasCount) = Alias{name, type, extent, end, r->work.heads[slot]};
    r->work.heads[slot] = ++r->aliasCount;
    if (type != ConstantObject) ts[name].kind = type == None ? EnumName : AliasName;
    return Diagnostic{};
}

inline Diagnostic defineEnum(DEV Records *r, DEV const uchar *src, DEV Token *ts,
                             uint at, uint end, REF uint &i, uint fixed) {
    uint head = skipAnnotations(ts, at + 1, MaybeUnused | Deprecated | NoDiscard);
    uint name = ts[head].kind == Ident ? head : None;
    uint id = r->enumCount;
    if (name != None) {
        uint prior = enumAt(r, src, ts, name);
        if (prior != None && r->work.enums[prior].end == end) {
            if (r->work.enums[prior].representation != (fixed ? fixed | FixedDeclaration : ForwardEnum))
                return issue(ts[name], TagConflict);
            id = prior;
        }
        for (uint j = 0; j < r->tagCount; ++j)
            if (recordTag(r, j).name != None && recordTag(r, j).end == end && sameName(src, ts[name], ts[recordTag(r, j).name]))
                return issue(ts[name], TagConflict);
    }
    if (id == MaxEnums) return issue(ts[at], EnumLimit);
    bool forward = id != r->enumCount;
    if (!forward) ++r->enumCount;
    // A fixed enum can refer to its own size while defining a member.
    uint known = fixed ? enumType(id, fixed) : 0;
    r->work.enums[id] = EnumTag{name, end, fixed ? fixed | FixedDefinition : 0};
    uint bits = 0, first = r->aliasCount;
    bool negative = false, wideNegative = false, overflow = false;
    U64 largest = 0;
    ConstValue value = constantValue(0, IntType);
    ++i;
    for (;;) {
        if (ts[i].kind != Ident) return issue(ts[i], BadEnum);
        uint member = i++;
        i = skipAnnotations(ts, i);
        if (ts[i].kind == '=') {
            ++i;
            Diagnostic d = typeConstant(r, src, ts, i, bits, false);
            if (d.error) return d;
            value = r->work.constants.values[0];
        } else if (overflow) return issue(ts[member], fixed ? FixedEnumRange : EnumWidth);
        U64 n = value.bits();
        bool minus = !unsignedInteger(value.type) && (n >> 63);
        bool fits = minus ? n == integerBits(value.low, IntType) : n <= 0x7ffffffful;
        if (fixed) {
            // Equal bit patterns can represent opposite signs, even
            // without truncation (for example UINT64_MAX and -1).
            if (integerBits(n, fixed) != n || ((n >> 63) && unsignedInteger(value.type) != unsignedInteger(fixed)))
                return issue(ts[member], FixedEnumRange);
        } else if (!fits && !r->gnu && r->version < C23) return issue(ts[member], EnumRange);
        if (!fixed) {
            if (minus) { negative = true; wideNegative |= !fits; }
            else if (n > largest) largest = n;
        }
        // Only an enum without a fixed representation chooses an
        // interim integer type from each initializer.
        ts[member].numberType = fixed ? known : fits ? IntType : value.type;
        ts[member].high = value.high;
        Diagnostic d = addAlias(r, src, ts, member, None, value.low, end);
        if (d.error) return d;
        if (fixed) {
            value = constantValue(n + 1, known);
            overflow = !minus && (value.bits() <= n || (!unsignedInteger(fixed) && value.high >> 31));
        } else {
            overflow = !minus && n == ~U64(0);
            uint next = ts[member].numberType;
            if (next == IntType && n == 0x7ffffffful) next = LongType;
            else if (next == UIntType && n == 0xfffffffful) next = ULongType;
            else if (!unsignedInteger(next) && n == 0x7ffffffffffffffful) next = ULongType;
            value = constantValue(n + 1, next);
        }
        if (ts[i].kind != ',') break;
        ++i;
        if (ts[i].kind == '}') break;
    }
    if (ts[i].kind != '}') return issue(ts[i], BadEnum);
    ts[i++].value = 1; // inside a declaration, never a header boundary
    if (fixed) {
        ts[at].value = known;
        ts[at].high = i;
        return Diagnostic{};
    }
    if (negative && (largest >> 63)) return issue(ts[at], EnumWidth);
    bool extended = wideNegative || largest > 0x7ffffffful;
    uint base = negative ? (extended ? LongType : IntType) : (largest > 0xfffffffful ? ULongType : UIntType);
    // Apple Clang gives all members of an extended enum its selected
    // integer type after the closing brace, including small constants.
    if (extended)
        for (uint j = first; j < r->aliasCount; ++j) ts[typeAlias(r, j).name].numberType = base;
    uint type = enumType(id, base);
    r->work.enums[id].representation = base;
    if (forward) {
        // Update already-interned pointers, including callback parameters
        // and tag fields. The final integer rank depends on the enumerators.
        uint old = ((id + 1) << TagShift) | ForwardEnum;
        uint mask = ~TypeMask | BaseMask;
        for (uint j = 0; j < r->aliasCount; ++j)
            if ((typeAlias(r, j).type & mask) == old) typeAlias(r, j).type ^= old ^ type;
        for (uint j = 0; j < r->fieldCount; ++j)
            if ((recordField(r, j).type & mask) == old) recordField(r, j).type ^= old ^ type;
        for (uint j = 0; j < r->rowCount; ++j)
            if ((r->work.rows[j].type & mask) == old) r->work.rows[j].type ^= old ^ type;
        for (uint j = 0; j < r->callbackCount; ++j) {
            DEV Symbol &fn = callbackSignature(r, j);
            if ((fn.type & mask) == old) fn.type ^= old ^ type;
            for (uint a = 0; a < fn.arity; ++a)
                if ((fn.types[a] & mask) == old) fn.types[a] ^= old ^ type;
        }
    }
    ts[at].value = type;
    ts[at].high = i;
    return Diagnostic{};
}

// GNU measures width in bytes. The Arm and Clang spellings count lanes.
// Accept only literal sizes here so no unchecked length reaches the layout pass.
MC_NOINLINE inline Diagnostic vectorAttribute(DEV const uchar *src, DEV const Token *ts,
                                              REF uint &i, REF uint &amount, REF bool &lanes) {
    if (amount || ts[++i].kind != '(' || ts[++i].kind != '(' || ts[++i].kind != Ident)
        return issue(ts[i], BadAttribute);
    Token name = ts[i];
    DEV const uchar *p = src + name.pos;
    uint n = name.value;
    if (n > 4 && p[0] == '_' && p[1] == '_' && p[n - 2] == '_' && p[n - 1] == '_') {
        p += 2;
        n -= 4;
    }
    lanes = matches(p, n, "neon_vector_type") || matches(p, n, "ext_vector_type");
    if ((!lanes && !matches(p, n, "vector_size")) || ts[++i].kind != '(')
        return issue(name, BadAttribute);
    Token size = ts[++i];
    amount = size.value;
    if (size.kind != Number || size.high || floating(size.numberType) || !amount || amount > 16 ||
        ts[++i].kind != ')' || ts[++i].kind != ')' || ts[++i].kind != ')')
        return issue(size, BadAttribute);
    ++i;
    return Diagnostic{};
}

// A vector has positional elements but no named fields. Intern by lane
// type and width so independent declarations get identical signatures.
inline uint internVector(DEV Records *r, uint lane, uint bytes) {
    DEV uint &id = r->work.vectors[bytes == 16][lane];
    if (id) return id;
    uint shift = widthShift(lane), count = bytes >> shift;
    if (!r->fits(r->tagCount + 1, PageTags) || !r->fits(r->fieldCount + count, PageFields)) return 0;
    uint fp = bytes == 16 ? Vector128Class : Vector64Class;
    recordTag(r, r->tagCount++) = Record{None, r->fieldCount, count, bytes, bytes, 0, fp};
    for (uint j = 0; j < count; ++j)
        recordField(r, r->fieldCount++) = Field{None, lane, 0, j << shift};
    id = (r->tagCount << TagShift) | VectorType;
    return id;
}
MC_NOINLINE inline Diagnostic vectorLayout(DEV Records *r, Token name, uint amount, bool lanes,
                                          REF uint &type, uint extent) {
    uint lane = signatureType(type);
    if (extent || !((lane >= CharType && lane <= ULongLongType) || lane == FloatType || lane == DoubleType))
        return issue(name, BadAttribute);
    uint bytes = lanes ? amount << widthShift(lane) : amount;
    if (bytes != 8 && bytes != 16) return issue(name, BadAttribute);
    uint id = internVector(r, lane, bytes);
    // Comparisons use an integer mask even for floating-point inputs.
    if (!id || !internVector(r, comparisonLane(r, lane), bytes)) return issue(name, RecordLimit);
    type = qualify(id, qualifiers(type));
    return Diagnostic{};
}

inline Diagnostic defineAliases(DEV Records *r, DEV const uchar *src, DEV Token *ts,
                                uint start, uint end, REF uint &i) {
    i = start + 1;
    uint amount = 0;
    bool lanes = false;
    if (ts[i].kind == Attribute) {
        Diagnostic d = vectorAttribute(src, ts, i, amount, lanes);
        if (d.error) return d;
    }
    uint at = skipQualifiers(ts, i);
    uint type = None, bound = 0;
    if (recordWord(ts[at].kind)) {
        RecordFrame frame;
        Diagnostic d = recordHead(src, ts, at, frame);
        if (d.error) return d;
        bool definition = ts[frame.open].kind == '{';
        d = bindTag(r, src, ts, at, end, definition, frame.head);
        if (d.error) return d;
        if (definition) {
            uint after;
            d = defineRecord(r, src, ts, frame, end, after);
            if (d.error) return d;
        }
    } else if (typeQuery(ts[at].kind)) earlyQuery(r, src, ts, at, end == None);
    else bindSpecifier(r, src, ts, at);
    bool inherited = (typeQuery(ts[at].kind) && !ts[at].high) ||
                     (ts[at].alias && typeAlias(r, ts[at].alias - 1).extent == DeferredBound);
    if (type == None) type = readBase(r, ts, i, bound, inherited ? IntType : None);
    if (type == None) return issue(ts[i], BadTypedef);
    if (ts[i].kind == Attribute) {
        Diagnostic d = vectorAttribute(src, ts, i, amount, lanes);
        if (d.error) return d;
    }
    if (amount) {
        Diagnostic d = vectorLayout(r, ts[at], amount, lanes, type, bound);
        if (d.error) return d;
    }
    for (;;) {
        uint extent = bound, declarator = i;
        bool delayed = inherited, required = inherited;
        uint element = pointers(r, ts, i, type, extent);
        if (element == None) return issue(ts[i], BadTypedef);
        uint name = 0;
        if (ts[i].kind == '(' && ts[i + 1].kind == '*') {
            if (inherited) return issue(ts[i], BadTypedef);
            Diagnostic d = nestedDeclarator(r, src, ts, i, element, name, extent, false, end != None);
            if (d.error) return d;
            if (end != None && checkRowPointer(ts, name + 1)) {
                delayed = true;
                required = variableRows(r, element);
            }
            else if (variableRows(r, element)) return issue(ts[name], BadTypedef);
        } else {
            name = declaratorName(ts, i);
            if (name == None) return issue(ts[i], BadTypedef);
            if (ts[i].kind == '(') {
                if (inherited || extent || functionType(element)) return issue(ts[i], BadTypedef);
                Diagnostic d = callbackParameters(r, src, ts, i, element);
                if (d.error) return d;
                // A typedef of a function is distinct from a typedef of a
                // pointer to it. Only a parameter implicitly gains a star.
                element -= Pointer;
            } else {
                uint open = i;
                Diagnostic d = fixedBound(r, src, ts, i, element, extent);
                if (d.error) {
                    if (end == None || d.error != BadArray || ts[open].kind != '[' ||
                        ts[open + 1].kind == ']' || isVoid(element) || maxPointer(element)) return d;
                    i = open;
                    while (ts[i].kind == '[') if (!skipBound(ts, i)) return d;
                    delayed = required = true;
                }
                // Automatic names can hide apparently constant enum uses.
                // The body rechecks these bounds against the live locals.
                if (end != None) for (uint j = open; j < i; ++j) {
                    uint k = ts[j].kind;
                    if (k == EnumUse || k == AliasSpec) ts[j].kind = Ident;
                    if (ts[j].kind == Ident) delayed = true;
                }
                finishDeclarator(ts, i, name);
            }
        }
        if (ts[i].kind == Attribute) {
            if (delayed) return issue(ts[i], BadTypedef);
            uint size = 0;
            bool count = false;
            Diagnostic d = vectorAttribute(src, ts, i, size, count);
            if (d.error) return d;
            d = vectorLayout(r, ts[name], size, count, element, extent);
            if (d.error) return d;
        }
        if (delayed) {
            // A temporary type is sufficient to finish scanning this
            // declaration. Runtime row IDs belong only to its body.
            ts[start].high = 1;
            ts[name].numberType = declarator;
            ts[name].high = uint(required);
            if (required) extent = DeferredBound;
        }
        if (extent && !required) {
            uint width = typeSize(r, element);
            if (!width) return issue(ts[name], IncompleteRecord);
            if (extent != None && extent > MaxStaticBytes / width) return issue(ts[name], StaticLimit);
            // An array typedef can become the element of another array.
            // Publish it before parallel header workers see that use.
            if ((extent == None || extent <= MaxRecordBytes / width) && defineRow(r, element, extent) == None)
                return issue(ts[name], RowLimit);
        }
        Diagnostic d = addAlias(r, src, ts, name, element, extent, end);
        if (d.error) return d;
        if (ts[i].kind != ',') break;
        ++i;
    }
    if (ts[i].kind != ';') return issue(ts[i], BadTypedef);
    ts[start].value = i;
    return Diagnostic{};
}

// Resolve expressions where the structure is defined. An access from
// another scope must not rebind identifiers or depend on the order in
// which initializer workers happen to run. The preceding delimiter has
// three unused payload words, enough for one unconverted scalar.
MC_NOINLINE inline Diagnostic foldMembers(DEV Records *r, DEV const uchar *src, DEV Token *ts,
                                         uint i, uint end) {
    while (i < end) {
        uint k = ts[i].kind;
        if (k == '{' || k == '}' || k == ',') { ++i; continue; }
        if (k == '.' || k == '[') {
            while (ts[i].kind == '.' || ts[i].kind == '[') {
                if (ts[i].kind == '.') {
                    if (ts[++i].kind != Ident) return issue(ts[i], BadDesignator);
                    ++i;
                } else if (!skipBound(ts, i)) return issue(ts[i], BadDesignator);
            }
            if (ts[i].kind != '=') return issue(ts[i], BadDesignator);
            ++i;
            continue;
        }
        if (k == StringToken) { do { ++i; } while (ts[i].kind == StringToken); continue; }
        uint stop = initializerEnd(ts, i), mark = i - 1, low = 0;
        uint before = ts[mark].kind;
        if (stop == None || stop == i || stop > end || (before != '{' && before != '=' && before != ','))
            return issue(ts[i], BadConstexpr);
        Diagnostic d = typeConstant(r, src, ts, i, low, false, false, stop, ConstexprSpec);
        if (d.error) return d;
        ConstValue v = r->work.constants.values[0];
        if (complexType(v.type) || (pointer(v.type) && v.truth())) return issue(ts[mark + 1], BadConstexpr);
        ts[mark].numberType = v.type;
        ts[mark].value = v.low;
        ts[mark].high = v.high;
    }
    return Diagnostic{};
}

// Fold in source order. Preserve the declarator and initializer spelling
// for storage, diagnostics and the enclosing body's shadow checks.
MC_NOINLINE inline Diagnostic defineConstant(DEV Records *r, DEV const uchar *src, DEV Token *ts,
                                             uint at, uint end, REF uint &skip) {
    uint i = at + 1, base = skipQualifiers(ts, i), type = None, extent = 0;
    bool inferred = ts[base].kind == Auto, stars = false;
    if (inferred) {
        uint q = readQualifiers(ts, i);
        ++i;
        if ((q | readQualifiers(ts, i)) & ~ConstQual) return issue(ts[at], BadConstexpr);
    } else {
        if (recordWord(ts[base].kind) || ts[base].kind == Enum) {
            Diagnostic d = ts[base].kind == Enum ? enumReference(r, src, ts, base) : bindTag(r, src, ts, base);
            if (d.error) return d;
        } else if (typeQuery(ts[base].kind)) earlyQuery(r, src, ts, base, end == None);
        else bindSpecifier(r, src, ts, base);
        type = readBase(r, ts, i, extent);
        stars = ts[i].kind == '*';
        type = pointers(r, ts, i, type, extent);
        if (type == None || extent == DeferredBound || !typeSize(r, type) || variableRows(r, type))
            return issue(ts[at], BadConstexpr);
        uint leaf = leafType(r, type);
        if (isVolatile(leaf) || (qualifiers(leaf) & RestrictQual) || complexType(leaf) || shortVector(leaf))
            return issue(ts[at], BadConstexpr);
        if (record(leaf)) {
            Record tag = recordTag(r, tagIndex(leaf));
            if (tag.flexible || (tag.memberQualifiers & (VolatileQual | AtomicQual | RestrictQual)))
                return issue(ts[at], BadConstexpr);
        }
    }
    uint first = i;
    for (;;) {
        if (ts[i].kind != Ident) return issue(ts[i], BadConstexpr);
        uint name = i++;
        bool array = ts[i].kind == '[';
        // A constexpr object cannot have a variably modified type. Check
        // every explicit bound before publishing the new name.
        while (ts[i].kind == '[') {
            ++i;
            if (inferred) return issue(ts[i], BadConstexpr);
            if (i == name + 2 && ts[i].kind == ']') { ++i; continue; }
            uint bound = 0;
            Diagnostic d = typeConstant(r, src, ts, i, bound, true);
            if (d.error) return d;
        }
        if (ts[i].kind != '=') return issue(ts[i], BadConstexpr);
        uint init = i++;
        uint stop = initializerEnd(ts, i);
        if (stop == None || stop == i || ts[stop].kind == '}') return issue(ts[init], BadConstexpr);
        bool braces = ts[i].kind == '{';
        if ((inferred && braces) || ((inferred || stars) && ts[stop].kind == ',')) return issue(ts[at], BadConstexpr);
        if (!inferred && (array || extent || record(type))) {
            if (!braces && !((array || extent) && stringInit(type, ts[i]))) return issue(ts[i], BadConstexpr);
            // The ordinary initializer cursor knows the exact destination
            // of each nested scalar, including after a designator.
            Diagnostic d = addAlias(r, src, ts, name, ConstantObject, init, end);
            if (d.error) return d;
            ts[init].value = ConstantObject;
            if (!array && !extent) {
                d = foldMembers(r, src, ts, init + 1, stop);
                if (d.error) return d;
                ts[init].high = type;
            }
            skip = init + 1;
            if (ts[stop].kind != ',') break;
            i = stop + 1;
            continue;
        }
        uint limit = stop;
        if (braces) {
            if (ts[--limit].kind != '}') return issue(ts[i], BadConstexpr);
            ++i;
            if (limit > i && ts[limit - 1].kind == ',') --limit;
        }
        // Reject self-reference to an explicitly typed object before its
        // value is available. An inferred name enters scope after its value.
        if (!inferred) {
            Diagnostic d = addAlias(r, src, ts, name, ConstantObject, init, end);
            if (d.error) return d;
        }
        ConstValue v = constantValue(0, IntType);
        if (i < limit) {
            uint low = 0;
            Diagnostic d = typeConstant(r, src, ts, i, low, false, false, limit, ConstexprSpec);
            if (d.error) return d;
            v = r->work.constants.values[0];
        } else if (stop != i + 1) return issue(ts[init], BadConstexpr);
        if (inferred) {
            type = signatureType(v.type);
            Diagnostic d = addAlias(r, src, ts, name, ConstantObject, init, end);
            if (d.error) return d;
        }
        if (!exactInitializer(v, type)) return issue(ts[init + 1], BadConstexpr);
        ts[init].numberType = v.type;
        ts[init].value = v.low;
        ts[init].high = v.high;
        skip = stop;
        if (ts[stop].kind != ',') break;
        i = stop + 1;
    }
    ts[at].high = first;
    ts[at].numberType = qualify(type, ConstQual);
    ts[at].value = extent;
    return Diagnostic{};
}

// Canonicalize storage-class position before binding identifiers or tags.
// Only cross declaration specifiers at a declaration boundary. In particular
// an array parameter's [const static N] must stay inside its brackets.
inline void prepareDeclarations(DEV Unit *u, DEV const uchar *src, DEV Token *ts, DEV Chunk *chunks) {
    uint next = 0, cap = 0;
    for (uint b = 0; b < chunksFor(u->size); ++b) {
        if (chunks[b].flags & HasWide) {
            combineWide(src, ts, u, chunks[b].first, chunks[b].count, next);
            if (u->diag.error) return;
        }
        uint end = chunks[b].first + chunks[b].count;
        if (chunks[b].flags & HasBrackets) {
            for (uint i = chunks[b].first; i < end; ++i) {
                if (ts[i].kind != '[' || ts[i + 1].kind != '[') continue;
                u->diag = markAttribute(src, ts, i);
                if (u->diag.error) return;
            }
        }
        // Mark the keyword, before any lookahead for nested tags or typedefs.
        // Only chunks with a pragma or types under a cap need this walk.
        if ((chunks[b].flags & HasPack) || (cap && (chunks[b].flags & HasTypes))) {
            for (uint i = chunks[b].first; i < end; ++i) {
                if (recordWord(ts[i].kind)) ts[i].numberType = cap;
                if (ts[i].kind != PackPragma) continue;
                if (i + 3 >= u->tokens || ts[i + 1].kind != '(' || ts[i + 2].kind != StringToken ||
                    ts[i + 3].kind != ')') { u->diag = issue(ts[i], PPDirective); return; }
                Token arg = ts[i + 2];
                DEV const uchar *p = src + arg.pos + 1;
                if (matches(p, arg.value, "pack(1)")) cap = 1;
                else if (matches(p, arg.value, "pack(2)")) cap = 2;
                else if (matches(p, arg.value, "pack(4)")) cap = 4;
                else if (matches(p, arg.value, "pack(8)")) cap = 8;
                else if (matches(p, arg.value, "pack(16)")) cap = 16;
                else if (matches(p, arg.value, "pack(0)")) cap = 0;
                else { u->diag = issue(ts[i], PPDirective); return; }
                ts[i + 3].kind = PackEnd;
            }
        }
        if (!(chunks[b].flags & HasStorage)) continue;
        for (uint i = chunks[b].first; i < end; ++i) {
            Token storage = ts[i];
            if (storage.kind != Static && storage.kind != Extern && storage.kind != Typedef &&
                !functionSpecifier(storage.kind) && storage.kind != ThreadSpec && storage.kind != ConstexprSpec &&
                !automaticWord(storage.kind)) continue;
            uint start = i;
            while (start && qualifierWord(ts[start - 1].kind)) --start;
            if (start && ts[start - 1].kind == Ident) {
                --start; // typedef name or tag
                if (start && (recordWord(ts[start - 1].kind) || ts[start - 1].kind == Enum)) --start;
                while (start && qualifierWord(ts[start - 1].kind)) --start;
            } else {
                while (start && (arithmeticWord(ts[start - 1].kind) || ts[start - 1].kind == Void ||
                                 qualifierWord(ts[start - 1].kind))) --start;
            }
            // A block binding always uses the explicit storage token,
            // even with preceding function or thread-local specifiers.
            if (storage.kind == Static || storage.kind == Extern || storage.kind == Register)
                while (start && (ts[start - 1].kind == ThreadSpec || functionSpecifier(ts[start - 1].kind) ||
                                 ts[start - 1].kind == ConstexprSpec ||
                                 (u->version >= C23 && ts[start - 1].kind == Auto)))
                    --start;
            if (storage.kind == ConstexprSpec && start && ts[start - 1].kind == Auto) --start;
            if (start == i) continue;
            uint prev = start ? ts[start - 1].kind : ';';
            if (prev != ';' && prev != PackEnd && prev != '{' && prev != '}' && prev != '(' &&
                !functionSpecifier(prev) && !((functionSpecifier(storage.kind) || storage.kind == ThreadSpec) &&
                                    (prev == Static || prev == Extern)) &&
                !(storage.kind == ConstexprSpec && (prev == Static || prev == Register)) &&
                !(prev == ',' && storage.kind == Register)) continue;
            // Retain original source positions for diagnostics. Keep the
            // type pass's chunk hints valid across a split declaration.
            for (uint j = i; j > start; --j) {
                uint k = ts[j - 1].kind;
                if (recordWord(k) || k == Enum || k == ConstexprSpec) chunks[ts[j].pos / ChunkSize].flags |= HasTypes;
                ts[j] = ts[j - 1];
            }
            if (storage.kind == Typedef || storage.kind == ConstexprSpec)
                chunks[ts[start].pos / ChunkSize].flags |= HasTypes;
            ts[start] = storage;
        }
    }
}

// Ordinary chunks need no second scan. A definition can consume tokens
// in later chunks, including field types already bound by defineRecord.
inline void layoutRecords(DEV Unit *u, DEV Records *r, DEV const uchar *src, DEV Token *ts,
                          DEV Chunk *chunks, bool plain) {
    r->gnu = u->gnu;
    r->version = u->version;
    r->plainChar = u->plainChar;
    r->abstractRows = r->typeQueries = 0;
    for (uint j = 0; j < RowType; ++j) r->work.vectors[0][j] = r->work.vectors[1][j] = 0;
    r->aliasCount = r->tagCount = r->fieldCount = r->enumCount = r->callbackCount = r->rowCount = 0;
    if (plain || u->diag.error) return;
    prepareDeclarations(u, src, ts, chunks);
    if (u->diag.error) return;
    uint skip = 0;
    for (uint b = 0; b < chunksFor(u->size); ++b) {
        r->typeQueries |= chunks[b].flags & HasTypeQueries;
        if (!(chunks[b].flags & HasTypes)) continue;
        int depth = chunks[b].depth;
        uint end = chunks[b].first + chunks[b].count;
        for (uint i = chunks[b].first; i < end; ++i) {
            uint k = ts[i].kind;
            depth += int(k == '{') - int(k == '}');
            if (i < skip) continue;
            r->blockScope = uint(depth > 0);
            if (k == ConstexprSpec) {
                uint scope = depth ? bodyEnd(ts, chunks, i + 1, u->tokens) : None;
                if (depth && scope == None) { u->diag = issue(ts[i], BadBrace); return; }
                u->diag = defineConstant(r, src, ts, i, scope, skip);
                if (u->diag.error) return;
                continue;
            }
            if (k == AlignSpec) {
                u->diag = foldAlignment(r, src, ts, i);
                if (u->diag.error) return;
                skip = ts[i].high;
                continue;
            }
            if (k == '*' && i >= 2 && ts[i - 1].kind == '(') {
                u->diag = bindDeclarator(r, src, ts, i - 1, skip);
                if (u->diag.error) return;
                continue;
            }
            if (k == Typedef || k == Enum) {
                uint at = skipQualifiers(ts, i + uint(k == Typedef));
                bool enumeration = ts[at].kind == Enum;
                uint open = at, fixed = 0;
                if (enumeration) {
                    u->diag = enumHead(r, src, ts, at, open, fixed);
                    if (u->diag.error) return;
                }
                bool definition = enumeration && ts[open].kind == '{';
                bool forward = enumeration && !definition && (k == Typedef || ts[open].kind == ';');
                uint scope = None;
                if (depth && (definition || forward || k == Typedef)) {
                    scope = bodyEnd(ts, chunks, i + 1, u->tokens);
                    if (scope == None) { u->diag = issue(ts[i], BadBrace); return; }
                }
                if (definition) {
                    // Definitions are supported in declarations at file or
                    // block scope. Do not leak a prototype or for-init scope.
                    uint first = i;
                    while (first && qualifierWord(ts[first - 1].kind)) --first;
                    if (first && (ts[first - 1].kind == Static || ts[first - 1].kind == Extern)) --first;
                    while (first && ts[first - 1].kind == AttributeEnd) first = ts[first - 1].high;
                    uint prev = first ? ts[first - 1].kind : ';';
                    if (prev != ';' && prev != PackEnd && prev != '{' && prev != '}') {
                        u->diag = issue(ts[at], BadEnum); return;
                    }
                    skip = open;
                    u->diag = defineEnum(r, src, ts, at, scope, skip, fixed);
                } else if (forward) {
                    if (fixed && (k == Typedef || (at && ts[at - 1].kind != ';' && ts[at - 1].kind != '{' &&
                                   ts[at - 1].kind != '}' && ts[at - 1].kind != PackEnd))) {
                        u->diag = issue(ts[at], BadEnum);
                        return;
                    }
                    u->diag = forwardEnum(r, src, ts, at, scope, open, fixed);
                    skip = open;
                } else if (enumeration) u->diag = enumReference(r, src, ts, at);
                if (u->diag.error) return;
                if (k == Typedef) {
                    u->diag = defineAliases(r, src, ts, i, scope, skip);
                    if (u->diag.error) return;
                    // An expression in the specifier may still contain a
                    // cast with a tag, an enum or a nested declarator.
                    if (typeQuery(ts[at].kind) && !ts[at].high) skip = at + 1;
                }
                continue;
            }
            if (!recordWord(k)) continue;
            RecordFrame frame;
            u->diag = recordHead(src, ts, i, frame);
            if (u->diag.error) return;
            uint open = frame.open;
            bool definition = ts[open].kind == '{';
            uint scope = None;
            if (depth && (definition || ts[open].kind == ';')) {
                scope = bodyEnd(ts, chunks, i + 1, u->tokens);
                if (scope == None) { u->diag = issue(ts[i], BadBrace); return; }
            }
            u->diag = bindTag(r, src, ts, i, scope, definition || ts[open].kind == ';', frame.head);
            if (u->diag.error) return;
            if (definition) {
                u->diag = defineRecord(r, src, ts, frame, scope, open);
                if (u->diag.error) return;
                skip = open;
            }
            if (!depth && ts[open].kind == ';') ts[i].kind = RecordDeclaration;
        }
    }
}
} // namespace mc
