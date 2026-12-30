import SwiftUI

// The palette, the emoji ladder and the hero backdrop used to be declared here
// as `private` copies of the Discover card's — under a comment that called them
// "shared with Discover card", which they were not. All three now come from
// `Utilities/DiscoverCardVisuals.swift`; see `FuturesHero` for what the second
// copy cost (#4111).

// MARK: - Sort

private enum FuturesSortField: String, CaseIterable {
    case value = "Value"
    case probability = "Probability"
    case change = "24h Change"
    case name = "Name"
}

// MARK: - One decision per market

/// The whole percent this page prints for each outcome, keyed by outcome id.
///
/// #8097. Three renderers on this page rounded a probability on their own — the
/// share sentence, the 52pt hero numeral, and every row — so a two-outcome
/// complement pair quoted on the venues' half-cent grid printed `60%` and `41%`
/// in one frame. Measured on production 2026-09-22: **6,743 open two-outcome
/// complement markets sit exactly on the `.5` boundary, 227 of them tier 1** —
/// "Set 2 Winner: Elise Mertens vs Barbora Krejcikova" at `59.5 / 40.5` is one.
/// It is #8035's defect one tap deeper: that ship fixed the Discover card and the
/// image it shares, and a reader who tapped the fixed card landed here on 101.
///
/// ## The order this is decided in is NOT the order the reader sees
///
/// `renderedCardPercents` takes SERVED order and treats index 0 as the headline —
/// the number that survives untouched, so the derived point lands on the side
/// nobody is quoting. This page lets the reader re-sort the table by name, by
/// 24-hour change, and in either direction. Deciding over the DISPLAYED order
/// would therefore let the printed numbers change when a reader sorts by name and
/// back — the same question answered two ways by a control that is supposed to
/// reorder rows, not reprice them. So the decision is taken over probability-
/// descending order and looked up by identity, and the sort moves rows only.
///
/// Ties are broken by id so the headline is stable across reloads rather than
/// left to `sorted(by:)`, which is not guaranteed stable.
nonisolated func futuresDetailRenderedPercents(_ outcomes: [FuturesOutcome]) -> [Int: Int] {
    let headlineOrder = outcomes.sorted { a, b in
        let lhs = a.probability ?? -1
        let rhs = b.probability ?? -1
        if lhs != rhs { return lhs > rhs }
        return a.id < b.id
    }
    let printed = renderedCardPercents(headlineOrder.map(\.probability))
    var byOutcomeId: [Int: Int] = [:]
    for (index, outcome) in headlineOrder.enumerated() {
        guard printed.indices.contains(index), let percent = outcome.renderedPercent ?? printed[index] else { continue }
        byOutcomeId[outcome.id] = percent
    }
    return byOutcomeId
}

/// The outcome the hero and the share sentence lead with.
///
/// #8892. Production `/futures/61778284`, 2026-09-26 — *LoL: Cloud9 vs Team
/// Liquid (BO5)*, `mutually_exclusive: false` — heroed **71% "Over — O/U 3.5
/// Games"**, while "Cloud9 — Match Winner 36%", the number the title asks for,
/// sat sixth in the table. A game container's legs answer DIFFERENT questions,
/// so the highest-priced one is only the most one-sided.
///
/// The server names the match-winner leg as `lead_outcome_id`. It leads while
/// it is on the board with a price and the market is not resolved: a settled
/// hero is decided by the grade, not by a pre-game pointer. Otherwise, and on
/// every board that serves no lead, this is the highest-priced outcome exactly
/// as before.
nonisolated func futuresDetailHeroOutcome(_ market: FuturesMarketDetail) -> FuturesOutcome? {
    let isResolved = market.status == "resolved"
    if let leadId = market.leadOutcomeId, !isResolved,
       let lead = market.outcomes.first(where: { $0.id == leadId }),
       !FuturesAtlasPresentation11666.isSettledOutOnOpenMarket(lead, isResolved: false),
       lead.probability != nil {
        return lead
    }
    let eligible = isResolved
        ? market.outcomes
        : market.outcomes.filter {
            $0.probability != nil
                && !FuturesAtlasPresentation11666.isSettledOutOnOpenMarket($0, isResolved: false)
        }
    return eligible.max(by: { ($0.probability ?? 0) < ($1.probability ?? 0) })
}

/// The share sentence for this page.
///
/// #9387: a VERIFIED page's number is the cross-venue answer, and the link
/// opens the web page, which still serves the source row's own estimator. So a
/// verified share names the question and carries no number — "X at N%" would
/// land on a page printing something else. Source-mode sharing is unchanged.
func futuresDetailShareMessage(_ market: FuturesMarketDetail?) -> String {
    guard let market else { return "Check this out on Bain Luck." }
    if VerifiedTitlePresentation.shareOmitsQuote(market) {
        return formatMarketShareFallback656A(market.name)
    }
    let names = market.outcomes.map(\.name)
    let isBinary = isBinaryYesNoOutcomes656A(names)
    let leader = futuresDetailHeroOutcome(market)
    if market.status == "resolved" {
        if let leader, SettledResultDisplay698.isUnknown(leader, in: market) {
            return formatMarketShareFallback656A(market.name)
        }
        let winner = market.outcomes.first { outcome in
            OutcomeVerdict.verdict(
                isWinner: outcome.isWinner,
                resolutionSource: outcome.resolutionSource,
                marketResolved: true
            ) == .won && !SettledResultDisplay698.isUnknown(outcome, in: market)
        }
        // #15366: a finished ladder shares the cutoff its page names, not the first won row served.
        let shape = FuturesAtlasPresentation11666.classifyShape(market: market)
        let ladderResult = FuturesAtlasPresentation11666.finishedLadderResult15366(market, shape: shape)
        return buildMarketShareSentence656A(
            name: market.name,
            resolved: true,
            winner: (ladderResult ?? winner)?.name,
            isBinaryYesNo: isBinary
        )
    }

    let targetOutcome: FuturesOutcome? = {
        if isBinary {
            return market.outcomes.first {
                $0.name.trimmingCharacters(in: .whitespacesAndNewlines).lowercased() == "yes"
            } ?? leader
        }
        return leader
    }()
    if let targetOutcome,
       let prob = targetOutcome.probability,
       !SettledResultDisplay698.isUnknown(targetOutcome, in: market) {
        let rendered = futuresDetailRenderedPercents(market.outcomes)[targetOutcome.id]
        let pctText = formatOpenShareProbability656A(prob, renderedPercent: rendered)
        return buildMarketShareSentence656A(
            name: market.name,
            leaderName: targetOutcome.name,
            percentText: pctText,
            isBinaryYesNo: isBinary
        )
    }
    return formatMarketShareFallback656A(market.name)
}

// MARK: - View

