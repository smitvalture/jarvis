import AppKit
import SwiftUI

/// Glowing rings around controls in other apps, for "where do I click?". They let every click through and go with the
/// next one, or by themselves after half a minute.
final class Marks {
    struct Mark: Equatable {
        /// As the controls report it: from the top left corner of the main screen, downwards.
        let frame: CGRect
        let note: String
        init(_ m: JSON) {
            frame = CGRect(x: m.x.double ?? 0, y: m.y.double ?? 0, width: m.w.double ?? 0, height: m.h.double ?? 0)
            note = m.note.str
        }
    }

    /// Where a ring and its note go, in the coordinates of AppKit (from the bottom left corner, upwards).
    struct Place: Equatable {
        let ring: CGRect, note: CGRect
        var panel: CGRect { (note.isEmpty ? ring : ring.union(note)).insetBy(dx: -14, dy: -14) }

        /// The note is under the ring, or above it where there is no room, and always on the screen.
        init(_ mark: CGRect, note size: CGSize, mainHeight: CGFloat, screens: [CGRect]) {
            ring = CGRect(x: mark.minX, y: mainHeight - mark.maxY, width: mark.width, height: mark.height).insetBy(dx: -8, dy: -8)
            guard size != .zero else { note = .zero; return }
            let middle = CGPoint(x: ring.midX, y: ring.midY)
            let screen = screens.first { $0.contains(middle) } ?? screens.first ?? ring
            let x = min(max(ring.midX - size.width / 2, screen.minX + 8), screen.maxX - size.width - 8)
            let under = ring.minY - 10 - size.height
            let y = under > screen.minY + 8 ? under : min(ring.maxY + 10, screen.maxY - size.height - 8)
            note = CGRect(origin: CGPoint(x: x, y: y), size: size)
        }
    }

    private var panels: [NSPanel] = []
    private var watching: [Any] = []
    private var ending: Task<Void, Never>?

    func show(_ marks: [Mark]) {
        clear()
        guard !marks.isEmpty, let main = NSScreen.screens.first else { return }
        for (i, mark) in marks.enumerated() where mark.frame.width > 0 && mark.frame.height > 0 {
            let label = Label(number: marks.count > 1 ? i + 1 : nil, text: mark.note)
            let size = mark.note.isEmpty && marks.count == 1 ? .zero : NSHostingView(rootView: label).fittingSize
            let place = Place(mark.frame, note: size, mainHeight: main.frame.height, screens: NSScreen.screens.map(\.visibleFrame))
            let panel = NSPanel(contentRect: place.panel, styleMask: [.borderless, .nonactivatingPanel], backing: .buffered, defer: false)
            panel.identifier = .init("mark")
            panel.level = .screenSaver  // an open menu must not cover it
            panel.collectionBehavior = [.canJoinAllSpaces, .fullScreenAuxiliary, .ignoresCycle, .stationary]
            panel.isOpaque = false; panel.backgroundColor = .clear; panel.hasShadow = false
            panel.ignoresMouseEvents = true; panel.hidesOnDeactivate = false; panel.isReleasedWhenClosed = false
            panel.contentView = NSHostingView(rootView: Face(place: place, label: label).preferredColorScheme(.dark))
            panel.setFrame(place.panel, display: true)
            panel.orderFrontRegardless()
            panels.append(panel)
        }
        let clicks: NSEvent.EventTypeMask = [.leftMouseDown, .rightMouseDown]
        watching = [NSEvent.addGlobalMonitorForEvents(matching: clicks) { [weak self] _ in self?.clear() },
                    NSEvent.addLocalMonitorForEvents(matching: clicks) { [weak self] in self?.clear(); return $0 }].compactMap(\.self)
        ending = Task { [weak self] in
            try? await Task.sleep(for: .seconds(30))
            if !Task.isCancelled { self?.clear() }
        }
        let said = marks.map(\.note).filter { !$0.isEmpty }.joined(separator: ". ")
        if !said.isEmpty { NSAccessibility.post(element: NSApp as Any, notification: .announcementRequested, userInfo: [.announcement: said]) }
    }

    func clear() {
        ending?.cancel(); ending = nil
        watching.forEach(NSEvent.removeMonitor); watching = []
        panels.forEach { $0.orderOut(nil) }; panels = []
    }

    private struct Label: View {
        let number: Int?
        let text: String
        var body: some View {
            HStack(spacing: 8) {
                if let number { Text("\(number)").font(.system(size: 13, weight: .bold)).foregroundStyle(Ion.gold) }
                if !text.isEmpty { Text(text).font(.system(size: 13, weight: .medium)).foregroundStyle(.white) }
            }
            .fixedSize().padding(.horizontal, 12).padding(.vertical, 7)
            .background(Ion.void.opacity(0.8), in: .rect(cornerRadius: 12)).overlay { RoundedRectangle(cornerRadius: 12).strokeBorder(Ion.ion.opacity(0.7)) }
        }
    }

    private struct Face: View {
        let place: Place
        let label: Label
        @Environment(\.accessibilityReduceMotion) private var still
        @State private var here = false

        var body: some View {
            ZStack {
                RoundedRectangle(cornerRadius: 10).strokeBorder(Ion.ion, lineWidth: 3)
                    .shadow(color: Ion.ion, radius: 6).shadow(color: .black.opacity(0.6), radius: 1)
                    .overlay { RoundedRectangle(cornerRadius: 12).strokeBorder(Ion.gold.opacity(0.8), lineWidth: 1).padding(-3) }
                    .frame(width: place.ring.width, height: place.ring.height)
                    .scaleEffect(here || still ? 1 : 1.25)
                    .position(at(place.ring))
                if !place.note.isEmpty { label.position(at(place.note)) }
            }
            .opacity(here ? 1 : 0)
            .onAppear { withAnimation(still ? .linear(duration: 0.15) : .spring(duration: 0.4, bounce: 0)) { here = true } }
        }

        private func at(_ r: CGRect) -> CGPoint { CGPoint(x: r.midX - place.panel.minX, y: place.panel.maxY - r.midY) }
    }
}
