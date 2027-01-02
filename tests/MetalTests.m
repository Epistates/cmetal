#import <XCTest/XCTest.h>

// The Xcode scheme and make test-metal exercise the same CLI.
@interface MetalTests : XCTestCase
@end

@implementation MetalTests
- (void)runScript:(NSString *)name arguments:(NSArray<NSString *> *)arguments {
    NSString *tests = [@(__FILE__) stringByDeletingLastPathComponent];
    NSString *products = [NSBundle bundleForClass:self.class].bundlePath.stringByDeletingLastPathComponent;
    NSMutableDictionary *env = [NSProcessInfo.processInfo.environment mutableCopy];
    env[@"CMETAL"] = [products stringByAppendingPathComponent:@"cmetal"];
    NSTask *task = [NSTask new];
    task.executableURL = [NSURL fileURLWithPath:@"/usr/bin/python3"];
    task.arguments = [@[[tests stringByAppendingPathComponent:name]] arrayByAddingObjectsFromArray:arguments];
    task.environment = env;
    NSError *error = nil;
    if (![task launchAndReturnError:&error]) {
        XCTFail(@"Could not run %@: %@", name, error);
        return;
    }
    [task waitUntilExit];
    XCTAssertEqual(task.terminationStatus, 0, @"%@ failed", name);
}

- (void)testQuickStart {
    [self runScript:@"quick_start.py" arguments:@[]];
}

- (void)runMake:(NSArray<NSString *> *)arguments {
    NSString *tests = [@(__FILE__) stringByDeletingLastPathComponent];
    NSTask *task = [NSTask new];
    task.executableURL = [NSURL fileURLWithPath:@"/usr/bin/make"];
    task.currentDirectoryURL = [NSURL fileURLWithPath:tests.stringByDeletingLastPathComponent isDirectory:YES];
    task.arguments = arguments;
    NSMutableDictionary *env = [NSProcessInfo.processInfo.environment mutableCopy];
    // The Swift checks use a separate XCTest process and test bundle.
    [env removeObjectsForKeys:@[@"XCTestConfigurationFilePath", @"XCTestBundlePath", @"XCTestSessionIdentifier", @"CMETAL"]];
    task.environment = env;
    NSError *error = nil;
    if (![task launchAndReturnError:&error]) {
        XCTFail(@"Could not run make %@: %@", arguments, error);
        return;
    }
    [task waitUntilExit];
    XCTAssertEqual(task.terminationStatus, 0, @"make %@ failed", arguments);
}

- (void)testSDK {
    // The archive setting comes from the active scheme, just like the CLI tests.
    [self runMake:@[@"test-sdk", @"sdk-stats", @"CMETAL_MODE=--verify"]];
}

- (void)testWorkCounts {
    for (NSArray<NSString *> *args in @[
        @[@"--stats"],
        @[@"--stats", @"--files", @"64"],
        @[@"--stats", @"--files", @"64", @"--skew"],
        @[@"--stats", @"--files", @"64", @"--headers"]
    ]) [self runScript:@"bench.py" arguments:args];
}

- (void)testCompareBackends {
    // Debug schemes leave the CPU compiler unoptimized. Time the same
    // optimized CLI on both backends, independent of Xcode configuration.
    [self runMake:@[@"bench-compare"]];
}

- (BOOL)hasInputs:(NSDictionary<NSString *, NSString *> *)inputs {
    NSString *tests = [@(__FILE__) stringByDeletingLastPathComponent];
    NSString *sources = [tests stringByAppendingPathComponent:@"../build/upstream"];
    for (NSString *key in inputs) {
        if ([NSProcessInfo.processInfo.environment[key] length]) continue;
        NSString *path = [sources stringByAppendingPathComponent:inputs[key]];
        if (![NSFileManager.defaultManager fileExistsAtPath:path]) return NO;
    }
    return YES;
}

- (void)testExecutableLinker {
    [self runScript:@"test.py" arguments:@[@"--verify", @"program"]];
}

