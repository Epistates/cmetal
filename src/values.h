#pragma once
#include "optimizer.h"

namespace mc {

// Before reachability and inlining, each function's code slice is still
// unused. Track local stores and literal producers by one-based IR index.
// A new block invalidates earlier facts by advancing a lower bound.
struct ValuePass {
    DEV Op *ir;
    DEV uint *work;
    uint locals, temps, count;
    uint folds = 0, removed = 0;

    static U64 bits(Op op) { return op.arg | (U64(op.pc) << 32); }
    static Op literal(uint slot, U64 value) { return Op{Literal, uint(value), slot, uint(value >> 32)}; }
    static bool binary(uint k) {
        return k == '+' || k == '-' || k == '*' || k == '/' || k == '%' || k == '&' || k == '|' ||
               k == '^' || k == Shl || k == Shr || comparison(k);
    }
    void discard(uint at) {
        ir[at].kind = (ir[at].kind & BlockEntry) | NoOp;
    }
    // Only fold operations with known integer semantics. Use the same
    // promotion, shift and division rules as the C constant evaluator.
    bool fold(REF Op &op, uint first) {
        if (op.slot >= temps) return false;
        uint k = op.kind;
        DEV uint *slots = work + locals;
        uint a = slots[op.slot];
        if (a < first) return false;
        U64 x = bits(ir[a - 1]);
        if (binary(k)) {
            if (floating(op.arg) || pointer(op.arg) || op.slot + 1 >= temps) return false;
            uint b = slots[op.slot + 1];
            if (b < first) return false;
            U64 y = bits(ir[b - 1]);
            ConstantExpression evaluator = {};
            ConstValue result = evaluator.binary(k, constantValue(x, op.arg), constantValue(y, op.arg));
            if (result.invalid) return false;
            x = wideType(result.type) ? result.bits() : result.low;
            slots[op.slot + 1] = 0;
            discard(b - 1);
        } else if (k == Narrow) x = uint(integerBits(x, op.arg));
        else if (k == Extend) x = extendWord(uint(x), op.arg);
        else if (op.arg <= 1 && (k == Neg || k == '~' || k == '!' || k == ToBool)) {
            if (!op.arg) x = uint(x);
            if (k == Neg) x = -x;
            else if (k == '~') x = ~x;
            else x = uint(bool(x) == (k == ToBool));
            if (!op.arg) x = uint(x);
        } else return false;
        discard(a - 1);
        op = literal(op.slot, x);
        return true;
    }

    // A volatile or address-taken slot is excluded for its whole
    // lifetime, even if another scope reuses the same slot number.
    void exclude(REF const Body &body, DEV const Symbol &f) {
        for (uint j = 0; j < locals; ++j) {
            bool fixed = (body.volatileSlots[j >> 5] >> (j & 31)) & 1;
            if (j < f.arity && (isVolatile(f.types[j]) || indirectValue(f.types[j]))) fixed = true;
            work[j] = fixed ? None : 0;
        }
        for (uint j = 0; j < count; ++j) {
            Op op = ir[j];
            uint slot = op.arg & 255;
            if (slot < locals && (op.kind == LocalAddress || op.kind == AllocateArray ||
                (op.kind == Load && isVolatile(op.arg >> 8)))) work[slot] = None;
        }
    }

    MC_NOINLINE void propagate() {
        DEV uint *slots = work + locals;
        for (uint j = 0; j < temps; ++j) slots[j] = 0;
        uint first = 1, values = 1;
        for (uint j = 0; j < count; ++j) {
            Op op = ir[j];
            uint entry = op.kind & BlockEntry;
            if (entry) first = values = j + 1;
            op.kind &= ~BlockEntry;
            uint k = op.kind, var = op.arg & 255;
            if (k == NoOp) continue;
            if (k == Load && var < locals) {
                uint at = work[var], t = op.arg >> 8;
                if (at != None && at >= first && !floating(t) && !pointer(t) && !indirectValue(t) &&
                    (ir[at - 1].arg >> 8) == widthShift(t)) {
                    U64 value = integerBits(bits(ir[at - 2]), t);
                    op = literal(op.slot, wideType(t) ? value : uint(value));
                    ++folds;
                }
            } else if (k == Store || k == Update) {
                if (var < locals && work[var] != None) {
                    bool known = k == Store && op.slot < temps && j >= values && slots[op.slot] == j;
                    work[var] = known ? j + 1 : 0;
                }
            } else if (k != Literal && fold(op, values)) ++folds;
            if (op.kind == Literal && op.slot < temps) slots[op.slot] = j + 1;
            else if (op.kind == Load && op.slot < temps) slots[op.slot] = 0;
            else values = j + 2; // unknown uses, side effects or a new expression
            if (branch(k) || k == IndirectJump || k == Ret || k == RetVoid || k == RetZero) first = j + 2;
            op.kind |= entry;
            ir[j] = op;
        }
    }

