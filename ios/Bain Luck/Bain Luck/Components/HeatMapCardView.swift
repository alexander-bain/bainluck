import SwiftUI

// MARK: - Heatmap Cell Grid

/// Renders a threshold heatmap as a horizontal strip of 3-8 emerald-intensity cells.
/// Each cell represents a binary market threshold; probability drives the emerald
/// opacity ramp so you can read at a glance where belief crosses 50%.
struct HeatMapCardView: View {
    let data: FeedFuturesData
    @Binding var navigationPath: NavigationPath
    var onOpen: (() -> Void)? = nil
    var now: Date = Date()

    /// #6343 — the price-age reveal, open or closed. See `PriceAgeMarkView`.
    @State private var revealedPriceAge: String?

    /// Cap visible cells so each is wide enough to read at 375pt phone width
    /// (#902-follow-up: 8 cells crammed the labels to ~7pt and truncated them).
    /// Overflow is surfaced as "+N more" rather than shrinking everything.
    private let maxCells = 5

    /// Dynamic-type-aware label size so the threshold labels respect the user's
    /// text-size setting instead of a hardcoded 11pt.
    @ScaledMetric(relativeTo: .caption) private var labelFontSize: CGFloat = 12
    @Environment(\.dynamicTypeSize) private var dynamicTypeSize
    @Environment(\.discoverNarrowTwoColumn13914) private var isNarrowTwoColumn
    @Environment(\.discoverCardLikeAction420D) private var likeAction

    // MARK: - Derived data

    private var sortedPoints: [FeedDiscoverThresholdPoint] {
        let priced = (data.discoverCard?.thresholdPoints ?? [])
            .filter { $0.probability != nil }
        let distOutcomes = data.discoverCard?.distributionOutcomes
        return heatMapSortedPoints(priced, distributionOutcomes: distOutcomes, now: now)
    }

    /// #8713 — the rungs the cells draw: a window around the rung the caption
    /// names, not the first five. See `heatMapDrawnRungs`.
    private var cells: [HeatMapCell] {
        heatMapDrawnRungs(
            sortedPoints,
            maxCells: maxCells,
            distributionOutcomes: data.discoverCard?.distributionOutcomes,
            now: now
        ).map { point in
            HeatMapCell(
                label: compactThresholdLabel(point.label),
                probability: point.probability ?? 0,
                percent: DiscoverOptionPercent14071.of(point.label, at: point.probability, in: data)
            )
        }
    }

    /// The labels of the cells the card draws, in order. Internal so the guard
    /// reads what the card draws, not only the helper it calls.
    var drawnLabels: [String] { cells.map(\.label) }

    /// The chance each drawn cell prints, in the same order.
    var drawnPercents: [String] { cells.map { $0.number + "%" } }

    private var overflowCount: Int {
        max(0, sortedPoints.count - maxCells)
    }

    private var categoryLabel: String {
        sportCategoryDisplayName(data.sportName ?? data.llmSportCategory).uppercased()
    }

    /// #4081 — a UTC-midnight `resolution_date` is a declared calendar date, not
    /// an instant; localising it drew the day before west of UTC.
    /// #8836 — a date ladder whose rungs run past the served date prints no line
    /// at all rather than one rung's close as the card's; see
    /// `heatMapDateLadderRunsPastResolution`. Internal so the guard reads the
    /// header the card draws, not only the helper it calls.
    var resolvesText: String? {
        if heatMapDateLadderRunsPastResolution(sortedPoints, resolutionDate: data.resolutionDate) { return nil }
        guard let text = CalendarDeadline.format(data.resolutionDate, style: .monthDay) else { return nil }
        return "Resolves \(text)"
    }

    var lastAbove50Label: String? {
        // Derive from ALL thresholds (not the capped cells) so the crossover
        // summary stays correct even when cells overflow past maxCells.
        guard let rung = heatMapBetterThanEvenRung(
            sortedPoints,
            distributionOutcomes: data.discoverCard?.distributionOutcomes,
            now: now
        ) else { return nil }
        return compactThresholdLabel(rung.label)
    }

    // MARK: - Body

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            // Chrome: category + resolves
            HStack {
                Text(categoryLabel)
                    .font(.system(size: 10, weight: .heavy))
                    .tracking(0.5)
                    .foregroundStyle(DS.textSecondaryReadable)
                Spacer()
                if let resolvesText {
                    Text(resolvesText)
                        .font(.system(size: 11))
                        .foregroundStyle(DS.textSecondaryReadable)
                }
            }
            .padding(.bottom, 3)

