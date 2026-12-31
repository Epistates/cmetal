// Exercise C11 code-unit types, quoting, initialization and address formation.
#include <stddef.h>
#if __has_include(<uchar.h>)
#include <uchar.h>
#else
// Apple's Clang supplies the types even on SDKs without uchar.h.
typedef __CHAR16_TYPE__ char16_t;
typedef __CHAR32_TYPE__ char32_t;
#endif
#include <wchar.h>

#if __STDC_VERSION__ < 201112L || __STDC_UTF_16__ != 1 || __STDC_UTF_32__ != 1
#error missing Unicode support
#endif
#if u'雪' != 0x96EA || U'\U0001f30a' != 127754 || u'\xffff' != 65535 || U'\xffffffff' != 4294967295u
#error incorrect preprocessor values
#endif
_Static_assert(sizeof(char16_t) == 2 && sizeof(char32_t) == 4, "types");
_Static_assert(sizeof(mbstate_t) == 128 && _Alignof(mbstate_t) == 8, "state");
_Static_assert(_Generic(u'雪', unsigned short: 1, default: 0), "UTF-16 constant");
_Static_assert(_Generic(U'🌊', unsigned int: 1, default: 0), "UTF-32 constant");
_Static_assert(_Generic(u8"A", char *: 1, default: 0), "UTF-8 text");
_Static_assert(_Generic("🌊" u"", char16_t *: 1, default: 0), "UTF-16 text");
_Static_assert(_Generic(U"" "🌊", char32_t *: 1, default: 0), "UTF-32 text");

#define JOIN(P,T) P##T
#define STRINGIFY(t) #t
#define HALF JOIN(u,"雪")
#define u 9
#define u8 7
#define U 11

enum { length = sizeof("a" u"🌊" "b") / sizeof(u'x') };
static const char raw[] = u8"🌊" "\0" u8"\u96ea";
static const char16_t stream[] = { "a" u"🌊" HALF "\0!" };
static const char32_t *flow = "a" U"🌊" U"\xFFFFFFFF" + 1;
static const char16_t *tail = u"\U0001F30A" + 1;
struct Frame { char16_t a[3]; char32_t b[2]; char c[4]; };
static struct Frame frame = {u"🌊", U"🌊", u8"🌊"};

int main(void) {
    if (length != 5 || sizeof raw != 9 || sizeof stream != 14) return 1;
    if ((unsigned char)raw[0] != 0xf0 || raw[4] || (unsigned char)raw[5] != 0xe9) return 2;
    if (stream[0] != 'a' || stream[1] != 0xd83c || stream[2] != 0xdf0a ||
        stream[3] != 0x96ea || stream[4] || stream[5] != '!' || stream[6]) return 3;
    if (flow[0] != U'🌊' || flow[1] != 0xffffffffu || flow[2] || *tail != 0xdf0a) return 4;
    if (frame.a[1] != tail[0] || frame.a[2] || frame.b[0] != U'🌊' ||
        frame.b[1] || (unsigned char)frame.c[3] != 0x8a) return 5;
    char16_t buf[2] = { "🌊" u"" };
    char32_t cp[] = U"\x80000000" "!" U"雪";
    if (buf[0] != u'\xd83c' || buf[1] != u'\xdf0a' || sizeof buf != 4) return 6;
    if (cp[0] != 0x80000000u || cp[1] != 33 || cp[2] != u'雪' || cp[3]) return 7;
    if (u + u8 + U != 27 || sizeof JOIN(u8,"🌊") != 5 || sizeof JOIN(U,"🌊") != 8) return 8;
    if (sizeof STRINGIFY(u8"X") != 6 || sizeof(u"\xffff" "\x100") != 6) return 9;
    if ((unsigned long)flow % 4 || (unsigned long)tail % 2) return 10;
    return 0;
}
