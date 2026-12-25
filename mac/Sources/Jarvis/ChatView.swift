import SwiftUI

/// The globe, what you just asked and what came of it. Everything else stays out of sight until it is needed: cards beside
/// the globe only while they belong to the request, older talk behind the history button.
struct ChatView: View {
    @Environment(Store.self) private var store
    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @State private var history = false

    var body: some View {
        HStack(spacing: 0) {
            GeometryReader { room in stage(room.size) }
            if history {
                Transcript().frame(width: 380).background(Ion.void.opacity(0.55))
                    .overlay(alignment: .leading) { Rectangle().fill(Ion.line).frame(width: 1) }
                    .transition(reduceMotion ? .opacity : .move(edge: .trailing))
            }
        }
        .ignoresSafeArea(edges: .top)
        .overlay(alignment: .topTrailing) { corner }
        .animation(reduceMotion ? nil : .spring(duration: 0.45, bounce: 0), value: history)
        .onExitCommand { if store.busy || store.speaking != nil || store.voice.active { store.send("run.cancel") } else { history = false } }
    }

    private func stage(_ size: CGSize) -> some View {
        let said = store.exchange.filter { $0.kind != .assistant || $0.id == store.exchange.last { $0.kind == .assistant }?.id }  // “Let me check” goes once the answer is there
        let asking = !store.approvals.isEmpty, cards = !store.panels.isEmpty && !history
        let answer = said.filter { $0.kind != .user }.map(\.text).joined(separator: "\n")
        let long = answer.count > 240 || answer.contains("```") || answer.count(where: { $0 == "\n" }) > 3
            || answer.range(of: #"(?m)^\s*([-*]|\d+\.)\s"#, options: .regularExpression) != nil // a list reads badly when centred
        let quiet = said.isEmpty && !asking && (!store.voice.active || store.voice.waiting)
        // The globe is as large as what stands below it allows.
        let share = quiet ? 0.66 : asking || long ? 0.42 : 0.54
        let globe = min(max(size.height * share, 190), size.width * (cards ? 0.46 : 0.8), 640)
        let top = quiet ? max((size.height - 60 - globe) * 0.42, 8) : max(size.height * 0.035, 14)
        return ZStack(alignment: .top) {
            Button { store.send("voice.listen") } label: { Globe().frame(width: globe, height: globe).contentShape(.circle) }
                .buttonStyle(.plain).padding(.top, top)
                .help("Click to talk").accessibilityLabel("Talk to \(store.name)")
            if !history, !asking || size.width >= 1000 { Callouts(center: CGPoint(x: size.width / 2, y: top + globe / 2), ring: globe * Globe.ring) }
            VStack(spacing: 14) {
                StateLine()
                if asking {
                    ScrollView { VStack(spacing: 12) { ForEach(store.approvals) { ApprovalCard(approval: $0, first: $0 == store.approvals.first) } }.padding(4) }
                        .scrollBounceBehavior(.basedOnSize).frame(maxWidth: 480)
                } else if !store.voice.active || store.voice.waiting, !said.isEmpty {
                    Exchange(messages: said, long: long)
                }
            }
            .padding(.horizontal, 64).padding(.top, top + globe + 2).padding(.bottom, 92)  // clear of the rail
            .frame(maxHeight: .infinity, alignment: .top)
            Composer().frame(maxWidth: 560).padding(.horizontal, 84).padding(.bottom, 24)
                .frame(maxHeight: .infinity, alignment: .bottom)
        }
        .frame(width: size.width, height: size.height)
        .animation(reduceMotion ? nil : .spring(duration: 0.55, bounce: 0), value: share)
        .animation(reduceMotion ? .easeOut(duration: 0.2) : .spring(duration: 0.5, bounce: 0.1), value: store.panels)
        .animation(.easeOut(duration: 0.2), value: asking)
    }

    @ViewBuilder private var corner: some View {
        if !store.messages.isEmpty {
            HStack(spacing: 2) {
                Button("History", systemImage: "clock.arrow.circlepath") { history.toggle() }.help("Earlier in this conversation")
                    .foregroundStyle(history ? Ion.gold : Ion.text)
                Button("New conversation", systemImage: "plus") { store.send("conversation.new") }.help("New conversation (⌘N)")
                    .disabled(!store.online || store.busy)
            }
            .labelStyle(.iconOnly).buttonStyle(CornerButton())
            .padding(3).glassy(.capsule, interactive: true).padding(.top, 12).padding(.trailing, 16)
            .ignoresSafeArea(edges: .top)
        }
    }
}

private struct CornerButton: ButtonStyle {
    @Environment(\.isEnabled) private var enabled
    func makeBody(configuration: Configuration) -> some View {
        configuration.label.font(.system(size: 13, weight: .medium)).frame(width: 32, height: 28).contentShape(.rect)
            .opacity(enabled ? configuration.isPressed ? 0.6 : 1 : 0.35)
    }
}

/// One line under the globe: what Jarvis is doing, or what it hears.
private struct StateLine: View {
    @Environment(Store.self) private var store

