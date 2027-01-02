#pragma once
#include "records.h"
#include "constants.h"
#include "assembler.h"
#include "neon.h"

namespace mc {

// The IR names virtual temporary slots. Each branch joins with identical
// live slots on both paths. Branch operands are IR indices until lowering.
enum Opcode : uint {
    Literal = 512, Load, Store, ToBool, Invoke, Jump, JumpZero, JumpNonzero, Ret, RetZero,
    LocalAddress, ArrayAddress, StringAddress, GlobalAddress, ReadMemory, ReadKeep, WriteMemory, WriteKeep,
    OffsetPlus, OffsetMinus, Distance, Narrow, Extend, ZeroArray, CopyString, JumpZero64, JumpNonzero64, RetVoid, Update,
    FieldAddress, CopyRecord, CopyKeep, CaptureRecord, NoOp, Match32, Match64, JumpCondition, InvokeDiscard,
    CaseCompare32, CaseCompare64, MatchRange32, MatchRange64, TableIndex32, TableIndex64, TableSlot,
    PassVarArg, PassPromoted, FirstVarArg, ReadVarArg, MeasureArray, SizeProduct, AllocateArray, ArrayBytes, RestoreStack,
    ReadBits, ReadBitsKeep, WriteBits, WriteBitsKeep, UpdateBits, ConvertReal, BitQuery, FillRange,
    AsmInput, AsmOutput, AsmFlag, AsmSave, AsmRestore, AsmWord1, AsmWord2, AsmWord3, AsmBarrier,
    AsmEdges, AsmSkip, AsmCall,
    PairRead, PairReadKeep, PairStore, PairStoreKeep, PairCast, PairMake, PairLiteral,
    PairUnary, PairTruth, PairUpdate, PairBinary, PairCall,
    VectorOp, VectorKeep, VectorStore, VectorSave, VectorSaveKeep, VectorForward,
    VectorMemory, LabelAddress, LabelTarget, IndirectJump, ThreadAddress, EnterExpr, ExitExpr, TempOffset
};
static_assert(uint(ConstexprSpec) < uint(Literal), "tokens must not overlap IR opcodes");
// AllocateArray holds an 8-bit home slot, a 19-bit fixed stride, the
// log2 alignment when greater than 16, and the empty initializer flag.
enum : uint { ArrayStrideMask = (1u << 19) - 1, ArrayAlignShift = 27, ZeroAllocation = 1u << 31 };
struct Op {
    // Until lowering, pc stores a call or argument offset, a string's
    // byte count, a pointer stride or the high word of a literal or case value.
    uint kind, arg, slot, pc;
};
enum : uint { VectorHome = 1u << 28, DiscardUpdate = 1u << 16, AtomicNew = 1u << 16,
              AtomicRecord = 1u << 17, VectorCall = 1u << 19, BuiltinCall = 1u << 30 };
inline uint atomicRecordMode(uint bytes) {
    return AtomicRecord | (bytes == 1 ? UCharType : bytes == 2 ? UShortType : bytes == 4 ? UIntType : ULongType);
}
struct Operator {
    // ':' holds the exit jump and first arm's type. Assignments hold the
    // destination place and type while the right operand is evaluated.
    // ScalarCast and ConstantP save the first token for constant testing.
    // VoidCast saves the IR position and the previous address-taken flag.
    uint kind, arg, base;
};
// On a loop's closing Jump, slot identifies the first IR index to
// revisit, and pc points to its exit test or None. A for loop jumps
// to the step, which follows its test in the parser's output.
enum : uint { LoopBack = 1u << 31 };
struct Frame {
    // A do body uses branch as the head of its pending continue jumps.
    // Its test branches directly to again, the first operation of the body.
    uint kind, saved, branch, again, breaks, start;
    uint selector, caseEnd, fallback;
    uint allocation; // last active dynamic array on entry
};
inline bool controlStatement(uint k) { return k == If || k == While || k == Do || k == For || k == Switch; }

// Staged cases grow down from the end of a function's IR arena. They hold
// {label token, body target, low word, high word}. Use the token as the
// tie-breaker so duplicate diagnostics point to the later occurrence.
// Range endpoints share the same label token. The target index is
// bounded by the IR arena, leaving its top two bits available here.
enum : uint { CaseLow = 1u << 31, CaseHigh = 1u << 30 };
inline bool caseLess(Op a, Op b) {
    if (a.pc != b.pc) return a.pc < b.pc;
    if (a.slot != b.slot) return a.slot < b.slot;
    return a.kind < b.kind;
}
inline void sortCases(DEV Op *items, uint n) {
    // In-place heapsort has bounded work even for already sorted labels.
    uint start = n / 2;
    while (n > 1) {
        Op value;
        if (start) value = items[--start];
        else {
            value = items[--n];
            items[n] = items[0];
        }
        uint parent = start;
        while (parent * 2 + 1 < n) {
            uint child = parent * 2 + 1;
            if (child + 1 < n && caseLess(items[child], items[child + 1])) ++child;
            if (!caseLess(value, items[child])) break;
            items[parent] = items[child];
            parent = child;
        }
        items[parent] = value;
    }
}
inline U64 caseKey(Op item) { return (U64(item.pc) << 32) | item.slot; }

// Adjacent keys reaching the same statement form one interval, including
// runs of ordinary C case labels. Compact toward the end of the arena so
// the vacated slots can immediately be reused for dispatch operations.
MC_NOINLINE inline uint mergeCases(DEV Op *items, uint first, uint end) {
    uint out = end;
    while (first < end) {
        Op high = items[--end];
        Op low = (high.arg & CaseHigh) ? items[--end] : high;
        uint target = high.arg & ~CaseHigh;
        while (first < end) {
            Op prev = items[end - 1];
            if ((prev.arg & ~CaseHigh) != target || caseKey(prev) + 1 != caseKey(low)) break;
            --end;
            low = (prev.arg & CaseHigh) ? items[--end] : prev;
        }
        if (caseKey(low) != caseKey(high)) {
            high.arg |= CaseHigh;
            low.arg |= CaseLow;
            items[--out] = high;
        }
        items[--out] = low;
    }
    return out;
}
// A struct is represented by its address. A scalar lvalue ends in a Load
// or ReadMemory so '&' and assignment can recover the same address.
enum : uint { Indirect = MaxLocals, FunctionDesignator, DynamicSize = 1u << 31 };
inline bool dynamicSize(uint size) { return size != None && (size & DynamicSize); }
struct Expr {
    uint type, place, arraySize;
    uint registered = 0;
    uint copies = 1; // only for an initializer destination
    uint literal = 0; // one-based IR position for an exact scalar broadcast
};
struct InitFrame {
    uint type, extent, offset, count;
    uint implicit, maximum;
    uint bits = 0;
    // Only the root uses this cursor. None selects the sparse byte map.
    uint filled = 0;
    uint firstUnion = 0;
    uint mapBase = 0;
    uint copies = 1;
};
// An automatic array or struct can need several expression evaluations.
// A zero stride means there is no pending aggregate initializer.
struct LocalInit {
    uint var, stride, level;
    bool exact = false;
};
enum : uint { LabelBuckets = 64, MaxUnionChoices = 1024 };
struct UnionChoice {
    uint offset, member;
};
// Additional state for a pending sizeof, call or compound assignment.
// offset holds frame usage, a source position or the IR index of a load.
struct OperatorState {
    uint offset, calls, rowSizes;
};
struct Scratch {
    a64::Block assembly;
    TypeInstance instances[MaxLocalRows];
    InitFrame aggregates[MaxFrames];
    Row rows[MaxLocalRows];
    Local locals[MaxLocals];
    Expr values[MaxValues];
    Operator operators[MaxOps];
    OperatorState state[MaxOps];
    Frame frames[MaxFrames];
    ConstantStack constants, indices;
    GenericScratch generic;
    uint labels[LabelBuckets];
    UnionChoice unions[MaxUnionChoices];
    uint initialized[(MaxSparseBytes + 31) / 32];
};

inline uint compound(uint k) {
    switch (k) {
        case AddEq: return '+';
        case SubEq: return '-';
        case MulEq: return '*';
        case DivEq: return '/';
        case ModEq: return '%';
        case XorEq: return '^';
        case BitAndEq: return '&';
        case BitOrEq: return '|';
        case ShlEq: return Shl;
        case ShrEq: return Shr;
        default: return 0;
    }
}

struct Parser {
    DEV const uchar *src;
    DEV const Token *ts;
    DEV Token *queries = nullptr;
    DEV Records *fileTypes = nullptr;
    DEV Symbol *fs;
    DEV const Records *records;
    DEV const uint *table;
    DEV Scratch *scratch;
    DEV Op *ir;
    DEV Initial *initials;
    DEV LineRow *trace;
    bool blockInitializer, allowPointerSign, splitLiterals, jumpTables;
    uint slots, limit, i, live, frames, depth, pending, unevaluated;
    uint visibleSymbols = None; // file-scope snapshot for prototype checks
    uint namedArgs; // None outside a variadic function, possibly zero in C23
    uint localRows, instances, unionCount, sparseBytes;
    uint nameBytes; // sizeof __func__ including its terminator
    uint gotos, hasLabels, allocation;
    // While a GNU statement expression runs, suspended expression stacks
    // occupy the high ends of their existing scratch arrays.
    uint heldValues, heldOps, heldInits, callFloor, yieldedType, tentativeSizes;
    bool paused, resuming;
    uint labelUses = None, indirectSite = 0, commonScope = None;
    Body result;

    uint kind() const { return ts[i].kind; }
    void fail(uint code) {
        if (!result.diag.error) result.diag = issue(ts[i], code);
    }
    bool take(uint k) {
        if (kind() != k || result.diag.error) return false;
        ++i;
        return true;
    }
    bool require(uint k) {
        if (take(k)) return true;
        fail(k == ';' ? ExpectedSemi : ExpectedParen);
        return false;
    }
    uint emit(uint k, uint arg = 0, uint slot = 0, uint extra = 0) {
        if (result.ops >= limit || result.diag.error) { fail(Capacity); return 0; }
        if (k >= PairRead && k <= VectorStore && !unevaluated) result.addressed = 1;
        uint n = result.ops++;
        ir[n] = Op{k, arg, slot, extra};
        return n;
    }
    void patch(uint op) {
        if (!result.diag.error) ir[op].arg = result.ops;
    }
    void patchList(uint at) {
        while (at != None) {
            uint next = ir[at].arg;
            patch(at);
            at = next;
        }
    }
    void push(uint k, uint arg, uint type = IntType, uint place = None, uint bytes = 0) {
        if (depth >= MaxValues - heldValues) { fail(DeepNesting); return; }
        scratch->values[depth] = Expr{type, place, bytes};
        emit(k, arg, depth++, bytes);
        if (k == Literal && !result.diag.error) scratch->values[depth - 1].literal = result.ops;
        if (heldValues + depth > result.temps) result.temps = heldValues + depth;
    }
    uint findLocal(Token name) const {
        for (uint j = live; j > 0; --j)
            if (sameName(src, name, ts[scratch->locals[j - 1].name])) return j - 1;
        return None;
    }
    // The type pass knows the intervals of typedefs and enumerators. Only this
    // worker knows which later ordinary declarations are still live.
    bool visibleBinding(uint at, uint local) const {
        uint id = ts[at].alias ? ts[at].alias : ts[at].high;
        return id && (local == None || typeAlias(records, id - 1).name > scratch->locals[local].name);
    }
    // A local hiding a binding has the same candidate ID on its own
    // declarator. Test IDs directly when no variable lookup is needed.
    bool unshadowed(uint at, uint id) const {
        if (!id) return false;
        if (blockInitializer) return !initials[at].width;
        for (uint j = live; j; --j) {
            Token name = ts[scratch->locals[j - 1].name];
            if ((name.alias | name.high) == id) return false;
        }
        return true;
    }
    bool enumConstant(uint at) const {
        return enumerator(ts[at]) && unshadowed(at, ts[at].high);
    }
    uint constantObject(uint at, bool localScope) const {
        uint id = objectBinding(ts[at]);
        if (!id) return 0;
        if (blockInitializer) return initials[at].width ? 0 : id;
        if (!localScope) return id;
        uint local = findLocal(ts[at]);
        return local == None || scratch->locals[local].name <= typeAlias(records, id - 1).name ? id : 0;
    }
    bool startsType(uint at) const {
        at = skipQualifiers(ts, at);
        if (!ts[at].alias) return typeStart(ts[at].kind);
        return unshadowed(at, ts[at].alias);
    }
    GenericBindings genericBindings() const {
        return GenericBindings{nullptr, src, nullptr, scratch->locals, scratch->instances, live, instances};
    }
    uint typeInstance(uint at) const {
        return genericBindings().instance(records, ts, at);
    }
    uint localType(REF uint &at, REF uint &extent) const {
        return readType(records, ts, at, extent, typeInstance(at));
    }
    bool variableType(uint type) const {
        return baseType(type) == RowType && dynamicSize(rowInfo(type).bytes);
    }
    MC_NOINLINE uint layoutOperand() {
        uint start = i, bytes = 0;
        if (ts[i + 1].kind != '(' || !startsType(i + 2)) {
            fail(kind() == AlignOf ? BadType : BadOffset);
            return 0;
        }
        if (kind() == AlignOf && (typeInstance(i + 2) != None || typeQuery(ts[skipQualifiers(ts, i + 2)].kind))) {
            i += 2;
            uint extent = 0, type = localType(i, extent);
            if (type == None || !objectSize(type) || !take(')')) { fail(BadType); return 0; }
            return objectAlignment(type);
        }
        Diagnostic d = layoutValue(records, src, ts, i, &scratch->indices, bytes);
        if (d.error) { result.diag = d; return 0; }
        bool index = false;
        for (uint j = start; j < i; ++j) {
            if (ts[j].kind == '[' || ts[j].kind == ']') index = ts[j].kind == '[';
            if (index && enumerator(ts[j]) && !enumConstant(j)) {
                result.diag = issue(ts[j], BadArray);
                return 0;
            }
        }
        return bytes;
    }
    uint lookup(Token name) const {
        uint slot = bucket(src, name, slots);
        while (table[slot] != None) {
            uint id = table[slot];
            if (sameName(src, name, ts[fs[id].name]))
                return id >= visibleSymbols || fs[id].fileExtent == NoFileDeclaration ? None : id;
            slot = (slot + 1) % slots;
        }
        return None;
    }
    void defer(uint k, uint arg) {
        if (pending == MaxOps - heldOps) { fail(DeepNesting); return; }
        uint base = k == ScalarCast ? i : k == ConstantP ? i - 2 : k == VoidCast ? result.addressed : depth;
        if (trace && k == CallOpen) scratch->state[pending].offset = ts[i].pos;
        scratch->operators[pending++] = Operator{k, arg, base};
    }
    void beginSize(uint used) {
        defer(SizeOf, result.ops);
        if (result.diag.error) return;
        // With live variable bounds, an expression can turn out to be
        // a VLA. Emit it normally so calls can capture their arguments.
        // Roll back frame storage if the operand proves to be fixed.
        uint saved = None;
        if (unevaluated || (!result.dynamicArrays && !result.rowSizes && !records->abstractRows)) ++unevaluated;
        else {
            ++tentativeSizes;
            // Fixed stack objects use up to 20 bits of storage. An
            // explicit frame boundary is always a multiple of 16.
            static_assert(MaxArrayBytes < (1u << 20) && MaxAlignment < (1u << 14), "sizeof frame state");
            saved = result.arrayBytes | ((result.stackAlignment >> 4) << 20) | (result.addressed << 30);
            scratch->state[pending - 1] = OperatorState{used, result.calls, result.rowSizes};
        }
        scratch->operators[pending - 1].base = saved;
    }
    uint typeAt(uint slot) const { return scratch->values[slot].type; }
    bool scalar(uint type) {
        if (!isVoid(type) && !record(type)) return true;
        fail(BadType);
        return false;
    }
    Row rowInfo(uint type) const {
        uint id = tagIndex(type);
        if (id < records->rowCount) return records->work.rows[id];
        if (id - MaxRows < localRows) return scratch->rows[id - MaxRows];
        return Row{};
    }
    uint objectSize(uint type) const {
        return row(type) ? rowInfo(type).bytes : typeSize(records, type);
    }
    // Automatic multidimensional arrays can name rows private to this
    // body. Their leaf alignment must use the same lookup as sizeof.
    MC_NOINLINE uint objectAlignment(uint type) const {
        while (row(type)) type = rowInfo(type).type;
        return typeAlignment(records, type);
    }
    void alignLocal(uint type, uint requested = 0) {
        if (unevaluated) return;
        uint alignment = objectAlignment(type);
        if (requested > alignment) alignment = requested;
        if (alignment <= 8) return;
        result.arrayBytes = alignTo(result.arrayBytes, alignment);
        if (alignment > result.stackAlignment) result.stackAlignment = alignment;
    }
    // Resolve the same shape to the same type in declarations, calls and
    // local expressions. A body never mutates the file's shared type table.
    uint localRow(uint type, uint extent) {
        if (fileTypes) {
            uint id = defineRow(fileTypes, type, extent);
            if (id == None) { fail(RowLimit); return type; }
            return id;
        }
        if (flexibleRecord(records, type)) { fail(BadFlexible); return type; }
        uint index = findRow(records->work.rows, records->rowCount, type, extent);
        if (index < records->rowCount) return rowId(index, type);
        index = findRow(scratch->rows, localRows, type, extent);
        if (index == localRows) {
            uint bytes = objectSize(type);
            if (!bytes || !extent || (extent != None && extent > MaxRecordBytes / bytes) || index == MaxLocalRows) {
                fail(RowLimit);
                return type;
            }
            scratch->rows[localRows++] = Row{rowElement(type), extent, extent == None ? 0 : bytes * extent};
        }
        return rowId(MaxRows + index, type);
    }
    // A variable row's identity includes its saved byte count. Never
    // reuse a slot merely because two declarations spell the same bound.
    uint runtimeRow(uint type, uint extent, uint size) {
        for (uint j = 0; j < localRows; ++j) {
            Row r = scratch->rows[j];
            if (r.type == rowElement(type) && r.bytes == size && (r.extent == extent || extent == DeferredBound))
                return rowId(MaxRows + j, type);
        }
        if (localRows == MaxLocalRows) { fail(RowLimit); return type; }
        scratch->rows[localRows] = Row{rowElement(type), extent, size};
        return rowId(MaxRows + localRows++, type);
    }
    MC_NOINLINE uint innerDimensions(uint type) {
        uint bounds[MaxDimensions - 1], count = 0;
        while (take('[')) {
            if (count == MaxDimensions - 1) { fail(RowLimit); return type; }
            bounds[count++] = integerConstant(true).low;
            if (result.diag.error) return type;
        }
        while (count && !result.diag.error) type = localRow(type, bounds[--count]);
        return type;
    }
    void unpackRow(REF uint &type, REF uint &extent) const {
        Row info = rowInfo(type);
        extent = info.extent;
        type = qualify(info.type, qualifiers(type));
    }
    uint truthMode(uint t) const { return floating(t) ? baseType(t) : uint(wideType(t)); }
    void truth(uint slot, uint t) {
        emit(complexType(t) ? PairTruth : ToBool, truthMode(t), slot);
    }
    bool realConversion(uint from, uint to) const {
        return floating(from) != floating(to) || complexType(from) != complexType(to) ||
               (floating(from) && widthShift(from) != widthShift(to));
    }
    uint castOp(uint from, uint to) const { return complexType(from) || complexType(to) ? PairCast : ConvertReal; }
    uint realTypes(uint from, uint to) const { return baseType(from) | (baseType(to) << 8); }
    PointerContext pointerContext() const {
        return PointerContext{records, fs, scratch->rows, localRows};
    }
    bool assignable(uint to, uint from) const {
        if (records->gnu && functionVoidPair(to, from)) return true;
        if (compatible(to, from, allowPointerSign)) return true;
        if (!pointer(to) || !pointer(from)) return false;
        pointerContext().complete(to, from);
        return compatible(to, from, allowPointerSign);
    }
    void convert(uint slot, uint to) {
        uint from = typeAt(slot);
        if (!assignable(to, from)) { fail(BadType); return; }
        if (pointer(to) || record(to)) return;
        // Test the full source before narrowing. For example, 256 and
        // a pointer with a zero low word must both convert to one.
        if (booleanType(to)) {
            if (!booleanType(from)) truth(slot, from);
        } else if (realConversion(from, to)) emit(castOp(from, to), realTypes(from, to), slot);
        else if (widthShift(to) < 2 && !halfPrecision(to)) emit(Narrow, baseType(to), slot);
        else if (wideType(to) && !wideType(from)) emit(Extend, unsignedInteger(from), slot);
    }
    void indirect(uint slot) {
        uint t = typeAt(slot);
        if (!pointer(t) || voidPointer(t)) { fail(BadPointer); return; }
        if (functionPointer(t)) {
            // *fp denotes the function itself and decays to the same
            // pointer in a value context. It never loads executable bytes.
            scratch->values[slot] = Expr{signatureType(t), FunctionDesignator, 0};
            return;
        }
        loadObject(slot, pointee(t));
    }
    // Named objects and members already have a known type. Avoid encoding
    // an artificial extra pointer level just to load from their address.
    void loadObject(uint slot, uint t) {
        if (incompleteEnum(t)) { fail(UnknownEnum); return; }
        if (row(t)) {
            uint size = objectSize(t), extent = 0;
            unpackRow(t, extent);
            scratch->values[slot] = Expr{t + Pointer, None, extent == None ? None : size};
            return;
        } else if (record(t)) {
            // Taking the address of an external object (or &*p) needs
            // no record layout. All uses that read it still need a size.
            if (!objectSize(t)) {
                uint n = pending;
                while (n && scratch->operators[n - 1].kind == '(') --n;
                if (!n || scratch->operators[n - 1].kind != AddressOf) {
                    fail(IncompleteRecord);
                    return;
                }
            }
        } else emit(complexType(t) ? PairRead : ReadMemory, t, slot);
        scratch->values[slot] = Expr{t, Indirect, 0};
    }
    void member(uint k) {
        uint slot = depth - 1;
        bool temporary = k == '.' && scratch->values[slot].place == None;
        bool registered = k == '.' && scratch->values[slot].registered;
        uint parent = typeAt(slot);
        if (k == Arrow && pointer(parent)) parent = pointee(parent);
        else if (k != '.') { fail(BadMember); return; }
        if (!record(parent) || isAtomic(parent)) { fail(BadMember); return; }
        if (!objectSize(parent)) { fail(IncompleteRecord); return; }
        ++i;
        if (kind() != Ident) { fail(ExpectedName); return; }
        uint index = fieldIndex(records, src, ts, parent, ts[i]);
        if (index == None) { fail(UnknownField); return; }
        ++i;
        Field f = visibleField(records, parent, index);
        if (f.offset) emit(FieldAddress, f.offset, slot);
        f.type = qualify(f.type, qualifiers(parent));
        if (f.bits) {
            uint place = bitLocation(f.bits, f.type) | (temporary ? FieldTemporary : 0);
            // The lowering sequence borrows argument registers for
            // partial-width loads and stores, even in a leaf function.
            if (!unevaluated) result.addressed = 1;
            emit(ReadBits, place, slot);
            scratch->values[slot] = Expr{bitValueType(f.bits, f.type), place, 0};
            return;
        }
        if (f.extent) scratch->values[slot] = Expr{f.type + Pointer, None,
            f.extent == None ? None : f.extent * objectSize(f.type)};
        else {
            loadObject(slot, f.type);
            if (temporary) scratch->values[slot].place = None;
        }
        scratch->values[slot].registered = registered;
    }
    bool modifiable(Expr value) {
        bool bits = bitPlace(value.place) && !(value.place & FieldTemporary);
        if ((value.place <= Indirect || bits) && !isConst(value.type)) return true;
        fail(BadLvalue);
        return false;
    }
    // The last two slots are the address (evaluated once) and the operand.
    // A fetch returns the old value. A compound assignment returns the new one.
    // C11 fetch operations use ptrdiff_t and count elements. The GNU
    // builtins use byte offsets and bypass this conversion.
    uint atomicStride(uint k, uint type, uint slot) {
        uint delta = typeAt(slot);
        if ((k != AtomicAdd && k != AtomicSub) || pointerOrNull(delta) || floating(delta) ||
            record(delta) || isVoid(delta) || functionPointer(type)) { fail(BadType); return 0; }
        uint bytes = voidPointer(type) && records->gnu ? 1 : objectSize(pointee(type));
        if (!bytes || dynamicSize(bytes)) { fail(BadPointer); return 0; }
        convert(slot, DifferenceType);
        return bytes;
    }
    void atomicUpdate(uint k, uint type, bool after) {
        if (booleanType(type) || floating(typeAt(depth - 1))) { fail(BadType); return; }
        uint stride = 0;
        if (pointer(type)) stride = atomicStride(k, type, depth - 1);
        else convert(depth - 1, baseType(type));
        if (result.diag.error) return;
        if (!unevaluated) result.addressed = 1;
        uint mode = pointer(type) ? ULongType : baseType(type);
        emit(k, mode | (after ? AtomicNew : 0), depth - 2, stride);
        --depth;
        scratch->values[depth - 1] = Expr{nonAtomic(signatureType(type)), None, 0};
    }
    void update(uint k) {
        Expr v = scratch->values[depth - 1];
        if (!modifiable(v) || !scalar(v.type)) return;
        if (nullType(v.type)) { fail(BadType); return; }
        if (complexType(v.type)) {
            --result.ops;
            emit(PairUpdate, baseType(v.type) | (uint(k == Dec || k == PreDec) << 8) |
                 (uint(k == PreInc || k == PreDec) << 9), depth - 1);
            scratch->values[depth - 1] = Expr{baseType(v.type), None, 0};
            return;
        }
        if (isAtomic(v.type)) {
            --result.ops;
            push(Literal, 1);
            if (!result.diag.error)
                atomicUpdate(k == Dec || k == PreDec ? AtomicSub : AtomicAdd, v.type, k == PreInc || k == PreDec);
            return;
        }
        if (bitPlace(v.place)) {
            --result.ops; // consume the original address, like an indirect update
            emit(UpdateBits, v.place | (uint(k == Dec || k == PreDec) << 16) |
                 (uint(k == PreInc || k == PreDec) << 17), depth - 1);
            scratch->values[depth - 1].place = None;
            return;
        }
        if ((!records->gnu && voidPointer(v.type)) || functionPointer(v.type)) { fail(BadPointer); return; }
        uint step = pointer(v.type) && !voidPointer(v.type) ? objectSize(pointee(v.type)) : 1;
        if (!step) { fail(row(pointee(v.type)) ? IncompleteObject : IncompleteRecord); return; }
        if (v.place == Indirect) --result.ops; // Update consumes the computed address itself.
        uint flags = (uint(k == Dec || k == PreDec) << 14) | (uint(k == PreInc || k == PreDec) << 15);
        emit(Update, v.place | ((pointer(v.type) ? uint(Pointer) : baseType(v.type)) << 8) | flags, depth - 1, step);
        scratch->values[depth - 1].place = None;
    }
    void unary(uint k) {
        uint slot = depth - 1;
        Expr v = scratch->values[slot];
        if (shortVector(v.type) && k != AddressOf) {
            if (k != Positive) {
                if (k != Neg && k != '~') { fail(BadType); return; }
                vectorOperation(k, slot, v.type);
            }
            scratch->values[slot] = Expr{signatureType(v.type), None, 0};
            return;
        }
        if (k != AddressOf && !scalar(v.type)) return;
        if (k == PreInc || k == PreDec) { update(k); return; }
        if (k == Dereference) { indirect(slot); return; }
        if (k == AddressOf) {
            if (v.registered) { fail(v.registered == 2 ? BadPointer : RegisterAddress); return; }
            if (bitPlace(v.place)) { fail(BitFieldAddress); return; }
            if (v.place == FunctionDesignator) {
                scratch->values[slot].place = None;
                return;
            }
            if (v.arraySize && objectPointer(v.type)) {
                uint element = pointee(v.type), size = objectSize(element);
                if (!size) { fail(BadPointer); return; }
                uint type = dynamicSize(v.arraySize) ? runtimeRow(element, DeferredBound, v.arraySize) :
                            localRow(element, v.arraySize == None ? None : v.arraySize / size);
                scratch->values[slot] = Expr{type + Pointer, None, 0};
                return;
            }
            if (v.place == None || maxPointer(v.type)) { fail(BadPointer); return; }
            if (!record(v.type)) --result.ops; // discard the final load, leaving the address for &*p
            else if (shortVector(v.type) && result.ops && ir[result.ops - 1].kind == ArrayAddress)
                ir[result.ops - 1].pc = 0; // an exposed address needs memory
            if (v.place != Indirect) {
                if (!unevaluated) result.addressed = 1;
                emit(LocalAddress, v.place, slot);
            }
            scratch->values[slot] = Expr{v.type + Pointer, None, 0};
            return;
        }
        if (pointerOrNull(v.type) && k != '!') { fail(BadPointer); return; }
        if (k == RealPart || k == ImagPart) {
            if (complexType(v.type)) {
                // A component of a complex lvalue is itself an lvalue.
                // Cancel the pair read before taking its address or writing it.
                if (v.place == Indirect) --result.ops;
                if (k == ImagPart) emit(FieldAddress, 1u << widthShift(v.type), slot);
                v.type &= ~1u;
                emit(ReadMemory, v.type, slot);
                scratch->values[slot] = v;
            } else if (k == ImagPart) {
                emit(Literal, 0, slot);
                scratch->values[slot] = Expr{baseType(v.type), None, 0};
            }
            return;
        }
        if (complexType(v.type)) {
            if (k == '!') emit(PairTruth, baseType(v.type) | 256, slot);
            else if (k != Positive) emit(PairUnary, baseType(v.type) | (uint(k == Neg) << 8), slot);
            scratch->values[slot] = Expr{k == '!' ? IntType : baseType(v.type), None, 0};
            return;
        }
        if (k == '~' && floating(v.type)) { fail(BadType); return; }
        if (k != Positive) emit(k, truthMode(v.type), slot);
        uint promoted = k == '!' ? IntType : promotedType(v.type);
        scratch->values[slot] = Expr{promoted, None, 0};
        if (v.literal && (k == Positive || k == Neg))
            scratch->values[slot].literal = v.literal ^ (k == Neg ? ZeroFlag : 0);
    }

