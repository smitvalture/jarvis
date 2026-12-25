import AppKit

/// Starts the Python core, keeps the connection to it, and stops it cleanly.
final class Core {
    private let store: Store
    private var process: Process?
    private var socket: Task<Void, Never>?
    private var connection: URLSessionWebSocketTask?
    private var stopping = false
    private var settingUp = false
    private let setup = Setup()
    private var gone = DispatchSemaphore(value: 0)
    /// Nothing between this app and its core goes through a proxy.
    private let session = {
        let config = URLSessionConfiguration.ephemeral
        config.connectionProxyDictionary = [:]
        return URLSession(configuration: config)
    }()
    private(set) var address: (port: Int, token: String)?

    init(store: Store) {
        self.store = store
        store.transport = { [weak self] text in
            self?.connection?.send(.string(text)) { _ in }  // a lost connection is noticed by the receiving side
        }
    }

    // MARK: process

    func start() {
        guard process == nil, !settingUp else { return }
        guard let bundled = Home.bundled, Setup.needed else { return launch() }
        guard Setup.allowed() else { return NSApp.terminate(nil) }
        settingUp = true
        store.link = .settingUp("Setting up…")
        Task {
            do {
                try await setup.run(bundled) { [store] in store.link = .settingUp($0) }
                settingUp = false
                if !stopping { launch() }
            } catch {
                settingUp = false
                if !stopping { fail(error.localizedDescription) }
            }
        }
    }

    private func launch() {
        store.link = .starting
        guard let root = Home.root, let python = Home.environment?.appending(path: "bin/python"), let data = Home.data else {
            return fail("This copy of Jarvis does not know where its project folder is. Build it again with install/make-start.py.")
        }
        // The downloaded app finds the settings of this one here (see Setup.bringData).
        if Home.bundled == nil, Bundle.main.bundleIdentifier != nil { UserDefaults.standard.set(root.path, forKey: "JarvisRoot") }
        guard FileManager.default.isExecutableFile(atPath: python.path) else {
            return fail("Jarvis is not set up in \(root.path). Run setup-macos.sh there first.")
        }
        let p = Process()
        p.executableURL = python
        p.arguments = ["-m", "jarvis", "--no-window", "--exit-with-parent"]
        p.currentDirectoryURL = root
        var environment = ProcessInfo.processInfo.environment
        environment["PYTHONUNBUFFERED"] = "1"
        environment["JARVIS_DATA_DIR"] = environment["JARVIS_DATA_DIR"] ?? data.path
        environment["JARVIS_APP"] = Bundle.main.bundlePath  // its own file tools keep away from it (policy.py)
        environment["JARVIS_PORT"] = environment["JARVIS_PORT"] ?? String(Self.freePort(preferring: 47821))
        p.environment = environment
        let output = Pipe()
        p.standardOutput = output
        p.standardError = FileHandle.nullDevice  // the core writes the same lines to data/jarvis.log
        gone = DispatchSemaphore(value: 0)
        p.terminationHandler = { [weak self, gone] ended in
            gone.signal()
            Task { @MainActor in self?.ended(ended) }
        }
        do { try p.run() } catch { return fail("Python could not be started: \(error.localizedDescription)") }
        process = p
        Task { [weak self] in
            do {
                for try await line in output.fileHandleForReading.bytes.lines {
                    if let found = Self.parse(line) { self?.connect(port: found.port, token: found.token) }
                }
            } catch {}  // the pipe closes with the process, which `ended` reports
        }
    }

    func restart() {
        Task { await stop(); stopping = false; start() }
    }

    /// Interrupts the core so that it also stops Ollama and the jobs it started. Forced only if it hangs.
    func stop() async {
        guard let p = interrupt() else { return }
        for _ in 0..<120 where p.isRunning { try? await Task.sleep(for: .milliseconds(100)) }
        if p.isRunning { p.terminate() }
        process = nil
    }

    /// The same while the app quits. No task gets a turn then, so this one holds the app until the core is gone (about 2 s).
    func stopNow() {
        guard let p = interrupt() else { return }
        if gone.wait(timeout: .now() + 12) == .timedOut { p.terminate() }
    }

