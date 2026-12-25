import SwiftUI

/// What the globe shows.
enum Visual: Equatable {
    case idle, listening, speaking, thinking, acting, waiting, error, offline

    /// Rotation speed, cloud radius, turbulence, brightness.
    var profile: SIMD4<Double> {
        switch self {
        case .idle: [0.14, 0.86, 0.025, 0.92]
        case .listening: [0.1, 0.76, 0.02, 1.0]
        case .speaking: [0.26, 0.92, 0.05, 1.0]
        case .thinking: [0.95, 0.8, 0.13, 1.0]
        case .acting: [1.5, 0.9, 0.07, 1.0]
        case .waiting: [0.05, 0.84, 0.01, 0.95]
        case .error: [0.25, 0.9, 0.3, 0.85]
        case .offline: [0.03, 0.78, 0.0, 0.3]
        }
    }
}

extension Store {
    var visual: Visual {
        if !online { return .offline }
        if voice.active, approvals.isEmpty || !voice.text.isEmpty { return .listening }
        if speaking != nil, approvals.isEmpty { return .speaking }
        return switch agent {
        case "thinking": .thinking
        case "acting": .acting
        case "awaiting_approval": .waiting
        case "error": .error
        default: .idle
        }
    }
}

private extension Visual {
    /// Seconds between two pictures: quick only while something happens.
    var pace: Double {
        switch self {
        case .listening, .speaking, .thinking, .acting: 1 / 60
        case .offline: 1 / 10
        default: 1 / 30
        }
    }
}

private typealias RGB = SIMD3<Double>
private func rgb(_ hex: Int) -> RGB { [Double(hex >> 16 & 255) / 255, Double(hex >> 8 & 255) / 255, Double(hex & 255) / 255] }
private func mix(_ a: RGB, _ b: RGB, _ share: Double) -> RGB { a + (b - a) * share }
private func color(_ c: RGB, _ alpha: Double) -> Color { Color(.sRGB, red: c.x, green: c.y, blue: c.z, opacity: min(max(alpha, 0), 1)) }

extension Store { var gold: Bool { settings.theme.string == "gold" } }

/// The glowing globe: a turning sphere of light points inside broken, ticked rings, the same drawing as ui/src/Core.tsx.
/// Its motion shows what Jarvis is doing.
struct Globe: View {
    @Environment(Store.self) private var store
    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    /// The main band, as a share of the shorter side. Leader lines start there.
    static let ring = 0.41
    @State private var model = GlobeModel()
    @State private var visible = true

    /// The floating globe: fewer points, and calmer, because it is there all day.
    var small = false

    var body: some View {
        // 30 frames a second are plenty at rest; none at all while nobody can see the window, so games lose nothing.
        TimelineView(.animation(minimumInterval: !small ? store.visual.pace : store.visual == .idle ? 0.1 : store.visual.pace * 2, paused: !visible || reduceMotion)) { timeline in
            let look = GlobeModel.Look(store: store, still: reduceMotion, small: small)
            Canvas { context, size in model.draw(&context, size, timeline.date, look) }
        }
        .onReceive(NotificationCenter.default.publisher(for: NSWindow.didChangeOcclusionStateNotification)) { note in
            if let window = note.object as? NSWindow, window.identifier?.rawValue.contains(small ? "float" : "main") == true { visible = window.occlusionState.contains(.visible) }
        }
        .onContinuousHover { if case .active(let p) = $0 { model.pointer = p } else { model.pointer = nil } }
        .accessibilityHidden(true)
    }
}

final class GlobeModel {
    /// Everything the drawing needs from the store, read once a frame.
    struct Look {
        let visual: Visual, still: Bool, pulse: Int, gold: Bool
        /// The microphone while it listens, Jarvis's own voice while it speaks.
        let level: Double
        let mood: String, weight: Double, pose: String, human: Bool, morph: Double, count: Int, pace: Double
        fileprivate let primary: RGB?, secondary: RGB?

