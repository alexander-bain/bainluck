import SwiftUI

extension Notification.Name {
    static let devSourcesOverlayDidChange11920 = Notification.Name("BainLuck.DevSourcesOverlayDidChange11920")
}

private struct DevSourcesOverlayKey11920: EnvironmentKey {
    static let defaultValue: Bool? = nil
}

extension EnvironmentValues {
    var devSourcesOverlay11920: Bool? {
        get { self[DevSourcesOverlayKey11920.self] }
        set { self[DevSourcesOverlayKey11920.self] = newValue }
    }
}

/// Hidden owner-only dev setting (`#11920` rev 2, Dev Signal C, iOS counterpart to web `?dev=sources`):
/// - Default `false` (`off`), visible ONLY to the owner account (`GroupingMachineryGate12288.isOwnerUser`).
/// - Non-owner and signed-out readers ALWAYS evaluate `false`, so single-source, multi-source, and
///   settled cards remain indistinguishable on their face in the public product.
enum DevSourcesOverlay11920 {
    private static let defaultsPrefix = "bainluck_owner_dev_sources_overlay_"

    nonisolated static func defaultsName(for user: AuthUser) -> String {
        "\(defaultsPrefix)\(user.id)"
    }

    nonisolated static func isSwitchEnabled(
        for user: AuthUser? = GroupingMachineryGate12288.activeUser,
        defaults: UserDefaults = .standard
    ) -> Bool {
        guard let user, GroupingMachineryGate12288.isOwnerUser(user) else { return false }
        return defaults.bool(forKey: defaultsName(for: user))
    }

    nonisolated static func setSwitchEnabled(
        _ enabled: Bool,
        for user: AuthUser?,
        defaults: UserDefaults = .standard
    ) {
        guard let user, GroupingMachineryGate12288.isOwnerUser(user) else { return }
        defaults.set(enabled, forKey: defaultsName(for: user))
        NotificationCenter.default.post(name: .devSourcesOverlayDidChange11920, object: nil)
    }

    nonisolated static func badgeText(for mark: SourceMark) -> String {
        switch mark.state {
        case .settled:
            return "Settled"
        case .blend, .single:
            if let total = mark.dev?.of, total > 0 {
                return "\(mark.sources.count) of \(total) sources"
            }
            let noun = mark.sources.count == 1 ? "source" : "sources"
            return "\(mark.sources.count) \(noun)"
        case .none, .unknown:
            return ""
        }
    }

    nonisolated static func sheetSummaryLines(for mark: SourceMark) -> [String] {
        var out: [String] = []
        let label = badgeText(for: mark)
        if !label.isEmpty {
            out.append(label)
        }
        if let missing = mark.dev?.missing, !missing.isEmpty {
            let named = missing.map { SourceLabels.label(for: $0) ?? $0 }
            out.append("Missing: \(named.joined(separator: ", "))")
        }
        if let weights = mark.dev?.weights, !weights.isEmpty {
            let parts = mark.sources.compactMap { src -> String? in
                guard let w = weights[src.key] else { return nil }
                return "\(src.name) \(Int((w * 100).rounded()))%"
            }
            if !parts.isEmpty {
                out.append("Weights: \(parts.joined(separator: " · "))")
            }
        }
        return out
    }
}

/// #12581 / 137-A — the source mark (Alex, Nov 3, recorded on #11920; the glyph
/// is the ⓘ ring, 139-A, Nov 11): one quiet ⓘ after a number, the same on every
/// row whatever stands behind it. A tap opens "Where this number comes from".
///
/// The decision is the initialiser (the `PriceAgeMarkView` shape): nil when the
/// served mark has nothing to say, so "does this row draw a mark?" is a value a
/// test can assert.
struct SourceMarkButton: View {
    let mark: SourceMark
    /// The number the mark follows, as the row prints it; the sheet repeats it.
    let number: Double?
    /// Exact rounded whole percent printed by the card/row (e.g. pair/bundle rounding `86` when `number` is `0.865`).
    var renderedPercent: Int? = nil
    /// Optional team or competitor name when the card shows two sides (#12989 follow-up).
    let subject: String?
    /// Optional row caption / market label under `subject` when multiple rows share the same subject (#13113 follow-up).
    let subtitle: String?
    /// True when the tapped number is a finished game's pregame reading (#12989 follow-up).
    let isPregame: Bool
    /// The font size of the number the ring follows; the ring is 0.7 of it.
    let numberSize: CGFloat
    /// Compact dense-list mode keeps row height tight while expanding hit area via `.contentShape`.
    var compactRow: Bool = false
    /// True when the row prints one decimal place ("4.6%"), so the sheet's headline and source prices print tenths too.
    var showsTenths: Bool = false

