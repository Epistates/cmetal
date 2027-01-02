#pragma once
#include "values.h"
#include "arm_vectors.h"

namespace mc {

// Fixed arguments draw independently from x0..x7 and v0..v7. An HFA
// (one to four like floating-point members) uses one SIMD register per
// member. reg == 8 denotes a stack argument in either register class.
struct Argument {
    uint reg, offset, words, fp;

    // Calls without a prototype carry actual argument types in the IR.
    // Store each resolved position in that op's temporary PC field.
    // Even 128 four-double HFAs fit in 4096 outgoing bytes.
    uint location() const { return reg | (words << 4) | (fp << 8) | (offset << 16); }
};
inline Argument argumentAt(uint bits) {
    return Argument{bits & 15, bits >> 16, (bits >> 4) & 15, (bits >> 8) & 255};
}
inline uint argumentWords(DEV const Records *r, uint type) {
    if (!indirectValue(type)) return 0;
    uint size = typeSize(r, type);
    // Unnamed HFAs travel inline too, including 24- and 32-byte records.
    return size <= 16 || fpClass(r, type) ? (size + 7) / 8 : 0;
}
struct Arguments {
    uint regs, fpRegs, bytes;

    Argument next(DEV const Records *r, uint type, bool variable = false) {
        uint size = typeSize(r, type);
        uint fp = variable ? 0 : fpClass(r, type);
        if (fp) {
            uint count = size >> fpShift(fp);
            if (fpRegs + count <= 8) {
                fpRegs += count;
                return Argument{fpRegs - count, 0, count, fp};
            }
            // A whole HFA spills together, without rounding float[3] to
            // two eight-byte words. Later scalar FP arguments spill too.
            fpRegs = 8;
            uint offset = alignTo(bytes, 1u << fpShift(fp));
            bytes = offset + size;
            return Argument{8, offset, count, fp};
        }
        uint words = argumentWords(r, type);
        uint count = words ? words : 1;
        if (!variable && regs + count <= 8) {
            regs += count;
            return Argument{regs - count, 0, words, 0};
        }
        // A two-register value cannot straddle x7 and the stack. Darwin
        // packs scalar slots at natural alignment and rounds structs to words.
        regs = 8;
        // A 16-byte-aligned record passed inline needs the same alignment
        // on the stack. Indirect arguments occupy just a pointer slot.
        bool slots = variable || indirectValue(type);
        uint alignment = slots ? 8 : size;
        if (words && typeAlignment(r, type) > 8) alignment = 16;
        uint offset = alignTo(bytes, alignment);
        bytes = offset + (slots ? count * 8 : size);
        return Argument{8, offset, words, 0};
    }
};

// Slots and register moves preserve full addresses. Integer operations
// choose w or x registers from the promoted type. x15..x17 are reserved for lowering scratch.
struct Arm64 {
    DEV uint *code;
    DEV Reloc *relocs;
    DEV const Symbol *fs;
    DEV Op *ir;
    DEV const Records *records;
    uint limit, frame, outgoing, resultBytes, workBase, firstVarArg;
    Body body;
    uint resultFP = 0;
    uint tails = 0;
    U64 allocated = 0;
    bool sharedExit = false;
    bool optimized = false;
    uint exits = None;
    uint relocLimit = 0;
    uint pairBase = 0;
    uint held = 0; // suspended expression slots below the current block
    uint fpParameters = 0; // eight four-bit fields, v0..v7 plus one

    // Most source tokens contribute at most one relocation. An assembly
    // template can call the same symbol repeatedly, so check the actual
    // per-function slice before writing any entry.
    void relocation(uint target) {
        if (body.relocs >= relocLimit) { body.diag.error = Capacity; return; }
        relocs[body.relocs++] = Reloc{body.words, target};
    }
    void word32(uint x) {
        if (body.words < limit) code[body.words++] = x;
        else body.diag.error = Capacity;
    }
    void move(uint dest, uint from) {
        if (dest != from) word32(0xaa0003e0u | (from << 16) | dest);
    }
    // An array may move SP between two references to the same local.
    // Preserve the initial frame base in callee-saved x19 in that case.
    uint frameBase() const { return body.dynamicArrays ? 19 : 31; }
    bool realignFrame() const { return body.stackAlignment > 16; }
    uint linkBytes() const { return body.dynamicArrays ? 32 : body.calls != tails || realignFrame() ? 16 : 0; }
    void store(uint reg, uint index) {
        word32(0xf9000000u | (frameBase() << 5) | (((outgoing / 8) + index) << 10) | reg);
    }
    void load(uint reg, uint index) {
        word32(0xf9400000u | (frameBase() << 5) | (((outgoing / 8) + index) << 10) | reg);
    }
    bool stackLocals() const { return body.calls != tails || body.addressed || body.dynamicArrays || body.rowSizes; }
    uint localRegister(uint slot) const {
        if (!stackLocals() && slot < 8) return slot;
        uint reg = 20;
        for (U64 list = allocated; list; list >>= 8, ++reg)
            if (uint(list & 255) == slot + 1) return reg;
        return None;
    }
    // The existing home slot holds the caller's value for as long as the
    // local lives in a register. No extra stack or argument offsets.
    void preserveLocals(bool restore) {
        uint reg = 20;
        for (U64 list = allocated; list; list >>= 8) {
            uint slot = uint(list & 255) - 1;
            uint offset = outgoing / 8 + slot;
            // STP/LDP use a signed seven-bit offset in eight-byte units.
            // Never cover a hole. Another local can still use that slot.
            if (offset < 64 && uint((list >> 8) & 255) == slot + 2) {
                uint pair = restore ? 0xa9400000u : 0xa9000000u;
                word32(pair | (offset << 15) | ((reg + 1) << 10) | (frameBase() << 5) | reg);
                list >>= 8;
                reg += 2;
            } else {
                if (restore) load(reg, slot);
                else store(reg, slot);
                ++reg;
            }
        }
    }
    // Allocation slots follow lexical depth. Inner bounds live for a
    // whole declaration, including pointers that allocate no array.
    uint sizeSlot(uint index) const {
        if (index >= MaxLocals) index = body.dynamicArrays + (index - MaxLocals);
        return body.locals + body.temps + index;
    }
    uint arrays() const { return workBase - body.arrayBytes; }
    uint hiddenSlot() const { return body.locals + body.temps + body.dynamicArrays + body.rowSizes; }
    void addressFrom(uint reg, uint base, uint offset) {
        if (offset >> 12) {
            word32(0x91400000u | (base << 5) | ((offset >> 12) << 10) | reg);
            if (offset & 4095) word32(0x91000000u | ((offset & 4095) << 10) | (reg << 5) | reg);
        } else word32(0x91000000u | (base << 5) | (offset << 10) | reg);
    }
    void address(uint reg, uint offset) { addressFrom(reg, frameBase(), offset); }
    // Rounding SP down makes its distance from the caller variable.
    // The frame record stays at a fixed offset from the incoming SP.
    void incomingAddress(uint reg, uint offset) {
        if (realignFrame()) addressFrom(reg, 29, linkBytes() + offset);
        else address(reg, frame + linkBytes() + offset);
    }
    void roundDown(uint destReg, uint srcReg, uint shift) {
        // AND Xd, Xn, #-(1 << shift), a single run of 64 - shift set bits.
        word32(0x92400000u | ((64 - shift) << 16) | ((63 - shift) << 10) | (srcReg << 5) | destReg);
    }
    bool stacked(uint slot) const { return slot >= 7; }
    uint dest(uint slot) const { return stacked(slot) ? 15 : 8 + slot; }
    uint read(uint slot, uint tmp) {
        if (!stacked(slot)) return 8 + slot;
        load(tmp, body.locals + held + slot);
        return tmp;
    }
    uint operandField(uint bindings, bool right) const {
        return (bindings >> (right ? RightReg : LeftReg)) & 31;
    }
    uint input(uint slot, uint regs, bool right = false) {
        uint field = operandField(regs, right);
        return field ? field - 1 : read(slot + uint(right), 15 + uint(right));
    }
    // FP inputs use the operand field for an incoming register, or
    // v16 for the preceding result. Keep the output in v16 or return it
    // in v0. All four bits lie below the control flow marks.
    enum : uint {
        LeftFP = 1u << 26, RightFP = 1u << 27, KeepFP = 1u << 28, ReturnFP = 1u << 29,
        OutputFP = KeepFP | ReturnFP, BoundOutput = (31u << OutputReg) | OutputFP
    };
    static_assert((31u << OutputReg) < LeftFP && ReturnFP < Reachable, "binding bits");
    bool arithmetic(uint k) const {
        return k == '+' || k == '-' || k == '*' || k == '/';
    }
    uint realResult(Op op) const {
        uint k = op.kind & OpcodeMask;
        if (k == Load && parameterFP(op.arg & 255)) return scalarFPClass(op.arg >> 8);
        uint type = k == ConvertReal ? op.arg >> 8 : arithmetic(k) ? op.arg : 0;
        return scalarFPClass(type);
    }
    uint realInputClass(Op op) const {
        uint k = op.kind & OpcodeMask;
        if (k == ConvertReal) return scalarFPClass(op.arg & BaseMask);
        return arithmetic(k) || comparison(k) || k == CompareFlags ? scalarFPClass(op.arg) : 0;
    }
    uint parameterFP(uint slot) const {
        return slot < 8 ? (fpParameters >> (4 * slot)) & 15 : 0;
    }
    void bindInput(DEV Op &from, REF Op &op, bool right) {
        if (from.slot != op.slot + uint(right)) return;
        uint reg;
        if (from.kind == Load) {
            uint var = from.arg & 255, type = from.arg >> 8;
            uint field = parameterFP(var);
            if (field) {
                if (scalarFPClass(type) != realInputClass(op)) return;
                op.kind |= right ? RightFP : LeftFP;
                reg = field - 1;
            } else {
                // A narrow load also performs a conversion.
                if (widthShift(type) < 2) return;
                reg = localRegister(var);
                if (reg == None) return;
            }
        } else if (from.kind == MoveTemp && !stacked(from.arg)) {
            reg = dest(from.arg);
        } else {
            uint need = realInputClass(op);
            if (need && need == realResult(from)) {
                from.kind |= KeepFP;
                op.kind |= right ? RightFP : LeftFP;
            }
            return;
        }
        op.kind |= (reg + 1) << (right ? RightReg : LeftReg);
        from.kind = NoOp;
    }
    // For leaf functions a non-escaping local can stay in v18..v31 across
    // basic blocks. The prologue has already saved incoming arguments.
    // Score by storage offset, so reused lexical names never alias. Every
    // reference must have folded into an operand of the right width.
    enum : uint { VectorRegBase = 224, VectorFirst = 18, VectorFrameLimit = VectorRegBase + VectorFirst - 1 };
    uint vectorScale(uint k, bool quad, bool output) const {
        if (output && longVector(k)) return 4;
        if (output ? (k == VHigh || k == VLow || narrowVector(k)) : k == VJoin) return 3;
        return quad ? 4 : 3;
    }
    MC_NOINLINE void assignVectors() {
        uint count = body.arrayBytes / 8;
        if (count > 64) count = 64;
        if (body.calls || !count || body.words + count > limit) return;
        DEV uint *score = code + body.words;
        for (uint n = 0; n < count; ++n) score[n] = 0;
        for (uint pass = 0; pass < 2; ++pass) {
            if (pass) {
                // Prefer locals with the most uses. A single-use destination
                // has no load to eliminate and can keep its stack slot.
                for (uint reg = VectorFirst; reg < 32; ++reg) {
                    uint best = 1, at = None;
                    for (uint n = 0; n < count; ++n) {
                        if (score[n] > best && score[n] < VectorHome) {
                            at = n;
                            best = score[n];
                        }
                    }
                    if (at == None) {
                        if (reg == VectorFirst) return;
                        break;
                    }
                    score[at] = VectorHome | (VectorRegBase + reg);
                }
            }
            for (uint j = 0; j < body.ops; ++j) {
                Op op = ir[j];
                uint kind = op.kind & OpcodeMask;
                if (kind >= AsmInput && kind <= AsmCall) return;
                if (kind == ArrayAddress || kind == ZeroArray || kind == CopyString) {
                    if (!pass && op.arg / 8 < count) score[op.arg / 8] = None;
                    continue;
                }
                if (kind < VectorOp || kind > VectorForward || !op.pc) continue;
                uint k = vectorSelector(op);
                for (uint field = 0; field < 4; ++field) {
                    uint shift = 8 * field, encoded = (op.pc >> shift) & 255;
                    if (!encoded) continue;
                    uint offset = (encoded - 1) << vectorScale(k, op.arg & 32, field == 3);
                    uint n = (offset - arrays()) / 8;
                    if (n >= count || score[n] == None) continue;
                    if (!pass) ++score[n];
                    else if (score[n] & VectorHome)
                        op.pc = (op.pc & ~(255u << shift)) | ((score[n] & 255) << shift);
                }
                if (pass) ir[j].pc = op.pc;
            }
        }
    }