struct FuturesDetailView: View {
    private let requestedMarketId: Int
    private var marketId: Int { viewModel.market?.id ?? requestedMarketId }
    @Environment(\.scenePhase) private var scenePhase
    @Environment(\.horizontalSizeClass) private var horizontalSizeClass
    @Environment(\.accessibilityReduceMotion) private var accessibilityReduceMotion
    @Environment(\.dynamicTypeSize) private var dynamicTypeSize
    @ScaledMetric(relativeTo: .largeTitle) private var heroChanceSize12312: CGFloat = 52
    @ScaledMetric(relativeTo: .largeTitle) private var heroVerdictSize12312: CGFloat = 40
    @ScaledMetric(relativeTo: .title) private var heroUnknownSize12312: CGFloat = 28
    @ScaledMetric(relativeTo: .title2) private var heroTitleSize12312: CGFloat = 22
    @ScaledMetric(relativeTo: .headline) private var rowPercentSize12312: CGFloat = 18
    @ScaledMetric(relativeTo: .subheadline) private var body15Size12312: CGFloat = 15
    @ScaledMetric(relativeTo: .footnote) private var text13Size12312: CGFloat = 13
    @ScaledMetric(relativeTo: .caption) private var text12Size12312: CGFloat = 12
    @ScaledMetric(relativeTo: .caption2) private var text11Size12312: CGFloat = 11
    @ScaledMetric(relativeTo: .caption2) private var text10Size12312: CGFloat = 10
    @ScaledMetric(relativeTo: .caption2) private var text9Size12312: CGFloat = 9
    @ScaledMetric(relativeTo: .caption2) private var glyph8Size12312: CGFloat = 8
    @ScaledMetric(relativeTo: .caption2) private var glyph7Size12312: CGFloat = 7
    @ScaledMetric(relativeTo: .caption2) private var glyph6Size12312: CGFloat = 6
    @ScaledMetric(relativeTo: .caption2) private var iconColumnWidth12312: CGFloat = 6
    @ScaledMetric(relativeTo: .footnote) private var rankColumnWidth12312: CGFloat = 30
    @ScaledMetric(relativeTo: .caption2) private var rankDeltaWidth12312: CGFloat = 24
    @State private var pageVisible = false
    @StateObject private var viewModel: FuturesDetailViewModel
    @State private var sortField: FuturesSortField = .probability
    @State private var sortAscending = false
    @State private var userSelectedSort = false
    @State private var showAllOutcomes = false
    #if DEBUG
    private var preloadedTimelineForTest: ProbabilityTimelineResponse? = nil
    private var preloadedPairedImagesForTest: [String: PairedPlatformImage] = [:]
    private var renderLegacySectionsForTest12312: Bool = false
    #endif

    private var chartPreloadedTimeline: ProbabilityTimelineResponse? {
        #if DEBUG
        return preloadedTimelineForTest
        #else
        return nil
        #endif
    }

    private var pairedPreloadedImages: [String: PairedPlatformImage] {
        #if DEBUG
        return preloadedPairedImagesForTest
        #else
        return [:]
        #endif
    }

    init(marketId: Int) {
        self.requestedMarketId = marketId
        _viewModel = StateObject(wrappedValue: FuturesDetailViewModel(marketId: marketId))
    }

    #if DEBUG
    init(
        marketId: Int,
        viewModelForTest: FuturesDetailViewModel,
        preloadedTimelineForTest: ProbabilityTimelineResponse? = nil,
        preloadedPairedImagesForTest: [String: PairedPlatformImage] = [:],
        renderLegacySectionsForTest12312: Bool = false
    ) {
        self.requestedMarketId = marketId
        _viewModel = StateObject(wrappedValue: viewModelForTest)
        self.preloadedTimelineForTest = preloadedTimelineForTest
        self.preloadedPairedImagesForTest = preloadedPairedImagesForTest
        self.renderLegacySectionsForTest12312 = renderLegacySectionsForTest12312
    }
    #endif

    private var shareMessage: String { futuresDetailShareMessage(viewModel.market) }

    /// Both share buttons on this page — toolbar and hero — record the same
    /// `futures_detail` source on purpose: they share the same market and the
    /// same page, and splitting them would ask a reader of the table to care
    /// about a placement decision rather than a surface. #5525.
    private func recordShareOpened() {
        ShareInstrumentation.recordShareOpened(
            itemType: "futures",
            itemId: String(marketId),
            itemName: viewModel.market?.name,
            // `llmSportCategory` alone, lower-cased, because that is exactly what
            // `DiscoverCategory.of` sends for this same market from a feed card.
            // Falling back to `market.category` here would put a share of one
            // market in two buckets depending on which button was pressed.
            category: viewModel.market?.llmSportCategory?.lowercased(),
            surface: .futuresDetail
        )
    }

    /// #10964 — room below the last outcome row. On iPhone the floating tab
    /// bar sits over the bottom of the page, and the review's frame of
    /// Boston–Detroit (54069274) at its deepest scroll had #13 Detroit over 5.5
    /// under it: a graded row nobody could read. iPad's tab bar is at the top.
    /// Same split, and the same reason, as `PinFeedbackToast.bottomClearance`.
    static let readableDetailMaxWidth: CGFloat = 720

    static func bottomClearance(horizontalSizeClass: UserInterfaceSizeClass?) -> CGFloat {
        horizontalSizeClass == .regular ? 0 : 120
    }

    /// #10876 — the ScrollView's own space: `contextualTipHero10876` measures
    /// the hero against the visible scroll area, as the event page does.
    static let scrollSpace = "futuresDetailScroll"

    private var usesLegacySectionsForTest12312: Bool {
        #if DEBUG
        return renderLegacySectionsForTest12312
        #else
        return false
        #endif
    }

