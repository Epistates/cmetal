"""Native end-to-end tests. Both modes use Clang as a separate execution oracle."""
from contextlib import contextmanager, nullcontext
from pathlib import Path
import os
import re
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[2]
MODE = sys.argv[1] if len(sys.argv) > 1 else "--cpu"
CC = [Path(os.getenv("CMETAL", ROOT / "build/cmetal")).resolve(), MODE]
CLANG = ["xcrun", "clang", "-arch", "arm64", "-std=c99", "-O0", "-w"]
INTEGER_TYPES = ("_Bool", "char", "signed char", "unsigned char", "short", "unsigned short", "int",
                 "unsigned", "long", "unsigned long", "long long", "unsigned long long")


first_metal = True
group_worker = None


def compiler_timeout(timeout):
    global first_metal
    # Any test group may be the first one run after changing a kernel.
    # Pipeline caches can also turn cold partway through a group.
    if MODE == "--verify":
        timeout = max(240 if first_metal else 120, timeout)
        first_metal = False
    return timeout


def run(*args, fails=False, timeout=60):
    if args[:2] == tuple(CC):
        if group_worker:
            reply = group_worker([str(arg) for arg in args[2:]], fails, timeout)
            return subprocess.CompletedProcess(args, reply["status"], reply["stdout"], reply["stderr"])
        timeout = compiler_timeout(timeout)
    result = subprocess.run(args, capture_output=True, text=True, timeout=timeout)
    if (result.returncode != 0) != fails or result.returncode < 0:
        raise AssertionError(f"{args} returned {result.returncode}\n{result.stdout}\n{result.stderr}")
    return result


def source(name, code):
    path = Path(name)
    path.write_text(code)
    return path


def tokens(text):
    # Compare tokens rather than presentation whitespace or blank lines.
    return re.findall(r'''"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|\w+|##|->|\+\+|--|&&|\|\||<<=?|>>=?|[-+*/%&|^!<>=]=|\S''', text)


def mixed_calls(name):
    """Compile the caller and provider independently and link every pair."""
    path = ROOT / "tests" / (name + ".c")
    tools = {"clang": CLANG, "plain": [*CC, "-O0"], "optimized": [*CC, "-O1", "-g"]}
    for tag, compiler in tools.items():
        run(*compiler, "-c", path, "-o", tag + "-caller.o")
        run(*compiler, "-c", "-DPROVIDE", path, "-o", tag + "-provider.o")
    expected = None
    for caller in tools:
        for provider in tools:
            run(*CLANG, caller + "-caller.o", provider + "-provider.o", "-o", name)
            actual = run("./" + name).stdout
            if expected is None:
                expected = actual
            assert actual == expected, (name, caller, provider)
    return expected


@contextmanager
def running_worker(*, command=CC, cwd=None):
    import json
    import select

    with subprocess.Popen([*command, "--worker"], cwd=cwd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE) as child:
        def send(request, failure=False, timeout=90):
            child.stdin.write((request if isinstance(request, bytes) else json.dumps(request).encode()) + b"\n")
            child.stdin.flush()
            if not select.select([child.stdout], [], [], compiler_timeout(timeout))[0]:
                raise AssertionError(f"worker did not respond to {request}")
            data = child.stdout.readline()
            assert data, child.stderr.read()
            response = json.loads(data)
            assert (response["status"] != 0) == failure, response
            assert isinstance(response["stdout"], str) and isinstance(response["stderr"], str)
            return response

        try:
            yield send
            child.stdin.close()
            assert child.wait(timeout=20) == 0 and not child.stdout.read()
        finally:
            if child.poll() is None:
                child.kill()
                # Reap the worker before deleting its working directory on Ctrl+C.
                child.wait()


def worker_for_test():
    return nullcontext(group_worker) if group_worker else running_worker()


def run_group(group):
    global first_metal, group_worker
    first_metal = True
    # Reuse a single Metal compiler per group. CPU tests also exercise fresh processes.
    try:
        with (running_worker() if MODE == "--verify" else nullcontext()) as group_worker:
            group()
    finally:
        group_worker = None
