import SwiftUI

// The models that run on this Mac. The core knows them, says which suit it, and downloads or deletes them with Ollama.

extension Store {
    @discardableResult func model(_ action: String, _ name: String = "") -> Bool {
        send("models.action", ["action": .string(action), "name": .string(name)])
    }
}

private func gigabytes(_ value: JSON) -> String { "\(num(value, 1)) GB" }

/// Settings, Models: everything that fits, with the one that suits this Mac best on top.
struct LocalModelSection: View {
    @Environment(Store.self) private var store
    @State private var other = ""

    var body: some View {
        let state = store.models, all = state.models.array, pulling = !state.pull.isNull, listed = all.filter { $0.name != state.pull.name }
        let fits = listed.filter { $0.installed.bool || $0.fit != "no" }, big = listed.filter { !$0.installed.bool && $0.fit == "no" }
        Section {
            if state.isNull {
                ProgressView().controlSize(.small)
            } else if state.ollama != "ok" {
                OllamaMissing()
            } else {
                Help("This Mac has \(num(.number((state.computer.memory.double ?? 0) / 1.0737), 0)) GB of memory. "
                     + (all.contains { $0.best.bool } ? "The recommended model leaves enough of it for your other apps."
                        : "That is little for a model of its own, so your Claude subscription suits it better."))
                if !state.error.str.isEmpty { Label(state.error.str, systemImage: "exclamationmark.triangle.fill").foregroundStyle(.orange) }
                if pulling { PullProgress() }
                ForEach(fits.filter { $0.installed.bool || $0.best.bool }, id: \.name.str) { ModelRow(model: $0) }
                let rest = fits.filter { !$0.installed.bool && !$0.best.bool }
                if !rest.isEmpty {
                    DisclosureGroup("Other models for this Mac (\(rest.count))") { ForEach(rest, id: \.name.str) { ModelRow(model: $0) } }
                }
                if !big.isEmpty {
                    DisclosureGroup("Too big for this Mac (\(big.count))") {
                        ForEach(big, id: \.name.str) { m in
                            LabeledContent { Text(gigabytes(m.size)) } label: { Text(m.title.str); Text(m.maker.str) }
                        }
                    }
                }
                HStack {
                    TextField("Another model", text: $other, prompt: Text("Name from ollama.com, such as qwen3.5:9b")).onSubmit(get)
                    Button("Download", action: get).disabled(other.trimmingCharacters(in: .whitespaces).isEmpty || pulling)
                }
                HStack {
                    Link("See all open models", destination: URL(string: "https://ollama.com/search?c=tools")!)
                    Spacer()
                    if let best = all.first(where: { $0.best.bool }), best.name != state.used {
                        Button("Reset to Recommended") { store.model("reset") }.disabled(pulling)
                            .help(best.installed.bool ? "Use \(best.title.str)" : "Download \(best.title.str), \(gigabytes(best.size)), and use it")
                    }
                }
            }
        } header: {
            Text("AI on this Mac")
        }
        .onAppear { store.model("list") }
    }

    private func get() {
        if store.model("pull", other) { other = "" }
    }
}

private struct ModelRow: View {
    @Environment(Store.self) private var store
    let model: JSON

    var body: some View {
        let m = model, name = m.name.str, used = m.name == store.models.used
        return LabeledContent {
            if used { Label("In use", systemImage: "checkmark.circle.fill").foregroundStyle(.green) }
            else if m.installed.bool { Button("Use") { store.model("pull", name) } }
            else { Button("Download") { store.model("pull", name) }.disabled(!store.models.pull.isNull) }
            if m.installed.bool {
                ConfirmButton("Delete", question: "Delete \(m.title.str)?",
                              detail: "This frees \(gigabytes(m.size)). Other apps that use Ollama lose it too. You can download it again.") { store.model("delete", name) }
                    .accessibilityLabel("Delete \(m.title.str)")
            }
        } label: {
            HStack(spacing: 6) {
                Text(m.title.str)
                if m.best.bool { Text("Recommended").font(.caption.weight(.semibold)).foregroundStyle(Ion.gold) }
            }
            Text([m.maker.str, gigabytes(m.size)].filter { !$0.isEmpty }.joined(separator: ", ") + (m.about.str.isEmpty ? "" : ". \(m.about.str)"))
            if m.fit != "good" { Text("Heavy for this Mac: other apps may slow down.").foregroundStyle(.orange) }
        }
    }
}

private struct PullProgress: View {
    @Environment(Store.self) private var store
    var body: some View {
        let pull = store.models.pull
        HStack {
            ProgressView(value: pull.percent.double ?? 0, total: 100) { Text("Downloading \(pull.title.str)") } currentValueLabel: {
                Text("\(pull.percent.int)%" + ((pull.size.double ?? 0) > 0 ? " of \(gigabytes(pull.size))" : ""))
            }
            Button("Stop") { store.model("cancel") }
        }
    }
}

private struct OllamaMissing: View {
    @Environment(Store.self) private var store
    var body: some View {
        let missing = store.models.ollama == "missing"
        Help(missing ? "The AI on this Mac needs Ollama, a free app. Install it and open it once, then come back here." : "Ollama is installed but doesn't answer. Open it, then look again.")
        HStack {
            if missing { Link("Get Ollama", destination: URL(string: "https://ollama.com/download")!) }
            Spacer()
            Button("Look Again") { store.model("list") }
        }
    }
}

/// First start: one menu with what fits, and the best one chosen already.
struct LocalModelPicker: View {
    @Environment(Store.self) private var store
    @Binding var choice: String

    var body: some View {
        let state = store.models, fits = state.models.array.filter { $0.installed.bool || $0.fit != "no" }
        Group {
            if state.isNull {
                LabeledContent("Model") { ProgressView().controlSize(.small) }
            } else if state.ollama != "ok" {
                OllamaMissing()
            } else {
                Picker("Model", selection: $choice) {
                    Text("Choose later").tag("")
                    ForEach(fits, id: \.name.str) { m in
                        Text("\(m.title.str)\(m.best.bool ? " (recommended)" : "")").tag(m.name.str)
                    }
                }
                if let m = fits.first(where: { $0.name.str == choice }) {
                    Text(m.about.str + (m.installed.bool ? " It is on this Mac already." : " \(gigabytes(m.size)), downloaded while you look around.")).font(.callout).foregroundStyle(.secondary)
                }
            }
        }
        .onAppear { store.model("list") }
        .onChange(of: state.models, initial: true) {
            if choice.isEmpty { choice = state.used.string ?? (fits.first { $0.installed.bool && !$0.maker.str.isEmpty } ?? fits.first { $0.best.bool })?.name.str ?? "" }
        }
    }
}

/// A line on top of the window while a model is on its way.
struct PullBanner: View {
    @Environment(Store.self) private var store
    var body: some View {
        let pull = store.models.pull
        if !pull.isNull {
            ProgressView(value: pull.percent.double ?? 0, total: 100) {
                Text("Downloading \(pull.title.str), \(pull.percent.int)%. It answers you as soon as it is here.").font(.callout)
            }
            .padding(.horizontal, 16).padding(.vertical, 8)
        }
    }
}