    var body: some View {
        VStack(spacing: 10) {
            if let (text, color) = label {
                Text(text.uppercased()).font(.mono(11, medium: true)).tracking(4).foregroundStyle(color)
                    .shadow(color: color.opacity(store.visual == .idle ? 0 : 0.8), radius: 8).accessibilityLabel(text)
            }
            if store.voice.active, !store.voice.waiting {
                Text(store.voice.text.isEmpty ? "Say what you need" : store.voice.text)
                    .font(.display(26)).foregroundStyle(store.voice.text.isEmpty ? Ion.dim : .white).multilineTextAlignment(.center)
                    .frame(maxWidth: 640).contentTransition(.opacity).animation(.easeOut(duration: 0.15), value: store.voice.text)
                if store.voice.window > 0 {
                    TimelineView(.animation(minimumInterval: 1 / 15)) { now in
                        let left = 1 - min(max(now.date.timeIntervalSince(store.voice.started) / store.voice.window, 0), 1)
                        Capsule().fill(.white.opacity(0.12)).frame(width: 200, height: 2)
                            .overlay { Capsule().fill(store.gold ? Ion.bright : Ion.gold).frame(width: 200 * left) }
                    }
                    .accessibilityHidden(true)
                }
            } else if store.visual == .acting, let step = store.actions.last(where: { $0.status == "running" }) {
                Text(step.summary).font(.system(size: 13)).foregroundStyle(Ion.dim).lineLimit(1).frame(maxWidth: 520)
            }
        }
        .padding(.horizontal, 20)
        .accessibilityElement(children: .combine).accessibilityAddTraits(.updatesFrequently)
    }

    private var label: (String, Color)? {
        switch store.visual {
        case .offline: return ("Offline", Ion.danger)
        case .listening: return (store.voice.waiting ? "Listening · say “stop” to end" : "Listening to you", store.gold ? Ion.bright : Ion.gold)
        case .speaking: return ("\(store.name) is speaking", store.gold ? Ion.gold : Ion.bright)
        case .thinking: return ("Thinking", Ion.bright)
        case .acting: return ("Working", Ion.bright)
        case .waiting: return ("Waiting for you", Ion.amber)
        case .error: return ("Something went wrong", Ion.danger)
        case .idle:
            let wake = store.integrations.wake
            if store.settings.voice.wake_word.bool {
                if wake.silent.bool { return ("The microphone is silent", Ion.amber) }
                if wake.state.string == "error" { return ("The microphone does not work", Ion.amber) }
                if !store.exchange.isEmpty { return nil }
                return (wake.state.string == "listening" ? "Say “Hey \(store.name)”" : "Starting the microphone", Ion.dim)
            }
            return store.exchange.isEmpty ? ("Ready", Ion.dim) : nil
        }
    }
}

/// What you said, small, and the answer, large. A long answer reads like a page instead.
private struct Exchange: View {
    let messages: [Store.Message]
    let long: Bool

