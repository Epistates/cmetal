#ifndef CMETAL_H
#define CMETAL_H

#include <stddef.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

/* ABI 1 uses opaque owners, fixed-width status and counter values, and
 * pointer/size pairs. No Foundation or C++ types cross this boundary. */
#define CMETAL_ABI_VERSION 1u
#define CMETAL_MODE_METAL  0u
#define CMETAL_MODE_CPU    1u
#define CMETAL_MODE_VERIFY 2u

typedef struct cmetal_session cmetal_session;
typedef struct cmetal_result cmetal_result;

typedef struct cmetal_bytes {
    const uint8_t *data;
    size_t size;
} cmetal_bytes;

typedef struct cmetal_source {
    const char *filename;
    const void *data;
    size_t size;
} cmetal_source;

typedef struct cmetal_batch_stats {
    uint64_t compilations;
    uint64_t retries;
    uint64_t dispatches;
    uint64_t splits;
    uint64_t submissions;
} cmetal_batch_stats;

#define CMETAL_API __attribute__((visibility("default")))

/* The version string has static storage. Check the ABI before creating a session. */
CMETAL_API uint32_t cmetal_abi_version(void);
CMETAL_API const char *cmetal_version(void);

/* Runs synchronously. The mode and optional strict binary archive are fixed
 * for the session. NULL selects CMETAL_BINARY_ARCHIVE, "" disables it, and a
 * nonempty path requires that archive. CPU mode ignores archives.
 * On failure returns NULL. If supplied, *error is set to NULL on success,
 * or to an owned result on failure if memory was available. */
CMETAL_API cmetal_session *cmetal_session_create(uint32_t mode, const char *archive_path,
                                                 cmetal_result **error);

/* Requests on a session serialize. Different sessions can run concurrently.
 * Wait for all calls to finish before destroying a session. Destroying NULL
 * is harmless. No request changes the process working directory or environment. */
CMETAL_API void cmetal_session_destroy(cmetal_session *session);

/* Compile one source buffer to an arm64 Mach-O object in memory. filename is
 * a UTF-8 path for diagnostics, debug info and quoted includes. The root need
 * not exist. source is borrowed for the call, with an explicit byte length
 * (at most 16 MiB). NULL is allowed for an empty source. Pass compilation
 * flags only, e.g. "-O2", "-std=c23" or "-Iheaders". No object file is created. */
CMETAL_API cmetal_result *cmetal_compile(cmetal_session *session, const char *filename,
                                        const void *source, size_t length,
                                        size_t argc, const char *const *argv);

/* Compile independent buffers using one set of compilation flags. Each
 * source has the same limits and include lookup as cmetal_compile. Paths
 * may repeat. Siblings cannot serve as headers or supply definitions.
 * A zero-length batch is valid. A nonzero count requires an input array.
 * Groups default to 64 sources on CPU and 2048 on Metal and Verify.
 * --batch-size overrides this limit. Groups also stop at 1 MiB of
 * combined source or 256 inputs that need preprocessing.
 *
 * Success means one result per input in order. Check every child status.
 * Invalid options and internal failures fail the parent with no children.
 * Source errors affect only the corresponding child. --facts output lives
 * on the child, --stats and --profile on the parent along with work counts.
 * Borrowed child pointers remain valid until the parent is destroyed.
 * Never destroy a child. Out-of-range lookups return NULL. */
CMETAL_API cmetal_result *cmetal_compile_batch(cmetal_session *session, size_t count,
                                              const cmetal_source *sources,
                                              size_t argc, const char *const *argv);
CMETAL_API size_t cmetal_result_count(const cmetal_result *result);
CMETAL_API const cmetal_result *cmetal_result_at(const cmetal_result *result, size_t index);
/* Batch totals. Compilations count code generation groups, retries count
 * sizing retries, dispatches count encoded GPU grids and splits count
 * groups divided for private header resolution or source store limits.
 * Submissions count committed Metal command buffers. */
CMETAL_API cmetal_batch_stats cmetal_result_batch_stats(const cmetal_result *result);

/* Run a file-based driver request, including preprocessing, multi-file
 * compilation, archiving and linking. Arguments for all requests are
 * borrowed UTF-8 strings without argv[0]. argv may be NULL if argc is zero.
 * Mode changes, --worker, --build and archive preparation are CLI-only.
 * File requests can write files and invoke native tools. Use trusted inputs. */
CMETAL_API cmetal_result *cmetal_run(cmetal_session *session, size_t argc, const char *const *argv);

/* Each request returns an owned result, including on compilation failure.
 * NULL means the result could not be allocated. A result outlives its session.
 * Views are immutable, valid until result destruction and not NUL-terminated.
 * Empty views are {NULL, 0}. Object bytes exist only for a successful
 * compile or batch child. Status is zero on success, nonzero on error, -1 for NULL. */
CMETAL_API int32_t cmetal_result_status(const cmetal_result *result);
CMETAL_API cmetal_bytes cmetal_result_object(const cmetal_result *result);
CMETAL_API cmetal_bytes cmetal_result_stdout(const cmetal_result *result);
CMETAL_API cmetal_bytes cmetal_result_stderr(const cmetal_result *result);
/* Cached pipelines in the session and new compiler buffers in this request. */
CMETAL_API uint64_t cmetal_result_pipelines(const cmetal_result *result);
CMETAL_API uint64_t cmetal_result_allocations(const cmetal_result *result);
CMETAL_API void cmetal_result_destroy(cmetal_result *result);

#undef CMETAL_API
#ifdef __cplusplus
}
#endif
#endif
