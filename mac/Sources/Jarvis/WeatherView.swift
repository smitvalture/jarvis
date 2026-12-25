import Charts
import SwiftUI

/// The weather where the user is, or in a city they look up: now, what to watch out for, the day, the week, the air.
struct WeatherView: View {
    @Environment(Store.self) private var store
    @State private var query = ""
    @State private var place = ""  // empty means the user's own place
    @State private var metric = true

    private struct Ask: Equatable { let online: Bool, place: String, metric: Bool }

    var body: some View {
        let report = store.weather
        ScreenPage("Weather") {
            TextField("City", text: $query, prompt: Text("Another city")).ionField().frame(width: 170).onSubmit { place = clean }
            Button { place = clean } label: { Image(systemName: "magnifyingglass") }
                .buttonStyle(.ion).disabled(clean.isEmpty).help("Look up").accessibilityLabel("Look up")
            if !place.isEmpty { Button("My location") { query = ""; place = "" }.buttonStyle(.ion) }
            Button(metric ? "°C" : "°F") { metric.toggle() }.buttonStyle(.ion)
                .help(metric ? "Switch to Fahrenheit and miles" : "Switch to Celsius and kilometres")
                .accessibilityLabel(metric ? "Switch to Fahrenheit and miles" : "Switch to Celsius and kilometres")
            Button { load(fresh: true) } label: { Image(systemName: "arrow.clockwise") }
                .buttonStyle(.ion).disabled(!store.online || store.weatherLoading).help("Refresh").accessibilityLabel("Refresh")
        } content: {
            if !store.weatherError.isEmpty {
                Label(store.weatherError, systemImage: "exclamationmark.triangle").foregroundStyle(Ion.amber).textSelection(.enabled)
            }
            if !report.isNull {
                Now(report: report)
                notes(report)
                day(report)
                Block("Seven days") { Week(days: Array(report.daily.array.prefix(7))) }
                Block("Air") { AirBlock(air: report.air) }
                more(report)
                Text(report.source.str).font(.footnote).foregroundStyle(Ion.faint)
            } else if store.weatherError.isEmpty {
                Text(store.online ? "Looking at the sky…" : "Not connected.").foregroundStyle(Ion.dim)
            }
        }
        .task(id: Ask(online: store.online, place: place, metric: metric)) {
            while !Task.isCancelled && store.online {
                load()
                try? await Task.sleep(for: .seconds(600))
            }
        }
    }

    private var clean: String { String(query.trimmingCharacters(in: .whitespaces).prefix(200)) }

    private func load(fresh: Bool = false) {
        store.weatherLoading = store.send("weather.get", ["location": .string(place), "units": metric ? "metric" : "imperial", "fresh": .bool(fresh)])
    }

    @ViewBuilder private func notes(_ report: JSON) -> some View {
        let alerts = report.alerts.array.prefix(3), advice = report.advisories.array
        if !alerts.isEmpty || !advice.isEmpty {
            VStack(spacing: 8) {
                ForEach(Array(alerts.enumerated()), id: \.offset) { _, a in Note(title: a.source.str, text: a.title.str, color: Ion.danger) }
                ForEach(Array(advice.enumerated()), id: \.offset) { _, a in
                    Note(title: a.title.str, text: a.text.str, color: a.level.string == "warning" ? Ion.danger : a.level.string == "caution" ? Ion.amber : Ion.ion)
                }
            }
        }
    }

    private func day(_ report: JSON) -> some View {
        let hours = report.today.array, now = HourLine.hour(report.current.time.str), today = report.daily.array.first ?? .null
        let wet = hours.max { ($0.precip_chance.double ?? 0) < ($1.precip_chance.double ?? 0) } ?? .null
        return Block("Today") {
            HourLine(title: "Temperature", value: num(report.current.temperature) + "°", unit: "°", hours: hours, key: "temperature", now: now, height: 170)
            HourLine(title: "Chance of rain", value: percent(today.precip_chance), unit: "%", hours: hours, key: "precip_chance", now: now, range: 0...100, height: 64)
            Text("Sunrise \(clock(today.sunrise)), sunset \(clock(today.sunset))."
                 + ((wet.precip_chance.double ?? 0) >= 20 ? " Rain is most likely at \(clock(wet.time))." : ""))
                .font(.callout).foregroundStyle(Ion.dim)
        }
    }

