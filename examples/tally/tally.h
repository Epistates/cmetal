#pragma once

enum Category { LETTERS, DIGITS, OTHER_BYTES, CATEGORIES };

extern int counts[CATEGORIES];
extern const char *labels[CATEGORIES];
int record(char c);