        init(store: Store, still: Bool, small: Bool = false) {
            visual = store.visual; self.still = still; pulse = store.pulse; gold = store.gold
            level = store.voice.active ? store.voice.levels.last ?? 0 : store.speaking ?? 0
            let a = store.avatar
            mood = a.mood.string ?? "neutral"; weight = min(max(a.mood_intensity.double ?? 1, 0), 1)
            pose = a.pose.string ?? "idle"; human = a.form.string == "human"
            morph = max(0.2, (a.transition_ms.double ?? 1500) / 1000)
            count = small ? 700 : Int(min(max(a.particles.double ?? 2200, 600), Double(GlobeModel.most)))
            pace = min(max(a.animation_speed.double ?? 1, 0.1), 5)
            func own(_ hex: String) -> RGB? {
                guard a.custom_colors.bool, hex.wholeMatch(of: /#[0-9A-Fa-f]{6}/) != nil else { return nil }
                return Int(hex.dropFirst(), radix: 16).map(rgb)
            }
            let first = own(a.colorway.primary.str), second = own(a.colorway.secondary.str)
            primary = second == nil ? nil : first; secondary = first == nil ? nil : second
        }
    }

    static let most = 6000
    private static let ion = rgb(0x38B6FF), bright = rgb(0xA8E2FF), amber = rgb(0xFFB547), danger = rgb(0xFF5C6C), ok = rgb(0x4FE3A1), gold = rgb(0xFFC04D), pale = rgb(0xFFE7B0), faint = rgb(0x7095BA), white = RGB(1, 1, 1)
    private static let turn = Double.pi * 2

    /// How a mood asked for by a tool changes the globe at rest: spin, radius, turbulence, glow, colour.
    private static let moods: [String: (Double?, Double?, Double?, Double?, RGB?)] = [
        "thinking": (0.7, nil, 0.1, nil, nil), "happy": (0.36, 0.94, nil, nil, ok), "concerned": (nil, nil, 0.07, nil, amber),
        "alert": (0.6, nil, 0.13, nil, danger), "focused": (0.22, 0.76, 0.012, nil, nil), "listening": (0.34, 0.98, 0.05, nil, nil),
        "speaking": (0.3, 0.92, 0.06, nil, nil), "sleeping": (0.04, 0.8, 0.008, 0.45, nil),
    ]

    private enum Part { case head, torso, leftArm, rightArm, leg }
    private struct Point {
        var home: SIMD3<Double>   // direction on the sphere
        var r: Double             // distance from the centre
        var phase: Double
        var body: SIMD3<Double>   // place in the standing figure
        var part: Part
    }
    private static let leftShoulder = SIMD2(-0.27, -0.52), rightShoulder = SIMD2(0.27, -0.52)

    private let points: [Point]
    private var cur = Visual.idle.profile
    private var voice = 0.0, closed = 0.0, angle = 0.0
    /// 0 to 1: the user is talking, and Jarvis is talking. The two must never look alike: gold and inwards, blue and outwards.
    private var hear = 0.0, tell = 0.0
    /// The last two seconds of the user's voice, newest first.
    private var heard = [Double](repeating: 0, count: 48), heardAt = 0.0
    /// The waves Jarvis's voice sends out: how old and how strong.
    private var waves: [SIMD2<Double>] = [], waveAt = 0.0
    /// How far each ring has turned: band, dashes, ticks, tilted lines. Neighbours turn opposite ways.
    private var turns = SIMD4(0.0, 0, 0, 0)
    /// Where the mouse is. The rings shift a little with it, the far ones less than the near ones.
    var pointer: CGPoint?
    private var lean = SIMD2(0.0, 0)
    private var morph = 0.0, arm = 0.0, intro = 0.35
    private var last: Date?
    private var pulse = 0, pulseAt = Date.distantPast