    @State private var open = false
    @State private var devOverlayRevision = 0
    @Environment(\.devSourcesOverlay11920) private var envDevOverlay

    /// The ring's share of the number's type size (Alex's ruling: about 0.7).
    static let ringScale: CGFloat = 0.7

    init?(
        _ mark: SourceMark?,
        number: Double? = nil,
        renderedPercent: Int? = nil,
        subject: String? = nil,
        subtitle: String? = nil,
        isPregame: Bool = false,
        numberSize: CGFloat,
        compactRow: Bool = false,
        showsTenths: Bool = false
    ) {
        guard let mark, mark.draws else { return nil }
        self.mark = mark
        self.number = number
        self.renderedPercent = renderedPercent
        self.subject = subject
        self.subtitle = subtitle
        self.isPregame = isPregame
        self.numberSize = numberSize
        self.compactRow = compactRow
        self.showsTenths = showsTenths
    }

    private var isDevOverlayActive: Bool {
        _ = devOverlayRevision
        return envDevOverlay ?? DevSourcesOverlay11920.isSwitchEnabled()
    }

    var body: some View {
        Button { open = true } label: {
            Image(systemName: "info.circle")
                .font(.system(size: numberSize * Self.ringScale))
                .foregroundStyle(Color.secondary.opacity(0.55))
                // A 44pt tap target around a ring that stays quiet (compact rows keep
                // visual height tight and extend hit testing via negative inset).
                .frame(minWidth: compactRow ? 22 : 28, minHeight: compactRow ? 20 : 44)
                .contentShape(Rectangle().inset(by: compactRow ? -10 : 0))
        }
        .buttonStyle(.plain)
        .accessibilityLabel(SourceMarkButton.accessibilityLabelText(for: mark))
        .accessibilityIdentifier("source-mark-12581")
        .onReceive(NotificationCenter.default.publisher(for: .devSourcesOverlayDidChange11920)) { _ in
            devOverlayRevision &+= 1
        }
        .sheet(isPresented: $open) {
            SourceMarkSheet(
                mark: mark,
                number: number,
                renderedPercent: renderedPercent,
                subject: subject,
                subtitle: subtitle,
                isPregame: isPregame,
                showsTenths: showsTenths
            )
            .environment(\.devSourcesOverlay11920, envDevOverlay)
            .presentationDetents([.medium, .large])
        }
    }

    /// Spoken label matching web's resolved-vs-live distinction (#14701 List 50).
    static func accessibilityLabelText(for mark: SourceMark) -> String {
        mark.state == .settled ? "Where this result comes from" : "Where this number comes from"
    }
}

/// The sheet: the number the reader tapped, large and whole (or with tenths when the
/// row prints tenths); one row per source the server listed, in its order, with the
/// source's name, its price at matching precision and how old that price is ("As of
/// 5:48 AM" when the server knows only when it stored the price, nothing when it sent
/// no time); then one line of method. A settled number says "Official result" first.
struct SourceMarkSheet: View {
    let mark: SourceMark
    var number: Double? = nil
    var renderedPercent: Int? = nil
    var subject: String? = nil
    var subtitle: String? = nil
    var isPregame: Bool = false
    var showsTenths: Bool = false
    var now: Date = Date()
    @Environment(\.dismiss) private var dismiss
    @Environment(\.devSourcesOverlay11920) private var envDevOverlay

    private var isDevOverlayActive: Bool {
        envDevOverlay ?? DevSourcesOverlay11920.isSwitchEnabled()
    }

