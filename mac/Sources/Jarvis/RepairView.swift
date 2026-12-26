import SwiftUI

/// Faults Jarvis noticed in itself. Code changes only when the user clicks Apply on a repair they can read here.
struct RepairView: View {
    @Environment(Store.self) private var store

    var body: some View {
        let faults = store.selfheal.faults.array.filter { $0.status.string != "dismissed" }
        let recoveries = store.selfheal.repairs.array
        ScreenPage("Repair") {
            Button("Refresh", systemImage: "arrow.clockwise") { store.send("selfheal.action", ["action": "list"]) }.disabled(!store.online).help("Refresh")
        } content: {
            Toggle("Look for the cause by itself", isOn: Binding(
                get: { store.settings.background.self_repair.bool },
                set: { store.patch(["background": ["self_repair": .bool($0)]]) }))
            Help("When something breaks, Jarvis finds the cause, prepares a repair, and asks you. When you click Apply, it is tried on a copy and then put in. Nothing of it runs before that. Services that stop are started again by themselves.")
            if faults.isEmpty {
                Text("No faults. Jarvis is healthy.").foregroundStyle(Ion.dim)
            } else {
                ForEach(faults, id: \.id.str) { FaultCard(fault: $0) }
            }
            if !recoveries.isEmpty {
                DisclosureGroup {
                    VStack(alignment: .leading, spacing: 8) {
                        ForEach(Array(recoveries.enumerated()), id: \.offset) { _, r in
                            HStack(alignment: .firstTextBaseline, spacing: 12) {
                                Text(r.at.str.replacingOccurrences(of: "T", with: " ")).font(.mono(11)).foregroundStyle(Ion.dim).fixedSize()
                                Text(verbatim: "\(r.what.str): \(r.detail.str)").font(.callout).foregroundStyle(r.ok.bool ? Ion.text : Ion.amber)
                                    .fixedSize(horizontal: false, vertical: true)
                            }
                        }
                    }
                } label: { BlockTitle("Restarted by itself", aside: String(recoveries.count)) }
                .wholeLine()
            }
        }
        .task(id: store.online) { store.send("selfheal.action", ["action": "list"]) }
    }
}

private struct FaultCard: View {
    @Environment(Store.self) private var store
    let fault: JSON

    private static let names = ["open": "Open", "diagnosing": "Finding the cause…", "checking": "Testing the repair…", "proposed": "Repair ready",
                                "applied": "Repair applied", "rolled_back": "Rolled back"]

    var body: some View {
        let status = fault.status.str
        let busy = status == "diagnosing" || status == "checking"
        VStack(alignment: .leading, spacing: 10) {
            HStack(spacing: 10) {
                Text(fault.kind.str).font(.headline)
                Spacer()
                if busy { ProgressView().controlSize(.small) }
                Text(Self.names[status] ?? status).font(.mono(11, medium: true))
                    .foregroundStyle(["proposed", "applied"].contains(status) ? Ion.ok : busy ? Ion.ion : Ion.dim)
            }
            Text(fault.message.str).textSelection(.enabled)
            if !fault.diagnosis.str.isEmpty { Text(verbatim: "Cause: \(fault.diagnosis.str)").textSelection(.enabled) }
            if !fault.note.str.isEmpty { Text(fault.note.str).font(.callout).foregroundStyle(status == "applied" ? Ion.ok : Ion.amber) }
            if status == "proposed" {
                if !fault.check.str.isEmpty { Text(fault.check.str).font(.callout).foregroundStyle(Ion.ok) }
                ScrollView(.horizontal) {
                    Text(Self.colored(fault.diff.str)).font(.mono(12)).textSelection(.enabled).fixedSize().padding(10)
                }
                .background(Ion.void).overlay { Rectangle().strokeBorder(Ion.line) }
                .accessibilityLabel("Proposed change")
                Help("Read the change first. The original files are kept, and Roll back restores them.")
            }
            if busy { Help("This can take a few minutes.") }
            if !busy { buttons(status) }
            DisclosureGroup {
                VStack(alignment: .leading, spacing: 8) {
                    Text(place).font(.mono(12))
                    if status == "open", !fault.check.str.isEmpty { trace(fault.check.str) }
                    if !fault.traceback.str.isEmpty { trace(fault.traceback.str) }
                }
            } label: {
                Text("Seen \(fault.count.int == 1 ? "once" : "\(fault.count.int) times"), last on \(fault.last.str.replacingOccurrences(of: "T", with: " at "))")
                    .font(.callout).foregroundStyle(Ion.dim)
            }
            .wholeLine()
        }
        .fixedSize(horizontal: false, vertical: true)
        .frame(maxWidth: .infinity, alignment: .leading)
        .panel()
    }

    private var place: String {
        if !fault.file.str.isEmpty { return "\(fault.file.str):\(fault.line.int)" }
        return fault.source.string == "display" ? "In the window" : "In the core"
    }

    @ViewBuilder private func buttons(_ status: String) -> some View {
        HStack(spacing: 10) {
            if ["open", "rolled_back"].contains(status), fault.source.string == "core", !fault.file.str.isEmpty {
                Button("Diagnose") { act("propose") }.buttonStyle(.ion)
                    .help("Sends this error and the source file to the model your privacy mode allows, and prepares a repair")
            }
            // No shortcut and no default button here, on purpose: a repair is applied only by a click on this button.
            if status == "proposed" { Button("Apply repair") { if Mouse.clicked { act("apply") } }.buttonStyle(.ion(.primary)).focusable(false) }
            if status == "applied" {
                ConfirmButton("Roll back", question: "Put the original code back?", detail: "The repair is removed. Restart Jarvis afterwards.") { act("rollback") }
                    .buttonStyle(.ion)
            } else if status == "proposed" {
                ConfirmButton("Dismiss", question: "Dismiss this fault?", detail: "The prepared repair is thrown away.") { act("dismiss") }.buttonStyle(.ion)
            } else {
                Button("Dismiss") { act("dismiss") }.buttonStyle(.ion)
            }
        }
        .disabled(!store.online)
    }

    private func act(_ action: String) { store.send("selfheal.action", ["action": .string(action), "fault_id": fault.id]) }

    private func trace(_ text: String) -> some View {
        ScrollView([.horizontal, .vertical]) { Text(text).font(.mono(11)).foregroundStyle(Ion.dim).textSelection(.enabled).fixedSize() }
            .frame(maxHeight: 220)
    }

    private static func colored(_ diff: String) -> AttributedString {
        diff.trimmingCharacters(in: .newlines).components(separatedBy: "\n").reduce(into: AttributedString()) { out, line in
            var part = AttributedString((out.characters.isEmpty ? "" : "\n") + line)
            if line.hasPrefix("@@") { part.foregroundColor = Ion.ion }
            else if line.hasPrefix("+"), !line.hasPrefix("+++") { part.foregroundColor = Ion.ok }
            else if line.hasPrefix("-"), !line.hasPrefix("---") { part.foregroundColor = Ion.danger }
            out += part
        }
    }
}