    // Bits 0..4 hold the lane and bit 5 selects Q (128-bit) registers.
    // The selector in the high bits is independent of the result mask type.
    uint vectorMode(uint type) const {
        return vectorLane(records, type) | (uint(objectSize(type) == 16) << 5);
    }
    void vectorOperation(uint k, uint slot, uint type) {
        uint mode = vectorMode(type);
        if (!vectorAction(k, mode & BaseMask, mode & 32)) { fail(BadType); return; }
        emit(k == VStore ? VectorStore : VectorOp, (k << 8) | mode, slot);
    }
    // GNU vector operators allow a broadcast only when the scalar fits.
    // Check the source range first, then try a literal (including a unary
    // sign) at its actual value. Explicit vdup_n calls use normal C casts.
    MC_NOINLINE bool vectorScalar(uint slot, uint lane) const {
        uint from = baseType(typeAt(slot));
        uint width = 8u << widthShift(lane), bits = 8u << widthShift(from);
        if (floating(lane)) {
            uint precision = width == 64 ? 53 : 24;
            if (floating(from) ? bits <= width : bits - uint(!unsignedInteger(from)) <= precision) return true;
        } else {
            if (floating(from)) return false;
            if (from == BoolType || bits < width || (bits == width &&
                (unsignedInteger(lane) || !unsignedInteger(from)))) return true;
        }
        uint literal = scratch->values[slot].literal;
        if (!literal) return false;
        Op op = ir[(literal & ~ZeroFlag) - 1];
        U64 x = (U64(op.pc) << 32) | op.arg;
        if (literal & ZeroFlag) x = floating(from) ? x ^ signBit(from) : U64(0) - x;
        ConstValue value = constantValue(x, from);
        if (!floating(lane)) {
            if (width == 64) return true;
            if (!unsignedInteger(from) && (value.bits() >> 63)) return U64(0) - value.bits() <= (U64(1) << (width - 1));
            return value.bits() < (U64(1) << width);
        }
        ConstValue back = numericConstant(numericConstant(value, lane), from);
        return !back.invalid && back.bits() == value.bits();
    }
    MC_NOINLINE void vectorBinary(uint k, uint slot, uint a, uint b) {
        uint type = signatureType(shortVector(a) ? a : b);
        uint lane = vectorLane(records, type);
        if (shortVector(a) && shortVector(b)) {
            if (signatureType(a) != signatureType(b)) { fail(BadType); return; }
        } else {
            // Broadcast a scalar to the element width. The AST-free
            // expression stack still contains both operands at this point.
            uint at = slot + uint(shortVector(a)), t = typeAt(at);
            bool shift = k == Shl || k == Shr;
            if (pointerOrNull(t) || isVoid(t) || record(t) || complexType(t) ||
                (shift ? (!shortVector(a) || floating(t)) : !vectorScalar(at, lane))) {
                fail(BadType);
                return;
            }
            convert(at, lane);
            vectorOperation(VSplat, at, type);
        }
        vectorOperation(k, slot, type);
        if (comparison(k)) type = records->work.vectors[objectSize(type) == 16][comparisonLane(records, lane)];
        scratch->values[slot] = Expr{type, None, 0};
        --depth;
    }

    // Private spelling used by the generated arm_neon.h. Validate both
    // the numeric selector and the declared vector type before packing
    // them into a call frame. No source operand is evaluated twice.
    MC_NOINLINE void openVector() {
        ++i;
        if (!require('(')) return;
        uint extent = 0;
        uint type = startsType(i) ? localType(i, extent) : None;
        if (!record(type) || extent || !take(',') || kind() != Number) { fail(BadType); return; }
        Token selector = ts[i++];
        uint k = selector.value;
        if (selector.high || floating(selector.numberType) || k >= 1024 || !take(',')) {
            fail(BadType);
            return;
        }
        uint vector = type, count = vectorCount(k);
        if (count > 1) {
            Record group = recordTag(records, tagIndex(type));
            if (shortVector(type) || group.isUnion || group.count != 1) { fail(BadType); return; }
            Field field = recordField(records, group.first);
            vector = field.type;
            if (!shortVector(vector) || field.offset || field.extent != count ||
                objectSize(vector) * count != group.bytes || group.alignment != objectSize(vector)) {
                fail(BadType);
                return;
            }
        }
        if (!shortVector(vector)) { fail(BadType); return; }
        if (extractVector(k) || vectorLaneAccess(k)) {
            uint end = argumentEnd(ts, i);
            if ((k & 15) || end == None || ts[end].kind != ',') { fail(BadType); return; }
            ConstValue index = integerConstant(false, end, false, false, NeonBuiltin);
            if (index.high || index.low > 15 || !take(',')) { fail(BadType); return; }
            k += index.low;
        }
        if (!vectorAction(k, vectorLane(records, vector), objectSize(vector) == 16)) {
            fail(BadType);
            return;
        }
        defer(CallOpen, BuiltinCall | VectorCall | (k << 8) | signatureType(type));
    }
    MC_NOINLINE void invokeVector(uint arg, uint at, REF uint &used) {
        uint k = (arg & (VectorCall - 1)) >> 8;
        uint count = vectorArguments(k);
        if (depth != at + count) { fail(Arity); return; }
        uint type = (arg & ~TypeMask) | (vectorCount(k) > 1 ? RecordType : VectorType);
        if (vectorMemory(k)) {
            uint v = shortVector(type) ? type : recordField(records, recordTag(records, tagIndex(type)).first).type;
            uint ptr = (vectorLane(records, v) | (vectorWrite(k) ? 0 : ConstQual)) + Pointer;
            if (!assignable(ptr, typeAt(at))) { fail(BadPointer); return; }
            if (count == 2 && signatureType(typeAt(at + 1)) != type) { fail(BadType); return; }
            emit(VectorMemory, (k << 8) | vectorMode(v), at);
            if (!unevaluated) {
                result.addressed = 1;
                if (!vectorWrite(k)) callStorage(used, objectSize(type), type);
            }
            depth = at + 1;
            scratch->values[at] = Expr{vectorWrite(k) ? VoidType : type, None, 0};
            return;
        }
        uint lane = vectorLane(records, type);
        bool quad = objectSize(type) == 16;
        uint mask = records->work.vectors[quad][signedLane(lane) | 1];
        uint small = records->work.vectors[0][lane];
        uint out = type;
        if (k == VStore || k == VLoad) {
            uint ptr = (lane | (k == VLoad ? ConstQual : 0)) + Pointer;
            if (!assignable(ptr, typeAt(at))) { fail(BadPointer); return; }
            if (k == VStore) {
                if (signatureType(typeAt(at + 1)) != type) { fail(BadType); return; }
                out = VoidType;
            }
        } else if (k == VSplat) convert(at, lane);
        else {
            if (k == VHigh || k == VLow) out = small;
            if (longVector(k)) out = records->work.vectors[1][resizedLane(lane, true)];
            if (narrowVector(k)) out = records->work.vectors[0][resizedLane(lane, false) | uint(k == VQUnsigned)];
            if (comparison(k) || k == VTest) out = mask;
            if (!out) { fail(BadType); return; }
            for (uint j = 0; j < count; ++j) {
                uint expected = k == VJoin ? small : k == VSelect && !j ? mask :
                                k == VShift && j ? records->work.vectors[quad][signedLane(lane)] : type;
                if (!expected || signatureType(typeAt(at + j)) != expected) { fail(BadType); return; }
            }
        }
        vectorOperation(k, at, type);
        depth = at + 1;
        scratch->values[at] = Expr{out, None, 0};
    }

    void binary(uint k) {
        uint slot = depth - 2;
        uint a = typeAt(slot), b = typeAt(slot + 1), type = IntType;
        if (shortVector(a) || shortVector(b)) { vectorBinary(k, slot, a, b); return; }
        if (!scalar(a) || !scalar(b)) return;
        bool left = pointer(a), right = pointer(b);
        if (left && right && (comparison(k) || (k == '-' && row(pointee(a)) &&
            objectSize(pointee(a)) && objectSize(pointee(b))))) pointerContext().complete(a, b);
        if (nullType(a) || nullType(b)) {
            if ((k != Eq && k != Ne) || !pointerEquality(a, b, records->gnu)) { fail(BadType); return; }
            emit(k, Pointer, slot);
        } else if (!left && !right) {
            bool shift = k == Shl || k == Shr;
            uint mode = shift ? promotedType(a) : arithmeticType(a, b);
            if (complexType(a) || complexType(b)) {
                if (k != Eq && k != Ne && k != '+' && k != '-' && k != '*' && k != '/') { fail(BadType); return; }
                bool x = complexType(a), y = complexType(b);
                convert(slot, x ? mode : componentType(mode));
                convert(slot + 1, y ? mode : componentType(mode));
                // Retain the domains for mixed real/complex arithmetic.
                uint flags = mode | (uint(x) << 5) | (uint(y) << 6) | (k << 8);
                bool helper = y && (k == '/' || (k == '*' && x));
                emit(helper ? PairCall : PairBinary, flags, slot);
                scratch->values[slot] = Expr{comparison(k) ? IntType : mode, None, 0};
                --depth;
                return;
            }
            if (floating(a) || floating(b)) {
                if (!comparison(k) && k != '+' && k != '-' && k != '*' && k != '/') { fail(BadType); return; }
                convert(slot, mode);
                convert(slot + 1, mode);
            } else {
                if (wideType(mode) && !wideType(a)) emit(Extend, unsignedInteger(a), slot);
                if (!shift && wideType(mode) && !wideType(b)) emit(Extend, unsignedInteger(b), slot + 1);
            }
            if (!comparison(k)) type = mode;
            emit(k, mode, slot);
        } else if ((k == Eq || k == Ne) && pointerEquality(a, b, records->gnu)) {
            emit(k, Pointer, slot);
        } else if (comparison(k) && objectPointer(a) && objectPointer(b) && samePointee(a, b)) {
            // C99 6.5.8 also permits compatible incomplete types, including void.
            emit(k, Pointer, slot);
        } else if ((!records->gnu && (voidPointer(a) || voidPointer(b))) ||
                   functionPointer(a) || functionPointer(b)) {
            fail(BadPointer);
            return;
        } else if ((k == '+' && left != right) || (k == '-' && left && !right)) {
            type = nonAtomic(signatureType(left ? a : b));
            uint bytes = voidPointer(type) ? 1 : objectSize(pointee(type));
            if (!bytes) { fail(row(pointee(type)) ? IncompleteObject : IncompleteRecord); return; }
            uint index = left ? b : a;
            if (floating(index)) { fail(BadPointer); return; }
            // SMADDL and UMADDL multiply two 32-bit operands. With a
            // runtime stride the full width is needed on both sides.
            if (dynamicSize(bytes) && !wideType(index)) {
                convert(slot + uint(left), DifferenceType);
                index = DifferenceType;
            }
            uint flags = uint(right) | (uint(wideType(index)) << 1) | (uint(promotedType(index) == UIntType) << 2);
            emit(k == '+' ? OffsetPlus : OffsetMinus, flags, slot, bytes);
        } else if (left && right && k == '-' && samePointee(a, b)) {
            uint bytes = voidPointer(a) ? 1 : objectSize(pointee(a));
            if (!bytes) { fail(row(pointee(a)) ? IncompleteObject : IncompleteRecord); return; }
            emit(Distance, bytes, slot);
            type = DifferenceType;
        } else {
            fail(BadPointer);
            return;
        }
        scratch->values[slot] = Expr{type, None, 0};
        --depth;
    }
    // Replace the left operand's final load with just its destination.
    // Compound assignments also keep the old value above an indirect
    // address. Both slots survive nested calls and short-circuit branches.
    void beginAssignment(uint k) {
        Expr lhs = scratch->values[depth - 1];
        if (!modifiable(lhs)) return;
        if (pending == MaxOps - heldOps) { fail(DeepNesting); return; }
        if (shortVector(lhs.type) && k != '=') {
            if (depth == MaxValues - heldValues) { fail(DeepNesting); return; }
            emit(VectorKeep, vectorMode(lhs.type), depth - 1);
            scratch->values[depth++] = lhs;
            if (heldValues + depth > result.temps) result.temps = heldValues + depth;
        } else if (record(lhs.type)) {
            if (k != '=' || (recordTag(records, tagIndex(lhs.type)).memberQualifiers & ConstQual)) { fail(BadLvalue); return; }
        } else if (k == '=') {
            --result.ops;
            if (lhs.place != Indirect && !bitPlace(lhs.place)) --depth;
        } else if (isAtomic(lhs.type)) {
            --result.ops; // the exclusive loop will do the read
        } else if (lhs.place == Indirect || bitPlace(lhs.place)) {
            if (depth == MaxValues - heldValues) { fail(DeepNesting); return; }
            ir[result.ops - 1].kind = bitPlace(lhs.place) ? ReadBitsKeep :
                                      complexType(lhs.type) ? PairReadKeep : ReadKeep;
            scratch->values[depth++] = lhs;
            if (heldValues + depth > result.temps) result.temps = heldValues + depth;
        }
        if (k != '=' && !isAtomic(lhs.type))
            scratch->state[pending] = OperatorState{result.ops - 1, result.calls, 0};
        scratch->operators[pending++] = Operator{k, lhs.place, lhs.type};
    }
    // Initializers and assignments perform the same conversion. An
    // assignment also yields the converted value in its destination slot.
    void writeValue(uint type, uint place, bool keep, uint copies = 1) {
        uint slot = depth - 1;
        if (record(type)) {
            if (nonAtomic(signatureType(type)) != signatureType(typeAt(slot))) { fail(RecordCopy); return; }
            if (isAtomic(type)) {
                if (!unevaluated) result.addressed = 1;
                emit(AtomicStore, atomicRecordMode(objectSize(type)) | (keep ? AtomicNew : 0), slot - 1);
            } else emit(keep ? CopyKeep : CopyRecord, objectSize(type), slot - 1);
        } else {
            convert(slot, type);
            if (complexType(type)) emit(keep ? PairStoreKeep : PairStore, baseType(type), slot - 1);
            else if (bitPlace(place)) emit(keep ? WriteBitsKeep : WriteBits, place, slot - 1);
            else if (copies > 1)
                emit(FillRange, widthShift(type) | (isAtomic(type) ? AtomicQual : 0), slot - 1, copies);
            else if (place == Indirect)
                emit(keep ? WriteKeep : WriteMemory, widthShift(type) | (isAtomic(type) ? AtomicQual : 0), slot - 1);
            else emit(Store, place | (widthShift(type) << 8), slot, uint(keep));
        }
        if (place == Indirect || bitPlace(place)) --depth;
        scratch->values[depth - 1] = Expr{nonAtomic(signatureType(type)), None, 0};
    }
    // A void cast discards a value, but its operand still runs. If the
    // entire operand is pure we can drop it, including its data imports.
    // sizeof already owns the rollback for an unevaluated operand.
    void discard(Operator cast) {
        if (unevaluated) return;
        uint literals = 0, bytes = 0;
        for (uint j = result.ops; j > cast.arg;) {
            Op op = ir[--j];
            if (op.kind == Invoke) {
                if (j + 1 == result.ops) ir[j].kind = InvokeDiscard;
                return;
            }
            if (op.kind == ExitExpr) return;
            if (atomicBuiltin(op.kind) || op.kind == InvokeDiscard || op.kind == CaptureRecord || op.kind == ReadVarArg ||
                op.kind == Update || op.kind == Store || op.kind == PairUpdate || op.kind == VectorStore ||
                op.kind == VectorMemory ||
                op.kind == PairStore || op.kind == PairStoreKeep ||
                op.kind == WriteBits || op.kind == WriteBitsKeep || op.kind == UpdateBits ||
                op.kind == WriteMemory || op.kind == WriteKeep || op.kind == CopyRecord || op.kind == CopyKeep)
                return;
            // Address-of and simple assignment already removed the final
            // load. Earlier volatile reads used to compute the address stay.
            if ((op.kind == ReadBits && (op.arg & FieldVolatile)) ||
                ((op.kind == ReadMemory || op.kind == PairRead) && isVolatile(op.arg)) ||
                (op.kind == Load && isVolatile(op.arg >> 8) && !record(op.arg >> 8))) return;
            if (op.kind == StringAddress && op.arg != FunctionNameTarget) { ++literals; bytes += op.pc; }
        }
        result.ops = cast.arg;
        result.addressed = cast.base;
        result.literals -= literals;
        result.literalBytes -= bytes;
    }
    // Ordinary struct expressions carry an address. Snapshot a volatile
    // value before a comma, conditional or discard loses its qualifiers.
    // Arguments always need a private copy across later argument effects.
    void captureRecord(REF uint &used, bool argument = false) {
        uint slot = depth - 1, t = typeAt(slot);
        if (!record(t) || (!argument && !isVolatile(t))) return;
        if (unevaluated) {
            if (isAtomic(t)) scratch->values[slot] = Expr{nonAtomic(signatureType(t)), None, 0};
            return;
        }
        uint bytes = objectSize(t);
        if (isAtomic(t)) {
            // A whole record read is a single acquire. Save its value
            // immediately, before a later argument can change the object.
            emit(AtomicLoad, atomicRecordMode(bytes), slot);
            scratch->values[slot] = Expr{nonAtomic(signatureType(t)), None, 0};
        } else emit(CaptureRecord, bytes, slot);
        callStorage(used, bytes, t);
        result.addressed = 1;
    }
    // The two arms need not supply the same dimensions. In an array of
    // pointers to arrays each declarator may complete the other one.
    // Rebuild only the rows that occur in neither source declaration.
    MC_NOINLINE void compositeRows(REF uint &a, REF uint &b) {
        uint path[MaxDimensions + 1];
        if (!pointerContext().completeRows(a, b, path) || path[0] < 2) return;
        uint child = path[path[0]];
        for (uint j = path[0] - 1; j; --j) {
            Row parent = rowInfo(path[j]);
            uint element = (parent.type & TypeMask) | (child & ~TypeMask);
            if (element == parent.type) child = path[j];
            else if (parent.extent == DeferredBound || dynamicSize(objectSize(element)))
                child = runtimeRow(element, parent.extent, parent.bytes);
            else child = localRow(element, parent.extent);
            if (result.diag.error) return;
        }
        a = (a & TypeMask) | (child & ~TypeMask);
        b = (b & TypeMask) | (child & ~TypeMask);
    }

    MC_NOINLINE void reduce(bool keep, REF uint &used) {
        Operator op = scratch->operators[--pending];
        if (op.kind == ',' || op.kind == ':' || op.kind == VoidCast) captureRecord(used);
        if (op.kind == '=' && record(op.base)) captureRecord(used, keep && isAtomic(op.base));
        if (op.kind == ',') {
            // The right operand undergoes lvalue conversion and array
            // decay. Even a literal zero here is no longer a null constant.
            uint slot = depth - 1;
            scratch->values[slot] = Expr{signatureType(typeAt(slot)) & ~ZeroFlag, None, 0};
        } else if (op.kind == ':') {
            uint slot = depth - 1;
            uint a = op.base, b = typeAt(slot);
            if (pointer(a) && pointer(b)) {
                if (baseType(a) == RowType && baseType(b) == RowType) compositeRows(a, b);
                else pointerContext().complete(a, b);
            }
            uint type = conditionalType(a, b, records->gnu);
            if (type == None) { fail(BadType); return; }
            // Only the second arm reveals the common width. Patch the
            // reserved first-arm conversion before the jump to the join.
            if (floating(type)) {
                if (realConversion(a, type)) ir[op.arg - 1] = Op{castOp(a, type), realTypes(a, type), slot, 0};
                convert(slot, type);
            } else if (pointer(type) && records->gnu) {
                // Nonzero integer arms use the same sign extension as an
                // explicit conversion to an arm64 absolute pointer.
                if (!pointer(a) && !wideType(a) && !nullLiteral(a))
                    ir[op.arg - 1] = Op{Extend, uint(unsignedInteger(a)), slot, 0};
                if (!pointer(b) && !wideType(b) && !nullLiteral(b)) emit(Extend, unsignedInteger(b), slot);
            } else if (wideType(type) && !pointer(type)) {
                if (!wideType(a)) ir[op.arg - 1] = Op{Extend, uint(unsignedInteger(a)), slot, 0};
                if (!wideType(b)) emit(Extend, unsignedInteger(b), slot);
            }
            scratch->values[slot] = Expr{type, None, 0};
            patch(op.arg);
        } else if (op.kind == And || op.kind == Or) {
            if (!scalar(typeAt(depth - 1))) return;
            truth(depth - 1, typeAt(depth - 1));
            scratch->values[depth - 1] = Expr{IntType, None, 0};
            patch(op.arg);
        } else if (op.kind == VoidCast) {
            discard(op);
            scratch->values[depth - 1] = Expr{VoidType, None, 0};
        } else if (op.kind == ScalarCast) {
            uint slot = depth - 1;
            uint from = typeAt(slot), type = op.arg;
            if (shortVector(type) || shortVector(from)) {
                // A cast between two equal-width vectors reinterprets bits.
                if (!shortVector(type) || !shortVector(from) || objectSize(type) != objectSize(from)) {
                    fail(BadType);
                    return;
                }
            } else if (pointer(type)) {
                if (!pointer(from)) {
                    if (!scalar(from) || floating(from)) { fail(BadType); return; }
                    // Integer-to-pointer casts preserve the signedness of the
                    // source. Only an integer constant zero cast to void *
                    // also has null-pointer-constant semantics in ?: and ==.
                    if (type == Pointer && !nullLiteral(from) && !result.diag.error) {
                        uint end = i;
                        i = op.base;
                        integerConstant(false, end);
                        if (!result.diag.error) from |= ZeroFlag;
                        i = end;
                        result.diag = Diagnostic{};
                    }
                    if (!wideType(from)) emit(Extend, unsignedInteger(from), slot);
                }
                type = pointerCast(type, from, records->gnu);
                if (type == None) { fail(BadType); return; }
            } else if (!pointer(from) || !wideType(type) || floating(type) || nullType(type)) {
                convert(slot, type);
                if (!pointerOrNull(from) && !floating(type)) type |= from & ZeroFlag;
            }
            scratch->values[slot] = Expr{type, None, 0};
        } else if (op.kind == SizeOf) {
            // Retain the original extent before pointer decay. A VLA
            // operand is evaluated, including its index side effects.
            Expr v = scratch->values[--depth];
            if (bitPlace(v.place)) { fail(BitFieldAddress); return; }
            if (isVoid(v.type) || v.place == FunctionDesignator) { fail(BadType); return; }
            if (v.arraySize == None) { fail(IncompleteObject); return; }
            if (op.base == None) --unevaluated;
            else --tentativeSizes;
            if (dynamicSize(v.arraySize)) push(ArrayBytes, v.arraySize & ~DynamicSize, SizeType);
            else {
                if (op.base != None) {
                    // A statement expression can contribute several source
                    // rows and string literals before its type is known.
                    if (trace) while (result.rows && trace[result.rows].pc > op.arg) --result.rows;
                    if (result.literals) for (uint j = op.arg; j < result.ops; ++j) {
                        if (ir[j].kind == StringAddress && ir[j].arg != FunctionNameTarget) {
                            --result.literals;
                            result.literalBytes -= ir[j].pc;
                        }
                    }
                    result.arrayBytes = op.base & 0xfffffu;
                    result.addressed = (op.base >> 30) & 1;
                    result.stackAlignment = ((op.base >> 20) & 1023) << 4;
                    OperatorState saved = scratch->state[pending];
                    used = saved.offset;
                    result.calls = saved.calls;
                    result.rowSizes = saved.rowSizes;
                }
                result.ops = op.arg;
                push(Literal, v.arraySize ? v.arraySize : objectSize(v.type), SizeType);
            }
        } else if (precedence(op.kind) == 11) unary(op.kind);
        else {
            uint arithmetic = compound(op.kind);
            // A pointer can convert to _Bool on assignment, but no
            // compound assignment accepts a pointer on the right.
            if (arithmetic && pointer(typeAt(depth - 1))) { fail(BadPointer); return; }
            if (arithmetic && isAtomic(op.base)) {
                uint k = arithmetic == '+' ? AtomicAdd : arithmetic == '-' ? AtomicSub :
                         arithmetic == '&' ? AtomicAnd : arithmetic == '|' ? AtomicOr :
                         arithmetic == '^' ? AtomicXor : 0;
                if (!k) { fail(BadType); return; }
                atomicUpdate(k, op.base, true);
                return;
            }
            // A compound read and write form one evaluation with respect
            // to a call on the right. Keep the address and its side effects
            // in place. Move just the read to the join after the last call.
            if (arithmetic && scratch->state[pending].calls != result.calls) {
                uint at = scratch->state[pending].offset;
                Op read = ir[at];
                ir[at].kind = NoOp;
                emit(read.kind, read.arg, read.slot, read.pc);
            }
            if (op.kind != '=') binary(arithmetic ? arithmetic : op.kind);
            if ((arithmetic || op.kind == '=') && !result.diag.error) writeValue(op.base, op.arg, keep);
        }
    }

