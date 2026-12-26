import Foundation
import Observation

/// Everything the windows show. `apply` is the only place a message from the core changes it.
@Observable final class Store {
    enum Link: Equatable { case starting, online, reconnecting, settingUp(String), failed(String) }

    enum Screen: String, CaseIterable, Identifiable {
        case chat, desk, weather, runs, audit, repair
        var id: Self { self }
        var title: String { rawValue.capitalized }
    }
    /// The tabs: talking, and what waits for you. Any other screen has one only while it is open or has something to say.
    var tabs: [Screen] { Screen.allCases.filter { [.chat, .desk, screen].contains($0) || ($0 == .repair && openFaults > 0) } }

    struct Message: Identifiable, Equatable {
        enum Kind: Equatable { case user, assistant, info, warning, error }
        var id: Int
        let kind: Kind
        var text: String
        var streaming = false
        var model: String?
    }

    struct Action: Identifiable, Equatable {
        let id: String
        let tool: String
        let tier: Int
        let summary: String
        let args: JSON
        var panel: String?
        var status = "running"
        var milliseconds: Int?
        var error: String?
        var result = JSON.null
    }

    struct Approval: Identifiable, Equatable {
        let id: String
        let callID: String
        let tool: String
        let summary: String
        let reason: String
        let args: JSON
        let tier: Int
        let canRemember: Bool
        /// One typed or spoken "yes" is enough, else it takes "yes, go ahead". The core decides that; "no" always is.
        let byWord: Bool
        let timeout: Double
        let asked = Date()
        /// Deleting, pushing, deploying: a click on the button or a clear "yes, go ahead", but no key.
        var needsClick: Bool { tier >= 3 }

        init(_ m: JSON) {
            id = m.approval_id.str; callID = m.call_id.str; tool = m.tool.str; summary = m.summary.str
            reason = m.reason.str; args = m.args; canRemember = m.can_remember.bool; byWord = m.by_word.bool
            tier = m.tier.double.map { Int($0) } ?? 3  // unknown means the strictest
            timeout = max(m.timeout_s.double ?? 60, 1)
        }

        static func == (a: Self, b: Self) -> Bool { a.id == b.id }
    }

    struct Voice: Equatable {
        var active = false
        var text = ""
        var levels: [Double] = []
        var started = Date()
        /// How long it listens, or 0 for as long as the conversation goes on.
        var window = 10.0
        /// The answer stays in view until the first words of the next request.
        var waiting: Bool { active && window == 0 && text.isEmpty }
    }

    /// What a message asks of the rest of the app.
    enum Effect: Equatable { case summon, marks([Marks.Mark]), notify(id: String, title: String, body: String), install(path: String) }

    var link = Link.starting
    var screen = Screen.chat
    var version = ""
    var agent = "idle"
    var settings = JSON.null
    var providers: [JSON] = []
    var integrations = JSON.null
    var messages: [Message] = []
    /// The steps of the current request. Older ones are in the audit list.
    var actions: [Action] = []
    /// Goes up with every finished step; the globe answers with a ring of light.
    var pulse = 0
    /// How tools have asked the globe to look; null means the usual look.
    var avatar = JSON.null
    var approvals: [Approval] = []
    var telemetry = JSON.null
    var voice = Voice()
    /// How loud Jarvis is speaking, 0 to 1; nil while it is silent.
    var speaking: Double?
    var draft = ""
    var focusTick = 0
    var weather = JSON.null
    var weatherError = ""
    var weatherLoading = false
    var desk = JSON.null
    var deskCard: (card: String, tab: String, tick: Int) = ("", "", 0)
    var connections = JSON.null
    var runs = JSON.null
    var audit: (items: [JSON], more: Bool, loaded: Bool) = ([], false, false)
    var selfheal = JSON.null
    var calibration = JSON.null
    var training = JSON.null
    var update = JSON.null
    /// The models on this Mac: `models`, `computer`, the one in `used`, and `pull` while one is downloaded.
    var models = JSON.null

    @ObservationIgnored var transport: (String) -> Void = { _ in }
    @ObservationIgnored var effect: (Effect) -> Void = { _ in }
    @ObservationIgnored private var lastID = 0
    /// Messages up to this one are from before the window opened. They wait behind the history button.
    private var old = 0

