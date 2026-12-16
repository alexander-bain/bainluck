import SwiftUI

private struct LiveOddsRefreshActiveKey13634: EnvironmentKey {
    static let defaultValue = false
}

extension EnvironmentValues {
    /// Direction 395 (#12538 / #13634) — Tenths belong ONLY on numbers pushed at
    /// sub-second stream pace. Cards refreshed on a timer (Discover 30s, Sports 30s,
    /// My Stuff 15s) and non-refreshing surfaces leave this default `false` in 1.0.8
    /// so every feed/card prints whole percents (`54%`). Kept as the fail-closed
    /// gate for 1.0.9 per-card sub-second streams (`#10090`).
    var liveOddsRefreshActive: Bool {
        get { self[LiveOddsRefreshActiveKey13634.self] }
        set { self[LiveOddsRefreshActiveKey13634.self] = newValue }
    }
}

/// #12616 (Decision 161-B, "chance first") — pure column grammar, scheduled
/// sportsbook projection admission, live tenths duel formatting, optional
/// three-way soccer draw row, and compact context-line formatting for
/// `EventCardView`.
enum CompactGameCard12616 {

    /// Resolves card-facing `currentOdds`:
    /// - #12824: when `heroProbabilitySource == "opening"`, strip win-chance fields
    ///   while retaining score projections.
    /// - #13775: when `currentOdds` is nil or carries no current probability on a
    ///   gradable non-settled event, fall back to `heroProbability` / `heroProbabilityAway`
    ///   (deriving `1 - home` only for two-way sports, preserving `#5363` away-withholding
    ///   on draw-priced sports when `heroProbabilityAway` is absent).
    nonisolated static func currentOddsForCard(_ event: FeedEventData) -> CurrentOdds? {
        if event.heroProbabilitySource == OpeningLineHero.openingSource {
            return OpeningLineHero.currentOddsForCard(
                event.currentOdds,
                heroSource: event.heroProbabilitySource
            )
        }
        if let existing = event.currentOdds,
           usableProbability(existing.homeProbability) != nil {
            return existing
        }
        guard event.heroProbabilitySource != "settled",
              EventState.canStillBeGraded(
                  event.status,
                  commenceTime: event.commenceTime?.asDate
              ),
              let heroHome = usableProbability(event.heroProbability) else {
            return event.currentOdds
        }
        let resolvedAway: Double? = {
            if let away = usableProbability(event.heroProbabilityAway) {
                return away
            }
            return DrawPricedWinner.sportPricesADraw(event.sport) ? nil : (1.0 - heroHome)
        }()
        if var existing = event.currentOdds {
            existing.homeProbability = heroHome
            existing.awayProbability = resolvedAway
            existing.homeRenderedPercent = nil
            existing.awayRenderedPercent = nil
            return existing
        }
        return CurrentOdds(
            capturedAt: event.heroProbabilityObservedAt,
            homeProbability: heroHome,
            awayProbability: resolvedAway,
            homeRenderedPercent: nil,
            awayRenderedPercent: nil,
            spread: nil,
            homeSpread: nil,
            overUnder: nil,
            projectedHomeScore: nil,
            projectedAwayScore: nil,
            bookmakerCount: nil,
            liveProjection: nil,
            drawProbability: nil
        )
    }

    /// Column headers above the team rows (`medium` context on the left,
    /// optional `Proj.` middle column on live cards under Ruling 204-C, and
    /// `large` primary answer on the right). A blank column draws no header.
    nonisolated struct ColumnHeaders: Equatable, Sendable {
        let medium: String?
        var pregame: String? = nil
        let large: String?

        var projected: String? { pregame }
        var hasAny: Bool { medium != nil || pregame != nil || large != nil }
    }