    init() {
        // Evenly spread directions in a shuffled order, so the first N points always cover the whole sphere.
        let golden = Double.pi * (3 - 5.0.squareRoot())
        points = (0..<Self.most).shuffled().enumerated().map { i, k in
            let y = 1 - Double(k) / Double(Self.most - 1) * 2, ring = (1 - y * y).squareRoot(), a = Double(k) * golden
            // Two populations: a bright shell, and a volume that thickens towards the centre.
            let r = i % 3 == 0 ? .random(in: 0.92...1) : 0.25 + pow(.random(in: 0...1), 0.7) * 0.7
            let (body, part) = Self.figure()
            return Point(home: [cos(a) * ring, y, sin(a) * ring], r: r, phase: .random(in: 0...Self.turn), body: body, part: part)
        }
    }

    private static func figure() -> (SIMD3<Double>, Part) {
        let u = Double.random(in: -1...1), th = Double.random(in: 0...turn), r = pow(Double.random(in: 0...1), 0.35), s = (1 - u * u).squareRoot()
        let d = SIMD3(r * s * cos(th), r * u, r * s * sin(th))
        func limb(_ a: SIMD2<Double>, _ b: SIMD2<Double>, _ radius: Double) -> SIMD3<Double> {
            let at = a + (b - a) * Double.random(in: 0...1)
            return [at.x + d.x * radius, at.y + d.y * radius * 0.6, d.z * radius]
        }
        switch Double.random(in: 0..<1) {
        case ..<0.15: return ([d.x * 0.16, -0.8 + d.y * 0.19, d.z * 0.16], .head)
        case ..<0.47: return ([d.x * 0.25 * (1 - 0.22 * (d.y * 0.5 + 0.5)), -0.25 + d.y * 0.36, d.z * 0.13], .torso)
        case ..<0.56: return (limb(leftShoulder, [-0.37, 0.04], 0.055), .leftArm)
        case ..<0.65: return (limb(rightShoulder, [0.37, 0.04], 0.055), .rightArm)
        case ..<0.825: return (limb([-0.11, 0.1], [-0.14, 0.96], 0.075), .leg)
        default: return (limb([0.11, 0.1], [0.14, 0.96], 0.075), .leg)
        }
    }

