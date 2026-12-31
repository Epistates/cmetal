"""Bootstrap stock TinyCC on Darwin arm64 and compare with Apple Clang."""
import argparse
import os
from pathlib import Path
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]
REV = "ec246b34fea6d0ff5851f954194a9cfa392067ce"
CLANG = ["xcrun", "clang", "-arch", "arm64"]
LINK = ["-lm", "-ldl", "-lpthread"]
SOURCES = (
    "tcc", "libtcc", "tccpp", "tccgen", "tccdbg", "tccelf", "tccasm", "tccrun",
    "arm64-gen", "arm64-link", "arm64-asm", "tccmacho",
)
RUNTIME = ("lib-arm64.c", "stdatomic.c", "atomic.S", "builtin.c", "alloca.S", "alloca-bt.S", "tcov.c")
CASES = (
    "03_struct", "07_function", "22_floating_point", "70_floating_point_literals",
    "73_arm64", "77_push_pop_macro", "78_vla_label", "79_vla_continue", "80_flexarray",
    "84_hex-float", "90_struct-init", "92_enum_bitfield", "93_integer_promotion",
    "94_generic", "95_bitfields", "97_utf8_string_literal", "109_float_struct_calling",
    "121_struct_return", "122_vla_reuse", "123_vla_bug", "131_return_struct_in_reg",
    "135_func_arg_struct_compare", "137_funcall_struct_args", "138_arm64_encoding",
    "140_arm64_extasm", "142_int_conversion", "143_void_expr",
)

# These single-file programs also build directly with Apple Clang and
# CMetal and have platform-independent stdout under the default options.
DIRECT = (
    "00_assignment", "01_comment", "02_printf", "04_for", "05_array", "06_case", "07_function",
    "08_while", "09_do_while", "10_pointer", "11_precedence", "12_hashdefine", "13_integer_literals",
    "14_if", "15_recursion", "16_nesting", "18_include", "19_pointer_arithmetic",
    "20_pointer_comparison", "21_char_array", "22_floating_point", "23_type_coercion",
    "24_math_library", "25_quicksort", "26_character_constants", "27_sizeof", "28_strings",
    "29_array_address", "30_hanoi", "31_args", "32_led", "37_sprintf", "40_stdio", "41_hashif",
    "42_function_pointer", "43_void_param", "44_scoped_declarations", "45_empty_for", "46_grep",
    "47_switch_return", "48_nested_break", "49_bracket_evaluation", "50_logical_second_arg",
    "51_static", "52_unnamed_enum", "54_goto", "55_lshift_type", "61_integers", "64_macro_nesting",
    "67_macro_concat", "72_long_long_constant", "77_push_pop_macro", "78_vla_label",
    "79_vla_continue", "84_hex-float", "86_memory-model", "87_dead_code", "88_codeopt",
    "89_nocode_wanted", "91_ptr_longlong_arith32", "92_enum_bitfield", "93_integer_promotion",
    "94_generic", "97_utf8_string_literal", "103_implicit_memmove", "105_local_extern",
    "109_float_struct_calling", "110_average", "111_conversion", "118_switch", "121_struct_return",
    "122_vla_reuse", "123_vla_bug", "124_atomic_counter", "130_large_argument", "131_return_struct_in_reg",
    "134_double_to_signed", "135_func_arg_struct_compare",
    "136_atomic_gcc_style", "142_int_conversion", "143_void_expr", "144_tls", "151_atomic_header",
    "153_large_struct_args", "156_typeof_unqual", "161_vla", "163_const_struct_member",
)
# These programs use platform-dependent formatting, have void main,
# or depend on the target ABI. Darwin's packed field placement in test
# 95 differs from upstream for two cases with explicit alignment.
# Test 33's fixture also contains a TinyCC compiler warning.
# Compare their raw output to Apple Clang separately.
CLANG_OUTPUT = (
    "33_ternary_op", "38_multiple_array_index", "70_floating_point_literals", "71_macro_empty_arg",
    "76_dollars_in_identifiers", "95_bitfields", "137_funcall_struct_args",
)

# Apple Clang rejects the composite VLA assertion in test 100 and the
# return-qualifier redeclarations in 150. Keep these upstream checks
# independent of the direct comparison with Clang.
UPSTREAM_ONLY = ("100_c99array-decls", "150_return_qualifiers")


def run(cwd, *args, timeout=90, allow_void=False):
    result = subprocess.run(args, cwd=cwd, capture_output=True, timeout=timeout)
    if result.returncode and not (allow_void and result.returncode > 0):
        raise RuntimeError(f"{args} returned {result.returncode}\n"
                           + (result.stdout + result.stderr).decode(errors="replace"))
    return result


def equal(a, b):
    if a.read_bytes() != b.read_bytes():
        raise AssertionError(f"Different bytes in {a} and {b}")


