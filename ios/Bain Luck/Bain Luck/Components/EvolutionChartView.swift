import SwiftUI
import Charts

// MARK: - Time Range

enum EvolutionTimeRange: String, CaseIterable, Identifiable {
    case season = "Season"
    case week = "7d"
    case tournament = "Event"
    case day = "24h"
    case today = "Today"

    var id: String { rawValue }

    /// The word this chip PRINTS, which is not always the case's own name.
    ///
    /// 🔴 #7077 — `Season` WAS PRINTED OVER *The Game Awards: Game of the Year*
    /// and over *Meta announces a training pause by October 31?*. Neither question
    /// has a season; the chip is the widest window the chart offers, and calling
    /// it a season on a video-game award is the kind of borrowed sports vocabulary
    /// a reader has to translate before they can use the control.
    ///
    /// Only the `.season` case is affected — every other chip already names a real
    /// duration — so the substitution is one word and the case keys never move.
    func label(seasonWord: String) -> String {
        self == .season ? seasonWord : rawValue
    }

    /// #14887 — the plain word on the small card's own choice.
    var cardLabel14887: String {
        switch self {
        case .season: return "All"
        case .week: return "7 days"
        case .day: return "24 hours"
        case .tournament, .today: return rawValue
        }
    }

    /// #14007 — the same range inside "Loading …" and "Couldn't load …".
    var captionWords14007: String {
        switch self {
        case .season: return "all history"
        case .week: return "7 days"
        case .day: return "24 hours"
        case .tournament: return "this event"
        case .today: return "today"
        }
    }
}

/// What to call the widest range this chart offers.
///
/// "Season" is kept for the questions that have one — a league's own competitions,
/// and any market carrying tournament dates, where `Season` sits beside `Event` and
/// means the tour around it. Everything else gets `Max`: the most this chart has.
///
/// 🔴 `Max` RATHER THAN `All`: a 2028 election market has been trading since 2025,
/// and "All" claims the question's whole life. The chip used to read `6M`, the
/// 4,320-hour fetch — until #683 made the widest chip ask for the whole recovered
/// history (`range=full`), which reaches past six months. Neither `6M` nor `All`
/// survives that: the server may draw more than six months, and a recovered record
/// whose import is incomplete is still not proof of the question's open. `Max` is
/// true over a new server and an old one alike. The default for an unknown or
/// absent category is therefore the honest generic, never the specific claim (this
/// is an allowlist whose MISS is safe).
enum EvolutionRangeVocabulary {
    /// Categories whose markets belong to a season, from
    /// `futures_markets.llm_sport_category` as production actually writes it.
    static let seasonShapedCategories: Set<String> = [
        "football", "basketball", "baseball", "hockey", "soccer",
        "cricket", "rugby", "handball", "lacrosse", "softball", "motorsports",
    ]

    static let genericWidestWindow = "Max"

    static func seasonWord(sportCategory: String?, hasTournamentDates: Bool) -> String {
        if hasTournamentDates { return EvolutionTimeRange.season.rawValue }
        let key = (sportCategory ?? "").trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        return seasonShapedCategories.contains(key)
            ? EvolutionTimeRange.season.rawValue
            : genericWidestWindow
    }
}

// MARK: - Chart Point

/// What restarts the chart's load: a detail refresh or a new hero reading (#9387).
private struct ChartLoadKey: Equatable {
    let refreshToken: Int
    let expectation: VerifiedTitleChartExpectation?
}

struct EvolutionPoint: Identifiable {
    let id = UUID()
    let date: Date
    let name: String
    let probability: Double
    let isCombined: Bool
    /// #683 — set when this value is a recorded interval served at its close.
    var archive: TimelineArchiveMark? = nil
    /// #11184 — which unbroken stretch of its own outcome this point belongs to.
    /// Points in one run are joined solid; the step between runs is a gap.
    var run = 0
    /// #11184 — the only point in its run, so no solid segment touches it and it
    /// gets an observation mark of its own (web `dots`, #6331).
    var standsAlone = false
}

/// #11184 — the step between two runs of one outcome: drawn faint and dotted,
/// because nothing was observed along it.
struct EvolutionGapBridge: Identifiable {
    let id: String
    let name: String
    let from: EvolutionPoint
    let to: EvolutionPoint
}

// MARK: - Gaps

/// #11184 — where a line may be drawn, and where it would only be guessing.
///
/// The web chart's rule, ported with its numbers: `frontend/lib/chartSeriesPath.ts`
/// breaks each outcome's line wherever two consecutive observations sit further
/// apart than that outcome's own threshold, `seriesGapThresholdMs` in
/// `frontend/lib/seriesFreshness.ts` — six of the series' own median gaps, never
/// under two hours, and no threshold at all under four points. Same constants
/// here, so both platforms break the same line in the same places.
///
/// Measured instance: 13795456 *Iran leadership change by December 31?* on Max
/// drew No from 59.5% (Apr 9) to 71.5% (Apr 18) as one solid nine-day rise, and
/// both legs from Aug 10 to Aug 26 as one sixteen-day slope. Nothing was served
/// in between; only the drawing claimed it.
///
/// Per SERIES, never per chart: each outcome is graded against its own clock, so
/// a leg that is quoted less often is not broken by a busier neighbour's cadence.
enum EvolutionSeriesGaps {
    static let minPointsForCadence = 4
    static let gapCadenceMultiple: Double = 6
    static let gapFloor: TimeInterval = 2 * 60 * 60
    /// #11989 / #11929 (`NEVER_A_HOLE_MS` parity): draw every series as one
    /// continuous stroke through its observations with zero gap splits.
    static let neverAHole: TimeInterval = .infinity

    /// The longest step one series may take and still be drawn solid, or `nil`
    /// when `gapFloor` is infinite (`neverAHole`) or it has too few points to
    /// have a cadence — then nothing is split and the line draws continuously.
    static func threshold(
        _ instants: [Date],
        gapFloor: TimeInterval = Self.gapFloor
    ) -> TimeInterval? {
        guard gapFloor.isFinite else { return nil }
        guard instants.count >= minPointsForCadence else { return nil }
        let sorted = instants.sorted()
        let gaps = zip(sorted, sorted.dropFirst())
            .map { $1.timeIntervalSince($0) }
            .sorted()
        let mid = gaps.count / 2
        let median = gaps.count % 2 == 1 ? gaps[mid] : (gaps[mid - 1] + gaps[mid]) / 2
        return max(gapCadenceMultiple * median, gapFloor)
    }

    /// One run number per instant, in the order given (the timeline's order). A
    /// new run starts after every step longer than the series' threshold. No point
    /// is added, moved or dropped — only numbered.
    static func runs(
        _ instants: [Date],
        gapFloor: TimeInterval = Self.gapFloor
    ) -> [Int] {
        guard let threshold = threshold(instants, gapFloor: gapFloor) else {
            return Array(repeating: 0, count: instants.count)
        }
        var run = 0
        return instants.indices.map { i in
            if i > 0, instants[i].timeIntervalSince(instants[i - 1]) > threshold { run += 1 }
            return run
        }
    }
}

// MARK: - Result Marks

/// #10955 — where a settled line's result is drawn, and what it says.
///
/// A settlement point is never a price, whatever its `settlement_basis`: a past
/// `resolution_date` is when the market was due to close, `settled_at` is when
/// this system noticed, and the rest claim no time at all. So it is never a run,
/// a bridge, a crosshair stop, an axis bound, a Sum input or a count — it never
/// reaches the timeline (`VerifiedTitleHistory.drawing`). What is left to draw is
/// the RESULT, once per settled line:
///
/// - on a line with prices in the window, at that line's own last price (its
///   x and y), so nothing is drawn between that price and the result;
/// - on a line with no price anywhere in the served history (a winner the
///   server synthesised), as words at the last instant any drawn line was
///   priced — with no y: nothing was observed, so it is no value on the
///   probability axis and never stretches it;
/// - on a line whose prices all fall outside the range, nowhere: it draws no
///   line there either, and its grade stays in the carrier;
/// - on a chart with no prices at all, nowhere: the card is already sparse.
///
/// The mark claims no time and prints no 0%/100%; it says Won or Lost.
enum EvolutionResultMarks {
    enum Outcome: Equatable {
        case won, lost
        /// A served value that is neither: shown as settled, never re-graded.
        case settled

        var spoken: String {
            switch self {
            case .won: return "Won"
            case .lost: return "Lost"
            case .settled: return "Settled"
            }
        }

        var symbolName: String {
            switch self {
            case .won: return "checkmark.circle.fill"
            case .lost: return "xmark.circle.fill"
            case .settled: return "circle.circle"
            }
        }
    }

    struct Placement: Equatable, Identifiable {
        let name: String
        let date: Date
        /// Percent, on the chart's own scale: the line's own last price. Nil for
        /// a line with no price at all, which has no value to plot.
        let y: Double?
        let outcome: Outcome
        var id: String { "result:\(name)" }
    }

    /// The served value read as the grade it is (`>= 0.999` / `<= 0.001`, the
    /// server's own convergence bounds); anything else is not re-graded here.
    static func outcome(of probability: Double) -> Outcome {
        if probability >= 0.999 { return .won }
        if probability <= 0.001 { return .lost }
        return .settled
    }

    /// One placement per settled line the chart displays. `drawn` is the
    /// chart's real points (never the Sum line), in timeline order.
    static func place(
        _ results: [SettlementResult],
        drawn: [(name: String, date: Date, probability: Double)],
        names: [String]
    ) -> [Placement] {
        guard let edge = drawn.map(\.date).max() else { return [] }
        var last: [String: (date: Date, probability: Double)] = [:]
        for point in drawn where last[point.name].map({ point.date >= $0.date }) ?? true {
            last[point.name] = (point.date, point.probability)
        }
        let shown = Set(names)
        return results.compactMap { result in
            guard shown.contains(result.name) else { return nil }
            let grade = Self.outcome(of: result.probability)
            if let own = last[result.name] {
                return Placement(name: result.name, date: own.date, y: own.probability, outcome: grade)
            }
            // Real prices, none in this range: not a line without history.
            guard !result.hasPrices else { return nil }
            return Placement(name: result.name, date: edge, y: nil, outcome: grade)
        }
    }
}

// MARK: - Crosshair State

private struct CrosshairData: Equatable {
    let date: Date
    let entries: [(name: String, probability: Double, color: Color)]
    /// #683 — the archive marks of the values read out at `date`.
    var archiveMarks: [TimelineArchiveMark] = []

    static func == (lhs: CrosshairData, rhs: CrosshairData) -> Bool {
        lhs.date == rhs.date && lhs.entries.count == rhs.entries.count
    }
}

// MARK: - Round Boundary

private struct EvolutionRoundBoundary: Identifiable {
    let id = UUID()
    let date: Date
    let label: String
}

// MARK: - Outcome Colour

/// What colour an Evolution outcome is drawn in — #7036's fifth arm.
///
/// **One function, five marks.** `EvolutionChartView.colorForOutcome` is a choke
/// point: everything the chart paints per outcome comes out of it. The plotted
/// LINE (`chartForegroundStyleScale`), the crosshair tooltip's 6pt dot, the
/// leaderboard row's 6pt dot, the `color:` handed to `TeamLogoView`, whose
/// `initialsFallback` paints the outcome's letters in it, and a no-price line's
/// result words (#10955). All five sit on `Color.cardBackground`, which is white. So one floor under one function
/// covers the lot, and there is no second copy for the arms to drift apart on.
///
/// **This one is reachable from stored data, unlike arm 4.** Measured on
/// production 2026-09-20 (`futures_outcomes` ⋈ `teams`): of 16,739 chart-eligible
/// outcome rows carrying a stored colour, **1,054 (6.3%, 73 clubs) are under
/// 3:1**. They are not edge rows either — *NBA: Steph Curry Next Team* draws
/// Golden State at 97% in `#fdb927` (1.73:1), and *NFC South Division Winner*
/// serves four lines of which New Orleans `#d3bc8d` (1.85:1) and Carolina
/// `#7bafd4` (2.35:1) are both under it. A reader opening that chart sees two of
/// four lines missing and a legend whose dots are blank.
///
/// **The fallback is the palette slot the outcome would have had anyway.** An
/// outcome with no stored colour already takes `paletteHexes[index % count]`;
/// flooring hands a too-pale one the same thing. That is deliberately not a new
/// colour: it cannot introduce a collision class the palette does not already
/// have, because two outcomes at different display positions take different
/// slots exactly as before. Every entry clears the floor by a wide margin — the
/// palest is `#0e7490` at 5.36:1 — which is asserted rather than trusted, so a
/// future palette edit that drops a pastel in fails a test instead of a render.
enum EvolutionOutcomeColour {

    /// 10-colour indexed palette, optimised for light backgrounds.
    ///
    /// Hexes rather than `Color`s because a `Color` cannot be compared in a
    /// test, and the whole point of this arm is that the RESOLVED value is
    /// assertable.
    ///
    /// 🪤 **It no longer "matches the web EvolutionChart", whatever the line
    /// this replaced said.** `lib/seriesColors.ts` says in as many words that the
    /// web adopted the flagship `SERIES_COLORS` and dropped "its bespoke
    /// crimson-led duplicate" — which is this list. So the same market's chart is
    /// blue-led on the web and red-led here. That divergence is real and it is
    /// NOT this arm's to fix: repainting every Evolution chart in the app is a
    /// visible redesign, not a contrast floor. The stale claim is removed rather
    /// than left to be inherited as a reason not to look.
    ///
    /// Pinned by test, because this list is now load-bearing in a second way: it
    /// is what a FLOORED outcome falls onto, so editing it silently repaints
    /// clubs that do have a stored colour, not just the ones that do not.
    ///
    /// **The ORDER is the reader-visible part (#9380).** The chart selects the
    /// top three by default, so slots 0–2 are the three lines nearly every
    /// uncoloured board (politics, economics, culture) opens on. This list used
    /// to run red, blue, indigo — `#005eb8` and `#1d4ed8` are ~15° of hue apart,
    /// so Brazil's Lula (#2) and Cury (#3) drew as one blue twice. The same ten
    /// hexes, reordered so the first five are distinct hue families: nothing is
    /// repainted into a colour this palette did not already have, the leader
    /// stays red, and the AA floor below is untouched. The near-twins (dark red,
    /// indigo, sky) now sit in slots 7–9, which only a ten-line selection reaches.
    static let paletteHexes: [String] = [
        "#c41e3a", // red (leader)
        "#005eb8", // blue
        "#065f46", // emerald
        "#92400e", // amber
        "#4338ca", // violet
        "#be185d", // pink
        "#0e7490", // teal
        "#b91c1c", // dark red
        "#1d4ed8", // indigo
        "#0369a1", // sky
    ]

    /// The palette slot for a display position, wrapping past the tenth.
    static func fallbackHex(index: Int) -> String {
        paletteHexes[index % paletteHexes.count]
    }

    /// The hex to draw this outcome's line, dot and badge letters in. In dark appearance the
    /// card is dark, so the floor is measured against it instead (#13764).
    static func markHex(_ storedHex: String?, index: Int, colorScheme: ColorScheme = .light) -> String {
        TeamTextContrast.textHexOnSurface(
            storedHex,
            fallback: fallbackHex(index: index),
            colorScheme: colorScheme,
            darkMinimumRatio: TeamTextContrast.darkTextMinimumRatio
        )
    }

    /// The same answer, resolved the way the chart resolves it: find the named
    /// outcome in the payload the chart is holding, then floor its colour.
    ///
    /// The lookup lives here rather than in the view because the view's payload
    /// is `@State private` — a test can reach this with a real decoded
    /// `ProbabilityTimelineResponse` and cannot reach it there at all. An
    /// unnamed outcome (the Field row, `_combined`, a name the payload does not
    /// carry) has no stored colour to judge and takes its palette slot, which is
    /// what it took before this arm.
    static func markHex(
        name: String, outcomes: [TimelineOutcomeMeta]?, index: Int, colorScheme: ColorScheme = .light
    ) -> String {
        markHex(outcomes?.first(where: { $0.name == name })?.primaryColor, index: index, colorScheme: colorScheme)
    }
}

// MARK: - The Whole History (#14007)

/// #14007 — the one read of a market's whole history that a page makes, shared by the small card and
/// its "Full chart". It lives outside the card's `.task`, which starts again at every price change:
/// a read that takes ten seconds must not be thrown away and asked for again each time.
@MainActor
final class EvolutionFullHistory14007 {
    struct Payload: Sendable {
        let timeline: ProbabilityTimelineResponse
        let settlementResults: [SettlementResult]
    }

    private(set) var cachedPayload: Payload?
    private var ask: Task<Payload?, Never>?
    private var askedAt = ContinuousClock.now

    var isAsking: Bool { ask != nil }

    /// Starts the read, or joins the one already on its way. Nil at the end is a refusal.
    func start(_ operation: @escaping @Sendable () async -> Payload?) -> Task<Payload?, Never> {
        if let ask { return ask }
        let started: Task<Payload?, Never> = Task { @MainActor [weak self] in
            let result = await operation()
            guard !Task.isCancelled else { return nil }
            if let result { self?.cachedPayload = result }
            self?.ask = nil
            return result
        }
        ask = started
        askedAt = ContinuousClock.now
        return started
    }

    func cancel() {
        ask?.cancel()
        ask = nil
    }

    /// What is left of `grace`, counted from when the read was asked for.
    func timeLeft(of grace: Duration) -> Duration {
        max(.zero, grace - askedAt.duration(to: ContinuousClock.now))
    }

    /// The whole history if it is here, or comes inside what is left of `grace`. Otherwise nil, and
    /// a read still on its way goes on.
    func answer(within grace: Duration) async -> Payload? {
        if let cachedPayload { return cachedPayload }
        guard let ask, timeLeft(of: grace) > .zero else { return nil }
        return await Self.first(from: ask, within: timeLeft(of: grace))
    }

    private static func first(
        from ask: Task<Payload?, Never>, within budget: Duration
    ) async -> Payload? {
        await withCheckedContinuation { (continuation: CheckedContinuation<Payload?, Never>) in
            var settled = false
            var timeoutTask: Task<Void, Never>?
            var observerTask: Task<Void, Never>?

            func finish(_ value: Payload?) {
                guard !settled else { return }
                settled = true
                timeoutTask?.cancel()
                observerTask?.cancel()
                continuation.resume(returning: value)
            }

            observerTask = Task { @MainActor in
                let result = await ask.value
                finish(result)
            }

            timeoutTask = Task { @MainActor in
                try? await Task.sleep(for: budget)
                finish(nil)
            }
        }
    }

