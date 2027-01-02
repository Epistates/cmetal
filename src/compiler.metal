// The CPU reference compiles the same grid entry points. With --verify it
// submits one file at a time, so every reference offset starts at zero.
#ifdef __METAL_VERSION__
#include <metal_stdlib>
#define ENTRY kernel
#define ARG(n) [[buffer(n)]]
#define GRID [[thread_position_in_grid]]
#else
#define ENTRY inline
#define ARG(n)
#define GRID
#endif
#include "arm64.h"
#include "index.h"
#include "macho.h"
#include "preprocess.h"
using namespace mc;

ENTRY void summarizeNormalization(DEV pp::NormalChunk *chunks ARG(0), DEV uchar *raw ARG(1), uint i GRID) {
    pp::summarizeNormal(chunks[i / pp::NormStates], raw, i % pp::NormStates);
}

ENTRY void normalizeSources(DEV pp::Source *files ARG(0), DEV uchar *raw ARG(1),
                            DEV uchar *s ARG(2), DEV uint *locations ARG(3),
                            DEV pp::NormalChunk *chunks ARG(4), uint i GRID) {
    DEV pp::Source &file = files[i];
    if (file.length != None) return;
    if (file.chunkCount) pp::prefixNormal(file, chunks, s, locations);
    else pp::normalize(file, raw, s, locations);
}

ENTRY void emitNormalization(DEV pp::NormalChunk *chunks ARG(0), DEV uchar *raw ARG(1),
                            DEV uchar *s ARG(2), DEV uint *locations ARG(3), uint i GRID) {
    pp::emitNormal(chunks[i], raw, s, locations);
}

ENTRY void indexSourceLines(DEV pp::NormalChunk *chunks ARG(0), DEV pp::Source *files ARG(1),
                            DEV uchar *s ARG(2), DEV uint *words ARG(3), uint i GRID) {
    DEV const pp::NormalChunk &b = chunks[i / pp::NormSize];
    uint at = b.begin + i % pp::NormSize;
    DEV const pp::Source &file = files[b.file];
    if (at >= b.base + file.length || (at != b.base && s[at - 1] != '\n')) return;
    pp::indexLine(s, at, b.base + file.length, b.version, words);
}

ENTRY void copyPrefixes(DEV pp::State *states ARG(0), DEV pp::Job *jobs ARG(1),
                        DEV uint *active ARG(2), DEV uchar *out ARG(3), DEV uint *origins ARG(4), uint i GRID) {
    pp::copyPrefix(states, jobs, out, origins, active[i / pp::CopyWidth], i % pp::CopyWidth);
}

ENTRY void preprocessSources(DEV pp::Source *files ARG(0), DEV uchar *s ARG(1),
                             DEV uint *locations ARG(2), DEV uint *active ARG(3),
                             DEV pp::State *states ARG(4), DEV pp::Job *jobs ARG(5),
                             DEV uchar *out ARG(6), DEV uint *origins ARG(7),
                             DEV pp::HeaderCache *headers ARG(8), DEV uchar *raw ARG(9),
                             DEV pp::Lexeme *streams ARG(10), DEV uint *words ARG(11),
                             DEV uint *copies ARG(12), uint index GRID) {
    uint i = active[index];
    DEV pp::Lexeme *stream = streams + jobs[i].streamBase;
    pp::Processor p = {files, s, locations, states + i, jobs + i, out, origins, headers, raw, words,
                       copies, stream, stream + jobs[i].streamCapacity, 0, 0, 0};
    // A shared prefix already charged the recipient's step budget.
    // Report only work done by this invocation, including any retries.
    uint before = jobs[i].status == pp::Start ? 0 : states[i].steps;
    p.run();
    p.work.steps = states[i].steps - before - p.work.guardedSteps;
    jobs[i].work = p.work;
    jobs[i].queued = p.queued;
}

