import SwiftUI

struct SpecialEventMarketsView: View {
    @Environment(\.accessibilityReduceMotion) private var accessibilityReduceMotion
    let markets: [GameMarketOther]
    let eventStatus: String?
    /// #6595 native half — the clock ``PreKickoffCertainty`` needs to tell a row
    /// that is about THIS game from one that was already decided before it began.
    ///
    /// NO DEFAULT, deliberately. A `nil` default would compile every present and
    /// future call site while silently disarming the guard on all of them, which
    /// is the one failure of this change that nothing would report.
    let commenceTime: Date?

    /// Internal, not `private`, for the reason given on `isWinProbabilityMarket`
    /// below and pressed by CERT-2620: a guard that claims a market is REACHABLE
    /// has to name the card it is reaching, and a test cannot name a card whose
    /// type it cannot see.
    struct MarketCategory: Identifiable {
        let id: String
        let title: String
        let subtitle: String
        var items: [MarketItem]
    }

    struct MarketItem: Identifiable {
        let id: String
        let name: String
        var outcomes: [OutcomeEntry]
    }

    struct OutcomeEntry: Identifiable {
        var id: String { label }
        let label: String
        var prob: Double
        var sourceCount: Int
        /// When `prob` was last observed (#4970). Absolute ISO or nil.
        ///
        /// The FIRST wire row's stamp, deliberately, because `prob` is also the
        /// first row's — two sources quoting one label are merged into one
        /// entry here and only the first one's number survives, so taking a
        /// different row's stamp would date a number that is not on screen.
        var observedAt: String?
        /// #9917 — did any venue price this row? A wire `null` used to become
        /// `prob: 0` and print `0%`; the absence now survives, so the row says
        /// nothing instead of inventing a number (web #8067).
        var priced: Bool = true
        /// #9917 — the settlement rail's grade, carried raw from the FIRST wire
        /// row (same reason as `observedAt`). `verdict(for:)` decides whether
        /// it may be said; this type only holds it.
        var isWinner: Bool? = nil
        var resolutionSource: String? = nil
        /// #9917 / #6595 — is this market the game's own question (a bare
        /// `A vs B`)? See `isGamesOwnQuestion`.
        var gamesOwnQuestion: Bool = false
        /// #11666 (Step E4) — additional venue settlement grades when multiple
        /// wire rows share the same outcome label, so `EventAtlasStates11666.verdictDisplay`
        /// can surface `"Pending"` when venues disagree.
        var additionalGrades: [(isWinner: Bool?, resolutionSource: String?)] = []
    }

    private static let categoryPatterns: [(pattern: String, category: String, subtitle: String)] = [
        ("first.*(?:score|td|touchdown|goal|basket)", "Game Props", "scoring & flow"),
        ("(?:halftime|half\\s*time|leader\\s*at)", "Game Props", "scoring & flow"),
        ("(?:overtime|OT\\b|extra\\s*time)", "Game Props", "scoring & flow"),
        ("(?:coin\\s*toss|gatorade|anthem|color)", "Novelty Props", "fun markets"),
        ("(?:mvp|most\\s*valuable)", "MVP", "game MVP probability"),
        ("(?:double\\s*double|triple\\s*double)", "Player Performance", "statistical milestones"),
        ("both\\s*teams?.*score", "Game Props", "scoring & flow"),
    ]

    private static func categorize(_ name: String) -> (category: String, subtitle: String) {
        let lower = name.lowercased()
        for (pattern, category, subtitle) in categoryPatterns {
            if lower.range(of: pattern, options: .regularExpression) != nil {
                return (category, subtitle)
            }
        }
        return ("Other Markets", "additional markets")
    }

