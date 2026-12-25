import AppKit
import SwiftUI
import UniformTypeIdentifiers

/// Background jobs, and the comparison of two tables that can be saved, repeated and scheduled.
struct RunsView: View {
    @Environment(Store.self) private var store
    @State private var selected: String?
    @State private var form: Comparison?
    @State private var editing: String?  // the saved workflow whose inputs are in the form
    @State private var scheduling: String?
    @State private var schedule = ""

    private struct Watch: Equatable { let online: Bool, id: String? }

    var body: some View {
        let page = store.runs
        ScreenPage("Runs") {
            Button("Handover") { act("handover") }.buttonStyle(.ion).disabled(!store.online)
                .help("Sum up what happened since the last handover")
            Button(form == nil ? "Compare two files" : "Close") { editing = nil; form = form == nil ? Comparison() : nil }.buttonStyle(.ion)
        } content: {
            if !store.approvals.isEmpty {
                Button(store.approvals.count == 1 ? "A job waits for your answer" : "\(store.approvals.count) questions wait for your answer") { store.screen = .chat }
                    .buttonStyle(.ion(.attention))
            }
            if let error = page.error.string { Text(error).foregroundStyle(Ion.danger).textSelection(.enabled) }
            if !page.result.isNull { ActionResult(result: page.result) }
            if let form { comparison(Binding(get: { self.form ?? form }, set: { self.form = $0 })) }
            jobs(page)
            if !page.saved.array.isEmpty { saved(page.saved.array) }
            if !page.schedules.array.isEmpty { schedules(page.schedules.array) }
        }
        .task(id: Watch(online: store.online, id: selected)) {
            while !Task.isCancelled && store.online {
                store.send("runs.action", selected.map { ["action": "detail", "id": .string($0), "poll": true] } ?? ["action": "list", "poll": true])
                try? await Task.sleep(for: .seconds(2.5))
            }
        }
    }

    private func act(_ action: String, _ id: JSON = "", _ more: [String: JSON] = [:]) {
        store.send("runs.action", more.merging(["action": .string(action), "id": id]) { $1 })
    }

    // MARK: jobs

    private func jobs(_ page: JSON) -> some View {
        Block("Jobs") {
            if page.tasks.array.isEmpty {
                Text(page.isNull ? (store.online ? "Loading…" : "Not connected.") : "No jobs yet.").foregroundStyle(Ion.dim)
            }
            ForEach(page.tasks.array, id: \.id.str) { job in
                let id = job.id.str, status = job.status.str
                HStack(alignment: .top, spacing: 10) {
                    DisclosureGroup(isExpanded: Binding(get: { selected == id }, set: { selected = $0 ? id : nil })) {
                        if page.detail.id.string == id { RunDetail(run: page.detail).id(id) } else { Text("Loading…").foregroundStyle(Ion.dim) }
                    } label: {
                        HStack {
                            Text(job.name.str)
                            Spacer()
                            Text(status == "running" ? "Running, \(num(.number((job.progress.double ?? 0) * 100)))%" : Self.names[status] ?? status)
                                .font(.mono(11)).foregroundStyle(status == "failed" ? Ion.danger : status == "running" ? Ion.ion : Ion.dim)
                        }
                        .frame(minHeight: 30)  // as high as the button beside it
                    }
                    .disclosureGroupStyle(RowDisclosure())
                    if ["queued", "running", "paused"].contains(status) {
                        ConfirmButton("Stop job", question: "Stop “\(job.name.str)”?", detail: "It cannot be continued later.") { act("cancel", job.id) }
                            .buttonStyle(.ion(.danger)).disabled(!store.online)
                    }
                }
                .padding(.vertical, 4)
            }
        }
    }

    private static let names = ["queued": "Waiting", "paused": "Paused", "done": "Done", "failed": "Failed", "cancelled": "Stopped"]

    // MARK: saved workflows and schedules

    private func saved(_ list: [JSON]) -> some View {
        Block("Saved workflows") {
            ForEach(list, id: \.id.str) { flow in
                HStack(spacing: 10) {
                    Text(flow.name.str)
                    Text("version \(flow.version.int)").font(.mono(11)).foregroundStyle(Ion.dim)
                    Spacer()
                    Button("Run again") { act("run", flow.id) }.buttonStyle(.ion)
                    Menu("More") {
                        Button("Change inputs") { form = Comparison(flow.inputs); editing = flow.id.str }
                        Button("Check inputs") { act("health", flow.id) }
                        Button("Schedule…") { scheduling = flow.id.str }
                    }
                    .menuStyle(.button).buttonStyle(.ion).fixedSize()
                }
                .disabled(!store.online)
                if scheduling == flow.id.str {
                    HStack(spacing: 10) {
                        TextField("Schedule", text: $schedule, prompt: Text("every 2h, or daily 09:00 (UTC)")).ionField().onSubmit { plan(flow.id) }
                        Button("Schedule") { plan(flow.id) }.buttonStyle(.ion(.primary)).disabled(!store.online || schedule.allSatisfy(\.isWhitespace))
                        Button("Close") { scheduling = nil }.buttonStyle(.ion)
                    }
                }
            }
        }
    }

