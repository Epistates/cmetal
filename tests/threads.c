// Exercise the C11 API through MetalC and Apple Clang with the same
// header. Results depend on synchronization events, never elapsed time.
#include <threads.h>
#include <stdio.h>
#include <stdlib.h>
#include <limits.h>
#include <time.h>

#define CHECK(expr) do { if (!(expr)) { \
    fprintf(stderr, "line %d failed: %s\n", __LINE__, #expr); abort(); \
} } while (0)
#define OK(expr) CHECK((expr) == thrd_success)

enum { N = 12, Iterations = 300 };
static mtx_t lock;
static cnd_t ready, start;
static once_flag initial = ONCE_FLAG_INIT;
static tss_t key;
static thread_local int local = 53;
static int runs, arrived, open, counter;

struct task {
    thrd_t id;
    int index, destroyed;
};

static void init(void) { ++runs; }

static void destructor(void *arg) {
    struct task *task = arg;
    CHECK(!tss_get(key));
    if (++task->destroyed < TSS_DTOR_ITERATIONS) OK(tss_set(key, task));
}

static struct timespec deadline(void) {
    struct timespec time;
    CHECK(timespec_get(&time, TIME_UTC) == TIME_UTC);
    time.tv_sec += 60;
    return time;
}

static int worker(void *arg) {
    struct task *task = arg;
    call_once(&initial, init);
    CHECK(runs == 1 && local == 53 && !tss_get(key));
    OK(tss_set(key, task));
    local = task->index;
    OK(mtx_lock(&lock));
    CHECK(thrd_equal(thrd_current(), task->id));
    ++arrived;
    OK(cnd_signal(&ready));
    while (!open) {
        if (task->index & 1) {
            struct timespec ts = deadline();
            OK(cnd_timedwait(&start, &lock, &ts));
        } else OK(cnd_wait(&start, &lock));
    }
    OK(mtx_unlock(&lock));
    for (int i = 0; i < Iterations; ++i) {
        OK(mtx_lock(&lock));
        ++counter;
        OK(mtx_unlock(&lock));
        if (!(i % 31)) thrd_yield();
    }
    CHECK(tss_get(key) == task && local == task->index);
    if (task->index & 1) thrd_exit(INT_MIN + local);
    return INT_MAX - local;
}

static int try_deadline(void *arg) {
    int kind = *(int *)arg;
    struct timespec past = {1, 0};
    CHECK(mtx_trylock(&lock) == thrd_busy);
    if (kind & mtx_timed) CHECK(mtx_timedlock(&lock, &past) == thrd_timedout);
    return -1234567;
}

static int detached(void *arg) {
    OK(mtx_lock(&lock));
    *(int *)arg = 1;
    OK(cnd_signal(&ready));
    OK(mtx_unlock(&lock));
    return 0;
}

static void round_trip(int kind) {
    struct task tasks[N] = {0};
    thrd_t other;
    struct timespec past = {1, 0};
    int value = 0;
    arrived = open = counter = 0;
    OK(mtx_init(&lock, kind));
    OK(cnd_init(&start));
    OK(cnd_init(&ready));

    OK(mtx_trylock(&lock));
    if (kind & mtx_recursive) {
        OK(mtx_lock(&lock));
        if (kind & mtx_timed) {
            struct timespec ts = deadline();
            OK(mtx_timedlock(&lock, &ts));
            OK(mtx_unlock(&lock));
        }
        OK(mtx_unlock(&lock));
    }
    CHECK(cnd_timedwait(&start, &lock, &past) == thrd_timedout);
    // Check that timeout reacquired the mutex before returning.
    OK(thrd_create(&other, try_deadline, &kind));
    OK(thrd_join(other, &value));
    CHECK(value == -1234567);

    // Publish each ID before the corresponding worker can read it.
    for (int i = 0; i < N; ++i) {
        tasks[i].index = i;
        OK(thrd_create(&tasks[i].id, worker, &tasks[i]));
        CHECK(!thrd_equal(tasks[i].id, thrd_current()));
    }
    while (arrived != N) OK(cnd_wait(&ready, &lock));
    open = 1;
    OK(cnd_broadcast(&start));
    OK(mtx_unlock(&lock));
    for (int i = 0; i < N; ++i) {
        OK(thrd_join(tasks[i].id, &value));
        CHECK(value == (i & 1 ? INT_MIN + i : INT_MAX - i));
        CHECK(tasks[i].destroyed == TSS_DTOR_ITERATIONS);
    }
    CHECK(counter == N * Iterations && runs == 1 && local == 17 && !tss_get(key));

    if (kind & mtx_timed) {
        struct timespec ts = deadline();
        OK(mtx_timedlock(&lock, &ts));
    } else OK(mtx_lock(&lock));
    value = 0;
    OK(thrd_create(&other, detached, &value));
    OK(thrd_detach(other));
    while (!value) OK(cnd_wait(&ready, &lock));
    OK(mtx_unlock(&lock));

    cnd_destroy(&ready);
    cnd_destroy(&start);
    mtx_destroy(&lock);
}

int main(void) {
    struct timespec zero = {0, 0}, bad = {0, 1000000000};
    CHECK(thrd_sleep(&zero, NULL) == 0);
    CHECK(thrd_sleep(&bad, NULL) < -1);
    CHECK(TSS_DTOR_ITERATIONS >= 1);
    local = 17;
    OK(tss_create(&key, destructor));
    round_trip(mtx_plain);
    round_trip(mtx_recursive);
    round_trip(mtx_timed);
    round_trip(mtx_timed | mtx_recursive);
    tss_delete(key);
    printf("%d workers, %d increments, %d destructor calls\n",
           N * 4, N * 4 * Iterations, N * 4 * TSS_DTOR_ITERATIONS);
    return 0;
}