    var body: some View {
        Group {
            if viewModel.loading {
                ProgressView("Loading…")
                    .accessibilityIdentifier("futures-loading-indicator")
            } else if let error = viewModel.error, viewModel.market == nil {
                ContentUnavailableView(
                    "Error",
                    systemImage: "exclamationmark.triangle",
                    description: Text(error)
                )
                .noteReviewPromptTrouble12304()
            } else if let market = viewModel.market {
                ScrollView {
                    Group {
                        if ReleaseSurfaces.isEventPageAtlasEnabled(), !usesLegacySectionsForTest12312 {
                            // The page readers get. The Related line belongs here, not only in the
                            // sections below it, which this switch keeps off a reader's phone (#15292).
                            VStack(alignment: .leading, spacing: 12) {
                                FuturesAtlasPageView11666(
                                    market: market,
                                    marketId: marketId,
                                    shareMessage: shareMessage,
                                    onShare: { recordShareOpened() },
                                    golfTournamentStart: golfTournamentStart(market),
                                    golfTournamentEnd: golfTournamentEnd(market),
                                    chartRefreshToken: viewModel.chartRefreshToken,
                                    representation: viewModel.representation,
                                    pairedMetricSet: viewModel.pairedMetricSet,
                                    preloadedPairedImages: pairedPreloadedImages,
                                    preloadedTimeline: chartPreloadedTimeline,
                                    lockedOutcomeOrder: viewModel.lockedOutcomeOrder
                                )
                                relatedBoardLink15292(market)
                                    .padding(.horizontal, 16)
                            }
                            .padding(.bottom, Self.bottomClearance(horizontalSizeClass: horizontalSizeClass))
                        } else {
                            VStack(spacing: 0) {
                                // Hero section (matches Discover card visual quality)
                                heroSection(market)
                                    // #10876 — the pin tip opens over the top of the page,
                                    // so it waits until this hero is out of view.
                                    .contextualTipHero10876(type: "future", id: marketId, scrollSpace: Self.scrollSpace)

                                VStack(spacing: 20) {
                                    if market.outcomePricesAreIndependent == true {
                                        Text("Each row is its own market.")
                                            .font(.subheadline)
                                            .foregroundStyle(DS.textSecondary)
                                            .frame(maxWidth: .infinity, alignment: .leading)
                                    }
                                    if let pairedSet = viewModel.pairedMetricSet, !pairedSet.entries.isEmpty {
                                        DiscoverPairedMetricCardView(
                                            set: pairedSet,
                                            form: .pairedBarsTop5Expandable,
                                            initialExpanded: true,
                                            currentMarketId: marketId,
                                            allowsRouteLinks: true,
                                            preloadedImages: pairedPreloadedImages
                                        )
                                    }
                                    // Hook description (journalist-style blurb)
                                    if let hook = market.hookDescription, !hook.isEmpty {
                                        Text(hook)
                                            .font(.system(size: body15Size12312))
                                            .foregroundStyle(DS.textSecondary)
                                            .lineSpacing(4)
                                            .fixedSize(horizontal: false, vertical: true)
                                            .frame(maxWidth: .infinity, alignment: .leading)
                                            .padding(16)
                                            .background(DS.cardBg)
                                            .clipShape(RoundedRectangle(cornerRadius: 12))
                                            .overlay(
                                                RoundedRectangle(cornerRadius: 12)
                                                    .stroke(DS.border, lineWidth: 0.5)
                                            )
                                    }

                                    // Market metadata (status, outcomes, dates, bookmakers)
                                    metadataSection(market)

                                    // #11666 (Item 16a, Decide 91-C) — Native Motorsport / F1 Atlas Story Cards
                                    if EventAtlasRacingCards11666.applies(market: market) {
                                        EventAtlasRacingSectionView11666(market: market)
                                    }

                                    // Probability evolution chart
                                    if market.outcomes.count >= 1 {
                                        // #9387: the chart asks for the same mode and is
                                        // told what the hero says, so its current column
                                        // can never contradict it.
                                        EvolutionChartView(
                                            marketId: marketId,
                                            hours: 168,
                                            tournamentStart: golfTournamentStart(market),
                                            tournamentEnd: golfTournamentEnd(market),
                                            refreshToken: viewModel.chartRefreshToken,
                                            representation: viewModel.representation,
                                            expectation: viewModel.representation == .source ? nil
                                                : VerifiedTitleChartExpectation(
                                                    market: market, hero: futuresDetailHeroOutcome(market)),
                                            preloadedTimeline: chartPreloadedTimeline
                                        )
                                    }

                                    outcomesSection(market)
                                    relatedBoardLink15292(market)
                                }
                                .padding()
                                .padding(.bottom, Self.bottomClearance(horizontalSizeClass: horizontalSizeClass))
                            }
                        }
                    }
                    .frame(maxWidth: Self.readableDetailMaxWidth)
                    .frame(maxWidth: .infinity)
                }
                // #10876 — the hero's bottom edge is measured in this space.
                .coordinateSpace(name: Self.scrollSpace)
            }
        }
        .navigationTitle("Market Details")
        #if os(iOS)
        .navigationBarTitleDisplayMode(.inline)
        #endif
        .toolbar {
            ToolbarItem(placement: .confirmationAction) {
                HStack(spacing: 4) {
                    ShareLink(
                        item: URL(string: futuresShareURL(marketId, surface: .page)) ?? bainLuckFallbackURL,
                        subject: Text(viewModel.market?.name ?? "Bain Luck"),
                        message: Text(shareMessage)
                    ) {
                        Image(systemName: "square.and.arrow.up")
                            .font(.subheadline)
                    }
                    .recordsShareOpened { recordShareOpened() }
                    PinButton(type: "future", id: marketId)
                }
            }
        }
        .task {
            pageVisible = true
            viewModel.setVisible(scenePhase == .active)
            await viewModel.load()
            if let market = viewModel.market {
                AnalyticsService.trackScreen(name: "futures_detail", type: "futures_detail")
                AnalyticsService.trackFuturesDetailView(marketId: marketId, category: market.category)
            }
        }
        .refreshable {
            // Detail AND chart (#9387).
            await viewModel.refresh()
        }
        // #10874 — a viewed market joins Spotlight's recent entries.
        .spotlightViewed10874(viewModel.market.flatMap { market in
            market.id == marketId ? SpotlightSubject10874.market(
                id: market.id, name: market.name, category: market.llmSportCategory ?? market.sport) : nil
        })
        .onChange(of: scenePhase) { _, phase in
            viewModel.setVisible(pageVisible && phase == .active)
        }
        .onDisappear {
            pageVisible = false
            viewModel.setVisible(false)
        }
    }

    /// #15292 — opens the second board Search folded under this one. Nothing is drawn
    /// when the reply names none.
    @ViewBuilder
    private func relatedBoardLink15292(_ market: FuturesMarketDetail) -> some View {
        if let related = market.relatedBoard {
            NavigationLink(value: Route.futuresDetail(id: related.id)) {
                Text(Self.relatedBoardLine15292(related))
                    .font(.subheadline)
                    .underline()
                    .foregroundStyle(DS.textPrimary)
                    .multilineTextAlignment(.leading)
                    .fixedSize(horizontal: false, vertical: true)
                    .frame(maxWidth: .infinity, minHeight: 44, alignment: .leading)
                    .contentShape(Rectangle())
            }
            .buttonStyle(.plain)
            .accessibilityIdentifier("related-board-link")
        }
    }

    /// #15292 — the website's words (`RelatedBoardLine.tsx`). No second number, because
    /// the two boards are never blended, and no venue name. Without a closing date the
    /// line leaves the date out.
    static func relatedBoardLine15292(_ board: FuturesRelatedBoardRef) -> String {
        guard let day = CalendarDeadline.format(board.closes, style: .monthDayYear) else {
            return "Related: a second board for this player."
        }
        return "Related: a second board for this player, closing \(day)."
    }

    // MARK: - Hero Section

