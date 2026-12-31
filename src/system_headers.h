#pragma once

// Small Darwin arm64 declarations that pass through the ordinary C
// frontend. Keep offset, byte-count and mode types distinct.
namespace mc {
// assert depends on the current state of NDEBUG at each inclusion.
inline constexpr char assertHeader[] = R"c(#undef assert
#if __STDC_VERSION__ >= 202311L
#define __STDC_VERSION_ASSERT_H__ 202311L
#ifdef NDEBUG
#define assert(...) ((void)0)
#else
void __assert_rtn(const char *,const char *,int,const char *);
#define assert(...) ((__VA_ARGS__) ? (void)0 : __assert_rtn(__func__, __FILE__, __LINE__, #__VA_ARGS__))
#endif
#else
#ifndef static_assert
#define static_assert _Static_assert
#endif
#ifdef NDEBUG
#define assert(expr) ((void)0)
#else
void __assert_rtn(const char *,const char *,int,const char *);
#define assert(expr) ((expr) ? (void)0 : __assert_rtn(__func__, __FILE__, __LINE__, #expr))
#endif
#endif
)c";

inline constexpr char stdioHeader[] = R"c(#pragma once
#include <stddef.h>
#include <stdarg.h>
#include <sys/types.h>
#define EOF (-1)
#define SEEK_SET 0
#define SEEK_CUR 1
#define SEEK_END 2
#define BUFSIZ 1024
#define FILENAME_MAX 1024
#define _IOFBF 0
#define _IOLBF 1
#define _IONBF 2
typedef struct __sFILE FILE;
extern FILE *__stdinp, *__stdoutp, *__stderrp;
#define stdin __stdinp
#define stdout __stdoutp
#define stderr __stderrp
FILE *fopen(const char *restrict,const char *restrict);
FILE *fdopen(int,const char *);
FILE *tmpfile(void);
FILE *freopen(const char *restrict,const char *restrict,FILE *restrict);
FILE *popen(const char *,const char *);
int pclose(FILE *);
int fclose(FILE *);
int fflush(FILE *);
int fileno(FILE *);
int ferror(FILE *);
int feof(FILE *);
void clearerr(FILE *);
int fseek(FILE *,long,int);
long ftell(FILE *);
int fseeko(FILE *,off_t,int);
off_t ftello(FILE *);
int setvbuf(FILE *restrict,char *restrict,int,size_t);
void setbuf(FILE *restrict,char *restrict);
void rewind(FILE *);
size_t fread(void *restrict,size_t,size_t,FILE *restrict);
size_t fwrite(const void *restrict,size_t,size_t,FILE *restrict);
int fgetc(FILE *);
int ungetc(int,FILE *);
int fputc(int,FILE *);
char *fgets(char *restrict,int,FILE *restrict);
int fputs(const char *restrict,FILE *restrict);
int getc(FILE *);
int getc_unlocked(FILE *);
void flockfile(FILE *);
void funlockfile(FILE *);
int putc(int,FILE *);
int getchar(void);
int putchar(int);
int puts(const char *);
void perror(const char *);
int remove(const char *);
int rename(const char *,const char *);
int printf(const char *restrict,...);
int fprintf(FILE *restrict,const char *restrict,...);
int sprintf(char *restrict,const char *restrict,...);
int sscanf(const char *restrict,const char *restrict,...);
int fscanf(FILE *restrict,const char *restrict,...);
int scanf(const char *restrict,...);
int snprintf(char *restrict,size_t,const char *restrict,...);
int vprintf(const char *restrict,va_list);
int vfprintf(FILE *restrict,const char *restrict,va_list);
int vsprintf(char *restrict,const char *restrict,va_list);
int vsnprintf(char *restrict,size_t,const char *restrict,va_list);
)c";

