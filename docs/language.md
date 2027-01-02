# C language support

[CMetal](../README.md) · [All guides](../README.md#documentation)

Run commands from the project root.

- [Language boundary](#language-boundary)
- [Use C23](#use-c23)
- [GNU extensions and built-ins](#gnu-extensions-and-built-ins)
- [Preprocess a file](#preprocess-a-file)

## Language boundary

CMetal implements subsets of C99, C11, C17 and [C23](#use-c23). Treat it as a research compiler. For interoperability, put prototypes and type definitions in a common header and test the resulting calls against Clang.

The default mode is `-std=c99`. Select `-std=c11` or `-std=c17` (`c18` is an alias) to set `__STDC_VERSION__` and enable prefixed Unicode literals and the corresponding header declarations. The GNU variants `gnu99`, `gnu11`, `gnu17` and `gnu23` also enable the GNU extensions described here. The last `-std` option takes precedence. Several later features including `_Generic`, `_Static_assert` and `_Thread_local` are accepted in all modes.

In C11 and later modes the built-in headers expose `max_align_t`, `aligned_alloc`, `timespec_get`, `quick_exit` and `at_quick_exit`. The `noreturn` macro in `<stdnoreturn.h>` expands to `_Noreturn`. CMetal checks that the specifier applies to a function. A function so declared must never return to its caller. The compiler does not prove this property or remove code after such a call.

| Supported | Details |
| --- | --- |
| Functions | File and block prototypes, [non-prototype declarations and identifier-list definitions](examples.md#call-a-function-declared-with-empty-parentheses), `__func__` and `__FUNCTION__`, recursion, cross-file calls, function typedefs, callbacks including returned function pointers, variadic functions, up to 32 fixed parameters and up to 128 arguments including variadic values within the expression stack limit and scalar, pointer, aggregate or `void` results |
| Types | `_Bool`, signed and unsigned integers through 64 bits, `_Float16`, `float`, `double`, `long double`, C99 `_Complex` types, four pointer levels, `const`, `volatile`, `restrict`, named and anonymous enums, file and block typedefs |
| Records | Structs and unions, anonymous members, nested definitions, forward declarations, [packed layouts](examples.md#read-a-packed-record), integer bit-fields, `.` and `->`, value copies and by-value calls |
| Storage | File and block `static` and `extern`, [thread-local storage](examples.md#keep-a-separate-value-in-each-thread), `auto`, `register`, zero-initialized storage, read-only constants, weak symbols, visibility, aliases, assembler labels, alignment through 4,096 bytes (16 for thread-local storage) and named sections |
| Arrays | Flexible array members, inferred bounds, fixed and variable inner dimensions, variable-length automatic arrays and block typedefs, pointers to rows of known, variable or unknown bound, qualified parameters and `static` minimum bounds |
| Initialization | Nested brace lists, omitted record braces for scalar literals and casts, field and index designators, string initialization, block-scope compound literals, file-scope literal addresses and static relocations |
| Expressions | Arithmetic, comparisons, shifts, bitwise operations, casts, updates, assignments, short-circuit logic, `?:`, comma, `_Generic`, `typeof`, `typeof_unqual`, `sizeof`, `_Alignof`, `offsetof` and `__builtin_bswap16/32/64` |
| Statements | Blocks, declaration lists, `if`/`else`, `switch` with optional GNU case ranges, loops, `break`, `continue`, labels, `goto`, GNU computed `goto`, GNU statement expressions and `return` |
| Assembly | [Arm64 inline assembly](examples.md#use-arm64-assembly), flag outputs, memory operands, direct calls, `asm goto` and file-scope leaf functions |
| Assertions | `_Static_assert` and the `<assert.h>` spelling `static_assert` at file, block and record scope |
| Source | ASCII identifiers, byte and `L`-prefixed wide literals, [Unicode literals](examples.md#utf-8-utf-16-and-utf-32-literals) in C11 and later modes, adjacent strings, `\u` and `\U` escapes encoded as UTF-8 in byte strings, line and block comments, file/line/column diagnostics |

Use `static inline` for a helper private to a file. With external linkage, a body declared only with `inline` needs a separate external definition if called. An `extern inline` or a declaration without `inline` in the same translation unit makes the definition externally visible. CMetal checks the body and preserves external calls. Both `static` and `static inline` helpers can be inlined.

Known limits include the optional `_Imaginary` type, integer complex extensions, arbitrarily nested declarators, SIMD assembly and most GNU attributes. The compiler resolves file-scope names across the whole translation unit and emits zero on fallthrough. It assumes defined C behavior, including valid pointers and in-bounds accesses. String literals use read-only storage. Copy into a `char[]` or `wchar_t[]` before modifying text.

A file containing only declarations produces an object with no definitions. CMetal enforces the following resource limits.

| Resource | Limit |
| --- | --- |
| Source | 16 MiB per file, before and after preprocessing. Up to 2,048 inputs per group, including up to 256 roots that need preprocessing. Each preprocessing store holds up to 1,024 files in 32 MiB and tracks up to 1,024 distinct successful disk probes |
| Symbols and types | 16,384 symbols, 2,048 combined typedefs and enumerators, 128 enum types, 512 struct or union types, 4,096 total fields, 512 callback signatures and up to 512 distinct callback pairs per compatibility check |
| Function | 131,072 body tokens, 192 live locals including parameters, 64 control frames, 96 pending operators, 128 temporary slots |
| Fixed local storage | 512 KiB for arrays, aggregates and compound literals per function, with each allocation rounded up to eight bytes and additional padding to meet each requested alignment |
| Layout | 128 MiB per record or fixed inner row, eight explicit dimensions, 256 shared row types, 64 additional row types, 64 runtime row sizes and 64 variable typedefs per function, 32 custom Mach-O sections per file |
| Initialization | 64 levels of braces, up to 1,024 tracked union subobjects and a shared 64 KiB of object coverage for active designated local initializers |
| Calls | 1 MiB per expression for aggregate arguments, volatile snapshots and results. The stack also holds variable-length arrays and recursive calls |
| Assembly | 4,096 ASCII bytes and 64 instructions per template, 16 operands including goto labels, up to ten distinct operand registers before clobbers and nine with goto. Function IR and code limits also apply |

Per translation unit, mutable zero-filled objects can occupy up to 16 MiB. The combined budget for file-backed variables and constants is 64 KiB plus eight times the compiler input length, capped at 1 MiB. The object writer rounds storage to eight bytes, or 16 in a file that defines a static object requiring at least 16-byte alignment. An object with a stronger alignment gets any extra padding before its first byte. These gaps count toward the storage limits. Thread-local templates share these limits with ordinary objects. Each descriptor also uses 24 bytes of the file-backed budget. String literals have separate storage.

## Use C23

Select `-std=c23` or `-std=gnu23` to try the [C23 subset](https://www.open-std.org/jtc1/sc22/wg14/www/docs/n3220.pdf). The aliases `c2x` and `gnu2x` select the same modes. Both report `__STDC_VERSION__ == 202311L`.

```c
#include <stddef.h>
#include <stdbit.h>
#include <stdckdint.h>

static const unsigned char bytes[] = {
#embed "data.bin" limit(1'024) if_empty(0)
};

static_assert(_Generic(nullptr, nullptr_t: 1, default: 0));
int main() {
    auto first = bytes[0];
    typeof_unqual(first) result;
    bool overflow = ckd_add(&result, first, 1);
    return overflow || stdc_count_ones(first) > 8;
}
```

- Declare a scalar constant with `constexpr int n = 8;` or `constexpr auto n = 8;`. Its value is available in bounds, enum values, case labels and static assertions. The object is const qualified and can have an address. File scope gives it internal linkage. Block scope gives it automatic storage unless you add `static`. Use an exactly representable arithmetic initializer or a null pointer. Use a separate declaration for each pointer.
- Use `constexpr` with arrays and previously defined record types. Brace lists, nested designators and character arrays use the same initialization rules as other objects. Each explicit scalar and each string code unit must have an exactly representable constant value. Atomic, volatile and restrict qualified subobjects are excluded, even if omitted from the list. Read a scalar field of a named structure constant with `.` in a constant expression, for example `static_assert(box.upper.x == 8);`. Use a braced list for each nested structure and simple field designators. Array subscripts, anonymous members, union alternatives and chained designators still require runtime access.
- Infer the type of one initialized name with `auto`, including file-scope, static and qualified declarations. Use `typeof` to retain qualifiers or `typeof_unqual` to remove top-level qualifiers.
- Use `bool`, `true`, `false`, `static_assert`, `alignas`, `alignof`, `thread_local` and `nullptr` directly. The type of `nullptr` is distinct from `void *`. Include `<stddef.h>` for `nullptr_t`.
- A declaration like `int f()` specifies zero arguments. A variadic function may use `(...)` alone. Call `va_start(ap)` with just the list or use the earlier two-argument form.
- A function definition can omit parameter names. For example, `int second(int, int b) { return b; }` accepts two arguments. Inside a block, place a label before a declaration or just before the closing brace.
- Give enums a fixed representation, for example `enum Stamp : unsigned short;` and later `enum Stamp : unsigned short { Low, High = 65535 };`. The declaration already specifies the size and alignment. Members have the enum type and must fit the specified integer type. A definition without a fixed type may also use values outside the range of `int`.
- Query `__has_c_attribute(name)` in a preprocessor conditional. Use `[[maybe_unused]]`, `[[deprecated]]`, `[[nodiscard]]` and `[[noreturn]]` on declarations. Place `[[fallthrough]];` directly before the next case or default label in a switch. The compiler checks syntax and function restrictions. These annotations generate no warnings or optimization assumptions. Vendor namespaces and unknown attribute names probe as zero and are rejected on declarations.
- Use `{}` to zero initialize an object, including a variable length array. An array declared without a bound still needs a nonempty initializer to infer its size.
- Write binary integers such as `0b1010'1100` and use apostrophes between digits in integer or floating constants. The `u8` prefix gives character constants and string elements type `unsigned char`, also available as `char8_t` in `<uchar.h>`.
- Use `#elifdef`, `#elifndef` and `__VA_OPT__`. For example, `#define LOG(fmt, ...) printf(fmt __VA_OPT__(,) __VA_ARGS__)` inserts a comma when the expanded arguments contain tokens. GNU modes also accept `__VA_OPT__`.
- The built-in headers provide integer width macros, checked addition, subtraction and multiplication in `<stdckdint.h>`, and the fourteen bit operations in `<stdbit.h>` for unsigned integers from `unsigned char` through `unsigned long long`.

### Embed a file

A quoted resource name searches the source file's directory followed by each `--embed-dir=path` in order. Angle brackets search only those resource directories. The include path is separate. A nonempty resource produces comma-separated integer constants, one per byte, with no trailing zero. Use `limit(n)` to read a prefix, `prefix(...)` and `suffix(...)` to surround nonempty data, and `if_empty(...)` for zero bytes. The double-underscore spellings such as `__limit__` work too.

In a conditional, compare `__has_embed("data.bin")` with `__STDC_EMBED_FOUND__`, `__STDC_EMBED_EMPTY__` or `__STDC_EMBED_NOT_FOUND__`. Successful disk probes and embedded files become Make dependencies. The 16 MiB source limit applies to both the input resource and the expanded C text. A static array also shares the 1 MiB limit for initialized data.

Run `python3 tests/test.py --verify c23` or Xcode’s `testC23` for [cross-compiler calls](../tests/c23.c), macros, resources, bit operations and diagnostics. The C23 subset still omits `_BitInt`, complex `constexpr` objects, `[[unsequenced]]` and `[[reproducible]]`.

## GNU extensions and built-ins

Use [`typeof`](https://gcc.gnu.org/onlinedocs/gcc/Typeof.html) and `typeof_unqual` in `-std=gnu99`, or the [double-underscore spellings](https://clang.llvm.org/docs/LanguageExtensions.html) `__typeof__` and `__typeof_unqual__` in either C mode. The operand can be a type name or an expression. Array dimensions, function signatures and lvalue qualifiers survive. The unqualified form removes top-level qualifiers and atomic qualification while preserving the type pointed to.

```c
const int samples[3] = { 4, 7, 9 };
__typeof_unqual__(samples) scratch = { 0 };
__typeof__(samples[0]) *first = &samples[0];
__typeof__(samples) *whole = &samples;
```

A fixed-type operand such as `typeof(index++)` leaves the variable unchanged. A declaration such as `typeof(int[n++]) buffer;` evaluates the variable bound once. `sizeof(typeof(*row++))` advances the pointer when the row has variable length and execution reaches the expression. The [type query tests](../tests/type_queries.c) cover these side effects and storage for local and static arrays.

Queries in file declarations can use earlier names. Record fields and callback signatures need their types during layout, so use ordinary typedefs or queries on simple type names there. For a pointer to an existing function, write `typeof(fn) *p = fn;`. Some grouped declarators with a computed return type, block externs with a local type operand and custom sections on block statics with deferred types remain unsupported.

With `-std=gnu99`, a [statement expression](https://gcc.gnu.org/onlinedocs/gcc/Statement-Exprs.html) can give a macro local variables and evaluate each argument once.

```c
#define MAX_ONCE(a, b) __extension__ ({ \
    __auto_type left = (a);             \
    __auto_type right = (b);            \
    left > right ? left : right;        \
})

int larger(int x, int y) {
    return MAX_ONCE(x++, y++);
}
```

The last expression statement supplies a value. An empty block or one ending in a declaration or control statement yields `void`. The result of a scalar expression is a value, so `({ x; }) = 3` is invalid. As with any macro, choose names that avoid shadowing the arguments. `__extension__` is accepted as a marker. `__builtin_expect(value, expected)` evaluates both arguments and returns the first as a Darwin `long`. CMetal currently ignores the hint for branch placement.

Use statement expressions in ordinary expressions and automatic initializers inside a function. Jumping in from outside the block is invalid. A `break` in the test of a nested `for` follows GCC's rule and exits the enclosing loop. Apple Clang exits the inner loop in [this test](../tests/compiler_cases/control_flow.py). CMetal restricts labels and jumps in unevaluated operands, and does not support a block directly in a type query, variable array bound, computed jump target or assembly operand. In an integer constant context the early evaluator accepts a single expression statement inside an unevaluated operand.

With `-std=gnu99`, use [`__auto_type`](https://gcc.gnu.org/onlinedocs/gcc/Typeof.html) for one initialized local variable or [a range designator](https://gcc.gnu.org/onlinedocs/gcc/Designated-Inits.html) for consecutive scalar elements. Both endpoints are inclusive. The initializer runs once and the next positional initializer follows the upper bound.

```c
int classify(unsigned char ch) {
    static const int digits[] = { ['0' ... '9'] = 1, ['a' ... 'f'] = 2 };
    __auto_type count = sizeof(digits) / sizeof(digits[0]);
    return ch < count ? digits[ch] : 0;
}
```

The range must be the last designator and select scalar elements, including pointers. CMetal rejects ranges of entire structs or rows. GNU mode also extends [variadic macros](https://gcc.gnu.org/onlinedocs/cpp/Variadic-Macros.html) and enum values.

Use [labels as values](https://gcc.gnu.org/onlinedocs/gcc/Labels-as-Values.html) for dispatch inside a function. For example, `&&negative` is a pointer to the label named `negative`.

```c
int sign(int n) {
    static void *const table[] = { &&negative, &&zero, &&positive };
    goto *table[(n > 0) - (n < 0) + 1];
negative:
    return -1;
zero:
    return 0;
positive:
    return 1;
}
```

Keep destinations in the same function, validate table indices and avoid jumps into the scope of a variably modified declaration. Static tables can also hold offsets such as `&&zero - &&negative`. In GNU mode, adding an integer to a `void *` advances in bytes. See the [interpreter example](../tests/threaded.c) and the [Lua VM test](../tests/lua_check.py).

The following built-ins work in both language modes.

* [Compile-time queries](https://gcc.gnu.org/onlinedocs/gcc/Other-Builtins.html) include `__builtin_types_compatible_p`, `__builtin_choose_expr` and `__builtin_constant_p`. A choice preserves the selected expression's type and lvalue status. The constant probe leaves its operand unevaluated and returns zero if CMetal cannot prove it constant.
* [Checked arithmetic](https://gcc.gnu.org/onlinedocs/gcc/Integer-Overflow-Builtins.html) includes `__builtin_add_overflow`, `__builtin_sub_overflow`, `__builtin_mul_overflow` and the signed and unsigned variants for `int`, `long` and `long long`. Each writes the converted result through the third argument and returns whether the mathematical result fell outside its type.
* [Integer bit queries](https://gcc.gnu.org/onlinedocs/gcc/Bit-Operation-Builtins.html) include `__builtin_ffs`, `clz`, `ctz`, `clrsb`, `popcount` and `parity`, all with the `__builtin_` prefix and optional `l` or `ll` suffix. Pass a nonzero argument to `clz` and `ctz`.
* Floating point predicates include `__builtin_signbit`, `__builtin_isnan`, `__builtin_isinf`, `__builtin_isfinite`, `__builtin_isnormal` and `__builtin_isunordered`. The corresponding `<math.h>` macros evaluate each argument once. The first five take a real floating argument. The last takes two real arguments, at least one floating, and reports whether either is a NaN.
* The [library built-ins](https://gcc.gnu.org/onlinedocs/gcc/Library-Builtins.html) use typed libSystem calls. Put `__builtin_` before `memcpy`, `memmove`, `memset`, `memcmp`, `memchr`, `strlen`, `strcmp`, `strncmp`, `strcpy`, `strchr`, `abort`, `exit`, `malloc`, `calloc`, `realloc`, `free`, `abs`, `labs` or `llabs` to use them without an include. Ordinary C spellings still need a declaration.
* The [function attributes](https://gcc.gnu.org/onlinedocs/gcc-14.3.0/gcc/Common-Function-Attributes.html) `noinline` and `noipa` prevent both local and cross-file inlining. CMetal accepts `noclone` and `no_icf` on functions and has no function cloning or identical code folding pass. It checks that `pure`, `const` and `nothrow` apply to functions and makes no further optimization assumptions from these hints.

## Preprocess a file

The two primes sources share [prime.h](../examples/primes/prime.h). Inspect the expanded source, then build with a smaller limit.

```sh
./build/cmetal --verify -E -DPRIME_LIMIT=20 examples/primes/main.c
./build/cmetal --verify -DPRIME_LIMIT=20 examples/primes/*.c -o build/primes
./build/primes
# 2 3 5 7 11 13 17 19
```

`-E` takes one file and writes normalized text to stdout or `-o path`. It omits line markers and blank lines. `-DNAME` defines an object-like macro as 1. `-DNAME=value` sets its replacement and `-UNAME` removes it. Options apply in order.

Quoted includes search the including file's directory first. Both forms then search `-I` paths, `-isystem` paths and finally the built-in headers. Repeated directories count once, including symlinks. A directory given with both flags keeps its system position.

Use [`__has_include`](https://clang.llvm.org/docs/LanguageExtensions.html#has-include) in a conditional to check a header without reading it. A successful filesystem lookup adds a Make prerequisite. A [wrapper header](https://gcc.gnu.org/onlinedocs/cpp/Wrapper-Headers.html) can use `__has_include_next` and `#include_next` to continue after the directory where it was found.

```c
#if __has_include("config.h")
#include "config.h"
#endif
```

The following headers are built in.

| Built-in headers | Selected declarations |
| --- | --- |
| `<assert.h>`, `<stdalign.h>`, `<stdbool.h>`, `<stddef.h>` | `assert` with `NDEBUG`, `static_assert`, `alignas`, `alignof`, `bool`, `size_t`, `ptrdiff_t`, `wchar_t`, `NULL`, `offsetof` |
| `<limits.h>`, `<stdint.h>`, `<inttypes.h>` | Integer limits and types, `PRI` and `SCN` format macros and `intmax_t` operations |
| `<float.h>`, `<math.h>` | Floating-point limits, classification macros, trigonometry, powers, rounding, `fma`, `frexp`, `ldexp` |
| `<complex.h>` | Complex types, `I`, constructors, component access, powers, exponentials, trigonometry and projection |
| `<stdarg.h>` | `va_list`, `va_start`, `va_arg`, `va_copy` and `va_end` |
| `<stdio.h>` | Opaque `FILE` handles, standard streams, formatted I/O, binary reads and writes, seeking and error flags |
| `<stdlib.h>`, `<string.h>`, `<memory.h>` | Allocation, numeric conversions, `qsort`, `bsearch`, memory and string operations |
| `<ctype.h>`, `<locale.h>`, `<time.h>` | Character classification and conversion, locales, calendar time and UTC conversion |
| `<wchar.h>`, `<wctype.h>` | Wide strings, formatted I/O, multibyte conversions, character classification and case conversion |
| `<setjmp.h>`, `<signal.h>`, `<sys/ucontext.h>` | Darwin jump buffers, signal actions and arm64 machine context fields |
| `<dlfcn.h>`, `<dispatch/dispatch.h>`, `<libkern/OSCacheControl.h>` | Dynamic loading and symbol lookup, dispatch semaphores and cache maintenance |
| `<errno.h>`, `<fcntl.h>`, `<sys/stat.h>`, `<sys/types.h>`, `<sys/wait.h>`, `<unistd.h>` | Thread-local `errno`, file descriptors and metadata, process types and wait status |
| `<dirent.h>`, `<pwd.h>`, `<sys/param.h>`, `<TargetConditionals.h>` | Directory entries, user records, path limits and Apple platform macros |
| `<sys/file.h>`, `<sys/ioctl.h>`, `<sys/mount.h>`, `<sys/mman.h>` | File locking, terminal dimensions, filesystem metadata and memory mapping |
| `<sys/resource.h>`, `<sys/time.h>`, `<utime.h>` | Process resource use and limits, timestamps and file times |
| `<sys/socket.h>`, `<netinet/in.h>`, `<arpa/inet.h>`, `<netdb.h>` | Darwin socket types and addresses, I/O, address conversion and name resolution declarations |
| `<sys/select.h>`, `<termios.h>` | Darwin descriptor sets, `select`, `pselect` and selected terminal attributes |
| `<objc/objc.h>`, `<objc/runtime.h>`, `<objc/message.h>` | Selected C interfaces to Apple’s runtime, including classes, selectors and message sends |
| `<threads.h>` | C11 thread creation, joins, mutexes, conditions, thread-specific storage and one-time initialization |
| `<pthread.h>` | Threads, thread-local keys, mutexes, condition variables and one-time initialization |
| `<stdatomic.h>` | Atomic integers, pointers and small records, flags, fences and memory orders |
| `<sys/sysctl.h>`, `<mach/mach_time.h>` | Hardware queries, Mach timestamps and timebase conversion |

These declarations cover a subset of the Apple arm64 C and POSIX interfaces. Calls link to libSystem. The driver leaves SDK include directories out of the search path. Supply additional headers written for the supported subset using `-I`.

Use [`#line`](https://www.open-std.org/jtc1/sc22/wg14/www/docs/n1570.pdf#page=191) in generated C to set the next line number and optionally the displayed source name. Both operands can come from macros.

```c
#line 300 "schema.idl"
const char *source_name = __FILE__;  // "schema.idl"
int source_line = __LINE__;          // 301
```

Use a decimal line number from 1 through 2147483647. A number alone retains the current name. The mapping affects diagnostics, `__FILE__`, `__LINE__` and debug line tables. Headers start with their own coordinates and restore the caller's on return. Quoted includes, dependency files and the paths in compilation reports still use physical filenames. CMetal reserves 1,024 changes of coordinates per translation unit, including transitions into and out of mapped headers, and 16,383 bytes for the decoded names. Names cannot contain a zero byte. For an empty name the debug table keeps the physical path.

`__INCLUDE_LEVEL__` is zero in the main source and increases in headers. `__COUNTER__` starts at zero in each translation unit and increments on expansion. Predefined type macros include `__SIZE_TYPE__`, `__PTRDIFF_TYPE__`, `__INTPTR_TYPE__`, `__UINTPTR_TYPE__` and the fixed-width integer types such as `__INT64_TYPE__`. Binary integer literals and `$` in identifiers work in both language modes.

Other predefined macros include `__FILE__`, `__LINE__`, `__STDC__`, `__STDC_VERSION__` (199901L), `__STDC_HOSTED__` (0), `__CMETAL__`, `__APPLE__`, `__MACH__`, `__DYNAMIC__`, `__PIC__` (2), `__pic__` (2), `__LP64__`, `__arm64__`, `__aarch64__`, `__AARCH64EL__`, `__BYTE_ORDER__`, `__ORDER_LITTLE_ENDIAN__`, `__ORDER_BIG_ENDIAN__`, `__ORDER_PDP_ENDIAN__`, `__LITTLE_ENDIAN__` and `__SIZEOF_POINTER__`. Target limits include `__INT_MAX__`, `__LONG_MAX__`, `__LONG_LONG_MAX__`, the fixed width integer maxima, `__SIZE_MAX__`, `__PTRDIFF_MAX__` and the `__FLT16_MANT_DIG__`, `__FLT_MANT_DIG__`, `__DBL_MANT_DIG__` and `__LDBL_MANT_DIG__` precisions. Wide types also have `__WCHAR_TYPE__`, `__WINT_TYPE__`, `__WCHAR_MAX__`, `__WINT_MAX__`, `__SIZEOF_WCHAR_T__` and `__SIZEOF_WINT_T__`. In a function, `__func__` names a static character array.

`#pragma push_macro("NAME")` saves the current definition, including an undefined name. `#pragma pop_macro("NAME")` restores the most recent saved definition of that name. Both work through `_Pragma` and across included headers. One translation unit can retain 128 saves at a time. A saved undefined name can contain up to 128 bytes.

`#pragma message` and GCC or Clang diagnostic pragmas are accepted silently. `_Pragma` also accepts these forms and `once` after macro expansion. Supported directives include `#define` with object-like, function-like and variadic macros, `#undef`, `#include`, `#include_next`, `#pragma once`, `#if`, `#ifdef`, `#ifndef`, `#elif`, `#else`, `#endif` and `#error`. Conditional expressions support `defined` and the integer operators below with signed and unsigned 64-bit arithmetic. Backslash-newline joins physical lines. Diagnostics point to original files, macro calls and arguments.

Files can share a sequence of opening literal includes within a batch. Two roots that diverge keep their separate macro definitions even if they request the same header later. Use `--no-share-headers` to expand each opening sequence independently. Within a file, the compiler also remembers headers enclosed in a single `#ifndef NAME` or `#if !defined(NAME)`. It can skip a later visit while that name is defined. Use `--no-guard-cache` to rescan them. The CPU pass in `--verify` disables both shortcuts.

An include can use a macro that expands to one quoted or angle-bracket header name. A header name written directly between quotes or angle brackets is taken literally. In a variadic macro, `__VA_ARGS__` preserves the commas between the trailing arguments.

```c
#define HEADER(name) <name>
#include HEADER(stdint.h)

#define SAMPLES(name, ...) static const uint8_t name[] = { __VA_ARGS__ }
SAMPLES(values, 4, 8, 15, 16);
```

In a C99 macro with named parameters before `...`, keep the comma even when the variable arguments are empty. For example, a macro defined as `#define LOG(tag, ...) puts(tag #__VA_ARGS__)` accepts `LOG("empty",)`.

Use `-std=gnu99` for [GNU variadic macros](https://gcc.gnu.org/onlinedocs/cpp/Variadic-Macros.html). Given `#define TRACE(fmt, ...) printf(fmt, ##__VA_ARGS__)`, the invocation `TRACE("ready")` drops the comma. An explicitly empty argument in `TRACE("ready",)` keeps it. The default mode is `-std=c99`.

Use `#` to quote an argument and `##` to join two tokens. These operators use the original argument spelling. Wrap the macro in a second call to expand its arguments first.

```c
#define TEXT(x) #x
#define JOIN(a, b) a ## b
#define EXPAND_JOIN(a, b) JOIN(a, b)
#define INDEX 4

const char *label = TEXT(INDEX);    // "INDEX"
int JOIN(port, INDEX) = 3;          // portINDEX
int EXPAND_JOIN(port, INDEX) = 7;   // port4
```

A macro call can span ordinary source lines, including the gap between its name and opening parenthesis. Keep it within one file and avoid directives inside its argument list. In C23 and GNU modes, `__VA_OPT__` tests the expanded variadic arguments.

There is room for 8,192 live macros, 64 parameters per macro including the ellipsis, 32 nested calls, 64 nested conditionals and 32 input frames. Each logical line or collected multiline call has space for 131,072 tokens throughout expansion, 65,535 recursion-tracking entries and 64 KiB of generated spellings including terminators. Replacement tokens and saved raw arguments share up to 32,768 more slots. The compiler starts with 4,096 tokens and 1,024 shared slots per file and grows these buffers on demand. A batch can store 1,024 source files in 32 MiB including paths, command-line definitions and terminators.
