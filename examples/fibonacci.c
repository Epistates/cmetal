extern int putchar(int c);

static int fib(int n) {
    if (n <= 1) return n;
    return fib(n - 1) + fib(n - 2);
}

static int print_number(int n) {
    if (n >= 10) print_number(n / 10);
    return putchar('0' + n % 10);
}

int main(void) {
    for (int i = 0; i < 12; ++i) {
        if (i) putchar(' ');
        print_number(fib(i));
    }
    putchar('\n');
    return 0;
}
