import XCTest
@testable import Bain_Luck

/// G2 of SHOWABLE-1 — the US Open hub's contract, asserted against the real
/// production payload rather than a hand-built one.
///
/// The class of bug these guard against is D27's: a section that returns nothing
/// and therefore renders nothing, so the phone cannot tell "the tournament has no
/// live matches right now" from "we never built that part". Every section is
/// asserted to resolve to rows OR a sentence, both here and — for the states the
/// live payload does not happen to be in today — from a payload that is empty on
/// purpose.
final class TournamentHubPresentationTests: XCTestCase {

    private func liveFixture() throws -> TournamentHubPresentation {
        TournamentHubPresentation(response: try TournamentHubProdFixture.decode())
    }

    // MARK: - The real payload decodes and reduces

    func testProductionPayloadDecodes() throws {
        let response = try TournamentHubProdFixture.decode()
        XCTAssertEqual(response.slug, "us-open")
        XCTAssertEqual(response.title, "US Open 2026")
        XCTAssertEqual(response.subtitle, "Flushing Meadows")
        XCTAssertEqual(response.slate?.matches.count, 6)
        XCTAssertEqual(response.results?.matches.count, 4)
        XCTAssertEqual(response.boards.count, 2)
    }

    func testLiveAndUpcomingMatchesAreSeparated() throws {
        let p = try liveFixture()
        XCTAssertEqual(p.liveMatches.count, 3)
        XCTAssertEqual(p.upcomingMatches.count, 3)
        XCTAssertTrue(p.liveMatches.allSatisfy(\.isLive))
        XCTAssertTrue(p.upcomingMatches.allSatisfy { !$0.isLive })
        XCTAssertNil(p.liveEmptyNote)
        XCTAssertNil(p.upcomingEmptyNote)
    }

    // MARK: - A missing price is a dash, never a confident "<1%"

    func testUnpricedMatchShowsDashesAndSaysWhy() throws {
        let p = try liveFixture()
        let unpriced = try XCTUnwrap(
            p.upcomingMatches.first { $0.noPriceNote != nil },
            "the fixture carries one unpriced match on purpose")

        XCTAssertEqual(unpriced.noPriceNote, "No probability on this match yet.")
        for side in unpriced.sides {
            XCTAssertFalse(side.hasPrice)
            XCTAssertEqual(
                side.percentText, absentProbabilityMarker,
                "a side with no price must render the em-dash — `?? 0` renders "
                + "\"<1%\", which claims the player is nearly certain to lose")
            XCTAssertFalse(side.isFavourite, "nobody is the favourite in an unpriced match")
        }
    }

    func testPricedMatchNamesExactlyOneFavourite() throws {
        let p = try liveFixture()
        for match in p.liveMatches {
            XCTAssertEqual(match.sides.filter(\.isFavourite).count, 1, "match \(match.id)")
        }
        // The favourite is the higher price, not the first side listed. This
        // match is in the fixture precisely because its favourite is SECOND on
        // the wire — "first side" and "favourite" would otherwise be the same
        // answer on every row and the test would prove nothing.
        let popyrin = try XCTUnwrap(p.liveMatches.first { $0.id == "espn:182709" })
        XCTAssertEqual(popyrin.sides.map(\.name), ["Alexei Popyrin", "Alejandro Tabilo"])
        XCTAssertEqual(popyrin.sides.first(where: \.isFavourite)?.name, "Alejandro Tabilo")
        XCTAssertEqual(popyrin.sides.map(\.percentText), ["42%", "58%"])

        // The 99/1 row: `formatProbability`'s "<1%" / ">99%" guards are about the
        // VALUE, so exactly 0.01 and exactly 0.99 stay as integers.
        let bartunkova = try XCTUnwrap(p.liveMatches.first { $0.id == "espn:182542" })
        XCTAssertEqual(bartunkova.sides.map(\.percentText), ["99%", "1%"])
    }

    func testTiedPricesNameNoFavourite() {
        let p = TournamentHubPresentation(
            response: decode(Self.twoSidedJSON(homeProbability: 0.5, awayProbability: 0.5)))
        let match = p.liveMatches.first
        XCTAssertEqual(match?.sides.filter(\.isFavourite).count, 0,
                       "50/50 has no favourite; bolding both is a claim the numbers don't make")
    }

    // MARK: - Two sides of one question are decided together (UX-P114 / #2279)

    /// The US Open served `0.845 / 0.155` on 2026-09-04 and this screen printed
    /// "85%" beside "16%". Each side is independently correct — both land on `.5`
    /// and round half-up — and together they are a card claiming 101%. #2279 fixed
    /// six surfaces; this one was written afterwards and never adopted the rule,
    /// which is why the guard is per-surface rather than one shared assertion.
    func testComplementPairPrintsPercentsThatSumToOneHundred() throws {
        let p = TournamentHubPresentation(
            response: decode(Self.twoSidedJSON(homeProbability: 0.845, awayProbability: 0.155)))
        let match = try XCTUnwrap(p.liveMatches.first)
        XCTAssertEqual(
            match.sides.map(\.percentText), ["85%", "15%"],
            "0.845/0.155 renders 85 and 16 when each side is rounded on its own; the "
            + "pair is one decision, and the derived point lands on the underdog")
    }

