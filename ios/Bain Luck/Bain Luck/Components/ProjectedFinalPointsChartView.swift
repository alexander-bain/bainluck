import Combine
import SwiftUI
import Charts

/// Optional football and basketball module (`ProjectedFinalPointsSeries.leagues`),
/// secondary to the overall win probability.
/// The caller supplies one named book's proven full-game history and request cutoff.
///
/// #10549 (native twin of web #10539, Alex on 14781135): one chart, read at a
/// glance. The full timeline and its latest (or last) valid projection are the
/// whole view — the inspection slider is gone and nothing replaces it; the
/// readout above the plot carries both quantities and their recorded times as
/// text. The plot is taller, the sportsbook sits in "How to read this" instead
/// of an unexplained name under the heading, and the game's OBSERVED period
/// boundaries are marked where they were observed.
struct ProjectedFinalPointsChartView: View {
    @ScaledMetric(relativeTo: .caption2) private var scaledAxisFontSize: CGFloat = 12
    private var axisFontSize: CGFloat { EventChartTypography.labelSize(scaled: scaledAxisFontSize) }
    let input: ProjectedFinalPointsSeries.Input
    let homeTeam: String
    let awayTeam: String
    let homeColor: Color
    let awayColor: Color
    /// The history's served `period_markers`; only observed ones are drawn
    /// (`gameStateMarkers`).
    var periodMarkers: [PeriodMarkerPayload]? = nil
    var sportKey: String? = nil
    /// #12889 / #10573 — the page's own whole-number projected pair (`111` and
    /// `114`), printed above the chart before and during the game so the card
    /// never disagrees with the headline while the lines show one book's movement.
    var pageProjectedPair: (away: Int, home: Int)? = nil
    var renderExpandedBodyOnly: Bool = false
    var onPeriodMarkersBuiltForTesting: (() -> Void)? = nil

    @State private var expanded = false
    // The card and the full-screen sheet open their details apart, so Done
    // never returns to a card that grew behind the sheet.
    @State private var detailsShown = false
    @State private var expandedDetailsShown = false
    @State private var plotWidth: CGFloat = 0
    @StateObject private var markerCache = GameStateMarkerCache14993()
    @Environment(\.dynamicTypeSize) private var dynamicTypeSize
    @Environment(\.accessibilityDifferentiateWithoutColor) private var accessibilityDifferentiateWithoutColor

    private var differentiateWithoutColor: Bool {
        DifferentiateWithoutColorSupport.isEnabled(accessibilityDifferentiateWithoutColor)
    }

    static func teamRole(isHome: Bool) -> DifferentiateWithoutColorSupport.TeamRole {
        isHome ? .home : .away
    }

    static func pointSymbolSize(isLatest: Bool, differentiateWithoutColor: Bool) -> CGFloat {
        (isLatest && differentiateWithoutColor) ? 80 : 22
    }

    static let title = "Projected final score"
    static let inlinePlotHeight: CGFloat = 300
    static let expandedPlotHeight: CGFloat = 400
    static let defaultInlinePlotWidth: CGFloat = 295
    /// The strip above the plot that holds the period chips, so a chip never
    /// sits on a line near the top of the scale.
    static let markerStripHeight: CGFloat = 16

    /// #14826: standard-text fullscreen fills the available viewport without pushing
    /// `"How to read this"` below the bottom edge, while allowing ScrollView when expanded.
    static func fullscreenPlotHeight14826(
        availableHeight: CGFloat,
        isAccessibilitySize: Bool,
        hasMarkers: Bool
    ) -> CGFloat {
        guard !isAccessibilitySize else { return expandedPlotHeight }
        let strip = hasMarkers ? markerStripHeight : 0
        let reservedChrome: CGFloat = 172
        return max(240, availableHeight - reservedChrome - strip)
    }
    static let axisTypeCeiling: DynamicTypeSize = .xxLarge
    static let expandSymbol = "arrow.up.left.and.arrow.down.right"
    /// Apple's minimum comfortable tap target.
    static let minimumTapTarget: CGFloat = 44

