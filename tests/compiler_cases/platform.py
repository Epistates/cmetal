from pathlib import Path

from .harness import CC, CLANG, run, source


def address_integer_casts():
    unit = source("addresses.c", r"""
#include <stdint.h>
#include <stddef.h>
static uintptr_t save(void *p) {return (uintptr_t)p;}
static int read(register const int *ptr, register int count) {
    auto int total=0;
    for (register int i=0; i<count; ++i) total+=ptr[i];
    return total;
}
int main(void) {
    int a[]={1,3,5,7};
    uintptr_t address = save(a);
    void *again = (void *)address;
    if (again!=a || (int *)(intptr_t)(a+3)!=a+3) return 1;
    if ((unsigned long)(a+2)-address!=8 || read(again,4)!=16) return 2;
    int *slot=(int *)(address+sizeof(int));
    *slot+=21;
    if (a[1]!=24 || (uintptr_t)NULL || (intptr_t)(void *)0) return 3;
    return (uintptr_t)(void *)(uintptr_t)&a[1]!=address+sizeof(int);
}
""")
    for cc in (CLANG, CC):
        run(*cc, unit, "-o", "addresses")
        run("./addresses")
    print("ok   LP64 integer and object address casts, register parameters and automatic storage")


def streams():
    unit = source("streams.c", r"""
#include <stdlib.h>
#include <string.h>
#include <stdio.h>
#define NDEBUG
#include <assert.h>
int off(void) { int n=0; assert(++n); return n; }
#undef NDEBUG
#include <assert.h>
int cmp(const void *a,const void *b) {
    int x=*(const int *)a, y=*(const int *)b;
    return (x>y)-(x<y);
}
int main(void) {
    assert(off()==0);
    int n=0;
    assert(++n);
    assert(n==1);
    FILE *tmp=tmpfile();
    assert(tmp);
    int data[5]={9,3,-4,1,20};
    qsort(data,5,sizeof *data,cmp);
    int key=9;
    assert(bsearch(&key,data,5,sizeof *data,cmp)==data+3);
    assert(fprintf(tmp,"%d %d %d\n",data[0],data[1],data[4])==8);
    assert(ftell(tmp)==8);
    rewind(tmp);
    char buf[16];
    assert(fgets(buf,sizeof buf,tmp) && !strcmp(buf,"-4 1 20\n"));
    assert(fgetc(tmp)==EOF && feof(tmp) && !ferror(tmp));
    clearerr(tmp);
    assert(!feof(tmp) && fclose(tmp)==0);
    char *end;
    assert(strtol(buf,&end,10)==-4 && abs(atoi(end))==1);
    assert(strtod("12.5x",&end)==12.5 && *end=='x');
    assert(fputs(buf,stdout)>=0);
    fprintf(stderr,"last=%d\n",data[4]);
    return EXIT_SUCCESS;
}
""")
    for cc in (CLANG, CC):
        run(*cc, unit, "-o", "streams")
        result = run("./streams")
        assert (result.stdout, result.stderr) == ("-4 1 20\n", "last=20\n")
    print("ok   libSystem streams, assert reinclusion, callback sort/search and numeric parsing")


def inline_definitions():
    # A plain inline body is not the external definition. It can appear
    # in multiple translation units that all call the same external body.
    source("functions.h", r"""
#define step(n) missing(n)
inline int (step)(int (n)) { return n + 1; }
inline const char *name(void) { return __func__; }
inline int unused(void) { return "unused"[0]; }
#pragma message("Testing alternate inline spellings")
static int __inline bump(int v) { return v+2; }
""")
    definitions = source("definitions.c", r"""
#include "functions.h"
extern int (step)(int);
extern const char *name(void);
extern inline int mix(int a,int b) { return bump(a)+b; }
""")
    use = source("caller.c", r"""
#include "functions.h"
#include <stdint.h>
#include <string.h>
typedef int (Integer);
typedef Integer (*Fn)(Integer);
extern int mix(int,int);
int prior(int);
inline int prior(int n) {return n+3;}
int main(void) {
    auto int (n)=7;
    Integer ((v))=4;
    uintptr_t raw=(uintptr_t)&step;
    Fn f=(Fn)raw;
    if (f!=step || f(v)!=5 || (step)(n)!=8 || strcmp(name(),"name")) return 1;
    if (prior(n)!=10 || mix(n,v)!=13 || bump(n)!=9) return 2;
    return 0;
}
""")
    run(*CC, "-c", use, definitions)
    exports = lambda name: set(run("xcrun", "nm", "-gjU", name).stdout.splitlines())
    assert exports("caller.o") == {"_main", "_prior"}
    assert exports("definitions.o") == {"_step", "_name", "_mix"}
    assert b"unused" not in Path("caller.o").read_bytes()
    for a in (use, "caller.o"):
        for b in (definitions, "definitions.o"):
            run(*CLANG, a, b, "-o", "inline")
            run("./inline")
    print("ok   C99 inline linkage, grouped names, macro suppression and function address round trips")


