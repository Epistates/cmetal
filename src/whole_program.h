#pragma once

#include <array>
#include <map>
#include "compiled_file.h"

namespace mc {
// Keep the translation units separate. Only a strong, direct definition
// with an exact, file-independent signature may supply an inline body.
struct LeafSummary {
    using Signature = std::array<uint, MaxLeafArgs + 1>; // return type followed by up to four parameters
    struct Request {
        uint id;
        Signature signature;
        std::string name;
        std::vector<uint> callers;
        bool operator==(const Request &r) const {
            return id == r.id && signature == r.signature && name == r.name && callers == r.callers;
        }
    };
    struct Definition {
        std::string name, forward;
        Signature signature;
        uint descriptor;
        std::array<Op, MaxLeafOps> steps;
        bool operator==(const Definition &d) const {
            return name == d.name && forward == d.forward && signature == d.signature && descriptor == d.descriptor &&
                   !std::memcmp(steps.data(), d.steps.data(), sizeof(Op) * (descriptor & 255));
        }
    };
    std::vector<Request> calls;
    std::vector<Definition> definitions;

    // A scalar type and its pointer qualifiers are self-contained. Tags,
    // callbacks, record layouts and variable strides belong to one file.
    static bool portable(uint type) {
        uint base = baseType(type);
        return type && !(type & ~TypeMask) && !isVoid(type) &&
               (base <= ULongLongType || base == HalfType || base == FloatType ||
                base == DoubleType || base == LongDoubleType);
    }
    static Signature signature(const Symbol &s) {
        if (s.storage != Routine || s.local || s.inlineOnly || s.attrs.flags || s.attrs.alias ||
            s.attrs.section || s.attrs.label || s.paramList != FixedList || s.arity > MaxLeafArgs ||
            s.boundParams || s.identifierList || s.stride || !portable(s.type)) return {};
        Signature key{s.type};
        for (uint i = 0; i < s.arity; ++i) {
            if (!portable(s.types[i])) return {};
            key[i + 1] = s.types[i];
        }
        return key;
    }

    static LeafSummary read(const CompiledFile &file) {
        LeafSummary result;
        std::vector<std::vector<uint>> direct(file.size());
        std::vector<uint> forwards(file.size(), None);
        for (uint i = 0; i < file.size(); ++i) {
            const auto &f = file.symbol(i);
            const auto &b = file.body(i);
            if (f.storage != Routine || !f.begin || !b.used || !b.relocs) continue;
            file.branches(i, [&](Reloc r, bool link) {
                if (r.target & RuntimeFlag) return;
                // A single tail branch preserves all incoming registers.
                // Resolve through such a wrapper at its callers.
                if (!link && b.words == 1 && b.tailCalls && b.relocs == 1) {
                    auto key = signature(f);
                    const auto &g = file.symbol(r.target);
                    if (key[0] && !g.begin && key == signature(g)) {
                        forwards[i] = r.target;
                        return;
                    }
                }
                if (!file.symbol(r.target).local) {
                    auto &callers = direct[r.target];
                    if (callers.empty() || callers.back() != i) callers.push_back(i);
                }
            });
        }
        // The two symbol walks order the directory by target then caller.
        for (uint i = 0; i < file.size(); ++i) {
            const auto &f = file.symbol(i);
            const auto &b = file.body(i);
            bool wrapper = forwards[i] != None;
            if (f.local || (!b.leaf && direct[i].empty() && !wrapper)) continue;
            auto key = signature(f);
            if (!key[0]) continue;
            std::string name(file.identifier(f));
            if (!direct[i].empty() && (!f.begin || wrapper))
                result.calls.push_back({i, key, name, std::move(direct[i])});
            if (wrapper) {
                std::string next(file.identifier(file.symbol(forwards[i])));
                result.definitions.push_back({std::move(name), std::move(next), key, 0, {}});
            } else if (b.leaf) {
                Definition d{std::move(name), {}, key, b.leaf, {}};
                file.copyLeaf(i, d.steps.data());
                result.definitions.push_back(std::move(d));
            }
        }
        return result;
    }

    bool operator==(const LeafSummary &r) const {
        return calls == r.calls && definitions == r.definitions;
    }
};

struct ProgramUnit {
    Unit unit = {}, referenceUnit = {};
    std::string object, report, source;
    LeafSummary summary;
    std::vector<Op> imports;
    uint count = 0, codeBytes = 0;

    void capture(const Compiler &compiler, uint slot, const Product &product) {
        unit = product.unit;
        object.assign(product.bytes);
        codeBytes = compiler.emittedCodeBytes(slot);
    }
};

class WholeProgram {
    std::vector<ProgramUnit> units;
    std::vector<size_t> callers;
    using Definition = LeafSummary::Definition;

