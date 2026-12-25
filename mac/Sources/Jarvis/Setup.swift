import AppKit

/// Where the core lives. An app built from the project uses the project folder. The downloaded app carries its core and
/// sets it up in Application Support: `app` is replaced by every update, `data` (settings, conversations) never is.
enum Home {
    static let support = ProcessInfo.processInfo.environment["JARVIS_SUPPORT"].map { URL(filePath: $0) }
        ?? URL.applicationSupportDirectory.appending(path: "Jarvis")
    static let bundled: URL? = Bundle.main.resourceURL.map { $0.appending(path: "core") }.flatMap { exists($0) ? $0 : nil }
    static let project: URL? = (Bundle.main.object(forInfoDictionaryKey: "JarvisRoot") as? String
        ?? ProcessInfo.processInfo.environment["JARVIS_ROOT"]).map { URL(filePath: $0) }

    static var root: URL? { bundled == nil ? project : support.appending(path: "app") }
    static var environment: URL? { bundled == nil ? project?.appending(path: ".venv") : support.appending(path: "venv") }
    static var data: URL? { bundled == nil ? project?.appending(path: "data") : support.appending(path: "data") }
    static var version: String { Bundle.main.object(forInfoDictionaryKey: "CFBundleShortVersionString") as? String ?? "" }

    static func exists(_ url: URL) -> Bool { FileManager.default.fileExists(atPath: url.path) }
}

/// The first start of a downloaded app, and the first start after an update.
final class Setup {
    struct Problem: LocalizedError { let errorDescription: String?; init(_ text: String) { errorDescription = text } }

    private var process: Process?
    /// Written last, so a setup that was interrupted is done again.
    private static var mark: URL { Home.support.appending(path: "venv/.jarvis-version") }

    static var needed: Bool {
        Home.bundled != nil && (try? String(contentsOf: mark, encoding: .utf8)) != Home.version
    }

    /// Asked once, before anything is downloaded.
    static func allowed() -> Bool {
        if let environment = Home.environment, Home.exists(environment) { return true }
        let alert = NSAlert()
        alert.messageText = "Set up Jarvis?"
        alert.informativeText = "Jarvis needs Python and its packages: a download from github.com and pypi.org that takes about 1.5 GB on this Mac. It takes a few minutes, once.\n\nEverything goes to the folder Jarvis in Library/Application Support."
        alert.addButton(withTitle: "Download and Set Up")
        alert.addButton(withTitle: "Quit")
        return alert.runModal() == .alertFirstButtonReturn
    }

    func run(_ core: URL, say: @escaping (String) -> Void) async throws {
        let files = FileManager.default, app = Home.support.appending(path: "app"), before = Home.support.appending(path: "app-before-update")
        let others = NSRunningApplication.runningApplications(withBundleIdentifier: Bundle.main.bundleIdentifier ?? "")
        guard others.allSatisfy({ $0 == .current }) else { throw Problem("Another Jarvis is still running. Quit it, then press Restart.") }
        try files.createDirectory(at: Home.support, withIntermediateDirectories: true)
        try bringData()
        say("Copying Jarvis…")
        let fresh = Home.support.appending(path: "app-new")
        try? files.removeItem(at: fresh)
        try files.copyItem(at: core, to: fresh)
        if Home.exists(app) {
            try? files.removeItem(at: before)  // the version before the last one
            try files.moveItem(at: app, to: before)
        }
        try files.moveItem(at: fresh, to: app)
        say("Downloading Python and its packages…")
        try await packages(in: app, say: say)
        try Home.version.write(to: Self.mark, atomically: true, encoding: .utf8)
    }

    func stop() { process?.terminate() }

    /// Settings and conversations of a Jarvis that was built from the project on this Mac. The originals stay.
    private func bringData() throws {
        guard let data = Home.data, !Home.exists(data), let old = UserDefaults.standard.string(forKey: "JarvisRoot") else { return }
        let from = URL(filePath: old).appending(path: "data"), part = Home.support.appending(path: "data-new")
        guard Home.exists(from) else { return }
        try? FileManager.default.removeItem(at: part)
        try FileManager.default.copyItem(at: from, to: part)
        try FileManager.default.moveItem(at: part, to: data)
    }

    private func packages(in app: URL, say: @escaping (String) -> Void) async throws {
        let p = Process(), output = Pipe()
        p.executableURL = Bundle.main.bundleURL.appending(path: "Contents/Helpers/uv")
        p.arguments = ["sync", "--locked", "--no-dev", "--inexact", "--managed-python", "--no-progress"]
        p.currentDirectoryURL = app
        p.environment = ProcessInfo.processInfo.environment.merging(["UV_PROJECT_ENVIRONMENT": Home.support.appending(path: "venv").path]) { $1 }
        p.standardOutput = FileHandle.nullDevice
        p.standardError = output
        let ended = AsyncStream<Int32> { c in p.terminationHandler = { c.yield($0.terminationStatus); c.finish() } }
        try p.run()
        process = p
        defer { process = nil }
        var lines: [String] = []
        for try await line in output.fileHandleForReading.bytes.lines {
            let text = line.trimmingCharacters(in: .whitespaces)
            lines = lines.suffix(3) + [text]
            if text.hasPrefix("Downloading") { say(text + "…") } else if text.hasPrefix("Prepared") { say("Installing the packages…") }
        }
        for await status in ended where status != 0 {
            throw Problem("The packages could not be installed. Check the internet connection, then press Restart. \(lines.joined(separator: " "))")
        }
    }
}