    private var full: ProjectedFinalPointsSeries? { ProjectedFinalPointsSeries.build(input) }

    private final class GameStateMarkerCache14993: ObservableObject {
        private var lastMarkersPayload: [PeriodMarkerPayload]?
        private var lastSportKey: String?
        private var lastStart: Date?
        private var lastEnd: Date?
        private var lastPhase: ProjectedFinalPointsSeries.Phase?
        private var lastFloor: Date?
        private var cached: [GameStateMarker] = []

        func markers(
            payload: [PeriodMarkerPayload]?,
            sportKey: String?,
            series: ProjectedFinalPointsSeries,
            floor: Date?,
            onBuild: (() -> Void)?
        ) -> [GameStateMarker] {
            if lastMarkersPayload == payload,
               lastSportKey == sportKey,
               lastStart == series.start,
               lastEnd == series.end,
               lastPhase == series.phase,
               lastFloor == floor {
                return cached
            }
            let built = ProjectedFinalPointsChartView.gameStateMarkers(
                payload,
                sportKey: sportKey,
                series: series,
                floor: floor
            )
            onBuild?()
            lastMarkersPayload = payload
            lastSportKey = sportKey
            lastStart = series.start
            lastEnd = series.end
            lastPhase = series.phase
            lastFloor = floor
            cached = built
            return built
        }
    }

    var body: some View {
        if let full {
            let markers = markerCache.markers(
                payload: periodMarkers,
                sportKey: sportKey,
                series: full,
                floor: input.kickoffAt ?? input.scoreObservationStartAt,
                onBuild: onPeriodMarkersBuiltForTesting
            )
            if renderExpandedBodyOnly {
                fullscreenChart(full: full, markers: markers)
            } else {
                content(full: full, markers: markers, height: Self.inlinePlotHeight, details: $detailsShown)
                    #if os(iOS)
                    .fullScreenCover(isPresented: $expanded) {
                        fullscreenChart(full: full, markers: markers)
                    }
                    #else
                    .sheet(isPresented: $expanded) {
                        fullscreenChart(full: full, markers: markers)
                            .frame(minWidth: 800, minHeight: 500)
                    }
                    #endif
            }
        }
    }

    func fullscreenViewForTesting() -> some View {
        var copy = self
        copy.renderExpandedBodyOnly = true
        return copy
    }

    @ViewBuilder
    private func fullscreenChart(full: ProjectedFinalPointsSeries, markers: [GameStateMarker]) -> some View {
        NavigationStack {
            GeometryReader { proxy in
                ScrollView {
                    let plotHeight = Self.fullscreenPlotHeight14826(
                        availableHeight: proxy.size.height,
                        isAccessibilitySize: dynamicTypeSize.isAccessibilitySize,
                        hasMarkers: !markers.isEmpty
                    )
                    content(
                        full: full,
                        markers: markers,
                        height: plotHeight,
                        details: $expandedDetailsShown,
                        isExpandedSurface: true,
                        fillsHeight: false
                    )
                    .padding()
                    .frame(
                        minWidth: proxy.size.width,
                        maxWidth: .infinity,
                        minHeight: dynamicTypeSize.isAccessibilitySize ? nil : proxy.size.height,
                        alignment: .topLeading
                    )
                }
            }
            .frame(maxWidth: .infinity, maxHeight: .infinity)
            .navigationTitle(Self.title)
            #if os(iOS)
            .navigationBarTitleDisplayMode(.inline)
            #endif
            .toolbar {
                ToolbarItem(placement: .confirmationAction) {
                    Button("Done") { expanded = false }
                        .accessibilityHint("Closes the fullscreen chart")
                }
            }
        }
    }

