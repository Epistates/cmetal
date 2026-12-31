#include <stddef.h>

int putchar(int);

// An unsigned char pointer can inspect the bytes of any object.
static void print_bytes(const void *object, size_t count) {
    const unsigned char *bytes = (const unsigned char *)object;
    const char *hex = "0123456789abcdef";
    for (size_t i = 0; i < count; ++i) {
        if (i) putchar(' ');
        putchar(hex[bytes[i] >> 4]);
        putchar(hex[bytes[i] & 15]);
    }
    putchar('\n');
}

int main(void) {
    unsigned word = 0x12345678;
    print_bytes(&word, sizeof word);
    return 0;
}
