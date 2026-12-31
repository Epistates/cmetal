import os
import random
from pathlib import Path

from .harness import CC, CLANG, ROOT, run, source


def native_driver():
    for folder in ("pack a", "pack b"):
        Path(folder).mkdir()
    a = source("pack a/same.c", "int alpha(int n){return n*2;}\n")
    b = source("pack b/same.c", "int alpha(int); int beta(int n){return 2 + alpha(n);}\n")
    main = source("run package.c", """int beta(int); int tail(void);
        void *CFStringCreateWithCString(void *, const char *, unsigned);
        long CFStringGetLength(const void *); void CFRelease(const void *);
        int main(void) {
            void *s = CFStringCreateWithCString(0, "Mac", 0x08000100);
            long n = CFStringGetLength(s);
            CFRelease(s);
            return beta(tail()) != 42 || n != 3;
        }""")
    tail = source("last.c", "int tail(void){return 20;}\n")
    out = Path("obj dir/sub")
    lib = out / "libpaired.a"
    run(*CC, "--outdir", out, "--batch-size", "1", "-MMD", a, b, main)
    left, right = (out / f"000{i}_same.o" for i in range(2))
    obj = out / "run package.o"
    assert all(p.exists() and p.with_suffix(".d").exists() for p in (left, right, obj))
    run(*CLANG, "-c", tail)
    run(*CC, "--emit-archive", lib, "-MMD", "-MP", a, b)
    first = lib.read_bytes()
    assert first.startswith(b"!<arch>\n")
    assert set(run("xcrun", "ar", "t", lib).stdout.splitlines()) >= {left.name, right.name}
    assert run("xcrun", "nm", "-gjU", lib).stdout.split().count("_beta") == 1
    run(*CC, "--batch-size", "1", "--emit-archive", lib, a, b)
    assert lib.read_bytes() == first
    run(CC[0], "--emit-archive", lib, left, right)
    assert lib.read_bytes() == first

    # Exercise pure relinking, mixed sources and objects, the library search
    # path, explicit archives and a real Apple framework. Spaces stay literal.
    framework = ["-framework", "CoreFoundation"]
    for args in ([CC[0], obj, "last.o", lib],
                 [*CC, main, "-L", out, "-lpaired", "last.o"],
                 [*CC, obj, tail, "-L" + str(out), "-l", "paired"],
                 [*CC, main, left, right, "last.o"]):
        run(*args, *framework, "-o", "paired app")
        run("./paired app")

    # A failed link/compile or a header found in a later batch must leave
    # every previous output intact, even through a hard link.
    executable = Path("paired app").read_bytes()
    old = source("preserved.d", "keep\n")
    run(*CC, obj, "-MMD", "-MF", old, "-o", "paired app", fails=True)
    assert Path("paired app").read_bytes() == executable and old.read_text() == "keep\n"
    good = source("older.c", "int old(void){return 1;}")
    saved = source("older.o", "#define MARK 4\n")
    os.link(saved, "readLater.h")
    later = source("later.c", '#include "readLater.h"\nint later(void){return MARK;}\n')
    failure = run(*CC, "-c", "--batch-size", "1", good, later, fails=True)
    assert "overwrite input" in failure.stderr and saved.read_text() == "#define MARK 4\n"
    later.write_text("int later(void){return typo;}\n")
    run(*CC, "-c", "--batch-size", "1", good, later, fails=True)
    assert saved.read_text() == "#define MARK 4\n"
    assert not Path("later.o").exists() and not list(out.glob(".metalc.*"))
    for args in ([obj, "-o", obj], [main, lib, "-o", lib], ["-c", lib],
                 ["--outdir", out, main, "-o", obj], ["--emit-archive", lib, "-lz", main],
                 ["--emit-archive", lib, lib], ["-framework", "-o", main]):
        assert run(*CC, *args, fails=True).stderr
    assert lib.read_bytes() == first
    listing = source("inputs with spaces.txt", f"{obj}\r\n\nlast.o\r\n{lib}")
    run(CC[0], "@" + str(listing), *framework, "-o", "from-list")
    run("./from-list")
    run(CC[0], "@" + str(listing), *framework, "-o", listing, fails=True)
    assert listing.read_text().endswith(str(lib))
    group = [source(f"member {i}.c", f"int member{i}(void){{return {i};}}") for i in range(68)]
    group.append(source("listmain.c", "int member0(void);int member67(void);"
                        "int main(void){return member0()+member67()!=67;}"))
    listing.write_text("\n".join(map(str, group)))
    run(*CC, "@" + str(listing), "-MMD", "-o", "from-list")
    run("./from-list")
    assert r"inputs\ with\ spaces.txt" in Path("from-list.d").read_text()
    listing.write_bytes(b"a\0b\n")
    assert "embedded NUL" in run(*CC, "@" + str(listing), fails=True).stderr
    print("ok   ordered native links, Apple framework, deterministic archives and cross-batch output safety")