    static let title = "Where this number comes from"

    static func title(for mark: SourceMark) -> String {
        mark.state == .settled ? "Where this result comes from" : Self.title
    }

    static func formatSheetProbability(_ probability: Double, renderedPercent: Int? = nil, showsTenths: Bool) -> String {
        guard showsTenths else {
            return formatProbability(probability, renderedPercent: renderedPercent)
        }
        let pct = probability * 100
        if pct > 0 && pct < 0.05 { return "<0.1%" }
        if pct > 99.95 && pct < 100 { return ">99.9%" }
        return String(format: "%.1f%%", pct)
    }

    static func contextLine(subject: String?, isPregame: Bool) -> String? {
        let trimmed = subject?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
        if !trimmed.isEmpty && isPregame { return "\(trimmed) · Pregame" }
        if !trimmed.isEmpty { return trimmed }
        if isPregame { return "Pregame" }
        return nil
    }

    static func subtitleLine(_ subtitle: String?) -> String? {
        let trimmed = subtitle?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
        return trimmed.isEmpty ? nil : trimmed
    }

    /// When one unscaled venue stands behind the tapped number and its rounded
    /// price equals the headline, state the venue once ("From Kalshi", "From
    /// Sportsbooks (12) · 4m ago") instead of repeating both the venue and the
    /// percentage across a row and a possessive footer.
    static func singleUnscaledAttribution(
        _ mark: SourceMark,
        headline: String?,
        showsTenths: Bool = false,
        now: Date = Date()
    ) -> String? {
        guard (mark.state == .single || mark.state == .blend),
              mark.sources.count == 1,
              Self.settledLine(mark, now: now) == nil,
              mark.method?.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty != false,
              let headline,
              let only = Self.lines(mark, showsTenths: showsTenths, now: now).first,
              only.price == headline else {
            return nil
        }
        if let age = only.age {
            return "From \(only.name) · \(age)"
        }
        return "From \(only.name)"
    }

    /// One source as the sheet prints it.
    struct Line: Equatable {
        let name: String
        let price: String?
        let age: String?
    }

    static func lines(
        _ mark: SourceMark,
        showsTenths: Bool = false,
        now: Date = Date(),
        timeZone: TimeZone = .current
    ) -> [Line] {
        mark.sources.map { source in
            Line(name: source.count.map { "\(source.name) (\($0))" } ?? source.name,
                 price: source.probability.map { formatSheetProbability($0, showsTenths: showsTenths) },
                 age: SourceAge.format(source.observedAt, now: now)
                    ?? asOf(source.recordedAt, now: now, timeZone: timeZone))
        }
    }

    /// #13263 — a price the server cannot date by a reading says when it was stored,
    /// in the words every other old number uses ("As of 5:48 AM", 170-A). It is a
    /// time of day, never "3m ago": nobody claims the source was read then.
    static func asOf(_ recordedAt: String?, now: Date = Date(), timeZone: TimeZone = .current) -> String? {
        guard let date = recordedAt?.asDate else { return nil }
        return FuturesAtlasPresentation11666.formatAsOf(date, relativeTo: now, timeZone: timeZone)
    }

    /// The tapped number, matching the row's precision.
    static func headline(_ number: Double?, renderedPercent: Int? = nil, showsTenths: Bool = false) -> String? {
        if let number {
            return formatSheetProbability(number, renderedPercent: renderedPercent, showsTenths: showsTenths)
        }
        return showsTenths ? nil : renderedPercent.map { "\($0)%" }
    }

    static func parsedWholePercent(from printedText: String?) -> Int? {
        guard let raw = printedText?.trimmingCharacters(in: .whitespacesAndNewlines),
              raw.hasSuffix("%"),
              !raw.contains("."),
              !raw.hasPrefix("<"),
              !raw.hasPrefix(">") else {
            return nil
        }
        return Int(raw.dropLast())
    }