    // Fold consecutive local addresses into scaled LDR/STR offsets. The
    // four bytes of pc hold one-based offsets for v0..v2 and a destination.
    // Only remove an address when this instruction is its sole consumer.
    MC_NOINLINE void vectorFrames(uint j, uint first, REF Op &op) {
        uint k = vectorSelector(op);
        if (forwardedOperand(op)) return;
        uint count = vectorArguments(k);
        bool store = op.kind == VectorSave;
        if (k == VSplat || k == VLoad) {
            if (!store) return;
            // The scalar or pointer operand can include a narrow, shift
            // or small offset. None of these touches the destination slot.
            while (j > first) {
                Op prev = ir[j - 1];
                uint kind = prev.kind & OpcodeMask;
                if (kind != NoOp && (prev.slot != op.slot || (kind != Load && kind != Literal &&
                    kind != Narrow && kind != Extend && kind != AluImmediate && kind != ScaledAdd))) break;
                --j;
            }
            count = 0;
        }
        for (uint a = count + uint(store); a; --a) {
            while (j > first && ir[j - 1].kind == NoOp) --j;
            if (j == first || ir[j - 1].kind != ArrayAddress) return;
            DEV Op &addressOp = ir[--j];
            uint slot = op.slot + a - 1 - uint(store);
            if (addressOp.slot != slot) return;
            bool output = (store || k == VStore) && a == 1;
            uint shift = vectorScale(k, op.arg & 32, output);
            uint offset = arrays() + addressOp.arg;
            if (addressOp.pc != (VectorHome | shift) || offset % (1u << shift) ||
                (offset >> shift) >= VectorFrameLimit) return;
            uint field = output ? 3 : a - 1 - uint(store || k == VStore);
            op.pc |= ((offset >> shift) + 1) << (8 * field);
            addressOp.kind = NoOp;
        }
    }
    bool scalarResult(Op op) const {
        uint k = op.kind & OpcodeMask;
        return redirectResult(k) || (k == Invoke && !callTarget(records, fs, op.arg).stride);
    }
    // A sibling branch releases the caller's frame before the callee
    // runs. Keep calls with escaping storage, stack arguments, hidden
    // result buffers or a conversion at the return on the normal path.
    MC_NOINLINE void selectTails(REF const Symbol &f, bool simplified) {
        if (!body.calls || body.addressed || body.dynamicArrays || body.rowSizes ||
            body.arrayBytes || f.paramList == VariadicList) return;
        for (uint j = 0; j < f.arity; ++j)
            if (indirectValue(f.types[j])) return;
        // A member of an earlier struct result can decay to a
        // pointer into the expression scratch, as in use(make().array).
        if (body.calls > 1) {
            for (uint j = 0; j < body.ops; ++j)
                if (ir[j].kind == Invoke && callTarget(records, fs, ir[j].arg).stride) return;
        }
        markEntries(ir, body.ops);
        for (uint j = 0; j < body.ops; ++j) {
            DEV Op &site = ir[j];
            site.kind &= ~BlockEntry;
            if (site.slot || (site.kind != Invoke && site.kind != InvokeDiscard) || j + 1 >= body.ops) continue;
            uint at = j + 1;
            // Simplification leaves empty slots in place for debug PCs.
            if (simplified) {
                while (at + 1 < body.ops && ir[at].kind == NoOp) ++at;
            }
            DEV Op &next = ir[at];
            // A branch target still has BlockEntry set. It must retain
            // its return even if a call immediately precedes it.
            bool result = next.kind == Ret && site.kind == Invoke;
            if (!result && !(isVoid(f.type) && (next.kind == RetVoid || next.kind == RetZero))) continue;
            DEV const Symbol &callee = callTarget(records, fs, site.arg);
            if (callee.paramList != FixedList ||
                (callee.stride > 16 && !fpClass(records, callee.type))) continue;
            uint gp = 0, fp = 0;
            bool eligible = true;
            for (uint k = 0; k < callee.arity; ++k) {
                uint t = callee.types[k];
                if (indirectValue(t)) { eligible = false; break; }
                if (floating(t)) ++fp;
                else ++gp;
            }
            if (!eligible || gp > 8 || fp > 8) continue;
            site.kind = TailCall;
            next = Op{TailExit, site.arg, 0, 0};
            ++tails;
        }
    }

    // With a fixed list of at most eight integer or pointer arguments,
    // argument j goes in xj. Redirect a consecutive suffix of producers
    // within this block. A nested call or TLS lookup can overwrite earlier
    // argument registers, so never move another argument across it.
    MC_NOINLINE void directArguments(uint j, uint first, REF Op &op) {
        DEV const Symbol &f = callTarget(records, fs, op.arg);
        if (f.paramList != FixedList || !f.arity || f.arity > 8) return;
        for (uint n = 0; n < f.arity; ++n)
            if (indirectValue(f.types[n]) || floating(f.types[n])) return;
        uint base = op.slot + uint(bool(op.arg & IndirectCall));
        uint count = 0, reads = 0;
        while (j > first && count < f.arity) {
            DEV Op &prior = ir[--j];
            uint k = prior.kind & OpcodeMask;
            if (k == NoOp) continue;
            uint reg = f.arity - count - 1;
            if (prior.slot != base + reg || (prior.kind & BoundOutput) || !scalarResult(prior)) break;
            if (!stackLocals()) {
                // A tail-only function can keep locals in x0..x7. Do
                // not overwrite one before the remaining producers read
                // it, including loads folded into arithmetic operands.
                if (reads & (1u << reg)) break;
                if (k == Load && (prior.arg & 255) < 8) reads |= 1u << (prior.arg & 255);
                uint left = operandField(prior.kind, false), right = operandField(prior.kind, true);
                if (left) reads |= 1u << (left - 1);
                if (right) reads |= 1u << (right - 1);
            }
            prior.kind |= (reg + 1) << OutputReg;
            ++count;
            if (k == Invoke || k == ThreadAddress) break;
        }
        op.kind |= count << LeftReg;
    }
    MC_NOINLINE void coalesce() {
        markEntries(ir, body.ops);
        uint last = None, prior = None, first = 0;
        uint directExit = None, indirectExit = None;
        bool vectors = false;
        for (uint j = 0; j < body.ops; ++j) {
            Op op = ir[j];
            if (op.kind & BlockEntry) {
                prior = last = None;
                first = j;
                op.kind &= ~BlockEntry;
                ir[j].kind = op.kind;
            }
            if (op.kind == NoOp) continue;
            // Several paths can leave through the same target. Split
            // argument placement from the exit so each reaches the
            // restore sequence with its own x0..x7, v0..v7 and x17.
            if (op.kind == TailExit && (frame || linkBytes())) {
                if (op.arg & IndirectCall) {
                    if (indirectExit == None) indirectExit = j;
                    else op = Op{Jump, indirectExit, 0, 0};
                } else if (directExit != None && ir[directExit].arg == op.arg)
                    op = Op{Jump, directExit, 0, 0};
                else directExit = j;
            }
            if (op.kind >= VectorOp && op.kind <= VectorForward && op.kind != VectorKeep) {
                vectorFrames(j, first, op);
                if (op.pc) vectors = true;
            }
            if (last != None) {
                DEV Op &prev = ir[last];
                bool result = op.kind == Ret && !resultBytes && !resultFP;
                bool assignment = op.kind == Store && !op.pc;
                if (op.kind == Invoke || op.kind == InvokeDiscard || op.kind == TailCall)
                    directArguments(j, first, op);
                else if (op.kind == Ret && resultFP && !resultBytes && !op.arg &&
                         prev.slot == op.slot && resultFP == realResult(prev)) {
                    prev.kind |= ReturnFP;
                    op.arg = 1;
                } else if (op.kind == Ret && (prev.kind & OpcodeMask) == Invoke && !prev.slot &&
                    (resultBytes <= 16 || resultFP)) {
                    // No intervening conversion. The call already returned
                    // in x0, x0/x1 or v0..v3. Keep those registers intact.
                    prev.kind = (prev.kind & ~OpcodeMask) | InvokeDiscard;
                    op.arg = 1;
                } else if ((result || assignment) && prev.slot == op.slot &&
                           (prev.kind == MoveTemp || scalarResult(prev))) {
                    uint reg = result ? 0 : localRegister(op.arg & 255);
                    if (reg != None) {
                        prev.kind |= (reg + 1) << OutputReg;
                        if (result) op.arg = 1; // the result is already in x0
                        else op.kind = NoOp;
                    }
                } else if (testJump(op.kind) && !op.pc && prev.slot == op.slot &&
                           (prev.kind & OpcodeMask) == AluImmediate && prev.pc &&
                           (prev.pc <= 32 || op.kind == JumpZero64 || op.kind == JumpNonzero64)) {
                    // A folded compare can leave NoOps after the AND. Use
                    // the last live instruction in this basic block and
                    // transfer its physical input, including a saved local.
                    op.pc = bitBranch(prev.pc - 1, op.kind == JumpNonzero || op.kind == JumpNonzero64);
                    op.kind = TestBit | (prev.kind & (31u << LeftReg));
                    prev.kind = NoOp;
                } else if (pairInput(op.kind)) {
                    if (prev.slot == op.slot + 1) {
                        // Only a simple right producer can separate the
                        // left from its use. Never bypass a temp copy
                        // that reads or overwrites the other input.
                        bool simple = prev.kind == Load || prev.kind == Literal ||
                                      (prev.kind == MoveTemp && prev.arg != op.slot);
                        bindInput(prev, op, true);
                        if (simple && prior != None) {
                            DEV Op &left = ir[prior];
                            if (left.kind != MoveTemp || left.arg != prev.slot) bindInput(left, op, false);
                        } else if (fpParameters && !body.inlineCount && (op.kind & RightFP) && prior != None) {
                            // The right expression can absorb both its
                            // loads, as in a - b*c. With no inline copies
                            // it cannot also read the retained left slot.
                            uint at = prior;
                            while (at > first && ir[at].kind == NoOp) --at;
                            if (ir[at].kind == Load) bindInput(ir[at], op, false);
                        }
                    } else bindInput(prev, op, false);
                } else if (singleInput(op.kind) || op.kind == ConvertReal ||
                           op.kind == TestBit || (testJump(op.kind) && !op.pc)) {
                    bindInput(prev, op, false);
                } else if (prev.kind == Load && op.kind == Update && (op.arg & DiscardUpdate) &&
                           prev.slot == op.slot && (prev.arg & 255) == (op.arg & 255)) {
                    uint t = (op.arg >> 8) & 63;
                    uint reg = localRegister(op.arg & 255);
                    uint field = addField(op.pc);
                    if (reg != None && !floating(t) && widthShift(t) >= 2 && field != None) {
                        uint add = op.arg & (1u << 14) ? 0x51000000u : 0x11000000u;
                        if (wideType(t)) add |= 0x80000000u;
                        op.kind = RegisterUpdate;
                        op.arg = add | field | (reg << 5) | reg;
                        prev.kind = NoOp;
                    }
                }
            }
            ir[j] = op;
            prior = last;
            last = j;
        }
        if (vectors) assignVectors();
    }
    void save(uint slot, uint reg) {
        if (stacked(slot)) store(reg, body.locals + held + slot);
        else move(8 + slot, reg);
    }
    // ldr/str hN, sN, dN or qN. Only touch the actual bytes of the object.
    void fpRecord(uint base, uint reg, uint fp, uint count, bool loadValue, uint first = 0) {
        uint inst = fp == Vector128Class ? 0x3d800000u : halfPrecision(fp) ? 0x7d000000u :
                    wideType(fp) ? 0xfd000000u : 0xbd000000u;
        if (loadValue) inst |= 0x00400000u;
        for (uint k = 0; k < count; ++k)
            word32(inst | ((first + k) << 10) | (base << 5) | (reg + k));
    }

    // With no control flow, assignments or calls, the original
    // floating-point arguments remain live until the return.
    bool keepFPParameters() const {
        if (body.calls) return false;
        for (uint j = 0; j < body.ops; ++j) {
            uint k = ir[j].kind;
            if (k != NoOp && k != Ret && k != RetZero && k != MoveTemp &&
                k != Load && k != Literal && k != ConvertReal &&
                !singleInput(k) && !pairInput(k)) return false;
        }
        return true;
    }

