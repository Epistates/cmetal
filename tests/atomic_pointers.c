#include <pthread.h>
#include <stdatomic.h>
#include <stddef.h>
#include <stdint.h>

struct Ticket { int slot, owner, check; };
enum { Threads = 4, Count = 2048, Total = Threads * Count };
typedef _Atomic(struct Ticket *) Cursor;
extern struct Ticket tickets[Total];
extern Cursor next;
void *claim(void *);
int exercise(void);

#ifdef DRIVER
struct Ticket tickets[Total];
Cursor next = tickets;
int main(void) {
    int result = exercise();
    if (result) return result;
    pthread_t threads[Threads];
    int ids[Threads];
    for (int i = 0; i < Threads; ++i) {
        ids[i] = i + 1;
        if (pthread_create(&threads[i], 0, claim, &ids[i])) return 20;
    }
    for (int i = 0; i < Threads; ++i) {
        void *error = 0;
        if (pthread_join(threads[i], &error) || error) return 21;
    }
    if (atomic_load(&next) != tickets + Total) return 22;
    for (int i = 0; i < Total; ++i) {
        struct Ticket t = tickets[i];
        if (!t.owner || t.slot != i || t.check != i + t.owner) return 23;
    }
    return 0;
}
#else
void *claim(void *arg) {
    int owner = *(int *)arg;
    for (int i = 0; i < Count; ++i) {
        struct Ticket *p = atomic_fetch_add_explicit(&next, 1, memory_order_relaxed);
        if ((uintptr_t)p < (uintptr_t)tickets || (uintptr_t)p >= (uintptr_t)(tickets + Total)) return arg;
        int slot = (int)(p - tickets);
        p->slot = slot;
        p->owner = owner;
        p->check = slot + owner;
    }
    return 0;
}

static int data[] = {0,1,2,3,4,5,6,7};
static int * _Atomic global = &data[2];
static _Atomic(int) count;
static int delta(void) { ++count; return -2; }
struct Wide { long a, b; };
#define CHECK_STEP(T, N) do { \
    T a[5]; _Atomic(T *) ptr = a + 2; \
    if (++ptr != a + 3 || ptr-- != a + 3 || ptr != a + 2) return N; \
    if (atomic_fetch_add(&ptr, -1) != a+2 || atomic_fetch_sub(&ptr, -2) != a+1 || ptr != a+3) return N; \
} while (0)

int exercise(void) {
    _Static_assert(ATOMIC_POINTER_LOCK_FREE == 2, "lock free");
    _Static_assert(sizeof(Cursor) == 8 && _Alignof(Cursor) == 8, "layout");
    _Static_assert(sizeof(struct Ticket) == 12, "odd stride");
    CHECK_STEP(char, 1);
    CHECK_STEP(short, 2);
    CHECK_STEP(int, 3);
    CHECK_STEP(long, 4);
    CHECK_STEP(struct Wide, 5);
    CHECK_STEP(struct Ticket, 6);
    typedef int *IP;
    volatile _Atomic(IP) p = &data[3];
    if (!atomic_is_lock_free(&p) || !_Generic(p, int *:1, default:0)) return 7;
    if (!_Generic(&p, volatile _Atomic(int *) *:1, default:0)) return 8;
    if (*p++ != 3 || *--p != 3 || *++p != 4) return 9;
    if (atomic_fetch_add(&p, delta()) != data+4 || count != 1 || p != data+2) return 10;
    if (atomic_exchange(&p, data+5) != data+2) return 11;
    int *expected = data;
    if (atomic_compare_exchange_strong(&p, &expected, data+6) || expected != data+5) return 12;
    if (!atomic_compare_exchange_strong(&p, &expected, data+6) || *atomic_load(&p) != 6) return 13;
    _Atomic(int *) *ref = &global;
    if (*(*ref)++ != 2 || *global != 3) return 14;
    atomic_store(ref, 0);
    if (global) return 15;
    _Atomic(void *) raw;
    atomic_init(&raw, data);
    if (atomic_load(&raw) != data) return 16;
    _Atomic int *other = &count;
    if (++*other != 2 || count != 2) return 17;
    _Atomic(const int *) read_only = data;
    if (*++read_only != 1) return 18;
    return 0;
}
#endif
