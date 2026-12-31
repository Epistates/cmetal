#pragma once

// Darwin arm64 declarations for the built-in POSIX headers. These are
// ordinary input to the same parser as the rest of the translation unit.
namespace mc {
inline constexpr char platformHeader[] = R"c(#pragma once
#define TARGET_OS_OSX 1
#define TARGET_OS_MAC 1
#define TARGET_OS_IPHONE 0
#define TARGET_OS_IOS 0
#define TARGET_OS_SIMULATOR 0
#define TARGET_OS_EMBEDDED 0
#define TARGET_OS_MACCATALYST 0
#define TARGET_CPU_ARM64 1
#define TARGET_CPU_X86_64 0
#define TARGET_RT_64_BIT 1
#define TARGET_RT_LITTLE_ENDIAN 1
#define TARGET_RT_BIG_ENDIAN 0
)c";

inline constexpr char globHeader[] = R"c(#pragma once
#include <stddef.h>
struct dirent;
struct stat;
typedef struct {
    size_t gl_pathc;
    int gl_matchc;
    size_t gl_offs;
    int gl_flags;
    char **gl_pathv;
    union {
        int (*gl_errfunc)(const char *, int);
        void *gl_errblk;
    };
    void (*gl_closedir)(void *);
    struct dirent *(*gl_readdir)(void *);
    void *(*gl_opendir)(const char *);
    int (*gl_lstat)(const char *, struct stat *);
    int (*gl_stat)(const char *, struct stat *);
} glob_t;
#define GLOB_APPEND 1
#define GLOB_DOOFFS 2
#define GLOB_ERR 4
#define GLOB_MARK 8
#define GLOB_NOCHECK 16
#define GLOB_NOSORT 32
#define GLOB_ALTDIRFUNC 64
#define GLOB_BRACE 128
#define GLOB_MAGCHAR 256
#define GLOB_NOMAGIC 512
#define GLOB_QUOTE 1024
#define GLOB_TILDE 2048
#define GLOB_LIMIT 4096
#define GLOB_NOESCAPE 8192
#define GLOB_NOSPACE (-1)
#define GLOB_ABORTED (-2)
#define GLOB_NOMATCH (-3)
#define GLOB_NOSYS (-4)
#define GLOB_MAXPATH GLOB_LIMIT
#define GLOB_ABEND GLOB_ABORTED
int glob(const char *restrict,int,int (*)(const char *,int),glob_t *restrict);
void globfree(glob_t *);
)c";

inline constexpr char direntHeader[] = R"c(#pragma once
#include <sys/types.h>
typedef struct __dirstream DIR;
struct dirent {
    ino_t d_ino;
    unsigned long long d_seekoff;
    unsigned short d_reclen, d_namlen;
    unsigned char d_type;
    char d_name[1024];
};
#define DT_UNKNOWN 0
#define DT_FIFO 1
#define DT_CHR 2
#define DT_DIR 4
#define DT_BLK 6
#define DT_REG 8
#define DT_LNK 10
#define DT_SOCK 12
DIR *opendir(const char *);
struct dirent *readdir(DIR *);
int closedir(DIR *);
void rewinddir(DIR *);
int dirfd(DIR *);
)c";

inline constexpr char pwdHeader[] = R"c(#pragma once
#include <sys/types.h>
struct passwd {
    char *pw_name, *pw_passwd;
    uid_t pw_uid;
    gid_t pw_gid;
    time_t pw_change;
    char *pw_class, *pw_gecos, *pw_dir, *pw_shell;
    time_t pw_expire;
};
struct passwd *getpwuid(uid_t);
struct passwd *getpwnam(const char *);
)c";

inline constexpr char timevalHeader[] = R"c(#pragma once
#include <sys/types.h>
typedef int suseconds_t;
struct timeval { time_t tv_sec; suseconds_t tv_usec; };
int gettimeofday(struct timeval *restrict,void *restrict);
int utimes(const char *,const struct timeval [2]);
int futimes(int,const struct timeval *);
)c";