- (void)testFreestanding {
    [self runScript:@"boot.py" arguments:@[@"--verify"]];
}

- (void)testMetalHost {
    [self runScript:@"metal_host.py" arguments:@[@"--verify"]];
}

- (void)testHeaderWork {
    NSDictionary *inputs = @{
        @"ZLIB_SRC": @"zlib-1.3.1/zlib.h", @"LUA_SRC": @"lua-5.4.7/src/lua.h",
        @"ZSTD_SRC": @"zstd-1.5.6/lib/zstd.h", @"MBEDTLS_SRC": @"mbedtls-2.28.9/library/version.c"
    };
    XCTSkipIf(![self hasInputs:inputs], @"Run make fetch-zlib fetch-lua fetch-zstd fetch-mbedtls to check header work");
    [self runScript:@"header_work.py" arguments:@[@"--verify"]];
}

- (void)testOptimizationLevels {
    NSDictionary *inputs = @{
        @"ZLIB_SRC": @"zlib-1.3.1/zlib.h", @"LUA_SRC": @"lua-5.4.7/src/lua.h",
        @"ZSTD_SRC": @"zstd-1.5.6/lib/zstd.h", @"SQLITE_SRC": @"sqlite-amalgamation-3470200/sqlite3.c"
    };
    XCTSkipIf(![self hasInputs:inputs], @"Run make fetch-zlib fetch-lua fetch-zstd fetch-sqlite to compare optimization levels");
    [self runScript:@"code_size.py" arguments:@[@"--verify", @"--levels"]];
}

- (void)testMetalAgainstCPUAndClang {
    [self runScript:@"test.py" arguments:@[@"--verify", @"frontend"]];
}

- (void)testC23 {
    [self runScript:@"test.py" arguments:@[@"--verify", @"c23"]];
}

- (void)testLanguageAndABI {
    [self runScript:@"test.py" arguments:@[@"--verify", @"language"]];
}

- (void)testCodegenAndDiagnostics {
    [self runScript:@"test.py" arguments:@[@"--verify", @"codegen"]];
}

- (void)testGpuccReference {
    NSString *root = NSProcessInfo.processInfo.environment[@"GPUCC"];
    if (!root.length) {
        NSString *tests = [@(__FILE__) stringByDeletingLastPathComponent];
        NSString *path = [tests stringByAppendingPathComponent:@"../../reference/gpucc/tests/c99_torture.c"];
        XCTSkipIf(![NSFileManager.defaultManager fileExistsAtPath:path], @"Optional gpucc checkout missing");
    }
    [self runScript:@"reference.py" arguments:@[@"--verify"]];
}

- (void)testGpuccKernel {
    if (!NSProcessInfo.processInfo.environment[@"GPUCC"].length) {
        NSString *tests = [@(__FILE__) stringByDeletingLastPathComponent];
        NSString *path = [tests stringByAppendingPathComponent:@"../../reference/gpucc/tests/kernel_features_test.c"];
        XCTSkipIf(![NSFileManager.defaultManager fileExistsAtPath:path], @"Optional gpucc checkout missing");
    }
    [self runScript:@"reference.py" arguments:@[@"--verify", @"--kernel"]];
}

- (void)testZlib {
    if (!NSProcessInfo.processInfo.environment[@"ZLIB_SRC"].length) {
        NSString *tests = [@(__FILE__) stringByDeletingLastPathComponent];
        NSString *path = [tests stringByAppendingPathComponent:@"../build/upstream/zlib-1.3.1/test/infcover.c"];
        XCTSkipIf(![NSFileManager.defaultManager fileExistsAtPath:path], @"Run make fetch-zlib to test zlib");
    }
    [self runScript:@"zlib_check.py" arguments:@[@"--verify"]];
}