    uint stringLiteral() {
        uint first = i, width = stringWidth(ts[first]);
        uint bytes = width * stringExtent(ts, i);
        push(StringAddress, first, Pointer + stringType(ts[first], records->plainChar), None, bytes);
        if (result.diag.error) return 0;
        // The expression's array size omits storage padding. The IR
        // includes the extra space so reachability can recompute offsets.
        ir[result.ops - 1].pc += width - 1;
        if (!unevaluated) {
            ++result.literals;
            result.literalBytes += bytes + width - 1;
        }
        return bytes;
    }
    void globalVariable(uint id, uint scopedBytes = 0) {
        if (id == None) { fail(UnknownName); return; }
        if (fs[id].storage == Routine) {
            push(GlobalAddress, id, functionAddressType(records, fs, id), FunctionDesignator);
            return;
        }
        Symbol s = fs[id];
        s.extent = visibleExtent(s);
        uint bytes = scopedBytes ? scopedBytes : s.extent == None ? None : s.extent ? storageBytes(s) : 0;
        uint address = s.attrs.flags & ThreadStorage ? ThreadAddress : GlobalAddress;
        push(address, id, s.extent ? s.type + Pointer : Pointer, None, bytes);
        if (!s.extent && !result.diag.error) loadObject(depth - 1, s.type);
    }
    // Only a named, nonvolatile vector with private storage can live in
    // a SIMD register. The low bits give the natural load/store scale.
    uint vectorHome(uint type) const {
        return shortVector(type) && !isVolatile(type) ? VectorHome | (objectSize(type) == 16 ? 4 : 3) : 0;
    }
    void variable(uint var) {
        Local v = scratch->locals[var];
        if (v.symbol != None) globalVariable(v.symbol, v.arraySize);
        else if (dynamicSize(v.arraySize)) push(Load, var | (v.type << 8), v.type, None, v.arraySize);
        else if (complexType(v.type) || (v.arrayOffset != None && !v.arraySize && !record(v.type))) {
            if (v.arrayOffset != None) push(ArrayAddress, v.arrayOffset, Pointer);
            else push(Load, var | (v.type << 8), Pointer);
            if (!result.diag.error) loadObject(depth - 1, v.type);
        } else if (v.arrayOffset != None) {
            push(ArrayAddress, v.arrayOffset, v.type, record(v.type) ? Indirect : None, v.arraySize);
            if (!result.diag.error && shortVector(v.type)) ir[result.ops - 1].pc = vectorHome(v.type);
        } else if (isAtomic(v.type) && !record(v.type)) {
            push(LocalAddress, var, v.type + Pointer);
            if (!result.diag.error) indirect(depth - 1);
        }
        // A by-value struct parameter's slot contains its private address.
        else push(Load, var | (v.type << 8), v.type, record(v.type) ? Indirect : var);
        if (!result.diag.error) scratch->values[depth - 1].registered = v.registered;
    }

    // Calls in a single expression can have overlapping lifetimes. Keep
    // their result buffers and argument copies separate until the next one.
    void callStorage(REF uint &used, uint bytes, uint type) {
        if (result.diag.error) return;
        if (record(type)) {
            uint alignment = recordTag(records, tagIndex(type)).alignment;
            if (alignment > 8) {
                if (alignment > result.stackAlignment) result.stackAlignment = alignment;
                used = alignTo(used, alignment);
            }
        }
        ir[result.ops - 1].pc = used;
        used += alignTo(bytes, 8);
        if (used > MaxCallBytes) fail(CallLimit);
    }

    MC_NOINLINE void invokeOverflow(uint k, uint at) {
        if (depth != at + 3) { fail(Arity); return; }
        uint a = typeAt(at), b = typeAt(at + 1), ptr = typeAt(at + 2);
        if (!objectPointer(ptr)) { fail(BadOverflow); return; }
        uint out = pointee(ptr);
        if (pointer(out) || baseType(out) <= BoolType || baseType(out) > ULongLongType ||
            isConst(out) || isAtomic(out) || (out >> TagShift)) { fail(BadOverflow); return; }
        if (k >= SAddOverflow) {
            uint index = k - SAddOverflow;
            a = b = IntType + index % 6;
            if (baseType(out) != a) { fail(BadOverflow); return; }
            k = AddOverflow + index / 6;
            convert(at, a);
            convert(at + 1, b);
        } else if (pointer(a) || pointer(b) || !baseType(a) || !baseType(b) ||
                   baseType(a) > ULongLongType || baseType(b) > ULongLongType) {
            fail(BadOverflow);
            return;
        }
        // The generic operation interprets each input independently.
        // Applying the usual binary promotions would lose negative values.
        if (!unevaluated) result.addressed = 1;
        depth = at;
        push(k, baseType(a) | (baseType(b) << 8) | (baseType(out) << 16), BoolType);
    }
    MC_NOINLINE void invokeAtomic(uint k, uint at, REF uint &used) {
        bool gnu = gnuAtomic(k), after = gnu && k >= GnuAddFetch;
        bool byte = k == AtomicTestSet || k == AtomicClear;
        if (gnu) k = after ? AtomicAdd + (k - GnuAddFetch) : AtomicLoad + (k - GnuLoad);
        uint args = (k == AtomicFence || k == AtomicLockFree) ? 1 :
                    (k == AtomicLoad || byte) ? 2 : k == AtomicCAS ? 5 + uint(gnu) : 3;
        if (depth - at != args) { fail(Arity); return; }
        uint t = VoidType, stride = 0;
        if (k != AtomicFence) {
            uint ptr = typeAt(at);
            if (!objectPointer(ptr)) { fail(BadType); return; }
            uint dest = pointee(ptr);
            if (byte) t = UCharType;
            else if (gnu) {
                t = signatureType(dest);
                if (isAtomic(t) || (!pointer(t) && (!baseType(t) || baseType(t) > ULongLongType))) {
                    fail(BadType);
                    return;
                }
            } else {
                if (!isAtomic(dest)) { fail(BadType); return; }
                t = nonAtomic(signatureType(dest));
            }
            if (k == AtomicLockFree) {
                depth = at;
                push(Literal, 1, BoolType);
                return;
            }
            if (k != AtomicLoad && isConst(dest)) { fail(BadLvalue); return; }
            if (k == AtomicCAS) {
                if (signatureType(typeAt(at + 1)) != t + Pointer) { fail(BadType); return; }
                // Evaluate the weak flag once. A strong implementation is
                // valid for both forms and retries a lost reservation.
                if (gnu && !scalar(typeAt(at + 3))) return;
            }
            if (k >= AtomicAdd && k <= AtomicNand) {
                if (booleanType(t) || record(t)) { fail(BadType); return; }
                if (pointer(t) && !gnu) stride = atomicStride(k, t, at + 1);
                else convert(at + 1, pointer(t) ? SizeType : t);
            } else if (k != AtomicLoad && !byte) convert(at + (k == AtomicCAS ? 2 : 1), t);
        }
        // Order arguments are ordinary evaluated expressions. The backend
        // implements the strongest ordering even for dynamic order values.
        for (uint j = depth - (k == AtomicCAS ? 2 : 1); j < depth; ++j) {
            uint order = typeAt(j);
            if (pointer(order) || !baseType(order) || baseType(order) > ULongLongType) { fail(BadType); return; }
        }
        if (!unevaluated) result.addressed = 1;
        depth = at;
        uint resultType = k == AtomicStore || k == AtomicClear ? VoidType :
                          k == AtomicCAS || k == AtomicTestSet ? BoolType : t;
        // Only the memory representation goes into the instruction. Retain
        // the full pointer or enum type in the expression for later uses.
        uint mode = record(t) ? atomicRecordMode(objectSize(t)) : pointer(t) ? ULongType : baseType(t);
        push(k, mode | (after ? AtomicNew : 0), resultType);
        if (record(resultType) && !unevaluated) callStorage(used, objectSize(resultType), resultType);
        else if (!result.diag.error) ir[result.ops - 1].pc = stride;
    }
    MC_NOINLINE void invoke(Operator open, REF uint &used) {
        if (open.arg & BuiltinCall) {
            uint k = open.arg & ~BuiltinCall;
            if (k & VectorCall) { invokeVector(k, open.base, used); return; }
            if (k == Expect) {
                // Evaluate both arguments and preserve the first as a
                // Darwin long. The hint does not change branch layout.
                if (depth != open.base + 2) { fail(Arity); return; }
                convert(open.base, LongType);
                convert(open.base + 1, LongType);
                scratch->values[open.base] = Expr{LongType, None, 0};
                depth = open.base + 1;
            } else if (k == Unordered) {
                if (depth != open.base + 2) { fail(Arity); return; }
                uint a = typeAt(open.base), b = typeAt(open.base + 1);
                if (!unorderedPair(a, b)) { fail(BadType); return; }
                // Each argument is already evaluated. Test its original
                // representation without quieting a signaling NaN.
                if (floating(a)) emit(RealNaN, baseType(a), open.base);
                else emit(Literal, 0, open.base);
                if (floating(b)) {
                    emit(RealNaN, baseType(b), open.base + 1);
                    emit('|', IntType, open.base);
                }
                scratch->values[open.base] = Expr{IntType, None, 0};
                depth = open.base + 1;
            } else if (k == MakeComplex) {
                if (depth != open.base + 2) { fail(Arity); return; }
                uint type = signatureType(typeAt(open.base));
                if (!floating(type) || halfPrecision(type) || complexType(type) ||
                    type != signatureType(typeAt(open.base + 1))) { fail(BadType); return; }
                depth = open.base;
                push(PairMake, type, type | 1);
            } else if (overflowBuiltin(k)) invokeOverflow(k, open.base);
            else invokeAtomic(k, open.base, used);
            return;
        }
        DEV const Symbol &f = callTarget(records, fs, open.arg);
        uint count = depth - open.base;
        if (count < f.arity || (f.paramList == FixedList && count != f.arity)) { fail(Arity); return; }
        // Only fixed parameters need entries in the function signature.
        // Both an ellipsis and a non-prototype call apply default promotions.
        for (uint a = 0; a < f.arity; ++a) convert(open.base + a, f.types[a]);
        for (uint slot = open.base + f.arity; slot < depth; ++slot)
            if (floating(typeAt(slot)) && baseType(typeAt(slot)) == FloatType) {
                convert(slot, DoubleType);
                scratch->values[slot].type = DoubleType;
            }
        // The calling conventions then diverge. Only an actual ellipsis
        // forces its unnamed arguments to the Darwin variadic stack area.
        for (uint slot = open.base + f.arity; slot < depth; ++slot) {
            uint t = typeAt(slot);
            if (isVoid(t)) { fail(BadType); return; }
            if (!pointer(t) && !record(t)) t = promotedType(t);
            emit(f.paramList == UnspecifiedList ? PassPromoted : PassVarArg, t, slot);
        }
        // An indirect call consumes the saved pointer below its arguments.
        depth = open.base - uint((open.arg & IndirectCall) != 0);
        push(Invoke, open.arg, f.type);
        if (!unevaluated) {
            ++result.calls;
            if (f.stride) callStorage(used, f.stride, f.type);
            else if (trace && !result.diag.error) ir[result.ops - 1].pc = scratch->state[pending].offset;
        }
    }

    void startList() {
        ++i;
        if (!require('(')) return;
        if (records->version >= C23 && namedArgs != None && take(')')) {
            push(FirstVarArg, 0, records->plainChar + Pointer);
            return;
        }
        uint parens = 1;
        while (take('(')) ++parens;
        if (namedArgs == None || !namedArgs || kind() != Ident || findLocal(ts[i]) != namedArgs - 1) {
            fail(BadVaStart);
            return;
        }
        ++i;
        while (parens--) if (!require(')')) return;
        push(FirstVarArg, 0, records->plainChar + Pointer);
    }
    void nextArgument(Operator open) {
        if (depth != open.base + 1) { fail(BadVaArg); return; }
        Expr list = scratch->values[open.base];
        if (signatureType(list.type) != records->plainChar + Pointer || isConst(list.type) || list.place == None) {
            fail(BadVaArg);
            return;
        }
        // Consume the address of the list exactly once, even for *p++.
        unary(AddressOf);
        emit(ReadVarArg, open.arg, open.base);
        scratch->values[open.base] = Expr{signatureType(open.arg), None, 0};
    }

    // A compound literal is a postfix lvalue. Its open operator records
    // the outer expression depth and the root of this initializer. Pause
    // between items instead of recursively invoking the expression parser.
    MC_NOINLINE bool compoundElement(REF uint &level) {
        Operator open = scratch->operators[pending - 1];
        Expr lhs = {};
        if (nextLocalItem(level, lhs, open.arg, open.base)) {
            if (!result.diag.error) scratch->values[open.base] = lhs;
            return true;
        }
        if (result.diag.error) return false;
        --pending;
        finishLocalInit(open.arg);
        depth = open.base;
        InitFrame object = scratch->aggregates[open.arg];
        uint bytes = object.extent * objectSize(object.type);
        push(ArrayAddress, object.offset, object.extent ? object.type + Pointer : Pointer, None, bytes);
        if (!object.extent && !result.diag.error) loadObject(open.base, object.type);
        return false;
    }

    // Keep the selected expression's IR and lvalue intact. Type-check
    // the controller and every other arm in an unevaluated context, just
    // above the saved result if it was produced by an earlier arm.
    MC_NOINLINE bool genericStep() {
        Operator op = scratch->operators[pending - 1];
        if (op.kind == Generic || op.kind == GenericSkip) {
            if (depth != op.base + 1) { fail(BadGeneric); return false; }
            --unevaluated;
            result.ops = op.arg;
            uint control = typeAt(--depth);
            if (op.kind == Generic) {
                if (kind() != ',') { fail(BadGeneric); return false; }
                Selection choice = {};
                Diagnostic d = selectGeneric(pointerContext(), ts, i + 1, control, scratch->generic.types, choice, genericBindings());
                if (d.error) { result.diag = d; return false; }
                op = Operator{GenericArm, choice.first, depth};
                scratch->operators[pending - 1] = op;
            } else {
                --pending;
                op = scratch->operators[pending - 1];
            }
        }
        if (take(')')) {
            if (depth != op.base + 1) fail(BadGeneric);
            --pending;
            return false;
        }
        if (!take(',')) { fail(BadGeneric); return false; }
        if (op.kind == GenericArm) {
            // selectGeneric already validated the type names and delimiters.
            if (!take(Default) && !startsType(i)) { fail(BadGeneric); return false; }
            while (kind() != ':') {
                if (kind() == End) { fail(BadGeneric); return false; }
                ++i;
            }
            ++i;
        }
        if (i != op.arg) {
            ++unevaluated;
            defer(GenericSkip, result.ops);
        }
        return true;
    }

    uint measuredRow(uint type, uint n, bool prototype) {
        uint stride = objectSize(type);
        if (!stride) { fail(IncompleteRecord); return type; }
        if (!dynamicSize(n) && !dynamicSize(stride)) return localRow(type, n);
        uint slot = prototype ? MaxLocals : dynamicSize(n) ? n & ~DynamicSize : rowSlot();
        if (!prototype) emit(MeasureArray, stride, slot, n);
        return runtimeRow(type, dynamicSize(n) ? DeferredBound : n, DynamicSize | slot);
    }

    // Preserve an abstract declarator and its bounds below the pending
    // subscript. A nested cast can then use the same expression loop.
    // Once the last count is known, form strides just as for a local.
    enum : uint { CastBound = 1u << 8 };
    MC_NOINLINE bool castDimensions(uint start, bool resume) {
        if (resume) {
            uint t = typeAt(depth - 1);
            if (pointerOrNull(t) || floating(t) || record(t) || isVoid(t)) { fail(BadArray); return false; }
            convert(--depth, SizeType);
            uint slot = rowSlot();
            emit(MeasureArray, 0, slot, depth);
            defer(0, DynamicSize | slot);
            ++i;
        }
        while (take('[')) {
            if (pending - start == MaxDimensions) { fail(RowLimit); return false; }
            uint n = integerConstant(true, None, false, true).low;
            if (result.diag.error) return false;
            if (n == DeferredBound) {
                defer(Subscript, CastBound | start);
                return true;
            }
            if (n > MaxRecordBytes) { fail(RowLimit); return false; }
            defer(0, n);
        }
        if (result.diag.error) return false;
        Operator target = scratch->operators[start];
        uint rows = ts[target.base].value;
        while (pending > start + 1 && !result.diag.error)
            rows = measuredRow(rows, scratch->operators[--pending].arg, false);
        pending = start;
        uint type = (target.arg & TypeMask) | (rows & ~TypeMask);
        i = ts[target.base - 1].numberType;
        if (!require(')')) return false;
        if (kind() == '{') { fail(VariableInit); return false; }
        if (target.kind == SizeOf) {
            // The pointer has a fixed size. The enclosing sizeof rolls
            // back the computations made while checking its bounds.
            push(Literal, 0, type);
            return false;
        }
        defer(ScalarCast, castTarget(type));
        return true;
    }

    // sizeof(T[n][m]) shares the surrounding expression stack. A
    // nonzero Subscript argument counts dimensions in a type name.
    // The value below each bound is the product computed so far.
    MC_NOINLINE bool sizeDimensions(REF uint &type, REF uint &extent) {
        uint fixed[MaxDimensions], count = 0;
        do {
            if (count == MaxDimensions) { fail(RowLimit); return false; }
            if (!count && take(']')) {
                extent = None;
                if (kind() == '[') type = innerDimensions(type);
                return false;
            }
            uint n = integerConstant(true, None, false, true).low;
            if (result.diag.error) return false;
            if (n == DeferredBound) {
                uint size = objectSize(type);
                if (!size) { fail(IncompleteRecord); return false; }
                for (uint j = 0; j < count; ++j) {
                    if (fixed[j] > None / size) { fail(ArrayLimit); return false; }
                    size *= fixed[j];
                }
                push(Literal, size, SizeType);
                defer(Subscript, count + 1);
                return true;
            }
            fixed[count++] = n;
        } while (take('['));
        extent = fixed[0];
        while (count > 1 && !result.diag.error) type = localRow(type, fixed[--count]);
        return false;
    }
    MC_NOINLINE bool finishSizeDimension(uint dimensions) {
        uint t = typeAt(depth - 1);
        if (pointerOrNull(t) || floating(t) || record(t) || isVoid(t)) { fail(BadArray); return false; }
        convert(depth - 1, SizeType);
        emit(SizeProduct, 0, depth - 2);
        --depth;
        ++i; // closing bracket
        return remainingSizeDimensions(dimensions);
    }
    MC_NOINLINE bool remainingSizeDimensions(uint dimensions) {
        while (take('[')) {
            if (++dimensions > MaxDimensions) { fail(RowLimit); return false; }
            uint n = integerConstant(true, None, false, true).low;
            if (result.diag.error) return false;
            if (n == DeferredBound) {
                defer(Subscript, dimensions);
                return true;
            }
            push(Literal, n, SizeType);
            if (result.diag.error) return false;
            emit(SizeProduct, 0, depth - 2);
            --depth;
        }
        if (require(')') && kind() == '{') fail(VariableInit);
        return false;
    }

    // Lower a block at its actual evaluation point. The statement loop
    // can then consume its contents without calling the parser recursively.
    // Save small continuation records beside any pending switch cases.
    void suspend(Op state) {
        if (result.ops >= limit) { fail(Capacity); return; }
        ir[--limit] = state;
    }
    Op resumeState() { return ir[limit++]; }
    void moveOperator(uint dst, uint from) {
        Operator op = scratch->operators[from];
        scratch->operators[dst] = op;
        if ((op.kind == SizeOf && op.base != None) || (compound(op.kind) && !isAtomic(op.base)))
            scratch->state[dst] = scratch->state[from];
        else if (trace && op.kind == CallOpen) scratch->state[dst].offset = scratch->state[from].offset;
    }
    MC_NOINLINE void suspendExpression(uint level, uint used) {
        if (heldValues + depth >= MaxValues || heldOps + pending > MaxOps ||
            heldInits + level > MaxFrames) { fail(DeepNesting); return; }
        emit(EnterExpr, depth, heldValues);
        if (depth && !unevaluated) result.addressed = 1;
        suspend(Op{depth, pending, level, callFloor});
        heldValues += depth;
        heldOps += pending;
        heldInits += level;
        // Copy backwards because the source and destination may overlap.
        for (uint j = depth; j; --j) scratch->values[MaxValues - heldValues + j - 1] = scratch->values[j - 1];
        for (uint j = pending; j; --j) moveOperator(MaxOps - heldOps + j - 1, j - 1);
        for (uint j = level; j; --j) scratch->aggregates[MaxFrames - heldInits + j - 1] = scratch->aggregates[j - 1];
        callFloor = used;
        depth = pending = 0;
        paused = true;
        i += 2; // ({
    }
    MC_NOINLINE void resumeExpression(REF uint &level) {
        Op state = resumeState();
        depth = state.kind;
        pending = state.arg;
        level = state.slot;
        callFloor = state.pc;
        for (uint j = 0; j < depth; ++j) scratch->values[j] = scratch->values[MaxValues - heldValues + j];
        for (uint j = 0; j < pending; ++j) moveOperator(j, MaxOps - heldOps + j);
        for (uint j = 0; j < level; ++j) scratch->aggregates[j] = scratch->aggregates[MaxFrames - heldInits + j];
        heldValues -= depth;
        heldOps -= pending;
        heldInits -= level;
        resuming = false;
        push(ExitExpr, depth, yieldedType);
        if (!result.diag.error) {
            ir[result.ops - 1].slot = heldValues;
            ir[result.ops - 1].pc = yieldedType;
        }
    }

