#pragma once
#include <stddef.h>
#include <stdint.h>

typedef struct { unsigned long bytes, feeds, bits; } Counts;
typedef Counts (*Scan)(const uint8_t *, size_t);

// A packed record exercises both unaligned data and code pointers.
typedef struct __attribute__((packed)) {
    uint8_t version;
    const uint8_t *data;
    size_t size;
    Scan scan;
} Input;

extern const Input input;
Counts count_bytes(const uint8_t *, size_t);