    var online: Bool { link == .online }
    var busy: Bool { agent != "idle" && agent != "error" }
    /// While Jarvis works, a message adds to the request. While one question waits, a typed "yes" or "no" answers it:
    /// the core decides whether that is enough.
    var canSend: Bool { online && approvals.count <= 1 }
    var name: String {
        let n = settings.assistant_name.str.replacingOccurrences(of: ".", with: "")
        return n.isEmpty || n == "JARVIS" ? "Jarvis" : n
    }
    /// The last request and everything that came of it. The rest of the conversation is one click away.
    var exchange: [Message] {
        let new = messages.filter { $0.id > old }
        return Array(new[(new.lastIndex { $0.kind == .user } ?? max(new.count - 1, 0))...])
    }
    /// The cards that belong to the current request, in the order it needed them.
    var panels: [String] {
        actions.filter { ["running", "ok"].contains($0.status) }.compactMap(\.panel).reduce(into: []) { if !$0.contains($1) { $0.append($1) } }
    }
    var modelReady: Bool { providers.contains { $0.state.string == "ok" } }
    var openFaults: Int { selfheal.faults.array.count { ["open", "proposed"].contains($0.status.str) } }

    // MARK: to the core

    /// False when the core is not connected, so callers can keep what the user typed.
    @discardableResult func send(_ type: String, _ fields: [String: JSON] = [:]) -> Bool {
        guard online else { return false }
        transport(JSON.object(fields.merging(["type": .string(type)]) { $1 }).encoded())
        return true
    }

    @discardableResult func patch(_ patch: JSON) -> Bool { send("settings.set", ["patch": patch]) }

    @discardableResult func submit(_ text: String) -> Bool {
        let clean = text.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !clean.isEmpty, canSend else { return false }
        return send("user.message", ["text": .string(String(clean.prefix(20_000)))])
    }

    func answer(_ approval: Approval, allow: Bool, remember: Bool = false) -> Bool {
        send("approval.respond", ["approval_id": .string(approval.id), "decision": allow ? "allow" : "deny",
                                  "remember": .bool(remember)])
    }

    /// Something said after the wake word. When it cannot be sent now it waits in the message field.
    private func spoken(_ text: String) {
        let clean = text.trimmingCharacters(in: .whitespacesAndNewlines)
        if !clean.isEmpty, !submit(clean) { draft = clean }  // the core says so aloud
    }

    // MARK: from the core

    func disconnected() {
        guard online else { return }
        link = .reconnecting
        voice = Voice(); speaking = nil
    }

