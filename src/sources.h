#pragma once

#include <algorithm>
#include <filesystem>
#include <fstream>
#include <map>
#include <stdexcept>
#include <string>
#include <string_view>
#include <vector>
#include "preprocess.h"
#include "diagnostics.h"
#include "integer_headers.h"
#include "atomic_headers.h"
#include "real_headers.h"
#include "system_headers.h"
#include "thread_headers.h"
#include "darwin_headers.h"
#include "neon_headers.h"

namespace mc {
inline constexpr size_t MaxStoreBytes = 32u << 20;
namespace fs = std::filesystem;

// Only input failures can be retried as individual in-memory compilations.
// Device, resource allocation and verification failures abort the request.
struct SourceError : std::runtime_error { using std::runtime_error::runtime_error; };

inline std::string readSource(const fs::path &path) {
    std::ifstream file(path, std::ios::binary | std::ios::ate);
    if (!file) throw SourceError("cannot read " + path.string());
    auto length = file.tellg();
    if (length < 0 || length > std::streamoff(MaxSource))
        throw SourceError("expected a regular file of at most 16 MiB: " + path.string());
    std::string s(size_t(length), '\0');
    file.seekg(0);
    if (!file.read(s.data(), length)) throw SourceError("failed reading " + path.string());
    return s;
}

struct Op;
struct CompilerInput {
    std::string_view text;
    uint offset = None; // byte offset in the current Metal preprocessing buffer
    const std::vector<Op> *imports = nullptr;
    uint importCount = 0;
    size_t size() const { return text.size(); }
};

// Metal keeps its last output group alive until the next preprocess call.
// Earlier groups and the independent CPU path own their bytes and maps.
// Construct views on demand so moving a short string cannot invalidate one.
struct Prepared {
    Diagnostic diag = {};
    std::vector<uint> included;
    std::vector<pp::LineControl> controls;
    std::string lineNames;
    std::string saved;
    std::vector<uint> savedOrigins;
    CompilerInput shared;
    const uint *sharedOrigins = nullptr;

