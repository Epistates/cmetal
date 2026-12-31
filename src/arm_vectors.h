#pragma once
#include "neon.h"

namespace mc {
// Rd = Rn = v0, Rm = v1. Three-input operations read v0, v1, v2.
// The Q bit and element size are supplied by the caller.
MC_NOINLINE inline uint vectorFloatInst(uint k) {
    switch (k) {
        case '+': return 0x0e21d400u; // FADD
        case '-': return 0x0ea1d400u;
        case '*': return 0x2e21dc00u;
        case '/': return 0x2e21fc00u;
        case Neg: return 0x2ea0f800u;
        case Eq: case Ne: return 0x0e21e400u;
        case '>': case '<': return 0x2ea1e400u;
        case Ge: case Le: return 0x2e21e400u;
        case VAbs: return 0x0ea0f800u;
        case VAbd: return 0x2ea1d400u;
        case VSqrt: return 0x2ea1f800u;
        case VMin: return 0x0ea1f400u;
        case VMax: return 0x0e21f400u;
        case VFma: return 0x0e22cc20u;
        case VFms: return 0x0ea2cc20u;
        default: return 0;
    }
}
MC_NOINLINE inline uint vectorIntInst(uint k, bool uns) {
    uint u = uns ? 0x20000000u : 0;
    switch (k) {
        case '+': return 0x0e218400u;
        case '-': return 0x2e218400u;
        case '*': return 0x0e219c00u;
        case Neg: return 0x2e20b800u;
        case Eq: case Ne: return 0x2e218c00u;
        case '>': case '<': return 0x0e213400u | u;
        case Ge: case Le: return 0x0e213c00u | u;
        case Shl: case Shr: case VShift: return 0x0e214400u | u;
        case VMin: return 0x0e216c00u | u;
        case VMax: return 0x0e216400u | u;
        case VQAdd: return 0x0e210c00u | u;
        case VQSub: return 0x0e212c00u | u;
        case VAbs: return 0x0e20b800u;
        case VAbd: return 0x0e217400u | u;
        case VHAdd: return 0x0e210400u | u;
        case VRHAdd: return 0x0e211400u | u;
        case VHSub: return 0x0e212400u | u;
        case VAddLong: return 0x0e210000u | u;
        case VSubLong: return 0x0e212000u | u;
        case VMulLong: return 0x0e21c000u | u;
        case VAbdLong: return 0x0e217000u | u;
        case VQAbs: return 0x0e207800u;
        case VQNeg: return 0x2e207800u;
        case VTest: return 0x0e218c00u;
        case VCount: return 0x0e205800u;
        case VLeading: return 0x2e204800u;
        case VSignBits: return 0x0e204800u;
        case VRev16: return 0x0e201800u;
        case VRev32: return 0x2e200800u;
        case VRev64: return 0x0e200800u;
        default: return 0;
    }
}
// Interleaved LD2..4 and ST2..4, contiguous LD1/ST1 lists, duplicate
// loads and exact-lane transfers. The register list always begins at v0.
inline uint vectorMemoryInst(uint k, uint width, bool quad, uint base) {
    uint count = vectorCount(k), q = uint(quad) << 30;
    uint memory = (base << 5) | (uint(!vectorWrite(k)) << 22);
    uint list = (((count - 1) & 1) << 21) | (((count - 1) & 2) << 12);
    if (k < VInterleaveLoad)
        return 0x0d00c000u | q | memory | list | (width << 10);
    if (vectorLaneAccess(k)) {
        uint byte = (k & 15) << width;
        uint op = !width ? 0 : width == 1 ? 0x4000 : width == 2 ? 0x8000 : 0x8400;
        return 0x0d000000u | memory | list | op | ((byte & 7) << 10) | ((byte & 8) << 27);
    }
    // A one-element vector has no interleave. Use the contiguous form.
    bool contiguous = k >= VLoadList || (!quad && width == 3);
    uint op = 4 * (4 - count) + (contiguous ? 2 : 0);
    return 0x0c000000u | q | memory | (op << 12) | (width << 10);
}

// Logical operations use byte encodings regardless of the lane type.
inline uint vectorBitInst(uint k) {
    switch (k) {
        case '~': return 0x2e205800u;
        case '&': return 0x0e211c00u;
        case '|': return 0x0ea11c00u;
        case '^': return 0x2e211c00u;
        case VClear: return 0x0e611c00u;
        case VOrNot: return 0x0ee11c00u;
        case VSelect: return 0x2e621c20u;
        default: return 0;
    }
}
} // namespace mc
