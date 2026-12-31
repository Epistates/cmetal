#ifndef METALC_H
#define METALC_H

#include <stddef.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

/* ABI 1 uses opaque owners, fixed-width status and counter values, and
 * pointer/size pairs. No Foundation or C++ types cross this boundary. */
#define METALC_ABI_VERSION 1u
#define METALC_MODE_METAL  0u
#define METALC_MODE_CPU    1u
#define METALC_MODE_VERIFY 2u

typedef struct metalc_session metalc_session;
typedef struct metalc_result metalc_result;

typedef struct metalc_bytes {
    const uint8_t *data;
    size_t size;
} metalc_bytes;

#define METALC_API __attribute__((visibility("default")))

/* The version string has static storage. Check the ABI before creating a session. */
METALC_API uint32_t metalc_abi_version(void);
METALC_API const char *metalc_version(void);

/* Runs synchronously. The mode and optional strict binary archive are fixed
 * for the session. NULL selects METALC_BINARY_ARCHIVE, "" disables it, and a
 * nonempty path requires that archive. CPU mode ignores archives.
 * On failure returns NULL. If supplied, *error is set to NULL on success,
 * or to an owned result on failure if memory was available. */
METALC_API metalc_session *metalc_session_create(uint32_t mode, const char *archive_path,
                                                 metalc_result **error);

/* Requests on a session serialize. Different sessions can run concurrently.
 * Wait for all calls to finish before destroying a session. Destroying NULL
 * is harmless. No request changes the process working directory or environment. */
METALC_API void metalc_session_destroy(metalc_session *session);

/* Compile one source buffer to an arm64 Mach-O object in memory. filename is
 * a UTF-8 path for diagnostics, debug info and quoted includes. The root need
 * not exist. source is borrowed for the call, with an explicit byte length
 * (at most 16 MiB). NULL is allowed for an empty source. Pass compilation
 * flags only, e.g. "-O2", "-std=c23" or "-Iheaders". No object file is created. */
METALC_API metalc_result *metalc_compile(metalc_session *session, const char *filename,
                                        const void *source, size_t length,
                                        size_t argc, const char *const *argv);

/* Run a file-based driver request, including preprocessing, multi-file
 * compilation, archiving and linking. Arguments for both entry points are
 * borrowed UTF-8 strings without argv[0]. argv may be NULL if argc is zero.
 * Mode changes, --worker, --build and archive preparation are CLI-only.
 * File requests can write files and invoke native tools. Use trusted inputs. */
METALC_API metalc_result *metalc_run(metalc_session *session, size_t argc, const char *const *argv);

/* Each request returns an owned result, including on compilation failure.
 * NULL means the result could not be allocated. A result outlives its session.
 * Views are immutable, valid until result destruction and not NUL-terminated.
 * Empty views are {NULL, 0}. Object bytes exist only for a successful
 * metalc_compile. Status is zero on success, nonzero on error, -1 for NULL. */
METALC_API int32_t metalc_result_status(const metalc_result *result);
METALC_API metalc_bytes metalc_result_object(const metalc_result *result);
METALC_API metalc_bytes metalc_result_stdout(const metalc_result *result);
METALC_API metalc_bytes metalc_result_stderr(const metalc_result *result);
/* Cached pipelines in the session and new compiler buffers in this request. */
METALC_API uint64_t metalc_result_pipelines(const metalc_result *result);
METALC_API uint64_t metalc_result_allocations(const metalc_result *result);
METALC_API void metalc_result_destroy(metalc_result *result);

#undef METALC_API
#ifdef __cplusplus
}
#endif
#endif
