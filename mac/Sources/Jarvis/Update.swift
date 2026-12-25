import AppKit
import SwiftUI
import SystemConfiguration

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
            try sameOwner(next)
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

    /// Signed by whoever signed this app, complete and newer. A build without a certificate has nobody to compare with.
    static func sameOwner(_ app: URL) throws {
        var me: SecCode?, mine: SecStaticCode?, info: CFDictionary?, other: SecStaticCode?, rule: SecRequirement?
        guard SecCodeCopySelf([], &me) == errSecSuccess, let me, SecCodeCopyStaticCode(me, [], &mine) == errSecSuccess, let mine,
              SecCodeCopySigningInformation(mine, SecCSFlags(rawValue: kSecCSSigningInformation), &info) == errSecSuccess,
              let info = info as? [String: Any], let name = info[kSecCodeInfoIdentifier as String] as? String else {
            throw Setup.Problem("macOS could not read the signature of this Jarvis, so nothing was changed.")
        }
        guard let team = info[kSecCodeInfoTeamIdentifier as String] as? String else { return }
        let wanted = "identifier \"\(name)\" and anchor apple generic and certificate leaf[subject.OU] = \"\(team)\""
        let all = SecCSFlags(rawValue: kSecCSCheckAllArchitectures | kSecCSCheckNestedCode | kSecCSStrictValidate)
        guard SecRequirementCreateWithString(wanted as CFString, [], &rule) == errSecSuccess, let rule,
              SecStaticCodeCreateWithPath(app as CFURL, [], &other) == errSecSuccess, let other,
              SecStaticCodeCheckValidity(other, all, rule) == errSecSuccess else {
            throw Setup.Problem("The new version is not signed by the owner of this one, so nothing was changed.")
        }
        // The signature covers this file too. An old Jarvis of the same owner is not an update.
        let about = NSDictionary(contentsOf: app.appending(path: "Contents/Info.plist"))
        guard let version = about?["CFBundleShortVersionString"] as? String,
              Home.version.compare(version, options: .numeric) == .orderedAscending else {
            throw Setup.Problem("The new version is not newer than this one, so nothing was changed.")
        }
    }

    /// The newer app that the daily look has downloaded and checked (`keep` in src/jarvis/updates.py), once: one that
    /// cannot be installed must not keep Jarvis from starting.
    static func takeWaiting(in folder: URL, newerThan version: String) -> URL? {
        struct Note: Decodable { let version, file: String }
        let note = folder.appending(path: "waiting.json")
        guard let data = try? Data(contentsOf: note) else { return nil }
        let tried = folder.appending(path: "tried.json")
        try? FileManager.default.removeItem(at: tried)
        guard (try? FileManager.default.moveItem(at: note, to: tried)) != nil,
              let found = try? JSONDecoder().decode(Note.self, from: data),
              version.compare(found.version, options: .numeric) == .orderedAscending,
              found.file == "new/Jarvis.app" else { return nil }
        let app = folder.appending(path: "new/Jarvis.app")  // not what the note says: it must not choose what is started
        return Home.exists(app) ? app : nil
    }

    private static var online: Bool {
        var nowhere = sockaddr_in(), flags = SCNetworkReachabilityFlags()
        nowhere.sin_len = UInt8(MemoryLayout<sockaddr_in>.size)
        nowhere.sin_family = sa_family_t(AF_INET)
        let route = withUnsafePointer(to: &nowhere) {
            $0.withMemoryRebound(to: sockaddr.self, capacity: 1) { SCNetworkReachabilityCreateWithAddress(nil, $0) }
        }
        return route.map { SCNetworkReachabilityGetFlags($0, &flags) } == true && flags.contains(.reachable) && !flags.contains(.connectionRequired)
    }

    /// Called before anything is on the screen. True: the new app is in place and opens when this one is gone.
    static func installWaiting() -> Bool {
        guard Home.bundled != nil, let data = Home.data, online,  // the new version may need new packages
              let fresh = takeWaiting(in: data.appending(path: "update"), newerThan: Home.version) else { return false }
        do {
            try install(fresh)
            try reopen()
            return true
        } catch {
            NSLog("The waiting update could not be installed: %@", error.localizedDescription)
            return false
        }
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
                case "waiting": Button("Restart Now") { act("install") }.buttonStyle(.ion(.primary))
                case "available": Button("Update and Restart") { act("install") }.buttonStyle(.ion(.primary))
                default: Button("Check for Updates") { act("check") }
                }
            }
            switch state {
            case "current": Help("This is the newest version.")
            case "available", "downloading", "waiting":
                Text("Jarvis \(update.version.str)").font(.headline) + Text("  \(Int64(update.size.double ?? 0).formatted(.byteCount(style: .file)))").foregroundStyle(.secondary)
                ScrollView { Text(update.notes.str).font(.callout).textSelection(.enabled).frame(maxWidth: .infinity, alignment: .leading) }.frame(maxHeight: 160)
                Help(state == "waiting" ? "Ready. It is installed the next time Jarvis starts."
                     : "Your settings and conversations stay. The old app goes to the Trash.")
            case "signin":
                Help("\(update.error.str) Save a GitHub key here that may read the project, or get the new version from the download page.")
                SecretField(label: "GitHub key", provider: "github", saved: store.integrations.vault.strings.contains("github"), prompt: "github_pat_…")
                Button("Open Download Page") { act("page") }
            case "failed":
                Text(update.error.str).foregroundStyle(.red)
                Button("Open Download Page") { act("page") }
            default: EmptyView()
            }
            Toggle("Install updates automatically", isOn: Binding(
                get: { store.settings.background.auto_update.bool },
                set: { store.patch(["background": ["auto_update": .bool($0)]]) }))
            Help("Jarvis looks once a day, downloads quietly and updates itself the next time it starts.")
        }
    }

    private func act(_ action: String) { store.send("update.action", ["action": .string(action)]) }
}
