#include "worker.h"
#include "version.h"
#include "dependencies.h"
#include "build_session.h"

using namespace mc;

static void usage(FILE *out) {
    std::fputs("usage: metalc [--cpu | --verify] [--profile | --stats] [--batch-size N] [-O0 | -O1 | -O2] [-c | -E] [-o path] file.c [object.o | library.a] ...\n"
              "       metalc [--cpu | --verify] --worker\n"
              "       metalc [--cpu | --verify] [--stats] --build command [arg ...]\n"
              "       metalc --metal-arch\n"
              "  --version   print the MetalC version and default target\n"
              "  --metal-arch  print the device architecture for make metal-archive (macOS 14+)\n"
              "  METALC_BINARY_ARCHIVE=path  require precompiled Metal pipelines from this archive\n"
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
              "  -fno-inline, -finline  disable or enable inlining at -O1 and -O2\n"
              "  -fno-optimize-sibling-calls, -foptimize-sibling-calls  control arm64 tail calls\n"
              "  -fno-jump-tables, -fjump-tables  control dense switch tables at -O1 and -O2\n"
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
              "  --no-share-headers  preprocess opening headers independently in each input\n"
              "  --no-guard-cache    rescan include guards on every visit\n"
              "  --batch-size N  up to N files per batch (default 64, maximum 256, files over 1 MiB run alone)\n"
              "  --repeat N  repeat each batch with cached buffers and pipelines, write once\n", out);
}

static bool needsPreprocessing(const std::string &source) {
    if (source.find('#') != std::string::npos || source.find("\\\n") != std::string::npos ||
        source.find("\\\r") != std::string::npos || source.find("_Pragma") != std::string::npos) return true;
    if (source.find("__") != std::string::npos)
        for (const char *name : pp::Processor::predefinedNames)
            if (source.find(name) != std::string::npos) return true;
    return false;
}

static bool compile(Options &opts, Session &session, BuildFiles &files, Dependencies &deps,
                    std::vector<fs::path> &objects, std::string &preprocessed, FILE *err,
                    bool *collectObjects = nullptr) {
    const auto &inputs = opts.inputs;
    Compiler &compiler = session.compiler, &reference = session.reference;
    compiler.beginRequest(opts.code, opts.profile || opts.stats ? err : nullptr, opts.profile);
    reference.beginRequest(opts.code, nullptr);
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
                    store.addRoot(inputs[first + k], sources[k]);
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
                                    expected = reference.compile(&code[k], 1, debug, k);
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
                                if (collectObjects && *collectObjects) {
                                    auto name = objects[slot].string();
                                    if (compiler.appendMember(name, product, opts.mergeObjects())) {
                                        if (opts.verify && !reference.appendMember(name, expected.front(), opts.mergeObjects()))
                                            throw VerificationFailure("object collection size mismatch");
                                        continue;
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
                                writeOutput(objects[slot], product.bytes);
                            }
                        }
                    }
                    if (code.size() < sources.size()) {
                        store.report(err, prepared[rootIndex[code.size()]].diag);
                        return false;
                    }
                    if (opts.preprocessOnly && j + 1 == opts.repeat) preprocessed = code[0].text;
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
        auto source = readSource(input);
        if (!sources.empty() && bytes + source.size() > BatchBytes && !flush()) return false;
        bytes += source.size();
        sources.push_back(std::move(source));
        if (sources.size() == opts.batchSize && !flush()) return false;
    }
    if (!sources.empty() && !flush()) return false;
    return true;
}

// Group only compile-only requests with the same code generation and
// preprocessing options. Validation, staging and publication follow the
// regular driver path. A failed compile leaves all destinations untouched.
static bool compileGroup(const std::vector<const Options *> &group, Session &session, FILE *err) {
    Options opts = *group.front();
    opts.inputs.clear();
    opts.output.clear();
    BuildFiles files;
    std::vector<fs::path> names, objects;
    for (const Options *one : group) {
        auto input = one->inputs[0];
        files.input(input);
        opts.inputs.push_back(input);
        names.push_back(one->output.empty() ? input.filename().replace_extension(".o") : one->output);
    }
    for (const auto &name : names) objects.push_back(files.stage(name));
    Dependencies deps(opts);
    std::string unused;
    if (!compile(opts, session, files, deps, objects, unused, err)) return false;
    for (size_t i = 0; i < group.size(); ++i) deps.stageOne(files, i, *group[i], names[i]);
    files.publish();
    return true;
}

static int execute(Options &opts, Session *resident, FILE *out, FILE *err);

static int run(int argc, const char *const *argv, Session *resident, FILE *out, FILE *err) {
    Options opts;
    opts.cpu = resident && resident->cpu;
    opts.verify = resident && resident->verify;
    opts.parse(argc, argv, resident != nullptr);
    if (opts.worker && !opts.help) return serve(opts.cpu, opts.verify, run);
    return execute(opts, resident, out, err);
}

static int execute(Options &opts, Session *resident, FILE *out, FILE *err) {
    if (opts.help) { usage(out); return 0; }
    if (opts.showVersion) { std::fprintf(out, "metalc %s (arm64-apple-macos)\n", Version); return 0; }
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
    std::string preprocessed;
    if (!opts.inputs.empty()) {
        std::unique_ptr<Session> local;
        if (!resident) {
            local = std::make_unique<Session>(opts.cpu, opts.verify);
            resident = local.get();
        }
        if (!compile(opts, *resident, files, deps, objects, preprocessed, err, &collectObjects)) return 1;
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
        if (output.empty()) writeText(out, preprocessed);
        else writeOutput(output, preprocessed);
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
    if (!rules.empty()) writeText(out, rules);
    files.publish();
    return 0;
}

int main(int argc, char **argv) {
    @autoreleasepool {
        try {
            const char *client = std::getenv("METALC_BUILD_CLIENT");
            if (client && argc && !std::strcmp(argv[0], client)) return build::client(argc, argv);
            // Launching a build is a top-level operation only. Compiler
            // requests can never start nested commands through this option.
            bool cpu = false, verify = false, stats = false;
            for (int j = 1; j < argc; ++j) {
                std::string_view flag(argv[j]);
                if (flag == "--cpu") cpu = true;
                else if (flag == "--verify") verify = true;
                else if (flag == "--stats") stats = true;
                else if (flag == "--build")
                    return build::launch(cpu, verify, stats, argv + j + 1, execute, compileGroup);
                else break;
            }
            if (argc == 2 && std::strcmp(argv[1], "--metal-arch") == 0) {
                if (@available(macOS 14.0, *)) {
                    id<MTLDevice> device = MTLCreateSystemDefaultDevice();
                    if (!device.architecture.name.length)
                        throw std::runtime_error("no Metal device visible, set METAL_ARCH explicitly for a cross-build");
                    std::puts(device.architecture.name.UTF8String);
                    return 0;
                }
                throw std::runtime_error("--metal-arch needs macOS 14 or later");
            }
            return run(argc, argv, nullptr, stdout, stderr);
        }
        catch (const std::exception &e) {
            std::fprintf(stderr, "metalc: error: %s\n", e.what());
            return 1;
        }
    }
}
