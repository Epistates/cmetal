/* Verify the library across the native ABI. The Python driver also checks
 * the emitted checksums and decompresses every stream independently. */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "zlib.h"

int main(void) {
    const size_t limit = (1UL << 20) + 17;
    unsigned char *input = malloc(limit + 1);
    unsigned char *encoded = malloc(compressBound(limit));
    unsigned char *decoded = malloc(limit + 1);
    if (!input || !encoded || !decoded) return 1;
    /* Offset the buffer to exercise both aligned and trailing CRC paths. */
    unsigned char *p = input + 1;
    size_t n = fread(p, 1, limit, stdin);
    if (ferror(stdin) || fgetc(stdin) != EOF) return 2;
    uLong crc = crc32_z(0, p, n);
    uLong adler = adler32_z(1, p, n);
    size_t left = n / 3, right = n - left;
    if (crc32_combine(crc32_z(0, p, left), crc32_z(0, p + left, right), right) != crc ||
        adler32_combine(adler32_z(1, p, left), adler32_z(1, p + left, right), right) != adler)
        return 3;
    if (fwrite(&crc, sizeof crc, 1, stdout) != 1 ||
        fwrite(&adler, sizeof adler, 1, stdout) != 1) return 4;

    int levels[] = {0, 1, 6, 9};
    for (size_t i = 0; i < sizeof levels / sizeof levels[0]; ++i) {
        uLongf len = compressBound(n), out = n + 1;
        if (compress2(encoded, &len, p, n, levels[i]) != Z_OK) return 5;
        if (uncompress(decoded, &out, encoded, len) != Z_OK ||
            out != n || memcmp(p, decoded, n) != 0) return 6;
        if (fwrite(&len, sizeof len, 1, stdout) != 1 ||
            fwrite(encoded, 1, len, stdout) != len) return 7;
    }
    free(input);
    free(encoded);
    free(decoded);
    return fflush(stdout) != 0;
}
