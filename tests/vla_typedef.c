// The caller and the provider see the same VLA parameter type. Each
// creates its own local typedefs after entering the function.
#include <stddef.h>
#include <stdio.h>

static int calls;
static int dimension(int n) { ++calls; return n; }
long update(int height, int width, long rows[][width], long *last);

#ifdef PROVIDE
long update(int height, int width, long rows[][width], long *last) {
    int n = width;
    calls = 0;
    typedef long Row[dimension(n++)];
    typedef Row Grid[dimension(height)];
    typedef Row *Cursor;
    typedef long (*Pointer)[dimension(width)];
    Cursor cursor = rows;
    Pointer p = cursor;
    Grid *block = (Grid *)rows;
    if (calls != 3 || n != width + 1 || sizeof(Row) != 8 * width ||
        sizeof(Grid) != 8 * width * height || sizeof(*block) != sizeof(Grid)) return -1;
    long sum = 0;
    for (int i = 0; i < height; ++i) {
        for (int j = 0; j < width; ++j) {
            (*cursor)[j] += 3 * i + j;
            sum += (*block)[i][j];
        }
        ++cursor;
    }
    if (cursor - p != height || (char *)cursor - (char *)p != sizeof(Grid)) return -2;
    *last = p[height - 1][width - 1];
    return calls == 3 ? sum : -3;
}
#else
enum { Width = 77 };
static int exercise(int h, int Width) {
    int before = Width;
    calls = 0;
    // A parameter hides the enum. The bound belongs to the declaration
    // even when no object of that type is ever allocated.
    typedef long Row[Width], Grid[h][Width], Extra[dimension(Width + 1)];
    typedef Grid Matrix;
    typedef Matrix *Ref;
    typedef unsigned char Bytes[sizeof(Row)];
    ++Width;
    Matrix a, b;
    Ref ref = &a;
    Row *p = b;
    Row saved;
    Bytes bytes;
    if (sizeof(Row) != 8 * before || sizeof(Matrix) != h * sizeof(Row) ||
        sizeof(Extra) != 8 * Width || sizeof(Row[2]) != 16 * before ||
        sizeof(bytes) != sizeof saved || _Alignof(Row) != _Alignof(long) || calls != 1) return 1;
    if (sizeof((long (*)[Width])0) != sizeof(void *) || sizeof(*p) != 8 * before) return 2;
    long expected = 0;
    for (int i = 0; i < h; ++i)
        for (int j = 0; j < before; ++j) {
            (*ref)[i][j] = 100 * i + j;
            p[i][j] = 103 * i + 2 * j;
            expected += p[i][j];
        }
    long last;
    long sum = update(h, before, a, &last);
    if (sum != expected || last != p[h - 1][before - 1]) return 3;
    for (int i = 0; i < h; ++i)
        for (int j = 0; j < before; ++j) if (a[i][j] != p[i][j]) return 4;

    int n = h;
    typedef int Count[n++];
    Count x, y;
    if (n != h + 1 || sizeof x != 4 * h || sizeof y != sizeof x) return 5;
    for (int i = 0; i < h; ++i) {
        typedef short Row[dimension(i + 1)];
        Row scratch;
        scratch[i] = 7;
        if (sizeof(Row) != 2 * (i + 1) || scratch[i] != 7) return 6;
        if (i & 1) continue;
        x[i] = scratch[i];
    }
    if (calls != 1 + h || sizeof(Row) != sizeof saved || x[0] != 7) return 7;
    printf("%d %d %ld %ld\n", h, before, sum, last);
    return 0;
}

int main(void) {
    for (int h = 1; h <= 9; ++h)
        for (int w = 1; w < 40; w += 2) {
            int status = exercise(h, w);
            if (status) return status;
        }
    return 0;
}
#endif
