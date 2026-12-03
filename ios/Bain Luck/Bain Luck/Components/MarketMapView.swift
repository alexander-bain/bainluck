import SwiftUI

// MARK: - Marker Types

private enum MarkerType: String {
    case actual, pre, proj, final_

    var dotColor: Color {
        switch self {
        case .actual: return Color(hex: "#16a34a")
        case .final_: return Color(hex: "#0f172a")
        case .pre: return Color(hex: "#94a3b8")
        case .proj: return Color(hex: "#0f172a")
        }
    }

    var symbolName: String {
        switch self {
        case .actual: return "diamond.fill"
        case .final_: return "square.fill"
        case .pre: return "circle.dashed"
        case .proj: return "circle.inset.filled"
        }
    }
}

private struct MapMarker: Identifiable {
    let id: String
    let value: Double
    let type: MarkerType
    let label: String
    let displayValue: String
}

// MARK: - Main View

struct MarketMapView: View {
    let gameMarkets: GameMarketsResponse
    let eventStatus: String?
    /// #4018 — the clock half of "can a final still arrive?". A status alone
    /// cannot answer it: `suspended` is also worn by fixtures that have not been
    /// played yet (#4021), and those keep their projection.
    var commenceTime: Date? = nil
    let homeTeam: String
    let awayTeam: String
    let homeAbbr: String?
    let awayAbbr: String?
    let homeColor: Color
    let awayColor: Color
    let sportKey: String?
    var homeSpread: Double?
    /// #9483 / #11296 — the live full-game forecast, from the SAME admitted
    /// in-play pair the headline prints (`EventDetailView.liveForecast11296`).
    /// While the game is live this is the ONLY thing the full-game PROJECTION
    /// tile may read: nil — refused, absent, or a surface that never passes
    /// one — draws no tile. Never `homeSpread`, which this payload can leave
    /// nil while carrying a different `spread`, and never the rung nearest a
    /// coin flip, which is a market threshold and not a projected final.
    var liveForecast: MarketMapRail.LiveMarginForecast? = nil
    var overUnder: Double?
    /// #6290 — `opening_odds.over_under`, the combined total the market closed
    /// pre-game on. The ONLY number on this payload a `PRE-GAME` tile may name
    /// once the game is on; ``overUnder`` above is the line right now and moves
    /// with the score. See ``MarketMapRail/pregameLine(isLive:opening:current:)``.
    ///
    /// Quoted for the WHOLE game, so only the full-game totals card may read it:
    /// the halves have no opening of their own and draw no tile while live
    /// rather than borrow this one from the wrong scope.
    var openingOverUnder: Double? = nil
    var homeScore: Int?
    var awayScore: Int?
    /// #4982 — has the card ABOVE this one already told the reader we do not
    /// hold the played count?
    ///
    /// Deliberately has NO default. This view cannot see its siblings, so the
    /// page has to answer it, and a defaulted `false` would let the next surface
    /// that renders a map reintroduce the duplicated admission silently — which
    /// is exactly how the two sentences came to sit a screen-third apart in the
    /// first place. `ScoreDifferentialChartView.statesPlayedCountAbsence` is the
    /// one function that computes it.
    let absenceStatedAbove: Bool

    /// #7943 — what each half was actually played to, so the four half maps can
    /// state a RESULT the way the full-game cards above them already do.
    ///
    /// Passed in rather than derived here: the number comes from
    /// `espn_history`, which this view is not given and should not be — the
    /// page holds the history for the segment table already. Keeping the rule
    /// in ``HalfScores`` also keeps it unit-testable without a view.
    ///
    /// Defaults to `.none`, which is exactly the old behaviour (no marker), so
    /// a surface that renders a map without a history is unchanged.
    var halfScores: HalfScores.Pair = .none

    /// #10830 — the maps whose reader opened every line of the ladder, by
    /// card title. Closed is the default: the card draws the lines the game is
    /// poised on (or the result decided) and one tap reaches the rest.
    @State private var expandedLadders: Set<String> = []
    @Environment(\.accessibilityReduceMotion) private var accessibilityReduceMotion
    @Environment(\.accessibilityDifferentiateWithoutColor) private var accessibilityDifferentiateWithoutColor
    @Environment(\.dynamicTypeSize) private var dynamicTypeSize
    @ScaledMetric(relativeTo: .caption) private var ladderLabelColumnWidth: CGFloat = MarketMapLadderLayout.labelColumnWidth
    @ScaledMetric(relativeTo: .caption) private var ladderPercentFontSize: CGFloat = 10
    @ScaledMetric(relativeTo: .caption) private var ladderValueColumnWidth: CGFloat = MarketMapLadderLayout.valueColumnWidth

    private var differentiateWithoutColor: Bool {
        DifferentiateWithoutColorSupport.isEnabled(accessibilityDifferentiateWithoutColor)
    }
    /// `-launch_expand_sections` (LaunchRig) starts every ladder open for the
    /// camera, which cannot tap "All N lines". Off for every reader.
    private static let rigOpensLadders = LaunchRig.expandsCollapsedSections()

    /// The ring drawn around every marker dot on a density rail.
    ///
    /// #3820 named it. It was a `2` written twice — once in the `stroke` and,
    /// implicitly, nowhere at all in the positioning, which is how the dot came
    /// to be clamped by a width 2 pt narrower than the one it drew at. A stroke
    /// is centred on the shape's edge, so the drawn dot is `dotSize + this`
    /// wide, and both readers now take that from the same constant.
    private static let markerStrokeWidth: CGFloat = 2

    /// #3430 — both competitors of one matchup, so the pair rule decides.
    /// #8793 — through the map's own rule, which swaps a name the pair rule
    /// could not shorten for its badge, so `by N+` survives the label column.
    private var sides: (away: String, home: String) {
        MarketMapRail.mapSideLabels(
            away: awayTeam, home: homeTeam,
            awayServed: awayAbbr, homeServed: homeAbbr
        )
    }
    private var hAbbr: String { sides.home }
    private var aAbbr: String { sides.away }
    private var isDone: Bool { EventState.isFinished(eventStatus) }
    private var isLive: Bool { eventStatus == "live" }

    /// #4018 — whether a forecast on this card is still a forecast of anything.
    /// Distinct from `isDone`, which stays the SETTLED test: a suspended game must
    /// not have its partial score published as a FINAL.
    private var canStillBeGraded: Bool {
        EventState.canStillBeGraded(eventStatus, commenceTime: commenceTime)
    }
    private var isPre: Bool { !isDone && !isLive }
    /// The sport's own words and rail width. Was a pair of local `switch`es
    /// that knew four sports and no tennis, so a US Open match got basketball's
    /// ±18 rail and "Projected total points" over a 26.5 GAME line.
    private var vocab: SportVocab { SportVocab.forSport(sportKey) }

    // MARK: - The full-game margin map's own rungs and unit (#3552 / #3533)

    /// #9483 — ONE PROBABILITY FAMILY PER DRAWN LADDER (Authority 0655Z, Root
    /// 0704Z). A family is one venue's one original market: `source` +
    /// `_market_id`, the question catalog's own grouping. On 15195971 the
    /// full-game spreads were three families — kalshi/66190657 (28 rows),
    /// polymarket/66873535 and polymarket/66832951 — merged into one rung set,
    /// so the density and the ladder read Polymarket's DEN by 3.5+ at 33% above
    /// Kalshi's DEN by 2.5+ at 29.5%: a distribution no venue quoted.
    struct SpreadFamilyKey: Hashable, Comparable {
        /// The served `source`, nil where none is served.
        let source: String?
        /// The served `_market_id`, nil where none is served.
        let marketId: Int?

        /// Source, then id; an unserved id sorts after every served one.
        static func < (a: Self, b: Self) -> Bool {
            if a.source != b.source {
                switch (a.source, b.source) {
                case let (x?, y?): return x < y
                case (.some, nil): return true
                default: return false
                }
            }
            switch (a.marketId, b.marketId) {
            case let (x?, y?): return x < y
            case (.some, nil): return true
            default: return false
            }
        }
    }

    /// The families in draw order: the one with the most rungs first — the
    /// one the card draws — ties to key order, then every other family in key
    /// order. Deterministic whatever order the payload served the rows in.
    static func familyDrawOrder(_ rungCounts: [SpreadFamilyKey: Int]) -> [SpreadFamilyKey] {
        rungCounts.keys.sorted { a, b in
            let (ca, cb) = (rungCounts[a] ?? 0, rungCounts[b] ?? 0)
            return ca != cb ? ca > cb : a < b
        }
    }

    /// Every full-game spread family, each read out on its own, in draw order.
    /// Internal so tests can ask which family the card draws.
    var fullMarginFamilies: [(key: SpreadFamilyKey, map: SpreadRungs.Map)] {
        let rows = (gameMarkets.spreads ?? []).filter { isFullGameSpread($0.marketName) }
        let maps = Dictionary(grouping: rows) {
            SpreadFamilyKey(source: $0.source, marketId: $0._marketId)
        }.mapValues {
            SpreadRungs.map(from: $0.map(Self.leg), home: homeTeam, away: awayTeam, sportUnit: vocab.unit)
        }
        return Self.familyDrawOrder(maps.mapValues(\.rungs.count)).compactMap { key in
            maps[key].map { (key: key, map: $0) }
        }
    }

    /// What the full margin map may draw, and the unit it is drawn in: the
    /// drawn family's rungs and nothing from any other family.
    ///
    /// Read once and passed down, because three things have to agree about it —
    /// the card, the empty-chrome gate that decides whether the card exists,
    /// and the footnote that explains what the card withheld. That is #3503's
    /// rule, and computing it three times is how it gets broken.
    private var fullMarginData: SpreadRungs.Map {
        fullMarginFamilies.first?.map
            ?? SpreadRungs.map(from: [], home: homeTeam, away: awayTeam, sportUnit: vocab.unit)
    }

    /// The unit the FULL totals map is drawn in, read from the markets on it
    /// rather than from the sport (#3509). See `SportVocab.totalsUnit`.
    private var fullTotalUnit: String {
        vocab.totalsUnit(quotedBy: fullGameTotals.map(\.marketName))
    }
    /// True where the scoreboard counts what THIS map's rungs are quoted in.
    ///
    /// `vocab.scoreboardCountsTheUnit` answers the same question about the
    /// SPORT's unit, and that is the question the margin maps need. A totals
    /// map whose rungs quote something else — soccer corners on a goals
    /// scoreboard — has to ask it about the rungs, or it draws the scoreboard's
    /// number on a rail that does not measure it.
    private func scoreboardCounts(_ mapUnit: String) -> Bool {
        vocab.scoreboardCountsTheUnit && mapUnit == vocab.unit
    }
    /// The EVENT-level over/under (`overUnder`) and spread (`homeSpread`) are
    /// quoted in the sport's unit, so they belong only on a map drawn in it.
    ///
    /// Weaker than ``scoreboardCounts(_:)`` on purpose: tennis's scoreboard
    /// does not count games, but the event's O/U IS a game line and does belong
    /// on the games map. Caught on the LOOK — the Braves–Phillies bases map
    /// printed `PROJECTION 8.3`, the game's RUNS line, over rungs of 2.5–5.5
    /// bases, and once #3509 handed the rail back to the market's own lines
    /// that stray marker took the axis with it (7 · 8 · 9+).
    private func sportUnitLineApplies(_ mapUnit: String) -> Bool {
        mapUnit == vocab.unit
    }
    /// The noun a subtitle prints. `totalsUnit` returns `""` where no unit is
    /// true of every rung, and `"Projected total \("")"` is a sentence with a
    /// trailing space — so the maps say "scoring" there, the same word
    /// `TotalPointsSpectrumView` uses for the same absence. Display only: the
    /// gates above compare the RAW value against `vocab.unit`.
    private func displayUnit(_ mapUnit: String) -> String {
        mapUnit.isEmpty ? "scoring" : mapUnit
    }