def dynamic_links():
    folder = Path("relocatable")
    libs = folder / "Shared Libraries"
    libs.mkdir(parents=True)
    common = source("common.c", """#if __PIC__ != 2 || __pic__ != 2 || !__DYNAMIC__
#error wrong Apple target
#endif
int counter = 4;
int advance(int n) { return counter += n; }
int (*op)(int) = advance;
""")
    layer = source("layer.c", """extern int counter;
extern int (*op)(int);
int *share = &counter;
int wrap(int v) { int a = op(v); return a + *share * 2; }
""")
    client = source("dynamic.c", """int wrap(int);
extern int counter, *share;
int advance(int);
int main(void) {
    if (counter != 4 || &counter != share || wrap(3) != 21) return 1;
    if (counter != 7 || advance(4) != 11) return 2;
    return *share != 11;
}
""")
    base = libs / "libcommon.dylib"
    wrapper = libs / "liblayer.dylib"
    app = folder / "client"
    run(*CC, "-g", "-fPIC", "-dynamiclib", "-install_name", "@rpath/libcommon.dylib",
        "-current_version", "4.5.6", "-compatibility_version", "3.1", common, "-o", base)
    info = run("xcrun", "otool", "-L", base).stdout
    assert "@rpath/libcommon.dylib (compatibility version 3.1.0, current version 4.5.6)" in info, info
    run("xcrun", "dwarfdump", "--verify", str(base) + ".dSYM")
    run(*CC, "-shared", "-Wl,-install_name,@rpath/liblayer.dylib,-rpath,@loader_path",
        layer, base, "-o", wrapper)
    info = run("xcrun", "otool", "-L", wrapper).stdout
    assert "@rpath/liblayer.dylib" in info and "@rpath/libcommon.dylib" in info, info
    assert "path @loader_path " in run("xcrun", "otool", "-l", wrapper).stdout
    args = [client, "-L", libs, "-llayer", "-lcommon", "-rpath", "@executable_path/Shared Libraries"]
    run(*CC, *args, "-o", app)
    run(*CLANG, *args, "-o", folder / "other")
    info = run("xcrun", "otool", "-L", app).stdout
    assert all(f"@rpath/{path.name}" in info for path in (base, wrapper)), info
    moved = folder.rename("relocated app")
    run(moved / "client")
    run(moved / "other")

    # A pure relink uses the published name by default. Test the
    # reverse direction with data imports from a Clang-built library.
    run(*CLANG, "-mmacosx-version-min=13.0", "-fpic", "-c", common)
    native = Path("lib common.dylib").resolve()
    run(CC[0], "-dynamiclib", "common.o", "-o", native)
    assert run("xcrun", "otool", "-D", native).stdout.splitlines()[1] == str(native)
    run(*CLANG, "-mmacosx-version-min=13.0", "-dynamiclib", layer, native, "-o", "liblayer.dylib")
    run(*CC, "-fpic", client, "liblayer.dylib", native, "-o", "mixed")
    run("./mixed")

    # The bundle imports a function provided by the executable. Loading
    # and unloading it exercises both the resolver and the arm64 ABI.
    host = source("host.c", """#include <dlfcn.h>
#include <stdio.h>
int provided(int v) {return v+2;}
int main(int argc, char **argv) {
    void *h = dlopen(argv[1], RTLD_NOW | RTLD_LOCAL);
    if (!h) { puts(dlerror()); return 1; }
    int (*fn)(int) = (int (*)(int))dlsym(h,"process");
    if (!fn || fn(5) != 14) return 2;
    return dlclose(h) != 0;
}
""")
    plugin = source("plugin.c", "int provided(int); int process(int v){return 2 * provided(v);}\n")
    run(*CC, "-std=gnu99", host, "-o", "tool host")
    bundle = Path("helper.bundle")
    run(*CC, "-bundle", "-bundle_loader", "tool host", plugin, "-o", bundle, "-MD")
    assert Path("helper.d").read_text() == "helper.bundle: plugin.c tool\\ host\n"
    run("./tool host", "./helper.bundle")
    old = bundle.read_bytes()
    for flags in (["-bundle"], ["-bundle", "-dynamiclib"], ["-bundle_loader", "tool host"],
                  ["-dynamiclib", "-c"], ["-E", "-rpath", "here"], ["-install_name", "lib.dylib"],
                  ["-dynamiclib", "-current_version", "1.256"], ["-dynamiclib", "-current_version", "0"],
                  ["-dynamiclib", "-compatibility_version", "2.3.4.5"], ["-rpath", "-o"],
                  ["-dynamiclib", "-install_name", "x", "-install_name", "y"],
                  ["-Wl,-rpath,"], ["-Wl,-unknown,name"], ["-Wl,-rpath,a,-o,out"]):
        assert run(*CC, *flags, plugin, "-o", bundle, fails=True).stderr
        assert bundle.read_bytes() == old
    original = Path("tool host").read_bytes()
    run(*CC, "-bundle", "-bundle_loader", "tool host", plugin, "-o", "tool host", fails=True)
    assert Path("tool host").read_bytes() == original
    print("ok   relocatable macOS dylibs, versions, data imports, bundle loader and Clang clients")


