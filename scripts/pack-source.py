"""Create a reproducible source archive from the reviewed Git index."""
import gzip
import hashlib
import io
from pathlib import Path, PurePosixPath
import re
import subprocess
import tarfile
import tempfile

ROOT = Path(__file__).resolve().parents[1]


def git(*args, data=None):
    return subprocess.check_output(["git", *args], cwd=ROOT, input=data)


def sources():
    if not (ROOT / ".git").exists():
        raise SystemExit("Run make dist in the CMetal Git checkout.")
    if git("diff", "--name-only", "-z"):
        raise SystemExit("Unstaged changes found. Review and stage the files for the source archive.")
    entries = {}
    for record in git("ls-files", "-s", "-z").split(b"\0"):
        if not record:
            continue
        info, raw_name = record.split(b"\t", 1)
        mode, oid, stage = info.split()
        name = raw_name.decode("utf-8")
        path = PurePosixPath(name)
        if (mode not in (b"100644", b"100755") or stage != b"0" or
                path.is_absolute() or ".." in path.parts or
                set(path.parts) & {"build", ".build", ".swiftpm", "xcuserdata", "__pycache__", ".git", ".DS_Store"} or
                any(c in name for c in "\r\n\\") or path.name.startswith(".env") or
                path.suffix.lower() in {".key", ".pem", ".p12", ".pfx", ".pyc", ".o", ".a", ".dylib", ".metallib"} or
                name == "MANIFEST.sha256" or name != path.as_posix()):
            raise SystemExit(f"Review unexpected release entry {name!r}")
        entries[name] = (oid, int(mode, 8) & 0o777)
    for name in ("Makefile", "src/main.mm", "src/compiler.metal", "src/version.h", "README.md",
                 "CHANGELOG.md", "NOTICE.md", "LICENSE-MIT", "LICENSE-APACHE", "CONTRIBUTING.md",
                 "scripts/check-docs.py", "scripts/pack-source.py", "docs/releasing.md",
                 "Package.swift", "scripts/pack-sdk.sh", "scripts/metal-tool.sh", "docs/sdk.md",
                 "src/commands.h", "src/session.h", "src/metal_archive.h", "tests/pipelines.mtlp-json",
                 "src/compiled_file.h", "src/whole_program.h",
                 "examples/mix/main.c", "examples/mix/mix.c", "examples/mix/mix.h",
                 "include/cmetal.h", "include/module.modulemap", "sdk/library.s", "sdk/cmetal.mm",
                 "sdk/CMetal/Compiler.swift", "tests/sdk/client.c", "tests/sdk/check.sh",
                 "tests/sdk/swift/CompilerTests.swift", "examples/sdk/compile.c", "examples/sdk/profile/main.swift",
                 "examples/sdk/batch/main.swift",
                 "tests/test.py", "tests/quick_start.py", "tests/metal_archive.py", "tests/compiler_cases/harness.py",
                 "project.yml", "cmetal.xcodeproj/project.pbxproj"):
        if name not in entries:
            raise SystemExit(f"Missing {name} in Git index")
    # Read the reviewed blobs in one Git process. A concurrent edit to the
    # working tree cannot substitute a different file or a symlink.
    request = b"".join(oid + b"\n" for oid, _ in entries.values())
    stream = io.BytesIO(git("cat-file", "--batch", data=request))
    files = {}
    for name, (oid, mode) in entries.items():
        actual, kind, size = stream.readline().split()
        data = stream.read(int(size))
        if actual != oid or kind != b"blob" or len(data) != int(size) or stream.read(1) != b"\n":
            raise SystemExit(f"Could not read indexed file {name}")
        files[name] = (data, mode)
    return files


def digest(data):
    return hashlib.sha256(data).hexdigest()


def publish(path, data):
    # Write a complete file next to its destination before replacing it.
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        tmp = Path(stream.name)
        try:
            stream.write(data)
            stream.flush()
            tmp.chmod(0o644)
            tmp.replace(path)
        except BaseException:
            tmp.unlink(missing_ok=True)
            raise


def main():
    files = sources()
    version = re.search(rb'Version = "([0-9a-z.-]+)"', files["src/version.h"][0])[1].decode("ascii")
    prefix = "cmetal-" + version
    manifest = "".join(f"{digest(files[name][0])}  {name}\n" for name in sorted(files))
    files["MANIFEST.sha256"] = (manifest.encode("utf-8"), 0o644)
    folder = ROOT / "build" / "release"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / (prefix + ".tar.gz")
    stream = io.BytesIO()
    with gzip.GzipFile(filename="", fileobj=stream, mode="wb", mtime=0) as gz:
        with tarfile.open(mode="w", fileobj=gz, format=tarfile.USTAR_FORMAT) as tar:
            for name, (data, mode) in sorted(files.items()):
                entry = tarfile.TarInfo(f"{prefix}/{name}")
                entry.size = len(data)
                entry.mode = mode
                tar.addfile(entry, io.BytesIO(data))
    archive = stream.getvalue()
    checksum = digest(archive)
    publish(path, archive)
    publish(folder / (path.name + ".sha256"), f"{checksum}  {path.name}\n".encode("ascii"))
    print(f"{path.relative_to(ROOT)} ({len(files)-1} files and manifest)")
    print(f"SHA-256 {checksum}")


if __name__ == "__main__":
    main()