    /// The scoreboard's two numbers, ONLY where they count the thing this
    /// map's rail is drawn in (ux/1034 B5, ported from `MarketMapSection.tsx`).
    ///
    /// On a tennis match they are SETS (`1 — 1`) and the rail is GAMES, so
    /// every downstream use — the ACTUAL margin marker, the ACTUAL total
    /// marker, the live pace projection — was comparing sets against a game
    /// line and printing the answer as a fact. Nulled once here rather than at
    /// each use: there are several call sites across the maps on this page, and
    /// a gate per site is a gate somebody adds one more site beside.
    private var scoredHomeScore: Int? {
        vocab.scoreboardCountsTheUnit ? (gameMarkets.homeScore ?? homeScore) : nil
    }
    private var scoredAwayScore: Int? {
        vocab.scoreboardCountsTheUnit ? (gameMarkets.awayScore ?? awayScore) : nil
    }
    /// Pace is derived from the scoreboard, so it inherits the same gate.
    private var scoredPace: GameMarketPace? {
        vocab.scoreboardCountsTheUnit ? gameMarkets.pace : nil
    }
    /// #9708 — the live ACTUAL + PROJECTED pair draws only on a pace with
    /// standing against the header's score (``LivePaceStanding``): a scoreless
    /// 0 projects nothing, and a pace from an older score would put an ACTUAL
    /// on this rail that the header above it contradicts. Both readers (the
    /// markers and the empty-chrome predicate) take it from here. #9944 — the
    /// early game is anchored to the same opening the Pre-game marker draws.
    private var liveProjection: (projected: Double, scored: Int)? {
        LivePaceStanding.projection(scoredPace, openingTotal: fullGameOpeningTotal(fullTotalUnit),
                                    scoreboardHome: homeScore, scoreboardAway: awayScore)
    }

    /// The sentence a suppressed map owes the reader, once the match is under
    /// way and the missing tile would otherwise be conspicuous.
    private var unitMismatchNote: String? {
        // #4982 — said ONCE per page. The Score Differential chart sits directly
        // above these maps and, when it draws, opens with the same admission in
        // its own words ("Played games are not captured yet — the scoreboard
        // reports sets"). #3503 made this one sentence instead of four by
        // deduping within this view; this is the same rule applied across the
        // two views, which neither could do alone.
        //
        // Suppressing the footnote does NOT re-orphan the tiles it explains: the
        // reader has been given the reason one card earlier, in a sentence that
        // names the same two units. Where the chart is absent or silent the flag
        // is false and this view speaks, so the explanation is never lost — only
        // ever said by whichever card the reader reaches first.
        //
        // #3465's tense and #3509/#3533's withheld-tile gate did not move — they
        // now live beside this one in `MarketMapRail.mapUnitMismatchNote`, so the
        // cross-card count can be asserted without rasterising this view.
        // #3509 — owed only where a map ON SCREEN actually withheld its
        // scoreboard tile. The gate used to be "the sport is tennis", which is
        // now too broad in a way that prints a falsehood: a doubles map whose
        // only rung is `"Total Sets O/U 2.5"` quotes SETS, the scoreboard
        // reports SETS, nothing is withheld — and the footnote underneath it
        // still said "this market quotes games". Each half of this reads the
        // same selector its own map builds its markers behind (#3503's rule:
        // a pointer and the thing it points at are gated together, or the next
        // person to change one orphans the other).
        //
        // #3533 — and each half now asks whether the sentence describes ITS
        // map, not whether the scoreboard counts the sport's unit. The two
        // questions are different the moment a map is drawn in something other
        // than `vocab.unit`: a tennis SET margin map withholds nothing (the
        // scoreboard reports sets) and the note under it would have said "this
        // market quotes games" about a card containing no game line at all. The
        // totals half had the same latent falsehood, reachable as soon as a
        // sets totals map draws; both are gated by one predicate now.
        let marginWithheld = showsAnyMarginMap && vocab.noteDescribesMap(quotedBy: fullMarginData.unit)
        let totalWithheld = !totalMapIsEmptyChrome && vocab.noteDescribesMap(quotedBy: fullTotalUnit)
        return MarketMapRail.mapUnitMismatchNote(
            vocab: vocab,
            statedAbove: absenceStatedAbove,
            isLive: isLive,
            isDone: isDone,
            mapWithheldATile: marginWithheld || totalWithheld
        )
    }

    private var hasSpreads: Bool { !(gameMarkets.spreads ?? []).isEmpty }
    // `hasTotals` used to gate the totals column. It asked whether rows EXIST,
    // which is a different question from whether any of them draw — the tennis
    // card in #3503 had a row and drew nothing from it. `showsAnyTotalMap` is
    // the question the layout actually needs, so the weaker one is gone rather
    // than left beside it for someone to reach for.

    var body: some View {
        if !showsAnyMap { EmptyView() }
        else {
            // #10830 — ONE map on screen, chosen from a row of tabs, on every
            // size class (#5656: the wide layout is not a second layout). The
            // native twin of web's compact `MarketMapSection` (#10809): the
            // cards themselves are unchanged and carry every rule they did; the
            // browser only decides which one is drawn.
            VStack(alignment: .leading, spacing: 8) {
                MarketBrowserView(
                    label: "Game maps",
                    items: mapEntries,
                    group: \.title,
                    searchText: \.title,
                    searchable: false
                ) { entry in
                    mapEntryCard(entry)
                }
                unitMismatchFootnote
            }
        }
    }

    // MARK: - The maps as one browsable list (#10830)

    /// One drawable map. Built from the SAME selectors the cards and the
    /// empty-chrome gates read, so a tab exists exactly when its card draws.
    struct MapEntry: Identifiable {
        enum Kind {
            case fullMargin
            case halfMargin(label: String, half: GameHalf, outcomes: [GameMarketOutcome],
                            closed: ClosedHalfMarkets.Binding?)
            case fullTotal
            case halfTotal(label: String, half: GameHalf, outcomes: [GameMarketOutcome],
                           closed: ClosedHalfMarkets.Binding?)
        }
        let id: String
        let title: String
        let kind: Kind
    }

    /// Margin maps first, then totals — the order the narrow layout always
    /// stacked them in, so the first tab is the card the phone opened on.
    /// Internal so tests can ask which cards draw (#10850).
    var mapEntries: [MapEntry] {
        var entries: [MapEntry] = []
        if hasSpreads && !marginMapIsEmptyChrome {
            entries.append(MapEntry(
                id: "full-margin",
                title: vocab.marginTitle(quotedBy: fullMarginData.unit),
                kind: .fullMargin
            ))
        }
        // A half can have its own quoted or closed rows without full-game spreads.
        entries += halfMarginGroups.map {
            MapEntry(id: "margin-\($0.id)", title: $0.id,
                     kind: .halfMargin(label: $0.id, half: $0.half, outcomes: $0.outcomes,
                                       closed: $0.closed))
        }
        if !totalMapIsEmptyChrome {
            entries.append(MapEntry(
                id: "full-total",
                title: vocab.totalTitle(quotedBy: fullGameTotals.map(\.marketName)),
                kind: .fullTotal
            ))
        }
        entries += halfTotalGroups.map {
            MapEntry(id: "total-\($0.id)", title: $0.id,
                     kind: .halfTotal(label: $0.id, half: $0.half, outcomes: $0.outcomes,
                                      closed: $0.closed))
        }
        return entries
    }

    /// Internal so a test can photograph one card (#10850).
    @ViewBuilder
    func mapEntryCard(_ entry: MapEntry) -> some View {
        switch entry.kind {
        case .fullMargin:
            marginMapCard
        case let .halfMargin(label, half, outcomes, closed):
            halfMarginCard(outcomes: outcomes, label: label, half: half, closed: closed)
        case .fullTotal:
            totalMapCard
        case let .halfTotal(label, half, outcomes, closed):
            halfTotalCard(outcomes: outcomes, label: label, half: half, closed: closed)
        }
    }

    /// Whether ANY map is on screen — the one selector the footnote and the
    /// early-out both read.
    ///
    /// #3503, caught on the LOOK of the fix itself. Suppressing the tennis
    /// totals card left `unitMismatchFootnote` rendering alone under the hero:
    /// *"The scoreboard reports sets, this market quotes games — we do not hold
    /// the games played yet"*, with no map anywhere on the screen for "this
    /// market" to refer to. That sentence exists to explain a tile a map has
    /// suppressed; with no map it explains nothing and reads as a stray fault.
    /// A pointer and the thing it points at have to be gated by ONE condition,
    /// or the next person to suppress a card re-orphans it.
    private var showsAnyMap: Bool { showsAnyMarginMap || showsAnyTotalMap }

    /// Said once under the maps, not per card: the suppressed ACTUAL tiles are
    /// all one absence, and four copies of one sentence reads as four faults.
    @ViewBuilder
    private var unitMismatchFootnote: some View {
        if let note = unitMismatchNote {
            Text(note)
                .font(.caption2)
                .foregroundStyle(.secondary)
                .frame(maxWidth: .infinity, alignment: .leading)
        }
    }

    // MARK: - Full Game Margin Map

    /// True when the margin map would draw nothing a market said.
    ///
    /// `buildDensityFromSpreads([])` returns a FLAT rail — a uniform shape that
    /// looks like a distribution and is not one. On the live US Open match the
    /// two spread rows were Kalshi "No" legs, which name no player, so nothing
    /// parsed: the card was a title, a subtitle and a decorative rail. With the
    /// unit-mismatched ACTUAL tile now gone (see `scoredHomeScore`) there was
    /// literally nothing left in it, and empty chrome reads worse than an
    /// absent card.
    private var marginMapIsEmptyChrome: Bool {
        guard fullMarginData.rungs.isEmpty else { return false }
        // With no rungs there is no map unit either, so the event-level spread
        // is the sport's number on a rail nobody has drawn yet — it applies
        // exactly when the sport declares a unit for it to be in.
        // #8721 — and only where the sportsbooks' spread is a margin at all;
        // baseball's is the ±1.5 run line, which projects nothing.
        // While live, only the admitted forecast projects (`liveForecast`).
        let hasProjection = vocab.sportsbookSpreadIsAMargin
            && sportUnitLineApplies(fullMarginData.unit)
            && (isLive ? liveForecast != nil : homeSpread != nil)
        let hasScoreTile = scoredHomeScore != nil && scoredAwayScore != nil && (isLive || isDone)
        return !hasProjection && !hasScoreTile
    }