    /// Puts a newer, shorter read on the end of the history in hand, so a price change never asks
    /// for months again.
    func extend(with recent: Payload) {
        guard let whole = cachedPayload else { return }
        let regraded = Set(recent.settlementResults.map(\.name))
        cachedPayload = Payload(
            timeline: Self.extending(whole.timeline, with: recent.timeline),
            settlementResults: whole.settlementResults.filter { !regraded.contains($0.name) }
                + recent.settlementResults
        )
    }

    /// `whole` with the numbers of now, and every newer reading, from `recent`. Each point is one a
    /// server sent: none is moved, averaged or made up, and lines on two different scales are never
    /// joined into one.
    static func extending(
        _ whole: ProbabilityTimelineResponse, with recent: ProbabilityTimelineResponse
    ) -> ProbabilityTimelineResponse {
        let sameScale = whole.effectiveRepresentation == recent.effectiveRepresentation
            && VerifiedTitleHistory.needsCanonicalHistory(for: whole)
                == VerifiedTitleHistory.needsCanonicalHistory(for: recent)
        let end = whole.timeline.last?.timestamp.asDate ?? Date.distantPast
        let newer = sameScale
            ? recent.timeline.filter { ($0.timestamp.asDate ?? Date.distantPast) >= end } : []
        let replaced = Set(newer.map(\.timestamp))
        let current = Set(recent.outcomes.map(\.name))
        var joined = sameScale ? recent : whole
        joined.timeline = whole.timeline.filter { !replaced.contains($0.timestamp) } + newer
        // A name the newer read left out keeps its line, and says no number of now.
        joined.outcomes = recent.outcomes
            + whole.outcomes.filter { !current.contains($0.name) }.map { $0.withholdingCurrent() }
        let added = joined.timeline.count - whole.timeline.count
        joined.observationTimes = whole.observationTimes.map { $0 + added }
        joined.coverageHours = whole.coverageHours
        joined.historyRange = whole.historyRange
        joined.servedHours = whole.servedHours
        return joined
    }
}

// MARK: - EvolutionChartView

/// Multi-outcome probability evolution chart with interactive crosshair,
/// combined probability line, and leaderboard grid. Feature parity with the web
/// EvolutionChart.
///
/// It replaced `TournamentChartView`, which was deleted along with the RACE
/// chart's arrival (#2911) after sitting with zero call sites: a dead chart in
/// a tree whose next job is "every chart becomes a primitive" is a thing
/// somebody eventually ports.
struct EvolutionChartView: View {
    typealias TimelineFetcher = @Sendable (
        _ marketId: Int,
        _ top: Int,
        _ hours: Int,
        _ representation: FuturesRepresentation,
        _ fullRange: Bool,
        _ fresh: Bool
    ) async throws -> ProbabilityTimelineResponse

    typealias HistoryFetcher = @Sendable (
        _ marketId: Int,
        _ hours: Int,
        _ topN: Int,
        _ fullRange: Bool,
        _ fresh: Bool
    ) async throws -> FuturesHistoryResponse

    static let defaultFirstScreenHeight192A: CGFloat = 296
    static let fullscreenChartHeight192A: CGFloat = 340

    let marketId: Int
    var hours: Int = 168
    var height: CGFloat = defaultFirstScreenHeight192A
    var tournamentStart: String?
    var tournamentEnd: String?
    var refreshToken: Int = 0
    /// #9387 — the mode to ask for, and what the detail's hero says now. With no
    /// expectation the chart behaves exactly as it always has.
    var representation: FuturesRepresentation = .source
    var expectation: VerifiedTitleChartExpectation? = nil
    /// #11666 (Decide 10-C / 80-A) — outcome IDs whose current probability is withheld by the
    /// parent Atlas futures presentation (`"No recent probability"` or settled states), so the
    /// leaderboard `Prob` column withholds those rows (`"—"`) even on `.source` boards like `108629`.
    var withheldCurrentOutcomeIds: Set<Int> = []
    /// Ruling 192-A: the first-screen chart has no picker and no Sum / Top N controls; it plots the
    /// named headline contenders and links `"All N … ›"` in the footer. #14887 put the time choices
    /// (All, 7 days, 24 hours) back on the card and the names above the plot.
    var firstScreenCompact192A: Bool = true
    var isPresentedFullscreen192A: Bool = false
    var chartTitle192A: String = "Chance over time"
    var headlineContenderNames: [String]? = nil
    var footerCaption192A: String? = nil
    var allFieldButtonLabel: String? = nil
    var onOpenAllField: (() -> Void)? = nil
    var preloadedTimeline: ProbabilityTimelineResponse? = nil
    var referenceNow: Date? = nil
    var onTimelineOutcomesLoaded: (([TimelineOutcomeMeta]) -> Void)? = nil
    var firstScreenOutcomeLimit192A: Int = 50
    var initialSelectedRange: EvolutionTimeRange = .week
    /// #14007 — the page's one read of the whole history; the small card hands its own to "Full chart".
    var fullHistory14007: EvolutionFullHistory14007? = nil
    /// #14007 — how long the small card waits for the whole history before it draws the week.
    var wholeHistoryGrace14007: Duration = .seconds(2)
    var timelineFetcher: TimelineFetcher? = nil
    var historyFetcher: HistoryFetcher? = nil

    @State private var data: ProbabilityTimelineResponse?
    /// #10955 — the settled lines' results, set aside from `data`'s timeline.
    /// Empty on every `/probability-timeline` chart, which serves none.
    @State private var settlementResults: [SettlementResult] = []
    /// #9387 — one refetch per detail/range generation, then withhold the
    /// current column rather than print a second, contradictory number.
    @State private var agreement = VerifiedTitleChartPolicy()
    @State private var withholdsCurrent = false
    @State private var requestGeneration = 0
    @State private var loading = true
    @State private var error: String?
    @State private var errorIsRetryable = false
    @State private var topFilter: Int = 10
    @State private var selectedNames: Set<String> = []
    @State private var highlightedName: String?
    /// Off for every reader; the LOOK rig can ask for it (`-launch_chart_sum`).
    @State private var showCombinedProbability = LaunchRig.startsChartSumOn()
    @State private var selectedRange: EvolutionTimeRange = .week
    @State private var crosshair: CrosshairData?
    @State private var showFullscreenChartSheet192A = false
    @State private var ownFullHistory14007 = EvolutionFullHistory14007()
    /// #14007 — on the small card `selectedRange` is always the range that is DRAWN. These are the one
    /// still on its way and the one that did not come; the caption names them beside it.
    @State private var pendingRange14007: EvolutionTimeRange?
    @State private var refusedRange14007: EvolutionTimeRange?

    /// The window the loaded payload was ASKED for, kept so the coverage note can
    /// compare it against the coverage that came back. Written by `loadData` on
    /// every fetch, because `selectedRange` alone does not say it (`.tournament`
    /// computes its hours from the tournament's own start).
    @State private var requestedHours: Int = 0

    /// #14887 — the y axis's `caption2` at the reader's text size; the small card never draws it
    /// under `cardAxisPointSize14887`.
    @ScaledMetric(relativeTo: .caption2) private var scaledPercentSize14887: CGFloat = 11

    /// The plot's measured width, for the axis planner's geometric fit. 0 until the
    /// first layout, which the planner reads as "no geometry" and answers from its
    /// fallback tick budget.
    @State private var plotWidth: CGFloat = 0

    /// Which drags on the chart are a crosshair scrub and which belong to the
    /// page's scroll (#6705). Pure and unit-tested — see `ChartScrubState`.
    ///
    /// Load-bearing BECAUSE the fix made the pan recognize simultaneously with
    /// the scroll view's: both now fire, so something has to say which of them
    /// this particular drag was for.
    @State private var scrub = ChartScrubState()

    /// #4373 — the leaderboard's numeric columns are measured in the face they are
    /// drawn in, so they need the size the reader is actually at.
    @Environment(\.dynamicTypeSize) private var dynamicTypeSize
    @Environment(\.colorScheme) private var colorScheme
    @Environment(\.timeZone) private var timeZone
    @Environment(\.calendar) private var calendar
    @Environment(\.accessibilityReduceMotion) private var accessibilityReduceMotion
    @Environment(\.accessibilityDifferentiateWithoutColor) private var accessibilityDifferentiateWithoutColor

    private var differentiateWithoutColor: Bool {
        DifferentiateWithoutColorSupport.isEnabled(accessibilityDifferentiateWithoutColor)
    }

    init(
        marketId: Int,
        hours: Int = 168,
        height: CGFloat = EvolutionChartView.defaultFirstScreenHeight192A,
        tournamentStart: String? = nil,
        tournamentEnd: String? = nil,
        refreshToken: Int = 0,
        representation: FuturesRepresentation = .source,
        expectation: VerifiedTitleChartExpectation? = nil,
        withheldCurrentOutcomeIds: Set<Int> = [],
        firstScreenCompact192A: Bool = true,
        isPresentedFullscreen192A: Bool = false,
        chartTitle192A: String = "Chance over time",
        headlineContenderNames: [String]? = nil,
        footerCaption192A: String? = nil,
        allFieldButtonLabel: String? = nil,
        onOpenAllField: (() -> Void)? = nil,
        preloadedTimeline: ProbabilityTimelineResponse? = nil,
        referenceNow: Date? = nil,
        onTimelineOutcomesLoaded: (([TimelineOutcomeMeta]) -> Void)? = nil,
        firstScreenOutcomeLimit192A: Int = 50,
        initialSelectedRange: EvolutionTimeRange = .week,
        fullHistory14007: EvolutionFullHistory14007? = nil,
        wholeHistoryGrace14007: Duration = .seconds(2),
        timelineFetcher: TimelineFetcher? = nil,
        historyFetcher: HistoryFetcher? = nil
    ) {
        self.marketId = marketId
        self.hours = hours
        self.height = height
        self.tournamentStart = tournamentStart
        self.tournamentEnd = tournamentEnd
        self.refreshToken = refreshToken
        self.representation = representation
        self.expectation = expectation
        self.withheldCurrentOutcomeIds = withheldCurrentOutcomeIds
        self.firstScreenCompact192A = firstScreenCompact192A
        self.isPresentedFullscreen192A = isPresentedFullscreen192A
        self.chartTitle192A = chartTitle192A
        self.headlineContenderNames = headlineContenderNames
        self.footerCaption192A = footerCaption192A
        self.allFieldButtonLabel = allFieldButtonLabel
        self.onOpenAllField = onOpenAllField
        self.preloadedTimeline = preloadedTimeline
        self.referenceNow = referenceNow
        self.onTimelineOutcomesLoaded = onTimelineOutcomesLoaded
        self.firstScreenOutcomeLimit192A = firstScreenOutcomeLimit192A
        self.initialSelectedRange = initialSelectedRange
        self.fullHistory14007 = fullHistory14007
        self.wholeHistoryGrace14007 = wholeHistoryGrace14007
        self.timelineFetcher = timelineFetcher
        self.historyFetcher = historyFetcher
        _selectedRange = State(initialValue: initialSelectedRange)
        if let preloadedTimeline {
            _data = State(initialValue: preloadedTimeline)
            _settlementResults = State(initialValue: [])
            _loading = State(initialValue: false)
            _requestedHours = State(initialValue: preloadedTimeline.hours ?? 0)
            if let names = headlineContenderNames, !names.isEmpty {
                _selectedNames = State(initialValue: Set(names))
            } else {
                _selectedNames = State(initialValue: Set(preloadedTimeline.outcomes.prefix(4).map(\.name)))
            }
        } else if isPresentedFullscreen192A,
                  initialSelectedRange == .season,
                  let cached = fullHistory14007?.cachedPayload {
            _data = State(initialValue: cached.timeline)
            _settlementResults = State(initialValue: cached.settlementResults)
            _loading = State(initialValue: false)
            _requestedHours = State(initialValue: 4320)
            if let names = headlineContenderNames, !names.isEmpty {
                _selectedNames = State(initialValue: Set(names))
            } else {
                _selectedNames = State(initialValue: Set(cached.timeline.outcomes.prefix(4).map(\.name)))
            }
        } else {
            _data = State(initialValue: nil)
            _settlementResults = State(initialValue: [])
            _loading = State(initialValue: true)
            _requestedHours = State(initialValue: 0)
            if firstScreenCompact192A, !isPresentedFullscreen192A, !Self.hasStarted14007(tournamentStart) {
                // #14007 — the small card opens on the whole history, named as loading until it is drawn.
                _pendingRange14007 = State(initialValue: EvolutionTimeRange.season)
            }
            if let names = headlineContenderNames, !names.isEmpty {
                _selectedNames = State(initialValue: Set(names))
            }
        }
    }

    // MARK: - Colors

    private static let combinedColor = Color(hex: "#111827")

    /// Every per-outcome mark the chart draws comes out of here — the plotted
    /// line, the crosshair dot, the leaderboard dot, and the colour handed to
    /// `TeamLogoView`, which paints the outcome's initials in it. #7036's floor
    /// sits under all four at once because they all sit on the same card, white in
    /// light appearance and near-black in dark (#13764).
    private func colorForOutcome(name: String, index: Int) -> Color {
        Color(hex: EvolutionOutcomeColour.markHex(
            name: name, outcomes: data?.outcomes, index: index, colorScheme: colorScheme))
    }

    // MARK: - Tournament Dates

    private var parsedTournamentStart: Date? { tournamentStart?.asDate }

    private var parsedTournamentEnd: Date? {
        if let end = tournamentEnd?.asDate { return end }
        guard let start = parsedTournamentStart else { return nil }
        return Calendar.current.date(byAdding: .day, value: 4, to: start)
    }

    private var hasTournamentDates: Bool { parsedTournamentStart != nil }

    /// A tournament under way opens on its own event, not on the whole history.
    private static func hasStarted14007(_ tournamentStart: String?) -> Bool {
        tournamentStart?.asDate.map { $0 <= Date() } ?? false
    }

    private var roundBoundaries: [EvolutionRoundBoundary] {
        guard let start = parsedTournamentStart else { return [] }
        var cal = Calendar(identifier: .gregorian)
        cal.timeZone = TimeZone(identifier: "UTC")!
        let startOfDay = cal.startOfDay(for: start)
        let endBound = parsedTournamentEnd.map { min($0.addingTimeInterval(86400), Date()) } ?? Date()
        var boundaries: [EvolutionRoundBoundary] = []
        var dayOffset = 0
        while dayOffset < 5 {
            guard let roundDate = cal.date(byAdding: .day, value: dayOffset, to: startOfDay) else { break }
            if roundDate > endBound { break }
            let label = dayOffset < 4 ? "R\(dayOffset + 1)" : "PO"
            boundaries.append(EvolutionRoundBoundary(date: roundDate, label: label))
            dayOffset += 1
        }
        return boundaries
    }

    // MARK: - Available Time Ranges

    private var availableRanges: [EvolutionTimeRange] {
        if hasTournamentDates, let start = parsedTournamentStart, start <= Date() {
            let tournamentEnded: Bool
            if let end = parsedTournamentEnd {
                tournamentEnded = end.addingTimeInterval(86400) < Date()
            } else {
                tournamentEnded = false
            }
            return tournamentEnded
                ? [.season, .tournament]
                : [.season, .tournament, .day, .today]
        }
        return [.season, .week, .day, .today]
    }

    nonisolated static func requestedTopCount(isFirstScreenInline: Bool, firstScreenLimit: Int) -> Int {
        isFirstScreenInline ? max(1, min(50, firstScreenLimit)) : 50
    }

    nonisolated static func loadKeyRefreshToken(hasLoadedData: Bool, refreshToken: Int) -> Int {
        hasLoadedData ? refreshToken : 0
    }

    private var isFirstScreenInline192A: Bool {
        firstScreenCompact192A && !isPresentedFullscreen192A
    }

    // MARK: - Body

    var body: some View {
        Group {
            if loading {
                loadingPlaceholderView
            } else if let error {
                emptyState(error, retryable: errorIsRetryable)
                    .noteReviewPromptTrouble12304()
            } else if data != nil {
                switch Self.cardBody(
                    windowPoints: chartEntries.count,
                    windowInstants: windowInstants,
                    totalInstants: totalInstants,
                    mayHaveOlder: mayHaveOlder14007,
                    windowWord: windowWord,
                    historyRange: data?.historyRange
                ) {
                case .sparse(let copy):
                    VStack(spacing: 0) {
                        controlBar
                        historyCaptionRow
                        emptyState(copy.note, hint: copy.hint)
                        if let note = archiveNote {
                            Text(note)
                                .font(noteFont14887)
                                .foregroundStyle(.secondary)
                                .frame(maxWidth: .infinity, alignment: .leading)
                                .padding(.horizontal)
                                .padding(.bottom, 6)
                                .accessibilityIdentifier(Self.archiveNoteIdentifier)
                        }
                    }
                    .background(Color.cardBackground)
                    .clipShape(RoundedRectangle(cornerRadius: 14, style: .continuous))
                    // #14449: the plot card's own border. Without it this white card had no edge
                    // on the white market page in light mode.
                    .overlay(
                        RoundedRectangle(cornerRadius: 14, style: .continuous)
                            .stroke(Color.primary.opacity(0.08), lineWidth: isFirstScreenInline192A ? 1 : 0)
                    )
                case .plot:
                    VStack(spacing: 0) {
                        controlBar
                        historyCaptionRow
                        chartSection
                        if let note = Self.coverageNote(
                            coverageHours: data?.coverageHours, observationTimes: notedReadings14007,
                            requestedHours: notedHours14007, servedHours: data?.servedHours,
                            historyRange: data?.historyRange
                        ) ?? Self.heldSteadyNote(
                            series: plottedSeries,
                            windowInstants: windowInstants,
                            windowWord: windowWord
                        ) {
                            Text(note)
                                .font(noteFont14887)
                                .foregroundStyle(.secondary)
                                .frame(maxWidth: .infinity, alignment: .leading)
                                .padding(.horizontal)
                                .padding(.bottom, 6)
                        }
                        if let note = archiveNote {
                            Text(note)
                                .font(noteFont14887)
                                .foregroundStyle(.secondary)
                                .frame(maxWidth: .infinity, alignment: .leading)
                                .padding(.horizontal)
                                .padding(.bottom, 6)
                                .accessibilityIdentifier(Self.archiveNoteIdentifier)
                        }
                        if crosshair != nil {
                            crosshairTooltip
                        }
                        if !isFirstScreenInline192A {
                            leaderboardGrid
                        } else if hasFooter14887 {
                            firstScreenFooterBar192A
                        }
                    }
                    .background(Color.cardBackground)
                    .clipShape(RoundedRectangle(cornerRadius: 16, style: .continuous))
                    .overlay(
                        RoundedRectangle(cornerRadius: 16, style: .continuous)
                            .stroke(Color.primary.opacity(0.08), lineWidth: isFirstScreenInline192A ? 1 : 0)
                    )
                }
            }
        }
        .task(id: ChartLoadKey(
            refreshToken: Self.loadKeyRefreshToken(hasLoadedData: data != nil, refreshToken: refreshToken),
            expectation: expectation
        )) {
            if preloadedTimeline != nil { return }
            if isPresentedFullscreen192A,
               data != nil,
               initialSelectedRange == .season,
               fullHistory14007?.cachedPayload != nil {
                return
            }
            if data == nil, hasTournamentDates, let start = parsedTournamentStart, start <= Date() {
                selectedRange = .tournament
            }
            // The small card's own ask, while it is still out. No single request lives longer than
            // half a minute, counted from that ask and not from this opening: a chart opened at
            // second 20 waits ten more. Past that this chart asks for itself.
            if isPresentedFullscreen192A,
               data == nil,
               selectedRange == .season,
               let whole = await fullHistory14007?.answer(within: .seconds(30)) {
                guard !Task.isCancelled else { return }
                data = whole.timeline
                settlementResults = whole.settlementResults
                requestedHours = 4320
                if selectedNames.isEmpty {
                    selectedNames = Set(whole.timeline.outcomes.prefix(3).map(\.name))
                }
                error = nil
                loading = false
                return
            }
            if pendingRange14007 == .season, !wholeHistory14007.isAsking {
                readWholeHistory14007()
                // Its request goes out ahead of the week's.
                await Task.yield()
            }
            await loadData()
        }
        .onDisappear {
            requestGeneration += 1
            // The page closed. "Full chart" shares this read and leaves it running.
            if isFirstScreenInline192A, !showFullscreenChartSheet192A {
                wholeHistory14007.cancel()
            }
        }
        .sheet(isPresented: $showFullscreenChartSheet192A) {
            NavigationStack {
                ScrollView {
                    EvolutionChartView(
                        marketId: marketId,
                        hours: hours,
                        height: Self.fullscreenChartHeight192A,
                        tournamentStart: tournamentStart,
                        tournamentEnd: tournamentEnd,
                        refreshToken: refreshToken,
                        representation: representation,
                        expectation: expectation,
                        withheldCurrentOutcomeIds: withheldCurrentOutcomeIds,
                        firstScreenCompact192A: true,
                        isPresentedFullscreen192A: true,
                        chartTitle192A: chartTitle192A,
                        headlineContenderNames: headlineContenderNames,
                        footerCaption192A: footerCaption192A,
                        allFieldButtonLabel: allFieldButtonLabel,
                        onOpenAllField: onOpenAllField,
                        preloadedTimeline: hasTournamentDates ? (preloadedTimeline != nil ? data : nil) : nil,
                        referenceNow: referenceNow,
                        firstScreenOutcomeLimit192A: 50,
                        initialSelectedRange: Self.hasStarted14007(tournamentStart) ? .tournament : .season,
                        fullHistory14007: Self.hasStarted14007(tournamentStart) ? nil : wholeHistory14007,
                        timelineFetcher: timelineFetcher,
                        historyFetcher: historyFetcher
                    )
                    .padding(16)
                }
                .background(Color.groupedBackground)
                .navigationTitle(data?.marketName ?? chartTitle192A)
                #if os(iOS)
                .navigationBarTitleDisplayMode(.inline)
                #endif
                .toolbar {
                    ToolbarItem(placement: .confirmationAction) {
                        Button("Done") { showFullscreenChartSheet192A = false }
                    }
                }
            }
        }
    }

