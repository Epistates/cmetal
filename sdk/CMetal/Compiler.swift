import CMetalCore
import Foundation

private func copyBytes(_ view: cmetal_bytes) -> Data {
    guard let bytes = view.data else { return Data() }
    return Data(bytes: bytes, count: view.size)
}

/// A snapshot of a completed request. All byte buffers belong to the caller.
public struct Compilation: Sendable {
    public let status: Int32
    /// Mach-O bytes for a successful in-memory compile. Empty for file requests.
    public let object: Data
    public let standardOutput: Data
    public let standardError: Data
    /// Number of Metal pipelines cached in the session after this call.
    public let pipelineCount: UInt64
    /// New compiler buffers allocated during this call.
    public let bufferAllocations: UInt64

    public var diagnostics: String { String(decoding: standardError, as: UTF8.self) }

    fileprivate init(taking result: OpaquePointer) {
        defer { cmetal_result_destroy(result) }
        self.init(copying: result)
    }

    fileprivate init(copying result: OpaquePointer) {
        status = cmetal_result_status(result)
        object = copyBytes(cmetal_result_object(result))
        standardOutput = copyBytes(cmetal_result_stdout(result))
        standardError = copyBytes(cmetal_result_stderr(result))
        pipelineCount = cmetal_result_pipelines(result)
        bufferAllocations = cmetal_result_allocations(result)
    }
}

/// A completed request for independent sources. Check each result's status.
/// The batch owns shared work counts and any --stats or --profile output.
public struct CompilationBatch: Sendable {
    public let results: [Compilation]
    public let standardError: Data
    public let pipelineCount: UInt64
    public let bufferAllocations: UInt64
    public let compilations: UInt64
    public let retries: UInt64
    public let dispatches: UInt64
    public let splits: UInt64
    public let submissions: UInt64

    fileprivate init(taking owner: OpaquePointer) {
        defer { cmetal_result_destroy(owner) }
        results = (0..<cmetal_result_count(owner)).map { index in
            // The C owner guarantees a child for every index in this range.
            Compilation(copying: cmetal_result_at(owner, index)!)
        }
        standardError = copyBytes(cmetal_result_stderr(owner))
        pipelineCount = cmetal_result_pipelines(owner)
        bufferAllocations = cmetal_result_allocations(owner)
        let counts = cmetal_result_batch_stats(owner)
        compilations = counts.compilations
        retries = counts.retries
        dispatches = counts.dispatches
        splits = counts.splits
        submissions = counts.submissions
    }
}

public enum CompilerError: LocalizedError, Sendable {
    case incompatibleABI(expected: UInt32, found: UInt32)
    case invalidArgument(String)
    case allocationFailed
    /// Retains the complete diagnostic and output bytes, even on failure.
    case failed(Compilation)

    public var errorDescription: String? {
        switch self {
        case let .incompatibleABI(expected, found):
            return "Expected CMetal ABI \(expected), found \(found)."
        case let .invalidArgument(message):
            return message
        case .allocationFailed:
            return "CMetal could not allocate a result."
        case let .failed(result):
            return result.diagnostics.isEmpty ? "CMetal exited with status \(result.status)." : result.diagnostics
        }
    }
}

/// A reusable compiler. Calls are synchronous. The native session serializes
/// access to its queue and buffers. Separate instances can compile concurrently.
public final class Compiler: @unchecked Sendable {
    public enum Mode: Sendable {
        case metal
        case cpu
        /// Compare the Metal and CPU implementations on every request.
        case verify

        fileprivate var value: UInt32 {
            switch self {
            case .metal: return CMETAL_MODE_METAL
            case .cpu: return CMETAL_MODE_CPU
            case .verify: return CMETAL_MODE_VERIFY
            }
        }
    }

    public struct Source: Sendable {
        public let filename: String
        public let contents: Data

        public init(filename: String, contents: Data) {
            self.filename = filename
            self.contents = contents
        }

        public init(filename: String, contents: String) {
            self.init(filename: filename, contents: Data(contents.utf8))
        }
    }

    public enum Archive: Sendable {
        /// Read CMETAL_BINARY_ARCHIVE when the session is created.
        case environment
        case disabled
        /// Require this binary archive. A missing pipeline is an error.
        case file(String)
    }

    public static var version: String { String(cString: cmetal_version()) }
    public static var abiVersion: UInt32 { cmetal_abi_version() }

    private let session: OpaquePointer

