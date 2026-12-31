"""Parallel CC builds and deterministic request grouping, independent of timings."""
import os
from pathlib import Path
import re
import signal
import socket
import struct
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve()
ROOT = HERE.parents[1]
COMPILER = Path(os.environ.get("CMETAL", ROOT / "build/cmetal")).resolve()


def run(args, status=0, **kwargs):
    result = subprocess.run(args, capture_output=True, timeout=600, **kwargs)
    if result.returncode != status:
        raise AssertionError((args, result.returncode, result.stdout[-512:], result.stderr[-1024:]))
    return result


def read_all(stream, length):
    data = stream.read(length)
    assert len(data) == length
    return data


def queued(requests):
    # Queue every client before releasing the first request. The compiler
    # sees all the commands together even on a heavily loaded machine.
    clients = []
    packets = []
    try:
        for cwd, argv in requests:
            payload = b"\0".join(os.fsencode(x) for x in [cwd, *argv])
            packets.append(struct.pack("=I", len(payload)) + payload)
            channel = socket.socket(socket.AF_UNIX)
            channel.settimeout(300)
            channel.connect(str(Path(os.environ["CMETAL_BUILD_CLIENT"]).with_name("worker")))
            clients.append(channel)
        for channel, message in reversed(list(zip(clients, packets))):
            channel.sendall(message)
        replies = []
        for channel in clients:
            with channel.makefile("rb") as s:
                status, out, err = struct.unpack("=QQQ", read_all(s, 24))
                replies.append((status, read_all(s, out), read_all(s, err)))
        return replies
    finally:
        for channel in clients:
            channel.close()


