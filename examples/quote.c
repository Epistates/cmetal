extern int putchar(int c);

// Print a quoted byte string. Three octal digits keep a following digit
// from becoming part of an escape.
static void quote(const char *s) {
    putchar('"');
    while (*s) {
        int c = (unsigned char)*s++;
        switch (c) {
            case '\n': c = 'n'; break;
            case '\r': c = 'r'; break;
            case '\t': c = 't'; break;
            case '"':
            case '\\': break;
            default:
                if (c < 32 || c > 126) {
                    putchar('\\');
                    putchar('0' + (c >> 6));
                    putchar('0' + ((c >> 3) & 7));
                    c = '0' + (c & 7);
                }
                putchar(c);
                continue;
        }
        putchar('\\');
        putchar(c);
    }
    putchar('"');
    putchar('\n');
}

int main(int argc, char **argv) {
    quote(argc > 1 ? argv[1] : "Hello,\nMetal!");
    return 0;
}