    // From low to high: outgoing arguments, locals, spills, saved result
    // address, incoming record words, arrays, expression copies. Slots
    // accessed by ldr/str with a scaled 12-bit offset precede large arrays.
    void prologue(Symbol f) {
        resultBytes = f.stride;
        resultFP = fpClass(records, f.type);
        bool indirectResult = resultBytes > 16 && !resultFP;
        uint scratch = 0, pairs = 0, outer = 0;
        if (stackLocals()) {
            for (uint j = 0; j < body.ops; ++j) {
                Op op = ir[j];
                uint bytes = 0;
                if (op.kind == EnterExpr) outer = op.slot + op.arg;
                else if (op.kind == ExitExpr) outer = op.slot;
                else if (op.kind == TempOffset) outer = op.arg;
                else if (op.kind == Invoke || op.kind == InvokeDiscard) {
                    DEV const Symbol &callee = callTarget(records, fs, op.arg);
                    if (op.kind == Invoke || (callee.stride > 16 && !fpClass(records, callee.type)))
                        bytes = callee.stride;
                    if (callee.arity > 2 || callee.paramList != FixedList) {
                        Arguments args = {};
                        for (uint k = 0; k < callee.arity; ++k)
                            args.next(records, callee.types[k]);
                        // An unprototyped call uses both register banks
                        // and the normal packed stack. Only the unnamed
                        // tail of a variadic call gets full stack slots.
                        bool variable = callee.paramList == VariadicList;
                        uint kind = variable ? PassVarArg : PassPromoted;
                        uint first = j;
                        while (first && ir[first - 1].kind == kind) --first;
                        for (uint k = first; k < j; ++k) {
                            Argument dest = args.next(records, ir[k].arg, variable);
                            ir[k].pc = variable ? dest.offset : dest.location();
                        }
                        if (args.bytes > outgoing) outgoing = alignTo(args.bytes, 16);
                    }
                } else if (op.kind == CaptureRecord) bytes = op.arg;
                else if ((op.kind == AtomicLoad || op.kind == AtomicExchange) && (op.arg & AtomicRecord))
                    bytes = 1u << widthShift(op.arg);
                else if (op.kind == VectorMemory) bytes = vectorMemoryBytes(op.arg);
                else if (op.kind >= PairRead && op.kind <= VectorKeep) {
                    uint count = outer + op.slot + 1 + uint(op.kind == PairReadKeep || op.kind == VectorKeep);
                    if (count > pairs) pairs = count;
                }
                if (bytes && op.pc + bytes > scratch) scratch = alignTo(op.pc + bytes, 8);
            }
        }
        uint paramBase = outgoing + hiddenSlot() * 8 + (indirectResult ? 8 : 0);
        workBase = paramBase;
        Arguments plan = {};
        for (uint j = 0; j < f.arity; ++j) {
            uint t = f.types[j];
            Argument a = plan.next(records, t);
            if (indirectValue(t) || isVolatile(t) || a.reg == 8 ||
                (a.fp && (!optimized || f.arity > 8))) body.addressed = 1;
            if (indirectValue(t) && a.words) {
                uint alignment = typeAlignment(records, t);
                if (alignment > 8) {
                    workBase = alignTo(workBase, alignment);
                    if (alignment > body.stackAlignment) body.stackAlignment = alignment;
                }
                if (a.reg != 8 || (a.fp && alignment > 8)) workBase += alignTo(typeSize(records, t), 8);
            }
        }
        if (body.stackAlignment) {
            workBase = alignTo(workBase, body.stackAlignment);
            body.arrayBytes = alignTo(body.arrayBytes, body.stackAlignment);
        }
        workBase += body.arrayBytes;
        // A live complex scalar or short vector needs at most 16 bytes.
        // Reuse that storage whenever the virtual slot is recycled.
        pairBase = workBase + scratch;
        scratch += 16 * pairs;
        if (stackLocals() || body.locals > 8 || body.temps > 7 || body.arrayBytes || indirectResult)
            frame = alignTo(workBase + scratch, 16);
        firstVarArg = alignTo(plan.bytes, 8);
        if (body.dynamicArrays) word32(0xf81f0ff3u); // str x19, [sp, #-16]!
        if (linkBytes()) {
            word32(0xa9bf7bfdu); // stp x29, x30, [sp, #-16]!
            word32(0x910003fdu); // mov x29, sp
        }
        if (frame >> 12) {
            // Touch each 4 KiB increment before descending any further.
            word32(0x52800011u | ((frame >> 12) << 5));
            word32(0xd14007ffu); // sub sp, sp, #4096
            word32(0xf90003ffu); // str xzr, [sp]
            word32(0x71000631u); // subs w17, w17, #1
            word32(0x54ffffa1u); // b.ne .-12
        }
        if (frame & 4095) word32(0xd10003ffu | ((frame & 4095) << 10));
        if (realignFrame()) {
            // Include alignment slack in the 4 KiB probing guarantee.
            if ((frame & 4095) + body.stackAlignment > 4096) word32(0xf90003ffu); // str xzr, [sp]
            word32(0x910003f0u); // mov x16, sp
            roundDown(31, 16, alignmentShift(body.stackAlignment));
        }
        if (body.dynamicArrays) word32(0x910003f3u); // mov x19, sp
        if (indirectResult) store(8, hiddenSlot());
        preserveLocals(false);
        if (!stackLocals()) {
            // Scalar arguments in a leaf can use x0..x7 as local
            // slots. Mixed signatures arrive in two packed banks.
            // Work backwards so no move destroys a later GP input.
            if (plan.fpRegs) {
                bool keep = keepFPParameters();
                for (uint j = f.arity; j; ) {
                    uint t = f.types[--j];
                    if (!floating(t)) move(j, --plan.regs);
                    else {
                        if (keep) fpParameters |= plan.fpRegs << (4 * j);
                        else fromFP(j, plan.fpRegs - 1, t);
                        --plan.fpRegs;
                    }
                }
            }
            return;
        }

        Arguments args = {};
        for (uint j = 0; j < f.arity; ++j) {
            uint t = f.types[j];
            Argument a = args.next(records, t);
            uint source = a.reg;
            uint alignment = indirectValue(t) && a.words ? typeAlignment(records, t) : 0;
            if (alignment > 8) paramBase = alignTo(paramBase, alignment);
            if (a.reg == 8) {
                incomingAddress(16, a.offset);
                if (!indirectValue(t) || !a.words) readMemory(indirectValue(t) ? 3 : loadMode(t), 16, 16);
                else if (a.fp && alignment > 8) {
                    // Darwin packs spilled HFAs by component alignment.
                    // Give the callee an explicitly aligned private object.
                    uint bytes = typeSize(records, t);
                    for (uint k = 0; k < bytes; k += 8) {
                        readMemory(3, 16, 17, k);
                        store(17, (paramBase - outgoing + k) / 8);
                    }
                    address(16, paramBase);
                    paramBase += bytes;
                }
                source = 16;
            } else if (a.fp) {
                if (indirectValue(t)) {
                    address(16, paramBase);
                    fpRecord(16, a.reg, a.fp, a.words, false);
                    paramBase += alignTo(typeSize(records, t), 8);
                } else fromFP(16, a.reg, a.fp);
                source = 16;
            } else if (a.words) {
                for (uint k = 0; k < a.words; ++k) store(a.reg + k, (paramBase - outgoing) / 8 + k);
                address(16, paramBase);
                paramBase += 8 * a.words;
                source = 16;
            }
            uint reg = localRegister(j);
            if (reg != None) move(reg, source);
            else writeMemory(indirectValue(t) ? 3 : widthShift(t), frameBase(), source, outgoing + j * 8);
        }
    }
    void epilogue() {
        if (sharedExit) {
            uint head = body.words;
            word32(exits);
            exits = head;
            return;
        }
        restoreFrame();
        word32(0xd65f03c0u);
    }
    void restoreFrame() {
        preserveLocals(true);
        if (body.dynamicArrays || realignFrame()) word32(0x910003bfu); // mov sp, x29
        else {
            if (frame & 4095) word32(0x910003ffu | ((frame & 4095) << 10));
            if (frame >> 12) word32(0x914003ffu | ((frame >> 12) << 10));
        }
        if (linkBytes()) word32(0xa8c17bfdu);
        if (body.dynamicArrays) word32(0xf84107f3u); // ldr x19, [sp], #16
    }
    void sizeValue(uint reg, uint bytes) {
        if (dynamicSize(bytes)) load(reg, sizeSlot(bytes & ~DynamicSize));
        else literal(reg, bytes, 0);
    }
    // A size must fit in the positive signed address range. Check
    // both halves before any alignment, division or stack adjustment.
    void checkedSize(uint a, uint b, uint out) {
        uint inputs = (b << 16) | (a << 5);
        word32(0x9bc07c11u | inputs); // umulh x17, xA, xB
        word32(0x9b007c00u | inputs | out); // mul xOut, xA, xB
        word32(0xf100023fu); // cmp x17, #0
        word32(0xfa400804u | (out << 5)); // ccmp xOut, #0, #4, eq
        word32(0x5400004cu); // b.gt .+8
        word32(0xd4200020u); // brk #1
    }
    // A zero stride saves a count from the specified expression slot
    // while the remaining bounds are evaluated. A declaration starts
    // at slot zero (x8), a cast can occur deeper in the expression.
    void measureArray(uint slot, uint stride, uint count) {
        if (!stride) { store(read(count, 15), sizeSlot(slot)); return; }
        if (stride == 1 && dynamicSize(count)) {
            // A variable-length typedef already checked this byte count.
            sizeValue(15, count);
            store(15, sizeSlot(slot));
            return;
        }
        // x8 can hold a live left operand while evaluating a cast.
        if (count) sizeValue(16, count);
        sizeValue(15, stride);
        checkedSize(count ? 16 : 8, 15, 15);
        store(15, sizeSlot(slot));
    }
    void allocateArray(Op op) {
        // A row with a runtime stride has already been measured in
        // full. Round only the allocation, keeping sizeof exact.
        uint stride = (op.arg >> 8) & ArrayStrideMask;
        if (stride) measureArray(op.slot, stride, 0);
        else load(15, sizeSlot(op.slot));
        uint shift = (op.arg & ~ZeroAllocation) >> ArrayAlignShift;
        if (shift) {
            // Round the array's address, accounting for the outgoing
            // area and any preceding variable-length allocation.
            word32(0x910003f0u | (outgoing << 10)); // add x16, sp, #outgoing
            word32(0xcb0f020fu); // sub x15, x16, x15
            roundDown(15, 15, shift);
            word32(0xcb0f020fu); // sub x15, x16, x15
        } else {
            word32(0x91003defu); // add x15, x15, #15
            roundDown(15, 15, 4);
        }
        if (op.arg & ZeroAllocation) {
            // C23 empty initialization also probes the stack. Clear every
            // new 16-byte chunk above the outgoing argument area once.
            word32(0x910003f0u | (outgoing << 10)); // add x16, sp, #outgoing
            word32(0xd10043ffu); // sub sp, sp, #16
            word32(0xa9bf7e1fu); // stp xzr, xzr, [x16, #-16]!
            word32(0xf10041efu); // subs x15, x15, #16
            word32(0x54ffffa1u); // b.ne .-12
            store(16, op.arg & 255);
            return;
        }
        // Probe the stack at each 4 KiB step as for large fixed frames.
        word32(0xf14005ffu); // cmp x15, #4096
        word32(0x540000a3u); // b.lo .+20
        word32(0xd14007ffu); // sub sp, sp, #4096
        word32(0xf90003ffu); // str xzr, [sp]
        word32(0xd14005efu); // sub x15, x15, #4096
        word32(0x17fffffbu); // b .-20
        word32(0xcb2f63ffu); // sub sp, sp, x15
        // The outgoing arguments always occupy the lowest part of the
        // active frame and never overlap a live array.
        word32(0x910003efu | (outgoing << 10)); // add x15, sp, #outgoing
        store(15, op.arg & 255);
    }
    void pass(uint slot, uint t, Argument a) {
        uint src = read(slot, 15);
        if (a.fp) {
            uint scale = fpShift(a.fp);
            if (a.reg == 8) {
                if (!indirectValue(t)) writeMemory(scale, 31, src, a.offset);
                else if (scale == 4) {
                    // Do not overwrite earlier arguments already in v0..v7.
                    fpRecord(src, 16, a.fp, a.words, true);
                    fpRecord(31, 16, a.fp, a.words, false, a.offset >> 4);
                } else for (uint k = 0; k < a.words; ++k) {
                    readMemory(scale, src, 16, k << scale);
                    writeMemory(scale, 31, 16, a.offset + (k << scale));
                }
            } else if (indirectValue(t)) fpRecord(src, a.reg, a.fp, a.words, true);
            else toFP(a.reg, src, a.fp);
        } else if (a.words) {
            // CaptureRecord allocated whole words even for odd byte sizes.
            for (uint k = 0; k < a.words; ++k) {
                uint dst = a.reg == 8 ? 16 : a.reg + k;
                readMemory(3, src, dst, k * 8);
                if (a.reg == 8) writeMemory(3, 31, dst, a.offset + k * 8);
            }
        } else if (a.reg == 8) writeMemory(indirectValue(t) ? 3 : widthShift(t), 31, src, a.offset);
        else move(a.reg, src);
    }
    void call(Op op, uint output, uint ready) {
        DEV const Symbol &callee = callTarget(records, fs, op.arg);
        uint fp = fpClass(records, callee.type);
        bool indirect = op.arg & IndirectCall;
        // Only temporaries below the argument list live across the call.
        uint live = op.slot < 7 ? op.slot : 7;
        for (uint j = 0; j < live; ++j) store(8 + j, body.locals + held + j);
        Arguments args = {};
        for (uint j = 0; j + ready < callee.arity; ++j) {
            uint t = callee.types[j];
            pass(op.slot + uint(indirect) + j, t, args.next(records, t));
        }
        // x8 is also temporary zero. Assign it only after moving arguments.
        if (indirect) move(17, read(op.slot, 17));
        if (op.kind == TailCall) return; // followed by a private or shared exit
        if (callee.stride > 16 && !fp) address(8, workBase + op.pc);
        if (indirect) word32(0xd63f0220u); // blr x17
        else {
            relocation(op.arg);
            word32(0x94000000u); // bl, ARM64_RELOC_BRANCH26
        }
        for (uint j = 0; j < live; ++j) load(8 + j, body.locals + held + j);
        // Large results still need their x8 destination even if unused.
        if (op.kind == InvokeDiscard || isVoid(callee.type)) return;
        uint d = dest(op.slot);
        if (!callee.stride) {
            if (output) d = output - 1;
            if (fp) fromFP(d, 0, fp);
            if (output) {
                if (!fp) move(d, 0);
            } else save(op.slot, fp ? d : 0);
            return;
        }
        address(d, workBase + op.pc);
        if (fp) fpRecord(d, 0, fp, callee.stride >> fpShift(fp), false);
        else if (callee.stride <= 16) {
            writeMemory(3, d, 0);
            if (callee.stride > 8) word32(0xf9000401u | (d << 5)); // str x1, [d,#8]
        }
        save(op.slot, d);
    }

