import Combine
import SwiftUI
import Charts

// MARK: - Score Differential Chart

/// Shows projected score differential (spread) and actual score difference over time.
/// Y-axis centered at 0. Positive = home team leading, negative = away team leading.
struct ScoreDifferentialChartView: View {
    @Environment(\.accessibilityDifferentiateWithoutColor) private var accessibilityDifferentiateWithoutColor
    @ScaledMetric(relativeTo: .caption2) private var scaledAxisFontSize: CGFloat = 12
    private var axisFontSize: CGFloat { EventChartTypography.labelSize(scaled: scaledAxisFontSize) }
    private var differentiateWithoutColor: Bool {
        DifferentiateWithoutColorSupport.isEnabled(accessibilityDifferentiateWithoutColor)
    }
    let history: EventHistoryResponse
    let homeTeam: String
    let awayTeam: String
    var sportKey: String?
    var commenceTime: String?
    var eventStatus: String?
    var homeTeamColor: Color?
    var awayTeamColor: Color?
    var homeTeamAbbrev: String?
    var awayTeamAbbrev: String?
    /// #4117 — the served crest, the first rung of the avatar ladder. Optional
    /// with a nil default because the ladder derives one from the team name for
    /// most teams anyway; passing it is what lets a served crest outrank a
    /// derived one, exactly as it does in the gutter above this chart.
    var homeTeamLogo: String?
    var awayTeamLogo: String?
    var forcedDomain: ClosedRange<Date>?
    /// #4974 — the page's ORIGINAL window, handed over when stored checkpoints
    /// widened `forcedDomain` past it. Bounds the score rows drawn and where the
    /// final margin is carried to (`actualCarryEdge`); the axis stays
    /// `forcedDomain`'s. Nil draws exactly as before.
    var legacyDataDomain: ClosedRange<Date>?
    /// #1833 — the narrowest inline plot on the page (`PageAxisPlotWidthPreferenceKey`),
    /// so this axis takes the SAME stride as the Win Probability chart above it
    /// rather than the one rung finer its wider plot would clear alone.
    var pageAxisPlotWidth: CGFloat = 0
    /// #8481 — the page's one All / Since Start choice, set by the picker above
    /// Win Probability. This chart has no picker of its own (Alex, 2026-09-24:
    /// one control governs both); in All its projection runs back to the start
    /// of `forcedDomain`, the run-up the chart above is showing.
    var range: OddsTimeRange = .sinceStart

    /// The chart's height and its gutter's width, named because the gutter's
    /// label run is derived from the height (#2903) — two literals that have to
    /// agree cannot be two literals.
    static let chartHeight: CGFloat = 160
    static let gutterWidth: CGFloat = 22

    @State private var selectedDate: Date?
    /// #3269 — the plot area's width, needed for the same two reasons the MATCH
    /// chart above needs it: to size the time axis, and to place the period chips
    /// in chart space rather than plot space.
    @State private var plotWidth: CGFloat = 0
    @StateObject private var periodMarkerCache = ScoreDiffPeriodMarkerCache14993()
    var onPeriodMarkersBuiltForTesting: (() -> Void)? = nil

    /// #3430 — the two ends of one differential axis. If both read the same, a
    /// curve above the midline says nothing about who is ahead, so the pair
    /// rule decides.
    ///
    /// #8425 — the names the gutter prints: the pair rule's labels when both
    /// fit this chart's shorter run whole, otherwise both crest codes
    /// (``ChartGutter/sideLabels``). `DUBAI BASKETBALL` fits the Win
    /// Probability gutter above and was cut to `DUBAI BA…` here.
    private func gutterLabels(run: CGFloat, fontSize: CGFloat) -> (away: String, home: String) {
        let awayCrest = ChartGutterCrest.resolvedURL(
            servedURL: awayTeamLogo, teamName: awayTeam, sportKey: sportKey) != nil
        let homeCrest = ChartGutterCrest.resolvedURL(
            servedURL: homeTeamLogo, teamName: homeTeam, sportKey: sportKey) != nil
        return ChartGutter.sideLabels(
            away: awayTeam, home: homeTeam,
            awayServed: awayTeamAbbrev, homeServed: homeTeamAbbrev,
            fontSize: fontSize,
            awayRun: ChartGutter.nameRun(run: run, hasCrest: awayCrest),
            homeRun: ChartGutter.nameRun(run: run, hasCrest: homeCrest),
            sportKey: sportKey
        )
    }

    private var isGameStarted: Bool {
        eventStatus == "live" || isFinished
    }

    /// Read through `EventState` rather than open-coded, so this view cannot
    /// drift from the one place native decides what "over" means (#3465).
    private var isFinished: Bool { EventState.isFinished(eventStatus) }

