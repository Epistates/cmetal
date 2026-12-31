#include "commands.h"
#include "build_session.h"
#include "metal_archive.h"

using namespace mc;

std::string_view mc::compilerLibrary() { return archive::embedded("__metallib"); }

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

static int run(int argc, const char *const *argv, Session *resident, FILE *out, FILE *err) {
    Options opts;
    opts.cpu = resident && resident->cpu;
    opts.verify = resident && resident->verify;
    opts.parse(argc, argv, resident != nullptr);
    if (opts.worker && !opts.help) return serve(opts.cpu, opts.verify, run);
    return execute(opts, resident, out, err);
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
                std::puts(archive::architecture().UTF8String);
                return 0;
            }
            if (argc >= 2 && std::strcmp(argv[1], "--prepare-archive") == 0) {
                if (argc > 3) throw std::runtime_error("usage: metalc --prepare-archive [path.metallib]");
                return archive::prepare(argc == 3 ? argv[2] : "build/device.metallib");
            }
            return run(argc, argv, nullptr, stdout, stderr);
        }
        catch (const std::exception &e) {
            std::fprintf(stderr, "metalc: error: %s\n", e.what());
            return 1;
        }
    }
}
