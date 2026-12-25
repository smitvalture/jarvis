import AppKit
import SwiftUI

/// A small globe on top of everything while the window is not in front. It shows the same as the large one.
/// Drag it anywhere, click it to talk or to stop, double-click it to open Jarvis.
final class FloatingGlobe {
    static let size = CGSize(width: 240, height: 236)
    private let store: Store
    private let panel: NSPanel

    init(store: Store, open: @escaping () -> Void) {
        self.store = store
        panel = NSPanel(contentRect: CGRect(origin: .zero, size: Self.size), styleMask: [.borderless, .nonactivatingPanel], backing: .buffered, defer: true)
        panel.identifier = .init("float")
        panel.title = "Jarvis"
        panel.level = .floating
        panel.collectionBehavior = [.canJoinAllSpaces, .fullScreenAuxiliary, .ignoresCycle]
        panel.isOpaque = false; panel.backgroundColor = .clear; panel.hasShadow = false
        panel.hidesOnDeactivate = false; panel.canHide = false; panel.isReleasedWhenClosed = false; panel.becomesKeyOnlyIfNeeded = true
        panel.animationBehavior = .utilityWindow
        panel.contentView = Handle(rootView: AnyView(Face().environment(store).preferredColorScheme(.dark)), store: store, open: open)
        panel.setFrameAutosaveName("floating-globe")
        let center = NotificationCenter.default
        for name in [NSApplication.didBecomeActiveNotification, NSApplication.didResignActiveNotification, NSApplication.didHideNotification,
                     NSWindow.didMiniaturizeNotification, NSWindow.didDeminiaturizeNotification, NSWindow.didBecomeMainNotification, NSWindow.willCloseNotification,
                     NSApplication.didChangeScreenParametersNotification] {
            center.addObserver(forName: name, object: nil, queue: .main) { [weak self] _ in
                Task { @MainActor in self?.update() }  // a moment later: a window that is closing still counts as open now
            }
        }
        watch()
    }

    /// Not without the core, and not while a game runs: it must cost a game nothing.
    static func wanted(_ store: Store, windowInFront: Bool) -> Bool {
        store.online && store.settings.background.floating_globe.bool && store.settings.onboarding_complete.bool
            && store.integrations.game.string == nil && !windowInFront
    }

    private func watch() {
        withObservationTracking { update() } onChange: { [weak self] in Task { @MainActor in self?.watch() } }
    }

    private func update() {
        let front = NSApp.isActive && NSApp.windows.contains { $0.identifier?.rawValue.contains("main") == true && $0.isVisible && !$0.isMiniaturized }
        guard Self.wanted(store, windowInFront: front) else { return panel.orderOut(nil) }
        // The screen it stood on may be gone, and the first time it has no place yet.
        let middle = CGPoint(x: panel.frame.midX, y: panel.frame.midY)
        if panel.frame.origin == .zero || !NSScreen.screens.contains(where: { $0.frame.contains(middle) }), let screen = NSScreen.main?.visibleFrame {
            panel.setFrameOrigin(CGPoint(x: screen.maxX - Self.size.width - 4, y: screen.minY + 4))
        }
        if !panel.isVisible { panel.orderFrontRegardless() }
    }

    /// Tells a click from a drag.
    private final class Handle: NSHostingView<AnyView> {
        private let store: Store, open: () -> Void
        private var down = CGPoint.zero, dragged = false, began = false
        private var stopping: Task<Void, Never>?

        init(rootView: AnyView, store: Store, open: @escaping () -> Void) {
            self.store = store; self.open = open
            super.init(rootView: rootView)
            sizingOptions = []
            toolTip = "Click to talk or to stop. Double-click to open Jarvis. Drag to move. Right-click for more."
        }
        required init(rootView: AnyView) { fatalError("not used") }
        required init?(coder: NSCoder) { fatalError("not used") }

