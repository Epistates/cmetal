#pragma once

#include <charconv>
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
        const Unit &u = file.unit;
        // Write the fixed fields in sorted order, without building a tree
        // of collections and boxed numbers for every function and branch.
        std::string row;
        row.reserve(128 + path.native().size() + 160 * size_t(u.definitions));
        auto number = [&](uint value) {
            char digits[10];
            row.append(digits, std::to_chars(digits, digits + sizeof(digits), value).ptr);
        };
        auto quote = [&](std::string_view text, const char *invalid) {
            // Identifiers, Darwin symbols and simple filenames are ASCII.
            // Keep Foundation's escaping and UTF-8 checks for other strings.
            if (std::all_of(text.begin(), text.end(), [](unsigned char c) {
                return c >= 32 && c < 127 && c != '"' && c != '\\' && c != '/';
            })) {
                row += '"';
                row += text;
                row += '"';
                return;
            }
            @autoreleasepool {
                NSString *name = [[NSString alloc] initWithBytes:text.data()
                                                          length:text.size() encoding:NSUTF8StringEncoding];
                if (!name) throw std::runtime_error(invalid);
                NSData *json = [NSJSONSerialization dataWithJSONObject:name
                                    options:NSJSONWritingFragmentsAllowed error:nullptr];
                if (!json) throw std::runtime_error("cannot encode function facts");
                row.append(static_cast<const char *>(json.bytes), json.length);
            }
        };
        // Read the names that reached the linker, including asm labels
        // and compiler helpers. The C identifier alone can be misleading.
        const uint *object = arena.object.data + file.base.object;
        uint table = symbolStart(u);
        size_t strings = table + 16 * size_t(u.symbolCount);
        if (strings + u.stringSize > u.objectSize)
            throw std::runtime_error("invalid symbol table in function report");
        const char *names = reinterpret_cast<const char *>(object) + strings;
        auto emitSymbol = [&](uint index) {
            if (index >= u.symbolCount) throw std::runtime_error("invalid function symbol");
            uint offset = object[table / 4 + index * 4];
            if (offset >= u.stringSize) throw std::runtime_error("invalid function symbol name");
            const char *name = names + offset;
            auto end = static_cast<const char *>(std::memchr(name, 0, u.stringSize - offset));
            if (!end) throw std::runtime_error("invalid function symbol name");
            quote({name, size_t(end - name)}, "invalid function symbol encoding");
        };
        row += R"({"cmetal_facts":1,"cross_file_inlines":)";
        number(u.importedCalls);
        row += R"(,"functions":[)";
        for (uint i = 0; i < u.symbols; ++i) {
            const auto &f = symbol(i);
            if (f.storage != Routine || !f.begin) continue;
            if (row.back() != '[') row += ',';
            auto id = identifier(f);
            const auto &b = body(i);
            // Unused bodies may have been cleared by layout. Report only
            // their disposition. A C inline definition can require an import.
            if (f.inlineOnly || !b.used) {
                row += R"({"name":)";
                quote(id, "invalid function name encoding");
                row += f.inlineOnly ? R"(,"status":"inline_only"})" : R"(,"status":"discarded"})";
                continue;
            }
            row += R"({"calls":)";
            number(b.calls);
            row += R"(,"code_bytes":)";
            number(4 * b.words);
            row += R"(,"constant_folds":)";
            number(b.folds);
            row += R"(,"dead_stores":)";
            number(b.deadStores);
            row += R"(,"direct_branches":[)";
            branches(i, [&](Reloc r, bool link) {
                uint index = r.target & RuntimeFlag ? u.helperSymbols[r.target & 3] : body(r.target).symbol;
                if (index >= u.symbolCount) throw std::runtime_error("invalid function symbol");
                bool defined = (object[table / 4 + index * 4 + 1] & 0xff00u) != 0; // n_sect
                if (row.back() != '[') row += ',';
                row += R"({"defined_here":)";
                row += defined ? "true" : "false";
                row += R"(,"offset":)";
                number(4 * r.word);
                row += link ? R"(,"op":"bl","target":)" : R"(,"op":"b","target":)";
                emitSymbol(index);
                row += '}';
            });
            row += R"(],"name":)";
            quote(id, "invalid function name encoding");
            row += R"(,"status":"emitted","symbol":)";
            emitSymbol(b.symbol);
            row += R"(,"tail_calls":)";
            number(b.tailCalls);
            row += '}';
        }
        row += R"(],"inlined_calls":)";
        number(u.inlinedCalls);
        row += R"(,"input":)";
        quote(path.native(), "--facts needs UTF-8 file names");
        row += R"(,"opt":)";
        number(level);
        row += "}\n";
        return row;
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