    /// ux/1034 B5, ported from `ScoreDifferentialChart.tsx`: the actual line is
    /// only drawn where the scoreboard counts the unit the projection is in.
    ///
    /// On a tennis match `score_history` is SETS — `1-0`, `1-1` — while
    /// `projectedHomeScore`/`projectedAwayScore` are the books' GAME spread.
    /// The teal "Actual Score Diff" line was a three-step staircase under a ±6
    /// game axis: a category error drawn as a fact. The widget keeps its
    /// projection and stops drawing a line in the wrong unit; the note below it
    /// says which two units it is refusing to mix, because a widget that just
    /// goes quiet reads as broken.
    private var vocab: SportVocab { SportVocab.forSport(sportKey) }
    private var scoreboardCountsTheUnit: Bool { vocab.scoreboardCountsTheUnit }

    /// The sentence the chart owes a reader whose actual line is missing.
    ///
    /// #3465 — IT IS TENSED, AND IT USED TO BE WRITTEN ONLY FOR A MATCH STILL
    /// BEING PLAYED. Photographed on a settled US Open match (Tabilo 0-3
    /// Zverev, event 15304537), under a hero reading `FINAL · Zverev Win` and a
    /// win-probability chart that had correctly flipped to `● Final`, this
    /// section still read:
    ///
    ///     Played games are not captured YET — the scoreboard reports sets.
    ///     The line below IS the books' PROJECTED game margin.
    ///
    /// Two false tenses on a match that is over: "yet" promises a capture that
    /// will never come, and a finished match's projection is history, not a
    /// forecast. Alex's standing ruling — settled means settled — covers the
    /// prose under a chart as much as the chart itself.
    private var unitMismatchNote: String? {
        vocab.projectedMarginNote(settled: isFinished)
    }

    private var gameStartDate: Date? {
        commenceTime?.asDate
    }

    var body: some View {
        let dataPoints = buildDataPoints()
        let hasActual = dataPoints.contains { $0.actualDiff != nil }
        let hasProjected = dataPoints.contains { $0.projectedDiff != nil }
        if !hasActual && !hasProjected {
            EmptyView()
        } else {
            VStack(alignment: .leading, spacing: 8) {
                Text("Score Differential")
                    .font(.subheadline)
                    .fontWeight(.semibold)
                    .foregroundStyle(.primary)

                if let note = unitMismatchNote {
                    Text(note)
                        .font(.caption2)
                        .foregroundStyle(.secondary)
                        .fixedSize(horizontal: false, vertical: true)
                }

                HStack(spacing: 0) {
                    // Vertical team labels: home on top (positive), away on bottom
                    // (negative). #2903 — the run is stated so a long name truncates
                    // rather than clipping, and the gutter reserves the rotated
                    // footprint rather than overdrawing the heading beside it.
                    VStack {
                        let run = ChartGutter.run(chartHeight: Self.chartHeight, verticalPadding: 8)
                        let gutterFont = axisFontSize
                        let gutter = gutterLabels(run: run, fontSize: gutterFont)
                        // #4117 — the crest, from the same shared rung the Win
                        // Probability gutter above this one climbs. Without it this
                        // page drew crests in one gutter and bare abbreviations in
                        // its immediate neighbour, for the same two teams.
                        ChartGutterLabel(run: run, width: Self.gutterWidth) {
                            HStack(spacing: 3) {
                                if differentiateWithoutColor {
                                    DifferentiateWithoutColorSupport.RoleShapeMark(
                                        role: .home,
                                        color: homeTeamColor ?? .blue,
                                        size: max(6, gutterFont * 0.6)
                                    )
                                }
                                if let url = ChartGutterCrest.resolvedURL(
                                    servedURL: homeTeamLogo, teamName: homeTeam, sportKey: sportKey) {
                                    ChartGutterCrest(url: url)
                                }
                                Text(gutter.home.uppercased())
                                    .font(.system(size: gutterFont, weight: .bold))
                                    .foregroundStyle(homeTeamColor ?? .blue)
                                    .lineLimit(1)
                            }
                        }
                        Spacer()
                        ChartGutterLabel(run: run, width: Self.gutterWidth) {
                            HStack(spacing: 3) {
                                if differentiateWithoutColor {
                                    DifferentiateWithoutColorSupport.RoleShapeMark(
                                        role: .away,
                                        color: awayTeamColor ?? .red,
                                        size: max(6, gutterFont * 0.6)
                                    )
                                }
                                if let url = ChartGutterCrest.resolvedURL(
                                    servedURL: awayTeamLogo, teamName: awayTeam, sportKey: sportKey) {
                                    ChartGutterCrest(url: url)
                                }
                                Text(gutter.away.uppercased())
                                    .font(.system(size: gutterFont, weight: .bold))
                                    .foregroundStyle(awayTeamColor ?? .red)
                                    .lineLimit(1)
                            }
                        }
                    }
                    .frame(width: Self.gutterWidth)
                    .padding(.vertical, 8)

                    chartView(dataPoints: dataPoints)
                }
                .frame(height: Self.chartHeight)

                // Legend
                HStack(spacing: 12) {
                    if hasProjected {
                        HStack(spacing: 4) {
                            if differentiateWithoutColor {
                                Path { path in
                                    path.move(to: CGPoint(x: 0, y: 1.5))
                                    path.addLine(to: CGPoint(x: 14, y: 1.5))
                                }
                                .stroke(Color.orange, style: StrokeStyle(lineWidth: 2.5, lineCap: .butt, dash: [4, 2]))
                                .frame(width: 14, height: 3)
                            } else {
                                RoundedRectangle(cornerRadius: 1)
                                    .fill(Color.orange)
                                    .frame(width: 14, height: 3)
                            }
                            Text("Projected Spread")
                                .font(.caption2)
                                .foregroundStyle(.secondary)
                        }
                    }
                    if hasActual {
                        HStack(spacing: 4) {
                            // #8997 — the swatch is the shape the chart drew.
                            if Self.actualIsALonePoint(dataPoints.map(\.actualDiff)) {
                                Circle()
                                    .fill(Color(hex: "#0d9488"))
                                    .frame(width: 6, height: 6)
                                    .frame(width: 14)
                            } else {
                                RoundedRectangle(cornerRadius: 1)
                                    .fill(Color(hex: "#0d9488"))
                                    .frame(width: 14, height: 3)
                            }
                            Text("Actual Score Diff")
                                .font(.caption2)
                                .foregroundStyle(.secondary)
                        }
                    }
                }
            }
            .padding()
            .background(Color.cardBackground)
            .clipShape(RoundedRectangle(cornerRadius: 12))
        }
    }