inline constexpr char stdlibHeader[] = R"c(#pragma once
#include <stddef.h>
#include <sys/wait.h>
#define EXIT_SUCCESS 0
#define EXIT_FAILURE 1
#define RAND_MAX 2147483647
extern int __mb_cur_max;
#define MB_CUR_MAX __mb_cur_max
int mblen(const char *,size_t);
int mbtowc(wchar_t *restrict,const char *restrict,size_t);
int wctomb(char *,wchar_t);
size_t mbstowcs(wchar_t *restrict,const char *restrict,size_t);
size_t wcstombs(char *restrict,const wchar_t *restrict,size_t);
void *malloc(size_t);
void *calloc(size_t,size_t);
void *realloc(void *,size_t);
int posix_memalign(void **,size_t,size_t);
void arc4random_buf(void *,size_t);
void free(void *);
void abort(void);
void exit(int);
int atexit(void (*)(void));
void _Exit(int);
#if __STDC_VERSION__ >= 201112L
void *aligned_alloc(size_t,size_t);
int at_quick_exit(void (*)(void));
_Noreturn void quick_exit(int);
#endif
int abs(int);
long labs(long);
long long llabs(long long);
int atoi(const char *);
long atol(const char *);
long long atoll(const char *);
double atof(const char *);
long strtol(const char *restrict,char **restrict,int);
unsigned long strtoul(const char *restrict,char **restrict,int);
long long strtoll(const char *restrict,char **restrict,int);
unsigned long long strtoull(const char *restrict,char **restrict,int);
double strtod(const char *restrict,char **restrict);
float strtof(const char *restrict,char **restrict);
int rand(void);
void srand(unsigned);
long random(void);
void srandom(unsigned);
void srandomdev(void);
char *getenv(const char *);
int putenv(char *);
int setenv(const char *,const char *,int);
int unsetenv(const char *);
int system(const char *);
int mkstemp(char *);
char *realpath(const char *restrict,char *restrict) __asm__("_realpath$DARWIN_EXTSN");
void qsort(void *,size_t,size_t,int (*)(const void *,const void *));
void *bsearch(const void *,const void *,size_t,size_t,int (*)(const void *,const void *));
)c";

inline constexpr char ctypeHeader[] = R"c(#pragma once
int isalnum(int);
int isalpha(int);
int isblank(int);
int iscntrl(int);
int isdigit(int);
int isgraph(int);
int islower(int);
int isprint(int);
int ispunct(int);
int isspace(int);
int isupper(int);
int isxdigit(int);
int tolower(int);
int toupper(int);
)c";

inline constexpr char localeHeader[] = R"c(#pragma once
#include <stddef.h>
#define LC_ALL 0
#define LC_COLLATE 1
#define LC_CTYPE 2
#define LC_MONETARY 3
#define LC_NUMERIC 4
#define LC_TIME 5
#define LC_MESSAGES 6
struct lconv {
    char *decimal_point, *thousands_sep, *grouping, *int_curr_symbol, *currency_symbol;
    char *mon_decimal_point, *mon_thousands_sep, *mon_grouping, *positive_sign, *negative_sign;
    char int_frac_digits, frac_digits, p_cs_precedes, p_sep_by_space, n_cs_precedes, n_sep_by_space;
    char p_sign_posn, n_sign_posn, int_p_cs_precedes, int_n_cs_precedes, int_p_sep_by_space;
    char int_n_sep_by_space, int_p_sign_posn, int_n_sign_posn;
};
char *setlocale(int,const char *);
struct lconv *localeconv(void);
)c";

inline constexpr char timeHeader[] = R"c(#pragma once
#include <sys/types.h>
#define CLOCKS_PER_SEC ((clock_t)1000000)
typedef unsigned long clock_t;
struct tm {
    int tm_sec, tm_min, tm_hour, tm_mday, tm_mon, tm_year, tm_wday, tm_yday, tm_isdst;
    long tm_gmtoff;
    char *tm_zone;
};
time_t time(time_t *);
int nanosleep(const struct timespec *,struct timespec *);
#if __STDC_VERSION__ >= 201112L
#define TIME_UTC 1
int timespec_get(struct timespec *,int);
#endif
clock_t clock(void);
double difftime(time_t,time_t);
time_t mktime(struct tm *);
struct tm *gmtime(const time_t *);
struct tm *localtime(const time_t *);
struct tm *gmtime_r(const time_t *restrict,struct tm *restrict);
struct tm *localtime_r(const time_t *restrict,struct tm *restrict);
size_t strftime(char *restrict,size_t,const char *restrict,const struct tm *restrict);
char *ctime(const time_t *);
char *asctime(const struct tm *);
)c";

