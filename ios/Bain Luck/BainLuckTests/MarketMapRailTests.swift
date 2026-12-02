import XCTest
@testable import Bain_Luck

/// native/035 — #3503: a totals map stops drawing a rail in a unit the match is
/// not played in, and stops drawing a rail at all when it has nothing to put on
/// one.
///
/// THE PHOTOGRAPH. Event 15305808 (Kasnikowski vs Marrero, `tennis_other`,
/// status `live`), iPhone 17 simulator against production, 2026-09-06 06:08 EDT
/// — `artifacts-native-034/CONTROL-live-tennis-15305808.png`. A card headed
/// **"Games map / Projected total games"** drew a flat purple bar over an axis
/// reading **`170 · 205 · 240+`**. A tennis match is 20–40 games.
///
/// THE MECHANISM, from the event's own `/api/events/15305808/game-markets`:
/// `totals` held exactly one row, `outcome_name: "Under"`, market name
/// `"Ivan Marrero vs. Maks Kasnikowski: Total Sets O/U 2.5"`.
/// `extractTotalThresholds` keeps only outcomes whose name contains `"over"`,
/// so nothing parsed and the rail fell back to the literals in
/// `MarketMapView`: `max(0, 180 - 10) = 170`, `230 + 10 = 240`, midpoint
/// `(170 + 240) / 2 = 205`. Digit for digit the photographed axis. `180` and
/// `230` are basketball points and were applied to every sport in the app.
///
/// With no thresholds there was also no ladder and no density
/// (`MarketMapRail.densityFromThresholds` returns a flat array below two points) and no
/// marker (`ouLine` had no source left), so the card carried three invented
/// numbers and nothing else.
final class MarketMapRailTests: XCTestCase {

    private let tennis = SportVocab.forSport("tennis_atp_us_open")
    private let nba = SportVocab.forSport("basketball_nba")
    private let cricket = SportVocab.forSport("cricket_ipl")

    // MARK: - Direction 1: real lines must keep setting their own rail

    /// 🔴 THE REGRESSION THAT WOULD BE WORSE THAN THE BUG. A fallback that
    /// starts overriding values a market actually quoted breaks every sport
    /// that works today. Pinned first, and pinned as the exact arithmetic the
    /// pre-#3503 code did, so "the fallback leaked into the data path" fails
    /// here rather than in a screenshot.
    func testQuotedLinesAloneSetTheRailAndTheSportsSpanIsIgnored() {
        let bounds = MarketMapRail.totalBounds(
            thresholds: [21.5, 22.5, 23.5],
            markerValues: [22.5],
            declared: tennis.totalRange,
            pad: 10
        )
        XCTAssertEqual(bounds.min, 11.5, "21.5 - 10, not tennis's declared 12")
        XCTAssertEqual(bounds.max, 33.5, "23.5 + 10, not tennis's declared 48")
    }

    /// The same, on the sport whose literals these were. NBA's rail must not
    /// move at all on a fix aimed at everyone else.
    func testBasketballWithRealLinesIsUntouched() {
        let bounds = MarketMapRail.totalBounds(
            thresholds: [215.5, 220.5, 225.5],
            markerValues: [220.5],
            declared: nba.totalRange,
            pad: 10
        )
        XCTAssertEqual(bounds.min, 205.5)
        XCTAssertEqual(bounds.max, 235.5)
    }

    /// A total cannot be negative — the floor predates #3503 and must survive
    /// it. (A stray 2.5 line among 21.5s used to drag a US Open rail to −7.)
    func testTheRailNeverStartsBelowZero() {
        let bounds = MarketMapRail.totalBounds(
            thresholds: [2.5, 21.5], markerValues: [], declared: tennis.totalRange, pad: 10
        )
        XCTAssertEqual(bounds.min, 0, "2.5 - 10 is -7.5, and no match scores below zero")
        XCTAssertEqual(bounds.max, 31.5)
    }

    // MARK: - Direction 2: no lines must NOT mean basketball's scale

    /// The photographed defect, named by its numbers. Whatever the rule
    /// becomes, it may never again answer 170…240 for a tennis match.
    func testTennisWithNoLinesNeverGetsThePhotographed170To240Rail() {
        let bounds = MarketMapRail.totalBounds(
            thresholds: [], markerValues: [24.5], declared: tennis.totalRange, pad: 10
        )
        XCTAssertNotEqual(bounds, MarketMapRail.Bounds(min: 170, max: 240),
                          "this is the axis in CONTROL-live-tennis-15305808.png")
        XCTAssertEqual(bounds.min, 12, "tennis's own span, from SportVocab")
        XCTAssertEqual(bounds.max, 48)
        XCTAssertTrue(bounds.max < 100, "a tennis match is not played in the hundreds")
    }

    /// Every declared sport falls back to its OWN span, and no two sports that
    /// are played on different scales share one. A regression that re-points
    /// them all at one number fails here for five sports at once.
    func testEveryDeclaredSportFallsBackToItsOwnScale() {
        let expected: [(key: String, min: Double, max: Double)] = [
            ("baseball_mlb", 4, 14),
            ("icehockey_nhl", 2, 9),
            ("soccer_epl", 0, 7),
            ("tennis_wta_us_open", 12, 48),
            ("americanfootball_nfl", 28, 62),
            ("basketball_nba", 180, 230),
        ]
        for row in expected {
            let bounds = MarketMapRail.totalBounds(
                thresholds: [], markerValues: [],
                declared: SportVocab.forSport(row.key).totalRange, pad: 10
            )
            XCTAssertEqual(bounds.min, row.min, "\(row.key) floor")
            XCTAssertEqual(bounds.max, row.max, "\(row.key) ceiling")
        }
        // And they are genuinely distinct — a table where every row was
        // accidentally basketball would satisfy each assertion above only if
        // someone also edited the expectations, but not this one.
        let ceilings = Set(expected.map(\.max))
        XCTAssertEqual(ceilings.count, expected.count, "no two of these sports share a ceiling")
    }

    /// An undeclared sport has no span of ours, so the rail comes from the only
    /// number in evidence. Cricket at 320 must not be squeezed onto a rail
    /// built for something else, and must not invent one either.
    func testUndeclaredSportBuildsItsRailFromTheMarkerNotFromAGuess() {
        XCTAssertNil(cricket.totalRange, "we do not know what a cricket total looks like")
        let bounds = MarketMapRail.totalBounds(
            thresholds: [], markerValues: [320], declared: cricket.totalRange, pad: 10
        )
        XCTAssertTrue(bounds.min < 320 && bounds.max > 320,
                      "the marker must sit ON the rail, not at its end: \(bounds)")
        XCTAssertNotEqual(bounds, MarketMapRail.Bounds(min: 170, max: 240),
                          "the old literals put a 320 marker clean off the right edge")
    }

    /// A marker outside the sport's declared span widens the rail rather than
    /// falling off it — a 61.5-point NFL total is unusual, not impossible.
    func testAMarkerOutsideTheDeclaredSpanWidensTheRail() {
        let bounds = MarketMapRail.totalBounds(
            thresholds: [], markerValues: [71.5],
            declared: SportVocab.forSport("americanfootball_nfl").totalRange, pad: 10
        )
        XCTAssertEqual(bounds.min, 28)
        XCTAssertEqual(bounds.max, 71.5, "the rail stretches to hold its own marker")
    }

    /// The degenerate branch is deliberately absurd rather than plausible: a
    /// caller that ignores `totalMapDrawsNothing` on an undeclared sport gets a
    /// visibly broken rail, not a sourced-looking one (D55, loud beats silent).
    func testNothingAtAllOnAnUndeclaredSportIsLoudlyEmptyNotPlausible() {
        let bounds = MarketMapRail.totalBounds(
            thresholds: [], markerValues: [], declared: nil, pad: 10
        )
        XCTAssertEqual(bounds, MarketMapRail.Bounds(min: 0, max: 1))
    }

    // MARK: - The half rail

    /// Derived from the whole-match span, so a half can never be left behind on
    /// a literal the way `?? 90` / `?? 120` were.
    func testHalfSpansAreHalfTheMatchAndNilWhereTheMatchSpanIs() {
        XCTAssertEqual(nba.halfTotalRange, 90...115)
        XCTAssertEqual(tennis.halfTotalRange, 6...24)
        XCTAssertEqual(SportVocab.forSport("soccer_epl").halfTotalRange, 0...3)
        XCTAssertNil(cricket.halfTotalRange)
    }

    /// A soccer half is 0–3 goals; the old fallback gave it 85–125.
    func testASoccerHalfFallsBackToGoalsNotBasketballPoints() {
        let bounds = MarketMapRail.totalBounds(
            thresholds: [], markerValues: [1.5],
            declared: SportVocab.forSport("soccer_epl").halfTotalRange, pad: 5
        )
        XCTAssertEqual(bounds.min, 0)
        XCTAssertEqual(bounds.max, 3)
        XCTAssertNotEqual(bounds, MarketMapRail.Bounds(min: 85, max: 125))
    }

    // MARK: - The production control: a working card must stay working