ENTRY void copySourceLines(DEV pp::Job *jobs ARG(0), DEV uint *active ARG(1), DEV uint *copies ARG(2),
                           DEV uint *words ARG(3), DEV uchar *s ARG(4), DEV uint *locations ARG(5),
                           DEV uchar *out ARG(6), DEV uint *origins ARG(7), uint i GRID) {
    DEV const pp::Job &job = jobs[active[i / pp::LineWorkers]];
    for (uint j = i % pp::LineWorkers; j < job.queued; j += pp::LineWorkers)
        pp::copyLine(copies[job.base / pp::MinCopy + j], words, s, locations, out, origins);
}

// A flat grid avoids padding all files to the size of the longest one.
// The owner table contains one file index for each 128-byte chunk.
ENTRY void summarizeChunks(DEV File *files ARG(0), DEV uint *owners ARG(1),
                           DEV uchar *s ARG(2), DEV Chunk *c ARG(3), uint i GRID) {
    DEV File &f = files[owners[i]];
    summarize(&f.unit, s + f.textBase, c + f.base.chunk, i - f.base.chunk);
}

ENTRY void summarizeBlocks(DEV Chunk *c ARG(0), DEV LexBlock *blocks ARG(1), uint i GRID) {
    summarizeBlock(c, blocks[i / States], i % States);
}

ENTRY void scanChunks(DEV File *files ARG(0), DEV Chunk *c ARG(1), DEV LexBlock *blocks ARG(2), uint i GRID) {
    DEV File &f = files[i];
    prefix(&f.unit, c + f.base.chunk, blocks + f.base.block, f.blockCount);
}

ENTRY void scanBlocks(DEV Chunk *c ARG(0), DEV LexBlock *blocks ARG(1), uint i GRID) {
    DEV LexBlock &b = blocks[i];
    scanRange(c + b.firstChunk, b.chunkCount, b.start);
}

inline void lexChunk(DEV File &f, DEV uchar *s, DEV Chunk *c, DEV Token *t, uint i,
                     DEV const uchar *kinds) {
    Offsets b = f.base;
    tokenize(&f.unit, s + f.textBase, c + b.chunk, t + b.source, i - b.chunk, kinds);
}

ENTRY void lexChunks(DEV File *files ARG(0), DEV uint *owners ARG(1),
                     DEV uchar *s ARG(2), DEV Chunk *c ARG(3), DEV Token *t ARG(4), uint i GRID) {
    lexChunk(files[owners[i]], s, c, t, i, nullptr);
}

// A whole threadgroup cooperates on one file. The CPU tests call the
// shared entry points with just the file index.
#ifdef __METAL_VERSION__
#define FILE_GRID uint i [[threadgroup_position_in_grid]], uint lane [[thread_position_in_threadgroup]], \
                  uint width [[threads_per_threadgroup]]
#else
#define FILE_GRID uint i
#endif

ENTRY void layoutTypes(DEV File *files ARG(0), DEV uchar *s ARG(1), DEV Token *t ARG(2),
                       DEV Records *records ARG(3), DEV Chunk *c ARG(4), FILE_GRID) {
    DEV File &f = files[i];
    DEV Chunk *chunks = c + f.base.chunk;
    bool plain = false;
#ifdef __METAL_VERSION__
    // For ordinary tokens the two declaration walks only inspect flags.
    // Check those in parallel, but always reset the per-file type tables.
    if (!f.unit.diag.error) {
        uint flags = 0;
        for (uint b = lane; b < chunksFor(f.unit.size); b += width) flags |= chunks[b].flags;
        plain = metal::simd_all(!(flags & (HasTypes | HasStorage | HasWide | HasPack | HasTypeQueries | HasBrackets)));
    }
    if (lane) return;
#endif
    DEV Records *types = records + f.base.types;
    types->pages = f.typePages;
    types->overflow = 0;
    layoutRecords(&f.unit, types, s + f.textBase, t + f.base.source, chunks, plain);
}

