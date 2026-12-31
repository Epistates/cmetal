// Compute an eight-point discrete Fourier transform using C99 complex values.
#include <complex.h>
#include <math.h>
#include <stdio.h>

static double complex bin(const double *samples, int count, int k) {
    double step = -2.0 * acos(-1.0) * k / count;
    double complex sum = 0;
    for (int j = 0; j < count; ++j)
        sum += samples[j] * cexp(I * (step * j));
    return sum;
}

int main(void) {
    const double samples[] = {1, 0, -1, 0, 1, 0, -1, 0};
    int count = sizeof samples / sizeof *samples;
    for (int k = 0; k < count; ++k) {
        double amplitude = cabs(bin(samples, count, k));
        if (amplitude > 1e-10) printf("bin %d  magnitude %.1f\n", k, amplitude);
    }
    return 0;
}