inline constexpr char signalHeader[] = R"c(#pragma once
#include <stddef.h>
typedef int sig_atomic_t;
typedef unsigned sigset_t;
typedef struct { void *ss_sp; size_t ss_size; int ss_flags; } stack_t;
union sigval { int sival_int; void *sival_ptr; };
typedef struct __siginfo {
    int si_signo, si_errno, si_code, si_pid;
    unsigned si_uid;
    int si_status;
    void *si_addr;
    union sigval si_value;
    long si_band;
    unsigned long __pad[7];
} siginfo_t;
typedef void (*__metalc_handler)(int);
typedef void (*__metalc_sigaction)(int,siginfo_t *,void *);
struct sigaction {
    union { __metalc_handler sa_handler; __metalc_sigaction sa_sigaction; };
    sigset_t sa_mask;
    int sa_flags;
};
#define SIGHUP 1
#define SIGILL 4
#define SIGTRAP 5
#define SIGFPE 8
#define SIGKILL 9
#define SIGBUS 10
#define SIGSEGV 11
#define SIGUSR1 30
#define SIGUSR2 31
#define FPE_FLTDIV 1
#define FPE_FLTOVF 2
#define FPE_FLTUND 3
#define FPE_FLTRES 4
#define FPE_FLTINV 5
#define FPE_FLTSUB 6
#define FPE_INTDIV 7
#define FPE_INTOVF 8
#define SA_ONSTACK 1
#define SA_RESETHAND 4
#define SA_NOCLDSTOP 8
#define SA_NODEFER 16
#define SA_NOCLDWAIT 32
#define SA_SIGINFO 64
#define SIG_BLOCK 1
#define SIG_UNBLOCK 2
#define SIG_SETMASK 3
#define SIGSTKSZ 131072
#define MINSIGSTKSZ 32768
int sigprocmask(int,const sigset_t *restrict,sigset_t *restrict);
int sigaltstack(const stack_t *restrict,stack_t *restrict);
#define SIG_DFL ((__metalc_handler)0)
#define SIG_IGN ((__metalc_handler)1)
#define SIG_ERR ((__metalc_handler)-1)
#define SIGINT 2
#define SIGQUIT 3
#define SIGABRT 6
#define SIGPIPE 13
#define SIGALRM 14
#define SIGTERM 15
#define SIGXCPU 24
#define SA_RESTART 2
int sigemptyset(sigset_t *);
int sigfillset(sigset_t *);
int sigaddset(sigset_t *,int);
int sigdelset(sigset_t *,int);
int sigismember(const sigset_t *,int);
int sigaction(int,const struct sigaction *,struct sigaction *);
__metalc_handler signal(int,__metalc_handler);
int raise(int);
)c";

// Darwin arm64 saves 14 integer registers, eight FP registers and
// two additional 64-bit slots in an int array. sigjmp_buf adds a flag.
inline constexpr char setjmpHeader[] = R"c(#pragma once
typedef int jmp_buf[48];
typedef int sigjmp_buf[49];
int setjmp(jmp_buf);
int _setjmp(jmp_buf);
void longjmp(jmp_buf,int);
void _longjmp(jmp_buf,int);
int sigsetjmp(sigjmp_buf,int);
void siglongjmp(sigjmp_buf,int);
)c";

inline constexpr char waitHeader[] = R"c(#pragma once
#include <sys/types.h>
#define WEXITSTATUS(x) (((x)>>8)&255)
#define WTERMSIG(x) ((x)&127)
#define WIFEXITED(x) (WTERMSIG(x)==0)
#define WIFSIGNALED(x) (WTERMSIG(x)!=127 && WTERMSIG(x)!=0)
#define WSTOPSIG(x) ((x)>>8)
#define WIFSTOPPED(x) (WTERMSIG(x)==127 && WSTOPSIG(x)!=19)
#define WIFCONTINUED(x) (WTERMSIG(x)==127 && WSTOPSIG(x)==19)
#define WNOHANG 1
pid_t wait(int *);
pid_t waitpid(pid_t,int *,int);
)c";

inline constexpr char sysTypesHeader[] = R"c(#pragma once
#include <stddef.h>
typedef long time_t;
typedef long long off_t;
typedef long ssize_t;
typedef unsigned short mode_t;
typedef int pid_t;
typedef unsigned uid_t, gid_t;
typedef int dev_t, blksize_t;
typedef unsigned short nlink_t;
typedef unsigned long long ino_t;
typedef long long blkcnt_t;
struct timespec { time_t tv_sec; long tv_nsec; };
)c";

