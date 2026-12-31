#include "tally.h"

extern int putchar(int c);
extern int puts(const char *s);

static void print_number(int value) {
    char digits[10];
    int n = 0;
    // Every nonnegative count, including zero, has at least one digit.
    do {
        digits[n++] = '0' + value % 10;
        value /= 10;
    } while (value);
    while (n) putchar(digits[--n]);
}

int main(int argc, char **argv) {
    const char *text = "Metal 3!";
    if (argc > 1) text = argv[1];
    int total = 0;
    while (*text) total = record(*text++);
    for (int i = 0; i < CATEGORIES; ++i) {
        print_number(counts[i]);
        putchar(' ');
        puts(labels[i]);
    }
    print_number(total);
    puts(" total");
    return 0;
}
