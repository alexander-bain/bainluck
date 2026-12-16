import SwiftUI
import Combine
import os

private let logger = Logger(subsystem: "com.bainluck", category: "relatedFutures")

// MARK: - ViewModel

final class RelatedFuturesViewModel: ObservableObject {
    @Published var relatedFutures: RelatedFuturesResponse?
    @Published var loading = true
    @Published var error: String?

    let eventId: Int
    private let suppressUnpreloadedFetch: Bool
    private var refreshTimer: Timer?

    init(eventId: Int, preloaded: RelatedFuturesResponse? = nil, suppressUnpreloadedFetch: Bool = false) {
        self.eventId = eventId
        self.suppressUnpreloadedFetch = suppressUnpreloadedFetch
        if let preloaded {
            self.relatedFutures = preloaded
            self.loading = false
        } else if suppressUnpreloadedFetch {
            self.loading = false
        }
    }

    var isLive: Bool {
        relatedFutures?.eventStatus == "live"
    }

    @MainActor
    func load() async {
        guard relatedFutures == nil, !suppressUnpreloadedFetch else {
            if relatedFutures != nil { configureAutoRefresh() }
            return
        }
        loading = true
        for attempt in 1...2 {
            do {
                relatedFutures = try await APIClient.shared.fetchRelatedFutures(eventId: eventId)
                error = nil
                loading = false
                configureAutoRefresh()
                return
            } catch {
                logger.error("Related futures attempt \(attempt) for event \(self.eventId): \(error)")
                if attempt < 2 {
                    try? await Task.sleep(nanoseconds: 2_000_000_000)
                } else {
                    self.error = error.localizedDescription
                    loading = false
                }
            }
        }
    }

    @MainActor
    func retryLoad() async {
        error = nil
        loading = true
        do {
            relatedFutures = try await APIClient.shared.fetchRelatedFutures(eventId: eventId)
            error = nil
            loading = false
            configureAutoRefresh()
        } catch {
            self.error = error.localizedDescription
            loading = false
            logger.error("Failed to retry related futures for event \(self.eventId): \(error)")
        }
    }

    @MainActor
    func refresh() async {
        do {
            relatedFutures = try await APIClient.shared.fetchRelatedFutures(eventId: eventId)
            error = nil
        } catch {
            logger.error("Failed to refresh related futures for event \(self.eventId): \(error)")
        }
    }

    private func configureAutoRefresh() {
        refreshTimer?.invalidate()
        guard isLive else { return }
        // Refresh every 60 seconds during live games to update box scores
        refreshTimer = Timer.scheduledTimer(withTimeInterval: 60, repeats: true) { [weak self] _ in
            guard let self else { return }
            Task { @MainActor in
                await self.refresh()
            }
        }
    }

    func stopRefresh() {
        refreshTimer?.invalidate()
        refreshTimer = nil
    }
}

// MARK: - Category-to-Tier Mapping (backend display_category → render tier)

private let categoryToTier: [String: Int] = [
    "playoff_path": 1,
    "conference": 2,
    "award": 3,
    "season_stat": 4,
    "game_prop": 5,
    "trade": 7,
    "novelty": 8,
    "ncaa": 4,
    "other": 5,
]

private func effectiveTier(_ f: RelatedFuture) -> Int {
    // Use backend display_category (always provided by the API)
    if let cat = f.displayCategory, let tier = categoryToTier[cat] {
        return tier
    }
    // Fallback to market_tier for edge cases
    if let tier = f.marketTier, tier >= 1, tier <= 5 { return tier }
    return 5
}

private func shortAwardLabel(_ marketName: String, cleanLabel: String? = nil) -> String {
    // Use backend clean label if available
    if let clean = cleanLabel, !clean.isEmpty {
        return clean
    }
    let n = marketName
    if n.range(of: "\\bmvp\\b|most\\s+valuable", options: [.regularExpression, .caseInsensitive]) != nil { return "MVP" }
    if n.range(of: "\\brookie\\s+of\\s+the\\s+year", options: [.regularExpression, .caseInsensitive]) != nil { return "Rookie of the Year" }
    if n.range(of: "\\bdefensive\\s+player", options: [.regularExpression, .caseInsensitive]) != nil { return "DPOY" }
    if n.range(of: "\\bmost\\s+improved", options: [.regularExpression, .caseInsensitive]) != nil { return "Most Improved" }
    if n.range(of: "\\bsixth\\s+man|\\b6th\\s+man", options: [.regularExpression, .caseInsensitive]) != nil { return "6th Man" }
    if n.range(of: "cy\\s*young", options: [.regularExpression, .caseInsensitive]) != nil { return "Cy Young" }
    if n.range(of: "\\bgolden\\s+boot", options: [.regularExpression, .caseInsensitive]) != nil { return "Golden Boot" }
    if n.range(of: "\\bgolden\\s+glove", options: [.regularExpression, .caseInsensitive]) != nil { return "Golden Glove" }
    if n.range(of: "\\bheisman", options: [.regularExpression, .caseInsensitive]) != nil { return "Heisman" }
    if n.range(of: "\\bcoach\\s+of\\s+the\\s+year", options: [.regularExpression, .caseInsensitive]) != nil { return "Coach of the Year" }
    if n.range(of: "rebounds?\\s*per\\s*game\\s*leader", options: [.regularExpression, .caseInsensitive]) != nil { return "Rebounds Leader" }
    if n.range(of: "assists?\\s*per\\s*game\\s*leader", options: [.regularExpression, .caseInsensitive]) != nil { return "Assists Leader" }
    if n.range(of: "points?\\s*per\\s*game\\s*leader|\\bscoring\\s+(leader|title|champion)", options: [.regularExpression, .caseInsensitive]) != nil { return "Scoring Leader" }
    if n.range(of: "\\bhome\\s+run\\s+(leader|king)", options: [.regularExpression, .caseInsensitive]) != nil { return "HR Leader" }
    // Strip league prefix
    let stripped = n.replacingOccurrences(of: "^(NBA|NFL|NHL|MLB|MLS|WNBA|NCAAB|NCAAF)\\s+", with: "", options: .regularExpression)
    return stripped
}

private func extractOpponent(_ marketName: String, teamName: String) -> String {
    var result = marketName
        .replacingOccurrences(of: " - More Markets", with: "", options: .caseInsensitive)
        .replacingOccurrences(of: " - Moneyline", with: "", options: .caseInsensitive)
    let teamWords = teamName.split(separator: " ")
    let shortName = teamWords.last.map(String.init) ?? teamName
    for name in [teamName, shortName] {
        let escaped = NSRegularExpression.escapedPattern(for: name)
        for sep in ["vs\\.?", "\u{2013}", "at"] {
            result = result.replacingOccurrences(of: "^\(escaped)\\s+\(sep)\\s+", with: "", options: .regularExpression)
            result = result.replacingOccurrences(of: "\\s+\(sep)\\s+\(escaped)$", with: "", options: .regularExpression)
        }
    }
    return result.trimmingCharacters(in: .whitespaces)
}

private func extractStatCategory(_ marketName: String) -> String {
    if let range = marketName.range(of: ":\\s*(.+?)$", options: .regularExpression) {
        let match = marketName[range]
        let cleaned = match.replacingOccurrences(of: "^:\\s*", with: "", options: .regularExpression)
        return cleaned.lowercased()
    }
    return "other"
}

private struct StatCategoryConfig {
    let emoji: String
    let label: String
}

private let statCategories: [String: StatCategoryConfig] = [
    "points": .init(emoji: "\u{1F3C0}", label: "Points"),
    "assists": .init(emoji: "\u{1F91D}", label: "Assists"),
    "rebounds": .init(emoji: "\u{1F4AA}", label: "Rebounds"),
    "steals": .init(emoji: "\u{1F590}", label: "Steals"),
    "blocks": .init(emoji: "\u{1F6AB}", label: "Blocks"),
    "three pointers": .init(emoji: "\u{1F3AF}", label: "3-Pointers"),
    "turnovers": .init(emoji: "\u{1F504}", label: "Turnovers"),
    "strikeouts": .init(emoji: "\u{26BE}", label: "Strikeouts"),
    "goals": .init(emoji: "\u{26BD}", label: "Goals"),
    "touchdowns": .init(emoji: "\u{1F3C8}", label: "TDs"),
    "passing yards": .init(emoji: "\u{1F3AF}", label: "Pass Yds"),
    "rushing yards": .init(emoji: "\u{1F3C3}", label: "Rush Yds"),
    "receiving yards": .init(emoji: "\u{1F4E1}", label: "Rec Yds"),
    "double doubles": .init(emoji: "\u{270C}", label: "Double-Doubles"),
    "triple doubles": .init(emoji: "\u{1F525}", label: "Triple-Doubles"),
]

private func getStatConfig(_ category: String) -> StatCategoryConfig {
    if let config = statCategories[category] { return config }
    for (key, config) in statCategories {
        if category.contains(key) || key.contains(category) { return config }
    }
    return StatCategoryConfig(emoji: "\u{1F4CA}", label: category.capitalized)
}

