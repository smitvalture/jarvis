import Charts
import SwiftUI
import UniformTypeIdentifiers

/// What waits for you, your to-dos and what comes next. Everything else is one click away in the section row.
struct DeskView: View {
    private enum Part: String, CaseIterable, Identifiable {
        case today, messages, news, memos, health, traffic, widgets, connections
        var id: Self { self }
        var title: String { rawValue.capitalized }
    }

    /// The last "show me my …" this screen followed. Static, because the view is built anew on every visit.
    private static var followed = 0

    @Environment(Store.self) private var store
    @Environment(\.openURL) private var openURL
    @Environment(\.accessibilityReduceMotion) private var still
    @State private var part = Part.today
    /// The action the core has not answered yet; every answer is a new desk.
    @State private var working: String?
    @State private var notice = ""

    private var desk: JSON { store.desk }

    var body: some View {
        ScrollViewReader { proxy in
            ScreenPage(desk.greeting.string ?? "Desk") {
                Button { if store.send("desk.get", ["fresh": true]) { working = "refresh" } } label: { label("Refresh", "arrow.clockwise", "refresh") }
                    .buttonStyle(.ion).disabled(working != nil || !store.online)
            } content: {
                if !notice.isEmpty { noticeRow }
                if desk.isNull {
                    Help("Gathering your day…")
                } else {
                    parts
                    section
                }
            }
            .task(id: "\(store.deskCard.tick) \(desk.isNull)") {
                guard store.deskCard.tick != Self.followed, !desk.isNull else { return }
                Self.followed = store.deskCard.tick
                part = Part(rawValue: store.deskCard.card) ?? .today
                // Past-due to-dos stand under "Waiting for you", so that is where the list begins.
                let card = store.deskCard.card == "todo" && desk.waiting.array.contains { $0.kind == "todo" } ? "waiting" : store.deskCard.card
                try? await Task.sleep(for: .milliseconds(60))  // the section has to be laid out first
                withAnimation(still ? nil : .easeOut(duration: 0.25)) { proxy.scrollTo(card, anchor: .top) }
            }
        }
        .task(id: "\(store.online) \(store.deskCard.tick)") {
            while store.online, !Task.isCancelled {
                store.send("desk.get")
                try? await Task.sleep(for: .seconds(300))
            }
        }
        .task(id: working) {
            guard working != nil else { return }
            try? await Task.sleep(for: .seconds(90))
            if !Task.isCancelled { working = nil }
        }
        .onChange(of: store.desk) { working = nil }
        .onChange(of: part) { notice = "" }
        // The core answers a failed click, an import or a sync with a line in the chat. Show it here as well.
        .onChange(of: store.messages.last?.id) {
            guard let m = store.messages.last, [.error, .warning, .info].contains(m.kind) else { return }
            notice = m.text
            AccessibilityNotification.Announcement(m.text).post()
        }
    }

    // MARK: pieces

    @discardableResult private func act(_ action: String, id: String = "", text: String = "") -> Bool {
        guard store.send("desk.action", ["action": .string(action), "id": .string(id), "text": .string(text)]) else { return false }
        working = action
        notice = ""
        return true
    }

    /// A button for something that takes a while: it shows that it is busy and cannot be pressed twice.
    private func slow(_ title: String, _ symbol: String, _ action: String, _ kind: IonButton.Kind = .plain) -> some View {
        Button { act(action) } label: { label(title, symbol, action) }.buttonStyle(.ion(kind)).disabled(working != nil || !store.online)
    }

    private func label(_ title: String, _ symbol: String, _ action: String) -> some View {
        HStack(spacing: 6) {
            if working == action { ProgressView().controlSize(.mini) } else { Image(systemName: symbol) }
            Text(title)
        }
    }

    private var noticeRow: some View {
        HStack(alignment: .firstTextBaseline) {
            Text(notice).font(.system(size: 13)).textSelection(.enabled).fixedSize(horizontal: false, vertical: true)
            Spacer()
            IconButton("xmark", "Dismiss") { notice = "" }
        }
        .panel(edge: Ion.amber, padding: 10)
    }

    private var parts: some View {
        let shown = Part.allCases.filter { $0 != .widgets || part == .widgets || !desk.widgets.array.isEmpty }
        return ViewThatFits(in: .horizontal) {
            HStack(spacing: 18) {
                ForEach(shown) { p in
                    Button { part = p } label: {
                        Text(p.title).font(.mono(12, medium: true)).foregroundStyle(p == part ? Ion.bright : Ion.dim).fixedSize()
                            .padding(.vertical, 6)
                            .overlay(alignment: .bottom) { if p == part { Rectangle().fill(Ion.ion).frame(height: 2) } }
                            .contentShape(.rect)
                    }
                    .buttonStyle(.plain).accessibilityAddTraits(p == part ? .isSelected : [])
                }
            }
            Picker("Section", selection: $part) { ForEach(shown) { Text($0.title).tag($0) } }.labelsHidden().fixedSize()
        }
        .accessibilityElement(children: .contain).accessibilityLabel("Desk sections")
    }

    @ViewBuilder private var section: some View {
        switch part {
        case .today: today
        case .messages: messages
        case .news: news
        case .memos: memos
        case .health: health
        case .traffic: traffic
        case .widgets: widgets
        case .connections: ConnectionsPart()
        }
    }

    // MARK: today