    private var firstScreenHeaderBar192A: some View {
        VStack(alignment: .leading, spacing: 4) {
            firstScreenTitleRow192A
            rangeCaptionRow14007
            rangeChoices14887
        }
        .padding(.horizontal, 14)
        .padding(.top, 12)
        .padding(.bottom, 4)
    }

    /// The size of the small card's own notes; "Full chart" keeps the leaderboard's.
    private var noteFont14887: Font { isFirstScreenInline192A ? .footnote : .caption2 }

    private var rangeCaptionRow14007: some View {
        let first = selectedRange == .season ? firstDrawnReading14007 : nil
        return ZStack(alignment: .topLeading) {
            // The usual wording while it loads, unseen: at large text sizes it takes more lines, and
            // nothing under a reader's finger may move when the history arrives.
            Text("Past 7 days · Loading all history")
                .hidden()
            Text(Self.rangeCaption14007(
                drawn: data == nil ? nil : selectedRange, since: first, servedHours: data?.servedHours,
                pending: pendingRange14007 ?? (data == nil ? selectedRange : nil),
                refused: refusedRange14007, timeZone: timeZone))
                .foregroundStyle(DS.textSecondaryReadable)
        }
        .font(noteFont14887)
        .fixedSize(horizontal: false, vertical: true)
        .frame(maxWidth: .infinity, alignment: .leading)
    }

    /// When the first reading on the small card's lines was taken.
    private var firstDrawnReading14007: Date? {
        let names = effectiveSelected
        return data?.timeline.first { entry in names.contains { entry.outcomes[$0] != nil } }?.timestamp.asDate
    }

    /// #14007 — the range on screen in words, and beside it the one still coming or the one that did not
    /// come. The small card is never without it, so a week can never pass for the whole history.
    static func rangeCaption14007(
        drawn: EvolutionTimeRange?, since first: Date?, servedHours: Int?,
        pending: EvolutionTimeRange?, refused: EvolutionTimeRange?, timeZone: TimeZone = .current
    ) -> String {
        let coming = pending.map { "Loading \($0.captionWords14007)" }
        guard let drawn else { return coming ?? "Loading" }
        // A server that is not ready may answer with less than was asked for.
        func past(_ asked: Int) -> String {
            let hours = min(servedHours ?? asked, asked)
            return hours > 24 && hours % 24 == 0 ? "Past \(hours / 24) days" : "Past \(hours) hours"
        }
        let range: String
        switch drawn {
        case .season:
            var style = Date.FormatStyle.dateTime.month(.abbreviated).day().year()
            style.timeZone = timeZone
            range = first.map { "Since \($0.formatted(style))" } ?? "All history"
        case .week: range = past(168)
        case .day: range = past(24)
        case .tournament: range = "This event"
        case .today: range = "Today"
        }
        if let coming { return "\(range) · \(coming)" }
        if let refused { return "\(range) · Couldn't load \(refused.captionWords14007)" }
        return range
    }

    /// #14887 — the time choices, on the card itself. The lit one is the range that is drawn; one that
    /// was tapped and is still on its way has a line around it.
    private var rangeChoices14887: some View {
        let lit = data == nil ? (pendingRange14007 ?? selectedRange) : selectedRange
        return FlowLayout(spacing: 8) {
            ForEach(availableRanges.filter { $0 != .today }) { range in
                Button {
                    chooseRange14887(range)
                } label: {
                    Text(range.cardLabel14887)
                        .font(.subheadline.weight(.semibold))
                        .foregroundStyle(range == lit ? DS.blueReadable : DS.textSecondaryReadable)
                        .lineLimit(1)
                        .fixedSize()
                        .padding(.horizontal, 14)
                        .frame(minHeight: 36)
                        .background(
                            range == lit ? DS.blueReadable.opacity(0.15) : Color.groupedBackground,
                            in: Capsule()
                        )
                        .overlay(
                            Capsule()
                                .stroke(DS.blueReadable, lineWidth: 1.5)
                                .opacity(range == pendingRange14007 && range != lit ? 1 : 0)
                        )
                        // A 44-point target around a 36-point button.
                        .padding(.vertical, 4)
                        .contentShape(Rectangle())
                }
                .buttonStyle(.plain)
                .accessibilityAddTraits(range == lit ? .isSelected : [])
            }
        }
    }

    private var firstScreenTitleRow192A: some View {
        let fullChartButton = Button {
            showFullscreenChartSheet192A = true
        } label: {
            Text("Full chart ↗")
                .font(.footnote.weight(.semibold))
                .foregroundStyle(DS.textSecondaryReadable)
                .padding(.horizontal, 10)
                .padding(.vertical, 5)
                .background(Color.groupedBackground, in: Capsule())
        }
        .buttonStyle(.plain)
        .accessibilityIdentifier("evolution-full-chart-button-192a")

        return ViewThatFits(in: .horizontal) {
            HStack(alignment: .center, spacing: 8) {
                Text(chartTitle192A)
                    .font(.subheadline.weight(.bold))
                    .foregroundStyle(.primary)
                    .fixedSize(horizontal: true, vertical: false)
                Spacer(minLength: 4)
                fullChartButton
                    .fixedSize(horizontal: true, vertical: false)
            }
            VStack(alignment: .leading, spacing: 6) {
                Text(chartTitle192A)
                    .font(.subheadline.weight(.bold))
                    .foregroundStyle(.primary)
                    .fixedSize(horizontal: false, vertical: true)
                    .multilineTextAlignment(.leading)
                fullChartButton
                    .fixedSize(horizontal: false, vertical: true)
            }
            .frame(maxWidth: .infinity, alignment: .leading)
        }
    }

    /// The footer says how the lines go together and opens the whole field. With neither, there is none.
    private var hasFooter14887: Bool {
        footerCaption192A != nil || (allFieldButtonLabel != nil && onOpenAllField != nil)
    }

    private var firstScreenFooterBar192A: some View {
        VStack(spacing: 0) {
            Divider()
                .padding(.horizontal, 14)
            ViewThatFits(in: .horizontal) {
                HStack(alignment: .firstTextBaseline, spacing: 8) {
                    if let footerCaption192A {
                        Text(footerCaption192A)
                            .font(.footnote)
                            .foregroundStyle(DS.textSecondaryReadable)
                            .fixedSize(horizontal: true, vertical: false)
                    }
                    Spacer(minLength: 4)
                    if let label = allFieldButtonLabel, let onOpenAllField {
                        Button(action: onOpenAllField) {
                            Text(label)
                                .font(.footnote.weight(.semibold))
                                .foregroundStyle(Color.blue)
                                .fixedSize(horizontal: true, vertical: false)
                        }
                        .buttonStyle(.plain)
                        .accessibilityIdentifier("evolution-all-field-footer-button-192a")
                    }
                }
                VStack(alignment: .leading, spacing: 6) {
                    if let footerCaption192A {
                        Text(footerCaption192A)
                            .font(.footnote)
                            .foregroundStyle(DS.textSecondaryReadable)
                            .fixedSize(horizontal: false, vertical: true)
                            .multilineTextAlignment(.leading)
                    }
                    if let label = allFieldButtonLabel, let onOpenAllField {
                        Button(action: onOpenAllField) {
                            Text(label)
                                .font(.footnote.weight(.semibold))
                                .foregroundStyle(Color.blue)
                                .fixedSize(horizontal: false, vertical: true)
                                .multilineTextAlignment(.leading)
                        }
                        .buttonStyle(.plain)
                        .accessibilityIdentifier("evolution-all-field-footer-button-192a")
                    }
                }
                .frame(maxWidth: .infinity, alignment: .leading)
            }
            .padding(.horizontal, 14)
            .padding(.vertical, 10)
        }
    }

    // MARK: - Empty State

    /// 🔴 #7350 — THE SECOND LINE USED TO READ *"Prices update every 1-2 hours for
    /// this market"*, unconditionally, under every non-retryable empty state. It is
    /// the poll schedule recited as a promise to the reader, and on the market that
    /// reported this ship it was printed over nine observations spread across a
    /// MONTH — three of the gaps longer than a week. Nothing in the payload supports
    /// a cadence, so nothing here says one: the `hint` is passed in by the caller
    /// that has evidence, and is absent otherwise.
    @ViewBuilder
    private var loadingPlaceholderView: some View {
        if isFirstScreenInline192A {
            VStack(spacing: 0) {
                firstScreenHeaderBar192A
                ProgressView()
                    .frame(maxWidth: .infinity)
                    .frame(height: height)
            }
            .frame(maxWidth: .infinity)
            .background(Color.cardBackground)
            .clipShape(RoundedRectangle(cornerRadius: 16, style: .continuous))
            .overlay(
                RoundedRectangle(cornerRadius: 16, style: .continuous)
                    .stroke(Color.primary.opacity(0.08), lineWidth: 1)
            )
            .accessibilityIdentifier("evolution-chart-loading")
        } else {
            ProgressView()
                .frame(maxWidth: .infinity)
                .frame(height: height)
                .accessibilityIdentifier("evolution-chart-loading")
        }
    }

    private func emptyState(
        _ message: String, hint: String? = nil, retryable: Bool = false
    ) -> some View {
        VStack(spacing: 6) {
            Image(systemName: retryable ? "exclamationmark.triangle" : "doc.text")
                .font(.system(size: 16))
                .foregroundStyle(.tertiary)
            Text(message)
                .font(.caption)
                .foregroundStyle(.secondary)
                .multilineTextAlignment(.center)
            if let hint {
                Text(hint)
                    .font(.caption2)
                    .foregroundStyle(.tertiary)
                    .multilineTextAlignment(.center)
            }
            if retryable {
                Button {
                    Task { await loadAgain14007(forceFresh: true) }
                } label: {
                    Label("Retry", systemImage: "arrow.clockwise")
                        .font(.caption)
                }
                .buttonStyle(.bordered)
                .controlSize(.small)
                .padding(.top, 4)
            }
        }
        .frame(height: height * 0.5)
        .frame(maxWidth: .infinity)
    }

    // MARK: - Load Data

    private func loadData(forceFresh: Bool = false) async {
        requestGeneration += 1
        let generation = requestGeneration
        loading = data == nil
        errorIsRetryable = false
        let useFresh = forceFresh || refreshToken > 0
        // #14007 — the range the reader is waiting for, else the one drawn. Months are read once a
        // page: with them in hand the small card reads the week and puts it on their end.
        let coming = pendingRange14007 == .season ? nil : pendingRange14007
        let wanted = coming ?? selectedRange
        let readRange: EvolutionTimeRange = isFirstScreenInline192A && wanted == .season ? .week : wanted
        let requestedTop = Self.requestedTopCount(
            isFirstScreenInline: isFirstScreenInline192A,
            firstScreenLimit: firstScreenOutcomeLimit192A
        )
        let needsVerifiedUpfront = VerifiedTitleHistory.drawsSourceHistory(
            detail: expectation?.representation, response: nil)
        let resolvedTimelineFetcher: TimelineFetcher = timelineFetcher ?? { marketId, top, hours, representation, fullRange, fresh in
            try await APIClient.shared.fetchProbabilityTimeline(
                marketId: marketId, top: top, hours: hours, representation: representation,
                fullRange: fullRange, fresh: fresh
            )
        }
        let resolvedHistoryFetcher: HistoryFetcher = historyFetcher ?? { marketId, hours, topN, fullRange, fresh in
            try await APIClient.shared.fetchFuturesHistory(
                marketId: marketId, hours: hours, topN: topN, fullRange: fullRange, fresh: fresh
            )
        }
        let speculativeHistoryTask: Task<Result<FuturesHistoryResponse, Error>, Never>? =
            (!needsVerifiedUpfront && isFirstScreenInline192A)
            ? Task { [marketId, readRange, hours, parsedTournamentStart, requestedTop, useFresh, resolvedHistoryFetcher] in
                let specHours: Int = {
                    switch readRange {
                    case .season: return 4320
                    case .week: return hours
                    case .tournament:
                        if let start = parsedTournamentStart {
                            return max(Int(Date().timeIntervalSince(start) / 3600) + 12, 48)
                        }
                        return hours
                    case .day, .today: return 24
                    }
                }()
                let specFullRange = EvolutionFullRange.asksForFullHistory(readRange)
                do {
                    let fetched = try await resolvedHistoryFetcher(
                        marketId,
                        specHours,
                        requestedTop,
                        specFullRange,
                        useFresh
                    )
                    return .success(fetched)
                } catch {
                    return .failure(error)
                }
            }
            : nil
        defer { speculativeHistoryTask?.cancel() }

        do {
            let fetchHours: Int
            switch readRange {
            case .season:
                // #683: a floor, not the bound — `range=full` below asks the server
                // for the whole recovered history; an older server serves just this.
                fetchHours = 4320 // ~6 months
            case .week:
                fetchHours = hours
            case .tournament:
                if let start = parsedTournamentStart {
                    fetchHours = max(Int(Date().timeIntervalSince(start) / 3600) + 12, 48)
                } else {
                    fetchHours = hours
                }
            case .day:
                fetchHours = 24
            case .today:
                fetchHours = 24
            }
            let fullRange = EvolutionFullRange.asksForFullHistory(readRange)
            // #16831: fullscreen opened without a shared `fullHistory14007` ask
            // skips `fetchWholeHistory14007`, so retry boundedly when the server
            // answers with a shorter chart marked `preparing_full_range`.
            let retriesPreparingFullRange = isPresentedFullscreen192A && fullHistory14007 == nil && fullRange
            let maxAttempts = retriesPreparingFullRange ? Self.fullRangeRetryLimit14007 : 1
            var resolvedResult: ProbabilityTimelineResponse?
            var lines: FuturesHistoryResponse?
            var lastPreparingFallback: (ProbabilityTimelineResponse, FuturesHistoryResponse?)?
            for triesLeft in (0..<maxAttempts).reversed() {
                do {
                    // #10244: a verified detail draws `/history`'s de-vigged lines, asked
                    // alongside the timeline so the chart costs no extra round trip.
                    async let detailHistory = Self.verifiedHistoryLines(
                        marketId: marketId, hours: fetchHours, fullRange: fullRange,
                        when: VerifiedTitleHistory.drawsSourceHistory(
                            detail: expectation?.representation, response: nil),
                        fetcher: resolvedHistoryFetcher)
                    let result = try await resolvedTimelineFetcher(
                        marketId, requestedTop, fetchHours, representation, fullRange, useFresh
                    )
                    guard !Task.isCancelled, generation == requestGeneration else { return }
                    var candidateLines = try await detailHistory
                    if candidateLines == nil, VerifiedTitleHistory.drawsSourceHistory(
                        detail: expectation?.representation, response: result.effectiveRepresentation)
                        || VerifiedTitleHistory.needsCanonicalHistory(for: result) {
                        if let speculativeHistoryTask {
                            candidateLines = try await speculativeHistoryTask.value.get()
                        } else {
                            // The response is verified, or served raw venue-yes points that need `/history`'s canonical basis (#12633).
                            candidateLines = try await Self.verifiedHistoryLines(
                                marketId: marketId, hours: fetchHours, fullRange: fullRange, when: true,
                                fetcher: resolvedHistoryFetcher)
                        }
                    } else {
                        speculativeHistoryTask?.cancel()
                    }
                    guard !Task.isCancelled, generation == requestGeneration else { return }
                    if retriesPreparingFullRange,
                       triesLeft > 0,
                       let delay = Self.preparingFullRangeRetryDelay14007(
                           for: candidateLines.map { VerifiedTitleHistory.drawing($0, over: result) } ?? result) {
                        lastPreparingFallback = (result, candidateLines)
                        try? await Task.sleep(for: delay)
                        guard !Task.isCancelled, generation == requestGeneration else { return }
                        continue
                    }
                    resolvedResult = result
                    lines = candidateLines
                    break
                } catch let apiError as APIError where apiError.isCancellation {
                    return
                } catch {
                    guard !Task.isCancelled, generation == requestGeneration else { return }
                    if let fallback = lastPreparingFallback {
                        resolvedResult = fallback.0
                        lines = fallback.1
                        break
                    }
                    throw error
                }
            }
            guard let result = resolvedResult else { return }
            let withholds: Bool
            switch agreement.step(result, generation: .init(
                refreshToken: refreshToken, range: readRange.rawValue, expectation: expectation)) {
            case .refetch:
                // Discarded, never drawn: one more read for this generation.
                await loadData(forceFresh: true)
                return
            case .adopt(let withholdsCurrentColumn):
                withholds = withholdsCurrentColumn
            }
            guard !Task.isCancelled, generation == requestGeneration else { return }
            await giveWholeHistoryItsGrace14007()
            guard !Task.isCancelled, generation == requestGeneration,
                  coming == nil || coming == pendingRange14007 else { return }
            withholdsCurrent = withholds
            data = lines.map { VerifiedTitleHistory.drawing($0, over: result) } ?? result
            settlementResults = lines.map { VerifiedTitleHistory.settlementResults($0, over: result) } ?? []
            requestedHours = fetchHours
            if let coming {
                selectedRange = coming
                pendingRange14007 = nil
            }
            if isFirstScreenInline192A, let data {
                wholeHistory14007.extend(with: .init(timeline: data, settlementResults: settlementResults))
                if selectedRange == .season { drawWholeHistory14007() }
            }
            if selectedNames.isEmpty {
                selectedNames = Set(result.outcomes.prefix(3).map(\.name))
            }
            error = nil
            loading = false
            if let outcomes = data?.outcomes {
                onTimelineOutcomesLoaded?(outcomes)
            }
        } catch let apiError as APIError {
            guard !Task.isCancelled, generation == requestGeneration else { return }
            if apiError.isCancellation {
                // Task cancelled (e.g. view disappeared) — don't show error
                return
            }
            await giveWholeHistoryItsGrace14007()
            guard !Task.isCancelled, generation == requestGeneration else { return }
            let keepsChart = keepsTheChart14007(without: coming)
            if let seconds = FuturesPriceReadCooldown.timelineRetrySeconds(for: apiError) {
                if !keepsChart {
                    self.error = "Probabilities are temporarily unavailable. Trying again shortly."
                    errorIsRetryable = true
                    loading = false
                }
                // A successful detail must not strand its chart after the last
                // invalidation. Retry transport failures boundedly; respect a
                // server cooldown when the response provides one.
                try? await Task.sleep(nanoseconds: UInt64(min(seconds, 86_400) * 1_000_000_000))
                guard !Task.isCancelled, generation == requestGeneration else { return }
                await loadAgain14007()
                return
            }
            if keepsChart { return }
            switch apiError {
            case .networkError:
                self.error = "Connection failed. Check your network."
                errorIsRetryable = true
            case .httpError(let code, _) where code == 404:
                self.error = "Market history not available"
                errorIsRetryable = false
            case .httpError(let code, _) where code >= 500:
                self.error = "Server error. Try again in a moment."
                errorIsRetryable = true
            case .httpError:
                self.error = "Failed to load timeline"
                errorIsRetryable = true
            case .decodingError:
                self.error = "Failed to load timeline"
                errorIsRetryable = true
            case .invalidURL:
                self.error = "Failed to load timeline"
                errorIsRetryable = false
            }
            loading = false
        } catch {
            guard !Task.isCancelled, generation == requestGeneration else { return }
            await giveWholeHistoryItsGrace14007()
            guard !Task.isCancelled, generation == requestGeneration,
                  !keepsTheChart14007(without: coming) else { return }
            self.error = "Failed to load timeline"
            errorIsRetryable = true
            loading = false
        }
    }