            // Market name
            let useStackedRungs = heatMapShouldStackRungs(
                labels: cells.map(\.label),
                isAccessibilitySize: dynamicTypeSize.isAccessibilitySize,
                isNarrowTwoColumn: isNarrowTwoColumn
            )
            Text(data.name)
                .font(dynamicTypeSize.isAccessibilitySize ? .headline : .system(size: 15, weight: .semibold))
                .lineLimit(useStackedRungs ? nil : 3)
                .fixedSize(horizontal: false, vertical: true)
                .padding(.bottom, 16)

            if useStackedRungs {
                // At accessibility text sizes, narrow 2-column grids, or when labels are too
                // long/similar for 60pt tiles (#14561), stack each rung on its own full-width row.
                VStack(spacing: 6) {
                    ForEach(Array(cells.enumerated()), id: \.offset) { _, cell in
                        accessibilityCellRow(cell)
                    }
                }
            } else {
                // Cell grid
                HStack(spacing: 3) {
                    ForEach(Array(cells.enumerated()), id: \.offset) { _, cell in
                        cellView(cell)
                    }
                }

                // Threshold labels — readable size, wrap cleanly without clipping (#902/#14561).
                HStack(alignment: .top, spacing: 3) {
                    ForEach(Array(cells.enumerated()), id: \.offset) { _, cell in
                        Text(cell.label)
                            .font(.system(size: labelFontSize, weight: .medium, design: .monospaced))
                            .foregroundStyle(DS.textSecondaryReadable)
                            .multilineTextAlignment(.center)
                            .frame(maxWidth: .infinity)
                            .fixedSize(horizontal: false, vertical: true)
                            .minimumScaleFactor(0.85)
                    }
                }
                .padding(.top, 7)
            }

            // Summary footer
            Divider()
                .padding(.top, 14)

            if useStackedRungs {
                VStack(alignment: .leading, spacing: 6) {
                    if let threshold = lastAbove50Label {
                        VStack(alignment: .leading, spacing: 2) {
                            Text("More likely than not:")
                                .font(.system(size: 12))
                                .foregroundStyle(DS.textSecondaryReadable)
                                .fixedSize(horizontal: false, vertical: true)
                            Text(threshold)
                                .font(.system(size: 13, weight: .bold, design: .monospaced))
                                .foregroundStyle(DS.emerald)
                                .fixedSize(horizontal: false, vertical: true)
                        }
                    } else {
                        Text("All below 50%")
                            .font(.system(size: 12))
                            .foregroundStyle(DS.textSecondaryReadable)
                            .fixedSize(horizontal: false, vertical: true)
                    }
                    HStack(spacing: 6) {
                        if overflowCount > 0 {
                            Text("+\(overflowCount) more")
                                .font(.system(size: 11, weight: .medium))
                                .foregroundStyle(DS.textSecondaryReadable)
                        }
                        SignalBarsView(tier: data.confidenceTier)
                        if let mark = data.discoverPriceAgeMark(
                            onReveal: { revealedPriceAge = revealedPriceAge == $0 ? nil : $0 }
                        ) {
                            mark
                        }
                        if let src = SourceLabels.cardFaceLabel(
                            for: data.source,
                            sources: data.sources,
                            sourceCount: data.sourceCount
                        ) {
                            Text(src)
                                .font(.system(size: 9, weight: .heavy))
                                .foregroundStyle(.blue)
                                .padding(.horizontal, 7)
                                .padding(.vertical, 3)
                                .background(Color.blue.opacity(0.10), in: Capsule())
                        }
                    }
                }
                .frame(maxWidth: .infinity, alignment: .leading)
                .padding(.top, 12)
            } else {
                HStack(spacing: 6) {
                    if let threshold = lastAbove50Label {
                        // #4645 — the caption composes with the rung's own words
                        // instead of prefixing them. "Above 50% through" was written
                        // for the DATE ladder it shipped with, where the rung label
                        // is a date and the sentence closes ("Above 50% through
                        // Before 2027"). Every other ladder's label carries its own
                        // comparator, so the line stacked two of them on two
                        // unrelated quantities and stopped mid-sentence: the phone
                        // printed "Above 50% through ≥$6.40"
                        // (artifacts-native-091/before-ladder-s9000.png), the web
                        // twin "Above 50% through Above 67" (#4645). The thing worth
                        // saying is the same for both ladders — this is the furthest
                        // rung the market still calls better than even — and saying
                        // it this way needs no branch. Web says the same words
                        // (FuturesCard.tsx, PR #4656): one card family, notice 35.
                        // #8647 — which end of the ladder is "furthest" depends on
                        // the axis; `heatMapBetterThanEvenRung` says which.
                        Text("More likely than not:")
                            .font(.system(size: 12))
                            .foregroundStyle(DS.textSecondaryReadable)
                        Text(threshold)
                            .font(.system(size: 13, weight: .bold, design: .monospaced))
                            .foregroundStyle(DS.emerald)
                    } else {
                        Text("All below 50%")
                            .font(.system(size: 12))
                            .foregroundStyle(DS.textSecondaryReadable)
                    }
                    if overflowCount > 0 {
                        Text("+\(overflowCount) more")
                            .font(.system(size: 11, weight: .medium))
                            .foregroundStyle(DS.textSecondaryReadable)
                    }
                    Spacer()
                    // #490: confidence signal (1-3 bars) — renders nothing when absent.
                    SignalBarsView(tier: data.confidenceTier)
                    // #6343 — the same mark the hero futures card draws, on the same
                    // rule (`discoverPriceAgeMark`). Four card views render a futures
                    // card and wiring only one would leave the mark on the MINORITY of
                    // the feed: in the read this shipped against, 11 of 16 datable
                    // cards were `outcome_distribution` and the 60.2h PGA ladder — one
                    // of the two genuinely stale specimens — was one of them.
                    if let mark = data.discoverPriceAgeMark(
                        onReveal: { revealedPriceAge = revealedPriceAge == $0 ? nil : $0 }
                    ) {
                        mark
                    }
                    // #4351: named, or not drawn. Card faces omit Kalshi/Polymarket.
                    if let src = SourceLabels.cardFaceLabel(
                        for: data.source,
                        sources: data.sources,
                        sourceCount: data.sourceCount
                    ) {
                        Text(src)
                            .font(.system(size: 9, weight: .heavy))
                            .foregroundStyle(.blue)
                            .padding(.horizontal, 7)
                            .padding(.vertical, 3)
                            .background(Color.blue.opacity(0.10), in: Capsule())
                    }
                }
                .padding(.top, 12)
            }