    /// Column headers for each game state under 161-B + Ruling 204-C:
    /// - Before (`isScheduled`): `Proj.` (medium) · `Chance` (large)
    /// - During (`isLive && !isSuspended`): `Score` (medium) · `Proj.` (middle, when live projection is admitted) · `Now` (large) — NO `Pregame` column
    /// - After (`isFinished`): `Pregame` (medium) · `Final` (large)
    /// - Suspended-and-started (`isSuspended`): neither (`No result reported`)
    nonisolated static func columnHeaders(
        isScheduled: Bool,
        isLive: Bool,
        isFinished: Bool,
        isSuspended: Bool,
        hasProjectedBefore: Bool,
        hasCurrentChance: Bool,
        hasPrematchChance: Bool,
        hasScore: Bool,
        hasProjectedLive: Bool = false
    ) -> ColumnHeaders {
        if isSuspended {
            return ColumnHeaders(medium: nil, pregame: nil, large: nil)
        }
        if isLive {
            return ColumnHeaders(
                medium: hasScore ? "Score" : nil,
                pregame: hasProjectedLive ? "Proj." : nil,
                large: hasCurrentChance ? "Now" : nil
            )
        }
        if isFinished {
            return ColumnHeaders(
                medium: hasPrematchChance ? "Pregame" : nil,
                pregame: nil,
                large: hasScore ? "Final" : nil
            )
        }
        if isScheduled {
            return ColumnHeaders(
                medium: hasProjectedBefore ? "Proj." : nil,
                pregame: nil,
                large: hasCurrentChance ? "Chance" : nil
            )
        }
        return ColumnHeaders(medium: nil, pregame: nil, large: nil)
    }

    // MARK: - Live streaming tenths ("Now", 161-B)

    /// Formats a single probability to tenths (`"64.2%"`), respecting the
    /// standing live rule that a live number never prints `0%`/`0.0%` or
    /// `100%`/`100.0%` (`"<1%"` below 1%, `">99%"` above 99%).
    nonisolated static func formatSingleLiveTenths(_ value: Double?) -> String? {
        guard let value, value.isFinite else { return nil }
        let pct = value * 100
        if pct < 1 { return belowOnePercent }
        if pct > 99 { return ">99%" }
        let tenths = min(990, max(10, Int(((value * 10000) / 10).rounded())))
        return String(format: "%.1f%%", Double(tenths) / 10.0)
    }

    /// Formats a two-sided live duel to tenths (`[away, home]`), anchoring the
    /// favourite so complement pairs in `[1%, 99%]` always sum to `100.0%`
    /// (`1000` tenths), while honouring `<1%` / `>99%` and withholding away on
    /// two-way complement soccer payloads (#5363).
    nonisolated static func liveTenthsStrings(
        away: Double?,
        home: Double?,
        awayIsWithheld: Bool
    ) -> (away: String?, home: String?) {
        if awayIsWithheld {
            return (away: nil, home: formatSingleLiveTenths(home))
        }
        guard let away, let home, away.isFinite, home.isFinite else {
            return (
                away: formatSingleLiveTenths(away),
                home: formatSingleLiveTenths(home)
            )
        }
        let awayPct = away * 100
        let homePct = home * 100
        if awayPct < 1 || awayPct > 99 || homePct < 1 || homePct > 99 {
            return (
                away: formatSingleLiveTenths(away),
                home: formatSingleLiveTenths(home)
            )
        }
        guard isComplementPair([away, home]) else {
            return (
                away: formatSingleLiveTenths(away),
                home: formatSingleLiveTenths(home)
            )
        }
        let total = away + home
        if away >= home {
            let favTenths = min(990, max(10, Int((((away / total) * 10000) / 10).rounded())))
            let dogTenths = 1000 - favTenths
            return (
                away: String(format: "%.1f%%", Double(favTenths) / 10.0),
                home: String(format: "%.1f%%", Double(dogTenths) / 10.0)
            )
        } else {
            let favTenths = min(990, max(10, Int((((home / total) * 10000) / 10).rounded())))
            let dogTenths = 1000 - favTenths
            return (
                away: String(format: "%.1f%%", Double(dogTenths) / 10.0),
                home: String(format: "%.1f%%", Double(favTenths) / 10.0)
            )
        }
    }

    // MARK: - Three-way draw row (soccer with explicit drawProbability)

    /// Returns a usable open probability in `(0, 1)`.
    nonisolated static func usableProbability(_ value: Double?) -> Double? {
        guard let value, value.isFinite, value > 0, value < 1 else { return nil }
        return value
    }

    /// True only when a draw-priced sport carries an explicit three-way reading
    /// (`away + draw + home ≈ 1`, with `draw > 0`), so the away figure is a real
    /// three-way away price rather than `1 - home`.
    nonisolated static func hasExplicitThreeWayCurrent(_ event: FeedEventData) -> Bool {
        guard DrawPricedWinner.sportPricesADraw(event.sport),
              let away = usableProbability(event.currentOdds?.awayProbability),
              let draw = usableProbability(event.currentOdds?.drawProbability),
              let home = usableProbability(event.currentOdds?.homeProbability) else {
            return false
        }
        let sum = away + draw + home
        return sum >= 0.95 && sum <= 1.05
    }

