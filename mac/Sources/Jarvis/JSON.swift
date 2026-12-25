import Foundation

/// A tolerant view of the core's messages: `desk.todos.items`. A missing field reads as null, never as a crash.
@dynamicMemberLookup
nonisolated enum JSON: Equatable, Sendable {
    case null, bool(Bool), number(Double), string(String), array([JSON]), object([String: JSON])

    init(_ any: Any?) {
        switch any {
        case let v as JSON: self = v
        case let v as NSNumber where CFGetTypeID(v) == CFBooleanGetTypeID(): self = .bool(v.boolValue)
        case let v as NSNumber: self = .number(v.doubleValue)
        case let v as String: self = .string(v)
        case let v as [Any]: self = .array(v.map { JSON($0) })
        case let v as [String: Any]: self = .object(v.mapValues { JSON($0) })
        default: self = .null
        }
    }

    init?(text: String) {
        guard let any = try? JSONSerialization.jsonObject(with: Data(text.utf8)) else { return nil }
        self.init(any)
    }

    subscript(key: String) -> JSON { if case .object(let o) = self { o[key] ?? .null } else { .null } }
    subscript(dynamicMember key: String) -> JSON { self[key] }

    var string: String? { if case .string(let v) = self { v } else { nil } }
    var str: String { string ?? "" }
    var double: Double? { if case .number(let v) = self { v } else { nil } }
    var int: Int { double.flatMap { Int(exactly: $0.rounded()) } ?? 0 }
    var bool: Bool { if case .bool(let v) = self { v } else { false } }
    var array: [JSON] { if case .array(let v) = self { v } else { [] } }
    var object: [String: JSON] { if case .object(let v) = self { v } else { [:] } }
    var strings: [String] { array.compactMap(\.string) }
    var isNull: Bool { self == .null }

    /// Object entries in a steady order, without the ones that are null.
    var entries: [(key: String, value: JSON)] {
        object.filter { !$0.value.isNull }.sorted { $0.key < $1.key }.map { ($0.key, $0.value) }
    }

    var any: Any {
        switch self {
        case .null: NSNull()
        case .bool(let v): v
        case .number(let v): Int(exactly: v).map { $0 as Any } ?? v
        case .string(let v): v
        case .array(let v): v.map(\.any)
        case .object(let v): v.mapValues(\.any)
        }
    }

    func encoded(pretty: Bool = false) -> String {
        var options: JSONSerialization.WritingOptions = [.fragmentsAllowed, .sortedKeys, .withoutEscapingSlashes]
        if pretty { options.insert(.prettyPrinted) }
        guard let data = try? JSONSerialization.data(withJSONObject: any, options: options) else { return "null" }
        return String(decoding: data, as: UTF8.self)
    }
}

nonisolated extension JSON: ExpressibleByStringLiteral, ExpressibleByBooleanLiteral, ExpressibleByIntegerLiteral,
    ExpressibleByFloatLiteral, ExpressibleByArrayLiteral, ExpressibleByDictionaryLiteral, ExpressibleByNilLiteral {
    init(stringLiteral value: String) { self = .string(value) }
    init(booleanLiteral value: Bool) { self = .bool(value) }
    init(integerLiteral value: Int) { self = .number(Double(value)) }
    init(floatLiteral value: Double) { self = .number(value) }
    init(arrayLiteral elements: JSON...) { self = .array(elements) }
    init(dictionaryLiteral elements: (String, JSON)...) { self = .object(Dictionary(elements) { $1 }) }
    init(nilLiteral: ()) { self = .null }
}
