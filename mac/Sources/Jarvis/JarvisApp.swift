import AppKit
import SwiftUI

@main enum Start {
    static func main() {
        if CommandLine.arguments.contains(Permission.screenQuestion) { exit(CGPreflightScreenCaptureAccess() ? 0 : 1) }
        JarvisApp.main()
    }
}

struct JarvisApp: App {
    @NSApplicationDelegateAdaptor private var app: AppDelegate

    var body: some Scene {
        Window("Jarvis", id: "main") {
            MainWindow()
                .environment(app.store)
                .environment(\.core, app.core)
                .modifier(WindowOpener(app: app))
                .preferredColorScheme(.dark).tint(Ion.ion)
        }
        .windowStyle(.hiddenTitleBar)
        .defaultSize(width: 1100, height: 760)
        .commands { JarvisCommands(store: app.store) }

        Settings {
            SettingsWindow().environment(app.store).preferredColorScheme(.dark).tint(Ion.ion)
        }

        MenuBarExtra {
            MenuBarMenu(app: app).environment(app.store)
        } label: {
            MenuBarIcon(store: app.store)
        }
    }
}

extension EnvironmentValues {
    @Entry var core: Core?
}

final class AppDelegate: NSObject, NSApplicationDelegate {
    let store = Store()
    let core: Core
    let notifier = Notifier()
    var openWindow: () -> Void = {}
    private var floating: FloatingGlobe?

    override init() {
        Ion.registerFonts()
        core = Core(store: store)
        super.init()
    }

    func applicationWillFinishLaunching(_ notification: Notification) {
        if Update.installWaiting() { exit(0) }  // nothing is running yet, so there is nothing to stop
    }

    func applicationDidFinishLaunching(_ notification: Notification) {
        store.effect = { [weak self] in self?.perform($0) }
        notifier.open = { [weak self] in self?.summon() }
        notifier.seen = { [weak self] in
            NSApp.isActive && NSApp.keyWindow?.identifier?.rawValue.contains("main") == true && self?.store.screen == .chat
        }
        notifier.start()
        Hotkeys.shared.register(summon: { [weak self] in self?.summon() },
                                stop: { [weak self] in self?.stopEverything() })
        floating = FloatingGlobe(store: store) { [weak self] in self?.summon() }
        // macOS refuses to quit while a sheet is open, without even asking the app. An open question must not keep Jarvis alive.
        NotificationCenter.default.addObserver(self, selector: #selector(sheetOpened), name: NSWindow.willBeginSheetNotification, object: nil)
        core.start()
    }

    @objc private func sheetOpened(_ note: Notification) {
        guard let parent = note.object as? NSWindow else { return }
        DispatchQueue.main.async { parent.sheets.forEach { $0.preventsApplicationTerminationWhenModal = false } }  // attached only after this notice
    }

    /// Closing the window leaves Jarvis in the menu bar, so the wake word and the shortcuts keep working.
    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool { false }
    func applicationDidBecomeActive(_ notification: Notification) { notifier.clear() }

    func applicationShouldTerminate(_ sender: NSApplication) -> NSApplication.TerminateReply {
        sender.windows.forEach { $0.orderOut(nil) }
        core.stopNow()
        return .terminateNow
    }

    func summon() {
        openWindow()
        NSApp.activate(ignoringOtherApps: true)
        store.screen = .chat
        store.focusTick += 1
    }

    func stopEverything() {
        store.send("run.cancel")
    }

    private func perform(_ effect: Store.Effect) {
        switch effect {
        case .summon: summon()
        case .notify(let id, let title, let body): notifier.show(id: id, title: title, body: body)
        case .install(let path):
            do {
                try Update.install(URL(filePath: path))
                try Update.reopen()
                NSApp.terminate(nil)
            } catch { store.update = ["state": "failed", "error": .string(error.localizedDescription)] }
        }
    }
}

/// SwiftUI only hands out `openWindow` inside a view; the hotkey and the notifications need it too.
private struct WindowOpener: ViewModifier {
    let app: AppDelegate
    @Environment(\.openWindow) private var openWindow
    func body(content: Content) -> some View {
        content.onAppear { app.openWindow = { openWindow(id: "main") } }
    }
}

struct JarvisCommands: Commands {
    @Bindable var store: Store

