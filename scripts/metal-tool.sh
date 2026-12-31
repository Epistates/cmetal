#!/bin/sh
# Keep the compiler, translator and archive tools on one Apple toolchain.
set -eu
tool=$1
shift
case "$tool" in
    metal|metal-tt|metal-objdump|metal-lipo) ;;
    *) echo "Unknown Metal tool: $tool" >&2; exit 2 ;;
esac

if [ -n "${METAL_TOOLS:-}" ]; then
    exec "${METAL_TOOLS%/}/$tool" "$@"
fi

# xcrun --find metal can return a forwarding stub even if it cannot
# launch the compiler. Check the compiler itself before using that path.
if info=$(xcrun metal --version 2>/dev/null); then
    if [ "$tool" != metal ]; then
        dir=$(printf '%s\n' "$info" | sed -n 's/^InstalledDir: //p')
        if [ -n "$dir" ] && [ -x "$dir/$tool" ]; then
            exec "$dir/$tool" "$@"
        fi
    fi
    exec xcrun "$tool" "$@"
fi

# Some build sessions cannot query the component service even when macOS
# has mounted the toolchain. Only accept one matching Xcode major.minor.
version=$(xcodebuild -version 2>/dev/null | awk -F '[ .]' '/^Xcode / {print $2 "." $3; exit}')
found=
if [ -n "$version" ]; then
    for dir in /var/run/com.apple.security.cryptexd/mnt/com.apple.MobileAsset.MetalToolchain-v"$version".*/Metal.xctoolchain/usr/bin; do
        [ -x "$dir/metal" ] || continue
        if [ -n "$found" ]; then
            echo "Multiple Metal toolchains match Xcode $version. Set METAL_TOOLS to a toolchain bin directory." >&2
            exit 1
        fi
        found=$dir
    done
fi
if [ -n "$found" ]; then
    exec "$found/$tool" "$@"
fi

# Preserve Xcode's own installation diagnostic if there is no fallback.
exec xcrun "$tool" "$@"
