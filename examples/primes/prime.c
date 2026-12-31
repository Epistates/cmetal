#include "prime.h"

bool is_prime(int n) {
    if (n < 2) return false;
    for (int divisor = 2; divisor <= n / divisor; ++divisor) {
        if (n % divisor == 0) return false;
    }
    return true;
}
