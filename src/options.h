#pragma once

#include <set>
#include <sys/stat.h>
#include "driver.h"

namespace mc {
struct DependencyOptions {
    bool enabled = false, only = false, system = false, phony = false;
    fs::path file;
    std::vector<std::pair<std::string, bool>> targets;
};

// Keep image metadata separate from ordered inputs. An absolute
// install name is a string in LC_ID_DYLIB, never a file to open.
struct ImageOptions {
    bool library = false, bundle = false, noFixupChains = false;
    fs::path installName, loader, current, compatibility;
    std::vector<fs::path> runPaths;

    static bool option(const std::string &arg) {
        return arg == "-install_name" || arg == "-rpath" || arg == "-bundle_loader" ||
               arg == "-current_version" || arg == "-compatibility_version";
    }
    static bool version(const std::string &s) {
        size_t i = 0;
        for (uint field = 0; field < 3; ++field) {
            if (i == s.size() || s[i] < '0' || s[i] > '9') return false;
            uint n = 0;
            while (i < s.size() && s[i] >= '0' && s[i] <= '9') {
                n = 10 * n + uint(s[i++] - '0');
                if (n > (field ? 255u : 65535u)) return false;
            }
            if (!field && !n) return false;
            if (i == s.size()) return true;
            if (s[i++] != '.') return false;
        }
        return false;
    }
    void add(const std::string &flag, const std::string &value) {
        if (!option(flag)) throw std::runtime_error("unsupported linker option " + flag);
        if (value.empty() || value[0] == '-' || value.find_first_of("\r\n") != std::string::npos)
            throw std::runtime_error("invalid argument for " + flag);
        if ((flag == "-current_version" || flag == "-compatibility_version") && !version(value))
            throw std::runtime_error("invalid version for " + flag + " " + value);
        if (flag == "-rpath") { runPaths.emplace_back(value); return; }
        auto &slot = flag == "-install_name" ? installName : flag == "-bundle_loader" ? loader :
                     flag == "-current_version" ? current : compatibility;
        if (!slot.empty()) throw std::runtime_error("duplicate option " + flag);
        slot = value;
    }
    void validate(bool link, const fs::path &output) {
        if (library && bundle) throw std::runtime_error("-dynamiclib and -bundle are mutually exclusive");
        if (!library && (!installName.empty() || !current.empty() || !compatibility.empty()))
            throw std::runtime_error("install name and library versions require -dynamiclib");
        if (!bundle && !loader.empty()) throw std::runtime_error("-bundle_loader requires -bundle");
        if (!link && noFixupChains) throw std::runtime_error("-Wl,-no_fixup_chains requires linking");
        if (!link && (library || bundle || !runPaths.empty()))
            throw std::runtime_error("dynamic library, bundle and run path options require a link");
        // ld otherwise records our private staging directory in clients.
        if (library && installName.empty()) add("-install_name", output.string());
    }
};

struct Options {
    bool cpu = false, verify = false, worker = false, help = false, profile = false, stats = false;
    bool compileOnly = false, preprocessOnly = false, archive = false, relocatable = false;
    bool metalLink = false, showVersion = false, facts = false;
    U64 elfBase = 0;
    std::vector<std::string> loadDylibs;
    CodeOptions code;
    uint repeat = 1, batchSize = 64;
    std::string defines;
    std::vector<fs::path> includeDirs, systemDirs, embedDirs, inputs, binaries, lists;
    // An empty element reserves the original argument position of a source.
    std::vector<fs::path> linkArgs;
    fs::path output, outdir;
    DependencyOptions deps;
    ImageOptions image;

    bool mergeObjects() const { return relocatable || metalLink; }
    bool skipCompile() const { return preprocessOnly || deps.only; }
    bool objectsOnly() const { return compileOnly && !archive; }
    bool nativeTool() const { return !skipCompile() && !objectsOnly(); }