    var body: some View {
        ScrollView {
            VStack(spacing: long ? 14 : 10) {
                ForEach(messages) { message in
                    switch message.kind {
                    case .user:
                        Text(message.text).font(.system(size: 14)).foregroundStyle(Ion.dim).lineLimit(2).multilineTextAlignment(.center)
                            .textSelection(.enabled).accessibilityLabel("You: \(message.text)")
                    case .assistant:
                        Markdown(text: message.text, size: long ? 15 : 22)
                            .multilineTextAlignment(long ? .leading : .center).frame(maxWidth: .infinity, alignment: long ? .leading : .center)
                            .contextMenu { Button("Copy") { copy(message.text) } }
                    default: MessageRow(message: message, name: "")
                    }
                }
            }
            .frame(maxWidth: long ? 660 : 620).padding(.vertical, 6).padding(.horizontal, 24).frame(maxWidth: .infinity)
        }
        .scrollBounceBehavior(.basedOnSize).scrollIndicators(.never)
        .mask { VStack(spacing: 0) { Color.black; LinearGradient(colors: [.black, .clear], startPoint: .top, endPoint: .bottom).frame(height: 22) } }
    }
}

/// The whole conversation, and the steps of the last request.
private struct Transcript: View {
    @Environment(Store.self) private var store

    var body: some View {
        ScrollView {
            LazyVStack(alignment: .leading, spacing: 18) {
                ForEach(store.messages) { MessageRow(message: $0, name: store.name) }
                if !store.actions.isEmpty { Block("Steps") { ForEach(store.actions) { ActionRow(action: $0) } } }
            }
            .padding(.horizontal, 20).padding(.top, 60).padding(.bottom, 24)
        }
        .defaultScrollAnchor(.bottom)  // follows new text until the user scrolls up
        .scrollIndicators(.never)
        .foregroundStyle(Ion.text)
        .accessibilityLabel("Conversation")
    }
}

private struct MessageRow: View {
    let message: Store.Message
    let name: String

    var body: some View {
        switch message.kind {
        case .user:
            Text(message.text).font(.system(size: 15)).foregroundStyle(Ion.text).textSelection(.enabled)
                .padding(.horizontal, 12).padding(.vertical, 8)
                .background(Ion.raised, in: .rect(cornerRadius: 14))
                .frame(maxWidth: .infinity, alignment: .trailing).padding(.leading, 40)
                .accessibilityLabel("You: \(message.text)")
        case .assistant:
            VStack(alignment: .leading, spacing: 6) {
                Text(name.uppercased()).font(.mono(10, medium: true)).tracking(2).foregroundStyle(Ion.faint).accessibilityLabel(name)
                    .help(message.model.map { "Answered by \($0)" } ?? "")
                Markdown(text: message.text)
            }
            .contextMenu { Button("Copy") { copy(message.text) } }
        case .info, .warning, .error:
            Label(message.text, systemImage: message.kind == .info ? "info.circle" : "exclamationmark.triangle")
                .font(.system(size: 13)).foregroundStyle(message.kind == .error ? Ion.danger : message.kind == .warning ? Ion.amber : Ion.dim)
                .textSelection(.enabled)
        }
    }
}

func copy(_ text: String) {
    NSPasteboard.general.clearContents()
    NSPasteboard.general.setString(text, forType: .string)
}

/// Headings, lists, inline styles and code blocks. Links open only when they lead to a web page or an email address.
struct Markdown: View {
    let text: String
    var size: CGFloat = 15

    nonisolated enum Block: Equatable { case prose(String), code(String) }