    private func content(
        full: ProjectedFinalPointsSeries,
        markers: [GameStateMarker],
        height: CGFloat,
        details: Binding<Bool>,
        isExpandedSurface: Bool = false,
        fillsHeight: Bool = false
    ) -> some View {
        VStack(alignment: .leading, spacing: 12) {
            if !isExpandedSurface {
                HStack(alignment: .top) {
                    Text(Self.title).font(.headline).fixedSize(horizontal: false, vertical: true)
                    Spacer()
                    if !expanded {
                        // #10549 — the glyph keeps its place in the header while the
                        // button around it is at least 44×44 pt, so the tap target is
                        // not the 20×19 pt icon and the header does not grow.
                        Image(systemName: Self.expandSymbol)
                            .hidden()
                            .overlay {
                                Button { expanded = true } label: {
                                    Image(systemName: Self.expandSymbol)
                                        .foregroundStyle(DS.blueReadable)
                                        .frame(minWidth: Self.minimumTapTarget, minHeight: Self.minimumTapTarget)
                                        .contentShape(Rectangle())
                                }
                                .accessibilityLabel("Expand projected final score")
                            }
                    }
                }
            }
            readout(full)
            // The chip strip is added on top, so it never eats the plot's height.
            if fillsHeight {
                plot(full, markers: markers)
                    .frame(minHeight: height + (markers.isEmpty ? 0 : Self.markerStripHeight), maxHeight: .infinity)
            } else {
                plot(full, markers: markers)
                    .frame(height: height + (markers.isEmpty ? 0 : Self.markerStripHeight))
            }
            // #12578 — the method notes and the recorded times live behind
            // "How to read this"; the card itself carries no grey sentence.
            DisclosureGroup(isExpanded: details) {
                VStack(alignment: .leading, spacing: 8) {
                    Text(Self.recordedLine(for: full))
                    Text(Self.legend(for: full))
                    if let note = Self.scoreStartNote(for: full) {
                        Text(note)
                    }
                    if full.latestIntervalUnavailable {
                        Text("Latest interval unavailable. Last recorded projection shown.")
                    }
                    if full.kickoffProjection != nil {
                        Text("The open dot at kickoff is the projection when the game began.")
                    }
                    if full.phase != .after, pageProjectedPair != nil {
                        Text("The numbers above are this page's projected final, the same as at the top of the page. The lines show how one sportsbook's projection moved.")
                    }
                    Text(Self.sourceExplanation(for: full))
                    if !markers.isEmpty {
                        Text(Self.markerExplanation(sportKey: input.sportKey))
                    }
                }
                .font(.caption).foregroundStyle(DS.textSecondaryReadable)
                .fixedSize(horizontal: false, vertical: true)
                .frame(maxWidth: .infinity, alignment: .leading)
                .padding(.top, 4)
            } label: {
                Text("How to read this")
                    .foregroundStyle(DS.blueReadable)
            }
            .tint(DS.blueReadable)
            .font(.caption)
            .fixedSize(horizontal: false, vertical: true)
            .layoutPriority(1)
        }
        // No implicit movement or animation, so there is nothing for Reduce Motion to stop.
        .accessibilityIdentifier("projected-final-points-10239")
    }

    /// #10478 — before kickoff nothing has been scored, so the legend never
    /// names a dashed line the chart does not draw.
    static func legend(for full: ProjectedFinalPointsSeries) -> String {
        full.actualSteps.isEmpty
            ? "Solid: projected final score. Forecasts are not results."
            : "Solid: projected final score. Dashed: actual score. Forecasts are not results."
    }

    /// #10549 — the one sportsbook, named where it is explained. True
    /// one-book semantics: never a blend, an average or our own forecast.
    static func sourceExplanation(for full: ProjectedFinalPointsSeries) -> String {
        "Projection source: \(full.sourceName). Each team's projected final score comes from that one sportsbook's "
            + "expected winning margin and total points for the full game, recorded together. It is not the Bain Luck "
            + "probability above and not an average of sources. The last projection is never joined to the score."
    }

