import XCTest
@testable import Bain_Luck

@MainActor
final class DailyGameRoastTable14803Tests: XCTestCase {

    private func makeChanceCard(
        id: String,
        answer: Int,
        roastHigh: String = "{n} high {g}% vs {w}% ({d}).",
        roastLow: String = "{n} low {g}% vs {w}% ({d})."
    ) -> DailyGameCard12619 {
        DailyGameCard12619(
            id: id,
            kind: .chance,
            flavor: "straight",
            topic: "Sports",
            emoji: "🏀",
            prompt: "Synthetic club wins title \(id)",
            short: "Club \(id)",
            context: "Synthetic test fixture.",
            answer: answer,
            roastHigh: roastHigh,
            roastLow: roastLow
        )
    }

    private func makeTapCard(id: String) -> DailyGameCard12619 {
        DailyGameCard12619(
            id: id,
            kind: .side,
            flavor: "side",
            topic: "Sports",
            emoji: "⚽",
            prompt: "Tap card \(id)",
            short: "Tap \(id)",
            context: "Two-way tap.",
            answer: 70
        )
    }

    private func makePack(
        cards: [DailyGameCard12619],
        coinSliders: [Int?]? = nil
    ) -> DailyGamePack12619 {
        DailyGamePack12619(
            id: "pack-table-test",
            code: "TT",
            asOf: "2026-12-04T12:00:00Z",
            perRound: 5,
            steps: [DailyGameStepInfo12619(name: "Easy", how: "Tap")],
            coinTaps: nil,
            coinSliders: coinSliders,
            topics: ["Sports"],
            cards: cards
        )
    }

    func testCoinLineFiresForSoloUnnamedNamedAndThreePlusGroupAndSkipsWhenCloseOrIndividualFired() {
        // Card answer = 50, Coin starts at 50 (20 pts). Player misses by 10 (10 pts -> Coin leads by 10 >= 5, no far line).
        let c0 = makeChanceCard(id: "coin-0", answer: 50)
        let pack = makePack(cards: [c0])
        let coins = DailyGameRoast14803.coinGuesses(for: pack)

        let unnamedSolo = DailyGameRoast14803.roastFor(
            pack: pack,
            index: 0,
            players: [DailyGameRoastPlayer14803(name: "", guesses: [60])],
            coinGuesses: coins,
            previousWasTable: false
        )
        XCTAssertEqual(unnamedSolo?.rule, .coin)
        XCTAssertEqual(unnamedSolo?.text, "Pure Luck beat you on that one. It was not even listening.")

        let namedSolo = DailyGameRoast14803.roastFor(
            pack: pack,
            index: 0,
            players: [DailyGameRoastPlayer14803(name: "Sam Lee", guesses: [60])],
            coinGuesses: coins,
            previousWasTable: false
        )
        XCTAssertEqual(namedSolo?.rule, .coin)
        XCTAssertEqual(namedSolo?.text, "Pure Luck beat Sam on that one. It was not even listening.")

        let threePlayers = DailyGameRoast14803.roastFor(
            pack: pack,
            index: 0,
            players: [
                DailyGameRoastPlayer14803(name: "Sam Lee", guesses: [60]),
                DailyGameRoastPlayer14803(name: "Alex Chen", guesses: [62]),
                DailyGameRoastPlayer14803(name: "Quinn Park", guesses: [40]),
            ],
            coinGuesses: coins,
            previousWasTable: false
        )
        XCTAssertEqual(threePlayers?.rule, .coin)
        XCTAssertEqual(threePlayers?.text, "Pure Luck beat all of you on that one. It was not even listening.")

        // Lead < 5 (player at 54 = 16 pts vs Coin 20 pts -> delta 4) -> quiet nil.
        XCTAssertNil(
            DailyGameRoast14803.roastFor(
                pack: pack,
                index: 0,
                players: [DailyGameRoastPlayer14803(name: "Sam Lee", guesses: [54])],
                coinGuesses: coins,
                previousWasTable: false
            )
        )

        // When Coin is off (`coinGuesses == nil`) -> no coin line.
        XCTAssertNil(
            DailyGameRoast14803.roastFor(
                pack: pack,
                index: 0,
                players: [DailyGameRoastPlayer14803(name: "Sam Lee", guesses: [60])],
                coinGuesses: nil,
                previousWasTable: false
            )
        )

        // When an individual far line already fired (miss >= 20), far line wins over coin line.
        let farLine = DailyGameRoast14803.roastFor(
            pack: pack,
            index: 0,
            players: [DailyGameRoastPlayer14803(name: "Sam Lee", guesses: [80])],
            coinGuesses: coins,
            previousWasTable: false
        )
        XCTAssertEqual(farLine?.rule, .far)
        XCTAssertEqual(farLine?.text, "Sam high 80% vs 50% (30).")

        // Pure Luck house rows passed inside `players` are ignored as humans.
        XCTAssertNil(
            DailyGameRoast14803.roastFor(
                pack: pack,
                index: 0,
                players: [DailyGameRoastPlayer14803(name: "Pure Luck", guesses: [50])],
                coinGuesses: coins,
                previousWasTable: false
            )
        )
    }

