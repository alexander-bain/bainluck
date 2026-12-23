import SwiftUI
import Charts
import Combine
import os
#if canImport(UIKit)
import UIKit
#endif

private let logger = Logger(subsystem: "com.bainluck", category: "oddsChart")

// MARK: - Chart Data Point

/// One observed probability point for the win-probability chart.
/// Internal (not private) so the pure `OddsChartView.chartPoints(from:)` transform
/// can be unit-tested — SwiftUI bodies aren't rendered in tests (see BainLuckTests).
struct ChartDataPoint: Identifiable {
    let id = UUID()
    let date: Date
    /// The plotted value IS the home win probability (0.0–1.0), read straight up a
    /// single 0–100 axis (L2-216). This replaced the old mirrored ±50 delta, where the
    /// same "80%" appeared both above and below center; native now matches the web's
    /// single 0–100 blended axis (L2-131).
    let probability: Double
    let source: String
    // Game state carried through for play-by-play card
    var homeScore: Int?
    var awayScore: Int?
    var period: String?
    var clock: String?
    var scoringPlay: ScoringPlay?
    /// #925 — WHEN each of period / clock / score on this point was observed:
    /// the game-state row that supplied THAT field, carried forward with it, so
    /// the readout can date what it shows ("as of 7:41 PM") instead of
    /// presenting an old game clock as something seen at this point's own time.
    ///
    /// Three dates and not one, because the three are observed by different
    /// rows — MLB serves a period with no clock, ESPN emits score-only rows, a
    /// clock-only row is the normal mid-period shape — and a row that observed
    /// one of them says nothing about the age of the other two (codex
    /// 2026-09-23: the reviewed candidate's shared date let a period-only row
    /// refresh a carried clock's age, and a clock-only row refresh a carried
    /// period's). Mirrors the web's `lib/chartGameState.ts`.
    var periodObservedAt: Date?
    var clockObservedAt: Date?
    var scoreObservedAt: Date?
    /// True when that field was carried from a row a minute or more older than
    /// this point (`OddsChartView.carriedStateIsApproximate`).
    var periodApprox: Bool = false
    var clockApprox: Bool = false
    var scoreApprox: Bool = false
    /// The backend's synthetic right-edge point (`WinProbHistoryPoint.liveEdge`):
    /// the last real value re-served at the request's own "now". It may end a
    /// line whose trailing interval is supported (`observationSegments`) and is
    /// otherwise not a reading — never a lone mark, never cadence.
    var isLiveEdge: Bool = false
    /// #7878 — what the served evidence contract says this point proves, or nil
    /// when the response carried no contract this client reads (then the gap
    /// rule is the pre-contract cadence heuristic). Set only on
    /// `win_prob_history` points: the sportsbook consensus and the blend are not
    /// classified by the producer.
    var servedEvidence: ServedEvidence?
    /// #10090 — the index, in the `liveFrames` handed to
    /// `extendingBlendToLiveEdge`, of the frame this blend point was drawn
    /// from: an appended frame, or the headline marker that re-valued a pin.
    /// Nil on every served point. Diagnostic only (the timing seam names the
    /// drawn end by it, `LiveTimingSeam.drawnChartEnd`); nothing draws from it.
    var liveFrameIndex: Int?
}

/// One point as the served evidence contract classifies it (#7878). Mirrors the
/// web's `contractObservation` (`frontend/lib/chartObservationSupport.ts`).
///
/// Every drawn point — a plain reading, a venue candle, a terminal row, the
/// result — is an endpoint of the intervals either side of it, and covers its
/// own instant and nothing more. The one thing that can say more is an
/// `observed` reading's `covered_through`, so that is all this carries.
struct ServedEvidence: Equatable {
    /// G, the contract's `resolution_s`: an interval wider than this that no
    /// reading covers is UNKNOWN and the line breaks there.
    let resolution: TimeInterval
    /// `observed.covered_through`, and only ever that: never set on a candle,
    /// backfill, terminal row, result or unknown kind, never from `valid_until`,
    /// and always later than the point's own time (`servedEvidence(for:resolution:)`
    /// refuses anything else).
    var coveredThrough: Date?
}

// MARK: - Period Marker

private struct PeriodMarker: Identifiable {
    let id = UUID()
    let date: Date
    let label: String
    let isGameStart: Bool
    /// #3348 — who saw this boundary. Carried, not yet drawn: the chip strip
    /// prints observed markers exactly as before; estimated markers are never
    /// admitted to this type (see `extractPeriodMarkers`).
    var provenance: PeriodProvenance? = nil
}

/// #3348 — the provenance of one period boundary, whichever side of the wire
/// built it. `source` is an instrument name (the server's `statpal` /
/// `espn_box` / `win_prob` / `espn_state`, or this client's `espn_history` /
/// `win_prob_history`); `precision` is `boundary_observed`, `first_seen` or
/// `first_score`; `notBefore` is the last observation that showed an EARLIER
/// state, or nil when nothing bounds the start from below. A first observed
/// state is not an exact period start, and this is where that is written down.
struct PeriodProvenance: Equatable {
    /// Nil when the server sent a marker with no `source` at all — carried as
    /// unknown, never invented (#4135: a view names a source or draws none).
    let source: String?
    let precision: String?
    let notBefore: Date?

    static let clientPrecisionFirstSeen = "first_seen"
    static let clientSourceEspnHistory = "espn_history"
    static let clientSourceWinProbHistory = "win_prob_history"
}

/// #3348 — a served `period_markers` entry the client could read, normalised to
/// this chart's label vocabulary. Internal so the decode path is unit-testable.
struct ServedPeriodBoundary: Equatable {
    let label: String
    let date: Date
    /// The server said `estimated`: arithmetic, seen by nobody.
    let isEstimated: Bool
    /// A NAMED instrument saw it. Neither flag set = source missing = unknown,
    /// and unknown is drawn by nobody (`PeriodMarkerPayload.isObserved`).
    let isObserved: Bool
    let provenance: PeriodProvenance
}

// MARK: - Plot Width

/// The drawn plot area's width, carried from a chart's overlay (which is the
/// only place the plot frame is knowable) up to the chart itself.
///
/// Both charts on the event page need it: the MATCH chart to size its time axis
/// (#3269) and the score chart to place its period chips. The default of 0 means
/// "not measured yet" and every reader falls back rather than dividing by it.
struct PlotWidthPreferenceKey: PreferenceKey {
    static let defaultValue: CGFloat = 0
    static func reduce(value: inout CGFloat, nextValue: () -> CGFloat) {
        value = max(value, nextValue())
    }
}

/// #1833 — the NARROWEST inline plot on the event page, carried up to the page
/// so both stacked charts plan their time axis from one width.
///
/// `ScoreDifferentialChartView.swift`'s "two clocks, one page" note records the
/// planner being unified; the INPUT was not. Each chart still planned from its
/// own plot, and Score Differential's `+6…-6` y-gutter is narrower than Win
/// Probability's `75%…0%`, so its plot is ~14pt wider. Measured on Nationals @
/// Tigers (15317535) at 440pt: 323pt vs 337pt, and on a 50-minute domain that
/// straddles a rung of the stride ladder — 15-minute ticks above, 10-minute
/// below, the lower axis run down to the 6pt label floor at both ends
/// (`n308-w440-s350.png`). Planning both on the narrower width gives the lower
/// chart the upper chart's stride, which is the one with slack.
///
/// Only the INLINE plots publish (see `OddsChartView.chartView`); the
/// fullscreen sheet keeps planning from its own width. `0` is "not measured"
/// and never wins the minimum, so a page with one chart plans exactly as before.
struct PageAxisPlotWidthPreferenceKey: PreferenceKey {
    static let defaultValue: CGFloat = 0
    static func reduce(value: inout CGFloat, nextValue: () -> CGFloat) {
        let next = nextValue()
        guard next > 0 else { return }
        value = value > 0 ? min(value, next) : next
    }
}

// MARK: - Chart Moment

/// One Moments-Engine annotation placed on the drawn line (#1168 consumer 3, #3196).
///
/// `probability` is NOT the moment's own number — the payload doesn't carry one. It
/// is the y of the nearest REAL primary-line snapshot, so the marker sits on the
/// curve the reader can see. Interpolating a y between two snapshots would invent a
/// probability that was never captured, which is the same no-smoothing rule the line
/// itself obeys (C43 P1, `interpolationMethod(.linear)` below).
struct ChartMoment: Identifiable, Equatable {
    let id = UUID()
    let date: Date
    let label: String
    let probability: Double
    /// Signed swing, 0.0–1.0. `nil` when the server didn't send one — such a moment
    /// is still drawable, it just can never be the biggest.
    let probDelta: Double?
    let period: String?

    static func == (a: ChartMoment, b: ChartMoment) -> Bool {
        a.date == b.date && a.label == b.label && a.probability == b.probability
            && a.probDelta == b.probDelta && a.period == b.period
    }
}

/// The clutter bound on moment markers, derived the same way `PeriodChipGeometry` is
/// rather than picked.
///
/// A blowout can in principle produce a moment per scoring play; nine is the most
/// measured on an MLB game (2026-09-05 sample: 2, 9, 4). This is a ceiling on
/// legibility, not a guard against a known defect — past it the markers touch and the
/// strip stops being readable, so the SMALLEST swings are dropped and the survivors
/// keep their chronological order. Dropping small swings is the right direction: the
/// annotation exists to explain the line's big movements.
enum MomentMarkerGeometry {
    /// Outer diameter of the ringed dot, in points.
    static let markerDiameterPoints: Double = 9
    /// The most markers that fit without two of them touching: each needs its own
    /// diameter plus one diameter of clear space. Derived from the SAME measured plot
    /// width the period chips use, so the two strips cannot drift apart.
    static var maxMarkers: Int {
        Int(PeriodChipGeometry.plotWidthPoints / (markerDiameterPoints * 2))
    }
}

/// UX-P090 — the width of the rotated home/away team gutter to the left of the
/// plot area. Named because THREE things must agree on it: the inline chart row,
/// the fullscreen chart row, and the legend's leading indent. When it was a bare
/// `24` in two places and absent from the third, the legend sat 24pt to the left
/// of the data it labels.
let chartTeamGutterWidth: CGFloat = 24

// MARK: - Time Range

enum OddsTimeRange: String, CaseIterable, Identifiable {
    case all
    case sinceStart

    var id: String { rawValue }

    var label: String {
        switch self {
        case .all: return "All"
        case .sinceStart: return "Since Start"
        }
    }
}

// MARK: - ViewModel

final class OddsChartViewModel: ObservableObject {
    @Published var history: EventHistoryResponse? {
        didSet { if oldValue != history { historyGeneration &+= 1 } }
    }
    /// #8651 — bumped on every write to `history` that changes it, so the memo
    /// below can tell a new payload from the one it already turned into points.
    ///
    /// #10090 — "changes it" is whole-payload equality, not "was written". The
    /// page and this chart are handed the SAME response (the chart's own write,
    /// then the page's `adopt` of it), and an unconditional bump threw away the
    /// points and enrichment that response had just built. The write itself
    /// still happens and still publishes; only the memo keys survive it.
    private var historyGeneration = 0
    /// #8651 — the last `chartPoints` result and what it was built from. Plain
    /// stored state, not `@Published`: it is written while a body is being
    /// evaluated, and publishing from there would schedule another one.
    private var pointsMemo: (generation: Int, liveFrames: [LiveBlendPoint], points: [ChartDataPoint])?

    /// #8651 — the chart's points, built once per payload and live edge rather
    /// than once per body.
    ///
    /// Measured on the recorded specimen (14781697, 7,602 history rows) with
    /// real UIKit callbacks on a simulator: every scrub step set the selection,
    /// the chart's body ran twice, and each run built these points TWICE (once
    /// for `noReadings`, once for the plot) at ~600 ms apiece — a horizontal
    /// scrub froze the page for 4–5 s. The points depend on the payload and the
    /// pushed live frames and on nothing a finger changes, so a selection must
    /// never rebuild them. Returning the same array also keeps each point's
    /// `id`, which the plot is keyed on.
    func chartPoints(liveFrames: [LiveBlendPoint]) -> [ChartDataPoint] {
        guard let history else { return [] }
        if let memo = pointsMemo, memo.generation == historyGeneration, memo.liveFrames == liveFrames {
            return memo.points
        }
        let points = OddsChartView.extendingToLiveEdge(
            servedPoints(history), with: liveFrames, history: history)
        pointsMemo = (historyGeneration, liveFrames, points)
        return points
    }

    /// #10090 — the payload's own points, built once per payload. Every pushed
    /// frame misses the memo above, and rebuilding these with it parsed every
    /// stamp and minted a fresh `id` for every point the plot is keyed on, on
    /// the main thread, before the frame carrying the new price could commit:
    /// ~20 ms of the ~93 ms a frame cost a hosted chart on an 8,321-point
    /// payload (Debug simulator). A frame now only extends them.
    private var servedMemo: (generation: Int, points: [ChartDataPoint])?

    private func servedPoints(_ history: EventHistoryResponse) -> [ChartDataPoint] {
        if let memo = servedMemo, memo.generation == historyGeneration { return memo.points }
        let points = OddsChartView.servedPoints(from: history)
        servedMemo = (historyGeneration, points)
        return points
    }

    /// #10090 — the payload's game-state observations, parsed and sorted once
    /// per payload rather than once per pushed frame.
    private var gameStateMemo: (generation: Int, index: OddsChartView.GameStateIndex)?

    private func gameStateIndex(_ history: EventHistoryResponse) -> OddsChartView.GameStateIndex {
        if let memo = gameStateMemo, memo.generation == historyGeneration { return memo.index }
        let index = OddsChartView.GameStateIndex(history)
        gameStateMemo = (historyGeneration, index)
        return index
    }
    private var enrichedMemo: (generation: Int, liveFrames: [LiveBlendPoint], points: [ChartDataPoint])?
    /// Nonpublishing seam for the actual render-path regression test. It is nil
    /// in the app and never schedules rendering or runs on a recurring timer.
    var onPlotBuild: (() -> Void)?
    private(set) var enrichmentBuildCount = 0

    func enrichedChartPoints(liveFrames: [LiveBlendPoint]) -> [ChartDataPoint] {
        guard let history else { return [] }
        if let memo = enrichedMemo, memo.generation == historyGeneration, memo.liveFrames == liveFrames {
            return memo.points
        }
        let points = OddsChartView.enrichWithGameState(chartPoints(liveFrames: liveFrames),
                                                       index: gameStateIndex(history))
        enrichmentBuildCount += 1
        enrichedRevision &+= 1
        enrichedMemo = (historyGeneration, liveFrames, points)
        return points
    }
    /// #10090 — names the array `enrichedChartPoints` last built, so a product
    /// derived from it can tell it is still current without comparing points.
    private(set) var enrichedRevision = 0

    // MARK: Body-derived products (#10090)
    //
    // Every body pass — a pushed price, but equally a score, a status, a tick
    // of the page's clock — re-derived these from the whole payload on the
    // main thread before the chart could commit: ~68 of the ~76 ms one
    // unrelated update cost a hosted chart on a week-shaped 10,021-point live
    // payload (Debug simulator), Since Start's opening alone ~24 ms a call,
    // twice a pass. Each memo holds ONE entry, keyed on exactly what its pure
    // builder reads, so it is a cache of the view on screen, never a history.
    // Plain stored state, like the memos above: written during a body pass,
    // so it must not publish.

    /// How many times each product below was built, for the tests that pin
    /// what an update rebuilds (as `enrichmentBuildCount` does above).
    private(set) var playStartBuildCount = 0
    private(set) var periodSightingsBuildCount = 0
    private(set) var drawnBuildCount = 0
    private(set) var periodMarkersBuildCount = 0

    private var playStartMemo: (generation: Int, scheduled: Date, sportKey: String?, cut: Date?)?

    /// `ObservedPlayStart.cut` for this payload: a scan of every ESPN and
    /// win-probability row, so it is run once per payload, scheduled start and
    /// sport, not on every body.
    func observedPlayStart(scheduled: Date, sportKey: String?) -> Date? {
        guard let history else { return nil }
        if let memo = playStartMemo, memo.generation == historyGeneration,
           memo.scheduled == scheduled, memo.sportKey == sportKey {
            return memo.cut
        }
        let cut = ObservedPlayStart.cut(scheduled: scheduled, history: history, sportKey: sportKey)
        playStartBuildCount += 1
        playStartMemo = (historyGeneration, scheduled, sportKey, cut)
        return cut
    }

    private var periodSightingsMemo: (generation: Int, sportKey: String?,
                                      sightings: OddsChartView.PeriodSightings)?

    /// The payload's period boundaries before any window spaces them out
    /// (`OddsChartView.periodSightings`): every ESPN row and win-probability
    /// state parsed, so once per payload and sport.
    func periodSightings(sportKey: String?) -> OddsChartView.PeriodSightings {
        guard let history else { return OddsChartView.PeriodSightings(sorted: [], provenance: [:]) }
        if let memo = periodSightingsMemo, memo.generation == historyGeneration, memo.sportKey == sportKey {
            return memo.sightings
        }
        let sightings = OddsChartView.periodSightings(history, sportKey: sportKey)
        periodSightingsBuildCount += 1
        periodSightingsMemo = (historyGeneration, sportKey, sightings)
        periodMarkersMemo = nil
        return sightings
    }

    private var periodMarkersMemo: (generation: Int, sportKey: String?, minSpacing: TimeInterval,
                                    markers: [PeriodMarker])?

    /// The spaced period markers for one spacing. Kept so an update that does
    /// not move the drawn window hands the plot the same markers, ids and all.
    fileprivate func periodMarkers(sportKey: String?, minSpacing: TimeInterval) -> [PeriodMarker] {
        let sightings = periodSightings(sportKey: sportKey)
        if let memo = periodMarkersMemo, memo.generation == historyGeneration,
           memo.sportKey == sportKey, memo.minSpacing == minSpacing {
            return memo.markers
        }
        let markers = OddsChartView.periodMarkers(sightings, minSpacing: minSpacing)
        periodMarkersBuildCount += 1
        periodMarkersMemo = (historyGeneration, sportKey, minSpacing, markers)
        return markers
    }

    private var drawnMemo: (enriched: Int, window: OddsChartView.DrawnWindow, points: [ChartDataPoint])?

    /// The points the chart draws: `enrichedChartPoints` cut to `window`
    /// (`OddsChartView.drawnPoints`). A new frame rebuilds them; an update
    /// that changes neither the frames nor the window reuses them.
    func drawnPoints(liveFrames: [LiveBlendPoint], window: OddsChartView.DrawnWindow) -> [ChartDataPoint] {
        // No payload builds no enriched points and so names no new revision:
        // the last payload's cut must not answer for it.
        guard history != nil else {
            drawnMemo = nil
            return []
        }
        let enriched = enrichedChartPoints(liveFrames: liveFrames)
        if let memo = drawnMemo, memo.enriched == enrichedRevision, memo.window == window {
            return memo.points
        }
        let points = OddsChartView.drawnPoints(enriched, window: window)
        drawnBuildCount += 1
        drawnMemo = (enrichedRevision, window, points)
        return points
    }

    @Published var loading = true
    @Published var error: String?

    let eventId: Int
    /// The chart's own history read, when the page has not handed it one yet.
    /// A seam so a test can hold the read open; the app always uses the default.
    private let fetchHistory: @Sendable (Int, String?) async throws -> EventHistoryResponse

    init(eventId: Int, preloaded: EventHistoryResponse? = nil,
         fetchHistory: (@Sendable (Int) async throws -> EventHistoryResponse)? = nil) {
        self.eventId = eventId
        if let fetchHistory {
            self.fetchHistory = { id, _ in try await fetchHistory(id) }
        } else {
            self.fetchHistory = { id, range in
                try await APIClient.shared.fetchEventHistory(id: id, hours: 168, range: range)
            }
        }
        if let preloaded {
            self.history = preloaded
            self.loading = false
        }
    }

    init(eventId: Int, preloaded: EventHistoryResponse? = nil,
         fetchHistoryWithRange: @escaping @Sendable (Int, String?) async throws -> EventHistoryResponse) {
        self.eventId = eventId
        self.fetchHistory = fetchHistoryWithRange
        if let preloaded {
            self.history = preloaded
            self.loading = false
        }
    }

    /// Take a payload the page has re-polled, if it is not older than the one on
    /// screen (#920).
    ///
    /// This exists because `preloadedHistory:` is read exactly once. SwiftUI
    /// evaluates a `StateObject`'s `wrappedValue` autoclosure on first appearance
    /// and discards it on every later body pass, so the 120 s poll's fresh
    /// payload arrived at this object's `init` and was thrown away — while
    /// `load()` below, guarded on `history == nil`, declined to fetch a
    /// replacement. Between them the chart could not advance at all, for as long
    /// as the reader kept the page open.
    ///
    /// Returns whether it took the payload, so a test can assert the refusal and
    /// not merely the absence of a change.
    @discardableResult
    @MainActor
    func adopt(_ fresh: EventHistoryResponse) -> Bool {
        guard EventHistoryFreshness.shouldAdopt(fresh, over: history) else { return false }
        history = fresh
        loading = false
        // A failed first fetch left its message here, and the view reads
        // `error` before `history` — so without this the adopted payload drew
        // under "couldn't load" for as long as the page stayed open.
        error = nil
        return true
    }

    @MainActor
    func load() async {
        guard history == nil else { return }  // Skip if preloaded
        loading = true
        do {
            history = try await fetchHistory(eventId, "since_start")
            error = nil
            loading = false
        } catch {
            loading = false
            logger.error("Failed to load history for event \(self.eventId): \(error)")
            // #10090 — a caller that hands payloads without a counter can
            // mount the chart before its own read lands, so this read can still
            // be in flight when the caller hands the chart that payload
            // (`adopt`). Its late failure must not print "couldn't load" over a
            // chart that already has data.
            guard history == nil else { return }
            self.error = error.localizedDescription
        }
    }

    @MainActor
    func loadFullHistoryIfNeeded() async {
        guard history?.preWindowOmitted == true else { return }
        do {
            let full = try await fetchHistory(eventId, "all")
            adopt(full)
        } catch {
            logger.error("Failed to load full history for event \(self.eventId): \(error)")
        }
    }
}

// MARK: - View

struct OddsChartView: View {
    @Environment(\.accessibilityDifferentiateWithoutColor) private var accessibilityDifferentiateWithoutColor
    @ScaledMetric(relativeTo: .caption2) private var scaledAxisFontSize: CGFloat = 12

    private var differentiateWithoutColor: Bool {
        DifferentiateWithoutColorSupport.isEnabled(accessibilityDifferentiateWithoutColor)
    }
    /// #12312 — the expand glyph and key chevrons scale with the reader's text size.
    @ScaledMetric(relativeTo: .caption) private var expandGlyphSize12312: CGFloat = 12
    @ScaledMetric(relativeTo: .caption2) private var chevronSize12312: CGFloat = 8
    /// #9483 R4 V2 — the full-size key's names rail is never chosen narrower
    /// than one readable source key, scaled with the key's text.
    @ScaledMetric(relativeTo: .caption2) private var railReadableWidth9483: CGFloat = OddsChartView.railReadableKeyWidth9483
    private var axisFontSize: CGFloat {
        let base = EventChartTypography.labelSize(scaled: scaledAxisFontSize)
        return dynamicTypeSize.isAccessibilitySize ? min(max(scaledAxisFontSize, base), 19) : base
    }
    let eventId: Int
    var teamColors: (away: Color, home: Color)?
    var commenceTime: String?
    var status: String?
    /// #6381 — the served `venue_settled`. Defaulted false: only the event
    /// detail page can know it, and that is this view's only call site.
    var venueSettled: Bool = false
    var homeTeamName: String?
    var awayTeamName: String?
    var homeTeamLogo: String?
    var awayTeamLogo: String?
    var homeTeamAbbrev: String?
    var awayTeamAbbrev: String?
    /// The event's sport key (`baseball_mlb`, `soccer_epl`, …).
    ///
    /// #3317. This view drew period chips for years without knowing what sport
    /// it was drawing, which is exactly how it came to stamp soccer's halves on
    /// a baseball game. Only `HalvesFromGap` reads it, and it FAILS CLOSED on
    /// nil — a chart that cannot name its sport infers nothing.
    /// `ScoreDifferentialChartView`, the other chart on this page, has taken the
    /// same `event.sport` since it was written.
    var sportKey: String?
    var venueClosedNoWinner: Bool = false
    var authorityPeriod: String? = nil
    /// #9483 tennis (Design C3) — the page's scoreboard (`event.homeScore` /
    /// `awayScore`; sets in tennis, `SportVocab.scoreboardUnit`). Read only by
    /// the full-size tennis header's result line, never by a reading.
    var homeScore: Int?
    var awayScore: Int?
    /// #11666 Step E2 — the page's authoritative served settled result (`event.heroSettledResult`).
    var servedSettledResult: String? = nil
    /// True while the live push stream is delivering (#2687). Read only by the
    /// fullscreen chart, which covers the page's toolbar and so carries the
    /// page's one freshness status itself (#8320).
    var refreshStreaming: Bool = false
    var liveUpdateStatus: LiveUpdateStatus = .hidden
    var priceActivity: LivePriceActivity?
    /// #10090 C2 — the hero prints a preview, so the tip's number is that
    /// preview's and `priceActivity` (committed moves) does not describe it.
    var liveEdgeShowsPreview: Bool = false
    /// #9436 — the hero's current home number, for the dot at the live edge.
    /// Nil off a live page.
    var liveEdge: LiveEdgeReading?
    /// #9483 Argon P1 — the page's headline currentness
    /// (`EventHeadlinePhase9483.isCurrent`), resolved on the quote's own clock
    /// each minute. False withholds every live treatment of the newest price:
    /// the marked edge and the arrival ring. The recorded line is unchanged.
    var quoteIsCurrent: Bool = true
    /// RETIRED by #11356 — accepted and ignored. #9483 v476 printed it beside
    /// the paired chart's away line; with one line between the two team poles
    /// there is no away line to label. Kept so the page's call site compiles
    /// unchanged; it draws nothing (the web twin's `pairedAwayLine` likewise).
    var pairedAwayLabel9483: String? = nil
    /// #10456 — the page's served winner pair (`current_odds`), both sides.
    /// Admission evidence only: a two-outcome question the page publishes.
    /// #11356 — it now decides whether the axis is two-sided
    /// (`axisSides9483`), the balance ink it once admitted being retired.
    /// Never derived here, never `1 − home`.
    var servedHomeProbability: Double?
    var servedAwayProbability: Double?
    /// Shared domain from parent — ensures OddsChart and ScoreDiffChart have identical x-axes
    var forcedDomain: ClosedRange<Date>?
    /// #4974 — the page's ORIGINAL window, handed over when stored checkpoints
    /// widened `forcedDomain` past it. Bounds legacy readings only
    /// (`filterPoints`); the axis, and the checkpoints it admits and scrubs,
    /// stay `forcedDomain`'s. Nil draws exactly as before.
    var legacyDataDomain: ClosedRange<Date>?
    /// Blends pushed to the page since it opened (#920), drawn as the live end
    /// of the backend's own aggregate line. Empty on every non-live surface.
    var liveFrames: [LiveBlendPoint] = []
    /// The page's current history, kept as a property and not merely consumed by
    /// `init`, because `init` runs once and this keeps arriving. `historyEdge`
    /// watches it; `OddsChartViewModel.adopt` decides.
    var preloadedHistory: EventHistoryResponse?
    /// #8651 — `preloadedHistory`'s live edge, when the caller has already read
    /// it (the event page reads it once per payload, `EventHistoryDigest`). The
    /// outer `nil` means "not supplied" and this view reads the edge itself; an
    /// inner `nil` is a payload with no readings. This body re-runs on every
    /// update the page takes in, and reading the edge parses every stamp in the
    /// payload — ~300 ms a rebuild on a full NFL game, measured in a simulator.
    var preloadedHistoryEdge: Date??
    /// #10090 — a counter the page bumps on every history write
    /// (`EventDetailViewModel.historyGeneration`). With it the chart is offered
    /// every payload — a same-edge correction such as a withdrawn source's
    /// series leaving — and `OddsChartViewModel.adopt` still decides. `nil`
    /// keys the offer on the edge alone, as before. With it the chart reads no
    /// history of its own: the page's payloads are its only writes.
    var preloadedHistoryGeneration: Int?
    /// #925 — the scrubbed moment's readout (clock, score, point time, "as
    /// of", probabilities), drawn between the chart's header and its plot.
    ///
    /// It sat BELOW the chart until Alex's build-20 recording: with the chart
    /// in view, the row a scrub rewrites was under the tab bar, so the finger
    /// changed text nobody could see. Above the plot it is on screen whenever
    /// the top of the chart is — which is whenever there is a chart to press.
    /// The page builds it (it owns the resting last-point), the chart places it
    /// and hands it the scrubbed moment (#8651: `showing(_:)`).
    ///
    /// #9517 — the inline chart no longer draws it AT REST. Alex's rage shake
    /// #162 (Bears–Eagles MNF, build 31) circled that row and the hero: "Q2
    /// 6:14 · 7 – 0 · Bears 61% — Eagles 39%" under a hero saying the same.
    /// Under a finger it floats over the plot (`inlineScrubCard`), so the plot
    /// still never moves. Fullscreen covers the hero and keeps its resting row.
    var readout: GamePlayCardView?
    /// #4974 — a finished game's recorded checkpoints, ADOPTED by the caller
    /// (`PublicationJourney4974.adopt`); this view never fetches or adopts.
    /// Drawn only for this event, on a finished page, over an existing blend
    /// line (`publicationCheckpointMount`); nil — or any of those false — draws
    /// and scrubs exactly as before.
    var publicationJourney: PublicationJourney4974.Journey?
    /// #14341 — true when the parent already knows this game has blend sources
    /// so the loading spinner reserves the closed `+ N sources` legend row.
    var expectsLegendWhileLoading: Bool = false
    /// #14341 — true when the parent knows this draw-priced game will render
    /// `SoccerThreeLineLegendView211A` once history lands, reserving its row height.
    var expectsThreeLineLegendWhileLoading: Bool = false
    /// #14341 Call 365 — true when `event.has_price_history == true`: keep the full
    /// chart seat at loading height and show one plain line inside it even if `/history`
    /// returns empty instead of collapsing down to `noReadingsNote`.
    var holdFullSeatWhenEmpty: Bool = false
    /// #8481 — the page's one All / Since Start choice, which this chart's
    /// picker writes and the Score Differential chart below also reads. It was a
    /// `@Published` on this chart's own view model, which is why All could widen
    /// the line here and nowhere else.
    @Binding var selectedRange: OddsTimeRange
    /// Only the crosshair/readout observe selection. A reference held in State
    /// does not subscribe this data-plot owner to finger movement (#8651).
    @State private var selection: OddsChartSelection
    /// #9483 tennis — the reading a lifted finger (or opening full size) holds,
    /// shared by the inline chart and its cover; held as `selection` is, so only
    /// the panel and its marker observe it.
    @State private var tennisPin = TennisReadingPin9483()
    @StateObject private var vm: OddsChartViewModel
    @State private var isFullscreen = false
    /// #9483 / #11356 — whether Sources is open: the per-source lines drawn
    /// beside the blend, over the same time window and plot box. Closed by
    /// default, so the reader lands on the blend's own line. One per chart, as
    /// the plot widths are; each way of opening full size sets the cover to the
    /// inline chart's choice before it presents, as the web full-size reader
    /// does, and the cover's own toggle never writes back.
    @State private var inlineSourcesOpen = false
    @State private var fullscreenSourcesOpen = false
    /// The drawn plot area's width, reported by each chart's own overlay. The
    /// x-axis needs it to know whether its labels clear each other (#3269); 0
    /// until the first layout pass, which is the documented fallback in
    /// `xAxisPlan`. One per chart — see `chartView`.
    @State private var inlinePlotWidth: CGFloat = 0
    @State private var fullscreenPlotWidth: CGFloat = 0
    /// #1833 — the narrowest inline plot on the page, handed back down by
    /// `EventDetailView` (`PageAxisPlotWidthPreferenceKey`). Caps the INLINE
    /// axis only; `0` leaves it on its own width.
    var pageAxisPlotWidth: CGFloat = 0
    @Environment(\.horizontalSizeClass) private var sizeClass
    /// #10796 — read only by the full-size chart (`fullscreenEnlargedPlotFloor`).
    @Environment(\.dynamicTypeSize) private var dynamicTypeSize
    /// #925 — false only under a raster (see `chartScrubSurfaces`).
    @Environment(\.chartScrubSurfaces) private var scrubSurfaces
    /// #12628 — one timezone shared across x-axis ticks, scrub/tap readouts, and VoiceOver speech.
    @Environment(\.timeZone) private var chartTimeZone
    @Environment(\.colorScheme) private var colorScheme

    private var chartCalendar: Calendar {
        var c = Calendar.current
        c.timeZone = chartTimeZone
        return c
    }

    /// #10830 — the phone's inline plot (260 through build 46; Alex: "win
    /// probability needs more V space"). Paid for by the Live Activity row and
    /// the hero's blank band, both reclaimed above the chart.
    static let phoneChartHeight: CGFloat = 340

    private var chartHeight: CGFloat {
        guard sizeClass == .regular else { return Self.phoneChartHeight }
        // Medium breakpoint (~350pt) for iPad Air landscape / split-view
        #if os(iOS)
        let bounds = UIScreen.main.bounds
        if bounds.width > bounds.height { return 350 }
        #endif
        return 420
    }

    /// #10796 — the full-size plot's height when a finished tennis match is
    /// read at an accessibility text size, or nil to lay the full-size chart
    /// out as it always has.
    ///
    /// Full size gives the plot whatever height its readout leaves. At AX1 on
    /// a 375×667 phone the tennis panel's stacked names, held chances, dated
    /// baseline and Show latest left it 30pt: five y-axis labels on top of each
    /// other and two flat strips, less chart than the page it was opened from
    /// (Design's mounted review of 3d52, all three matches; the 26d8 control
    /// is the same 30pt). At these sizes the cover scrolls instead, the plot
    /// keeps the inline chart's height, and the panel follows it as it does
    /// inline — so its numbers are under the plot when the cover opens, and a
    /// lift that resizes the panel never moves the chart under the finger
    /// (#925). The text is never shrunk to buy the room.
    static func fullscreenEnlargedPlotFloor(tennisReading: Bool, finished: Bool,
                                            textSize: DynamicTypeSize,
                                            inlinePlotHeight: CGFloat) -> CGFloat? {
        guard tennisReading, finished, textSize.isAccessibilitySize else { return nil }
        return inlinePlotHeight
    }

    private var gameStartDate: Date? {
        commenceTime?.asDate
    }

    static func gameHasStarted(
        status: String?,
        commenceTime: Date?,
        commenceTimeIsKickoff: Bool? = nil,
        history: EventHistoryResponse? = nil,
        now: Date = Date()
    ) -> Bool {
        if EventState.isFinished(status) { return true }
        guard status == "live" else { return false }
        let isKickoff = commenceTimeIsKickoff ?? history?.commenceTimeIsKickoff
        if isKickoff != false, let commenceTime, commenceTime > now {
            let hasObservedPeriod = history?.espnHistory?.contains(where: {
                guard let period = $0.period?.trimmingCharacters(in: .whitespacesAndNewlines) else { return false }
                return !period.isEmpty
            }) ?? false
            return hasObservedPeriod
        }
        return true
    }

