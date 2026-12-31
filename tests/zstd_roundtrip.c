/* Emit concatenated frames for an independent streaming decoder, or train
   and use a dictionary with the public Zstandard APIs. */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <zdict.h>
#include <zstd.h>

static unsigned char input[300000], decoded[300000], dictionary[4096];

static int train(size_t length) {
    size_t sizes[256];
    if (length != 256 * 512) return 2;
    for (int i = 0; i < 256; ++i) sizes[i] = 512;
    size_t n = ZDICT_trainFromBuffer(dictionary, sizeof dictionary, input, sizes, 256);
    if (ZDICT_isError(n) || !ZDICT_getDictID(dictionary, n)) return 3;
    return fwrite(dictionary, 1, n, stdout) != n;
}

static int unpack(size_t length, const char *path) {
    FILE *file = fopen(path, "rb");
    if (!file) return 4;
    size_t size = fread(dictionary, 1, sizeof dictionary, file);
    if (ferror(file) || fclose(file) || !size) return 5;
    ZSTD_DCtx *context = ZSTD_createDCtx();
    if (!context) return 6;
    size_t n = ZSTD_decompress_usingDict(context, decoded, sizeof decoded, input, length, dictionary, size);
    ZSTD_freeDCtx(context);
    if (ZSTD_isError(n)) return 7;
    return fwrite(decoded, 1, n, stdout) != n;
}

int main(int argc, char **argv) {
    size_t length = fread(input, 1, sizeof input, stdin);
    if (ferror(stdin) || !feof(stdin)) return 1;
    if (argc == 2) return !strcmp(argv[1], "train") ? train(length) : unpack(length, argv[1]);
    size_t capacity = ZSTD_compressBound(length);
    void *buffer = malloc(capacity);
    if (!buffer) return 8;
    const int levels[] = {-5, 1, 3, 7, 15, 19};
    for (size_t i = 0; i < sizeof levels / sizeof levels[0]; ++i) {
        size_t n = ZSTD_compress(buffer, capacity, input, length, levels[i]);
        if (ZSTD_isError(n) || ZSTD_findFrameCompressedSize(buffer, n) != n ||
            ZSTD_getFrameContentSize(buffer, n) != length) return 9;
        size_t written = ZSTD_decompress(decoded, sizeof decoded, buffer, n);
        if (written != length || memcmp(decoded, input, length)) return 10;
        if (fwrite(buffer, 1, n, stdout) != n) return 11;
    }
    free(buffer);
    return 0;
}
