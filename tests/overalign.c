// Over-aligned objects exercise three different address bases. Incoming
// arguments follow the caller, locals follow the fixed frame, and VLAs
// follow each individual adjustment of the stack pointer.
#include <stdalign.h>
#include <stdarg.h>
#include <stddef.h>
#include <stdint.h>

typedef struct { int serial; alignas(64) long value; } Line;
typedef struct { alignas(32) double a; double b, c, d; } Quad;
_Static_assert(sizeof(Line) == 128 && offsetof(Line, value) == 64, "record padding");
_Static_assert(sizeof(Quad) == 32 && alignof(Quad) == 32, "homogeneous record");

int check(const volatile void *, unsigned);
Line bump(Line, long);
long spilled(long, long, long, long, long, long, long, long, long, Line, long);
double floats(double, double, double, double, double, double, double, double, double, Quad, double);
long variadic(long, ...);
int arrays(int);
int recurse(int);
extern int prefix, suffix;
extern Line table[2];
extern const char text[3];
extern int zero[5];
extern long custom;

#ifdef PROVIDE
int prefix = 19;
Line table[2] = {{1, 2}, {3, 4}};
alignas(256) const char text[3] = "ok";
alignas(4096) int zero[5];
long custom __attribute__((section("__DATA,__placed"), aligned(512))) = 13;
int suffix = 23;

Line bump(Line x, long amount) {
    x.value += amount;
    if (!check(&x, 64)) x.serial = -1;
    return x;
}

long spilled(long a, long b, long c, long d, long e, long f, long g, long h,
             long i, Line line, long last) {
    alignas(128) volatile long fixed = i + last;
    if (!check(&fixed, 128) || !check(&line, 64)) return -1;
    return a + b + c + d + e + f + g + h + fixed + line.value;
}

double floats(double a, double b, double c, double d, double e, double f, double g, double h,
              double i, Quad q, double last) {
    if (!check(&q, 32)) return -1;
    return a + b + c + d + e + f + g + h + i + q.a + q.b + q.c + q.d + last;
}

long variadic(long first, ...) {
    alignas(256) long local = first;
    va_list ap;
    va_start(ap, first);
    long extra = va_arg(ap, long);
    long result = local + extra + va_arg(ap, long);
    va_end(ap);
    return check(&local, 256) ? result : -1;
}

int arrays(int count) {
    alignas(64) int first[count];
    alignas(256) long second[count + 1];
    Line rows[count];
    if (!check(first, 64) || !check(second, 256) || !check(rows, 64)) return 1;
    first[0] = count;
    second[count] = count + 1;
    rows[count - 1].serial = 1;
    rows[count - 1].value = 7;
    if (spilled(1,2,3,4,5,6,7,8,9,rows[count - 1],10) != 62) return 2;
    return first[0] != count || second[count] != count + 1 || rows[count - 1].value != 7;
}

int recurse(int depth) {
    alignas(4096) int values[3] = {depth, 2, 3};
    static alignas(128) int marker = 4;
    if (!check(values, 4096) || !check(&marker, 128)) return 1;
    if (depth && recurse(depth - 1)) return 2;
    return values[0] != depth || marker != 4;
}
#else
int check(const volatile void *p, unsigned n) { return ((uintptr_t)p & (n - 1)) == 0; }
int main(void) {
    Line x = bump(table[1], 5);
    Quad q = {1, 2, 3, 4};
    if (x.serial != 3 || x.value != 9 || table[1].value != 4) return 1;
    if (!check(&x, 64) || !check(table, 64) || !check(&table[1].value, 64)) return 2;
    if (!check(text, 256) || !check(zero, 4096) || !check(&custom, 512)) return 3;
    if (text[1] != 'k' || zero[4] || custom != 13 || prefix != 19 || suffix != 23) return 4;
    if (spilled(1,2,3,4,5,6,7,8,9,x,10) != 64) return 5;
    if (floats(1,2,3,4,5,6,7,8,9,q,10) != 65) return 6;
    if (variadic(7, 11L, 13L) != 31) return 7;
    if (recurse(4)) return 8;
    if (arrays(1) || arrays(33) || arrays(4097)) return 9;
    return 0;
}
#endif