    /// One line of method under the rows. Multi-source blends and scaled
    /// single-source marks print the server's `method` when present and non-empty;
    /// otherwise multi-source blends print "Combined probability" and one-source marks
    /// name that source ("Kalshi's price", "Sportsbooks' price", 145-A / #12873).
    static func method(_ mark: SourceMark) -> String? {
        let served = mark.method?.trimmingCharacters(in: .whitespacesAndNewlines)
        switch mark.state {
        case .blend where mark.sources.count > 1:
            return (served?.isEmpty == false) ? served : "Combined probability"
        case .blend, .single:
            guard let first = mark.sources.first else { return nil }
            if let served, !served.isEmpty {
                return served
            }
            let name = first.name.trimmingCharacters(in: .whitespacesAndNewlines)
            guard !name.isEmpty else { return nil }
            return name.lowercased().hasSuffix("s") ? "\(name)' probability" : "\(name)'s probability"
        case .settled:
            return nil
        case .none, .unknown:
            return nil
        }
    }

    private static let settledSourceNames: [String: String] = [
        "espn": "ESPN",
        "mlb": "MLB",
        "statpal": "StatPal",
        "kalshi": "Kalshi",
        "polymarket": "Polymarket",
        "datagolf": "DataGolf",
        "datagolf_settlement": "DataGolf",
        "datagolf_matchup": "DataGolf",
        "datagolf_played_lost": "DataGolf",
        "odds_api": "Sportsbooks",
        "betting": "Sportsbooks",
        "api_settlement": "Venue settlement",
        "settlement_sync": "Venue settlement",
        "clob_authoritative": "Venue settlement",
        "clob_field_repair": "Venue settlement",
        "clob_ordinal": "Venue settlement",
        "clob_never_graded": "Venue settlement",
        "box_score": "Box score",
        "box_score_bound": "Box score",
        "scoring_plays": "Play-by-play",
        "game_score": "Final score",
        "poly_total_score": "Final score",
        "leaderboard": "Official leaderboard",
    ]

    /// Human-readable source label for a settled result, failing quiet on
    /// unknown raw database keys so internal writer names never leak.
    static func settledSourceName(for source: String?) -> String? {
        guard let raw = source?.trimmingCharacters(in: .whitespacesAndNewlines).lowercased(),
              !raw.isEmpty else {
            return nil
        }
        return settledSourceNames[raw]
    }

    /// "Official result" and the result as served, for a settled number.
    static func settledLine(_ mark: SourceMark, now: Date = Date()) -> Line? {
        guard mark.state == .settled, let settled = mark.settled else { return nil }
        return Line(name: "Official result", price: settled.result, age: SourceAge.format(settled.at, now: now))
    }

    /// Named settlement source row for a settled number, when the payload carries a recognized source.
    static func settledSourceLine(_ mark: SourceMark) -> Line? {
        guard mark.state == .settled,
              let sourceName = settledSourceName(for: mark.settled?.source) else {
            return nil
        }
        return Line(name: "Source", price: sourceName, age: nil)
    }

    /// Complete ordered rows for the sheet: Official result, settled Source (when present),
    /// and any remaining served contributor sources without duplicating the settled venue.
    static func displayLines(_ mark: SourceMark, showsTenths: Bool = false, now: Date = Date()) -> [Line] {
        var result: [Line] = []
        if let official = Self.settledLine(mark, now: now) {
            result.append(official)
        }
        let settledSource = Self.settledSourceLine(mark)
        if let settledSource {
            result.append(settledSource)
        }
        let settledSourceKey = settledSource?.price?.lowercased()
        for line in Self.lines(mark, showsTenths: showsTenths, now: now) {
            if let settledSourceKey,
               line.price == nil,
               line.name.lowercased() == settledSourceKey {
                continue
            }
            result.append(line)
        }
        return result
    }

