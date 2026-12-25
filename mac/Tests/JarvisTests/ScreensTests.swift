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
