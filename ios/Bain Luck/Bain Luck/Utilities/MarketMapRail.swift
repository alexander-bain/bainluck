import CoreGraphics
import Foundation

// MARK: - The rail a totals map is drawn on

/// Where a totals map's axis starts and ends, and whether the card is worth
/// drawing at all.
///
/// #3503. Both answers used to live inline in `MarketMapView` as expressions
/// on a SwiftUI view, which meant the only way to assert either of them was to
/// rasterise the view and read pixels — and a raster cannot tell you why an
/// axis says `205`. They are pulled out here for the same reason
/// `SportVocab.projectedMarginNote` was pulled out of `ScoreDifferentialChart`
/// in #3465: the rule is a fact about numbers, not about a view.
///
/// What went wrong. A live tennis match (event 15305808, Kasnikowski vs
/// Marrero, `tennis_other`, photographed 2026-09-06) carried exactly one totals
/// row — `outcome_name: "Under"`, `"… Total Sets O/U 2.5"` — and
/// `extractTotalThresholds` only parses an outcome whose name contains
/// `"over"`. So no threshold parsed, and the rail fell back to
/// `max(0, 180 - 10) … 230 + 10`: **`170 · 205 · 240+`, on a card titled
/// "Games map — Projected total games"**, over a sport played in 20–40 games.
/// With no thresholds there was also no density and no marker, so the whole
/// card was a title, a subtitle and a decorative bar carrying three invented
/// numbers.
enum MarketMapRail {

    /// An axis, low end to high end.
    struct Bounds: Equatable {
        let min: Double
        let max: Double
    }

    /// The rail for a totals map.
    ///
    /// Three cases, in strict priority order:
    ///
    /// 1. **A market quoted lines.** They are the data and they alone set the
    ///    rail, padded as before. Unchanged by #3503 on purpose — a fallback
    ///    that starts overriding real values is a worse bug than the one being
    ///    fixed.
    /// 2. **No lines, but the sport has a declared span.** Use it, widened to
    ///    contain any marker we are about to draw. A marker off the end of its
    ///    own rail is worse than a wide rail.
    /// 3. **No lines and no declared span** (an undeclared sport — see
    ///    ``SportVocab/totalRange``). Build the rail around the only numbers
    ///    anybody actually quoted, which are the markers. Nothing here is
    ///    invented.
    ///
    /// - Parameters:
    ///   - thresholds: every full-match line that parsed, in the sport's unit.
    ///   - markerValues: every value the card will plot as a marker.
    ///   - declared: the sport's own span, nil where we have none.
    ///   - pad: breathing room around real lines. Only case 1 uses it.
    static func totalBounds(
        thresholds: [Double],
        markerValues: [Double],
        declared: ClosedRange<Int>?,
        pad: Double
    ) -> Bounds {
        // 1 — real lines win outright.
        if let lo = thresholds.min(), let hi = thresholds.max() {
            // A total cannot be negative; the floor predates #3503.
            return Bounds(min: Swift.max(0, lo - pad), max: hi + pad)
        }

        let declaredBounds = declared.map {
            Bounds(min: Double($0.lowerBound), max: Double($0.upperBound))
        }

        guard let lo = markerValues.min(), let hi = markerValues.max() else {
            // Nothing at all. `totalMapDrawsNothing` is true here, so a caller
            // that honours it never reaches this line. One that does not gets
            // the sport's own span, or a visibly broken `0 … 1` rail rather
            // than a plausible one: a wrong number that looks sourced is the
            // whole defect this file exists to stop, and loud beats silent.
            return declaredBounds ?? Bounds(min: 0, max: 1)
        }

        // 2 — the sport's span, never clipping a marker off the end.
        if let declaredBounds {
            return Bounds(
                min: Swift.max(0, Swift.min(declaredBounds.min, lo)),
                max: Swift.max(declaredBounds.max, hi)
            )
        }

        // 3 — undeclared: the markers are the only scale in evidence.
        let spread = Swift.max(hi - lo, Swift.max(1, hi * 0.25))
        return Bounds(min: Swift.max(0, lo - spread / 2), max: hi + spread / 2)
    }

    /// The rail for a MARGIN map.
    ///
    /// #3533. The margin rail was one inline expression that always widened to
    /// the sport's own ± span:
    ///
    /// ```swift
    /// let rangeMin = min((allMargins.min() ?? Double(-maxMargin)) - 3, Double(-maxMargin))
    /// ```
    ///
    /// which is right for every map drawn in the sport's unit and wrong for the
    /// one that is not. A tennis SET margin map — rungs at ±1.5 and ±2.5 — laid
    /// on tennis's ±6 **games** span puts a two-set handicap a quarter of the
    /// way along a rail that does not measure sets, next to axis labels reading
    /// "by 6+". `declared` is nil there (see
    /// ``SportVocab/marginRange(quotedBy:)``) and the rungs set their own scale.
    ///
    /// - Parameters:
    ///   - margins: every signed rung the map will draw.
    ///   - declared: the sport's ± span, nil where this map is not in its unit.
    ///   - pad: breathing room beyond the outermost rung. Declared case only —
    ///     three points either side of an NFL ladder is room, three SETS either
    ///     side of a set handicap is a rail of empty space.
    static func marginBounds(margins: [Double], declared: Int?, pad: Double) -> Bounds {
        if let declared {
            // Verbatim the pre-#3533 arithmetic, so no map drawn in its own
            // sport's unit moves by a pixel on this change.
            let span = Double(declared)
            return Bounds(
                min: Swift.min((margins.min() ?? -span) - pad, -span),
                max: Swift.max((margins.max() ?? span) + pad, span)
            )
        }
        // Undeclared: the rungs are the only scale in evidence, and a margin
        // rail is symmetric about zero because the two sides of a match are.
        // Rounded UP to a whole unit past the outermost rung, so a ±1.5 set
        // handicap gets a ±2 rail whose end labels ("by 2+") are true, rather
        // than a rung sitting exactly on the end of its own axis.
        guard let widest = margins.map(abs).max(), widest > 0 else {
            return Bounds(min: -1, max: 1)
        }
        let half = (widest + 0.5).rounded(.up)
        return Bounds(min: -half, max: half)
    }

    /// The magnitude each END of a margin axis names — its OWN outer bound.
    ///
    /// #3642. `marginBounds`' declared branch is asymmetric by construction:
    /// `min` is driven by the away rungs and `max` by the home rungs, and the
    /// two sides of a book are not quoted to the same depth. Both call sites in
    /// `MarketMapView` nonetheless derived ONE `axisEnd` from `rangeMax` and
    /// printed it on both ends, so the left label named a bound the rail does
    /// not have.
    ///
    /// THE PHOTOGRAPH. Event 14780138 (Patriots at Seahawks, NFL, `scheduled`),
    /// iPad Pro 11-inch simulator against production, 2026-09-06 —
    /// `artifacts-native-042/ipad-nfl-14780138-top.png`. The axis read
    /// **`NE by 23.5+ · Tie · SEA by 23.5+`**, a symmetric claim, over a rail
    /// whose "Tie" sat at 43% of its width.
    ///
    /// THE MECHANISM, from the event's own `/api/events/14780138/game-markets`:
    /// 31 spread rows, Seattle quoted out to `20.5` and New England only to
    /// `15.0`. With football's `declared` span of 18 and `pad` 3 that is
    /// `min(-15.0 - 3, -18) = -18.0` and `max(20.5 + 3, 18) = 23.5`. The right
    /// label was right; the left overstated New England's end of the rail by
    /// 5.5 points. Zero therefore falls at `18 / 41.5 = 43.4%`, which is where
    /// the word "Tie" was photographed, and the PROJECTION marker (`SEA +1.0`)
    /// at `19 / 41.5 = 45.8%` — 395.7 px along a rail measured at x 61–792,
    /// against 395.5 px measured off the PNG.
    ///
    /// Why it survived #3566, which rewrote this very axis row. Two reasons,
    /// and the second is the instructive one:
    ///
    /// 1. The label measurement behind ``endLabelBandPercent`` was taken off a
    ///    SYMMETRIC card — `artifacts-native-038/nfl-14632820-s900.png`, whose
    ///    axis reads `SF by 18+ … LAR by 18+` because that rail is `[-18, 18]`.
    ///    On a symmetric rail one shared label is indistinguishable from two
    ///    correct ones. That measurement is unaffected by this change.
    /// 2. ``midAxisLabel``'s own documentation already records the asymmetry, in
    ///    this same file: *"full game, margins `[-15.0, 20.5]` → rail
    ///    `[-18.0, 23.5]` → zero at 43.4%"*. The rail was measured, the number
    ///    was written down, and the axis went on printing `23.5` at both ends
    ///    regardless — because #3566 was looking at where the MIDDLE label goes
    ///    and the end labels were not the subject. A recorded measurement is not
    ///    a checked one.
    ///
    /// Returned as magnitudes because that is what the labels print: the axis
    /// says "NE by 18+", never "NE by -18+" — the side already carries the sign.
    static func marginAxisEnds(_ bounds: Bounds) -> (left: Double, right: Double) {
        (left: abs(bounds.min), right: abs(bounds.max))
    }

    /// True when a totals map would draw no ladder, no density and no marker —
    /// a purple bar with an axis under it and nothing on it.
    ///
    /// This mirrors, condition for condition, the marker block it guards. The
    /// margin map has had this guard since ux/1034 B5 (`marginMapIsEmptyChrome`);
    /// the totals map never got one, which is why #3410's class — chrome drawn
    /// over no data — survived on this widget.
    ///
    /// 🔴 **`lineMarker` IS THE VALUE THE TILE WILL DRAW, NOT `current_odds`'
    /// LINE, AND #6290 IS WHY THE DISTINCTION IS NOW LOAD-BEARING.** The
    /// parameter was called `overUnder` and the mirror held by a coincidence the
    /// doc stated outright — *"with no thresholds parsed, the card's over/under
    /// line is exactly `overUnder`"*. Since ``pregameLine(isLive:opening:current:)``
    /// a live card with no served opening draws no line tile at all, so a
    /// predicate reading the raw `overUnder` would judge such a card non-empty on
    /// a marker it then declines to draw — #3503's empty chrome by exactly the
    /// route this function's own comment warns about one caller up. The call site
    /// passes the resolved value through the same helper the marker block uses.
    static func totalMapDrawsNothing(
        hasThresholds: Bool,
        lineMarker: Double?,
        isLive: Bool,
        isDone: Bool,
        hasScoreboardTotal: Bool,
        hasProjectedTotal: Bool
    ) -> Bool {
        if hasThresholds { return false }                      // ladder + density
        if lineMarker != nil { return false }                  // PRE-GAME / PROJECTION
        if isDone, hasScoreboardTotal { return false }         // FINAL
        if isLive, hasScoreboardTotal, hasProjectedTotal { return false }  // ACTUAL + PROJECTED
        return true
    }

    // MARK: - The heights a totals rail draws

    /// The fourteen bar heights a totals rail draws, from the lines the event
    /// served.
    ///
    /// Moved here from `MarketMapView` by #4692, body unchanged. It lived as a
    /// `private func` on the view, which meant the rule below it — *is the shape
    /// on this rail data?* — could not see its output and had to restate its
    /// exits from the outside, off the thresholds. That restatement is the whole
    /// defect #4692 is filed on, and a `private` builder is what forced it: the
    /// mirror could not be tested against the thing it mirrored, so it agreed
    /// with it on the two cases it was written from and disagreed on a third.
    /// One file, one arithmetic, and the guard can now run the real path —
    /// served prices in, heights out, rule on the heights.
    ///
    /// Two flat exits, both returning `Array(repeating: 8, count: segments)`:
    /// fewer than two lines, and no pair of lines separated by a positive gap
    /// (`rawPdf` skips every `dt <= 0`). Neither can produce the all-zero array
    /// that a ladder quoted at one price does, which is why reading heights sees
    /// a case that mirroring the exits cannot.
    static func densityFromThresholds(
        _ thresholds: [(threshold: Double, overProb: Double)],
        rangeMin: Double, rangeMax: Double, segments: Int = 14
    ) -> [Double] {
        if thresholds.count < 2 { return Array(repeating: 8, count: segments) }
        let sorted = thresholds.sorted(by: { $0.threshold < $1.threshold })
        var rawPdf: [(mid: Double, density: Double)] = []
        for i in 0..<(sorted.count - 1) {
            let dt = sorted[i + 1].threshold - sorted[i].threshold
            guard dt > 0 else { continue }
            let dp = sorted[i].overProb - sorted[i + 1].overProb
            rawPdf.append((mid: (sorted[i].threshold + sorted[i + 1].threshold) / 2, density: max(0, dp / dt)))
        }
        if rawPdf.isEmpty { return Array(repeating: 8, count: segments) }
        let step = (rangeMax - rangeMin) / Double(segments)
        var density = Array(repeating: 0.0, count: segments)
        for i in 0..<segments {
            let x = rangeMin + (Double(i) + 0.5) * step
            if rawPdf.count == 1 { density[i] = rawPdf[0].density }
            else if x <= rawPdf[0].mid { density[i] = rawPdf[0].density * max(0, 1 - (rawPdf[0].mid - x) / (step * 3)) }
            else if x >= rawPdf.last!.mid { density[i] = rawPdf.last!.density * max(0, 1 - (x - rawPdf.last!.mid) / (step * 3)) }
            else {
                for j in 0..<(rawPdf.count - 1) {
                    if x >= rawPdf[j].mid && x <= rawPdf[j + 1].mid {
                        let t = (x - rawPdf[j].mid) / (rawPdf[j + 1].mid - rawPdf[j].mid)
                        density[i] = rawPdf[j].density * (1 - t) + rawPdf[j + 1].density * t
                        break
                    }
                }
            }
        }
        let smoothed = density.enumerated().map { (i, _) in
            let prev = i > 0 ? density[i - 1] : density[i]
            let next = i < density.count - 1 ? density[i + 1] : density[i]
            return (prev + density[i] * 2 + next) / 4
        }
        let peak = max(smoothed.max() ?? 0.001, 0.001)
        return smoothed.map { ($0 / peak) * 96 }
    }

    // MARK: - Whether a totals card has a distribution to show