    func testAllHighAndAllLowRequireAtLeastTwoHumansEachOffByFivePoints() {
        let card = makeChanceCard(id: "room", answer: 60)
        let pack = makePack(cards: [card])

        // Single player cannot trigger allHigh/allLow.
        XCTAssertNil(
            DailyGameRoast14803.roastFor(
                pack: pack,
                index: 0,
                players: [DailyGameRoastPlayer14803(name: "Sam", guesses: [70])],
                coinGuesses: nil,
                previousWasTable: false
            )
        )

        // Both >= 5 above answer (and < 20 miss so no far line) -> ALL_HIGH_LINE.
        let high = DailyGameRoast14803.roastFor(
            pack: pack,
            index: 0,
            players: [
                DailyGameRoastPlayer14803(name: "Sam", guesses: [65]),
                DailyGameRoastPlayer14803(name: "Quinn", guesses: [70]),
            ],
            coinGuesses: nil,
            previousWasTable: false
        )
        XCTAssertEqual(high?.rule, .allHigh)
        XCTAssertEqual(high?.text, DailyGameRoast14803.allHighLineText)

        // One player only 4 above -> quiet.
        XCTAssertNil(
            DailyGameRoast14803.roastFor(
                pack: pack,
                index: 0,
                players: [
                    DailyGameRoastPlayer14803(name: "Sam", guesses: [64]),
                    DailyGameRoastPlayer14803(name: "Quinn", guesses: [70]),
                ],
                coinGuesses: nil,
                previousWasTable: false
            )
        )

        // Both >= 5 below answer -> ALL_LOW_LINE.
        let low = DailyGameRoast14803.roastFor(
            pack: pack,
            index: 0,
            players: [
                DailyGameRoastPlayer14803(name: "Sam", guesses: [55]),
                DailyGameRoastPlayer14803(name: "Quinn", guesses: [50]),
            ],
            coinGuesses: nil,
            previousWasTable: false
        )
        XCTAssertEqual(low?.rule, .allLow)
        XCTAssertEqual(low?.text, DailyGameRoast14803.allLowLineText)
    }

    func testHotLineFiresOnlyWhenOnePlayerIsUniquelyClosestThreeCardsRunning() {
        // Card 2 has Sam above and Alex below so neither allHigh nor allLow triggers; both < 20 miss so no far line.
        let c0 = makeChanceCard(id: "h0", answer: 60)
        let c1 = makeChanceCard(id: "h1", answer: 60)
        let c2 = makeChanceCard(id: "h2", answer: 60)
        let pack = makePack(cards: [c0, c1, c2])

        let sam = DailyGameRoastPlayer14803(name: "Sam Lee", guesses: [59, 61, 61])
        let alex = DailyGameRoastPlayer14803(name: "Alex Chen", guesses: [52, 52, 52])

        let hot = DailyGameRoast14803.roastFor(
            pack: pack,
            index: 2,
            players: [sam, alex],
            coinGuesses: nil,
            previousWasTable: false
        )
        XCTAssertEqual(hot?.rule, .hot)
        XCTAssertEqual(hot?.text, "Sam has been the closest three cards running. Somebody check Sam’s phone.")
        XCTAssertEqual(hot?.names, ["Sam Lee"])

        // Tied on card 1 breaks the streak -> nil.
        let tiedAlex = DailyGameRoastPlayer14803(name: "Alex Chen", guesses: [52, 59, 52])
        XCTAssertNil(
            DailyGameRoast14803.roastFor(
                pack: pack,
                index: 2,
                players: [sam, tiedAlex],
                coinGuesses: nil,
                previousWasTable: false
            )
        )
    }