    private var isGameStarted: Bool {
        Self.gameHasStarted(
            status: status,
            commenceTime: gameStartDate,
            commenceTimeIsKickoff: vm.history?.commenceTimeIsKickoff,
            history: vm.history
        )
    }

    /// The instant "Since Start" cuts at — `nil` when the payload says the
    /// stored start is not one (#7878 D, `sinceStartCut`).
    private var kickoffDate: Date? {
        Self.sinceStartCut(commenceTime: gameStartDate,
                           commenceTimeIsKickoff: vm.history?.commenceTimeIsKickoff)
    }

    /// #6158 — where the Since Start window opens: the first OBSERVED opening
    /// period on a game that began late, else `kickoffDate`. The page's shared
    /// window opens at the same instant; this is the cut when there is none
    /// (the fullscreen chart), so the two views agree on when play began.
    private var sinceStartDate: Date? {
        guard let kickoffDate else { return nil }
        // #10090 — once per payload (`observedPlayStart`), not on every body.
        return vm.observedPlayStart(scheduled: kickoffDate, sportKey: sportKey) ?? kickoffDate
    }

    /// #9483 — what names an inspected reading's phase: this chart's own Since
    /// Start cut and, on a finished game, the end of the series the readout
    /// names. One per body, shared by the card and VoiceOver.
    private func readoutContext(dataPoints: [ChartDataPoint],
                                checkpoints: PublicationCheckpointMount4974?,
                                pageGaveCard: Bool) -> ChartReadoutContext9483 {
        let source = Self.readoutSource(in: dataPoints, pageGaveCard: pageGaveCard)
            ?? Self.primarySource(in: dataPoints)
        // #9483 tennis — no "Pregame" badge on a tennis reading: the cut is at
        // best a scheduled start, and the tennis panel says "Before scheduled
        // start" where it is one (`TennisChartReading9483`).
        if TennisChartReading9483.applies(sportKey: sportKey) {
            return .chart(playStart: nil, gameFinished: EventState.isFinished(status),
                          readoutPoints: dataPoints.filter { $0.source == source },
                          checkpoints: checkpoints,
                          timeZone: chartTimeZone)
        }
        return .chart(playStart: sinceStartDate, gameFinished: EventState.isFinished(status),
                      readoutPoints: dataPoints.filter { $0.source == source },
                      checkpoints: checkpoints,
                      timeZone: chartTimeZone)
    }

    /// #9483 tennis — the chart's readout series as the tennis panel reads it,
    /// or nil off tennis. Taken before the range cut, so a held reading and its
    /// baseline survive a switch between All and Since Start; after the
    /// finished-match clip and the page's original window, so neither is
    /// post-match drift. Nil under a checkpoint mount (#4974): a scrub there
    /// lands on a stored checkpoint, and that chart keeps its own readout.
    private func tennisSeries(enriched: [ChartDataPoint],
                              checkpoints: PublicationCheckpointMount4974?) -> TennisChartReading9483.Series? {
        guard TennisChartReading9483.applies(sportKey: sportKey), checkpoints == nil else { return nil }
        var points = enriched
        if EventState.isFinished(status), let endDate = gameEndDate {
            points = points.filter { $0.date <= endDate }
        }
        if let legacyDataDomain {
            points = points.filter { SharedChartWindow.contains($0.date, in: legacyDataDomain) }
        }
        return TennisChartReading9483.series(
            eventId: eventId, points: points,
            source: Self.readoutSource(in: points, pageGaveCard: readout != nil),
            scheduledStart: kickoffDate, gameStart: gameStartDate,
            finished: EventState.isFinished(status), history: vm.history)
    }

    private func tennisPanel(_ series: TennisChartReading9483.Series, expanded: Bool) -> TennisReadingPanel9483 {
        TennisReadingPanel9483(pin: tennisPin, series: series, homeName: homeShort, awayName: awayShort,
                               colors: teamColors, expanded: expanded)
    }

    /// #9483 tennis (Design C3) — the full-size header: the match, and once it
    /// is over, Final with the scoreboard's result in its own unit.
    private var tennisHeader: some View {
        VStack(spacing: 1) {
            Text(TennisMatchContext9483.matchup(home: homeShort, away: awayShort))
                .font(.subheadline.weight(.semibold))
                .lineLimit(1)
            if let result = TennisMatchContext9483.result(
                finished: EventState.isFinished(status), homeScore: homeScore, awayScore: awayScore,
                sportKey: sportKey) {
                Text(result)
                    .font(.caption)
                    .foregroundStyle(DS.textSecondaryReadable)
                    .lineLimit(1)
            }
        }
        .accessibilityElement(children: .combine)
        .accessibilityAddTraits(.isHeader)
    }

    /// Show the All / Since Start picker only when the game has started
    /// and we know when it started.
    private var showPicker: Bool {
        Self.offersSinceStart(isGameStarted: isGameStarted, kickoff: kickoffDate)
    }

    /// The range actually drawn. The page defaults to Since Start before the
    /// payload that can veto it has arrived, so a hidden picker must not leave
    /// that choice cutting the line or wording the empty state.
    private var drawnRange: OddsTimeRange {
        showPicker ? selectedRange : .all
    }

    /// Short team name: prefer ESPN abbreviation (e.g. "BOS"), fall back to the
    /// shared rule.
    ///
    /// #3430 — these two are the chart's two y-axis labels, one at each end of
    /// the same axis, and they are the only thing saying which way is which. On
    /// Clemson–LSU both read `TIGERS`, so a 100%-green curve told the reader
    /// nothing at all. The pair rule widens both until they separate.
    private var axisLabels: (away: String, home: String) {
        guard let away = awayTeamName, let home = homeTeamName else {
            return (awayTeamAbbrev ?? "Away", homeTeamAbbrev ?? "Home")
        }
        return TeamShortName.shortPair(
            away: away, home: home,
            awayServed: awayTeamAbbrev, homeServed: homeTeamAbbrev,
            sportKey: sportKey
        )
    }
    private var homeShort: String { axisLabels.home }
    private var awayShort: String { axisLabels.away }

    /// #8820 — the names the GUTTER prints: the axis labels when both fit their
    /// run whole, otherwise both crest codes (``ChartGutter/sideLabels``).
    /// The scrub readout keeps `axisLabels`; it has a whole line to itself.
    private func gutterLabels(run: CGFloat, fontSize: CGFloat) -> (away: String, home: String) {
        guard let away = awayTeamName, let home = homeTeamName else { return axisLabels }
        let awayCrest = ChartGutterCrest.resolvedURL(
            servedURL: awayTeamLogo, teamName: awayTeamName, sportKey: sportKey) != nil
        let homeCrest = ChartGutterCrest.resolvedURL(
            servedURL: homeTeamLogo, teamName: homeTeamName, sportKey: sportKey) != nil
        // #11356 — each pole also carries its direction arrow, so the name runs
        // after it; and a home-only axis prints no away pole, so an away name
        // that would not have fitted never shortens the home one.
        let named = Self.gutterNameRun9483(run: run, fontSize: fontSize)
        let awayPrinted = pageAxisSides9483 == .homeAndAway
        return ChartGutter.sideLabels(
            away: away, home: home,
            awayServed: awayTeamAbbrev, homeServed: homeTeamAbbrev,
            fontSize: fontSize,
            awayRun: awayPrinted ? ChartGutter.nameRun(run: named, hasCrest: awayCrest) : .greatestFiniteMagnitude,
            homeRun: ChartGutter.nameRun(run: named, hasCrest: homeCrest),
            sportKey: sportKey
        )
    }

    /// #11356 — the run left for a pole's name and crest once its direction
    /// arrow (`ChartGutterDirection9483`, one font size square) and its spacing
    /// are taken. The text is never shrunk to buy the room.
    static func gutterNameRun9483(run: CGFloat, fontSize: CGFloat) -> CGFloat {
        max(0, run - fontSize - ChartGutter.crestSpacing)
    }

    /// #11356 — what this page's axis means below 50%, from the page's own
    /// admission inputs (`axisSides9483(sportKey:servedHome:servedAway:)`).
    private var pageAxisSides9483: ChartProbabilityAxis9483.Sides {
        Self.axisSides9483(sportKey: sportKey, servedHome: servedHomeProbability,
                           servedAway: servedAwayProbability)
    }

    init(eventId: Int, teamColors: (away: Color, home: Color)? = nil,
         commenceTime: String? = nil, status: String? = nil,
         venueSettled: Bool = false,
         homeTeamName: String? = nil, awayTeamName: String? = nil,
         homeTeamLogo: String? = nil, awayTeamLogo: String? = nil,
         homeTeamAbbrev: String? = nil, awayTeamAbbrev: String? = nil,
         sportKey: String? = nil,
         venueClosedNoWinner: Bool = false,
         authorityPeriod: String? = nil,
         homeScore: Int? = nil,
         awayScore: Int? = nil,
         servedSettledResult: String? = nil,
         refreshStreaming: Bool = false,
         liveUpdateStatus: LiveUpdateStatus = .hidden,
         priceActivity: LivePriceActivity? = nil,
         liveEdgeShowsPreview: Bool = false,
         liveEdge: LiveEdgeReading? = nil,
         quoteIsCurrent: Bool = true,
         pairedAwayLabel9483: String? = nil,
         servedHomeProbability: Double? = nil,
         servedAwayProbability: Double? = nil,
         forcedDomain: ClosedRange<Date>? = nil,
         legacyDataDomain: ClosedRange<Date>? = nil,
         pageAxisPlotWidth: CGFloat = 0,
         selectedRange: Binding<OddsTimeRange> = .constant(.sinceStart),
         preloadedHistory: EventHistoryResponse? = nil,
         preloadedHistoryEdge: Date?? = nil,
         preloadedHistoryGeneration: Int? = nil,
         liveFrames: [LiveBlendPoint] = [],
         readout: GamePlayCardView? = nil,
         publicationJourney: PublicationJourney4974.Journey? = nil,
         expectsLegendWhileLoading: Bool = false,
         expectsThreeLineLegendWhileLoading: Bool = false,
         holdFullSeatWhenEmpty: Bool = false,
         model: OddsChartViewModel? = nil,
         selection: OddsChartSelection? = nil) {
        self.eventId = eventId
        self.teamColors = teamColors
        self.commenceTime = commenceTime
        self.status = status
        self.venueSettled = venueSettled
        self.homeTeamName = homeTeamName
        self.awayTeamName = awayTeamName
        self.homeTeamLogo = homeTeamLogo
        self.awayTeamLogo = awayTeamLogo
        self.homeTeamAbbrev = homeTeamAbbrev
        self.awayTeamAbbrev = awayTeamAbbrev
        self.sportKey = sportKey
        self.venueClosedNoWinner = venueClosedNoWinner
        self.authorityPeriod = authorityPeriod
        self.homeScore = homeScore
        self.awayScore = awayScore
        self.servedSettledResult = servedSettledResult
        self.refreshStreaming = refreshStreaming
        self.liveUpdateStatus = liveUpdateStatus
        self.priceActivity = priceActivity
        self.liveEdgeShowsPreview = liveEdgeShowsPreview
        self.liveEdge = liveEdge
        self.quoteIsCurrent = quoteIsCurrent
        self.pairedAwayLabel9483 = pairedAwayLabel9483
        self.servedHomeProbability = servedHomeProbability
        self.servedAwayProbability = servedAwayProbability
        self.forcedDomain = forcedDomain
        self.legacyDataDomain = legacyDataDomain
        self.pageAxisPlotWidth = pageAxisPlotWidth
        self.liveFrames = liveFrames
        self.preloadedHistory = preloadedHistory
        self.preloadedHistoryEdge = preloadedHistoryEdge
        self.preloadedHistoryGeneration = preloadedHistoryGeneration
        self.readout = readout
        self.publicationJourney = publicationJourney
        self.expectsLegendWhileLoading = expectsLegendWhileLoading
        self.expectsThreeLineLegendWhileLoading = expectsThreeLineLegendWhileLoading
        self.holdFullSeatWhenEmpty = holdFullSeatWhenEmpty
        _selectedRange = selectedRange
        _selection = State(initialValue: selection ?? OddsChartSelection())
        _vm = StateObject(wrappedValue: model ?? OddsChartViewModel(eventId: eventId, preloaded: preloadedHistory))
    }

    /// #10090 C2 — the tip's slide, read like the hero's (`heroRising`): the
    /// printed direction of the committed move, or nil while a preview prints,
    /// whose direction no committed receipt describes.
    static func liveEdgeRising(_ activity: LivePriceActivity?, showsPreview: Bool) -> Bool? {
        showsPreview ? nil : activity?.homeRising
    }

    /// #3410 — whether the payload holds a single reading, anywhere.
    ///
    /// Distinct from `hasDrawableLine`, which asks whether the SELECTED range can
    /// join two points of one source. This asks the prior question: is there
    /// anything in this payload at all, in any range, from any source? When the
    /// answer is no, no picker, no source toggle and no amount of waiting on this
    /// payload can put a line on the screen.
    static func hasNoReadings(in allPoints: [ChartDataPoint]) -> Bool {
        allPoints.isEmpty
    }

    /// What that section says, in the tense the game is actually in.
    ///
    /// #3859 — the sentence took NO state at all. On the full-time LAFC 2 — Real
    /// Salt Lake 2 (15304990), under a navigation bar reading `FT 90'+4'`, it said
    /// *"No win probability readings for this game YET"* — a reading that will
    /// never arrive, because nothing writes win-prob snapshots for a match that is
    /// over. It is #3821's defect two cards higher on the same page, and #3465's
    /// two cards lower than that; all three are Alex's standing ruling that
    /// settled means settled, which binds an empty state's copy as tightly as it
    /// binds a hero.
    ///
    /// The population is not a curiosity: every one of the ten most recently
    /// settled events sampled for #3859 held ZERO win-prob snapshots.
    ///
    /// Like ``EventState/noGameMarketsLine(status:)``, the settled reading NAMES
    /// NO CAUSE. This branch covers a match no source ever modelled and a match
    /// whose readings we simply never captured, and the view cannot tell them
    /// apart — so it drops the false promise and claims nothing in its place.
    ///
    /// Takes the raw status, not a `settled` flag, so the status test stays in
    /// ``EventState/isFinished(_:)`` where every other native reading of "is it
    /// over?" already comes from.
    /// #6381 — and the SECOND settled reading, added for the same reason as the
    /// first. A match the venue has already graded is over, so "yet" is the
    /// same false promise here as it is on a `completed` row; the hero one
    /// screen up now says "Settled" and this line sat under it still
    /// offering more readings to come. It takes the served flag and the clock
    /// rather than a precomputed boolean, so the test stays in `EventState`
    /// where every other native reading of "is it over?" comes from.
    ///
    /// `now` is injected for the reason gotcha #44 exists: the settled reading
    /// asks the CLOCK, so a test that could not pass one would be asserting
    /// against whatever today is. It caught itself here — the first draft took
    /// no `now`, and the "yet survives on a future fixture" case passed the
    /// real date into a fixed-anchor test and went red.
    static func noReadingsLine(
        status: String?,
        venueSettled: Bool = false,
        commenceTime: Date? = nil,
        now: Date = Date()
    ) -> String {
        let over = EventState.isFinished(status)
            || EventState.showsVenueSettledVerdict(
                status, venueSettled: venueSettled, commenceTime: commenceTime, now: now)
        return over
            ? "No win probability readings for this game."
            : "No win probability readings for this game yet."
    }

    /// True once the payload has LOADED and holds nothing. Deliberately false
    /// while loading and on error, so a slow network never reads as an empty
    /// game — those two states have their own answers below.
    private var noReadings: Bool {
        guard !vm.loading, vm.error == nil, let history = vm.history else { return false }
        return Self.hasNoReadings(in: buildDataPoints(history))
    }

    /// #3410 — what the section says when it has nothing to say.
    ///
    /// Photographed 2026-09-06 on a live esports match and the Chimaev–Whittaker
    /// fight (`artifacts-native-033/esports-15305748.png`,
    /// `mma-chimaev-15305758.png`): both drew a "Win Probability ● Live" heading,
    /// a live dot, an All / Since Start picker, a fullscreen button and a "View
    /// Probability Models" link — roughly 260pt of the phone — around a payload
    /// with `points: 0` and every one of `history`, `espn_history`,
    /// `win_prob_history`, `bookmaker_history` and `win_prob_sources` empty.
    ///
    /// #3278 made the middle of that frame say something true. It did not stop the
    /// frame being built, and chrome is a promise: a range picker says there is a
    /// range worth picking, a live dot says a number is moving. Ruling 027 — a
    /// surface earns its chrome — and the precedent is one line further down THIS
    /// page, where a game with no markets says so in a single sentence and draws
    /// nothing else.
    private var isEndedNoResult: Bool {
        EventState.isEndedWithoutResult(
            status,
            commenceTime: commenceTime?.asDate,
            sportKey: sportKey,
            venueSettled: venueSettled,
            venueClosedNoWinner: venueClosedNoWinner,
            authorityPeriod: authorityPeriod
        )
    }

    private var noReadingsNote: some View {
        HStack(spacing: 8) {
            Image(systemName: "chart.xyaxis.line")
                .font(.caption)
                .foregroundStyle(DS.textSecondaryReadable)
            Group {
                if isEndedNoResult {
                    Text("No win probability readings for this game.")
                } else {
                    Text(Self.noReadingsLine(
                        status: status,
                        venueSettled: venueSettled,
                        commenceTime: commenceTime?.asDate))
                }
            }
                .font(.caption)
                .foregroundStyle(DS.textSecondaryReadable)
            Spacer()
        }
        .frame(maxWidth: .infinity, alignment: .leading)
    }

    /// The live edge of the payload the PAGE holds, which is not necessarily the
    /// one this chart is drawing. `nil` until the page has any reading at all.
    private var historyEdge: Date? {
        if let preloadedHistoryEdge { return preloadedHistoryEdge }
        return preloadedHistory.flatMap(EventHistoryFreshness.lastReading(in:))
    }

    /// What the chart is offered on: the page payload's live edge and, when the
    /// page supplies one, its write counter.
    private struct HistoryOffer: Equatable {
        let edge: Date?
        let generation: Int?
    }
    private var historyOffer: HistoryOffer {
        HistoryOffer(edge: historyEdge, generation: preloadedHistoryGeneration)
    }

    var body: some View {
        VStack(spacing: 8) {
            if noReadings && !holdFullSeatWhenEmpty {
                noReadingsNote
            } else {
                chartSection
            }
        }
        .padding()
        .task {
            // #8481 — the Since Start default is the PAGE's initial value now.
            // Re-asserting it here reset the reader's choice on every appear,
            // and wrote a range the score chart below could not see.
            //
            // #10090 — a page that hosts the history (it supplies a counter) is
            // the chart's only source besides `init(preloaded:)`, so the chart
            // holds exactly what the page offered: its own read, landing after
            // that offer, overwrote the payload a reconcile floor was paid on.
            // Until the page's read lands the chart shows its spinner; the page
            // retries that read on every load and poll.
            if preloadedHistoryGeneration == nil { await vm.load() }
            // #9185 — the LOOK rig's way into the cover it cannot tap open.
            if LaunchRig.opensChartFullscreen() {
                fullscreenSourcesOpen = inlineSourcesOpen
                isFullscreen = true
            }
        }
        // #920. The page re-polls every 120 s and hands the result down; until
        // this existed, every one of those payloads was dropped on the floor by
        // a `StateObject` that only reads its initial value. Keyed on the live
        // edge and the page's write counter (#10090), never on the payload:
        // comparing whole payloads on every body pass costs what #8651 removed,
        // and the edge alone never offered a same-edge correction.
        .onChange(of: historyOffer) { _, _ in
            guard let preloadedHistory else { return }
            vm.adopt(preloadedHistory)
        }
        .task(id: "\(vm.history?.preWindowOmitted == true)-\(status ?? "")-\(selectedRange.rawValue)-\(preloadedHistoryGeneration ?? -1)") {
            guard preloadedHistoryGeneration == nil,
                  Self.needsFullHistoryUpgrade(
                      status: status,
                      commenceTime: commenceTime?.asDate,
                      history: vm.history,
                      selectedRange: selectedRange
                  ) else { return }
            await vm.loadFullHistoryIfNeeded()
        }
        #if os(iOS)
        .fullScreenCover(isPresented: $isFullscreen) {
            fullscreenChart
        }
        #else
        .sheet(isPresented: $isFullscreen) {
            fullscreenChart
                .frame(minWidth: 800, minHeight: 500)
        }
        #endif
    }

    @ViewBuilder
    private var chartSection: some View {
        Group {
            // Chart title + status + time range picker.
            //
            // UX-P090 — THIS ROW WAS EXACTLY AT ITS LIMIT AND HAD NOWHERE TO GO.
            // Measured on a LIVE game (the state with the most in the row): title
            // ~105 + "Live" chip ~46 + the two-segment picker ~125 + countdown ring
            // 20 + fullscreen button 24 + ~40 of HStack gaps = ~360pt, against
            // 361pt of usable width on an iPhone 16 and 343pt on an SE. One point
            // of headroom on the common phone and 17pt of overflow on the small
            // one — so SwiftUI resolved it the only way it can in a fixed HStack,
            // by compressing and truncating the title.
            //
            // #1772 is what makes this urgent rather than cosmetic: Dynamic Type
            // now actually scales this text, so every step above the default size
            // pushes a row that had one point of slack further into truncation.
            //
            // `ViewThatFits` picks the single row when it genuinely fits and drops
            // the picker to its own line when it does not. Nothing is hidden and
            // nothing is truncated at any type size — the row reflows, which is
            // what the fixed HStack could not do.
            ViewThatFits(in: .horizontal) {
                HStack {
                    chartTitleAndStatus
                    Spacer()
                    if showPicker { timeRangePicker }
                    chartHeaderTrailingControls
                }
                VStack(alignment: .leading, spacing: 6) {
                    HStack {
                        chartTitleAndStatus
                        Spacer()
                        chartHeaderTrailingControls
                    }
                    if showPicker {
                        HStack {
                            timeRangePicker
                            Spacer()
                        }
                    }
                }
            }

            if vm.loading {
                ProgressView()
                    .frame(height: chartHeight)
                if expectsThreeLineLegendWhileLoading {
                    // #14341 — reserve the 3-way soccer legend slot while history loads so
                    // controls below the chart hold still when the 3-line series lands.
                    SoccerThreeLineLegendView211A(
                        homeLabel: homeShort,
                        awayLabel: awayShort,
                        homeColor: teamColors?.home ?? .blue,
                        awayColor: teamColors?.away ?? .red,
                        rail: false
                    )
                    .hidden()
                    .accessibilityHidden(true)
                } else if expectsLegendWhileLoading {
                    // #14341 — reserve the closed "+ N sources" legend slot while history
                    // loads so controls below the chart hold still when history lands.
                    sourcesShowButton(count: 1, .constant(false))
                        .padding(.leading, chartTeamGutterWidth)
                        .padding(.top, 2)
                        .frame(maxWidth: .infinity, alignment: .leading)
                        .hidden()
                        .accessibilityHidden(true)
                }
            } else if let error = vm.error {
                Text(error)
                    .font(.caption)
                    .foregroundStyle(DS.textSecondaryReadable)
                    .frame(height: chartHeight)
            } else if let history = vm.history {
                let enrichedPoints = vm.enrichedChartPoints(liveFrames: liveFrames)
                let dataPoints = filterPoints()
                let periodMarkers = extractPeriodMarkers(filteredPoints: dataPoints)
                let checkpoints = checkpointMount(for: dataPoints)
                let moments = checkpoints?.moments(from: history.moments)
                    ?? Self.chartMoments(from: history.moments, points: dataPoints)
                let tennis = tennisSeries(enriched: enrichedPoints, checkpoints: checkpoints)
                // #11356 — one axis plan per chart: the gutter's poles and the
                // plot's window read the same answer.
                let axis = axisPlan9483(dataPoints: dataPoints, checkpoints: checkpoints,
                                        sourcesOpen: inlineSourcesOpen)
                let soccerThreeLine = soccerThreeLineSeries(from: history)
                // #3278 — "drawable", not "non-empty". See `hasDrawableLine`: one
                // snapshot in the window rendered the whole frame around no line.
                if soccerThreeLine == nil && !Self.chartIsDrawable(dataPoints, mount: checkpoints) {
                    Text(Self.emptyChartMessage(
                        range: drawnRange,
                        hasAnyPointInRange: !dataPoints.isEmpty,
                        allIsDrawable: Self.hasDrawableLine(in: enrichedPoints),
                        status: status,
                        endedWithoutResult: isEndedNoResult
                    ))
                        .font(.caption)
                        .multilineTextAlignment(.center)
                        .foregroundStyle(DS.textSecondaryReadable)
                        .frame(maxWidth: .infinity)
                        .frame(height: chartHeight)
                    // #12554 / #14341 — reserve the expected legend slot while waiting
                    // for a second reading so "not enough to draw" holds the same height
                    // as both the loading state and the drawable chart that replaces it.
                    if expectsThreeLineLegendWhileLoading {
                        SoccerThreeLineLegendView211A(
                            homeLabel: homeShort,
                            awayLabel: awayShort,
                            homeColor: teamColors?.home ?? .blue,
                            awayColor: teamColors?.away ?? .red,
                            rail: false
                        )
                        .hidden()
                        .accessibilityHidden(true)
                    } else if holdFullSeatWhenEmpty && expectsLegendWhileLoading && noReadings {
                        sourcesShowButton(count: 1, .constant(false))
                            .padding(.leading, chartTeamGutterWidth)
                            .padding(.top, 2)
                            .frame(maxWidth: .infinity, alignment: .leading)
                            .hidden()
                            .accessibilityHidden(true)
                    } else {
                        legendView(dataPoints: enrichedPoints, sources: history.winProbSources ?? [:],
                                   sourcesOpen: .constant(false), rail: false,
                                   soccerThreeLine: nil)
                            .hidden()
                            .accessibilityHidden(true)
                    }
                } else {
                    // #9517 — no readout row here at rest: the hero above says it.
                    // Chart with vertical team labels alongside Y-axis
                    HStack(spacing: 0) {
                        // Vertical team labels on left (#2903 — the run is stated so
                        // a long name truncates instead of clipping, and the gutter
                        // reserves the rotated footprint instead of overdrawing the
                        // section heading beside it).
                        VStack {
                            let run = ChartGutter.run(chartHeight: chartHeight, verticalPadding: 8)
                            let gutterFont = axisFontSize
                            let gutter = gutterLabels(run: run, fontSize: gutterFont)
                            // Home team (top). #11356 — each pole is a DIRECTION:
                            // its arrow says which way the line moves for that
                            // side, and its spoken sentence names the reading at
                            // that edge of the window actually drawn.
                            ChartGutterLabel(run: run) {
                                HStack(spacing: 3) {
                                    if differentiateWithoutColor {
                                        DifferentiateWithoutColorSupport.RoleShapeMark(
                                            role: .home,
                                            color: teamColors?.home ?? .blue,
                                            size: max(6, gutterFont * 0.6)
                                        )
                                    }
                                    if let url = ChartGutterCrest.resolvedURL(
                                        servedURL: homeTeamLogo, teamName: homeTeamName, sportKey: sportKey) {
                                        ChartGutterCrest(url: url)
                                    }
                                    Text(gutter.home.uppercased())
                                        .font(.system(size: gutterFont, weight: .bold))
                                        .foregroundStyle(teamColors?.home ?? .blue)
                                        .lineLimit(1)
                                    ChartGutterDirection9483(rising: true, size: gutterFont,
                                                             color: teamColors?.home ?? .blue)
                                }
                            }
                            .opacity(soccerThreeLine == nil ? 1 : 0)
                            .accessibilityElement(children: .ignore)
                            .accessibilityLabel(axis.homePoleSentence(homeName: homeShort, awayName: awayShort))
                            Spacer()
                            // Away team (bottom) — only on a qualified two-outcome
                            // question (#10318): on a draw-priced one the bottom is
                            // "the home side does not win", never the away side.
                            if axis.sides == .homeAndAway {
                                ChartGutterLabel(run: run) {
                                    HStack(spacing: 3) {
                                        ChartGutterDirection9483(rising: false, size: gutterFont,
                                                                 color: teamColors?.away ?? .red)
                                        if differentiateWithoutColor {
                                            DifferentiateWithoutColorSupport.RoleShapeMark(
                                                role: .away,
                                                color: teamColors?.away ?? .red,
                                                size: max(6, gutterFont * 0.6)
                                            )
                                        }
                                        if let url = ChartGutterCrest.resolvedURL(
                                            servedURL: awayTeamLogo, teamName: awayTeamName, sportKey: sportKey) {
                                            ChartGutterCrest(url: url)
                                        }
                                        Text(gutter.away.uppercased())
                                            .font(.system(size: gutterFont, weight: .bold))
                                            .foregroundStyle(teamColors?.away ?? .red)
                                            .lineLimit(1)
                                    }
                                }
                                .accessibilityElement(children: .ignore)
                                .accessibilityLabel(axis.awayPoleSentence(homeName: homeShort, awayName: awayShort))
                            }
                        }
                        .frame(width: chartTeamGutterWidth)
                        .padding(.vertical, 8)

                        chartView(dataPoints: dataPoints, sources: history.winProbSources ?? [:],
                                  periodMarkers: periodMarkers, moments: moments,
                                  checkpoints: checkpoints, axis: axis,
                                  plotWidth: $inlinePlotWidth, sharesPageAxis: true,
                                  pageGaveCard: readout != nil,
                                  floatingCard: Self.inlineScrubCard(
                                    page: readout, homeTeam: homeTeamName, awayTeam: awayTeamName,
                                    colors: teamColors, homeLogo: homeTeamLogo, awayLogo: awayTeamLogo,
                                    finished: EventState.isFinished(status)),
                                  tennis: tennis,
                                  soccerThreeLine: soccerThreeLine)
                    }
                    .frame(height: chartHeight)
                    // #10876 — the explore-the-chart tip, inline chart only.
                    .exploreChartTip10876(eventId: eventId, touchSurfaceInstalled: scrubSurfaces, dataPoints: dataPoints)

                    // UX-P090 — the legend hung off the card's left edge while the
                    // thing it describes started 24pt further in, behind the
                    // rotated team gutter. Two rows that belong to one chart, on
                    // two different left margins. Indenting by the SAME gutter
                    // width the chart row uses puts the legend under the plot area
                    // it labels; the 2pt lifts it off the x-axis tick labels, which
                    // sit flush against the bottom of the chart's own frame.
                    legendView(dataPoints: dataPoints, sources: history.winProbSources ?? [:],
                               sourcesOpen: $inlineSourcesOpen, rail: false,
                               soccerThreeLine: soccerThreeLine)

                    // Indented onto the SAME left margin as the plot area and the
                    // legend, for the reason UX-P090 gives above: three rows that
                    // belong to one chart do not get three different margins.
                    momentCaption(moments)
                        .padding(.leading, chartTeamGutterWidth)
                        .padding(.top, 2)
                        .frame(maxWidth: .infinity, alignment: .leading)

                    // #9483 tennis — the held reading, below the plot so its
                    // arrival on a lifted finger never moves the chart (#925).
                    if let tennis {
                        tennisPanel(tennis, expanded: false)
                            .padding(.leading, chartTeamGutterWidth)
                            .padding(.top, 6)
                    }
                }
            }
        }
    }

    // MARK: - Gutter Crest (#3988 → #4117)

    // The crest and the ladder call that picks it now live on `ChartGutterCrest`
    // in `ChartGutterLabel.swift`, beside the label they sit next to. #3988 fixed
    // this gutter and by doing so made the Score Differential gutter 200pt below
    // it the next private rung — #4117 — so the shared thing is a shared thing.
    // The measurement that justified the ladder call is on `resolvedURL` there.

    // MARK: - Fullscreen Chart