    /// True when a totals rail has a real distribution under it.
    ///
    /// #3576. `totalMapDrawsNothing` asks whether the card is worth drawing at
    /// all; this asks the next question down, which nobody was asking: the card
    /// is worth drawing, but is the SHAPE on it data?
    ///
    /// THE PHOTOGRAPH. Event 15292756 (Detroit Lions @ Indianapolis Colts, NFL,
    /// `completed`, DET 25 – IND 16), iPhone 17 simulator against production,
    /// 2026-09-06 — `artifacts-native-038/AFTER-nfl-settled-15292756-s600.png`.
    /// A card headed "Points map / **Final points distribution**", a `FINAL 41
    /// points` tile, an axis `28 · 45 · 62+`, and between them a uniform
    /// pale-purple bar. `GET /api/events/15292756/game-markets` returns **0
    /// totals rows and 0 spreads** — re-measured 2026-09-06, still 0 — so there
    /// is no distribution, and the three facts the card does hold (the final,
    /// the sport's range, and that nobody quoted a line) are all true and none
    /// of them is a distribution.
    ///
    /// Not a reason to hide the card (#2086 — declare, don't delete): the card
    /// keeps its FINAL tile and its correctly-labelled axis, and only stops
    /// claiming a shape it does not have.
    ///
    /// **#4692 — it reads the heights the rail is about to draw.** Until then
    /// this asked the served THRESHOLDS whether any two were distinct, and
    /// mirrored ``densityFromThresholds``' two flat exits condition for
    /// condition, because those exits were early returns in a different file
    /// that it could not see. That reason is gone — the builder is now the
    /// function above this one — and the mirror was wrong in a way no
    /// threshold can express: distinct lines all quoted at the SAME PRICE
    /// difference to fourteen zeros, so the rule said "distribution" over a
    /// rail with nothing on it.
    ///
    /// THE SECOND PHOTOGRAPH, `artifacts-native-093/before-4692-mlb-15308052-s1000.png`.
    /// Event 15308052 (Reds 1 – Dodgers 14, MLB, `completed`), iPhone 17
    /// simulator against production, 2026-09-10 — four map cards in one column,
    /// the two MARGIN cards reading their drawn heights and getting it right
    /// (the half card correctly withholds the word), the two TOTALS cards
    /// printing "Final runs distribution" and "Half runs distribution" over a
    /// uniform pale block. Eleven lines, 2.5 through 12.5, **every one served at
    /// `over_probability = 0.99`** — the Dodgers won by thirteen, so every line
    /// resolved to the same certainty, every `dp` is 0, and the builder returns
    /// fourteen zeros. Same page, same reader, same second, two answers.
    ///
    /// A settled game does NOT collapse like that by construction, which is why
    /// this is a rule and not a status check. Census of production 2026-09-10,
    /// a random 60 of the 500 events completed in the last five days, through
    /// `GET /api/events/{id}/game-markets` and then through
    /// `extractTotalThresholds`' own filter — only outcomes NAMED "over" parse,
    /// so a feed row count is not a line count: **34 draw two or more lines, 25
    /// of them keep their word**, their lines straddling the final so the prices
    /// step from ~0.99 below it to ~0.01 above. The **9** that lose it are the
    /// blowouts, where every line landed on one side.
    ///
    /// One expression covers the builder's flat exits too, with no `count`
    /// guard in front of it: both exits return `Array(repeating: 8, count: 14)`,
    /// and a uniform non-zero array is exactly what reading heights refuses.
    ///
    /// - Parameter density: the array ``densityFromThresholds`` just returned —
    ///   the heights that will actually be drawn, post-normalisation.
    static func totalRailHasDistribution(density: [Double]) -> Bool {
        densityVaries(density)
    }

    /// The subtitle a FULL-GAME totals map may print.
    ///
    /// #3576. Three states, and only the third of them is new:
    ///
    /// 1. **Not settled** — "Projected total <unit>". It promises a projected
    ///    total and delivers one (the PROJECTION marker, drawn off a quoted
    ///    over/under line, not off the density). Unchanged, deliberately: the
    ///    word this issue is about is "distribution", and this string does not
    ///    contain it.
    /// 2. **Settled, with a distribution** — "Final <unit> distribution".
    ///    Unchanged: the card means it.
    /// 3. **Settled, with none** — "Final <unit>". Exactly what the card shows:
    ///    a final, on a rail with no shape on it.
    ///
    /// #10272 — and state 1 splits the way #10149 split the margin map's. On
    /// `15319530` (Orioles @ Yankees, hero **Canceled**) this card sat between
    /// "Last quoted margin" and "Last quoted scoring" reading **Projected total
    /// runs** over a game that will never be played. Not settled now offers a
    /// forecast only where #4018's gate says a final can still arrive, and
    /// otherwise "Last quoted total <unit>" —
    /// ``fullMarginSubtitle(isDone:canStillBeGraded:hasDistribution:)``'s order
    /// and word. It fits wherever that card's "Last quoted margin distribution"
    /// already does: same `mapCard` subtitle slot, a shorter string.
    static func fullTotalSubtitle(
        isDone: Bool, hasDistribution: Bool, unit: String, canStillBeGraded: Bool = true
    ) -> String {
        guard isDone else {
            return canStillBeGraded ? "Projected total \(unit)" : "Last quoted total \(unit)"
        }
        return hasDistribution ? "Final \(unit) distribution" : "Final \(unit)"
    }

    /// The subtitle a HALF totals map may print — the same rule in the half
    /// card's own words.
    ///
    /// #3576 covers this card too because it is the same sentence over the same
    /// flat array: `halfTotalCard` calls the same ``densityFromThresholds``
    /// and hard-codes "Half <unit> distribution" regardless of what came back.
    /// One rule, one implementation — #3554's lesson was three copies of a
    /// prefix-stripping rule drifting apart, and a second copy of this one would
    /// start the same way.
    static func halfTotalSubtitle(hasDistribution: Bool, unit: String) -> String {
        hasDistribution ? "Half \(unit) distribution" : "Half \(unit)"
    }

    // MARK: - Who says we do not hold the played count (#4982)

    /// The footnote `MarketMapView` prints under its maps, or nil.
    ///
    /// #4982 / #4969 — lifted out of the view for the reason every other rule in
    /// this file was: the thing worth asserting is a SENTENCE COUNT ACROSS TWO
    /// CARDS, and a rule that can only be reached by rasterising a view cannot be
    /// asserted at all. `PlayedCountAbsenceArbitrationTests` reads this function
    /// and `ScoreDifferentialChartView.statesPlayedCountAbsence` together, which
    /// is the only place the page-level guard ("at most one of the two reaches
    /// the screen") can actually be stated.
    ///
    /// The three older gates are unchanged and are still in their original order:
    ///
    /// * **#3465** — owed only once the match is under way, and TENSED by the
    ///   same `isDone` flag that decides it is owed at all.
    /// * **#3509 / #3533** — owed only where a map ON SCREEN actually withheld
    ///   its scoreboard tile AND the sentence describes that map's own unit; the
    ///   caller computes that from the same selectors its maps draw behind.
    /// * **#3503** — the caller gates the footnote with `showsAnyMap`, so a
    ///   pointer never outlives the thing it points at.
    ///
    /// `statedAbove` is the new one, and it is FIRST because it is the only gate
    /// that is about the page rather than about this card: however well this
    /// card has earned its sentence, the reader does not want it twice.
    static func mapUnitMismatchNote(
        vocab: SportVocab,
        statedAbove: Bool,
        isLive: Bool,
        isDone: Bool,
        mapWithheldATile: Bool
    ) -> String? {
        guard !statedAbove else { return nil }
        guard isLive || isDone else { return nil }
        guard mapWithheldATile else { return nil }
        return vocab.unitMismatchNote(settled: isDone)
    }

    // MARK: - The tense the scoring-spectrum card may print

    /// Which tense EVERY string on the scoring-spectrum card is in.
    ///
    /// #3930, and it exists because this card has now been given the same third
    /// state twice, by two fixes, fifteen minutes apart, in two of its three
    /// strings — and they disagreed on screen:
    ///
    /// ```
    /// Projected scoring            <- #3905 gave the headings two states
    /// Projected combined scoring
    ///    3.5+   LAST QUOTE   0%    <- #3929 gave the rungs three
    /// ```
    ///
    /// One card, two tenses, on a match that had been over for hours. Neither
    /// fix was wrong; the card simply had no single place to answer "what tense
    /// am I in?", so the answer was written down three times and the third
    /// rewrite only reached one of them.
    ///
    /// 🔴 **THE TWO FACTS ARE NOT ONE FACT, AND THAT IS THE WHOLE REASON THERE
    /// ARE THREE CASES.** "The event is over" and "this card has a final to
    /// grade against" come apart on any sport whose scoreboard does not count
    /// the widget's unit — tennis reports SETS, so `scoreboardCountsTheUnit` is
    /// false, `actualTotal` is nil, and a `completed` match lands in the middle
    /// case. #3905's doc comment reasoned its way to exactly this and then had
    /// only two cases to put the answer in, which is why it chose the safer
    /// wrong one: heading a settled tennis card "Projected" is a smaller lie
    /// than heading it "Final" over five ungraded rungs.
    ///
    /// - Parameters:
    ///   - finalTotal: the value the rungs are graded against, or nil for none.
    ///   - isSettled: whether the event is over.
    enum SpectrumTense {
        /// Not over. A forecast, and it says so.
        case projected
        /// Over, but this card cannot grade — the prices are frozen last quotes
        /// and there is no final in this unit to state.
        case settled
        /// Over, with a final to grade every rung against.
        case graded

        static func of(finalTotal: Int?, isSettled: Bool) -> SpectrumTense {
            if finalTotal != nil { return .graded }
            return isSettled ? .settled : .projected
        }
    }

    /// The section heading `TotalPointsSpectrumView` may print.
    ///
    /// #3905, and the same sentence-level rule as ``fullTotalSubtitle`` one card
    /// lower on the same page. On event 15306209 (`Reds 3 — Dodgers 6`,
    /// `completed`) the map above read "**Final** runs distribution" — #3763's
    /// doing — while this card, over the same nine runs of the same finished
    /// game, still read "**Projected** scoring" above a value tile saying
    /// `Final total runs / 9` and a ladder grading `7.5+ HIT`. One screen, the
    /// same settled quantity, called "Final" three times and "Projected" twice.
    ///
    /// 🔴 **THE PARAMETER IS THE FINAL ITSELF, NOT `isDone`, AND THAT IS THE
    /// WHOLE FIX.** Every other subtitle on this page keys on `isDone` and is
    /// right to; this one cannot, because "the event is over" and "this card has
    /// a final to grade against" are different facts here. `actualTotal` is nil
    /// on a settled game whose scoreboard does not count the widget's unit —
    /// tennis reports SETS, so `SportVocab.scoreboardCountsTheUnit` is false and
    /// the card has no combined-games total to state. `TotalPointsSpectrumView`
    /// already branches on exactly that: with no final, no total is stated
    /// and every rung falls to the `PRE-GAME … 42%` arm of `ladderRow`.
    ///
    /// **Measured on production 2026-09-08, so this is a live card and not a
    /// hypothetical:** event **15305795** (`Zverev def. Darderi`, `completed`)
    /// serves **5** `game_total` thresholds, which is `ladderRowLimit` — enough
    /// that `fullView` draws, with all five rungs captioned `PRE-GAME`. An
    /// `isDone` gate would have headed that card "Final scoring" over five
    /// PRE-GAME rungs: #3905's own defect, re-created by its fix, on a sport it
    /// never looked at. Two more the same night (15305796, 15305728) render the
    /// full card from 3 and 2 rungs, because the minimal card is pre-game-only.
    ///
    /// Passing the final that the rungs are graded with means the heading and
    /// the verdicts beneath it read off ONE value and cannot disagree — the
    /// invariant `TotalPointsSpectrumTenseTests` exists to hold.
    ///
    /// 🟠 **#3930 GAVE THIS ITS THIRD STATE, AND CHOSE THE WORD DELIBERATELY.**
    /// Everything above still holds — `finalTotal` still decides "Final", and a
    /// settled tennis card still must not say it. What changed is that the
    /// remaining case stopped being called "Projected" on a match that had been
    /// over for hours. The word is `SettledQuote`'s own: this same screen prints
    /// ``SettledQuote/sectionNote`` ("**settled** — any percentage is a last
    /// quote") two inches lower, so "Settled scoring" joins the vocabulary the
    /// page already speaks instead of opening a second one (#1650) — the same
    /// reasoning, and the same source string, that ``spectrumRungCaption``
    /// used for `LAST QUOTE`.
    ///
    /// The rejected alternative was a bare "Scoring" — drop the adjective
    /// rather than pick one, on the argument that the rungs now carry the tense
    /// per-row and a heading cannot then be wrong. It loses because the three
    /// headings would read "Projected scoring" / "Scoring" / "Final scoring",
    /// and the bare one does not read as deliberate restraint; it reads as a
    /// string that failed to load. Alex's standing ruling is *settled means
    /// settled* — one settled language across the app — and a card that goes
    /// quiet about its tense is not speaking it.
    ///
    /// - Parameters:
    ///   - finalTotal: what ``totalLadderResult(threshold:finalTotal:)`` is
    ///     being handed for this card's rungs — `nil` when there is none.
    ///   - isSettled: whether the event is over, the card's own lifecycle
    ///     predicate. Only consulted when there is no final.
    ///   - canStillBeGraded: #4018's gate (`EventState.canStillBeGraded`), the
    ///     one ``fullMarginSubtitle(isDone:canStillBeGraded:hasDistribution:)``
    ///     reads one card higher. See ``spectrumHeadingTense``.
    static func spectrumSectionTitle(
        finalTotal: Int?, isSettled: Bool, canStillBeGraded: Bool = true
    ) -> String {
        "\(spectrumHeadingTense(finalTotal: finalTotal, isSettled: isSettled, canStillBeGraded: canStillBeGraded)) scoring"
    }

    /// The one word both of the card's headings open with.
    ///
    /// #10272 — #10149, one card lower. On `15319530` (Orioles @ Yankees,
    /// `status=suspended`, hero **Canceled**) #10149 made the margin map read
    /// **Last quoted margin**, and the scoring card under it still read
    /// **Projected scoring** over **Projected combined runs**. ``SpectrumTense``
    /// has no state for "not over and never will be": a canceled game has no
    /// final and is not settled, so it fell to `.projected`.
    ///
    /// The fix is the margin map's order, not a fourth ``SpectrumTense`` case:
    /// the rung captions already read #4018's gate on their own
    /// (``spectrumRowCaption(finalTotal:isSettled:canStillBeGraded:hasStarted:rungResult:)``),
    /// so only the two headings were missing it. A final or a settled event
    /// keeps its word; a forecast is offered only where a final can still
    /// arrive; otherwise "Last quoted" — the margin map's word and
    /// ``EventState``'s "last quoted chance". Both headings read this one
    /// function, so they cannot drift apart in tense
    /// (`testTheCardsTwoHeadingsAreNeverInDifferentTenses`).
    static func spectrumHeadingTense(
        finalTotal: Int?, isSettled: Bool, canStillBeGraded: Bool
    ) -> String {
        switch SpectrumTense.of(finalTotal: finalTotal, isSettled: isSettled) {
        case .graded: return "Final"
        case .settled: return "Settled"
        case .projected: return canStillBeGraded ? "Projected" : "Last quoted"
        }
    }