def layout_constants():
    unit = source("layout.c", r"""
#include <stddef.h>
typedef struct { char code; float v[2]; } Entry;
struct Set { unsigned short n; Entry a[2][3]; union { int id; void *p; } tail; };
typedef struct Set Table;
enum { K=2, OFFSET=offsetof(Table,a[1][K].v[1]), STRIDE=_Alignof(Table) };
static size_t offsets[]={offsetof(Entry,v),OFFSET,offsetof(struct Set,tail.p),
                         _Alignof(float[2][3]),_Alignof(Entry),_Alignof(void *),STRIDE};
int check(int k) {
    switch (k) {
        case offsetof(struct Set,a[1][1+1].v[1]): return 1;
        case _Alignof(const double): return 2;
        default: return 0;
    }
}
int main(void) {
    struct Set table;
    char bytes[1 + offsetof(struct Set,a[1][0])];
    static size_t here=offsetof(Table,a[1][1+1].v[0]);
    if ((char *)&table.a[1][2].v[1]-(char *)&table!=OFFSET) return 1;
    if (sizeof bytes!=41 || here!=68 || sizeof table!=88 || STRIDE!=8) return 2;
    size_t expected[]={4,72,80,4,4,8,8};
    for (int i=0; i<7; ++i) if (offsets[i]!=expected[i]) return 3;
    return check(72)!=1 || check(8)!=2 || check(16)!=0;
}
""")
    for cc in (CLANG, CC):
        run(*cc, unit, "-o", "layout")
        run("./layout")
    print("ok   offsetof paths, matrix indices and alignments in enums, bounds, cases and static data")


def darwin_runtime():
    unit = source("darwin.c", r"""
#include <ctype.h>
#include <locale.h>
#include <setjmp.h>
#include <signal.h>
#include <stdio.h>
#include <string.h>
#include <sys/wait.h>
#include <time.h>

static jmp_buf env;
static void leave(int x) { if (x>0) longjmp(env,x); }
static int unwind(void) {
    volatile int v=2;
    if (!setjmp(env)) { v=43; leave(v); return 0; }
    return v;
}
int main(void) {
    if (unwind()!=43 || sizeof env!=192 || sizeof(sigjmp_buf)!=196) return 1;
    sigset_t mask;
    if (sigemptyset(&mask) || sigaddset(&mask,SIGINT) || sigismember(&mask,SIGINT)!=1) return 2;
    if (sizeof(struct sigaction)!=16 || sizeof mask!=4 || sizeof(sig_atomic_t)!=4) return 3;
    int status=0x2c00, interrupted=SIGINT;
    if (!WIFEXITED(status) || WEXITSTATUS(status)!=44 || !WIFSIGNALED(interrupted)) return 4;
    if (!setlocale(LC_ALL,"C") || strcmp(localeconv()->decimal_point,".")) return 5;
    if (!isalpha('A') || !isxdigit('b') || !isspace('\t') || isprint('\0') || toupper('q')!='Q') return 6;
    time_t epoch=0;
    struct tm utc;
    if (!gmtime_r(&epoch,&utc) || utc.tm_year!=70 || utc.tm_mday!=1 || sizeof(utc)!=56) return 7;
    char date[32];
    if (strftime(date,sizeof date,"%Y-%m-%d",&utc)!=10 || strcmp(date,"1970-01-01")) return 8;
    printf("%lu %lu %ld\n",sizeof(struct lconv),sizeof(time_t),(long)CLOCKS_PER_SEC);
    return 0;
}
""")
    outputs = []
    for cc in (CLANG, CC):
        run(*cc, unit, "-o", "darwin")
        outputs.append(run("./darwin").stdout)
    assert outputs[0] == outputs[1] == "96 8 1000000\n"
    print("ok   Darwin signal and jump buffers, wait status, locale, character classification and UTC time")


