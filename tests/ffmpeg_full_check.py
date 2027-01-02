"""Compare all seven portable FFmpeg 7.1 libraries and both command-line programs."""
import argparse
from collections import Counter, defaultdict
import hashlib
import json
import os
from pathlib import Path
import shlex
import subprocess
import tempfile

from ffmpeg_check import CLANG, ROOT, exports, run
import ffmpeg_cli_check as cli


STAGE = ROOT / "build/ffmpeg-full"
DRIVER = ROOT / "tests/ffmpeg_roundtrip.c"
LIBRARIES = ("libavdevice", "libavfilter", "libavformat", "libavcodec",
             "libswscale", "libswresample", "libavutil")
# Keep Clang on the same portable paths as CMetal. Both use separate
# multiplications and additions for exact floating-point comparisons.
CONFIGURE = (
    "--disable-asm --disable-inline-asm --disable-x86asm --disable-doc "
    "--disable-ffplay --disable-network --disable-autodetect --disable-zlib "
    "--disable-bzlib --disable-lzma --disable-debug --cc=clang --extra-cflags=-ffp-contract=off"
).split()
FRAMEWORKS = ["-framework", "CoreFoundation", "-framework", "CoreVideo", "-framework", "CoreMedia"]
SPLITS = {
    "libavfilter": ["Filters" + c for c in "ABC"],
    "libavformat": ["Formats" + c for c in "ABCDE"],
    "libavcodec": ["Codecs" + c for c in "ABCDEFGHIJKL"],
    "fftools": ["Tools"],
}
GROUPS = ["Core", *(g for groups in SPLITS.values() for g in groups)]
DIRECTORIES = (*LIBRARIES, "fftools")
LEVELS = ("1", "2", "3")


def compile_plan(build):
    # Compile the exact .c files selected by FFmpeg, including generated
    # tables, nested directories and their per-object include flags.
    commands = run(["make", "-n", "-j1", "V=1"], build, timeout=240).stdout.decode()
    plan = {}
    for line in commands.splitlines():
        if not line.startswith("clang ") or " -c " not in line:
            continue
        args = shlex.split(line)
        output, source = args[args.index("-o") + 1], args[-1]
        if (Path(output).parts[0] not in DIRECTORIES or not output.endswith(".o") or
                not source.endswith(".c") or not (build / source).is_file() or output in plan):
            raise SystemExit(f"unexpected FFmpeg compile command {line}")
        flags = list(dict.fromkeys(arg for arg in args if arg.startswith(("-I", "-D", "-U"))))
        if not output.startswith("fftools/") and (
                "-DHAVE_AV_CONFIG_H" not in flags or not any(f.startswith("-DBUILDING_") for f in flags)):
            raise SystemExit(f"missing build flags for {source}")
        plan[output] = [source, flags]
    counts = Counter(Path(obj).parts[0] for obj in plan)
    if set(counts) != set(DIRECTORIES) or len(plan) < 1800:
        raise SystemExit(f"incomplete FFmpeg build plan {counts}")
    return plan, cli.tool_plan(commands, plan, LIBRARIES)


def prepare(src, root):
    build = root / "clang"
    build.mkdir()
    run([src / "configure", *CONFIGURE], build, timeout=360)
    config = (build / "config.h").read_text()
    for key in ("HAVE_PTHREADS", "HAVE_FAST_FLOAT16", "CONFIG_AVCODEC", "CONFIG_AVFILTER",
                "CONFIG_FFMPEG", "CONFIG_FFPROBE"):
        if f"#define {key} 1\n" not in config:
            raise SystemExit(f"FFmpeg did not enable {key}")
    plan, tools = compile_plan(build)
    print(f"Building the Clang reference for {len(plan)} C files", flush=True)
    run(["make", "-j2"], build, timeout=1800)
    actual = {str(p.relative_to(build)) for lib in DIRECTORIES for p in (build / lib).rglob("*.o")}
    if set(plan) != actual:
        raise SystemExit(f"objects differ from FFmpeg's make plan {sorted(set(plan) ^ actual)}")
    run([*CLANG, "-std=c17", "-O1", "-ffp-contract=off", "-Wall", "-Wextra", "-Werror",
         "-I.", "-Isrc", "-c", DRIVER, "-o", "roundtrip.o"], build)
    (root / "plan.json").write_text(json.dumps(plan, indent=2))
    (root / "tools.json").write_text(json.dumps(tools, indent=2))
    return plan