inline constexpr char usageHeader[] = R"c(#pragma once
#include <sys/time.h>
typedef unsigned long long rlim_t;
struct rlimit { rlim_t rlim_cur, rlim_max; };
#define RLIM_INFINITY 0x7fffffffffffffffULL
#define RLIM_SAVED_CUR RLIM_INFINITY
#define RLIM_SAVED_MAX RLIM_INFINITY
#define RLIMIT_CPU 0
#define RLIMIT_FSIZE 1
#define RLIMIT_DATA 2
#define RLIMIT_STACK 3
#define RLIMIT_CORE 4
#define RLIMIT_AS 5
#define RLIMIT_RSS RLIMIT_AS
#define RLIMIT_MEMLOCK 6
#define RLIMIT_NPROC 7
#define RLIMIT_NOFILE 8
int getrlimit(int,struct rlimit *);
int setrlimit(int,const struct rlimit *);
#define RUSAGE_SELF 0
#define RUSAGE_CHILDREN -1
struct rusage {
    struct timeval ru_utime, ru_stime;
    long ru_maxrss, ru_ixrss, ru_idrss, ru_isrss, ru_minflt, ru_majflt, ru_nswap;
    long ru_inblock, ru_oublock, ru_msgsnd, ru_msgrcv, ru_nsignals, ru_nvcsw, ru_nivcsw;
};
int getrusage(int,struct rusage *);
)c";

inline constexpr char selectHeader[] = R"c(#pragma once
#include <sys/time.h>
#include <signal.h>
#ifndef FD_SETSIZE
#define FD_SETSIZE 1024
#endif
typedef struct fd_set { int fds_bits[(FD_SETSIZE+31)/32]; } fd_set;
static inline void __metalc_fd_set(int fd,fd_set *set) {
    if ((unsigned)fd < FD_SETSIZE) set->fds_bits[fd/32] |= 1u << (fd%32);
}
static inline void __metalc_fd_clr(int fd,fd_set *set) {
    if ((unsigned)fd < FD_SETSIZE) set->fds_bits[fd/32] &= ~(1u << (fd%32));
}
static inline int __metalc_fd_isset(int fd,const fd_set *set) {
    return (unsigned)fd < FD_SETSIZE && (set->fds_bits[fd/32] & (1u << (fd%32)));
}
#define FD_SET(n,s) __metalc_fd_set((n),(s))
#define FD_CLR(n,s) __metalc_fd_clr((n),(s))
#define FD_ISSET(n,s) __metalc_fd_isset((n),(s))
#define FD_ZERO(s) ((void)(*(s) = (fd_set){0}))
#define FD_COPY(a,b) ((void)(*(b) = *(a)))
int select(int,fd_set *restrict,fd_set *restrict,fd_set *restrict,struct timeval *restrict);
int pselect(int,fd_set *restrict,fd_set *restrict,fd_set *restrict,
            const struct timespec *restrict,const sigset_t *restrict);
)c";

inline constexpr char socketHeader[] = R"c(#pragma once
#include <sys/types.h>
#include <sys/select.h>
#ifndef _SA_FAMILY_T
#define _SA_FAMILY_T
typedef unsigned char sa_family_t;
#endif
#ifndef _SOCKLEN_T
#define _SOCKLEN_T
typedef unsigned int socklen_t;
#endif
struct sockaddr { unsigned char sa_len; sa_family_t sa_family; char sa_data[14]; };
struct sockaddr_storage {
    unsigned char ss_len;
    sa_family_t ss_family;
    char __ss_pad1[6];
    long long __ss_align;
    char __ss_pad2[112];
};
#define AF_UNSPEC 0
#define AF_UNIX 1
#define AF_LOCAL AF_UNIX
#define AF_INET 2
#define AF_INET6 30
#define PF_UNSPEC AF_UNSPEC
#define PF_LOCAL AF_LOCAL
#define PF_UNIX AF_UNIX
#define PF_INET AF_INET
#define PF_INET6 AF_INET6
#define SOCK_STREAM 1
#define SOCK_DGRAM 2
#define SOL_SOCKET 65535
#define SO_TYPE 4104
#define SO_REUSEADDR 4
#define SO_NOSIGPIPE 4130
#define MSG_PEEK 2
#define MSG_WAITALL 64
#define SHUT_RD 0
#define SHUT_WR 1
#define SHUT_RDWR 2
int socket(int,int,int);
int socketpair(int,int,int,int [2]);
int connect(int,const struct sockaddr *,socklen_t);
int bind(int,const struct sockaddr *,socklen_t);
int listen(int,int);
int accept(int,struct sockaddr *restrict,socklen_t *restrict);
int getsockname(int,struct sockaddr *restrict,socklen_t *restrict);
int getpeername(int,struct sockaddr *restrict,socklen_t *restrict);
int setsockopt(int,int,int,const void *,socklen_t);
int getsockopt(int,int,int,void *restrict,socklen_t *restrict);
ssize_t send(int,const void *,size_t,int);
ssize_t recv(int,void *,size_t,int);
ssize_t sendto(int,const void *,size_t,int,const struct sockaddr *,socklen_t);
ssize_t recvfrom(int,void *restrict,size_t,int,struct sockaddr *restrict,socklen_t *restrict);
int shutdown(int,int);
)c";

