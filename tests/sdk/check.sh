#!/bin/sh
# Use an independent CLI run as the object oracle. The file driver and
# memory entry point run with identical paths, including debug information.
set -eu
root=$(cd "$(dirname "$0")/../.." && pwd)
mode=$1
client=$2
dir=$(mktemp -d "${TMPDIR:-/tmp}/metalc-sdk.XXXXXX")
trap 'rm -rf "$dir"' EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
cd "$dir"
if [ "$client" = "$root/build/sdk-c" ]; then
    # Compare the dynamic symbol table to the declarations in the public
    # header. The library must not leak implementation types or internals.
    sed -nE 's/^METALC_API .*(metalc_[a-z_]+)\(.*/_\1/p' "$root/include/metalc.h" | LC_ALL=C sort > expected
    xcrun nm -gUj "$root/build/libmetalc.dylib" | LC_ALL=C sort > actual
    test -s expected
    diff -u expected actual
    xcrun otool -L "$client" | grep -q '@rpath/libmetalc.dylib'
    echo "ok   public C exports and dynamic client linkage"
fi
mkdir "source files"
echo '#define RESULT (VALUE + 1)' > "source files/local.h"
cat > "source files/input.c" <<'EOF'
#include "local.h"
int answer(void) { return RESULT; }
EOF
"$root/build/metalc" --cpu -O2 -g -DVALUE=42 -c "source files/input.c" -o cli.o
"$client" "$mode"
./linked-by-driver
cmp cli.o file.o
cmp cli.o memory.o
echo 'int answer(void); int main(void) { return answer() != 43; }' > main.c
xcrun clang -arch arm64 main.c memory.o -o linked
./linked
echo "ok   file and memory objects match the CLI byte for byte and run with Clang"