    private func heroSection(_ market: FuturesMarketDetail) -> some View {
        // #8892: a game container leads with its match-winner leg, not its most lopsided one.
        let leader = futuresDetailHeroOutcome(market)
        let isResolved = market.status == "resolved"
        // One decision for the whole market, shared with the rows below and the
        // share sentence above (#8097).
        let heroPercent = leader.flatMap { futuresDetailRenderedPercents(market.outcomes)[$0.id] }
        // #698: a settled hero whose result is unknown prints no price as if live.
        let heroResultUnknown = leader.map { SettledResultDisplay698.isUnknown($0, in: market) } ?? false
        let heroVoided = leader.map { SettledResultDisplay698.isVoided($0, in: market) } ?? false

        // #7074, the second instance. The Discover card had this exact shape — a
        // backdrop pinned to a height, a sibling overlay free to exceed it, and a
        // `ZStack` that takes the taller — and it drew its own pills off the top
        // of its own photograph on Alex's phone. This hero is the same two
        // heights with a larger floor and MORE overlay: the pill row here can
        // carry a RESOLVED badge, and the content below the 52pt numeral can
        // carry a winner row the card has no equivalent of. A bigger floor is
        // later, not never. Backdrop is the content's background; 220 is a floor.
        return VStack(alignment: .leading, spacing: 10) {
            // Top row: category pill + status badges
            ViewThatFits(in: .horizontal) {
                HStack {
                    if let category = market.llmSportCategory {
                        // #5723: `.uppercased()` on the raw key put the
                        // underscore on the hero — a table-tennis page's pill
                        // read "TABLE_TENNIS". The four Discover cards already
                        // upper-case the shared rule's output; this is the same
                        // form, so the pill and the card agree.
                        Text(sportCategoryDisplayName(category).uppercased())
                            .font(.system(size: text9Size12312, weight: .heavy))
                            .tracking(0.8)
                            .foregroundStyle(.white.opacity(0.78))
                            .padding(.horizontal, 8)
                            .padding(.vertical, 4)
                            .background(.black.opacity(0.24), in: Capsule())
                            .fixedSize(horizontal: true, vertical: false)
                    }
                    Spacer()
                    if isResolved {
                        Text("RESOLVED")
                            .font(.system(size: text9Size12312, weight: .heavy))
                            .tracking(0.8)
                            .foregroundStyle(.white.opacity(0.78))
                            .padding(.horizontal, 8)
                            .padding(.vertical, 4)
                            .background(.black.opacity(0.24), in: Capsule())
                            .fixedSize(horizontal: true, vertical: false)
                    }
                    // #9387: the hero names ITS OWN outcome's contributors when the
                    // page is verified — one contributor is one source, never a blend.
                    if let label = VerifiedTitlePresentation.heroSourcePill(market, hero: leader) {
                        Text(label.uppercased())
                            .font(.system(size: text9Size12312, weight: .heavy))
                            .tracking(0.8)
                            .foregroundStyle(.white.opacity(0.78))
                            .padding(.horizontal, 8)
                            .padding(.vertical, 4)
                            .background(.black.opacity(0.24), in: Capsule())
                            .fixedSize(horizontal: true, vertical: false)
                    }
                }
                VStack(alignment: .leading, spacing: 6) {
                    if let category = market.llmSportCategory {
                        Text(sportCategoryDisplayName(category).uppercased())
                            .font(.system(size: text9Size12312, weight: .heavy))
                            .tracking(0.8)
                            .foregroundStyle(.white.opacity(0.78))
                            .padding(.horizontal, 8)
                            .padding(.vertical, 4)
                            .background(.black.opacity(0.24), in: Capsule())
                            .fixedSize(horizontal: false, vertical: true)
                    }
                    if isResolved {
                        Text("RESOLVED")
                            .font(.system(size: text9Size12312, weight: .heavy))
                            .tracking(0.8)
                            .foregroundStyle(.white.opacity(0.78))
                            .padding(.horizontal, 8)
                            .padding(.vertical, 4)
                            .background(.black.opacity(0.24), in: Capsule())
                            .fixedSize(horizontal: false, vertical: true)
                    }
                    if let label = VerifiedTitlePresentation.heroSourcePill(market, hero: leader) {
                        Text(label.uppercased())
                            .font(.system(size: text9Size12312, weight: .heavy))
                            .tracking(0.8)
                            .foregroundStyle(.white.opacity(0.78))
                            .padding(.horizontal, 8)
                            .padding(.vertical, 4)
                            .background(.black.opacity(0.24), in: Capsule())
                            .fixedSize(horizontal: false, vertical: true)
                    }
                }
                .frame(maxWidth: .infinity, alignment: .leading)
            }

            Spacer(minLength: 16)

            // Probability + movement
            if heroResultUnknown {
                Text(heroVoided ? SettledResultDisplay698.voidedWords : "Result unknown")
                    .font(.system(size: heroUnknownSize12312, weight: .bold))
                    .foregroundStyle(.white)
                    .fixedSize(horizontal: false, vertical: true)
                    .shadow(color: .black.opacity(0.25), radius: 8, x: 0, y: 3)
            } else if let leader,
                      let heroVerdict = FuturesRungDisplay.verdict(
                          isWinner: leader.isWinner,
                          resolutionSource: leader.resolutionSource,
                          marketResolved: isResolved
                      ) {
                Text(heroVerdict.label)
                    .font(.system(size: heroVerdictSize12312, weight: .black))
                    .foregroundStyle(.white)
                    .minimumScaleFactor(0.72)
                    .shadow(color: .black.opacity(0.25), radius: 8, x: 0, y: 3)
            } else if let leader, let prob = leader.probability {
                let resolvedNumber = percentNumber(prob * 100, renderedPercent: heroPercent)
                let heroNumber = MarketChanceLabel14518.heroPercentNumber(
                    probability: prob,
                    renderedPercent: heroPercent,
                    isResolved: isResolved,
                    resolvedNumber: resolvedNumber
                )
                let heroChanceRow = HStack(alignment: .firstTextBaseline, spacing: 6) {
                    Text("\(heroNumber)%")
                        .font(.system(size: heroChanceSize12312, weight: .black).monospacedDigit())
                    if !isResolved {
                        Text(MarketChanceLabel14518.unitWord)
                            .font(.title3.weight(.bold))
                            .foregroundStyle(.white.opacity(0.92))
                    }
                }
                .minimumScaleFactor(0.65)
                .lineLimit(1)
                .foregroundStyle(.white)
                .shadow(color: .black.opacity(0.25), radius: 8, x: 0, y: 3)
                .accessibilityElement(children: .combine)
                .accessibilityLabel(
                    MarketChanceLabel14518.heroAccessibilityLabel(
                        probability: prob,
                        renderedPercent: heroPercent,
                        isResolved: isResolved
                    )
                )

                ViewThatFits(in: .horizontal) {
                    HStack(alignment: .bottom, spacing: 10) {
                        // #5899: the 52pt figure said `0%` for a leader the venue
                        // prices at 0.05%, three scrolls above `<1%` on every
                        // other row of the same market.
                        // #14518 (592: A): follow active hero percents with "chance"
                        // on the same baseline.
                        heroChanceRow

                        detailMovementBadge(leader.probabilityChange24h)
                            .padding(.bottom, 8)
                    }
                    VStack(alignment: .leading, spacing: 6) {
                        heroChanceRow
                        detailMovementBadge(leader.probabilityChange24h)
                    }
                }

                Text(leader.name)
                    .font(.headline.weight(.bold))
                    .foregroundStyle(.white.opacity(0.92))
                    .minimumScaleFactor(0.92)
                    .fixedSize(horizontal: false, vertical: true)

                if SettledResultDisplay698.heroWearsWinnerBadge(leader, in: market) {
                    Text("Winner")
                        .font(.system(size: text10Size12312, weight: .bold))
                        .foregroundStyle(.white)
                        .padding(.horizontal, 8)
                        .padding(.vertical, 3)
                        .background(DS.emerald.opacity(0.6), in: Capsule())
                }
            } else if !isResolved && market.loneQuoteWithheldOutcomeId != nil {
                Text(ExternalSurfaceProbabilityFormat.missingProbabilityText)
                    .font(.headline)
                    .foregroundStyle(.white)
            }

            // Market name — larger and bolder
            Text(market.name)
                .font(.system(size: heroTitleSize12312, weight: .bold))
                .foregroundStyle(.white)
                .fixedSize(horizontal: false, vertical: true)

            // Share button
            ShareLink(
                item: URL(string: futuresShareURL(marketId, surface: .page)) ?? bainLuckFallbackURL,
                subject: Text(market.name),
                message: Text(shareMessage)
            ) {
                Label("Share", systemImage: "square.and.arrow.up")
                    .font(.system(size: text12Size12312, weight: .semibold))
                    .foregroundStyle(.white)
                    .padding(.horizontal, 12)
                    .padding(.vertical, 6)
                    .background(.white.opacity(0.20), in: Capsule())
            }
            .recordsShareOpened { recordShareOpened() }
            .padding(.top, 2)
        }
        .padding(14)
        .frame(
            maxWidth: .infinity,
            minHeight: FuturesHero.detailPageMinimumHeight,
            alignment: .bottomLeading
        )
        .background { heroBackground(market: market) }
        .clipShape(RoundedRectangle(cornerRadius: 18))
    }

    private func heroBackground(market: FuturesMarketDetail) -> some View {
        FuturesHeroBackground(imageURL: market.imageUrl, category: market.llmSportCategory)
    }