inline constexpr char netinetHeader[] = R"c(#pragma once
#include <sys/socket.h>
#include <stdint.h>
typedef uint16_t in_port_t;
typedef uint32_t in_addr_t;
struct in_addr { in_addr_t s_addr; };
struct in6_addr {
    union { uint8_t s6_addr[16]; uint16_t s6_addr16[8]; uint32_t s6_addr32[4]; };
};
struct sockaddr_in {
    uint8_t sin_len;
    sa_family_t sin_family;
    in_port_t sin_port;
    struct in_addr sin_addr;
    char sin_zero[8];
};
struct sockaddr_in6 {
    uint8_t sin6_len;
    sa_family_t sin6_family;
    in_port_t sin6_port;
    uint32_t sin6_flowinfo;
    struct in6_addr sin6_addr;
    uint32_t sin6_scope_id;
};
#define IPPROTO_TCP 6
#define IPPROTO_UDP 17
#define INADDR_ANY 0U
#define INADDR_LOOPBACK 0x7f000001U
#define INADDR_NONE 0xffffffffU
#define INET_ADDRSTRLEN 16
#define INET6_ADDRSTRLEN 46
#define htons(n) __builtin_bswap16(n)
#define ntohs(n) __builtin_bswap16(n)
#define htonl(n) __builtin_bswap32(n)
#define ntohl(n) __builtin_bswap32(n)
)c";

inline constexpr char inetHeader[] = R"c(#pragma once
#include <netinet/in.h>
int inet_pton(int,const char *restrict,void *restrict);
const char *inet_ntop(int,const void *restrict,char *restrict,socklen_t);
in_addr_t inet_addr(const char *);
)c";

inline constexpr char netdbHeader[] = R"c(#pragma once
#include <netinet/in.h>
struct addrinfo {
    int ai_flags, ai_family, ai_socktype, ai_protocol;
    socklen_t ai_addrlen;
    char *ai_canonname;
    struct sockaddr *ai_addr;
    struct addrinfo *ai_next;
};
#define AI_PASSIVE 1
#define AI_NUMERICHOST 4
#define AI_NUMERICSERV 4096
int getaddrinfo(const char *restrict,const char *restrict,const struct addrinfo *restrict,
                struct addrinfo **restrict);
void freeaddrinfo(struct addrinfo *);
const char *gai_strerror(int);
)c";

inline constexpr char termiosHeader[] = R"c(#pragma once
typedef unsigned long tcflag_t, speed_t;
typedef unsigned char cc_t;
#define NCCS 20
struct termios {
    tcflag_t c_iflag, c_oflag, c_cflag, c_lflag;
    cc_t c_cc[NCCS];
    speed_t c_ispeed, c_ospeed;
};
#define VMIN 16
#define VTIME 17
#define IGNBRK 1
#define BRKINT 2
#define PARMRK 8
#define ISTRIP 32
#define INLCR 64
#define IGNCR 128
#define ICRNL 256
#define IXON 512
#define OPOST 1
#define CSIZE 768
#define CS8 768
#define PARENB 4096
#define ECHO 8
#define ECHONL 16
#define ICANON 256
#define IEXTEN 1024
#define TCSANOW 0
#define TCSADRAIN 1
#define TCSAFLUSH 2
int tcgetattr(int,struct termios *);
int tcsetattr(int,int,const struct termios *);
speed_t cfgetispeed(const struct termios *);
speed_t cfgetospeed(const struct termios *);
int cfsetispeed(struct termios *,speed_t);
int cfsetospeed(struct termios *,speed_t);
)c";