/// Build a readable label for game market outcomes.
/// "Paul Goldschmidt: 3+" is meaningless — include the market context.
private func gameMarketLabel(_ f: RelatedFuture) -> String {
    let outcome = f.outcomeName
    let market = f.cleanLabel ?? f.marketName

    // If the outcome already includes the team/matchup context, use it directly
    if outcome.count > 20 { return outcome }

    // Otherwise, combine: "Spread: NYY wins by 1.5+"
    // Strip the matchup prefix from the market name for brevity
    let shortMarket = market
        .replacingOccurrences(of: #"^[^:]+:\s*"#, with: "", options: .regularExpression)

    if shortMarket.isEmpty || shortMarket == market {
        return "\(outcome) (\(market))"
    }
    return "\(shortMarket): \(outcome)"
}

// These three are `internal` rather than `private` so `@testable import` can pin
// them: they decide what a priceless row claims about itself, and that claim is
// the whole point of the class guard in `MissingProbabilityRenderTests`.

/// A row with no price is not clinched — `?? 0` is the safe default here.
func isClinched(_ f: RelatedFuture) -> Bool {
    (f.probability ?? 0) >= 0.995
}

/// ...and it is not eliminated either, hence the deliberately opposite `?? 1`.
/// Both defaults answer "we cannot say", which is correct for a boolean; the
/// text below is where "we cannot say" has to stop being rendered as a number.
func isEliminated(_ f: RelatedFuture) -> Bool {
    (f.probability ?? 1) <= 0.005
}

func relatedFutureVerdict(_ f: RelatedFuture) -> OutcomeVerdict? {
    FuturesRungDisplay.verdict(
        isWinner: f.isWinner,
        resolutionSource: f.resolutionSource,
        marketResolved: false
    )
}

func relatedFutureDisplayText(_ f: RelatedFuture) -> String {
    FuturesRungDisplay.value(
        isWinner: f.isWinner,
        resolutionSource: f.resolutionSource,
        marketResolved: false,
        probability: f.probability
    )?.text ?? "—"
}

func settledProbabilityText(_ f: RelatedFuture) -> String {
    if let graded = relatedFutureVerdict(f) {
        return graded.label
    }
    if isClinched(f) { return "✓" }
    if isEliminated(f) { return belowOnePercent }
    return formatProbabilityOrDash(f.probability)
}

private func sourceLabel(_ source: String?) -> String? {
    SourceLabels.cardFaceLabel(for: source)
}

private func sourceColor(_ source: String?) -> Color {
    switch source {
    case "polymarket": return .blue
    case "kalshi": return Color(hex: "#22c55e")
    case "odds_api": return Color(hex: "#d97706")
    default: return .gray
    }
}

// L2-48: formatOdds (American moneyline) removed — probability only (no-odds thesis).

// MARK: - Playoff Stage Classification
// Playoff stage classification is now computed server-side in
// market_label_normalization.py:compute_playoff_stage() and returned
// as playoffStage, playoffStageType, and stageOrder fields.

private struct PlayoffStage {
    let name: String
    let probability: Double
    let order: Int
    let marketId: Int
    let source: String?
    var isDone: Bool { probability >= 0.99 }
}

private func buildPlayoffStages(_ futures: [RelatedFuture]) -> [PlayoffStage] {
    var stages: [PlayoffStage] = []
    for f in futures {
        guard let prob = f.probability else { continue }
        // Use server-computed playoff stage fields
        let name = f.playoffStage ?? f.cleanLabel ?? f.marketName
        let order = f.stageOrder ?? 3
        stages.append(PlayoffStage(name: name, probability: prob, order: order, marketId: f.marketId, source: f.source))
    }
    stages.sort { $0.order < $1.order }
    var deduped: [String: PlayoffStage] = [:]
    for s in stages {
        if let existing = deduped[s.name] {
            if s.probability > existing.probability { deduped[s.name] = s }
        } else {
            deduped[s.name] = s
        }
    }
    return deduped.values.sorted { $0.order < $1.order }
}


private func extractTradePlayer(_ marketName: String) -> String {
    // "Devin Booker's Next Team" → "Devin Booker"
    // "Jimmy Butler' Next Team" → "Jimmy Butler"
    let suffixes = ["'s Next Team", "' Next Team", "'s next destination", "' next destination"]
    let lower = marketName.lowercased()
    for suffix in suffixes {
        if let range = lower.range(of: suffix.lowercased()) {
            let player = String(marketName[marketName.startIndex..<range.lowerBound])
                .trimmingCharacters(in: .whitespaces)
            if !player.isEmpty { return player }
        }
    }
    return marketName
}

// MARK: - Categorize Futures (V6)

private struct CategorizedFutures {
    var championships: [RelatedFuture] = []
    var awards: [RelatedFuture] = []
    var statLeaders: [RelatedFuture] = []
    var seasonStats: [RelatedFuture] = []
    var games: [RelatedFuture] = []
    var statProps: [RelatedFuture] = []
    var trades: [RelatedFuture] = []
    var novelty: [RelatedFuture] = []
    var other: [RelatedFuture] = []
}

private let divisionPlayoffPattern = try! NSRegularExpression(
    pattern: "division|playoff|postseason|play[- ]?in|make.*playoffs|#1\\s+seed|best\\s+record|worst\\s+record|east\\s+winner|west\\s+winner|central\\s+winner|north\\s+winner|south\\s+winner|atlantic\\s+winner|pacific\\s+winner|\\b[NAEW][LFC]\\s+\\w+\\s+winner",
    options: .caseInsensitive
)

private let statLeaderPattern = try! NSRegularExpression(
    pattern: "leader|\\bleads?\\b|per\\s+game|batting\\s+average|earned\\s+run|home\\s+run.*leader",
    options: .caseInsensitive
)

private func isDivisionOrPlayoff(_ f: RelatedFuture) -> Bool {
    let text = f.cleanLabel ?? f.marketName
    let range = NSRange(text.startIndex..., in: text)
    return divisionPlayoffPattern.firstMatch(in: text, range: range) != nil
}

private func isStatLeader(_ f: RelatedFuture) -> Bool {
    let text = f.cleanLabel ?? f.marketName
    let range = NSRange(text.startIndex..., in: text)
    return statLeaderPattern.firstMatch(in: text, range: range) != nil
}

private func categorizeFutures(_ futures: [RelatedFuture]) -> CategorizedFutures {
    var cats = CategorizedFutures()
    for f in futures {
        let tier = effectiveTier(f)

        // Reclassify stat leader markets that backend incorrectly tags as championship
        if isStatLeader(f) && (tier == 1 || tier == 2 || f.displayCategory == "championship") {
            cats.statLeaders.append(f)
            continue
        }

        switch tier {
        case 1, 2: cats.championships.append(f)
        case 3: cats.awards.append(f)
        case 4:
            if isDivisionOrPlayoff(f) {
                cats.championships.append(f)
            } else if isStatLeader(f) {
                cats.statLeaders.append(f)
            } else {
                cats.seasonStats.append(f)
            }
        case 5: cats.games.append(f)
        case 6: cats.statProps.append(f)
        case 7: cats.trades.append(f)
        case 8: cats.novelty.append(f)
        default: cats.other.append(f)
        }
    }
    return cats
}

// MARK: - Side of a future (#8684)

/// Which team's list the server filed a future under.
enum RelatedFutureSide: Equatable, Sendable { case away, home }

/// #8684: a future's side is the list the server filed it in — never a test on
/// its outcome name. An award's outcome is a PLAYER ("Logan Webb"), whose name
/// contains no team, so `outcomeName.contains("Giants")` sent every Giants
/// player under the Dodgers header. An outcome filed in both lists stays on the
/// away side, the order the merged list has always been drawn in.
func relatedFutureSides(away: [RelatedFuture], home: [RelatedFuture]) -> [Int: RelatedFutureSide] {
    var sides: [Int: RelatedFutureSide] = [:]
    for f in home { sides[f.outcomeId] = .home }
    for f in away { sides[f.outcomeId] = .away }
    return sides
}

typealias AwardPlayerGroup = (name: String, awards: [(label: String, prob: Double, future: RelatedFuture)])

/// The AWARDS rows: one per player, strongest award first, split by the side
/// each award was filed on (#8684). An outcome that arrives twice is counted once.
func awardPlayerGroups(
    _ awards: [RelatedFuture],
    sides: [Int: RelatedFutureSide]
) -> (away: [AwardPlayerGroup], home: [AwardPlayerGroup]) {
    func group(_ side: RelatedFutureSide) -> [AwardPlayerGroup] {
        var order: [String] = []
        var map: [String: [(label: String, prob: Double, future: RelatedFuture)]] = [:]
        var seen: Set<Int> = []
        for a in awards where (sides[a.outcomeId] ?? .away) == side && seen.insert(a.outcomeId).inserted {
            let entry = (label: shortAwardLabel(a.marketName, cleanLabel: a.cleanLabel), prob: a.probability ?? 0, future: a)
            map[a.outcomeName, default: []].append(entry)
            if !order.contains(a.outcomeName) { order.append(a.outcomeName) }
        }
        return order
            .map { (name: $0, awards: map[$0]!.sorted { $0.prob > $1.prob }) }
            .sorted { $0.awards.first?.prob ?? 0 > $1.awards.first?.prob ?? 0 }
    }
    return (away: group(.away), home: group(.home))
}

// MARK: - Whose chance a Season Outlook row is (#8902)

/// #8902: the player a SEASON OUTLOOK row belongs to, or nil when the row is
/// the team's own. The tile printed only the market label and the number, so a
/// per-player row that lands there — "NL Reliever of the Year Winner?", served
/// `season_stat` with outcome "Tanner Scott" — read as "NL Reliever of the Year
/// 3%" under the Dodgers, the team's chance. The server marks nothing, so the
/// test is on the outcome: a team row names its team ("Washington Capitals",
/// "Chicago WS", "Carolina") and shares a word with it; a player's name shares
/// none. Answers, lines and abbreviations ("Yes", "Over 92.5", "LAD") are
/// never a name — a player takes two words, so a mononym stays unnamed.
func seasonOutlookPlayerName(_ future: RelatedFuture, teamName: String) -> String? {
    func words(_ s: String) -> [String] {
        s.folding(options: [.caseInsensitive, .diacriticInsensitive], locale: nil)
            .split { !$0.isLetter && !$0.isNumber }
            .map(String.init)
    }
    let outcome = future.outcomeName.trimmingCharacters(in: .whitespaces)
    let outcomeWords = words(outcome)
    guard outcomeWords.count >= 2,
          outcomeWords.allSatisfy({ $0.first?.isLetter == true }),
          !["yes", "no", "over", "under", "field", "other"].contains(outcomeWords[0])
    else { return nil }
    return Set(outcomeWords).isDisjoint(with: words(teamName)) ? outcome : nil
}

// MARK: - View

struct RelatedFuturesView: View {
    private let eventId: Int
    private let awayTeamColor: Color
    private let homeTeamColor: Color
    private let awayTeam: String
    private let homeTeam: String
    private let sportKey: String?
    /// #10238 — market ids the page's sourced Series section is drawing now,
    /// handed in by the page (this view's own payload refreshes separately).
    private let seriesMarketIdsDrawnAbove: Set<Int>
    @StateObject private var vm: RelatedFuturesViewModel
    @Environment(\.dynamicTypeSize) private var dynamicTypeSize
    @ScaledMetric(relativeTo: .caption2) private var badge9Size12312: CGFloat = 9
    @ScaledMetric(relativeTo: .caption2) private var meta10Size12312: CGFloat = 10
    @ScaledMetric(relativeTo: .caption) private var caption11Size12312: CGFloat = 11
    @ScaledMetric(relativeTo: .subheadline) private var name13Size12312: CGFloat = 13
    @ScaledMetric(relativeTo: .subheadline) private var icon14Size12312: CGFloat = 14
    @ScaledMetric(relativeTo: .subheadline) private var probColWidth12312: CGFloat = 32

    private var isAX: Bool { dynamicTypeSize >= .xLarge }

    init(eventId: Int,
         awayTeamColor: Color = .gray,
         homeTeamColor: Color = .gray,
         awayTeam: String = "",
         homeTeam: String = "",
         sportKey: String? = nil,
         preloadedData: RelatedFuturesResponse? = nil,
         seriesMarketIdsDrawnAbove: Set<Int> = [],
         suppressStandaloneFetchWhenUnpreloaded: Bool = false) {
        self.eventId = eventId
        self.seriesMarketIdsDrawnAbove = seriesMarketIdsDrawnAbove
        self.awayTeamColor = awayTeamColor
        self.homeTeamColor = homeTeamColor
        self.awayTeam = awayTeam
        self.homeTeam = homeTeam
        self.sportKey = sportKey
        _vm = StateObject(
            wrappedValue: RelatedFuturesViewModel(
                eventId: eventId,
                preloaded: preloadedData,
                suppressUnpreloadedFetch: suppressStandaloneFetchWhenUnpreloaded
            )
        )
    }

    var body: some View {
        Group {
            if vm.loading {
                ProgressView()
                    .frame(maxWidth: .infinity)
                    .padding()
            } else if let relatedFutures = vm.relatedFutures {
                content(relatedFutures)
            } else if vm.error != nil {
                // Error state: show a subtle retry option
                Button {
                    Task { await vm.retryLoad() }
                } label: {
                    HStack(spacing: 6) {
                        Image(systemName: "arrow.clockwise")
                            .font(.caption)
                        Text("Tap to load related futures")
                            .font(.caption)
                    }
                    // #12364 — inside a button `.secondary` is a faded blue (about 2:1).
                    .foregroundStyle(DS.blueReadable)
                    .frame(maxWidth: .infinity)
                    .padding()
                }
            }
        }
        .task {
            await vm.load()
        }
        .onDisappear {
            vm.stopRefresh()
        }
    }

    /// #10238 — a series market the page's sourced Series section
    /// (`EventQuestionMatrixSection10238`) is drawing is not drawn a second
    /// time here. The ids come from the PAGE's payload, the one that section
    /// renders; withdraw the sourced question and the legacy card comes back.
    static func seriesMarkets(_ markets: [SeriesMarket]?, notDrawnAbove drawn: Set<Int>) -> [SeriesMarket] {
        (markets ?? []).filter { !drawn.contains($0.marketId) }
    }

    // MARK: - Content (V6 Cross-Team Layout)

    @ViewBuilder
    private func content(_ relatedFutures: RelatedFuturesResponse) -> some View {
        let awayFutures = relatedFutures.awayTeamFutures ?? []
        let homeFutures = relatedFutures.homeTeamFutures ?? []
        let seriesMarkets = Self.seriesMarkets(relatedFutures.seriesMarkets,
                                               notDrawnAbove: seriesMarketIdsDrawnAbove)
        let totalCount = awayFutures.count + homeFutures.count

        if totalCount > 0 || !seriesMarkets.isEmpty {
            let homeCats = categorizeFutures(homeFutures)
            let awayCats = categorizeFutures(awayFutures)
            let homeColor = homeTeamColor
            let awayColor = awayTeamColor

            let sides = relatedFutureSides(away: awayFutures, home: homeFutures)
            let mergedAwards = awayCats.awards + homeCats.awards
            let mergedStatLeaders = awayCats.statLeaders + homeCats.statLeaders
            let mergedNovelty = (awayCats.novelty + homeCats.novelty)
                .filter { ($0.probability ?? 0) >= 0.05 }
            // #10830 — the complete season collection, reachable even where
            // no section above has a picture for it.
            let catalogRows = RelatedMarketsCatalog.rows(home: homeFutures, away: awayFutures)
            let hasSections = !mergedAwards.isEmpty || !mergedStatLeaders.isEmpty
                || !homeCats.seasonStats.isEmpty || !awayCats.seasonStats.isEmpty
                || !homeCats.trades.isEmpty || !awayCats.trades.isEmpty
                || !mergedNovelty.isEmpty
                || !seriesMarkets.isEmpty
                || !catalogRows.isEmpty

            if hasSections {
                VStack(alignment: .leading, spacing: 12) {
                    HStack(spacing: 6) {
                        Image(systemName: "chart.bar.xaxis.ascending")
                            .font(.system(size: icon14Size12312))
                            .foregroundStyle(DS.textSecondaryReadable)
                        Text("Season Futures")
                            .font(.headline)
                            .fontWeight(.semibold)
                            .fixedSize(horizontal: false, vertical: true)
                        Spacer()
                        Text("\(totalCount)")
                            .font(.caption)
                            .foregroundStyle(.tertiary)
                    }

                    // Series markets — dedicated section for playoff series context
                    if !seriesMarkets.isEmpty {
                        SeriesMarketsSection(markets: seriesMarkets)
                    }

                    // Awards — compact rows grouped by player
                    if !mergedAwards.isEmpty {
                        sectionHeader(icon: "star.fill", label: "AWARDS")
                        awardsByPlayer(mergedAwards, sides: sides, homeColor: homeColor, awayColor: awayColor)
                    }

                    // Season Outlook (win totals, division winners minus stat leaders)
                    if !homeCats.seasonStats.isEmpty || !awayCats.seasonStats.isEmpty {
                        sectionHeader(icon: "calendar", label: "SEASON OUTLOOK")
                        let outlookLayout = isAX
                            ? AnyLayout(VStackLayout(spacing: 10))
                            : AnyLayout(HStackLayout(alignment: .top, spacing: 8))
                        outlookLayout {
                            seasonStatsColumn(
                                futures: awayCats.seasonStats,
                                teamName: awayTeam,
                                color: awayColor
                            )
                            seasonStatsColumn(
                                futures: homeCats.seasonStats,
                                teamName: homeTeam,
                                color: homeColor
                            )
                        }
                    }

                    // Stat Leaders (extracted from championship bucket)
                    if !mergedStatLeaders.isEmpty {
                        statLeadersSection(
                            leaders: mergedStatLeaders,
                            sides: sides,
                            homeColor: homeColor,
                            awayColor: awayColor
                        )
                    }

                    // Trade Watch
                    if !homeCats.trades.isEmpty || !awayCats.trades.isEmpty {
                        TradeWatchPairView(
                            homeTrades: homeCats.trades,
                            awayTrades: awayCats.trades,
                            homeTeam: homeTeam,
                            awayTeam: awayTeam,
                            homeColor: homeColor,
                            awayColor: awayColor
                        )
                    }

                    // Novelty
                    if !mergedNovelty.isEmpty {
                        sectionHeader(icon: "sparkles", label: "NOVELTY & FUN")
                        ScrollView(.horizontal, showsIndicators: false) {
                            HStack(spacing: 10) {
                                ForEach(Array(noveltyCards(mergedNovelty).enumerated()), id: \.element.id) { idx, card in
                                    NoveltyCardView(card: card, index: idx)
                                }
                            }
                            .fixedSize(horizontal: false, vertical: true)
                        }
                    }

                    RelatedMarketsCatalogView(rows: catalogRows)
                }
                .padding()
                .background(Color.cardBackground)
                .clipShape(RoundedRectangle(cornerRadius: 16))
            }
        }
    }

    private func sectionHeader(icon: String, label: String) -> some View {
        HStack(spacing: 5) {
            Image(systemName: icon)
                .font(.system(size: meta10Size12312))
            Text(label)
                .font(.system(size: meta10Size12312, weight: .semibold))
                .tracking(0.8)
                .fixedSize(horizontal: false, vertical: true)
        }
        .foregroundStyle(DS.textSecondaryReadable)
    }

    private func teamColorForFuture(_ future: RelatedFuture, sides: [Int: RelatedFutureSide], homeColor: Color, awayColor: Color) -> Color {
        sides[future.outcomeId] == .home ? homeColor : awayColor
    }

    private func awardsByPlayer(_ awards: [RelatedFuture], sides: [Int: RelatedFutureSide], homeColor: Color, awayColor: Color) -> some View {
        let groups = awardPlayerGroups(awards, sides: sides)
        let homePlayers = groups.home
        let awayPlayers = groups.away

        let columns = [GridItem(.adaptive(minimum: 280), spacing: 10)]
        return VStack(alignment: .leading, spacing: 8) {
            if !awayPlayers.isEmpty {
                teamAwardHeader(awayTeam, color: awayColor)
                LazyVGrid(columns: columns, spacing: 6) {
                    ForEach(awayPlayers.indices, id: \.self) { idx in
                        let player = awayPlayers[idx]
                        let color = awayColor
                        awardPlayerRow(player: player, color: color)
                    }
                }
            }
            if !homePlayers.isEmpty {
                teamAwardHeader(homeTeam, color: homeColor)
                LazyVGrid(columns: columns, spacing: 6) {
                    ForEach(homePlayers.indices, id: \.self) { idx in
                        let player = homePlayers[idx]
                        let color = homeColor
                        awardPlayerRow(player: player, color: color)
                    }
                }
            }
        }
    }

    private func teamAwardHeader(_ team: String, color: Color) -> some View {
        HStack(spacing: 4) {
            Circle().fill(color).frame(width: 6, height: 6)
            Text(team)
                .font(.caption2.weight(.semibold))
                .foregroundStyle(DS.textSecondaryReadable)
                .fixedSize(horizontal: false, vertical: true)
        }
        .padding(.top, 4)
    }

    @ViewBuilder
    private func awardPlayerRow(player: (name: String, awards: [(label: String, prob: Double, future: RelatedFuture)]), color: Color) -> some View {
        HStack(alignment: isAX ? .top : .center, spacing: 8) {
            PlayerHeadshotView(
                player: player.awards.first?.future.matchedPlayer,
                name: player.name,
                teamColor: color,
                size: 28
            )
            VStack(alignment: .leading, spacing: 2) {
                Text(player.name)
                    .font(.caption)
                    .fontWeight(.semibold)
                    .lineLimit(isAX ? nil : 1)
                    .fixedSize(horizontal: false, vertical: true)

                PlayerAwardsRow(awards: player.awards, color: color)
            }
            if !isAX {
                Spacer()
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .padding(.vertical, 4)
        .padding(.horizontal, 8)
    }

    private func awardTeamGrid(awards: [RelatedFuture], teamColor: Color, teamName: String) -> some View {
        let columns = isAX
            ? [GridItem(.flexible(), spacing: 8)]
            : [GridItem(.adaptive(minimum: 130), spacing: 8)]
        return VStack(alignment: .leading, spacing: 8) {
            LazyVGrid(columns: columns, spacing: 8) {
                ForEach(awards) { future in
                    NavigationLink(value: Route.futuresDetail(id: future.marketId)) {
                        VStack(alignment: .leading, spacing: 6) {
                            Text(shortAwardLabel(future.marketName, cleanLabel: future.cleanLabel).uppercased())
                                .font(.system(size: meta10Size12312, weight: .heavy))
                                .foregroundStyle(DS.textSecondaryReadable)
                                .tracking(0.5)
                                .lineLimit(isAX ? nil : 1)
                                .fixedSize(horizontal: false, vertical: true)

                            HStack(spacing: 6) {
                                let initials = future.outcomeName.split(separator: " ")
                                    .compactMap { $0.first.map(String.init) }
                                    .prefix(2).joined()
                                if let player = future.matchedPlayer, let hs = player.headshot, let url = URL(string: hs) {
                                    AsyncImage(url: url) { phase in
                                        switch phase {
                                        case .success(let img): img.resizable().scaledToFill()
                                        default:
                                            Text(initials)
                                                .font(.system(size: meta10Size12312, weight: .bold, design: .monospaced))
                                                .foregroundStyle(.white)
                                        }
                                    }
                                    .frame(width: 28, height: 28)
                                    .background(teamColor)
                                    .clipShape(Circle())
                                } else {
                                    Text(initials)
                                        .font(.system(size: meta10Size12312, weight: .bold, design: .monospaced))
                                        .foregroundStyle(.white)
                                        .frame(width: 28, height: 28)
                                        .background(teamColor)
                                        .clipShape(Circle())
                                }

                                Text(future.outcomeName)
                                    .font(.system(size: name13Size12312, weight: .medium))
                                    .lineLimit(isAX ? nil : 1)
                                    .truncationMode(.tail)
                                    .fixedSize(horizontal: false, vertical: true)
                                    .foregroundStyle(.primary)
                            }

                            HStack(spacing: 6) {
                                GeometryReader { geo in
                                    Capsule()
                                        .fill(Color.secondary.opacity(0.08))
                                        .overlay(alignment: .leading) {
                                            Capsule()
                                                .fill(teamColor)
                                                .frame(width: max(2, geo.size.width * (future.probability ?? 0)))
                                        }
                                }
                                .frame(height: 6)

                                if let verdict = relatedFutureVerdict(future) {
                                    Text(verdict.label)
                                        .font(.system(size: caption11Size12312, weight: .black, design: .monospaced))
                                        .foregroundStyle(verdict == .won ? DS.emerald : .primary)
                                        .frame(minWidth: isAX ? probColWidth12312 : 32, maxWidth: isAX ? nil : 32, alignment: .trailing)
                                        .fixedSize(horizontal: isAX, vertical: false)
                                } else { Text(formatProbabilityOrDash(future.probability))
                                    .font(.system(size: caption11Size12312, weight: .black, design: .monospaced))
                                    .frame(minWidth: isAX ? probColWidth12312 : 32, maxWidth: isAX ? nil : 32, alignment: .trailing)
                                    .fixedSize(horizontal: isAX, vertical: false)
                                }
                            }
                        }
                        .padding(10)
                        .background(Color.cardBackground)
                        .clipShape(RoundedRectangle(cornerRadius: 10))
                        .overlay(
                            RoundedRectangle(cornerRadius: 10)
                                .stroke(Color.barTrack.opacity(0.5), lineWidth: 0.5)
                        )
                    }
                    .buttonStyle(.plain)
                }
            }
        }
        .frame(maxWidth: .infinity)
    }

    @ViewBuilder
    private func statLeadersSection(leaders: [RelatedFuture], sides: [Int: RelatedFutureSide], homeColor: Color, awayColor: Color) -> some View {
        let grouped = Dictionary(grouping: leaders) { f -> String in
            let label = (f.cleanLabel ?? f.marketName)
                .replacingOccurrences(of: #"^(MLB|NBA|NFL|NHL|MLS|WNBA)\s+"#, with: "", options: .regularExpression)
            return label
        }
        let sortedGroups = grouped.sorted { $0.value.count > $1.value.count }

        sectionHeader(icon: "trophy.fill", label: "STAT LEADERS")

        let leaderCols = isAX
            ? [GridItem(.flexible(), spacing: 8)]
            : [GridItem(.flexible(), spacing: 8), GridItem(.flexible(), spacing: 8)]
        LazyVGrid(columns: leaderCols, spacing: 8) {
            ForEach(Array(sortedGroups.prefix(8).enumerated()), id: \.offset) { _, group in
                statLeaderCard(title: group.key, players: group.value, sides: sides, homeColor: homeColor, awayColor: awayColor)
            }
        }

        if sortedGroups.count > 8 {
            Text("+\(sortedGroups.count - 8) more categories")
                .font(.caption2)
                .foregroundStyle(.tertiary)
                .frame(maxWidth: .infinity)
        }
    }

    private func statLeaderCard(title: String, players: [RelatedFuture], sides: [Int: RelatedFutureSide], homeColor: Color, awayColor: Color) -> some View {
        let sorted = players
            .sorted { ($0.probability ?? 0) > ($1.probability ?? 0) }

        return VStack(alignment: .leading, spacing: 4) {
            Text(title)
                .font(.system(size: badge9Size12312, weight: .bold))
                .tracking(0.3)
                .foregroundStyle(DS.textSecondaryReadable)
                .lineLimit(isAX ? nil : 1)
                .fixedSize(horizontal: false, vertical: true)

            ForEach(Array(sorted.prefix(4).enumerated()), id: \.element.id) { _, future in
                compactAwardRow(future: future, sides: sides, homeColor: homeColor, awayColor: awayColor)
            }
        }
        .padding(8)
        .background(
            RoundedRectangle(cornerRadius: 8)
                .fill(Color.secondary.opacity(0.04))
        )
        .overlay(
            RoundedRectangle(cornerRadius: 8)
                .strokeBorder(Color.secondary.opacity(0.08), lineWidth: 1)
        )
    }

    @ViewBuilder
    private func compactAwardRow(future: RelatedFuture, sides: [Int: RelatedFutureSide], homeColor: Color, awayColor: Color) -> some View {
        let nameParts = future.outcomeName.split(separator: " ")
        let lastName: String = isAX
            ? future.outcomeName
            : (nameParts.last.map(String.init) ?? future.outcomeName)
        let nameColor: Color = isEliminated(future) ? Color.secondary.opacity(0.5) : .primary
        let probColor: Color = isClinched(future) ? .green : (isEliminated(future) ? Color.secondary.opacity(0.5) : teamColorForFuture(future, sides: sides, homeColor: homeColor, awayColor: awayColor))

        HStack(spacing: 4) {
            if let headshot = future.matchedPlayer?.headshot, let url = URL(string: headshot) {
                AsyncImage(url: url) { phase in
                    if case .success(let image) = phase {
                        image.resizable().scaledToFill()
                    } else {
                        Circle().fill(teamColorForFuture(future, sides: sides, homeColor: homeColor, awayColor: awayColor).opacity(0.2))
                    }
                }
                .frame(width: 16, height: 16)
                .clipShape(Circle())
            }

            Text(lastName)
                .font(.system(size: meta10Size12312))
                .lineLimit(isAX ? nil : 1)
                .fixedSize(horizontal: false, vertical: isAX)
                .foregroundStyle(nameColor)

            Spacer()

            HStack(alignment: .firstTextBaseline, spacing: 3) {
                Text(settledProbabilityText(future))
                    .font(.system(size: meta10Size12312, weight: .semibold))
                    .monospacedDigit()
                    .foregroundStyle(probColor)
                if let mark = SourceMarkButton(
                    future.sourceMark,
                    number: (isClinched(future) || future.sourceMark?.state == .settled) ? nil : future.probability,
                    subject: future.outcomeName,
                    numberSize: meta10Size12312,
                    compactRow: true
                ) {
                    mark.buttonStyle(.borderless)
                }
            }
        }
    }

    private func seasonStatsColumn(futures: [RelatedFuture], teamName: String, color: Color) -> some View {
        let shortName = TeamShortName.short(teamName)
        var seen: Set<String> = []
        let deduped = futures
            .sorted { ($0.probability ?? 0) > ($1.probability ?? 0) }
            .filter {
                let key = $0.cleanLabel ?? $0.marketName
                guard !seen.contains(key) else { return false }
                seen.insert(key)
                return true
            }

        return VStack(alignment: .leading, spacing: isAX ? 6 : 2) {
            Text(shortName)
                .font(.caption2)
                .fontWeight(.bold)
                .foregroundStyle(color)
                .fixedSize(horizontal: false, vertical: true)
                .padding(.bottom, 2)

            ForEach(deduped.prefix(10)) { future in
                let label = (future.cleanLabel ?? future.marketName)
                    .replacingOccurrences(of: #"^(NBA|NFL|NHL|MLB|MLS|WNBA)\s+"#, with: "", options: .regularExpression)

                let player = seasonOutlookPlayerName(future, teamName: teamName)

                let rowContentLayout = isAX
                    ? AnyLayout(VStackLayout(alignment: .leading, spacing: 2))
                    : AnyLayout(HStackLayout(spacing: 4))

                HStack(alignment: isAX ? .top : .center, spacing: 3) {
                    NavigationLink(value: Route.futuresDetail(id: future.marketId)) {
                        rowContentLayout {
                            VStack(alignment: .leading, spacing: 0) {
                                if let player {
                                    Text(player)
                                        .font(.caption2)
                                        .fontWeight(.semibold)
                                        .foregroundStyle(isEliminated(future) ? .tertiary : .primary)
                                        .fixedSize(horizontal: false, vertical: true)
                                }
                                Text(label)
                                    .font(.caption2)
                                    .foregroundStyle(isEliminated(future) ? Color.secondary.opacity(0.5) : DS.textSecondaryReadable)
                                    .fixedSize(horizontal: false, vertical: true)
                            }
                            if !isAX {
                                Spacer(minLength: 4)
                            }
                            Text(settledProbabilityText(future))
                                .font(.caption2)
                                .fontWeight(.bold)
                                .monospacedDigit()
                                .foregroundStyle(isClinched(future) ? .green : (isEliminated(future) ? Color.secondary.opacity(0.5) : (future.probability ?? 0) >= 0.10 ? color : .secondary))
                        }
                        .frame(maxWidth: .infinity, alignment: .leading)
                        .padding(.vertical, 2)
                        .contentShape(Rectangle())
                    }
                    .buttonStyle(.plain)

                    if let mark = SourceMarkButton(
                        future.sourceMark,
                        number: (isClinched(future) || future.sourceMark?.state == .settled) ? nil : future.probability,
                        subject: future.outcomeName,
                        numberSize: caption11Size12312,
                        compactRow: true
                    ) {
                        mark.buttonStyle(.borderless)
                    }
                }
            }
        }
        .frame(maxWidth: isAX ? .infinity : nil, alignment: .leading)
        .padding(8)
        .background(
            RoundedRectangle(cornerRadius: 8)
                .fill(Color.secondary.opacity(0.04))
        )
    }
}

/// One player's award markets: each one's name, its bar and its number.
///
/// A view of its own rather than a `@ViewBuilder` method on `RelatedFuturesView`
/// so that a test can host it and measure it — the `ChampionshipStageBadges`
/// precedent (#3574). Nothing here can be asserted from a source scan: the whole
/// question is what a `Text` does when the row runs out of width.
///
/// ## #4109 — the market names rendered one character per line
///
/// > Mike Trout's Season Futures render the market names one character per line
/// > (a label column ~1 char wide) — Alex, 2026-09-08
///
/// This was a single `HStack` in which every sibling was fixed width except the
/// label: a 28 pt headshot outside it, a 30 pt capsule and a monospaced
/// percentage per award. When the awards overrun the row SwiftUI compresses the
/// only compressible child, and **a `Text` with no `lineLimit` compresses by
/// wrapping**. Squeezed to about one character of width, it wraps one character
/// per line.
///
/// **There is no cap upstream**, which the row's own output disguises: it draws
/// every tier-3 award a player has and most players have two. Mike Trout has
/// FIVE on `15308048` and Garrett Crochet three, so the shredded case is
/// reachable on today's data, not a hypothetical.
///
/// 🔴 **Not `fixedSize(horizontal: true, vertical: false)`.** That is the exact
/// modifier that caused #3978's both-edges page bleed: in a row that genuinely
/// cannot fit, refusing to compress makes one child drag the content column past
/// the screen and centres every sibling in the overflow. `ViewThatFits` asks the
/// same question safely — it measures the one-line arm, moves on if it does not
/// fit, and its last arm is width-flexible, so nothing can overrun.
struct PlayerAwardsRow: View {
    let awards: [(label: String, prob: Double, future: RelatedFuture)]
    var color: Color = .blue

    /// The row's 9 pt type, made to follow the reader.
    ///
    /// `.font(.system(size: 9))` is a POINT size: at `accessibility-large` the
    /// player's name above scales to roughly triple while the market name stays
    /// at 9 pt, so the row ends as a huge name over a line of grey nobody can
    /// read. That is not a wrapping defect and no `lineLimit` addresses it.
    ///
    /// `@ScaledMetric` rather than a text style, deliberately: `.caption2` is
    /// 11 pt at `.large`, so swapping to it would enlarge this label on every
    /// screen at the default size — a change nobody asked for, to fix something
    /// that does not happen there. Seeded at 9, this is **exactly 9 at `.large`**
    /// and grows only above it. Same mechanism as `DiscoverFuturesCard`'s hero
    /// numeral and `HeatMapCardView`'s labels.
    @ScaledMetric(relativeTo: .caption2) private var typeSize: CGFloat = 9

    var body: some View {
        ViewThatFits(in: .horizontal) {
            HStack(spacing: 8) {
                ForEach(awards.indices, id: \.self) { chip(awards[$0]) }
            }
            VStack(alignment: .leading, spacing: 2) {
                ForEach(awards.indices, id: \.self) { chip(awards[$0]) }
            }
        }
    }

    /// Identical in both arms, so the two arrangements cannot drift into
    /// disagreeing about what an award is.
    private func chip(
        _ award: (label: String, prob: Double, future: RelatedFuture)
    ) -> some View {
        HStack(spacing: 3) {
            Text(award.label)
                .font(.system(size: typeSize))
                .foregroundStyle(DS.textSecondaryReadable)
                // 🔴 DELIBERATELY NO `lineLimit(1)`, AND MUTATION IS WHY.
                //
                // It looked like the obvious companion to the reflow, and removing
                // it killed no test — so I measured what it actually does. At
                // `.accessibility5` a single "AL Comeback Player of the Year" wants
                // 534.7 pt; given the row's 259 it came out 249 × 40 — ONE line, so
                // the market name was being cut off. This issue's acceptance is
                // that every market name renders *readably* at accessibility sizes,
                // and a truncated name is not the name.
                //
                // Wrapping is safe here in a way it was not before, and that is the
                // whole point of the arm below: in the stacked arrangement the label
                // has the entire row instead of competing with four other awards, so
                // it wraps at word boundaries rather than by the character. Nor does
                // this change which arm is chosen — a `Text`'s IDEAL width is its
                // unwrapped width either way, and the ideal is what `ViewThatFits`
                // measures.
            Capsule()
                .fill(color.opacity(0.2))
                .frame(width: 30, height: 4)
                .overlay(alignment: .leading) {
                    Capsule().fill(color)
                        .frame(width: max(2, 30 * award.prob))
                }
            // `award.prob` is the nil-coerced sort/geometry key;
            // the TEXT reads the optional it was derived from.
            if let verdict = relatedFutureVerdict(award.future) {
                Text(verdict.label)
                    .font(.system(size: typeSize, weight: .bold, design: .monospaced))
                    .foregroundStyle(verdict == .won ? DS.emerald : color)
            } else {
                Text(formatProbabilityOrDash(award.future.probability))
                    .font(.system(size: typeSize, weight: .bold, design: .monospaced))
                    .foregroundStyle(color)
            }
            if let mark = SourceMarkButton(
                award.future.sourceMark,
                number: award.future.sourceMark?.state == .settled ? nil : award.future.probability,
                subject: award.future.outcomeName,
                numberSize: 10,
                compactRow: true
            ) {
                mark.buttonStyle(.borderless)
            }
        }
    }
}

/// Pick the best championship future: must be a playoff_path or conference category.
private func bestChampionship(_ futures: [RelatedFuture]) -> RelatedFuture? {
    let validCategories: Set<String> = ["playoff_path", "conference"]
    let champOnly = futures.filter {
        if let cat = $0.displayCategory, validCategories.contains(cat) { return true }
        let name = ($0.cleanLabel ?? $0.marketName).lowercased()
        return name.contains("champion") || name.contains("world series") || name.contains("super bowl") || name.contains("stanley cup")
    }
    return champOnly.max(by: { ($0.probability ?? 0) < ($1.probability ?? 0) })
}

// MARK: - V5 Section Divider

private struct SectionDividerView: View {
    let level: Int
    let label: String
    var count: Int? = nil
    @ScaledMetric(relativeTo: .caption2) private var badgeSize12312: CGFloat = 9
    @ScaledMetric(relativeTo: .caption2) private var textSize12312: CGFloat = 10

    var body: some View {
        HStack(spacing: 6) {
            Text("\(level)")
                .font(.system(size: badgeSize12312, weight: .bold))
                .foregroundStyle(.white)
                .frame(minWidth: 18, minHeight: 18)
                .padding(.horizontal, 4)
                .background(Color.gray)
                .clipShape(RoundedRectangle(cornerRadius: 4))

            Text(label)
                .font(.system(size: textSize12312, weight: .bold))
                .textCase(.uppercase)
                .tracking(0.8)
                .foregroundStyle(DS.textSecondaryReadable)
                .fixedSize(horizontal: false, vertical: true)

            Rectangle()
                .fill(Color.secondary.opacity(0.2))
                .frame(height: 1)

            if let count, count > 0 {
                Text("\(count) items")
                    .font(.system(size: textSize12312))
                    .foregroundStyle(.tertiary)
                    .fixedSize(horizontal: true, vertical: false)
            }
        }
        .padding(.top, 8)
    }
}

// MARK: - V5 Playoff Path Pair

private struct PlayoffPathPairView: View {
    let homeFutures: [RelatedFuture]
    let awayFutures: [RelatedFuture]
    let homeTeam: String
    let awayTeam: String
    let homeColor: Color
    let awayColor: Color
    @Environment(\.dynamicTypeSize) private var dynamicTypeSize

    private var isAX: Bool { dynamicTypeSize >= .xLarge }

    var body: some View {
        let homeStages = buildPlayoffStages(homeFutures)
        let awayStages = buildPlayoffStages(awayFutures)

        if !homeStages.isEmpty || !awayStages.isEmpty {
            let layout = isAX
                ? AnyLayout(VStackLayout(spacing: 8))
                : AnyLayout(HStackLayout(alignment: .top, spacing: 8))
            layout {
                pathCard(stages: awayStages, shortName: shortTeamName(awayTeam), color: awayColor)
                pathCard(stages: homeStages, shortName: shortTeamName(homeTeam), color: homeColor)
            }
        }
    }

    private func pathCard(stages: [PlayoffStage], shortName: String, color: Color) -> some View {
        VStack(alignment: .leading, spacing: 6) {
            Text(shortName)
                .font(.caption2)
                .fontWeight(.semibold)
                .foregroundStyle(DS.textSecondaryReadable)
                .fixedSize(horizontal: false, vertical: true)

            if stages.isEmpty {
                Text("No playoff data")
                    .font(.caption2)
                    .foregroundStyle(.tertiary)
            } else {
                ForEach(Array(stages.enumerated()), id: \.element.marketId) { _, stage in
                    HStack(alignment: isAX ? .firstTextBaseline : .center, spacing: 6) {
                        Circle()
                            .fill(stage.isDone ? Color.green : (stage.probability >= 0.5 ? Color.orange : Color.gray.opacity(0.3)))
                            .frame(width: 8, height: 8)
                        Text(stage.name)
                            .font(.caption2)
                            .foregroundStyle(DS.textSecondaryReadable)
                            .lineLimit(isAX ? nil : 1)
                            .fixedSize(horizontal: false, vertical: isAX)
                        Spacer()
                        Text(formatProbability(stage.probability))
                            .font(.caption2)
                            .fontWeight(.bold)
                            .monospacedDigit()
                            .foregroundStyle(stage.isDone ? .green : color)
                        Circle()
                            .fill(sourceColor(stage.source))
                            .frame(width: 4, height: 4)
                    }
                }
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .padding(10)
        .background(
            RoundedRectangle(cornerRadius: 10)
                .fill(Color.secondary.opacity(0.04))
        )
        .overlay(
            RoundedRectangle(cornerRadius: 10)
                .strokeBorder(Color.secondary.opacity(0.08), lineWidth: 1)
        )
    }

    private func shortTeamName(_ name: String) -> String {
        TeamShortName.short(name)
    }
}

// MARK: - V5 Win Totals Pair

private struct SeasonStatRowView: View {
    let future: RelatedFuture
    let teamColor: Color
    @Environment(\.dynamicTypeSize) private var dynamicTypeSize
    @ScaledMetric(relativeTo: .caption2) private var rankSize12312: CGFloat = 8

    private var isAX: Bool { dynamicTypeSize >= .xLarge }

    private var shortLabel: String {
        let label = future.cleanLabel ?? future.marketName
        // Strip league prefix — context is already clear from the team header
        return label
            .replacingOccurrences(of: #"^(NBA|NFL|NHL|MLB|MLS|WNBA)\s+"#, with: "", options: .regularExpression)
    }

    var body: some View {
        NavigationLink(value: Route.futuresDetail(id: future.marketId)) {
            let layout = isAX
                ? AnyLayout(VStackLayout(alignment: .leading, spacing: 2))
                : AnyLayout(HStackLayout(spacing: 6))
            layout {
                Text(shortLabel)
                    .font(.caption2)
                    .foregroundStyle(DS.textSecondaryReadable)
                    .lineLimit(isAX ? nil : 2)
                    .fixedSize(horizontal: false, vertical: isAX)
                if !isAX {
                    Spacer()
                }
                HStack(spacing: 4) {
                    if let prob = future.probability {
                        Text(formatProbability(prob))
                            .font(.caption)
                            .fontWeight(.bold)
                            .monospacedDigit()
                            .foregroundStyle(prob >= 0.10 ? teamColor : .secondary)
                    }
                    if let rank = future.rank {
                        Text("#\(rank)")
                            .font(.system(size: rankSize12312))
                            .foregroundStyle(DS.textSecondaryReadable)
                    }
                }
            }
            .frame(maxWidth: .infinity, alignment: .leading)
            .padding(.vertical, 3)
            .padding(.horizontal, 8)
        }
        .buttonStyle(.plain)
    }
}

private struct WinTotalsPairView: View {
    let homeStats: [RelatedFuture]
    let awayStats: [RelatedFuture]
    let homeTeam: String
    let awayTeam: String
    let homeColor: Color
    let awayColor: Color
    @Environment(\.dynamicTypeSize) private var dynamicTypeSize
    @ScaledMetric(relativeTo: .caption2) private var badgeTextSize12312: CGFloat = 5
    @ScaledMetric(relativeTo: .caption2) private var teamLabelSize12312: CGFloat = 9

    private var isAX: Bool { dynamicTypeSize >= .xLarge }

    var body: some View {
        if !homeStats.isEmpty || !awayStats.isEmpty {
            let layout = isAX
                ? AnyLayout(VStackLayout(spacing: 8))
                : AnyLayout(HStackLayout(alignment: .top, spacing: 8))
            layout {
                statColumn(futures: awayStats, teamName: awayTeam, color: awayColor)
                statColumn(futures: homeStats, teamName: homeTeam, color: homeColor)
            }
        }
    }

    private func statColumn(futures: [RelatedFuture], teamName: String, color: Color) -> some View {
        let shortName = TeamShortName.short(teamName)
        let badge = TeamShortName.abbreviation(teamName)
        // Dedup by cleanLabel — keep highest probability per label
        var seenLabels: Set<String> = []
        let sorted = futures
            .sorted { ($0.probability ?? 0) > ($1.probability ?? 0) }
            .filter {
                let key = $0.cleanLabel ?? $0.marketName
                guard !seenLabels.contains(key) else { return false }
                seenLabels.insert(key)
                return true
            }
        return VStack(alignment: .leading, spacing: 0) {
            HStack(spacing: 4) {
                RoundedRectangle(cornerRadius: 2)
                    .fill(color)
                    .frame(width: isAX ? 20 : 14, height: isAX ? 20 : 14)
                    .overlay(
                        Text(badge)
                            .font(.system(size: badgeTextSize12312, weight: .heavy))
                            .foregroundStyle(.white)
                            .minimumScaleFactor(0.6)
                    )
                Text(shortName)
                    .font(.system(size: teamLabelSize12312, weight: .bold))
                    .fixedSize(horizontal: false, vertical: true)
            }
            .padding(.horizontal, 8)
            .padding(.vertical, 6)

            Divider()

            ForEach(Array(sorted.prefix(5))) { f in
                SeasonStatRowView(future: f, teamColor: color)
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(
            RoundedRectangle(cornerRadius: 10)
                .fill(Color.systemBackground)
        )
        .overlay(
            RoundedRectangle(cornerRadius: 10)
                .strokeBorder(Color.secondary.opacity(0.15), lineWidth: 1)
        )
        .clipShape(RoundedRectangle(cornerRadius: 10))
    }
}

// MARK: - V5 Award Compact Row

private struct AwardCompactRowView: View {
    let future: RelatedFuture
    let teamColor: Color
    @Environment(\.dynamicTypeSize) private var dynamicTypeSize
    @ScaledMetric(relativeTo: .caption2) private var labelSize12312: CGFloat = 9

    private var isAX: Bool { dynamicTypeSize >= .xLarge }
    private var settled: Bool { isClinched(future) || isEliminated(future) }

    var body: some View {
        NavigationLink(value: Route.futuresDetail(id: future.marketId)) {
            let layout = isAX
                ? AnyLayout(VStackLayout(alignment: .leading, spacing: 4))
                : AnyLayout(HStackLayout(spacing: 8))
            layout {
                HStack(spacing: 8) {
                    PlayerHeadshotView(
                        player: future.matchedPlayer,
                        name: future.outcomeName,
                        teamColor: teamColor,
                        size: 24
                    )

                    if isAX {
                        VStack(alignment: .leading, spacing: 2) {
                            Text(future.outcomeName)
                                .font(.caption)
                                .fontWeight(.medium)
                                .fixedSize(horizontal: false, vertical: true)
                                .foregroundStyle(isEliminated(future) ? .secondary : .primary)

                            Text(shortAwardLabel(future.marketName, cleanLabel: future.cleanLabel))
                                .font(.system(size: labelSize12312))
                                .foregroundStyle(DS.textSecondaryReadable)
                                .fixedSize(horizontal: false, vertical: true)
                        }
                    } else {
                        Text(future.outcomeName)
                            .font(.caption)
                            .fontWeight(.medium)
                            .lineLimit(1)
                            .foregroundStyle(isEliminated(future) ? .secondary : .primary)

                        Text(shortAwardLabel(future.marketName, cleanLabel: future.cleanLabel))
                            .font(.system(size: labelSize12312))
                            .foregroundStyle(DS.textSecondaryReadable)
                            .lineLimit(1)
                    }
                }

                if !isAX {
                    Spacer()
                }

                HStack(spacing: 6) {
                    Text(settledProbabilityText(future))
                        .font(.caption)
                        .fontWeight(.bold)
                        .monospacedDigit()
                        .foregroundStyle(isClinched(future) ? .green : (isEliminated(future) ? .secondary : teamColor))

                    if !settled {
                        MovementPill(change: future.probabilityChange24h)
                    }
                }
            }
            .frame(maxWidth: .infinity, alignment: .leading)
            .padding(.vertical, 4)
            .padding(.horizontal, 8)
        }
        .buttonStyle(.plain)
    }
}

// MARK: - V5 Trade Watch Pair

private struct TradeWatchPairView: View {
    let homeTrades: [RelatedFuture]
    let awayTrades: [RelatedFuture]
    let homeTeam: String
    let awayTeam: String
    let homeColor: Color
    let awayColor: Color
    @Environment(\.dynamicTypeSize) private var dynamicTypeSize
    @ScaledMetric(relativeTo: .caption2) private var headerSize12312: CGFloat = 10
    @ScaledMetric(relativeTo: .caption) private var markSize12312: CGFloat = 11

    private var isAX: Bool { dynamicTypeSize >= .xLarge }

    var body: some View {
        VStack(alignment: .leading, spacing: 4) {
            HStack(spacing: 5) {
                Image(systemName: "arrow.left.arrow.right")
                    .font(.system(size: headerSize12312))
                Text("TRADE WATCH")
                    .font(.system(size: headerSize12312, weight: .semibold))
                    .tracking(0.8)
                    .fixedSize(horizontal: false, vertical: isAX)
            }
            .foregroundStyle(DS.textSecondaryReadable)

            let pairLayout = isAX
                ? AnyLayout(VStackLayout(spacing: 8))
                : AnyLayout(HStackLayout(alignment: .top, spacing: 8))
            pairLayout {
                tradeColumn(futures: awayTrades, teamName: awayTeam, color: awayColor)
                tradeColumn(futures: homeTrades, teamName: homeTeam, color: homeColor)
            }
        }
    }

    private func tradeColumn(futures: [RelatedFuture], teamName: String, color: Color) -> some View {
        let deduped: [RelatedFuture] = {
            var byPlayer: [String: [RelatedFuture]] = [:]
            for f in futures {
                let player = extractTradePlayer(f.marketName)
                byPlayer[player, default: []].append(f)
            }
            var result: [RelatedFuture] = []
            let shortTeam = TeamShortName.short(teamName)
            for (_, entries) in byPlayer {
                let matching = entries.first { $0.outcomeName.localizedCaseInsensitiveContains(shortTeam) }
                result.append(matching ?? entries.max(by: { ($0.probability ?? 0) < ($1.probability ?? 0) })!)
            }
            return result.sorted { ($0.probability ?? 0) > ($1.probability ?? 0) }
        }()

        return VStack(alignment: .leading, spacing: 4) {
            Text(TeamShortName.short(teamName))
                .font(.caption2)
                .fontWeight(.semibold)
                .foregroundStyle(DS.textSecondaryReadable)
                .fixedSize(horizontal: false, vertical: true)

            if deduped.isEmpty {
                Text("None")
                    .font(.caption2)
                    .foregroundStyle(.tertiary)
            } else {
                ForEach(deduped.prefix(4)) { future in
                    let playerName = extractTradePlayer(future.marketName)
                    HStack(alignment: isAX ? .top : .center, spacing: 3) {
                        NavigationLink(value: Route.futuresDetail(id: future.marketId)) {
                            let detailsLayout = isAX
                                ? AnyLayout(VStackLayout(alignment: .leading, spacing: 2))
                                : AnyLayout(HStackLayout(spacing: 6))
                            HStack(alignment: isAX ? .top : .center, spacing: isAX ? 8 : 6) {
                                PlayerHeadshotView(
                                    player: future.matchedPlayer,
                                    name: playerName,
                                    teamColor: color,
                                    size: 20
                                )
                                detailsLayout {
                                    Text(playerName)
                                        .font(.caption2)
                                        .lineLimit(isAX ? nil : 1)
                                        .fixedSize(horizontal: false, vertical: isAX)
                                        .foregroundStyle(.primary)
                                    if !isAX {
                                        Spacer()
                                    }
                                    if let prob = future.probability {
                                        Text(formatProbability(prob))
                                            .font(.caption2)
                                            .fontWeight(.semibold)
                                            .monospacedDigit()
                                            .foregroundStyle(color)
                                    }
                                }
                                if isAX {
                                    Spacer(minLength: 0)
                                }
                            }
                            .contentShape(Rectangle())
                        }
                        .buttonStyle(.plain)

                        if let markProb = future.probability,
                           let mark = SourceMarkButton(
                               future.sourceMark,
                               number: future.sourceMark?.state == .settled ? nil : markProb,
                               subject: future.outcomeName,
                               numberSize: isAX ? markSize12312 : 11,
                               compactRow: true
                           ) {
                            mark.buttonStyle(.borderless)
                        }
                    }
                }
            }
        }
        .frame(maxWidth: isAX ? .infinity : nil, alignment: .leading)
        .padding(8)
        .background(
            RoundedRectangle(cornerRadius: 8)
                .fill(Color.secondary.opacity(0.04))
        )
    }
}

// MARK: - V5 Game Markets Pair

private struct GameMarketsPairView: View {
    let homeGames: [RelatedFuture]
    let awayGames: [RelatedFuture]
    let homeTeam: String
    let awayTeam: String
    let homeColor: Color
    let awayColor: Color
    @Environment(\.dynamicTypeSize) private var dynamicTypeSize
    @ScaledMetric(relativeTo: .caption2) private var arrowSize12312: CGFloat = 7

    private var isAX: Bool { dynamicTypeSize >= .xLarge }

    var body: some View {
        // Filter out resolved/boring markets (>90% or <10%)
        let meaningful = (awayGames + homeGames)
            .filter { ($0.probability ?? 0) > 0.10 && ($0.probability ?? 0) < 0.90 }
        // Dedup by outcome name (each outcome is a distinct line)
        var seen: Set<String> = []
        let deduped = meaningful.filter {
            let key = $0.outcomeName
            guard !seen.contains(key) else { return false }
            seen.insert(key)
            return true
        }
        let merged = deduped
            .sorted { ($0.probability ?? 0) > ($1.probability ?? 0) }
            .prefix(10)

        VStack(alignment: .leading, spacing: 4) {
            ForEach(Array(merged)) { future in
                NavigationLink(value: Route.futuresDetail(id: future.marketId)) {
                    let layout = isAX
                        ? AnyLayout(VStackLayout(alignment: .leading, spacing: 4))
                        : AnyLayout(HStackLayout(spacing: 6))
                    layout {
                        Text(gameMarketLabel(future))
                            .font(.caption)
                            .foregroundStyle(.primary)
                            .lineLimit(isAX ? nil : 2)
                            .fixedSize(horizontal: false, vertical: isAX)
                        if !isAX {
                            Spacer()
                        }
                        HStack(spacing: 4) {
                            if let prob = future.probability {
                                Text(formatProbability(prob))
                                    .font(.caption)
                                    .fontWeight(.bold)
                                    .monospacedDigit()
                                    .foregroundStyle(prob > 0.5 ? homeColor : .secondary)
                            }
                            if let change = future.probabilityChange24h, abs(change) >= 0.005 {
                                Image(systemName: change > 0 ? "arrow.up" : "arrow.down")
                                    .font(.system(size: arrowSize12312, weight: .bold))
                                    .foregroundStyle(change > 0 ? .green : .red)
                            }
                        }
                    }
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .padding(.vertical, 4)
                    .padding(.horizontal, 8)
                }
                .buttonStyle(.plain)
            }
        }
        .padding(8)
        .background(Color.secondary.opacity(0.04))
        .clipShape(RoundedRectangle(cornerRadius: 10))
    }
}

// MARK: - V5 Novelty Card

private let noveltyGradients: [(Color, Color)] = [
    (Color.purple.opacity(0.15), Color.blue.opacity(0.08)),
    (Color.orange.opacity(0.15), Color.pink.opacity(0.08)),
    (Color.green.opacity(0.15), Color.teal.opacity(0.08)),
    (Color.blue.opacity(0.15), Color.indigo.opacity(0.08)),
    (Color.pink.opacity(0.15), Color.red.opacity(0.08)),
    (Color.teal.opacity(0.15), Color.green.opacity(0.08)),
]

/// #9022 — one NOVELTY card per market, every leg named by its own outcome.
///
/// `/related-futures` serves one entry per OUTCOME, and the card printed only the
/// market label beside the probability. On 15315948 (GT vs STAN) the "4th Quarter"
/// winner market arrived as three entries with one `clean_label`, so a card read
/// "Georgia Tech vs Stanford: 4th Quarter  12%" — the Tie leg, unnamed — beside
/// 23 more same-titled cards carrying bare numbers. `internal` so tests can pin it.
struct NoveltyCard: Identifiable {
    let marketId: Int
    let label: String
    /// Strongest first; one entry per outcome.
    let legs: [RelatedFuture]
    var id: Int { marketId }
}

/// Groups novelty legs by market in first-appearance order. An outcome filed on
/// both sides arrives twice in the merged list and is kept once.
func noveltyCards(_ futures: [RelatedFuture]) -> [NoveltyCard] {
    var order: [Int] = []
    var legsByMarket: [Int: [RelatedFuture]] = [:]
    var seenOutcomes = Set<Int>()
    for f in futures where seenOutcomes.insert(f.outcomeId).inserted {
        if legsByMarket[f.marketId] == nil { order.append(f.marketId) }
        legsByMarket[f.marketId, default: []].append(f)
    }
    return order.compactMap { marketId in
        guard let legs = legsByMarket[marketId], let first = legs.first else { return nil }
        return NoveltyCard(
            marketId: marketId,
            // #9170 — "SEA Seahawks vs WAS Commanders: …" prints as the page names teams.
            label: TickerMatchupName.display(first.cleanLabel ?? first.marketName),
            legs: legs.sorted { ($0.probability ?? 0) > ($1.probability ?? 0) }
        )
    }
}

/// The name printed beside a leg's number, or nil when the card's label already
/// IS the claim: a lone leg whose outcome is "Yes" or repeats the label. Any
/// market with two or more legs names every one — that is the whole defect.
///
/// #9170 — a leg is named with the same nicknames its market's matchup title
/// uses ("SEA Seahawks wins 4Q…" → "Seahawks wins 4Q…"); see `TickerMatchupName`.
func noveltyLegName(_ leg: RelatedFuture, in card: NoveltyCard) -> String? {
    let matchup = leg.cleanLabel ?? leg.marketName
    let name = TickerMatchupName.display(
        leg.outcomeName.trimmingCharacters(in: .whitespaces), matchup: matchup)
    guard card.legs.count == 1 else { return name }
    if name.isEmpty || name.caseInsensitiveCompare("Yes") == .orderedSame
        || name.caseInsensitiveCompare(card.label) == .orderedSame
        || name.caseInsensitiveCompare(TickerMatchupName.display(leg.marketName, matchup: matchup)) == .orderedSame {
        return nil
    }
    return name
}

private struct NoveltyCardView: View {
    let card: NoveltyCard
    let index: Int
    @Environment(\.dynamicTypeSize) private var dynamicTypeSize

    private static let maxLegs = 3
    private var isAX: Bool { dynamicTypeSize >= .xLarge }

    private var gradient: (Color, Color) {
        noveltyGradients[index % noveltyGradients.count]
    }

    /// The lead leg. `noveltyCards` never builds a card without one.
    private var future: RelatedFuture { card.legs[0] }

    private var namesLegs: Bool {
        noveltyLegName(future, in: card) != nil
    }

    var body: some View {
        NavigationLink(value: Route.futuresDetail(id: card.marketId)) {
            VStack(alignment: .leading, spacing: 8) {
                Text(card.label)
                    .font(.caption)
                    .fontWeight(.medium)
                    .foregroundStyle(.primary)
                    .lineLimit(isAX ? nil : 3)
                    .fixedSize(horizontal: false, vertical: true)

                if namesLegs {
                    VStack(alignment: .leading, spacing: 5) {
                        ForEach(card.legs.prefix(Self.maxLegs)) { leg in
                            let legName = Text(noveltyLegName(leg, in: card)
                                 ?? TickerMatchupName.display(leg.outcomeName, matchup: leg.cleanLabel ?? leg.marketName))
                                .font(.caption2)
                                .foregroundStyle(DS.textSecondaryReadable)
                                .lineLimit(isAX ? nil : 2)
                                .fixedSize(horizontal: false, vertical: true)
                            ViewThatFits(in: .horizontal) {
                                HStack(alignment: .firstTextBaseline, spacing: 6) {
                                    legName
                                    Spacer(minLength: 4)
                                    if let prob = leg.probability {
                                        HStack(alignment: .firstTextBaseline, spacing: 3) {
                                            Text(formatProbability(prob))
                                                .font(.subheadline)
                                                .fontWeight(.bold)
                                                .monospacedDigit()
                                            if let mark = SourceMarkButton(
                                                leg.sourceMark,
                                                number: leg.sourceMark?.state == .settled ? nil : prob,
                                                subject: leg.outcomeName,
                                                numberSize: 13,
                                                compactRow: true
                                            ) {
                                                mark.buttonStyle(.borderless)
                                            }
                                        }
                                        .fixedSize(horizontal: true, vertical: false)
                                    }
                                }
                                VStack(alignment: .leading, spacing: 3) {
                                    legName
                                    if let prob = leg.probability {
                                        HStack(alignment: .firstTextBaseline, spacing: 3) {
                                            Text(formatProbability(prob))
                                                .font(.subheadline)
                                                .fontWeight(.bold)
                                                .monospacedDigit()
                                            if let mark = SourceMarkButton(
                                                leg.sourceMark,
                                                number: leg.sourceMark?.state == .settled ? nil : prob,
                                                subject: leg.outcomeName,
                                                numberSize: 13,
                                                compactRow: true
                                            ) {
                                                mark.buttonStyle(.borderless)
                                            }
                                        }
                                    }
                                }
                            }
                        }
                    }
                    Spacer(minLength: 0)
                    HStack {
                        if card.legs.count > Self.maxLegs {
                            Text("+\(card.legs.count - Self.maxLegs) more")
                                .font(.caption2)
                                .foregroundStyle(.tertiary)
                        }
                        Spacer()
                        SourceBadge(source: future.source)
                    }
                } else {
                    Spacer()
                    HStack {
                        if let prob = future.probability {
                            HStack(alignment: .firstTextBaseline, spacing: 4) {
                                Text(formatProbability(prob))
                                    .font(.title3)
                                    .fontWeight(.bold)
                                    .monospacedDigit()
                                if let mark = SourceMarkButton(
                                    future.sourceMark,
                                    number: future.sourceMark?.state == .settled ? nil : prob,
                                    subject: future.outcomeName,
                                    numberSize: 16,
                                    compactRow: true
                                ) {
                                    mark.buttonStyle(.borderless)
                                }
                            }
                        }
                        Spacer()
                        SourceBadge(source: future.source)
                    }
                }
            }
            .padding(12)
            .frame(width: isAX ? (namesLegs ? 280 : 240) : (namesLegs ? 230 : 180), alignment: .topLeading)
            .frame(minHeight: 110, maxHeight: .infinity, alignment: .topLeading)
            .background(
                LinearGradient(
                    colors: [gradient.0, gradient.1],
                    startPoint: .topLeading,
                    endPoint: .bottomTrailing
                )
            )
            .clipShape(RoundedRectangle(cornerRadius: 12))
            .overlay(
                RoundedRectangle(cornerRadius: 12)
                    .strokeBorder(Color.secondary.opacity(0.1), lineWidth: 1)
            )
        }
        .buttonStyle(.plain)
    }
}

// MARK: - Championship Hero Card

private struct ChampionshipCard: View {
    let future: RelatedFuture
    let teamColor: Color
    var teamName: String = ""
    @Environment(\.dynamicTypeSize) private var dynamicTypeSize
    @ScaledMetric(relativeTo: .title) private var heroProb28Size12312: CGFloat = 28
    @ScaledMetric(relativeTo: .caption2) private var rankLabelSize12312: CGFloat = 8
    @ScaledMetric(relativeTo: .title3) private var rankValueSize12312: CGFloat = 20

    private var isAX: Bool { dynamicTypeSize >= .xLarge }

    private var shortTeam: String {
        TeamShortName.short(teamName)
    }

    var body: some View {
        NavigationLink(value: Route.futuresDetail(id: future.marketId)) {
            VStack(alignment: .leading, spacing: 10) {
                HStack {
                    Text(shortTeam)
                        .font(.caption2)
                        .fontWeight(.bold)
                        .foregroundStyle(teamColor)
                        .fixedSize(horizontal: false, vertical: true)
                    Spacer()
                    SourceBadge(source: future.source)
                }

                Text(future.cleanLabel ?? future.marketName)
                    .font(.caption)
                    .foregroundStyle(DS.textSecondaryReadable)
                    .lineLimit(isAX ? nil : 2)
                    .fixedSize(horizontal: false, vertical: true)

                let champChanceRow: some View = Group {
                    HStack(alignment: .firstTextBaseline, spacing: 6) {
                        if let verdict = relatedFutureVerdict(future) {
                            Text(verdict.label)
                                .font(.system(size: heroProb28Size12312, weight: .bold, design: .rounded))
                                .monospacedDigit()
                                .foregroundStyle(verdict == .won ? DS.emerald : teamColor)
                        } else {
                            Text(formatProbabilityOrDash(future.probability))
                                .font(.system(size: heroProb28Size12312, weight: .bold, design: .rounded))
                                .monospacedDigit()
                                .foregroundStyle(teamColor)
                        }
                        MovementPill(change: future.probabilityChange24h)
                    }
                }

                ViewThatFits(in: .horizontal) {
                    HStack(alignment: .bottom) {
                        champChanceRow
                        Spacer()
                        if let rank = future.rank {
                            VStack(spacing: 1) {
                                Text("RANK")
                                    .font(.system(size: rankLabelSize12312, weight: .semibold))
                                    .tracking(0.5)
                                    .foregroundStyle(DS.textSecondaryReadable)
                                Text("#\(rank)")
                                    .font(.system(size: rankValueSize12312, weight: .bold, design: .rounded))
                                    .foregroundStyle(.primary.opacity(0.7))
                            }
                            .fixedSize(horizontal: true, vertical: false)
                        }
                    }
                    VStack(alignment: .leading, spacing: 6) {
                        champChanceRow
                        if let rank = future.rank {
                            HStack(alignment: .firstTextBaseline, spacing: 4) {
                                Text("RANK")
                                    .font(.system(size: rankLabelSize12312, weight: .semibold))
                                    .tracking(0.5)
                                    .foregroundStyle(DS.textSecondaryReadable)
                                Text("#\(rank)")
                                    .font(.system(size: rankValueSize12312, weight: .bold, design: .rounded))
                                    .foregroundStyle(.primary.opacity(0.7))
                            }
                        }
                    }
                }

                // Probability bar
                GeometryReader { geo in
                    ZStack(alignment: .leading) {
                        Capsule()
                            .fill(Color.secondary.opacity(0.1))
                        Capsule()
                            .fill(teamColor.opacity(0.6))
                            .frame(width: max(2, geo.size.width * min(1, (future.probability ?? 0) / 0.5)))
                    }
                }
                .frame(height: 4)
            }
            .padding(14)
            .background(
                RoundedRectangle(cornerRadius: 14)
                    .fill(
                        LinearGradient(
                            colors: [teamColor.opacity(0.1), teamColor.opacity(0.03)],
                            startPoint: .topLeading,
                            endPoint: .bottomTrailing
                        )
                    )
            )
            .overlay(
                RoundedRectangle(cornerRadius: 14)
                    .strokeBorder(teamColor.opacity(0.2), lineWidth: 1)
            )
        }
        .buttonStyle(.plain)
    }
}

// MARK: - Award Card

private struct AwardCard: View {
    let future: RelatedFuture
    let teamColor: Color
    @Environment(\.dynamicTypeSize) private var dynamicTypeSize
    @ScaledMetric(relativeTo: .caption2) private var starSize12312: CGFloat = 9

    private var isAX: Bool { dynamicTypeSize >= .xLarge }

    var body: some View {
        NavigationLink(value: Route.futuresDetail(id: future.marketId)) {
            let layout = isAX
                ? AnyLayout(VStackLayout(alignment: .leading, spacing: 8))
                : AnyLayout(HStackLayout(spacing: 12))
            layout {
                HStack(spacing: 12) {
                    // Player headshot
                    PlayerHeadshotView(
                        player: future.matchedPlayer,
                        name: future.outcomeName,
                        teamColor: teamColor,
                        size: 44
                    )

                    // Name + award label
                    VStack(alignment: .leading, spacing: 3) {
                        Text(future.outcomeName)
                            .font(.subheadline)
                            .fontWeight(.semibold)
                            .lineLimit(isAX ? nil : 1)
                            .fixedSize(horizontal: false, vertical: isAX)
                            .foregroundStyle(.primary)
                        HStack(spacing: 4) {
                            Text("\u{2B50}")
                                .font(.system(size: starSize12312))
                            Text(shortAwardLabel(future.marketName, cleanLabel: future.cleanLabel))
                                .font(.caption2)
                                .fontWeight(.medium)
                                .foregroundStyle(DS.textSecondaryReadable)
                                .lineLimit(isAX ? nil : 1)
                                .fixedSize(horizontal: false, vertical: isAX)
                        }
                    }
                }

                if !isAX {
                    Spacer()
                }

                // Probability + movement + odds
                VStack(alignment: isAX ? .leading : .trailing, spacing: 2) {
                    HStack(spacing: 4) {
                        if let verdict = relatedFutureVerdict(future) {
                            Text(verdict.label)
                                .font(.title3)
                                .fontWeight(.bold)
                                .monospacedDigit()
                                .foregroundStyle(verdict == .won ? DS.emerald : teamColor)
                        } else { Text(formatProbabilityOrDash(future.probability))
                            .font(.title3)
                            .fontWeight(.bold)
                            .monospacedDigit()
                            .foregroundStyle(teamColor)
                        }
                        MovementPill(change: future.probabilityChange24h)
                    }
                    // L2-48: American moneyline removed — probability only (no-odds thesis).
                }
            }
            .frame(maxWidth: .infinity, alignment: .leading)
            .padding(12)
            .background(
                RoundedRectangle(cornerRadius: 12)
                    .fill(
                        LinearGradient(
                            colors: [teamColor.opacity(0.06), .clear],
                            startPoint: .leading,
                            endPoint: .trailing
                        )
                    )
            )
            .overlay(
                RoundedRectangle(cornerRadius: 12)
                    .strokeBorder(teamColor.opacity(0.12), lineWidth: 1)
            )
        }
        .buttonStyle(.plain)
    }
}

// MARK: - Game Grid (2-col)

private struct GameGrid: View {
    let futures: [RelatedFuture]
    let teamColor: Color
    let teamName: String
    @Environment(\.dynamicTypeSize) private var dynamicTypeSize

    var body: some View {
        let columns = dynamicTypeSize >= .xLarge
            ? [GridItem(.flexible(), spacing: 8)]
            : [GridItem(.flexible(), spacing: 8), GridItem(.flexible(), spacing: 8)]
        LazyVGrid(columns: columns, spacing: 8) {
            ForEach(futures) { future in
                GameCell(future: future, teamColor: teamColor, teamName: teamName)
            }
        }
    }
}

private struct GameCell: View {
    let future: RelatedFuture
    let teamColor: Color
    let teamName: String
    @Environment(\.dynamicTypeSize) private var dynamicTypeSize
    @ScaledMetric(relativeTo: .caption2) private var dateSize12312: CGFloat = 9
    @ScaledMetric(relativeTo: .caption2) private var arrowSize12312: CGFloat = 7
    @ScaledMetric(relativeTo: .footnote) private var cellProb13Size12312: CGFloat = 13

    private var isAX: Bool { dynamicTypeSize >= .xLarge }

    /// Geometry and colour only — a priceless row draws an empty bar and reads as
    /// not-favoured, which is honest. The percent TEXT uses the optional directly.
    private var prob: Double { future.probability ?? 0 }
    private var favored: Bool { prob > 0.5 }
    private var opponent: String { extractOpponent(future.marketName, teamName: teamName) }

    var body: some View {
        NavigationLink(value: Route.futuresDetail(id: future.marketId)) {
            ZStack(alignment: .leading) {
                // Background fill showing probability
                GeometryReader { geo in
                    Rectangle()
                        .fill(teamColor.opacity(favored ? 0.08 : 0.03))
                        .frame(width: geo.size.width * min(1, prob))
                }

                VStack(alignment: .leading, spacing: 4) {
                    // Date
                    // #4081 — a UTC-midnight `resolution_date` is a declared
                    // calendar date, not an instant; localising it drew the day
                    // before west of UTC.
                    if let text = CalendarDeadline.format(future.resolutionDate, style: .weekdayMonthDay) {
                        Text(text)
                            .font(.system(size: dateSize12312, weight: .medium))
                            .foregroundStyle(.tertiary)
                    }
                    // Opponent + probability
                    let rowLayout = isAX
                        ? AnyLayout(VStackLayout(alignment: .leading, spacing: 4))
                        : AnyLayout(HStackLayout(spacing: 4))
                    rowLayout {
                        Text(opponent)
                            .font(.caption)
                            .foregroundStyle(DS.textSecondaryReadable)
                            .lineLimit(isAX ? nil : 1)
                            .fixedSize(horizontal: false, vertical: isAX)
                        if !isAX {
                            Spacer(minLength: 4)
                        }
                        HStack(spacing: 2) {
                            if let verdict = relatedFutureVerdict(future) {
                                Text(verdict.label)
                                    .font(.system(size: cellProb13Size12312, weight: .bold, design: .rounded))
                                    .monospacedDigit()
                                    .foregroundStyle(verdict == .won ? DS.emerald : (favored ? teamColor : .secondary))
                            } else { Text(formatProbabilityOrDash(future.probability))
                                .font(.system(size: cellProb13Size12312, weight: .bold, design: .rounded))
                                .monospacedDigit()
                                .foregroundStyle(favored ? teamColor : .secondary)
                            }
                            if let change = future.probabilityChange24h, abs(change) >= 0.005 {
                                Image(systemName: change > 0 ? "arrow.up" : "arrow.down")
                                    .font(.system(size: arrowSize12312, weight: .bold))
                                    .foregroundStyle(change > 0 ? .green : .red)
                            }
                        }
                    }
                }
                .padding(.horizontal, 10)
                .padding(.vertical, 8)
            }
            .background(Color.secondary.opacity(0.06))
            .clipShape(RoundedRectangle(cornerRadius: 10))
            .overlay(
                RoundedRectangle(cornerRadius: 10)
                    .strokeBorder(Color.secondary.opacity(0.08), lineWidth: 1)
            )
        }
        .buttonStyle(.plain)
    }
}

// MARK: - Stat Props Section

private struct StatPropsSection: View {
    let futures: [RelatedFuture]
    let teamColor: Color
    var boxScore: [String: [String: Double]]? = nil
    var eventStatus: String? = nil
    var gamePeriod: String? = nil
    var gameClock: String? = nil
    var sportKey: String? = nil
    @ScaledMetric(relativeTo: .caption2) private var iconSize12312: CGFloat = 10
    @ScaledMetric(relativeTo: .caption) private var emojiSize12312: CGFloat = 12

    private var isLive: Bool { eventStatus == "live" }
    private var isFinished: Bool { EventState.isFinished(eventStatus) }
    private var hasBoxScore: Bool { boxScore != nil && !(boxScore?.isEmpty ?? true) }

    private var meaningful: [RelatedFuture] {
        futures.filter { ($0.probability ?? 0) > 0.02 && ($0.probability ?? 0) < 0.98 }
    }

    private var gameProgressValue: Double? {
        guard isLive else { return nil }
        return computeGameProgress(sport: sportKey, period: gamePeriod, clock: gameClock)
    }

    var body: some View {
        if !meaningful.isEmpty {
            let grouped = Dictionary(grouping: meaningful) { extractStatCategory($0.marketName) }
            let sortedGroups = grouped.sorted { $0.value.count > $1.value.count }

            VStack(alignment: .leading, spacing: 12) {
                HStack(spacing: 5) {
                    Image(systemName: (isLive && hasBoxScore) ? "sportscourt.fill" : "chart.bar.fill")
                        .font(.system(size: iconSize12312))
                    Text((isLive && hasBoxScore) ? "Live Game Props" : isFinished && hasBoxScore ? "Game Results" : "Game Props")
                        .font(.caption)
                        .fontWeight(.semibold)
                        .textCase(.uppercase)
                        .tracking(0.5)
                    if isLive && hasBoxScore {
                        Circle()
                            .fill(.red)
                            .frame(width: 6, height: 6)
                    }
                }
                .foregroundStyle((isLive && hasBoxScore) ? teamColor : .secondary)

                ForEach(Array(sortedGroups.prefix(3).enumerated()), id: \.offset) { _, group in
                    let config = getStatConfig(group.key)
                    let rows = group.value.sorted { ($0.probability ?? 0) > ($1.probability ?? 0) }

                    VStack(alignment: .leading, spacing: 6) {
                        HStack(spacing: 4) {
                            Text(config.emoji)
                                .font(.system(size: emojiSize12312))
                            Text(config.label)
                                .font(.caption)
                                .fontWeight(.semibold)
                                .foregroundStyle(DS.textSecondaryReadable)
                            if !((isLive || isFinished) && hasBoxScore) {
                                Text("(\(rows.count))")
                                    .font(.caption2)
                                    .foregroundStyle(.tertiary)
                            }
                        }

                        if (isLive || isFinished) && hasBoxScore {
                            // Full-width tracker rows
                            ForEach(Array(rows.prefix(4).enumerated()), id: \.element.id) { _, row in
                                StatTrackerRow(
                                    future: row,
                                    teamColor: teamColor,
                                    boxScore: boxScore!,
                                    isLive: isLive,
                                    gameProgress: gameProgressValue
                                )
                            }
                        } else {
                            // Pre-game: compact cards
                            ScrollView(.horizontal, showsIndicators: false) {
                                HStack(spacing: 8) {
                                    ForEach(Array(rows.prefix(4).enumerated()), id: \.element.id) { _, row in
                                        StatPropCard(future: row, teamColor: teamColor)
                                    }
                                }
                            }
                        }
                    }
                }
            }
        }
    }
}

// MARK: - Live/Completed Stat Tracker Row

private struct StatTrackerRow: View {
    let future: RelatedFuture
    let teamColor: Color
    let boxScore: [String: [String: Double]]
    let isLive: Bool
    var gameProgress: Double? = nil
    @Environment(\.dynamicTypeSize) private var dynamicTypeSize
    @ScaledMetric(relativeTo: .caption2) private var smallSize12312: CGFloat = 9
    @ScaledMetric(relativeTo: .caption2) private var lineTextSize12312: CGFloat = 10

    private var isAX: Bool { dynamicTypeSize >= .xLarge }

    private var playerName: String {
        let name = future.outcomeName
        if let idx = name.firstIndex(of: ":") {
            return String(name[..<idx]).trimmingCharacters(in: .whitespaces)
        }
        return name
    }

    private var lineText: String {
        let name = future.outcomeName
        if let idx = name.firstIndex(of: ":") {
            return String(name[name.index(after: idx)...]).trimmingCharacters(in: .whitespaces)
        }
        return ""
    }

    private var lineValue: Double? {
        guard let range = lineText.range(of: #"\d+\.?\d*"#, options: .regularExpression) else { return nil }
        return Double(lineText[range])
    }

    private var isOverBet: Bool {
        lineText.lowercased().contains("over") || lineText.hasSuffix("+")
    }

    private var statCategory: String {
        extractStatCategory(future.marketName)
    }

    private var currentValue: Double? {
        lookupBoxScore(playerName: playerName, stat: statCategory, boxScore: boxScore)
    }

    private var projected: Int? {
        guard isLive, let current = currentValue, let gp = gameProgress, gp > 0.08 else { return nil }
        return Int((current / gp).rounded())
    }

    private var hitLine: Bool? {
        guard let current = currentValue, let line = lineValue else { return nil }
        return isOverBet ? current > line : current < line
    }

    private var onPaceToHit: Bool? {
        guard let proj = projected, let line = lineValue else { return nil }
        return isOverBet ? Double(proj) > line : Double(proj) < line
    }

    var body: some View {
        HStack(spacing: 12) {
            PlayerHeadshotView(
                player: future.matchedPlayer,
                name: playerName,
                teamColor: teamColor,
                size: 44
            )

            VStack(alignment: .leading, spacing: 6) {
                // Player name
                Text(playerName)
                    .font(.subheadline)
                    .fontWeight(.semibold)
                    .lineLimit(isAX ? nil : 1)
                    .fixedSize(horizontal: false, vertical: isAX)

                // Current value + stat + projection/result
                let trackerLayout = isAX
                    ? AnyLayout(VStackLayout(alignment: .leading, spacing: 4))
                    : AnyLayout(HStackLayout(alignment: .firstTextBaseline, spacing: 6))
                trackerLayout {
                    HStack(alignment: .firstTextBaseline, spacing: 6) {
                        if let current = currentValue {
                            Text("\(Int(current))")
                                .font(.title2)
                                .fontWeight(.bold)
                                .monospacedDigit()
                                .foregroundStyle(teamColor)
                                .fixedSize()
                        }

                        Text(statCategory)
                            .font(.caption)
                            .foregroundStyle(DS.textSecondaryReadable)
                            .fixedSize(horizontal: false, vertical: true)
                    }

                    if !isAX {
                        Spacer()
                    }

                    if isLive {
                        // Projection
                        if let proj = projected {
                            VStack(alignment: isAX ? .leading : .trailing, spacing: 1) {
                                HStack(spacing: 3) {
                                    Image(systemName: "arrow.right")
                                        .font(.system(size: smallSize12312, weight: .bold))
                                    Text("\(proj)")
                                        .font(.callout)
                                        .fontWeight(.bold)
                                        .monospacedDigit()
                                }
                                .foregroundStyle(onPaceToHit == true ? .green : .orange)
                                Text("projected")
                                    .font(.system(size: smallSize12312))
                                    .foregroundStyle(.tertiary)
                            }
                        }
                    } else {
                        // Completed: result badge
                        if let hit = hitLine {
                            HStack(spacing: 3) {
                                Image(systemName: hit ? "checkmark.circle.fill" : "xmark.circle.fill")
                                    .accessibilityHidden(true)
                                Text(hit ? "Happened" : "Did not happen")
                                    .fixedSize(horizontal: false, vertical: true)
                            }
                            .font(.caption)
                            .fontWeight(.semibold)
                            .foregroundStyle(hit ? .green : .red)
                            .accessibilityElement(children: .combine)
                            .accessibilityLabel(hit ? "happened" : "did not happen")
                        }
                    }
                }

                // Progress bar toward line
                if let line = lineValue {
                    let current = currentValue ?? 0
                    let maxVal = max(line * 1.5, current * 1.2, 1)
                    let barProgress = min(1.0, current / maxVal)
                    let linePosition = min(1.0, line / maxVal)

                    let gaugeBar = GeometryReader { geo in
                        ZStack(alignment: .leading) {
                            // Track
                            RoundedRectangle(cornerRadius: 3)
                                .fill(Color.secondary.opacity(0.12))
                            // Fill
                            RoundedRectangle(cornerRadius: 3)
                                .fill(teamColor.opacity(0.7))
                                .frame(width: max(0, geo.size.width * barProgress))
                            // Line marker
                            RoundedRectangle(cornerRadius: 1)
                                .fill(Color.primary.opacity(0.4))
                                .frame(width: 2, height: 14)
                                .offset(x: max(0, geo.size.width * linePosition - 1))
                        }
                    }
                    .frame(height: 8)

                    let lineReadout: some View = Group {
                        HStack(spacing: 4) {
                            Text(lineText)
                                .font(.system(size: lineTextSize12312, weight: .medium))
                                .foregroundStyle(DS.textSecondaryReadable)
                                .fixedSize(horizontal: false, vertical: true)
                            if let prob = future.probability {
                                Text(formatProbability(prob))
                                    .font(.system(size: lineTextSize12312, weight: .semibold))
                                    .foregroundStyle(teamColor)
                                    .fixedSize(horizontal: true, vertical: false)
                            }
                        }
                    }

                    ViewThatFits(in: .horizontal) {
                        HStack(spacing: 8) {
                            gaugeBar
                            lineReadout.fixedSize()
                        }
                        VStack(alignment: .leading, spacing: 4) {
                            gaugeBar
                            lineReadout
                        }
                    }
                }
            }
        }
        .padding(.vertical, 8)
        .padding(.horizontal, 10)
        .background(
            RoundedRectangle(cornerRadius: 12)
                .fill(Color.secondary.opacity(0.04))
        )
        .overlay(
            RoundedRectangle(cornerRadius: 12)
                .strokeBorder(
                    isLive ? teamColor.opacity(0.2) : Color.secondary.opacity(0.08),
                    lineWidth: 1
                )
        )
    }
}

private struct StatPropCard: View {
    let future: RelatedFuture
    let teamColor: Color
    @Environment(\.dynamicTypeSize) private var dynamicTypeSize
    @ScaledMetric(relativeTo: .caption2) private var lineSize12312: CGFloat = 10

    private var isAX: Bool { dynamicTypeSize >= .xLarge }

    private var parsed: (player: String?, line: String?) {
        let name = future.outcomeName
        if let colonIdx = name.firstIndex(of: ":") {
            let player = String(name[..<colonIdx]).trimmingCharacters(in: .whitespaces)
            let line = String(name[name.index(after: colonIdx)...]).trimmingCharacters(in: .whitespaces)
            return (player, line)
        }
        return (name, nil)
    }

    var body: some View {
        NavigationLink(value: Route.futuresDetail(id: future.marketId)) {
            VStack(spacing: 6) {
                // Player headshot
                PlayerHeadshotView(
                    player: future.matchedPlayer,
                    name: parsed.player ?? "?",
                    teamColor: teamColor,
                    size: 36
                )

                // Gauge
                StatGauge(probability: future.probability, teamColor: teamColor, size: 48)

                // Player name
                Text(parsed.player ?? future.outcomeName)
                    .font(.caption2)
                    .fontWeight(.medium)
                    .lineLimit(isAX ? nil : 1)
                    .multilineTextAlignment(.center)
                    .fixedSize(horizontal: false, vertical: isAX)
                    .foregroundStyle(.primary)

                // Line
                if let line = parsed.line {
                    Text(line)
                        .font(.system(size: lineSize12312, weight: .semibold, design: .monospaced))
                        .foregroundStyle(DS.textSecondaryReadable)
                        .multilineTextAlignment(.center)
                        .fixedSize(horizontal: false, vertical: true)
                }
            }
            .frame(minWidth: isAX ? 140 : 80, maxWidth: isAX ? 180 : 80)
            .padding(.vertical, 10)
            .padding(.horizontal, 6)
            .background(
                RoundedRectangle(cornerRadius: 12)
                    .fill(Color.secondary.opacity(0.06))
            )
            .overlay(
                RoundedRectangle(cornerRadius: 12)
                    .strokeBorder(Color.secondary.opacity(0.08), lineWidth: 1)
            )
        }
        .buttonStyle(.plain)
    }
}

// MARK: - Semi-circular Stat Gauge

private struct StatGauge: View {
    /// Optional on purpose: a gauge with no price draws no arc and prints the
    /// absent marker, rather than a full-confidence "0%" over an empty dial.
    let probability: Double?
    let teamColor: Color
    var size: CGFloat = 48
    @ScaledMetric(relativeTo: .caption) private var pctSize12312: CGFloat = 12

    private var pct: Int { Int(((probability ?? 0) * 100).rounded()) }
    private var radius: CGFloat { (size - 6) / 2 }
    private var circumference: CGFloat { .pi * radius }
    private var offset: CGFloat { circumference * (1 - (probability ?? 0)) }

    var body: some View {
        VStack(spacing: -2) {
            Canvas { ctx, canvasSize in
                let center = CGPoint(x: canvasSize.width / 2, y: canvasSize.height * 0.9)
                let r = radius

                // Background arc
                var bgPath = Path()
                bgPath.addArc(center: center, radius: r, startAngle: .degrees(180), endAngle: .degrees(0), clockwise: false)
                ctx.stroke(bgPath, with: .color(.secondary.opacity(0.15)), lineWidth: 4)

                // Colored arc — omitted entirely when there is no price, so the
                // dial cannot imply a reading the payload never carried.
                if let probability {
                    let endAngle = Angle.degrees(180 + probability * 180)
                    var fgPath = Path()
                    fgPath.addArc(center: center, radius: r, startAngle: .degrees(180), endAngle: endAngle, clockwise: false)
                    ctx.stroke(
                        fgPath,
                        with: .color(teamColor.opacity(pct >= 50 ? 0.85 : 0.5)),
                        style: StrokeStyle(lineWidth: 4, lineCap: .round)
                    )
                }
            }
            .frame(width: size, height: size * 0.5)

            Text(formatProbabilityOrDash(probability))
                .font(.system(size: pctSize12312, weight: .bold, design: .rounded))
                .monospacedDigit()
                .foregroundStyle(probability != nil && pct >= 50 ? teamColor : .secondary)
        }
    }
}

// MARK: - Movement Pill

private struct MovementPill: View {
    let change: Double?
    @ScaledMetric(relativeTo: .caption2) private var arrowSize12312: CGFloat = 7
    @ScaledMetric(relativeTo: .caption2) private var textSize12312: CGFloat = 9

    var body: some View {
        if let change, abs(change) >= 0.005 {
            let isUp = change > 0
            let abs = abs(change * 100)
            HStack(spacing: 1) {
                Image(systemName: isUp ? "arrow.up" : "arrow.down")
                    .font(.system(size: arrowSize12312, weight: .bold))
                Text(String(format: "%.1f%%", abs))
                    .font(.system(size: textSize12312, weight: .semibold))
            }
            .foregroundStyle(isUp ? .green : .red)
            .padding(.horizontal, 5)
            .padding(.vertical, 2)
            .background((isUp ? Color.green : Color.red).opacity(0.12))
            .clipShape(Capsule())
        }
    }
}

// MARK: - Source Badge

private struct SourceBadge: View {
    let source: String?
    @ScaledMetric(relativeTo: .caption2) private var textSize12312: CGFloat = 9

    var body: some View {
        if let source, let label = sourceLabel(source) {
            Text(label)
                .font(.system(size: textSize12312, weight: .medium))
                .foregroundStyle(sourceColor(source))
                .padding(.horizontal, 6)
                .padding(.vertical, 2)
                .background(sourceColor(source).opacity(0.12))
                .clipShape(Capsule())
        }
    }
}

// MARK: - Player Headshot

private struct PlayerHeadshotView: View {
    let player: MatchedPlayer?
    let name: String
    let teamColor: Color
    var size: CGFloat = 44

    @State private var image: PlatformImage?
    @State private var loadFailed = false

    private var imageURLString: String? {
        if let headshot = player?.headshot, !headshot.isEmpty {
            return headshot
        }
        if let espnId = player?.espnId, !espnId.isEmpty {
            return "https://a.espncdn.com/combiner/i?img=/i/headshots/nba/players/full/\(espnId).png&w=\(Int(size * 2))&h=\(Int(size * 2))"
        }
        return nil
    }

    var body: some View {
        Group {
            if let image {
                Image(platformImage: image)
                    .resizable()
                    .scaledToFill()
            } else if loadFailed || imageURLString == nil {
                initialsView
            } else {
                initialsView  // Show initials while loading (no placeholder spinner)
            }
        }
        .frame(width: size, height: size)
        .clipShape(Circle())
        .task(id: imageURLString) {
            guard let urlString = imageURLString,
                  let url = URL(string: urlString) else {
                loadFailed = true
                return
            }
            image = await ImageCache.shared.image(for: url)
            if image == nil { loadFailed = true }
        }
    }

    private var initialsView: some View {
        ZStack {
            Circle()
                .fill(teamColor.opacity(0.15))
            if player != nil {
                // Ruling 387: A — render the player's deterministic initials inside
                // the same circle rather than a generic person silhouette.
                Text(KitInitials366B.initials(for: name, subjectKind: "person"))
                    .font(.system(size: size * 0.36, weight: .semibold, design: .rounded))
                    .lineLimit(1)
                    .minimumScaleFactor(0.45)
                    .frame(width: size * 0.82)
                    .foregroundStyle(teamColor)
            } else {
                // #4720 — was `String(name.prefix(1))`, one character of the raw
                // name. Same defect and same cure as `TeamLogoView`: the app's own
                // badge, not a fourth spelling of the rule.
                Text(TeamShortName.abbreviation(name))
                    .font(.system(size: size * 0.35, weight: .semibold, design: .rounded))
                    .lineLimit(1)
                    .minimumScaleFactor(0.45)
                    .frame(width: size * 0.82)
                    .foregroundStyle(teamColor)
            }
        }
    }
}

// MARK: - Series Markets Section

private struct SeriesMarketsSection: View {
    let markets: [SeriesMarket]
    @Environment(\.dynamicTypeSize) private var dynamicTypeSize
    @ScaledMetric(relativeTo: .caption2) private var icon10Size12312: CGFloat = 10
    @ScaledMetric(relativeTo: .caption2) private var arrow7Size12312: CGFloat = 7
    @ScaledMetric(relativeTo: .caption2) private var pct9Size12312: CGFloat = 9

    private var isAX: Bool { dynamicTypeSize >= .xLarge }

    /// Resolve "Yes"/"No" outcome names for series winner markets.
    private func resolvedName(_ outcome: SeriesMarketOutcome, marketName: String) -> String {
        let name = outcome.name
        let vsPattern = try! NSRegularExpression(
            pattern: #"[-–—]\s*(.+?)\s+vs\.?\s+(.+?)(?:\s*$|\s*[?])"#,
            options: .caseInsensitive
        )
        let range = NSRange(marketName.startIndex..., in: marketName)

        if name == "Yes", let match = vsPattern.firstMatch(in: marketName, range: range) {
            if let r = Range(match.range(at: 1), in: marketName) {
                return "\(marketName[r].trimmingCharacters(in: .whitespaces)) win series"
            }
        } else if name == "No", let match = vsPattern.firstMatch(in: marketName, range: range) {
            if let r = Range(match.range(at: 2), in: marketName) {
                return "\(marketName[r].trimmingCharacters(in: .whitespaces)) win series"
            }
        }
        return name
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            HStack(spacing: 5) {
                Image(systemName: "sportscourt")
                    .font(.system(size: icon10Size12312))
                Text("SERIES")
                    .font(.system(size: icon10Size12312, weight: .semibold))
                    .tracking(0.8)
            }
            .foregroundStyle(DS.textSecondaryReadable)

            ForEach(markets) { market in
                VStack(alignment: .leading, spacing: 4) {
                    Text(market.marketName)
                        .font(.caption2)
                        .foregroundStyle(DS.textSecondaryReadable)
                        .lineLimit(isAX ? nil : 1)
                        .fixedSize(horizontal: false, vertical: isAX)

                    ForEach(market.outcomes) { outcome in
                        let displayName = resolvedName(outcome, marketName: market.marketName)
                        let rowLayout = isAX
                            ? AnyLayout(VStackLayout(alignment: .leading, spacing: 2))
                            : AnyLayout(HStackLayout(spacing: 6))
                        rowLayout {
                            Text(displayName)
                                .font(.caption)
                                .foregroundStyle(.primary)
                                .lineLimit(isAX ? nil : 1)
                                .fixedSize(horizontal: false, vertical: isAX)
                            if !isAX {
                                Spacer()
                            }
                            HStack(spacing: 6) {
                                if let prob = outcome.probability {
                                    Text(formatProbability(prob))
                                        .font(.caption)
                                        .fontWeight(.bold)
                                        .monospacedDigit()
                                }
                                if let change = outcome.probabilityChange24h, abs(change) >= 0.005 {
                                    HStack(spacing: 1) {
                                        Image(systemName: change > 0 ? "arrow.up" : "arrow.down")
                                            .font(.system(size: arrow7Size12312, weight: .bold))
                                        Text(String(format: "%.1f%%", abs(change * 100)))
                                            .font(.system(size: pct9Size12312, weight: .semibold))
                                    }
                                    .foregroundStyle(change > 0 ? .green : .red)
                                }
                            }
                        }
                        .padding(.vertical, 1)
                    }

                    HStack {
                        Spacer()
                        // #4351: was `market.source ?? "kalshi"` — named or not drawn,
                        // and card faces omit single-venue Kalshi / Polymarket.
                        if let mark = SourceLabels.cardFaceLabel(for: market.source) {
                            Text(mark)
                                .font(.system(size: pct9Size12312))
                                .foregroundStyle(.tertiary)
                        }
                    }
                }
                .padding(8)
                .background(
                    RoundedRectangle(cornerRadius: 8)
                        .fill(Color.secondary.opacity(0.04))
                )
            }
        }
    }
}

// MARK: - Game Progress & Box Score Helpers

private func computeGameProgress(sport: String?, period: String?, clock: String?) -> Double? {
    guard let periodStr = period, let period = Int(periodStr), period > 0 else { return nil }

    let totalPeriods: Double
    let periodMinutes: Double

    let s = (sport ?? "").lowercased()
    if s.contains("ncaa") || s.contains("wncaa") {
        // College basketball: 2 halves of 20 min
        totalPeriods = 2
        periodMinutes = 20
    } else if s.contains("basketball") || s.contains("nba") || s.contains("wnba") {
        totalPeriods = 4
        periodMinutes = 12
    } else if s.contains("football") || s.contains("nfl") {
        totalPeriods = 4
        periodMinutes = 15
    } else if s.contains("hockey") || s.contains("nhl") {
        totalPeriods = 3
        periodMinutes = 20
    } else if s.contains("soccer") || s.contains("mls") || s.contains("epl") {
        totalPeriods = 2
        periodMinutes = 45
    } else if s.contains("baseball") || s.contains("mlb") {
        // Baseball: 9 innings, no clock
        totalPeriods = 9
        let progress = (Double(period) - 0.5) / totalPeriods
        return min(1.0, max(0.01, progress))
    } else {
        totalPeriods = 4
        periodMinutes = 12
    }

    // Parse clock "5:30" → 5.5 minutes remaining in period
    var remainingInPeriod = periodMinutes / 2 // default to midpoint
    if let clock = clock {
        let parts = clock.split(separator: ":")
        if parts.count == 2, let min = Double(parts[0]), let sec = Double(parts[1]) {
            remainingInPeriod = min + sec / 60.0
        } else if let sec = Double(clock) {
            remainingInPeriod = sec / 60.0
        }
    }

    let completedPeriods = Double(period - 1)
    let currentPeriodProgress = (periodMinutes - remainingInPeriod) / periodMinutes
    let totalProgress = (completedPeriods + currentPeriodProgress) / totalPeriods

    return min(1.0, max(0.01, totalProgress))
}

private func lookupBoxScore(playerName: String, stat: String, boxScore: [String: [String: Double]]) -> Double? {
    // Exact match
    if let stats = boxScore[playerName], let value = stats[stat] {
        return value
    }

    // Case-insensitive match
    let lower = playerName.lowercased()
    for (name, stats) in boxScore {
        if name.lowercased() == lower, let value = stats[stat] {
            return value
        }
    }

    // Last name match (handles "J. Tatum" vs "Jayson Tatum")
    let lastName = playerName.split(separator: " ").last.map(String.init) ?? playerName
    for (name, stats) in boxScore {
        let boxLastName = name.split(separator: " ").last.map(String.init) ?? name
        if boxLastName.lowercased() == lastName.lowercased(), let value = stats[stat] {
            return value
        }
    }

    return nil
}

#if DEBUG
extension RelatedFuturesView {
    /// Exposes the file-private `StatPropsSection` / `StatTrackerRow` for verdict-copy verification and rendering.
    static func statPropsSectionForTest488(
        futures: [RelatedFuture],
        teamColor: Color,
        boxScore: [String: [String: Double]],
        eventStatus: String
    ) -> AnyView {
        AnyView(
            StatPropsSection(
                futures: futures,
                teamColor: teamColor,
                boxScore: boxScore,
                eventStatus: eventStatus
            )
            .padding(12)
            .background(Color.cardBackground)
            .clipShape(RoundedRectangle(cornerRadius: 16))
        )
    }
}
#endif