    func draw(_ ctx: inout GraphicsContext, _ box: CGSize, _ now: Date, _ look: Look) {
        let dt = min(max(now.timeIntervalSince(last ?? now), 0), 0.1), size = min(box.width, box.height)
        last = now
        guard size > 20 else { return }
        let c = CGPoint(x: box.width / 2, y: box.height / 2), R = size * Globe.ring, t = now.timeIntervalSinceReferenceDate.truncatingRemainder(dividingBy: 100_000)
        let v = look.visual, still = look.still

        // A mood set by a tool shapes the globe only at rest: working states always show through.
        let resting = v == .idle || v == .listening || v == .speaking
        let mood = resting ? Self.moods[look.mood] : nil
        var target = v.profile
        if let mood {
            for (i, want) in [mood.0, mood.1, mood.2, mood.3].enumerated() { if let want { target[i] += (want - target[i]) * look.weight } }
        }
        cur = still ? target : cur + (target - cur) * min(dt * 3, 1)
        let (spin, turbulence, glow) = (cur[0], cur[2], cur[3])
        intro = still ? 1 : min(1, intro + dt / 1.4)
        let ease = 1 - pow(1 - intro, 3)
        if !still {
            angle += spin * dt * look.pace
            let hurry = v == .waiting ? 0 : v == .listening ? 0.4 : 0.8 + spin * 1.6
            turns += SIMD4(0.16, -0.1, 0.045, -0.26) * (hurry * dt * look.pace)
            let near = pointer.map { SIMD2(($0.x - c.x) / size * 2, ($0.y - c.y) / size * 2) } ?? SIMD2(0, 0)
            lean += (near - lean) * min(dt * 3, 1)
        }
        closed += ((v == .waiting ? 1 : 0) - closed) * (still ? 1 : min(dt * 5, 1))
        // A quiet microphone must move the picture too, so soft sounds are lifted.
        let loud = v == .listening ? min(max(look.level.squareRoot() * 1.2 - 0.05, 0), 1) : v == .speaking ? look.level : 0
        voice += (loud - voice) * min(dt * (loud > voice ? 25 : 6), 1)  // up at once, down softly, like a needle
        func settle(_ value: inout Double, _ on: Bool) { value += ((on ? 1 : 0) - value) * (still ? 1 : min(dt * (on ? 10 : 5), 1)) }
        settle(&hear, v == .listening); settle(&tell, v == .speaking)
        let flare = max(hear, tell)
        if still { heard = heard.map { _ in voice } } else {
            heardAt += dt
            while heardAt > 0.04 { heardAt -= 0.04; heard.removeLast(); heard.insert(v == .listening ? voice : 0, at: 0) }
            waveAt += dt
            if v == .speaking, voice > 0.12, waveAt > 0.24 { waveAt = 0; waves.append([0, voice]) }
            waves = waves.map { [$0.x + dt / 1.2, $0.y] }.filter { $0.x < 1 }
        }
        if look.pulse != pulse { pulse = look.pulse; pulseAt = now }

        let tone = look.weight > 0.3 ? mood?.4 : nil
        let working = v == .thinking || v == .acting
        let main: RGB = switch v {
        case .waiting: Self.amber
        case .error: Self.danger
        case .offline: Self.faint
        default: tone ?? (resting || working ? look.primary : nil) ?? (look.gold ? Self.gold : Self.ion)
        }
        let hot: RGB = switch v {
        case .waiting: Self.amber
        case .error: Self.danger
        case .offline: Self.bright
        default: tone ?? look.secondary ?? (look.gold ? Self.pale : Self.bright)
        }

        // The few marks that matter stand out in the other colour.
        let mark: RGB = v == .offline ? Self.faint : v == .waiting ? Self.amber : look.gold ? Self.bright : Self.gold

        // While the user talks the rings are theirs, in the other colour.
        let rim = mix(main, mark, hear), rimHot = mix(hot, look.gold ? Self.white : Self.pale, hear)

        func circle(_ r: Double) -> Path { Path(ellipseIn: CGRect(x: c.x - r, y: c.y - r, width: r * 2, height: r * 2)) }
        func arc(_ r: Double, _ from: Double, _ length: Double) -> Path {
            Path { $0.addArc(center: c, radius: r, startAngle: .radians(from), endAngle: .radians(from + length), clockwise: length < 0) }
        }
        func at(_ a: Double, _ r: Double) -> CGPoint { CGPoint(x: c.x + cos(a) * r, y: c.y + sin(a) * r) }

        // Glow
        let talk = resting && look.mood == "speaking" && !still ? 0.05 * look.weight * abs(sin(t * 7)) : 0
        let sphere = max(1, R * 0.7 * cur[1] * ease * (1 + 0.08 * tell + (0.2 * tell + 0.05 * hear) * voice + talk))
        let breathe = still ? 0.5 : 0.5 + 0.5 * sin(t * (v == .idle ? 0.8 : 2.4))
        let boost = 1 + 0.9 * tell + 0.3 * hear + 0.8 * voice
        ctx.fill(circle(sphere * 1.5), with: .radialGradient(Gradient(stops: [
            .init(color: color(hot, 0.55 * glow * boost), location: 0), .init(color: color(main, 0.3 * glow * boost), location: 0.18),
            .init(color: color(main, min(0.6, 0.112 * glow * boost)), location: 0.6), .init(color: color(main, 0), location: 1),
        ]), center: c, startRadius: 0, endRadius: sphere * 1.5))

        // Particles, collected by colour and brightness: a few dozen fills instead of thousands.
        let wantMorph = look.human ? 1.0 : 0
        morph = still ? wantMorph : morph + min(max(wantMorph - morph, -dt / look.morph), dt / look.morph)
        let shape = morph * morph * (3 - 2 * morph)
        let facing = angle * (1 - shape) + (still ? 0 : 0.32 * sin(t * 0.5)) * shape, tilt = 0.38 * (1 - shape)
        let (cosA, sinA, cosT, sinT) = (cos(facing), sin(facing), cos(tilt), sin(tilt))
        let wave = still ? 0 : sin(t * 6)
        let wantArm: Double = switch look.pose {
        case "waving", "greeting": -2.35 + 0.3 * wave
        case "pointing": -1.5
        case "presenting": -1.15 + 0.05 * wave
        case "typing": -0.5 + 0.04 * wave
        default: 0
        }
        arm += (wantArm - arm) * (still ? 1 : min(dt * 6, 1))
        let nod = look.pose == "nodding" && !still ? 0.035 * sin(t * 5) : 0, shake = look.pose == "shaking_head" && !still ? 0.05 * sin(t * 6) : 0
        func swing(_ p: SIMD3<Double>, _ joint: SIMD2<Double>, _ a: Double) -> SIMD3<Double> {
            let x = p.x - joint.x, y = p.y - joint.y
            return [joint.x + x * cos(a) - y * sin(a), joint.y + x * sin(a) + y * cos(a), p.z]
        }

        let fine = min(1, max(0.55, size / 320))  // smaller points on a small globe
        let steps = 14
        var groups = [Path](repeating: Path(), count: steps * 3)  // main colour, hot colour, white
        for i in 0..<look.count {
            let p = points[i]
            let ripple = still ? 0 : 0.04 * hear * sin(t * 6 + p.r * 9) + 0.09 * tell * voice * sin(t * 9 - p.r * 9)  // inwards, outwards
            let wobble = still ? 0 : turbulence * sin(t * 3.1 + p.phase)
            var q = p.home * (p.r * (1 + wobble + ripple))
            if shape > 0.001 {
                var b = p.body
                switch p.part {
                case .rightArm where arm != 0: b = swing(b, Self.rightShoulder, arm)
                case .leftArm where look.pose == "typing": b = swing(b, Self.leftShoulder, -arm)
                case .head: b.y += nod; b.x += shake
                default: break
                }
                q += (b * (1.28 * (1 + wobble * 0.5)) - q) * shape
            }
            let x = q.x * cosA + q.z * sinA, z1 = -q.x * sinA + q.z * cosA
            let y = q.y * cosT - z1 * sinT, z = q.y * sinT + z1 * cosT
            let depth = (z + 1) / 2, reach = sphere * (0.82 + depth * 0.3), inner = 1 - p.r
            let alpha = (0.2 + depth * 0.8) * glow * (still ? 0.8 : 0.55 + 0.45 * sin(t * 1.7 + p.phase))
            let star = i % 37 == 0
            let s = (0.9 + depth * 1.5) * (inner > 0.5 ? 1.3 : 1) * (star ? 2.1 : 1) * fine
            let (group, a) = star ? (2, alpha * 1.4) : inner > 0.45 ? (1, alpha * 1.3) : (0, alpha)
            let step = min(max(Int(a * Double(steps)), 0), steps - 1)
            groups[group * steps + step].addRect(CGRect(x: c.x + x * reach - s / 2, y: c.y + y * reach - s / 2, width: s, height: s))
        }
        ctx.blendMode = .plusLighter
        for (i, path) in groups.enumerated() where !path.isEmpty {
            ctx.fill(path, with: .color(color([main, hot, Self.white][i / steps], (Double(i % steps) + 0.5) / Double(steps))))
        }

        // The bright heart. It dims as the points leave it to form the body.
        let heart = glow * (1 - 0.85 * shape)
        ctx.fill(circle(sphere * 0.42), with: .radialGradient(Gradient(stops: [
            .init(color: color(Self.white, 0.95 * heart * (0.8 + 0.2 * breathe)), location: 0), .init(color: color(Self.white, 0.7 * heart), location: 0.12),
            .init(color: color(hot, 0.45 * heart), location: 0.4), .init(color: color(main, 0), location: 1),
        ]), center: c, startRadius: 0, endRadius: sphere * 0.42))
        ctx.blendMode = .normal

        // Rings, from the inside out. Each layer leans towards the mouse a little more than the one below it.
        func layer(_ depth: Double, _ paint: (inout GraphicsContext) -> Void) {
            var g = ctx
            g.translateBy(x: lean.x * depth, y: lean.y * depth)
            g.blendMode = .plusLighter
            paint(&g)
        }

        // Two thin circles seen at an angle, like the frame of a gyroscope.
        layer(2) { g in
            for (i, slant) in [0.32, -0.5].enumerated() {
                let r = R * (0.66 + 0.03 * Double(i))
                var ring = CGAffineTransform(translationX: c.x, y: c.y).rotated(by: slant + turns[3] * (i == 0 ? 1 : -0.7)).scaledBy(x: 1, y: 0.34 + 0.1 * Double(i))
                let round = Path { $0.addArc(center: .zero, radius: r, startAngle: .zero, endAngle: .radians(Self.turn * ease), clockwise: false, transform: ring) }
                g.stroke(round, with: .color(color(rim, 0.3 * glow)), lineWidth: 1)
                ring = ring.rotated(by: turns[3] * 5)
                let spark = CGPoint(x: r, y: 0).applying(ring)
                g.fill(Path(ellipseIn: CGRect(x: spark.x - 1.8, y: spark.y - 1.8, width: 3.6, height: 3.6)), with: .color(color(i == 0 ? mark : hot, glow)))
            }
        }

        // The user's voice: a gold line of bars that starts at the top and runs down both sides, and rings that close in.
        if hear > 0.01 {
            layer(5) { g in
                for (i, level) in heard.enumerated() {
                    var bars = Path()
                    for side in [-1.0, 1] {
                        let a = -.pi / 2 + side * (Double(i) + 0.5) / Double(heard.count) * .pi, h = R * (0.007 + 0.1 * level) * ease
                        bars.addLines([at(a, R * 0.86 - h), at(a, R * 0.86 + h)])
                    }
                    g.stroke(bars, with: .color(color(level > 0.55 ? rimHot : rim, hear * (0.45 + 0.55 * min(1, level * 2)))),
                             style: StrokeStyle(lineWidth: max(2, R * 0.018), lineCap: .round))
                }
                guard !still else { return }
                for k in 0..<3 {
                    let way = (t * 0.6 + Double(k) / 3).truncatingRemainder(dividingBy: 1), from = R * 0.73, to = sphere * 0.8
                    g.stroke(circle(from + (to - from) * way), with: .color(color(rim, hear * sin(way * .pi) * (0.12 + 0.6 * voice))), lineWidth: 1.5)
                }
            }
        }

        // Jarvis's voice: a wave leaves the globe with every loud syllable.
        for wave in waves {
            let way = 1 - pow(1 - wave.x, 2)
            ctx.stroke(circle(sphere * 0.9 + (R * 1.2 - sphere * 0.9) * way), with: .color(color(hot, (1 - wave.x) * (0.5 + 0.5 * wave.y) * tell)),
                       lineWidth: (1 + 4 * wave.y * (1 - wave.x)) * fine)
        }

        // The scale. Its marks grow with Jarvis's voice.
        layer(3) { g in
            var minor = Path(), major = Path()
            for i in 0..<120 {
                let a = Double(i) / 120 * Self.turn - .pi / 2 + turns[2], big = i % 10 == 0
                let beat = 0.35 + 0.65 * abs(sin(t * (4 + Double(i % 7)) + Double(i) * 1.7))
                let length = (big ? 0.05 : 0.025) * ease + (still ? 0.12 : 0.24 * beat) * voice * tell
                let line = [at(a, R * 0.75), at(a, R * (0.75 + min(length, 0.12)))]
                if big { major.addLines(line) } else { minor.addLines(line) }
            }
            g.stroke(minor, with: .color(color(rim, (0.4 + 0.5 * flare) * glow)), lineWidth: 1)
            g.stroke(major, with: .color(color(rimHot, 0.95 * glow)), lineWidth: 1.5)
        }

        // Dashes of many lengths that travel round, a few of them in the other colour.
        layer(5) { g in
            var dashes = Path(), marks = Path(), a = 0.0
            for i in 0..<26 {
                let length = 0.05 + 0.17 * Double((i * 7 + 3) % 5) / 4, gap = 0.045 + 0.07 * Double((i * 5 + 1) % 4) / 3
                guard a + length < Self.turn * ease else { break }
                let from = a + turns[1]
                func dash(_ path: inout Path, _ start: CGPoint) {  // without a start point the arcs are joined by lines
                    path.move(to: start)
                    path.addArc(center: c, radius: R * 0.86, startAngle: .radians(from), endAngle: .radians(from + length), clockwise: false)
                }
                if i % 9 == 4 { dash(&marks, at(from, R * 0.86)) } else { dash(&dashes, at(from, R * 0.86)) }
                a += length + gap
            }
            g.stroke(dashes, with: .color(color(main, 0.42 * glow * (1 - hear))), style: StrokeStyle(lineWidth: max(1.5, R * 0.012), lineJoin: .bevel))
            g.stroke(marks, with: .color(color(mark, 0.95 * glow * (1 - hear))), style: StrokeStyle(lineWidth: max(1.5, R * 0.016), lineJoin: .bevel))
        }

        // The main band: three broken pieces with teeth. When Jarvis waits for an answer they close to a full circle.
        layer(8) { g in
            for (i, piece) in [(0.0, 2.15), (2.62, 1.35), (4.42, 1.3)].enumerated() {
                let start = piece.0 + (Double(i) * Self.turn / 3 - piece.0) * closed, length = (piece.1 + (Self.turn / 3 - 0.02 - piece.1) * closed) * ease
                let from = start + turns[0], broken = v == .error && i == 1, tint = broken ? Self.danger : rim
                g.stroke(arc(R, from, length), with: .color(color(tint, (broken ? 0.7 : 0.22) * glow)), style: StrokeStyle(lineWidth: R * 0.07))
                for edge in [0.963, 1.037] { g.stroke(arc(R * edge, from, length), with: .color(color(tint, 0.95 * glow)), lineWidth: 1.2) }
                var teeth = Path()
                for k in 1..<Int(length / 0.075) {
                    let a = from + Double(k) * 0.075
                    teeth.move(to: at(a, R * 0.975)); teeth.addLine(to: at(a, R * (k % 4 == 0 ? 1.03 : 1.005)))
                }
                g.stroke(teeth, with: .color(color(rimHot, 0.5 * glow)), lineWidth: 1)
                // A solid block closes one end, and one short arm reaches out.
                g.stroke(arc(R, from, 0.07 * ease), with: .color(color(i == 0 ? mark : tint, glow)), style: StrokeStyle(lineWidth: R * 0.07))
                let tip = from + length - 0.12
                let arm = [at(tip, R * 1.05), at(tip, R * 1.13), at(tip + 0.06, R * 1.17)]
                g.stroke(Path { $0.addLines(arm) },
                         with: .color(color(rimHot, 0.7 * glow * (1 - closed))), lineWidth: 1)
            }
            g.stroke(arc(R * 1.1, -turns[0] * 0.6 + 0.5, 1.1 * ease), with: .color(color(mark, 0.85 * glow)), lineWidth: 1.4)
            g.stroke(arc(R * 1.1, -turns[0] * 0.6 + 3.4, 0.7 * ease), with: .color(color(rim, 0.6 * glow)), lineWidth: 1.2)
        }

        guard !still else { return }
        if v == .thinking || v == .acting {  // a sweep runs round between the rings
            for i in 0..<14 {
                ctx.stroke(arc(R * 0.93, t * 3.2 - Double(i) * 0.09, 0.085), with: .color(color(hot, 0.85 * (1 - Double(i) / 14))), lineWidth: 2)
            }
        }
        let age = now.timeIntervalSince(pulseAt) / 0.8
        if age >= 0, age < 1 {
            ctx.stroke(circle(sphere * 0.4 + (R * 1.15 - sphere * 0.4) * (1 - pow(1 - age, 3))), with: .color(color(mark, 1 - age)), lineWidth: 2)
        }
    }
}

/// The dark room behind everything. The desktop shines through a little, and pools of light lie behind the globe, the
/// message field and the rail: Liquid Glass shows only what it can bend.
struct Backdrop: View {
    @Environment(Store.self) private var store
    @Environment(\.accessibilityReduceTransparency) private var solid
    /// Pages with text to read get less light in the middle.
    var calm = false