    /// #10244 — the verified chart's lines; nil (draw the timeline as served) for
    /// every source-mode chart.
    private static func verifiedHistoryLines(
        marketId: Int,
        hours: Int,
        top: Int = 50,
        fullRange: Bool,
        when verified: Bool,
        fetcher: HistoryFetcher? = nil
    ) async throws -> FuturesHistoryResponse? {
        guard verified else { return nil }
        if let fetcher {
            return try await fetcher(marketId, hours, top, fullRange, false)
        }
        return try await APIClient.shared.fetchFuturesHistory(
            marketId: marketId, hours: hours, fullRange: fullRange)
    }

    // MARK: - The Small Card's Range (#14007, #14887)

    private var wholeHistory14007: EvolutionFullHistory14007 { fullHistory14007 ?? ownFullHistory14007 }

    /// The small card on a shorter range than "All": what it holds says nothing about older readings.
    private var mayHaveOlder14007: Bool { isFirstScreenInline192A && selectedRange != .season }

    /// "Only 2 readings seen so far" is about everything there is, so not said of a week.
    private var notedReadings14007: Int? { mayHaveOlder14007 ? nil : data?.observationTimes }

    /// 0 on the small card, whose caption already says where the line begins: no "only go back" note.
    private var notedHours14007: Int { isFirstScreenInline192A ? 0 : requestedHours }

    /// Asks for the whole history, or joins the ask already out, and draws it when it comes.
    private func readWholeHistory14007() {
        pendingRange14007 = .season
        refusedRange14007 = nil
        if let whole = wholeHistory14007.cachedPayload {
            showWholeHistory14007(whole)
            return
        }
        let marketId = marketId
        let top = Self.requestedTopCount(
            isFirstScreenInline: isFirstScreenInline192A,
            firstScreenLimit: firstScreenOutcomeLimit192A
        )
        let representation = representation
        let expectation = expectation
        let resolvedTimelineFetcher: TimelineFetcher = timelineFetcher ?? { marketId, top, hours, representation, fullRange, fresh in
            try await APIClient.shared.fetchProbabilityTimeline(
                marketId: marketId, top: top, hours: hours, representation: representation,
                fullRange: fullRange, fresh: fresh
            )
        }
        let resolvedHistoryFetcher: HistoryFetcher = historyFetcher ?? { marketId, hours, topN, fullRange, fresh in
            try await APIClient.shared.fetchFuturesHistory(
                marketId: marketId, hours: hours, topN: topN, fullRange: fullRange, fresh: fresh
            )
        }
        let ask = wholeHistory14007.start {
            await Self.fetchWholeHistory14007(
                marketId: marketId,
                top: top,
                representation: representation,
                expectation: expectation,
                timelineFetcher: resolvedTimelineFetcher,
                historyFetcher: resolvedHistoryFetcher
            )
        }
        Task {
            let whole = await ask.value
            if whole != nil, data == nil {
                // The week's answer carries the numbers of now. While there is still time to have
                // both, the first paint waits for it: one paint, not two.
                try? await Task.sleep(for: wholeHistory14007.timeLeft(of: wholeHistoryGrace14007))
            }
            guard !ask.isCancelled else { return }
            showWholeHistory14007(whole)
        }
    }

    /// The whole history came: draw it. Or it was refused: what is drawn stays, and the caption says so.
    private func showWholeHistory14007(_ whole: EvolutionFullHistory14007.Payload?) {
        guard pendingRange14007 == .season else { return }
        pendingRange14007 = nil
        guard let whole else {
            refusedRange14007 = .season
            return
        }
        if let data {
            wholeHistory14007.extend(with: .init(timeline: data, settlementResults: settlementResults))
        } else {
            withholdsCurrent = expectation.map { !$0.agrees(with: whole.timeline) } ?? false
        }
        crosshair = nil
        drawWholeHistory14007()
        error = nil
        loading = false
        if let outcomes = data?.outcomes {
            onTimelineOutcomesLoaded?(outcomes)
        }
    }

    private func drawWholeHistory14007() {
        guard let whole = wholeHistory14007.cachedPayload else { return }
        data = whole.timeline
        settlementResults = whole.settlementResults
        selectedRange = .season
    }

    /// Before the first paint only: the whole history gets what is left of its time, so a card whose
    /// history is ready never flashes a week first.
    private func giveWholeHistoryItsGrace14007() async {
        guard data == nil, pendingRange14007 == .season,
              let whole = await wholeHistory14007.answer(within: wholeHistoryGrace14007) else { return }
        showWholeHistory14007(whole)
    }

    /// A refused read never takes a drawn chart off the small card. The range that did not come is
    /// named in the caption, and numbers the page has since moved on from are no longer printed.
    private func keepsTheChart14007(without coming: EvolutionTimeRange?) -> Bool {
        guard isFirstScreenInline192A, let data else { return false }
        if let coming, coming == pendingRange14007 {
            pendingRange14007 = nil
            refusedRange14007 = coming
        }
        if let expectation, !expectation.agrees(with: data) { withholdsCurrent = true }
        loading = false
        return true
    }

    /// A card with nothing drawn starts over: the whole history first, then the week.
    private func loadAgain14007(forceFresh: Bool = false) async {
        if isFirstScreenInline192A, data == nil, !Self.hasStarted14007(tournamentStart) {
            readWholeHistory14007()
        }
        await loadData(forceFresh: forceFresh)
    }

    /// A tap on one of the card's own choices.
    private func chooseRange14887(_ range: EvolutionTimeRange) {
        crosshair = nil
        refusedRange14007 = nil
        if data != nil, range == selectedRange {
            // Back to what is drawn: whatever was on its way is no longer wanted.
            pendingRange14007 = nil
            return
        }
        guard range != .season else {
            readWholeHistory14007()
            // Nothing drawn yet: the week still stands in for it.
            if data == nil { Task { await loadData() } }
            return
        }
        pendingRange14007 = range
        if holdsALine14887(for: range) {
            // Drawn at once from the history in hand, and more finely when its own read comes.
            drawWholeHistory14007()
            selectedRange = range
            pendingRange14007 = nil
        }
        Task { await loadData() }
    }

    /// Whether the whole history in hand has at least two readings inside `range`.
    private func holdsALine14887(for range: EvolutionTimeRange) -> Bool {
        let cutoff = Self.timeCutoff(
            for: range, tournamentStart: parsedTournamentStart, now: referenceNow ?? Date()) ?? Date.distantPast
        let latest = wholeHistory14007.cachedPayload?.timeline.timeline.suffix(2) ?? []
        return latest.count == 2 && latest.allSatisfy { ($0.timestamp.asDate ?? Date.distantPast) >= cutoff }
    }

    private nonisolated static let fullRangeRetryLimit14007 = 3

    nonisolated static func preparingFullRangeRetryDelay14007(
        for drawn: ProbabilityTimelineResponse
    ) -> Duration? {
        guard !EvolutionFullRange.broughtTheWholeHistory(drawn),
              drawn.preparingFullRange == true else { return nil }
        return .seconds(min(max(drawn.retryAfterSeconds ?? 20, 1), 60))
    }

    /// #14007 — one full ask. A server that is still putting the whole history together answers with a
    /// shorter chart and says when to ask again; that is waited for, never drawn as "All". Nil is a
    /// refusal.
    private nonisolated static func fetchWholeHistory14007(
        marketId: Int,
        top: Int,
        representation: FuturesRepresentation,
        expectation: VerifiedTitleChartExpectation?,
        timelineFetcher: @escaping TimelineFetcher,
        historyFetcher: @escaping HistoryFetcher
    ) async -> EvolutionFullHistory14007.Payload? {
        let fullHours = 4320
        do {
            for triesLeft in (0..<Self.fullRangeRetryLimit14007).reversed() {
                async let detailHistory = verifiedHistoryLines(
                    marketId: marketId,
                    hours: fullHours,
                    top: top,
                    fullRange: true,
                    when: VerifiedTitleHistory.drawsSourceHistory(
                        detail: expectation?.representation,
                        response: nil
                    ),
                    fetcher: historyFetcher
                )
                let result = try await timelineFetcher(marketId, top, fullHours, representation, true, false)
                guard !Task.isCancelled else { return nil }
                var lines = try await detailHistory
                if lines == nil, VerifiedTitleHistory.drawsSourceHistory(
                    detail: expectation?.representation,
                    response: result.effectiveRepresentation
                ) || VerifiedTitleHistory.needsCanonicalHistory(for: result) {
                    lines = try await verifiedHistoryLines(
                        marketId: marketId,
                        hours: fullHours,
                        top: top,
                        fullRange: true,
                        when: true,
                        fetcher: historyFetcher
                    )
                }
                guard !Task.isCancelled else { return nil }
                let drawn = lines.map { VerifiedTitleHistory.drawing($0, over: result) } ?? result
                if EvolutionFullRange.broughtTheWholeHistory(drawn) {
                    return EvolutionFullHistory14007.Payload(
                        timeline: drawn,
                        settlementResults: lines.map { VerifiedTitleHistory.settlementResults($0, over: result) } ?? []
                    )
                }
                guard triesLeft > 0, let delay = Self.preparingFullRangeRetryDelay14007(for: drawn) else {
                    return nil
                }
                try await Task.sleep(for: delay)
            }
            return nil
        } catch {
            return nil
        }
    }

    // MARK: - Computed

    /// The rows this render draws, each carrying WHERE IN THE SERVED FIELD it came
    /// from.
    ///
    /// #8109: the percent a row prints is decided once over the whole served field
    /// and looked up positionally, so the index has to survive the two things this
    /// property does to the list — dropping `Field` and truncating to the reader's
    /// `Top N` chip. Carrying it is what stops the lookup being keyed on `name`,
    /// which is this table's identity everywhere else (`selectedNames`, the
    /// `ForEach`, `colorForOutcome`) and is one served duplicate away from handing
    /// two rows one number.
    private var displayedRows: [(servedIndex: Int, outcome: TimelineOutcomeMeta)] {
        guard data != nil else { return [] }
        let filtered = servedOutcomes.enumerated()
            .filter { $0.element.name != "Field" }
            .map { (servedIndex: $0.offset, outcome: $0.element) }
        if topFilter >= filtered.count { return filtered }
        return Array(filtered.prefix(topFilter))
    }

    private var displayedOutcomes: [TimelineOutcomeMeta] { displayedRows.map(\.outcome) }

    /// The card-level decision, taken ONCE over `data.outcomes` — the whole served
    /// field, not the rows on screen. See `EvolutionLeaderboardGeometry
    /// .renderedPercents(forServedField:)` for why the distinction is the fix.
    private var servedRenderedPercents: [Int?] {
        EvolutionLeaderboardGeometry.renderedPercents(forServedField: servedOutcomes)
    }

    /// The served metadata list the TABLE reads — the list itself, in its own
    /// order with its own names, unless #9387's agreement policy or the parent
    /// Atlas presentation (`#11666` Decide 10-C / 80-A) withheld the current
    /// column. History keys, colours and the Sum gate read `data`.
    nonisolated static func resolveServedOutcomes(
        _ outcomes: [TimelineOutcomeMeta],
        withholdsCurrent: Bool,
        withheldCurrentOutcomeIds: Set<Int> = []
    ) -> [TimelineOutcomeMeta] {
        let afterPolicy = withholdsCurrent ? VerifiedTitleChartPolicy.withholdingCurrent(outcomes) : outcomes
        guard !withheldCurrentOutcomeIds.isEmpty else { return afterPolicy }
        return afterPolicy.map { outcome in
            guard let id = outcome.id, withheldCurrentOutcomeIds.contains(id) else { return outcome }
            return outcome.withholdingCurrent()
        }
    }

    private var servedOutcomes: [TimelineOutcomeMeta] {
        Self.resolveServedOutcomes(
            data?.outcomes ?? [],
            withholdsCurrent: withholdsCurrent,
            withheldCurrentOutcomeIds: withheldCurrentOutcomeIds
        )
    }

    /// #9387 — the verified-context caption, from this response's own basis.
    private var historyCaption: String? {
        guard let data else { return nil }
        return VerifiedTitlePresentation.chartCaption(
            data, expected: expectation, displayed: displayedOutcomes,
            withholdsCurrent: withholdsCurrent)
    }

    @ViewBuilder
    private var historyCaptionRow: some View {
        if let caption = historyCaption {
            Text(caption)
                .font(noteFont14887)
                .foregroundStyle(.secondary)
                .fixedSize(horizontal: false, vertical: true)
                .frame(maxWidth: .infinity, alignment: .leading)
                .padding(.horizontal)
                .padding(.top, 2)
                .padding(.bottom, 6)
        }
    }

    /// Whether adding this market's outcomes up produces a probability — decided
    /// ONCE over the whole served field, like `servedRenderedPercents` above and for
    /// the same reason. See `EvolutionCombinedLinePolicy` for the measurement.
    ///
    /// Gates the `Sum` control AND the line independently. Two gates rather than one
    /// because they can disagree: `showCombinedProbability` survives in `@State`
    /// across a reload, and the rig can seed it true at launch, so hiding only the
    /// checkbox would leave a market able to draw a line its reader can no longer
    /// turn off.
    private var fieldSupportsCombinedLine: Bool {
        EvolutionCombinedLinePolicy.fieldIsOneQuestion(servedOutcomes: data?.outcomes ?? [])
    }

    /// How many lines this chart can draw at all: the served field without `Field`,
    /// BEFORE the reader's `Top N` chip truncates it (#9140). Deciding the controls
    /// off `displayedOutcomes` instead would let a chip hide itself — pick Top 5 on a
    /// twelve-row board and the group would see five rows and vanish with it.
    private var drawableOutcomeCount: Int {
        (data?.outcomes ?? []).filter { $0.name != "Field" }.count
    }

    private var displayedNames: [String] { displayedOutcomes.map(\.name) }

    private var orderedHeadlineNames192A: [String] {
        if let names = headlineContenderNames, !names.isEmpty {
            let valid = names.filter { candidate in
                displayedNames.contains(candidate)
                    || (data?.outcomes.contains(where: { $0.name == candidate }) == true)
            }
            if !valid.isEmpty { return valid }
            return names
        }
        return Array(displayedNames.prefix(4))
    }

    private var effectiveSelected: Set<String> {
        if isFirstScreenInline192A {
            return Set(orderedHeadlineNames192A)
        }
        return selectedNames.isEmpty ? Set(displayedNames.prefix(3)) : selectedNames
    }

    /// Time-filtered cutoff date for chart entries.
    private var timeCutoff: Date? {
        Self.timeCutoff(
            for: selectedRange,
            tournamentStart: parsedTournamentStart,
            now: referenceNow ?? Date()
        )
    }

