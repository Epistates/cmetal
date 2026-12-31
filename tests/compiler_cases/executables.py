from pathlib import Path

from .harness import CC, CLANG, ROOT, run, source


def executable_images():
    flag = "-fuse-ld=metal"
    path = Path("linked program")
    exe = "./" + path.name

    def check():
        run("codesign", "--verify", "--strict", path)
        run("xcrun", "dyld_info", "-validate_only", path)
        header = run("xcrun", "otool", "-hlv", path).stdout
        for field in ("EXECUTE", "PIE", "LC_MAIN", "LC_CODE_SIGNATURE", "LC_DYLD_CHAINED_FIXUPS",
                      "LC_DYLD_EXPORTS_TRIE", "LC_UUID", "LC_BUILD_VERSION", "/usr/lib/libSystem.B.dylib"):
            assert field in header, field
        assert "maxprot rwx" not in header and "initprot rwx" not in header
        return header

    # Nothing imported, no data segment or fixup pages.
    bare = source("standalone.c", "int main(int n,char**v){return n!=2 || v[1][0]!='Q';}\n")
    result = run(*CC, flag, "--stats", bare, "-o", path)
    assert "0 imports, 0 stubs, 0 fixup pages" in result.stderr
    check()
    run(exe, "Q")

    a = source("image first.c", r"""
#include <stdio.h>
#include <dlfcn.h>
extern int dispatch(int), replaceable(void);
extern int buffer[20000], *alias;
extern _Thread_local int current, delta;
extern int (*external_function)(const char *);
extern int hidden, visible;
extern char _mh_execute_header;
int replaceable(void) { return 73; }
static int (*const table[])(int) = {dispatch, dispatch};
static int n;
__attribute__((constructor)) static void start(void) { n = 41; puts("start"); }
__attribute__((destructor)) static void stop(void) { printf("stop %d\n", n); }
int main(int argc, char **argv) {
    if (argc != 3 || argv[2][0] != 'b' || buffer[19999] || alias != buffer + 19999) return 1;
    if (dlsym(RTLD_DEFAULT, "hidden") || dlsym(RTLD_DEFAULT, "visible") != &visible) return 2;
    if (dlsym(RTLD_DEFAULT, "_mh_execute_header") != &_mh_execute_header) return 3;
    if (current != 11 || delta || !external_function || external_function != puts) return 4;
    delta = 7;
    *alias = 9;
    external_function("callback");
    n += table[argc & 1](hidden);
    printf("%d %d %d %d\n", n, current, delta, replaceable());
    return 0;
}
""")
    b = source("image second.c", r"""
#include <stdio.h>
int buffer[20000];
int *alias = &buffer[19999];
int visible = 3;
__attribute__((visibility("hidden"))) int hidden = 2;
_Thread_local int current = 11, delta;
int (*external_function)(const char *) = puts;
__attribute__((weak)) int replaceable(void){ return 1; }
int dispatch(int k){ current += delta; return buffer[19999] + k + current + visible; }
""")
    run(*CLANG, "-std=c11", a, b, "-o", "image-clang")
    expected = run("./image-clang", "a", "b").stdout
    assert expected == "start\ncallback\n73 18 7 73\nstop 73\n", expected
    for level in ("-O0", "-O1", "-O2"):
        flags = [flag, "--stats", "-std=c11", level, "-lm", "-ldl", "-lpthread"]
        result = run(*CC, *flags, "--batch-size", "1", a, b, "-o", path)
        assert "partial link | 2 objects" in result.stderr and "executable |" in result.stderr
        assert run(exe, "a", "b").stdout == expected
        header = check()
        assert all(name in header for name in ("__got", "__stubs", "__mod_init_func", "__thread_vars"))
        exports = run("xcrun", "dyld_info", "-exports", path).stdout
        assert all(name in exports for name in ("__mh_execute_header", "_visible", "_current", "_dispatch"))
        assert "_hidden" not in exports
        before = path.read_bytes()
        run(*CC, *flags, "--batch-size", "2", a, b, "-o", path)
        assert path.read_bytes() == before
    result = run(*CC, flag, "-O2", ROOT / "tests/thread_local.c", "-o", path)
    assert run(exe).stdout == "24 workers passed\n"
    old = path.read_bytes()

    missing = source("undefined.c", "int needed(void); int main(void){return needed();}\n")
    absent = source("no-entry.c", "int exported(void){return 2;}\n")
    run(*CC, "-c", bare, "-o", "image-other.o")
    for diagnostic, args in (
        ("undefined symbol _needed", [missing]),
        ("entry point _main", [absent]),
        ("duplicate symbol _main", [bare, bare]),
        ("does not support -g", ["-g", bare]),
        ("requires an executable link", [bare, "image-other.o"]),
        ("requires an executable link", ["-c", bare]),
        ("requires an executable link", ["-dynamiclib", bare]),
        ("requires an executable link", ["-r", bare]),
        ("requires an executable link", ["-Wl,-no_fixup_chains", bare]),
        ("unsupported Metal linker option", ["-lunknown", bare]),
        ("unsupported Metal linker framework", ["-framework", "Unknown", bare]),
    ):
        result = run(*CC, flag, *args, "-o", path, fails=True)
        assert diagnostic in result.stderr, (diagnostic, result.stderr)
        assert path.read_bytes() == old
    print("ok   signed executable images, imports, hidden symbols, constructors, TLS and staged errors")


def executable_tables():
    # Several pages of rebases, exported-name prefix splits, exact prefix
    # terminals and offsets requiring multi-byte ULEBs in dyld's trie.
    names = ["item", "item0", "item000", "item0000tail", "_mh", "_mh_execute_header_end"]
    names += [f"item{i:04d}" for i in range(4096)]
    count = len(names)
    parts = []
    for k in range(0, count, 64):
        text = "".join(f"int {name} = {i + 1};\n" for i, name in enumerate(names[k:k + 64], k))
        parts.append(source(f"exports{k}.c", text))
    top = source("image-tables.c", r"""
#include <stdio.h>
#include <dlfcn.h>
""" + "".join(f"extern int {name};\n" for name in names) + """
static int *addr[] = {""" + ",\n".join("&" + name for name in names) + """};
static const char *labels[] = {""" + ",\n".join('"' + name + '"' for name in names) + r"""};
int main(void) {
    unsigned count = sizeof addr / sizeof addr[0];
    for (unsigned i = 0; i < count; ++i)
        if (*addr[i] != i + 1 || dlsym(RTLD_DEFAULT,labels[i]) != addr[i]) return 1;
    printf("%u\n", count);
    return 0;
}
""")
    path = Path("image-tables")
    cmd = [*CC, "-O2", "-fuse-ld=metal", "-o", path, top, *parts]
    run(*cmd, "--batch-size", "9")
    assert run("./image-tables").stdout == f"{count}\n"
    run("xcrun", "dyld_info", "-validate_only", path)
    exports = run("xcrun", "dyld_info", "-exports", path).stdout.splitlines()
    assert sorted(line.split()[1] for line in exports if line.lstrip().startswith("0x")) == \
        sorted(["_" + name for name in names] + ["_main", "__mh_execute_header"])
    before = path.read_bytes()
    run(*cmd, "--batch-size", "128")
    assert path.read_bytes() == before
    print(f"ok   {count} dynamic symbol lookups, {2*count} chained pointers and stable signed bytes")
