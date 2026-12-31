// Exercise the two callbacks installed by FFmpeg 7.1's arm_neon.h code.
// Keep the driver independent of the implementation of the vector operations.
#include <stdio.h>
#include "config.h"
#include "libavutil/cpu.h"
#include "libavutil/intreadwrite.h"
#include "libavcodec/mpegvideo.h"

static int enabled;
int av_get_cpu_flags(void) { return enabled ? AV_CPU_FLAG_NEON : 0; }
static MpegEncContext context;

int main(void) {
    MpegEncContext *s = &context;
    ff_mpv_common_init_neon(s);
    if (s->dct_unquantize_h263_inter || s->dct_unquantize_h263_intra) return 1;
    enabled = 1;
    ff_mpv_common_init_neon(s);
    if (!s->dct_unquantize_h263_inter || !s->dct_unquantize_h263_intra) return 2;
    s->y_dc_scale = 11;
    s->c_dc_scale = 19;
    // Vary the starting address through all alignments of a short.
    for (int which = 0; which < 5; ++which)
        for (int last = 0; last < 64; ++last)
            for (int q = 1; q <= 31; ++q) {
                int n = (last + q) % 6;
                s->block_last_index[n] = 63 - last;
                s->inter_scantable.raster_end[63 - last] = last;
                s->h263_aic = which == 2 || which == 4;
                s->ac_pred = which >= 3;
                _Alignas(16) int16_t storage[80];
                int16_t *block = storage + 1 + (q & 7);
                for (int j = 0; j < 80; ++j) storage[j] = 12345;
                for (int j = 0; j < 64; ++j) {
                    int t = (j + q + last) % 9;
                    block[j] = t == 0 ? 0 : t == 1 ? 32767 : t == 2 ? -32768 :
                               (int16_t)(j * 937 + last * 1747 - q * 3511);
                }
                if (which) s->dct_unquantize_h263_intra(s, block, n, q);
                else s->dct_unquantize_h263_inter(s, block, n, q);
                if (block[-1] != 12345 || block[64] != 12345) return 3;
                if (fwrite(block, sizeof(int16_t), 64, stdout) != 64) return 4;
            }
    unsigned char a[48], b[48];
    for (int i = 0; i < 48; ++i) a[i] = i;
    for (int i = 1; i < 17; ++i) {
        for (int j = 0; j < 48; ++j) b[j] = 255;
        AV_COPY128(b + i, a + 17 - i);
        for (int j = 0; j < 16; ++j) if (b[i+j] != a[17-i+j]) return 5;
        AV_ZERO128(b + i);
        for (int j = 0; j < 16; ++j) if (b[i+j]) return 6;
        if (b[i-1] != 255 || b[i+16] != 255) return 7;
    }
    return 0;
}
