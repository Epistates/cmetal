// The main thread stays alive through both waves. Each worker publishes
// addresses inside the mutex and keeps its objects alive until the last
// worker has compared all of them. No thread reads another's objects.
#include <pthread.h>
#include <stdint.h>
#include <stdio.h>

enum { workers = 12 };
typedef int Quad __attribute__((vector_size(16)));
struct Pair { int first; double second; };

static pthread_mutex_t mutex = PTHREAD_MUTEX_INITIALIZER;
static pthread_cond_t ready = PTHREAD_COND_INITIALIZER;
static int count;
static int *addresses[workers + 1][3];
static int ordinary __attribute__((section("__DATA,__shared"))) = 30;
static int start;

_Thread_local int number = 9, zero;
static __thread int array[5] = { 1, 2, 3, 4, 5 };
static _Thread_local Quad lanes = { 11, 12, 13, 14 };
static _Thread_local Quad blank;
_Thread_local static struct Pair pair = { 8, 2.25 };
static _Thread_local int *pointer = &ordinary;
static _Thread_local const char *text = "Darwin";
static _Thread_local volatile int tick;
const _Thread_local int base = 7;
_Thread_local int hidden __attribute__((visibility("hidden"))) = 6;

__attribute__((constructor)) static void init(void) { start = 4; }
__attribute__((destructor)) static void finish(void) { start = 0; }

__attribute__((section("__TEXT,__local"))) static int *local(void) {
    static _Thread_local int value = 87;
    return &value;
}

static int update(int n) {
    extern _Thread_local int number;
    int *p = local();
    if (start != 4 || base != 7 || hidden != 6 || *p != 87 || number != 9 || zero) return 1;
    if (pointer != &ordinary || *pointer != 30 || text[0] != 'D' || text[5] != 'n' || tick) return 2;
    if (pair.first != 8 || pair.second != 2.25 || array[1] != 2 || array[3] != 4) return 3;
    if (((uintptr_t)&lanes | (uintptr_t)&blank) & 15) return 4;
    if (blank[2] != 0 || lanes[2] != 13) return 5;
    number += n;
    zero = 3 * n;
    array[3] += n;
    pair.second += n;
    pointer = &array[3];
    hidden ^= n;
    blank = lanes;
    lanes[2] = n;
    *p -= n;
    tick = n + 1;
    return 0;
}

static int check(int n) {
    if (number != 9 + n || zero != 3 * n || *local() != 87 - n || tick != n + 1) return 6;
    if (*pointer != n + 4 || pointer != &array[3] || pair.second != n + 2.25) return 7;
    if (hidden != (6 ^ n) || blank[2] != 13 || lanes[2] != n) return 8;
    return 0;
}

static int publish(void) {
    int *ptrs[] = { &number, &zero, local() };
    int error = 0;
    for (int j = 0; j < 3; ++j) {
        for (int i = 0; i < count; ++i)
            if (addresses[i][j] == ptrs[j]) error = 9;
        addresses[count][j] = ptrs[j];
    }
    ++count;
    return error;
}

static void *worker(void *arg) {
    int n = (int)(uintptr_t)arg;
    int error = update(n);
    pthread_mutex_lock(&mutex);
    error |= publish();
    if (count == workers + 1) pthread_cond_broadcast(&ready);
    while (count < workers + 1) pthread_cond_wait(&ready, &mutex);
    pthread_mutex_unlock(&mutex);
    return (void *)(uintptr_t)(error ? error : check(n));
}

int main(void) {
    pthread_t ids[workers];
    if (update(44) || publish()) return 10;
    for (int wave = 0; wave < 2; ++wave) {
        count = 1;
        for (int i = 0; i < workers; ++i) {
            int n = workers * wave + i + 1;
            if (pthread_create(&ids[i], 0, worker, (void *)(uintptr_t)n)) return 11;
        }
        for (int i = 0; i < workers; ++i) {
            void *result;
            if (pthread_join(ids[i], &result)) return 12;
            if (result) return (int)(uintptr_t)result;
        }
        if (check(44)) return 13;
    }
    puts("24 workers passed");
    return 0;
}