    private var marginMapCard: some View {
        let families = fullMarginFamilies
        let data = fullMarginData
        let parsed = data.rungs
        let allMargins = parsed.map(\.margin)
        let bounds = MarketMapRail.marginBounds(
            margins: allMargins,
            declared: vocab.marginRange(quotedBy: data.unit),
            pad: 3
        )
        let rangeMin = bounds.min
        let rangeMax = bounds.max
        let density = buildDensityFromSpreads(parsed, rangeMin: rangeMin, rangeMax: rangeMax)

        // #3852 — the final margin this card may GRADE its ladder against, read
        // once. Home-signed, exactly like the FINAL marker built below.
        //
        // 🔴 STRONGER THAN THAT MARKER'S OWN GATE, on purpose. The marker asks
        // only `scoredHomeScore != nil` (i.e. `vocab.scoreboardCountsTheUnit`),
        // which is true of a tennis match whose scoreboard counts SETS while
        // this rail may be drawn in GAMES. Grading a games rung against a sets
        // margin is the `scoreboardCounts` class of error, so this asks the
        // question the totals card's `settledTotal` asks: does the scoreboard
        // count what THIS map's rungs are quoted in.
        func gradingMargin(quotedIn unit: String) -> Int? {
            guard isDone, scoreboardCounts(unit),
                  let homeScoreValue = scoredHomeScore,
                  let awayScoreValue = scoredAwayScore else { return nil }
            return homeScoreValue - awayScoreValue
        }
        let settledMargin = gradingMargin(quotedIn: data.unit)

        // `Int(abs(margin))` truncated: a `-5.5` game line printed "+5", and on
        // the set maps this change introduces `-1.5` printed "+1" — a
        // two-set handicap relabelled as a one-set one, which is a different
        // market. `formatThreshold` is the same formatter the totals ladder
        // has always used.
        //
        // #3852 — each SIDE is its own one-sided cover ladder: positive lines
        // ascending, graded against the margin that side won by. Both sides now
        // sort by `abs(margin)`; the home half used to sort by the signed value,
        // which is the same order for the non-negative margins `SpreadRungs`
        // produces and is the order the window rule actually requires.
        // #10830 — `marginLadder` is a member now so the half cards share it;
        // `limit: nil` is every line, for the card's "All N lines".
        let ladder = marginLadders(parsed, settledMargin: settledMargin)
        let fullLadder = marginLadders(parsed, settledMargin: settledMargin, limit: nil)
        // #9483 — the drawn family names its venue; every other family stays a
        // separately identified market behind "All N lines", never merged into
        // the ladder or the density above it.
        let drawnSource = parsed.isEmpty ? nil : families.first.flatMap { SourceLabels.label(for: $0.key.source) }
        let otherFamilies: [(title: String, rows: [LadderRow])] = families.dropFirst().compactMap {
            family -> (title: String, rows: [LadderRow])? in
            guard !family.map.rungs.isEmpty else { return nil }
            let rows = marginLadders(family.map.rungs, settledMargin: gradingMargin(quotedIn: family.map.unit), limit: nil)
            let venue = SourceLabels.label(for: family.key.source)
            return (title: venue.map { "Also quoted on \($0)" } ?? "Also quoted", rows: rows)
        }

        // #9483 — NO HEADER. It printed the blended winner (`OKC 56%`) over a
        // ladder of individually sourced venue rungs (`OKC by 1.5+ 62%`): two
        // inputs that are not one distribution, so the card read as if winning
        // by more than 1.5 were likelier than winning. The hero carries the
        // blend; this card cannot substantiate a shared family, so it states
        // none (Design 2026-10-23). Removing it repairs no data — the rungs
        // below are still the venues' own exact markets — and settled cards
        // printed none already (#9336).

        // Markers
        var markers: [MapMarker] = []
        // The event-level spread is quoted in the SPORT's unit, so it may only
        // be plotted on a rail drawn in that unit — the same gate `overUnder`
        // has carried on the totals side since #3509. Without it a tennis SET
        // margin map would print the books' GAME line as its projection.
        let sportSpread = sportUnitLineApplies(data.unit) ? homeSpread : nil
        // #9483 — the admitted pair is in the sport's unit over the full game,
        // so it passes the same rail gate as the spread.
        let sportForecast = sportUnitLineApplies(data.unit) ? liveForecast : nil
        let projValue = Self.fullGameMarginProjection(
            isLive: isLive, liveForecast: sportForecast?.margin,
            homeSpread: sportSpread, rungs: parsed,
            sportsbookSpreadIsAMargin: vocab.sportsbookSpreadIsAMargin
        )
        if isDone {
            if let homeScoreValue = scoredHomeScore,
               let awayScoreValue = scoredAwayScore {
                let margin = homeScoreValue - awayScoreValue
                markers.append(MapMarker(id: "final", value: Double(margin), type: .final_, label: "FINAL", displayValue: MarketMapRail.exactMarginLabel(homeAbbr: hAbbr, awayAbbr: aAbbr, margin: Double(margin))))
            }
        } else if isLive {
            if let homeScoreValue = scoredHomeScore,
               let awayScoreValue = scoredAwayScore {
                let margin = homeScoreValue - awayScoreValue
                markers.append(MapMarker(id: "actual", value: Double(margin), type: .actual, label: "ACTUAL", displayValue: MarketMapRail.exactMarginLabel(homeAbbr: hAbbr, awayAbbr: aAbbr, margin: Double(margin))))
            }
        }
        // #3885 — THE TILE IN THE ISSUE'S PHOTOGRAPH, and now ONE statement of
        // the rule instead of a copy inside each lifecycle branch. On the
        // settled specimen it named `Nationals +5.5`, the rung this same card
        // grades MISS two lines below, because on a settled ladder
        // `closestToEvenMargin` is a coin toss. `drawsPregameMarker` carries the
        // measurement and the reason there is nothing honest to put here
        // instead.
        //
        // 🟢 On THIS card the settled branch was the only one that ever said the
        // word: live and pre-game both drew `proj`/`PROJECTION`, identically,
        // which is why the two copies collapse into one statement here with no
        // change to either. `PRE-GAME` now never appears on a margin map at all.
        // (The totals card below is NOT the same shape — its LIVE branch says
        // `PRE-GAME` too — so it is gated separately rather than by a shared
        // helper that would have to know which card it was on.)
        // Live, the tile states the headline's projected final margin
        // ("OKC by about 2"); before the game it quotes a cover line.
        let projLabel: String? = isLive
            ? sportForecast.map {
                MarketMapRail.liveForecastMarginLabel(
                    homeAbbr: hAbbr, awayAbbr: aAbbr, printedMargin: $0.printedMargin)
            }
            : projValue.map {
                MarketMapRail.projectedMarginLabel(homeAbbr: hAbbr, awayAbbr: aAbbr, margin: $0)
            }
        if MarketMapRail.drawsPregameMarker(canStillBeGraded: canStillBeGraded),
           let pv = projValue, let projLabel {
            markers.append(MapMarker(
                id: "proj",
                value: pv,
                type: .proj,
                // Live, the sportsbooks' projected final — not the ladder's
                // median, and not from the ladder's venue.
                label: isLive ? Self.liveProjectionTileLabel : "PROJECTION",
                displayValue: projLabel
            ))
        }

        let zeroPos = posOnRail(0, min: rangeMin, max: rangeMax)
        let homeRgb = resolveRGB(homeColor)
        let awayRgb = resolveRGB(awayColor)

        // The axis ends name the rail's own outer bound. They used to name
        // `vocab.marginRange` regardless, which is the same number on every map
        // drawn in the sport's unit and a games number on one that is not.
        //
        // #3642 — EACH end names ITS OWN bound. One `formatThreshold(rangeMax)`
        // on both ends claims a symmetric rail, and `marginBounds`' declared
        // branch is asymmetric whenever the two teams are quoted to different
        // depths. See `MarketMapRail.marginAxisEnds`.
        let axisEnds = MarketMapRail.marginAxisEnds(bounds)

        // #3630 — ONE selector, both layouts. The column branch used to pin this
        // to the literal `"Full game margin map"`, so every unit-aware title the
        // phone had gained since #3509 was invisible on iPad and Mac: the iPad
        // headed Swiatek–Zheng's ±1.5 SET rungs "Full game margin map" while the
        // iPhone, on the same payload in the same minute, headed them "Set
        // margin map". In tennis that is not a synonym — a *game* is a real and
        // different unit quoted on the same page (`Game Spread ±5.5`), so the
        // column title named a market the card did not contain.
        //
        // The literal's only real job was to separate this card from the half
        // cards stacked under it in the column, and those already carry their
        // own `1st Half` / `2nd Half` labels beneath a `MARGIN MAPS` heading —
        // which is exactly how the phone has always read.
        return mapCard(
            title: vocab.marginTitle(quotedBy: data.unit),
            // #3763 — the card stops promising a distribution it has not got.
            // Asked of the density this card is about to draw, not of `parsed`,
            // so the sentence cannot disagree with the rail above it.
            // #10149 — and the tense comes from the same gate as the PROJECTION
            // marker above, so a canceled game is not captioned a forecast.
            subtitle: MarketMapRail.fullMarginSubtitle(
                isDone: isDone,
                canStillBeGraded: canStillBeGraded,
                // #10830 — a finished game's resolved prices are not a
                // distribution, so the caption stops promising one where
                // `mapCard` withholds the shape (`isDone`).
                hasDistribution: !isDone && MarketMapRail.marginRailHasDistribution(density: density)
            ),
            headline: "",
            density: density,
            rangeMin: rangeMin,
            rangeMax: rangeMax,
            zeroPosition: zeroPos,
            leftRgb: awayRgb,
            rightRgb: homeRgb,
            axisLeft: MarketMapRail.marginThresholdLabel(teamAbbr: aAbbr, threshold: axisEnds.left),
            axisMid: "Tie",
            axisRight: MarketMapRail.marginThresholdLabel(teamAbbr: hAbbr, threshold: axisEnds.right),
            markers: markers,
            ladder: ladder,
            fullLadder: fullLadder,
            sourceNote: drawnSource.map { "Lines from \($0)" },
            otherFamilies: otherFamilies
        )
    }

    /// The live PROJECTION tile's label: whose projection it is.
    static let liveProjectionTileLabel = "SPORTSBOOK PROJECTION"

    /// #3852 — each SIDE is its own one-sided cover ladder: positive lines
    /// ascending, graded against the margin that side won by. Both sides sort
    /// by `abs(margin)`, which is the order the window rule requires.
    ///
    /// #10830 — lifted out of `marginMapCard` so a half card builds its ladder
    /// with the SAME rows and grades; the caller decides which result
    /// (`settledMargin`, home-signed) the rows may be graded against.
    private static let marginLadderLimit = 3

    /// One margin ladder line: a priced rung, or (#10850) a closed half's
    /// unpriced line, whose row prints its grade and never a price.
    private struct MarginLadderLine {
        let margin: Double
        let isHome: Bool
        let prob: Double?
    }

    private func marginLadders(
        _ rungs: [SpreadRungs.Rung], settledMargin: Int?,
        limit: Int? = MarketMapView.marginLadderLimit
    ) -> [LadderRow] {
        marginLadders(rungs.map { MarginLadderLine(margin: $0.margin, isHome: $0.isHome, prob: $0.probability) },
                      settledMargin: settledMargin, limit: limit)
    }

    private func marginLadders(
        _ rungs: [MarginLadderLine], settledMargin: Int?,
        limit: Int? = MarketMapView.marginLadderLimit
    ) -> [LadderRow] {
        marginLadder(rungs.filter { !$0.isHome }, isHome: false, abbr: aAbbr,
                     color: awayColor, settledMargin: settledMargin, limit: limit)
            + marginLadder(rungs.filter(\.isHome), isHome: true, abbr: hAbbr,
                           color: homeColor, settledMargin: settledMargin, limit: limit)
    }

    private func marginLadder(
        _ rungs: [MarginLadderLine], isHome: Bool, abbr: String, color: Color,
        settledMargin: Int?, limit: Int?
    ) -> [LadderRow] {
        let sorted = rungs.sorted { abs($0.margin) < abs($1.margin) }
        let lines = sorted.map { abs($0.margin) }
        let sideFinal = settledMargin.map {
            MarketMapRail.sideFinalMargin(gameMargin: $0, isHome: isHome)
        }
        // Before the result, the tightest lines; after it, the lines the
        // result actually decided — the totals card's rule, unchanged.
        let window: Range<Int>
        if let limit {
            window = sideFinal.map {
                MarketMapRail.settledLadderWindow(
                    sortedThresholds: lines, finalTotal: $0, limit: limit
                )
            } ?? 0 ..< Swift.min(limit, sorted.count)
        } else {
            window = 0 ..< sorted.count
        }
        return window.map { i in
            LadderRow(
                // #7905 — `by N+`, not `+N`. The side is already known here,
                // so this is the one margin label that names it itself.
                label: MarketMapRail.marginThresholdLabel(teamAbbr: abbr, threshold: lines[i]),
                prob: sorted[i].prob,
                color: color,
                result: sideFinal.map {
                    MarketMapRail.totalLadderResult(threshold: lines[i], finalTotal: $0)
                }
            )
        }
    }

    // MARK: - Full Game Total Map

    /// The full-match totals rows — the halves are the ones with a `":"`.
    private var fullGameTotals: [GameMarketOutcome] {
        (gameMarkets.totals ?? []).filter { !$0.outcomeName.contains(":") }
    }

    /// The served pre-game total, where this card is drawn in the unit it is
    /// quoted in.
    ///
    /// #6290 — the same gate ``overUnder`` has carried since #3509 and for the
    /// same reason: `opening_odds.over_under` is quoted in the SPORT's unit, so
    /// on a bases or sets map it is a number from another scale. Both readers
    /// (the tile and the empty-chrome predicate) take it from here so the gate
    /// cannot be applied to one and forgotten on the other.
    private func fullGameOpeningTotal(_ mapUnit: String) -> Double? {
        sportUnitLineApplies(mapUnit) ? openingOverUnder : nil
    }