    nonisolated static func blocks(_ text: String) -> [Block] {
        text.components(separatedBy: "```").enumerated().compactMap { i, part in
            if i.isMultiple(of: 2) {
                let clean = part.trimmingCharacters(in: .newlines)
                return clean.isEmpty ? nil : .prose(clean)
            }
            let lines = part.split(separator: "\n", maxSplits: 1, omittingEmptySubsequences: false)  // the first line names the language
            let code = (lines.count > 1 ? String(lines[1]) : part).trimmingCharacters(in: .newlines)
            return code.isEmpty ? nil : .code(code)
        }
    }

    nonisolated static func style(_ prose: String) -> AttributedString {
        var out = AttributedString()
        for (i, line) in prose.components(separatedBy: "\n").enumerated() {
            if i > 0 { out += AttributedString("\n") }
            var body = Substring(line), prefix = ""
            let indent = String(body.prefix { $0 == " " })
            body = body.dropFirst(indent.count)
            let hashes = body.prefix { $0 == "#" }.count
            let heading = (1...6).contains(hashes) && body.dropFirst(hashes).first == " "
            if heading { body = body.dropFirst(hashes + 1) }
            else if body.hasPrefix("- ") || body.hasPrefix("* ") { prefix = indent + "•  "; body = body.dropFirst(2) }
            else { prefix = indent }
            let options = AttributedString.MarkdownParsingOptions(interpretedSyntax: .inlineOnlyPreservingWhitespace)
            var styled = (try? AttributedString(markdown: String(body), options: options)) ?? AttributedString(String(body))
            if heading { styled.font = .title3.weight(.semibold) }
            out += AttributedString(prefix) + styled
        }
        return out
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            ForEach(Array(Self.blocks(text).enumerated()), id: \.offset) { _, block in
                switch block {
                case .prose(let prose): Text(Self.style(prose)).font(.system(size: size, weight: size > 18 ? .light : .regular)).foregroundStyle(size > 18 ? .white : Ion.text).lineSpacing(4)
                case .code(let code):
                    ScrollView(.horizontal) { Text(code).font(.body.monospaced()).padding(12) }
                        .background(Ion.panel, in: .rect(cornerRadius: 10)).overlay { RoundedRectangle(cornerRadius: 10).strokeBorder(Ion.line) }
                        .overlay(alignment: .topTrailing) {
                            Button("Copy", systemImage: "doc.on.doc") { copy(code) }.labelStyle(.iconOnly).buttonStyle(.borderless).padding(8)
                        }
                }
            }
        }
        .textSelection(.enabled)
        .environment(\.openURL, OpenURLAction { ["http", "https", "mailto"].contains($0.scheme?.lowercased() ?? "") ? .systemAction : .discarded })
    }
}

struct TierBadge: View {
    let tier: Int
    static let names = ["Looks only", "Can be undone", "Has consequences", "Hard to undo"]
    var name: String { Self.names.indices.contains(tier) ? Self.names[tier] : Self.names[3] }
    var color: Color { [Ion.dim, Ion.ion, Ion.amber, Ion.danger][min(max(tier, 0), 3)] }
    var body: some View {
        Text(name).font(.mono(10)).foregroundStyle(color).fixedSize()
            .padding(.horizontal, 6).padding(.vertical, 2)
            .overlay { Capsule().strokeBorder(color.opacity(0.6)) }
            .accessibilityLabel("Level \(tier): \(name)")
    }
}

struct ApprovalCard: View {
    @Environment(Store.self) private var store
    let approval: Store.Approval
    let first: Bool
    @State private var sent = false