    /// The same rule over the real payload rather than a chosen pair — a served
    /// half-cent grid puts BOTH sides on `.5` at once, so this is the shape that
    /// reaches a reader, not an invented edge case.
    func testNoPricedDuelInTheLivePayloadPrintsASumOtherThanOneHundred() throws {
        let p = try liveFixture()
        for match in p.liveMatches + p.upcomingMatches where match.noPriceNote == nil {
            guard match.sides.count == 2 else { continue }
            // "<1%" / ">99%" are claims about the value, not integers to add up.
            let percents = match.sides.compactMap { Int($0.percentText.dropLast()) }
            guard percents.count == 2 else { continue }
            XCTAssertEqual(
                percents.reduce(0, +), 100,
                "\(match.sides.map(\.name).joined(separator: " v ")) prints "
                + "\(match.sides.map(\.percentText).joined(separator: " + "))")
        }
    }

    /// The contract pins the other direction as hard: a field that is not a duel
    /// must render exactly as it did before. A title board is a multi-way field
    /// whose contenders do not complement, and normalising it would invent prices.
    func testTitleBoardRowsAreNotPutThroughTheDuelRule() throws {
        let p = try liveFixture()
        let board = try XCTUnwrap(p.boards.first)
        let percents = board.rows.compactMap { Int($0.percentText.dropLast()) }
        XCTAssertGreaterThan(percents.count, 1, "the fixture's board carries priced rows")
        XCTAssertNotEqual(
            percents.reduce(0, +), 100,
            "a trimmed multi-way board summing to exactly 100 would mean the duel "
            + "rule reached rows that are not two sides of one question")
    }

    // MARK: - #5893: a draw down to its final is ONE question, answered once

    /// The ship, stated as the reader sees it.
    ///
    /// ux/1235 closed this on the web hub and pointed the specimen here: whole
    /// percents do not save the board, because `0.575 / 0.425` is a complement
    /// pair on a half-cent grid and half-up sends both UP. Rounded per row the
    /// board prints 58 **and 43** under a card printing 58 / 42 — two answers to
    /// "who wins the final" in one viewport, which is the #5893 Alex saw.
    ///
    /// So the assertion is not "the board prints 42": it is that the two
    /// surfaces print the SAME STRINGS, compared to each other rather than to a
    /// literal, because a future rounding change that moved both together would
    /// still be honest and a change that moved one is the bug.
    func testTheFinalDayBoardAndTheCardAboveItPrintOneAnswer() throws {
        let p = TournamentHubPresentation(response: decode(Self.boardJSON(
            [(key: "zverev", probability: 0.575, rank: 1),
             (key: "shelton", probability: 0.425, rank: 2),
             (key: "dimitrov", probability: 0.001, rank: 3)],
            slateSides: [(key: "zverev", probability: 0.575),
                         (key: "shelton", probability: 0.425)])))

        let card = try XCTUnwrap(p.liveMatches.first)
        let board = try XCTUnwrap(p.boards.first)
        XCTAssertEqual(card.sides.map(\.percentText), ["58%", "42%"])
        XCTAssertEqual(
            board.rows.map(\.percentText), card.sides.map(\.percentText) + ["<1%"],
            "the board and the NEXT UP card answer the same question and must "
            + "print the same two strings; the tail is not in the pair")
        XCTAssertEqual(
            board.rows.prefix(2).compactMap { Int($0.percentText.dropLast()) }.reduce(0, +), 100,
            "58 + 43 is the per-row rounding this exists to stop")
    }

    /// The other direction, and the harder half to keep true.
    ///
    /// A guard that only proves final day is satisfied by a board that
    /// pair-rounds the top two of EVERY draw, which would print 40/60 over a
    /// semi-final field of four.
    func testAFieldThatIsNotDownToTwoRoundsEveryRowOnItsOwn() throws {
        let p = TournamentHubPresentation(response: decode(Self.boardJSON(
            [(key: "a", probability: 0.4, rank: 1), (key: "b", probability: 0.3, rank: 2),
             (key: "c", probability: 0.2, rank: 3), (key: "d", probability: 0.1, rank: 4)])))
        let board = try XCTUnwrap(p.boards.first)
        XCTAssertEqual(board.rows.map(\.percentText), ["40%", "30%", "20%", "10%"])
    }