    /// The client-side cutoff per chip. The widest chip has none, so every instant a
    /// `range=full` read serves — however far before `hours` it lies — is drawn (#683).
    static func timeCutoff(for range: EvolutionTimeRange, tournamentStart: Date?,
                           now: Date = Date()) -> Date? {
        switch range {
        case .season:
            return nil
        case .week:
            return Calendar.current.date(byAdding: .day, value: -7, to: now)
        case .tournament:
            guard let start = tournamentStart else { return nil }
            return start.addingTimeInterval(-3600 * 6)
        case .day:
            return Calendar.current.date(byAdding: .hour, value: -24, to: now)
        case .today:
            return Calendar.current.startOfDay(for: now)
        }
    }

    private var chartEntries: [EvolutionPoint] {
        guard let data else { return [] }
        let namesForPlot = isFirstScreenInline192A ? effectiveSelected : Set(displayedNames)
        let combinedRequested = isFirstScreenInline192A ? false : (showCombinedProbability && !firstScreenCompact192A)
        return Self.chartPoints(
            timeline: data.timeline, names: namesForPlot, selected: effectiveSelected,
            cutoff: timeCutoff, showCombined: combinedRequested,
            // Hoisted: a card-level fact, not a per-entry one, and the loop runs
            // once per served instant (584 on 56775596).
            supportsCombined: fieldSupportsCombinedLine)
    }

    /// The points the chart draws, the crosshair reads and the axis spans — off
    /// the timeline it holds, which on a verified chart carries no settlement
    /// point (#10955).
    static func chartPoints(
        timeline: [TimelineEntry], names: Set<String>, selected effectiveSelected: Set<String>,
        cutoff: Date?, showCombined showCombinedProbability: Bool, supportsCombined: Bool
    ) -> [EvolutionPoint] {
        var points: [EvolutionPoint] = []
        // Track latest known probabilities for the combined line
        var latestProbs: [String: Double] = [:]

        for entry in timeline {
            guard let date = entry.timestamp.asDate else { continue }
            if let cutoff, date < cutoff { continue }

            for (name, prob) in entry.outcomes where names.contains(name) {
                points.append(EvolutionPoint(
                    date: date,
                    name: name,
                    probability: prob * 100,
                    isCombined: false,
                    archive: entry.archive?[name]
                ))
                if effectiveSelected.contains(name) {
                    latestProbs[name] = prob * 100
                }
            }

            // Combined probability line
            if let combined = EvolutionCombinedLinePolicy.combinedProbability(
                showRequested: showCombinedProbability,
                fieldIsOneQuestion: supportsCombined,
                selectedCount: effectiveSelected.count,
                latestProbs: latestProbs
            ) {
                points.append(EvolutionPoint(
                    date: date,
                    name: "_combined",
                    probability: combined,
                    isCombined: true
                ))
            }
        }
        return Self.splitAtGaps(points)
    }

    /// #11989 / #11929 — defaults to `EvolutionSeriesGaps.neverAHole` so every
    /// outcome renders as one continuous solid run with zero gap bridges, matching
    /// web's `NEVER_A_HOLE_MS`. The combined line is always left whole.
    static func splitAtGaps(
        _ points: [EvolutionPoint],
        gapFloor: TimeInterval = EvolutionSeriesGaps.neverAHole
    ) -> [EvolutionPoint] {
        var points = points
        var bySeries: [String: [Int]] = [:]
        for (i, point) in points.enumerated() where !point.isCombined {
            bySeries[point.name, default: []].append(i)
        }
        for indices in bySeries.values {
            let runs = EvolutionSeriesGaps.runs(
                indices.map { points[$0].date },
                gapFloor: gapFloor
            )
            // Only a series that actually broke has points standing alone; an
            // unbroken one draws exactly as before (web: `dots` empty).
            let broke = (runs.last ?? 0) > 0
            var sizes: [Int: Int] = [:]
            for run in runs { sizes[run, default: 0] += 1 }
            for (k, i) in indices.enumerated() {
                points[i].run = runs[k]
                points[i].standsAlone = broke && sizes[runs[k]] == 1
            }
        }
        return points
    }

    /// #11184 — one bridge per step between runs, spanning exactly the two real
    /// observations either side of it.
    static func gapBridges(_ entries: [EvolutionPoint]) -> [EvolutionGapBridge] {
        var last: [String: EvolutionPoint] = [:]
        var bridges: [EvolutionGapBridge] = []
        for point in entries where !point.isCombined {
            if let previous = last[point.name], previous.run != point.run {
                bridges.append(EvolutionGapBridge(
                    id: "gap:\(point.name)#\(point.run)",
                    name: point.name, from: previous, to: point))
            }
            last[point.name] = point
        }
        return bridges
    }

    /// The window's prices per plotted outcome (the selected lines, never the
    /// combined line), for the #10141 "Unchanged" sentence.
    private var plottedSeries: [String: [Double]] {
        let selected = effectiveSelected
        return chartEntries.reduce(into: [:]) { series, point in
            guard !point.isCombined, selected.contains(point.name) else { return }
            series[point.name, default: []].append(point.probability)
        }
    }

    /// Distinct instants the CHOSEN window holds, counted off the same timeline and
    /// the same cutoff the plot is built from — not off `chartEntries`, whose count
    /// multiplies by however many outcomes are selected.
    private var windowInstants: Int {
        guard let data else { return 0 }
        let cutoff = timeCutoff
        return data.timeline.reduce(into: 0) { total, entry in
            guard let date = entry.timestamp.asDate else { return }
            if let cutoff, date < cutoff { return }
            total += 1
        }
    }

    /// Distinct instants the RESPONSE holds, whatever window was asked for. The
    /// route routinely answers with more than it was asked for — 59165099 returned
    /// 2,160 hours against a 168-hour request — and that surplus is exactly the
    /// history #7350 is about.
    private var totalInstants: Int {
        data?.timeline.reduce(into: 0) { total, entry in
            if entry.timestamp.asDate != nil { total += 1 }
        } ?? 0
    }

    private var windowWord: String { Self.windowWord(for: selectedRange) }

    /// #683 — the line that says which drawn prices are Kalshi's recorded
    /// intervals rather than our live readings. Counted over every line the plot
    /// draws (faint ones included) in the chosen window, so no archived value is
    /// on screen unlabelled.
    private var archiveNote: String? {
        guard let data else { return nil }
        let drawn = EvolutionArchiveProvenance.drawnMarks(
            in: data.timeline, names: Set(displayedNames), cutoff: timeCutoff)
        return EvolutionArchiveProvenance.note(marks: drawn.marks, drawnValues: drawn.values)
    }

    /// How a UI test finds the archive line.
    static let archiveNoteIdentifier = "evolution-archive-note"

    // MARK: - Axis, Coverage and Observation Marks (#7077)

    /// How to tick and label this chart's time axis.
    ///
    /// 🔴 #7077 — THE AXIS WAS LABELLED FROM THE CHIP THE READER PRESSED, NOT FROM
    /// THE DATA IT DREW. `7d` took `month().day()` whatever came back, so *The Game
    /// Awards: Game of the Year* — 20 hours of prices inside a 168-hour request —
    /// printed **Sep 18 · Sep 18 · Sep 18 · Sep 18 · Sep 18 · Sep…** across the
    /// bottom of Alex's phone, six labels touching each other, the last one cut off.
    /// *Meta announces a training pause* printed **Sep 15 · Sep 16 · Sep 16 · Sep 17
    /// · Sep 17 · …** for the same reason. A duplicated label is the same lie as a
    /// wrong one (#3269).
    ///
    /// ✅ THERE IS NO NEW RULE HERE. `OddsChartView.xAxisPlan` already chooses a
    /// stride from the domain and adds a weekday or an hour exactly when the domain
    /// needs one, its label widths are re-measured by the suite at the axis's own
    /// 9pt across a locale set, and `ScoreDifferentialChartView` adopted it for
    /// precisely this reason — the copy it used to carry had silently stopped
    /// matching, and two stacked charts drew two clocks (#3238). This chart was the
    /// third one, still on `.automatic(desiredCount: 5)`.
    static func axisPlan(
        for dates: [Date], plotWidth: CGFloat = 0, calendar: Calendar = .current,
        labelScale: CGFloat = 1
    ) -> OddsChartView.XAxisPlan {
        guard let lo = dates.min(), let hi = dates.max() else {
            let now = Date()
            return OddsChartView.xAxisPlan(
                for: now...now, plotWidth: plotWidth, calendar: calendar,
                labelScale: labelScale)
        }
        return OddsChartView.xAxisPlan(
            for: lo...hi, plotWidth: plotWidth, calendar: calendar, labelScale: labelScale)
    }

    /// The size the date axis is drawn at, in points.
    ///
    /// 🔴 #4445 — THE DATES WERE PINNED AT 9pt WHILE EVERYTHING AROUND THEM GREW.
    /// Alex's TestFlight 1.0.1 (20), iPhone 18 Pro Max at the largest accessibility
    /// size, NFL Super Bowl Winner (86832): large y-axis percentages and controls
    /// beside minuscule dates. The 9pt pin was how the Sept 21 fit stopped the
    /// labels overprinting — and a date nobody can read is not a fixed axis.
    ///
    /// ✅ The dates now scale with the reader's text size the way the y-axis's
    /// `caption2` does, from the same 9pt at the default size, and the planner is
    /// told the size (`labelScale`) so it chooses fewer, wider-spaced ticks.
    ///
    /// **The ceiling is what keeps two dates on the axis.** Uncapped, `caption2`
    /// takes a 9pt date past 30pt at `.accessibility5`; one German "28. Sept." is
    /// then ~130pt, a two-label axis needs ~270pt of plot, and a 375pt phone whose
    /// y-axis has grown too has less than that — so the planner would coarsen until
    /// a season chart named a single date, or none. 16pt is where `caption2`'s own
    /// curve reaches at `.accessibility1`: nearly twice the default, larger than the
    /// y-axis reads at the default size, and still two-plus dates at 375pt.
    static let axisLabelBasePointSize: CGFloat = 9
    static let axisLabelMaxPointSize: CGFloat = 16

    /// #14887 — neither axis of the small card is drawn smaller than the page's own text.
    static let cardAxisPointSize14887: CGFloat = 15

    /// What the date axis draws: a stride at the reader's size, or — when no stride
    /// at that size puts two ticks inside the window — the window's first and last
    /// instant, at the reader's size.
    ///
    /// 🔴 Planning at the reader's size alone EMPTIED the axis. Simulator, iPhone 18
    /// Pro Max at `.accessibility5`, Super Bowl Winner on `7d`: at 16pt the only
    /// stride whose labels cleared each other across the 297pt plot was 7 days — one
    /// stride over a 7-day window, which the charting framework aligns to its own
    /// origin, so NO tick landed inside the domain. Stepping the size down until a
    /// finer stride fitted was tried next and photographed on a 375pt phone (232pt of
    /// plot): the 7d dates stepped back to 9.5pt — build 20's minuscule dates again.
    ///
    /// ✅ Two whole strides inside the domain always put two ticks inside it,
    /// whatever the alignment, so that is the bar for a stride. Below the bar the
    /// axis names where the window starts and where it ends — two labels, anchored
    /// inward (#3237), at the size the reader chose; only if even those two cannot
    /// clear each other does the size step down. At 9pt (every default-size reader)
    /// the result is exactly the plan it always was.
    struct AxisLayout: Equatable {
        let plan: OddsChartView.XAxisPlan
        let pointSize: CGFloat
        /// Set only for the endpoints fallback: the instants to label.
        let endpoints: [Date]?
    }

    static func axisLayout(
        for dates: [Date], plotWidth: CGFloat, maxPointSize: CGFloat,
        calendar: Calendar = .current, labelsTheMiddle: Bool = false
    ) -> AxisLayout {
        let size = max(maxPointSize, axisLabelBasePointSize)
        let plan = axisPlan(
            for: dates, plotWidth: plotWidth, calendar: calendar,
            labelScale: size / axisLabelBasePointSize)
        guard size > axisLabelBasePointSize,
              let lo = dates.min(), let hi = dates.max(), hi > lo else {
            return AxisLayout(plan: plan, pointSize: size, endpoints: nil)
        }
        let span = hi.timeIntervalSince(lo)
        // Past two years the strides run out at these sizes, and the last one names days with no year.
        let losesTheYear = span >= 730 * 86400 && plan.labelStyle == .calendarDay
        if span / nominalSeconds(of: plan) >= 2, !losesTheYear {
            return AxisLayout(plan: plan, pointSize: size, endpoints: nil)
        }
        let style = endpointStyle(from: lo, to: hi, calendar: calendar)
        let endsPlan = OddsChartView.XAxisPlan(
            component: plan.component, count: plan.count, labelStyle: style)
        var endsSize = size
        while endsSize > axisLabelBasePointSize, plotWidth > 0,
              plotWidth < OddsChartView.xAxisRequiredSpacing(
                labelWidth: OddsChartView.xAxisLabelWidth(for: style)
                    * endsSize / axisLabelBasePointSize,
                labelCount: 2) {
            endsSize = max(endsSize - 0.5, axisLabelBasePointSize)
        }
        // The small card's larger dates leave room for a third; `axisTicks` drops it where it crowds.
        let ends: [Date] = labelsTheMiddle ? [lo, lo.addingTimeInterval(span / 2), hi] : [lo, hi]
        return AxisLayout(plan: endsPlan, pointSize: endsSize, endpoints: ends)
    }

    /// Tick instants chosen once for both the gridlines/reserved row and
    /// `ChartTimeAxisLabels`, thinning any duplicate or edge-clamped collision.
    static func axisTicks(
        for dates: [Date], plotWidth: CGFloat, axis: AxisLayout,
        calendar: Calendar = .current
    ) -> [Date] {
        guard let lo = dates.min(), let hi = dates.max() else { return [] }
        guard hi > lo else { return [lo] }
        let domain = lo...hi
        let scale = axis.pointSize / axisLabelBasePointSize
        let rawTicks: [Date]
        if let endpoints = axis.endpoints {
            rawTicks = endpoints
        } else if plotWidth > 0 {
            rawTicks = OddsChartView.xAxisContextTicks(
                for: domain, plan: axis.plan, plotWidth: plotWidth,
                labelScale: scale, calendar: calendar)
        } else {
            rawTicks = OddsChartView.xAxisTicks(
                for: domain, plan: axis.plan, calendar: calendar)
        }
        guard rawTicks.count >= 2 else { return rawTicks }

        var labelFormat = axis.plan.format(in: calendar.timeZone)
        labelFormat.calendar = calendar
        let firstLabel = labelFormat.format(rawTicks[0])
        let lastLabel = labelFormat.format(rawTicks[rawTicks.count - 1])

        var unique: [Date] = [rawTicks[0]]
        var lastKeptLabel = firstLabel
        for tick in rawTicks.dropFirst().dropLast() {
            let formatted = labelFormat.format(tick)
            guard formatted != lastKeptLabel, formatted != lastLabel else { continue }
            unique.append(tick)
            lastKeptLabel = formatted
        }
        if lastLabel != lastKeptLabel || unique.count == 1 {
            unique.append(rawTicks[rawTicks.count - 1])
        }

        guard plotWidth > 0, unique.count >= 2 else { return unique }
        let labelWidth = OddsChartView.xAxisLabelWidth(for: axis.plan.labelStyle) * scale
        let minStep = labelWidth + OddsChartView.xAxisLabelMinGap
        let duration = hi.timeIntervalSince(lo)
        func center(_ date: Date) -> CGFloat {
            let rawX = CGFloat(date.timeIntervalSince(lo) / duration) * plotWidth
            return OddsChartView.xAxisLabelCenters(
                tickPositions: [rawX], plotWidth: plotWidth, labelWidth: labelWidth)[0]
        }

        let closing = center(unique[unique.count - 1])
        var cleared: [Date] = [unique[0]]
        var prevCenter = center(unique[0])
        for tick in unique.dropFirst().dropLast() {
            let x = center(tick)
            if x - prevCenter >= minStep && closing - x >= minStep {
                cleared.append(tick)
                prevCenter = x
            }
        }
        if closing - prevCenter >= minStep {
            cleared.append(unique[unique.count - 1])
        }
        return cleared
    }

    /// The label two endpoints need to be told apart — the same no-duplicate rule
    /// as the stride ladder, with the whole window as the stride.
    static func endpointStyle(
        from lo: Date, to hi: Date, calendar: Calendar
    ) -> OddsChartView.XAxisPlan.LabelStyle {
        let span = hi.timeIntervalSince(lo)
        if span >= 180 * 86400 { return .monthAndYear }
        if span >= 86400 { return .calendarDay }
        if !calendar.isDate(lo, inSameDayAs: hi) { return .dayAndTime }
        return .timeOfDay
    }

    /// A stride's nominal length — the same estimate `OddsChartView`'s ladder uses.
    static func nominalSeconds(of plan: OddsChartView.XAxisPlan) -> TimeInterval {
        switch plan.component {
        case .minute: return TimeInterval(plan.count) * 60
        case .hour: return TimeInterval(plan.count) * 3600
        default: return TimeInterval(plan.count) * 86400
        }
    }

    static func axisLabelPointSize(at size: DynamicTypeSize) -> CGFloat {
        #if os(iOS)
        let traits = UITraitCollection(
            preferredContentSizeCategory:
                CalibrationSourceTableGeometry.CellFont.contentSizeCategory(size))
        let scaled = UIFontMetrics(forTextStyle: .caption2)
            .scaledValue(for: axisLabelBasePointSize, compatibleWith: traits)
        return min(max(scaled, axisLabelBasePointSize), axisLabelMaxPointSize)
        #else
        // A Mac window has no accessibility text-size ladder to follow.
        return axisLabelBasePointSize
        #endif
    }

    /// A series this sparse is drawn with its observations ON it.
    ///
    /// 🔴 THE META CHART WAS TWO STRAIGHT LINES CROSSING, drawn from **two** prices
    /// per outcome 75 hours apart, and it reads as a market sliding steadily from
    /// 85% to 5% over three days. Nothing between those two instants was observed
    /// and nothing may be invented — so the honest change is not to the line, it is
    /// to say where the line has evidence. Above this count the dots stop being
    /// information and become texture, and the line alone is fair.
    static let sparseObservationLimit = 12

    static func showsObservationMarks(distinctInstants: Int) -> Bool {
        distinctInstants >= 1 && distinctInstants <= sparseObservationLimit
    }

