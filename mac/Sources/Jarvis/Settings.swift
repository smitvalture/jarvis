import ServiceManagement
import SwiftUI

// The core owns every setting. Controls show its value and send a patch; its answer updates them.

extension Store {
    func setting(_ group: String?, _ key: String) -> JSON { group.map { settings[$0][key] } ?? settings[key] }
    @discardableResult func set(_ group: String?, _ key: String, _ value: JSON) -> Bool { patch(group.map { [$0: [key: value]] } ?? [key: value]) }

    func bool(_ group: String?, _ key: String, default fallback: Bool = false) -> Binding<Bool> {
        Binding { let v = self.setting(group, key); return v.isNull ? fallback : v.bool } set: { self.set(group, key, .bool($0)) }
    }
    func string(_ group: String?, _ key: String, default fallback: String = "") -> Binding<String> {
        Binding { self.setting(group, key).string ?? fallback } set: { self.set(group, key, .string($0)) }
    }
}

/// Keeps what is being typed or dragged here and commits it once it rests: the core accepts 60 messages a minute.
struct Settled<Value: Equatable, Content: View>: View {
    let value: Value
    let commit: (Value) -> Void
    @ViewBuilder let content: (Binding<Value>) -> Content
    @State private var local: Value
    @State private var pending: Task<Void, Never>?

    init(_ value: Value, commit: @escaping (Value) -> Void, @ViewBuilder content: @escaping (Binding<Value>) -> Content) {
        self.value = value; self.commit = commit; self.content = content
        _local = State(initialValue: value)
    }

    var body: some View {
        content($local)
            .onChange(of: local) {
                pending?.cancel()
                guard local != value else { return }
                pending = Task { try? await Task.sleep(for: .milliseconds(500)); if !Task.isCancelled { finish() } }
            }
            .onChange(of: value) { if pending == nil { local = value } }
            .onDisappear { if pending != nil { finish() } }
    }

    private func finish() {
        pending?.cancel(); pending = nil
        if local != value { commit(local) }
    }
}

struct Help: View {
    let text: String
    init(_ text: String) { self.text = text }
    var body: some View { Text(text).font(.callout).foregroundStyle(Ion.dim).fixedSize(horizontal: false, vertical: true) }
}

/// A button that asks first. Only for things that cannot be taken back.
struct ConfirmButton: View {
    let title: String, question: String, detail: String, action: () -> Void
    @State private var asking = false
    init(_ title: String, question: String, detail: String = "", action: @escaping () -> Void) {
        self.title = title; self.question = question; self.detail = detail; self.action = action
    }
    var body: some View {
        Button(title, role: .destructive) { asking = true }
            .confirmationDialog(question, isPresented: $asking) { Button(title, role: .destructive, action: action) } message: { Text(detail) }
    }
}

/// A key goes to the Keychain through the core and is never shown again.
struct SecretField: View {
    @Environment(Store.self) private var store
    let label: String, provider: String, saved: Bool, prompt: String
    @State private var value = ""

    var body: some View {
        LabeledContent(label) {
            HStack {
                SecureField(label, text: $value, prompt: Text(saved ? "Saved. Paste a new one to replace it" : prompt)).labelsHidden().onSubmit(save)
                Button("Save", action: save).disabled(value.trimmingCharacters(in: .whitespaces).isEmpty)
                if saved {
                    ConfirmButton("Remove", question: "Remove the saved key for \(label)?") { store.send("secret.set", ["provider": .string(provider), "value": ""]) }
                }
            }
        }
    }

    private func save() {
        let clean = value.trimmingCharacters(in: .whitespacesAndNewlines)
        if !clean.isEmpty, store.send("secret.set", ["provider": .string(provider), "value": .string(clean)]) { value = "" }
    }
}

struct SettingsWindow: View {
    @Environment(Store.self) private var store
    @State private var seen = 0

    var body: some View {
        Group {
            if store.settings.isNull {
                ContentUnavailableView("Jarvis is not running", systemImage: "powerplug", description: Text("Settings appear when the core is connected."))
            } else {
                TabView {
                    page { GeneralSettings() }.tabItem { Label("General", systemImage: "gearshape") }
                    page { ModelSettings() }.tabItem { Label("Models", systemImage: "cpu") }
                    page { KeySettings() }.tabItem { Label("Keys", systemImage: "key") }
                    page { VoiceSettings() }.tabItem { Label("Voice", systemImage: "waveform") }
                    page { ConnectionSettings() }.tabItem { Label("Connections", systemImage: "link") }
                    page { PermissionSettings() }.tabItem { Label("Permissions", systemImage: "hand.raised") }
                    ToolSettings().tabItem { Label("Tools", systemImage: "hammer") }
                }
            }
        }
        .frame(width: 640, height: 620)
        .toolbarBackground(Ion.void, for: .windowToolbar).toolbarBackground(.visible, for: .windowToolbar)
        .safeAreaInset(edge: .bottom, spacing: 0) {
            // The core answers a refused setting with an error message; show it here, where the change was made.
            if let error = store.messages.last(where: { $0.kind == .error && $0.id > seen }) {
                HStack {
                    Label(error.text, systemImage: "exclamationmark.triangle.fill").foregroundStyle(.red)
                    Spacer()
                    Button("OK") { seen = error.id }
                }
                .padding(12).background(.bar)
            }
        }
        .onAppear { seen = store.messages.last?.id ?? 0 }
        .disabled(!store.online)
    }

    private func page(@ViewBuilder _ content: () -> some View) -> some View { Form { content() }.formStyle(.grouped).scrollContentBackground(.hidden).background { Backdrop(calm: true) } }
}

// MARK: General

private struct GeneralSettings: View {
    @Environment(Store.self) private var store
    @State private var askTrusted = false
    @State private var atLogin = SMAppService.mainApp.status == .enabled
    @State private var loginError = ""

