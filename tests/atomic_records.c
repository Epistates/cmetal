#include <pthread.h>
#include <stdatomic.h>
#include <stddef.h>
#include <stdint.h>

typedef struct { unsigned n, inverse; } Pair;
typedef _Atomic(Pair) Cell;
struct Shared { char first; Cell cell; char last; };

_Static_assert(sizeof(Pair)==8 && _Alignof(Pair)==4, "non-atomic");
_Static_assert(sizeof(Cell)==8 && _Alignof(Cell)==8, "atomic");
_Static_assert(offsetof(struct Shared, cell)==8 && sizeof(struct Shared)==24, "aligned member");

enum { Threads=4, Steps=3000 };
extern struct Shared shared;
void *advance(void *);
Pair read_cell(const volatile Cell *);
int check(void);
typedef struct { float x, y; } Point;
typedef _Atomic(Point) Position;
Cell copy_pair(Cell value);
Position move_point(Position value, Point delta);

#ifdef DRIVER
struct Shared shared;
int main(void) {
    int result = check();
    if (result) return result;
    // The atomic form travels in integer registers even for float pairs.
    Point start = { 1.25f, -4.f }, delta = { 5.f, 7.5f };
    Position destination = move_point(start, delta);
    Point end = destination;
    if (end.x != 6.25f || end.y != 3.5f) return 18;
    Pair before = { 8, 6 };
    Cell copied = copy_pair(before);
    Pair after = copied;
    if (after.n != 8 || after.inverse != 6) return 19;
    shared.first = 38;
    shared.last = 12;
    Pair initial = { 0, ~0u };
    atomic_init(&shared.cell, initial);
    pthread_t jobs[Threads];
    for (int i=0; i<Threads; ++i) {
        if (pthread_create(&jobs[i], 0, advance, &shared)) return 20;
    }
    for (int i=0; i<Threads; ++i) {
        void *error = 0;
        if (pthread_join(jobs[i], &error) || error) return 21;
    }
    Pair pair = read_cell(&shared.cell);
    if (pair.n != Steps*Threads || pair.inverse != ~pair.n) return 22;
    if (shared.first != 38 || shared.last != 12) return 23;
    return 0;
}
#else
Cell copy_pair(Cell value) { return value; }
Position move_point(Position value, Point delta) {
    Point before = value;
    Point after = { before.x + delta.x, before.y + delta.y };
    value = after;
    return value;
}
Pair read_cell(const volatile Cell *p) { return *p; }

void *advance(void *data) {
    struct Shared *s = data;
    for (int i=0; i<Steps; ++i) {
        Pair prev = atomic_load_explicit(&s->cell, memory_order_acquire);
        for (;;) {
            if (prev.n != ~prev.inverse) return data;
            unsigned value = prev.n + 1;
            Pair next = { value, ~value };
            if (atomic_compare_exchange_weak_explicit(&s->cell, &prev, next,
                                                       memory_order_acq_rel, memory_order_acquire)) break;
        }
    }
    return 0;
}

struct Byte { unsigned char x; };
struct Half { unsigned short x; };
struct Word { unsigned x; };
#define CHECK_WIDTH(T, A, B, N) do { \
    _Atomic(T) value; \
    T a={A}, b={B}; \
    atomic_init(&value, a); \
    if (!atomic_is_lock_free(&value) || atomic_exchange(&value,b).x != A) return N; \
    if (atomic_compare_exchange_strong(&value,&a,b) || a.x != B) return N; \
    b.x=A; \
    if (!atomic_compare_exchange_strong(&value,&a,b) || atomic_load(&value).x != A) return N; \
} while (0)

static unsigned total(Pair a, Pair b, Pair c, Pair d) {
    return a.n + b.n*2 + c.n*3 + d.n*4;
}
static Cell seed;

int check(void) {
    CHECK_WIDTH(struct Byte, 0xb1, 0xfe, 1);
    CHECK_WIDTH(struct Half, 0xafff, 0xdef0, 2);
    CHECK_WIDTH(struct Word, 0xcdef9876u, 0xffffffffu, 3);
    volatile Cell cells[2];
    Pair a={ 7, 8 }, b={ 13, 14 };
    atomic_init(&cells[0], a);
    atomic_store_explicit(&cells[1], b, memory_order_release);
    if (!atomic_is_lock_free(&cells[0])) return 4;
    Pair old = atomic_exchange_explicit(&cells[0], b, memory_order_acq_rel);
    if (old.n!=7 || old.inverse!=8 || atomic_load(&cells[0]).inverse!=14) return 5;
    if (atomic_compare_exchange_strong(&cells[0], &a, b)) return 6;
    if (a.n!=13 || a.inverse!=14) return 7;
    Pair replacement = { 50, 51 };
    if (!atomic_compare_exchange_strong(&cells[0], &a, replacement)) return 8;
    Pair snapshot = cells[0];
    if (snapshot.n!=50 || snapshot.inverse!=51) return 9;
    if (sizeof(snapshot = cells[1]) != sizeof(Pair) || snapshot.n != 50) return 13;
    Pair assigned = (seed = snapshot);
    cells[1] = seed;
    if (assigned.n!=50 || read_cell(&cells[1]).inverse!=51) return 10;
    cells[1] = b;
    if (total(cells[0], atomic_load(&cells[1]), read_cell(&seed), b) != 278) return 11;
    Pair choice = b.n ? cells[1] : cells[0];
    if (choice.n!=13 || choice.inverse!=14) return 12;
    return 0;
}
#endif
