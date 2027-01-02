#include "cmetal.h"
#include "commands.h"
#include <climits>
#include <mutex>

extern "C" const char cmetal_shader_bytes[];
extern "C" const size_t cmetal_shader_size;

std::string_view mc::compilerLibrary() { return {cmetal_shader_bytes, cmetal_shader_size}; }

struct cmetal_session {
    std::mutex lock;
    mc::Session driver;
    cmetal_session(uint32_t mode, const char *path)
        : driver(mode == CMETAL_MODE_CPU, mode == CMETAL_MODE_VERIFY, path) {}
};

struct cmetal_result {
    int32_t status = 1;
    std::string object, out, err;
    uint64_t pipelines = 0, allocations = 0;
    std::vector<cmetal_result> children;
    cmetal_batch_stats counts = {};
};

namespace {
cmetal_result *failureResult(const char *message) noexcept {
    try {
        auto result = std::make_unique<cmetal_result>();
        result->err = std::string("cmetal: error: ") + message + "\n";
        return result.release();
    } catch (...) {
        return nullptr;
    }
}

void checkString(const char *value) {
    if (!value || ![NSString stringWithUTF8String:value])
        throw std::runtime_error("expected a non-null UTF-8 string");
}

struct MemoryRequest {
    const cmetal_source *sources;
    size_t count;
    bool batch;
};

const char *invalidSource(const cmetal_source &s) {
    if (!s.filename || ![NSString stringWithUTF8String:s.filename]) return "expected a non-null UTF-8 string";
    if (!*s.filename) return "expected a source filename";
    if (s.size > mc::MaxSource) return "expected at most 16 MiB of source";
    if (s.size && !s.data) return "missing source bytes";
    return nullptr;
}

int perform(mc::Session &driver, const MemoryRequest *input, size_t argc, const char *const *argv,
            mc::CapturedStream &out, mc::CapturedStream &err, cmetal_result &result) {
    if (argc >= INT_MAX || (argc && !argv)) throw std::runtime_error("invalid compiler argument vector");
    std::vector<const char *> arguments;
    arguments.reserve(argc + 1);
    arguments.push_back("cmetal");
    for (size_t i = 0; i < argc; ++i) {
        checkString(argv[i]);
        arguments.push_back(argv[i]);
    }

    mc::Options opts;
    opts.cpu = driver.cpu;
    opts.verify = driver.verify;
    opts.compileOnly = input != nullptr;
    // Amortize queue submissions for independent sources. Parsing can
    // override this limit. File requests keep the ordinary CLI default.
    if (input && input->batch && !driver.cpu) opts.batchSize = mc::MaxBatchFiles;
    opts.parse(int(arguments.size()), arguments.data(), true);
    if (!input) return mc::execute(opts, &driver, out.file(), err.file());

    if (opts.help || opts.showVersion || !opts.inputs.empty() || !opts.lists.empty() || opts.deps.enabled ||
        !opts.objectsOnly() || !opts.output.empty() || !opts.outdir.empty())
        throw std::runtime_error("in-memory compilation accepts only compilation flags");
    if (input->count && !input->sources) throw std::runtime_error("missing source array");
    if (input->batch) result.children.resize(input->count);
    std::vector<mc::MemoryInput> buffers;
    buffers.reserve(input->count);
    opts.inputs.reserve(input->count);
    for (size_t i = 0; i < input->count; ++i) {
        const auto &s = input->sources[i];
        auto &item = input->batch ? result.children[i] : result;
        if (auto *message = invalidSource(s)) {
            item.err = std::string("cmetal: error: ") + message + "\n";
            continue;
        }
        opts.inputs.emplace_back(s.filename);
        std::string_view source{s.data ? static_cast<const char *>(s.data) : "", s.size};
        buffers.push_back({source, item.object, item.out, item.err});
    }
    if (!buffers.empty()) {
        mc::BuildFiles files;
        mc::Dependencies deps(opts);
        std::vector<mc::fs::path> objects;
        std::string text;
        FILE *log = opts.profile || opts.stats ? err.file() : nullptr;
        if (!mc::compile(opts, driver, files, deps, objects, text, log, nullptr, buffers.data()))
            throw std::runtime_error("unexpected in-memory compilation failure");
    }
    if (!input->batch) return result.err.empty() ? 0 : 1;
    for (auto &child : result.children) child.status = child.err.empty() ? 0 : 1;
    auto counts = driver.compiler.counts;
    result.counts = {counts.compilations, counts.retries, counts.dispatches, counts.splits, counts.submissions};
    return 0;
}

cmetal_result *request(cmetal_session *session, const MemoryRequest *input, size_t argc,
                       const char *const *argv) noexcept {
    @autoreleasepool {
        try {
            if (!session) return failureResult("missing compiler session");
            std::lock_guard<std::mutex> guard(session->lock);
            auto &driver = session->driver;
            auto result = std::make_unique<cmetal_result>();
            mc::CapturedStream out, err;
            driver.compiler.beginRequest({}, nullptr);
            try {
                result->status = perform(driver, input, argc, argv, out, err, *result);
            } catch (const std::exception &e) {
                driver.compiler.endEncoding();
                std::fprintf(err.file(), "cmetal: error: %s\n", e.what());
            } catch (...) {
                driver.compiler.endEncoding();
                std::fputs("cmetal: error: unexpected compiler exception\n", err.file());
            }
            if (result->status) {
                result->children.clear();
                result->object.clear();
                result->out.clear();
            }
            result->pipelines = driver.compiler.pipelineCount();
            result->allocations = driver.compiler.bufferAllocations();
            if (auto output = out.closeBytes(); !output.empty()) result->out.assign(output);
            if (auto log = err.closeBytes(); !log.empty()) result->err.insert(0, log);
            return result.release();
        } catch (const std::exception &e) {
            return failureResult(e.what());
        } catch (...) {
            return failureResult("could not complete compiler request");
        }
    }
}

cmetal_bytes view(const std::string &bytes) {
    if (bytes.empty()) return {};
    return {reinterpret_cast<const uint8_t *>(bytes.data()), bytes.size()};
}
} // namespace