    /// The period vocabulary is the league's own: men's college basketball
    /// plays halves, so its breaks are never called quarters.
    static func markerExplanation(sportKey: String) -> String {
        let periods = ProjectedFinalPointsSeries.leagues[sportKey]?.firstPeriod == "1H" ? "1H, HT, 2H, OT" : "Q1–Q4, HT, OT"
        return "The thin vertical lines mark each period break (\(periods)) at the time it was observed. "
            + "A break first seen in progress can be a little after it began."
    }

    private func readout(_ series: ProjectedFinalPointsSeries) -> some View {
        let pair = series.phase == .after ? nil : pageProjectedPair
        return VStack(alignment: .leading, spacing: 6) {
            let layout = dynamicTypeSize.isAccessibilitySize ? AnyLayout(VStackLayout(alignment: .leading, spacing: 8)) : AnyLayout(HStackLayout(alignment: .top, spacing: 20))
            layout {
                // #12578 — away first, matching the page title.
                teamReadout(awayTeam, isHome: false, pagePoints: pair?.away, forecast: series.latest.away, actual: series.latestActual?.away, color: awayColor, phase: series.phase)
                teamReadout(homeTeam, isHome: true, pagePoints: pair?.home, forecast: series.latest.home, actual: series.latestActual?.home, color: homeColor, phase: series.phase)
                // #12578 — show an age mark only when the book's own projection is stale.
                if pair == nil, let mark = Self.ageMark(for: series, now: input.asOf) {
                    mark.padding(.top, 3)
                }
            }
        }
    }

    /// #12578 — the price-age mark beside the projected numbers, by the app's
    /// one rule (`PriceAgeMarkView`, the live cadence a sportsbook row uses).
    /// Nil while the projection is inside its cadence, and nil once the game is
    /// over: a finished game's last projection is old by definition, and the
    /// card already says the game is final.
    static func ageMark(for series: ProjectedFinalPointsSeries, now: Date = Date()) -> PriceAgeMarkView? {
        guard series.phase != .after else { return nil }
        return PriceAgeMarkView(observedAt: series.latest.at.ISO8601Format(), cadence: .live, now: now)
    }

    /// #12578 — said only when the dashed score line starts after the chart
    /// opens: the score is drawn from its first recorded reading, and the floor
    /// gave no score to open it with.
    static func scoreStartNote(for series: ProjectedFinalPointsSeries) -> String? {
        guard !series.scoreOpensAtFloor, let first = series.actualSteps.first,
              first.at > windowStart(series) else { return nil }
        return "The dashed score line starts at the first recorded score."
    }

    /// #12578 — where the drawn window begins: kickoff once a game has
    /// started and a projection was holding then, else the series' own start.
    static func windowStart(_ series: ProjectedFinalPointsSeries) -> Date {
        guard series.phase != .before, let kickoff = series.kickoffProjection?.at,
              kickoff >= series.start, kickoff < series.end else { return series.start }
        return kickoff
    }

    /// #12578 — the runs the chart draws: nothing before the window's start,
    /// and once it opens at kickoff, the run in play then begins at the kickoff
    /// projection, so the line and its open dot start exactly at the edge.
    static func drawnSegments(_ series: ProjectedFinalPointsSeries) -> [[ProjectedFinalPointsSeries.Point]] {
        let start = windowStart(series)
        guard start > series.start, let kickoff = series.kickoffProjection else { return series.segments }
        var runs: [[ProjectedFinalPointsSeries.Point]] = []
        var placedKickoff = false
        for run in series.segments {
            let kept = run.filter { $0.at > start }
            let spansKickoff = run.contains { $0.at <= start && $0.holdEnd >= start }
            if spansKickoff && !placedKickoff {
                runs.append([kickoff] + kept)
                placedKickoff = true
            } else if !kept.isEmpty {
                runs.append(kept)
            }
        }
        return runs
    }