    /// The heading over the scoring spectrum's threshold ladder.
    ///
    /// #3905. The second of the card's two hard-coded strings, under the same
    /// rule and the same parameter as ``spectrumSectionTitle(finalTotal:isSettled:)`` —
    /// "Projected combined runs" sat directly over `7.5+ HIT / 9.5+ MISS`.
    ///
    /// `unit` is the widget's own, read from the markets rather than the sport
    /// (#3509), so this says "combined runs" on baseball and "combined scoring"
    /// where neither the markets nor the sport declare a unit.
    ///
    /// #3930 moved it to three states with its sibling above and for the same
    /// reasons — the two headings are one sentence in two sizes and have never
    /// been allowed to differ in tense
    /// (`testTheCardsTwoHeadingsAreNeverInDifferentTenses`).
    ///
    /// #10272 gave it #4018's gate with its sibling, through the same
    /// ``spectrumHeadingTense``.
    ///
    /// #9483 — a graded heading states the final once, compactly:
    /// `Final combined runs · 7`. It replaces the card's 28 pt "Final total
    /// runs / 7" tile, which restated the hero's score in the largest type on
    /// the card. The number is `finalTotal` itself — the value every rung below
    /// is graded with — so it appears exactly when the heading says "Final",
    /// a final of `0` is stated as `0`, and a card with no final in its unit
    /// (tennis, a missing score) states none.
    static func spectrumLadderTitle(
        finalTotal: Int?, unit: String, isSettled: Bool, canStillBeGraded: Bool = true
    ) -> String {
        let title = "\(spectrumHeadingTense(finalTotal: finalTotal, isSettled: isSettled, canStillBeGraded: canStillBeGraded)) combined \(unit)"
        guard let finalTotal else { return title }
        return "\(title) · \(finalTotal)"
    }

    // MARK: - Reading a totals ladder once the game is over

    /// What a totals line DID, once there is a final to grade it against.
    ///
    /// #3823. `push` is unreachable on today's data and is here anyway, because
    /// the alternative is a rule that is silently wrong the first day it is not.
    /// **Measured 2026-09-07:** of the **95,821** `Over N` legs production serves
    /// on `quantity` markets, **95,821 are half-lines** — not one integer line,
    /// so no served row can land exactly on its own threshold. On a half-line
    /// `>` and `>=` agree, which is precisely why the wrong one survives
    /// unnoticed: `TotalPointsSpectrumView:358` grades with `>=` and would call
    /// a push a HIT the day an integer line arrives.
    ///
    /// 🟠 **SHARED WITH THE MARGIN LADDER SINCE #3852, so the `Total` in these
    /// three names is now a historical prefix rather than a scope.** A margin
    /// card feeds one side's own positive cover lines and the margin that side
    /// won by (``sideFinalMargin(gameMargin:isHome:)``) — the same monotone
    /// ladder in a different unit. The names were left alone deliberately:
    /// renaming the type without renaming the two functions buys nothing, and
    /// renaming all three is a cosmetic diff across shipped #3823 code. Read
    /// `finalTotal` as "the value this ladder is graded against".
    enum TotalLadderResult: Equatable {
        case over
        case under
        case push
    }

    static func totalLadderResult(threshold: Double, finalTotal: Int) -> TotalLadderResult {
        let final = Double(finalTotal)
        if final > threshold { return .over }
        if final < threshold { return .under }
        return .push
    }

    /// What a totals rung has ALREADY decided, while the game is still being
    /// played — the mid-game half of ``totalLadderResult(threshold:finalTotal:)``.
    ///
    /// #4907. THE PHOTOGRAPH: Slavia Praha **1 – 1** RC Lens, `live`, 81',
    /// `artifacts-native-020/n101-ucl-15296765-props-retry.png`. Two goals had
    /// been scored and the Goals map offered `Over 0.5 — 96%` and
    /// `Over 1.5 — 82%`: a price on a thing that had already happened.
    ///
    /// 🔴 **ONLY `.over` IS DECIDABLE MID-GAME, WHICH IS WHY THIS RETURNS AN
    /// OPTIONAL AND ITS SETTLED SIBLING DOES NOT.** The score in every sport this
    /// ladder is drawn for is monotone non-decreasing, so a rung the game has
    /// cleared can never un-clear and `HIT` is safe to print with the game still
    /// running. The other two verdicts are NOT available: an uncleared rung can
    /// still be cleared, so `.under` would be a forecast wearing a verdict's
    /// clothes, and `.push` needs a total that has stopped moving. Those rungs
    /// keep their percentage, which is the correct thing for them to show. So a
    /// live ladder reads `HIT · HIT · 60% · 38%`, and the reader can see both what
    /// is already true and what is still open.
    ///
    /// 🔴 **`>` NOT `>=`, AND HERE IT IS LOAD-BEARING RATHER THAN ACADEMIC.** On
    /// the settled sibling the distinction is the documented-unreachable push
    /// (95,821 of 95,821 served legs are half-lines). Here `>=` would be wrong on
    /// *reachable* data even so: a game sitting exactly ON an integer line has not
    /// cleared it — `Over 7` at 7 goals is still open, because the eighth can
    /// arrive. Equality mid-game is not a push; it is an undecided rung.
    ///
    /// 🟠 **THE SUB-CONTEST GATE IS NOT DEFENSIVE — IT IS MEASURED REACHABLE.**
    /// ``matchScopeLadderIndices(marketNames:)`` is deliberately FAIL-OPEN: where
    /// every rung names a sub-contest, it keeps them all rather than empty the
    /// card. The comparator this function is handed is a WHOLE-CONTEST score, so
    /// on such a ladder it would grade `1st Half Total Points Over 24.5` against
    /// the full-game 31 and print `HIT` for a half that scored 10. Measured on
    /// production 2026-09-11 — events whose linked `O/U`/`total` markets are
    /// *entirely* sub-contest-scoped, by sport:
    ///
    /// ```
    /// tennis_other 173 · soccer_other 57 · tennis_atp 20 · tennis_wta 9
    /// soccer_italy_serie_a 7 · basketball_ncaab 7 · baseball_other 6
    /// americanfootball_other 4 · esports_other 4 · … (18 sports)
    /// ```
    ///
    /// The tennis rows are already stopped one gate earlier by
    /// ``SportVocab/scoreboardCountsTheUnit`` (that scoreboard counts SETS), but
    /// **~99 of them are not tennis** — soccer, basketball, baseball and NFL, all
    /// sports whose scoreboard counts exactly the unit these rungs are quoted in.
    /// Nothing else would stop them, so the gate lives inside this function rather
    /// than at its call sites: a caller cannot grade a rung without handing over
    /// the name that says whether it may.
    ///
    /// 🟠 **THE SETTLED SIBLING HAS THIS SAME HOLE AND IS NOT FIXED HERE.** Those
    /// same ~99 ladders mis-grade after the final too, by the identical route.
    /// That is a change to shipped, graded behaviour on a different trigger, and
    /// `totalLadderResult` is shared with the margin ladder, so the fix is not a
    /// one-liner in the same place. FILED as **#5251**, with the measurement above
    /// as its evidence, rather than folded in here.
    ///
    /// 🔴 **DO NOT REUSE THIS FOR THE MARGIN LADDER.** `totalLadderResult` is
    /// shared with it (#3852: a margin ladder is two totals ladders), and that
    /// sharing does NOT extend to this function, because the reduction it rests on
    /// breaks live: a margin is not monotone. A side leading by 10 has not cleared
    /// `+7.5` — the lead can shrink. `MarketMapView.marginLadder` therefore grades
    /// only on `settledMargin`, deliberately.
    ///
    /// - Parameters:
    ///   - threshold: the rung's line.
    ///   - scoreSoFar: the combined score right now, from the SAME
    ///     `scoreboardCounts`-gated pair the card's settled grade reads.
    ///   - marketName: the rung's own market name, for the gate above. A nil or
    ///     empty name is treated as whole-contest, matching
    ///     ``namesASubContestScope(_:)``'s own fail-open.
    /// - Returns: `.over` once the score has passed the line, `nil` while the rung
    ///   is still open — never `.under` or `.push`.
    static func liveTotalLadderResult(
        threshold: Double,
        scoreSoFar: Int,
        marketName: String?
    ) -> TotalLadderResult? {
        guard !namesASubContestScope(marketName) else { return nil }
        return Double(scoreSoFar) > threshold ? .over : nil
    }

    /// The combined score a card may hand to
    /// ``liveTotalLadderResult(threshold:scoreSoFar:marketName:)``, or nil if it
    /// may not grade live at all.
    ///
    /// #4907. Both ladder cards had written this guard out longhand, four lines
    /// each, which is the shape #3554 is filed on — one rule, two
    /// implementations, free to drift. It is one function because each clause is
    /// load-bearing and a card that quietly loses one is the bug arriving back:
    ///
    /// 🔴 **`isLive`, NOT "has a score".** A SUSPENDED game has a score too, and
    /// grading it is #4018's class — an abandoned match wearing verdicts for a
    /// result nobody will ever certify. #4907 is scoped to live games precisely
    /// because #4829/#4018 are the abandoned-game case and are a different
    /// trigger with a different answer. `EventState.canStillBeGraded` is NOT the
    /// predicate here: it is true for a scheduled game, which has no score to
    /// grade with.
    ///
    /// 🔴 **`scoreboardCountsTheUnit`.** The whole reason ``actualTotal``-style
    /// gates exist: a tennis scoreboard counts SETS, so its 1–1 must never be
    /// compared to a ladder quoted in GAMES. This is the same gate the settled
    /// path reads, deliberately, so the two cannot disagree about whether a card
    /// may grade at all — only about when.
    ///
    /// - Returns: `homeScore + awayScore` when every gate passes, else nil.
    static func liveGradableTotal(
        isLive: Bool,
        scoreboardCountsTheUnit: Bool,
        homeScore: Int?,
        awayScore: Int?
    ) -> Int? {
        guard isLive, scoreboardCountsTheUnit,
              let home = homeScore, let away = awayScore else { return nil }
        return home + away
    }

    /// The mark a graded row prints in the value column.
    ///
    /// Four characters or fewer so it fits cleanly inside the shared
    /// `"100%"` monospaced column (`MarketMapLadderLayout/valueColumnWidth`).
    /// `MarketMapLadderTests` measures that rather than trusting this sentence.
    static func totalLadderResultLabel(_ result: TotalLadderResult) -> String {
        switch result {
        case .over: return "✓"
        case .under: return "✗"
        case .push: return "TIE"
        }
    }

    static func totalLadderResultAccessibilityLabel(_ result: TotalLadderResult) -> String {
        switch result {
        case .over: return "happened"
        case .under: return "did not happen"
        case .push: return "exactly on the line"
        }
    }

    /// The number an **ungraded** totals rung prints — both ladders on the event
    /// page (the margin/goals map and the Projected scoring spectrum) read it.
    ///
    /// #9392. Both built it inline as `Int((p * 100).rounded())`, so a line the
    /// venue was still trading at **0.9955** printed **100%** under a hero that
    /// said **>99%** (`15317879`, Maldives @ Kyrgyz Republic, live, 2026-09-28).
    /// `formatProbability` is where the app keeps the `<1%` / `>99%` rule, and the
    /// margin card's own header already went through it; the rungs under that
    /// header never did. (#9483 later removed that header.)
    ///
    /// #10830 — `nil` is a rung with no price, and it prints the app's absent
    /// mark rather than a number: the half ladder's "All N lines" reaches every
    /// quoted line, priced or not, and a row that drew `0.5` for a missing
    /// price printed a 50% no venue quoted.
    static func rungPercentText(_ probability: Double?) -> String {
        formatProbabilityOrDash(probability)
    }

    /// The caption an **ungraded** rung prints, beside the percentage it is the
    /// tense of — the other half of ``totalLadderResultLabel(_:)`` above, which
    /// is what a rung says once it *can* be graded.
    ///
    /// #3925. THE PHOTOGRAPH: event 15305795 (`Darderi 0 — Zverev 3`,
    /// `completed`), `artifacts-native-061/BEFORE-3925-tennis-15305795-s900-master-02d9979b.png`.
    /// Five rungs of a finished match, every one of them captioned `PRE-GAME`
    /// over a settlement price:
    ///
    /// ```
    ///    3.5+   PRE-GAME   ▬▬▬▬▬▬▬▬   0%
    ///    8.5+   PRE-GAME   ▬▬▬▬▬▬▬▬   0%
    /// ```
    ///
    /// 🔴 **THIS IS #3850's DEFECT ON THE PATH #3850 COULD NOT REACH.** #3850
    /// removed that caption by *replacing* it with a HIT/MISS badge — which only
    /// happens where the card has a final to grade against. `finalTotal` is nil
    /// on a settled game whose scoreboard does not count the widget's unit
    /// (tennis reports SETS), so `result == nil`, the badge never renders, and
    /// the caption #3850 deleted is still on screen. The two facts this card
    /// needs are **different**: "the event is over" and "this card can grade" —
    /// which is why both are parameters and neither is inferred from the other.
    ///
    /// 🟠 **THE NUMBER IS NOT WRONG; ONLY THE WORD OVER IT IS.** Measured on
    /// that specimen: the `3.5` rung's `over_probability` is `0.001`, and the
    /// match went 3 sets, so `Over 3.5` is genuinely false and `0%` is the
    /// correct settled price. Nothing here touches the value — this names its
    /// tense honestly instead of asserting the opposite one.
    ///
    /// 🟢 **THE SETTLED WORDS ARE NOT INVENTED HERE.** They are
    /// ``SettledQuote/prefix``, the string this same event page already prints
    /// two inches lower in its Additional Markets block ("settled — any
    /// percentage is a last quote"), and which is held character-for-character
    /// against `frontend/lib/settledQuote.ts` by the jest parity test. Uppercased
    /// to match the register of the caption slot, exactly as `projectionBar`
    /// uppercases its own label — a NEW constant here would be a second
    /// settlement vocabulary on one screen, which is #1650.
    ///
    /// - Parameters:
    ///   - finalTotal: the value the rungs are graded against, or nil when this
    ///     card has none. Non-nil ⇒ nil caption: the verdict badge owns the row.
    ///   - isSettled: whether the event is over. Callers pass the card's OWN
    ///     lifecycle predicate rather than ``SettledQuote/isSettled(_:)``, so a
    ///     rung cannot say "last quote" on a status for which the same card
    ///     still draws its pre-game strip. Widening all of them together is a
    ///     separate change, not this one.
    ///
    /// 🟢 **#3930 ROUTED THIS THROUGH ``SpectrumTense`` WITHOUT CHANGING WHAT IT
    /// RETURNS.** This function was already the only one of the card's three
    /// strings that knew about all three states; the headings above have caught
    /// up, and the switch is now shared so a fourth state cannot reach one of
    /// them and miss the others — which is precisely how #3930 happened.
    static func spectrumRungCaption(finalTotal: Int?, isSettled: Bool) -> String? {
        switch SpectrumTense.of(finalTotal: finalTotal, isSettled: isSettled) {
        case .projected: return "PRE-GAME"
        case .settled: return SettledQuote.prefix.uppercased()
        case .graded: return nil
        }
    }

