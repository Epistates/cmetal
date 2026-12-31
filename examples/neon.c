// Brighten 8-bit samples without wrapping a bright value back to black.
#include <arm_neon.h>
#include <stddef.h>
#include <stdio.h>

static void brighten(uint8_t *p, size_t n, uint8_t amount) {
    uint8x16_t add = vdupq_n_u8(amount);
    while (n >= 16) {
        uint8x16_t pixels = vld1q_u8(p);
        vst1q_u8(p, vqaddq_u8(pixels, add));
        p += 16;
        n -= 16;
    }
    while (n--) {
        unsigned value = *p + amount;
        *p++ = value > 255 ? 255 : value;
    }
}

int main(void) {
    uint8_t row[] = {0, 16, 32, 48, 64, 80, 96, 112, 128, 144, 160, 176, 192, 208, 224, 240, 252, 254, 255};
    brighten(row, sizeof row, 24);
    for (size_t i = 0; i < sizeof row; ++i)
        printf("%u%c", (unsigned)row[i], i + 1 == sizeof row ? '\n' : ' ');
    return 0;
}