def long_branches():
    # More than 2^18 arm64 words between the test and the end of its
    # body. The switch keeps flags live from one branch to the next.
    # __func__ is a compiler identifier and does not need preprocessing.
    unit = source("large_branches.c", """
struct X { long pad; unsigned long v:55; };
int giant(int x) {
    volatile struct X a={0,71};
    if (x) {
        switch (x) {
        case 1: a.v+=0;
        case 2 ... 3: a.v+=0;
        case 4: a.v+=0;
        case 5 ... 7: a.v+=0;
        case 8: a.v+=0;
        case 9: a.v+=0;
        case 10:
            """ + "a.v^=0xabcdef1200fedcbaul;" * 10800 + """
            break;
        default: return -1;
        }
    }
    if (__func__[0]!='g') return -2;
    return a.v==71;
}
""")
    # This second file starts beyond the first 4096 logical parser
    # workers. Both body parsing and storage initialization must reach it.
    main = source("after_large.c", """
int giant(int x);
int main(void) {
    for (int i=0; i<=10; ++i) if (giant(i)!=1) return i+1;
    return giant(11)!=-1 || giant(-1)!=-1;
}
""")
    run(*CC, "-std=gnu99", "--repeat", "2", "-c", unit, main, timeout=120)
    assert Path("large_branches.o").stat().st_size > 1 << 20
    run(*CLANG, "large_branches.o", "after_large.o", "-o", "big_branches")
    run("./big_branches")
    print("ok   conditional branches over 1 MiB of arm64 code and parser stack reuse across files")


def wide_calls():
    # Position 31 exercises the high bits in the array and register masks.
    # Both banks spill, including unaligned-width integer parameters.
    types = ["signed char", "float", "short", "double", "int", "long long"] * 5
    names = [f"p{i}" for i in range(30)]
    params = ", ".join(f"{t} {n}" for t, n in zip(types, names))
    values = list(range(-13, 17))
    args = ", ".join(map(str, values))
    total = " + ".join(f"{n}*{i + 1}" for i, n in enumerate(names))
    expected = sum(v*(i + 1) for i, v in enumerate(values))
    source("many.h", f"""
typedef long (*Wide)({params},int,int *);
long wide({params}, int length, int last[static length]);
long sums(int count,...);
""")
    functions = source("many.c", f"""
#include "many.h"
#include <stdarg.h>
long wide({params}, int length, register int last[static ++length]) {{
    return {total} + last[length-1];
}}
long sums(int count,...) {{
    va_list ap;
    va_start(ap,count);
    long total=0;
    for (int i=0;i<count;i++) total+=va_arg(ap,int)*(i+1);
    va_end(ap);
    return total;
}}
""")
    caller = source("many_calls.c", f"""
#include "many.h"
int main(void) {{
    int a[2]={{-11,23}};
    Wide fn=wide;
    if (wide({args},1,a)!={expected+23}) return 1;
    if (fn({args},1,a)!={expected+23}) return 2;
    if (sums(31,{args},17)!={expected+31*17}) return 3;
    return 0;
}}
""")
    run(*CC, "-c", functions, caller)
    for f in (functions, "many.o"):
        for c in (caller, "many_calls.o"):
            run(*CLANG, c, f, "-o", "many")
            run("./many")
    print("ok   32 arguments through direct, indirect and variadic calls across Clang objects")