    void setCondition(uint cond, uint out) {
        word32(0x1a9f07e0u | ((cond ^ 1u) << 12) | out); // cset
    }
    // Keep the existing virtual slots and spills as raw bit patterns.
    // v16 and v17 are caller-saved, separate from the ABI argument bank.
    uint precisionBits(uint type) const {
        return halfPrecision(type) ? 0x00c00000u : wideType(type) ? 0x00400000u : 0;
    }
    void toFP(uint fp, uint reg, uint type) {
        uint inst = halfPrecision(type) ? 0x1ee70000u : wideType(type) ? 0x9e670000u : 0x1e270000u;
        word32(inst | (reg << 5) | fp); // fmov
    }
    void fromFP(uint reg, uint fp, uint type) {
        uint inst = halfPrecision(type) ? 0x1ee60000u : wideType(type) ? 0x9e660000u : 0x1e260000u;
        word32(inst | (fp << 5) | reg);
    }
    uint realInput(uint slot, uint type, uint bindings, bool right = false) {
        if (bindings & (right ? RightFP : LeftFP)) {
            uint field = operandField(bindings, right);
            return field ? field - 1 : 16;
        }
        // Preserve operand order. The right input may already occupy v16.
        uint reg = right || (bindings & RightFP) ? 17 : 16;
        toFP(reg, input(slot, bindings, right), type);
        return reg;
    }
    void convertReal(Op op, uint out, uint bindings) {
        uint from = op.arg & BaseMask, to = op.arg >> 8;
        uint destFP = bindings & ReturnFP ? 0 : 16;
        if (!floating(from)) {
            uint inst = unsignedInteger(from) ? 0x1e230000u : 0x1e220000u; // ucvtf/scvtf
            if (wideType(from)) inst |= 0x80000000u;
            uint src = input(op.slot, bindings);
            word32(inst | precisionBits(to) | (src << 5) | destFP);
        } else {
            uint src = realInput(op.slot, from, bindings);
            if (!floating(to)) {
                uint inst = unsignedInteger(to) ? 0x1e390000u : 0x1e380000u; // fcvtzu/fcvtzs
                if (wideType(to)) inst |= 0x80000000u;
                word32(inst | precisionBits(from) | (src << 5) | out);
                if (widthShift(to) < 2) narrow(to, out, out);
                return;
            }
            // The destination precision field in FCVT is seven bits lower.
            word32(0x1e224000u | precisionBits(from) | (precisionBits(to) >> 7) | (src << 5) | destFP);
        }
        if (!(bindings & OutputFP)) fromFP(out, 16, to);
    }
    void pairMemory(uint base, uint reg, uint type, bool loadValue) {
        // ldp/stp sN,sN+1 or dN,dN+1, [base]
        word32(0x2d000000u | (uint(wideType(type)) << 30) | (uint(loadValue) << 22) |
               ((reg + 1) << 10) | (base << 5) | reg);
    }
    void savePair(uint slot, uint type) {
        uint d = dest(slot);
        address(d, pairBase + 16 * (held + slot));
        pairMemory(d, 0, type, false);
        save(slot, d);
    }
    // Supply consecutive v0,v1 and v2,v3 to the compiler-rt helpers.
    // Native mixed arithmetic keeps a missing imaginary operand distinct
    // from adding or multiplying by a stored positive zero.
    void loadPairOperand(uint slot, uint reg, uint type, bool pair) {
        uint input = read(slot, 15);
        if (pair) pairMemory(input, reg, type, true);
        else {
            toFP(reg, input, type);
            toFP(reg + 1, 31, type);
        }
    }
    void pairConvert(Op op) {
        uint from = op.arg & BaseMask, to = op.arg >> 8, slot = op.slot;
        uint a = read(slot, 15);
        if (complexType(from)) pairMemory(a, 0, from, true);
        else if (floating(from)) toFP(0, a, from);
        else {
            uint inst = unsignedInteger(from) ? 0x1e230000u : 0x1e220000u;
            if (wideType(from)) inst |= 0x80000000u;
            word32(inst | precisionBits(to) | (a << 5)); // ucvtf/scvtf
        }
        if (!floating(to)) {
            uint d = dest(slot);
            uint inst = unsignedInteger(to) ? 0x1e390000u : 0x1e380000u;
            if (wideType(to)) inst |= 0x80000000u;
            word32(inst | precisionBits(from) | d); // fcvtzu/fcvtzs of real part
            if (widthShift(to) < 2) narrow(to, d, d);
            save(slot, d);
            return;
        }
        if (floating(from) && widthShift(from) != widthShift(to)) {
            uint inst = 0x1e224000u | precisionBits(from) | (precisionBits(to) >> 7);
            word32(inst); // fcvt v0, v0
            if (complexType(from) && complexType(to)) word32(inst | 0x21u);
        }
        if (complexType(to)) {
            if (!complexType(from)) toFP(1, 31, to);
            savePair(slot, to);
        } else {
            uint d = dest(slot);
            fromFP(d, 0, to);
            save(slot, d);
        }
    }
    void moveVector(uint dst, uint src, bool quad) {
        if (dst != src)
            word32((quad ? 0x4ea01c00u : 0x0ea01c00u) | (src << 16) | (src << 5) | dst);
    }
    MC_NOINLINE void vectorArithmetic(uint k, uint lane, bool quad, uint d, uint a, uint b, uint c) {
        if (k == VLow) { moveVector(d, a, false); return; }
        if (k == VHigh) { word32(0x5e180400u | (a << 5) | d); return; } // mov dD, vA.d[1]
        if (k == VJoin) {
            moveVector(d, a, false);
            word32(0x6e180400u | (b << 5) | d); // mov vD.d[1], vB.d[0]
            return;
        }
        uint q = quad ? 0x40000000u : 0, width = widthShift(lane);
        if (extractVector(k)) {
            uint offset = (k - VExtract) << width;
            word32(0x2e000000u | q | (b << 16) | (offset << 11) | (a << 5) | d);
            return;
        }
        if (k == VMoveLong) {
            uint u = unsignedInteger(lane) ? 0x20000000u : 0;
            word32(0x0f00a400u | q | u | ((8u << width) << 16) | (a << 5) | d);
            return;
        }
        if (narrowVector(k)) {
            uint inst = k == VNarrow ? 0x0e212800u : k == VQUnsigned ? 0x2e212800u :
                        unsignedInteger(lane) ? 0x2e214800u : 0x0e214800u;
            word32(inst | ((width - 1) << 22) | (a << 5) | d);
            return;
        }
        uint inst = vectorBitInst(k);
        if (!inst) {
            // D loads clear the upper lane. Most single-lane 64-bit operations
            // can use .2d and discard the high half. A scalar divide avoids
            // 0/0 in the unused lane.
            if (width == 3 && !quad && k == '/') inst = 0x1e611800u;
            else {
                if (width == 3) q = 0x40000000u;
                if (floating(lane)) inst = vectorFloatInst(k) | ((width - 2) << 22);
                else if (k == '*' && width == 3) {
                    // Advanced SIMD MUL stops at 32-bit elements.
                    for (uint j = 0; j <= uint(quad); ++j) {
                        word32(0x4e083c0fu | (j << 20) | (a << 5)); // mov x15, vA.d[j]
                        word32(0x4e083c10u | (j << 20) | (b << 5)); // mov x16, vB.d[j]
                        word32(0x9b107defu);                         // mul x15, x15, x16
                        if (quad) word32(0x4e081de0u | (j << 20) | d);
                        else word32(0x9e6701e0u | d);
                    }
                    return;
                } else {
                    // SSHL and USHL shift right for a negative count.
                    if (k == Shr) {
                        word32(q | (width << 22) | 0x2e20b801u | (b << 5));
                        b = 1;
                    }
                    inst = vectorIntInst(k, unsignedInteger(lane)) | (width << 22);
                }
            }
        }
        uint count = vectorArguments(k);
        if (count == 1) word32(q | inst | (a << 5) | d);
        else if (count == 2) {
            // Reverse operands for < and <=. Negating >= would get NaNs wrong.
            bool reverse = k == '<' || k == Le;
            word32(q | (inst & ~(31u << 16)) | ((reverse ? a : b) << 16) | ((reverse ? b : a) << 5) | d);
            if (k == Ne) word32(q | 0x2e205800u | (d << 5) | d);
        } else if (k == VSelect && (d == b || d == c)) {
            // BIT and BIF are BSL with a different destructive operand.
            // Preserve the old destination wherever the mask selects it.
            if (d == b) word32(q | 0x2ee01c00u | (a << 16) | (c << 5) | d);
            else word32(q | 0x2ea01c00u | (a << 16) | (b << 5) | d);
        } else {
            // BSL and FMLA/FMLS overwrite their first input. If copying
            // it would destroy a later input, use a free temporary.
            uint tmp = (d == b || d == c) && d != a ? 3 : d;
            moveVector(tmp, a, quad);
            word32(q | (inst & ~0x001f03e0u) | (c << 16) | (b << 5) | tmp);
            moveVector(d, tmp, quad);
        }
    }

    uint vectorInput(uint slot, uint source, uint reg, uint fp) {
        if (source > VectorFrameLimit) return source - VectorRegBase;
        if (source) fpRecord(frameBase(), reg, fp, 1, true, source - 1);
        else fpRecord(read(slot, 15), reg, fp, 1, true);
        return reg;
    }
    // A structure load may return four vectors. Keep its result in the
    // expression's aggregate storage until the last use, just like a call.
    MC_NOINLINE void transferVectors(Op op) {
        uint k = op.arg >> 8, slot = op.slot, count = vectorCount(k);
        bool quad = op.arg & 32;
        uint fp = quad ? Vector128Class : Vector64Class;
        if (vectorArguments(k) == 2) fpRecord(read(slot + 1, 15), 0, fp, count, true);
        word32(vectorMemoryInst(k, widthShift(op.arg & BaseMask), quad, read(slot, 15)));
        if (!vectorWrite(k)) {
            uint d = dest(slot);
            address(d, workBase + op.pc);
            fpRecord(d, 0, fp, count, false);
            save(slot, d);
        }
    }

    MC_NOINLINE void vectorOp(Op op) {
        uint slot = op.slot, lane = op.arg & BaseMask;
        bool quad = op.arg & 32;
        uint fp = quad ? Vector128Class : Vector64Class;
        uint k = op.kind == VectorKeep ? VLoad : vectorSelector(op);
        uint home = op.pc >> 24;
        uint out = home > VectorFrameLimit ? home - VectorRegBase : 0;
        if (k == VStore) {
            uint src = vectorInput(slot + 1, op.pc & 255, 0, fp);
            fpRecord(read(slot, 15), src, fp, 1, false);
            return;
        }
        if (k == VSplat) {
            uint src = read(slot, 15), width = widthShift(lane);
            if (!quad && width == 3) word32(0x9e670000u | (src << 5) | out);
            else word32((quad ? 0x4e000c00u : 0x0e000c00u) | (1u << (16 + width)) | (src << 5) | out);
        } else if (k == VLoad) {
            fpRecord(read(slot, 15), out, fp, 1, true);
            if (op.kind == VectorKeep) ++slot;
        } else {
            uint count = vectorArguments(k), live = forwardedOperand(op);
            uint inputClass = k == VJoin ? Vector64Class : fp;
            if (live > 1) moveVector(live - 1, 0, true);
            uint a = live == 1 ? 0 : vectorInput(slot, op.pc & 255, 0, inputClass);
            uint b = count < 2 || live == 2 ? 1 : vectorInput(slot + 1, (op.pc >> 8) & 255, 1, inputClass);
            uint c = count < 3 || live == 3 ? 2 : vectorInput(slot + 2, (op.pc >> 16) & 255, 2, inputClass);
            vectorArithmetic(k, lane, quad, out, a, b, c);
            if (k == VLow || k == VHigh || narrowVector(k)) fp = Vector64Class;
            if (longVector(k)) fp = Vector128Class;
        }
        if (out || op.kind == VectorForward) return;
        if (op.kind == VectorSave || op.kind == VectorSaveKeep) {
            if (home) fpRecord(frameBase(), 0, fp, 1, false, home - 1);
            else fpRecord(read(slot - 1, 15), 0, fp, 1, false);
            return;
        }
        uint d = dest(slot);
        address(d, pairBase + 16 * (held + slot));
        fpRecord(d, 0, fp, 1, false);
        save(slot, d);
    }

