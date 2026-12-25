import SwiftUI

/// Every action Jarvis tried, who decided, and what happened. Read only.
struct AuditView: View {
    @Environment(Store.self) private var store
    @State private var tool = ""
    @State private var tier: Int?
    @State private var asked: Int?  // the entry the last request for older ones started from

    private struct Filter: Equatable { let online: Bool, tool: String, tier: Int? }

    var body: some View {
        let log = store.audit
        ScreenPage("Audit") {
            TextField("Tool", text: $tool, prompt: Text("Filter by tool")).ionField().frame(width: 170)
            Menu(Self.level(tier)) {
                Picker("Level", selection: $tier) {
                    ForEach([nil, 1, 2, 3], id: \.self) { Text(Self.level($0)).tag($0) }
                }
                .pickerStyle(.inline).labelsHidden()
            }
            .menuStyle(.button).buttonStyle(.ion).fixedSize().accessibilityLabel("Level").accessibilityValue(Self.level(tier))
            Button { query() } label: { Image(systemName: "arrow.clockwise") }
                .buttonStyle(.ion).disabled(!store.online).help("Refresh").accessibilityLabel("Refresh")
        } content: {
            Help("Everything Jarvis tried to do and who allowed it. Entries cannot be edited or removed.")
            if !log.loaded {
                Text(store.online ? "Loading…" : "Not connected.").foregroundStyle(Ion.dim)
            } else if log.items.isEmpty {
                Text(tool.isEmpty && tier == nil ? "Nothing recorded yet." : "No entries match this filter.").foregroundStyle(Ion.dim)
            } else {
                LazyVStack(alignment: .leading, spacing: 0) {
                    ForEach(log.items, id: \.id.int) { AuditRow(entry: $0) }
                }
                if log.more, let last = log.items.last?.id.int {
                    Button(asked == last ? "Loading…" : "Load older entries") { query(before: last) }
                        .buttonStyle(.ion).disabled(!store.online || asked == last)
                }
            }
        }
        .task(id: Filter(online: store.online, tool: tool, tier: tier)) {
            try? await Task.sleep(for: .milliseconds(250))  // wait until the typing stops
            if !Task.isCancelled { query() }
        }
    }

    private static func level(_ tier: Int?) -> String {
        tier.map { $0 == 3 ? TierBadge.names[3] : TierBadge.names[$0] + " and up" } ?? "All levels"
    }

    private func query(before: Int? = nil) {
        let name = String(tool.trimmingCharacters(in: .whitespaces).prefix(64))
        let sent = store.send("audit.query", ["before_id": before.map { .number(Double($0)) } ?? .null, "tool": name.isEmpty ? .null : .string(name),
                                              "min_tier": tier.map { .number(Double($0)) } ?? .null, "limit": 50])
        asked = sent ? before : nil
    }
}

private struct AuditRow: View {
    let entry: JSON

    var body: some View {
        let status = entry.status.str
        DisclosureGroup {
            VStack(alignment: .leading, spacing: 6) {
                Text(verbatim: "Decision: \(entry.decision.str), by \(entry.decided_by.str)").font(.callout)
                if let error = entry.error.string, !error.isEmpty { Text(error).font(.callout).foregroundStyle(Ion.danger) }
                Text(entry.args.encoded(pretty: true)).font(.mono(12)).foregroundStyle(Ion.dim)
            }
            .textSelection(.enabled).fixedSize(horizontal: false, vertical: true)
        } label: {
            HStack(spacing: 12) {
                Text(localTime(entry.ts.str)).font(.mono(11)).foregroundStyle(Ion.dim).fixedSize()
                Text(entry.tool.str).font(.mono(13)).lineLimit(1)
                TierBadge(tier: entry.tier.int).fixedSize()
                Spacer(minLength: 0)
                Text(status == "ok" ? "ok, \(num(entry.duration_ms)) ms" : status).font(.mono(11)).fixedSize()
                    .foregroundStyle(status == "ok" ? Ion.dim : ["denied", "cancelled"].contains(status) ? Ion.amber : Ion.danger)
            }
        }
        .disclosureGroupStyle(RowDisclosure())
        .padding(.vertical, 9)
        .overlay(alignment: .bottom) { Rectangle().fill(Ion.line).frame(height: 1) }
    }
}

/// The core stores times in UTC with milliseconds; people read their own time.
func localTime(_ iso: String) -> String {
    (try? Date(iso, strategy: Date.ISO8601FormatStyle(includingFractionalSeconds: true)))?.formatted(date: .abbreviated, time: .standard) ?? iso
}

/// A disclosure that opens by a click anywhere on its label, not only on the small arrow.
struct RowDisclosure: DisclosureGroupStyle {
    func makeBody(configuration: Configuration) -> some View {
        VStack(alignment: .leading, spacing: 10) {
            Button { configuration.isExpanded.toggle() } label: {
                HStack(spacing: 8) {
                    Image(systemName: configuration.isExpanded ? "chevron.down" : "chevron.right")
                        .font(.caption2).foregroundStyle(Ion.faint).frame(width: 10).accessibilityHidden(true)
                    configuration.label
                }
                .contentShape(.rect)
            }
            .buttonStyle(.plain)
            .accessibilityValue(configuration.isExpanded ? "Open" : "Closed")
            if configuration.isExpanded { configuration.content.padding(.leading, 18) }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
    }
}