    @ViewBuilder private var today: some View {
        let waiting = desk.waiting.array, w = desk.weather.report
        if !w.isNull {
            Button { store.screen = .weather } label: {
                Text("\(num(w.current.temperature))° \(w.current.condition.str.lowercased()) in \(w.place.name.str)")
                    .font(.system(size: 14)).foregroundStyle(Ion.dim).contentShape(.rect)
            }
            .buttonStyle(.plain).help("Open the weather")
        }
        if !desk.briefing.str.isEmpty {
            Fold("Briefing") { Text(desk.briefing.str).font(.system(size: 14)).textSelection(.enabled).fixedSize(horizontal: false, vertical: true) }
        }
        Block("Waiting for you") {
            if waiting.isEmpty { Help("Nothing is waiting for you.") }
            Rows(waiting, first: 8) { item in
                if item.kind == "todo" { check(item) } else { IconButton("envelope", "Open messages") { part = .messages } }
                if item.urgent.bool { flag }
                Text(item.title.str).frame(maxWidth: .infinity, alignment: .leading)
                small(item.label.str, item.urgent.bool ? Ion.amber : Ion.dim)
            }
        }
        .id("waiting")
        todos(besides: Set(waiting.filter { $0.kind == "todo" }.map(\.id.str)))
        agenda
    }

    private func check(_ todo: JSON) -> some View {
        IconButton("square", "Mark done: \(todo.title.str)") { act("todo_done", id: todo.id.str) }
    }
    private var flag: some View { Text("!").font(.mono(13, medium: true)).foregroundStyle(Ion.amber).accessibilityLabel("Urgent") }

    private func todos(besides waiting: Set<String>) -> some View {
        let t = desk.todos, items = t.items.array.filter { !waiting.contains($0.id.str) }, done = t.done.array
        let facts = [t.count.int > 0 ? "\(t.count.int) open" : "", t.overdue.int > 0 ? "\(t.overdue.int) past due" : "",
                     t.due_today.int > 0 ? "\(t.due_today.int) due today" : ""].filter { !$0.isEmpty }
        return Block("To do", aside: facts.joined(separator: " · ")) {
            if items.isEmpty { Help(waiting.isEmpty ? "Nothing to do." : "Nothing else to do.") }
            Rows(items, first: 6) { todo in
                check(todo)
                if todo.priority == "high" { flag }
                VStack(alignment: .leading, spacing: 2) {
                    Text(todo.title.str)
                    if let from = todo.noticed_in.string, !from.isEmpty {
                        small("noticed in \(from)" + (todo.noticed_detail.str.isEmpty ? "" : " · \(todo.noticed_detail.str)"))
                    }
                }
                .frame(maxWidth: .infinity, alignment: .leading)
                small((todo.state == "overdue" ? "past due · " : "") + Self.day(todo.due.str),
                      todo.state == "overdue" ? Ion.danger : todo.state == "today" ? Ion.amber : Ion.dim)
            }
            AddField { act("todo_add", text: $0) }
            if !done.isEmpty {
                Fold("Done · \(done.count)") {
                    Rows(done, first: done.count) { item in
                        Text(item.title.str).strikethrough().foregroundStyle(Ion.dim).frame(maxWidth: .infinity, alignment: .leading)
                        small(Self.day(item.done_at.str))
                    }
                }
            }
        }
        .id("todo")
    }

    private var agenda: some View {
        let feeds = desk.calendar.feeds.int
        return Block("Coming up", aside: "next 36 hours") {
            if desk.agenda.array.isEmpty { Help("Nothing is planned for today or tomorrow.") }
            Rows(desk.agenda.array, first: 6) { e in
                small(Self.day(e.all_day.bool ? String(e.time.str.prefix(10)) : e.time.str), Ion.bright).frame(width: 130, alignment: .leading)
                Text(e.title.str).frame(maxWidth: .infinity, alignment: .leading)
                small(e.kind == "todo" ? "to-do" : e.kind.str)
            }
            ForEach(desk.calendar.errors.strings, id: \.self) { Text($0).font(.callout).foregroundStyle(Ion.amber) }
            if feeds == 0 {
                HStack {
                    Help("No calendar is connected.")
                    Button("Connections") { part = .connections }.buttonStyle(.link).foregroundStyle(Ion.ion)
                }
            }
        }
        .id("agenda")
    }

    // MARK: messages, news, memos

    private var messages: some View {
        let box = desk.inbox, c = box.counts
        return Block("Messages", aside: count(c.total_unread.int, "unread", "unread") + (c.urgent_unread.int > 0 ? " · \(c.urgent_unread.int) urgent" : "")) {
            HStack {
                Help(c.unread_by_channel.entries.isEmpty
                     ? (box.sources.array.isEmpty ? "No channel is connected yet." : "All caught up.")
                     : c.unread_by_channel.entries.map { "\($0.value.int) \($0.key)" }.joined(separator: " · "))
                Spacer()
                slow("Sync", "arrow.clockwise", "inbox_sync")
            }
            Rows(box.latest.array, first: 6) { m in
                let subject = m.subject.str.isEmpty ? m.preview.str : m.subject.str, name = subject.isEmpty ? m.sender.str : subject
                if m.priority == "high" { flag }
                VStack(alignment: .leading, spacing: 2) {
                    Text(subject).fontWeight(m.read.bool ? .regular : .semibold).foregroundStyle(m.read.bool ? Ion.dim : Ion.text).lineLimit(2)
                    small("\(m.sender.str) · \(m.channel.str) · \(Self.day(m.time.str))" + (m.read.bool ? "" : " · unread"))
                }
                .frame(maxWidth: .infinity, alignment: .leading)
                if !m.read.bool { IconButton("envelope.open", "Mark read: \(name)") { act("inbox_read", id: m.id.str) } }
                IconButton("archivebox", "Archive: \(name)") { act("inbox_archive", id: m.id.str) }
            }
            if box.sources.array.isEmpty {
                HStack {
                    Help("Connect email in Settings, or see the other channels under Connections.")
                    SettingsLink { Text("Settings") }.buttonStyle(.link).foregroundStyle(Ion.ion)
                }
            }
        }
        .id("messages")
    }