    public init(mode: Mode = .metal, archive: Archive = .environment) throws {
        guard Self.abiVersion == CMETAL_ABI_VERSION else {
            throw CompilerError.incompatibleABI(expected: CMETAL_ABI_VERSION, found: Self.abiVersion)
        }
        var error: OpaquePointer?
        let handle: OpaquePointer?
        switch archive {
        case .environment:
            handle = cmetal_session_create(mode.value, nil, &error)
        case .disabled:
            handle = cmetal_session_create(mode.value, "", &error)
        case let .file(path):
            guard !path.isEmpty && !path.utf8.contains(0) else {
                throw CompilerError.invalidArgument("Expected a nonempty archive path without NUL bytes.")
            }
            handle = cmetal_session_create(mode.value, path, &error)
        }
        guard let handle else {
            guard let error else { throw CompilerError.allocationFailed }
            throw CompilerError.failed(Compilation(taking: error))
        }
        session = handle
    }

    deinit { cmetal_session_destroy(session) }

    /// Compile UTF-8 source to an arm64 object without writing either file.
    public func compile(_ source: String, filename: String = "input.c",
                        arguments: [String] = []) throws -> Compilation {
        try compile(Data(source.utf8), filename: filename, arguments: arguments)
    }

    /// Quoted includes start beside filename, which need not exist on disk.
    /// Pass only compilation flags. Use run for file-based output or linking.
    public func compile(_ source: Data, filename: String = "input.c",
                        arguments: [String] = []) throws -> Compilation {
        guard !filename.utf8.contains(0) else {
            throw CompilerError.invalidArgument("A source filename cannot contain a NUL byte.")
        }
        return try request(arguments) { argc, argv in
            source.withUnsafeBytes { bytes in
                cmetal_compile(session, filename, bytes.baseAddress, bytes.count, argc, argv)
            }
        }
    }

    /// Compile independent translation units in order. Names may repeat.
    /// Source errors remain on the corresponding results. Invalid requests
    /// and failures of the compiler or verification throw. Use --batch-size
    /// to override the group limit of 64 on CPU or 2048 on Metal and Verify.
    /// Each group can have at most 256 sources requiring preprocessing.
    public func compileBatch(_ sources: [Source], arguments: [String] = []) throws -> CompilationBatch {
        guard sources.allSatisfy({ !$0.filename.utf8.contains(0) }) else {
            throw CompilerError.invalidArgument("A source filename cannot contain a NUL byte.")
        }
        if sources.count == 1 {
            let source = sources[0]
            let owner = try ownedResult(arguments) { argc, argv in
                source.filename.withCString { name in
                    source.contents.withUnsafeBytes { bytes in
                        var input = cmetal_source(filename: name, data: bytes.baseAddress, size: bytes.count)
                        return cmetal_compile_batch(session, 1, &input, argc, argv)
                    }
                }
            }
            return CompilationBatch(taking: owner)
        }
        // Keep all pointers alive until C returns, without nesting one
        // withUnsafeBytes closure for every input in a large batch.
        let names = sources.map { $0.filename as NSString }
        let buffers = sources.map { $0.contents as NSData }
        let owner = try withExtendedLifetime((names, buffers)) {
            let inputs = zip(names, buffers).map { name, bytes in
                cmetal_source(filename: name.utf8String, data: bytes.bytes, size: bytes.length)
            }
            return try ownedResult(arguments) { argc, argv in
                inputs.withUnsafeBufferPointer {
                    cmetal_compile_batch(session, $0.count, $0.baseAddress, argc, argv)
                }
            }
        }
        return CompilationBatch(taking: owner)
    }

    /// Run a file-based request with trusted CLI arguments, omitting argv[0].
    /// This can write files and launch Apple's linker and other native tools.
    public func run(_ arguments: [String]) throws -> Compilation {
        try request(arguments) { argc, argv in cmetal_run(session, argc, argv) }
    }

    private func request(
        _ arguments: [String],
        _ invoke: (Int, UnsafePointer<UnsafePointer<CChar>?>?) -> OpaquePointer?
    ) throws -> Compilation {
        Compilation(taking: try ownedResult(arguments, invoke))
    }

    private func ownedResult(
        _ arguments: [String],
        _ invoke: (Int, UnsafePointer<UnsafePointer<CChar>?>?) -> OpaquePointer?
    ) throws -> OpaquePointer {
        // One contiguous buffer keeps every C string alive for the entire
        // call and avoids a nested withCString closure per input argument.
        var bytes: [CChar] = []
        var offsets: [Int] = []
        for argument in arguments {
            guard !argument.utf8.contains(0) else {
                throw CompilerError.invalidArgument("A compiler argument cannot contain a NUL byte.")
            }
            offsets.append(bytes.count)
            bytes.append(contentsOf: argument.utf8CString)
        }
        let result = bytes.withUnsafeBufferPointer { buffer in
            let pointers = offsets.map { buffer.baseAddress?.advanced(by: $0) }
            return pointers.withUnsafeBufferPointer { invoke($0.count, $0.baseAddress) }
        }
        guard let result else { throw CompilerError.allocationFailed }
        guard cmetal_result_status(result) == 0 else {
            throw CompilerError.failed(Compilation(taking: result))
        }
        return result
    }
}
