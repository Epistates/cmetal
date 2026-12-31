// No input files or devices. Generate deterministic frames in memory,
// then require the demuxer and decoder to recover every active byte.
#include <errno.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "libavcodec/avcodec.h"
#include "libavcodec/bsf.h"
#include "libavdevice/avdevice.h"
#include "libavfilter/avfilter.h"
#include "libavfilter/buffersink.h"
#include "libavfilter/buffersrc.h"
#include "libavformat/avformat.h"
#include "libavutil/imgutils.h"
#include "libavutil/pixdesc.h"
#include "libswresample/swresample.h"
#include "libswscale/swscale.h"

enum { Width = 72, Height = 46, Frames = 7 };
static const AVRational tick = {1, 25};

static void fail(int line, const char *test, int error) {
    char why[128] = {0};
    if (error < 0) av_strerror(error, why, sizeof why);
    fprintf(stderr, "line %d failed %s (%d) %s\n", line, test, error, why);
    exit(1);
}
#define REQUIRE(x) do { if (!(x)) fail(__LINE__, #x, 0); } while (0)
#define CHECK(x) do { int result_ = (x); if (result_ < 0) fail(__LINE__, #x, result_); } while (0)

static void registry(void) {
    const AVCodec *codec;
    const AVCodecParser *parser;
    const AVInputFormat *input;
    const AVOutputFormat *output;
    const AVFilter *filter;
    const AVBitStreamFilter *bsf;
    void *it = NULL;
    avdevice_register_all();
    while ((codec = av_codec_iterate(&it)))
        printf("codec %d %d %d %s\n", av_codec_is_encoder(codec), codec->id, codec->type, codec->name);
    it = NULL;
    while ((parser = av_parser_iterate(&it))) printf("parser %d\n", parser->codec_ids[0]);
    it = NULL;
    while ((bsf = av_bsf_iterate(&it))) printf("bsf %s\n", bsf->name);
    it = NULL;
    while ((input = av_demuxer_iterate(&it))) printf("input %s\n", input->name);
    it = NULL;
    while ((output = av_muxer_iterate(&it))) printf("output %s\n", output->name);
    it = NULL;
    while ((filter = av_filter_iterate(&it))) printf("filter %s\n", filter->name);
    printf("version %u %u %u %u %u %u %u\n", avdevice_version(), avfilter_version(),
           avformat_version(), avcodec_version(), swscale_version(), swresample_version(), avutil_version());
}

static int plane_height(enum AVPixelFormat format, int plane) {
    const AVPixFmtDescriptor *info = av_pix_fmt_desc_get(format);
    REQUIRE(info);
    return Height >> ((plane == 1 || plane == 2) ? info->log2_chroma_h : 0);
}

static uint8_t sample(int n, int p, int x, int y) {
    if (n == 0) return 51 + p * 47;
    if (n == 1) return 13 * (x / 8) + y * 3 + p * 71;
    return ((n * 43 + x * 31) ^ (p * 77 + y * 13)) + x * y + (x >> (n % 4));
}

static AVFrame *image(enum AVPixelFormat format, int n) {
    AVFrame *frame = av_frame_alloc();
    REQUIRE(frame);
    frame->width = Width;
    frame->height = Height;
    frame->format = format;
    frame->pts = n;
    frame->duration = 1;
    CHECK(av_frame_get_buffer(frame, 32));
    int planes = av_pix_fmt_count_planes(format);
    REQUIRE(planes > 0);
    for (int p = 0; p < planes; ++p) {
        int bytes = av_image_get_linesize(format, Width, p);
        REQUIRE(bytes > 0);
        for (int y = 0; y < plane_height(format, p); ++y) {
            uint8_t *line = frame->data[p] + y * frame->linesize[p];
            for (int x = 0; x < bytes; ++x) line[x] = sample(n, p, x, y);
        }
    }
    return frame;
}

