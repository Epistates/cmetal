#pragma once

#import <Foundation/Foundation.h>
#import <Metal/Metal.h>
#include <dispatch/dispatch.h>
#include <time.h>

#include <algorithm>
#include <atomic>
#include <charconv>
#include <chrono>
#include <cstddef>
#include <cstdlib>
#include <cstdio>
#include <cstring>
#include <memory>
#include <stdexcept>
#include <string>
#include <string_view>
#include <vector>

#include "compiler.metal"
#include "system_link.h"
#include "source_index.h"

namespace mc {
using Clock = std::chrono::steady_clock;

// The CLI and SDK each supply their own immutable, embedded Metal library.
std::string_view compilerLibrary();

static_assert(offsetof(WorkGrid, groups) == 0 &&
              offsetof(WorkGrid, count) == sizeof(MTLDispatchThreadgroupsIndirectArguments));
static_assert(sizeof(WorkGrid) == 7 * sizeof(uint));

// Up through one threadgroup per kernel, direct dispatch already
// fits without a scheduling pass or an indirect argument fetch.
inline bool compactJobs(Offsets total) { return total.chunk * WorkersPerChunk > 128; }

// The indirect lists can stride over excess jobs. For batches of short
// files give each declaration walker one slot and reuse it in the body
// passes. A direct grid must keep one slot per lane.
inline uint parserSlots(Offsets total, uint files) {
    static_assert(MaxBatchFiles <= MaxParsers);
    if (compactJobs(total) && total.chunk == files) return files;
    return std::min(total.chunk * WorkersPerChunk, uint(MaxParsers));
}

struct CodeOptions {
    uint optimize = 1;
    bool inlineLeaves = true, jumpTables = true, siblingCalls = true, hidden = false;
    bool allowPointerSign = false, gnu = false, shareHeaders = true, guardCache = true, debug = false;
    bool standalone = false, wholeProgram = false;
    uint plainChar = CharType, version = 199901;

    bool operator==(const CodeOptions &other) const {
        return wholeProgram == other.wholeProgram && optimize == other.optimize &&
               inlineLeaves == other.inlineLeaves && hidden == other.hidden &&
               allowPointerSign == other.allowPointerSign && gnu == other.gnu && shareHeaders == other.shareHeaders &&
               guardCache == other.guardCache && debug == other.debug && standalone == other.standalone &&
               plainChar == other.plainChar && version == other.version &&
               jumpTables == other.jumpTables && siblingCalls == other.siblingCalls;
    }
};

// Never hide a verifier discrepancy by replaying a batch one file at a time.
struct VerificationFailure : std::runtime_error { using std::runtime_error::runtime_error; };

struct PhaseTimer {
    Clock::time_point wall;
    uint64_t cpu = 0;

    explicit PhaseTimer(bool enabled) {
        if (enabled) {
            wall = Clock::now();
            cpu = clock_gettime_nsec_np(CLOCK_PROCESS_CPUTIME_ID);
        }
    }

    void report(FILE *log, const char *label) const {
        // Count work on all compiler threads, excluding time spent waiting.
        double work = (clock_gettime_nsec_np(CLOCK_PROCESS_CPUTIME_ID) - cpu) / 1e6;
        double elapsed = std::chrono::duration<double, std::milli>(Clock::now() - wall).count();
        std::fprintf(log, " | %.3f ms %s | %.3f ms CPU", elapsed, label, work);
    }
};

inline std::runtime_error failure(const char *action, NSError *error) {
    return std::runtime_error(std::string(action) + ": " +
                              (error ? error.localizedDescription.UTF8String : "no result"));
}

template<class T>
struct Buffer {
    id<MTLBuffer> metal = nil;
    std::unique_ptr<T[]> host;
    T *data = nullptr;
    size_t capacity = 0, peakBytes = 0;

    // Transfer ownership only after the producing command has finished.
    // The next stage supplies a new element type and overwrites every
    // live entry. CPU buffers retain their own typed storage.
    template<class U>
    void takeMetal(Buffer<U> &from) {
        if (!from.metal) return;
        if (metal || host || from.host) throw std::runtime_error("conflicting compiler buffers");
        metal = from.metal;
        data = static_cast<T *>(metal.contents);
        capacity = metal.length / sizeof(T);
        from.metal = nil;
        from.data = nullptr;
        from.capacity = 0;
    }

    bool reserve(id<MTLDevice> device, size_t count) {
        peakBytes = std::max(peakBytes, sizeof(T) * count);
        if (capacity >= count) return false;
        if (device) {
            auto replacement = [device newBufferWithLength:sizeof(T) * count options:MTLResourceStorageModeShared];
            if (!replacement) throw std::runtime_error("Metal buffer allocation failed");
            metal = replacement;
            data = static_cast<T *>(metal.contents);
        } else {
            host.reset(new T[count]);
            data = host.get();
        }
        capacity = count;
        return true;
    }
};

// The high-water mark of each buffer survives until the Compiler is destroyed.
// A batch finishes before the next reserve or write, even on --repeat.
struct Arena {
    Buffer<File> files;
    Buffer<uint> owners;
    Buffer<uchar> src;
    Buffer<Chunk> chunks;
    Buffer<LexBlock> blocks;
    Buffer<Token> tokens;
    Buffer<HeaderGroup> headers;
    Buffer<WorkGrid> grids;
    Buffer<Symbol> symbols;
    Buffer<Records> records;
    Buffer<uint> table;
    Buffer<Scratch> scratch;
    Buffer<Op> ir;
    Buffer<Body> bodies;
    Buffer<uint> code;
    Buffer<Reloc> relocs;
    Buffer<Initial> initials;
    Buffer<uint> object;
    Buffer<LineRow> trace;
    Buffer<SourceDocument> documents;
    Buffer<uint> positions;
    Buffer<uchar> names;
    uint allocations = 0;
    size_t bytes = 0, reused = 0;
    size_t symbolPeak = 0, tablePeak = 0;
    // Reuse estimates at the same position for inputs with the same length.
    // Keep the largest group off the stack.
    struct Capacity { uint size, symbols, pages; };
    std::vector<Capacity> capacity;

    template<class T>
    void ensure(id<MTLDevice> device, Buffer<T> &buf, uint count) {
        allocations += buf.reserve(device, count);
        bytes += buf.capacity * sizeof(T);
    }

    Offsets prepare(id<MTLDevice> device, const CompilerInput *sources, uint count, const CodeOptions &code,
                    const DebugInputs &debug, size_t first, Buffer<uchar> *expanded, uint cursor) {
        bytes = 0;
        ensure(device, files, count);
        Offsets total = {};
        size_t sourceBytes = 0;
        for (uint i = 0; i < count; ++i) {
            sourceBytes += sources[i].size();
            if (sourceBytes > (count == 1 ? MaxSource : BatchBytes))
                throw std::runtime_error("compiler input exceeds batch capacity");
            uint n = uint(sources[i].size());
            File &f = files.data[i];
            f = File{};
            f.unit.size = n;
            f.unit.symbolCapacity = capacity[i].symbols;
            f.unit.allowPointerSign = code.allowPointerSign;
            f.unit.gnu = code.gnu;
            f.unit.version = code.version;
            f.unit.plainChar = code.plainChar;
            f.unit.hidden = code.hidden;
            f.unit.wholeProgram = code.wholeProgram;
            f.optimize = code.optimize;
            f.inlineLeaves = code.inlineLeaves;
            f.jumpTables = code.optimize && code.jumpTables;
            f.siblingCalls = code.siblingCalls;
            if (code.debug) {
                f.sources = debug.units.at(first + i);
                f.unit.debugBudget = debugBudget(f.sources, n);
            }
            f.base = total;
            f.typePages = capacity[i].pages;
            total.types += 1 + f.typePages;
            if (expanded && sources[i].offset != None) {
                f.textBase = sources[i].offset;
                if (size_t(f.textBase) + n >= expanded->capacity ||
                    expanded->data + f.textBase != reinterpret_cast<const uchar *>(sources[i].text.data()))
                    throw std::runtime_error("invalid shared source slice");
            } else {
                f.textBase = cursor;
                cursor += n + 1;
            }
            total.source += n + 1;
            total.chunk += chunksFor(n);
            total.scheduler += schedulerLanes(n);
            // The CPU reference always takes the direct scan path.
            f.blockCount = device ? blocksFor(n) : 0;
            total.block += f.blockCount;
            total.symbol += f.unit.symbolCapacity;
            total.table += tableSize(f.unit.symbolCapacity);
            total.ir += maxIR(n);
            total.code += maxCode(n);
            total.object += objectWords(n, n, code.gnu, f.unit.debugBudget);
        }

        bool compact = device && compactJobs(total);
        ensure(device, owners, total.chunk + (compact ? total.scheduler : 0));
        if (expanded && cursor > expanded->capacity) throw std::runtime_error("invalid source tail");
        ensure(device, src, expanded ? 0 : total.source);
        ensure(device, chunks, total.chunk);
        ensure(device, blocks, std::max(1u, total.block));
        // On Metal the compact lists occupy the same buffer as the
        // finished declaration headers. No pass needs both at once.
        uint words = compact ? JobKinds * total.symbol : 0;
        uint slots = uint((sizeof(uint) * words + sizeof(HeaderGroup) - 1) / sizeof(HeaderGroup));
        ensure(device, headers, std::max(total.chunk, slots));
        ensure(device, grids, JobKinds);
        ensure(device, symbols, total.symbol);
        ensure(device, records, total.types);
        if (!device) {
            for (uint i = 0; i < count; ++i) {
                Records *r = records.data + files.data[i].base.types;
                r->activate(capacity[i].pages);
                for (uint j = 1; j <= capacity[i].pages; ++j) r[j].activate(0);
            }
        }
        ensure(device, table, total.table);
        ensure(device, bodies, total.symbol);
        ensure(device, names, std::max(1u, uint(debug.names.size())));
        if (code.debug) {
            ensure(device, documents, uint(debug.documents.size()));
            ensure(device, positions, uint(debug.positions.size()));
            std::copy(debug.documents.begin(), debug.documents.end(), documents.data);
            std::copy(debug.positions.begin(), debug.positions.end(), positions.data);
            std::copy(debug.names.begin(), debug.names.end(), names.data);
        }

        uchar *text = expanded ? expanded->data : src.data;
        for (uint i = 0; i < count; ++i) {
            const File &f = files.data[i];
            if (!expanded || sources[i].offset == None) {
                std::memcpy(text + f.textBase, sources[i].text.data(), f.unit.size);
                text[f.textBase + f.unit.size] = 0;
            }
            std::fill_n(owners.data + f.base.chunk, chunksFor(f.unit.size), i);
            if (compact) std::fill_n(owners.data + total.chunk + f.base.scheduler, schedulerLanes(f.unit.size), i);
            for (uint j = 0; j < f.blockCount; ++j) {
                auto &b = blocks.data[f.base.block + j];
                uint first = j * ChunksPerBlock;
                b.firstChunk = f.base.chunk + first;
                b.chunkCount = std::min(uint(ChunksPerBlock), chunksFor(f.unit.size) - first);
            }
        }
        return total;
    }

