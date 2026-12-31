int printf(const char *, ...);
struct Pair { int x, y; };
typedef int (*Unary)(int);
static int id(int x) { return x; }
static inline int inc(int x) { return x + 1; }
static int sub(int x, int y) { return y - x; }
static int total(int a, int b, int c, int d) { return a + b + c + d; }
static int square(int x) { return x * x; }
static int linear(int x, int y) { return 3 * x + y; }
static int compare(int x, int y) { return x < y; }
static int field(const struct Pair *p) { return p->y; }
static unsigned rotate(unsigned x, unsigned s) { return (x << s) | (x >> (32 - s)); }
static unsigned high(unsigned x) { return __builtin_clz(x); }
static float round32(double x) { return x + 0.5; }
static unsigned long widen(int a) { return a * 128ul; }
static int fixed(void) { return 41; }
static _Bool truth(signed char x) { return x; }
static short narrow(long x) { return x; }
static Unary callback = square;
static int state;
static int modify(int x) { state += x; return state; }
static int once(int x) __attribute__((noinline));
static int once(int x) { return x - 1; }
static int __attribute__((__noinline__)) retained(int x) { return x + 3; }
static int __attribute__((used)) required(int x) { return x - 3; }
static int read_volatile(volatile int *p) { return *p; }
static int choose(int x) { return x ? x : 17; }
static int named(int x) __asm__("_external_name");
static int named(int x) { return x + 2; }
int visible(int x) { return x + 17; }

int calculate(int x, int y, const struct Pair *pairs) {
    return id(x) + sub(x,y) + inc(x) + square(x) + linear(x,y)
        + compare(x,y) + field(pairs+1) + fixed() + total(y,x,x,y);
}
int main(void) {
    struct Pair values[] = {{1,8}, {2,9}};
    volatile int sample = 7;
    for (int i = -6; i <= 6; ++i) {
        int arg = i;
        int result = id(modify(arg++));
        inc(i);
        if (compare(0,i)) result += inc(inc(i));
        int other = choose(narrow(0x10000L+i));
        printf("%d %u %lu %.2f %d %d %d %d %d %d %d %d %d %u\n",
            calculate(i,5,values), rotate(i,3), widen(i), (double)round32(i),
            callback(i), sub(i,6), inc(inc(i)), field(values+1), linear(i,i+3),
            fixed(), total(arg, result, other, truth(i+255)), square(i-1), sub(i,i-4), high(i+8));
        printf("%d %d %d %d %d %d\n", once(i), retained(i), required(i),
               read_volatile(&sample), named(i), visible(i));
    }
    return 0;
}
