import SwiftUI

/// `#14561` (`Call 129`): layout & copy policy when `mutually_exclusive == false`
/// (more than one outcome can settle Yes).
///
/// `calloutCopy` sits in one constant while waiting for the owner's word pick;
/// no build is cut before he chooses.
nonisolated enum SeveralCanHappenCard14561 {
    static let calloutCopy = "More than one can happen"
    static let footerTagCopy = "Several can happen"

    static func isSeveralCanHappen(_ data: FeedFuturesData) -> Bool {
        data.mutuallyExclusive == false
    }

    static func barFillFraction(
        probability: Double,
        maxProbability: Double,
        isSeveralCanHappen: Bool
    ) -> Double {
        let clamped = min(max(probability, 0), 1)
        if isSeveralCanHappen {
            return max(0.05, clamped)
        }
        return max(0.05, clamped / max(maxProbability, 0.01))
    }

    static func remainingRowText(count: Int) -> String {
        count == 1 ? "1 more outcome" : "\(count) more outcomes"
    }
}

/// `#14888`: a ranked row that draws its team's logo fills its bar in that team's
/// colour, through the floor every team colour in the app takes (`TeamTextContrast`).
/// `nil` keeps the card's own bar: no team logo, no colour served, or a colour that
/// cannot be seen on the card.
enum DistributionTeamBar14888 {
    static func hex(for art: MachinerySubjectArt?, scheme: ColorScheme) -> String? {
        guard let art, art.isTeamLogo, art.verifiedURL != nil, !art.accentColor.isEmpty else {
            return nil
        }
        return scheme == .dark
            ? TeamTextContrast.usableOnDarkSurface(primaryHex: art.accentColor)
            : TeamTextContrast.usableForText(art.accentColor)
    }
}

// MARK: - Distribution Card (outcome_distribution)

/// Ranked leaderboard card for multi-outcome distribution markets.
/// Shows top 4 outcomes with probability bars, rank numbers, and percentages.
/// Leader row is bold; remaining outcomes collapsed behind "Show more".
/// #10374 — a date board lists those same four by date, without rank numbers.
struct DistributionCardView: View {
    let data: FeedFuturesData
    @Binding var navigationPath: NavigationPath
    var onOpen: (() -> Void)? = nil

    /// #6343 — the price-age reveal, open or closed. See `PriceAgeMarkView`.
    @State private var revealedPriceAge: String?
    @Environment(\.colorScheme) private var colorScheme
    @Environment(\.dynamicTypeSize) private var dynamicTypeSize
    @Environment(\.discoverCardLikeAction420D) private var likeAction

    @ScaledMetric(relativeTo: .caption2) private var categorySize12312: CGFloat = 10
    @ScaledMetric(relativeTo: .caption2) private var badgeSize12312: CGFloat = 9
    @ScaledMetric(relativeTo: .caption2) private var arrowSize12312: CGFloat = 7
    @ScaledMetric(relativeTo: .caption) private var metaSize12312: CGFloat = 11
    @ScaledMetric(relativeTo: .caption) private var rowMetaSize12312: CGFloat = 12
    @ScaledMetric(relativeTo: .caption) private var rankWidth12312: CGFloat = 20
    @ScaledMetric(relativeTo: .subheadline) private var titleSize12312: CGFloat = 15
    @ScaledMetric(relativeTo: .subheadline) private var rowLabelSize12312: CGFloat = 13
    @ScaledMetric(relativeTo: .subheadline) private var pctWidth12312: CGFloat = 40

    init(data: FeedFuturesData, navigationPath: Binding<NavigationPath>, onOpen: (() -> Void)? = nil) {
        self.data = data
        self._navigationPath = navigationPath
        self.onOpen = onOpen
    }

    private var isAX: Bool { dynamicTypeSize >= .xLarge }

    private var primaryInk: Color {
        colorScheme == .dark ? Color.primary : DS.textPrimary
    }

    private var mutedInk: Color {
        colorScheme == .dark ? Color(hex: "#94A3B8") : DS.textMuted
    }

    private var trackInk: Color {
        colorScheme == .dark ? Color.white.opacity(0.10) : DS.trackBg
    }

    // MARK: - Derived data