    private var news: some View {
        let n = desk.news, hours = n.by_hour.array
        return Block("News", aside: n.feeds.int > 0 ? "\(count(n.items.array.count, "story", "stories")) · last 24 hours" : "") {
            if n.feeds.int == 0 {
                Help("No feeds are followed yet. Jarvis can read local headlines, weather and traffic news and warn you about anything serious.")
                slow("Follow local news", "dot.radiowaves.up.forward", "feeds_add_local", .primary)
            } else {
                HStack {
                    Help(n.items.array.isEmpty ? "Nothing new in the last day."
                         : n.by_kind.entries.sorted { $0.value.int > $1.value.int }.prefix(5).map { "\($0.value.int) \($0.key)" }.joined(separator: " · "))
                    Spacer()
                    slow("Refresh news", "arrow.clockwise", "feeds_refresh")
                }
                Rows(n.items.array, first: 8) { item in
                    let color = item.severity == "warning" ? Ion.danger : item.severity == "caution" ? Ion.amber : Ion.dim
                    VStack(alignment: .leading, spacing: 2) {
                        Text(item.title.str).textSelection(.enabled)
                        small("\(item.source.str) · \(Self.day(item.time.str))" + (item.severity == "info" ? "" : " · \(item.severity.str)"), color)
                    }
                }
                Fold("Patterns and sources") {
                    if hours.count > 1 {
                        Columns(title: "Stories by hour", columns: hours.map {
                            .init(label: "", text: "\($0.hour.str.suffix(2)):00, \(count($0.count.int, "story", "stories"))", values: [($0.count.double ?? 0, Ion.ion)])
                        })
                    }
                    Bars(title: "How fresh", items: n.freshness.array.map { ($0.label.str, $0.count.double ?? 0) })
                    Bars(title: "What keeps coming up", items: n.recurring.array.map { ($0.topic.str, $0.count.double ?? 0) })
                    small(count(n.feed_list.array.count, "source"), Ion.bright)
                    Rows(n.feed_list.array, first: 12) { f in
                        VStack(alignment: .leading, spacing: 2) {
                            Text(f.name.str)
                            if !f.error.str.isEmpty { small(f.error.str, Ion.amber) }
                        }
                        .frame(maxWidth: .infinity, alignment: .leading)
                        small("\(f.items.int)")
                    }
                }
            }
        }
        .id("news")
    }

    private var memos: some View {
        let m = desk.memos
        return Block("Voice memos") {
            HStack(spacing: 12) {
                if m.recording.bool {
                    slow("Stop and transcribe", "stop.fill", "memo_stop", .danger)
                    Text((Self.date(desk.now.str) ?? .now).addingTimeInterval(-(m.seconds.double ?? 0)), style: .timer)
                        .font(.mono(13, medium: true)).foregroundStyle(Ion.danger).accessibilityLabel("Recording time")
                } else {
                    slow("Record a memo", "mic", "memo_start")
                }
            }
            if m.items.array.isEmpty { Help("Recordings are transcribed on this computer and kept here.") }
            Rows(m.items.array, first: 6) { memo in
                VStack(alignment: .leading, spacing: 2) {
                    Text(memo.title.str)
                    small(Self.day(memo.created.str) + " · " + (memo.duration.int > 0
                        ? Duration.seconds(memo.duration.int).formatted(.time(pattern: .minuteSecond)) : count(memo.word_count.int, "word")))
                }
                .frame(maxWidth: .infinity, alignment: .leading)
                ConfirmButton("Delete", question: "Delete this memo?", detail: "“\(memo.title.str)” cannot be brought back.") { act("memo_delete", id: memo.id.str) }
                    .buttonStyle(.ion).accessibilityLabel("Delete memo: \(memo.title.str)")
            }
        }
        .id("memos")
    }

    // MARK: health