    private var fullscreenChart: some View {
        NavigationView {
            Group {
                if let history = vm.history {
                    let enrichedPoints = vm.enrichedChartPoints(liveFrames: liveFrames)
                    let dataPoints = filterPoints()
                    let periodMarkers = extractPeriodMarkers(filteredPoints: dataPoints)
                    // #4974 — the same mount as the inline chart, so the two
                    // cannot disagree about what was recorded.
                    let checkpoints = checkpointMount(for: dataPoints)
                    let moments = checkpoints?.moments(from: history.moments)
                        ?? Self.chartMoments(from: history.moments, points: dataPoints)
                    let tennis = tennisSeries(enriched: enrichedPoints, checkpoints: checkpoints)
                    // #11356 — the cover's own Sources choice, one plan for its
                    // gutter and plot as inline.
                    let axis = axisPlan9483(dataPoints: dataPoints, checkpoints: checkpoints,
                                            sourcesOpen: fullscreenSourcesOpen)
                    let soccerThreeLine = soccerThreeLineSeries(from: history)
                    // #3278 — the same drawability test the inline chart uses. This
                    // branch used to render literally nothing (a blank sheet under a
                    // nav bar) when there were no points, and the full frame around
                    // no line when there was one. Both now say what is true, and the
                    // picker stays so "All" is reachable from here too.
                    if soccerThreeLine == nil && !Self.chartIsDrawable(dataPoints, mount: checkpoints) {
                        VStack(spacing: 12) {
                            if showPicker {
                                HStack {
                                    Spacer()
                                    timeRangePicker
                                    Spacer()
                                }
                            }
                            Text(Self.emptyChartMessage(
                                range: drawnRange,
                                hasAnyPointInRange: !dataPoints.isEmpty,
                                allIsDrawable: Self.hasDrawableLine(in: enrichedPoints),
                                status: status,
                                endedWithoutResult: isEndedNoResult
                            ))
                                .font(.callout)
                                .multilineTextAlignment(.center)
                                .foregroundStyle(DS.textSecondaryReadable)
                            Spacer()
                        }
                        .padding()
                    } else {
                        // #10796 — nil everywhere but enlarged finished tennis,
                        // where the plot keeps this height and the cover scrolls.
                        let enlargedPlotFloor = Self.fullscreenEnlargedPlotFloor(
                            tennisReading: tennis != nil, finished: EventState.isFinished(status),
                            textSize: dynamicTypeSize, inlinePlotHeight: chartHeight)
                        VStack(spacing: 8) {
                            if showPicker {
                                HStack {
                                    Spacer()
                                    timeRangePicker
                                    Spacer()
                                }
                            }
                            // #925 — fullscreen covers the page, and the page
                            // was the only place a scrub could be read.
                            // #9185 — and the only place a NUMBER could be read:
                            // the page hands a readout over only once the game
                            // has a scoring play, so a 0–0 game opened fullscreen
                            // printed no probability at all (Patriots at Jaguars,
                            // 14782706, NE 42% → 39% in the first quarter).
                            // #9483 tennis — the held reading above its dated
                            // baseline, in the card's place; opening holds the
                            // reading shown, so the return finds the same one.
                            // #10796 — enlarged, it follows the plot instead.
                            if let tennis {
                                if enlargedPlotFloor == nil {
                                    TennisScrubbedReadingPanel9483(selection: selection,
                                                                   panel: tennisPanel(tennis, expanded: true))
                                }
                            } else if let card = Self.fullscreenReadout(
                                page: readout, homeTeam: homeTeamName, awayTeam: awayTeamName,
                                colors: teamColors, homeLogo: homeTeamLogo, awayLogo: awayTeamLogo) {
                                OddsChartSelectionReadout(selection: selection,
                                                          readout: card.finished(EventState.isFinished(status)),
                                                          dataPoints: dataPoints,
                                                          sportKey: sportKey, pageGaveCard: readout != nil)
                                    .publicationCheckpoints(checkpoints)
                                    .readingPhases(readoutContext(dataPoints: dataPoints, checkpoints: checkpoints,
                                                                  pageGaveCard: readout != nil))
                            }
                            HStack(spacing: 0) {
                                // #2903 — fullscreen has no fixed chart height, so the
                                // run is measured rather than assumed.
                                GeometryReader { geo in
                                    let run = ChartGutter.run(chartHeight: geo.size.height, verticalPadding: 0)
                                    let gutterFont = axisFontSize
                                    let gutter = gutterLabels(run: run, fontSize: gutterFont)
                                    VStack {
                                        // #4117 — the same crest as the inline gutter.
                                        // #3988 fixed the chart above and left its own
                                        // fullscreen twin bare 120 lines below it, which
                                        // is the whole reason the crest is now shared
                                        // rather than written per call site.
                                        // #11356 — the same poles as the inline gutter.
                                        ChartGutterLabel(run: run) {
                                            HStack(spacing: 3) {
                                                if differentiateWithoutColor {
                                                    DifferentiateWithoutColorSupport.RoleShapeMark(
                                                        role: .home,
                                                        color: teamColors?.home ?? .blue,
                                                        size: max(6, gutterFont * 0.6)
                                                    )
                                                }
                                                if let url = ChartGutterCrest.resolvedURL(
                                                    servedURL: homeTeamLogo, teamName: homeTeamName, sportKey: sportKey) {
                                                    ChartGutterCrest(url: url)
                                                }
                                                Text(gutter.home.uppercased())
                                                    .font(.system(size: gutterFont, weight: .bold))
                                                    .foregroundStyle(teamColors?.home ?? .blue)
                                                    .lineLimit(1)
                                                ChartGutterDirection9483(rising: true, size: gutterFont,
                                                                         color: teamColors?.home ?? .blue)
                                            }
                                        }
                                        .opacity(soccerThreeLine == nil ? 1 : 0)
                                        .accessibilityElement(children: .ignore)
                                        .accessibilityLabel(axis.homePoleSentence(homeName: homeShort, awayName: awayShort))
                                        Spacer()
                                        if axis.sides == .homeAndAway {
                                            ChartGutterLabel(run: run) {
                                                HStack(spacing: 3) {
                                                    ChartGutterDirection9483(rising: false, size: gutterFont,
                                                                             color: teamColors?.away ?? .red)
                                                    if differentiateWithoutColor {
                                                        DifferentiateWithoutColorSupport.RoleShapeMark(
                                                            role: .away,
                                                            color: teamColors?.away ?? .red,
                                                            size: max(6, gutterFont * 0.6)
                                                        )
                                                    }
                                                    if let url = ChartGutterCrest.resolvedURL(
                                                        servedURL: awayTeamLogo, teamName: awayTeamName, sportKey: sportKey) {
                                                        ChartGutterCrest(url: url)
                                                    }
                                                    Text(gutter.away.uppercased())
                                                        .font(.system(size: gutterFont, weight: .bold))
                                                        .foregroundStyle(teamColors?.away ?? .red)
                                                        .lineLimit(1)
                                                }
                                            }
                                            .accessibilityElement(children: .ignore)
                                            .accessibilityLabel(axis.awayPoleSentence(homeName: homeShort, awayName: awayShort))
                                        }
                                    }
                                }
                                .frame(width: chartTeamGutterWidth)
                                .padding(.vertical, 12)

                                chartView(dataPoints: dataPoints, sources: history.winProbSources ?? [:],
                                          periodMarkers: periodMarkers, moments: moments,
                                          checkpoints: checkpoints, axis: axis,
                                          plotWidth: $fullscreenPlotWidth, sharesPageAxis: false,
                                          pageGaveCard: readout != nil, tennis: tennis,
                                          soccerThreeLine: soccerThreeLine)
                            }
                            // #10796 — nil leaves the row as flexible as it was.
                            .frame(height: enlargedPlotFloor)
                            legendView(dataPoints: dataPoints, sources: history.winProbSources ?? [:],
                                       sourcesOpen: $fullscreenSourcesOpen, rail: true,
                                       soccerThreeLine: soccerThreeLine)
                            momentCaption(moments)
                            if enlargedPlotFloor != nil, let tennis {
                                TennisScrubbedReadingPanel9483(selection: selection,
                                                               panel: tennisPanel(tennis, expanded: true))
                            }
                        }
                        .padding()
                        // #10796 — the scrub surface already holds an enclosing
                        // scroll view still while a press owns the touch.
                        .modifier(FullscreenOverflowScroll10796(scrolls: enlargedPlotFloor != nil))
                    }
                }
            }
            // #9274 — status is text, not a navigation action. A toolbar slot
            // compresses its words into a glass circle on iOS. Reserve readable
            // content space below navigation without covering the chart/readout.
            .safeAreaInset(edge: .top, spacing: 0) {
                if EventPriceStreaming.isEligible(status) && liveUpdateStatus != .hidden {
                    LiveUpdateStatusView(status: liveUpdateStatus)
                        .frame(maxWidth: .infinity, alignment: .leading)
                        .padding(.horizontal)
                        .padding(.vertical, 8)
                }
            }
            .navigationTitle("Win Probability")
            #if os(iOS)
            .navigationBarTitleDisplayMode(.inline)
            #endif
            .toolbar {
                // #9483 tennis (Design C3) — the match and its result stay in
                // view full size, in the bar's own space, not a card that
                // takes the chart's.
                if TennisChartReading9483.applies(sportKey: sportKey) {
                    ToolbarItem(placement: .principal) { tennisHeader }
                }
                // #9185 — a word, not a grey `xmark` in a glass circle: Alex
                // read that circle as a control that did nothing.
                ToolbarItem(placement: .confirmationAction) {
                    Button("Done") { isFullscreen = false }
                        .accessibilityHint("Closes the fullscreen chart")
                }
            }
        }
    }

    /// #9185 — the fullscreen chart's readout, which always exists when both
    /// teams are named and always prints both sides' chances. The page's card
    /// is used when it gave one (it carries the page's logos and last point);
    /// otherwise the chart builds the same card from what it already holds.
    static func fullscreenReadout(
        page: GamePlayCardView?,
        homeTeam: String?,
        awayTeam: String?,
        colors: (away: Color, home: Color)?,
        homeLogo: String?,
        awayLogo: String?
    ) -> GamePlayCardView? {
        if let page { return page.pinningProbabilities() }
        guard let homeTeam, let awayTeam else { return nil }
        return GamePlayCardView(
            homeTeam: homeTeam,
            awayTeam: awayTeam,
            homeTeamColor: colors?.home ?? .blue,
            awayTeamColor: colors?.away ?? .red,
            homeTeamLogo: homeLogo,
            awayTeamLogo: awayLogo,
            lastPoint: nil
        ).pinningProbabilities()
    }

    /// #8651 — the inline chart's scrub tooltip: the fullscreen chart's card,
    /// floating. #9517 — the page's card too, when it gave one: that card no
    /// longer rests above the plot, so this is the only place a scrub reads.
    static func inlineScrubCard(
        page: GamePlayCardView?,
        homeTeam: String?,
        awayTeam: String?,
        colors: (away: Color, home: Color)?,
        homeLogo: String?,
        awayLogo: String?,
        finished: Bool
    ) -> GamePlayCardView? {
        fullscreenReadout(page: page, homeTeam: homeTeam, awayTeam: awayTeam, colors: colors,
                          homeLogo: homeLogo, awayLogo: awayLogo)?.finished(finished).floating()
    }

    // MARK: - Time Range Picker

    // UX-P090 — extracted so the one-row and two-row header arms of `ViewThatFits`
    // are the SAME views in a different arrangement. Inlining them twice is how the
    // two arms drift, and a drift here is invisible: only one arm renders at a time,
    // on a screen size the author may not be testing.
    @ViewBuilder
    private var chartTitleAndStatus: some View {
        Text("Win Probability")
            .font(.subheadline)
            .fontWeight(.semibold)
            .foregroundStyle(.primary)
            .lineLimit(1)
            .minimumScaleFactor(0.55)
            .allowsTightening(true)
            // The title is the one thing in this row that must never be clipped;
            // the picker and controls are all fixed-size, so without this SwiftUI
            // takes the space out of the only flexible child.
            .fixedSize(horizontal: false, vertical: true)
            .layoutPriority(1)
        // #8320 — no "● Live" here: the hero's inning chip already says the
        // game is on and the toolbar says how the number arrives. A third green
        // dot two inches below them was the "clowny" Alex shook the phone at.
        // #9483 v476 phone fit — nor "● Final", for the same reason: the hero's
        // FINAL chip says it, and the second saying pushed the All / Since Start
        // picker onto a row of its own, taking the chart's key under the tab bar
        // on a 375pt phone.
    }

    @ViewBuilder
    private var chartHeaderTrailingControls: some View {
        // #8320 — the refresh status lives once, in the page toolbar.
        Button {
            fullscreenSourcesOpen = inlineSourcesOpen
            isFullscreen = true
        } label: {
            Image(systemName: "arrow.up.left.and.arrow.down.right")
                .font(.system(size: expandGlyphSize12312))
                .foregroundStyle(DS.textSecondaryReadable)
                // #9483 R4 — the whole 44pt square is the target (it was the
                // 12pt glyph plus 6pt padding, 26×25), inside the header row.
                .frame(minWidth: 44, minHeight: 44)
                .contentShape(Rectangle())
        }
    }

    static func selectedRangeLabelInk(isDark: Bool) -> Color {
        isDark ? Color(hex: "#93C5FD") : DS.blueReadable
    }

    private var timeRangePicker: some View {
        let pill = HStack(spacing: 0) {
            ForEach(OddsTimeRange.allCases) { range in
                Button {
                    selectedRange = range
                    AnalyticsService.trackChartTimeRange(eventId: eventId, range: range.label)
                } label: {
                    Text(range.label)
                        .font(.caption2)
                        .fontWeight(selectedRange == range ? .semibold : .regular)
                        .lineLimit(1)
                        .fixedSize(horizontal: dynamicTypeSize.isAccessibilitySize, vertical: false)
                        .padding(.horizontal, 12)
                        .padding(.vertical, 6)
                        // #12364 / #12317 — both chips read at >= 4.5:1 across Light and Dark surfaces.
                        .background(selectedRange == range ? DS.blueReadable.opacity(0.15) : Color.clear)
                        .foregroundStyle(
                            selectedRange == range
                                ? Self.selectedRangeLabelInk(isDark: colorScheme == .dark)
                                : DS.textSecondaryReadable
                        )
                }
            }
        }
        // #12364 — a light fill, not a hairline: Apple's audit read the
        // hairline beside an 11 pt label as the label's colour.
        .background(DS.trackBg)
        .clipShape(Capsule())

        return Group {
            if dynamicTypeSize.isAccessibilitySize {
                ScrollView(.horizontal, showsIndicators: false) {
                    pill
                }
            } else {
                pill
            }
        }
    }

    // MARK: - Data Filtering

    /// When "Since Start" is selected, only show data from game start onward.
    /// Uses a "smart start" approach: if there's a gap >30 min between
    /// commence_time and the first data point, start from the first data point
    /// instead — prevents empty chart space from schedule delays.
    private var gameEndDate: Date? {
        Self.gameEndDate(status: status, history: vm.history)
    }

    /// Where a finished game's drawn line is clipped. Static (#8652) so the
    /// resting readout's specimen test clips the payload the way the chart does.
    static func gameEndDate(status: String?, history: EventHistoryResponse?) -> Date? {
        guard EventState.isFinished(status) else { return nil }
        // Prefer actual game data endpoints (ESPN, stat_model) over completedAt
        // (completedAt is a backend processing timestamp, often 30-45 min after game end)
        var candidates: [Date] = []
        if let espn = history?.espnHistory, let last = espn.last, let d = last.timestamp.asDate {
            candidates.append(d)
        }
        if let wp = history?.winProbHistory {
            for (source, points) in wp where source == "espn" || source == "stat_model" || source == "mlb" || source == "fangraphs" {
                if let last = points.last, let d = last.timestamp.asDate {
                    candidates.append(d)
                }
            }
        }
        if let latest = candidates.max() {
            return latest.addingTimeInterval(120)
        }
        // Fallback to completedAt only if no game-end data
        if let ca = history?.completedAt, let d = ca.asDate {
            return d
        }
        return nil
    }

    /// Everything that cuts the drawn points out of the enriched ones — the
    /// whole input of `drawnPoints` besides the points, so the view model's
    /// memo of them (#10090) is keyed on exactly what the cut reads.
    struct DrawnWindow: Equatable {
        /// A finished game's clip (`gameEndDate`); nil while it is not finished.
        let finishedEnd: Date?
        let forcedDomain: ClosedRange<Date>?
        let legacyDataDomain: ClosedRange<Date>?
        /// The Since Start cut, or nil for none; read only once the game has
        /// started (`started`).
        let started: Bool
        let range: OddsTimeRange
        let sinceStart: Date?
    }

    private var drawnWindow: DrawnWindow {
        Self.drawnWindow(status: status, commenceTime: commenceTime, history: vm.history,
                         forcedDomain: forcedDomain, legacyDataDomain: legacyDataDomain,
                         selectedRange: selectedRange,
                         playStart: { vm.observedPlayStart(scheduled: $0, sportKey: sportKey) })
    }

    /// The chart's window from what it is handed: `isGameStarted`,
    /// `drawnRange`, `sinceStartDate` and `gameEndDate` over these inputs.
    /// `playStart` is `ObservedPlayStart.cut` for a scheduled start. Static
    /// (#10090) so the page's timing seam cuts its points exactly as this
    /// chart does (`EventDetailViewModel.timingPresented`).
    static func drawnWindow(status: String?, commenceTime: String?, history: EventHistoryResponse?,
                            forcedDomain: ClosedRange<Date>?, legacyDataDomain: ClosedRange<Date>?,
                            selectedRange: OddsTimeRange, playStart: (Date) -> Date?) -> DrawnWindow {
        let started = gameHasStarted(
            status: status,
            commenceTime: commenceTime?.asDate,
            commenceTimeIsKickoff: history?.commenceTimeIsKickoff,
            history: history
        )
        let kickoff = sinceStartCut(commenceTime: commenceTime?.asDate,
                                    commenceTimeIsKickoff: history?.commenceTimeIsKickoff)
        return DrawnWindow(finishedEnd: EventState.isFinished(status) ? gameEndDate(status: status, history: history) : nil,
                           forcedDomain: forcedDomain, legacyDataDomain: legacyDataDomain,
                           started: started,
                           range: offersSinceStart(isGameStarted: started, kickoff: kickoff) ? selectedRange : .all,
                           sinceStart: started ? kickoff.map { playStart($0) ?? $0 } : nil)
    }

    /// The points this chart draws (`drawnWindow`), through the view model's memo.
    private func filterPoints() -> [ChartDataPoint] {
        vm.drawnPoints(liveFrames: liveFrames, window: drawnWindow)
    }

    static func drawnPoints(_ points: [ChartDataPoint], window: DrawnWindow) -> [ChartDataPoint] {
        var filtered = points

        // Always clip post-game data for completed games (prevents Kalshi/Polymarket drift toward 50%)
        if let endDate = window.finishedEnd {
            filtered = filtered.filter { $0.date <= endDate }
        }

        // #8481 — nothing is drawn outside the window the axis shows. The
        // chart's x-scale does not clip its marks, so All's pre-game points,
        // drawn against a window that opened at first pitch, ran out through the
        // y-axis to the screen edge on Alex's phone.
        if let forcedDomain = window.forcedDomain {
            filtered = filtered.filter { SharedChartWindow.contains($0.date, in: forcedDomain) }
        }

        // #4974 — and nothing past the page's original window. Stored
        // checkpoints widen the axis; a price stamped in that widened tail is
        // post-game drift the original window excluded, and every mark, moment
        // and readout below is chosen from these points. Applied on top of the
        // axis cut, never instead of it, and never to checkpoints
        // (`admitsPublicationCheckpoint`).
        if let legacyDataDomain = window.legacyDataDomain {
            filtered = filtered.filter { SharedChartWindow.contains($0.date, in: legacyDataDomain) }
        }

        guard window.started else { return filtered }
        return sinceStartWindow(filtered, range: window.range, kickoff: window.sinceStart)
    }

    /// #7878 D / #8215 — where "Since Start" may cut, or `nil` for nowhere.
    ///
    /// `commence_time_is_kickoff: false` means the stored start is Kalshi's
    /// expected EXPIRATION (Kalshi publishes no kick-off field), which for a
    /// tennis match is the far end of the contest. Cutting there does not trim
    /// the pre-match half, it removes the match: `/events/15317314` played in
    /// the 07:00Z hour against a stored 09:10Z, and the cut kept four points
    /// after the winner was decided. The web has honoured the flag since #8215
    /// (`OddsChart.tsx` `rangeStartTime`); this is the same rule.
    ///
    /// Only an explicit `false` vetoes. Absent (an older payload) keeps the
    /// scheduled start, exactly as before.
    static func sinceStartCut(commenceTime: Date?, commenceTimeIsKickoff: Bool?) -> Date? {
        guard commenceTimeIsKickoff != false else { return nil }
        return commenceTime
    }

    /// The All / Since Start choice exists only for a started game whose kickoff
    /// is at or before `now` and can be cut at. Before a game starts, "Since Start"
    /// is never offered.
    static func offersSinceStart(isGameStarted: Bool, kickoff: Date?, now: Date = Date()) -> Bool {
        guard isGameStarted, let kickoff else { return false }
        return kickoff <= now
    }

    /// True whenever the held history response omitted pre-window points
    /// (`pre_window_omitted == true`) AND the displayed chart needs `"all"` —
    /// either because the reader selected `"All"`, or because `"Since Start"` is not
    /// offered (e.g. a delayed-tip `status == "scheduled"` game past `commence_time`,
    /// where `showPicker == false` forces `drawnRange == .all`, #13683).
    static func needsFullHistoryUpgrade(
        status: String?,
        commenceTime: Date?,
        history: EventHistoryResponse?,
        selectedRange: OddsTimeRange,
        now: Date = Date()
    ) -> Bool {
        guard history?.preWindowOmitted == true else { return false }
        let started = gameHasStarted(
            status: status,
            commenceTime: commenceTime,
            commenceTimeIsKickoff: history?.commenceTimeIsKickoff,
            history: history,
            now: now
        )
        let kickoff = sinceStartCut(
            commenceTime: commenceTime,
            commenceTimeIsKickoff: history?.commenceTimeIsKickoff
        )
        if !offersSinceStart(isGameStarted: started, kickoff: kickoff, now: now) {
            return true
        }
        return selectedRange == .all
    }

    /// The Since Start window over already-clipped points.
    ///
    /// "Smart start": if there's a gap >30 min between the kick-off and the
    /// first point after it, start from that first point instead — prevents
    /// empty chart space from schedule delays.
    static func sinceStartWindow(_ points: [ChartDataPoint],
                                 range: OddsTimeRange,
                                 kickoff: Date?) -> [ChartDataPoint] {
        guard range == .sinceStart, let startDate = kickoff else { return points }
        let filtered = points.filter { $0.date >= startDate }

        guard let firstPoint = filtered.first else {
            return filtered
        }
        let gap = firstPoint.date.timeIntervalSince(startDate)
        if gap > 1800 {
            let adjustedStart = firstPoint.date.addingTimeInterval(-60)
            return filtered.filter { $0.date >= adjustedStart }
        }
        return filtered
    }

    // MARK: - Publication Checkpoints (#4974)

    /// This chart's checkpoint mount over the points it draws, or nil. The
    /// no-journey chart returns before reading anything else.
    private func checkpointMount(for dataPoints: [ChartDataPoint]) -> PublicationCheckpointMount4974? {
        guard publicationJourney != nil else { return nil }
        return Self.publicationCheckpointMount(
            journey: publicationJourney, eventId: eventId, status: status,
            points: dataPoints, gameStart: gameStartDate, forcedDomain: forcedDomain,
            sinceStart: isGameStarted && drawnRange == .sinceStart ? sinceStartDate : nil)
    }

    /// The mount under this chart's own admission (`admitsPublicationCheckpoint`):
    /// the forced window and the Since Start cut, which are what the reader sees
    /// and chose. It takes no game end on purpose; see that function.
    static func publicationCheckpointMount(
        journey: PublicationJourney4974.Journey?,
        eventId: Int,
        status: String?,
        points: [ChartDataPoint],
        gameStart: Date?,
        forcedDomain: ClosedRange<Date>?,
        sinceStart: Date?
    ) -> PublicationCheckpointMount4974? {
        publicationCheckpointMount(
            journey: journey, eventId: eventId, status: status, points: points, gameStart: gameStart,
            admits: { admitsPublicationCheckpoint($0, forcedDomain: forcedDomain, sinceStart: sinceStart) })
    }

    /// Whether `journey` is drawn on this chart: this event's, on a finished
    /// page, over a blend line among the points the chart draws. Anything else
    /// is nil, and the chart draws and scrubs exactly as it did without one.
    static func publicationCheckpointMount(
        journey: PublicationJourney4974.Journey?,
        eventId: Int,
        status: String?,
        points: [ChartDataPoint],
        gameStart: Date?,
        admits: (Date) -> Bool
    ) -> PublicationCheckpointMount4974? {
        guard let journey, mountsPublicationCheckpoints(journey: journey, eventId: eventId, status: status,
                                                        points: points)
        else { return nil }
        return PublicationCheckpointMount4974(journey: journey, points: points,
                                              gameStart: gameStart, admits: admits)
    }

    /// Whether `publicationCheckpointMount` mounts `journey` over `points`.
    /// #10090 — the timing seam asks it too: a mounted chart draws the
    /// mount's plan, so its line's end is not one of `points`.
    static func mountsPublicationCheckpoints(journey: PublicationJourney4974.Journey?, eventId: Int,
                                             status: String?, points: [ChartDataPoint]) -> Bool {
        guard let journey else { return false }
        return journey.eventId == eventId && EventState.isFinished(status)
            && points.contains(where: { $0.source == PublicationCheckpointMount4974.blendSource })
    }

    /// Whether a checkpoint at `date` lies in the window this chart shows — the
    /// forced window and the Since Start cut. One outside is neither drawn nor
    /// hit; the recorded window still cuts the line
    /// (`PublicationCheckpointMount4974.init`).
    ///
    /// NOT `filterPoints`' finished-game clip. That end is the last legacy
    /// ESPN/model reading + 120 s (or `completedAt`) — a clock of legacy
    /// history — while a checkpoint's `t` is when its row was inserted, before
    /// commit. A valid finished body can be stored after that legacy end, and
    /// clipping it there would hide every dot of it. Legacy points keep the clip.
    static func admitsPublicationCheckpoint(_ date: Date,
                                            forcedDomain: ClosedRange<Date>?,
                                            sinceStart: Date?) -> Bool {
        guard SharedChartWindow.contains(date, in: forcedDomain) else { return false }
        if let sinceStart, date < sinceStart { return false }
        return true
    }

    // MARK: - Period Markers

    /// Extract period boundary markers from ESPN history data.
    /// Uses a firstSeen dictionary to produce exactly one marker per unique
    /// normalized period label (e.g., Q1, Q2, Q3, Q4 for basketball).
    /// Matches the web's `derivePeriodBoundaries()` approach.
    ///
    /// **Every marker sits on a time the feed actually observed (#6718).** A
    /// period nobody saw begin is ABSENT from the chart; it is never drawn at
    /// the scheduled commence time. Alex, 2026-09-14: "align meaningful
    /// sport-specific state markers to evidenced times… scheduled kickoff/
    /// capture timestamps are not automatically actual start/finish."
    /// `ScoreDifferentialChartView` — the other half of the same event page —
    /// has always worked this way, using the scheduled start as a filter floor
    /// and never as a marker position.
    private func extractPeriodMarkers(filteredPoints: [ChartDataPoint]) -> [PeriodMarker] {
        // Dedup markers that are too close together, so the floating period chips
        // in `.chartOverlay` do not overlap each other.
        //
        // UX-P090 — THE OLD 3% WAS ARITHMETICALLY TOO SMALL TO DO ITS OWN JOB, and
        // that is measurable rather than aesthetic. The threshold is a fraction of
        // the chart's DURATION, and the x-axis is linear, so it is equally a
        // fraction of the chart's WIDTH. The plot area is about 345pt on an
        // iPhone 16 (393pt screen − 32pt card padding − 24pt rotated team gutter),
        // so 3% bought ~10pt of separation between two chips that are each ~28pt
        // wide (a 2-character label at size 10, plus 4pt horizontal padding each
        // side, centred by `.position`). Two chips 10pt apart on centre overlap by
        // roughly two thirds of their width. The comment claimed it "prevents
        // Q3/Q4 overlap"; it prevented the two markers from being drawn at
        // literally the same x, which is a different thing.
        //
        // The chip needs its own width in separation, so the floor is
        // chipWidth / plotWidth ≈ 28/337 ≈ 8.3%. Rounded UP to 9% to cover the
        // wider labels that actually exist — "OT2", and the two-digit innings that
        // #1831's 1…N ladder made reachable ("10", "11").
        //
        // WHAT THIS DOES NOT DROP, checked before changing it: real period
        // boundaries are far coarser than 9% of a game. Nine innings across a 3h
        // chart are ~20 min apart against a 16.2 min threshold; four NBA quarters
        // across 2.5h are ~35 min apart against 13.5 min. So every genuine period
        // still draws its chip — this removes collisions, not information. The
        // absolute floor stays at 3 minutes for very short domains, where the
        // percentage alone would go to zero.
        let chartDuration: TimeInterval
        if let first = filteredPoints.first?.date, let last = filteredPoints.last?.date {
            chartDuration = last.timeIntervalSince(first)
        } else {
            chartDuration = 3600
        }
        let minSpacing = max(chartDuration * Self.periodChipMinSpacingFraction, 180)
        // #10090 — the payload's sightings once per payload, the spaced
        // markers once per spacing (`OddsChartViewModel.periodMarkers`).
        return vm.periodMarkers(sportKey: sportKey, minSpacing: minSpacing)
    }

    /// The payload's period boundaries, first sighting per label, in date
    /// order, with each one's provenance: everything `extractPeriodMarkers`
    /// reads from the payload. #10090 — pure, so the chart builds it once per
    /// payload instead of on every body.
    struct PeriodSightings {
        let sorted: [(label: String, date: Date)]
        let provenance: [String: PeriodProvenance]
    }

    static func periodSightings(_ history: EventHistoryResponse, sportKey: String?) -> PeriodSightings {
        var firstSeen: [(label: String, date: Date)] = []
        var seenLabels: Set<String> = []
        // #3348 — provenance per label, kept beside `firstSeen` rather than
        // widening the tuple every existing line reads.
        var provenance: [String: PeriodProvenance] = [:]

        // Try ESPN history first (has explicit period field)
        if let espnHistory = history.espnHistory, espnHistory.count >= 2 {
            let sorted = espnHistory
                .compactMap { point -> (period: String, date: Date)? in
                    guard let period = point.period, !period.isEmpty,
                          let date = point.timestamp.asDate else { return nil }
                    return (period, date)
                }
                .sorted { $0.date < $1.date }

            // The previous period-bearing observation in THIS series: the
            // period began after it (#3348 `notBefore`).
            var previous: Date?
            for point in sorted {
                let label = normalizePeriodLabel(point.period, sportKey: sportKey)
                guard !label.isEmpty else { continue }
                if !seenLabels.contains(label) {
                    seenLabels.insert(label)
                    firstSeen.append((label, point.date))
                    provenance[label] = PeriodProvenance(
                        source: PeriodProvenance.clientSourceEspnHistory,
                        precision: PeriodProvenance.clientPrecisionFirstSeen,
                        notBefore: previous)
                }
                previous = point.date
            }
        }

        // Supplement with win_prob_history game_state (stat_model, espn sources
        // have period/inning): each label ESPN did not already place goes at the
        // earliest time any source saw it — never whichever source a Dictionary
        // yields first, which moved chips between two opens of one game (#8509).
        for sighting in WinProbPeriodSightings.earliest(in: history.winProbHistory, sportKey: sportKey)
        where !seenLabels.contains(sighting.label) {
            seenLabels.insert(sighting.label)
            firstSeen.append((sighting.label, sighting.date))
            provenance[sighting.label] = PeriodProvenance(
                source: PeriodProvenance.clientSourceWinProbHistory,
                precision: PeriodProvenance.clientPrecisionFirstSeen,
                notBefore: sighting.notBefore)
        }

        // #3348 — the served `period_markers`, read for the first time.
        //
        // OBSERVED markers only. A period this client did not see in either
        // log above is added at the time the server's instrument saw it; a
        // period it did see keeps its own chip where it is and gains the
        // server's provenance (`precision`, `not_before`) — nothing already
        // drawn moves. ESTIMATED markers (`source: "estimated"`, arithmetic on
        // the scheduled start) are NOT admitted: this chart has never drawn a
        // period nobody observed (#6718), and the web labels them `~Q1` while
        // this side keeps them absent — both are "not presented as observed";
        // whether the phone should also draw the labelled estimate is a
        // product call, recorded as open in the #3348 delivery, not decided
        // here. Unknown stays unknown.
        //
        // ONE EVIDENCE TUPLE PER CHIP. `timestamp / source / precision /
        // notBefore` describe ONE observation; a chip this client placed from
        // its own first-seen row keeps its own tuple, and the server's
        // `precision` / `not_before` — which describe the server's timestamp,
        // not the client's — are never copied onto it (codex 2026-09-23: the
        // reviewed candidate transplanted server certainty onto a local marker
        // at a potentially different time). A served marker for a label already
        // drawn is therefore ignored entirely; the chip does not move and its
        // provenance does not change.
        //
        // `isObserved`, not `!isEstimated`: a marker with no `source` is
        // unknown, and unknown is not admitted as observed.
        let servedMarkers = servedPeriodMarkers(from: history.periodMarkers, sportKey: sportKey)
        admitServedMarkers(servedMarkers, firstSeen: &firstSeen, seenLabels: &seenLabels, provenance: &provenance)

        // #6718 — NOTHING IS INSERTED HERE, AND THAT IS THE FIX.
        //
        // This is where a first-period marker used to be invented: if the feed
        // opened in Q2, a "Q1" was inferred from the labels present and placed
        // at `gameStartDate` — which is `commenceTime`, the SCHEDULED kickoff.
        // Two separate claims, both unevidenced: that the period happened at
        // all, and that it began when the fixture was listed to begin. A game
        // that starts late (weather, a preceding fixture, a broadcast window)
        // got a labelled boundary minutes or hours from anything observed, and
        // the chart read as though we had watched it.
        //
        // The server now states this rule on its own side: as of #6718 a
        // `boundary_observed` marker always carries a `not_before` lower bound,
        // and a transition the feed never bracketed is omitted rather than
        // pinned to kickoff. Absent beats invented on both sides of the wire.
        //
        // Do not reinstate this from the served `period_markers` either without
        // reading `not_before` — the app does not decode that payload yet, and
        // a marker is only as good as the bound it ships with.

        // Halftime inferred from a pause — gated on the sport actually playing
        // halves (#3317). The rule, why the previous `firstSeen.isEmpty` guard
        // was only half of one, and the production measurement that condemned
        // it, are all in `HalvesFromGap`; this is only the call.
        if firstSeen.isEmpty, !seenLabels.contains("HT") {
            let inferred = HalvesFromGap.markers(
                sportKey: sportKey,
                espnDates: (history.espnHistory ?? []).compactMap { $0.timestamp.asDate }
            )
            if !inferred.isEmpty {
                firstSeen = inferred
                seenLabels = Set(inferred.map(\.label))
            }
        }

        return PeriodSightings(sorted: firstSeen.sorted { $0.date < $1.date }, provenance: provenance)
    }

    /// `sightings` spaced at least `minSpacing` apart (see `extractPeriodMarkers`).
    fileprivate static func periodMarkers(_ sightings: PeriodSightings, minSpacing: TimeInterval) -> [PeriodMarker] {
        let sorted = sightings.sorted
        let provenance = sightings.provenance

        var deduped: [(label: String, date: Date)] = []
        for item in sorted {
            if let last = deduped.last {
                if item.date.timeIntervalSince(last.date) < minSpacing {
                    // Replace previous with this one (keep later/more informative label)
                    deduped[deduped.count - 1] = item
                    continue
                }
            }
            deduped.append(item)
        }

        return deduped
            .enumerated()
            .map { PeriodMarker(date: $1.date, label: $1.label, isGameStart: false,
                                provenance: provenance[$1.label]) }
    }

    /// #3348 — the admission rule for served markers, pure so it is testable
    /// without a view: only an OBSERVED marker is admitted, only for a label
    /// nothing has drawn yet, and it arrives with its own evidence tuple. A
    /// label already drawn is skipped whole — its chip does not move and its
    /// provenance is not rewritten with the server's.
    static func admitServedMarkers(
        _ served: [ServedPeriodBoundary],
        firstSeen: inout [(label: String, date: Date)],
        seenLabels: inout Set<String>,
        provenance: inout [String: PeriodProvenance]
    ) {
        for marker in served where marker.isObserved {
            guard !seenLabels.contains(marker.label) else { continue }
            seenLabels.insert(marker.label)
            firstSeen.append((marker.label, marker.date))
            provenance[marker.label] = marker.provenance
        }
    }

    /// #3348 — the served `period_markers` this client can read, in date order.
    ///
    /// Pure and internal so the decode path is testable without a view. Drops a
    /// marker with no parseable timestamp or no period label this chart can
    /// print; keeps estimated AND unknown-source markers, FLAGGED, so the
    /// caller decides — the caller above admits only `isObserved`. `source` is
    /// carried verbatim; an unknown word names an instrument this client has
    /// not heard of and still counts as observed, while a MISSING source does
    /// not.
    static func servedPeriodMarkers(from markers: [PeriodMarkerPayload]?, sportKey: String?) -> [ServedPeriodBoundary] {
        guard let markers, !markers.isEmpty else { return [] }
        return markers
            .compactMap { m -> ServedPeriodBoundary? in
                guard let raw = m.timestamp, let date = raw.asDate,
                      let period = m.period, !period.isEmpty else { return nil }
                let label = PeriodLabel.normalize(period, sport: sportKey)
                guard !label.isEmpty else { return nil }
                return ServedPeriodBoundary(
                    label: label,
                    date: date,
                    isEstimated: m.isEstimated,
                    isObserved: m.isObserved,
                    provenance: PeriodProvenance(
                        source: m.source,
                        precision: m.precision,
                        notBefore: m.notBefore?.asDate))
            }
            .sorted { $0.date < $1.date }
    }