def prepare_stage(src, level):
    # Publish only completed, independent builds. An interrupted configure
    # leaves the previously prepared tree usable by Xcode.
    STAGE.mkdir(parents=True, exist_ok=True)
    root = Path(tempfile.mkdtemp(dir=STAGE, prefix="build-"))
    prepare(src, root)
    (root / "optimization").write_text(level + "\n")
    marker = root / "ready"
    marker.write_text(root.name + "\n")
    marker.replace(STAGE / "current")
    print(f"Prepared {root} for -O{level}", flush=True)


def partition(plan):
    parts = {g: [] for g in GROUPS}
    for name in DIRECTORIES:
        members = sorted(p for p in plan if Path(p).parts[0] == name)
        labels = SPLITS.get(name, ("Core",))
        for i, label in enumerate(labels):
            parts[label].extend(members[i::len(labels)])
    if Counter(p for members in parts.values() for p in members) != Counter(plan.keys()):
        raise SystemExit("incomplete FFmpeg test partition")
    parts["Core"].append("roundtrip.o")
    return parts


def output_dir(root, mode, level):
    # Ignore old shards after a compiler or harness edit, and never mix
    # CPU-produced objects into a Metal validation run.
    digest = hashlib.sha256()
    for path in [DRIVER, Path(__file__), Path(cli.__file__), *sorted((ROOT / "src").iterdir())]:
        if path.suffix in (".h", ".mm", ".metal", ".py", ".c"):
            digest.update(path.name.encode())
            digest.update(path.read_bytes())
    return root / f"{mode[2:]}-O{level}-{digest.hexdigest()[:16]}"


def exported_objects(paths, cwd):
    result = run(["xcrun", "nm", "-gjU", *paths], cwd)
    return Counter(line for line in result.stdout.splitlines() if line.startswith(b"_"))


def compile_group(root, output, plan, group, objects, cc, mode, level):
    build = root / "clang"
    output.mkdir(exist_ok=True)
    commands = defaultdict(list)
    for obj in objects:
        if obj == "roundtrip.o":
            source, flags = str(DRIVER), ["-I.", "-Isrc"]
        else:
            source, flags = plan[obj]
        target = output / obj
        if target.stem != Path(source).stem and obj != "roundtrip.o":
            raise SystemExit(f"unexpected object mapping {source} to {obj}")
        target.parent.mkdir(parents=True, exist_ok=True)
        commands[target.parent, tuple(flags)].append(source)
    jobs = []
    done = output / (group + ".ok")
    if done.exists():
        done.unlink()
    for (directory, flags), sources in commands.items():
        args = ["--batch-size", "32", "-std=gnu99", "-Wno-pointer-sign", "--stats", f"-O{level}", *flags]
        if sources == [str(DRIVER)]:
            args += ["-c", str(DRIVER), "-o", str(output / "roundtrip.o")]
        else:
            inputs = output / f"{group}-{len(jobs)}.txt"
            inputs.write_text("".join(path + "\n" for path in sources))
            args += ["--outdir", str(directory), "@" + str(inputs)]
        jobs.append(args)
    # Every request runs in the build directory used by make. The worker
    # keeps the device and pipelines alive across different include flags.
    requests = "".join(json.dumps(job) + "\n" for job in jobs)
    result = subprocess.run([cc, mode, "--worker"], cwd=build, text=True, input=requests,
                            capture_output=True, timeout=1800)
    replies = [json.loads(line) for line in result.stdout.splitlines()]
    if result.returncode or len(replies) != len(jobs):
        raise SystemExit(f"worker failed in {group} after {len(replies)}/{len(jobs)} requests\n{result.stderr[-1600:]}")
    for args, reply in zip(jobs, replies):
        if reply["status"] or (mode == "--verify" and reply["pipelines"] < 14):
            raise SystemExit(f"{group} {args[-2:]} failed\n{reply['stderr'][:1800]}")
        if (" constant folds" in reply["stderr"]) != (int(level) >= 2):
            raise SystemExit(f"{group} unexpected constant folding statistics for -O{level}")
    expected = exported_objects([build / p for p in objects], root)
    actual = exported_objects([output / p for p in objects], root)
    if not actual or expected != actual:
        raise SystemExit(f"{group} export mismatch {expected-actual} missing, {actual-expected} extra")
    done.write_text(f"{len(objects)}\n")
    print(f"ok   {group}, {len(objects)} files {mode} -O{level}, {sum(actual.values())} exported definitions", flush=True)