    // An aggregate initializer reserves its destination below the expression.
    // A top-level comma ends one initializer or declarator in a list.
    enum : uint { InitExpr, ValueExpr, DiscardExpr, YieldExpr };
    MC_NOINLINE void expression(uint base, uint context, uint level = 0, bool allowBlock = false) {
        uint used = callFloor;
        bool operand = !resuming;
        if (resuming) resumeExpression(level);
        else { depth = base; pending = 0; }
        while (!result.diag.error) {
            // A nested sizeof(typeof(T[n])[m]) has just measured T[n].
            // Resume the enclosing dimensions on this same value stack.
            if (!operand && pending && scratch->operators[pending - 1].kind == TypeOf) {
                --pending;
                operand = remainingSizeDimensions(0);
                continue;
            }
            uint k = kind();
            if (operand) {
                if (k == '(' && ts[i + 1].kind == '{') {
                    if (!records->gnu || !frames || fileTypes) fail(BadStmtExpr);
                    else if (!allowBlock) fail(StmtExprContext);
                    else suspendExpression(level, used);
                    return;
                }
                if (k == Number) {
                    Token t = ts[i++];
                    push(Literal, t.value, t.numberType | (t.value || t.high || floating(t.numberType) ? 0 : ZeroFlag));
                    if (!result.diag.error) ir[result.ops - 1].pc = t.high;
                    if (complexType(t.numberType)) emit(PairLiteral, t.numberType, depth - 1);
                } else if (k == StringToken) {
                    stringLiteral();
                } else if (k == FuncName) {
                    ++i;
                    push(StringAddress, FunctionNameTarget, records->plainChar + ConstQual + Pointer, None, nameBytes);
                } else if (k == OffsetOf || k == AlignOf) {
                    uint bytes = layoutOperand();
                    if (result.diag.error) return;
                    push(Literal, bytes, SizeType);
                } else if (k == VaStart) {
                    startList();
                } else if (k == TypesCompatible) {
                    uint same = 0;
                    Diagnostic d = compatibleTypes(pointerContext(), ts, i, &scratch->indices, same, genericBindings());
                    if (d.error) { result.diag = d; return; }
                    push(Literal, same, same ? IntType : IntType | ZeroFlag);
                } else if (k == ChooseExpr) {
                    ++i;
                    if (!require('(')) return;
                    uint stop = argumentEnd(ts, i);
                    if (stop == None || ts[stop].kind != ',') { fail(BadChoice); return; }
                    ConstValue test = integerConstant(false, stop, false, false, ChooseExpr);
                    if (result.diag.error) { result.diag = issue(ts[stop], BadChoice); return; }
                    Selection choice = {};
                    Diagnostic d = chooseExpression(ts, i + 1, test, choice);
                    if (d.error) { result.diag = d; return; }
                    defer(ChooseArm, choice.first);
                    if (result.diag.error) return;
                    operand = genericStep();
                    continue;
                } else if (k == Generic) {
                    ++i;
                    if (!require('(')) return;
                    ++unevaluated;
                    defer(Generic, result.ops);
                    continue;
                } else if (k == NeonBuiltin) {
                    openVector();
                    continue;
                } else if (libraryBuiltin(k)) {
                    uint id = ts[i++].high;
                    if (!id) { fail(BadCall); return; }
                    if (!require('(')) return;
                    defer(CallOpen, id - 1);
                    continue;
                } else if (atomicBuiltin(k) || gnuAtomic(k) || overflowBuiltin(k) || pairedBuiltin(k) || k == Expect) {
                    ++i;
                    if (!require('(')) return;
                    defer(CallOpen, BuiltinCall | k);
                    continue;
                } else if (unaryBuiltin(k)) {
                    ++i;
                    if (!require('(')) return;
                    if (k == ConstantP) {
                        ++unevaluated;
                        defer(k, result.ops);
                    } else defer(k, byteSwap(k) ? byteSwapType(k) : IntType);
                    continue;
                } else if (k == VaArg) {
                    ++i;
                    if (!require('(')) return;
                    uint extent = 0;
                    uint t = startsType(i) ? localType(i, extent) : None;
                    if (t == None || extent || !objectSize(t) ||
                        (!pointer(t) && (baseType(t) < IntType || baseType(t) == FloatType)) || !take(',')) {
                        fail(BadVaArg);
                        return;
                    }
                    defer(VaArg, t);
                    continue;
                } else if (k == SizeOf || (k == '(' && startsType(i + 1))) {
                    if (k == SizeOf) {
                        ++i;
                        if (kind() != '(' || !startsType(i + 1)) {
                            beginSize(used);
                            continue;
                        }
                    }
                    ++i;
                    uint extent = 0, t;
                    bool measuring = false;
                    for (;;) {
                        uint at = i;
                        t = localType(i, extent);
                        if (t == None || (k == SizeOf && isVoid(t))) { fail(BadType); return; }
                        if (k != SizeOf || !queries || !dynamicSize(objectSize(t))) break;
                        at = skipQualifiers(ts, at);
                        if (!typeQuery(ts[at].kind)) break;
                        // Evaluate the variable operand here, after any
                        // branches or calls preceding this sizeof. Its
                        // first pass determined only the shape.
                        i = at + 2;
                        if (!startsType(i)) {
                            defer('(', TypeOf);
                            measuring = true;
                            break;
                        }
                        defer(TypeOf, 0);
                        if (result.diag.error) return;
                    }
                    if (measuring) continue;
                    if (dynamicSize(objectSize(t))) {
                        if (k != SizeOf) { fail(kind() == ')' && ts[i + 1].kind == '{' ? VariableInit : BadType); return; }
                        push(ArrayBytes, objectSize(t) & ~DynamicSize, SizeType);
                        operand = remainingSizeDimensions(0);
                        continue;
                    }
                    Token last = ts[i - 1];
                    if (last.high && (last.kind == ']' || last.kind == ')') && baseType(t) == RowType) {
                        if (k == SizeOf) beginSize(used);
                        if (pending == MaxOps - heldOps) { fail(DeepNesting); return; }
                        i = last.high;
                        uint start = pending++;
                        scratch->operators[start] = Operator{k, t, i};
                        operand = castDimensions(start, false);
                        continue;
                    }
                    if (take('[')) {
                        if (flexibleRecord(records, t)) { fail(BadFlexible); return; }
                        if (isVoid(t) || maxPointer(t)) { fail(BadArray); return; }
                        if (extent) t = localRow(t, extent);
                        if (k == SizeOf) {
                            if (sizeDimensions(t, extent)) continue;
                        } else {
                            extent = take(']') ? None : integerConstant(true).low;
                            if (kind() == '[') t = innerDimensions(t);
                        }
                    }
                    if (!require(')')) return;
                    if (take('{')) {
                        if (isVoid(t)) { fail(BadType); return; }
                        if (k == SizeOf) beginSize(used);
                        if (result.diag.error) return;
                        beginLocalInit(level, t, extent, true);
                        if (result.diag.error) return;
                        defer(CompoundOpen, level++);
                        if (result.diag.error) return;
                        operand = compoundElement(level);
                        continue;
                    }
                    if (k == '(') {
                        if ((record(t) && !shortVector(t)) || extent) { fail(BadType); return; }
                        if (isVoid(t)) defer(VoidCast, result.ops);
                        else defer(ScalarCast, castTarget(t));
                        continue;
                    }
                    uint size = objectSize(t);
                    if (!size) { fail(IncompleteRecord); return; }
                    if (extent == None) { fail(IncompleteObject); return; }
                    if (extent && extent > None / size) { fail(ArrayLimit); return; }
                    push(Literal, size * (extent ? extent : 1), SizeType);
                } else if (k == Ident) {
                    uint var = findLocal(ts[i]);
                    if (visibleBinding(i, var)) {
                        if (ts[i].alias) { fail(AliasAsValue); return; }
                        ConstValue v = enumLiteral(records, ts, ts[i]);
                        push(Literal, v.low, v.armType());
                        if (!result.diag.error && wideType(v.type)) ir[result.ops - 1].pc = v.high;
                    } else if (var == None && ts[i + 1].kind == '(') {
                        uint fn = lookup(ts[i]);
                        if (fn == None) { fail(BadCall); return; }
                        if (fs[fn].storage == Routine) {
                            defer(CallOpen, fn);
                            i += 2;
                            continue;
                        }
                        globalVariable(fn);
                    } else if (var == None) globalVariable(lookup(ts[i]));
                    else variable(var);
                    ++i;
                } else if (k == Inc || k == Dec) {
                    defer(k == Inc ? PreInc : PreDec, 0);
                    ++i;
                    continue;
                } else if (k == And && records->gnu) {
                    if (ts[i + 1].kind != Ident) { ++i; fail(ExpectedName); return; }
                    if (fileTypes) { fail(BadTypeOf); return; }
                    useLabel(i, None);
                    push(LabelAddress, i, VoidType + Pointer);
                    i += 2;
                } else if (k == '(' || k == '-' || k == '+' || k == '!' || k == '~' || k == '*' || k == '&' ||
                           k == RealPart || k == ImagPart) {
                    uint op = k == '-' ? Neg : k == '+' ? Positive : k == '*' ? Dereference :
                              k == '&' ? AddressOf : k;
                    defer(op, 0);
                    ++i;
                    continue;
                } else if (k != ')' || !pending || scratch->operators[pending - 1].kind != CallOpen
                           || ts[i - 1].kind != '(') {
                    fail(ExpectedExpr);
                    return;
                }
                operand = false;
                if (k != ')') continue;
            }
            if (k == '.' || k == Arrow) { member(k); continue; }
            if (k == '(') {
                uint t = typeAt(depth - 1);
                if (!functionPointer(t)) { fail(BadCall); return; }
                defer(CallOpen, IndirectCall | callIndex(t));
                operand = true;
                ++i;
                continue;
            }
            if (k == '[') {
                defer(Subscript, 0);
                operand = true;
                ++i;
                continue;
            }
            if (k == Inc || k == Dec) {
                update(k);
                ++i;
                continue;
            }
            uint prec = precedence(k);
            if (prec == 11) { fail(ExpectedExpr); return; }
            while (pending && !result.diag.error &&
                   reduceBefore(scratch->operators[pending - 1].kind, k, prec)) {
                reduce(pending > 1 || context != DiscardExpr, used);
            }
            if (result.diag.error) return;
            if (assignmentOperator(k)) {
                beginAssignment(k);
                operand = true;
                ++i;
            } else if (k == '?') {
                uint test = typeAt(--depth);
                if (!scalar(test)) return;
                if (floating(test)) { truth(depth, test); test = IntType; }
                defer('?', emit(wideType(test) ? JumpZero64 : JumpZero, 0, depth));
                operand = true;
                ++i;
            } else if (k == ':') {
                if (!pending || scratch->operators[pending - 1].kind != '?') { fail(UnexpectedColon); return; }
                Operator test = scratch->operators[pending - 1];
                if (depth != test.base + 1) { fail(ExpectedExpr); return; }
                captureRecord(used);
                uint first = typeAt(--depth);
                if (first && !record(first) && !pointer(first)) emit(NoOp);
                uint done = emit(Jump);
                patch(test.arg);
                scratch->operators[pending - 1] = Operator{':', done, first};
                operand = true;
                ++i;
            } else if (prec) {
                uint arg = 0;
                if (k == And || k == Or) {
                    --depth;
                    if (!scalar(typeAt(depth))) return;
                    truth(depth, typeAt(depth));
                    // On the short-circuit edge the tested boolean is
                    // itself the result. Preserve it during branch fusion.
                    arg = emit(k == And ? JumpZero : JumpNonzero, 0, depth, 1);
                }
                defer(k, arg);
                operand = true;
                ++i;
            } else if (pending && scratch->operators[pending - 1].kind == CompoundOpen) {
                uint start = scratch->operators[pending - 1].base;
                if ((k != ',' && k != '}') || depth != start + 2) { fail(ArrayInit); return; }
                Expr lhs = scratch->values[start];
                writeValue(lhs.type, lhs.place, false, lhs.copies);
                if (result.diag.error) return;
                operand = compoundElement(level);
            } else if (pending && scratch->operators[pending - 1].kind >= Generic &&
                       scratch->operators[pending - 1].kind <= GenericSkip) {
                operand = genericStep();
            } else if (k == ',' && pending && unaryBuiltin(scratch->operators[pending - 1].kind)) {
                fail(Arity);
                return;
            } else if (k == ',' && (pending ? scratch->operators[pending - 1].kind != CallOpen : context != InitExpr)) {
                if (pending && scratch->operators[pending - 1].kind == Subscript &&
                    scratch->operators[pending - 1].arg) { fail(BadArray); return; }
                // A group, subscript or middle arm of ?: admits a full
                // expression. Reuse the left slot without undoing its IR.
                captureRecord(used);
                --depth;
                // At statement level the entire result is discarded.
                // Subsequent stores can omit the result copy too.
                if (pending || context != DiscardExpr) defer(',', 0);
                operand = true;
                ++i;
            } else if (pending && scratch->operators[pending - 1].kind == '?') {
                fail(ExpectedColon);
                return;
            } else if (pending && (k == ')' || k == ',' || k == ']')) {
                Operator open = scratch->operators[pending - 1];
                if (open.kind == CallOpen && depth > open.base) {
                    // Intrinsics consume operands in place. Only a volatile
                    // vector requires an independent argument snapshot.
                    bool neon = (open.arg & (BuiltinCall | VectorCall)) == (BuiltinCall | VectorCall);
                    captureRecord(used, !neon);
                }
                if (k == ',') {
                    if (open.kind != CallOpen) { fail(ExpectedParen); return; }
                    operand = true;
                } else {
                    --pending;
                    if ((k == ']') != (open.kind == Subscript)) { fail(ExpectedParen); return; }
                    if (open.kind == Subscript) {
                        if (depth != open.base + 1) { fail(ExpectedExpr); return; }
                        if (open.arg & CastBound) { operand = castDimensions(open.arg & ~CastBound, true); continue; }
                        if (open.arg) { operand = finishSizeDimension(open.arg); continue; }
                        uint slot = depth - 2;
                        Expr base = scratch->values[slot];
                        bool vector = shortVector(base.type);
                        if (vector) {
                            uint lane = qualify(vectorLane(records, base.type), qualifiers(base.type));
                            scratch->values[slot] = Expr{lane + Pointer, None, 0};
                        }
                        binary('+');
                        if (!result.diag.error) indirect(depth - 1);
                        if (!result.diag.error && vector) {
                            // A lane can be assigned through a vector lvalue
                            // but cannot be addressed independently of it.
                            if (base.place == None) scratch->values[slot].place = None;
                            scratch->values[slot].registered = 2;
                        }
                    } else if (open.kind == '(' && open.arg == TypeOf) {
                        if (depth != open.base + 1) { fail(BadTypeOf); return; }
                        uint bytes = scratch->values[--depth].arraySize;
                        if (!dynamicSize(bytes)) { fail(BadTypeOf); return; }
                        push(ArrayBytes, bytes & ~DynamicSize, SizeType);
                        ++i;
                        operand = remainingSizeDimensions(0);
                        continue;
                    } else if (open.kind == CallOpen) invoke(open, used);
                    else if (open.kind == VaArg) nextArgument(open);
                    else if (open.kind == ConstantP) {
                        // The regular parser checked the operand without
                        // committing side effects. Reuse the constant grammar
                        // for the answer, and discard all provisional IR.
                        --unevaluated;
                        --depth;
                        bool literal = result.ops == open.arg + 1 && ir[open.arg].kind == Literal;
                        result.ops = open.arg;
                        bool known = literal;
                        if (!literal) {
                            uint end = i;
                            i = open.base;
                            ConstValue answer = integerConstant(false, end + 1, false, false, ConstantP);
                            known = !result.diag.error && answer.truth();
                            result.diag = Diagnostic{};
                            i = end;
                        }
                        push(Literal, uint(known), known ? IntType : IntType | ZeroFlag);
                    } else if (unaryBuiltin(open.kind)) {
                        uint operandType = typeAt(open.base);
                        if (bitQuery(open.kind)) convert(open.base, queryType(open.kind));
                        else if (byteSwap(open.kind)) convert(open.base, open.arg);
                        else if (!floating(operandType) || complexType(operandType)) { fail(BadType); return; }
                        if (bitQuery(open.kind)) emit(BitQuery, open.kind, open.base);
                        else emit(open.kind, baseType(operandType), open.base);
                        scratch->values[open.base] = Expr{open.arg, None, 0};
                    }
                }
                ++i;
            } else {
                if (pending) fail(ExpectedParen);
                else if (depth != base + 1) fail(ExpectedExpr);
                else if (context == YieldExpr && k == ';' && ts[i + 1].kind == '}') {
                    // A statement expression produces a value. Snapshot a
                    // record before a later subexpression can mutate it.
                    captureRecord(used, true);
                    DEV Frame &group = scratch->frames[frames - 1];
                    group.selector = genericControl(typeAt(base));
                    group.caseEnd = used;
                } else if (context == DiscardExpr || context == YieldExpr ||
                           (record(typeAt(base)) && isAtomic(typeAt(base)))) {
                    captureRecord(used);
                    if (result.ops && ir[result.ops - 1].kind == Update)
                        ir[result.ops - 1].arg |= DiscardUpdate;
                }
                return;
            }
        }
    }

    // Keep the live records in two sorted runs separated by free slots.
    // A backwards designator moves the suffix once. Successive adjacent
    // elements then consume the gap without shifting the same records.
    uint initLeft, initRight, initEnd;

    void beforeGap() { initials[initLeft++] = initials[initRight++]; }
    void afterGap() { initials[--initRight] = initials[--initLeft]; }
    bool roomInGap() {
        if (initLeft < initRight) return true;
        // A block static shares its storage with bindings for identifiers
        // in later expressions. Extend only into tokens already consumed.
        if (!blockInitializer || i <= initEnd) { fail(Capacity); return false; }
        uint suffix = initEnd - initRight;
        for (uint j = 0; j < suffix; ++j) initials[i - 1 - j] = initials[initEnd - 1 - j];
        initRight = i - suffix;
        initEnd = i;
        return true;
    }

    // Remove superseded entries before creating relocations, including
    // all the fields of a replaced aggregate. Leave the gap at this item.
    void replaceStatic(uint base, InitFrame item, uint bytes) {
        uint end = item.offset + bytes;
        while (initRight < initEnd && initials[initRight].offset < item.offset) beforeGap();
        while (initLeft > base && initials[initLeft - 1].offset >= item.offset) afterGap();
        if (initLeft > base) {
            Initial prev = initials[initLeft - 1];
            if (prev.copies > 1 && prev.offset + prev.width * prev.copies > item.offset) afterGap();
        }
        while (initRight < initEnd && initials[initRight].offset < end) {
            Initial prior = initials[initRight++];
            if (prior.copies > 1) {
                // A new designation cuts a scalar range into at most two
                // fragments. Their pointers still share the same literal.
                uint limit = prior.offset + prior.width * prior.copies;
                if (prior.offset < item.offset) {
                    Initial left = prior;
                    left.copies = (item.offset - prior.offset) / prior.width;
                    initials[initLeft++] = left;
                    if (limit > end && prior.target != None && (prior.target & LiteralFlag)) splitLiterals = true;
                }
                if (limit > end) {
                    if (!roomInGap()) return;
                    prior.offset = end;
                    prior.copies = (limit - end) / prior.width;
                    initials[--initRight] = prior;
                }
                continue;
            }
            // Patching a single character preserves the string. Distinct
            // bit-fields can share an address without replacing each other.
            if ((!prior.width && !item.extent && stringInit(item.type, ts[prior.value])) ||
                (item.bits && (prior.offset != item.offset || prior.width != (BitPlace | item.bits))))
                initials[initLeft++] = prior;
        }
    }
    uint mapIndex(uint root, uint offset) const {
        DEV const InitFrame &frame = scratch->aggregates[root];
        return frame.mapBase + (offset - frame.offset);
    }
    void markBytes(uint root, uint offset, uint bytes, bool filled) {
        uint start = mapIndex(root, offset);
        for (uint j = start; j < start + bytes; ++j) {
            uint mask = 1u << (j & 31);
            if (filled) scratch->initialized[j >> 5] |= mask;
            else scratch->initialized[j >> 5] &= ~mask;
        }
    }
    bool initializedByte(uint root, uint offset) const {
        uint j = mapIndex(root, offset);
        return scratch->initialized[j >> 5] & (1u << (j & 31));
    }

    bool hasDesignator() const {
        uint nesting = 1;
        for (uint at = i; nesting && ts[at].kind != End && (nesting > 1 || ts[at].kind != ';'); ++at) {
            uint k = ts[at].kind;
            if ((k == '[' || k == '.') && (ts[at - 1].kind == '{' || ts[at - 1].kind == ',')) return true;
            if (k == '{') ++nesting;
            if (k == '}') --nesting;
        }
        return false;
    }
    // A new designator can revisit a union after its implicit frame
    // was popped. Track the field ID and the byte offset so distinct
    // array elements and nested unions at offset zero stay independent.
    bool changedUnion(uint first, uint offset, Record tag, uint member) {
        for (uint j = first; j < unionCount; ++j) {
            UnionChoice old = scratch->unions[j];
            if (old.offset != offset || old.member - tag.first >= tag.count) continue;
            scratch->unions[j].member = member;
            return old.member != member;
        }
        if (unionCount == MaxUnionChoices) { fail(UnionLimit); return false; }
        scratch->unions[unionCount++] = UnionChoice{offset, member};
        return false;
    }

    bool emptyInitializer() const {
        return kind() == '{' && records->version >= C23 && ts[i + 1].kind == '}';
    }

    // A list can initialize a nested record one scalar at a time, or
    // supply a whole record expression. Preserve the latter for calls,
    // compound literals and conditional expressions.
    MC_NOINLINE bool scalarInitializer() const {
        uint at = i;
        while (ts[at].kind == '(' && !startsType(at + 1)) ++at;
        uint k = ts[at].kind;
        if (k == '(') {
            uint pos = at + 1, extent = 0;
            uint type = localType(pos, extent);
            if (type == None || extent || record(type) || ts[pos].kind != ')') return false;
        } else if (k == Ident) {
            if (!enumConstant(at) && !objectBinding(ts[at])) return false;
        } else if (k != Number && k != SizeOf && k != AlignOf && k != OffsetOf && k != StringToken &&
                   k != '+' && k != '-' && k != '~' && k != '!' && k != '&') return false;
        uint depth = 0;
        for (uint j = i; ; ++j) {
            uint token = ts[j].kind;
            if (token == '?' || token == End || token == ';' || token == '{') return false;
            if (token == ',' || token == '}') return !depth;
            if (token == '(') ++depth;
            if (token == ')' && depth) --depth;
        }
    }

    // The closest explicit brace owns each designation. Intermediate
    // fields and array indices push implicit frames so a following
    // positional item can continue from the selected subobject.
    MC_NOINLINE bool nextItem(REF uint &level, REF InitFrame &item, uint storage = None, uint root = 0) {
        while (level > root && !result.diag.error) {
            if (scratch->aggregates[level - 1].count && kind() != '}' && !take(',')) {
                fail(ArrayInit);
                return false;
            }
            bool designated = kind() == '.' || kind() == '[';
            while (scratch->aggregates[level - 1].implicit) {
                InitFrame nested = scratch->aggregates[level - 1];
                uint total = nested.extent ? nested.extent : recordTag(records, tagIndex(nested.type)).count;
                if (!nested.extent && recordTag(records, tagIndex(nested.type)).isUnion) total = 1;
                if (!designated && kind() != '}' && nested.count < total) break;
                --level;
            }
            if (take('}')) {
                DEV const InitFrame &frame = scratch->aggregates[level - 1];
                if (!frame.count && (records->version < C23 || frame.extent == None)) {
                    fail(ArrayInit);
                    return false;
                }
                --level;
                continue;
            }
            for (;;) {
                DEV InitFrame &frame = scratch->aggregates[level - 1];
                uint n = frame.count;
                bool anonymous = false;
                item = InitFrame{frame.type, 0, frame.offset, 0, 0, 0};
                item.bits = frame.bits;
                item.copies = frame.copies;
                if (frame.extent) {
                    // A single string in optional braces initializes the
                    // whole character array, including its inferred bound.
                    if (!n && stringInit(frame.type, ts[i])) {
                        frame.count = frame.maximum = item.extent = frame.extent;
                        break;
                    }
                    if (designated) {
                        if (!take('[')) { fail(BadDesignator); return false; }
                        n = integerConstant(true, None, true).low;
                        if (result.diag.error) return false;
                        if (ts[i - 1].kind == Ellipsis) {
                            uint last = integerConstant(true, None, true).low;
                            if (result.diag.error) return false;
                            if (ts[i - 1].kind != ']' || last < n || last >= frame.extent ||
                                indirectValue(frame.type) || row(frame.type)) { fail(BadRange); return false; }
                            item.copies = last - n + 1;
                        }
                    }
                    if (n >= frame.extent) { fail(designated ? BadDesignator : ArrayInit); return false; }
                    uint stride = objectSize(frame.type);
                    if (!stride) { fail(IncompleteRecord); return false; }
                    if (frame.extent == None && n + item.copies > MaxArrayBytes / stride) {
                        fail(ArrayLimit);
                        return false;
                    }
                    item.offset += n * stride;
                    if (row(item.type)) unpackRow(item.type, item.extent);
                } else if (record(frame.type)) {
                    Record tag = recordTag(records, tagIndex(frame.type));
                    if (tag.isUnion && !designated && n) { fail(ArrayInit); return false; }
                    if (designated) {
                        if (!take('.') || kind() != Ident) { fail(BadDesignator); return false; }
                        uint id = fieldIndex(records, src, ts, frame.type, ts[i]);
                        if (id == None) { fail(UnknownField); return false; }
                        // Descend through the real anonymous subobjects one
                        // at a time, retaining the designator until its leaf.
                        while (id < tag.first) id = recordField(records, id).outer;
                        n = id - tag.first;
                        if (recordField(records, id).name == None) --i;
                        else ++i;
                    }
                    if (n >= tag.count) { fail(ArrayInit); return false; }
                    if (tag.isUnion && scratch->aggregates[root].filled == None &&
                        changedUnion(scratch->aggregates[root].firstUnion, frame.offset, tag, tag.first + n)) {
                        // Selecting another alternative replaces the entire
                        // previous member, including any pointer relocation.
                        if (storage != None) replaceStatic(storage, frame, tag.bytes);
                        else markBytes(root, frame.offset, tag.bytes, false);
                    }
                    if (result.diag.error) return false;
                    Field field = recordField(records, tag.first + n);
                    if (field.extent == None) { fail(BadFlexible); return false; }
                    anonymous = field.name == None && !shortVector(frame.type);
                    item.type = field.type;
                    item.extent = field.extent;
                    item.offset += field.offset;
                    item.bits = field.bits;
                } else if (designated || n) { fail(designated ? BadDesignator : ArrayInit); return false; }
                frame.count = n + (frame.extent ? item.copies : 1);
                if (frame.count > frame.maximum) frame.maximum = frame.count;
                if (designated ? (kind() != '.' && kind() != '[') : (!anonymous || kind() == '{')) break;
                if (!item.extent && !record(item.type)) { fail(BadDesignator); return false; }
                if (level == MaxFrames - heldInits) { fail(DeepNesting); return false; }
                item.implicit = 1;
                scratch->aggregates[level++] = item;
            }
            if (designated && !take('=')) { fail(BadDesignator); return false; }
            uint bytes = item.bits ? fieldBytes(item.bits) :
                         objectSize(item.type) * (item.extent ? item.extent : 1);
            if (storage != None) replaceStatic(storage, item, bytes * item.copies);
            else if (scratch->aggregates[root].filled == None && (item.extent || indirectValue(item.type)))
                markBytes(root, item.offset, bytes, false);
            if (item.extent && stringInit(item.type, ts[i])) return true;
            // A scalar override can replace one bit-field or one element
            // of a string. Write an explicit zero through its normal path.
            if (!item.extent && !indirectValue(item.type) && emptyInitializer()) return true;
            if (take('{')) {
                if (level == MaxFrames - heldInits) { fail(DeepNesting); return false; }
                scratch->aggregates[level++] = item;
                continue;
            }
            // The caller fills omitted subobjects with zero.
            if ((item.extent || record(item.type)) && !designated && scratch->aggregates[level - 1].count == 1 &&
                kind() == Number && !numberBits(ts[i]) && ts[i + 1].kind == '}') { ++i; continue; }
            if (item.extent || (record(item.type) && scalarInitializer())) {
                if (level == MaxFrames - heldInits) { fail(DeepNesting); return false; }
                item.implicit = 1;
                scratch->aggregates[level++] = item;
                continue;
            }
            return true;
        }
        return false;
    }