    void reserveBackend(id<MTLDevice> device, Offsets total, uint exactFiles, uint cpuLanes,
                        const CompilerInput *inputs, uint count) {
        // The CPU and large Metal inputs have completed their prefix scan.
        // Repack only backend slices. Source bytes still use textBase.
        uint slots = total.source;
        if (exactFiles) {
            slots = total.ir = total.code = total.object = 0;
        }
        for (uint i = 0; i < exactFiles; ++i) {
            File &f = files.data[i];
            const Unit &u = f.unit;
            if (u.tokens > u.size) throw std::runtime_error("invalid token count from compiler");
            f.base.source = slots;
            f.base.ir = total.ir;
            f.base.code = total.code;
            f.base.object = total.object;
            slots += u.tokens + 1;
            total.ir += irBound(u.tokens, functionLimit(u.size));
            total.code += codeBound(u.tokens, functionLimit(u.size));
            total.object += objectWords(u.size, u.tokens, u.gnu, u.debugBudget);
        }
        ensure(device, tokens, slots);
        ensure(device, trace, files.data[0].unit.debugBudget ? slots : 1);
        // Imported leaf bodies occupy the tail of the shared IR allocation.
        // Directory offsets are relative to the beginning of each file's imports.
        uint working = total.ir;
        for (uint i = 0; i < count; ++i) {
            if (!inputs[i].imports) continue;
            File &f = files.data[i];
            f.unit.importBase = total.ir - f.base.ir;
            f.unit.importCount = inputs[i].importCount;
            if (inputs[i].imports->size() > None - total.ir) throw std::runtime_error("inline IR exceeds capacity");
            total.ir += uint(inputs[i].imports->size());
        }
        ensure(device, ir, total.ir);
        if (working != total.ir) for (uint i = 0; i < count; ++i) {
            if (auto *imports = inputs[i].imports) {
                std::copy(imports->begin(), imports->end(), ir.data + working);
                working += uint(imports->size());
            }
        }
        ensure(device, code, total.code);
        ensure(device, relocs, slots);
        ensure(device, initials, slots);
        uint parsers = parserSlots(total, count);
        if (device) {
            // initializeObjects is the final reader of parser scratch.
            // After its buffer barrier, markDefinitions can reuse the
            // same storage for its queue and then for the Mach-O images.
            static_assert(sizeof(Scratch) % sizeof(uint) == 0);
            uint words = parsers * uint(sizeof(Scratch) / sizeof(uint));
            ensure(device, object, std::max(total.object, words));
            scratch.metal = object.metal;
            reused = size_t(std::min(total.object, words)) * sizeof(uint);
        } else {
            // Leave the typed CPU allocations independent for verification.
            ensure(device, scratch, cpuLanes);
            ensure(device, object, total.object);
        }
    }
};

// A borrowed Mach-O image is valid until the next compilation on
// this Compiler. The reference compiler has a separate arena.
struct Product {
    Unit unit;
    std::string_view bytes;
};

// Member payloads can outlive several compilation groups. At the final
// submission the object data already occupies its archive position after
// the table of contents. Only the table's total length is still unknown.
struct LibraryView {
    std::string_view index, payload;
};

struct LibraryStorage {
    std::vector<library::Member> slices;
    Buffer<uchar> payload;
    Buffer<library::Member> members;
    Buffer<library::Name> names;
    Buffer<library::Order> left, right;
    Buffer<library::Plan> plan;
    Buffer<uint> index;
    Buffer<partial::Plan> linkPlan;
    Buffer<partial::Binding> bindings;
    Buffer<partial::Object> objects;
    Buffer<partial::Fragment> fragments;
    Buffer<program::Plan> programPlan;
    Buffer<program::Import> imports;
    Buffer<exports::Node> nodes;
    Buffer<uint> programImage;
    Buffer<uchar> sites;
    uint used = 0, count = 0, strings = 0, sections = 0;
    size_t extraPadding = 0;

    void reset() {
        slices.clear();
        used = count = strings = sections = 0;
        extraPadding = 0;
    }

    static size_t indexBound(size_t exports, size_t chars) {
        return library::Pairs + exports * 8 + 4 + ((chars + 7) & ~size_t(7));
    }

    // The combined header and symbol tables cannot be larger than the
    // originals. Allow a fresh alignment gap for each contribution.
    static size_t objectBound(size_t payloadBytes, size_t fragments) {
        return payloadBytes + 16 * fragments + 16;
    }

    // Return false for a library requiring Darwin's 64-bit offsets or a
    // buffer larger than this device permits. The driver can still stage
    // members for libtool, including the ones already collected here.
    bool append(id<MTLDevice> device, std::string_view name, const Product &product,
                size_t &allocations, bool link) {
        if (name.find_first_of("\r\n") != std::string_view::npos)
            throw std::runtime_error("newline in archive member name");
        const Unit &u = product.unit;
        uint width = alignTo(uint(name.size()), 8) + 4;
        size_t data = size_t(used) + library::Header + width;
        size_t length = data + ((product.bytes.size() + 7) & ~size_t(7));
        uint locals = u.localCount + u.labelCount;
        uint entries = link ? u.symbolCount - locals : u.definitions + u.objects - u.localCount;
        size_t total = size_t(count) + entries;
        size_t chars = size_t(strings) + u.stringSize;
        size_t bound = indexBound(total, chars);
        size_t limit = device ? std::min<size_t>(None, device.maxBufferLength) : None;
        if (length + bound > None || length > limit || bound > limit ||
            total * sizeof(library::Name) > limit || (slices.size() + 1) * sizeof(library::Member) > limit)
            return false;
        size_t pieces = size_t(sections) + sectionCount(u);
        // Each over-aligned contribution can introduce a gap inside its
        // section and one before the section. Also cover header rounding.
        size_t padding = extraPadding;
        if (link && u.dataShift > 1)
            padding += (size_t(8) << u.dataShift) * (2 * sectionCount(u) + 1);
        if (link && (objectBound(length, pieces) + padding > std::min<size_t>(limit, 0x7fffffffu) ||
                     pieces * sizeof(partial::Fragment) > limit ||
                     total * sizeof(partial::Binding) > limit)) return false;
        size_t symbols = symbolStart(u) + size_t(locals) * 16;
        size_t start = stringStart(u);
        if (symbols + size_t(entries) * 16 > start || start + u.stringSize > product.bytes.size())
            throw std::runtime_error("invalid export range from compiler");

        if (length > payload.capacity) {
            Buffer<uchar> replacement;
            size_t growth = std::max<size_t>(65536, 2 * payload.capacity);
            allocations += replacement.reserve(device, std::min(limit, std::max(growth, length)));
            if (used) std::memcpy(replacement.data, payload.data, used);
            payload = std::move(replacement);
        }
        auto *spelling = payload.data + used + library::Header;
        std::memcpy(spelling, name.data(), name.size());
        std::memset(spelling + name.size(), 0, width - name.size());
        std::memcpy(payload.data + data, product.bytes.data(), product.bytes.size());
        std::fill(payload.data + data + product.bytes.size(), payload.data + length, '\n');
        slices.push_back({used, width, u.objectSize, uint(data + symbols), uint(data + start),
                          uint(data + start + u.stringSize), count, entries, 0, 0, uint(link)});
        sections = uint(pieces);
        extraPadding = padding;
        used = uint(length);
        count = uint(total);
        strings = uint(chars);
        return true;
    }

    std::string_view object(size_t i) const {
        const auto &m = slices.at(i);
        return {reinterpret_cast<const char *>(payload.data + m.offset + library::Header + m.nameBytes),
                m.objectBytes};
    }

    void prepare(id<MTLDevice> device, size_t &allocations, bool link) {
        uint entries = std::max(count, 1u);
        uint bytes = uint(indexBound(count, strings));
        if (link) {
            bytes = std::max(bytes, uint(objectBound(used, sections) + extraPadding));
            allocations += linkPlan.reserve(device, 1);
            allocations += bindings.reserve(device, entries);
            allocations += objects.reserve(device, slices.size());
            allocations += fragments.reserve(device, sections);
            *linkPlan.data = {};
            linkPlan.data->members = uint(slices.size());
            linkPlan.data->names = count;
            linkPlan.data->fragments = sections;
            linkPlan.data->capacity = bytes;
        }
        allocations += members.reserve(device, slices.size());
        allocations += names.reserve(device, entries);
        allocations += left.reserve(device, entries);
        allocations += right.reserve(device, entries);
        allocations += plan.reserve(device, 1);
        allocations += index.reserve(device, bytes / 4);
        std::copy(slices.begin(), slices.end(), members.data);
        *plan.data = library::Plan{uint(slices.size()), count, bytes, 0, 0, 0, 0};
    }
};

struct PreprocessorArena {
    Buffer<pp::Source> files;
    Buffer<pp::NormalChunk> chunks;
    Buffer<uchar> raw, normalized, output;
    Buffer<uint> locations, active, origins;
    Buffer<pp::State> states;
    Buffer<pp::Lexeme> streams;
    Buffer<pp::Job> jobs;
    Buffer<pp::HeaderCache> headers;
    uint loaded = 0, chunkCount = 0, plainBytes = 0;
    std::vector<uint> capacities, streamCaps;
    static constexpr uint streamLimit = 1 << 20;