    CompilerInput input() const { return sharedOrigins ? shared : CompilerInput{saved}; }
    const uint *origins() const { return sharedOrigins ? sharedOrigins : savedOrigins.data(); }
    uint origin(uint pos) const {
        if (diag.error || pos > input().size()) throw std::runtime_error("invalid diagnostic offset");
        return origins()[pos];
    }
    void saveControls(const pp::State &state) {
        if (!state.controlCount) return;
        if (state.controlCount > pp::MaxLineControls || state.nameBytes > pp::MaxLineNames)
            throw std::runtime_error("invalid line control table");
        controls.assign(state.controls, state.controls + state.controlCount);
        lineNames.assign(reinterpret_cast<const char *>(state.lineNames), state.nameBytes);
    }
    std::string filename(pp::LineControl c) const {
        return lineNames.substr(c.name.begin, c.name.end - c.name.begin);
    }
    bool same(const Prepared &other) const {
        if (diag.error != other.diag.error || diag.pos != other.diag.pos ||
            controls.size() != other.controls.size() || lineNames != other.lineNames) return false;
        for (size_t i = 0; i < controls.size(); ++i) {
            auto a = controls[i], b = other.controls[i];
            if (a.output != b.output || a.anchor != b.anchor || a.line != b.line ||
                a.name.begin != b.name.begin || a.name.end != b.name.end) return false;
        }
        return diag.error || (included == other.included && input().text == other.input().text &&
                              std::equal(origins(), origins() + input().size() + 1, other.origins()));
    }
};

// File IDs and offsets are stable for a batch, even as new headers arrive.
// The host performs file I/O only for includes requested by an active GPU branch.
class SourceStore {
    std::map<fs::path, uint> ids, probes;
    std::map<fs::path, uint> virtualRoots;
    struct CheckedFile { fs::path path; bool system; uint loaded; };
    std::vector<CheckedFile> checked;
    std::map<std::pair<fs::path, bool>, uint> quoteContexts;
    std::vector<fs::path> paths;
    std::vector<bool> system;
    const std::vector<fs::path> &directories, &systemDirs, &embedDirs;
    // Each built-in has a stable source ID for #pragma once and diagnostics.
    // Pass the declarations through the same type and ABI checks as user C.
    struct Header {
        const char *name, *source;
        uint id = None;
        const char *(*generate)() = nullptr;
    };
    std::vector<Header> builtins = {
        {"TargetConditionals.h", platformHeader},
        {"arm_neon.h", nullptr, None, neonHeader},
        {"arpa/inet.h", inetHeader},
        {"assert.h", assertHeader},
        {"ctype.h", ctypeHeader},
        {"dirent.h", direntHeader},
        {"dispatch/dispatch.h", dispatchHeader},
        {"dlfcn.h", dynamicHeader},
        {"errno.h", errnoHeader},
        {"fcntl.h", fcntlHeader},
        {"complex.h", complexHeader},
        {"float.h", floatHeader},
        {"glob.h", globHeader},
        {"Hypervisor/Hypervisor.h", hypervisorHeader},
        {"inttypes.h", inttypesHeader()},
        {"libkern/OSCacheControl.h", cacheControlHeader},
        {"limits.h", limitsHeader},
        {"locale.h", localeHeader},
        {"mach/mach_time.h", machTimeHeader},
        {"math.h", mathHeader},
        {"memory.h", "#include <string.h>\n"},
        {"netdb.h", netdbHeader},
        {"netinet/in.h", netinetHeader},
        {"objc/message.h", objcMessageHeader},
        {"objc/objc.h", objcHeader},
        {"objc/runtime.h", objcRuntimeHeader},
        {"pthread.h", pthreadHeader},
        {"pwd.h", pwdHeader},
        {"setjmp.h", setjmpHeader},
        {"signal.h", signalHeader},
        {"sys/file.h", fileHeader},
        {"sys/ioctl.h", ioctlHeader},
        {"sys/mman.h", mmapHeader},
        {"sys/mount.h", mountHeader},
        {"sys/param.h", "#pragma once\n#include <sys/types.h>\n#define MAXPATHLEN 1024\n#define MAXHOSTNAMELEN 256\n"},
        {"sys/resource.h", usageHeader},
        {"sys/select.h", selectHeader},
        {"sys/socket.h", socketHeader},
        {"sys/stat.h", statHeader},
        {"sys/sysctl.h", sysctlHeader},
        {"sys/time.h", timevalHeader},
        {"sys/termios.h", termiosHeader},
        {"sys/types.h", sysTypesHeader},
        {"sys/ucontext.h", contextHeader},
        {"sys/wait.h", waitHeader},
        {"termios.h", "#include <sys/termios.h>\n"},
        {"threads.h", threadsHeader},
        {"time.h", timeHeader},
        {"unistd.h", unistdHeader},
        {"utime.h", utimeHeader},
        {"uchar.h",
            "#pragma once\n"
            "#include <stddef.h>\n"
            "#ifndef _MBSTATE_T\n#define _MBSTATE_T\n"
            "typedef union { char bytes[128]; long long alignment; } mbstate_t;\n#endif\n"
            "#if __STDC_VERSION__ >= 202311L\ntypedef unsigned char char8_t;\n#endif\n"
            "typedef unsigned short char16_t;\n"
            "typedef unsigned int char32_t;\n"},
        {"wchar.h", wcharHeader},
        {"wctype.h", wctypeHeader},
        {"stdarg.h",
            "#pragma once\n"
            "typedef char *va_list;\n"
            "#if __STDC_VERSION__ >= 202311L\n"
            "#define __STDC_VERSION_STDARG_H__ 202311L\n"
            "#define va_start(ap,...) ((void)((ap) = __cmetal_va_start()))\n"
            "#else\n#define va_start(ap,last) ((void)((ap) = __cmetal_va_start(last)))\n#endif\n"
            "#define va_arg(ap,T) __cmetal_va_arg(T, (ap))\n"
            "#define va_copy(dst,src) ((void)((dst) = (src)))\n"
            "#define va_end(ap) ((void)(ap))\n"},
        {"stdio.h", stdioHeader},
        {"stdatomic.h", stdatomicHeader},
        {"stdnoreturn.h", "#pragma once\n#define noreturn _Noreturn\n"},
        {"stdint.h", stdintHeader},
        {"stdbit.h", nullptr, None, stdbitHeader},
        {"stdckdint.h", stdckdintHeader},
        {"stdalign.h",
            "#pragma once\n#if __STDC_VERSION__ < 202311L\n"
            "#define alignas _Alignas\n#define alignof _Alignof\n"
            "#define __alignas_is_defined 1\n#define __alignof_is_defined 1\n#endif\n"},
        {"stdbool.h",
            "#pragma once\n"
            "#if __STDC_VERSION__ < 202311L\n#define bool _Bool\n"
            "#define true 1\n"
            "#define false 0\n#endif\n"
            "#define __bool_true_false_are_defined 1\n"},
        {"stddef.h",
            "#pragma once\n"
            "typedef unsigned long size_t;\n"
            "typedef long ptrdiff_t;\n"
            "#if __STDC_VERSION__ >= 201112L\ntypedef long double max_align_t;\n#endif\n"
            "#ifndef _WCHAR_T\n#define _WCHAR_T\n"
            "typedef int wchar_t;\n#endif\n"
            "#if __STDC_VERSION__ >= 202311L\n#define __STDC_VERSION_STDDEF_H__ 202311L\n"
            "typedef typeof_unqual(nullptr) nullptr_t;\n#endif\n"
            "#define offsetof(T,member) __builtin_offsetof(T,member)\n"
            "#if __STDC_VERSION__ >= 202311L\n#define NULL ((void *)0)\n#else\n#define NULL 0L\n#endif\n"},
        {"stdlib.h", stdlibHeader},
        {"string.h",
            "#pragma once\n"
            "#include <stddef.h>\n"
            "void *memcpy(void *restrict, const void *restrict, size_t);\n"
            "void *memmove(void *, const void *, size_t);\n"
            "void *memset(void *, int, size_t);\n"
            "int memcmp(const void *, const void *, size_t);\n"
            "void *memchr(const void *, int, size_t);\n"
            "size_t strlen(const char *);\n"
            "char *strdup(const char *);\n"
            "size_t strlcpy(char *restrict, const char *restrict, size_t);\n"
            "size_t strlcat(char *restrict, const char *restrict, size_t);\n"
            "char *strerror(int);\n"
            "int strerror_r(int,char *,size_t);\n"
            "char *strchr(const char *, int);\n"
            "char *strrchr(const char *, int);\n"
            "char *strstr(const char *, const char *);\n"
            "char *strpbrk(const char *, const char *);\n"
            "size_t strspn(const char *, const char *);\n"
            "size_t strcspn(const char *, const char *);\n"
            "int strcoll(const char *, const char *);\n"
            "char *strtok(char *restrict, const char *restrict);\n"
            "char *strcpy(char *restrict, const char *restrict);\n"
            "char *strncpy(char *restrict, const char *restrict, size_t);\n"
            "char *strcat(char *restrict, const char *restrict);\n"
            "char *strncat(char *restrict, const char *restrict, size_t);\n"
            "int strncmp(const char *, const char *, size_t);\n"
            "int strcmp(const char *, const char *);\n"}
    };