    // MARK: - Data

    private struct DiffPoint: Identifiable {
        let id = UUID()
        let date: Date
        let projectedDiff: Double?
        let actualDiff: Double?
    }

    private var gameEndDate: Date? {
        if let ca = history.completedAt, let d = ca.asDate {
            return d.addingTimeInterval(120)
        }
        guard isFinished else { return nil }
        // Fallback: last ESPN point
        if let espn = history.espnHistory, let last = espn.last, let d = last.timestamp.asDate {
            return d.addingTimeInterval(120)
        }
        return nil
    }

    /// The projected-margin series, bucketed to the minute.
    ///
    /// #4982 — extracted from ``buildDataPoints()`` rather than copied, because
    /// ``statesPlayedCountAbsence(history:sportKey:eventStatus:commenceTime:)``
    /// has to answer "will this chart draw?" and a second transcription of these
    /// two loops would be a rule with two spellings that drift. Both callers run
    /// THIS function, so the predicate cannot disagree with the view it predicts.
    ///
    /// `history.history` wins a minute outright; the bookmaker series only fills
    /// buckets it left empty. That precedence is the shipped behaviour and is
    /// preserved exactly.
    ///
    /// #8617 — empty where the sport's spread point is not a margin (baseball's
    /// ±1.5 run line; see `SportVocab.sportsbookSpreadIsAMargin`). The gate is
    /// HERE, not in the view, for the reason above: both callers read this
    /// function, so the chart and the page's predicate withhold together.
    private static func projectedDiffPoints(
        history: EventHistoryResponse,
        sportKey: String?,
        since startDate: Date?
    ) -> [Int: DiffPoint] {
        guard SportVocab.forSport(sportKey).sportsbookSpreadIsAMargin else { return [:] }
        // Projected spread from odds history (projected home score - projected away score)
        var projectedByMinute: [Int: DiffPoint] = [:]
        for h in history.history {
            guard let date = h.timestamp.asDate,
                  let projHome = h.projectedHomeScore,
                  let projAway = h.projectedAwayScore else { continue }
            if let start = startDate, date < start { continue }
            let bucket = Int(date.timeIntervalSince1970 / 60)
            projectedByMinute[bucket] = DiffPoint(date: date, projectedDiff: projHome - projAway, actualDiff: nil)
        }

        // Also check bookmaker history for projected scores
        for (_, bmPoints) in history.bookmakerHistory ?? [:] {
            for bm in bmPoints {
                guard let date = bm.timestamp.asDate,
                      let projHome = bm.projectedHomeScore,
                      let projAway = bm.projectedAwayScore else { continue }
                if let start = startDate, date < start { continue }
                let bucket = Int(date.timeIntervalSince1970 / 60)
                if projectedByMinute[bucket] == nil {
                    projectedByMinute[bucket] = DiffPoint(date: date, projectedDiff: projHome - projAway, actualDiff: nil)
                }
            }
        }
        return projectedByMinute
    }

