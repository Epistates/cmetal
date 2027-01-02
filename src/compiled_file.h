#pragma once

#include "session.h"

namespace mc {
// A read-only view of one successful result, valid until the next
// compile. Reports and cross-file inlining share the same source names,
// relocation bounds and arm64 branch checks.
class CompiledFile {
    const Arena &arena;
    const File &file;
    std::string_view source;
    uint level;

public:
    CompiledFile(const Compiler &compiler, uint slot, std::string_view source)
        : arena(compiler.arena), file(arena.files.data[slot]), source(source), level(compiler.code.optimize) {}

    uint size() const { return file.unit.symbols; }
    const Symbol &symbol(uint i) const { return arena.symbols.data[file.base.symbol + i]; }
    const Body &body(uint i) const { return arena.bodies.data[file.base.symbol + i]; }

    std::string_view identifier(const Symbol &f) const {
        if (f.name >= file.unit.tokens) throw std::runtime_error("invalid function name index");
        Token t = arena.tokens.data[file.base.source + f.name];
        if (t.pos > source.size() || t.value > source.size() - t.pos)
            throw std::runtime_error("invalid function name range");
        return source.substr(t.pos, t.value);
    }

    void copyLeaf(uint i, Op *dest) const {
        const auto &f = symbol(i);
        const auto &b = body(i);
        uint n = b.leaf & 255, limit = irLimit(f);
        size_t start = size_t(file.base.ir) + f.irBase + b.ops;
        if (!n || n > MaxLeafOps || b.ops > limit || n > limit - b.ops || start + n > arena.ir.capacity)
            throw std::runtime_error("invalid inline body");
        std::copy_n(arena.ir.data + start, n, dest);
    }

    // A shared tail exit has one branch relocation even when several
    // IR calls reach it. Indirect calls have none.
    template<class Visit>
    void branches(uint i, Visit visit) const {
        const auto &f = symbol(i);
        const auto &b = body(i);
        uint start = codeStart(f);
        if (start > file.unit.tokens || b.relocs > file.unit.tokens - start ||
            size_t(file.base.code) + f.codeBase + b.words > arena.code.capacity)
            throw std::runtime_error("invalid function range");
        for (uint j = 0; j < b.relocs; ++j) {
            Reloc r = arena.relocs.data[file.base.source + start + j];
            if (r.target & (LiteralFlag | ObjectFlag)) continue;
            if (r.word >= b.words || (!(r.target & RuntimeFlag) && r.target >= size()))
                throw std::runtime_error("invalid branch relocation");
            uint word = arena.code.data[file.base.code + f.codeBase + r.word];
            if (word != 0x94000000u && word != 0x14000000u)
                throw std::runtime_error("invalid direct branch instruction");
            visit(r, word == 0x94000000u);
        }
    }

    std::string facts(const fs::path &path) const {
        @autoreleasepool {
            NSString *input = [NSString stringWithUTF8String:path.c_str()];
            if (!input) throw std::runtime_error("--facts needs UTF-8 file names");
            const Unit &u = file.unit;
            // Read the names that reached the linker, including asm labels
            // and compiler helpers. The C identifier alone can be misleading.
            const uint *object = arena.object.data + file.base.object;
            uint table = symbolStart(u);
            size_t strings = table + 16 * size_t(u.symbolCount);
            if (strings + u.stringSize > u.objectSize)
                throw std::runtime_error("invalid symbol table in function report");
            const char *names = reinterpret_cast<const char *>(object) + strings;
            auto symbolName = [&](uint index) -> NSString * {
                if (index >= u.symbolCount) throw std::runtime_error("invalid function symbol");
                uint offset = object[table / 4 + index * 4];
                if (offset >= u.stringSize || !std::memchr(names + offset, 0, u.stringSize - offset))
                    throw std::runtime_error("invalid function symbol name");
                NSString *name = [NSString stringWithUTF8String:names + offset];
                if (!name) throw std::runtime_error("invalid function symbol encoding");
                return name;
            };
            auto *functions = [NSMutableArray arrayWithCapacity:u.definitions];
            for (uint i = 0; i < u.symbols; ++i) {
                const auto &f = symbol(i);
                if (f.storage != Routine || !f.begin) continue;
                auto id = identifier(f);
                NSString *name = [[NSString alloc] initWithBytes:id.data()
                                                          length:id.size() encoding:NSUTF8StringEncoding];
                if (!name) throw std::runtime_error("invalid function name encoding");
                const auto &b = body(i);
                // Unused bodies may have been cleared by layout. Report only
                // their disposition. A C inline definition can require an import.
                if (f.inlineOnly || !b.used) {
                    [functions addObject:@{@"name": name, @"status": f.inlineOnly ? @"inline_only" : @"discarded"}];
                } else {
                    auto *calls = [NSMutableArray array];
                    branches(i, [&](Reloc r, bool link) {
                        uint index = r.target & RuntimeFlag ? u.helperSymbols[r.target & 3] : body(r.target).symbol;
                        NSString *target = symbolName(index);
                        bool defined = (object[table / 4 + index * 4 + 1] & 0xff00u) != 0; // n_sect
                        [calls addObject:@{@"offset": @(4 * r.word), @"op": link ? @"bl" : @"b",
                                           @"target": target, @"defined_here": @(defined)}];
                    });
                    [functions addObject:@{@"name": name, @"symbol": symbolName(b.symbol), @"status": @"emitted",
                                           @"code_bytes": @(4 * b.words), @"direct_branches": calls,
                                           @"calls": @(b.calls), @"tail_calls": @(b.tailCalls),
                                           @"constant_folds": @(b.folds), @"dead_stores": @(b.deadStores)}];
                }
            }
            NSDictionary *row = @{@"cmetal_facts": @1, @"input": input, @"opt": @(level),
                                  @"inlined_calls": @(u.inlinedCalls), @"cross_file_inlines": @(u.importedCalls),
                                  @"functions": functions};
            NSData *json = [NSJSONSerialization dataWithJSONObject:row options:NSJSONWritingSortedKeys error:nullptr];
            if (!json) throw std::runtime_error("cannot encode function facts");
            return std::string(static_cast<const char *>(json.bytes), json.length) + '\n';
        }
    }
};

inline std::string functionFacts(const Session &session, bool verify, uint slot,
                                 const fs::path &path, std::string_view source) {
    auto report = CompiledFile(session.compiler, slot, source).facts(path);
    if (verify && report != CompiledFile(session.reference, 0, source).facts(path))
        throw VerificationFailure("Metal/CPU facts mismatch for " + path.string());
    return report;
}
} // namespace mc
