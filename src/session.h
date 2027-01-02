#pragma once

#include "driver.h"

namespace mc {
struct Session {
    bool cpu, verify;
    Compiler compiler, reference;
    Session(bool useCPU, bool compare, const char *archivePath = nullptr)
        : cpu(useCPU), verify(compare),
          compiler(useCPU, archivePath, useCPU ? std::getenv("CMETAL_CPU_JOBS") : nullptr, compare),
          reference(true) {}
};

// Complete one request before reading another. A fresh autorelease pool,
// option set, source store and diagnostics belong to each request. Only
// the Metal device, pipelines, queue and compiler buffers outlive it.
class CapturedStream {
    char *data = nullptr;
    size_t length = 0;
    FILE *stream = nullptr;
public:
    CapturedStream() = default;
    ~CapturedStream() {
        if (stream) std::fclose(stream);
        std::free(data);
    }
    CapturedStream(const CapturedStream &) = delete;
    CapturedStream &operator=(const CapturedStream &) = delete;
    // Most in-memory requests fill the owned object or diagnostic directly.
    // Open a stream only if the driver actually needs a FILE.
    FILE *file() {
        if (!stream) stream = open_memstream(&data, &length);
        if (!stream) throw std::runtime_error("cannot capture compiler output");
        return stream;
    }
    std::string_view closeBytes() {
        if (!stream) return {};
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
} // namespace mc