    /// #6931: the arrow carries the direction, so the number is a magnitude — and
    /// it is the SHARED magnitude. This badge used to round to an integer while the
    /// chart's participant table three inches below drew the same field to one
    /// decimal: `0.005` printed `↑1%` up here and `+0.5%` down there, in one frame.
    /// The gate is `abs >= 0.005`, so the doubling landed on the smallest move the
    /// badge is ever allowed to show.
    ///
    /// The gate and the string are both `futuresHeroMoveText`'s, so a test asserts
    /// what this badge says instead of scanning for how it says it.
    @ViewBuilder
    private func detailMovementBadge(_ change: Double?) -> some View {
        if let m = change, let text = futuresHeroMoveText(m) {
            let up = m > 0
            HStack(spacing: 2) {
                Image(systemName: up ? "arrow.up" : "arrow.down")
                    .font(.system(size: glyph7Size12312, weight: .black))
                Text(text)
                    .font(.system(size: text10Size12312, weight: .bold).monospacedDigit())
            }
            .foregroundStyle(.white)
            .padding(.horizontal, 5)
            .padding(.vertical, 2)
            .background((up ? DS.emerald : DS.danger).opacity(0.5))
            .clipShape(Capsule())
        }
    }

    // MARK: - Metadata Section

    private func metadataSection(_ market: FuturesMarketDetail) -> some View {
        let isResolved = market.status == "resolved"

        return VStack(alignment: .leading, spacing: 12) {
            if let desc = market.description, !desc.isEmpty {
                Text(desc)
                    .font(.subheadline)
                    .foregroundStyle(DS.textSecondary)
                    .fixedSize(horizontal: false, vertical: true)
            }

            // Info rows — structured vertical layout for clarity
            VStack(alignment: .leading, spacing: 8) {
                // Status row
                if let status = market.status {
                    HStack(spacing: 6) {
                        Image(systemName: "circle.fill")
                            .font(.system(size: glyph6Size12312))
                            .foregroundStyle(
                                isResolved ? DS.textMuted :
                                (status == "active" || status == "open") ? DS.emerald : DS.textMuted
                            )
                        Text("Status")
                            .font(.system(size: text12Size12312, weight: .medium))
                            .foregroundStyle(DS.textMuted)
                        Text(status.capitalized)
                            .font(.system(size: text12Size12312, weight: .semibold))
                            .foregroundStyle(
                                isResolved ? DS.textMuted :
                                (status == "active" || status == "open") ? DS.emerald : DS.textSecondary
                            )
                    }
                }

                // Source row. #9387: on a verified page this is the HERO
                // outcome's contributors; the market-wide union gets its own
                // row only when it says something more.
                let heroSources = VerifiedTitlePresentation.heroContributors(
                    market, hero: futuresDetailHeroOutcome(market))
                if let sources = heroSources ?? market.source.map({ [$0] }) {
                    HStack(spacing: 6) {
                        Image(systemName: "building.2")
                            .font(.system(size: text9Size12312))
                            .foregroundStyle(DS.textMuted)
                            .frame(minWidth: iconColumnWidth12312, alignment: .center)
                        Text(sources.count > 1 ? "Sources" : "Source")
                            .font(.system(size: text12Size12312, weight: .medium))
                            .foregroundStyle(DS.textMuted)
                        ForEach(sources, id: \.self) { SourceChip(source: $0) }
                    }
                }
                if let heroSources,
                   let union = VerifiedTitlePresentation.marketContributors(market),
                   Set(union) != Set(heroSources) {
                    HStack(spacing: 6) {
                        Image(systemName: "square.stack.3d.up")
                            .font(.system(size: text9Size12312))
                            .foregroundStyle(DS.textMuted)
                            .frame(minWidth: iconColumnWidth12312, alignment: .center)
                        Text("Venues")
                            .font(.system(size: text12Size12312, weight: .medium))
                            .foregroundStyle(DS.textMuted)
                        ForEach(union, id: \.self) { SourceChip(source: $0) }
                    }
                }

                // Outcomes count
                HStack(spacing: 6) {
                    Image(systemName: "list.bullet")
                        .font(.system(size: text9Size12312))
                        .foregroundStyle(DS.textMuted)
                        .frame(minWidth: iconColumnWidth12312, alignment: .center)
                    Text("Outcomes")
                        .font(.system(size: text12Size12312, weight: .medium))
                        .foregroundStyle(DS.textMuted)
                    Text("\(market.outcomes.count)")
                        .font(.system(size: text12Size12312, weight: .semibold, design: .monospaced))
                        .foregroundStyle(DS.textSecondary)
                }

                // Commence time — only when it falls before the resolve instant
                // (#9107: Kalshi's commence_time is a close stamp, and printed
                // "Starts Oct 25, 2027" over "Resolves Oct 25, 2026").
                // Printed through `CalendarDeadline`, like Resolves below (#10246:
                // a UTC-midnight start read "Sep 30" for an Oct 1 tournament).
                if let text = FuturesStartDate.label(
                    commenceTime: market.commenceTime,
                    resolutionDate: market.resolutionDate
                ) {
                    HStack(spacing: 6) {
                        Image(systemName: "calendar")
                            .font(.system(size: text9Size12312))
                            .foregroundStyle(DS.textMuted)
                            .frame(minWidth: iconColumnWidth12312, alignment: .center)
                        Text("Starts")
                            .font(.system(size: text12Size12312, weight: .medium))
                            .foregroundStyle(DS.textMuted)
                        Text(text)
                            .font(.system(size: text12Size12312, weight: .semibold, design: .monospaced))
                            .foregroundStyle(DS.textSecondary)
                            .fixedSize(horizontal: false, vertical: true)
                    }
                }

                // Resolution date — a "by end of <period>" deadline is a CALENDAR
                // DATE serialised as UTC midnight, and localising it printed the
                // day before for every reader west of UTC (#4081: this row read
                // "Resolves Dec 30, 2026" on a market resolving 2026-12-31). A
                // real intraday deadline is still an instant and still local;
                // `CalendarDeadline` is what tells them apart.
                if let text = CalendarDeadline.format(market.resolutionDate, style: .monthDayYear) {
                    HStack(spacing: 6) {
                        Image(systemName: "flag.checkered")
                            .font(.system(size: text9Size12312))
                            .foregroundStyle(DS.textMuted)
                            .frame(minWidth: iconColumnWidth12312, alignment: .center)
                        Text("Resolves")
                            .font(.system(size: text12Size12312, weight: .medium))
                            .foregroundStyle(DS.textMuted)
                        Text(text)
                            .font(.system(size: text12Size12312, weight: .semibold, design: .monospaced))
                            .foregroundStyle(DS.textSecondary)
                            .fixedSize(horizontal: false, vertical: true)
                    }
                } else if let resolution = market.resolutionDate {
                    // Fallback: show the RelativeTimeText if asDate parsing fails
                    HStack(spacing: 6) {
                        Image(systemName: "flag.checkered")
                            .font(.system(size: text9Size12312))
                            .foregroundStyle(DS.textMuted)
                            .frame(minWidth: iconColumnWidth12312, alignment: .center)
                        Text("Resolves")
                            .font(.system(size: text12Size12312, weight: .medium))
                            .foregroundStyle(DS.textMuted)
                        RelativeTimeText(dateString: resolution)
                    }
                }

                // Last updated — the age of the PRICES this page draws, never
                // the moment the market ROW was touched (#6018; the reasoning,
                // the production measurements and the floor-not-ceiling rule
                // are in `Utilities/FuturesPriceAge`). `nil` renders nothing:
                // there is no fall back to `market.updatedAt`, which is the
                // wrong clock in both directions.
                if let date = FuturesPriceAge.pricesAsOf(market.outcomes) {
                    HStack(spacing: 6) {
                        Image(systemName: "clock")
                            .font(.system(size: text9Size12312))
                            .foregroundStyle(DS.textMuted)
                            .frame(minWidth: iconColumnWidth12312, alignment: .center)
                        Text("Updated")
                            .font(.system(size: text12Size12312, weight: .medium))
                            .foregroundStyle(DS.textMuted)
                        Text("\(date, format: .dateTime.month(.abbreviated).day().hour().minute()) \(clockZoneLabel(for: date))")
                            .font(.system(size: text12Size12312, weight: .semibold, design: .monospaced))
                            .foregroundStyle(DS.textMuted)
                            .fixedSize(horizontal: false, vertical: true)
                    }
                }
            }

            // Where the probabilities came from. The noun follows what the sources
            // actually ARE — a model is named, not counted as a sportsbook (#4135).
            if let attribution = SourceLabels.attribution(for: market.bookmakers ?? []) {
                let chips = SourceLabels.sportsbookChips(for: market.bookmakers ?? [])
                VStack(alignment: .leading, spacing: 6) {
                    Divider()
                        .overlay(DS.border)
                    Text(attribution)
                        .font(.system(size: text11Size12312, weight: .medium))
                        .foregroundStyle(DS.textMuted)
                        .fixedSize(horizontal: false, vertical: true)
                    if !chips.isEmpty {
                        ScrollView(.horizontal, showsIndicators: false) {
                            HStack(spacing: 6) {
                                // Keyed by position, not by name: two keys can map
                                // to one brand (`caesars`, `williamhill_us`), and a
                                // duplicated ForEach id is undefined behaviour.
                                ForEach(Array(chips.enumerated()), id: \.offset) { _, name in
                                    Text(name)
                                        .font(.system(size: text10Size12312, weight: .medium))
                                        .padding(.horizontal, 8)
                                        .padding(.vertical, 3)
                                        .background(DS.trackBg)
                                        .clipShape(Capsule())
                                        .foregroundStyle(DS.textSecondary)
                                }
                            }
                        }
                    }
                }
            }
        }
        .padding(16)
        .background(DS.cardBg)
        .clipShape(RoundedRectangle(cornerRadius: 12))
        .overlay(RoundedRectangle(cornerRadius: 12).stroke(DS.border, lineWidth: 0.5))
    }