    /// #12578 — "Latest projection recorded Nov 10, 7:12 PM PT", with the score's
    /// time after a dot when one is held. Behind "How to read this", not on the card.
    static func recordedLine(for series: ProjectedFinalPointsSeries) -> String {
        let projection = "\(readingLabel(for: series)) recorded \(series.latest.at.formatted(date: .abbreviated, time: .shortened)) \(clockZoneLabel(for: series.latest.at))"
        guard let actual = series.latestActual else { return projection }
        return projection + " · score \(actual.at.formatted(date: .omitted, time: .shortened)) \(clockZoneLabel(for: actual.at))"
    }

    /// Which projection the readout prints: the latest while it can still
    /// move, the last one once the game is over.
    static func readingLabel(for series: ProjectedFinalPointsSeries) -> String {
        series.phase == .after ? "Last projection" : "Latest projection"
    }

    static func wholePoints(_ value: Double) -> Int {
        Int(value.rounded())
    }

    static func projectedReadoutText(
        pagePoints: Int?,
        forecast: Double,
        phase: ProjectedFinalPointsSeries.Phase
    ) -> String {
        if phase != .after, let pagePoints {
            return "\(pagePoints) projected"
        }
        return "\(wholePoints(forecast)) projected"
    }

    private func teamReadout(
        _ team: String,
        isHome: Bool,
        pagePoints: Int?,
        forecast: Double,
        actual: Double?,
        color: Color,
        phase: ProjectedFinalPointsSeries.Phase
    ) -> some View {
        VStack(alignment: .leading, spacing: 4) {
            HStack(spacing: 5) {
                if differentiateWithoutColor {
                    DifferentiateWithoutColorSupport.RoleShapeMark(
                        role: Self.teamRole(isHome: isHome),
                        color: color,
                        size: 10
                    )
                }
                Text(team).font(.subheadline.bold()).foregroundStyle(color)
            }
            Text(Self.projectedReadoutText(pagePoints: pagePoints, forecast: forecast, phase: phase))
                .font(.subheadline.monospacedDigit())
            if let actual {
                Text("\(Self.wholePoints(actual)) scored")
                    .font(.caption.monospacedDigit()).foregroundStyle(DS.textSecondaryReadable)
            }
        }
        .fixedSize(horizontal: false, vertical: true)
        .accessibilityElement(children: .combine)
    }

    /// #12889 — keeps X-axis time labels inset inside the plot (`ChartTimeAxisLabels`)
    /// and drops any tick whose edge-clamped label would crowd its neighbour, so no
    /// time label is ever truncated (`"1…"`) or overprinted.
    static func nonCollidingTicks(
        _ candidates: [Date],
        positions: [CGFloat],
        plotWidth: CGFloat,
        labelWidth: CGFloat
    ) -> [Date] {
        let count = min(candidates.count, positions.count)
        guard count > 0 else { return [] }
        let centers = OddsChartView.xAxisLabelCenters(
            tickPositions: Array(positions.prefix(count)),
            plotWidth: plotWidth,
            labelWidth: labelWidth
        )
        let minStep = labelWidth + OddsChartView.xAxisLabelMinGap
        var kept: [Date] = [candidates[0]]
        var lastCenter = centers[0]
        for idx in 1..<count {
            if centers[idx] - lastCenter >= minStep {
                kept.append(candidates[idx])
                lastCenter = centers[idx]
            }
        }
        return kept
    }

    // MARK: - Game-state markers

    /// One period boundary this chart draws.
    struct GameStateMarker: Equatable {
        let label: String
        let at: Date
        /// `boundary_observed`: the instrument saw the period begin. Anything
        /// else it admitted is a first observation of the period in progress.
        let boundaryObserved: Bool
    }

