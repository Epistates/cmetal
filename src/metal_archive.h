#pragma once

#include "outputs.h"
#include <CommonCrypto/CommonDigest.h>
#include <csignal>
#include <mach-o/getsect.h>
#include <mach-o/ldsyms.h>

namespace mc::archive {
inline std::string_view embedded(const char *section) {
    unsigned long size = 0;
    const auto *bytes = getsectiondata(&_mh_execute_header, "__TEXT", section, &size);
    if (!bytes || !size) throw std::runtime_error(std::string("missing embedded section ") + section);
    return {reinterpret_cast<const char *>(bytes), size};
}

inline NSString *architecture() {
    if (@available(macOS 14.0, *)) {
        NSString *name = MTLCreateSystemDefaultDevice().architecture.name;
        if (!name.length)
            throw std::runtime_error("no Metal device visible, set METAL_ARCH explicitly for a cross-build");
        return name;
    }
    throw std::runtime_error("--metal-arch needs macOS 14 or later, set METAL_ARCH for a cross-build");
}

inline NSString *digest(std::string_view data) {
    if (data.size() > UINT32_MAX) throw std::runtime_error("Metal archive input exceeds 4 GiB");
    unsigned char hash[CC_SHA256_DIGEST_LENGTH];
    CC_SHA256(data.data(), CC_LONG(data.size()), hash);
    char hex[sizeof(hash) * 2 + 1];
    for (size_t i = 0; i < sizeof(hash); ++i) std::snprintf(hex + i * 2, 3, "%02x", hash[i]);
    return @(hex);
}

inline NSString *digestFile(const fs::path &path) {
    NSError *error = nil;
    NSData *data = [NSData dataWithContentsOfFile:native(path) options:NSDataReadingMappedIfSafe error:&error];
    if (!data) throw failure("read archive input", error);
    return digest({static_cast<const char *>(data.bytes), data.length});
}

inline NSArray<NSTextCheckingResult *> *matches(NSString *text, NSString *pattern) {
    NSRegularExpression *re = [NSRegularExpression regularExpressionWithPattern:pattern options:0 error:nullptr];
    return [re matchesInString:text options:0 range:NSMakeRange(0, text.length)];
}

// This command is only available at the CLI entry point. Never install
// process-wide signal handlers in a library, worker or build request.
inline volatile std::sig_atomic_t interrupted = 0;
inline void cancel(int signal) { interrupted = signal; }
inline void checkInterrupt() {
    if (interrupted) throw std::runtime_error("archive preparation interrupted");
}

class Tools {
    fs::path directory, log;
    NSString *selector;
public:
    explicit Tools(const fs::path &dir) : directory(dir), log(dir / "tool.log") {
        // Reuse the exact resolver from the Make build. Only this fixed
        // embedded script is shell text. All arguments remain separate.
        auto script = embedded("__mctools");
        selector = [[NSString alloc] initWithBytes:script.data() length:script.size() encoding:NSUTF8StringEncoding];
        if (!selector) throw std::runtime_error("invalid embedded Metal tool selector");
    }
    NSString *run(NSArray<NSString *> *arguments) const {
        checkInterrupt();
        NSTask *task = [NSTask new];
        task.executableURL = [NSURL fileURLWithPath:@"/bin/sh"];
        task.arguments = [@[@"-c", selector, @"metal-tool.sh"] arrayByAddingObjectsFromArray:arguments];
        task.currentDirectoryURL = [NSURL fileURLWithPath:native(directory) isDirectory:YES];
        NSMutableDictionary *env = [NSProcessInfo.processInfo.environment mutableCopy];
        NSString *bin = env[@"METAL_TOOLS"];
        if (bin.length && !bin.absolutePath) env[@"METAL_TOOLS"] = native(fs::absolute(bin.UTF8String));
        task.environment = env;
        task.standardInput = [NSFileHandle fileHandleWithNullDevice];
        // A regular file avoids pipe backpressure while the parent waits
        // for long translations and remains responsive to cancellation.
        writeOutput(log, "", 0);
        NSFileHandle *output = [NSFileHandle fileHandleForWritingAtPath:native(log)];
        if (!output) throw std::runtime_error("cannot capture Metal tool output");
        task.standardOutput = task.standardError = output;
        auto done = dispatch_semaphore_create(0);
        task.terminationHandler = ^(NSTask *) { dispatch_semaphore_signal(done); };
        NSError *error = nil;
        if (![task launchAndReturnError:&error]) throw failure("launch Metal tool", error);
        while (dispatch_semaphore_wait(done, dispatch_time(DISPATCH_TIME_NOW, 50 * NSEC_PER_MSEC))) {
            if (!interrupted || !task.running) continue;
            pid_t pid = task.processIdentifier;
            // NSTask normally gives the translator its own process group.
            // Never signal the parent's group when it does not.
            pid_t target = getpgid(pid) == pid ? -pid : pid;
            kill(target, SIGTERM);
            if (dispatch_semaphore_wait(done, dispatch_time(DISPATCH_TIME_NOW, NSEC_PER_SEC))) {
                if (task.running) kill(target, SIGKILL);
                dispatch_semaphore_wait(done, DISPATCH_TIME_FOREVER);
            }
            break;
        }
        [output closeFile];
        checkInterrupt();
        NSString *text = [NSString stringWithContentsOfFile:native(log) encoding:NSUTF8StringEncoding error:&error];
        if (!text) throw failure("read Metal tool output", error);
        if (task.terminationStatus)
            throw std::runtime_error(std::string(arguments.firstObject.UTF8String) + " failed: " + text.UTF8String);
        return text;
    }
    NSString *version() const {
        return [run(@[@"metal", @"--version"]) stringByTrimmingCharactersInSet:
                NSCharacterSet.whitespaceAndNewlineCharacterSet];
    }
};

inline size_t validate(const Tools &tools, NSString *arch, std::string_view manifest, NSString *log) {
    // Some translators return success and a full table after backend overflow.
    if ([log containsString:@"Max Unstruct ID"])
        throw std::runtime_error("Metal translator exceeded its supported control-flow limit");
    auto slices = [tools.run(@[@"metal-lipo", @"device.metallib", @"-archs"])
                   componentsSeparatedByCharactersInSet:NSCharacterSet.whitespaceAndNewlineCharacterSet];
    if (![slices containsObject:arch]) throw std::runtime_error(std::string("missing archive slice ") + arch.UTF8String);
    auto bytes = [NSData dataWithBytes:manifest.data() length:manifest.size()];
    NSDictionary *json = [NSJSONSerialization JSONObjectWithData:bytes options:0 error:nullptr];
    NSMutableArray *names = [NSMutableArray array], *actual = [NSMutableArray array];
    for (NSDictionary *item in json[@"pipelines"][@"compute_pipelines"])
        [names addObject:[item[@"compute_function"] componentsSeparatedByString:@"#"].lastObject];
    NSString *symbols = tools.run(@[@"metal-objdump", @"--syms", @"compiler.metallib"]);
    for (NSTextCheckingResult *match in matches(symbols, @"FUNCTION_LIST\\s+(\\w+)"))
        [actual addObject:[symbols substringWithRange:[match rangeAtIndex:1]]];
    NSString *table = tools.run(@[@"metal-objdump", @"--build-table=pipeline", @"device.metallib"]);
    size_t count = matches(table, @"(?m)^\\[\\d+\\]\\s+compute\\s").count;
    [names sortUsingSelector:@selector(compare:)];
    [actual sortUsingSelector:@selector(compare:)];
    if (!count || count != names.count || ![names isEqualToArray:actual])
        throw std::runtime_error("Metal pipeline mismatch between manifest, library and translated archive");
    return count;
}

inline void translate(const fs::path &output) {
    if (output.extension() != ".metallib" || output.filename() == "compiler.metallib")
        throw std::runtime_error("expected an archive path ending in .metallib other than compiler.metallib");
    // Preserve the existing device.json format. A custom name gets a
    // dedicated suffix so an adjacent project.json is never a side effect.
    auto stamp = output.filename() == "device.metallib" ? output.parent_path() / "device.json"
                                                        : fs::path(output.string() + ".json");
    for (const auto &path : {output, stamp}) {
        auto status = fs::symlink_status(path);
        if (fs::exists(status) && !fs::is_regular_file(status))
            throw std::runtime_error("expected a regular archive file " + path.string());
    }
    NSDictionary *env = NSProcessInfo.processInfo.environment;
    NSString *arch = env[@"METAL_ARCH"], *os = env[@"METAL_OS"];
    if (!arch.length) arch = architecture();
    if (!os.length) os = [NSString stringWithFormat:@"%ld.0", NSProcessInfo.processInfo.operatingSystemVersion.majorVersion];
    if (!matches(arch, @"\\Aapplegpu_[a-zA-Z0-9_]+\\z").count ||
        !matches(os, @"\\A[0-9]+\\.[0-9]+(\\.[0-9]+)?\\z").count)
        throw std::runtime_error("expected METAL_ARCH=applegpu_... and METAL_OS=major.minor");

    BuildFiles files;
    auto library = files.temporary("compiler.metallib"), description = files.temporary("pipelines.mtlp-json");
    auto translated = files.temporary("device.metallib");
    Tools tools(library.parent_path());
    auto ir = compilerLibrary(), manifest = embedded("__mcpipelines");
    NSMutableDictionary *info = [@{@"architecture": arch, @"target": os, @"compiler": tools.version(),
                                  @"library": digest(ir), @"pipelines": digest(manifest)} mutableCopy];
    if (fs::exists(output) && fs::exists(stamp)) {
        NSData *marker = [NSData dataWithContentsOfFile:native(stamp)];
        id cache = marker ? [NSJSONSerialization JSONObjectWithData:marker options:0 error:nullptr] : nil;
        info[@"archive"] = digestFile(output);
        if ([cache isEqual:info]) {
            std::printf("Reusing %s for %s macOS %s\n", output.c_str(), arch.UTF8String, os.UTF8String);
            return;
        }
    }
    fs::create_directories(output.parent_path());
    auto staged = files.stage(output), marker = files.stage(stamp);
    std::printf("Compiling for %s macOS %s\n", arch.UTF8String, os.UTF8String);
    std::fflush(stdout);
    writeOutput(library, ir);
    writeOutput(description, manifest);
    NSString *log = tools.run(@[@"metal-tt", @"-target", [@"air64-apple-macos" stringByAppendingString:os],
                                @"-arch", arch, @"-disable-disk-cache", @"pipelines.mtlp-json",
                                @"-o", @"device.metallib"]);
    if (log.length) std::fputs(log.UTF8String, stdout);
    size_t count = validate(tools, arch, manifest, log);
    if (![digestFile(library) isEqual:info[@"library"]] || ![digestFile(description) isEqual:info[@"pipelines"]] ||
        ![tools.version() isEqual:info[@"compiler"]])
        throw std::runtime_error("compiler inputs changed during Metal translation, retry --prepare-archive");
    if (!fs::file_size(translated)) throw std::runtime_error("empty Metal archive");
    fs::copy_file(translated, staged, fs::copy_options::overwrite_existing);
    info[@"archive"] = digestFile(staged);
    NSError *error = nil;
    NSData *json = [NSJSONSerialization dataWithJSONObject:info options:NSJSONWritingPrettyPrinted | NSJSONWritingSortedKeys
                                                   error:&error];
    if (!json) throw failure("encode archive metadata", error);
    writeOutput(marker, json.bytes, json.length);
    checkInterrupt();
    files.publish();
    std::printf("Wrote %zu compute pipelines to %s\n", count, output.c_str());
}

inline int prepare(const fs::path &output) {
    std::signal(SIGINT, cancel);
    std::signal(SIGTERM, cancel);
    std::signal(SIGHUP, cancel);
    try {
        translate(fs::absolute(output));
    } catch (const std::exception &) {
        if (!interrupted) throw;
    }
    if (!interrupted) return 0;
    std::fputs("\nMetal archive preparation interrupted.\n", stderr);
    return 128 + interrupted;
}
} // namespace mc::archive
