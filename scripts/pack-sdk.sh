#!/bin/sh
# xcodebuild requires a fresh destination. Stage in a private directory so
# a failed packaging run leaves the previous SwiftPM dependency usable.
set -eu
tmp=$(mktemp -d "${TMPDIR:-/tmp}/metalc-framework.XXXXXX")
trap 'rm -rf "$tmp"' EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
xcodebuild -create-xcframework -library "$PWD/build/libmetalc.a" -headers "$PWD/include" \
    -output "$tmp/CMetalC.xcframework"
ditto "$tmp/CMetalC.xcframework" build/CMetalC.xcframework