    nonisolated static func hasExplicitThreeWayPrematch(_ event: FeedEventData) -> Bool {
        guard DrawPricedWinner.sportPricesADraw(event.sport),
              let away = usableProbability(event.prematchOdds?.awayProbability),
              let draw = usableProbability(event.prematchOdds?.drawProbability),
              let home = usableProbability(event.prematchOdds?.homeProbability) else {
            return false
        }
        let sum = away + draw + home
        return sum >= 0.95 && sum <= 1.05
    }

    /// #5363 / #12616 — whether `current_odds` (`Chance` before, `Now` during,
    /// and the live/scheduled bar) withholds its away figure because the sport
    /// prices a draw and `current_odds` has no explicit three-way reading.
    nonisolated static func currentAwayIsWithheld(_ event: FeedEventData) -> Bool {
        DrawPricedWinner.sportPricesADraw(event.sport)
            && !hasExplicitThreeWayCurrent(event)
    }

    /// #5363 / #12616 — whether the resolved pre-match reading (`Pregame` column
    /// after, suspended pre-match row, and the finished bar) withholds its away
    /// figure because the sport prices a draw and `prematch_odds` has no
    /// explicit three-way reading.
    nonisolated static func prematchAwayIsWithheld(_ event: FeedEventData) -> Bool {
        DrawPricedWinner.sportPricesADraw(event.sport)
            && !hasExplicitThreeWayPrematch(event)
    }

    /// Formatted draw probability when a draw-priced sport carries an explicit
    /// `drawProbability` on the active reading (`Chance` before, `Now` during,
    /// `Pregame` after). Never invents a draw probability from `1 - home`.
    nonisolated static func drawChanceText(
        event: FeedEventData,
        isScheduled: Bool,
        isLive: Bool,
        isFinished: Bool,
        isSuspended: Bool,
        showsLiveTenths: Bool = false
    ) -> String? {
        guard DrawPricedWinner.sportPricesADraw(event.sport), !isSuspended else { return nil }
        if isLive {
            guard hasExplicitThreeWayCurrent(event),
                  let draw = usableProbability(event.currentOdds?.drawProbability) else { return nil }
            let servedDraw = (event.currentOdds?.awayRenderedPercent != nil
                && event.currentOdds?.homeRenderedPercent != nil)
                ? event.currentOdds?.drawRenderedPercent : nil
            return showsLiveTenths
                ? formatSingleLiveTenths(draw)
                : formatProbability(draw, renderedPercent: servedDraw)
        }
        if isScheduled {
            guard hasExplicitThreeWayCurrent(event),
                  let draw = usableProbability(event.currentOdds?.drawProbability) else { return nil }
            let servedDraw = (event.currentOdds?.awayRenderedPercent != nil
                && event.currentOdds?.homeRenderedPercent != nil)
                ? event.currentOdds?.drawRenderedPercent : nil
            return formatProbability(draw, renderedPercent: servedDraw)
        }
        if isFinished {
            guard hasExplicitThreeWayPrematch(event),
                  let draw = usableProbability(event.prematchOdds?.drawProbability) else { return nil }
            let servedDraw = (event.prematchOdds?.awayRenderedPercent != nil
                && event.prematchOdds?.homeRenderedPercent != nil)
                ? event.prematchOdds?.drawRenderedPercent : nil
            return formatProbability(draw, renderedPercent: servedDraw)
        }
        return nil
    }

    // MARK: - Pregame notch on ProbabilityBar