    private var health: some View {
        let h = desk.health, get = { (metric: String) in h.last_night[metric].isNull ? h.today[metric] : h.last_night[metric] }
        let time: (JSON) -> String = { Self.hours($0.double ?? 0) }, plain: (JSON) -> String = { num($0) }
        let all: [(String, String, (JSON) -> String)] = [
            ("sleep_score", "sleep score", plain), ("sleep_minutes", "slept", time), ("resting_hr", "resting bpm", plain), ("steps", "steps today", plain),
            ("deep_minutes", "deep sleep", time), ("rem_minutes", "REM sleep", time), ("sleep_efficiency", "sleep efficiency", percent),
            ("hrv_ms", "HRV in ms", plain), ("vo2_max", "VO2 max", plain), ("recovery", "recovery", percent), ("active_minutes", "active minutes", plain),
            ("spo2", "blood oxygen", percent), ("stress", "stress", plain),
        ]
        let tiles = all.filter { !get($0.0).isNull }.map { Tile(value: $0.2(get($0.0).value), label: $0.1 + (get($0.0).estimated.bool ? ", est." : "")) }
        let live = h.sources.array.filter { $0.connected.bool && $0.kind != "manual" }.map(\.label.str)
        return Block("Health", aside: live.isEmpty ? "" : live.joined(separator: ", ") + (h.last_sync.string.map { " · " + Self.day($0) } ?? "")) {
            if tiles.isEmpty {
                Help("No health data yet. Connect a wearable, or tell Jarvis “I slept 7 hours”.")
                Button("Connections") { part = .connections }.buttonStyle(.ion)
            } else {
                Tiles(Array(tiles.prefix(4)))
                sleep(h.week.array)
                Fold("More readings") {
                    if tiles.count > 4 { Tiles(Array(tiles.dropFirst(4))) }
                    LazyVGrid(columns: [GridItem(.adaptive(minimum: 220), spacing: 20)], spacing: 16) {
                        Spark(title: "Recovery", unit: "%", week: h.week.array, metric: "recovery")
                        Spark(title: "HRV", unit: " ms", week: h.week.array, metric: "hrv_ms")
                        Spark(title: "Resting heart rate", unit: " bpm", week: h.week.array, metric: "resting_hr")
                        Spark(title: "Steps", unit: "", week: h.week.array, metric: "steps")
                    }
                }
                if (h.today.entries + h.last_night.entries).contains(where: { $0.value.estimated.bool }) {
                    Help("“est.” marks a figure Jarvis worked out from your other readings.")
                }
            }
        }
        .id("health")
    }

    @ViewBuilder private func sleep(_ week: [JSON]) -> some View {
        let nights = week.map { d in
            let deep = d.deep_minutes.double ?? 0, rem = d.rem_minutes.double ?? 0, light = d.light_minutes.double ?? 0
            let total = max(d.sleep_minutes.double ?? 0, deep + rem + light), day = Self.date(d.date.str)
            return Columns.Column(label: day?.formatted(.dateTime.weekday(.abbreviated)) ?? "",
                                  text: "\(Self.day(d.date.str)): " + (total == 0 ? "no data" : Self.hours(total) + (deep + rem + light > 0
                                      ? ", deep \(Self.hours(deep)), REM \(Self.hours(rem)), light \(Self.hours(light))" : "")),
                                  values: [(deep, Ion.ionDeep), (rem, Ion.ion), (light, Ion.bright), (total - deep - rem - light, Ion.faint)])
        }
        if nights.contains(where: { $0.total > 0 }) {
            Columns(title: "Sleep", columns: nights, height: 110,
                    legend: [("deep", Ion.ionDeep), ("REM", Ion.ion), ("light", Ion.bright), ("not split", Ion.faint)]
                        .enumerated().filter { i, _ in nights.contains { $0.values[i].0 > 0 } }.map(\.element))
        }
    }

    // MARK: traffic, widgets

    private var traffic: some View {
        let t = desk.traffic
        return Block("Traffic", aside: t.configured.bool ? "\(t.place.str) · \(Self.day(t.fetched_at.str))" : "") {
            if !t.configured.bool {
                Help(t.error.str.isEmpty ? "Live traffic needs a key from a map provider." : t.error.str)
                Help("Add the key in Settings under Keys. Connections lists the providers and the exact names.")
                HStack {
                    SettingsLink { Text("Settings") }
                    Button("Connections") { part = .connections }
                }
                .buttonStyle(.ion)
            } else {
                Tiles([
                    Tile(value: percent(t.congestion_pct), label: "slower than usual", color: (t.congestion_pct.double ?? 0) >= 40 ? Ion.danger : (t.congestion_pct.double ?? 0) >= 20 ? Ion.amber : Ion.text),
                    Tile(value: "\(t.incidents.int)", label: "incidents"),
                    Tile(value: "\(t.closures.int)", label: "closures", color: t.closures.int > 0 ? Ion.amber : Ion.text),
                    Tile(value: num(t.slowest.speed_kmh), label: t.slowest.isNull ? "slowest road" : "km/h · \(t.slowest.road.str)"),
                ])
                if let lat = t.center.array.first?.double, let lon = t.center.array.last?.double { mapButton("Open in Maps", lat, lon, t.place.str) }
                Rows(t.items.array, first: 4) { i in
                    VStack(alignment: .leading, spacing: 2) {
                        Text((i.road.str.isEmpty ? "" : "\(i.road.str): ") + i.description.str)
                        small(i.kind.str + (i.delay_min.int > 0 ? " · \(i.delay_min.int) min delay" : "") + (i.severity == "info" ? "" : " · \(i.severity.str)"),
                              i.severity == "warning" ? Ion.danger : i.severity == "caution" ? Ion.amber : Ion.dim)
                    }
                    .frame(maxWidth: .infinity, alignment: .leading)
                    if let lat = i.lat.double, let lon = i.lon.double {
                        IconButton("map", "Show in Maps: \(i.road.str.isEmpty ? i.kind.str : i.road.str)") { openMaps(lat, lon, i.road.str) }
                    }
                }
                if !t.roads.array.isEmpty {
                    Fold("Road by road") {
                        ForEach(Array(t.roads.array.prefix(8).enumerated()), id: \.offset) { _, r in
                            Meter(r.name.str, "\(num(r.speed_kmh)) km/h, \(percent(r.delay_pct)) slower", percent: r.delay_pct.double)
                        }
                    }
                }
                if !t.error.str.isEmpty { Help(t.error.str) }
            }
        }
        .id("traffic")
    }