    var body: some View {
        Section {
            Settled(store.name, commit: { name in
                let clean = name.trimmingCharacters(in: .whitespaces)
                if (1...40).contains(clean.count) { store.set(nil, "assistant_name", .string(clean)) }
            }) { TextField("Name", text: $0) }
            Help("This is also what you call it: “Hey \(store.name)”. With several computers, give each a name of its own (not “Jarvis” and “Jarvis Mac”), and only the one you call answers. Easy names such as Friday are heard best; if it misses yours, teach it under Voice.")
            Toggle("Open at login", isOn: Binding(get: { atLogin }, set: setLogin))
            if !loginError.isEmpty { Text(loginError).foregroundStyle(.red) }
            Help("Closing the window keeps Jarvis in the menu bar. Quit it there or with ⌘Q.")
        }
        Section("Look") {
            Picker("Globe", selection: Binding(get: { store.gold ? "gold" : "ion" }, set: { store.set(nil, "theme", .string($0)) })) {
                Text("Blue with gold accents").tag("ion"); Text("Gold with blue accents").tag("gold")
            }
        }
        Section("Privacy") {
            Picker("Where requests go", selection: store.string(nil, "privacy_mode", default: "local")) {
                ForEach(privacyModes, id: \.id) { Text($0.name).tag($0.id) }
            }
            Help(privacyModes.first { $0.id == store.settings.privacy_mode.string }?.help ?? "")
        }
        Section("Independence") {
            Picker("Clicking, typing and browsing", selection: Binding(
                get: { store.settings.autonomy.string ?? "guarded" },
                set: { if $0 == "trusted" { askTrusted = true } else { store.set(nil, "autonomy", "guarded") } })) {
                Text("Ask me first").tag("guarded")
                Text("Do it without asking").tag("trusted")
            }
            .confirmationDialog("Let Jarvis click, type and browse without asking?", isPresented: $askTrusted) {
                Button("Let It Work Without Asking", role: .destructive) { store.set(nil, "autonomy", "trusted") }
            } message: {
                Text("A web page or email could contain text that tries to mislead it. It still asks before it sends email, calls, runs commands, writes or deletes files, or turns this Mac off, and each time before it types in a terminal, clicks in Finder, opens a program file, puts files into a project or replaces a skill.")
            }
            Help(store.settings.autonomy.string == "trusted"
                 ? "On. Watch what it does, and press ⌃⌥⌫ to stop everything."
                 : "Jarvis asks before each click, keystroke or page action once it has read a screen, page, file or email.")
        }
        Section("Shortcuts from any app") {
            LabeledContent("Open Jarvis", value: "⌃⌥J")
            LabeledContent("Stop everything", value: "⌃⌥⌫")
            if !Hotkeys.shared.taken.isEmpty {
                Label("Another app already uses \(Hotkeys.shared.taken.joined(separator: " and ")).", systemImage: "exclamationmark.triangle").foregroundStyle(.orange)
            }
        }
        UpdateSection()
    }

    private func setLogin(_ on: Bool) {
        do {
            if on { try SMAppService.mainApp.register() } else { try SMAppService.mainApp.unregister() }
            loginError = ""
        } catch { loginError = error.localizedDescription }
        atLogin = SMAppService.mainApp.status == .enabled
    }
}

// MARK: Models

private let providerStates = ["ok": "Ready", "no_key": "Needs a key", "unreachable": "Not reachable", "error": "Error", "no_model": "Choose a model",
                              "blocked": "Blocked by the privacy setting", "testing": "Testing…", "unknown": "Checking…"]

/// Who answers: the model on this Mac, the owner's own Claude plan, or something they set up in detail (`other`).
enum Ai: String {
    case local, claude, other

    init(_ settings: JSON) {
        self = (settings.privacy_mode.string ?? "local") == "local" ? .local
            : settings.routing.mode.string == "auto" && settings.routing.order.strings.first == "claude" ? .claude : .other
    }

    func patch(order: [String]) -> JSON {
        let others = order.filter { $0 != "claude" }
        return ["privacy_mode": .string(self == .claude ? "hybrid" : "local"),
                "routing": ["mode": "auto", "pins": [:], "order": .array(((self == .claude ? ["claude"] : []) + others).map { .string($0) })]]
    }

    var help: String {
        switch self {
        case .local: "Free and private: nothing you ask leaves this Mac. Uses about 4 GB of memory while it works."
        case .claude: "Smarter, and lighter for this Mac. Needs Claude Code, signed in with your own plan. Requests go to Anthropic and count towards your limits. If Claude can't answer, the AI on this Mac does."
        case .other: "Set up in detail below and under Privacy."
        }
    }
}

private struct AiChoice: View {
    @Environment(Store.self) private var store

    var body: some View {
        let ai = Ai(store.settings)
        Section("Who answers") {
            Picker("Answers come from", selection: Binding(get: { ai }, set: { if $0 != .other { store.patch($0.patch(order: store.settings.routing.order.strings)) } })) {
                Text("AI on this Mac").tag(Ai.local); Text("My Claude subscription").tag(Ai.claude)
                if ai == .other { Text("My own mix").tag(Ai.other) }
            }
            Help(ai.help)
            if ai == .claude, let claude = store.providers.first(where: { $0.id == "claude" }), claude.state != "blocked" {
                if claude.state == "ok" { Label("Claude is ready", systemImage: "checkmark.circle.fill").foregroundStyle(.green) }
                else { Label("\(claude.detail.str) Until then the AI on this Mac answers.", systemImage: "exclamationmark.triangle").foregroundStyle(.orange) }
            }
        }
    }
}

private struct ModelSettings: View {
    @Environment(Store.self) private var store
    private let uses = [("agent", "Working with tools"), ("quick", "Short commands"), ("code", "Code"), ("reasoning", "Analysis and planning"),
                        ("vision", "Images and screens"), ("long", "Long documents")]