    /// 🔴 THE CONTROL, on real production data rather than an invented array.
    ///
    /// Event **14780138** (Patriots at Seahawks, `americanfootball_nfl`, the
    /// Sep 9 opener), full-game Over thresholds read from
    /// `/api/events/14780138/game-markets` on 2026-09-06 — all 19 of them,
    /// verbatim. This is the card the #3503 fix must NOT touch: it has real
    /// lines, so it keeps deriving its own rail, and it must never be
    /// suppressed as empty chrome.
    ///
    /// It is here rather than in a screenshot because the totals map on that
    /// page sits below the fold and `tools/native-shoot.sh` cannot scroll — and
    /// because a raster could not assert the bound anyway.
    func testTheNFLOpenersRealThresholdsKeepDerivingTheirOwnRail() {
        let production: [Double] = [
            23.5, 26.5, 29.5, 32.5, 35.5, 38.5, 41.5, 42.5, 43.5, 44.5,
            45.5, 46.5, 47.5, 50.5, 53.5, 56.5, 59.5, 62.5, 65.5,
        ]
        XCTAssertEqual(production.count, 19, "all 19 lines the event actually served")

        let nfl = SportVocab.forSport("americanfootball_nfl")
        let bounds = MarketMapRail.totalBounds(
            thresholds: production, markerValues: [44.5], declared: nfl.totalRange, pad: 10
        )
        XCTAssertEqual(bounds.min, 13.5, "23.5 - 10, from the market")
        XCTAssertEqual(bounds.max, 75.5, "65.5 + 10, from the market")
        XCTAssertNotEqual(bounds.min, 28, "NFL's declared floor must NOT override a real line")
        XCTAssertNotEqual(bounds.max, 62, "nor its declared ceiling")

        XCTAssertFalse(MarketMapRail.totalMapDrawsNothing(
            hasThresholds: true, lineMarker: 44.5, isLive: false, isDone: false,
            hasScoreboardTotal: false, hasProjectedTotal: false
        ), "a card with 19 real lines is never empty chrome")
    }

    // MARK: - Empty chrome: does the card draw anything at all?

    /// The photographed card, condition for condition: live tennis, one
    /// unparseable "Under" row, no over/under passed down, and scores that
    /// `scoredHomeScore` has already nulled because the scoreboard counts sets.
    func testThePhotographedTennisCardDrawsNothingAndIsSuppressed() {
        XCTAssertTrue(MarketMapRail.totalMapDrawsNothing(
            hasThresholds: false, lineMarker: nil,
            isLive: true, isDone: false,
            hasScoreboardTotal: false, hasProjectedTotal: false
        ))
    }

    /// 🔴 BOTH DIRECTIONS. The damaging mirror regression is suppressing a card
    /// that HAS something to say, which would delete working totals maps from
    /// every sport. Each of the four things a card can carry is pinned on its
    /// own, so a guard that collapsed to `return true` fails four times.
    func testAnyOneThingWorthDrawingKeepsTheCard() {
        // A parsed ladder + density.
        XCTAssertFalse(MarketMapRail.totalMapDrawsNothing(
            hasThresholds: true, lineMarker: nil, isLive: false, isDone: false,
            hasScoreboardTotal: false, hasProjectedTotal: false))
        // A pre-game line handed down from the event, with nothing parsed.
        XCTAssertFalse(MarketMapRail.totalMapDrawsNothing(
            hasThresholds: false, lineMarker: 44.5, isLive: false, isDone: false,
            hasScoreboardTotal: false, hasProjectedTotal: false))
        // A FINAL total on a finished match.
        XCTAssertFalse(MarketMapRail.totalMapDrawsNothing(
            hasThresholds: false, lineMarker: nil, isLive: false, isDone: true,
            hasScoreboardTotal: true, hasProjectedTotal: false))
        // ACTUAL + PROJECTED on a live one.
        XCTAssertFalse(MarketMapRail.totalMapDrawsNothing(
            hasThresholds: false, lineMarker: nil, isLive: true, isDone: false,
            hasScoreboardTotal: true, hasProjectedTotal: true))
    }

    /// The live pair is BOTH markers or neither — `MarketMapView` appends
    /// ACTUAL and PROJECTED under one `if`, so a live card with a scoreboard
    /// but no pace projection still draws nothing.
    func testALiveCardWithAScoreButNoPaceProjectionStillDrawsNothing() {
        XCTAssertTrue(MarketMapRail.totalMapDrawsNothing(
            hasThresholds: false, lineMarker: nil, isLive: true, isDone: false,
            hasScoreboardTotal: true, hasProjectedTotal: false))
    }

    /// A scoreboard total only becomes a FINAL marker once the match is over —
    /// a pre-match card holding a stale score must not be kept alive by it.
    func testAScoreboardTotalBeforeTheMatchIsNotSomethingToDraw() {
        XCTAssertTrue(MarketMapRail.totalMapDrawsNothing(
            hasThresholds: false, lineMarker: nil, isLive: false, isDone: false,
            hasScoreboardTotal: true, hasProjectedTotal: true))
    }

    // MARK: - #3576: the card draws, but is the shape on it data?

    /// The photographed card, condition for condition. Event 15292756 (Lions @
    /// Colts, NFL, `completed`, DET 25 – IND 16) served **0 totals rows** —
    /// re-measured against production 2026-09-06 and still 0 — under a subtitle
    /// reading "Final points distribution".
    ///
    /// Three things are asserted together because the fix is only right if all
    /// three hold: the card is still drawn, it no longer claims a distribution,
    /// and the rail is told not to shade one.
    func testThePhotographedSettledNFLCardKeepsItsCardAndDropsTheWordDistribution() {
        // 0 totals rows, measured. The builder's first exit hands the rail a
        // uniform 8, which is exactly the pale bar in the photograph.
        let drawn = drawnHeights([])
        XCTAssertEqual(drawn, Array(repeating: 8.0, count: 14))

        XCTAssertFalse(MarketMapRail.totalMapDrawsNothing(
            hasThresholds: false, lineMarker: nil, isLive: false, isDone: true,
            hasScoreboardTotal: true, hasProjectedTotal: false
        ), "#2086 — the FINAL tile is a real fact, so the card is declared, not deleted")

        XCTAssertFalse(
            MarketMapRail.totalRailHasDistribution(density: drawn),
            "nothing was quoted, so the flat rail is a placeholder"
        )
        XCTAssertEqual(
            MarketMapRail.fullTotalSubtitle(isDone: true, hasDistribution: false, unit: "points"),
            "Final points",
            "the sentence is the defect: the card may not promise a distribution it has not got"
        )
    }

    /// 🔴 BOTH DIRECTIONS. The damaging mirror regression is stripping the word
    /// from every settled game that DOES have a distribution, which would make
    /// the fix a downgrade on every well-quoted game.
    ///
    /// **Re-keyed by #4692, and re-measured rather than re-typed.** The rule now
    /// turns on the served PRICES, which the old fixture — nineteen bare
    /// thresholds off event 14632820 — did not carry, so the question this case
    /// exists to ask could not be put to it at all. native/093 predicted the
    /// fixture would invert, reasoning that a settled game's cover lines collapse
    /// to one price by construction. **Measured, that is true only of blowouts**,
    /// and both halves are now pinned with real rows:
    ///
    /// 1. Event 15296447 (Derby County 0 – West Ham United 3, `completed`),
    ///    `GET /api/events/15296447/game-markets` 2026-09-10: seven goal lines
    ///    0.5 → 6.5 priced `0.99, 0.99, 0.99, 0.01, 0.01, 0.01, 0.01`. The lines
    ///    STRADDLE the final, so the prices step where the total landed and the
    ///    rail draws that step — a settled card with a real, if coarse, shape,
    ///    and the reason this rule is not a status check.
    /// 2. Event 14632820 (49ers @ Rams, NFL) — the old fixture's own event,
    ///    re-measured the same day and now carrying what it serves: nineteen
    ///    lines walking 0.945 down to 0.065. The well-quoted ladder the mirror
    ///    regression would ruin. (Its thresholds moved too; the line at 23.5 is
    ///    now 27.5. A fixture of bare numbers looked stable only because nothing
    ///    was checking the half that had drifted.)
    func testASettledGameWithRealLinesKeepsItsDistributionAndItsWord() {
        let westHam: [(threshold: Double, overProb: Double)] = [
            (0.5, 0.99), (1.5, 0.99), (2.5, 0.99),
            (3.5, 0.01), (4.5, 0.01), (5.5, 0.01), (6.5, 0.01),
        ]
        XCTAssertTrue(
            MarketMapRail.totalRailHasDistribution(density: drawnHeights(westHam)),
            "the step from 0.99 to 0.01 at the final IS the shape; a settled card may keep its word"
        )

        let production: [(threshold: Double, overProb: Double)] = [
            (27.5, 0.945), (30.5, 0.91), (33.5, 0.87), (36.5, 0.815), (39.5, 0.755),
            (42.5, 0.67), (45.5, 0.58), (46.5, 0.555), (47.5, 0.515), (48.5, 0.475),
            (49.5, 0.455), (50.5, 0.43), (51.5, 0.39), (54.5, 0.315), (57.5, 0.245),
            (60.5, 0.195), (63.5, 0.145), (66.5, 0.085), (69.5, 0.065),
        ]
        XCTAssertTrue(MarketMapRail.totalRailHasDistribution(density: drawnHeights(production)))
        XCTAssertEqual(
            MarketMapRail.fullTotalSubtitle(isDone: true, hasDistribution: true, unit: "points"),
            "Final points distribution"
        )
        XCTAssertEqual(
            MarketMapRail.halfTotalSubtitle(hasDistribution: true, unit: "points"),
            "Half points distribution"
        )
    }

