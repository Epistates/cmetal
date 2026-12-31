#pragma once

#include <CommonCrypto/CommonDigest.h>
#include <dlfcn.h>
#include "program.h"

namespace mc {

constexpr char HypervisorPath[] = "/System/Library/Frameworks/Hypervisor.framework/Versions/A/Hypervisor";

// Use already loaded dependencies or the fixed Apple Hypervisor path.
// No object supplied by a build gets mapped into the compiler.
// dlsym is only a presence check. The executable always binds by name and
// library ordinal, never by an address from the build process.
class SystemImports {
    std::vector<void *> handles;
public:
    SystemImports() = default;
    SystemImports(const SystemImports &) = delete;
    SystemImports &operator=(const SystemImports &) = delete;
    ~SystemImports() { for (void *h : handles) dlclose(h); }

    void add(program::Plan &p, const std::string &path) {
        if (path.size() >= program::PathBytes || p.libraries >= program::MaxLibraries)
            throw std::runtime_error("too many or too long library names");
        int mode = path == HypervisorPath ? RTLD_LOCAL : RTLD_NOLOAD;
        void *h = dlopen(path.c_str(), mode | RTLD_LAZY | RTLD_FIRST);
        if (!h) throw std::runtime_error("system library unavailable: " + path);
        handles.push_back(h);
        auto &d = p.dylib[p.libraries++];
        d.bytes = uint(path.size() + 1);
        std::memcpy(d.path, path.c_str(), d.bytes);
    }

    void resolve(const program::Plan &p, const uint *obj, program::Import *map) const {
        const auto *strings = reinterpret_cast<const char *>(obj) + p.input.strings;
        uint start = program::firstImport(p);
        for (uint i = 0; i < p.input.imports; ++i) {
            const uint *sym = program::symbol(p, obj, start + i);
            if (sym[0] >= p.input.stringBytes ||
                !std::memchr(strings + sym[0], 0, p.input.stringBytes - sym[0]))
                throw std::runtime_error("invalid imported symbol");
            const char *name = strings + sym[0];
            if (p.elfBase) throw std::runtime_error("undefined freestanding symbol " + std::string(name));
            uint ordinal = 0;
            if (std::strcmp(name, "___dso_handle") && std::strcmp(name, "__mh_execute_header")) {
                for (uint j = 0; j < handles.size(); ++j) {
                    if (name[0] == '_' && dlsym(handles[j], name + 1)) {
                        ordinal = j + 1;
                        break;
                    }
                }
                if (!ordinal && (sym[1] & 0x00400000u)) ordinal = 1; // unresolved weak import
                if (!ordinal) throw std::runtime_error("undefined symbol " + std::string(name));
            }
            map[i] = {ordinal, 0, 0, 0};
        }
    }
};

inline const char *imageError(uint error) {
    switch (error) {
        case program::MissingStart: return "missing freestanding entry function _start";
        case program::GuestAddress: return "ELF image exceeds 48-bit address space";
        case program::GuestSection: return "freestanding images do not support constructors or thread-local storage";
        case program::MissingMain: return "missing executable entry point _main";
        case program::TooLarge: return "executable exceeds Metal linker capacity";
        case program::BadSection: return "unsupported executable section layout";
        case program::BadRelocation: return "unsupported executable relocation";
        case program::BadPointer: return "unsupported chained pointer, section or addend";
        case program::BadThread: return "unsupported thread-local import";
        case program::BadImport: return "import table exceeds Metal linker capacity";
        case program::BadBranch: return "executable exceeds arm64 direct branch range";
        case program::ReservedName: return "name reserved by the Metal linker";
        case program::BadExport: return "could not construct the executable export trie";
        default: return "invalid executable layout";
    }
}

// Use the same content-derived identifier on the two paths. The digest
// covers the complete unsigned image with an empty LC_UUID payload.
inline void imageIdentifier(uchar *image, uint bytes, uint at) {
    unsigned char digest[CC_SHA256_DIGEST_LENGTH];
    CC_SHA256(image, bytes, digest);
    digest[6] = (digest[6] & 15) | 0x80;  // RFC 9562 application-defined UUID
    digest[8] = (digest[8] & 63) | 0x80;
    std::memcpy(image + at, digest, 16);
}
} // namespace mc
