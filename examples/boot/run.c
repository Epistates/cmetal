// Minimal EL1 loader for MetalC's freestanding ELF64 images on Apple silicon.
// No virtual devices, disk, network or guest access to host pointers.
#include <Hypervisor/Hypervisor.h>
#include <libkern/OSCacheControl.h>
#include <pthread.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

enum {
    Page = 16384, Capacity = 128 * 1024 * 1024, MaxLoads = 8, MaxCores = 4,
    ReturnPage = 0x10000000, PageTable = ReturnPage + Page, Stack = 16 * Page
};

typedef struct {
    uint8_t ident[16];
    uint16_t type, machine;
    uint32_t version;
    uint64_t entry, phoff, shoff;
    uint32_t flags;
    uint16_t size, phsize, phnum, shsize, shnum, shstr;
} Header;
typedef struct {
    uint32_t type, flags;
    uint64_t offset, va, pa, filesz, memsz, align;
} Segment;
_Static_assert(sizeof(Header) == 64 && sizeof(Segment) == 56, "ELF64 ABI");

typedef struct {
    uint64_t start, size;
    void *host;
} Range;
typedef struct {
    pthread_t thread;
    uint64_t entry, sp, id, count, result;
} Core;

static Range ranges[MaxLoads + MaxCores + 2];
static unsigned nranges;
static Core cores[MaxCores];

static void fail(const char *why) {
    fprintf(stderr, "boot: %s\n", why);
    exit(1);
}

#define HV(call) do { \
    hv_return_t rc = (call); \
    if (rc != HV_SUCCESS) { \
        fprintf(stderr, "boot: %s failed (0x%x)\n", #call, (unsigned)rc); \
        exit(1); \
    } \
} while (0)

static void map(uint64_t start, size_t size, const void *data,
                size_t fileBytes, hv_memory_flags_t flags) {
    if (!size || start % Page || size % Page || start > (1ull << 36) - size ||
        nranges == sizeof ranges / sizeof ranges[0]) fail("invalid mapping");
    for (unsigned i = 0; i < nranges; ++i) {
        Range r = ranges[i];
        if (start < r.start + r.size && r.start < start + size)
            fail("overlapping guest regions");
    }
    void *host = NULL;
    if (posix_memalign(&host, Page, size)) fail("allocation failed");
    if (fileBytes) memcpy(host, data, fileBytes);
    memset((char *)host + fileBytes, 0, size - fileBytes);
    if (flags & HV_MEMORY_EXEC) sys_icache_invalidate(host, size);
    HV(hv_vm_map(host, start, size, flags));
    ranges[nranges++] = (Range){start, size, host};
}

static uint64_t load(const char *path) {
    FILE *file = fopen(path, "rb");
    if (!file || fseek(file, 0, SEEK_END)) fail("cannot open image");
    long end = ftell(file);
    if (end < (long)sizeof(Header) || end > Capacity) fail("invalid file size");
    size_t length = (size_t)end;
    uint8_t *bytes = malloc(length);
    rewind(file);
    if (!bytes || fread(bytes, 1, length, file) != length) fail("cannot read image");
    fclose(file);
    Header h;
    memcpy(&h, bytes, sizeof h);
    if (memcmp(h.ident, "\177ELF\2\1\1", 7) || h.type != 2 || h.machine != 183 ||
        h.version != 1 || h.size != sizeof h || h.phsize != sizeof(Segment) ||
        h.phoff < sizeof h || h.phoff > length || h.phnum > (length - h.phoff) / h.phsize)
        fail("expected an AArch64 ELF64 executable");

    size_t remaining = Capacity;
    int found = 0;
    for (unsigned i = 0; i < h.phnum; ++i) {
        Segment s;
        memcpy(&s, bytes + h.phoff + i * sizeof s, sizeof s);
        if (s.type == 2 || s.type == 3) fail("dynamic linking is unavailable");
        if (s.type != 1) continue;
        if (s.va != s.pa || s.va % Page || s.offset % Page || s.offset > length ||
            s.filesz > length - s.offset || s.filesz > s.memsz || !s.memsz ||
            s.memsz > remaining || nranges == MaxLoads ||
            (s.flags != 4 && s.flags != 5 && s.flags != 6)) fail("invalid load segment");
        size_t size = (s.memsz + Page - 1) & ~(size_t)(Page - 1);
        remaining -= size;
        hv_memory_flags_t flags = HV_MEMORY_READ;
        if (s.flags & 2) flags |= HV_MEMORY_WRITE;
        if (s.flags & 1) {
            flags |= HV_MEMORY_EXEC;
            if (h.entry % 4 == 0 && h.entry >= s.va && s.filesz >= 4 &&
                h.entry - s.va <= s.filesz - 4) found = 1;
        }
        map(s.va, size, bytes + s.offset, s.filesz, flags);
    }
    if (!found) fail("entry point outside executable file bytes");
    free(bytes);
    return h.entry;
}