// Darwin's arm64 stat layout uses a 64-bit inode and four timestamps.
inline constexpr char statHeader[] = R"c(#pragma once
#include <sys/types.h>
struct stat {
    dev_t st_dev;
    mode_t st_mode;
    nlink_t st_nlink;
    ino_t st_ino;
    uid_t st_uid;
    gid_t st_gid;
    dev_t st_rdev;
    struct timespec st_atimespec, st_mtimespec, st_ctimespec, st_birthtimespec;
    off_t st_size;
    blkcnt_t st_blocks;
    blksize_t st_blksize;
    unsigned st_flags, st_gen;
    int st_lspare;
    long long st_qspare[2];
};
#define st_atime st_atimespec.tv_sec
#define st_mtime st_mtimespec.tv_sec
#define st_ctime st_ctimespec.tv_sec
#define st_birthtime st_birthtimespec.tv_sec
#define S_IFMT 0170000
#define S_IFIFO 0010000
#define S_IFCHR 0020000
#define S_IFDIR 0040000
#define S_IFBLK 0060000
#define S_IFREG 0100000
#define S_IFLNK 0120000
#define S_IFSOCK 0140000
#define S_ISFIFO(m) (((m) & S_IFMT) == S_IFIFO)
#define S_ISCHR(m) (((m) & S_IFMT) == S_IFCHR)
#define S_ISDIR(m) (((m) & S_IFMT) == S_IFDIR)
#define S_ISBLK(m) (((m) & S_IFMT) == S_IFBLK)
#define S_ISREG(m) (((m) & S_IFMT) == S_IFREG)
#define S_ISLNK(m) (((m) & S_IFMT) == S_IFLNK)
#define S_ISSOCK(m) (((m) & S_IFMT) == S_IFSOCK)
#define S_IRWXU 0700
#define S_IRUSR 0400
#define S_IWUSR 0200
#define S_IXUSR 0100
#define S_IRWXG 0070
#define S_IRGRP 0040
#define S_IWGRP 0020
#define S_IXGRP 0010
#define S_IRWXO 0007
#define S_IROTH 0004
#define S_IWOTH 0002
#define S_IXOTH 0001
int stat(const char *restrict,struct stat *restrict);
int fstat(int,struct stat *);
int lstat(const char *restrict,struct stat *restrict);
int mkdir(const char *,mode_t);
int chmod(const char *,mode_t);
int fchmod(int,mode_t);
mode_t umask(mode_t);
)c";

// Keep Darwin pthread storage opaque. Only libSystem interprets these
// bytes, including the signatures for statically initialized objects.
inline constexpr char pthreadHeader[] = R"c(#pragma once
#include <sys/types.h>
typedef struct _opaque_pthread_t *pthread_t;
typedef unsigned long pthread_key_t;
typedef struct { long __sig; char __opaque[56]; } pthread_attr_t;
typedef struct { long __sig; char __opaque[56]; } pthread_mutex_t;
typedef struct { long __sig; char __opaque[8]; } pthread_mutexattr_t;
typedef struct { long __sig; char __opaque[40]; } pthread_cond_t;
typedef struct { long __sig; char __opaque[8]; } pthread_condattr_t;
typedef struct { long __sig; char __opaque[8]; } pthread_once_t;
#define PTHREAD_MUTEX_INITIALIZER {0x32AAABA7, {0}}
#define PTHREAD_COND_INITIALIZER {0x3CB0B1BB, {0}}
#define PTHREAD_ONCE_INIT {0x30B1BCBA, {0}}
#define PTHREAD_CREATE_JOINABLE 1
#define PTHREAD_CREATE_DETACHED 2
#define PTHREAD_MUTEX_NORMAL 0
#define PTHREAD_MUTEX_DEFAULT PTHREAD_MUTEX_NORMAL
#define PTHREAD_MUTEX_ERRORCHECK 1
#define PTHREAD_MUTEX_RECURSIVE 2
int pthread_create(pthread_t *restrict,const pthread_attr_t *restrict,void *(*)(void *),void *restrict);
int pthread_join(pthread_t,void **);
int pthread_detach(pthread_t);
void pthread_exit(void *);
pthread_t pthread_self(void);
int pthread_setname_np(const char *);
int pthread_equal(pthread_t,pthread_t);
int pthread_once(pthread_once_t *,void (*)(void));
int pthread_attr_init(pthread_attr_t *);
int pthread_attr_destroy(pthread_attr_t *);
int pthread_attr_setstacksize(pthread_attr_t *,size_t);
int pthread_attr_setdetachstate(pthread_attr_t *,int);
int pthread_mutex_init(pthread_mutex_t *restrict,const pthread_mutexattr_t *restrict);
int pthread_mutex_destroy(pthread_mutex_t *);
int pthread_mutex_lock(pthread_mutex_t *);
int pthread_mutex_trylock(pthread_mutex_t *);
int pthread_mutex_unlock(pthread_mutex_t *);
int pthread_mutexattr_init(pthread_mutexattr_t *);
int pthread_mutexattr_destroy(pthread_mutexattr_t *);
int pthread_mutexattr_settype(pthread_mutexattr_t *,int);
int pthread_cond_init(pthread_cond_t *restrict,const pthread_condattr_t *restrict);
int pthread_cond_destroy(pthread_cond_t *);
int pthread_cond_wait(pthread_cond_t *restrict,pthread_mutex_t *restrict);
int pthread_cond_timedwait(pthread_cond_t *restrict,pthread_mutex_t *restrict,const struct timespec *restrict);
int pthread_cond_signal(pthread_cond_t *);
int pthread_cond_broadcast(pthread_cond_t *);
int pthread_key_create(pthread_key_t *,void (*)(void *));
int pthread_key_delete(pthread_key_t);
void *pthread_getspecific(pthread_key_t);
int pthread_setspecific(pthread_key_t,const void *);
)c";