def client_tests():
    cc = Path(os.environ["CC"])
    assert cc == Path(os.environ["CMETAL_BUILD_CLIENT"])
    assert cc.is_file() and cc.is_symlink()
    # A disconnected recipe or a truncated length frame must leave the
    # parent able to serve the next request.
    incomplete = (b"", b"\x01", struct.pack("=I", 5) + b"abc")
    invalid = (struct.pack("=I", 0), struct.pack("=I", (1 << 20) + 1))
    for broken in incomplete + invalid:
        with socket.socket(socket.AF_UNIX) as client:
            client.settimeout(30)
            client.connect(str(cc.with_name("worker")))
            client.sendall(broken)
            # A complete invalid length can trigger a reply and close
            # before shutdown runs. Only truncated frames require EOF.
            if broken in incomplete:
                client.shutdown(socket.SHUT_WR)
            if broken:
                with client.makefile("rb") as s:
                    status, out, err = struct.unpack("=QQQ", read_all(s, 24))
                    assert status == 1 and out == 0 and b"build" in read_all(s, err)
    wd = Path.cwd()
    (wd / "client").write_text(str(cc))
    base = wd / "nested path"
    base.mkdir()
    (base / "local.h").write_text("#define N 5\n")
    prefix = ["-c", "-O1", "-g", "-MMD", "-MP"]
    commands = []
    for name in ("good", "bad", "later"):
        (base / f"{name}.c").write_text(f'#include "local.h"\nint {name}(void){{return N;}}\n')
        commands.append((base, [*prefix, f"{name}.c", "-o", f"{name} one.o",
                                "-MF", f"{name}.d", "-MQ", f"tag {name}"]))
    assert queued(commands) == [(0, b"", b"")] * 3
    original = {}
    for name in ("good", "bad", "later"):
        obj = base / f"{name} one.o"
        dep = base / f"{name}.d"
        assert dep.read_text() == f"tag\\ {name}: {name}.c local.h\nlocal.h:\n"
        original[name] = obj.read_bytes(), dep.read_bytes()
    (base / "local.h").write_text("#define N 9\n")
    (base / "bad.c").write_text("int bad(void){return unknown;}\n")
    a, b, c = queued(commands)
    assert a == c == (0, b"", b"")
    assert b[0] == 1 and b[1] == b"" and b"bad.c:" in b[2] and b"unknown" in b[2]
    for name in ("good", "bad", "later"):
        current = (base / f"{name} one.o").read_bytes(), (base / f"{name}.d").read_bytes()
        assert (current == original[name]) == (name == "bad")
    # Working directory, definitions, signedness and stdout are independent.
    (wd / "same.c").write_text("int f(void){return VALUE;}\n")
    (base / "same.c").write_text("int g(void){return VALUE;}\n")
    (wd / "print.c").write_text("int value=VALUE;\n")
    (wd / "sign.c").write_text("int s(void){return (char)-1<0;}\n")
    commands = [
        (wd, ["-DVALUE=3", "-c", "same.c"]),
        (base, ["-DVALUE=4", "-c", "same.c"]),
        (wd, ["-DVALUE=2", "-E", "print.c"]),
        (wd, ["-fsigned-char", "-c", "sign.c", "-o", "signed.o"]),
        (wd, ["-funsigned-char", "-c", "sign.c", "-o", "unsigned.o"]),
        (wd, ["--build", "false"]),
        (wd, ["-M", "print.c"]),
    ]
    replies = queued(commands)
    assert [r[0] for r in replies] == [0, 0, 0, 0, 0, 1, 0], replies
    assert b"".join(replies[2][1].split()) == b"intvalue=2;" and b"print.o: print.c" in replies[6][1]
    assert Path("signed.o").read_bytes() != Path("unsigned.o").read_bytes()
    # Compatible requests must not accidentally inherit an adjacent
    # build's optimization level or tail-call setting.
    (wd / "opt.c").write_text("int h(int); int f(int x){int a=5;return h(x+a*3);}\n")
    flags = (["-O1"], ["-O2"], ["-O2", "-fno-optimize-sibling-calls"])
    jobs = [(wd, [*options, "-c", "opt.c", "-o", f"opt{i}.o"]) for i, options in enumerate(flags)]
    assert queued(jobs) == [(0, b"", b"")] * len(flags)
    objects = [Path(f"opt{i}.o").read_bytes() for i in range(len(flags))]
    assert len(set(objects)) == len(flags)
    for i, options in enumerate(flags):
        run([cc, *options, "-c", "opt.c", "-o", "solo.o"])
        assert objects[i] == Path("solo.o").read_bytes()
    source = Path("entry.c")
    source.write_text("int f(void),g(void),s(void),good(void),bad(void),later(void);\n"
                      "int main(void){return f()!=3||g()!=4||s()!=1||good()!=9||bad()!=5||later()!=9;}\n")
    run([cc, source, "same.o", base / "same.o", "signed.o", base / "good one.o",
         base / "bad one.o", base / "later one.o", "-o", "check"])
    run(["./check"])
    text = run([cc, "-E", "-DVALUE=17", "print.c"]).stdout
    assert b"".join(text.split()) == b"intvalue=17;"
    message = run([cc, "--invalid-option"], status=1).stderr
    assert b"--invalid-option" in message



def wrapped(mode, *command, status=0):
    result = run([COMPILER, mode, "--stats", "--build", *command], status=status)
    stats = re.search(rb"build \| (\d+) requests, (\d+) objects in (\d+) shared batches, "
                      rb"(\d+) retries, (\d+) pipelines, (\d+) allocations", result.stderr)
    assert stats, result.stderr[-512:]
    return result.stdout, tuple(map(int, stats.groups()))


