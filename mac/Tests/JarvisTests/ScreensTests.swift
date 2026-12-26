import AppKit
import SwiftUI
import Testing
@testable import Jarvis

@Test func timesScalesAndComparisonInputs() {
    #expect(HourLine.hour("2026-12-25T14:30") == 14.5 && HourLine.hour("") == 0)
    #expect(HourLine.points([["time": "2026-12-25T01:00", "aqi": 5], ["time": "2026-12-25T02:00", "aqi": nil]], "aqi").count == 1)
    #expect(AirIndex(["us_aqi": 40, "category": "Good"])?.label == "US AQI" && AirIndex(.null) == nil)
    #expect(localTime("2026-12-25T05:00:00.123456+00:00") != "2026-12-25T05:00:00.123456+00:00" && localTime("x") == "x")
    var c = Comparison()
    #expect(!c.ready)
    c.left = " /a.csv "; c.right = "/b.xlsx"; c.keys = "ID, , Facility "
    #expect(c.ready && c.inputs["left"] == "/a.csv" && c.inputs["keys"] == ["ID", "Facility"])
    #expect(Comparison(c.inputs).inputs == c.inputs)
}

/// Opening a screen may ask the core for data, and nothing else.
@Test func openingAScreenOnlyReads() async throws {
    let store = Store()
    var sent: [JSON] = []
    store.transport = { sent.append(JSON(text: $0)!) }
    store.apply(["type": "ready", "state": "idle"])
    let screens: [AnyView] = [AnyView(DeskView()), AnyView(WeatherView()), AnyView(RunsView()), AnyView(AuditView()), AnyView(RepairView())]
    let windows = screens.map { screen in
        let window = NSWindow(contentRect: .init(x: 0, y: 0, width: 900, height: 700), styleMask: [.borderless], backing: .buffered, defer: false)
        window.isReleasedWhenClosed = false
        window.contentView = NSHostingView(rootView: screen.environment(store))
        window.contentView?.layoutSubtreeIfNeeded()
        return window
    }
    try await Task.sleep(for: .milliseconds(300))
    let types = Set(sent.map(\.type.str))
    #expect(types.isSuperset(of: ["weather.get", "runs.action", "audit.query", "selfheal.action"]) && types.contains { $0.hasPrefix("desk") })
    #expect(sent.allSatisfy { ["", "list"].contains($0.action.str) }, "\(sent)")
    withExtendedLifetime(windows) {}
}

/// ⌘↩ answers a question that may be answered by key. Nothing on the keyboard answers one that needs a click.
@Test func onlyAClickAnswersARedCard() async throws {
    for tier in [2, 3] {
        let store = Store()
        var sent: [JSON] = []
        store.transport = { sent.append(JSON(text: $0)!) }
        store.apply(["type": "ready", "state": "idle"])
        store.apply(["type": "approval.request", "approval_id": "a", "call_id": "a", "tool": "t", "tier": .number(Double(tier)), "summary": "Do it?", "timeout_s": 60])
        let window = NSWindow(contentRect: .init(x: 0, y: 0, width: 480, height: 300), styleMask: [.titled], backing: .buffered, defer: false)
        window.isReleasedWhenClosed = false
        window.contentView = NSHostingView(rootView: ApprovalCard(approval: store.approvals[0], first: true).environment(store))
        window.contentView?.layoutSubtreeIfNeeded()
        try await Task.sleep(for: .milliseconds(200))
        for (key, code, flags) in [("\r", 36, NSEvent.ModifierFlags.command), ("\r", 36, []), (" ", 49, [])] {
            let event = try #require(NSEvent.keyEvent(with: .keyDown, location: .zero, modifierFlags: flags, timestamp: 0, windowNumber: window.windowNumber,
                                                      context: nil, characters: key, charactersIgnoringModifiers: key, isARepeat: false, keyCode: UInt16(code)))
            if !window.performKeyEquivalent(with: event) { window.sendEvent(event) }
            try await Task.sleep(for: .milliseconds(100))
        }
        #expect(sent.count { $0.type.str.hasPrefix("approval") } == (tier == 2 ? 1 : 0), "tier \(tier): \(sent)")
    }
}

/// A label right on selectable text crashes the app as soon as VoiceOver reads it (see selectable(saying:)). Only a real screen
/// reader sets that off, so this looks at the code: between the two there has to be an element of its own.
@Test func selectableTextHasNoLabelOfItsOwn() throws {
    let sources = URL(filePath: #filePath).deletingLastPathComponent().appending(path: "../../Sources/Jarvis").standardized
    let files = try FileManager.default.contentsOfDirectory(at: sources, includingPropertiesForKeys: nil).filter { $0.pathExtension == "swift" }
    #expect(files.count > 10)
    let both = #/\.textSelection\(\.enabled\)(?<between>(\s*\.\w+(\([^\n]*?\))?)*?)\s*\.accessibilityLabel\(/#
    for file in files {
        for found in try String(contentsOf: file, encoding: .utf8).matches(of: both) {
            #expect(found.between.contains(".accessibilityElement("), "\(file.lastPathComponent): \(found.0)")
        }
    }
}