    /// The rule is pinned against both of `MarketMapRail.densityFromThresholds`'s
    /// flat exits — driven THROUGH the builder now rather than restated from
    /// outside it, which is the whole of what #4692 changed — and against the
    /// smallest real distribution.
    func testTheRuleMirrorsBothOfTheDensityBuildersFlatExits() {
        // Exit 1 — fewer than two lines.
        XCTAssertFalse(MarketMapRail.totalRailHasDistribution(density: drawnHeights([])))
        XCTAssertFalse(
            MarketMapRail.totalRailHasDistribution(density: drawnHeights([(44.5, 0.5)]))
        )
        // Exit 2 — no pair separated by a positive gap. `rawPdf` skips every
        // `dt <= 0`, so this returns the same uniform 8 as exit 1.
        XCTAssertFalse(
            MarketMapRail.totalRailHasDistribution(density: drawnHeights([(44.5, 0.6), (44.5, 0.4)]))
        )
        XCTAssertFalse(
            MarketMapRail.totalRailHasDistribution(
                density: drawnHeights([(7, 0.9), (7, 0.5), (7, 0.1)])
            )
        )
        // 🔴 THE THIRD CASE, which is #4692's own and which NEITHER exit
        // produces: distinct lines at one price difference to fourteen zeros.
        // The old threshold rule called this a distribution.
        XCTAssertEqual(
            drawnHeights([(44.5, 0.99), (45.5, 0.99)]), Array(repeating: 0.0, count: 14)
        )
        XCTAssertFalse(
            MarketMapRail.totalRailHasDistribution(
                density: drawnHeights([(44.5, 0.99), (45.5, 0.99)])
            )
        )
        // Two distinct lines at DIFFERENT prices are a single interval, so the
        // builder's `rawPdf.count == 1` branch gives every segment the same
        // height: a solid edge-to-edge band that asserts no shape at all. #4692
        // refuses that too, and that arm is the 2-line flip.
        XCTAssertEqual(
            drawnHeights([(44.5, 0.6), (45.5, 0.4)]), Array(repeating: 96.0, count: 14)
        )
        XCTAssertFalse(
            MarketMapRail.totalRailHasDistribution(density: drawnHeights([(44.5, 0.6), (45.5, 0.4)]))
        )
        // The smallest thing that IS a distribution: three lines, two intervals,
        // different mass in each.
        XCTAssertTrue(
            MarketMapRail.totalRailHasDistribution(
                density: drawnHeights([(44.5, 0.9), (45.5, 0.6), (46.5, 0.55)])
            )
        )
    }

    /// `extractTotalThresholds` sorts, but the builder is handed a bare array and
    /// must not depend on that: the same rows in any order draw the same rail and
    /// get the same answer.
    ///
    /// (#4692 kept this case rather than retiring it with the threshold rule it
    /// was written for. Sortedness stopped being a property of the RULE's input —
    /// drawn heights have no order left to get wrong — but it is still a property
    /// of the BUILDER's, which is where it was always really being tested.)
    func testTheRuleDoesNotDependOnTheCallerHavingSorted() {
        let inOrder: [(threshold: Double, overProb: Double)] = [
            (23.5, 0.9), (44.5, 0.6), (65.5, 0.1),
        ]
        let shuffled: [(threshold: Double, overProb: Double)] = [
            (65.5, 0.1), (23.5, 0.9), (44.5, 0.6),
        ]
        XCTAssertEqual(drawnHeights(inOrder), drawnHeights(shuffled))
        XCTAssertTrue(MarketMapRail.totalRailHasDistribution(density: drawnHeights(shuffled)))
    }

    /// The heights the full-game totals card draws for a set of served rows — the
    /// card's own call, in the card's own order, so a fixture answers the question
    /// production asks instead of a paraphrase of it.
    ///
    /// `totalBounds` returns `(max(0, min - pad), max + pad)` outright whenever
    /// any line parsed, so the sport's declared span cannot reach any specimen
    /// with lines on it: `declared: nil` here is faithful, not a shortcut.
    private func drawnHeights(
        _ served: [(threshold: Double, overProb: Double)]
    ) -> [Double] {
        let bounds = MarketMapRail.totalBounds(
            thresholds: served.map(\.threshold), markerValues: [], declared: nil, pad: 10
        )
        return MarketMapRail.densityFromThresholds(
            served, rangeMin: bounds.min, rangeMax: bounds.max, segments: 14
        )
    }

    /// An UNSETTLED card is out of scope and must not move. Its subtitle never
    /// contained the word, so neither state may change it — a fix that routed
    /// this string through the new rule would rewrite every upcoming game's
    /// card for no reason.
    func testAnUnsettledCardsSubtitleIsIdenticalInBothStates() {
        for hasDistribution in [true, false] {
            XCTAssertEqual(
                MarketMapRail.fullTotalSubtitle(
                    isDone: false, hasDistribution: hasDistribution, unit: "points"
                ),
                "Projected total points",
                "the pre-game subtitle promises a projected total, and the PROJECTION marker is one"
            )
        }
    }

    /// The half card gets the same treatment because it has the same defect —
    /// the same `MarketMapRail.densityFromThresholds`, the same hard-coded word.
    func testTheHalfCardDropsTheWordOnTheSameCondition() {
        XCTAssertEqual(
            MarketMapRail.halfTotalSubtitle(hasDistribution: false, unit: "points"),
            "Half points"
        )
    }

    /// #3630 — the subtitle is unit-aware and must stay so on both branches; a
    /// bases map that started saying "points" would be a fresh bug of the class
    /// `SportVocab.totalTitle` exists to close.
    func testBothSubtitleBranchesCarryTheMapsOwnUnit() {
        XCTAssertEqual(
            MarketMapRail.fullTotalSubtitle(isDone: true, hasDistribution: false, unit: "bases"),
            "Final bases"
        )
        XCTAssertEqual(
            MarketMapRail.fullTotalSubtitle(isDone: true, hasDistribution: true, unit: "games"),
            "Final games distribution"
        )
        XCTAssertEqual(
            MarketMapRail.halfTotalSubtitle(hasDistribution: false, unit: "runs"),
            "Half runs"
        )
    }

    // MARK: - #3763: the same question, asked of the margin card

    /// Every density literal below is what `buildDensityFromSpreads` returns for
    /// a REAL event page, replayed from that page's own
    /// `/api/events/<id>/game-markets` spreads through the builder's arithmetic —
    /// production, 2026-09-06, 22 drawable margin maps over seven leagues
    /// (`artifacts-native-049/census049-margin.json`). Heights are rounded to one
    /// decimal for legibility; the rule reads distinctness, which rounding here
    /// preserves.

    /// The photographed card. Event 15305580 (Zheng @ Swiatek, US Open) after
    /// #3743 left it at one honest rung: one bin at full height, thirteen at
    /// zero, under "Projected margin distribution".
    func testThePhotographedSingleRungMarginCardDropsTheWordDistribution() {
        let swiatekZheng: [Double] = [0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 96, 0]

        XCTAssertFalse(
            MarketMapRail.marginRailHasDistribution(density: swiatekZheng),
            "one bar is not a distribution, however tall"
        )
        XCTAssertEqual(
            MarketMapRail.fullMarginSubtitle(isDone: false, canStillBeGraded: true, hasDistribution: false),
            "Projected margin",
            "the sentence is the defect: the card may not promise a shape it has not got"
        )
    }

    /// 🔴 THE CARD THAT DECIDES THE SIGNATURE. Event 15305475 (Twins @ White Sox)
    /// draws FIVE populated bins, all at exactly the same height. A
    /// `populatedBins >= 2` rule — the obvious port of the totals rule — passes
    /// this card and prints "distribution" over a solid uniform block, which is
    /// #3576's complaint verbatim.
    ///
    /// It is a settled game, and that is why this is a class and not a specimen:
    /// its five legs are "Chicago WS wins by over 1.5 … 5.5 runs" at `0.99` each,
    /// because the White Sox won by six. Every settled game with a spread ladder
    /// flattens the same way — the lines inside the final margin all resolve to
    /// ~1 — so a bin-count rule would overclaim on all of them.
    func testFivePopulatedBinsAtOneHeightAreStillNotADistribution() {
        let flatPlateau: [Double] = [0, 0, 0, 0, 0, 0, 96, 96, 96, 96, 96, 0, 0, 0]

        XCTAssertEqual(flatPlateau.filter { $0 > 0 }.count, 5, "five bins are populated")
        XCTAssertFalse(
            MarketMapRail.marginRailHasDistribution(density: flatPlateau),
            "a five-bin flat plateau asserts no shape — bin COUNT would have passed it"
        )
    }

