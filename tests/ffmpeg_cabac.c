// Build this wrapper twice against FFmpeg 7.1's own CABAC implementations.
// The portable configuration keeps the other libraries architecture-neutral.
#include "config.h"
#include <stddef.h>
#include <stdint.h>
#include "libavcodec/cabac.h"
#define UNCHECKED_BITSTREAM_READER 0

#ifdef ARM64_CABAC
#undef HAVE_INLINE_ASM
#define HAVE_INLINE_ASM 1
#include "libavcodec/aarch64/cabac.h"
#else
#include "libavcodec/cabac_functions.h"
#endif

int STEP(CABACContext *context, uint8_t *state) {
    return get_cabac_inline(context, state);
}
