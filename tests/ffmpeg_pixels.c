// Repack active pixels only. Padding and pointer values never enter the
// comparison, even with odd chroma dimensions and negative source strides.
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "libavutil/frame.h"
#include "libavutil/imgutils.h"
#include "libavutil/log.h"
#include "libavutil/mem.h"
#include "libavutil/opt.h"
#include "libswscale/swscale.h"

#define CHECK(x) do { if (!(x)) { fprintf(stderr, "pixel check failed at line %d, %s\n", __LINE__, #x); exit(1); } } while (0)

static void pattern(uint8_t *rgb, int stride, int w, int h, int seed) {
    for (int y = 0; y < h; ++y) {
        for (int x = 0; x < w; ++x) {
            uint8_t *p = rgb + stride * y + 3 * x;
            p[0] = (x * 5 + y * 7 + seed * 83) & 255;
            p[1] = (x * y + (x ^ y) + seed * 17) & 255;
            p[2] = ((x / 7 + y / 5 + seed) & 1) ? 238 : 29;
        }
    }
}

static void pack(uint8_t *out, int bytes, uint8_t *const *data, const int *stride,
                 enum AVPixelFormat fmt, int w, int h) {
    CHECK(av_image_copy_to_buffer(out, bytes, (const uint8_t *const *)data, stride, fmt, w, h, 1) == bytes);
}

static void emit(const uint8_t *out, int size) {
    CHECK(size > 0 && fwrite(&size, sizeof(size), 1, stdout) == 1);
    CHECK(fwrite(out, 1, size, stdout) == (size_t)size);
}

static void strided(void) {
    static const enum AVPixelFormat formats[] = {
        AV_PIX_FMT_RGBA, AV_PIX_FMT_BGR24, AV_PIX_FMT_GRAY8, AV_PIX_FMT_GRAY16LE,
        AV_PIX_FMT_YUV420P, AV_PIX_FMT_YUV444P, AV_PIX_FMT_NV12, AV_PIX_FMT_YUV422P10LE,
        AV_PIX_FMT_GBRP, AV_PIX_FMT_GBRP16BE, AV_PIX_FMT_GBRPF32LE, AV_PIX_FMT_RGB565LE
    };
    static const int widths[] = { 63, 113, 79 };
    static const int heights[] = { 47, 82, 61 };
    uint8_t *in[4] = {0};
    int lines[4] = {0};
    int n = av_image_alloc(in, lines, 79, 61, AV_PIX_FMT_RGB24, 32);
    CHECK(n > 0 && lines[0] > 79 * 3);
    memset(in[0], 0, n);
    pattern(in[0], lines[0], 79, 61, 19);
    struct SwsContext *ctx = NULL;
    int adjusted = 0;
    for (unsigned f = 0; f < sizeof(formats) / sizeof(formats[0]); ++f) {
        enum AVPixelFormat fmt = formats[f];
        for (int k = 0; k < 3; ++k) {
            int w = widths[k], h = heights[k], strides[4] = {0};
            uint8_t *dst[4] = {0};
            int allocated = av_image_alloc(dst, strides, w, h, fmt, 32);
            int size = av_image_get_buffer_size(fmt, w, h, 1);
            CHECK(allocated >= size && size > 0);
            uint8_t *out = av_malloc(size);
            CHECK(out);
            for (int flip = 0; flip < 2; ++flip) {
                const uint8_t *src[4] = { in[0] + (flip ? 60 * lines[0] : 0), NULL, NULL, NULL };
                int step[4] = { flip ? -lines[0] : lines[0], 0, 0, 0 };
                int flags = (flip ? SWS_BICUBIC : SWS_BILINEAR) | SWS_BITEXACT;
                ctx = sws_getCachedContext(ctx, 79, 61, AV_PIX_FMT_RGB24, w, h, fmt, flags, NULL, NULL, NULL);
                CHECK(ctx);
                // FFmpeg can enable full horizontal chroma interpolation
                // for RGB output. Passing the original flags again can
                // free the context and allocate another at the same address.
                int64_t active = 0;
                CHECK(av_opt_get_int(ctx, "sws_flags", 0, &active) >= 0);
                CHECK(active == flags || active == (flags | SWS_FULL_CHR_H_INT));
                adjusted += active != flags;
                uintptr_t before = (uintptr_t)ctx;
                ctx = sws_getCachedContext(ctx, 79, 61, AV_PIX_FMT_RGB24, w, h, fmt, (int)active, NULL, NULL, NULL);
                CHECK(ctx && (uintptr_t)ctx == before);
                memset(dst[0], 0x5a, allocated);
                CHECK(sws_scale(ctx, src, step, 0, 61, dst, strides) == h);
                pack(out, size, dst, strides, fmt, w, h);
                emit(out, size);
            }
            av_free(out);
            av_freep(&dst[0]);
        }
    }
    CHECK(adjusted == 30); // five RGB formats, three sizes, both directions
    sws_freeContext(ctx);
    av_freep(&in[0]);
}

static void frame_scale(AVFrame *src, int threads, uint8_t *out, int size) {
    struct SwsContext *ctx = sws_alloc_context();
    AVFrame *dst = av_frame_alloc();
    CHECK(ctx && dst);
    dst->width = 80;
    dst->height = 64;
    dst->format = AV_PIX_FMT_YUV420P;
    CHECK(av_opt_set_int(ctx, "threads", threads, 0) >= 0);
    CHECK(av_opt_set_int(ctx, "srcw", src->width, 0) >= 0);
    CHECK(av_opt_set_int(ctx, "srch", src->height, 0) >= 0);
    CHECK(av_opt_set_int(ctx, "dstw", dst->width, 0) >= 0);
    CHECK(av_opt_set_int(ctx, "dsth", dst->height, 0) >= 0);
    CHECK(av_opt_set_pixel_fmt(ctx, "src_format", src->format, 0) >= 0);
    CHECK(av_opt_set_pixel_fmt(ctx, "dst_format", dst->format, 0) >= 0);
    CHECK(av_opt_set_int(ctx, "sws_flags", SWS_BILINEAR | SWS_BITEXACT, 0) >= 0);
    CHECK(sws_init_context(ctx, NULL, NULL) == 0);
    CHECK(sws_scale_frame(ctx, dst, src) >= 0);
    pack(out, size, dst->data, dst->linesize, dst->format, dst->width, dst->height);
    av_frame_free(&dst);
    sws_freeContext(ctx);
}

static void threaded(void) {
    AVFrame *src = av_frame_alloc();
    CHECK(src);
    src->width = 128;
    src->height = 96;
    src->format = AV_PIX_FMT_RGB24;
    CHECK(av_frame_get_buffer(src, 32) == 0);
    int size = av_image_get_buffer_size(AV_PIX_FMT_YUV420P, 80, 64, 1);
    CHECK(size == 7680);
    uint8_t *one = av_malloc(size), *many = av_malloc(size);
    CHECK(one && many);
    for (int seed = 0; seed < 4; ++seed) {
        CHECK(av_frame_is_writable(src));
        pattern(src->data[0], src->linesize[0], src->width, src->height, seed);
        frame_scale(src, 1, one, size);
        frame_scale(src, 3, many, size);
        CHECK(memcmp(one, many, size) == 0);
        emit(many, size);
    }
    av_free(one);
    av_free(many);
    av_frame_free(&src);
}

int main(void) {
    av_log_set_level(AV_LOG_ERROR);
    strided();
    threaded();
    return 0;
}