    // Reserve the entire object before evaluating any elements. Each
    // compound literal in an initializer can allocate another object with
    // the same block lifetime. Inferred arrays need a cursor-only pass.
    MC_NOINLINE void beginLocalInit(uint root, uint type, uint bound, bool list) {
        if (root == MaxFrames - heldInits) { fail(DeepNesting); return; }
        uint stride = objectSize(type);
        if (!stride) { fail(IncompleteRecord); return; }
        if (bound == None) {
            if (!list && !stringInit(type, ts[i])) { fail(ArrayInit); return; }
            uint start = i;
            bound = listExtent(type, None, None, root);
            if (result.diag.error) return;
            i = start;
        }
        alignLocal(type);
        uint offset = unevaluated ? 0 : result.arrayBytes;
        if ((bound ? bound : 1) > (MaxArrayBytes - offset) / stride) { fail(ArrayLimit); return; }
        uint bytes = (bound ? bound : 1) * stride;
        if (!unevaluated) result.arrayBytes += alignTo(bytes, 8);
        DEV InitFrame &frame = scratch->aggregates[root];
        frame = InitFrame{type, bound, offset, 0, 0, 0};
        frame.filled = offset;
        frame.firstUnion = unionCount;
        // The map is a stack of active sparse objects, independent of
        // their stack frame offsets. A nested literal gets a fresh slice.
        if (list && !unevaluated && hasDesignator()) {
            if (bytes > MaxSparseBytes - sparseBytes) { fail(SparseLimit); return; }
            frame.filled = None;
            frame.mapBase = sparseBytes;
            sparseBytes += bytes;
            markBytes(root, offset, bytes, false);
        }
    }

    void aggregateDeclaration(uint var, uint type, uint bound, REF LocalInit &init, uint alignment) {
        bool array = bound != 0;
        alignLocal(type, alignment);
        uint offset = result.arrayBytes, stride = objectSize(type);
        if (!stride) { fail(IncompleteRecord); return; }
        DEV Local &v = scratch->locals[var];
        v.type = array ? type + Pointer : type;
        v.arrayOffset = offset;
        v.arraySize = bound == None ? None : bound * stride;
        if (!take('=')) {
            if (bound == None) { fail(BadArray); return; }
            if ((array ? bound : 1) > (MaxArrayBytes - offset) / stride) { fail(ArrayLimit); return; }
            result.arrayBytes += alignTo((array ? bound : 1) * stride, 8);
            return;
        }
        bool exact = constantAggregate(ts[i - 1]);
        bool list = take('{');
        beginLocalInit(0, type, bound, list);
        init = LocalInit{var, stride, uint(list), exact};
    }

    // Clear only the gaps so an explicit volatile initializer never gets
    // a second store. Structs may have gaps smaller than a whole element.
    void clearGap(uint type, uint start, uint end) {
        if (end > start) emit(ZeroArray, start, record(type) || row(type) ? 0 : widthShift(type), end - start);
    }

    void initializeLiteral(Expr lhs, uint low, uint high) {
        push(Literal, low, lhs.type);
        if (result.diag.error) return;
        ir[result.ops - 1].pc = pointer(lhs.type) ? 0 : high;
        writeValue(lhs.type, lhs.place, false, lhs.copies);
        --depth;
    }
    void initializeZero(Expr lhs) {
        i += 2;
        initializeLiteral(lhs, 0, 0);
    }

    // A plain and a u8 literal can initialize any character array.
    // When signedness changes, even one non-ASCII code unit loses value.
    bool exactString(uint type) const {
        for (uint at = i; ts[at].kind == StringToken; ++at) {
            Token t = ts[at];
            if (stringWidth(t) != 1 || unsignedInteger(type) == unsignedInteger(stringType(t, records->plainChar)))
                continue;
            uint pos = stringStartByte(src, t.pos);
            for (uint n = 0; n < t.value; ++n) {
                uint unit = 0;
                if (!readLiteral(src, pos, ts[at + 1].pos, t.numberType, unit) || unit > 127) return false;
            }
        }
        return true;
    }
    MC_NOINLINE ConstValue constantItem(InitFrame item) {
        uint start = i, stop = initializerEnd(ts, i);
        if (stop == None || record(item.type)) { fail(BadConstexpr); return ConstValue{}; }
        Token mark = ts[i - 1];
        ConstValue v = {mark.value, mark.high, mark.numberType, 0, 0, 0};
        if (v.type) i = stop;
        else {
            v = integerConstant(false, stop, false, false, ConstexprSpec);
            if (result.diag.error) return ConstValue{};
        }
        uint width = fieldWidth(item.bits);
        if (!exactInitializer(v, item.type) || (width && width < 64 &&
            ((v.bits() + (unsignedInteger(item.type) ? 0 : U64(1) << (width - 1))) >> width))) {
            i = start;
            fail(BadConstexpr);
        }
        return v;
    }

    // The expression stack below base belongs to the surrounding call,
    // assignment or initializer. Only the top two slots hold this item.
    MC_NOINLINE bool nextLocalItem(REF uint &level, REF Expr &lhs, uint index = 0, uint base = 0,
                                   bool exact = false) {
        DEV InitFrame &root = scratch->aggregates[index];
        InitFrame item = root;
        bool list = level != index, sparse = root.filled == None;
        while (!list || nextItem(level, item, None, index)) {
            depth = base;
            uint offset = item.offset;
            if (!sparse) clearGap(root.type, root.filled, offset);
            if (item.bits) {
                // Preserve previously initialized neighbors and start
                // new bytes at zero, even in a sparse designated list.
                uint bytes = fieldBytes(item.bits), mask = 0;
                for (uint j = 0; j < bytes; ++j)
                    if (sparse ? initializedByte(index, offset + j) : offset + j < root.filled) mask |= 1u << j;
                if (sparse) markBytes(index, offset, bytes, true);
                else root.filled = offset + bytes;
                if (!unevaluated) result.addressed = 1;
                push(ArrayAddress, offset, item.type + Pointer);
                uint place = bitLocation(item.bits, item.type) | FieldInitial | (mask << 16);
                lhs = Expr{bitValueType(item.bits, item.type), place, 0};
            } else if (!item.extent) {
                uint size = objectSize(item.type) * item.copies;
                if (sparse) markBytes(index, offset, size, true);
                else root.filled = offset + size;
                push(ArrayAddress, offset, Pointer);
                if (!list && !result.diag.error) ir[result.ops - 1].pc = vectorHome(item.type);
                lhs = Expr{item.type, Indirect, 0};
                lhs.copies = item.copies;
            } else {
                if (!stringInit(item.type, ts[i])) { fail(ArrayInit); return false; }
                if (exact && !exactString(item.type)) { fail(BadConstexpr); return false; }
                uint width = stringWidth(ts[i]), capacity = item.extent * width;
                uint bytes = stringLiteral();
                if (bytes == capacity + width) bytes = capacity;
                if (bytes > capacity) { fail(ArrayInit); return false; }
                if (sparse) markBytes(index, offset, bytes, true);
                else root.filled = offset + bytes;
                emit(CopyString, offset, base, bytes);
                if (!list || result.diag.error) break;
                continue;
            }
            if (emptyInitializer()) initializeZero(lhs);
            else if (exact) {
                ConstValue v = constantItem(item);
                if (result.diag.error) return false;
                initializeLiteral(lhs, v.low, v.high);
            } else return true;
            if (!list || result.diag.error) return false;
        }
        return false;
    }

    void finishLocalInit(uint index) {
        InitFrame root = scratch->aggregates[index];
        unionCount = root.firstUnion;
        uint end = root.offset + (root.extent ? root.extent : 1) * objectSize(root.type);
        if (root.filled == None) {
            for (uint j = root.offset; j < end;) {
                if (initializedByte(index, j)) { ++j; continue; }
                uint start = j++;
                while (j < end && !initializedByte(index, j)) ++j;
                clearGap(root.type, start, j);
            }
            sparseBytes = root.mapBase;
        } else clearGap(root.type, root.filled, end);
    }
    uint objectId() const {
        return blockInitializer ? initials[i].target : lookup(ts[i]);
    }

    // Resolve a field without emitting IR. Offsets in data relocations are
    // relative to the outermost symbol, even for a nested array element.
    bool staticField(REF Field &object) {
        if (object.extent || !record(object.type) || kind() != Ident) return false;
        uint index = fieldIndex(records, src, ts, object.type, ts[i]);
        if (index == None) { fail(UnknownField); return false; }
        ++i;
        Field field = visibleField(records, object.type, index);
        if (field.bits) { fail(BitFieldAddress); return false; }
        field.type = qualify(field.type, qualifiers(object.type));
        field.offset += object.offset;
        object = field;
        return true;
    }

    bool sizeObject(REF Field &object, bool localScope) {
        if (kind() == StringToken) {
            object.type = stringType(ts[i], records->plainChar);
            object.extent = stringExtent(ts, i);
            return true;
        }
        if (kind() == StaticCompound) {
            uint id = ts[i].high;
            object.type = fs[id].type;
            object.extent = fs[id].extent;
            i = fs[id].end;
            return true;
        }
        bool function = kind() == FuncName;
        uint local = localScope && !function ? findLocal(ts[i]) : None;
        uint id = function ? None : local == None ? objectId() : scratch->locals[local].symbol;
        if (function) {
            object.type = records->plainChar + ConstQual;
            object.extent = nameBytes;
        } else if (enumerator(ts[i]) && (blockInitializer ? !initials[i].width : visibleBinding(i, local))) {
            object.type = enumLiteral(records, ts, ts[i]).type;
        } else if (local != None && (id == None || scratch->locals[local].arraySize)) {
            Local v = scratch->locals[local];
            object.type = v.arraySize ? v.type - Pointer : v.type;
            if (v.arraySize) object.extent = dynamicSize(v.arraySize) || v.arraySize == None
                ? None : v.arraySize / objectSize(object.type);
        } else if (blockInitializer && (id == None || (initials[i].width && initials[i].offset))) {
            object.type = initials[i].value;
            object.extent = initials[i].offset;
            if (!object.type) return false;
        } else {
            if (id == None || !fs[id].storage) return false;
            object.type = fs[id].type;
            object.extent = visibleExtent(fs[id]);
        }
        ++i;
        return true;
    }

    // A subscript under sizeof needs an integer type, but its value is
    // never read. Reduce the arithmetic in a separate stack so e.g.
    // sizeof(nodes[i+1].links) can appear inside another array bound.
    MC_NOINLINE bool sizeIndex(bool localScope) {
        ConstantExpression e = {&scratch->indices};
        e.records = records;
        if (!e.add(SizeOf, 0) || !e.add('(', 0)) return false;
        while (kind() != ']') {
            Token t = ts[i];
            if (t.kind == Ident || t.kind == EnumUse) {
                bool namedConstant = enumConstant(i);
                Field object = {i, 0, 0, 0};
                if (!sizeObject(object, localScope) || object.extent || record(object.type) ||
                    pointer(object.type) || isVoid(object.type)) return false;
                if (kind() == Inc || kind() == Dec) {
                    if (namedConstant || isConst(object.type)) return false;
                    ++i;
                }
                if (!e.push(namedConstant ? enumLiteral(records, ts, t) : constantValue(0, object.type, 1))) return false;
            } else {
                if (t.kind == End || t.kind == SizeOf || t.kind == Subscript ||
                    !e.add(t.kind, numberBits(t), t.numberType)) return false;
                ++i;
            }
        }
        if (!e.add(')', 0) || e.pending != 1 || e.count != 1) return false;
        ++i;
        return !floating(e.stack->values[0].type);
    }

    bool sizeDeref(REF Field &object) const {
        if (object.extent) object.extent = 0;
        else if (objectPointer(object.type)) object.type = pointee(object.type);
        else return false;
        if (row(object.type)) unpackRow(object.type, object.extent);
        return true;
    }

    bool sizeConstant(REF uint &value, bool localScope, REF bool &dimensions) {
        // A parenthesized expression may itself have a postfix subscript
        // or member. Only the parentheses around a type finish sizeof.
        bool paren = kind() == '(' && startsType(i + 1);
        if (paren) ++i;
        uint derefs = 0, groups = 0;
        while (take('*')) ++derefs;
        while (!paren && take('(')) {
            ++groups;
            while (take('*')) {}
        }
        // The prefix records the number of dereferences in each group.
        // Walk it backwards when closing e.g. sizeof *(*p)[0].
        uint prefix = i;
        if (paren && !derefs && !groups && startsType(i)) {
            uint extent = 0;
            uint type = localType(i, extent);
            if (type == None || isVoid(type) || dynamicSize(objectSize(type))) return false;
            value = objectSize(type) * (extent ? extent : 1);
            if (!value) return false;
            if (take('[')) {
                if (flexibleRecord(records, type)) { fail(BadFlexible); return false; }
                dimensions = true;
                return true;
            }
        } else if (kind() == Number) {
            value = objectSize(ts[i++].numberType);
        } else if (kind() == Ident || kind() == EnumUse || kind() == StaticCompound || kind() == StringToken ||
                   (kind() == FuncName && nameBytes)) {
            Field object = {i, 0, 0, 0};
            if (!sizeObject(object, localScope)) return false;
            // Array-count macros commonly use sizeof((a)[0]) or sizeof *a.
            while (groups || kind() == '.' || kind() == Arrow || kind() == '[') {
                if (groups && take(')')) {
                    while (ts[--prefix].kind == '*') if (!sizeDeref(object)) return false;
                    --groups;
                    continue;
                }
                if (take('[')) {
                    if (!sizeIndex(localScope)) return false;
                    if (object.extent) object.extent = 0;
                    else if (shortVector(object.type)) object.type = vectorLane(records, object.type);
                    else if (objectPointer(object.type)) object.type = pointee(object.type);
                    else return false;
                    if (row(object.type)) unpackRow(object.type, object.extent);
                } else {
                    if (take(Arrow)) {
                        // The operand of -> undergoes array decay even
                        // under sizeof, including an extern T objects[].
                        if (object.extent) object.extent = 0;
                        else if (objectPointer(object.type)) object.type = pointee(object.type);
                        else return false;
                    } else if (!take('.')) return false;
                    if (!staticField(object)) return false;
                }
            }
            while (derefs) {
                if (!sizeDeref(object)) return false;
                --derefs;
            }
            if (object.extent == None || object.extent == DeferredBound || dynamicSize(objectSize(object.type)))
                return false;
            value = objectSize(object.type) * (object.extent ? object.extent : 1);
            if (!value) return false;
        } else return false;
        return !groups && !derefs && (!paren || take(')'));
    }

    // Bounds, case labels and static initializers use the same integer grammar.
    // The caller leaves the terminating delimiter for the enclosing parser.
    bool constantToken(REF ConstantExpression &expression, uint k, bool localScope) {
        Token t = ts[i];
        if (localScope && k == '(' && ts[i + 1].kind == '{')
            return constantBlock(expression, ts, i, scratch->generic);
        if ((k == Ident || k == EnumUse) && enumConstant(i)) {
            ++i;
            return expression.push(enumLiteral(records, ts, t));
        }
        if (k == Ident) {
            uint id = constantObject(i, localScope);
            if (id) {
                ConstValue v = objectLiteral(records, ts, id);
                if (v.type) ++i;
                else if (!constantMember(records, src, ts, id, i, v)) return false;
                return expression.push(v);
            }
        }
        if (k == OffsetOf || k == AlignOf) {
            uint bytes = layoutOperand();
            return !result.diag.error && expression.push(constantValue(bytes, SizeType));
        }
        if (k == StringToken && expression.controlling()) {
            do { ++i; } while (kind() == StringToken);
            return expression.push(ConstValue{0, None, stringType(t, records->plainChar) + Pointer, 0, 0, 0});
        }
        if (k == '&' && expression.need && expression.controlling() && ts[i + 1].kind == Ident) {
            ++i;
            uint local = localScope ? findLocal(ts[i]) : None;
            if (enumConstant(i) || (local != None && scratch->locals[local].registered)) return false;
            Field object = {i, 0, 0, 0};
            if (!sizeObject(object, localScope) || object.extent || maxPointer(object.type)) return false;
            return expression.push(ConstValue{0, 0, object.type + Pointer, 1, 0, 0});
        }
        if ((k == Ident || k == FuncName) && expression.unevaluated()) {
            uint id = k == Ident && (!localScope || findLocal(t) == None) ? objectId() : None;
            if (id != None && !fs[id].storage) {
                ++i;
                return expression.push(ConstValue{0, id, functionAddressType(records, fs, id), 0, 0, 0});
            }
            Field object = {i, 0, 0, 0};
            if (!sizeObject(object, localScope) || (object.extent && maxPointer(object.type))) return false;
            uint type = object.type + (object.extent ? Pointer : 0);
            return expression.push(ConstValue{0, 0, type, 1, 0, 0});
        }
        if (k == ConstantP && skipRuntimeProbe(ts, i))
            return expression.push(constantValue(0, IntType));
        if (k == TypesCompatible) {
            uint same = 0;
            Diagnostic d = compatibleTypes(pointerContext(), ts, i, &scratch->indices, same, genericBindings());
            if (d.error) { result.diag = d; return false; }
            return expression.push(constantValue(same, IntType));
        }
        if (k == Generic || k == ChooseExpr || groupedBuiltin(k)) {
            if (ts[++i].kind != '(') return false;
        } else if (k == SizeOf) {
            uint start = i++;
            uint size = 0;
            if (blockInitializer && initials[start].width) {
                i = initials[start].offset;
                return expression.push(constantValue(initials[start].value, SizeType));
            }
            bool dimensions = false;
            if (sizeConstant(size, localScope, dimensions))
                return dimensions ? expression.beginSize(size) : expression.push(constantValue(size, SizeType));
            // A compound constant operand needs the usual expression
            // stack to determine its type, including both arms of ?:.
            if (result.diag.error || (ts[start + 1].kind != '(' && ts[start + 1].kind != '*')) return false;
            i = start;
        } else if (k == '(' && startsType(i + 1)) {
            ++i;
            uint extent = 0;
            uint cast = localType(i, extent);
            if (cast == None || record(cast) || row(cast) || extent || kind() != ')') return false;
            k = CastFlag | castTarget(cast);
        }
        if (!expression.add(k, numberBits(t), t.numberType)) return false;
        if (k != ConstantEnd) ++i;
        if (k == ',' && expression.selecting()) {
            Diagnostic d = selectConstant(expression, ts, i, scratch->generic);
            if (d.error) { result.diag = d; return false; }
        }
        return true;
    }

    // A cast has a known end token. Otherwise stop at the outer ] or
    // case colon, accounting for subscripts in sizeof and nested ?: pairs.
    MC_NOINLINE ConstValue integerConstant(bool bound, uint stop = None, bool index = false,
                                          bool automatic = false, uint purpose = 0) {
        ConstantExpression expression = {&scratch->constants};
        expression.records = records;
        expression.gnu = records->gnu;
        expression.symbols = fs;
        expression.rows = scratch->rows;
        expression.rowCount = localRows;
        expression.checkRange = bound || stop != None;
        expression.addresses = purpose == ConstexprSpec;
        uint start = i, questions = 0;
        for (;;) {
            if (!resumeConstant(expression, i, scratch->generic)) { fail(BadGeneric); return ConstValue{}; }
            uint token = kind();
            if (token == ']' && expression.dimensions) {
                if (!expression.finishSize(ts[i + 1].kind)) { fail(BadArray); return ConstValue{}; }
                i += 2;
                continue;
            }
            if (stop != None) {
                if (i >= stop) token = ConstantEnd;
            } else if (bound) {
                if (token == ']' || (index && records->gnu && token == Ellipsis)) token = ConstantEnd;
            } else {
                if (token == Ellipsis && records->gnu && !questions) token = ConstantEnd;
                if (token == '?') ++questions;
                if (token == ':') {
                    if (questions) --questions;
                    else token = ConstantEnd;
                }
                if (token == End || token == '}' || token == ';' || token == '{' ||
                    token == Break || token == Continue || token == Return || controlStatement(token) ||
                    token == Case || token == Default) { fail(MissingCaseColon); return ConstValue{}; }
            }
            if (!constantToken(expression, token, true)) {
                // Only an automatic array may retry as a runtime expression.
                // A completed but invalid constant (zero, overflow, etc.)
                // still gets its ordinary diagnostic.
                if (automatic && token != ConstantEnd && !expression.full && !result.diag.error) {
                    i = start;
                    return ConstValue{DeferredBound, 0, 0, 0, 0, 0};
                }
                fail(expression.full ? DeepNesting : stop != None ? BadType : index ? BadDesignator :
                     bound ? BadArray : BadCaseValue);
                return ConstValue{};
            }
            if (token == ConstantEnd) break;
        }
        ConstValue value = scratch->constants.values[0];
        if (stop != None) {
            if (i != stop || (purpose && purpose != ConstexprSpec && (pointerOrNull(value.type) || floating(value.type)))) {
                i = start;
                fail(BadType);
            } else if ((purpose == StaticAssert && !value.truth()) || (!purpose && value.bits() != 0)) {
                i = start;
                fail(purpose == StaticAssert ? AssertionFailed : BadType);
            }
        } else if (index && (value.high || value.low >= MaxStaticBytes)) { i = start; fail(BadDesignator); }
        else if (bound && !index && !validBound(value)) { i = start; fail(BadArray); }
        else ++i;
        return value;
    }

    // The expression parser is iterative and may itself encounter a cast
    // or sizeof using a nested query. Bind the innermost operands first,
    // with no live expression stack, before parsing the enclosing clause.
    // Only the owner of this header or body writes these specifier tokens.
    MC_NOINLINE void bindQuery(uint start, uint close, bool declaration) {
        i = start + 2;
        uint type = None, extent = 0;
        Body before = result;
        if (startsType(i)) {
            type = localType(i, extent);
            if (type == None) { fail(BadTypeOf); return; }
            if (extent) type = localRow(type, extent);
            if (kind() == '[') {
                if (isVoid(type) || functionType(type) || maxPointer(type)) { fail(BadTypeOf); return; }
                bool incomplete = ts[i + 1].kind == ']';
                if (incomplete) i += 2;
                uint outer = 0;
                type = declaredRows(type, outer, false, true);
                if (result.diag.error) return;
                if (incomplete) type = localRow(type, None);
                if (fileTypes && result.rowSizes != before.rowSizes) { fail(BadTypeOf); return; }
                if (!declaration) result = before;
            }
        } else {
            uint saved = unevaluated;
            if (!result.dynamicArrays && !result.rowSizes && !records->abstractRows) ++unevaluated;
            expression(0, ValueExpr);
            if (result.diag.error) return;
            Expr v = scratch->values[0];
            if (bitPlace(v.place)) { fail(BitFieldAddress); return; }
            type = v.type & ~ZeroFlag;
            if (v.place == FunctionDesignator) type = pointee(type);
            else if (v.arraySize) {
                if (!objectPointer(type)) { fail(BadTypeOf); return; }
                uint element = pointee(type), bytes = objectSize(element);
                if (!bytes) { fail(BadTypeOf); return; }
                type = dynamicSize(v.arraySize) ? runtimeRow(element, DeferredBound, v.arraySize) :
                       localRow(element, v.arraySize == None ? None : v.arraySize / bytes);
            } else if (v.place == None) type = genericControl(type);
            if (result.diag.error) return;
            unevaluated = saved;
            // A variably modified operand at a declaration is evaluated
            // once. For a fixed type discard even call and literal storage.
            if (!variableType(type) || !declaration) result = before;
        }
        if (i != close || result.diag.error) { fail(BadTypeOf); return; }
        if (ts[start].kind == TypeOfUnqual) type = genericControl(type);
        if (fileTypes && baseType(type) == FunctionSymbol) {
            if (!fileTypes->fits(records->callbackCount + 1, PageCallbacks)) { fail(CallbackLimit); return; }
            uint id = fileTypes->callbackCount++;
            // The query describes a prototype. Never copy a definition's
            // code range, linkage or parameter bindings to a new symbol.
            DEV const Symbol &fn = fs[type >> SymbolShift];
            Symbol signature = {};
            signature.arity = fn.arity;
            signature.paramList = fn.paramList;
            signature.type = fn.type;
            signature.stride = fn.stride;
            for (uint j = 0; j < fn.arity; ++j) signature.types[j] = fn.types[j];
            callbackSignature(fileTypes, id) = signature;
            type = callbackType(id) - (functionType(type) ? Pointer : 0u);
        }
        // A parenthesized pointer name following a query has no known
        // base in the earlier declarator pass. Bind its grouping now.
        uint group = close + 1;
        if (ts[group].kind == '(' && !ts[group].numberType && ts[group + 1].kind == '*') {
            uint name = group + 1, bound = 0;
            uint nested = pointers(records, ts, name, type, bound);
            if (nested != None && ts[name].kind == Ident && ts[name + 1].kind == ')' &&
                ts[name + 2].kind != '(' && ts[name + 2].kind != '[') {
                queries[group].value = name;
                queries[group].high = signatureType(type);
                queries[group].numberType = nested;
                queries[name + 1].numberType = name + 2;
            }
        }
        extent = 0;
        if (fileTypes && row(type)) unpackRow(type, extent);
        queries[start].numberType = type;
        queries[start].value = extent;
        queries[start].high = close + 1;
    }

    enum : uint { QueryValue, QueryDeclarator, QueryInitializer, QueryHeader };
    MC_NOINLINE void resolveQueries(uint start, uint mode = QueryValue, uint spec = None) {
        uint saved = i, open = None, braces = 0;
        Delimiters nesting;
        bool init = false;
        for (uint at = start; !result.diag.error; ++at) {
            uint k = ts[at].kind;
            // A nested block binds its own local names and queries.
            if (k == '(' && ts[at + 1].kind == '{') {
                uint next = afterStatementBlock(ts, at + 1);
                if (next == None) { i = at; fail(BadStmtExpr); return; }
                at = next - 1;
                continue;
            }
            if (k == End || k == ';' || (k == '}' && !braces)) break;
            if (nesting.empty()) {
                if (k == ',' && mode != QueryValue) break;
                if (k == '=' && mode == QueryDeclarator) break;
                if (k == '=') init = true;
                if (k == '{' && mode == QueryHeader && !init) break;
            }
            if (!nesting.advance(k)) break;
            braces += uint(k == '{') - uint(k == '}');
            if (typeQuery(k)) {
                if (ts[at].high) { at = ts[at].high - 1; continue; }
                if (ts[at + 1].kind != '(') { i = at; fail(BadTypeOf); return; }
                // Unresolved keywords form a temporary stack. The final
                // binding replaces both links, with no per-worker array.
                if (open != None && open == spec && at == skipQualifiers(ts, open + 2)) spec = at;
                queries[at].value = open;
                queries[at].numberType = nesting.groups;
                open = at;
            } else if (k == ')' && open != None && nesting.groups == ts[open].numberType) {
                uint parent = ts[open].value;
                bindQuery(open, at, open == spec);
                if (open == spec) spec = parent;
                open = parent;
            }
        }
        if (open != None) { i = open; fail(BadTypeOf); }
        i = saved;
    }

