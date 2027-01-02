// Compare the parallel phase-2/3 transducer with the independent two-pass
// algorithm, including original offsets, sentinels and malformed comments.
#include "compiler.metal"
#include <algorithm>
#include <cstdio>
#include <cstdlib>
#include <memory>
#include <random>
#include <string>
#include <tuple>
#include <vector>

using namespace mc;
using namespace mc::pp;

static size_t cases = 0;
static void check(const std::string &input, uint width, uint version = 199901) {
    ++cases;
    constexpr uint offset = 7;
    uint n = uint(input.size());
    uint end = offset + n;
    std::vector<uchar> raw(end + 2, '\\'), expected(end + 2, 0xAA), result = expected;
    std::vector<uint> original(end + 2, None), locations = original;
    std::copy(input.begin(), input.end(), raw.begin() + offset);
    raw[end] = 0;
    Source serial = {offset, n, None, {}, 0, 0, 0, version};
    Source parallel = {offset, n, None, {}, 3, (n + width - 1) / width, 0, version};
    normalize(serial, raw.data(), expected.data(), original.data());
    std::vector<NormalChunk> chunks(parallel.firstChunk + parallel.chunkCount);
    for (uint i = 0; i < parallel.chunkCount; ++i) {
        auto &b = chunks[parallel.firstChunk + i];
        b.base = offset;
        b.version = version;
        b.begin = offset + i * width;
        b.end = std::min(b.begin + width, end);
        for (uint j = NormStates; j; --j) summarizeNormal(b, raw.data(), j - 1);
    }
    prefixNormal(parallel, chunks.data(), result.data(), locations.data());
    for (uint i = parallel.chunkCount; i; --i)
        emitNormal(chunks[parallel.firstChunk + i - 1], raw.data(), result.data(), locations.data());
    auto stop = offset + serial.length + 1;
    if (serial.length != parallel.length || serial.diag.error != parallel.diag.error ||
        serial.diag.pos != parallel.diag.pos || result[end + 1] != 0xAA || locations[end + 1] != None ||
        !std::equal(expected.begin(), expected.begin() + stop, result.begin()) ||
        !std::equal(original.begin(), original.begin() + stop, locations.begin())) {
        std::fprintf(stderr, "normalization mismatch for %u bytes with chunk width %u\n", n, width);
        for (uint i = 0; i < std::min(n, 48u); ++i) std::fprintf(stderr, "%02x ", raw[offset + i]);
        std::fprintf(stderr, "\nexpected %u bytes, got %u\n", serial.length, parallel.length);
        std::exit(1);
    }
}