def symbol_visibility():
    # Visibility comes from a prior declaration, an explicit definition,
    # or the driver default. None of these make an external name static.
    source("api.h", """#pragma once
#define PUBLIC __attribute__((visibility("default")))
#define PRIVATE __attribute__((__visibility__("hidden")))
PUBLIC int api(int);
PUBLIC extern int *accessor;
PRIVATE int inner(int);
extern int hidden_data PRIVATE;
""")
    left = source("left.c", """#include "api.h"
int hidden_data = 11;
int inner(int x) { return x + hidden_data; }
int other(int v) { return 4*v; }
int *accessor = &hidden_data;
__attribute__((weak, visibility("hidden"))) int unused_flag = 3;
""")
    right = source("right.c", """#include "api.h"
int other(int);
int api(int n) { return inner(n) + other(n) + hidden_data; }
""")
    # Default visibility on the API overrides the command line. The
    # same header also provides exact relocation modes for imports.
    for flag, private in (("default", False), ("hidden", True)):
        flags = ["-fvisibility=hidden", "-fvisibility=" + flag]
        for name, cc in (("native", CLANG), ("generated", CC)):
            obj = Path(f"left-{name}.o")
            target = ["-mmacosx-version-min=13.0"] if cc == CLANG else []
            run(*cc, *target, *flags, "-c", left, "-o", obj)
            info = run("xcrun", "nm", "-m", obj).stdout
            for symbol in ("inner", "hidden_data", "unused_flag", "other", "accessor"):
                line = next(line for line in info.splitlines() if line.endswith(" _" + symbol))
                hidden = private if symbol == "other" else symbol != "accessor"
                assert ("private external" in line) == hidden, line
        run(*CC, *flags, "-c", right)
        relocs = run("xcrun", "otool", "-rv", "right.o").stdout
        data = [s for s in relocs.splitlines() if s.endswith("_hidden_data")]
        assert data and "PAGE21" in "".join(data) and "GOT" not in "".join(data), relocs
        for name in ("native", "generated"):
            lib = Path(f"lib{name}.dylib")
            run(CC[0], "-dynamiclib", f"left-{name}.o", "right.o", "-o", lib)
            exports = set(run("xcrun", "nm", "-gjU", lib).stdout.split())
            assert exports == {"_api", "_accessor"} | (set() if private else {"_other"}), exports
    client = source("public.c", """#include "api.h"
int main(void) {
    if (api(3) != 37) return 1;
    *accessor = 5;
    return api(2) != 20;
}
""")
    for lib in ("libnative.dylib", "libgenerated.dylib"):
        for cc in (CC, CLANG):
            run(*cc, client, lib, "-o", "public")
            run("./public")
    # Aliases and their targets can have independent export policies.
    alias = source("expose.c", """#include "api.h"
int inner(int x) {return x + 5;}
PUBLIC int api(int) __attribute__((alias("inner")));
""")
    run(*CC, "-fvisibility=hidden", "-dynamiclib", alias, "-o", "alias.dylib")
    assert run("xcrun", "nm", "-gjU", "alias.dylib").stdout.split() == ["_api"]
    print("ok   hidden and exported symbols, private external data references, aliases and mixed object files")