# Encoder, lossless input format, container and requested codec threads.
VIDEOS = [
    "ffv1 bgra nut 1",
    "ffv1 gbrp16le nut 3",
    "ffv1 gray nut 1",
    "ffv1 gray16le matroska 1",
    "ffv1 yuv420p matroska 1",
    "ffv1 yuv420p matroska 3",
    "ffv1 yuv420p nut 1",
    "ffv1 yuv420p nut 3",
    "ffv1 yuv422p avi 3",
    "ffv1 yuv444p avi 1",
    "ffv1 yuv444p16le matroska 1",
    "ffvhuff gray16le nut 1",
    "ffvhuff yuv420p nut 1",
    "ffvhuff yuv444p avi 3",
    "huffyuv bgra matroska 1",
    "huffyuv yuv422p avi 3",
    "jpeg2000 rgb24 matroska 1",
    "jpeg2000 rgb24 mov 1",
    "jpeg2000 yuv444p matroska 3",
    "ljpeg bgr24 nut 1",
    "magicyuv gbrap matroska 1",
    "magicyuv gbrp avi 3",
    "magicyuv yuv420p matroska 1",
    "qtrle argb mov 1",
    "qtrle rgb24 mov 1",
    "rawvideo bgr24 avi 1",
    "rawvideo gray16le nut 1",
    "rawvideo rgb24 mov 1",
    "rawvideo yuv420p nut 3",
    "utvideo gbrp avi 1",
    "utvideo yuv420p avi 3",
    "utvideo yuv422p matroska 1",
    "v408 yuva444p mov 1",
]


def archive(root, output, plan, cc, mode):
    names = 0
    libs = {}
    for lib in LIBRARIES:
        objects = [output / obj for obj in plan if Path(obj).parts[0] == lib]
        members = output / f"{lib}.txt"
        members.write_text("".join(str(obj) + "\n" for obj in objects))
        expected = root / "clang" / lib / (lib + ".a")
        actual = output / (lib + ".a")
        run([cc, mode, "--emit-archive", actual, "@" + str(members)], root)
        public = exports(actual)
        if not public or public != exports(expected):
            raise SystemExit(f"{lib} archive has different exports")
        libs[lib] = (expected, actual)
        names += len(public)
    count = sum(not obj.startswith("fftools/") for obj in plan)
    print(f"ok   {count} FFmpeg library sources, {len(libs)} archives, {names} matching exported definitions", flush=True)
    return libs


def programs(root, output, libs, cc, mode):
    drivers = (root / "clang/roundtrip.o", output / "roundtrip.o")
    for obj, linker in enumerate([CLANG, [cc, mode]]):
        for selected in (0, 1):
            exe = output / f"caller{obj}-libs{selected}"
            run([*linker, drivers[obj], *(pair[selected] for pair in libs.values()), *FRAMEWORKS, "-o", exe], root)
            yield exe
    # Force all members of each CMetal archive into a program linked
    # against the six other Clang archives. Loading all seven forcibly at
    # once duplicates half2float.o in libswscale and libavcodec upstream.
    for lib, (_, target) in libs.items():
        exe = output / f"force-{lib}"
        others = [pair[0] for name, pair in libs.items() if name != lib]
        run([*CLANG, drivers[0], "-Xlinker", "-force_load", "-Xlinker", target,
             *others, *FRAMEWORKS, "-o", exe], root)
        yield exe


