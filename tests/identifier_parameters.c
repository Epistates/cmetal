// Keep callers and definitions in separate translation units. Clang
// sees the same C99 conventions from either side of the interface.
#include <stdio.h>

typedef struct { double x, y, z; } Triple;
typedef struct { long a, b, c, d; } Result;
typedef int (*Step)(int);

#ifdef PROVIDE

static int add3(n) register short n; { return 3+n; }
static int dec(n) int n; { return n-1; }

Step choose(flag)
    int flag;
{
    return flag ? add3 : dec;
}

static int count;
int visits(void) { return count; }

// Declaration order differs from call order. Several arguments of each
// class overflow the two independent register banks. The local float
// values must round on entry, before any operation or address use.
Result collect(n, a, b, c, d, e, f, g, h, i, j, k, t, l, m, o, p, q, s, x, y, z, fn, ptr)
    register int n;
    float a, c, f, i, k, l, o;
    Triple t;
    double p, q, s;
    signed char b;
    unsigned short d, e;
    const int g;
    volatile short h;
    _Bool j;
    int m;
    unsigned char x, *ptr;
    int y, z;
    int fn(int);
{
    float *pa = &a;
    unsigned short *pe = &e;
    Result r;
    ++count;
    r.a = (long)((double)*pa*8 + c*4 + f*2 + i + k*8 + l + o*4);
    r.b = b + 2*d + 3*(*pe) + 4*g + 5*h + 6*j + m;
    r.c = (long)(t.x + 2*t.y + 3*t.z + 4*p + 5*q + 6*s);
    r.d = fn(n) + x + y + z + *ptr + 100*(int)sizeof a + (int)sizeof j;
    return r;
}

int matrix(rows, cols, input, pick)
    int cols, rows;
    const int input[rows][cols];
    int (*pick)(int);
{
    return (int)sizeof *input + pick(input[rows-1][cols-1]);
}

int *address(base, n)
    int *base, n;
{
    return base+n;
}

#else

extern Step choose();
extern Result collect();
extern int visits(void);
extern int matrix(int, int, const int (*)[3], Step);
extern int *address(int *, int);

int main(void) {
    const int a[2][3] = {{2,3,5}, {7,11,13}};
    int b[3] = {23,29,31};
    unsigned char value = 41;
    Triple t = {2,4,8};
    Result (*fp)() = collect;
    for (int n = 0; n < 80; ++n) {
        Step f = choose(n & 1);
        int delta = n & 1 ? 3 : -1;
        if (matrix(2,3,a,f)!=25+delta || *address(b,n%3)!=b[n%3]) return 1;
        Result r = (n & 2 ? fp : collect)(n,16777216.875,-93,1.25f,65537,65538,
                3.5,8,-19,7.0,n&1,0.25,t,4.25,-10,0.5,3.25,1.0,0.5,265,2,3,f,&value);
        if (visits()!=n+1) return 2;
        printf("%d %ld %ld %ld %ld\n",n,r.a,r.b,r.c,r.d);
    }
    return 0;
}

#endif