    void selectLibraries() {
        if (!nativeTool() || archive || relocatable || image.library || image.bundle ||
            image.noFixupChains || !image.runPaths.empty() || !binaries.empty())
            throw std::runtime_error("-fuse-ld=metal requires an executable link from C sources");
        if (code.debug) throw std::runtime_error("-fuse-ld=metal does not support -g");
        loadDylibs.emplace_back("/usr/lib/libSystem.B.dylib");
        for (size_t j = 0; j < linkArgs.size(); ++j) {
            auto arg = linkArgs[j].string();
            if (arg.empty() || arg == "-lm" || arg == "-lc" || arg == "-lpthread" ||
                arg == "-ldl" || arg == "-lSystem") continue;
            std::string path;
            if (arg == "-lobjc") path = "/usr/lib/libobjc.A.dylib";
            else if (arg == "-framework") {
                auto name = linkArgs[++j].string();
                if (name == "Metal") path = "/System/Library/Frameworks/Metal.framework/Versions/A/Metal";
                else if (name == "Hypervisor") path = HypervisorPath;
                else if (name == "Foundation")
                    path = "/System/Library/Frameworks/Foundation.framework/Versions/C/Foundation";
                else throw std::runtime_error("unsupported Metal linker framework " + name);
            } else throw std::runtime_error("unsupported Metal linker option " + arg);
            if (std::find(loadDylibs.begin(), loadDylibs.end(), path) == loadDylibs.end())
                loadDylibs.push_back(path);
        }
    }

    void macroOption(char option, const std::string &arg) {
        auto eq = option == 'D' ? arg.find('=') : std::string::npos;
        auto key = arg.substr(0, eq);
        if (key.empty() || !letter(key[0]) || !std::all_of(key.begin(), key.end(), word) ||
            arg.find_first_of("\r\n") != std::string::npos || arg.back() == '\\')
            throw std::runtime_error("invalid macro option -" + std::string(1, option) + arg);
        if (option == 'U') defines += "#undef " + key + "\n";
        else defines += "#define " + key + " " + (eq == std::string::npos ? "1" : arg.substr(eq + 1)) + "\n";
    }

    void addFile(const fs::path &path) {
        auto ext = path.extension();
        if (ext == ".o" || ext == ".a" || ext == ".dylib" || ext == ".tbd") {
            binaries.push_back(path);
            linkArgs.push_back(fs::absolute(path));
        } else {
            inputs.push_back(path);
            linkArgs.emplace_back();
        }
    }

    // gpucc file lists are one path per line, relative to the job's working
    // directory. Preserve spaces and never reinterpret entries as options.
    void addList(const fs::path &path) {
        lists.push_back(path);
        auto contents = readSource(path);
        if (contents.find('\0') != std::string::npos)
            throw std::runtime_error("embedded NUL in file list " + path.string());
        size_t start = 0;
        while (start < contents.size()) {
            auto end = contents.find('\n', start);
            if (end == std::string::npos) end = contents.size();
            auto length = end - start;
            if (length && contents[end - 1] == '\r') --length;
            if (length) addFile(contents.substr(start, length));
            start = end + 1;
        }
    }

    // #include_next advances by directory. Repeating a path or one of
    // its symlinks must not cause a wrapper to include itself. When a
    // directory has both kinds of flag it keeps its system position.
    void uniqueSearchDirs() {
        if (includeDirs.size() + systemDirs.size() < 2) return;
        std::set<std::pair<dev_t, ino_t>> seen;
        auto duplicate = [&](const fs::path &path) {
            struct stat info;
            return stat(path.c_str(), &info) == 0 && S_ISDIR(info.st_mode) &&
                   !seen.emplace(info.st_dev, info.st_ino).second;
        };
        for (auto *dirs : {&systemDirs, &includeDirs})
            dirs->erase(std::remove_if(dirs->begin(), dirs->end(), duplicate), dirs->end());
    }

