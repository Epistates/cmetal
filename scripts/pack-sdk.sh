#!/bin/sh
# xcodebuild requires a fresh destination. Stage in a private directory so
# a failed packaging run leaves the previous SwiftPM dependency usable.
set -eu
tmp=$(mktemp -d "${TMPDIR:-/tmp}/cmetal-framework.XXXXXX")
trap 'rm -rf "$tmp"' EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
xcodebuild -create-xcframework -library "$PWD/build/libcmetal.a" -headers "$PWD/include" \
    -output "$tmp/CMetalCore.xcframework"
ditto "$tmp/CMetalCore.xcframework" build/CMetalCore.xcframework
