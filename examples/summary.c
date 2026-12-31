#include <stdarg.h>
#include <stdio.h>

// Each reading arrives as an int, including values passed as short.
static void summary(const char *name, int count, ...) {
    if (count <= 0) return;
    va_list readings;
    va_start(readings, count);
    int low = va_arg(readings, int);
    int high = low;
    long sum = low;
    for (int i = 1; i < count; ++i) {
        int value = va_arg(readings, int);
        if (value < low) low = value;
        if (value > high) high = value;
        sum += value;
    }
    va_end(readings);
    printf("%s  count=%d  range=%d..%d  sum=%ld\n", name, count, low, high, sum);
}

int main(void) {
    short initial = -4;
    summary("north", 5, initial, 0, 3, 7, 9);
    summary("south", 3, 11, 10, 8);
    return 0;
}
