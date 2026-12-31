# MetalC notices

Copyright (c) 2026 Epistates, Inc

MetalC is available under either the [MIT License](LICENSE-MIT) or the [Apache License, Version 2.0](LICENSE-APACHE), at your option.

SPDX-License-Identifier: MIT OR Apache-2.0

## Acknowledgments

[**gpucc**](https://github.com/kklemon/gpucc/tree/15c7fcf6ddff818b627531815f4acb3fce88c94c) inspired this project. Its organization of compiler work across input bytes, functions and output regions informed MetalC’s design. The [architecture guide](docs/architecture.md#which-parts-carry-over-from-gpucc) describes the Apple silicon implementation. The [comparison suite](tests/reference.py) reads tests from a separate checkout of gpucc. Those sources remain with that project.

The implementation targets [Apple’s arm64 calling conventions](https://developer.apple.com/documentation/xcode/writing-arm64-code-for-apple-platforms) and [Metal](https://developer.apple.com/documentation/metal). The [language guide](docs/language.md) and [architecture notes](docs/architecture.md) link to the specifications and research behind individual passes.

## External software

The source package excludes Xcode, the Apple SDKs, downloaded sources, compiler binaries and device archives. The [optional integration tests](docs/testing.md#test-real-c-projects) use zlib, Lua and its test suite, Zstandard, SQLite, Mbed TLS, libpng, PCRE2, TinyCC and FFmpeg. The [fetch script](scripts/fetch-upstream.sh) records their locations and checksums. These projects retain their own licenses. Review the relevant terms before redistributing their sources or compiled outputs.
