import SwiftUI

// The category palette and the hero backdrop both live in
// `Utilities/DiscoverCardVisuals.swift` now — this file used to declare the
// palette for the whole app and its own private copy of the hero, which is how
// the Discover card came to be the one futures hero that never drew its photo
// (#4111). See `FuturesHero`.

// MARK: - The card's percents

/// The whole percents a Discover futures card prints for its outcomes, decided
/// ONCE for the card — `renderedCardPercents`, native's arm of
/// `contracts/rendered_percent.json`.
///
/// ## Why the card had to stop rounding each row on its own
///
/// This card formatted every row with its own bare `Int((p * 100).rounded())`,
/// so a two-outcome market whose sides are an exact complement printed a sum of
/// 101 whenever both landed on the `.5` grid the venues quote on — the defect
/// #2060 clause (1) names ("must render p and 100−p"). `renderedCardPercents`
/// was written for exactly that and had **no call sites anywhere in the app
/// target**: the rule existed, contract-tested, and nothing called it. This is
/// the wiring, not a second copy of the rule.
///
/// (Deliberately not spelling that scope as a directory glob. `PriceAgeMarkTests`
/// source-scans this file, and its comment stripper treats a slash-star pair as
/// the start of a block comment wherever it appears — including inside a glob, or
/// inside prose describing one — then discards everything after it when no
/// closing pair follows. It fails closed, so the cost is a puzzling red rather
/// than a blind guard, but do not reintroduce that glyph in this file.)
///
/// Measured on production 2026-09-22, `GET /api/feed?limit=50&offset=0&event_pct=0.15`
/// (the phone's own query): **3 of the 39 futures cards on page one** printed 101
/// — "Will Dallas Stars advance…?" at 60/41, "Will Florida Panthers advance…?"
/// at 54/47, "Will Anthropic's valuation hit (HIGH) $3.0T…?" at 76/25. Across the
/// database, 6,609 of 17,583 open two-outcome mutually-exclusive markets sit on
/// that boundary today.
///
/// Passing the WHOLE outcome list (not the three rows the card draws) is
/// deliberate: a card's sum is a property of its market, and the pair rule is
/// gated on the two values summing into the complement band, so a market whose
/// top two rows merely look like a pair is left alone. A field of three or more
/// renders exactly as before — #2088's `card_sum_reason` sentence, not this
/// function, is what explains those.
nonisolated func discoverFuturesCardPercents(_ outcomes: [FeedFuturesOutcome]) -> [Int?] {
    let fallback = renderedCardPercents(outcomes.map(\.probability))
    return outcomes.enumerated().map { index, outcome in
        outcome.renderedPercent ?? fallback[index]
    }
}

/// The exact string one outcome row prints. `?? 0` preserves what the row
/// printed before for an unpriced outcome, which was `"0%"`.
nonisolated func discoverFuturesCardPercentLabel(_ percent: Int?) -> String {
    "\(percent ?? 0)%"
}

/// Open-probability-aware label helper: prints `"<1%"` for probabilities
/// strictly inside `(0, 0.01)` (including `0.5%..<1%`) and `">99%"` when
/// rounding would claim `100%` below `1.0`.
nonisolated func discoverFuturesCardPercentLabel(_ percent: Int?, probability: Double?) -> String {
    let parts = discoverFuturesCardPercentParts(percent, probability: probability)
    return "\(parts.marker ?? "")\(parts.digits)%"
}

/// Split marker + digits for hero and outcome formatting without allowing open
/// probabilities in `(0, 1)` to print as `0%` or `100%`.
nonisolated func discoverFuturesCardPercentParts(
    _ percent: Int?,
    probability: Double?
) -> (marker: String?, digits: String) {
    guard let probability, probability.isFinite else {
        return (nil, "\(percent ?? 0)")
    }
    return DiscoverRoundupCardModel.probabilityParts(
        probability: probability,
        renderedPercent: percent
    )
}

/// The rows the SHARE IMAGE is handed — the card's whole served field, nils and
/// all.
///
/// A file-scope function rather than one line inside `renderedShareImage()`,
/// because that line WAS the defect and a line inside a private view method is a
/// line no test can reach. The share battery proved the point: with the rule
/// stated inline and guarded only by a source scan for the exact old spelling, a
/// mutant that re-filtered the field in slightly different words **survived** —
/// the scan was aimed at one phrasing of a defect rather than at its behaviour.
/// Same argument as ``ShareableFuturesCardView/printedFuturesPercents`` makes on
/// the other side of the call.
nonisolated func discoverFuturesShareRows(
    _ outcomes: [FeedFuturesOutcome]
) -> [(name: String, probability: Double?)] {
    outcomes.map { ($0.name, $0.probability) }
}

// MARK: - Futures Card

/// #8213 — carries the outcome rows' measured width up to the card, so the
/// percent column can be sized from the room the row actually has.
private struct FuturesOutcomeRowWidthKey: PreferenceKey {
    static let defaultValue: Double = 0
    static func reduce(value: inout Double, nextValue: () -> Double) {
        value = max(value, nextValue())
    }
}