        override func acceptsFirstMouse(for event: NSEvent?) -> Bool { true }
        override func hitTest(_ point: NSPoint) -> NSView? { super.hitTest(point) == nil ? nil : self }
        override func mouseDown(with event: NSEvent) { down = event.locationInWindow; dragged = false }
        override func mouseDragged(with event: NSEvent) {
            let p = event.locationInWindow
            guard let window, dragged || hypot(p.x - down.x, p.y - down.y) > 3 else { return }
            dragged = true
            window.setFrameOrigin(CGPoint(x: window.frame.minX + p.x - down.x, y: window.frame.minY + p.y - down.y))  // it stays under the hand where it was taken
        }
        override func mouseUp(with event: NSEvent) {
            guard !dragged else { return }
            if event.clickCount == 1 {
                began = !store.voice.active && !working
                guard working else { return press() }
                stopping = Task { [store] in  // unless a second click follows: opening the window must not end the work
                    try? await Task.sleep(for: .seconds(NSEvent.doubleClickInterval))
                    if !Task.isCancelled { store.send("run.cancel") }
                }
            } else if event.clickCount == 2 {
                stopping?.cancel()
                if began { store.send("run.cancel") }  // the first of the two clicks must not leave the microphone open
                open()
            }
        }
        /// A question may need to be read and clicked, so then the window opens.
        private func press() { if store.approvals.isEmpty { store.send(working ? "run.cancel" : "voice.listen") } else { open() } }
        private var working: Bool { store.busy && store.approvals.isEmpty && !store.voice.active }
        override func menu(for event: NSEvent) -> NSMenu? {
            let menu = NSMenu()
            menu.autoenablesItems = false  // SwiftUI's view answers "not possible" to every command it does not know
            func add(_ title: String, _ action: Selector) -> NSMenuItem {
                let item = menu.addItem(withTitle: title, action: action, keyEquivalent: "")
                item.target = self
                return item
            }
            _ = add("Open Jarvis", #selector(show))
            if store.voice.active { _ = add("Stop Listening", #selector(rest)) }
            else if store.busy || store.speaking != nil { _ = add("Stop", #selector(rest)) }
            add("Listen for “Hey \(store.name)”", #selector(listen)).state = store.settings.voice.wake_word.bool ? .on : .off
            menu.addItem(.separator())
            _ = add("Hide Floating Globe", #selector(leave))
            _ = add("Quit Jarvis", #selector(quit))
            return menu
        }
        @objc private func rest() { store.send("run.cancel") }
        @objc private func listen() { store.patch(["voice": ["wake_word": .bool(!store.settings.voice.wake_word.bool)]]) }
        @objc private func quit() { NSApp.terminate(nil) }
        @objc private func show() { open() }
        @objc private func leave() { store.patch(["background": ["floating_globe": false]]) }

        override func isAccessibilityElement() -> Bool { true }
        override func accessibilityRole() -> NSAccessibility.Role? { .button }
        override func accessibilityLabel() -> String? { "Talk to \(store.name). \(store.statusText)" }
        override func accessibilityPerformPress() -> Bool { press(); return true }
    }
}

/// Only the globe itself: the desktop shows through between its lines. One line below it when there is something to say.
private struct Face: View {
    @Environment(Store.self) private var store

    var body: some View {
        VStack(spacing: 2) {
            Globe(small: true).frame(width: 164, height: 164)
                .shadow(color: .black.opacity(0.95), radius: 0.8)  // light lines need an edge on a white page
                .background { Circle().fill(.black.opacity(0.04)).padding(8) }  // the mouse falls through what is fully clear
            if let line {
                Text(line).font(.system(size: 12, weight: .medium)).foregroundStyle(.white).lineLimit(2).multilineTextAlignment(.center)
                    .padding(.horizontal, 12).padding(.vertical, 6)
                    .background(Ion.void.opacity(0.55), in: .rect(cornerRadius: 14)).glassy(.rect(cornerRadius: 14))
                    .transition(.opacity)
            }
        }
        .padding(8).frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .top)
        .animation(.easeOut(duration: 0.2), value: line == nil)
    }

    private var line: String? {
        if !store.approvals.isEmpty { return "\(store.name) has a question. Click to see it." }
        if store.voice.active { return store.voice.text.isEmpty ? nil : store.voice.text }
        return nil
    }
}