    /// Internal for the same reason as `isWinProbabilityMarket` below (#5133):
    /// `categories` applies BOTH filters, and a test that cannot tell which of
    /// the two declined a row is a test that can be satisfied by the wrong one.
    static func isRedundantWithMarketMaps(_ m: GameMarketOther) -> Bool {
        let lower = m.marketName.lowercased()
        let outLower = m.outcomeName.lowercased()
        if lower.contains("spread") || lower.contains("handicap") { return true }
        if lower.contains("total") && (outLower.contains("over") || outLower.contains("under")) { return true }
        if lower.contains("moneyline") || lower.contains("winner") || lower.contains("match result") { return true }
        return false
    }

    /// A SCORING RACE — "…: Race to 14 Points" — which side reaches a score
    /// first.
    ///
    /// The web twin is `isScoringRaceMarket` in `frontend/lib/otherMarketGroups.ts`
    /// and the server's is `_SCORING_RACE_RE` in `backend/app/routes/events.py`;
    /// all three are the same pattern deliberately, because all three answer the
    /// same question. Narrower than "race to" on purpose: the SCORE UNIT is
    /// required, so a player race ("Race to 5 catches") — a shape nobody has
    /// measured — is left out rather than swept in by grammar.
    /// Is this market asking the GAME'S OWN question — the one the hero answers?
    ///
    /// #9917's guard, the Swift twin of web's `marketIsTheGamesOwnQuestion`
    /// (#6595). Web asks `canonicalMatchupTitle` for the bare matchup; that
    /// function builds its answer from our own two team names, so the equality
    /// it then checks can only fail when the title function refuses. What is
    /// left is the SHAPE, which is all this reads: no colon (`Set 1 Winner: A vs
    /// B`, `…?: A vs B` carry more than the matchup), no spaced-dash qualifier
    /// (`A vs B - Halftime Result`), exactly two `vs` sides.
    ///
    /// Why a live card needs it: a stale weekly container graded before first
    /// pitch arrives as ONE `is_winner: true` leg on the moneyline, which
    /// `isWinProbabilityMarket` cannot see (it needs two legs summing to ~1).
    /// Printing its `Won` would crown a side of a game still being played.
    static func isGamesOwnQuestion(_ marketName: String) -> Bool {
        let name = marketName.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !name.isEmpty, !name.contains(":") else { return false }
        if name.range(of: #"\s+[-–—]\s+"#, options: .regularExpression) != nil { return false }
        let sides = name
            .replacingOccurrences(of: #"\s+vs\.?\s+"#, with: "\u{0}", options: [.regularExpression, .caseInsensitive])
            .split(separator: "\u{0}", omittingEmptySubsequences: false)
        guard sides.count == 2 else { return false }
        return sides.allSatisfy { !$0.trimmingCharacters(in: .whitespaces).isEmpty }
    }

    static func isScoringRaceMarket(_ name: String) -> Bool {
        name.range(
            of: #"\brace to\s+\d+(?:\.\d+)?\s+points?\b"#,
            options: [.regularExpression, .caseInsensitive]
        ) != nil
    }

    /// Internal, not `private`, since #5133: a SwiftUI view's computed
    /// properties are invisible to XCTest, so the only way this filter's
    /// behaviour can be asserted in Swift at all is to let a test call it. Its
    /// wiring into `categories` is pinned by the source scan in
    /// `frontend/__tests__/ios/aScoringRaceStaysVisible5133.test.ts`.
    static func isWinProbabilityMarket(_ markets: [GameMarketOther]) -> Set<String> {
        var winProbMarkets: Set<String> = []
        let byMarket = Dictionary(grouping: markets) { $0.marketName }
        for (name, outcomes) in byMarket {
            // #5133 — a scoring race is a two-sided TEAM market that is not the
            // moneyline: the hero answers "who wins", the race answers "who
            // gets there first", and a game can be won by the side that lost
            // the race. From inside this heuristic the two shapes are identical,
            // so the race has to be named.
            //
            // MEASURED (`GET /api/events/14780145/game-markets`, 2026-09-11):
            // Kalshi ships six races per NFL game; five serve THREE rows and
            // survive this rule by accident, while `Race to 7 Points` serves
            // TWO — 0.56 / 0.44 — because its third row ("Neither team reaches
            // 7 points", 0.010) is dropped upstream. One race in six vanishing
            // while its siblings render is not a rule a reader can learn.
            if Self.isScoringRaceMarket(name) { continue }

            if outcomes.count == 2 {
                let probs = outcomes.compactMap(\.probability)
                if probs.count == 2, abs(probs[0] + probs[1] - 1.0) < 0.1 {
                    winProbMarkets.insert(name)
                }
            }
        }
        return winProbMarkets
    }

    private var isGameFinished: Bool {
        SettledQuote.isSettled(eventStatus)
    }

    /// Does THIS row get the frozen-quote treatment even though the game is not
    /// over? (#6595, native half.)
    ///
    /// ``isGameFinished`` asks about the EVENT and is the right question for a
    /// whole card. It cannot see a single row that stopped being a forecast
    /// before the game even started — which is what a stale container attached
    /// to a live event serves, and what this card drew as a filled bar at 100%
    /// over a tied 13th inning on 2026-09-16. ``PreKickoffCertainty`` carries the
    /// predicate and the measurement behind both of its clauses.
    ///
    /// Internal, not `private`, for CERT-2620's reason one step along: this view
    /// binds the predicate to its OWN `commenceTime` and `eventStatus`, and a
    /// test that can only reach `PreKickoffCertainty` directly cannot tell a
    /// correctly-wired card from one that never passes its clock through.
    func isFrozen(_ o: OutcomeEntry) -> Bool {
        PreKickoffCertainty.isFrozen(
            probability: o.prob,
            observedAt: o.observedAt,
            commenceTime: commenceTime,
            eventStatus: eventStatus
        )
    }

    /// Which of `outcomeRow`'s two pictures a row gets.
    ///
    /// Named and internal so the branch is a THING A TEST CAN HOLD. With the
    /// condition written inline in the body, a mutant that simply deletes
    /// `isFrozen(o)` from it leaves every test in
    /// `APreKickoffCertaintyIsNotALivePriceTests` green — they would all still be
    /// asking the predicate, which still answers correctly, about a card that had
    /// stopped listening. The body calls this and nothing else, so that mutant now
    /// has to come through here.
    ///
    /// It does not close the gap entirely and says so: a mutant that edits the
    /// BODY's two arms — swapping which branch draws the bar — is not reachable
    /// from any test in this target, because nothing here can render SwiftUI and
    /// read it back. That one is covered by the production LOOK, not by a test.
    enum RowTreatment: Equatable {
        /// A bar and a percent: a picture of a live distribution.
        case livePrice
        /// `SettledQuote.prefix` and no bar — the number, declared as frozen.
        case frozenQuote
        /// #9917 — the question is answered and the settlement rail says so:
        /// `Won` / `Lost` in the slot the price would take, no bar.
        case verdict(OutcomeVerdict)
        /// #9917 — no venue priced this row: its name and nothing else. Not a
        /// dash, not `0%` (notice 34: leave the space empty).
        case noPrice
    }

    /// May this row state its grade? (#9917, web's `outcomeVerdict`.)
    ///
    /// `OutcomeVerdict.verdict` IS the rule and is not re-derived: a retracted
    /// or missing `resolution_source` withholds, a null `is_winner` withholds,
    /// and while the game is NOT finished only an authoritative `won` crosses —
    /// which is what lets `run scored in the first inning? — Yes` say `Won` in
    /// the 6th without a defaulted `false` printing `Lost` on a leg still open.
    /// The one scope test added here is #6595's: while the game is live, the
    /// game's own question never gets a verdict, because the hero is answering
    /// it on the same screen.
    func verdict(for o: OutcomeEntry) -> OutcomeVerdict? {
        if !isGameFinished && o.gamesOwnQuestion { return nil }
        return OutcomeVerdict.verdict(
            isWinner: o.isWinner,
            resolutionSource: o.resolutionSource,
            marketResolved: isGameFinished
        )
    }

    /// Resolves the displayed settlement text for a verdict row (#11666 Step E4).
    /// Under `ReleaseSurfaces.isEventPageAtlasEnabled()`, routes all authoritative
    /// venue grades for the outcome through `EventAtlasStates11666.verdictDisplay`
    /// so disagreeing venues print `"Pending"` and agreeing venues print `"✓ Won"` / `"✗ Lost"`.
    func resolvedVerdictText(
        for o: OutcomeEntry,
        verdict v: OutcomeVerdict,
        atlasEnabled: Bool = ReleaseSurfaces.isEventPageAtlasEnabled()
    ) -> String {
        guard atlasEnabled else { return v.label }
        var allVerdicts: [OutcomeVerdict] = [v]
        if !(!isGameFinished && o.gamesOwnQuestion) {
            for grade in o.additionalGrades {
                if let extra = OutcomeVerdict.verdict(
                    isWinner: grade.isWinner,
                    resolutionSource: grade.resolutionSource,
                    marketResolved: isGameFinished
                ) {
                    allVerdicts.append(extra)
                }
            }
        }
        return EventAtlasStates11666.verdictDisplay(verdicts: allVerdicts, atlasEnabled: true) ?? v.label
    }

    /// Returns `true` only when the resolved verdict display is an agreed win
    /// (`"✓ Won"` under Atlas, or `.won` when Atlas is off), so a multi-venue
    /// disagreement (`"Pending"`) never inherits the first venue's bold emerald styling.
    func verdictIsWonHighlight(
        for o: OutcomeEntry,
        verdict v: OutcomeVerdict,
        atlasEnabled: Bool = ReleaseSurfaces.isEventPageAtlasEnabled()
    ) -> Bool {
        guard atlasEnabled else { return v == .won }
        return resolvedVerdictText(for: o, verdict: v, atlasEnabled: true) == EventAtlasStates11666.wonWithCheck
    }

    /// Order matters and mirrors web's `OutcomeBar`: a verdict is the strongest
    /// statement, then an unpriced row (true live or settled), then a frozen
    /// quote, then a live bar.
    func treatment(for o: OutcomeEntry) -> RowTreatment {
        if let v = verdict(for: o) { return .verdict(v) }
        if !o.priced { return .noPrice }
        return (isGameFinished || isFrozen(o)) ? .frozenQuote : .livePrice
    }

    /// Only a LIVE event's card can go quiet — web's
    /// `const live = !settled && !isPregameStatus(eventStatus)`.
    ///
    /// A scheduled game's game markets are polled on a far slower cadence than
    /// the two-minute live one, so applying the live bound before kickoff would
    /// mark every row on every upcoming page and the mark would stop meaning
    /// anything (`SourceAge`: "an age has value exactly when it is surprising").
    /// A settled card already says its prices are old, once, in its own header.
    private var isLiveEvent: Bool {
        !isGameFinished && !SettledQuote.isPregame(eventStatus)
    }

    /// Internal since CERT-2620, same reason as the types above: the overflow
    /// guard has to build the REAL category list from the real wire rows and
    /// find the real card, not re-implement the grouping and grade its own copy.
    var categories: [MarketCategory] {
        let winProbNames = Self.isWinProbabilityMarket(markets)
        let filtered = markets.filter { !Self.isRedundantWithMarketMaps($0) && !winProbNames.contains($0.marketName) }
        // #2086. What used to sit here was a price-band DELETION on a finished
        // game — `p > 0.01 && p < 0.99`, under a comment claiming it hid
        // "100%/0%" — and it was wrong three ways at once.
        //
        //   1. It removed exactly the rows a human would notice were wrong (the
        //      99% the issue was filed on) and KEPT exactly the rows a human
        //      would believe. Measured 2026-08-21 over 40 settled events: 117
        //      of 146 `other` rows survived that filter and rendered as live
        //      bars, 53 of them in the 0.40–0.60 coin-flip band.
        //   2. It DELETED rather than declared, so the reader was given a blank
        //      where an honest statement belonged (#2019).
        //   3. Its `guard let … else { return false }` silently dropped
        //      null-priced rows on a finished game while keeping them on a live
        //      one — a filter for prices quietly deciding a row's existence.
        //
        // Nothing is dropped now. A settled row keeps its place and says what
        // its number is, in `outcomeRow` below.
        guard !filtered.isEmpty else { return [] }

        var catMap: [String: MarketCategory] = [:]
        let categoryOrder = ["MVP", "Game Props", "Player Performance", "Novelty Props", "Other Markets"]

        for m in filtered {
            let name = m.marketName
            let (cat, sub) = Self.categorize(name)

            if catMap[cat] == nil {
                catMap[cat] = MarketCategory(id: cat, title: cat, subtitle: sub, items: [])
            }

            let itemIdx = catMap[cat]!.items.firstIndex(where: { $0.name == name })
            if let idx = itemIdx {
                let label = m.outcomeName
                if let oIdx = catMap[cat]!.items[idx].outcomes.firstIndex(where: { $0.label == label }) {
                    catMap[cat]!.items[idx].outcomes[oIdx].sourceCount += 1
                    catMap[cat]!.items[idx].outcomes[oIdx].additionalGrades.append((m.isWinner, m.resolutionSource))
                } else {
                    catMap[cat]!.items[idx].outcomes.append(
                        Self.entry(label: label, from: m)
                    )
                }
            } else {
                catMap[cat]!.items.append(
                    MarketItem(id: "\(cat)-\(name)", name: name, outcomes: [
                        Self.entry(label: m.outcomeName, from: m)
                    ])
                )
            }
        }

        return catMap.values
            .filter { !$0.items.isEmpty }
            .sorted { (categoryOrder.firstIndex(of: $0.title) ?? 99) < (categoryOrder.firstIndex(of: $1.title) ?? 99) }
    }

    /// One wire row as a card row (#9917: the grade, the market's scope and
    /// the absence of a price all survive; `prob` is 0 only as geometry for a
    /// row that `treatment` will never draw as a bar).
    static func entry(label: String, from m: GameMarketOther) -> OutcomeEntry {
        OutcomeEntry(
            label: label,
            prob: m.probability ?? 0,
            sourceCount: 1,
            observedAt: m.observedAt,
            priced: m.probability != nil,
            isWinner: m.isWinner,
            resolutionSource: m.resolutionSource,
            gamesOwnQuestion: isGamesOwnQuestion(m.marketName)
        )
    }

    /// WHERE THE AGE IS SAID ON ONE CARD — card header, every stale row, or
    /// nowhere.
    ///
    /// #4970's native half, and a direct port of `PropMiniCard`'s rule in
    /// `frontend/components/SpecialEventMarkets.tsx`. Read that component for
    /// the measurement behind the shape; the short version is that a per-row
    /// mark on a card whose rows are all equally stale is eight identical
    /// `41m ago`s stacked down one card, which is the grey-text noise notice 34
    /// bans — while ONE mark over a card holding a two-minute-old row and a
    /// 115-minute-old one is false about one of them.
    ///
    /// 🔴 THE MIXED CASE IS NOT HYPOTHETICAL ON THIS PLATFORM, and it is the
    /// defect that sent me looking. Production, 2026-09-16 16:5xZ, three live
    /// soccer events read in one pass:
    ///
    ///   15310931 "Second Half Result"  0.9955 / 0.525 / 0.0045 = **153%**,
    ///                                  ages 2 / 43 / 25 minutes
    ///   15313067 "Halftime Result"     = **182%**, ages 2 / 115 / 115
    ///   15307696 "First Team to Score" = **135%**, ages 49 / 284 / 284
    ///
    /// In every one of them the arithmetic excess IS the leg nothing refreshed,
    /// and the phone drew it as a peer of the fresh ones. This does not
    /// renormalise those numbers — narrowing a fresh 99.55% to make room for a
    /// 43-minute-old 52.5% would delete the true one to flatter the stale one,
    /// and display normalisation is `normalize_display_probs`' job upstream
    /// (gotcha #23, #3949). It says which number stopped being current.
    ///
    /// `now` is an argument (gotcha #44).
    struct AgeDecision: Equatable {
        /// The stamp the card header speaks with, or nil when it must not speak.
        let cardStamp: String?
        /// Whether each stale row draws its own mark.
        let showRowAges: Bool
    }

    static func ageDecision(
        _ outcomes: [OutcomeEntry],
        live: Bool,
        now: Date = Date()
    ) -> AgeDecision {
        guard live, !outcomes.isEmpty else {
            return AgeDecision(cardStamp: nil, showRowAges: false)
        }
        let stale = outcomes.filter {
            SourceAge.isStale($0.observedAt, now: now, after: SourceAge.Cadence.live.staleAfter)
        }
        // "All of them" and not "any of them": a card may only speak with one
        // voice when every row it speaks for has reached that age. Otherwise the
        // rows speak for themselves and the fresh ones stay silent.
        guard stale.count == outcomes.count else {
            return AgeDecision(cardStamp: nil, showRowAges: !stale.isEmpty)
        }
        return AgeDecision(
            cardStamp: SourceAge.oldestStamp(stale.map(\.observedAt)),
            showRowAges: false
        )
    }

    /// One card of the browser: the card and the family it is filed under.
    ///
    /// #10830 — replaces CERT-2620's per-category cap of five. That cap's
    /// lesson stands — production event 14780145 files `Race to 7 Points`
    /// (#5133) as the NINTH `Other Markets` card — and is now kept by the
    /// browser rather than by a per-category "Show N more": every card is a
    /// row, the window grows a page at a time, and a search crosses families.
    struct BrowseRow: Identifiable {
        var id: String { item.id }
        let family: String
        let item: MarketItem
    }

    /// Every card of every category, in category order — nothing capped and
    /// nothing dropped. Internal so the reachability guard can hold the REAL
    /// list the body browses (`NativeScoringRaceOverflowIsReachable5133Tests`).
    static func browseRows(_ categories: [MarketCategory]) -> [BrowseRow] {
        categories.flatMap { category in
            category.items.map { BrowseRow(family: category.title, item: $0) }
        }
    }

    /// How many outcomes a card shows before "Show all N". The order is
    /// `sortedOutcomes`' (a graded winner, then prices high to low, then the
    /// unpriced), so the cap keeps the answer and the likeliest rows on screen.
    static let outcomeDisplayCap = 5

    /// The outcomes a card draws: all of them once opened, otherwise the first
    /// ``outcomeDisplayCap``. Never drops a row — the rest are one tap away.
    static func displayedOutcomes(_ sorted: [OutcomeEntry], expanded: Bool) -> [OutcomeEntry] {
        expanded ? sorted : Array(sorted.prefix(outcomeDisplayCap))
    }

    /// The cards whose reader opened every outcome, by card id.
    @State private var openCards: Set<String> = []

    /// What a search over one card reads: its family, its question and every
    /// outcome's name, so "touchdown" finds the card and "Jeanty" finds the leg.
    static func searchText(_ row: BrowseRow) -> String {
        ([row.family, row.item.name] + row.item.outcomes.map(\.label)).joined(separator: " ")
    }

    var body: some View {
        let cats = categories
        if cats.isEmpty { EmptyView() }
        else {
            let rows = Self.browseRows(cats)
            VStack(alignment: .leading, spacing: 12) {
                VStack(alignment: .leading, spacing: 2) {
                    Text("More game odds")
                        .font(.headline)
                    // #3550 — "1 markets grouped by category" is what every US
                    // Open page printed, because a tennis event's props all
                    // arrive under one market name. The count is right; the
                    // noun was not agreeing with it.
                    let noun = rows.count == 1 ? "market" : "markets"
                    Text(
                        isGameFinished
                            ? "\(rows.count) \(noun) · \(SettledQuote.sectionNote)"
                            : "\(rows.count) \(noun)"
                    )
                    .font(.caption)
                    .foregroundStyle(.secondary)
                }

                // #10830 — the native twin of web's compact
                // `SpecialEventMarkets` (#10809): family pills, a search across
                // every family, and a bounded window. Each card is still drawn
                // by `propMiniCard`, so every row keeps its verdict, frozen-quote
                // and no-price treatment.
                MarketBrowserView(
                    label: "Game odds",
                    items: rows,
                    group: \.family,
                    searchText: Self.searchText,
                    searchPrompt: "team or market"
                ) { row in
                    propMiniCard(row.item)
                        .padding(.vertical, 4)
                }
            }
            .padding(12)
            .background(Color.cardBackground)
            .clipShape(RoundedRectangle(cornerRadius: 16))
        }
    }

    /// The one row renderer, live and settled.
    ///
    /// A settled row loses the BAR, not just the caption — the same shape web's
    /// `PropTravelBar.ResolvedMark` takes. A filled bar is a picture of a live
    /// distribution, and re-wording the label while leaving it up keeps the lie
    /// in the part of the row a reader actually looks at.
    ///
    /// #3550 — the label drops whatever the mini-card's own heading already
    /// says (`labelWithoutRedundantHeading`). Done HERE, at display, and not
    /// where `OutcomeEntry` is built, because the label is also this type's
    /// `id` and the key rows are deduplicated on: stripping is injective within
    /// one card (every row there shares the one heading), but making a
    /// venue-supplied identity depend on a presentation rule is how two rows
    /// quietly become one the day a venue names an outcome after a sibling
    /// market. The identity stays the venue's; only the printing changes.
    @ViewBuilder
    private func outcomeRow(
        _ o: OutcomeEntry,
        rank i: Int,
        under heading: String,
        showAge: Bool
    ) -> some View {
        let percent = Int((o.prob * 100).rounded())
        let rowTreatment = treatment(for: o)
        HStack(spacing: 6) {
            Text(labelWithoutRedundantHeading(o.label, under: heading))
                .font(.system(size: 11))
                .foregroundStyle(i == 0 ? .primary : .secondary)
                .lineLimit(2)
            Spacer()
            // #4970, the MIXED case only — the card speaks for its rows whenever
            // they agree (`ageDecision`). Drawn before the bar, as web draws it,
            // and only on a row that is still a live price: `isGameFinished`
            // returns below, so a settled card never reaches this line.
            // #4970's mark STAYS on a frozen row (#6595): "17h ago" beside "last
            // quote 100%" is the whole evidence that the number is not about the
            // game in progress. The finished-card suppression below is a
            // different case — that card says it once, in its own header.
            if showAge, !isGameFinished, Self.isLivePriced(rowTreatment) {
                PriceAgeMarkView(observedAt: o.observedAt, cadence: .live)
            }
            switch rowTreatment {
            case .verdict(let v):
                let atlasOn = ReleaseSurfaces.isEventPageAtlasEnabled()
                let isWon = verdictIsWonHighlight(for: o, verdict: v, atlasEnabled: atlasOn)
                (!atlasOn ? Text(v.label) : Text(resolvedVerdictText(for: o, verdict: v, atlasEnabled: true)))
                    .font(.system(size: 11, weight: isWon ? .bold : .regular, design: .monospaced))
                    .foregroundStyle(isWon ? DS.emerald : Color.secondary)
            case .noPrice:
                EmptyView()
            case .frozenQuote:
                Text("\(SettledQuote.prefix) \(percent)%")
                    .font(.system(size: 11, design: .monospaced))
                    .foregroundStyle(.secondary)
            case .livePrice:
                GeometryReader { geo in
                    RoundedRectangle(cornerRadius: 2)
                        .fill(i == 0 ? Color.purple.opacity(0.4) : Color.secondary.opacity(0.2))
                        .frame(width: geo.size.width * o.prob)
                }
                .frame(width: 60, height: 6)
                Text(formatProbability(o.prob))
                    .font(.system(size: 11, weight: .semibold, design: .monospaced))
                    .lineLimit(1)
                    .fixedSize(horizontal: true, vertical: false)
                    .frame(minWidth: 32, alignment: .trailing)
            }
        }
    }

    /// Does this row still carry a LIVE price? (#9917, web's `isLivePriced`.)
    /// A `Won` has no price for an age to be about, and an unpriced row has no
    /// price at all — counting either would let it decide whether the card may
    /// speak for its rows (#4970's denominator).
    static func isLivePriced(_ t: RowTreatment) -> Bool {
        t == .livePrice
    }

    /// Row order inside one card: a graded winner first (it is the answer),
    /// then prices high to low, then the rows nobody priced.
    func sortedOutcomes(_ outcomes: [OutcomeEntry]) -> [OutcomeEntry] {
        func rank(_ o: OutcomeEntry) -> Int {
            if verdict(for: o) == .won { return 2 }
            return o.priced ? 1 : 0
        }
        return outcomes.sorted {
            let (a, b) = (rank($0), rank($1))
            return a != b ? a > b : $0.prob > $1.prob
        }
    }

    private func propMiniCard(_ item: MarketItem) -> some View {
        let sorted = sortedOutcomes(item.outcomes)
        let maxSources = sorted.map(\.sourceCount).max() ?? 1
        let age = Self.ageDecision(
            sorted.filter { Self.isLivePriced(treatment(for: $0)) },
            live: isLiveEvent
        )

        return VStack(alignment: .leading, spacing: 4) {
            HStack {
                Text(item.name)
                    .font(.caption)
                    .fontWeight(.medium)
                    .lineLimit(2)
                Spacer()
                // #4970 CARD HALF — said once, for the card, when every row
                // under it agrees about having gone quiet.
                PriceAgeMarkView(observedAt: age.cardStamp, cadence: .live)
                if maxSources > 1 {
                    Text("\(maxSources)x")
                        .font(.system(size: 10, weight: .semibold))
                        .foregroundStyle(.blue)
                }
            }
            let isOpen = openCards.contains(item.id)
            let shown = Self.displayedOutcomes(sorted, expanded: isOpen)
            ForEach(shown.indices, id: \.self) { i in
                outcomeRow(shown[i], rank: i, under: item.name, showAge: age.showRowAges)
            }
            if sorted.count > Self.outcomeDisplayCap {
                Button {
                    ReduceMotionSupport.withMotion(.easeInOut(duration: 0.15), reduceMotion: accessibilityReduceMotion) {
                        if isOpen { openCards.remove(item.id) } else { openCards.insert(item.id) }
                    }
                } label: {
                    Text(isOpen ? "Show fewer" : "Show all \(sorted.count)")
                        .font(.footnote.weight(.semibold))
                        .frame(minHeight: 44, alignment: .leading)
                        .contentShape(Rectangle())
                }
                .buttonStyle(.plain)
                .accessibilityHint(isOpen ? "Shows the likeliest outcomes" : "Shows every outcome of \(item.name)")
            }
        }
        .padding(8)
        .background(Color.secondary.opacity(0.04))
        .clipShape(RoundedRectangle(cornerRadius: 8))
        .overlay(
            RoundedRectangle(cornerRadius: 8)
                .stroke(Color.barTrack.opacity(0.5), lineWidth: 0.5)
        )
    }
}