    var body: some Commands {
        CommandGroup(replacing: .newItem) {
            Button("New Conversation") { store.screen = .chat; store.send("conversation.new") }
                .keyboardShortcut("n").disabled(!store.online || store.busy || store.messages.isEmpty)
        }
        CommandGroup(before: .sidebar) {
            ForEach(Array(Store.Screen.allCases.enumerated()), id: \.element) { i, screen in
                Button(screen.title) { store.screen = screen }
                    .keyboardShortcut(KeyEquivalent(Character("\(i + 1)")))
            }
            Divider()
        }
        CommandMenu("Assistant") {
            Button("Write a Message") { store.screen = .chat; store.focusTick += 1 }.keyboardShortcut("l")
            Button("Stop") { store.send("run.cancel") }.keyboardShortcut(".").disabled(!store.busy)
            Divider()
            WakeWordToggle(store: store)
            FloatingToggle(store: store)
        }
    }
}

struct WakeWordToggle: View {
    let store: Store
    var body: some View {
        Toggle("Listen for “Hey \(store.name)”", isOn: Binding(
            get: { store.settings.voice.wake_word.bool },
            set: { store.patch(["voice": ["wake_word": .bool($0)]]) }))
            .disabled(!store.online)
    }
}

struct FloatingToggle: View {
    let store: Store
    var body: some View {
        Toggle("Floating Globe", isOn: Binding(
            get: { store.settings.background.floating_globe.bool },
            set: { store.patch(["background": ["floating_globe": .bool($0)]]) }))
            .disabled(!store.online)
    }
}

struct MenuBarIcon: View {
    let store: Store
    var body: some View {
        Image(systemName: symbol).accessibilityLabel("Jarvis, \(store.statusText)")
    }
    private var symbol: String {
        if case .failed = store.link { return "exclamationmark.triangle" }
        if !store.approvals.isEmpty { return "questionmark.circle.fill" }
        if store.voice.active { return "waveform" }
        if store.speaking != nil { return "speaker.wave.2.fill" }
        return store.busy ? "circle.dotted.circle" : "circle.circle"
    }
}

struct MenuBarMenu: View {
    let app: AppDelegate
    @Environment(Store.self) private var store
    var body: some View {
        Text(store.statusText)
        Divider()
        Button("Open Jarvis") { app.summon() }
        Button("Stop Everything") { app.stopEverything() }.disabled(!store.busy)
        WakeWordToggle(store: store)
        FloatingToggle(store: store)
        Divider()
        SettingsLink { Text("Settings…") }
        Button("Quit Jarvis") { NSApp.terminate(nil) }
    }
}

extension Store {
    var statusText: String {
        switch link {
        case .starting: return "Starting…"
        case .settingUp: return "Setting up…"
        case .reconnecting: return "Reconnecting…"
        case .failed: return "Not running"
        case .online: break
        }
        if !approvals.isEmpty { return "Waiting for your answer" }
        if voice.active { return "Listening to you" }
        if speaking != nil { return "Speaking" }
        if busy { return agent == "acting" ? "Working" : "Thinking" }
        return settings.voice.wake_word.bool ? "Ready, listening for “Hey \(name)”" : "Ready"
    }
}

struct MainWindow: View {
    @Environment(Store.self) private var store

    var body: some View {
        ZStack(alignment: .leading) {
            Group {
                switch store.screen {
                case .chat: ChatView()
                case .desk: DeskView()
                case .weather: WeatherView()
                case .runs: RunsView()
                case .audit: AuditView()
                case .repair: RepairView()
                }
            }
            .padding(.leading, store.screen == .chat ? 0 : 76)  // the globe stays in the middle; pages make room for the rail
            .frame(maxWidth: .infinity, maxHeight: .infinity)
            .safeAreaInset(edge: .top, spacing: 0) { LinkBanner() }
            Rail().padding(.leading, 16)
        }
        .background { Backdrop(calm: store.screen != .chat).animation(.easeOut(duration: 0.4), value: store.screen) }
        .frame(minWidth: 780, minHeight: 520)
        .sheet(isPresented: .constant(store.online && store.settings.onboarding_complete == false)) { WelcomeSheet().preferredColorScheme(.dark).tint(Ion.ion) }
    }
}

/// The way to the other screens: one piece of glass that floats at the left edge.
private struct Rail: View {
    @Environment(Store.self) private var store

    var body: some View {
        VStack(spacing: 2) {
            ForEach(Array(Store.Screen.allCases.enumerated()), id: \.element) { i, screen in
                Button { store.screen = screen } label: { RailIcon(symbol: screen.symbol, on: store.screen == screen, badge: badge(screen)) }
                    .buttonStyle(.plain).help("\(screen.title) (⌘\(i + 1))").accessibilityLabel(screen.title)
                    .accessibilityValue(badge(screen) > 0 ? "\(badge(screen)) waiting" : "").accessibilityAddTraits(store.screen == screen ? .isSelected : [])
            }
            SettingsLink { RailIcon(symbol: "gearshape", on: false, badge: 0) }.buttonStyle(.plain).help("Settings (⌘,)").accessibilityLabel("Settings")
        }
        .padding(6)
        .glassy(.capsule, interactive: true)
    }