inline constexpr char unistdHeader[] = R"c(#pragma once
#include <sys/types.h>
typedef unsigned char uuid_t[16];
int gethostuuid(uuid_t,const struct timespec *);
#define STDIN_FILENO 0
#define STDOUT_FILENO 1
#define STDERR_FILENO 2
#define F_OK 0
#define X_OK 1
#define W_OK 2
#define R_OK 4
#define _SC_PAGESIZE 29
#define _SC_PAGE_SIZE _SC_PAGESIZE
#define _SC_NPROCESSORS_ONLN 58
#define SEEK_SET 0
#define SEEK_CUR 1
#define SEEK_END 2
int close(int);
ssize_t read(int,void *,size_t);
ssize_t write(int,const void *,size_t);
ssize_t pread(int,void *,size_t,off_t);
ssize_t pwrite(int,const void *,size_t,off_t);
off_t lseek(int,off_t,int);
int dup(int);
int dup2(int,int);
int pipe(int *);
int unlink(const char *);
int fsync(int);
int ftruncate(int,off_t);
int isatty(int);
pid_t getpid(void);
char *getcwd(char *,size_t);
int access(const char *,int);
int chdir(const char *);
int rmdir(const char *);
int symlink(const char *,const char *);
int link(const char *,const char *);
ssize_t readlink(const char *restrict,char *restrict,size_t);
long sysconf(int);
int getpagesize(void);
uid_t getuid(void);
uid_t geteuid(void);
gid_t getgid(void);
gid_t getegid(void);
int fchown(int,uid_t,gid_t);
unsigned sleep(unsigned);
unsigned alarm(unsigned);
int usleep(unsigned);
)c";

inline constexpr char fcntlHeader[] = R"c(#pragma once
#include <sys/types.h>
#define O_RDONLY 0
#define O_WRONLY 1
#define O_RDWR 2
#define O_NONBLOCK 0x0004
#define O_APPEND 0x0008
#define O_SYNC 0x0080
#define O_NOFOLLOW 0x0100
#define O_CREAT 0x0200
#define O_TRUNC 0x0400
#define O_EXCL 0x0800
#define O_DIRECTORY 0x00100000
#define O_CLOEXEC 0x01000000
#define O_EXLOCK 0x20
#define O_SHLOCK 0x10
#define O_NOCTTY 0x20000
#define F_GETFD 1
#define F_SETFD 2
#define F_GETFL 3
#define F_SETFL 4
#define F_GETLK 7
#define F_SETLK 8
#define F_SETLKW 9
#define F_RDLCK 1
#define F_UNLCK 2
#define F_WRLCK 3
#define F_NOCACHE 48
#define F_GETPATH 50
#define F_FULLFSYNC 51
#define FD_CLOEXEC 1
struct flock { off_t l_start, l_len; pid_t l_pid; short l_type, l_whence; };
int open(const char *,int,...);
int creat(const char *,mode_t);
int fcntl(int,int,...);
)c";