def file_and_thread_headers():
    Path("info.bin").write_bytes(bytes(range(101)) * 47)
    Path("info-link").symlink_to("info.bin")
    c = source("system.c", r"""
#include <stdio.h>
#include <stddef.h>
#include <sys/stat.h>
#include <pthread.h>
#include <fcntl.h>
#include <unistd.h>
#include <time.h>

static pthread_mutex_t gate = PTHREAD_MUTEX_INITIALIZER;
static pthread_cond_t done = PTHREAD_COND_INITIALIZER;
static pthread_once_t once = PTHREAD_ONCE_INIT;
static int count, value;
static void setup(void) { value=40; }
static void *work(void *arg) {
    pthread_once(&once,setup);
    pthread_mutex_lock(&gate);
    value+=*(int*)arg;
    count++;
    pthread_cond_signal(&done);
    pthread_mutex_unlock(&gate);
    return arg;
}

int main(void) {
    struct stat s, t;
    int fd=open("info.bin",O_RDONLY);
    if (fd<0 || stat("info-link",&s) || fstat(fd,&t) || close(fd)) return 1;
    if (!S_ISREG(s.st_mode) || s.st_ino!=t.st_ino || s.st_dev!=t.st_dev || t.st_size!=4747) return 2;
    if (s.st_mtime!=t.st_mtime || s.st_mtimespec.tv_nsec!=t.st_mtimespec.tv_nsec) return 3;
    if (lstat("info-link",&s) || !S_ISLNK(s.st_mode) || stat(".",&s) || !S_ISDIR(s.st_mode)) return 4;
    printf("%zu %zu %zu %zu %zu %zu %zu %zu %zu %zu %zu %zu %zu %zu %zu %zu\n",
           sizeof(s),_Alignof(struct stat),offsetof(struct stat,st_nlink),offsetof(struct stat,st_ino),
           offsetof(struct stat,st_mtime),offsetof(struct stat,st_size),offsetof(struct stat,st_blksize),
           offsetof(struct stat,st_flags),sizeof(struct timespec),sizeof(pthread_t),sizeof(pthread_attr_t),
           sizeof(gate),sizeof(done),sizeof(once),sizeof(pthread_mutexattr_t),sizeof(pthread_condattr_t));
    pthread_t a,b;
    void *ra=0,*rb=0;
    int x=8,y=-6;
    if (pthread_create(&a,NULL,work,&x) || pthread_create(&b,NULL,work,&y)) return 5;
    if (pthread_mutex_lock(&gate)) return 6;
    while(count<2) if (pthread_cond_wait(&done,&gate)) return 7;
    if (pthread_mutex_unlock(&gate)) return 8;
    if (pthread_join(a,&ra) || pthread_join(b,&rb) || ra!=&x || rb!=&y || value!=42) return 9;
    return pthread_mutex_destroy(&gate) || pthread_cond_destroy(&done);
}
""")
    run(*CLANG, c, "-o", "native_headers")
    run(*CC, c, "-o", "local_headers")
    assert run("./native_headers", timeout=15).stdout == run("./local_headers", timeout=15).stdout
    print("ok   Darwin stat layout, file descriptors, symlinks, pthread callbacks, mutexes and conditions")


def large_rows():
    c = source("large.c", r"""
#include <stddef.h>
enum { N = 65536, Last = 2 };
typedef struct { char payload[N+5]; unsigned int link; } Item;
static Item items[3], *second = &items[1];
static unsigned char table[3][N+3];
static unsigned char (*row)[N+3] = table+2;

int run(int n) {
    static unsigned char weights[2][Last+1]={{1,2,3},{5,8,13}};
    Item *p=items;
    Item a[n];
    int k=1;
    static const int len=sizeof(items[k+1].payload);
    (void)sizeof(char[(sizeof(a[k++].payload)==N+5)?1:-1]);
    if (len!=N+5 || k!=1 || sizeof a != n*sizeof(Item)) return 1;
    if (p++!=items || p!=second || p+1!=items+2 || p[-1].link) return 2;
    p->link=17;
    if ((1u+p)-items!=2 || ++p!=&items[2] || (p-2)-second!=-1) return 3;
    if ((--p)->link!=17 || p--!=second || p!=items) return 4;
    a[n-1]=*second;
    if (a[n-1].link!=17 || (char *)&a[n-1].link-(char *)a!=(long)((n-1)*sizeof(Item)+offsetof(Item,link))) return 5;
    row[-1][N+2]=weights[1][Last];
    if (table[1][N+2]!=13 || row-table!=2 || --row!=table+1) return 6;
    return 0;
}
int main(void) { return run(2); }
""")
    for cc in (CC, CLANG):
        run(*cc, c, "-o", "large")
        run("./large")
    print("ok   large fields, copies, pointer updates, variable-length records and static row bounds")