    uint append(const fs::path &path, std::string_view source, bool isSystem = false) {
        if (files.size() >= pp::MaxFiles || raw.size() + source.size() + path.native().size() + 2 > MaxStoreBytes)
            throw SourceError("preprocessor file store limit exceeded at " + path.string());
        uint id = uint(files.size());
        // Quote search starts in the including file's directory. Preserve
        // system status as it also controls dependency-file filtering.
        auto key = std::make_pair(path.parent_path(), isSystem);
        uint directory = quoteContexts.emplace(key, id).first->second;
        files.push_back(pp::Source{uint(raw.size()), uint(source.size()), 0, {}, 0, 0, directory, 0});
        paths.push_back(path);
        system.push_back(isSystem);
        raw.insert(raw.end(), source.begin(), source.end());
        raw.push_back(0);
        // The source name follows its sentinel so __FILE__ uses the same
        // spelling as diagnostics without a separate filename buffer.
        raw.insert(raw.end(), path.native().begin(), path.native().end());
        raw.push_back(0);
        return id;
    }

public:
    std::vector<pp::Source> files;
    std::vector<uchar> raw;
    std::vector<uint> roots;
    uint preamble = None;

    SourceStore(const std::vector<fs::path> &dirs, const std::vector<fs::path> &sys,
                const std::vector<fs::path> &resources, const std::string &defines)
        : directories(dirs), systemDirs(sys), embedDirs(resources) {
        if (!defines.empty()) preamble = append("<command-line>", defines);
    }

