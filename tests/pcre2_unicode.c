// PCRE2 indexes its captures in code units. The same graphemes therefore
// have different offsets in the three libraries. Build once per width.
#include <pcre2.h>
#include <string.h>

#if PCRE2_CODE_UNIT_WIDTH == 8
#define TEXT(s) u8##s
enum { first = 3, last = 10, length = 12 };
#elif PCRE2_CODE_UNIT_WIDTH == 16
#define TEXT(s) u##s
enum { first = 1, last = 5, length = 7 };
#else
#define TEXT(s) U##s
enum { first = 1, last = 4, length = 6 };
#endif
#define STR(s) ((PCRE2_SPTR)TEXT(s))

int main(void) {
    _Static_assert(sizeof(TEXT("雪🌊e\u030142")) == (length + 1) * sizeof(PCRE2_UCHAR), "subject");
    PCRE2_SPTR pattern = STR("^\\p{L}(?<part>\\X\\X)\\p{N}+$");
    PCRE2_SPTR subject = STR("雪🌊e\u030142");
    PCRE2_SIZE offset;
    int error;
    pcre2_code *code = pcre2_compile(pattern, PCRE2_ZERO_TERMINATED, PCRE2_UTF | PCRE2_UCP,
                                     &error, &offset, NULL);
    if (!code) return 1;
    pcre2_match_data *data = pcre2_match_data_create_from_pattern(code, NULL);
    if (!data || pcre2_match(code, subject, length, 0, 0, data, NULL) != 2) return 2;
    PCRE2_SIZE *where = pcre2_get_ovector_pointer(data);
    if (where[0] || where[1] != length || where[2] != first || where[3] != last) return 3;
    if (pcre2_substring_number_from_name(code, STR("part")) != 1) return 4;
    PCRE2_UCHAR result[32];
    PCRE2_SIZE room = 32;
    int status = pcre2_substitute(code, subject, length, 0, 0, data, NULL,
                                  STR("[$1]"), PCRE2_ZERO_TERMINATED, result, &room);
    pcre2_match_data_free(data);
    pcre2_code_free(code);
    if (status != 1 || room != last - first + 2) return 5;
    return memcmp(result, STR("[🌊e\u0301]"), sizeof(TEXT("[🌊e\u0301]"))) != 0;
}
