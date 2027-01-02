#include "mix.h"

unsigned mix_byte(unsigned state, unsigned byte) {
    return (state ^ byte) * 33u;
}