    void addRoot(const fs::path &path, std::string_view source, bool memory = false) {
        uint id = append(path, source);
        if (memory) virtualRoots.emplace(fs::absolute(path).lexically_normal(), id);
        else ids.emplace(fs::canonical(path), id);
        roots.push_back(id);
    }

    // Synthetic inputs have a diagnostic name but no inode to protect.
    size_t probeCount() const { return checked.size(); }

    uint dependencyID(uint id) const {
        if (id < pp::MaxFiles) return id;
        uint loaded = checked.at(id - pp::MaxFiles).loaded;
        return loaded != None ? loaded : id;
    }

    const fs::path *inputPath(size_t id) const {
        if (id >= pp::MaxFiles) return &checked.at(id - pp::MaxFiles).path;
        if (id == preamble || (!virtualRoots.empty() && id <= roots.back())) return nullptr;
        for (const auto &header : builtins)
            if (id == header.id) return nullptr;
        return &paths.at(id);
    }

    bool isSystem(size_t id) const {
        return id >= pp::MaxFiles ? checked.at(id - pp::MaxFiles).system : system.at(id);
    }
    const fs::path &sourceName(size_t id) const { return paths.at(id); }

    bool resolve(pp::Job &job, const uchar *normalized, const pp::State &state, pp::HeaderCache &cache) {
        bool expanded = job.pathStart & pp::Generated;
        uint offset = job.pathStart & ~pp::Generated;
        size_t size = expanded ? pp::MaxGenerated : raw.size();
        if (offset >= size || job.pathLength > size - offset)
            throw std::runtime_error("invalid include spelling range");
        const uchar *data = (expanded ? state.spelling : normalized) + offset;
        // A quoted path also depends on the directory containing the
        // directive. Angle lookups share the command-line search path.
        bool probe = job.status == pp::Probe;
        uint context = pp::headerContext(files[job.parent].directory, job.angled, job.startAfter, probe, job.resource);
        uint slot = 0;
        if (job.useCaches) {
            // Another root may have made the same request this round.
            slot = pp::headerSlot(cache, context, data, job.pathLength);
            if (job.status == pp::FirstRequest) job.prefixKey = slot;
            if (cache.slots[slot]) {
                const auto &entry = cache.entries[cache.slots[slot] - 1];
                job.target = entry.file;
                job.foundAt = entry.foundAt;
                return true;
            }
        }
        std::string name(reinterpret_cast<const char *>(data), job.pathLength);
        if (name.find('\0') != std::string::npos) return false;
        auto resolved = [&](uint id, uint foundAt) {
            if (job.useCaches && cache.count < pp::MaxFiles &&
                job.pathLength <= pp::MaxGenerated - cache.used) {
                cache.entries[cache.count++] = {context, cache.used, job.pathLength, id, foundAt};
                cache.slots[slot] = cache.count;
                std::copy_n(data, job.pathLength, cache.names + cache.used);
                cache.used += job.pathLength;
            }
            job.target = id;
            job.foundAt = foundAt;
            return true;
        };
        // A file can be found along several paths. Track the search
        // position on each active inclusion, independent of its file ID.
        const auto &dirs = job.resource ? embedDirs : directories;
        uint last = uint(dirs.size() + (job.resource ? 0 : systemDirs.size()));
        uint first = job.startAfter ? job.startAfter + 1 : uint(job.angled != 0);
        if (job.resource && fs::path(name).is_absolute()) first = last = 0;
        for (uint pos = first; pos <= last; ++pos) {
            bool isSystem = pos ? pos > dirs.size() : system[job.parent];
            auto dir = !pos ? paths[job.parent].parent_path() :
                isSystem ? systemDirs[pos - dirs.size() - 1] : dirs[pos - 1];
            auto path = dir / name;
            // Only a buffer's own name shadows the filesystem. A shared
            // header or prefix cache cannot safely answer a root-specific
            // lookup. Retry these rare groups with private source stores.
            if (!virtualRoots.empty()) {
                auto it = virtualRoots.find(fs::absolute(path).lexically_normal());
                if (it != virtualRoots.end()) {
                    if (roots.size() > 1) throw SourceError("include depends on a private source buffer");
                    if (probe) return resolved(1, job.resource ? uint(files[it->second].size != 0) : pos);
                    return resolved(it->second, pos);
                }
            }
            std::error_code error;
            if (!fs::is_regular_file(path, error)) continue;
            auto key = fs::canonical(path);
            auto found = ids.find(key);
            if (probe) {
                // A resource probe needs only presence and emptiness.
                // The GPU applies each use's own limit, even on cache hits.
                uint answer = pos;
                if (job.resource) {
                    auto n = fs::file_size(path, error);
                    if (error) continue;
                    answer = n != 0;
                }
                auto check = probes.emplace(key, uint(checked.size()));
                if (check.second) {
                    if (checked.size() == pp::MaxFiles)
                        throw SourceError("preprocessor header probe limit exceeded at " + path.string());
                    checked.push_back({path.lexically_normal(), isSystem, found == ids.end() ? None : found->second});
                }
                return resolved(pp::MaxFiles + check.first->second, answer);
            }
            // An alias can change __FILE__ and the next quoted search path.
            if (found != ids.end() && !virtualRoots.empty() && roots.size() > 1 &&
                (paths[found->second] != path.lexically_normal() || system[found->second] != isSystem))
                throw SourceError("include spelling depends on a private source buffer");
            if (found == ids.end()) {
                uint id = append(path.lexically_normal(), readSource(path), isSystem);
                found = ids.emplace(key, id).first;
                auto check = probes.find(key);
                if (check != probes.end()) checked[check->second].loaded = id;
            }
            return resolved(found->second, pos);
        }
        // Virtual headers have no underlying byte resource.
        if (job.resource) return probe && resolved(0, 0);
        // User headers take precedence. Feed the fallback through the
        // ordinary preprocessor so each root has independent macros.
        for (auto &header : builtins) {
            if (job.startAfter > last || name != header.name) continue;
            if (probe) return resolved(1, last + 1);
            if (header.id == None)
                header.id = append("<" + name + ">", header.generate ? header.generate() : header.source);
            return resolved(header.id, last + 1);
        }
        return probe && resolved(0, 0);
    }