    /// #3503 — the totals map's counterpart to `marginMapIsEmptyChrome`, which
    /// it never had. The rule itself lives in `MarketMapRail` so it can be
    /// asserted without rasterising this view.
    private var totalMapIsEmptyChrome: Bool {
        // #3509 — `scoreboardCounts` is the SAME gate `totalMapCard` builds its
        // scoreboard markers behind. It has to be, or the card is judged
        // non-empty on markers it then declines to draw and we are back to
        // #3503's empty chrome by another route.
        let mapUnit = fullTotalUnit
        let scoreboardIsComparable = scoreboardCounts(mapUnit)
        return MarketMapRail.totalMapDrawsNothing(
            hasThresholds: !totalLines(fullGameTotals).isEmpty,
            // #6290 — the line the tile will actually draw, through the same
            // helper `totalMapCard` uses. A live card with no served opening
            // draws none, and this predicate has to know that or it keeps a card
            // alive on a marker that no longer renders.
            lineMarker: MarketMapRail.pregameLine(
                isLive: isLive,
                opening: fullGameOpeningTotal(mapUnit),
                current: sportUnitLineApplies(mapUnit) ? overUnder : nil
            ),
            isLive: isLive,
            isDone: isDone,
            hasScoreboardTotal: scoreboardIsComparable
                && scoredHomeScore != nil && scoredAwayScore != nil,
            hasProjectedTotal: scoreboardIsComparable && liveProjection != nil
        )
    }

    private var totalMapCard: some View {
        let thresholds = extractTotalThresholds(fullGameTotals)
        let allThresh = totalLines(fullGameTotals)
        // #3509 — this map's own unit, and whether the scoreboard counts it.
        let mapUnit = fullTotalUnit
        let scoreboardIsComparable = scoreboardCounts(mapUnit)

        // #3823 — the final this card may GRADE its ladder against, read once.
        // The gate is not new: it is the FINAL marker's own gate below, lifted
        // out so the two cannot disagree about whether the scoreboard counts
        // what the rungs are quoted in. A soccer corners map on a goals
        // scoreboard has a final and must not grade a single row with it.
        //
        // #4782 — the rule itself moved to `MarketMapRail` so the Projected
        // scoring card can reach the same answer. It has to: this value picks
        // the ladder WINDOW, so a card that computed it differently would judge
        // a different six rungs to have been drawn.
        let settledTotal = MarketMapRail.fullTotalSettledScore(
            isDone: isDone,
            scoreboardCountsTheSportUnit: vocab.scoreboardCountsTheUnit,
            mapUnit: mapUnit,
            sportUnit: vocab.unit,
            homeScore: scoredHomeScore,
            awayScore: scoredAwayScore
        )

        // #4907 — the same read, mid-game, for the per-rung live grade only. It
        // is deliberately NOT merged into `settledTotal`: that value also picks
        // the ladder WINDOW and builds the FINAL marker, and a total that is still
        // moving may do neither. See `liveTotalLadderResult` for why only the
        // cleared rungs can be decided from it.
        let liveTotalSoFar = MarketMapRail.liveGradableTotal(
            isLive: isLive,
            scoreboardCountsTheUnit: scoreboardIsComparable,
            homeScore: scoredHomeScore,
            awayScore: scoredAwayScore
        )

        // #3823 / #7737 — the lines the result decided once there is one, and
        // before that the lines the market thinks the game is poised on.
        // `settledLadderWindow` and `pregameLadderWindow` carry the argument.
        //
        // #4782 — one composition, `MarketMapRail.drawnFullTotalRungs`, shared
        // with the Projected scoring card. `thresholds` still feeds the rail's
        // density and bounds, which read every rung rather than the drawn six.
        //
        // `ladderWindowPrice` is also `LadderRow.prob`'s expression below
        // (`totalsOverRow`), and it is a named function rather than a second
        // copy of the coalesce because the Projected scoring card has to reach
        // the same answer — see its doc for what a fallback would do.
        let drawnRungs = MarketMapRail.drawnFullTotalRungs(
            outcomeNames: fullGameTotals.map(\.outcomeName),
            thresholds: fullGameTotals.map(\.threshold),
            overProbabilities: fullGameTotals.map {
                MarketMapRail.ladderWindowPrice(
                    overProbability: $0.overProbability, probability: $0.probability
                )
            },
            settledTotal: settledTotal,
            limit: MarketMapRail.totalMapLadderLimit
        )
        // #10830 — the same row for every Over rung, for "All N lines". The
        // drawn six above stay the default window and the one the Projected
        // scoring card reads (#4782); opening the rest changes neither.
        func totalLadderRow(_ rung: MarketMapRail.TotalRung) -> LadderRow {
            let outcome = fullGameTotals[rung.index]
            return Self.totalsOverRow(
                label: "Over \(formatThreshold(rung.threshold))",
                outcome: outcome,
                result: settledTotal.map {
                    MarketMapRail.totalLadderResult(
                        threshold: rung.threshold, finalTotal: $0
                    )
                } ?? liveTotalSoFar.flatMap {
                    // #4907 — fallback, never an override: after the final,
                    // `settledTotal` decides every rung and `liveTotalSoFar` is
                    // nil regardless (`isLive` and `isDone` are exclusive).
                    MarketMapRail.liveTotalLadderResult(
                        threshold: rung.threshold,
                        scoreSoFar: $0,
                        marketName: outcome.marketName
                    )
                }
            )
        }
        let ladder: [LadderRow] = drawnRungs.map(totalLadderRow)
        let fullLadder: [LadderRow] = MarketMapRail.fullTotalRungs(
            outcomeNames: fullGameTotals.map(\.outcomeName),
            thresholds: fullGameTotals.map(\.threshold)
        ).map(totalLadderRow)

        // Markers are built BEFORE the rail (#3503): with no line parsed they
        // are the only real numbers the card has, so the rail has to be able to
        // see them. Nothing in this block depends on the rail.
        var markers: [MapMarker] = []
        let sportLine = sportUnitLineApplies(mapUnit) ? overUnder : nil
        let ouLine = sportLine ?? thresholds.first(where: { abs($0.overProb - 0.5) < 0.1 })?.threshold
        if isDone {
            if let totalScore = settledTotal {
                markers.append(MapMarker(id: "final", value: Double(totalScore), type: .final_, label: "FINAL", displayValue: vocab.withUnit("\(totalScore)")))
            }
        } else if isLive {
            if scoreboardIsComparable,
               let homeScoreValue = scoredHomeScore,
               let awayScoreValue = scoredAwayScore,
               let proj = liveProjection?.projected {
                let totalScore = homeScoreValue + awayScoreValue
                markers.append(MapMarker(id: "actual", value: Double(totalScore), type: .actual, label: "ACTUAL", displayValue: "\(totalScore)"))
                markers.append(MapMarker(id: "proj", value: proj, type: .proj, label: "PROJECTED", displayValue: "\(Int(proj.rounded()))"))
            }
        }
        // #3885 — the margin card's twin on the same page, gated by the same
        // rule and, as there, collapsed from a copy per branch into one
        // statement. `ouLine` is `currentOdds.overUnder` or the threshold
        // nearest a coin flip; once the game is over both are settlement
        // prices.
        //
        // #6290 — AND WHILE THE GAME IS ON, BOTH ARE THE LINE RIGHT NOW, which
        // is what this card's LIVE branch has been captioning `PRE-GAME`. That
        // was #3850's filed-not-fixed cousin, left alone here as recently as
        // #3885 because there was nothing honest to put in its place; there is
        // now (`opening_odds.over_under`, served since #5414). The label stays
        // lifecycle-dependent; the VALUE under it is no longer allowed to be a
        // live one. `pregameLine` carries the specimen and the measurement.
        //
        // 🟠 Dropping the settled marker can also narrow the rail, because
        // `totalBounds` reads `markerValues` — correctly, since the rail no
        // longer has to span a line the card will not draw. It only bites when
        // `ouLine` came from the event-level number; a ladder-derived one is
        // already in `allThresh` and moves nothing.
        if MarketMapRail.drawsPregameMarker(canStillBeGraded: canStillBeGraded),
           let ou = MarketMapRail.pregameLine(
               isLive: isLive,
               opening: fullGameOpeningTotal(mapUnit),
               current: ouLine
           ) {
            markers.append(MapMarker(
                id: isLive ? "pre" : "proj",
                value: ou,
                type: isLive ? .pre : .proj,
                label: isLive ? "PRE-GAME" : "PROJECTION",
                displayValue: formatThreshold(ou)
            ))
        }

        // A TOTAL cannot be negative, and the -10 padding put the rail's left
        // edge at "-7" on the live US Open match (a stray 2.5 threshold among
        // 21.5/22.5 game lines dragged the minimum down). Padding below zero is
        // never a real outcome, so the floor is zero on every sport.
        //
        // #3503 — the `?? 180` / `?? 230` that used to sit here were basketball
        // points wearing every sport's title. The sport's own span now comes
        // from `vocab.totalRange`, exactly as the margin maps have always read
        // `vocab.marginRange`.
        let bounds = MarketMapRail.totalBounds(
            thresholds: allThresh,
            markerValues: markers.map(\.value),
            declared: vocab.totalRange(quotedBy: fullGameTotals.map(\.marketName)),
            pad: 10
        )
        let rangeMin = bounds.min
        let rangeMax = bounds.max
        // The rail's density rule wants only the line and its price; #4907's
        // `marketName` member is dropped here rather than widening a signature
        // three other tested call sites share.
        let density = MarketMapRail.densityFromThresholds(
            thresholds.map { ($0.threshold, $0.overProb) },
            rangeMin: rangeMin, rangeMax: rangeMax, segments: 14
        )
        // #3576 — whether that density is data or a placeholder. The rule lives
        // in `MarketMapRail` so it can be asserted without rasterising a view.
        // #4692 — and it is asked of the HEIGHTS, the same array the rail is
        // about to shade, not of the lines they were built from: eleven lines
        // 2.5–12.5 all quoted at 0.99 are distinct and draw nothing.
        let hasDistribution = MarketMapRail.totalRailHasDistribution(density: density)

        let purpleRgb = (r: 124.0, g: 58.0, b: 237.0)

        // #3630 — the margin map's twin, and the more legible of the two: this
        // branch's SUBTITLE was already unit-aware (`Projected total \(unit)`
        // two lines down) while its title was pinned, so a bases map on iPad
        // read "Full game total map" over "Projected total bases". That split is
        // the precise failure `SportVocab.totalTitle` was written to close — a
        // title and its subtitle are one sentence to a reader, so they read one
        // selector.
        return mapCard(
            title: vocab.totalTitle(quotedBy: fullGameTotals.map(\.marketName)),
            subtitle: MarketMapRail.fullTotalSubtitle(
                isDone: isDone,
                // #10830 — as on the margin card: no shape after the final.
                hasDistribution: !isDone && hasDistribution,
                unit: displayUnit(mapUnit),
                canStillBeGraded: canStillBeGraded
            ),
            headline: "",
            density: density,
            drawsDistribution: hasDistribution,
            rangeMin: rangeMin,
            rangeMax: rangeMax,
            zeroPosition: nil,
            leftRgb: purpleRgb,
            rightRgb: purpleRgb,
            axisLeft: "\(Int(rangeMin))",
            axisMid: "\(Int((rangeMin + rangeMax) / 2))",
            axisRight: "\(Int(rangeMax))+",
            markers: markers,
            ladder: ladder,
            fullLadder: fullLadder
        )
    }

    // MARK: - Half Maps

    /// The half-margin cards that will draw. Extracted so `mapEntries` and
    /// `showsAnyMarginMap` can ask the question without rendering it; the
    /// membership rule is copied unchanged — #3503 does not move the margin
    /// side, it only needs to know whether the margin side is on screen.
    private var halfMarginGroups: [MapGroup] {
        // Try period_markets first, fall back to filtering spreads by name
        let periodMarkets = gameMarkets.periodMarkets ?? []
        let spreads = gameMarkets.spreads ?? []
        let halfSpreads = periodMarkets.filter { isSpreadMarket($0) } +
            spreads.filter { !isFullGameSpread($0.marketName) }

        // #10830 — a half with legs but no rung it can draw is withheld, as
        // `halfTotalGroups` already does. Kept, it printed its title over
        // nothing (NCAAF 15322373, live, before the half titles were read).
        //
        // #10850 — a half that draws nothing quoting may draw its closed rows,
        // graded from the half's served score (``closedHalfGroup``).
        return [
            MapGroup(id: "1st half margin", half: .first,
                           outcomes: halfSpreads.filter { derivePeriod($0) == "1H" }),
            MapGroup(id: "2nd half margin", half: .second,
                           outcomes: halfSpreads.filter { derivePeriod($0) == "2H" }),
        ].compactMap { group in
            if !halfMarginMap(group.outcomes).rungs.isEmpty { return group }
            return closedHalfGroup(group, kind: .spread).flatMap {
                closedMarginLines($0.outcomes).lines.isEmpty ? nil : $0
            }
        }
    }