    /// The caption ONE ROW prints — ``spectrumRungCaption(finalTotal:isSettled:)``
    /// plus the two gates that used to sit inline in `TotalPointsSpectrumView`.
    ///
    /// #4907. The card-level function above cannot answer this on its own any
    /// more, and the reason is worth stating: it takes the CARD's `finalTotal`, so
    /// its answer is the same for every rung. That was sound while the only grade
    /// was the settled one — a final decides all the rungs at once, so "all
    /// captioned" and "none captioned" were the only reachable states. A live
    /// grade is per ROW: the cleared rungs are decided and the rest are still
    /// open. Feeding a row's own verdict in is what keeps `PRE-GAME` off a row
    /// that already says `HIT`, which is #3850's contradiction — a tense and a
    /// verdict in one row — arriving from the other direction.
    ///
    /// Lifted here rather than left as an `if` in the view for the reason the rest
    /// of this file exists: the view is SwiftUI and cannot be asserted without
    /// rasterising it, and this is now the third clause of a rule that has been
    /// wrong twice (#3850, #4018). `rungResult == nil` restates the contract the
    /// card-level function already documents — "non-nil finalTotal ⇒ nil caption:
    /// the verdict badge owns the row" — at the granularity the badge now has.
    ///
    /// 🟠 **THE `canStillBeGraded` CLAUSE IS #4018's, MOVED HERE VERBATIM IN
    /// MEANING.** No `PRE-GAME` chip on a game that can never be graded. Steering
    /// an abandoned game to `fullView` is what made it reachable: the ladder
    /// captions every rung from ``SpectrumTense``, which reads `isSettled` — "is
    /// it over?" — so a suspended match came out `.projected` and wore four
    /// `PRE-GAME` chips where the old layout wore one `PRE-GAME LINE`. Removing
    /// one falsehood must not quadruple its smaller sibling.
    ///
    /// The chip is suppressed rather than re-worded, and ``SpectrumTense`` is
    /// deliberately NOT given a fourth case for it. The `.settled` arm is the near
    /// miss — "over, but this card cannot grade" fits an abandoned game exactly —
    /// but the words it prints are "Settled scoring" / "SETTLED", and Alex's
    /// standing ruling is that settled means settled: a game with no result
    /// settled nothing. Naming that state is a copy decision, so the two remaining
    /// "Projected …" headings on that card (and the Runs map's identical subtitle)
    /// are ROUTED, not guessed:
    /// `alex-inbox/native-090b-2146PT-…-one-card-needs-your-call.md`.
    ///
    /// 🔴 **`.projected` IS "NO VERDICT YET", WHICH IS NOT THE SAME THING AS
    /// "NOT STARTED" — #7655.** ``SpectrumTense/of(finalTotal:isSettled:)`` reaches
    /// `.projected` whenever the event is not over and this card has no final, and
    /// a game in its third quarter satisfies both. So every rung of a LIVE ladder
    /// wore `PRE-GAME` over the price right now. THE PHOTOGRAPH: event 14780544
    /// (`Colts 13 at Chiefs 10`, `live`, 37:45 left), iPhone 17 at phone width,
    /// 2026-09-20 18:27 PT, `artifacts-native-020/n278-before-2150.png`:
    ///
    /// ```
    ///    27.5+   PRE-GAME   ███████████   99%
    ///    36.5+   PRE-GAME   █████████     82%
    ///    59.5+   PRE-GAME   █████         36%
    /// ```
    ///
    /// 23 points were already on the board, which is why `27.5+` priced at 99% —
    /// a number that exists BECAUSE the game is underway, captioned as if the game
    /// had not begun. Six minutes later the cleared rung read `HIT` (#4907) while
    /// the ones above it still said `PRE-GAME` at prices that had moved again: one
    /// row admitting the game is on, the rows beside it denying it.
    ///
    /// 🟠 **THE CAPTION IS DROPPED, NOT RE-WORDED, AND THAT IS THE WHOLE POINT.**
    /// #6290 is this same false tense over a **line**, and it had an honest
    /// substitute to swap in — `opening_odds.over_under`, a served pre-game number.
    /// There is no per-rung equivalent: #3925 measured and refused it (`movement`
    /// carries no capture timestamp, 28 of 566 openings were captured 52–172 min
    /// after first pitch, and 51.4% have none at all). So the repair cannot be
    /// "draw the right number", and the only alternative to dropping the word is
    /// inventing one for "this is the price now" — a second tense vocabulary on a
    /// screen Alex ruled must have exactly one (*settled means settled*, #3930,
    /// #1650). An uncaptioned row is a line, a bar and a percentage, which is what
    /// a graded row already looks like beside it.
    ///
    /// 🟢 **THIS GATE ALSO MAKES THE LADDER UNIFORM AGAIN.** With the caption
    /// column drawn only when there IS a caption, a mid-game ladder rendered its
    /// graded rows and its `PRE-GAME` rows at two different bar widths. Each
    /// lifecycle now captions all of its rungs the same way or none of them.
    ///
    /// - Parameters:
    ///   - finalTotal: the card's graded total, or nil. As above.
    ///   - isSettled: whether the event is over — the card's own predicate.
    ///   - canStillBeGraded: #4018's gate, above.
    ///   - hasStarted: whether first pitch/kickoff has passed — #7655's gate.
    ///     ``EventState/hasStarted(commenceTime:now:)``, which answers TRUE for a
    ///     nil commence time on purpose. That default points the right way here:
    ///     not knowing when a game begins is not a licence to call its prices
    ///     pre-game — and it costs nothing measurable: of the 9,465 events created
    ///     in the 14 days to 2026-09-21, **0** carry a null `commence_time`, across
    ///     every status, so the nil arm is a contract guard rather than a
    ///     population. Passed in rather than derived from `isSettled`, for the same
    ///     reason `canStillBeGraded` is — a status can lie about one and not the
    ///     other, and a `scheduled` row whose commence time has passed is exactly
    ///     the case where the status is the thing that is stale.
    ///   - rungResult: THIS row's verdict, settled or live. Non-nil ⇒ no caption.
    static func spectrumRowCaption(
        finalTotal: Int?,
        isSettled: Bool,
        canStillBeGraded: Bool,
        hasStarted: Bool,
        rungResult: TotalLadderResult?
    ) -> String? {
        guard rungResult == nil else { return nil }
        guard canStillBeGraded || isSettled else { return nil }
        // #7655. Only the `.projected` arm prints a tense that the clock can
        // falsify; `.settled` is a statement about a finished game and `.graded`
        // prints nothing. Asking the tense rather than re-testing `isSettled`
        // keeps this clause attached to the arm it is about, so a fourth case
        // cannot silently inherit it.
        if hasStarted, SpectrumTense.of(finalTotal: finalTotal, isSettled: isSettled) == .projected {
            return nil
        }
        return spectrumRungCaption(finalTotal: finalTotal, isSettled: isSettled)
    }

    /// Which slice of a settled game's totals ladder is worth printing.
    ///
    /// #3823. THE PHOTOGRAPH: event 15305475 (Minnesota 1 — Chicago WS 10,
    /// `completed`, **11 runs**), `artifacts-native-050/POSTDEPLOY-3763-mlb-15305475-s900.png`.
    /// The Runs map's ladder read
    ///
    /// ```
    /// Over 2.5   99%      Over 5.5   99%
    /// Over 3.5   99%      Over 6.5   99%
    /// Over 4.5   99%      Over 7.5   99%
    /// ```
    ///
    /// — six rows of the same number on a game that finished hours earlier.
    ///
    /// TWO FAULTS, AND THE SECOND IS THE ONE THAT SURVIVES FIXING THE FIRST.
    ///
    /// 1. The number is a *forecast* on a decided event. That is graded away by
    ///    ``totalLadderResult``.
    /// 2. **The window is wrong.** The card takes the LOWEST six lines, and on a
    ///    settled game the lowest lines are the least informative ones — every
    ///    line below the final resolved to the same certainty, so grading alone
    ///    would have traded six identical `99%`s for six identical `HIT`s. The
    ///    reader learns nothing either way.
    ///
    /// What a settled ladder is FOR is the step: the last line the game cleared
    /// and the first it did not. `/api/events/15305475/game-markets`, re-measured
    /// 2026-09-07, serves eleven lines `2.5 … 12.5` at `p = 0.99` up to `10.5`
    /// and `0.01` from `11.5`, so this returns `5 ..< 11` — `7.5 · 8.5 · 9.5 ·
    /// 10.5` HIT, `11.5 · 12.5` MISS. **The reader can read "11" off the step
    /// without the card printing a word**, and 11 is what the game scored.
    ///
    /// The window is CENTRED on the step and then slid back inside the array, so
    /// the two ends behave without a special case for either: a final that
    /// cleared every line shows the top `limit` rows (the lines it came closest
    /// to failing) and one that cleared none shows the bottom `limit`.
    ///
    /// 🔴 THIS IS NOT A HIDING RULE. The pre-game card shows six of eleven rows
    /// too — `prefix(6)` — so nothing here withholds anything a reader could see
    /// before. It moves the same six-row window to where the information is.
    ///
    /// - Parameters:
    ///   - sortedThresholds: the lines, ascending. `extractTotalThresholds` sorts
    ///     for its own reasons; this restates the requirement because the
    ///     `firstIndex` below is only a step-finder on a sorted array.
    ///   - finalTotal: the score this card is allowed to grade against — see the
    ///     `scoreboardCounts` gate at the call site.
    ///   - limit: how many rows the card draws.
    static func settledLadderWindow(
        sortedThresholds: [Double],
        finalTotal: Int,
        limit: Int
    ) -> Range<Int> {
        let count = sortedThresholds.count
        guard limit > 0 else { return 0 ..< 0 }
        guard count > limit else { return 0 ..< count }
        let firstMiss = sortedThresholds.firstIndex {
            totalLadderResult(threshold: $0, finalTotal: finalTotal) != .over
        } ?? count
        let ideal = firstMiss - limit / 2
        let start = Swift.max(0, Swift.min(count - limit, ideal))
        return start ..< (start + limit)
    }

    /// The window a totals ladder draws BEFORE there is a result: centred on the
    /// first line the market does not expect to be cleared.
    ///
    /// #7737 — THE SAME FAULT ``settledLadderWindow`` WAS BUILT FOR, ON THE ARM
    /// ABOVE IT. That function's doc states the argument in terms that never
    /// mentioned the final score:
    ///
    /// > The card takes the LOWEST six lines, and … the lowest lines are the
    /// > least informative ones
    ///
    /// which is as true at kickoff as it is at the whistle. #3823 fixed the
    /// window it was looking at and left its twin inside the `guard let` of
    /// ``totalLadderWindow(sortedThresholds:sortedOverProbabilities:settledTotal:limit:)``.
    /// Photographed on `origin/master` `e10feec93` (`artifacts-native-283/n283-event-mid.png`):
    /// a card headed `Projected total points` / `PROJECTION 46.5` drawing
    /// `Over 27.5 · 29.5 · 30.5 · 31.5 · 33.5 · 35.5` — six lines the market had
    /// all but priced out, none of them reaching the number printed above them.
    ///
    /// Where a settled ladder's step is the first line the FINAL did not clear,
    /// a pre-game ladder's is the first line the MARKET does not expect to be
    /// cleared. Measured on `/api/events/14780545/game-markets` 2026-09-21, 19
    /// rungs `27.5 … 69.5` crossing 0.5 at `47.5`, this returns `6 ..< 12` —
    /// `45.5 · 46.5 · 47.5 · 48.5 · 49.5 · 50.5`, straddling both the crossing
    /// and the 46.5 the card prints.
    ///
    /// 🔴 NOT A HIDING RULE, for the same reason the settled one is not: six of
    /// nineteen before and after. Only WHICH six moves.
    ///
    /// The centring and the clamp are ``settledLadderWindow``'s, deliberately
    /// character for character, so the two ends need no special case: a ladder
    /// the market expects to clear entirely shows the top `limit` rows, and one
    /// it expects to clear none of shows the bottom `limit` — the old behaviour,
    /// reached as a limit case rather than chosen as the default.
    ///
    /// - Parameters:
    ///   - sortedOverProbabilities: p(over) per rung, ASCENDING BY LINE and
    ///     aligned to the rungs one-for-one. `nil` where a rung carries no
    ///     price. Alignment is the whole contract — a probability array that
    ///     drifted out of step with the lines would centre the window on a rung
    ///     the reader never sees, which is #7533's fault class in a new place.
    ///     ``drawnFullTotalRungs`` builds it from the sort rather than beside it
    ///     so it cannot drift.
    ///   - limit: how many rows the card draws.
    static func pregameLadderWindow(
        sortedOverProbabilities: [Double?], limit: Int
    ) -> Range<Int> {
        let count = sortedOverProbabilities.count
        guard limit > 0 else { return 0 ..< 0 }
        guard count > limit else { return 0 ..< count }
        // No priced rung anywhere means no opinion to centre on, so the card
        // renders exactly as it did before this function existed. Stated as its
        // own arm because the `?? 1` below would otherwise read every unpriced
        // ladder as "the market expects all of it" and silently show the top six.
        guard sortedOverProbabilities.contains(where: { $0 != nil }) else {
            return 0 ..< limit
        }
        let firstUnlikely = sortedOverProbabilities.firstIndex {
            guard let p = $0 else { return false }
            return p < 0.5
        } ?? count
        let ideal = firstUnlikely - limit / 2
        let start = Swift.max(0, Swift.min(count - limit, ideal))
        return start ..< (start + limit)
    }