def image_hooks():
    src = source("hooks.c", """#include <stdio.h>
static int counter;
__attribute__((aligned(16))) int storage;
static void later(void) __attribute__((constructor));
static void end(void) __attribute__((destructor));
static void __attribute__((constructor(305))) middle(void) { putchar('B'); }
__attribute__((__destructor__(101))) static void last(void) { putchar('Z'); }
__attribute__((constructor)) static void next(void) { putchar('C'); }
__attribute__((constructor(101))) static void first(void) { putchar('A'); }
static void later(void) { putchar('D'); }
__attribute__((destructor(305), section("__TEXT,__close"))) static void finish(void) { putchar('Y'); }
__attribute__((destructor)) static void third(void) { putchar('X'); }
static void end(void) { putchar('W'); }
__attribute__((constructor(501), destructor(201))) static void both(void) { putchar('0' + ++counter); }
int query(void) {return counter;}
""")
    app = source("live.c", """#include <stdio.h>
int query(void);
int main(void) { putchar('*'); return query() != 1; }
""")
    host = source("open.c", """#include <stdio.h>
#include <dlfcn.h>
int main(int argc, char **argv) {
    putchar('[');
    void *h = dlopen(argv[1], RTLD_NOW | RTLD_LOCAL);
    if (!h) { puts(dlerror()); return 1; }
    putchar('*');
    if (dlclose(h)) return 2;
    putchar(']');
    return 0;
}
""")
    run(*CC, host, "-o", "open-image")
    expected = "AB1CD*WXY2Z"
    for args in (CLANG, CC + ["-g", "-O1"], CC + ["-O0"]):
        run(*args, "-c", src)
        if args[-1] == "-O1":
            run("xcrun", "dwarfdump", "--verify", "hooks.o")
            info = run("xcrun", "otool", "-rv", "hooks.o").stdout
            assert "(__DATA,__mod_init_func) 10 entries" in info, info
            assert info.count("___cxa_atexit") == 5 and info.count("___dso_handle") == 10, info
        run(*args, "hooks.o", app, "-o", "hooks")
        assert run("./hooks").stdout == expected
        run(*CLANG, "-Wl,-dead_strip", "hooks.o", app, "-o", "stripped-hooks")
        assert run("./stripped-hooks").stdout == expected
        run(*args, "-dynamiclib", "hooks.o", "-o", "libhooks.dylib")
        assert run("./open-image", "./libhooks.dylib").stdout == "[" + expected + "]"

    # Many equal priorities, prototypes in reverse order and a mix of
    # private constructors and finalizers. Check the full ordered trace.
    count = 257
    rng = random.Random(381)
    priority = [rng.choice([101, 102, 5001, 65535, rng.randint(101, 65535)]) for _ in range(count)]
    pieces = ["int printf(const char *, ...);"]
    for k in reversed(range(count)):
        pieces.append(f"static void h{k}(void) __attribute__((constructor({priority[k]}),"
                      f"destructor({priority[k]})));")
    for k in range(count):
        pieces.append(f'static void h{k}(void) {{ printf("%d ", {k}); }}')
    pieces.append('int main(void){printf("-1 ");return 0;}')
    unit = source("order.c", "\n".join(pieces))
    order = sorted(range(count), key=priority.__getitem__)
    run(*CC, "--repeat", "2", "-O1", unit, "-o", "ordered")
    assert list(map(int, run("./ordered").stdout.split())) == order + [-1] + order[::-1]
    print("ok   Mach-O startup and shutdown, 514 ordered registrations, dead stripping and dlclose")


