// Differential check of parallel composition. Feed each block directly
// through the byte automaton starting in every possible lexical state.
#include "lexer.h"
#include <algorithm>
#include <cstdio>
#include <cstdlib>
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
    for (uint i = 0; i < n; ++i) summarize(&unit, bytes, chunks.data() + base, i);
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
    Unit serial = {};
    serial.size = unit.size;
    prefix(&serial, chunks.data() + base, nullptr, 0);
    require(unit.diag.error == serial.diag.error && unit.diag.pos == serial.diag.pos,
            "file diagnostic", unit.size, pos.state);
    return uint(blocks.size()) * States;
}

int main() {
    constexpr uint blockBytes = ChunksPerBlock * ChunkSize;
    std::mt19937 rng(8929);
    std::string alphabet = "az._19e+-{}[]/**/'\"\\\\\n\t#<>=>><=;\r";
    uint transitions = 0;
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
    std::printf("ok   %u composed transitions, all %u lexer states and every chunk prefix through 16 MiB\n",
                transitions, uint(States));
}
