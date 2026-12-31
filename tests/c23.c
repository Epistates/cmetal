// Compile this file once as a caller and once as a callee. The signature
// with no named parameters uses the Darwin variadic stack from byte zero.
#include <stddef.h>
#include <stdarg.h>
#include <stdio.h>

#if __STDC_VERSION__ < 202311L || !true || false || 0b1'001 != 9 || u8'x' != 120
#error bad C23 mode
#elifdef WANT_OTHER_MODE
#error elifdef
#elifndef NEVER_DEFINED
#define LIMIT 1'200
#endif

typedef struct { int n; nullptr_t empty; double d; } Result;
typedef Result (*Action)(...);
Result read_args(...);
nullptr_t clear(int *, ...);
int no_args();
static_assert(sizeof(nullptr) == sizeof(char *));
static_assert(alignof(nullptr_t) == alignof(char *));
static_assert(_Generic(true, bool: 1, default: 0));
static_assert(_Generic(nullptr, nullptr_t: 1, void *: 0, default: 0));
static_assert(!_Generic(u8'x', unsigned char: 0, default: 1));
static_assert(_Generic(u8"text", unsigned char *: 1, default: 0));
static_assert(nullptr == 0 && nullptr == nullptr && !nullptr);
static_assert(LIMIT == 1200 && 0x12'3a == 4666 && 07'77 == 511);
static_assert(!__builtin_types_compatible_p(nullptr_t, void *));
static_assert(__builtin_types_compatible_p(typeof_unqual(nullptr), nullptr_t));

#ifdef CALLER
static auto fetch = read_args;
auto const greeting = u8"\u00e9" "abc" u8"\U0001F600";
static_assert(sizeof greeting == sizeof(char *));
#define pass(action,...) action(5 __VA_OPT__(,) __VA_ARGS__)
alignas(16) static thread_local bool seen = false;
static nullptr_t zero[] = {nullptr, 0, (void *)0, (nullptr_t)0};
static int *nothing = nullptr;
static Action callback = nullptr;

int main() {
    if ((size_t)&seen % 16 || seen || nothing || callback) return 1;
    seen = true;
    auto op = fetch;
    callback = op;
    const auto bytes = greeting;
    static thread_local auto calls = 0;
    auto volatile expected = 4;
    if (bytes[0] != 0xc3 || bytes[1] != 0xa9 || bytes[5] != 0xf0 || bytes[9]) return 2;
    for (auto i = 0; i < 4; ++i) {
        auto z = zero[i];
        if (z || z != nullptr || !(!z && !((bool)z))) return 3;
        auto r = pass(callback, 2.1'2'5e+0'1, z, 0x1'0.4'0p+0'0, i);
        typeof(r) other = read_args(5, 21.25, nullptr, 16.25, i);
        if (r.n != i + 5 || r.empty || r.d != 37.5 || other.n != r.n || other.d != r.d) return 4;
        ++calls;
        int n = 10;
        int *p = seen ? &n : r.empty;
        if (p == r.empty || z == p || *p != 10 || p == nullptr) return 5;
        nullptr_t q = clear(p, r, 18, 1024ULL, z);
        if (q || n != 1047 + i || q != z) return 6;
        static_assert(_Generic(true ? nullptr : (int *)0, int *: 1, default: 0));
        static_assert(_Generic(true ? nullptr : nullptr, nullptr_t: 1, default: 0));
        printf("%d %.3f %d\n", r.n, r.d, n);
    }
    return no_args() != LIMIT || calls != expected;
}
#else
Result read_args(...) {
    va_list ap;
    va_start(ap);
    int n = va_arg(ap, int);
    double a = va_arg(ap, double);
    nullptr_t z = va_arg(ap, nullptr_t);
    double b = va_arg(ap, double);
    n += va_arg(ap, int);
    va_end(ap);
    return (Result){n, z, a + b};
}
nullptr_t clear(int *out, ...) {
    va_list ap;
    va_start(ap, out);
    auto r = va_arg(ap, Result);
    auto n = va_arg(ap, int);
    *out = r.n + n + (int)va_arg(ap, unsigned long long);
    typeof(nullptr) z = va_arg(ap, nullptr_t);
    va_end(ap);
    return z;
}
int no_args(void) { return LIMIT; }
#endif
