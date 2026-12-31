#pragma once
#include "driver.h"
#include <fcntl.h>
#include <iostream>
#include <unistd.h>

namespace mc {
struct Session {
    bool cpu, verify;
    Compiler compiler, reference;
    Session(bool useCPU, bool compare) : cpu(useCPU), verify(compare), compiler(useCPU), reference(true) {}
};

// Complete one request before reading another. A fresh autorelease pool,
// option set, source store and diagnostics belong to each request. Only
// the Metal device, pipelines, queue and compiler buffers outlive it.
class CapturedStream {
    char *data = nullptr;
    size_t length = 0;
    FILE *stream = open_memstream(&data, &length);
public:
    CapturedStream() {
        if (!stream) throw std::runtime_error("cannot capture compiler output");
    }
    ~CapturedStream() {
        if (stream) std::fclose(stream);
        std::free(data);
    }
    CapturedStream(const CapturedStream &) = delete;
    CapturedStream &operator=(const CapturedStream &) = delete;
    FILE *file() const { return stream; }
    std::string_view closeBytes() {
        int status = std::fclose(stream);
        stream = nullptr;
        if (status) throw std::runtime_error("cannot finish compiler output");
        return {data ? data : "", length};
    }
    void finish(NSMutableDictionary *reply, NSString *key) {
        closeBytes();
        NSData *bytes = [NSData dataWithBytes:data length:length];
        NSString *text = [[NSString alloc] initWithData:bytes encoding:NSUTF8StringEncoding];
        if (text) reply[key] = text;
        else reply[[key stringByAppendingString:@"Base64"]] = [bytes base64EncodedStringWithOptions:0];
    }
};

inline const char *workerString(id value) {
    if (![value isKindOfClass:NSString.class])
        throw std::runtime_error("expected a string");
    NSString *text = value;
    const char *s = text.UTF8String;
    if (!s || std::strlen(s) != [text lengthOfBytesUsingEncoding:NSUTF8StringEncoding])
        throw std::runtime_error("expected UTF-8 text without embedded NULs");
    return s;
}

using RunCommand = int (*)(int, const char *const *, Session *, FILE *, FILE *);

inline void workerRequest(const std::string &line, Session &session, RunCommand run, int original) {
    CapturedStream out, err;
    NSMutableDictionary *reply = [NSMutableDictionary dictionary];
    int status = 1;
    bool changed = false;
    session.compiler.beginRequest({}, nullptr);
    try {
        NSData *bytes = [NSData dataWithBytesNoCopy:const_cast<char *>(line.data())
                                             length:line.size() freeWhenDone:NO];
        id request = [NSJSONSerialization JSONObjectWithData:bytes options:0 error:nullptr];
        id args = request;
        if ([request isKindOfClass:NSDictionary.class]) {
            NSDictionary *object = request;
            if (object[@"id"]) reply[@"id"] = object[@"id"];
            args = object[@"args"];
            if (object[@"directory"]) {
                const char *path = workerString(object[@"directory"]);
                if (chdir(path)) throw std::runtime_error(std::string("cannot change directory to ") + path);
                changed = true;
            }
        }
        if (![args isKindOfClass:NSArray.class])
            throw std::runtime_error("expected a JSON argument array or an object with args");
        std::vector<const char *> argv = {"metalc"};
        for (id value in (NSArray *)args) argv.push_back(workerString(value));
        status = run(int(argv.size()), argv.data(), &session, out.file(), err.file());
    } catch (const std::exception &e) {
        session.compiler.endEncoding();
        std::fprintf(err.file(), "metalc: error: %s\n", e.what());
    }
    if (changed && fchdir(original)) throw std::runtime_error("cannot restore worker directory");
    reply[@"status"] = @(status);
    reply[@"pipelines"] = @(session.compiler.pipelineCount());
    reply[@"allocations"] = @(session.compiler.bufferAllocations());
    out.finish(reply, @"stdout");
    err.finish(reply, @"stderr");
    NSData *json = [NSJSONSerialization dataWithJSONObject:reply options:0 error:nullptr];
    if (!json || std::fwrite(json.bytes, 1, json.length, stdout) != json.length ||
        std::fputc('\n', stdout) == EOF || std::fflush(stdout))
        throw std::runtime_error("cannot send worker response");
}

inline int serve(bool cpu, bool verify, RunCommand run) {
    Session session(cpu, verify);
    int original = open(".", O_RDONLY | O_DIRECTORY | O_CLOEXEC);
    if (original < 0) throw std::runtime_error("cannot open worker directory");
    std::string line;
    while (std::getline(std::cin, line)) {
        @autoreleasepool { workerRequest(line, session, run, original); }
    }
    close(original);
    if (std::cin.bad()) throw std::runtime_error("cannot read worker request");
    return 0;
}
} // namespace mc