def c11_threads():
    # Xcode ships pthreads but no threads.h. Compile the same adapters over
    # the SDK's declarations to check Darwin layouts independently.
    include = Path("thread-sdk")
    include.mkdir()
    raw = (ROOT / "src/thread_headers.h").read_text()
    source(include / "threads.h", raw.split('R"c(', 1)[1].split(')c";', 1)[0])
    fixture = ROOT / "tests/threads.c"
    sdk = [*CLANG, "-std=c11", "-O2", "-I", include]
    run(*sdk, fixture, "-o", "thread-clang")
    expected = run("./thread-clang").stdout
    assert expected == "48 workers, 14400 increments, 192 destructor calls\n"
    for opt in ("-O0", "-O1", "-O2"):
        for link in ([], ["-fuse-ld=metal"]):
            run(*CC, "-std=c11", opt, *link, fixture, "-o", "thread-c")
            assert run("./thread-c").stdout == expected

    source("thread-api.h", r"""
#pragma once
#include <time.h>
#include <threads.h>
#include <threads.h>
#ifdef __METALC__
# if defined(__STDC_NO_THREADS__) || !__has_include(<threads.h>)
#  error threads should be available
# endif
#endif
typedef struct { mtx_t m; cnd_t changed; once_flag once; tss_t key; thrd_t id; int step; } Shared;
extern Shared common;
extern thread_local int slot;
int start(void *);
""")
    worker = source("thread-worker.c", r"""
#include "thread-api.h"
static void init(void) { common.step = 1; }
int start(void *p) {
    Shared *s = p;
    if (slot != 15 || tss_get(s->key) || tss_set(s->key, &slot)) return 1;
    slot = 22;
    struct timespec ts;
    if (timespec_get(&ts, TIME_UTC) != TIME_UTC) return 2;
    ts.tv_sec += 60;
    if (mtx_timedlock(&s->m, &ts)) return 3;
    if (!thrd_equal(s->id, thrd_current())) return 4;
    call_once(&s->once, init);
    s->step += *(int *)tss_get(s->key);
    cnd_signal(&s->changed);
    mtx_unlock(&s->m);
    return -1;
}
""")
    main = source("thread-main.c", r"""
#include "thread-api.h"
Shared common = {.once=ONCE_FLAG_INIT};
thread_local int slot = 15;
static void wrong(void) { common.step = -1; }
int main(void) {
    Shared *s = &common;
    slot = 38;
    int result;
    if (tss_create(&s->key, 0) || cnd_init(&s->changed) || mtx_init(&s->m, mtx_timed)) return 5;
    if (mtx_lock(&s->m) || thrd_create(&s->id, start, s)) return 6;
    while (!s->step) if (cnd_wait(&s->changed, &s->m)) return 7;
    if (mtx_unlock(&s->m) || thrd_join(s->id, &result)) return 8;
    call_once(&s->once, wrong);
    mtx_destroy(&s->m);
    cnd_destroy(&s->changed);
    tss_delete(s->key);
    return s->step != 23 || slot != 38 || result != -1;
}
""")
    for stem, path in (("thread-worker", worker), ("thread-main", main)):
        run(*sdk, "-c", path, "-o", stem + "-sdk.o")
        run(*CC, "-std=c17", "-O2", "-c", path, "-o", stem + "-metal.o")
    for driver in ("sdk", "metal"):
        for callback in ("sdk", "metal"):
            run(*CLANG, f"thread-main-{driver}.o", f"thread-worker-{callback}.o", "-o", "mixed-threads")
            run("./mixed-threads")
    run(*CC, "-std=gnu11", "-fuse-ld=metal", main, worker, "-o", "linked-threads")
    run("./linked-threads")
    print("ok   C11 threads, mutex and condition timeouts, recursive locks, destructor iterations and mixed objects")