    /// Does this chart put the played-count absence sentence on the screen?
    ///
    /// #4982 / #4969. Two adjacent cards told a live US Open reader the same
    /// thing twice — this chart's *"Played games are not captured yet — the
    /// scoreboard reports sets"* and, a card below, `MarketMapView`'s *"The
    /// scoreboard reports sets, this market quotes games — we do not hold the
    /// games played yet"*. Each already dedups WITHIN itself (#3503 is why the
    /// map prints one footnote under all its maps), and neither can see the
    /// other, so two correct single prints landed as one repeated admission.
    /// D102 / notice 34: the second copy adds nothing the first did not say.
    ///
    /// The page arbitrates by ORDER — this chart is rendered above the maps, and
    /// its sentence is the better one to keep because it also carries what only
    /// it knows (*"the line below is the sportsbooks' projected game margin"*).
    /// So the chart speaks and the map defers to it; where the chart is absent
    /// or silent, the map is the one that speaks and nothing is lost.
    ///
    /// THREE CONDITIONS, AND EVERY ONE IS NECESSARY. The sentence exists (the
    /// vocab guard: a sport whose scoreboard does not count the unit its markets
    /// quote), the page puts this chart on screen at all (`EventDetailView`
    /// draws it only once the match is live or over), AND this view actually
    /// draws rather than returning `EmptyView` — a chart with no series prints
    /// no note, and suppressing the map on a chart that never spoke would
    /// re-orphan the suppressed tile that #3503 exists to explain.
    ///
    /// The status gate lives HERE rather than beside the call, so that the page
    /// cannot drift from the chart it is predicting: the caller supplies the
    /// payload and this function answers for the whole rendering.
    ///
    /// `hasActual` is deliberately not consulted: whenever the note is owed,
    /// `scoreboardCountsTheUnit` is false and ``buildDataPoints()`` takes its
    /// early return with `actualByMinute` empty, so the projected series alone
    /// decides whether anything is drawn. `testTheAbsenceIsNotClaimedWithoutASeries`
    /// pins that, so the shortcut cannot quietly stop being true.
    static func statesPlayedCountAbsence(
        history: EventHistoryResponse,
        sportKey: String?,
        eventStatus: String?,
        commenceTime: String?
    ) -> Bool {
        let vocab = SportVocab.forSport(sportKey)
        // #3465 — tensed, so the tense has to be passed here too: a settled
        // match's sentence is a different string, but it is equally the one the
        // reader would otherwise meet twice.
        guard vocab.projectedMarginNote(settled: EventState.isFinished(eventStatus)) != nil else {
            return false
        }
        // The page's own render condition, restated once: a chart that is not in
        // the tree cannot have told the reader anything.
        let started = eventStatus == "live" || EventState.isFinished(eventStatus)
        guard started else { return false }
        // `isGameStarted` is true past that guard, so this is exactly the
        // `startDate` `buildDataPoints()` computes.
        return !projectedDiffPoints(history: history, sportKey: sportKey, since: commenceTime?.asDate).isEmpty
    }

    private func buildDataPoints() -> [DiffPoint] {
        let startDate = isGameStarted ? gameStartDate : nil
        let endDate = gameEndDate

        // #8481 — the projection is a pre-game number too, so All shows it over
        // the same run-up the Win Probability chart shows. The ACTUAL score keeps
        // `startDate`: a score row before first pitch belongs to another game.
        let projectionStart = Self.projectionStart(
            range: range, gameStart: startDate, window: forcedDomain)
        var projectedByMinute = Self.projectedDiffPoints(history: history, sportKey: sportKey, since: projectionStart)

        // Actual scores — only where the scoreboard counts the unit the
        // projection is quoted in. For tennis this stays empty on purpose: the
        // scoreboard's sets are not the rail's games (see `vocab`).
        var actualByMinute: [Int: (date: Date, diff: Double)] = [:]
        guard scoreboardCountsTheUnit else {
            return mergeDiffPoints(projectedByMinute: projectedByMinute,
                                   actualByMinute: actualByMinute,
                                   endDate: endDate)
        }
        for ep in history.espnHistory ?? [] {
            guard let date = ep.timestamp.asDate,
                  let hs = ep.homeScore, let as_ = ep.awayScore else { continue }
            if let start = startDate, date < start { continue }
            let bucket = Int(date.timeIntervalSince1970 / 60)
            actualByMinute[bucket] = (date, Double(hs - as_))
        }

        // Score history overrides ESPN
        for sp in history.scoreHistory ?? [] {
            guard let date = sp.timestamp.asDate else { continue }
            if let start = startDate, date < start { continue }
            let bucket = Int(date.timeIntervalSince1970 / 60)
            actualByMinute[bucket] = (date, Double(sp.homeScore - sp.awayScore))
        }

        // Fallback: win_prob_history game states (when ESPN scores are null)
        if actualByMinute.isEmpty {
            actualByMinute = Self.winProbStateScoreDiffs(history: history, since: startDate)
        }

        return mergeDiffPoints(projectedByMinute: projectedByMinute,
                               actualByMinute: actualByMinute,
                               endDate: endDate)
    }