    /// 🔴 BOTH DIRECTIONS. The damaging mirror regression is stripping the word
    /// from every well-quoted card. Event 14780138 (Patriots @ Seahawks, NFL)
    /// serves 31 rungs and draws a genuinely peaked rail across 12 bins; 13 of
    /// the 22 censused cards are of this kind and none of them may move.
    func testAWellQuotedNFLMarginCardKeepsItsShapeAndItsWord() {
        let patriotsSeahawks: [Double] = [
            0, 37.2, 37.2, 67.1, 89.8, 89.8, 96, 89.8, 78.5, 37.2, 31, 37.2, 12.4, 0,
        ]
        XCTAssertTrue(MarketMapRail.marginRailHasDistribution(density: patriotsSeahawks))
        XCTAssertEqual(
            MarketMapRail.fullMarginSubtitle(isDone: false, canStillBeGraded: true, hasDistribution: true),
            "Projected margin distribution"
        )
        XCTAssertEqual(
            MarketMapRail.fullMarginSubtitle(isDone: true, canStillBeGraded: false, hasDistribution: true),
            "Final margin distribution"
        )
        XCTAssertEqual(
            MarketMapRail.halfMarginSubtitle(hasDistribution: true),
            "Half margin distribution"
        )
    }

    /// 🔴 THE DIFFERENCE FROM THE TOTALS RULE, and the one a port would miss.
    /// `fullTotalSubtitle` leaves its unsettled string alone because that string
    /// never said "distribution". The margin card's does, in BOTH states, so both
    /// are gated. The censused single-rung population is mixed — live US Open
    /// matches and the completed MLB game 15305471 — so a settled-only gate would
    /// have left most of them overclaiming.
    func testTheMarginCardIsGatedBeforeTheGameAsWellAsAfterIt() {
        XCTAssertEqual(
            MarketMapRail.fullMarginSubtitle(isDone: false, canStillBeGraded: true, hasDistribution: false),
            "Projected margin",
            "an upcoming or live card overclaims too — this is not a settled-only rule"
        )

        // 15305471, Rays @ Rangers, `completed`: one rung, one bin.
        let settledSingleRung: [Double] = [0, 0, 0, 0, 0, 0, 0, 0, 0, 96, 0, 0, 0, 0]
        XCTAssertFalse(MarketMapRail.marginRailHasDistribution(density: settledSingleRung))
        XCTAssertEqual(
            MarketMapRail.fullMarginSubtitle(isDone: true, canStillBeGraded: false, hasDistribution: false),
            "Final margin"
        )
    }

    /// The half card has the same hard-coded word over the same builder's output,
    /// exactly as `halfTotalCard` did before #3576.
    func testTheHalfMarginCardDropsTheWordOnTheSameCondition() {
        XCTAssertEqual(MarketMapRail.halfMarginSubtitle(hasDistribution: false), "Half margin")
    }

    // MARK: - #10149: a canceled game's margin card is not a forecast

    /// The view's own composition: `isDone` is `EventState.isFinished`, and the
    /// gate is `EventState.canStillBeGraded` — the two computed properties on
    /// `MarketMapView`, asked with a FIXED clock so no anchor here branches on
    /// the day the suite runs.
    private static let seen10149 = ISO8601DateFormatter().date(from: "2026-10-02T02:30:00Z")!

    private static func subtitle10149(
        status: String, commenceTime: Date?, hasDistribution: Bool
    ) -> String {
        MarketMapRail.fullMarginSubtitle(
            isDone: EventState.isFinished(status),
            canStillBeGraded: EventState.canStillBeGraded(
                status, commenceTime: commenceTime, now: seen10149
            ),
            hasDistribution: hasDistribution
        )
    }

    /// 🔴 THE PHOTOGRAPHED CARD. Event 15319530 (Orioles @ Yankees, Sep 27,
    /// `status=suspended`, ESPN period `Canceled`): the hero read **Canceled**
    /// and this card read **Run margin map · Projected margin**. Not finished,
    /// started, so it cannot be graded — and it is not settled either, so it may
    /// not be handed a `Final` it never had.
    func testTheCanceledSpecimenReadsLastQuotedMargin() {
        let firstPitch = ISO8601DateFormatter().date(from: "2026-09-27T17:05:00Z")!
        XCTAssertFalse(EventState.isFinished("suspended"), "the specimen is not settled")
        XCTAssertFalse(
            EventState.canStillBeGraded("suspended", commenceTime: firstPitch, now: Self.seen10149),
            "the specimen started and stopped, so no final can arrive — the marker's gate already says so"
        )

        let bare = Self.subtitle10149(status: "suspended", commenceTime: firstPitch, hasDistribution: false)
        XCTAssertEqual(bare, "Last quoted margin", "#10149: the canceled card is captioned in the past tense")
        XCTAssertFalse(bare.contains("Projected"), "a game that will never be played is not projected")
        XCTAssertFalse(bare.contains("Final"), "and it is not given a fabricated final")

        XCTAssertEqual(
            Self.subtitle10149(status: "suspended", commenceTime: firstPitch, hasDistribution: true),
            "Last quoted margin distribution",
            "the distribution word still follows the drawn density, not the tense"
        )
    }

    /// 🔴 THE GATE, NOT THE STATUS. #4021's row: `suspended` four days before it
    /// was due to be played. `canStillBeGraded` asks the clock and says yes, so
    /// the card keeps its forecast. A blanket "suspended ⇒ last quoted" rule
    /// would fail here.
    func testAFutureSuspendedRowStillAllowedByTheGateStaysProjected() {
        let notYet = ISO8601DateFormatter().date(from: "2026-10-06T00:00:00Z")!
        XCTAssertTrue(EventState.canStillBeGraded("suspended", commenceTime: notYet, now: Self.seen10149))
        XCTAssertEqual(
            Self.subtitle10149(status: "suspended", commenceTime: notYet, hasDistribution: false),
            "Projected margin"
        )
        XCTAssertEqual(
            Self.subtitle10149(status: "suspended", commenceTime: notYet, hasDistribution: true),
            "Projected margin distribution"
        )
    }

    /// The eligible controls: a scheduled game and a live one keep the forecast
    /// noun, with and without a distribution under it.
    func testEligibleScheduledAndLiveCardsKeepProjectedMargin() {
        let tonight = ISO8601DateFormatter().date(from: "2026-10-02T23:05:00Z")!
        let underway = ISO8601DateFormatter().date(from: "2026-10-02T01:40:00Z")!
        for (status, start) in [("scheduled", tonight), ("live", underway)] {
            XCTAssertEqual(
                Self.subtitle10149(status: status, commenceTime: start, hasDistribution: false),
                "Projected margin", status
            )
            XCTAssertEqual(
                Self.subtitle10149(status: status, commenceTime: start, hasDistribution: true),
                "Projected margin distribution", status
            )
        }
    }

    /// The settled controls, and the precedence: `Final` wins whatever the gate
    /// argument says, so the new parameter can never demote a real result.
    func testSettledCardsKeepFinalMarginAndFinalTakesPrecedence() {
        let played = ISO8601DateFormatter().date(from: "2026-10-01T23:05:00Z")!
        for status in ["completed", "closed"] {
            XCTAssertEqual(
                Self.subtitle10149(status: status, commenceTime: played, hasDistribution: false),
                "Final margin", status
            )
            XCTAssertEqual(
                Self.subtitle10149(status: status, commenceTime: played, hasDistribution: true),
                "Final margin distribution", status
            )
        }
        for gate in [true, false] {
            XCTAssertEqual(
                MarketMapRail.fullMarginSubtitle(isDone: true, canStillBeGraded: gate, hasDistribution: false),
                "Final margin",
                "settled precedes the gate (canStillBeGraded: \(gate))"
            )
        }
    }

    /// 🔴 THE MOUNTED CALLER. A helper that knows three tenses changes nothing if
    /// the card hands it a constant. The one full-game margin call in
    /// `MarketMapView` must pass the view's EXISTING `canStillBeGraded` — the
    /// same property the PROJECTION marker on that card reads — and that property
    /// must still be `EventState.canStillBeGraded`, not a new reading of status.
    ///
    /// 🪤 Reads CODE, not the file: comment lines are stripped first, so the
    /// explanation beside the call cannot satisfy its own guard.
    func testTheFullMarginCardPassesItsOwnGradeabilityGate() throws {
        let code = try Self.code10149(at: "Bain Luck/Components/MarketMapView.swift")
        let needle = "MarketMapRail.fullMarginSubtitle("

        XCTAssertEqual(
            code.components(separatedBy: needle).count - 1, 1,
            "MarketMapView mounts the full-game margin subtitle exactly once"
        )
        let args = try XCTUnwrap(Self.callArguments10149(of: needle, in: code))
        XCTAssertTrue(args.contains("isDone: isDone"), args)
        XCTAssertTrue(
            args.contains("canStillBeGraded: canStillBeGraded"),
            "the caption must read the card's own gradeability gate — got: \(args)"
        )
        XCTAssertTrue(
            code.contains("MarketMapRail.drawsPregameMarker(canStillBeGraded: canStillBeGraded)"),
            "and that is the same property the PROJECTION marker is gated on"
        )
        XCTAssertTrue(
            code.contains("EventState.canStillBeGraded(eventStatus, commenceTime: commenceTime)"),
            "the property is #4018's predicate, not a new interpretation of status"
        )
    }