    /// The gate is "exactly two", not "the leading two", and only this shape
    /// says so: the leading pair sums to exactly 1.0, so a `>= 2` gate would
    /// pair-round them and derive 42 for a row in a THREE-horse field. The
    /// four-way test above cannot catch that — `renderedDuelPercents` declines
    /// 0.4 / 0.3 on its own and hands back the same numbers either way.
    func testTheGateIsExactlyTwoAndNotTheLeadingTwo() throws {
        let p = TournamentHubPresentation(response: decode(Self.boardJSON(
            [(key: "zverev", probability: 0.575, rank: 1),
             (key: "shelton", probability: 0.425, rank: 2),
             (key: "darkhorse", probability: 0.05, rank: 3)])))
        let board = try XCTUnwrap(p.boards.first)
        XCTAssertEqual(board.rows.map(\.percentText), ["58%", "43%", "5%"])
    }

    /// And the gate is read over the WHOLE FIELD, not over the six rows this
    /// phone draws.
    ///
    /// Nine contenders, of which the third priced one sits at rank 9 and is
    /// therefore off the bottom of a `boardRowLimit` list. Whether a draw is
    /// down to its final is a fact about the draw; a gate fed the trimmed list
    /// would see two contenders here and print 58 / 42 for a field of three,
    /// and would disagree with the web board, which decides over `board.rows`.
    func testTheGateReadsTheWholeFieldAndNotTheRowsThisPhoneDraws() throws {
        var rows: [(key: String, probability: Double?, rank: Int)] = [
            (key: "zverev", probability: 0.575, rank: 1),
            (key: "shelton", probability: 0.425, rank: 2)]
        for rank in 3...8 { rows.append((key: "tail\(rank)", probability: 0.001, rank: rank)) }
        rows.append((key: "offscreen", probability: 0.05, rank: 9))

        let p = TournamentHubPresentation(response: decode(Self.boardJSON(rows)))
        let board = try XCTUnwrap(p.boards.first)
        XCTAssertEqual(board.rows.count, TournamentHubPresentation.boardRowLimit,
                       "the offscreen contender is genuinely off this list")
        XCTAssertEqual(board.rows.map(\.percentText).prefix(2).map { $0 }, ["58%", "43%"])
    }

    /// The derived point lands on the UNDERDOG even when the wire lists the
    /// underdog first — which is why the call is `renderedDuelPercents` and not
    /// `renderedCardPercents`.
    ///
    /// Both decline a non-complement pair identically, so every test above
    /// passes with either one: found by a mutation run, and this is the case
    /// that separates them. `renderedCardPercents` treats index 0 as the
    /// headline that survives untouched, and the contenders here are filtered
    /// in WIRE ORDER, which nothing promises is descending — `board.rows` is
    /// sorted by `rank` only later, and rank comes off the wire too. Handed
    /// `[0.425, 0.575]` it rounds the underdog to 43 and derives 57 for the
    /// favourite, so the board prints 57 under a card printing 58: the pair now
    /// sums to 100 and the page still answers its one question twice.
    func testTheFavouriteSurvivesRoundingEvenWhenTheWireListsTheUnderdogFirst() throws {
        let p = TournamentHubPresentation(response: decode(Self.boardJSON(
            [(key: "shelton", probability: 0.425, rank: 2),
             (key: "zverev", probability: 0.575, rank: 1)],
            slateSides: [(key: "zverev", probability: 0.575),
                         (key: "shelton", probability: 0.425)])))

        let card = try XCTUnwrap(p.liveMatches.first)
        let board = try XCTUnwrap(p.boards.first)
        XCTAssertEqual(board.rows.map(\.name), ["zverev", "shelton"], "rank orders the list")
        XCTAssertEqual(
            board.rows.map(\.percentText), card.sides.map(\.percentText),
            "58 / 42 — the favourite keeps its own rounding and the derived "
            + "point lands on the underdog, whichever way the payload listed them")
        XCTAssertEqual(board.rows.map(\.percentText), ["58%", "42%"])
    }

    /// Two survivors summing to 0.80 means a third of the field is unpriced, not
    /// that a vig needs removing. Normalising here would invent twenty points,
    /// so `renderedDuelPercents` declines the pair and the rows round alone.
    func testTwoSurvivorsWhoAreNotAComplementPairAreLeftAlone() throws {
        let p = TournamentHubPresentation(response: decode(Self.boardJSON(
            [(key: "a", probability: 0.45, rank: 1), (key: "b", probability: 0.35, rank: 2)])))
        let board = try XCTUnwrap(p.boards.first)
        XCTAssertEqual(board.rows.map(\.percentText), ["45%", "35%"])
    }

    /// A row with no price is not a contender and is not given an integer: it
    /// keeps the em-dash. `?? 0` here would both print "<1%" over a price that
    /// never arrived AND make this a three-horse field that declines the pair.
    func testAnUnpricedBoardRowIsNotAContenderAndStillPrintsTheDash() throws {
        let p = TournamentHubPresentation(response: decode(Self.boardJSON(
            [(key: "zverev", probability: 0.575, rank: 1),
             (key: "shelton", probability: 0.425, rank: 2),
             (key: "unpriced", probability: nil, rank: 3)])))
        let board = try XCTUnwrap(p.boards.first)
        XCTAssertEqual(board.rows.map(\.percentText), ["58%", "42%", absentProbabilityMarker])
    }

