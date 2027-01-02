import Foundation
import CMetal
import XCTest

final class CompilerTests: XCTestCase {
    private func compiler() throws -> Compiler {
        switch ProcessInfo.processInfo.environment["CMETAL_SDK_MODE"] ?? "--cpu" {
        case "--cpu": return try Compiler(mode: .cpu)
        case "--verify": return try Compiler(mode: .verify)
        case "--metal": return try Compiler(mode: .metal)
        default: throw CompilerError.invalidArgument("Invalid CMETAL_SDK_MODE")
        }
    }

    func testMemoryAndReuse() throws {
        XCTAssertEqual(Compiler.abiVersion, 1)
        let session = try compiler()
        let source = "#include <stdint.h>\nint32_t answer(void) { return VALUE; }"
        let args = ["-O2", "-DVALUE=42", "--stats"]
        let first = try session.compile(source, arguments: args)
        XCTAssertEqual(first.object.prefix(4), Data([0xcf, 0xfa, 0xed, 0xfe]))
        XCTAssertTrue(first.diagnostics.contains("object bytes"))
        XCTAssertGreaterThan(first.bufferAllocations, 0)
        let second = try session.compile(Data(source.utf8), arguments: args)
        XCTAssertEqual(first.object, second.object)
        XCTAssertEqual(first.pipelineCount, second.pipelineCount)
        XCTAssertEqual(second.bufferAllocations, 0)
        let facts = try session.compile(source, arguments: args + ["--facts", "--repeat", "2"])
        XCTAssertEqual(facts.object, first.object)
        XCTAssertEqual(facts.bufferAllocations, 0)
        let row = try XCTUnwrap(JSONSerialization.jsonObject(with: facts.standardOutput) as? [String: Any])
        XCTAssertEqual(row["cmetal_facts"] as? Int, 1)
        let functions = try XCTUnwrap(row["functions"] as? [[String: Any]])
        XCTAssertEqual(functions.compactMap { $0["name"] as? String }, ["answer"])
        XCTAssertEqual(functions.first?["status"] as? String, "emitted")
        XCTAssertEqual(functions.first?["symbol"] as? String, "_answer")
        XCTAssertEqual((functions.first?["direct_branches"] as? [Any])?.count, 0)
        let mode = ProcessInfo.processInfo.environment["CMETAL_SDK_MODE"] ?? "--cpu"
        XCTAssertEqual(first.pipelineCount == 0, mode == "--cpu")
        print("CMetal Swift \(mode) | \(second.pipelineCount) pipelines | \(second.bufferAllocations) new buffers")
    }

    func testVirtualRootAndFileDriver() throws {
        let session = try compiler()
        let dir = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
        defer { try? FileManager.default.removeItem(at: dir) }
        let path = dir.appendingPathComponent("source λ.c")
        let output = dir.appendingPathComponent("result.o")
        let header = dir.appendingPathComponent("answer.h")
        try Data("#define VALUE 42\n".utf8).write(to: header)
        let source = """
            #ifndef INCLUDED
            #define INCLUDED
            #if !__has_include("source λ.c")
            #error missing virtual input
            #endif
            #include "source λ.c"
            int answer(void) { return VALUE; }
            #else
            #include "answer.h"
            #endif
            """
        let args = ["-O2", "-g", "-std=c23"]
        let virtual = try session.compile(source, filename: path.path, arguments: args)
        XCTAssertFalse(FileManager.default.fileExists(atPath: path.path))
        try Data("#error stale root\n".utf8).write(to: path)
        let shadow = try session.compile(source, filename: path.path, arguments: args)
        XCTAssertEqual(virtual.object, shadow.object)
        try Data(source.utf8).write(to: path)
        let written = try session.run(args + ["-c", path.path, "-o", output.path])
        XCTAssertTrue(written.object.isEmpty)
        XCTAssertEqual(try Data(contentsOf: output), virtual.object)
        let expanded = try session.run(["-E", path.path])
        XCTAssertTrue(String(decoding: expanded.standardOutput, as: UTF8.self).contains("42"))
        let library = dir.appendingPathComponent("libanswer.a")
        _ = try session.run(["--emit-archive", library.path, path.path])
        XCTAssertEqual(try Data(contentsOf: library).prefix(8), Data("!<arch>\n".utf8))
    }