    var body: some View {
        AiChoice()
        let routing = store.settings.routing
        let testing = store.providers.contains { $0.state.string == "testing" }
        Section {
            Picker("Choose the model", selection: store.string("routing", "mode", default: "auto")) {
                Text("Automatically, in the order below").tag("auto")
                Text("The best one for each request").tag("best")
                Text("Always one provider").tag("manual")
            }
            Picker("Lean towards", selection: store.string("routing", "focus", default: "balanced")) {
                Text("Balanced").tag("balanced"); Text("Fastest").tag("fastest"); Text("Smartest").tag("smartest"); Text("Latest").tag("latest")
            }
            if routing.mode.string == "manual" {
                Picker("Provider", selection: Binding(get: { routing.manual_provider.str }, set: { store.set("routing", "manual_provider", $0.isEmpty ? nil : .string($0)) })) {
                    Text("Choose…").tag("")
                    ForEach(store.providers, id: \.id.str) { Text($0.label.str).tag($0.id.str) }
                }
            }
            Settled(max(store.settings.max_steps.int, 1), commit: { store.set(nil, "max_steps", .number(Double($0))) }) { steps in
                Stepper("At most \(steps.wrappedValue) steps for one request", value: steps, in: 1...40)
            }
        }
        Section("In use now") {
            ForEach(uses, id: \.0) { id, label in
                LabeledContent(label) { Text(chosen(id)).textSelection(.enabled) }
            }
            HStack {
                Button(testing ? "Testing…" : "Look for New Models and Test") { store.send("providers.refresh", ["retest": true]) }.disabled(testing)
                if !routing.pins.object.isEmpty { Button("Back to Automatic") { store.set("routing", "pins", [:]) } }
            }
        }
        if routing.mode.string != "manual" {
            Section("Order") {
                let order = routing.order.strings
                ForEach(Array(order.enumerated()), id: \.element) { i, id in
                    HStack {
                        Text("\(i + 1).").monospacedDigit().foregroundStyle(.secondary)
                        Text(label(id))
                        Spacer()
                        Button("Move \(label(id)) up", systemImage: "chevron.up") { move(order, i, -1) }.disabled(i == 0)
                        Button("Move \(label(id)) down", systemImage: "chevron.down") { move(order, i, 1) }.disabled(i == order.count - 1)
                    }
                    .labelStyle(.iconOnly).buttonStyle(.borderless)
                }
            }
        }
        ForEach(store.providers, id: \.id.str) { ProviderSection(provider: $0) }
    }

    private func label(_ id: String) -> String { store.providers.first { $0.id.string == id }?.label.string ?? id }

    private func move(_ order: [String], _ i: Int, _ by: Int) {
        var next = order
        next.swapAt(i, i + by)
        store.set("routing", "order", .array(next.map { .string($0) }))
    }

    /// The same choice the core makes, for display.
    private func chosen(_ use: String) -> String {
        let routing = store.settings.routing, mode = store.settings.privacy_mode.string
        let ready = store.providers.filter { $0.state.string == "ok" && !(mode == "local" && !$0.local.bool) && !(mode == "cloud" && $0.local.bool) }
        let pin = routing.pins[use].isNull ? routing.pins["*"] : routing.pins[use]
        if !pin.isNull, let p = ready.first(where: { $0.id == pin.provider }) { return "\(pin.model.str), \(p.label.str), asked for by name" }
        let order = routing.order.strings
        var list = routing.mode.string == "manual" ? ready.filter { $0.id == routing.manual_provider }
            : ready.sorted { (order.firstIndex(of: $0.id.str) ?? 99) < (order.firstIndex(of: $1.id.str) ?? 99) }
        if routing.mode.string == "best" { list.sort { ($0.pick_scores[use].double ?? -1e9) > ($1.pick_scores[use].double ?? -1e9) } }
        guard let first = list.first else { return "No model ready" }
        let model = first.picks[use].string ?? (use == "quick" ? first.fast_model.string ?? first.model.string : first.model.string)
        return model.map { "\($0), \(first.label.str)" } ?? "No model ready"
    }
}

private struct ProviderSection: View {
    @Environment(Store.self) private var store
    let provider: JSON

    var body: some View {
        let p = provider, id = p.id.str, state = p.state.str
        let chosen = store.settings.models[id].string
        Section {
            if state != "ok", !p.detail.str.isEmpty { Help(p.detail.str) }
            if p.needs_key.bool { SecretField(label: "Key", provider: id, saved: p.has_key.bool, prompt: p.key_help.str) }
            if !p.models.array.isEmpty {
                Picker("Model", selection: Binding(get: { chosen ?? (p.local.bool ? p.model.str : "") },
                                                   set: { store.set("models", id, $0.isEmpty ? nil : .string($0)) })) {
                    if !p.local.bool { Text("Automatic").tag("") } else if (chosen ?? p.model.string) == nil { Text("Choose…").tag("") }
                    ForEach(names(chosen), id: \.self) { Text($0).tag($0) }
                }
            }
            if !p.bench.array.isEmpty {
                DisclosureGroup("Test results") {
                    ForEach(p.bench.array, id: \.model.str) { b in
                        LabeledContent(b.model.str) {
                            Text(b.tool_ok.bool ? "Works, \(num(.number((b.latency_ms.double ?? 0) / 1000), 1)) s" : b.ok.bool ? "Cannot use tools" : b.error.string ?? "Failed")
                        }
                    }
                }
            }
        } header: {
            HStack {
                Text(p.label.str)
                Text(p.local.bool ? "on this Mac or your network" : "cloud").font(.caption).foregroundStyle(.secondary)
                Spacer()
                Label(providerStates[state] ?? state, systemImage: state == "ok" ? "checkmark.circle.fill" : state == "testing" ? "hourglass" : "circle.dashed")
                    .font(.callout).foregroundStyle(state == "ok" ? .green : .secondary)
            }
        }
    }

    private func names(_ chosen: String?) -> [String] {
        let all = provider.models.strings
        let current = [chosen, provider.model.string].compactMap { $0 }.filter { !all.contains($0) }
        return Array(NSOrderedSet(array: current + all)) as? [String] ?? all
    }
}

// MARK: Keys