def validate(root, output, plan, parts, cc, mode):
    missing = [g for g in parts if not (output / f"{g}.ok").is_file()]
    if missing:
        raise SystemExit(f"missing {mode} groups for current compiler sources {missing}")
    libs = archive(root, output, plan, cc, mode)
    cases = [(), ("filters", "1"), ("filters", "3"), ("impulses",)]
    cases += [tuple(case.split()) for case in VIDEOS]
    reference = {}
    builds = 0
    for exe in programs(root, output, libs, cc, mode):
        for args in cases:
            data = run([exe, *args], root).stdout
            if args not in reference:
                if not data:
                    raise SystemExit(f"no output from {args}")
                reference[args] = data
            elif reference[args] != data:
                expected = reference[args]
                offset = next((i for i, (a, b) in enumerate(zip(data, expected)) if a != b),
                              min(len(data), len(expected)))
                raise SystemExit(f"{exe.name} {args} differs at byte {offset} "
                                 f"{data[offset:offset+16]!r} vs {expected[offset:offset+16]!r}")
        builds += 1
    registry = Counter(line.split()[0] for line in reference[()].decode().splitlines())
    if (registry["codec"] < 600 or registry["filter"] < 400 or registry["parser"] < 50 or
            registry["input"] < 300 or registry["output"] < 150 or registry["bsf"] < 40):
        raise SystemExit(f"incomplete FFmpeg registry {registry}")
    cropped = reference[("filters", "1")]
    if len(cropped) != 7 * 68 * 42 * 3 // 2 or cropped != reference[("filters", "3")]:
        raise SystemExit("incorrect filter graph output")
    if len(reference[("impulses",)]) != 480 * 2 * 2:
        raise SystemExit("incorrect resampler output")
    size = sum(len(reference[args]) for args in cases if len(args) == 4)
    for args in cases:
        if len(args) == 4:
            data = reference[args]
            if not (data.startswith((b"RIFF", b"nut/multimedia", b"\x1aE\xdf\xa3")) or data[4:8] == b"ftyp"):
                raise SystemExit(f"unrecognized container from {args}")
    print(f"ok   {dict(registry)} identical across {builds} builds")
    print(f"ok   {len(VIDEOS)} lossless streams, {7 * len(VIDEOS)} decoded frames, {size:,} identical container bytes")
    print("ok   one and three filter threads, cropped and flipped pixels, resampler impulses and delay")
    cli.check_programs(root, output, cli.programs(root, output, libs, cc, mode, FRAMEWORKS))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("-O", choices=LEVELS, dest="level",
                        help="CMetal optimization level, also saved by --prepare for Xcode groups")
    mode_group = parser.add_mutually_exclusive_group()
    mode_group.add_argument("--verify", action="store_true")
    mode_group.add_argument("--cpu", action="store_true")
    staged = parser.add_mutually_exclusive_group()
    staged.add_argument("--prepare", action="store_true", help="prepare a persistent native build for selected Xcode tests")
    staged.add_argument("--group", choices=GROUPS, help="compile one group from the prepared build")
    staged.add_argument("--combine", action="store_true", help="link and check completed groups")
    args = parser.parse_args()
    src = Path(os.getenv("FFMPEG_SRC", ROOT / "build/upstream/ffmpeg-7.1")).resolve()
    cc = Path(os.getenv("CMETAL", ROOT / "build/cmetal")).resolve()
    mode = "--verify" if args.verify else "--cpu"
    level = args.level or "1"
    if args.group or args.combine:
        marker = STAGE / "current"
        if not marker.exists():
            parser.error("run make prepare-ffmpeg-full before running individual groups")
        root = STAGE / marker.read_text().strip()
        if not (root / "tools.json").is_file():
            parser.error("rerun make prepare-ffmpeg-full to include ffmpeg and ffprobe")
        plan = json.loads((root / "plan.json").read_text())
        selected = root / "optimization"
        if not args.level and selected.is_file():
            level = selected.read_text().strip()
            if level not in LEVELS:
                parser.error(f"invalid optimization level in {selected}")
        output, parts = output_dir(root, mode, level), partition(plan)
        if args.group:
            compile_group(root, output, plan, args.group, parts[args.group], cc, mode, level)
        else:
            validate(root, output, plan, parts, cc, mode)
            print(f"CMetal command-line tools in {output}")
        return
    if not (src / "configure").is_file():
        parser.error(f"FFmpeg 7.1 missing at {src}. Run make fetch-ffmpeg or set FFMPEG_SRC.")
    if args.prepare:
        prepare_stage(src, level)
        return
    with tempfile.TemporaryDirectory(prefix="cmetal-ffmpeg-full-") as tmp:
        root = Path(tmp)
        plan = prepare(src, root)
        parts = partition(plan)
        output = output_dir(root, mode, level)
        for group, objects in parts.items():
            compile_group(root, output, plan, group, objects, cc, mode, level)
        validate(root, output, plan, parts, cc, mode)


if __name__ == "__main__":
    main()