    private func plan(_ id: JSON) {
        let when = schedule.trimmingCharacters(in: .whitespaces)
        guard !when.isEmpty, store.online else { return }
        act("schedule", id, ["schedule": .string(String(when.prefix(60)))])
        scheduling = nil  // the text stays, so a rejected one can be corrected
    }

    private func schedules(_ list: [JSON]) -> some View {
        Block("Scheduled") {
            ForEach(list, id: \.id.str) { item in
                let active = item.status.string == "active"
                HStack(spacing: 10) {
                    Text(item.name.str)
                    Text(active ? item.schedule.str + (item.next_run_at.string.map { ", next " + localTime($0) } ?? "") : "\(item.schedule.str), \(item.status.str)")
                        .font(.mono(11)).foregroundStyle(Ion.dim)
                    Spacer()
                    Button(active ? "Pause" : "Resume") { act(active ? "pause_schedule" : "resume_schedule", item.id) }
                        .buttonStyle(.ion).disabled(!store.online)
                }
            }
        }
    }

    // MARK: the form

    private func comparison(_ form: Binding<Comparison>) -> some View {
        Block("Compare two files") {
            VStack(alignment: .leading, spacing: 12) {
                FileField(label: "First file", path: form.left)
                FileField(label: "Second file", path: form.right)
                Entry("Columns that identify a row", text: form.keys, prompt: "Account ID, Facility ID")
                DisclosureGroup("Options") {
                    VStack(alignment: .leading, spacing: 12) {
                        Entry("Sheet in the first file", text: form.leftSheet, prompt: "Optional")
                        Entry("Sheet in the second file", text: form.rightSheet, prompt: "Optional")
                        Entry("Number column whose difference matters", text: form.metric, prompt: "Optional, such as RWA")
                        Toggle("Also make an Excel report", isOn: form.workbook)
                        Button("Test with sample rows") { act("test") }.buttonStyle(.ion).disabled(!store.online)
                    }
                }
                .disclosureGroupStyle(RowDisclosure())
                HStack(spacing: 10) {
                    Button("Compare") {
                        if let editing { act("run", .string(editing), ["inputs": form.wrappedValue.inputs]) }
                        else { act("reconcile", "", ["inputs": form.wrappedValue.inputs]) }
                    }
                    .buttonStyle(.ion(.primary))
                    if let editing {
                        Button("Save as new version") { act("revise", .string(editing), ["inputs": form.wrappedValue.inputs]) }.buttonStyle(.ion)
                    }
                }
                .disabled(!store.online || !form.wrappedValue.ready)
            }
            .panel()
        }
    }
}

/// What the comparison form holds, and the shape the core wants.
struct Comparison: Equatable {
    var left = "", right = "", keys = "", leftSheet = "", rightSheet = "", metric = ""
    var workbook = false

    init() {}
    init(_ saved: JSON) {
        left = saved.left.str; right = saved.right.str; keys = saved["keys"].strings.joined(separator: ", ")
        leftSheet = saved.left_sheet.str; rightSheet = saved.right_sheet.str; metric = saved.metric.str
        workbook = saved.export_workbook.bool
    }

    private var columns: [JSON] { keys.split(separator: ",").map(Self.clean).filter { !$0.isNull } }
    private static func clean(_ text: some StringProtocol) -> JSON {
        let value = text.trimmingCharacters(in: .whitespacesAndNewlines)
        return value.isEmpty ? .null : .string(value)
    }

    var ready: Bool { !Self.clean(left).isNull && !Self.clean(right).isNull && !columns.isEmpty }
    var inputs: JSON {
        ["left": Self.clean(left), "right": Self.clean(right), "keys": .array(columns), "left_sheet": Self.clean(leftSheet),
         "right_sheet": Self.clean(rightSheet), "metric": Self.clean(metric), "export_workbook": .bool(workbook)]
    }
}

/// A field whose name stays visible once it is filled in.
private struct Entry: View {
    let label: String, prompt: String
    @Binding var text: String
    init(_ label: String, text: Binding<String>, prompt: String) { self.label = label; _text = text; self.prompt = prompt }

    var body: some View {
        VStack(alignment: .leading, spacing: 5) {
            Text(label).font(.mono(11)).foregroundStyle(Ion.dim).accessibilityHidden(true)
            TextField(label, text: $text, prompt: Text(prompt)).ionField()
        }
    }
}

private struct FileField: View {
    let label: String
    @Binding var path: String

    var body: some View {
        HStack(alignment: .bottom, spacing: 10) {
            Entry(label, text: $path, prompt: "CSV or XLSX")
            Button("Choose…") {
                let panel = NSOpenPanel()
                panel.allowedContentTypes = [.commaSeparatedText] + [UTType(filenameExtension: "xlsx")].compactMap(\.self)
                if panel.runModal() == .OK, let url = panel.url { path = url.path }
            }
            .buttonStyle(.ion).accessibilityLabel("Choose the \(label.lowercased())")
        }
    }
}