    private var outcomes: [FeedDiscoverDistributionOutcome] {
        (data.discoverCard?.distributionOutcomes ?? [])
            .filter { $0.probability != nil }
    }

    private var shownOutcomes: [FeedDiscoverDistributionOutcome] {
        Array(outcomes.prefix(DistributionBoardOrder.drawnRowLimit))
    }

    /// #10374 — the same rows, listed by date on a date board, with the leader
    /// named by probability. See `DistributionBoardOrder`.
    private var listedRows: [DistributionBoardOrder.ListedRow] {
        DistributionBoardOrder.listedRows(outcomes, order: data.discoverCard?.distributionOrder)
    }

    /// The chance each listed row prints, in drawing order. Internal so a test reads what
    /// the card draws.
    var drawnPercents: [String] { listedRows.map { percentLabel($0.outcome) } }

    private func percentLabel(_ outcome: FeedDiscoverDistributionOutcome) -> String {
        guard let probability = outcome.probability, probability > 0 else { return absentProbabilityMarker }
        return formatProbability(probability, renderedPercent: percent(outcome))
    }

    /// The server sends a one-winner board's percents with its rows. A board of dates has them
    /// elsewhere in the same answer.
    private func percent(_ outcome: FeedDiscoverDistributionOutcome) -> Int? {
        outcome.renderedPercent
            ?? DiscoverOptionPercent14071.of(outcome.label, at: outcome.probability, in: data)
    }

    private var isSeveralCanHappen: Bool {
        SeveralCanHappenCard14561.isSeveralCanHappen(data)
    }

    /// #10374 & #12885 — rank digits beside dates or numerical scales read as
    /// ranks ("1 October 12", "1 3.75%"), so chronological and numerical boards
    /// draw none. #14561: several-can-happen boards (`mutually_exclusive == false`)
    /// also draw no rank numbers.
    private var showsRanks: Bool {
        !isSeveralCanHappen
            && !DistributionBoardOrder.isChronological(data.discoverCard?.distributionOrder)
            && !DistributionBoardOrder.isNumerical(outcomes, order: data.discoverCard?.distributionOrder)
    }

    private var showsOutcomeArt: Bool {
        listedRows.contains(where: { $0.outcome.art?.verifiedURL != nil })
    }

    private var outcomeArtIsPoster: Bool {
        listedRows.contains(where: { $0.outcome.art?.isPoster == true })
    }

    private var remainingCount: Int {
        let explicit = data.discoverCard?.remainingOutcomeCount ?? 0
        let overflow = max(0, outcomes.count - 4)
        return explicit + overflow
    }

    private var maxProbability: Double {
        max(outcomes.compactMap(\.probability).max() ?? 0, 0.01)
    }

    private var categoryLabel: String {
        sportCategoryDisplayName(data.sportName ?? data.llmSportCategory).uppercased()
    }

    /// #4081 — a UTC-midnight `resolution_date` is a declared calendar date, not
    /// an instant; localising it drew the day before west of UTC.
    private var resolvesText: String? {
        guard let text = CalendarDeadline.format(data.resolutionDate, style: .monthDay) else { return nil }
        return "Resolves \(text)"
    }

    // MARK: - Body

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            // Chrome: category + resolves
            Group {
                if isAX {
                    VStack(alignment: .leading, spacing: 2) {
                        Text(categoryLabel)
                            .font(.system(size: categorySize12312, weight: .heavy))
                            .tracking(0.5)
                            .foregroundStyle(DS.textSecondaryReadable)
                            .fixedSize(horizontal: false, vertical: true)
                        if let resolvesText {
                            Text(resolvesText)
                                .font(.system(size: metaSize12312))
                                .foregroundStyle(DS.textSecondaryReadable)
                                .fixedSize(horizontal: false, vertical: true)
                        }
                    }
                } else {
                    HStack {
                        Text(categoryLabel)
                            .font(.system(size: categorySize12312, weight: .heavy))
                            .tracking(0.5)
                            .foregroundStyle(DS.textSecondaryReadable)
                        Spacer()
                        if let resolvesText {
                            Text(resolvesText)
                                .font(.system(size: metaSize12312))
                                .foregroundStyle(DS.textSecondaryReadable)
                        }
                    }
                }
            }
            .padding(.bottom, 3)