def socket_headers():
    unit = source("socket.c", r"""#include <string.h>
#include <stdio.h>
#include <stddef.h>
#include <sys/socket.h>
#include <netinet/in.h>
#include <arpa/inet.h>
#include <netdb.h>
#include <errno.h>
#include <signal.h>
#include <unistd.h>
#define SHOW(t,f) printf(#t"."#f" %zu %zu %zu\n",sizeof(struct t),_Alignof(struct t),offsetof(struct t,f))
#define C(n) printf(#n" %d\n",(int)(n))
int main(void) {
    SHOW(sockaddr,sa_family); SHOW(sockaddr,sa_data); SHOW(sockaddr_storage,ss_family);
    SHOW(sockaddr_in,sin_port); SHOW(sockaddr_in,sin_addr); SHOW(sockaddr_in,sin_zero);
    SHOW(in_addr,s_addr); SHOW(in6_addr,s6_addr);
    SHOW(sockaddr_in6,sin6_addr); SHOW(sockaddr_in6,sin6_flowinfo); SHOW(sockaddr_in6,sin6_scope_id);
    SHOW(addrinfo,ai_addrlen); SHOW(addrinfo,ai_canonname); SHOW(addrinfo,ai_addr); SHOW(addrinfo,ai_next);
    C(sizeof(sa_family_t)); C(sizeof(socklen_t)); C(sizeof(in_port_t)); C(sizeof(in_addr_t));
    C(AF_UNIX);C(AF_UNSPEC);C(AF_INET);C(AF_INET6);C(SOCK_STREAM);C(SOCK_DGRAM); C(SOL_SOCKET);
    C(SO_TYPE);C(SO_REUSEADDR);C(SO_NOSIGPIPE); C(MSG_PEEK); C(MSG_WAITALL);
    C(IPPROTO_TCP); C(IPPROTO_UDP);C(AI_PASSIVE);C(AI_NUMERICHOST);C(AI_NUMERICSERV);
    C(SHUT_RD);C(SHUT_WR);C(SHUT_RDWR);C(INADDR_ANY);C(INADDR_LOOPBACK);C(INET6_ADDRSTRLEN);C(INET_ADDRSTRLEN);
    C(ECONNRESET);C(ECONNREFUSED);C(EINPROGRESS);C(EALREADY);C(ETIMEDOUT);C(ENOTCONN);C(ENOSYS);C(SIGALRM);
    int fd[2], type=0;
    socklen_t size=sizeof(type);
    if (socketpair(AF_UNIX,SOCK_STREAM,0,fd)) return 1;
    if (getsockopt(fd[0],SOL_SOCKET,SO_TYPE,&type,&size) || size!=sizeof(type) || type!=SOCK_STREAM) return 2;
    const char msg[]="local pair";
    char buf[INET6_ADDRSTRLEN];
    if (send(fd[0],msg,sizeof(msg),0)!=sizeof(msg) || shutdown(fd[0],SHUT_WR)) return 3;
    if (recv(fd[1],buf,1,MSG_PEEK)!=1 || buf[0]!='l') return 4;
    if (recv(fd[1],buf,sizeof(msg),MSG_WAITALL)!=sizeof(msg) || memcmp(msg,buf,sizeof(msg))) return 5;
    if (recv(fd[1],buf,1,0)!=0 || close(fd[0]) || close(fd[1])) return 6;
    struct in_addr ipv4;
    struct in6_addr ipv6;
    if (inet_pton(AF_INET,"192.0.2.1",&ipv4)!=1 || ntohl(ipv4.s_addr)!=0xc0000201u) return 7;
    if (!inet_ntop(AF_INET,&ipv4,buf,sizeof(buf)) || strcmp(buf,"192.0.2.1")) return 8;
    if (inet_pton(AF_INET6,"2001:db8::1",&ipv6)!=1 || ipv6.s6_addr[15]!=1) return 9;
    if (!inet_ntop(AF_INET6,&ipv6,buf,sizeof(buf)) || strcmp(buf,"2001:db8::1")) return 10;
    if (htonl(0xc0000201u)!=ipv4.s_addr || ntohs(htons(4321))!=4321) return 11;
    return 0;
}
""")
    run(*CLANG, "-D_DARWIN_C_SOURCE", unit, "-o", "socket-clang")
    expected = run("./socket-clang").stdout
    for compiler in (CC, [*CC, "-O0"]):
        run(*compiler, unit, "-o", "socket-test")
        assert run("./socket-test").stdout == expected
    print("ok   Darwin socket and resolver layouts, offline IPv4/IPv6 conversion and local socket pairs")