// Resolve integer specifiers and link candidate typedefs and enumerators. Function
// workers still decide which spellings are hidden by parameters or locals.
ENTRY void resolveAliases(DEV File *files ARG(0), DEV uint *owners ARG(1),
                          DEV uchar *s ARG(2), DEV Chunk *c ARG(3), DEV Token *t ARG(4),
                          DEV Records *records ARG(5), uint i GRID) {
    uint owner = owners[i];
    DEV File &f = files[owner];
    if (!f.unit.diag.error)
        bindAliases(records + f.base.types, s + f.textBase, t + f.base.source, c[i]);
}

ENTRY void readHeaders(DEV File *files ARG(0), DEV uint *owners ARG(1),
                       DEV uchar *s ARG(2), DEV Chunk *c ARG(3), DEV Token *t ARG(4),
                       DEV HeaderGroup *d ARG(5), DEV uint *h ARG(6), DEV Records *records ARG(7),
                       DEV uint *code ARG(8), uint i GRID) {
    DEV File &f = files[owners[i]];
    Offsets b = f.base;
    discover(&f.unit, s + f.textBase, c + b.chunk, t + b.source,
             d + b.chunk, h + b.table, records + b.types,
             extraHeaders(f, records + b.types, code), i - b.chunk);
}

// The CPU driver passes the current worker's private slot. Each file's
// symbols run in order and copy out lasting state before the next symbol.
inline DEV Scratch *parserScratch(DEV Scratch *pool, uint i) {
#ifdef __METAL_VERSION__
    return pool + i % MaxParsers;
#else
    (void)i;
    return pool;
#endif
}

ENTRY void indexFunctions(DEV File *files ARG(0), DEV uchar *s ARG(1), DEV Chunk *c ARG(2),
                          DEV Token *t ARG(3), DEV Symbol *fn ARG(4), DEV uint *h ARG(5),
                          DEV HeaderGroup *d ARG(6), DEV Records *records ARG(7), DEV Scratch *a ARG(8),
                          DEV Initial *initials ARG(9), DEV Op *ir ARG(10), DEV uint *code ARG(11), FILE_GRID) {
    DEV File &f = files[i];
    Offsets b = f.base;
    bool indexed = false;
#ifdef __METAL_VERSION__
    if (f.unit.diag.error) return;
    if (chunksFor(f.unit.size) >= 128 && !f.unit.debugBudget)
        indexed = indexRoutines(&f.unit, s + f.textBase, t + b.source, c + b.chunk, d + b.chunk,
                                extraHeaders(f, records + b.types, code), fn + b.symbol, h + b.table,
                                ir + b.ir, lane, width);
    if (lane) return;
#endif
    if (!indexed) {
        declarations(&f.unit, s + f.textBase, c + b.chunk, t + b.source,
                     fn + b.symbol, h + b.table, d + b.chunk, records + b.types,
                     parserScratch(a, i), initials + b.source, f.sections, ir + b.ir,
                     extraHeaders(f, records + b.types, code));
    }
    uint n = f.unit.size;
    if (!f.unit.diag.error && (f.unit.irCapacity > irBound(f.unit.tokens, functionLimit(n))
            || f.unit.codeCapacity > codeBound(f.unit.tokens, functionLimit(n))
            || f.unit.tokens > n || f.unit.symbols > f.unit.symbolCapacity))
        f.unit.diag = Diagnostic{Capacity, 0};
}

// A ticket identifies one symbol in one translation unit. All state is
// indexed by this pair, so allocation order cannot affect the output.
namespace mc {
enum : uint { FunctionJobs, InitializerJobs, SymbolJobs, JobKinds };
static_assert(MaxSymbols <= 65536 && MaxBatchFiles <= 65536, "ticket fields must fit in 16 bits");
inline uint ticket(uint file, uint symbol) { return (file << 16) | symbol; }
inline uint ticketFile(uint entry) { return entry >> 16; }
inline uint ticketSymbol(uint entry) { return entry & 65535; }

#ifdef __METAL_VERSION__
using Counter = metal::atomic_uint;
#else
using Counter = uint;
#endif
struct WorkGrid {
    // The first three words are MTLDispatchThreadgroupsIndirectArguments.
    Counter groups;
    uint y, z;
    Counter count;
    uint base, width, limit;
};

struct WorkRange {
    uint at, end, step;
    bool direct;