    MC_NOINLINE void pairOp(Op op) {
        if (op.kind == PairCast) { pairConvert(op); return; }
        uint slot = op.slot, t = op.arg & BaseMask, precision = precisionBits(t);
        if (op.kind == PairStore || op.kind == PairStoreKeep) {
            pairMemory(read(slot + 1, 15), 0, t, true);
            pairMemory(read(slot, 15), 0, t, false);
            if (op.kind == PairStoreKeep) savePair(slot, t);
            return;
        }
        if (op.kind == PairMake || op.kind == PairLiteral) {
            bool literal = op.kind == PairLiteral;
            toFP(0, literal ? 31 : read(slot, 15), t);
            toFP(1, read(slot + uint(!literal), 15), t);
            savePair(slot, t);
            return;
        }
        if (op.kind == PairBinary || op.kind == PairCall || op.kind == PairTruth) {
            bool test = op.kind == PairTruth, x = test || (op.arg & 32), y = op.arg & 64;
            uint k = op.arg >> 8;
            loadPairOperand(slot, 0, t, x);
            if (test) {
                toFP(2, 31, t);
                toFP(3, 31, t);
            } else loadPairOperand(slot + 1, 2, t, y);
            if (test || k == Eq || k == Ne) {
                word32(precision | 0x1e222000u); // fcmp v0, v2
                word32(precision | 0x1e230420u); // fccmp v1, v3, #0, eq
                uint d = dest(slot);
                setCondition((test ? k != 0 : k == Eq) ? 0 : 1, d);
                save(slot, d);
                return;
            }
            if (op.kind == PairCall) {
                uint live = slot < 7 ? slot : 7;
                for (uint j = 0; j < live; ++j) store(8 + j, body.locals + held + j);
                relocation(RuntimeFlag | (uint(k == '/') << 1) | uint(wideType(t)));
                word32(0x94000000u); // bl ___mulsc3, ___muldc3, ___divsc3 or ___divdc3
                for (uint j = 0; j < live; ++j) load(8 + j, body.locals + held + j);
            } else if (k == '+' || k == '-') {
                word32(precision | (k == '+' ? 0x1e222800u : 0x1e223800u));
                if (x && y) word32(precision | (k == '+' ? 0x1e232821u : 0x1e233821u));
                else if (y) word32(precision | (k == '+' ? 0x1e204061u : 0x1e214061u));
            } else {
                // Consume v0 before replacing it for real * complex.
                if (!x) word32(precision | 0x1e230801u);
                else word32(precision | (k == '*' ? 0x1e220821u : 0x1e221821u));
                word32(precision | (k == '*' ? 0x1e220800u : 0x1e221800u));
            }
        } else {
            uint src = read(slot, 15);
            pairMemory(src, 0, t, true);
            if (op.kind == PairReadKeep) ++slot;
            else if (op.kind == PairUnary) {
                if (op.arg & 256) word32(precision | 0x1e214000u); // fneg v0, v0
                word32(precision | 0x1e214021u);
            } else if (op.kind == PairUpdate) {
                word32(precision | 0x1e2e1002u); // fmov v2, #1
                word32(precision | (op.arg & 256 ? 0x1e223802u : 0x1e222802u));
                word32((wideType(t) ? 0xfd000002u : 0xbd000002u) | (src << 5));
                if (op.arg & 512) word32(precision | 0x1e204040u); // fmov v0, v2
            }
        }
        savePair(slot, t);
    }
    uint realOperands(Op op, uint bindings) {
        uint left = realInput(op.slot, op.arg, bindings);
        uint right = realInput(op.slot, op.arg, bindings, true);
        return precisionBits(op.arg) | (right << 16) | (left << 5);
    }
    void realBinary(Op op, uint out, uint bindings) {
        uint operands = realOperands(op, bindings);
        if (comparison(op.kind)) {
            word32(operands | 0x1e202000u); // fcmp
            setCondition(conditionCode(op.kind, op.arg), out);
            return;
        }
        uint inst = op.kind == '+' ? 0x1e202800u : op.kind == '-' ? 0x1e203800u :
                    op.kind == '*' ? 0x1e200800u : 0x1e201800u;
        word32(inst | operands | (bindings & ReturnFP ? 0 : 16));
        if (!(bindings & OutputFP)) fromFP(out, 16, op.arg);
    }
    void binary(Op op, uint out, uint regsForOp) {
        if (op.kind != OffsetPlus && op.kind != OffsetMinus && op.kind != Distance && floating(op.arg)) {
            realBinary(op, out, regsForOp);
            return;
        }
        uint a = input(op.slot, regsForOp);
        uint b = input(op.slot, regsForOp, true);
        uint regs = (b << 16) | (a << 5);
        uint sf = wideType(op.arg) ? 0x80000000u : 0;
        bool u = unsignedInteger(op.arg) || op.arg == Pointer;
        uint divide = u ? 0x1ac00800u : 0x1ac00c00u;
        uint inst = 0;
        switch (op.kind) {
            case OffsetPlus: case OffsetMinus: {
                sf = 0x80000000u;
                bool right = op.arg & 1, wide = op.arg & 2, zeroExtend = op.arg & 4;
                uint base = right ? b : a, index = right ? a : b, bytes = op.pc;
                if (bytes == 1 || bytes == 2 || bytes == 4 || bytes == 8) {
                    uint shift = bytes == 8 ? 3 : bytes == 4 ? 2 : bytes == 2 ? 1 : 0;
                    inst = (op.kind == OffsetPlus ? 0x8b000000u : 0xcb000000u) | (shift << 10);
                    if (!wide) inst |= zeroExtend ? 0x204000u : 0x20c000u; // uxtw or sxtw
                    regs = (index << 16) | (base << 5);
                } else {
                    // madd, smaddl or umaddl scales by the padded size, including odd strides.
                    sizeValue(17, bytes);
                    inst = wide ? 0x9b000000u : zeroExtend ? 0x9ba00000u : 0x9b200000u;
                    if (op.kind == OffsetMinus) inst |= 0x8000u;
                    regs = (17 << 16) | (base << 10) | (index << 5);
                }
                break;
            }
            case Distance:
                word32(0xcb000000u | regs | out);
                if (op.arg == 2 || op.arg == 4 || op.arg == 8) {
                    uint shift = op.arg == 8 ? 3 : op.arg == 4 ? 2 : 1;
                    word32(0x9340fc00u | (shift << 16) | (out << 5) | out);
                } else if (op.arg != 1) {
                    sizeValue(17, op.arg);
                    word32(0x9ad10c00u | (out << 5) | out); // sdiv xD, xD, x17
                }
                return;
            case '+': inst = 0x0b000000u; break;
            case '-': inst = 0x4b000000u; break;
            case '*': inst = 0x1b007c00u; break;
            case '/': inst = divide; break;
            case '%':
                word32(sf | divide | regs | 17);
                word32(sf | 0x1b008000u | (b << 16) | (a << 10) | (17 << 5) | out);
                return;
            case '&': inst = 0x0a000000u; break;
            case '|': inst = 0x2a000000u; break;
            case '^': inst = 0x4a000000u; break;
            case Shl: inst = 0x1ac02000u; break;
            case Shr: inst = u ? 0x1ac02400u : 0x1ac02800u; break;
            default:
                word32((sf ? 0xeb00001fu : 0x6b00001fu) | regs);
                setCondition(conditionCode(op.kind, op.arg), out);
                return;
        }
        word32(sf | inst | regs | out);
    }

    // src == 31 requests a zero fill. Ordinary initializers can have live
    // locals in x0..x7, whereas argument capture has free argument registers.
    void copyBytes(uint dst, uint src, uint tmp, uint bytes) {
        if (!bytes) return;
        if (src != 31 && bytes == 16) {
            fpRecord(src, 16, Vector128Class, 1, true);
            fpRecord(dst, 16, Vector128Class, 1, false);
            return;
        }
        if (src != 31 && (bytes == 1 || bytes == 2 || bytes == 4 || bytes == 8)) {
            uint scale = bytes == 1 ? 0 : bytes == 2 ? 1 : bytes == 4 ? 2 : 3;
            readMemory(scale, src, tmp);
            writeMemory(scale, dst, tmp);
            return;
        }
        literal(17, bytes, 0);
        if (src != 31) word32(0x38401400u | (src << 5) | tmp); // ldrb post-index
        word32(0x38001400u | (dst << 5) | (src == 31 ? 31 : tmp)); // strb post-index
        word32(0x71000631u); // subs w17, w17, #1
        word32(src == 31 ? 0x54ffffc1u : 0x54ffffa1u);
    }
    void initialize(Op op) {
        if (op.kind == CopyRecord || op.kind == CopyKeep) {
            // The byte loop advances its pointers. Work on a copy of
            // the destination so a surrounding expression can use it.
            if (!stacked(op.slot + 1)) {
                uint dst = 8 + op.slot;
                if (op.kind == CopyKeep) { move(16, dst); dst = 16; }
                copyBytes(dst, 9 + op.slot, 15, op.arg);
            } else {
                // The spilled source guarantees a frame. Borrow x14
                // for the byte being copied and restore its live slot.
                store(14, body.locals + held + 6);
                move(15, read(op.slot, 15));
                load(16, body.locals + held + op.slot + 1);
                copyBytes(15, 16, 14, op.arg);
                load(14, body.locals + held + 6);
            }
        } else {
            address(16, arrays() + op.arg);
            uint bytes = op.pc;
            if (op.kind == CopyString) {
                if (stacked(op.slot)) {
                    store(14, body.locals + held + 6);
                    copyBytes(16, read(op.slot, 15), 14, bytes);
                    load(14, body.locals + held + 6);
                } else copyBytes(16, 8 + op.slot, 15, bytes);
            }
            else {
                // Homogeneous arrays use one store per missing element.
                // Mixed struct gaps use the same loop at byte width.
                uint scale = op.slot, count = bytes >> scale;
                if (count == 1) writeMemory(scale, 16, 31);
                else {
                    literal(17, count, 0);
                    word32(0x3800061fu | (scale << 30) | (1u << (12 + scale))); // str zero, [x16], #width
                    word32(0x71000631u); // subs w17, w17, #1
                    word32(0x54ffffc1u); // b.ne .-8
                }
            }
        }
    }
    void capture(Op op) {
        move(15, read(op.slot, 15));
        address(16, workBase + op.pc);
        copyBytes(16, 15, 0, op.arg);
        uint d = dest(op.slot);
        address(d, workBase + op.pc);
        save(op.slot, d);
    }

    // The returned expression may refer to the last bytes of a readable
    // page. Load exactly the object size, including a partial final word.
    void returnValue(bool zero) {
        if (resultFP) {
            uint count = resultBytes ? resultBytes >> fpShift(resultFP) : 1;
            if (zero) {
                for (uint k = 0; k < count; ++k) toFP(k, 31, resultFP);
            } else if (resultBytes) fpRecord(8, 0, resultFP, count, true);
            else toFP(0, 8, resultFP);
        } else if (resultBytes > 16) {
            load(16, hiddenSlot());
            copyBytes(16, zero ? 31 : 8, 15, resultBytes);
        } else if (zero) {
            word32(0x52800000u);
            if (resultBytes > 8) word32(0x52800001u);
        } else if (!resultBytes) move(0, 8);
        else {
            for (uint i = 0; i < resultBytes;) {
                uint left = resultBytes - i, reg = i / 8, shift = (i % 8) * 8;
                uint scale = left >= 8 ? 3 : left >= 4 ? 2 : left >= 2 ? 1 : 0;
                uint inst = scale == 3 ? 0xf9400000u : scale == 2 ? 0xb9400000u :
                            scale == 1 ? 0x79400000u : 0x39400000u;
                word32(inst | ((i >> scale) << 10) | (8 << 5) | (shift ? 17 : reg));
                if (shift) word32(0xaa110000u | (shift << 10) | (reg << 5) | reg);
                i += 1u << scale;
            }
        }
        epilogue();
    }