    /// The pregame away share in `(0, 1)` for the 6pt bar's notch on live and
    /// finished cards when a pre-match reading exists. Matches the active bar's
    /// footing:
    /// - Three-way bar (`barShowsThreeWayDraw == true`): divides pure `away` by
    ///   `away + home + draw` (or withholds `nil` on draw-priced sports when
    ///   `prematchDraw` is absent, since a two-way complement cannot separate
    ///   `away` from `draw`).
    /// - Two-way bar (`barShowsThreeWayDraw == false`): places the notch at the
    ///   pregame left-segment boundary `(away + draw) / (away + home + draw)`
    ///   (`away / (away + home)` when `draw == 0`, or `1 - homeShare` when a
    ///   three-way pregame reading sits over a two-way `[not-home | home]` bar).
    nonisolated static func pregameBarNotch(
        prematch: PrematchReading?,
        prematchDraw: Double? = nil,
        barShowsThreeWayDraw: Bool? = nil,
        sportPricesADraw: Bool = false,
        isLive: Bool,
        isFinished: Bool,
        isSuspended: Bool
    ) -> Double? {
        guard !isSuspended, isLive || isFinished, let prematch else { return nil }
        // Ruling 204-C / Direction 199: during a live game, only a served kickoff
        // `prematch_odds` reading places a pregame tick — never `opening_odds`.
        if isLive && !prematch.isServed {
            return nil
        }
        let usableDraw = usableProbability(prematchDraw)
        let threeWayBar = barShowsThreeWayDraw ?? (usableDraw != nil)
        if threeWayBar && sportPricesADraw && usableDraw == nil {
            return nil
        }
        let draw = usableDraw ?? 0
        let sum = prematch.awayProbability + prematch.homeProbability + draw
        guard sum.isFinite, sum > 0 else { return nil }
        let numerator = threeWayBar ? prematch.awayProbability : (prematch.awayProbability + draw)
        let share = numerator / sum
        guard share > 0, share < 1 else { return nil }
        return share
    }

    /// Ruling 204-C — formats an admitted live in-play projected final (`LiveProjectedFinal2920.card`)
    /// for the `Proj.` column on phone game cards, matching the game page headline
    /// (`EventSportHeadlines12472.formatLiveProjectedColumnNumber`) and website card:
    /// whole numbers on points sports (football, basketball) and one decimal on goals (soccer).
    nonisolated static func liveProjectedColumnLabels(
        printed: LiveProjectedFinalAdmission2920.Printed?,
        awayScore: Int?,
        homeScore: Int?
    ) -> (away: String, home: String)? {
        guard let printed else { return nil }
        switch printed.admitted.provenance.unit {
        case .points:
            return (away: "\(printed.away)", home: "\(printed.home)")
        case .goals:
            let safeAway = max(printed.admitted.away, Double(awayScore ?? 0))
            let safeHome = max(printed.admitted.home, Double(homeScore ?? 0))
            return (
                away: String(format: "%.1f", safeAway),
                home: String(format: "%.1f", safeHome)
            )
        }
    }

    // MARK: - Quiet grey context line (12.5pt, #6B6B76 / DS.textSecondaryReadable)

    /// Compact single-line live projected score (`"Projected 121–100"`, or
    /// `"Projected (90 min) 1–2"` on regulation soccer), in away–home card order.
    nonisolated static func liveContextText(_ printed: LiveProjectedFinalAdmission2920.Printed) -> String {
        let prefix = printed.admitted.provenance.period == .regulation
            ? "Projected (90 min)"
            : "Projected"
        return "\(prefix) \(printed.away)\u{2013}\(printed.home)"
    }

    /// Combines the optional live projected final and optional pregame starting
    /// chance (`"Projected 118–109 · Pregame 54%–46%"`) into one quiet grey
    /// context line on live cards (#12616, Decision 161-B).
    nonisolated static func combinedLiveContextText(
        projected: LiveProjectedFinalAdmission2920.Printed?,
        pregameClause: String?
    ) -> String? {
        var parts: [String] = []
        if let projected {
            parts.append(liveContextText(projected))
        }
        if let pregameClause, !pregameClause.isEmpty {
            parts.append(pregameClause)
        }
        guard !parts.isEmpty else { return nil }
        return parts.joined(separator: " \u{00B7} ")
    }

    /// Compact single-line finished pregame projected score (`"Projected 21–24"`,
    /// or `"Projected (90 min) 1–2"` on regulation soccer), in away–home card order.
    nonisolated static func finalContextText(_ comparison: FinalForecastComparison11296.Comparison) -> String {
        let prefix = comparison.label == FinalForecastComparison11296.label90Min
            ? "Pregame projection (90 min)"
            : "Pregame projection"
        return "\(prefix) \(comparison.away)\u{2013}\(comparison.home)"
    }

    // MARK: - Ruling 182-A + inline "pregame" beside live win chance