    struct Schedule {
        uint pending = 0, copies = 0;
        size_t bytes = 0, steps = 0;
        bool grow = false;
    };

    // Only requests that reached the same opening include in this
    // submission can share. The CPU oracle disables the optimization.
    Schedule schedule(uint n, uint *caps, uint &history) {
        Schedule next;
        for (uint j = 0; j < n; ++j) {
            auto &job = jobs.data[j];
            if (job.status != pp::FirstRequest || job.target < job.rootLimit ||
                !headers.data->slots[job.prefixKey]) continue;
            // A second spelling of a once-only header could return
            // without pushing an input. Never suspend peers for it.
            if (states.data[j].visited[job.target >> 5] & (1u << (job.target & 31))) {
                job.status = pp::Request;
                continue;
            }
            for (uint k = 0; k < j; ++k) {
                auto &prior = jobs.data[k];
                if (prior.status != pp::FirstRequest || prior.prefixKey != job.prefixKey ||
                    prior.history != job.history || prior.written != job.written ||
                    prior.target != job.target || states.data[k].inputCount != states.data[j].inputCount) continue;
                prior.prefixDepth = states.data[k].inputCount;
                prior.prefixSteps = states.data[k].steps;
                prior.prefixBytes = prior.written;
                job.status = pp::WaitPrefix;
                job.leader = k;
                break;
            }
        }
        // Move indices only. Waiting roots retain their original request
        // so they can fall back if expansion fails or restarts.
        for (uint j = 0; j < n; ++j) {
            auto &job = jobs.data[j];
            if (job.status == pp::Done || job.status == pp::Failed) continue;
            // Leaders always precede their waiting peers. Give every
            // newly shared state its own identity, even if two groups
            // later request the same header with different macro sets.
            if (job.status == pp::PrefixReady) job.history = ++history;
            if (job.status == pp::FirstRequest) job.status = pp::Request;
            if (job.status == pp::WaitPrefix) {
                const auto &prior = jobs.data[job.leader];
                if (prior.status == pp::PrefixReady) {
                    if (prior.written > prior.capacity) throw std::runtime_error("invalid header prefix length");
                    uint steps = states.data[job.leader].steps - prior.prefixSteps;
                    if (steps <= pp::MaxSteps - states.data[j].steps) {
                        job.status = pp::CopyPrefix;
                        job.history = prior.history;
                        ++next.copies;
                        next.bytes += prior.written - prior.prefixBytes;
                        next.steps += steps;
                        if (caps[j] < prior.written) {
                            caps[j] = std::min(uint(MaxSource), std::max(2 * caps[j], prior.written));
                            next.grow = true;
                        }
                    } else job.status = pp::Request;
                } else if (!prior.prefixDepth || prior.status == pp::GrowStream ||
                           prior.status == pp::Failed || prior.status == pp::Done) {
                    job.status = pp::Request;
                } else continue;
            }
            active.data[next.pending++] = j;
        }
        return next;
    }

    // During growth, retain the old buffer until all occupied slices
    // have moved. A warm allocation can move slices in place.
    template<class T>
    struct Repack {
        Buffer<T> &current;
        Buffer<T> replacement;
        Repack(Buffer<T> &buffer, id<MTLDevice> device, uint total) : current(buffer) {
            if (total > current.capacity) replacement.reserve(device, total);
        }
        void move(uint dst, uint src, uint count) {
            if (!count) return;
            if (replacement.data)
                std::memcpy(replacement.data + dst, current.data + src, count * sizeof(T));
            else if (src != dst)
                std::memmove(current.data + dst, current.data + src, count * sizeof(T));
        }
        void commit() {
            if (replacement.data) current = std::move(replacement);
        }
    };

    // A full output slice resumes at its first uncommitted token. A
    // larger macro stream restarts only that translation unit. Rebuild
    // the whole group if it must split to respect either memory budget.
    bool grow(id<MTLDevice> device, uint n, const uint *caps, const uint *streamSizes) {
        uint bytes = 0, tokens = 0;
        for (uint j = 0; j < n; ++j) {
            bytes += caps[j];
            tokens += pp::streamSpace(streamSizes[j]);
            if (bytes > MaxSource || tokens > streamLimit) return false;
        }
        bytes += n; // reserve each output's sentinel, including at 16 MiB
        Repack<uchar> text(output, device, bytes + plainBytes);
        Repack<uint> maps(origins, device, bytes);
        Repack<pp::Lexeme> lexemes(streams, device, tokens);
        // Slices only grow, so a move can overwrite only slices to its
        // right. Move the last one first, including already finished jobs.
        for (uint index = n; index; --index) {
            uint j = index - 1;
            auto &job = jobs.data[j];
            bytes -= caps[j] + 1;
            tokens -= pp::streamSpace(streamSizes[j]);
            uint live = job.status == pp::Grow ? job.pending.count :
                        job.status == pp::Probe ? job.probe.count :
                        job.status == pp::Request && job.resource ? job.embed.count : 0;
            if (job.written > job.capacity || live > job.streamCapacity)
                throw std::runtime_error("invalid preprocessor growth request");
            if (job.status == pp::GrowStream) {
                job.status = pp::Start;
                job.written = 0;
                job.diag = {};
            } else {
                uint used = job.written + uint(job.status == pp::Done);
                text.move(bytes, job.base, used);
                maps.move(bytes, job.base, used);
                if (live) lexemes.move(tokens, job.streamBase, live);
            }
            job.base = bytes;
            job.capacity = caps[j];
            job.streamBase = tokens;
            job.streamCapacity = streamSizes[j];
        }
        text.commit();
        maps.commit();
        lexemes.commit();
        return true;
    }

    // Headers arrive incrementally. Double the source buffers on growth.
    // If any backing store moves, rebuild it from the immutable host copy.
    bool upload(id<MTLDevice> device, const SourceStore &store, uint version) {
        if (loaded == store.files.size()) return false;
        size_t n = store.raw.size();
        bool reset = !loaded;
        // Source descriptors are small. Keep them stable as headers arrive
        // so loading a new descriptor never invalidates a normalized root.
        files.reserve(device, pp::MaxFiles);
        if (raw.capacity < n) {
            // Leave room for includes instead of immediately doubling the
            // backing stores on the first #include in a large file.
            size_t extra = std::min(n / 4, size_t(BatchBytes));
            size_t bytes = std::min(MaxStoreBytes, std::max(n + extra, raw.capacity * 2));
            raw.reserve(device, bytes);
            normalized.reserve(device, bytes);
            locations.reserve(device, bytes);
            reset = true;
        }
        if (reset) loaded = 0;
        uint offset = store.files[loaded].base;
        std::memcpy(raw.data + offset, store.raw.data() + offset, n - offset);
        uint first = loaded;
        for (; loaded < store.files.size(); ++loaded) {
            auto &file = files.data[loaded];
            file = store.files[loaded];
            file.length = None;
            file.version = version;
            file.chunkCount = device ? pp::normalChunksFor(file.size) : 0;
        }
        mapChunks(device, first);
        return true;
    }

    void mapChunks(id<MTLDevice> device, uint first) {
        chunkCount = 0;
        for (uint i = first; i < loaded; ++i) {
            auto &file = files.data[i];
            file.firstChunk = chunkCount;
            chunkCount += file.chunkCount;
        }
        chunks.reserve(device, std::max(1u, chunkCount));
        for (uint i = first; i < loaded; ++i) {
            const auto &file = files.data[i];
            for (uint j = 0; j < file.chunkCount; ++j) {
                auto &b = chunks.data[file.firstChunk + j];
                b.file = i;
                b.base = file.base;
                b.version = file.version;
                b.begin = file.base + j * pp::NormSize;
                b.end = std::min(b.begin + pp::NormSize, file.base + file.size);
            }
        }
    }
};

class Compiler {
    friend class CompiledFile;
    id<MTLDevice> device = nil;
    id<MTLLibrary> library = nil;
    id<MTLBinaryArchive> archive = nil;
    id<MTLCommandQueue> queue = nil;
    id<MTLCommandBuffer> commands = nil;
    id<MTLComputeCommandEncoder> encoder = nil;
    NSMutableDictionary<NSString *, id<MTLComputePipelineState>> *pipelines = nil;
    Arena arena;
    PreprocessorArena ppArena;
    LibraryStorage archiveData;
    FILE *profile = nullptr;
    bool timing = false;
    CodeOptions code;
    size_t allocations = 0;
    uint cpuLimit = 8;
    const bool checkPrefixes;

    id<MTLComputePipelineState> pipeline(NSString *name) {
        if (!pipelines[name]) {
            id<MTLFunction> fn = [library newFunctionWithName:name];
            if (!fn) throw std::runtime_error(std::string("missing Metal function ") + name.UTF8String);
            NSError *error = nil;
            id<MTLComputePipelineState> p;
            if (archive) {
                MTLComputePipelineDescriptor *d = [MTLComputePipelineDescriptor new];
                d.computeFunction = fn;
                d.binaryArchives = @[archive];
                p = [device newComputePipelineStateWithDescriptor:d
                                                        options:MTLPipelineOptionFailOnBinaryArchiveMiss
                                                     reflection:nil error:&error];
            } else p = [device newComputePipelineStateWithFunction:fn error:&error];
            if (!p) throw failure(name.UTF8String, error);
            pipelines[name] = p;
        }
        return pipelines[name];
    }

    static uint groupWidth(id<MTLComputePipelineState> p) {
        return uint(std::min(p.maxTotalThreadsPerThreadgroup, 4 * p.threadExecutionWidth));
    }