nonisolated enum Rules {
    static func provider(forKey key: String) -> String? {
        let k = key.trimmingCharacters(in: .whitespacesAndNewlines)
        let prefixes = [("sk-ant-", "anthropic"), ("sk-or-", "openrouter"), ("nvapi-", "nvidia"), ("gsk_", "groq")]
        if let found = prefixes.first(where: { k.hasPrefix($0.0) }) { return found.1 }
        if k.wholeMatch(of: /AIza[0-9A-Za-z_\-]{20,}/) != nil { return "gemini" }
        return k.wholeMatch(of: /sk-[A-Za-z0-9_\-]{16,}/) != nil ? "openai" : nil
    }

    static func validName(_ name: String) -> Bool { name.wholeMatch(of: /[a-z][a-z0-9_]{0,31}/) != nil }

    /// An address that can only be this Mac or the user's own network. The core checks it again.
    static func ownNetwork(_ host: String) -> Bool {
        let h = host.lowercased()
        if let ip = h.wholeMatch(of: /(\d{1,3})\.(\d{1,3})\.\d{1,3}\.\d{1,3}/), let a = Int(ip.1), let b = Int(ip.2) {
            return a == 10 || a == 127 || (a == 192 && b == 168) || (a == 172 && (16...31).contains(b)) || (a == 169 && b == 254) || (a == 100 && (64...127).contains(b))
        }
        return h.wholeMatch(of: /[a-z0-9]([a-z0-9\-]*[a-z0-9])?/) != nil
            || h.wholeMatch(of: /.+\.(local|lan|home|internal|localdomain|home\.arpa|ts\.net)/) != nil
    }

    /// "NAME=value" lines; nil when one is malformed.
    static func pairs(_ text: String) -> [String: JSON]? {
        var out: [String: JSON] = [:]
        for raw in text.split(whereSeparator: \.isNewline) {
            let line = raw.trimmingCharacters(in: .whitespaces)
            if line.isEmpty { continue }
            guard let at = line.firstIndex(where: { "=:".contains($0) }) else { return nil }
            let name = line[..<at].trimmingCharacters(in: .whitespaces)
            guard name.wholeMatch(of: /[A-Za-z_][A-Za-z0-9_\-]{0,63}/) != nil else { return nil }
            out[name] = .string(line[line.index(after: at)...].trimmingCharacters(in: .whitespaces))
        }
        return out
    }

    /// Words of a command line; double quotes keep spaces together.
    static func words(_ line: String) -> [String] {
        line.matches(of: /"([^"]*)"|(\S+)/).map { String($0.1 ?? $0.2 ?? "") }
    }
}

private struct KeySettings: View {
    @Environment(Store.self) private var store
    @State private var quick = ""
    @State private var quickNote = ""
    @State private var lan = (kind: "LM Studio", host: "", port: "1234", key: "")
    @State private var custom = (id: "", label: "", url: "", key: "")
    @State private var vault = (name: "", value: "")
    @State private var problem = (lan: "", custom: "", vault: "")
    private let servers = [("LM Studio", 1234), ("Ollama", 11434), ("llama.cpp", 8080), ("vLLM", 8000), ("Jan", 1337), ("LocalAI", 8080),
                           ("text-generation-webui", 5000), ("KoboldCpp", 5001), ("Another server", 8000)]
    private let speech = [("deepgram", "Deepgram"), ("elevenlabs", "ElevenLabs")]

    var body: some View {
        let saved = store.integrations.vault.strings
        Section {
            LabeledContent("Any model key") {
                HStack {
                    SecureField("Any model key", text: $quick, prompt: Text("Paste it here")).labelsHidden().onSubmit(saveQuick)
                    Button(Rules.provider(forKey: quick).map { "Save for \(label($0))" } ?? "Save", action: saveQuick).disabled(quick.isEmpty)
                }
            }
            if !quickNote.isEmpty { Help(quickNote) }
            Help("Jarvis recognises the provider from the key. Keys are kept in the Keychain, never shown again and never sent to a model.")
        }
        Section("Model providers") {
            ForEach(store.providers.filter { $0.needs_key.bool }, id: \.id.str) {
                SecretField(label: $0.label.str, provider: $0.id.str, saved: $0.has_key.bool, prompt: $0.key_help.str)
            }
        }
        Section("Speech services") {
            ForEach(speech, id: \.0) { SecretField(label: $0.1, provider: $0.0, saved: saved.contains($0.0), prompt: "Paste a key") }
        }
        Section("A model on another computer") {
            Picker("Server", selection: Binding(get: { lan.kind }, set: { kind in lan.kind = kind; lan.port = String(servers.first { $0.0 == kind }?.1 ?? 8000) })) {
                ForEach(servers, id: \.0) { Text($0.0).tag($0.0) }
            }
            TextField("Address", text: $lan.host, prompt: Text("192.168.1.50 or gaming-pc"))
            TextField("Port", text: $lan.port)
            SecureField("Key, if it needs one", text: $lan.key)
            add("Add This Computer", problem.lan, addLAN)
            Help("It counts as local, so it also works with “Local only”. Turn on access from the network there: “Serve on Local Network” in LM Studio, OLLAMA_HOST=0.0.0.0 for Ollama.")
        }
        Section("Other model services") {
            ForEach(store.settings.custom_providers.entries, id: \.key) { id, cfg in
                LabeledContent {
                    ConfirmButton("Remove", question: "Remove \(cfg.label.str) and its saved key?") {
                        store.set("custom_providers", id, nil)
                        store.send("secret.set", ["provider": .string(id), "value": ""])
                    }
                } label: { Text(cfg.label.str); Text(cfg.base_url.str).font(.caption).foregroundStyle(.secondary) }
            }
            TextField("Short name", text: $custom.id, prompt: Text("together"))
            TextField("Display name", text: $custom.label, prompt: Text("Together AI"))
            TextField("Address", text: $custom.url, prompt: Text("https://api.together.xyz/v1"))
            SecureField("Key, if it needs one", text: $custom.key)
            add("Add Service", problem.custom, addCustom)
        }
        Section("Other keys") {
            ForEach(saved.filter { n in !speech.contains { $0.0 == n } }, id: \.self) { name in
                LabeledContent {
                    ConfirmButton("Remove", question: "Remove the key “\(name)”?", detail: "Connections that use it stop working.") {
                        store.send("secret.set", ["provider": .string(name), "value": ""])
                    }
                } label: { Text(name); Text("${secret:\(name)}").font(.caption.monospaced()).foregroundStyle(.secondary).textSelection(.enabled) }
            }
            TextField("Name", text: $vault.name, prompt: Text("github_token"))
            SecureField("Key", text: $vault.value)
            add("Save Key", problem.vault, addVault)
            Help("For connected tool servers. Write ${secret:name} where the server needs the key.")
        }
    }

