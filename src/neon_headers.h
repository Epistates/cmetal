#pragma once
#include <string>
#include "neon.h"

namespace mc {
// Generate the regular families once on first inclusion. Each macro
// expands to a typed compiler operation with one use of each argument.
inline std::string makeNeonHeader() {
    struct Lane { uint type; const char *stem, *suffix; };
    constexpr Lane lanes[] = {
        {SCharType, "int8", "s8"}, {UCharType, "uint8", "u8"},
        {ShortType, "int16", "s16"}, {UShortType, "uint16", "u16"},
        {IntType, "int32", "s32"}, {UIntType, "uint32", "u32"},
        {LongLongType, "int64", "s64"}, {ULongLongType, "uint64", "u64"},
        {FloatType, "float32", "f32"}, {DoubleType, "float64", "f64"}
    };
    struct OpName { uint k; const char *name; };
    constexpr OpName ops[] = {
        {VLoad,"vld1"}, {VStore,"vst1"}, {VSplat,"vdup"}, {VSplat,"vmov"},
        {VLow,"vget_low"}, {VHigh,"vget_high"}, {VJoin,"vcombine"},
        {'+',"vadd"}, {'-',"vsub"}, {'*',"vmul"}, {'/',"vdiv"}, {Neg,"vneg"},
        {'&',"vand"}, {'|',"vorr"}, {'^',"veor"}, {'~',"vmvn"},
        {VClear,"vbic"}, {VOrNot,"vorn"}, {VSelect,"vbsl"}, {VShift,"vshl"},
        {Eq,"vceq"}, {'>',"vcgt"}, {'<',"vclt"}, {Ge,"vcge"}, {Le,"vcle"}, {VTest,"vtst"},
        {VMin,"vmin"}, {VMax,"vmax"}, {VAbs,"vabs"}, {VSqrt,"vsqrt"},
        {VQAdd,"vqadd"}, {VQSub,"vqsub"}, {VQAbs,"vqabs"}, {VQNeg,"vqneg"},
        {VCount,"vcnt"}, {VLeading,"vclz"}, {VSignBits,"vcls"},
        {VRev16,"vrev16"}, {VRev32,"vrev32"}, {VRev64,"vrev64"},
        {VFma,"vfma"}, {VFms,"vfms"}, {VAbd,"vabd"}, {VHAdd,"vhadd"},
        {VRHAdd,"vrhadd"}, {VHSub,"vhsub"}, {VAddLong,"vaddl"}, {VSubLong,"vsubl"},
        {VMulLong,"vmull"}, {VAbdLong,"vabdl"}, {VMoveLong,"vmovl"},
        {VNarrow,"vmovn"}, {VQNarrow,"vqmovn"}, {VQUnsigned,"vqmovun"}
    };
    std::string h = "#pragma once\n#include <stdint.h>\ntypedef float float32_t;\ntypedef double float64_t;\n";
    for (uint bytes : {8u, 16u}) {
        bool quad = bytes == 16;
        std::string q = quad ? "q" : "";
        for (auto lane : lanes) {
            uint t = lane.type;
            std::string n = std::to_string(bytes >> widthShift(t));
            std::string type = std::string(lane.stem) + "x" + n + "_t";
            h += "typedef " + std::string(lane.stem) + "_t " + type + " __attribute__((neon_vector_type(" + n + ")));\n";
            for (auto op : ops) {
                uint k = op.k;
                if (!vectorAction(k, t, quad)) continue;
                if (k == Neg && unsignedInteger(t)) continue;
                if ((k == '*' || k == '~') && !floating(t) && widthShift(t) == 3) continue;
                std::string name = op.name;
                if (longVector(k)) {
                    if (quad) name += "_high";
                } else if (!narrowVector(k) && k != VLow && k != VHigh && k != VJoin) name += q;
                if (k == VSplat) name += "_n";
                uint args = vectorArguments(k);
                h += "#define " + name + "_" + lane.suffix;
                h += args == 3 ? "(a,b,c)" : args == 2 ? "(a,b)" : "(a)";
                h += " __cmetal_neon(" + type + "," + std::to_string(k) + ",(a)";
                if (args > 1) h += ",(b)";
                if (args > 2) h += ",(c)";
                h += ")\n";
            }
            // Place the immediate before the evaluated operands, where
            // the parser can check an integer constant expression once.
            h += "#define vext" + q + "_" + lane.suffix + "(a,b,i) __cmetal_neon(" +
                 type + "," + std::to_string(VExtract) + ",(i),(a),(b))\n";
            for (uint count = 1; count <= 4; ++count) {
                std::string c = std::to_string(count);
                std::string tuple = type;
                if (count > 1) {
                    tuple = type.substr(0, type.size() - 2) + "x" + c + "_t";
                    h += "typedef struct " + tuple + " { " + type + " val[" + c + "]; } " + tuple + ";\n";
                }
                auto memory = [&](uint base, const std::string &op, const std::string &suffix = "") {
                    bool indexed = vectorLaneAccess(base);
                    uint k = base + ((count - 1) << (indexed ? 4 : 0));
                    h += "#define " + op + "_" + lane.suffix + suffix;
                    h += indexed ? "(p,a,i)" : vectorWrite(k) ? "(p,a)" : "(p)";
                    h += " __cmetal_neon(" + tuple + "," + std::to_string(k) + ",";
                    if (indexed) h += "(i),";
                    h += vectorArguments(k) == 2 ? "(p),(a))\n" : "(p))\n";
                };
                memory(VLoadDup, "vld" + c + q + "_dup");
                memory(VLoadLane, "vld" + c + q + "_lane");
                memory(VStoreLane, "vst" + c + q + "_lane");
                if (count > 1) {
                    memory(VInterleaveLoad, "vld" + c + q);
                    memory(VInterleaveStore, "vst" + c + q);
                    memory(VLoadList, "vld1" + q, "_x" + c);
                    memory(VStoreList, "vst1" + q, "_x" + c);
                }
            }
            for (auto from : lanes) {
                if (from.type == t) continue;
                h += "#define vreinterpret" + q + "_" + lane.suffix + "_" + from.suffix +
                     "(a) ((" + type + ")(a))\n";
            }
        }
    }
    return h;
}
inline const char *neonHeader() {
    static const std::string header = makeNeonHeader();
    return header.c_str();
}
} // namespace mc