    private func more(_ report: JSON) -> some View {
        let c = report.current, u = report.units, today = report.daily.array.first ?? .null, hours = report.today.array, now = HourLine.hour(c.time.str)
        return DisclosureGroup {
            VStack(alignment: .leading, spacing: 20) {
                Facts([("Humidity", percent(c.humidity)), ("Dew point", num(c.dew_point) + "°"), ("Clouds", percent(c.cloud_cover)),
                       ("Wind", "\(num(c.wind_speed)) \(u.wind.str) \(c.wind_compass.str), \(num(c.wind_direction))°"), ("Gusts", "\(num(c.wind_gusts)) \(u.wind.str)"),
                       ("Rain now", "\(num(c.precipitation, 1)) \(u.precipitation.str)"), ("Rain today", "\(num(today.precip_sum, 1)) \(u.precipitation.str)"),
                       ("Pressure", "\(num(c.pressure)) \(u.pressure.str)"), ("Visibility", "\(num(c.visibility_km, 1)) km"), ("Daylight", "\(num(today.daylight_hours, 1)) h")])
                LazyVGrid(columns: [GridItem(.adaptive(minimum: 300), spacing: 28)], alignment: .leading, spacing: 20) {
                    HourLine(title: "Feels like", value: num(c.feels_like) + "°", unit: "°", hours: hours, key: "feels_like", now: now)
                    HourLine(title: "Humidity", value: percent(c.humidity), unit: "%", hours: hours, key: "humidity", now: now)
                    HourLine(title: "UV, highest \(num(today.uv_max))", value: num(c.uv_index, 1), unit: "", digits: 1, hours: hours, key: "uv_index", now: now, range: 0...11)
                    HourLine(title: "Air quality, US scale", value: num(report.air.us_aqi), unit: "", hours: hours, key: "us_aqi", now: now, range: 0...50)
                }
            }
        } label: { BlockTitle("More") }
        .disclosureGroupStyle(RowDisclosure())
    }
}

/// "07:12" out of "2026-12-25T07:12".
private func clock(_ iso: JSON) -> String { iso.string.map { String($0.dropFirst(11).prefix(5)) } ?? "–" }

private struct Now: View {
    let report: JSON

    var body: some View {
        let c = report.current, today = report.daily.array.first ?? .null
        VStack(alignment: .leading, spacing: 18) {
            Text(report.place.name.str + (["ip": ", found by your network", "settings": ", your saved place"][report.place.source.str] ?? "")
                 + ", updated \(clock(report.fetched_at))").font(.callout).foregroundStyle(Ion.dim)
            HStack(alignment: .center, spacing: 20) {
                Text(num(c.temperature) + report.units.temperature.str).font(.display(60, relativeTo: .largeTitle)).foregroundStyle(Ion.bright)
                    .shadow(color: Ion.ion.opacity(0.5), radius: 14)
                VStack(alignment: .leading, spacing: 4) {
                    Text(c.condition.str).font(.title2)
                    Text("Feels like \(num(c.feels_like))°. Today \(num(today.low))° to \(num(today.high))°.").foregroundStyle(Ion.dim)
                }
            }
            .accessibilityElement(children: .combine)
            Facts([("Rain today", percent(today.precip_chance)), ("Wind", "\(num(c.wind_speed)) \(report.units.wind.str) \(c.wind_compass.str)"),
                   ("UV", [num(c.uv_index, 1), c.uv_category.str.lowercased()].filter { !$0.isEmpty }.joined(separator: ", ")),
                   ("Air", AirIndex(report.air).map { $0.category } ?? "–")])
        }
    }
}

/// Small labelled values that wrap to the width there is.
private struct Facts: View {
    let items: [(String, String)]
    init(_ items: [(String, String)]) { self.items = items }

