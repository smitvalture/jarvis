import CoreText
import SwiftUI

/// The look of Jarvis: a dark room with electric blue light. The values are those of ui/src/styles.css (:root).
enum Ion {
    static let void = Color(hex: 0x020611), deep = Color(hex: 0x04101F)
    static let panel = Color(hex: 0x061428).opacity(0.72), raised = Color(hex: 0x0C223E).opacity(0.82)
    static let line = Color(hex: 0x12304F), lineStrong = Color(hex: 0x1F4D7A)
    static let text = Color(hex: 0xE3F1FF), dim = Color(hex: 0x9CBCDB), faint = Color(hex: 0x7095BA)
    static let ion = Color(hex: 0x38B6FF), bright = Color(hex: 0xA8E2FF), ionDeep = Color(hex: 0x0F5C9C)
    static let amber = Color(hex: 0xFFB547), gold = Color(hex: 0xFFC04D), danger = Color(hex: 0xFF5C6C), ok = Color(hex: 0x4FE3A1)

    /// Loads the bundled fonts. Without them (swift run) the system fonts take over.
    static func registerFonts() {
        for url in Bundle.main.urls(forResourcesWithExtension: "woff2", subdirectory: "Fonts") ?? [] {
            CTFontManagerRegisterFontsForURL(url as CFURL, .process, nil)
        }
    }
}

extension Color {
    init(hex: UInt32) {
        self.init(.sRGB, red: Double(hex >> 16 & 255) / 255, green: Double(hex >> 8 & 255) / 255, blue: Double(hex & 255) / 255)
    }
}

extension Font {
    /// Headings and big numbers.
    static func display(_ size: CGFloat, relativeTo style: TextStyle = .title2) -> Font { .custom("ChakraPetch-SemiBold", size: size, relativeTo: style) }
    /// Labels, values, times.
    static func mono(_ size: CGFloat, medium: Bool = false) -> Font { .custom(medium ? "JetBrainsMono-Medium" : "JetBrainsMono-Regular", size: size, relativeTo: .callout) }
}

/// Small capitals above a group: a diamond, the title and a line that fades out.
struct BlockTitle: View {
    let title: String
    var aside = ""
    init(_ title: String, aside: String = "") { self.title = title; self.aside = aside }
    var body: some View {
        HStack(spacing: 8) {
            Rectangle().strokeBorder(Ion.ion).frame(width: 7, height: 7).rotationEffect(.degrees(45)).accessibilityHidden(true)
            Text(title.uppercased()).font(.mono(10, medium: true)).tracking(2).foregroundStyle(Ion.bright).fixedSize()
                .accessibilityLabel(title).accessibilityAddTraits(.isHeader)
            LinearGradient(colors: [Ion.lineStrong, .clear], startPoint: .leading, endPoint: .trailing).frame(height: 1).accessibilityHidden(true)
            if !aside.isEmpty { Text(aside).font(.mono(11)).foregroundStyle(Ion.dim).fixedSize() }
        }
    }
}

/// A titled group on the dark background.
struct Block<Content: View>: View {
    let title: String
    var aside = ""
    @ViewBuilder let content: Content
    init(_ title: String, aside: String = "", @ViewBuilder content: () -> Content) { self.title = title; self.aside = aside; self.content = content() }
    var body: some View {
        VStack(alignment: .leading, spacing: 10) { BlockTitle(title, aside: aside); content }
            .frame(maxWidth: .infinity, alignment: .leading)
    }
}

extension View {
    /// A quiet panel for content that belongs to a page.
    func panel(edge: Color = Ion.lineStrong, padding: CGFloat = 14) -> some View {
        self.padding(padding).background(Ion.panel, in: .rect(cornerRadius: 12)).overlay { RoundedRectangle(cornerRadius: 12).strokeBorder(edge) }
    }

    /// Apple's Liquid Glass, for the few things that float: the message field, the rail, the cards around the globe.
    /// Never on text that is read for long, and never on top of other glass. Older systems get a frosted panel.
    @ViewBuilder func glassy(_ shape: some InsettableShape, tint: Color? = nil, interactive: Bool = false) -> some View {
        if #available(macOS 26, *) {
            glassEffect(.regular.tint(tint).interactive(interactive), in: shape)
        } else {
            background(.ultraThinMaterial, in: shape).background((tint ?? .clear).opacity(0.4), in: shape).overlay { shape.strokeBorder(.white.opacity(0.18)) }
        }
    }

    /// Glass pieces near each other share one light.
    @ViewBuilder func glassGroup() -> some View {
        if #available(macOS 26, *) { GlassEffectContainer { self } } else { self }
    }
}