    void staticAssertion() {
        if (queries) resolveQueries(i);
        if (result.diag.error) return;
        uint stop = 0, start = i;
        uint next = assertionEnd(ts, start, stop);
        if (next == None) { fail(BadAssertion); return; }
        i += 2;
        integerConstant(false, stop, false, false, StaticAssert);
        if (result.diag.error == BadType) result.diag = issue(ts[start], BadAssertion);
        i = next;
    }

    // Incomplete static arrays need a bound before other functions can
    // use sizeof. Walk the same subobject cursor as the initializer pass.
    // After [2].x, a positional value may still belong to element two.
    MC_NOINLINE uint listExtent(uint type, uint bound, uint end, uint root) {
        if (root >= MaxFrames - heldInits) { fail(DeepNesting); return 0; }
        if (stringInit(type, ts[i])) return stringExtent(ts, i);
        uint level = root + 1;
        InitFrame item = {type, bound, 0, 0, 0, 0};
        scratch->aggregates[root] = item;
        while (nextItem(level, item, None, root)) {
            uint start = i;
            Delimiters nesting;
            while (i < end) {
                uint k = kind();
                if (k == End || (k == ';' && !nesting.groups)) { fail(ArrayInit); return 0; }
                if (k == StaticCompound) { i = fs[ts[i].high].end; continue; }
                if (nesting.empty() && (k == ',' || k == '}')) break;
                if (!nesting.advance(k)) { fail(ArrayInit); return 0; }
                ++i;
            }
            if (i == start || i == end || !nesting.empty()) { fail(ArrayInit); return 0; }
        }
        return scratch->aggregates[root].maximum;
    }
    uint inferredExtent(Symbol s) {
        i = s.init + 1;
        return listExtent(s.type, MaxStaticBytes / s.stride, s.end, 0);
    }

    // A symbolic operand can pause for a subscript. Its index uses the
    // enclosing expression stack with a Subscript delimiter, so no nested
    // evaluator or recursive call is needed in the Metal kernel.
    struct StaticAddress {
        Field object;
        uint target, begin, remaining, invalid, groups;
        bool addressOf;
    };
    bool startAddress(REF StaticAddress &a) {
        a.addressOf = take('&');
        a.groups = 0;
        if (a.addressOf) while (take('(')) ++a.groups;
        a.begin = 0;
        a.remaining = 1;
        a.invalid = 0;
        if (kind() == FuncName && nameBytes) {
            a.target = FunctionNameTarget;
            a.object = Field{i++, records->plainChar + ConstQual, nameBytes, 0};
        } else if (kind() == StringToken) {
            a.target = LiteralFlag | i;
            a.object = Field{i, stringType(ts[i], records->plainChar), 0, 0};
            a.object.extent = stringExtent(ts, i);
        } else if (kind() == StaticCompound) {
            uint id = ts[i].high;
            a.target = id;
            a.object = Field{i, fs[id].type, fs[id].extent, 0};
            i = fs[id].end;
        } else {
            if (kind() != Ident) return false;
            uint id = objectId();
            if (id == None) return false;
            a.target = id;
            // A descriptor can be relocated, but the final address only
            // exists in the executing thread. It is no static constant.
            if (fs[id].attrs.flags & ThreadStorage) a.invalid = 1;
            if (fs[id].storage == Routine) {
                // Both f and &f name the same relocation.
                a.addressOf = true;
                a.object = Field{i++, pointee(functionAddressType(records, fs, id)), 0, 0};
            } else {
                uint extent = blockInitializer && initials[i].width && initials[i].offset
                              ? initials[i].offset : visibleExtent(fs[id]);
                a.object = Field{i++, fs[id].type, extent, 0};
            }
        }
        return true;
    }

    // The owning body resolved the names before initializer evaluation.
    // Keep IR indices until the final arm64 instruction positions exist.
    bool labelConstant(uint type, REF Initial &entry) {
        uint groups = 0;
        while (take('(')) ++groups;
        if (kind() != And || ts[i + 1].kind != Ident) return false;
        Initial first = initials[i];
        i += 2;
        entry.target = first.target;
        entry.value = first.value;
        entry.high = LabelFixup;
        while (groups && take(')')) --groups;
        if (take('-')) {
            if (pointer(type) || floating(type) || booleanType(type)) { fail(BadType); return false; }
            while (take('(')) ++groups;
            if (kind() != And || ts[i + 1].kind != Ident || initials[i].target != first.target) return false;
            entry.high |= initials[i].value + 1;
            i += 2;
            while (groups && take(')')) --groups;
        } else if (booleanType(type)) {
            entry.target = None;
            entry.value = 1;
            entry.high = 0;
        } else if (!pointer(type) || !assignable(type, VoidType + Pointer)) { fail(BadType); return false; }
        return !groups;
    }
    bool staticScalar(uint type, REF Initial &entry, REF U64 &imaginary) {
        if (records->gnu && blockInitializer) {
            uint start = i;
            while (ts[start].kind == '(') ++start;
            if (ts[start].kind == And) return labelConstant(type, entry);
        }
        ConstantExpression expression = {&scratch->constants};
        expression.records = records;
        expression.gnu = records->gnu;
        expression.symbols = fs;
        expression.addresses = true;
        StaticAddress a = {};
        a.target = None;
        bool indexing = false;
        for (;;) {
            if (a.target == None && !resumeConstant(expression, i, scratch->generic)) return false;
            uint k = kind();
            if (k == ']' && expression.dimensions) {
                if (!expression.finishSize(ts[i + 1].kind)) return false;
                i += 2;
                continue;
            }
            if (a.target == None && expression.need && (!expression.controlling() || k == '&') &&
                (k == '&' || (k == Ident && !enumConstant(i) && !constantObject(i, false)) || k == StringToken ||
                 k == FuncName || k == StaticCompound)) {
                if (!startAddress(a)) return false;
            }

            if (!indexing && a.target != None) {
                while (kind() == '.' || (a.groups && kind() == ')')) {
                    if (take(')')) { --a.groups; continue; }
                    ++i;
                    if (!a.remaining || !staticField(a.object)) return false;
                    a.begin = a.object.offset;
                    a.remaining = 1;
                }
                if (kind() != '[') {
                    if (a.groups) return false;
                    if (a.addressOf && a.object.extent) {
                        a.object.type = localRow(a.object.type, a.object.extent);
                        if (result.diag.error) return false;
                        a.object.extent = 0;
                    }
                    if ((!a.addressOf && !a.object.extent) || maxPointer(a.object.type)) return false;
                    uint count = a.object.extent ? a.object.extent : a.remaining;
                    uint stride = objectSize(a.object.type);
                    // An imported array can have an unknown bound. Cap its
                    // relocation offset at the static storage limit.
                    uint end = count == None ? MaxStaticBytes : a.object.offset + count * stride;
                    ConstValue address = {a.object.offset, a.target, a.object.type + Pointer, a.invalid,
                                          a.begin, end};
                    if (!expression.push(address)) return false;
                    a.target = None;
                    continue;
                }
                if (!a.object.extent) return false;
                k = Subscript;
                indexing = true;
            }

            if ((k == ',' && expression.listSeparator()) || k == '}' || k == ';' || k == End) k = ConstantEnd;
            if (!constantToken(expression, k, false)) return false;
            if (k == ConstantEnd) break;
            if (k == ']') {
                if (!indexing || !expression.count) return false;
                ConstValue index = scratch->constants.values[--expression.count];
                uint stride = objectSize(a.object.type);
                U64 n = index.bits();
                if (!stride || pointerOrNull(index.type) || floating(index.type)) return false;
                if (index.invalid || n > a.object.extent || n > (MaxStaticBytes - a.object.offset) / stride) {
                    a.invalid = 1;
                    n = 0;
                }
                a.object.offset += uint(n) * stride;
                a.remaining = a.object.extent == None ? None : a.object.extent - uint(n);
                a.object.extent = 0;
                if (row(a.object.type) && (!a.addressOf || kind() == '[')) {
                    if (!a.remaining) a.invalid = 1;
                    a.begin = a.object.offset;
                    unpackRow(a.object.type, a.object.extent);
                }
                expression.need = true;
                indexing = false;
            }
        }
        ConstValue value = scratch->constants.values[0];
        // The first symbol can have ID zero and offset zero. Fold its
        // address with truth(), leaving no relocation in a boolean byte.
        if (booleanType(type)) entry.value = value.truth();
        else if (nullType(type) || nullType(value.type)) {
            if (!assignable(type, value.armType())) { fail(BadType); return false; }
            entry.value = entry.high = 0;
        } else if (pointer(value.type)) {
            if (!assignable(type, value.type)) { fail(BadType); return false; }
            entry.target = value.high;
            entry.value = value.low;
            if (value.high == None) entry.high = value.begin;
        } else {
            if (pointer(type) && (value.bits() || floating(value.type))) return false;
            value = numericConstant(value, type);
            if (value.invalid) return false;
            U64 bits = value.bits();
            if (complexType(type)) {
                entry.width >>= 1;
                imaginary = value.imaginary();
            }
            entry.value = uint(bits);
            entry.high = entry.width == 8 ? uint(bits >> 32) : 0;
        }
        return true;
    }

    // Most objects start at their name token. Nested file-scope compound
    // literals have separate slices assigned by the declaration pass.
    void staticInitializer(Symbol s) {
        blockInitializer = s.block != 0;
        initLeft = s.initialBase;
        initRight = initEnd = blockInitializer ? s.init : s.initialLimit;
        if (blockInitializer) {
            nameBytes = ts[fs[s.owner].name].value + 1;
            uint element = s.type, bytes = s.stride;
            for (uint j = 0; row(element) && tagIndex(element) >= MaxRows; ++j) {
                uint id = tagIndex(element) - MaxRows;
                if (j == MaxDimensions || id >= MaxLocalRows || !s.types[j]) {
                    result.diag = issue(ts[s.name], RowLimit);
                    return;
                }
                while (localRows <= id) scratch->rows[localRows++] = Row{};
                scratch->rows[id] = Row{s.params[j], s.types[j], bytes};
                bytes /= s.types[j];
                element = s.params[j];
            }
        }
        i = s.init;
        bool exact = i && constantAggregate(ts[i - 1]);
        if (i && ts[i - 1].kind == '=' && ts[i - 1].numberType) {
            Token v = ts[i - 1];
            if (!roomInGap()) return;
            initials[initLeft] = Initial{v.value, None, 0, s.stride, pointer(v.numberType) ? 0 : v.high};
            result.initialCount = 1;
            return;
        }
        bool list = take('{');
        uint level = uint(list);
        InitFrame item = {s.type, s.extent, 0, 0, 0, 0};
        if (list && hasDesignator()) item.filled = None;
        scratch->aggregates[0] = item;
        while (!list || nextItem(level, item, s.initialBase)) {
            Initial entry = {0, None, item.offset, objectSize(item.type), 0};
            U64 imaginary = 0;
            entry.copies = item.copies;
            if (item.extent) {
                if (!stringInit(item.type, ts[i])) { fail(ArrayInit); return; }
                if (exact && !exactString(item.type)) { fail(BadConstexpr); return; }
                entry.value = i;
                entry.width = 0;
                if (stringExtent(ts, i) - 1 > item.extent) { fail(ArrayInit); return; }
            } else if (emptyInitializer()) {
                i += 2;
            } else if (exact) {
                ConstValue v = constantItem(item);
                if (result.diag.error) return;
                entry.value = v.low;
                entry.high = pointer(v.type) ? 0 : v.high;
            } else if (record(item.type) || !staticScalar(item.type, entry, imaginary)) {
                fail(StaticInit);
                return;
            }
            if (item.bits) entry.width = BitPlace | item.bits;
            if (!roomInGap()) return;
            while (initLeft > s.initialBase && initials[initLeft - 1].offset > entry.offset) afterGap();
            initials[initLeft++] = entry;
            if (complexType(item.type)) {
                if (!roomInGap()) return;
                initials[initLeft++] = Initial{uint(imaginary), None, entry.offset + entry.width,
                                               entry.width, uint(imaginary >> 32)};
            }
            if (!list) break;
        }
        if (result.diag.error) return;
        // Restore the packed order expected by reachability and Mach-O.
        while (initRight < initEnd) beforeGap();
        result.initialCount = initLeft - s.initialBase;
        // An override may separate two references to the same string.
        // Retain pointer identity and allocate its literal bytes once.
        if (splitLiterals) {
            for (uint j = 0; j < result.initialCount; ++j) {
                DEV Initial &entry = initials[s.initialBase + j];
                if (!(entry.target & LiteralFlag) || entry.target == None || entry.target == FunctionNameTarget) continue;
                uint ordinal = 0;
                for (uint k = 0; k < j; ++k) {
                    Initial prior = initials[s.initialBase + k];
                    if (prior.target == entry.target) { entry.high = ordinal + 1; break; }
                    if ((prior.target & LiteralFlag) && prior.target != None &&
                        prior.target != FunctionNameTarget && !prior.high) ++ordinal;
                }
            }
        }
        if (blockInitializer)
            for (uint j = 0; j < result.initialCount; ++j)
                if (initials[s.initialBase + j].target == FunctionNameTarget) result.functionName = 1;
        if (i != s.end) fail(StaticInit);
    }

    // Check the parts of block declarations consumed by layoutTypes
    // against the parameters and locals visible at the declaration.
    MC_NOINLINE void localBindings(uint at, uint end) {
        uint start = frames == 1 ? 0 : scratch->frames[frames - 1].saved;
        bool bound = false;
        for (++at; at < end; ++at) {
            uint k = ts[at].kind;
            if (k == '[' || k == ']') bound = k == '[';
            uint id = objectBinding(ts[at]);
            if (id && (ts[at].numberType & OrderedUse)) {
                uint old = findLocal(ts[at]);
                if (old == None || scratch->locals[old].name <= typeAlias(records, id - 1).name) continue;
                i = at;
                fail(BadConstexpr);
                return;
            }
            bool use = k == AliasSpec || k == EnumUse;
            if (!use && k != AliasName && k != EnumName) continue;
            uint old = findLocal(ts[at]);
            if (use ? visibleBinding(at, old) : (old == None || old < start)) continue;
            i = at;
            fail(bound ? BadArray : use ? (k == EnumUse ? EnumValue : BadTypedef) :
                       (k == EnumName ? EnumConflict : AliasConflict));
            return;
        }
    }
    // A block static whose type depends on local names had a zero stride
    // during indexing. Check its actual initializer now, before dispatching
    // the independent initializer workers. Pass only this object's chain
    // of private rows, leaving shared rows and all other workers untouched.
    MC_NOINLINE void bindStatic(uint id, uint type, uint extent) {
        static_assert(MaxDimensions <= MaxArgs, "static shape storage");
        uint element = type;
        for (uint j = 0; row(element) && tagIndex(element) >= MaxRows; ++j) {
            Row shape = rowInfo(element);
            if (j == MaxDimensions || !shape.bytes || dynamicSize(shape.bytes)) { fail(RowLimit); return; }
            fs[id].params[j] = shape.type;
            fs[id].types[j] = shape.extent;
            element = shape.type;
        }
        Symbol s = fs[id];
        s.type = type;
        s.extent = extent;
        s.stride = objectSize(type);
        uint pos = s.init ? s.init - 1 : s.end, rows = 0;
        Diagnostic d = readObject(src, ts, pos, false, s, rows, records->version);
        if (d.error) { result.diag = d; return; }
        uint alignment = objectAlignment(type);
        if (!validAlignment(s.attrs.alignment, alignment)) { fail(BadAlignment); return; }
        if (alignment > 8 && alignment > s.attrs.alignment.bytes) fs[id].attrs.alignment.bytes = alignment;
        fs[id].type = type;
        fs[id].stride = s.stride;
        fs[id].extent = s.extent;
    }

    // Only the enclosing parser writes a block static's extent. Its symbol
    // is private to this function until the next dispatch.
    void declareLocal(uint symbol, uint name, uint type, uint extent,
                      REF Expr &initializer, REF LocalInit &init, uint alignment = 0) {
        uint var = live++;
        scratch->locals[var] = Local{name, type, None, 0, symbol};
        if (queries && kind() == '=') {
            resolveQueries(i + 1, QueryInitializer);
            if (result.diag.error) return;
        }
        if (live > result.locals) result.locals = live;
        if (symbol != None) {
            if (!fs[symbol].stride) {
                bindStatic(symbol, type, extent);
                if (result.diag.error) return;
            }
            if (fs[symbol].extent == None && fs[symbol].init) {
                fs[symbol].extent = inferredExtent(fs[symbol]);
                if (result.diag.error) return;
            }
            if (fs[symbol].extent == DeferredBound) {
                if (extent > MaxStaticBytes / fs[symbol].stride) { fail(StaticLimit); return; }
                fs[symbol].extent = extent;
            }
            Symbol s = fs[symbol];
            // Only this worker has the lexical scope. Save identifier
            // bindings for the later initializer pass. An automatic
            // variable has a known size but no static address.
            for (uint at = s.init ? s.init : s.end; at < s.end; ++at) {
                if (typeQuery(ts[at].kind) && ts[at].high) { at = ts[at].high - 1; continue; }
                if (records->gnu && ts[at].kind == And && ts[at + 1].kind == Ident) {
                    uint prev = ts[at - 1].kind;
                    if (at == s.init || prev == '=' || prev == '{' || prev == ',' || prev == '(' || prev == '-')
                        useLabel(at, s.owner);
                }
                if (ts[at].kind == SizeOf) {
                    // Body-local row types belong to this worker alone.
                    // Resolve their sizes while that table is still live.
                    uint bytes = 0;
                    bool dimensions = false;
                    i = at + 1;
                    bool resolved = localRows && sizeConstant(bytes, true, dimensions) && !dimensions;
                    initials[at] = Initial{bytes, None, i, uint(resolved), 0};
                }
                if (ts[at].kind != Ident) continue;
                uint local = findLocal(ts[at]);
                if (visibleBinding(at, local)) initials[at] = Initial{0, None, 0, 0, 0};
                else if (local == None) initials[at] = Initial{0, lookup(ts[at]), 0, 0, 0};
                else {
                    Local v = scratch->locals[local];
                    // Preserve the declared type for sizeof local.member.
                    uint element = v.arraySize ? v.type - Pointer : v.type;
                    uint extent = v.arraySize == None || dynamicSize(v.arraySize) ? None :
                                  v.arraySize ? v.arraySize / objectSize(element) : 0;
                    // Mark a hidden alias for the static sizeof evaluator.
                    uint binding = objectBinding(ts[at]);
                    bool named = binding && typeAlias(records, binding - 1).name == v.name;
                    initials[at] = Initial{element, v.symbol, extent, uint(!named), 0};
                }
            }
            i = s.end;
        } else if (extent || indirectValue(type) || alignment > 8) {
            // Over-aligned scalars use the fixed object area. Ordinary scalar
            // home slots are only eight bytes apart and can become registers.
            aggregateDeclaration(var, type, extent, init, alignment);
        } else {
            if (isVolatile(type)) {
                result.addressed = 1;
                result.volatileSlots[var / 32] |= 1u << (var % 32);
            }
            if (take('=')) {
                Token folded = ts[i - 1];
                if (folded.numberType) {
                    depth = 0;
                    initializeLiteral(Expr{type, var, 0}, folded.value, folded.high);
                    i = initializerEnd(ts, i);
                } else if (emptyInitializer()) {
                    depth = 0;
                    initializeZero(Expr{type, var, 0});
                } else initializer = Expr{type, var, 0};
            }
        }
    }
    // Read the name before its bound, but add it to the scope only after
    // the closing bracket. This keeps an outer N visible in "int N[N+1]".
    bool localName(REF uint &name) {
        uint end = i;
        name = declaratorName(ts, end);
        if (name == None) { fail(ExpectedName); return false; }
        i = name;
        if (live == MaxLocals) { fail(TooManyLocals); return false; }
        Frame frame = scratch->frames[frames - 1];
        uint start = frames == 1 ? 0 : frame.saved;
        uint binding = ts[i].alias ? ts[i].alias : ts[i].high;
        if (binding && typeAlias(records, binding - 1).name >= frame.start) {
            fail(ts[i].alias ? AliasConflict : EnumConflict);
            return false;
        }
        uint old = findLocal(ts[i]);
        if (old != None && old >= start) { fail(DuplicateName); return false; }
        i = end;
        return true;
    }

    // Array bounds are assignment expressions, evaluated before the new
    // identifier enters scope.
    void runtimeBound() {
        expression(0, InitExpr);
        if (result.diag.error) return;
        uint length = typeAt(0);
        if (!take(']') || pointerOrNull(length) || floating(length) || record(length) || isVoid(length)) {
            fail(BadArray);
            return;
        }
    }
    bool declarationAttributes(REF DeclSpec &spec) {
        uint at = i;
        result.diag = localAttributes(src, ts, i, spec.alignment);
        if (!result.diag.error && spec.alignment.standard) localBindings(at, i);
        return !result.diag.error;
    }
    bool localAlignment(REF DeclSpec &spec, uint type) {
        if (kind() == Attribute && !declarationAttributes(spec)) return false;
        if ((spec.alignment.bytes || spec.alignment.standard) &&
            (spec.storage == Register || !validAlignment(spec.alignment, objectAlignment(type)))) {
            fail(BadAlignment);
            return false;
        }
        return true;
    }
    uint rowSlot() {
        if (result.rowSizes == MaxLocalRows) { fail(RowLimit); return 0; }
        return MaxLocals + result.rowSizes++;
    }
    uint allocationSlot() const { return allocation == None ? 0 : ir[allocation].slot + 1; }

    // Evaluate each dimension in source order. Compute byte strides
    // from the innermost dimension outwards, overwriting saved counts
    // with the corresponding sizes. A fixed dimension can itself hold
    // variable-sized rows, as in int a[2][3][n].
    MC_NOINLINE uint declaredRows(uint type, REF uint &outer, bool prototype = false, bool whole = false) {
        uint bounds[MaxDimensions], count = 0;
        while (take('[')) {
            if (count == MaxDimensions - uint(!whole)) { fail(RowLimit); return type; }
            if (prototype && kind() == '*' && ts[i + 1].kind == ']') {
                bounds[count++] = DynamicSize | MaxLocals;
                i += 2;
                continue;
            }
            uint n = integerConstant(true, None, false, true).low;
            if (result.diag.error) return type;
            if (n == DeferredBound) {
                if (outer == DeferredBound) {
                    uint slot = allocationSlot();
                    emit(MeasureArray, 0, slot);
                    outer = DynamicSize | slot;
                }
                runtimeBound();
                if (result.diag.error) return type;
                if (prototype) {
                    bounds[count++] = DynamicSize | MaxLocals;
                    result.ops = 0;
                    continue;
                }
                convert(0, SizeType);
                uint slot = rowSlot();
                emit(MeasureArray, 0, slot);
                n = DynamicSize | slot;
            } else if (n > MaxRecordBytes) { fail(RowLimit); return type; }
            bounds[count++] = n;
        }
        while (count && !result.diag.error) type = measuredRow(type, bounds[--count], prototype);
        return type;
    }

    uint parameterType(uint type, bool prototype) {
        uint outer = 0;
        uint rows = declaredRows(ts[i].value, outer, prototype);
        return (type & TypeMask) | (rows & ~TypeMask);
    }

    // Variably modified pointers and typedefs restrict jumps even if
    // the declaration allocates no object and leaves SP unchanged.
    void variableScope() {
        uint slot = allocation == None ? None : ir[allocation].slot;
        allocation = emit(NoOp, restoreSlot(allocation), slot, allocation);
    }

    // Parse the marked declarators in order. Each runtime bound is
    // evaluated at this point and the resulting row ID contains its
    // saved size. Subsequent aliases can refer to the same instance.
    MC_NOINLINE void instantiateAliases(uint end) {
        uint extent = 0;
        ++i; // typedef
        if (queries) resolveQueries(i, QueryValue, skipQualifiers(ts, i));
        if (result.diag.error) return;
        uint type = readBase(records, ts, i, extent, typeInstance(i));
        if (type == None) { fail(BadTypedef); return; }
        for (uint at = i; at < end && !result.diag.error; ++at) {
            if (ts[at].kind != AliasName || !ts[at].numberType) continue;
            uint bound = extent;
            i = ts[at].numberType;
            uint value = pointers(records, ts, i, type, bound);
            if (value == None) { fail(BadTypedef); return; }
            while (kind() == '(') ++i;
            if (i != at) { fail(BadTypedef); return; }
            ++i;
            if (checkRowPointer(ts, i)) {
                ++i;
                value = parameterType(value, false);
            } else {
                while (kind() == ')') ++i;
                if (bound) value = localRow(value, bound);
                uint outer = 0;
                value = declaredRows(value, outer, false, true);
            }
            if (result.diag.error) return;
            bool variable = variableType(value);
            if (fileTypes) {
                uint id = aliasAt(records, src, ts, ts[at], at + 1);
                if (!id || variable || value == None) { fail(BadTypedef); return; }
                uint size = 0;
                if (row(value)) unpackRow(value, size);
                typeAlias(fileTypes, id - 1).type = value;
                typeAlias(fileTypes, id - 1).extent = size;
                continue;
            }
            if (!variable && !ts[at].high) continue;
            if (instances == MaxLocalRows) { fail(RowLimit); return; }
            scratch->instances[instances++] = TypeInstance{at, value};
            if (variable) variableScope();
        }
    }