    var body: some View {
        LazyVGrid(columns: [GridItem(.adaptive(minimum: 130), spacing: 20, alignment: .topLeading)], alignment: .leading, spacing: 14) {
            ForEach(items, id: \.0) { label, value in
                VStack(alignment: .leading, spacing: 3) {
                    Text(label).font(.mono(11)).foregroundStyle(Ion.dim)
                    Text(value).font(.mono(14, medium: true)).fixedSize(horizontal: false, vertical: true)
                }
                .accessibilityElement(children: .combine)
            }
        }
    }
}

private struct Note: View {
    let title: String, text: String, color: Color
    var body: some View {
        VStack(alignment: .leading, spacing: 3) {
            Text(title).font(.headline).foregroundStyle(color)
            Text(text).fixedSize(horizontal: false, vertical: true)
        }
        .textSelection(.enabled)
        .frame(maxWidth: .infinity, alignment: .leading)
        .panel(edge: color.opacity(0.6), padding: 12)
        .accessibilityElement(children: .combine)
    }
}

/// One reading over the day, midnight to midnight, with a line at the present hour. Point at it to read an hour.
struct HourLine: View {
    let title: String, value: String, unit: String
    var digits = 0
    let hours: [JSON], key: String, now: Double
    var range: ClosedRange<Double>?  // the least the scale shows; without it the line fills the height
    var height: CGFloat = 84
    @State private var pointed: Double?

    struct Point: Equatable { let hour: Double, value: Double }

    /// 14.5 out of "2026-12-25T14:30".
    static func hour(_ iso: String) -> Double {
        let parts = iso.dropFirst(11).prefix(5).split(separator: ":").compactMap { Double($0) }
        return (parts.first ?? 0) + (parts.count > 1 ? parts[1] / 60 : 0)
    }

    static func points(_ hours: [JSON], _ key: String) -> [Point] {
        hours.compactMap { h in h[key].double.map { Point(hour: hour(h.time.str), value: $0) } }
    }

    static func scale(_ points: [Point], _ range: ClosedRange<Double>?) -> ClosedRange<Double> {
        let values = points.map(\.value), low = values.min() ?? 0, high = values.max() ?? 1
        guard let range else { return (low - 1.5)...(high + 1.5) }
        return min(range.lowerBound, low)...max(range.upperBound, high)
    }

    var body: some View {
        let points = Self.points(hours, key)
        let shown = pointed.flatMap { at in points.min { abs($0.hour - at) < abs($1.hour - at) } }
        VStack(alignment: .leading, spacing: 6) {
            HStack {
                Text(title).foregroundStyle(Ion.dim)
                Spacer()
                Text(shown.map { "\(time($0)), \(text($0))" } ?? value)
            }
            .font(.mono(11, medium: true))
            if points.count < 2 { Text("No hourly readings.").font(.callout).foregroundStyle(Ion.dim) } else { chart(points, shown) }
        }
        .accessibilityElement(children: .ignore)
        .accessibilityLabel(title).accessibilityValue(spoken(points))
    }

    private func chart(_ points: [Point], _ shown: Point?) -> some View {
        let scale = Self.scale(points, range)
        return Chart {
            ForEach(points, id: \.hour) { p in
                AreaMark(x: .value("Hour", p.hour), yStart: .value("Base", scale.lowerBound), yEnd: .value(title, p.value))
                    .foregroundStyle(LinearGradient(colors: [Ion.ion.opacity(0.28), Ion.ion.opacity(0.02)], startPoint: .top, endPoint: .bottom))
                LineMark(x: .value("Hour", p.hour), y: .value(title, p.value)).foregroundStyle(Ion.ion).lineStyle(StrokeStyle(lineWidth: 2, lineCap: .round))
            }
            RuleMark(x: .value("Now", now)).foregroundStyle(Ion.dim).lineStyle(StrokeStyle(lineWidth: 1, dash: [3, 3]))
            if let shown {
                RuleMark(x: .value("Hour", shown.hour)).foregroundStyle(Ion.bright).lineStyle(StrokeStyle(lineWidth: 1))
                PointMark(x: .value("Hour", shown.hour), y: .value(title, shown.value)).foregroundStyle(Ion.bright)
            }
        }
        .chartXScale(domain: 0...24).chartYScale(domain: scale)
        .chartXAxis {
            AxisMarks(values: [0, 6, 12, 18, 24]) { mark in
                AxisGridLine().foregroundStyle(Ion.line)
                AxisValueLabel(anchor: mark.index == 0 ? .topLeading : mark.index == 4 ? .topTrailing : .top) {
                    Text(verbatim: String(format: "%02d", mark.as(Int.self) ?? 0)).font(.mono(10)).foregroundStyle(Ion.dim)
                }
            }
        }
        .chartYAxis {
            AxisMarks(position: .leading, values: .automatic(desiredCount: height > 100 ? 4 : 2)) { mark in
                AxisGridLine().foregroundStyle(Ion.line)
                AxisValueLabel { Text("\(num(.number(mark.as(Double.self) ?? 0)))\(unit)").font(.mono(10)).foregroundStyle(Ion.dim).frame(width: 34, alignment: .trailing) }
            }
        }
        .chartXSelection(value: $pointed)
        .frame(height: height)
    }