    /// One plain line about how much of the chosen window this market has actually
    /// been priced for — or nil when the window is substantially covered and the
    /// chart needs no caption at all.
    ///
    /// The reader presses `7d` and gets a chart; nothing on it could say that the
    /// market has only existed for a day of that week. This is the smallest true
    /// sentence that closes the gap, and it is silent in the ordinary case — an
    /// absent explanation beats an unhelpful one (#871).
    ///
    /// Count first, span second: at one or two prices the count IS the story, and
    /// "prices only go back 3d" would imply a line where there are two dots.
    ///
    /// #683 — the span sentence is withheld when a full read's drawn span begins on
    /// a recovered venue record whose import is not complete: "prices only go back
    /// 30d" would then claim the record's edge is the question's open.
    ///
    /// #683 — a full read the server served `partial` says so first: older prices
    /// exist that are not drawn, so neither sentence below would be true.
    static func coverageNote(
        coverageHours: Double?, observationTimes: Int?, requestedHours: Int, servedHours: Int? = nil,
        historyRange: FuturesHistoryRange? = nil
    ) -> String? {
        if EvolutionFullRange.servedPartially(historyRange) { return EvolutionFullRange.partialNote }
        if servedHours != nil { return EvolutionFullRange.shorterNote }
        if let seen = observationTimes, seen > 0, seen <= 3 {
            return seen == 1 ? "Only one reading seen so far" : "Only \(seen) readings seen so far"
        }
        guard !EvolutionFullRange.earliestPointIsUnproven(historyRange) else { return nil }
        guard let covered = coverageHours, covered >= 0, requestedHours > 0 else { return nil }
        guard covered < Double(requestedHours) * 0.5 else { return nil }
        return "Readings only go back \(coverageSpanWord(covered))"
    }

    /// #10141 — *Will the Iranian regime fall before 2027?* (113200) on Alex's build 34:
    /// 168 venue prices in the week, every one 6.5%, drew one flat line that read as an
    /// empty chart ("Why are there no data points for 7 days?"). A constant series that
    /// was OBSERVED is a fact worth one line; nothing is smoothed or invented.
    ///
    /// Says "Unchanged <window>" only when every plotted outcome has at least two
    /// prices in the window and all of them are equal, and the window holds more
    /// instants than the "Only N readings seen so far" sentence covers — a two-dot line
    /// is not evidence of holding steady.
    static let heldSteadyMinimumInstants = 4

    static func heldSteadyNote(
        series: [String: [Double]], windowInstants: Int, windowWord: String
    ) -> String? {
        guard windowInstants >= heldSteadyMinimumInstants, !series.isEmpty else { return nil }
        for values in series.values {
            guard values.count >= 2, let low = values.min(), let high = values.max(),
                  high - low <= 1e-9 else { return nil }
        }
        return "Unchanged \(windowWord)"
    }

    // MARK: - A Window With Almost Nothing In It (#7350)

    /// What the card draws once a response is in hand.
    ///
    /// 🔴 #7350 — THE CONTROLS LIVED INSIDE THE "THERE IS A CHART" BRANCH, so the
    /// one state in which a reader most needs them was the one state that hid them.
    /// *Will federal capital gains taxes be cut in 2026?* (59165099) on Alex's
    /// TestFlight 1.0 (16): the route served **nine** observations reaching back to
    /// August 18 — the client asked for 168 hours and the route answered with 2,160
    /// — the default `7d` window filtered eight of them away, and the card fell to
    /// *"Limited price history available"* with no chips under it. The history was
    /// already on the phone, in the response the view was holding, and there was no
    /// way to ask for it.
    ///
    /// ✅ The controls are now OUTSIDE the branch and the sparse state is a first
    /// class card: chips, then one true line about what the chosen window holds.
    /// **The plot still needs two points** — one observation is a dot in time, and
    /// joining it to nothing is the invented interval #7077 was about — so the fix
    /// is reachability and honesty, not a line drawn through a single price.
    enum CardBody: Equatable {
        /// The chart, its caption and its leaderboard.
        case plot
        /// Controls and one true sentence, no plot.
        case sparse(SparseCopy)
    }

    /// What the sparse card says, and — only when there is something to reach — how
    /// to reach it.
    struct SparseCopy: Equatable {
        let note: String
        let hint: String?
    }

    static func cardBody(
        windowPoints: Int, windowInstants: Int, totalInstants: Int, mayHaveOlder: Bool = false,
        windowWord: String, historyRange: FuturesHistoryRange? = nil
    ) -> CardBody {
        guard windowPoints < 2 else { return .plot }
        return .sparse(sparseCopy(
            windowInstants: windowInstants,
            totalInstants: totalInstants,
            mayHaveOlder: mayHaveOlder,
            windowWord: windowWord,
            historyRange: historyRange
        ))
    }

    /// The sentence, counted off the response rather than asserted.
    ///
    /// "Earlier" is the whole point: it distinguishes *we have never seen a price*
    /// from *we have eight prices and you are looking at the wrong week*, which the
    /// one sentence it replaces could not (gotcha #53 — an empty window and an empty
    /// history had the same words). The hint appears only in the second case, so it
    /// is never an instruction to go looking for something that is not there.
    ///
    /// #683 (CERT-4158) — a full read the server served `partial` withheld older
    /// prices it could not place, so when the window already holds everything the
    /// response carries, "No probability history yet" and "… seen so far" are both untrue:
    /// the card says the one partial sentence instead, as `coverageNote` does over a
    /// plot. A window with earlier readings outside it keeps its own sentence and its
    /// hint — that sentence is about the window, and the widest chip says the rest.
    ///
    /// #14007 — `mayHaveOlder`: the response is a week's own read, so what it does not hold is only
    /// "not in the last 7 days"; "yet" and "so far" would speak for months it never looked at.
    static func sparseCopy(
        windowInstants: Int, totalInstants: Int, mayHaveOlder: Bool = false, windowWord: String,
        historyRange: FuturesHistoryRange? = nil
    ) -> SparseCopy {
        // ONE clamp, not two: `guard seen > 0` below already sends every
        // non-positive total to the honest sentence, so wrapping this in
        // `max(0,)` as well was a second copy of the same rule — measured
        // equivalent over every input pair in -50...50 by native/260's
        // mutation run, which is exactly how a redundant guard shows up.
        // The clamp on `inWindow` is NOT redundant and stays: it is what
        // stops a negative window count inflating `earlier`.
        let seen = totalInstants
        let inWindow = max(0, min(windowInstants, seen))
        let earlier = seen - inWindow

        if earlier <= 0, EvolutionFullRange.servedPartially(historyRange) {
            return SparseCopy(note: EvolutionFullRange.partialNote, hint: nil)
        }

        guard seen > 0 || mayHaveOlder else {
            return SparseCopy(note: "No probability history yet", hint: nil)
        }

        // 🔴 The window count is NOT capped at one. `cardBody` gates on POINTS and
        // this sentence counts INSTANTS, and the two diverge: `chartEntries` only
        // emits a point for an outcome the card is displaying, so a timeline entry
        // carrying just `Field` (filtered out) or only outcomes past `topFilter`
        // is an instant with no point. Two such entries plus older history reached
        // `inWindow == 2` while the card was still sparse, and the old ternary read
        // every one of them as "One price". Count what is there.
        let windowPhrase: String
        switch inWindow {
        case 0: windowPhrase = "No readings \(windowWord)"
        case 1: windowPhrase = "One reading \(windowWord)"
        default: windowPhrase = "\(inWindow) readings \(windowWord)"
        }
        if earlier <= 0, mayHaveOlder { return SparseCopy(note: windowPhrase, hint: nil) }

        // Nothing older means the window already holds everything the response has,
        // so the window's own name would be noise — and on the widest chip (no
        // cutoff) it is always this branch. "so far" is true of every range.
        guard earlier > 0 else {
            return SparseCopy(
                note: inWindow == 1
                    ? "Only one reading seen so far"
                    : "\(inWindow) readings seen so far",
                // #14449: "78 readings" over an empty space left the reader asking where the
                // line was. Several readings and still no plot means the choices on this card
                // hold fewer than two of them.
                hint: inWindow == 1 ? nil : "Too few for the choices shown to draw a line")
        }

        let earlierPhrase = earlier == 1 ? "one earlier reading" : "\(earlier) earlier readings"
        let note = "\(windowPhrase) — \(earlierPhrase)"
        return SparseCopy(note: note, hint: "Try a longer range")
    }

    /// The window a chip actually selects, as it reads INSIDE the sentence — the
    /// preposition belongs to the phrase, because `Today` does not take one and
    /// every other window does ("No readings today", "No readings in the last 7 days").
    ///
    /// Named from the RANGE, never from the chip's own label: `Max` reads fine on a
    /// chip and not in a sentence, and the widest range's cutoff is nil — so when it
    /// is sparse, the window IS everything and the count sentence carries it without
    /// this word at all.
    static func windowWord(for range: EvolutionTimeRange) -> String {
        switch range {
        case .week: return "in the last 7 days"
        case .day: return "in the last 24 hours"
        case .today: return "today"
        case .tournament: return "during this event"
        case .season: return "in this range"
        }
    }

    static func coverageSpanWord(_ hours: Double) -> String {
        if hours < 1 { return "under an hour" }
        if hours < 48 { return "\(Int(hours.rounded()))h" }
        return "\(Int((hours / 24).rounded()))d"
    }

    // MARK: - Control Bar

    /// 🔴 #4199 — THREE GROUPS COMPETED FOR ONE ROW AND `Text` WAS THE ONLY THING
    /// IN IT THAT COULD GIVE, so SwiftUI took the width out of the words. At 402pt
    /// the bar read `Sea/son  7d  24/h  To-/day`; at 375pt it degraded to about one
    /// character per line (`Se/aso/n`). This is the control that decides what the
    /// chart underneath is showing, and it was unreadable at every phone width —
    /// not a narrow-phone edge case, the default state.
    ///
    /// ✅ TWO MODIFIERS AND A LAST RESORT. `lineLimit(1)` alone would only convert
    /// wrapping into truncation — the same information loss, which is #3966's
    /// finding — so each chip also claims its intrinsic width with `fixedSize`.
    /// That guarantees whole words and makes the row's real ink visible to the
    /// layout, and `ViewThatFits` then picks the widest arm that actually fits:
    /// roomy padding, else compact, else a horizontal scroller.
    ///
    /// **NO SECOND COPY OF THE ARITHMETIC.** There is deliberately no width model
    /// here to compare against — `ViewThatFits` measures the real chips at the real
    /// Dynamic Type size, so it cannot drift from a literal the way #3817's
    /// per-character bound did. `EvolutionControlBarLayoutTests` hosts these very
    /// views and asserts the row is ONE line tall at 375 and 402 across the
    /// vocabulary, including the mid-tournament `Event` variant.
    ///
    /// **`minimumScaleFactor` was measured and rejected** before this — see
    /// `CalibrationSourceTableGeometry`: SwiftUI scales sibling `Text` together, so
    /// it shrinks every chip in the row to half-rescue one, and still truncates.
    private var fullChartBar14887: some View {
        EvolutionControlBar(
            availableRanges: availableRanges,
            selectedRange: $selectedRange,
            showCombinedProbability: $showCombinedProbability,
            sumAvailable: !firstScreenCompact192A
                && fieldSupportsCombinedLine
                && EvolutionControlBar.sumHasSomethingToAdd(drawableOutcomes: drawableOutcomeCount),
            topAvailable: EvolutionControlBar.topHasSomethingToCut(drawableOutcomes: drawableOutcomeCount) && !firstScreenCompact192A,
            topFilter: $topFilter,
            seasonWord: EvolutionRangeVocabulary.seasonWord(
                sportCategory: data?.sportCategory,
                hasTournamentDates: hasTournamentDates
            ),
            onRangeChange: {
                crosshair = nil
                Task { await loadData() }
            }
        )
    }

    /// #14887 — the small card has its own, larger choices in its header.
    @ViewBuilder
    private var controlBar: some View {
        if isFirstScreenInline192A {
            firstScreenHeaderBar192A
        } else {
            fullChartBar14887
        }
    }

    // MARK: - Chart

    /// #11184 — dotted, and deliberately not the `[7, 4]` the combined line
    /// already uses: nothing here may be confused with a line that is data.
    static let gapBridgeDash: [CGFloat] = [1, 5]

    nonisolated static func yCeilingPercent192A(entries: [EvolutionPoint]) -> Double {
        let peak = entries.map(\.probability).max() ?? 50
        return ChartScaleRule201.futuresCeilingPercent(peakPercent: peak)
    }

    nonisolated static func shortEndLabel192A(
        name: String, percentValue: Double?, renderedPercent: Int? = nil
    ) -> String {
        let shortName = TeamShortName.futuresChartLabel(name)
        if let pct = percentValue {
            return "\(shortName) \(formatProbability(pct / 100, renderedPercent: renderedPercent))"
        }
        return shortName
    }

    nonisolated static func currentEndLabel192A(name: String, outcome: TimelineOutcomeMeta?) -> String {
        shortEndLabel192A(
            name: name,
            percentValue: outcome?.currentProbability.map { $0 * 100 },
            renderedPercent: outcome?.renderedPercent
        )
    }

    private func lineWidth(for name: String, isCombined: Bool) -> CGFloat {
        if isCombined { return 2.2 }
        if isFirstScreenInline192A { return 2.0 }
        if highlightedName == name { return 2.5 }
        return effectiveSelected.contains(name) ? 1.8 : 0.8
    }

    private func lineOpacity(for name: String, isCombined: Bool) -> Double {
        if isCombined { return highlightedName != nil ? 0.45 : 0.9 }
        // The small card plots only its own names (`chartEntries`), so nothing on it is dimmed.
        if isFirstScreenInline192A { return 1.0 }
        let isSelected = effectiveSelected.contains(name)
        let isHighlighted = highlightedName == nil || highlightedName == name
        return isSelected && isHighlighted ? 1 : (isSelected ? 0.2 : 0.1)
    }