    /// Matches `pregame_records_caption` strings (`"TOR 77-80 · BAL 76-81"`,
    /// `"FLA 12-4-3 · CAR 10-5-2"`) so game cards never print the records bubble.
    nonisolated static func isRecordsCaption(_ text: String?) -> Bool {
        guard let trimmed = text?.trimmingCharacters(in: .whitespacesAndNewlines),
              !trimmed.isEmpty else { return false }
        let pattern = #"^[A-Za-z0-9.\- ]+\s+\d{1,3}-\d{1,3}(?:-\d{1,3})?\s*[\u{00B7}•|]\s*[A-Za-z0-9.\- ]+\s+\d{1,3}-\d{1,3}(?:-\d{1,3})?$"#
        return trimmed.range(of: pattern, options: .regularExpression) != nil
    }

    /// Returns a cleaned reason string when `text` is non-empty and not a team
    /// records caption (`182-A`).
    nonisolated static func sanitizedReason(_ text: String?) -> String? {
        guard let trimmed = text?.trimmingCharacters(in: .whitespacesAndNewlines),
              !trimmed.isEmpty,
              !isRecordsCaption(trimmed) else { return nil }
        return trimmed
    }

    /// Per-row percentage cells (`"54%"`, `"46%"`, `"25%"`) under the `"Pregame"`
    /// column header on live game cards — never repeating `"pregame"` per row,
    /// never `"opened"`, respecting #5363 away withholding on two-way soccer
    /// complements, and including `draw` when an explicit three-way pre-match
    /// reading is present.
    nonisolated static func liveSidePregameLabels(
        event: FeedEventData,
        prematch: PrematchReading?
    ) -> (away: String?, home: String?, draw: String?) {
        guard let reading = prematch else { return (nil, nil, nil) }
        let awayWithheld = prematchAwayIsWithheld(event)
        let awayText: String? = awayWithheld
            ? nil
            : formatProbability(reading.awayProbability, renderedPercent: reading.percents[0])
        let homeText = formatProbability(reading.homeProbability, renderedPercent: reading.percents[1])
        let drawText: String?
        if hasExplicitThreeWayPrematch(event),
           let draw = usableProbability(event.prematchOdds?.drawProbability) {
            let servedDraw = (event.prematchOdds?.awayRenderedPercent != nil
                && event.prematchOdds?.homeRenderedPercent != nil)
                ? event.prematchOdds?.drawRenderedPercent : nil
            drawText = formatProbability(draw, renderedPercent: servedDraw)
        } else {
            drawText = nil
        }
        return (away: awayText, home: homeText, draw: drawText)
    }

    /// #13013 (`246: A`) — Shared uniform cap (`17.5 pt`) for `HeadlineStyleTable199.names(.card)`
    /// across standard (`.xSmall`…`.xxxLarge`) game cards so every card on a screen draws
    /// team names at the exact same point size rather than shrinking per card.
    nonisolated static func uniformCardNameFontSize(scaledBaseSize: CGFloat) -> CGFloat {
        min(scaledBaseSize, 17.5)
    }

    /// #13013 (`246: A`) — True when the scheduled `"Proj."` column fits alongside
    /// `Chance` and the full uniform team-name size without clipping a single-word
    /// team name; when false (e.g. `"Timberwolves"` at `.xxxLarge` on a `318 pt` row),
    /// the projection moves cleanly to the quiet footer line instead of shrinking the name.
    nonisolated static func scheduledInlineProjectedFits(
        awayShortName: String,
        homeShortName: String,
        nameFontSize: CGFloat,
        projColWidth: CGFloat,
        chanceColWidth: CGFloat,
        gutter: CGFloat,
        availableRowWidth: CGFloat = 318
    ) -> Bool {
        let nonNameBudget: CGFloat = 42 + projColWidth + gutter + chanceColWidth
        let availableNameWidth = availableRowWidth - nonNameBudget
        guard availableNameWidth >= 56 else { return false }
        let widestWord = CardTeamNameSizing.widestWordWidth(
            names: [awayShortName, homeShortName],
            fontSize: nameFontSize,
            weight: .bold
        )
        return widestWord <= availableNameWidth
    }