            // #6343 — the tap reveal, inline under the footer for the reason
            // `LiquidityMarkView` gives: a popover on a phone covers the number
            // the reader just asked about. Present on all four futures cards so
            // the affordance does not differ by card shape.
            if let revealedPriceAge {
                LiquidityRevealCaption(sentence: revealedPriceAge)
                    .padding(.top, 8)
            }

            if let likeAction {
                DiscoverCardActionBar420D(actions: likeAction, topDivider: true, horizontalPadding: 0, verticalPadding: 4)
                    .padding(.top, 8)
            }
        }
        .padding(16)
        .background(Color.cardBackground)
        .clipShape(RoundedRectangle(cornerRadius: 10))
        .overlay(
            RoundedRectangle(cornerRadius: 10)
                .stroke(Color.barTrack.opacity(0.55), lineWidth: 0.5)
        )
        .shadow(color: .black.opacity(0.07), radius: 8, x: 0, y: 3)
        .contentShape(Rectangle())
        .onTapGesture {
            navigationPath.append(Route.futuresDetail(id: data.id))
            onOpen?()
        }
    }

    // MARK: - Cell view

    @ViewBuilder
    private func cellView(_ cell: HeatMapCell) -> some View {
        let color = cellTextColor(cell.probability)
        (
            Text(cell.number)
                .font(.system(size: 14, weight: .bold, design: .monospaced))
                .foregroundColor(color)
            +
            Text("%")
                .font(.system(size: 8, weight: .bold, design: .monospaced))
                .foregroundColor(color)
        )
        .frame(maxWidth: .infinity)
        .frame(height: 56)
        .background(cellBackground(cell.probability), in: RoundedRectangle(cornerRadius: 6))
    }

    @ViewBuilder
    private func accessibilityCellRow(_ cell: HeatMapCell) -> some View {
        let color: Color = cell.probability >= 0.50 ? .white : DS.textPrimary
        HStack(spacing: 8) {
            Text(cell.label)
                .font(.caption.monospaced())
                .foregroundStyle(DS.textSecondaryReadable)
                .lineLimit(nil)
                .fixedSize(horizontal: false, vertical: true)
            Spacer(minLength: 8)
            Text("\(cell.number)%")
                .font(.caption.weight(.bold).monospacedDigit())
                .foregroundColor(color)
                .lineLimit(1)
                .fixedSize(horizontal: true, vertical: false)
                .padding(.horizontal, 10)
                .padding(.vertical, 6)
                .background(cellBackground(cell.probability), in: RoundedRectangle(cornerRadius: 6))
        }
    }

    // MARK: - Color ramp

    /// Emerald intensity ramp matching the web implementation.
    /// Full green (#10B981) at >=85%, stepping down with opacity for lower probabilities.
    private func cellBackground(_ probability: Double) -> Color {
        let emerald = Color(red: 16.0/255, green: 185.0/255, blue: 129.0/255) // #10B981
        if probability >= 0.85 { return emerald }
        if probability >= 0.65 { return emerald.opacity(0.76) }
        if probability >= 0.50 { return emerald.opacity(0.52) }
        if probability >= 0.30 { return emerald.opacity(0.26) }
        return emerald.opacity(0.11)
    }

    /// White text for high probabilities (>=50%), primary ink below so low-chance cells stay legible (#14561).
    private func cellTextColor(_ probability: Double) -> Color {
        if probability >= 0.50 { return .white }
        return DS.textPrimary
    }

    // MARK: - Label formatting

    private func compactThresholdLabel(_ label: String) -> String {
        label
            .replacingOccurrences(of: "Above ", with: "\u{2265}")
            .replacingOccurrences(of: "Below ", with: "<")
            .replacingOccurrences(of: " or more", with: "+")
            .trimmingCharacters(in: .whitespacesAndNewlines)
    }
}