    // `inferFirstPeriodLabel(from:)` was removed with #6718. It answered "which
    // period is missing from the front of this list" so a marker could be
    // manufactured for it; nothing needs that question now that the answer is
    // never drawn. Its behaviour is pinned as a control in
    // `AChartMarkerSitsOnAnObservedTime6718Tests` so the defect stays provable.

    // MARK: - Chart

    // MARK: - Chart Content Builder (extracted to reduce type-checker load)

    private func soccerThreeLineSeries(from history: EventHistoryResponse) -> SoccerThreeLineChart211A.Series? {
        let shortPair = TeamShortName.shortPair(
            away: awayTeamName ?? awayShort,
            home: homeTeamName ?? homeShort,
            sportKey: sportKey
        )
        return SoccerThreeLineChart211A.build(
            history: history,
            sportKey: sportKey,
            status: status,
            commenceTime: commenceTime,
            selectedRange: drawnRange,
            homeLabel: shortPair.home,
            awayLabel: shortPair.away,
            homeCode: homeShort,
            awayCode: awayShort
        )
    }

    @ChartContentBuilder
    private func chartContent(
        dataPoints: [ChartDataPoint],
        sources: [String: WinProbSourceInfo],
        visibleMarkers: [PeriodMarker],
        moments: [ChartMoment],
        liveSplit: LiveEdgeSplit? = nil,
        checkpoints: PublicationCheckpointMount4974? = nil,
        axis: AxisPlan9483,
        soccerThreeLine: SoccerThreeLineChart211A.Series? = nil
    ) -> some ChartContent {
        let _ = vm.onPlotBuild?()
        // 50% reference line (single 0–100 axis: even is 0.5) — only where the
        // focused window reaches it (#11356). Outside it there is no even line
        // to draw, and the plot is clipped to its window.
        if axis.window.domain.contains(0.5) {
            RuleMark(y: .value("Even", 0.5))
                .lineStyle(StrokeStyle(lineWidth: 0.5, dash: [4, 4]))
                .foregroundStyle(.gray.opacity(0.4))
        }

        // #11356 — Sources' lines first, so the primary line is drawn OVER
        // them: open adds context, it never buries the line being followed.
        // Empty while Sources is closed, and always empty without a blend
        // (every line is then already drawn, see `revealableSources9483`).
        if soccerThreeLine == nil {
            ForEach(axis.revealed, id: \.self) { source in
                sourceLines(source, points: dataPoints.filter { $0.source == source },
                            sources: sources, liveSplit: nil)
            }
        }

        // Ruling 211-A — soccer charts draw all three lines (Home, Draw in lighter grey,
        // Away) on 0 to 100 whenever genuine 3-way probabilities exist.
        if let soccerThreeLine {
            SoccerThreeLineChart211A.chartMarks(
                segments: soccerThreeLine.segments,
                homeColor: teamColors?.home ?? .blue,
                drawColor: HeadlineStyleTable199.drawInk,
                awayColor: teamColors?.away ?? .red,
                differentiateWithoutColor: differentiateWithoutColor
            )
        } else if let checkpoints {
            PublicationCheckpointLayer4974(
                plan: checkpoints.plan,
                color: colorForSource(PublicationCheckpointMount4974.blendSource, sources: sources),
                stroke: strokeStyleForSource(PublicationCheckpointMount4974.blendSource, sources: sources))
        } else {
            ForEach(Self.defaultVisibleSources(in: dataPoints), id: \.self) { source in
                sourceLines(source, points: dataPoints.filter { $0.source == source },
                            sources: sources, liveSplit: liveSplit)
            }
        }

        // Period markers — light vertical gridlines at inning/quarter boundaries
        ForEach(visibleMarkers) { marker in
            RuleMark(x: .value("Period", marker.date))
                .lineStyle(StrokeStyle(lineWidth: 0.5, dash: [3, 3]))
                .foregroundStyle(.secondary.opacity(0.25))
        }

        if soccerThreeLine == nil {
            ForEach(moments) { moment in
                PointMark(
                    x: .value("Moment", moment.date),
                    y: .value("Win probability", moment.probability)
                )
                .symbolSize(momentSymbolArea)
                .foregroundStyle(colorForSource(Self.primarySource(in: dataPoints), sources: sources))
                .annotation(position: .overlay, spacing: 0) {
                    Circle()
                        .stroke(Color.systemBackground, lineWidth: 1.5)
                        .frame(width: MomentMarkerGeometry.markerDiameterPoints,
                               height: MomentMarkerGeometry.markerDiameterPoints)
                }
                .accessibilityLabel(Text(moment.label))
            }
        }
    }

    /// One source's observed line, in its own colour and stroke: one series per
    /// RUN of observations, a lone observation as a dot. Shared by the default
    /// lines and Sources' lines, so a revealed line obeys the same no-invention
    /// rules as the primary one.
    @ChartContentBuilder
    private func sourceLines(_ source: String, points: [ChartDataPoint],
                             sources: [String: WinProbSourceInfo],
                             liveSplit: LiveEdgeSplit?) -> some ChartContent {
        let color = colorForSource(source, sources: sources)
        let stroke = strokeStyleForSource(source, sources: sources)
        // One series per RUN of observations rather than per source (#7878).
        // Swift Charts joins whatever shares a series value, so a single
        // identifier per source drew one straight segment across a capture
        // hole — a flat line and no line became the same picture. Splitting
        // the identifier leaves the hole empty, which is what we actually
        // know. This is the same no-invention rule as `.interpolationMethod`
        // below, applied at the scale where it was still being broken.
        // #9436 — on a live edge the newest vertex is drawn by the
        // overlay (`LiveChartEdgeMarker`), so its dot can glide without
        // animating this plot.
        let split = liveSplit?.source == source ? liveSplit : nil
        let segments = split?.segments ?? Self.observationSegments(points, gameStart: gameStartDate)
        ForEach(Array(segments.enumerated()), id: \.offset) { index, segment in
            ForEach(segment) { point in
                LineMark(
                    x: .value("Time", point.date),
                    y: .value("Win probability", point.probability),
                    series: .value("Source", "\(source)#\(index)")
                )
                .foregroundStyle(color)
                .lineStyle(stroke)
                // Observed journey only — connect real snapshots with straight
                // segments. Monotone/curve interpolation invented probability
                // movement between sparse samples that was never captured, violating
                // the settled no-smoothing ruling (C43 P1).
                .interpolationMethod(.linear)
            }
            // A run of one is a real observation that no `LineMark` can
            // draw (it needs two points to join), so it would silently
            // vanish — losing data to a fix meant to stop losing data.
            if segment.count == 1, index != split?.continuedRun, let only = segment.first {
                PointMark(
                    x: .value("Time", only.date),
                    y: .value("Win probability", only.probability)
                )
                .foregroundStyle(color)
                .symbolSize(18)
            }
        }
    }

    /// `symbolSize` is an AREA in square points, so the diameter has to be squared —
    /// passing the diameter draws a dot roughly a third of the intended width.
    private var momentSymbolArea: CGFloat {
        let d = CGFloat(MomentMarkerGeometry.markerDiameterPoints)
        return d * d
    }

    /// `plotWidth` is the caller's OWN measurement, not a shared one. The inline
    /// chart and the fullscreen sheet are the same view at two widths, and a
    /// single `@State` between them would let the sheet's 800pt plot decide the
    /// inline chart's axis for as long as it takes the inline chart to re-report
    /// its 293pt. Two bindings, no crosstalk.
    ///
    /// `sharesPageAxis` is the same separation for #1833's page-level width: the
    /// inline chart publishes its plot to the page and plans on the page's
    /// narrowest, so it keeps one clock with the score chart beneath it; the
    /// sheet does neither, and its 800pt axis stays its own.
    private func chartView(dataPoints: [ChartDataPoint], sources: [String: WinProbSourceInfo],
                           periodMarkers: [PeriodMarker], moments: [ChartMoment],
                           checkpoints: PublicationCheckpointMount4974? = nil,
                           axis: AxisPlan9483,
                           plotWidth: Binding<CGFloat>, sharesPageAxis: Bool,
                           pageGaveCard: Bool, floatingCard: GamePlayCardView? = nil,
                           tennis: TennisChartReading9483.Series? = nil,
                           soccerThreeLine: SoccerThreeLineChart211A.Series? = nil) -> some View {
        // Filter period markers to visible data range
        let visibleMarkers: [PeriodMarker]
        let markerReferenceDates = soccerThreeLine?.points.map(\.date) ?? dataPoints.map(\.date)
        if let minDate = markerReferenceDates.min(),
           let maxDate = markerReferenceDates.max() {
            visibleMarkers = periodMarkers.filter { $0.date >= minDate && $0.date <= maxDate }
        } else {
            visibleMarkers = periodMarkers
        }

        // Single win-probability Y-axis (L2-216): the line is the HOME team's
        // win probability read straight up the scale. Replaces the old mirrored ±50
        // dual-axis where the same "80%" appeared both above and below center. Matches
        // the web chart (L2-131).
        //
        // #11356 — the scale is the window the drawn lines live in rather than
        // the whole 0–1 range (`ChartProbabilityAxis9483.window`, the web's
        // `computeWinProbYAxis`), sized in `axisPlan9483`. Only the zoom moves:
        // the direction, the meaning of a number and the 50% mark do not.

        // One plan and one set of tick instants, read by the gridlines AND the
        // labels drawn in the overlay (#8481), so the two cannot disagree.
        // #4974 — drawn checkpoints widen the natural domain; a forced one wins.
        let extraDomainDates = soccerThreeLine?.points.map(\.date) ?? (checkpoints?.drawn.map(\.date) ?? [])
        let drawnDates = dataPoints.map(\.date) + extraDomainDates
        let domain = xAxisDomain(for: dataPoints, checkpointDates: extraDomainDates)
        let drawnDateRange = Self.dataDateRange(of: drawnDates)
        let effectivePlotWidth = Self.axisPlanWidth(
            own: plotWidth.wrappedValue,
            pageNarrowest: sharesPageAxis ? pageAxisPlotWidth : 0)
        let basePlan = Self.xAxisPlan(
            for: domain,
            plotWidth: effectivePlotWidth,
            calendar: chartCalendar,
            labelScale: axisFontSize / 9)
        let baseRawTicks = Self.xAxisContextTicks(
            for: domain, plan: basePlan,
            plotWidth: Self.axisPlanWidth(own: plotWidth.wrappedValue,
                pageNarrowest: sharesPageAxis ? pageAxisPlotWidth : 0),
            labelScale: axisFontSize / 9,
            calendar: chartCalendar,
            dataRange: drawnDateRange)
        let (plan, ticks) = Self.accessibilityResolvedXAxis(
            domain: domain,
            basePlan: basePlan,
            baseTicks: baseRawTicks,
            plotWidth: effectivePlotWidth,
            calendar: chartCalendar,
            dataRange: drawnDateRange,
            isAccessibilitySize: dynamicTypeSize.isAccessibilitySize
        )
        // #4974 — neither runs under a checkpoint mount. The balance ink would
        // draw the blend a second time, uncut, and color a crossing of 50% that
        // nothing recorded; the live split is a live page's, and a mount is a
        // finished page's.
        let liveSplit = (checkpoints == nil && soccerThreeLine == nil)
            ? liveEdgeSplit(dataPoints: dataPoints, domain: domain)
            : nil
        // #11356 — the end of a finished game's line, labelled once the game is
        // over: the resting checkpoint endpoint, else the primary line's last
        // reading. A live page keeps its edge marker's label; a page that is
        // neither prints no number at the end (its newest price is the hero's,
        // with its own currentness).
        let finishedEnd = (liveSplit == nil && soccerThreeLine == nil)
            ? Self.finishedEnd9483(
                dataPoints: dataPoints,
                checkpoints: checkpoints,
                finished: EventState.isFinished(status),
                settledDraw: Self.isSettledDraw9483(
                    status: status,
                    homeScore: homeScore,
                    awayScore: awayScore,
                    servedSettledResult: servedSettledResult
                )
            )
            : nil
        let endLine = checkpoints?.survivors
            ?? dataPoints.filter { $0.source == Self.primarySource(in: dataPoints) }

        return Chart {
            chartContent(dataPoints: dataPoints, sources: sources,
                         visibleMarkers: visibleMarkers, moments: moments,
                         liveSplit: liveSplit,
                         checkpoints: checkpoints,
                         axis: axis,
                         soccerThreeLine: soccerThreeLine)
        }
        .chartYScale(domain: axis.window.domain)
        .chartXScale(domain: domain)
        // #11356 — the window is narrower than the data can be (rule 1 lets a
        // lone early spike fall outside it), so the marks are clipped to the
        // plot rather than painted over the axis and the card's chrome — the
        // web axis's `allowDataOverflow`. Every line's end, the latest
        // checkpoint and each revealed source's extremes are inside it.
        .chartPlotStyle { plot in
            plot.clipped()
        }
        // Period marker labels positioned inside chart via overlay.
        //
        // #3237, two corrections in one place, because they are the same mistake:
        // `proxy.position(forX:)` is measured from the PLOT AREA's origin, while
        // this GeometryReader spans the WHOLE chart — the y-axis gutter included.
        // Positioning a plot-relative x in chart space drew every chip a gutter's
        // width to the LEFT of the inning it marks, and put the first chip on top
        // of the "100%" axis label. So: convert into chart space with
        // `plotFrame.minX`, and clamp the centre so the chip's own width stays
        // inside the plot at both ends.
        .chartOverlay { proxy in
            GeometryReader { geo in
                let plotFrame = geo[proxy.plotAreaFrame]
                let placements = PeriodChipGeometry.place(
                    visibleMarkers.enumerated().compactMap { index, marker in
                        proxy.position(forX: marker.date).map {
                            PeriodChipGeometry.ChipRequest(
                                key: index, label: marker.label, rawX: Double($0))
                        }
                    },
                    plotWidth: plotFrame.width,
                    clearTrailingBoundary: true
                )
                // The x-axis needs the same width the chips do (#3269).
                Color.clear
                    .preference(key: PlotWidthPreferenceKey.self, value: plotFrame.width)
                    .preference(key: PageAxisPlotWidthPreferenceKey.self,
                                value: sharesPageAxis ? plotFrame.width : 0)
                ChartTimeAxisLabels(
                    ticks: ticks,
                    plan: plan,
                    proxy: proxy,
                    plotFrame: plotFrame,
                    fontSizeOverride: dynamicTypeSize.isAccessibilitySize ? axisFontSize : nil
                )
                let atlasSettledResult: EventAtlasSettledResult11666? = (soccerThreeLine == nil && ReleaseSurfaces.isEventPageAtlasEnabled())
                    ? EventAtlasChartMarks11666.settledResult(
                        dataPoints: dataPoints,
                        checkpoints: checkpoints,
                        history: vm.history,
                        status: status,
                        sides: axis.sides,
                        homeScoreOverride: homeScore,
                        awayScoreOverride: awayScore,
                        servedSettledResult: servedSettledResult
                    )
                    : nil
                if let soccerThreeLine {
                    SoccerThreeLineScrubOverlay211A(
                        selection: selection,
                        series: soccerThreeLine,
                        proxy: proxy,
                        plotFrame: plotFrame,
                        homeColor: teamColors?.home ?? .blue,
                        awayColor: teamColors?.away ?? .red
                    )
                } else {
                    if ReleaseSurfaces.isEventPageAtlasEnabled() {
                        EventAtlasChartOverlay11666(
                            selection: selection,
                            proxy: proxy,
                            plotFrame: plotFrame,
                            dataPoints: dataPoints,
                            checkpoints: checkpoints,
                            history: vm.history,
                            status: status,
                            sides: axis.sides,
                            includesOpening: drawnRange == .all,
                            primaryColor: colorForSource(Self.primarySource(in: dataPoints), sources: sources),
                            homeScore: homeScore,
                            awayScore: awayScore,
                            servedSettledResult: servedSettledResult,
                            gameStart: kickoffDate,
                            settledResult: atlasSettledResult,
                            liveTailVertex: liveEdge != nil ? liveSplit?.tail.to : nil
                        )
                    }
                    if let liveSplit, let liveEdge {
                        LiveChartEdgeMarker(
                            selection: selection, proxy: proxy, plotFrame: plotFrame,
                            tail: liveSplit.tail, segments: liveSplit.segments,
                            label: LiveChartEdgeMarkerPlan.endpointLabel(
                                homeShort: homeShort,
                                awayShort: awayShort,
                                reading: liveEdge,
                                sides: axis.sides,
                                fallbackAwayLabel: pairedAwayLabel9483
                            ),
                            rising: Self.liveEdgeRising(priceActivity, showsPreview: liveEdgeShowsPreview),
                            lineColor: colorForSource(liveSplit.source, sources: sources),
                            lineStyle: strokeStyleForSource(liveSplit.source, sources: sources),
                            activity: priceActivity, pulseColor: colorForSource(liveSplit.source, sources: sources))
                            .accessibilityHidden(true)
                    } else if let checkpoints {
                        if let end = checkpoints.resting, let date = end.date, let probability = end.probability,
                           let x = proxy.position(forX: date),
                           let y = proxy.position(forY: probability),
                           x >= 0, x <= plotFrame.width, y >= 0, y <= plotFrame.height {
                            LiveChartEndpointFeedback(selection: selection, activity: nil,
                                                      probability: probability, isLive: false,
                                                      color: colorForSource(PublicationCheckpointMount4974.blendSource,
                                                                            sources: sources))
                                .position(x: plotFrame.minX + x, y: plotFrame.minY + y)
                                .allowsHitTesting(false)
                                .accessibilityHidden(true)
                        }
                    } else if let latest = Self.latestPrimaryPoint(in: dataPoints),
                              let x = proxy.position(forX: latest.date),
                              let y = proxy.position(forY: latest.probability),
                              x >= 0, x <= plotFrame.width, y >= 0, y <= plotFrame.height {
                        LiveChartEndpointFeedback(selection: selection, activity: priceActivity,
                                                  probability: latest.probability,
                                                  isLive: EventPriceStreaming.isEligible(status) && liveUpdateStatus != .interrupted
                                                    && quoteIsCurrent,
                                                  color: colorForSource(Self.primarySource(in: dataPoints), sources: sources))
                            .position(x: plotFrame.minX + x, y: plotFrame.minY + y)
                            .allowsHitTesting(false)
                            .accessibilityHidden(true)
                    }
                    if let finishedEnd {
                        if atlasSettledResult == nil {
                            finishedEndLabel9483(finishedEnd, line: endLine,
                                                 ink: Self.primaryInk9483(dataPoints: dataPoints, checkpoints: checkpoints,
                                                                          gameStart: gameStartDate),
                                                 sides: axis.sides, proxy: proxy, plotFrame: plotFrame,
                                                 color: colorForSource(Self.primarySource(in: dataPoints), sources: sources),
                                                 halfStroke: strokeStyleForSource(Self.primarySource(in: dataPoints),
                                                                                  sources: sources).lineWidth / 2)
                        }
                    } else if isEndedNoResult, soccerThreeLine == nil,
                              let realEnd = Self.latestPoint(
                                in: dataPoints.filter { !$0.isLiveEdge },
                                source: Self.primarySource(in: dataPoints)
                              ) {
                        endedNoResultEndLabel9483(
                            (date: realEnd.date, probability: realEnd.probability),
                            sides: axis.sides,
                            proxy: proxy,
                            plotFrame: plotFrame,
                            color: colorForSource(Self.primarySource(in: dataPoints), sources: sources)
                        )
                    }
                    if let tennis {
                        TennisHeldReadingMarker9483(pin: tennisPin, selection: selection, series: tennis,
                                                    proxy: proxy, plotFrame: plotFrame,
                                                    color: colorForSource(tennis.source, sources: sources),
                                                    awayColor: nil)
                    }
                    OddsChartSelectionOverlay(selection: selection, proxy: proxy, plotFrame: plotFrame,
                                              dataPoints: dataPoints, homeShort: homeShort,
                                              awayShort: awayShort, moments: moments,
                                              pageGaveCard: pageGaveCard,
                                              gameFinished: EventState.isFinished(status),
                                              checkpoints: checkpoints,
                                              sportKey: sportKey, floatingCard: floatingCard)
                        .readingPhases(readoutContext(dataPoints: dataPoints, checkpoints: checkpoints,
                                                      pageGaveCard: pageGaveCard))
                }
                // Small floating period chips near the top of the chart (drawn after
                // overlays/dots so right-edge vertical series never clip "Final").
                ForEach(placements, id: \.key) { placement in
                    let marker = visibleMarkers[placement.key]
                    Text(marker.label)
                        .font(.system(size: 10, weight: .bold))
                        .foregroundStyle(DS.textSecondaryReadable)
                        .fixedSize()
                        .padding(.horizontal, 4)
                        .padding(.vertical, 2)
                        .background(.ultraThinMaterial)
                        .clipShape(RoundedRectangle(cornerRadius: 4))
                        .position(x: plotFrame.minX + placement.centerX, y: 10)
                        .allowsHitTesting(false)
                }
                #if os(iOS)
                if scrubSurfaces {
                ChartScrubSurface(
                    holdToScrub: ChartScrubSurface.gameChartHold,
                    onChange: { location, translation in
                        if soccerThreeLine == nil, let checkpoints {
                            let picked = checkpoints.selection(atChartX: location.x, plotFrame: plotFrame, proxy: proxy)
                            selection.change(date: picked.date, translation: translation, checkpoint: picked.scrub)
                        } else {
                            selection.change(
                                date: Self.scrubbedDate(atX: location.x, plotFrame: plotFrame, proxy: proxy),
                                translation: translation)
                        }
                    },
                    onHold: { location in
                        if soccerThreeLine == nil, let checkpoints {
                            let picked = checkpoints.selection(atChartX: location.x, plotFrame: plotFrame, proxy: proxy)
                            selection.hold(date: picked.date, checkpoint: picked.scrub)
                        } else {
                            selection.hold(date: Self.scrubbedDate(atX: location.x, plotFrame: plotFrame, proxy: proxy))
                        }
                    },
                    holdsTheScrollStill: { selection.holdsTheScrollStill },
                    onEnd: {
                        // #9483 tennis — the lifted finger holds the observation
                        // it was reading, or the break it was over. #10876 — then
                        // a scrub that read a moment is the chart tip's action.
                        if let tennis, let date = selection.date {
                            tennisPin.hold(tennis.inspect(at: date))
                        }
                        if selection.isScrubbing { ContextualTips10876.chartLearned() }
                        selection.end()
                    }
                )
                .frame(width: geo.size.width, height: geo.size.height)
                }
                #endif
            }
        }
        // #11356 — each tick prints the chance of the side it sits on
        // (`ChartProbabilityAxis9483.tick`): on a qualified two-outcome question
        // a tick below 50% is the away side's, in its team colour, and 50% is
        // even; a home-only question prints the home side's chance at every
        // tick, in neutral ink, and names no away side. Every label holds the
        // width of "100%", the widest the axis can print, so the plot's left
        // edge — and with it the page's shared time axis — never moves when the
        // window does.
        .chartYAxis {
            AxisMarks(position: .leading, values: axis.window.ticks) { value in
                AxisGridLine(stroke: StrokeStyle(lineWidth: 0.3))
                AxisValueLabel {
                    if let v = value.as(Double.self) {
                        let tick = ChartProbabilityAxis9483.tick(v, sides: axis.sides)
                        Text(Self.widestTickLabel9483)
                            .font(.system(size: axisFontSize))
                            .hidden()
                            .overlay(alignment: .trailing) {
                                Text(tick.text)
                                    .font(.system(size: axisFontSize))
                                    .foregroundStyle(tickInk9483(tick, sides: axis.sides))
                                    .fixedSize()
                            }
                    }
                }
            }
        }
        .chartXAxis {
            AxisMarks(values: ticks) { _ in
                AxisGridLine(stroke: StrokeStyle(lineWidth: 0.15))
                    .foregroundStyle(.secondary.opacity(0.3))
                ChartTimeAxisLabels.reservedRow(format: plan.format, fontSize: axisFontSize)
            }
        }
        .padding(.top, axisFontSize / 2)
        .onPreferenceChange(PlotWidthPreferenceKey.self) { width in
            plotWidth.wrappedValue = width
        }
        #if os(macOS)
        // A trackpad scroll never contended for the touch (see
        // `ChartScrubSurface`), so the Mac keeps the built-in selection.
        .chartXSelection(value: Binding(get: { selection.date }, set: { selection.select($0) }))
        #endif
        .overlay(alignment: .topLeading) {
            if let soccerThreeLine {
                SoccerThreeLineHeaderView211A(
                    selection: selection,
                    series: soccerThreeLine,
                    homeColor: teamColors?.home ?? .blue,
                    awayColor: teamColors?.away ?? .red
                )
                .padding(.top, 2)
            } else if sharesPageAxis, let history = vm.history, ReleaseSurfaces.isEventPageAtlasEnabled() {
                EventAtlasChartHeaderView11666(
                    selection: selection,
                    dataPoints: dataPoints,
                    checkpoints: checkpoints,
                    history: history,
                    status: status,
                    sides: axis.sides,
                    includesOpening: drawnRange == .all,
                    homeName: homeTeamName ?? homeShort,
                    primaryColor: colorForSource(Self.primarySource(in: dataPoints), sources: history.winProbSources ?? [:]),
                    homeScore: homeScore,
                    awayScore: awayScore,
                    servedSettledResult: servedSettledResult,
                    gameStart: kickoffDate
                )
                .padding(.top, 2)
            }
        }
    }

    /// #925 — the date under a finger at chart-space `x`, clamped to the plot
    /// so a thumb that slides past either end reads the first or last moment
    /// rather than dropping the selection.
    static func scrubbedDate(atX x: CGFloat, plotFrame: CGRect, proxy: ChartProxy) -> Date? {
        let plotX = Self.clampedPlotX(x, plotFrame: plotFrame)
        return proxy.value(atX: plotX, as: Date.self)
    }

    /// Chart-space `x` → plot-space `x`, inside `0...plotFrame.width`.
    static func clampedPlotX(_ x: CGFloat, plotFrame: CGRect) -> CGFloat {
        min(max(x - plotFrame.minX, 0), max(plotFrame.width, 0))
    }

    /// #9436 — the live edge the overlay draws, or nil to draw the plot whole.
    ///
    /// Only while the stream is live and uninterrupted and the headline calls
    /// the quote current (`quoteIsCurrent`, Argon P1), and only on the drawn
    /// series PROVEN to carry the hero's accepted value (`edgeVertex`: the
    /// blend line, or on a single-venue page the venue line the adopted frame
    /// extended): a dot labelled with the hero's number must sit on the point
    /// that number is, on the line that number belongs to. Both ends inside
    /// the x-domain, as the old endpoint ring required, so the overlay never
    /// draws where the plot would not.
    private func liveEdgeSplit(dataPoints: [ChartDataPoint], domain: ClosedRange<Date>) -> LiveEdgeSplit? {
        guard let liveEdge, quoteIsCurrent, EventPriceStreaming.isEligible(status), liveUpdateStatus != .interrupted,
              let newest = LiveChartEdgeMarkerPlan.edgeVertex(
                in: dataPoints, visible: Self.defaultVisibleSources(in: dataPoints),
                reading: liveEdge, latestFrame: liveFrames.last)
        else { return nil }
        let edgeSource = newest.source
        let points = dataPoints.filter { $0.source == edgeSource }
        guard let split = LiveChartEdgeMarkerPlan.split(
            segments: Self.observationSegments(points, gameStart: gameStartDate),
            newest: newest, source: edgeSource),
              domain.contains(split.tail.to.date),
              split.tail.from.map({ domain.contains($0.date) }) ?? true else { return nil }
        return split
    }

    // MARK: - Moment Caption

    /// The story of the chart in one line, with nothing tapped (#3196).
    ///
    /// Renders NOTHING when there are no drawable moments — no empty state, no "no
    /// key moments yet". Alex's ruling on #871 is that an absent explanation beats an
    /// unhelpful one, and the chart is already complete without this row.
    @ViewBuilder
    private func momentCaption(_ moments: [ChartMoment]) -> some View {
        if let headline = Self.headlineMoment(in: moments),
           let kicker = Self.momentCaptionKicker(count: moments.count) {
            HStack(alignment: .firstTextBaseline, spacing: 6) {
                Circle()
                    .fill(.secondary)
                    .frame(width: 5, height: 5)
                    .alignmentGuide(.firstTextBaseline) { $0[.bottom] - 1 }
                Text(kicker)
                    .font(.caption2.weight(.semibold))
                    .foregroundStyle(DS.textSecondaryReadable)
                Text(Self.momentCaptionText(for: headline))
                    .font(.caption2)
                    .foregroundStyle(.primary)
                    .fixedSize(horizontal: false, vertical: true)
                Spacer(minLength: 0)
            }
            .accessibilityElement(children: .combine)
        }
    }

    // MARK: - Legend

    /// The chart's key, under the plot.
    ///
    /// #11356 — with a blend drawn: the blend's own name first, then one
    /// disclosure — "+ N sources" while Sources is closed, the revealed lines'
    /// names and Hide while it is open. N is the sources that actually have a
    /// reading in this window (`revealableSources9483`), never a fixed count.
    /// Without a blend every line is already drawn, so every line is named and
    /// there is nothing to disclose (L2-216's fail-closed set, unchanged).
    ///
    /// `rail` is the full-size chart, whose plot takes whatever height its key
    /// leaves: there the revealed names scroll sideways, with Hide next to the
    /// blend's name where it can be reached without scrolling, so opening
    /// Sources never takes a row out of the plot. Inline the plot's height is
    /// fixed and the key wraps below it.
    ///
    /// #9483 R4 (Design, AX3 at 393pt) — the blend's name and the Show/Hide
    /// control sit OUTSIDE the scrolling rail: inside it, "Show 5 sources" ran
    /// off the right edge (x350, w158). When the name and the control do not
    /// fit one row, the control and the rail move to a second row. The choice
    /// measures the control's wider state and none of the rail, so it is the
    /// same with Sources open or closed and the plot never changes size.
    /// (V2: the rail counts as one readable key's width in that choice — see
    /// `railRow9483`.)
    @ViewBuilder
    private func legendView(dataPoints: [ChartDataPoint], sources: [String: WinProbSourceInfo],
                            sourcesOpen: Binding<Bool>, rail: Bool,
                            soccerThreeLine: SoccerThreeLineChart211A.Series? = nil) -> some View {
        if let soccerThreeLine {
            SoccerThreeLineLegendView211A(
                homeLabel: soccerThreeLine.homeLabel,
                awayLabel: soccerThreeLine.awayLabel,
                homeColor: teamColors?.home ?? .blue,
                awayColor: teamColors?.away ?? .red,
                rail: rail
            )
        } else {
        let hasBlend = dataPoints.contains { $0.source == "aggregate" }
        let revealable = Self.revealableSources9483(in: dataPoints, withheld: withheldSources9483)
        // #11356 — a finished line's last recorded chance, named, on its own
        // key: read off the plot so it stays readable when the end label's
        // plate is left off a steep finish, and taken before the Sources
        // branch so every state prints the same thing.
        let endReading = finishedEndKeyReading9483(dataPoints: dataPoints)
        if hasBlend {
            let open = sourcesOpen.wrappedValue && !revealable.isEmpty
            if rail {
                if open {
                    let primaryKey = legendKey("aggregate", sources: sources, isPrimary: true, reading: endReading)
                    let control = railControl9483(open: open, count: revealable.count, sourcesOpen)
                    let names = ScrollView(.horizontal, showsIndicators: false) {
                        HStack(spacing: 12) {
                            ForEach(revealable, id: \.self) { source in
                                legendKey(source, sources: sources, isPrimary: false)
                            }
                        }
                        .fixedSize(horizontal: true, vertical: false)
                    }
                    Self.railRow9483(primaryKey: primaryKey, control: control, names: names,
                                     readableWidth: railReadableWidth9483)
                } else if !revealable.isEmpty {
                    railControl9483(open: false, count: revealable.count, sourcesOpen)
                }
            } else if open {
                FlowLayout(spacing: 8) {
                    legendKey("aggregate", sources: sources, isPrimary: true, reading: endReading)
                    ForEach(revealable, id: \.self) { source in
                        legendKey(source, sources: sources, isPrimary: false)
                    }
                    sourcesHideButton(sourcesOpen)
                }
                .padding(.leading, chartTeamGutterWidth)
                .padding(.top, 2)
                .frame(maxWidth: .infinity, alignment: .leading)
            } else if !revealable.isEmpty {
                sourcesShowButton(count: revealable.count, sourcesOpen)
                    .padding(.leading, chartTeamGutterWidth)
                    .padding(.top, 2)
                    .frame(maxWidth: .infinity, alignment: .leading)
            }
        } else {
            // A chart with one line has no legend: only draw a legend when more
            // than one line is actually drawn on the plot.
            let ordered = Self.defaultVisibleSources(in: dataPoints).sorted { a, b in
                if a == "consensus" { return true }
                if b == "consensus" { return false }
                return a < b
            }
            if ordered.count > 1 {
                FlowLayout(spacing: 8) {
                    ForEach(ordered, id: \.self) { source in
                        legendKey(source, sources: sources, isPrimary: source == "consensus",
                                  reading: source == Self.primarySource(in: dataPoints) ? endReading : nil)
                    }
                }
                .frame(minHeight: (!rail && expectsThreeLineLegendWhileLoading) ? 44 : nil, alignment: .leading)
                .padding(.leading, rail ? 0 : chartTeamGutterWidth)
                .padding(.top, rail ? 0 : 2)
                .frame(maxWidth: .infinity, alignment: .leading)
            } else if !rail && expectsThreeLineLegendWhileLoading {
                // #14341 — draw-priced game whose history returned a single 2-way
                // line holds its reserved 3-line legend height instead of jumping -23.3pt.
                SoccerThreeLineLegendView211A(
                    homeLabel: homeShort,
                    awayLabel: awayShort,
                    homeColor: teamColors?.home ?? .blue,
                    awayColor: teamColors?.away ?? .red,
                    rail: false
                )
                .hidden()
                .accessibilityHidden(true)
            }
        }
        }
    }

    /// One line's key: a swatch drawn in the line's own colour AND stroke (a
    /// model's dashes included), so a name can only describe the line beside
    /// it, then its name. #11356 — the primary line of a finished game also
    /// names its last recorded chance after it ("last GB 97%"): whose chance it
    /// was, in the end label's own words and ink.
    private func legendKey(_ source: String, sources: [String: WinProbSourceInfo], isPrimary: Bool,
                           reading: (text: String, ink: Color)? = nil) -> some View {
        let stroke = strokeStyleForSource(source, sources: sources)
        let color = colorForSource(source, sources: sources)
        return HStack(spacing: 4) {
            Path { path in
                path.move(to: CGPoint(x: 0, y: 2))
                path.addLine(to: CGPoint(x: 14, y: 2))
            }
            .stroke(color,
                    style: StrokeStyle(lineWidth: min(stroke.lineWidth, 3), lineCap: .butt, dash: stroke.dash))
            .frame(width: 14, height: 4)
            if differentiateWithoutColor {
                DifferentiateWithoutColorSupport.SeriesShapeMark(
                    index: DifferentiateWithoutColorSupport.sourceIndex(for: source),
                    color: color,
                    size: 7
                )
            }
            // #9483 R4 — wraps when its row is narrower than the name (inline
            // key at accessibility sizes), never cut at the edge; one line in
            // the full-size rail, which lays it out at its own width.
            let name = Text(displayNameForSource(source, sources: sources))
                .font(isPrimary ? .caption2.weight(.semibold) : .caption2)
                .foregroundStyle(isPrimary ? .primary : .secondary)
                .fixedSize(horizontal: false, vertical: true)
            if let reading {
                let last = HStack(spacing: 3) {
                    Text("last")
                        .foregroundStyle(DS.textSecondaryReadable)
                    Text(reading.text)
                        .fontWeight(.semibold)
                        .foregroundStyle(reading.ink)
                }
                .font(.caption2)
                .lineLimit(1)
                .fixedSize()
                // Where name and reading do not fit one line, the reading
                // goes under the name rather than breaking the name.
                ViewThatFits(in: .horizontal) {
                    HStack(spacing: 4) { name; last.padding(.leading, 2) }
                    VStack(alignment: .leading, spacing: 1) { name; last }
                }
            } else {
                name
            }
        }
        .accessibilityElement(children: .combine)
    }