def thread_local_objects():
    src = ROOT / "tests/thread_local.c"
    for tool in (CLANG, CC + ["-O0"], CC + ["-O1", "-g", "--repeat", "2"]):
        run(*tool, "-c", src, "-o", "thread.o")
        symbols = run("xcrun", "nm", "-nm", "thread.o").stdout
        assert "(__DATA,__thread_vars) external _number" in symbols, symbols
        assert "(__DATA,__thread_vars) external _zero" in symbols, symbols
        assert "(__DATA,__thread_vars) private external _hidden" in symbols, symbols
        assert "(__DATA,__thread_data)" in symbols and "(__DATA,__thread_bss)" in symbols
        info = run("xcrun", "otool", "-rv", "thread.o").stdout
        assert info.count("TLVLDP ") == info.count("TLVLDPOF") > 5, info
        assert "(__DATA,__thread_vars) 24 entries" in info and info.count("__tlv_bootstrap") == 12, info
        if "-g" in tool:
            run("xcrun", "dwarfdump", "--verify", "thread.o")
        run(*CLANG, "-Wl,-dead_strip", "thread.o", "-o", "threads")
        assert run("./threads").stdout == "24 workers passed\n"

    # Imported TLS has no local template or bootstrap symbol. Exercise
    # each kind of template on its own and the driver's dylib path.
    provider = source("tlv-data.c", """_Thread_local int data[3] = { 12, 3, 91 };
int *first(void) { return data; }
""")
    app = source("tlv-app.c", """extern __thread int data[3];
int *first(void);
int next(void);
int main(void) {
    if (&data[1] != first()+1 || data[1]++ != 3 || next() != 4) return 1;
    return next() != 8;
}
""")
    counter = source("tlv-zero.c", """static _Thread_local int count;
int next(void) { extern _Thread_local int data[3]; return count += data[1]; }
""")
    for name, tool in (("mc", CC + ["-O1"]), ("cc", CLANG)):
        for src in (provider, app, counter):
            obj = f"{name}-{src.stem}.o"
            run(*tool, "-c", src, "-o", obj)
            if src == app:
                table = run("xcrun", "nm", "-m", obj).stdout
                assert "__thread_" not in table and "__tlv_bootstrap" not in table, table
        run(*tool, "-dynamiclib", name + "-tlv-data.o", "-o", Path(name + "-tlv.dylib").resolve())
    for a, b in (("mc", "cc"), ("cc", "mc"), ("mc", "mc")):
        run(*CC, a + "-tlv-app.o", b + "-tlv-zero.o", b + "-tlv.dylib", "-o", "tlv-app")
        run("./tlv-app")
    # Move the storage words and alignment through every chunk offset.
    forms = ("__attribute__((aligned(16))) _Thread_local static",
             "static __attribute__((aligned(16))) _Thread_local",
             "_Thread_local __attribute__((aligned(16))) static",
             "_Alignas(16) static _Thread_local", "static _Thread_local _Alignas(16)",
             "static _Alignas(16) _Thread_local")
    unit = ""
    for k in range(128):
        unit += f"int align{k}(void) {{"
        unit += " " * ((k - len(unit)) % 128) + forms[k % len(forms)]
        unit += f" int v = {k}; return ++v + ((unsigned long)&v & 15); }}\n"
    checks = " + ".join(f"align{k}()" for k in range(128))
    unit += f"int main(void) {{ return {checks} != {sum(range(1, 129))}; }}\n"
    alignment = source("tlv-align.c", unit)
    for tool in (CLANG, CC + ["-O1"]):
        run(*tool, "-c", alignment)
        symbols = run("xcrun", "nm", "-nm", "tlv-align.o").stdout
        assert symbols.count("(__DATA,__thread_vars) non-external _") == 128, symbols[-600:]
        run(*tool, "tlv-align.o", "-o", "aligned-tlv")
        run("./aligned-tlv")

    # Odd counts exercise the padding before a 16-byte template.
    lines = ["_Alignas(16) _Thread_local int wide = 1;"]
    calls = []
    for k in range(256):
        init = f" = {k}" if k % 2 else ""
        lines.append(f"_Thread_local int v{k}{init};")
        lines.append(f"static int get{k}(void) {{ return ++v{k}; }}")
        calls.append(f"get{k}()")
    pieces = [" + ".join(calls[i:i+16]) for i in range(0, len(calls), 16)]
    lines.append("int main(void) { return wide + " + " + ".join(pieces) + f" != {1 + 256 + 128**2}; }}")
    many = source("many-tlv.c", "\n".join(lines))
    run(*CC, "-O1", "--repeat", "2", many, "-o", "many-tlv")
    run("./many-tlv")
    print("ok   Darwin thread-local storage, 24 workers, mixed dylibs, 128 offsets and 257 descriptors")


def shared_runtime_imports():
    code = source("register.c", r"""#include <stdio.h>
#include <complex.h>
extern void *__dso_handle;
extern void *_tlv_bootstrap(void *);
_Thread_local int code = 19;
void *(*bootstrap)(void *) = _tlv_bootstrap;
int subscribe(void (*)(void *), void *, void *) __asm__("___cxa_atexit");
double _Complex multiply(double,double,double,double) __asm__("___muldc3");
static char letter = 'A';
static void via_pointer(void *ptr) { putchar(*(char *)ptr); }
static void __attribute__((destructor)) done(void) { putchar('B'); }
int main(void) {
    if (!bootstrap || code++ != 19) return 1;
    double _Complex product = multiply(1,2,3,4);
    double _Complex a = 1 + 2*I, b = 3 + 4*I;
    if (product != a*b || creal(product) != -5 || cimag(product) != 10) return 1;
    return subscribe(via_pointer, &letter, &__dso_handle);
}
""")
    run(*CC, "-g", "--repeat", "2", "-c", code)
    names = run("xcrun", "nm", "-ju", "register.o").stdout.split()
    for name in ("___muldc3", "___cxa_atexit", "___dso_handle", "__tlv_bootstrap"):
        assert names.count(name) == 1, names
    run(*CC, "register.o", "-o", "registered")
    assert run("./registered").stdout == "AB"
    print("ok   explicit and implicit references share compiler-rt and C runtime imports")