    private func badge(_ screen: Store.Screen) -> Int {
        switch screen {
        case .chat: store.screen == .chat ? 0 : store.approvals.count
        case .desk: store.desk.waiting.array.count
        case .repair: store.openFaults
        default: 0
        }
    }
}

private struct RailIcon: View {
    let symbol: String, on: Bool, badge: Int
    @State private var over = false
    var body: some View {
        Image(systemName: symbol).font(.system(size: 16)).foregroundStyle(on ? .white : over ? Ion.text : Ion.dim)
            .frame(width: 38, height: 38)
            .background(on ? Ion.ion.opacity(0.28) : over ? .white.opacity(0.08) : .clear, in: .circle)
            .overlay(alignment: .topTrailing) {
                if badge > 0 { Text("\(badge)").font(.mono(10, medium: true)).foregroundStyle(Ion.void).padding(.horizontal, 4).background(Ion.gold, in: .capsule) }
            }
            .contentShape(.rect).onHover { over = $0 }
    }
}

struct LinkBanner: View {
    @Environment(Store.self) private var store
    @Environment(\.core) private var core
    var body: some View {
        switch store.link {
        case .online: EmptyView()
        case .settingUp(let step): banner { ProgressView().controlSize(.small); Text(step).lineLimit(1) }
        case .starting: banner { ProgressView().controlSize(.small); Text("Starting Jarvis…") }
        case .reconnecting: banner { ProgressView().controlSize(.small); Text("Lost the connection to the core. Reconnecting…") }
        case .failed(let why):
            banner {
                Image(systemName: "exclamationmark.triangle.fill").foregroundStyle(Ion.amber)
                Text(why).textSelection(.enabled)
                Spacer()
                if let log = Home.data?.appending(path: "jarvis.log"), FileManager.default.fileExists(atPath: log.path) {
                    Button("Show Log") { NSWorkspace.shared.activateFileViewerSelecting([log]) }
                }
                Button("Restart") { core?.restart() }.buttonStyle(.ion(.primary))
            }
        }
    }

    private func banner(@ViewBuilder _ content: () -> some View) -> some View {
        HStack(spacing: 8) { content() }
            .font(.callout)
            .frame(maxWidth: .infinity, alignment: .leading)
            .padding(.horizontal, 16).padding(.vertical, 8)
            .background(Ion.panel)
            .overlay(alignment: .bottom) { Rectangle().fill(Ion.line).frame(height: 1) }
    }
}

/// First start: a name and a privacy choice. Everything else has a sensible default and lives in Settings.
struct WelcomeSheet: View {
    @Environment(Store.self) private var store
    @State private var name = ""
    @State private var privacy = "local"

    var body: some View {
        VStack(spacing: 18) {
            Globe().frame(width: 200, height: 200)
            Text("Welcome to Jarvis").font(.display(26))
            Text("Ask for something in your own words. Jarvis asks you before it does anything you could regret.")
                .multilineTextAlignment(.center).foregroundStyle(.secondary)
            Form {
                TextField("Name", text: $name, prompt: Text("Jarvis"))
                Picker("Privacy", selection: $privacy) {
                    ForEach(privacyModes, id: \.id) { Text($0.name).tag($0.id) }
                }
                Text(privacyModes.first { $0.id == privacy }?.help ?? "").font(.callout).foregroundStyle(.secondary)
            }
            .formStyle(.grouped).scrollDisabled(true).scrollContentBackground(.hidden)
            Button("Get Started") {
                let clean = String(name.trimmingCharacters(in: .whitespaces).prefix(40))
                store.patch(["assistant_name": .string(clean.isEmpty ? "Jarvis" : clean), "privacy_mode": .string(privacy),
                             "onboarding_complete": true])
            }
            .buttonStyle(.ion(.primary)).keyboardShortcut(.defaultAction)
        }
        .padding(28).frame(width: 460).background { Backdrop() }.foregroundStyle(Ion.text)
        .onAppear { name = store.name; privacy = store.settings.privacy_mode.string ?? "local" }
        .interactiveDismissDisabled()
    }
}

let privacyModes: [(id: String, name: String, help: String)] = [
    ("local", "Local only", "Everything stays on this Mac, or on a model server on your own network if you add one. Cloud providers are blocked."),
    ("hybrid", "Hybrid", "Uses local and cloud providers in the order you choose."),
    ("cloud", "Cloud", "Cloud providers only. Best for hard tasks."),
]
