// Exercise zlib's freestanding Z_SOLO build without libc or a system call.
// Every CPU decodes the whole stream with its own arena and sliding window.
#include <stdint.h>
#include "zlib.h"

static unsigned char compressed[] = {
#embed <input.z>
};

typedef struct {
    unsigned used;
    _Alignas(16) unsigned char heap[65536];
    unsigned char out[4093];
} Arena;
static Arena arenas[4];

static voidpf reserve(voidpf opaque, uInt count, uInt size) {
    Arena *a = opaque;
    if (count && size > (sizeof a->heap - a->used) / count) return 0;
    void *p = a->heap + a->used;
    a->used += (count * size + 15) & ~15u;
    return p;
}

static void release(voidpf opaque, voidpf ptr) {
    (void)opaque;
    (void)ptr;
}

uint64_t _start(unsigned long id, unsigned long n) {
    if (id >= n || n > 4) return 1;
    Arena *a = &arenas[id];
    z_stream s;
    s.zalloc = reserve;
    s.zfree = release;
    s.opaque = a;
    s.next_in = compressed;
    s.avail_in = sizeof compressed;
    if (inflateInit(&s) != Z_OK) return 2;
    uLong crc = crc32(0, Z_NULL, 0);
    for (;;) {
        s.next_out = a->out;
        s.avail_out = sizeof a->out;
        int status = inflate(&s, Z_NO_FLUSH);
        crc = crc32(crc, a->out, sizeof a->out - s.avail_out);
        if (status == Z_STREAM_END) break;
        if (status != Z_OK) return 3;
    }
    if (s.avail_in || inflateEnd(&s) != Z_OK) return 4;
    return (uint64_t)crc << 32 | s.total_out;
}