    // MARK: - Results

    func testResultsAreNewestFirstAndBounded() throws {
        let p = try liveFixture()
        XCTAssertFalse(p.results.isEmpty)
        XCTAssertLessThanOrEqual(p.results.count, TournamentHubPresentation.resultsLimit)
        // The feed serves results OLDEST first. Passing them through unsorted put
        // a qualifying match from nine days earlier at the top of "Latest results".
        XCTAssertEqual(p.results.first?.winnerName, "Alexandra Eala")
    }

    func testARetirementIsLabelledAndNotPrintedAsAScoreline() throws {
        let p = try liveFixture()
        let retired = try XCTUnwrap(
            p.results.first { $0.completionNote == "Retired" },
            "the fixture carries one retirement on purpose")
        XCTAssertNotEqual(retired.completionNote, nil)
        let finals = p.results.filter { $0.completionNote == nil }
        XCTAssertFalse(finals.isEmpty, "an ordinary final carries no completion note")
    }

    // MARK: - #4142: a finished row says what the market made each side

    /// The denominator is asserted, not just the hits.
    ///
    /// "Some rows carry a prior" passes just as happily on a payload where one
    /// row does and nine do not. The fixture is four results of which exactly
    /// three were priced before play and one — the qualifying retirement — was
    /// not, so the test states 3 AND states 1, and a regression that drops
    /// priors moves one of the two numbers.
    func testAFinishedRowCarriesWhatTheMarketMadeEachSide() throws {
        let p = try liveFixture()
        XCTAssertEqual(p.results.count, 4, "the fixture's eligible denominator")

        let priced = p.results.filter { $0.winnerPrematchText != nil }
        XCTAssertEqual(
            priced.count, 3,
            "three main-draw results carry a prior on both sides in the fixture")
        XCTAssertEqual(
            p.results.filter { $0.winnerPrematchText == nil }.count, 1,
            "and the qualifying retirement carries none — the control")

        // The exact strings, because "not nil" would survive rendering the
        // loser's number against the winner's name.
        let eala = try XCTUnwrap(p.results.first { $0.winnerName == "Alexandra Eala" })
        XCTAssertEqual(eala.winnerPrematchText, "86%")
        XCTAssertEqual(eala.loserPrematchText, "14%")

        // And the underdog case Alex asked for: a winner the market had behind.
        let fritz = try XCTUnwrap(p.results.first { $0.winnerName == "Taylor Fritz" })
        XCTAssertEqual(fritz.winnerPrematchText, "86%")
        XCTAssertEqual(fritz.loserPrematchText, "14%")
    }

    /// A prior we do not have prints NOTHING — not an em-dash.
    ///
    /// `formatProbabilityOrDash` is the reflex on this surface and it is the
    /// wrong reflex here: an em-dash trailing a player's name on a finished row
    /// reads as a statement about the match. Notice 34 says leave the space
    /// empty and do not explain it, so the field is `nil` and the view omits
    /// the element.
    func testAnAbsentPriorPrintsNothingRatherThanADash() throws {
        let p = try liveFixture()
        let unpriced = try XCTUnwrap(
            p.results.first { $0.completionNote == "Retired" },
            "the qualifying retirement is the fixture's unpriced row")
        XCTAssertNil(unpriced.winnerPrematchText)
        XCTAssertNil(unpriced.loserPrematchText)
        XCTAssertNotEqual(unpriced.winnerPrematchText, absentProbabilityMarker)
    }

    /// The pair is rounded ONCE, together — a finished row cannot print 101.
    ///
    /// Every priced pair in the fixture happens to round cleanly, so asserting
    /// this on the fixture alone would pass without the rule existing. 0.505 /
    /// 0.495 is the case that separates them: rounded independently they are
    /// 51 and 50.
    func testThePrematchPairIsRoundedTogetherSoAFinishedRowCannotPrint101() {
        let p = TournamentHubPresentation(
            response: decode(Self.pricedResultJSON(winner: 0.505, loser: 0.495)))
        let row = p.results.first
        XCTAssertEqual(row?.winnerPrematchText, "51%")
        XCTAssertEqual(
            row?.loserPrematchText, "49%",
            "rounded on its own 0.495 prints 50, and 51 + 50 is the 101 this rule exists to stop")
    }

    // MARK: - #4134: `Next up` says WHICH DAY, not just a clock time