inline constexpr char utimeHeader[] = R"c(#pragma once
#include <sys/types.h>
struct utimbuf { time_t actime, modtime; };
int utime(const char *,const struct utimbuf *);
)c";

inline constexpr char mountHeader[] = R"c(#pragma once
#include <sys/types.h>
#define MNT_RDONLY 0x00000001
#define MNT_LOCAL 0x00001000
typedef struct { int val[2]; } fsid_t;
struct statfs {
    unsigned f_bsize;
    int f_iosize;
    unsigned long long f_blocks, f_bfree, f_bavail, f_files, f_ffree;
    fsid_t f_fsid;
    uid_t f_owner;
    unsigned f_type, f_flags, f_fssubtype;
    char f_fstypename[16], f_mntonname[1024], f_mntfromname[1024];
    unsigned f_flags_ext, f_reserved[7];
};
int statfs(const char *,struct statfs *);
int fstatfs(int,struct statfs *);
int fsctl(const char *,unsigned long,void *,unsigned);
)c";

inline constexpr char mmapHeader[] = R"c(#pragma once
#include <sys/types.h>
#define PROT_NONE 0
#define PROT_READ 1
#define PROT_WRITE 2
#define PROT_EXEC 4
#define MAP_SHARED 1
#define MAP_PRIVATE 2
#define MAP_FIXED 0x10
#define MAP_ANON 0x1000
#define MAP_ANONYMOUS MAP_ANON
#define MAP_FAILED ((void *)-1L)
#define MS_ASYNC 1
#define MS_INVALIDATE 2
#define MS_SYNC 16
void *mmap(void *,size_t,int,int,int,off_t);
int munmap(void *,size_t);
int mprotect(void *,size_t,int);
int msync(void *,size_t,int);
)c";

inline constexpr char ioctlHeader[] = R"c(#pragma once
struct winsize { unsigned short ws_row, ws_col, ws_xpixel, ws_ypixel; };
#define FIONREAD 0x4004667fUL
#define TIOCGWINSZ 0x40087468UL
#define _IOWR(g,n,t) (0xc0000000UL | ((sizeof(t) & 8191UL) << 16) | ((g) << 8) | (n))
int ioctl(int,unsigned long,...);
)c";

inline constexpr char fileHeader[] = R"c(#pragma once
#include <fcntl.h>
#define LOCK_SH 1
#define LOCK_EX 2
#define LOCK_NB 4
#define LOCK_UN 8
int flock(int,int);
)c";
inline constexpr char dynamicHeader[] = R"c(#pragma once
#define RTLD_LAZY 1
#define RTLD_NOW 2
#define RTLD_LOCAL 4
#define RTLD_GLOBAL 8
#define RTLD_NOLOAD 16
#define RTLD_NODELETE 128
#define RTLD_FIRST 256
#define RTLD_NEXT ((void *)-1L)
#define RTLD_DEFAULT ((void *)-2L)
#define RTLD_SELF ((void *)-3L)
#define RTLD_MAIN_ONLY ((void *)-5L)
typedef struct {
    const char *dli_fname;
    void *dli_fbase;
    const char *dli_sname;
    void *dli_saddr;
} Dl_info;
void *dlopen(const char *,int);
void *dlsym(void *,const char *);
char *dlerror(void);
int dlclose(void *);
int dladdr(const void *,Dl_info *);
_Bool dlopen_preflight(const char *);
)c";