    // MARK: - Category Color

    private func categoryColor(_ market: FuturesMarketDetail) -> Color {
        switch market.llmSportCategory?.lowercased() {
        case "basketball": return DS.amber
        case "football": return DS.emerald
        case "baseball": return DS.danger
        case "hockey": return DS.blue
        case "soccer": return DS.emerald
        case "golf": return DS.emerald
        case "tennis": return DS.amber
        case "mma", "boxing": return DS.danger
        case "politics": return DS.purple
        case "entertainment": return Color(red: 0.75, green: 0.15, blue: 0.83)
        case "crypto": return DS.amber
        default: return DS.blue
        }
    }

    // MARK: - Outcomes

    @ViewBuilder
    private func outcomesSection(_ market: FuturesMarketDetail) -> some View {
        if let emptyOptionsMessage = FuturesAtlasPresentation11666.emptyOptionsMessage(for: market) {
            Text(emptyOptionsMessage)
                .font(.subheadline)
                .foregroundStyle(DS.textSecondaryReadable)
                .fixedSize(horizontal: false, vertical: true)
                .frame(maxWidth: .infinity, alignment: .leading)
                .padding(14)
                .background(DS.cardBg)
                .clipShape(RoundedRectangle(cornerRadius: 12))
                .overlay(
                    RoundedRectangle(cornerRadius: 12)
                        .stroke(DS.border, lineWidth: 0.5)
                )
                .accessibilityIdentifier("futures-no-options-note-legacy-13916")
        } else {
            outcomesListSection(market)
        }
    }

    private func outcomesListSection(_ market: FuturesMarketDetail) -> some View {
        let color = categoryColor(market)
        let isNumerical = NumericalMarketScaleOrder228.isNumericalScale(
            labels: market.outcomes.map(\.name),
            explicitSortKeys: market.outcomes.map(\.sortKey),
            marketType: market.marketType,
            totalOutcomeCount: market.outcomes.count
        )
        let activeSortField: FuturesSortField = (!userSelectedSort && isNumerical) ? .value : sortField
        let activeAscending: Bool = (!userSelectedSort && isNumerical) ? true : sortAscending
        let sorted = sortedOutcomes(
            market.outcomes,
            marketType: market.marketType,
            field: activeSortField,
            ascending: activeAscending
        )
        // Decided over the SERVED field, not `sorted` — re-sorting the table must
        // move rows without repricing them (#8097).
        let percents = futuresDetailRenderedPercents(market.outcomes)
        let isResolved = market.status == "resolved"
        let folded = isResolved ? [] : sorted.filter { outcome in
            let isOut = FuturesAtlasPresentation11666.isSettledOutOnOpenMarket(outcome, isResolved: false)
            let value = FuturesDetailRowValue.of(
                outcome, marketStatus: market.status, marketSource: market.source
            )
            return !isOut && value == .none
                && outcome.openProbabilityBound(marketStatus: market.status) == nil
        }
        let foldedIds = Set(folded.map(\.id))
        let listed = sorted.filter { !foldedIds.contains($0.id) }
        let displayed = showAllOutcomes ? listed : Array(listed.prefix(25))
        let hasMore = listed.count > 25
        let availableSortFields: [FuturesSortField] = isNumerical
            ? [.value, .probability, .change, .name]
            : [.probability, .change, .name]
        let showsRank = !(isNumerical && activeSortField == .value)
        let modalLeaderId = isNumerical ? futuresDetailHeroOutcome(market)?.id : listed.first?.id

        return VStack(alignment: .leading, spacing: 10) {
            ViewThatFits(in: .horizontal) {
                HStack(spacing: 6) {
                    Image(systemName: "chart.bar.fill")
                        .font(.system(size: text12Size12312))
                        .foregroundStyle(DS.textMuted)
                    Text("All Outcomes")
                        .font(.system(size: body15Size12312, weight: .semibold))
                        .foregroundStyle(DS.textPrimary)
                        .fixedSize(horizontal: true, vertical: false)
                    Spacer()
                    if hasMore {
                        Button(showAllOutcomes ? "Show less" : "Show all \(listed.count)") {
                            ReduceMotionSupport.withMotion(.easeInOut(duration: 0.2), reduceMotion: accessibilityReduceMotion) {
                                showAllOutcomes.toggle()
                            }
                        }
                        .font(.system(size: text12Size12312, weight: .medium))
                        .foregroundStyle(DS.emerald)
                        .fixedSize(horizontal: true, vertical: false)
                    }
                }
                VStack(alignment: .leading, spacing: 6) {
                    HStack(spacing: 6) {
                        Image(systemName: "chart.bar.fill")
                            .font(.system(size: text12Size12312))
                            .foregroundStyle(DS.textMuted)
                        Text("All Outcomes")
                            .font(.system(size: body15Size12312, weight: .semibold))
                            .foregroundStyle(DS.textPrimary)
                            .fixedSize(horizontal: false, vertical: true)
                    }
                    if hasMore {
                        Button(showAllOutcomes ? "Show less" : "Show all \(listed.count)") {
                            ReduceMotionSupport.withMotion(.easeInOut(duration: 0.2), reduceMotion: accessibilityReduceMotion) {
                                showAllOutcomes.toggle()
                            }
                        }
                        .font(.system(size: text12Size12312, weight: .medium))
                        .foregroundStyle(DS.emerald)
                    }
                }
                .frame(maxWidth: .infinity, alignment: .leading)
            }

            // Sort controls
            ScrollView(.horizontal, showsIndicators: false) {
                HStack(spacing: 6) {
                    ForEach(availableSortFields, id: \.self) { field in
                        sortChip(field, activeField: activeSortField, activeAscending: activeAscending)
                    }
                }
            }

            let pricedDisplayedCount = displayed.filter {
                if case .price = FuturesDetailRowValue.of(
                    $0, marketStatus: market.status, marketSource: market.source
                ) {
                    return true
                }
                return false
            }.count
            if MarketChanceLabel14518.showsOutcomeColumnHeading(
                pricedOutcomeCount: pricedDisplayedCount,
                isResolved: market.status == "resolved"
            ) {
                HStack {
                    Spacer(minLength: 0)
                    Text(MarketChanceLabel14518.outcomeColumnHeading)
                        .font(.caption.weight(.semibold))
                        .foregroundStyle(DS.textSecondaryReadable)
                        .lineLimit(1)
                        .accessibilityAddTraits(.isHeader)
                }
            }

            ForEach(Array(displayed.enumerated()), id: \.element.id) { index, outcome in
                outcomeRow(
                    outcome,
                    rank: index + 1,
                    showsRank: showsRank,
                    color: color,
                    leaderId: modalLeaderId,
                    percent: percents[outcome.id],
                    marketStatus: market.status,
                    marketSource: market.source
                )
                if index < displayed.count - 1 {
                    Divider()
                        .overlay(DS.border)
                }
            }

            if hasMore && !showAllOutcomes {
                Button {
                    ReduceMotionSupport.withMotion(.easeInOut(duration: 0.2), reduceMotion: accessibilityReduceMotion) {
                        showAllOutcomes = true
                    }
                } label: {
                    Text("Show \(listed.count - 25) more outcomes")
                        .font(.system(size: text13Size12312, weight: .medium))
                        .foregroundStyle(DS.textSecondary)
                        .fixedSize(horizontal: false, vertical: true)
                        .frame(maxWidth: .infinity)
                        .padding(.vertical, 10)
                }
                .overlay(
                    RoundedRectangle(cornerRadius: 8)
                        .stroke(DS.border, lineWidth: 1)
                )
            }

            NoRecentProbabilityOutcomes(names: folded.map(\.name), hasListedOutcomes: !listed.isEmpty)
        }
        .padding(16)
        .background(DS.cardBg)
        .clipShape(RoundedRectangle(cornerRadius: 12))
        .overlay(RoundedRectangle(cornerRadius: 12).stroke(DS.border, lineWidth: 0.5))
    }

