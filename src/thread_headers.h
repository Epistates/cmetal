#pragma once

// The macOS SDK provides pthreads but no C11 <threads.h>. These adapters
// go through the same C frontend as any other static inline definition.
namespace mc {
inline constexpr char threadsHeader[] = R"c(#pragma once
#include <pthread.h>
#include <errno.h>
#include <stdlib.h>
#include <time.h>

#if __STDC_VERSION__ < 202311L
#define thread_local _Thread_local
#endif
#define TSS_DTOR_ITERATIONS 4
#define ONCE_FLAG_INIT PTHREAD_ONCE_INIT
typedef pthread_t thrd_t;
typedef pthread_key_t tss_t;
typedef pthread_once_t once_flag;
typedef pthread_cond_t cnd_t;
typedef int (*thrd_start_t)(void *);
typedef void (*tss_dtor_t)(void *);
enum { thrd_success, thrd_nomem, thrd_timedout, thrd_busy, thrd_error };
enum { mtx_plain = 0, mtx_recursive = 1, mtx_timed = 2 };

static inline int __mc_thread_result(int __r) {
    if (!__r) return thrd_success;
    if (__r == ENOMEM) return thrd_nomem;
    if (__r == ETIMEDOUT) return thrd_timedout;
    if (__r == EBUSY) return thrd_busy;
    return thrd_error;
}

typedef struct { thrd_start_t __run; void *__arg; } __mc_start;
static inline void *__mc_start_thread(void *__p) {
    __mc_start *__s = __p;
    thrd_start_t __run = __s->__run;
    void *__arg = __s->__arg;
    free(__p);
    return (void *)(long)__run(__arg);
}
static inline int thrd_create(thrd_t *__thread_id, thrd_start_t __run, void *__arg) {
    __mc_start *__s = malloc(sizeof *__s);
    if (!__s) return thrd_nomem;
    __s->__run = __run;
    __s->__arg = __arg;
    int __r = pthread_create(__thread_id, 0, __mc_start_thread, __s);
    if (__r) free(__s);
    return __mc_thread_result(__r);
}
static inline thrd_t thrd_current(void) { return pthread_self(); }
static inline int thrd_equal(thrd_t __a, thrd_t __b) { return pthread_equal(__a, __b); }
static inline int thrd_detach(thrd_t __t) { return __mc_thread_result(pthread_detach(__t)); }
static inline _Noreturn void thrd_exit(int __code) { pthread_exit((void *)(long)__code); }
static inline int thrd_join(thrd_t __t, int *__result) {
    void *__value;
    if (pthread_join(__t, &__value)) return thrd_error;
    if (__result) *__result = (int)(long)__value;
    return thrd_success;
}
static inline int thrd_sleep(const struct timespec *__ts, struct timespec *__left) {
    if (!nanosleep(__ts, __left)) return 0;
    return errno == EINTR ? -1 : -2;
}
int sched_yield(void);
static inline void thrd_yield(void) { sched_yield(); }

static inline void call_once(once_flag *__flag, void (*__fn)(void)) {
    pthread_once(__flag, __fn);
}
static inline int tss_create(tss_t *__key, tss_dtor_t __fn) {
    return __mc_thread_result(pthread_key_create(__key, __fn));
}
static inline void tss_delete(tss_t __key) { pthread_key_delete(__key); }
static inline void *tss_get(tss_t __key) { return pthread_getspecific(__key); }
static inline int tss_set(tss_t __key, void *__p) {
    return __mc_thread_result(pthread_setspecific(__key, __p));
}

// Untimed locks use a native mutex directly. Darwin has no
// pthread_mutex_timedlock. Timed locks protect ownership and recursion
// depth with a short-held gate, then sleep on a condition variable.
// A waiter never holds the gate while running its critical section.
typedef struct {
    pthread_mutex_t __gate;
    pthread_cond_t __available;
    pthread_t __owner;
    unsigned __depth;
    int __kind;
} mtx_t;

static inline int mtx_init(mtx_t *__m, int __kind) {
    if (__kind & ~(mtx_recursive | mtx_timed)) return thrd_error;
    __m->__kind = __kind;
    __m->__depth = 0;
    int __r;
    if (__kind == mtx_recursive) {
        pthread_mutexattr_t __attr;
        if (pthread_mutexattr_init(&__attr)) return thrd_error;
        __r = pthread_mutexattr_settype(&__attr, PTHREAD_MUTEX_RECURSIVE);
        if (!__r) __r = pthread_mutex_init(&__m->__gate, &__attr);
        pthread_mutexattr_destroy(&__attr);
    } else __r = pthread_mutex_init(&__m->__gate, 0);
    if (!__r && (__kind & mtx_timed)) {
        __r = pthread_cond_init(&__m->__available, 0);
        if (__r) pthread_mutex_destroy(&__m->__gate);
    }
    return __r ? thrd_error : thrd_success;
}
static inline void mtx_destroy(mtx_t *__m) {
    if (__m->__kind & mtx_timed) pthread_cond_destroy(&__m->__available);
    pthread_mutex_destroy(&__m->__gate);
}

static inline int __mc_wait(pthread_cond_t *__c, pthread_mutex_t *__m, const struct timespec *__until) {
    return __until ? pthread_cond_timedwait(__c, __m, __until) : pthread_cond_wait(__c, __m);
}
static inline int __mc_claim(mtx_t *__m, const struct timespec *__until, int __try_only) {
    pthread_t __self = pthread_self();
    while (__m->__depth) {
        if ((__m->__kind & mtx_recursive) && pthread_equal(__m->__owner, __self)) {
            if (__m->__depth == ~0u) return thrd_error;
            ++__m->__depth;
            return thrd_success;
        }
        if (__try_only) return thrd_busy;
        int __r = __mc_wait(&__m->__available, &__m->__gate, __until);
        if (__r) {
            // A timeout can race with the signal from the last owner.
            if (!__m->__depth) pthread_cond_signal(&__m->__available);
            return __mc_thread_result(__r);
        }
    }
    __m->__owner = __self;
    __m->__depth = 1;
    return thrd_success;
}
static inline int __mc_lock(mtx_t *__m, const struct timespec *__until, int __try_only) {
    int __r = __try_only ? pthread_mutex_trylock(&__m->__gate) : pthread_mutex_lock(&__m->__gate);
    if (__r || !(__m->__kind & mtx_timed)) return __mc_thread_result(__r);
    __r = __mc_claim(__m, __until, __try_only);
    pthread_mutex_unlock(&__m->__gate);
    return __r;
}
static inline int mtx_lock(mtx_t *__m) { return __mc_lock(__m, 0, 0); }
static inline int mtx_trylock(mtx_t *__m) { return __mc_lock(__m, 0, 1); }
static inline int mtx_timedlock(mtx_t *restrict __m, const struct timespec *restrict __until) {
    if (!(__m->__kind & mtx_timed)) return thrd_error;
    return __mc_lock(__m, __until, 0);
}
static inline int mtx_unlock(mtx_t *__m) {
    if (!(__m->__kind & mtx_timed)) return __mc_thread_result(pthread_mutex_unlock(&__m->__gate));
    if (pthread_mutex_lock(&__m->__gate)) return thrd_error;
    int __r = thrd_error;
    if (__m->__depth && pthread_equal(__m->__owner, pthread_self())) {
        if (!--__m->__depth) pthread_cond_signal(&__m->__available);
        __r = thrd_success;
    }
    pthread_mutex_unlock(&__m->__gate);
    return __r;
}

static inline int cnd_init(cnd_t *__c) { return __mc_thread_result(pthread_cond_init(__c, 0)); }
static inline void cnd_destroy(cnd_t *__c) { pthread_cond_destroy(__c); }
static inline int cnd_signal(cnd_t *__c) { return __mc_thread_result(pthread_cond_signal(__c)); }
static inline int cnd_broadcast(cnd_t *__c) { return __mc_thread_result(pthread_cond_broadcast(__c)); }
static inline int __mc_cnd_wait(cnd_t *__c, mtx_t *__m, const struct timespec *__until) {
    if (!(__m->__kind & mtx_timed))
        return __mc_thread_result(__mc_wait(__c, &__m->__gate, __until));
    if (pthread_mutex_lock(&__m->__gate)) return thrd_error;
    unsigned __depth = __m->__depth;
    if (!__depth || !pthread_equal(__m->__owner, pthread_self())) {
        pthread_mutex_unlock(&__m->__gate);
        return thrd_error;
    }
    // Release ownership and start the wait under the same gate. Reclaim
    // the mutex even after timeout before returning to the caller.
    __m->__depth = 0;
    pthread_cond_signal(&__m->__available);
    int __r = __mc_wait(__c, &__m->__gate, __until);
    int __locked = __mc_claim(__m, 0, 0);
    if (__locked == thrd_success) __m->__depth = __depth;
    pthread_mutex_unlock(&__m->__gate);
    return __locked == thrd_success ? __mc_thread_result(__r) : __locked;
}
static inline int cnd_wait(cnd_t *__c, mtx_t *__m) { return __mc_cnd_wait(__c, __m, 0); }
static inline int cnd_timedwait(cnd_t *restrict __c, mtx_t *restrict __m,
                                const struct timespec *restrict __until) {
    return __mc_cnd_wait(__c, __m, __until);
}
)c";
} // namespace mc