    // An allocation holds the local slot, element stride and size slot.
    // Its temporary pc link identifies the previous array in lexical scope.
    void variableArray(uint name, uint type, uint count, DeclSpec spec, bool measured = false) {
        uint stride = measured ? 1 : objectSize(type);
        if (!stride) { fail(IncompleteRecord); return; }
        if (count == None) { fail(BadArray); return; }
        finishDeclarator(ts, i, name);
        if (!localAlignment(spec, type)) return;
        bool zero = take('=');
        if (zero) {
            if (!emptyInitializer()) { --i; fail(VariableInit); return; }
            i += 2;
        }
        if (kind() == '[') { fail(BadArray); return; }
        uint slot = allocationSlot();
        uint var = live++;
        scratch->locals[var] = Local{name, type + Pointer, None, DynamicSize | slot, None, spec.storage == Register};
        if (live > result.locals) result.locals = live;
        if (slot + 1 > result.dynamicArrays) result.dynamicArrays = slot + 1;
        // Large or runtime strides use an explicit size calculation.
        if (stride > ArrayStrideMask || count != DeferredBound) {
            emit(MeasureArray, stride, slot, count == DeferredBound ? 0 : count);
            stride = 0;
        }
        uint alignment = objectAlignment(type);
        if (spec.alignment.bytes > alignment) alignment = spec.alignment.bytes;
        uint flags = alignment > 16 ? alignmentShift(alignment) << ArrayAlignShift : 0;
        if (zero) flags |= ZeroAllocation;
        allocation = emit(AllocateArray, flags | (stride << 8) | var, slot, allocation);
    }

    void caseInterval(uint name, U64 low, U64 high) {
        uint slots = 1 + uint(low != high);
        if (result.ops + slots > limit) { fail(Capacity); return; }
        if (low != high)
            ir[--limit] = Op{name, result.ops | CaseHigh, uint(high), uint(high >> 32)};
        ir[--limit] = Op{name, result.ops | (low == high ? 0u : CaseLow), uint(low), uint(low >> 32)};
    }

    void caseLabel(uint name, uint type, ConstValue value) {
        U64 mask = wideType(type) ? ~U64(0) : U64(0xffffffffu);
        U64 low = value.bits() & mask;
        if (ts[i - 1].kind != Ellipsis) { caseInterval(name, low, low); return; }
        U64 high = integerConstant(false).bits() & mask;
        if (result.diag.error) return;
        if (ts[i - 1].kind != ':') { fail(MissingCaseColon); return; }
        // Compare endpoints after conversion to the promoted selector.
        // A descending GNU range is empty. Its body still admits fallthrough.
        U64 sign = unsignedInteger(type) ? 0 : (mask >> 1) + 1;
        if ((low ^ sign) > (high ^ sign)) return;
        // The search tree orders raw bits. Only a signed interval that
        // straddles zero needs two disjoint unsigned intervals.
        if (low > high) {
            caseInterval(name, low, mask);
            low = 0;
        }
        caseInterval(name, low, high);
    }

    // Declarations and labels share the integer constant evaluator.
    MC_NOINLINE void prepareClause(uint part, DeclSpec spec, uint symbol, REF Expr &initializer, REF LocalInit &init) {
        bool label = part == Case || part == Default;
        uint scope = frames, name = i, type = 0, extent = spec.extent;
        if (label) {
            while (scope && scratch->frames[scope - 1].kind != Switch) --scope;
            if (!scope) { fail(OutsideSwitch); return; }
            if (scratch->frames[scope - 1].allocation != allocation) { fail(VariableJump); return; }
            ++i;
        } else {
            type = pointers(records, ts, i, spec.type, extent);
            if (type == None || isVoid(type) || functionType(type) || incompleteEnum(type)) { fail(BadType); return; }
            if (!localName(name)) return;
            if (symbol == None && checkRowPointer(ts, i)) {
                uint before = result.rowSizes;
                uint after = ts[i++].numberType;
                type = parameterType(type, false);
                if (result.diag.error) return;
                i = after;
                if (result.rowSizes != before) variableScope();
            } else if (variableRows(records, type)) { fail(BadArray); return; }
            else if (variableType(type)) {
                if (symbol != None && !pointer(type)) { fail(BadType); return; }
                if (pointer(type)) variableScope();
            }
        }

        bool array = !label && take('[');
        if (array) {
            if (flexibleRecord(records, type)) { fail(BadFlexible); return; }
            if (qualifierWord(kind()) || kind() == Static) { fail(BadArray); return; }
            if (extent) { type = localRow(type, extent); extent = 0; }
            if (maxPointer(type)) { fail(BadType); return; }
            if (take(']')) extent = None;
        }
        ConstValue value = {};
        if (part == Case || (array && !extent)) {
            value = integerConstant(array, None, false, array && symbol == None);
            if (result.diag.error) return;
            extent = value.low;
            if (array && extent == DeferredBound) {
                runtimeBound();
                if (result.diag.error) return;
                convert(0, SizeType);
            } else if (array && dynamicSize(extent)) { fail(ArrayLimit); return; }
        }
        if (!label) {
            if (array && kind() == '[')
                type = symbol == None ? declaredRows(type, extent) : innerDimensions(type);
            if (result.diag.error) return;
            if (!array && row(type) && !extent) {
                Row shape = rowInfo(type);
                type = qualify(shape.type, qualifiers(type));
                if (dynamicSize(shape.bytes)) {
                    variableArray(name, type, shape.bytes, spec, true);
                    return;
                }
                extent = shape.extent;
            }
            if (array && (dynamicSize(extent) || dynamicSize(objectSize(type)))) {
                variableArray(name, type, extent, spec);
                return;
            }
            finishDeclarator(ts, i, name);
            if (symbol == None && !localAlignment(spec, type)) return;
            declareLocal(symbol, name, type, extent, initializer, init, spec.alignment.bytes);
            scratch->locals[live - 1].registered = spec.storage == Register;
            return;
        }
        DEV Frame &frame = scratch->frames[scope - 1];
        if (part == Default) {
            if (frame.fallback != None) { i = name; fail(DuplicateDefault); return; }
            frame.fallback = result.ops;
            if (!take(':')) { fail(MissingCaseColon); return; }
        } else caseLabel(name, frame.selector, value);
        if (kind() == End || (kind() == '}' && records->version < C23)) fail(BadStatement);
    }

    enum : uint { Statement, ReturnValue, ForInit, Test, Step };
    void clauseItem(uint part, DeclSpec spec, uint symbol, uint resultType) {
        Expr lhs = {};
        LocalInit init = {};
        AsmState assembly = {};
        if (resuming) {
            Op address = resumeState(), aggregate = resumeState();
            lhs = Expr{address.kind, address.arg, 0};
            lhs.copies = address.slot;
            init = LocalInit{aggregate.kind, aggregate.arg, aggregate.slot, aggregate.pc != 0};
        } else if (part == Assembly) beginAssembly(assembly);
        else if (part == Case || part == Default || spec.type != None) {
            prepareClause(part, spec, symbol, lhs, init);
            if (!lhs.type && !init.stride) return;
        }
        // Revisit this loop once for each aggregate initializer element.
        while (!result.diag.error) {
            if (!resuming && init.stride && !nextLocalItem(init.level, lhs, 0, 0, init.exact)) break;
            if (part == Assembly && !nextAssembly(assembly)) {
                if (!result.diag.error) endAssembly(assembly);
                return;
            }
            uint context = spec.type != None ? InitExpr :
                           part == Test || part == ReturnValue || part == Assembly ? ValueExpr :
                           part == Statement && scratch->frames[frames - 1].kind == EnterExpr ? YieldExpr : DiscardExpr;
            uint base = part == Assembly ? assembly.cursor : uint(lhs.place == Indirect || bitPlace(lhs.place));
            expression(base, context, init.level ? init.level : uint(init.stride != 0), part != Assembly);
            if (result.diag.error) return;
            if (paused) {
                suspend(Op{init.var, init.stride, init.level, uint(init.exact)});
                suspend(Op{lhs.type, lhs.place, lhs.copies, 0});
                return;
            }
            if (part == Assembly) { assemblyValue(assembly); continue; }
            if (lhs.type) {
                writeValue(lhs.type, lhs.place, false, lhs.copies);
                if (init.level) continue;
                break;
            }
            if (part == Test) {
                DEV Frame &frame = scratch->frames[frames - 1];
                uint type = typeAt(0);
                if (frame.kind == Switch) {
                    if (!type || pointerOrNull(type) || floating(type) || record(type)) { fail(BadSwitch); return; }
                    frame.selector = promotedType(type);
                    frame.branch = emit(Jump);
                } else {
                    if (!scalar(type)) return;
                    if (floating(type)) { truth(0, type); type = IntType; }
                    if (frame.kind == DoTest)
                        emit(wideType(type) ? JumpNonzero64 : JumpNonzero, frame.again);
                    else frame.branch = emit(wideType(type) ? JumpZero64 : JumpZero);
                }
                return;
            }
            if (part == ReturnValue) {
                if (!assignable(resultType, typeAt(0))) { fail(BadReturn); return; }
                convert(0, resultType);
                emit(Ret);
            }
            return;
        }
        if (init.stride && !result.diag.error) {
            finishLocalInit(0);
            scratch->locals[init.var].arraySize = scratch->aggregates[0].extent * init.stride;
        }
    }

    // Parameter bounds in a prototype are type checked, never executed.
    // Use the parser's idle IR interval and the slots above its live
    // locals. Neither calls nor a prototype's parameters escape the check.
    MC_NOINLINE void checkPrototype(uint name, bool block) {
        Initial header = initials[name];
        Parser p = {};
        p.src = src;
        p.ts = ts;
        p.fs = fs;
        p.records = records;
        p.table = table;
        p.scratch = scratch;
        p.initials = initials;
        p.slots = slots;
        p.allowPointerSign = allowPointerSign;
        p.visibleSymbols = header.offset;
        p.ir = ir + result.ops;
        p.limit = limit - result.ops;
        p.live = live;
        p.heldValues = heldValues;
        p.heldOps = heldOps;
        p.heldInits = heldInits;
        p.localRows = localRows;
        p.instances = instances;
        p.unevaluated = 1;
        for (uint j = 1; j <= header.value; ++j) {
            Initial param = initials[name + j];
            if (param.offset) {
                p.result = Body{};
                p.i = param.offset;
                if (!block || p.integerConstant(true, None, false, true).low == DeferredBound)
                    p.runtimeBound();
                if (p.result.diag.error) { result.diag = p.result.diag; return; }
            }
            if (param.high) {
                p.result = Body{};
                p.i = param.high;
                param.target = p.parameterType(param.target, true);
                if (p.result.diag.error) { result.diag = p.result.diag; return; }
            }
            if (param.value && j < header.value) {
                if (p.live == MaxLocals) { result.diag = issue(ts[param.value], TooManyLocals); return; }
                scratch->locals[p.live++] = Local{param.value, param.target, None, 0, None, param.width};
            }
        }
    }

    void externDeclaration() {
        do {
            Token binding = ts[i];
            if (binding.high <= i || binding.numberType <= i) { fail(BadStatement); return; }
            if (binding.alias) {
                checkPrototype(binding.alias, true);
                if (result.diag.error) return;
            }
            i = binding.numberType;
            uint old = findLocal(ts[i]);
            uint start = frames == 1 ? 0 : scratch->frames[frames - 1].saved;
            uint extent = ts[i].numberType;
            bool same = old != None && scratch->locals[old].symbol == binding.value;
            uint type = fs[binding.value].type;
            uint bytes = extent == None ? None : extent * fs[binding.value].stride;
            if (bytes == None && same) bytes = scratch->locals[old].arraySize;
            // Repeated compatible extern declarations in the same scope
            // name the same entity. A new inner binding can hide a local.
            if (!same || old < start) {
                uint name;
                if (!localName(name)) return;
                scratch->locals[live++] = Local{name, bytes ? type + Pointer : type, None, bytes, binding.value};
                if (live > result.locals) result.locals = live;
            } else scratch->locals[old].arraySize = bytes;
            i = binding.high;
        } while (kind() == ',');
    }
    // Static storage needs the type before reserving the object's bytes.
    // Borrow the same expression workspace as typeof, leaving the real
    // initializer for the constant-initializer pass. Array and function
    // expressions decay, and top-level qualifications come from the decl.
    MC_NOINLINE void inferObject(uint start) {
        uint spec = start;
        while (ts[spec].kind == Static || ts[spec].kind == ThreadSpec ||
               ts[spec].kind == Extern || qualifierWord(ts[spec].kind)) ++spec;
        if (ts[spec].kind != Auto) return;
        uint name = skipQualifiers(ts, spec + 1);
        if (ts[name].kind != Ident || ts[name + 1].kind != '=') { fail(BadAutoType); return; }
        uint saved = i;
        Body before = result;
        ++unevaluated;
        i = name + 2;
        expression(0, InitExpr);
        --unevaluated;
        if (result.diag.error) return;
        Expr value = scratch->values[0];
        uint type = genericControl(value.type);
        if (kind() != ';' || isVoid(type) || bitPlace(value.place) || variableType(type)) {
            fail(BadAutoType);
            return;
        }
        result = before;
        i = saved;
        queries[spec] = Token{TypeOfUnqual, ts[spec].pos, 0, 0, spec + 1, type};
    }
    MC_NOINLINE void inferredDeclaration() {
        uint name, dest, q;
        if (resuming) {
            Op state = resumeState();
            name = state.arg;
            dest = state.pc;
            q = state.kind;
        } else {
            bool inferred = kind() == Auto;
            ++i;
            q = inferred ? readQualifiers(ts, i) : 0;
            if ((!records->gnu && records->version < C23) || kind() != Ident || ts[i + 1].kind != '=') {
                fail(BadAutoType);
                return;
            }
            if (!localName(name)) return;
            ++i;
            if (queries && inferred) resolveQueries(i, QueryInitializer);
            if (result.diag.error) return;
            // Leave the new name out of scope while evaluating its initializer.
            // Reserve a destination slot in case the value needs a record copy.
            dest = emit(NoOp);
            scratch->values[0] = Expr{};
        }
        expression(1, InitExpr, 0, true);
        if (result.diag.error) return;
        if (paused) { suspend(Op{q, name, AutoType, dest}); return; }
        uint type = genericControl(typeAt(1));
        if ((q & AtomicQual) || ((q & RestrictQual) && !objectPointer(type))) { fail(BadType); return; }
        type = qualify(type, q);
        if (kind() != ';' || isVoid(type) || bitPlace(scratch->values[1].place)) { fail(BadAutoType); return; }
        Expr unused = {};
        LocalInit init = {};
        uint var = live;
        declareLocal(None, name, type, 0, unused, init);
        if (result.diag.error) return;
        if (indirectValue(type)) ir[dest] = Op{ArrayAddress, scratch->locals[var].arrayOffset, 0, vectorHome(type)};
        writeValue(type, indirectValue(type) ? uint(Indirect) : var, false);
    }
    // Resolve the base once, before a declarator can shadow its own
    // typedef. Each initializer consumes its internal commas and finishes
    // allocating the object before the next declarator reads a bound.
    void clause(uint part, bool allowDecl, uint resultType) {
        uint symbol = None;
        DeclSpec spec = {None, 0, 0};
        if (resuming) {
            if (ir[limit].slot == AutoType) { inferredDeclaration(); return; }
            Op saved = resumeState();
            spec = DeclSpec{saved.kind, saved.arg, saved.slot};
            spec.alignment = Alignment{saved.pc & 65535, saved.pc >> 16};
        } else {
            if (queries && !(allowDecl && (kind() == Static || kind() == Extern || automaticWord(kind()) ||
                                          attributeStart(kind()) || startsType(i)))) resolveQueries(i);
            if (result.diag.error) return;
            if (allowDecl && (kind() == AutoType || (records->version >= C23 && kind() == Auto))) {
                uint name = skipQualifiers(ts, i + 1);
                if (kind() == AutoType || (ts[name].kind == Ident && ts[name + 1].kind == '=')) {
                    inferredDeclaration();
                    return;
                }
            }
            if (allowDecl && (kind() == ThreadSpec || attributeStart(kind()))) {
                // An alignment attribute can separate _Thread_local and
                // static or extern. The index pass checks duplicate words.
                bool threads = false;
                while (!result.diag.error && (attributeStart(kind()) || kind() == ThreadSpec)) {
                    if (take(ThreadSpec)) { threads = true; continue; }
                    if (!declarationAttributes(spec)) return;
                }
                if (kind() != Extern && kind() != Static) {
                    if (threads) { fail(BadThreadStorage); return; }
                    if (!automaticWord(kind()) && !startsType(i)) { fail(BadType); return; }
                }
            }
            if (allowDecl && kind() == Extern) {
                if (part == ForInit) { fail(StaticForInit); return; }
                externDeclaration();
                return;
            }
            // Zero is the valid base specifier in a declaration like void *p.
            if (allowDecl && (kind() == Static || automaticWord(kind()) || startsType(i))) {
                if (kind() == Static) {
                    if (part == ForInit) { fail(StaticForInit); return; }
                    spec.storage = Static;
                    symbol = ts[i++].value;
                } else if (automaticWord(kind())) spec.storage = ts[i++].kind;
                while (!result.diag.error && (attributeStart(kind()) || (spec.storage == Static && kind() == ThreadSpec))) {
                    if (take(ThreadSpec)) continue;
                    if (!declarationAttributes(spec)) return;
                }
                if (spec.storage == Static && records->version >= C23 && ts[skipQualifiers(ts, i)].kind == Auto) {
                    resolveQueries(i, QueryInitializer);
                    if (!result.diag.error) inferObject(i);
                    if (result.diag.error) return;
                }
                if (!startsType(i)) { fail(BadType); return; }
                uint base = skipQualifiers(ts, i);
                if (ts[base].kind == ConstexprSpec) {
                    uint end = ts[base].high;
                    while (ts[end].kind != ';' && ts[end].kind != End) ++end;
                    localBindings(base, end);
                    if (result.diag.error) return;
                }
                if (queries) resolveQueries(i, QueryDeclarator, base);
                if (result.diag.error) return;
                spec.type = readBase(records, ts, i, spec.extent, typeInstance(i));
                if (spec.type == None) { fail(BadType); return; }
                if (attributeStart(kind()) && !declarationAttributes(spec)) return;
                if ((ts[base].kind == Enum || recordWord(ts[base].kind)) && !spec.storage && kind() == ';') return;
            }
        }
        for (;;) {
            clauseItem(part, spec, symbol, resultType);
            if (result.diag.error || part == Case || part == Default) return;
            if (paused) {
                suspend(Op{spec.type, spec.extent, spec.storage, spec.alignment.bytes | (spec.alignment.standard << 16)});
                return;
            }
            if (spec.type == None || !take(',')) return;
            if (spec.storage == Static) symbol = ts[i - 1].value;
            if (queries) resolveQueries(i, QueryDeclarator);
            if (result.diag.error) return;
        }
    }

    void enter(uint k) {
        if (frames == MaxFrames) { fail(DeepNesting); return; }
        scratch->frames[frames++] = Frame{k, live, None, result.ops, None, i, 0, 0, None, allocation};
    }
    // Metal inlines expression parsing at each call site. Share a single
    // loop for expression statements, returns and the clauses of a for loop.
    // ForInit -> Test -> Step keeps declarations live through the loop body.
    // Keep clause suspension and loop-header transitions out of the
    // enclosing statement loop in the offline Metal translator.
    MC_NOINLINE void clauses(uint k, bool inBlock, uint resultType) {
        uint part = k == Case || k == Default || k == Assembly ? k : Statement;
        uint test = 0, skip = 0;
        if (resuming) {
            Op outer = resumeState();
            part = outer.arg;
            test = outer.slot;
            skip = outer.pc;
        } else if (controlStatement(k) || k == DoTest) {
            ++i;
            if (k == If && scratch->frames[frames - 1].kind == Else) {
                // An else-if chain has a common exit. Transfer the
                // previous true arm's jump to that list and reuse its
                // frame for the next test, regardless of chain length.
                DEV Frame &chain = scratch->frames[frames - 1];
                ir[chain.branch].arg = chain.breaks;
                chain.breaks = chain.branch;
                chain.kind = If;
                chain.branch = None;
            } else if (k != DoTest) enter(k);
            if (k == Do) return;
            if (!require('(')) return;
            part = k == For ? ForInit : Test;
        } else if (take(Return)) {
            if (take(';')) {
                if (resultType != VoidType) fail(BadReturn);
                else emit(RetVoid);
                return;
            }
            part = ReturnValue;
        }
        DEV Frame &frame = scratch->frames[frames - 1];
        if (k == Switch && !resuming) frame.caseEnd = limit;
        while (!result.diag.error) {
            if (!resuming && part == Test && k != DoTest) frame.again = test = result.ops;
            uint end = part == Step || (part == Test && k != For) ? ')' : ';';
            bool allowDecl = part == ForInit || (part == Statement && inBlock);
            if (resuming || k != For || kind() != end) clause(part, allowDecl, resultType);
            if (paused) { suspend(Op{k, part, test, skip}); return; }
            if (part == Case || part == Default || !require(end)) return;
            if (k == DoTest) require(';');
            if (k != For) return;
            // A for-init array remains live during the step and test,
            // including a continue from a nested scope.
            if (part == ForInit) frame.selector = allocation;
            if (part == Test) {
                frame.caseEnd = test; // for does not need switch bookkeeping
                skip = emit(Jump);
                frame.again = result.ops;
            } else if (part == Step) {
                emit(Jump, test);
                patch(skip);
                return;
            }
            ++part;
        }
    }
    uint restoreSlot(uint target) const {
        return target == None || ir[target].arg == None ? None : ir[target].arg & 255;
    }
    void restore(uint target) {
        if (restoreSlot(allocation) != restoreSlot(target)) emit(RestoreStack, restoreSlot(target));
    }
    void leave(Frame frame) {
        restore(frame.allocation);
        allocation = frame.allocation;
        live = frame.saved;
    }
    void controlExit(uint k) {
        for (uint j = frames; j > 0; --j) {
            DEV Frame &target = scratch->frames[j - 1];
            if (target.kind == EnterExpr) {
                if (unevaluated || tentativeSizes) { fail(StmtExprContext); return; }
                // A break or continue in a loop header belongs to an
                // enclosing loop, never to the unfinished header.
                if (target.branch != None) --j;
                continue;
            }
            if (target.kind != While && target.kind != For && target.kind != Do &&
                !(k == Break && target.kind == Switch)) continue;
            restore(target.kind == For ? target.selector : target.allocation);
            if (k == Break) target.breaks = emit(Jump, target.breaks);
            else if (target.kind == Do) target.branch = emit(Jump, target.branch);
            else emit(Jump, target.again);
            ++i;
            require(';');
            return;
        }
        fail(k == Continue ? BadLoopExit : BadBreak);
    }

    uint emitCase(uint at, uint match) {
        Op item = ir[at];
        if (!(item.arg & CaseLow)) {
            emit(match, item.arg, item.slot, item.pc);
            return 1;
        }
        Op upper = ir[at + 1];
        uint cmp = match == Match64 ? CaseCompare64 : CaseCompare32;
        uint target = item.arg & ~CaseLow;
        bool fromZero = caseKey(item) == 0;
        bool toMax = caseKey(upper) == (match == Match64 ? ~U64(0) : U64(0xffffffffu));
        if (fromZero && toMax) emit(Jump, target);
        else if (fromZero || toMax) {
            Op bound = fromZero ? upper : item;
            emit(cmp, 0, bound.slot, bound.pc);
            emit(JumpCondition, target, fromZero ? 9u : 2u); // ls or hs
        } else {
            emit(cmp, 0, upper.slot, upper.pc);
            emit(match == Match64 ? MatchRange64 : MatchRange32, target, item.slot, item.pc);
        }
        return 2;
    }

    // Find the shortest arc covering all keys. Cutting at a gap between
    // intervals also handles a dense block spanning -1 and 0 without
    // any special case for signed selectors or 64-bit wraparound.
    MC_NOINLINE bool emitTable(REF Frame &frame, uint first, uint end, uint match) {
        if (end - first < 6) return false;
        bool wide = match == Match64;
        U64 mask = wide ? ~U64(0) : U64(0xffffffffu);
        U64 span = mask;
        uint start = first, intervals = 0;
        for (uint j = first; j < end; ++j) {
            if (ir[j].arg & CaseHigh) continue;
            ++intervals;
            U64 size = (caseKey(ir[j == first ? end - 1 : j - 1]) - caseKey(ir[j])) & mask;
            if (size < span) { span = size; start = j; }
        }
        // One CMP immediate, one B.HI, three dispatch instructions, one
        // B per key (including holes) and at most five for normalization.
        // Keep the tree unless the table fits two words per interval.
        if (intervals < 6 || span > 4095 || result.ops + uint(span) + 3 > limit) return false;
        U64 base = caseKey(ir[start]);
        bool small = addField(base) != None || addField((U64(0) - base) & mask) != None;
        uint cost = 5 + uint(span) + 1 + (!base ? 0 : small ? 1 : wide ? 5 : 3);
        if (cost > 2 * intervals) return false;

        emit(wide ? TableIndex64 : TableIndex32, uint(span), uint(base), uint(base >> 32));
        if (frame.fallback == None) frame.breaks = emit(JumpCondition, frame.breaks, 8);
        else emit(JumpCondition, frame.fallback, 8); // b.hi
        uint next = start, from = 0, through = 0, target = None;
        for (uint index = 0; index <= uint(span); ++index) {
            if (index == from) {
                Op low = ir[next++];
                target = low.arg & ~CaseLow;
                through = (low.arg & CaseLow) ? uint(caseKey(ir[next++]) - base) : index;
                if (next == end) next = first;
                from = uint(caseKey(ir[next]) - base);
            }
            // Keep every target visible to reachability and branch fixup.
            // The first slot owns the dispatcher. A plain final B ends the
            // sequence so no control-flow edge leaks into the next subtree.
            uint op = index == uint(span) ? Jump : TableSlot;
            if (index <= through) emit(op, target, 0, uint(index == 0));
            else if (frame.fallback != None) emit(op, frame.fallback);
            else frame.breaks = emit(op, frame.breaks);
        }
        return true;
    }