def make_tests(mode):
    n = 24
    header = Path("common.h")
    header.write_text("#define C 9\n")
    for i in range(n):
        Path(f"part{i}.c").write_text(f'#include "common.h"\nint part{i}(void){{return {i}+C;}}\n')
    Path("main.c").write_text('#include <stdio.h>\n' + ''.join(f'int part{i}(void);\n' for i in range(n)) +
                              'int main(void){printf("%d\\n",' + '+'.join(f'part{i}()' for i in range(n)) +
                              ');return 0;}\n')
    Path("Makefile").write_text("""objs := $(patsubst %.c,%.o,$(wildcard *.c))
all: app
\t@./app
app: $(objs)
\t@$(CC) $^ -o $@
%.o: %.c
\t@$(CC) -O1 -I. -MMD -MP -MF $(@:.o=.d) -MT $@ -c $< -o $@
-include $(objs:.o=.d)
""")
    # Keep the order observable even on Make versions with 1 s resolution.
    for p in [*Path(".").glob("*.c"), header]:
        os.utime(p, (1000000000, 1000000000))

    def check(requests, c):
        out, stats = wrapped(mode, "/usr/bin/make", "-j8")
        assert stats[0] == requests and stats[3] == 0, (requests, stats, out)
        assert out.splitlines()[-1] == str(sum(range(n)) + n * c).encode(), (stats, out)
        return stats

    initial = check(n + 2, 9)
    for i in range(n):
        assert Path(f"part{i}.d").read_text() == f"part{i}.o: part{i}.c common.h\ncommon.h:\n"
        os.utime(f"part{i}.o", (1000000010, 1000000010))
    os.utime("main.o", (1000000010, 1000000010))
    os.utime("app", (1000000020, 1000000020))
    check(0, 9)
    header.write_text("#define C 10\n")
    check(n + 1, 10)
    print(f"ok   parallel Make, {initial[0]} requests, {initial[1]} objects in {initial[2]} shared batches, "
          "0 requests on rebuild, 24 dependents relinked")


def cancellation(mode):
    # Signal just our direct subprocess. Its build command will only exit
    # promptly if the wrapper forwards the termination request.
    with subprocess.Popen([COMPILER, mode, "--build", "/bin/sh", "-c",
                           'echo "$CC"; exec /bin/sleep 30'],
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True) as process:
        client = Path(process.stdout.readline().strip())
        assert client.is_symlink()
        process.terminate()
        _, err = process.communicate(timeout=10)
        assert process.returncode == 128 + signal.SIGTERM, (process.returncode, err)
        assert not client.parent.exists()


def suite_interrupts():
    # Exercise both waits without depending on a GPU or a particular compile
    # duration. Signal only the test driver, so it must reap its own child.
    compiler = Path("interrupt-compiler").resolve()
    record = Path("interrupt-pid").resolve()
    compiler.write_text("""#!/bin/sh
set -eu
if [ "$2" = "--worker" ]; then
    IFS= read -r request
fi
mkdir "$TMPDIR/.cmetal.interrupted"
echo "$$" > "$INTERRUPT_RECORD"
kill -INT "$PPID"
exec /bin/sleep 15
""")
    compiler.chmod(0o700)
    for mode in ("--cpu", "--verify"):
        temp = Path("interrupt-" + mode[2:]).resolve()
        temp.mkdir()
        env = dict(os.environ, CMETAL=str(compiler), TMPDIR=str(temp), INTERRUPT_RECORD=str(record))
        result = subprocess.run([sys.executable, "-B", HERE.with_name("test.py"), mode, "frontend"],
                                env=env, capture_output=True, timeout=15)
        assert result.returncode == 130, result
        assert result.stderr.strip() == b"CMetal tests interrupted.", result.stderr
        assert not list(temp.iterdir()), list(temp.iterdir())
        pid = int(record.read_text())
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            pass
        else:
            raise AssertionError(f"test child {pid} survived SIGINT")
    print("ok   interrupted CPU and worker tests exit 130, reap children and remove scratch files")


def main():
    if len(sys.argv) == 2 and sys.argv[1] == "client":
        client_tests()
        return
    mode = sys.argv[1] if len(sys.argv) == 2 else "--cpu"
    assert mode in ("--cpu", "--verify")
    with tempfile.TemporaryDirectory(prefix="cmetal-session-") as tmp:
        os.chdir(tmp)
        run([COMPILER, mode, "--build"], status=1)
        wrapped(mode, "/bin/sh", "-c", "exit 37", status=37)
        cancellation(mode)
        suite_interrupts()
        _, stats = wrapped(mode, sys.executable, "-B", HERE, "client")
        assert stats[1] >= 3 and stats[2] >= 1 and stats[3] >= 1, stats
        assert (stats[4] > 0) == (mode == "--verify") and stats[5] > 0, stats
        assert not Path(Path("client").read_text()).parent.exists()
        print("ok   build session grouping, failure isolation, flags, diagnostics, exit status and cleanup")
        Path("make").mkdir()
        os.chdir("make")
        make_tests(mode)


if __name__ == "__main__":
    main()
