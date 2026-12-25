import AppKit
import Carbon.HIToolbox
import SwiftUI
import UserNotifications

/// ⌃⌥J brings Jarvis forward, ⌃⌥⌫ stops everything. Carbon hotkeys need no Accessibility permission.
final class Hotkeys {
    static let shared = Hotkeys()
    private var actions: [UInt32: () -> Void] = [:]
    private(set) var taken: [String] = []

    func register(summon: @escaping () -> Void, stop: @escaping () -> Void) {
        guard actions.isEmpty else { return }
        actions = [1: summon, 2: stop]
        var kind = EventTypeSpec(eventClass: OSType(kEventClassKeyboard), eventKind: UInt32(kEventHotKeyPressed))
        InstallEventHandler(GetApplicationEventTarget(), { _, event, _ in
            var id = EventHotKeyID()
            GetEventParameter(event, EventParamName(kEventParamDirectObject), EventParamType(typeEventHotKeyID), nil,
                              MemoryLayout<EventHotKeyID>.size, nil, &id)
            let pressed = id.id
            MainActor.assumeIsolated { Hotkeys.shared.actions[pressed]?() }
            return noErr
        }, 1, &kind, nil, nil)
        for (id, key, label) in [(UInt32(1), kVK_ANSI_J, "⌃⌥J"), (2, kVK_Delete, "⌃⌥⌫")] {
            var ref: EventHotKeyRef?
            let status = RegisterEventHotKey(UInt32(key), UInt32(controlKey | optionKey), EventHotKeyID(signature: 0x4A52_5653, id: id),
                                             GetApplicationEventTarget(), 0, &ref)
            if status != noErr { taken.append(label) }
        }
    }
}

/// What cannot be taken back needs a hand on the mouse: a key, a spoken click or another program does not count.
/// A click made by a program carries that program's number; one from the mouse or trackpad carries 0.
enum Mouse {
    static let kinds: [NSEvent.EventType] = [.leftMouseDown, .leftMouseUp, .rightMouseDown, .rightMouseUp]
    static var clicked: Bool { NSApp.currentEvent.map(byHand) ?? false }
    static func byHand(_ event: NSEvent) -> Bool {
        event.type == .leftMouseUp && event.cgEvent?.getIntegerValueField(.eventSourceUnixProcessID) == 0
    }
}

/// Shown only while the conversation is not in view. A click opens the window; nothing can be approved from here.
final class Notifier: NSObject, UNUserNotificationCenterDelegate {
    var open: () -> Void = {}
    /// The conversation is on screen and in front.
    var seen: () -> Bool = { false }
    private var center: UNUserNotificationCenter? { Bundle.main.bundleIdentifier == nil ? nil : .current() }

    func start() {
        center?.delegate = self
        center?.requestAuthorization(options: [.alert, .sound]) { _, _ in }
    }

    func show(id: String, title: String, body: String) {
        if seen() { return AccessibilityNotification.Announcement("\(title). \(body)").post() }
        let content = UNMutableNotificationContent()
        content.title = title
        content.body = String(body.prefix(300))
        content.sound = .default
        center?.add(UNNotificationRequest(identifier: id, content: content, trigger: nil))
    }

    func clear() { center?.removeAllDeliveredNotifications() }

    /// Asked only while Jarvis is active: then its window is closed or shows something else.
    nonisolated func userNotificationCenter(_ center: UNUserNotificationCenter, willPresent notification: UNNotification) async -> UNNotificationPresentationOptions {
        [.banner, .sound]
    }

    nonisolated func userNotificationCenter(_ center: UNUserNotificationCenter, didReceive response: UNNotificationResponse) async {
        await MainActor.run { open() }
    }
}