// C callers use the runtime's public types and cast each message send to
// the method's real arm64 signature. Keep class and selector metadata opaque.
inline constexpr char objcHeader[] = R"c(#pragma once
typedef struct objc_class *Class;
typedef struct objc_object { Class isa; } *id;
typedef struct objc_selector *SEL;
typedef _Bool BOOL;
#define OBJC_BOOL_DEFINED
#define OBJC_BOOL_IS_BOOL 1
#define YES ((BOOL)1)
#define NO ((BOOL)0)
#ifndef nil
#define nil ((void *)0)
#endif
#ifndef Nil
#define Nil ((void *)0)
#endif
#ifndef OBJC_OLD_DISPATCH_PROTOTYPES
#define OBJC_OLD_DISPATCH_PROTOTYPES 0
#endif
#if OBJC_OLD_DISPATCH_PROTOTYPES
typedef id (*IMP)(id, SEL, ...);
#else
typedef void (*IMP)(void);
#endif
const char *sel_getName(SEL);
SEL sel_registerName(const char *);
const char *object_getClassName(id);
)c";

inline constexpr char objcRuntimeHeader[] = R"c(#pragma once
#include <objc/objc.h>
#include <stddef.h>
Class objc_getClass(const char *);
Class objc_getMetaClass(const char *);
Class objc_lookUpClass(const char *);
Class object_getClass(id);
BOOL object_isClass(id);
const char *class_getName(Class);
Class class_getSuperclass(Class);
BOOL class_isMetaClass(Class);
size_t class_getInstanceSize(Class);
BOOL class_respondsToSelector(Class, SEL);
BOOL sel_isEqual(SEL, SEL);
)c";

inline constexpr char objcMessageHeader[] = R"c(#pragma once
#include <objc/runtime.h>
struct objc_super { id receiver; Class super_class; };
#if OBJC_OLD_DISPATCH_PROTOTYPES
id objc_msgSend(id, SEL, ...);
id objc_msgSendSuper(struct objc_super *, SEL, ...);
#else
void objc_msgSend(void);
void objc_msgSendSuper(void);
#endif
)c";

inline constexpr char dispatchHeader[] = R"c(#pragma once
#include <stddef.h>
typedef struct dispatch_semaphore_s *dispatch_semaphore_t;
typedef struct dispatch_data_s *dispatch_data_t;
typedef struct dispatch_queue_s *dispatch_queue_t;
// The C subset supports the copying overload with a null destructor.
// The opaque type deliberately exposes no block invocation ABI.
#define DISPATCH_DATA_DESTRUCTOR_DEFAULT ((void *)0)
struct __metalc_dispatch_destructor;
dispatch_data_t dispatch_data_create(const void *, size_t, dispatch_queue_t, struct __metalc_dispatch_destructor *);
size_t dispatch_data_get_size(dispatch_data_t);
typedef unsigned long long dispatch_time_t;
#define DISPATCH_TIME_NOW 0ull
#define DISPATCH_TIME_FOREVER (~0ull)
dispatch_time_t dispatch_time(dispatch_time_t,long long);
dispatch_semaphore_t dispatch_semaphore_create(long);
long dispatch_semaphore_wait(dispatch_semaphore_t,dispatch_time_t);
long dispatch_semaphore_signal(dispatch_semaphore_t);
void dispatch_retain(void *);
void dispatch_release(void *);
)c";

// Apple silicon Hypervisor subset used by the freestanding example.
// Each vCPU is owned by the thread that creates and runs it.
inline constexpr char hypervisorHeader[] = R"c(#pragma once
#include <stdint.h>
#include <stddef.h>
typedef int hv_return_t;
typedef uint64_t hv_ipa_t, hv_memory_flags_t, hv_vcpu_t;
typedef uint64_t hv_exception_syndrome_t, hv_exception_address_t;
typedef uint32_t hv_exit_reason_t, hv_reg_t, hv_sys_reg_t;
typedef struct hv_vm_config_s *hv_vm_config_t;
typedef struct hv_vcpu_config_s *hv_vcpu_config_t;
enum { HV_SUCCESS, HV_MEMORY_READ = 1, HV_MEMORY_WRITE = 2, HV_MEMORY_EXEC = 4 };
enum { HV_EXIT_REASON_CANCELED, HV_EXIT_REASON_EXCEPTION, HV_EXIT_REASON_VTIMER_ACTIVATED,
       HV_EXIT_REASON_UNKNOWN };