inline constexpr char errnoHeader[] = R"c(#pragma once
int *__error(void);
#define errno (*__error())
#define EPERM 1
#define ENOENT 2
#define EINTR 4
#define EIO 5
#define EBADF 9
#define ENOMEM 12
#define EACCES 13
#define EEXIST 17
#define ENOTDIR 20
#define EISDIR 21
#define EINVAL 22
#define EMFILE 24
#define EFBIG 27
#define ENOSPC 28
#define ESPIPE 29
#define EROFS 30
#define EPIPE 32
#define EDOM 33
#define ERANGE 34
#define EAGAIN 35
#define EWOULDBLOCK EAGAIN
#define ENXIO 6
#define EDEADLK 11
#define EFAULT 14
#define EBUSY 16
#define ENODEV 19
#define EINPROGRESS 36
#define EALREADY 37
#define ENOTSUP 45
#define ECONNRESET 54
#define ENOTCONN 57
#define ETIMEDOUT 60
#define ECONNREFUSED 61
#define ELOOP 62
#define ENAMETOOLONG 63
#define ESTALE 70
#define ENOLCK 77
#define ENOSYS 78
#define EOVERFLOW 84
#define EILSEQ 92
)c";

inline constexpr char sysctlHeader[] = R"c(#pragma once
#include <stddef.h>
#define CTL_HW 6
#define HW_NCPU 3
#define HW_PHYSMEM 5
#define HW_MEMSIZE 24
#define HW_AVAILCPU 25
int sysctl(int *,unsigned int,void *,size_t *,void *,size_t);
int sysctlbyname(const char *,void *,size_t *,void *,size_t);
int sysctlnametomib(const char *,int *,size_t *);
)c";