def terminal_headers():
    unit = source("terminal.c", r"""#include <signal.h>
#include <stddef.h>
#include <stdio.h>
#include <string.h>
#include <sys/select.h>
#include <sys/time.h>
#include <sys/resource.h>
#include <termios.h>
#include <unistd.h>
#define SHOW(t,f) printf("%zu %zu %zu\n",sizeof(t),_Alignof(t),offsetof(t,f))
int main(void) {
    SHOW(fd_set,fds_bits);
    SHOW(struct rlimit,rlim_max);
    SHOW(struct termios,c_cc);
    SHOW(struct termios,c_ispeed);
    SHOW(struct termios,c_ospeed);
    printf("%d %d %d %d %d %d %d %llu\n",SIGQUIT,SIGPIPE,SIGXCPU,RLIMIT_CPU,RLIMIT_NOFILE,
           FD_SETSIZE,NCCS,(unsigned long long)RLIM_INFINITY);
    printf("%d %d %d %d %d %d %d %d %d %d %d %d %d\n",VMIN,VTIME,IGNBRK|BRKINT|PARMRK|ISTRIP,
           INLCR|IGNCR|ICRNL|IXON,OPOST,CSIZE,PARENB,CS8,ECHO|ECHONL|ICANON|IEXTEN,
           TCSANOW,TCSADRAIN,TCSAFLUSH,(int)sizeof(speed_t));
    struct rlimit limits;
    if (getrlimit(RLIMIT_NOFILE,&limits) || limits.rlim_max<limits.rlim_cur) return 1;
    struct termios tty;
    if (tcgetattr(-1,&tty)==0 || SIG_DFL==SIG_IGN || SIG_ERR==SIG_IGN) return 2;
    fd_set set,other;
    FD_ZERO(&set);
    for (int n=0;n<FD_SETSIZE;n+=31) FD_SET(n,&set);
    FD_SET(1023,&set);
    FD_COPY(&set,&other);
    for (int n=0;n<FD_SETSIZE;n++) {
        if (!!FD_ISSET(n,&other)!=(n%31==0 || n==1023)) return 3;
        FD_CLR(n,&other);
        if (FD_ISSET(n,&other)) return 4;
    }
    int ends[2];
    if (pipe(ends) || ends[0]>=FD_SETSIZE) return 5;
    FD_ZERO(&other);
    FD_SET(ends[0],&other);
    struct timeval now={0,0};
    if (select(ends[0]+1,&other,0,0,&now)!=0 || FD_ISSET(ends[0],&other)) return 6;
    if (write(ends[1],"z",1)!=1) return 7;
    FD_SET(ends[0],&other);
    struct timespec poll={0,0};
    if (pselect(ends[0]+1,&other,0,0,&poll,0)!=1 || !FD_ISSET(ends[0],&other)) return 8;
    char c;
    if (read(ends[0],&c,1)!=1 || c!='z' || close(ends[0]) || close(ends[1])) return 9;
    return 0;
}
""")
    run(*CLANG, "-D_DARWIN_C_SOURCE", unit, "-o", "terminal-clang")
    expected = run("./terminal-clang").stdout
    for compiler in (CC, [*CC, "-O0"]):
        run(*compiler, unit, "-o", "terminal")
        assert run("./terminal").stdout == expected
    print("ok   Darwin terminal and resource layouts, fd_set bit boundaries and pipe readiness")