    /// The price a totals rung hands the WINDOW, and since #10830 the price its
    /// row draws too.
    ///
    /// #7737 — a ladder ROW used to fall back to `0.5` when a rung carried no
    /// price, because a bar had to be some length. #10830 retired that: an
    /// unpriced row draws an empty track and prints `—`
    /// (``rungPercentText(_:)``). The window never inherited the fallback: a fabricated `0.5` is not `< 0.5`, so it reads as "the market
    /// expects this line to clear", and — worse — it is non-nil, so an entirely
    /// unpriced ladder would slip past
    /// ``pregameLadderWindow(sortedOverProbabilities:limit:)``'s no-opinion arm
    /// and jump to the TOP six instead of rendering as it always has. Absent
    /// stays absent all the way to the window.
    ///
    /// Both cards call this rather than writing the coalesce out twice. They
    /// have to agree about which six rungs were drawn (#4782), and one
    /// expression copied into two files is the thing that drifts — it is the
    /// same argument `totalRungThreshold` exists for one section up.
    static func ladderWindowPrice(overProbability: Double?, probability: Double?) -> Double? {
        overProbability ?? probability
    }

    // MARK: - What the full-game totals map has ALREADY shown the reader (#4782)

    /// One rung of a full-game totals ladder: where it sits in the array it was
    /// read from, and the line it draws.
    ///
    /// The index is what lets a caller get back to the rung's own row — its
    /// price, its market name — after the selection below has sorted and
    /// windowed. Returning values alone would force every caller to re-find
    /// them by threshold, which is a second lookup to get wrong.
    struct TotalRung: Equatable {
        let index: Int
        let threshold: Double
    }

    /// How many rungs the FULL-GAME totals map draws.
    ///
    /// A constant rather than a literal because ``TotalPointsSpectrumView`` now
    /// has to ask what that map drew (#4782) and a second `6` written down
    /// beside this one is the whole failure this section exists to prevent.
    static let totalMapLadderLimit = 6

    /// How many rungs a HALF totals map draws before "All N lines" (#10830):
    /// a half card sits under the full map's tabs and stays the shorter card,
    /// the same three a margin card shows per side.
    static let halfMapLadderLimit = 3

    /// The line an outcome draws on a totals ladder, or `nil` where the row is
    /// not one of its rungs.
    ///
    /// This is `MarketMapView.extractTotalThresholds`' per-rung rule, lifted out
    /// unchanged so that the half maps, the full map and the Projected scoring
    /// card cannot disagree about which rows are rungs. Only outcomes NAMED
    /// "over" parse — an "Under" row prices the same line from the other side
    /// and would draw a second rung at the same threshold.
    static func totalRungThreshold(outcomeName: String, threshold: Double?) -> Double? {
        guard outcomeName.lowercased().contains("over") else { return nil }
        return threshold ?? numberAtEnd(of: outcomeName)
    }

    /// Every full-game Over rung, ascending by line.
    static func fullTotalRungs(
        outcomeNames: [String], thresholds: [Double?]
    ) -> [TotalRung] {
        outcomeNames.indices.compactMap { i in
            totalRungThreshold(
                outcomeName: outcomeNames[i],
                threshold: i < thresholds.count ? thresholds[i] : nil
            ).map { TotalRung(index: i, threshold: $0) }
        }
        .sorted { $0.threshold < $1.threshold }
    }

    /// The slice of an ascending ladder a card draws: the lines the market
    /// thinks the game is poised on before a result, and the lines the result
    /// actually decided after one.
    ///
    /// The `nil` arm is the expression that used to sit inline in
    /// `MarketMapView.totalMapCard`; naming it is what lets the Projected
    /// scoring card ask the same question without copying it.
    ///
    /// #7737 — that arm used to be `0 ..< limit`, the LOWEST `limit` lines, and
    /// ``pregameLadderWindow(sortedOverProbabilities:limit:)`` carries the
    /// argument for why it is not.
    static func totalLadderWindow(
        sortedThresholds: [Double],
        sortedOverProbabilities: [Double?],
        settledTotal: Int?,
        limit: Int
    ) -> Range<Int> {
        guard let settledTotal else {
            return pregameLadderWindow(
                sortedOverProbabilities: sortedOverProbabilities, limit: limit
            )
        }
        return settledLadderWindow(
            sortedThresholds: sortedThresholds, finalTotal: settledTotal, limit: limit
        )
    }

    /// The rungs the full-game totals map actually PRINTS.
    ///
    /// #4782 — the map card builds its ladder from this, and
    /// ``TotalPointsSpectrumView`` asks it what the reader has already been
    /// shown. One composition, called twice, so the two cards cannot come to
    /// different conclusions about the same page.
    /// - Parameter overProbabilities: p(over) in the OUTCOME array's own order,
    ///   the same indexing as `outcomeNames` and `thresholds`. It is re-ordered
    ///   THROUGH the sort below, via each rung's own `index`, rather than sorted
    ///   separately — #7737's window is meaningless if the prices it reads
    ///   belong to different lines than the ones it returns (#7533's fault
    ///   class: two slices of one payload sorted on two different orderings).
    ///   A short array yields `nil` for the rungs past its end.
    static func drawnFullTotalRungs(
        outcomeNames: [String],
        thresholds: [Double?],
        overProbabilities: [Double?],
        settledTotal: Int?,
        limit: Int
    ) -> [TotalRung] {
        let all = fullTotalRungs(outcomeNames: outcomeNames, thresholds: thresholds)
        let window = totalLadderWindow(
            sortedThresholds: all.map(\.threshold),
            sortedOverProbabilities: all.map {
                $0.index < overProbabilities.count ? overProbabilities[$0.index] : nil
            },
            settledTotal: settledTotal,
            limit: limit
        )
        return Array(all[window])
    }

    /// The final a full-game totals card may grade its own ladder against.
    ///
    /// Both cards on the page need this and they need the SAME answer, because
    /// it is what picks the settled ladder's window (#3823) — a card reading it
    /// differently would judge a different six rungs to have been drawn.
    ///
    /// `mapUnit == sportUnit` is the soccer-corners guard: a map whose rungs
    /// quote something the scoreboard does not count has a final and must not
    /// grade a single row with it.
    static func fullTotalSettledScore(
        isDone: Bool,
        scoreboardCountsTheSportUnit: Bool,
        mapUnit: String,
        sportUnit: String,
        homeScore: Int?,
        awayScore: Int?
    ) -> Int? {
        guard isDone, scoreboardCountsTheSportUnit, mapUnit == sportUnit,
              let home = homeScore, let away = awayScore else { return nil }
        return home + away
    }

    /// Has the totals map already printed every line this card was about to?
    ///
    /// #4782. A reader scrolling one event page met the same threshold and the
    /// same percentage twice, a screen-third apart, in two notations (`Over 5.5`
    /// and `5.5+`). The map card owns the distribution — projection, rail,
    /// ladder — so where it has already drawn every line the Projected scoring
    /// card would repeat, that card says nothing new and does not say it.
    ///
    /// 🔴 **EVERY line, not most of them.** Measured on production 2026-09-12
    /// over 162 pages that draw the scoring card: 133 also draw the map, and on
    /// **43** of those the scoring card holds a rung the map does not — the
    /// map's window is the six LOWEST lines while this card strides across the
    /// whole range, so an NCAAF page draws `44.5 / 47.5 / 50.5` here and nowhere
    /// else. Deferring on a partial overlap would delete those from the page.
    /// `testAPartialOverlapIsNotARestatement` is that measurement as a test.
    ///
    /// An empty `printing` is not a restatement: there is nothing to defer, and
    /// answering `true` (vacuously, as `allSatisfy` would) would withhold a card
    /// on the strength of it having had nothing to say.
    static func totalsAreRestated(printing: [Double], alreadyShown: [Double]) -> Bool {
        guard !printing.isEmpty, !alreadyShown.isEmpty else { return false }
        let shown = Set(alreadyShown)
        return printing.allSatisfy { shown.contains($0) }
    }

    /// Whether the Projected scoring card draws at all.
    ///
    /// #4782. It restates the map AND has nothing else to show: either it is in
    /// the minimal layout — one line and its clearing probability, which is the
    /// whole card — or its projection strip is absent, so dropping the restated
    /// rows would leave a heading over nothing. #4018 already ruled on that
    /// shape when it refused to blank `minimalView`'s contents in place.
    ///
    /// A card that restates the map but DOES have a strip keeps the strip: the
    /// pace narrative ("+8 projected", "Pace projects +3.2 vs pre-game
    /// expectation") is the one thing the map cannot say. Measured 2026-09-12,
    /// that is 71 of the 90 restating pages; the other 19 go.
    ///
    /// #9483 — a finished card no longer has a strip (its "Final total" tile
    /// restated the hero's score), so a finished card that restates the map
    /// goes too. One with a rung of its own keeps its ladder.
    static func spectrumDrawsNothingNew(
        printing: [Double],
        alreadyShown: [Double],
        isMinimalLayout: Bool,
        hasProjectionStrip: Bool
    ) -> Bool {
        totalsAreRestated(printing: printing, alreadyShown: alreadyShown)
            && (isMinimalLayout || !hasProjectionStrip)
    }

    /// The last number in a string — `"Over 21.5"` → `21.5`.
    ///
    /// Lifted from `MarketMapView.extractNumber` so ``totalRungThreshold(outcomeName:threshold:)``
    /// can be the one place a rung's line is parsed.
    private static func numberAtEnd(of text: String) -> Double? {
        let range = NSRange(text.startIndex..., in: text)
        guard let last = Self.trailingNumberRE.matches(in: text, range: range).last,
              let matched = Range(last.range(at: 1), in: text) else { return nil }
        return Double(text[matched])
    }