struct IonButton: ButtonStyle {
    enum Kind { case plain, primary, attention, danger }
    var kind = Kind.plain
    @Environment(\.isEnabled) private var enabled
    @State private var over = false

    func makeBody(configuration: Configuration) -> some View {
        let color: Color = switch kind { case .plain: over ? Ion.ion : Ion.lineStrong; case .primary: Ion.ion; case .attention: Ion.amber; case .danger: Ion.danger }
        let filled = kind == .primary || kind == .attention || (kind == .danger && over)
        configuration.label
            .font(.mono(12, medium: true)).lineLimit(1)
            .foregroundStyle(filled ? Ion.void : kind == .danger ? Ion.danger : over ? Ion.bright : Ion.text)
            .padding(.horizontal, 12).frame(minHeight: 30)
            .background(filled ? color.opacity(over ? 0.85 : 1) : kind == .danger ? Ion.danger.opacity(0.13) : .white.opacity(over ? 0.12 : 0.07), in: .capsule)
            .overlay { Capsule().strokeBorder(filled ? .clear : color.opacity(0.7)) }
            .shadow(color: over && enabled ? color.opacity(0.5) : .clear, radius: 6)
            .opacity(enabled ? 1 : 0.4)
            .scaleEffect(configuration.isPressed ? 0.97 : 1)
            .contentShape(.capsule)
            .onHover { over = $0 }
            .animation(.easeOut(duration: 0.12), value: over)
    }
}

extension ButtonStyle where Self == IonButton {
    static var ion: IonButton { IonButton() }
    static func ion(_ kind: IonButton.Kind) -> IonButton { IonButton(kind: kind) }
}

/// A text field on the dark background.
struct IonField: ViewModifier {
    @FocusState private var focused: Bool
    func body(content: Content) -> some View {
        content.textFieldStyle(.plain).font(.system(size: 14)).foregroundStyle(Ion.text).focused($focused)
            .padding(.horizontal, 10).padding(.vertical, 7)
            .background(Ion.panel, in: .rect(cornerRadius: 9)).overlay { RoundedRectangle(cornerRadius: 9).strokeBorder(focused ? Ion.ion : Ion.lineStrong) }
    }
}
extension View { func ionField() -> some View { modifier(IonField()) } }

/// A thin bar for a share of something. It turns amber when it is nearly full.
struct Meter: View {
    let label: String, value: String, percent: Double?
    init(_ label: String, _ value: String, percent: Double?) { self.label = label; self.value = value; self.percent = percent }
    var body: some View {
        let share = min(max(percent ?? 0, 0), 100) / 100, hot = share >= 0.85
        VStack(spacing: 5) {
            HStack {
                Text(label).font(.mono(11)).foregroundStyle(Ion.dim)
                Spacer()
                Text(value).font(.mono(12, medium: true)).foregroundStyle(hot ? Ion.amber : Ion.text)
            }
            Rectangle().fill(.white.opacity(0.14)).frame(height: 4).overlay(alignment: .leading) {
                GeometryReader { g in
                    Rectangle().fill(hot ? AnyShapeStyle(Ion.amber) : AnyShapeStyle(LinearGradient(colors: [Ion.ionDeep, Ion.bright], startPoint: .leading, endPoint: .trailing)))
                        .frame(width: g.size.width * share)
                }
            }
            .clipShape(.capsule)
        }
        .accessibilityElement(children: .ignore).accessibilityLabel(label).accessibilityValue(value + (hot ? ", nearly full" : ""))
    }
}

/// The frame every screen beside the chat uses: a title, room for a few controls, and content that scrolls.
struct ScreenPage<Controls: View, Content: View>: View {
    let title: String
    @ViewBuilder let controls: Controls
    @ViewBuilder let content: Content
    init(_ title: String, @ViewBuilder controls: () -> Controls = { EmptyView() }, @ViewBuilder content: () -> Content) {
        self.title = title; self.controls = controls(); self.content = content()
    }
    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            HStack(spacing: 10) {
                Text(title).font(.display(24)).foregroundStyle(Ion.text).accessibilityAddTraits(.isHeader)
                Spacer()
                controls
            }
            .padding(.horizontal, 28).padding(.top, 20).padding(.bottom, 14)
            ScrollView {
                VStack(alignment: .leading, spacing: 24) { content }
                    .frame(maxWidth: 1000, alignment: .leading)
                    .padding(.horizontal, 28).padding(.bottom, 28)
                    .frame(maxWidth: .infinity)
            }
        }
        .foregroundStyle(Ion.text)
    }
}