def native(binary):
    # MH_MAGIC_64, CPU_TYPE_ARM64. TinyCC's Darwin target deliberately
    # uses ELF for intermediate objects, then links Mach-O executables.
    if binary.read_bytes()[:8] != bytes.fromhex("cffaedfe0c000001"):
        raise AssertionError(f"Expected an arm64 Mach-O executable at {binary}")


def build(src, work, driver):
    work.mkdir()
    run(work, src / "configure", "--cc=clang")
    flags = [*driver, "-std=gnu99", "-I", work]
    run(work, *flags, "-DC2STR", src / "conftest.c", "-o", "c2str", timeout=480)
    run(work, "./c2str", src / "include/tccdefs.h", "tccdefs_.h")
    # Use the default upstream split and its single-translation-unit form.
    for names, extra in ((SOURCES[:2], ["-DONE_SOURCE=0"]), (SOURCES[2:], [])):
        run(work, *flags, *extra, "-c", *(src / (name + ".c") for name in names), timeout=480)
    run(work, "xcrun", "ar", "rcs", "libtcc.a", *(name + ".o" for name in SOURCES[1:]))
    run(work, *CLANG, "tcc.o", "libtcc.a", *LINK, "-flat_namespace", "-o", "tcc")
    run(work, *flags, "-c", src / "tcc.c", "-o", "single.o", timeout=480)
    run(work, *CLANG, "single.o", *LINK, "-flat_namespace", "-o", "single")
    for name in ("tcc", "single"):
        native(work / name)
        result = run(work, work / name, "-v")
        if b"AArch64 Darwin" not in result.stdout + result.stderr:
            raise AssertionError("Expected TinyCC to target AArch64 Darwin")


def bootstrap(src, work):
    tcc = work / "tcc"
    for name in RUNTIME:
        run(work, tcc, "-c", src / "lib" / name, "-o", Path(name).with_suffix(".o"),
            "-B" + str(src), "-I.")
    run(work, tcc, "-ar", "rcs", "libtcc1.a", *(Path(name).with_suffix(".o") for name in RUNTIME))
    flags = ["-B" + str(work), "-I" + str(src / "include"), "-I" + str(work), "-I" + str(src)]
    for compiler in ("tcc", "single"):
        run(work, work / compiler, *flags, "-c", src / "tcc.c", "-o", compiler + "-self.o")
    equal(work / "tcc-self.o", work / "single-self.o")
    # Use identical basenames. The ad hoc signature can encode the name.
    for level in ("second", "third"):
        dest = work / level
        dest.mkdir()
        run(work, tcc, *flags, src / "tcc.c", *LINK, "-o", dest / "tcc")
        tcc = dest / "tcc"
        native(tcc)
    equal(work / "second/tcc", work / "third/tcc")
    run(work, tcc, *flags, src / "tests/tcctest.c", "-o", "tcctest")
    native(work / "tcctest")
    return run(work, "./tcctest").stdout, flags


def direct_tests(tests, base, compiler):
    # Keep the test programs and test 40's temporary files separate from
    # the compiler build. Submit all source files in one driver invocation.
    cases = DIRECT + CLANG_OUTPUT
    reference = {}
    for label, tool in (("clang", [*CLANG, "-w", "-O0"]), ("cmetal", compiler)):
        work = base / label / "direct-tests"
        work.mkdir()
        programs = cases
        batch = cases + UPSTREAM_ONLY
        if label == "clang":
            # Only the unprefixed typeof_unqual needs C23 mode.
            batch = [name for name in cases if name != "156_typeof_unqual"]
            run(work, *tool, "-std=gnu23", "-c", tests / "156_typeof_unqual.c")
        else:
            programs = batch
        run(work, *tool, "-std=gnu99", "-c", *(tests / (name + ".c") for name in batch), timeout=480)
        for name in programs:
            args = []
            if name == "31_args":
                args = ["arg" + str(i) for i in range(1, 6)]
            if name == "46_grep":
                # Upstream grep prints the exact spelling of the input path.
                (work / "46_grep.c").write_bytes((tests / "46_grep.c").read_bytes())
                args = [r"[^* ]*[:a:d: ]+\:\*-/: $", "46_grep.c"]
            run(work, *CLANG, name + ".o", "-o", name)
            output = run(work, work / name, *args, allow_void=name == "137_funcall_struct_args")
            if label == "clang":
                reference[name] = output.stdout
            if output.stderr or (name in cases and output.stdout != reference[name]):
                raise AssertionError(f"{label} output mismatch in {name}")
            if name not in CLANG_OUTPUT and output.stdout != (tests / (name + ".expect")).read_bytes():
                raise AssertionError(f"{label} and upstream output differ in {name}")
    print(f"ok   {len(cases)} programs compiled directly by CMetal and Clang, {len(DIRECT)} also match upstream bytes")
    print(f"ok   {len(UPSTREAM_ONLY)} additional CMetal programs match upstream expectations")