    /// Where the projected series begins: the game's start, or — in All, with a
    /// shared window — the window's own start, never later than the game's.
    static func projectionStart(
        range: OddsTimeRange, gameStart: Date?, window: ClosedRange<Date>?
    ) -> Date? {
        guard let gameStart else { return nil }
        guard range == .all, let window else { return gameStart }
        return min(gameStart, window.lowerBound)
    }

    /// Actual score differentials read off `win_prob_history` game states, one
    /// per minute (first row wins) — the fallback when ESPN serves no scores.
    ///
    /// The synthetic live edge re-serves the last row's score at the request's
    /// own "now" (#920): a delivery time, not a score anyone observed then, so
    /// it is never an actual-score point.
    static func winProbStateScoreDiffs(history: EventHistoryResponse,
                                       since startDate: Date?) -> [Int: (date: Date, diff: Double)] {
        var byMinute: [Int: (date: Date, diff: Double)] = [:]
        // #8509 — the earliest reading in each minute across all sources (ties to
        // the alphabetically first source), so two opens of the same bytes draw
        // the same line; "first row" used to mean first in Dictionary order.
        let series = history.winProbHistory ?? [:]
        for source in series.keys.sorted() {
            for pt in series[source] ?? [] where pt.liveEdge != true {
                guard let gs = pt.gameState,
                      let hs = gs.homeScore, let as_ = gs.awayScore,
                      let date = pt.timestamp.asDate else { continue }
                if let start = startDate, date < start { continue }
                let bucket = Int(date.timeIntervalSince1970 / 60)
                if let held = byMinute[bucket], held.date <= date { continue }
                byMinute[bucket] = (date, Double(hs - as_))
            }
        }
        return byMinute
    }

    /// #8997 — does the actual series hold exactly one point?
    ///
    /// A `LineMark` through one point draws nothing, and the legend advertised
    /// "Actual Score Diff" whenever any point existed. `/events/15292394`
    /// (Dubai 78–77 Real Madrid) serves one `score_history` row — the final,
    /// stamped at `completed_at` — so the card named a teal line and drew none.
    /// A lone point is drawn as a dot (and its swatch is a dot); the journey
    /// that was never captured is not invented.
    static func actualIsALonePoint(_ actualDiffs: [Double?]) -> Bool {
        actualDiffs.lazy.compactMap { $0 }.prefix(2).count == 1
    }

    /// #9175 — a score reading is a CHANGE LOG entry: the new score holds from the
    /// reading that saw it. `.stepCenter` put every change at the midpoint between
    /// two readings, so on `/events/15196509` (NED 1–0 SRB; `score_history`
    /// 16:00:59Z 0-0, 16:30:37Z 0-1) the goal was drawn at 16:15Z, fifteen
    /// minutes before it happened. `.stepEnd` holds each value until the next
    /// reading and steps there — the web twin's `stepAfter`.
    static let actualInterpolation: InterpolationMethod = .stepEnd

    /// #9175 — the actual readings, oldest first, with the last one carried to
    /// the chart's right edge. The score does not stop being true when it stops
    /// changing: without this the NED 1–0 line ended at the goal while the game
    /// ran on at 38'. FORWARD ONLY — a minute before the first reading has no
    /// score to state. Same rule as the web's #7211.
    static func actualSteps(_ readings: [(date: Date, diff: Double)],
                            carriedTo edge: Date) -> [(date: Date, diff: Double)] {
        let sorted = readings.sorted { $0.date < $1.date }
        guard let last = sorted.last, edge > last.date else { return sorted }
        return sorted + [(date: edge, diff: last.diff)]
    }

    /// #4974 — where the final margin is carried to: the axis's right edge, or
    /// the page's original window's when that is earlier. Stored checkpoints
    /// widen the axis to their insertion times; carrying the score across that
    /// tail would draw a margin nobody observed there.
    static func actualCarryEdge(axis: ClosedRange<Date>,
                                legacyDataDomain: ClosedRange<Date>?) -> Date {
        guard let legacyDataDomain else { return axis.upperBound }
        return min(axis.upperBound, legacyDataDomain.upperBound)
    }

