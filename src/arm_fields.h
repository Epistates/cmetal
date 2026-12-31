#pragma once
#include "floating.h"

namespace mc {

// A logical immediate is one rotated run of ones repeated in 2, 4, 8,
// 16, 32 or 64 bits. Locate the two transitions of its shortest period.
inline uint logicalMask(U64 value, uint width) {
    U64 mask = ~U64(0) >> (64 - width);
    if (!value || value == mask) return None;
    while (width > 2) {
        uint halfWidth = width / 2;
        U64 low = value & (mask >> halfWidth);
        if (low != (value >> halfWidth)) break;
        width = halfWidth;
        mask >>= halfWidth;
        value = low;
    }
    U64 change = value ^ (((value << 1) & mask) | (value >> (width - 1)));
    U64 other = change & (change - 1);
    if (!other || (other & (other - 1))) return None;
    uint start = 63 - leadingZeros(change & value);
    uint end = 63 - leadingZeros(change & ~value);
    uint count = (end - start) & (width - 1);
    uint immr = (0u - start) & (width - 1);
    uint imms = ((0u - 2 * width) | (count - 1)) & 63;
    return (uint(width == 64) << 22) | (immr << 16) | (imms << 10);
}
inline uint addField(U64 value) {
    if (value <= 4095) return uint(value) << 10;
    if (!(value & 4095) && value < (1u << 24)) return (1u << 22) | uint(value >> 2);
    return None;
}

} // namespace mc