    template<class... Args>
    void bindBuffers(id<MTLComputePipelineState> p, Buffer<Args> &...args) {
        if (!encoder) {
            if (!commands) commands = [queue commandBuffer];
            encoder = [commands computeCommandEncoder];
            if (!encoder) throw std::runtime_error("could not encode Metal commands");
        } else {
            [encoder memoryBarrierWithScope:MTLBarrierScopeBuffers];
        }
        ++counts.dispatches;
        [encoder setComputePipelineState:p];
        NSUInteger index = 0;
        ([encoder setBuffer:args.metal offset:0 atIndex:index++], ...);
    }

    template<class F, class... Args>
    void dispatch(NSString *name, uint count, F cpu, Buffer<Args> &...args) {
        if (!device) {
            for (uint i = 0; i < count; ++i) cpu(args.data..., i);
            return;
        }
        auto p = pipeline(name);
        bindBuffers(p, args...);
        [encoder dispatchThreads:MTLSizeMake(count, 1, 1) threadsPerThreadgroup:MTLSizeMake(groupWidth(p), 1, 1)];
    }

    // Separate threadgroups keep unrelated include stacks and long files
    // from holding up their neighbors in the same SIMD group. Cooperative
    // passes also use the other lanes for work within the file.
    enum FileWork { OneThread, OneGroup };
    template<class F, class... Args>
    void dispatchFiles(NSString *name, uint files, FileWork work, F cpu, Buffer<Args> &...args) {
        if (!device) return dispatch(name, files, cpu, args...);
        auto p = pipeline(name);
        bindBuffers(p, args...);
        uint width = work == OneThread ? 1 : uint(std::min(p.threadExecutionWidth, p.maxTotalThreadsPerThreadgroup));
        [encoder dispatchThreadgroups:MTLSizeMake(files, 1, 1) threadsPerThreadgroup:MTLSizeMake(width, 1, 1)];
    }

    void schedule(Offsets total, uint files, Buffer<uint> &jobs) {
        Arena &a = arena;
        uint workers = total.chunk * WorkersPerChunk;
        uint parsers = parserSlots(total, files);
        WorkGrid *grids = a.grids.data;
        if (!device || !compactJobs(total)) {
            jobs.data = a.owners.data;
            jobs.metal = a.owners.metal;
            for (uint k = 0; k < JobKinds; ++k)
                grids[k] = WorkGrid{1, 1, 1, device ? workers : files, 0, 1, 0};
            return;
        }
        jobs.metal = a.headers.metal;
        // Parsing, optimization, lowering and debug mapping share one grid. Respect
        // the smallest supported threadgroup size among its consumers.
        uint width = std::min(groupWidth(pipeline(@"parseBodies")), groupWidth(pipeline(@"lowerBodies")));
        if (code.optimize >= 2) width = std::min(width, groupWidth(pipeline(@"simplifyBodies")));
        if (code.debug) width = std::min(width, groupWidth(pipeline(@"mapDebugLines")));
        grids[FunctionJobs] = WorkGrid{1, 1, 1, 0, 0, width, parsers};
        grids[InitializerJobs] = WorkGrid{1, 1, 1, 0, total.symbol, groupWidth(pipeline(@"initializeObjects")), parsers};
        grids[SymbolJobs] = WorkGrid{1, 1, 1, 0, 2 * total.symbol, groupWidth(pipeline(@"packObject")), workers};
        auto p = pipeline(@"scheduleSymbols");
        bindBuffers(p, a.files, a.owners, a.symbols, a.bodies, jobs, a.grids);
        [encoder setBufferOffset:total.chunk * sizeof(uint) atIndex:1];
        [encoder dispatchThreads:MTLSizeMake(total.scheduler, 1, 1)
            threadsPerThreadgroup:MTLSizeMake(groupWidth(p), 1, 1)];
        // Publish the arguments before the indirect pass begins. Both
        // encoders belong to one command buffer with tracked hazards.
        [encoder endEncoding];
        encoder = nil;
    }

    template<class F, class... Args>
    void dispatchJobs(NSString *name, uint kind, F cpu, Buffer<Args> &...args) {
        Buffer<WorkGrid> &grids = arena.grids;
        const WorkGrid &grid = grids.data[kind];
        if (!grid.limit) {
            dispatch(name, grid.count, cpu, args..., grids);
            return;
        }
        bindBuffers(pipeline(name), args..., grids);
        [encoder dispatchThreadgroupsWithIndirectBuffer:grids.metal
                                    indirectBufferOffset:kind * sizeof(WorkGrid)
                                   threadsPerThreadgroup:MTLSizeMake(grid.width, 1, 1)];
    }

    double finish() {
        if (!device) return 0;
        id<MTLCommandBuffer> pending = commands;
        endEncoding();
        ++counts.submissions;
        [pending commit];
        [pending waitUntilCompleted];
        if (pending.status != MTLCommandBufferStatusCompleted)
            throw failure("Metal command buffer failed", pending.error);
        return 1000 * (pending.GPUEndTime - pending.GPUStartTime);
    }

public:
    struct Counts {
        uint64_t compilations = 0, retries = 0, dispatches = 0, splits = 0, submissions = 0;
    } counts;

    explicit Compiler(bool cpu, const char *archivePath = nullptr, const char *jobLimit = nullptr,
                      bool checkPrefixes = false) : checkPrefixes(checkPrefixes) {
        if (cpu) {
            if (jobLimit && *jobLimit) {
                uint n = 0;
                const char *end = jobLimit + std::strlen(jobLimit);
                auto result = std::from_chars(jobLimit, end, n);
                if (result.ec != std::errc{} || result.ptr != end || !n)
                    throw std::runtime_error("CMETAL_CPU_JOBS must be a positive integer");
                cpuLimit = std::min(cpuLimit, n);
            }
            return;
        }
        device = MTLCreateSystemDefaultDevice();
        if (!device || !device.hasUnifiedMemory)
            throw std::runtime_error("no unified-memory Metal device visible. Run in a GPU-enabled "
                                     "session or select --cpu for the reference path");
        auto bytes = compilerLibrary();
        auto data = dispatch_data_create(bytes.data(), bytes.size(), nullptr, DISPATCH_DATA_DESTRUCTOR_DEFAULT);
        NSError *error = nil;
        library = [device newLibraryWithData:data error:&error];
        if (!library) throw failure("load Metal library", error);
        // Explicit archives are strict. A stale or incompatible file should
        // fail at the first miss instead of silently compiling the pipeline.
        const char *path = archivePath ? archivePath : std::getenv("CMETAL_BINARY_ARCHIVE");
        if (path && *path) {
            NSString *file = [[NSFileManager defaultManager]
                stringWithFileSystemRepresentation:path length:std::strlen(path)];
            MTLBinaryArchiveDescriptor *d = [MTLBinaryArchiveDescriptor new];
            d.url = [NSURL fileURLWithPath:file];
            archive = [device newBinaryArchiveWithDescriptor:d error:&error];
            if (!archive) throw failure("load Metal binary archive", error);
        }
        queue = [device newCommandQueue];
        if (!queue) throw std::runtime_error("could not create Metal command queue");
        pipelines = [NSMutableDictionary dictionary];
    }

    // An exception during setup can leave a partially encoded batch.
    // Drop it before accepting another request on this queue.
    void endEncoding() {
        [encoder endEncoding];
        encoder = nil;
        commands = nil;
    }
    ~Compiler() { endEncoding(); }
    void beginRequest(CodeOptions settings, FILE *profileLog, bool includeTimings = false) {
        endEncoding();
        profile = profileLog;
        timing = includeTimings;
        code = settings;
        archiveData.reset();
        counts = {};
        allocations = 0;
    }
    size_t bufferAllocations() const { return allocations; }
    size_t pipelineCount() const { return pipelines.count; }

    // The expanded text can hide bugs in inactive branches or discarded
    // comments. Compare normalized bytes and their physical offsets too.
    void verifyNormalization(const Compiler &reference, const SourceStore &store) const {
        auto &a = ppArena;
        auto &b = reference.ppArena;
        if (a.loaded != store.files.size() || a.loaded != b.loaded)
            throw VerificationFailure("Metal/CPU source store mismatch");
        for (uint i = 0; i < a.loaded; ++i) {
            auto &f = a.files.data[i], &g = b.files.data[i];
            auto &source = store.files[i];
            uint base = source.base;
            if (f.length != g.length || f.length > source.size ||
                f.diag.error != g.diag.error || f.diag.pos != g.diag.pos ||
                std::memcmp(a.normalized.data + base, b.normalized.data + base, f.length + 1) ||
                std::memcmp(a.locations.data + base, b.locations.data + base, (f.length + 1) * sizeof(uint))) {
                auto *path = store.inputPath(i);
                throw VerificationFailure("Metal/CPU normalization mismatch for " +
                    (path ? path->string() : "synthetic source " + std::to_string(i)));
            }
        }
    }

    void verifyPrefixes(const CompilerInput *sources, const Buffer<uchar> &text, uint count) const {
        for (uint i = 0; i < count; ++i) {
            auto &file = arena.files.data[i];
            if (!file.blockCount) continue;
            // The lexer reads one byte of lookahead. An SDK buffer can end
            // exactly at a page boundary. Check our staged copy and sentinel
            // against the caller's bytes before scanning that copy.
            uint state = Plain, tokens = 0, size = file.unit.size;
            if (size != sources[i].size() || size_t(file.textBase) + size >= text.capacity)
                throw VerificationFailure("invalid lexical source range");
            const uchar *bytes = text.data + file.textBase;
            if (bytes[size] || std::memcmp(bytes, sources[i].text.data(), size))
                throw VerificationFailure("Metal/CPU lexical source mismatch");
            int depth = 0;
            for (uint start = 0; start < size; start += ChunkSize) {
                auto &c = arena.chunks.data[file.base.chunk + start / ChunkSize];
                if (c.state != state || c.first != tokens || c.depth != depth)
                    throw VerificationFailure("Metal/CPU lexical prefix mismatch at byte " + std::to_string(start));
                uint end = std::min(size, start + ChunkSize);
                for (uint j = start; j < end; ++j) {
                    uint k = step(state, bytes + j, size - j, file.unit.version);
                    tokens += k != 0;
                    depth += int(k == '{') - int(k == '}');
                }
                if (c.count != tokens - c.first)
                    throw VerificationFailure("Metal/CPU chunk count mismatch at byte " + std::to_string(start));
            }
            if (tokens != file.unit.tokens) throw VerificationFailure("Metal/CPU file token count mismatch");
        }
    }