    // Locals occupy eight-byte slots. Access the actual object width,
    // including volatile parameters and locals that never escape.
    void readMemory(uint mode, uint base, uint target, uint offset = 0) {
        uint scale = mode & 3;
        uint inst = scale == 0 ? 0x39400000u : scale == 1 ? 0x79400000u :
                    scale == 2 ? 0xb9400000u : 0xf9400000u;
        if (scale < 2 && !(mode & 4)) inst |= 0x00800000u; // ldrsb or ldrsh
        word32(inst | ((offset >> scale) << 10) | (base << 5) | target);
    }
    void writeMemory(uint scale, uint base, uint value, uint offset = 0) {
        uint inst = scale == 0 ? 0x39000000u : scale == 1 ? 0x79000000u :
                    scale == 2 ? 0xb9000000u : 0xf9000000u;
        word32(inst | ((offset >> scale) << 10) | (base << 5) | value);
    }
    void narrow(uint type, uint from, uint to) {
        uint inst = unsignedInteger(type) || halfPrecision(type) ? 0x53001c00u : 0x13001c00u;
        if (widthShift(type) == 1) inst |= 0x2000u;
        word32(inst | (from << 5) | to);
    }
    void wideOperand(uint dest, uint slot, uint type) {
        uint r = read(slot, 15);
        if (wideType(type)) move(dest, r);
        else if (unsignedInteger(type)) word32(0x2a0003e0u | (r << 16) | dest); // mov wD,wR
        else word32(0x93407c00u | (r << 5) | dest); // sxtw
    }
    MC_NOINLINE void checkedArithmetic(Op op) {
        // As with atomics, arguments have stack homes and x0..x5 are
        // available even when the surrounding expression has live slots.
        uint a = op.arg & 255, b = (op.arg >> 8) & 255, out = op.arg >> 16;
        uint scale = widthShift(out);
        bool ua = unsignedInteger(a), ub = unsignedInteger(b), u = unsignedInteger(out);
        bool sub = op.kind == SubOverflow;
        move(2, read(op.slot + 2, 15));
        if (op.kind != MulOverflow && scale >= 2 && scale == widthShift(a) &&
            scale == widthShift(b) && ua == u && ub == u) {
            // ADDS/SUBS set overflow directly for matching word widths.
            uint x = read(op.slot, 15), y = read(op.slot + 1, 16);
            uint inst = sub ? 0x6b000000u : 0x2b000000u;
            word32(inst | (scale == 3 ? 0x80000000u : 0) | (y << 16) | (x << 5) | 3);
            writeMemory(scale, 2, 3);
            setCondition(u ? (sub ? 3 : 2) : 6, 3); // lo, hs, vs
            save(op.slot, 3);
            return;
        }
        wideOperand(0, op.slot, a);
        wideOperand(1, op.slot + 1, b);
        // x4:x3 represents the exact mathematical result modulo 2^128.
        if (op.kind == MulOverflow) {
            word32(0x9b017c03u); // mul x3,x0,x1
            word32(!ua && !ub ? 0x9b417c04u : 0x9bc17c04u); // smulh or umulh
            if (ua != ub) {
                // A negative signed factor contributes -2^64 times
                // the other factor to the full unsigned product.
                word32(0x937ffc05u | (uint(ua) << 5)); // asr x5,signed,#63
                word32(0x8a0000a5u | (uint(ub) << 16)); // and x5,x5,unsigned
                word32(0xcb050084u); // sub x4,x4,x5
            }
        } else {
            if (!ua) word32(0x937ffc04u); // asr x4,x0,#63
            if (!ub) word32(0x937ffc25u); // asr x5,x1,#63
            word32(sub ? 0xeb010003u : 0xab010003u); // subs or adds
            word32((sub ? 0xda000004u : 0x9a000004u) |
                   ((ub ? 31u : 5u) << 16) | ((ua ? 31u : 4u) << 5)); // sbc or adc
        }
        // Always store the truncated low bits, even on overflow. Compare
        // the full value to the sign/zero extension of the stored result.
        writeMemory(scale, 2, 3);
        if (scale == 3) {
            word32(u ? 0xeb1f009fu : 0xeb83fc9fu); // cmp x4,xzr or cmp x4,x3,asr #63
        } else {
            word32((u ? 0xd3400065u : 0x93400065u) | (((8u << scale) - 1) << 10));
            word32(0xca050063u); // eor x3,x3,x5
            if (!u) word32(0xca85fc84u); // eor x4,x4,x5,asr #63
            word32(0xaa040063u); // orr x3,x3,x4
            word32(0xf100007fu); // cmp x3,#0
        }
        setCondition(1, 3);
        save(op.slot, 3);
    }
    // Use the AArch64 sequentially consistent mapping for all supported
    // orders. Each object is naturally aligned and accessed at its C width.
    void atomicRead(uint type, uint base, uint target) {
        uint scale = widthShift(type);
        word32(0x08dffc00u | (scale << 30) | (base << 5) | target); // ldar
        if (scale < 2 && !unsignedInteger(type)) narrow(type, target, target);
    }
    void atomicWrite(uint scale, uint base, uint value) {
        word32(0x089ffc00u | (scale << 30) | (base << 5) | value); // stlr
    }
    // Record expressions carry addresses. Keep the returned object
    // representation in the same expression arena as other call results.
    void atomicResult(Op op, uint reg) {
        if (op.arg & AtomicRecord) {
            address(16, workBase + op.pc);
            writeMemory(widthShift(op.arg), 16, reg);
            save(op.slot, 16);
        } else save(op.slot, reg);
    }
    MC_NOINLINE void atomicOp(Op op) {
        if (op.kind == AtomicFence) { word32(0xd5033bbfu); return; } // dmb ish
        // The parser forces stack homes for leaf arguments. x0..x5 are
        // scratch and live expression slots are in x8..x14 or on the stack.
        move(0, read(op.slot, 15));
        if (op.kind == AtomicLoad) {
            atomicRead(op.arg, 0, 2);
            atomicResult(op, 2);
            return;
        }
        if (op.kind == AtomicClear) { atomicWrite(0, 0, 31); return; } // stlrb wzr, [x0]
        if (op.kind == AtomicTestSet) word32(0x52800021u); // mov w1, #1
        else move(1, read(op.slot + 1, 15));
        uint scale = widthShift(op.arg), size = scale << 30;
        if (op.kind == AtomicStore) {
            if (op.arg & AtomicRecord) {
                readMemory(scale | 4, 1, 2);
                atomicWrite(scale, 0, 2);
                if (op.arg & AtomicNew) save(op.slot, 1);
            } else atomicWrite(scale, 0, 1);
            return;
        }
        uint sf = scale == 3 ? 0x80000000u : 0;
        if (op.kind == AtomicCAS) {
            // A weak operation may also retry on a lost reservation.
            // Only a value mismatch writes to *expected.
            move(5, read(op.slot + 2, 15));
            if (op.arg & AtomicRecord) readMemory(scale | 4, 5, 5);
            readMemory(scale | 4, 1, 3);
            word32(0x085ffc02u | size); // retry: ldaxr w2, [x0]
            word32(0x6b03005fu | sf);   // cmp w2, w3
            word32(0x540000a1u);        // b.ne mismatch
            word32(0x0804fc05u | size); // stlxr w4, w5, [x0]
            word32(0x35ffff84u);        // cbnz w4, retry
            word32(0x52800022u);        // mov w2, #1
            word32(0x14000004u);        // b done
            word32(0xd5033f5fu);        // mismatch: clrex
            writeMemory(scale, 1, 2);
            word32(0x52800002u);        // mov w2, #0
            save(op.slot, 2);
            return;
        }
        if (op.arg & AtomicRecord) readMemory(scale | 4, 1, 1);
        // Scale the signed element count once, before taking the
        // reservation. A failed exclusive store retries the update only.
        if ((op.kind == AtomicAdd || op.kind == AtomicSub) && op.pc > 1) {
            if (op.pc == 2 || op.pc == 4 || op.pc == 8 || op.pc == 16) {
                uint n = op.pc == 2 ? 1 : op.pc == 4 ? 2 : op.pc == 8 ? 3 : 4;
                word32(0xd3400021u | ((64 - n) << 16) | ((63 - n) << 10)); // lsl x1, x1, #n
            } else {
                literal(3, op.pc, 0);
                word32(0x9b037c21u); // mul x1, x1, x3
            }
        }
        // No memory traffic between the exclusive load and store.
        word32(0x085ffc02u | size); // retry: ldaxr w2, [x0]
        if (op.kind == AtomicExchange || op.kind == AtomicTestSet) move(3, 1);
        else {
            uint inst = op.kind == AtomicAdd ? 0x0b010043u : op.kind == AtomicSub ? 0x4b010043u :
                        (op.kind == AtomicAnd || op.kind == AtomicNand) ? 0x0a010043u :
                        op.kind == AtomicOr ? 0x2a010043u : 0x4a010043u;
            word32(inst | sf); // op w3, w2, w1
            if (op.kind == AtomicNand) word32(0x2a2303e3u | sf); // mvn w3, w3
        }
        word32(0x0804fc03u | size); // stlxr w4, w3, [x0]
        word32(op.kind == AtomicNand ? 0x35ffff84u : 0x35ffffa4u); // cbnz w4, retry
        if (op.kind == AtomicTestSet) {
            word32(0x7100005fu); // cmp w2, #0
            word32(0x1a9f07e2u); // cset w2, ne
        }
        uint result = op.arg & AtomicNew ? 3 : 2;
        if (scale < 2) narrow(op.arg, result, result);
        atomicResult(op, result);
    }
    // Load or store exactly the bytes intersecting a bit-field. A
    // three-byte range, for example, uses a halfword and a byte. For
    // initializers the mask excludes bytes with no initialized bits yet.
    void bitMemory(uint base, uint bytes, uint mask, bool write) {
        // An unaligned packed field of up to 64 bits can span nine
        // bytes. Keep the high byte in x4, independent of x0 and x1.
        if (bytes == 9) {
            if (write) writeMemory(0, base, 4, 8);
            else if (mask & 256) readMemory(4, base, 4, 8);
            else move(4, 31);
            bytes = 8;
            mask &= 255;
        }
        if (!write && mask != (1u << bytes) - 1) {
            move(0, 31);
            for (uint i = 0; i < bytes; ++i) {
                if (!(mask & (1u << i))) continue;
                readMemory(4, base, 1, i);
                word32(0xaa010000u | (i * 8 << 10)); // orr x0, x0, x1, lsl #shift
            }
            return;
        }
        for (uint i = 0; i < bytes;) {
            uint left = bytes - i;
            uint scale = left == 8 ? 3 : left >= 4 ? 2 : left >= 2 ? 1 : 0;
            uint reg = i ? 1 : 0;
            if (write) {
                if (i) word32(0xd340fc01u | (i * 8 << 16)); // lsr x1, x0, #shift
                writeMemory(scale, base, reg, i);
            } else {
                readMemory(scale | 4, base, reg, i);
                if (i) word32(0xaa010000u | (i * 8 << 10));
            }
            i += 1u << scale;
        }
    }
    void extractBits(uint bits) {
        uint low = bits & 7, high = low + fieldWidth(bits) - 1;
        uint inst = bits & FieldUnsigned ? 0xd3400000u : 0x93400000u;
        if (high < 64) word32(inst | (low << 16) | (high << 10) | 2); // ubfx/sbfx x2, x0
        else {
            word32(0x93c00082u | (low << 10)); // extr x2, x4, x0, #low
            if (fieldWidth(bits) < 64)
                word32(inst | ((fieldWidth(bits) - 1) << 10) | 0x42u); // ubfx/sbfx x2, x2
        }
    }
    void bitAccess(Op op) {
        uint bits = op.arg, bytes = fieldBytes(bits);
        uint base = read(op.slot, 16);
        uint mask = bits & FieldInitial ? bits >> 16 : (1u << bytes) - 1;
        bitMemory(base, bytes, mask, false);
        if (op.kind == ReadBits || op.kind == ReadBitsKeep) {
            extractBits(bits);
            save(op.slot + uint(op.kind == ReadBitsKeep), 2);
            return;
        }
        uint src;
        if (op.kind == UpdateBits) {
            extractBits(bits);
            bool dec = bits & (1u << 16);
            if (bits & FieldBoolean)
                word32(dec ? 0x52000043u : 0x52800023u); // eor w3, w2, #1 or mov w3, #1
            else word32(dec ? 0xd1000443u : 0x91000443u); // sub/add x3, x2, #1
            src = 3;
        } else src = read(op.slot + 1, 17);
        uint rotation = (0u - (bits & 7)) & 63;
        uint width = fieldWidth(bits);
        if (bytes == 9) {
            // BFXIL copies the remaining high bits into the low end of x4.
            word32(0xb3400004u | (rotation << 16) | ((width - 1) << 10) | (src << 5));
            width = rotation;
        }
        word32(0xb3400000u | (rotation << 16) | ((width - 1) << 10) | (src << 5)); // bfi x0
        bitMemory(base, bytes, mask, true);
        if (op.kind == WriteBitsKeep || (op.kind == UpdateBits && (bits & (1u << 17)))) extractBits(bits);
        if (op.kind != WriteBits) save(op.slot, 2);
    }
    void update(Op op) {
        uint place = op.arg & 255, type = (op.arg >> 8) & 63;
        bool decrement = op.arg & (1u << 14), prefix = op.arg & (1u << 15);
        uint old = read(op.slot, 15);
        if (place == Indirect) {
            move(16, old);
            readMemory(loadMode(type), 16, 15);
            old = 15;
        }
        uint step = op.pc;
        if (type == BoolType) {
            // Increment always produces one. Subtracting one and
            // converting back to _Bool toggles a canonical zero or one.
            if (decrement) word32(0x52000011u | (old << 5)); // eor w17, wOld, #1
            else word32(0x52800031u); // mov w17, #1
        } else if (floating(type)) {
            uint precision = precisionBits(type);
            toFP(16, old, type);
            word32(0x1e2e1011u | precision); // fmov #1.0
            word32((decrement ? 0x1e313a10u : 0x1e312a10u) | precision);
            fromFP(17, 16, type);
        } else if (step > 4095) {
            sizeValue(17, step);
            word32((decrement ? 0xcb110000u : 0x8b110000u) | (old << 5) | 17);
        } else {
            uint inst = decrement ? 0x51000000u : 0x11000000u;
            if (wideType(type)) inst |= 0x80000000u;
            word32(inst | (step << 10) | (old << 5) | 17);
        }
        if (type != BoolType && widthShift(type) < 2) narrow(type, 17, 17);
        if (place == Indirect) writeMemory(widthShift(type), 16, 17);
        else {
            uint reg = localRegister(place);
            if (reg == None) writeMemory(widthShift(type), frameBase(), 17, outgoing + place * 8);
            else move(reg, 17);
        }
        if (!optimized || !(op.arg & DiscardUpdate)) save(op.slot, prefix ? 17 : old);
    }

