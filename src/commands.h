#pragma once

#include "session.h"
#include "version.h"
#include "dependencies.h"
#include "whole_program.h"

namespace mc {
inline void usage(FILE *out) {
    std::fputs("usage: cmetal [--cpu | --verify] [--profile | --stats] [--batch-size N] [-O0 | -O1 | -O2 | -O3] [-c | -E] [-o path] file.c [object.o | library.a] ...\n"
              "       cmetal [--cpu | --verify] --worker\n"
              "       cmetal [--cpu | --verify] [--stats] --build command [arg ...]\n"
              "       cmetal --metal-arch\n"
              "       cmetal --prepare-archive [path.metallib]\n"
              "  --prepare-archive  build or reuse a device archive (default build/device.metallib)\n"
              "  METAL_ARCH, METAL_OS  override the destination architecture and macOS version\n"
              "  --version   print the CMetal version and default target\n"
              "  --metal-arch  print the device architecture for make metal-archive (macOS 14+)\n"
              "  CMETAL_BINARY_ARCHIVE=path  require precompiled Metal pipelines from this archive\n"
              "  --worker    read one JSON argument array per line and reuse compiler resources\n"
              "  --build     run a command with CC bound to a shared compiler session\n"
              "  @filelist   read one input path per line, preserving spaces\n"
              "  -c          write arm64 Mach-O object files without linking\n"
              "  -fuse-ld=metal  experimental executable linker for C inputs and system libraries\n"
              "  -r          combine inputs into a single relocatable arm64 object\n"
              "  -g, -gline-tables-only  emit DWARF source lines and functions (-g0 disables)\n"
              "  --outdir dir  compile all sources to objects in dir\n"
              "  --emit-archive lib.a  create a deterministic arm64 static library\n"
              "  --emit-elf path  link freestanding arm64 ELF64 with C entry _start\n"
              "  --image-base addr  ELF load address, aligned to 16 KiB (default 0x40000000)\n"
              "  -dynamiclib, -shared  link a macOS dynamic library (arm64 code is always PIC)\n"
              "  -fvisibility=hidden, -fvisibility=default  select default symbol visibility\n"
              "  -install_name path, -current_version v, -compatibility_version v  dylib metadata\n"
              "  -bundle, -bundle_loader exe  link a loadable bundle, optionally against its host\n"
              "  -rpath path  add a dynamic library search path (repeatable)\n"
              "  -Wl,-no_fixup_chains  link objects with unaligned static pointers\n"
              "  -l name, -L dir, -framework name, -F dir  link libraries and frameworks\n"
              "  -E          preprocess one input to stdout (or to -o path)\n"
              "  -O0         disable local arm64 optimizations\n"
              "  -O1         optimize arm64 instructions and inline small private functions (default)\n"
              "  -O2         add integer constant propagation and dead local store elimination\n"
              "  -O3         optimize loop layout and inline across C sources when linking an executable\n"
              "  -fno-inline, -finline  disable or enable inlining at -O1 and above\n"
              "  -fno-optimize-sibling-calls, -foptimize-sibling-calls  control arm64 tail calls\n"
              "  -fno-jump-tables, -fjump-tables  control dense switch tables at -O1 and above\n"
              "  -std=c99, -std=c11, -std=c17, -std=c23  C version (default c99, supported subsets)\n"
              "  -std=gnu99, -std=gnu11, -std=gnu17, -std=gnu23  also enable GNU extensions\n"
              "  -fsigned-char, -funsigned-char  select plain char representation (default signed)\n"
              "  -Wno-pointer-sign  permit implicit pointers differing only in integer signedness\n"
              "  -I dir      add a header search directory\n"
              "  -isystem dir  search for system headers after -I directories\n"
              "  --embed-dir=dir  search for C23 #embed resources\n"
              "  -include file  include before each source, after -D and -U\n"
              "  -M, -MM     emit Make dependencies only (-MM omits system headers)\n"
              "  -MD, -MMD   also write .d files (-MMD omits system headers)\n"
              "  -MF file    write dependency rules to file (or - for stdout)\n"
              "  -MT target, -MQ target  override Make target, verbatim or quoted\n"
              "  -MP         include empty rules for header dependencies\n"
              "  -Dname[=value]  define an object-like macro (default value 1)\n"
              "  -Uname      undefine a macro\n"
              "  -o path     output name (default a.out, or basename.o with -c)\n"
              "  --cpu       execute the shared compiler passes on the CPU\n"
              "  --verify    run Metal and CPU passes and compare their output\n"
              "  --profile   report timing and compilation counts to stderr\n"
              "  --stats     report compilation counts without timings\n"
              "  --facts     write one JSON line per source with function sizes and optimizations to stdout\n"
              "  --no-share-headers  preprocess opening headers independently in each input\n"
              "  --no-guard-cache    rescan include guards on every visit\n"
              "  --batch-size N  up to N files per batch (default 64, maximum 256, files over 1 MiB run alone)\n"
              "  --repeat N  repeat each batch with cached buffers and pipelines, write once\n", out);
}

inline bool needsPreprocessing(const std::string &source) {
    if (source.find('#') != std::string::npos || source.find("\\\n") != std::string::npos ||
        source.find("\\\r") != std::string::npos || source.find("_Pragma") != std::string::npos) return true;
    if (source.find("__") != std::string::npos)
        for (const char *name : pp::Processor::predefinedNames)
            if (source.find(name) != std::string::npos) return true;
    return false;
}

// A library caller can provide one named source buffer and receive its
// final object directly. Includes still resolve against the virtual path.
struct MemoryInput {
    std::string_view source;
    std::string &object;
};

inline bool compile(Options &opts, Session &session, BuildFiles &files, Dependencies &deps,
                    std::vector<fs::path> &objects, std::string &text, FILE *err,
                    bool *collectObjects = nullptr, MemoryInput *memory = nullptr) {
    const auto &inputs = opts.inputs;
    Compiler &compiler = session.compiler, &reference = session.reference;
    compiler.beginRequest(opts.code, opts.profile || opts.stats ? err : nullptr, opts.profile);
    reference.beginRequest(opts.code, nullptr);
    WholeProgram program(opts.code.wholeProgram && inputs.size() > 1 ? inputs.size() : 0);
    auto save = [&](size_t slot, const Product &product, const Product *expected) {
        if (collectObjects && *collectObjects) {
            auto name = objects[slot].string();
            if (compiler.appendMember(name, product, opts.mergeObjects())) {
                if (expected && !reference.appendMember(name, *expected, opts.mergeObjects()))
                    throw VerificationFailure("object collection size mismatch");
                return;
            }
            if (opts.metalLink)
                throw std::runtime_error("inputs exceed Metal linker capacity");
            // Fall back to the existing file-list path for
            // inputs too large for a single device buffer.
            *collectObjects = false;
            for (auto &member : objects) member = files.member(member);
            for (size_t m = 0; m < slot; ++m)
                writeOutput(objects[m], compiler.memberBytes(m));
        }
        if (memory) memory->object.assign(product.bytes);
        else writeOutput(objects[slot], product.bytes);
    };
    std::vector<std::string> sources;
    sources.reserve(opts.batchSize);
    size_t first = 0, bytes = 0;
    auto flush = [&]() -> bool {
        @autoreleasepool {
            SourceStore store(opts.includeDirs, opts.systemDirs, opts.embedDirs, opts.defines);
            // A directive in a sibling file must not impose preprocessor
            // limits or whitespace normalization on a plain C input.
            std::vector<uint> rootIndex(sources.size(), None);
            uint plainBytes = 0;
            for (size_t k = 0; k < sources.size(); ++k) {
                if (opts.skipCompile() || !opts.defines.empty() || needsPreprocessing(sources[k])) {
                    rootIndex[k] = uint(store.roots.size());
                    store.addRoot(inputs[first + k], sources[k], memory != nullptr);
                } else plainBytes += uint(sources[k].size()) + 1;
            }
            const bool pp = !store.roots.empty();
            const size_t firstHeader = store.files.size();
            if (pp) {
                compiler.beginSources(plainBytes);
                reference.beginSources();
            }
            for (uint j = 0; j < opts.repeat; ++j) {
                @autoreleasepool {
                    std::vector<Prepared> prepared;
                    std::vector<CompilerInput> code;
                    code.reserve(sources.size());
                    if (pp) {
                        prepared = compiler.preprocess(store, 0, uint(store.roots.size()));
                        for (uint k = 0; k < sources.size(); ++k) {
                            uint root = rootIndex[k];
                            if (root == None) {
                                code.push_back({sources[k]});
                                continue;
                            }
                            auto &actual = prepared[root];
                            if (opts.verify) {
                                auto expected = reference.preprocess(store, root, 1, false);
                                auto &other = expected[0];
                                if (!actual.same(other))
                                    throw VerificationFailure("Metal/CPU preprocessing mismatch for " +
                                                             inputs[first + k].string());
                            }
                            // Compile the successful prefix first to retain input-order diagnostics.
                            if (actual.diag.error) break;
                            if (j + 1 == opts.repeat) deps.record(first + k, store, root, actual);
                            code.push_back(actual.input());
                        }
                        if (opts.verify) compiler.verifyNormalization(reference, store);
                    } else for (const auto &source : sources) code.push_back({source});
                    DebugInputs debug;
                    if (!opts.skipCompile()) {
                        if (opts.code.debug) {
                            for (size_t k = 0; k < code.size(); ++k) {
                                uint root = rootIndex[k];
                                if (root == None) debug.plain(inputs[first + k], sources[k]);
                                else debug.expanded(store, root, prepared[root]);
                            }
                        }
                        // Expansion can split the batch. Check each group's views
                        // and stage the final repetition before reusing the arena.
                        // BuildFiles publishes nothing until all inputs succeed.
                        for (size_t base = 0, end = 0; base < code.size(); base = end) {
                            end = base + 1;
                            size_t size = code[base].size();
                            while (end < code.size() && size + code[end].size() <= BatchBytes)
                                size += code[end++].size();
                            auto part = compiler.compile(code.data() + base, uint(end - base), debug, base);
                            if (opts.verify) compiler.verifyPrefixes(code.data() + base, uint(end - base));
                            for (size_t k = base; k < end; ++k) {
                                size_t slot = first + k;
                                const auto &product = part[k - base];
                                const Unit &unit = product.unit;
                                Diagnostic d = unit.diag;
                                if (unit.unalignedFixups) opts.image.noFixupChains = true;
                                std::vector<Product> expected;
                                if (opts.verify) {
                                    expected = reference.compile(&code[k], 1, debug, k, /*verifyReference=*/true);
                                    Diagnostic e = expected[0].unit.diag;
                                    if (d.error != e.error || d.pos != e.pos || product.bytes != expected[0].bytes ||
                                        (!d.error && unit.unalignedFixups != expected[0].unit.unalignedFixups))
                                        throw VerificationFailure("Metal/CPU mismatch for " + inputs[slot].string());
                                }
                                if (d.error) {
                                    if (rootIndex[k] != None) {
                                        d.pos = prepared[rootIndex[k]].origin(d.pos);
                                        store.report(err, d);
                                    } else diagnose(err, inputs[slot].string(), sources[k], d);
                                    return false;
                                }
                                if (j + 1 != opts.repeat) continue;
                                std::string row;
                                if (opts.facts)
                                    row = functionFacts(session, opts.verify, uint(k - base), inputs[slot], code[k].text);
                                const Product *check = opts.verify ? &expected.front() : nullptr;
                                if (program.active())
                                    program.remember(slot, session, uint(k - base), code[k].text, product, check, std::move(row));
                                else {
                                    text += row;
                                    save(slot, product, check);
                                }
                            }
                        }
                    }
                    if (code.size() < sources.size()) {
                        store.report(err, prepared[rootIndex[code.size()]].diag);
                        return false;
                    }
                    if (opts.preprocessOnly && j + 1 == opts.repeat) text = code[0].text;
                }
            }
            for (size_t id = firstHeader; id < store.files.size(); ++id)
                if (const auto *path = store.inputPath(id)) files.input(*path);
            for (size_t id = 0; id < store.probeCount(); ++id)
                files.input(*store.inputPath(mc::pp::MaxFiles + id));
        }
        first += sources.size();
        sources.clear();
        bytes = 0;
        return true;
    };
    for (const auto &input : inputs) {
        auto source = memory ? std::string(memory->source) : readSource(input);
        if (!sources.empty() && bytes + source.size() > BatchBytes && !flush()) return false;
        bytes += source.size();
        sources.push_back(std::move(source));
        if (sources.size() == opts.batchSize && !flush()) return false;
    }
    if (!sources.empty() && !flush()) return false;
    if (program.active()) program.finish(opts, session, err, text, save);
    return true;
}

inline int execute(Options &opts, Session *resident, FILE *out, FILE *err) {
    if (opts.help) { usage(out); return 0; }
    if (opts.showVersion) { std::fprintf(out, "cmetal %s (arm64-apple-macos)\n", Version); return 0; }
    if (opts.inputs.empty() && opts.binaries.empty()) { usage(out); return 1; }

    BuildFiles files;
    for (const auto &list : opts.lists) files.input(list);
    for (const auto &input : opts.inputs) files.input(input);
    for (const auto &input : opts.binaries) files.input(input);
    if (!opts.image.loader.empty()) files.input(opts.image.loader);
    if (!opts.outdir.empty()) fs::create_directories(opts.outdir);

    fs::path output;
    if (opts.nativeTool() || (opts.preprocessOnly && !opts.output.empty()))
        output = files.stage(opts.output);
    std::vector<fs::path> names, objects;
    std::map<fs::path, size_t> counts;
    for (const auto &path : opts.inputs) {
        auto name = opts.outdir / path.filename().replace_extension(".o");
        if (opts.objectsOnly() && !opts.output.empty()) name = opts.output;
        ++counts[name];
        names.push_back(name);
    }
    bool collectObjects = (opts.archive || opts.mergeObjects()) && opts.binaries.empty();
    // Keep duplicate basenames distinct in a flat output directory or archive.
    // Plain -c retains the usual basename contract and rejects collisions.
    for (size_t k = 0; k < names.size() && !opts.skipCompile(); ++k) {
        auto &name = names[k];
        if ((opts.archive || collectObjects || !opts.outdir.empty()) && counts[name] > 1) {
            char prefix[32];
            std::snprintf(prefix, sizeof(prefix), "%04zu_", k);
            name = name.parent_path() / (prefix + name.filename().string());
            if (counts.count(name)) throw std::runtime_error("duplicate output " + name.string());
        }
        if (opts.objectsOnly()) objects.push_back(files.stage(name));
        else if (collectObjects) objects.push_back(name);
        else if (opts.archive) objects.push_back(files.member(name));
        else objects.push_back(files.temporary(std::to_string(k) + ".o"));
    }

    Dependencies deps(opts);
    std::string text;
    if (!opts.inputs.empty()) {
        std::unique_ptr<Session> local;
        if (!resident) {
            local = std::make_unique<Session>(opts.cpu, opts.verify);
            resident = local.get();
        }
        if (!compile(opts, *resident, files, deps, objects, text, err, &collectObjects)) return 1;
        if (collectObjects && opts.mergeObjects()) {
            std::string_view image = resident->compiler.buildRelocatable();
            if (opts.verify && image != resident->reference.buildRelocatable())
                throw VerificationFailure("Metal/CPU relocatable object mismatch");
            if (opts.metalLink) {
                if (image.empty()) throw std::runtime_error("inputs exceed Metal linker capacity");
                image = resident->compiler.buildProgram(opts.loadDylibs, opts.elfBase);
                if (opts.verify && image != resident->reference.buildProgram(opts.loadDylibs, opts.elfBase))
                    throw VerificationFailure("Metal/CPU executable image mismatch");
                writeOutput(output, image);
                if (!opts.elfBase) {
                    int status = signProgram(output, err);
                    if (status) return status;
                }
            } else if (!image.empty()) writeOutput(output, image);
            else {
                collectObjects = false;
                for (size_t m = 0; m < objects.size(); ++m) {
                    objects[m] = files.member(objects[m]);
                    writeOutput(objects[m], resident->compiler.memberBytes(m));
                }
            }
        } else if (collectObjects) {
            LibraryView image = resident->compiler.buildLibrary();
            if (opts.verify) {
                LibraryView expected = resident->reference.buildLibrary();
                if (image.index != expected.index || image.payload != expected.payload)
                    throw VerificationFailure("Metal/CPU static archive mismatch");
            }
            writeLibrary(output, image);
        }
    }
    auto rules = deps.stage(files, names);
    if (opts.preprocessOnly) {
        if (output.empty()) writeText(out, text);
        else writeOutput(output, text);
    }
    if (opts.nativeTool() && !collectObjects) {
        size_t index = 0;
        for (auto &arg : opts.linkArgs) if (arg.empty()) arg = objects[index++];
        int status = runNativeTool(opts, output, files, err);
        if (status) return status;
        if (opts.code.debug && !opts.archive && !opts.relocatable) {
            status = linkSymbols(output, opts.output.string() + ".dSYM", files, err);
            if (status) return status;
        }
    }
    if (opts.facts) writeText(out, text);
    if (!rules.empty()) writeText(out, rules);
    files.publish();
    return 0;
}

} // namespace mc