    // Start a new file store. Repeated passes over it can reuse normalized
    // headers, but each translation unit always starts with fresh macros.
    void beginSources(uint plainBytes = 0) {
        ppArena.plainBytes = device ? plainBytes : 0;
        ppArena.loaded = 0;
        ppArena.capacities.clear();
        ppArena.streamCaps.clear();
        ppArena.headers.reserve(device, 1);
        ppArena.headers.data->count = ppArena.headers.data->used = 0;
        std::fill_n(ppArena.headers.data->slots, pp::HeaderSlots, 0u);
    }

    std::vector<Prepared> preprocess(SourceStore &store, uint first, uint count, bool useCaches = true) {
        PhaseTimer timer(timing);
        uint rounds = 0, resumed = 0, replays = 0, maxSlots = 1;
        bool indexed = false;
        size_t visits = 0, skipped = 0, requests = 0, hits = 0, cached = 0, rescanned = 0, moves = 0;
        size_t copies = 0, sharedBytes = 0, steps = 0, sharedSteps = 0;
        size_t guards = 0, guardedSteps = 0, lineCopies = 0;
        double gpu = 0;
        auto &p = ppArena;
        if (device) {
            // The previous object's bytes have been checked and staged.
            // Drop scratch's duplicate binding before changing its backing.
            arena.scratch.metal = nil;
            p.states.takeMetal(arena.object);
            p.streams.takeMetal(arena.tokens);
        }
        std::vector<Prepared> results(count);
        // Keep a normal 64-file batch in one dispatch. Subdivide if expanded
        // text and 32-bit source maps need more than 80 MiB, or a few
        // unusually large macro expansions need over 24 MiB of tokens.
        constexpr uint width = 64;
        p.capacities.resize(store.roots.size());
        p.streamCaps.resize(store.roots.size(), pp::InitialTokens);
        for (uint group = 0; group < count;) {
            uint n = std::min(width, count - group);
            p.states.reserve(device, n);
            p.jobs.reserve(device, n);
            p.active.reserve(device, n);
            auto *caps = p.capacities.data() + first + group;
            auto *streams = p.streamCaps.data() + first + group;
            for (uint j = 0; j < n; ++j) {
                auto &root = store.files[store.roots[first + group + j]];
                if (!caps[j]) caps[j] = std::min(uint(MaxSource), std::max(4096u, 2 * root.size));
            }
            bool restart = true;
            uint active = 0, history = 0;
            bool copying = false;
            for (;;) {
                if (restart) {
                    uint total = 0, tokens = 0;
                    for (uint j = 0; j < n; ++j) {
                        uint space = pp::streamSpace(streams[j]);
                        if (total + caps[j] > MaxSource || tokens + space > p.streamLimit) { n = j; break; }
                        p.active.data[j] = j;
                        auto &job = p.jobs.data[j];
                        job = pp::Job{};
                        job.root = store.roots[first + group + j];
                        job.preamble = store.preamble;
                        job.useCaches = useCaches;
                        job.guardCache = useCaches && code.guardCache;
                        if (useCaches && code.shareHeaders && n > 1)
                            job.rootLimit = uint(store.roots.size()) + uint(store.preamble != None);
                        job.gnu = code.gnu;
                        job.version = code.version;
                        job.plainChar = code.plainChar;
                        job.standalone = code.standalone;
                        job.streamBase = tokens;
                        job.streamCapacity = streams[j];
                        tokens += space;
                        job.base = total + j; // one extra byte and map entry per result
                        job.capacity = caps[j];
                        total += caps[j];
                    }
                    p.output.reserve(device, total + n + p.plainBytes);
                    p.origins.reserve(device, total + n);
                    p.streams.reserve(device, tokens);
                    active = n;
                    copying = false;
                    restart = false;
                }
                bool added = p.upload(device, store, code.version);
                if (added) {
                    if (p.chunkCount)
                        dispatch(@"summarizeNormalization", p.chunkCount * pp::NormStates,
                                 summarizeNormalization, p.chunks, p.raw);
                    dispatch(@"normalizeSources", p.loaded, normalizeSources, p.files,
                             p.raw, p.normalized, p.locations, p.chunks);
                    if (p.chunkCount)
                        dispatch(@"emitNormalization", p.chunkCount, emitNormalization, p.chunks,
                                 p.raw, p.normalized, p.locations);
                }
                // Until compilation begins, the instruction buffer is free.
                // Rebuild line records once on a repeated compilation, then
                // only for newly loaded headers. A growing raw store resets
                // the complete map before the backing buffer can move.
                if (device && (added || !rounds)) {
                    if (!added) p.mapChunks(device, 0);
                    indexed |= p.chunkCount != 0;
                    arena.code.reserve(device, indexed ? p.raw.capacity : 1);
                    if (p.chunkCount)
                        dispatch(@"indexSourceLines", p.chunkCount * pp::NormSize, indexSourceLines, p.chunks,
                                 p.files, p.normalized, arena.code);
                }
                // Reuse the lexer's chunk owner array for this round's
                // copy queue. Jobs have separate output and queue slices.
                if (device)
                    arena.owners.reserve(device, indexed ? 1 + p.origins.capacity / pp::MinCopy : 1);
                if (copying)
                    dispatch(@"copyPrefixes", active * pp::CopyWidth, copyPrefixes, p.states, p.jobs,
                             p.active, p.output, p.origins);
                // Prefix copies are complete. Each active root now owns its
                // state, expansion stream and output. Only the host updates
                // the header cache, between submissions.
                auto runRoots = [&](auto &...buffers) {
                    if (device || !useCaches || active == 1)
                        return dispatchFiles(@"preprocessSources", active, OneThread, preprocessSources, buffers...);
                    uint bytes = 0;
                    for (uint k = 0; k < active; ++k)
                        bytes += store.files[p.jobs.data[p.active.data[k]].root].size;
                    uint lanes = cpuSlots(active, bytes);
                    maxSlots = std::max(maxSlots, lanes);
                    runTasks(active, lanes, [&](uint i, uint) { preprocessSources(buffers.data..., i); });
                };
                runRoots(p.files, p.normalized, p.locations, p.active, p.states, p.jobs,
                         p.output, p.origins, p.headers, p.raw, p.streams, arena.code, arena.owners);
                if (indexed)
                    dispatch(@"copySourceLines", active * pp::LineWorkers, copySourceLines, p.jobs, p.active,
                             arena.owners, arena.code, p.normalized, p.locations, p.output, p.origins);
                gpu += finish();
                ++rounds;
                visits += active;
                skipped += n - active;
                uint outputs = 0, enlarged = 0;
                for (uint k = 0; k < active; ++k) {
                    uint j = p.active.data[k];
                    auto &job = p.jobs.data[j];
                    lineCopies += job.queued;
                    hits += job.work.headerHits;
                    steps += job.work.steps;
                    guards += job.work.guards;
                    guardedSteps += job.work.guardedSteps;
                    moves += job.work.tokenMoves;
                    cached += job.work.cached;
                    rescanned += job.work.expansions - job.work.cached;
                    if (job.status == pp::Grow) {
                        caps[j] = std::min(uint(MaxSource), std::max(caps[j] * 2, job.pending.required));
                        ++outputs;
                    } else if (job.status == pp::GrowStream) {
                        streams[j] = std::min(uint(pp::MaxExpanded), streams[j] * 4);
                        ++enlarged;
                    } else if (job.status == pp::Request || job.status == pp::FirstRequest ||
                               job.status == pp::Probe) {
                        ++requests;
                        if (!store.resolve(job, p.normalized.data, p.states.data[j], *p.headers.data)) {
                            job.status = pp::Failed;
                            job.diag.error = job.resource ? PPResource : PPNotFound;
                        }
                    }
                }
                auto next = p.schedule(n, caps, history);
                if (outputs || enlarged || next.grow) {
                    ++counts.retries;
                    // Keep --verify's single-root CPU oracle independent
                    // of both the replacement cache and output continuation.
                    restart = !useCaches || !p.grow(device, n, caps, streams);
                    if (!restart) resumed += outputs;
                    replays += restart ? n : enlarged;
                }
                if (!next.pending) break;
                active = next.pending;
                copying = !restart && next.copies;
                if (copying) {
                    copies += next.copies;
                    sharedBytes += next.bytes;
                    sharedSteps += next.steps;
                }
            }
            for (uint j = 0; j < n; ++j) {
                const auto &job = p.jobs.data[j];
                auto &result = results[group + j];
                result.diag = job.diag;
                result.saveControls(p.states.data[j]);
                if (job.status == pp::Failed) continue;
                size_t end = size_t(job.base) + job.written;
                if (job.status != pp::Done || job.written > job.capacity ||
                    end >= p.output.capacity || end >= p.origins.capacity || p.output.data[end])
                    throw std::runtime_error("invalid preprocessor result");
                auto *text = reinterpret_cast<const char *>(p.output.data + job.base);
                auto *map = p.origins.data + job.base;
                // Earlier groups will be overwritten before preprocess returns.
                // Keep the CPU verifier on its independent copied path.
                if (device && group + n == count) {
                    result.shared = CompilerInput{std::string_view(text, job.written), job.base};
                    result.sharedOrigins = map;
                } else {
                    result.saved.assign(text, job.written);
                    result.savedOrigins.assign(map, map + job.written + 1);
                }
                const auto &state = p.states.data[j];
                if (state.includedCount > store.files.size() + store.probeCount())
                    throw std::runtime_error("invalid include list");
                result.included.assign(state.included, state.included + state.includedCount);
            }
            group += n;
        }
        if (profile) {
            size_t headers = store.files.size() - store.roots.size() - (store.preamble != None);
            std::fprintf(profile, "preprocess | %u root%s, %zu header%s, %u round%s",
                         count, count == 1 ? "" : "s", headers, headers == 1 ? "" : "s",
                         rounds, rounds == 1 ? "" : "s");
            if (timing) timer.report(profile, "preprocessing");
            if (maxSlots > 1) std::fprintf(profile, " | %u CPU worker slots", maxSlots);
            std::fprintf(profile, " | %u output resumes, %u root replays", resumed, replays);
            std::fprintf(profile, " | %zu root visit%s, %zu skipped | %zu header hit%s, %zu request%s"
                                  " | %zu cached expansion%s, %zu rescan%s",
                         visits, visits == 1 ? "" : "s", skipped, hits, hits == 1 ? "" : "s",
                         requests, requests == 1 ? "" : "s", cached, cached == 1 ? "" : "s",
                         rescanned, rescanned == 1 ? "" : "s");
            std::fprintf(profile, " | %zu header %s, %zu reused byte%s",
                         copies, copies == 1 ? "copy" : "copies", sharedBytes, sharedBytes == 1 ? "" : "s");
            std::fprintf(profile, " | %zu preprocessing steps, %zu shared steps", steps, sharedSteps);
            std::fprintf(profile, " | %zu guard skips, %zu guarded steps", guards, guardedSteps);
            std::fprintf(profile, " | %zu token moves", moves);
            if (indexed) std::fprintf(profile, " | %zu parallel line copies", lineCopies);
            if (timing && device) std::fprintf(profile, " | %.3f ms GPU", gpu);
            std::fputc('\n', profile);
        }
        return results;
    }

