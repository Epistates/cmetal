#pragma once
#include "parser.h"
#include "arm_fields.h"

namespace mc {

// Target selection runs on the worker that owns a function's IR. Keep
// indices intact: a removed op emits no words and retains its branch PC.
enum : uint { MaxLeafArgs = 4, MaxLeafOps = 8 };
enum : uint {
    AluImmediate = 1024, ScaledAdd, CompareImmediate, CompareFlags, RegisterUpdate,
    MoveTemp, InlineSequence, TestBit, TailCall, TailExit,
    Reachable = 1u << 30, BlockEntry = 1u << 31
};

inline bool testJump(uint k) {
    return k == JumpZero || k == JumpNonzero || k == JumpZero64 || k == JumpNonzero64;
}
// Table slots encode unconditional B instructions. The reachability pass
// also follows the next slot to account for every possible index.
inline bool plainBranch(uint k) { return k == Jump || k == TableSlot; }
inline bool branch(uint k) {
    return plainBranch(k) || testJump(k) || k == TestBit || k == Match32 || k == Match64 ||
           k == MatchRange32 || k == MatchRange64 || k == JumpCondition || k == AsmSkip;
}

// A64 encodes inverse conditions in pairs. For unordered FP operands
// FCMP sets C and V, so only != should take its true branch.
inline uint conditionCode(uint k, uint t) {
    bool fp = floating(t), u = !fp && (unsignedInteger(t) || t == Pointer);
    switch (k) {
        case Ne: case ToBool: return 1;
        case Ge: return u ? 2 : 10;
        case '<': return fp ? 4 : u ? 3 : 11;
        case '>': return u ? 8 : 12;
        case Le: return u || fp ? 9 : 13;
        default: return 0;
    }
}

inline U64 extendWord(uint low, bool zeroExtend) {
    U64 sign = !zeroExtend && (low >> 31) ? ~U64(0) << 32 : 0;
    return sign | low;
}

// Turn a constant right operand into the opcode with its immediate fields.
// Lowering supplies the registers only after it knows the spill positions.
inline bool selectImmediate(REF Op &op, U64 value) {
    uint k = op.kind;
    bool wide = wideType(op.arg);
    if (k == OffsetPlus || k == OffsetMinus) {
        if ((op.arg & 1) || dynamicSize(op.pc)) return false; // need a constant index and stride
        if (!(op.arg & 2)) value = extendWord(uint(value), op.arg & 4);
        value *= op.pc;
        if (k == OffsetPlus && value <= 32760 && addField(value) == None) {
            // A scaled load can use a larger displacement than ADD.
            op = Op{FieldAddress, uint(value), op.slot, 0};
            return true;
        }
        wide = true;
        k = k == OffsetPlus ? '+' : '-';
    } else if (floating(op.arg)) return false;
    if (!wide) value = uint(value);
    uint sf = wide ? 0x80000000u : 0, width = wide ? 64 : 32;
    uint inst, bit = 0;
    if (k == '+' || k == '-' || comparison(k)) {
        uint field = addField(value);
        bool negative = field == None;
        if (negative) field = addField(wide ? -value : uint(-value));
        if (field == None) return false;
        if (comparison(k)) {
            uint cmp = negative ? 0x3100001fu : 0x7100001fu; // cmn or cmp
            op = Op{CompareImmediate, sf | cmp | field, op.slot, conditionCode(k, op.arg)};
            return true;
        }
        inst = ((k == '-') != negative ? 0x51000000u : 0x11000000u) | field;
    } else {
        bool power = value && !(value & (value - 1));
        if (power && (k == '*' || (k == '/' && unsignedInteger(op.arg)))) {
            value = 63 - leadingZeros(value);
            k = k == '*' ? Shl : Shr;
        } else if (k == '*') {
            // ADD/SUB shifted register computes x * (1 +/- 2^k) with
            // a single instruction. Subtract modulo the operand width.
            U64 delta = wide ? value - 1 : uint(value - 1);
            bool subtract = (delta & (delta - 1)) != 0;
            if (subtract) delta = wide ? 1 - value : uint(1 - value);
            if (!delta || (delta & (delta - 1))) return false;
            inst = subtract ? 0x4b000000u : 0x0b000000u;
            op = Op{ScaledAdd, sf | inst | ((63 - leadingZeros(delta)) << 10), op.slot, 0};
            return true;
        } else if (power && k == '%' && unsignedInteger(op.arg)) {
            --value;
            k = '&';
        }
        if (k == Shl || k == Shr) {
            if (value >= width) return false;
            uint shift = uint(value);
            bool logical = k == Shl || unsignedInteger(op.arg);
            inst = (logical ? 0x53000000u : 0x13000000u) | (wide ? 1u << 22 : 0);
            uint immr = k == Shl ? (0u - shift) & (width - 1) : shift;
            uint imms = width - 1 - (k == Shl ? shift : 0);
            inst |= (immr << 16) | (imms << 10); // ubfm / sbfm
        } else if (k == '&' || k == '|' || k == '^') {
            uint field = logicalMask(value, width);
            if (field == None) return false;
            inst = (k == '&' ? 0x12000000u : k == '|' ? 0x32000000u : 0x52000000u) | field;
            // Keep the one-based bit number for a following zero test.
            // Check the full mask, since a repeated single bit also
            // encodes a one-bit run in the logical immediate field.
            if (k == '&' && value && !(value & (value - 1))) bit = 64 - leadingZeros(value);
        } else return false;
    }
    op = Op{AluImmediate, sf | inst, op.slot, bit};
    return true;
}

inline bool foldLiteral(Op literal, REF Op &op) {
    U64 bits = literal.arg | (U64(literal.pc) << 32);
    if (literal.slot == op.slot + 1) return selectImmediate(op, bits);
    if (literal.slot != op.slot) return false;
    if (op.kind == Extend) bits = extendWord(uint(bits), op.arg);
    else if ((op.kind == Neg || op.kind == '~') && op.arg <= 1) {
        bits = op.kind == Neg ? -bits : ~bits;
        if (!op.arg) bits = uint(bits);
    } else return false;
    op = Op{Literal, uint(bits), op.slot, uint(bits >> 32)};
    return true;
}

// TBZ/TBNZ split the bit number between bit 31 and bits 23..19.
// The register and signed word displacement are supplied at lowering.
inline uint bitBranch(uint bit, bool nonzero) {
    return 0x36000000u | (uint(nonzero) << 24) | ((bit & 32) << 26) | ((bit & 31) << 19);
}

inline void fuseTest(DEV Op &prior, REF Op &op) {
    // A short-circuit jump keeps its tested value live on one edge.
    if (op.pc || prior.slot != op.slot) return;
    bool zero = op.kind == JumpZero || op.kind == JumpZero64;
    uint cc;
    if (comparison(prior.kind)) {
        cc = conditionCode(prior.kind, prior.arg);
        prior.kind = CompareFlags;
    } else if (prior.kind == CompareImmediate) {
        cc = prior.pc;
        bool againstZero = (prior.arg & 0x7fffffffu) == 0x7100001fu;
        if (againstZero && (cc == 10 || cc == 11)) {
            // Signed x >= 0 and x < 0 test just the sign bit.
            op.kind = TestBit;
            op.pc = bitBranch(prior.arg >> 31 ? 63 : 31, (cc == 11) != zero);
            prior.kind = NoOp;
            return;
        }
        if (againstZero && cc <= 1) {
            bool wide = prior.arg >> 31;
            prior.kind = NoOp;
            op.kind = (zero == (cc == 1)) ? (wide ? JumpZero64 : JumpZero)
                                         : (wide ? JumpNonzero64 : JumpNonzero);
            return;
        }
        prior.pc = None;
    } else if ((prior.kind == '!' || prior.kind == ToBool) && prior.arg <= 1) {
        bool wide = prior.arg;
        op.kind = (zero == (prior.kind == ToBool)) ? (wide ? JumpZero64 : JumpZero)
                                                  : (wide ? JumpNonzero64 : JumpNonzero);
        prior.kind = NoOp;
        return;
    } else return;
    op.kind = JumpCondition;
    op.slot = cc ^ uint(zero);
}

inline void mergeAddress(DEV Op &prior, REF Op &op) {
    // LDAR takes an unscaled base register with no offset field.
    if (prior.slot != op.slot || (op.kind == ReadMemory && isAtomic(op.arg))) return;
    uint offset;
    if (prior.kind == FieldAddress) offset = prior.arg;
    else if (prior.kind == AluImmediate && (prior.arg & 0xff800000u) == 0x91000000u) {
        offset = (prior.arg >> 10) & 4095;
        if (prior.arg & (1u << 22)) offset <<= 12;
    } else return;
    if (op.kind == FieldAddress) {
        if (op.arg > None - offset || addField(op.arg + offset) == None) return;
        op.arg += offset;
    } else {
        // A load copied from an inline expression may already have
        // its own displacement relative to the pointer argument.
        if (op.pc > None - offset) return;
        offset += op.pc;
        uint width = 1u << widthShift(op.arg);
        if (offset % width || offset / width > 4095) return;
        op.pc = offset;
    }
    prior.kind = NoOp;
}

inline void markEntries(DEV Op *ir, uint count) {
    // A join may obtain its operand from either predecessor. Never merge
    // an operation at a block entry with the one preceding it in memory.
    for (uint j = 0; j < count; ++j) {
        Op op = ir[j];
        if (branch(op.kind & ~BlockEntry)) ir[op.arg].kind |= BlockEntry;
        if ((op.kind & ~BlockEntry) == LabelTarget) ir[j].kind |= BlockEntry;
    }
}

// A branch into the test can supply a different operand, so leave joins
// alone. A taken short-circuit edge also supplies the result of && or ||.
inline uint constantTests(DEV Op *ir, uint count, DEV uint *work) {
    markEntries(ir, count);
    uint roots = 1;
    work[0] = 0;
    for (uint j = 0; j < count; ++j) {
        DEV Op &op = ir[j];
        if (j && (op.kind & ~BlockEntry) == LabelTarget) {
            // A dispatch table can transfer control here even if the
            // preceding statement is unreachable from function entry.
            op.kind = LabelTarget | Reachable;
            work[roots++] = j;
            continue;
        }
        if (!j || (op.kind & BlockEntry)) {
            op.kind &= ~BlockEntry;
            continue;
        }
        DEV Op &prior = ir[j - 1];
        if (prior.kind != Literal || prior.slot != op.slot) continue;
        if (op.kind == ToBool || op.kind == '!') {
            U64 value = prior.arg | (U64(prior.pc) << 32);
            if (!op.arg) value = uint(value);
            else if (op.arg != 1) value &= ~signBit(op.arg);
            op = Op{Literal, uint((value != 0) == (op.kind == ToBool)), op.slot, 0};
            prior.kind = NoOp;
        } else if (testJump(op.kind)) {
            bool wide = op.kind == JumpZero64 || op.kind == JumpNonzero64;
            bool nonzero = prior.arg || (wide && prior.pc);
            bool taken = nonzero == (op.kind == JumpNonzero || op.kind == JumpNonzero64);
            if (!op.pc || !taken) prior.kind = NoOp;
            op.kind = taken ? Jump : NoOp;
            if (taken && op.arg < j) op.slot = LoopBack | op.arg; // do ... while (1)
        }
    }
    return roots;
}

// Even at -O0 a disabled library behind if (0) must not create imports.
// A goto or switch may enter the middle of an otherwise dead statement.
// codeBound >= irBound, so the worker can use the unfilled code buffer
// as a work list. Each operation joins it at most once.
MC_NOINLINE inline void pruneUnreachable(DEV Op *ir, REF Body &body, DEV uint *work) {
    uint n = body.ops;
    uint count = constantTests(ir, n, work);
    ir[0].kind |= Reachable;
    for (uint cursor = 0; cursor < count; ++cursor) {
        uint at = work[cursor];
        Op op = ir[at];
        uint k = op.kind & ~Reachable;
        if (branch(k) && !(ir[op.arg].kind & Reachable)) {
            ir[op.arg].kind |= Reachable;
            work[count++] = op.arg;
        }
        if (k == Jump || k == IndirectJump || k == Ret || k == RetVoid || k == RetZero) continue;
        if (at + 1 < n && !(ir[at + 1].kind & Reachable)) {
            ir[at + 1].kind |= Reachable;
            work[count++] = at + 1;
        }
    }
    // Store the IR index of each reachable reference. The file pass
    // can then distinguish a direct call from an address or assembly.
    body.calls = body.literals = body.literalBytes = body.references = 0;
    // A call in a nested expression can need additional slots if it
    // gets inlined. Keep its enclosing depth in the high reference byte.
    static_assert(3 * MaxBody + 4 < (1u << 24) && MaxValues <= 255, "reference fields");
    uint held = 0;
    for (uint j = 0; j < n; ++j) {
        DEV Op &op = ir[j];
        uint kind = op.kind & ~Reachable;
        if (kind == EnterExpr || kind == ExitExpr) held = op.slot + (kind == EnterExpr ? op.arg : 0);
        if (!(op.kind & Reachable)) {
            // The linear emitter still needs to cross both sides of a
            // nested expression when a return or goto removes its exit.
            if (op.kind == EnterExpr || op.kind == ExitExpr)
                op = Op{TempOffset, op.slot + (op.kind == EnterExpr ? op.arg : 0), 0, 0};
            else op.kind = NoOp;
            continue;
        }
        op.kind &= ~Reachable;
        if (op.kind == Invoke || op.kind == InvokeDiscard || op.kind == AsmCall) {
            ++body.calls;
            if (!(op.arg & IndirectCall)) work[body.references++] = j | (held << 24);
        } else if (op.kind == PairCall) ++body.calls;
        else if (op.kind == GlobalAddress || op.kind == ThreadAddress) {
            if (op.kind == ThreadAddress) ++body.calls;
            work[body.references++] = j;
        }
        if (op.kind == StringAddress && op.arg != FunctionNameTarget) {
            ++body.literals;
            body.literalBytes += op.pc;
        }
    }
}

inline void markDefinition(DEV const Symbol *fs, DEV Body *bodies, DEV uint *queue,
                           REF uint &tail, uint id) {
    if (!bodies[id].used && definedHere(fs[id])) {
        bodies[id].used = 1;
        queue[tail++] = id;
    }
}

// Only internal control flow can move. Static label fixups and the debug
// row table also refer to original indices and stay on the fixed layout.
inline bool pinnedOperation(uint kind) {
    return kind == LabelTarget || kind == LabelAddress || kind == IndirectJump;
}

inline void retarget(REF Op &op, DEV const uint *positions) {
    if (branch(op.kind)) op.arg = positions[op.arg];
    if (op.kind == Jump && (op.slot & LoopBack))
        op.slot = LoopBack | positions[op.slot & ~LoopBack];
}

// Reorder whole ranges without rescanning nested loops. Index n is
// the list sentinel. The unfilled code slice has room for 2*(n+1)
// words for every non-assembly function, even at the IR bound.
struct LoopOrder {
    DEV uint *next, *prev;
    void link(uint left, uint right) {
        next[left] = right;
        prev[right] = left;
    }
};

MC_NOINLINE inline void layoutLoops(DEV Op *ir, uint n, DEV uint *work) {
    bool change = false;
    for (uint j = 0; j < n; ++j) {
        Op op = ir[j];
        if (pinnedOperation(op.kind)) return;
        if (op.kind == Jump && (op.slot & LoopBack)) change = true;
    }
    if (!change) return;
    LoopOrder order = {work, work + n + 1};
    for (uint j = 0; j < n; ++j) order.link(j, j + 1);
    order.link(n, 0);
    // The parser closes inner loops first. Use current neighbors for
    // each splice since either adjacent statement may already have moved.
    for (uint j = 0; j < n; ++j) {
        Op op = ir[j];
        if (op.kind != Jump || !(op.slot & LoopBack)) continue;
        uint test = op.slot & ~LoopBack, step = op.arg, back = j;
        if (step > test) {
            // A for loop starts as test, jump over step, step, jump to
            // test, body, jump to step. Put the body before the step.
            uint skip = step - 1;
            back = ir[skip].arg - 1;
            uint beginStep = order.next[skip], after = order.next[j];
            order.link(skip, order.next[back]);
            order.link(j, beginStep);
            order.link(back, after);
            ir[skip].kind = ir[j].kind = NoOp;
            ir[back].slot = op.slot;
        }
        if (op.pc == None) continue; // for (;;) keeps its back edge
        // Move the jump to the entry and the test to the bottom. All
        // continues still name the original step or test. A loop with
        // an empty body branches directly back to its test.
        uint cond = op.pc, body = order.next[cond];
        uint last = order.prev[back], after = order.next[back];
        order.link(order.prev[test], back);
        if (body == back) order.link(back, test);
        else {
            order.link(back, body);
            order.link(last, test);
        }
        order.link(cond, after);
        ir[back] = Op{Jump, test, 0, 0};
        ir[cond].kind = ir[cond].kind == JumpZero ? JumpNonzero : JumpNonzero64;
        ir[cond].arg = body == back ? test : body;
    }
    DEV uint *positions = order.prev;
    uint at = order.next[n];
    for (uint j = 0; j < n; ++j) {
        positions[at] = j;
        at = order.next[at];
    }
    // Retarget before consuming the permutation one cycle at a time.
    for (uint j = 0; j < n; ++j) {
        Op op = ir[j];
        retarget(op, positions);
        ir[j] = op;
    }
    for (uint j = 0; j < n; ++j) {
        if (positions[j] == j) continue;
        Op carry = ir[j];
        at = j;
        do {
            uint dest = positions[at];
            positions[at] = at;
            Op prior = ir[dest];
            ir[dest] = carry;
            carry = prior;
            at = dest;
        } while (at != j);
    }
}

inline Op atCallSite(Op part, uint base) {
    part.slot += base;
    if (part.kind == MoveTemp) part.arg += base;
    return part;
}

// Materialize a short inline sequence before register selection when
// it fits. Keep the compact form for callers with external IR indices.
// A caller with references cannot own a shared leaf copy of its own.
MC_NOINLINE inline bool expandCalls(DEV Op *ir, REF Body &body, uint limit,
                                    DEV uint *positions, DEV const Op *module) {
    uint count = body.ops, size = count;
    for (uint j = 0; j < count; ++j) {
        Op op = ir[j];
        if (pinnedOperation(op.kind)) return false;
        positions[j] = j + size - count;
        if (op.kind == InlineSequence) size += op.pc - 1;
    }
    if (size == count) return true;
    if (size > limit) return false;
    for (uint n = count; n; ) {
        uint j = --n, dest = positions[j];
        Op op = ir[j];
        if (op.kind == InlineSequence) {
            for (uint k = 0; k < op.pc; ++k)
                ir[dest + k] = atCallSite(module[op.arg + k], op.slot);
        } else {
            retarget(op, positions);
            ir[dest] = op;
        }
    }
    body.ops = size;
    return true;
}

// Only a direct invocation can lose its edge. A function pointer,
// alias, initializer or assembly reference still needs the symbol.
// Imported sequences live beyond the file's working IR. The sorted
// directory keys each approved edge by target and caller. An unrelated
// call to a wrapper's target must not also expand the wrapper itself.
inline uint inlineEdge(uint target, uint caller) {
    static_assert(MaxSymbols <= 65536, "two file-local symbol IDs must fit in a word");
    return target * MaxSymbols + caller;
}

inline uint importSequence(DEV const Unit &u, DEV const Op *ir, uint edge, REF uint &start) {
    uint left = 0, right = u.importCount;
    while (left < right) {
        uint mid = (left + right) / 2;
        Op entry = ir[u.importBase + mid];
        if (entry.slot == edge) {
            start = u.importBase + entry.arg;
            return entry.pc;
        }
        if (entry.slot < edge) left = mid + 1;
        else right = mid;
    }
    return 0;
}

inline bool replaceCall(DEV Op &site, DEV Op *ir, DEV const Symbol *fs,
                        DEV Body *bodies, DEV Unit &u, uint caller, uint held) {
    if (site.kind != Invoke && site.kind != InvokeDiscard) return false;
    uint target = site.arg;
    DEV const Symbol &f = fs[target];
    uint start = 0, leaf = 0;
    if (f.begin && !f.inlineOnly) {
        leaf = bodies[target].leaf;
        start = f.irBase + bodies[target].ops;
    }
    // A one-instruction forwarding definition in this file can resolve
    // to an imported leaf too. Keep its original symbol and branch.
    bool imported = !leaf && u.importCount;
    if (imported) leaf = importSequence(u, ir, inlineEdge(target, caller), start);
    if (!leaf) return false;
    uint temps = held + site.slot + (leaf >> 8);
    if (temps > MaxValues) return false;
    if (temps > bodies[caller].temps) bodies[caller].temps = temps;
    --bodies[caller].calls;
    if (imported) ++u.importedCalls;
    if ((leaf & 255) == 1) site = atCallSite(ir[start], site.slot);
    else site = Op{InlineSequence, start, site.slot, leaf & 255};
    return true;
}

// File-scope reachability uses the unfilled Mach-O buffer as a queue
// with one entry at most per definition. No host readback is needed.
inline void reachDefinitions(DEV Unit &u, DEV const Symbol *fs, DEV Body *bodies,
                             DEV const Initial *initials, DEV const uint *code,
                             DEV uint *queue, DEV Op *ir, DEV LineRow *trace, bool optimize) {
    bool prune = optimize && (u.localCount || u.wholeProgram);
    uint tail = 0;
    for (uint i = 0; i < u.symbols; ++i) {
        Diagnostic d = bodies[i].diag;
        if (d.error && (!u.diag.error || d.pos < u.diag.pos)) u.diag = d;
        if (!prune) bodies[i].used = definedHere(fs[i]);
        else if (!fs[i].local || (fs[i].attrs.flags & (AttrUsed | AttrHook)) || fs[i].attrs.section)
            markDefinition(fs, bodies, queue, tail, i);
    }
    // Parse failures can leave unfinished reference lists. All bodies,
    // including private ones, must be checked before traversing the graph.
    if (!prune || u.diag.error) return;
    for (uint head = 0; head < tail; ++head) {
        uint i = queue[head];
        DEV const Symbol &f = fs[i];
        if (f.attrs.alias) markDefinition(fs, bodies, queue, tail, f.attrs.alias - 1);
        else if (f.storage) {
            for (uint j = 0; j < bodies[i].initialCount; ++j) {
                uint target = initials[f.initialBase + j].target;
                if (!(target & LiteralFlag)) markDefinition(fs, bodies, queue, tail, target);
            }
        } else {
            for (uint j = 0; j < bodies[i].references; ++j) {
                uint ref = code[f.codeBase + j], at = ref & 0xffffffu;
                DEV Op &site = ir[f.irBase + at];
                uint target = site.arg, pos = site.pc;
                DEV Body &caller = bodies[i];
                // Every direct call supplies at least two punctuation
                // tokens beyond the statement mark. Keep both source
                // positions until the instruction addresses are final.
                bool room = !trace || caller.rows + 1 + 2 * (caller.inlineCount + 1) <= f.end - codeStart(f);
                if (!room || !replaceCall(site, ir, fs, bodies, u, i, ref >> 24)) {
                    markDefinition(fs, bodies, queue, tail, target);
                    continue;
                }
                ++u.inlinedCalls;
                if (trace) {
                    uint end = f.end - 2 * caller.inlineCount;
                    trace[end - 1] = LineRow{at, trace[codeStart(fs[target]) + 1].file, 0, 0};
                    trace[end - 2] = LineRow{target, pos, 0, 0};
                    bodies[target].originInfo = 1;
                }
                ++caller.inlineCount;
            }
        }
    }
    for (uint i = 0; i < u.symbols; ++i) {
        if (bodies[i].used || !definedHere(fs[i])) continue;
        if (fs[i].storage) ++u.droppedObjects;
        else ++u.droppedFunctions;
    }
    u.definitions -= u.droppedFunctions;
    u.objects -= u.droppedObjects;
    u.localCount -= u.droppedFunctions + u.droppedObjects;
}

// Keep a short-vector result in v0 when the next instruction uses it
// directly. A join must still have a real address on every incoming edge.
inline uint vectorSelector(Op op) { return (op.arg >> 8) & 1023; }
inline uint forwardedOperand(Op op) { return op.arg >> 18; } // one-based
inline void forwardVector(DEV Op &prior, REF Op &op) {
    if ((op.kind == CopyRecord || op.kind == CopyKeep || op.kind == VectorStore) &&
        prior.slot == op.slot + 1) {
        prior.kind = op.kind == CopyKeep ? VectorSaveKeep : VectorSave;
        op.kind = NoOp;
    } else if (op.kind == Ret && !prior.slot) {
        prior.kind = VectorForward;
        op.arg = 1; // the ABI result is already in v0
    } else if (op.kind == VectorOp) {
        uint index = prior.slot - op.slot;
        if (index >= vectorArguments(vectorSelector(op))) return;
        prior.kind = VectorForward;
        op.arg |= (index + 1) << 18;
    }
}

MC_NOINLINE inline void optimizeFunction(DEV Op *ir, uint count) {
    markEntries(ir, count);
    for (uint j = 0; j < count; ++j) {
        Op op = ir[j];
        if (j && !(op.kind & BlockEntry)) {
            DEV Op &prior = ir[j - 1];
            if (prior.kind == Literal && foldLiteral(prior, op)) prior.kind = NoOp;
            else if (prior.kind == VectorOp) forwardVector(prior, op);
            else if (testJump(op.kind)) fuseTest(prior, op);
            else if (op.kind == ReadMemory || op.kind == FieldAddress) mergeAddress(prior, op);
        }
        op.kind &= ~BlockEntry;
        ir[j] = op;
    }
}

inline uint population(uint value) {
#ifdef __METAL_VERSION__
    return metal::popcount(value);
#else
    return uint(__builtin_popcount(value));
#endif
}

// Once instruction selection is complete, the upper bits of kind can
// name physical inputs and outputs for adjacent uses of a local. A zero
// field leaves its virtual slot (including any stack spill) unchanged.
enum : uint { OpcodeMask = 2047, LeftReg = 11, RightReg = 16, OutputReg = 21 };
inline bool pairInput(uint k) {
    return comparison(k) || k == CompareFlags || k == OffsetPlus || k == OffsetMinus ||
           k == Distance || k == '+' || k == '-' || k == '*' || k == '/' || k == '%' ||
           k == '&' || k == '|' || k == '^' || k == Shl || k == Shr;
}
inline bool singleInput(uint k) {
    return k == AluImmediate || k == ScaledAdd || k == CompareImmediate || k == FieldAddress || k == ReadMemory ||
           k == Extend || k == Narrow || k == Neg || k == '~' || k == '!' || k == ToBool || k == BitQuery;
}
inline bool redirectResult(uint k) {
    return k == Load || k == Literal || k == ArrayAddress || k == LocalAddress ||
           k == GlobalAddress || k == ThreadAddress || k == StringAddress || k == ArrayBytes ||
           k == ConvertReal || byteSwap(k) || singleInput(k) || (pairInput(k) && k != CompareFlags);
}

// A direct call already places its arguments in consecutive temporary
// slots. Record a short, straight-line sequence relative to that base.
// The parser owns this function's entire IR interval. Keep the copy
// beyond the live operations so a concurrent lowering worker can still
// emit the original function for an address taken elsewhere.
MC_NOINLINE inline uint prepareLeaf(DEV const Symbol &f, REF const Body &body, DEV Op *ir, bool defer) {
    if (f.attrs.flags || f.attrs.section || f.attrs.label || f.attrs.alias || f.paramList != FixedList ||
        f.arity > MaxLeafArgs || f.boundParams || f.identifierList || f.stride || isVoid(f.type) ||
        body.calls || body.literals || body.arrayBytes || body.rowSizes || body.dynamicArrays ||
        body.ops < 3 || ir[body.ops - 2].kind != Ret) return 0;
    for (uint i = 0; i < f.arity; ++i) {
        if (isVolatile(f.types[i]) || indirectValue(f.types[i])) return 0;
    }

    DEV Op *copy = ir + body.ops;
    // Skip slots vacated by constant propagation and dead stores. Even a
    // body that declared locals can be a leaf if none remain live.
    uint count = 0, space = irLimit(f) - body.ops;
    for (uint i = 0; i < body.ops - 2; ++i) {
        Op op = ir[i];
        uint k = op.kind;
        if (k == NoOp) continue;
        if (count == 16 || count + 1 >= space) return 0; // allow a trailing move
        if (k == Load) {
            if ((op.arg & 255) >= f.arity) return 0;
        } else if (k == ReadMemory) {
            if (isVolatile(op.arg)) return 0;
        } else if (!singleInput(k) && !pairInput(k) && k != Literal &&
                   k != ConvertReal && !byteSwap(k)) return 0;
        copy[count++] = op;
    }
    if (!count) return 0;
    // Keep constants and arithmetic separate for the caller's value
    // pass. Compact inlining at lower levels performs selection here.
    if (!defer) optimizeFunction(copy, count);

    // A binary operation consumes both slots. Folding or register
    // selection can bypass either producer, even when the machine
    // instruction only overwrites the left operand. If a later load
    // needs either parameter, compute above the original arguments.
    uint consumed = 0, extra = 0;
    for (uint i = 0; i < count; ++i) {
        Op op = copy[i];
        if (op.kind == NoOp) continue;
        if (op.kind == Load) {
            uint param = op.arg & 255;
            if (consumed & (1u << param)) { extra = f.arity; break; }
            if (param == op.slot) continue;
        }
        if (op.slot < f.arity) consumed |= (pairInput(op.kind) ? 3u : 1u) << op.slot;
    }
    uint size = 0, span = f.arity;
    for (uint i = 0; i < count; ++i) {
        Op op = copy[i];
        if (op.kind == NoOp) continue;
        op.slot += extra;
        if (op.kind == Load) {
            op.arg &= 255;
            if (op.arg == op.slot) continue;
            op.kind = MoveTemp;
        }
        uint need = op.slot + 1 + uint(pairInput(op.kind));
        if (need > span) span = need;
        copy[size++] = op;
    }
    if (extra) copy[size++] = Op{MoveTemp, extra, 0, 0};
    if (!size) copy[size++] = Op{NoOp, 0, 0, 0}; // identity
    return size <= (defer ? MaxLeafOps : 6u) ? (span << 8) | size : 0;
}

// Assign hot, non-escaping local slots to x20..x27. Skip any slots that
// already live in x0..x7. Score all scopes that reuse a slot together.
// Use the unfilled instruction buffer as scratch space.
MC_NOINLINE inline U64 savedLocals(DEV Op *ir, REF const Body &body, REF const Symbol &f,
                                   DEV uint *score, uint capacity, uint firstSlot) {
    static_assert(MaxLocals < 255, "one-based register assignment must fit in a byte");
    if (body.locals <= firstSlot || body.locals > capacity) return 0;
    constexpr uint selected = None - 1;
    for (uint j = firstSlot; j < body.locals; ++j) {
        bool fixed = (body.volatileSlots[j / 32] >> (j & 31)) & 1;
        if (j < f.arity && (isVolatile(f.types[j]) || indirectValue(f.types[j]))) fixed = true;
        score[j] = fixed ? None : 0;
    }
    // Walk backwards so the latch tells us where each loop starts.
    // Rotated loops and do-while have a backward test.
    // Count loops sharing a header in the unused register fields, and
    // restore kind before the next pass reads it. Switch dispatch and
    // ordinary gotos must not inflate this estimate.
    static_assert(MaxFrames < (1u << (32 - LeftReg)), "loop depth field");
    static_assert((3 * MaxBody + 4) * 64 < None - 1, "weighted score");
    uint depth = 0;
    for (uint n = body.ops; n; ) {
        uint j = --n;
        Op op = ir[j];
        uint headers = op.kind >> LeftReg;
        if (headers) {
            op.kind &= OpcodeMask;
            ir[j].kind = op.kind;
        }
        uint first = op.kind == Jump && (op.slot & LoopBack) ? op.slot & ~LoopBack :
                     testJump(op.kind) ? op.arg : None;
        if (first < j) {
            ir[first].kind += 1u << LeftReg;
            ++depth;
        }
        uint var = op.arg & 255;
        if (var >= firstSlot && var < body.locals && score[var] != None) {
            if (op.kind == LocalAddress || op.kind == AllocateArray) score[var] = None;
            else if (op.kind == Load || op.kind == Store || op.kind == Update)
                score[var] += 1u << (depth < 3 ? 2 * depth : 6);
        }
        depth -= headers;
    }
    for (uint n = 0; n < 8; ++n) {
        uint best = 2, slot = None;
        for (uint j = firstSlot; j < body.locals; ++j) {
            if (score[j] > best && score[j] < selected) {
                slot = j;
                best = score[j];
            }
        }
        if (slot == None) break;
        score[slot] = selected;
    }
    // Store the chosen slots in increasing order, one byte per register.
    U64 assigned = 0;
    for (uint j = body.locals; j > firstSlot; --j)
        if (score[j - 1] == selected) assigned = (assigned << 8) | j;
    return assigned;
}
} // namespace mc
