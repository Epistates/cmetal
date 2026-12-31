#pragma once

#include "options.h"
#include <fcntl.h>
#include <set>
#include <sys/stat.h>
#include <unistd.h>

namespace mc {
inline NSString *native(const fs::path &path) {
    auto name = [NSString stringWithUTF8String:path.c_str()];
    if (!name) throw std::runtime_error("expected a UTF-8 path");
    return name;
}

// All writes go into private staging directories. Only publish after every
// batch has discovered its headers and the toolchain has finished successfully.
inline void writeOutput(const fs::path &path, const void *bytes, size_t length) {
    NSError *error = nil;
    NSData *data = [NSData dataWithBytesNoCopy:const_cast<void *>(bytes) length:length freeWhenDone:NO];
    if (![data writeToFile:native(path) options:0 error:&error]) throw failure("write output", error);
}

// A generated library has two contiguous regions. Write them directly
// to the private staged file without another copy of the member bytes.
inline void writeLibrary(const fs::path &path, LibraryView image) {
    FILE *out = std::fopen(path.c_str(), "wb");
    if (!out) throw std::runtime_error("cannot open archive " + path.string());
    bool ok = std::fwrite(image.index.data(), 1, image.index.size(), out) == image.index.size() &&
              std::fwrite(image.payload.data(), 1, image.payload.size(), out) == image.payload.size();
    if (std::fclose(out) || !ok) throw std::runtime_error("cannot write archive " + path.string());
}

template<class T>
inline void writeOutput(const fs::path &path, const T &value) {
    writeOutput(path, value.data(), value.size());
}

inline void writeText(FILE *out, const std::string &text) {
    if (std::fwrite(text.data(), 1, text.size(), out) != text.size() || std::fflush(out))
        throw std::runtime_error("cannot write compiler output");
}

class BuildFiles {
    using Identity = std::pair<dev_t, ino_t>;
    std::set<Identity> inputs, destinations;
    std::map<fs::path, fs::path> staging;
    std::vector<std::pair<fs::path, fs::path>> pending;
    std::vector<fs::path> bundleDirs;
    fs::path scratch;

    static fs::path makeDir(const fs::path &parent) {
        std::string pattern = (parent / ".cmetal.XXXXXX").string();
        if (!mkdtemp(pattern.data()))
            throw std::runtime_error("cannot create temporary directory in " + parent.string());
        return pattern;
    }
    static void collision(const fs::path &path) {
        throw std::runtime_error("output would overwrite input " + path.string());
    }
    static void reserve(const fs::path &temp, const fs::path &path) {
        int fd = open(temp.c_str(), O_WRONLY | O_CREAT | O_EXCL, 0666);
        if (fd < 0) {
            const char *issue = errno == EEXIST ? "duplicate output " : "cannot create output ";
            throw std::runtime_error(issue + path.string());
        }
        close(fd);
    }
public:
    BuildFiles() = default;
    BuildFiles(const BuildFiles &) = delete;
    BuildFiles &operator=(const BuildFiles &) = delete;
    ~BuildFiles() {
        std::error_code ignored;
        for (const auto &entry : staging) if (!entry.second.empty()) fs::remove_all(entry.second, ignored);
        if (!scratch.empty()) fs::remove_all(scratch, ignored);
    }

    fs::path temporary(const fs::path &name) {
        if (scratch.empty()) scratch = makeDir(fs::temp_directory_path());
        return scratch / name;
    }
    fs::path member(const fs::path &name) {
        auto temp = temporary(name);
        reserve(temp, name);
        return temp;
    }

    void input(const fs::path &path) {
        struct stat info;
        if (stat(path.c_str(), &info) != 0 || !S_ISREG(info.st_mode))
            throw std::runtime_error("cannot read " + path.string());
        Identity id(info.st_dev, info.st_ino);
        if (destinations.count(id)) collision(path);
        inputs.insert(id);
    }

