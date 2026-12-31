#include <stdlib.h>
#include <string.h>

int puts(const char *);

int main(int argc, char *argv[]) {
    if (argc < 2) return 0;
    int count = argc - 1;
    size_t bytes = count * sizeof *argv;
    char **words = malloc(bytes);
    if (words == NULL) return 1;

    // Sort a copy of the pointers. The strings still belong to argv.
    (void)memcpy(words, argv + 1, bytes);
    for (int i = 1; i < count; ++i) {
        char *word = words[i];
        int j = i;
        while (j && strcmp(words[j - 1], word) > 0) {
            words[j] = words[j - 1];
            --j;
        }
        words[j] = word;
    }
    for (int i = 0; i < count; ++i) puts(words[i]);
    free(words);
    return 0;
}
