import ApplicationServices
import AVFoundation
import SwiftUI

/// What macOS has to allow. An app appears in most of the lists in System Settings only after it has asked once.
nonisolated enum Permission: String, CaseIterable, Sendable {
    case microphone = "Microphone", accessibility = "Accessibility", screen = "Screen Recording", automation = "Automation"
    enum State: Sendable { case allowed, off, notAsked }

    var why: String {
        switch self {
        case .microphone: "For the wake word and spoken requests."
        case .accessibility: "To move and close windows, and to type in other apps."
        case .screen: "To answer questions about what is on the screen."
        case .automation: "To control windows and keys through System Events, a part of macOS."
        }
    }

    private var pane: String {
        switch self {
        case .microphone: "Privacy_Microphone"
        case .accessibility: "Privacy_Accessibility"
        case .screen: "Privacy_ScreenCapture"
        case .automation: "Privacy_Automation"
        }
    }

    /// Without asking. nil: not known at the moment.
    func state() -> State? {
        switch self {
        case .microphone:
            switch AVCaptureDevice.authorizationStatus(for: .audio) {
            case .authorized: .allowed
            case .notDetermined: .notAsked
            default: .off
            }
        case .accessibility: AXIsProcessTrusted() ? .allowed : .off
        case .screen: Self.screenNow() ? .allowed : .off
        case .automation: Self.state(of: Self.systemEvents(ask: false))
        }
    }

    static func state(of answer: OSStatus) -> State? {
        switch Int(answer) {
        case Int(noErr): .allowed
        case errAEEventNotPermitted: .off
        case errAEEventWouldRequireUserConsent: .notAsked
        default: nil  // System Events is not running
        }
    }

    /// Makes macOS ask, or shows the switch where it no longer does. Call it only after a click.
    func ask() async {
        switch self {
        case .microphone:
            if state() == .notAsked { _ = await AVCaptureDevice.requestAccess(for: .audio) } else { await open() }
        case .accessibility:
            forget("Accessibility")
            _ = AXIsProcessTrustedWithOptions(["AXTrustedCheckOptionPrompt": true] as CFDictionary)
            await open()
        case .screen:
            forget("ScreenCapture")
            _ = CGRequestScreenCaptureAccess()
            await open()
        case .automation:
            await Self.startSystemEvents()
            if Self.state(of: Self.systemEvents(ask: true)) != .allowed { await open() }  // waits for the answer
        }
    }

    @MainActor func open() { NSWorkspace.shared.open(URL(string: "x-apple.systempreferences:com.apple.preference.security?\(pane)")!) }

    /// The switch of an earlier version of Jarvis stays in the list, switched on, but does not count for this one. Without
    /// this the user would switch it off and on for nothing. It touches Jarvis's own entry only.
    private func forget(_ service: String) {
        guard let id = Bundle.main.bundleIdentifier, state() != .allowed else { return }
        _ = Self.run("/usr/bin/tccutil", "reset", service, id)
    }

    /// macOS tells a running program only what was allowed when it started, so a fresh one is asked: see `Start`.
    static let screenQuestion = "--may-see-screen"
    private static func screenNow() -> Bool {
        guard let me = Bundle.main.executablePath else { return CGPreflightScreenCaptureAccess() }
        return run(me, screenQuestion) == 0
    }

    private static func run(_ program: String, _ arguments: String...) -> Int32 {
        let p = Process()
        p.executableURL = URL(filePath: program)
        p.arguments = arguments
        p.standardOutput = FileHandle.nullDevice
        p.standardError = FileHandle.nullDevice
        guard (try? p.run()) != nil else { return -1 }
        p.waitUntilExit()
        return p.terminationStatus
    }

    private static func systemEvents(ask: Bool) -> OSStatus {
        let target = NSAppleEventDescriptor(bundleIdentifier: "com.apple.systemevents")
        return AEDeterminePermissionToAutomateTarget(target.aeDesc, typeWildCard, typeWildCard, ask)
    }

    /// It has no window, and macOS ends it when nobody needs it. Without it there is no answer about it.
    @MainActor static func startSystemEvents() async {
        let quietly = NSWorkspace.OpenConfiguration()
        quietly.activates = false
        quietly.addsToRecentItems = false
        _ = try? await NSWorkspace.shared.openApplication(at: URL(filePath: "/System/Library/CoreServices/System Events.app"), configuration: quietly)
    }
}

struct PermissionSettings: View {
    @State private var states: [Permission: Permission.State] = [:]
    @State private var asking: Permission?

    var body: some View {
        Section {
            ForEach(Permission.allCases, id: \.self) { p in
                LabeledContent {
                    HStack {
                        switch states[p] {
                        case .allowed: Label("Allowed", systemImage: "checkmark.circle.fill").foregroundStyle(.green)
                        case .off: Label("Off", systemImage: "circle.dashed").foregroundStyle(.secondary)
                        case .notAsked: Label("Not asked yet", systemImage: "circle.dashed").foregroundStyle(.secondary)
                        case nil: EmptyView()
                        }
                        if states[p] == .allowed {
                            Button("Open") { p.open() }.accessibilityLabel("Open \(p.rawValue) in System Settings")
                        } else {
                            Button("Allow…") {
                                asking = p
                                Task { await Task.detached { await p.ask() }.value; asking = nil }
                            }
                            .disabled(asking != nil).accessibilityLabel("Allow \(p.rawValue)")
                        }
                    }
                } label: { Text(p.rawValue); Text(p.why).font(.callout).foregroundStyle(.secondary) }
            }
            Help("Jarvis works without these; it tells you when one is missing. After you allow Accessibility or Screen Recording, quit and open Jarvis again.")
        }
        .task {  // System Settings is in front while a switch is changed there, so nothing tells Jarvis about it
            while !Task.isCancelled {
                let now = await Task.detached { Dictionary(uniqueKeysWithValues: Permission.allCases.compactMap { p in p.state().map { (p, $0) } }) }.value
                if now != states { states = now }
                if now[.automation] == nil { await Permission.startSystemEvents() }
                try? await Task.sleep(for: .seconds(1))
            }
        }
    }
}