    /// Merge projected and actual into unified points. Extracted so the
    /// unit-gated early return above shares one exit with the normal path.
    private func mergeDiffPoints(
        projectedByMinute: [Int: DiffPoint],
        actualByMinute: [Int: (date: Date, diff: Double)],
        endDate: Date?
    ) -> [DiffPoint] {
        let allBuckets = Set(projectedByMinute.keys).union(actualByMinute.keys)
        var merged: [DiffPoint] = []
        for bucket in allBuckets {
            let proj = projectedByMinute[bucket]
            let actual = actualByMinute[bucket]
            let date = actual?.date ?? proj?.date ?? Date()
            merged.append(DiffPoint(
                date: date,
                projectedDiff: proj?.projectedDiff,
                actualDiff: actual?.diff
            ))
        }

        merged.sort { $0.date < $1.date }

        // #8481 — nothing is drawn outside the window the axis shows; the chart's
        // x-scale does not clip its marks.
        let contained = merged.filter { SharedChartWindow.contains($0.date, in: forcedDomain) }
            // #4974 — and nothing past the page's original window, on top of the
            // axis cut: a score row stamped in the checkpoint-widened tail is
            // one the original window excluded.
            .filter { SharedChartWindow.contains($0.date, in: legacyDataDomain) }
        if let endDate {
            return contained.filter { $0.date <= endDate }
        }
        return contained
    }

    // MARK: - Chart