struct NativeFuturesDiscoverCard: View {
    let data: FeedFuturesData
    let feedContext: String?
    let expandedContext: String?
    @Binding var navigationPath: NavigationPath
    var onOpen: (() -> Void)? = nil
    var onContextExpand: (() -> Void)? = nil
    var onContextCollapse: (() -> Void)? = nil
    /// Fired when the reader taps the share icon — see the `ShareLink` below for
    /// why this is a simultaneous gesture and not a button action. #5525.
    var onShare: (() -> Void)? = nil

    /// #1772 — the hero percentage, ramped.
    ///
    /// `Font.system(size:weight:)` does NOT scale with Dynamic Type, and there
    /// is no `system(size:relativeTo:)` for it — that variant only exists on
    /// `Font.custom`. `@ScaledMetric` is the real mechanism: 52pt at the
    /// default setting, scaled by the same curve `.largeTitle` uses, so the
    /// numeral and the `.headline` name beneath it move together instead of
    /// drifting apart.
    @ScaledMetric(relativeTo: .largeTitle) private var heroNumeralSize: CGFloat = 52

    private var resolvedHeroNumeralSize: CGFloat {
        if isNarrowTwoColumn { return min(heroNumeralSize, 32) }
        if dynamicTypeSize.isAccessibilitySize { return min(heroNumeralSize, 56) }
        return heroNumeralSize
    }
    @ScaledMetric(relativeTo: .title3) private var heroUnitSizeAX: CGFloat = 20
    @ScaledMetric(relativeTo: .headline) private var cardTitleSizeAX: CGFloat = 17
    @ScaledMetric(relativeTo: .caption2) private var chipFontSizeAX: CGFloat = 11
    @ScaledMetric(relativeTo: .subheadline) private var shareIconSizeAX: CGFloat = 15

    /// #6343 — the price-age reveal, open or closed. The phone has no hover, so
    /// the precise stamp arrives by tap; the state lives here rather than in the
    /// mark because the caption is drawn under the whole footer, where it cannot
    /// cover the number the reader just asked about.
    @State private var revealedPriceAge: String?

    /// #8213 — the width the outcome rows were actually given, published by a
    /// `GeometryReader` behind them. Not derived from the screen: a card's width
    /// is a layout outcome (padding, iPad columns, Stage Manager), and deriving
    /// it would assert a layout instead of measuring one.
    @State private var outcomeRowWidth: Double = 0

    /// #8213 — the view's OWN text size, which is what the column model measures
    /// against. `UIFont.preferredFont` with no traits resolves the PROCESS
    /// setting instead, and measuring one while drawing the other is how a
    /// column ends up narrower than the string inside it.
    @Environment(\.dynamicTypeSize) private var dynamicTypeSize
    @Environment(\.discoverNarrowTwoColumn13914) private var isNarrowTwoColumn
    @Environment(\.colorScheme) private var colorScheme
    @Environment(\.discoverCardLikeAction420D) private var likeAction

    private var categoryLabel: String {
        sportCategoryDisplayName(data.sportName ?? data.llmSportCategory).uppercased()
    }

    private var isSettledMarket: Bool {
        DiscoverPriceRefresh.marketIsResolved(data)
    }

    private var isWithheldMarket: Bool {
        !isSettledMarket && data.isProbabilityWithheld
    }

    private var settledWinnerName: String? {
        if let winner = data.winner?.trimmingCharacters(in: .whitespacesAndNewlines),
           !winner.isEmpty {
            return winner
        }
        if let winningRow = data.topOutcomes?.first(where: { $0.isWinner == true }) {
            let trimmed = winningRow.name.trimmingCharacters(in: .whitespacesAndNewlines)
            if !trimmed.isEmpty { return trimmed }
        }
        return nil
    }

    private var leader: FeedFuturesOutcome? {
        data.topOutcomes?.first
    }

    /// The whole percents this card prints, decided ONCE for the whole card.
    ///
    /// Every number on this card — the hero numeral, each outcome row, the share
    /// sentence — is one answer to one question, so they are rounded as one
    /// decision (`discoverFuturesCardPercents` below).
    private var renderedPercents: [Int?] {
        discoverFuturesCardPercents(data.topOutcomes ?? [])
    }

    private var leaderPercentParts: (marker: String?, digits: String) {
        discoverFuturesCardPercentParts(renderedPercents.first ?? nil, probability: leader?.probability)
    }

    private var shareURL: URL {
        URL(string: futuresShareURL(data.id, surface: .card)) ?? bainLuckFallbackURL
    }

    private var shareMessage: String {
        futuresShareMessage(for: data, renderedLeaderPercent: renderedPercents.first ?? nil)
    }

    /// #4265 — the caption chain now resolves whole in `DiscoverCaption`, at the
    /// one call site, so the record in
    /// `fixtures/discover/caption-chain-record-2026-09-09.json` grades the real
    /// composition rather than a pure function nothing has to call.
    /// `hookDescription` is still the last rung; it is applied there, not here.
    /// Kept as a trim-and-nil so a whitespace-only caption cannot reserve a line.
    private var contextText: String? {
        if isWithheldMarket || isSettledMarket {
            return nil
        }
        let caption = DiscoverCaption.firstMeaningful(
            [data.withdrawnProbabilityNotice, feedContext, data.hookDescription]
        )
        return caption.isEmpty ? nil : caption
    }