    /// #10850 — the same half, drawn from `closed_period_markets` instead:
    /// live games only, and only where ``ClosedHalfMarkets`` admits the rows.
    private func closedHalfGroup(_ group: MapGroup, kind: ClosedHalfMarkets.Kind) -> MapGroup? {
        guard isLive,
              let binding = ClosedHalfMarkets.binding(
                  closed: gameMarkets.closedPeriodMarkets, quoting: gameMarkets.periodMarkets,
                  kind: kind, half: group.half == .first ? "1H" : "2H", periodOf: derivePeriod
              )
        else { return nil }
        return MapGroup(id: group.id, half: group.half, outcomes: binding.rows, closed: binding)
    }

    /// A closed half's margin lines: what its rows claim, with no price.
    private func closedMarginLines(_ outcomes: [GameMarketOutcome]) -> (unit: String, lines: [SpreadRungs.Line]) {
        SpreadRungs.unpricedLines(
            from: outcomes.map(Self.leg), home: homeTeam, away: awayTeam, sportUnit: vocab.unit,
            readsHalfTitles: true
        )
    }

    /// One half's margin rungs. A half map reads its OWN rungs and its own
    /// unit (#3509), and reads a half-titled spread (`1H Spread: X (-N)`).
    private func halfMarginMap(_ outcomes: [GameMarketOutcome]) -> SpreadRungs.Map {
        SpreadRungs.map(
            from: outcomes.map(Self.leg), home: homeTeam, away: awayTeam, sportUnit: vocab.unit,
            readsHalfTitles: true
        )
    }

    /// Whether the MARGIN MAPS column has anything under its heading.
    private var showsAnyMarginMap: Bool {
        (hasSpreads && !marginMapIsEmptyChrome) || !halfMarginGroups.isEmpty
    }

    /// One half-map's worth of outcomes, labelled. Shared by the margin and
    /// totals halves so both can be counted without being rendered.
    private struct MapGroup: Identifiable {
        let id: String
        /// #7943 — which half this is, as a value. `id` is display copy.
        let half: GameHalf
        let outcomes: [GameMarketOutcome]
        /// #10850 — set when `outcomes` are this half's closed rows.
        var closed: ClosedHalfMarkets.Binding? = nil
    }

    private var halfTotalGroups: [MapGroup] {
        let periodMarkets = gameMarkets.periodMarkets ?? []
        let totals = gameMarkets.totals ?? []
        let halfTotals = periodMarkets.filter { isTotalMarket($0) } +
            totals.filter { $0.outcomeName.contains(":") }

        // #10850 — as on the margin side: a half with no line to draw may
        // draw its closed rows instead. A line, not a price, admits a card, so
        // an unpriced line stays reachable (#10830).
        return [
            MapGroup(id: "1st half total map", half: .first,
                           outcomes: halfTotals.filter { derivePeriod($0) == "1H" }),
            MapGroup(id: "2nd half total map", half: .second,
                           outcomes: halfTotals.filter { derivePeriod($0) == "2H" }),
        ].compactMap { group in
            if !totalLines(group.outcomes).isEmpty { return group }
            return closedHalfGroup(group, kind: .total).flatMap {
                totalLines($0.outcomes).isEmpty ? nil : $0
            }
        }
    }

    /// Whether the TOTAL MAPS column has anything under its heading. Without
    /// this, suppressing an empty-chrome totals card (#3503) would leave the
    /// iPad/Mac layout printing a bare "TOTAL MAPS" header over nothing —
    /// trading one piece of empty chrome for another.
    private var showsAnyTotalMap: Bool {
        !totalMapIsEmptyChrome || !halfTotalGroups.isEmpty
    }

    private func halfMarginCard(
        outcomes: [GameMarketOutcome], label: String, half: GameHalf,
        closed: ClosedHalfMarkets.Binding? = nil
    ) -> some View {
        // A half reads its OWN rungs and its own unit, exactly as #3509 made
        // the half totals cards do.
        //
        // #10850 — a closed half has no prices, so no rungs: it grades its
        // LINES against the half's served score and draws no distribution.
        let data = halfMarginMap(outcomes)
        let parsed = closed == nil ? data.rungs : []
        let closedLines = closed.map { closedMarginLines($0.rows) }
        let mapUnit = closedLines?.unit ?? data.unit
        let played = closed?.score ?? halfScores.score(half)
        let halfIsComplete = closed != nil || halfScores.isComplete(half)
        let allMargins = closedLines?.lines.map(\.margin) ?? parsed.map(\.margin)
        let bounds = MarketMapRail.marginBounds(
            margins: allMargins,
            declared: vocab.marginRange(quotedBy: mapUnit),
            pad: 3
        )
        let rangeMin = bounds.min
        let rangeMax = bounds.max
        let density = buildDensityFromSpreads(parsed, rangeMin: rangeMin, rangeMax: rangeMax)
        let zeroPos = posOnRail(0, min: rangeMin, max: rangeMax)
        // #8721 — a half has no sportsbook spread of its own, but the rung rule
        // is the full card's: a baseball F5 ladder's nearest-a-coin-flip rung is
        // a long shot too. `/events/15318868` (LAD 75%) read `PRE-GAME SF by
        // 1.5+` here off "SF -1.5 first 5 innings" at 24%.
        let projValue = Self.marginProjection(
            homeSpread: nil, rungs: parsed,
            sportsbookSpreadIsAMargin: vocab.sportsbookSpreadIsAMargin, isLive: isLive
        )

        var markers: [MapMarker] = []
        // #3885 — the half cards are the shared-tile half of the issue, and they
        // were WORSE than the full cards rather than the same: they carried no
        // lifecycle branch of any kind, so `PRE-GAME` was printed over
        // `closestToEvenMargin` in every state, settled included. The settled
        // state is gated here; the label is left as it is in the other two,
        // because before the off "PRE-GAME" is at least true, and changing it to
        // the full card's "PROJECTION" is a wording change nobody has
        // photographed and is not what #3885 asks for.
        //
        // #6290 — "before the off" was doing all the work in that sentence. Mid
        // game `closestToEvenMargin` is a live ladder's coin-flip rung, and the
        // half cards have no served opening to substitute (the payload's one
        // opening spread is the whole game's), so `opening: nil` withholds the
        // tile while the game is on. The rail and its distribution stay.
        if MarketMapRail.drawsPregameMarker(canStillBeGraded: canStillBeGraded),
           let pv = MarketMapRail.pregameLine(isLive: isLive, opening: nil, current: projValue) {
            markers.append(MapMarker(id: "pre", value: pv, type: .pre, label: "PRE-GAME", displayValue: MarketMapRail.projectedMarginLabel(homeAbbr: hAbbr, awayAbbr: aAbbr, margin: pv)))
        }

        // #7943 — THE RESULT. This card had no way to say what the half it names
        // was played to, so on a Final game it drew a distribution and nothing
        // else while the full-game margin card three cards up said `FINAL`.
        //
        // The half's OWN lifecycle decides the word, not the game's — which is
        // the same thing #7639 had to reach on web. A first half is over the
        // moment halftime is observed, so it says FINAL while the game is still
        // being played; the second half only says it once the game is done.
        //
        // Gated on `scoreboardCounts` — the stricter of the two tests the
        // full-game card uses, and the right one here: the alternative
        // (`scoredHomeScore != nil`) would let a tennis scoreboard counting SETS
        // mark a rail drawn in GAMES.
        if scoreboardCounts(mapUnit), let played {
            let over = halfIsComplete
            markers.append(MapMarker(
                id: over ? "final" : "actual",
                value: Double(played.margin),
                type: over ? .final_ : .actual,
                label: over ? "FINAL" : "ACTUAL",
                displayValue: MarketMapRail.exactMarginLabel(
                    homeAbbr: hAbbr, awayAbbr: aAbbr, margin: Double(played.margin)
                )
            ))
        }

        // #10830 — the half's own phase and result. The full-game card's
        // ladder rows, graded only against THIS half's finished score.
        let halfOver = MarketMapRail.halfMapIsOver(
            gameIsDone: isDone, halfIsComplete: halfIsComplete
        )
        let settledHalfMargin = MarketMapRail.halfSettledScore(
            halfIsComplete: halfIsComplete,
            scoreboardCountsTheUnit: scoreboardCounts(mapUnit),
            played: played
        )?.margin
        let ladderLines = closedLines?.lines.map { MarginLadderLine(margin: $0.margin, isHome: $0.isHome, prob: nil) }
            ?? parsed.map { MarginLadderLine(margin: $0.margin, isHome: $0.isHome, prob: $0.probability) }

        // #3642 — each end names its own bound, as on the full-game card above.
        let axisEnds = MarketMapRail.marginAxisEnds(bounds)
        return mapCard(
            // #3763 — as on the full-game card above.
            title: label,
            subtitle: MarketMapRail.halfMarginSubtitle(
                hasDistribution: !halfOver && MarketMapRail.marginRailHasDistribution(density: density)
            ),
            headline: "",
            density: density, drawsDistribution: closed == nil,
            rangeMin: rangeMin, rangeMax: rangeMax,
            zeroPosition: zeroPos,
            leftRgb: resolveRGB(awayColor), rightRgb: resolveRGB(homeColor),
            axisLeft: MarketMapRail.marginThresholdLabel(teamAbbr: aAbbr, threshold: axisEnds.left),
            axisMid: "Tie",
            axisRight: MarketMapRail.marginThresholdLabel(teamAbbr: hAbbr, threshold: axisEnds.right),
            markers: markers,
            ladder: marginLadders(ladderLines, settledMargin: settledHalfMargin),
            fullLadder: marginLadders(ladderLines, settledMargin: settledHalfMargin, limit: nil),
            periodIsOver: halfOver
        )
    }

