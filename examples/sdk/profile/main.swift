// A small client for separating driver costs from work inside the compiler.
// Run from the repository root with make sdk-stats or make profile-sdk.
import Foundation
import CMetal

struct Failure: LocalizedError {
    let errorDescription: String?
    init(_ message: String) { errorDescription = message }
}

func run() throws {
    let args = CommandLine.arguments
    let usage = "usage: cmetal-profile (--cpu | --verify | --metal) (--stats | --profile) file.c repeats"
    guard args.count == 5, ["--stats", "--profile"].contains(args[2]),
          let repeats = Int(args[4]), (1...1000).contains(repeats) else { throw Failure(usage) }
    let mode: Compiler.Mode
    switch args[1] {
    case "--cpu": mode = .cpu
    case "--verify": mode = .verify
    case "--metal": mode = .metal
    default: throw Failure(usage)
    }
    let timing = args[2] == "--profile"
    let filename = args[3]
    let source = try Data(contentsOf: URL(fileURLWithPath: filename))
    let flags = ["-O2", args[2]]
    let directory = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
    try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true)
    defer { try? FileManager.default.removeItem(at: directory) }
    let output = directory.appendingPathComponent("reference.o")

    func sample<T>(_ action: () throws -> T) rethrows -> (T, Double) {
        let start = timing ? DispatchTime.now().uptimeNanoseconds : 0
        let result = try action()
        let elapsed = timing ? DispatchTime.now().uptimeNanoseconds - start : 0
        return (result, Double(elapsed) / 1e6)
    }
    func duration(_ ms: Double) -> String { timing ? String(format: " | %.3f ms", ms) : "" }
    func counts(_ result: Compilation) -> String {
        "\(result.pipelineCount) pipelines | \(result.bufferAllocations) new buffers"
    }

    // The CLI includes process startup and file I/O. The in-memory sample
    // starts after reading the source, and includes the Swift result copy.
    let cli = Process()
    cli.executableURL = URL(fileURLWithPath: ProcessInfo.processInfo.environment["CMETAL"] ?? "build/cmetal")
    let options = mode == .metal ? [] : [args[1]]
    cli.arguments = options + ["-O2", "-c", filename, "-o", output.path]
    let done = DispatchSemaphore(value: 0)
    cli.terminationHandler = { _ in done.signal() }
    let (_, cliTime) = try sample {
        try cli.run()
        done.wait()
    }
    guard cli.terminationStatus == 0 else { throw Failure("CLI compilation failed") }
    let expected = try Data(contentsOf: output)
    try FileManager.default.removeItem(at: output)
    let (compiler, setup) = try sample { try Compiler(mode: mode) }
    let (first, firstTime) = try sample { try compiler.compile(source, filename: filename, arguments: flags) }
    guard first.object == expected, (mode == .cpu) == (first.pipelineCount == 0) else {
        throw Failure("Unexpected execution mode or in-memory object differs from CLI")
    }
    print("CMetal \(Compiler.version) \(args[1]) | \(filename) | \(source.count) source bytes | \(expected.count) object bytes")
    if timing {
        print("CLI process and files\(duration(cliTime))")
        print("SDK session creation\(duration(setup))")
    }
    print("First in-memory request | \(counts(first))\(duration(firstTime))")
    var times: [Double] = []
    var last = first
    for _ in 0..<repeats {
        let (value, time) = try sample { try compiler.compile(source, filename: filename, arguments: flags) }
        guard value.object == expected else { throw Failure("Repeated object differs from CLI") }
        last = value
        times.append(time)
    }
    times.sort()
    let median = (times[(repeats - 1) / 2] + times[repeats / 2]) / 2
    print("Resident requests | \(repeats) identical objects | last request \(counts(last))" +
          (timing ? String(format: " | median %.3f ms", median) : ""))
    let (_, fileTime) = try sample { try compiler.run(["-O2", "-c", filename, "-o", output.path]) }
    guard try Data(contentsOf: output) == expected else { throw Failure("File request differs from CLI") }
    print("Resident file request | identical object\(duration(fileTime))")
    print(last.diagnostics, terminator: "")
}

do {
    try run()
} catch {
    FileHandle.standardError.write(Data((error.localizedDescription + "\n").utf8))
    exit(1)
}