- (void)testLua {
    NSDictionary *env = NSProcessInfo.processInfo.environment;
    if (![env[@"LUA_SRC"] length] && ![env[@"LUA_TESTS"] length]) {
        NSString *tests = [@(__FILE__) stringByDeletingLastPathComponent];
        NSString *path = [tests stringByAppendingPathComponent:@"../build/upstream/lua-5.4.7-tests/all.lua"];
        XCTSkipIf(![NSFileManager.defaultManager fileExistsAtPath:path], @"Run make fetch-lua to test Lua");
    }
    [self runScript:@"lua_check.py" arguments:@[@"--verify"]];
}

- (void)testZstd {
    if (!NSProcessInfo.processInfo.environment[@"ZSTD_SRC"].length) {
        NSString *tests = [@(__FILE__) stringByDeletingLastPathComponent];
        NSString *path = [tests stringByAppendingPathComponent:@"../build/upstream/zstd-1.5.6/lib/zstd.h"];
        XCTSkipIf(![NSFileManager.defaultManager fileExistsAtPath:path], @"Run make fetch-zstd to test Zstandard");
    }
    [self runScript:@"zstd_check.py" arguments:@[@"--verify"]];
}

- (void)testMbedTLS {
    if (!NSProcessInfo.processInfo.environment[@"MBEDTLS_SRC"].length) {
        NSString *tests = [@(__FILE__) stringByDeletingLastPathComponent];
        NSString *path = [tests stringByAppendingPathComponent:@"../build/upstream/mbedtls-2.28.9/programs/test/selftest.c"];
        XCTSkipIf(![NSFileManager.defaultManager fileExistsAtPath:path], @"Run make fetch-mbedtls to test Mbed TLS");
    }
    [self runScript:@"mbedtls_check.py" arguments:@[@"--verify"]];
}

- (void)testSQLite {
    if (!NSProcessInfo.processInfo.environment[@"SQLITE_SRC"].length) {
        NSString *tests = [@(__FILE__) stringByDeletingLastPathComponent];
        NSString *path = [tests stringByAppendingPathComponent:@"../build/upstream/sqlite-amalgamation-3470200/sqlite3.c"];
        XCTSkipIf(![NSFileManager.defaultManager fileExistsAtPath:path], @"Run make fetch-sqlite to test SQLite");
    }
    [self runScript:@"sqlite_check.py" arguments:@[@"--verify"]];
}

- (void)testLibpng {
    NSDictionary *inputs = @{
        @"LIBPNG_SRC": @"libpng-1.6.59/pngtest.c", @"ZLIB_SRC": @"zlib-1.3.1/zlib.h"
    };
    XCTSkipIf(![self hasInputs:inputs], @"Run make fetch-libpng to test libpng");
    [self runScript:@"libpng_check.py" arguments:@[@"--verify"]];
}

- (void)testPCRE2 {
    if (!NSProcessInfo.processInfo.environment[@"PCRE2_SRC"].length) {
        NSString *tests = [@(__FILE__) stringByDeletingLastPathComponent];
        NSString *path = [tests stringByAppendingPathComponent:@"../build/upstream/pcre2-10.50/RunTest.py"];
        XCTSkipIf(![NSFileManager.defaultManager fileExistsAtPath:path], @"Run make fetch-pcre2 to test PCRE2");
    }
    [self runScript:@"pcre2_check.py" arguments:@[@"--verify"]];
}

- (void)testTinyCC {
    if (!NSProcessInfo.processInfo.environment[@"TINYCC_SRC"].length) {
        NSString *tests = [@(__FILE__) stringByDeletingLastPathComponent];
        NSString *path = [tests stringByAppendingPathComponent:@"../build/upstream/tinycc-ec246b34fea6d0ff5851f954194a9cfa392067ce/tests/tcctest.c"];
        XCTSkipIf(![NSFileManager.defaultManager fileExistsAtPath:path], @"Run make fetch-tinycc to test TinyCC");
    }
    [self runScript:@"tinycc_check.py" arguments:@[@"--verify"]];
}