            // Market name
            Text(data.name)
                .font(.system(size: titleSize12312, weight: .semibold))
                .lineLimit(isAX ? nil : 3)
                .fixedSize(horizontal: false, vertical: true)
                .padding(.bottom, isSeveralCanHappen ? 10 : 14)

            if isSeveralCanHappen {
                Text(SeveralCanHappenCard14561.calloutCopy)
                    .font(.system(size: min(rowMetaSize12312, 22), weight: .semibold))
                    .foregroundStyle(DS.blueReadable)
                    .fixedSize(horizontal: false, vertical: true)
                    .padding(.horizontal, 10)
                    .padding(.vertical, 5)
                    .background(
                        DS.blue.opacity(0.08),
                        in: RoundedRectangle(cornerRadius: isAX ? 10 : 999)
                    )
                    .overlay(
                        RoundedRectangle(cornerRadius: isAX ? 10 : 999)
                            .stroke(DS.blue.opacity(0.28), lineWidth: 1)
                    )
                    .padding(.bottom, 10)
            }

            // Leaderboard rows
            VStack(spacing: 0) {
                if isSeveralCanHappen,
                   MarketChanceLabel14518.showsOutcomeColumnHeading(
                       pricedOutcomeCount: listedRows.count,
                       isResolved: data.status == "resolved"
                   ) {
                    HStack(spacing: 3) {
                        Spacer(minLength: 0)
                        Text(MarketChanceLabel14518.outcomeColumnHeading)
                            .font(.caption2.weight(.semibold))
                            .foregroundStyle(DS.textSecondaryReadable)
                            .lineLimit(1)
                            .accessibilityAddTraits(.isHeader)
                        if shownOutcomes.contains(where: { $0.sourceMark?.draws == true }), !isAX {
                            Color.clear.frame(width: 22, height: 1)
                        }
                    }
                    .padding(.bottom, 2)
                }

                ForEach(Array(listedRows.enumerated()), id: \.offset) { index, row in
                    outcomeRow(row.outcome, rank: index + 1, isLeader: row.isLeader)
                }

                // "Show more" row
                if remainingCount > 0 {
                    if isSeveralCanHappen {
                        HStack(alignment: .center, spacing: 8) {
                            Text(SeveralCanHappenCard14561.remainingRowText(count: remainingCount))
                                .font(.system(size: rowMetaSize12312, weight: .medium))
                                .foregroundStyle(DS.textSecondaryReadable)
                                .lineLimit(isAX ? nil : 1)
                                .fixedSize(horizontal: false, vertical: true)
                            Spacer(minLength: 0)
                            Image(systemName: "chevron.right")
                                .font(.system(size: min(rowMetaSize12312, 16), weight: .semibold))
                                .foregroundStyle(DS.textSecondaryReadable)
                                .accessibilityHidden(true)
                        }
                        .padding(.vertical, 8)
                    } else {
                        HStack(alignment: isAX ? .firstTextBaseline : .center, spacing: isAX ? 6 : 0) {
                            if showsRanks {
                                Text("\(shownOutcomes.count + 1)")
                                    .font(.system(size: rowMetaSize12312, weight: .semibold, design: .monospaced))
                                    .foregroundStyle(DS.textSecondaryReadable)
                                    .frame(minWidth: isAX ? rankWidth12312 : 20, maxWidth: isAX ? nil : 20, alignment: .leading)
                                    .fixedSize(horizontal: isAX, vertical: false)
                            }

                            if isAX {
                                VStack(alignment: .leading, spacing: 2) {
                                    Text("Field and remaining outcomes")
                                        .font(.system(size: rowMetaSize12312, weight: .medium))
                                        .foregroundStyle(DS.textSecondaryReadable)
                                        .fixedSize(horizontal: false, vertical: true)
                                    Text("+\(remainingCount)")
                                        .font(.system(size: rowMetaSize12312, weight: .semibold))
                                        .foregroundStyle(DS.textSecondaryReadable)
                                }
                                Spacer(minLength: 0)
                            } else {
                                Text("Field and remaining outcomes")
                                    .font(.system(size: rowMetaSize12312, weight: .medium))
                                    .foregroundStyle(DS.textSecondaryReadable)
                                    .lineLimit(1)

                                Spacer()

                                Text("+\(remainingCount)")
                                    .font(.system(size: rowMetaSize12312, weight: .semibold))
                                    .foregroundStyle(DS.textSecondaryReadable)
                            }
                        }
                        .padding(.vertical, 8)
                    }
                }
            }