    private func mapButton(_ title: String, _ lat: Double, _ lon: Double, _ name: String) -> some View {
        Button { openMaps(lat, lon, name) } label: { Label(title, systemImage: "map") }.buttonStyle(.ion)
    }

    private func openMaps(_ lat: Double, _ lon: Double, _ name: String) {
        if let url = Self.maps(lat, lon, name) { openURL(url) }
    }

    @ViewBuilder private var widgets: some View {
        if desk.widgets.array.isEmpty { Help("No widgets yet. Ask Jarvis to add a number, a chart or a list to your Desk.") }
        ForEach(Array(desk.widgets.array.enumerated()), id: \.offset) { _, w in
            let d = w.data, points = d.series.array.filter { $0.value.double != nil }
            Block(w.title.str, aside: d.isNull ? "" : (d.trend == "up" ? "▲ " : d.trend == "down" ? "▼ " : "") + Self.day(d.timestamp.str)) {
                if d.isNull { Help("Waiting for its first reading.") }
                if !d.value.isNull { Tile(value: Self.plain(d.value), label: d.label.str) }
                if w.type == "gauge", let v = d.value.double {
                    let top = w.config.max.double ?? 100
                    Meter(d.label.str.isEmpty ? w.title.str : d.label.str, "\(Self.plain(d.value)) of \(top.formatted())", percent: top > 0 ? v / top * 100 : nil)
                }
                if w.type == "list" {
                    Rows(d.series.array, first: 8) { p in
                        Text(Self.plain(p.label)).frame(maxWidth: .infinity, alignment: .leading)
                        small(Self.plain(p.value))
                    }
                } else if points.count > 1 {
                    Columns(title: "", columns: points.enumerated().map { i, p in
                        .init(label: "", text: "\(p.label.isNull ? "\(i + 1)" : Self.plain(p.label)): \(Self.plain(p.value))", values: [(p.value.double ?? 0, Ion.ion)])
                    })
                }
            }
        }
    }

    // MARK: words for values

    /// Reads "2026-12-25", "2026-12-25T09:00", with or without seconds and a time zone. No zone means local time.
    nonisolated static func date(_ iso: String) -> Date? {
        let f = DateFormatter()
        f.locale = Locale(identifier: "en_US_POSIX")
        let time = iso.count > 10 ? iso.dropFirst(11).prefix(5) : "00:00"
        let zone = iso.dropFirst(16).firstIndex { "Z+-".contains($0) }.map { String(iso[$0...]) } ?? ""
        f.dateFormat = "yyyy-MM-dd HH:mm" + (zone.isEmpty ? "" : "XXXXX")
        return f.date(from: "\(iso.prefix(10)) \(time)\(zone)")
    }

    /// "Today 09:00", "Tomorrow", "Mon 28 Dec 14:30". The time is left out when only a day was given.
    nonisolated static func day(_ iso: String) -> String {
        guard let d = date(iso) else { return iso }
        let c = Calendar.current
        let day = c.isDateInToday(d) ? "Today" : c.isDateInTomorrow(d) ? "Tomorrow" : c.isDateInYesterday(d) ? "Yesterday"
            : d.formatted(.dateTime.weekday(.abbreviated).day().month(.abbreviated))
        return iso.count > 10 ? "\(day) \(d.formatted(date: .omitted, time: .shortened))" : day
    }

    nonisolated static func hours(_ minutes: Double) -> String {
        let m = Int(minutes.rounded())
        return "\(m / 60)h \(String(format: "%02d", m % 60))"
    }

    nonisolated static func maps(_ lat: Double, _ lon: Double, _ name: String) -> URL? {
        var c = URLComponents(string: "maps://")
        c?.queryItems = [.init(name: "ll", value: "\(lat),\(lon)"), .init(name: "z", value: "13"), .init(name: "q", value: name.isEmpty ? "Traffic" : name)]
        return c?.url
    }

    nonisolated static func plain(_ v: JSON) -> String { v.string ?? v.double?.formatted() ?? "" }
}

// MARK: connections

/// What is connected, what each missing piece needs, and the phone on the home network.
private struct ConnectionsPart: View {
    @Environment(Store.self) private var store
    @State private var choosing = false
    @State private var problem = ""
    /// Shown once: the core never sends it again, and any later update would wipe it from the store.
    @State private var token = JSON.null
    @State private var codeEnds = Date.now

    private var c: JSON { store.connections }