// Write a complete seekable container without using the filesystem.
static int encode(const char *encoder, enum AVPixelFormat format, const char *muxer,
                  int threads, uint8_t **bytes) {
    const AVCodec *codec = avcodec_find_encoder_by_name(encoder);
    REQUIRE(codec);
    AVFormatContext *out = NULL;
    CHECK(avformat_alloc_output_context2(&out, NULL, muxer, NULL));
    out->flags |= AVFMT_FLAG_BITEXACT;
    AVStream *stream = avformat_new_stream(out, NULL);
    AVCodecContext *enc = avcodec_alloc_context3(codec);
    AVPacket *pkt = av_packet_alloc();
    REQUIRE(stream && enc && pkt);
    stream->time_base = tick;
    enc->time_base = tick;
    enc->framerate = (AVRational){25, 1};
    enc->width = Width;
    enc->height = Height;
    enc->pix_fmt = format;
    enc->thread_count = threads;
    enc->flags |= AV_CODEC_FLAG_BITEXACT;
    if (out->oformat->flags & AVFMT_GLOBALHEADER) enc->flags |= AV_CODEC_FLAG_GLOBAL_HEADER;
    AVDictionary *opts = NULL;
    if (codec->id == AV_CODEC_ID_JPEG2000) CHECK(av_dict_set(&opts, "pred", "dwt53", 0));
    CHECK(avcodec_open2(enc, codec, &opts));
    REQUIRE(!av_dict_count(opts));
    av_dict_free(&opts);
    CHECK(avcodec_parameters_from_context(stream->codecpar, enc));
    CHECK(avio_open_dyn_buf(&out->pb));
    CHECK(avformat_write_header(out, NULL));
    int packets = 0;
    for (int n = 0; n <= Frames; ++n) {
        AVFrame *frame = n < Frames ? image(format, n) : NULL;
        CHECK(avcodec_send_frame(enc, frame));
        av_frame_free(&frame);
        for (;;) {
            int status = avcodec_receive_packet(enc, pkt);
            if (status == AVERROR_EOF || status == AVERROR(EAGAIN)) {
                REQUIRE((n == Frames) == (status == AVERROR_EOF));
                break;
            }
            CHECK(status);
            REQUIRE(pkt->size > 0);
            pkt->stream_index = stream->index;
            pkt->duration = 1;
            av_packet_rescale_ts(pkt, enc->time_base, stream->time_base);
            CHECK(av_interleaved_write_frame(out, pkt));
            ++packets;
        }
    }
    REQUIRE(packets == Frames);
    CHECK(av_write_trailer(out));
    // Some muxers finish by updating their header. Closing a dynamic
    // buffer writes decoder padding at the current position, so first
    // return to the end of the complete file.
    avio_flush(out->pb);
    uint8_t *data;
    int end = avio_get_dyn_buf(out->pb, &data);
    REQUIRE(end > 0 && avio_seek(out->pb, end, SEEK_SET) >= 0);
    int size = avio_close_dyn_buf(out->pb, bytes);
    out->pb = NULL;
    av_packet_free(&pkt);
    avcodec_free_context(&enc);
    avformat_free_context(out);
    REQUIRE(size > 0 && *bytes);
    return size;
}

struct Input {
    const uint8_t *bytes;
    int length, offset;
};

static int read_piece(void *opaque, uint8_t *buffer, int size) {
    struct Input *in = opaque;
    if (in->offset == in->length) return AVERROR_EOF;
    if (size > 113) size = 113;
    if (size > in->length - in->offset) size = in->length - in->offset;
    memcpy(buffer, in->bytes + in->offset, size);
    in->offset += size;
    return size;
}

static int64_t seek_piece(void *opaque, int64_t offset, int whence) {
    struct Input *in = opaque;
    whence &= ~AVSEEK_FORCE;
    if (whence == AVSEEK_SIZE) return in->length;
    int base = whence == SEEK_SET ? 0 : whence == SEEK_CUR ? in->offset :
               whence == SEEK_END ? in->length : -1;
    if (base < 0 || offset < -base || offset > in->length - base) return AVERROR(EINVAL);
    in->offset = base + offset;
    return in->offset;
}