    private func sortChip(_ field: FuturesSortField, activeField: FuturesSortField, activeAscending: Bool) -> some View {
        let isActive = activeField == field
        return Button {
            userSelectedSort = true
            if activeField == field {
                sortField = field
                sortAscending = !activeAscending
            } else {
                sortField = field
                sortAscending = (field == .name || field == .value)
            }
        } label: {
            HStack(spacing: 3) {
                Text(field.rawValue)
                    .font(.system(size: text11Size12312, weight: .medium))
                if isActive {
                    Image(systemName: activeAscending ? "chevron.up" : "chevron.down")
                        .font(.system(size: glyph8Size12312, weight: .bold))
                }
            }
            .padding(.horizontal, 10)
            .padding(.vertical, 6)
            .background(isActive ? DS.emerald.opacity(0.12) : DS.trackBg)
            .foregroundStyle(isActive ? DS.emerald : DS.textSecondary)
            .clipShape(Capsule())
        }
    }

    private func sortedOutcomes(
        _ outcomes: [FuturesOutcome],
        marketType: String?,
        field: FuturesSortField,
        ascending: Bool
    ) -> [FuturesOutcome] {
        if field == .value,
           let keys = NumericalMarketScaleOrder228.scaleKeys(
               for: outcomes.map(\.name),
               explicitSortKeys: outcomes.map(\.sortKey),
               marketType: marketType,
               totalOutcomeCount: outcomes.count
           ) {
            let ordered = outcomes.indices.sorted { lhs, rhs in
                if keys[lhs] != keys[rhs] {
                    return ascending ? (keys[lhs] < keys[rhs]) : (keys[lhs] > keys[rhs])
                }
                return lhs < rhs
            }
            return ordered.map { outcomes[$0] }
        }
        return outcomes.sorted { a, b in
            let comparison: ComparisonResult
            switch field {
            case .value, .probability:
                comparison = compareOptionalDoubles(a.probability, b.probability)
            case .change:
                comparison = compareOptionalDoubles(a.probabilityChange24h, b.probabilityChange24h)
            case .name:
                comparison = a.name.localizedCompare(b.name)
            }

            if comparison != .orderedSame {
                return ascending ? comparison == .orderedAscending : comparison == .orderedDescending
            }

            let nameComparison = a.name.localizedCompare(b.name)
            if nameComparison != .orderedSame {
                return nameComparison == .orderedAscending
            }
            return a.id < b.id
        }
    }

    private func compareOptionalDoubles(_ lhs: Double?, _ rhs: Double?) -> ComparisonResult {
        switch (lhs, rhs) {
        case let (lhs?, rhs?):
            if lhs < rhs { return .orderedAscending }
            if lhs > rhs { return .orderedDescending }
            return .orderedSame
        case (.some, .none):
            return .orderedDescending
        case (.none, .some):
            return .orderedAscending
        case (.none, .none):
            return .orderedSame
        }
    }