    @ViewBuilder private func add(_ title: String, _ problem: String, _ action: @escaping () -> Void) -> some View {
        if !problem.isEmpty { Text(problem).foregroundStyle(.red) }
        Button(title, action: action)
    }

    private func label(_ id: String) -> String { store.providers.first { $0.id.string == id }?.label.string ?? id }
    private func taken(_ id: String) -> Bool { store.providers.contains { $0.id.string == id } || !store.settings.custom_providers[id].isNull }

    private func saveQuick() {
        let key = quick.trimmingCharacters(in: .whitespacesAndNewlines)
        guard let id = Rules.provider(forKey: key) else { quickNote = "This key is not from a provider Jarvis knows. Add it under “Other model services” or “Other keys”."; return }
        if store.send("secret.set", ["provider": .string(id), "value": .string(key)]) { quick = ""; quickNote = "Saved for \(label(id))." }
    }

    private func addLAN() {
        let host = lan.host.trimmingCharacters(in: .whitespaces).replacing(/^https?:\/\//.ignoresCase(), with: "").replacing(/[\/:].*$/, with: "")
        guard !host.isEmpty else { problem.lan = "Enter the address of the other computer."; return }
        guard Rules.ownNetwork(host) else { problem.lan = "That address is not on your own network. Add it under “Other model services”."; return }
        guard let port = Int(lan.port), (1...65535).contains(port) else { problem.lan = "The port is a number from 1 to 65535."; return }
        let base = String("lan_\(host.lowercased().replacing(/[^a-z0-9]+/, with: "_"))".prefix(28))
        var id = base, n = 2
        while taken(id) { id = "\(base)_\(n)"; n += 1 }
        problem.lan = ""
        if create(id, label: String("\(lan.kind) on \(host)".prefix(40)), url: "http://\(host):\(port)/v1", key: lan.key, local: true) { lan.host = ""; lan.key = "" }
    }

    private func addCustom() {
        let id = custom.id.trimmingCharacters(in: .whitespaces).lowercased(), url = custom.url.trimmingCharacters(in: .whitespaces)
        guard Rules.validName(id) else { problem.custom = "The short name uses small letters, digits and _, and starts with a letter."; return }
        guard !taken(id) else { problem.custom = "That short name is already in use."; return }
        guard url.wholeMatch(of: /https?:\/\/\S+/.ignoresCase()) != nil else { problem.custom = "The address starts with http:// or https:// and usually ends in /v1."; return }
        problem.custom = ""
        let label = custom.label.trimmingCharacters(in: .whitespaces)
        if create(id, label: label.isEmpty ? id : label, url: url, key: custom.key, local: false) { custom = ("", "", "", "") }
    }

    private func create(_ id: String, label: String, url: String, key: String, local: Bool) -> Bool {
        let key = key.trimmingCharacters(in: .whitespacesAndNewlines)
        var cfg: [String: JSON] = ["label": .string(label), "base_url": .string(url), "needs_key": .bool(!key.isEmpty)]
        if local { cfg["local"] = true }
        guard store.patch(["custom_providers": [id: .object(cfg)]]) else { return false }
        if !key.isEmpty { store.send("secret.set", ["provider": .string(id), "value": .string(key)]) }
        return true
    }

    private func addVault() {
        let name = vault.name.trimmingCharacters(in: .whitespaces).lowercased(), value = vault.value.trimmingCharacters(in: .whitespacesAndNewlines)
        guard Rules.validName(name) else { problem.vault = "The name uses small letters, digits and _, and starts with a letter."; return }
        guard !taken(name), name != "email" else { problem.vault = "That name is reserved. Choose another."; return }
        guard !value.isEmpty else { problem.vault = "Paste the key."; return }
        problem.vault = ""
        if store.send("secret.set", ["provider": .string(name), "value": .string(value)]) { vault = ("", "") }
    }
}

// MARK: Voice

private struct VoiceSettings: View {
    @Environment(Store.self) private var store
    @State private var picked: Set<String> = []