    /// Whether the `"Pregame"` / `"Proj."` column (`48pt` at `.large`) fits beside `Score`
    /// and `Now` without squeezing or breaking a single-word team name
    /// (`"Timberwolves"`, `"Buccaneers"`) at the uniform card team-name font size.
    nonisolated static func liveInlinePregameFits(
        awayShortName: String,
        homeShortName: String,
        typeSize: DynamicTypeSize,
        availableRowWidth: CGFloat = 318
    ) -> Bool {
        guard !typeSize.isAccessibilitySize else { return false }
        let scale: CGFloat
        switch typeSize {
        case .xSmall: scale = 0.88
        case .small: scale = 0.94
        case .medium: scale = 0.97
        case .large: scale = 1.0
        case .xLarge: scale = 1.08
        case .xxLarge: scale = 1.15
        default: return false // .xxxLarge drops Pregame/Proj. column to context fallback
        }
        // Crest + gaps (42) + Score (44 cap) + gutter (18) + Proj/Pregame (44 cap) + gap (14) + Now (86 cap).
        let scoreW = min(44 * scale, 44)
        let midW = min(44 * scale, 44)
        let nowW = min(82 * scale, 86)
        let nonNameBudget: CGFloat = 42 + scoreW + 18 + midW + 14 + nowW
        let availableNameWidth = availableRowWidth - nonNameBudget
        guard availableNameWidth >= 56 else { return false }
        let nameSize = uniformCardNameFontSize(scaledBaseSize: HeadlineStyleTable199.nameBaseSize(.card) * scale)
        let widestWord = CardTeamNameSizing.widestWordWidth(
            names: [awayShortName, homeShortName],
            fontSize: nameSize,
            weight: .bold
        )
        return widestWord <= availableNameWidth
    }
}

private extension String {
    nonisolated func map<T>(_ transform: (String) -> T) -> T {
        transform(self)
    }
}

/// #12616 / #9034 — Web's `cardProjectedFinal` (`frontend/lib/projectedFinalPair.ts`)
/// ported for scheduled native game cards (`Before`: `Projected` medium column).
/// Lives outside `EventCardView.swift` so live/finished cards never read the
/// bare `projectedHomeScore` / `projectedAwayScore` fields (#2920).
enum ScheduledCardProjectedFinal12616 {
    nonisolated struct Pair: Equatable, Sendable {
        let away: Int
        let home: Int
    }

    /// Decision 815: A — exact copy for the game's page when a scheduled game
    /// in a projected-final league has no spread and total posted yet.
    nonisolated static let pendingNoticeText815A = "No projected final yet. It arrives when a spread and total are posted, usually the day before."

    /// Call 386 rule 3 — outside NFL/NBA, the server polls spreads/totals within
    /// two hours of kickoff, so soccer drops the "usually the day before." clause.
    nonisolated static let pendingNoticeTextSoccerCall386 = "No projected final yet. It arrives when a spread and total are posted."

    nonisolated static func pendingNoticeText(for sportKey: String?) -> String {
        let lower = (sportKey ?? "").lowercased()
        if lower == "soccer" || lower.hasPrefix("soccer_") {
            return pendingNoticeTextSoccerCall386
        }
        return pendingNoticeText815A
    }

    /// Sports/leagues where we project a final score once sportsbook spread and
    /// total lines exist (football, basketball, soccer). Baseball (run line),
    /// hockey (puck line), tennis, fighting/MMA, golf, cricket and undeclared
    /// sports never project a final and return false.
    nonisolated static func sportSupportsProjectedFinal(_ sportKey: String?) -> Bool {
        guard FinalForecastComparison11296.unit(forSport: sportKey) != nil else { return false }
        return SportVocab.forSport(sportKey).sportsbookSpreadIsAMargin
    }

    /// Call 386 rule 1 — a game only expects a projected final when either a
    /// sportsbook prices it (`betting` entry or `betting_book_count > 0` in
    /// `win_probability_sources`) or the sport key is `americanfootball_nfl` /
    /// `basketball_nba` (`SCHEDULED_FULL_MARKET_SPORTS`).
    nonisolated static func expectsProjectedFinalForPricing(
        sportKey: String?,
        winProbabilitySources: [String: WinProbSource]?
    ) -> Bool {
        let lower = (sportKey ?? "").trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        if lower == "americanfootball_nfl" || lower == "basketball_nba" {
            return true
        }
        guard let sources = winProbabilitySources else { return false }
        if let betting = sources["betting"]?.value?.doubleValue, betting.isFinite {
            return true
        }
        if let count = sources["betting_book_count"]?.value?.doubleValue, count.isFinite, count > 0 {
            return true
        }
        return false
    }

