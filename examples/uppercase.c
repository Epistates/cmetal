extern int puts(const char *text);

enum { MAX_INPUT = 127 };

static void uppercase(char *s) {
    while (*s) {
        if (*s >= 'a' && *s <= 'z') *s -= 'a' - 'A';
        ++s;
    }
}

int main(int argc, char *argv[]) {
    const char *input = argc > 1 ? argv[1] : "Hello, Metal!";
    char text[MAX_INPUT + 1];
    int n = 0;
    while (input[n]) {
        if (n + 1 >= sizeof text) {
            puts("Please use at most 127 bytes.");
            return 1;
        }
        text[n] = input[n];
        ++n;
    }
    text[n] = 0;
    uppercase(text);
    puts(text);
    return 0;
}
