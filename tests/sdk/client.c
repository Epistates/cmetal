/* This executable links only the public C ABI. It has no Metal sections. */
#include "cmetal.h"
#include <assert.h>
#include <pthread.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

#define COUNT(args) (sizeof(args) / sizeof((args)[0]))
#define RUN(s, args) cmetal_run(s, COUNT(args), args)
#define COMPILE(s, flags) cmetal_compile(s, filename, source, size, COUNT(flags), flags)

static void success(cmetal_result *r) {
    if (cmetal_result_status(r)) {
        cmetal_bytes err = cmetal_result_stderr(r);
        if (err.size) fwrite(err.data, 1, err.size, stderr);
        abort();
    }
}

static void failure(cmetal_result *r, const char *expected) {
    assert(r && cmetal_result_status(r) != 0 && cmetal_result_object(r).size == 0);
    cmetal_bytes err = cmetal_result_stderr(r);
    assert(err.size && memmem(err.data, err.size, expected, strlen(expected)));
    cmetal_result_destroy(r);
}

static void write_file(const char *path, cmetal_bytes bytes) {
    FILE *file = fopen(path, "wb");
    assert(file && bytes.size && fwrite(bytes.data, 1, bytes.size, file) == bytes.size);
    assert(!fclose(file));
}

static void *exercise(void *arg) {
    cmetal_session *session = arg;
    const char input[] = "int answer(void) { return ANSWER; }";
    const char *flags[] = {"-DANSWER=42", "-std=c23"};
    for (int i = 0; i != 3; ++i) {
        cmetal_result *r = cmetal_compile(session, "answer.c", input, sizeof(input) - 1, COUNT(flags), flags);
        success(r);
        assert(cmetal_result_object(r).size && !cmetal_result_stderr(r).size);
        cmetal_result_destroy(r);
    }
    return NULL;
}

