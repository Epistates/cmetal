#include <stdio.h>
#include "mix.h"

unsigned fingerprint(const char *text) {
    unsigned state = 17;
    for (const unsigned char *p = (const unsigned char *)text; *p; ++p)
        state = mix_byte(state, *p);
    return state;
}

int main(int argc, char **argv) {
    printf("%08x\n", fingerprint(argc > 1 ? argv[1] : "Metal"));
    return 0;
}
