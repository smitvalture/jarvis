import SwiftUI

/// The cards of the current request, held by thin lines that start at the globe's ring. At most three: the first and the
/// third on the right, the second on the left. A narrow window has room for the first one only.
struct Callouts: View {
    @Environment(Store.self) private var store
    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    /// The middle of the globe and the radius of its main ring, in this view.
    let center: CGPoint, ring: CGFloat

    static let width: CGFloat = 236

    var body: some View {
        GeometryReader { room in
            let reach = ring * 1.34, right = room.size.width - center.x - reach - 20, left = center.x - reach - 84
            let both = left >= 200, kinds = Array(store.panels.prefix(both ? 3 : 1))
            let sides = [kinds.enumerated().filter { !both || $0.offset != 1 }.map(\.element), kinds.enumerated().filter { both && $0.offset == 1 }.map(\.element)]
            ZStack {
                column(sides[0], width: min(max(right, 180), Self.width))
                    .position(x: room.size.width - max(right - min(right, Self.width), 0) * 0.5 - 20 - min(max(right, 180), Self.width) / 2, y: center.y)
                column(sides[1], width: min(max(left, 180), Self.width))
                    .position(x: 84 + max(left - Self.width, 0) * 0.5 + min(max(left, 180), Self.width) / 2, y: center.y)
            }
            .glassGroup()
            .backgroundPreferenceValue(CardFrames.self) { frames in
                GeometryReader { g in
                    ForEach(kinds, id: \.self) { kind in
                        if let card = frames[kind] { Leader(card: g[card], center: center, ring: ring).id(kind) }
                    }
                }
            }
        }
    }

    private func column(_ kinds: [String], width: CGFloat) -> some View {
        VStack(alignment: .leading, spacing: 18) {
            ForEach(kinds, id: \.self) { kind in
                Callout(kind: kind)
                    .padding(16).frame(width: width, alignment: .leading)
                    .glassy(.rect(cornerRadius: 20))
                    .anchorPreference(key: CardFrames.self, value: .bounds) { [kind: $0] }
                    .transition(reduceMotion ? .opacity : .scale(scale: 0.6).combined(with: .opacity))
            }
        }
    }
}

private struct CardFrames: PreferenceKey {
    static let defaultValue: [String: Anchor<CGRect>] = [:]
    static func reduce(value: inout [String: Anchor<CGRect>], nextValue: () -> [String: Anchor<CGRect>]) { value.merge(nextValue()) { $1 } }
}

/// The line from the ring to a card: out at an angle, then level into the card's edge. It draws itself when the card appears.
private struct Leader: View {
    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    let card: CGRect, center: CGPoint, ring: CGFloat
    @State private var drawn = 0.0

    var body: some View {
        let right = card.midX > center.x, way: CGFloat = right ? 1 : -1
        let end = CGPoint(x: right ? card.minX : card.maxX, y: min(max(card.midY, card.minY + 24), card.maxY - 24))
        let bend = CGPoint(x: end.x - 22 * way, y: end.y)
        // Leave the ring above or below the middle, so the line has an angle even for a card at the same height.
        let angle = min(max(atan2(end.y - center.y, abs(end.x - center.x)), -0.9), 0.9) - (abs(end.y - center.y) < 40 ? 0.42 : 0)
        let start = CGPoint(x: center.x + cos(angle) * ring * 1.05 * way, y: center.y + sin(angle) * ring * 1.05)
        ZStack {
            Path { $0.move(to: start); $0.addLine(to: bend); $0.addLine(to: end) }
                .trim(from: 0, to: drawn).stroke(Ion.bright.opacity(0.75), lineWidth: 1)
            Path { $0.move(to: CGPoint(x: end.x, y: end.y - 9)); $0.addLine(to: CGPoint(x: end.x, y: end.y + 9)) }
                .stroke(Ion.gold, style: StrokeStyle(lineWidth: 2, lineCap: .round)).opacity(drawn)
            Circle().fill(Ion.gold).frame(width: 6, height: 6).shadow(color: Ion.gold, radius: 5).position(start)
        }
        .accessibilityHidden(true)
        .onAppear { withAnimation(reduceMotion ? nil : .easeOut(duration: 0.35)) { drawn = 1 } }
    }
}

struct ActionRow: View {
    let action: Store.Action
    @State private var open = false

    private var icon: (String, Color, String) {
        switch action.status {
        case "running": ("circle.dotted", Ion.ion, "Running")
        case "waiting": ("exclamationmark.shield", Ion.amber, "Waiting for your answer")
        case "ok": ("checkmark", Ion.ok, "Done")
        case "denied": ("hand.raised", Ion.amber, "You said no")
        case "refused": ("nosign", Ion.danger, "Not allowed")
        case "cancelled": ("xmark", Ion.dim, "Stopped")
        default: ("exclamationmark.triangle", Ion.danger, "Failed")
        }
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            Button { open.toggle() } label: {
                HStack(alignment: .firstTextBaseline, spacing: 8) {
                    Image(systemName: icon.0).font(.system(size: 11, weight: .semibold)).foregroundStyle(icon.1).frame(width: 14)
                    Text(action.summary).font(.system(size: 13)).lineLimit(open ? nil : 2).multilineTextAlignment(.leading)
                    Spacer(minLength: 0)
                }
                .contentShape(.rect)
            }
            .buttonStyle(.plain).help(icon.2).accessibilityValue(icon.2).accessibilityHint(open ? "Hides the details" : "Shows the details")
            if let error = action.error, !error.isEmpty { Text(error).font(.system(size: 12)).foregroundStyle(Ion.danger).padding(.leading, 22) }
            if open {
                Text("\(action.tool) \(action.args.encoded(pretty: true))").font(.mono(11)).foregroundStyle(Ion.dim).textSelection(.enabled).padding(.leading, 22)
            }
        }
    }
}