private struct RunDetail: View {
    @Environment(Store.self) private var store
    @Environment(\.core) private var core
    let run: JSON
    @State private var name = ""
    @State private var problem = ""

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            if let error = run.error.string { Text(error).foregroundStyle(Ion.danger).textSelection(.enabled) }
            ForEach(Array(run.steps.array.enumerated()), id: \.offset) { _, step in
                Text(verbatim: "\(step.description.str): \(step.status.str)").font(.callout).foregroundStyle(Ion.dim)
            }
            if !run.result.isNull { ComparisonResult(result: run.result) }
            if run.result.workbook_available.bool { Button("Save Excel report…", action: download).buttonStyle(.ion).disabled(!store.online) }
            if !problem.isEmpty { Text(problem).foregroundStyle(Ion.danger) }
            if run.goal.string == "workflow/reconcile", run.status.string == "done" {
                HStack(spacing: 10) {
                    TextField("Workflow name", text: $name, prompt: Text("Name it to use it again")).ionField().frame(maxWidth: 280).onSubmit(save)
                    Button("Save workflow", action: save).buttonStyle(.ion).disabled(!store.online || cleanName.isEmpty)
                }
            }
        }
    }

    private var cleanName: String { String(name.trimmingCharacters(in: .whitespaces).prefix(100)) }

    private func save() {
        guard !cleanName.isEmpty else { return }
        if store.send("runs.action", ["action": "save", "id": run.id, "name": .string(cleanName)]) { name = "" }
    }

    private func download() {
        problem = ""
        Task {
            do {
                guard let core else { return }
                let data = try await core.workbook(run: run.id.str)
                let panel = NSSavePanel()
                panel.nameFieldStringValue = "comparison-\(run.id.str.prefix(8)).xlsx"
                if panel.runModal() == .OK, let url = panel.url { try data.write(to: url, options: .atomic) }
            } catch { problem = "The report could not be saved. \(error.localizedDescription)" }
        }
    }
}

/// The numbers of a comparison; the sample rows and the rest behind a click.
private struct ComparisonResult: View {
    let result: JSON
    private static let names = [("changed", "Changed"), ("left_only", "Only in the first file"), ("right_only", "Only in the second file"), ("unchanged", "The same")]

    var body: some View {
        if !result.counts.isNull {
            ViewThatFits(in: .horizontal) {
                HStack(spacing: 28) { counts }
                VStack(alignment: .leading, spacing: 8) { counts }
            }
        }
        RawDetails(value: result)
    }

    private var counts: some View {
        ForEach(Self.names, id: \.0) { key, label in
            VStack(alignment: .leading, spacing: 2) {
                Text(num(result.counts[key])).font(.display(22))
                Text(label).font(.mono(11)).foregroundStyle(Ion.dim).fixedSize()
            }
            .accessibilityElement(children: .combine)
        }
    }
}

private struct RawDetails: View {
    let value: JSON
    var body: some View {
        DisclosureGroup("Details") {
            ScrollView {
                Text(value.encoded(pretty: true)).font(.mono(11)).foregroundStyle(Ion.dim).textSelection(.enabled)
                    .frame(maxWidth: .infinity, alignment: .leading)
            }
            .frame(maxHeight: 260).fixedSize(horizontal: false, vertical: true)
        }
        .disclosureGroupStyle(RowDisclosure())
    }
}

/// What the last click led to, in one sentence.
struct ActionResult: View {
    let result: JSON

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            Text(Self.sentence(result)).textSelection(.enabled)
            if ["passed", "first_extract", "generated_at"].contains(where: { !result[$0].isNull }) { RawDetails(value: result) }
        }
        .fixedSize(horizontal: false, vertical: true)
        .frame(maxWidth: .infinity, alignment: .leading)
        .panel()
    }

    static func sentence(_ r: JSON) -> String {
        if !r.run_id.isNull { return "The comparison is in the list of jobs." }
        if !r.revision_id.isNull { return "Saved “\(r.saved.str)” as version \(r.version.int)." }
        if !r.saved.isNull { return "Saved “\(r.saved.str)”." }
        if !r.schedule_id.isNull { return "The workflow is scheduled." }
        if !r.passed.isNull { return r.passed.bool ? "The test with sample rows worked." : "The test with sample rows gave a wrong result." }
        if !r.first_extract.isNull { return "First file: \(file(r.first_extract)) Second file: \(file(r.second_extract))" }
        if !r.generated_at.isNull {
            let actions = r.recent_actions.array.count, jobs = r.open_runs.array.count
            return (r.since.string.map { "Since \(localTime($0))" } ?? "So far")
                + ": \(actions)\(r.older_actions_omitted.bool ? " or more" : "") \(actions == 1 ? "action" : "actions"), \(jobs) unfinished \(jobs == 1 ? "job" : "jobs")."
        }
        return "Done."
    }

    private static func file(_ f: JSON) -> String { f.ready.bool ? "ready, \(num(f.rows)) rows." : "not ready. \(f.error.str)" }
}