    /// The bug: three upcoming rows read "7:20 PM · 8:30 AM · 9:30 AM" and two
    /// of them were the next day.
    ///
    /// `now` is injected rather than read, so this asserts the branches instead
    /// of asserting whatever today happens to be (gotcha #44).
    func testNextUpNamesTheDayWhenAStartIsNotToday() throws {
        // ONE calendar for both halves. The day comparison and the strings are
        // not independent: `startTimeText` decides "is this today" with the
        // calendar it is handed, while the formatters render in the device's
        // zone. Handing it a zone the formatters do not share makes the two
        // disagree near midnight — which is a bug in a test that forces it, and
        // the reason production passes `.current`.
        let calendar = Calendar.current

        // Offset FIRST from a fixed anchor, then set the clock (gotcha #44):
        // an anchor that branches on today's date is not fixed.
        let anchor = try XCTUnwrap(calendar.date(from: DateComponents(
            timeZone: calendar.timeZone, year: 2026, month: 9, day: 8,
            hour: 19, minute: 0)))
        func at(dayOffset: Int, _ hour: Int, _ minute: Int) throws -> Date {
            let day = try XCTUnwrap(calendar.date(byAdding: .day, value: dayOffset, to: anchor))
            return try XCTUnwrap(calendar.date(
                bySettingHour: hour, minute: minute, second: 0, of: day))
        }
        func text(_ date: Date) -> String {
            TournamentHubPresentation.startTimeText(for: date, now: anchor, calendar: calendar)
        }

        // Today keeps the bare clock — the day is only worth a reader's
        // attention when it is not the one they are standing in.
        let todayLate = try at(dayOffset: 0, 21, 30)
        XCTAssertEqual(
            text(todayLate), startTimeFormatterTestMirror(todayLate),
            "a start later today is still just a time")

        let tomorrowMorning = try at(dayOffset: 1, 8, 30)
        XCTAssertTrue(
            text(tomorrowMorning).hasPrefix("Tomorrow "),
            "the 8:30 AM row that reads as this morning is tomorrow morning")
        XCTAssertTrue(
            text(tomorrowMorning).hasSuffix(startTimeFormatterTestMirror(tomorrowMorning)),
            "naming the day must not cost the time")

        // Later in the week: a weekday, which is shorter than a date and still
        // unambiguous inside seven days. Asserted against Foundation's own
        // symbol table rather than against the formatter under test, so this
        // cannot pass by agreeing with itself.
        let friday = try at(dayOffset: 3, 8, 30)
        let symbol = calendar.shortWeekdaySymbols[calendar.component(.weekday, from: friday) - 1]
        let fridayText = text(friday)
        XCTAssertTrue(fridayText.contains(symbol), "expected \(symbol) in \(fridayText)")
        XCTAssertFalse(fridayText.contains("Tomorrow"))

        // Past seven days a weekday would wrap around and start lying, so the
        // date has to appear instead.
        let far = try at(dayOffset: 12, 8, 30)
        let farText = text(far)
        XCTAssertFalse(farText.contains("Tomorrow"))
        XCTAssertFalse(
            farText.contains(
                calendar.shortWeekdaySymbols[calendar.component(.weekday, from: far) - 1]),
            "twelve days out is a date, not a weekday: \(farText)")
        XCTAssertTrue(farText.hasSuffix(startTimeFormatterTestMirror(far)))
    }

    /// #4134 REGRESSION — THE FORMATTER MUST NOT CONSULT THE REAL CLOCK AT ALL.
    ///
    /// `startTimeText` took `now` and then decided "Tomorrow" with
    /// `calendar.isDateInTomorrow(date)`, which is defined against the system
    /// clock. The test above could not see that on the day it was written —
    /// its anchor happened to BE the real today, so the injected `now` and the
    /// real clock agreed — and it went red, permanently, the moment the date
    /// rolled past midnight on 2026-09-09. A gate that only fails on certain
    /// calendar days is worse than no gate: it reds a module nobody touched and
    /// gets read as flake.
    ///
    /// So this asks the SAME relative question — "a start one day after now" —
    /// at anchors years either side of the real today. Every answer must be
    /// identical, because the answer is a function of `now` and nothing else.
    /// With `isDateInTomorrow` at most one anchor in this list can pass, on at
    /// most one day of the year; with the day-delta it passes every day.
    ///
    /// The far-past and far-future anchors are the point. A test that only ever
    /// anchors near today cannot distinguish an injected clock from a read one.
    func testTheStartTimeFormatterIsIndependentOfTheRealSystemClock() throws {
        let calendar = Calendar.current
        for year in [2019, 2024, 2026, 2031, 2044] {
            let anchor = try XCTUnwrap(calendar.date(from: DateComponents(
                timeZone: calendar.timeZone, year: year, month: 3, day: 14, hour: 19, minute: 0)))
            func offset(_ days: Int) throws -> Date {
                let day = try XCTUnwrap(calendar.date(byAdding: .day, value: days, to: anchor))
                return try XCTUnwrap(
                    calendar.date(bySettingHour: 8, minute: 30, second: 0, of: day))
            }
            func text(_ date: Date) -> String {
                TournamentHubPresentation.startTimeText(for: date, now: anchor, calendar: calendar)
            }

            let today = try offset(0)
            XCTAssertEqual(
                text(today), startTimeFormatterTestMirror(today),
                "anchored in \(year), a start on the anchor's own day is a bare time")
            XCTAssertTrue(
                text(try offset(1)).hasPrefix("Tomorrow "),
                "anchored in \(year), one day after `now` must read as tomorrow")
            XCTAssertFalse(
                text(try offset(3)).contains("Tomorrow"),
                "anchored in \(year), three days out is not tomorrow")
            XCTAssertFalse(
                text(try offset(-1)).contains("Tomorrow"),
                "anchored in \(year), yesterday is certainly not tomorrow")
        }
    }

