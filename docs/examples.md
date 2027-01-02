# C examples

[CMetal](../README.md) · [All guides](../README.md#documentation)

Run commands from the project root.

- [Inspect the loop and its helper before and after cross-file inlining](guide.md#inline-across-source-files)
- [Transform a polygon](#transform-a-polygon)
- [Compute with complex numbers](#compute-with-complex-numbers)
- [Use Arm NEON vectors](#use-arm-neon-vectors)
- [Use Arm64 assembly](#use-arm64-assembly)
- [Keep a separate value in each thread](#keep-a-separate-value-in-each-thread)
- [Integer atomics](#integer-atomics)
- [Select an expression by type](#select-an-expression-by-type)
- [Work with text](#work-with-text)
- [Use a variable number of arguments](#use-a-variable-number-of-arguments)
- [Call a function declared with empty parentheses](#call-a-function-declared-with-empty-parentheses)
- [Allocate and copy memory](#allocate-and-copy-memory)
- [Preserve a memory access with `volatile`](#preserve-a-memory-access-with-volatile)
- [Inspect an object's bytes](#inspect-an-objects-bytes)
- [Dispatch on an integer](#dispatch-on-an-integer)
- [Run a loop at least once](#run-a-loop-at-least-once)
- [Name integer constants with enums](#name-integer-constants-with-enums)
- [Select a value with the conditional operator](#select-a-value-with-the-conditional-operator)
- [Discard a result with `(void)`](#discard-a-result-with-void)
- [Sequence expressions with a comma](#sequence-expressions-with-a-comma)
- [Use wide characters](#use-wide-characters)
- [Choose an integer type](#choose-an-integer-type)
- [Work with structs](#work-with-structs)
- [Give types a name](#give-types-a-name)
- [Declare several variables together](#declare-several-variables-together)
- [Work with fixed and variable array sizes](#work-with-fixed-and-variable-array-sizes)
- [Qualify an array parameter](#qualify-an-array-parameter)

## Transform a polygon

[polygon.c](../examples/polygon.c) rotates and scales a 3–4–5 triangle, then computes its area and perimeter. A function pointer selects the transform. The callback returns a pair of doubles, uses a two-dimensional matrix and constructs a point with a compound literal. The caller holds the transformed vertices in a variable-length array.

```sh
./build/cmetal --verify examples/polygon.c -o build/polygon
./build/polygon
# area 24.0  perimeter 24.0
```

`_Float16` uses 16 bits and accepts `f16` and `F16` suffixes. `float` uses 32 bits. `double` and `long double` use 64 bits on [Apple arm64](https://developer.apple.com/documentation/xcode/writing-arm64-code-for-apple-platforms). Decimal and hexadecimal constants are accepted, including `0.1f` and `0x1.8p-2`. The compiler uses integer operations for literal conversion and constant folding on Metal. The generated program uses native floating-point instructions and can call libSystem math functions.

Use an explicit `(double)` cast to pass a half-precision value through `...` to another compiler, including to `printf`. CMetal follows [Clang’s documented rule](https://clang.llvm.org/docs/LanguageExtensions.html#half-precision-floating-point) and keeps a bare `_Float16` variadic argument at its original width. In local arm64 tests, Apple Clang 21 passed it as a half at `-O0` and a double at `-O1` and `-O2`.

## Compute with complex numbers

Use `<complex.h>` for `float complex`, `double complex`, `long double complex`, the imaginary unit `I` and the C99 complex math functions. Each value stores its real component followed by its imaginary component. On Apple arm64 the three sizes are 8, 16 and 16 bytes respectively.

The [spectrum example](../examples/spectrum.c) computes an eight-point discrete Fourier transform. A cosine with two cycles in eight samples has nonzero magnitude in bins 2 and 6.

```sh
./build/cmetal --verify examples/spectrum.c -o build/spectrum
./build/spectrum
# bin 2  magnitude 4.0
# bin 6  magnitude 4.0
```

`creal(z)` and `cimag(z)` read the components of a `double complex` value. `CMPLX(x, y)` constructs a value directly, preserving signed zeros and infinities. CMetal also accepts `__real__`, `__imag__`, `__builtin_complex` and floating imaginary literals such as `2.5i` and `1.0iF`. Use the usual Clang link command when linking a standalone object so the compiler runtime is available.

## Use Arm NEON vectors

[neon.c](../examples/neon.c) brightens 16 bytes at a time with a saturating add. A sample of 240 becomes 255 after an increase of 24. The scalar loop handles the last three bytes.

```sh
./build/cmetal --verify -O1 examples/neon.c -o build/neon
./build/neon
# 24 40 56 72 88 104 120 136 152 168 184 200 216 232 248 255 255 255 255
```

The Metal kernels compile the program. Its Arm64 machine code uses the CPU's SIMD registers. Include `<arm_neon.h>` explicitly for the supported subset of the [Arm Neon intrinsics](https://arm-software.github.io/acle/neon_intrinsics/advsimd.html). CMetal leaves `__ARM_NEON` undefined so code that expects the complete intrinsic library can keep its portable path.

- The [built-in header](../src/neon_headers.h) supplies 64- and 128-bit vectors of signed and unsigned 8-, 16-, 32- and 64-bit integers, `float` and `double`. Use `vld1` and `vst1` for buffers without vector alignment.
- Available families include duplicate, combine, low and high halves, reinterpretation, arithmetic, saturating arithmetic, bit selection, comparisons, variable shifts, byte reversal, bit counts, square root and fused multiply-add. Each family supports selected lane types. Use `vext` for lane extraction, `vaddl`, `vsubl`, `vmull`, `vabdl` and `vmovl` for widening, and `vmovn`, `vqmovn` and `vqmovun` for narrowing. Polynomial and half-precision types are outside this header.
- Structure transfers such as `uint8x16x3_t rgb = vld3q_u8(p);` split interleaved input across `rgb.val[0]`, `rgb.val[1]` and `rgb.val[2]`. Use `vst3q_u8(p, rgb)` to interleave again. The header also supports two and four vectors, consecutive `vld1` and `vst1` lists, `_dup` loads and `_lane` transfers. Lane indices must be in-range integer constant expressions.
- Declare your own short vector with `typedef unsigned int Words __attribute__((vector_size(16)));`. [GNU vector_size](https://gcc.gnu.org/onlinedocs/gcc/Vector-Extensions.html) specifies bytes. The [Clang spellings](https://clang.llvm.org/docs/LanguageExtensions.html#vectors-and-extended-vectors) `ext_vector_type` and `neon_vector_type` specify lanes. The size must be a literal and the total width must be 8 or 16 bytes.
- Use positional initializers, indexed reads and writes, casts between equal-width vectors, comparisons, addition, subtraction and multiplication. Integer vectors also support bitwise operators and shifts. Floating vectors support division. Scalar broadcasts accept compatible types and representable literals. A lane has no independently addressable location. Swizzles, vector conditions, integer division and remainder are unsupported.

[The mixed ABI test](../tests/vector_abi.c) passes vectors and aggregates between Clang and CMetal through callbacks, variadic functions, registers and stack slots. The language suite compares 1,383 intrinsic names and vector expressions with Clang. It checks transfers at both edges of a readable page surrounded by inaccessible memory.

## Use Arm64 assembly

CMetal implements a subset of [GNU extended assembly](https://gcc.gnu.org/onlinedocs/gcc/Extended-Asm.html) directly in the compiler. Use `__asm__` or `__asm` in C99 and `asm` in GNU99. For example, this function returns the carry from a 32-bit addition and stores the sum.

```c
int add_with_carry(unsigned *sum, unsigned rhs) {
    int carry;
    __asm__("adds %w0, %w0, %w2"
            : "+r"(*sum), "=@cccs"(carry)
            : "r"(rhs));
    return carry;
}
```

The [Arm64 fixture](../tests/arm64_asm.c) exercises the assembly features of gpucc's x86-specific test with native instructions and the Darwin calling convention. Run it on its own with

```sh
./build/cmetal --verify -std=gnu99 tests/arm64_asm.c -o build/arm64-asm
./build/arm64-asm
```

- Use `r` for integers and pointers, `m` or `Q` for memory, `i` or `n` for constant integers and `I` for an encodable add immediate. Prefix outputs with `=` or `+`. Register outputs support early clobber, numeric and named ties. Condition flags use `=@cc` followed by an Arm condition.
- Use `%w0` for a 32-bit register and `%x0` or `%0` for a 64-bit register. Named operands such as `%w[sum]`, constant operands such as `%c1`, and [asm goto](https://clang.llvm.org/docs/LanguageExtensions.html#asm-goto-with-output-constraints) destinations such as `%l[done]` are supported. A read/write operand adds a hidden input when numbering destinations.
- Separate instructions with `\n\t`. Darwin treats a semicolon as a line comment. Branches can use numeric labels such as `1b` or `2f` and template-local names such as `Lagain_%=`. A direct call can use `bl %c[fn]` with `[fn] "i"(callee)`. The assembly is responsible for passing arguments in the correct registers and declaring clobbers.
- Declare scratch registers in the clobber list. The compiler accepts `cc`, `memory`, `x0` through `x17`, `x19` through `x28` and their W names. It preserves live compiler registers and the callee-saved registers. A direct call also allows `lr` or `x30`. Apple reserves `x18`.
- Guest code can use `mrs` with `CurrentEL`, `MPIDR_EL1`, `CNTFRQ_EL0`, `CNTPCT_EL0` or `CNTVCT_EL0`. The assembler also accepts `wfe`, `wfi`, `sev`, `sevl`, and the immediate instructions `hvc`, `svc` and `brk`. Execution depends on the current exception level and its configuration.
- File-scope assembly accepts a single leaf function per string group, with a Mach-O label such as `_sum:`, optional `.text`, `.p2align 2`, `.globl _sum` and a final `ret`. Use caller-saved integer registers and declare a matching C prototype to call the function in the same file. The [linkage tests](../tests/compiler_cases/assembly.py) include complete examples.

The [encoder](../src/assembler.h) covers selected integer, flag, bit manipulation, load/store, prefetch, exclusive access, barrier and branch instructions. Vector and floating-point assembly, stack manipulation, arbitrary directives and external assembler input files remain outside this subset. All assembly statements are retained on reachable paths, including nonvolatile ones.

## Keep a separate value in each thread

Use `_Thread_local` or [`__thread`](https://gcc.gnu.org/onlinedocs/gcc/Thread-Local.html) in either C mode. Each thread starts with its own copy of the initializer, or zeroes if you omit it.

```c
_Thread_local int last_error;

int next_id(void) {
    static _Thread_local int serial = 100;
    return ++serial;
}
```

At block scope, add `static` for a private variable or `extern` to refer to a definition elsewhere. Repeat the thread-local specifier on every declaration. At runtime, `&last_error` selects the calling thread's copy. Use that address only while the owning thread is alive. A static initializer cannot take this address. Thread-local definitions use dedicated Mach-O sections and cannot have a custom section or alias.

The [pthread test](../tests/thread_local.c) keeps 12 workers alive together, compares their addresses and checks the values after each of two waves. Run `make test-tinycc` to check variables exported from a Clang or CMetal object and a dynamic library.

### Use C11 threads

Include `<threads.h>` to start an `int (*)(void *)` worker with `thrd_create` and recover its return value with `thrd_join`. The [threading example](../tests/threads.c) uses all four mutex configurations, condition variables, thread-specific destructors, `thread_local`, `call_once`, sleep and yield. It prints a deterministic summary.

```sh
./build/cmetal --verify -std=c11 -O2 -fuse-ld=metal tests/threads.c -o build/threads
./build/threads
# 48 workers, 14400 increments, 192 destructor calls
```

The implementation consists of [header-only adapters](../src/thread_headers.h) over Darwin pthreads. Deadline arguments use absolute `TIME_UTC` time. The mutex representation belongs to this header, so use the same declarations in every translation unit that shares a lock. The wrappers have internal linkage and their function addresses can differ between files.

## Integer atomics

`<stdatomic.h>` supports naturally aligned integer objects from 8 to 64 bits, including `atomic_bool` and `atomic_flag`. Both `_Atomic int` and `_Atomic(int)` declare an atomic integer. Loads, stores, exchange, compare-exchange, integer fetch operations and fences generate arm64 instructions directly. All orders use sequentially consistent instructions. Weak compare-exchange retries a lost reservation just like the strong operation.

```c
#include <stdatomic.h>

static atomic_uint readers;
unsigned acquire_reader(void) {
    return atomic_fetch_add_explicit(&readers, 1, memory_order_relaxed) + 1;
}
unsigned release_reader(void) {
    return atomic_fetch_sub_explicit(&readers, 1, memory_order_acq_rel) - 1;
}
```

Direct read-modify-write expressions support `++`, `--`, `+=`, `-=`, `&=`, `|=` and `^=` with integer operands on non-boolean atomic integers. The `_Atomic` subset excludes floating point objects and bit fields.

Declare an atomic pointer with `_Atomic(int *) cursor` or `int * _Atomic cursor`. Use `_Atomic int *p` for an ordinary pointer to an atomic integer. The C11 operations `atomic_fetch_add`, `atomic_fetch_sub`, `++`, `--`, `+=` and `-=` count **elements**. For example, `atomic_fetch_add(&cursor, 3)` advances 12 bytes and returns the previous pointer. Use a complete object type for arithmetic. The atomic qualifier can apply to the first star, with up to two more levels of indirection. See the [concurrent ticket example](../tests/atomic_pointers.c).

Use `_Atomic(struct Pair)` for a complete record of 1, 2, 4 or 8 bytes with no flexible array. The atomic object has alignment equal to its size. Copy the whole value with a load, store, exchange or compare exchange. Read a field from the ordinary value returned by `atomic_load(&pair)`. Compare exchange checks the entire representation, so use layouts without padding for predictable comparisons. See the [mixed compiler record test](../tests/atomic_records.c).

For ordinary, naturally aligned integers and pointers, CMetal also accepts the [GNU atomic built-ins](https://gcc.gnu.org/onlinedocs/gcc/_005f_005fatomic-Builtins.html). Use `__atomic_load_n`, `__atomic_store_n`, `__atomic_exchange_n` and `__atomic_compare_exchange_n` for scalar access. For updates, `__atomic_fetch_add` returns the old value and `__atomic_add_fetch` returns the new one. Both forms also support `sub`, `and`, `or`, `xor` and `nand`. Pointer increments count **bytes**. For example, advance a `long *cursor` by one element with `__atomic_add_fetch(&cursor, sizeof *cursor, __ATOMIC_ACQ_REL)`. The [mixed-compiler test](../tests/gnu_atomics.c) covers these operations, byte locks and fences.

## Select an expression by type

Use the C11 [generic selection](https://www.open-std.org/jtc1/sc22/wg14/www/docs/n1570.pdf) syntax to choose a value or a function. The controlling expression supplies a type without running. If `n` is an `int`, the following sets `width` to 4 and leaves `n` unchanged.

```c
int n = 3;
int width = _Generic(n++, int: 4, long: 8, default: -1);
```

Array and function names convert to pointers. Top-level qualifiers drop out and pointer target qualifiers remain. The selected expression can be an lvalue. The constant-expression subset accepts nested selections in bounds, enums, assertions and static initializers. It limits controlling operands to the forms supported by the constant evaluator, including simple object names in assertions and static initializers. In constant expressions it only checks the selected arm's expression.

## Work with text

[uppercase.c](../examples/uppercase.c) reads a command-line argument, copies it into a bounded local array, uppercases ASCII letters through a pointer and calls libSystem's `puts`.

```sh
./build/cmetal --verify examples/uppercase.c -o build/uppercase
./build/uppercase "CMetal on Apple silicon"
# CMETAL ON APPLE SILICON
```

## Use a variable number of arguments

[summary.c](../examples/summary.c) defines a variadic function, reads each measurement through a `va_list` and calls libSystem's `printf`.

```sh
./build/cmetal --verify examples/summary.c -o build/summary
./build/summary
# north  count=5  range=-4..9  sum=15
# south  count=3  range=8..11  sum=29
```

Use at least one named parameter before `...`. Initialize the list with `va_start(list, last)`, using the name of the final parameter. Fetch the **promoted type** of each argument. For example, use `va_arg(list, int)` for a `short` because the caller promotes it to `int`. Use `va_copy` for a second pass and `va_end` on each initialized list.

The caller and callee must agree on the number and types of values. CMetal checks the named parameters and promotes a variadic `float` to `double`. It leaves the format string and the types of unnamed arguments to the programmer.

## Call a function declared with empty parentheses

In C23, empty parentheses specify zero arguments. In C99, `int f();` leaves the parameters unspecified. `int f(void);` specifies zero parameters, as does a definition with an empty list. Prefer a shared prototype so the compiler can check the call.

```c
extern int sample();  /* defined in another file as int sample(int, double) */

int measure(signed char channel, float gain) {
    return sample(channel, gain);
}
```

The caller promotes `channel` to `int` and `gain` to `double`. A function pointer such as `int (*p)()` follows the same rules. Only use this form with nonvariadic functions whose parameter types agree with the promoted arguments. A parameter written as `int fn(int)` adjusts to `int (*fn)(int)`. The [mixed-object test](../tests/unprototyped.c) exercises both forms with Clang and CMetal.

For older C sources, CMetal also accepts [identifier-list definitions](../tests/identifier_parameters.c) with explicit types.

```c
int sample(channel, gain)
    float gain;
    unsigned char channel;
{
    return channel + (int)(4 * gain);
}
```

Call order follows the names in parentheses. The function receives an `int` and a `double`, then converts them to `unsigned char` and `float` for the body. A matching prototype is `int sample(int, double);`. Declare each parameter exactly once and use only `register` if you need a storage class.

## Allocate and copy memory

[sort.c](../examples/sort.c) copies the command-line argument pointers into a new array, sorts the copy with `strcmp` and frees the array. The strings stay in their original locations.

```sh
./build/cmetal --verify examples/sort.c -o build/sort
./build/sort pear plum apple
# apple
# pear
# plum
```

`malloc` returns a `void *`. Assign the result directly to a pointer to the type you plan to use. Check for allocation failure before accessing the storage.

```c
#include <stdlib.h>
#include <string.h>

int *copy_values(const int *values, size_t bytes) {
    int *copy = malloc(bytes);
    if (copy != NULL) memcpy(copy, values, bytes);
    return copy;
}
```

Pass the array's byte size, such as `sizeof values` where `values` is an array. The caller owns the returned copy and can release it with `free`.

Implicit conversions preserve qualifiers on the immediate target. A `const int *` can go through `const void *` and back to `const int *`. A `void *` can hold an `int **`, while a `void **` specifically points to a `void *` object. Use a typed pointer before dereferencing, indexing or advancing. Two `void *` values can be ordered when they point into the same array. You can compare a `void *` with another object pointer using `==` or `!=`.

## Preserve a memory access with `volatile`

[ports.c](../examples/ports.c) uses an array to simulate a device with two byte registers. The program reads the data byte even when the status marks it invalid. In that branch, `(void)port->data` keeps the load and discards its result.

```sh
./build/cmetal --verify examples/ports.c -o build/ports
./build/ports
# OK
./build/cmetal --verify -c examples/ports.c -o build/ports.o
otool -tv build/ports.o
```

Look for `ldrb` in both paths through `_take`. Taking the field's address or computing its size performs no read of the field.

| Declaration | Volatile access |
| --- | --- |
| `volatile int *p` | Reading or writing `*p` |
| `int *volatile p` | Reading or writing the pointer `p` |
| `volatile int *volatile p` | Both the pointer and its target |
| `const volatile int *p` | Reads through `p` are observable and writes through it are rejected |

An update such as `(*p)++` reads and writes the target once at its declared width. These are ordinary arm64 loads and stores. Use separate synchronization for shared data that can change concurrently.

## Inspect an object's bytes

[bytes.c](../examples/bytes.c) prints the four bytes of `0x12345678` in memory order. Apple silicon stores the least significant byte first.

```sh
./build/cmetal --verify examples/bytes.c -o build/bytes
./build/bytes
# 78 56 34 12
```

An explicit cast changes the pointer's type while preserving the address. In the following example, `bytes + 1` advances one byte and `p + 1` advances four.

```c
unsigned char second_byte(const unsigned *p) {
    const unsigned char *bytes = (const unsigned char *)p;
    return bytes[1];
}
```

Use a character pointer to inspect an object's representation. Other accesses require suitable alignment and a compatible object type. A cast can remove `const`, but writing to an object originally defined as `const` still has undefined behavior.

CMetal accepts casts between object pointers, including `void *`. Explicit integer-to-pointer casts extend signed or unsigned values to the full address width. Use `intptr_t` or `uintptr_t` for the reverse conversion. A direct cast of an integer constant zero to `void *` also acts as a null pointer constant. For example, `flag ? p : (void *)0` keeps the type of `p`. If you store that null pointer in a `void *` variable first, the same conditional with the variable produces a pointer to possibly qualified `void`. A typed null such as `(int *)0` follows the usual `int *` compatibility rules.

## Dispatch on an integer

[quote.c](../examples/quote.c) prints a quoted byte string. It uses grouped `case` labels for quotes and backslashes, named escapes for common whitespace and three-digit octal escapes for other nonprinting bytes.

```sh
./build/cmetal --verify examples/quote.c -o build/quote
./build/quote
# "Hello,\nMetal!"
./build/quote 'say "hi"'
# "say \"hi\""
```

A `switch` evaluates its selector once. Case labels accept integer constant expressions, including casts, `sizeof` and `?:`. The compiler promotes the selector and checks for duplicate values after conversion. For example, `case -1` and `case 0xffffffffU` conflict for an `unsigned int` selector.

In `-std=gnu99`, [case ranges](https://gcc.gnu.org/onlinedocs/gcc/Case-Ranges.html) include both endpoints. Leave spaces around `...` between numbers. For example, `case 1 ... 12:` matches every month number from 1 through 12. Overlapping intervals are an error, including a single case inside an interval. A descending range is empty and its body is still reachable by fallthrough.

At `-O1`, dense groups of keys can use local arm64 branch tables, including groups that cross zero. Sparse groups use a decision tree. Pass `-fno-jump-tables` to keep comparisons throughout, or `-fjump-tables` to restore the default. For a reproducible size comparison on zlib, Lua, SQLite and Zstandard, fetch those projects and run `python3 -B tests/code_size.py --verify` or `--cpu`. The script measures bytes in each object's `__text` section. To compare default `-O1` output with a previous build, add `--baseline /path/to/earlier/cmetal`. The baseline runs on the CPU. Use `--tail-calls` instead of `--baseline` to compare sibling calls on and off with one executable. Use `--levels` to compare each step from `-O1` through `-O3` on separate objects.

Labels fall through in source order. The optional `default` can appear anywhere in the body. Use `break` to exit the nearest switch or loop, or `continue` to advance the nearest enclosing loop. Use an empty statement (`;`) after a final label with no work to do.

## Run a loop at least once

The [tally example](../examples/tally/main.c) prints a decimal count by collecting digits in reverse order. A `do` loop takes the first digit before testing the remaining value, so a count of zero prints `0`.

```c
char digits[10];
int n = 0;
do {
    digits[n++] = '0' + value % 10;
    value /= 10;
} while (value);
while (n) putchar(digits[--n]);
```

End the trailing `while (condition)` with a semicolon. A `continue` targeting this loop runs the condition before the next iteration. A `break` targeting the loop exits immediately and skips that test.

## Name integer constants with enums

The [tally header](../examples/tally/tally.h) uses one declaration to name the array indices and set the size of both tables. The first member is zero by default. Each subsequent member without an initializer adds one to the previous value.

```c
enum Category { LETTERS, DIGITS, OTHER_BYTES, CATEGORIES };
extern int counts[CATEGORIES];

int is_word(enum Category category) {
    switch (category) {
        case LETTERS:
        case DIGITS: return 1;
        default: return 0;
    }
}
```

You can also write `enum { READ = 1, WRITE = 2, BOTH = READ | WRITE };` or `typedef enum { OFF, ON } State;`. In the default C99 mode, each enumerator has type `int` and must fit in a signed 32-bit integer. An enum object occupies four bytes. Its representation matches Apple Clang for this range, using signed `int` if any member is negative and `unsigned int` otherwise.

With `-std=gnu99`, enum constants outside the signed 32-bit range can use `unsigned int`, `long` or `unsigned long`. CMetal chooses a representation that can hold every member. A negative value combined with one above `INT64_MAX` is an error.

Define enums at file scope or in a block before using them. A nested block can hide an outer tag or constant. Within an enumerator initializer, use integer literals, earlier enumerators, integer casts, `sizeof` on complete types or constant expressions, and the usual integer operators. Put shared definitions in a header. Use a macro for values needed by `#if`, which runs before enum declarations are processed.

## Select a value with the conditional operator

The [uppercase example](../examples/uppercase.c) reads `argv[1]` only when the caller supplied an argument.

```c
const char *input = argc > 1 ? argv[1] : "Hello, Metal!";
```

The condition runs once and exactly one branch runs. Both branches determine the result type. For example, `flag ? -1 : 0U` produces an unsigned integer, so the true case yields `4294967295U`. Nested choices group to the right. Write `a ? b : (c ? d : e)` to make that grouping explicit.

Functions can select between integers, compatible pointers, a pointer and a null pointer constant, two values of the same struct type, or two `void` expressions. To write through a selected pointer, use `*(flag ? &x : &y) = 7;`. You can also use `?:` in `#if` and in static initializers that select integers, strings or object addresses.

## Discard a result with `(void)`

The [sorting example](../examples/sort.c) uses `(void)memcpy(words, argv + 1, bytes);` to make the copy and explicitly ignore the returned pointer. A cast to `void` keeps the operand's side effects. You can also use it to give both branches of a conditional type `void`.

```c
int puts(const char *);

void report(int verbose, const char *message) {
    verbose ? (void)puts(message) : (void)0;
}
```

Only the selected branch runs. Here `(void)0` does nothing. The expression has no value, so it cannot supply an argument, initialize an object or serve as a condition. Use `return;` to exit a `void` function.

The comma operator can supply a value after a discarded result. For example, `((void)puts("ready"), 1)` prints a line and yields 1. Inside `sizeof` the same expression is only type-checked, so it prints nothing.

## Sequence expressions with a comma

The comma operator finishes the left expression before starting the right one. This loop moves both indices after each swap.

```c
void reverse(int *values, int count) {
    for (int i = 0, j = count - 1; i < j; ++i, --j) {
        int saved = values[i];
        values[i] = values[j];
        values[j] = saved;
    }
}
```

The comma in `int i = 0, j = count - 1` separates declarations. The one in `++i, --j` is an operator. Its result has the type and value of its right operand. Use parentheses inside a list, as in `add((x = 3, x + 2), 4)`. That call receives two arguments, 5 and 4.

Assignments can appear inside expressions. They group from right to left, so `x = y = 7` stores 7 in `y` and then assigns the converted value of `y` to `x`. Neither an assignment nor a comma expression can serve as an assignment destination.

## Use wide characters

On Apple arm64, `wchar_t` and `wint_t` are both signed 32-bit integers. Prefix a string or character with `L` to store one value per Unicode scalar. CMetal accepts UTF-8 source text and the equivalent `\u` and `\U` escapes. Numeric escapes such as `L'\xFFFFFFFF'` can specify all 32 bits directly.

```c
#include <wchar.h>

static const wchar_t text[] = "A" L"雪" "\U0001F680";
_Static_assert(sizeof text == 16, "three characters and a terminator");
```

One wide literal makes the entire adjacent sequence wide. Use `wcslen(text)` for the number of wide characters before the first zero. This example returns 3. To try wide formatting, conversions and character classification, run the [library test](../tests/wide.c).

```sh
./build/cmetal --verify tests/wide.c -o build/wide
./build/wide
```

### UTF-8, UTF-16 and UTF-32 literals

Use `-std=c11` or later for [C11 encoding prefixes](https://www.open-std.org/jtc1/sc22/wg14/www/docs/n1570.pdf). The [test program](../tests/unicode.c) checks arrays, pointers and macros.

```sh
./build/cmetal --verify -std=c11 tests/unicode.c -o build/unicode
./build/unicode
```

| Literal | Element type on Apple arm64 | Elements including the terminator |
| --- | --- | ---: |
| `u8"🌊"` | `char` in C11 and C17, `unsigned char` in C23 | 5 |
| `u"🌊"` | `char16_t` (`unsigned short`) | 3 |
| `U"🌊"` | `char32_t` (`unsigned int`) | 2 |
| `L"🌊"` | `wchar_t` (`int`) | 2 |

A prefixed string sets the encoding of adjacent ordinary strings. CMetal rejects conflicting prefixes. The UTF-16 example uses two code units for one scalar. A character constant such as `u'雪'` or `U'🌊'` must fit one code unit. Numeric escapes specify individual code units, including a zero inside a string. The built-in `<uchar.h>` provides the types only. The conversion routines are unavailable in the tested Apple SDK.

## Choose an integer type

CMetal uses the Apple arm64 data model. Plain `char` is signed and is a distinct type from `signed char`. Each row below also accepts the corresponding explicit `signed` spelling.

| Signed type | Unsigned type | Bytes |
| --- | --- | --- |
| `signed char` | `unsigned char` | 1 |
| `short` | `unsigned short` | 2 |
| `int` | `unsigned` or `unsigned int` | 4 |
| `long` | `unsigned long` | 8 |
| `long long` | `unsigned long long` | 8 |

Use `<stdint.h>` to choose a width and `<limits.h>` for the limits of native types. On Apple arm64, `int64_t` is `long long` and `intmax_t` is `long`. The constant macros select the corresponding literal suffix.

```c
#include <limits.h>
#include <stdint.h>

uint64_t read_high_bit(const volatile uint64_t *word) {
    return *word & (UINT64_C(1) << (sizeof *word * CHAR_BIT - 1));
}
```

The [ports example](../examples/ports.c) uses `uint8_t` for both simulated registers. For runtime address conversions use an explicit cast to `uintptr_t` or `intptr_t` and cast back to the original pointer type. These conversions preserve all 64 bits. Integer addresses do not establish an object's lifetime, alignment or accessibility.

Use `_Bool` for a one-byte flag. The built-in `<stdbool.h>` header defines `bool`, `true` and `false`. The [primes example](../examples/primes/prime.c) uses it to return a Boolean result across translation units.

```c
#include <stdbool.h>

bool is_set(unsigned long flags, unsigned long mask) {
    return flags & mask;
}
```

Conversion checks the full value. Zero and null pointers become 0. All other integers and pointers become 1, so `is_set(256, 256)` returns `true`. Arithmetic promotes `_Bool` to `int`.

Use integer casts to control the width of intermediate results. In this example, the cast widens `high` before shifting it by 32 bits.

```c
unsigned long combine(unsigned high, unsigned low) {
    return ((unsigned long)high << 32) | low;
}
```

Use `<<=` and `>>=` to update a value in place. For example, this function removes the low byte of a word and returns it.

```c
unsigned char take_byte(unsigned long *bits) {
    unsigned char byte = *bits & 255UL;
    *bits >>= 8;
    return byte;
}
```

The destination is evaluated once, so `slots[i++] <<= 1;` increments `i` once. The promoted left operand sets the shift width. Use a count from 0 through 31 for a 32-bit operand or 0 through 63 for a 64-bit operand. A signed right shift copies the sign bit. The result converts back to the destination type on store.

Literals accept decimal, octal and hexadecimal digits with optional `U`, `L` and `LL` suffixes. Combine the sign and length suffixes in either order, as in `1ull` or `1LLU`. An unsuffixed decimal must fit a signed type, so `2147483648` has type `long`. Hexadecimal and octal can also select unsigned types, so `0xffffffff` has type `unsigned int`. The largest supported value is `18446744073709551615ULL`.

## Work with structs

[The inventory example](../examples/inventory.c) uses an unsigned stock count and a 16-bit reorder threshold. It passes a 20-byte item to `afterSale`, assigns the returned copy back into the array and prints the items that need reordering.

```sh
./build/cmetal --verify examples/inventory.c -o build/inventory
./build/inventory
# Reorder
# markers
# paper
```

Define a named struct at file scope, either in its own declaration or inside a typedef. Fields can include fixed-size arrays, earlier structs and pointers to the same or a forward-declared tag. Put the same definition in a shared header to exchange values or pointers with Clang. For example, the following type has a 12-byte stride on Apple silicon. The `int` begins at offset 4, the last `char` at offset 8, and three bytes of tail padding keep the next element aligned.

```c
struct Point { char mark; int x; char tail; };

struct Point moved(struct Point p, int dx) {
    p.x += dx;
    return p;
}
```

Use nested braces for nested aggregates. Omitted elements are zero-initialized. Local initialization and assignment can also copy a whole struct of the same type, including its array fields. Passing a struct by value gives the callee its own copy. Pointer fields still refer to the same targets. Pass a pointer to the struct when the callee should update the original. A returned struct can be copied, passed to another function or read directly with `moved(p, 3).x`.

Use `<stdalign.h>` to request power-of-two alignments through 4,096 bytes on an object or a member. Thread-local storage supports up to 16 bytes. The [extended alignment test](../tests/overalign.c) includes a 64-byte record member, variable-length arrays and a stack object aligned to 4 KiB. The first member in this example raises both the alignment and the array stride of the record. The second declaration changes the address requirement of one buffer while keeping the element stride at one byte.

```c
#include <stdalign.h>
typedef struct { alignas(16) int x; int y; } Point;
alignas(Point) unsigned char buffer[64];
_Static_assert(alignof(Point) == 16, "aligned points");
```

`_Alignas(0)` has no effect. A nonzero request cannot reduce natural alignment. The GNU spellings `__attribute__((aligned(16)))` and `__attribute__((aligned))` are available on objects and members. See [the mixed calling tests](../tests/alignment.c) for fixed, variadic and stack arguments.

### Read a packed record

Use [`__attribute__((packed))`](https://gcc.gnu.org/onlinedocs/gcc/Common-Attributes.html) on a struct or union definition or an individual field. A packed record keeps the internal layout of a nested struct. A field can still request a larger alignment with `aligned(n)`. CMetal rejects layouts that would underalign atomic members.

```c
#include <stddef.h>
struct __attribute__((packed)) Reading {
    unsigned char channel;
    unsigned int count;
};
_Static_assert(sizeof(struct Reading) == 5, "reading size");
_Static_assert(offsetof(struct Reading, count) == 1, "count offset");
```

Use [`#pragma pack(push, 2)`](https://gcc.gnu.org/onlinedocs/gcc/Structure-Layout-Pragmas.html) before a group of definitions to cap member alignment at two bytes. Restore the previous setting with `#pragma pack(pop)`. The supported limits are 1, 2, 4, 8 and 16. An empty `pack()` or `pack(0)` restores natural alignment without popping the stack. Up to 64 saved settings can cross include boundaries. Macro-generated `_Pragma` forms work too.

Access unaligned members through the record. A pointer taken to a packed field may lack the alignment its type requires. When a source has a static pointer relocation at an unaligned offset, CMetal automatically links with `-Wl,-no_fixup_chains`. Pass that option explicitly to CMetal or Clang for a separate link of prebuilt objects or archives containing these relocations.

## Give types a name

The inventory example gives the name `ItemName` to an array of 12 characters and `Item` to the struct that contains it. Typedefs work in headers, prototypes, declarations and `sizeof`. For a self-referential type, declare its alias before using it in a field.

```c
typedef struct Node Node;
typedef int Score;
struct Node {
    Score score;
    Node *next;
};

Score total(const Node *p) {
    Score sum = 0;
    while (p) {
        sum += p->score;
        p = p->next;
    }
    return sum;
}
```

File and block aliases follow declaration order. A parameter or local variable can hide an outer alias. In `typedef int *Ref;`, the name `Ref` includes the pointer. Declaring `const Ref p` fixes the pointer itself and still permits writes through `*p`. Use `typedef const int *ReadRef;` for a pointer to a read-only integer.

## Declare several variables together

Each name shares the base type and storage class. Write the stars, pointer qualifiers, array brackets and initializer for each name separately.

```c
int sum(void) {
    int values[] = {3, 8, 21}, *p = values, total = 0;
    for (int i = 0, count = sizeof values / sizeof *values; i < count; ++i)
        total += p[i];
    return total;
}
```

Here `values` is an array, `p` is a pointer and `total` is an integer. A later initializer can use earlier names. The [inventory example](../examples/inventory.c) declares its index and element count together in a `for` initializer. Both names go out of scope when the loop ends.

Lists also work for block statics and file-scope declarations. At file scope you can group prototypes with objects, as in `extern int count, read_count(void);`. Give each function definition its own declaration.

## Work with fixed and variable array sizes

Use a positive integer constant expression between the brackets. The [uppercase example](../examples/uppercase.c) reserves an extra byte for the string terminator with `char text[MAX_INPUT + 1];`. You can also derive one table's size from another.

```c
#define COUNT(a) (sizeof(a) / sizeof((a)[0]))
enum { CHANNELS = 3 };
typedef unsigned short Samples[CHANNELS * 2];

int levels[] = {10, 20, 30};
char selected[COUNT(levels)];
struct Packet { Samples data; char tag[sizeof("ADC")]; };
```

Bounds support integer arithmetic, comparisons, logical and bitwise operators, casts, `?:`, enumerators and `sizeof`. Struct fields and typedefs are laid out early, so use complete types, literals or constant expressions in their `sizeof` operands. Object and parameter bounds can also use the sizes of earlier objects, members and array elements. Apply `COUNT` to an actual array. An array parameter has pointer size inside its function.

Leave the outer brackets empty to infer the size from an initializer. In `int matrix[][3] = {{1,2,3},{4,5,6}};`, the compiler infers two rows. An `int (*p)[3] = matrix;` advances one row with `++p`. The values of `sizeof matrix`, `sizeof *p` and `sizeof p` are 24, 12 and 8 respectively.

Automatic arrays and function parameters can use runtime dimensions. Each bound must be positive. The compiler saves the row sizes when execution reaches a declaration or enters a function. A later change to a variable used in a bound leaves the original stride intact.

```c
long diagonal(int n, int matrix[n][n]) {
    long total = 0;
    for (int i = 0; i < n; ++i) total += matrix[i][i];
    return total;
}
```

The caller passes the dimension and a pointer to the first row. Inside this function, `sizeof matrix` is the size of a pointer and `sizeof *matrix` is `n * sizeof(int)`. The [mixed-compiler fixture](../tests/dynamic_rows.c) also uses pointers to arrays such as `long (*p)[n]`, pointers to those pointers, and expressions such as `sizeof(long[2][n++][3])`. A cast such as `((int (*)[n])base)[i][j]` computes a row stride from `n` at the cast. A prototype may use `[*]` for a variable dimension. Prototype bounds are checked without executing calls.

A block-scope typedef can save a variable bound. The following function evaluates `n++` once, when control reaches the typedef. All uses of `Row` in that iteration share the saved size.

```c
#include <stddef.h>

size_t row_bytes(int n) { /* n > 0 */
    typedef int Row[n++];
    Row first, second;
    Row *p = &first;
    return sizeof *p + sizeof second; /* 2 * the original n * sizeof(int) */
}
```

Use a [saved row](../tests/vla_typedef.c) as the element of another array, take pointers to it or declare a pointer typedef such as `typedef int (*Cursor)[n]`. Each time control reaches the declaration its size is computed again. The typedef itself allocates no array storage.

Initialize the elements of a variable-length array after its declaration. A jump into the scope of the array, a pointer to it or a variably modified typedef is diagnosed. Large allocations depend on the available native stack.

## Qualify an array parameter

Inside parameter brackets, qualifiers apply to the pointer the function receives. Outside the brackets, they apply to the element. For example, `int a[volatile]` gives the parameter type `int *volatile`, and `volatile int a[]` gives it the type `volatile int *`.

```c
void copy4(volatile int out[static restrict 4], const int in[const static 4]) {
    for (int i = 0; i < 4; ++i) out[i] = in[i];
}
```

Here `static 4` requires the caller to supply at least four elements for each parameter. Use separate input and output buffers to honor the `restrict` promise. The caller is responsible for the actual length. The two uses of `const` prevent reassignment of `in` and writes to its elements through `in`.
