// Every mixed build exchanges the same ordinary integers and pointers.
// The atomic built-ins provide all synchronization between the workers.
#include <pthread.h>
#include <stddef.h>
#include <stdint.h>
#include <stdatomic.h>
#include <stdio.h>

struct Counters {
    unsigned long long count;
    unsigned char lock;
    unsigned char narrow;
    unsigned total;
};
void *add(void *);
unsigned long long current(struct Counters *);
int next(int n);

#ifdef PROVIDE
void *add(void *p) {
    struct Counters *c = p;
    for (int i = 0; i < 1800; ++i) {
        __atomic_add_fetch(&c->count, 0x100000003ULL, __ATOMIC_RELAXED);
        __atomic_fetch_add(&c->narrow, 5, __ATOMIC_ACQ_REL);
        while (__atomic_test_and_set(&c->lock, __ATOMIC_ACQUIRE)) {}
        c->total += 11;
        __atomic_clear(&c->lock, __ATOMIC_RELEASE);
    }
    return NULL;
}

unsigned long long current(struct Counters *c) {
    return __atomic_load_n(&c->count, __ATOMIC_ACQUIRE);
}
int next(int n) { return n + 1; }
#else
static int calls;
static int order(void) {
    ++calls;
    return __ATOMIC_SEQ_CST;
}
static int weak_calls;
static int weak(void) { ++weak_calls; return 0; }

int main(void) {
    struct Counters c = {0};
    pthread_t threads[4];
    for (int i = 0; i < 4; ++i) if (pthread_create(&threads[i], NULL, add, &c)) return 1;
    for (int i = 0; i < 4; ++i) if (pthread_join(threads[i], NULL)) return 2;
    if (current(&c) != 7200 * 0x100000003ULL || c.narrow != (unsigned char)(7200 * 5) ||
        c.total != 7200 * 11 || c.lock) return 3;

    long data[4] = {7, 11, 13, 15};
    long *cursor = data;
    if (__atomic_add_fetch(&cursor, sizeof(long), 0) != data + 1) return 4;
    if (__atomic_fetch_sub(&cursor, sizeof(long), 0) != data + 1 || cursor != data) return 5;
    long *expected = data + 1;
    if (__atomic_compare_exchange_n(&cursor, &expected, data + 2, weak(), order(), order())) return 6;
    if (expected != data || cursor != data || weak_calls != 1 || calls != 2) return 7;
    if (!__atomic_compare_exchange_n(&cursor, &expected, data + 2, 0, order(), order())) return 8;
    if (expected != data || *cursor != 13 || calls != 4) return 9;
    if (*__atomic_exchange_n(&cursor, data + 1, 5) != 13 || *cursor != 11) return 10;
    typedef int (*Callback)(int);
    Callback cb = NULL;
    __atomic_store_n(&cb, next, __ATOMIC_RELEASE);
    if (__atomic_load_n(&cb, __ATOMIC_ACQUIRE)(41) != 42) return 11;

    void (*signal_fence)(memory_order) = &atomic_signal_fence;
    void (*thread_fence)(memory_order) = &atomic_thread_fence;
    signal_fence(memory_order_acquire);
    thread_fence(memory_order_release);
    __atomic_thread_fence(order());
    __atomic_signal_fence(order());
    if (calls != 6) return 12;
    volatile signed char values[] = {-3, 12};
    int i = 0;
    if (__atomic_exchange_n(&values[i++], -12, order()) != -3 || i != 1 ||
        calls != 7 || values[0] != -12) return 13;
    short s = -34;
    if (__atomic_sub_fetch(&s, 9, 0) != -43 || __atomic_fetch_add(&s, 3, 0) != -43 || s != -40) return 14;
    unsigned char b = 0x80;
    if (!__atomic_test_and_set(&b, 2) || b != 1) return 15;
    __atomic_clear(&b, 3);
    if (__atomic_test_and_set(&b, 2) || b != 1) return 16;
    unsigned long long mask = 0x7755aa00ffff1234ULL;
    for (int k = 0; k < 8; ++k) {
        unsigned long long v = 0xf0000000aa553333ULL >> k;
        printf("%llx ", __atomic_fetch_and(&mask, v, 0));
        printf("%llx ", __atomic_or_fetch(&mask, ~v, 0));
        printf("%llx ", __atomic_fetch_xor(&mask, 0x1248ULL << k, 0));
        printf("%llx ", __atomic_nand_fetch(&mask, v, 0));
        printf("%llx ", __atomic_fetch_nand(&mask, ~v, 0));
        printf("%llx ", __atomic_xor_fetch(&mask, v << 4, 0));
        printf("%llx ", __atomic_fetch_or(&mask, 9, 0));
        printf("%llx\n", __atomic_and_fetch(&mask, ~3ULL, 0));
    }
    return 0;
}
#endif