    private var chartSection: some View {
        // Read once: a whole history is thousands of points, and each one asks for its line's place.
        let displayedNames = displayedNames
        let entries = chartEntries
        let ceiling192A = Self.yCeilingPercent192A(entries: entries)
        let bridges = Self.gapBridges(entries)
        let results = Self.resultMarks(settlementResults, entries: entries, names: displayedNames)
        // #7077 — how many instants this chart has evidence for, counted off the
        // points it is about to draw rather than off `observation_times`, which
        // describes the payload before the range cutoff filtered it.
        let showsObservationMarks = Self.showsObservationMarks(
            distinctInstants: Set(entries.map(\.date)).count)
        let visibleBoundaries: [EvolutionRoundBoundary]
        if let minDate = entries.map(\.date).min(),
           let maxDate = entries.map(\.date).max() {
            visibleBoundaries = roundBoundaries.filter { $0.date >= minDate && $0.date <= maxDate }
        } else {
            visibleBoundaries = roundBoundaries
        }
        var axisCalendar = calendar
        axisCalendar.timeZone = timeZone
        let axis = Self.axisLayout(
            for: entries.map(\.date), plotWidth: plotWidth,
            maxPointSize: max(
                Self.axisLabelPointSize(at: dynamicTypeSize),
                isFirstScreenInline192A ? Self.cardAxisPointSize14887 : 0),
            calendar: axisCalendar, labelsTheMiddle: isFirstScreenInline192A)
        let ticks = Self.axisTicks(
            for: entries.map(\.date), plotWidth: plotWidth,
            axis: axis, calendar: axisCalendar)

        let plotChart = Chart {
            // Round boundary vertical lines
            ForEach(visibleBoundaries) { boundary in
                RuleMark(x: .value("Round", boundary.date))
                    .lineStyle(StrokeStyle(lineWidth: 0.7, dash: [4, 3]))
                    .foregroundStyle(.secondary.opacity(0.3))
            }

            // Crosshair vertical line
            if let crosshair {
                RuleMark(x: .value("Crosshair", crosshair.date))
                    .lineStyle(StrokeStyle(lineWidth: 1, dash: [3, 2]))
                    .foregroundStyle(.primary.opacity(0.3))
            }

            // #11184 — the stretches nobody observed. Drawn first so the solid
            // runs paint over their ends; dotted and at a third of the line's own
            // opacity (web: `strokeDasharray="1 5"`, `strokeOpacity * 0.3`), so a
            // bridge is never louder than its line and never reads as data.
            ForEach(bridges) { bridge in
                ForEach([bridge.from, bridge.to]) { end in
                    LineMark(
                        x: .value("Time", end.date),
                        y: .value("Probability", end.probability),
                        series: .value("Series", bridge.id)
                    )
                    .foregroundStyle(by: .value("Participant", bridge.name))
                    .symbolSize(0)
                    .lineStyle(StrokeStyle(
                        lineWidth: lineWidth(for: bridge.name, isCombined: false),
                        lineCap: .round,
                        dash: Self.gapBridgeDash
                    ))
                    .opacity(lineOpacity(for: bridge.name, isCombined: false) * 0.3)
                }
            }

            // Data lines — one solid series per RUN (#11184), so the stroke
            // touches only real observations and never crosses a gap.
            ForEach(entries) { point in
                let seriesIndex = displayedNames.firstIndex(of: point.name) ?? 0
                let lineDash: [CGFloat] = {
                    if point.isCombined { return [7, 4] }
                    return DifferentiateWithoutColorSupport.seriesDash(
                        index: seriesIndex,
                        enabled: differentiateWithoutColor
                    )
                }()
                let symbolShape: BasicChartSymbolShape = (differentiateWithoutColor && !point.isCombined)
                    ? DifferentiateWithoutColorSupport.seriesSymbol(index: seriesIndex)
                    : .circle
                let markerArea: CGFloat = {
                    if showsObservationMarks || point.standsAlone {
                        return differentiateWithoutColor ? 26 : 14
                    }
                    return 0
                }()
                LineMark(
                    x: .value("Time", point.date),
                    y: .value("Probability", point.probability),
                    series: .value("Series", "\(point.name)#\(point.run)")
                )
                .foregroundStyle(by: .value("Participant", point.name))
                // #7077 — the dots ARE the observations. `symbolSize(0)` rather
                // than a branch: a conditional mark inside a ChartContentBuilder
                // is a second code path for the same series, and this is one
                // property of one mark. #11184: a point alone in its run is
                // always marked, or no segment would show it at all.
                .symbol(symbolShape)
                .symbolSize(markerArea)
                .lineStyle(StrokeStyle(
                    lineWidth: lineWidth(for: point.name, isCombined: point.isCombined),
                    lineCap: differentiateWithoutColor ? .butt : .round,
                    dash: lineDash
                ))
                .opacity(lineOpacity(for: point.name, isCombined: point.isCombined))
            }

            // #10955 — one result per settled line, on its own last price (see
            // `EvolutionResultMarks`). Not a line point: no stroke reaches it.
            // A line with no price has no y and is labelled in the overlay.
            ForEach(results) { mark in
                if let y = mark.y {
                    PointMark(
                        x: .value("Time", mark.date),
                        y: .value("Probability", y)
                    )
                    // The line's own colour, from the same scale the line takes it from.
                    .foregroundStyle(by: .value("Participant", mark.name))
                    .symbol { Self.resultSymbol(mark.outcome) }
                    .opacity(lineOpacity(for: mark.name, isCombined: false))
                    .accessibilityLabel(mark.name)
                    .accessibilityValue(mark.outcome.spoken)
                }
            }
        }
        .chartForegroundStyleScale(mapping: { (name: String) -> Color in
            if name == "_combined" { return Self.combinedColor }
            let idx = displayedNames.firstIndex(of: name) ?? orderedHeadlineNames192A.firstIndex(of: name) ?? 0
            return colorForOutcome(name: name, index: idx)
        })
        // Round boundary labels
        .chartOverlay { proxy in
            GeometryReader { geo in
                let plotFrame = geo[proxy.plotAreaFrame]
                // The PLOT's width, not the chart's — the axis planner fits labels
                // into the drawing area, and the y-axis gutter is not part of it.
                Color.clear.preference(
                    key: PlotWidthPreferenceKey.self,
                    value: plotFrame.width)

                ChartTimeAxisLabels(
                    ticks: ticks,
                    plan: axis.plan,
                    proxy: proxy,
                    plotFrame: plotFrame,
                    fontSizeOverride: axis.pointSize
                )

                ForEach(visibleBoundaries) { boundary in
                    if let xPos = proxy.position(forX: boundary.date) {
                        Text(boundary.label)
                            .font(.system(size: 10, weight: .bold))
                            .foregroundStyle(.secondary)
                            .padding(.horizontal, 4)
                            .padding(.vertical, 2)
                            .background(.ultraThinMaterial)
                            .clipShape(RoundedRectangle(cornerRadius: 4))
                            .position(x: xPos, y: 12)
                    }
                }

                // #10955 — a settled line with no price anywhere: its result in
                // words, ending at the last priced instant, outside the plot's
                // scale so it neither claims a value nor stretches the y axis.
                let unpriced = results.filter { $0.y == nil }
                if let edge = unpriced.first?.date, let xPos = proxy.position(forX: edge) {
                    let plot = geo[proxy.plotAreaFrame]
                    VStack(alignment: .trailing, spacing: 2) {
                        ForEach(unpriced) { mark in unpricedResultLabel(mark) }
                    }
                    .frame(width: max(0, plot.minX + xPos), alignment: .trailing)
                    .padding(.top, plot.minY + 22)
                    .allowsHitTesting(false)
                }

                // Touch overlay for crosshair. #6705.
                //
                // A SwiftUI `DragGesture` here starved FuturesDetailView's
                // ScrollView: this overlay is 280pt tall at full width, and an
                // identical 160pt swipe measured ~330pt of travel started off
                // the chart against 0.0pt started on it. FOUR compositions were
                // measured and all four read 0.0 — plain `.gesture`,
                // `.simultaneousGesture`, and each of those sequenced behind a
                // LongPressGesture. Removing the gesture entirely was the only
                // thing that scrolled, and that deletes the interaction.
                //
                // `shouldRecognizeSimultaneouslyWith` is the only layer that can
                // actually say "both of you may recognize this", so the scrub
                // runs on a UIKit pan. See `ChartScrubSurface` for the table.
                #if os(iOS)
                ChartScrubSurface(
                    onChange: { location, translation in
                        guard scrub.change(
                            width: translation.width,
                            height: translation.height
                        ) else {
                            // Latched vertical: the reader is scrolling, and
                            // because the pan now recognizes SIMULTANEOUSLY we
                            // are still being called throughout. Drop any
                            // crosshair placed by the undecided opening frames
                            // rather than letting it ride down the page.
                            crosshair = nil
                            return
                        }
                        updateCrosshair(at: location, proxy: proxy, geometry: geo)
                    },
                    onEnd: {
                        scrub.end()
                        crosshair = nil
                    }
                )
                #else
                // macOS: a trackpad scroll never contended for the touch, so
                // the ordinary gesture is correct and the UIKit bridge does not
                // exist to port.
                Color.clear
                    .contentShape(Rectangle())
                    .gesture(
                        DragGesture(minimumDistance: 0)
                            .onChanged { drag in
                                updateCrosshair(at: drag.location, proxy: proxy, geometry: geo)
                            }
                            .onEnded { _ in crosshair = nil }
                    )
                #endif
            }
        }
        .chartYAxis {
            if isFirstScreenInline192A {
                AxisMarks(position: .leading, values: [0.0, ceiling192A / 2.0, ceiling192A]) { value in
                    AxisGridLine(stroke: StrokeStyle(lineWidth: 0.5, dash: [3, 3]))
                    AxisValueLabel {
                        if let v = value.as(Double.self) {
                            Text("\(Int(v.rounded()))%")
                                .font(.system(size: max(scaledPercentSize14887, Self.cardAxisPointSize14887)))
                                .monospacedDigit()
                        }
                    }
                }
            } else {
                AxisMarks(position: .leading) { value in
                    AxisGridLine(stroke: StrokeStyle(lineWidth: 0.5, dash: [3, 3]))
                    AxisValueLabel {
                        if let v = value.as(Double.self) {
                            Text("\(Int(v))%")
                                .font(.caption2)
                        }
                    }
                }
            }
        }
        .chartXAxis {
            // #7077 — planned from the domain that is DRAWN. #4445 — at the size
            // the dates are DRAWN, too. And the visible dates are positioned by
            // `ChartTimeAxisLabels` from the same `ticks` so iOS 27's flipped
            // anchor behavior never collides adjacent labels (e.g. "Nov 19 Nov 21").
            AxisMarks(values: ticks) { _ in
                if axis.endpoints == nil {
                    AxisGridLine(stroke: StrokeStyle(lineWidth: 0.15))
                        .foregroundStyle(.secondary.opacity(0.3))
                }
                ChartTimeAxisLabels.reservedRow(
                    format: axis.plan.format,
                    fontSize: axis.pointSize
                )
            }
        }
        .onPreferenceChange(PlotWidthPreferenceKey.self) { width in
            plotWidth = width
        }
        .chartLegend(.hidden)

        return VStack(alignment: .leading, spacing: 0) {
            if isFirstScreenInline192A {
                lineNames14887(entries: entries)
            }

            Group {
                if isFirstScreenInline192A {
                    plotChart.chartYScale(domain: 0...ceiling192A)
                } else {
                    plotChart
                }
            }
            .frame(height: height)
            .padding(.horizontal, isFirstScreenInline192A ? 8 : 16)
            .padding(.vertical, 6)
            // How a finger-driven test finds the region that used to swallow the
            // scroll. `.contain` is load-bearing for the same reason it is on
            // `DiscoverEventCard`: an identifier alone inherits down to every leaf
            // in the subtree, and a drag test that resolves to an axis label drags
            // the wrong 30pt frame. `.contain` lands it once, on an element with
            // the chart's own 280pt frame, without merging or hiding any child.
            .accessibilityElement(children: .contain)
            .accessibilityIdentifier(Self.scrubSurfaceIdentifier)
        }
    }

    /// #14887 — each drawn line's name and its chance now, in words above the plot. The column they
    /// replace stood beside it and took 104 points of a phone's width from the line.
    private func lineNames14887(entries: [EvolutionPoint]) -> some View {
        let places = displayedNames
        let outcomes = servedOutcomes
        let drawn = Set(entries.map(\.name))
        let names = orderedHeadlineNames192A.filter { drawn.contains($0) }
        return FlowLayout(spacing: 10) {
            ForEach(Array(names.enumerated()), id: \.element) { position, name in
                let index = places.firstIndex(of: name) ?? position
                let color = colorForOutcome(name: name, index: index)
                HStack(alignment: .firstTextBaseline, spacing: 6) {
                    if differentiateWithoutColor {
                        DifferentiateWithoutColorSupport.SeriesShapeMark(index: index, color: color, size: 9)
                    } else {
                        Circle()
                            .fill(color)
                            .frame(width: 9, height: 9)
                    }
                    Text(Self.currentEndLabel192A(name: name, outcome: outcomes.first { $0.name == name }))
                        .font(.subheadline.weight(.semibold).monospacedDigit())
                        .foregroundStyle(.primary)
                        .fixedSize(horizontal: false, vertical: true)
                }
            }
        }
        .padding(.horizontal, 14)
        .padding(.top, 2)
        .frame(maxWidth: .infinity, alignment: .leading)
    }

    /// How a tap-driven test finds the chart's touch surface.
    static let scrubSurfaceIdentifier = "evolution-chart-surface"

    /// #10955 — the result marks for the points this render draws.
    static func resultMarks(
        _ results: [SettlementResult], entries: [EvolutionPoint], names: [String]
    ) -> [EvolutionResultMarks.Placement] {
        EvolutionResultMarks.place(
            results,
            drawn: entries.filter { !$0.isCombined }.map { ($0.name, $0.date, $0.probability) },
            names: names)
    }

    /// #10955 — a no-price line's result: the same glyph, its name and the word,
    /// in the line's colour. Visible text, so the result is read, not only spoken.
    /// Never dimmed by the curve selection: it is that outcome's only mark, so a
    /// winner outside the default first three would otherwise read at 10%.
    private func unpricedResultLabel(_ mark: EvolutionResultMarks.Placement) -> some View {
        let idx = displayedNames.firstIndex(of: mark.name) ?? 0
        return HStack(spacing: 3) {
            Image(systemName: mark.outcome.symbolName)
            Text(mark.name).lineLimit(1)
            Text(mark.outcome.spoken).layoutPriority(1)
        }
        .font(noteFont14887.weight(.semibold))
        .foregroundStyle(colorForOutcome(name: mark.name, index: idx))
        .padding(.horizontal, 4)
        .padding(.vertical, 2)
        .background(.ultraThinMaterial)
        .clipShape(RoundedRectangle(cornerRadius: 4))
        .accessibilityElement(children: .ignore)
        .accessibilityLabel(mark.name)
        .accessibilityValue(mark.outcome.spoken)
    }

    /// Won / Lost, tinted by the series scale like the line, on the card so the
    /// line under it does not show through — unlike any observation dot.
    private static func resultSymbol(_ outcome: EvolutionResultMarks.Outcome) -> some View {
        Image(systemName: outcome.symbolName)
            .font(.system(size: 13, weight: .semibold))
            .background(Circle().fill(Color.cardBackground))
    }

    // MARK: - Crosshair Update

    private func updateCrosshair(at location: CGPoint, proxy: ChartProxy, geometry: GeometryProxy) {
        guard let date: Date = proxy.value(atX: location.x) else { return }

        // ONE population for both the snap and the readout (#7547). Choosing the
        // instant over every displayed line and then reporting only the selected
        // ones left the crosshair with nothing to say at 47.8% of the instants a
        // reader could reach on production 56775596's `24h` — and its response to
        // nothing-to-say was to stop following the finger. See
        // `ChartCrosshairPolicy` for the measurement.
        let plotted = chartEntries
            .filter { !$0.isCombined && effectiveSelected.contains($0.name) }
        let candidates = plotted
            .map { ScrubCandidate(date: $0.date, name: $0.name, probability: $0.probability) }

        guard let resolved = ChartCrosshairPolicy.resolve(at: date, among: candidates) else { return }

        let coloredEntries: [(name: String, probability: Double, color: Color)] = resolved.entries.map { point in
            let idx = displayedNames.firstIndex(of: point.name) ?? 0
            let color = colorForOutcome(name: point.name, index: idx)
            return (name: point.name, probability: point.probability, color: color)
        }

        let readNames = Set(resolved.entries.map(\.name))
        let archiveMarks = plotted.compactMap { point in
            point.date == resolved.date && readNames.contains(point.name) ? point.archive : nil
        }
        crosshair = CrosshairData(date: resolved.date, entries: coloredEntries,
                                  archiveMarks: archiveMarks)
    }

    // MARK: - Crosshair Tooltip

    private var crosshairTooltip: some View {
        guard let crosshair else { return AnyView(EmptyView()) }
        let dateStr: String
        let style: Date.FormatStyle = (selectedRange == .day || selectedRange == .today)
            ? .dateTime.hour().minute()
            : .dateTime.month(.abbreviated).day().hour().minute()
        // #683: an archived value stands for an interval, so its readout names the
        // interval (start – close), never the close alone as if it were an instant.
        if let interval = EvolutionArchiveProvenance.interval(
            closingAt: crosshair.date, marks: crosshair.archiveMarks) {
            dateStr = "\(interval.lowerBound.formatted(style)) – "
                + "\(interval.upperBound.formatted(.dateTime.hour().minute())) \(clockZoneLabel(for: interval.upperBound))"
        } else {
            dateStr = "\(crosshair.date.formatted(style)) \(clockZoneLabel(for: crosshair.date))"
        }
        let archiveLine = EvolutionArchiveProvenance.readoutLine(marks: crosshair.archiveMarks)

        return AnyView(
            VStack(alignment: .leading, spacing: 4) {
                Text(dateStr)
                    .font(noteFont14887)
                    .foregroundStyle(.secondary)
                if let archiveLine {
                    Text(archiveLine)
                        .font(noteFont14887)
                        .foregroundStyle(.secondary)
                }

                ForEach(Array(crosshair.entries.prefix(8).enumerated()), id: \.offset) { _, entry in
                    HStack(spacing: 6) {
                        Circle()
                            .fill(entry.color)
                            .frame(width: 6, height: 6)
                        Text(entry.name)
                            .font(noteFont14887)
                            .fontWeight(.medium)
                            .foregroundStyle(.secondary)
                            .lineLimit(1)
                        Spacer()
                        Text(String(format: "%.1f%%", entry.probability))
                            .font(noteFont14887)
                            .fontWeight(.semibold)
                            .monospacedDigit()
                    }
                }
            }
            .padding(.horizontal)
            .padding(.vertical, 6)
            .background(Color.cardBackground.opacity(0.95))
        )
    }

    // MARK: - Leaderboard Grid

    private var leaderboardGrid: some View {
        // #4373 — sized ONCE, here, off the outcomes this render is about to draw,
        // and handed to the header and every row. Two callers measuring separately
        // is how a header stops sitting over its own column.
        // #8109 — the strings the rows will draw, resolved BEFORE the measurement,
        // because the measured string and the drawn string have to be one call
        // (#4373). A column sized on `99%` under a row drawing a decided `100%`
        // clips a digit, which is this file's original defect wearing the new fix.
        let rows = displayedRows
        let percents = rows.map { row -> Int? in
            servedRenderedPercents.indices.contains(row.servedIndex)
                ? servedRenderedPercents[row.servedIndex] : nil
        }
        let columns = EvolutionLeaderboardGeometry.columns(
            for: rows.map(\.outcome), at: dynamicTypeSize, renderedPercents: percents)

        return VStack(spacing: 0) {
            EvolutionLeaderboardHeader(columns: columns)

            Divider()

            ForEach(Array(rows.enumerated()), id: \.element.outcome.name) { index, row in
                let outcome = row.outcome
                let isSelected = effectiveSelected.contains(outcome.name)
                let isHighlighted = highlightedName == nil || highlightedName == outcome.name
                let color = colorForOutcome(name: outcome.name, index: index)

                Button {
                    toggleSelection(outcome.name)
                } label: {
                    EvolutionLeaderboardRow(
                        position: index + 1,
                        outcome: outcome,
                        color: color,
                        isSelected: isSelected,
                        isHighlighted: isHighlighted,
                        columns: columns,
                        renderedPercent: percents[index])
                }
                .buttonStyle(.plain)
                .simultaneousGesture(
                    LongPressGesture(minimumDuration: 0.3)
                        .onEnded { _ in
                            ReduceMotionSupport.withMotion(.easeInOut(duration: 0.15), reduceMotion: accessibilityReduceMotion) {
                                highlightedName = highlightedName == outcome.name ? nil : outcome.name
                            }
                        }
                )

                if index < rows.count - 1 {
                    Divider().padding(.leading, 40)
                }
            }

            // Footer: selected count + reset
            HStack {
                Text("\(effectiveSelected.count) of \(displayedOutcomes.count) selected")
                    .font(.caption2)
                    .foregroundStyle(.tertiary)
                Spacer()
                if !selectedNames.isEmpty {
                    Button("Reset") {
                        selectedNames = []
                        highlightedName = nil
                    }
                    .font(.caption2)
                    .foregroundStyle(.blue)
                }
            }
            .padding(.horizontal)
            .padding(.vertical, 6)
        }
    }

    // MARK: - Actions

    private func toggleSelection(_ name: String) {
        if selectedNames.contains(name) {
            selectedNames.remove(name)
        } else {
            selectedNames.insert(name)
        }
    }
}

// MARK: - Control Bar

/// The Evolution chart's control bar, as its own view so the suite can host and
/// measure the real thing rather than a model of it (#4199).
/// The leaderboard's column headings.
///
/// Extracted with `EvolutionLeaderboardRow` (#4373) so the header and the rows are
/// the same two widths by construction rather than by two people remembering to
/// change both — the previous pair of `50`s had already stopped matching what was
/// under them.
struct EvolutionLeaderboardHeader: View {
    let columns: EvolutionLeaderboardGeometry.Columns

    /// #8429 / #14194 — at accessibility sizes the rows are two lines (name, then numbers),
    /// so the header no longer has columns to sit over; what it must not do is split
    /// its own word (`Partici- / pant` earlier; now `"Outcome"`, #14194).
    @Environment(\.dynamicTypeSize) private var dynamicTypeSize

    var body: some View {
        Group {
            if EvolutionLeaderboardRow.stacksParticipant(at: dynamicTypeSize) {
                ViewThatFits(in: .horizontal) {
                    HStack(spacing: 6) {
                        Text("#").fixedSize()
                        Text("Outcome").fixedSize()
                        Spacer(minLength: 6)
                        Text("Prob").fixedSize()
                    }
                    VStack(alignment: .leading, spacing: 2) {
                        HStack(spacing: 6) {
                            Text("#").fixedSize()
                            Text("Outcome").fixedSize()
                        }
                        Text("Prob")
                            .fixedSize()
                            .frame(maxWidth: .infinity, alignment: .trailing)
                    }
                }
            } else {
                HStack {
                    Text("#")
                        .frame(width: 24, alignment: .leading)
                    Text("Outcome")
                    Spacer()
                    Text("Prob")
                        .frame(width: columns.prob, alignment: .trailing)
                    if let change = columns.change {
                        Text("24h")
                            .frame(width: change, alignment: .trailing)
                    }
                }
            }
        }
        .font(.caption2)
        .foregroundStyle(.secondary)
        .padding(.horizontal)
        .padding(.vertical, 6)
        .background(Color.cardBackground.opacity(0.5))
    }
}

/// One leaderboard row: position, participant, probability, 24-hour change.
///
/// 🔴 #4373 — THE MINI BAR IS GONE FROM THE `Prob` CELL, and that is the fix.
/// `EvolutionLeaderboardGeometry` carries the measurements; the short version is
/// that a 50pt cell spent 28 of its points on a 24pt bar and left 22 for a number
/// that needs 43.5, so the number wrapped its percent sign onto a second line on
/// every row of every leaderboard at every width.
///
/// The number is `lineLimit(1)` as well as measured. The measurement is what makes
/// it fit; the line limit is what makes a future miss show up as a clipped digit
/// rather than as this defect coming quietly back.
struct EvolutionLeaderboardRow: View {
    let position: Int
    let outcome: TimelineOutcomeMeta
    let color: Color
    let isSelected: Bool
    let isHighlighted: Bool
    let columns: EvolutionLeaderboardGeometry.Columns