    uint entry(DEV const uint *jobs) const { return direct ? at : jobs[at]; }
};
inline WorkRange workRange(DEV WorkGrid &grid, DEV const File *files, DEV const uint *jobs, uint lane) {
#ifndef __METAL_VERSION__
    (void)jobs;
    // Parallel workers can have a private half-open range of tickets.
    // The reference visits each file in order without a GPU job list.
    if (grid.limit) return {grid.base, grid.limit, 1, true};
    const Unit &unit = files[lane].unit;
    return {ticket(lane, 0), ticket(lane, unit.diag.error ? 0 : unit.symbols), 1, true};
#else
    if (!grid.limit) {
        // An uncompressed grid uses the chunk owners.
        uint file = jobs[lane / WorkersPerChunk];
        DEV const File &f = files[file];
        uint first = lane - f.base.chunk * WorkersPerChunk;
        uint count = f.unit.diag.error ? 0 : f.unit.symbols;
        return {ticket(file, 0) + first, ticket(file, count), chunksFor(f.unit.size) * WorkersPerChunk, true};
    }
    uint count = metal::atomic_load_explicit(&grid.count, metal::memory_order_relaxed);
    // A full last threadgroup may cross limit. Its extra lanes must
    // neither acquire a scratch slot nor repeat the first strided job.
    return {grid.base + lane, lane < grid.limit ? grid.base + count : 0, grid.limit, false};
#endif
}

#ifdef __METAL_VERSION__
// Reserve one contiguous interval per active SIMD group. Updating the
// maximum is safe if a later reservation publishes its group count first.
inline void enqueue(DEV WorkGrid &grid, DEV uint *jobs, uint entry, bool selected) {
    uint n = metal::simd_sum(uint(selected));
    if (!n) return;
    uint rank = metal::simd_prefix_exclusive_sum(uint(selected));
    uint base = 0;
    if (metal::simd_is_first()) {
        base = metal::atomic_fetch_add_explicit(&grid.count, n, metal::memory_order_relaxed);
        uint threads = metal::min(base + n, grid.limit);
        uint groups = (threads + grid.width - 1) / grid.width;
        metal::atomic_fetch_max_explicit(&grid.groups, groups, metal::memory_order_relaxed);
    }
    base = metal::simd_broadcast_first(base);
    if (selected) jobs[grid.base + base + rank] = entry;
}
#endif
} // namespace mc

#ifdef __METAL_VERSION__
// Independent per-file ranges feed batch-wide lists. Assignment to
// parser slots can cross file boundaries, even within a SIMD group.
ENTRY void scheduleSymbols(DEV File *files ARG(0), DEV uint *owners ARG(1),
                           DEV Symbol *fn ARG(2), DEV Body *bodies ARG(3),
                           DEV uint *jobs ARG(4), DEV WorkGrid *grids ARG(5), uint i GRID) {
    uint file = owners[i];
    DEV File &f = files[file];
    if (f.unit.diag.error) return;
    uint stride = schedulerLanes(f.unit.size);
    for (uint id = i - f.base.scheduler; id < f.unit.symbols; id += stride) {
        uint index = f.base.symbol + id;
        DEV const Symbol &symbol = fn[index];
        uint entry = ticket(file, id);
        // Symbol zero also owns the unevaluated file prototypes. It
        // can be an object that needs an initializer in the next pass.
        bool parse = symbol.begin || (!id && f.unit.prototypes);
        if (!parse) bodies[index] = Body{};
        enqueue(grids[FunctionJobs], jobs, entry, parse);
        enqueue(grids[InitializerJobs], jobs, entry, f.unit.objects && symbol.init);
        enqueue(grids[SymbolJobs], jobs, entry, true);
    }
}
#endif