static void decode(const uint8_t *bytes, int length, enum AVPixelFormat format, int threads) {
    struct Input input = {bytes, length, 0};
    AVFormatContext *in = avformat_alloc_context();
    uint8_t *buffer = av_malloc(4096);
    REQUIRE(in && buffer);
    AVIOContext *io = avio_alloc_context(buffer, 4096, 0, &input, read_piece, NULL, seek_piece);
    REQUIRE(io);
    in->pb = io;
    in->flags |= AVFMT_FLAG_CUSTOM_IO;
    CHECK(avformat_open_input(&in, NULL, NULL, NULL));
    CHECK(avformat_find_stream_info(in, NULL));
    REQUIRE(in->nb_streams == 1);
    AVStream *stream = in->streams[0];
    const AVCodec *codec = avcodec_find_decoder(stream->codecpar->codec_id);
    REQUIRE(codec);
    AVCodecContext *dec = avcodec_alloc_context3(codec);
    AVPacket *pkt = av_packet_alloc();
    AVFrame *frame = av_frame_alloc();
    REQUIRE(dec && pkt && frame);
    CHECK(avcodec_parameters_to_context(dec, stream->codecpar));
    dec->thread_count = threads;
    CHECK(avcodec_open2(dec, codec, NULL));
    int n = 0;
    for (;;) {
        int status = av_read_frame(in, pkt);
        int done = status == AVERROR_EOF;
        if (!done) CHECK(status);
        CHECK(avcodec_send_packet(dec, done ? NULL : pkt));
        av_packet_unref(pkt);
        for (;;) {
            status = avcodec_receive_frame(dec, frame);
            if (status == AVERROR_EOF || status == AVERROR(EAGAIN)) {
                REQUIRE(done == (status == AVERROR_EOF));
                break;
            }
            CHECK(status);
            REQUIRE(n < Frames && frame->format == format);
            REQUIRE(frame->width == Width && frame->height == Height);
            REQUIRE(av_rescale_q(frame->best_effort_timestamp, stream->time_base, tick) == n);
            for (int p = 0; p < av_pix_fmt_count_planes(format); ++p) {
                int width = av_image_get_linesize(format, Width, p);
                for (int y = 0; y < plane_height(format, p); ++y) {
                    const uint8_t *line = frame->data[p] + y * frame->linesize[p];
                    for (int x = 0; x < width; ++x) REQUIRE(line[x] == sample(n, p, x, y));
                }
            }
            av_frame_unref(frame);
            ++n;
        }
        if (done) break;
    }
    REQUIRE(n == Frames);
    av_frame_free(&frame);
    av_packet_free(&pkt);
    avcodec_free_context(&dec);
    avformat_close_input(&in);
    av_freep(&io->buffer);
    avio_context_free(&io);
}

static AVFilterContext *node(AVFilterGraph *graph, const char *name, const char *options,
                             AVFilterContext *previous) {
    AVFilterContext *next = NULL;
    const AVFilter *kind = avfilter_get_by_name(name);
    REQUIRE(kind);
    CHECK(avfilter_graph_create_filter(&next, kind, name, options, NULL, graph));
    if (previous) CHECK(avfilter_link(previous, 0, next, 0));
    return next;
}

