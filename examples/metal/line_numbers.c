// Build with make metal-lines. CMetal compiles this C file. Apple's metal
// tool compiles line_numbers.metal. No Objective-C language mode is needed.
#include <objc/message.h>
#include <stdio.h>
#ifdef EMBED_LIBRARY
#include <dispatch/dispatch.h>
static const unsigned char library_bytes[] = {
#embed EMBED_LIBRARY
};
static_assert(sizeof library_bytes > 0, "empty shader library");
typedef id (*FromData)(id, SEL, dispatch_data_t, id *);
enum { FirstFile = 1 };
#else
enum { FirstFile = 2 };
#endif

extern id MTLCreateSystemDefaultDevice(void);

typedef unsigned long Word;
typedef struct { Word width, height, depth; } Size;  // MTLSize

// Each message has the method's concrete ABI, including both Size values.
// On Darwin arm64 a variadic function would pass its extra arguments on
// the stack, even when the method expects them in registers.
typedef id (*Get)(id, SEL);
typedef id (*FileURL)(id, SEL, const char *, BOOL, id);
typedef id (*FromString)(id, SEL, const char *);
typedef id (*FromObject)(id, SEL, id);
typedef id (*Create)(id, SEL, id, id *);
typedef id (*Allocate)(id, SEL, Word, Word);
typedef void *(*Contents)(id, SEL);
typedef const char *(*UTF8)(id, SEL);
typedef Word (*Number)(id, SEL);
typedef void (*Action)(id, SEL);
typedef void (*Set)(id, SEL, id);
typedef void (*Bind)(id, SEL, id, Word, Word);
typedef void (*Copy)(id, SEL, const void *, Word, Word);
typedef void (*Dispatch)(id, SEL, Size, Size);

#define send(type) ((type)objc_msgSend)
#define sel(name) sel_registerName(name)

static id get(id obj, const char *name) { return send(Get)(obj, sel(name)); }
static void release(id obj) { send(Action)(obj, sel("release")); }

static id string(const char *text) {
    return send(FromString)((id)objc_getClass("NSString"), sel("stringWithUTF8String:"), text);
}

static void report(const char *where, id error) {
    const char *why = send(UTF8)(get(error, "localizedDescription"), sel("UTF8String"));
    fprintf(stderr, "%s: %s\n", where, why ? why : "Metal operation failed");
}

enum { Width = 256, MaxBytes = 16 * 1024 * 1024, Levels = 4, Completed = 4 };

static id pipeline(id device, id library, const char *name) {
    id fn = send(FromObject)(library, sel("newFunctionWithName:"), string(name));
    if (!fn) {
        fprintf(stderr, "missing Metal function %s\n", name);
        return nil;
    }
    id error = nil;
    id p = send(Create)(device, sel("newComputePipelineStateWithFunction:error:"), fn, &error);
    release(fn);
    if (!p) report(name, error);
    else {
        Word lanes = send(Number)(p, sel("threadExecutionWidth"));
        Word max = send(Number)(p, sel("maxTotalThreadsPerThreadgroup"));
        if (max < Width || lanes < 16 || Width % lanes) {
            fprintf(stderr, "unsupported threadgroup size for %s\n", name);
            release(p);
            return nil;
        }
    }
    return p;
}

static id buffer(id device, Word size) {
    // MTLResourceStorageModeShared is zero. Managed transfers are unnecessary.
    return send(Allocate)(device, sel("newBufferWithLength:options:"), size, 0);
}

static void bindBuffer(id encoder, id buf, Word index) {
    send(Bind)(encoder, sel("setBuffer:offset:atIndex:"), buf, 0, index);
}

static void dispatch(id encoder, id p, unsigned groups) {
    Size grid = {groups, 1, 1}, block = {Width, 1, 1};
    send(Set)(encoder, sel("setComputePipelineState:"), p);
    send(Dispatch)(encoder, sel("dispatchThreadgroups:threadsPerThreadgroup:"), grid, block);
    send(Action)(encoder, sel("endEncoding"));
}

typedef struct { id device, queue, scan, add; } Context;
typedef struct { id prefix, totals; unsigned length, groups; } Level;