def platform_headers():
    unit = source("platform.c", r"""#include <TargetConditionals.h>
#include <stddef.h>
#include <stdio.h>
#include <memory.h>
#include <dirent.h>
#include <pwd.h>
#include <sys/param.h>
#include <sys/file.h>
#include <sys/ioctl.h>
#include <sys/mount.h>
#include <sys/mman.h>
#include <sys/resource.h>
#include <sys/time.h>
#include <utime.h>
#include <unistd.h>
#if !TARGET_CPU_ARM64 || !TARGET_OS_OSX || !TARGET_RT_LITTLE_ENDIAN || TARGET_OS_IPHONE
#error wrong platform
#endif
#define SHOW(t,field) printf(#t " " #field " %zu %zu\n",sizeof(struct t),offsetof(struct t,field))
int main(void) {
    SHOW(dirent,d_name);
    SHOW(dirent,d_type);
    SHOW(passwd,pw_dir);
    SHOW(passwd,pw_expire);
    SHOW(statfs,f_fsid);
    SHOW(statfs,f_mntfromname);
    SHOW(timeval,tv_usec);
    SHOW(rusage,ru_nvcsw);
    SHOW(utimbuf,modtime);
    SHOW(winsize,ws_col);
    SHOW(flock,l_type);
    printf("%u %u %u %u\n",(unsigned)FIONREAD,(unsigned)TIOCGWINSZ,MAP_ANON,MAXPATHLEN);
    DIR *dir=opendir(".");
    if (!dir) return 1;
    int found=0;
    struct dirent *it;
    while ((it=readdir(dir))!=0) if (!strcmp(it->d_name,"platform.c")) found++;
    if (closedir(dir) || found!=1) return 2;
    struct statfs fs;
    if (statfs(".",&fs) || !fs.f_bsize || !fs.f_fstypename[0]) return 3;
    struct timeval now;
    struct rusage ru;
    if (gettimeofday(&now,0) || getrusage(RUSAGE_SELF,&ru) || !now.tv_sec) return 4;
    unsigned char *b=mmap(0,16384,PROT_READ|PROT_WRITE,MAP_ANON|MAP_PRIVATE,-1,0);
    if (b==MAP_FAILED || b[4096]) return 5;
    b[16383]=173;
    if (mprotect(b,16384,PROT_READ) || b[16383]!=173 || munmap(b,16384)) return 6;
    return 0;
}
""")
    run(*CC, unit, "-o", "platform")
    run(*CLANG, "-D_DARWIN_C_SOURCE", unit, "-o", "platform_ref")
    assert run("./platform").stdout == run("./platform_ref").stdout
    print("ok   Darwin filesystem, memory and time APIs and SDK struct layouts")


def pointer_sentinels():
    unit = source("sentinels.c", r"""#include <stdint.h>
#include <stddef.h>
typedef void (*Release)(void *);
static void *all = (void *)-1;
static const void *tag = (void *)0x123456789ABCDEF0ULL;
static Release marker = (Release)-1;
static int *table[] = {(int *)1, (int *)(1ULL<<32), (int *)(1u<<31), 0};
static int same(unsigned x, int y, signed char z) {
    if ((uintptr_t)(void *)x != 0x80000000ULL) return 1;
    if ((uintptr_t)(void *)y != UINTPTR_MAX) return 2;
    if ((intptr_t)(int *)z != -127) return 3;
    if ((int *)(x-x) != NULL || (int *)(y=0) || y) return 4;
    int count = 0;
    void *p = (void *)(++count, count + 7);
    if (count != 1 || (uintptr_t)p != 8) return 5;
    Release copy = (Release)(long)-1;
    return copy != marker || !copy;
}
int main(void) {
    if (same(1u<<31,-1,-127)) return 10;
    if ((uintptr_t)all != UINTPTR_MAX || (uintptr_t)tag != 0x123456789ABCDEF0ULL) return 11;
    if ((uintptr_t)table[0] != 1 || (uintptr_t)table[1] != 1ULL<<32) return 12;
    if ((uintptr_t)table[2] != 1u<<31 || table[3]) return 13;
    return sizeof((void *)1) != sizeof(uintptr_t) || (void *)(0,0) != NULL;
}
""")
    for cc in (CC, CLANG):
        run(*cc, unit, "-o", "sentinels")
        run("./sentinels")

    # Inspect the complete Darwin slot, including the upper four bytes.
    # A pointer-sized value should not leave stale bits above a later int.
    slots = source("slot.c", r"""#include <stdarg.h>
#include <string.h>
unsigned long bits(int tag, ...) {
    va_list ap;
    va_start(ap,tag);
    unsigned long value;
    memcpy(&value,ap,sizeof value);
    va_end(ap);
    return value;
}
int main(void) {
    unsigned long high = 0x12345678ffffffffUL;
    if (bits(1,high) != high) return 1;
    if (bits(2,0) != 0) return 2;
    if (bits(3,high) != high) return 3;
    if (bits(4,(int)high) != 0xffffffffUL) return 4;
    return bits(5,(short)-2) != 0xfffffffeUL;
}
""")
    run(*CC, slots, "-o", "slot")
    run("./slot")
    print("ok   static and runtime pointer sentinels, signed casts and variadic slot reuse")
