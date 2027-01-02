#pragma once

#include "worker.h"
#include "options.h"
#include <array>
#include <cerrno>
#include <csignal>
#include <crt_externs.h>
#include <mach-o/dyld.h>
#include <poll.h>
#include <spawn.h>
#include <sys/socket.h>
#include <sys/un.h>
#include <sys/wait.h>

namespace mc::build {
// A foreground build owns its compiler, private directory and Unix socket.
// Each invocation of CC exchanges one length-prefixed request and reply.
// Lengths count bytes, so diagnostics and -E output need no text encoding.
struct Descriptor {
    int fd = -1;
    explicit Descriptor(int value) : fd(value) {}
    ~Descriptor() { if (fd >= 0) close(fd); }
    Descriptor(const Descriptor &) = delete;
    Descriptor &operator=(const Descriptor &) = delete;
    Descriptor(Descriptor &&other) noexcept : fd(other.fd) { other.fd = -1; }
};
inline std::runtime_error systemError(const char *what, int error = errno) {
    return std::runtime_error(std::string(what) + ": " + std::strerror(error));
}

inline Descriptor socketFD() {
    Descriptor channel(socket(AF_UNIX, SOCK_STREAM, 0));
    if (channel.fd < 0 || fcntl(channel.fd, F_SETFD, FD_CLOEXEC) < 0)
        throw systemError("cannot open build socket");
    return channel;
}
inline sockaddr_un endpoint(const fs::path &directory) {
    sockaddr_un addr = {};
    addr.sun_family = AF_UNIX;
    addr.sun_len = sizeof(addr);
    auto path = (directory / "worker").string();
    if (path.size() >= sizeof(addr.sun_path)) throw std::runtime_error("build socket path too long");
    std::memcpy(addr.sun_path, path.c_str(), path.size() + 1);
    return addr;
}
inline void checkPeer(int fd) {
    int one = 1;
    if (setsockopt(fd, SOL_SOCKET, SO_NOSIGPIPE, &one, sizeof(one)))
        throw systemError("cannot configure build channel");
    uid_t user;
    gid_t group;
    if (getpeereid(fd, &user, &group) || user != geteuid())
        throw std::runtime_error("unexpected build socket peer");
}
inline void readAll(int fd, void *ptr, size_t length) {
    char *p = static_cast<char *>(ptr);
    while (length) {
        ssize_t n = read(fd, p, length);
        if (n < 0 && errno == EINTR) continue;
        if (n < 0) throw systemError("cannot read build message");
        if (!n) throw std::runtime_error("incomplete build message");
        p += n;
        length -= size_t(n);
    }
}
inline bool sendAll(int fd, const void *ptr, size_t length) {
    const char *p = static_cast<const char *>(ptr);
    while (length) {
        ssize_t n = send(fd, p, length, 0);
        if (n < 0 && errno == EINTR) continue;
        if (n <= 0) return false;
        p += n;
        length -= size_t(n);
    }
    return true;
}
using Response = std::array<uint64_t, 3>; // status, stdout bytes, stderr bytes
inline void respond(int fd, int status, std::string_view out, std::string_view err) {
    Response header = {uint64_t(status), out.size(), err.size()};
    // A cancelled client need not interrupt the rest of a parallel build.
    if (sendAll(fd, header.data(), sizeof(header)) && sendAll(fd, out.data(), out.size()))
        sendAll(fd, err.data(), err.size());
}
inline void receiveStream(int fd, uint64_t count, FILE *stream) {
    char buffer[16384];
    while (count) {
        size_t n = count < sizeof(buffer) ? size_t(count) : sizeof(buffer);
        readAll(fd, buffer, n);
        if (std::fwrite(buffer, 1, n, stream) != n) throw systemError("cannot write compiler output");
        count -= n;
    }
}
constexpr size_t MaxPacket = 1 << 20;
inline int client(int argc, char **argv) {
    auto addr = endpoint(fs::path(argv[0]).parent_path());
    auto channel = socketFD();
    if (connect(channel.fd, reinterpret_cast<sockaddr *>(&addr), sizeof(addr)))
        throw systemError("cannot connect to build session");
    checkPeer(channel.fd);
    std::string packet = fs::current_path().string();
    for (int j = 1; j < argc; ++j) {
        packet += '\0';
        packet += argv[j];
    }
    if (packet.size() > MaxPacket) throw std::runtime_error("build request too large");
    uint32_t length = uint32_t(packet.size());
    if (!sendAll(channel.fd, &length, sizeof(length)) || !sendAll(channel.fd, packet.data(), length))
        throw systemError("cannot send build request");
    Response reply;
    readAll(channel.fd, reply.data(), sizeof(reply));
    receiveStream(channel.fd, reply[1], stdout);
    receiveStream(channel.fd, reply[2], stderr);
    return int(reply[0]);
}

struct Directory {
    fs::path path;
    Directory() {
        char name[] = "/private/tmp/cmetal-build.XXXXXX";
        if (!mkdtemp(name)) throw systemError("cannot create build session directory");
        path = name;
    }
    ~Directory() {
        unlink((path / "cc").c_str());
        unlink((path / "worker").c_str());
        rmdir(path.c_str());
    }
    Directory(const Directory &) = delete;
    Directory &operator=(const Directory &) = delete;
};

struct Request {
    Descriptor channel;
    std::string directory;
    Options options;
    explicit Request(Descriptor socket) : channel(std::move(socket)) {}