    void checkDestination(const fs::path &path) {
        struct stat info;
        if (stat(path.c_str(), &info) == 0) {
            Identity id(info.st_dev, info.st_ino);
            if (inputs.count(id)) collision(path);
            if (!S_ISREG(info.st_mode)) throw std::runtime_error("expected a regular output file " + path.string());
            if (!destinations.insert(id).second) throw std::runtime_error("duplicate output " + path.string());
        } else if (errno != ENOENT) throw std::runtime_error("cannot access output " + path.string());
    }

    fs::path stage(const fs::path &path) {
        checkDestination(path);
        // Keep renames on the destination volume. Reserving the actual name
        // here catches case and Unicode aliases on case-insensitive volumes.
        auto parent = fs::canonical(fs::absolute(path).parent_path());
        auto &dir = staging[parent];
        if (dir.empty()) {
            // Prefer the private temporary area when it is on the same
            // volume. Some workspaces allow publishing files but restrict
            // renaming or deleting whole directories.
            std::error_code error;
            auto tmp = fs::temp_directory_path(error);
            struct stat a, b;
            bool same = !error && !stat(tmp.c_str(), &a) && !stat(parent.c_str(), &b) && a.st_dev == b.st_dev;
            dir = makeDir(same ? tmp : parent);
        }
        auto temp = dir / path.filename();
        reserve(temp, path);
        pending.emplace_back(temp, parent / path.filename());
        return temp;
    }

    // Publish bundle members like other files, before the executable.
    // A rebuild preserves unrelated files and rejects redirections
    // through symlinks, including at the bundle root.
    void symbols(const fs::path &temp, const fs::path &path) {
        auto status = fs::symlink_status(path);
        bool fresh = !fs::exists(status);
        if (fresh) bundleDirs.push_back(path);
        else if (!fs::is_directory(status))
            throw std::runtime_error("expected a debug bundle " + path.string());
        size_t first = pending.size();
        for (const auto &item : fs::recursive_directory_iterator(temp)) {
            auto target = path / item.path().lexically_relative(temp);
            auto prior = fs::symlink_status(target);
            if (item.is_directory()) {
                if (fresh) bundleDirs.push_back(target);
                if (fresh || fs::is_directory(prior)) continue;
            } else if (item.is_regular_file() && (fresh || fs::is_regular_file(prior))) {
                checkDestination(target);
                pending.emplace_back(item.path(), target);
                continue;
            }
            throw std::runtime_error("incompatible debug bundle " + path.string());
        }
        std::rotate(pending.begin(), pending.begin() + first, pending.end());
    }