    // Walk backwards inside each block. A value overwritten before
    // its next load is dead, as is a value reaching an ordinary return.
    // Across an unknown edge, retain any slot read anywhere in the body.
    MC_NOINLINE void eliminateStores() {
        for (uint j = 0; j < locals; ++j)
            if (work[j] != None) work[j] = 0;
        for (uint j = 0; j < count; ++j) {
            uint k = ir[j].kind & ~BlockEntry, var = ir[j].arg & 255;
            if ((k == Load || k == Update) && var < locals && work[var] != None) work[var] = count;
        }
        constexpr uint write = 1u << 30;
        uint stop = count;
        bool returns = true;
        for (uint n = count; n; ) {
            uint j = --n;
            DEV Op &op = ir[j];
            bool entry = op.kind & BlockEntry;
            op.kind &= ~BlockEntry;
            uint k = op.kind, var = op.arg & 255;
            bool exit = k == Ret || k == RetVoid || k == RetZero;
            if (exit || branch(k) || k == IndirectJump) {
                stop = j;
                returns = exit;
            }
            if (var < locals && work[var] != None) {
                if (k == Load || k == Update) work[var] = j;
                else if (k == Store) {
                    uint next = work[var];
                    if (!next || ((next & ~write) < stop ? bool(next & write) : returns)) {
                        if (j && !entry && !op.pc && ir[j - 1].slot == op.slot) {
                            Op prior = ir[j - 1];
                            uint producer = prior.kind & ~BlockEntry;
                            if (producer == Literal || (producer == Load && !isVolatile(prior.arg >> 8)))
                                discard(j - 1);
                        }
                        op.kind = NoOp;
                        ++removed;
                    }
                    if (next) work[var] = j | write;
                }
            }
            if (entry) { stop = j; returns = false; }
        }
    }
};

inline void simplifyValues(DEV Op *ir, REF Body &body, DEV const Symbol &f, DEV uint *work) {
    if ((f.attrs.flags & AssemblyBody) || body.locals + body.temps > codeLimit(f)) return;
    ValuePass pass = {ir, work, body.locals, body.temps, body.ops};
    pass.exclude(body, f);
    markEntries(ir, body.ops);
    pass.propagate();
    pass.eliminateStores();
    body.folds += pass.folds;
    body.deadStores += pass.removed;
}

// Once dead paths are gone, remove forward jumps over empty slots.
// A jump to a return may return here, exposing each arm of a ternary
// to register forwarding and sibling calls. Leave every IR index in
// place for branch destinations, switch tables and debug rows.
inline bool simplifyJumps(DEV Op *ir, uint count) {
    uint next = count;
    bool changed = false;
    for (uint n = count; n; ) {
        uint j = --n;
        DEV Op &op = ir[j];
        if (op.kind == NoOp) continue;
        if (op.kind == Jump && op.arg > j && op.arg < count) {
            if (op.arg <= next) {
                op.kind = NoOp;
                changed = true;
                continue;
            }
            Op target = ir[op.arg];
            if (target.kind == Ret || target.kind == RetVoid) {
                op = target;
                changed = true;
            } else if (target.kind == Jump && target.arg > op.arg) {
                op.arg = target.arg;
                changed = true;
            }
        }
        next = j;
    }
    return changed;
}

MC_NOINLINE inline void simplifyBody(DEV Op *ops, REF Body &body, DEV const Symbol &sym, DEV uint *work) {
    simplifyValues(ops, body, sym, work);
    pruneUnreachable(ops, body, work);
    if (simplifyJumps(ops, body.ops)) {
        // Only a changed graph warrants another local pass.
        simplifyValues(ops, body, sym, work);
        pruneUnreachable(ops, body, work);
    }
}
} // namespace mc