    void parse(int argc, const char *const *argv, bool resident) {
        std::vector<std::string> forced;
        bool filesOnly = false;
        for (int i = 1; i < argc; ++i) {
            std::string arg = argv[i];
            if (arg.empty()) throw std::runtime_error("empty argument");
            if (filesOnly) { addFile(arg); continue; }
            if (arg == "--") { filesOnly = true; continue; }
            if (resident && (arg == "--worker" || arg == "--cpu" || arg == "--verify"))
                throw std::runtime_error("select the execution mode when creating the compiler session");
            auto value = [&](size_t prefix = std::string::npos) -> std::string {
                if (arg.size() > prefix) return arg.substr(prefix);
                if (++i == argc || !*argv[i]) throw std::runtime_error("missing argument for " + arg);
                return argv[i];
            };
            if (arg == "-h" || arg == "--help") { help = true; return; }
            else if (arg == "--version") { showVersion = true; return; }
            else if (arg == "--worker") worker = true;
            else if (arg.size() > 1 && arg[0] == '@') addList(arg.substr(1));
            else if (arg == "--cpu") cpu = true;
            else if (arg == "--verify") verify = true;
            else if (arg == "--profile") profile = true;
            else if (arg == "--stats") stats = true;
            else if (arg == "--facts") facts = true;
            else if (arg == "--no-share-headers") code.shareHeaders = false;
            else if (arg == "--no-guard-cache") code.guardCache = false;
            else if (arg == "-O0") code.optimize = 0;
            else if (arg == "-g" || arg == "-gline-tables-only") code.debug = true;
            else if (arg == "-g0") code.debug = false;
            else if (arg == "-O1" || arg == "-O") code.optimize = 1;
            else if (arg == "-O2" || arg == "-O3") code.optimize = uint(arg[2] - '0');
            else if (arg == "-fno-inline" || arg == "-finline") code.inlineLeaves = arg == "-finline";
            else if (arg == "-fno-jump-tables" || arg == "-fjump-tables") code.jumpTables = arg == "-fjump-tables";
            else if (arg == "-fno-optimize-sibling-calls" || arg == "-foptimize-sibling-calls")
                code.siblingCalls = arg == "-foptimize-sibling-calls";
            else if (arg == "-Wno-pointer-sign") code.allowPointerSign = true;
            else if (arg == "-Wpointer-sign") code.allowPointerSign = false;
            else if (arg == "-fPIC" || arg == "-fpic") continue; // arm64 Darwin always uses PIC
            else if (arg == "-fvisibility=hidden" || arg == "-fvisibility=default")
                code.hidden = arg == "-fvisibility=hidden";
            else if (arg == "-dynamiclib" || arg == "-shared") image.library = true;
            else if (arg == "-bundle") image.bundle = true;
            else if (arg == "-r") relocatable = true;
            else if (arg == "-fuse-ld=metal") metalLink = true;
            else if (arg == "-Wl,-no_fixup_chains") image.noFixupChains = true;
            else if (ImageOptions::option(arg)) image.add(arg, value());
            else if (arg.compare(0, 4, "-Wl,") == 0) {
                // Accept only the supported option/value pairs. A comma
                // in a literal path can use the two-argument form.
                size_t start = 4;
                for (;;) {
                    size_t comma = arg.find(',', start);
                    if (comma == std::string::npos) throw std::runtime_error("missing linker value in " + arg);
                    size_t end = arg.find(',', comma + 1);
                    image.add(arg.substr(start, comma - start), arg.substr(comma + 1, end - comma - 1));
                    if (end == std::string::npos) break;
                    start = end + 1;
                }
            } else if (arg == "-c") compileOnly = true;
            else if (arg == "-E") preprocessOnly = true;
            else if (arg.compare(0, 5, "-std=") == 0) {
                code.gnu = arg.compare(5, 3, "gnu") == 0;
                if (!code.gnu && arg.compare(5, 1, "c") != 0) throw std::runtime_error("unsupported standard " + arg);
                auto year = arg.substr(code.gnu ? 8 : 6);
                if (year == "99") code.version = 199901;
                else if (year == "11") code.version = 201112;
                else if (year == "17" || year == "18") code.version = 201710;
                else if (year == "23" || year == "2x") code.version = C23;
                else throw std::runtime_error("unsupported standard " + arg);
            } else if (arg == "-fsigned-char" || arg == "-funsigned-char")
                code.plainChar = arg == "-funsigned-char" ? UnsignedPlainChar : CharType;
            else if (arg.compare(0, 2, "-I") == 0) includeDirs.emplace_back(value(2));
            else if (arg == "--embed-dir") embedDirs.emplace_back(value());
            else if (arg.compare(0, 12, "--embed-dir=") == 0) {
                if (arg.size() == 12) throw std::runtime_error("missing argument for --embed-dir");
                embedDirs.emplace_back(arg.substr(12));
            }
            else if (arg.compare(0, 2, "-D") == 0 || arg.compare(0, 2, "-U") == 0)
                macroOption(arg[1], value(2));
            else if (arg.compare(0, 8, "-isystem") == 0) systemDirs.emplace_back(value(8));
            else if (arg == "-include") {
                auto path = value();
                if (path.find_first_of("\"\r\n") != std::string::npos || path.back() == '\\')
                    throw std::runtime_error("invalid forced include " + path);
                forced.push_back(path);
            } else if (arg == "-M" || arg == "-MM" || arg == "-MD" || arg == "-MMD") {
                deps.enabled = true;
                deps.only = arg.back() != 'D';
                deps.system = arg == "-M" || arg == "-MD";
            } else if (arg == "-MP") deps.phony = true;
            else if (arg.compare(0, 3, "-MF") == 0) deps.file = value(3);
            else if (arg.compare(0, 3, "-MT") == 0 || arg.compare(0, 3, "-MQ") == 0)
                deps.targets.emplace_back(value(3), arg[2] == 'Q');
            else if (arg == "--outdir") { compileOnly = true; outdir = value(); }
            else if (arg == "--image-base" || arg.compare(0, 13, "--image-base=") == 0) {
                std::string text = arg == "--image-base" ? value() : arg.substr(13);
                char *end = nullptr;
                int base = text.compare(0, 2, "0x") == 0 || text.compare(0, 2, "0X") == 0 ? 16 : 10;
                auto n = std::strtoull(text.c_str(), &end, base);
                if (text.empty() || text[0] < '0' || text[0] > '9' || *end || !n ||
                    n >= (U64(1) << 48) || n % program::Page)
                    throw std::runtime_error("invalid image base (expected nonzero 16 KiB aligned address)");
                elfBase = n;
            } else if (arg == "--emit-archive" || arg == "--emit-elf" || arg == "-o") {
                if (!output.empty()) throw std::runtime_error("multiple output options");
                archive = arg == "--emit-archive";
                code.standalone = arg == "--emit-elf";
                output = value();
            } else if (arg.compare(0, 2, "-L") == 0 || arg.compare(0, 2, "-F") == 0) {
                linkArgs.emplace_back(arg.substr(0, 2) + fs::absolute(value(2)).string());
            } else if (arg.compare(0, 2, "-l") == 0 || arg == "-framework") {
                bool framework = arg == "-framework";
                auto name = value(framework ? arg.size() : 2);
                if (name[0] == '-' || name[0] == '@' || name.find_first_of("\r\n") != std::string::npos)
                    throw std::runtime_error("invalid library or framework name " + name);
                if (framework) linkArgs.emplace_back("-framework");
                linkArgs.emplace_back(framework ? name : "-l" + name);
            } else if (arg == "--repeat" || arg == "--batch-size") {
                auto v = value();
                char *end = nullptr;
                long count = std::strtol(v.c_str(), &end, 10);
                if (arg == "--repeat") {
                    if (*end || count < 1 || count > 10000) throw std::runtime_error("invalid repeat count");
                    repeat = uint(count);
                } else {
                    if (*end || count < 1 || count > MaxBatchFiles) throw std::runtime_error("invalid batch size");
                    batchSize = uint(count);
                }
            } else if (arg[0] == '-') throw std::runtime_error("unknown or incomplete option " + arg);
            else addFile(arg);
        }
        if (cpu && verify) throw std::runtime_error("--cpu and --verify are mutually exclusive");
        if (stats && profile) throw std::runtime_error("--stats and --profile are mutually exclusive");
        if (facts && (skipCompile() || deps.file == "-" || (inputs.empty() && !binaries.empty())))
            throw std::runtime_error("--facts requires compiling source with stdout available for JSON");
        if (worker) {
            for (int i = 1; i < argc; ++i) {
                std::string arg = argv[i];
                if (arg != "--worker" && arg != "--cpu" && arg != "--verify")
                    throw std::runtime_error("pass compilation options in each worker request");
            }
            return;
        }
        uniqueSearchDirs();
        for (const auto &name : forced) defines += "#include \"" + name + "\"\n";
        if (!deps.enabled && (deps.phony || !deps.targets.empty() || !deps.file.empty()))
            throw std::runtime_error("dependency options require -M, -MM, -MD or -MMD");
        if (!outdir.empty() && !output.empty()) throw std::runtime_error("--outdir conflicts with an explicit output");
        if (relocatable && (compileOnly || archive || skipCompile()))
            throw std::runtime_error("-r cannot be combined with -c, --outdir, --emit-archive, -E or -M");
        if (preprocessOnly && (compileOnly || archive || deps.only || inputs.size() != 1))
            throw std::runtime_error("-E requires one input and cannot be combined with -c, --emit-archive or -M");
        if (preprocessOnly && output.empty() && deps.file == "-")
            throw std::runtime_error("cannot send preprocessed text and dependencies to stdout together");
        if (deps.only && (archive || compileOnly || (!output.empty() && !deps.file.empty())))
            throw std::runtime_error("use -M or -MM with at most one dependency output and no object outputs");
        if (objectsOnly() && !output.empty() && inputs.size() > 1)
            throw std::runtime_error("-c with -o requires one input");
        if (!nativeTool() && linkArgs.size() != inputs.size())
            throw std::runtime_error("binary inputs and linker options require linking or archiving");
        if ((archive || relocatable) && (linkArgs.size() != inputs.size() + binaries.size() ||
            std::any_of(binaries.begin(), binaries.end(), [](const auto &p) { return p.extension() != ".o"; })))
            throw std::runtime_error(std::string(archive ? "--emit-archive" : "-r") +
                                     " accepts only sources and object files");
        if (nativeTool() && output.empty()) output = "a.out";
        image.validate(nativeTool() && !archive && !relocatable, output);
        if (code.standalone) {
            if (!nativeTool() || relocatable || !binaries.empty() || linkArgs.size() != inputs.size() ||
                image.library || image.bundle || image.noFixupChains || !image.runPaths.empty())
                throw std::runtime_error("--emit-elf requires a freestanding link from C sources");
            metalLink = true;
            if (!elfBase) elfBase = 0x40000000u;
        } else if (elfBase) throw std::runtime_error("--image-base requires --emit-elf");
        else if (metalLink) selectLibraries();
        // Executable links bind strong definitions in these inputs. Leave
        // relocatables, dynamically replaceable code and debug scopes alone.
        code.wholeProgram = code.optimize == 3 && code.inlineLeaves && !code.debug &&
                            nativeTool() && !archive && !relocatable && !image.library && !image.bundle &&
                            binaries.empty();
    }
};
} // namespace mc