    var body: some View {
        let headlineText = Self.headline(number, renderedPercent: renderedPercent, showsTenths: showsTenths)
        let contextText = Self.contextLine(subject: subject, isPregame: isPregame)
        let subtitleText = Self.subtitleLine(subtitle)
        let singleAttribution = Self.singleUnscaledAttribution(mark, headline: headlineText, showsTenths: showsTenths, now: now)
        NavigationStack {
            ScrollView {
                VStack(alignment: .leading, spacing: 12) {
                    if mark.state != .settled {
                        SourceAttributionSentenceView14490()
                            .frame(maxWidth: .infinity, alignment: .leading)
                            .accessibilityIdentifier("source-mark-explanation-14490")
                    }
                    if contextText != nil || subtitleText != nil || headlineText != nil {
                        VStack(alignment: .leading, spacing: 2) {
                            if let contextText {
                                Text(contextText)
                                    .font(.subheadline.weight(.semibold))
                                    .foregroundStyle(.secondary)
                                    .frame(maxWidth: .infinity, alignment: .leading)
                            }
                            if let subtitleText {
                                Text(subtitleText)
                                    .font(.subheadline)
                                    .foregroundStyle(.secondary)
                                    .fixedSize(horizontal: false, vertical: true)
                                    .frame(maxWidth: .infinity, alignment: .leading)
                            }
                            if let headlineText {
                                Text(headlineText)
                                    .font(.system(size: 44, weight: .bold))
                                    .monospacedDigit()
                                    .padding(.top, subtitleText != nil ? 2 : 0)
                                    .frame(maxWidth: .infinity, alignment: .leading)
                            }
                        }
                    }
                    if let singleAttribution {
                        Text(singleAttribution)
                            .font(.body)
                            .foregroundStyle(.secondary)
                            .padding(.top, 2)
                    } else {
                        rows
                        if let method = Self.method(mark) {
                            Text(method).font(.footnote).foregroundStyle(.secondary)
                        }
                    }
                    if let note = Self.subtitleLine(mark.settlementNote) {
                        Text(note).font(.footnote).foregroundStyle(.secondary)
                    }
                    if isDevOverlayActive {
                        let devLines = DevSourcesOverlay11920.sheetSummaryLines(for: mark)
                        if !devLines.isEmpty {
                            Divider().padding(.top, 4)
                            VStack(alignment: .leading, spacing: 4) {
                                ForEach(devLines, id: \.self) { line in
                                    Text(line)
                                        .font(.caption)
                                        .foregroundStyle(.secondary)
                                        .fixedSize(horizontal: false, vertical: true)
                                }
                            }
                            .accessibilityIdentifier("source-mark-dev-summary-11920")
                        }
                    }
                }
                .padding()
            }
                #if os(iOS)
                .navigationBarTitleDisplayMode(.inline)
                #else
                .navigationTitle(Self.title(for: mark))
                #endif
                .toolbar {
                    #if os(iOS)
                    ToolbarItem(placement: .principal) {
                        Text(Self.title(for: mark))
                            .font(.subheadline.weight(.semibold))
                            .lineLimit(1)
                            .minimumScaleFactor(0.72)
                    }
                    #endif
                    ToolbarItem(placement: .confirmationAction) {
                        Button("Done") { dismiss() }
                    }
                }
        }
    }

    /// The sheet's rows, the settled line first. Plain stacks rather than a
    /// `List`, so the rows are one view a fixture render can photograph.
    var rows: some View {
        let lines = Self.displayLines(mark, showsTenths: showsTenths, now: now)
        return VStack(alignment: .leading, spacing: 0) {
            ForEach(Array(lines.enumerated()), id: \.offset) { index, line in
                if index > 0 { Divider() }
                row(line).padding(.vertical, 12)
            }
        }
    }

    private func row(_ line: Line) -> some View {
        HStack(alignment: .firstTextBaseline, spacing: 12) {
            VStack(alignment: .leading, spacing: 2) {
                Text(line.name)
                    .font(.body)
                    .fixedSize(horizontal: false, vertical: true)
                if let age = line.age {
                    Text(age)
                        .font(.caption)
                        .foregroundStyle(.secondary)
                        .monospacedDigit()
                        .fixedSize(horizontal: false, vertical: true)
                }
            }
            Spacer(minLength: 8)
            if let price = line.price {
                Text(price)
                    .font(.body.weight(.semibold))
                    .monospacedDigit()
                    .multilineTextAlignment(.trailing)
                    .fixedSize(horizontal: false, vertical: true)
                    .layoutPriority(1)
            }
        }
        .accessibilityElement(children: .combine)
    }
}
