#include "kernel.h"
#include <stdatomic.h>

enum { MaxCores = 4, Chunk = 127 };
static atomic_uint online, next, done;
static Counts counts[MaxCores];

static void write_byte(unsigned long value) {
    __asm__ volatile("mov x0, %0\nhvc #1" :: "r"(value) : "x0", "memory");
}

static void write_text(const char *p) {
    while (*p) write_byte(*p++);
}

static void decimal(unsigned long n) {
    char digits[24];
    unsigned i = 0;
    do {
        digits[i++] = '0' + n % 10;
        n /= 10;
    } while (n);
    while (i) write_byte(digits[--i]);
}

static void barrier(atomic_uint *arrived, unsigned n) {
    atomic_fetch_add_explicit(arrived, 1, memory_order_acq_rel);
    while (atomic_load_explicit(arrived, memory_order_acquire) < n)
        __asm__ volatile("yield");
}

// The loader supplies one private stack per CPU and a shared image.
unsigned long _start(unsigned long id, unsigned long n) {
    unsigned long level;
    __asm__ volatile("mrs %0, CurrentEL" : "=r"(level));
    if (level != 4 || id >= n || n > MaxCores || input.version != 1) return 1;
    barrier(&online, n);

    // Each core owns an initial chunk. Claim additional chunks from
    // the shared queue, then publish one partial result per core.
    Counts sum = {0, 0, 0};
    for (size_t k = id; k * Chunk < input.size; ) {
        size_t offset = k * Chunk;
        size_t left = input.size - offset;
        Counts part = input.scan(input.data + offset, left < Chunk ? left : Chunk);
        sum.bytes += part.bytes;
        sum.feeds += part.feeds;
        sum.bits += part.bits;
        k = n + atomic_fetch_add_explicit(&next, 1, memory_order_relaxed);
    }
    counts[id] = sum;
    barrier(&done, n);
    unsigned long bytes = 0, lines = 0, bits = 0;
    for (unsigned j = 0; j < n; ++j) {
        bytes += counts[j].bytes;
        lines += counts[j].feeds;
        bits += counts[j].bits;
    }
    if (bytes != input.size) return 2;
    if (!id) {
        write_text("EL1 boot, ");
        decimal(n);
        write_text(n == 1 ? " core, " : " cores, ");
        decimal(bytes);
        write_text(" bytes, ");
        decimal(lines);
        write_text(" line feeds, ");
        decimal(bits);
        write_text(" set bits\n");
    }
    return (lines << 32) | bits;
}