    private func halfTotalCard(
        outcomes: [GameMarketOutcome], label: String, half: GameHalf,
        closed: ClosedHalfMarkets.Binding? = nil
    ) -> some View {
        // #10850 — a closed half's rows are unpriced, so `thresholds` is empty
        // and the rail draws no distribution; its lines grade against the
        // half's served score.
        let thresholds = extractTotalThresholds(outcomes)
        let allThresh = totalLines(outcomes)
        let played = closed?.score ?? halfScores.score(half)
        let halfIsComplete = closed != nil || halfScores.isComplete(half)
        // #3509 — a half map reads ITS OWN rungs, not the full map's and not
        // the sport's.
        let mapUnit = vocab.totalsUnit(quotedBy: outcomes.map(\.marketName))

        var markers: [MapMarker] = []
        // #3885 — as on `halfMarginCard` above: no lifecycle branch existed, so
        // a settled half total captioned a settlement price `PRE-GAME` too.
        //
        // #6290 — and a LIVE one captioned a live price `PRE-GAME`, photographed
        // on event 14780544 at 18:27 PT: `PRE-GAME 31.5` on the 1st-half card and
        // `PRE-GAME 20.5` on the 2nd, both read off rungs priced with 37 minutes
        // of the game already played. Withheld live for the same reason as the
        // margin half above — there is no served opening at half scope.
        if MarketMapRail.drawsPregameMarker(canStillBeGraded: canStillBeGraded),
           let ou = MarketMapRail.pregameLine(
               isLive: isLive,
               opening: nil,
               current: thresholds.first(where: { abs($0.overProb - 0.5) < 0.1 })?.threshold
           ) {
            markers.append(MapMarker(id: "pre", value: ou, type: .pre, label: "PRE-GAME", displayValue: formatThreshold(ou)))
        }

        // #7943 — the result, exactly as on the half MARGIN card above, and in
        // the full-game totals card's own words (`vocab.withUnit`, so it reads
        // "17 points" and not a bare 17). `scoreboardCounts(mapUnit)` asks the
        // question of THIS map's unit, which is what #3509 made the half maps
        // parse for in the first place.
        if scoreboardCounts(mapUnit), let played {
            let over = halfIsComplete
            markers.append(MapMarker(
                id: over ? "final" : "actual",
                value: Double(played.total),
                type: over ? .final_ : .actual,
                label: over ? "FINAL" : "ACTUAL",
                displayValue: vocab.withUnit("\(played.total)")
            ))
        }

        // #3503 — `?? 90` / `?? 120` here were basketball half-points, the same
        // defect as the full map's `?? 180` / `?? 230` at a smaller scale.
        let bounds = MarketMapRail.totalBounds(
            thresholds: allThresh,
            markerValues: markers.map(\.value),
            declared: vocab.totalRange(quotedBy: outcomes.map(\.marketName)) == nil
                ? nil
                : vocab.halfTotalRange,
            pad: 5
        )
        let rangeMin = bounds.min
        let rangeMax = bounds.max
        // The rail's density rule wants only the line and its price; #4907's
        // `marketName` member is dropped here rather than widening a signature
        // three other tested call sites share.
        let density = MarketMapRail.densityFromThresholds(
            thresholds.map { ($0.threshold, $0.overProb) },
            rangeMin: rangeMin, rangeMax: rangeMax, segments: 14
        )
        // #3576 — the full map's rule, on the half map's identical flat array,
        // and since #4692 asked of the same heights the full map asks of.
        let hasDistribution = MarketMapRail.totalRailHasDistribution(density: density)
        let purpleRgb = (r: 124.0, g: 58.0, b: 237.0)

        // #10830 — the half's own phase and result, as on the half margin card.
        // Every quoted line is reachable; rows grade only against this half's
        // finished total, never live (`liveTotalLadderResult` refuses a
        // sub-contest market) and never from the whole game's score.
        let halfOver = MarketMapRail.halfMapIsOver(
            gameIsDone: isDone, halfIsComplete: halfIsComplete
        )
        let settledHalfTotal = MarketMapRail.halfSettledScore(
            halfIsComplete: halfIsComplete,
            scoreboardCountsTheUnit: scoreboardCounts(mapUnit),
            played: played
        )?.total
        func halfTotalRow(_ rung: MarketMapRail.TotalRung) -> LadderRow {
            return Self.totalsOverRow(
                label: "Over \(formatThreshold(rung.threshold))",
                outcome: outcomes[rung.index],
                result: settledHalfTotal.map {
                    MarketMapRail.totalLadderResult(threshold: rung.threshold, finalTotal: $0)
                }
            )
        }
        let ladder = MarketMapRail.drawnFullTotalRungs(
            outcomeNames: outcomes.map(\.outcomeName),
            thresholds: outcomes.map(\.threshold),
            overProbabilities: outcomes.map {
                MarketMapRail.ladderWindowPrice(
                    overProbability: $0.overProbability, probability: $0.probability
                )
            },
            settledTotal: settledHalfTotal,
            limit: MarketMapRail.halfMapLadderLimit
        ).map(halfTotalRow)
        let fullLadder = MarketMapRail.fullTotalRungs(
            outcomeNames: outcomes.map(\.outcomeName),
            thresholds: outcomes.map(\.threshold)
        ).map(halfTotalRow)

        return mapCard(
            title: label,
            subtitle: MarketMapRail.halfTotalSubtitle(
                hasDistribution: !halfOver && hasDistribution,
                unit: displayUnit(mapUnit)
            ),
            headline: "",
            density: density, drawsDistribution: hasDistribution,
            rangeMin: rangeMin, rangeMax: rangeMax,
            zeroPosition: nil,
            leftRgb: purpleRgb, rightRgb: purpleRgb,
            axisLeft: "\(Int(rangeMin))", axisMid: "\(Int((rangeMin + rangeMax) / 2))", axisRight: "\(Int(rangeMax))+",
            markers: markers,
            ladder: ladder,
            fullLadder: fullLadder,
            periodIsOver: halfOver
        )
    }

    // MARK: - Reusable Map Card

    /// - Parameter drawsDistribution: false when `density` is a placeholder
    ///   rather than data (#3576), in which case the rail is drawn as an empty
    ///   track. Defaults true so the margin cards, whose densities are always
    ///   built from real rungs, are untouched.
    private func mapCard(
        title: String, subtitle: String, headline: String,
        density: [Double], drawsDistribution: Bool = true,
        rangeMin: Double, rangeMax: Double,
        zeroPosition: Double?,
        leftRgb: (r: Double, g: Double, b: Double),
        rightRgb: (r: Double, g: Double, b: Double),
        axisLeft: String, axisMid: String, axisRight: String,
        markers: [MapMarker],
        ladder: [LadderRow],
        fullLadder: [LadderRow] = [],
        periodIsOver: Bool? = nil,
        sourceNote: String? = nil,
        otherFamilies: [(title: String, rows: [LadderRow])] = []
    ) -> some View {
        // #10830 — after the final the rail compares the markers on a plain
        // number line: a resolved price is not a distribution (web's compact
        // map withholds the same shape). And with no marker either there is
        // nothing left for the rail to point at, so it is not drawn.
        // `periodIsOver` is a half card's own phase (`halfMapIsOver`); the
        // full-game cards leave it nil and read the game's.
        let showsShape = drawsDistribution && !(periodIsOver ?? isDone)
        let drawsRail = !MarketMapRail.railDrawsNothing(density: density, markerCount: markers.count)
            && (showsShape || !markers.isEmpty)
        let ladderOpen = expandedLadders.contains(title) || Self.rigOpensLadders
        let drawnLadder = ladderOpen && fullLadder.count > ladder.count ? fullLadder : ladder
        let otherLineCount = otherFamilies.map(\.rows.count).reduce(0, +)
        let hasMoreLines = fullLadder.count > ladder.count || otherLineCount > 0
        return VStack(alignment: .leading, spacing: 10) {
            // Header
            HStack(alignment: .top) {
                VStack(alignment: .leading, spacing: 1) {
                    // Alex 10/10: semantic styles, so the map's words grow
                    // with the reader's text size like the rest of the page.
                    Text(title)
                        .font(.subheadline.weight(.black))
                        .tracking(-0.5)
                    Text(subtitle)
                        .font(.caption)
                        .foregroundStyle(.secondary)
                    if let sourceNote {
                        Text(sourceNote)
                            .font(.caption)
                            .foregroundStyle(.secondary)
                    }
                }
                Spacer()
                if !headline.isEmpty {
                    Text(headline)
                        .font(.subheadline.weight(.black))
                        .foregroundStyle(.primary)
                }
            }

            // Summary tiles
            if !markers.isEmpty {
                MarketMapSummaryTiles(tiles: markers.map {
                    .init(
                        id: $0.id,
                        label: $0.label,
                        value: $0.displayValue,
                        accent: $0.type.dotColor,
                        symbolName: differentiateWithoutColor ? $0.type.symbolName : nil
                    )
                })
            }

            // #4671 — the rail and its axis are ONE thing and are withheld
            // together. An axis is a scale FOR something; printing `0 · 10 · 21+`
            // under nothing is the same empty chrome as the capsule above it, so
            // gating only the rail would leave the numbers floating.
            if drawsRail {
                // Density rail with marker dots
                densityRail(
                    density: density, drawsDistribution: showsShape,
                    rangeMin: rangeMin, rangeMax: rangeMax,
                    zeroPosition: zeroPosition,
                    leftRgb: leftRgb, rightRgb: rightRgb,
                    markers: markers
                )

                // Axis labels. #3566 — the ends are fixed, but the MIDDLE one is
                // only at the middle when the rail has no zero on it. On a margin
                // rail the mid label names zero ("Tie"), so it is drawn where zero
                // actually falls; `densityRail` no longer draws a second one.
                // #10830 — the three labels are placed on measured widths, so
                // at large text sizes a label that would touch its neighbour
                // moves to its own row instead of printing over it.
                let midPlacement = MarketMapRail.midAxisLabel(zeroPercent: zeroPosition)
                let midFraction: CGFloat? = switch midPlacement {
                case .centred: 0.5
                case .at(let percent): percent / 100.0
                case .withheld: nil
                }
                MarketMapAxisRow(midFraction: midFraction) {
                    Text(axisLeft)
                    if midFraction != nil { Text(axisMid).multilineTextAlignment(.center) }
                    Text(axisRight).multilineTextAlignment(.trailing)
                }
                .font(.caption2.weight(.heavy))
                .foregroundStyle(.secondary)
            }

            // Probability ladder
            if !drawnLadder.isEmpty {
                ladderView(entries: drawnLadder)
            }
            // #9483 — other venues' markets, each on its own, only when open.
            if ladderOpen {
                ForEach(Array(otherFamilies.enumerated()), id: \.offset) { _, family in
                    VStack(alignment: .leading, spacing: 6) {
                        Text(family.title)
                            .font(.caption.weight(.semibold))
                            .foregroundStyle(.secondary)
                        ladderView(entries: family.rows)
                    }
                }
            }
            // #10830 — the full ladder is one tap away, never a second page.
            if hasMoreLines {
                Button {
                    ReduceMotionSupport.withMotion(.easeInOut(duration: 0.15), reduceMotion: accessibilityReduceMotion) {
                        if ladderOpen { expandedLadders.remove(title) }
                        else { expandedLadders.insert(title) }
                    }
                } label: {
                    Text(ladderOpen ? "Show fewer lines" : "All \(max(fullLadder.count, ladder.count) + otherLineCount) lines")
                        .font(.subheadline.weight(.semibold))
                        .frame(minHeight: 44)
                        .contentShape(Rectangle())
                }
                .buttonStyle(.plain)
                .accessibilityHint(ladderOpen
                    ? "Shows the lines nearest the market's view"
                    : "Shows every quoted line on this map")
            }
        }
        .padding(14)
        .background(Color.cardBackground)
        .clipShape(RoundedRectangle(cornerRadius: 22))
        .overlay(RoundedRectangle(cornerRadius: 22).stroke(Color.barTrack.opacity(0.5), lineWidth: 1))
    }

    // MARK: - Density Rail with Marker Dots

    private func densityRail(
        density: [Double], drawsDistribution: Bool = true,
        rangeMin: Double, rangeMax: Double,
        zeroPosition: Double?,
        leftRgb: (r: Double, g: Double, b: Double),
        rightRgb: (r: Double, g: Double, b: Double),
        markers: [MapMarker]
    ) -> some View {
        let segmentCount = density.count
        let zeroFrac = zeroPosition.map { $0 / 100.0 }

        return ZStack(alignment: .leading) {
            GeometryReader { geo in
                // Background segments
                Group {
                    if drawsDistribution {
                        HStack(spacing: 0) {
                            ForEach(0..<segmentCount, id: \.self) { i in
                                let frac = Double(i) / Double(segmentCount)
                                let isLeft = zeroFrac.map { frac < $0 } ?? true
                                let rgb = isLeft ? leftRgb : rightRgb
                                let alpha = 0.15 + (density[i] / 100.0) * 0.75
                                Rectangle()
                                    .fill(Color(red: rgb.r / 255, green: rgb.g / 255, blue: rgb.b / 255).opacity(alpha))
                            }
                        }
                    } else {
                        // #3576 — no distribution, so no shading to read as one.
                        // `Color.secondary.opacity(0.08)` is this file's own
                        // empty-track fill (`ladderView`'s capsule), which is the
                        // point: the reader has already been taught it means
                        // "track, not data", and it is lighter than the 0.21 the
                        // placeholder density was rendering at.
                        Rectangle().fill(Color.secondary.opacity(0.08))
                    }
                }
                .clipShape(Capsule())
                .overlay(Capsule().stroke(Color.barTrack, lineWidth: 1))
                .overlay(
                    LinearGradient(
                        colors: [.white.opacity(0.30), .clear, .black.opacity(0.08)],
                        startPoint: .top, endPoint: .bottom
                    )
                    .clipShape(Capsule())
                )
                .shadow(color: .black.opacity(0.06), radius: 2, y: 1)

                // Zero line. #3566 — the `Text("0")` that used to sit here at
                // `y: 48` landed in the axis row below (this rail is
                // `height: 36`, the axis `HStack` follows at `spacing: 10`),
                // where it either crowded or overprinted the centred "Tie".
                // The axis row now carries one label for zero and this draws
                // only the rule itself.
                if let zeroPct = zeroPosition {
                    if differentiateWithoutColor && drawsDistribution {
                        HStack(spacing: 0) {
                            DifferentiateWithoutColorSupport.SegmentPatternOverlay(role: .away)
                                .frame(width: max(0, geo.size.width * zeroPct / 100.0))
                            Spacer(minLength: 0)
                        }
                        .frame(height: 36)
                        .clipShape(Capsule())
                    }
                    Rectangle()
                        .fill(differentiateWithoutColor ? Color.primary.opacity(0.65) : Color.secondary.opacity(0.3))
                        .frame(width: differentiateWithoutColor ? 2.5 : 2)
                        .offset(x: geo.size.width * zeroPct / 100.0 - 1)
                        .frame(height: 40)
                        .offset(y: -5)
                }

                // Marker dots — scale radius relative to rail width
                ForEach(markers) { m in
                    let pct = posOnRail(m.value, min: rangeMin, max: rangeMax)
                    let xPos = geo.size.width * pct / 100.0
                    let isProj = m.type == .proj
                    let markerRadius: CGFloat = geo.size.width > 300 ? 13 : 11
                    let dotSize: CGFloat = isProj ? markerRadius * 2 : markerRadius * 2 - 4
                    // #3820 — `.position` places a view by its CENTRE, so a
                    // value at either end of its own scale drew half a dot
                    // outside the track. `markerStrokeWidth` is added because
                    // SwiftUI centres a stroke on the shape's edge: the drawn
                    // dot is wider than the `frame` by the full line width, and
                    // clamping by the frame alone would leave 1 pt hanging.
                    let clampedX = CGFloat(MarketMapRail.clampedMarkerCenterX(
                        idealX: Double(xPos),
                        markerWidth: Double(dotSize + Self.markerStrokeWidth),
                        railWidth: Double(geo.size.width)
                    ))
                    markerDotView(for: m, dotSize: dotSize)
                        .shadow(color: .black.opacity(0.2), radius: 3, y: 1)
                        .position(x: clampedX, y: 15)
                }
            }
        }
        .frame(height: 36)
    }