    void receive(Session &session) {
        int fd = channel.fd;
        // Bound a broken client's partial request. Compilation itself may
        // take arbitrarily long and the client sets no receive timeout.
        timeval timeout = {5, 0};
        if (fcntl(fd, F_SETFD, FD_CLOEXEC) < 0 || fcntl(fd, F_SETFL, 0) < 0 ||
            setsockopt(fd, SOL_SOCKET, SO_RCVTIMEO, &timeout, sizeof(timeout)) ||
            setsockopt(fd, SOL_SOCKET, SO_SNDTIMEO, &timeout, sizeof(timeout)))
            throw systemError("cannot configure build request");
        uint32_t length;
        readAll(fd, &length, sizeof(length));
        if (!length || length > MaxPacket) throw std::runtime_error("invalid build request length");
        std::string packet(length, '\0');
        readAll(fd, packet.data(), length);
        directory = packet.c_str();
        if (directory.empty() || directory[0] != '/' || chdir(directory.c_str()))
            throw std::runtime_error("cannot enter compiler working directory " + directory);
        std::vector<const char *> argv = {"cmetal"};
        for (size_t pos = directory.size(); pos < length;) {
            const char *arg = packet.c_str() + pos + 1;
            argv.push_back(arg);
            pos += 1 + std::strlen(arg);
        }
        options.cpu = session.cpu;
        options.verify = session.verify;
        options.parse(int(argv.size()), argv.data(), true);
    }
    void error(const std::exception &e) const {
        respond(channel.fd, 1, {}, std::string("cmetal: error: ") + e.what() + "\n");
    }
    bool independentObject() const {
        const auto &o = options;
        return o.objectsOnly() && !o.skipCompile() && !o.help && !o.profile && !o.stats && !o.facts &&
               o.repeat == 1 && o.batchSize > 1 && o.inputs.size() == 1 && o.lists.empty() &&
               o.outdir.empty() && o.deps.file != "-";
    }
    bool compatible(const Request &other) const {
        const auto &a = options, &b = other.options;
        return other.independentObject() && directory == other.directory && a.code == b.code &&
               a.defines == b.defines && a.includeDirs == b.includeDirs && a.systemDirs == b.systemDirs &&
               a.embedDirs == b.embedDirs && a.deps.enabled == b.deps.enabled &&
               a.deps.system == b.deps.system && a.batchSize == b.batchSize;
    }
};

using SingleCommand = int (*)(Options &, Session *, FILE *, FILE *);
using GroupCommand = bool (*)(const std::vector<const Options *> &, Session &, FILE *);

struct Dispatcher {
    Session &session;
    SingleCommand run;
    GroupCommand compile;
    size_t requests = 0, batches = 0, batched = 0, retries = 0, allocations = 0;

    // The compiler counts allocations per invocation. Include failures and
    // retries once, then drop the borrowed profile stream and counters.
    struct Invocation {
        Dispatcher &owner;
        ~Invocation() {
            auto &compiler = owner.session.compiler;
            owner.allocations += compiler.bufferAllocations();
            compiler.beginRequest({}, nullptr);
        }
    };

