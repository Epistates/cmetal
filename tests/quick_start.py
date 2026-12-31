"""Run the release demo from the checkout or the Xcode test bundle."""
import argparse
import os
from pathlib import Path
import shlex
import subprocess

ROOT = Path(__file__).resolve().parents[1]


def run(*args):
    command = list(args)
    print("$ " + shlex.join(command), flush=True)
    if command[0] == "./build/cmetal":
        command[0] = os.getenv("CMETAL") or command[0]
    result = subprocess.run(command, cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                            text=True, timeout=600)
    print(result.stdout, end="", flush=True)
    result.check_returncode()
    return result.stdout


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cpu", action="store_true", help="exercise the CPU reference")
    args = parser.parse_args()
    (ROOT / "build").mkdir(exist_ok=True)
    run("./build/cmetal", "--version")
    stats = run("./build/cmetal", "--cpu" if args.cpu else "--verify", "--stats",
                "-fuse-ld=metal", "examples/fibonacci.c", "-o", "build/fibonacci")
    if "object bytes" not in stats or (not args.cpu and "CPU |" in stats):
        raise SystemExit("Missing compiler work counts or unexpected CPU fallback")
    if run("./build/fibonacci") != "0 1 1 2 3 5 8 13 21 34 55 89\n":
        raise SystemExit("Unexpected Fibonacci output")


if __name__ == "__main__":
    main()