static void *run(void *arg) {
    Core *core = arg;
    hv_vcpu_t cpu;
    hv_vcpu_exit_t *event = NULL;
    HV(hv_vcpu_create(&cpu, &event, NULL));
    // EL1h with interrupts masked. One 16 KiB level-2 table covers a
    // 36-bit address space. Mark guest RAM as normal, cacheable memory
    // for atomics and unaligned fields. The VM enforces page permissions.
    uint64_t sctlr = 0;
    HV(hv_vcpu_get_sys_reg(cpu, HV_SYS_REG_SCTLR_EL1, &sctlr));
    HV(hv_vcpu_set_sys_reg(cpu, HV_SYS_REG_MAIR_EL1, 0xff));
    HV(hv_vcpu_set_sys_reg(cpu, HV_SYS_REG_TTBR0_EL1, PageTable));
    // IPS=36, disable TTBR1, TG0=16 KiB, inner shareable, WB, T0SZ=28.
    uint64_t tcr = (1ull << 32) | (1u << 23) | (2u << 14) | 0x3500 | 28;
    HV(hv_vcpu_set_sys_reg(cpu, HV_SYS_REG_TCR_EL1, tcr));
    HV(hv_vcpu_set_sys_reg(cpu, HV_SYS_REG_SCTLR_EL1, (sctlr & ~2ull) | 0x1005));
    HV(hv_vcpu_set_reg(cpu, HV_REG_CPSR, 0x3c5));
    HV(hv_vcpu_set_sys_reg(cpu, HV_SYS_REG_SP_EL1, core->sp));
    HV(hv_vcpu_set_sys_reg(cpu, HV_SYS_REG_CPACR_EL1, 3u << 20));
    HV(hv_vcpu_set_reg(cpu, HV_REG_PC, core->entry));
    HV(hv_vcpu_set_reg(cpu, HV_REG_LR, ReturnPage));
    HV(hv_vcpu_set_reg(cpu, HV_REG_X0, core->id));
    HV(hv_vcpu_set_reg(cpu, HV_REG_X1, core->count));
    for (unsigned i = 0;; ++i) {
        if (i > 4096) fail("console output limit");
        HV(hv_vcpu_run(cpu));
        uint64_t pc = 0, x0 = 0;
        HV(hv_vcpu_get_reg(cpu, HV_REG_PC, &pc));
        HV(hv_vcpu_get_reg(cpu, HV_REG_X0, &x0));
        uint64_t esr = event->reason == HV_EXIT_REASON_EXCEPTION ? event->exception.syndrome : 0;
        if (event->reason == HV_EXIT_REASON_EXCEPTION && esr >> 26 == 0x16) {
            unsigned call = esr & 0xffff;
            if (call == 0) break;
            if (call == 1 && (x0 == '\n' || (x0 >= 32 && x0 <= 126))) {
                putchar((int)x0);
                continue;
            }
        }
        uint64_t elr = 0, state = 0, far = 0;
        HV(hv_vcpu_get_sys_reg(cpu, HV_SYS_REG_ELR_EL1, &elr));
        HV(hv_vcpu_get_sys_reg(cpu, HV_SYS_REG_ESR_EL1, &state));
        HV(hv_vcpu_get_sys_reg(cpu, HV_SYS_REG_FAR_EL1, &far));
        fprintf(stderr, "boot: EL1 pc 0x%llx, syndrome 0x%llx, address 0x%llx\n", elr, state, far);
        fprintf(stderr, "boot: cpu %llu exception at 0x%llx, reason %u, syndrome 0x%llx, ipa 0x%llx\n",
                core->id, pc, (unsigned)event->reason, esr, event->exception.physical_address);
        exit(1);
    }
    HV(hv_vcpu_get_reg(cpu, HV_REG_X0, &core->result));
    HV(hv_vcpu_destroy(cpu));
    return NULL;
}

int main(int argc, char **argv) {
    if (argc < 2 || argc > 3) fail("usage: boot image.elf [1-4]");
    unsigned count = 1;
    if (argc == 3) {
        if (argv[2][0] < '1' || argv[2][0] > '0' + MaxCores || argv[2][1])
            fail("expected one to four cores");
        count = (unsigned)(argv[2][0] - '0');
    }
    if (getpagesize() != Page) fail("requires 16 KiB host pages");
    alarm(15);
    HV(hv_vm_create(NULL));
    uint64_t entry = load(argv[1]);
    uint64_t blocks[Page / sizeof(uint64_t)];
    for (unsigned i = 0; i < Page / sizeof(uint64_t); ++i)
        blocks[i] = ((uint64_t)i << 25) | 0x701; // 32 MiB identity block, AF, inner shareable
    map(PageTable, Page, blocks, Page, HV_MEMORY_READ);
    uint32_t done = 0xd4000002u; // hvc #0 on return from _start
    map(ReturnPage, Page, &done, sizeof done, HV_MEMORY_READ | HV_MEMORY_EXEC);
    for (unsigned i = 0; i < count; ++i) {
        uint64_t start = ReturnPage + 2 * Page + i * (Stack + Page);
        map(start, Stack, NULL, 0, HV_MEMORY_READ | HV_MEMORY_WRITE);
        cores[i].sp = start + Stack;
        cores[i].entry = entry;
        cores[i].id = i;
        cores[i].count = count;
    }
    for (unsigned i = 0; i < count; ++i)
        if (pthread_create(&cores[i].thread, NULL, run, &cores[i])) fail("pthread_create failed");
    for (unsigned i = 0; i < count; ++i)
        if (pthread_join(cores[i].thread, NULL)) fail("pthread_join failed");
    alarm(0);
    for (unsigned i = 0; i < count; ++i)
        printf("cpu %u returned %llu\n", i, cores[i].result);
    while (nranges) {
        Range r = ranges[--nranges];
        HV(hv_vm_unmap(r.start, r.size));
        free(r.host);
    }
    HV(hv_vm_destroy());
    return 0;
}