// Both paths construct the same live reference list before the
// per-file reachability walk. The optional passes run first at -O2 and above.
inline void finishParse(DEV const File &f, DEV const Symbol &sym, DEV Op *ir,
                        DEV Body &parsed, DEV uint *code, bool simplify) {
    if (!sym.begin || sym.inlineOnly || parsed.diag.error) return;
    Body body = parsed;
    DEV uint *work = code + sym.codeBase;
    DEV Op *ops = ir + sym.irBase;
    if (f.optimize >= 3 && !f.unit.debugBudget && !(sym.attrs.flags & AssemblyBody))
        layoutLoops(ops, body.ops, work);
    if (simplify) simplifyBody(ops, body, sym, work);
    else pruneUnreachable(ops, body, work);
    if (f.optimize && f.inlineLeaves && (sym.local || f.unit.wholeProgram) && !body.references)
        body.leaf = prepareLeaf(sym, body, ops, f.optimize >= 3 && !f.unit.debugBudget);
    parsed = body;
}

ENTRY void parseBodies(DEV File *files ARG(0), DEV uint *jobs ARG(1),
                       DEV uchar *s ARG(2), DEV Token *t ARG(3), DEV Symbol *fn ARG(4),
                       DEV uint *h ARG(5), DEV Scratch *a ARG(6), DEV Op *ir ARG(7),
                       DEV Body *bodies ARG(8), DEV Initial *initials ARG(9), DEV Records *records ARG(10),
                       DEV uint *code ARG(11), DEV LineRow *trace ARG(12), DEV WorkGrid *grids ARG(13), uint i GRID) {
    for (WorkRange r = workRange(grids[FunctionJobs], files, jobs, i); r.at < r.end; r.at += r.step) {
        uint entry = r.entry(jobs), file = ticketFile(entry), id = ticketSymbol(entry);
        DEV File &f = files[file];
        Offsets b = f.base;
        parseFunction(&f.unit, s + f.textBase, t + b.source, fn + b.symbol, h + b.table,
                      parserScratch(a, i), ir + b.ir, bodies + b.symbol, initials + b.source, records + b.types,
                      f.unit.debugBudget ? trace + b.source : trace, id, f.jumpTables != 0);
        if (f.optimize < 2)
            finishParse(f, fn[b.symbol + id], ir + b.ir, bodies[b.symbol + id], code + b.code, false);
    }
}

ENTRY void simplifyBodies(DEV File *files ARG(0), DEV uint *jobs ARG(1), DEV Symbol *fn ARG(2),
                          DEV Op *ir ARG(3), DEV Body *bodies ARG(4), DEV uint *code ARG(5),
                          DEV WorkGrid *grids ARG(6), uint i GRID) {
    for (WorkRange r = workRange(grids[FunctionJobs], files, jobs, i); r.at < r.end; r.at += r.step) {
        uint entry = r.entry(jobs), file = ticketFile(entry), id = ticketSymbol(entry);
        DEV File &f = files[file];
        if (f.unit.diag.error) continue;
        Offsets b = f.base;
        finishParse(f, fn[b.symbol + id], ir + b.ir, bodies[b.symbol + id], code + b.code, true);
    }
}

ENTRY void initializeObjects(DEV File *files ARG(0), DEV uint *jobs ARG(1),
                             DEV uchar *s ARG(2), DEV Token *t ARG(3), DEV Symbol *fn ARG(4),
                             DEV uint *h ARG(5), DEV Scratch *a ARG(6), DEV Body *bodies ARG(7),
                             DEV Initial *initials ARG(8), DEV Records *records ARG(9),
                             DEV WorkGrid *grids ARG(10), uint i GRID) {
    for (WorkRange r = workRange(grids[InitializerJobs], files, jobs, i); r.at < r.end; r.at += r.step) {
        uint entry = r.entry(jobs), file = ticketFile(entry), id = ticketSymbol(entry);
        DEV File &f = files[file];
        if (!f.unit.objects) continue;
        Offsets b = f.base;
        evaluateInitializer(&f.unit, s + f.textBase, t + b.source, fn + b.symbol, h + b.table,
                            parserScratch(a, i), bodies + b.symbol, initials + b.source, records + b.types, id);
    }
}