    /// #10549 — the period boundaries drawn here, by the phone's own evidence
    /// rule (#3348 / #6718, `OddsChartView.servedPeriodMarkers`): only a served
    /// marker a NAMED instrument observed, at its own timestamp. An estimated
    /// or source-less marker is absent, never drawn as timing. Nothing before
    /// the game (a scheduled page draws forecasts only, and the span's
    /// pre-game hour is not game state: `floor` is the observed start the
    /// mount floored the scores at), nothing after the drawn span (so nothing
    /// later than now on a live game), and the span is never stretched to
    /// reach one. One marker per period, the earliest.
    static func gameStateMarkers(_ markers: [PeriodMarkerPayload]?, sportKey: String?,
                                 series: ProjectedFinalPointsSeries, floor: Date?) -> [GameStateMarker] {
        guard series.phase != .before, let floor else { return [] }
        let from = max(floor, series.start)
        var seen: Set<String> = []
        return OddsChartView.servedPeriodMarkers(from: markers, sportKey: sportKey)
            .filter { $0.isObserved && $0.date >= from && $0.date <= series.end }
            .compactMap { boundary -> GameStateMarker? in
                guard seen.insert(boundary.label).inserted else { return nil }
                return GameStateMarker(label: boundary.label, at: boundary.date,
                                       boundaryObserved: boundary.provenance.precision == "boundary_observed")
            }
    }

    /// What VoiceOver hears for the markers the eye sees.
    static func markersSpoken(_ markers: [GameStateMarker]) -> String {
        guard !markers.isEmpty else { return "" }
        return "Game state marked on the chart: " + markers.map { marker in
            "\(PeriodLabel.spoken(marker.label)) \(marker.boundaryObserved ? "began" : "first seen in progress") "
                + "\(marker.at.formatted(date: .omitted, time: .shortened)) \(clockZoneLabel(for: marker.at))"
        }.joined(separator: ", ") + "."
    }

    /// #12639 — thins drawn point symbols on dense runs (>36 points) using the
    /// same stride as `OddsChartView` (`EventAtlasChartMarks11666.solidMarkStride`),
    /// always keeping the first and last reading marks while the connected line
    /// still passes through every vertex.
    static func showsReadingMark(at index: Int, count: Int) -> Bool {
        guard index >= 0, index < count else { return false }
        let stride = EventAtlasChartMarks11666.solidMarkStride(pointCount: count)
        return index == 0 || index == count - 1 || index % stride == 0
    }

    // MARK: - Plot