int main(int argc, char **argv) {
    assert(argc == 2 && CMETAL_ABI_VERSION == cmetal_abi_version() && *cmetal_version());
    uint32_t mode;
    if (!strcmp(argv[1], "--verify")) mode = CMETAL_MODE_VERIFY;
    else if (!strcmp(argv[1], "--cpu")) mode = CMETAL_MODE_CPU;
    else { assert(!strcmp(argv[1], "--metal")); mode = CMETAL_MODE_METAL; }

    cmetal_result *error = NULL;
    assert(!cmetal_session_create(UINT32_MAX, NULL, &error));
    failure(error, "mode");
    assert(!cmetal_session_create(UINT32_MAX, NULL, NULL));
    assert(cmetal_result_status(NULL) == -1 && !cmetal_result_stdout(NULL).size);
    assert(!cmetal_result_object(NULL).data && !cmetal_result_stderr(NULL).data);
    assert(!cmetal_result_pipelines(NULL) && !cmetal_result_allocations(NULL));
    cmetal_result_destroy(NULL);
    cmetal_session_destroy(NULL);
    failure(cmetal_run(NULL, 0, NULL), "session");
    failure(cmetal_compile(NULL, "name.c", NULL, 0, 0, NULL), "session");
    if (mode != CMETAL_MODE_CPU) {
        assert(!cmetal_session_create(mode, "no-such-file.metallib", &error));
        failure(error, "archive");
    }
    const char *archive = mode == CMETAL_MODE_CPU ? "ignored.metallib" : getenv("CMETAL_BINARY_ARCHIVE");
    cmetal_session *session = cmetal_session_create(mode, archive, &error);
    if (!session) success(error);
    assert(!error);
    const char *filename = "source files/input.c";
    FILE *file = fopen(filename, "rb");
    char source[4096];
    assert(file);
    size_t size = fread(source, 1, sizeof(source), file);
    assert(size && size < sizeof(source) && !fclose(file));
    const char *preprocess[] = {"-E", "-DVALUE=42", filename};
    cmetal_result *pp = RUN(session, preprocess);
    success(pp);
    cmetal_bytes text = cmetal_result_stdout(pp);
    assert(text.size && memmem(text.data, text.size, "42", 2) && !cmetal_result_object(pp).size);
    cmetal_result_destroy(pp);

    const char *to_file[] = {"-g", "-O2", "-DVALUE=42", "-c", filename, "-o", "file.o"};
    cmetal_result *disk = RUN(session, to_file);
    success(disk);
    assert(!cmetal_result_object(disk).size && !cmetal_result_stdout(disk).size);
    cmetal_result_destroy(disk);
    // The native linker must see a real object, and any output or errors
    // must go back through the result instead of the embedding process.
    FILE *main_file = fopen("caller.c", "w");
    assert(main_file);
    fputs("int answer(void); int main(void) { return answer() != 43; }\n", main_file);
    assert(!fclose(main_file));
    const char *link[] = {"caller.c", "file.o", "-o", "linked-by-driver"};
    cmetal_result *image = RUN(session, link);
    success(image);
    assert(!cmetal_result_stdout(image).size && !cmetal_result_object(image).size);
    cmetal_result_destroy(image);
    const char *unresolved[] = {"caller.c", "-o", "linked-by-driver"};
    failure(RUN(session, unresolved), "answer");
    assert(!unlink(filename));
    const char *flags[] = {"-g", "-O2", "-DVALUE=42", "--stats"};
    cmetal_result *first = COMPILE(session, flags);
    success(first);
    cmetal_bytes object = cmetal_result_object(first);
    assert(object.size > 32 && !memcmp(object.data, "\xcf\xfa\xed\xfe", 4));
    assert(!cmetal_result_stdout(first).size && cmetal_result_stderr(first).size);
    assert((mode != CMETAL_MODE_CPU) == (cmetal_result_pipelines(first) != 0));
    cmetal_result *again = COMPILE(session, flags);
    success(again);
    assert(!cmetal_result_allocations(again));
    assert(cmetal_result_pipelines(first) == cmetal_result_pipelines(again));
    assert(object.size == cmetal_result_object(again).size);
    assert(!memcmp(object.data, cmetal_result_object(again).data, object.size));
    cmetal_result_destroy(again);
    puts("ok   C ABI, file driver, virtual source, buffer and pipeline reuse");

    const char *invalid[] = {NULL}, *bad_utf8[] = {"\xff"}, *out[] = {"-o", "forbidden.o"};
    failure(cmetal_run(session, 1, NULL), "argument");
    failure(cmetal_run(session, SIZE_MAX, invalid), "argument");
    failure(RUN(session, invalid), "UTF-8");
    failure(RUN(session, bad_utf8), "UTF-8");
    // NULL with zero length reaches the normal empty translation unit diagnostic.
    failure(cmetal_compile(session, "empty.c", NULL, 0, 0, NULL), "expected at least");
    failure(cmetal_compile(session, filename, NULL, size, 0, NULL), "missing source");
    failure(cmetal_compile(session, filename, source, SIZE_MAX, 0, NULL), "16 MiB");
    failure(cmetal_compile(session, NULL, source, size, 0, NULL), "UTF-8");
    failure(cmetal_compile(session, "", source, size, 0, NULL), "filename");
    failure(cmetal_compile(session, filename, "int x = ;", 9, 0, NULL), filename);
    failure(COMPILE(session, out), "compilation flags");
    assert(access("forbidden.o", F_OK) && access("input.o", F_OK));
    const char *forbidden[] = {"--worker", "--cpu", "--verify", "--build", "--prepare-archive"};
    for (size_t i = 0; i < COUNT(forbidden); ++i)
        failure(cmetal_run(session, 1, forbidden + i), "cmetal: error:");
    const char *version[] = {"--version"};
    cmetal_result *info = RUN(session, version);
    success(info);
    cmetal_bytes line = cmetal_result_stdout(info);
    assert(memmem(line.data, line.size, cmetal_version(), strlen(cmetal_version())));
    assert(!cmetal_result_allocations(info) && !cmetal_result_stderr(info).size);
    cmetal_result_destroy(info);
    puts("ok   malformed requests, driver isolation and diagnostic recovery");

    cmetal_session *other = cmetal_session_create(CMETAL_MODE_CPU, "", &error);
    assert(other && !error);
    pthread_t a, b;
    assert(!pthread_create(&a, NULL, exercise, session));
    assert(!pthread_create(&b, NULL, exercise, other));
    exercise(session);
    assert(!pthread_join(a, NULL) && !pthread_join(b, NULL));
    cmetal_session_destroy(other);
    cmetal_session_destroy(session);
    write_file("memory.o", object);
    cmetal_result_destroy(first);
    puts("ok   independent and shared sessions, result lifetime after session close");
    return 0;
}