/// #14561 — switch from 5 narrow (~60pt) horizontal tiles to full-width rows whenever
/// tile labels are too long to fit without wrapping/clipping or share a leading prefix
/// that would truncate identically (e.g. "Half-point or larger cut" vs "Half-point or larger increase").
nonisolated func heatMapShouldStackRungs(
    labels: [String],
    isAccessibilitySize: Bool,
    isNarrowTwoColumn: Bool
) -> Bool {
    if isAccessibilitySize || isNarrowTwoColumn { return true }
    if labels.contains(where: { $0.count > 12 }) { return true }
    let normalized = labels.map { $0.trimmingCharacters(in: .whitespacesAndNewlines) }
    let prefixes = normalized.map { String($0.prefix(8)).lowercased() }
    return Set(prefixes).count < normalized.count
}

// MARK: - Date-ladder rung resolution & sorting

func heatMapSortedPoints(
    _ points: [FeedDiscoverThresholdPoint],
    distributionOutcomes: [FeedDiscoverDistributionOutcome]? = nil,
    now: Date = Date()
) -> [FeedDiscoverThresholdPoint] {
    let distDates = DiscoverGroupRows.distributionDatesByLabel(distributionOutcomes)
    return points.sorted { lhs, rhs in
        if let lDate = DiscoverGroupRows.resolveRungDateIso(point: lhs, distDatesByLabel: distDates, now: now),
           let rDate = DiscoverGroupRows.resolveRungDateIso(point: rhs, distDatesByLabel: distDates, now: now),
           lDate != rDate {
            return lDate < rDate
        }
        return (lhs.value ?? 0) < (rhs.value ?? 0)
    }
}

// MARK: - The rung the caption names

/// #8647 — the rung "More likely than not:" names: the MOST SPECIFIC rung the
/// market still calls better than even. `points` is in ladder order (ascending
/// `value`), and which end of the over-even rungs that is depends on the axis.
/// On a comparator ladder ("Above 52 / Above 58 / Above 64") chances fall as the
/// rungs climb, so it is the last one. On a date ladder every rung is a
/// cumulative "before this date" question and chances RISE, so the last one is
/// the loosest: the phone captioned the Anthropic-IPO ladder (futures 8430022,
/// 6% by Nov 1, 56% by Dec 1 … 90% by Apr 1) "Before Apr 1, 2027". The earliest
/// not-yet-passed rung over even is the answer.
func heatMapBetterThanEvenRung(
    _ points: [FeedDiscoverThresholdPoint],
    distributionOutcomes: [FeedDiscoverDistributionOutcome]? = nil,
    now: Date = Date()
) -> FeedDiscoverThresholdPoint? {
    heatMapBetterThanEvenIndex(points, distributionOutcomes: distributionOutcomes, now: now).map { points[$0] }
}

func heatMapBetterThanEvenRung(_ points: [FeedDiscoverThresholdPoint]) -> FeedDiscoverThresholdPoint? {
    heatMapBetterThanEvenRung(points, distributionOutcomes: nil, now: Date())
}