    func testWholeProgramReport() throws {
        let session = try compiler()
        let dir = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
        defer { try? FileManager.default.removeItem(at: dir) }
        let caller = dir.appendingPathComponent("caller.c")
        let helper = dir.appendingPathComponent("helper.c")
        let output = dir.appendingPathComponent("guest.elf")
        try Data("unsigned inc(unsigned); unsigned long _start(void) { return inc(41); }".utf8).write(to: caller)
        try Data("unsigned inc(unsigned x) { return x+1; }".utf8).write(to: helper)
        for level in ["-O3", "-O2", "-O3"] {
            let result = try session.run([level, "--batch-size", "1", "--facts", "--emit-elf",
                                          output.path, caller.path, helper.path])
            let rows = try result.standardOutput.split(separator: 10).map {
                try XCTUnwrap(JSONSerialization.jsonObject(with: Data($0)) as? [String: Any])
            }
            XCTAssertEqual(rows.compactMap { $0["input"] as? String }, [caller.path, helper.path])
            XCTAssertEqual(rows.compactMap { $0["cross_file_inlines"] as? Int }, [level == "-O3" ? 1 : 0, 0])
            XCTAssertEqual(try Data(contentsOf: output).prefix(4), Data([0x7f, 0x45, 0x4c, 0x46]))
        }
    }

    func testFailureAndRecovery() throws {
        let session = try compiler()
        XCTAssertThrowsError(try session.compile("int x = ;", filename: "broken.c")) { error in
            guard case CompilerError.failed(let result) = error else { return XCTFail("\(error)") }
            XCTAssertNotEqual(result.status, 0)
            XCTAssertTrue(result.diagnostics.contains("broken.c"))
            XCTAssertTrue(result.object.isEmpty)
        }
        XCTAssertThrowsError(try session.run(["--worker"]))
        XCTAssertThrowsError(try session.compile("int a;", arguments: ["-MD"]))
        XCTAssertThrowsError(try session.compile("int a;", filename: "a\0.c"))
        XCTAssertThrowsError(try session.run(["--version\0bad"]))
        XCTAssertThrowsError(try Compiler(mode: .cpu, archive: .file("a\0b")))
        let version = try session.run(["--version"])
        XCTAssertTrue(String(decoding: version.standardOutput, as: UTF8.self).contains(Compiler.version))
        XCTAssertTrue(version.standardError.isEmpty)
        let object = try session.compile("int valid;").object
        XCTAssertFalse(object.isEmpty)
    }

    func testIndependentSources() throws {
        let inputs: [Compiler.Source] = [
            .init(filename: "one.c", contents: "int f(void){return 1;}"),
            .init(filename: "two.c", contents: "#include \"cmetal-missing.h\"\n"),
            .init(filename: "one.c", contents: "int f(void){return missing;}"),
            .init(filename: "one.c", contents: Data("#define N 9\nint f(void){return N;}".utf8)),
            .init(filename: "☃.c", contents: "int f(void){return 3;}"),
        ]
        let flags = ["-O3", "--facts", "--batch-size", "3"]
        let session = try compiler()
        let batch = try session.compileBatch(inputs, arguments: flags + ["--stats"])
        XCTAssertEqual(batch.results.map(\.status), [0, 1, 1, 0, 0])
        XCTAssertEqual(batch.compilations, 2)
        XCTAssertEqual(batch.splits, 0)
        XCTAssertFalse(batch.standardError.isEmpty)
        XCTAssertEqual(batch.pipelineCount > 0, batch.dispatches > 0)
        XCTAssertEqual(batch.pipelineCount > 0, batch.submissions > 0)
        for (input, item) in zip(inputs, batch.results) {
            do {
                let single = try session.compile(input.contents, filename: input.filename, arguments: flags)
                XCTAssertEqual(item.status, 0)
                XCTAssertEqual(item.object, single.object)
                XCTAssertEqual(item.standardOutput, single.standardOutput)
                XCTAssertTrue(item.standardError.isEmpty)
            } catch CompilerError.failed(let single) {
                XCTAssertEqual(item.status, single.status)
                XCTAssertEqual(item.standardError, single.standardError)
                XCTAssertTrue(item.object.isEmpty && item.standardOutput.isEmpty)
            }
        }
        XCTAssertThrowsError(try session.compileBatch(inputs, arguments: ["-o", "bad.o"]))
        XCTAssertThrowsError(try session.compileBatch([.init(filename: "a\0b", contents: "int x;")]))
        XCTAssertTrue(try session.compileBatch([]).results.isEmpty)
    }