    private func time(_ p: Point) -> String { String(format: "%02d:%02d", Int(p.hour), Int((p.hour * 60).rounded()) % 60) }
    private func text(_ p: Point) -> String { num(.number(p.value), digits) + unit }

    private func spoken(_ points: [Point]) -> String {
        guard let low = points.min(by: { $0.value < $1.value }), let high = points.max(by: { $0.value < $1.value }) else { return "No hourly readings" }
        return "\(value). Lowest \(text(low)) at \(time(low)), highest \(text(high)) at \(time(high))"
    }
}

private struct Week: View {
    let days: [JSON]

    var body: some View {
        let low = days.compactMap(\.low.double).min() ?? 0, high = days.compactMap(\.high.double).max() ?? 1, span = max(high - low, 1)
        Grid(alignment: .leading, horizontalSpacing: 16, verticalSpacing: 12) {
            ForEach(Array(days.enumerated()), id: \.offset) { i, d in
                GridRow {
                    Text(i == 0 ? "Today" : Self.weekday(d.date.str)).fixedSize()
                    Text(d.condition.str).foregroundStyle(Ion.dim).lineLimit(1).help(d.condition.str)
                    Text(num(d.low) + "°").font(.mono(13)).foregroundStyle(Ion.dim).gridColumnAlignment(.trailing)
                    GeometryReader { g in
                        let from = ((d.low.double ?? low) - low) / span, to = ((d.high.double ?? high) - low) / span
                        Rectangle().fill(LinearGradient(colors: [Ion.ion, Ion.amber], startPoint: .leading, endPoint: .trailing))
                            .frame(width: max(3, g.size.width * (to - from))).offset(x: g.size.width * from)
                    }
                    .frame(height: 4).background(Ion.line).frame(minWidth: 60).accessibilityHidden(true)
                    Text(num(d.high) + "°").font(.mono(13, medium: true))
                    Text("\(percent(d.precip_chance)) rain").font(.mono(11)).foregroundStyle(Ion.dim).fixedSize()
                    Text("\(clock(d.sunrise)) to \(clock(d.sunset))").font(.mono(11)).foregroundStyle(Ion.dim).fixedSize()
                        .help("Sunrise and sunset").accessibilityLabel("Sunrise \(clock(d.sunrise)), sunset \(clock(d.sunset))")
                }
            }
        }
    }

    static func weekday(_ date: String) -> String {
        var style = Date.FormatStyle.dateTime.weekday(.wide)
        style.timeZone = .gmt
        return (try? Date(date + "T12:00:00Z", strategy: .iso8601))?.formatted(style) ?? date
    }
}

/// The air quality index a place reads by default (the Indian scale in India), or else the US one.
struct AirIndex {
    let label: String, category: String, advice: String
    let value: Double, color: Color, estimated: Bool