    @ViewBuilder
    private func markerDotView(for marker: MapMarker, dotSize: CGFloat) -> some View {
        let isProj = marker.type == .proj
        if !differentiateWithoutColor {
            Circle()
                .fill(isProj ? Color.cardBackground : marker.type.dotColor)
                .frame(width: dotSize, height: dotSize)
                .overlay(
                    Circle().stroke(
                        isProj ? Color.primary : .white,
                        lineWidth: Self.markerStrokeWidth
                    )
                )
        } else {
            switch marker.type {
            case .proj:
                ZStack {
                    Circle()
                        .fill(Color.cardBackground)
                        .frame(width: dotSize, height: dotSize)
                        .overlay(
                            Circle().stroke(Color.primary, lineWidth: Self.markerStrokeWidth)
                        )
                    Circle()
                        .fill(Color.primary)
                        .frame(width: 5, height: 5)
                }
            case .actual:
                let diamondSize = dotSize * 0.82
                RoundedRectangle(cornerRadius: 2, style: .continuous)
                    .fill(marker.type.dotColor)
                    .frame(width: diamondSize, height: diamondSize)
                    .overlay(
                        RoundedRectangle(cornerRadius: 2, style: .continuous)
                            .stroke(.white, lineWidth: Self.markerStrokeWidth)
                    )
                    .rotationEffect(.degrees(45))
                    .frame(width: dotSize, height: dotSize)
            case .final_:
                let squareSize = dotSize * 0.88
                RoundedRectangle(cornerRadius: 3, style: .continuous)
                    .fill(marker.type.dotColor)
                    .frame(width: squareSize, height: squareSize)
                    .overlay(
                        RoundedRectangle(cornerRadius: 3, style: .continuous)
                            .stroke(.white, lineWidth: Self.markerStrokeWidth)
                    )
                    .frame(width: dotSize, height: dotSize)
            case .pre:
                Circle()
                    .fill(marker.type.dotColor)
                    .frame(width: dotSize, height: dotSize)
                    .overlay(
                        Circle().stroke(
                            Color.primary,
                            style: StrokeStyle(lineWidth: Self.markerStrokeWidth, dash: [3, 2])
                        )
                    )
            }
        }
    }

    // MARK: - Probability Ladder

    /// One row of a map's ladder.
    ///
    /// #3823 gave it a fourth field and that is why it stopped being a tuple: a
    /// `(label:prob:color:)` tuple cannot default its new member, so every margin
    /// call site would have had to name a totals-only concept to say it has none.
    struct LadderRow {
        let label: String
        /// `nil` where the rung carries no price (#10830): the row keeps its
        /// line, draws an empty track and prints `—`, never a made-up 50%.
        let prob: Double?
        let color: Color
        /// The verdict this row earned, or nil while the game can still decide
        /// it. Nil is the ONLY state in which the row prints a probability —
        /// see ``MarketMapRail/settledLadderWindow(sortedThresholds:finalTotal:limit:)``.
        var result: MarketMapRail.TotalLadderResult?

        init(label: String, prob: Double?, color: Color,
             result: MarketMapRail.TotalLadderResult? = nil) {
            self.label = label
            self.prob = prob
            self.color = color
            self.result = result
        }
    }

    /// One Over row of a totals ladder, full game or half — both cards build
    /// every row, drawn window and "All N lines" alike, through this.
    ///
    /// #10830 — the price is `ladderWindowPrice`, the same absent-stays-absent
    /// read the window takes. Both used to write `?? 0.5`, so a quoted line
    /// with no price (`Over: 1H 17.5`, both fields null) printed 50% once the
    /// half ladder made every line reachable. The verdict is the caller's.
    static func totalsOverRow(
        label: String, outcome: GameMarketOutcome, result: MarketMapRail.TotalLadderResult?
    ) -> LadderRow {
        LadderRow(
            label: label,
            prob: MarketMapRail.ladderWindowPrice(
                overProbability: outcome.overProbability, probability: outcome.probability
            ),
            color: Color(hex: "#7c3aed"),
            result: result
        )
    }

    /// #3823 — green and red are `TotalPointsSpectrumView`'s own, to the hex,
    /// because that view already grades a settled totals ladder on this same
    /// event page and two settled ladders in two colours is a third bug.
    private static func ladderResultColor(_ result: MarketMapRail.TotalLadderResult) -> Color {
        switch result {
        case .over: return Color(hex: "#10B981")
        case .under: return .red
        // Nothing happened, so nothing is coloured as though it had.
        case .push: return .secondary
        }
    }

    /// Settled ladder verdict mark (`✓`, `✗`, `PUSH`) font, matched to `.caption`
    /// so the mark matches row labels and scales with Dynamic Type.
    static let ladderVerdictFont = Font.caption.weight(.bold)

    private func ladderView(entries: [LadderRow]) -> some View {
        let isAccessibility = dynamicTypeSize.isAccessibilitySize
        return VStack(spacing: isAccessibility ? 10 : 5) {
            ForEach(entries.indices, id: \.self) { i in
                let entry = entries[i]
                if isAccessibility {
                    VStack(alignment: .leading, spacing: 4) {
                        HStack(alignment: .firstTextBaseline, spacing: MarketMapLadderLayout.rowSpacing) {
                            MarketMapLadderLabel(
                                text: entry.label,
                                color: entry.color,
                                wrapsAtAccessibilitySize: true
                            )
                            Spacer(minLength: 8)
                            ladderValueLabel(entry)
                        }
                        ladderBar(entry)
                            .frame(height: 16)
                    }
                } else {
                    HStack(spacing: MarketMapLadderLayout.rowSpacing) {
                        // Label with team color dot for visual association.
                        MarketMapLadderLabel(text: entry.label, color: entry.color)
                            .frame(width: ladderLabelColumnWidth, alignment: .leading)
                        ladderBar(entry)
                            .frame(height: 16)
                        ladderValueLabel(entry)
                    }
                }
            }
        }
    }

    private func ladderBar(_ entry: LadderRow) -> some View {
        GeometryReader { geo in
            Capsule()
                .fill(Color.secondary.opacity(0.08))
                .overlay(alignment: .leading) {
                    // #10830 — no price, no bar: the track alone.
                    if let price = entry.prob {
                        Capsule()
                            .fill(entry.color.opacity(0.55))
                            .overlay {
                                if differentiateWithoutColor, let result = entry.result {
                                    switch result {
                                    case .over:
                                        Color.clear
                                    case .under:
                                        DifferentiateWithoutColorSupport.SegmentPatternOverlay(role: .away)
                                    case .push:
                                        DifferentiateWithoutColorSupport.SegmentPatternOverlay(role: .draw)
                                    }
                                }
                            }
                            .clipShape(Capsule())
                            .overlay {
                                if differentiateWithoutColor {
                                    Capsule().stroke(
                                        Color.primary.opacity(0.45),
                                        style: StrokeStyle(
                                            lineWidth: 1,
                                            dash: entry.result == .under ? [4, 2] : []
                                        )
                                    )
                                }
                            }
                            .frame(width: max(2, geo.size.width * min(price, 1.0)))
                    }
                }
        }
    }

    @ViewBuilder
    private func ladderValueLabel(_ entry: LadderRow) -> some View {
        // #3823 — the BAR is left exactly as it was on purpose. It
        // already draws the step (0.99 above the final, 0.01 below),
        // so it was never the thing making a false claim; the number
        // beside it was, by stating a settlement price in a forecast's
        // tense.
        if let result = entry.result {
            Text(MarketMapRail.totalLadderResultLabel(result))
                .font(Self.ladderVerdictFont)
                .foregroundStyle(Self.ladderResultColor(result))
                .lineLimit(1)
                .fixedSize(horizontal: true, vertical: false)
                .padding(.horizontal, differentiateWithoutColor ? 5 : 0)
                .padding(.vertical, differentiateWithoutColor ? 1 : 0)
                .overlay {
                    if differentiateWithoutColor {
                        RoundedRectangle(cornerRadius: 4, style: .continuous)
                            .stroke(
                                Self.ladderResultColor(result).opacity(0.85),
                                style: StrokeStyle(
                                    lineWidth: 1,
                                    dash: result == .under ? [3, 2] : []
                                )
                            )
                    }
                }
                .frame(minWidth: ladderValueColumnWidth, alignment: .trailing)
                .accessibilityLabel(MarketMapRail.totalLadderResultAccessibilityLabel(result))
        } else {
            // #9392 — `>99%` like the hero, not `100%`.
            Text(MarketMapRail.rungPercentText(entry.prob))
                .font(.system(size: ladderPercentFontSize, weight: .black, design: .monospaced))
                .lineLimit(1)
                .fixedSize(horizontal: true, vertical: false)
                .frame(minWidth: ladderValueColumnWidth, alignment: .trailing)
        }
    }

    // MARK: - Helpers

    private func posOnRail(_ value: Double, min: Double, max: Double) -> Double {
        Swift.max(0, Swift.min(100, ((value - min) / (max - min)) * 100))
    }

    private func resolveRGB(_ color: Color) -> (r: Double, g: Double, b: Double) {
        let resolved = color.resolve(in: EnvironmentValues())
        return (r: Double(resolved.red) * 255, g: Double(resolved.green) * 255, b: Double(resolved.blue) * 255)
    }

    private func formatThreshold(_ t: Double) -> String {
        t.truncatingRemainder(dividingBy: 1) == 0 ? "\(Int(t))" : String(format: "%.1f", t)
    }

    /// The margin the PROJECTION / PRE-GAME marker sits on: the rung the book
    /// priced nearest a coin flip.
    ///
    /// #3743 raised the tie-break — `min(by:)` returns the FIRST minimal
    /// element, so two rungs equidistant from 0.5 are separated by array order,
    /// which is the order the venue served them in. That is left exactly as it
    /// is, deliberately, and the reason is that #3743's own fix removed the
    /// tie's entire measured population rather than papering over it: a
    /// two-way handicap market's legs sum to ~1, so `|yes - 0.5|` and
    /// `|no - 0.5|` were always equal-or-nearly, and every one of the 8
    /// production maps drawing such a pair on 2026-09-06 hit this tie. They now
    /// carry ONE rung each and cannot. What remains reachable is a NAMED ladder
    /// whose two rungs happen to price to exactly 0.52/0.48 — and any tie-break
    /// invented for that case would, by definition, move an NFL projection
    /// marker, which is the one thing #3743 forbids without a pin.
    ///
    /// The `isHome ? margin : margin` ternary that used to be the last line was
    /// dead — both branches were the same expression. Deleted rather than left
    /// as a second place the rule could disagree with itself.
    /// #3885 made this `static` and internal — no behaviour change. It never
    /// referenced `self`, and `SpreadRungTests` was reconstructing its one
    /// line by hand (`nearestEven`) to assert the tie-break, which is a second
    /// copy of exactly the rule that produced the bug. Tests now call it.
    static func closestToEvenMargin(_ parsed: [SpreadRungs.Rung]) -> Double? {
        guard !parsed.isEmpty else { return nil }
        return parsed.min(by: { abs($0.probability - 0.5) < abs($1.probability - 0.5) })!.margin
    }