    void publish() {
        for (const auto &dir : bundleDirs)
            if (!fs::create_directory(dir)) throw std::runtime_error("cannot create debug bundle " + dir.string());
        for (const auto &[temp, final] : pending) fs::rename(temp, final);
    }
};

inline int nativeCommand(NSArray *args, FILE *err) {
    NSTask *tool = [NSTask new];
    tool.executableURL = [NSURL fileURLWithPath:@"/usr/bin/xcrun"];
    tool.arguments = args;
    NSPipe *messages = nil;
    if (err != stderr) {
        // The worker owns stdin and stdout. Keep the native tools off the
        // protocol streams and drain its diagnostics before waiting.
        messages = [NSPipe pipe];
        tool.standardInput = [NSFileHandle fileHandleWithNullDevice];
        tool.standardOutput = messages;
        tool.standardError = messages;
    }
    NSError *error = nil;
    if (![tool launchAndReturnError:&error]) throw failure("launch native tool", error);
    if (messages) {
        NSData *data = [messages.fileHandleForReading readDataToEndOfFile];
        if (data.length) std::fwrite(data.bytes, 1, data.length, err);
    }
    [tool waitUntilExit];
    return tool.terminationStatus;
}

// Apple silicon requires a signature. The system signer updates the
// staged file's linkedit segment and appends its ad hoc signature.
inline int signProgram(const fs::path &path, FILE *err) {
    struct stat info{};
    if (stat(path.c_str(), &info) || chmod(path.c_str(), (info.st_mode & 0666) | ((info.st_mode & 0444) >> 2)))
        throw std::runtime_error("cannot make linked program executable");
    return nativeCommand(@[@"codesign", @"--sign", @"-", @"--timestamp=none", native(path)], err);
}

// Only generated objects, explicit binary inputs and the driver's supported
// linker options reach Apple's tools. No C source is forwarded to Clang.
inline int runNativeTool(const Options &opts, const fs::path &output, BuildFiles &files, FILE *err) {
    const auto &arguments = opts.linkArgs;
    NSMutableArray *args = [NSMutableArray array];
    auto fileList = [&](size_t start, size_t end) {
        std::string list;
        for (size_t j = start; j < end; ++j) {
            const auto &path = arguments[j];
            if (path.string().find_first_of("\r\n") != std::string::npos)
                throw std::runtime_error("newline in native file list path");
            list += path.string() + "\n";
        }
        auto file = files.temporary("members-" + std::to_string(start) + ".txt");
        writeOutput(file, list);
        [args addObjectsFromArray:@[@"-filelist", native(file)]];
    };
    if (opts.relocatable) {
        [args addObjectsFromArray:@[@"ld", @"-r", @"-arch", @"arm64",
                                    @"-platform_version", @"macos", @"13.0", @"13.0"]];
        fileList(0, arguments.size());
    } else if (opts.archive) {
        [args addObjectsFromArray:@[@"libtool", @"-static", @"-D", @"-arch_only", @"arm64",
                                    @"-no_warning_for_no_symbols"]];
        fileList(0, arguments.size());
    } else {
        [args addObjectsFromArray:@[@"clang", @"-arch", @"arm64", @"-mmacosx-version-min=13.0"]];
        const auto &image = opts.image;
        if (image.noFixupChains) [args addObject:@"-Wl,-no_fixup_chains"];
        // Keep dyld's @rpath, @loader_path and @executable_path tokens
        // inside a linker argument so Clang cannot read response files.
        auto pathOption = [&](NSString *flag, const fs::path &value) {
            if (value.empty()) return;
            if (value.native().front() != '@') [args addObjectsFromArray:@[flag, native(value)]];
            else {
                if (value.native().find(',') != std::string::npos)
                    throw std::runtime_error("comma in dyld path " + value.string());
                [args addObject:[NSString stringWithFormat:@"-Wl,%@,%@", flag, native(value)]];
            }
        };
        if (image.library) {
            [args addObject:@"-dynamiclib"];
            pathOption(@"-install_name", image.installName);
            if (!image.current.empty()) [args addObjectsFromArray:@[@"-current_version", native(image.current)]];
            if (!image.compatibility.empty())
                [args addObjectsFromArray:@[@"-compatibility_version", native(image.compatibility)]];
        }
        if (image.bundle) {
            [args addObject:@"-bundle"];
            if (!image.loader.empty())
                [args addObjectsFromArray:@[@"-bundle_loader", native(fs::absolute(image.loader))]];
        }
        for (const auto &path : image.runPaths) pathOption(@"-rpath", path);
        // Keep long runs of inputs off the process argument list without
        // moving any object past an intervening linker option.
        for (size_t i = 0; i < arguments.size();) {
            if (arguments[i] == "-framework") {
                [args addObject:native(arguments[i++])];
                [args addObject:native(arguments[i++])];
            } else if (!arguments[i].is_absolute()) [args addObject:native(arguments[i++])];
            else {
                size_t start = i;
                while (i < arguments.size() && arguments[i].is_absolute()) ++i;
                if (i - start > 32) fileList(start, i);
                else for (size_t j = start; j < i; ++j) [args addObject:native(arguments[j])];
            }
        }
    }
    [args addObjectsFromArray:@[@"-o", native(output)]];
    return nativeCommand(args, err);
}

// Resolve the debug map before the driver's temporary objects disappear.
// The executable's staging path preserves its basename inside the bundle.
inline int linkSymbols(const fs::path &output, const fs::path &destination, BuildFiles &files, FILE *err) {
    fs::path temp = output.string() + ".dSYM";
    if (fs::exists(temp)) throw std::runtime_error("duplicate output " + destination.string());
    int status = nativeCommand(@[@"dsymutil", native(output), @"-o", native(temp)], err);
    if (!status) files.symbols(temp, destination);
    return status;
}
} // namespace mc