    private func chartView(dataPoints: [DiffPoint]) -> some View {
        // The MATCH chart's plan and tick instants, on the page's narrowest plot
        // (#1833), read by both the gridlines and the drawn labels (#8481).
        let domain = chartXDomain(dataPoints: dataPoints)
        let plan = OddsChartView.xAxisPlan(
            for: domain,
            plotWidth: OddsChartView.axisPlanWidth(
                own: plotWidth, pageNarrowest: pageAxisPlotWidth),
            labelScale: axisFontSize / 9)
        let ticks = OddsChartView.xAxisContextTicks(
            for: domain, plan: plan,
            plotWidth: OddsChartView.axisPlanWidth(own: plotWidth, pageNarrowest: pageAxisPlotWidth),
            labelScale: axisFontSize / 9,
            dataRange: OddsChartView.dataDateRange(of: dataPoints.map(\.date)))
        let actualDiffs = dataPoints.compactMap(\.actualDiff)
        let projDiffs = dataPoints.compactMap(\.projectedDiff)
        let allDiffs = actualDiffs + projDiffs
        let absMax = max(allDiffs.map { abs($0) }.max() ?? 5, 5)
        let yRange = -(absMax + 2)...(absMax + 2)

        let periodMarkers = extractScoreDiffPeriodMarkers(dataPoints: dataPoints)

        return Chart {
            // Zero line
            RuleMark(y: .value("Even", 0.0))
                .lineStyle(StrokeStyle(lineWidth: 0.5, dash: [4, 4]))
                .foregroundStyle(.gray.opacity(0.4))

            // Selection indicator
            if let selectedDate {
                RuleMark(x: .value("Selected", selectedDate))
                    .lineStyle(StrokeStyle(lineWidth: 1.0))
                    .foregroundStyle(.primary.opacity(0.4))
            }

            // Period markers — light vertical gridlines at period boundaries
            ForEach(periodMarkers) { marker in
                RuleMark(x: .value("Period", marker.date))
                    .lineStyle(StrokeStyle(lineWidth: 0.5, dash: [3, 3]))
                    .foregroundStyle(.secondary.opacity(0.25))
            }

            // Projected spread (orange dashed — contrasts with teal actual)
            ForEach(dataPoints.filter { $0.projectedDiff != nil }) { point in
                LineMark(
                    x: .value("Time", point.date),
                    y: .value("Diff", point.projectedDiff!),
                    series: .value("Series", "projected")
                )
                .foregroundStyle(Color.orange)
                .lineStyle(StrokeStyle(lineWidth: 2.0, dash: [6, 3]))
                .interpolationMethod(.monotone)
            }

            // Actual score differential (teal — high contrast against orange)
            if Self.actualIsALonePoint(dataPoints.map(\.actualDiff)),
               let lone = dataPoints.first(where: { $0.actualDiff != nil }) {
                PointMark(
                    x: .value("Time", lone.date),
                    y: .value("Diff", lone.actualDiff!)
                )
                .foregroundStyle(Color(hex: "#0d9488"))
                .symbolSize(50)
            } else {
                let steps = Self.actualSteps(
                    dataPoints.compactMap { p in p.actualDiff.map { (date: p.date, diff: $0) } },
                    carriedTo: Self.actualCarryEdge(axis: domain, legacyDataDomain: legacyDataDomain))
                ForEach(Array(steps.enumerated()), id: \.offset) { _, step in
                    LineMark(
                        x: .value("Time", step.date),
                        y: .value("Diff", step.diff),
                        series: .value("Series", "actual")
                    )
                    .foregroundStyle(Color(hex: "#0d9488"))
                    .lineStyle(StrokeStyle(lineWidth: 2.5))
                    .interpolationMethod(Self.actualInterpolation)
                }
            }
        }
        .chartYScale(domain: yRange)
        .chartXScale(domain: domain)
        .chartYAxis {
            AxisMarks(position: .leading, values: .automatic(desiredCount: 5)) { value in
                AxisGridLine(stroke: StrokeStyle(lineWidth: 0.3))
                AxisValueLabel {
                    if let v = value.as(Double.self) {
                        let intVal = Int(v)
                        Text(intVal > 0 ? "+\(intVal)" : "\(intVal)")
                            .font(.system(size: axisFontSize))
                            .foregroundStyle(Color.primary)
                    }
                }
            }
        }
        .chartXAxis {
            // ONE axis, owned by the MATCH chart. This used to carry its own copy
            // of a 15/30/60-minute stride rule under a comment claiming it
            // matched `OddsChartView` — and it had not matched since the stride
            // ladder landed (#3238). On the same 47-minute domain the two stacked
            // charts, which are handed the SAME `forcedDomain` precisely so their
            // times line up, drew 12:30 · 12:40 · 12:50 · 1:00 · 1:10 above and
            // 12:30 · 12:45 · 1:00 below. Two clocks, one page. The font matches
            // for the same reason: the plan's fit is measured at 9pt (#3269).
            //
            // #1833: one planner was not enough — the INPUT differed too. This
            // plot is ~14pt wider than the one above (narrower y-gutter), and on
            // a sub-90-minute domain that cleared one more rung of the ladder:
            // 10-minute ticks under 15-minute ones. Both now plan on the page's
            // narrowest plot.
            //
            // #8481: and the labels are drawn in the overlay below, off the same
            // `ticks`, because the framework's own placement collided the last
            // pair on iOS 27 (see `ChartTimeAxisLabels`).
            AxisMarks(values: ticks) { _ in
                AxisGridLine(stroke: StrokeStyle(lineWidth: 0.15))
                    .foregroundStyle(.secondary.opacity(0.3))
                ChartTimeAxisLabels.reservedRow(format: plan.format, fontSize: axisFontSize)
            }
        }
        .chartXSelection(value: $selectedDate)
        // Period marker labels as small floating chips inside the chart.
        //
        // #3237's two corrections, which landed on the MATCH chart above and were
        // left here: `proxy.position(forX:)` is measured from the PLOT AREA's
        // origin while this GeometryReader spans the WHOLE chart, so every chip
        // was drawn a gutter's width LEFT of the period it marks, and the first
        // one sat on the y-axis label. `PeriodChipGeometry.place` also keeps a
        // chip's own width inside the plot at both ends.
        .chartOverlay { proxy in
            GeometryReader { geo in
                let plotFrame = geo[proxy.plotAreaFrame]
                let placements = PeriodChipGeometry.place(
                    periodMarkers.enumerated().compactMap { index, marker in
                        proxy.position(forX: marker.date).map {
                            PeriodChipGeometry.ChipRequest(
                                key: index, label: marker.label, rawX: Double($0))
                        }
                    },
                    plotWidth: plotFrame.width,
                    metrics: .score,
                    clearTrailingBoundary: true
                )
                Color.clear
                    .preference(key: PlotWidthPreferenceKey.self, value: plotFrame.width)
                    .preference(key: PageAxisPlotWidthPreferenceKey.self, value: plotFrame.width)
                ChartTimeAxisLabels(ticks: ticks, plan: plan, proxy: proxy, plotFrame: plotFrame)
                ForEach(placements, id: \.key) { placement in
                    Text(periodMarkers[placement.key].label)
                        .font(.system(size: 8, weight: .semibold))
                        .foregroundStyle(.secondary.opacity(0.7))
                        .fixedSize()
                        .padding(.horizontal, 3)
                        .padding(.vertical, 1)
                        .background(.ultraThinMaterial)
                        .clipShape(RoundedRectangle(cornerRadius: 3))
                        .position(x: plotFrame.minX + placement.centerX, y: 8)
                }
            }
        }
        .padding(.top, axisFontSize / 2)
        .onPreferenceChange(PlotWidthPreferenceKey.self) { width in
            plotWidth = width
        }
    }