/// The position of `heatMapBetterThanEvenRung` in `points`.
func heatMapBetterThanEvenIndex(
    _ points: [FeedDiscoverThresholdPoint],
    distributionOutcomes: [FeedDiscoverDistributionOutcome]? = nil,
    now: Date = Date()
) -> Int? {
    let isOverEven: (FeedDiscoverThresholdPoint) -> Bool = { ($0.probability ?? 0) >= 0.50 }
    let isDateLadder = !points.isEmpty && points.allSatisfy { $0.source == "date_bucket" }
    guard isDateLadder else {
        return points.lastIndex(where: isOverEven)
    }
    let todayIso = DiscoverGroupRows.utcDayString(now)
    let distDates = DiscoverGroupRows.distributionDatesByLabel(distributionOutcomes)
    let upcomingIndices = points.indices.filter { idx in
        guard let dateIso = DiscoverGroupRows.resolveRungDateIso(point: points[idx], distDatesByLabel: distDates, now: now) else {
            return true
        }
        return dateIso >= todayIso
    }
    if upcomingIndices.isEmpty {
        return points.firstIndex(where: isOverEven)
    }
    return upcomingIndices.first(where: { isOverEven(points[$0]) })
}

func heatMapBetterThanEvenIndex(_ points: [FeedDiscoverThresholdPoint]) -> Int? {
    heatMapBetterThanEvenIndex(points, distributionOutcomes: nil, now: Date())
}

// MARK: - The rungs the cells draw

/// #8713 — which `maxCells` rungs the card draws when the ladder has more.
func heatMapDrawnRungs(
    _ points: [FeedDiscoverThresholdPoint],
    maxCells: Int,
    distributionOutcomes: [FeedDiscoverDistributionOutcome]? = nil,
    now: Date = Date()
) -> [FeedDiscoverThresholdPoint] {
    guard maxCells > 0, points.count > maxCells,
          let anchor = heatMapBetterThanEvenIndex(points, distributionOutcomes: distributionOutcomes, now: now) else {
        return Array(points.prefix(max(0, maxCells)))
    }
    let start = min(max(0, anchor - maxCells / 2), points.count - maxCells)
    return Array(points[start..<(start + maxCells)])
}

func heatMapDrawnRungs(
    _ points: [FeedDiscoverThresholdPoint],
    maxCells: Int
) -> [FeedDiscoverThresholdPoint] {
    heatMapDrawnRungs(points, maxCells: maxCells, distributionOutcomes: nil, now: Date())
}

// MARK: - The date the header may print

/// #8836 — does a date ladder carry a rung that runs past the date the card would
/// print as "Resolves <date>"?
///
/// Production, 2026-09-26 14:57Z: "Will the U.S. confirm that aliens exist?"
/// (futures 109435, Kalshi KXALIENS) headed its ladder "Resolves Jan 1, 2027" over
/// rungs running to "Before Jan 20, 2029". Kalshi closes each rung on its own date;
/// the served `resolution_date` is the "Before 2027" rung's close. The payload
/// carries no per-rung close, so the card cannot print the right date — it can only
/// stop printing the wrong one.
///
/// A date-bucket rung's `value` is YYYYMMDD (`_date_bucket_points`; month-only and
/// year-only rungs carry day 00, "Before 2028" is 20280100). A value outside that
/// shape is not read as a date and the card keeps its line. The two-day slack keeps
/// a rung the venue closes the evening before its label's date from counting as
/// later than itself. Reads EVERY rung, not only the five drawn cells: the "+N more"
/// footer names the rest, and a hidden 2029 rung makes a 2027 header just as wrong.
/// Web applies the same rule (FuturesCard.tsx `dateRungRunsPastResolution`,
/// PR #8844): one card family, notice 35.
func heatMapDateLadderRunsPastResolution(
    _ points: [FeedDiscoverThresholdPoint],
    resolutionDate: String?
) -> Bool {
    guard !points.isEmpty, points.allSatisfy({ $0.source == "date_bucket" }),
          let resolves = heatMapResolutionInstant(resolutionDate) else { return false }
    let values = points.compactMap(\.value)
    guard values.count == points.count, let latestValue = values.max(),
          latestValue.rounded() == latestValue, latestValue >= 19_000_000, latestValue <= 29_991_231
    else { return false }
    let latest = Int(latestValue)
    let month = (latest / 100) % 100
    guard month <= 12 else { return false }
    var cal = Calendar(identifier: .gregorian)
    cal.timeZone = TimeZone(identifier: "UTC")!
    guard let rungDate = cal.date(from: DateComponents(
        year: latest / 10_000, month: max(month, 1), day: max(latest % 100, 1)
    )) else { return false }
    return rungDate.timeIntervalSince(resolves) > 2 * 24 * 3600
}