    /// Compiled once — every rung of every map on the page runs it, per redraw.
    private static let trailingNumberRE = try! NSRegularExpression(pattern: #"(\d+\.?\d*)"#)

    // MARK: - Which rungs may share ONE combined-scoring ladder (#3925 item 2)

    /// The sub-contest scopes a totals market names in its own title.
    ///
    /// #3925 item 2. The photographed card stacked these five rungs into one
    /// ascending ladder headed "combined scoring" (event 15305795, `completed`):
    ///
    /// ```
    ///  3.5+   Alexander Zverev vs. Luciano Darderi: Total Sets O/U 3.5   <- SETS, whole match
    ///  4.5+   Alexander Zverev vs. Luciano Darderi: Total Sets O/U 4.5   <- SETS, whole match
    ///  8.5+   Zverev vs. Darderi: Set 1 Games O/U 8.5                    <- GAMES, in ONE set
    ///  9.5+   Zverev vs. Darderi: Set 1 Games O/U 9.5                    <- GAMES, in ONE set
    /// 10.5+   Zverev vs. Darderi: Set 1 Games O/U 10.5                   <- GAMES, in ONE set
    /// ```
    ///
    /// `4.5+` and `8.5+` read as neighbouring points on one scale while one
    /// counts sets in a match and the other counts games in a single set.
    ///
    /// 🔴 **THIS IS NOT A SECOND COPY OF THE BACKEND'S RULE, AND THE DIFFERENCE
    /// IS THE WHOLE REASON IT EXISTS HERE.** `events.py` already owns #3161's
    /// `_match_scope_totals`, whose regexes these deliberately echo — and it is
    /// documented FAIL-OPEN: `return match_scope or game_totals`. On this
    /// specimen *both* families are non-match-scope (one wrong scope, one wrong
    /// unit for the map it feeds), so nothing survives the filter, so the
    /// backend serves all five **on purpose** rather than take the card down.
    /// That decision is about WHICH RUNGS TO SERVE and it is right. This answers
    /// the different question the serving side declined to: given two families
    /// in one payload, WHICH ONE DOES A SINGLE AXIS DRAW. Changing the backend
    /// to drop them would empty the card the fail-open exists to protect.
    ///
    /// 🟠 **SPORT-BLIND ON PURPOSE, WHERE THE BACKEND IS NOT.** #3161 warns that
    /// "a sport gets a scope rule only by being NAMED", because `Total Rounds`
    /// is the CORRECT match total for MMA and boxing. That warning guards the
    /// **unit** half of its rule. It does not reach this one: no sport's
    /// whole-contest total is called `Set 1`, `Map 1` or `1st Half`, so an
    /// explicit ordinal sub-contest is safe to read without naming a sport.
    /// The unit half is NOT mirrored here — a `Total Sets` rung is the wrong
    /// unit for the map card, which is fixed in match games, but it is a true
    /// statement about the whole match and this card takes its noun from the
    /// markets (``SportVocab/totalsUnit(quotedBy:)``), so it can simply say
    /// "combined sets".
    ///
    /// **Every pattern below was measured reachable** over linked
    /// `futures_markets` names carrying `O/U` or `total`, production
    /// 2026-09-08: `set N` **18,000** · `1st/2nd half` **36,348** ·
    /// `first 5` **2,053** · `map N` **653** · `Nth quarter/period` **133**.
    /// 🟢 `q1`–`q4` and `inning N` measured **0** and are therefore NOT
    /// implemented — an unreachable pattern is a claim no evidence supports,
    /// and the next reader would trust it.
    static func namesASubContestScope(_ marketName: String?) -> Bool {
        let name = (marketName ?? "").lowercased()
        guard !name.isEmpty else { return false }
        return Self.subContestScopeREs.contains {
            $0.firstMatch(in: name, range: NSRange(name.startIndex..., in: name)) != nil
        }
    }

    /// Compiled once — ``namesASubContestScope(_:)`` runs per rung, per redraw.
    ///
    /// `\bset\s*\d` is what keeps `Total Sets O/U 3.5` OUT of this: "set" does
    /// match inside "sets", but what follows is `s`, not a digit. That is the
    /// same boundary `_TENNIS_SET_SCOPED_TOTAL_RE` relies on, and
    /// `testTheSetsUnitFamilyIsNotMistakenForASetScopedOne` is the guard.
    private static let subContestScopeREs: [NSRegularExpression] = [
        #"\bset\s*\d"#,
        #"\bmap\s*\d"#,
        #"\b(?:1st|first|2nd|second)\s+half\b"#,
        #"\b(?:1st|2nd|3rd|4th|first|second|third|fourth)\s+(?:quarter|period)\b"#,
        #"\bfirst\s+5\b"#,
    ].compactMap { try? NSRegularExpression(pattern: $0) }

    /// The indices of `marketNames` that one combined-scoring ladder may pool.
    ///
    /// #3925 item 2. Whole-contest rungs where there are any, everything
    /// otherwise.
    ///
    /// 🔴 **FAIL-OPEN, AND THE NUMBER IS WHY.** Measured on production
    /// 2026-09-08 over 21,928 tennis events: **3,941** carry both a
    /// `Total Sets` and a `Set N Games` family — those are the pooled ladders
    /// this repairs — but **4,451** carry a set-scoped family and NOTHING else.
    /// An unconditional drop would empty the ladder on all 4,451, which is
    /// `thresholds.isEmpty` and so `EmptyView()`: it would delete a card from
    /// more pages than it fixed. Those keep exactly what they render today.
    /// This is `_match_scope_totals`' own reasoning — "a map with two
    /// wrong-scope rungs is worse than one without them; a map that is gone is
    /// worse than both" — applied one layer out, deliberately, so the two sides
    /// fail the same way rather than compounding.
    ///
    /// (Counts are over market NAMES, an upper bound on the served population:
    /// `game_total` is classified at serve time, and a card also needs enough
    /// rungs to draw. They size the risk, which is what they are for.)
    ///
    /// Order is preserved and no rung is reordered or reweighted — the caller
    /// sorts by threshold, as it always has.
    static func matchScopeLadderIndices(marketNames: [String?]) -> [Int] {
        let all = Array(marketNames.indices)
        let wholeContest = all.filter { !namesASubContestScope(marketNames[$0]) }
        return wholeContest.isEmpty ? all : wholeContest
    }

    // MARK: - The name a margin map calls each side (#8793)

    /// The two names every margin label on a map is built from: the ladder
    /// rows, the axis ends and the tiles.
    ///
    /// #8793 — photographed on event 15310972 (`artifacts/native-8739/after-sdwave-s650.png`):
    /// San Diego Wave FC @ Racing Louisville FC drew six ladder rows reading
    /// `San Diego Wave F…` ×3 and `Racing Louisville F…` ×3, and the axis ran
    /// `San Diego Wave FC by 8.5+` straight into `Tie`. `shortPair` returns a
    /// name UNCHANGED when it has nothing to shorten — a club whose last word is
    /// `FC` names nothing on its own — and neither NWSL team is served an
    /// abbreviation, so the full name went into a 118 pt column
    /// (``MarketMapLadderLayout/labelColumnWidth``) and truncation took `by N+`,
    /// the only part of the row that tells one rung from the next.
    ///
    /// That column's own doc says what to do when a label outgrows it: shorten
    /// the label, never grow the column. So when either side comes back as the
    /// whole multi-word name, the map uses the badge pair instead — `SDW`/`RAC`,
    /// the same codes the page title on that screen already reads. Both sides
    /// move together so one map never mixes a badge with a name.
    ///
    /// Everything that shortens is untouched: served abbreviations (`LAR`), a
    /// tennis surname (`Zandschulp`), a nickname (`Red Sox`).
    static func mapSideLabels(
        away: String,
        home: String,
        awayServed: String? = nil,
        homeServed: String? = nil
    ) -> (away: String, home: String) {
        let labels = TeamShortName.shortPair(
            away: away, home: home, awayServed: awayServed, homeServed: homeServed
        )
        func unshortened(_ label: String, _ name: String) -> Bool {
            let words = name.split(separator: " ").filter { !$0.isEmpty }
            return words.count > 1 && label == words.joined(separator: " ")
        }
        guard unshortened(labels.away, away) || unshortened(labels.home, home) else {
            return labels
        }
        return TeamShortName.abbreviationPair(
            away: away, home: home, awayServed: awayServed, homeServed: homeServed
        )
    }

    // MARK: - One grammar for a margin (#7905, porting #2442 and #7380)

    /// `LAR by 3.5+` — a MARGIN, not a handicap.
    ///
    /// Every margin label on the phone used to print `"\(abbr) +\(threshold)"`:
    /// a competitor abbreviation followed by a signed number, which is a
    /// betting line and nothing else. #2442's standing ruling bans gambling
    /// price formats from the page — Alex counted `+4.5` first among the six he
    /// found on one screen — and web answered it with `by N+`
    /// (`marginLadderLabel`, `frontend/components/MarketMapSection.tsx`). The
    /// phone never got the port, so the ruling has been broken on the flagship
    /// page ever since.
    ///
    /// 🔴 **It is not only a notation preference — in that notation the number
    /// beside it is false.** `LAR +3.5` reads, to anyone who knows spread
    /// notation, as *the Rams getting 3.5 points*. The rung measures the
    /// opposite: `LAR wins by MORE than 3.5`, which is exactly why
    /// ``totalLadderResult(threshold:finalTotal:)`` grades it with `>=`.
    /// Photographed live on 2026-09-21 (`artifacts-native-020/live-t2-margin.png`,
    /// event 14780545, Rams a 10.5-point favourite): `LAR +1.5 — 81%`, where the
    /// label as written is worth about 93%.
    ///
    /// The rail's own axis has always spelled this correctly — `LAR by 30.5+`,
    /// sixty points above the ladder that contradicted it — so one card carried
    /// both grammars at once. Every site now routes through here, which is the
    /// only thing that keeps them from drifting apart a second time.
    ///
    /// #3743 saw this and declined to ride it: *"it is a copy change across all
    /// sports … it wants its own decision, not a rider on this one."* This is
    /// that decision, and web had already made it.
    static func marginThresholdLabel(teamAbbr: String, threshold: Double) -> String {
        "\(teamAbbr) by \(marginNumber(abs(threshold)))+"
    }

    /// `LAR by 10.5+` for the PROJECTION and PRE-GAME tiles, `Tied` at zero.
    ///
    /// Those tiles quote a COVER LINE — a handicap, not a measurement — so they
    /// keep the `+` that ``exactMarginLabel(homeAbbr:awayAbbr:margin:)`` drops.
    /// That split is #7380's, stated on web in the same words.
    ///
    /// 🔴 **The side is chosen HERE, from the sign, with zero owning its own
    /// branch** — the call sites used to spell it `margin > 0 ? hAbbr : aAbbr`,
    /// which is a two-way answer to a three-way question and sends a dead-level
    /// game down the AWAY arm. That is ``sideFinalMargin(gameMargin:isHome:)``'s
    /// lesson one card up: a side that a sign cannot name must not be resolved
    /// by inspecting the sign.
    static func projectedMarginLabel(homeAbbr: String, awayAbbr: String, margin: Double) -> String {
        guard margin != 0 else { return tiedMarginLabel }
        return marginThresholdLabel(teamAbbr: margin > 0 ? homeAbbr : awayAbbr, threshold: margin)
    }

    /// `LAR by 7` for ACTUAL and FINAL, `Tied` at zero.
    ///
    /// #7380: a margin that HAPPENED is stated, not thresholded. `by 7+` means
    /// seven OR MORE, and a played margin has no more left in it — ACTUAL and
    /// FINAL are the scoreboard, and a scoreboard is stated.
    ///
    /// The zero case is the one that was photographed. `ACTUAL NYG +0` sat over
    /// a 0–0 Giants–Rams game on 2026-09-21: not merely the banned spelling but
    /// a false claim, crediting a dead-level scoreboard to the away team
    /// because `margin > 0` is false at zero. Nobody is ahead by nothing.
    static func exactMarginLabel(homeAbbr: String, awayAbbr: String, margin: Double) -> String {
        guard margin != 0 else { return tiedMarginLabel }
        return "\(margin > 0 ? homeAbbr : awayAbbr) by \(marginNumber(abs(margin)))"
    }

    /// #9483 — the live full-game PROJECTION tile's input: the headline's
    /// admitted in-play pair (`LiveProjectedFinalAdmission2920.Printed`), read
    /// as a margin. Built only from that pair, so the tile and the headline
    /// cannot tell two stories.
    struct LiveMarginForecast: Equatable {
        /// Home-signed difference of the pair as served (106.0 − 103.6 = 2.4):
        /// where the marker sits on the rail.
        let margin: Double
        /// Home-signed difference of the pair as the headline PRINTS it,
        /// rounded per side (106 − 104 = 2): what the tile says.
        let printedMargin: Int

        init(_ printed: LiveProjectedFinalAdmission2920.Printed) {
            margin = printed.admitted.home - printed.admitted.away
            printedMargin = printed.home - printed.away
        }
    }

    /// `OKC by about 2` — a projected final margin, `Tied` at zero.
    ///
    /// Not ``projectedMarginLabel(homeAbbr:awayAbbr:margin:)``'s `by N+`: that
    /// tile quotes a cover line, and this one states the difference of the two
    /// projected scores the headline prints. "About" because it is a forecast;
    /// no `+` because no threshold is meant.
    static func liveForecastMarginLabel(homeAbbr: String, awayAbbr: String, printedMargin: Int) -> String {
        guard printedMargin != 0 else { return tiedMarginLabel }
        return "\(printedMargin > 0 ? homeAbbr : awayAbbr) by about \(abs(printedMargin))"
    }

    /// What a margin of zero is called, in one place, so the three sites that
    /// can reach it cannot disagree about it.
    static let tiedMarginLabel = "Tied"

    /// A margin's number: whole where it is whole, one decimal where it is not.
    ///
    /// The same rule as the views' own `formatThreshold` and web's
    /// `formatMargin`. The PROJECTION tiles used to reach for
    /// `String(format: "%.1f", …)` unconditionally, so an even 10-point line
    /// printed `+10.0` where the ladder beneath it printed `10`; routing both
    /// through here settles that too.
    private static func marginNumber(_ value: Double) -> String {
        value.truncatingRemainder(dividingBy: 1) == 0
            ? "\(Int(value))"
            : String(format: "%.1f", value)
    }

    // MARK: - Reading a MARGIN ladder once the game is over

    /// The margin a SIDE won by, from the game's home-signed final margin.
    ///
    /// #3852, the margin-side twin of #3823 — and the whole of the new rule,
    /// because of a reduction worth stating plainly:
    ///
    /// 🟢 **A MARGIN LADDER IS TWO TOTALS LADDERS, ONE PER SIDE.** Every
    /// ``SpreadRungs/Rung`` makes exactly one claim — *this side by more than
    /// `abs(margin)`, at this probability* — a sentence written down three times
    /// in `SpreadRungs` (``SpreadRungs/fromHandicap(_:_:home:away:unit:)``,
    /// ``SpreadRungs/namesARange(_:)``) because #3743 and #3788 were both filed
    /// against rows that did not make it. So one side's rungs, taken as POSITIVE
    /// cover lines in ascending order and graded against the margin THAT SIDE
    /// won by, are exactly the monotone `HIT…HIT MISS…MISS` array that
    /// ``totalLadderResult(threshold:finalTotal:)`` and
    /// ``settledLadderWindow(sortedThresholds:finalTotal:limit:)`` were written
    /// for. Nothing else is needed: no second grader, no second window rule, and
    /// therefore no second copy of either to drift out of step — #3554's lesson
    /// was three copies of one rule disagreeing, and this keeps the count at one.
    ///
    /// This function is the ONE thing the reduction needs: the sign flip that
    /// puts the away side on its own number line.
    ///
    /// 🔴 **IT TAKES `isHome`, NOT THE SIGN OF THE RUNG.** A rung at `margin: 0`
    /// — "wins by more than 0", i.e. wins — names a side that its own sign cannot
    /// tell you, and resolving that tie by inspecting the sign would silently
    /// hand every pick'em rung to the home team. That is #3568's defect
    /// (`isHome ? t : -t` quietly resolving an ambiguous side to HOME) one level
    /// down, and `SpreadRungs.Rung` already carries the answer.
    ///
    /// THE PHOTOGRAPH this fixes. Event 15305475 (Minnesota 1 — Chicago WS 10,
    /// `completed`, Sox by 9), `artifacts-native-053/AFTER-3823-mlb-15305475-s1030.png`,
    /// one card above the ladder #3823 had just fixed:
    ///
    /// ```
    /// Run margin map / Final margin     FINAL Sox +9     PRE-GAME Sox +1.5
    ///   Sox +1.5   ████████████████  99%
    ///   Sox +2.5   ████████████████  99%
    ///   Sox +3.5   ████████████████  99%
    /// ```
    ///
    /// Three rows giving a 99% chance the Sox cover +1.5 in a game that ended
    /// nine runs ago, and — the second fault, the one grading alone does not fix
    /// — the three LEAST informative lines on the card, because the ladder takes
    /// the tightest rungs by `abs(margin)` and on a settled game every line
    /// inside the final margin resolved identically.
    ///
    /// **MEASURED, production, 2026-09-07** — 70 settled events fetched, 0 fetch
    /// errors (the count matters: an earlier pass of this census swallowed 429s
    /// in a bare `except` and reported a confident zero):
    ///
    /// - **6** of the 70 carry a full-game margin ladder at all.
    /// - **39 of 39** cover lines across that population and the NFL/NCAAF
    ///   window are HALF-lines. **Zero integer lines**, so ``TotalLadderResult``
    ///   `.push` is unreachable here exactly as #3823 measured it unreachable on
    ///   the totals side — and pinned anyway, below.
    /// - **No settled card in the population has a step**: every quoted line sat
    ///   inside the final margin, so the window's payoff today is "the tightest
    ///   lines the winner actually cleared" rather than a visible step. On
    ///   15305468 (Cubs 3 — Marlins 10, six rungs `1.5 … 6.5`) that moves the
    ///   card from `1.5 · 2.5 · 3.5` to `4.5 · 5.5 · 6.5`.
    /// - Away rungs are rare — **1** of the 6 cards quotes both sides.
    ///
    /// 🟠 **THE READING THE VERDICT COMMITS TO, said out loud because the label
    /// is ambiguous and grading it is not.** `"Sox +1.5"` is a cover line on a
    /// margin axis, not a handicap: the row's bar is already `P(Sox by more than
    /// 1.5)`, the rung sits at `+1.5` on the very rail the `FINAL Sox +9` marker
    /// sits on, and HIT/MISS grades that claim. Under the *other* reading of a
    /// `+` prefix — Sox with 1.5 points given to them — the two verdicts differ
    /// whenever the Sox lose by one, so this is a real fork and it is resolved
    /// the way the card is drawn. The label itself is not touched here; changing
    /// it is a different defect class and would invalidate this ship's
    /// before/after frame.
    ///
    /// **WHAT THIS DELIBERATELY DOES NOT ANSWER.** On the first integer line to
    /// arrive, `>` and `>=` stop agreeing and `threshold` alone cannot tell them
    /// apart — #3788 records the same half-point gap ("`P(M >= 15)` is
    /// `P(M > 14.5)`, not `P(M > 15)` … pre-existing, out of scope"). A tie
    /// therefore grades `.push`, which prints a grey "PUSH" and claims neither a
    /// hit nor a miss; that is the correct amount of confidence for a row whose
    /// operator we cannot read, and it is unreachable on the data above.
    static func sideFinalMargin(gameMargin: Int, isHome: Bool) -> Int {
        isHome ? gameMargin : -gameMargin
    }

    // MARK: - Whether a margin card has a distribution to show

    /// True when a margin rail has a real distribution on it.
    ///
    /// #3763, the sibling of ``totalRailHasDistribution`` on the card #3576
    /// declared out of scope ("the margin cards do not pass the new flag and are
    /// untouched").
    ///
    /// **It reads the builder's OUTPUT, not its inputs, and that is the whole
    /// design.** `buildDensityFromSpreads` bins, then normalises, so the honest
    /// question is simply *what did it just draw*, and asking the array removes
    /// the possibility of drift that a second copy of the arithmetic would
    /// reintroduce. #3554's lesson was three copies of one rule disagreeing; this
    /// keeps the count at one.
    ///
    /// This paragraph used to end by noting that the totals twin had to mirror
    /// its builder's flat exits from the outside, "because those exits are early
    /// returns it cannot see". That was true and it was the defect: the twin
    /// agreed with the builder on the two exits it was written from and
    /// disagreed on a third that no threshold can express. #4692 moved the
    /// builder into this file and put the twin on its output too, so both cards
    /// now ask one question of one array.
    ///
    /// **Distinct HEIGHTS, not populated bins** — and that distinction is
    /// measured, not aesthetic. Census of production, 2026-09-06, every event
    /// page across seven leagues that draws a margin map (`census049-margin.json`,
    /// 22 cards): **9 of the 22 have no distribution on them.** Eight are a single
    /// rung — one bin at full height, thirteen at zero, which is the case #3763
    /// was filed on. The ninth is the one that decides this signature:
    ///
    /// (That 9 is measured in the world where #3743 has landed, which is the
    /// world this code ships into. Against the tree #3743 was cut from it is 3:
    /// the six US Open cards still carried the complement as a second rung at a
    /// different price, so they read as two varied bins and this rule would have
    /// left them alone. The two ships are textually independent and compose in
    /// either order — but #3763's reach depends on #3743's, and a later reader
    /// re-running the census on the wrong base would get the smaller number and
    /// think this rule had regressed.)
    ///
    /// ```
    /// MLB 15305475, Twins @ White Sox — 5 rungs, 5 populated bins
    ///   [0, 0, 0, 0, 0, 0, 96, 96, 96, 96, 96, 0, 0, 0]
    /// ```
    ///
    /// Five bins wide and perfectly flat. A `populatedBins >= 2` rule passes
    /// that card and prints "distribution" over a solid uniform block — the
    /// exact overclaim #3576 named on the totals side, "a uniform shape that
    /// looks like a distribution and is not one". Reading heights refuses it and
    /// refuses the single-rung case with the same expression, no special case
    /// for either.
    ///
    /// **And that card is a whole CLASS, not a curiosity.** It is `completed`,
    /// and its five served legs are "Chicago WS wins by over 1.5 / 2.5 / 3.5 /
    /// 4.5 / 5.5 runs" at `p = 0.99, 0.99, 0.99, 0.99, 0.99` — the White Sox won
    /// by six, so every line below the final margin resolved to the same
    /// certainty. A settled game does that BY CONSTRUCTION: the cover lines
    /// inside the final margin all go to ~1 and the ones outside it all go to
    /// ~0, so the rail flattens into one block whose width is the margin. Every
    /// settled game with a spread ladder arrives here, which is why this is
    /// worth a rule rather than a special case.
    ///
    /// The admitted borderline, named so the next reader knows it was decided:
    /// MLB 15298326 draws two bins at `[1.9, 96.0]`. Two bars of very different
    /// height do say where the mass is, so this returns true for it. What this
    /// refuses is a rail that asserts *no* shape, not a rail with a coarse one.
    ///
    /// **What this deliberately does NOT answer, #3772:** whether the shape on a
    /// rail that passes here is the right shape. `buildDensityFromSpreads` bins
    /// CUMULATIVE cover probabilities as though they were densities, so it plots
    /// a survival curve — on live 15305476 the mass between the 1.5 and 2.5 rungs
    /// is `0.58 - 0.12 = 0.46` and the rail draws `0.12`. This rule is about
    /// whether the card asserts a shape at all, and is correct either way; when
    /// #3772 is fixed by differencing (as ``densityFromThresholds`` already
    /// does) the surviving "distribution" is genuinely earned.
    ///
    /// - Parameter density: the array `buildDensityFromSpreads` just returned —
    ///   the heights that will actually be drawn, post-normalisation.
    static func marginRailHasDistribution(density: [Double]) -> Bool {
        densityVaries(density)
    }

    /// Whether an array of drawn bar heights asserts a shape.
    ///
    /// Lifted out of ``marginRailHasDistribution`` by #4671 so the rail's
    /// *existence* rule and its *subtitle* rule cannot drift apart — the body is
    /// unchanged and that function's whole census still measures it.
    ///
    /// Exact equality, deliberately. Every height is `(binSum / peak) * 96`
    /// evaluated by one expression over sums of the same served prices, so bins
    /// that agree agree bit-for-bit — that is why the flat card above reads as
    /// five exact `96.0`s. A tolerance here would be a magic number guarding
    /// against data no venue produces.
    static func densityVaries(_ density: [Double]) -> Bool {
        var firstPositive: Double?
        for height in density where height > 0 {
            guard let first = firstPositive else {
                firstPositive = height
                continue
            }
            if height != first { return true }
        }
        return false
    }

    // MARK: - Whether a rail is worth drawing at all

    /// True when a map's rail and its axis would draw nothing a reader can read.
    ///
    /// #4671, and it is the layer under #4018. That ship correctly stopped an
    /// ABANDONED game forecasting its own final, which removed the `PROJECTION`
    /// tile and its dot. On NPB 15307717 (Marines v Golden Eagles, `suspended`,
    /// both scores null) **that dot was the only thing ever on the rail**, so
    /// what survived was a decorative capsule and a `0 · 10 · 21+` axis under
    /// the caption "Projected total runs" — photographed by native/091 in
    /// `artifacts-native-091/after4018-master-npb-s1600.png`. A reader sees a
    /// chart-shaped hole and reads "this failed to load", not "we are
    /// deliberately not forecasting a game that will never be played".
    ///
    /// This is the trap native/090b already named once — *gating the entry point
    /// is not the same as gating the feature* — one layer up: the tile was
    /// gated, the frame it sat in was not.
    ///
    /// **Why it reads the DENSITY and not `drawsDistribution`.** When this was
    /// written the card's `hasDistribution` flag asked the THRESHOLDS whether
    /// they were distinct. This specimen's four lines (5.5 / 7.5 / 9.5 / 11.5)
    /// are distinct, so that flag was **true** — and yet
    /// ``densityFromThresholds`` returned fourteen zeros, because all four are
    /// served at `p = 0.99` and every `dp` is therefore 0. The rail rendered one
    /// uniform `alpha 0.15` lavender block, which is what the photograph shows.
    /// A gate on the flag would have merged green and changed nothing on the
    /// card it was filed for; asking what was actually drawn is the only question
    /// that saw this.
    ///
    /// #4692 has since moved the flag onto the same array, so the two rules now
    /// agree on this specimen — and the reason to keep reading the density here
    /// is unchanged and is not that agreement: this rule owns the MARKER arm,
    /// which no subtitle rule has, and `EmptyRailWithheld4671Tests`
    /// `test_theMarkerArmIsWhatThisRuleAddsToTheSubtitles` is what stops the two
    /// being collapsed into one.
    ///
    /// A marker is content, so any marker keeps the rail: the FINAL tile on a
    /// settled game and the PROJECTION tile on a scheduled one both still draw
    /// over an unshaded track, which is #2086's rule — declare, don't delete.
    ///
    /// - Parameters:
    ///   - density: the heights the rail is about to draw, post-normalisation.
    ///   - markerCount: how many marker dots will sit on it.
    static func railDrawsNothing(density: [Double], markerCount: Int) -> Bool {
        guard markerCount == 0 else { return false }
        return !densityVaries(density)
    }

    /// The subtitle a FULL-GAME margin map may print.
    ///
    /// #3763. The same sentence-level rule as ``fullTotalSubtitle`` with one
    /// difference that matters: the totals card overclaims only once settled,
    /// because its unsettled string ("Projected total points") never contained
    /// the word. The margin card says "**Projected** margin distribution" before
    /// the game and "**Final** margin distribution" after, so it overclaims in
    /// both states and both are gated here. The census population is mixed —
    /// the eight single-rung cards include live US Open matches and a completed
    /// MLB game (15305471) — so a settled-only gate would have fixed under half
    /// of them.
    ///
    /// #10149 — THE NOUN HAS THREE TENSES, NOT TWO. On `15319530` (Orioles @
    /// Yankees, `status=suspended`, ESPN period `Canceled`) the hero read
    /// **Canceled** and one scroll down this card read **Projected margin**. A
    /// suspended-and-started row is not done, so `isDone` alone handed it the
    /// forward-looking noun over a game that will never be played. The marker on
    /// the same card had been gated on #4018's `canStillBeGraded` since
    /// ``drawsPregameMarker``; the sentence above it never was.
    ///
    /// So the order is the marker's: settled first (`Final margin` — a canceled
    /// game is never handed a fabricated final), then a forecast only where a
    /// final can still arrive (`Projected margin`), and otherwise the neutral
    /// `Last quoted margin` — the same words ``EventState`` uses for a prop's
    /// "last quoted chance" in the same state. It reads the gate, not the
    /// status: a suspended row whose start is still ahead stays `Projected`,
    /// because #4021's clock says it can still be played.
    static func fullMarginSubtitle(
        isDone: Bool, canStillBeGraded: Bool, hasDistribution: Bool
    ) -> String {
        let noun: String
        if isDone {
            noun = "Final margin"
        } else if canStillBeGraded {
            noun = "Projected margin"
        } else {
            noun = "Last quoted margin"
        }
        return hasDistribution ? "\(noun) distribution" : noun
    }

    /// The subtitle a HALF margin map may print.
    ///
    /// #3763. `halfMarginCard` hard-codes "Half margin distribution" over the
    /// same `buildDensityFromSpreads` output as the full card, which is how
    /// `halfTotalCard` read before #3576 gave it ``halfTotalSubtitle``.
    static func halfMarginSubtitle(hasDistribution: Bool) -> String {
        hasDistribution ? "Half margin distribution" : "Half margin"
    }

    // MARK: - A half map's own phase (#10830)

    /// Whether a half map's period is OVER, which is what withholds its shape.
    ///
    /// #10830 — the compact map stopped drawing a finished game's resolved
    /// prices as a distribution, but asked only the GAME's `isDone`. A first
    /// half is over the moment halftime is observed, so mid-game its rail was
    /// still shading settlement prices beside its own `FINAL` tile. The half's
    /// phase is the game's verdict OR its own (`HalfScores.Pair.isComplete`),
    /// never something less: a live second half keeps its distribution.
    static func halfMapIsOver(gameIsDone: Bool, halfIsComplete: Bool) -> Bool {
        gameIsDone || halfIsComplete
    }

    /// The half score a half map may GRADE its ladder against, or nil.
    ///
    /// Only the half's OWN finished score: a half in play has no result yet,
    /// and a whole-game final is never split into halves here (a game that is
    /// over with no halftime reading prints prices, ungraded). Gated, like the
    /// `FINAL` tile beside it, on the scoreboard counting this map's unit.
    static func halfSettledScore(
        halfIsComplete: Bool,
        scoreboardCountsTheUnit: Bool,
        played: HalfScoreSplit?
    ) -> HalfScoreSplit? {
        guard halfIsComplete, scoreboardCountsTheUnit else { return nil }
        return played
    }

    // MARK: - Whether a map may say PRE-GAME

    /// Whether a market map may plot the tile captioned `PRE-GAME`.
    ///
    /// #3885, the margin-side twin of #3850 and the same root cause one card
    /// higher on the same page. On event 15305476 (`Nationals 5 — Dodgers 7`,
    /// `FINAL`) the Run margin map read
    ///
    /// ```
    ///   FINAL             PRE-GAME
    ///   Dodgers +2        Nationals +5.5
    ///   Nationals +5.5  |                MISS
    ///   Dodgers   +1.5  ██████████████   HIT
    /// ```
    ///
    /// — the `PRE-GAME` tile naming **the very rung the card grades MISS two
    /// lines below it**.
    ///
    /// 🔴 **NEITHER OF THE TWO NUMBERS THIS TILE CAN REACH IS A PRE-GAME
    /// NUMBER, ONCE THE GAME IS OVER.** The tile draws
    /// `sportSpread ?? closestToEvenMargin(parsed)`, and on a settled event:
    ///
    ///   * `sportSpread` is `event.currentOdds?.homeSpread` at the call site in
    ///     `EventDetailView` — the CURRENT line by construction. On the specimen
    ///     it is `-1.5`, captured `2026-09-07T05:06Z`, which is a settlement
    ///     price wearing a pre-game caption.
    ///   * ``MarketMapView/closestToEvenMargin(_:)`` picks the rung nearest a
    ///     coin flip, which is a real question on a live book and a coin toss on
    ///     a settled ladder where every line has resolved. The specimen's two
    ///     spreads price `0.99` (Dodgers +1.5) and `0.02` (Nationals +5.5), so
    ///     `|0.99 - 0.5| = 0.490` loses to `|0.02 - 0.5| = 0.480` **by a
    ///     thousandth** and the LOSING side's deepest line takes the tile. On
    ///     15305475 the same arithmetic hands it `Sox +1.5`, a line the window
    ///     below no longer even draws.
    ///
    /// 🟠 **AND THERE IS NOTHING HONEST TO SUBSTITUTE — measured, not assumed.**
    /// `events.opening_home_spread` / `opening_over_under` DO exist server-side
    /// and are well populated (1,409 and 1,421 of 1,519 settled events in the
    /// last 14 days, 92.8% / 93.6%; the specimen's are `-1.5` and `8.5`, and
    /// that `8.5` is exactly the pre-game total #3850 went looking for). But
    /// `GET /api/events/{id}` — the endpoint this card is rendered from — does
    /// **not** serve them: its `opening_odds` carries `home_probability`,
    /// `away_probability`, `favorite` and nothing else (re-read from production
    /// 2026-09-08), and `OpeningOdds` in `CommonTypes.swift` has no field for
    /// them either. Only `GET /api/events/{id}/debug` emits them. So the client
    /// cannot draw a true pre-game line today at any price.
    ///
    /// That gap is worth closing and is filed separately — closing it would let
    /// this card tell a genuinely good story (`PRE-GAME Dodgers +1.5` →
    /// `FINAL Dodgers +2`). Until it is, #3823's rule stands: a number whose
    /// tense you cannot vouch for is worse than no number. The `FINAL` tile
    /// beside it already carries the whole story.
    ///
    /// 🟢 **NARROW ON PURPOSE.** Live and pre-game maps are untouched, so the
    /// NFL projection marker pinned by
    /// `SpreadRungTests.testTheNFLProjectionMarkerMovesAndThatIsTheFix`
    /// (event 14780138, unsettled) cannot move. The live-tense cousin — a LIVE
    /// card also captioning `currentOdds` "PRE-GAME" — is the one #3850
    /// deliberately left out, and is left out here too rather than fixed in
    /// passing on a state nobody has photographed.
    ///
    /// #4018 — THE PARAMETER IS NO LONGER `isDone`, AND THAT IS THE FIX. "Not
    /// finished" is not the same question as "a final can still arrive", and a
    /// SUSPENDED match is the whole gap between them: `isFinished` is false for
    /// it, so this returned true and the map drew **`PROJECTION 4.8`** over
    /// `15301312`, a game abandoned four days earlier. 184 suspended games
    /// carried a projection over the 7 days to 2026-09-08.
    ///
    /// Four of the five projection markers in `MarketMapView` route through this
    /// one function, which is why the repair is a parameter rename rather than
    /// four gates. The fifth is inside the `isLive` branch and is unreachable for
    /// a suspended game, because `isLive` tests the status directly.
    ///
    /// The caller now passes `EventState.canStillBeGraded`. Live and pre-game
    /// maps are untouched — that predicate is true for both — so the NFL marker
    /// pinned by `SpreadRungTests` still cannot move.
    static func drawsPregameMarker(canStillBeGraded: Bool) -> Bool {
        canStillBeGraded
    }

    /// The number a tile captioned `PRE-GAME` is allowed to hold.
    ///
    /// #6290, and it is ``drawsPregameMarker``'s own residual: *"The live-tense
    /// cousin — a LIVE card also captioning `currentOdds` PRE-GAME — is the one
    /// #3850 deliberately left out, and is left out here too rather than fixed in
    /// passing on a state nobody has photographed."* It has been photographed
    /// twice now, so it is fixed here.
    ///
    /// 🔴 **ON A LIVE GAME THE CARD'S OWN `ouLine` IS THE LINE RIGHT NOW.** The
    /// photographed specimen is event 15312201 (Yankees v Twins, `live`), where
    /// the Runs map's `PRE-GAME` tile read **4.5** at 6:42 PM and **11.4** at
    /// 7:37 PM — it moved 6.9 runs in 55 minutes, in step with the score, because
    /// it is `current_odds.over_under`. A pre-game number cannot move during the
    /// game. Re-measured on a second sport and a live NFL game
    /// 2026-09-20 18:35 PT, event 14780544 (Colts 13 at Chiefs 10, 37:45 left):
    /// the tile's line is `53.6` and the true pre-game total is `45.5`.
    ///
    /// 🟢 **AND NOW THERE IS SOMETHING HONEST TO SUBSTITUTE — which is the whole
    /// reason this changes today.** `drawsPregameMarker`'s doc records the
    /// opposite, measured 2026-09-08: *"`GET /api/events/{id}` does not serve
    /// them … only `GET /api/events/{id}/debug` emits them"*. That was true then.
    /// #5414 (closed 2026-09-12) put `opening_odds.spread` and
    /// `opening_odds.over_under` on the detail payload for exactly this tile, and
    /// ``OpeningOdds/overUnder`` decodes the second of them. So the `nil` arm
    /// below is no longer the only reachable one, and #3823's rule — a number
    /// whose tense you cannot vouch for is worse than no number — is finally
    /// satisfiable by drawing the right number rather than by drawing nothing.
    ///
    /// 🟠 **THE `nil` ARM IS STILL LOAD-BEARING, AND ON MORE CARDS THAN THE FULL
    /// ONE.** A HALF map's tile has no served opening to reach for — the payload
    /// carries one opening total and one opening spread, both for the whole game
    /// — so the half cards pass `opening: nil` and their tile is withheld while
    /// the game is on. That is deliberate: a half card captioning the live
    /// closest-to-even rung `PRE-GAME 20.5` is the same false claim as the full
    /// card's, and there is nothing to put in its place. The rail, its
    /// distribution and its axis are untouched; only the tile goes.
    ///
    /// 🟢 **BEFORE THE OFF NOTHING MOVES.** Pre-game, the current line IS the
    /// pre-game line, which is why `isLive == false` returns it unchanged — every
    /// scheduled card draws exactly what it drew before. A settled card never
    /// reaches here at all: ``drawsPregameMarker`` gates that, and the callers ask
    /// it first.
    ///
    /// - Parameters:
    ///   - isLive: whether the game is being played right now. NOT
    ///     `canStillBeGraded` — a scheduled game is gradeable and keeps its line.
    ///   - opening: the served pre-game value for THIS card's unit, or nil where
    ///     the payload has none (every half card, and any event whose opening
    ///     columns were never populated).
    ///   - current: the line the card would draw today — `current_odds`' own, or
    ///     the quoted rung nearest a coin flip.
    static func pregameLine(isLive: Bool, opening: Double?, current: Double?) -> Double? {
        isLive ? opening : current
    }

    // MARK: - Where the mid axis label goes

    /// Where a map's middle axis label belongs.
    ///
    /// #3566. A margin map used to print the concept twice: `densityRail` drew
    /// a `"0"` at the real zero, and `mapCard` drew `"Tie"` in an equal-spacer
    /// `HStack`, which is to say always at the geometric centre. On an
    /// asymmetric rail — which is every rail with a favourite on it — the two
    /// are either contradictory or on top of each other, and there is no rail
    /// on which both are right.
    ///
    /// Measured on ONE page, event 14632820 (SF 49ers @ LA Rams, iPhone 17
    /// against production, 2026-09-06, `artifacts-native-038/`):
    ///
    /// - full game, margins `[-15.0, 20.5]` → rail `[-18.0, 23.5]` → zero at
    ///   **43.4%**: `0` and `Tie` crowded 6.6 points apart.
    /// - 1st half, rail `[-52.0, 18.0]` → zero at **74.3%**: `Tie` a quarter of
    ///   the rail from the tie line, while the card's own tile said `LAR +1.0`.
    /// - 2nd half, rail `[-18.0, 18.0]` → zero at **50.0%**: `0` printed on top
    ///   of `Tie`, illegible.
    ///
    /// So the mid label IS the zero label wherever a rail has a zero, and there
    /// is only one of it.
    enum MidAxisLabel: Equatable {
        /// No zero on this rail — the label is the midpoint of the range and
        /// belongs at the middle. Every totals map.
        case centred
        /// A margin rail: the label names zero, so it goes where zero is.
        case at(percent: Double)
        /// Zero is close enough to an end that the label would print on top of
        /// an end label. The end label already says whose territory that is.
        case withheld
    }

    /// How wide a band at each end of the axis row the end labels occupy.
    ///
    /// Measured, not chosen: off `artifacts-native-038/nfl-14632820-s900.png`
    /// (iPhone 17, 402 pt, axis row ~907/920 of the frame), `SF by 18+` runs to
    /// **13.5%** from the left edge and `LAR by 18+` back to **16.2%** from the
    /// right. 20 clears the wider of the two with room for a longer abbreviation.
    ///
    /// Web withholds its own zero label at a much narrower `>5 && <95`
    /// (`frontend/components/MarketMap.tsx:344`) because web moves a 7 px `"0"`
    /// and keeps `"Tie"` centred. iOS moves the word, so it needs the word's
    /// room. The two surfaces are answering different halves of #3566; web owes
    /// the other half.
    static let endLabelBandPercent: Double = 20

    /// - Parameter zeroPercent: where zero falls on the rail, 0–100, or nil on a
    ///   rail that has no zero (a totals map).
    static func midAxisLabel(
        zeroPercent: Double?,
        endLabelBand: Double = endLabelBandPercent
    ) -> MidAxisLabel {
        guard let zero = zeroPercent else { return .centred }
        if zero <= endLabelBand || zero >= 100 - endLabelBand { return .withheld }
        return .at(percent: zero)
    }

    // MARK: - Keeping the three axis labels apart

    /// Where each axis label is drawn, so that no label prints over another.
    ///
    /// #10830, seen by native while gating #10796: at AX3 on a 390 pt iPhone,
    /// NFL 14782161's margin map ran `LV by 18+` into `Tie` and `Tie` into
    /// `NE by 23.5+` on one line
    /// (`artifacts/native-10796-composed-6a4b/margin-map-ax3-collision.png`).
    /// ``endLabelBandPercent`` keeps the mid label clear of the ends only at the
    /// text size it was measured at, because a percentage of the rail does not
    /// know how wide a word is. So this decision is made on the widths SwiftUI
    /// measured. The end labels keep the first row. A label that would touch its
    /// neighbour moves to its own row, at the same x, so the mid label still
    /// sits under the point it names.
    struct AxisLabelFrames: Equatable {
        var left: CGRect
        var mid: CGRect?
        var right: CGRect
        var height: CGFloat { Swift.max(left.maxY, right.maxY, mid?.maxY ?? 0) }
    }

    /// - Parameters:
    ///   - width: the axis row's width, the same as the rail above it.
    ///   - left, mid, right: each label's measured size. `mid` is nil when
    ///     ``midAxisLabel(zeroPercent:endLabelBand:)`` withholds it.
    ///   - midCentreX: where the mid label is centred, in the row's own points.
    ///   - gap: the smallest clear space allowed between two labels on one row.
    static func axisLabelFrames(
        width: CGFloat,
        left: CGSize, mid: CGSize?, right: CGSize,
        midCentreX: CGFloat?,
        gap: CGFloat = 6, rowSpacing: CGFloat = 2
    ) -> AxisLabelFrames {
        let leftFrame = CGRect(origin: .zero, size: left)
        let rightSharesFirstRow = left.width + gap + right.width <= width
        let firstRowHeight = rightSharesFirstRow ? Swift.max(left.height, right.height) : left.height
        let rightFrame = CGRect(
            x: Swift.max(0, width - right.width),
            y: rightSharesFirstRow ? 0 : firstRowHeight + rowSpacing,
            width: right.width, height: right.height
        )
        guard let mid, let midCentreX else {
            return AxisLabelFrames(left: leftFrame, mid: nil, right: rightFrame)
        }
        let x = Swift.min(Swift.max(0, midCentreX - mid.width / 2), Swift.max(0, width - mid.width))
        let rightLimit = rightSharesFirstRow ? rightFrame.minX - gap : width
        let fitsFirstRow = x >= leftFrame.maxX + gap && x + mid.width <= rightLimit
        let lowestRowEnd = rightSharesFirstRow ? firstRowHeight : rightFrame.maxY
        let midFrame = CGRect(
            x: x,
            y: fitsFirstRow ? 0 : lowestRowEnd + rowSpacing,
            width: mid.width, height: mid.height
        )
        return AxisLabelFrames(left: leftFrame, mid: midFrame, right: rightFrame)
    }

    // MARK: - Keeping a marker dot on the rail it names

    /// Where a marker dot's CENTRE belongs, so that the whole dot stays inside
    /// the rail.
    ///
    /// #3820. `densityRail` positioned every dot with
    /// `.position(x: railWidth * pct / 100)`, and `.position` places a view by
    /// its centre. A value at either end of its own scale therefore put half a
    /// dot outside the track.
    ///
    /// THE PHOTOGRAPH. Event 15305472 (Cardinals 10 — Rockies 8, final),
    /// iPhone 17 against production, 2026-09-07 —
    /// `artifacts-native-051/mlb-15305472-s700.png`, the **Runs map** card.
    ///
    /// THE MEASUREMENT, read off that frame in pixels at @3x rather than taken
    /// from the code's own account of itself, and confirmed on BOTH dots before
    /// any of it was believed:
    ///
    /// - the rail runs `x = 89.1 … 1115.5` px, so **342.1 pt** wide — which is
    ///   `402 - 2*16` page padding `- 2*14` card padding = 342 pt exactly.
    /// - `PRE-GAME 16.2` on a `4 … 18` rail is 87.14%: predicted centre 983 px,
    ///   **measured 983.5**.
    /// - `FINAL 18` is 100%: predicted centre 1115 px — the rail's own trailing
    ///   edge — **measured 1115.5**.
    /// - a dot is `dotSize` wide plus a 2 pt stroke that SwiftUI centres on the
    ///   edge, so the drawn width is `dotSize + 2` = 24 pt: predicted 72 px,
    ///   **measured 71**.
    ///
    /// So the FINAL dot hung **12 pt — half of itself — past the end of the
    /// track**, and its white ring finished 1 px short of the card's border.
    ///
    /// This is #3237's defect class, which the charts fixed for period chips
    /// ("a marker at or near `x = 0` centres a chip whose left half hangs over
    /// the y-axis gutter"), and which THIS FILE already fixes for the middle
    /// axis LABEL by withholding it inside ``endLabelBandPercent``. A dot cannot
    /// be withheld — it is the value — so it is moved instead.
    ///
    /// 🔴 CLAMPING IS SAFE AGAINST OVERHANG AND UNSAFE AGAINST CROWDING, and a
    /// bound is only ever safe against one of the two. Moving the end dot inward
    /// closes the gap to its neighbour, so that gap was measured too rather than
    /// hoped for: the two centres sit 132 px = **44 pt** apart, the clamp moves
    /// FINAL 12 pt, leaving **32 pt** between centres against a 24 pt drawn
    /// width — 8 pt of visible track still between them. `testFinalAndPreGame…`
    /// pins that number, so a future change to `markerRadius` that would make
    /// the two dots touch fails here rather than in a screenshot.
    ///
    /// - Parameters:
    ///   - idealX: where the value falls on the rail, in points from its leading
    ///     edge. Already clamped to `0 ... railWidth` by `posOnRail`.
    ///   - markerWidth: the dot's full DRAWN width, stroke included — not the
    ///     `frame` width, which excludes the half-stroke that hangs outside it.
    ///   - railWidth: the track's width in points.
    static func clampedMarkerCenterX(
        idealX: Double,
        markerWidth: Double,
        railWidth: Double
    ) -> Double {
        let half = markerWidth / 2
        // A dot wider than its own rail cannot be placed without overhanging on
        // one side or the other. Centre it, so it overhangs evenly rather than
        // picking an end — and so the caller never has to special-case a
        // degenerate layout pass, where SwiftUI hands out a zero width before
        // the first real one.
        guard railWidth > markerWidth else { return railWidth / 2 }
        return Swift.max(half, Swift.min(railWidth - half, idealX))
    }
}