ENTRY void markDefinitions(DEV File *files ARG(0), DEV Symbol *fn ARG(1), DEV Body *bodies ARG(2),
                           DEV Initial *initials ARG(3), DEV uint *code ARG(4), DEV uint *out ARG(5),
                           DEV Op *ir ARG(6), DEV LineRow *trace ARG(7), FILE_GRID) {
    DEV File &f = files[i];
    if (f.unit.diag.error) return;
    Offsets b = f.base;
#ifdef __METAL_VERSION__
    // Without pruning there is no graph walk. Each symbol is independent.
    // On error let the ordered pass choose the first diagnostic, including ties.
    if (!f.optimize || (!f.unit.localCount && !f.unit.wholeProgram)) {
        bool ok = true;
        for (uint id = lane; id < f.unit.symbols; id += width) {
            DEV Body &body = bodies[b.symbol + id];
            ok &= !body.diag.error;
            body.used = definedHere(fn[b.symbol + id]);
        }
        if (metal::simd_all(ok)) return;
    }
    metal::simdgroup_barrier(metal::mem_flags::mem_device);
    if (lane) return;
#endif
    reachDefinitions(f.unit, fn + b.symbol, bodies + b.symbol, initials + b.source, code + b.code,
                     out + b.object, ir + b.ir, f.unit.debugBudget ? trace + b.source : nullptr,
                     f.optimize != 0);
}

ENTRY void lowerBodies(DEV File *files ARG(0), DEV uint *jobs ARG(1),
                       DEV Symbol *fn ARG(2), DEV Body *bodies ARG(3),
                       DEV Op *ir ARG(4), DEV uint *w ARG(5), DEV Reloc *r ARG(6),
                       DEV Records *records ARG(7), DEV WorkGrid *grids ARG(8), uint i GRID) {
    for (WorkRange work = workRange(grids[FunctionJobs], files, jobs, i); work.at < work.end; work.at += work.step) {
        uint entry = work.entry(jobs), file = ticketFile(entry);
        DEV File &f = files[file];
        if (f.unit.diag.error) continue;
        Offsets b = f.base;
        lowerFunction(fn + b.symbol, bodies + b.symbol, ir + b.ir, w + b.code, r + b.source,
                      records + b.types, ticketSymbol(entry), f.optimize, f.siblingCalls != 0,
                      f.optimize >= 3 && !f.unit.debugBudget, f.unit.wholeProgram && !f.unit.importCount);
    }
}

// Only requested for -g. PCs and the live set are final now, so the
// per-function workers can compact and size their sequences independently.
ENTRY void mapDebugLines(DEV File *files ARG(0), DEV uint *jobs ARG(1),
                         DEV Symbol *fn ARG(2), DEV Body *bodies ARG(3),
                         DEV Op *ir ARG(4), DEV Token *t ARG(5), DEV LineRow *trace ARG(6),
                         DEV SourceDocument *docs ARG(7), DEV uint *positions ARG(8),
                         DEV WorkGrid *grids ARG(9), uint i GRID) {
    for (WorkRange r = workRange(grids[FunctionJobs], files, jobs, i); r.at < r.end; r.at += r.step) {
        uint entry = r.entry(jobs), id = ticketSymbol(entry);
        DEV File &f = files[ticketFile(entry)];
        if (f.unit.diag.error) continue;
        Offsets b = f.base;
        dwarf::mapFunction(f.sources, docs, positions, t + b.source, fn[b.symbol + id],
                           bodies[b.symbol + id], ir + b.ir, trace + b.source);
    }
}

