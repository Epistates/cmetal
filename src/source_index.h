#pragma once

#include "sources.h"

namespace mc {
// Index the original buffers once as part of input preparation. Each
// translation unit numbers files in first-visit order (main file first),
// independent of the order in which sibling units loaded their headers.
// The device follows the preprocessor's byte origins and finds the line
// and column only for statements that survived instruction selection.
struct DebugInputs {
    std::vector<SourceIndex> units;
    std::vector<SourceDocument> documents, cached;
    std::vector<uint> positions; // both line starts and expansion origins
    std::vector<uchar> names;

    SourceDocument index(const uchar *src, uint size, uint base) {
        uint first = uint(positions.size());
        positions.push_back(base);
        for (uint i = 0; i < size; ++i)
            if (src[i] == '\n' || (src[i] == '\r' && (i + 1 == size || src[i + 1] != '\n')))
                positions.push_back(base + i + 1);
        return SourceDocument{base, first, uint(positions.size()) - first, 0};
    }

    uint append(const fs::path &path) {
        const auto &s = path.native();
        names.insert(names.end(), s.begin(), s.end());
        names.push_back(0);
        return uint(s.size()) + 1;
    }

    void finish(SourceIndex unit) {
        unit.nameBytes = uint(names.size()) - unit.names;
        unit.dirBytes = append(fs::current_path());
        units.push_back(unit);
    }

    void plain(const fs::path &path, std::string_view text) {
        SourceIndex unit = {};
        unit.documents = uint(documents.size());
        unit.count = 1;
        unit.origins = None;
        unit.names = uint(names.size());
        unit.mainBytes = append(path);
        auto doc = index(reinterpret_cast<const uchar *>(text.data()), uint(text.size()), 0);
        doc.number = 1;
        documents.push_back(doc);
        finish(unit);
    }

    void expanded(const SourceStore &store, uint root, const Prepared &prepared) {
        SourceIndex unit = {};
        unit.documents = uint(documents.size());
        unit.names = uint(names.size());
        unit.origins = uint(positions.size());
        positions.insert(positions.end(), prepared.origins(), prepared.origins() + prepared.input().size() + 1);
        cached.resize(store.files.size());
        auto add = [&](uint id) {
            const auto &file = store.files.at(id);
            if (!cached[id].count)
                cached[id] = index(store.raw.data() + file.base, file.size, file.base);
            auto doc = cached[id];
            doc.number = ++unit.count;
            documents.push_back(doc);
            uint length = append(store.sourceName(id));
            if (doc.number == 1) unit.mainBytes = length;
        };
        uint main = store.roots.at(root);
        add(main);
        for (uint id : prepared.included) if (id < pp::MaxFiles && id != main) add(id);
        if (!prepared.controls.empty()) {
            // Map expanded intervals to a line adjustment and optional file
            // number. Preserve the physical origin for the byte column.
            std::map<std::string, uint> aliases;
            unit.controls = uint(positions.size());
            for (const auto &c : prepared.controls) {
                uint adjustment = 0, number = 0;
                if (c.line) {
                    auto it = std::upper_bound(store.files.begin(), store.files.end(), c.anchor,
                        [](uint pos, const pp::Source &file) { return pos < file.base; });
                    if (it == store.files.begin()) throw std::runtime_error("invalid line control origin");
                    auto doc = cached.at(size_t(it - store.files.begin() - 1));
                    auto first = positions.begin() + doc.lines;
                    auto past = std::upper_bound(first, first + doc.count, c.anchor);
                    adjustment = c.line - uint(past - first);
                    if (c.name.begin < c.name.end) {
                        auto [dest, inserted] = aliases.emplace(prepared.filename(c), unit.count + unit.virtualFiles + 1);
                        if (inserted) { ++unit.virtualFiles; append(dest->first); }
                        number = dest->second;
                    }
                }
                positions.insert(positions.end(), {c.output, adjustment, number});
                ++unit.controlCount;
            }
        }
        std::sort(documents.begin() + unit.documents, documents.end(),
                  [](SourceDocument a, SourceDocument b) { return a.base < b.base; });
        finish(unit);
    }
};
} // namespace mc