    var body: some View {
        let v = store.settings.voice, wake = store.integrations.wake, dictation = !v.wake_keys.str.isEmpty
        Section {
            Toggle("Listen for “Hey \(store.name)”", isOn: store.bool("voice", "wake_word"))
            Help("Say “Hey \(store.name), open Chrome” in one breath. Speech is recognised on this Mac, and anything without the name is thrown away at once.")
            if v.wake_word.bool { microphone(wake) }
        }
        if v.wake_word.bool {
            Section("Listening") {
                slider("Sensitivity", "wake_sensitivity", 0.1...0.85, 0.05) { "\(Int(($0 * 100).rounded()))%" }
                Toggle("Keep listening for my request", isOn: store.bool("voice", "wake_listen", default: true)).disabled(dictation)
                if v.wake_listen.bool && !dictation {
                    slider("Listen for up to", "listen_window_s", 5...30, 1) { "\(Int($0)) s" }
                    Toggle("Keep the conversation going", isOn: store.bool("voice", "converse", default: true))
                    Help("After every answer Jarvis listens again without its name, until you say “stop”, click the globe, or say nothing for five minutes.")
                    Picker("Start working", selection: Binding(get: { v.listen_pause_s.double ?? 1.2 }, set: { store.set("voice", "listen_pause_s", .number($0)) })) {
                        Text("After about a second of silence").tag(1.2); Text("After 1.5 seconds of silence").tag(1.5); Text("After 2.5 seconds of silence").tag(2.5)
                        Text("After 4 seconds of silence").tag(4.0); Text("When the time is up").tag(0.0)
                    }
                }
                Toggle("Answer the name with a sound and “\(v.wake_reply.string ?? "Yes?")”", isOn: store.bool("voice", "wake_ack", default: true))
            }
            Section("If it misses you") { names(v, wake); calibration(v, wake) }
            Section("Voice training") { TrainingView() }
        }
        Section("Jarvis's voice") {
            Toggle("Read every reply aloud", isOn: store.bool("voice", "speak"))
            let voices = store.integrations.voices.array
            if v.tts_engine.string == "phonon" {
                let own = ["hugh", "edwin", "toby"].contains(v.tts_cloud_voice.str) ? v.tts_cloud_voice.str : "hugh"
                Picker("Voice", selection: Binding(get: { own }, set: { store.set("voice", "tts_cloud_voice", .string($0)); store.send("voice.preview", ["voice": .string($0)]) })) {
                    Text("Hugh").tag("hugh"); Text("Edwin").tag("edwin"); Text("Toby").tag("toby")
                }
                Button("Hear It") { store.send("voice.preview", ["voice": .string(own)]) }
            } else if !voices.isEmpty {
                let current = v.tts_voice.str.isEmpty ? store.integrations.default_voice.str : v.tts_voice.str
                Picker("Voice", selection: Binding(get: { current }, set: { store.set("voice", "tts_voice", .string($0)); store.send("voice.preview", ["voice": .string($0)]) })) {
                    if !voices.contains(where: { $0.name.string == current }) { Text(current.isEmpty ? "Choose…" : current).tag(current) }
                    ForEach(voices, id: \.name.str) { Text($0.gender.str.isEmpty ? $0.name.str : "\($0.name.str), \($0.gender.str)").tag($0.name.str) }
                }
                Button("Hear It") { store.send("voice.preview", ["voice": .string(current)]) }
            }
        }
        Section("Speech engines") {
            engine("Understand me with", "stt_engine", store.integrations.speech.stt.array, clear: ["stt_cloud_model"])
            engine("Speak with", "tts_engine", store.integrations.speech.tts.array, clear: ["tts_cloud_model", "tts_cloud_voice"])
            if !["system", "phonon"].contains(v.tts_engine.str) {
                Settled(v.tts_cloud_voice.str, commit: { store.set("voice", "tts_cloud_voice", .string($0.trimmingCharacters(in: .whitespaces))) }) {
                    TextField("Voice name, optional", text: $0)
                }
            }
            Help("Cloud engines send the sound or text to that service. “Local only” switches them off.")
        }
        Section("Dictation apps") {
            Toggle("Send by itself after dictation", isOn: store.bool("voice", "auto_send"))
            if v.auto_send.bool { slider("Wait before sending", "quiet_ms", 400...5000, 100) { "\(num(.number($0 / 1000), 1)) s" } }
            Settled(v.wake_keys.str, commit: { store.set("voice", "wake_keys", .string($0.trimmingCharacters(in: .whitespaces))) }) {
                TextField("Shortcut to press after the name", text: $0, prompt: Text("ctrl+option+space"))
            }
            Help("With a dictation app such as Wispr Flow, Jarvis presses this shortcut when it hears its name, and the app writes down your request. Leave it empty to use Jarvis's own listening.")
        }
    }

    private func slider(_ label: String, _ key: String, _ range: ClosedRange<Double>, _ step: Double, text: @escaping (Double) -> String) -> some View {
        Settled(store.setting("voice", key).double ?? range.lowerBound, commit: { store.set("voice", key, .number(($0 * 100).rounded() / 100)) }) { value in
            Slider(value: value, in: range, step: step) { Text(label) } minimumValueLabel: { Text("") } maximumValueLabel: { Text(text(value.wrappedValue)).monospacedDigit() }
        }
    }

    @ViewBuilder private func microphone(_ wake: JSON) -> some View {
        switch wake.state.str {
        case "listening":
            LabeledContent("Microphone", value: wake.device.str.isEmpty ? "Default" : wake.device.str)
            LabeledContent("Level") { ProgressView(value: min(max(store.telemetry.wake.level.double ?? 0, 0), 1)).frame(width: 180) }
            if wake.speech.string == "loading" { Label("Loading speech recognition. The first time downloads about 145 MB.", systemImage: "arrow.down.circle") }
            if wake.speech.string == "unavailable" { Label("Speech recognition is not available, so only “Hey Jarvis” works, and no other name.", systemImage: "exclamationmark.triangle") }
        case "error": Label(wake.error.str, systemImage: "exclamationmark.triangle.fill").foregroundStyle(.red)
        default: Label("Starting the microphone…", systemImage: "hourglass").foregroundStyle(.secondary)
        }
        if wake.silent.bool {
            Label("The microphone sends silence. Check the input in System Settings, Sound, and that Jarvis may use it under Permissions.", systemImage: "mic.slash.fill").foregroundStyle(.orange)
        }
    }