    /// #9483 R4 V2 — swatch, gap and about nine caption characters ("Polymarke"):
    /// one source key a reader can name, at the default text size.
    static let railReadableKeyWidth9483: CGFloat = 72

    /// #9483 R4 — the full-size key's row: the blend's name, the control, then
    /// the names rail filling what is left. V2 (Lane1b on eae3): the rail
    /// counts as `readableWidth` — never 0 — when the row is chosen, so where
    /// the name, the control and one readable key do not fit, the control and
    /// rail take the second row instead of the open rail shrinking to a
    /// swatch. The width is a constant, never read from Sources open or
    /// closed, so the choice is the same in both.
    static func railRow9483<Primary: View, Control: View, Names: View>(
        primaryKey: Primary, control: Control, names: Names, readableWidth: CGFloat) -> some View {
        let rail = names.frame(idealWidth: readableWidth, maxWidth: .infinity, alignment: .leading)
        return ViewThatFits(in: .horizontal) {
            HStack(spacing: 12) { primaryKey; control; rail }
            VStack(alignment: .leading, spacing: 0) {
                primaryKey
                HStack(spacing: 12) { control; rail }
            }
        }
    }

    /// #9483 R4 — the full-size key's Show or Hide, holding the width of the
    /// wider of the two so the key's layout cannot change when it is tapped.
    /// None when there is nothing to reveal.
    @ViewBuilder
    private func railControl9483(open: Bool, count: Int, _ sourcesOpen: Binding<Bool>) -> some View {
        if count > 0 {
            ZStack(alignment: .leading) {
                if open {
                    sourcesShowButton(count: count, sourcesOpen).hidden().accessibilityHidden(true)
                    sourcesHideButton(sourcesOpen)
                } else {
                    sourcesHideButton(sourcesOpen).hidden().accessibilityHidden(true)
                    sourcesShowButton(count: count, sourcesOpen)
                }
            }
            .fixedSize()
        }
    }