    func testRoastHistorySuppressesBackToBackTableLinesAndKeepsTapCardsSilent() {
        // Cards 0, 1, 2 would all emit ALL_HIGH_LINE alone; card 3 is a tap card.
        let c0 = makeChanceCard(id: "t0", answer: 50)
        let c1 = makeChanceCard(id: "t1", answer: 50)
        let c2 = makeChanceCard(id: "t2", answer: 50)
        let tap = makeTapCard(id: "tap")
        let pack = makePack(cards: [c0, c1, c2, tap])

        let players = [
            DailyGameRoastPlayer14803(name: "Sam", guesses: [56, 56, 56, 1]),
            DailyGameRoastPlayer14803(name: "Quinn", guesses: [58, 58, 58, 0]),
        ]

        let history = DailyGameRoast14803.roastHistory(
            pack: pack,
            upTo: 3,
            players: players,
            coinGuesses: nil
        )
        XCTAssertEqual(history.count, 4)
        XCTAssertEqual(history[0]?.rule, .allHigh)
        XCTAssertNil(history[1]) // suppressed because card 0 was a table line
        XCTAssertEqual(history[2]?.rule, .allHigh) // allowed again because card 1 was nil
        XCTAssertNil(history[3]) // tap card is always nil
    }

    func testBlock10PureLuckJokeUsesSameStoredOpponentGuessAsScoreAndRespectsLeadAndSuppression() {
        // Fixture 1 (`#15273` Block 10 acceptance): invented 55% answer, 65% player guess (10 pts),
        // stored 90% opponent guess (0 pts). Midpoint 50% would falsely score 15 pts and claim a
        // 5-pt Pure Luck win, so the joke must NOT fire.
        let card = makeChanceCard(id: "b10-0", answer: 55)
        let behindPack = makePack(cards: [card], coinSliders: [90])
        let behindScoreboard = DailyGameWinChanceA9.inPlayScoreboard(
            pack: behindPack,
            playerAnswers: [65],
            completedCount: 1,
            playerName: "Sam"
        )
        XCTAssertEqual(behindScoreboard?.playerPoints, 10)
        XCTAssertEqual(behindScoreboard?.pureLuckPoints, 0)

        let behindCoins = DailyGameRoast14803.coinGuesses(for: behindPack)
        XCTAssertEqual(behindCoins, [90])
        XCTAssertNil(
            DailyGameRoast14803.roastFor(
                pack: behindPack,
                index: 0,
                players: [DailyGameRoastPlayer14803(name: "Sam", guesses: [65])],
                coinGuesses: behindCoins,
                previousWasTable: false
            )
        )
        XCTAssertNil(
            DailyGameRoast14803.roastFor(
                pack: behindPack,
                index: 0,
                players: [DailyGameRoastPlayer14803(name: "Sam", guesses: [65])],
                coinGuesses: [nil],
                previousWasTable: false
            )
        )

        // Fixture 2: Pure Luck truly earns at least 5 more points (answer 55%, player 68% -> 7 pts,
        // stored opponent guess 52% -> 17 pts; player miss 13 < 20 so no individual far line).
        let aheadPack = makePack(cards: [card], coinSliders: [52])
        let aheadScoreboard = DailyGameWinChanceA9.inPlayScoreboard(
            pack: aheadPack,
            playerAnswers: [68],
            completedCount: 1,
            playerName: "Sam"
        )
        XCTAssertEqual(aheadScoreboard?.playerPoints, 7)
        XCTAssertEqual(aheadScoreboard?.pureLuckPoints, 17)

        let aheadCoins = DailyGameRoast14803.coinGuesses(for: aheadPack)
        XCTAssertEqual(aheadCoins, [52])
        let coinLine = DailyGameRoast14803.roastFor(
            pack: aheadPack,
            index: 0,
            players: [DailyGameRoastPlayer14803(name: "Sam", guesses: [68])],
            coinGuesses: aheadCoins,
            previousWasTable: false
        )
        XCTAssertEqual(coinLine?.rule, .coin)
        XCTAssertEqual(coinLine?.text, "Pure Luck beat Sam on that one. It was not even listening.")

        // Fixture 3: the available joke is suppressed after a previous table joke (`previousWasTable == true`).
        XCTAssertNil(
            DailyGameRoast14803.roastFor(
                pack: aheadPack,
                index: 0,
                players: [DailyGameRoastPlayer14803(name: "Sam", guesses: [68])],
                coinGuesses: aheadCoins,
                previousWasTable: true
            )
        )

        let prevTableCard = makeChanceCard(id: "b10-prev", answer: 55)
        let chainedPack = makePack(cards: [prevTableCard, card], coinSliders: [52, 52])
        let history = DailyGameRoast14803.roastHistory(
            pack: chainedPack,
            upTo: 1,
            players: [DailyGameRoastPlayer14803(name: "Sam", guesses: [68, 68])],
            coinGuesses: DailyGameRoast14803.coinGuesses(for: chainedPack)
        )
        XCTAssertEqual(history.count, 2)
        XCTAssertEqual(history[0]?.rule, .coin)
        XCTAssertNil(history[1])
    }
}
