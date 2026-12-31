// PNG simplified API client. stdout carries each RGBA buffer and its
// re-encoded PNG in order so the test can check both against other builds.
#include <png.h>
#include <stdio.h>
#include <stdlib.h>

static int convert(const char *file) {
    png_image img = {0};
    img.version = PNG_IMAGE_VERSION;
    unsigned char *pixels = NULL;
    void *encoded = NULL;
    int failed = 1;
    if (!png_image_begin_read_from_file(&img, file)) goto cleanup;
    img.format = PNG_FORMAT_RGBA;
    png_alloc_size_t bytes = PNG_IMAGE_SIZE(img), n = 0;
    pixels = malloc(bytes);
    if (!pixels || !png_image_finish_read(&img, NULL, pixels, 0, NULL)) goto cleanup;
    if (!png_image_write_to_memory(&img, NULL, &n, 0, pixels, 0, NULL)) goto cleanup;
    encoded = malloc(n);
    if (!encoded || !png_image_write_to_memory(&img, encoded, &n, 0, pixels, 0, NULL)) goto cleanup;
    png_uint_32 sizes[] = {img.width, img.height, (png_uint_32)n};
    failed = fwrite(sizes, 1, sizeof sizes, stdout) != sizeof sizes ||
             fwrite(pixels, 1, bytes, stdout) != bytes ||
             fwrite(encoded, 1, n, stdout) != n;
cleanup:
    if (failed) fprintf(stderr, "%s: %s\n", file, img.message);
    png_image_free(&img);
    free(encoded);
    free(pixels);
    return failed;
}

int main(int argc, char **argv) {
    if (argc < 2) return 2;
    for (int i = 1; i < argc; ++i)
        if (convert(argv[i])) return 1;
    return fflush(stdout) != 0;
}