    /// The capsule under the card: the names of the sources behind the number,
    /// or nil to draw nothing.
    ///
    /// 🔴 #4351 — BOTH BRANCHES USED TO `.uppercased()` THE RAW KEY, so the first
    /// card on the app's default screen read `ODDS_API`: a database value, with an
    /// underscore in it, printed as the name of where a probability came from.
    /// `SourceLabels` has named that key "Sportsbooks" since #4135; nothing on
    /// Discover was asking it, because #4135's site list was discovered by grepping
    /// for the `switch source` these two files never had.
    ///
    /// ✅ SO THE NIL IS A DECISION, not an accident: a key the app cannot name is a
    /// key the app does not print (`SourceLabels`' own contract). The sibling rows
    /// in `DiscoverView` used to spell that case `?? "market"` and invent a source
    /// called `MARKET`; drawing nothing is the honest rendering, and standing
    /// notice 34 says the same — leave the space empty rather than explain it.
    ///
    /// The capitals go with the keys. `SourceLabels` returns "Sportsbooks", and
    /// uppercasing a name back to `SPORTSBOOKS` would re-create the defect in a
    /// nicer font; D91 asks for a small mark that reads as sourcing, by name.
    private var sourceMark: String? {
        guard !data.hasDrawableSourceMark else { return nil }
        return SourceLabels.cardFaceLabel(
            for: data.source,
            sources: data.sources,
            sourceCount: data.sourceCount
        )
    }

