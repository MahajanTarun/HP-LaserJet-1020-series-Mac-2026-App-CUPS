import Foundation

struct CommandResult {
    let output: String
    let error: String
    let status: Int32
}

enum CommandRunner {
    static func run(_ command: String, asAdmin: Bool = false) async throws -> CommandResult {
        try await Task.detached(priority: .userInitiated) {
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
                process.arguments = ["-lc", command]
            }

            process.standardOutput = output
            process.standardError = error
            try process.run()
            process.waitUntilExit()

            return CommandResult(
                output: String(data: output.fileHandleForReading.readDataToEndOfFile(), encoding: .utf8) ?? "",
                error: String(data: error.fileHandleForReading.readDataToEndOfFile(), encoding: .utf8) ?? "",
                status: process.terminationStatus
            )
        }.value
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
