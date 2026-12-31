// Compare the parallel phase-2/3 transducer with the independent two-pass
// algorithm, including original offsets, sentinels and malformed comments.
#include "normalize.h"
#include <algorithm>
#include <cstdio>
#include <cstdlib>
#include <random>
#include <string>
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

int main() {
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
        std::string s(NormThreshold + (i ? rng() % 8734 : 0u), ' ');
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
