#include "kernel.h"
#include <arm_neon.h>

#ifndef PAYLOAD
#define PAYLOAD <compiler.metal>
#endif
static const uint8_t payload[] = {
#embed PAYLOAD
};
const Input input = {1, payload, sizeof payload, count_bytes};

Counts count_bytes(const uint8_t *p, size_t n) {
    Counts c = {n, 0, 0};
    while (n >= 16) {
        uint8x16_t v = vld1q_u8(p);
        uint8_t bits[16], feeds[16];
        vst1q_u8(bits, vcntq_u8(v));
        vst1q_u8(feeds, vceqq_u8(v, vdupq_n_u8('\n')));
        for (unsigned j = 0; j < 16; ++j) {
            c.bits += bits[j];
            c.feeds += feeds[j] & 1;
        }
        p += 16;
        n -= 16;
    }
    while (n--) {
        c.bits += __builtin_popcount(*p);
        c.feeds += *p++ == '\n';
    }
    return c;
}