    init?(_ air: JSON) {
        let p = air.primary
        if let v = p.value.double {
            label = p.label.str; category = p.category.str; advice = p.advice.str.isEmpty ? air.advice.str : p.advice.str
            value = v; color = Self.color(p.id.str, v); estimated = p.estimated.bool
        } else if let v = air.us_aqi.double {
            label = "US AQI"; category = air.category.str; advice = air.advice.str
            value = v; color = Self.color("us", v); estimated = false
        } else { return nil }
    }

    // The standard colours of the index: here the colour is the meaning, so it does not follow the theme.
    private static let colors: [UInt32] = [0x3DDC84, 0xFFD84A, 0xFF9A3C, 0xFF5A5A, 0xB56BFF, 0xC0395A]
    private static let steps: [String: [Double]] = ["in": [50, 100, 200, 300, 400], "eu": [20, 40, 60, 80, 100]]

    static func color(_ scale: String, _ value: Double) -> Color {
        let band = (steps[scale] ?? [50, 100, 150, 200, 300]).firstIndex { value <= $0 } ?? 5
        return Color(hex: colors[band])
    }
}

private struct AirBlock: View {
    let air: JSON

    var body: some View {
        if let main = AirIndex(air) {
            HStack(spacing: 14) {
                Rectangle().fill(main.color).frame(width: 4, height: 44).accessibilityHidden(true)
                Text(num(.number(main.value))).font(.display(36, relativeTo: .title))
                VStack(alignment: .leading, spacing: 2) {
                    Text(main.category + (main.estimated ? ", estimated" : ""))
                    Text(main.label).font(.mono(11)).foregroundStyle(Ion.dim)
                }
            }
            .accessibilityElement(children: .combine)
            if !main.advice.isEmpty { Text(main.advice).foregroundStyle(Ion.dim).fixedSize(horizontal: false, vertical: true) }
        }
        if air.isNull { Text("No air quality readings for this place right now.").foregroundStyle(Ion.dim) } else {
            DisclosureGroup("What is in the air") { details }.disclosureGroupStyle(RowDisclosure())
        }
    }

    private var details: some View {
        let indian = air.primary_scale.string == "in", station = air.source.kind.string == "station"
        return VStack(alignment: .leading, spacing: 16) {
            Grid(alignment: .leading, horizontalSpacing: 24, verticalSpacing: 8) {
                GridRow { Text("Substance"); Text("Level"); Text(indian ? "Index, India" : "Index, US") }.font(.mono(11)).foregroundStyle(Ion.dim)
                ForEach(air.pollutants.array, id: \.key.str) { p in
                    let own = indian ? p.in_aqi.double : nil, index = own ?? p.us_aqi.double
                    GridRow {
                        Text(p.label.str + (p.label == air.dominant ? ", the main one" : ""))
                        Text("\(num(p.value, (p.value.double ?? 10) < 10 ? 1 : 0)) \(p.unit.str)").font(.mono(12))
                        mark(index, scale: own == nil ? "us" : "in")
                    }
                }
            }
            if air.scales.array.contains(where: { $0.value.double != nil }) {
                Grid(alignment: .leading, horizontalSpacing: 24, verticalSpacing: 8) {
                    ForEach(air.scales.array.filter { $0.value.double != nil }, id: \.id.str) { s in
                        GridRow {
                            Text(s.label.str)
                            mark(s.value.double, scale: s.id.str)
                            Text(s.category.str + (s.estimated.bool ? ", estimated" : "")).foregroundStyle(Ion.dim)
                        }
                    }
                }
            }
            Help("Next 24 hours on the US scale: \(num(air.low_24h)) to \(num(air.peak_24h)). " + (station
                ? "Measured at \(air.source.station.string ?? "a station")\(air.source.distance_km.double.map { ", \(num(.number($0))) km away" } ?? "")."
                : "Worked out for this area, not measured in your street. With a key for an air quality station, added on the Desk, you get measured values."))
        }
    }

    private func mark(_ value: Double?, scale: String) -> some View {
        HStack(spacing: 6) {
            if let value { Rectangle().fill(AirIndex.color(scale, value)).frame(width: 8, height: 8).accessibilityHidden(true) }
            Text(value.map { num(.number($0)) } ?? "–").font(.mono(12))
        }
    }
}