    var body: some View {
        let light = store.gold ? Color(hex: 0xC97A14) : Color(hex: 0x1C74E0), second = store.gold ? Color(hex: 0x1C74E0) : Color(hex: 0x3A4BE8)
        ZStack {
            if !solid { Behind() }
            LinearGradient(colors: [Ion.void, Ion.deep], startPoint: .top, endPoint: .bottom).opacity(solid ? 1 : 0.9)
            EllipticalGradient(colors: [light.opacity(0.42), light.opacity(0.1), .clear], center: UnitPoint(x: 0.5, y: 0.4), startRadiusFraction: 0, endRadiusFraction: 0.55).opacity(calm ? 0.3 : 1)
            EllipticalGradient(colors: [second.opacity(0.36), .clear], center: UnitPoint(x: 0, y: 0.5), startRadiusFraction: 0, endRadiusFraction: 0.3)
            EllipticalGradient(colors: [light.opacity(0.5), .clear], center: UnitPoint(x: 0.5, y: 1.06), startRadiusFraction: 0, endRadiusFraction: 0.42)
            Canvas { ctx, size in
                let horizon = size.height * 0.62, middle = size.width / 2, tint = store.gold ? Ion.gold : Ion.ion
                var grid = Path()
                for i in -14...14 {
                    grid.move(to: CGPoint(x: middle + Double(i) * 26, y: horizon))
                    grid.addLine(to: CGPoint(x: middle + Double(i) * 170, y: size.height))
                }
                for i in 1...12 {
                    let y = horizon + pow(Double(i) / 12, 2.2) * (size.height - horizon)
                    grid.move(to: CGPoint(x: 0, y: y)); grid.addLine(to: CGPoint(x: size.width, y: y))
                }
                ctx.stroke(grid, with: .linearGradient(Gradient(colors: [.clear, tint.opacity(0.05), tint.opacity(0.24)]),
                                                       startPoint: CGPoint(x: 0, y: horizon), endPoint: CGPoint(x: 0, y: size.height)), lineWidth: 1)
                for i in 0..<70 {  // fixed places, spread by the golden ratio
                    let n = Double(i), x = (n * 0.618034).truncatingRemainder(dividingBy: 1), y = (n * 0.381966 + n * n * 0.0137).truncatingRemainder(dividingBy: 1)
                    let s = 0.8 + (n * 0.27).truncatingRemainder(dividingBy: 1) * 1.4
                    ctx.fill(Path(ellipseIn: CGRect(x: x * size.width, y: y * size.height, width: s, height: s)), with: .color(Ion.bright.opacity(0.08 + s * 0.12)))
                }
            }
        }
        .ignoresSafeArea().accessibilityHidden(true)
    }

    /// The blurred desktop behind the window. It stays when another window comes to the front, so the room does not flicker.
    private struct Behind: NSViewRepresentable {
        func makeNSView(context: Context) -> NSVisualEffectView {
            let view = NSVisualEffectView()
            view.material = .hudWindow; view.blendingMode = .behindWindow; view.state = .active
            return view
        }
        func updateNSView(_ view: NSVisualEffectView, context: Context) {}
    }
}
