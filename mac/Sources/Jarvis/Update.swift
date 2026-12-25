import AppKit
import SwiftUI

/// The last step of an update. The core has downloaded and checked the new app; this puts it in the place of this one.
enum Update {
    static func install(_ fresh: URL, over app: URL = Bundle.main.bundleURL) throws {
        let files = FileManager.default, folder = app.deletingLastPathComponent()
        guard files.isWritableFile(atPath: folder.path) else {
            throw Setup.Problem("Jarvis cannot be replaced where it is now. Move it to the Applications folder and open it from there.")
        }
        // Copied next to the old one first: the step that counts is then only a change of names.
        let next = folder.appending(path: ".Jarvis-new.app")
        try? files.removeItem(at: next)
        try files.copyItem(at: fresh, to: next)
        var trashed: NSURL?
        do {
            try files.trashItem(at: app, resultingItemURL: &trashed)
            try files.moveItem(at: next, to: app)
        } catch {
            if let trashed = trashed as URL?, !Home.exists(app) { try? files.moveItem(at: trashed, to: app) }
            try? files.removeItem(at: next)
            throw error
        }
        // macOS keeps the signature of the app it knows at this place, and would refuse to open another one there.
        try? files.setAttributes([.modificationDate: Date()], ofItemAtPath: app.path)
        LSRegisterURL(app as CFURL, true)
    }

    /// Opens the new app as soon as this one, with its core, is gone.
    static func reopen(_ app: URL = Bundle.main.bundleURL) throws {
        let p = Process()
        p.executableURL = URL(filePath: "/bin/sh")
        p.arguments = ["-c", "while /bin/kill -0 \"$0\" 2>/dev/null; do /bin/sleep 0.2; done; exec /usr/bin/open \"$1\"",
                       String(ProcessInfo.processInfo.processIdentifier), app.path]
        try p.run()
    }
}

/// Settings, General: which version this is, and the way to the next one.
struct UpdateSection: View {
    @Environment(Store.self) private var store

    var body: some View {
        let update = store.update, state = update.state.str
        Section("Version") {
            LabeledContent(store.version) {
                switch state {
                case "checking": ProgressView().controlSize(.small)
                case "downloading": ProgressView(value: update.percent.double ?? 0, total: 100).frame(width: 160)
                case "ready": Text("Restarting…").foregroundStyle(.secondary)
                case "available": Button("Update and Restart") { act("install") }.buttonStyle(.ion(.primary))
                default: Button("Check for Updates") { act("check") }
                }
            }
            switch state {
            case "current": Help("This is the newest version.")
            case "available", "downloading":
                Text("Jarvis \(update.version.str)").font(.headline) + Text("  \(Int64(update.size.double ?? 0).formatted(.byteCount(style: .file)))").foregroundStyle(.secondary)
                ScrollView { Text(update.notes.str).font(.callout).textSelection(.enabled).frame(maxWidth: .infinity, alignment: .leading) }.frame(maxHeight: 160)
                Help("Your settings and conversations stay. The old app goes to the Trash.")
            case "signin":
                Help("\(update.error.str) Save a GitHub key here that may read the project, or get the new version from the download page.")
                SecretField(label: "GitHub key", provider: "github", saved: store.integrations.vault.strings.contains("github"), prompt: "github_pat_…")
                Button("Open Download Page") { act("page") }
            case "failed":
                Text(update.error.str).foregroundStyle(.red)
                Button("Open Download Page") { act("page") }
            default: EmptyView()
            }
        }
    }

    private func act(_ action: String) { store.send("update.action", ["action": .string(action)]) }
}