    nonisolated static func hasRawPositiveProjectedScorePair(odds: CurrentOdds?) -> Bool {
        guard let odds,
              let home = odds.projectedHomeScore,
              let away = odds.projectedAwayScore,
              home.isFinite, away.isFinite,
              home > 0, away > 0 else { return false }
        return Int(exactly: home.rounded()) != nil && Int(exactly: away.rounded()) != nil
    }

    nonisolated static func isPendingBeforeKickoff(
        status: String?,
        commenceTime: Date?,
        sportKey: String?,
        odds: CurrentOdds?,
        winProbabilitySources: [String: WinProbSource]?,
        hasAdmittedProjection: Bool,
        now: Date = Date()
    ) -> Bool {
        guard !hasAdmittedProjection else { return false }
        if let status {
            let trimmed = status.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
            if !trimmed.isEmpty, trimmed != "scheduled" {
                return false
            }
        }
        guard EventState.canStillBeGraded(status, commenceTime: commenceTime, now: now),
              !EventState.hasStarted(commenceTime: commenceTime, now: now) else {
            return false
        }
        guard sportSupportsProjectedFinal(sportKey) else { return false }
        guard !hasRawPositiveProjectedScorePair(odds: odds) else { return false }
        return expectsProjectedFinalForPricing(
            sportKey: sportKey,
            winProbabilitySources: winProbabilitySources
        )
    }

    nonisolated static func card(_ event: FeedEventData) -> Pair? {
        let cardOdds = CompactGameCard12616.currentOddsForCard(event)
        let canGrade = EventState.canStillBeGraded(
            event.status,
            commenceTime: event.commenceTime?.asDate
        )
        return resolve(
            odds: event.currentOdds,
            sportKey: event.sport,
            homeChance: canGrade ? cardOdds?.homeProbability : nil,
            awayChance: canGrade ? cardOdds?.awayProbability : nil
        )
    }

    nonisolated static func resolve(
        odds: CurrentOdds?,
        sportKey: String?,
        homeChance: Double? = nil,
        awayChance: Double? = nil
    ) -> Pair? {
        guard FinalForecastComparison11296.unit(forSport: sportKey) != nil else { return nil }
        let vocab = SportVocab.forSport(sportKey)
        guard vocab.sportsbookSpreadIsAMargin else { return nil }
        guard let odds,
              let home = odds.projectedHomeScore,
              let away = odds.projectedAwayScore,
              home.isFinite, away.isFinite,
              home > 0, away > 0 else { return nil }
        guard let roundedHome = Int(exactly: home.rounded()),
              let roundedAway = Int(exactly: away.rounded()) else { return nil }
        if ProjectedFinalChanceGuard240A.conflicts(
            projectedHome: Double(roundedHome),
            projectedAway: Double(roundedAway),
            homeChance: homeChance,
            awayChance: awayChance,
            sportKey: sportKey
        ) {
            return nil
        }
        return Pair(away: roundedAway, home: roundedHome)
    }
}

/// Quiet `12.5pt` grey context line (`DS.textSecondaryReadable`) under the 6pt
/// bar on compact game cards (#12616, Decision 161-B). Single line whenever it
/// fits; stacks cleanly at large Dynamic Type instead of clipping digits.
struct CompactProjectedContextLine12616: View {
    let text: String
    let spokenText: String
    let accessibilityId: String

    @ScaledMetric(relativeTo: .caption) private var fontSize: CGFloat = 12.5

    private var font: Font {
        .system(size: min(fontSize, 20), weight: .regular).monospacedDigit()
    }

    var body: some View {
        let clauses = text.components(separatedBy: " \u{00B7} ")
        Group {
            if clauses.count == 2 {
                ViewThatFits(in: .horizontal) {
                    Text(text)
                        .font(font)
                        .foregroundStyle(DS.textSecondaryReadable)
                        .lineLimit(1)
                        .fixedSize(horizontal: true, vertical: false)
                    VStack(alignment: .leading, spacing: 2) {
                        Text(clauses[0])
                        Text(clauses[1])
                    }
                    .font(font)
                    .foregroundStyle(DS.textSecondaryReadable)
                    .fixedSize(horizontal: false, vertical: true)
                }
            } else {
                Text(text)
                    .font(font)
                    .foregroundStyle(DS.textSecondaryReadable)
                    .fixedSize(horizontal: false, vertical: true)
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .accessibilityElement(children: .ignore)
        .accessibilityLabel(spokenText)
        .accessibilityIdentifier(accessibilityId)
    }
}