inline constexpr char machTimeHeader[] = R"c(#pragma once
#include <stdint.h>
struct mach_timebase_info { uint32_t numer, denom; };
typedef struct mach_timebase_info *mach_timebase_info_t;
typedef struct mach_timebase_info mach_timebase_info_data_t;
int mach_timebase_info(mach_timebase_info_t);
uint64_t mach_absolute_time(void);
uint64_t mach_approximate_time(void);
uint64_t mach_continuous_time(void);
)c";
// Darwin uses signed int for both wide scalar types. The conversion
// state is opaque in user code and has size 128 with 8-byte alignment.
inline constexpr char wcharHeader[] = R"c(#pragma once
#define _WCHAR_H_
#include <stddef.h>
#include <stdint.h>
#include <stdio.h>
#ifndef _WINT_T
#define _WINT_T
typedef int wint_t;
#endif
#ifndef _MBSTATE_T
#define _MBSTATE_T
typedef union { char bytes[128]; long long alignment; } mbstate_t;
#endif
#define WEOF ((wint_t)-1)
int fwprintf(FILE *restrict,const wchar_t *restrict,...);
int fwscanf(FILE *restrict,const wchar_t *restrict,...);
int swprintf(wchar_t *restrict,size_t,const wchar_t *restrict,...);
int swscanf(const wchar_t *restrict,const wchar_t *restrict,...);
int wprintf(const wchar_t *restrict,...);
int wscanf(const wchar_t *restrict,...);
int vfwprintf(FILE *restrict,const wchar_t *restrict,va_list);
int vfwscanf(FILE *restrict,const wchar_t *restrict,va_list);
int vswprintf(wchar_t *restrict,size_t,const wchar_t *restrict,va_list);
int vswscanf(const wchar_t *restrict,const wchar_t *restrict,va_list);
int vwprintf(const wchar_t *restrict,va_list);
int vwscanf(const wchar_t *restrict,va_list);
wint_t fgetwc(FILE *);
wchar_t *fgetws(wchar_t *restrict,int,FILE *restrict);
wint_t fputwc(wchar_t,FILE *);
int fputws(const wchar_t *restrict,FILE *restrict);
int fwide(FILE *,int);
wint_t getwc(FILE *);
wint_t getwchar(void);
wint_t putwc(wchar_t,FILE *);
wint_t putwchar(wchar_t);
wint_t ungetwc(wint_t,FILE *);
double wcstod(const wchar_t *restrict,wchar_t **restrict);
float wcstof(const wchar_t *restrict,wchar_t **restrict);
long double wcstold(const wchar_t *restrict,wchar_t **restrict);
long wcstol(const wchar_t *restrict,wchar_t **restrict,int);
long long wcstoll(const wchar_t *restrict,wchar_t **restrict,int);
unsigned long wcstoul(const wchar_t *restrict,wchar_t **restrict,int);
unsigned long long wcstoull(const wchar_t *restrict,wchar_t **restrict,int);
wchar_t *wcscpy(wchar_t *restrict,const wchar_t *restrict);
wchar_t *wcsncpy(wchar_t *restrict,const wchar_t *restrict,size_t);
wchar_t *wmemcpy(wchar_t *restrict,const wchar_t *restrict,size_t);
wchar_t *wmemmove(wchar_t *,const wchar_t *,size_t);
wchar_t *wcscat(wchar_t *restrict,const wchar_t *restrict);
wchar_t *wcsncat(wchar_t *restrict,const wchar_t *restrict,size_t);
int wcscmp(const wchar_t *,const wchar_t *);
int wcscoll(const wchar_t *,const wchar_t *);
int wcsncmp(const wchar_t *,const wchar_t *,size_t);
size_t wcsxfrm(wchar_t *restrict,const wchar_t *restrict,size_t);
int wmemcmp(const wchar_t *,const wchar_t *,size_t);
wchar_t *wcschr(const wchar_t *,wchar_t);
size_t wcscspn(const wchar_t *,const wchar_t *);
wchar_t *wcspbrk(const wchar_t *,const wchar_t *);
wchar_t *wcsrchr(const wchar_t *,wchar_t);
size_t wcsspn(const wchar_t *,const wchar_t *);
wchar_t *wcsstr(const wchar_t *,const wchar_t *);
wchar_t *wcstok(wchar_t *restrict,const wchar_t *restrict,wchar_t **restrict);
wchar_t *wmemchr(const wchar_t *,wchar_t,size_t);
size_t wcslen(const wchar_t *);
wchar_t *wmemset(wchar_t *,wchar_t,size_t);
struct tm;
size_t wcsftime(wchar_t *restrict,size_t,const wchar_t *restrict,const struct tm *restrict);
wint_t btowc(int);
int wctob(wint_t);
int mbsinit(const mbstate_t *);
size_t mbrlen(const char *restrict,size_t,mbstate_t *restrict);
size_t mbrtowc(wchar_t *restrict,const char *restrict,size_t,mbstate_t *restrict);
size_t wcrtomb(char *restrict,wchar_t,mbstate_t *restrict);
size_t mbsrtowcs(wchar_t *restrict,const char **restrict,size_t,mbstate_t *restrict);
size_t wcsrtombs(char *restrict,const wchar_t **restrict,size_t,mbstate_t *restrict);
size_t mbsnrtowcs(wchar_t *restrict,const char **restrict,size_t,size_t,mbstate_t *restrict);
size_t wcsnrtombs(char *restrict,const wchar_t **restrict,size_t,size_t,mbstate_t *restrict);
size_t wcsnlen(const wchar_t *,size_t);
wchar_t *wcsdup(const wchar_t *);
int wcscasecmp(const wchar_t *,const wchar_t *);
int wcsncasecmp(const wchar_t *,const wchar_t *,size_t);
int wcwidth(wchar_t);
int wcswidth(const wchar_t *,size_t);
size_t wcslcpy(wchar_t *,const wchar_t *,size_t);
size_t wcslcat(wchar_t *,const wchar_t *,size_t);
FILE *open_wmemstream(wchar_t **,size_t *);
)c";

inline constexpr char wctypeHeader[] = R"c(#pragma once
#define _WCTYPE_H_
#include <wchar.h>
#ifndef _WCTYPE_T
#define _WCTYPE_T
typedef unsigned int wctype_t;
#endif
#ifndef _WCTRANS_T
#define _WCTRANS_T
typedef int wctrans_t;
#endif
int iswalnum(wint_t);
int iswalpha(wint_t);
int iswblank(wint_t);
int iswcntrl(wint_t);
int iswdigit(wint_t);
int iswgraph(wint_t);
int iswlower(wint_t);
int iswprint(wint_t);
int iswpunct(wint_t);
int iswspace(wint_t);
int iswupper(wint_t);
int iswxdigit(wint_t);
int iswctype(wint_t,wctype_t);
wctype_t wctype(const char *);
wint_t towlower(wint_t);
wint_t towupper(wint_t);
wint_t towctrans(wint_t,wctrans_t);
wctrans_t wctrans(const char *);
)c";

} // namespace mc