    // Branch around the body to the dispatch code with the selector still
    // in temporary zero. Case bodies remain adjacent for ordinary fallthrough.
    void finishSwitch(REF Frame &frame) {
        uint first = limit, end = frame.caseEnd;
        if (first == end) {
            ir[frame.branch].arg = frame.fallback == None ? result.ops : frame.fallback;
            return;
        }
        sortCases(ir + first, end - first);
        uint duplicate = None;
        for (uint j = first + 1; j < end; ++j) {
            Op a = ir[j - 1], b = ir[j];
            // Disjoint intervals have consecutive endpoints. Any
            // intervening label or shared endpoint proves an overlap.
            if ((a.slot == b.slot && a.pc == b.pc) || ((a.arg & CaseLow) && a.kind != b.kind)) {
                uint later = a.kind > b.kind ? a.kind : b.kind;
                if (later < duplicate) duplicate = later;
            }
        }
        if (duplicate != None) { i = duplicate; fail(DuplicateCase); return; }
        first = limit = mergeCases(ir, first, end);

        frame.breaks = emit(Jump, frame.breaks);
        patch(frame.branch);
        uint match = wideType(frame.selector) ? Match64 : Match32;
        while (!result.diag.error) {
            // A consumed pivot stores the upper interval and its pending
            // branch. The lower interval ends exactly at that pivot.
            bool tableUsed = jumpTables && emitTable(frame, first, end, match);
            if (!tableUsed && end - first > 4) {
                uint mid = first + (end - first) / 2;
                if (ir[mid].arg & CaseHigh) --mid;
                uint size = emitCase(mid, match);
                // With at least five slots a pivot is never a one-sided
                // range. CCMP sets Z on a high miss, CMP sets HI.
                ir[mid] = Op{JumpCondition, emit(JumpCondition, 0, size == 2 ? 0u : 8u), end, size};
                end = mid;
                continue;
            }
            if (!tableUsed) {
                for (uint j = first; j < end; ) j += emitCase(j, match);
                if (frame.fallback != None) emit(Jump, frame.fallback);
                else if (end != frame.caseEnd) frame.breaks = emit(Jump, frame.breaks);
            }
            if (end == frame.caseEnd) break;
            Op resume = ir[end];
            patch(resume.arg);
            first = end + resume.pc;
            end = resume.slot;
        }
        limit = frame.caseEnd;
    }

    struct AsmState {
        uint flags, start, cursor, field;
        bool extended;
    };
    MC_NOINLINE bool assemblyOperand(DEV a64::Block *b, bool output) {
        if (b->count == a64::MaxOperands) { fail(AsmLimit); return false; }
        a64::Operand op = {};
        op.name = None;
        if (take('[')) {
            if (kind() != Ident || a64::named(b, src, ts, src + ts[i].pos, ts[i].value) != None) {
                fail(BadAsmOperand);
                return false;
            }
            op.name = i++;
            if (!require(']')) return false;
        }
        Token form = ts[i];
        DEV const uchar *p = src + form.pos + 1;
        if (kind() != StringToken || form.numberType || p[form.value] != '"' ||
            !a64::constraint(b, src, ts, p, form.value, output, op)) {
            fail(BadAsmConstraint);
            return false;
        }
        ++i;
        if (!require('(')) return false;
        if (op.kind == a64::Imm) {
            // A function designator in an "i" input can only be consumed
            // by BL. Keep it as a symbol index through reachability and
            // emit the same Mach-O branch relocation as a direct C call.
            uint at = i + uint(kind() == '&');
            uint id = None;
            if (*p == 'i' && ts[at].kind == Ident && ts[at + 1].kind == ')' && findLocal(ts[at]) == None)
                id = lookup(ts[at]);
            if (id != None && fs[id].storage == Routine) {
                op.kind = a64::Function;
                op.reg = id;
                i = at + 1;
            } else {
                uint end = argumentEnd(ts, i);
                if (end == None || ts[end].kind != ')') { fail(BadAsmOperand); return false; }
                ConstValue value = integerConstant(false, end, false, false, Assembly);
                if (result.diag.error) { result.diag = issue(form, BadAsmOperand); return false; }
                op.bits = value.bits();
                if (!wideType(value.type) && !unsignedInteger(value.type) && (value.low >> 31))
                    op.bits |= ~U64(0) << 32;
                if (*p == 'I' && addField(op.bits) == None) { fail(BadAsmConstraint); return false; }
            }
            if (!require(')')) return false;
            b->operands[b->count++] = op;
            return false;
        }
        if (output && *p == '+') ++b->hidden;
        b->operands[b->count++] = op;
        if (output) b->outputs = b->count;
        return true;
    }

    MC_NOINLINE void assemblyValue(REF AsmState &state) {
        DEV a64::Block *b = &scratch->assembly;
        DEV a64::Operand &op = b->operands[b->count - 1];
        uint cursor = state.cursor;
        bool output = state.field == 1;
        if (!require(')')) return;
        Expr v = scratch->values[cursor];
        op.slot = cursor;
        op.type = v.type;
        op.place = v.place;
        if (isVoid(v.type) || isAtomic(v.type) || bitPlace(v.place)) { fail(BadAsmOperand); return; }
        if (output && !modifiable(v)) return;
        if (op.kind == a64::Mem) {
            unary(AddressOf);
            if (result.diag.error) return;
        } else {
            if (record(v.type) || floating(v.type) || (op.kind == a64::Flag && pointer(v.type))) {
                fail(BadAsmOperand);
                return;
            }
            if (op.kind == a64::Tie && wideType(v.type) != wideType(b->operands[op.tied].type)) {
                fail(BadAsmConstraint);
                return;
            }
            if (output) {
                // Keep the address alive for the final store. Never read
                // a write-only destination, including a volatile lvalue.
                if (!op.read) --result.ops;
                if (v.place == Indirect) {
                    if (op.read) ir[result.ops - 1].kind = ReadKeep;
                    ++op.slot;
                }
            }
        }
        cursor = op.slot + 1;
        if (cursor > MaxValues - heldValues) { fail(DeepNesting); return; }
        if (heldValues + cursor > result.temps) result.temps = heldValues + cursor;
        state.cursor = cursor;
    }

    // Three words fit in the unused fields of an IR record. This keeps
    // a full template within the IR bound even with a single string token.
    void assemblyWords(DEV const a64::Block *b) {
        if (!b->length) emit(AsmBarrier);
        for (uint j = 0; j < b->length; ) {
            if ((b->words[j] >> 26) == 0x25) {
                emit(AsmCall, b->words[j++] & 0x03ffffffu);
                continue;
            }
            uint k = 1;
            while (k < 3 && j + k < b->length && (b->words[j + k] >> 26) != 0x25) ++k;
            emit(k == 3 ? AsmWord3 : k == 2 ? AsmWord2 : AsmWord1,
                 b->words[j], k >= 2 ? b->words[j + 1] : 0, k >= 3 ? b->words[j + 2] : 0);
            j += k;
        }
    }
    MC_NOINLINE void assemblyFunction(Symbol f) {
        DEV a64::Block *b = &scratch->assembly;
        i = f.begin + 1;
        uint error = a64::templateText(b, src, ts, i);
        if (error) { fail(error); return; }
        b->count = b->outputs = b->destinations = b->hidden = 0;
        b->clobbers = (1u << 18) - 1; // x0..17 only, no nonvolatile registers
        a64::Reader reader = {b, src, ts, f.owner, 0, 0, true};
        error = reader.assemble();
        if (!error && (!b->length || b->words[b->length - 1] != 0xd65f03c0u)) error = BadAsmDefinition;
        if (error) { result.diag = issue(ts[f.begin + 1], error); return; }
        assemblyWords(b);
    }

    MC_NOINLINE void beginAssembly(REF AsmState &state) {
        ++i; // asm
        DEV a64::Block *b = &scratch->assembly;
        b->count = b->outputs = b->clobbers = b->destinations = b->hidden = 0;
        uint seen = 0;
        while (kind() == Volatile || kind() == Inline || kind() == Goto) {
            uint flag = kind() == Volatile ? 1 : kind() == Inline ? 2 : 4;
            if (seen & flag) { fail(BadAsm); return; }
            seen |= flag;
            ++i;
        }
        if (!require('(')) return;
        if ((seen & 4) && (unevaluated || tentativeSizes)) { fail(StmtExprContext); return; }
        state.flags = seen;
        state.start = i;
        uint error = a64::templateText(b, src, ts, i);
        if (error) { fail(error); return; }
        state.extended = kind() == ':';
    }

    // Consume each list until we need a C expression. Return to clauseItem
    // for those expressions so the Metal translator can share its parser.
    MC_NOINLINE bool nextAssembly(REF AsmState &state) {
        DEV a64::Block *b = &scratch->assembly;
        while (!result.diag.error) {
            if (!state.field || !take(',')) {
                if (state.field == 3 || !take(':')) break;
                ++state.field;
                if (kind() == ':' || kind() == ')') continue;
            }
            if (state.field != 3) {
                if (assemblyOperand(b, state.field == 1)) return true;
                continue;
            }
            Token t = ts[i];
            if (t.kind != StringToken || t.numberType || src[t.pos + 1 + t.value] != '"' ||
                !a64::clobber(b, src + t.pos + 1, t.value)) {
                fail(BadAsmClobber);
                return false;
            }
            ++i;
        }
        return false;
    }
    MC_NOINLINE void endAssembly(AsmState state) {
        DEV a64::Block *b = &scratch->assembly;
        uint start = state.start, cursor = state.cursor;
        if (state.flags & 4) {
            if (!take(':')) { fail(BadAsm); return; }
            do {
                if (kind() != Ident || a64::named(b, src, ts, src + ts[i].pos, ts[i].value) != None) {
                    fail(BadAsmOperand);
                    return;
                }
                if (b->count + b->destinations == a64::MaxOperands) { fail(AsmLimit); return; }
                b->operands[b->count + b->destinations++].name = i++;
            } while (take(','));
        }
        if (!require(')')) return;
        if (!a64::allocate(b)) { result.diag = issue(ts[start], AsmLimit); return; }
        a64::Reader reader = {b, src, ts, 0, 0, uint(state.extended), false};
        uint error = reader.assemble();
        if (error) { result.diag = issue(ts[start], error); return; }
        if (!b->calls && (b->clobbers & (1u << 30))) {
            result.diag = issue(ts[start], BadAsmClobber);
            return;
        }

        // All C operands have been evaluated, so calls can no longer
        // overwrite the register bank before the template runs.
        if (cursor || (b->clobbers & 255)) result.addressed = 1;
        for (uint j = 0; j < b->count; ++j) {
            a64::Operand op = b->operands[j];
            if (op.read) emit(AsmInput, op.reg, op.slot);
        }
        uint preserved = b->clobbers & 0x1ff87f00u; // x8..14 and x19..28
        if (b->calls) preserved |= 0x7f00u; // a C callee may overwrite live operand addresses
        if (preserved) emit(AsmSave, preserved);
        assemblyWords(b);
        if (b->destinations) emit(AsmEdges, b->destinations);
        if (preserved) emit(AsmRestore, preserved);
        if (b->destinations) {
            if (cursor == MaxValues - heldValues) { fail(DeepNesting); return; }
            emit(AsmOutput, 16, cursor);
            if (heldValues + cursor + 1 > result.temps) result.temps = heldValues + cursor + 1;
        }
        // Capture every result, including NZCV outputs, before conversions
        // and stores can change flags or use scratch registers.
        for (uint j = 0; j < b->outputs; ++j) {
            a64::Operand op = b->operands[j];
            if (op.kind != a64::Mem)
                emit(op.kind == a64::Flag ? AsmFlag : AsmOutput, op.reg, op.slot, wideType(op.type));
        }
        for (uint j = 0; j < b->outputs; ++j) {
            a64::Operand op = b->operands[j];
            if (op.kind == a64::Mem) continue;
            depth = op.slot + 1;
            scratch->values[op.slot] = Expr{booleanType(op.type) ? uint(IntType) : op.type, None, 0};
            writeValue(op.type, op.place, false);
        }
        // Rejoin ordinary C control flow after restoring registers and
        // writing the outputs on every path. Reuse goto's VLA scope check.
        for (uint j = 0; j < b->destinations; ++j) {
            uint skip = emit(AsmSkip, 0, cursor, j + 1);
            if (allocation != None) emit(NoOp);
            gotos = emit(Jump, gotos, b->operands[b->count + j].name, allocation);
            patch(skip);
        }
    }

    // A completed child statement can finish several enclosing constructs.
    // Resolve else before unwinding the nearest unmatched if.
    MC_NOINLINE void finish() {
        while (frames && !result.diag.error) {
            Frame frame = scratch->frames[frames - 1];
            if (frame.kind == '{' || frame.kind == EnterExpr) return;
            if (frame.kind == Do) {
                if (kind() != While) { fail(ExpectedWhile); return; }
                // The complete body (including any else arm) precedes the
                // test. Resume in the shared expression loop on the next turn.
                patchList(frame.branch);
                scratch->frames[frames - 1].branch = None;
                scratch->frames[frames - 1].kind = DoTest;
                return;
            }
            if (frame.kind == If && take(Else)) {
                DEV Frame &outer = scratch->frames[frames - 1];
                outer.kind = Else;
                outer.branch = emit(Jump);
                patch(frame.branch);
                return;
            }
            if (frame.kind == While || frame.kind == For) {
                uint first = frame.kind == For ? frame.caseEnd : frame.again;
                emit(Jump, frame.again, LoopBack | first, frame.branch);
            }
            if (frame.kind == Switch) finishSwitch(frame);
            else if (frame.branch != None) patch(frame.branch);
            if (result.diag.error) return;
            patchList(frame.breaks);
            leave(frame);
            --frames;
        }
    }
    // A label occupies one zero-width IR operation. The bucket chains and
    // pending jumps live in those same IR slots, local to this function.
    uint labelAt(uint name, uint hash) const {
        if (hasLabels)
            for (uint at = scratch->labels[hash]; at != None; at = ir[at].slot)
                if (sameName(src, ts[ir[at].arg], ts[name])) return at;
        return None;
    }
    void label(bool inBlock) {
        uint hash = bucket(src, ts[i], LabelBuckets);
        if (labelAt(i, hash) != None) { fail(DuplicateLabel); return; }
        if (!hasLabels) {
            for (uint j = 0; j < LabelBuckets; ++j) scratch->labels[j] = None;
            hasLabels = 1;
        }
        scratch->labels[hash] = emit(NoOp, i, scratch->labels[hash], allocation);
        i += 2;
        // C23 allows a label as a complete block item. Outside a block,
        // an if or loop body still needs a statement.
        if (inBlock && records->version >= C23) return;
        if (kind() == '}' || kind() == End || kind() == Static || kind() == Extern || kind() == Typedef || kind() == AutoType || automaticWord(kind()) ||
            (startsType(i) && !(kind() == Ident && ts[i + 1].kind == ':'))) fail(BadStatement);
    }
    // The token's initializer slot is free until the next dispatch. Its
    // link works even if sizeof later discards the expression's IR.
    void useLabel(uint token, uint owner) {
        initials[token] = Initial{labelUses, owner, result.ops, 0, 0};
        labelUses = token;
    }
    void indirectGoto() {
        if (queries) resolveQueries(i);
        if (result.diag.error) return;
        // Every address-taken label might be selected. Its allocation
        // scope must enclose every source of an indirect jump. Links run
        // backwards in IR order, so the two chains can be merged in place.
        if (!indirectSite) {
            indirectSite = i - 1;
            commonScope = allocation;
        } else {
            uint other = allocation;
            while (commonScope != other) {
                if (commonScope == None || other == None) { commonScope = None; break; }
                if (other > commonScope) other = ir[other].pc;
                else commonScope = ir[commonScope].pc;
            }
        }
        expression(0, ValueExpr);
        if (result.diag.error) return;
        if (!pointer(typeAt(0)) || functionPointer(typeAt(0))) { fail(BadLabelPointer); return; }
        emit(IndirectJump);
    }
    MC_NOINLINE void resolveAddresses() {
        if (indirectSite && labelUses == None) { i = indirectSite; fail(MissingLabelAddress); return; }
        while (labelUses != None) {
            uint token = labelUses, name = token + 1;
            DEV Initial &use = initials[token];
            labelUses = use.value;
            uint at = labelAt(name, bucket(src, ts[name], LabelBuckets));
            if (at == None) { result.diag = issue(ts[name], UnknownLabelAddress); continue; }
            if (indirectSite) {
                uint target = ir[at].pc, source = commonScope;
                while (source != None && source != target) source = ir[source].pc;
                if (source != target) { result.diag = issue(ts[name], VariableJump); continue; }
            }
            ir[at].kind = LabelTarget;
            if (use.target != None) use.value = at;
            else if (use.offset < result.ops && ir[use.offset].kind == LabelAddress && ir[use.offset].arg == token)
                ir[use.offset].arg = at;
        }
        // Ordinary gotos and lookup chains no longer need the spelling.
        // Give each destination its own stack restoration, including
        // fallthrough and jumps out of a deeper VLA scope.
        if (!hasLabels) return;
        for (uint h = 0; h < LabelBuckets; ++h)
            for (uint at = scratch->labels[h]; at != None; at = ir[at].slot)
                if (ir[at].kind == LabelTarget) ir[at].arg = restoreSlot(ir[at].pc);
    }
    void resolveLabels() {
        // Visit in reverse source order and retain the first missing label.
        while (gotos != None) {
            uint at = gotos;
            DEV Op &jump = ir[at];
            gotos = jump.arg;
            uint name = jump.slot;
            jump.arg = labelAt(name, bucket(src, ts[name], LabelBuckets));
            if (jump.arg == None) { result.diag = issue(ts[name], UnknownLabel); continue; }
            uint target = ir[jump.arg].pc, source = jump.pc;
            if (target == source) continue;
            // A jump can only stay within or leave a chain of allocations.
            // Equal nesting depths alone cannot distinguish sibling blocks.
            while (source != None && source != target) source = ir[source].pc;
            if (source != target) result.diag = issue(ts[name], VariableJump);
            else if (restoreSlot(jump.pc) != restoreSlot(target))
                ir[at - 1] = Op{RestoreStack, restoreSlot(target), 0, 0};
        }
    }
    // Pause at the compound statement's opening brace. It is a scope
    // barrier for goto and case, even when it allocates no variable array.
    void statementClause(uint k, bool inBlock, uint type) {
        clauses(k, inBlock, type);
        if (result.diag.error) return;
        if (paused) {
            paused = false;
            enter(EnterExpr);
            if (result.diag.error) return;
            DEV Frame &group = scratch->frames[frames - 1];
            group.selector = VoidType;
            group.caseEnd = callFloor;
            if (controlStatement(k) || k == DoTest) group.branch = 0;
            variableScope();
        } else if (!controlStatement(k) && k != Case && k != Default) finish();
    }
    void parse(Symbol f) {
        result.locals = f.arity;
        gotos = allocation = None;
        namedArgs = f.paramList == VariadicList ? f.arity : None;
        nameBytes = ts[f.name].value + 1;
        if (f.identifierList) {
            // The opening parenthesis cannot match any name. Leave
            // as-yet undeclared slots invisible to bound expressions.
            while (live < f.arity) scratch->locals[live++] = Local{f.identifierList - 1, 0, None, 0, None, 0};
        }
        for (uint rank = 0; rank < f.arity; ++rank) {
            uint j = f.identifierList ? ts[f.identifierList + 2 * rank].high : rank;
            uint type = f.types[j];
            if (f.identifierList) {
                uint local = ts[f.identifierList + 2 * j].numberType;
                if (local) {
                    // The caller supplied int or double. Convert it
                    // once before exposing the declared local object.
                    i = f.params[j];
                    push(Load, j | (type << 8), type);
                    writeValue(local, j, false);
                    --depth;
                    if (result.diag.error) return;
                    type = local;
                }
            }
            uint param = f.params[j];
            if (f.boundParams & (1u << j)) {
                if (ts[param].kind == '[') { i = param; param = 0; }
                else i = skipAnnotations(ts, param + 1);
                while (ts[i].kind == ')') ++i;
                if (!ts[i].high) {
                    ++i; // skip the outer bracket of an adjusted array
                    parameterQualifiers(ts, i);
                    if (!take(']')) runtimeBound();
                    if (result.diag.error) return;
                }
                if (variableRows(records, type)) type = parameterType(type, false);
                if (result.diag.error) return;
            }
            // Keep every ABI slot, including unnamed parameters. The
            // opening brace cannot match an identifier in a name lookup.
            scratch->locals[j] = Local{param ? param : f.begin, type, None, 0, None,
                                       (f.registerParams >> j) & 1};
            if (!f.identifierList) ++live;
        }
        i = f.begin + 1;
        enter('{');
        while (frames && !result.diag.error) {
            uint parent = scratch->frames[frames - 1].kind;
            bool inBlock = parent == '{' || parent == EnterExpr;
            if (resuming) {
                statementClause(ir[limit].kind, inBlock, f.type);
                continue;
            }
            if (kind() == PackPragma) { i += 4; continue; }
            if (kind() == Attribute && ts[i].high) {
                if (ts[i].value & FallThrough) {
                    // A nested compound can end before the next label.
                    // Do not leave a loop or the enclosing switch. The
                    // label parser checks the jump into its own scope.
                    uint end = ts[i].high + 1, next = end, scope = frames;
                    while (ts[next].kind == '}' && scope && scratch->frames[scope - 1].kind == '{') {
                        --scope;
                        ++next;
                    }
                    if (!inBlock || !scope || scratch->frames[scope - 1].kind != '{' ||
                        (ts[next].kind != Case && ts[next].kind != Default)) {
                        fail(BadAttribute);
                        return;
                    }
                    i = end;
                    continue;
                }
                uint next = skipAnnotations(ts, i);
                uint after = ts[next].kind;
                if (after == Typedef || after == Auto || after == Enum ||
                    (after == Ident && ts[next + 1].kind == ':')) i = next;
            }
            if (trace && !unevaluated) {
                // Consecutive braces, labels and other statements that
                // emit no ops share the start of the next statement.
                if (result.rows && trace[result.rows].pc == result.ops) --result.rows;
                if (++result.rows >= f.end - codeStart(f)) { fail(Capacity); return; }
                trace[result.rows] = LineRow{result.ops, ts[i].pos, 0, 0};
            }
            uint k = parent == DoTest ? DoTest : kind();
            // Label and goto links point into IR. Never retain links to a
            // range that sizeof or a generic selection may roll back.
            if ((unevaluated || tentativeSizes) && (k == Goto ||
                (k == Ident && ts[i + 1].kind == ':'))) { fail(StmtExprContext); return; }
            if (k == StaticAssert) {
                if (!inBlock) { fail(BadStatement); return; }
                staticAssertion();
                continue;
            }
            if (k == Ident && ts[i + 1].kind == ':') { label(inBlock); continue; }
            if (take('{')) { enter('{'); continue; }
            if (take('}')) {
                if (!inBlock) { fail(BadStatement); return; }
                --frames;
                if (frames) leave(scratch->frames[frames]);
                if (parent == EnterExpr) {
                    if (!require(')')) return;
                    yieldedType = scratch->frames[frames].selector;
                    callFloor = scratch->frames[frames].caseEnd;
                    resuming = true;
                    continue;
                }
            } else if (take(Goto)) {
                if (records->gnu && take('*')) indirectGoto();
                else {
                    if (kind() != Ident) { fail(ExpectedName); return; }
                    if (allocation != None) emit(NoOp); // reserved for a possible restore
                    gotos = emit(Jump, gotos, i++, allocation);
                }
                if (!require(';')) return;
            } else if (k == Break || k == Continue) {
                controlExit(k);
            } else if (!take(';')) {
                if (k == Else || k == End || (!inBlock && startsType(i))) { fail(BadStatement); return; }
                uint spec = i + uint(k == Static || k == Extern || automaticWord(k));
                spec = skipQualifiers(ts, spec + uint(ts[spec].kind == ThreadSpec));
                if (k == Typedef || ((ts[spec].kind == Enum || recordWord(ts[spec].kind)) &&
                                      ts[spec].high > spec + 2)) {
                    if (!inBlock) { fail(BadStatement); return; }
                    localBindings(spec, k == Typedef ? ts[i].value : ts[spec].high);
                    if (result.diag.error) return;
                }
                if (k == Typedef) {
                    uint end = ts[i].value;
                    if (ts[i].high) instantiateAliases(end);
                    i = end + 1;
                }
                else {
                    statementClause(k, inBlock, f.type);
                    continue;
                }
            }
            finish();
        }
        if (i != f.end) fail(BadBrace);
        if (!result.diag.error) resolveLabels();
        if (!result.diag.error && (labelUses != None || indirectSite)) resolveAddresses();
        emit(RetZero);
    }
};

inline void parseFunction(DEV const Unit *u, DEV const uchar *s, DEV Token *t,
                          DEV Symbol *fs, DEV const uint *table, DEV Scratch *scratch,
                          DEV Op *ir, DEV Body *bodies, DEV Initial *initials, DEV const Records *records,
                          DEV LineRow *trace, uint id, bool jumpTables) {
    Parser p = {};
    p.jumpTables = jumpTables;
    if (fs[id].begin || (!id && u->prototypes)) {
        p.allowPointerSign = u->allowPointerSign;
        p.src = s;
        p.ts = t;
        if (records->typeQueries) p.queries = t;
        p.fs = fs;
        p.records = records;
        p.table = table;
        p.scratch = scratch;
        p.slots = tableSize(u->symbolCapacity);
        p.initials = initials;
        // File prototypes cannot overlap a definition. The unused tail
        // beyond all body reservations belongs to this worker alone.
        if (!id && u->prototypes) {
            p.ir = ir + u->irCapacity;
            p.limit = irBound(u->tokens, functionLimit(u->size)) - u->irCapacity;
            for (uint at = u->prototypes; at; at = initials[at].target) {
                p.checkPrototype(at, false);
                if (p.result.diag.error) { bodies[id] = p.result; return; }
            }
        }
    }
    if (fs[id].begin) {
        Symbol f = fs[id];
        p.ir = ir + f.irBase;
        if (u->debugBudget) p.trace = trace + codeStart(f);
        p.limit = irLimit(f);
        if (f.attrs.flags & AssemblyBody) p.assemblyFunction(f);
        else p.parse(f);
    }
    bodies[id] = p.result;
}

inline void evaluateInitializer(DEV const Unit *u, DEV const uchar *s, DEV const Token *t,
                                DEV Symbol *fs, DEV const uint *table, DEV Scratch *scratch,
                                DEV Body *bodies, DEV Initial *initials, DEV const Records *records, uint id) {
    Symbol f = fs[id];
    if (!f.init || bodies[id].diag.error || (f.block && bodies[f.owner].diag.error)) return;
    Parser p = {};
    p.allowPointerSign = u->allowPointerSign;
    p.src = s;
    p.ts = t;
    p.fs = fs;
    p.records = records;
    p.table = table;
    p.scratch = scratch;
    p.slots = tableSize(u->symbolCapacity);
    p.initials = initials;
    // Input bindings at the identifier offsets are consumed before the
    // compact initializer records starting at the declaration name reach them.
    p.staticInitializer(f);
    bodies[id].diag = p.result.diag;
    bodies[id].initialCount = p.result.initialCount;
    bodies[id].functionName = p.result.functionName;
}
} // namespace mc
