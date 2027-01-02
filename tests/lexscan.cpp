// Differential check of parallel composition. Feed each block directly
// through the byte automaton starting in every possible lexical state.
#include "lexer.h"
#include <algorithm>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <random>
#include <string>
#include <vector>

using namespace mc;

static void require(bool ok, const char *test, uint at, uint state) {
    if (!ok) {
        std::fprintf(stderr, "%s mismatch at byte %u in state %u\n", test, at, state);
        std::exit(1);
    }
}

static LexCursor walk(const std::string &input, uint begin, uint end, LexCursor pos, uint version) {
    auto *bytes = reinterpret_cast<const uchar *>(input.c_str());
    for (uint i = begin; i < end; ++i) {
        uint token = step(pos.state, bytes + i, uint(input.size()) - i, version);
        if (token) ++pos.count;
        if (token == '{') ++pos.depth;
        if (token == '}') --pos.depth;
    }
    return pos;
}

static bool equal(LexCursor a, LexCursor b) {
    return a.state == b.state && a.count == b.count && a.depth == b.depth;
}

struct SavedKinds {
    uint kinds[ChunkSize];
    uint guard;
};

static void checkTokens(const Unit &unit, const uchar *bytes, Chunk *chunks, uint id,
                        const SavedKinds &saved) {
    auto &c = chunks[id];
    uint begin = id * ChunkSize, end = std::min(unit.size, begin + ChunkSize);
    require(!saved.guard, "saved kind bounds", begin, c.state);
    uint state = c.state;
    for (uint i = begin; i < end; ++i)
        require(saved.kinds[i - begin] == step(state, bytes + i, unit.size - i, unit.version),
                "saved kind", i, state);
    if (unit.diag.error) return;

    // Compare one chunk at a time, even with 16 MiB of one-byte tokens.
    uint first = c.first;
    c.first = 0;
    Token expected[ChunkSize + 1] = {}, actual[ChunkSize + 1] = {};
    tokenize(&unit, bytes, chunks, expected, id);
    auto flags = c.flags;
    int net = c.net, minimum = c.minimum;
    tokenize(&unit, bytes, chunks, actual, id, reinterpret_cast<const uchar *>(&saved));
    require(!std::memcmp(expected, actual, sizeof(expected)), "cached token", begin, c.state);
    require(flags == c.flags && net == c.net && minimum == c.minimum, "cached flags", begin, c.state);
    c.first = first;
}

static uint check(const std::string &input, uint version = 199901) {
    Unit unit = {};
    unit.size = uint(input.size());
    unit.version = version;
    uint n = chunksFor(unit.size);
    // Deliberate offsets catch confusion between global and file-relative indices.
    constexpr uint base = 3;
    std::vector<Chunk> chunks(n + base);
    std::vector<LexBlock> blocks((n + ChunksPerBlock - 1) / ChunksPerBlock);
    auto *bytes = reinterpret_cast<const uchar *>(input.c_str());
    for (uint i = 0; i < n; ++i) {
        summarize(&unit, bytes, chunks.data() + base, i);
        uint start = i * ChunkSize;
        for (uint entry = 0; entry < States; ++entry) {
            uint t = chunks[base + i].transition[entry];
            auto expected = walk(input, start, std::min(unit.size, start + ChunkSize), {entry, 0, 0}, version);
            require(equal({t & 255, (t >> 8) & 255, int(t >> 16) - int(ChunkSize)}, expected),
                    "chunk transition", start, entry);
        }
    }
    for (uint i = 0; i < blocks.size(); ++i) {
        auto &b = blocks[i];
        uint local = i * ChunksPerBlock;
        b.firstChunk = base + local;
        b.chunkCount = std::min(n - local, uint(ChunksPerBlock));
        for (uint entry = 0; entry < States; ++entry) {
            summarizeBlock(chunks.data(), b, entry);
            uint start = local * ChunkSize;
            uint end = std::min(unit.size, (local + b.chunkCount) * ChunkSize);
            auto expected = walk(input, start, end, {entry, 0, 0}, version);
            require(equal(b.exits[entry], expected), "block transition", start, entry);
        }
    }

    prefix(&unit, chunks.data() + base, blocks.data(), uint(blocks.size()));
    for (auto &b : blocks) scanRange(chunks.data() + b.firstChunk, b.chunkCount, b.start);
    LexCursor pos = {Plain, 0, 0};
    for (uint i = 0; i < n; ++i) {
        uint start = i * ChunkSize;
        if (i % ChunksPerBlock == 0)
            require(equal(blocks[i / ChunksPerBlock].start, pos), "block prefix", start, pos.state);
        const auto &c = chunks[base + i];
        require(equal({c.state, c.first, c.depth}, pos), "chunk prefix", start, pos.state);
        auto after = walk(input, start, std::min(unit.size, start + ChunkSize), pos, version);
        require(c.count == after.count - pos.count, "chunk tokens", start, pos.state);
        pos = after;
    }
    require(unit.tokens == pos.count, "file tokens", unit.size, pos.state);
    // Small GPU inputs scan the chunk table without block summaries.
    Unit flat = {};
    flat.size = unit.size;
    prefix(&flat, chunks.data() + base, nullptr, 0);
    require(unit.tokens == flat.tokens && unit.diag.error == flat.diag.error && unit.diag.pos == flat.diag.pos,
            "flat prefix", unit.size, pos.state);
    Unit serial = {};
    serial.size = unit.size;
    serial.version = version;
    std::vector<Chunk> direct(n);
    std::vector<SavedKinds> saved(n);
    serialPrefix(&serial, bytes, direct.data(), saved.data());
    for (uint i = 0; i < n; ++i) {
        auto &a = direct[i], &b = chunks[base + i];
        require(a.state == b.state && a.first == b.first && a.count == b.count && a.depth == b.depth,
                "serial prefix", i * ChunkSize, b.state);
        checkTokens(serial, bytes, direct.data(), i, saved[i]);
    }
    require(unit.tokens == serial.tokens, "serial tokens", unit.size, pos.state);
    require(unit.diag.error == serial.diag.error && unit.diag.pos == serial.diag.pos,
            "file diagnostic", unit.size, pos.state);
    return uint(blocks.size()) * States;
}