    func apply(_ m: JSON) {
        switch m["type"].str {
        case "ready":
            let asked = exchange.contains { $0.kind == .user }
            link = .online
            version = m.version.str; agent = m.state.string ?? "idle"; settings = m.settings
            providers = m.providers.array; integrations = m.integrations; avatar = m.avatar
            approvals = m.approvals.array.map(Approval.init)
            // The current request stays in view with its news, and with the answer that is still being written.
            let kept = exchange.filter { ![.user, .assistant].contains($0.kind) || (busy && $0.streaming) }
            messages = history(m.history); actions = []
            old = asked || busy ? (messages.last { $0.kind == .user }?.id ?? 1) - 1 : lastID
            for var message in kept { lastID += 1; message.id = lastID; messages.append(message) }
        case "state":
            agent = m.state.string ?? "idle"
        case "telemetry": telemetry = m
        case "providers": providers = m.providers.array
        case "history":
            messages = history(m.messages); actions = []; approvals = []
        case "user.echo":
            add(.user, m.text.str)
            if !m.added.bool { actions = [] }  // a word in between: the steps so far still belong to it
            if !busy { agent = "thinking" }
        case "assistant.start":
            if let broken = streaming { messages.remove(at: broken) }  // it broke off: this one replaces it
            lastID += 1
            messages.append(Message(id: lastID, kind: .assistant, text: "", streaming: true, model: m.model.string))
        case "assistant.delta":
            if streaming == nil {  // its start was missed: the window opened, or came back, in the middle of it
                lastID += 1
                messages.append(Message(id: lastID, kind: .assistant, text: "", streaming: true))
            }
            if let i = streaming { messages[i].text += m.text.str }
        case "assistant.done": finishReply(cancelled: m.cancelled.bool, usedTools: m.has_tools.bool)
        case "tool.start":
            actions.removeAll { $0.id == m.call_id.str }
            actions.append(Action(id: m.call_id.str, tool: m.tool.str, tier: m.tier.int, summary: m.summary.str, args: m.args, panel: m.panel.string))
            if actions.count > 200 { actions.removeFirst() }
        case "tool.end":
            guard let i = actions.firstIndex(where: { $0.id == m.call_id.str }) else { return }
            actions[i].status = m.status.str
            actions[i].milliseconds = m.duration_ms.int
            actions[i].error = m.error.string
            actions[i].result = m.result
            pulse += 1
            // The card shows what the step just read or changed. Weather arrives by itself.
            if m.status.string == "ok", ["todos", "agenda", "inbox", "news"].contains(actions[i].panel) { send("desk.get") }
        case "approval.request":
            let a = Approval(m)
            approvals.removeAll { $0.id == a.id }
            approvals.append(a)
            mark(a.callID, from: "running", to: "waiting")
            effect(.notify(id: a.id, title: a.needsClick ? "Are you sure?" : "May I?", body: a.summary))
        case "approval.resolved":
            if let gone = approvals.first(where: { $0.id == m.approval_id.str }) { mark(gone.callID, from: "waiting", to: "running") }
            approvals.removeAll { $0.id == m.approval_id.str }
        case "settings": settings = m.settings
        case "integrations": integrations = m
        case "voice.session": voiceSession(m)
        case "voice.level":
            if voice.active { voice.levels = voice.levels.suffix(39) + [m.level.double ?? 0] }
        case "voice.speaking": speaking = m.level.double
        case "voice.training": training = m.state.string == "cancelled" ? .null : m
        case "wake.calibration": calibration = m
        case "weather":
            if !m.report.isNull { weather = m.report }
            weatherError = m.error.str; weatherLoading = false
        case "desk":
            desk = m
            if weather.isNull { weather = m.weather.report }
        case "desk.show":
            effect(.summon)  // first, because it goes to the globe
            screen = m.card.string == "weather" ? .weather : .desk
            deskCard = (m.card.str, m.tab.str, deskCard.tick + 1)
        case "screen.marks": effect(.marks(m.marks.array.map(Marks.Mark.init)))
        case "connections": connections = m
        case "selfheal": selfheal = m
        case "avatar": avatar = m
        case "models": models = .object(models.object.merging(m.object) { $1 })  // while downloading only the progress comes
        case "update":
            update = m
            if m.state.string == "ready", let path = m.path.string { effect(.install(path: path)) }
        case "audit.page":
            audit = (m.append.bool ? audit.items + m.items.array : m.items.array, m.has_more.bool, true)
        case "runs.page": mergeRuns(m)
        case "ui.focus":
            screen = .chat
            if m.reason.string == "wake" { pulse += 1 }
            // With the floating globe on, the name is no reason to push the window in front of somebody's work.
            // Except for a dictation app, which types into the window in front.
            if m.reason.string != "wake" || !settings.background.floating_globe.bool || !settings.voice.wake_keys.str.isEmpty { focusTick += 1; effect(.summon) }
            spoken(m.text.str)
        case "notice":
            add(m.level.string == "warn" ? .warning : .info, m.message.str)
            effect(.notify(id: "notice-\(lastID)", title: name, body: m.message.str))
        case "error":
            finishReply(cancelled: false, usedTools: true)
            add(.error, m.message.str)
            effect(.notify(id: "error-\(lastID)", title: name, body: m.message.str))
        default: break  // newer or background messages this app has no use for
        }
    }

    private var streaming: Int? { messages.lastIndex { $0.kind == .assistant && $0.streaming } }

    private func add(_ kind: Message.Kind, _ text: String) {
        lastID += 1
        messages.append(Message(id: lastID, kind: kind, text: text))
    }

    private func history(_ list: JSON) -> [Message] {
        list.array.map {
            lastID += 1
            return Message(id: lastID, kind: $0.role.string == "user" ? .user : .assistant, text: $0.text.str, model: $0.model.string)
        }
    }

    private func finishReply(cancelled: Bool, usedTools: Bool) {
        if let i = streaming {
            messages[i].streaming = false
            let text = messages[i].text.trimmingCharacters(in: .whitespacesAndNewlines)
            if text.isEmpty {
                messages.remove(at: i)  // a turn that only used tools leaves no bubble
            } else if !cancelled && !usedTools {
                effect(.notify(id: "reply", title: name, body: text))
            }
        }
        if cancelled { add(.warning, "Stopped.") }
    }

    private func mark(_ call: String, from: String, to: String) {
        if let i = actions.firstIndex(where: { $0.id == call && $0.status == from }) { actions[i].status = to }
    }

    private func voiceSession(_ m: JSON) {
        switch m.state.str {
        case "listening":
            if !voice.active { voice = Voice(active: true) }
            if !m.follow.bool, m.window_s.double != nil { screen = .chat }
            if !m.text.str.isEmpty { voice.text = m.text.str }
            if let w = m.window_s.double { voice.window = w }
        case "final":
            voice = Voice()
            spoken(m.text.str)
        default: voice = Voice()
        }
    }

    /// The list refreshes every few seconds; a refresh must not wipe the result or error of what the user just did.
    private func mergeRuns(_ m: JSON) {
        var next = m.object
        if m.detail.isNull { next["detail"] = runs.detail }
        if m.poll.bool {
            next["result"] = runs.result
            if m.error.isNull { next["error"] = runs.error }
        }
        runs = .object(next)
    }
}
