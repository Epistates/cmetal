// Build with both Apple Clang and CMetal. Keep the signal handler limited
// to its arguments and the one sig_atomic_t result.
#include <dispatch/dispatch.h>
#include <dlfcn.h>
#include <libkern/OSCacheControl.h>
#include <signal.h>
#include <stddef.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ucontext.h>

typedef struct __darwin_mcontext64 Machine;
_Static_assert(sizeof(siginfo_t) == 104 && sizeof(stack_t) == 24, "signal types");
_Static_assert(offsetof(siginfo_t, si_value) == 32 && offsetof(siginfo_t, si_band) == 40, "siginfo");
_Static_assert(sizeof(struct sigaction) == 16 && offsetof(struct sigaction, sa_mask) == 8, "action");
_Static_assert(sizeof(Dl_info) == 32 && sizeof(ucontext_t) == 56, "Darwin types");
_Static_assert(offsetof(ucontext_t, uc_mcontext) == 48, "machine context pointer");
_Static_assert(sizeof(Machine) == 816 && _Alignof(Machine) == 16, "machine context");
_Static_assert(offsetof(Machine, __ss.__pc) == 272 && offsetof(Machine, __ns) == 288, "arm64");
_Static_assert(offsetof(Machine, __ns.__fpsr) == 800, "SIMD registers");

static volatile sig_atomic_t handled;

static void observe(int number, siginfo_t *info, void *opaque) {
    ucontext_t *context = opaque;
    if (info && info->si_signo == number && context && context->uc_mcontext &&
        context->uc_mcontext->__ss.__pc && context->uc_mcontext->__ss.__sp)
        handled = number;
}

int main(void) {
    char *path = realpath(".", NULL);
    if (!path || path[0] != '/') return 1;
    free(path);

    void *image = dlopen(NULL, RTLD_LAZY);
    if (!image) return 2;
    void *entry = dlsym(image, "strlen");
    typedef size_t (*Measure)(const char *);
    Measure measure = (Measure)entry;
    Dl_info origin;
    if (!measure || measure("Darwin") != 6 || !dladdr(entry, &origin) || !origin.dli_fname) return 3;
    if (dlclose(image)) return 4;

    dispatch_semaphore_t sem = dispatch_semaphore_create(1);
    if (!sem || dispatch_semaphore_wait(sem, DISPATCH_TIME_NOW)) return 5;
    if (!dispatch_semaphore_wait(sem, DISPATCH_TIME_NOW)) return 6;
    if (dispatch_semaphore_signal(sem)) return 7;
    dispatch_release(sem);

    struct sigaction action = {0}, previous;
    action.sa_flags = SA_SIGINFO | SA_RESTART;
    action.sa_sigaction = observe;
    sigemptyset(&action.sa_mask);
    if (sigaction(SIGUSR1, &action, &previous)) return 8;
    if (raise(SIGUSR1) || handled != SIGUSR1) return 9;
    if (sigaction(SIGUSR1, &previous, NULL)) return 10;
    return 0;
}