/// The served `resolution_date` as an instant: a full timestamp as written, a bare
/// calendar date (`CalendarDeadline.declaredDay`) as its UTC midnight.
private func heatMapResolutionInstant(_ raw: String?) -> Date? {
    guard let raw else { return nil }
    if let date = raw.asDate { return date }
    guard let day = CalendarDeadline.declaredDay(raw) else { return nil }
    var cal = Calendar(identifier: .gregorian)
    cal.timeZone = TimeZone(identifier: "UTC")!
    return cal.date(from: DateComponents(year: day.year, month: day.month, day: day.day))
}

// MARK: - Cell model

private struct HeatMapCell {
    let label: String
    let probability: Double
    let percent: Int?

    /// The number the cell prints. Its "%" is drawn beside it.
    var number: String {
        let parts = DiscoverRoundupCardModel.probabilityParts(
            probability: probability,
            renderedPercent: percent
        )
        return (parts.marker ?? "") + parts.digits
    }
}

// MARK: - Previews

#if DEBUG
#Preview("Heatmap - 5 cells") {
    ScrollView {
        HeatMapCardView(
            data: heatmapPreviewData(
                name: "Dune: Part Three \u{2014} Rotten Tomatoes score",
                category: "entertainment",
                cells: [
                    (label: "\u{2265}70", prob: 0.92),
                    (label: "\u{2265}75", prob: 0.81),
                    (label: "\u{2265}80", prob: 0.64),
                    (label: "\u{2265}85", prob: 0.38),
                    (label: "\u{2265}90", prob: 0.15),
                ]
            ),
            navigationPath: .constant(NavigationPath())
        )
        .padding()
    }
    .background(Color.groupedBackground)
}

#Preview("Heatmap - 4 cells") {
    ScrollView {
        HeatMapCardView(
            data: heatmapPreviewData(
                name: "Phoenix July average high temperature",
                category: "weather",
                cells: [
                    (label: "\u{2265}105\u{00B0}", prob: 0.88),
                    (label: "\u{2265}108\u{00B0}", prob: 0.67),
                    (label: "\u{2265}110\u{00B0}", prob: 0.41),
                    (label: "\u{2265}112\u{00B0}", prob: 0.19),
                ]
            ),
            navigationPath: .constant(NavigationPath())
        )
        .padding()
    }
    .background(Color.groupedBackground)
}

private func heatmapPreviewData(
    name: String,
    category: String,
    cells: [(label: String, prob: Double)]
) -> FeedFuturesData {
    let points = cells.enumerated().map { idx, cell in
        FeedDiscoverThresholdPoint(
            source: "outcome",
            label: cell.label,
            value: Double(idx),
            unit: nil,
            direction: "above",
            probability: cell.prob,
            needsSiblingMarkets: nil
        )
    }
    return FeedFuturesData(
        id: 999,
        name: name,
        sport: nil,
        sportName: nil,
        llmSportCategory: category,
        source: "kalshi",
        sourceCount: 1,
        sources: ["kalshi"],
        marketTier: 2,
        status: "open",
        resolutionDate: "2026-12-31T00:00:00Z",
        topOutcomes: [],
        outcomeCount: cells.count,
        canonicalMarketKey: nil,
        groupId: nil,
        groupType: nil,
        imageUrl: nil,
        hookDescription: nil,
        matchedOutcomes: nil,
        discoverCard: FeedDiscoverCard(
            suggestedFormat: "threshold_heatmap",
            bundleCandidate: false,
            comparisonTheme: nil,
            thresholdPoints: points,
            distributionOutcomes: nil,
            remainingOutcomeCount: nil,
            qaSignals: nil,
            publicSourceDisagreement: nil,
            reasons: nil
        ),
        confidenceTier: nil,
        confidenceScore: nil,
        // L2-225: preview fixture — an OPEN market, so it never trips the shared
        // terminal-lifecycle gate (`FeedLifecycle.futuresIsSettled`).
        resolved: nil,
        winner: nil,
        winnerOpeningProbability: nil,
        // #1885: a preview fixture belongs to no story family.
        storyKey: nil,
        priceObservedAt: nil,
        // #2088: a preview fixture makes no claim about a card total.
        cardSumReason: nil
    )
}
#endif
