#pragma once
#include "core.h"

namespace mc {
// Vector operators and the arm_neon.h builtins share one selector. Keep
// single-character and comparison tokens where the C operation is identical.
enum NeonAction : uint {
    VLoad = 512, VStore, VSplat, VLow, VHigh, VJoin, VSelect, VClear, VOrNot,
    VAbs, VSqrt, VMax, VMin, VQAdd, VQSub, VQAbs, VQNeg, VCount, VLeading,
    VSignBits, VTest, VShift, VRev16, VRev32, VRev64, VFma, VFms,
    VAbd, VHAdd, VRHAdd, VHSub,
    VAddLong, VSubLong, VMulLong, VAbdLong, VMoveLong,
    VNarrow, VQNarrow, VQUnsigned,
    // Immediates use four adjacent selector bits. The lane transfer
    // families also encode the number of consecutive SIMD registers.
    VExtract = 576, VLoadDup = 592, VInterleaveLoad = 596, VInterleaveStore = 600,
    VLoadLane = 608, VStoreLane = 672, VLoadList = 736, VStoreList = 740, VMemoryEnd = 744
};
inline bool longVector(uint k) { return k >= VAddLong && k <= VMoveLong; }
inline bool narrowVector(uint k) { return k >= VNarrow && k <= VQUnsigned; }
inline bool extractVector(uint k) { return k >= VExtract && k < VExtract + 16; }
inline bool vectorMemory(uint k) { return k >= VLoadDup && k < VMemoryEnd; }
inline bool vectorLaneAccess(uint k) { return k >= VLoadLane && k < VLoadList; }
inline uint vectorCount(uint k) {
    return vectorMemory(k) ? 1 + ((vectorLaneAccess(k) ? (k - VLoadLane) >> 4 : k) & 3) : 1;
}
inline bool vectorWrite(uint k) {
    return (k >= VInterleaveStore && k < VInterleaveStore + 4) ||
           (k >= VStoreLane && k < VLoadList) || (k >= VStoreList && k < VMemoryEnd);
}
inline uint vectorMemoryBytes(uint arg) {
    uint k = arg >> 8;
    return vectorWrite(k) ? 0 : vectorCount(k) * ((arg & 32) ? 16 : 8);
}
inline uint resizedLane(uint lane, bool widen) {
    uint shift = widthShift(lane) + (widen ? 1u : uint(-1));
    uint base = !shift ? SCharType : shift == 1 ? ShortType : shift == 2 ? IntType : LongLongType;
    return base | (lane & 1);
}
inline uint vectorArguments(uint k) {
    if (vectorMemory(k)) return vectorWrite(k) || vectorLaneAccess(k) ? 2 : 1;
    if (narrowVector(k) || k == VMoveLong) return 1;
    if (k == VSelect || k == VFma || k == VFms) return 3;
    if (k == VLoad || k == VSplat || k == VLow || k == VHigh ||
        k == Neg || k == '~' || k == VAbs || k == VSqrt || k == VQAbs || k == VQNeg ||
        (k >= VCount && k <= VSignBits) || (k >= VRev16 && k <= VRev64)) return 1;
    return 2;
}
inline bool vectorAction(uint k, uint lane, bool quad) {
    bool fp = floating(lane), sign = !fp && !unsignedInteger(lane);
    uint width = widthShift(lane);
    if (comparison(k) || k == '+' || k == '-' || k == '*' || k == Neg ||
        k == VLoad || k == VStore || k == VSplat || k == VSelect) return true;
    if (k == VLow || k == VHigh || k == VJoin) return quad;
    if (extractVector(k)) return k - VExtract < ((quad ? 16u : 8u) >> width);
    if (vectorLaneAccess(k)) return (k & 15) < ((quad ? 16u : 8u) >> width);
    if (vectorMemory(k)) return k < VInterleaveLoad || ((k & 3) && (k < VInterleaveStore + 4 || k >= VLoadList));
    if (k == VAbd) return fp || width < 3;
    if (longVector(k) || k == VHAdd || k == VRHAdd || k == VHSub) return !fp && width < 3;
    if (narrowVector(k)) return quad && !fp && width && (k != VQUnsigned || sign);
    if (k == VMax || k == VMin) return fp || width < 3;
    if (k == VAbs) return fp || sign;
    if (fp) return k == '/' || k == VSqrt || k == VFma || k == VFms;
    if (k == VQAbs || k == VQNeg) return sign;
    if (k == VCount) return width == 0;
    if (k == VLeading || k == VSignBits) return width < 3 && (k != VSignBits || sign);
    if (k >= VRev16 && k <= VRev64) return width <= k - VRev16;
    return k == '~' || k == '&' || k == '|' || k == '^' || k == Shl || k == Shr ||
           k == VClear || k == VOrNot || k == VQAdd || k == VQSub || k == VTest || k == VShift;
}
} // namespace mc