    bool appendMember(std::string_view name, const Product &product, bool link) {
        return archiveData.append(device, name, product, allocations, link);
    }
    std::string_view memberBytes(size_t i) const { return archiveData.object(i); }

    uint sortNames(bool link) {
        auto &a = archiveData;
        if (a.slices.empty()) throw std::runtime_error("no input objects");
        a.prepare(device, allocations, link);
        dispatch(@"indexMembers", uint(a.slices.size()), indexMembers, a.members, a.payload, a.names, a.left);
        dispatch(@"layoutLibrary", 1, layoutLibrary, a.plan, a.members);
        auto *src = &a.left, *dst = &a.right;
        uint rounds = 0;
        for (uint width = 1; width < a.count; width *= 2) {
            dispatch(@"mergeExports", a.count, mergeExports, a.plan, a.payload, a.names, *src, *dst);
            std::swap(src, dst);
            ++rounds;
        }
        return rounds;
    }

    LibraryView buildLibrary() {
        auto &a = archiveData;
        uint rounds = sortNames(false);
        auto *src = rounds & 1 ? &a.right : &a.left;
        dispatch(@"packLibrary", std::max(a.count, 1u), packLibrary, a.plan, a.members, a.payload,
                 a.names, *src, a.index);
        double gpu = finish();
        const auto &layout = *a.plan.data;
        if (layout.error || !layout.table || layout.table > a.index.capacity * 4)
            throw std::runtime_error("invalid archive symbol table");
        if (profile) {
            std::fprintf(profile, "archive | %zu member%s, %u export%s, %u merge pass%s, %s index, %zu bytes",
                         a.slices.size(), a.slices.size() == 1 ? "" : "s", a.count, a.count == 1 ? "" : "s",
                         rounds, rounds == 1 ? "" : "es", layout.duplicates ? "member-order" : "sorted",
                         size_t(layout.table) + a.used);
            if (timing && device) std::fprintf(profile, " | %.3f ms GPU", gpu);
            std::fputc('\n', profile);
        }
        return {{reinterpret_cast<const char *>(a.index.data), layout.table},
                {reinterpret_cast<const char *>(a.payload.data), a.used}};
    }

    std::string_view buildRelocatable() {
        auto &a = archiveData;
        uint rounds = sortNames(true);
        auto &order = rounds & 1 ? a.right : a.left;
        auto &map = rounds & 1 ? a.left : a.right;
        uint lanes = partial::Width * uint(a.slices.size());
        if (a.count)
            dispatch(@"resolveSymbols", a.count, resolveSymbols, a.plan, a.members, a.payload, a.names,
                     order, a.bindings);
        dispatch(@"layoutLink", 1, layoutLink, a.linkPlan, a.plan, a.members, a.payload,
                 a.bindings, a.objects, a.fragments, a.index);
        if (a.count)
            dispatch(@"bindSymbols", a.count, bindSymbols, a.linkPlan, a.members, a.payload, a.objects,
                     a.fragments, a.bindings, a.names, order, map, a.index);
        dispatch(@"copyObjects", lanes, copyObjects, a.linkPlan, a.members, a.payload, a.objects,
                 a.fragments, a.index);
        dispatch(@"relocateObjects", lanes, relocateObjects, a.linkPlan, a.members, a.payload, a.objects,
                 a.fragments, map, a.index);
        double gpu = finish();
        const auto &p = *a.linkPlan.data;
        if (p.error == partial::TooLarge) return {};
        if (p.error == partial::SectionConflict)
            throw std::runtime_error("incompatible section attributes in relocatable link");
        if (p.error == partial::Duplicate) {
            const auto &name = a.names.data[p.first];
            const auto *text = reinterpret_cast<const char *>(a.payload.data);
            auto member = [&](uint id) {
                const auto &m = a.slices.at(a.names.data[id].member);
                return std::string(text + m.offset + library::Header);
            };
            throw std::runtime_error("duplicate symbol " + std::string(text + name.text, name.length - 1) +
                                     " in " + member(p.first) + " and " + member(p.second));
        }
        if (p.error || !p.size || p.size > a.index.capacity * 4)
            throw std::runtime_error("invalid relocatable object layout");
        if (profile) {
            std::fprintf(profile, "partial link | %u objects, %u sections, %u locals, %u exports, "
                         "%u imports, %u relocations, %u bytes", p.members, p.sections, p.locals,
                         p.exports, p.imports, p.relocations, p.size);
            if (timing && device) std::fprintf(profile, " | %.3f ms GPU", gpu);
            std::fputc('\n', profile);
        }
        return {reinterpret_cast<const char *>(a.index.data), p.size};
    }

    std::string_view buildProgram(const std::vector<std::string> &libraries, U64 elfBase) {
        auto &a = archiveData;
        auto &p = a.programPlan;
        auto &map = a.imports;
        auto &image = a.programImage;
        auto &sites = a.sites;
        allocations += p.reserve(device, 1);
        *p.data = {};
        p.data->input = *a.linkPlan.data;
        p.data->elfBase = elfBase;
        size_t entries = elfBase ? 1 : p.data->input.imports + p.data->input.exports;
        size_t nodes = elfBase ? 1 : 2 * size_t(p.data->input.exports) + 3;
        if (device && (nodes * sizeof(exports::Node) > device.maxBufferLength ||
                       entries * sizeof(program::Import) > device.maxBufferLength))
            throw std::runtime_error("executable symbols exceed Metal buffer limit");
        allocations += map.reserve(device, std::max<size_t>(entries, 1));
        allocations += a.nodes.reserve(device, nodes);
        SystemImports imports;
        for (auto &name : libraries) imports.add(*p.data, name);
        imports.resolve(*p.data, a.index.data, map.data);

        dispatch(@"layoutProgram", 1, layoutProgram, p, a.index, map, a.nodes);
        double gpu = finish();
        const auto &plan = *p.data;
        if (plan.error) throw std::runtime_error(imageError(plan.error));
        if (!plan.size || plan.size > program::Limit || plan.link > plan.size ||
            plan.seg[program::Text].size > plan.link)
            throw std::runtime_error("invalid program size");
        if (device && plan.size > device.maxBufferLength)
            throw std::runtime_error("executable exceeds Metal buffer limit");
        uint words = plan.size / 4;
        uint slots = elfBase ? 0 : (plan.link - plan.seg[program::Text].size) / 4;
        allocations += image.reserve(device, words);
        allocations += sites.reserve(device, std::max(slots, 1u));
        uint lanes = program::Width * plan.input.sections;
        dispatch(@"clearProgram", words, clearProgram, p, image, sites);
        dispatch(@"headerProgram", 1, headerProgram, p, a.index, image);
        if (!elfBase) dispatch(@"exportProgram", plan.tree.count, exportProgram, p, a.index, a.nodes, image);
        dispatch(@"copyProgram", lanes, copyProgram, p, a.index, map, image, sites);
        dispatch(@"relocateProgram", lanes, relocateProgram, p, a.index, map, image, sites);
        if (plan.pages) dispatch(@"chainProgram", plan.pages, chainProgram, p, image, sites);
        gpu += finish();
        if (plan.error || (!elfBase && (!plan.uuid || plan.uuid + 16 > plan.header)))
            throw std::runtime_error("invalid executable header");
        if (!elfBase) imageIdentifier(reinterpret_cast<uchar *>(image.data), plan.size, plan.uuid);
        if (profile) {
            if (elfBase)
                std::fprintf(profile, "ELF64 | %u load segments, %u symbols, entry 0x%lx, %u bytes",
                             plan.segments, program::firstImport(plan), elfBase + plan.entry, plan.size);
            else
                std::fprintf(profile, "executable | %u loads, %u imports, %u stubs, %u fixup pages, "
                             "%u unsigned bytes", plan.libraries, plan.bound, plan.stubs, plan.pages, plan.size);
            if (timing && device) std::fprintf(profile, " | %.3f ms GPU", gpu);
            std::fputc('\n', profile);
        }
        return {reinterpret_cast<const char *>(image.data), plan.size};
    }

    // Amortize dispatch over at least 16 KiB per worker on average and
    // bound parser scratch to eight slots.
    uint cpuSlots(uint count, uint bytes) const {
        return std::max(1u, std::min({count, cpuLimit, bytes / 16384u}));
    }