// Exercise the line kernels without a Metal device. Vary both the output
// alignment and the token where expansion must suspend for more space.
static void indexedLines() {
    std::string s = "  #define VALUE 42\r\n#define ADD(n) (n+VALUE)\n";
    // Every possible short copy and both sides of the queue threshold.
    for (uint n = 1; n <= MinCopy + 1; ++n) s += std::string(n, ';') + "\r\n";
    // Exercise rescan, argument prescan, recursive aliases and origins.
    s += R"(#define A B
#define B C
#define C 7
#define F ADD
#define I(x) x
#define TWICE(x) I(x) I(x)
#define X Y
#define Y X
#define NEXT __COUNTER__
#define LINE __LINE__
#define HASH #
TWICE(F(A)) I(NEXT) NEXT LINE
X Y HASH
)";
    for (uint n : {1, 7, 8, 9, 511, 512, 513, 1022, 1023, 1024, 1025}) {
        s += std::string(n, ';') + "\r\n" + std::string(n, '\t') + "\n";
        s += "   id\t/**/ ' ' \"  \\\" \"   u8'x'  1'0 1\\\r\n3    +  __COUNTER__\n";
        s += "  ADD(\n__LINE__)\n#if VALUE\n  foo   +\t b   + u8\"  \"  \n#endif\n";
    }
    // alpha19 and Key_39 share a macro bucket. Exercise both a hit
    // behind a collision and a miss with the same live head.
    s += "#define alpha19 11\n#define Key_39 8\nalpha19 + Key_39\n#undef alpha19\nalpha19 + 7\n";
    for (uint j = 0; j < 1100; ++j) s += "   a\t+b   +  c \n";
    s += std::string(1023, ';');

    constexpr uint start = 7;
    uint n = uint(s.size()), end = start + n, chunks = normalChunksFor(n);
    std::vector<uchar> raw(end + 1), text(end + 1);
    std::vector<uint> locations(end + 1), words(end + 1, None);
    std::copy(s.begin(), s.end(), raw.begin() + start);
    Source file = {start, n, None, {}, 0, 0, 0, C23};
    normalize(file, raw.data(), text.data(), locations.data());
    std::vector<NormalChunk> blocks(chunks);
    for (uint i = 0; i < chunks; ++i) {
        blocks[i].base = start;
        blocks[i].begin = start + i * NormSize;
        blocks[i].version = C23;
    }
    for (uint i = chunks * NormSize; i; --i)
        indexSourceLines(blocks.data(), &file, text.data(), words.data(), i - 1);

    auto state = std::make_unique<State>();
    std::vector<Lexeme> stream(streamSpace(InitialTokens));
    uint active = 0, limit = 2 * n;
    auto run = [&](bool indexed, uint base, uint capacity, bool exhaust = false) {
        file.chunkCount = indexed ? chunks : 0;
        Job job = {};
        job.preamble = None;
        job.version = C23;
        job.useCaches = indexed;
        job.streamCapacity = InitialTokens;
        job.base = base;
        job.capacity = capacity;
        uint expansions = 0, cached = 0;
        std::vector<uchar> out(base + limit + 2, 0xAA);
        std::vector<uint> origins(out.size(), None), copies(out.size() / MinCopy);
        for (;;) {
            preprocessSources(&file, text.data(), locations.data(), &active, state.get(), &job,
                              out.data(), origins.data(), nullptr, raw.data(), stream.data(),
                              words.data(), copies.data(), 0);
            expansions += job.work.expansions;
            cached += job.work.cached;
            if (job.queued > job.capacity / MinCopy || (!indexed && job.queued)) std::abort();
            for (uint i = LineWorkers; i; --i)
                copySourceLines(&job, &active, copies.data(), words.data(), text.data(), locations.data(),
                                out.data(), origins.data(), i - 1);
            if (exhaust ? job.status == Failed && job.diag.error == PPLimit : job.status == Done) break;
            if (job.status != Grow || job.capacity == limit) std::abort();
            job.capacity = limit;
            if (exhaust) state->steps = MaxSteps - 5;
        }
        if (!exhaust && (!expansions || cached != (indexed ? expansions : 0))) std::abort();
        return std::make_tuple(std::move(out), std::move(origins), job.written, expansions,
                               state->steps, state->counter, job.diag.pos);
    };
    // Resume with a few steps left. A skipped prefix must still report
    // the exact first token past the step limit.
    if (run(true, 3, 1, true) != run(false, 3, 1, true)) std::abort();
    for (uint base = 0; base < MinCopy; ++base) {
        auto expected = run(false, base, limit);
        for (uint capacity : {1u, 2u, 3u, 5u, 7u, 8u, 9u, 14u, 20u, 27u, 35u, 44u, 54u,
                              64u, 1023u, 2048u, 4096u, 8192u, 13000u, limit}) {
            if (run(true, base, capacity) != expected) {
                std::fprintf(stderr, "line expansion mismatch at offset %u capacity %u\n", base, capacity);
                std::exit(1);
            }
        }
    }
    std::puts("ok   indexed lines, reverse copies, macro state, output resumes and sentinel origins");
}

int main() {
    indexedLines();
    constexpr char alphabet[] = "a/*\\\r\n'\"";
    for (uint length = 0; length <= 5; ++length) {
        for (uint word = 0; word < (1u << (3 * length)); ++word) {
            std::string s(length, ' ');
            for (uint j = 0; j < length; ++j) s[j] = alphabet[(word >> (j * 3)) & 7];
            check(s, 1);
        }
    }
    std::mt19937 rng(734211);
    for (uint i = 0; i < 28; ++i) {
        uint base = i < 8 ? uint(NormThreshold) : 65536u;
        std::string s(base + (i ? rng() % 8734 : 0u), ' ');
        for (auto &c : s) {
            auto x = rng();
            c = x % 5 ? alphabet[x % 8] : char(x >> 24);
        }
        check(s, NormSize);
        check(s, NormSize, C23);
        constexpr char numeric[] = "09aAu8$pPeE+x.-_\\\r\n//*'\" ";
        for (auto &c : s) c = numeric[rng() % (sizeof(numeric) - 1)];
        check(s, 1 + rng() % NormSize, C23);
    }
    std::string splices;
    for (uint j = 0; j < 35000; ++j) splices += "\\\r\n";
    check("/" + splices + "* tail *" + splices + "/", NormSize);
    check("/" + splices, NormSize);
    check("/" + splices + "* missing", NormSize);
    check(splices, NormSize);
    for (uint width : {1u, uint(NormSize)}) {
        check("0xA'" + splices + "B/**/ + u8'/'/**/ + 1e+1'0 // tail", width, C23);
        check("u8'/' /* end */ 1'" + splices + "/'/* open", width, C23);
    }
    std::printf("ok   %zu normalizations, compacted bytes, source maps and comment diagnostics\n", cases);
}
