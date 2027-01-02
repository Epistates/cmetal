#pragma once

#include "options.h"
#include "outputs.h"

namespace mc {
// Filesystem prerequisites are collected from the actual preprocessing pass.
// Each translation unit owns its include order even if several share a cache.
class Dependencies {
    const Options &opts;
    std::vector<std::vector<fs::path>> headers;

    static std::string makeName(const std::string &name, bool quote = true) {
        if (name.find_first_of("\r\n") != std::string::npos)
            throw std::runtime_error("newline in dependency name");
        if (!quote) return name;
        std::string result;
        size_t backslashes = 0;
        for (char c : name) {
            if (c == '$') result += '$';
            if (c == ' ' || c == '\t' || c == '#' || c == ':' || c == '|')
                result.append(backslashes + 1, '\\');
            result += c;
            backslashes = c == '\\' ? backslashes + 1 : 0;
        }
        return result;
    }

    std::string rule(const fs::path &target, const std::vector<fs::path> &sources,
                     const std::vector<fs::path> &includes) const {
        std::string text;
        for (const auto &[name, quote] : opts.deps.targets) {
            if (!text.empty()) text += ' ';
            text += makeName(name, quote);
        }
        if (text.empty()) text = makeName(target.string());
        text += ':';
        size_t column = text.size();
        auto add = [&](const fs::path &path) {
            auto name = makeName(path.string());
            if (column + 1 + name.size() > 78) {
                text += " \\\n ";
                column = 1;
            }
            text += " " + name;
            column += 1 + name.size();
        };
        for (const auto &path : sources) add(path);
        for (const auto &path : includes) add(path);
        text += '\n';
        if (opts.deps.phony) for (const auto &path : includes)
            text += makeName(path.string()) + ":\n";
        return text;
    }

public:
    explicit Dependencies(const Options &options) : opts(options), headers(options.deps.enabled ? options.inputs.size() : 0) {}

    void record(size_t index, const SourceStore &store, uint root, const Prepared &result) {
        if (!opts.deps.enabled) return;
        // Probing and then including a file is one dependency. Keep the
        // first spelling, even if a later include used another search path.
        bool seen[pp::MaxInputs] = {};
        seen[store.roots[root]] = true;
        for (uint id : result.included) {
            if (!opts.deps.system && store.isSystem(id)) continue;
            uint key = store.dependencyID(id);
            if (key >= pp::MaxInputs) throw std::runtime_error("invalid dependency id");
            if (seen[key]) continue;
            seen[key] = true;
            if (auto path = store.inputPath(id)) headers[index].push_back(*path);
        }
    }

    // A grouped build shares header discovery. Each CC invocation retains
    // its own -MF, -MP, -MT and -MQ behavior and original output spelling.
    void stageOne(BuildFiles &files, size_t index, const Options &single, const fs::path &target) const {
        if (!opts.deps.enabled) return;
        Dependencies one(single);
        one.headers[0] = headers[index];
        one.stage(files, {target});
    }

    std::string stage(BuildFiles &files, const std::vector<fs::path> &objects) const {
        if (!opts.deps.enabled) return {};
        auto combined = opts.deps.file;
        if (opts.deps.only && combined.empty()) combined = opts.output.empty() ? fs::path("-") : opts.output;
        std::string buffer;
        auto emit = [&](const fs::path &target, const auto &roots, const auto &includes) {
            auto text = rule(target, roots, includes);
            if (combined.empty()) writeOutput(files.stage(fs::path(target).replace_extension(".d")), text);
            else buffer += text;
        };
        if (opts.nativeTool()) {
            // A single link or archive job must rebuild if *any* source,
            // explicit binary input or selected header changes.
            auto sources = opts.inputs;
            sources.insert(sources.end(), opts.binaries.begin(), opts.binaries.end());
            sources.insert(sources.end(), opts.lists.begin(), opts.lists.end());
            if (!opts.image.loader.empty()) sources.push_back(opts.image.loader);
            std::set<fs::path> seen(sources.begin(), sources.end());
            std::vector<fs::path> includes;
            for (const auto &list : headers) for (const auto &path : list)
                if (seen.insert(path).second) includes.push_back(path);
            emit(opts.output, sources, includes);
        } else {
            for (size_t k = 0; k < opts.inputs.size(); ++k) {
                auto target = opts.preprocessOnly && !opts.output.empty() ? opts.output : objects[k];
                emit(target, std::vector<fs::path>{opts.inputs[k]}, headers[k]);
            }
        }
        if (combined.empty() || combined == "-") return buffer;
        writeOutput(files.stage(combined), buffer);
        return {};
    }
};
} // namespace mc