            // Footer
            let footerTagText = isSeveralCanHappen ? SeveralCanHappenCard14561.footerTagCopy : "Distribution"
            let priceAgeMark = data.discoverPriceAgeMark(
                onReveal: { revealedPriceAge = revealedPriceAge == $0 ? nil : $0 }
            )
            let sourceLabel = data.hasDrawableSourceMark
                ? nil
                : SourceLabels.cardFaceLabel(
                    for: data.source,
                    sources: data.sources,
                    sourceCount: data.sourceCount
                )
            let hasTrailingFooter = Confidence.normalize(data.confidenceTier) != nil
                || priceAgeMark != nil
                || sourceLabel != nil

            Divider()
                .padding(.top, 10)

            if isAX {
                VStack(alignment: .leading, spacing: 6) {
                    Text(footerTagText)
                        .font(.system(size: min(metaSize12312, 24), weight: .semibold))
                        .foregroundStyle(DS.textSecondaryReadable)
                        .fixedSize(horizontal: false, vertical: true)
                        .padding(.horizontal, 7)
                        .padding(.vertical, 3)
                        .background(DS.trackBg, in: RoundedRectangle(cornerRadius: 8))
                    if hasTrailingFooter {
                        HStack(spacing: 6) {
                            SignalBarsView(tier: data.confidenceTier)
                            if let priceAgeMark {
                                priceAgeMark
                            }
                            if let sourceLabel {
                                Text(sourceLabel)
                                    .font(.system(size: min(badgeSize12312, 22), weight: .heavy))
                                    .foregroundStyle(.blue)
                                    .fixedSize(horizontal: false, vertical: true)
                                    .padding(.horizontal, 7)
                                    .padding(.vertical, 3)
                                    .background(Color.blue.opacity(0.10), in: RoundedRectangle(cornerRadius: 8))
                            }
                        }
                    }
                }
                .padding(.top, 12)
            } else {
                HStack(spacing: 6) {
                    Text(footerTagText)
                        .font(.system(size: metaSize12312, weight: .semibold))
                        .foregroundStyle(DS.textSecondaryReadable)
                        .padding(.horizontal, 7)
                        .padding(.vertical, 3)
                        .background(DS.trackBg, in: Capsule())
                    Spacer()
                        // #490: confidence signal (1-3 bars) — renders nothing when absent.
                        SignalBarsView(tier: data.confidenceTier)
                        // #6343 — the same mark the hero futures card draws, on the same
                        // rule (`discoverPriceAgeMark`). Four card views render a futures
                        // card and wiring only one would leave the mark on the MINORITY of
                        // the feed: in the read this shipped against, 11 of 16 datable
                        // cards were `outcome_distribution` and the 60.2h PGA ladder — one
                        // of the two genuinely stale specimens — was one of them.
                        if let priceAgeMark {
                            priceAgeMark
                        }
                        // #4351: named, or not drawn — was `src.uppercased()`, which is
                        // how this card printed `ODDS_API`. Card faces omit Kalshi/Polymarket,
                        // and omit `"2 sources"` once `ⓘ` source marks draw on the numbers (#11920).
                        if let sourceLabel {
                            Text(sourceLabel)
                                .font(.system(size: badgeSize12312, weight: .heavy))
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

    // MARK: - Outcome row

    @ViewBuilder
    private func outcomeRow(
        _ outcome: FeedDiscoverDistributionOutcome,
        rank: Int,
        isLeader: Bool
    ) -> some View {
        let probability = outcome.probability ?? 0
        let barFraction = SeveralCanHappenCard14561.barFillFraction(
            probability: probability,
            maxProbability: maxProbability,
            isSeveralCanHappen: isSeveralCanHappen
        )
        let cardBarColor: Color = isSeveralCanHappen
            ? DS.blue
            : (isLeader ? DS.emerald : mutedInk.opacity(0.45))
        let barColor: Color = DistributionTeamBar14888.hex(for: outcome.art, scheme: colorScheme)
            .map { Color(hex: $0) } ?? cardBarColor
        let rowWeight: Font.Weight = (isLeader && !isSeveralCanHappen) ? .bold : .semibold
        let pctLabel = percentLabel(outcome)

        HStack(alignment: isAX ? .firstTextBaseline : .center, spacing: 8) {
            // Rank number
            if showsRanks {
                Text("\(rank)")
                    .font(.system(size: rowMetaSize12312, weight: .semibold, design: .monospaced))
                    .foregroundStyle(DS.textSecondaryReadable)
                    .frame(minWidth: isAX ? rankWidth12312 : 20, maxWidth: isAX ? nil : 20, alignment: .leading)
                    .fixedSize(horizontal: isAX, vertical: false)
            }

            if showsOutcomeArt {
                MachinerySubjectArtView(
                    art: outcome.art,
                    width: outcomeArtIsPoster ? 28 : 30,
                    height: outcomeArtIsPoster ? 42 : 30,
                    reservesWidthWhenEmpty: true,
                    emptySlotIsPoster: outcomeArtIsPoster,
                    subjectName: outcome.label,
                    defaultSubjectKind: outcomeArtIsPoster ? "tmdb_poster" : nil
                )
            }

            if isAX {
                VStack(alignment: .leading, spacing: 4) {
                    Text(outcome.label)
                        .font(.system(size: rowLabelSize12312, weight: rowWeight))
                        .foregroundStyle(primaryInk)
                        .fixedSize(horizontal: false, vertical: true)

                    HStack(alignment: .firstTextBaseline, spacing: 6) {
                        Text(pctLabel)
                            .font(.system(size: rowLabelSize12312, weight: .bold, design: .monospaced))
                            .foregroundStyle(primaryInk)
                            .fixedSize(horizontal: true, vertical: false)
                            .accessibilityLabel(spokenProbabilityText(pctLabel))

                        if shownOutcomes.contains(where: { $0.sourceMark?.draws == true }),
                           let srcMark = SourceMarkButton(
                            outcome.sourceMark,
                            number: outcome.sourceMark?.state == .settled ? nil : outcome.probability,
                            renderedPercent: outcome.sourceMark?.state == .settled ? nil : percent(outcome),
                            subject: outcome.label,
                            numberSize: rowLabelSize12312,
                            compactRow: true
                           ) {
                            srcMark.buttonStyle(.borderless)
                        }

                        if let movement = outcome.movement, abs(movement) >= 0.01 {
                            movementBadge(movement)
                        }
                    }

                    // Probability bar
                    GeometryReader { geo in
                        ZStack(alignment: .leading) {
                            RoundedRectangle(cornerRadius: 999)
                                .fill(trackInk)
                            RoundedRectangle(cornerRadius: 999)
                                .fill(barColor)
                                .frame(width: max(2, geo.size.width * barFraction))
                        }
                    }
                    .frame(height: 6)
                    .accessibilityHidden(true)
                }
            } else {
                // Name + bar
                VStack(alignment: .leading, spacing: 4) {
                    HStack(spacing: 4) {
                        Text(outcome.label)
                            .font(.system(size: rowLabelSize12312, weight: rowWeight))
                            .foregroundStyle(primaryInk)
                            .lineLimit(1)

                        if let movement = outcome.movement, abs(movement) >= 0.01 {
                            movementBadge(movement)
                        }
                    }

                    // Probability bar
                    GeometryReader { geo in
                        ZStack(alignment: .leading) {
                            RoundedRectangle(cornerRadius: 999)
                                .fill(trackInk)
                            RoundedRectangle(cornerRadius: 999)
                                .fill(barColor)
                                .frame(width: max(2, geo.size.width * barFraction))
                        }
                    }
                    .frame(height: 6)
                    .accessibilityHidden(true)
                }

                // Percentage + optional served source mark (#12887)
                HStack(alignment: .firstTextBaseline, spacing: 3) {
                    Text(pctLabel)
                        .font(.system(size: rowLabelSize12312, weight: .bold, design: .monospaced))
                        .foregroundStyle(primaryInk)
                        .frame(width: isAX ? pctWidth12312 : 40, alignment: .trailing)
                        .accessibilityLabel(spokenProbabilityText(pctLabel))

                    if shownOutcomes.contains(where: { $0.sourceMark?.draws == true }) {
                        if let srcMark = SourceMarkButton(
                            outcome.sourceMark,
                            number: outcome.sourceMark?.state == .settled ? nil : outcome.probability,
                            renderedPercent: outcome.sourceMark?.state == .settled ? nil : percent(outcome),
                            subject: outcome.label,
                            numberSize: rowLabelSize12312,
                            compactRow: true
                        ) {
                            srcMark.buttonStyle(.borderless)
                        } else {
                            Color.clear.frame(width: 22, height: 1)
                        }
                    }
                }
            }
        }
        .padding(.vertical, 6)
    }

    // MARK: - Movement badge

    @ViewBuilder
    private func movementBadge(_ movement: Double) -> some View {
        let points = abs(movement * 100)
        let color = movement > 0 ? DS.kalshiGreen : DS.danger
        HStack(spacing: 2) {
            Image(systemName: movement > 0 ? "arrow.up.right" : "arrow.down.right")
                .font(.system(size: arrowSize12312, weight: .bold))
            Text(String(format: "%.1f", points))
                .font(.system(size: badgeSize12312, weight: .semibold, design: .monospaced))
        }
        .foregroundStyle(color)
        .padding(.horizontal, 4)
        .padding(.vertical, 2)
        .background(color.opacity(0.08), in: RoundedRectangle(cornerRadius: isAX ? 6 : 999))
    }
}

// MARK: - Previews

#if DEBUG
#Preview("Distribution - 6 outcomes") {
    ScrollView {
        DistributionCardView(
            data: distributionPreviewData(
                name: "Who will win Best Picture at the 2027 Oscars?",
                category: "entertainment",
                outcomes: [
                    (label: "The Brutalist Part II", prob: 0.32, movement: 0.05),
                    (label: "Sinners", prob: 0.21, movement: -0.03),
                    (label: "Mickey 17", prob: 0.15, movement: nil),
                    (label: "A Complete Unknown", prob: 0.11, movement: 0.02),
                    (label: "Wicked: For Good", prob: 0.08, movement: nil),
                    (label: "The Amateur", prob: 0.05, movement: nil),
                ],
                remaining: 4
            ),
            navigationPath: .constant(NavigationPath())
        )
        .padding()
    }
    .background(Color.groupedBackground)
}

#Preview("Distribution - 4 outcomes") {
    ScrollView {
        DistributionCardView(
            data: distributionPreviewData(
                name: "Who will be the next Supreme Court Justice?",
                category: "politics",
                outcomes: [
                    (label: "J.D. Vance", prob: 0.40, movement: 0.12),
                    (label: "Ron DeSantis", prob: 0.25, movement: -0.05),
                    (label: "Ted Cruz", prob: 0.18, movement: nil),
                    (label: "Amy Coney Barrett", prob: 0.09, movement: nil),
                ],
                remaining: 0
            ),
            navigationPath: .constant(NavigationPath())
        )
        .padding()
    }
    .background(Color.groupedBackground)
}

private func distributionPreviewData(
    name: String,
    category: String,
    outcomes: [(label: String, prob: Double, movement: Double?)],
    remaining: Int
) -> FeedFuturesData {
    let distOutcomes = outcomes.map { o in
        FeedDiscoverDistributionOutcome(
            label: o.label,
            probability: o.prob,
            movement: o.movement
        )
    }
    return FeedFuturesData(
        id: 998,
        name: name,
        sport: nil,
        sportName: nil,
        llmSportCategory: category,
        source: "polymarket",
        sourceCount: 1,
        sources: ["polymarket"],
        marketTier: 2,
        status: "open",
        resolutionDate: "2027-03-15T00:00:00Z",
        topOutcomes: [],
        outcomeCount: outcomes.count + remaining,
        canonicalMarketKey: nil,
        groupId: nil,
        groupType: nil,
        imageUrl: nil,
        hookDescription: nil,
        matchedOutcomes: nil,
        discoverCard: FeedDiscoverCard(
            suggestedFormat: "outcome_distribution",
            bundleCandidate: false,
            comparisonTheme: nil,
            thresholdPoints: nil,
            distributionOutcomes: distOutcomes,
            remainingOutcomeCount: remaining,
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