    @ViewBuilder private func names(_ v: JSON, _ wake: JSON) -> some View {
        let known = v.wake_aliases.strings
        ForEach(wake.near_misses.strings, id: \.self) { phrase in
            let alias = phrase.lowercased().replacing(/[^a-z' ]/, with: " ").split(separator: " ").prefix(2).joined(separator: " ")
            if alias.count >= 3, !known.contains(alias) {
                LabeledContent("Was “\(phrase)” you saying the name?") { Button("Yes, Accept “\(alias)”") { accept([alias], known) } }
            }
        }
        ForEach(known, id: \.self) { alias in
            LabeledContent("Also answers to “\(alias)”") {
                Button("Remove") { store.set("voice", "wake_aliases", .array(known.filter { $0 != alias }.map { .string($0) })) }
            }
        }
    }

    private func accept(_ new: [String], _ known: [String]) {
        store.set("voice", "wake_aliases", .array((known + new).prefix(12).map { .string($0) }))
    }

    @ViewBuilder private func calibration(_ v: JSON, _ wake: JSON) -> some View {
        let c = store.calibration, listening = c.state.string == "listening"
        LabeledContent {
            Button(listening ? "Listening…" : "Start") { picked = []; store.send("wake.calibrate") }.disabled(listening || wake.speech.string != "ready")
        } label: {
            Text("Teach it how you say the name")
            Text(wake.voiceprint.int >= 2 ? "Learned from \(wake.voiceprint.int) examples." : "Say “Hey \(store.name)” five times, with a pause between.").font(.callout).foregroundStyle(.secondary)
        }
        if listening { Label("Say “Hey \(store.name)” now, five times. It stops by itself after 30 seconds.", systemImage: "mic.fill").foregroundStyle(.blue) }
        if c.state.string == "unavailable" { Text("Speech recognition is still loading. Try again in a moment.").foregroundStyle(.orange) }
        if c.state.string == "done" {
            let items = c.items.array
            if items.isEmpty { Text("Nothing was heard. Watch the level above while you speak.").foregroundStyle(.orange) }
            ForEach(Array(items.enumerated()), id: \.offset) { _, item in
                LabeledContent("“\(item.text.str)”", value: item.recognised.bool ? "Recognised" : "Not recognised")
            }
            let fresh = Array(Set(items.filter { !$0.recognised.bool }.map(\.alias.str).filter { $0.count >= 3 && $0.wholeMatch(of: /[a-z']+( [a-z']+){0,2}/) != nil })
                .subtracting(v.wake_aliases.strings)).sorted()
            if !fresh.isEmpty {
                ForEach(fresh, id: \.self) { alias in
                    Toggle("“\(alias)” was the name", isOn: Binding(get: { picked.contains(alias) }, set: { if $0 { picked.insert(alias) } else { picked.remove(alias) } }))
                }
                Button("Accept These") { accept(picked.sorted(), v.wake_aliases.strings); picked = [] }.disabled(picked.isEmpty)
                Help("Leave out everyday words, or Jarvis wakes up whenever someone says them.")
            }
        }
    }

    @ViewBuilder private func engine(_ label: String, _ key: String, _ list: [JSON], clear: [String]) -> some View {
        let current = store.setting("voice", key).str
        Picker(label, selection: Binding(get: { current }, set: { id in
            var patch: [String: JSON] = [key: .string(id)]
            for other in clear { patch[other] = "" }
            store.patch(["voice": .object(patch)])
        })) {
            if !list.contains(where: { $0.id.string == current }) { Text(current).tag(current) }
            ForEach(list.filter { $0.selectable.bool || $0.id.string == current }, id: \.id.str) { Text($0.ready.bool ? $0.label.str : "\($0.label.str), needs a key").tag($0.id.str) }
        }
        if let e = list.first(where: { $0.id.string == current }), !e.ready.bool { Help("Add a key for \(e.label.str) under Keys. Until then Jarvis uses the local one.") }
    }
}

private struct TrainingView: View {
    @Environment(Store.self) private var store

    var body: some View {
        let t = store.training, v = store.settings.voice, wake = store.integrations.wake
        let ready = wake.state.string == "listening" && wake.speech.string == "ready"
        switch t.state.str {
        case "reading":
            ProgressView(value: Double(t.index.int), total: Double(max(t.total.int, 1))) { Text("Read this aloud, \(t.index.int + 1) of \(t.total.int)") }
            Text(t.sentence.str).font(.title2)
            if !t.heard.str.isEmpty { Help("Heard: “\(t.heard.str)”") }
            if !t.note.str.isEmpty { Help(t.note.str) }
            HStack {
                Button("Skip") { store.send("voice.train", ["action": "skip"]) }
                Button("Cancel") { store.send("voice.train", ["action": "cancel"]) }
            }
        case "evaluating": Label("Checking what works best for your voice. The first time this downloads about 480 MB.", systemImage: "hourglass")
        default:
            LabeledContent {
                Button(v.trained_at.isNull ? "Start" : "Train Again") { store.send("voice.train", ["action": "start"]) }.disabled(!ready)
            } label: {
                Text("Read twelve short sentences")
                Text(ready ? "About two minutes. The sound stays on this Mac and is thrown away afterwards." : "Available once the microphone and speech recognition are ready.").font(.callout).foregroundStyle(.secondary)
            }
            if t.state.string == "failed" { Text("Training could not be scored. Nothing was changed.").foregroundStyle(.orange) }
            if t.state.string == "unavailable" { Text("Speech recognition is still loading. Try again in a moment.").foregroundStyle(.orange) }
            if t.state.string == "done" {
                let r = t.result
                if r.sentences.int == 0 { Text("No sentence was heard clearly enough to learn from.").foregroundStyle(.orange) } else {
                    LabeledContent("Understood", value: "\(num(.number((r.before.double ?? 0) * 100))) % before, \(num(.number((r.after.double ?? 0) * 100))) % now")
                    LabeledContent("Name recognised", value: "\(r.name_recognised.int) of \(r.name_sentences.int)")
                }
            }
        }
        let corrections = v.corrections.entries
        if !corrections.isEmpty {
            DisclosureGroup("\(corrections.count) learned corrections") {
                ForEach(corrections, id: \.key) { heard, meant in
                    LabeledContent("“\(heard)” means “\(meant.str)”") {
                        Button("Forget") { store.set("voice", "corrections", .object(v.corrections.object.filter { $0.key != heard })) }
                    }
                }
            }
        }
    }
}

// MARK: Connections

private struct ConnectionSettings: View {
    @Environment(Store.self) private var store
    @State private var mail = JSON.null
    @State private var mailNote = ""
    @State private var server = (name: "", target: "", extra: "")
    @State private var problem = ""
    @State private var askProgram: JSON?
    private let presets: [(String, String, Int, String, Int, String)] = [
        ("Gmail", "imap.gmail.com", 993, "smtp.gmail.com", 465, "Needs 2-Step Verification and an app password from myaccount.google.com, Security."),
        ("Outlook", "outlook.office365.com", 993, "smtp.office365.com", 587, "Many Microsoft accounts no longer allow this kind of sign-in."),
        ("Yahoo", "imap.mail.yahoo.com", 993, "smtp.mail.yahoo.com", 465, "Needs an app password from Yahoo account security."),
        ("iCloud", "imap.mail.me.com", 993, "smtp.mail.me.com", 587, "Needs an app-specific password from account.apple.com."),
    ]

