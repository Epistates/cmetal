// Compile the two halves separately with MetalC and with Apple Clang.
// No dimensions are passed implicitly in the Darwin calling convention.
#include <stddef.h>
#include <stdio.h>

typedef struct { long index, pad[3]; } Index;

static int calls;
static int dimension(int n) { ++calls; return n; }

long plane(int, int, int, long [*][*][*]);
long change(int n, long (*p)[n], long (**saved)[n], Index index);
long stack_rows(long,long,long,long,long,long,long,long,int n,int m,int a[][m]);
int inspect(Index index);

#ifdef PROVIDE

long plane(int n, int m, int k, long data[static n][dimension(m)][dimension(k)]) {
    int old = calls;
    int last = k - 1;
    long (*row)[k] = data[n - 1];
    long *cell = row[m - 1] + last;
    ++*cell;
    long (*cursor)[m][k] = data;
    ++cursor;
    int pos = (int)(cursor - data);
    cursor--;
    ++m;
    ++k;
    // The values of m and k no longer describe this array.
    if (old != 2 || pos != 1 || cursor != data) return -1;
    calls = 0;
    return (long)sizeof *cursor + (long)sizeof cursor[0][0] + *cell;
}

int inspect(Index index) {
    ++calls;
    return (int)index.index;
}

long change(int n, long (*p)[n], long (**saved)[n], Index index) {
    long (*before)[n] = *saved;
    ++*saved;
    long first = p[-1][n - 1], second = 1[p][0];
    p += 2;
    p -= 1;
    long (*q)[n] = p;
    int step = 0;
    size_t full = sizeof q[step++];
    size_t scalar = sizeof q[step++][0];
    size_t selected = sizeof before[inspect(index)];
    size_t fixed = sizeof before[inspect(index)][0];
    size_t post = sizeof *q++;
    if (calls != 1 || step != 1 || q - before != 3) return -2;
    calls = 0;
    if (scalar != sizeof(long) || fixed != scalar || full != selected || post != full) return -3;
    return first + second + (long)full + (*saved - before);
}

long stack_rows(long a,long b,long c,long d,long e,long f,long g,long h,
                int n, int m, int data[][m]) {
    return data[n - 1][m - 1] + (long)sizeof data[0] + a+b+c+d+e+f+g+h;
}

#else

// The parameter and local name both hide the file-scope constant.
enum { width = 17 };
static size_t stride(int width, int (*row)[width]) {
    return sizeof *row;
}
static int width_of(Index index) {
    ++calls;
    return (int)index.index;
}

// No prior VLA is live here. The type name alone must make the
// compiler retain calls and their arguments under sizeof.
static long cast_size(int n, void *base) {
    Index index = {n, {1, 2, 3}};
    return (long)sizeof *((int (*)[width_of(index)])base);
}

static int casts(int width) {
    int storage[3][width];
    storage[2][width - 1] = 19;
    void *base = storage;
    int last = ((const int (*)[width])base)[2][width - 1];
    if (last != 19 || cast_size(width, base) != 4 * width || calls != 1) return 1;
    calls = 0;
    int n = width;
    size_t size = sizeof *((int (*)[n++])base);
    if (size != sizeof storage[0] || n != width + 1) return 2;
    int nested = ((int (*)[sizeof *(int (*)[dimension(width)])base / sizeof(int)])base)[2][width - 1];
    if (nested != 19 || calls != 1) return 3;
    calls = 0;
    // The cast is the eleventh argument. Computing its bound has to
    // preserve earlier arguments and read a spilled value.
    long value = stack_rows(1,2,3,4,5,6,7,8,3,width,(int (*)[dimension(width)])base);
    if (value != 55 + 4 * width || calls != 1) return 4;
    calls = 0;
    if ((int (*)[width])base + 2 != storage + 2) return 5;
    return 0;
}

static int type_names(int k) {
    int width = k;
    int a[width];
    int (*row)[width] = &a;
    int n = width;
    size_t bytes = sizeof(long[2][n++][3]);
    if (bytes != 6 * width * sizeof(long) || n != width + 1) return 1;
    size_t nested = sizeof(unsigned char[sizeof(long[width])][2]);
    if (nested != 2 * width * sizeof(long)) return 2;
    if (stride(width, row) != sizeof a || sizeof *row != sizeof a) return 3;
    // This size is observable without allocating any stack storage.
    size_t wide = 1UL << 32;
    if (sizeof(char[wide][width]) != wide * width) return 4;
    if (sizeof(sizeof(int[n++])) != sizeof(size_t) || n != width + 1) return 5;
    return 0;
}

static long local(int n, int m) {
    int a[dimension(n)][dimension(m)];
    int b[2][3][m];
    int c[sizeof a[0] / sizeof a[0][0]];
    if (calls != 2) return -4;
    calls = 0;
    a[n - 1][m - 1] = 41;
    b[1][2][m - 1] = 1;
    int (*p)[m] = a;
    for (int j = 0; j < n; ++j) {
        short block[2][m + j];
        block[0][0] = 2;
        if (j & 1) continue;
        p[0][0] = block[0][0];
        if (j == 2) goto done;
    }
    return -5;
done:
    if (sizeof *(&a) != sizeof a || sizeof c != sizeof *p || sizeof b != 6 * sizeof c)
        return -6;
    return stack_rows(1,2,3,4,5,6,7,8,n,m,a) + b[1][2][m - 1] + p[0][0];
}

static int exercise(int n, int m, int k) {
    long cells[n][m][k];
    long (*p)[k] = cells[0];
    long (**ref)[k] = &p;
    cells[n - 1][m - 1][k - 1] = 40;
    cells[0][0][k - 1] = 17;
    cells[0][2][0] = 21;
    long sum = plane(n, m, k, cells);
    if (sum != (long)((m + 1) * k * sizeof(long)) + 41) return 1;
    if (cells[n - 1][m - 1][k - 1] != 41) return 2;
    Index record = {1, {7, 8, 9}};
    long v = change(k, p + 1, ref, record);
    if (v != 39 + 8*k || p != cells[0] + 1) return 3;
    long l = local(n, k);
    if (l != 80 + 4*k) return 4;
    if (type_names(k)) return 5;
    if (casts(k)) return 6;
    printf("%d %d %d %ld %ld %ld\n", n, m, k, sum, v, l);
    return 0;
}

int main(void) {
    for (int n = 3; n < 9; ++n)
        for (int k = 1; k < 22; ++k) {
            int status = exercise(n, 4 + k % 7, k);
            if (status) return status;
        }
    return 0;
}
#endif