// A cropped 180 degree rotation. Its result can be calculated directly,
// including the chroma planes, independently of any FFmpeg implementation.
static void filters(int threads) {
    AVFilterGraph *graph = avfilter_graph_alloc();
    REQUIRE(graph);
    graph->nb_threads = threads;
    AVFilterContext *source = node(graph, "buffer",
        "video_size=72x46:pix_fmt=yuv420p:time_base=1/25:pixel_aspect=1/1", NULL);
    AVFilterContext *a = node(graph, "hflip", NULL, source);
    AVFilterContext *b = node(graph, "crop", "68:42:2:2", a);
    AVFilterContext *c = node(graph, "vflip", NULL, b);
    AVFilterContext *sink = node(graph, "buffersink", NULL, c);
    CHECK(avfilter_graph_config(graph, NULL));
    AVFrame *out = av_frame_alloc();
    REQUIRE(out);
    for (int n = 0; n < Frames; ++n) {
        AVFrame *frame = image(AV_PIX_FMT_YUV420P, n);
        CHECK(av_buffersrc_add_frame_flags(source, frame, 0));
        av_frame_free(&frame);
        CHECK(av_buffersink_get_frame(sink, out));
        REQUIRE(out->width == Width - 4 && out->height == Height - 4 && out->pts == n);
        REQUIRE(out->format == AV_PIX_FMT_YUV420P);
        for (int p = 0; p < 3; ++p) {
            int width = out->width >> (p != 0);
            int height = out->height >> (p != 0);
            int pad = p ? 1 : 2;
            for (int y = 0; y < height; ++y) {
                const uint8_t *line = out->data[p] + y * out->linesize[p];
                for (int x = 0; x < width; ++x)
                    REQUIRE(line[x] == sample(n, p, width - 1 - x + pad, height - 1 - y + pad));
                REQUIRE(fwrite(line, 1, width, stdout) == (size_t)width);
            }
        }
        av_frame_unref(out);
    }
    CHECK(av_buffersrc_close(source, Frames, 0));
    REQUIRE(av_buffersink_get_frame(sink, out) == AVERROR_EOF);
    av_frame_free(&out);
    avfilter_graph_free(&graph);
}

// Exercise libswresample with an isolated impulse in each channel. Feed
// several uneven blocks and drain its delay before checking the count.
static void impulses(void) {
    AVChannelLayout layout = AV_CHANNEL_LAYOUT_STEREO;
    SwrContext *s = NULL;
    CHECK(swr_alloc_set_opts2(&s, &layout, AV_SAMPLE_FMT_S16, 48000,
                              &layout, AV_SAMPLE_FMT_S16, 44100, 0, NULL));
    CHECK(swr_init(s));
    int16_t input[882] = {0}, output[1024] = {0};
    input[2*80] = 12000;
    input[2*300+1] = -12000;
    int count = 0, offset = 0;
    for (int part = 0; part < 4; ++part) {
        int n = part == 0 ? 1 : part == 1 ? 176 : part == 2 ? 264 : 0;
        const uint8_t *src = (const uint8_t *)(input + 2*offset);
        uint8_t *dst = (uint8_t *)(output + 2*count);
        int written = swr_convert(s, &dst, 512-count, n ? &src : NULL, n);
        CHECK(written);
        offset += n;
        count += written;
    }
    REQUIRE(offset == 441 && count == 480);
    REQUIRE(output[2*87] > 8000 && output[2*327+1] < -8000);
    REQUIRE(fwrite(output, sizeof(int16_t), 960, stdout) == 960);
    swr_free(&s);
}

int main(int argc, char **argv) {
    av_log_set_level(AV_LOG_ERROR);
    if (argc == 1) registry();
    else if (argc == 3 && !strcmp(argv[1], "filters")) filters(atoi(argv[2]));
    else if (argc == 2 && !strcmp(argv[1], "impulses")) impulses();
    else {
        REQUIRE(argc == 5);
        enum AVPixelFormat format = av_get_pix_fmt(argv[2]);
        int threads = atoi(argv[4]);
        uint8_t *bytes = NULL;
        REQUIRE(format != AV_PIX_FMT_NONE && threads >= 1 && threads <= 3);
        int length = encode(argv[1], format, argv[3], threads, &bytes);
        decode(bytes, length, format, threads);
        REQUIRE(fwrite(bytes, 1, length, stdout) == (size_t)length);
        av_free(bytes);
    }
    return 0;
}