/// What one card says: a label, one big value, and a line or two. The core names the card (PANELS in orchestrator.py).
private struct Callout: View {
    @Environment(Store.self) private var store
    let kind: String

    var body: some View {
        let t = store.telemetry, desk = store.desk
        VStack(alignment: .leading, spacing: 9) {
            switch kind {
            case "load":
                title("This Mac")
                big(num(t.cpu_percent), "%", "processor")
                Meter("Memory", "\(num(t.ram_used_gb, 1)) of \(num(t.ram_total_gb)) GB", percent: t.ram_percent.double)
                ForEach(Array(t.disks.array.prefix(1).enumerated()), id: \.offset) { _, d in
                    Meter("Startup disk", "\(num(d.free_gb)) GB free", percent: d.percent.double)
                }
                if !t.battery.isNull { line("Battery", percent(t.battery.percent) + (t.battery.plugged.bool ? ", charging" : "")) }
            case "processes":
                title("Uses the most memory")
                ForEach(Array(t.top.array.prefix(5).enumerated()), id: \.offset) { _, p in
                    line(p.name.str, "\(num(.number((p.mem_mb.double ?? 0) / 1024), 1)) GB")
                }
            case "network":
                let ping = store.actions.last { $0.tool == "ping_check" && $0.status == "ok" }?.result ?? .null
                title("Network")
                if let ms = ping.ping_ms.double {
                    big(num(.number(ms)), "ms", ping.lost_of_4.int > 0 ? "\(ping.lost_of_4.int) of 4 lost" : "ping", hot: ms > 80 || ping.lost_of_4.int > 0)
                }
                line("Coming in", rate(t.net_down_kbps)); line("Going out", rate(t.net_up_kbps))
            case "weather":
                let now = store.weather.current, today = store.weather.daily.array.first ?? .null
                title(store.weather.place.name.string ?? "Weather")
                if store.weather.isNull { waiting } else {
                    big(num(now.temperature) + "°", "", now.condition.str)
                    line("High and low", "\(num(today.high))° / \(num(today.low))°")
                    line("Rain", percent(today.precip_chance))
                }
            case "todos":
                list("To do", desk.todos.items, empty: "Nothing to do.") { ($0.title.str, $0.state.string == "overdue" ? "overdue" : $0.state.string == "today" ? "today" : "") }
            case "agenda":
                list("Next 36 hours", desk.agenda, empty: "Nothing in the next 36 hours.") { ($0.title.str, DeskView.day($0.all_day.bool ? String($0.time.str.prefix(10)) : $0.time.str)) }
            case "inbox":
                list("Messages", desk.inbox.latest, empty: "No messages.") { ($0.subject.str.isEmpty ? $0.preview.str : $0.subject.str, $0.sender.str) }
            case "news":
                list("News", desk.news.items, empty: "No news.") { ($0.title.str, $0.source.str) }
            default: EmptyView()
            }
        }
        .foregroundStyle(Ion.text)
    }

    private func title(_ text: String) -> some View {
        Text(text.uppercased()).font(.mono(10, medium: true)).tracking(2).foregroundStyle(Ion.gold).lineLimit(1)
            .accessibilityLabel(text).accessibilityAddTraits(.isHeader)
    }

    private func big(_ value: String, _ unit: String, _ note: String, hot: Bool = false) -> some View {
        HStack(alignment: .firstTextBaseline, spacing: 5) {
            Text(value).font(.display(36)).contentTransition(.numericText()).foregroundStyle(hot ? Ion.amber : .white)
            Text(unit).font(.display(17)).foregroundStyle(Ion.bright)
            Text(note).font(.system(size: 12)).foregroundStyle(Ion.dim).lineLimit(2).padding(.leading, 3)
        }
        .animation(.snappy, value: value)
        .accessibilityElement(children: .combine)
    }

    private var waiting: some View { Text("Loading…").font(.system(size: 13)).foregroundStyle(Ion.dim) }

    private func line(_ label: String, _ value: String) -> some View {
        HStack {
            Text(label).font(.system(size: 12)).foregroundStyle(Ion.dim).lineLimit(1)
            Spacer()
            Text(value).font(.mono(12, medium: true)).fixedSize()
        }
        .accessibilityElement(children: .combine)
    }

    @ViewBuilder private func list(_ name: String, _ items: JSON, empty: String, _ parts: @escaping (JSON) -> (String, String)) -> some View {
        title(name)
        if store.desk.isNull { waiting } else if items.array.isEmpty { Text(empty).font(.system(size: 13)).foregroundStyle(Ion.dim) }
        ForEach(Array(items.array.prefix(4).enumerated()), id: \.offset) { _, item in
            let (text, note) = parts(item)
            VStack(alignment: .leading, spacing: 1) {
                Text(text).font(.system(size: 13)).lineLimit(2)
                if !note.isEmpty { Text(note).font(.mono(11)).foregroundStyle(note == "overdue" ? Ion.amber : Ion.dim).lineLimit(1) }
            }
            .accessibilityElement(children: .combine)
        }
        if items.array.count > 4 { Text("and \(items.array.count - 4) more").font(.mono(11)).foregroundStyle(Ion.dim) }
    }

    private func rate(_ v: JSON) -> String {
        guard let k = v.double else { return "–" }
        return k >= 1000 ? String(format: "%.1f Mb/s", k / 1000) : "\(Int(k)) kb/s"
    }
}