    void single(Request &request) {
        @autoreleasepool {
            Invocation invocation{*this};
            try {
                CapturedStream out, err;
                int status = run(request.options, &session, out.file(), err.file());
                respond(request.channel.fd, status, out.closeBytes(), err.closeBytes());
            } catch (const std::exception &e) {
                session.compiler.endEncoding();
                request.error(e);
            }
        }
    }
    void dispatch(std::vector<Request> &jobs) {
        requests += jobs.size();
        // Only group adjacent compatible commands. A link, a query or a
        // different working directory always forms a request boundary.
        for (size_t i = 0; i < jobs.size();) {
            size_t end = i + 1;
            if (jobs[i].independentObject())
                while (end < jobs.size() && end - i < jobs[i].options.batchSize &&
                       jobs[i].compatible(jobs[end])) ++end;
            if (chdir(jobs[i].directory.c_str())) {
                auto error = systemError("cannot enter compiler working directory");
                for (; i < end; ++i) jobs[i].error(error);
                continue;
            }
            if (end > i + 1) {
                @autoreleasepool {
                    std::vector<const Options *> group;
                    for (size_t j = i; j < end; ++j) group.push_back(&jobs[j].options);
                    Invocation invocation{*this};
                    try {
                        CapturedStream err;
                        if (compile(group, session, err.file())) {
                            ++batches;
                            batched += group.size();
                            for (; i < end; ++i) respond(jobs[i].channel.fd, 0, {}, {});
                            continue;
                        }
                    } catch (const VerificationFailure &e) {
                        session.compiler.endEncoding();
                        for (; i < end; ++i) jobs[i].error(e);
                        continue;
                    } catch (const std::exception &) {
                        session.compiler.endEncoding();
                    }
                    // Compilation errors leave the staged files unpublished.
                    // Recover each command's own status and diagnostic.
                    ++retries;
                }
            }
            for (; i < end; ++i) single(jobs[i]);
        }
    }
};

inline pid_t startBuild(const Directory &dir, char **command) {
    uint32_t size = 0;
    _NSGetExecutablePath(nullptr, &size);
    std::vector<char> path(size);
    if (!size || _NSGetExecutablePath(path.data(), &size))
        throw std::runtime_error("cannot locate cmetal executable");
    auto alias = dir.path / "cc";
    fs::create_symlink(fs::canonical(path.data()), alias);
    // CC has no spaces even when the original executable path does.
    std::string cc = "CC=" + alias.string();
    std::string marker = "CMETAL_BUILD_CLIENT=" + alias.string();
    std::vector<char *> env;
    for (char **var = *_NSGetEnviron(); *var; ++var) {
        std::string_view entry(*var);
        if (entry.rfind("CC=", 0) != 0 && entry.rfind("CMETAL_BUILD_CLIENT=", 0) != 0)
            env.push_back(*var);
    }
    env.push_back(cc.data());
    env.push_back(marker.data());
    env.push_back(nullptr);
    pid_t pid;
    int error = posix_spawnp(&pid, command[0], nullptr, nullptr, command, env.data());
    if (error) throw systemError("cannot start build command", error);
    return pid;
}

inline volatile std::sig_atomic_t interrupted = 0;
inline void forwardSignal(int number) { interrupted = number; }
inline int launch(bool cpu, bool verify, bool stats, char **command, SingleCommand run, GroupCommand compile) {
    if (!command[0]) throw std::runtime_error("--build needs a command");
    if (cpu && verify) throw std::runtime_error("--cpu and --verify are mutually exclusive");
    Session session(cpu, verify);
    Descriptor original(open(".", O_RDONLY | O_DIRECTORY | O_CLOEXEC));
    if (original.fd < 0) throw systemError("cannot open build directory");
    Directory dir;
    auto listener = socketFD();
    auto addr = endpoint(dir.path);
    if (bind(listener.fd, reinterpret_cast<sockaddr *>(&addr), sizeof(addr)) ||
        listen(listener.fd, 128) || fcntl(listener.fd, F_SETFL, O_NONBLOCK))
        throw systemError("cannot listen for compiler requests");

    Dispatcher dispatcher{session, run, compile};
    std::signal(SIGINT, forwardSignal);
    std::signal(SIGTERM, forwardSignal);
    std::signal(SIGHUP, forwardSignal);
    pid_t child = startBuild(dir, command);
    int status = 0;
    try {
        for (;;) {
            if (interrupted) {
                int number = interrupted;
                interrupted = 0;
                kill(child, number);
            }
            pid_t done = waitpid(child, &status, WNOHANG);
            if (done == child) break;
            if (done < 0) {
                if (errno == EINTR) continue;
                throw systemError("cannot wait for build command");
            }
            @autoreleasepool {
                std::vector<Request> jobs;
                auto deadline = Clock::time_point::min();
                while (jobs.size() < 64) {
                    // Bound the wait for a first job so command exit never
                    // depends on another connection. Give sibling compile
                    // recipes two milliseconds to join an existing job.
                    int timeout = jobs.empty() ? 25 : Clock::now() < deadline ? 2 : 0;
                    pollfd ready = {listener.fd, POLLIN, 0};
                    int events = poll(&ready, 1, timeout);
                    if (!events || (events < 0 && errno == EINTR)) break;
                    if (events < 0 || !(ready.revents & POLLIN))
                        throw systemError("cannot poll compiler requests");
                    Descriptor channel(accept(listener.fd, nullptr, nullptr));
                    if (channel.fd < 0) {
                        if (errno == EINTR || errno == EAGAIN || errno == ECONNABORTED) break;
                        throw systemError("cannot accept compiler request");
                    }
                    try { checkPeer(channel.fd); }
                    catch (const std::exception &) { continue; }
                    Request request(std::move(channel));
                    try {
                        request.receive(session);
                    } catch (const std::exception &e) {
                        request.error(e);
                        break;
                    }
                    if (jobs.empty()) deadline = Clock::now() + std::chrono::milliseconds(2);
                    jobs.push_back(std::move(request));
                    if (!jobs.back().independentObject()) break;
                }
                dispatcher.dispatch(jobs);
                if (fchdir(original.fd)) throw systemError("cannot restore build directory");
            }
        }
    } catch (...) {
        kill(child, SIGTERM);
        while (waitpid(child, &status, 0) < 0 && errno == EINTR) {}
        throw;
    }
    if (stats) std::fprintf(stderr,
        "build | %zu requests, %zu objects in %zu shared batches, %zu retries, %u pipelines, %zu allocations\n",
        dispatcher.requests, dispatcher.batched, dispatcher.batches, dispatcher.retries,
        unsigned(session.compiler.pipelineCount()), dispatcher.allocations);
    return WIFEXITED(status) ? WEXITSTATUS(status) : 128 + WTERMSIG(status);
}
} // namespace mc::build