    // Compiler errors use the expanded position. A preprocessor error
    // already has a physical offset and the last active line directive.
    void report(FILE *err, const Prepared &unit, Diagnostic d = {}) const {
        uint output = None;
        if (d.error) {
            output = d.pos;
            if (output && output == unit.input().size()) --output;
            d.pos = unit.origin(d.pos);
        } else d = unit.diag;
        auto it = std::upper_bound(files.begin(), files.end(), d.pos,
            [](uint position, const pp::Source &src) { return position < src.base; });
        if (it == files.begin() || d.pos >= raw.size()) throw std::runtime_error("invalid source map");
        --it;
        std::string path = paths[it - files.begin()].string();
        size_t start = 0, line = 1;
        for (auto p = unit.controls.rbegin(); p != unit.controls.rend(); ++p) {
            if (p->output > output) continue;
            if (p->line && p->anchor >= it->base && p->anchor <= d.pos) {
                start = p->anchor - it->base;
                line = p->line;
                if (p->name.begin) {
                    path = unit.filename(*p);
                    for (char &c : path) if (uchar(c) < 32 || c == 127) c = '?';
                }
            }
            break;
        }
        d.pos -= it->base;
        std::string_view original(reinterpret_cast<const char *>(raw.data() + it->base), it->size);
        diagnose(err, path, original, d, line, start);
    }
};
} // namespace mc