// Each encoder consumes buffers produced by earlier encoders on the same
// command buffer. All resources use Metal's default hazard tracking.
static int compute(const Context *ctx, const char *path, id input, unsigned bytes) {
    Level level[Levels] = {0};
    unsigned n = bytes + 1, depth = 0;
    id cmd = get(ctx->queue, "commandBuffer");
    int status = 1;
    if (!cmd) goto failed;
    for (;;) {
        if (depth == Levels) goto failed;
        Level *l = &level[depth];
        l->length = n;
        l->groups = (n + Width - 1) / Width;
        l->prefix = buffer(ctx->device, n * sizeof(unsigned));
        l->totals = buffer(ctx->device, l->groups * sizeof(unsigned));
        if (!l->prefix || !l->totals) goto failed;
        id enc = get(cmd, "computeCommandEncoder");
        if (!enc) goto failed;
        bindBuffer(enc, depth ? level[depth - 1].totals : input, 0);
        bindBuffer(enc, l->prefix, 1);
        bindBuffer(enc, l->totals, 2);
        unsigned params[2] = {n, depth == 0};
        send(Copy)(enc, sel("setBytes:length:atIndex:"), params, sizeof params, 3);
        dispatch(enc, ctx->scan, l->groups);
        ++depth;
        n = l->groups;
        if (n == 1) break;
    }
    for (unsigned i = depth - 1; i; --i) {
        Level *l = &level[i - 1];
        id enc = get(cmd, "computeCommandEncoder");
        if (!enc) goto failed;
        bindBuffer(enc, l->prefix, 0);
        bindBuffer(enc, level[i].prefix, 1);
        send(Copy)(enc, sel("setBytes:length:atIndex:"), &l->length, sizeof l->length, 2);
        dispatch(enc, ctx->add, l->groups);
    }
    send(Action)(cmd, sel("commit"));
    send(Action)(cmd, sel("waitUntilCompleted"));
    if (send(Number)(cmd, sel("status")) != Completed) goto failed;

    // Check every offset independently, including a possible empty last line.
    const unsigned char *data = send(Contents)(input, sel("contents"));
    const unsigned *lines = send(Contents)(level[0].prefix, sel("contents"));
    unsigned line = 1;
    for (unsigned i = 0; i <= bytes; ++i) {
        if (lines[i] != line) {
            fprintf(stderr, "%s offset %u: got line %u, expected %u\n", path, i, lines[i], line);
            goto cleanup;
        }
        if (i < bytes && data[i] == '\n') ++line;
    }
    printf("%s: %u bytes, EOF on line %u, %u dispatches\n", path, bytes, lines[bytes], depth * 2 - 1);
    status = 0;
    goto cleanup;
failed:
    report(path, get(cmd, "error"));
cleanup:
    for (unsigned i = 0; i < Levels; ++i) {
        release(level[i].prefix);
        release(level[i].totals);
    }
    return status;
}

static int process(const Context *ctx, const char *path) {
    FILE *file = fopen(path, "rb");
    if (!file) {
        perror(path);
        return 1;
    }
    long n = fseek(file, 0, SEEK_END) ? -1 : ftell(file);
    if (n < 0 || n > MaxBytes || fseek(file, 0, SEEK_SET)) {
        fprintf(stderr, "%s: expected a regular file of at most 16 MiB\n", path);
        fclose(file);
        return 1;
    }
    id input = buffer(ctx->device, n ? n : 1);
    void *data = send(Contents)(input, sel("contents"));
    int ok = data && fread(data, 1, n, file) == (Word)n && !ferror(file);
    fclose(file);
    if (!ok) fprintf(stderr, "%s: failed to read into a shared buffer\n", path);
    int status = ok ? compute(ctx, path, input, n) : 1;
    release(input);
    return status;
}

int main(int argc, char **argv) {
    if (argc <= FirstFile) {
        fprintf(stderr, "usage: %s %sfile ...\n", argv[0], FirstFile == 1 ? "" : "lines.metallib ");
        return 2;
    }
    id pool = get((id)objc_getClass("NSAutoreleasePool"), "new");
    Context ctx = {0};
    ctx.device = MTLCreateSystemDefaultDevice();
    id library = nil, error = nil;
    int status = 1;
    if (!ctx.device) {
        fprintf(stderr, "no Metal device available\n");
        goto done;
    }
#ifdef EMBED_LIBRARY
    dispatch_data_t data = dispatch_data_create(library_bytes, sizeof library_bytes, NULL,
                                                DISPATCH_DATA_DESTRUCTOR_DEFAULT);
    if (!data) {
        fprintf(stderr, "failed to copy embedded shader library\n");
        goto done;
    }
    library = send(FromData)(ctx.device, sel("newLibraryWithData:error:"), data, &error);
    dispatch_release(data);
    const char *label = EMBED_LIBRARY;
#else
    id url = send(FileURL)((id)objc_getClass("NSURL"),
                           sel("fileURLWithFileSystemRepresentation:isDirectory:relativeToURL:"),
                           argv[1], NO, nil);
    if (!url) {
        fprintf(stderr, "invalid library path\n");
        goto done;
    }
    library = send(Create)(ctx.device, sel("newLibraryWithURL:error:"), url, &error);
    const char *label = argv[1];
#endif
    if (!library) {
        report(label, error);
        goto done;
    }
    ctx.scan = pipeline(ctx.device, library, "scanLines");
    ctx.add = pipeline(ctx.device, library, "addBases");
    ctx.queue = get(ctx.device, "newCommandQueue");
    if (!ctx.queue || !ctx.scan || !ctx.add) goto done;
    status = 0;
    for (int i = FirstFile; i < argc; ++i) {
        id local = get((id)objc_getClass("NSAutoreleasePool"), "new");
        status |= process(&ctx, argv[i]);
        send(Action)(local, sel("drain"));
    }
done:
    release(ctx.queue);
    release(ctx.add);
    release(ctx.scan);
    release(library);
    release(ctx.device);
    send(Action)(pool, sel("drain"));
    return status;
}
