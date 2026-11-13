import Foundation

struct CommandResult {
    let output: String
    let error: String
    let status: Int32
}

private final class DataBox: @unchecked Sendable {
    var data = Data()
}

enum CommandRunner {
    /// Runs a shell command and returns its output.
    ///
    /// Commands run with `zsh -f` so the user's shell startup files cannot slow down
    /// the 3-second status polling or pollute command output. All commands in this app
    /// use absolute paths, so no login environment is needed.
    static func run(_ command: String, asAdmin: Bool = false) async throws -> CommandResult {
        try await Task.detached(priority: .userInitiated) {
            try runBlocking(command, asAdmin: asAdmin)
        }.value
    }

    private static func runBlocking(_ command: String, asAdmin: Bool) throws -> CommandResult {
        let process = Process()
        let output = Pipe()
        let error = Pipe()

        if asAdmin {
            process.executableURL = URL(fileURLWithPath: "/usr/bin/osascript")
            process.arguments = [
                "-e",
                "do shell script \(appleScriptString(command)) with administrator privileges"
            ]
        } else {
            process.executableURL = URL(fileURLWithPath: "/bin/zsh")
            process.arguments = ["-f", "-c", command]
        }

        process.standardOutput = output
        process.standardError = error
        try process.run()

        // Drain both pipes concurrently *before* waiting for exit. Reading after
        // waitUntilExit() deadlocks once a command writes more than the 64 KB pipe buffer
        // (for example a long `lpstat` job listing).
        let errorBox = DataBox()
        let errorDone = DispatchSemaphore(value: 0)
        DispatchQueue.global(qos: .userInitiated).async {
            errorBox.data = error.fileHandleForReading.readDataToEndOfFile()
            errorDone.signal()
        }
        let outputData = output.fileHandleForReading.readDataToEndOfFile()
        errorDone.wait()
        process.waitUntilExit()

        return CommandResult(
            output: String(data: outputData, encoding: .utf8) ?? "",
            error: String(data: errorBox.data, encoding: .utf8) ?? "",
            status: process.terminationStatus
        )
    }

    static func runWithAdminFallback(_ command: String) async throws -> CommandResult {
        let result = try await run(command)
        guard result.status != 0, needsAdmin(result) else {
            return result
        }

        return try await run(command, asAdmin: true)
    }

    static func shellQuote(_ value: String) -> String {
        "'" + value.replacingOccurrences(of: "'", with: "'\\''") + "'"
    }

    /// True when the user dismissed the macOS administrator password prompt.
    static func isUserCancelled(_ result: CommandResult) -> Bool {
        let text = (result.error + result.output).lowercased()
        return text.contains("user canceled") || text.contains("user cancelled") || text.contains("(-128)")
    }

    private static func needsAdmin(_ result: CommandResult) -> Bool {
        let text = [result.output, result.error]
            .joined(separator: "\n")
            .lowercased()

        return text.contains("not authorized")
            || text.contains("unauthorized")
            || text.contains("permission denied")
            || text.contains("operation not permitted")
            || text.contains("administrator")
            || text.contains("forbidden")
            || text.contains("client-error-forbidden")
    }

    private static func appleScriptString(_ value: String) -> String {
        "\"" + value
            .replacingOccurrences(of: "\\", with: "\\\\")
            .replacingOccurrences(of: "\"", with: "\\\"") + "\""
    }
}
