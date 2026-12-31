// GNU C dispatch with one decoder and three representations. The
// relative tables can live entirely in read-only, relocation-free data.
#include <stddef.h>
#include <stdio.h>

#ifndef SCOPE_JUMPS
#define SCOPE_JUMPS 5
#endif

static unsigned long interpret(int mode, const unsigned char *ops, int n, unsigned long state) {
    static void *const absolute[] = {&&inc, &&scale, &&shift, &&sub, &&mix, &&swap};
    static const int offsets[] = {&&inc - &&base, &&scale - &&base, &&shift - &&base,
                                  &&sub - &&base, &&mix - &&base, &&swap - &&base};
    static const long wide[] = {(&&inc - &&base), (&&scale - &&base), (&&shift - &&base),
                                (&&sub - &&base), (&&mix - &&base), (&&swap - &&base)};
    int i = 0;
    goto base;
inc:
    state += i + 1;
    goto base;
scale:
    state *= 7;
    goto base;
shift:
    state ^= state >> 9;
base:
    if (i == n) return state;
    unsigned char op = ops[i++];
    if (!mode) goto *absolute[op];
    if (mode == 1) goto *(&&base + offsets[op]);
    goto *(&&base + wide[op]);
sub:
    state -= 3 * i;
    goto base;
mix:
    state ^= 101;
    goto base;
swap:
    state = (state << 11) | (state >> 53);
    goto base;
}

static int jumps(int n) {
    static void *const table[5] = {[3 ... 4] = &&end, [0] = &&start, [1 ... 2] = &&body};
    void *automatic[] = {&&start, &&body, &&end};
    if (automatic[0] != table[0] || automatic[1] != table[1] || automatic[2] != table[4]) return 1;
    int entered = 0, total = 0;
    goto *table[0];
start:
    ++entered;
    goto *automatic[1];
body:
    if (++total < n) goto *table[1 + total % 2];
    goto *(entered == 1 ? table[3] : automatic[0]);
end:
    return total != n || entered != 1;
}

static int scopes(int n, int repetitions) {
    int a[n];
    a[n - 1] = 71;
    int x = 0;
    void *p = &&next;
next:
    if (x++ < repetitions) {
        volatile char scratch[n * 67];
        scratch[n * 67 - 1] = 19;
        if (scratch[n * 67 - 1] != 19) return 1;
        goto *p;
    }
    return a[n - 1] != 71;
}

int main(void) {
    unsigned char ops[256];
    for (int i = 0; i < 256; ++i) ops[i] = (i * i + i / 5 + 1) % 6;
    for (int n = 0; n <= 256; ++n) {
        unsigned long r = interpret(0, ops, n, 17);
        if (r != interpret(1, ops, n, 17) || r != interpret(2, ops, n, 17)) return 1;
        printf("%d %lu\n", n, r);
    }
    if (jumps(10003)) return 2;
    if (scopes(1051, SCOPE_JUMPS)) return 3;
    return 0;
}
