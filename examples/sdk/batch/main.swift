// Compare one independent batch with the same requests on a warm session.
// Run from the repository root with make sdk-batch-stats or make profile-sdk-batch.
import CMetal
import Darwin
import Foundation

struct Failure: LocalizedError {
    let errorDescription: String?
    init(_ reason: String) { errorDescription = reason }
}

struct Time {
    let wall, cpu: Double

    static func measure<T>(_ action: () throws -> T) rethrows -> (T, Time) {
        let cpu = clock_gettime_nsec_np(CLOCK_PROCESS_CPUTIME_ID)
        let start = clock_gettime_nsec_np(CLOCK_UPTIME_RAW)
        let value = try action()
        let elapsed = clock_gettime_nsec_np(CLOCK_UPTIME_RAW) - start
        let used = clock_gettime_nsec_np(CLOCK_PROCESS_CPUTIME_ID) - cpu
        return (value, Time(wall: Double(elapsed) / 1e6, cpu: Double(used) / 1e6))
    }

    static func medians(_ times: [Time]) -> String {
        func median(_ values: [Double]) -> Double {
            let sorted = values.sorted(), mid = values.count / 2
            return (sorted[(values.count - 1) / 2] + sorted[mid]) / 2
        }
        return String(format: "%.3f ms wall, %.3f ms CPU", median(times.map(\.wall)), median(times.map(\.cpu)))
    }
}

func run() throws {
    let args = CommandLine.arguments
    let modes: [String: Compiler.Mode] = ["--cpu": .cpu, "--metal": .metal, "--verify": .verify]
    guard args.count == 4, let mode = modes[args[1]], ["--stats", "--profile"].contains(args[2]),
          let repeats = Int(args[3]), (1...1000).contains(repeats) else {
        throw Failure("usage: cmetal-batch (--cpu | --metal | --verify) (--stats | --profile) repeats")
    }
    let cpu = try Compiler(mode: .cpu)
    let compiler = try Compiler(mode: mode)
    let shapes = [("plain", 1), ("plain", 16), ("plain", 64), ("plain", 256), ("headers", 64),
                  ("uneven", 64), ("facts", 64), ("mixed", 64), ("plain", 2048)]
    for (shape, count) in shapes {
        let flags = shape == "facts" ? ["-O2", "--facts"] : ["-O2"]
        let inputs = (0..<count).map { i -> Compiler.Source in
            let prefix = shape == "headers" ? "#include <stdint.h>\n" : ""
            var body = "return x * \(2 * i + 3)u + \(i)u;"
            if shape == "uneven" && i == 0 {
                body = (0..<128).map { "if(x==\($0)) return \($0+1);" }.joined() + body
            }
            var text = prefix + "unsigned predict(unsigned x){\(body)}"
            if shape == "mixed" && i == 0 { text = "#include \"absent-cmetal-input.h\"\n" }
            if shape == "mixed" && i == count - 1 { text = "int f(void){return unknown;}" }
            return Compiler.Source(filename: "candidate.c", contents: text)
        }
        func separate(_ session: Compiler) throws -> [Compilation] {
            try inputs.map { source in
                do {
                    return try session.compile(source.contents, filename: source.filename, arguments: flags)
                } catch CompilerError.failed(let result) {
                    return result
                }
            }
        }
        let expected = try separate(cpu)
        let failures = expected.filter { $0.status != 0 }.count
        guard failures == (shape == "mixed" ? 2 : 0) else { throw Failure("Unexpected reference failure") }
        func check(_ items: [Compilation]) throws {
            guard items.count == count else { throw Failure("Missing results") }
            for (i, item) in items.enumerated() {
                let ref = expected[i]
                guard item.status == ref.status && item.object == ref.object &&
                      item.standardOutput == ref.standardOutput && item.standardError == ref.standardError else {
                    throw Failure("Different output for \(shape) input \(i) of \(count)")
                }
            }
        }
        let warm = try compiler.compileBatch(inputs, arguments: flags)
        try check(warm.results)
        let again = try compiler.compileBatch(inputs, arguments: flags)
        try check(again.results)
        print("\(args[1]) \(shape) | inputs \(count), expected failures \(failures) | " +
              "groups \(again.compilations), retries \(again.retries), splits \(again.splits) | " +
              "dispatches \(again.dispatches), submissions \(again.submissions), new buffers \(again.bufferAllocations)")
        if args[2] == "--stats" { continue }

        // Alternate which operation goes first. Both timers include the
        // Swift copies. Validation and construction of inputs stay outside.
        try check(separate(compiler))
        var singles: [Time] = [], batches: [Time] = []
        for round in 0..<repeats {
            for batch in [round % 2 == 0, round % 2 != 0] {
                if batch {
                    let (result, time) = try Time.measure { try compiler.compileBatch(inputs, arguments: flags) }
                    batches.append(time)
                    try check(result.results)
                } else {
                    let (result, time) = try Time.measure { try separate(compiler) }
                    singles.append(time)
                    try check(result)
                }
            }
        }
        print("  median of \(repeats) | separate \(Time.medians(singles)) | batch \(Time.medians(batches))")
    }
}

do {
    try run()
} catch {
    FileHandle.standardError.write(Data((error.localizedDescription + "\n").utf8))
    exit(1)
}
