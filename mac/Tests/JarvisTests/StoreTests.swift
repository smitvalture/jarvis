import AppKit
import Testing
@testable import Jarvis

private func online(_ extra: [String: JSON] = [:]) -> (Store, () -> [JSON], () -> [Store.Effect]) {
    final class Box { var sent: [JSON] = []; var effects: [Store.Effect] = [] }
    let store = Store(), box = Box()
    store.transport = { box.sent.append(JSON(text: $0)!) }
    store.effect = { box.effects.append($0) }
    store.apply(.object(["type": "ready", "state": "idle", "settings": ["voice": ["speak": true]]].merging(extra) { $1 }))
    return (store, { box.sent }, { box.effects })
}

@Test func jsonKeepsTypesApartAndForgivesGaps() {
    let j = JSON(text: #"{"a":true,"b":1,"c":2.5,"d":null,"e":[{"f":"x"}]}"#)!
    #expect(j.a == .bool(true) && j.b == .number(1) && j.c.double == 2.5 && j.d.isNull)
    #expect(j.e.array[0].f.string == "x" && j.nothing.here.at.all.isNull && j.b.string == nil)
    #expect(JSON.object(["n": 1, "x": 0.5, "ok": true]).encoded() == #"{"n":1,"ok":true,"x":0.5}"#)
}

@Test func replyStreamsAndTheWindowLeavesSpeakingToTheCore() {
    let (s, _, effects) = online()
    s.apply(["type": "user.echo", "text": "hi"])
    s.apply(["type": "state", "state": "thinking"])
    s.apply(["type": "assistant.start", "model": "qwen"])
    s.apply(["type": "assistant.delta", "text": "Hel"])
    s.apply(["type": "assistant.delta", "text": "lo"])
    #expect(s.busy && s.messages.last?.text == "Hello" && s.messages.last?.streaming == true)
    s.apply(["type": "assistant.done", "cancelled": false])
    s.apply(["type": "state", "state": "idle"])
    #expect(!s.busy && s.messages.count == 2 && s.messages.last?.streaming == false)
    #expect(effects() == [.notify(id: "reply", title: "Jarvis", body: "Hello")])  // the core speaks, with its own voice
}

@Test func anAnswerThatBrokeOffIsReplaced() {
    let (s, _, _) = online()
    s.apply(["type": "assistant.start"])
    s.apply(["type": "assistant.delta", "text": "_call_placeholder"])
    s.apply(["type": "assistant.start"])
    s.apply(["type": "assistant.start"])
    s.apply(["type": "assistant.delta", "text": "Done."])
    s.apply(["type": "assistant.done", "cancelled": false])
    #expect(s.messages.map(\.text) == ["Done."])
}

@Test func toolOnlyTurnLeavesNoBubbleAndErrorsEndTheStream() {
    let (s, _, effects) = online()
    s.apply(["type": "assistant.start"])
    s.apply(["type": "assistant.done", "has_tools": true])
    #expect(s.messages.isEmpty)
    s.apply(["type": "assistant.start"])
    s.apply(["type": "assistant.delta", "text": "partial"])
    s.apply(["type": "error", "message": "boom"])
    #expect(s.messages.map(\.kind) == [.assistant, .error] && s.messages[0].streaming == false)
    #expect(effects().map { if case .notify(_, _, let body) = $0 { body } else { "" } } == ["boom"])
}

@Test func approvalRoundTrip() {
    let (s, sent, effects) = online()
    s.apply(["type": "state", "state": "acting"])
    s.apply(["type": "tool.start", "call_id": "c", "tool": "git_push", "tier": 3, "summary": "Push"])
    #expect(s.canSend)  // a word in between
    s.apply(["type": "approval.request", "approval_id": "a", "call_id": "c", "tier": 3, "summary": "Push", "timeout_s": 60])
    #expect(s.approvals[0].needsClick && s.actions[0].status == "waiting" && s.canSend)
    #expect(effects().contains(.notify(id: "a", title: "Needs your click", body: "Push")))
    #expect(s.answer(s.approvals[0], allow: false))
    #expect(sent().last == ["type": "approval.respond", "approval_id": "a", "decision": "deny", "remember": false])
    s.apply(["type": "approval.resolved", "approval_id": "a", "decision": "deny"])
    #expect(s.approvals.isEmpty && s.actions[0].status == "running")
}

@Test func approvalWithoutATierIsTreatedAsTheStrictest() {
    #expect(Store.Approval(["approval_id": "a"]).needsClick && !Store.Approval(["approval_id": "a"]).byWord)
    #expect(Store.Approval(["approval_id": "a", "tier": 2, "by_word": true]).byWord)
}

@Test func spokenRequestIsSentOrKeptButNeverLost() {
    let (s, sent, _) = online()
    s.apply(["type": "voice.session", "state": "listening", "text": "", "window_s": 12])
    #expect(s.voice.active && s.voice.window == 12)
    s.apply(["type": "voice.session", "state": "final", "text": "open Chrome"])
    #expect(!s.voice.active && sent().last == ["type": "user.message", "text": "open Chrome"])
    s.apply(["type": "state", "state": "thinking"])
    s.apply(["type": "voice.session", "state": "final", "text": "and Safari"])
    #expect(s.draft.isEmpty && sent().last == ["type": "user.message", "text": "and Safari"])  // a word in between
    for id in ["a", "b"] { s.apply(["type": "approval.request", "approval_id": .string(id), "call_id": .string(id), "tier": 1, "summary": "x", "timeout_s": 60]) }
    s.apply(["type": "voice.session", "state": "final", "text": "yes"])  // to which of the two?
    #expect(s.draft == "yes" && sent().count == 2)
}

@Test func reconnectingIsNotStuckOnWorking() {
    let (s, _, _) = online(["state": "thinking"])
    #expect(s.busy)
    s.disconnected()
    #expect(s.link == .reconnecting && !s.submit("lost?") && !s.send("run.cancel"))
    s.apply(["type": "ready", "state": "idle"])
    #expect(s.online && !s.busy)
}

@Test func refreshKeepsTheResultOfARun() {
    let (s, _, _) = online()
    s.apply(["type": "runs.page", "poll": false, "result": ["ok": 1], "error": "bad path"])
    s.apply(["type": "runs.page", "poll": true, "tasks": [["id": "t"]], "result": nil, "error": nil])
    #expect(s.runs.result == ["ok": 1] && s.runs.error == "bad path" && s.runs.tasks.array.count == 1)
}

@Test func readsTheAddressFromTheCore() {
    let found = Core.parse("HUD: http://127.0.0.1:47821/#t=abc-DEF_123")
    #expect(found?.port == 47821 && found?.token == "abc-DEF_123")
    #expect(Core.parse("some other line") == nil)
}

@Test func takesAnotherPortWhenTheUsualOneIsTaken() {
    let fd = socket(AF_INET, SOCK_STREAM, 0)
    defer { close(fd) }
    var address = sockaddr_in()
    address.sin_family = sa_family_t(AF_INET)
    address.sin_addr.s_addr = inet_addr("127.0.0.1")
    var length = socklen_t(MemoryLayout<sockaddr_in>.size)
    withUnsafeMutablePointer(to: &address) {
        $0.withMemoryRebound(to: sockaddr.self, capacity: 1) { _ = bind(fd, $0, length); _ = getsockname(fd, $0, &length) }
    }
    listen(fd, 1)
    let taken = UInt16(bigEndian: address.sin_port)
    let got = Core.freePort(preferring: taken)
    #expect(got != taken && got != 0)
}

@Test func markdownKeepsCodeApartAndMarksLists() {
    #expect(Markdown.blocks("Hi\n```swift\nlet a = 1\n```\nBye") == [.prose("Hi"), .code("let a = 1"), .prose("Bye")])
    #expect(String(Markdown.style("# Title\n- **one**\n2 * 3 * 4").characters) == "Title\n•  one\n2 * 3 * 4")
}

@Test func rulesForKeysAndAddresses() {
    #expect(Rules.provider(forKey: " sk-ant-abc ") == "anthropic" && Rules.provider(forKey: "sk-or-x") == "openrouter")
    #expect(Rules.provider(forKey: "sk-0123456789abcdefgh") == "openai" && Rules.provider(forKey: "hello") == nil)
    for host in ["192.168.1.5", "10.0.0.2", "100.100.1.1", "gaming-pc", "mini.local", "mini.tail1.ts.net"] { #expect(Rules.ownNetwork(host), "\(host)") }
    for host in ["8.8.8.8", "172.32.0.1", "example.com", "100.128.0.1", ""] { #expect(!Rules.ownNetwork(host), "\(host)") }
    #expect(Rules.pairs("A=1\n\nB: two=2") == ["A": "1", "B": "two=2"] && Rules.pairs("nonsense") == nil)
    #expect(Rules.words(#"npx -y "my server" x"#) == ["npx", "-y", "my server", "x"])
}

@Test func onlyTheCurrentRequestIsShown() {
    let store = Store()
    var sent: [String] = []
    store.transport = { sent.append($0) }
    store.apply(["type": "ready", "settings": [:]])
    store.apply(["type": "user.echo", "text": "How busy is my Mac?"])
    for (id, panel) in [("1", "load"), ("2", "todos"), ("3", "load")] as [(String, JSON)] {
        store.apply(["type": "tool.start", "call_id": .string(id), "tool": "t", "tier": 0, "summary": "s", "args": [:], "panel": panel])
        store.apply(["type": "tool.end", "call_id": .string(id), "status": "ok", "duration_ms": 1])
    }
    store.apply(["type": "tool.start", "call_id": "4", "tool": "t", "tier": 0, "summary": "s", "args": [:], "panel": nil])
    #expect(store.panels == ["load", "todos"] && store.actions.count == 4 && store.pulse == 3)
    #expect(sent.count == 1 && sent[0].contains("desk.get"))  // asked once, for the step that needed it
    store.apply(["type": "user.echo", "text": "Thanks"])
    #expect(store.panels.isEmpty && store.actions.isEmpty)
    // The core sends the report of the place that was asked for. Asking again would replace it with home.
    store.apply(["type": "tool.start", "call_id": "5", "tool": "weather_get", "tier": 0, "summary": "s", "args": ["location": "Paris"], "panel": "weather"])
    store.apply(["type": "tool.end", "call_id": "5", "status": "ok", "duration_ms": 1])
    #expect(sent.count == 1 && store.panels == ["weather"])
    store.apply(["type": "ready", "settings": [:]])
    #expect(store.actions.isEmpty)
}

@Test func theWindowShowsOnlyTheLastRequest() {
    let s = Store()
    s.apply(["type": "ready", "history": [["role": "user", "text": "old"], ["role": "assistant", "text": "old answer"]]])
    #expect(s.messages.count == 2 && s.exchange.isEmpty)  // yesterday's talk stays in the history
    s.apply(["type": "notice", "message": "Timer is up"])
    #expect(s.exchange.map(\.text) == ["Timer is up"])
    for word in ["one", "two"] {
        s.apply(["type": "user.echo", "text": .string(word)])
        s.apply(["type": "assistant.start"]); s.apply(["type": "assistant.delta", "text": .string(word + "!")]); s.apply(["type": "assistant.done"])
    }
    #expect(s.exchange.map(\.text) == ["two", "two!"])
    // The connection comes back: the current request stays, and a window without one stays empty.
    let past: JSON = [["role": "user", "text": "one"], ["role": "assistant", "text": "one!"], ["role": "user", "text": "two"]]
    s.apply(["type": "error", "message": "down"]); s.disconnected()
    s.apply(["type": "ready", "history": past]); #expect(s.exchange.map(\.text) == ["two", "down"])
    let fresh = Store()
    for _ in 1...2 { fresh.apply(["type": "ready", "history": past]); #expect(fresh.exchange.isEmpty) }
    fresh.apply(["type": "ready", "history": past, "state": "thinking"]); fresh.apply(["type": "assistant.delta", "text": "rest"])
    #expect(fresh.exchange.map(\.text) == ["two", "rest"])
    s.apply(["type": "voice.speaking", "level": 0.4]); #expect(s.speaking == 0.4)
    s.apply(["type": "voice.speaking", "level": nil]); #expect(s.speaking == nil)
}

@Test func theFloatingGlobeKeepsTheWindowBackUntilThereIsSomethingToSee() {
    let floating: JSON = ["onboarding_complete": true, "background": ["floating_globe": true]]
    let (s, _, effects) = online(["settings": floating])
    #expect(FloatingGlobe.wanted(s, windowInFront: false) && !FloatingGlobe.wanted(s, windowInFront: true))
    s.apply(["type": "ui.focus", "reason": "wake", "text": ""])
    #expect(effects().isEmpty)
    s.apply(["type": "desk.show", "card": "agenda"])
    #expect(effects() == [.summon] && s.screen == .desk)
    s.apply(["type": "integrations", "game": "Valorant"])
    #expect(!FloatingGlobe.wanted(s, windowInFront: false))
    let (d, _, summoned) = online(["settings": ["background": ["floating_globe": true], "voice": ["wake_keys": "ctrl+alt"]]])
    d.apply(["type": "ui.focus", "reason": "wake", "text": ""])
    #expect(summoned() == [.summon])  // a dictation app types into the window in front
}

@Test func aConversationKeepsTheAnswerInViewUntilTheNextWords() {
    let (s, _, _) = online()
    s.screen = .audit
    s.apply(["type": "voice.session", "state": "listening", "text": "", "window_s": 0, "follow": true])
    #expect(s.voice.waiting && s.screen == .audit)
    s.apply(["type": "voice.session", "state": "listening", "text": "and tomorrow"])
    #expect(!s.voice.waiting && s.voice.active)
}

@Test func anUpdateIsInstalledOnlyWhenItIsReady() {
    let (s, _, effects) = online()
    s.apply(["type": "update", "state": "downloading", "percent": 40])
    #expect(s.update.percent.int == 40 && effects().isEmpty)
    s.apply(["type": "update", "state": "ready", "path": "/tmp/new/Jarvis.app"])
    #expect(effects() == [.install(path: "/tmp/new/Jarvis.app")])
}

@Test func theNewAppTakesThePlaceOfTheOldOne() throws {
    let files = FileManager.default, folder = files.temporaryDirectory.appending(path: UUID().uuidString)
    let app = folder.appending(path: "Jarvis Old \(UUID().uuidString).app"), fresh = folder.appending(path: "new/Jarvis.app")
    for (url, text) in [(app, "old"), (fresh, "new")] {
        try files.createDirectory(at: url, withIntermediateDirectories: true)
        try text.write(to: url.appending(path: "is"), atomically: true, encoding: .utf8)
    }
    try Update.install(fresh, over: app)
    #expect(try String(contentsOf: app.appending(path: "is"), encoding: .utf8) == "new")
    #expect(throws: (any Error).self) { try Update.install(folder.appending(path: "missing.app"), over: app) }
    #expect(try String(contentsOf: app.appending(path: "is"), encoding: .utf8) == "new")
    let trash = try files.url(for: .trashDirectory, in: .userDomainMask, appropriateFor: nil, create: false).appending(path: app.lastPathComponent)
    try? files.removeItem(at: trash)
    try files.removeItem(at: folder)
}

@Test func aWaitingUpdateIsTakenOnceAndOnlyWhenItIsNewer() throws {
    let files = FileManager.default, folder = files.temporaryDirectory.appending(path: UUID().uuidString)
    defer { try? files.removeItem(at: folder) }
    try files.createDirectory(at: folder.appending(path: "new/Jarvis.app"), withIntermediateDirectories: true)
    func leave(_ version: String, _ file: String = "new/Jarvis.app") throws {
        try #"{"version": "\#(version)", "notes": "", "size": 1, "file": "\#(file)"}"#
            .write(to: folder.appending(path: "waiting.json"), atomically: true, encoding: .utf8)
    }
    try leave("1.10.0")
    #expect(Update.takeWaiting(in: folder, newerThan: "1.9.0")?.lastPathComponent == "Jarvis.app")
    #expect(Update.takeWaiting(in: folder, newerThan: "1.9.0") == nil)
    try leave("1.9.0")
    #expect(Update.takeWaiting(in: folder, newerThan: "1.9.0") == nil)
    try leave("2.0.0", "gone.app")
    #expect(Update.takeWaiting(in: folder, newerThan: "1.9.0") == nil)
}

@Test func aClickMadeByAProgramDoesNotCount() throws {
    func click(from pid: Int64) throws -> NSEvent {
        let event = try #require(CGEvent(mouseEventSource: nil, mouseType: .leftMouseUp, mouseCursorPosition: .zero, mouseButton: .left))
        event.setIntegerValueField(.eventSourceUnixProcessID, value: pid)
        return try #require(NSEvent(cgEvent: event))
    }
    #expect(try Mouse.byHand(click(from: 0)) && !Mouse.byHand(click(from: 4242)))
}

@Test func whatMacOSAnswersAboutControllingOtherApps() {
    #expect(Permission.state(of: 0) == .allowed && Permission.state(of: -1743) == .off && Permission.state(of: -1744) == .notAsked)
    #expect(Permission.state(of: -600) == nil)  // System Events is not running, so it says nothing about the permission
}

@Test func theMenuOfTheFloatingGlobeWorks() throws {
    _ = NSApplication.shared
    let (s, sent, _) = online(["settings": ["voice": ["wake_word": true]]])
    let globe = FloatingGlobe(store: s) {}
    defer { withExtendedLifetime(globe) {} }
    let view = try #require(NSApp.windows.last { $0.identifier?.rawValue == "float" }?.contentView)
    let click = try #require(NSEvent.mouseEvent(with: .rightMouseDown, location: .zero, modifierFlags: [], timestamp: 0, windowNumber: 0, context: nil,
                                                eventNumber: 0, clickCount: 1, pressure: 1))
    func open() throws -> NSMenu { let menu = try #require(view.menu(for: click)); menu.update(); return menu }  // update: what macOS does before it shows it
    let menu = try open()
    let grey = menu.items.filter { !$0.isSeparatorItem && !$0.isEnabled }.map(\.title)
    #expect(grey == [])
    #expect(!menu.items.contains { $0.title == "Stop Listening" })
    let listen = try #require(menu.items.firstIndex { $0.title.hasPrefix("Listen for") })
    #expect(menu.items[listen].state == .on)
    menu.performActionForItem(at: listen)
    #expect(sent().last?["patch"]["voice"]["wake_word"] == .bool(false))
    s.apply(["type": "voice.session", "state": "listening", "text": "", "window_s": 0, "follow": true])
    let busy = try open()
    busy.performActionForItem(at: try #require(busy.items.firstIndex { $0.title == "Stop Listening" }))
    #expect(sent().last?["type"] == "run.cancel")
}

@Test func theClaudePlanGoesFirstAndComesOutAgain() {
    let on = Ai.claude.patch(order: ["ollama", "openai"])
    #expect(on.privacy_mode == "hybrid" && on.routing.order.strings == ["claude", "ollama", "openai"] && Ai(on) == .claude)
    let off = Ai.local.patch(order: on.routing.order.strings)
    #expect(off.privacy_mode == "local" && off.routing.order.strings == ["ollama", "openai"] && Ai(off) == .local)
    #expect(Ai(["privacy_mode": "hybrid", "routing": off.routing]) == .other)
}

@Test func onlyTheTabsThatAreNeededShow() {
    let (s, _, _) = online()
    #expect(s.tabs == [.chat, .desk])
    s.screen = .weather
    #expect(s.tabs == [.chat, .desk, .weather])
    s.screen = .chat
    s.apply(["type": "selfheal", "faults": [["id": "f", "status": "open"]], "repairs": []])
    #expect(s.tabs == [.chat, .desk, .repair])
}

@Test func theModelListStaysWhileOnlyProgressArrives() {
    let (s, sent, _) = online()
    s.apply(["type": "models", "ollama": "ok", "models": [["name": "a:1"]], "used": "a:1", "pull": nil, "error": ""])
    s.apply(["type": "models", "pull": ["name": "b:2", "percent": 12, "size": 3.4]])
    #expect(s.models.models.array.count == 1 && s.models.used == "a:1" && s.models.pull.percent.int == 12)
    s.apply(["type": "models", "ollama": "ok", "models": [], "used": nil, "pull": nil, "error": ""])
    #expect(s.models.pull.isNull && s.models.used.isNull)
    s.model("delete", "a:1")
    #expect(sent().last == ["type": "models.action", "action": "delete", "name": "a:1"])
}

@Test func aWordInBetweenKeepsTheStepsOfTheRequest() {
    let (s, sent, _) = online()
    s.apply(["type": "user.echo", "text": "make a chart"])
    s.apply(["type": "state", "state": "acting"])
    s.apply(["type": "tool.start", "call_id": "c", "tool": "ui_steps", "tier": 2, "summary": "Click"])
    #expect(s.submit("put it on the right") && sent().last?.text.string == "put it on the right")
    s.apply(["type": "user.echo", "text": "put it on the right", "added": true])
    #expect(s.actions.count == 1 && s.exchange.first?.text == "put it on the right")
    s.apply(["type": "user.echo", "text": "something else"])
    #expect(s.actions.isEmpty)
}

@Test func ringsLieAroundTheControlAndTheirNotesOnTheScreen() {
    let screen = CGRect(x: 0, y: 0, width: 1000, height: 800), size = CGSize(width: 200, height: 30)
    func place(_ x: CGFloat, _ y: CGFloat, on screens: [CGRect]) -> Marks.Place {
        Marks.Place(CGRect(x: x, y: y, width: 40, height: 20), note: size, mainHeight: 800, screens: screens)
    }
    let middle = place(480, 100, on: [screen])
    #expect(middle.ring == CGRect(x: 472, y: 672, width: 56, height: 36))  // 100 from the top is 680 from the bottom
    #expect(middle.note == CGRect(x: 400, y: 632, width: 200, height: 30) && middle.panel.contains(middle.ring.union(middle.note)))
    for (x, y) in [(0, 0), (960, 0), (0, 780), (960, 780)] as [(CGFloat, CGFloat)] {
        let p = place(x, y, on: [screen])
        #expect(screen.contains(p.note) && !p.note.intersects(p.ring))
    }
    let left = CGRect(x: -1000, y: 0, width: 1000, height: 800)
    #expect(left.contains(place(-30, 400, on: [screen, left]).note))  // a second screen beside the main one
    let (s, _, effects) = online()
    s.apply(["type": "screen.marks", "marks": [["x": 1, "y": 2, "w": 3, "h": 4, "note": "Click here"]]])
    if case .marks(let marks)? = effects().last {
        #expect(marks.count == 1 && marks[0].frame == CGRect(x: 1, y: 2, width: 3, height: 4) && marks[0].note == "Click here")
    } else { Issue.record("no rings") }
}