// SwiftMetal's adjacent-byte test adapted to the C scanner. Pairs can
// start a comment, change a number or consume the first byte of the
// following vector. Compare the cached stream with the scalar automaton.
static void checkPairs() {
    for (uint boundary : {8u, 16u, 32u, 64u, uint(ChunkSize)}) {
        std::string text(ChunkSize * 2, ' ');
        // Exercise pairs inside a single vector, both incoming word
        // states and transitions between scalar and vector processing.
        if (boundary == 32) text.replace(0, boundary - 1, boundary - 1, 'a');
        if (boundary == 64) text.replace(0, boundary - 1, boundary - 1, '1');
        text.replace(boundary + 1, 10, boundary == 16 ? "8'4e+3{};\n" : "81x y2{};\n");
        auto *bytes = reinterpret_cast<const uchar *>(text.c_str());
        for (uint pair = 0; pair < 65536; ++pair) {
            text[boundary - 1] = char(pair >> 8);
            text[boundary] = char(pair);
            Unit unit = {};
            unit.size = uint(text.size());
            unit.version = C23;
            Chunk chunks[2] = {};
            SavedKinds saved[2] = {};
            serialPrefix(&unit, bytes, chunks, saved);
            LexCursor pos = {Plain, 0, 0};
            for (uint i = 0; i < 2; ++i) {
                const Chunk &chunk = chunks[i];
                require(equal({chunk.state, chunk.first, chunk.depth}, pos), "pair prefix", pair, i);
                for (uint j = 0; j < ChunkSize; ++j) {
                    uint at = i * ChunkSize + j;
                    uint k = step(pos.state, bytes + at, unit.size - at, unit.version);
                    require(k == saved[i].kinds[j], "pair token", pair, at);
                    pos.count += k != 0;
                    pos.depth += int(k == '{') - int(k == '}');
                }
                require(!saved[i].guard && pos.count == chunk.first + chunk.count,
                        "pair count", pair, i);
            }
            Unit expected = {};
            expected.size = unit.size;
            finishPrefix(&expected, pos);
            require(unit.tokens == expected.tokens && unit.diag.error == expected.diag.error &&
                    unit.diag.pos == expected.diag.pos, "pair result", pair, boundary);
        }
    }
    std::puts("ok   65,536 adjacent byte pairs at five offsets within and across vectors and chunks");
}

int main() {
    checkPairs();
    constexpr uint blockBytes = ChunksPerBlock * ChunkSize;
    std::mt19937 rng(8929);
    std::string alphabet = "az._19e+-{}[]/**/'\"\\\\\n\t#<>=>><=;\r";
    uint transitions = 0;
    for (uint size = 0; size <= 8; ++size) {
        transitions += check(std::string(size, '}'));
        transitions += check(std::string("u8'{'/**", size), C23);
    }
    for (uint boundary : {uint(ChunkSize), blockBytes, uint(BlockThreshold), uint(BatchBytes)}) {
        for (int offset = -2; offset <= 2; ++offset) {
            std::string input(boundary + offset, ' ');
            for (auto &c : input) c = alphabet[rng() % alphabet.size()];
            transitions += check(input);
        }
    }
    std::string prefixed;
    for (uint i = 0; i < 256; ++i) {
        prefixed.append((i - uint(prefixed.size())) % ChunkSize, ' ');
        prefixed += "u8\"{\\\"}\" u\"雪\" U'1' u'\\xFF' U\"🍏\"; ";
    }
    transitions += check(prefixed);
    transitions += check(prefixed, 201112);
    std::string separated;
    for (uint i = 0; i < 2 * ChunkSize; ++i) {
        separated.append((i - uint(separated.size())) % ChunkSize, ' ');
        separated += "1'234 + u8'{' + u8'\\n' + 0x1'a.fp1'0 + 1e-1'0; ";
    }
    transitions += check(separated, C23);
    transitions += check(std::string(MaxSource, '{'));
    transitions += check(std::string(2 * BlockThreshold + 1, '}'));
    transitions += check("/*" + std::string(BlockThreshold, '*') + "/straddle");
    transitions += check("\"" + std::string(BlockThreshold, '\\') + "\\");
    std::printf("ok   %u composed transitions, all %u lexer states, prefixes and cached tokens through 16 MiB\n",
                transitions, uint(States));
}