    void resolve() {
        std::map<std::string, const Definition *> providers;
        for (const auto &u : units) for (const auto &d : u.summary.definitions) {
            auto result = providers.emplace(d.name, &d);
            if (!result.second) result.first->second = nullptr;
        }
        // Flatten forwarding chains once. Clear each visited entry
        // before following its edge so cycles resolve to no provider.
        std::vector<const Definition **> path;
        for (auto &entry : providers) {
            auto *at = &entry.second;
            if (!*at || (*at)->forward.empty()) continue;
            path.clear();
            const Definition *d = *at;
            while (d && !d->forward.empty()) {
                path.push_back(at);
                *at = nullptr;
                auto match = providers.find(d->forward);
                if (match == providers.end() || !match->second || match->second->signature != d->signature) {
                    d = nullptr;
                    break;
                }
                at = &match->second;
                d = *at;
            }
            for (auto *slot : path) *slot = d;
        }
        for (size_t i = 0; i < units.size(); ++i) {
            auto &u = units[i];
            if (u.summary.calls.empty()) continue;
            std::vector<std::pair<const LeafSummary::Request *, const Definition *>> matches;
            for (const auto &q : u.summary.calls) {
                auto it = providers.find(q.name);
                if (it == providers.end() || !it->second || it->second->signature != q.signature) continue;
                matches.emplace_back(&q, it->second);
                u.count += uint(q.callers.size());
            }
            if (matches.empty()) continue;
            callers.push_back(i);
            u.imports.resize(u.count);
            uint j = 0;
            for (auto [q, d] : matches) {
                for (uint caller : q->callers)
                    u.imports[j++] = Op{InlineSequence, uint(u.imports.size()), inlineEdge(q->id, caller), d->descriptor};
                u.imports.insert(u.imports.end(), d->steps.begin(), d->steps.begin() + (d->descriptor & 255));
            }
        }
    }

public:
    explicit WholeProgram(size_t count) : units(count) {}
    bool active() const { return !units.empty(); }

    void remember(size_t i, const Session &session, uint slot, std::string_view source,
                  const Product &product, const Product *expected, std::string report) {
        auto &u = units[i];
        u.capture(session.compiler, slot, product);
        u.report = std::move(report);
        u.summary = LeafSummary::read(CompiledFile(session.compiler, slot, source));
        if (expected) {
            u.referenceUnit = expected->unit;
            if (!(u.summary == LeafSummary::read(CompiledFile(session.reference, 0, source))))
                throw VerificationFailure("Metal/CPU inline summary mismatch");
        }
        // Retain only preprocessed caller snapshots. Never reopen inputs.
        if (!u.summary.calls.empty()) u.source.assign(source);
    }

    template<class Save>
    void finish(const Options &opts, Session &session, FILE *err, std::string &reports, Save save) {
        resolve();
        // Plans own their IR. Release the summaries and unmatched inputs
        // before growing backend buffers for the second pass.
        for (auto &u : units) {
            u.summary = {};
            if (!u.count) std::string().swap(u.source);
        }
        auto &compiler = session.compiler;
        auto &reference = session.reference;
        DebugInputs debug;
        for (size_t begin = 0; begin < callers.size();) {
            std::vector<CompilerInput> code;
            size_t bytes = 0;
            while (begin + code.size() < callers.size() && code.size() < opts.batchSize) {
                const auto &u = units[callers[begin + code.size()]];
                if (bytes && bytes + u.source.size() > BatchBytes) break;
                code.push_back({u.source, None, &u.imports, u.count});
                bytes += u.source.size();
            }
            for (uint pass = 0; pass < opts.repeat; ++pass) {
                auto part = compiler.compile(code.data(), uint(code.size()), debug, 0);
                if (opts.verify) compiler.verifyPrefixes(code.data(), uint(code.size()));
                for (uint k = 0; k < part.size(); ++k) {
                    size_t i = callers[begin + k];
                    const auto &p = part[k];
                    auto &u = units[i];
                    if (opts.verify) {
                        auto expected = reference.compile(&code[k], 1, debug, 0, true);
                        const auto &q = expected.front();
                        if (p.unit.diag.error != q.unit.diag.error || p.unit.diag.pos != q.unit.diag.pos ||
                            p.unit.importedCalls != q.unit.importedCalls || p.bytes != q.bytes ||
                            (!p.unit.diag.error && p.unit.unalignedFixups != q.unit.unalignedFixups))
                            throw VerificationFailure("Metal/CPU program mismatch for " + opts.inputs[i].string());
                        if (pass + 1 == opts.repeat && !p.unit.diag.error && p.unit.importedCalls)
                            u.referenceUnit = q.unit;
                    }
                    if (p.unit.diag.error && p.unit.diag.error != Capacity)
                        throw std::runtime_error("unexpected diagnostic during whole-program optimization of " +
                                                 opts.inputs[i].string());
                    // Keep the first, verified object if this optional expansion
                    // cannot fit or no call had enough temporary slots.
                    if (pass + 1 != opts.repeat || p.unit.diag.error || !p.unit.importedCalls) continue;
                    if (opts.facts) u.report = functionFacts(session, opts.verify, k, opts.inputs[i], u.source);
                    u.capture(compiler, k, p);
                }
            }
            begin += code.size();
        }
        size_t inlines = 0, changed = 0, bytes = 0;
        for (size_t i = 0; i < units.size(); ++i) {
            auto &u = units[i];
            inlines += u.unit.importedCalls;
            bytes += u.codeBytes;
            changed += u.unit.importedCalls != 0;
            reports += u.report;
            Product expected{u.referenceUnit, u.object};
            save(i, Product{u.unit, u.object}, opts.verify ? &expected : nullptr);
        }
        if (opts.stats || opts.profile)
            std::fprintf(err, "whole program | %zu files, %zu recompiled, %zu changed, %zu cross-file inline%s, "
                              "%zu final code bytes\n",
                         units.size(), callers.size(), changed, inlines, inlines == 1 ? "" : "s", bytes);
    }
};
} // namespace mc
