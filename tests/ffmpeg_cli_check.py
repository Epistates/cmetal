"""Exercise the FFmpeg 7.1 command-line programs from the full portable build."""
import json
import shlex

from ffmpeg_check import run


def tool_plan(commands, plan, libraries):
    """Use upstream's object lists and link order, including shared fftools code."""
    tools = {}
    for line in commands.splitlines():
        if not line.startswith("clang ") or not any(f" -o {name}_g " in line for name in ("ffmpeg", "ffprobe")):
            continue
        args = shlex.split(line)
        name = args[args.index("-o") + 1][:-2]
        objects = [s for s in args if s.endswith(".o")]
        libs = ["lib" + s[2:] for s in args if s.startswith(("-lav", "-lsw"))]
        if (name in tools or f"fftools/{name}.o" not in objects or set(libs) != set(libraries)
                or any(obj not in plan for obj in objects)):
            raise SystemExit(f"unexpected link command {line}")
        tools[name] = [objects, libs]
    linked = {obj for objects, _ in tools.values() for obj in objects}
    if set(tools) != {"ffmpeg", "ffprobe"} or linked != {obj for obj in plan if obj.startswith("fftools/")}:
        raise SystemExit(f"incomplete FFmpeg command-line build {tools}")
    return tools


def programs(root, output, libs, cc, mode, frameworks):
    build = root / "clang"
    tools = json.loads((root / "tools.json").read_text())
    # Keep FFmpeg's own stripped Clang build as the independent reference.
    yield build
    for caller, libraries in ((0, 1), (1, 0), (1, 1)):
        folder = output if caller == libraries else output / f"tools{caller}-libs{libraries}"
        folder.mkdir(exist_ok=True)
        for name, (objects, order) in tools.items():
            run([cc, mode, *((output if caller else build) / obj for obj in objects),
                 *(libs[lib][libraries] for lib in order), *frameworks, "-o", folder / name], root)
        yield folder


def crop_and_flip(source):
    # testsrc2 has one 80x48 luma plane and two 40x24 chroma planes.
    # Remove two luma pixels per edge, then reverse both axes.
    result = bytearray()
    offset = 0
    for _ in range(9):
        for scale in (1, 2, 2):
            width, height, border = 80 // scale, 48 // scale, 2 // scale
            for row in reversed(range(border, height - border)):
                start = offset + width * row
                result.extend(source[start + border:start + width - border][::-1])
            offset += width * height
    if len(source) != offset or len(result) != 9 * 76 * 44 * 3 // 2:
        raise SystemExit("unexpected raw video dimensions")
    return bytes(result)


def check_programs(root, output, dirs):
    dirs = list(dirs)
    if len(dirs) != 4:
        raise SystemExit("expected all four FFmpeg program and library pairings")
    reference = {}
    frame_size = 76 * 44 * 3 // 2
    raw = ["-pix_fmt", "yuv420p", "-threads", "1", "-f", "rawvideo", "-"]
    expected = None

    def compare(label, data):
        if not data:
            raise SystemExit(f"{label} produced no output")
        if reference.setdefault(label, data) != data:
            raise SystemExit(f"{label} differs from the Clang reference in {folder}")
        return data

    for index, folder in enumerate(dirs):
        ffmpeg = [folder / "ffmpeg", "-nostdin", "-hide_banner", "-v", "error"]
        ffprobe = [folder / "ffprobe", "-v", "error"]
        for key in ("-decoders", "-encoders", "-formats", "-filters"):
            compare(key, run([*ffmpeg, key], root).stdout)
        versions = json.loads(compare("versions", run([*ffprobe, "-show_versions", "-of", "json"], root).stdout))
        if versions["program_version"]["version"] != "7.1" or len(versions["library_versions"]) != 7:
            raise SystemExit("unexpected FFmpeg program or library version list")

        source = ["-f", "lavfi", "-i", "testsrc2=size=80x48:rate=8", "-frames:v", "9"]
        pixels = compare("testsrc2", run([*ffmpeg, *source, *raw], root).stdout)
        if index == 0:
            expected = crop_and_flip(pixels)
        video = output / f"video{index}.mkv"
        run([*ffmpeg, "-filter_threads", "3", *source, "-vf", "crop=76:44:2:2,hflip,vflip",
             "-pix_fmt", "yuv420p", "-flags", "+bitexact", "-fflags", "+bitexact", "-threads", "1",
             "-c:v", "ffv1", "-level", "3", "-g", "3", "-y", video], root)
        compare("FFV1 Matroska", video.read_bytes())

    # All four files were checked byte for byte. Feed the all-MetalC file
    # to Clang and the Clang file to the other three pairs.
    for index, folder in enumerate(dirs):
        video = output / ("video0.mkv" if index else "video3.mkv")
        ffmpeg = [folder / "ffmpeg", "-nostdin", "-v", "error"]
        result = run([folder / "ffprobe", "-v", "error", "-select_streams", "v", "-show_frames",
                      "-show_entries", "stream=codec_name,width,height,pix_fmt,time_base,r_frame_rate:"
                      "frame=pts,width,height,pix_fmt", "-of", "json", video], root)
        info = json.loads(compare("ffprobe frames", result.stdout))
        shape = {"width": 76, "height": 44, "pix_fmt": "yuv420p"}
        if (info["frames"] != [dict(shape, pts=i * 125) for i in range(9)] or
                info["streams"] != [dict(shape, codec_name="ffv1", time_base="1/1000", r_frame_rate="8/1")]):
            raise SystemExit(f"incorrect frame metadata from {folder}")
        decoded = run([*ffmpeg, "-threads", "3", "-i", video, *raw], root).stdout
        seek = run([*ffmpeg, "-ss", "0.375", "-i", video, "-frames:v", "3", *raw], root).stdout
        if decoded != expected or seek != expected[3 * frame_size:6 * frame_size]:
            raise SystemExit(f"incorrect decoded pixels or seek from {folder}")
    print(f"ok   ffmpeg and ffprobe in four builds, 9 frames, {len(expected):,} filtered bytes, "
          "frame metadata and exact three-frame seek")