def thread_tests(tests, base, compiler):
    # Test each direction across an object boundary and a dylib boundary.
    # The two halves of each upstream program use the same source file.
    work = base / "thread-tests"
    work.mkdir()
    tools = {"clang": [*CLANG, "-w", "-O0"], "cmetal": compiler}
    for name in ("146_tls_extern", "147_tls_shared"):
        src = tests / (name + ".c")
        expected = (tests / (name + ".expect")).read_bytes()
        libraries = {}
        for label, tool in tools.items():
            run(work, *tool, "-std=gnu99", "-c", src, "-o", label + "-app.o")
            provider = label + "-defs.o"
            run(work, *tool, "-std=gnu99", "-DDEFS", "-c", src, "-o", provider)
            if name == "147_tls_shared":
                dylib = work / (label + ".dylib")
                run(work, *CLANG, "-dynamiclib", provider, "-o", dylib)
                provider = dylib
            libraries[label] = provider
        for caller in tools:
            for label, provider in libraries.items():
                run(work, *CLANG, caller + "-app.o", provider, "-o", "app")
                result = run(work, "./app")
                if result.stderr or result.stdout != expected:
                    raise AssertionError(f"{name} output mismatch in {caller} with {label} provider")
    print("ok   upstream thread-local variables, 8 object and shared-library combinations")


def validate(src, base, compiler):
    clang, cmetal = base / "clang", base / "cmetal"
    build(src, clang, [*CLANG, "-O2"])
    build(src, cmetal, compiler)
    equal(clang / "tccdefs_.h", cmetal / "tccdefs_.h")
    print(f"ok   TinyCC generator, {len(SOURCES)} files, libtcc.a and single-file build", flush=True)

    expected, options = bootstrap(src, clang)
    actual, flags = bootstrap(src, cmetal)
    for path in ("libtcc1.a", "tcc-self.o", "second/tcc", "third/tcc", "tcctest"):
        equal(clang / path, cmetal / path)
    run(clang, *CLANG, "-I.", "-I", src, "-w", "-O0", "-std=gnu99", "-fno-omit-frame-pointer",
        src / "tests/tcctest.c", "-o", "direct")
    reference = run(clang, "./direct").stdout
    if not reference or actual != expected or actual != reference:
        raise AssertionError("TinyCC and Clang disagree on tcctest.c")
    print(f"ok   byte-identical second and third compilers, {len(actual.splitlines())} tcctest lines", flush=True)

    tests = src / "tests/tests2"
    for name in CASES:
        # Relative source names keep the upstream diagnostic text intact.
        # Write all objects, executables and scratch files outside the checkout.
        obj = name + ".o"
        run(tests, clang / "tcc", *options, "-w", "-c", name + ".c", "-o", clang / obj)
        compile_flags = [] if name == "03_struct" else ["-w"]
        result = run(tests, cmetal / "tcc", *flags, *compile_flags, "-c", name + ".c", "-o", cmetal / obj)
        equal(clang / obj, cmetal / obj)
        run(cmetal, "./tcc", *flags, obj, "-o", name)
        native(cmetal / name)
        # Test 137 declares void main(void) and leaves the status unspecified.
        output = run(cmetal, cmetal / name, allow_void=name == "137_funcall_struct_args")
        if output.stderr or result.stderr + output.stdout != (tests / (name + ".expect")).read_bytes():
            raise AssertionError(f"TinyCC output mismatch in {name}")
    print(f"ok   {len(CASES)} upstream programs, identical objects and expected output including arm64 assembly")
    direct_tests(tests, base, compiler)
    thread_tests(tests, base, compiler)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--verify", action="store_const", dest="mode", const="--verify")
    mode.add_argument("--cpu", action="store_const", dest="mode", const="--cpu")
    parser.add_argument("--keep", action="store_true", help="keep the bootstrap tree under build")
    args = parser.parse_args()
    src = Path(os.getenv("TINYCC_SRC", ROOT / "build/upstream" / ("tinycc-" + REV))).resolve()
    if not (src / "tests/tcctest.c").is_file():
        parser.error("Run make fetch-tinycc or set TINYCC_SRC to a TinyCC checkout")
    compiler = [Path(os.getenv("CMETAL", ROOT / "build/cmetal")).resolve(), args.mode]
    print(f"Testing {src} with cmetal {compiler[1]}", flush=True)
    if args.keep:
        base = Path(tempfile.mkdtemp(prefix="tinycc-", dir=ROOT / "build"))
        print(f"Keeping bootstrap products in {base}", flush=True)
        validate(src, base, compiler)
    else:
        with tempfile.TemporaryDirectory(prefix="cmetal-tinycc-") as tmp:
            validate(src, Path(tmp), compiler)


if __name__ == "__main__":
    main()
