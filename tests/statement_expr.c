// Bodies must suspend a full expression and resume it at the right
// instruction, with the same live values, local scope and aggregate cursor.
#include <complex.h>
#include <stdio.h>

#define MAX_ONCE(a, b) __extension__ ({ \
    __auto_type first = (a);            \
    __auto_type second = (b);          \
    first > second ? first : second;   \
})
#define LIKELY(x) __builtin_expect(!!(x), 1)

typedef int Four __attribute__((vector_size(16)));
typedef struct { long lo, mid, hi; } Triple;
extern int unavailable(const char *);

static Triple triple(long x) { return (Triple){ x, 2*x, 3*x }; }
static long combine(Triple a, Triple b, Triple c) {
    return a.lo + 2*b.mid + 3*c.hi;
}

static long ten(long a, long b, long c, long d, long e,
                long f, long g, long h, long i, long j) {
    return a + b + c + d + e + f + g + h + i + j;
}

static long calls(int n) {
    // The prefix spills past x8 through x14. The last argument
    // contains another call with live scalar and record values.
    return ten(1,2,3,4,5,6,7,8,9, ({
        Triple r = triple(n);
        long a = combine(r, ({ Triple b = triple(n+1); b; }),
                            ({ Triple c = triple(n+2); c; }));
        long b = ten(1,2,3,4,5,6,7,8,9, ({ int j = n+1; j; }));
        a + b;
    }));
}

static int pairs(int n) {
    Four v = {n, n+1, n+2, n+3};
    Four u = v + ({ Four t = {4, 5, 6, 7}; t + ({ Four w = v; w; }); });
    double _Complex a = n + 2*I;
    double _Complex z = a * ({ double _Complex b = 3 + 4*I; b; });
    return u[1] + u[3] + (int)(__real__ z + __imag__ z);
}

static int selection(int n) {
    // Force tentative sizeof evaluation by making a variable array live.
    int v[n];
    int hits = 0;
    int size = sizeof(({ unavailable("discard"); ++hits; long t = n; t; }));
    int a = _Generic(({ ++hits; int t = n; t; }),
        long: ({ unavailable("unused"); 11; }),
        int:  ({ int j = n+3; j; }),
        default: ({ ++hits; 15; }));
    int b = __builtin_choose_expr(1, ({ int t = 4; t; }), ({ ++hits; n; }));
    if (0 && ({ ++hits; 1; })) return -1;
    if (1 || ({ ++hits; 0; })) size += sizeof(v);
    _Static_assert(_Generic(({(long)5;}), long:1, default:0), "long");
    struct {
        int field : _Generic(({ 0; }), int:4, default:1);
        int row : _Generic(0 ? (int (*)[2+2])0 : (int (*)[])0,
                           int (*)[4]:4, int (*)[5]:0);
    } fields = {3, 6};
    return size + a + b + fields.field + fields.row + hits*1000;
}

static int initialization(int n) {
    int a[][2] = {
        [2] = { 7, ({ int s[4] = {[3]=n, [1]=({ int t=2; t; })};
                      s[0]+s[1]+s[2]+s[3]; }) },
        [0] = { ({ int t = n+1; t; }), 9 }
    };
    Triple t = ({ Triple q = {n, 3*n, 4*n}; q; });
    int k = n;
    int m = MAX_ONCE(k++, MAX_ONCE(k++, k++));
    __auto_type sh = ({ int n = 4; typeof(n) y = n+1; y; });
    int via = ({ int *p = &a[0][0]; p; })[1];
    return a[0][0]+a[1][0]+a[2][1]+via+t.mid+m+k+sh;
}

static int exits(int n) {
    int v = 1;
    for (int i=({0;}); i<({10;}); i+=({1;})) {
        v += ({
            int a[n+1];
            a[n] = i;
            if (i == 2) continue;
            if (i == 8) break;
            int r = 0;
            switch (i % 3) {
            case 0: r = 1; break;
            case 1: r = 2; break;
            default: r = 3; break;
            }
            a[n]+r;
        });
    }
    int r = 7 + ({
        if (n % 5 == 0) return v;
        if (n % 3 == 0) goto done;
        int t = 2;
        if (LIKELY(n % 2)) goto odd;
        t += 3;
    odd:
        t+n;
    });
    v += r;
done:
    return v;
}

int main(void) {
    for (int n=1; n<=257; n++)
        printf("%d %ld %d %d %d %d\n", n, calls(n), pairs(n), selection(n),
               initialization(n), exits(n));
    return 0;
}