    /// And the row a reader actually sees goes through it.
    ///
    /// The test above proves `startTimeText` is right; it does NOT prove
    /// anything calls it. Reverting `statusText` to `startTimeFormatter` left
    /// that test green — a guard for a function nothing reaches. This one runs
    /// the whole reduction and reads `upcomingMatches`, which is the string the
    /// card prints.
    ///
    /// The fixture's start is in 2027 so the assertion cannot depend on when
    /// the gate runs: no clock makes that today, so the row must name a day
    /// whatever "now" is.
    func testTheUpcomingRowAReaderSeesNamesItsDay() throws {
        let p = TournamentHubPresentation(
            response: decode(Self.scheduledSlateJSON(iso: "2027-06-15T16:30:00Z")))
        let row = try XCTUnwrap(p.upcomingMatches.first)
        let date = try XCTUnwrap(ISO8601DateFormatter().date(from: "2027-06-15T16:30:00Z"))

        XCTAssertNotEqual(
            row.statusText, startTimeFormatterTestMirror(date),
            "a start next June printed as a bare clock is #4134")
        XCTAssertTrue(
            row.statusText.hasSuffix(startTimeFormatterTestMirror(date)),
            "naming the day must not cost the time: \(row.statusText)")
    }

    /// The bare clock, formatted the way the row's time half is.
    ///
    /// Deliberately a local mirror and not a hook into the production
    /// formatter: these assertions are about the DAY the string names, and
    /// reaching into the file's private formatter would make the time half
    /// agree with itself by construction.
    private func startTimeFormatterTestMirror(_ date: Date) -> String {
        let f = DateFormatter()
        f.dateStyle = .none
        f.timeStyle = .short
        return "\(f.string(from: date)) \(clockZoneLabel(for: date))"
    }

    // MARK: - Event links: the second channel, and no dead chevrons

    func testFinishedMatchesLinkToAnEventPageWhenTheFeedResolvesThem() throws {
        let p = try liveFixture()
        let linked = p.results.filter { $0.eventId != nil }
        XCTAssertEqual(
            linked.count, 3,
            "the three main-draw finals resolve through `event_links.by_espn`")
        XCTAssertEqual(p.results.first?.eventId, 15300877)

        // And the one that does not resolve degrades rather than linking
        // nowhere: the qualifying retirement's ESPN id has no event row, and
        // `by_espn` reports 96 such ids for this tournament. Asserting the
        // linked count alone would pass just as happily if every row silently
        // lost its link.
        XCTAssertEqual(p.results.filter { $0.eventId == nil }.count, 1)
        XCTAssertNil(p.results.first { $0.completionNote == "Retired" }?.eventId)
    }

    func testLiveMatchesDoNotLinkWhenNothingResolvesThem() throws {
        let p = try liveFixture()
        // Today's slate carries `"event_id": null` and the hub resolves ESPN ids
        // for the finished list only, so no live row is tappable. Asserted rather
        // than assumed: when the server widens that call, this test goes red and
        // says so, instead of the app silently keeping a working link dark.
        XCTAssertTrue(p.liveMatches.allSatisfy { $0.eventId == nil })
    }

    func testAMatchWithAnEspnLinkResolvesThroughByEspn() {
        // The second channel, proven: same slate row, one `by_espn` entry added.
        let p = TournamentHubPresentation(response: decode(Self.linkedSlateJSON))
        XCTAssertEqual(p.liveMatches.first?.eventId, 15300835)
    }

    // MARK: - Boards

    func testBoardsAreRankedTrimmedAndAnnounceTheTrim() throws {
        let p = try liveFixture()
        XCTAssertEqual(p.boards.count, 2)
        let mens = try XCTUnwrap(p.boards.first { $0.id == "mens-singles" })
        XCTAssertEqual(mens.title, "Men's Singles")
        XCTAssertEqual(mens.rows.first?.name, "Carlos Alcaraz")
        XCTAssertLessThanOrEqual(mens.rows.count, TournamentHubPresentation.boardRowLimit)
        XCTAssertEqual(mens.rows.map(\.rank), Array(1...mens.rows.count))
        XCTAssertNil(mens.trimNote, "the fixture carries 5 rows, below the 6-row bound")
    }