    /// A margin card's projection value (#8721, the iPhone twin of web PR
    /// #8725). The full-game card passes its unit-gated spread; the half cards
    /// have none and pass nil.
    ///
    /// `homeSpread` arrives already gated to a rail drawn in the sport's unit.
    /// Where the sport's sportsbook spread is NOT a margin — baseball's run
    /// line, ±1.5 whatever the matchup (``SportVocab/sportsbookSpreadIsAMargin``,
    /// #8617) — it never feeds the tile: `/events/15318545`, Cubs @ Red Sox at
    /// 48% – 52%, printed `PROJECTION Cubs by 1.5+` on web from exactly this
    /// read. The Kalshi rung nearest a coin flip may stand in there only on an
    /// unplayed game and only at even money or better: a baseball ladder's
    /// smallest cut is 1.5 runs, so a close game's nearest rung is a long shot
    /// ("Cubs by 2+" at 35%) and naming it would be the run line again, spelled
    /// from Kalshi. Every sport whose spread is a margin reads exactly as before.
    static func marginProjection(
        homeSpread: Double?, rungs: [SpreadRungs.Rung],
        sportsbookSpreadIsAMargin: Bool, isLive: Bool
    ) -> Double? {
        if sportsbookSpreadIsAMargin {
            if let spread = homeSpread { return -spread }
            return closestToEvenMargin(rungs)
        }
        guard !isLive,
              let closest = rungs.min(by: { abs($0.probability - 0.5) < abs($1.probability - 0.5) }),
              closest.probability >= 0.5 else { return nil }
        return closest.margin
    }

    /// #9483 — the full-game card's projection value. Live, it is the
    /// headline's admitted in-play pair and nothing else: `homeSpread` is a raw
    /// field the admission never qualified, and the rung nearest a coin flip
    /// (`closestToEvenMargin`) is a market threshold — on 15195971 `OKC by 4.5+`
    /// at 49% beside a headline projecting the Thunder by about 2. No admitted
    /// pair, no tile. Not live, `marginProjection` decides exactly as before;
    /// the half cards never come through here.
    static func fullGameMarginProjection(
        isLive: Bool, liveForecast: Double?, homeSpread: Double?,
        rungs: [SpreadRungs.Rung], sportsbookSpreadIsAMargin: Bool
    ) -> Double? {
        if isLive { return sportsbookSpreadIsAMargin ? liveForecast : nil }
        return marginProjection(
            homeSpread: homeSpread, rungs: rungs,
            sportsbookSpreadIsAMargin: sportsbookSpreadIsAMargin, isLive: isLive)
    }

    /// Derive the period label for a market outcome.
    /// Uses backend-supplied ``period`` field (derived from ticker prefix);
    /// falls back to text-based detection in outcome/market names.
    private func derivePeriod(_ o: GameMarketOutcome) -> String? {
        if let p = o.period, !p.isEmpty { return p }
        if isFirstHalf(o.outcomeName) || isFirstHalf(o.marketName) { return "1H" }
        if isSecondHalf(o.outcomeName) || isSecondHalf(o.marketName) { return "2H" }
        return nil
    }

    private func isFirstHalf(_ s: String) -> Bool {
        let lower = s.lowercased()
        return lower.contains("1h") || lower.contains("1st half") || lower.contains("first half") || lower.contains("first 5")
    }

    private func isSecondHalf(_ s: String) -> Bool {
        let lower = s.lowercased()
        return lower.contains("2h") || lower.contains("2nd half") || lower.contains("second half")
    }

    private func isSpreadMarket(_ o: GameMarketOutcome) -> Bool {
        let mt = (o.marketType ?? "").lowercased()
        let mn = o.marketName.lowercased()
        return mt.contains("spread") || mn.contains("spread") || mn.contains("handicap")
    }

    private func isTotalMarket(_ o: GameMarketOutcome) -> Bool {
        let mt = (o.marketType ?? "").lowercased()
        let mn = o.marketName.lowercased()
        return mt.contains("total") || mn.contains("total")
    }

    private func isFullGameSpread(_ name: String) -> Bool {
        let lower = name.lowercased()
        return !lower.contains("1h") && !lower.contains("1st half") && !lower.contains("first half") &&
               !lower.contains("2h") && !lower.contains("2nd half") && !lower.contains("second half") &&
               !lower.contains("first 5")
    }

    // MARK: - Data Parsing

    /// `parseSprOutcome` used to live here. It read only `outcomeName`, matched
    /// team words as substrings and resolved an ambiguous hit to home; all
    /// three are now `SpreadRungs`, where they can be asserted without
    /// rasterising this view. #3552 / #3568.
    private static func leg(_ o: GameMarketOutcome) -> SpreadRungs.Leg {
        SpreadRungs.Leg(
            marketName: o.marketName,
            outcomeName: o.outcomeName,
            threshold: o.threshold,
            probability: o.probability
        )
    }

    /// #4907 gave each rung its `marketName`. The live grade may only fire on a
    /// rung whose own name does not claim a sub-contest
    /// (``MarketMapRail/liveTotalLadderResult(threshold:scoreSoFar:marketName:)``),
    /// and that question is answerable here and nowhere downstream — the tuple
    /// used to drop the name on the floor. Nothing else reads the new member, so
    /// no existing rung changes.
    ///
    /// #4782 — the per-rung rule and the sort now live in
    /// ``MarketMapRail/fullTotalRungs(outcomeNames:thresholds:)``, because the
    /// Projected scoring card underneath this one has to be able to ask what
    /// this map drew. Behaviour is unchanged and every caller comes along:
    /// the half maps below parse their rungs by the same rule they always did.
    ///
    /// #6676 / #10850 — PRICED rungs only. `?? 0.5` turned an unpriced line
    /// into a coin flip in the rail's density and made it the O/U line the
    /// tile names. Whether a card draws, and its axis, read ``totalLines``.
    private func extractTotalThresholds(
        _ outcomes: [GameMarketOutcome]
    ) -> [(threshold: Double, overProb: Double, marketName: String?)] {
        MarketMapRail.fullTotalRungs(
            outcomeNames: outcomes.map(\.outcomeName),
            thresholds: outcomes.map(\.threshold)
        ).compactMap { rung in
            let outcome = outcomes[rung.index]
            guard let price = outcome.overProbability ?? outcome.probability else { return nil }
            return (rung.threshold, price, outcome.marketName)
        }
    }

    /// Every Over line a totals card can show, priced or not.
    private func totalLines(_ outcomes: [GameMarketOutcome]) -> [Double] {
        MarketMapRail.fullTotalRungs(
            outcomeNames: outcomes.map(\.outcomeName),
            thresholds: outcomes.map(\.threshold)
        ).map(\.threshold)
    }

    // MARK: - Density Computation

    private func buildDensityFromSpreads(_ spreads: [SpreadRungs.Rung], rangeMin: Double, rangeMax: Double, segments: Int = 14) -> [Double] {
        if spreads.isEmpty { return Array(repeating: 5, count: segments) }
        var density = Array(repeating: 0.0, count: segments)
        let step = (rangeMax - rangeMin) / Double(segments)
        for s in spreads {
            let idx = Int((s.margin - rangeMin) / step)
            let clamped = max(0, min(segments - 1, idx))
            density[clamped] += s.probability
        }
        let peak = max(density.max() ?? 0.01, 0.01)
        return density.map { ($0 / peak) * 96 }
    }

}

// MARK: - Axis label row

/// Lays out a map's axis labels: `[left, right]`, or `[left, mid, right]` when
/// the mid label is drawn. Placement is ``MarketMapRail/axisLabelFrames``, so
/// the rule is unit-tested without rendering. A label wider than the row is
/// measured at the row's width and wraps at whole words.
struct MarketMapAxisRow: Layout {
    /// Where the mid label is centred, as a fraction of the row's width. nil
    /// when there is no mid label.
    var midFraction: CGFloat?

    private func frames(width: CGFloat, subviews: Subviews) -> MarketMapRail.AxisLabelFrames? {
        guard subviews.count >= 2 else { return nil }
        func size(_ subview: LayoutSubview) -> CGSize {
            let ideal = subview.sizeThatFits(.unspecified)
            guard ideal.width > width else { return ideal }
            return subview.sizeThatFits(ProposedViewSize(width: width, height: nil))
        }
        let hasMid = subviews.count >= 3 && midFraction != nil
        return MarketMapRail.axisLabelFrames(
            width: width,
            left: size(subviews[0]),
            mid: hasMid ? size(subviews[1]) : nil,
            right: size(subviews[subviews.count - 1]),
            midCentreX: hasMid ? width * (midFraction ?? 0.5) : nil
        )
    }

    func sizeThatFits(proposal: ProposedViewSize, subviews: Subviews, cache: inout ()) -> CGSize {
        let width = proposal.width ?? 0
        return CGSize(width: width, height: frames(width: width, subviews: subviews)?.height ?? 0)
    }

    func placeSubviews(in bounds: CGRect, proposal: ProposedViewSize, subviews: Subviews, cache: inout ()) {
        guard let frames = frames(width: bounds.width, subviews: subviews) else { return }
        func place(_ subview: LayoutSubview, _ frame: CGRect) {
            subview.place(
                at: CGPoint(x: bounds.minX + frame.minX, y: bounds.minY + frame.minY),
                proposal: ProposedViewSize(frame.size)
            )
        }
        place(subviews[0], frames.left)
        if let mid = frames.mid { place(subviews[1], mid) }
        place(subviews[subviews.count - 1], frames.right)
    }
}

/// The map's summary tiles ("ACTUAL · DEN by 3", "SPORTSBOOK PROJECTION · OKC
/// by about 2").
///
/// #9483 — side by side only when every tile's whole label and value fit on one
/// line; otherwise stacked at full width, the words wrapping. The fixed row cut
/// the projection to "OKC by abo…" at XXXL and both figures to "DEN…" / "OK…"
/// at AX5: a forecast with its number cut off.
struct MarketMapSummaryTiles: View {
    struct Tile: Identifiable {
        let id: String
        let label: String
        let value: String
        let accent: Color
        var symbolName: String? = nil
    }

    let tiles: [Tile]

    var body: some View {
        ViewThatFits(in: .horizontal) {
            HStack(spacing: 8) {
                ForEach(tiles) { tile($0, wraps: false) }
            }
            VStack(spacing: 8) {
                ForEach(tiles) { tile($0, wraps: true) }
            }
        }
    }

    /// Unwrapped, each line is held at its full width, so the row is only
    /// chosen when it really fits and can never take width out of a word.
    private func tile(_ tile: Tile, wraps: Bool) -> some View {
        VStack(alignment: .leading, spacing: 2) {
            HStack(spacing: 4) {
                if let symbolName = tile.symbolName {
                    Image(systemName: symbolName)
                        .font(.system(size: 8, weight: .bold))
                        .foregroundStyle(Color.primary)
                        .accessibilityHidden(true)
                }
                Text(tile.label)
                    .font(.caption2.weight(.heavy))
                    .foregroundStyle(.secondary)
                    .tracking(0.5)
                    .fixedSize(horizontal: !wraps, vertical: true)
            }
            Text(tile.value)
                .font(.subheadline.weight(.black))
                .fixedSize(horizontal: !wraps, vertical: true)
        }
        .padding(.horizontal, 10)
        .padding(.vertical, 8)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(Color.secondary.opacity(0.04))
        .clipShape(RoundedRectangle(cornerRadius: 14))
        .overlay(alignment: .bottom) {
            RoundedRectangle(cornerRadius: 2)
                .fill(tile.accent)
                .frame(height: 3)
                .padding(.horizontal, 4)
        }
    }
}
