// Compare decisions and decoder state at each step, including refill at
// the end of a padded buffer. There is no timing measurement in this test.
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include "libavcodec/cabac.h"

typedef int (*Step)(CABACContext *, uint8_t *);
int portable_step(CABACContext *, uint8_t *);
int clang_step(CABACContext *, uint8_t *);
int metalc0_step(CABACContext *, uint8_t *);
int metalc1_step(CABACContext *, uint8_t *);
static Step steps[] = { portable_step, clang_step, metalc0_step, metalc1_step };

static uint32_t next(uint32_t *state) {
    *state = *state * 1664525u + 1013904223u;
    return *state;
}

int main(void) {
    uint8_t bytes[4096 + 65];
    uint32_t seed = 1;
    unsigned ones = 0, refills = 0, saturated = 0;
    for (unsigned run = 0; run < 64; ++run) {
        uint8_t *input = bytes + (run & 1);
        int size = 4 + (run * 391) % 4092;
        for (int j = 0; j < size; ++j) input[j] = (uint8_t)(next(&seed) >> 24);
        input[0] &= 127;
        memset(input + size, 0, 64);
        CABACContext c[4];
        uint8_t states[4][128];
        for (int k = 0; k < 4; ++k) {
            if (ff_init_cabac_decoder(&c[k], input, size) < 0) return 1;
            for (int i = 0; i < 128; ++i) states[k][i] = (uint8_t)((i + run * 7) % 126);
        }
        for (unsigned j = 0; j < 8192; ++j) {
            uint32_t index = next(&seed) >> 25;
            const uint8_t *prior = c[0].bytestream;
            int bit = steps[0](&c[0], &states[0][index]);
            ones += bit;
            refills += c[0].bytestream != prior;
            saturated += c[0].bytestream >= c[0].bytestream_end;
            for (int k = 1; k < 4; ++k) {
                int actual = steps[k](&c[k], &states[k][index]);
                if (actual != bit || c[k].range != c[0].range || c[k].low != c[0].low ||
                    c[k].bytestream != c[0].bytestream || states[k][index] != states[0][index]) {
                    fprintf(stderr, "CABAC path %d differs at run %u step %u\n", k, run, j);
                    return 2;
                }
            }
        }
        for (int k = 1; k < 4; ++k) if (memcmp(states[k], states[0], 128)) return 3;
    }
    if (!ones || !refills || !saturated) return 4;
    printf("524288 CABAC decisions, %u set, %u refills, %u at buffer end\n", ones, refills, saturated);
    return 0;
}