    /// The source mark (D91): the venue names, small, reading as sourcing. One
    /// definition for both placements (#10314). On its own line it may wrap
    /// between words, so it takes a rounded rectangle there: a capsule around two
    /// lines is a pill that crowds the text's corners.
    @ViewBuilder
    private func sourceMarkLabel(_ mark: String, onOwnLine: Bool) -> some View {
        let label = Text(mark)
            .font(.caption2.weight(.heavy))
            .foregroundStyle(.blue)
        if onOwnLine {
            label
                .fixedSize(horizontal: false, vertical: true)
                .padding(.horizontal, 7)
                .padding(.vertical, 3)
                .background(Color.blue.opacity(0.10), in: RoundedRectangle(cornerRadius: 9))
        } else {
            label
                .padding(.horizontal, 7)
                .padding(.vertical, 3)
                .background(Color.blue.opacity(0.10), in: Capsule())
        }
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            // 🔴 #7074 — THE BACKDROP WAS A FIXED-HEIGHT SIBLING OF CONTENT THAT
            // IS FREE TO BE TALLER, so the card's own header spilled off its own
            // photograph. `ZStack(alignment: .bottomLeading)` takes the height of
            // its TALLEST child: the overlay below is a pill row, a 52pt
            // `@ScaledMetric` numeral and a leader name of up to three lines
            // inside 14pt padding, and at the default Dynamic Type size that is
            // already more than 170. The backdrop stayed 170 and bottom-aligned,
            // so the overflow came out of the TOP as a white band, the category
            // and Trending pills landed on it — white text on white — and the
            // photo's square top corners sat in the middle of a rounded card.
            //
            // MEASURED, not reasoned: `artifacts/native-239/BEFORE-discover-s2800.png`
            // (iPhone 17 Pro, default type, "Xi Jinping out before 2027?") — card
            // white begins at y=1316 and the photo at y=1339, a 23px @3x = 7.7pt
            // band. On Alex's phone (build 15, `group-overlap.png`, larger type
            // and a taller card) the same band swallowed most of both pills, which
            // is the "overlap" in #7074's title.
            //
            // The fix is to stop expressing the hero as two independent heights.
            // The backdrop is now the content's BACKGROUND, so it is exactly as
            // tall as the content, and 170 is a FLOOR rather than a value — a
            // short card still draws the full hero it always did.
            VStack(alignment: .leading, spacing: 10) {
                let categoryChip = Text(categoryLabel)
                    .font(
                        dynamicTypeSize.isAccessibilitySize
                            ? .system(size: min(chipFontSizeAX, 17), weight: .heavy)
                            : .caption2.weight(.heavy)
                    )
                    .tracking(dynamicTypeSize.isAccessibilitySize ? 0.3 : 0.8)
                    .lineLimit(1)
                    .minimumScaleFactor(0.65)
                    .allowsTightening(true)
                    .foregroundStyle(.white.opacity(0.78))
                    .padding(.horizontal, 8)
                    .padding(.vertical, 4)
                    .background(.black.opacity(0.24), in: Capsule())

                let showTrendingBadge = isTrending(data) && !isSettledMarket && !isWithheldMarket
                if dynamicTypeSize.isAccessibilitySize && (showTrendingBadge || isSettledMarket) {
                    VStack(alignment: .leading, spacing: 6) {
                        categoryChip
                        if isSettledMarket {
                            Text("Settled")
                                .font(.system(size: min(chipFontSizeAX, 17), weight: .heavy))
                                .lineLimit(1)
                                .minimumScaleFactor(0.7)
                                .foregroundStyle(.white)
                                .padding(.horizontal, 8)
                                .padding(.vertical, 4)
                                .background(.black.opacity(0.28), in: Capsule())
                        } else if showTrendingBadge {
                            Label("Trending", systemImage: "flame.fill")
                                .font(.system(size: min(chipFontSizeAX, 17), weight: .heavy))
                                .lineLimit(1)
                                .minimumScaleFactor(0.7)
                                .foregroundStyle(.orange)
                                .padding(.horizontal, 8)
                                .padding(.vertical, 4)
                                .background(.black.opacity(0.24), in: Capsule())
                        }
                    }
                } else {
                    HStack {
                        categoryChip

                        Spacer()

                        if isSettledMarket {
                            Text("Settled")
                                .font(
                                    dynamicTypeSize.isAccessibilitySize
                                        ? .system(size: min(chipFontSizeAX, 17), weight: .heavy)
                                        : .caption2.weight(.heavy)
                                )
                                .lineLimit(1)
                                .minimumScaleFactor(0.7)
                                .foregroundStyle(.white)
                                .padding(.horizontal, 8)
                                .padding(.vertical, 4)
                                .background(.black.opacity(0.28), in: Capsule())
                        } else if showTrendingBadge {
                            Label("Trending", systemImage: "flame.fill")
                                .font(
                                    dynamicTypeSize.isAccessibilitySize
                                        ? .system(size: min(chipFontSizeAX, 17), weight: .heavy)
                                        : .caption2.weight(.heavy)
                                )
                                .lineLimit(1)
                                .minimumScaleFactor(0.7)
                                .foregroundStyle(.orange)
                                .padding(.horizontal, 8)
                                .padding(.vertical, 4)
                                .background(.black.opacity(0.24), in: Capsule())
                        }
                    }
                }

                Spacer(minLength: 16)

                if isWithheldMarket {
                    Text(EventAtlasStates11666.noRecentPrice)
                        .font(
                            dynamicTypeSize.isAccessibilitySize
                                ? .system(size: min(heroUnitSizeAX, 24), weight: .bold)
                                : .title3.weight(.bold)
                        )
                        .foregroundStyle(.white)
                        .shadow(color: .black.opacity(0.25), radius: 8, x: 0, y: 3)
                        .fixedSize(horizontal: false, vertical: true)
                } else if isSettledMarket {
                    if let winnerName = settledWinnerName {
                        Text(OutcomeVerdict.won.label)
                            .font(.system(size: min(resolvedHeroNumeralSize, 40), weight: .black))
                            .foregroundStyle(.white)
                            .shadow(color: .black.opacity(0.25), radius: 8, x: 0, y: 3)
                        Text(winnerName)
                            .font(.headline.weight(.bold))
                            .foregroundStyle(.white.opacity(0.92))
                            .lineLimit((dynamicTypeSize.isAccessibilitySize || isNarrowTwoColumn) ? nil : 3)
                            .minimumScaleFactor(0.92)
                            .fixedSize(horizontal: false, vertical: true)
                    } else if let leader {
                        let heroVerdict = FuturesRungDisplay.verdict(
                            isWinner: leader.isWinner,
                            resolutionSource: leader.resolutionSource,
                            marketResolved: true
                        )
                        Text(heroVerdict?.label ?? "Settled")
                            .font(.system(size: min(resolvedHeroNumeralSize, 40), weight: .black))
                            .foregroundStyle(.white)
                            .shadow(color: .black.opacity(0.25), radius: 8, x: 0, y: 3)
                        Text(leader.name)
                            .font(.headline.weight(.bold))
                            .foregroundStyle(.white.opacity(0.92))
                            .lineLimit((dynamicTypeSize.isAccessibilitySize || isNarrowTwoColumn) ? nil : 3)
                            .minimumScaleFactor(0.92)
                            .fixedSize(horizontal: false, vertical: true)
                    } else {
                        Text("Settled")
                            .font(.system(size: min(resolvedHeroNumeralSize, 40), weight: .black))
                            .foregroundStyle(.white)
                            .shadow(color: .black.opacity(0.25), radius: 8, x: 0, y: 3)
                        Text(EventAtlasStates11666.resultNotConfirmed)
                            .font(.subheadline.weight(.semibold))
                            .foregroundStyle(.white.opacity(0.9))
                            .fixedSize(horizontal: false, vertical: true)
                    }
                } else if let leader {
                    let isResolved = data.status == "resolved"
                    let heroVerdict = FuturesRungDisplay.verdict(
                        isWinner: leader.isWinner,
                        resolutionSource: leader.resolutionSource,
                        marketResolved: isResolved
                    )
                    if let heroVerdict {
                        Text(heroVerdict.label)
                            .font(.system(size: min(resolvedHeroNumeralSize, 40), weight: .black))
                            .foregroundStyle(.white)
                            .shadow(color: .black.opacity(0.25), radius: 8, x: 0, y: 3)
                    } else {
                        let heroParts = leaderPercentParts
                        let heroNumber = MarketChanceLabel14518.heroPercentNumber(
                            probability: leader.probability,
                            renderedPercent: renderedPercents.first ?? nil,
                            isResolved: isResolved,
                            activeFallback: "\(heroParts.marker ?? "")\(heroParts.digits)"
                        )
                        let heroPercentGroup = HStack(alignment: .firstTextBaseline, spacing: isNarrowTwoColumn ? 4 : 6) {
                            HStack(alignment: .firstTextBaseline, spacing: 0) {
                                Text(heroNumber)
                                    .font(.system(size: resolvedHeroNumeralSize, weight: .black).monospacedDigit())
                                    .fixedSize(horizontal: true, vertical: false)
                                Text("%")
                                    .font(.system(size: resolvedHeroNumeralSize, weight: .black))
                                    .fixedSize(horizontal: true, vertical: false)
                            }
                            if !isResolved {
                                Text(MarketChanceLabel14518.unitWord)
                                    .font(
                                        isNarrowTwoColumn
                                            ? .caption.weight(.bold)
                                            : (dynamicTypeSize.isAccessibilitySize
                                                ? .system(size: min(heroUnitSizeAX, 24), weight: .bold)
                                                : .title3.weight(.bold))
                                    )
                                    .fixedSize(horizontal: true, vertical: false)
                                    .foregroundStyle(.white.opacity(0.92))
                            }
                        }
                        .minimumScaleFactor(isNarrowTwoColumn ? 0.55 : 0.72)
                        .lineLimit(1)
                        .layoutPriority(1)
                        .foregroundStyle(.white)
                        .shadow(color: .black.opacity(0.25), radius: 8, x: 0, y: 3)
                        .accessibilityElement(children: .combine)
                        .accessibilityLabel(
                            MarketChanceLabel14518.heroAccessibilityLabel(
                                probability: leader.probability,
                                renderedPercent: renderedPercents.first ?? nil,
                                isResolved: isResolved
                            )
                        )

                        let leaderMark = data.resolvedSourceMark(for: leader)
                        let movementAndMark = HStack(spacing: 8) {
                            MovementBadge(movement: leader.movement)
                            if let mark = SourceMarkButton(
                                leaderMark,
                                number: leaderMark?.state == .settled ? nil : leader.probability,
                                renderedPercent: leaderMark?.state == .settled ? nil : (renderedPercents.first ?? nil),
                                subject: leader.name,
                                numberSize: 20,
                                compactRow: true
                            ) {
                                Group {
                                    if colorScheme == .light {
                                        mark.colorInvert()
                                    } else {
                                        mark
                                    }
                                }
                                .buttonStyle(.borderless)
                            }
                        }

                        // Keep percent + "chance" + movement/source on one row whenever
                        // they fit horizontally; stack movement/source cleanly beneath at
                        // AX5 when the 52pt scaled numeral + "chance" fill the card width
                        // so "chance" never compresses to "...".
                        ViewThatFits(in: .horizontal) {
                            HStack(alignment: .bottom, spacing: 10) {
                                heroPercentGroup
                                movementAndMark
                                    .padding(.bottom, 8)
                            }

                            VStack(alignment: .leading, spacing: 6) {
                                heroPercentGroup
                                movementAndMark
                            }
                        }
                    }

                    Text(leader.name)
                        .font(.headline.weight(.bold))
                        .foregroundStyle(.white.opacity(0.92))
                        .lineLimit((dynamicTypeSize.isAccessibilitySize || isNarrowTwoColumn) ? nil : 3)
                        .minimumScaleFactor(0.92)
                        .fixedSize(horizontal: false, vertical: true)
                }
            }
            .padding(14)
            .frame(
                maxWidth: .infinity,
                minHeight: FuturesHero.discoverCardMinimumHeight,
                alignment: .bottomLeading
            )
            .background { heroBackground }
            .clipShape(UnevenRoundedRectangle(topLeadingRadius: 18, topTrailingRadius: 18))

            VStack(alignment: .leading, spacing: 12) {
                Text(data.name)
                    .font(
                        dynamicTypeSize.isAccessibilitySize
                            ? .system(size: min(cardTitleSizeAX, 30), weight: .bold)
                            : .headline.weight(.bold)
                    )
                    .lineLimit((dynamicTypeSize.isAccessibilitySize || isNarrowTwoColumn) ? nil : 4)
                    .fixedSize(horizontal: false, vertical: true)

                if let contextText {
                    ExpandableNativeContextText(
                        text: contextText,
                        expandedText: data.withdrawnProbabilityNotice == nil
                            ? expandedContext ?? data.hookDescription : nil,
                        font: .subheadline,
                        onExpand: onContextExpand,
                        onCollapse: onContextCollapse
                    )
                }

                if !isWithheldMarket,
                   let outcomes = data.topOutcomes,
                   outcomes.count > 1,
                   (!isSettledMarket || outcomes.contains(where: {
                       FuturesRungDisplay.verdict(
                           isWinner: $0.isWinner,
                           resolutionSource: $0.resolutionSource,
                           marketResolved: true
                       ) != nil
                   })) {
                    let percents = renderedPercents
                    let orderedRows: [(originalIndex: Int, outcome: FeedFuturesOutcome, isLeader: Bool)] = {
                        if let numerical = NumericalMarketScaleOrder228.orderedSlice(
                            outcomes,
                            limit: 3,
                            label: \.name,
                            probability: \.probability,
                            explicitSortKey: \.sortKey,
                            marketType: data.marketType,
                            totalOutcomeCount: data.outcomeCount ?? outcomes.count,
                            isCumulative: data.mutuallyExclusive == false
                        ) {
                            return numerical.map { ($0.originalIndex, $0.element, $0.isLeader) }
                        }
                        return Array(outcomes.prefix(3).enumerated()).map { ($0.offset, $0.element, $0.offset == 0) }
                    }()
                    let hasAnyRowMark = orderedRows.contains { data.resolvedSourceMark(for: $0.outcome)?.draws == true }
                    // #8213 — the column widths are measured from the strings
                    // these rows will actually print, at this view's text size,
                    // in the width this card was actually given. The percent
                    // column is computed ONCE here rather than inside the row
                    // so all three rows share a right edge, which is the one
                    // thing the 34pt literal was getting right.
                    let columns = FuturesOutcomeRowColumns.layout(
                        percentLabels: orderedRows.map { row in
                            let idx = row.originalIndex
                            return discoverFuturesCardPercentLabel(
                                percents.indices.contains(idx) ? percents[idx] : nil,
                                probability: row.outcome.probability
                            )
                        },
                        availableWidth: outcomeRowWidth,
                        typeSize: dynamicTypeSize,
                        hasSourceMark: hasAnyRowMark
                    )
                    let pricedRowCount = orderedRows.filter { row in
                        let idx = row.originalIndex
                        let hasRendered = percents.indices.contains(idx) && percents[idx] != nil
                        return row.outcome.probability != nil || hasRendered
                    }.count
                    let showsColumnHeading = MarketChanceLabel14518.showsOutcomeColumnHeading(
                        pricedOutcomeCount: pricedRowCount,
                        isResolved: isSettledMarket
                    )
                    VStack(spacing: 7) {
                        if showsColumnHeading {
                            HStack(spacing: FuturesOutcomeRowColumns.interColumnSpacing) {
                                Spacer(minLength: 0)
                                Text(MarketChanceLabel14518.outcomeColumnHeading)
                                    .font(.caption2.weight(.semibold))
                                    .foregroundStyle(DS.textSecondaryReadable)
                                    .lineLimit(1)
                                    .accessibilityAddTraits(.isHeader)
                                if hasAnyRowMark && !dynamicTypeSize.isAccessibilitySize && !isNarrowTwoColumn {
                                    Color.clear.frame(width: 22, height: 1)
                                }
                            }
                        }
                        ForEach(orderedRows, id: \.outcome.id) { row in
                            let idx = row.originalIndex
                            outcomeRow(
                                row.outcome,
                                isLeader: row.isLeader,
                                percent: percents.indices.contains(idx) ? percents[idx] : nil,
                                columns: columns,
                                hasAnyRowMark: hasAnyRowMark
                            )
                        }
                    }
                    .onGeometryChange(for: Double.self) { Double($0.size.width) } action: { newWidth in
                        if newWidth > 0 {
                            outcomeRowWidth = newWidth
                        }
                    }
                    .background(
                        GeometryReader { geo in
                            Color.clear.preference(
                                key: FuturesOutcomeRowWidthKey.self, value: geo.size.width)
                        }
                    )
                    .onPreferenceChange(FuturesOutcomeRowWidthKey.self) { newWidth in
                        if newWidth > 0 {
                            outcomeRowWidth = newWidth
                        }
                    }
                }

                // #2088 — the sentence a card carries when its numbers do not add
                // up to 100. Web's `FeedCard` has drawn it since #2088; native had
                // no `card_sum_reason` in the tree at all, so the identical card
                // explained itself on the web and stood bare on the phone
                // (production 2026-09-18: 2 of 92 feed cards, "Crude Oil all time
                // high?" at 13/1 and the Mecca Agreement at 26/6).
                //
                // The words live in `CardSum.swift` so a guard can reach them — a
                // branch spelled in a view body is a branch no gate can run, and CI
                // compiles no Swift (#4302). The server's answer is taken verbatim
                // and nothing is derived here; that file says why.
                if let sumExplanation = cardSumExplanation(data.cardSumReason) {
                    Text(sumExplanation)
                        .font(.caption2)
                        .foregroundStyle(DS.textSecondaryReadable)
                        .fixedSize(horizontal: false, vertical: true)
                }

                // #10314 — at an accessibility text size the footer row left the
                // mark less width than one venue name, and it hyphenated as
                // "Polymar-" / "ket". There the mark takes its own full-width line
                // above the row, where it wraps only between words ("Kalshi +" /
                // "Polymarket"). It is NOT pinned to one line: a two-venue mark at
                // a11y5 is wider than the card, and a fixed-width mark pushed the
                // whole card off both edges of the screen. Below accessibility
                // sizes the row is the one it always was.
                let markOnOwnLine = dynamicTypeSize.isAccessibilitySize
                if markOnOwnLine, let mark = sourceMark {
                    sourceMarkLabel(mark, onOwnLine: true)
                }

                ViewThatFits(in: .horizontal) {
                    HStack(spacing: 8) {
                        footerMarksRow(sourceMark: sourceMark, markOnOwnLine: markOnOwnLine)
                        Spacer(minLength: 6)
                        footerActionControls
                    }

                    VStack(alignment: .leading, spacing: 8) {
                        footerMarksRow(sourceMark: sourceMark, markOnOwnLine: markOnOwnLine)
                        HStack(spacing: 4) {
                            Spacer(minLength: 0)
                            footerActionControls
                        }
                    }
                }

                // #6343 — the tap reveal. Inline UNDER the footer rather than a
                // popover, for the reason `LiquidityMarkView` gives: a popover on
                // a phone covers the number the reader just asked about, and this
                // sentence is only meaningful while that number is on screen.
                if let revealedPriceAge {
                    LiquidityRevealCaption(sentence: revealedPriceAge)
                }
            }
            .padding(14)
        }
        .background(Color.cardBackground)
        .clipShape(RoundedRectangle(cornerRadius: 18))
        .overlay(RoundedRectangle(cornerRadius: 18).stroke(Color.barTrack.opacity(0.55), lineWidth: 0.5))
        .shadow(color: .black.opacity(0.07), radius: 12, x: 0, y: 5)
        .contentShape(Rectangle())
        .onTapGesture {
            navigationPath.append(Route.futuresDetail(id: data.id))
            onOpen?()
        }
    }

    @ViewBuilder
    private func footerMarksRow(sourceMark: String?, markOnOwnLine: Bool) -> some View {
        HStack(spacing: 8) {
            if !markOnOwnLine, let mark = sourceMark {
                sourceMarkLabel(mark, onOwnLine: false)
            }

            // #6343 — beside the source mark, which is where D91 and
            // notice 34 put sourcing: the number, the small mark, at most
            // one short caption.
            if let mark = data.discoverPriceAgeMark(
                onReveal: { revealedPriceAge = revealedPriceAge == $0 ? nil : $0 }
            ) {
                mark
            }
        }
    }

    private var footerActionControls: some View {
        ViewThatFits(in: .horizontal) {
            HStack(spacing: 4) {
                SignalBarsView(tier: data.confidenceTier, reservesTapWidth: true)
                likeButtonControl
                pinShareControls
            }

            VStack(alignment: .trailing, spacing: 6) {
                HStack(spacing: 4) {
                    SignalBarsView(tier: data.confidenceTier, reservesTapWidth: true)
                    likeButtonControl
                }
                pinShareControls
            }
        }
    }

    @ViewBuilder
    private var likeButtonControl: some View {
        if let likeAction {
            DiscoverLikeButton420D(isLiked: likeAction.isLiked, action: likeAction.onToggle)
        }
    }

    private var pinShareControls: some View {
        HStack(spacing: 4) {
            PinButton(type: "future", id: data.id)
                .fixedSize(horizontal: true, vertical: false)

            ShareLink(
                item: shareURL,
                subject: Text(data.name),
                message: Text(shareMessage)
            ) {
                Image(systemName: "square.and.arrow.up")
                    .font(
                        dynamicTypeSize.isAccessibilitySize
                            ? .system(size: min(shareIconSizeAX, 22), weight: .medium)
                            : .subheadline.weight(.medium)
                    )
                    .foregroundStyle(DS.textSecondaryReadable)
                    .padding(8)
                    .background(Color.secondary.opacity(0.10), in: Circle())
                    .frame(minWidth: 44, minHeight: 44)
                    .contentShape(Circle())
                    .accessibilityHidden(true)
            }
            .buttonStyle(.plain)
            .accessibilityLabel("Share")
            .recordsShareOpened { onShare?() }
            .contextMenu {
                Button(action: copyShareImage) {
                    Label("Copy Image", systemImage: "doc.on.doc")
                }

                #if os(iOS)
                Button(action: saveShareImage) {
                    Label("Save Image", systemImage: "square.and.arrow.down")
                }
                #endif
            }
        }
    }

    /// #4111 — the card's art. `image_url` rides in on the same payload the web
    /// reads (11 of 12 futures cards on production page one carried one), and
    /// this hero drew a flat gradient over the top of it for as long as the card
    /// has existed. `FuturesHeroBackground` is the same view the detail page has
    /// always used, so there is no second copy left to fall behind.
    private var heroBackground: some View {
        FuturesHeroBackground(imageURL: data.imageUrl, category: data.llmSportCategory)
    }

    private func outcomeRow(
        _ outcome: FeedFuturesOutcome,
        isLeader: Bool,
        percent: Int?,
        columns: FuturesOutcomeRowColumns.Layout,
        hasAnyRowMark: Bool = false
    ) -> some View {
        let outcomeMark = data.resolvedSourceMark(for: outcome)
        let nameLabel = Text(outcome.name)
            .font(.caption.weight(isLeader ? .semibold : .regular))
            .lineLimit(nil)
            .fixedSize(horizontal: false, vertical: true)
        let barView = GeometryReader { geo in
            ZStack(alignment: .leading) {
                Capsule()
                    .fill(Color.secondary.opacity(0.12))
                Capsule()
                    .fill(isLeader ? Color.blue : Color.secondary.opacity(0.35))
                    .frame(width: max(3, geo.size.width * (outcome.probability ?? 0)))
            }
        }
        .frame(height: 7)
        .accessibilityHidden(true)
        let isSettledRow = DiscoverPriceRefresh.marketIsResolved(data)
        let graded = FuturesRungDisplay.verdict(
            isWinner: outcome.isWinner,
            resolutionSource: outcome.resolutionSource,
            marketResolved: isSettledRow
        )
        let printedValue: String = {
            if let graded { return graded.label }
            if isSettledRow { return EventAtlasStates11666.resultNotConfirmed }
            return discoverFuturesCardPercentLabel(percent, probability: outcome.probability)
        }()
        let percentLabel = Text(printedValue)
            .font(.caption.weight(.bold).monospacedDigit())
            .foregroundStyle(graded == .won ? DS.emerald : (graded == .lost ? Color.secondary : .primary))
            .lineLimit(1)
            .frame(width: columns.percentWidth, alignment: .trailing)
            .accessibilityLabel(graded?.label ?? spokenProbabilityText(printedValue))

        // #8213 / #13832 / #13914 — at accessibility text sizes and in
        // narrow two-column iPad mode (`225–299 pt`), stack the full outcome
        // name above its bar and percentage so long names never break mid-word.
        // Elsewhere keep the 3-column HStack; before width settles
        // (outcomeRowWidth <= 0), allow the name to expand instead of clamping to 60pt.
        return Group {
            if dynamicTypeSize.isAccessibilitySize || isNarrowTwoColumn {
                VStack(alignment: .leading, spacing: 6) {
                    nameLabel
                        .frame(maxWidth: .infinity, alignment: .leading)
                    HStack(spacing: FuturesOutcomeRowColumns.interColumnSpacing) {
                        barView
                        percentLabel
                        if hasAnyRowMark {
                            outcomeRowSourceMark(outcomeMark, outcome: outcome, percent: percent)
                        }
                    }
                }
            } else {
                // #8213 — the spacing the model subtracts is the spacing the row is
                // built with. Two literals that must agree are two numbers that drift.
                HStack(spacing: FuturesOutcomeRowColumns.interColumnSpacing) {
                    if outcomeRowWidth > 0 {
                        nameLabel
                            .layoutPriority(1)
                            .frame(
                                minWidth: FuturesOutcomeRowColumns.nameMinimum,
                                maxWidth: columns.nameMaximum,
                                alignment: .leading)
                    } else {
                        nameLabel
                            .layoutPriority(1)
                            .frame(
                                minWidth: FuturesOutcomeRowColumns.nameMinimum,
                                maxWidth: .infinity,
                                alignment: .leading)
                    }

                    barView
                    percentLabel

                    if hasAnyRowMark {
                        outcomeRowSourceMark(outcomeMark, outcome: outcome, percent: percent)
                    }
                }
            }
        }
    }

    @ViewBuilder
    private func outcomeRowSourceMark(
        _ outcomeMark: SourceMark?,
        outcome: FeedFuturesOutcome,
        percent: Int?
    ) -> some View {
        if let mark = SourceMarkButton(
            outcomeMark,
            number: outcomeMark?.state == .settled ? nil : outcome.probability,
            renderedPercent: outcomeMark?.state == .settled ? nil : percent,
            subject: outcome.name,
            numberSize: 12,
            compactRow: true
        ) {
            mark.buttonStyle(.borderless)
        } else {
            Color.clear.frame(width: 22, height: 1)
        }
    }

    /// #2874 — the image is handed the card's WHOLE served field, nils and all.
    ///
    /// It used to `compactMap` the unpriced outcomes away, which was two defects in
    /// one line: the image then rounded each surviving row on its own (so a
    /// complement pair printed 101 in the picture that leaves the app), and a
    /// three-outcome market with one unpriced side arrived as a two-outcome list —
    /// the exact shape `renderedCardPercents` normalises — so the two surfaces
    /// could not even be made to agree by rounding them the same way.
    private func renderedShareImage() -> PlatformImage? {
        let outcomes = discoverFuturesShareRows(data.topOutcomes ?? [])
        return ShareCardRenderer.renderFuturesCard(
            marketName: data.name,
            leaderName: leader?.name ?? "",
            category: data.llmSportCategory ?? data.sportName ?? "Market",
            hookDescription: data.hookDescription,
            outcomes: outcomes
        )
    }

    private func copyShareImage() {
        if let image = renderedShareImage() {
            ShareCardRenderer.copyImageToClipboard(image)
        }
    }

    private func saveShareImage() {
        #if os(iOS)
        if let image = renderedShareImage() {
            ShareCardRenderer.saveImageToPhotos(image)
        }
        #endif
    }
}