- (void)testFFmpeg {
    if (!NSProcessInfo.processInfo.environment[@"FFMPEG_SRC"].length) {
        NSString *tests = [@(__FILE__) stringByDeletingLastPathComponent];
        NSString *path = [tests stringByAppendingPathComponent:@"../build/upstream/ffmpeg-7.1/libswscale/swscale.c"];
        XCTSkipIf(![NSFileManager.defaultManager fileExistsAtPath:path], @"Run make fetch-ffmpeg to test FFmpeg");
    }
    [self runScript:@"ffmpeg_check.py" arguments:@[@"--verify"]];
}

// The full portable build is optional. Keep each set independently
// runnable in Xcode, using one shared Clang build prepared by make.
- (void)runFFmpegGroup:(NSString *)group {
    NSString *tests = [@(__FILE__) stringByDeletingLastPathComponent];
    NSString *marker = [tests stringByAppendingPathComponent:@"../build/ffmpeg-full/current"];
    XCTSkipIf(![NSFileManager.defaultManager fileExistsAtPath:marker],
              @"Run make prepare-ffmpeg-full to test all seven FFmpeg libraries");
    [self runScript:@"ffmpeg_full_check.py" arguments:@[@"--verify", @"--group", group]];
}

- (void)testFFmpegFullCore { [self runFFmpegGroup:@"Core"]; }
- (void)testFFmpegFullTools { [self runFFmpegGroup:@"Tools"]; }
- (void)testFFmpegFullFiltersA { [self runFFmpegGroup:@"FiltersA"]; }
- (void)testFFmpegFullFiltersB { [self runFFmpegGroup:@"FiltersB"]; }
- (void)testFFmpegFullFiltersC { [self runFFmpegGroup:@"FiltersC"]; }
- (void)testFFmpegFullFormatsA { [self runFFmpegGroup:@"FormatsA"]; }
- (void)testFFmpegFullFormatsB { [self runFFmpegGroup:@"FormatsB"]; }
- (void)testFFmpegFullFormatsC { [self runFFmpegGroup:@"FormatsC"]; }
- (void)testFFmpegFullFormatsD { [self runFFmpegGroup:@"FormatsD"]; }
- (void)testFFmpegFullFormatsE { [self runFFmpegGroup:@"FormatsE"]; }
- (void)testFFmpegFullCodecsA { [self runFFmpegGroup:@"CodecsA"]; }
- (void)testFFmpegFullCodecsB { [self runFFmpegGroup:@"CodecsB"]; }
- (void)testFFmpegFullCodecsC { [self runFFmpegGroup:@"CodecsC"]; }
- (void)testFFmpegFullCodecsD { [self runFFmpegGroup:@"CodecsD"]; }
- (void)testFFmpegFullCodecsE { [self runFFmpegGroup:@"CodecsE"]; }
- (void)testFFmpegFullCodecsF { [self runFFmpegGroup:@"CodecsF"]; }
- (void)testFFmpegFullCodecsG { [self runFFmpegGroup:@"CodecsG"]; }
- (void)testFFmpegFullCodecsH { [self runFFmpegGroup:@"CodecsH"]; }
- (void)testFFmpegFullCodecsI { [self runFFmpegGroup:@"CodecsI"]; }
- (void)testFFmpegFullCodecsJ { [self runFFmpegGroup:@"CodecsJ"]; }
- (void)testFFmpegFullCodecsK { [self runFFmpegGroup:@"CodecsK"]; }
- (void)testFFmpegFullCodecsL { [self runFFmpegGroup:@"CodecsL"]; }

- (void)testManyFiles {
    [self runScript:@"bench.py" arguments:@[@"--files", @"64"]];
}

- (void)testUnevenFiles {
    [self runScript:@"bench.py" arguments:@[@"--files", @"64", @"--skew"]];
}

- (void)testSharedHeader {
    [self runScript:@"bench.py" arguments:@[@"--files", @"64", @"--headers"]];
}

- (void)testManyFunctions {
    [self runScript:@"bench.py" arguments:@[]];
}
@end