    func testBoardMovementBelowAPointIsSuppressedRatherThanRoundedToZero() throws {
        let p = try liveFixture()
        let womens = try XCTUnwrap(p.boards.first { $0.id == "womens-singles" })
        let swiatek = try XCTUnwrap(womens.rows.first { $0.name == "Iga Swiatek" })
        // trend_delta -0.00125 → -0.125pp. "+0" reads as a measured non-move.
        XCTAssertNil(swiatek.deltaPoints)
        let sabalenka = try XCTUnwrap(womens.rows.first { $0.name == "Aryna Sabalenka" })
        XCTAssertEqual(try XCTUnwrap(sabalenka.deltaPoints), 1.425, accuracy: 0.001)
    }

    // MARK: - D27: an empty feed is labelled, not omitted

    func testEveryEmptySectionResolvesToASentence() {
        let p = TournamentHubPresentation(response: decode(Self.emptyJSON))

        XCTAssertTrue(p.liveMatches.isEmpty)
        XCTAssertEqual(p.liveEmptyNote, "No match is being played right now.")
        XCTAssertTrue(p.upcomingMatches.isEmpty)
        XCTAssertEqual(p.upcomingEmptyNote, "Nothing else is scheduled in the order of play.")
        XCTAssertTrue(p.results.isEmpty)
        XCTAssertEqual(p.resultsEmptyNote, "No completed matches yet.")
        XCTAssertTrue(p.boards.isEmpty)
        XCTAssertEqual(p.boardsEmptyNote, "Nobody has a probability to win the title yet.")
        XCTAssertEqual(
            p.wholePayloadEmptyNote,
            "The tournament feed returned nothing for this event.")
    }

    func testAPopulatedSectionCarriesNoEmptyNote() throws {
        let p = try liveFixture()
        XCTAssertNil(p.liveEmptyNote)
        XCTAssertNil(p.upcomingEmptyNote)
        XCTAssertNil(p.resultsEmptyNote)
        XCTAssertNil(p.boardsEmptyNote)
        XCTAssertNil(p.wholePayloadEmptyNote)
    }

    func testAnEmptyBracketSaysSoAndAPopulatedOneSaysSomethingElse() throws {
        // Production serves `{"mens-singles": [], "womens-singles": []}` today.
        XCTAssertEqual(
            try liveFixture().bracketNote,
            "No bracket yet — the tournament feed returned an empty draw.")

        let populated = TournamentHubPresentation(response: decode(Self.bracketJSON))
        XCTAssertEqual(
            populated.bracketNote,
            "The feed has a bracket; this screen doesn't draw it yet.")
    }

    // MARK: - Freshness

    func testPriceAgeIsTheServersOwnNumber() {
        // Never a device-clock difference: the copy is pinned without the test
        // branching on what time it runs (gotcha #44).
        XCTAssertEqual(
            TournamentHubPresentation.priceAgeNote(hours: 3.99),
            "Match probabilities last updated 4 hours ago.")
        XCTAssertEqual(
            TournamentHubPresentation.priceAgeNote(hours: 1.0),
            "Match probabilities last updated 1 hour ago.")
        XCTAssertEqual(
            TournamentHubPresentation.priceAgeNote(hours: 0.5),
            "Match probabilities last updated 30 minutes ago.")
        XCTAssertEqual(
            TournamentHubPresentation.priceAgeNote(hours: 0.0001),
            "Match probabilities updated just now.")
        XCTAssertNil(
            TournamentHubPresentation.priceAgeNote(hours: nil),
            "no reported age is not the same claim as fresh")
    }

    func testTheLivePayloadSurfacesItsFourHourOldPrices() throws {
        XCTAssertEqual(
            try liveFixture().priceAgeNote,
            "Match probabilities last updated 4 hours ago.",
            "eight matches were being played and the slate's newest observation "
            + "was four hours old; the screen must not hide that")
    }

    // MARK: - Status text

    func testStatusTextPrefersTheScoreboardDetailAndFallsBackHonestly() throws {
        let p = try liveFixture()
        XCTAssertTrue(p.liveMatches.contains { $0.statusText == "4th Set" })
        XCTAssertTrue(
            p.upcomingMatches.contains { $0.statusText == "Time TBD" },
            "a match whose start time is not set says so rather than inventing one")
    }

    // MARK: - Helpers

    private func decode(_ json: String) -> TournamentHubResponse {
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        // Force-try: these are literals in this file, and a broken literal is a
        // test bug that must fail loudly rather than degrade into an empty value.
        return try! decoder.decode(TournamentHubResponse.self, from: Data(json.utf8))
    }

    private static let emptyJSON = """
    {"slug": "us-open", "title": "US Open 2026", "subtitle": "Flushing Meadows",
     "slate": {"matches": [], "count": 0},
     "results": {"matches": [], "count": 0},
     "boards": [], "bracket": {}, "event_links": {"by_espn": {}}, "broadcasts": []}
    """