uint32_t cmetal_abi_version() { return CMETAL_ABI_VERSION; }
const char *cmetal_version() { return mc::Version; }

cmetal_session *cmetal_session_create(uint32_t mode, const char *path, cmetal_result **error) {
    if (error) *error = nullptr;
    @autoreleasepool {
        try {
            if (mode != CMETAL_MODE_METAL && mode != CMETAL_MODE_CPU && mode != CMETAL_MODE_VERIFY)
                throw std::runtime_error("unknown compiler execution mode");
            if (path && mode != CMETAL_MODE_CPU) checkString(path);
            return new cmetal_session(mode, path);
        } catch (const std::exception &e) {
            if (error) *error = failureResult(e.what());
        } catch (...) {
            if (error) *error = failureResult("could not create compiler session");
        }
        return nullptr;
    }
}

void cmetal_session_destroy(cmetal_session *session) {
    @autoreleasepool { delete session; }
}

cmetal_result *cmetal_compile(cmetal_session *session, const char *filename, const void *source,
                              size_t length, size_t argc, const char *const *argv) {
    cmetal_source buffer{filename, source, length};
    MemoryRequest input{&buffer, 1, false};
    return request(session, &input, argc, argv);
}

cmetal_result *cmetal_compile_batch(cmetal_session *session, size_t count, const cmetal_source *sources,
                                    size_t argc, const char *const *argv) {
    MemoryRequest input{sources, count, true};
    return request(session, &input, argc, argv);
}

size_t cmetal_result_count(const cmetal_result *result) {
    return result ? result->children.size() : 0;
}

const cmetal_result *cmetal_result_at(const cmetal_result *result, size_t index) {
    return index < cmetal_result_count(result) ? &result->children[index] : nullptr;
}

cmetal_batch_stats cmetal_result_batch_stats(const cmetal_result *result) {
    return result ? result->counts : cmetal_batch_stats{};
}

cmetal_result *cmetal_run(cmetal_session *session, size_t argc, const char *const *argv) {
    return request(session, nullptr, argc, argv);
}

int32_t cmetal_result_status(const cmetal_result *result) { return result ? result->status : -1; }
cmetal_bytes cmetal_result_object(const cmetal_result *result) { return result ? view(result->object) : cmetal_bytes{}; }
cmetal_bytes cmetal_result_stdout(const cmetal_result *result) { return result ? view(result->out) : cmetal_bytes{}; }
cmetal_bytes cmetal_result_stderr(const cmetal_result *result) { return result ? view(result->err) : cmetal_bytes{}; }
uint64_t cmetal_result_pipelines(const cmetal_result *result) { return result ? result->pipelines : 0; }
uint64_t cmetal_result_allocations(const cmetal_result *result) { return result ? result->allocations : 0; }
void cmetal_result_destroy(cmetal_result *result) { delete result; }