    /// The whole percent this row's card decided for this outcome (#8109), or
    /// `nil` where there is no card-level decision to make. No default: a row that
    /// forgets to ask for the decision is the defect, and a defaulted `nil` is how
    /// that comes back silently — #8097's battery caught exactly that survivor,
    /// every renderer correctly wired while the thing feeding them handed out
    /// nothing.
    let renderedPercent: Int?

    /// 🔴 #7285 — BOTH OF THESE COALESCED TO ZERO, and the row then had no way to
    /// tell "we have no number" from "the number is zero". The dash it drew was
    /// right by luck; the sentence it SPOKE — "unchanged over 24 hours" — was a
    /// claim about a market we had no 24-hour reading for. The optional is kept
    /// alive as far as the labels, so each of the three readers below decides for
    /// itself: the drawn delta treats them alike, the drawn price and the spoken
    /// row do not.
    private var probPct: Double? { outcome.currentProbability.map { $0 * 100 } }
    private var changePct: Double? { outcome.probabilityChange24h.map { $0 * 100 } }

    /// Absence is not a direction, so it takes the same neutral tint a zero does.
    private var changeTint: Color {
        guard let changePct, changePct != 0 else { return .secondary }
        return changePct > 0 ? .green : .red
    }

    /// 🔴 #8429 — AT THE LARGEST TEXT THE BOARD NAMED NOBODY. Alex's TestFlight
    /// 1.0.1 (20), iPhone 18 Pro Max, NFL Super Bowl Winner (86832): **Los… 11% ·
    /// Buf… 10% · Sea… 7% · Balti… 7% · San… 7%**. The name was `lineLimit(1)` in
    /// one row beside its record AND the probability column, which took their widths
    /// first; the name got what was left — a city fragment, which for two Los Angeles
    /// clubs is not even a city's worth of identity.
    ///
    /// ✅ At accessibility sizes the row becomes two lines: the name, wrapping by
    /// word, beside only the rank and logo; then the record and the probability
    /// beneath it. Letting the name wrap IN PLACE was not enough — measured at
    /// `.accessibility5` on a 375pt phone, the column left beside the probability is
    /// 165pt and "Philadelphia" alone is 269pt, so it would have split mid-word.
    /// Beside only the rank and logo it has 289pt. Nothing is shrunk: the text is the
    /// size the reader chose, the row is taller. Below accessibility sizes the row
    /// is exactly what it was — one line, where #4373's measured fit lives.
    static func stacksParticipant(at size: DynamicTypeSize) -> Bool {
        size.isAccessibilitySize
    }

    static let stackedParticipantIdentifier = "evolution.leaderboard.participant.stacked"

    /// #8429 — which arrangement the participant gets; see `stacksParticipant`.
    @Environment(\.dynamicTypeSize) private var dynamicTypeSize
    @Environment(\.accessibilityDifferentiateWithoutColor) private var accessibilityDifferentiateWithoutColor

    private var differentiateWithoutColor: Bool {
        DifferentiateWithoutColorSupport.isEnabled(accessibilityDifferentiateWithoutColor)
    }

    /// `grows`: the 24pt cell is sized for `caption2` at default size; at
    /// accessibility sizes "•2" overran it into the logo, so there it is a minimum.
    @ViewBuilder
    private func positionCell(grows: Bool) -> some View {
        let cell = HStack(spacing: 4) {
            if differentiateWithoutColor {
                DifferentiateWithoutColorSupport.SeriesShapeMark(
                    index: max(0, position - 1),
                    color: color,
                    size: 7
                )
                .opacity(isSelected ? 1 : 0.35)
            } else {
                Circle()
                    .fill(color)
                    .frame(width: 6, height: 6)
                    .opacity(isSelected ? 1 : 0.3)
            }
            Text("\(position)")
                .font(.caption2)
                .foregroundStyle(.secondary)
        }
        if grows {
            cell.fixedSize().frame(minWidth: 24, alignment: .leading)
        } else {
            cell.frame(width: 24, alignment: .leading)
        }
    }

    @ViewBuilder
    private var logo: some View {
        if let logo = outcome.logoSmall {
            TeamLogoView(
                url: logo,
                teamName: outcome.name,
                color: color,
                size: 18
            )
        }
    }

    private var nameText: some View {
        Text(outcome.name)
            .font(.subheadline)
            .fontWeight(isSelected ? .semibold : .regular)
            .foregroundStyle(isSelected ? .primary : .secondary)
    }

    @ViewBuilder
    private var recordText: some View {
        if let record = outcome.record {
            Text(record)
                .font(.caption2)
                .foregroundStyle(.tertiary)
        }
    }

    @ViewBuilder
    private var numbers: some View {
        Text(EvolutionLeaderboardGeometry.probLabel(
            probPct, renderedPercent: renderedPercent))
            .font(.subheadline)
            .fontWeight(.semibold)
            .monospacedDigit()
            .lineLimit(1)
            .foregroundStyle(.primary)
            .frame(width: columns.prob, alignment: .trailing)

        if let change = columns.change {
            Text(EvolutionLeaderboardGeometry.changeLabel(changePct))
                .font(.caption)
                .fontWeight(.medium)
                .monospacedDigit()
                .lineLimit(1)
                .foregroundStyle(changeTint)
                .frame(width: change, alignment: .trailing)
        }
    }

    var body: some View {
        rowContent
        .padding(.horizontal)
        .padding(.vertical, 8)
        .background(isSelected ? Color.accentColor.opacity(0.05) : Color.clear)
        // The delta leaves the SCREEN at accessibility sizes, never the row. Said
        // as one sentence because four separate elements is four swipes to learn
        // one line of a table.
        .accessibilityElement(children: .ignore)
        .accessibilityLabel(
            "\(position). \(outcome.name), "
            + "\(EvolutionLeaderboardGeometry.spokenProb(probPct, renderedPercent: renderedPercent)), "
            + EvolutionLeaderboardGeometry.spokenChange(changePct))
    }

    @ViewBuilder
    private var rowContent: some View {
        if Self.stacksParticipant(at: dynamicTypeSize) {
            VStack(alignment: .leading, spacing: 2) {
                HStack(alignment: .firstTextBaseline, spacing: 6) {
                    positionCell(grows: true)
                    logo
                    nameText
                        .lineLimit(nil)
                        .fixedSize(horizontal: false, vertical: true)
                        .frame(maxWidth: .infinity, alignment: .leading)
                        .opacity(isHighlighted ? 1 : 0.4)
                }
                HStack(alignment: .firstTextBaseline, spacing: 6) {
                    recordText
                    Spacer(minLength: 0)
                    numbers
                }
            }
            .accessibilityIdentifier(Self.stackedParticipantIdentifier)
        } else {
            HStack(spacing: 6) {
                positionCell(grows: false)
                logo
                nameText
                    .lineLimit(1)
                    .opacity(isHighlighted ? 1 : 0.4)
                recordText
                Spacer()
                numbers
            }
        }
    }
}

/// One group of chips, abutting like a segmented control — on one line, or wrapped
/// onto as many lines as the width needs.
///
/// 🔴 #4445 — A GROUP THAT CANNOT WRAP IS A GROUP THAT CANNOT FIT. At
/// `.accessibility5` on a 375pt phone the four range chips want 414.5pt against the
/// bar's 343, and the three `Top N` chips want 383.5 — so no arrangement of WHOLE
/// groups fits, however they are stacked. `spacing: 0` in both arms is what keeps
/// the wrapped form reading as the same control rather than as loose buttons.
private struct ChipStrip<Content: View>: View {
    let wraps: Bool
    @ViewBuilder let content: Content

    var body: some View {
        if wraps {
            FlowLayout(spacing: 0) { content }
        } else {
            HStack(spacing: 0) { content }
        }
    }
}

struct EvolutionControlBar: View {
    /// Chip padding for the two single-row arms, roomiest first.
    ///
    /// 🔴 THERE IS NO PADDING THAT FITS EIGHT CHIPS ON ONE ROW AT 375pt, and finding
    /// that out is what the third arm below exists for. Measured by
    /// `EvolutionControlBarLayoutTests`: the four-range bar wants ~399pt at 8pt
    /// padding and ~351pt at 5pt, while the card on an iPhone SE gives the bar about
    /// **310pt**. Even zero padding leaves ~271pt of pure ink plus the checkbox and
    /// the group gaps. A third rung at 4pt was tried and photographed: it still
    /// overflowed, and `ViewThatFits` fell through to a horizontal scroller that put
    /// `Top 20` off the right edge — the same defect, quieter.
    static let chipPaddings: [CGFloat] = [8, 5]

    let availableRanges: [EvolutionTimeRange]
    @Binding var selectedRange: EvolutionTimeRange
    @Binding var showCombinedProbability: Bool
    /// Whether this market's outcomes can be added up at all
    /// (`EvolutionCombinedLinePolicy`). Defaulted `true` so the bar still composes
    /// on its own and so every existing caller — including the layout tests that
    /// measure the widest vocabulary — keeps measuring the bar WITH the `Sum` chip,
    /// which is the wide case and therefore the one worth pinning.
    var sumAvailable: Bool = true
    /// Whether the `Top N` group can change anything on this market (#9140).
    /// Defaulted `true` for the same reason as `sumAvailable`: the layout tests
    /// measure the widest bar, and that is the bar with every group in it.
    var topAvailable: Bool = true
    @Binding var topFilter: Int
    /// What the widest chip is called for THIS market (#7077). Defaulted so the
    /// bar still composes on its own — every caller that shows a real market
    /// passes `EvolutionRangeVocabulary.seasonWord`.
    var seasonWord: String = EvolutionTimeRange.season.rawValue
    var onRangeChange: () -> Void = {}

    var body: some View {
        VStack(spacing: 8) {
            ViewThatFits(in: .horizontal) {
                row(chipPadding: Self.chipPaddings[0])
                row(chipPadding: Self.chipPaddings[1])
                stackedRows(chipPadding: Self.chipPaddings[0])
                wrappedRows(chipPadding: Self.chipPaddings[0])
            }
        }
        .padding(.horizontal)
        .padding(.vertical, 8)
        .background(Color.cardBackground.opacity(0.5))
    }

    /// The three groups, defined once. Every arm composes THESE, so no arm can
    /// disagree with another about what the bar contains or how a chip is drawn —
    /// the one-row and two-row layouts differ only in where the groups are put.
    ///
    /// Each chip carries `lineLimit(1)` AND `fixedSize`. The pair is the whole fix:
    /// `lineLimit` alone turns wrapping into truncation, which loses the same
    /// information (#3966), and `fixedSize` alone would still let a chip wrap.
    ///
    /// Exposed to the suite so a test can measure a chosen arm directly — asking
    /// `ViewThatFits` which one it picked is not something a test can do.
    @ViewBuilder
    func rangeGroup(chipPadding: CGFloat, wraps: Bool = false) -> some View {
        ChipStrip(wraps: wraps) {
            ForEach(availableRanges) { range in
                Button {
                    selectedRange = range
                    onRangeChange()
                } label: {
                    Text(range.label(seasonWord: seasonWord))
                        .font(.caption2)
                        .fontWeight(selectedRange == range ? .semibold : .regular)
                        .lineLimit(1)
                        .fixedSize(horizontal: true, vertical: false)
                        .padding(.horizontal, chipPadding)
                        .padding(.vertical, 5)
                        .background(selectedRange == range ? Color.blue.opacity(0.15) : Color.clear)
                        .foregroundStyle(selectedRange == range ? .blue : .secondary)
                }
            }
        }
        .clipShape(RoundedRectangle(cornerRadius: 6))
        .overlay(
            RoundedRectangle(cornerRadius: 6)
                .stroke(Color.secondary.opacity(0.2), lineWidth: 0.5)
        )
    }

    /// The `Sum` checkbox, drawn only where a sum is a probability.
    ///
    /// Absent rather than disabled, and with nothing put in its place. A greyed
    /// checkbox invites the question "why can't I?", and answering it on the page
    /// would be exactly the diagnostic prose notice 34 forbids — the reader gets the
    /// controls that mean something, and no paragraph about the one that doesn't.
    @ViewBuilder
    func sumToggle(chipPadding: CGFloat) -> some View {
        if sumAvailable {
            sumToggleButton(chipPadding: chipPadding)
        }
    }

    @ViewBuilder
    private func sumToggleButton(chipPadding: CGFloat) -> some View {
        Button {
            showCombinedProbability.toggle()
        } label: {
            HStack(spacing: 4) {
                Image(systemName: showCombinedProbability ? "checkmark.square.fill" : "square")
                    .font(.system(size: 11))
                Text("Sum")
                    .font(.caption2)
                    .fontWeight(.medium)
                    .lineLimit(1)
                    .fixedSize(horizontal: true, vertical: false)
            }
            .padding(.horizontal, chipPadding)
            .padding(.vertical, 5)
            .foregroundStyle(showCombinedProbability ? .blue : .secondary)
        }
    }

    /// The `Top N` choices, smallest first.
    static let topChoices = [5, 10, 20]

    /// #9140 — a control that changes nothing is absent, like `sumToggle`.
    ///
    /// On a one-outcome Yes/No market (Discover's most common futures shape,
    /// /futures/112894) the bar offered `Sum` and `Top 5/10/20` and all four did
    /// nothing: `EvolutionCombinedLinePolicy.combinedProbability` refuses a
    /// selection of one, and no chip can cut a board already smaller than it.
    /// Both are counts of DRAWABLE rows (served, minus `Field`), never of the rows
    /// the current chip left on screen.
    static func sumHasSomethingToAdd(drawableOutcomes: Int) -> Bool {
        drawableOutcomes >= 2
    }

    static func topHasSomethingToCut(drawableOutcomes: Int) -> Bool {
        drawableOutcomes > topChoices[0]
    }

    @ViewBuilder
    func topGroup(chipPadding: CGFloat, wraps: Bool = false) -> some View {
        if topAvailable {
            topChips(chipPadding: chipPadding, wraps: wraps)
        }
    }

    @ViewBuilder
    private func topChips(chipPadding: CGFloat, wraps: Bool) -> some View {
        ChipStrip(wraps: wraps) {
            ForEach(Self.topChoices, id: \.self) { n in
                Button {
                    topFilter = n
                } label: {
                    Text("Top \(n)")
                        .font(.caption2)
                        .fontWeight(.medium)
                        .lineLimit(1)
                        .fixedSize(horizontal: true, vertical: false)
                        .padding(.horizontal, chipPadding)
                        .padding(.vertical, 5)
                        .background(topFilter == n ? Color.primary : Color.clear)
                        .foregroundStyle(topFilter == n ? Color.systemBackground : .secondary)
                }
            }
        }
        .clipShape(RoundedRectangle(cornerRadius: 6))
        .overlay(
            RoundedRectangle(cornerRadius: 6)
                .stroke(Color.barTrack, lineWidth: 0.5)
        )
    }

    /// All three groups on one row — the layout the bar has always had, now with
    /// chips that keep their words.
    @ViewBuilder
    func row(chipPadding: CGFloat) -> some View {
        HStack(spacing: 8) {
            rangeGroup(chipPadding: chipPadding)
            Spacer(minLength: 0)
            sumToggle(chipPadding: chipPadding)
            topGroup(chipPadding: chipPadding)
        }
    }

    /// 🔴 THE ARM THAT MAKES THE NARROW PHONE HONEST. Ranges above, `Sum` and the
    /// `Top N` group below. Its width is the wider of the two rows rather than the
    /// sum of all three groups, so it fits any phone **at the type sizes it was
    /// measured at**.
    ///
    /// ⚠️ IT IS NO LONGER THE TERMINAL ARM, and #4445 is why. "Fits any phone" was
    /// measured at `.large`, where it is true; the sentence did not carry its own
    /// scope, so nobody re-read it when Dynamic Type grew. At `.accessibility3` this
    /// arm's second row (`Sum` + `Top N`) wants 393pt against 343, and at
    /// `.accessibility5` 505 — so `ViewThatFits` fell through to it as a LAST resort
    /// and drew it overflowing. See `wrappedRows`.
    ///
    /// A second ROW is not the defect this ship fixes. #4199 is about words broken
    /// mid-syllable — `Se/aso/n` — not about a control that takes two lines. Every
    /// chip here is whole, on one line, and on screen; nothing is truncated and
    /// nothing has to be scrolled to.
    @ViewBuilder
    func stackedRows(chipPadding: CGFloat) -> some View {
        VStack(alignment: .leading, spacing: 6) {
            HStack(spacing: 8) {
                rangeGroup(chipPadding: chipPadding)
                Spacer(minLength: 0)
            }
            HStack(spacing: 8) {
                sumToggle(chipPadding: chipPadding)
                topGroup(chipPadding: chipPadding)
                Spacer(minLength: 0)
            }
        }
    }

    /// 🔴 THE ARM THAT CANNOT OVERFLOW, AND #4445 IS THE FRAME THAT NEEDED IT.
    ///
    /// Photographed on master at `.accessibility5`, 375pt: the control bar demanded
    /// **545pt**, and because a card is as wide as its widest child, the bar dragged
    /// the WHOLE Evolution card to 545 and SwiftUI centred it. Everything else in
    /// the card fit 375 on its own and was clipped anyway — the leaderboard lost its
    /// rank, its colour dot and its logo off the left edge and its probability off
    /// the right, the header read `articipant … P`, and the y-axis read `0` where it
    /// meant `0%`. **One over-wide control cost the reader every number on the
    /// board.**
    ///
    /// So the last arm gives each group its own row AND lets the chips inside a
    /// group wrap. That makes fitting depend on the widest single CHIP rather than
    /// on the widest group, and the chip vocabulary is closed and short —
    /// `Season`/`Max`, `7d`, `Event`, `24h`, `Today`, `Sum`, `Top 5/10/20` — so there
    /// is no market and no type size at which this arm can overflow. That is what
    /// makes it a terminal arm; `stackedRows` was called one without the property.
    ///
    /// It is deliberately NOT a horizontal scroller. #4199 measured that one and
    /// photographed `Top 20` sitting off the right edge: a control you cannot see is
    /// not improved by being reachable.
    @ViewBuilder
    func wrappedRows(chipPadding: CGFloat) -> some View {
        VStack(alignment: .leading, spacing: 6) {
            rangeGroup(chipPadding: chipPadding, wraps: true)
            sumToggle(chipPadding: chipPadding)
            topGroup(chipPadding: chipPadding, wraps: true)
        }
        .frame(maxWidth: .infinity, alignment: .leading)
    }
}