enum {
    HV_REG_X0, HV_REG_X1, HV_REG_X2, HV_REG_X3, HV_REG_X4, HV_REG_X5, HV_REG_X6, HV_REG_X7,
    HV_REG_X8, HV_REG_X9, HV_REG_X10, HV_REG_X11, HV_REG_X12, HV_REG_X13, HV_REG_X14, HV_REG_X15,
    HV_REG_X16, HV_REG_X17, HV_REG_X18, HV_REG_X19, HV_REG_X20, HV_REG_X21, HV_REG_X22, HV_REG_X23,
    HV_REG_X24, HV_REG_X25, HV_REG_X26, HV_REG_X27, HV_REG_X28, HV_REG_X29, HV_REG_X30,
    HV_REG_PC, HV_REG_FPCR, HV_REG_FPSR, HV_REG_CPSR, HV_REG_FP = HV_REG_X29, HV_REG_LR = HV_REG_X30
};
enum {
    HV_SYS_REG_MPIDR_EL1 = 0xc005, HV_SYS_REG_SCTLR_EL1 = 0xc080, HV_SYS_REG_CPACR_EL1 = 0xc082,
    HV_SYS_REG_TTBR0_EL1 = 0xc100, HV_SYS_REG_TCR_EL1 = 0xc102, HV_SYS_REG_ELR_EL1 = 0xc201,
    HV_SYS_REG_ESR_EL1 = 0xc290, HV_SYS_REG_FAR_EL1 = 0xc300, HV_SYS_REG_MAIR_EL1 = 0xc510,
    HV_SYS_REG_VBAR_EL1 = 0xc600, HV_SYS_REG_SP_EL1 = 0xe208
};
typedef struct {
    hv_exception_syndrome_t syndrome;
    hv_exception_address_t virtual_address;
    hv_ipa_t physical_address;
} hv_vcpu_exit_exception_t;
typedef struct { hv_exit_reason_t reason; hv_vcpu_exit_exception_t exception; } hv_vcpu_exit_t;
hv_return_t hv_vm_create(hv_vm_config_t);
hv_return_t hv_vm_destroy(void);
hv_return_t hv_vm_get_max_vcpu_count(uint32_t *);
hv_return_t hv_vm_map(void *,hv_ipa_t,size_t,hv_memory_flags_t);
hv_return_t hv_vm_unmap(hv_ipa_t,size_t);
hv_return_t hv_vm_protect(hv_ipa_t,size_t,hv_memory_flags_t);
hv_return_t hv_vcpu_create(hv_vcpu_t *,hv_vcpu_exit_t **,hv_vcpu_config_t);
hv_return_t hv_vcpu_destroy(hv_vcpu_t);
hv_return_t hv_vcpu_get_reg(hv_vcpu_t,hv_reg_t,uint64_t *);
hv_return_t hv_vcpu_set_reg(hv_vcpu_t,hv_reg_t,uint64_t);
hv_return_t hv_vcpu_get_sys_reg(hv_vcpu_t,hv_sys_reg_t,uint64_t *);
hv_return_t hv_vcpu_set_sys_reg(hv_vcpu_t,hv_sys_reg_t,uint64_t);
hv_return_t hv_vcpu_run(hv_vcpu_t);
hv_return_t hv_vcpus_exit(hv_vcpu_t *,uint32_t);
)c";

inline constexpr char cacheControlHeader[] = R"c(#pragma once
#include <stddef.h>
void sys_icache_invalidate(void *,size_t);
void sys_dcache_flush(void *,size_t);
)c";

// Native arm64 signal contexts. The SIMD field is a byte image of
// thirty-two 128-bit registers followed by status and control words.
inline constexpr char contextHeader[] = R"c(#pragma once
#include <signal.h>
typedef struct __darwin_mcontext64 {
    struct { unsigned long long __far; unsigned __esr, __exception; } __es;
    struct {
        unsigned long long __x[29], __fp, __lr, __sp, __pc;
        unsigned __cpsr, __pad;
    } __ss;
    struct { _Alignas(16) unsigned long long __v[32][2]; unsigned __fpsr, __fpcr, __pad[2]; } __ns;
} *mcontext_t;
typedef struct __darwin_ucontext {
    int uc_onstack;
    sigset_t uc_sigmask;
    stack_t uc_stack;
    struct __darwin_ucontext *uc_link;
    size_t uc_mcsize;
    mcontext_t uc_mcontext;
} ucontext_t;
)c";

} // namespace mc