    // A lane keeps its private parser scratch as it picks up more files
    // or ranges. The caller joins all lanes before reusing that scratch.
    template<class F>
    static void runTasks(uint count, uint lanes, const F &run) {
        lanes = std::min(lanes, count);
        if (lanes <= 1) {
            for (uint i = 0; i < count; ++i) run(i, 0);
            return;
        }
        std::atomic<uint> next{0};
        auto *cursor = &next;
        dispatch_apply(lanes, DISPATCH_APPLY_AUTO, ^(size_t lane) {
            for (;;) {
                uint i = cursor->fetch_add(1, std::memory_order_relaxed);
                if (i >= count) break;
                run(i, uint(lane));
            }
        });
    }

    // Assign small neighbors together. Stop at a large body even if
    // the group has room for more symbols. Start these groups first
    // without sorting every symbol or depending on declaration order.
    struct SymbolRange { uint first, limit; };
    std::vector<SymbolRange> ranges;
    bool hasInitializers = false;

    void planSymbols(uint count) {
        constexpr uint grain = 16;
        const uint budget = irBound(1024, 0);
        ranges.clear();
        hasInitializers = false;
        uint heavy = 0;
        for (uint i = 0; i < count; ++i) {
            const File &file = arena.files.data[i];
            const Unit &u = file.unit;
            if (u.diag.error) continue;
            hasInitializers |= u.objects != 0;
            const Symbol *fs = arena.symbols.data + file.base.symbol;
            for (uint first = 0; first < u.symbols;) {
                uint limit = std::min(first + grain, u.symbols);
                uint cost = 0;
                if (u.irCapacity >= budget) {
                    for (uint j = first; j < limit; ++j) {
                        const Symbol &f = fs[j];
                        if (f.storage != Routine || !f.begin) continue;
                        cost += irLimit(f);
                        if (cost >= budget) {
                            limit = j + 1;
                            break;
                        }
                    }
                }
                ranges.push_back({ticket(i, first), ticket(i, limit)});
                if (cost >= budget) std::swap(ranges[heavy++], ranges.back());
                first = limit;
            }
        }
    }

    template<class F>
    void runSymbols(uint kind, uint lanes, const F &run) const {
        if (kind == InitializerJobs && !hasInitializers) return;
        runTasks(uint(ranges.size()), lanes, [&](uint range, uint slot) {
            auto job = ranges[range];
            uint i = ticketFile(job.first);
            const Unit &u = arena.files.data[i].unit;
            if (u.diag.error || (kind == InitializerJobs && !u.objects)) return;
            WorkGrid grids[JobKinds] = {};
            grids[kind].base = job.first;
            grids[kind].limit = job.limit;
            run(grids, i, slot);
        });
    }

    template<class T> static T *cpuData(Buffer<T> &buffer, uint) { return buffer.data; }
    static Scratch *cpuData(Buffer<Scratch> &buffer, uint lane) { return buffer.data + lane; }

    double compilePass(Offsets total, uint count, const CompilerInput *inputs, Buffer<uchar> &sourceBuffer, bool large, uint lanes,
                       bool verifyReference, bool split) {
        Arena &a = arena;
        Buffer<uint> jobs;
        // Each header group is idle until readHeaders, after its file's
        // tokens are complete. Keep the verifier on the two-scan path.
        HeaderGroup *saved = !device && !verifyReference ? a.headers.data : nullptr;

        // Start the large files first when the distribution is uneven.
        // Only the work queue changes. Output and errors stay in input order.
        uint order[MaxBatchFiles];
        if (lanes > 1) {
            uint largest = 0;
            for (uint i = 0; i < count; ++i) {
                order[i] = i;
                largest = std::max(largest, a.files.data[i].unit.size);
            }
            if (count > lanes && uint64_t(largest) * count >= 2 * total.source)
                std::sort(order, order + count, [&](uint i, uint j) {
                    uint x = a.files.data[i].unit.size, y = a.files.data[j].unit.size;
                    return x != y ? x > y : i < j;
                });
        }
        auto runFiles = [&](const auto &run) {
            runTasks(count, lanes, [&](uint i, uint slot) {
                run(lanes > 1 ? order[i] : i, slot);
            });
        };

        // Normal batches need only one submission. A large single input
        // trades an extra wait for much smaller backend buffers.
        if (device) {
            dispatch(@"summarizeChunks", total.chunk, summarizeChunks, a.files, a.owners, sourceBuffer, a.chunks);
            if (total.block)
                dispatch(@"summarizeBlocks", total.block * States, summarizeBlocks, a.chunks, a.blocks);
            dispatchFiles(@"scanChunks", count, OneThread, scanChunks, a.files, a.chunks, a.blocks);
        } else {
            runFiles([&](uint i, uint) {
                File &f = a.files.data[i];
                serialPrefix(&f.unit, sourceBuffer.data + f.textBase, a.chunks.data + f.base.chunk,
                             saved ? saved + f.base.chunk : nullptr);
            });
        }
        double gpu = large ? finish() : 0;
        a.reserveBackend(device, total, !device || large ? count : 0, lanes, inputs, count);
        if (total.block)
            dispatch(@"scanBlocks", total.block, scanBlocks, a.chunks, a.blocks);
        // The GPU and serial reference dispatch each step across the batch.
        // CPU workers normally take one whole file. With a dominant file
        // they take ranges instead, joining between dependent passes.
        auto compile = [&](uint file, uint lane) {
            auto perChunk = [&](NSString *name, auto fn, auto &...buffers) {
                if (lanes == 1) return dispatch(name, total.chunk, fn, buffers...);
                if (split) return runTasks((total.chunk + 31) / 32, lanes, [&](uint job, uint) {
                    uint start = job * 32, end = std::min(start + 32, total.chunk);
                    for (uint i = start; i < end; ++i) fn(buffers.data..., i);
                });
                const File &f = a.files.data[file];
                uint start = f.base.chunk;
                uint end = start + chunksFor(f.unit.size);
                for (uint i = start; i < end; ++i) fn(buffers.data..., i);
            };
            auto perFile = [&](NSString *name, auto fn, auto &...buffers) {
                if (lanes == 1) return dispatchFiles(name, count, OneGroup, fn, buffers...);
                if (split) return runFiles([&](uint i, uint slot) {
                    fn(cpuData(buffers, slot)..., i);
                });
                fn(cpuData(buffers, lane)..., file);
            };
            auto perJob = [&](NSString *name, uint kind, auto fn, auto &...buffers) {
                if (lanes == 1) return dispatchJobs(name, kind, fn, buffers...);
                if (split) {
                    runSymbols(kind, lanes, [&](WorkGrid *grids, uint i, uint slot) {
                        fn(cpuData(buffers, slot)..., grids, i);
                    });
                    return;
                }
                fn(cpuData(buffers, lane)..., a.grids.data, file);
            };

            auto lex = [&](File *files, uint *owners, uchar *s, Chunk *c, Token *t, uint i) {
                auto *kinds = saved ? reinterpret_cast<const uchar *>(saved + i) : nullptr;
                lexChunk(files[owners[i]], s, c, t, i, kinds);
            };
            perChunk(@"lexChunks", lex, a.files, a.owners, sourceBuffer, a.chunks, a.tokens);
            perFile(@"layoutTypes", layoutTypes, a.files, sourceBuffer, a.tokens, a.records, a.chunks);
            perChunk(@"resolveAliases", resolveAliases, a.files, a.owners, sourceBuffer, a.chunks,
                     a.tokens, a.records);
            perChunk(@"readHeaders", readHeaders, a.files, a.owners, sourceBuffer, a.chunks,
                     a.tokens, a.headers, a.table, a.records, a.code);
            perFile(@"indexFunctions", indexFunctions, a.files, sourceBuffer, a.chunks, a.tokens,
                    a.symbols, a.table, a.headers, a.records, a.scratch, a.initials, a.ir, a.code);
            if (split) planSymbols(count);
            if (lanes == 1) schedule(total, count, jobs);
            perJob(@"parseBodies", FunctionJobs, parseBodies, a.files, jobs, sourceBuffer, a.tokens,
                   a.symbols, a.table, a.scratch, a.ir, a.bodies, a.initials, a.records, a.code, a.trace);
            if (code.optimize >= 2)
                perJob(@"simplifyBodies", FunctionJobs, simplifyBodies, a.files, jobs, a.symbols,
                       a.ir, a.bodies, a.code);
            perJob(@"initializeObjects", InitializerJobs, initializeObjects, a.files, jobs, sourceBuffer, a.tokens,
                   a.symbols, a.table, a.scratch, a.bodies, a.initials, a.records);
            perFile(@"markDefinitions", markDefinitions, a.files, a.symbols, a.bodies,
                    a.initials, a.code, a.object, a.ir, a.trace);
            perJob(@"lowerBodies", FunctionJobs, lowerBodies, a.files, jobs, a.symbols, a.bodies,
                   a.ir, a.code, a.relocs, a.records);
            if (code.debug)
                perJob(@"mapDebugLines", FunctionJobs, mapDebugLines, a.files, jobs, a.symbols, a.bodies,
                       a.ir, a.tokens, a.trace, a.documents, a.positions);
            perFile(@"layoutObject", layoutObject, a.files, a.symbols, a.bodies, a.tokens,
                    a.relocs, a.object, a.initials, a.names, sourceBuffer, a.ir);
            perJob(@"packObject", SymbolJobs, packObject, a.files, jobs, sourceBuffer, a.tokens,
                   a.symbols, a.bodies, a.code, a.relocs, a.object, a.initials, a.trace);
        };
        if (lanes == 1) compile(0, 0);
        else {
            // CPU work ranges use file indices directly. Set up their shared
            // grid once, before any worker starts reading it.
            schedule(total, count, jobs);
            if (split) compile(0, 0);
            else runFiles(compile);
        }
        return gpu + finish();
    }

    uint emittedCodeBytes(uint slot) const {
        const File &file = arena.files.data[slot];
        uint bytes = file.unit.textSize;
        for (uint j = 0; j < file.unit.customCount && j < MaxCustomSections; ++j)
            if (codeSection(file.sections[j])) bytes += file.sections[j].size;
        return bytes;
    }