    private func interrupt() -> Process? {
        stopping = true
        setup.stop()
        socket?.cancel()
        connection?.cancel(with: .goingAway, reason: nil)
        guard let p = process, p.isRunning else { return nil }
        p.interrupt()
        return p
    }

    private func ended(_ which: Process) {
        guard which === process else { return }
        process = nil
        socket?.cancel()
        if !stopping { fail("The core stopped (code \(which.terminationStatus)). Details are in data/jarvis.log.") }
    }

    private func fail(_ message: String) { store.link = .failed(message) }

    /// `HUD: http://127.0.0.1:47821/#t=TOKEN`
    nonisolated static func parse(_ line: String) -> (port: Int, token: String)? {
        guard let at = line.range(of: "HUD: "), let url = URLComponents(string: String(line[at.upperBound...])),
              let port = url.port, let fragment = url.fragment, fragment.hasPrefix("t=") else { return nil }
        return (port, String(fragment.dropFirst(2)))
    }

    /// The usual port, or any free one when another Jarvis already has it.
    nonisolated static func freePort(preferring wanted: UInt16) -> UInt16 {
        for candidate in [wanted, 0] {
            let fd = Darwin.socket(AF_INET, SOCK_STREAM, 0)
            guard fd >= 0 else { return wanted }
            defer { close(fd) }
            var yes: Int32 = 1
            setsockopt(fd, SOL_SOCKET, SO_REUSEADDR, &yes, socklen_t(MemoryLayout<Int32>.size))
            var address = sockaddr_in()
            address.sin_family = sa_family_t(AF_INET)
            address.sin_port = candidate.bigEndian
            address.sin_addr.s_addr = inet_addr("127.0.0.1")
            var length = socklen_t(MemoryLayout<sockaddr_in>.size)
            let bound = withUnsafeMutablePointer(to: &address) { pointer in
                pointer.withMemoryRebound(to: sockaddr.self, capacity: 1) { a in
                    Darwin.bind(fd, a, length) == 0 && getsockname(fd, a, &length) == 0
                }
            }
            if bound { return UInt16(bigEndian: address.sin_port) }
        }
        return wanted
    }

    // MARK: connection

    private func connect(port: Int, token: String) {
        address = (port, token)
        socket?.cancel()
        socket = Task { [weak self, session] in
            var attempt = 0
            while !Task.isCancelled {
                let ws = session.webSocketTask(with: URL(string: "ws://127.0.0.1:\(port)/ws")!)
                ws.maximumMessageSize = 32 << 20  // the first message lists every tool
                self?.connection = ws
                ws.resume()
                do {
                    try await ws.send(.string(JSON.object(["type": "hello", "token": .string(token), "v": 1]).encoded()))
                    while !Task.isCancelled {
                        guard case .string(let text) = try await ws.receive(), let message = JSON(text: text) else { continue }
                        if message["type"].string == "ready" { attempt = 0 }
                        self?.store.apply(message)
                    }
                } catch {}
                if Task.isCancelled { return }
                self?.store.disconnected()
                if [4401, 4403].contains(ws.closeCode.rawValue) {
                    self?.fail("The core refused the connection. Restart it to get a new key.")
                    return
                }
                attempt += 1
                try? await Task.sleep(for: .milliseconds(min(500 << min(attempt, 4), 8000)))
            }
        }
    }

    /// The Excel report of a finished comparison.
    func workbook(run id: String) async throws -> Data {
        guard let address, let safe = id.addingPercentEncoding(withAllowedCharacters: .alphanumerics.union(.init(charactersIn: "-_"))),
              let url = URL(string: "http://127.0.0.1:\(address.port)/api/runs/\(safe)/workbook") else { throw URLError(.badURL) }
        var request = URLRequest(url: url)
        request.setValue("Bearer \(address.token)", forHTTPHeaderField: "Authorization")
        let (data, response) = try await session.data(for: request)
        guard (response as? HTTPURLResponse)?.statusCode == 200 else { throw URLError(.badServerResponse) }
        return data
    }
}