    private static let bracketJSON = """
    {"slug": "us-open", "title": "US Open 2026",
     "slate": {"matches": []}, "results": {"matches": []}, "boards": [],
     "bracket": {"mens-singles": [{"column": 1}, {"column": 2}]},
     "event_links": {"by_espn": {}}, "broadcasts": []}
    """

    private static let linkedSlateJSON = """
    {"slug": "us-open", "title": "US Open 2026",
     "slate": {"matches": [{
        "matchup_key": "espn:182735", "event_id": null, "priced": true,
        "draw_label": "Men's Singles", "round": "R64", "live_state": "in_progress",
        "status_detail": "3rd Set", "start_is_tbd": false,
        "sides": [
          {"entity_key": "a", "display_name": "Tristan Schoolkate", "probability": 0.118812},
          {"entity_key": "b", "display_name": "Flavio Cobolli", "probability": 0.881188}]}]},
     "results": {"matches": []}, "boards": [], "bracket": {},
     "event_links": {"by_espn": {"182735": 15300835}}, "broadcasts": []}
    """

    /// One upcoming match with a real start time, for the `Next up` row (#4134).
    private static func scheduledSlateJSON(iso: String) -> String {
        """
        {"slug": "us-open", "title": "US Open 2026",
         "slate": {"matches": [{
            "matchup_key": "espn:2", "priced": true, "live_state": "scheduled",
            "draw_label": "Men's Singles", "round": "R64",
            "scheduled_date": "\(iso)", "start_is_tbd": false,
            "sides": [
              {"entity_key": "a", "display_name": "A", "probability": 0.6},
              {"entity_key": "b", "display_name": "B", "probability": 0.4}]}]},
         "results": {"matches": []}, "boards": [], "bracket": {},
         "event_links": {"by_espn": {}}, "broadcasts": []}
        """
    }

    /// One finished match, both sides priced — for the pair-rounding rule the
    /// production fixture cannot exercise.
    private static func pricedResultJSON(winner: Double, loser: Double) -> String {
        """
        {"slug": "us-open", "title": "US Open 2026",
         "slate": {"matches": []},
         "results": {"matches": [{
            "matchup_key": "espn:1", "draw_label": "Men's Singles", "round": "R64",
            "winner_entity_key": "w", "score": "7-6, 7-6", "completion": "final",
            "completed_at": "2026-09-08T20:00:00Z",
            "players": [
              {"entity_key": "w", "display_name": "W", "is_winner": true,
               "prematch_probability": \(winner)},
              {"entity_key": "l", "display_name": "L", "is_winner": false,
               "prematch_probability": \(loser)}]}]},
         "boards": [], "bracket": {},
         "event_links": {"by_espn": {}}, "broadcasts": []}
        """
    }

    /// A title board with hand-chosen prices, optionally with the day's card
    /// above it pairing the same two players (#5893).
    ///
    /// The production fixture is a full draw and cannot reach any of this: its
    /// boards are multi-way fields, which is exactly the case the pair rule must
    /// NOT touch, so every board case that fires the rule is built here.
    private static func boardJSON(
        _ rows: [(key: String, probability: Double?, rank: Int)],
        slateSides: [(key: String, probability: Double)] = []
    ) -> String {
        let boardRows = rows.map { row in
            """
            {"entity_key": "\(row.key)", "display_name": "\(row.key)", "state": "live",
             "probability": \(row.probability.map { "\($0)" } ?? "null"), "rank": \(row.rank)}
            """
        }.joined(separator: ", ")

        let sides = slateSides.map {
            """
            {"entity_key": "\($0.key)", "display_name": "\($0.key)",
             "probability": \($0.probability)}
            """
        }.joined(separator: ", ")
        let slate = slateSides.isEmpty ? "" : """
        {"matchup_key": "espn:1", "priced": true, "live_state": "in_progress",
         "draw_label": "Men's Singles", "round": "F", "sides": [\(sides)]}
        """

        return """
        {"slug": "us-open", "title": "US Open 2026",
         "slate": {"matches": [\(slate)]},
         "results": {"matches": []},
         "boards": [{"draw": "mens-singles", "label": "Men's Singles",
                     "rows": [\(boardRows)]}],
         "bracket": {}, "event_links": {"by_espn": {}}, "broadcasts": []}
        """
    }

    private static func twoSidedJSON(homeProbability: Double, awayProbability: Double) -> String {
        """
        {"slug": "us-open", "title": "US Open 2026",
         "slate": {"matches": [{
            "matchup_key": "espn:1", "priced": true, "live_state": "in_progress",
            "draw_label": "Men's Singles", "round": "R64",
            "sides": [
              {"entity_key": "a", "display_name": "A", "probability": \(homeProbability)},
              {"entity_key": "b", "display_name": "B", "probability": \(awayProbability)}]}]},
         "results": {"matches": []}, "boards": [], "bracket": {},
         "event_links": {"by_espn": {}}, "broadcasts": []}
        """
    }
}