    var body: some View {
        VStack(alignment: .leading, spacing: 24) {
            if c.isNull {
                Help("Checking what is connected…")
            } else {
                phone
                Block("Services") {
                    group("Wearables and health", c.health.array.map { s in
                        Service(s, on: s.connected.bool, tag: s.region_note.str.isEmpty ? s.kind.str : s.region_note.str,
                                note: s.needs.str + (s.verified.bool || s.kind != "live" ? "" : Self.unproven))
                    }) {
                        HStack {
                            Button("Import an export…") { choosing = true }
                                .help("A file or folder from Samsung Health, Apple Health, Fitbit, or a CSV file")
                            Button("Sync now") { store.send("health.action", ["action": "sync"]) }
                        }
                        .buttonStyle(.ion)
                        if !problem.isEmpty { Text(problem).font(.callout).foregroundStyle(Ion.danger) }
                    }
                    group("Maps and traffic", c.maps.array.map { m in
                        let names = m.key_names.strings.isEmpty ? [m.key_name.string].compactMap(\.self) : m.key_names.strings
                        return Service(m, on: m.configured.bool, tag: m.recommended.bool ? "suggested here" : "", note: Self.note(names, m.key_help.str, m))
                    })
                    providers("Weather, air quality and alerts", c.providers.weather)
                    providers("News services", c.providers.news)
                    providers("Phone-call services", c.providers.calls)
                    group("Message channels", c.channels.array.map { Service($0, on: $0.configured.bool, tag: $0.kind.str, note: $0.needs.str) })
                    group("Calendars", [Service(name: count(c.calendar.feeds.int, "calendar feed"), on: c.calendar.feeds.int > 0,
                                                note: c.calendar.errors.strings.first ?? c.calendar.needs.str, failed: !c.calendar.errors.array.isEmpty)])
                    HStack {
                        Help("Keys are added in Settings under Keys.")
                        SettingsLink { Text("Settings") }.buttonStyle(.link).foregroundStyle(Ion.ion)
                    }
                }
            }
        }
        .id("connections")
        .task(id: store.online) { store.send("connections.get") }
        .task(id: c.phone.pairing.code.str) {
            guard c.phone.pairing.active.bool else { return }
            try? await Task.sleep(for: .seconds((c.phone.pairing.expires_in.double ?? 0) + 1))
            if !Task.isCancelled { store.send("connections.get") }  // the code has run out
        }
        .onChange(of: c, initial: true) { codeEnds = .now.addingTimeInterval(c.phone.pairing.expires_in.double ?? 0) }
        .onChange(of: c.push_token) { if !c.push_token.isNull { token = c.push_token } }
        .fileImporter(isPresented: $choosing, allowedContentTypes: [.item, .folder]) { result in
            guard case .success(let url) = result else { return }
            problem = url.path.count > 1000 ? "The path is too long. Move the file somewhere shorter." : ""
            if problem.isEmpty, !store.send("health.action", ["action": "import", "path": .string(url.path)]) { problem = "Jarvis is not connected. Try again in a moment." }
        }
    }

    // MARK: phone

    private func act(_ action: String, id: String = "") { store.send("phone.action", ["action": .string(action), "id": .string(id)]) }

    private var phone: some View {
        let p = c.phone, on = p.enabled.bool, pairing = p.pairing.active.bool
        return Block("Phone on your Wi-Fi", aside: on ? "on" : "off") {
            Help("When on, Jarvis also answers on your home network, so a paired phone can open a small Desk. The connection is not encrypted. Use it only on a network you trust.")
            HStack {
                Button(on ? "Turn off" : "Turn on") { act(on ? "disable" : "enable") }.buttonStyle(.ion)
                if on { Button(pairing ? "Cancel pairing" : "Pair a phone") { act(pairing ? "cancel_pairing" : "pair") }.buttonStyle(.ion(pairing ? .plain : .primary)) }
            }
            if on, let url = p.url.string, !url.isEmpty {
                HStack(spacing: 6) { Text("Open"); Text(url).font(.mono(13)).textSelection(.enabled); Text("on the phone.") }.font(.system(size: 13))
            }
            if pairing, let code = p.pairing.code.string {
                HStack(alignment: .firstTextBaseline, spacing: 12) {
                    Text(code).font(.display(30)).tracking(4).foregroundStyle(Ion.bright).textSelection(.enabled)
                        .accessibilityLabel("Pairing code \(code.map(String.init).joined(separator: " "))")
                    if codeEnds > .now { Text("valid for \(Text(timerInterval: .now...codeEnds, countsDown: true))").font(.mono(12)).foregroundStyle(Ion.dim) }
                }
                .panel()
            }
            if !p.error.str.isEmpty { Text(p.error.str).font(.callout).foregroundStyle(Ion.danger) }
            Rows(p.devices.array, first: 8) { d in
                Text(d.name.str).frame(maxWidth: .infinity, alignment: .leading)
                small("paired \(DeskView.day(d.paired_at.str))")
                ConfirmButton("Unpair", question: "Unpair \(d.name.str)?", detail: "It loses access at once. You can pair it again with a new code.") { act("revoke", id: d.id.str) }
                    .buttonStyle(.ion).accessibilityLabel("Unpair \(d.name.str)")
            }
            if !token.isNull { tokenPanel }
            if on {
                Fold("Send watch and health data from the phone") {
                    Help("For a Galaxy Watch: Samsung Health passes its data to Health Connect on the phone, then an automation app posts it here. That app needs a token, which can only add health readings.")
                    Button("Create a health token") { act("push_token") }.buttonStyle(.ion)
                    Text(c.health_push_help.str).font(.mono(11)).foregroundStyle(Ion.dim).textSelection(.enabled).fixedSize(horizontal: false, vertical: true)
                }
            }
        }
    }