    void literal(uint d, uint low, uint high) {
        word32(0x52800000u | ((low & 65535) << 5) | d);
        if (low >> 16) word32(0x72a00000u | ((low >> 16) << 5) | d);
        if (high & 65535) word32(0xf2c00000u | ((high & 65535) << 5) | d);
        if (high >> 16) word32(0xf2e00000u | ((high >> 16) << 5) | d);
    }
    // Start with a zero or one fill and patch just the remaining halfwords.
    // A repeated rotated bit mask can instead use a single ORR with XZR.
    MC_NOINLINE void materialize(uint d, uint low, uint high) {
        if (!high && low < 65536) { word32(0x52800000u | (low << 5) | d); return; }
        if ((high == None || !high) && low >= 0xffff0000u) {
            word32((high ? 0x92800000u : 0x12800000u) | (~low << 5) | d);
            return;
        }
        uint width = high ? 64 : 32;
        U64 bits = low | (U64(high) << 32);
        uint zeros = 0, ones = 0, sf = high ? 0x80000000u : 0;
        for (uint s = 0; s < width; s += 16) {
            uint part = uint(bits >> s) & 65535;
            zeros += uint(part == 0);
            ones += uint(part == 65535);
        }
        if (zeros + 1 < width / 16 && ones + 1 < width / 16) {
            uint field = logicalMask(bits, width);
            if (field != None) { word32(sf | 0x320003e0u | field | d); return; }
        }
        uint fill = ones > zeros ? 65535 : 0;
        bool first = true;
        for (uint s = 0; s < width; s += 16) {
            uint part = uint(bits >> s) & 65535;
            if (part == fill && (!first || s + 16 < width)) continue;
            uint op = first ? (fill ? 0x12800000u : 0x52800000u) : 0x72800000u;
            if (first) part ^= fill;
            word32(op | sf | (s << 17) | (part << 5) | d);
            first = false;
        }
    }
    // Push and pop pairs in opposite order, always keeping SP 16-byte
    // aligned. An odd last pair uses XZR for the unused half.
    MC_NOINLINE void asmClobbers(uint mask, bool restore) {
        uint pairs[9], count = 0;
        for (uint r = 8; r <= 28; ++r) {
            if (!(mask & (1u << r))) continue;
            uint first = r++;
            while (r <= 28 && !(mask & (1u << r))) ++r;
            pairs[count++] = first | ((r > 28 ? 31 : r) << 10);
        }
        for (uint j = 0; j < count; ++j)
            word32(restore ? 0xa8c103e0u | pairs[count - 1 - j] : 0xa9bf03e0u | pairs[j]);
    }
    void lower(Op op, uint bindings) {
        if (op.kind >= AsmWord1 && op.kind <= AsmWord3) {
            word32(op.arg);
            if (op.kind >= AsmWord2) word32(op.slot);
            if (op.kind == AsmWord3) word32(op.pc);
            return;
        }
        if (op.kind >= PairRead && op.kind <= PairCall) { pairOp(op); return; }
        if (op.kind >= VectorOp && op.kind <= VectorForward) { vectorOp(op); return; }
        if (atomicBuiltin(op.kind)) { atomicOp(op); return; }
        if (overflowBuiltin(op.kind)) { checkedArithmetic(op); return; }
        uint output = (bindings >> OutputReg) & 31;
        uint d = output ? output - 1 : dest(op.slot);
        switch (op.kind) {
            case NoOp: return;
            // The nested block shares the existing stack frame. Only
            // the live register prefix needs a save. Earlier spills and
            // 16-byte vector or complex slots stay at their old offsets.
            case EnterExpr:
                for (uint j = 0; j < op.arg && j < 7; ++j) store(8 + j, body.locals + op.slot + j);
                held = op.slot + op.arg;
                return;
            case ExitExpr:
                held = op.slot;
                if (!isVoid(op.pc)) save(op.arg, 8);
                for (uint j = 0; j < op.arg && j < 7; ++j) load(8 + j, body.locals + held + j);
                return;
            case TempOffset: held = op.arg; return;
            case MoveTemp: {
                uint reg = read(op.arg, 15);
                if (output) move(d, reg);
                else save(op.slot, reg);
                return;
            }
            case AsmBarrier: return;
            case AsmCall: relocation(op.arg); word32(0x94000000u); return;
            case AsmEdges:
                // The template targets these entries by word offset. Neither
                // MOVZ nor B changes an outgoing flag constraint.
                for (uint j = 0; j <= op.arg; ++j) {
                    word32(0x52800010u | (j << 5));
                    word32(0x14000001u | ((op.arg - j) << 1));
                }
                return;
            case AsmSkip:
                word32(0x7100001fu | (op.pc << 10) | (read(op.slot, 15) << 5));
                word32(0x54000001u);
                return;
            case AsmInput: move(op.arg, read(op.slot, 15)); return;
            case AsmSave: case AsmRestore: asmClobbers(op.arg, op.kind == AsmRestore); return;
            case AsmFlag: setCondition(op.arg, d); break;
            case AsmOutput:
                if (op.pc) move(d, op.arg);
                else word32(0x2a0003e0u | (op.arg << 16) | d);
                break;
            case ScaledAdd: {
                uint r = input(op.slot, bindings);
                word32(op.arg | (r << 16) | (r << 5) | d);
                break;
            }
            case AluImmediate:
                word32(op.arg | (input(op.slot, bindings) << 5) | d);
                break;
            case CompareImmediate:
                word32(op.arg | (input(op.slot, bindings) << 5));
                if (op.pc == None) return;
                setCondition(op.pc, d);
                break;
            case CompareFlags: {
                if (floating(op.arg)) word32(realOperands(op, bindings) | 0x1e202000u);
                else {
                    uint a = input(op.slot, bindings), b = input(op.slot, bindings, true);
                    word32((wideType(op.arg) ? 0xeb00001fu : 0x6b00001fu) | (b << 16) | (a << 5));
                }
                return;
            }
            case LabelAddress:
                if (limit <= (1u << 18)) word32(0x10000000u | d); // adr xd, target
                else {
                    // A function can exceed ADR's one MiB reach. Address
                    // this instruction, then add a full signed byte delta.
                    word32(0x10000010u); // adr x16, .
                    word32(0x5280000fu); // movz w15, #lo
                    word32(0x72a0000fu); // movk w15, #hi, lsl #16
                    word32(0x8b2fc200u | d); // add xd, x16, w15, sxtw
                }
                break;
            case IndirectJump: word32(0xd61f0000u | (read(op.slot, 15) << 5)); return;
            case JumpCondition: word32(0x54000000u | op.slot); return;
            case RegisterUpdate: word32(op.arg); return;
            case Literal:
                if (optimized) materialize(d, op.arg, op.pc);
                else literal(d, op.arg, op.pc);
                break;
            case TableIndex32: case TableIndex64: {
                uint sf = op.kind == TableIndex64 ? 0x80000000u : 0;
                U64 base = caseKey(op);
                if (base) {
                    uint sub = addField(base);
                    uint add = addField(sf ? U64(0) - base : U64(0u - op.slot));
                    if (sub != None) word32(sf | 0x51000108u | sub);
                    else if (add != None) word32(sf | 0x11000108u | add);
                    else {
                        materialize(15, op.slot, op.pc);
                        word32(sf | 0x4b0f0108u); // sub w8/x8, w8/x8, w15/x15
                    }
                }
                word32(sf | 0x7100011fu | (op.arg << 10)); // cmp w8/x8, #span
                return;
            }
            case TableSlot:
                if (op.pc) {
                    // The guard bounded the index to 4095. UXTW also
                    // discards the upper half of a narrow selector.
                    word32(0x1000006fu); // adr x15, .+12
                    word32(0x8b2849efu); // add x15, x15, w8, uxtw #2
                    word32(0xd61f01e0u); // br x15
                }
                word32(0x14000000u);
                return;
            case Match32: case Match64: case CaseCompare32: case CaseCompare64: {
                uint sf = op.kind == Match64 || op.kind == CaseCompare64 ? 0x80000000u : 0;
                if (!op.pc && op.slot <= 4095)
                    word32(sf | 0x7100011fu | (op.slot << 10)); // cmp w8/x8, #imm
                else {
                    literal(15, op.slot, op.pc);
                    word32(sf | 0x6b0f011fu); // cmp w8/x8, w15/x15
                }
                if (op.kind == Match32 || op.kind == Match64) word32(0x54000000u); // b.eq
                return;
            }
            case MatchRange32: case MatchRange64: {
                // CaseCompare compared x8 with the upper endpoint. If x8
                // is above it, set Z and clear C. Otherwise compare x8
                // with the lower bound. A hit has C set. On a miss Z
                // distinguishes the upper subtree from the lower one.
                uint sf = op.kind == MatchRange64 ? 0x80000000u : 0;
                if (!op.pc && op.slot < 32)
                    word32(sf | 0x7a409904u | (op.slot << 16)); // ccmp w8/x8, #low, #4, ls
                else {
                    literal(15, op.slot, op.pc); // movz/movk preserve flags
                    word32(sf | 0x7a4f9104u); // ccmp w8/x8, w15/x15, #4, ls
                }
                word32(0x54000002u); // b.hs
                return;
            }
            case Load: {
                uint var = op.arg & 255, t = op.arg >> 8;
                uint field = parameterFP(var), reg = localRegister(var);
                if (field) {
                    if (!(bindings & ReturnFP)) fromFP(d, field - 1, t);
                    else if (field != 1) word32(0x1e204000u | precisionBits(t) | ((field - 1) << 5)); // fmov to v0
                } else if (reg == None)
                    readMemory(indirectValue(t) ? 3 : loadMode(t), frameBase(), d, outgoing + var * 8);
                else {
                    move(d, reg);
                    if (widthShift(t) < 2) narrow(t, d, d);
                }
                break;
            }
            case Store: {
                uint r = read(op.slot, 15), var = op.arg & 255;
                uint reg = localRegister(var);
                if (reg == None) writeMemory(op.arg >> 8, frameBase(), r, outgoing + var * 8);
                else move(reg, r);
                return;
            }
            case LocalAddress: address(d, outgoing + op.arg * 8); break;
            case ArrayAddress: address(d, arrays() + op.arg); break;
            case SizeProduct: {
                uint left = read(op.slot, 15);
                uint right = read(op.slot + 1, 16);
                checkedSize(left, right, d);
                break;
            }
            case MeasureArray: measureArray(op.slot, op.arg, op.pc); return;
            case AllocateArray: allocateArray(op); return;
            case ArrayBytes: load(d, sizeSlot(op.arg)); break;
            case LabelTarget:
                if (!body.dynamicArrays) return;
                // fall through
            case RestoreStack:
                if (op.arg == None) word32(0x9100027fu); // mov sp, x19
                else {
                    load(15, op.arg);
                    word32(0xd10001ffu | (outgoing << 10)); // sub sp, x15, #outgoing
                }
                return;
            case FieldAddress: {
                uint base = input(op.slot, bindings);
                if (op.arg <= 4095) word32(0x91000000u | (op.arg << 10) | (base << 5) | d);
                else {
                    literal(17, op.arg, 0);
                    word32(0x8b110000u | (base << 5) | d);
                }
                break;
            }
            case ThreadAddress:
                // Darwin's TLV thunk preserves x8..x15, including live
                // expression slots. x0 carries both descriptor and result.
                relocation(ObjectFlag | op.arg);
                word32(0x90000000u); // adrp x0, name@TLVPPAGE
                word32(0xf9400000u); // ldr x0, [x0, name@TLVPPAGEOFF]
                word32(0xf9400011u); // ldr x17, [x0]
                word32(0xd63f0220u); // blr x17
                move(d, 0);
                break;
            case GlobalAddress:
                relocation(ObjectFlag | op.arg);
                word32(0x90000000u | d); // adrp
                // External data needs a load through the GOT. Definitions
                // in this object can use the symbol's page offset directly.
                word32((needsGOT(fs[op.arg]) ? 0xf9400000u : 0x91000000u) | (d << 5) | d);
                break;
            case StringAddress:
                if (op.arg == FunctionNameTarget) body.functionName = 1;
                relocation(LiteralFlag | op.arg);
                word32(0x90000000u | d); // adrp
                word32(0x91000000u | (d << 5) | d); // add page offset
                break;
            case ReadMemory: case ReadKeep: {
                uint base = input(op.slot, bindings);
                if (op.kind == ReadKeep) d = dest(++op.slot);
                if (isAtomic(op.arg)) atomicRead(op.arg, base, d);
                else readMemory(loadMode(op.arg), base, d, op.pc);
                break;
            }
            case FillRange: {
                // The converted initializer and destination have no further
                // uses. Keep the value live and advance the address in place.
                uint base = read(op.slot, 15), value = read(op.slot + 1, 16);
                uint scale = op.arg & 3;
                literal(17, op.pc, 0);
                if (op.arg & AtomicQual) atomicWrite(scale, base, value);
                else writeMemory(scale, base, value);
                word32(0x91000000u | (1u << (10 + scale)) | (base << 5) | base);
                word32(0x71000631u); // subs w17,w17,#1
                word32(0x54ffffa1u); // b.ne back three instructions
                return;
            }
            case WriteMemory: case WriteKeep: {
                uint base = read(op.slot, 15), value = read(op.slot + 1, 16);
                if (op.arg & AtomicQual) atomicWrite(op.arg & 3, base, value);
                else writeMemory(op.arg, base, value);
                if (op.kind == WriteKeep) save(op.slot, value);
                return;
            }
            case Update: update(op); return;
            case ReadBits: case ReadBitsKeep: case WriteBits: case WriteBitsKeep: case UpdateBits:
                bitAccess(op);
                return;
            case ClassifyReal: case RealSign: case RealNaN: case RealInfinite: case RealFinite: case RealNormal: {
                uint r = read(op.slot, 15);
                bool wide = wideType(op.arg), small = halfPrecision(op.arg);
                if (op.kind == RealSign) {
                    word32((wide ? 0xd37ffc00u : small ? 0x530f3c00u : 0x531f7c00u) | (r << 5) | d);
                    break;
                }
                // Inspect raw bits, including signaling NaNs. The category
                // numbers match the FP_* macros in the math header.
                // Left-justify the magnitude, then extract the exponent.
                word32((wide ? 0xd37ff810u : small ? 0x530f3810u : 0x531f7810u) | (r << 5));
                uint infinity = wide ? 0xd2fffc11u : small ? 0x52bf0011u : 0x52bfe011u;
                uint compare = wide ? 0xeb11021fu : 0x6b11021fu;
                if (op.kind == RealNaN || op.kind == RealInfinite || op.kind == RealFinite) {
                    word32(infinity);
                    word32(compare);
                    setCondition(op.kind == RealNaN ? 8 : op.kind == RealInfinite ? 0 : 3, d); // hi, eq, lo
                    break;
                }
                word32(wide ? 0xd375fe11u : small ? 0x531b7e11u : 0x53187e11u);
                if (op.kind == RealNormal) {
                    // Normal iff 0 < exponent < max, one unsigned range check.
                    word32(0x51000631u); // sub w17, w17, #1
                    word32(0x7100023fu | ((wide ? 2046u : small ? 30u : 254u) << 10));
                    setCondition(3, d);
                    break;
                }
                word32(0x7100023fu); // cmp w17, #0
                setCondition(0, d); // eq
                word32(0x11001000u | (d << 5) | d); // normal 4, subnormal 5
                word32(0x52800071u); // mov w17, #3
                word32(wide ? 0xf100021fu : 0x7100021fu);
                uint select = 0x1a800220u | (d << 16) | d; // csel wD, w17, wD, eq
                word32(select);
                word32(infinity);
                word32(compare);
                word32(0x52800051u); // mov w17, #2
                word32(select);
                word32(0x52800031u); // mov w17, #1
                word32(select | 0x8000u); // hi
                break;
            }
            case BitQuery: {
                uint r = input(op.slot, bindings), k = queryKind(op.arg);
                bool wide = wideType(queryType(op.arg));
                uint sf = wide ? 0x80000000u : 0;
                if (k == Popcount || k == Parity) {
                    // fmov s16,wN clears the high bytes before cnt.8b.
                    toFP(16, r, wide ? DoubleType : FloatType);
                    word32(0x0e205a10u); // cnt v16.8b,v16.8b
                    word32(0x0e31ba10u); // addv b16,v16.8b
                    word32(0x0e013e00u | d); // umov wD,v16.b[0]
                    if (k == Parity) word32(0x12000000u | (d << 5) | d);
                } else {
                    if (k == Ffs || k == Ctz) {
                        word32(sf | 0x5ac00000u | (r << 5) | d); // rbit
                        r = d;
                    }
                    word32(sf | (k == Clrsb ? 0x5ac01400u : 0x5ac01000u) | (r << 5) | d); // cls or clz
                    if (k == Ffs) {
                        // A zero input has exactly width leading zeroes.
                        word32(0x7100001fu | ((wide ? 64u : 32u) << 10) | (d << 5));
                        word32(0x1a8007e0u | (d << 16) | d); // csinc wD,wzr,wD,eq
                    }
                }
                break;
            }
            case BSwap16: case BSwap32: case BSwap64: {
                uint r = read(op.slot, 15);
                uint inst = op.kind == BSwap16 ? 0x5ac00400u : op.kind == BSwap32 ? 0x5ac00800u : 0xdac00c00u;
                word32(inst | (r << 5) | d); // rev16 w, rev w, rev x
                break;
            }
            case Narrow: narrow(op.arg, input(op.slot, bindings), d); break;
            case ConvertReal: convertReal(op, d, bindings); break;
            case Extend: {
                uint r = input(op.slot, bindings);
                // A w-register write clears the high word, even for mov wD,wD.
                if (op.arg) word32(0x2a0003e0u | (r << 16) | d);
                else word32(0x93407c00u | (r << 5) | d); // sxtw
                break;
            }
            case ZeroArray: case CopyString: case CopyRecord: case CopyKeep: initialize(op); return;
            case Neg: case '~': case '!': case ToBool: {
                uint r = input(op.slot, bindings);
                if (floating(op.arg)) {
                    if (op.kind == Neg)
                        word32((wideType(op.arg) ? 0xd2410000u : halfPrecision(op.arg) ? 0x52110000u : 0x52010000u) |
                               (r << 5) | d);
                    else {
                        toFP(16, r, op.arg);
                        word32(0x1e202208u | precisionBits(op.arg)); // fcmp #0.0
                        setCondition(conditionCode(op.kind, op.arg), d);
                    }
                    break;
                }
                uint sf = op.arg ? 0x80000000u : 0;
                if (op.kind == Neg) word32(sf | 0x4b0003e0u | (r << 16) | d);
                else if (op.kind == '~') word32(sf | 0x2a2003e0u | (r << 16) | d);
                else {
                    word32((op.arg ? 0xf100001fu : 0x7100001fu) | (r << 5));
                    setCondition(conditionCode(op.kind, op.arg), d);
                }
                break;
            }
            case CaptureRecord: capture(op); return;
            case VectorMemory: transferVectors(op); return;
            case PassPromoted: pass(op.slot, op.arg, argumentAt(op.pc)); return;
            case PassVarArg:
                // Darwin uses a full eight-byte slot for each unnamed scalar.
                // Clear the high half even after reusing a pointer's slot. In
                // particular, some variadic APIs accept a bare 0 as a sentinel.
                if (!indirectValue(op.arg) && widthShift(op.arg) < 3) {
                    uint src = read(op.slot, 15);
                    word32(0x2a0003efu | (src << 16)); // mov w15, wSrc
                    writeMemory(3, 31, 15, op.pc);
                } else pass(op.slot, op.arg, Argument{8, op.pc, argumentWords(records, op.arg), 0});
                return;
            case FirstVarArg: incomingAddress(d, firstVarArg); break;
            case ReadVarArg: {
                uint list = read(op.slot, 15);
                uint words = argumentWords(records, op.arg);
                uint step = words ? words * 8 : 8;
                readMemory(3, list, 16);
                if (words && typeAlignment(records, op.arg) > 8) {
                    word32(0x91003e10u); // add x16, x16, #15
                    word32(0x927cee10u); // and x16, x16, #-16
                }
                word32(0x91000211u | (step << 10)); // add x17, x16, #step
                writeMemory(3, list, 17);
                if (!indirectValue(op.arg)) readMemory(loadMode(op.arg), 16, d);
                else if (!words) readMemory(3, 16, d);
                else move(d, 16);
                break;
            }
            case Invoke: case InvokeDiscard: case TailCall:
                call(op, output, (bindings >> LeftReg) & 15);
                return;
            case TailExit:
                restoreFrame();
                if (op.arg & IndirectCall) word32(0xd61f0220u); // br x17
                else {
                    relocation(op.arg);
                    word32(0x14000000u); // b, ARM64_RELOC_BRANCH26
                }
                return;
            case Jump: word32(0x14000000u); return;
            case TestBit:
                word32(op.pc | input(op.slot, bindings));
                return;
            case JumpZero: case JumpNonzero: case JumpZero64: case JumpNonzero64: {
                uint r = input(op.slot, bindings);
                uint sf = op.kind == JumpZero64 || op.kind == JumpNonzero64 ? 0x80000000u : 0;
                uint nz = op.kind == JumpNonzero || op.kind == JumpNonzero64 ? 0x01000000u : 0;
                word32(0x34000000u | sf | nz | r); // cbz / cbnz, W or X register
                return;
            }
            case Ret:
                if (op.arg) epilogue();
                else returnValue(false);
                return;
            case RetVoid: epilogue(); return;
            case RetZero: returnValue(true); return;
            default: binary(op, d, bindings); break;
        }
        if (!output && !(bindings & OutputFP)) save(op.slot, d);
    }
    // Long conditional branches reserve a second word during lowering.
    // Shorten them before fixing any displacements. A backward target
    // has already moved. A forward target can only get closer as more
    // intervening branches shrink, so one forward walk is sufficient.
    MC_NOINLINE void shortenBranches() {
        uint dropped = 0, reloc = 0, head = None;
        for (uint j = 0; j < body.ops; ++j) {
            uint start = ir[j].pc, end = j + 1 < body.ops ? ir[j + 1].pc : body.words;
            ir[j].pc = start - dropped;
            if (start == end) continue;
            uint k = ir[j].kind;
            bool shorten = false;
            if (!plainBranch(k) && branch(k) && code[end - 1] == 0x14000000u) {
                uint reach = k == TestBit ? 1u << 13 : 1u << 18;
                uint target = ir[j].arg;
                // The branch itself is at end-2. Dropping the next
                // word also brings each forward target one word closer.
                shorten = target > j ? ir[target].pc - end + 1 < reach :
                          end - 2 - dropped - ir[target].pc <= reach;
            }
            // Relocations are in emission order. No relocation names
            // the extra branch word. Rebuild the shared return chain
            // with the new word indices before emitting the epilogue.
            while (reloc < body.relocs && relocs[reloc].word < end)
                relocs[reloc++].word -= dropped;
            if (dropped)
                for (uint i = start; i < end - uint(shorten); ++i) code[i - dropped] = code[i];
            dropped += uint(shorten);
            if (sharedExit && (k == Ret || k == RetVoid || k == RetZero)) {
                uint at = end - dropped - 1;
                code[at] = head;
                head = at;
            }
        }
        exits = head;
        body.words -= dropped;
    }
    void generate(Symbol f, bool optimize, DEV const Op *module) {
        optimized = optimize;
        relocLimit = f.end - codeStart(f);
        if (f.attrs.flags & AssemblyBody) {
            for (uint j = 0; j < body.ops; ++j) lower(ir[j], 0);
            return;
        }
        prologue(f);
        if (optimize) coalesce();
        // A bit test has a signed 14-bit word displacement. Other
        // conditional branches have 19 bits. Where the function bound
        // can exceed either reach, invert that test over a full-range B.
        bool longBranches = limit > (1u << 18);
        bool longBits = limit > (1u << 13), reserved = false;
        bool needsExit = body.ops == 1 || ir[body.ops - 2].kind != Ret;
        for (uint j = 0; j < body.ops; ++j) {
            Op op = ir[j];
            uint bindings = op.kind;
            op.kind &= OpcodeMask;
            ir[j].kind = op.kind;
            ir[j].pc = body.words;
            if (branch(op.kind) && op.arg == body.ops - 1) needsExit = true;
            if (op.kind != RetZero || needsExit) {
                // Keep one PC for the whole expansion. Branch targets and
                // the caller's debug rows retain their original IR indices.
                uint parts = op.kind == InlineSequence ? op.pc : 1;
                for (uint k = 0; k < parts; ++k) {
                    Op part = op.kind == InlineSequence ? atCallSite(module[op.arg + k], op.slot) : op;
                    lower(part, bindings);
                }
            }
            bool far = op.kind == TestBit ? longBits : longBranches;
            if (far && !plainBranch(op.kind) && branch(op.kind) && !body.diag.error) {
                word32(0x14000000u);
                reserved = true;
            }
        }
        if (body.diag.error) return;
        if (reserved && optimize) shortenBranches();
        uint endPC = body.words;
        if (sharedExit && exits != None) {
            // Return values are already in their ABI registers. Share one
            // restore sequence and let the last return fall through to it.
            if (exits != None && exits + 1 == body.words) exits = code[--body.words];
            while (exits != None) {
                uint at = exits;
                exits = code[at];
                code[at] = 0x14000000u | (body.words - at);
            }
            sharedExit = false;
            epilogue();
        }
        // The branch is the final word of its IR op, after any spill reload.
        // A shared tail exit can replace the implicit return of a void
        // function, so even the very last IR op may need a displacement.
        for (uint j = 0; j < body.ops; ++j) {
            Op op = ir[j];
            if (op.kind == LabelAddress) {
                uint delta = ir[op.arg].pc - op.pc;
                if (!longBranches) code[op.pc] |= (delta & 0x7ffffu) << 5;
                else {
                    code[op.pc + 1] |= ((delta << 2) & 65535) << 5;
                    code[op.pc + 2] |= ((delta << 2) >> 16) << 5;
                }
                continue;
            }
            if (!branch(op.kind)) continue;
            uint pc = (j + 1 < body.ops ? ir[j + 1].pc : endPC) - 1;
            uint delta = ir[op.arg].pc - pc;
            if (code[pc] == 0x14000000u) {
                if (!plainBranch(op.kind)) {
                    uint flip = testJump(op.kind) || op.kind == TestBit ? 1u << 24 : 1;
                    code[pc - 1] ^= flip | (2u << 5);
                }
                code[pc] |= delta & 0x03ffffffu;
            } else {
                uint mask = op.kind == TestBit ? 0x3fffu : 0x7ffffu;
                code[pc] |= (delta & mask) << 5;
            }
        }
    }
};

inline void lowerFunction(DEV const Symbol *fs, DEV Body *bodies, DEV Op *ir,
                          DEV uint *code, DEV Reloc *relocs, DEV const Records *records,
                          uint id, uint optimize, bool siblingCalls, bool expand, bool summarize) {
    Symbol f = fs[id];
    if (!f.begin || !bodies[id].used || bodies[id].diag.error) return;
    Arm64 a = {code + f.codeBase, relocs + codeStart(f), fs, ir + f.irBase,
               records, codeLimit(f), 0, 0, 0, 0, 0, bodies[id]};
    if (optimize) {
        if (expand && a.body.inlineCount && expandCalls(a.ir, a.body, irLimit(f), a.code, ir)) {
            // Newly exposed constant arguments can eliminate stores,
            // branches and more calls before register allocation.
            simplifyBody(a.ir, a.body, fs[id], a.code);
            if (summarize && !f.local && !a.body.references)
                a.body.leaf = prepareLeaf(fs[id], a.body, a.ir, true);
        }
        // Inlining or tail selection can leave the caller free to use
        // x0..x7. Locals above those slots can still be hot in a loop.
        if (siblingCalls) a.selectTails(f, optimize >= 2);
        a.allocated = savedLocals(a.ir, a.body, f, a.code, a.limit, a.stackLocals() ? 0 : 8);
        optimizeFunction(a.ir, a.body.ops);
        a.sharedExit = a.linkBytes() != 0 || a.allocated != 0;
    }
    a.generate(f, optimize, ir);
    a.body.tailCalls = a.tails;
    bodies[id] = a.body;
}
} // namespace mc