ENTRY void layoutObject(DEV File *files ARG(0), DEV Symbol *fn ARG(1), DEV Body *bodies ARG(2),
                        DEV Token *t ARG(3), DEV Reloc *r ARG(4), DEV uint *out ARG(5),
                        DEV Initial *initials ARG(6), DEV uchar *names ARG(7),
                        DEV const uchar *s ARG(8), DEV const Op *ir ARG(9), FILE_GRID) {
    DEV File &f = files[i];
    if (f.unit.diag.error) return;
    Offsets b = f.base;
#ifdef __METAL_VERSION__
    if (layoutRoutines(f, fn + b.symbol, bodies + b.symbol, t + b.source, out + b.object,
                       names, lane, width) || lane) return;
#endif
    layout(&f.unit, fn + b.symbol, bodies + b.symbol, t + b.source, r + b.source, out + b.object,
           initials + b.source, f.sections, f.debug, f.sources, names, s + f.textBase, ir + b.ir);
}

#undef FILE_GRID

ENTRY void packObject(DEV File *files ARG(0), DEV uint *jobs ARG(1),
                      DEV uchar *s ARG(2), DEV Token *t ARG(3), DEV Symbol *fn ARG(4),
                      DEV Body *bodies ARG(5), DEV uint *w ARG(6), DEV Reloc *r ARG(7),
                      DEV uint *out ARG(8), DEV Initial *initials ARG(9), DEV LineRow *trace ARG(10),
                      DEV WorkGrid *grids ARG(11), uint i GRID) {
    for (WorkRange work = workRange(grids[SymbolJobs], files, jobs, i); work.at < work.end; work.at += work.step) {
        uint entry = work.entry(jobs);
        DEV File &f = files[ticketFile(entry)];
        if (f.unit.diag.error) continue;
        Offsets b = f.base;
        pack(f.unit, s + f.textBase, t + b.source, fn + b.symbol, bodies + b.symbol,
             w + b.code, r + b.source, out + b.object, initials + b.source, ticketSymbol(entry),
             f.sections, f.debug, f.unit.debugBytes ? trace + b.source : trace);
    }
}

#include "library.h"

// Source-only static archives reuse the native object bytes. The GPU
// constructs the Darwin member headers and the ranlib table of contents.
ENTRY void indexMembers(DEV library::Member *m ARG(0), DEV uchar *data ARG(1),
                        DEV library::Name *names ARG(2), DEV library::Order *order ARG(3), uint i GRID) {
    library::indexMember(m[i], data, names, order, i);
}

ENTRY void layoutLibrary(DEV library::Plan *plan ARG(0), DEV library::Member *m ARG(1), uint i GRID) {
    if (!i) library::layout(plan, m);
}

ENTRY void mergeExports(DEV library::Plan *plan ARG(0), DEV uchar *data ARG(1),
                        DEV library::Name *names ARG(2), DEV library::Order *src ARG(3),
                        DEV library::Order *dst ARG(4), uint i GRID) {
    library::merge(plan, data, names, src, dst, i);
}

ENTRY void packLibrary(DEV library::Plan *plan ARG(0), DEV library::Member *m ARG(1),
                       DEV uchar *data ARG(2), DEV library::Name *names ARG(3),
                       DEV library::Order *order ARG(4), DEV uint *toc ARG(5), uint i GRID) {
    library::pack(plan, m, data, names, order, toc, i);
}

#include "elf.h"

ENTRY void resolveSymbols(DEV library::Plan *sort ARG(0), DEV library::Member *members ARG(1),
                          DEV uchar *data ARG(2), DEV library::Name *names ARG(3),
                          DEV library::Order *order ARG(4), DEV partial::Binding *bindings ARG(5), uint i GRID) {
    partial::resolve(sort, members, data, names, order, bindings, i);
}

ENTRY void layoutLink(DEV partial::Plan *plan ARG(0), DEV library::Plan *sort ARG(1),
                      DEV library::Member *members ARG(2), DEV uchar *data ARG(3),
                      DEV partial::Binding *bindings ARG(4), DEV partial::Object *objects ARG(5),
                      DEV partial::Fragment *fragments ARG(6), DEV uint *out ARG(7), uint i GRID) {
    if (i) return;
    partial::Plan p = *plan;
    if (sort->error) p.error = partial::Invalid;
    else partial::layout(p, members, data, bindings, objects, fragments, out);
    *plan = p;
}