    private var tokenPanel: some View {
        VStack(alignment: .leading, spacing: 8) {
            Text("Copy this token now. It is not shown again.").font(.system(size: 13, weight: .semibold))
            Text(token.token.str).font(.mono(12)).textSelection(.enabled).fixedSize(horizontal: false, vertical: true)
            if !token.url.str.isEmpty { small("Post to \(token.url.str)").textSelection(.enabled) }
            HStack {
                Button("Copy token") { copy(token.token.str) }.buttonStyle(.ion(.primary))
                if !token.url.str.isEmpty { Button("Copy address") { copy(token.url.str) }.buttonStyle(.ion) }
                Button("Done") { token = .null }.buttonStyle(.ion)
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .panel(edge: Ion.amber)
    }

    // MARK: services

    private struct Service {
        let name: String, on: Bool
        var tag = "", note = "", failed = false
        init(name: String, on: Bool, note: String, failed: Bool) { self.name = name; self.on = on; self.note = note; self.failed = failed }
        /// An error says more than the general advice, so it takes its place.
        init(_ row: JSON, on: Bool, tag: String, note: String) {
            name = row.label.str; self.on = on; self.tag = tag; failed = !row.error.str.isEmpty
            self.note = failed ? row.error.str : note
        }
    }

    private static let unproven = " Not yet confirmed against the live service."

    private static func note(_ keys: [String], _ help: String, _ row: JSON) -> String {
        (keys.isEmpty ? "" : "Key name\(keys.count > 1 ? "s" : ""): \(keys.joined(separator: ", ")). ") + help
            + (row.note.str.isEmpty ? "" : " \(row.note.str)") + (row.verified.bool || keys.isEmpty ? "" : unproven)
    }

    private func providers(_ title: String, _ list: JSON) -> some View {
        group(title, list.array.map { p in
            Service(p, on: p.configured.bool, tag: p.kind.string.flatMap { $0.isEmpty ? nil : $0 } ?? (p.regions.strings.contains(c.country.str) ? "local" : ""),
                    note: Self.note(p.keys.strings, p.help.str, p))
        })
    }

    @ViewBuilder private func group(_ title: String, _ rows: [Service], @ViewBuilder extra: () -> some View = { EmptyView() }) -> some View {
        if !rows.isEmpty { Fold("\(title) · \(rows.count { $0.on }) of \(rows.count) connected") {
            extra()
            ForEach(Array(rows.enumerated()), id: \.offset) { _, s in
                VStack(alignment: .leading, spacing: 3) {
                    HStack(spacing: 8) {
                        Image(systemName: s.on ? "checkmark.square.fill" : "square").foregroundStyle(s.on ? Ion.ok : Ion.faint).accessibilityHidden(true)
                        Text(s.name).font(.system(size: 13, weight: .medium))
                        if !s.tag.isEmpty { small(s.tag) }
                        Spacer()
                        small(s.on ? "connected" : "not connected", s.on ? Ion.ok : Ion.dim)
                    }
                    if !s.note.isEmpty {
                        Text(s.note).font(.callout).foregroundStyle(s.failed ? Ion.amber : Ion.dim).textSelection(.enabled).fixedSize(horizontal: false, vertical: true)
                    }
                }
                .padding(.vertical, 5)
                .accessibilityElement(children: .combine)
            }
        } }
    }
}

// MARK: small parts

private func small(_ text: String, _ color: Color = Ion.dim) -> Text { Text(text).font(.mono(11)).foregroundStyle(color) }

private func count(_ n: Int, _ one: String, _ many: String? = nil) -> String { "\(n) \(n == 1 ? one : many ?? one + "s")" }

private struct IconButton: View {
    let symbol: String, title: String, action: () -> Void
    @State private var over = false
    init(_ symbol: String, _ title: String, action: @escaping () -> Void) { self.symbol = symbol; self.title = title; self.action = action }
    var body: some View {
        Button(action: action) {
            Image(systemName: symbol).font(.system(size: 13)).foregroundStyle(over ? Ion.bright : Ion.dim).frame(width: 26, height: 26).contentShape(.rect)
        }
        .buttonStyle(.plain).onHover { over = $0 }.help(title).accessibilityLabel(title)
    }
}

/// The to-do field. It keeps what was typed when the core is not there to take it.
private struct AddField: View {
    let add: (String) -> Bool
    @State private var text = ""
    private var clean: String { String(text.trimmingCharacters(in: .whitespacesAndNewlines).prefix(300)) }
    var body: some View {
        HStack(spacing: 8) {
            TextField("New to-do", text: $text, prompt: Text("Add a to-do, for example: Call the bank @ tomorrow 9am").foregroundStyle(Ion.faint))
                .ionField().onSubmit(submit)
            Button("Add", action: submit).buttonStyle(.ion).disabled(clean.isEmpty)
        }
    }
    private func submit() { if !clean.isEmpty, add(clean) { text = "" } }
}

/// Details that stay closed until asked for. The whole line opens them, not only the arrow.
private struct Fold<Content: View>: View {
    let title: String
    @ViewBuilder let content: Content
    @State private var open = false
    init(_ title: String, @ViewBuilder content: () -> Content) { self.title = title; self.content = content() }
    var body: some View {
        DisclosureGroup(isExpanded: $open) {
            VStack(alignment: .leading, spacing: 14) { content }.frame(maxWidth: .infinity, alignment: .leading).padding(.vertical, 8)
        } label: {
            Text(title).font(.mono(12)).foregroundStyle(Ion.dim).frame(maxWidth: .infinity, alignment: .leading)
                .contentShape(.rect).onTapGesture { open.toggle() }
        }
    }
}

/// A list with thin lines: the first few, and the rest behind a click.
private struct Rows<Row: View>: View {
    let items: [JSON], first: Int
    @ViewBuilder let row: (JSON) -> Row
    init(_ items: [JSON], first: Int, @ViewBuilder row: @escaping (JSON) -> Row) { self.items = items; self.first = first; self.row = row }
    var body: some View {
        if !items.isEmpty { list(items.prefix(first)) }
        if items.count > first { Fold("\(items.count - first) more") { list(items.dropFirst(first)) } }
    }
    private func list(_ part: ArraySlice<JSON>) -> some View {
        // By id, so that an open question ("Delete this memo?") stays with its own row when the list changes.
        VStack(spacing: 0) {
            ForEach(Array(part.enumerated()).map { (id: $1.id.string ?? "\($0)", item: $1) }, id: \.id) { entry in
                HStack(alignment: .firstTextBaseline, spacing: 10) { row(entry.item) }
                    .font(.system(size: 14)).padding(.vertical, 6).frame(maxWidth: .infinity, alignment: .leading)
                    .overlay(alignment: .bottom) { Rectangle().fill(Ion.line).frame(height: 1) }
            }
        }
    }
}

private struct Tile: View {
    let value: String, label: String
    var color = Ion.text
    var body: some View {
        VStack(alignment: .leading, spacing: 2) {
            Text(value).font(.display(24)).foregroundStyle(color).lineLimit(1).minimumScaleFactor(0.6)
            small(label).lineLimit(2)
        }
        .accessibilityElement(children: .combine)
    }
}

private struct Tiles: View {
    let tiles: [Tile]
    init(_ tiles: [Tile]) { self.tiles = tiles }
    var body: some View {
        LazyVGrid(columns: [GridItem(.adaptive(minimum: 120), spacing: 16, alignment: .topLeading)], alignment: .leading, spacing: 16) {
            ForEach(Array(tiles.enumerated()), id: \.offset) { $1 }
        }
    }
}

/// Upright bars. Pointing at one tells its value.
private struct Columns: View {
    struct Column {
        let label: String, text: String, values: [(Double, Color)]
        var total: Double { values.reduce(0) { $0 + max($1.0, 0) } }
    }
    let title: String, columns: [Column]
    var height: CGFloat = 64
    var legend: [(String, Color)] = []
    var body: some View {
        let peak = max(columns.map(\.total).max() ?? 0, 0.001)
        VStack(alignment: .leading, spacing: 8) {
            HStack(spacing: 12) {
                if !title.isEmpty { small(title, Ion.bright) }
                ForEach(legend, id: \.0) { name, color in
                    HStack(spacing: 5) { Rectangle().fill(color).frame(width: 8, height: 8); small(name) }
                }
            }
            HStack(alignment: .bottom, spacing: 3) {
                ForEach(Array(columns.enumerated()), id: \.offset) { _, c in
                    VStack(spacing: 4) {
                        VStack(spacing: 2) {
                            Spacer(minLength: 0)
                            ForEach(Array(c.values.enumerated().reversed()), id: \.offset) { _, v in
                                if v.0 > 0 { Rectangle().fill(v.1).frame(height: max(v.0 / peak * (height - 6), 2)) }
                            }
                        }
                        .frame(height: height)
                        if !c.label.isEmpty { small(c.label) }
                    }
                    .frame(maxWidth: 48).contentShape(.rect).help(c.text)
                    .accessibilityElement(children: .ignore).accessibilityLabel(c.text)
                }
            }
        }
    }
}

/// Lying bars, each with its name and number.
private struct Bars: View {
    let title: String, items: [(String, Double)]
    var body: some View {
        let peak = max(items.map(\.1).max() ?? 0, 1)
        if !items.isEmpty {
            VStack(alignment: .leading, spacing: 6) {
                small(title, Ion.bright)
                ForEach(Array(items.enumerated()), id: \.offset) { _, item in
                    HStack(spacing: 10) {
                        small(item.0).lineLimit(1).frame(width: 130, alignment: .leading)
                        GeometryReader { g in Rectangle().fill(Ion.ion).frame(width: g.size.width * item.1 / peak) }.frame(height: 6)
                        small(item.1.formatted(), Ion.text).frame(width: 34, alignment: .trailing)
                    }
                    .accessibilityElement(children: .ignore).accessibilityLabel("\(item.0): \(item.1.formatted())")
                }
            }
        }
    }
}

/// One reading over the week as a thin line, with its latest value.
private struct Spark: View {
    let title: String, unit: String, week: [JSON], metric: String
    var body: some View {
        let points = week.enumerated().compactMap { i, d in d[metric].double.map { (day: i, value: $0, name: DeskView.day(d.date.str)) } }
        if let last = points.last, points.count > 1 {
            let low = points.map(\.value).min() ?? 0, high = points.map(\.value).max() ?? 1, room = max((high - low) * 0.15, 0.5)
            let all = points.map { "\($0.name) \(text($0.value))" }.joined(separator: ", ")
            VStack(alignment: .leading, spacing: 4) {
                HStack { small(title); Spacer(); small(text(last.value) + unit, Ion.text) }
                Chart(points, id: \.day) { p in
                    LineMark(x: .value("Day", p.day), y: .value(title, p.value)).foregroundStyle(Ion.ion).lineStyle(.init(lineWidth: 2))
                    if p.day == last.day { PointMark(x: .value("Day", p.day), y: .value(title, p.value)).foregroundStyle(Ion.bright) }
                }
                .chartXScale(range: .plotDimension(padding: 6)).chartXAxis(.hidden).chartYAxis(.hidden).chartYScale(domain: (low - room)...(high + room)).frame(height: 52)
            }
            .help(all).accessibilityElement(children: .ignore).accessibilityLabel(title).accessibilityValue(all)
        }
    }
    private func text(_ v: Double) -> String { v.formatted(.number.precision(.fractionLength(0...1))) }
}