    var body: some View {
        let edge = approval.needsClick ? Ion.danger : Ion.amber
        VStack(alignment: .leading, spacing: 10) {
            HStack {
                Label(approval.needsClick ? "Needs your click" : "May I?", systemImage: "exclamationmark.shield")
                    .font(.display(15)).foregroundStyle(edge)
                Spacer()
                TimelineView(.periodic(from: approval.asked, by: 1)) { time in
                    let left = max(0, Int(approval.timeout - time.date.timeIntervalSince(approval.asked)))
                    Text("\(left) s").font(.mono(11)).foregroundStyle(Ion.dim).accessibilityLabel("\(left) seconds left")
                }
            }
            Text(approval.summary).font(.system(size: 15, weight: .medium)).textSelection(.enabled).fixedSize(horizontal: false, vertical: true)
            if !approval.reason.isEmpty { Text(approval.reason).font(.system(size: 13)).foregroundStyle(Ion.dim).fixedSize(horizontal: false, vertical: true) }
            TierBadge(tier: approval.tier)
            DisclosureGroup("Technical details") {
                ScrollView {
                    Text("\(approval.tool) \(approval.args.encoded(pretty: true))").font(.mono(11))
                        .textSelection(.enabled).frame(maxWidth: .infinity, alignment: .leading)
                }
                .frame(maxHeight: 160)
            }
            .font(.system(size: 12)).foregroundStyle(Ion.dim)
            HStack(spacing: 8) {
                Button("No") { respond(false) }.buttonStyle(.ion).modifier(Shortcut(key: first ? .cancelAction : nil))
                if approval.canRemember { Button("Always today") { respond(true, remember: true) }.buttonStyle(.ion) }
                Spacer(minLength: 0)
                if approval.needsClick {
                    Button("Yes, do it") { if Mouse.clicked { respond(true) } }.buttonStyle(.ion(.danger)).focusable(false)  // no shortcut, on purpose
                } else {
                    Button("Yes") { respond(true) }.buttonStyle(.ion(.attention))
                        .modifier(Shortcut(key: first ? KeyboardShortcut(.return, modifiers: .command) : nil))
                        .help("⌘↩")
                }
            }
            .disabled(sent || !store.online)
        }
        .foregroundStyle(Ion.text)
        .padding(18).glassy(.rect(cornerRadius: 22), tint: edge.opacity(0.16))
        .overlay { RoundedRectangle(cornerRadius: 22).strokeBorder(edge.opacity(0.7)) }
        .accessibilityElement(children: .contain).accessibilityLabel(approval.needsClick ? "Needs your click" : "May I?")
    }

    private func respond(_ allow: Bool, remember: Bool = false) {
        sent = store.answer(approval, allow: allow, remember: remember)
    }

    private struct Shortcut: ViewModifier {
        let key: KeyboardShortcut?
        func body(content: Content) -> some View { if let key { content.keyboardShortcut(key) } else { content } }
    }
}

struct Composer: View {
    @Environment(Store.self) private var store
    @FocusState private var focused: Bool
    @State private var last = ""
    @State private var autoSend: Task<Void, Never>?