    /// #11356 — "+ N sources": adds each source's own line over the same plot.
    private func sourcesShowButton(count: Int, _ sourcesOpen: Binding<Bool>) -> some View {
        Button {
            sourcesOpen.wrappedValue = true
        } label: {
            HStack(spacing: 3) {
                Text("+ \(count) source\(count == 1 ? "" : "s")")
                    .font(.caption2)
                Image(systemName: "chevron.down")
                    .font(.system(size: chevronSize12312, weight: .bold))
            }
            .foregroundStyle(DS.textSecondaryReadable)
            // The tap target is the 44pt frame, not the caption-sized text: the
            // frame sits in the key's own row under the plot, so the plot box
            // never gives it a point, and the shape is laid on the frame.
            .frame(minWidth: 44, minHeight: 44, alignment: .leading)
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .accessibilityLabel("Show \(count) source\(count == 1 ? "" : "s")")
        .accessibilityHint("Adds each source's line to the chart")
    }

    /// #11356 — Hide: back to the blend's own line and its own window.
    private func sourcesHideButton(_ sourcesOpen: Binding<Bool>) -> some View {
        Button {
            sourcesOpen.wrappedValue = false
        } label: {
            HStack(spacing: 3) {
                Text("Hide")
                    .font(.caption2)
                Image(systemName: "chevron.up")
                    .font(.system(size: chevronSize12312, weight: .bold))
            }
            .foregroundStyle(DS.textSecondaryReadable)
            .frame(minWidth: 44, minHeight: 44, alignment: .leading)
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .accessibilityLabel("Hide sources")
    }

    // MARK: - Multi-Source Detection

    /// Whether the history has non-sportsbook sources (ESPN, Kalshi, model, etc.)
    private func isMultiSource(_ history: EventHistoryResponse) -> Bool {
        guard let winProbHistory = history.winProbHistory else { return false }
        return !winProbHistory.isEmpty
    }

    // MARK: - Data Transformation

    private func buildDataPoints(_ history: EventHistoryResponse) -> [ChartDataPoint] {
        // #8651 — through the view model's memo: this runs on every body, and
        // a scrub re-runs the body on every step.
        vm.chartPoints(liveFrames: liveFrames)
    }

    /// Pure transform: decoded event history → observed chart points.
    ///
    /// Three C43 truth guarantees live here (unit-tested in `OddsChartPointsTests`):
    /// 1. **No client aggregation.** The only "aggregate" (Bain Luck blend) source
    ///    is the backend's canonical weighted, staleness-aware `aggregateLine`. When
    ///    it is absent we fail closed — the chart falls back to the sportsbook
    ///    "consensus" as primary rather than relabelling a locally reconstructed
    ///    arithmetic mean as the blend ("the blend is the product").
    /// 2. **No shape guessing.** Every backend-valid probability is retained; we do
    ///    not delete near-50% observations, which erased legitimate 50/50 crossings.
    /// 3. Rendering connects these observed points with straight segments (see the
    ///    `.linear` interpolation in `chartContent`) — no invented curve.
    /// - Parameter liveFrames: blends pushed to this page since it opened. Empty
    ///   for every caller that is not the live event page, which is why the
    ///   parameter is defaulted: this transform's other callers ask a question
    ///   about a payload, not about a socket.
    static func chartPoints(
        from history: EventHistoryResponse,
        liveFrames: [LiveBlendPoint] = []
    ) -> [ChartDataPoint] {
        extendingToLiveEdge(servedPoints(from: history), with: liveFrames, history: history)
    }

    /// The pushed frames' half of `chartPoints`: a sportsbooks-only payload
    /// (no `win_prob_history`) is never extended. #10090 — split out so the
    /// view model builds `servedPoints` once per payload, not once per frame.
    static func extendingToLiveEdge(
        _ served: [ChartDataPoint],
        with liveFrames: [LiveBlendPoint],
        history: EventHistoryResponse
    ) -> [ChartDataPoint] {
        guard !(history.winProbHistory?.isEmpty ?? true) else { return served }
        return extendingBlendToLiveEdge(served, with: liveFrames, history: history)
    }

    /// #10090 — the point the blend line ends on: the last `aggregate` point in
    /// the order the plot draws them (`enrichWithGameState` sorts by date and
    /// keeps the input order of equal dates, so a tie goes to the later one).
    /// Nil when no blend is drawn. Reads `points`; never changes them.
    static func drawnBlendEnd(_ points: [ChartDataPoint]) -> ChartDataPoint? {
        var end: ChartDataPoint?
        for point in points where point.source == "aggregate" && point.date >= (end?.date ?? point.date) {
            end = point
        }
        return end
    }

    /// The payload's half of `chartPoints`: every served point, no live frame.
    static func servedPoints(from history: EventHistoryResponse) -> [ChartDataPoint] {
        var points: [ChartDataPoint] = []
        let multiSource = !(history.winProbHistory?.isEmpty ?? true)

        // Sportsbook consensus (backend-computed) — always present as a real line.
        for h in history.history {
            guard let date = h.timestamp.asDate,
                  let prob = h.homeProbability else { continue }
            points.append(ChartDataPoint(date: date, probability: prob, source: "consensus"))
        }

        guard multiSource else {
            // Sportsbooks-only mode: "consensus" is the sole aggregation.
            return points
        }

        // #7878 — a server that classifies its points says so once per response.
        // Nil (no contract, unknown version) keeps the pre-contract gap rule.
        let contractResolution = history.evidenceContract?.readableResolution

        // Other win-probability sources (ESPN, Kalshi, Polymarket, model, …).
        // Retain every backend-valid observation: the consumer cannot tell an
        // upstream placeholder from a real swing using two probabilities alone, and
        // the old near-50% deletion dropped genuine even-game crossings (C43 P1).
        for (sourceKey, sourcePoints) in history.winProbHistory ?? [:] {
            for wp in sourcePoints {
                guard let date = wp.timestamp.asDate,
                      let prob = wp.homeProbability else { continue }
                var point = ChartDataPoint(date: date, probability: prob, source: sourceKey)
                point.isLiveEdge = wp.liveEdge == true
                if let resolution = contractResolution {
                    point.isLiveEdge = point.isLiveEdge || wp.evidence?.kind == "live_edge"
                    point.servedEvidence = servedEvidence(for: wp, resolution: resolution)
                }
                points.append(point)
            }
        }

        // The ONLY Bain Luck aggregate is the backend canonical line. If it is
        // missing we do NOT synthesize a client arithmetic mean labelled
        // "aggregate": that would show a *different* Bain Luck number precisely when
        // backend aggregation failed. Fail closed — consensus stays primary (C43 P1).
        points.append(contentsOf: servedBlendPoints(from: history))
        return points
    }

    /// `servedPoints`' blend alone: the backend's `aggregate_line` in wire
    /// order, and only on a payload with win-probability sources (a
    /// sportsbooks-only payload draws no blend). #10090 — the timing seam
    /// reads only the blend, so it builds no sportsbook or venue series.
    static func servedBlendPoints(from history: EventHistoryResponse) -> [ChartDataPoint] {
        guard !(history.winProbHistory?.isEmpty ?? true), let aggregateLine = history.aggregateLine else { return [] }
        var points: [ChartDataPoint] = []
        for p in aggregateLine {
            guard let date = p.timestamp.asDate else { continue }
            points.append(ChartDataPoint(date: date, probability: p.homeProbability, source: "aggregate"))
        }
        return points
    }

    /// Carry the blend forward to the frames the page has actually been pushed
    /// (#920), so the chart's right edge reaches the same moment the hero does.
    ///
    /// Three refusals, and each one is the whole point of doing this here rather
    /// than at the call site:
    ///
    /// 1. **No blend on the payload ⇒ no live edge.** A pushed frame carries the
    ///    aggregate, so appending it where the backend published no
    ///    `aggregate_line` would MINT the blend series on the client — the exact
    ///    thing `chartPoints`' first guarantee refuses, and worse than it looks:
    ///    `defaultVisibleSources` returns `["aggregate"]` the moment one such
    ///    point exists, so a single minted point would hide the consensus line
    ///    the reader was actually reading and draw nothing in its place. What
    ///    DOES advance there is the venue's own served series, from the venue
    ///    reading each frame carries (`extendingServedSourceSeries`) — a later
    ///    reading of a line already on the plot, not a new one.
    /// 2. **Settled means settled.** A finished payload is never extended. The
    ///    match is over, the backend's history is the complete journey, and a
    ///    late frame must not add a twitch past the end of the game.
    /// 3. **Only past the backend's own edge.** The 120 s poll keeps swallowing
    ///    this buffer's older half. Re-drawing a moment the payload already
    ///    covers would put two points on one timestamp, so the buffer only ever
    ///    contributes the part the server has not caught up to yet — and shrinks
    ///    to nothing by itself when it does.
    ///
    /// Refusal 3 is about the EDGE, not about movement already drawn (#10090).
    /// Applied to every frame, it erased a dip the page had just drawn as soon
    /// as a later sparse history row moved the edge past it: `.565 → .525 →
    /// .51 → .565`, then a refresh that stored only a later `.565`, and the line
    /// went flat while the buffer still held the dip. So the held frames that
    /// sit strictly between two served points stay at their own times, under
    /// `heldReadingsBetween`'s rules (web twin: `sessionReadingsBetween`,
    /// `frontend/lib/liveChartHistory.ts`, #10795).
    static func extendingBlendToLiveEdge(
        _ points: [ChartDataPoint],
        with liveFrames: [LiveBlendPoint],
        history: EventHistoryResponse
    ) -> [ChartDataPoint] {
        guard !liveFrames.isEmpty else { return points }
        guard !EventState.isFinished(history.status), history.completedAt == nil else { return points }

        // The preview's metadata is disposable, never committed history.
        // Re-check against THIS chart's payload: a held detail/preview alone
        // cannot authorize deleting a newer real point or another event's pin.
        var rendered = points
        var frames = liveFrames
        var replacedPin = false
        // #10090 — the committed headline re-values an older pin (web's #8749
        // `appendHeroObservation`): the marker is never drawn, and the pin keeps
        // its time. Re-checked against THIS payload, like the preview.
        var revalued: (date: Date, value: Double)?
        if let marker = frames.last, let authority = marker.headlineOverPin {
            frames.removeLast()
            if let edge = BlendPreview.olderPinUnderHeadline(
                   history, authority: authority, at: marker.date, p: marker.homeProbability),
               let edgeAt = edge.timestamp.asDate,
               let carried = BlendPreview.carriedPointsAfter(history, at: marker.date),
               let index = rendered.lastIndex(where: {
                   $0.source == "aggregate" && $0.date == edgeAt && $0.probability == edge.homeProbability
               }) {
                rendered[index] = ChartDataPoint(date: edgeAt, probability: marker.homeProbability, source: "aggregate",
                                                 liveFrameIndex: liveFrames.count - 1)
                // The carry-forward minute after the headline goes with the value it carried.
                rendered.removeAll {
                    $0.source == "aggregate" && $0.date >= marker.date && $0.date < edgeAt && carried.contains($0.date)
                }
                revalued = (marker.date, marker.homeProbability)
            }
        }
        if let preview = frames.last, let authority = preview.previewAuthority {
            if !BlendPreview.chartCoversAuthority(history, authority: authority) {
                frames.removeLast()
            } else if let edge = BlendPreview.syntheticEdgeToReplace(history, authority: authority, at: preview.date),
               let edgeAt = edge.timestamp.asDate,
               let carried = BlendPreview.carriedPointsAfter(history, at: preview.date),
               let index = rendered.lastIndex(where: {
                   $0.source == "aggregate" && $0.date == edgeAt && $0.probability == edge.homeProbability
               }),
               !rendered.enumerated().contains(where: {
                   $0.offset != index && $0.element.source == "aggregate" && $0.element.date >= preview.date
                       && !carried.contains($0.element.date)
               }) {
                rendered.remove(at: index)
                // #10090 — the carry-forward minute the same read brought goes with its edge.
                rendered.removeAll { $0.source == "aggregate" && $0.date >= preview.date && carried.contains($0.date) }
                replacedPin = true
            } else if rendered.contains(where: { $0.source == "aggregate" && $0.date >= preview.date }) {
                frames.removeLast()
            }
        }
        if !frames.isEmpty {
            // A re-valued pin caps the relabel at the headline's clock, so no
            // bucket moves onto the pin past the value that replaced it.
            rendered = servedBlendAtEvidenceTime(
                rendered, history: history, previewAt: replacedPin ? frames.last?.date : nil,
                headline: revalued, frames: frames)
        }
        let publishedEdge = rendered
            .filter { $0.source == "aggregate" }
            .map(\.date)
            .max()
        guard let publishedEdge else {
            // The removed pin itself proves this aggregate series existed.
            if replacedPin {
                return rendered + frames.enumerated().map {
                    ChartDataPoint(date: $0.element.date, probability: $0.element.homeProbability, source: "aggregate",
                                   liveFrameIndex: $0.offset)
                }
            }
            return extendingServedSourceSeries(
                rendered, with: frames,
                served: history.winProbHistory ?? [:])
        }

        var extended = rendered
        // `frames` is always a prefix of `liveFrames` (only a trailing marker
        // or preview is dropped), so its offsets index both.
        for (index, frame) in frames.enumerated() where frame.date > publishedEdge {
            extended.append(
                ChartDataPoint(date: frame.date, probability: frame.homeProbability, source: "aggregate",
                               liveFrameIndex: index)
            )
        }
        // Only a frame before the edge can sit inside the served blend.
        guard frames.contains(where: { $0.date < publishedEdge }) else { return extended }
        // The blend carries no evidence and no live-edge flag on this client,
        // so every served blend point is a reading that can open an interval.
        let servedBlend = rendered.lazy.filter { $0.source == "aggregate" }.map {
            (date: $0.date, value: Optional($0.probability), synthetic: false, coveredThrough: Date?.none)
        }
        let held = heldReadingsBetween(
            Array(servedBlend), frames.map { (date: $0.date, value: $0.homeProbability) })
        return inserting(
            held.map { ChartDataPoint(date: $0.date, probability: $0.value, source: "aggregate") },
            into: extended)
    }

    /// #10090 / #11105 — a served blend minute moves to the END of its minute
    /// before it is joined with exact-time frames.
    ///
    /// The backend stamps each `aggregate_line` bucket at the minute's START
    /// but fills it with each source's latest reading before the minute's END
    /// (`compute_aggregated_probability`, `bucket_seconds=60`). Drawn at M:00,
    /// a bucket shows a value from up to 59 s later than the frames drawn after
    /// it, so any change inside the minute drew as an out-and-back spike that
    /// never happened. The body carries no per-bucket evidence time; the end of
    /// the minute is the bound the bucket's own rule gives.
    ///
    /// The end is capped by the read itself, which the payload proves only when
    /// it pinned its edge (`blend_edge_pinned`, stamped at the read time on a
    /// live row): no bucket's evidence is later than that. The bucket that
    /// contains the read moves to the pin, so the pin still ends the line and
    /// the published edge does not move. When a preview replaced the pin,
    /// `previewAt` is the cap, because the preview must stay strictly newer
    /// than every committed point: that bucket moves to the latest held frame
    /// before the preview that printed its value, else it stays where it was.
    ///
    /// When the committed headline re-valued the pin, its clock is the cap,
    /// and that bucket moves to the latest instant in its minute, up to the
    /// headline, where the line already shows the bucket's value: the
    /// headline's clock when the bucket prints the headline (the commit's own
    /// reading), else the latest held frame that printed it. So a commit
    /// inside the minute is never drawn before the headline showed it, and a
    /// bucket that predates the commit never takes the headline's instant.
    /// With no such instant it stays at its minute start. The headline's
    /// revision covers the pin's (`BlendPreview.olderPinUnderHeadline`), so no
    /// bucket's evidence is later than the headline's clock.
    ///
    /// An unpinned payload proves no read time, so it is returned unchanged:
    /// a minute's end could sit past the live edge.
    ///
    /// A relabelling in time only: the same values, the same order, no point
    /// added or removed. A chart with no frames never reaches this.
    static func servedBlendAtEvidenceTime(
        _ points: [ChartDataPoint],
        history: EventHistoryResponse,
        previewAt: Date?,
        headline: (date: Date, value: Double)? = nil,
        frames: [LiveBlendPoint] = []
    ) -> [ChartDataPoint] {
        guard history.blendEdgePinned == true,
              let pinAt = history.aggregateLine?.last?.timestamp.asDate else { return points }
        let cap = [previewAt, headline?.date].compactMap { $0 }.reduce(pinAt, min)
        return points.map { point in
            guard point.source == "aggregate", point.date < cap else { return point }
            let end = point.date.addingTimeInterval(60)
            let date: Date
            if end < cap {
                date = end
            } else if headline == nil && previewAt == nil {
                date = cap
            } else if headline?.value == point.probability {
                date = cap
            } else {
                date = frames
                    .filter { $0.date >= point.date && $0.date < cap && $0.homeProbability == point.probability }
                    .map(\.date).max() ?? point.date
            }
            return ChartDataPoint(date: date, probability: point.probability, source: point.source)
        }
    }

    /// Where the backend blended NOTHING, carry each served venue series forward
    /// to that venue's own pushed readings (#836/#837/#920).
    ///
    /// `aggregate_line` exists only where two or more sources were blended, so on
    /// a Kalshi-only or Polymarket-only live game the line the reader reads the
    /// match off is the venue's series — and refusal 1 above left it waiting for
    /// the 120 s poll while the hero moved on the push. Web's twin is
    /// `extendServedSourceSeries` (`frontend/lib/liveChartHistory.ts`); the rules
    /// are the same:
    ///
    /// 1. **Never mint a series.** Only a source in `win_prob_history` with points
    ///    already drawn is extended. Two pushed frames of an unserved source would
    ///    be a line with no history, no legend entry and no colour.
    /// 2. **Strictly newer than THAT series' own edge.** Ties go to the served
    ///    point; each series has its own edge, not the page's. That is the
    ///    TAIL's rule. Readings this page already drew inside the series stay
    ///    at their own times (#10090, `heldReadingsBetween`): a later sparse row
    ///    moves the edge, it does not prove the readings before it never moved.
    /// 3. **The venue's value at the stamped time** — `sourceProbability`, never
    ///    the blend `homeProbability` standing in for it.
    ///
    /// Refusal 2 (settled means settled) has already run by the time this is
    /// reached, so a finished payload never gets here.
    static func extendingServedSourceSeries(
        _ points: [ChartDataPoint],
        with liveFrames: [LiveBlendPoint],
        served: [String: [WinProbHistoryPoint]]
    ) -> [ChartDataPoint] {
        let servedSources = Set(served.keys)
        var edges: [String: Date] = [:]
        for point in points where servedSources.contains(point.source) {
            if let edge = edges[point.source], edge >= point.date { continue }
            edges[point.source] = point.date
        }
        guard !edges.isEmpty else { return points }

        var extended = points
        for frame in liveFrames {
            // `venue`, not `source`: a `let source = x.source` binding makes every
            // `source.capitalized` in this file read as a re-cased source key to
            // appNamesEverySourceItPrints' alias scan (file-scoped by design).
            guard let venue = frame.source, let value = frame.sourceProbability,
                  let edge = edges[venue], frame.date > edge else { continue }
            extended.append(ChartDataPoint(date: frame.date, probability: value, source: venue))
        }

        var held: [ChartDataPoint] = []
        for venue in edges.keys.sorted() {
            // Only a reading before this series' edge can sit inside it.
            guard let edge = edges[venue],
                  liveFrames.contains(where: { $0.source == venue && $0.date < edge }) else { continue }
            // The RAW served series, not the drawn points: a served point with
            // no number is dropped from the plot but still closes the interval
            // it opens, and the synthetic edge and `observed` coverage are read
            // from what the producer said, contract or not.
            let series = (served[venue] ?? []).compactMap { wp in
                wp.timestamp.asDate.map { date in
                    (date: date, value: wp.homeProbability,
                     synthetic: wp.liveEdge == true || wp.evidence?.kind == "live_edge",
                     coveredThrough: wp.evidence?.kind == "observed" ? wp.evidence?.coveredThrough?.asDate : nil)
                }
            }
            let readings = liveFrames.compactMap { frame in
                frame.source == venue ? frame.sourceProbability.map { (date: frame.date, value: $0) } : nil
            }
            held += heldReadingsBetween(series, readings).map {
                ChartDataPoint(date: $0.date, probability: $0.value, source: venue)
            }
        }
        return inserting(held, into: extended)
    }

    /// #10090 — the held readings that sit strictly between two served points,
    /// before the series' last real reading. Web twin: `sessionReadingsBetween`
    /// (`frontend/lib/liveChartHistory.ts`, #10795); the rules are the same.
    ///
    /// Each interval between consecutive served points is judged on its own:
    ///
    /// - **It moved.** A run whose readings all equal the served value that
    ///   opened the interval proves only "it held" — nothing to draw. A run with
    ///   one differing reading keeps ALL its readings, so the reversal is drawn
    ///   at its real time too.
    /// - **The backend's proof wins.** Nothing at the same instant as a served
    ///   point, and nothing at or before an `observed` point's `covered_through`.
    /// - **It has a real reading to join.** Nothing before the first served
    ///   point, after the synthetic live edge, or after a served point with no
    ///   number: a gap the server left open stays open.
    ///
    /// Readings past the last real served point are the tail's business and are
    /// not returned. Only frames this page received are used (the bounded
    /// `LiveBlendBuffer`); nothing persists, so a reload shows served history
    /// only. Linear in both inputs: the memo rebuilds this on every frame.
    static func heldReadingsBetween(
        _ served: [(date: Date, value: Double?, synthetic: Bool, coveredThrough: Date?)],
        _ readings: [(date: Date, value: Double)]
    ) -> [(date: Date, value: Double)] {
        let series = served.enumerated()
            .sorted { ($0.element.date, $0.offset) < ($1.element.date, $1.offset) }
            .map(\.element)
        guard let real = series.lastIndex(where: { $0.value != nil && !$0.synthetic }) else { return [] }
        let lastRead = series[real].date

        var runs: [Int: [(date: Date, value: Double)]] = [:]
        var opening = -1
        for reading in readings.sorted(by: { $0.date < $1.date }) {
            guard reading.date < lastRead else { break }
            while opening < real, series[opening + 1].date < reading.date { opening += 1 }
            guard opening >= 0, series[opening + 1].date != reading.date else { continue }
            let from = series[opening]
            guard !from.synthetic, from.value != nil else { continue }
            if let held = from.coveredThrough, reading.date <= held { continue }
            runs[opening, default: []].append(reading)
        }
        return runs.keys.sorted().flatMap { index -> [(date: Date, value: Double)] in
            let run = runs[index] ?? []
            return run.contains { $0.value != series[index].value } ? run : []
        }
    }

    /// Places `held` inside its own series in time order, leaving every other
    /// series exactly where and how it was. `heldReadingsBetween` never returns
    /// a served instant, so the order within a series is total.
    static func inserting(_ held: [ChartDataPoint], into points: [ChartDataPoint]) -> [ChartDataPoint] {
        guard !held.isEmpty else { return points }
        let heldBySource = Dictionary(grouping: held, by: \.source)
        var merged: [ChartDataPoint] = []
        merged.reserveCapacity(points.count + held.count)
        var placed = Set<String>()
        for point in points {
            guard let extra = heldBySource[point.source] else { merged.append(point); continue }
            guard placed.insert(point.source).inserted else { continue }
            merged += (points.filter { $0.source == point.source } + extra)
                .enumerated()
                .sorted { ($0.element.date, $0.offset) < ($1.element.date, $1.offset) }
                .map(\.element)
        }
        return merged
    }

    // MARK: - Primary line & 0–100 axis (pure, unit-tested in OddsChartAxisTests)

    /// The source key whose line is the primary read: the backend blend when
    /// present, otherwise the sportsbook consensus (fail closed — never a client
    /// mean; see `chartPoints`).
    static func primarySource(in points: [ChartDataPoint]) -> String {
        points.contains { $0.source == "aggregate" } ? "aggregate" : "consensus"
    }

    /// Sources drawn on the chart by default. When the backend blend exists it is
    /// the ONLY default line ("the blend is the product" — one number per
    /// question); source divergence is not a comparison surface here. Absent a
    /// blend we fail closed to the full set, with consensus first (L2-216).
    static func defaultVisibleSources(in points: [ChartDataPoint]) -> [String] {
        if points.contains(where: { $0.source == "aggregate" }) { return ["aggregate"] }
        return Array(Set(points.map(\.source))).sorted()
    }

    // MARK: - Drawability (#3278, pure, unit-tested in OddsChartEmptyStateTests)

    /// Whether these points can actually produce a LINE.
    ///
    /// #3278 — the chart used to branch on `points.isEmpty`, but "not empty" and
    /// "drawable" are different questions and the gap between them is what a reader
    /// saw as a broken card: a live match five minutes after the first ball had ONE
    /// snapshot in the "Since Start" window, so the frame rendered in full — both
    /// rotated player labels, the gridlines, the legend — around no line at all,
    /// because a `LineMark` needs two points to join.
    ///
    /// The rule is PER SERIES, not per point. `chartContent` draws one series per
    /// visible source, so two sources holding one point each is two points and still
    /// no line; a total-count test (`count >= 2`) would call that drawable and
    /// reproduce the same empty frame. Only a source that has two of its own points
    /// draws anything.
    /// #4974 — the gate both charts ask. Under a checkpoint mount the mount's
    /// plan is all that is drawn, so its marks decide (`isDrawable`); without
    /// one, `hasDrawableLine` exactly as before.
    static func chartIsDrawable(_ points: [ChartDataPoint], mount: PublicationCheckpointMount4974?) -> Bool {
        if let mount { return mount.isDrawable }
        return hasDrawableLine(in: points)
    }

    static func hasDrawableLine(in points: [ChartDataPoint]) -> Bool {
        let visible = Set(defaultVisibleSources(in: points))
        var perSource: [String: Int] = [:]
        for point in points where visible.contains(point.source) {
            perSource[point.source, default: 0] += 1
            if perSource[point.source]! >= 2 { return true }
        }
        return false
    }

    // MARK: - Observation gaps (#7878, pure, unit-tested in
    // AStalledCaptureDrawsAGapNotALine7878Tests)

    /// A capture hole long enough that joining across it would invent the
    /// interval, expressed BOTH ways because either test alone is wrong.
    ///
    /// Measured against production on 2026-09-21 over every in-game snapshot of
    /// the preceding 18 h (9,163 Kalshi intervals, 6,987 Polymarket):
    ///
    /// | | Kalshi | Polymarket |
    /// |---|---|---|
    /// | median interval | 48.0 s | 33.4 s |
    /// | p99 interval | 227.1 s | 138.9 s |
    /// | longest interval | 7,444.9 s | 371.9 s |
    /// | worst series' max ÷ its own median | 74.4× | 13.3× |
    ///
    /// `floor` sits above Kalshi's p99 AND above the longest in-game interval
    /// Polymarket produced at all, so ordinary slow polling never trips it.
    /// `cadenceMultiple` sits above the worst ratio any Polymarket series
    /// reached, so a legitimately SPARSE series is judged against its own
    /// rhythm rather than a stranger's — a 2-minute-cadence series and a
    /// 10-second one do not share a notion of "late".
    ///
    /// Requiring both is what makes this safe rather than merely tuned: over
    /// that window the floor alone flags 34 intervals, the ratio alone flags 34,
    /// and the conjunction flags 32 — they agree almost everywhere, so the rule
    /// is not balanced on a knife edge. Polymarket, the healthy control, flags
    /// ZERO under all three variants, and 30 of 133 Kalshi in-game events flag
    /// at least once.
    static let gapFloor: TimeInterval = 600
    static let gapCadenceMultiple: Double = 15

    /// Split one source's points into runs that may honestly be joined.
    ///
    /// Swift Charts joins every point sharing a `series` value, so a single
    /// series identifier per source is what draws a straight line across a
    /// three-hour hole — the reader cannot tell "nothing happened" from "we
    /// stopped watching", because both are one flat segment. Breaking the
    /// series is the whole fix: each run gets its own identifier and Charts
    /// leaves the hole empty.
    ///
    /// Two deliberate refusals:
    ///
    /// 1. **Pre-match intervals are never broken.** A market opens days before
    ///    play and sleeps overnight, so pre-commence series legitimately hold
    ///    multi-hour holes — measured p99 2.2 h, longest 5.6 DAYS. Applying an
    ///    in-game threshold there would shatter every healthy pre-match line
    ///    into confetti, a far worse lie than the one being fixed. Only
    ///    intervals with BOTH ends at or after `gameStart` are candidates, and
    ///    a nil `gameStart` breaks nothing at all.
    ///
    ///    This uses the SCHEDULED commence (Alex, 2026-09-14: a scheduled
    ///    kickoff is not an evidenced start), which means a hole in play that
    ///    began before the scheduled time is left joined. That is the cheap
    ///    direction to be wrong in: a missed break shows what we show today,
    ///    while a false break invents a hole in a line that never had one.
    ///
    /// 2. **The cadence is the series' own.** The median is taken over the
    ///    in-game intervals being judged, so the rule cannot import a fast
    ///    series' expectations into a slow one.
    ///
    /// A series whose gap leaves a run of one point is returned as a run of one
    /// — the caller draws those as a mark rather than dropping them, because a
    /// lone observation is something we genuinely saw and a `LineMark` needs two
    /// points to render.
    ///
    /// **The synthetic live edge is not an observation** (`isLiveEdge`, codex
    /// 2026-09-23 on #7547/#7878 D). It is the last real value re-served at the
    /// request's "now", so it neither seeds the cadence nor splits a run, and
    /// it is never returned alone — a run of one there would be a mark at an
    /// instant nobody read. It is kept for one job only, the web's
    /// (`chartObservationSupport.ts`): the anchor of the TRAILING interval. A
    /// supported trailing interval ends the last run at it, as today; an
    /// unsupported one ends the line at the last real observation, with nothing
    /// drawn after it.
    ///
    /// **Under the served evidence contract (#7878.v1) the heuristic is not
    /// consulted.** When the points carry `servedEvidence` the series is judged
    /// by `contractSegments` instead — what each point says it is, at the served
    /// resolution G.
    static func observationSegments(
        _ points: [ChartDataPoint],
        gameStart: Date?,
        floor: TimeInterval = OddsChartView.gapFloor,
        cadenceMultiple: Double = OddsChartView.gapCadenceMultiple
    ) -> [[ChartDataPoint]] {
        let ordered = points.filter { !$0.isLiveEdge }.sorted { $0.date < $1.date }
        guard !ordered.isEmpty else { return [] }
        let liveEdge = points.filter(\.isLiveEdge).max { $0.date < $1.date }

        if let resolution = ordered.lazy.compactMap(\.servedEvidence).first?.resolution {
            return contractSegments(ordered, liveEdge: liveEdge, gameStart: gameStart, resolution: resolution)
        }

        var median: TimeInterval?
        if ordered.count > 1, let gameStart {
            // The series' own in-game rhythm. Taken over exactly the intervals
            // the trailing live-edge check acts on, so a long pre-match sleep
            // cannot inflate it.
            var inGameIntervals: [TimeInterval] = []
            for (previous, current) in zip(ordered, ordered.dropFirst())
            where previous.date >= gameStart {
                inGameIntervals.append(current.date.timeIntervalSince(previous.date))
            }
            if !inGameIntervals.isEmpty {
                let sortedIntervals = inGameIntervals.sorted()
                median = sortedIntervals[sortedIntervals.count / 2]
            }
        }

        // #12639 (Decision 164): all recorded readings of a series connect with
        // straight segments; only the synthetic trailing live edge is dropped
        // when the trailing interval is unsupported.
        var run = ordered
        if let liveEdge, let lastReal = ordered.last, liveEdge.date > lastReal.date {
            let interval = liveEdge.date.timeIntervalSince(lastReal.date)
            var unsupported = false
            if let gameStart, let median, lastReal.date >= gameStart {
                unsupported = interval > floor && interval > cadenceMultiple * median
            }
            if !unsupported {
                run.append(liveEdge)
            }
        }
        return [run]
    }

    /// The contract's reading of one served point (#7878.v1), mirroring the web's
    /// `contractObservation`. `valid_until` is never read.
    ///
    /// - no `evidence` key: a plain reading, proving its own instant;
    /// - `observed`: a reading that also proves coverage through
    ///   `covered_through` — a malformed or backwards span proves nothing beyond
    ///   the reading itself;
    /// - `candle` · `price_history` · `terminal_row` · `final` · anything this
    ///   client does not recognise: drawn where it falls, proves nothing (fails
    ///   closed — a venue aggregate and the result are real values, not readings).
    static func servedEvidence(for wp: WinProbHistoryPoint, resolution: TimeInterval) -> ServedEvidence {
        var served = ServedEvidence(resolution: resolution)
        guard let evidence = wp.evidence, evidence.kind == "observed" else { return served }
        if let through = evidence.coveredThrough?.asDate,
           let at = wp.timestamp.asDate, through > at {
            served.coveredThrough = through
        }
        return served
    }

    /// `observationSegments` under the served evidence contract (Codex card-B
    /// decision, 2026-09-24; web twin `classifyUnderContract`).
    ///
    /// Every consecutive pair of DRAWN points is an interval. Its hole starts
    /// where the earlier point's proven coverage ends — its own instant, or
    /// `covered_through` for an `observed` reading; a point that proves nothing
    /// covers nothing past itself — and the line breaks when the hole is wider
    /// than G. Exactly G stays joined. G is a display resolution, not a
    /// freshness SLA: a break says "no readings here", never "the feed was down".
    ///
    /// Pre-match stays unjudged, for the reason the heuristic gives (the
    /// pre-match writer stores no row while a quote sits still, so a G-sized
    /// rule there would shatter every healthy pre-match line). What changes is
    /// that an interval straddling the start is judged FROM the start: the
    /// stretch after kick-off is in-game however it began. A nil `gameStart`
    /// judges nothing.
    ///
    /// The live edge stays a delivery time: it ends the last run when the
    /// trailing interval is covered, and is dropped when it is not. There is no
    /// domain-end trailing test here (the web has one) because Swift Charts draws
    /// nothing past a series' last point — the line already ends where the
    /// readings do.
    private static func contractSegments(
        _ ordered: [ChartDataPoint],
        liveEdge: ChartDataPoint?,
        gameStart: Date?,
        resolution: TimeInterval
    ) -> [[ChartDataPoint]] {
        func unknown(after from: ChartDataPoint, until to: Date) -> Bool {
            guard let gameStart else { return false }
            let coveredUntil = from.servedEvidence?.coveredThrough ?? from.date
            let holeStart = max(coveredUntil, gameStart)
            return to > holeStart && to.timeIntervalSince(holeStart) > resolution
        }

        // #12639 (Decision 164): recorded readings stay joined by straight
        // segments across quiet interior stretches; the live edge still ends
        // the run only when the trailing interval is supported.
        var run = ordered
        if let liveEdge, let last = ordered.last, liveEdge.date > last.date,
           !unknown(after: last, until: liveEdge.date) {
            run.append(liveEdge)
        }
        return [run]
    }

    /// What to say instead of an empty frame (#3278).
    ///
    /// D27's honest-empty rule: an empty screen is not an answer. This never invents
    /// a range — the picker keeps saying what is selected and the chart keeps
    /// obeying it. It points at "All" only when `allIsDrawable` says All genuinely
    /// has a line to show, so the suggestion can never send a reader to a second
    /// empty frame.
    ///
    /// #3859 — THREE OF THESE FOUR SENTENCES WERE TENSED and none of them could
    /// see the game's state, so a finished match was told to keep waiting. `status`
    /// is REQUIRED rather than defaulted: a default is exactly how ``noReadingsNote``
    /// came to print "yet" over a full-time header for as long as it did, and a
    /// future call site that has not thought about the tense should fail to compile
    /// rather than quietly pick the promising one.
    ///
    /// READ THE FOUR AS A BLOCK, not row by row — that is #3823's lesson. A per-row
    /// rule can be right on every row and still leave the card saying one thing six
    /// times. It does not happen here: the settled set holds exactly as many
    /// distinct sentences as the unsettled one, which
    /// `testTheSettledSetSaysAsMuchAsTheUnsettledOne` pins.
    ///
    /// "No probability data available" is untensed already and is left alone.
    static func emptyChartMessage(
        range: OddsTimeRange,
        hasAnyPointInRange: Bool,
        allIsDrawable: Bool,
        status: String?,
        endedWithoutResult: Bool = false
    ) -> String {
        let over = EventState.isFinished(status) || endedWithoutResult
        guard range == .sinceStart else {
            guard hasAnyPointInRange else { return "No probability data available" }
            return over
                ? "Not enough readings to draw a line."
                : "Not enough readings yet to draw a line."
        }
        let lead: String
        if hasAnyPointInRange {
            lead = over
                ? "Not enough readings since the start to draw a line."
                : "Not enough readings since the start to draw a line yet."
        } else {
            lead = over ? "No readings since the start." : "No readings since the start yet."
        }
        // "Switch to", not "Tap": this view runs on macOS too (it branches on
        // `os(iOS)` for the fullscreen presentation), where there is nothing to tap.
        //
        // The offer survives settlement deliberately: on a finished game "All" still
        // holds the pre-match market, and a reader who cannot see a line since the
        // first whistle is exactly the reader that helps.
        return allIsDrawable ? lead + " Switch to All for the pre-match market." : lead
    }

    /// Fixed 0–100 axis tick positions (probability basis, 0.0–1.0).
    /// #11356 — the full axis only, `ChartProbabilityAxis9483.full.ticks`; the
    /// plot now draws the focused window (`axisPlan9483`).
    static let yAxisTicks: [Double] = [0, 0.25, 0.5, 0.75, 1.0]

    /// UX-P090 — see `PeriodChipGeometry`. Held here so the dedup call site reads
    /// as one named thing rather than a bare literal.
    static let periodChipMinSpacingFraction: Double = PeriodChipGeometry.minSpacingFraction

    /// Axis / read-out label for a probability value on the single 0–100 axis.
    /// No mirroring: 0.8 → "80%" everywhere (unlike the old ±50 delta axis).
    static func axisLabel(for value: Double) -> String {
        "\(Int((value * 100).rounded()))%"
    }

    /// Nearest REAL observed snapshot on the primary line to a scrub date. Never
    /// interpolates — returns an actual captured point (or nil for an empty line).
    static func nearestSnapshot(to date: Date, in points: [ChartDataPoint]) -> ChartDataPoint? {
        nearestSnapshot(to: date, in: points, source: primarySource(in: points))
    }

    /// The same, on a named series — the fullscreen card's own line when there is
    /// no primary one (#9185, `readoutSource`).
    static func nearestSnapshot(to date: Date, in points: [ChartDataPoint], source: String) -> ChartDataPoint? {
        points
            .filter { $0.source == source }
            .min { abs($0.date.timeIntervalSince(date)) < abs($1.date.timeIntervalSince(date)) }
    }

    // MARK: - Moments (pure, unit-tested in OddsChartMomentsTests)

    /// How close a scrub has to land to a moment before the read-out names it. The
    /// same window `enrichWithGameState` already uses to attach a scoring play to a
    /// snapshot — named here so the two cannot drift into disagreeing about what
    /// "at this point in the game" means.
    static let momentMatchWindowSeconds: TimeInterval = 60

    /// Pure transform: decoded payload moments → drawable markers on the primary line.
    ///
    /// Four rules, each of which is a test in `OddsChartMomentsTests`:
    ///
    /// 1. **Unusable rows are dropped here and only here.** No timestamp we can parse,
    ///    or no label to say, and the row cannot be drawn or read aloud. This is the
    ///    single place that judgement is made; `GameMomentPoint` is all-optional
    ///    precisely so a bad row lands here instead of failing the whole decode.
    /// 2. **A moment outside the drawn range is dropped.** `filterPoints` narrows the
    ///    line under "Since Start"; without this rule a pregame moment would be
    ///    clamped onto the left edge and read as something that happened at first
    ///    pitch. Same test `visibleMarkers` applies to period gridlines.
    /// 3. **The y is a real snapshot, never an interpolation** (see `ChartMoment`).
    /// 4. **There is no confidence gate here.** `routes/events.py` already selects
    ///    `confidence >= 0.5` and honours the `moments:surface_enabled` kill switch.
    ///    A second threshold on the client would silently narrow a decision the
    ///    server owns and would need an App Store release to change; a 0.51 moment
    ///    draws, and a test pins that so nobody adds one.
    static func chartMoments(from moments: [GameMomentPoint]?,
                             points: [ChartDataPoint]) -> [ChartMoment] {
        guard let moments, !moments.isEmpty, !points.isEmpty else { return [] }
        // THE RANGE IS THE PRIMARY LINE'S, not every source's. A marker anchors to a
        // primary snapshot (`nearestSnapshot`), so bounding it by the union of all
        // sources would admit a moment that ESPN saw after our blend stopped and then
        // anchor it to the blend's last point — a clamp wearing an in-range check,
        // which is exactly what rule 2 exists to prevent. (The period gridlines below
        // legitimately use the full range: a RuleMark has no y to clamp.)
        let primary = primarySource(in: points)
        let primaryDates = points.filter { $0.source == primary }.map(\.date)
        guard let minDate = primaryDates.min(), let maxDate = primaryDates.max() else { return [] }

        let drawable: [ChartMoment] = moments.compactMap { raw in
            guard let ts = raw.ts, let date = ts.asDate else { return nil }
            guard let label = raw.label?.trimmingCharacters(in: .whitespacesAndNewlines),
                  !label.isEmpty else { return nil }
            guard date >= minDate, date <= maxDate else { return nil }
            guard let anchor = nearestSnapshot(to: date, in: points) else { return nil }
            return ChartMoment(
                date: date,
                label: label,
                probability: anchor.probability,
                probDelta: raw.probDelta,
                period: raw.period?.trimmingCharacters(in: .whitespacesAndNewlines)
            )
        }

        let sorted = drawable.sorted { $0.date < $1.date }
        guard sorted.count > MomentMarkerGeometry.maxMarkers else { return sorted }
        // Over the legibility ceiling: keep the biggest swings, then restore
        // chronological order so the strip still reads left-to-right as the game.
        let kept = sorted
            .sorted { abs($0.probDelta ?? 0) > abs($1.probDelta ?? 0) }
            .prefix(MomentMarkerGeometry.maxMarkers)
        return kept.sorted { $0.date < $1.date }
    }

    /// The one moment worth printing under the chart: the largest absolute swing.
    /// `nil` when nothing is drawable, which is the caption's cue to render no row at
    /// all — on #871 Alex ruled that nothing beats unhelpful, and a caption that says
    /// "no key moments" is the unhelpful thing.
    static func headlineMoment(in moments: [ChartMoment]) -> ChartMoment? {
        moments.max { abs($0.probDelta ?? 0) < abs($1.probDelta ?? 0) }
    }

    /// Kicker for the caption. One moment is not a comparison, so calling it the
    /// "biggest" would be a small lie about how much the chart knows.
    static func momentCaptionKicker(count: Int) -> String? {
        switch count {
        case 0: return nil
        case 1: return "Key moment"
        default: return "Biggest swing"
        }
    }

    /// Caption body: the period, when the server sent one, then the label it wrote.
    /// The label already carries the swing ("… — win prob +93.5 pts"), so nothing is
    /// recomputed or reworded on the client.
    static func momentCaptionText(for moment: ChartMoment) -> String {
        guard let period = moment.period, !period.isEmpty else { return moment.label }
        return "\(period) · \(moment.label)"
    }

    /// The moment a scrub is pointing at, or nil. Nearest wins, but only inside
    /// `momentMatchWindowSeconds` — beyond that the reader is looking at ordinary
    /// line, and naming a moment half a game away would be worse than silence.
    static func nearestMoment(to date: Date, in moments: [ChartMoment]) -> ChartMoment? {
        moments
            .min { abs($0.date.timeIntervalSince(date)) < abs($1.date.timeIntervalSince(date)) }
            .flatMap { abs($0.date.timeIntervalSince(date)) <= momentMatchWindowSeconds ? $0 : nil }
    }

    /// Latest real snapshot on the primary line (used for the resting accessibility
    /// read-out when nothing is scrubbed).
    ///
    /// #8652 — a tie on the latest stamp goes to the point drawn LAST: the line
    /// is drawn in point order, so that is the vertex it ends on. 15315984
    /// serves its terminal 0% at 03:38 after a 1% at the same minute, and
    /// `max(by:)` returns the FIRST of equal elements.
    static func latestPrimaryPoint(in points: [ChartDataPoint]) -> ChartDataPoint? {
        latestPoint(in: points, source: primarySource(in: points))
    }

    static func latestPoint(in points: [ChartDataPoint], source: String) -> ChartDataPoint? {
        var latest: ChartDataPoint?
        for point in points where point.source == source {
            if let l = latest, point.date < l.date { continue }
            latest = point
        }
        return latest
    }

    /// Human/VoiceOver read-out for a snapshot, in the SAME probability basis as
    /// the plotted line and axis labels (home %, away %, plus real game state).
    /// The percents are the readout card's — its point (`playPoint`) through its
    /// labels (`GamePlayCardView.printedLabels`) — so VoiceOver says ">99%" where
    /// the card prints it (a bare integer spoke a live 0.996 as "100%", #9015's
    /// class) and speaks no away number where the card withholds one (#5271).
    ///
    /// #9483 — with the chart's `context` it also says the reading's phase and
    /// when it was observed, as the card prints them: "Pregame" in place of a
    /// state on a reading before play began, "Final" on a finished line's
    /// settled end unless the state already says it, and the card's clock.
    /// Without one (callers that hold no chart) it reads as before.
    static func selectionReadout(for point: ChartDataPoint, homeShort: String, awayShort: String,
                                 moment: ChartMoment? = nil, gameFinished: Bool = false,
                                 sportKey: String? = nil,
                                 context: ChartReadoutContext9483? = nil) -> String {
        let play = playPoint(for: point, sportKey: sportKey)
        let printed = GamePlayCardView.printedLabels(home: play.homeProb, away: play.awayProb,
                                                     gameFinished: gameFinished)
        let phase = context?.phase(at: point.date, probability: point.probability)
        var parts = ["\(homeShort) \(printed.home)"]
        if let away = printed.away { parts.append("\(awayShort) \(away)") }
        if phase == .pregame { parts.append(ChartReadoutPhase9483.pregame.word) }
        if let hs = point.homeScore, let a = point.awayScore { parts.append("score \(hs)–\(a)") }
        if phase != .pregame {
            if let period = point.period, !period.isEmpty { parts.append(period) }
            if let clock = point.clock, !clock.isEmpty { parts.append(clock) }
        }
        func saysFinal(_ text: String?) -> Bool {
            text?.localizedCaseInsensitiveContains("final") == true
        }
        if phase == .final, !saysFinal(point.period), !saysFinal(point.clock) {
            parts.append(ChartReadoutPhase9483.final.word)
        }
        if let context { parts.append(context.spokenTime(point.date)) }
        // The cause goes LAST: a VoiceOver reader wants the number first and the
        // story after it, the same order the sighted reader gets from the line and
        // then the caption.
        if let moment { parts.append(moment.label) }
        return parts.joined(separator: ", ")
    }

    /// Accessibility value for the chart: the scrubbed snapshot when one is
    /// selected, else the latest primary snapshot. Always the 0–100 basis.
    /// #9185 — on the series the readout card reads (`readoutSource`), so the
    /// fullscreen chart's lone venue line is spoken as it is printed; before,
    /// VoiceOver said "No probability data" under a card showing 67% – 33%.
    static func accessibilityValue(dataPoints: [ChartDataPoint], selectedDate: Date?,
                                   homeShort: String, awayShort: String,
                                   moments: [ChartMoment] = [],
                                   pageGaveCard: Bool = true,
                                   gameFinished: Bool = false,
                                   sportKey: String? = nil,
                                   context: ChartReadoutContext9483? = nil) -> String {
        let source = readoutSource(in: dataPoints, pageGaveCard: pageGaveCard)
            ?? primarySource(in: dataPoints)
        let point: ChartDataPoint?
        var moment: ChartMoment?
        if let selectedDate {
            point = nearestSnapshot(to: selectedDate, in: dataPoints, source: source)
            moment = nearestMoment(to: selectedDate, in: moments)
        } else {
            point = latestPoint(in: dataPoints, source: source)
        }
        guard let point else { return "No probability data" }
        return selectionReadout(for: point, homeShort: homeShort, awayShort: awayShort,
                                moment: moment, gameFinished: gameFinished, sportKey: sportKey,
                                context: context)
    }

    // MARK: - Game State Enrichment

    /// One observation of game state, from either series that observes it.
    /// `rank` breaks a timestamp tie: a `score_history` row (0) is folded
    /// before an ESPN row (1), so a score sighting replaces an ESPN score only
    /// when it is strictly newer — the web's `foldScoreObservations` rule.
    fileprivate struct ObservedStateRow {
        let date: Date
        let rank: Int
        let homeScore: Int?
        let awayScore: Int?
        let period: String?
        let clock: String?
    }

    /// Enrich chart data points with game state (score, period, clock, scoring play)
    /// by matching against ESPN history, the served score history and scoring
    /// plays, then forward-filling.
    /// Static and internal (was a private instance method) so #925's dating of
    /// carried state can be pinned on the exact shape it runs on.
    static func enrichWithGameState(_ points: [ChartDataPoint], history: EventHistoryResponse) -> [ChartDataPoint] {
        enrichWithGameState(points, index: GameStateIndex(history))
    }

    /// The payload's state observations and scoring plays, parsed and sorted:
    /// everything `enrichWithGameState` reads from the payload. #10090 — a
    /// value of its own so the chart builds it once per payload, not once per
    /// pushed frame.
    struct GameStateIndex {
        fileprivate let stateRows: [ObservedStateRow]
        fileprivate let playsByTime: [(date: Date, play: ScoringPlay)]

        init(_ history: EventHistoryResponse) {
            // Build one time-indexed lookup of every state observation.
            //
            // #8565 — `score_history` is a score observation like an ESPN row,
            // dated by its own timestamp. Since #8501 the server stamps each scoring
            // play at the FIRST served sighting of its post-play score across BOTH
            // series; reading ESPN alone left a play stamped from `score_history`
            // on a point still carrying the score from before it (15315984: the
            // 17–34 touchdown at 03:28:17 beside 17–27, ESPN uncaptured between
            // 03:27:17 and 03:31:17). Same contract as the web (`lib/chartGameState.ts`).
            var stateRows: [ObservedStateRow] = []
            for ep in history.espnHistory ?? [] {
                if let date = ep.timestamp.asDate {
                    stateRows.append(ObservedStateRow(
                        date: date, rank: 1, homeScore: ep.homeScore, awayScore: ep.awayScore,
                        period: ep.period, clock: ep.gameClock))
                }
            }
            for sh in history.scoreHistory ?? [] {
                if let date = sh.timestamp.asDate {
                    stateRows.append(ObservedStateRow(
                        date: date, rank: 0, homeScore: sh.homeScore, awayScore: sh.awayScore,
                        period: nil, clock: nil))
                }
            }
            stateRows.sort { ($0.date, $0.rank) < ($1.date, $1.rank) }
            self.stateRows = stateRows

            // Build scoring plays lookup
            var playsByTime: [(date: Date, play: ScoringPlay)] = []
            for sp in history.scoringPlays ?? [] {
                if let ts = sp.timestamp, let date = ts.asDate {
                    playsByTime.append((date, sp))
                }
            }
            playsByTime.sort { $0.date < $1.date }
            self.playsByTime = playsByTime
        }
    }

    static func enrichWithGameState(_ points: [ChartDataPoint], index: GameStateIndex) -> [ChartDataPoint] {
        let stateRows = index.stateRows
        let playsByTime = index.playsByTime

        // Sort points by time for forward-fill
        var sorted = points.sorted { $0.date < $1.date }
        var lastScore: (home: Int, away: Int)?
        var lastPeriod: String?
        var lastClock: String?
        // #925 — THREE observation clocks, one per field the readout prints,
        // because the three are observed by different rows: MLB serves
        // `period: null` on most ESPN rows (a score row must not refresh the
        // AGE of a half-inning last seen minutes earlier), and a clock-only
        // row is the normal mid-period shape (it must not refresh the age of
        // the period it never saw). Same contract as the web's
        // `carryGameStateForward` (`lib/chartGameState.ts`).
        var lastPeriodObservedAt: Date?
        var lastClockObservedAt: Date?
        var lastScoreObservedAt: Date?
        /// Cursor into `stateRows`: every row strictly before the current
        /// point's cutoff has already been folded into the accumulators above.
        var rowIdx = 0
        /// #8565 — indices into `playsByTime` some point has already seen.
        var attachedPlays = Set<Int>()

        for i in sorted.indices {
            let pointDate = sorted[i].date

            // The latest ESPN row this point may read. Rows up to the END OF
            // THE POINT'S OWN MINUTE count as this point's observation (the
            // web keys its rows by minute and calls a same-minute row exact by
            // construction); a row in a LATER minute never reaches an earlier
            // point. The +90s look-ahead this replaces let a first observation
            // at 20:32:30 stand, unmarked and exact, on the 20:31:00 price —
            // a state nobody had seen yet, at a minute the reader can tell
            // apart (codex 2026-09-23 correction).
            let cutoff = Self.observationCutoff(for: pointDate)

            // EVERY row this point may read, not just the newest one. The three
            // `last*` values above are ACCUMULATORS — each field keeps the last
            // row that actually carried it — so every row has to be walked for
            // them to accumulate. Sampling only `stateRows.last(where:)` reads
            // one row per point and silently drops every row that falls BETWEEN
            // two points, which is most of them: prices are sparser than ESPN
            // rows, and the rows that go missing are exactly the ones this ship
            // is about (a score-only row is the common MLB shape, so the period
            // seen three minutes earlier never reached the accumulator and the
            // reader got NO half-inning at all rather than a dated one).
            // Points and rows are both sorted ascending and `cutoff` rises with
            // them, so one cursor over the rows visits each exactly once.
            while rowIdx < stateRows.count, stateRows[rowIdx].date < cutoff {
                let row = stateRows[rowIdx]
                if let hs = row.homeScore {
                    lastScore = (hs, row.awayScore ?? lastScore?.away ?? 0)
                    // A row that REPEATS the score is still an observation of it.
                    lastScoreObservedAt = row.date
                }
                if let p = row.period, !p.isEmpty {
                    lastPeriod = p
                    lastPeriodObservedAt = row.date
                }
                if let c = row.clock, !c.isEmpty {
                    lastClock = c
                    lastClockObservedAt = row.date
                }
                rowIdx += 1
            }

            // Forward-fill game state, each field dated by the row that saw IT.
            sorted[i].homeScore = lastScore?.home
            sorted[i].awayScore = lastScore?.away
            sorted[i].period = lastPeriod
            sorted[i].clock = lastClock
            sorted[i].periodObservedAt = lastPeriod == nil ? nil : lastPeriodObservedAt
            sorted[i].clockObservedAt = lastClock == nil ? nil : lastClockObservedAt
            sorted[i].scoreObservedAt = lastScore == nil ? nil : lastScoreObservedAt
            sorted[i].periodApprox = Self.carriedStateIsApproximate(pointDate: pointDate, observedAt: sorted[i].periodObservedAt)
            sorted[i].clockApprox = Self.carriedStateIsApproximate(pointDate: pointDate, observedAt: sorted[i].clockObservedAt)
            sorted[i].scoreApprox = Self.carriedStateIsApproximate(pointDate: pointDate, observedAt: sorted[i].scoreObservedAt)

            // #8565 — a play attaches only to a point that has already SEEN it:
            // the play's stamp is inside the point's cutoff (its own minute or
            // earlier), so the score folded above includes the play. The old
            // nearest-within-60s rule put the play on the minute before it too,
            // beside the score it had just changed. Latest such play wins.
            if let j = playsByTime.lastIndex(where: {
                $0.date < cutoff && pointDate.timeIntervalSince($0.date) < momentMatchWindowSeconds
            }) {
                sorted[i].scoringPlay = playsByTime[j].play
                attachedPlays.insert(j)
            }
        }

        // A play no point has seen yet — the last thing the series saw — falls
        // back to the points just before its minute, so the marker is not lost
        // (the web's `attachScoringPlays` fallback, same window).
        for (j, entry) in playsByTime.enumerated() where !attachedPlays.contains(j) {
            let playMinute = observationCutoff(for: entry.date).addingTimeInterval(-60)
            for i in sorted.indices where sorted[i].scoringPlay == nil
                && sorted[i].date < playMinute
                && entry.date.timeIntervalSince(sorted[i].date) < momentMatchWindowSeconds {
                sorted[i].scoringPlay = entry.play
            }
        }

        return sorted
    }

    /// #925 — the first instant an ESPN row is TOO NEW for a point to read:
    /// the start of the minute after the point's own. A row inside the point's
    /// minute is the same observation at the chart's resolution; a row in the
    /// next minute is a later observation and belongs to later points.
    static func observationCutoff(for pointDate: Date) -> Date {
        let minute = floor(pointDate.timeIntervalSince1970 / 60) * 60
        return Date(timeIntervalSince1970: minute + 60)
    }

    /// #925 — is a field on a point CARRIED from an older observation?
    ///
    /// The row that supplied the field is `observedAt`; the point the reader is
    /// scrubbing is `pointDate`. Sixty seconds is the chart's own resolution
    /// (the web keys its rows by minute and calls a same-minute carry exact by
    /// construction). No observation at all is not "approximate": there is
    /// nothing to be stale about (a late first observation leaves the minutes
    /// before it with no state, not with a doubtful one).
    static let carriedStateApproximateAfterSeconds: TimeInterval = 60

    static func carriedStateIsApproximate(pointDate: Date, observedAt: Date?) -> Bool {
        guard let observedAt else { return false }
        return pointDate.timeIntervalSince(observedAt) >= carriedStateApproximateAfterSeconds
    }

    /// One chart point as the readout prints it — the scrubbed moment and the
    /// resting one (#8652) are the same read of the same kind of point.
    ///
    /// #9483 — `context` names the reading's phase on the card's badge.
    static func playPoint(for point: ChartDataPoint, sportKey: String?,
                          context: ChartReadoutContext9483? = nil) -> GamePlayPoint {
        GamePlayPoint(
            timestamp: point.date.ISO8601Format(),
            homeProb: point.probability,
            // #5271 — nil on a draw-priced sport rather than the complement.
            awayProb: DrawPricedWinner.printablePair(
                away: 1.0 - point.probability,
                home: point.probability,
                sport: sportKey)?.away,
            homeScore: point.homeScore,
            awayScore: point.awayScore,
            period: point.period,
            clock: point.clock,
            scoringPlay: point.scoringPlay,
            periodObservedAt: point.periodObservedAt,
            clockObservedAt: point.clockObservedAt,
            scoreObservedAt: point.scoreObservedAt,
            periodApprox: point.periodApprox,
            clockApprox: point.clockApprox,
            scoreApprox: point.scoreApprox,
            phase: context?.phase(at: point.date, probability: point.probability)
        )
    }

    /// #8652 — the readout's resting moment: the last point of the line this
    /// chart DRAWS (the primary series, after the finished-game clip and the
    /// window), read exactly as a scrub to the line's end reads it. The page's
    /// own last point took its number from the newest point of ANY source, so
    /// on Liberty's final (build 23) a late venue print at 31% sat above a blend
    /// line that ended at 0. Nil when there is no primary line to end on; the
    /// page's point stands then.
    static func restingPlayPoint(in points: [ChartDataPoint], sportKey: String?) -> GamePlayPoint? {
        latestPrimaryPoint(in: points).map { playPoint(for: $0, sportKey: sportKey) }
    }

    /// #9185 — where the FULLSCREEN card rests when it is the chart's own card
    /// (the page gave none, so there is no page point for #8652's nil to keep).
    /// The primary line's end first; failing that, the chart's ONE drawn line:
    /// DPR Korea v Spain (15318006) drew a lone Polymarket line and printed no
    /// number, because `primarySource` names a series the payload does not
    /// carry. Two or more unblended lines still rest on nothing — picking one
    /// venue's number is the comparison "the blend is the product" rules out.
    static func fullscreenRestingPoint(in points: [ChartDataPoint], sportKey: String?,
                                       pageGaveCard: Bool,
                                       context: ChartReadoutContext9483? = nil) -> GamePlayPoint? {
        guard let source = readoutSource(in: points, pageGaveCard: pageGaveCard) else { return nil }
        return latestPoint(in: points, source: source)
            .map { playPoint(for: $0, sportKey: sportKey, context: context) }
    }

    /// #9185 — the ONE series a readout card reads, resting AND scrubbing. The
    /// resting number used to fall back to a lone venue line while the scrub
    /// still looked up only the primary one, so on 15318006 the crosshair moved
    /// and the number stayed on the latest print. The primary line when it is
    /// drawn; the chart's one line only for the fullscreen chart's own card;
    /// otherwise nothing.
    static func readoutSource(in points: [ChartDataPoint], pageGaveCard: Bool) -> String? {
        let primary = primarySource(in: points)
        if points.contains(where: { $0.source == primary }) { return primary }
        guard !pageGaveCard else { return nil }
        let drawn = defaultVisibleSources(in: points)
        return drawn.count == 1 ? drawn.first : nil
    }

    // MARK: - Source Styling

    private func colorForSource(_ source: String, sources: [String: WinProbSourceInfo]) -> Color {
        let hasAggregate = vm.history?.aggregateLine != nil && isMultiSource(vm.history!)
        let baseColor: Color

        switch source {
        // #11356 — the blend's one identity on every chart state: the existing
        // emerald (#059669, web emerald-600), never a team colour.
        case "aggregate": return Color(hex: "#059669") // Emerald green, always full opacity
        case "consensus": baseColor = teamColors?.home ?? .blue
        default:
            if let info = sources[source], let hex = info.color {
                baseColor = Color(hex: hex)
            } else {
                // Fallback colors for known sources
                switch source {
                case "espn": baseColor = .orange
                case "bainluck_model": baseColor = .purple
                case "kalshi": baseColor = Color(hex: "#22c55e")
                case "polymarket": baseColor = Color(hex: "#3b82f6")
                case "mlb": baseColor = Color(hex: "#0d9488")
                default: baseColor = .gray
                }
            }
        }

        // When aggregate is present, secondary sources render at reduced opacity
        // to match web behavior where non-primary lines are semi-transparent.
        // #11356 — they are drawn only once the reader opens Sources, which is
        // asking to see them, so they are legible there (web: 0.85) while the
        // blend's full-opacity, heavier line stays the one being followed.
        return hasAggregate ? baseColor.opacity(0.85) : baseColor
    }

    private func strokeStyleForSource(_ source: String, sources: [String: WinProbSourceInfo]) -> StrokeStyle {
        Self.strokeStyle(source: source,
                         isModel: sources[source]?.type == "model",
                         hasAggregate: vm.history?.aggregateLine != nil && isMultiSource(vm.history!),
                         differentiateWithoutColor: differentiateWithoutColor)
    }

    /// #10090 / #11105 — every line joins its segments ROUND. The default
    /// miter join (limit 10) turns a tiny real reversal between two close
    /// vertices into a needle many times taller than the move; a round join
    /// draws each wiggle at its true height, as the live tail
    /// (`LiveChartEdgeMarker`) already does. Every line keeps the default
    /// BUTT cap: a round cap pushes each run half a line width past its end,
    /// closing short capture holes (#7878) and starting the line before its
    /// first observation; the live tail already rounds its own end.
    static func strokeStyle(
        source: String,
        isModel: Bool,
        hasAggregate: Bool,
        differentiateWithoutColor: Bool = false
    ) -> StrokeStyle {
        if source == "aggregate" {
            // Meta-aggregate across all sources — boldest line
            return StrokeStyle(lineWidth: 3.0, lineJoin: .round)
        }
        if source == "consensus" {
            // If aggregate exists, consensus is secondary: regular weight,
            // same as other sources. Sportsbooks-only: consensus is the
            // primary line.
            let dash: [CGFloat] = (differentiateWithoutColor && hasAggregate) ? [10, 3] : []
            return StrokeStyle(lineWidth: hasAggregate ? 1.5 : 2.5, lineJoin: .round, dash: dash)
        }
        // Model sources get dashed lines, thinner
        if isModel {
            return StrokeStyle(lineWidth: 1.5, lineJoin: .round, dash: [5, 3])
        }
        if differentiateWithoutColor {
            switch source.lowercased() {
            case "kalshi":
                return StrokeStyle(lineWidth: 1.5, lineJoin: .round, dash: [6, 3])
            case "polymarket":
                return StrokeStyle(lineWidth: 1.5, lineJoin: .round, dash: [2, 2])
            case "espn":
                return StrokeStyle(lineWidth: 1.5, lineJoin: .round, dash: [8, 3, 2, 3])
            case "mlb":
                return StrokeStyle(lineWidth: 1.5, lineJoin: .round, dash: [4, 2])
            default:
                let dash = DifferentiateWithoutColorSupport.seriesDash(
                    index: DifferentiateWithoutColorSupport.sourceIndex(for: source),
                    enabled: true
                )
                return StrokeStyle(lineWidth: 1.5, lineJoin: .round, dash: dash)
            }
        }
        // Market sources (Kalshi, Polymarket) — thin solid
        return StrokeStyle(lineWidth: 1.5, lineJoin: .round)
    }

    private func displayNameForSource(_ source: String, sources: [String: WinProbSourceInfo]) -> String {
        // Aggregate line — just "Bain Luck" with no type suffix (matches web)
        if source == "aggregate" { return "Bain Luck" }

        // Resolve display name
        let name: String
        let type: String
        switch source {
        case "consensus":
            name = "Sportsbook Consensus"
            type = "market"
        default:
            name = sources[source]?.displayName ?? fallbackDisplayName(source)
            type = sources[source]?.type ?? fallbackType(source)
        }

        // Add type suffix like web: "Kalshi (market)", "ESPN (model)"
        return "\(name) (\(type))"
    }

    /// Fallback display names matching web's FALLBACK_SOURCE_CONFIG
    private func fallbackDisplayName(_ source: String) -> String {
        switch source {
        case "espn": return "ESPN"
        case "stat_model", "bainluck_model": return "Statistical Model"
        case "kalshi": return "Kalshi"
        case "polymarket": return "Polymarket"
        case "mlb": return "MLB Model"
        default: return source.capitalized
        }
    }

    /// Fallback source types matching web's FALLBACK_SOURCE_CONFIG
    private func fallbackType(_ source: String) -> String {
        switch source {
        case "espn", "stat_model", "bainluck_model", "mlb":
            return "model"
        case "kalshi", "polymarket":
            return "market"
        default:
            return "model"
        }
    }

    // MARK: - X-Axis Domain

    /// Compute x-axis domain. Uses forcedDomain when available for chart alignment.
    /// #4974 — `checkpointDates` (the drawn checkpoints) join the natural domain.
    private func xAxisDomain(for dataPoints: [ChartDataPoint], checkpointDates: [Date] = []) -> ClosedRange<Date> {
        if let forced = forcedDomain { return forced }
        guard let natural = Self.naturalDomain(of: dataPoints.map(\.date) + checkpointDates) else {
            let now = Date()
            return now...now
        }
        return natural
    }

    /// The unforced domain over `dates`, padded 2% (at least a minute) each
    /// side; nil for no dates.
    static func naturalDomain(of dates: [Date]) -> ClosedRange<Date>? {
        guard let minDate = dates.min(), let maxDate = dates.max() else { return nil }
        let range = maxDate.timeIntervalSince(minDate)
        let padding = max(range * 0.02, 60)
        return minDate.addingTimeInterval(-padding)...maxDate.addingTimeInterval(padding)
    }

    /// The exact closed date span covered by the drawn data (`min...max`),
    /// without axis padding; nil for no dates.
    static func dataDateRange(of dates: [Date]) -> ClosedRange<Date>? {
        guard let minDate = dates.min(), let maxDate = dates.max() else { return nil }
        return minDate...maxDate
    }

    // MARK: - X-Axis Ticks

    /// How to tick and label the time axis for one chart domain.
    ///
    /// The axis used to hard-code a 15/30/**60**-minute stride and an
    /// `hour().minute()` label, whatever the span. That is fine for the case it
    /// was written against — a three-hour game — and unreadable for anything
    /// else: an UPCOMING match carries hours of pre-match history, so Alex's
    /// Shelton–Shapovalov page (24 + 47 points over a **17-hour** span, measured
    /// 2026-09-03) drew ~18 hourly labels of the form "11:18 PM" into ~350 points
    /// of width, which overprint into a smear. It also never named a day, so a
    /// domain crossing midnight labelled two different days identically.
    ///
    /// So the stride is chosen from the domain: the smallest natural interval
    /// whose tick count fits the label's own budget (short labels tolerate more
    /// ticks than "Wed 6 AM" does), and the label carries a weekday exactly when
    /// the domain spans more than one calendar day. No smoothing, no invented
    /// points — this is labelling only.
    struct XAxisPlan: Equatable {
        enum LabelStyle: Equatable {
            /// "6:45 PM" — within one day, ticks finer than an hour.
            case timeOfDay
            /// "6 PM" — within one day, hourly or coarser ticks.
            case hourOfDay
            /// "Wed 6 PM" — the domain spans more than one calendar day, hourly
            /// or coarser ticks.
            case dayAndHour
            /// "Wed 6:45 PM" — spans days AND ticks finer than an hour.
            ///
            /// #3269. Without this style a sub-hour stride across midnight took
            /// `dayAndHour` and dropped the minutes, so two different ticks
            /// printed the same label: MEASURED on 15302915 (the Yankees @
            /// Padres walk-off, 9:40 PM - 12:15 AM) the axis read
            /// **Fri 9 PM · Fri 10 PM · Fri 11 PM · Fri 11 PM** at 45-minute
            /// ticks. A duplicate label is the same lie as a wrong one.
            case dayAndTime
            /// "Sep 3" — the domain spans days, ticks a day or coarser.
            case calendarDay
            /// "Sep 2026" — ticks a season or coarser, where a bare "Sep 3"
            /// would repeat itself a year apart.
            case monthAndYear
        }

        let component: Calendar.Component
        let count: Int
        let labelStyle: LabelStyle
        var timeZone: TimeZone = .autoupdatingCurrent

        var format: Date.FormatStyle {
            format(in: timeZone)
        }

        func format(in timeZone: TimeZone) -> Date.FormatStyle {
            var style: Date.FormatStyle
            switch labelStyle {
            case .timeOfDay: style = .dateTime.hour().minute()
            case .hourOfDay: style = .dateTime.hour()
            case .dayAndHour: style = .dateTime.weekday(.abbreviated).hour()
            case .dayAndTime: style = .dateTime.weekday(.abbreviated).hour().minute()
            case .calendarDay: style = .dateTime.month(.abbreviated).day()
            case .monthAndYear: style = .dateTime.month(.abbreviated).year()
            }
            style.timeZone = timeZone
            return style
        }
    }

    /// Candidate strides, coarsening. `seconds` is nominal (used only to estimate
    /// a tick count); the axis itself strides by the calendar component, so DST
    /// and month length stay the calendar's problem, not ours.
    ///
    /// The 20- and 45-minute rungs are there because the geometric fit needs
    /// somewhere to land. Without them the ladder jumps 30 → 60 minutes, and a
    /// 2½-hour game — the most common chart in the app — falls off the 30-minute
    /// rung and lands on hours: MEASURED on 15302914 (Arizona @ Houston, 155
    /// minutes), the axis went from six colliding labels to `9 PM · 10 PM`, two
    /// labels for a whole game. 45-minute ticks put four back, with the minutes
    /// they are actually read for.
    private static let xAxisStrides: [(component: Calendar.Component, count: Int, seconds: TimeInterval)] = [
        (.minute, 5, 300), (.minute, 10, 600), (.minute, 15, 900), (.minute, 20, 1200),
        (.minute, 30, 1800), (.minute, 45, 2700),
        (.hour, 1, 3600), (.hour, 2, 7200), (.hour, 3, 10800), (.hour, 4, 14400),
        (.hour, 6, 21600), (.hour, 8, 28800), (.hour, 12, 43200),
        (.day, 1, 86400), (.day, 2, 172800), (.day, 3, 259200), (.day, 4, 345600), (.day, 7, 604800),
        (.day, 14, 1209600), (.day, 30, 2592000), (.day, 60, 5184000),
        (.day, 90, 7776000), (.day, 180, 15552000), (.day, 365, 31536000),
    ]

    /// How many labels of each style fit legibly at 9pt across a phone-width
    /// chart. Longer labels get a smaller budget — that is the whole mechanism
    /// that stops the smear.
    ///
    /// This is the FALLBACK budget, used only when the plot's width has not been
    /// measured yet (the first frame, and any caller that has no geometry). Once
    /// a width is known the fit is geometric — see `xAxisFits` — because a count
    /// budget cannot know that #3237 moved the end labels.
    private static func maxTicks(for style: XAxisPlan.LabelStyle) -> Int {
        switch style {
        case .timeOfDay: return 6
        case .hourOfDay: return 6
        case .dayAndHour: return 5
        case .dayAndTime: return 4
        case .calendarDay: return 6
        case .monthAndYear: return 5
        }
    }

    /// The widest label a style can print, in points, at the axis's own 9pt font.
    ///
    /// MEASURED, not estimated. `OddsChartAxisFitTests` re-renders every label
    /// each style can produce — every hour × minute, every weekday, every month —
    /// with the real font and fails if any is wider than the number here. A
    /// guessed budget is what put a wrong time on the axis (see `xAxisFits`), so
    /// this one is re-measured by the suite on every run.
    ///
    /// The date formats follow the DEVICE's locale, not the app's copy, so the
    /// measurement covers a locale set rather than `en_US` alone: German is the
    /// widest of them at both coarse styles ("04 Uhr", "28. Sept." against "4 AM"
    /// and "Sep 28"). Pinning the widest costs an English reader about one label
    /// on a multi-week chart and is the cheap direction to be wrong in — the
    /// alternative is a German reader getting the collision this fix exists to
    /// remove.
    static func xAxisLabelWidth(for style: XAxisPlan.LabelStyle) -> CGFloat {
        switch style {
        case .timeOfDay: return 41     // "12:30 PM"
        case .hourOfDay: return 31     // "04 Uhr"
        case .dayAndHour: return 50    // "Wed 12 AM"
        case .dayAndTime: return 63    // "Mo, 10:58 Uhr"
        case .calendarDay: return 40   // "28. Sept."
        case .monthAndYear: return 49  // "Sept. 2026"
        }
    }

    /// Ink-free space required between two neighbouring labels, in points.
    static let xAxisLabelMinGap: CGFloat = 6

    /// The tick spacing, in points, that an axis of `labelCount` labels of this
    /// width needs before two of them touch.
    ///
    /// **The END pairs are the binding constraint, and #3237 is why.** Every
    /// interior label is CENTRED on its tick, so two neighbours clear each other
    /// at `width + gap` of spacing. The first and last labels are anchored
    /// INWARD — the first grows right from its tick, the last grows left — so the
    /// pair at each end needs *half a label more*: `1.5 × width + gap`. When
    /// there are only two labels, both are end labels and they grow towards each
    /// other, so that pair needs `2 × width + gap`.
    ///
    /// The count budget this replaced was calibrated for centred labels, before
    /// the anchors moved. MEASURED on the live Ball State @ Ohio State chart
    /// (14793398, 2026-09-05 10:16 PT): a 47-minute domain took the 10-minute
    /// stride, 62pt of spacing, and 41pt labels — comfortable for a centred pair
    /// (47pt needed) and 3pt short for the anchored end pair (68pt needed). The
    /// phone drew `12:30 PM` and `12:40 PM` with their ink touching, and the "1"
    /// of the second label disappeared into the "M" of the first: the axis read
    /// **12:30 PM · 2:40 PM · 12:50 PM**, a time that never happened.
    ///
    /// This is 024's own lesson applied to itself — a rule that MOVES an element
    /// invalidates every spacing decision taken before the move.
    static func xAxisRequiredSpacing(labelWidth: CGFloat, labelCount: Int) -> CGFloat {
        if labelCount <= 2 { return 2 * labelWidth + xAxisLabelMinGap }
        return 1.5 * labelWidth + xAxisLabelMinGap
    }

    /// Does a stride's labels clear each other across a plot this wide?
    ///
    /// `intervals` is the nominal tick count (`duration / strideSeconds`), the
    /// same estimate the stride ladder uses. Nothing here moves a tick or a
    /// domain — it only decides which stride is coarse enough to label.
    ///
    /// **The count charged here is the SMALLEST the stride can draw, and #3400 is
    /// why.** `xAxisRequiredSpacing` gets *cheaper* as the count grows: three
    /// labels have a centred interior one and cost `1.5 × width`, two are both
    /// end labels growing towards each other and cost `2 × width`. So the
    /// optimistic count is the unsafe one, and a nominal `intervals` in **[2, 3)**
    /// is exactly where the drawn count is genuinely ambiguous — the axis draws
    /// two ticks or three depending on where the stride's origin falls relative
    /// to the domain's edges, which is the charting framework's business, not
    /// ours. `floor(intervals) + 1` assumed three every time and charged the
    /// interior rate for an axis that drew two.
    ///
    /// MEASURED on two LIVE US Open charts, master `79f34e4e`, iPhone 17 at
    /// 3.0px/pt, plot width 302.7pt: 15304537 (Tabilo v Zverev) took the
    /// 30-minute stride at 103.7pt of spacing and 15304445 (Tien v Mensik) the
    /// 45-minute stride at 119.3pt, both against the 132pt an end pair needs.
    /// Both drew two ticks and printed `Sat 11:08SPaMt 11:38 PM` — one smear
    /// where two times belong. On the same build 15293316 (Atlante v Atlas) had
    /// 145.3pt and cleared, so the requirement was never wrong; the count was.
    ///
    /// Charging `floor` costs at most half a label width on a domain that would
    /// have drawn three, and only inside that one band — the conservative
    /// direction, for the same reason `xAxisLabelWidth` pins the widest locale.
    ///
    /// `labelScale` is the axis font's size over the 9pt the widths were measured
    /// at (#4445): a chart whose dates grow with the reader's text size charges
    /// each label its grown width, so the ticks thin out instead of the labels
    /// colliding. 1 — every game chart — is the unchanged rule.
    static func xAxisFits(
        intervals: Double, plotWidth: CGFloat, style: XAxisPlan.LabelStyle,
        labelScale: CGFloat = 1
    ) -> Bool {
        guard plotWidth > 0 else { return false }
        guard intervals > 0 else { return true }
        let spacing = plotWidth / CGFloat(intervals)
        let labelCount = Int(intervals.rounded(.down))
        return spacing >= xAxisRequiredSpacing(
            labelWidth: xAxisLabelWidth(for: style) * max(labelScale, 1),
            labelCount: labelCount)
    }

    /// Which label a stride needs.
    ///
    /// The rule underneath all four cases is that **no two ticks may print the
    /// same label**: a label must carry every field that changes between
    /// neighbouring ticks. So minutes appear exactly when the stride is
    /// sub-hourly (in or out of one day), the weekday appears exactly when the
    /// domain crosses one, and the year appears once the ticks are far enough
    /// apart that a month-and-day would come round again (#3269).
    private static func labelStyle(
        strideSeconds: TimeInterval, spansMultipleDays: Bool
    ) -> XAxisPlan.LabelStyle {
        if strideSeconds >= 180 * 86400 { return .monthAndYear }
        if strideSeconds >= 86400 { return .calendarDay }
        if spansMultipleDays { return strideSeconds < 3600 ? .dayAndTime : .dayAndHour }
        return strideSeconds < 3600 ? .timeOfDay : .hourOfDay
    }

    /// Pick the finest stride whose labels still fit. Falls through to the
    /// coarsest candidate for a domain wider than a month, so a chart always has
    /// an axis — an unlabelled axis is not an improvement on a crowded one.
    ///
    /// `plotWidth` is the drawn plot area's width in points, measured by the
    /// chart itself. Pass 0 (the default) when it is not known yet: the fit then
    /// falls back to the per-style count budget, which is what every caller used
    /// before the geometry was available.
    ///
    /// `labelScale` > 1 is a chart drawing its dates larger than 9pt (#4445); both
    /// the geometric fit and the count budget charge the larger labels.
    static func xAxisPlan(
        for domain: ClosedRange<Date>, plotWidth: CGFloat = 0,
        calendar: Calendar = .current, labelScale: CGFloat = 1
    ) -> XAxisPlan {
        let duration = max(domain.upperBound.timeIntervalSince(domain.lowerBound), 0)
        let spansMultipleDays = !calendar.isDate(
            domain.lowerBound, inSameDayAs: domain.upperBound)

        for candidate in xAxisStrides {
            let style = labelStyle(
                strideSeconds: candidate.seconds, spansMultipleDays: spansMultipleDays)
            let ticks = duration / candidate.seconds
            let fits = plotWidth > 0
                ? xAxisFits(
                    intervals: ticks, plotWidth: plotWidth, style: style,
                    labelScale: labelScale)
                : ticks <= Double(maxTicks(for: style)) / Double(max(labelScale, 1))
            if fits {
                return XAxisPlan(
                    component: candidate.component, count: candidate.count,
                    labelStyle: style, timeZone: calendar.timeZone)
            }
        }
        let last = xAxisStrides[xAxisStrides.count - 1]
        return XAxisPlan(
            component: last.component, count: last.count,
            labelStyle: .calendarDay, timeZone: calendar.timeZone)
    }

    /// The width a chart's time axis is PLANNED on (#1833): its own plot, capped
    /// by the narrowest inline plot on the page so stacked charts sharing one
    /// `forcedDomain` also share one stride. Either input at `0` means "not
    /// measured" and falls back to the other — never to a zero width, which
    /// `xAxisPlan` would read as "use the count budget".
    static func axisPlanWidth(own: CGFloat, pageNarrowest: CGFloat) -> CGFloat {
        guard pageNarrowest > 0 else { return own }
        guard own > 0 else { return pageNarrowest }
        return min(own, pageNarrowest)
    }

    /// The instants a plan ticks at (#8481): the domain's first whole
    /// `component` (the minute, hour or day it opens in, rounded up), then every
    /// `count` of them while inside the domain.
    ///
    /// These used to be the framework's (`.stride(by:count:)`), which left the
    /// labels drawn in `ChartTimeAxisLabels` unable to know where the gridlines
    /// were. Rounding to the component and no further is what the framework
    /// drew on Alex's installed build — Brewers @ Phillies opened at 3:05 PM and
    /// ticked 3:05 · 3:15 · 3:25 · 3:35 · 3:45, the sequence #1833 accepted on
    /// both charts — so owning the ticks does not move a single one.
    static func xAxisTicks(
        for domain: ClosedRange<Date>, plan: XAxisPlan, calendar: Calendar = .current
    ) -> [Date] {
        guard plan.count > 0,
              let opening = calendar.dateInterval(of: plan.component, for: domain.lowerBound)
        else { return [] }
        let first = opening.start == domain.lowerBound ? opening.start : opening.end
        var ticks: [Date] = []
        // Bounded so no domain can spin this: the coarsest rung already fits a
        // year into a handful of ticks.
        for step in 0..<200 {
            guard let tick = calendar.date(
                byAdding: plan.component, value: step * plan.count, to: first),
                  tick <= domain.upperBound else { break }
            ticks.append(tick)
        }
        return ticks
    }

    /// Multi-day ranges retain their opening and closing dates. Thin interior
    /// labels against the same measured widths and edge clamps as the renderer;
    /// do not move data, the domain, or short-game clock ticks.
    ///
    /// When `dataRange` is given, closing and generated ticks are bounded to
    /// `dataRange` so padding beyond the last drawn point (e.g. +2% on an
    /// "All" range) never labels a future/post-game date that was never drawn.
    static func xAxisContextTicks(
        for domain: ClosedRange<Date>, plan: XAxisPlan, plotWidth: CGFloat,
        labelScale: CGFloat, calendar: Calendar = .current,
        dataRange: ClosedRange<Date>? = nil
    ) -> [Date] {
        let regular = xAxisTicks(for: domain, plan: plan, calendar: calendar)
        guard plan.labelStyle == .calendarDay || plan.labelStyle == .monthAndYear,
              domain.upperBound > domain.lowerBound else { return regular }
        let openBound = dataRange.map { max(domain.lowerBound, $0.lowerBound) } ?? domain.lowerBound
        let closeBound = dataRange.map { min(domain.upperBound, $0.upperBound) } ?? domain.upperBound
        let clampedBoundsValid = closeBound >= openBound
        let boundedRegular = (dataRange != nil && clampedBoundsValid)
            ? regular.filter { $0 >= openBound && $0 <= closeBound }
            : regular
        let effectiveOpen = clampedBoundsValid ? openBound : domain.lowerBound
        let effectiveClose = clampedBoundsValid ? closeBound : domain.upperBound
        guard effectiveClose > effectiveOpen else { return [effectiveOpen] }
        let width = xAxisLabelWidth(for: plan.labelStyle) * max(labelScale, 1)
        guard plotWidth >= 2 * width + xAxisLabelMinGap else { return boundedRegular }
        let duration = domain.upperBound.timeIntervalSince(domain.lowerBound)
        func center(_ date: Date) -> CGFloat {
            let position = CGFloat(date.timeIntervalSince(domain.lowerBound) / duration) * plotWidth
            return xAxisLabelCenters(tickPositions: [position], plotWidth: plotWidth, labelWidth: width)[0]
        }
        let closing = center(effectiveClose)
        var result = [effectiveOpen]
        var previous = center(effectiveOpen)
        for tick in boundedRegular where tick > effectiveOpen && tick < effectiveClose {
            let x = center(tick)
            if x - previous >= width + xAxisLabelMinGap && closing - x >= width + xAxisLabelMinGap {
                result.append(tick)
                previous = x
            }
        }
        result.append(effectiveClose)
        return result
    }

    /// #12312 Ruling 494: B — at accessibility text sizes, keep hourly/sub-hourly
    /// clock ticks at every-other-hour spacing (~2 hours) rather than collapsing a
    /// half-day chart down to four hours, while still thinning crowded 1h/minute ticks.
    static func accessibilityResolvedXAxis(
        domain: ClosedRange<Date>,
        basePlan: XAxisPlan,
        baseTicks: [Date],
        plotWidth: CGFloat,
        calendar: Calendar,
        dataRange: ClosedRange<Date>?,
        isAccessibilitySize: Bool
    ) -> (plan: XAxisPlan, ticks: [Date]) {
        guard isAccessibilitySize else { return (basePlan, baseTicks) }
        if basePlan.component == .hour,
           basePlan.count >= 3,
           basePlan.labelStyle == .hourOfDay {
            let twoHourPlan = XAxisPlan(
                component: .hour,
                count: 2,
                labelStyle: .hourOfDay,
                timeZone: calendar.timeZone
            )
            let candidateTicks = xAxisTicks(for: domain, plan: twoHourPlan, calendar: calendar)
            let bounded = dataRange.map { r in
                candidateTicks.filter { $0 >= r.lowerBound && $0 <= r.upperBound }
            } ?? candidateTicks
            let resolvedWidth = plotWidth > 0 ? plotWidth : 280
            if bounded.count >= 3 && resolvedWidth / CGFloat(max(bounded.count - 1, 1)) >= 76 {
                return (twoHourPlan, bounded)
            }
        }
        return (basePlan, accessibilityThinnedTicks(baseTicks, plan: basePlan, isAccessibilitySize: true))
    }

    static func accessibilityThinnedTicks(
        _ ticks: [Date],
        plan: XAxisPlan,
        isAccessibilitySize: Bool
    ) -> [Date] {
        guard isAccessibilitySize, ticks.count >= 4 else { return ticks }
        let shouldThin: Bool
        switch plan.component {
        case .hour:
            shouldThin = plan.count == 1
        case .minute:
            shouldThin = true
        default:
            shouldThin = false
        }
        guard shouldThin else { return ticks }
        return stride(from: 0, to: ticks.count, by: 2).map { ticks[$0] }
    }

    /// Where each time label's CENTRE sits, in plot points, given where its tick
    /// sits (#8481).
    ///
    /// Every label is centred on its tick and then moved inward only as far as
    /// it must go to stay inside the plot. This replaces hanging the two END
    /// labels inward by a whole anchor (`xAxisLabelAnchor`) and leaving the rest
    /// to the framework, which stopped centring them: on iOS 27 an
    /// `AxisValueLabel(anchor: .top)` hangs RIGHT of its tick, as `.topLeading`
    /// does, while `.topTrailing` still hangs left. Alex's iPhone 18 Pro Max on
    /// TestFlight 1.0.1(20) drew 3:35 PM growing right and 3:45 PM growing left,
    /// into each other — `3:35 PM3:45 PM` on both stacked charts, reproduced
    /// byte-for-byte on the iOS 27 simulator and absent on iOS 26.5. The last
    /// tick was not even at the edge: the domain ran on to 3:52, so the label
    /// needed no move at all.
    ///
    /// Clamped with the style's MEASURED widest label (`xAxisLabelWidth`), the
    /// same width `xAxisPlan` plans on, so the renderer and the planner share one
    /// model of the row. A plot narrower than one label centres everything.
    static func xAxisLabelCenters(
        tickPositions: [CGFloat], plotWidth: CGFloat, labelWidth: CGFloat
    ) -> [CGFloat] {
        let half = labelWidth / 2
        guard plotWidth >= labelWidth else {
            return tickPositions.map { _ in plotWidth / 2 }
        }
        return tickPositions.map { min(max($0, half), plotWidth - half) }
    }

    /// Whether a row of label centres leaves `xAxisLabelMinGap` of clear space
    /// between every neighbouring pair of `labelWidth`-wide labels.
    static func xAxisLabelsClear(centers: [CGFloat], labelWidth: CGFloat) -> Bool {
        zip(centers, centers.dropFirst()).allSatisfy { left, right in
            right - left >= labelWidth + xAxisLabelMinGap
        }
    }

    /// Where a time label hangs off its own tick (#3237).
    ///
    /// `anchor: .top` centres every label on its tick, which is right in the
    /// middle of the axis and wrong at both ends: the last tick sits ON the
    /// plot's trailing edge, so half the label is outside the plot and SwiftUI
    /// truncates what is left. Measured on 15303441 (Athletics @ Mariners,
    /// 2026-09-05): the axis drew `Fri 11 PM · Sat 12 AM · S…`, and "S…" is the
    /// END of the game — the part of the chart people actually read.
    ///
    /// So the two end labels hang INWARD: the last label's trailing edge sits on
    /// its tick and it grows left, the first label's leading edge sits on its
    /// tick and it grows right. Everything between still centres. Nothing moves
    /// the ticks themselves — this is labelling only, no change to the domain or
    /// the drawn line.
    ///
    /// `count <= 1` is the degenerate single-tick axis: centring is the least
    /// wrong thing when the same label is both ends.
    static func xAxisLabelAnchor(index: Int, count: Int) -> UnitPoint {
        guard count > 1 else { return .top }
        if index <= 0 { return .topLeading }
        if index >= count - 1 { return .topTrailing }
        return .top
    }

    // MARK: - Period Label Normalization

    /// Normalize ESPN period strings to user-friendly labels.
    /// Matches web's normalizePeriodLabel() in periodMarkers.ts
    /// Delegates to `PeriodLabel.normalize` — the single implementation (#1831).
    /// This file used to carry its own copy; the two had drifted.
    ///
    /// `sportKey` is passed for #4888: it is consulted for a BARE period number
    /// and nothing else, because that is the one period string carrying no unit
    /// noun of its own. Every verbose period this chart actually receives today
    /// is still read from its noun.
    private static func normalizePeriodLabel(_ raw: String, sportKey: String?) -> String {
        PeriodLabel.normalize(raw, sport: sportKey)
    }
}

// MARK: - Publication Checkpoints (#4974)

/// What a checkpoint-mounted readout shows. There is no fourth state: a moment
/// that is none of these is `withheld`, never a fallback number.
enum PublicationCheckpointReadout4974 {
    /// A blend point the checkpoint layer still draws (outside the window).
    case legacy(ChartDataPoint)
    /// A stored checkpoint, untouched.
    case checkpoint(PublicationJourney4974.Checkpoint)
    /// Nothing recorded here.
    case withheld

    /// The shown point's own time; nil when withheld.
    var date: Date? {
        switch self {
        case .legacy(let point): return point.date
        case .checkpoint(let checkpoint): return checkpoint.date
        case .withheld: return nil
        }
    }

    /// The shown point's own HOME probability; nil when withheld.
    var probability: Double? {
        switch self {
        case .legacy(let point): return point.probability
        case .checkpoint(let checkpoint): return checkpoint.vertex.p
        case .withheld: return nil
        }
    }
}

/// #4974 — a finished game's adopted checkpoints, mounted on `OddsChartView`.
///
/// Built once per body from the points the chart draws — never per scrub — and
/// handed to the plot, the selection overlay and the fullscreen readout alike,
/// so the inline and fullscreen charts are one integration. It plans nothing
/// itself: what is drawn is `PublicationCheckpointRenderPlan4974`'s, and a
/// scrub's reach is `Journey.hit`'s. It adds the chart's side of both: which
/// checkpoints this chart shows, what a finger lands on, and what the readout
/// may say.
struct PublicationCheckpointMount4974 {
    /// The series the checkpoints stand in for: the backend blend.
    static let blendSource = "aggregate"

    /// As adopted. Its window cuts the blend line whether or not any checkpoint
    /// inside it is drawn.
    let journey: PublicationJourney4974.Journey
    /// The checkpoints inside the range this chart draws, in the server's order.
    let drawn: [PublicationJourney4974.Checkpoint]
    let plan: PublicationCheckpointRenderPlan4974
    /// The blend points the plan still draws, in time order: the only points a
    /// scrub outside the window, or the resting readout, may name.
    let survivors: [ChartDataPoint]
    /// Where the readout rests and the line's end ring sits: the latest drawn
    /// checkpoint (a tie goes to the greatest rev) or the latest surviving real
    /// reading, whichever is later. A label for a stored dot, never a claim that
    /// its value held. Nil when neither exists; the readout then withholds.
    let resting: PublicationCheckpointReadout4974?

    /// `points` are the points the chart draws; `admits` is its drawn range.
    init(journey: PublicationJourney4974.Journey, points: [ChartDataPoint],
         gameStart: Date?, admits: (Date) -> Bool) {
        self.journey = journey
        let drawn = journey.checkpoints.filter { admits($0.date) }
        self.drawn = drawn
        // The ADOPTED window with only the drawn checkpoints: a clipped dot is
        // not drawn, and the window it sat in still breaks the line.
        let shown = PublicationJourney4974.Journey(eventId: journey.eventId, checkpoints: drawn,
                                                   window: journey.window)
        // The blend's runs exactly as `chartContent` would draw them.
        let runs = OddsChartView.observationSegments(points.filter { $0.source == Self.blendSource },
                                                     gameStart: gameStart)
        let plan = PublicationCheckpointRenderPlan4974(journey: shown, observationRuns: runs)
        self.plan = plan
        let survivors = (plan.lines.flatMap(\.points) + plan.dots.map(\.point))
            .enumerated()
            .sorted { ($0.element.date, $0.offset) < ($1.element.date, $1.offset) }
            .map(\.element)
        self.survivors = survivors
        self.resting = Self.restingEndpoint(drawn: drawn, survivors: survivors)
    }

    /// #3278's rule on what this mount draws: one series, so it needs two of
    /// its own marks — a surviving legacy line, or any two of a lone legacy
    /// reading and the drawn checkpoints, which never join. One mark alone is
    /// the empty frame #3278 removed; nothing is invented to reach two.
    var isDrawable: Bool {
        !plan.lines.isEmpty || plan.dots.count + plan.checkpoints.count >= 2
    }

    static func restingEndpoint(drawn: [PublicationJourney4974.Checkpoint],
                                survivors: [ChartDataPoint]) -> PublicationCheckpointReadout4974? {
        let checkpoint = drawn.max { ($0.date, $0.vertex.rev) < ($1.date, $1.vertex.rev) }
        let reading = OddsChartView.latestPoint(in: survivors.filter { !$0.isLiveEdge }, source: blendSource)
        switch (checkpoint, reading) {
        case (let checkpoint?, let reading?):
            return reading.date > checkpoint.date ? .legacy(reading) : .checkpoint(checkpoint)
        case (let checkpoint?, nil):
            return .checkpoint(checkpoint)
        case (nil, let reading?):
            return .legacy(reading)
        case (nil, nil):
            return nil
        }
    }

    // MARK: Scrub

    /// What a finger lands on.
    enum Landing: Equatable {
        /// Outside the window and out of every drawn checkpoint's reach: the
        /// blend line's own selection, at the cursor's time.
        case line(Date)
        /// A stored checkpoint within `PublicationJourney4974.hitRadius`.
        case checkpoint(PublicationJourney4974.Checkpoint)
        /// Inside the window with no checkpoint in reach, or a cursor with no
        /// time to judge by. Carries the cursor's time for the crosshair.
        case withheld(Date?)
    }

    /// A scrub at PLOT-LOCAL `cursorX` (the frame `ChartProxy.position(forX:)`
    /// measures in); `position` is a checkpoint's plot-local x.
    ///
    /// Only a checkpoint inside `0...plotWidth` is a candidate, so a dot clipped
    /// past the edge cannot capture a finger near it. The candidates go to
    /// `Journey.hit` as a journey of their own that keeps the adopted window;
    /// `hit` refuses the whole scrub on any missing position, so it is never
    /// handed one — a checkpoint with no position is simply not a candidate.
    /// Positions are keyed by `rev`, which adoption guarantees is unique.
    func landing(cursorX: Double, cursorDate: Date?, plotWidth: Double,
                 position: (PublicationJourney4974.Checkpoint) -> Double?) -> Landing {
        var xs: [Int64: Double] = [:]
        var candidates: [PublicationJourney4974.Checkpoint] = []
        for checkpoint in drawn {
            guard let x = position(checkpoint), x.isFinite, x >= 0, x <= plotWidth else { continue }
            xs[checkpoint.vertex.rev] = x
            candidates.append(checkpoint)
        }
        let reachable = PublicationJourney4974.Journey(eventId: journey.eventId, checkpoints: candidates,
                                                       window: journey.window)
        if let hit = reachable.hit(cursorX: cursorX, position: { xs[$0.vertex.rev] }) {
            return .checkpoint(hit.checkpoint)
        }
        guard let cursorDate, !journey.contains(cursorDate) else { return .withheld(cursorDate) }
        return .line(cursorDate)
    }

    /// The selection for a finger at CHART-space `x`. The cursor is made
    /// plot-local and clamped exactly as `OddsChartView.scrubbedDate` does, and
    /// a checkpoint landing stands the crosshair on the checkpoint's own time.
    func selection(atChartX x: CGFloat, plotFrame: CGRect,
                   dateAt: (CGFloat) -> Date?,
                   position: (PublicationJourney4974.Checkpoint) -> CGFloat?)
        -> (date: Date?, scrub: PublicationCheckpointScrub4974?) {
        let plotX = OddsChartView.clampedPlotX(x, plotFrame: plotFrame)
        let landed = landing(cursorX: Double(plotX), cursorDate: dateAt(plotX),
                             plotWidth: Double(plotFrame.width),
                             position: { position($0).map { Double($0) } })
        switch landed {
        case .line(let date): return (date, nil)
        case .checkpoint(let checkpoint): return (checkpoint.date, .checkpoint(checkpoint))
        case .withheld(let date): return (date, .withheld)
        }
    }

    func selection(atChartX x: CGFloat, plotFrame: CGRect, proxy: ChartProxy)
        -> (date: Date?, scrub: PublicationCheckpointScrub4974?) {
        selection(atChartX: x, plotFrame: plotFrame,
                  dateAt: { proxy.value(atX: $0, as: Date.self) },
                  position: { proxy.position(forX: $0.date) })
    }

    // MARK: Readout

    /// A stored hit, if this mount still draws it: the exact checkpoint — rev,
    /// `t`, `p` and date — among `drawn`. A selection outlives the body that
    /// made it, so after a range change clips the checkpoint or a new adopted
    /// journey replaces it, the old hit is stale and answers nothing. `drawn`
    /// is the visible bound too: a forced window or Since Start cut admits it,
    /// and the natural domain is widened to cover all of it.
    func current(_ checkpoint: PublicationJourney4974.Checkpoint) -> PublicationJourney4974.Checkpoint? {
        drawn.contains(checkpoint) ? checkpoint : nil
    }

    /// What the readout shows for a selection. A checkpoint landing names that
    /// checkpoint while it is still drawn (`current`), else nothing; a withheld
    /// one names nothing; a line selection names the nearest SURVIVING blend
    /// point, or nothing if the time is in the window or no blend point
    /// survives; no selection rests on `resting`.
    func readout(date: Date?, scrub: PublicationCheckpointScrub4974?) -> PublicationCheckpointReadout4974 {
        switch scrub {
        case .checkpoint(let checkpoint)?: return current(checkpoint).map { PublicationCheckpointReadout4974.checkpoint($0) } ?? .withheld
        case .withheld?: return .withheld
        case nil: break
        }
        guard let date else { return resting ?? .withheld }
        guard !journey.contains(date),
              let nearest = OddsChartView.nearestSnapshot(to: date, in: survivors, source: Self.blendSource)
        else { return .withheld }
        return .legacy(nearest)
    }

    /// Where the crosshair stands: a still-drawn checkpoint's own time, nowhere
    /// for a stale one (its time names a dot no longer there), else the
    /// selection's time.
    func crosshairDate(date: Date?, scrub: PublicationCheckpointScrub4974?) -> Date? {
        if case .checkpoint(let checkpoint)? = scrub { return current(checkpoint)?.date }
        return date
    }

    /// The point the fullscreen readout reserves its height with.
    func reservePoint(sportKey: String?) -> GamePlayPoint? {
        OddsChartView.latestPoint(in: survivors, source: Self.blendSource)
            .map { OddsChartView.playPoint(for: $0, sportKey: sportKey) }
    }

    /// Moments anchored on surviving blend points only, none inside the window:
    /// a moment there would sit on the line the window removed.
    func moments(from raw: [GameMomentPoint]?) -> [ChartMoment] {
        OddsChartView.chartMoments(from: raw, points: survivors).filter { !journey.contains($0.date) }
    }

    /// VoiceOver's reading of the same readout the card shows.
    /// #9483 — `context` adds the reading's phase, as the card's badge prints it.
    func accessibilityValue(date: Date?, scrub: PublicationCheckpointScrub4974?,
                            homeShort: String, awayShort: String, moments: [ChartMoment],
                            gameFinished: Bool, sportKey: String?,
                            context: ChartReadoutContext9483? = nil) -> String {
        switch readout(date: date, scrub: scrub) {
        case .legacy(let point):
            return OddsChartView.selectionReadout(
                for: point, homeShort: homeShort, awayShort: awayShort,
                moment: date.flatMap { OddsChartView.nearestMoment(to: $0, in: moments) },
                gameFinished: gameFinished, sportKey: sportKey, context: context)
        case .checkpoint(let checkpoint):
            let play = PublicationCheckpointReadoutSlot4974.playPoint(for: checkpoint, sportKey: sportKey)
            let printed = GamePlayCardView.printedLabels(home: play.homeProb, away: play.awayProb,
                                                         gameFinished: gameFinished)
            var parts = ["\(homeShort) \(printed.home)"]
            if let away = printed.away { parts.append("\(awayShort) \(away)") }
            if let phase = context?.phase(at: checkpoint.date, probability: checkpoint.vertex.p) {
                parts.append(phase.word)
            }
            parts.append(PublicationCheckpointReadoutSlot4974.clock(checkpoint.date, dated: false))
            return parts.joined(separator: ", ")
        case .withheld:
            return PublicationCheckpointReadoutSlot4974.withheldText
        }
    }
}

/// #10796 — the full-size chart's content, scrolled only where its plot has a
/// floor (`OddsChartView.fullscreenEnlargedPlotFloor`); otherwise untouched.
/// Done stays in the navigation bar above it either way.
private struct FullscreenOverflowScroll10796: ViewModifier {
    let scrolls: Bool

    func body(content: Content) -> some View {
        if scrolls {
            ScrollView(.vertical) { content }
        } else {
            content
        }
    }
}

// MARK: - One probability journey (#9483 / #11356)
//
// The native transfer of the web chart accepted at 89f9ba03a2 (live at
// ba2d7db89c): one primary line with one identity, a vertical window focused
// on the lines actually drawn, ticks and gutter poles that name whose chance
// each edge is, and a Sources disclosure that adds the per-source lines over
// the SAME time window and plot box. The range and label rules themselves are
// `ChartProbabilityAxis9483` (a rule-for-rule transfer of the web helper);
// this extension only decides what the chart hands it.

extension OddsChartView {

    /// What one chart's vertical axis is, for one Sources state. Read by the
    /// gutter's poles and by the plot, so the two cannot disagree.
    struct AxisPlan9483: Equatable {
        /// What a coordinate below 50% means (`axisSides9483`).
        let sides: ChartProbabilityAxis9483.Sides
        /// The window the plot spans and its ticks.
        let window: ChartProbabilityAxis9483.Window
        /// The source lines drawn beside the primary one: empty while Sources
        /// is closed, and always empty without a blend.
        let revealed: [String]

        /// The home pole's spoken sentence: its direction, then the reading at
        /// the top edge of the window actually drawn — "100%" only where that
        /// edge is the end of the scale. On a home-only axis there is no away
        /// pole to say the bottom, so this one says it, as the home side's.
        func homePoleSentence(homeName: String, awayName: String) -> String {
            let edges = ChartProbabilityAxis9483.edges(of: window, sides: sides)
            let top = ChartProbabilityAxis9483.edgeSentence(.top, edges.top, homeName: homeName, awayName: awayName)
            var sentence = "The line rises towards \(homeName): \(top)"
            if sides == .homeOnly {
                let bottom = ChartProbabilityAxis9483.edgeSentence(.bottom, edges.bottom,
                                                                    homeName: homeName, awayName: awayName)
                sentence += " " + bottom.prefix(1).uppercased() + bottom.dropFirst()
            }
            return sentence
        }

        /// The away pole's spoken sentence (two-outcome axes only): its
        /// direction, then the reading at the bottom edge — which names the
        /// side its own tick names, so a window entirely above 50% says the
        /// home side there.
        func awayPoleSentence(homeName: String, awayName: String) -> String {
            let edges = ChartProbabilityAxis9483.edges(of: window, sides: sides)
            let bottom = ChartProbabilityAxis9483.edgeSentence(.bottom, edges.bottom,
                                                                homeName: homeName, awayName: awayName)
            return "The line falls towards \(awayName): \(bottom)"
        }
    }

    /// Ruling 201 (#12750): delegates to the single shared scale rule (`ChartScaleRule201`).
    nonisolated static func usesZeroToHundredVerticalScale201(sportKey: String?) -> Bool {
        ChartScaleRule201.usesZeroToHundredVerticalScale(sportKey: sportKey)
    }

    /// This chart's axis plan for one Sources state, from the points it draws
    /// (already admitted and cut to its window by `filterPoints`).
    private func axisPlan9483(dataPoints: [ChartDataPoint], checkpoints: PublicationCheckpointMount4974?,
                              sourcesOpen: Bool) -> AxisPlan9483 {
        let revealed = sourcesOpen ? Self.revealableSources9483(in: dataPoints, withheld: withheldSources9483) : []
        let window: ChartProbabilityAxis9483.Window
        switch ChartScaleRule201.gameMode(sportKey: sportKey) {
        case .fullZeroToHundred:
            window = ChartProbabilityAxis9483.full
        case .fittedTwoWay, .zeroToTopValue:
            window = Self.probabilityWindow9483(
                points: dataPoints,
                defaultSources: Self.defaultVisibleSources(in: dataPoints),
                revealed: revealed,
                checkpoints: checkpoints?.drawn ?? [],
                blendSurvivors: checkpoints?.survivors,
                liveAndOpen: status == "live" && !EventState.isFinished(status) && !venueSettled,
                primaryClosed: EventState.isFinished(status))
        }
        return AxisPlan9483(sides: pageAxisSides9483, window: window, revealed: revealed)
    }

    /// The source lines Sources can add: every source with a reading in this
    /// window other than the blend and the `withheld` ones, sportsbook
    /// consensus first, then by key — the order the key lists them. Only behind
    /// a blend: without one every line is already drawn
    /// (`defaultVisibleSources`), so there is nothing to disclose. The count
    /// the key prints is this list's, never a constant.
    static func revealableSources9483(in points: [ChartDataPoint], withheld: Set<String>) -> [String] {
        guard points.contains(where: { $0.source == "aggregate" }) else { return [] }
        return Set(points.map(\.source)).subtracting(["aggregate"]).subtracting(withheld).sorted { a, b in
            if a == "consensus" { return true }
            if b == "consensus" { return false }
            return a < b
        }
    }

    /// The served source groups Sources may not reveal — the selected web rule
    /// (`OddsChart.tsx` `resolvedSources`), on the WHOLE group as served: the
    /// statistical model when it has 3 or more points and strictly more than
    /// half of them say `time_source == "wall_clock"`. Missing is not
    /// wall-clock; exactly half is not a majority.
    ///
    /// Judged before any window, percentile or finger cut, so zooming or
    /// scrubbing can never change which sources are eligible; having a
    /// reading in the window is `revealableSources9483`'s separate test. The
    /// no-blend fallback, which has always drawn every line, does not read it.
    static func withheldSources9483(served: [String: [WinProbHistoryPoint]]?) -> Set<String> {
        guard let group = served?["stat_model"], group.count >= 3 else { return [] }
        let wallClock = group.filter { $0.gameState?.timeSource == "wall_clock" }.count
        return wallClock * 2 > group.count ? ["stat_model"] : []
    }

    private var withheldSources9483: Set<String> {
        Self.withheldSources9483(served: vm.history?.winProbHistory)
    }

    /// What this page's axis means below 50%: a qualified complementary
    /// two-outcome question, or a home-only line.
    ///
    /// The existing admission (`BinaryWinBalanceMount.admission`) decides, on
    /// its two clauses about MEANING — a sport whose winner market prices no
    /// draw, and a page that serves BOTH sides of the winner pair. Its two
    /// clauses about the retired ink's DRAWING (team colours to wear, exactly
    /// one drawn line) say nothing about what a coordinate means, so they are
    /// answered here as met: opening Sources must not change what the axis
    /// says. A sport key alone, two team names or a crossing of 50% never makes
    /// an axis two-sided; anything short of the admission is home-only, which
    /// claims nothing about an away side.
    static func axisSides9483(sportKey: String?, servedHome: Double?,
                              servedAway: Double?) -> ChartProbabilityAxis9483.Sides {
        let line = PublicationCheckpointMount4974.blendSource
        let admission = BinaryWinBalanceMount.admission(
            sportKey: sportKey, servedHome: servedHome, servedAway: servedAway,
            hasTeamColors: true, drawnSources: [line], primarySource: line)
        return admission == .admittedBinary ? .homeAndAway : .homeOnly
    }

    /// The window for the lines this chart draws — the web call site's inputs
    /// (`OddsChart.tsx`, the `yDomain` memo), on native's 0...1 points.
    ///
    /// - readings: every point of every drawn line (the primary series — the
    ///   blend's surviving points under a checkpoint mount — and each revealed
    ///   source), and every drawn checkpoint.
    /// - must show: each drawn line's last reading; the LATEST checkpoint only;
    ///   each revealed source's low and high (a line the reader asked to see is
    ///   never run off the frame); and, only while the game is live and not
    ///   closed, the primary series' within-minute lows and highs.
    /// - and, once the game is finished (`primaryClosed`), the primary
    ///   journey's own low and high — its drawn line and its drawn checkpoints.
    ///   Design R1 (real page, Jaguars 14639175): the percentiles cut a closed
    ///   game's late 3.6% collapse below a 25% edge, so the finished line's
    ///   true range must stay on the default plot without opening Sources.
    ///   These are real readings of the drawn line, never a 0/100 settlement
    ///   point; live and pre-game focus are unchanged.
    ///
    /// A source that is not drawn never sizes the window: that is how a hidden
    /// line flattened the visible one (#11356). Nothing here edits, adds or
    /// re-times a point.
    static func probabilityWindow9483(
        points: [ChartDataPoint],
        defaultSources: [String],
        revealed: [String],
        checkpoints: [PublicationJourney4974.Checkpoint] = [],
        blendSurvivors: [ChartDataPoint]? = nil,
        liveAndOpen: Bool = false,
        primaryClosed: Bool = false
    ) -> ChartProbabilityAxis9483.Window {
        var readings: [Double] = []
        var mustShow: [Double] = []
        for source in defaultSources + revealed {
            let series = (source == PublicationCheckpointMount4974.blendSource ? blendSurvivors : nil)
                ?? points.filter { $0.source == source }
            let values = series.map(\.probability)
            readings += values
            if let last = latestPoint(in: series, source: source) { mustShow.append(last.probability) }
            if revealed.contains(source) {
                let finite = values.filter(\.isFinite)
                if let lo = finite.min(), let hi = finite.max() { mustShow += [lo, hi] }
            }
        }
        readings += checkpoints.map(\.vertex.p)
        if let latest = checkpoints.max(by: { ($0.date, $0.vertex.rev) < ($1.date, $1.vertex.rev) }) {
            mustShow.append(latest.vertex.p)
        }
        if liveAndOpen {
            let primary = primarySource(in: points)
            mustShow += liveMinuteRangeEnds9483(points.filter { $0.source == primary })
        }
        if primaryClosed {
            let primary = primarySource(in: points)
            let line = (primary == PublicationCheckpointMount4974.blendSource ? blendSurvivors : nil)
                ?? points.filter { $0.source == primary }
            let journey = (line.map(\.probability) + checkpoints.map(\.vertex.p)).filter(\.isFinite)
            if let lo = journey.min(), let hi = journey.max() { mustShow += [lo, hi] }
        }
        return ChartProbabilityAxis9483.window(readings: readings, mustShow: mustShow)
    }

    /// The low and high of every minute in which `series` was observed at two
    /// or more DIFFERENT values (web `intraMinuteRanges`, #10093). Real
    /// observations only: nothing carried in from the minute before.
    static func liveMinuteRangeEnds9483(_ series: [ChartDataPoint]) -> [Double] {
        var byMinute: [Int: (lo: Double, hi: Double)] = [:]
        for point in series where point.probability.isFinite {
            let minute = Int(floor(point.date.timeIntervalSince1970 / 60))
            if let range = byMinute[minute] {
                byMinute[minute] = (min(range.lo, point.probability), max(range.hi, point.probability))
            } else {
                byMinute[minute] = (point.probability, point.probability)
            }
        }
        return byMinute.keys.sorted().flatMap { minute -> [Double] in
            guard let range = byMinute[minute], range.hi > range.lo else { return [] }
            return [range.lo, range.hi]
        }
    }

    /// The widest label the axis can print; every tick label reserves it.
    static let widestTickLabel9483 = "100%"

    /// A tick's ink: its side's team colour on a qualified two-outcome axis,
    /// neutral at 50%, and neutral at EVERY tick of a home-only axis — whose
    /// ticks are the home side's chance but whose coordinates are not a side.
    private func tickInk9483(_ tick: ChartProbabilityAxis9483.Tick, sides: ChartProbabilityAxis9483.Sides) -> Color {
        guard sides == .homeAndAway, let teamColors else { return .primary }
        switch tick.side {
        case .home: return teamColors.home
        case .away: return teamColors.away
        case .even: return .primary
        }
    }

    // MARK: Finished end label

    /// What a finished line's end prints: the chance of the side its dot sits
    /// on, as the tick beside it would name it, in the card's own format — the
    /// away side's below 50% on a two-outcome axis, else the home side's. A
    /// home-only line never names an away side (#10318, #5271). Nil for a value
    /// off the scale: no label rather than a made-up one.
    static func endLabelText9483(probability: Double, sides: ChartProbabilityAxis9483.Sides,
                                 homeShort: String, awayShort: String,
                                 endedAt: Date? = nil, timeZone: TimeZone = .autoupdatingCurrent) -> String? {
        guard probability.isFinite, probability >= 0, probability <= 1 else { return nil }
        let twoSided = sides == .homeAndAway
        let printed = GamePlayCardView.printedLabels(home: probability, away: twoSided ? 1 - probability : nil,
                                                     gameFinished: true)
        let base: String
        if twoSided, probability < 0.5, let away = printed.away {
            base = "\(awayShort) \(away)"
        } else {
            base = "\(homeShort) \(printed.home)"
        }
        guard let endedAt else { return base }
        var style = Date.FormatStyle.dateTime.hour().minute()
        style.timeZone = timeZone
        let formattedTime = endedAt.formatted(style).replacingOccurrences(of: "\u{202F}", with: " ")
        return "\(base) · \(formattedTime) \(clockZoneLabel(for: endedAt, in: timeZone))"
    }

    /// #11449 — A finished match whose settled outcome is a draw never stamps
    /// a single team's last pre-whistle win chance (`NAP 67%`) onto a home-only
    /// fallback chart. Uses the page's authoritative `EventOutcome.resolve`.
    static func isSettledDraw9483(status: String?, homeScore: Int?, awayScore: Int?,
                                  servedSettledResult: String?) -> Bool {
        EventOutcome.resolve(status: status, homeScore: homeScore, awayScore: awayScore,
                             servedResult: servedSettledResult) == .draw
    }

    /// The end of a finished game's line: the resting checkpoint endpoint
    /// under a mount, else the primary line's last reading. Nil before the
    /// game is over (a live page's end is its edge marker's) or when settled as
    /// a draw (where stamping a team's chance beside the final line is false).
    static func finishedEnd9483(dataPoints: [ChartDataPoint], checkpoints: PublicationCheckpointMount4974?,
                                finished: Bool, settledDraw: Bool = false) -> (date: Date, probability: Double)? {
        guard finished, !settledDraw else { return nil }
        if let checkpoints {
            guard let end = checkpoints.resting, let date = end.date, let probability = end.probability
            else { return nil }
            return (date: date, probability: probability)
        }
        return latestPrimaryPoint(in: dataPoints).map { (date: $0.date, probability: $0.probability) }
    }

    /// What the primary key prints for a finished line: the end label's own
    /// words for its end — whose chance, with its rounding — but only when
    /// that end is one of the marks the line draws, the one place its dot
    /// sits. A reading the line never drew is never printed, and nothing here
    /// is the result: it is the last recorded chance.
    static func endKeyReading9483(_ end: (date: Date, probability: Double), ink: PrimaryInk9483,
                                  sides: ChartProbabilityAxis9483.Sides,
                                  homeShort: String, awayShort: String,
                                  endedAt: Date? = nil, timeZone: TimeZone = .autoupdatingCurrent) -> String? {
        guard ink.draws(date: end.date, probability: end.probability) else { return nil }
        return endLabelText9483(probability: end.probability, sides: sides,
                                homeShort: homeShort, awayShort: awayShort,
                                endedAt: endedAt, timeZone: timeZone)
    }

    /// This chart's key reading. A finished page has no live edge (the stream
    /// is only for scheduled, live and suspended games), so its end is
    /// `chartView`'s. Reads no Sources state and nothing from the plot's
    /// geometry, so neither can move it.
    private func finishedEndKeyReading9483(dataPoints: [ChartDataPoint]) -> (text: String, ink: Color)? {
        let checkpoints = checkpointMount(for: dataPoints)
        guard let end = Self.finishedEnd9483(
            dataPoints: dataPoints,
            checkpoints: checkpoints,
            finished: EventState.isFinished(status) || isEndedNoResult,
            settledDraw: Self.isSettledDraw9483(
                status: status,
                homeScore: homeScore,
                awayScore: awayScore,
                servedSettledResult: servedSettledResult
            )
        ),
              let text = Self.endKeyReading9483(
                end, ink: Self.primaryInk9483(dataPoints: dataPoints, checkpoints: checkpoints,
                                              gameStart: gameStartDate),
                sides: pageAxisSides9483, homeShort: homeShort, awayShort: awayShort,
                endedAt: isEndedNoResult ? end.date : nil, timeZone: chartTimeZone)
        else { return nil }
        return (text: text, ink: endLabelInk9483(probability: end.probability, sides: pageAxisSides9483))
    }

    private func endLabelInk9483(probability: Double, sides: ChartProbabilityAxis9483.Sides) -> Color {
        guard sides == .homeAndAway, let teamColors else { return .primary }
        return probability < 0.5 ? teamColors.away : teamColors.home
    }

    /// Room between the end dot and its label, and the band at the plot's top
    /// that the period chips own (`chartView`'s overlay draws them at y = 10).
    static let endLabelGap9483: CGFloat = 6
    static let endLabelTopReserve9483: CGFloat = 20
    static let endLabelPlatePadding9483: CGFloat = 3

    /// The label's footprint, plate included — measured with the font it is
    /// drawn in, so the placement below clears what is actually painted.
    static func endLabelSize9483(_ text: String, fontSize: CGFloat) -> CGSize {
        #if canImport(UIKit)
        let font = UIFont.systemFont(ofSize: fontSize, weight: .semibold)
        let width = (text as NSString).size(withAttributes: [.font: font]).width
        let height = font.lineHeight
        #else
        let width = CGFloat(text.count) * ChartGutter.fallbackCharacterWidth * fontSize / 11
        let height = fontSize * 1.2
        #endif
        return CGSize(width: ceil(width) + endLabelPlatePadding9483 * 2, height: ceil(height))
    }

    /// The furthest a frame-moved label may step past the line: two plate
    /// heights, or a tenth of the plot on a taller one (the full-size view) —
    /// the selected web's bound (`CALLOUT_LINE_AVOID_MAX_PX`). Further than
    /// that the number reads as labelling some other level of the chart, so
    /// the label keeps the frame's placement instead.
    static let endLabelAvoidMaxPlateHeights9483: CGFloat = 2
    static let endLabelAvoidMaxPlotFraction9483: CGFloat = 0.1
    /// The finished end's static dot (Design N3).
    static let endDotDiameter9483: CGFloat = 8

    /// Where the label's centre goes, in plot-local points: to the LEFT of the
    /// end dot (the line ends at the dot, so nothing of it lies to the right),
    /// and stepped off the line it ends — above the dot when the line under the
    /// label sits lower (it climbed in), below it when it sits higher (it fell
    /// in). If that side has no room inside the plot (below the chips' band,
    /// above the bottom), the other side; never outside the plot.
    ///
    /// Once the frame has moved the label off that preferred spot, `ink` — the
    /// primary line's drawn top and bottom across the label's own x span — is
    /// read: a decisive final runs its last stretch along the frame, exactly
    /// where the moved label lands, and its plate painted out the climb to
    /// 100% (the web's `calloutLabelCenterY` `avoid`, #11356). A plate on that
    /// ink steps just past it, away from the frame it left, within the plot
    /// and the bound above; otherwise it stays where the frame put it.
    static func endLabelCenter9483(end: CGPoint, size: CGSize, lineYBeneath: CGFloat?,
                                   plot: CGSize, topReserve: CGFloat,
                                   ink: (ClosedRange<CGFloat>) -> ClosedRange<CGFloat>?) -> CGPoint {
        let x = max(size.width / 2, end.x - endLabelGap9483 - size.width / 2)
        let above = end.y - 2 - size.height / 2
        let below = end.y + 2 + size.height / 2
        // Screen y grows downward: a line lower on screen than the dot climbed in.
        let prefersAbove = (lineYBeneath ?? end.y) >= end.y
        func fits(_ y: CGFloat) -> Bool {
            y - size.height / 2 >= topReserve && y + size.height / 2 <= plot.height
        }
        let preferred = prefersAbove ? above : below
        var y = preferred
        if !fits(y) { y = prefersAbove ? below : above }
        let lowest = max(topReserve + size.height / 2, size.height / 2)
        let deepest = max(lowest, plot.height - size.height / 2)
        y = min(max(y, lowest), deepest)
        guard y != preferred,
              let line = ink((x - size.width / 2)...(x + size.width / 2)),
              y + size.height / 2 > line.lowerBound, y - size.height / 2 < line.upperBound
        else { return CGPoint(x: x, y: y) }
        // Moved down off the top: below the line. Moved up off the bottom (a
        // collapse to 0%): above it. Never back toward the frame it left.
        let stepped = y > preferred ? line.upperBound + size.height / 2 : line.lowerBound - size.height / 2
        let maxStep = max(size.height * endLabelAvoidMaxPlateHeights9483,
                          plot.height * endLabelAvoidMaxPlotFraction9483)
        guard stepped >= lowest, stepped <= deepest, abs(stepped - y) <= maxStep
        else { return CGPoint(x: x, y: y) }
        return CGPoint(x: x, y: stepped)
    }

    /// Whether the end label's plate, centred at `center`, lies clear of the
    /// primary line's drawn ink across its own x span. Asked of the final
    /// placement wherever it landed, moved or not: a steep finish the bounded
    /// step could not clear (.80 → .90 → .97 → 1.0 in the last 50pt) keeps
    /// the frame's placement over the climb, and an in-bounds position is no
    /// permission to paint over it. Not clear ⇒ the plate is left off; the end dot
    /// stays, and the primary key carries the reading (`endKeyReading9483`).
    /// Touching is clear, within `endLabelPlateTouch9483`: the step lands the
    /// plate on the ink's edge as `edge ± h/2`, which can come back one ulp
    /// over it (Lane1b C1, ~1 stepped finish in 20).
    static func endLabelPlateClears9483(center: CGPoint, size: CGSize,
                                        ink: (ClosedRange<CGFloat>) -> ClosedRange<CGFloat>?) -> Bool {
        guard let line = ink((center.x - size.width / 2)...(center.x + size.width / 2)) else { return true }
        let touch = endLabelPlateTouch9483
        return center.y + size.height / 2 <= line.lowerBound + touch
            || center.y - size.height / 2 >= line.upperBound - touch
    }

    /// How far a plate may overlap the ink and still count as touching it: a
    /// rounding error, far under one @3x pixel (0.33pt).
    static let endLabelPlateTouch9483: CGFloat = 0.01

    /// The primary line's marks exactly as `chartContent` draws them: its
    /// joined runs (two or more points, straight segments, #7878's breaks left
    /// open) and its lone dots — under a checkpoint mount, the layer's
    /// surviving runs, lone readings and drawn checkpoints. Placement only:
    /// nothing here is a value the chart prints.
    struct PrimaryInk9483 {
        let runs: [[ChartDataPoint]]
        let marks: [ChartDataPoint]

        /// Whether `date`/`probability` is one of these drawn marks — the
        /// only place a finished end's dot may sit.
        func draws(date: Date, probability: Double) -> Bool {
            let at: (ChartDataPoint) -> Bool = { $0.date == date && $0.probability == probability }
            return runs.contains { $0.contains(where: at) } || marks.contains(where: at)
        }
    }

    static func primaryInk9483(dataPoints: [ChartDataPoint], checkpoints: PublicationCheckpointMount4974?,
                               gameStart: Date?) -> PrimaryInk9483 {
        if let checkpoints {
            let plan = checkpoints.plan
            let connected = plan.connectedPoints
            let drawnCheckpoints = plan.checkpoints.count <= PublicationCheckpointRenderPlan4974.standaloneDotCeiling
                ? plan.checkpoints.map {
                    ChartDataPoint(date: $0.date, probability: $0.probability,
                                   source: PublicationCheckpointMount4974.blendSource)
                }
                : []
            return PrimaryInk9483(
                runs: connected.count >= 2 ? [connected] : [],
                marks: (connected.count == 1 ? connected : []) + drawnCheckpoints)
        }
        let primary = primarySource(in: dataPoints)
        let segments = observationSegments(dataPoints.filter { $0.source == primary }, gameStart: gameStart)
        return PrimaryInk9483(runs: segments.filter { $0.count >= 2 },
                              marks: segments.filter { $0.count == 1 }.compactMap(\.first))
    }

    /// A lone mark's radius: both the line's lone dot and a checkpoint are
    /// drawn at `PublicationCheckpointLayer4974.symbolArea` square points.
    static let inkMarkRadius9483: CGFloat = sqrt(PublicationCheckpointLayer4974.symbolArea) / 2

    /// The top and bottom (plot-local y) of the ink `runs` and `marks` lay
    /// across `span` — the web's `lineYExtentBetween`. A run's vertex inside
    /// the span counts; a straight segment crossing either edge counts at the
    /// edge, where its drawn ink is. Only consecutive vertices of ONE run are
    /// joined: a break between runs has no ink. Each line is widened by half
    /// its stroke, each lone mark by its radius. Nil when nothing is drawn
    /// there.
    static func inkExtent9483(runs: [[CGPoint]], marks: [CGPoint], across span: ClosedRange<CGFloat>,
                              halfStroke: CGFloat, markRadius: CGFloat) -> ClosedRange<CGFloat>? {
        var top = CGFloat.infinity
        var bottom = -CGFloat.infinity
        func take(_ y: CGFloat, _ pad: CGFloat) {
            top = min(top, y - pad)
            bottom = max(bottom, y + pad)
        }
        for run in runs {
            var previous: CGPoint?
            for vertex in run {
                guard vertex.x.isFinite, vertex.y.isFinite else { previous = nil; continue }
                if span.contains(vertex.x) { take(vertex.y, halfStroke) }
                if let u = previous, u.x != vertex.x {
                    let lo = min(u.x, vertex.x)
                    let hi = max(u.x, vertex.x)
                    for edge in [span.lowerBound, span.upperBound] where edge > lo && edge < hi {
                        take(u.y + (vertex.y - u.y) * (edge - u.x) / (vertex.x - u.x), halfStroke)
                    }
                }
                previous = vertex
            }
        }
        for mark in marks where mark.x.isFinite && mark.y.isFinite
            && mark.x + markRadius >= span.lowerBound && mark.x - markRadius <= span.upperBound {
            take(mark.y, markRadius)
        }
        return top <= bottom ? top...bottom : nil
    }

    /// `run` on the plot, split wherever a point has no position — a vertex
    /// the chart cannot place is never bridged.
    static func screenRuns9483(_ run: [ChartDataPoint], proxy: ChartProxy) -> [[CGPoint]] {
        var runs: [[CGPoint]] = [[]]
        for point in run {
            if let x = proxy.position(forX: point.date), let y = proxy.position(forY: point.probability) {
                runs[runs.count - 1].append(CGPoint(x: x, y: y))
            } else if !(runs.last?.isEmpty ?? true) {
                runs.append([])
            }
        }
        return runs.filter { !$0.isEmpty }
    }

    /// #14432 (563: A) — static endpoint dot + timestamped label for an
    /// `Ended · no result reported` game whose chart ends at its last real point.
    @ViewBuilder
    private func endedNoResultEndLabel9483(
        _ end: (date: Date, probability: Double),
        sides: ChartProbabilityAxis9483.Sides,
        proxy: ChartProxy,
        plotFrame: CGRect,
        color: Color
    ) -> some View {
        if let x = proxy.position(forX: end.date),
           let y = proxy.position(forY: end.probability),
           x >= 0, x <= plotFrame.width, y >= 0, y <= plotFrame.height {
            Circle()
                .fill(color)
                .overlay(Circle().stroke(Color.systemBackground, lineWidth: 1.5))
                .frame(width: Self.endDotDiameter9483, height: Self.endDotDiameter9483)
                .position(x: plotFrame.minX + x, y: plotFrame.minY + y)
                .allowsHitTesting(false)
                .accessibilityHidden(true)

            if let text = Self.endLabelText9483(
                probability: end.probability,
                sides: sides,
                homeShort: homeShort,
                awayShort: awayShort,
                endedAt: end.date,
                timeZone: chartTimeZone
            ) {
                let size = Self.endLabelSize9483(text, fontSize: axisFontSize)
                let minCenterX = size.width / 2 + 4
                let maxCenterX = max(minCenterX, plotFrame.width - size.width / 2 - 4)
                let centerX = min(max(x - Self.endLabelGap9483 - size.width / 2, minCenterX), maxCenterX)
                let minCenterY = Self.endLabelTopReserve9483 + size.height / 2
                let maxCenterY = max(minCenterY, plotFrame.height - size.height / 2 - 4)
                let aboveY = y - size.height / 2 - 6
                let belowY = y + size.height / 2 + 12
                let rawY = aboveY >= minCenterY ? aboveY : belowY
                let centerY = min(max(rawY, minCenterY), maxCenterY)
                Text(text)
                    .font(.system(size: axisFontSize, weight: .semibold))
                    .foregroundStyle(endLabelInk9483(probability: end.probability, sides: sides))
                    .lineLimit(1)
                    .fixedSize()
                    .padding(.horizontal, Self.endLabelPlatePadding9483 + 2)
                    .padding(.vertical, 1.5)
                    .background(Color.systemBackground.opacity(0.92), in: RoundedRectangle(cornerRadius: 4))
                    .overlay(
                        RoundedRectangle(cornerRadius: 4)
                            .stroke(Color.secondary.opacity(0.22), lineWidth: 0.5)
                    )
                    .position(x: plotFrame.minX + centerX, y: plotFrame.minY + centerY)
                    .allowsHitTesting(false)
                    .accessibilityHidden(true)
            }
        }
    }

    @ViewBuilder
    private func finishedEndLabel9483(_ end: (date: Date, probability: Double), line: [ChartDataPoint],
                                      ink: PrimaryInk9483, sides: ChartProbabilityAxis9483.Sides,
                                      proxy: ChartProxy, plotFrame: CGRect,
                                      color: Color, halfStroke: CGFloat) -> some View {
        if let x = proxy.position(forX: end.date),
           let y = proxy.position(forY: end.probability),
           x >= 0, x <= plotFrame.width, y >= 0, y <= plotFrame.height {
            // Design N3 — a small static dot on the line's last drawn reading
            // or resting checkpoint, in the primary line's colour: a highlight
            // of a mark already drawn, never a new point. No dot unless that
            // end IS one of the drawn marks, and nothing about it animates.
            if ink.draws(date: end.date, probability: end.probability) {
                Circle()
                    .fill(color)
                    .overlay(Circle().stroke(Color.systemBackground, lineWidth: 1.5))
                    .frame(width: Self.endDotDiameter9483, height: Self.endDotDiameter9483)
                    .position(x: plotFrame.minX + x, y: plotFrame.minY + y)
                    .allowsHitTesting(false)
                    .accessibilityHidden(true)
            }
            if let text = Self.endLabelText9483(probability: end.probability, sides: sides,
                                                homeShort: homeShort, awayShort: awayShort,
                                                endedAt: isEndedNoResult ? end.date : nil,
                                                timeZone: chartTimeZone) {
                let size = Self.endLabelSize9483(text, fontSize: axisFontSize)
                let runs = ink.runs.flatMap { Self.screenRuns9483($0, proxy: proxy) }
                let marks = Self.screenRuns9483(ink.marks, proxy: proxy).flatMap { $0 }
                let center = Self.endLabelCenter9483(
                    end: CGPoint(x: x, y: y), size: size,
                    lineYBeneath: Self.lineY9483(atX: x - Self.endLabelGap9483 - size.width / 2,
                                                 on: line, proxy: proxy),
                    plot: plotFrame.size, topReserve: Self.endLabelTopReserve9483,
                    ink: { span in
                        Self.inkExtent9483(runs: runs, marks: marks, across: span,
                                           halfStroke: halfStroke, markRadius: Self.inkMarkRadius9483)
                    })
                // Design's steep-finish fallback: painted only where it hides
                // none of the line; otherwise the key below names the reading.
                if Self.endLabelPlateClears9483(center: center, size: size, ink: { span in
                    Self.inkExtent9483(runs: runs, marks: marks, across: span,
                                       halfStroke: halfStroke, markRadius: Self.inkMarkRadius9483)
                }) {
                    Text(text)
                        .font(.system(size: axisFontSize, weight: .semibold))
                        .foregroundStyle(endLabelInk9483(probability: end.probability, sides: sides))
                        .lineLimit(1)
                        .fixedSize()
                        .padding(.horizontal, Self.endLabelPlatePadding9483)
                        .background(Color.systemBackground.opacity(0.85), in: RoundedRectangle(cornerRadius: 3))
                        .position(x: plotFrame.minX + center.x, y: plotFrame.minY + center.y)
                        .allowsHitTesting(false)
                        .accessibilityHidden(true)
                }
            }
        }
    }

    /// The plot-local y of `line`'s observed point nearest plot-local `x` —
    /// a real point, never an interpolation.
    static func lineY9483(atX x: CGFloat, on line: [ChartDataPoint], proxy: ChartProxy) -> CGFloat? {
        guard let date = proxy.value(atX: max(0, x), as: Date.self),
              let point = line.min(by: {
                  abs($0.date.timeIntervalSince(date)) < abs($1.date.timeIntervalSince(date))
              }) else { return nil }
        return proxy.position(forY: point.probability)
    }
}

/// #11356 — a gutter pole's direction: up for the home side, down for the
/// away side. One font size square, which `OddsChartView.gutterNameRun9483`
/// takes out of the name's run.
struct ChartGutterDirection9483: View {
    let rising: Bool
    let size: CGFloat
    let color: Color

    var body: some View {
        Image(systemName: rising ? "arrow.up" : "arrow.down")
            .font(.system(size: size * 0.8, weight: .bold))
            .foregroundStyle(color)
            .frame(width: size, height: size)
            // Undo the gutter's turn so the arrow points the way the line goes,
            // as the crest stands up (#6612).
            .rotationEffect(.degrees(ChartGutterCrest.counterRotationDegrees))
            .accessibilityHidden(true)
    }
}