    func testBatchBoundaries() throws {
        let session = try compiler()
        let inputs = (0..<2049).map { i in
            Compiler.Source(filename: "same.c", contents: "int f(void){return \(i);}")
        }
        let defaults = try session.compileBatch(inputs)
        XCTAssertEqual(defaults.compilations, defaults.pipelineCount > 0 ? 2 : 33)
        XCTAssertEqual(defaults.submissions, defaults.pipelineCount > 0 ? 2 : 0)
        let single = try session.compileBatch([inputs[0]])
        XCTAssertEqual(single.compilations, 1)
        XCTAssertEqual(single.results.first?.object, defaults.results.first?.object)
        let batch = try session.compileBatch(inputs, arguments: ["--batch-size", "256"])
        XCTAssertEqual(batch.results.map(\.object), defaults.results.map(\.object))
        XCTAssertEqual(batch.compilations, 9)
        XCTAssertEqual(batch.results.count, inputs.count)
        XCTAssertTrue(batch.results.allSatisfy { $0.status == 0 })
        XCTAssertEqual(Set(batch.results.map(\.object)).count, inputs.count)
        for i in [0, 255, 256, 2047, 2048] {
            let one = try session.compile(inputs[i].contents, filename: inputs[i].filename)
            XCTAssertEqual(batch.results[i].object, one.object)
        }
        XCTAssertThrowsError(try session.compileBatch(inputs, arguments: ["--batch-size", "2049"]))
    }

    func testPreprocessedGroupLimit() throws {
        let session = try compiler()
        let flags = ["--batch-size", "2048", "--facts"]
        var inputs = (0..<257).map { i in
            Compiler.Source(filename: "m.c", contents: "#define N \(i)\nint f(void){return N;}")
        }
        // A full set of roots can share one group with more plain files.
        // The next macro starts a new group, even in the middle of a batch.
        inputs.insert(.init(filename: "m.c", contents: "int f(void){return 301;}"), at: 0)
        inputs.insert(.init(filename: "m.c", contents: "int f(void){return 302;}"), at: 257)
        inputs.append(.init(filename: "m.c", contents: "int f(void){return 303;}"))
        let batch = try session.compileBatch(inputs, arguments: flags)
        XCTAssertEqual(batch.compilations, 2)
        XCTAssertEqual(batch.splits, 0)
        XCTAssertEqual(batch.results.count, inputs.count)
        XCTAssertTrue(batch.results.allSatisfy { $0.status == 0 })
        for i in [0, 1, 256, 257, 258, 259] {
            let one = try session.compile(inputs[i].contents, filename: inputs[i].filename, arguments: flags)
            XCTAssertEqual(batch.results[i].object, one.object)
            XCTAssertEqual(batch.results[i].standardOutput, one.standardOutput)
        }
    }

    func testFactEncoding() throws {
        let session = try compiler()
        let names = ["plain.c", "a/b.c", "☃.c", "a\"b\\c\t\n\r\u{1}.c"]
        let inputs = names.map {
            Compiler.Source(filename: $0, contents: "int f(void){return 3;}")
        }
        let batch = try session.compileBatch(inputs, arguments: ["--facts"])
        for (name, item) in zip(names, batch.results) {
            XCTAssertEqual(item.status, 0)
            let line = item.standardOutput
            XCTAssertEqual(line.last, 10)
            XCTAssertFalse(line.dropLast().contains(10))
            let row = try XCTUnwrap(JSONSerialization.jsonObject(with: line) as? [String: Any])
            XCTAssertEqual(row["input"] as? String, name)
            let functions = try XCTUnwrap(row["functions"] as? [[String: Any]])
            XCTAssertEqual(functions.first?["symbol"] as? String, "_f")
        }
    }

    func testSessionLifetimeAndIsolation() throws {
        let source = "int f(void) { return 7; }"
        func makeObject() throws -> Data {
            let compiler = try Compiler(mode: .cpu, archive: .disabled)
            return try compiler.compile(source).object
        }
        let bytes = try makeObject()
        let session = try compiler()
        XCTAssertEqual(try session.compile(source).object, bytes)
        let env = ProcessInfo.processInfo.environment
        if env["CMETAL_SDK_MODE"] == "--verify" {
            // Exercise the production Metal-only path with a session-local
            // setting, independently of the verifier's environment default.
            let archive = env["CMETAL_BINARY_ARCHIVE"].flatMap { $0.isEmpty ? nil : Compiler.Archive.file($0) }
            let metal = try Compiler(mode: .metal, archive: archive ?? .disabled)
            let result = try metal.compile(source)
            XCTAssertEqual(result.object, bytes)
            XCTAssertGreaterThan(result.pipelineCount, 0)
            XCTAssertEqual(ProcessInfo.processInfo.environment["CMETAL_BINARY_ARCHIVE"], env["CMETAL_BINARY_ARCHIVE"])
        }
        let other = try Compiler(mode: .cpu, archive: .file("ignored-on-cpu.metallib"))
        XCTAssertEqual(try other.compile(source).object, bytes)
    }
}
