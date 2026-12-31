int tick(int);
int external8(int, int, int, int, int, int, int, int);
int unused(int);

static int twice(int x) { return x * 2; }
int entry8(int a, int b, int c, int d, int e, int f, int g, int h) {
    return a - 2*b + 3*c - 4*d + 5*e - 6*f + 7*g - 8*h;
}

int nested(int x, int y) {
    return external8(twice(x), y, twice(x + 1), x, y, twice(twice(y)), x, twice(x - y))
           - twice(y - x) * 3;
}

int conditions(int x, int y) {
    int val = 0;
    if (x) if (y < x) val = 1; else val = 2;
    else val = 3;
    if (x && (y || tick(4))) val += 10;
    if (x || (y && tick(5))) val += 100;
    return val + (x && y) + (x || y);
}

int loops(int x, int y) {
    int sum = 0;
    int i = 9;
    for (int i = 0; i < 10; ++i) {
        int j = 0;
        if (i == 4) continue;
        while (j < 10) {
            j++;
            if (j == 2) continue;
            if (j > 6) break;
            if (j == 5 && i == 3) break;
            sum += i * j + x;
        }
        if (i > 7) break;
    }
    for (;;) {
        if (i == 0) break;
        i--;
        sum -= y;
    }
    return sum;
}

int assignments(int x, int y) {
    int a = x;
    a *= 5;
    a -= y;
    a /= 3;
    a %= 7;
    a &= 255;
    a |= 1024;
    a ^= 0x1234;
    { int x = 013; a += x; }
    --a;
    return a + x;
}

int spill(int x, int y) {
    int a = x + 1;
    int b = x + 2;
    int c = x + 3;
    int d = x + 4;
    int e = x + 5;
    int f = x + 6;
    int g = x + 7;
    int h = x + 8;
    int i = x + 9;
    return y + (a - (b + (c - (d + (e - (f + (g - (h + i))))))));
}

int priority(int x, int y) {
    return (x + y * 3 - 1) / 2 + ((x & 31) << 2) + (x >= y && y != 0 || x < 0)
           + !x + ~y + -(-x) + (x >> 2) + (x < y == x != y);
}
