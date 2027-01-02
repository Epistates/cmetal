# Building a GPU-hosted compiler for Apple silicon

Use the [guide index](../README.md#documentation) for build instructions, examples and tests.

| Area | Start here |
| --- | --- |
| Execution model | [Data flow](#data-flow), [preprocessing](#preprocessing), [batches](#batches-and-buffer-lifetime), [work scheduling](#scheduling-symbols-on-the-gpu) |
| Toolchain | [Linking](#relocatable-linking), [Mach-O executables](#executable-linking), [ELF64 guests](#freestanding-elf64-images), [resident builds](#resident-compilation) |
| C semantics | [Declarators](#declarator-lists), [types](#typed-expressions-and-addresses), [records](#struct-layout-and-access), [control flow](#loop-control) |
| Arm64 | [NEON](#short-vectors-and-arm-neon), [assembly](#arm64-assembly), [optimization](#integer-optimization-at--o2), [whole program](#whole-program-optimization-at--o3), [registers](#arm64-instruction-selection-and-registers) |
| Verification | [Debugging](#source-level-debugging), [interoperability](#native-interoperability), [measurement limits](#historical-measurements-and-limitations) |

## Which parts carry over from gpucc?

The model comes from [gpucc's architecture](https://github.com/kklemon/gpucc/blob/master/docs/architecture.md), studied at local revision `15c7fcf`. Its most useful division of work is parallelism across bytes near the input, across functions in the middle, and across object regions at the output. CUDA-specific scans, warp scheduling, SysV x86-64 lowering and ELF layouts all need platform-specific replacements.

[Voetter's thesis](https://futhark-lang.org/student-projects/robin-voetter-msc-thesis.pdf) and [Pareas](https://github.com/Snektron/pareas) explore finer-grained parallel parsing. This implementation uses chunk transitions for the lexer, then keeps one iterative parser per function. This permits straightforward lexical scopes, forward declarations and control-flow patching. Its largest weakness is a file with one very large function. Such a file leaves most GPU workers idle during parsing and lowering.

The compiler algorithms live in headers shared by Metal Shading Language and Objective-C++. The host reference visits each logical worker in order. That makes byte comparison cheap to implement, but both paths can share a bug. The independent execution checks against Clang are essential.

## Data flow

The [command-line entry point](../src/main.mm) handles process operations such as archive preparation, workers and build sessions. [The driver](../src/commands.h) owns the compile, verification and link paths for the CLI and [the C API](../sdk/cmetal.mm). Every [session](../src/session.h) holds a compiler and an independent CPU reference. Execution mode and any strict Metal archive are fixed at creation. The [Swift wrapper](../sdk/CMetal/Compiler.swift) calls the C ABI and copies results into owned Swift data. See [embedding CMetal](sdk.md) for the contracts.

For a buffer request, the driver passes the root text and virtual name to the source store. Include lookups for that name resolve to the buffer, and other headers follow the usual search rules. The final verified object is copied from the arena into the caller's result before that arena is reused. The SDK serializes access within a session. Its static archive and dylib use [private linker symbols](../sdk/library.s) for the Metal library so they can coexist with shaders in a host app. The CLI obtains the same compiler bytes from its executable image.

The compiler keeps each source file with its own sentinel in [shared Metal buffers](https://developer.apple.com/documentation/metal/mtlstoragemode/shared). It encodes [direct compute dispatches](https://developer.apple.com/documentation/metal/mtlcomputecommandencoder/dispatchthreads%28_%3Athreadsperthreadgroup%3A%29) and [indirect threadgroup dispatches](https://developer.apple.com/documentation/metal/mtlcomputecommandencoder/dispatchthreadgroups%28indirectbuffer%3Aindirectbufferoffset%3Athreadsperthreadgroup%3A%29) with buffer barriers between dependent passes. Threadgroup sizes come from each pipeline. Kernels use indices into bounded arrays and a common 32-bit record layout.

| Kernel | Workers | Result |
| --- | --- | --- |
| `summarizeNormalization` | One per chunk and entry state | Output lengths and exit states across spliced lines, quotes and comments |
| `normalizeSources` | One per stored source | Normalize small inputs directly or compute offsets into each large output |
| `emitNormalization` | One per 512 bytes in sources of at least 1 KiB | Write the compacted bytes and physical offsets |
| `indexSourceLines` | One per byte position in those chunks | At each normalized line start, record its span and ordinary tokens for use by all roots |
| `copyPrefixes` | 128 lanes per active root when a prefix is ready | Private copies of a shared opening header's macros, include history, expanded text and source map |
| `preprocessSources` | One per active translation unit | Expanded source and source map, a header request or a diagnostic |
| `copySourceLines` | 512 lanes per active root when indexed sources are present | Fill disjoint text and source map ranges reserved by the ordered worker |
| `summarizeChunks` | One per 128 bytes | Exit state, token count and brace delta for each possible entry state |
| `summarizeBlocks` | One per block and entry state | Composed transitions for 16 KiB blocks in sources ≥256 KiB |
| `scanChunks` | One per file | Exclusive token offsets, entry states and brace depths for chunks or blocks |
| `scanBlocks` | One per block | Expand block prefixes into chunk prefixes for larger inputs |
| `lexChunks` | One per chunk | Tokens, source offsets and minimum relative brace depth |
| `layoutTypes` | One SIMD group per file | Typedefs, enum values, scope boundaries, tags, field offsets, alignments and padded sizes |
| `resolveAliases` | One per chunk | Resolved integer specifiers and candidate typedef and enumerator bindings |
| `readHeaders` | One per chunk | Declaration starts and a bounded number of parsed headers, including signatures or initializer ranges and name hashes |
| `indexFunctions` | One SIMD group per file | Remaining headers and declarators, file and parameter bounds, shared function and object namespace, declaration merging and arena sizes |
| `scheduleSymbols` | One per 512 source bytes, up to 1,024 per file, on larger batches | Function, initializer and symbol lists and indirect dispatch arguments |
| `parseBodies` | One per function job, strided above the parser limit | Local array bounds, prototype checks, per-function operations, branch targets and name bindings for block statics |
| `simplifyBodies` | Function jobs at `-O2` and `-O3` | Optional loop layout, integer value propagation, local store elimination, forward jump cleanup and live reference lists |
| `initializeObjects` | Initializer jobs | Constant values, target symbols and byte offsets for static initializers |
| `markDefinitions` | One SIMD group per file | Live functions and objects reachable by calls, address formation, aliases or static initializers |
| `lowerBodies` | Function jobs | Local optimization, register assignment, AArch64 words and references to functions, literals and data |
| `mapDebugLines` | Function jobs, only with `-g` | Final instruction offsets, original source locations and encoded line program sizes |
| `layoutObject` | One SIMD group per file | Offsets for code, data, relocations, symbols and strings, plus Mach-O load commands |
| `packObject` | Symbol jobs | Disjoint writes into the final object image |
| `indexMembers` | One per generated archive member | Darwin member headers, export names and initial ordering |
| `layoutLibrary` | One per archive | Member string bases and table of contents size |
| `mergeExports` | One per export in each merge round | Stable name order and duplicate detection |
| `packLibrary` | One per export, at least one | Archive magic, table header, ranlib pairs and strings |
| `resolveSymbols` | One per external name occurrence | Select a definition or import per spelling and detect conflicting strong definitions |
| `layoutLink` | One per partial link | Section groups, fragment positions, symbol ranges and load commands |
| `bindSymbols` | One per name occurrence | External index map and resolved symbol table |
| `copyObjects` | 64 lanes per object | Aligned section contributions, strings and local symbols |
| `relocateObjects` | 64 lanes per object | Rebased relocation lists and DWARF references |
| `layoutProgram` | One per executable | Segment layout, entry point, import order, stub indices, trie edges and link-edit offsets |
| `clearProgram` | One per output word | Zero reserved fields and reset the pointer position map |
| `headerProgram` | One per executable | Mach-O load commands and chained fixup metadata or ELF file and program headers |
| `exportProgram` | One per export trie node | Terminal data, compressed labels and child offsets |
| `copyProgram` | 128 lanes per input section | Section contents, global offset table, stubs, symbol and string tables |
| `relocateProgram` | 128 lanes per input section | Branch, page, page-offset, pointer, thread-template and ELF debug fixups |
| `chainProgram` | One per file-backed data page | First fixup offsets and next pointers within each dyld page |

### Preprocessing

The reference [gpucc preprocessor](https://github.com/kklemon/gpucc/blob/master/src/gpu_preprocess.cuh) shares a file store across translation units. Here the host discovers headers on demand. This preserves the effect of conditional compilation on file access. For example, an absent header inside `#if 0` never causes a filesystem lookup. Plain inputs without `#`, line splices, predefined macro spellings or command-line macros bypass preprocessing unless the user asks for `-E`.

1. [SourceStore](../src/sources.h) assigns each source a stable range of offsets and packs the command-line macro directives into a synthetic file. A translation unit processes that file first.
2. [The normalizer](../src/normalize.h) joins escaped lines before stripping comments. Every retained byte points back to its physical position, including bytes after a CRLF splice. The normalized files occupy disjoint slices at the original base offsets. On Metal, workers also [index normalized lines](#parallel-line-splicing-and-comment-removal) before processing any directives.
3. Each translation unit walks logical lines in order with private macro, conditional and include stacks. On an active include without a resolved target the worker records the header spelling, parent file and diagnostic site, advances past the directive and returns. Other workers continue. The host waits for this dispatch, resolves paths and deduplicates canonical file names. The next submission pushes the resolved file onto the suspended worker's stack. This avoids expanding an include twice.
4. Expansion uses an explicit stack for [argument prescan](https://gcc.gnu.org/onlinedocs/cpp/Argument-Prescan.html). Each token has a spelling, a diagnostic site and a set of disabled macro IDs to stop self-expansion. Replacement tokens point to the invocation. Argument tokens retain their own locations. The [conditional expression](https://gcc.gnu.org/onlinedocs/cpp/If.html) evaluator reuses the parser's precedence table. Arithmetic errors travel with intermediate values so short-circuited operands can be discarded. In `#if`, signed and unsigned types act like 64-bit `intmax_t` and `uintmax_t` respectively, including during literal selection. For example, `0xffffffff == -1` is false in a directive and true in a function.
5. Workers write text and one original offset per byte. On Metal the final group can pass those slices directly to the lexer. The driver saves earlier groups before their storage is reused. It maps downstream diagnostics back to the physical source through the saved or shared offsets.

In a [computed include](https://gcc.gnu.org/onlinedocs/cpp/Computed-Includes.html) the same directive can expand to different paths in different roots or on a second visit within one root. A shared hash table handles both literal and computed spellings. Quoted names use the including directory and its system-header status as context. Angle names use the batch's common search path. The table has 2,048 slots and checks the complete spelling and context on collisions. The host adds entries only between completed dispatches. Once 1,024 entries or 64 KiB of spelling bytes are full, new names follow the ordinary host resolution path. This replaces a four-byte target for every byte in the source store, which could previously take up to 128 MiB. The single-file CPU pass in `--verify` bypasses the table. A new source batch starts empty.

Macro definitions record two 64-bit masks for their parameters. Ordinary occurrences need expanded tokens. [Stringification](https://gcc.gnu.org/onlinedocs/cpp/Stringizing.html) and [token pasting](https://gcc.gnu.org/onlinedocs/cpp/Concatenation.html) use the original tokens. When one parameter needs both forms, the worker saves the originals at the high end of the replacement buffer while the replacement grows upward from zero. Nested calls restore the prior boundary when they finish. In a [variadic macro](https://gcc.gnu.org/onlinedocs/cpp/Variadic-Macros.html), the last parameter covers the rest of the argument list including its commas. Both masks apply to that entire span.

The [preprocessor](../src/preprocess.h) tracks leading whitespace separately from each token's source location. This lets `#` collapse gaps and escape quotes and backslashes even after nested substitutions. For `##`, an empty argument contributes a temporary placemarker. A nonempty pair must scan as one preprocessing token. Rescanning can then expand a newly formed macro name. A tagged offset selects a 64 KiB spelling buffer private to the translation unit and reused for each logical line. Pasted tokens and generated strings retain the invocation site for diagnostics. These rules follow [C11 §§6.10.3.1–6.10.3.4](https://www.open-std.org/jtc1/sc22/wg14/www/docs/n1570.pdf).

[C23](https://www.open-std.org/jtc1/sc22/wg14/www/docs/n3220.pdf) adds a resource request to the same host loop. The worker expands the resource name and parameters, records spans for the prefix, suffix and empty case, then suspends until the host resolves the file. The worker reads bytes from the raw store so a file used both as a header and a resource preserves comments, line splices and zero bytes in the latter role. It reserves space for the result before emission. This keeps resource size independent of the token limit for a macro invocation. Each generated number maps back to the directive. Successful probes record a dependency even if no bytes are read.

Each dispatch handles up to 64 roots. Between rounds the host compacts the indices of roots waiting for a header or a larger buffer. Macros, source offsets, dependency order and per-root buffers stay with their original indices. The driver limits concurrent output slices to 16 MiB of text and 64 MiB of offsets, in addition to per-root scratch. When an output slice fills, the worker saves the next expanded token, preceding token boundary and newline site. The host grows the slice to at least twice its previous capacity, repacks complete prefixes and their source maps from right to left, then resumes emission. A request for a larger token stream restarts just that root. A group exceeding either total memory budget is split and replayed. The single-file CPU oracle in `--verify` always restarts on growth. Each root has a 16 MiB ceiling. All raw inputs, names and terminators in a batch share a 32 MiB store. Its table of 1,024 source descriptors stays in place as new headers arrive. The host retains completed maps through diagnostic checking. Repetitions reuse the learned capacities and normalized file store. A new input batch clears those caches.

There are two serial costs here. Each worker expands one translation unit in order, and each round of newly encountered includes needs a host wait. Deep include chains and a single long source leave the GPU underused. `--stats` reports the number of rounds and active root visits, the visits skipped by compaction, hits in both caches, include requests to the host, macro rescans and replay counts. `--profile` also reports time spent in preprocessing separately from the compilation stages.

Ordinary lines, computed includes and active conditional expressions share one tokenization and macro-expansion loop. Literal comparisons check a known length before comparing the bytes. These choices keep the Apple GPU translator from duplicating large loops and emitting excessive control flow. On Xcode 27.2, `metal-tt` can write an archive and exit successfully even when it reports `Max Unstruct ID` above the supported limit. The [offline test](../Makefile) checks for that message as well as a failed exit status.

The macro dictionary uses 2,048 hash buckets with a free list for the slots released by `#undef`. Each token refers to an immutable linked list of hidden IDs. Substitutions can reuse the same tail, and pasting intersects the two sets. These nodes live only until the current expansion finishes. When a call spans lines the worker reads enough lines to collect its closing parenthesis, preserving each argument's original source position. In `-std=gnu99`, a separate bit records whether the variadic argument was omitted. Only this case removes a comma before `##__VA_ARGS__`.

The worker caches up to 16,384 replacement tokens per root. Each stores the original span, spacing, parameter index and substitution flags. Definitions exceeding the remaining space keep the byte offsets needed for a rescan. The CPU side of `--verify` always rescans, so comparisons exercise both paths. Input and expansion share a growing stream, starting with 4,096 tokens and 1,024 temporary slots shared between replacements and raw arguments. A full stream triggers a replay at four times the capacity, up to 131,072 and 32,768 slots respectively. The driver splits a group before its token buffers exceed 24 MiB.

During replacement the worker uses a gap buffer. Scanned tokens stay contiguous at the start of the allocation. A length change moves the unscanned suffix to the high end, leaving room for the next replacement. Argument indices remain logical offsets. Lookahead pulls tokens back across the gap, and nested calls can reopen the gap before an already scanned argument. The worker closes it before appending a continuation line, looking up a file or suspending output. For a short, contiguous tail of at most eight tokens it shifts the tail directly. The CPU verifier always shifts a contiguous tail.

The long-line test in [macros.py](../tests/compiler_cases/macros.py) repeats 8,192 pairs of macros. The first expands to three tokens and the second to zero. On the repeat with sufficient capacity, `--stats` counts 49,148 token moves. Shifting every suffix would copy 16,383 + 16,382 + … + 1 = 134,209,536 tokens. This counts relocation of existing tokens, excluding initial tokenization and writes of replacement text.

A [header query](https://clang.llvm.org/docs/LanguageExtensions.html#has-include) can suspend in the middle of a conditional. The worker saves the expanded token range, the output cursor and the spelling allocation position before yielding to the host. It resumes by substituting a single zero or one. Preserving the expanded input keeps side effects such as `__COUNTER__` from executing twice. Sharing an opening header copies the resulting counter as well as the macro definitions.

The resolver distinguishes probes from actual includes in the lookup table. It caches negative probe results too. The host checks for a regular file without loading its contents. Successful checks have their own range of 1,024 IDs and count as dependencies. A subsequent include connects that ID to the loaded file, so dependency output lists the path once. Debug line tables only list loaded files. Each active input records its search position separately from its source ID. [`#include_next`](https://gcc.gnu.org/onlinedocs/cpp/Wrapper-Headers.html) uses that position as its starting point, even when two search paths reach the same file.

The worker gets [predefined names](https://gcc.gnu.org/onlinedocs/cpp/Standard-Predefined-Macros.html) from a shared list also used by the driver's fast path. `__LINE__` uses the physical offset at expansion. `__FILE__` reads the path stored alongside the source bytes. `__func__` belongs to the function parser, which creates one addressable string per function on demand.

The [macro save and restore pragmas](https://gcc.gnu.org/onlinedocs/gcc/Push_002fPop-Macro-Pragmas.html) form a separate stack for each spelling. A translation unit stores the entries in one array and searches backward on a pop. A defined macro keeps its descriptor, which points into immutable header bytes and cached replacement tokens. This lets `#undef` recycle the live slot. A saved undefined name keeps its own spelling because stringification can put it in line-local scratch. Prefix copies include outstanding saves. Top-level rescanning consumes `_Pragma` as soon as its argument has expanded, so a later token on the same line sees the restored definition. Removing the operator before emitting bytes also prevents a buffer-growth retry from executing a second pop.

### Sharing opening headers

The [preprocessor](../src/preprocess.h) shares work within one batch. Like a [precompiled header](https://clang.llvm.org/docs/PCHInternals.html), a reusable prefix needs its macro definitions and source locations. Only the preprocessing state is shared here. Each translation unit still gets a separate declaration and type pass.

When several roots request the same unresolved opening header in a single dispatch, the [driver](../src/driver.h) groups them by exact lookup key, resolved file, input depth, completed prefix and output length. The common command-line preamble may supply forced includes. Each root can have blank lines and normalized comments before the literal include. A source directive, computed spelling or active conditional prevents sharing. Later requests served by the path cache enter immediately, so warm repetitions can finish without copying a prefix.

One worker per group expands the header and its transitive dependencies. The others keep their suspended requests. When the worker returns to its original input depth, a separate Metal kernel copies the live ranges of the macro dictionary, replacement tokens, visited files, once-only set, include guards and newly emitted text with its origin map. Each recipient keeps its own source cursor and line counter. It replaces the donor's root bit with its own, charges the same expansion steps and resumes under a buffer barrier. Copied macro offsets still refer to immutable source files. The temporary argument and token stacks are empty at the boundary.

Each completed group gets a unique history number. A following literal include can share work with roots from that group if only whitespace separates it from the previous include. Two roots that split into different groups retain distinct histories even if they produced the same amount of text. This matters when a header only defines macros. In a 24-file regression with two macro environments, sharing three successive includes reduced preprocessing from 86,724 to 7,870 steps and increased the number of rounds from 9 to 13.

If an included file is a batch root, an input fails, the token stream needs replay or a recipient would exceed its step budget, waiting jobs can enter the original header independently. Output growth uses the same bounded buffer repacking as ordinary preprocessing. Use `--no-share-headers` for a control run. The CPU verifier also bypasses both the resolved-name and macro replacement caches.

### Skipping guarded headers

Each job has 128 direct-mapped slots for headers wrapped entirely by `#ifndef NAME` or `#if !defined(NAME)` with optional parentheses. The worker records a candidate only after a successful visit. An outer alternative, unrelated top-level directive or other text outside the guard rules it out. Each lookup checks that the name is inside the requested file's immutable normalized range and that the macro is still defined. This also handles `#undef` and restored definitions. A collision simply replaces an entry.

The worker marks the file visited for dependencies, then accounts for the logical lines and condition tokens the inactive path would have scanned. It checks include depth, maximum conditional depth and remaining steps before skipping a header. If any limit might be reached the ordinary path produces the diagnostic at its original location.

Run [header_work.py](../tests/header_work.py) via `make header-work` for the CPU passes or `make header-work-metal` for a verified Metal build against CPU controls. Each setting gets a fresh directory. The checks compare every object and dependency file. Counts for the pinned sources with a batch size of 128 follow.

| Source | Files | Separate steps | Shared steps executed | With guards | Guard skips | Rounds in each setting |
| --- | ---: | ---: | ---: | ---: | ---: | --- |
| zlib | 15 | 166,368 | 122,464 | 121,945 | 1 | 14 / 19 / 19 |
| Lua | 34 | 862,657 | 862,657 | 678,886 | 476 | 13 / 13 / 13 |
| Zstandard | 32 | 1,172,172 | 1,040,375 | 947,007 | 313 | 39 / 40 / 40 |
| Mbed TLS | 96 | 3,232,026 | 2,941,411 | 1,704,801 | 2,046 | 131 / 133 / 133 |
| Total | 177 | 5,433,223 | 4,966,907 | 3,452,639 | 2,836 | 197 / 205 / 205 |

Sharing used 106 prefix copies. The two shortcuts together saved 1,980,584 steps and added eight submission rounds. These are work and synchronization counts. They give no wall-clock estimate.

### Parallel line splicing and comment removal

The CPU and small Metal inputs use separate splicing and comment-removal loops. For each newly loaded source of at least 1 KiB, the GPU evaluates a streaming state machine on 512-byte chunks. Raw neighbors suffice to identify a deleted backslash, CRLF continuation or spliced newline. The machine delays emitting a slash until the next surviving byte establishes whether it begins a comment. Keeping the physical offset of the last surviving byte handles delimiters separated by several completely deleted chunks.

Nine entry states cover ordinary input, the pending slash, comments, quoted strings and escapes. C23 adds four states for words, numbers, exponents and pending digit separators so a quote in a number can cross a chunk boundary without opening a character constant. A prefix pass selects the correct transitions in order, assigning an initial state and a disjoint output range to each chunk. Only the file worker writes a pending final slash and sentinel. The [normalization test](../tests/normscan.cpp) checks all strings of up to five bytes over an eight-character alphabet with one-byte chunks, then random larger sources and runs of 35,000 splices. In `--verify`, the driver compares the full normalized input and its physical positions, even in inactive branches.

Once normalization finishes, a worker at each line start can scan that line independently. For a line of up to 1,023 bytes, the [line index](../src/preprocess.h) stores a header and one word per ordinary token. Ten bits each hold the beginning and end relative to the line start. The remaining bits identify a macro bucket or a possible predefined name or `_Pragma`. Even a line with one token per byte fits because its input slice includes a newline or an end sentinel. Long lines use the ordinary scanner. The CPU reference never reads these records.

Only the ordered worker can see which definitions are active at this line in this translation unit. It checks the recorded keys against that root’s macro table. Directives, possible expansions and continuations keep their normal semantics and step limits. A line with no possible expansion and at least eight bytes of output, including its newline, can reserve space in the current output slice. The worker writes the newline and its origin immediately, so the location at end of file is already known. A second dispatch fills the reserved text and source map ranges before any header sharing, buffer moves or compilation.

The records borrow the instruction buffer and the copy queue borrows the lexer’s chunk owner buffer. Both are idle during preprocessing. Each root can queue at most one copy per eight bytes of its output capacity. New headers add records for their own slices. Moving the raw store or starting another compilation rebuilds the index from the normalized bytes.

### Batches and buffer lifetime

[The driver](../src/driver.h) groups inputs in command-line order, with a default limit of 64 files and a byte budget of 1 MiB per batch. After any preprocessing, it reapplies the byte budget and submits the compilation passes in **one command buffer with one host wait** per regular group. Each file has a descriptor with its local counts, diagnostic and base indices into typed buffers. The host builds a compact ownership table with one file index per 128-byte chunk. [The kernels](../src/compiler.metal) shift each pointer to the owning file's range before calling the existing passes. Token indices, symbol numbers and offsets in a Mach-O image remain local to one translation unit.

Chunk workers occupy a flat grid. A large file adds its own chunks without forcing short files to pad their grids. The parser caps scratch storage at 4,096 workers. Each worker reuses its private scratch for successive symbols while leaving each function's IR and code intact.

The [driver](../src/driver.h) assigns a threadgroup with one thread to each active preprocessing root and each top level lexical scan. This keeps unrelated include stacks out of the same SIMD group. Four other [kernels](../src/compiler.metal) use one SIMD group per file, including when a batch contains files of very different sizes. The width comes from each pipeline's execution width and threadgroup limit. Each kernel can fall back to its ordered algorithm on lane zero.

* The type pass checks chunk flags together. When no types, storage specifiers, wide tokens, packing directives or type queries need a walk, it just resets the file's tables.
* Declaration indexing can assign symbols and reserve space for independent function bodies using [prefix sums](../src/index.h). Name binding stays in source order.
* If there is no reachability walk, each lane marks independent definitions. A failed body sends the file through the ordered pass so the original diagnostic wins, including when two positions tie.
* Object layout checks all symbols before writing offsets. A relocation in the last function is enough to select the general layout.

For a file with at least one SIMD group's worth of symbols, [object layout](../src/macho.h) can compute prefix sums of code sizes, name lengths and local symbol counts. This path requires a file of ordinary, emitted functions without debug info, relocations, literal data or special sections. Each lane writes its own offsets. Local symbols precede exports, the string table stays in declaration order and lanes beyond the last symbol contribute zero. Both paths share the capacity check and Mach-O header writer.

With [`--facts`](guide.md#inspect-function-output), the [host view](../src/compiled_file.h) reads completed symbol, token and body records before the next batch reuses those buffers. It reports emitted code in bytes from the final instruction count. Discarded bodies may have been cleared, so the report only gives their names and status. Requesting the report adds no kernel or dispatch. With `--verify`, the driver also compares it with the isolated CPU report.

For ordinary Metal batches, source size bounds allow the host to submit the backend before the GPU has counted tokens. At most one token starts per byte and function bodies are disjoint. The driver applies the same linear IR and code limits to the maximum token and symbol counts for each file. A single source above 1 MiB runs in its own group. After the prefix scan, the host reads the exact token count, checks it against the source length and uses it to allocate token, IR, code, initializer, relocation and object buffers. This takes one extra synchronization and works even if the next file reuses the same buffers with a different layout. On the CPU the prefix scan finishes synchronously for every batch. The driver packs the backend slices for each file using its exact token count, preserving a sentinel per file and keeping source byte offsets independent. The index pass checks live counts against the reserved ranges. A file with an error skips later passes while the rest of the batch completes. Verification recompiles every source separately on the CPU with zero base offsets. The CLI checks diagnostics in input order and keeps each completed object private until the entire request succeeds.

Metal can read the expanded text in place. After preprocessing completes, the output buffer and origin map remain valid until the next preprocessing call on that compiler. Every output slice has its own terminator and end-of-file location, even when the text fills its capacity exactly. If another file grows, moving a completed slice also moves both sentinels. The lexer and later kernels use the text offset for source spellings and compact, independent offsets for tokens, initializers and relocations. Capacity gaps therefore do not multiply backend allocations.

In mixed batches, the driver reserves a tail in the same buffer for the untouched files and copies each plain source there once. A preprocessing group handles at most 64 inputs. Before reusing those buffers for another group, the driver saves the earlier text and source maps. A compilation that needs more than the reserved tail falls back to a compact copy. The CPU verifier always takes the copied path. Debug builds copy the relevant origin maps into the DWARF location buffer. The driver checks the expanded bytes and origin maps in `--verify` regardless of which path compiled them.

On an M4 Max, the 64-file, 2,048-function macro test reported all 200,532 expanded bytes read directly from the preprocessing buffer in both batch modes. The compiled objects totaled 127,904 bytes in either mode. Compared with copying every expansion into a host string and then back into a compiler buffer, this avoids 401,064 bytes of host text copies for the workload. It also keeps the four-byte origin entries in place during ordinary compilation without debug information.

Parser scratch and the Mach-O image buffer have disjoint lifetimes. The last parser reads its scratch in `initializeObjects`. After a buffer barrier, `markDefinitions` uses the same allocation as a reachability queue. Layout and packing then write the object images. Metal reserves the larger of the two capacities. The CPU reference keeps separate typed allocations. The shared byte count in `--stats` is the smaller of the two requests for the current batch.

The previous preprocessing command has also completed by then. The driver copies each root's include list before returning from preprocessing. Its [shared Metal storage](https://developer.apple.com/documentation/metal/mtlresourceoptions/storagemodeshared) for macro state can then become parser scratch and object output. Replacement token streams similarly give their storage to the C lexer. The driver transfers each buffer to one new typed view and derives the element count from the buffer's byte length. This works even when successive stages use different element widths. The reverse transfer waits until verification and output staging finish. Source text, origin maps and the header cache have longer lifetimes and remain separate. CPU verification keeps all allocations independent.

The completed Mach-O images remain in the compiler’s object buffer through verification and staging. The driver compares byte views against an independent reference arena and passes them directly to the synchronous file writer on the final repetition. A subsequent compilation can immediately reuse the storage. If macro expansion splits the input into several compilation groups, the driver stages each successful group privately before submitting the next one. A diagnostic in any group prevents publication of all outputs.

Each allocation grows independently and retains its largest capacity until process exit. Reuse is safe once the previous command buffer completes. The driver resets file descriptors, owner indices and source bytes. Each pass rewrites the live records its consumers read. Unused capacity is left untouched. This trades extra memory for fewer submissions and allocations. The profiler counts buffer capacity, excluding host data structures, Metal driver overhead and pipeline state.

A declaration like `int x,y;` can add another symbol in two bytes. Reserving a complete signature, body record and two hash slots for every such pair is expensive across many files. Both Metal and standalone CPU compilation start with 32 symbols plus one per 16 source bytes, capped by the conservative bound. The previous symbol count at the same batch position can raise the estimate for a file of the same length. The estimate has no effect on the language limit. The independent CPU pass in `--verify` always reserves the conservative bound.

All insertion paths check the file's slice before writing. If a file runs out of slots below its actual limit, its downstream jobs are skipped. After completion the driver widens every exhausted slice and runs the group once more, including lexing because declaration binding changes tokens. Only the completed attempt supplies diagnostics and object offsets. This preserves input order and catches real overflows at 16,384 symbols. The [batch tests](../tests/compiler_cases/batches.py) force two files to grow in the same submission and compare the objects after reversing the inputs. They also check failure after a retry and a second pass with no retries.

### Scheduling files on the CPU

In `--cpu` mode the [driver](../src/driver.h) uses at most eight concurrent workers. The session reads `CMETAL_CPU_JOBS` at startup. A positive integer can lower this limit and a value of one selects serial execution. A stage earns one worker slot per 16 KiB of input, with a minimum of one. Preprocessing and ordinary compilation also cap this at the active file count. The isolated CPU verifier always runs serially.

Preprocessing counts the original source bytes of the roots active in each round. After any shared header prefixes have been copied, workers can expand those roots independently. They read the same sources and header cache, and each root has its own state, token stream, output and origin map. All workers finish before the host handles include requests, updates the cache or grows buffers.

Compilation counts the bytes going into the lexer, including the file terminators. The prefix scan assigns whole files to workers. Once all counts are known, the host sizes the backend buffers. If there are more files than workers and the largest file is at least twice the mean size, workers take larger files first. Ties keep input order. Only scheduling changes. All addresses and diagnostics use the original file indices.

Usually a worker takes one file from token emission through object packing, then takes the next one. A single file of at least 64 KiB, or a file of at least 128 KiB accounting for at least a third of its batch, can use several workers. For those batches, each pass finishes before the next one starts. Workers take up to 32 contiguous chunks or 16 adjacent symbols at a time. The indexer already knows the IR reservation for each function. The driver ends a range when the total reaches 3,072 IR slots, so two long neighbors can run separately. It moves these heavier ranges to the front in one pass. Parsing, simplification, lowering and packing reuse the same ranges. Prototypes can put definitions in a different order from their source locations. Each worker uses its own [parser scratch](../src/parser.h) slot for all its jobs. The two schedules never dispatch nested workers.

The CPU prefix scan stores the lexical result of each byte in its chunk's [declaration header storage](../src/index.h). Each 128 byte chunk needs at most 512 bytes for these results. A compile time size check ensures that they fit. Token emission reads the results before the header pass takes over the same storage. This avoids a second traversal of the state machine and needs no extra allocation.

On little endian arm64, the [scanner](../src/lexer.h) classifies unambiguous ASCII runs in 16 byte NEON vectors. It derives the classification table from the scalar token and operator rules. Word and number runs can span vectors. A potential comment, literal prefix, compound operator, exponent sign or other ambiguous sequence sends the vector through the scalar automaton with the same incoming state. Each file's sentinel bounds the lookahead.

A symbol capacity retry repeats the whole batch with fresh offsets. Diagnostics and output still follow input order. When checking Metal output, `--verify` compiles each reference file separately with conservative symbol capacity, scalar scans and independent token emission. The [scanner test](../tests/lexscan.cpp) compares cached and recomputed tokens directly.

### Scheduling symbols on the GPU

Through 64 chunks, each symbol pass fits in at most 128 threads. Two threads per chunk traverse the file's symbol table at a fixed stride. The CPU reference runs one invocation per file. It visits every symbol in declaration order and reuses a single parser stack. It visits even uninitialized objects and unused imports, so a mistake in a GPU selection predicate can surface in `--verify`.

For larger batches, the GPU [generates the dispatch arguments](https://developer.apple.com/documentation/metal/specifying-drawing-and-dispatch-arguments-indirectly) after indexing. Each scheduling lane reads its part of one file's symbol table. It selects definitions for parsing and lowering, objects with initializers for constant evaluation and every symbol for final output. The symbol at index zero also owns any file-level prototype checks. A lane clears the body record of each symbol whose parser will be skipped, including when the previous batch used the same slot for a function.

A SIMD prefix sum assigns each selected lane its rank. One lane reserves a contiguous interval for the group with an atomic add and publishes the maximum threadgroup count so far. The three lists share storage with the completed header pass. Each entry packs a file index and symbol index into one word. Their order can vary between runs. Each job writes to its symbol's own ranges, and the layout pass still assigns final offsets in declaration order.

The driver ends the scheduling encoder and starts another encoder in the same command buffer. Metal reads each grid's first three words as [dispatch arguments](https://developer.apple.com/documentation/metal/mtldispatchthreadgroupsindirectarguments). The host sets the group width to fit all kernels sharing a list. A final partial group checks the job count and the scratch limit before use, and an empty list returns immediately. There is no extra host wait. The [tests](../tests/compiler_cases/batches.py) cover the direct boundary, empty queues, sparse files, repeated jobs and batches that exceed the 4,096 parser slots.

### Build outputs and prerequisites

The [driver](../src/commands.h) reserves a position for each source among explicit objects, archives and library switches. After compilation it fills those positions and invokes Xcode tools with an argument array. Long contiguous runs of objects go through native file lists. Binary-only jobs skip compiler construction.

[Output staging](../src/outputs.h) uses a private directory on each destination volume. Two sets of device and inode pairs detect collisions between sources, explicit inputs, active headers and existing outputs, including hard links discovered in later batches. Reserving each staging file also detects aliased names on case-insensitive filesystems. The driver publishes only on success, one rename per file. A filesystem failure during the renames can leave a partially updated set.

Each preprocessor state holds a visited bit for every source ID and a compact list of IDs in first-visit order. Both cached and newly resolved headers pass through the same entry routine. A fresh run or capacity retry resets the list. The CPU reference verifies the order separately for each root. The [dependency writer](../src/dependencies.h) uses [Make-style dependency options](https://gcc.gnu.org/onlinedocs/gcc/Preprocessor-Options.html) and excludes synthetic sources. A quoted include found next to a system header inherits its system classification. Tests use [GNU Make](https://www.gnu.org/software/make/manual/html_node/Automatic-Prerequisites.html) to check rebuilding after changes to selected and inactive headers.

### Darwin static libraries

For `--emit-archive` with only C inputs, the [compiler](../src/driver.h) keeps the Mach-O bytes in one shared allocation across batches. Each object has space for an archive header and a zero-padded extended name. A second allocation holds the table of contents. An object's position in the first buffer is known as soon as the compiler finishes that object. Its final file offset only depends on the length of the table.

The [archive writer](../src/library.h) uses the compiler's own symbol ranges. A worker reads the external definitions of one object, checks the string bounds and assigns relative offsets to its names. A single prefix sum over members supplies string offsets and the table size. Each merge round doubles the sorted run length. A worker finds an export's rank in the neighboring run by binary search, using original order to break ties. It writes to a unique slot in the other ordering buffer. The driver submits the whole sequence with buffer barriers and waits once.

The final pass writes [Darwin ranlib entries](https://github.com/apple-oss-distributions/cctools/blob/main/include/mach-o/ranlib.h). Strings stay in input order. Unique names use a sorted table of pairs. If any merge detects equal names, the pairs also follow input order, preserving member selection for duplicate definitions. The host writes the index and payload directly to the staged file. [Tests](../tests/compiler_cases/objects.py) compare every byte with [Apple's libtool](https://github.com/apple-oss-distributions/cctools/blob/main/misc/libtool.c) in deterministic mode, including padding and empty tables. The [FFmpeg test](../tests/ffmpeg_check.py) repeats the comparison for two complete libraries.

Explicit object inputs use `libtool` because their symbol layouts can differ. The driver switches to the same path if a generated library could exceed the 32-bit format or an allocation would exceed the device's maximum buffer length. It stages the collected member bytes and all subsequent objects in source order.

### Relocatable linking

For `-r`, the [driver](../src/driver.h) collects the same immutable object payloads as the archive path. The [partial linker](../src/partial.h) operates only on objects just produced by [CMetal](../src/macho.h). Explicit object inputs go through Apple's `ld -r`. The driver also keeps the staged input bytes for that path if one of the shared buffers would exceed the device limit or the layout is too large.

The archive merge includes undefined symbols for this operation. Each first occurrence in the sorted order owns a run of equal spellings. It selects a definition using the [Mach-O weak flags](https://github.com/apple-oss-distributions/xnu/blob/main/EXTERNAL_HEADERS/mach-o/nlist.h), preserving input order between weak definitions. A second strong definition reports both members. One ordinary import makes the unresolved symbol required. Local names never participate in the merge.

One layout worker groups sections by segment and section name. It rounds each contribution to its original alignment, places zero-fill groups last, and constructs the [load commands](https://github.com/apple-oss-distributions/xnu/blob/main/EXTERNAL_HEADERS/mach-o/loader.h) in the output buffer. A weak definition must retain its own atom even when another input has no attributes. The combined header therefore keeps `MH_SUBSECTIONS_VIA_SYMBOLS` if any input needs it. Section numbers occupy eight bits, external relocation targets occupy 24 bits and this writer limits sizes and addresses to the positive signed 32-bit range.

The symbol pass places one entry per external name after all the locals, with imports last. It reuses the other merge buffer for a map from input external indices to final symbol numbers. Groups of 64 lanes copy the bytes, local symbols and string tables of individual inputs. The next pass reverses the contribution order for each relocation table, keeping the original descending order within each contribution. It adds the contribution offset to each [relocation address](https://github.com/apple-oss-distributions/xnu/blob/main/EXTERNAL_HEADERS/mach-o/reloc.h) and remaps external targets, preserving [arm64 relocation types and addends](https://github.com/apple-oss-distributions/xnu/blob/main/EXTERNAL_HEADERS/mach-o/arm64/reloc.h). These dispatches need a buffer barrier between them and a single host wait at the end.

The [DWARF writer](../src/dwarf.h) emits the only relocations that refer directly to section ordinals. The linker adjusts the embedded code addresses as well as their section numbers. It rebases each compilation unit's abbreviation, statement-list and range-list offsets. References to abstract subprograms stay relative to their original compilation unit.

The [tests](../tests/compiler_cases/objects.py) check all section and symbol offsets, multiple translation units in `dwarfdump --verify`, private names shared between inputs, cross-file aliases, weak overrides at both link steps, constructors, thread-local storage and 4,162 exports across 65 files. The [zlib suite](../tests/zlib_check.py) builds all 15 library files as one object and as a dylib made from that object. Both must pass the same checks as the separate objects with callers from either compiler.

### Executable linking

With `-fuse-ld=metal`, [the image writer](../src/program.h) consumes the partial link's in-memory object. The driver accepts only freshly generated objects on this path. [System imports](../src/system_link.h) are checked by name using handles for already loaded system libraries or the fixed system path of the optional Hypervisor framework. Only names and library ordinals reach the image. No address from the compiler process is embedded in the executable.

The [Mach-O load commands](https://github.com/apple-oss-distributions/xnu/blob/main/EXTERNAL_HEADERS/mach-o/loader.h) describe an arm64 PIE with a 4 GiB page-zero reservation. Read-only code, data made read-only after binding, writable data and link-edit tables have separate protections. Section addresses use image-relative offsets during layout. The on-disk high word of a section address accounts for the 4 GiB base. Zero-filled data increases virtual size independently of file length. Thread-local templates include both initialized and zero-filled objects. Each descriptor's third word is a template offset and the first word binds to `__tlv_bootstrap`.

Each imported symbol gets an eagerly bound slot. Each imported function called directly also gets a three-instruction stub. Local references can replace a global offset table load with an address calculation. The arm64 `adrp` instruction uses 4 KiB pages. For [dyld's chained fixups](https://github.com/apple-oss-distributions/dyld/blob/main/include/mach-o/fixup-chains.h) a worker handles a 16 KiB data page. It links marked pointer words in address order using the 12-bit stride of `DYLD_CHAINED_PTR_64_OFFSET`. This handles rebasing and binding without modifying any executable page at load time.

The [export trie](../src/export_trie.h) uses the already sorted public names. Comparing each name with its predecessor gives the point at which to split the last edge. A terminal can have children when one export is the prefix of another. The offsets increase until their ULEB128 widths stabilize. Each node then owns a disjoint byte range in the [format read by dyld](https://github.com/apple-oss-distributions/dyld/blob/main/mach_o/ExportsTrie.cpp). The symbol table and export trie agree on visibility, with private externals moved into the local range. The image header has a synthetic `__mh_execute_header` definition.

The driver fills the UUID from a digest of the unsigned bytes, compares the outputs under `--verify`, then signs the staged result using the system ad hoc signer. The signer adds `LC_CODE_SIGNATURE` and adjusts `__LINKEDIT`. The CPU and GPU tests compare signed files built under the same name at different batch widths, verify the signature, validate the load commands, resolve 4,102 public data names and check 8,204 initialized pointers by execution. They also exercise an empty import table, constructors and destructors, weak overrides, thread-local access, framework calls and failure recovery.

This mode uses the system dynamic loader and its regular C startup path. It has no branch islands, unwind tables or debug map. Text must fit within 128 MiB, pointer fixups must be at least four-byte aligned and the only supported imported pointer addends are 0 through 255. Use the Apple linker for other macOS input and output formats.

### Freestanding ELF64 images

[The ELF writer](../src/elf.h) takes the same resolved, in-memory partial link and writes an [AArch64 executable](https://github.com/ARM-software/abi-aa/blob/main/aaelf64/aaelf64.rst). The command selects the output format. Code generation retains the [Apple arm64 calling convention](https://developer.apple.com/documentation/xcode/writing-arm64-code-for-apple-platforms), including its stack parameters, varargs and reserved `x18`. C `_start` has the internal Mach-O spelling `__start`. The writer removes the leading platform underscore in the final symbol table.

The layout worker packs executable code, read-only data and writable data into separate [load segments](https://gabi.xinuos.com/elf/07-pheader.html) on 16 KiB boundaries. Zero fill extends the last segment in memory. The header worker emits the ELF header and program headers. Parallel workers copy sections and symbol names, then apply branches and page references. A static pointer receives the image base, final symbol offset and full 64-bit addend. Byte stores preserve unaligned pointers in packed records. The linker needs no imports, stubs, dynamic fixups or signing pass for the guest. Verification compares the complete ELF bytes.

With `-g`, the four DWARF sections follow the loadable bytes. They have zero virtual addresses. After partial linking, each relocated field still refers to a code section and contains an address in the merged object. A relocation worker subtracts the old section start and adds the new absolute address. [The boot test](../tests/boot.py) checks layout and permissions, reads back packed function and data pointers, verifies the debug info with `dwarfdump` and looks up a function in each translation unit above 4 GiB.

The [example virtual machine](../examples/boot/run.c) maps guest physical ranges with [Hypervisor](https://developer.apple.com/documentation/Hypervisor). One thread creates and runs each vCPU. A single level-2 table maps 32 MiB blocks at matching virtual and physical addresses. The guest uses [normal memory](https://developer.arm.com/-/media/Arm%20Developer%20Community/PDF/Learn%20the%20Architecture/Armv8-A%20memory%20model%20guide.pdf) so unaligned fields and atomic operations work. Hypervisor enforces permissions at the finer host page granularity. The guest’s console passes only a character value, and its return trampoline issues `hvc #0`.

### Precompiled Metal pipelines

An optional [binary archive](https://developer.apple.com/documentation/metal/compiling-binary-archives-from-a-custom-configuration-script) holds device code for a particular GPU architecture, macOS target and embedded library. The [native builder](../src/metal_archive.h) snapshots the embedded library and pipeline description, translates them with `metal-tt`, checks the slice, entry points, pipeline count and translator diagnostics, and checks the inputs again before publishing. A digest of the resulting archive accompanies the input digests and toolchain identity. Xcode and Make embed the same library.

The normal driver constructs each pipeline on first use. When `CMETAL_BINARY_ARCHIVE` is set, the driver attaches the archive to the pipeline descriptor and requests `MTLPipelineOptionFailOnBinaryArchiveMiss`. This makes a mismatch visible in a correctness run. The CPU reference remains independent of the device and archive. The fixed target used by `make test-offline` exercises translation, while the `cmetal-archive` scheme exercises the native device code.

### Resident compilation

The [worker](../src/worker.h) processes a JSON Lines stream serially. Its session owns a device, a queue, lazily loaded pipelines, compiler buffers and an independent CPU reference for verification. Each request starts with new arguments, a new source store, fresh macro dictionaries and its own output streams. The worker rereads inputs even if file sizes and timestamps are unchanged. The tests edit a header while preserving both, then remove it to exercise fallback to another include directory.

Each batch finishes before a response is sent. If command encoding throws, the worker drops any uncommitted work. A failed compiler or linker invocation reports diagnostics through the response. Foundation objects created by that request are released in a separate autorelease pool. The working directory is restored through a saved file descriptor before accepting another request.

[Build sessions](../src/build_session.h) adapt this lifetime to a command such as `make -j8`. The driver creates a private temporary directory, listens on a Unix socket and [spawns the command](https://developer.apple.com/library/archive/documentation/System/Conceptual/ManPages_iPhoneOS/man2/posix_spawn.2.html) with `CC` set to an absolute symlink to the driver. Both ends check the [effective user ID](https://developer.apple.com/library/archive/documentation/System/Conceptual/ManPages_iPhoneOS/man3/getpeereid.3.html). The client sends its working directory and arguments as a length-prefixed packet of NUL-separated bytes. The reply carries status and byte counts followed by both output streams. This path handles spaces and arbitrary filename bytes without shell interpolation. A session trusts build instructions from its own user. It stops when the child exits.

The dispatcher allows two milliseconds for more jobs after accepting a compile request. It collects at most 64 jobs and groups adjacent `-c` recipes with one input, the same working directory, code generation settings, header search paths, preprocessor definitions, dependency selection and batch limit. An option that requests profiling, multiple repetitions or dependency output on stdout keeps that job separate. The regular driver can split a group again by source size. Each recipe has its own target names, file destinations and dependency quoting. A compile failure discards the staged files and retries each job in isolation to recover its diagnostic and exit status. A Metal verification mismatch fails the entire group immediately. [Tests](../tests/build_session.py) exercise a deterministic queue, a bad input between two good ones and an incremental Make build. The number of groups in a live build depends on scheduling.

### Boundaries and deterministic output

A lexical chunk is a function from fifteen possible entry states to an exit state plus additive counts. Function composition is associative. The CPU knows each incoming state and walks each byte once to compute the prefixes. Metal evaluates the first four bytes of a chunk for all fifteen entry states, recording the distinct intermediate states in a bit mask. Entries that reach the same state share the rest of the scan. The worker combines each prefix with its suffix, keeping the suffix exit state, adding both token counts and removing one copy of the brace bias. At most 128 tokens can start in the chunk, so adding the packed counts cannot carry into the brace field. Small Metal inputs scan the resulting transitions directly. A token belongs to the chunk containing its first byte. Lookahead resolves delimiters, character escapes and identifiers that span chunks.

For files at least 256 KiB, the GPU uses a [hierarchical scan](https://developer.nvidia.com/gpugems/gpugems3/part-vi-gpu-computing/chapter-39-parallel-prefix-sum-scan-cuda). A worker for each possible starting state follows up to 128 chunk transitions per block. The file scan follows only the selected transition for each block, recording its incoming state, cumulative token count and signed brace depth. One worker per block then expands that starting point into chunk offsets. For 16 MiB, the file worker follows 1,024 transitions in place of 131,072. This describes the serial work at that stage. The block summaries add parallel work and two dispatches. The 256 KiB threshold is provisional.

The [scan test](../tests/lexscan.cpp) walks bytes from all fifteen possible states and checks the block summaries and every chunk prefix. The executable suite puts each state at a block boundary, mixes the two scan paths in one batch and checks that padding leaves the object bytes unchanged. The two additional pipelines load on demand. `--profile` reports the number of lexical blocks when the hierarchy is active.

The [lexer](../src/lexer.h) and [preprocessor](../src/preprocess.h) share a longest-match operator scan. If `>>=` starts in the last byte of a chunk, the owning worker looks ahead two bytes and emits one token. The next worker starts in `Tail2`, changes to `Tail` after the second byte and resumes normal scanning after the third. Lookahead stops at the end of the file or preprocessing span. A macro expanding to `>>` followed by a separate `=` still produces two tokens.

The driver passes a C version to every preprocessor job, the chunk scans and the verifier. Version also participates in the comparison of options for batched build requests. In [C11 and later modes](https://www.open-std.org/jtc1/sc22/wg14/www/docs/n1570.pdf), the preprocessor and lexer both recognize `u`, `U` and `u8` prefixes. In C99 those names can still expand as macros before a literal. The `L` prefix works in every mode. A chunk owns a prefixed token from its first byte. For `u8` the tail state consumes the digit, then the escape state consumes the opening quote. A fifteenth state handles the tail of a C23 `u8` character prefix split across chunks.

The ordered declaration pass checks prefixes across adjacent strings, including those split across macros or chunks. It reinterprets ordinary fragments in the group's encoding before computing bounds. This allows an escape such as `"\\x100"` next to a UTF-16 literal. Conflicting prefixes produce a diagnostic. Raw UTF-8 in prefixed literals and universal character names must denote Unicode scalars. Octal and hexadecimal escapes directly supply a code unit. A scalar occupies at most one 32-bit word in the decoder, enough for four UTF-8 bytes, a UTF-16 surrogate pair or one UTF-32 unit. The lexer and Mach-O writer use the same byte count and decoder. The token records a count of elements, excluding the terminator.

The Mach-O layout pass reserves one extra byte per addressable UTF-16 literal and three for a 32-bit element width. Once the starting offset is known, it splits the allowance between leading and trailing padding, aligning the symbol with no change to the reserved size. Array initializers use the actual code units and the destination's bound.

The header pass assigns each new declaration to the worker that sees the previous top-level terminator. Chunk depth minima let the body matcher skip spans whose closing braces cannot reach the outer level.

Declaration merging checks full names after hashing. Functions occupy disjoint regions of the IR, code and relocation arrays. The parser uses explicit operator and statement stacks. Short-circuit branches preserve a normalized result in the same virtual slot on both paths. A second lowering walk patches branches after instruction positions are known. No runtime recursion is needed in a Metal kernel, even when the input C function calls itself.

### Declarator lists

The [C11 draft](https://www.open-std.org/jtc1/sc22/wg14/www/docs/n1570.pdf) describes declaration lists in §6.7, the start of a name's scope in §6.2.1 and storage classes in a `for` initializer in §6.8.5. CMetal saves the common base type, any array bound from a typedef and the storage class in `DeclSpec`. Each declarator starts from that saved type, even when an earlier variable has hidden the typedef name.

The lexer flags chunks with storage keywords. Before binding names, the type pass moves a storage keyword ahead of preceding qualifiers, integer specifiers, named tag references or a typedef name at a declaration boundary. The operation preserves each token's source location, including when the specifiers span chunks. A `static` inside array parameter brackets stays with its bound.

The [header pass](../src/index.h) stores one parsed declaration and up to 34 starting token indices per 128-byte chunk. On arm64 the group occupies 592 bytes. Storing 34 complete declarations would require 15,504 bytes per chunk.

Metal can parse up to seven more headers per chunk in parallel across the file. Until body parsing starts, the file's code buffer is idle. The header pass divides the guaranteed code space evenly among the chunks and uses only whole declaration slots. It computes this limit from the actual token count so the same rule works for batches whose buffers were sized after lexing. Files with pending type queries, files without space for an extra header per chunk and the CPU reference path keep just the first parsed header. The ordered pass parses any remaining headers. Name binding, diagnostics and symbol numbering stay in source order.

For complete function declarations the chunk worker can mark a header ready to install. The ordered worker checks that the name's hash bucket is still empty and that the symbol table has space. It can then copy the signature directly into its final slot. A collision, redeclaration, deferred bound or other special case uses the regular merge.

For files of at least 128 chunks without debug information, the indexing group can process a whole set of ready function headers. It checks the chunk counts, header flags and symbol budget before computing ordered symbol IDs, IR reservations and code offsets with SIMD prefix sums. The IR arena temporarily holds the initial bucket for each name. Lane zero inserts the names in order and resolves hash collisions. If a name repeats, the group clears the speculative buckets and returns to the ordinary declaration merge before publishing counts. This preserves the language rules for repeated prototypes, conflicting linkage and duplicate definitions.

A closing brace followed by a comma can end an initializer within a declaration. The indexing worker follows the commas in source order, recording each separator before a merge can replace the incoming symbol with a prior definition. This lets a list span many chunks and lets a later bound use `sizeof` on an earlier object. Reserving one possible symbol per two bytes covers dense lists such as `int a,b,c;`. Function bodies have a separate bound because even `T f(){}` requires seven bytes.

The [function parser](../src/parser.h) introduces each local after its array bound and before its initializer. The expression and aggregate parsers consume commas within calls, conditional middle operands and brace lists. The declaration loop resumes only after the initializer has finished, including any inferred array length. Variables in a `for` initializer share the loop's scope.

### Typed expressions and addresses

[The parser](../src/parser.h) tracks each temporary's type, its original array size where applicable and whether it names a local or an indirect storage location. Ordinary reads end with a load. An address-of operation removes that final load, and an assignment keeps the address in a temporary while evaluating the right side. A compound assignment loads the old value once. Postfix updates run before pending prefix operators, so `*p++` advances the pointer and `(*p)++` changes its target.

For `items[i++].bits >>= count()`, the parser changes the final load to `ReadKeep`. This preserves the field address in slot zero and loads the old value into slot one. The call supplies the shift count. The ordinary shift operation uses the promoted field type to choose the width and an arithmetic or logical right shift. The store converts the result back to the field type and uses the saved address. This implements the single evaluation and promotion rules in [C11 §§6.5.7 and 6.5.16.2](https://www.open-std.org/jtc1/sc22/wg14/www/docs/n1570.pdf).

Array parameters decay to pointers as part of signature parsing. Automatic arrays and structs use a separate region of the stack frame with eight-byte alignment per allocation. The compiler checks the operand of `sizeof` and retains operations for a variable-length array operand. An unevaluated call generates no import and an unevaluated string contributes no literal data. Sizes use 64-bit unsigned arithmetic.

Block function prototypes share the symbol-merging path with explicit block `extern` declarations. The binding carries the lexical declaration's name and extent even when a file definition supersedes the prototype. A prototype alone gives no visibility outside its block. In GNU mode, a function pointer can pass through `void *` without changing its representation. [The Darwin tests](../tests/darwin_runtime.c) use this for `dlsym`.

### Qualified objects and volatile reads

The [type representation](../src/core.h) keeps pointer depth and qualifiers in the low 20 bits. At depth four the high depth bit is set. The two lower depth bits now represent the outer `const` and `volatile`, and the unused base `restrict` bit carries the outer `restrict`. This preserves all four levels of qualifiers and the tag ID. Loading an object's stored value does not require forming a fifth pointer type. The [declarator reader](../src/records.h) combines repeated qualifiers and applies them to the outermost level of an alias. Adding `const` or `volatile` to an array alias qualifies its elements. Selecting a member of a qualified struct adds the struct's qualifiers to the member. This follows [C11 §§6.5.2.3 and 6.7.3](https://www.open-std.org/jtc1/sc22/wg14/www/docs/n1570.pdf).

CMetal accepts `restrict` on object pointers and checks it in nested pointer conversions. It makes no optimization assumptions about aliasing, as permitted by [C11 §6.7.3.1](https://www.open-std.org/jtc1/sc22/wg14/www/docs/n1570.pdf). For array parameters, the header pass applies bracket qualifiers to the adjusted pointer. The index pass skips those qualifiers and checks any minimum bound using the same constant evaluator as other array sizes. In [§6.7.6.3](https://www.open-std.org/jtc1/sc22/wg14/www/docs/n1570.pdf), a `static` bound imposes a minimum accessible length at the call site. The generated code has no length check.

CMetal treats an access through a volatile lvalue as observable, including after a pointer cast. [WG14 N1956](https://www.open-std.org/jtc1/sc22/wg14/www/docs/n1956.htm) discusses the distinction between the lvalue used for an access and the object's original declaration. A scalar read or write uses one instruction at the object's width. A plain assignment removes the destination load. A compound assignment or increment evaluates the destination once, then reads and writes it. A volatile pointer used in `&*p` still gets read even though taking the target's address removes the target load. The generated instructions provide no atomicity or inter-thread ordering guarantees.

An automatic volatile scalar or parameter requires a stack slot even in a leaf function. Each local slot occupies eight bytes, with loads and stores selected by the declared type. Spilled temporaries and private addresses of struct parameters keep their full width. CMetal places `const volatile` objects in writable data or zero-filled storage while enforcing `const` on C writes.

Whole-struct accesses operate on the padded representation. The parser snapshots a volatile struct before discarding it or losing its qualification in a comma or conditional expression. The same copy operation preserves by-value arguments. Use individual fields when a particular access width matters. Local aggregate initialization clears gaps between explicit values and any remaining tail, so zero filling never overwrites an explicitly initialized volatile element.

### Atomic integer objects

The type table reserves one bit above the tag and symbol fields for `_Atomic` on the underlying integer. It survives taking an address, including through multiple pointer levels. A scalar atomic local has an addressable slot. Reading it uses the same IR as indirect access to a global or field. The optimizer preserves these accesses and leaves the address calculation separate because `LDAR` takes only a base register.

The [C11 header](../src/atomic_headers.h) passes pointers, values and memory orders to typed operators. Atomic updates drop the preliminary lvalue load and retain the address. The [arm64 emitter](../src/arm64.h) materializes the operands before an exclusive load, computes the result and retries the store on contention. A fetch or postfix operation returns the old value. A prefix or compound assignment returns the new value. Compare-exchange clears the reservation and writes the observed value to the caller’s expected object on mismatch.

[GNU scalar atomic operations](https://gcc.gnu.org/onlinedocs/gcc/_005f_005fatomic-Builtins.html) use the same IR for ordinary integers and pointers. The parser keeps the full pointer type for later expressions and uses a 64-bit unsigned representation for the memory operation. The GNU pointer offset is a byte count. An operation can return the loaded value or the computed value, including the complemented result for NAND. The weak argument, orders and operands are each evaluated once. The [GNU atomic test](../tests/gnu_atomics.c) mixes CMetal and Clang code in a four-thread update loop.

For the integer subset of [C11 §7.17](https://www.open-std.org/jtc1/sc22/wg14/www/docs/n1570.pdf), the compiler uses the sequentially consistent mapping from [Arm’s atomics ABI](https://github.com/ARM-software/abi-aa/blob/main/atomicsabi64/atomicsabi64.rst). This uses `LDAR`, `STLR`, `LDAXR` and `STLXR` at the declared width, and `DMB ISH` for fences. Expressions supplying a weaker order still execute. The compiler currently emits the same conservative sequence for every order.

### Generic selections

The [generic selection reader](../src/objects.h) applies lvalue, function and array conversions to the controlling type. It checks for duplicate compatible types and resolves the fallback after examining every association, as specified by [C11 §6.5.1.1](https://www.open-std.org/jtc1/sc22/wg14/www/docs/n1570.pdf). The runtime expression parser evaluates the control and unused arms in the same unevaluated context as `sizeof`, discarding their operations. It preserves the chosen arm's addressability, array extent and function designator. For a constant expression, the reducer visits only the selected token range and resumes after the closing parenthesis. A stack of range endpoints handles nested selections.

### Object pointers and `void *`

The [declarator reader](../src/records.h) preserves a qualified or unqualified `void` base until it has read the stars on each name. This lets `void *p, **q` declare two objects while `void *p, x` fails on the second one. The parser uses `None` for an absent declaration because type ID zero already means `void`.

The [type helpers](../src/core.h) implement implicit conversions through `void *` in initializers, assignments, calls and returns. The destination must preserve all qualifiers on the immediate target. For example, `int *const *` requires `const void *` because it points to a constant pointer. A `const int **` points to a mutable pointer and can convert to `void *`. Declarations of the same function still have to agree on their parameter types after removing top-level qualifiers. These rules follow [C11 §§6.3.2.3, 6.5.16.1 and 6.7.6.3](https://www.open-std.org/jtc1/sc22/wg14/www/docs/n1570.pdf).

An object pointer and a `void *` can compare equal. In a conditional expression their common type is a pointer to `void` with the combined qualifiers of the immediate targets. These conversions keep the same 64-bit address and emit no instructions. The parser rejects dereference, subscripting and arithmetic on `void *`. [C99 §6.5.8](https://www.open-std.org/jtc1/sc22/wg14/www/docs/n1256.pdf) permits relational comparison of two pointers to compatible incomplete types, including `void`. A `void **` points to an eight-byte pointer object, so incrementing it advances eight bytes.

The built-in subsets of `<stdlib.h>` and `<string.h>` include `<stddef.h>` through the regular include resolver. Each built-in has one source ID per batch and each root tracks its own `#pragma once` state. The prototypes use the [C11 library interfaces in §§7.19, 7.22.3 and 7.24](https://www.open-std.org/jtc1/sc22/wg14/www/docs/n1570.pdf) with the supported qualifiers. Allocation and byte copies are ordinary calls to libSystem.

### Explicit pointer casts

The parser keeps the cast target's pointer depth, pointee qualifiers and tag ID. Casting a pointer produces a value without a storage location or array extent. It preserves the address bits. Subsequent operations use the new type for loads, stores and pointer arithmetic. This permits byte inspection through a character pointer as described in [C11 §§6.3.2.3 and 6.5.4](https://www.open-std.org/jtc1/sc22/wg14/www/docs/n1570.pdf). Alignment, object lifetime and valid access types remain the program's responsibility.

The parser marks literal zero and a direct cast of an integer constant zero to `void *` as null pointer constants. The marker distinguishes `flag ? p : (void *)0` from a conditional whose other operand is a `void *` variable. The former preserves the type of `p` under [C11 §6.5.15](https://www.open-std.org/jtc1/sc22/wg14/www/docs/n1570.pdf). A typed null such as `(int *)0` has ordinary pointer semantics. Storing a value or reducing a comma or conditional expression clears the marker.

CMetal extends signed integers with their sign bit and unsigned integers with zeros to produce a 64-bit pointer. When the target is `void *`, the parser can test the operand with the integer constant evaluator to recognize expressions such as `(void *)(2-2)`. This test emits no instructions. The original runtime expression still executes once. A cast to `intptr_t` or `uintptr_t` preserves the address bits.

The static evaluator keeps the symbol and byte range across casts. It obtains the stride from the current pointee type, checks the distance to the appropriate boundary before multiplying and allows one-past addresses. For example, `(unsigned char *)&words[1] + 1` for four-byte words emits a relocation with a five-byte addend. An absolute pointer constant such as `(void *)-1` stores its eight bytes directly, without a relocation. Inside `sizeof`, a dereference supplies the pointee type without reading memory.

### Casts to `void`

The [C11 draft](https://www.open-std.org/jtc1/sc22/wg14/www/docs/n1570.pdf) covers discarded values in §§6.3.2.2, 6.5.4 and 6.8.3. The parser accepts a cast to `void` even when its operand is a struct or already has type `void`. The result occupies one expression slot with no storage location, array extent or null-constant marker. Both arms of a conditional may have this type. A comma expression can discard it and yield the value of the right operand.

The parser saves the start of the operand's IR and the function's address-taken flag. When the cast reduces, it scans that range for calls, assignments, updates and volatile reads. If it finds none, it rewinds the IR and restores the address flag and string counts. This removes imports for discarded reads of ordinary objects. A surrounding `sizeof` handles its own rollback, including any calls.

When the last operation is a call, `InvokeDiscard` tells the [arm64 backend](../src/arm64.h) to preserve live temporaries, pass the arguments and call the function without saving its result. An indirect result still needs a writable buffer passed in x8. The constant evaluator keeps a `void` type for checking expressions inside `sizeof` and rejects uses that require a value.

### Comma and assignment expressions

The [C11 draft](https://www.open-std.org/jtc1/sc22/wg14/www/docs/n1570.pdf) covers assignment, sequencing and constant expressions in §§6.5.16, 6.5.17 and 6.6. The parser reduces stronger operators before deciding what a comma means. An open call consumes an argument separator. A top-level initializer ends at a comma. A parenthesized group, subscript or middle operand of `?:` permits a comma expression even inside a list.

The left operand's operations stay in the IR. The right operand reuses its slot. When the comma reduces, the result loses its storage location, original array extent and literal-zero flag. For example, `sizeof(0, array)` measures a pointer. The constant evaluator marks a comma result invalid and retains its type. An unevaluated operand of `sizeof` or a skipped branch can discard the invalid flag.

Assignments associate to the right. Each pending assignment holds its destination type and location, so `x = y = value` converts to the type of `y` before assigning to `x`. A local store leaves the converted value in place. For an indirect store, `WriteKeep` replaces the address with the stored value. For structs, `CopyKeep` preserves the destination address while the copy loop advances its pointers. A standalone store or a top-level store in a discarded comma sequence can skip this extra work.

### Fixed array bounds

The [C11 draft](https://www.open-std.org/jtc1/sc22/wg14/www/docs/n1570.pdf) describes integer constant expressions in §6.6 and array declarators in §6.7.6.2. CMetal folds constant bounds before allocating storage or comparing array declarations. A pointer can refer to an array of unknown bound (`int (*)[]`). The [row table](../src/types.h) distinguishes this extent from every known count. Such a pointer is compatible with both `int (*)[2]` and `int (*)[3]`. The latter two remain incompatible with each other. The parser checks compatibility at each use and takes the complete type for conditional expressions when available. A bounded stack applies the same rule to nested callback signatures.

* The [type pass](../src/records.h) needs field offsets and typedef extents immediately. It folds their bounds with the same evaluator that handles enumerators, before the object table exists. For expressions such as `sizeof(buf) / sizeof(buf[0])`, [early name resolution](../src/objects.h) walks visible declarations in source order, skips closed scopes and infers simple array extents from initializers.
* [Header workers](../src/index.h) skip balanced bracket pairs, including subscripts in `sizeof`. A bit per parameter identifies array declarators, even in prototypes with unnamed parameters. The file's indexing worker borrows one parser scratch area to fold each bound in declaration order. It adds each parameter to scope after its declarator and checks explicit extents before merging object declarations.
* Runtime expressions in a prototype need type checking but produce no code. The indexing worker records the parameter prefix, symbol visibility and token offsets in the prototype's unused initializer slots. The first body worker checks file prototypes using the free IR after all definition ranges. The enclosing function checks each block prototype against its own live locals. This keeps the expression parser in `parseBodies` and out of `indexFunctions`, without an extra dispatch or buffer.
* The [function parser](../src/parser.h) resolves automatic and block-static bounds before introducing the new name. This allows `int N[N + 1];` to refer to an outer enumerator. The enclosing function owns each block-static symbol's extent until the barrier before initializer evaluation. Case labels and local bounds share one operator stack and evaluation loop in the Metal kernel.

The [constant evaluator](../src/constants.h) tracks signed overflow with the other arithmetic faults, so an unselected conditional arm can discard a fault. Unsigned arithmetic wraps at the operation's width. The compiler checks both halves of the final value before converting it to an element count, then compares the count to the relevant byte budget divided by the element size.

### Multidimensional and variable-length arrays

Each fixed inner dimension is a row type with an element type, an extent and a byte size. The outer extent stays with the declaration. For `int a[2][3]`, decay gives a pointer to a row of three integers. The first subscript advances 12 bytes per row and the second advances four bytes per integer. File-level row types are shared after indexing. A function worker can intern private rows while parsing local declarations. It saves local layout results used by static initializers before reusing the scratch area.

The parser evaluates [variable array bounds](https://gcc.gnu.org/onlinedocs/gcc/Variable-Length.html) once in source order. It then visits the dimensions from the innermost one out, multiplying each count by the previous byte stride. Constant products use the existing fixed row table. A runtime product occupies one saved size slot in the frame. Subscripts, pointer updates, differences and `sizeof` use that slot even if the original arguments have changed. The arm64 emitter checks both halves of a 64-bit product before using it as a size.

[C99 §6.7.7](https://landley.net/c99-tc3.html#6.7.7) assigns the evaluation of a variably modified typedef's bounds to the declaration. The ordered type pass binds the name and marks declarators whose sizes the body may need to compute. This includes identifiers that look like enum constants until a local variable or parameter hides the enumerator. The owning function resolves those declarators in source order and keeps a private map from declaration tokens to row or pointer types. Each row retains its saved byte count. Later declarations, pointer arithmetic, `sizeof` and nested aliases all use that instance. Fixed-size uses still share the normal row table.

[GNU type queries](https://gcc.gnu.org/onlinedocs/gcc/Typeof.html) share the expression parser with ordinary code. A lexer flag lets files without queries skip the extra scan. At a clause boundary the owning worker uses two words of each unresolved keyword token to link nested operands. Closing a query replaces the temporary links with its resolved type and extent. This postorder traversal leaves the expression stack free for each operand. A body owns only its own queries. The ordered file worker can borrow the file's IR range before body dispatch, so file declarations and assertions use the same rules without an extra buffer.

A fixed operand rolls back provisional instructions, stack storage, call counts and literal references. A variably modified declaration retains its bound computations. A `sizeof` involving a variable row resumes the operand in the enclosing expression stack. Calls, conditional branches and skipped operands therefore keep their evaluation order. Conditional array pointers can obtain complete bounds from different dimensions of the two arms. The parser builds only missing rows, keeping both original types unchanged.

Indexing reserves a private symbol for each block static, even when a query depends on an automatic variable. A zero stride marks the need for the enclosing worker to complete that object and validate its initializer. A multidimensional static can need rows local to the enclosing function. Its otherwise unused parameter arrays carry the element types and extents to the initializer worker. [Type query tests](../tests/type_queries.c) check nested arrays, lvalue conversions, function types, variable bounds and static objects. The Python harness compares programs with an independent calculation and checks the object bytes at all 128 chunk offsets.

A typedef and a pointer to a variable-length array each add a jump restriction with no stack allocation. The [mixed ABI test](../tests/vla_typedef.c) compares 180 shapes through nine caller and provider combinations. Another test enters a typedef repeatedly via a backward jump, checks ranks one through eight and measures a 4 GiB type without creating an object of that size.

A variable dimension in a file-scope function signature carries a wildcard until the body worker instantiates the actual row type. Only the dimension arguments and pointer cross the ABI boundary. Type comparison walks all dimensions so two unequal fixed extents still conflict even when an adjacent extent is variable. For `sizeof(T[n][m])`, the expression parser keeps the running byte count below each new bound on its regular value stack. The result needs no array allocation. For an expression operand such as `sizeof a[i++]`, the compiler retains the increment when `a[i]` is itself a variable-length array.

A cast to a pointer to a variable-length array can introduce a runtime size even in a function with no array declarations. The type pass marks the bounds for the function worker, which keeps the unfinished declarator below its current expression on the operator stack. This permits nested bounds such as `sizeof *(int (*)[width()])p`. Each count is read from its actual expression slot. The size calculation uses scratch registers so earlier arguments stay live. See the [rank sweep](../tests/compiler_cases/arrays.py) for fixed and runtime dimensions mixed through rank eight.

A declaration links to the previous live allocation. Labels and jump sites record the head of that chain. An exit restores the previous stack position only if the active allocation changes. A jump into any of these scopes is rejected, including a switch dispatch that would bypass a declaration. See [C11 §§6.5.3.4, 6.7.6.2 and 6.8.6.1](https://www.open-std.org/jtc1/sc22/wg14/www/docs/n1570.pdf) and the [mixed calling tests](../tests/dynamic_rows.c).

In these functions the generated program saves x19 for the fixed frame base and x29 for the frame record. Each allocation leaves room for outgoing arguments, aligns the stack to 16 bytes and probes it in 4 KiB steps. Nonpositive or overflowing dynamic bounds trap. Fixed locals and incoming arguments keep stable addresses as the stack pointer moves.

### Integer representation and conversions

The [integer headers](../src/integer_headers.h) supply ordinary C declarations and macros through the same include mechanism as project headers. Their type choices match Apple Clang for arm64, including `long long` for `int64_t` and `long` for `intmax_t`. Following [C11 §§5.2.4.2.1 and 7.20](https://www.open-std.org/jtc1/sc22/wg14/www/docs/n1570.pdf), the constant macros produce the promoted type of the corresponding integer. For example, `UINT16_C(65535)` has type `int`, and `UINT64_C(18446744073709551615)` pastes `ULL` before the compiler performs range checking.

The [C11 draft](https://www.open-std.org/jtc1/sc22/wg14/www/docs/n1570.pdf) gives the literal candidate lists in §6.4.4.1, integer promotions in §6.3.1.1, usual arithmetic conversions in §6.3.1.8 and preprocessing rules in §6.10.1. The [lexer](../src/lexer.h) checks each digit against the remaining range before multiplying. Tokens carry the selected type and two 32-bit words. A literal instruction stores its upper word in `pc` until lowering emits the required `movz` and `movk` instructions.

The ordered type pass resolves integer specifiers in fields and typedefs as it encounters them. The chunk workers in `resolveAliases` resolve the remaining declarations and casts. Each worker can read immutable token kinds beyond the chunk boundary, but writes the type and end index only at tokens it owns. This keeps the specifier loop out of the expression parser. Statements, returns and loop clauses also share a parser loop so Metal can inline fewer copies of the expression evaluator.

The [type helpers](../src/core.h) assign odd IDs to unsigned integers and even IDs to signed integers. `_Bool` has the lowest rank and plain `char` has its own type ID. Boolean, character and short types promote to `int`. At equal widths the higher rank wins and either unsigned operand makes the result unsigned. A signed 64-bit operand can represent every unsigned 32-bit value. For shifts, the promoted left operand alone determines the result type. Comparisons and logical operators produce `int`. The same rules govern the [constant evaluator](../src/constants.h) and generated code. Typed narrowing and widening operations select sign or zero extension at loads, stores, casts, calls and returns.

### Integer built-ins

The front end keeps signed and unsigned plain `char` separate from `signed char` and `unsigned char`. The selected plain type applies to ordinary declarations, strings and the preprocessor. The [tests](../tests/compiler_cases/integers.py) pass every byte value across the Clang ABI in both modes and switch modes inside a single worker.

The [arm64 emitter](../src/arm64.h) implements [integer bit queries](https://gcc.gnu.org/onlinedocs/gcc/Bit-Operation-Builtins.html) with `clz`, `cls` and `rbit`. For `ffs`, a zero input produces a leading-zero count equal to the register width. A conditional increment maps this case to zero and the other cases to a one-based bit position. Population count and parity share a byte count and horizontal sum using `cnt` and `addv`. The constant evaluator implements the same operations on unsigned bit patterns.

For [checked arithmetic](https://gcc.gnu.org/onlinedocs/gcc/Integer-Overflow-Builtins.html), addition and subtraction of matching 32-bit or 64-bit types can read the carry or overflow flag directly. Other cases compute both halves of the 128-bit result in x4 and x3. Multiplication uses `smulh` or `umulh` for the high half. When just one factor is signed and negative, the emitter subtracts the unsigned factor from the high half. After storing the low bytes it compares both halves to the sign or zero extension of the stored value. The test suite checks 240,000 operations across 1,000 operand and destination type combinations against Python integers and Clang.

### Floating-point values

[The numerical routines](../src/floating.h) convert decimal and hexadecimal literals and fold arithmetic with integer operations. This gives the GPU and CPU compilers the same binary16, binary32 and binary64 bit patterns without requiring Metal double arithmetic. Decimal conversion retains up to 800 significant digits and records whether any remaining digit was nonzero. That distinction matters at an exact halfway value. Rounding chooses the nearest representable value, breaking ties toward the even significand.

Virtual slots hold the raw bits of scalar values. The [arm64 emitter](#arm64-instruction-selection-and-registers) can leave a value in a floating point register between operations and across a return. Classification uses the stored exponent and fraction, including for signaling NaNs. [The numerical test](../tests/numerics.cpp) compares half a million operand pairs at each precision against native operations. Generated C programs separately test literal conversion, static initializers and calls between Clang and CMetal objects.

The binary16 representation has ten fraction bits, a bias of 15 and a two-byte load or store. The backend emits scalar half-precision instructions and direct conversions to and from single and double precision. The test compares all 65,536 input representations across compilers, including signed zeros, subnormals, infinities and NaNs. A volatile single-precision intermediate ensures that the round trip actually performs both conversions, including quieting signaling NaNs.

### Short vectors and Arm NEON

[Arm's procedure call standard](https://github.com/ARM-software/abi-aa/blob/main/aapcs64/aapcs64.rst) classifies a short vector by its total width. Two 16-byte vectors with different lanes can belong to the same homogeneous vector aggregate. The type pass interns individual types by width and lane, with contiguous unnamed fields for positional initialization. The separate ABI class groups equal-width vectors and keeps a 64-bit vector distinct from a scalar double. Fixed arguments consume v0 through v7. Results can use up to four registers. The [mixed caller test](../tests/vector_abi.c) checks both widths, spills, variadic placement and callbacks against Apple Clang.

[The header generator](../src/neon_headers.h) builds the supported families lazily. Macros specify the vector type and operation explicitly. The parser checks arity, element types, mask widths and pointers and emits the same vector operation used for C expressions. The [instruction selector](../src/arm_vectors.h) encodes the AArch64 instruction words in the Metal worker. Operations with no native 64-bit integer vector multiply use one integer multiply per lane. Comparisons reverse the two operands for less-than and less-than-or-equal so unordered floating-point inputs have the correct result.

For structure transfers the header declares a record with a single array member, `val`. The parser validates its count, layout and lane type, then checks any lane index before evaluating the pointer and vector arguments. The operation carries the count and immediate to instruction selection. Whole structures use LD2 through LD4 and ST2 through ST4, while consecutive lists use LD1 or ST1. Replicate and single-lane transfers touch only the requested elements. The selector keeps the register list consecutive in v0 through v3 and copies a multi-vector result to the same temporary storage as an aggregate call result.

The [vector tests](../tests/compiler_cases/vectors.py) compare 14,943 arithmetic and memory results with Clang at three CMetal optimization levels. A separate caller and callee cross the ABI boundary with vector records. The [libpng integration](../tests/libpng_check.py) enables Arm palette conversion and row filtering and compares the portable and NEON archives with Clang's 489 and 500 exports respectively. Generated inputs use all five scanline filters, nineteen widths and five pixel formats. A Python reader validates chunk checksums and reverses the filters before comparing 331,400 output bytes with the expected pixels.

In unoptimized code, a temporary vector uses the same 16-byte expression storage as a complex scalar. At `-O1`, adjacent stores, returns and vector consumers can take a result directly from v0 within a basic block. The allocator folds private addresses into scaled stack operands. In leaf functions it counts uses of the first 64 eight-byte slots and assigns the busiest eligible vectors to v18 through v31. Any surviving address, partial initializer or separate lane access keeps the object in memory. Volatile vectors, functions with calls and inline assembly use memory for local storage. BSL can become BIT or BIF when the destination already holds one of the data inputs.

The [FFmpeg driver](../tests/ffmpeg_neon.c) tests the upstream H.263 implementation on all 64 coefficient endpoints, 31 quantizers and five prediction modes. Its scalar reference follows the pinned kernel's 16-lane loop and single four-lane tail. With the same input and flags on Apple arm64, the first vector implementation emitted 442 instructions for the object. Forwarding and folded addresses reduced that count to 299, allocation to 240, and BIT/BIF selection to 236. These counts include the callback setup. No elapsed-time comparison is implied.

### Complex values

The low bit of a floating type selects the complex type of the same rank. Layout uses the component alignment and twice its size. [C99 sections 6.2.5, 6.3.1 and G.5.1](https://www.open-std.org/jtc1/sc22/wg14/www/docs/n1256.pdf) guide the domains and conversions. For example, subtracting a real value leaves the imaginary part untouched, conversion to a real type takes the real part, and conversion to `_Bool` tests both components.

A virtual slot for a complex value contains the address of the pair. The backend reserves 16 bytes per active pair slot in a separate part of the frame and reuses it across expressions. Paired loads and stores capture a value before subsequent side effects. A component lvalue cancels the pair read and uses the address of the selected component. The [arm64 procedure call standard](https://github.com/ARM-software/abi-aa/blob/main/aapcs64/aapcs64.rst) maps these values to homogeneous floating-point aggregates. CMetal uses [Darwin's layout](https://developer.apple.com/documentation/xcode/writing-arm64-code-for-apple-platforms) for long double and stack arguments. The [mixed-compiler test](../tests/complex.c) alternates caller and callee compilers, including variadic calls and nested aggregates.

Runtime products of two complex values and divisions by a complex denominator call [compiler-rt](https://clang.llvm.org/c_status.html) through arm64 branch relocations. A four-bit mask records which helpers survive reachability. The Mach-O writer assigns each one an undefined symbol once per object. Static expressions use integer floating-point arithmetic for both components. The evaluator reuses the two address-bound words of a constant for its imaginary part. It scales divisors before squaring and handles [exceptional components](../tests/complex_constants.c) before writing the two initializers.

### Boolean values

The [C11 draft](https://www.open-std.org/jtc1/sc22/wg14/www/docs/n1570.pdf) specifies scalar conversion to `_Bool` in §6.3.1.2 and the four `<stdbool.h>` macros in §7.18. [SourceStore](../src/sources.h) supplies the header as a shared in-memory source after searching the caller's directories. Each translation unit preprocesses it with its own macro and include state.

The [parser](../src/parser.h) emits `ToBool` for integer and pointer conversions. The [arm64 backend](../src/arm64.h) compares the full source register with zero and uses `cset` to produce 0 or 1. Boolean fields and array elements occupy one byte with byte alignment. Increment stores 1 and decrement toggles the bit. Prefix and postfix forms select the new and old values respectively.

For a symbolic address the constant evaluator tests whether the target is the null sentinel. A valid symbol can have both ID zero and offset zero. Converting its address to a Boolean produces a single byte and requires no relocation. Tests exchange Boolean fields, parameters and results with Clang across the register and stack argument boundary described in [Apple's arm64 calling conventions](https://developer.apple.com/documentation/xcode/writing-arm64-code-for-apple-platforms).

### Conditional expressions

The [C11 conditional operator rules](https://www.open-std.org/jtc1/sc22/wg14/www/docs/n1570.pdf) in §6.5.15 require a scalar test. Both branches contribute to the type, and only the selected branch executes. The runtime parser and constant evaluator share the same reduction rule. A question mark delimits the middle operand. A colon matches the nearest open question mark and waits across a subsequent question mark, giving the operator lower precedence than `||` and right associativity.

The parser consumes the condition and branches on its full width. Both arms reuse the same temporary slot. The true arm ends with a jump over the false arm. A narrow integer true arm reserves an IR slot before that jump. Once the false arm establishes the common width, the parser fills the slot with a sign or zero extension if necessary. An unused slot emits no machine code. The result loses its storage location and any array extent. Pointer operands combine qualifiers on the immediate pointee.

The constant evaluator checks both types before choosing a result. It propagates arithmetic faults from the condition and the selected arm. Symbolic addresses carry the target, current type, byte offset and byte bounds. A subscript uses a delimiter on the same expression stack, allowing a conditional index inside a conditional address. Only the selected address reaches Mach-O packing, so an unused external symbol needs no relocation and an unused string takes no space in the object.

### GNU statement expressions

The [statement parser](../src/parser.h) handles [GNU compound statements in expressions](https://gcc.gnu.org/onlinedocs/gcc/Statement-Exprs.html) without recursion. At `({`, the worker saves active values, operators and initializer frames at the far ends of their existing arrays. Short records beside pending switch cases describe the enclosing declarator and clause. Ordinary statement parsing resumes with the same live locals and a new scope. At `})`, the worker restores the pending expression and pushes its value. A final expression statement supplies the type after lvalue and array conversions. Record results get a private snapshot before the scope ends.

The [arm64 emitter](../src/arm64.h) saves live registers x8 through x14 on entry and shifts the temporary base past all suspended operands. This keeps each inner call, record copy, spilled argument and 16-byte complex or vector slot distinct from its enclosing expression. If a branch makes the exit unreachable, the [optimizer](../src/optimizer.h) retains its temporary offset for subsequent code generation. A scope marker prohibits jumping into the block. The same restoration used for jumps out of variable array scopes handles an early exit.

A fixed `sizeof` operand discards provisional instructions, string storage and source rows. The parser rejects label links into ranges it may discard. For an unevaluated operand encountered before function parsing, the constant reducer can inspect a single expression statement. Record layout also resolves fixed and incomplete pointer-to-array types directly on its index stack. Completing the two types in a conditional leaves the original declaration unchanged.

The [execution fixture](../tests/statement_expr.c) combines nested macro calls, ten-argument calls, vectors, complex and aggregate values, sparse initialization, short circuiting and control transfers. The harness checks 257 input rows against independent integer formulas and both Clang optimization levels. It also shifts 128 functions across chunk boundaries and runs 2,048 loop iterations that each allocate a large variable array. One separate case checks GCC's documented target for a `break` in a nested loop test. Apple Clang chooses the inner loop in this case.

### Loop control

The [C11 rules for iteration and jumps](https://www.open-std.org/jtc1/sc22/wg14/www/docs/n1570.pdf) in §§6.8.5 and 6.8.6 put the `do` test after the body. The [parser](../src/parser.h) records the body's first operation on entry. It waits until the entire child statement is complete, including any `else` arm, before interpreting the next `while` as the trailing test. The same control frame then enters the `DoTest` state and reuses the ordinary condition parser.

For `while` and `for`, the parser knows the destination of `continue` when it reads the body. For `do`, each pending `continue` jump temporarily stores the index of the previous one. At the end of the body the parser walks that chain and redirects each jump to the start of the test. A separate chain of `break` jumps lands after the test. A switch inside the loop handles its own breaks and passes continues to the enclosing loop.

The [arm64 emitter](../src/arm64.h) normally uses a single `cbnz` to branch back when the condition is true. It tests a W register for promoted 32-bit conditions and an X register for pointers and 64-bit integers. This preserves the truth of values such as `1UL << 32`.

### Labels and long branches

Each function has a private label table. The parser chains pending `goto` operations and resolves forward and backward references after reading the body. Labels use a separate namespace from local variables. Branch targets remain IR indices until lowering has assigned instruction positions.

If a function's code budget exceeds the reach of a conditional branch, the emitter reserves a second word. The [Arm A64 instruction set](https://documentation-service.arm.com/static/67e40f3398aa3c3b6eea6a85) gives a bit test a signed 14-bit word displacement. Compare-and-branch and flag-based conditions have 19 bits.

At `-O1` the worker visits the emitted operations in order before patching any distances. A backward target already has its final position. For a forward branch, the worker measures the original distance minus the candidate's own extra word. Removing more words between the branch and its target can only reduce that distance. This single pass keeps an extra word in a borderline case that a later iteration could shorten. It moves instructions in place, updates operation positions and relocation offsets and rebuilds the list of shared returns. The debug writer reads the resulting positions.

If the second word remains, the emitter inverts the test over a full-range `b` and patches the destination of that `b`. Both instructions preserve flags, so a switch tree can continue to use the preceding comparison. The [range tests](../tests/compiler_cases/optimization.py) execute jumps of +8,191 and −8,192 words and both jumps one word beyond that range, plus conditional branches spanning more than one MiB.

For [GNU computed goto](https://gcc.gnu.org/onlinedocs/gcc/Labels-as-Values.html) the parser chains address uses through the initializer slots at their `&&` tokens. This preserves the reference even if a later `sizeof` discards the operation. The body resolves both live expressions and block-static initializer references. Each address-taken label becomes a root of the reachability traversal and a boundary for instruction selection. An indirect jump ends its basic block. The common allocation chain at all indirect jump sites must include every possible target scope. Destinations restore the required stack position when the function contains dynamic arrays.

A local address normally takes a single PC-relative `adr`. For a potentially out-of-range operand, the emitter addresses the current PC and adds a signed byte displacement constructed in a scratch register. Static address entries retain the owner symbol and target IR index until instruction offsets are final. The [Mach-O writer](../src/macho.h) converts each address to an [unsigned arm64 relocation](https://raw.githubusercontent.com/apple-oss-distributions/cctools/main/include/mach-o/arm64/reloc.h) against the function plus its byte offset. The difference of two labels resolves to an integer with no relocation.

[Lua's alternate interpreter](https://www.lua.org/source/5.4/ljumptab.h.html) uses an array of 83 label addresses in `luaV_execute`. The [test](../tests/lua_check.py) compiles all sources in switch mode, then replaces just `lvm.o` in three further builds. Both CMetal optimization levels must produce one address relocation per opcode. The test checks bytecode interchange and runs the upstream portable suite on both interpreter paths. A [smaller interpreter](../tests/threaded.c) compares absolute dispatch with tables of signed 32- and 64-bit differences. Its stress run repeatedly jumps out of a variable-length allocation. On the local Apple Clang build at `-O0`, the indirect back edge bypassed the stack restore, so the shared comparison uses five iterations and the two CMetal builds exercise 2,048 iterations.

### Switch dispatch

Following [C11 §6.8.4.2](https://www.open-std.org/jtc1/sc22/wg14/www/docs/n1570.pdf), the parser promotes the integer selector and converts each case constant to that width. Both sorting and branching compare the resulting bit patterns as unsigned values. This gives the same equality test for signed and unsigned selectors. The constant evaluator tracks pending question marks to tell a conditional colon from the end of a label.

The selector is evaluated once in temporary zero. A jump takes it directly to a dispatch sequence after the body. The parser emits the body in source order, so control falls through to the next label without another comparison. An exit jump at the end of the body prevents reentry into dispatch. A label belongs to the closest enclosing switch, even inside a block or loop. A `break` targets the nearest switch or loop. A `continue` skips switch frames.

Case records grow down from the end of the function's IR arena while ordinary operations grow up. Nested switches save and restore the boundary. A single key occupies one slot. A GNU interval uses two slots for its inclusive endpoints, regardless of the number of keys between them. The parser first converts both endpoints to the promoted selector type. It ignores descending ranges and splits signed intervals spanning zero to keep the dispatch order unsigned.

An in-place heapsort orders endpoints by value and then token position. Equal keys or a lower endpoint followed by an unrelated label signal an overlap. The later label supplies the diagnostic. A backward pass merges contiguous keys that reach the same body, including chains of ordinary C labels. This releases space at the front of the array for the dispatch code.

The arm64 emitter compares w8 or x8 with an immediate or a value in register 15. A singleton uses `cmp` and `b.eq`. A range touching zero or the unsigned maximum only needs one bound check. For an interior range, compare against the upper bound, then use `ccmp` against the lower bound if the first comparison was unsigned lower or equal. The fallback NZCV value of 4 sets Z and clears C. Now `b.hs` takes a hit. On a miss, `b.eq` selects the upper subtree.

At `-O1` the parser also checks a table candidate before each split. It tries every gap between intervals as a cut in the unsigned key space. Subtracting the resulting base modulo the selector width turns the shortest covering arc into a zero-based index. For example, the keys −4 through 3 need eight slots. The same subtraction handles values near the 64-bit limit. The span must fit a 12-bit compare immediate and the slots must fit the remaining IR budget. With at least six intervals, the parser compares the cost of normalization, a guard, three dispatch instructions and one instruction per slot against two words per interval.

An unsigned `b.hi` takes out-of-range keys to the default or exit. [ADR](https://support.arm.com/documentation/ddi0602/2022-03/Base-Instructions/ADR--Form-PC-relative-address-) obtains the address of the first branch. An extended register add scales the low 32 bits of the checked index by four, then `br` selects a slot. Each slot contains one local `b`, so holes can jump directly to the fallback and the object needs no new relocations or embedded data. Each target stays visible to reachability and block-entry analysis. The final slot ends the block. Large functions can invert and extend the guard while every slot remains exactly one word.

Up to four endpoint slots form a linear search. A larger set splits at the middle slot, moving back one if needed to keep a pair together. A singleton pivot uses `b.hi` for its upper subtree. Each consumed pivot stores the pending branch, pivot width and upper bound while the lower subtree is emitted. This builds a balanced decision tree without recursion or an extra work stack. Misses reach `default` or the switch exit.

### Type names and ordinary identifiers

The [type pass](../src/records.h) reads typedefs in source order. Each binding records the spelling token, resolved type, optional array bound and the end of its enclosing block. File-scope aliases extend to the end of the translation unit. A hash table links each name to earlier entries in the same bucket. The [C11 draft](https://www.open-std.org/jtc1/sc22/wg14/www/docs/n1570.pdf) describes scope and identifier namespaces in sections 6.2.1 and 6.2.3, compatible typedef redeclaration in 6.7 and type definitions in 6.7.8.

The `resolveAliases` kernel looks up identifiers in parallel after the type table is complete. It records the newest matching alias in scope at each token. The parser checks whether a later parameter or live local hides that alias. For example, after `typedef int T;` the parameter in `int f(char T)` makes `sizeof(T)` inside the function equal to one. Block-scope static initializers retain this decision for the later evaluation pass. Tags and fields have separate namespaces, so `typedef struct Node Node;` and `node->Node` can coexist.

Each declarator starts with the entire aliased type. Pointer qualifiers occupy independent bits for the base and each pointer level. Fixed array aliases retain their element count through field layout, storage allocation and `sizeof`. In parameter position they decay to pointers before signatures are compared. A typedef emits no machine instructions, stack slots or Mach-O symbols.

### Enumeration constants and types

The [C11 draft](https://www.open-std.org/jtc1/sc22/wg14/www/docs/n1570.pdf) specifies the scope of enumerators in §6.2.1 and their values and types in §6.7.2.2. The type pass uses the [integer evaluator](../src/constants.h) to fold an initializer before inserting the name into the ordinary identifier table. In `enum { N = N + 1 };` inside a block, the right-hand `N` can refer to an outer constant. The pass marks the resolved use so a later chunk worker cannot accidentally bind it to the new definition. The function parser checks those uses against live local declarations.

An enumerator uses the same hash chain and scope interval as a typedef. Its entry holds two words and a constant type. The parallel name lookup preserves the original identifier length and records the binding and bits in the two token words used for numeric literals. This lets a field named `RED` coexist with an enumerator named `RED`. A visible enumerator becomes an integer literal in the IR. Static initializers and switch labels consume the same typed value directly.

Each enum type carries a unique tag index above the qualifier bits. The base type follows Apple Clang on arm64 for enumerators in the range of `int`. It starts at `unsigned int` and changes to `int` if a member is negative. With `-std=gnu99` a larger member selects `unsigned int`, `long` or `unsigned long` according to the range of the entire enum. The base selects promotion and extension rules. The tag distinguishes unrelated enum types when comparing declarations and pointers. Definitions can appear in file, block and record declarations. Use an existing type in parameter lists and `for` initializers. A forward declaration gives an enum a distinct incomplete type. Completing it fixes the integer representation of previously declared pointers, fields and callback signatures.

### Struct layout and access

[The type layout pass](../src/records.h) uses chunk flags to find `struct`, `union`, `enum` and `typedef` tokens. Each file has a tag namespace separate from its object and function names. The pass binds each tag before reading its fields, so a linked list can contain a pointer to its own node type. A field stored by value needs a complete layout at that point. The resulting type ID includes the tag index, pointer depth and qualifiers. Each subsequent worker reads the same immutable field table.

The [Arm aggregate layout rules](https://github.com/ARM-software/abi-aa/blob/main/aapcs64/aapcs64.rst#aggregates) and [Apple arm64 data sizes](https://developer.apple.com/documentation/xcode/writing-arm64-code-for-apple-platforms) determine the offsets. Round the running byte count up to each field's alignment before placing it. Arrays inherit their element alignment. Nested structs inherit their strictest member alignment. Round the final size up to the struct's alignment to obtain its array stride.

The type pass folds [C11 §6.7.5 alignment specifiers](https://www.open-std.org/jtc1/sc22/wg14/www/docs/n1570.pdf) using earlier tags, aliases and integer constants. Members and objects can request up to 16 bytes. A member increases the enclosing record's alignment. A request on a variable affects only its storage. The [GNU aligned attribute](https://gcc.gnu.org/onlinedocs/gcc/Common-Attributes.html) accepts an integer literal or defaults to 16. Over-aligned automatic scalars use the fixed object area, since a sequence of eight-byte register spill slots cannot guarantee their alignment. The frame planner aligns parameter copies, local objects and overlapping call results independently. Variable-length allocations already start at a 16-byte boundary.

| Field in declaration order | Offset | Size | Alignment |
| --- | ---: | ---: | ---: |
| `char mark` | 0 | 1 | 1 |
| `int x` | 4 | 4 | 4 |
| `char tail` | 8 | 1 | 1 |
| Complete struct | 0 | 12 | 4 |

Struct expressions keep an address. The parser adds a field's byte offset and delays loading until a scalar is selected. A whole-struct assignment copies the padded size. A parameter passed by value refers to its private copy. A struct result is a temporary whose scalar fields can be read directly.

Pointer arithmetic uses the same stride as `sizeof`. The backend uses shifted addition for strides of one, two, four and eight bytes. For other sizes it emits a multiply-add or multiply-subtract. It sign-extends signed 32-bit indices and zero-extends unsigned ones. A pointer difference uses 64-bit signed subtraction followed by a shift or signed division.

Local and static initializers share an iterative walk of braced lists. Each frame identifies the current struct or array, its byte offset and the next child. The compiler zeroes omitted elements and writes each explicit value at its field or element offset. A character array owns its bytes, while a pointer to a string needs a separate literal and a relocation.

Anonymous structs and unions have one physical field in the parent. A separate chain exposes their member names for lookup. The compiler rejects duplicate visible names when it joins the chains. Enclosing field indices let a lookup accumulate offsets and qualifiers, and let a designated initializer walk the same union and struct frames as an explicit nested initializer. Static assertions use the same constant evaluators as array bounds and consume no storage.

### Unions, bit-fields and initializer lists

The type pass holds nested record definitions on a stack and finishes the innermost layout first. A union starts each member at offset zero and rounds its largest member up to the strictest alignment. For bit-fields, the pass tracks the current bit position, allowed allocation unit and zero-width alignment boundaries. The backend performs signed or unsigned extraction and read-modify-write over the exact byte range of a selected field. Tests compare offsets, neighboring bytes and by-value calls against [Clang's record layout](https://github.com/llvm/llvm-project/blob/main/clang/lib/AST/RecordLayoutBuilder.cpp).

Packed records follow Darwin's field boundaries. The parser combines attributes before the tag and after the closing brace. A nonempty packed bit-field can cross its base type's storage unit. An unnamed zero-width separator still advances to the natural boundary. A field starting partway through a byte can touch nine bytes. The emitter holds the low eight bytes in x0 and the ninth in x4. `extr` combines them for reads and `bfxil` preserves the neighboring bits for writes. A Clang harness checks all 56 signed and unsigned nine-byte placements against inaccessible pages on each side.

The preprocessor carries a per-root alignment stack, including any state inherited from a shared header. It resolves each `#pragma pack` or macro-generated operator once. The output contains the effective bound as `_Pragma("pack(n)")` so it remains compilable with `-E`. The type pass records that bound at each struct or union keyword before resolving nested tags. The arm64 link step disables chained fixups if a packed initializer placed a pointer relocation off an eight-byte boundary. A separate link of existing objects accepts the same `-Wl,-no_fixup_chains` switch.

A [designated initializer](https://gcc.gnu.org/onlinedocs/gcc/Designated-Inits.html) updates the path through the initializer stack. The next positional element continues from the selected subobject. The same walk infers the extent of an unsized array. A byte map tracks writes to automatic storage so zero filling preserves earlier fields. The static pass drops superseded relocations, including references to symbols no longer needed after a union changes member.

A block [compound literal](https://gcc.gnu.org/onlinedocs/gcc/Compound-Literals.html) reserves an unnamed automatic object and uses the local initializer machinery. It yields a location, so expressions can take its address, select a member or index the resulting array.

A compound literal in a file-scope initializer has static storage duration. The indexer assigns it a private symbol and records the symbol ID on the opening parenthesis. The enclosing initializer can take its address, select a field, form a constant element offset or use its size. An array literal decays to a pointer in an address expression. Each literal's own worker evaluates the initializer list. To avoid overlapping writes, the indexer divides the declaration's token-sized scratch range among its nested objects, charging one token to the parent for each child. The tests link both directions with Clang and check distinct writable identities, nested relocations and the exported symbol list.

In GNU mode a terminal [range designator](https://gcc.gnu.org/onlinedocs/gcc/Designated-Inits.html) advances the current array cursor to one past the last element. For automatic storage a repeated store consumes a single evaluated value. For static storage a compact initializer records a start, a width and a repeat count. If a later designator overwrites the middle, the evaluator retains the two surviving intervals. The object writer expands the surviving copies, including one relocation per live pointer. An entirely superseded pointer contributes no import.

### Function pointers and inline definitions

The type pass interns callback signatures for typedefs, fields, arrays, parameters and casts. An indirect invocation checks that signature and follows the same argument placement and result rules as a direct call. The backend places the target in x17 and emits `blr x17`. Taking a function address uses page-relative addressing for a definition and a GOT load for an import. Static callback tables use pointer relocations.

[C99 §§6.5.2.2 and 6.7.5.3](https://www.open-std.org/jtc1/sc22/wg14/www/docs/n1256.pdf) distinguish unspecified parameter lists, fixed prototypes and prototypes ending in an ellipsis. A compatible prototype can refine an unspecified declaration if each of its parameters survives the default argument promotions unchanged. An ellipsis prevents that refinement. The type table keeps `()` separate from all prototypes because compatibility here is nontransitive. Both `int (*)(int)` and `int (*)(double)` are compatible with `int (*)()`. They are incompatible with each other. The type checker visits each nested callback pair once in a bounded worklist and prefers a known prototype in conditional expressions.

A parameter declared as a function adjusts to a function pointer. Parallel header workers record those parameter positions and skip the balanced argument lists. The ordered index pass interns each signature before checking array bounds or merging declarations, so only one worker updates each file's type table.

An identifier-list definition such as `int f(n, x) float x; int n; { ... }` contains semicolons inside the header. The parallel pass records candidate starts, including candidates following those semicolons. Once the ordered worker has a valid definition, it skips all remaining starts through the opening brace. A false candidate at the beginning of a chunk cannot suppress the following declarations.

The first list of names retains the mapping from declaration order to ABI slot and any narrower local types. The symbol advertises the promoted types for compatibility and register placement. The body parser visits the declarations in source order, applies entry conversions using normal assignment operations and resolves array bounds against the already declared parameters. This keeps the ABI order independent of the declaration order. The [fixture](../tests/identifier_parameters.c) tests separate compilation, reordered declarations, mixed register classes and stack arguments.

For an old-style `_Bool` parameter, [C99 §§6.9.1p10 and 6.3.1.2](https://www.open-std.org/jtc1/sc22/wg14/www/docs/n1256.pdf) specify conversion as if by assignment, so a promoted 256 becomes 1. In this case the tested Apple Clang build emits a truncation to the low bit. The regression uses an explicit assignment as its comparison.

The index pass merges [C99 inline declarations](https://gcc.gnu.org/onlinedocs/gcc/Inline.html) before deciding which definitions to emit. A file-private `static inline` function has internal linkage. If every file-scope declaration of an external function uses `inline` without `extern`, the parser still checks the body and a call refers to the external definition. A matching `extern` or non-inline declaration makes the body the external definition. Direct calls to private helpers can be inlined at `-O1`. Calls to externally visible functions retain their linkage.

### Static storage

The [index pass](../src/index.h) merges file-scope declarations by name. An initialized definition supersedes a tentative one, and either supersedes an import. Incompatible types, inconsistent linkage and repeated initialized definitions produce diagnostics. Tentative objects receive storage in this translation unit. For a block-scope `extern`, the linker symbol can be shared while the parser limits name visibility and array bounds to the declaring scope. The file-scope extent stays separate from the merged linker symbol's extent. Code and data use the same symbol IDs, so a variable and a function cannot silently share a name.

Each block-scope static gets its own symbol outside the file-level lookup table. The index pass associates each symbol with the enclosing function and stores its ID on the `static` token for the first object and on the preceding comma for each subsequent object. The parser records which names the initializer sees while the local scope is available. An automatic variable can provide a size to `sizeof` but cannot be a relocation target. The later `initializeObjects` pass uses those bindings and the [integer evaluator](../src/constants.h) shared with `#if`. It keeps both halves of 64-bit values and converts the final result to the destination type before packing the object. Separating evaluation from the function parser also keeps the parser kernel within the Metal translator's control-flow limits.

Initializer records are indexed by token offset. Name bindings at identifier positions are read in order, then compacted into entries starting at each declarator's name. Each entry holds a value, an optional relocation target, a byte offset and a width. Each element needs at least one token so the output stays behind the input cursor. A buffer barrier separates the passes. The layout pass checks diagnostics before consuming these records.

Designators can revisit earlier fields, including parts of a prior range, string or pointer initializer. A gap in the sorted records keeps the current write position close to the next insertion. The gap grows only into consumed token slots, leaving future name bindings intact. Each replacement examines overlapping entries and preserves unaffected portions, including their relocation targets. The pass closes the gap once at the end of each object. A regression test writes a 16,384-element table in interleaved runs.

An instrumented CPU pass on FFmpeg 7.1's `twinvqdec.c` counted 77,856 entries in its largest initializer. Keeping a gap reduced record moves from 605,212,672 to 303,104 and eliminated 606,018,304 visits to check possible overrides for that initializer. Both versions emitted identical 176,040-byte objects. These counts describe the work for that input only.

The [object writer](../src/macho.h) assigns eight-byte-aligned ranges in four standard sections and any requested custom sections. The Mach-O segment's virtual size includes zero-filled storage, and its file size ends just before that section. The [Mach-O section definitions](https://github.com/apple-oss-distributions/xnu/blob/main/EXTERNAL_HEADERS/mach-o/loader.h) specify the zero-fill flag and section fields.

| Section | Contents |
| --- | --- |
| `__TEXT,__text` | ARM64 machine code |
| `__TEXT,__const` | Nonvolatile constant objects without relocations, then string literals |
| `__DATA,__data` | Initialized writable values and objects requiring pointer relocations |
| `__DATA,__bss` | Mutable objects with zero initial values, including tentative definitions |

### Thread-local storage

The indexer keeps a thread-local flag on the symbol and checks that file and block declarations agree. Static initializers can point at ordinary storage, functions and string literals. A reference to the current thread's address needs code. The parser emits a separate address operation, so taking the address, reading a scalar and indexing an array all use the same lookup. An unevaluated expression such as `sizeof counter` emits no lookup.

The [Mach-O writer](../src/macho.h) assigns each definition two locations. Its link name denotes a 24-byte descriptor in `__DATA,__thread_vars`. A private label denotes the initial bytes in `__thread_data` or the zeroes in `__thread_bss`. The descriptor uses two unsigned pointer relocations for `__tlv_bootstrap` and the template, with a zero key between them. The template can have its own relocations. Each packing worker owns a disjoint pair of descriptor relocations in descending address order. An imported declaration alone creates no descriptor or bootstrap reference. See the [Darwin section types and descriptor layout](https://github.com/apple-oss-distributions/xnu/blob/main/EXTERNAL_HEADERS/mach-o/loader.h).

For both local and imported variables the [arm64 backend](../src/arm64.h) emits an `adrp` and a load into x0 with the [TLVP page and offset relocations](https://github.com/apple-oss-distributions/xnu/blob/main/EXTERNAL_HEADERS/mach-o/arm64/reloc.h). It loads the thunk from the descriptor and calls through x17. The address comes back in x0. The [Darwin TLV calling convention](https://github.com/llvm/llvm-project/blob/main/llvm/lib/Target/AArch64/AArch64CallingConvention.td) preserves the compiler's x8 through x15 expression registers. The optimizer counts each surviving lookup as a call so even an otherwise leaf function saves the link register.

### C11 threads on Darwin

The [threads header](../src/thread_headers.h) implements the interfaces in [C11 §7.26](https://www.open-std.org/jtc1/sc22/wg14/www/docs/n1570.pdf) using [Darwin pthreads](https://github.com/apple-oss-distributions/libpthread/blob/main/include/pthread/pthread.h). A small allocated record carries the callback and its argument. The new thread frees this record before invoking the callback. An integer result passes through a pointer-sized signed value, including when the worker calls `thrd_exit`. Keys, destructor iterations and one-time initialization use the native facilities directly.

Plain and recursive locks use native mutexes. For a timed lock, a separate internal mutex protects the owner and recursion depth. Other threads block in a condition wait with an optional absolute deadline. The last unlock wakes one contender. If the selected waiter times out while the lock becomes available, it signals another waiter. A user condition wait clears ownership and enters the wait under the same internal mutex, then reacquires the user lock even on timeout. This avoids polling and closes the window between releasing ownership and going to sleep.

[The tests](../tests/threads.c) use synchronization events to check contention. They use past deadlines for expiry, independent of scheduling delays. The suite also compiles the same adapters with Clang over Apple's SDK declarations, then exchanges locks, keys, condition variables, once flags and callbacks across translation units in all four compiler pairings. This checks the ABI of the adapters. There is no separate C11 thread library supplied by the tested SDK.

### Mach-O attributes

The [attribute parser](../src/attributes.h) merges declarations before resolving alias targets and assigning custom sections. Each alias needs a compatible definition in the current translation unit. A bounded walk detects cycles and flattens forward chains. Each alias gets its own symbol table entry at its target's section and address, with no extra body or trampoline.

A [declarator assembler label](https://gcc.gnu.org/onlinedocs/gcc/Asm-Labels.html) supplies the exact linker spelling, including any leading underscore. C name lookup, function-name strings and debug names retain the source identifier. The symbol writer uses the label for both imports and definitions, and rejects conflicting labels. Darwin's `realpath` binding uses this mechanism.

If a file defines a static object with 16-byte alignment, the writer aligns the file payload, storage sections, data objects and the virtual address of zero-fill storage to 16. It clears gaps between load commands and payload, between named sections and after debug bytes. The load-command size excludes padding before the first section.

The layout pass can add 32 sections before the zero-fill range. Each has a segment, a 16-byte section name, a separate cursor and a relocation range. Single-name sections choose a segment from the entity's type and mutability. Explicit pairs must put code in `__TEXT` and writable objects in `__DATA`. Both the size and alignment of each emitted section contribute to the disjoint file ranges used by the packing workers.

For annotated units, `MH_SUBSECTIONS_VIA_SYMBOLS` allows the linker to discard unrelated symbols separately. The [symbol flags](https://github.com/apple-oss-distributions/xnu/blob/main/EXTERNAL_HEADERS/mach-o/nlist.h) include `N_NO_DEAD_STRIP` for retained definitions and `N_WEAK_DEF` or `N_WEAK_REF` according to linkage. Weak data references go through the global offset table so a strong replacement can interpose even within the defining file. If a weak definition and a weak alias share an address, the object includes a private non-weak label for the implementation. Without it the linker could replace both names when one has a strong definition. A weak import can still require a provider at static link time.

[Symbol visibility](https://developer.apple.com/library/archive/documentation/DeveloperTools/Conceptual/DynamicLibraries/100-Articles/DynamicLibraryDesignGuidelines.html) is independent of C linkage. A hidden definition still participates in cross-object resolution. The packer adds `N_PEXT` to the external symbol and the final linker removes it from the export list. Only an explicit hidden declaration allows a direct page-relative reference to imported data. An unqualified external declaration still uses the global offset table under `-fvisibility=hidden`.

The [gpucc kernel-feature check](../tests/reference.py) inspects the alias address, three named sections, the callback relocation to `_init_fn` and the absence of an unreachable assertion call. It then links the object with dead stripping, runs it, links again with a Clang-built strong definition and checks both outputs. The self-contained [object tests](../tests/compiler_cases/objects.py) also decode the Mach-O tables directly and exercise all 32 custom section slots.

### Arm64 assembly

The statement parser evaluates [extended assembly](https://gcc.gnu.org/onlinedocs/gcc/Extended-Asm.html) inputs and output addresses through its ordinary expression machinery. It records matching constraints, early clobbers, memory operands, immediates and explicitly unavailable registers before assigning registers. Read/write operands retain both their input and output roles. An [`asm goto`](https://clang.llvm.org/docs/LanguageExtensions.html#asm-goto-with-output-constraints) exposes a control-flow edge for each destination. The usual label resolution checks those edges for forbidden jumps into VLA scopes. Named and numeric references share the same label list, including the hidden input slots of read/write operands.

The [assembler](../src/assembler.h) decodes a bounded template, resolves local labels, checks the encodable register widths and immediates, and emits instruction words in the function's IR. It shares [instruction fields](../src/arm_fields.h) with the selector. The allocator respects [Apple's reserved registers](https://developer.apple.com/documentation/xcode/writing-arm64-code-for-apple-platforms), spills live values across clobbers and handles the link register at calls. A call to a C symbol records the same reachability edge and branch relocation as a direct C call. A file-scope block participates in symbol binding after the index pass has read all prototypes.

The tests compare encodings with the Apple assembler and run calls in both directions across the Clang boundary. The [CABAC test](../tests/ffmpeg_cabac.c) enables FFmpeg's original AArch64 inline decoder in a separate translation unit. The portable decoder supplies the expected sequence of decisions, state changes and input positions, including the end of the buffer.

### Image initialization

A [constructor or destructor](https://clang.llvm.org/docs/AttributeReference.html#constructor-destructor) keeps its definition live through optimization. The file worker builds a `__DATA,__mod_init_func` section with one eight-byte pointer and one `ARM64_RELOC_UNSIGNED` relocation per entry. Sorting uses the section's own storage as a heap. Keys encode priority, registration kind and symbol ID. Ties compare the start of the function body, so an earlier prototype cannot change the order. At a given priority, constructor pointers precede destructor registrations.

Each destructor gets a six-instruction arm64 routine immediately after the body, with a distinct private label. It passes the function, a null argument and the current image's `__dso_handle` to `__cxa_atexit` using a tail branch. This permits per-image cleanup at `dlclose` and reverses registration order at normal exit. The generated routine has its own relocations and falls outside the source function's DWARF range. No host assembly step is involved.

The [driver](../src/outputs.h) supplies the published install name to Apple's linker explicitly so that moving staged results never leaves a temporary directory in `LC_ID_DYLIB`. The [link tests](../tests/compiler_cases/darwin.py) move an entire directory of clients and libraries, mix Clang and CMetal, check hidden symbols and compare startup and shutdown order through dead stripping and unloading. The [zlib integration](../tests/zlib_check.py) additionally tests a shared library from each compiler against all four drivers from both.

### Integer optimization at `-O2`

The [value pass](../src/values.h) runs after parsing and before the file-level reachability walk. It uses the same function grid as parsing. Each worker borrows the untouched instruction slice for its function. One word per local identifies the last qualifying store and one word per temporary identifies its literal producer. A lower bound on those indices lets one branch invalidate all earlier facts. The compiler leaves volatile, address-taken and dynamically allocated slots out of this analysis even when a different scope reuses a slot.

The forward walk folds only integer operations using the existing [constant evaluator](../src/constants.h). A store can supply a later load of the same width in that block. Arithmetic faults leave the original operation intact. The reverse walk drops a store if another store overwrites it before any read, the block returns without reading it, or no read exists anywhere in the function. Unknown control-flow edges keep potentially read values live. Removing a store leaves calls and observable memory reads intact.

Reachability removes dead arms of constant tests. A backwards walk bypasses jumps over empty slots and can replace a jump to a return with that return. If this changes the graph the worker runs one more value pass and rebuilds its list of referenced symbols. Empty operations preserve IR indices for jump tables, computed labels and source locations. Earlier optimization levels skip the additional dispatch entirely.

### Whole program optimization at `-O3`

The [loop layout pass](../src/optimizer.h) uses the exit test recorded on a loop’s closing jump. For a `for` loop the parser visits the step before the body. The optimizer moves the step after the body, then rotates the test of a `for` or `while` to the bottom. A jump on entry checks the condition before the first iteration. A conditional back edge is enough for each subsequent iteration. A loop with no condition retains an unconditional back edge.

Two index arrays in the unfilled code buffer represent the order of operations. Splicing the inner ranges first takes constant work per loop. The worker then maps all branch destinations, including switch slots, and applies the permutation in place. A `continue` still reaches the step of a `for` or the test of a `while`. Debug rows and addressable labels have external references to the old indices. Their functions keep the original layout. Standalone assembly bodies also skip this pass.

When linking an executable from C sources, an eligible external definition can supply the same kind of inline sequence as a private helper. For multiple files the [driver](../src/whole_program.h) connects the units in two stages.

1. Compile each source with its own preprocessing, type environment, static names and linkage. The [completed file view](../src/compiled_file.h) checks the identifiers, branch relocations and instruction words in that result. Record the target and caller declaration IDs for each direct call and copy small leaf bodies while the IR buffer still belongs to this batch. Save the object, its optional report and the expanded text of possible callers.
2. Resolve unique providers by name and exact return and parameter types. Follow a wrapper only if it emits a single direct tail branch and both signatures match. A missing target, ambiguous definition, mismatched type or cycle ends the search. Sort the eligible calls by target and caller. This keeps a wrapper’s single jump intact even if another function in the same file inlines its target. Append the directory and a copy of each imported sequence after the working IR in a new batch. Recompile only files with eligible calls, preserving input order for reports and the linker. All source text comes from the first pass.

Eligible signatures have up to four fixed parameters and a nonvoid result. Integer and real types and pointers to elementary types carry their own representations. Types with file-specific identities, callbacks, records, variable strides and variadic or old-style declarations stay separate. Weak linkage, aliases, explicit assembler names and function attributes such as `noinline` exclude a definition. The file walk only substitutes direct calls. Taking a function’s address still refers to the actual function.

For ordinary `-O3` builds, the optimizer retains up to eight operations before target selection in an inline sequence. If the caller has room, the lowering worker expands the sequences backwards into its own IR slice, fixes branch indices and runs the value pass again. Constants can now flow from the arguments into the result and remove dead branches. A helper that becomes a leaf after local inlining can supply a summary to another file. A pinned or full IR slice keeps the compact representation. A call that exceeds the temporary budget stays a call.

With `--verify` both implementations must agree on the summaries, including the copied operations. Each optimized object is checked again against a serial compilation of that source with the same imports. A capacity error during optional expansion retains the first object. An unexpected compiler diagnostic or a verifier mismatch fails the request. The output is a normal executable. This optimization needs no extra object format, linker plugin or installed CMetal runtime.

### Arm64 instruction selection and registers

The [optimizer](../src/optimizer.h) begins at the end of the function's parse pass. At every optimization level it folds literal tests away from branch targets, then uses the unfilled instruction buffer as a work list for reachability. It follows jumps, switch edges and fallthrough from the entry instruction. A label can be live in the middle of a disabled block. Each instruction enters the list at most once. Only live instructions contribute calls, string data and imports.

The parser reuses the work list to record reachable direct calls and global addresses. After the static initializer pass, one worker per file starts with the public definitions, explicitly retained symbols and declarations with a custom section. At `-O1` and above it follows the recorded references, live initializer targets and aliases. A queue inside the unfilled object buffer visits each definition at most once, including mutually recursive functions and cyclic data structures. Only these definitions need arm64 code, storage or imports. At `-O0` it keeps every definition. Both paths check all parser and initializer diagnostics before lowering.

The same file walk can replace direct calls to small private leaf functions. The parser of each candidate prepares an immutable copy in its unused IR space. Candidates have fixed scalar or pointer parameters, no references or calls and a straight-line expression. The pass accepts up to four parameters and 16 live input operations before the return. The compact form at `-O1` and `-O2` allows up to six operations after instruction selection. It excludes volatile loads and functions with explicit retention, section, label or `noinline` attributes. Each argument has already been evaluated and converted exactly once. The inliner treats both operand slots as consumed by a binary operation. In `x + y + y`, register selection can bypass the producer of the first `y` and leave its slot uninitialized. When a later reference needs a consumed argument, the expansion computes above all argument slots and moves the final value back. A site that cannot fit the temporary limit keeps its call.

A single operation can replace a call directly. Longer sequences use one IR entry with an offset into the immutable copy. Each lowering worker rebases its own temporary slots. The original private body can be lowered at the same time when a function pointer, an alias or a remaining call needs it. Compact sequences preserve branch indices. The caller's frame can shrink when the final call disappears. `-fno-inline` disables this transformation at all optimization levels.

At `-O1` the lowering worker also selects instructions using adjacent operands. It marks every branch destination before modifying the IR. It leaves eliminated instructions in place as zero-length operations, so the same IR indices still resolve to valid program counters. A comparison used only by a test can set the flags directly for a conditional branch. The jump on the left of `&&` or `||` carries a live boolean on one edge, so it keeps its result. The condition codes for unordered floating-point comparisons make only `!=` true.

The backend forwards one scalar floating point result in v16 across a matching arithmetic operation, comparison or conversion. It can pass a simple load, literal or independent temporary copy in the other operand. A branch entry clears that opportunity. If the right operand already occupies v16, the left uses a different register. This preserves subtraction, division and comparison order as well as NaN propagation. Each arithmetic operation keeps its original precision and rounding point.

An optimized function with up to eight scalar arguments can use register locals when its addresses, calls and stack requirements permit. The [prologue](../src/arm64.h) assigns the incoming integer arguments in reverse order so an early move cannot destroy a later source. For a straight-line expression without writes or calls, each floating point parameter can stay in its original v0 through v7 register. The final result can go directly to v0. On Darwin, `long double` and `double` share the same register representation, including across casts between the two types. For example, `double f(double x, double y, double z) { return x - y*z; }` lowers to `fmul`, `fsub` and `ret`. The emitter can still use the original virtual slots for spills and other expressions.

A one-bit AND can feed `tbz` or `tbnz` when the jump consumes the masked result. The optimizer checks the complete integer mask because a one-bit run in a logical immediate may repeat across the word. A signed comparison against zero can test the sign bit directly. The lowering worker skips eliminated operations within the same basic block and keeps any register chosen for the original input. It preserves the value for short-circuit edges that still need it.

The worker selects add and subtract immediates, constant shifts, scaled load offsets and shifts or masks for eligible power-of-two arithmetic. An integer factor of `1 + 2^k` or `1 - 2^k` can use a shifted register add or subtract with the same source in both operands. The selection checks the factor modulo its operand width. It recognizes logical immediates by finding a rotated contiguous run of ones in the shortest repeating element. See [LLVM's AArch64 addressing modes](https://github.com/llvm/llvm-project/blob/main/llvm/lib/Target/AArch64/MCTargetDesc/AArch64AddressingModes.h). For other integer constants it can start with `movz` or `movn` and patch individual 16-bit fields with `movk`.

After inlining and tail call selection, the worker counts local accesses in its unused instruction space. When x0 through x7 can hold the first eight slots, the allocator skips those slots and still considers the rest. It assigns up to eight frequently accessed scalar slots to x20–x27. This lets a loop retain hot variables in registers even when inlining removes the last call. A byte per register identifies the chosen slot among 192 possible locals. Six words track volatile slots across scopes. The original stack slots hold the caller's registers until a shared return sequence or tail exit restores them. The allocator excludes address-taken slots, volatile objects, incoming records and dynamic array bases. A second walk substitutes registers directly into adjacent instructions within a basic block, including scalar returns to x0. `-O0` bypasses this optimization and keeps the baseline virtual slot layout.

A reverse walk estimates how often each slot is used. The closing branch of a `while` or `for` identifies the start of its condition, including the step in a `for` loop. A backward condition identifies a `do` loop or a rotated loop at `-O3`. If constant folding keeps an unconditional back edge, it also keeps the loop marker. Other backward jumps, including dispatch to switch cases, do not raise the weight. Each access scores 1, 4, 16 or 64 depending on nesting. These weights are a heuristic. The walk counts coincident loop headers in the unused high bits of the opcode and clears them as it goes.

Adjacent chosen slots can save two registers with one [STP instruction](https://support.arm.com/documentation/dui0801/l/A64-Data-Transfer-Instructions/STP--A64-?lang=en) and restore them with one LDP. The offset includes outgoing arguments and must fit the signed seven-bit field in units of eight bytes. Slots separated by an ordinary local or starting above 504 bytes keep individual stores and loads. A pressure test inspects the backward branches of four loops for stack traffic and checks the save and restore encodings with and without outgoing arguments. A separate [register test](../tests/compiler_cases/frames.py) keeps sixteen values live in a loop. An assembly caller checks x19 through x28 after an early return, a normal return and a tail branch to Clang code.

A fixed list of up to eight integer or pointer arguments maps directly to x0 through x7. Within a basic block, the emitter walks back through consecutive argument producers from the call and assigns their destinations directly. It stops at a gap, another call or a thread-local lookup. A count in the call's unused input field tells the emitter which arguments already occupy their final registers. A nested call may produce one of those values, but no earlier argument can rely on a caller-saved register surviving that call. Floating-point, aggregate, variadic and unprototyped parameter lists still use the general placement routine.

An immediate return after a call can leave its result in x0, x0/x1 or v0 through v3. This also covers homogeneous floating-point aggregates larger than 16 bytes. An indirect result still uses a separate buffer. Intervening conversions and branch targets prevent forwarding. A scalar call result assigned to a register local can go directly into that register.

The tests execute all 1,302 distinct 32-bit and 5,334 distinct 64-bit logical immediates. A separate arm64 assembly caller checks x19–x28 after early exits, stack allocation and calls into Clang. The tests also check disassembly, variable-width shifts, NaNs and joins in conditional expressions.

#### Arm64 tail calls

A [tail call](https://github.com/ARM-software/abi-aa/blob/main/aapcs64/aapcs64.rst) can return to the original caller through its link register. The emitter at `-O1` looks for a call immediately before a return with no intervening conversion. It also considers fallthrough at the end of a `void` function. A return reached by another branch must remain available to that path. The compiler excludes functions with addressable automatic storage, variable dimensions, variadic incoming arguments or aggregate parameters. A struct result from another call can provide a pointer into expression scratch, so those functions also keep ordinary calls. The callee must have a fixed parameter list, at most eight scalar integer or pointer arguments and at most eight scalar floating-point arguments, with no indirect result buffer.

The emitter prepares arguments and an optional x17 function pointer before restoring the saved registers, stack pointer and link register. It transfers control with `br x17` for indirect calls and `b` with an [ARM64_RELOC_BRANCH26 relocation](https://github.com/apple-oss-distributions/xnu/blob/main/EXTERNAL_HEADERS/mach-o/arm64/reloc.h) for direct calls. Paths to the same target can share the restoration instructions. An implicit return can become a local jump in the last IR slot. Displacement calculation uses the end of the emitted IR as the boundary for that slot, even when an ordinary shared epilogue follows.

When every call is a tail call the function can often keep x30 intact and skip the frame record. Arguments can remain in x0 through x7. The backwards operand walk tracks later reads of those registers, including those already absorbed into arithmetic. A permutation such as `return f(y,x);` needs a temporary to preserve the original x before writing x0. The tests exercise shuffled and repeated operands, three million direct and indirect recursive transfers, a merged debug object, and shared exits spanning long conditional branches.

The `--stats` tail count is the number of transformed call sites, including calls that converge on one shared branch. Use `-fno-optimize-sibling-calls` to preserve the non-inlined caller for debugging. `-O0` disables this transformation even with `-foptimize-sibling-calls`.

#### Checking code size under load

The following comparison used the CPU implementation of the shared passes with `-O1 -fno-inline` and `-O1 -finline`. It counted the `__TEXT,__text` section of each arm64 object. This measures the initial leaf inliner on the pinned sources in the [integration suite](testing.md#test-real-c-projects). The zlib set has 15 sources, Lua includes both command-line tools, SQLite uses the amalgamation and Zstandard includes the common, compression, decompression, dictionary and deprecated C files. The measurement excludes test harnesses.

| Project | Objects | Calls inlined | Code bytes before | Code bytes after |
| --- | ---: | ---: | ---: | ---: |
| zlib 1.3.1 | 15 | 0 | 92,864 | 92,864 |
| Lua 5.4.7 | 34 | 10 | 342,900 | 342,748 |
| SQLite 3.47.2 | 1 | 264 | 1,132,136 | 1,128,152 |
| Zstandard 1.5.6 | 32 | 553 | 481,008 | 474,624 |

Twenty-seven objects had smaller code sections and 55 were unchanged. All 82 objects built with `-fno-inline` matched the pre-inliner compiler byte for byte. These results establish code size only. Use `--stats` to compare the same flags on other inputs. The [regressions](../tests/compiler_cases/calls_codegen.py) compare generated mixed-width expressions with Clang and check [named helpers](../tests/inline_calls.c) for preserved side effects, address-taken copies and direct calls.

A separate switch dispatch comparison used the same 82 inputs with the inliner already enabled. Coalescing labels that lead to the same target and emitting interval checks reduced instruction bytes by 748 in Lua, 1,336 in SQLite and 640 in Zstandard. Nineteen objects shrank and the remaining 63, including every zlib object, were unchanged in code size.

The [dense switch comparison](../tests/code_size.py) initially built the same projects twice with `-O1`, inlining and interval coalescing enabled and toggled only `-fjump-tables`. The script reads arm64 Mach-O code sections, counts the dispatch sequences and checks the control build. The numbers describe static code size. They do not predict running time.

| Project | Objects | Tree bytes | Table-enabled bytes | Smaller objects | Tables |
| --- | ---: | ---: | ---: | ---: | ---: |
| zlib 1.3.1 | 15 | 92,864 | 92,576 | 1 | 1 |
| Lua 5.4.7 | 34 | 341,992 | 340,412 | 7 | 9 |
| SQLite 3.47.2 | 1 | 1,126,504 | 1,122,396 | 1 | 20 |
| Zstandard 1.5.6 | 32 | 473,496 | 473,368 | 6 | 8 |

The 38 tables saved 6,104 bytes across 15 objects. Sixty-seven objects kept their original code sizes. On the synthetic side, 9,001 probes exercise tables spanning the signed and unsigned boundaries, grouped labels, side effects, fallthrough, misses with and without a default, a 4,096-slot table in a function with long branches and a 4,097-key tree with two tables.

A later comparison enabled bit tests and branch shortening. Both builds used `-O1`, including jump tables. To repeat the comparison with a saved earlier executable, run `python3 -B tests/code_size.py --cpu --baseline /path/to/earlier/cmetal`. The baseline uses the CPU passes, so it can run even when its Metal binary archive differs. The current compiler can also run with `--verify`.

| Project | Objects | Previous bytes | With shorter branches | Bytes saved |
| --- | ---: | ---: | ---: | ---: |
| zlib 1.3.1 | 15 | 92,576 | 92,388 | 188 |
| Lua 5.4.7 | 34 | 340,412 | 339,192 | 1,220 |
| SQLite 3.47.2 | 1 | 1,122,396 | 1,118,540 | 3,856 |
| Zstandard 1.5.6 | 32 | 473,368 | 473,172 | 196 |
| Total | 82 | 2,028,752 | 2,023,292 | 5,460 |

Thirty-six objects shrank. The other 46 kept their previous code sizes. The instruction counts exclude other sections, symbols and relocations.

The following comparison started from the shorter-branch build above. Both builds enabled `-O1` and used the same inputs. Changes included paired saves and restores, loop weighting and forwarding of arguments and results.

| Project | Objects | Previous bytes | With register changes | Bytes saved |
| --- | ---: | ---: | ---: | ---: |
| zlib 1.3.1 | 15 | 92,388 | 88,072 | 4,316 |
| Lua 5.4.7 | 34 | 339,192 | 295,492 | 43,700 |
| SQLite 3.47.2 | 1 | 1,118,540 | 992,240 | 126,300 |
| Zstandard 1.5.6 | 32 | 473,172 | 424,332 | 48,840 |
| Total | 82 | 2,023,292 | 1,800,136 | 223,156 |

Seventy-five objects shrank and seven were unchanged. Paired saves alone removed 28,480 bytes. Adding the loop heuristic cost 3,828 bytes but removed all repeated stack accesses in the four pressure-test loops. Forwarding results saved another 24,464 bytes, and computing arguments in place saved 174,040 bytes. The effects are incremental and depend on that order.

The next comparison used `python3 -B tests/code_size.py --cpu --tail-calls`. This changes only sibling call optimization at `-O1`.

| Project | Objects | Before | With tail calls | Bytes saved | Tail call sites |
| --- | ---: | ---: | ---: | ---: | ---: |
| zlib 1.3.1 | 15 | 88,072 | 87,480 | 592 | 23 |
| Lua 5.4.7 | 34 | 295,492 | 292,136 | 3,356 | 267 |
| SQLite 3.47.2 | 1 | 992,240 | 981,388 | 10,852 | 559 |
| Zstandard 1.5.6 | 32 | 424,332 | 406,936 | 17,396 | 588 |
| Total | 82 | 1,800,136 | 1,767,940 | 32,196 | 1,437 |

Fifty-nine objects shrank, thirteen kept the same code size and ten grew. Functions with both tail and ordinary returns may need more than one sequence to restore the frame.

The `--levels` comparison measures `__text` in separately compiled objects at each adjacent pair of optimization levels. These files use `-c`, so any difference at `-O3` comes from local optimization. Folds include both integer operations evaluated and local loads replaced by literals. The store count tracks writes eliminated from local slots. Both counters cover emitted functions.

| Project | Objects | `-O1` bytes | `-O2` bytes | `-O3` bytes | `-O3` folds | `-O3` stores removed |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| zlib 1.3.1 | 15 | 87,380 | 84,448 | 84,040 | 961 | 0 |
| Lua 5.4.7 | 34 | 291,988 | 261,196 | 259,628 | 6,077 | 7 |
| SQLite 3.47.2 | 1 | 980,876 | 959,192 | 950,616 | 6,515 | 30 |
| Zstandard 1.5.6 | 32 | 406,468 | 392,716 | 383,440 | 4,084 | 31 |
| Total | 82 | 1,766,712 | 1,697,552 | 1,677,724 | 17,637 | 68 |

From `-O1` to `-O2`, 74 objects shrank and eight stayed the same size. From `-O2` to `-O3`, 61 shrank and 21 stayed the same. None grew in this sample. Run `python3 -B tests/code_size.py --cpu --levels` or substitute `--verify` for `--cpu`. The [separate two-file example](guide.md#inline-across-source-files) shows a change that requires linking the sources together.

### Source-level debugging

The [input index](../src/source_index.h) records line starts once per source buffer. Each root numbers its main file first, followed by the files it visited in preprocessing order. A separate ordering by raw buffer offset supports binary search. This keeps debug objects stable if other roots in the batch load the same headers in a different order.

When debugging is enabled, the parser records pairs of IR indices and source positions in a separate buffer. Optimization preserves the index of each IR operation, including operations reduced to no-ops. After register assignment and branch expansion, the optional `mapDebugLines` kernel reads their final word offsets, removes empty intervals and follows the preprocessor's byte origins back to physical files. It sizes the [DWARF v4](https://dwarfstd.org/doc/DWARF4.pdf) line programs with the same encoder that writes their bytes.

The [Mach-O writer](../src/macho.h) places four `S_ATTR_DEBUG` sections before zero-fill storage. The [DWARF encoder](../src/dwarf.h) emits one compilation unit, a range for each nonempty code section and a separate line sequence and subprogram entry for each surviving body. Each address uses a local, eight-byte `ARM64_RELOC_UNSIGNED` relocation. The file worker reserves disjoint byte ranges and descending relocation slots, then each symbol worker writes its own contribution. Aliases share the definition's code. A file without emitted instructions has no debug sections.

For each accepted inline call, the caller stores two source marks at the opposite end of its statement interval. The two parentheses supply the required token slots. After lowering, the next IR operation delimits the range. The line encoder interleaves these ranges and statement rows in PC order, restoring the caller for any remaining instructions and omitting zero-length ranges. The file walk reserves one abstract origin per inlined leaf. Each `DW_TAG_inlined_subroutine` records its own relocated address, length and call location, and a retained out-of-line copy refers to the same origin. This follows [DWARF v4 §3.3.8](https://dwarfstd.org/doc/DWARF4.pdf).

When linking, [dsymutil](https://llvm.org/docs/CommandGuide/dsymutil.html) reads the native debug map while staged objects still exist. Tests check raw objects and linked bundles with [dwarfdump](https://llvm.org/docs/CommandGuide/llvm-dwarfdump.html), then use LLDB to resolve a header, macro call and source breakpoint after the temporary objects have been removed.

### Calling Metal from C

The [line-number example](../examples/metal/line_numbers.c) is a client of CMetal's arm64 backend. It follows Apple's [compute command sequence](https://developer.apple.com/documentation/metal/performing-calculations-on-a-gpu). Apple’s toolchain builds [a separate shader library](../examples/metal/line_numbers.metal), which the compiled host loads with [`newLibraryWithURL:error:`](https://developer.apple.com/documentation/metal/mtldevice/makelibrary%28url%3A%29?language=objc). The built-in C runtime headers declare `objc_msgSend` with the modern prototype. Each call casts its address to the actual method signature. This is important on [Apple silicon](https://developer.apple.com/documentation/apple-silicon/addressing-architectural-differences-in-your-macos-code). A variadic call would send extra arguments to the stack. In particular, `dispatchThreadgroups:threadsPerThreadgroup:` receives pointers to two independent 24-byte aggregate copies after the receiver and selector.

The first scan contributes 1 for offset zero and 1 for each immediately preceding LF byte. In a full 256-thread group, each SIMD group computes inclusive prefixes and shares one subtotal. After a barrier each SIMD group computes the same exclusive prefixes of those subtotals and broadcasts its own base. Padding lanes contribute zero and take part in every collective. The host checks the pipeline width and group capacity before dispatch. Further levels scan the group totals until only one group remains. A reverse traversal adds the preceding group's prefix to each local result. A 16 MiB input plus EOF needs four scan levels and three add passes.

Successive encoders use tracked shared buffers on one command buffer. The host waits for completion once per file and verifies every position. [The test](../tests/metal_host.py) also computes EOF lines and dispatch counts independently, checks the size limit, tests error reporting for a missing library and exercises scalar, floating-point and struct results through the Foundation runtime.

### Native interoperability

The target follows [Apple's arm64 requirements](https://developer.apple.com/documentation/xcode/writing-arm64-code-for-apple-platforms) and the [Arm procedure call standard](https://github.com/ARM-software/abi-aa/blob/main/aapcs64/aapcs64.rst#parameter-passing). The [arm64 backend](../src/arm64.h) uses the same argument placement routine when preparing a call and receiving its parameters.

| Value | Argument with registers available | Argument after register exhaustion | Result |
| --- | --- | --- | --- |
| Character types | Caller sign- or zero-extends to 32 bits | 1 byte | w0 |
| Signed or unsigned `short` | Caller sign- or zero-extends to 32 bits | 2 bytes | w0 |
| Signed or unsigned `int` | One w register | 4 bytes | w0 |
| Signed or unsigned `long` and `long long` | One x register | 8 bytes | x0 |
| Pointer | One x register | 8 bytes | x0 |
| `_Float16` | One h register | 2 bytes | h0 |
| `float` | One s register | 4 bytes | s0 |
| `double` or `long double` | One d register | 8 bytes | d0 |
| Homogeneous floating-point aggregate (HFA) | One to four consecutive h, s or d registers | Exact size at element alignment | h0–h3, s0–s3 or d0–d3 as needed |
| Other aggregate of 1–8 bytes | One x register | 8 bytes | x0 |
| Other aggregate of 9–16 bytes | Two consecutive x registers | 16 bytes | x0 and x1 |
| Larger non-HFA | Pointer to a private copy | 8-byte pointer to a private copy | Caller provides storage in x8 |

Integer and pointer arguments advance through x0–x7 independently of the floating-point bank v0–v7. An aggregate that cannot fit in its bank moves entirely to the stack and exhausts only that bank. For instance, a three-float HFA spilled with just v6 and v7 left occupies 12 bytes. A stacked non-HFA starts at an eight-byte boundary, or 16 for an inline pair with 16-byte alignment. A spilled HFA retains component alignment even if the record requires 16 bytes. In that case the callee copies it to an aligned address before exposing the parameter. Stacked scalars use their natural alignment, so consecutive chars can be adjacent. The first stacked argument starts at the caller's stack pointer. A large non-HFA result uses [the indirect result register](https://github.com/ARM-software/abi-aa/blob/main/aapcs64/aapcs64.rst#result-return) independently of the argument registers.

For [Apple arm64 variadic functions](https://developer.apple.com/documentation/xcode/writing-arm64-code-for-apple-platforms), the table describes the named parameters. Unnamed arguments start on the stack at the next eight-byte boundary after the named arguments, even with registers free. Each uses a whole number of eight-byte slots. An HFA of four doubles travels inline in four slots. A non-HFA larger than 16 bytes uses one pointer to the caller's private copy. This matches [LLVM's Darwin variadic calling convention](https://github.com/llvm/llvm-project/blob/main/llvm/lib/Target/AArch64/AArch64CallingConvention.td#L412-L430).

The parser promotes narrow integers to `int` and `float` to `double`, then emits a run of `PassVarArg` operations immediately before each variadic invocation. This placement allows a nested call to use the outgoing area until all arguments are ready. CMetal writes each promoted integer into a full eight-byte slot, clearing the upper word of a 32-bit value. This prevents a reused pointer slot from retaining stale high bits when an API such as `sqlite3_db_config` receives a bare zero as its last argument. Portable callers should pass the actual pointer type required by the callee. During frame planning the backend assigns the stack offsets and reserves space for the largest call. On entry to the callee, `va_start` accounts for the local frame, saved frame record and any named arguments passed on the stack. A Darwin `va_list` is a byte pointer. `va_arg` evaluates the list's address once, advances the cursor and reads the requested scalar or locates the struct. `va_copy` copies the cursor and `va_end` requires no deallocation.

Calls through an unspecified parameter list apply the same default promotions as the unnamed tail of a variadic call. The promoted values follow the ordinary register and stack rules in the table. The parser records each actual type in a `PassPromoted` operation. While planning the frame, the backend computes the argument positions in source order and saves the register, stack offset and aggregate layout in each operation's temporary `pc` field. The [interoperability test](../tests/unprototyped.c) isolates the caller from the definitions and links every combination of Clang and both CMetal optimization levels.

The parser evaluates arguments left to right. At each struct argument boundary, `CaptureRecord` copies the exact bytes into a private, word-aligned slot before another argument can change the source. Each struct result in the same expression receives a distinct slot. A call can therefore use two returned structs at once or pass one directly to another function. The parser records the temporary offset in the IR's `pc` field. The lowering pass reads it before replacing it with the instruction position for branch patching. Unevaluated calls under `sizeof` need no storage or relocation.

The backend reserves the largest outgoing argument area at the bottom of the frame, followed by locals, temporary spills, the saved x8 address for indirect results, incoming aggregate words, automatic arrays and records, and call temporaries. Frames are 16-byte aligned. Large frames descend in 4 KiB increments with a store at each step. Ordinary leaf functions can keep eight scalar locals in registers. Functions that take local addresses, use volatile locals, capture structs or receive struct or stacked arguments use stack-backed locals.

General purpose temporaries use x8–x14, and x15–x17 serve as scratch. The caller saves live temporaries before setting up x8 for a large result. The callee saves its own incoming result pointer before evaluating expressions. Non-leaf functions establish an x29/x30 frame record and x18 stays untouched. Small struct returns load only the bytes belonging to the object. For example, a 15-byte value uses loads of 8, 4, 2 and 1 bytes so the last load cannot cross into a protected page.

[The object writer](../src/macho.h) encodes a 64-bit `MH_OBJECT` with a `__TEXT,__text` section, a macOS 13 deployment target, a symbol table and a dynamic symbol table. Symbols are grouped by linkage. Each direct call emits a `bl` and an external, PC-relative `ARM64_RELOC_BRANCH26` relocation. The linker resolves local recursion, calls between objects and calls to libSystem.

String literals occupy a regular `__TEXT,__const` section. Embedded zeroes are preserved and adjacent tokens share one final terminator. Each literal has a local section symbol. The GPU emits an `adrp` and `add` with [ARM64_RELOC_PAGE21 and ARM64_RELOC_PAGEOFF12](https://github.com/apple-oss-distributions/xnu/blob/main/EXTERNAL_HEADERS/mach-o/arm64/reloc.h). Layout reserves disjoint byte, symbol and relocation ranges so each packing worker can write its function's literals independently. The file layout follows Apple's [Mach-O definitions](https://github.com/apple-oss-distributions/xnu/blob/main/EXTERNAL_HEADERS/mach-o/loader.h). The emitter currently omits unwind tables and debug information.

For defined data the backend uses the same page-relative address pair as it does for strings. For imported data it uses `adrp` and `ldr` with `ARM64_RELOC_GOT_LOAD_PAGE21` and `ARM64_RELOC_GOT_LOAD_PAGEOFF12`. A pointer stored in writable data uses an eight-byte `ARM64_RELOC_UNSIGNED` relocation. The field holds the byte offset within its target, so a pointer such as `&samples[2]` can refer into an array defined by another object. The [Apple ARM64 relocation definitions](https://github.com/apple-oss-distributions/xnu/blob/main/EXTERNAL_HEADERS/mach-o/arm64/reloc.h) describe these encodings.

[The correctness suite](../tests/test.py) combines CMetal objects with a Clang harness, exercises typed arguments and results in both directions, inspects relocations and compares execution with an all-Clang build. It swaps Clang and CMetal providers and consumers independently, checks zero-filled storage without a large file payload, and links multiple objects with literals spanning more than one page.

The preprocessor tests compare 704 nested macro spellings with Clang, check pasted function names at every source alignment and fill the generated spelling buffer to its last byte. The header tests check 28 typedefs and 80 limit and constant expressions. Clang verifies the types of both the SDK declarations and CMetal's expanded headers. A linked harness compares the values CMetal writes to static storage with Apple Clang's values.

Variadic call tests mix CMetal and Clang callers and callees in all four combinations. They cover promotions, pointers, `va_copy`, discarded and unevaluated list accesses, nested calls, indirect results and formatting through libSystem. A generated set of 128 signatures varies the number of named arguments, puts `...` at every chunk offset and passes structs of 16 different sizes through the unnamed part of the call.

The computed include tests route 67 roots through the same directive with different macro definitions, then reverse the input order and change batch sizes. A root alternating literal and computed includes of one guarded header 128 times takes two dispatches at first and one on replay. Separate tests fill both cache limits, force collisions through the final hash slot and check directory-specific lookup. One root out of 64 visits 20 nested headers. The test checks that the driver dispatches 84 visits and omits 1,260 idle visits, then maps a deliberate error back to the correct source.

The `void *` tests exchange pointers across object files, copy a struct through heap storage and resize a buffer before moving overlapping bytes. At all 128 chunk offsets, functions using qualified `void *` intermediates must produce the same object bytes as their typed equivalents.

Cast tests combine Clang and CMetal definitions of arrays and pointers into those arrays. The programs check byte and struct offsets in both directions, conditional result types, and null values after integer narrowing. The tests use `otool` to compare 240 relocation addends with Clang across element sizes of 2, 4, 8 and 12 bytes. A generated source uses 128 struct tags and all 128 chunk offsets to compare cast expressions with equivalent direct references byte for byte.

The `void` cast tests check the order and number of side effects, imports reported by `nm`, and discarded register and indirect results in all four combinations of Clang and CMetal callers and callees. They also compare pure discarded expressions at all 128 chunk offsets with equivalent empty statements.

The volatile tests disassemble 96 leaf functions with `otool` and compare their ordered memory accesses with both expected sequences and optimized Clang code. They cover reads, omitted reads, writes, pointer updates, every compound assignment operator, local slots and parameters. A matrix of 1,600 implicit pointer conversions compares CMetal and Clang across qualifier combinations on immediate and nested targets. Additional cases exercise the highest tag ID, all 128 token offsets, imports and mixed-compiler calls.

For integer conversions, the harness checks thirteen expressions for each ordered pair of the twelve supported integer types across eighteen input values and two divisors. Other cases check mixed-width structures, 64-bit constants, narrowing and widening returns, and 32 arguments in direct, indirect and variadic calls to and from Clang.

The compound shift tests compare 15,360 results with Clang using 64-bit unsigned counts. They check side effects on indices, pointers and calls separately. Another test places each three-byte operator at every offset in a 128-byte chunk and compares the resulting object with an equivalent sequence of simple local assignments.

Declarator tests link all four combinations of Clang and CMetal callers and definitions. They compare grouped and separate declarations byte for byte with file, block-static and automatic separators at every chunk offset. Dense lists exercise the symbol budget and the limit of 64 live locals.

The comma tests check observable side effects and operator precedence in loops, calls, subscripts, initializers and conditional branches. Generated expressions put assignments at 13 temporary depths for six struct sizes, crossing the boundary between registers and stack slots. A chain of 700 commas checks that earlier operands release their slots.

The enum tests exchange objects, pointers, parameters and return values with Clang, including values that distinguish signed from unsigned extension. A generated translation unit fills all 2,048 ordinary bindings with dependent enumerators and compares the resulting table to Clang. Another places declarations at all 128 chunk offsets.

Switch tests compare control flow with Clang at `-O0` and `-O2`. A generated harness checks exact keys and neighboring values across shuffled tables of 1 to 1,024 labels. Additional cases exercise 64-bit labels at all 128 chunk offsets and duplicate-case diagnostics after integer conversion.

The `do` tests compare condition side effects, nested loop exits, single statements, macro expansions and switch labels inside loop bodies against both Clang builds. Generated functions place each keyword at all 128 byte offsets and exercise the control stack up to its limit.

A [C99 flexible array member](https://www.open-std.org/jtc1/sc22/wg14/www/docs/n1256.pdf) contributes alignment but zero elements to the fixed layout. Its offset can lie inside the final padding. The incomplete bound survives member access and address formation, so subscripting uses the element stride and `sizeof` on the entire tail diagnoses an incomplete type. A union containing such a record inherits the restrictions on placement in arrays and enclosing structures. On Darwin the fixed prefix alone does not qualify a flexible record for floating-point argument registers. The tests pass these records, including a one-float prefix, across the Clang boundary in both directions.

For struct layout, a Clang harness compares field addresses in the second element of an embedded array. Placing the array after a single byte tests alignment as well as stride. The generated cases cover every ordering of four field types and all 128 starting byte positions in a lexical chunk.

The by-value tests put objects immediately before an inaccessible page and link CMetal functions to Clang callers and callees at both `-O0` and `-O2`. They cover every size from 1 to 17 bytes and selected larger sizes through 131,079 bytes, along with register exhaustion, stack packing and recursive calls. A second set of functions moves a two-word struct past each of the eight argument registers and onto the stack. The caller and callee compile separately with all four combinations of Clang and CMetal.

Select `MetalTests/testMetalAgainstCPUAndClang`, `testLanguageAndABI` and `testCodegenAndDiagnostics` on Xcode's My Mac destination to run those checks without starting the timing workloads. Each group runs one resident Metal compiler and compares its results against a CPU pass per input. The CPU suite also covers standalone invocations. The [optional integration tests](testing.md#test-real-c-projects) compile whole upstream programs, compare exported symbol sets and exchange data between Clang and CMetal builds.

In the Metal build, selected parser and evaluator functions use `MC_NOINLINE`. Keeping those functions separate limits how much control flow the offline translator has to represent in a single kernel. The CPU build leaves these inlining decisions to Clang.

The [Mbed TLS check](../tests/mbedtls_check.py) gets source names, include paths and archive membership from the 2.28.9 library Makefile. Some configurations leave translation units with declarations only. These produce valid Mach-O objects with no exported symbols. The linker force-loads every object, and the unmodified offline self-test runs with each of the three libraries and the caller independently built by either compiler. The timing suite is excluded.

The [PCRE2 check](../tests/pcre2_check.py) uses the [three code unit widths](https://www.pcre.org/current/doc/html/pcre2build.html) of the 10.50 release. The generic configuration and distribution tables stay the same across compilers. Each compiler builds all three libraries and the two command-line programs. The four combinations must pass the upstream library and grep drivers and produce identical logs. The [C11 caller](../tests/pcre2_unicode.c) uses actual UTF-8, UTF-16 and UTF-32 literals. It checks the unit indices of a capture containing one supplementary character and one combining sequence. All twelve combinations of encoding, caller and library also check the bytes written by substitution.

The [TinyCC bootstrap](../tests/tinycc_check.py) builds [TinyCC for AArch64 Darwin](https://github.com/TinyCC/tinycc/tree/ec246b34fea6d0ff5851f954194a9cfa392067ce) with both CMetal and Clang. Each build first compiles the header generator and compares its output. The single-source and separate-object builds must compile themselves into identical intermediate objects. Each compiler builds its own runtime archive and links its successors. The second and third executables must match within each chain and across chains. Both chains run the upstream `tcctest.c` against a direct Clang build. The test also compares 27 TinyCC-generated objects and their program output. A separate batch compares 94 programs compiled directly by CMetal and Clang, including statement expressions in `87_dead_code.c` through `89_nocode_wanted.c`, generic pointer completion in `94_generic.c`, thread-local storage in `144_tls.c` and the pointer and row cases in `161_vla.c`. For 87 of them it also compares the output byte for byte with upstream expectations. Apple Clang uses GNU C23 for `156_typeof_unqual.c`. CMetal accepts the unprefixed form in GNU C99 mode. Two further programs use upstream expectations alone. Apple Clang rejects the qualifier assertions in `100_c99array-decls.c` and the function redeclarations in `150_return_qualifiers.c`. Five programs use platform-dependent formatting or a void entry point. The upstream fixture for `33_ternary_op.c` includes a compiler warning, so that test compares program output alone. For `95_bitfields.c`, the two compilers agree on all 173 lines. The Darwin layout of two explicitly aligned, packed records differs from the upstream fixture.

The [FFmpeg check](../tests/ffmpeg_check.py) uses the generic C library selection from a fresh FFmpeg 7.1 build. Its two archives mix with unmodified upstream tests in all four caller/library combinations. A separate [pixel test](../tests/ffmpeg_pixels.c) links all eight combinations of caller, scaler and utility archive. It controls source strides and pixel values, copies active samples out of padded frames and compares the single-threaded and three-threaded results. None of these checks uses elapsed time as a pass condition.

The [full FFmpeg check](../tests/ffmpeg_full_check.py) replays the build plan of a portable seven-library configuration using `--worker` and per-directory output lists. It compares external definitions with Clang by group and by archive, then exercises all four caller and library combinations. Seven more links force every member of one CMetal library into an executable using the other six Clang libraries. Loading all archives forcibly in one link would duplicate the same half-float conversion object included in both libavcodec and libswscale.

The [driver](../tests/ffmpeg_roundtrip.c) uses the [send and receive API](https://ffmpeg.org/doxygen/7.1/group__lavc__encdec.html) and [muxing API](https://ffmpeg.org/doxygen/7.1/group__lavf__encoding.html) to encode generated pixels, drain delayed packets and read the result back with short reads and seeks. It checks frame timestamps and original pixels before comparing AVI, MOV, Matroska and NUT bytes. Separate cases cover registration tables, filter threading and the resampler's delayed output.

The [command-line check](../tests/ffmpeg_cli_check.py) derives each program's objects and library order from FFmpeg's link commands. The Clang build, both mixed builds and the all-CMetal build compare version tables and listings. The check reads planar test frames, calculates the cropped and reversed output independently and verifies the exact frames after seeking. FFmpeg's configured compiler-identification string comes from its original Clang configuration in all four builds.

### Symbol scheduling measurements

The M4 Max ran the [work-count tests](../tests/bench.py) in the `cmetal-archive` scheme with 2,048 functions per case. These figures cover scheduling and the symbol passes in one batch. The direct column applies the original grid formula to the same source. The scheduled column includes the actual indirect grids, partial threadgroups and the GPU pass that built the lists.

| Input | Direct threads | Scheduled threads | Object bytes |
| --- | ---: | ---: | ---: |
| One file | 11,000 | 6,616 | 107,752 |
| 64 equal files | 11,240 | 6,656 | 127,904 |
| 64 files with half the functions in one file | 11,104 | 6,631 | 127,960 |
| 64 equal files sharing macros | 12,776 | 6,717 | 127,904 |

Reproduce the checks with `make bench-stats` or Xcode’s `testWorkCounts`. Each case checks the object bytes against a CPU build and runs the linked functions. A scheduled thread may execute several jobs. Submitted thread and job counts include any retries. For short or densely populated inputs the extra dispatch can outweigh the reduction in idle threads. These counts alone do not establish a speedup.

On the same 64-file macro workload, the Metal compiler used 14,580 symbol slots out of a conservative upper bound of 100,330. That avoided 47,677,000 bytes of retained symbol storage. Reusing the preprocessor's state and token buffers accounted for another 68,399,616 and 4,814,304 bytes, respectively. Together these three changes avoid 120,890,920 bytes of separate buffer capacity for this batch. The counts exclude physical residency, driver memory and any savings from sharing parser scratch with the object writer. The generated objects still totaled 127,904 bytes.

## Historical measurements and limitations

**Background processes affected these runs.** The measurements below also predate the typed memory implementation. Treat them as a record of how the experiments ran. No controlled timing comparison is available for the current compiler.

The initial tests ran on an M4 Max with Xcode 27.2. The command shell could compile Metal libraries but exposed no GPU at runtime. Xcode's My Mac destination ran the GPU tests. The [offline pipeline check](../tests/pipelines.mtlp-json) separately uses Apple's [binary archive translator](https://developer.apple.com/documentation/metal/compiling-binary-archives-from-a-custom-configuration-script).

[The benchmark](../tests/bench.py) generates the same 2,048 two-argument leaf functions in three arrangements. The uniform split has 32 functions in each of 64 files. The skewed split has 1,024 functions in the first file and shares the rest among 63 files. Both multi-file tests compare the same Metal executable using `--batch-size 1` and `--batch-size 64`. Each object is compared byte for byte with an isolated CPU build. A Clang harness links all objects and executes calls from the start, middle and end of the set.

| M4 Max, Xcode My Mac | Source files | Files per batch | Fresh process including I/O | Warm median |
| --- | ---: | ---: | ---: | ---: |
| Uniform | 64 | 1 | 188.17 ms | 86.93 ms |
| Uniform | 64 | 64 | 47.48 ms | 2.14 ms |
| Skewed | 64 | 1 | 133.07 ms | 77.43 ms |
| Skewed | 64 | 64 | 46.93 ms | 2.77 ms |
| Single file | 1 | 1 | 43.31 ms | 4.66 ms |

The fresh-process number times a single CLI invocation. Pipeline caches can persist across launches, and the first build after shader edits can take seconds. The warm measurement uses a second process with seven compilations of each batch. It discards the first repetition of each batch, sums corresponding times across batches and reports the median of the six totals. It includes source packing, dispatch, waits and object copies. It excludes file I/O, linking and verification. The final repeats reported zero new compiler buffer allocations.

These are observations from one local run. Repeating the experiment changes the timings, especially startup. Batching helps by sharing submission overhead and running the serial work for different files concurrently. The longest file can still dominate. The CPU reference built with the Makefile at `-O2` took 4.73 ms warm for the uniform batch and 4.96 ms for the skewed batch. Those host build configurations differ, and this synthetic workload establishes no general performance comparison with production C compilers.

One useful experiment was to move signature parsing from the serial index pass to chunk workers. The warm median fell from 18.15 to 6.23 ms in consecutive development builds. The remaining serial operations include scanning chunk transitions, merging names and computing object offsets. For future measurements, separate those passes with Metal counters before redesigning them.

### Shared-header measurements

Run `python3 tests/bench.py --files 64 --headers` on a GPU-enabled Mac, or run `testSharedHeader` in Xcode. The benchmark first builds the 2,048 literal functions on the CPU, then replaces each body with a macro invocation. The shared header defines two function-like macros. Each measured build must reproduce the literal-source objects byte for byte and pass the linked harness. Warm repetitions reuse resolved includes, normalized sources and buffer capacity. The warm compile column includes preprocessing.

| M4 Max, 64 files in one batch | Warm preprocessing | Warm compile | Fresh process including I/O |
| --- | ---: | ---: | ---: |
| Metal, Xcode full suite | 12.18 ms | 15.05 ms | 57.00 ms |
| Metal, Xcode isolated run 1 | 10.47 ms | 14.61 ms | 49.31 ms |
| Metal, Xcode isolated run 2 | 8.63 ms | 11.08 ms | 50.15 ms |
| Metal, Xcode isolated run 3 | 3.70 ms | 5.05 ms | 83.06 ms |
| CPU, Makefile `-O2` | 1.10 ms | 6.82 ms | 56.37 ms |

Each warm number is a median of six samples within one process. During development, increasing the group limit from 16 to 64 reduced the number of warm preprocessing submissions for this corpus from four to one. The timings vary substantially across launches. The CPU reference was faster at preprocessing in every run shown, and the complete warm compilation times overlap. This benchmark makes a good test for the cost of serial per-file expansion.

## Next experiments

1. Measure when the extra prefix-copy dispatch pays for itself. Compare small headers, macro-heavy headers and transitive include chains.
2. On an idle device, compare compacted submissions with a full-width dispatch on the same header graph. Check the work counts alongside timings.
3. Compare the direct and hierarchical scan paths on an idle device, then revisit parallel symbol layout if profiles justify it. Keep byte-for-byte verification and execution checks as acceptance criteria.