    private static func code10149(at path: String) throws -> String {
        let url = URL(fileURLWithPath: #filePath)      // …/BainLuckTests/<this file>.swift
            .deletingLastPathComponent()               // …/BainLuckTests
            .deletingLastPathComponent()               // …/ios/Bain Luck
            .appendingPathComponent(path)
        return try String(contentsOf: url, encoding: .utf8)
            .split(separator: "\n", omittingEmptySubsequences: false)
            .filter { !$0.trimmingCharacters(in: .whitespaces).hasPrefix("//") }
            .joined(separator: "\n")
    }

    /// The text between `needle`'s opening parenthesis and the one that closes
    /// it. Paren-counting, deliberately not a parser — the call's arguments
    /// themselves contain a nested call.
    private static func callArguments10149(of needle: String, in code: String) -> String? {
        guard let start = code.range(of: needle)?.upperBound else { return nil }
        var depth = 1
        var index = start
        while index < code.endIndex {
            switch code[index] {
            case "(": depth += 1
            case ")":
                depth -= 1
                if depth == 0 { return String(code[start..<index]) }
            default: break
            }
            index = code.index(after: index)
        }
        return nil
    }

    /// The degenerate rails, pinned so a future edit cannot make one of them
    /// claim a shape. The all-`5` array is what `buildDensityFromSpreads` returns
    /// for NO rungs at all — a uniform rail that `marginMapIsEmptyChrome` usually
    /// suppresses, and which must never read as a distribution if it does draw.
    func testTheDegenerateRailsClaimNothing() {
        XCTAssertFalse(MarketMapRail.marginRailHasDistribution(density: []))
        XCTAssertFalse(MarketMapRail.marginRailHasDistribution(density: Array(repeating: 0, count: 14)))
        XCTAssertFalse(
            MarketMapRail.marginRailHasDistribution(density: Array(repeating: 5, count: 14)),
            "`buildDensityFromSpreads([])`'s flat rail is a placeholder, not data"
        )
        XCTAssertFalse(MarketMapRail.marginRailHasDistribution(density: [96]))
    }

    /// The admitted borderline, asserted so it is on the record as a decision
    /// rather than an accident. Event 15298326 (Cardinals @ Rockies) draws two
    /// bins at wildly different heights. Two bars do say where the mass is, so
    /// this is a distribution; what the rule refuses is a rail asserting NO
    /// shape, not one asserting a coarse shape.
    func testTwoBinsOfDifferentHeightAreADistribution() {
        let cardinalsRockies: [Double] = [0, 0, 0, 0, 96, 0, 0, 0, 0, 1.9, 0, 0, 0, 0]
        XCTAssertTrue(MarketMapRail.marginRailHasDistribution(density: cardinalsRockies))
    }

    /// Zero is not a height. A rail whose only variation is between "shaded" and
    /// "not shaded" has one height on it, and the rule must not read the zeros as
    /// a second one — that reading would call every single-rung card a
    /// distribution and fix nothing.
    func testTheZeroBinsAreNotCountedAsASecondHeight() {
        XCTAssertFalse(MarketMapRail.marginRailHasDistribution(density: [0, 96, 0]))
        XCTAssertFalse(MarketMapRail.marginRailHasDistribution(density: [96, 0, 96, 0, 96]))
        XCTAssertTrue(MarketMapRail.marginRailHasDistribution(density: [96, 0, 95.9]))
    }

    // MARK: - #3820: a marker dot stays on the rail it names

    /// The specimen, replayed as arithmetic. Every number here was read off
    /// `artifacts-native-051/mlb-15305472-s700.png` in pixels at @3x BEFORE the
    /// fix was written, and the model was required to reproduce BOTH dots
    /// before either was believed — a model that fits one marker and misses its
    /// twin is describing a hidden variable, not the layout.
    private let railWidth: Double = 342      // 402 - 2*16 page - 2*14 card
    private let dotWidth: Double = 24        // 22 pt frame + a 2 pt centred stroke

    /// 🔴 THE DEFECT. `FINAL 18` on a `4 … 18` rail is 100%, so `.position`
    /// centred the dot on the rail's own trailing edge and half of it — 12 pt —
    /// hung outside the track. Measured centre 1115.5 px against a rail ending
    /// at 1115.5 px: the same number, which is the whole bug.
    func testAValueAtTheTopOfTheScaleKeepsItsDotOnTheRail() {
        let ideal = railWidth   // (18 - 4) / (18 - 4) = 100%
        XCTAssertEqual(ideal, 342, "the pre-fix centre was the rail's own end")

        let placed = MarketMapRail.clampedMarkerCenterX(
            idealX: ideal, markerWidth: dotWidth, railWidth: railWidth
        )
        XCTAssertEqual(placed, 330, accuracy: 0.001)
        XCTAssertLessThanOrEqual(
            placed + dotWidth / 2, railWidth,
            "the dot's trailing edge must not pass the end of its own track"
        )
    }

    /// The other end, which no production frame has photographed yet and which
    /// is reachable by any game landing on the floor of its scale. Asserted in
    /// the same breath because a clamp written for one end is exactly the shape
    /// of bug that ships fixing only one end.
    func testAValueAtTheBottomOfTheScaleKeepsItsDotOnTheRail() {
        let placed = MarketMapRail.clampedMarkerCenterX(
            idealX: 0, markerWidth: dotWidth, railWidth: railWidth
        )
        XCTAssertEqual(placed, 12, accuracy: 0.001)
        XCTAssertGreaterThanOrEqual(
            placed - dotWidth / 2, 0,
            "the dot's leading edge must not pass the start of its own track"
        )
    }

    /// 🔴 THE HALF THE CLAMP IS UNSAFE AGAINST. Over-correcting an overhang is
    /// safe against a dot leaving the track and UNSAFE against that dot closing
    /// on its neighbour — a bound is only ever safe against one of the two
    /// failures, so the other one gets a number.
    ///
    /// On the specimen the two centres sit 132 px = 44 pt apart. The clamp moves
    /// `FINAL` 12 pt and leaves `PRE-GAME` alone, so 32 pt remains against a
    /// 24 pt drawn width: 8 pt of visible track still between them, which is
    /// what the photograph must show. A future change to `markerRadius` that
    /// would push these two into contact fails HERE.
    func testFinalAndPreGameStayApartAfterTheClamp() {
        let final = MarketMapRail.clampedMarkerCenterX(
            idealX: railWidth, markerWidth: dotWidth, railWidth: railWidth
        )
        // (16.2 - 4) / (18 - 4) = 87.142…%
        let preIdeal = railWidth * (16.2 - 4) / (18 - 4)
        let pre = MarketMapRail.clampedMarkerCenterX(
            idealX: preIdeal, markerWidth: dotWidth, railWidth: railWidth
        )
        XCTAssertEqual(pre, preIdeal, accuracy: 0.001, "a mid-scale dot is never moved")

        let separation = final - pre
        XCTAssertEqual(separation, 32.0, accuracy: 0.5)
        XCTAssertGreaterThan(
            separation, dotWidth,
            "the clamp must not push the end dot into the one beside it"
        )
    }

    /// A dot that is not at an end is not moved AT ALL. This is the assertion
    /// that stops the fix from quietly becoming an inset rail: every marker on
    /// every map in the app is mid-scale, and if this drifts, every card in the
    /// app is drawing its values in the wrong place to fix two of them.
    func testEveryInteriorValueIsLeftExactlyWhereItWas() {
        for pct in stride(from: 4.0, through: 96.0, by: 4.0) {
            let ideal = railWidth * pct / 100
            XCTAssertEqual(
                MarketMapRail.clampedMarkerCenterX(
                    idealX: ideal, markerWidth: dotWidth, railWidth: railWidth
                ),
                ideal, accuracy: 0.001,
                "\(pct)% is \(dotWidth / 2) pt clear of both ends and must not move"
            )
        }
    }

    /// The narrow rail. `densityRail` also draws inside a half-width card on
    /// iPad, where `markerRadius` drops to 11 and the drawn dot to 20 pt; the
    /// clamp must scale with the dot it is given rather than with a constant
    /// copied from the phone.
    func testTheClampFollowsTheDotSizeNotAHardCodedPhoneNumber() {
        let narrowDot: Double = 20   // markerRadius 11 → 11*2 - 4 + 2
        XCTAssertEqual(
            MarketMapRail.clampedMarkerCenterX(
                idealX: 280, markerWidth: narrowDot, railWidth: 280
            ),
            270, accuracy: 0.001
        )
    }

    /// The degenerate pass. SwiftUI hands a `GeometryReader` a zero width before
    /// it hands out a real one, and a rail narrower than its own dot has no
    /// placement that keeps the dot on it. Centre it rather than pick an end, so
    /// the first frame is symmetric instead of jammed left — and so the call
    /// site never grows an `if` for a case the geometry already answers.
    func testARailNarrowerThanItsOwnDotCentresTheDot() {
        XCTAssertEqual(
            MarketMapRail.clampedMarkerCenterX(idealX: 0, markerWidth: dotWidth, railWidth: 0),
            0, accuracy: 0.001
        )
        XCTAssertEqual(
            MarketMapRail.clampedMarkerCenterX(idealX: 30, markerWidth: dotWidth, railWidth: 16),
            8, accuracy: 0.001
        )
    }

    // MARK: - #3823, a settled totals ladder

    /// The eleven lines `/api/events/15305475/game-markets` serves for the
    /// photographed specimen, re-measured 2026-09-07. Minnesota 1 — Chicago WS
    /// 10, `completed`, so the final total is **11**.
    private let specimen15305475: [Double] = [
        2.5, 3.5, 4.5, 5.5, 6.5, 7.5, 8.5, 9.5, 10.5, 11.5, 12.5,
    ]

    /// 🟢 THE SHIP. The card drew the LOWEST six lines — `2.5 … 7.5`, every one
    /// of them cleared, every one priced `0.99`. After #3823 the same six-row
    /// window sits on the step, and the step is the answer: the reader sees the
    /// ladder stop clearing between `10.5` and `11.5`, which is 11 runs, which is
    /// what the game scored.
    func testTheSettledSpecimenShowsTheStepRatherThanSixIdenticalRows() {
        let window = MarketMapRail.settledLadderWindow(
            sortedThresholds: specimen15305475, finalTotal: 11, limit: 6
        )
        XCTAssertEqual(Array(window), [5, 6, 7, 8, 9, 10])

        let shown = window.map { specimen15305475[$0] }
        XCTAssertEqual(shown, [7.5, 8.5, 9.5, 10.5, 11.5, 12.5])

        let verdicts = shown.map {
            MarketMapRail.totalLadderResult(threshold: $0, finalTotal: 11)
        }
        XCTAssertEqual(verdicts, [.over, .over, .over, .over, .under, .under],
                       "the step must be INSIDE the window or the row set is no better than before")
    }

    /// 🔴 THE REGRESSION THE WINDOW ALONE WOULD LEAVE, pinned as the thing that
    /// was wrong. Grading the OLD window turns six identical `99%`s into six
    /// identical `HIT`s — a different sentence saying just as little. If someone
    /// later "simplifies" `settledLadderWindow` back to a `prefix`, this fails.
    func testGradingTheOldLowestSixWindowWouldHaveSaidNothing() {
        let oldWindow = Array(specimen15305475.prefix(6))
        let verdicts = Set(oldWindow.map {
            MarketMapRail.totalLadderResult(threshold: $0, finalTotal: 11)
        })
        XCTAssertEqual(verdicts, [.over],
                       "every one of the lowest six lines resolved the same way, which is why "
                       + "the window had to move and not just the wording")
    }

    /// 🔴 BOTH DIRECTIONS. An UNSETTLED card keeps its percentages — no rung
    /// grows a verdict before there is a result to grade it against.
    ///
    /// #7737 CORRECTED THE SECOND HALF OF THIS TEST'S ORIGINAL CLAIM. It read
    /// "an unsettled card is untouched … it keeps `prefix(limit)`, because
    /// before the game the lowest lines are the ones a reader wants". The last
    /// clause was never measured and is false: before the game the lowest lines
    /// are the ones the market has already priced out. The pre-game window now
    /// centres the same way the settled one does
    /// (``testThePregameWindowCentresOnTheMarketsOwnCrossing``). What survives
    /// unchanged, and is what this test is now for, is the GRADING: still no
    /// verdicts, still prices.
    func testAnUnsettledCardKeepsItsPricesAndGradesNothing() {
        XCTAssertNil(MarketMapView.LadderRow(label: "Over 2.5", prob: 0.99, color: .purple).result,
                     "a row with no verdict prints its price, which is every pre-game row")
        // The settled arm is the only one that can produce a verdict, and it is
        // reached only when a final exists.
        let pregame = MarketMapRail.totalLadderWindow(
            sortedThresholds: specimen15305475,
            sortedOverProbabilities: Array(repeating: 0.99, count: specimen15305475.count),
            settledTotal: nil,
            limit: 6
        )
        XCTAssertEqual(pregame.count, 6, "six rungs before a result, as after one")
    }

    /// The two ends, which the centred window has to handle without a special
    /// case for either.
    func testTheWindowSlidesBackInsideTheArrayAtBothEnds() {
        // Cleared every line: show the six it came closest to failing.
        XCTAssertEqual(
            Array(MarketMapRail.settledLadderWindow(
                sortedThresholds: specimen15305475, finalTotal: 40, limit: 6)),
            [5, 6, 7, 8, 9, 10]
        )
        // Cleared none: show the bottom six.
        XCTAssertEqual(
            Array(MarketMapRail.settledLadderWindow(
                sortedThresholds: specimen15305475, finalTotal: 0, limit: 6)),
            [0, 1, 2, 3, 4, 5]
        )
        // Fewer lines than the card draws: all of them, no window arithmetic.
        XCTAssertEqual(
            Array(MarketMapRail.settledLadderWindow(
                sortedThresholds: [44.5, 45.5], finalTotal: 50, limit: 6)),
            [0, 1]
        )
        // Degenerate inputs a layout pass can produce.
        XCTAssertTrue(MarketMapRail.settledLadderWindow(
            sortedThresholds: [], finalTotal: 11, limit: 6).isEmpty)
        XCTAssertTrue(MarketMapRail.settledLadderWindow(
            sortedThresholds: specimen15305475, finalTotal: 11, limit: 0).isEmpty)
    }

    /// 🔴 The push. Unreachable on today's data — 95,821 of 95,821 served `Over N`
    /// legs are half-lines (measured 2026-09-07) — and pinned anyway, because the
    /// `>=` that `TotalPointsSpectrumView:358` grades with is indistinguishable
    /// from the correct rule on a half-line and wrong on the first integer one.
    func testALineTheGameLandedExactlyOnIsNeitherHitNorMiss() {
        XCTAssertEqual(MarketMapRail.totalLadderResult(threshold: 11, finalTotal: 11), .push)
        XCTAssertEqual(MarketMapRail.totalLadderResult(threshold: 10.5, finalTotal: 11), .over)
        XCTAssertEqual(MarketMapRail.totalLadderResult(threshold: 11.5, finalTotal: 11), .under)
        XCTAssertEqual(MarketMapRail.totalLadderResultLabel(.push), "TIE")
        XCTAssertEqual(MarketMapRail.totalLadderResultAccessibilityLabel(.push), "exactly on the line")
    }

    /// Every verdict is four characters or fewer, which is what lets them share
    /// the 32 pt column that already holds `"100%"` in the same monospaced font.
    /// `MarketMapLadderTests` measures the column; this pins the premise.
    func testEveryVerdictIsNoWiderThanTheWidestPercentage() {
        for verdict: MarketMapRail.TotalLadderResult in [.over, .under, .push] {
            XCTAssertLessThanOrEqual(
                MarketMapRail.totalLadderResultLabel(verdict).count, "100%".count,
                "a verdict longer than the percentage it replaces silently truncates"
            )
        }
    }

    // MARK: - #3852, a settled MARGIN ladder

    /// The five cover lines `/api/events/15305475/game-markets` serves on the
    /// MARGIN side of the same photographed specimen, re-measured 2026-09-07 —
    /// "Chicago WS wins by over 1.5 / 2.5 / 3.5 / 4.5 / 5.5 runs", every one at
    /// `p = 0.99`. All five are HOME rungs; the away side is unquoted. Chicago
    /// WS 10 — Minnesota 1, so the home-signed final margin is **+9**.
    private let marginSpecimen15305475: [Double] = [1.5, 2.5, 3.5, 4.5, 5.5]

    /// Six rungs `1.5 … 6.5` on event 15305468, Cubs 3 — Marlins 10, measured in
    /// the same census. Home-signed final margin **+7**, and the card with the
    /// most rungs in the settled population — so it is where the window moving
    /// is most visible.
    private let marginSpecimen15305468: [Double] = [1.5, 2.5, 3.5, 4.5, 5.5, 6.5]

    /// 🔴 THE GUARD THIS SHIP IS ACTUALLY FOR, and the one proved by mutation
    /// rather than by passing first time.
    ///
    /// An AWAY rung on a game the HOME side won must MISS. Delete the sign flip
    /// in ``MarketMapRail/sideFinalMargin(gameMargin:isHome:)`` — return
    /// `gameMargin` for both sides — and the away rows come back HIT: the card
    /// would tell a reader Minnesota covered +1.5 in a game they lost by nine,
    /// which is a worse sentence than the `99%` this ship removes.
    func testAnAwayRungOnAGameTheHomeSideWonMisses() {
        let gameMargin = 9  // home by 9
        let awayFinal = MarketMapRail.sideFinalMargin(gameMargin: gameMargin, isHome: false)
        XCTAssertEqual(awayFinal, -9, "the away side lost by nine; that is its own margin")

        let verdicts = marginSpecimen15305475.map {
            MarketMapRail.totalLadderResult(threshold: $0, finalTotal: awayFinal)
        }
        XCTAssertEqual(verdicts, [.under, .under, .under, .under, .under],
                       "every away cover line must MISS on a game the away side lost")

        // And the same lines on the side that DID win.
        let homeFinal = MarketMapRail.sideFinalMargin(gameMargin: gameMargin, isHome: true)
        XCTAssertEqual(homeFinal, 9)
        XCTAssertEqual(
            marginSpecimen15305475.map {
                MarketMapRail.totalLadderResult(threshold: $0, finalTotal: homeFinal)
            },
            [.over, .over, .over, .over, .over]
        )
    }

    /// The away side WINNING is the same rule read the other way, and is the
    /// direction a home-only fixture would never exercise.
    func testAnAwayRungOnAGameTheAwaySideWonGradesAgainstItsOwnMargin() {
        // Away by 5 => the game's home-signed margin is -5.
        let awayFinal = MarketMapRail.sideFinalMargin(gameMargin: -5, isHome: false)
        XCTAssertEqual(awayFinal, 5)
        XCTAssertEqual(MarketMapRail.totalLadderResult(threshold: 3.5, finalTotal: awayFinal), .over)
        XCTAssertEqual(MarketMapRail.totalLadderResult(threshold: 5.5, finalTotal: awayFinal), .under)

        // The home side, on the same game, clears nothing.
        let homeFinal = MarketMapRail.sideFinalMargin(gameMargin: -5, isHome: true)
        XCTAssertEqual(homeFinal, -5)
        XCTAssertEqual(MarketMapRail.totalLadderResult(threshold: 1.5, finalTotal: homeFinal), .under)
    }

    /// 🔴 A PICK'EM RUNG IS WHY THE FLIP READS `isHome` AND NOT THE SIGN. At
    /// `margin: 0` the rung's own sign names no side, so a grader that switched
    /// on it would hand every such rung to the home team — #3568's defect one
    /// level down. Both sides get the opposite answer here, which is the whole
    /// point.
    func testAPickEmRungIsGradedByItsSideAndNotBySign() {
        let gameMargin = 2  // home by 2
        XCTAssertEqual(
            MarketMapRail.totalLadderResult(
                threshold: 0,
                finalTotal: MarketMapRail.sideFinalMargin(gameMargin: gameMargin, isHome: true)),
            .over, "home won, so 'home by more than 0' landed")
        XCTAssertEqual(
            MarketMapRail.totalLadderResult(
                threshold: 0,
                finalTotal: MarketMapRail.sideFinalMargin(gameMargin: gameMargin, isHome: false)),
            .under, "the same rung on the away side did not")
    }

    /// 🟢 THE SHIP, on the issue's own frame. The card drew the three TIGHTEST
    /// home lines — `1.5 · 2.5 · 3.5`, all at `99%`. Grading alone would have
    /// traded three identical prices for three identical `HIT`s, so the window
    /// has to move here for the same reason it moved on the totals card.
    func testTheSettledMarginSpecimenMovesItsWindowUp() {
        let sideFinal = MarketMapRail.sideFinalMargin(gameMargin: 9, isHome: true)
        let window = MarketMapRail.settledLadderWindow(
            sortedThresholds: marginSpecimen15305475, finalTotal: sideFinal, limit: 3
        )
        XCTAssertEqual(Array(window), [2, 3, 4])
        XCTAssertEqual(window.map { marginSpecimen15305475[$0] }, [3.5, 4.5, 5.5],
                       "the tightest lines the winner actually cleared, not the ones it cleared first")
    }

    /// The card with the most rungs in the settled population, where the window
    /// moving is the most visible thing on the frame: `1.5 · 2.5 · 3.5` becomes
    /// `4.5 · 5.5 · 6.5` on a game won by seven.
    func testTheSixRungSpecimenShowsTheTopOfItsLadder() {
        let sideFinal = MarketMapRail.sideFinalMargin(gameMargin: 7, isHome: true)
        let window = MarketMapRail.settledLadderWindow(
            sortedThresholds: marginSpecimen15305468, finalTotal: sideFinal, limit: 3
        )
        XCTAssertEqual(window.map { marginSpecimen15305468[$0] }, [4.5, 5.5, 6.5])
    }

    /// 🔴 THE REGRESSION GRADING ALONE WOULD LEAVE, pinned as the thing that was
    /// wrong — the margin twin of `testGradingTheOldLowestSixWindowWouldHaveSaidNothing`.
    /// If someone later drops the window and keeps only the verdicts, this fails.
    func testGradingTheOldTightestThreeWouldHaveSaidNothing() {
        let sideFinal = MarketMapRail.sideFinalMargin(gameMargin: 9, isHome: true)
        let oldWindow = Array(marginSpecimen15305475.prefix(3))
        XCTAssertEqual(
            Set(oldWindow.map { MarketMapRail.totalLadderResult(threshold: $0, finalTotal: sideFinal) }),
            [.over],
            "all three of the tightest lines resolved the same way, which is why the "
            + "window had to move and not just the wording")
    }

    /// The LOSING side keeps the tightest three, and that is the informative
    /// slice for it: "did not even cover +1.5". The centred window slides back to
    /// the bottom of the array without a special case.
    func testTheLosingSideKeepsItsTightestLines() {
        let sideFinal = MarketMapRail.sideFinalMargin(gameMargin: 9, isHome: false)
        let window = MarketMapRail.settledLadderWindow(
            sortedThresholds: marginSpecimen15305475, finalTotal: sideFinal, limit: 3
        )
        XCTAssertEqual(window.map { marginSpecimen15305475[$0] }, [1.5, 2.5, 3.5])
    }

    /// 🔴 NOT A HIDING RULE, and the pre-game card does not move. With no final
    /// there is no side margin, so the call site's `0 ..< min(limit, count)`
    /// stands and every row still prints its price.
    func testAnUnsettledMarginCardIsUntouched() {
        let settledMargin: Int? = nil
        let sideFinal = settledMargin.map {
            MarketMapRail.sideFinalMargin(gameMargin: $0, isHome: true)
        }
        XCTAssertNil(sideFinal, "no final margin means no verdict and no window")
        XCTAssertEqual(min(3, marginSpecimen15305475.count), 3)
        XCTAssertNil(
            MarketMapView.LadderRow(label: "CWS +1.5", prob: 0.99, color: .purple).result,
            "a row with no verdict prints its price, which is every pre-game margin row")
    }

    /// 🟠 The push, on the margin side. Unreachable on today's data — 39 of 39
    /// cover lines measured across the settled and NFL/NCAAF populations on
    /// 2026-09-07 are half-lines — and pinned because a tie is precisely the
    /// case where `>` and `>=` stop agreeing and `threshold` cannot tell them
    /// apart (#3788's admitted half-point). Grey "PUSH" claims neither.
    func testAMarginLineTheGameLandedExactlyOnIsNeitherHitNorMiss() {
        let sideFinal = MarketMapRail.sideFinalMargin(gameMargin: 3, isHome: true)
        XCTAssertEqual(MarketMapRail.totalLadderResult(threshold: 3, finalTotal: sideFinal), .push)
        XCTAssertEqual(MarketMapRail.totalLadderResult(threshold: 2.5, finalTotal: sideFinal), .over)
        XCTAssertEqual(MarketMapRail.totalLadderResult(threshold: 3.5, finalTotal: sideFinal), .under)
    }

    /// The sign flip is an involution, which is the property that makes "two
    /// totals ladders" true rather than merely convenient: flipping twice is the
    /// game's own margin, so neither side is privileged.
    func testTheSideFlipIsItsOwnInverse() {
        for margin in [-9, -1, 0, 1, 9] {
            let away = MarketMapRail.sideFinalMargin(gameMargin: margin, isHome: false)
            XCTAssertEqual(MarketMapRail.sideFinalMargin(gameMargin: away, isHome: false), margin)
            XCTAssertEqual(MarketMapRail.sideFinalMargin(gameMargin: margin, isHome: true), margin)
        }
    }

    // MARK: - The PRE-GAME totals window (#7737)

    /// The specimen, read off production 2026-09-21:
    /// `GET /api/events/14780545/game-markets` (New York Giants @ Los Angeles
    /// Rams), the 19 full-game `Over N points scored` rungs, ascending.
    ///
    /// Photographed drawing its lowest six on `origin/master` `e10feec93`:
    /// `artifacts-native-283/n283-event-mid.png`, a card headed
    /// `Projected total points` / `PROJECTION 46.5`.
    private let specimen14780545: [Double] = [
        27.5, 30.5, 33.5, 36.5, 39.5, 42.5, 45.5, 46.5, 47.5, 48.5,
        49.5, 50.5, 51.5, 54.5, 57.5, 60.5, 63.5, 66.5, 69.5,
    ]

    /// p(over) for `specimen14780545`, same order, same read.
    private let specimen14780545Prices: [Double?] = [
        0.955, 0.915, 0.875, 0.815, 0.750, 0.665, 0.565, 0.540, 0.505, 0.475,
        0.435, 0.405, 0.375, 0.305, 0.230, 0.160, 0.135, 0.085, 0.055,
    ]

    /// 🟢 THE SHIP. The card drew `27.5 … 42.5` — six lines the market had all
    /// but priced out — under a heading announcing a projection of 46.5. The
    /// centred window lands on the crossing instead, and the crossing is where
    /// the reader's question lives.
    func testThePregameWindowCentresOnTheMarketsOwnCrossing() {
        let window = MarketMapRail.pregameLadderWindow(
            sortedOverProbabilities: specimen14780545Prices, limit: 6
        )
        XCTAssertEqual(Array(window), [6, 7, 8, 9, 10, 11])

        let shown = window.map { specimen14780545[$0] }
        XCTAssertEqual(shown, [45.5, 46.5, 47.5, 48.5, 49.5, 50.5])

        XCTAssertTrue(shown.contains(46.5),
                      "the projection the card prints above the ladder must be ON the ladder")
        let prices = window.compactMap { specimen14780545Prices[$0] }
        XCTAssertTrue(prices.contains(where: { $0 >= 0.5 }) && prices.contains(where: { $0 < 0.5 }),
                      "the crossing must be INSIDE the window or the six rows are no better "
                      + "than the six they replaced")
    }

    /// 🔴 THE THING THAT WAS WRONG, pinned so a later "simplification" back to a
    /// `prefix` fails here rather than on a reader's screen. Every one of the
    /// old six was priced above 0.5, so the ladder never reached a line the
    /// market thought was live.
    func testTheOldLowestSixWindowNeverReachedTheCrossing() {
        let old = Array(specimen14780545Prices.prefix(6)).compactMap { $0 }
        XCTAssertEqual(old.count, 6)
        XCTAssertTrue(old.allSatisfy { $0 >= 0.5 },
                      "the lowest six were all odds-on, which is why the window had to move")
        let oldLines = Array(specimen14780545.prefix(6))
        XCTAssertTrue(oldLines.allSatisfy { $0 < 46.5 },
                      "and every one of them sat below the projection printed above them")
    }

    /// 🔴 NOT A HIDING RULE — the same count of rungs before and after, out of
    /// the same ladder. Only which six moves.
    func testThePregameWindowHidesNothingItDidNotHideBefore() {
        let before = 0 ..< min(6, specimen14780545.count)
        let after = MarketMapRail.pregameLadderWindow(
            sortedOverProbabilities: specimen14780545Prices, limit: 6
        )
        XCTAssertEqual(before.count, after.count)
        XCTAssertEqual(after.count, 6)
        XCTAssertEqual(specimen14780545.count, 19, "six of nineteen, either way")
    }

    /// The two ends, which the centred window handles without a special case —
    /// and the lower end is the OLD behaviour, reached as a limit case rather
    /// than chosen as the default.
    func testThePregameWindowSlidesBackInsideTheArrayAtBothEnds() {
        // The market expects every line to clear: show the six it rates closest
        // to failing, which are the top six.
        XCTAssertEqual(
            Array(MarketMapRail.pregameLadderWindow(
                sortedOverProbabilities: Array(repeating: 0.99, count: 19), limit: 6)),
            [13, 14, 15, 16, 17, 18]
        )
        // The market expects none of them to clear: the bottom six.
        XCTAssertEqual(
            Array(MarketMapRail.pregameLadderWindow(
                sortedOverProbabilities: Array(repeating: 0.01, count: 19), limit: 6)),
            [0, 1, 2, 3, 4, 5]
        )
        // Fewer lines than the card draws: all of them, no window arithmetic.
        XCTAssertEqual(
            Array(MarketMapRail.pregameLadderWindow(
                sortedOverProbabilities: [0.9, 0.2], limit: 6)),
            [0, 1]
        )
        // Degenerate inputs a layout pass can produce.
        XCTAssertTrue(MarketMapRail.pregameLadderWindow(
            sortedOverProbabilities: [], limit: 6).isEmpty)
        XCTAssertTrue(MarketMapRail.pregameLadderWindow(
            sortedOverProbabilities: specimen14780545Prices, limit: 0).isEmpty)
    }

    /// 🔴 A LADDER WITH NO PRICES RENDERS EXACTLY AS IT DID BEFORE THIS EXISTED.
    /// Without its own arm the `?? 1` in the crossing test reads every unpriced
    /// rung as "the market expects this to clear" and the window jumps to the
    /// TOP six — a silent change on the one input that carries no opinion at all.
    func testAnUnpricedLadderKeepsTheOldLowestSix() {
        XCTAssertEqual(
            Array(MarketMapRail.pregameLadderWindow(
                sortedOverProbabilities: Array(repeating: nil, count: 19), limit: 6)),
            [0, 1, 2, 3, 4, 5]
        )
        // One priced rung IS an opinion, so the centring applies from there on.
        var onePriced: [Double?] = Array(repeating: nil, count: 19)
        onePriced[12] = 0.2
        XCTAssertEqual(
            Array(MarketMapRail.pregameLadderWindow(
                sortedOverProbabilities: onePriced, limit: 6)),
            [9, 10, 11, 12, 13, 14]
        )
    }

    /// 🔴 THE ALIGNMENT CONTRACT, which is the part that can rot silently.
    /// `drawnFullTotalRungs` sorts the rungs by line and must read each rung's
    /// price THROUGH that sort. Fed an outcome array in payload order — which is
    /// NOT ascending, as the production specimen above is not — a build that
    /// sorted the prices separately, or not at all, centres the window on a
    /// price belonging to a different line.
    ///
    /// This is #7533's fault class (two slices of one payload ordered two
    /// different ways) in a new place, so it gets a test with a specimen that
    /// can actually tell the two implementations apart.
    func testTheWindowReadsThePriceOfTheLineItActuallyReturns() {
        // Payload order: descending. Ascending by line, the crossing is at 47.5.
        let names = specimen14780545.reversed().map { "Over \($0) points scored" }
        let lines: [Double?] = specimen14780545.reversed().map { $0 }
        let prices: [Double?] = specimen14780545Prices.reversed().map { $0 }

        let drawn = MarketMapRail.drawnFullTotalRungs(
            outcomeNames: names,
            thresholds: lines,
            overProbabilities: prices,
            settledTotal: nil,
            limit: 6
        )
        XCTAssertEqual(drawn.map(\.threshold), [45.5, 46.5, 47.5, 48.5, 49.5, 50.5],
                       "the same six lines the ascending specimen yields — the window must not "
                       + "depend on the order the payload happened to arrive in")
        // And each returned rung still points at its OWN row.
        for rung in drawn {
            XCTAssertEqual(lines[rung.index], rung.threshold)
        }
    }

    /// 🔴 AN UNPRICED RUNG REACHES THE WINDOW AS `nil`, NOT AS A FABRICATED
    /// COIN FLIP — the row's `?? 0.5` must not follow it there.
    ///
    /// Written because the mutant that appends `?? 0.5` to the call sites
    /// survived the whole 3,184-test suite. It is not a cosmetic difference:
    /// `0.5` is not `< 0.5`, so every unpriced rung would read as "the market
    /// expects this to clear", AND being non-nil it slips past the no-opinion
    /// arm — an entirely unpriced ladder would draw the TOP six instead of the
    /// bottom six it has always drawn. Both halves are asserted, the second
    /// through the window itself, because the first alone would pass against a
    /// helper nobody called.
    func testAnUnpricedRungReachesTheWindowAsNilNotAsACoinFlip() {
        XCTAssertNil(MarketMapRail.ladderWindowPrice(overProbability: nil, probability: nil))
        XCTAssertEqual(MarketMapRail.ladderWindowPrice(overProbability: 0.7, probability: 0.2), 0.7,
                       "the over price wins where both exist")
        XCTAssertEqual(MarketMapRail.ladderWindowPrice(overProbability: nil, probability: 0.2), 0.2,
                       "and the plain price is the fallback, as the row's own expression has it")

        let unpriced = (0..<19).map { _ in
            MarketMapRail.ladderWindowPrice(overProbability: nil, probability: nil)
        }
        XCTAssertEqual(
            Array(MarketMapRail.pregameLadderWindow(sortedOverProbabilities: unpriced, limit: 6)),
            [0, 1, 2, 3, 4, 5],
            "an unpriced ladder renders as it always has"
        )
        let coinFlips: [Double?] = Array(repeating: 0.5, count: 19)
        XCTAssertEqual(
            Array(MarketMapRail.pregameLadderWindow(sortedOverProbabilities: coinFlips, limit: 6)),
            [13, 14, 15, 16, 17, 18],
            "and this is what the fallback would have done instead — the top six, on a ladder "
            + "that carries no opinion at all"
        )
    }

    /// The settled arm is untouched by #7737: once there is a final, the prices
    /// are not what decides the window and passing different ones changes
    /// nothing.
    func testPricesDoNotMoveTheWindowOnceThereIsAFinal() {
        let optimistic = Array(repeating: Double?.some(0.99), count: specimen15305475.count)
        let pessimistic = Array(repeating: Double?.some(0.01), count: specimen15305475.count)
        let expected = MarketMapRail.settledLadderWindow(
            sortedThresholds: specimen15305475, finalTotal: 11, limit: 6
        )
        for prices in [optimistic, pessimistic] {
            XCTAssertEqual(
                MarketMapRail.totalLadderWindow(
                    sortedThresholds: specimen15305475,
                    sortedOverProbabilities: prices,
                    settledTotal: 11,
                    limit: 6
                ),
                expected
            )
        }
    }
}