    var body: some View {
        Section("Email") {
            Menu("Fill In for…") {
                ForEach(presets, id: \.0) { p in
                    Button(p.0) {
                        mail = .object(mail.object.merging(["imap_host": .string(p.1), "imap_port": .number(Double(p.2)), "smtp_host": .string(p.3), "smtp_port": .number(Double(p.4))]) { $1 })
                        mailNote = p.5
                    }
                }
            }
            .fixedSize()
            if !mailNote.isEmpty { Help(mailNote) }
            field("Address", "address", "name@example.com")
            field("Incoming server", "imap_host", "imap.example.com"); port("Incoming port", "imap_port")
            field("Outgoing server", "smtp_host", "smtp.example.com"); port("Outgoing port", "smtp_port")
            Button("Save Account", action: saveMail).disabled(mail == store.settings.email)
            SecretField(label: "App password", provider: "email", saved: store.integrations.email.has_password.bool, prompt: "Not your normal password")
            Help("Jarvis can then list and read mail. It always asks before it sends.")
        }
        .onAppear { mail = store.settings.email }
        .onChange(of: store.settings.email) { mail = store.settings.email }

        Section("Tool servers (MCP)") {
            ForEach(store.settings.mcp_servers.entries, id: \.key) { name, cfg in
                let live = store.integrations.mcp.array.first { $0.name.string == name } ?? .null
                LabeledContent {
                    ConfirmButton("Remove", question: "Disconnect and remove \(name)?") { store.set("mcp_servers", name, nil) }
                } label: {
                    Text(name)
                    Text(cfg.url.string ?? ([cfg.command.str] + cfg.args.strings).joined(separator: " ")).font(.caption).foregroundStyle(.secondary).lineLimit(2)
                    switch live.state.str {
                    case "ready": Text("Ready, \(live.tools.int) tools").font(.caption).foregroundStyle(.green)
                    case "error": Text(live.error.str.isEmpty ? "Could not be started" : live.error.str).font(.caption).foregroundStyle(.red)
                    case "signin": Text("Allow access in your browser").font(.caption).foregroundStyle(.orange)
                    default: Text("Connecting…").font(.caption).foregroundStyle(.secondary)
                    }
                }
            }
            TextField("Name", text: $server.name, prompt: Text("calendar"))
            TextField("Web address or command", text: $server.target, prompt: Text("https://example.com/mcp"))
            TextField("Keys it needs", text: $server.extra, prompt: Text("NAME=value, one per line"), axis: .vertical).lineLimit(1...4)
            if !problem.isEmpty { Text(problem).foregroundStyle(.red) }
            Button("Connect", action: addServer)
                .confirmationDialog("Run this program on your Mac every time Jarvis starts?", isPresented: Binding(get: { askProgram != nil }, set: { if !$0 { askProgram = nil } }), presenting: askProgram) { cfg in
                    Button("Run “\(cfg.command.str)”") { connect(cfg) }
                } message: { _ in Text("\(server.target)\n\nOnly add servers you trust.") }
            Help("Gives Jarvis more abilities, such as a calendar or a database. Its tools ask you first unless they only read.")
        }
    }

    private func field(_ label: String, _ key: String, _ prompt: String) -> some View {
        TextField(label, text: Binding(get: { mail[key].str }, set: { put(key, .string($0.trimmingCharacters(in: .whitespaces))) }), prompt: Text(prompt))
    }
    private func port(_ label: String, _ key: String) -> some View {
        TextField(label, value: Binding(get: { mail[key].int }, set: { put(key, .number(Double($0))) }), format: .number.grouping(.never))
    }
    private func put(_ key: String, _ value: JSON) { mail = .object(mail.object.merging([key: value]) { $1 }) }

    private func saveMail() {
        guard mail.address.str.wholeMatch(of: /[^\s@]+@[^\s@]+\.[^\s@]+/) != nil else { mailNote = "Enter a full address, such as name@example.com."; return }
        guard !mail.imap_host.str.isEmpty, !mail.smtp_host.str.isEmpty else { mailNote = "Choose a provider above or enter both servers."; return }
        mailNote = ""
        store.patch(["email": mail])
    }

    private func addServer() {
        let name = server.name.trimmingCharacters(in: .whitespaces), target = server.target.trimmingCharacters(in: .whitespaces)
        guard name.wholeMatch(of: /[A-Za-z_][A-Za-z0-9_]{0,31}/) != nil else { problem = "The name uses letters, digits and _, and starts with a letter."; return }
        guard store.settings.mcp_servers[name].isNull else { problem = "A server with that name already exists."; return }
        guard let pairs = Rules.pairs(server.extra) else { problem = "Write the keys as NAME=value, one per line."; return }
        problem = ""
        if target.wholeMatch(of: /https?:\/\/\S+/.ignoresCase()) != nil {
            connect(pairs.isEmpty ? ["url": .string(target)] : ["url": .string(target), "headers": .object(pairs)])
        } else if let command = Rules.words(target).first {
            var cfg: [String: JSON] = ["command": .string(command), "args": .array(Rules.words(target).dropFirst().map { .string($0) })]
            if !pairs.isEmpty { cfg["env"] = .object(pairs) }
            askProgram = .object(cfg)
        } else { problem = "Enter a web address or a command." }
    }

    private func connect(_ cfg: JSON) {
        if store.set("mcp_servers", server.name.trimmingCharacters(in: .whitespaces), cfg) { server = ("", "", "") }
    }
}

// MARK: Tools

private struct ToolSettings: View {
    @Environment(Store.self) private var store
    @State private var query = ""

    var body: some View {
        let q = query.lowercased()
        let tools = store.integrations.tools.array.filter { q.isEmpty || $0.name.str.lowercased().contains(q) || $0.description.str.lowercased().contains(q) }
        let groups = Dictionary(grouping: tools) { $0.module.str.isEmpty ? "other" : $0.module.str }.sorted { $0.key < $1.key }
        List {
            TextField("Search \(store.integrations.tools.array.count) tools", text: $query).textFieldStyle(.roundedBorder)
            ForEach(groups, id: \.key) { module, items in
                Section(module.capitalized) {
                    ForEach(items, id: \.name.str) { tool in
                        VStack(alignment: .leading, spacing: 3) {
                            HStack { Text(tool.name.str).font(.body.monospaced()); Spacer(); TierBadge(tier: tool.tier.int) }
                            Text(tool.description.str).font(.callout).foregroundStyle(.secondary).lineLimit(3)
                        }
                        .padding(.vertical, 2)
                    }
                }
            }
        }
        .overlay { if tools.isEmpty { ContentUnavailableView.search(text: query) } }
    }
}