    private func chartXDomain(dataPoints: [DiffPoint]) -> ClosedRange<Date> {
        // Use the forced domain from EventDetailView (shared with OddsChart)
        if let forced = forcedDomain { return forced }
        let start = gameStartDate ?? dataPoints.first?.date ?? Date()
        let end = gameEndDate ?? dataPoints.last?.date ?? Date()
        guard start < end else { return start...start.addingTimeInterval(3600) }
        return start...end
    }

    // MARK: - Period Markers

    private struct ScoreDiffPeriodMarker: Identifiable {
        let id = UUID()
        let date: Date
        let label: String
    }

    private final class ScoreDiffPeriodMarkerCache14993: ObservableObject {
        private var lastHistory: EventHistoryResponse?
        private var lastSportKey: String?
        private var lastMinDate: Date?
        private var lastMaxDate: Date?
        private var cached: [ScoreDiffPeriodMarker] = []

        func markers(
            history: EventHistoryResponse,
            sportKey: String?,
            minDate: Date,
            maxDate: Date,
            build: () -> [ScoreDiffPeriodMarker],
            onBuild: (() -> Void)?
        ) -> [ScoreDiffPeriodMarker] {
            if lastHistory == history,
               lastSportKey == sportKey,
               lastMinDate == minDate,
               lastMaxDate == maxDate {
                return cached
            }
            let built = build()
            onBuild?()
            lastHistory = history
            lastSportKey = sportKey
            lastMinDate = minDate
            lastMaxDate = maxDate
            cached = built
            return built
        }
    }

    private func extractScoreDiffPeriodMarkers(dataPoints: [DiffPoint]) -> [ScoreDiffPeriodMarker] {
        // Use game start as floor (period markers may precede first score data)
        let minDate = gameStartDate ?? dataPoints.first?.date ?? Date.distantPast
        let maxDate = gameEndDate ?? dataPoints.last?.date ?? Date.distantFuture

        return periodMarkerCache.markers(
            history: history,
            sportKey: sportKey,
            minDate: minDate,
            maxDate: maxDate,
            build: {
                Self.computeScoreDiffPeriodMarkers(
                    history: history,
                    sportKey: sportKey,
                    minDate: minDate,
                    maxDate: maxDate
                )
            },
            onBuild: onPeriodMarkersBuiltForTesting
        )
    }

    private static func computeScoreDiffPeriodMarkers(
        history: EventHistoryResponse,
        sportKey: String?,
        minDate: Date,
        maxDate: Date
    ) -> [ScoreDiffPeriodMarker] {
        var seenLabels: Set<String> = []
        var markers: [ScoreDiffPeriodMarker] = []

        // Extract from ESPN history
        for pt in (history.espnHistory ?? []) {
            guard let period = pt.period, !period.isEmpty,
                  let date = pt.timestamp.asDate,
                  date >= minDate, date <= maxDate else { continue }
            let label = PeriodLabel.normalize(period, sport: sportKey)
            guard !label.isEmpty, !seenLabels.contains(label) else { continue }
            seenLabels.insert(label)
            markers.append(ScoreDiffPeriodMarker(date: date, label: label))
        }

        // Supplement from win_prob_history game_state: the earliest sighting per
        // label across every source, never the first source a Dictionary yields
        // (#8509 — the same rule as the probability chart above this one).
        for sighting in WinProbPeriodSightings.earliest(
            in: history.winProbHistory, sportKey: sportKey, admits: { $0 >= minDate && $0 <= maxDate }
        ) where !seenLabels.contains(sighting.label) {
            seenLabels.insert(sighting.label)
            markers.append(ScoreDiffPeriodMarker(date: sighting.date, label: sighting.label))
        }

        let sorted = markers.sorted { $0.date < $1.date }
        var filtered: [ScoreDiffPeriodMarker] = []
        for marker in sorted {
            if let last = filtered.last, marker.date.timeIntervalSince(last.date) < 120 {
                continue
            }
            filtered.append(marker)
        }
        return filtered
    }

    /// Delegates to `PeriodLabel.normalize` — the single implementation (#1831).
    /// This file used to carry its own copy; the two had drifted.
    ///
    /// `sportKey` is passed for #4888, for a BARE period number only — see the
    /// twin note in `OddsChartView`. Both charts stack on one event page, so a
    /// sport threaded into one and not the other is exactly the drift #1831
    /// deleted the copies to prevent.
    private func normalizePeriodLabel(_ raw: String) -> String {
        PeriodLabel.normalize(raw, sport: sportKey)
    }
}