    std::vector<Product> compile(const CompilerInput *sources, uint count, const DebugInputs &debug, size_t first,
                                 bool verifyReference = false) {
        PhaseTimer timer(timing);
        Arena &a = arena;
        if (!count || count > MaxBatchFiles) throw std::runtime_error("invalid batch size");
        ++counts.compilations;
        // Use one binding for the entire batch. Plain files fit in the
        // reserved tail of the shared buffer. A batch spanning multiple
        // preprocessing groups can fall back to the compact source buffer.
        size_t sharedBytes = 0, copyBytes = 0;
        if (device) {
            for (uint i = 0; i < count; ++i) {
                if (sources[i].offset == None) copyBytes += sources[i].size() + 1;
                else sharedBytes += sources[i].size();
            }
        }
        if (copyBytes > ppArena.plainBytes) sharedBytes = 0;
        auto *expanded = sharedBytes ? &ppArena.output : nullptr;
        uint cursor = expanded ? uint(expanded->capacity - ppArena.plainBytes) : 0;
        // A list of short names can introduce a symbol every two bytes.
        // Reserve smaller slices for typical inputs. Every insertion
        // checks its own slice, so even a miss cannot touch another file.
        // Start with one type page per 4 KiB. A dense file can request
        // the full table independently of symbol growth. The CPU verifier
        // always uses full capacities, regardless of the input history.
        if (a.capacity.size() < count) a.capacity.resize(count);
        uint conservative = 0;
        for (uint i = 0; i < count; ++i) {
            uint n = uint(sources[i].size());
            uint bound = symbolLimit(n);
            conservative += bound;
            auto &plan = a.capacity[i];
            uint symbols = std::max(32 + n / 16, plan.size == n ? plan.symbols : 0u);
            uint pages = std::max(1 + n / 4096, plan.size == n ? plan.pages : 0u);
            plan = {n, verifyReference ? bound : std::min(symbols, bound),
                    verifyReference ? uint(MaxTypePages) : std::min(pages, uint(MaxTypePages))};
        }
        if (device) {
            // Include lists are copied before preprocess returns. Expanded
            // text, source maps and the header cache remain separate.
            a.object.takeMetal(ppArena.states);
            a.tokens.takeMetal(ppArena.streams);
        }
        a.symbolPeak = std::max(a.symbolPeak, size_t(conservative));
        a.tablePeak = std::max(a.tablePeak, size_t(2 * conservative + count));
        a.allocations = 0;
        bool large = count == 1 && sources[0].size() > BatchBytes;
        auto &sourceBuffer = expanded ? *expanded : a.src;
        Offsets total = {};
        double gpu = 0;
        uint retries = 0, symbolRetries = 0, typeRetries = 0;
        uint jobs[JobKinds] = {}, scheduled = 0, cpuLanes = 1;
        for (;;) {
            total = a.prepare(device, sources, count, code, debug, first, expanded, cursor);
            bool split = false;
            if (!device && !verifyReference) {
                // Extra barriers only pay for themselves on large files.
                // Avoid nested dispatch. Choose one schedule for the batch.
                uint threshold = count == 1 ? 64 * 1024 : 128 * 1024;
                split = cpuLimit > 1 && std::any_of(a.files.data, a.files.data + count, [&](const File &f) {
                    return f.unit.size >= threshold && f.unit.size * 3 >= total.source;
                });
                cpuLanes = cpuSlots(split ? cpuLimit : count, total.source);
            }
            gpu += compilePass(total, count, sources, sourceBuffer, large, cpuLanes, verifyReference, split);
            if (profile && device && compactJobs(total)) {
                // Include work already done on unaffected files when a
                // dense declaration list triggers another submission.
                scheduled += total.scheduler;
                for (uint k = 0; k < JobKinds; ++k) {
                    const WorkGrid &g = a.grids.data[k];
                    jobs[k] += g.count;
                    scheduled += g.groups * g.width * (k == FunctionJobs ? 2 + uint(code.debug) + uint(code.optimize >= 2) : 1);
                }
            }
            bool growSymbols = false, growTypes = false;
            for (uint i = 0; i < count; ++i) {
                const File &file = a.files.data[i];
                const Unit &u = file.unit;
                auto &plan = a.capacity[i];
                uint bound = symbolLimit(u.size);
                if (u.diag.error == TooManySymbols && plan.symbols < bound) {
                    plan.symbols = bound;
                    growSymbols = true;
                }
                if (u.diag.error && plan.pages < MaxTypePages && a.records.data[file.base.types].overflow) {
                    plan.pages = MaxTypePages;
                    growTypes = true;
                }
            }
            if (!growSymbols && !growTypes) break;
            symbolRetries += growSymbols;
            typeRetries += growTypes;
            // Retry before exposing diagnostics or views of the output.
            // The token and declaration passes modify their inputs in
            // place. Regenerate them from the unchanged source bytes.
            ++counts.retries;
            // Either table may fill first. Each reaches its maximum
            // on its first retry, and the second kind can then fill.
            if (++retries > 2) throw std::runtime_error("inconsistent compiler capacity");
        }
        allocations += a.allocations;
        if (checkPrefixes) verifyPrefixes(sources, sourceBuffer, count);

        std::vector<Product> results(count);
        uint tokens = 0, definitions = 0, calls = 0, objectBytes = 0, codeBytes = 0;
        uint droppedFunctions = 0, droppedObjects = 0, inlinedCalls = 0, tailCalls = 0;
        uint folds = 0, deadStores = 0;
        for (uint i = 0; i < count; ++i) {
            const File &file = a.files.data[i];
            Unit u = file.unit;
            a.capacity[i].symbols = u.symbols;
            results[i].unit = u;
            if (u.diag.error) continue;
            if (!u.objectSize || u.objectSize > objectCapacity(u)
                || u.objectSize > 4 * objectWords(uint(sources[i].size()), u.tokens, u.gnu, u.debugBudget))
                throw std::runtime_error("invalid object size from compiler");
            auto *begin = reinterpret_cast<const char *>(a.object.data + file.base.object);
            results[i].bytes = std::string_view(begin, u.objectSize);
            tokens += u.tokens;
            definitions += u.definitions;
            droppedFunctions += u.droppedFunctions;
            droppedObjects += u.droppedObjects;
            inlinedCalls += u.inlinedCalls;
            tailCalls += u.tailCalls;
            folds += u.folds;
            deadStores += u.deadStores;
            calls += u.calls;
            objectBytes += u.objectSize;
            if (profile) codeBytes += emittedCodeBytes(i);
        }
        if (profile) {
            std::fprintf(profile, "%s | %u file%s, %u bytes, %u tokens, %u function%s, %u call%s, "
                         "%u object bytes",
                         device ? device.name.UTF8String : "CPU", count, count == 1 ? "" : "s", total.source - count,
                         tokens, definitions, definitions == 1 ? "" : "s", calls, calls == 1 ? "" : "s",
                         objectBytes);
            if (timing) timer.report(profile, "wall");
            std::fprintf(profile, " | %u buffer allocations, %zu buffer bytes", a.allocations, a.bytes);
            if (sharedBytes) std::fprintf(profile, " | %zu shared source bytes", sharedBytes);
            if (cpuLanes > 1) std::fprintf(profile, " | %u CPU worker slots", cpuLanes);
            if (a.reused) std::fprintf(profile, " | %zu shared scratch bytes", a.reused);
            if (device) {
                size_t shared = std::min(ppArena.states.peakBytes, a.object.peakBytes);
                if (shared) std::fprintf(profile, " | %zu shared state bytes", shared);
                size_t stream = std::min(ppArena.streams.peakBytes, a.tokens.peakBytes);
                if (stream) std::fprintf(profile, " | %zu shared token bytes", stream);
            }
            size_t saved = (a.symbolPeak - a.symbols.capacity) * (sizeof(Symbol) + sizeof(Body))
                         + (a.tablePeak - a.table.capacity) * sizeof(uint);
            std::fprintf(profile, " | %u symbol slots of %u, %zu symbol bytes avoided, symbol retries %u",
                         total.symbol, conservative, saved, symbolRetries);
            std::fprintf(profile, " | %u type pages of %u, type retries %u",
                         total.types - count, count * MaxTypePages, typeRetries);
            if (total.block) std::fprintf(profile, " | %u lexical blocks", total.block);
            if (device && compactJobs(total)) {
                uint workers = total.chunk * WorkersPerChunk;
                uint prior = 2 * std::min(workers, uint(MaxParsers)) + (2 + uint(code.debug) + uint(code.optimize >= 2)) * workers;
                std::fprintf(profile, " | %u parse jobs, %u initializer jobs, %u symbol jobs"
                             " | %u scheduled threads, %u direct threads",
                             jobs[FunctionJobs], jobs[InitializerJobs], jobs[SymbolJobs], scheduled, prior * (1 + retries));
            } else if (device) {
                std::fprintf(profile, " | direct symbol dispatch, %u threads",
                             (4 + uint(code.debug) + uint(code.optimize >= 2)) * total.chunk * WorkersPerChunk * (1 + retries));
            }
            std::fprintf(profile, " | %u code bytes, inlined %u call%s", codeBytes,
                         inlinedCalls, inlinedCalls == 1 ? "" : "s");
            std::fprintf(profile, ", %u tail call%s", tailCalls, tailCalls == 1 ? "" : "s");
            if (code.optimize >= 2)
                std::fprintf(profile, " | %u constant folds, %u dead stores", folds, deadStores);
            std::fprintf(profile, " | removed %u private function%s, %u private object%s",
                         droppedFunctions, droppedFunctions == 1 ? "" : "s",
                         droppedObjects, droppedObjects == 1 ? "" : "s");
            if (timing && device) std::fprintf(profile, " | %.3f ms GPU", gpu);
            std::fputc('\n', profile);
        }
        return results;
    }
};
} // namespace mc
