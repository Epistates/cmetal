#include "prime.h"

extern int putchar(int c);

int main(void) {
    for (int n = 2; n < PRIME_LIMIT; ++n) {
        if (!is_prime(n)) continue;
        if (n != 2) putchar(' ');
        if (n >= 10) putchar('0' + n / 10);
        putchar('0' + n % 10);
    }
    putchar('\n');
    return 0;
}
