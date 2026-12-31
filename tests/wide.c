// Compile the same source with Apple Clang and MetalC for Darwin arm64.
#include <stddef.h>
#include <wchar.h>
#include <wctype.h>
#include <stdlib.h>
#include <stdint.h>
#include <inttypes.h>
#include <string.h>
#include <limits.h>

#if __SIZEOF_WCHAR_T__ != 4 || __SIZEOF_WINT_T__ != 4 || __WCHAR_MAX__ != 2147483647
#error unexpected Darwin wide types
#endif
#if !defined(_WCHAR_T) || !defined(_WINT_T) || !defined(_MBSTATE_T) || !defined(_WCTYPE_T) || !defined(_WCTRANS_T)
#error missing Darwin typedef guards
#endif
#if L'\U0001F600' != 128512 || L'\xFFFFFFFF' != -1 || L'é' != L'\u00e9'
#error a wide character changed during conditional expansion
#endif
#define JOIN(X) L##X
#define WIDE(X) JOIN(X)
#define WORD "sky"
#define L 19

_Static_assert(sizeof(wchar_t) == 4 && sizeof(wint_t) == 4, "signed wide units");
_Static_assert(sizeof(mbstate_t) == 128 && _Alignof(mbstate_t) == 8, "conversion state ABI");
_Static_assert(sizeof(wctype_t) == 4 && sizeof(wctrans_t) == 4, "classification ABI");
_Static_assert(sizeof("ab" L"😀") == 16, "adjacent literals");
_Static_assert(_Generic(L"x", wchar_t *: 1, default: 0), "wide pointer");
_Static_assert(L'\x80000000' < 0, "wide sign");
enum { count = sizeof L"雪😀" / sizeof(wchar_t) };
enum { elements = sizeof(L"hi") / sizeof(*L"hi"), byte_count = sizeof "ab" / sizeof "ab"[0] };
_Static_assert(elements == 3 && byte_count == 3 && sizeof(L"λ"[0]) == 4, "literal element size");
static char bound[sizeof(L"雪😀") / sizeof *L"雪😀"];
static const wchar_t message[] = "élève " L"😀" "射" L"\u00e9" "\U0001f680" L"\xFFFFFFFF";
static const wchar_t *tail = L"abc" + 1;
static const wchar_t *last = &L"abcd"[3];
static const wchar_t braced[] = { L"wide" };
static const wchar_t two[2] = L"猫狗";
struct Text { char prefix; wchar_t chars[6]; const wchar_t *name; };
static struct Text value = { 'x', L"abc", L"key", .chars[0] = L'雪', .chars[1] = L'€' };
static const void *addresses[] = { "ab", L"one", "x", L"two", "", L"three", L"" };
static const wchar_t nested[][5] = { L"λ", {L"漢字"}, "abcd" L"" };

static int format(wchar_t *dst, size_t capacity, const wchar_t *fmt, ...) {
    va_list args;
    va_start(args, fmt);
    int result = vswprintf(dst, capacity, fmt, args);
    va_end(args);
    return result;
}

static int literals(void) {
    wchar_t copy[] = {L"猫" "\x100" L"\777" L"\0x"};
    wchar_t exact[2] = L"ab";
    wchar_t rows[2][4] = { L"x", L"yz" };
    static wchar_t block[] = L"local";
    __WCHAR_TYPE__ c = L'\U0001F680';
    __WINT_TYPE__ w = L'\xFFFFFFFF';
    if (L != 19 || count != 3 || w != WEOF || c != 0x1f680) return 1;
    if (sizeof bound != 3) return 28;
    if (sizeof message != 48 || message[10] != -1 || message[11] != 0) return 2;
    if (sizeof braced != 20 || two[1] != L'狗' || wcscmp(tail, L"bc") || *last != L'd') return 3;
    if (sizeof copy != 24 || copy[1] != 256 || copy[2] != 511 || copy[3] || copy[4] != L'x') return 4;
    if (exact[1] != L'b' || rows[1][2] || rows[1][1] != L'z' || block[3] != L'a') return 5;
    if (value.prefix != 'x' || wcscmp(value.chars, L"雪€c") || wcscmp(value.name, L"key")) return 6;
    if (wcscmp(nested[2], L"abcd") || wcscmp(nested[1], L"漢字")) return 7;
    if (WIDE(WORD)[1] != L'k' || JOIN('A') != 65 || L"z"[0] != 122) return 8;
    if (sizeof(L"x" "yz") != 16 || sizeof(*L"a") != 4 || sizeof(L"😀"[1]) != 4) return 9;
    for (int i = 1; i <= 5; i += 2)
        if (((uintptr_t)addresses[i] & 3) || !wcslen(addresses[i])) return 10;
    if (((uintptr_t)addresses[6] & 3) || wcslen(addresses[6])) return 11;
    for (size_t j = 0; j < sizeof(message) / 4; ++j) printf("%x ", (unsigned)message[j]);
    return 0;
}

static int library(void) {
    wchar_t s[64], *end, *save, *part;
    wchar_t text[] = L"apple:pear";
    if (wcstol(L"-73end", &end, 10) != -73 || *end != L'e') return 12;
    if (wcstoimax(L"-5000000000", NULL, 10) != -5000000000LL) return 13;
    if (wcstoumax(L"ff", NULL, 16) != 255 || wcstod(L"1.25", NULL) != 1.25) return 14;
    if (format(s, 64, L"%ls:%d", L"item", 42) != 7 || wcscmp(s, L"item:42")) return 15;
    if (swprintf(s, 64, L"%lc %d", L'Z', 9) != 3 || wcscmp(s, L"Z 9")) return 16;
    int n = 0;
    if (swscanf(s, L"Z %d", &n) != 1 || n != 9) return 17;
    if (wcslen(s) != 3 || wcsnlen(s, 2) != 2 || !wcsstr(s, L" 9")) return 18;
    if (!iswalpha(L'a') || !iswdigit(L'5') || towupper(L'z') != L'Z') return 19;
    if (!iswctype(L'X', wctype("upper")) || towctrans(L'X', wctrans("tolower")) != L'x') return 20;
    wmemset(s, L'中', 4);
    if (!wmemchr(s, L'中', 4) || wmemcmp(s, L"中中中中", 4)) return 21;
    part = wcstok(text, L":", &save);
    if (!part || wcscmp(part, L"apple") || wcscmp(wcstok(NULL, L":", &save), L"pear")) return 22;
    wchar_t *owned = wcsdup(L"copy");
    if (!owned || wcscmp(owned, L"copy")) return 23;
    free(owned);
    mbstate_t state = {0};
    char bytes[MB_LEN_MAX];
    wchar_t wc;
    if (MB_CUR_MAX < 1 || !mbsinit(&state)) return 24;
    if (mbrtowc(&wc, "B", 1, &state) != 1 || wc != L'B') return 25;
    if (wcrtomb(bytes, wc, &state) != 1 || bytes[0] != 'B') return 26;
    if (mbstowcs(s, "test", 5) != 4 || wcstombs(bytes, s, 5) != 4 || strcmp(bytes, "test")) return 27;
    return 0;
}

int main(void) {
    int result = literals();
    return result ? result : library();
}