ENTRY void bindSymbols(DEV partial::Plan *plan ARG(0), DEV library::Member *members ARG(1),
                       DEV uchar *data ARG(2), DEV partial::Object *objects ARG(3),
                       DEV partial::Fragment *fragments ARG(4), DEV partial::Binding *bindings ARG(5),
                       DEV library::Name *names ARG(6), DEV library::Order *order ARG(7),
                       DEV library::Order *map ARG(8), DEV uint *out ARG(9), uint i GRID) {
    partial::emitBinding(plan, members, data, objects, fragments, bindings, names, order, map, out, i);
}

ENTRY void copyObjects(DEV partial::Plan *plan ARG(0), DEV library::Member *members ARG(1),
                       DEV uchar *data ARG(2), DEV partial::Object *objects ARG(3),
                       DEV partial::Fragment *fragments ARG(4), DEV uint *out ARG(5), uint i GRID) {
    partial::copy(plan, members, data, objects, fragments, out, i);
}

ENTRY void relocateObjects(DEV partial::Plan *plan ARG(0), DEV library::Member *members ARG(1),
                           DEV uchar *data ARG(2), DEV partial::Object *objects ARG(3),
                           DEV partial::Fragment *fragments ARG(4), DEV library::Order *map ARG(5),
                           DEV uint *out ARG(6), uint i GRID) {
    partial::relocate(plan, members, data, objects, fragments, map, out, i);
}

ENTRY void layoutProgram(DEV program::Plan *plan ARG(0), DEV uint *obj ARG(1),
                         DEV program::Import *map ARG(2), DEV exports::Node *nodes ARG(3),
                         uint i GRID) {
    if (i) return;
    if (plan->elfBase) elf::layout(*plan, obj, map);
    else program::layout(*plan, obj, map, nodes);
}

ENTRY void clearProgram(DEV program::Plan *plan ARG(0), DEV uint *out ARG(1),
                        DEV uchar *sites ARG(2), uint i GRID) {
    out[i] = 0;
    if (!plan->elfBase && i < (plan->link - plan->seg[program::Text].size) / 4) sites[i] = 0;
}

ENTRY void headerProgram(DEV program::Plan *plan ARG(0), DEV uint *obj ARG(1),
                         DEV uint *out ARG(2), uint i GRID) {
    if (i) return;
    if (plan->elfBase) elf::writeHeader(*plan, out);
    else program::writeHeader(*plan, obj, out);
}

ENTRY void exportProgram(DEV program::Plan *plan ARG(0), DEV uint *obj ARG(1),
                         DEV exports::Node *nodes ARG(2), DEV uint *out ARG(3), uint i GRID) {
    exports::write(nodes, reinterpret_cast<DEV const uchar *>(obj) + plan->input.strings,
                   reinterpret_cast<DEV uchar *>(out) + plan->trie, i);
}

ENTRY void copyProgram(DEV program::Plan *plan ARG(0), DEV uint *obj ARG(1),
                       DEV program::Import *map ARG(2), DEV uint *out ARG(3),
                       DEV uchar *sites ARG(4), uint i GRID) {
    if (plan->elfBase) elf::copy(*plan, obj, out, i);
    else program::copy(*plan, obj, map, out, sites, i);
}

ENTRY void relocateProgram(DEV program::Plan *plan ARG(0), DEV uint *obj ARG(1),
                           DEV program::Import *map ARG(2), DEV uint *out ARG(3),
                           DEV uchar *sites ARG(4), uint i GRID) {
    program::relocate(*plan, obj, map, out, sites, i);
}

ENTRY void chainProgram(DEV program::Plan *plan ARG(0), DEV uint *out ARG(1),
                        DEV uchar *sites ARG(2), uint i GRID) {
    program::chain(*plan, out, sites, i);
}

#undef ENTRY
#undef ARG
#undef GRID