    var body: some View {
        @Bindable var store = store
        VStack(alignment: .leading, spacing: 6) {
            if store.online && !store.providers.isEmpty && !store.modelReady {
                HStack(spacing: 6) {
                    if store.providers.contains(where: { $0.state.string == "testing" }) {
                        ProgressView().controlSize(.mini); Text("Testing which models can work with tools…")
                    } else {
                        Image(systemName: "exclamationmark.triangle"); Text("No model is ready.")
                        SettingsLink { Text("Open Settings") }.buttonStyle(.link)
                    }
                }
                .font(.system(size: 13)).foregroundStyle(Ion.dim)
            }
            HStack(alignment: .bottom, spacing: 8) {
                TextField("Message", text: $store.draft, prompt: Text(""), axis: .vertical)
                    .textFieldStyle(.plain).font(.system(size: 15)).foregroundStyle(Ion.text).lineLimit(1...7)
                    .focused($focused)
                    .onKeyPress(keys: [.return], phases: .down) { press in
                        if press.modifiers.contains(.shift) {
                            NSApp.sendAction(#selector(NSResponder.insertNewlineIgnoringFieldEditor(_:)), to: nil, from: nil)
                        } else if press.modifiers.isEmpty { submit() } else { return .ignored }
                        return .handled
                    }
                    .onKeyPress(.upArrow) {
                        guard store.draft.isEmpty, !last.isEmpty else { return .ignored }
                        store.draft = last
                        return .handled
                    }
                    .onChange(of: store.draft) { old, new in dictated(from: old.count, to: new.count) }
                    .overlay(alignment: .topLeading) {  // the system's own hint turns nearly black on glass
                        if store.draft.isEmpty { Text(placeholder).font(.system(size: 15)).foregroundStyle(.white.opacity(0.65)).allowsHitTesting(false).accessibilityHidden(true) }
                    }
                    .accessibilityHint(placeholder)
                    .padding(.vertical, 8)
                if autoSend != nil {
                    Button("Hold") { hold() }.buttonStyle(.ion(.attention)).help("Do not send this by itself")
                }
                if store.busy || store.speaking != nil {
                    Button("Stop", systemImage: "stop.fill") { store.send("run.cancel") }.help("Stop (⌘.)")
                        .labelStyle(.iconOnly).buttonStyle(RoundButton(color: Ion.danger))
                }
                if !store.busy || store.approvals.count == 1 {
                    Button("Send", systemImage: "arrow.up", action: submit).help("Send (↩)")
                        .labelStyle(.iconOnly).buttonStyle(RoundButton(color: store.gold ? Ion.gold : Ion.ion))
                        .disabled(!store.canSend || store.draft.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
                }
            }
            .padding(.leading, 20).padding(.trailing, 7).padding(.vertical, 6)
            .glassy(.rect(cornerRadius: 25), interactive: true)
        }
        .onAppear { focused = true }
        .onChange(of: store.focusTick) { focused = true }
        .onChange(of: store.busy) { if store.busy { hold() } }
    }

    private var placeholder: String {
        if !store.online { return "Not connected" }
        if store.approvals.count == 1 { return store.approvals[0].needsClick ? "Click the card, or type no" : "Yes or no?" }
        return store.busy ? "Working…" : "Ask \(store.name)"
    }

    private func submit() {
        hold()
        let text = store.draft
        if store.submit(text) { last = text; store.draft = "" }
    }

    private func hold() { autoSend?.cancel(); autoSend = nil }

    /// Dictation apps insert a whole sentence at once. When the user wants it, that sends itself after a short pause;
    /// typing, deleting, pasting and bringing back the last message do not.
    private func dictated(from old: Int, to new: Int) {
        hold()
        let byHand = NSApp.currentEvent.map {
            $0.type == .keyDown ? $0.modifierFlags.contains(.command) || $0.specialKey == .upArrow
                : Mouse.kinds.contains($0.type) && ProcessInfo.processInfo.systemUptime - $0.timestamp < 0.5  // Paste in a menu
        } ?? false
        guard store.settings.voice.auto_send.bool, focused, !byHand, new - old >= 8, store.canSend else { return }
        let pause = store.settings.voice.quiet_ms.double ?? 1200
        autoSend = Task {
            try? await Task.sleep(for: .milliseconds(pause))
            if !Task.isCancelled { submit() }
        }
    }
}

/// The round button inside the message field. A plain fill: glass never lies on glass.
private struct RoundButton: ButtonStyle {
    @Environment(\.isEnabled) private var enabled
    let color: Color
    func makeBody(configuration: Configuration) -> some View {
        configuration.label.font(.system(size: 14, weight: .bold)).foregroundStyle(enabled ? Ion.void : Ion.dim).frame(width: 36, height: 36)
            .background(enabled ? color : .white.opacity(0.08), in: .circle)
            .scaleEffect(configuration.isPressed ? 0.94 : 1).contentShape(.circle)
    }
}

/// A number for people: a dash when the core did not send one.
func num(_ v: JSON, _ digits: Int = 0) -> String {
    v.double.map { $0.formatted(.number.precision(.fractionLength(digits))) } ?? "–"
}
func percent(_ v: JSON) -> String { v.double == nil ? "–" : num(v) + "%" }
