// No definitions of these names are supplied. A type-only use must
// leave no relocation, including when a VLA is live in the same scope.
#include <stdio.h>
extern long unavailable(int);
extern volatile int probe;
struct Packet { int k; long data[3]; };
extern struct Packet packet(int);
typedef __typeof__(packet(probe++)) Message;
typedef __typeof__(((Message *)0)->data) Payload;
static Payload data = {17, 19, 23};
static typeof(data) second = {1, 3, 5};
static typeof(data) *table = &second;

#define CHECK(A,B) _Static_assert(__builtin_types_compatible_p(A, B), #A)
#define TYPE(X) __typeof__(X)
static const volatile int constant = 42;
static const volatile int *const restrict address = &constant;
static _Atomic int value = 4;
CHECK(TYPE(constant) *, const volatile int *);
CHECK(__typeof_unqual__(constant) *, int *);
CHECK(TYPE(value) *, _Atomic int *);
CHECK(__typeof_unqual__(value) *, int *);
CHECK(__typeof_unqual__(address) *, const volatile int **);
CHECK(TYPE(data), long[3]);
CHECK(TYPE("literal"), char[8]);
CHECK(TYPE(data) *, long (*)[3]);
CHECK(TYPE(1 ? data : second), long *);
CHECK(TYPE(((Message *)0)->k), int);
CHECK(TYPE(unavailable(0)), long);
CHECK(TYPE((int)constant) *, int *);
CHECK(TYPE((constant, constant)) *, int *);

long increase(long n) { return n + 1; }
TYPE(increase) other;
long other(long n) { return n + 4; }
static __typeof(increase) *callback = other;

static int inspect(int n) {
    int a = n, b = n + 1;
    typedef typeof(short[a++][b++]) Matrix;
    Matrix grid;
    typeof(grid) copy;
    typeof(*grid) *cursor = grid;
    __typeof__(*(cursor++)) row;
    typeof(unavailable(probe++)) scalar = 7;
    typeof(packet(a++)) msg = {n, {1, 2, 3}};
    typeof(*table) independent = {5, 7, 9};
    typeof(callback) fp = callback;
    typeof(*fp) *fn = increase;
    __typeof_unqual__(constant) change = msg.k;
    ++change;
    grid[n - 1][n] = n + 3;
    copy[n - 1][n] = grid[n - 1][n] + 1;
    row[n] = copy[n - 1][n] + 2;
    unsigned long one = sizeof(typeof(*cursor++));
    unsigned long two = 0 && sizeof(typeof(*cursor++));
    unsigned long three = sizeof(typeof(*cursor++)[3]);
    unsigned long four = sizeof(typeof(typeof(*cursor++)));
    unsigned long ignored = sizeof(sizeof(typeof(*cursor++)));
    unsigned long fresh = sizeof(typeof(short[a++][b++]));
    int counter = 0;
    for (typeof(msg.k) j = 0; j < 3; j++) {
        typedef typeof(independent[j]) Element;
        typeof(Element) v = independent[j];
        counter += sizeof(typeof(unavailable(a++))) + v + data[j] + (*table)[j];
    }
    int first = sizeof(typeof(first)), next = sizeof(typeof(first)) + first;
    printf("%d %d %d %zu %zu %zu %td %zu %zu %zu %zu %zu %zu %d %ld %ld %d %d %d\n",
           n, a, b, sizeof grid, sizeof copy, sizeof row, cursor - grid,
           one, two, three, four, ignored, fresh, row[n], fp(n), fn(n),
           change, next, counter + (int)scalar);
    return 0;
}

typedef typeof(long) Word;
struct Wrapper { typeof(Word) words[2]; };
typedef typeof(((struct Wrapper *)0)->words[0]) Element;
typedef typeof((int[]){3, 4}) Pair;
typedef int Vector __attribute__((vector_size(16)));
int shadow;
static int local_statics(int n) {
    char shadow;
    short grid[2][3][4];
    static typeof(shadow) byte = 5;
    static typeof(grid) cells = { [1][2]={1,2,3,4} };
    static typeof(cells) copy = {{{4,5,6}}};
    static typeof(n) total = 0;
    total += n;
    Vector v;
    static typeof(v) lanes = {1, 2, 3, 4};
    typeof(int[n]) (*p);
    if (sizeof *p != n * sizeof(int) || sizeof(Pair) != 8 || sizeof(Element) != 8) return -1;
    if (sizeof byte != 1 || sizeof cells != 48 || sizeof copy != 48) return -2;
    if ((unsigned long)&lanes & 15) return -3;
    return byte + cells[1][2][3] + copy[0][0][2] + lanes[2] + total;
}

int main(void) {
    if (local_statics(3) != 21 || local_statics(4) != 25) return 1;
    for (int n = 5; n <= 68; ++n) inspect(n);
    return 0;
}
