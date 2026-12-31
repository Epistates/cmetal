#include <stdint.h>

int putchar(int);

// Ordinary memory stands in for a device that requires a data read
// even when the status byte marks the sample as invalid.
struct Port {
    uint8_t valid;
    uint8_t data;
};

int take(volatile struct Port *port) {
    if (!port->valid) {
        (void)port->data;
        return -1;
    }
    int sample = port->data;
    port->valid = 0;
    return sample;
}

int main(void) {
    volatile struct Port ports[] = {{1, 'O'}, {0, '?'}, {1, 'K'}};
    for (int i = 0; i < 3; ++i) {
        int sample = take(&ports[i]);
        if (sample >= 0) putchar(sample);
    }
    putchar('\n');
    return 0;
}