    /// `percent` is the card-level decision for THIS outcome (#8097). It is the
    /// only thing printed; `probability` still drives the bar and the colour,
    /// because a length and a hue are not printed numbers and moving them by up
    /// to half a point would buy a reader nothing.
    private func outcomeRow(
        _ outcome: FuturesOutcome,
        rank: Int,
        showsRank: Bool = true,
        color: Color,
        leaderId: Int?,
        percent: Int?,
        marketStatus: String?,
        marketSource: String?
    ) -> some View {
        let isOut = FuturesAtlasPresentation11666.isSettledOutOnOpenMarket(outcome, isResolved: marketStatus == "resolved")
        let isLeader = !isOut && outcome.id == leaderId
        let probPct = (outcome.probability ?? 0) * 100
        // #10964: a graded row names its result instead of its last quote.
        let value: FuturesDetailRowValue = isOut
            ? .none
            : .of(outcome, marketStatus: marketStatus, marketSource: marketSource)

        return VStack(spacing: 6) {
            if dynamicTypeSize.isAccessibilitySize {
                VStack(alignment: .leading, spacing: 6) {
                    HStack(alignment: .firstTextBaseline, spacing: 6) {
                        if showsRank && !isOut {
                            Text("#\(rank)")
                                .font(.system(size: text13Size12312, weight: .semibold, design: .monospaced))
                                .foregroundStyle(isLeader ? DS.amber : DS.textMuted)
                                .fixedSize(horizontal: true, vertical: false)

                            if let rankChange = outcome.rankChange24h, rankChange != 0 {
                                HStack(spacing: 1) {
                                    Image(systemName: rankChange < 0 ? "arrow.up" : "arrow.down")
                                        .font(.system(size: glyph7Size12312))
                                    Text("\(abs(rankChange))")
                                        .font(.system(size: text9Size12312, weight: .medium))
                                }
                                .foregroundStyle(rankChange < 0 ? DS.emerald : DS.danger)
                                .fixedSize(horizontal: true, vertical: false)
                            }
                        }

                        Text(outcome.name)
                            .font(.system(size: body15Size12312, weight: isLeader ? .semibold : .medium))
                            .foregroundStyle(DS.textPrimary)
                            .fixedSize(horizontal: false, vertical: true)
                        if value == .verdict(.won) {
                            Image(systemName: "checkmark.circle.fill")
                                .font(.system(size: text13Size12312))
                                .foregroundStyle(DS.emerald)
                        }
                    }

                    HStack(alignment: .firstTextBaseline, spacing: 8) {
                        outcomeMovementContent(outcome, value: value)
                        Spacer(minLength: 4)
                        outcomeValueView(
                            value,
                            outcome: outcome,
                            isLeader: isLeader,
                            isOut: isOut,
                            probPct: probPct,
                            percent: percent,
                            marketStatus: marketStatus
                        )
                    }
                }
            } else {
                HStack(alignment: .top) {
                    if showsRank && !isOut {
                        // Rank number
                        Text("#\(rank)")
                            .font(.system(size: text13Size12312, weight: .semibold, design: .monospaced))
                            .foregroundStyle(isLeader ? DS.amber : DS.textMuted)
                            .frame(minWidth: rankColumnWidth12312, alignment: .leading)
                            .fixedSize(horizontal: true, vertical: false)

                        // Rank change indicator
                        if let rankChange = outcome.rankChange24h, rankChange != 0 {
                            HStack(spacing: 1) {
                                Image(systemName: rankChange < 0 ? "arrow.up" : "arrow.down")
                                    .font(.system(size: glyph7Size12312))
                                Text("\(abs(rankChange))")
                                    .font(.system(size: text9Size12312, weight: .medium))
                            }
                            .foregroundStyle(rankChange < 0 ? DS.emerald : DS.danger)
                            .frame(minWidth: rankDeltaWidth12312, alignment: .leading)
                        } else {
                            Spacer().frame(width: rankDeltaWidth12312)
                        }
                    }

                    VStack(alignment: .leading, spacing: 3) {
                        HStack {
                            Text(outcome.name)
                                .font(.system(size: body15Size12312, weight: isLeader ? .semibold : .medium))
                                .foregroundStyle(DS.textPrimary)
                                .fixedSize(horizontal: false, vertical: true)
                            if value == .verdict(.won) {
                                Image(systemName: "checkmark.circle.fill")
                                    .font(.system(size: text13Size12312))
                                    .foregroundStyle(DS.emerald)
                            }
                        }

                        outcomeMovementContent(outcome, value: value)
                    }

                    Spacer()

                    outcomeValueView(
                        value,
                        outcome: outcome,
                        isLeader: isLeader,
                        isOut: isOut,
                        probPct: probPct,
                        percent: percent,
                        marketStatus: marketStatus
                    )
                }
            }

            // Probability bar via DSProbabilityBar
            if case .price = value {
                DSProbabilityBar(
                    value: probPct,
                    maxValue: 100,
                    height: 5,
                    color: isLeader ? color : color.opacity(0.6)
                )
            }
        }
        .padding(.vertical, 6)
    }

    @ViewBuilder
    private func outcomeMovementContent(_ outcome: FuturesOutcome, value: FuturesDetailRowValue) -> some View {
        // A settled row prints its result, never a move (#10964).
        if value.printsMovement {
            HStack(spacing: 8) {
                // L2-48: American moneyline removed — probability only
                // (no-odds thesis: "60% vs 40%", never "-150/+130").
                // 24h movement via DeltaBadge
                if let change = outcome.probabilityChange24h, abs(change) >= 0.005 {
                    DeltaBadge(value: change * 100)
                }
                // #8313: an opening its own odds give to the other side is not printed.
                if let opening = FuturesReadableOpening8313.of(outcome), let current = outcome.probability {
                    let diff = current - opening
                    if abs(diff) >= 0.005 {
                        Text("from \(formatProbability(opening))")
                            .font(.system(size: text11Size12312, design: .monospaced))
                            .foregroundStyle(DS.textMuted)
                            .fixedSize(horizontal: false, vertical: true)
                            .accessibilityLabel("from \(spokenProbabilityText(formatProbability(opening)))")
                    }
                }
            }
        }
    }

    @ViewBuilder
    private func outcomeValueView(
        _ value: FuturesDetailRowValue,
        outcome: FuturesOutcome,
        isLeader: Bool,
        isOut: Bool,
        probPct: Double,
        percent: Int?,
        marketStatus: String?
    ) -> some View {
        switch value {
        case .verdict(let verdict):
            // Search's and the event page's vocabulary: a win in the
            // live accent, a loss muted.
            Text(verdict.label)
                .font(.system(size: rowPercentSize12312, weight: verdict == .won ? .semibold : .regular))
                .foregroundStyle(verdict == .won ? DS.emerald : DS.textSecondary)
                .fixedSize(horizontal: true, vertical: false)
        case .price(let prob):
            // Lead probability via ProbabilityNumber
            if isLeader {
                ProbabilityNumber(
                    value: prob * 100,
                    size: heroUnknownSize12312,
                    color: DS.probColor(prob * 100),
                    renderedPercent: percent
                )
                .fixedSize(horizontal: true, vertical: false)
            } else {
                Text(formatProbability(prob, renderedPercent: percent))
                    .font(.system(size: rowPercentSize12312, weight: .semibold, design: .monospaced))
                    .foregroundStyle(DS.probColor(probPct))
                    .fixedSize(horizontal: true, vertical: false)
                    .accessibilityLabel(spokenProbabilityText(formatProbability(prob, renderedPercent: percent)))
            }
        case .resultUnknown(let lastRecorded):
            // #698: settled, result not known. No Won/Lost, no tint.
            VStack(alignment: .trailing, spacing: 2) {
                Text("Result unknown")
                    .font(.system(size: body15Size12312, weight: .medium))
                    .foregroundStyle(DS.textSecondary)
                if let lastRecorded {
                    Text("Last recorded \(formatProbability(lastRecorded, renderedPercent: percent))")
                        .font(.system(size: text11Size12312, design: .monospaced))
                        .foregroundStyle(DS.textMuted)
                        .accessibilityLabel("Last recorded \(spokenProbabilityText(formatProbability(lastRecorded, renderedPercent: percent)))")
                }
            }
            .multilineTextAlignment(.trailing)
            .fixedSize(horizontal: false, vertical: true)
        case .voided:
            // #12656: called off. No Won/Lost, no last price, no tint.
            Text(SettledResultDisplay698.voidedWords)
                .font(.system(size: body15Size12312, weight: .medium))
                .foregroundStyle(DS.textSecondary)
                .multilineTextAlignment(.trailing)
                .fixedSize(horizontal: false, vertical: true)
        case .none:
            if isOut {
                Text("Out")
                    .font(.system(size: body15Size12312, weight: .medium))
                    .foregroundStyle(DS.textSecondary)
                    .fixedSize(horizontal: true, vertical: false)
            } else if let bound = outcome.openProbabilityBound(marketStatus: marketStatus) {
                Text(bound)
                    .font(.system(size: rowPercentSize12312, weight: .semibold, design: .monospaced))
                    .foregroundStyle(DS.textPrimary)
                    .fixedSize(horizontal: true, vertical: false)
                    .accessibilityLabel(spokenProbabilityText(bound))
            }
        }
    }

    // MARK: - Golf Tournament Dates

    /// Return commence_time as tournament start for golf markets (used for round markers).
    private func golfTournamentStart(_ market: FuturesMarketDetail) -> String? {
        guard market.llmSportCategory?.lowercased() == "golf" else { return nil }
        return market.commenceTime
    }

    /// Derive tournament end from commence_time + 4 days for golf.
    /// Returns nil for non-golf markets.
    private func golfTournamentEnd(_ market: FuturesMarketDetail) -> String? {
        guard market.llmSportCategory?.lowercased() == "golf",
              let startStr = market.commenceTime,
              let startDate = startStr.asDate else { return nil }
        let endDate = Calendar.current.date(byAdding: .day, value: 4, to: startDate)
        return endDate?.ISO8601Format()
    }

}
