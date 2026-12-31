#!/bin/sh
# Optional integration fixtures. Leave existing source trees untouched.
set -eu
upstream=${2:-build/upstream}
mkdir -p "$upstream"
cd "$upstream"

fetch_fixture() (
    name=$1
    if [ -e "$name" ]; then
        echo "Using existing $upstream/$name"
        test -f "$name/$4"
        exit
    fi
    tmp=$(mktemp ./download.XXXXXXXX)
    trap 'rm -f "$tmp"' EXIT
    url=$2
    if [ "${5:-}" != url ]; then url="$url/$name.${5:-tar.gz}"; fi
    curl --fail --location --silent --show-error --proto '=https' "$url" --output "$tmp"
    printf '%s  %s\n' "$3" "$tmp" | shasum -a 256 --check
    check=$4
    if [ "$#" -gt 5 ]; then
        shift 5
        tar -xkf "$tmp" "$@"
    else
        tar -xkf "$tmp"
    fi
    test -f "$name/$check"
)

case "${1:-}" in
    zlib)
        fetch_fixture zlib-1.3.1 https://zlib.net/fossils \
            9a93b2b7dfdac77ceba5a558a580e74667dd6fede4585b91eefb60f03b72df23 test/infcover.c
        ;;
    lua)
        fetch_fixture lua-5.4.7 https://www.lua.org/ftp \
            9fbf5e28ef86c69858f6d3d34eccc32e911c1a28b4120ff3e84aaa70cfbf1e30 src/lua.c
        fetch_fixture lua-5.4.7-tests https://www.lua.org/tests \
            8a4898ffe4c7613c8009327a0722db7a41ef861d526c77c5b46114e59ebf811e all.lua
        ;;
    zstd)
        fetch_fixture zstd-1.5.6 https://github.com/facebook/zstd/releases/download/v1.5.6 \
            8c29e06cf42aacc1eafc4077ae2ec6c6fcb96a626157e0593d5e82a34fd403c1 lib/zstd.h
        ;;
    mbedtls)
        # Only the build inputs and the standalone self-test are needed.
        fetch_fixture mbedtls-2.28.9 https://github.com/Mbed-TLS/mbedtls/releases/download/mbedtls-2.28.9 \
            e85ea97aaf78dd6c0a5ba2e54dd5932ffa15f39abfc189c26beef7684630c02b programs/test/selftest.c tar.bz2 \
            mbedtls-2.28.9/LICENSE mbedtls-2.28.9/include mbedtls-2.28.9/library \
            mbedtls-2.28.9/3rdparty mbedtls-2.28.9/programs/test/selftest.c
        ;;
    sqlite)
        fetch_fixture sqlite-amalgamation-3470200 https://www.sqlite.org/2024 \
            aa73d8748095808471deaa8e6f34aa700e37f2f787f4425744f53fdd15a89c40 sqlite3.c zip
        ;;
    libpng)
        fetch_fixture libpng-1.6.59 https://downloads.sourceforge.net/project/libpng/libpng16/1.6.59 \
            d80dd2a38a37f803cb9b6ac7b14bd6e74ddc3b654780a8380bdf93523fdb4389 pngtest.c tar.xz
        ;;
    pcre2)
        fetch_fixture pcre2-10.50 https://github.com/PCRE2Project/pcre2/releases/download/pcre2-10.50 \
            6b82c13aec938cc8187e31d067277160ebd2262524c3ecd2dbf392511d623e4d src/pcre2_match.c
        ;;
    tinycc)
        rev=ec246b34fea6d0ff5851f954194a9cfa392067ce
        fetch_fixture "tinycc-$rev" "https://codeload.github.com/TinyCC/tinycc/tar.gz/$rev" \
            2ec0af349db3f884080e94e2a9819946ae5016bc423766a7d943394658a3af61 tests/tcctest.c url
        ;;
    ffmpeg)
        fetch_fixture ffmpeg-7.1 https://ffmpeg.org/releases \
            40973d44970dbc83ef302b0609f2e74982be2d85916dd2ee7472d30678a7abe6 libswscale/swscale.c tar.xz
        ;;
    *) echo "Usage: $0 zlib|lua|zstd|mbedtls|sqlite|ffmpeg|tinycc|pcre2|libpng [destination]" >&2; exit 2 ;;
esac
