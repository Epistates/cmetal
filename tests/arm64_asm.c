// Original arm64 counterpart to the categories exercised by gpucc's
// x86-64 asm_torture.c. Build this same input with Apple Clang as an oracle.
#include <stdio.h>

static int stored;
static int calls;
static int triple(int x) {
    ++calls;
    return x * 3;
}

static int operands(void) {
    int x = 2, y, z;
    asm volatile("nop %% yield");
    asm volatile("" ::: "memory");
    __asm__ __volatile__("add %w0, %w0, %w1" : "+r"(x) : "r"(triple(4)));
    asm("sub %w0, %w0, #%c2" : "=r"(y) : "0"(x), "I"(sizeof(long) + 1));
    __asm("add %w[dst],%w[dst],%w[delta]"
          : [dst] "=r"(z) : "[dst]"(y), [delta] "r"(x));
    if (x != 14 || y != 5 || z != 19 || calls != 1) return 1;

    unsigned long lo, hi, a = 0xfffffffffffffffful;
    asm("mul %x0, %x2, %x3\n\t"
        "umulh %x1, %x2, %x3" : "=&r"(lo), "=r"(hi) : "r"(a), "r"(3ul));
    if (hi != 2 || lo != a - 2) return 2;
    asm("ror %0, %0, %1\n\t"
        "eor %0, %0, #0xff00ff00ff00ff00" : "+r"(lo) : "i"(8));
    if (lo != 0x02ff00ff00ff00fful) return 3;
    asm("add %w0,%w0,#1 ; trailing Darwin comment" : "+r"(x));
    asm("add %w0,%w0,#2 %%%% sub %w0,%w0,#4" : "+r"(y));
    if (x != 15 || y != 3) return 4;
    return 0;
}

static int flags(void) {
    unsigned x = 0xffffffffu, y = 1;
    int carry, below;
    asm("adds %w0, %w0, %w2" : "+r"(x), "=@cccs"(carry) : "r"(y));
    if (x || carry != 1) return 5;
    asm("cmp %w1, %w2" : "=@cclo"(below) : "r"(x), "r"(y));
    if (!below) return 6;
    int bigger, equal;
    asm("cmp %w2,%w3\n\tcsel %w0,%w2,%w3,gt\n\tcset %w1,eq"
        : "=&r"(bigger), "=r"(equal) : "r"(12), "r"(-3) : "cc");
    if (bigger != 12 || equal) return 7;
    return 0;
}

static int memory(void) {
    int array[3] = { 5, 9, 7 };
    int i = 0;
    asm("add %w0, %w0, #4" : "+r"(array[i++]));
    asm("ldr w9, %1\n\t"
        "add w9, w9, #2\n\t"
        "str w9, %0" : "=m"(stored) : "m"(array[0]) : "w9", "memory");
    if (i != 1 || array[0] != 9 || stored != 11) return 8;

    asm("ldr w8, [%x1, #8]\n\t"
        "add w8, w8, #3\n\t"
        "str w8, %0" : "=Q"(array[1]) : "r"(array) : "x8", "memory");
    if (array[1] != 10) return 9;
    unsigned char byte;
    signed short small;
    asm("mov %w0,#513\n\tmov %w1,#-3" : "=r"(byte), "=r"(small));
    if (byte != 1 || small != -3) return 10;
    int *p;
    asm("add %x0, %x1, %2" : "=r"(p) : "r"(array), "n"(2 * sizeof(int)));
    if (p != &array[2] || *p != 7) return 11;
    return 0;
}

static int exclusive(void) {
    unsigned value = 11, old, sum, failed;
    asm volatile("1: ldaxr %w0, %3\n\t"
                 "add %w1, %w0, %w4\n\t"
                 "stlxr %w2, %w1, %3\n\t"
                 "cbnz %w2, 1b"
                 : "=&r"(old), "=&r"(sum), "=&r"(failed), "+Q"(value)
                 : "r"(5u) : "memory");
    if (old != 11 || sum != 16 || value != 16 || failed) return 12;
    asm volatile("stlr %w1, %0" : "=Q"(value) : "r"(21u) : "memory");
    asm volatile("ldar %w0, %1" : "=r"(sum) : "Q"(value) : "memory");
    if (sum != 21) return 13;

    // Failed compare-and-swap clears the reservation and skips the store.
    asm volatile("1: ldxr %w0, %2\n\t"
                 "cmp %w0, %w3\n\t"
                 "b.ne 2f\n\t"
                 "stxr %w1, %w4, %2\n\t"
                 "cbnz %w1, 1b\n\t"
                 "b 3f\n"
                 "2: clrex\n\tmov %w1, #1\n"
                 "3: dmb ish"
                 : "=&r"(old), "=&r"(failed), "+Q"(value)
                 : "r"(33u), "r"(55u) : "memory", "cc");
    if (old != 21 || value != 21 || failed != 1) return 14;
    return 0;
}

static int registers(int n) {
    int data[n];
    data[0] = 2;
    data[n - 1] = n;
    asm volatile("mov x19,#9\n\tmov x20,#5\n\tmov x28,#2\n\t"
                 "mov x8,#7\n\tmov x14,#3\n\tmov x0,#4\n\t"
                 "madd %w0,%w0,w8,w19\n\tadd %w0,%w0,w0"
                 : "+r"(data[0]) : : "x0","x8","x14","x19","x20","x28");
    if (data[0] != 27 || data[n - 1] != n) return 15;
    // Four indirect outputs occupy eight virtual slots. Keep the addresses
    // across calls in later operands and across a clobber of a live slot.
    int a[4] = { 0, 0, 0, 0 };
    asm("mov x10,#7\n\t"
        "add %w0,%w4,w10\n\t"
        "add %w1,%w5,#2\n\t"
        "add %w2,%w6,#3\n\t"
        "add %w3,%w7,#4"
        : "=&r"(a[0]),"=&r"(a[1]),"=&r"(a[2]),"=&r"(a[3])
        : "r"(triple(1)),"r"(triple(2)),"r"(triple(3)),"r"(triple(4)) : "x10");
    if (a[0] != 10 || a[1] != 8 || a[2] != 12 || a[3] != 16 || calls != 5) return 16;
    return 0;
}

static int classify(int x) {
    int k = x;
    {
        int v[x + 8];
        v[0] = x + 1;
        asm goto("mov x19, #5\n\t"
                 "adds %w0, %w0, #2\n\t"
                 "b.eq %l[zero]\n\t"
                 "tbnz %w0,#0,%l3" : "+r"(k) : : "x19", "cc" : zero, odd);
        return v[0] + k;
    }
zero:
    return -9 + k;
odd:
    return 2 * k;
}
static int control(void) {
    int count = 6, accum = 0;
again:
    accum += classify(count - 3);
    asm goto("subs %w0,%w0,#1\n\tb.ne %l2" : "+r"(count) : : "cc" : again);
    if (count || accum != 19 || classify(-2) != -9 || classify(-1) != 2) return 17;
    return 0;
}

int main(void) {
    int code = operands();
    if (!code) code = flags();
    if (!code) code = memory();
    if (!code) code = exclusive();
    if (!code) code = registers(8);
    if (!code) code = control();
    if (!code) puts("ARM64 INLINE ASSEMBLY: ALL PASSED");
    return code;
}