    private func plot(_ series: ProjectedFinalPointsSeries, markers: [GameStateMarker]) -> some View {
        let xStart = Self.windowStart(series)
        let xEnd = max(series.end, xStart.addingTimeInterval(1))
        let xDomain = xStart...xEnd
        let effectiveWidth = plotWidth > 0 ? plotWidth : Self.defaultInlinePlotWidth
        let labelScale = axisFontSize / 9
        let plan = OddsChartView.xAxisPlan(
            for: xDomain,
            plotWidth: effectiveWidth,
            labelScale: labelScale
        )
        let ticks = OddsChartView.xAxisContextTicks(
            for: xDomain,
            plan: plan,
            plotWidth: effectiveWidth,
            labelScale: labelScale
        )
        return Chart {
            ForEach(Array(markers.enumerated()), id: \.offset) { _, marker in
                RuleMark(x: .value("Period", marker.at))
                    .lineStyle(StrokeStyle(lineWidth: 0.75, dash: [4, 4]))
                    .foregroundStyle(.secondary.opacity(0.5))
            }
            ForEach(Array(Self.drawnSegments(series).enumerated()), id: \.offset) { segment in
                let segmentPoints = segment.element
                ForEach([0, 1], id: \.self) { side in
                    let role = Self.teamRole(isHome: side == 0)
                    let lineDash = DifferentiateWithoutColorSupport.dashPattern(
                        for: role,
                        enabled: differentiateWithoutColor
                    )
                    ForEach(Array(segmentPoints.enumerated()), id: \.offset) { entry in
                        let point = entry.element
                        let value = side == 0 ? point.home : point.away
                        let isLatest = (entry.offset == segmentPoints.count - 1)
                        LineMark(x: .value("Recorded", point.at), y: .value("Projected points", value),
                                 series: .value("Line", "forecast-\(segment.offset)-\(side)"))
                            .interpolationMethod(.linear)
                            .foregroundStyle(side == 0 ? homeColor : awayColor)
                            .lineStyle(StrokeStyle(lineWidth: 2.5, dash: lineDash))
                        if Self.showsReadingMark(at: entry.offset, count: segmentPoints.count) {
                            PointMark(x: .value("Recorded", point.at), y: .value("Projected points", value))
                                .foregroundStyle(side == 0 ? homeColor : awayColor)
                                .symbol(DifferentiateWithoutColorSupport.symbol(for: role))
                                .symbolSize(Self.pointSymbolSize(isLatest: isLatest, differentiateWithoutColor: differentiateWithoutColor))
                        }
                    }
                }
            }
            // #12578 — the projection the game began with, marked at kickoff:
            // an open dot per team, on top of the line it starts.
            if let kickoff = series.kickoffProjection {
                ForEach([0, 1], id: \.self) { side in
                    PointMark(x: .value("Kickoff", kickoff.at),
                              y: .value("Projected points", side == 0 ? kickoff.home : kickoff.away))
                        .symbol {
                            if differentiateWithoutColor && side == 1 {
                                Rectangle()
                                    .fill(Color.cardBackground)
                                    .overlay(Rectangle().strokeBorder(awayColor, lineWidth: 2))
                                    .frame(width: 9, height: 9)
                                    .rotationEffect(.degrees(45))
                            } else {
                                Circle()
                                    .strokeBorder(side == 0 ? homeColor : awayColor, lineWidth: 2)
                                    .background(Circle().fill(Color.cardBackground))
                                    .frame(width: 10, height: 10)
                            }
                        }
                        .accessibilityLabel("Projection at kickoff")
                }
            }
            ForEach([0, 1], id: \.self) { side in
                let actualDash: [CGFloat] = (differentiateWithoutColor && side == 1) ? [2, 2] : [4, 3]
                ForEach(Array(drawnActuals(series).enumerated()), id: \.offset) { entry in
                    LineMark(x: .value("Score recorded", entry.element.at),
                             y: .value("Points scored", side == 0 ? entry.element.home : entry.element.away),
                             series: .value("Line", "actual-\(side)"))
                        .interpolationMethod(.stepEnd)
                        .foregroundStyle((side == 0 ? homeColor : awayColor).opacity(0.8))
                        .lineStyle(StrokeStyle(lineWidth: 1.5, dash: actualDash))
                    if drawnActuals(series).count == 1 {
                        PointMark(x: .value("Score recorded", entry.element.at),
                                  y: .value("Points scored", side == 0 ? entry.element.home : entry.element.away))
                            .foregroundStyle((side == 0 ? homeColor : awayColor).opacity(0.8))
                            .symbol(differentiateWithoutColor ? DifferentiateWithoutColorSupport.symbol(for: Self.teamRole(isHome: side == 0)) : .square)
                            .symbolSize(differentiateWithoutColor ? 36 : 18)
                    }
                }
            }
        }
        // #12578 — once a game has started the chart opens at kickoff, so
        // in-game movement isn't squeezed by the hour before it.
        .chartXScale(domain: Self.windowStart(series)...max(series.end, Self.windowStart(series).addingTimeInterval(1)))
        .chartYScale(domain: series.yMin...series.yMax)
        .chartXAxis {
            AxisMarks(values: ticks) { _ in
                AxisGridLine(stroke: StrokeStyle(lineWidth: 0.15))
                    .foregroundStyle(.secondary.opacity(0.3))
                ChartTimeAxisLabels.reservedRow(format: plan.format, fontSize: axisFontSize)
            }
        }
        .chartYAxis { AxisMarks(values: series.yTicks) }
        .chartLegend(.hidden)
        // The chips ride the shared placement (#3237 / #3817): measured widths,
        // kept inside the plot, a chip dropped only when there is no room for it
        // — its rule line stays. They sit in a strip above the plot.
        .chartOverlay { proxy in
            GeometryReader { geo in
                let plotFrame = geo[proxy.plotAreaFrame]
                let labelWidth = OddsChartView.xAxisLabelWidth(for: plan.labelStyle) * axisFontSize / 9
                let placedTicks = ticks.compactMap { tick in
                    proxy.position(forX: tick).map { (tick, $0) }
                }
                let visibleTicks = Self.nonCollidingTicks(
                    placedTicks.map(\.0),
                    positions: placedTicks.map(\.1),
                    plotWidth: plotFrame.width,
                    labelWidth: labelWidth
                )
                let placements = PeriodChipGeometry.place(
                    markers.enumerated().compactMap { index, marker in
                        proxy.position(forX: marker.at).map {
                            PeriodChipGeometry.ChipRequest(key: index, label: marker.label, rawX: Double($0))
                        }
                    },
                    plotWidth: plotFrame.width,
                    metrics: .score)
                Color.clear
                    .onAppear {
                        if plotFrame.width > 0 && abs(plotFrame.width - plotWidth) > 1 {
                            plotWidth = plotFrame.width
                        }
                    }
                    .onChange(of: plotFrame.width) { _, w in
                        if w > 0 && abs(w - plotWidth) > 1 {
                            plotWidth = w
                        }
                    }
                ChartTimeAxisLabels(ticks: visibleTicks, plan: plan, proxy: proxy, plotFrame: plotFrame)
                ForEach(placements, id: \.key) { placement in
                    Text(markers[placement.key].label)
                        .font(.system(size: 8, weight: .semibold))
                        .foregroundStyle(DS.textSecondaryReadable)
                        .padding(.horizontal, 3)
                        .padding(.vertical, 1)
                        .position(x: plotFrame.minX + placement.centerX,
                                  y: plotFrame.minY - Self.markerStripHeight / 2)
                }
            }
        }
        .padding(.top, markers.isEmpty ? 0 : Self.markerStripHeight)
        // At accessibility sizes the axis labels outgrew the plot ("10…", and a
        // y-axis wider than its gutter). The values, times and markers are all
        // in the readout and the spoken element, which keep scaling; the axes
        // stop at the largest size that still reads whole.
        .dynamicTypeSize(...Self.axisTypeCeiling)
        // Values, team names and recorded times are in the readout above; this
        // element speaks the span and the game-state markers it draws.
        .accessibilityElement(children: .ignore)
        // #12578 (Builder C's review): the span spoken is the span drawn, from kickoff once started.
        .accessibilityLabel("Projected final score chart, \(Self.windowStart(series).formatted(date: .omitted, time: .shortened)) to \(series.end.formatted(date: .omitted, time: .shortened)) \(clockZoneLabel(for: series.end))")
        .accessibilityValue(Self.markersSpoken(markers))
    }

    private func drawnActuals(_ series: ProjectedFinalPointsSeries) -> [ProjectedFinalPointsSeries.Actual] {
        var points = series.actualSteps.filter { $0.at >= series.start }
        if let prior = series.actualSteps.last(where: { $0.at < series.start }) {
            points.insert(.init(at: series.start, home: prior.home, away: prior.away), at: 0)
        }
        if let last = points.last, last.at < series.end {
            // Holds recorded score state, never appended to the forecast series.
            points.append(.init(at: series.end, home: last.home, away: last.away))
        }
        return points
    }
}
