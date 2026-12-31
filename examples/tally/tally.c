#include "tally.h"

int counts[CATEGORIES];
const char *labels[CATEGORIES] = {"letters", "digits", "other bytes"};

int record(char c) {
    static int total;
    enum Category category = OTHER_BYTES;
    if ((c >= 'A' && c <= 'Z') || (c >= 'a' && c <= 'z')) category = LETTERS;
    else if (c >= '0' && c <= '9') category = DIGITS;
    ++counts[category];
    return ++total;
}
