#pragma once
#include <stdbool.h>

#ifndef PRIME_LIMIT
#define PRIME_LIMIT 100
#endif

#if PRIME_LIMIT > 100
#error The example prints at most two digits
#endif

bool is_prime(int n);
