import XCTest
import SwiftUI
@testable import Bain_Luck

#if os(iOS)
import UIKit
import Vision
#endif

/// `#14973` / `#14919` — Native Oddly Fun Showdown tests:
/// bank loading + error recovery, setup bounds & name trimming, deterministic
/// 10-card round (misses, standings order, `>= 3` chance delta gate, winner & tie,
/// unseen-first dedup across rounds), and `390pt` default + `.accessibility5` layout verification.
@MainActor
final class Showdown14973Tests: XCTestCase {

    // MARK: - Helpers

    private func makeBank(count: Int = 14) -> [RodeoCard14919] {
        let topics = RodeoTopic14919.allCases
        return (0..<count).map { idx in
            let num = idx + 1
            return RodeoCard14919(
                id: "sd-\(num)",
                cardId: num,
                marketId: 1000 + num,
                outcomeId: 2000 + num,
                topic: topics[idx % topics.count],
                prompt: idx == 3
                    ? "Will an NBA player score 70+ points in a regular-season game this winter?"
                    : "Synthetic card prompt #\(num) stays crisp and readable on iPhone.",
                sub: idx == 3
                    ? "Made-up example card · regular season"
                    : "One sentence of made-up context for synthetic card #\(num).",
                answer: [35, 61, 48, 61, 72, 24, 55, 81, 19, 64, 42, 77, 30, 68][idx % 14]
            )
        }
    }

    private func makeIsolatedDefaults() -> (UserDefaults, String) {
        let suite = "Showdown14973Tests-\(UUID().uuidString)"
        let defaults = UserDefaults(suiteName: suite)!
        defaults.removePersistentDomain(forName: suite)
        return (defaults, suite)
    }

    private func fixedRNG(_ value: Double = 0.25) -> () -> Double {
        { value }
    }

    func testClosingShowdownKeepsTheDealGuessesAndRevealsUntilTheRoundEnds() async throws {
        let (defaults, suite) = makeIsolatedDefaults()
        defer { defaults.removePersistentDomain(forName: suite) }
        let store = ShowdownSeenStore14973(defaults: defaults)
        let first = ShowdownViewModel14973(
            randomSource: fixedRNG(),
            winChanceRounds: 5,
            seenStore: store,
            initialBank: makeBank()
        )
        first.addPlayer()
        first.updateTypedName(at: 2, value: "Maya")
        first.startRound()
        first.setGuess(38, forSeat: 2)
        first.revealCurrentCard()

        func reopen() -> ShowdownViewModel14973 {
            ShowdownViewModel14973(
                cardsFetcher: { throw URLError(.notConnectedToInternet) },
                randomSource: fixedRNG(),
                winChanceRounds: 5,
                seenStore: store
            )
        }

        let revealed = reopen()
        await revealed.loadIfNeeded()
        XCTAssertEqual(revealed.phase, .reveal)
        XCTAssertEqual(revealed.cards.map(\.id), first.cards.map(\.id))
        XCTAssertEqual(revealed.history, first.history)
        XCTAssertEqual(revealed.secondHistory, first.secondHistory)
        XCTAssertEqual(revealed.saidGuessesBySeat, first.saidGuessesBySeat)
        XCTAssertEqual(revealed.seats, first.seats)
        guard revealed.phase == .reveal else { return }

        revealed.advanceAfterReveal()
        revealed.setGuess(73, forSeat: 1)
        let midway = reopen()
        XCTAssertEqual(midway.phase, .guess)
        XCTAssertEqual(midway.currentIndex, 1)
        XCTAssertEqual(midway.guessValue(forSeat: 1), 73)
        XCTAssertEqual(midway.typedNames.last, "Maya")
        for _ in 1..<ShowdownRules14919.cardsPerRound {
            midway.revealCurrentCard()
            midway.advanceAfterReveal()
        }
        XCTAssertEqual(midway.phase, .final)
        XCTAssertEqual(reopen().phase, .loading, "Finishing clears the saved round.")
    }

    // MARK: - Bank Loading & Error Recovery

    func testLoadBankTransitionsToSetupAndHandles503Retry() async {
        let (defaults, suite) = makeIsolatedDefaults()
        defer { defaults.removePersistentDomain(forName: suite) }

        let bank = makeBank(count: 14)
        var shouldFail = true
        let vm = ShowdownViewModel14973(
            cardsFetcher: {
                if shouldFail {
                    throw APIError.httpError(statusCode: 503, body: #"{"detail":"Rodeo card bank unavailable."}"#)
                }
                return RodeoCardsResponse14919(
                    cards: bank,
                    readAt: "2026-12-07T07:00:00+00:00",
                    count: bank.count,
                    byTopic: [:],
                    minPercent: 5,
                    maxPercent: 95,
                    readyForSwitch: true
                )
            },
            randomSource: fixedRNG(),
            winChanceRounds: 100,
            seenStore: ShowdownSeenStore14973(defaults: defaults)
        )

        XCTAssertEqual(vm.phase, .loading)
        await vm.loadIfNeeded()
        XCTAssertEqual(vm.phase, .failed("Server is temporarily unavailable. Try again in a moment."))

        shouldFail = false
        await vm.loadBank()
        XCTAssertEqual(vm.phase, .setup)
        XCTAssertEqual(vm.bank.count, 14)
        XCTAssertEqual(vm.readAt, "2026-12-07T07:00:00+00:00")
        XCTAssertEqual(
            vm.numbersReadLine,
            "The numbers on these cards were read at 11:00 PM PT on Sun Dec 6."
        )
    }

    func testLoadBankWithFewerThanTenCardsFailsGracefully() async {
        let (defaults, suite) = makeIsolatedDefaults()
        defer { defaults.removePersistentDomain(forName: suite) }

        let smallBank = makeBank(count: 6)
        let vm = ShowdownViewModel14973(
            cardsFetcher: {
                RodeoCardsResponse14919(
                    cards: smallBank,
                    readAt: "2026-12-07T07:00:00+00:00",
                    count: smallBank.count,
                    byTopic: [:],
                    minPercent: 5,
                    maxPercent: 95,
                    readyForSwitch: false
                )
            },
            winChanceRounds: 100,
            seenStore: ShowdownSeenStore14973(defaults: defaults)
        )

        await vm.loadIfNeeded()
        XCTAssertEqual(vm.phase, .failed(ShowdownCopy14973.notEnoughCardsMessage))
    }

    func testChanceArrowsMatchThePercentagesPlayersActuallySaw() throws {
        let (defaults, suite) = makeIsolatedDefaults()
        defer { defaults.removePersistentDomain(forName: suite) }
        var state: UInt64 = 13
        let vm = ShowdownViewModel14973(
            randomSource: {
                state = (1_664_525 &* state &+ 1_013_904_223) & 0xffff_ffff
                return Double(state) / 4_294_967_296
            },
            winChanceRounds: 43,
            seenStore: ShowdownSeenStore14973(defaults: defaults),
            initialBank: makeBank()
        )
        vm.addPlayer()
        vm.startRound()
        for index in 0..<9 {
            let previous = vm.seats.indices.compactMap(vm.displayedChance(forSeat:))
            let previousSecond = vm.seats.indices.compactMap(vm.displayedSecondChance(forSeat:))
            if index > 0 {
                vm.advanceAfterReveal()
            }
            vm.setGuess(30 + index * 2, forSeat: 0)
            vm.setGuess(89 - index, forSeat: 1)
            vm.revealCurrentCard()
            for seat in vm.seats.indices {
                let change = try XCTUnwrap(vm.displayedChance(forSeat: seat)) - previous[seat]
                XCTAssertEqual(
                    vm.chanceDelta(forSeat: seat),
                    change,
                    "1st card \(index + 1), seat \(seat + 1)"
                )
                let secondChange = try XCTUnwrap(vm.displayedSecondChance(forSeat: seat)) - previousSecond[seat]
                XCTAssertEqual(
                    vm.secondChanceDelta(forSeat: seat),
                    secondChange,
                    "2nd card \(index + 1), seat \(seat + 1)"
                )
            }
        }
    }

    // MARK: - Setup Player Bounds & Naming

    func testEveryHumanAndHouseSeatHasADistinctReadableName() {
        let (defaults, suite) = makeIsolatedDefaults()
        defer { defaults.removePersistentDomain(forName: suite) }
        let vm = ShowdownViewModel14973(
            randomSource: fixedRNG(),
            winChanceRounds: 1,
            seenStore: ShowdownSeenStore14973(defaults: defaults),
            initialBank: makeBank()
        )
        for _ in 0..<4 { vm.addPlayer() }
        for (index, name) in ["Player 2", "  ", "Sam", "sam", "Pure Luck", "Rin"].enumerated() {
            vm.updateTypedName(at: index, value: name)
        }
        vm.startRound()
        let labels = vm.standingsRows.map(\.name)
        XCTAssertEqual(labels.count, 7)
        XCTAssertEqual(Set(labels.map { $0.lowercased() }).count, 7)
        XCTAssertEqual(labels.first, "Player 2")
        XCTAssertEqual(labels.last, "Pure Luck")
        XCTAssertTrue(labels.contains("Rin"))
        for _ in 0..<ShowdownRules14919.cardsPerRound {
            vm.revealCurrentCard()
            vm.advanceAfterReveal()
        }
        XCTAssertEqual(Set(vm.roundWinners.map { $0.lowercased() }).count, vm.roundWinners.count)
    }

    func testSetupPlayerBoundsAndNameClamping() {
        let (defaults, suite) = makeIsolatedDefaults()
        defer { defaults.removePersistentDomain(forName: suite) }

        let vm = ShowdownViewModel14973(
            seenStore: ShowdownSeenStore14973(defaults: defaults),
            initialBank: makeBank(count: 12)
        )
        XCTAssertEqual(vm.phase, .setup)
        XCTAssertEqual(vm.typedNames.count, 2)
        XCTAssertTrue(vm.canAddPlayer)
        XCTAssertTrue(vm.canRemovePlayer)

        vm.removeLastPlayer()
        XCTAssertEqual(vm.typedNames.count, 1)
        XCTAssertFalse(vm.canRemovePlayer)
        vm.removeLastPlayer()
        XCTAssertEqual(vm.typedNames.count, 1)

        for _ in 0..<8 {
            vm.addPlayer()
        }
        XCTAssertEqual(vm.typedNames.count, ShowdownRules14919.maxPlayers)
        XCTAssertFalse(vm.canAddPlayer)

        vm.updateTypedName(at: 0, value: "AlexanderBainExtraLong")
        XCTAssertEqual(vm.typedNames[0].count, ShowdownRules14919.maxNameLength)
    }

    // MARK: - Full Round Flow, Standings & Unseen-First Dedup

    func testFullTenCardRoundComputesStandingsWinnersAndDedup() {
        let (defaults, suite) = makeIsolatedDefaults()
        defer { defaults.removePersistentDomain(forName: suite) }

        var rngState: UInt64 = 42
        let lcg: () -> Double = {
            rngState = (rngState &* 1664525 &+ 1013904223) & 0xFFFFFFFF
            return Double(rngState) / 4294967296.0
        }

        let bank = makeBank(count: 20)
        let store = ShowdownSeenStore14973(defaults: defaults)
        let vm = ShowdownViewModel14973(
            randomSource: lcg,
            winChanceRounds: 200,
            seenStore: store,
            initialBank: bank
        )

        vm.updateTypedName(at: 0, value: "  Maya  ")
        vm.updateTypedName(at: 1, value: "   ") // falls back to Player 2
        vm.startRound()

        XCTAssertEqual(vm.phase, .guess)
        XCTAssertEqual(vm.humanPlayerCount, 2)
        XCTAssertEqual(vm.seats.map(\.name), ["Maya", "Player 2", "Pure Luck"])
        XCTAssertEqual(vm.cards.count, ShowdownRules14919.cardsPerRound)
        XCTAssertTrue(vm.showBoardInPlay)
        XCTAssertNil(vm.chanceDelta(forSeat: 0))
        XCTAssertEqual(store.loadSeenIds(), [vm.cards[0].id])
        XCTAssertTrue(vm.hasTenUnseenAfterRound)

        let round1Ids = Set(vm.cards.map(\.id))

        for cardIdx in 0..<ShowdownRules14919.cardsPerRound {
            XCTAssertEqual(vm.phase, .guess)
            XCTAssertEqual(vm.currentIndex, cardIdx)
            XCTAssertEqual(store.loadSeenIds(), Array(vm.cards.prefix(cardIdx + 1)).map(\.id))
            let answer = vm.cards[cardIdx].answer
            // Seat 0 hits within 1%; Seat 1 misses wide; clamped within 1...99.
            vm.setGuess(max(1, min(99, answer + 1)), forSeat: 0)
            vm.setGuess(answer > 50 ? 5 : 95, forSeat: 1)
            vm.revealCurrentCard()

            XCTAssertEqual(vm.phase, .reveal)
            XCTAssertTrue(vm.showBoardInPlay)
            XCTAssertNotNil(vm.saidGuessesBySeat)
            vm.advanceAfterReveal()
        }

        XCTAssertEqual(vm.phase, .final)
        XCTAssertEqual(vm.roundWinners, ["Maya"])
        XCTAssertFalse(vm.cardsRemainForBoard)
        XCTAssertEqual(vm.displayedChance(forSeat: 0), 100)

        // Playing again with 20 cards and 10 seen deals the remaining 10 unseen cards first.
        vm.startRound()
        let round2Ids = Set(vm.cards.map(\.id))
        XCTAssertTrue(round1Ids.isDisjoint(with: round2Ids))
        XCTAssertFalse(vm.hasTenUnseenAfterRound)

        // Returning to setup preserves typed names without wiping bank.
        vm.returnToSetup()
        XCTAssertEqual(vm.phase, .setup)
    }

    func testTheDisplayedChancesTotalOneHundredAtTwoThreeAndSixPlayerTables() {
        for count in [2, 3, 6] {
            let (defaults, suite) = makeIsolatedDefaults()
            defer { defaults.removePersistentDomain(forName: suite) }
            let vm = ShowdownViewModel14973(
                randomSource: fixedRNG(),
                winChanceRounds: 1,
                seenStore: ShowdownSeenStore14973(defaults: defaults),
                initialBank: makeBank()
            )
            while vm.typedNames.count < count { vm.addPlayer() }
            vm.startRound()
            vm.revealCurrentCard()
            let shown = vm.seats.indices.compactMap(vm.displayedChance(forSeat:))
            let shownSecond = vm.seats.indices.compactMap(vm.displayedSecondChance(forSeat:))
            XCTAssertEqual(shown.count, count + 1)
            // Under Call 292, equal human seats at a table never split to force 100.
            XCTAssertEqual(Set(shown.dropLast()).count, 1, "Equal humans must tie on 1st at \(count)-player table: \(shown)")
            XCTAssertTrue(shown.allSatisfy { (1...99).contains($0) })
            XCTAssertEqual(shownSecond.count, count + 1)
            XCTAssertEqual(Set(shownSecond.dropLast()).count, 1, "Equal humans must tie on 2nd at \(count)-player table: \(shownSecond)")
            XCTAssertTrue(shownSecond.allSatisfy { (1...99).contains($0) })

            // Distinct-chance tables at the same sizes (count + 1 seats) total 100.
            let step = 100.0 / Double(count + 1)
            let distinct = (0..<(count + 1)).map { idx in
                step + (Double(idx) - Double(count) / 2.0) * 1.13
            }
            let adjusted = ShowdownRules14919.displayedChances(distinct, cardsRemain: true)
            XCTAssertEqual(adjusted.count, count + 1)
            XCTAssertEqual(adjusted.reduce(0, +), 100, "Distinct \(count + 1)-seat table must total 100: \(adjusted)")
            XCTAssertTrue(adjusted.allSatisfy { (1...99).contains($0) })
        }
    }

    func testEqualHumanSeatsGetIdenticalWinAndPlaceChances() {
        var state: UInt64 = 55
        let rng: () -> Double = {
            state = (1_664_525 &* state &+ 1_013_904_223) & 0xffff_ffff
            return Double(state) / 4_294_967_296
        }
        let seats = [
            ShowdownSeat14919(name: "Player 1", misses: Array(repeating: 3, count: 9), isLuck: false),
            ShowdownSeat14919(name: "Player 2", misses: Array(repeating: 3, count: 9), isLuck: false),
            ShowdownSeat14919(name: ShowdownRules14919.pureLuck, misses: Array(repeating: 35, count: 9), isLuck: true),
        ]
        let probs = ShowdownRules14919.winChances(seats: seats, remaining: 1, pool: [0], random: rng, rounds: 4000)
        XCTAssertEqual(probs[0], probs[1])
        XCTAssertEqual(ShowdownRules14919.shownChance(percent: probs[0], cardsRemain: true), 50)
        XCTAssertEqual(ShowdownRules14919.shownChance(percent: probs[1], cardsRemain: true), 50)

        let places = ShowdownRules14919.placeChancesByCards(seats: seats, remaining: 1, answers: [50], random: rng, rounds: 4000)
        XCTAssertEqual(places.first[0], places.first[1])
        XCTAssertEqual(places.second[0], places.second[1])
    }

    func testSignedChanceChangesFormatZeroPositiveAndNegativeWithoutSuppression() {
        XCTAssertEqual(ShowdownCopy14973.chanceDeltaLabel(5), "+5")
        XCTAssertEqual(ShowdownCopy14973.chanceDeltaLabel(1), "+1")
        XCTAssertEqual(ShowdownCopy14973.chanceDeltaLabel(0), "0")
        XCTAssertEqual(ShowdownCopy14973.chanceDeltaLabel(-4), "-4")
        XCTAssertEqual(ShowdownCopy14973.standingsDuringGuessTitle(completedCount: 0), "Before card 1")
    }

    // MARK: - Render Verification (390pt Default + AX5)

    #if os(iOS)
    func testShowdown390DefaultAndAccessibility5RendersHaveNoClipping() throws {
        let (defaults, suite) = makeIsolatedDefaults()
        defer { defaults.removePersistentDomain(forName: suite) }

        let bank = makeBank(count: 14)

        // 1) Setup phase (390pt default)
        let setupVM = ShowdownViewModel14973(
            winChanceRounds: 100,
            seenStore: ShowdownSeenStore14973(defaults: defaults),
            initialBank: bank
        )
        setupVM.updateTypedName(at: 0, value: "Maya")
        setupVM.updateTypedName(at: 1, value: "Devon")
        try renderAndVerify(
            view: ShowdownView14973(viewModel: setupVM),
            fileName: "showdown-setup-default-390.png",
            dynamicType: .large,
            height: 844,
            expectedWords: [
                "Who is playing?",
                "Deal ten cards",
                "whole number from 0 to 100",
                "never sees the answer",
            ],
            forbiddenWords: ["stay on this device"]
        )

        // 2) Guess phase on Card 4 with Standings (Drawing 4 parity) — default + AX5
        var renderRngState: UInt64 = 17
        let renderLcg: () -> Double = {
            renderRngState = (renderRngState &* 1664525 &+ 1013904223) & 0xFFFFFFFF
            return Double(renderRngState) / 4294967296.0
        }
        let guessVM = ShowdownViewModel14973(
            randomSource: renderLcg,
            winChanceRounds: 400,
            seenStore: ShowdownSeenStore14973(defaults: defaults),
            initialBank: bank
        )
        guessVM.updateTypedName(at: 0, value: "Maya")
        guessVM.updateTypedName(at: 1, value: "Devon")
        guessVM.startRound()
        for cardIdx in 0..<3 {
            let answer = guessVM.cards[cardIdx].answer
            guessVM.setGuess(max(1, min(99, answer + 8)), forSeat: 0)
            guessVM.setGuess(max(1, min(99, answer - 10)), forSeat: 1)
            guessVM.revealCurrentCard()
            guessVM.advanceAfterReveal()
        }
        guessVM.setGuess(68, forSeat: 0)
        guessVM.setGuess(42, forSeat: 1)

        try renderAndVerify(
            view: ShowdownView14973(viewModel: guessVM),
            fileName: "showdown-guess-default-390.png",
            dynamicType: .large,
            height: 1020,
            expectedWords: ["Card 4 of 10", "Maya", "Devon", "Pure Luck", "Show the world", "+1"],
            forbiddenWords: ["stay on this device"],
            expectedAccessibilityLabelCounts: [
                "Down 1": 2,
                "Up 1": 2,
            ]
        )
        try renderAndVerify(
            view: ShowdownView14973(viewModel: guessVM),
            fileName: "showdown-guess-ax5-390.png",
            dynamicType: .accessibility5,
            height: 1450,
            expectedWords: ["Card 4 of 10", guessVM.currentCard?.topic.rawValue ?? "Sports", "Synthetic"]
        )

        // 3) Reveal phase on Card 4 (Drawing 5 parity) — default + AX5
        let card4Answer = guessVM.cards[3].answer
        guessVM.setGuess(max(1, min(99, card4Answer + 2)), forSeat: 0)
        guessVM.setGuess(card4Answer > 50 ? 12 : 88, forSeat: 1)
        guessVM.revealCurrentCard()
        try renderAndVerify(
            view: ShowdownView14973(viewModel: guessVM),
            fileName: "showdown-reveal-default-390.png",
            dynamicType: .large,
            height: 980,
            expectedWords: ["Next card", "AFTER CARD 4", "CARDS", "CHANCE", "won", "Smaller miss is better: closest wins each card"]
        )
        try renderAndVerify(
            view: ShowdownStandingsBoardView14973(
                title: ShowdownCopy14973.standingsAfterRevealTitle(cardNumber: 4),
                rows: guessVM.cardStandings,
                said: guessVM.saidGuessesBySeat,
                cardsRemain: true,
                showSecond: guessVM.showSecondChanceColumn,
                displayedChance: { guessVM.displayedChance(forSeat: $0) },
                chanceDelta: { guessVM.chanceDelta(forSeat: $0) },
                displayedSecondChance: { guessVM.displayedSecondChance(forSeat: $0) },
                secondChanceDelta: { guessVM.secondChanceDelta(forSeat: $0) }
            )
            .padding(16),
            fileName: "showdown-board-ax5-390.png",
            dynamicType: .accessibility5,
            height: 2200,
            expectedWords: ["AFTER CARD 4", "Maya", "Cards:", "won", "Smaller miss is better: closest wins each card", "Chance 1st:", "Chance 2nd:", "Pure Luck"]
        )

        // 4) Final phase
        for cardIdx in 3..<ShowdownRules14919.cardsPerRound {
            if cardIdx > 3 {
                guessVM.setGuess(62, forSeat: 0)
                guessVM.setGuess(40, forSeat: 1)
                guessVM.revealCurrentCard()
            }
            guessVM.advanceAfterReveal()
        }
        try renderAndVerify(
            view: ShowdownView14973(viewModel: guessVM),
            fileName: "showdown-final-default-390.png",
            dynamicType: .large,
            height: 1180,
            expectedWords: [
                "FINAL STANDINGS",
                "Same players",
                "Change players",
                "Chance of winning, card by card",
                "Our estimate after each card",
                "Maya",
                "Devon",
                "Pure Luck",
            ],
            expectedAccessibilityWords: ["1 to 2", "10 to 11"],
            forbiddenWords: ["stay on this device"]
        )
        if let chartModel = guessVM.endChartModel {
            try renderAndVerify(
                view: ShowdownWinChanceChart15315(model: chartModel).padding(16),
                fileName: "showdown-end-chart-default-390.png",
                dynamicType: .large,
                height: 360,
                expectedWords: [
                    "Chance of winning, card by card",
                    "Our estimate after each card",
                    "Maya",
                    "Devon",
                    "Pure Luck",
                    "start",
                    "card 5",
                    "card 10",
                ]
            )
        }
    }

    func testStep5EndChartBuildsTenPointsPerSeatAndHidesBeforeFinal() throws {
        let (defaults, suite) = makeIsolatedDefaults()
        defer { defaults.removePersistentDomain(forName: suite) }

        let vm = ShowdownViewModel14973(
            randomSource: fixedRNG(0.31),
            winChanceRounds: 150,
            seenStore: ShowdownSeenStore14973(defaults: defaults),
            initialBank: makeBank(count: 14)
        )
        vm.updateTypedName(at: 0, value: "Maya")
        vm.updateTypedName(at: 1, value: "Devon")
        vm.startRound()

        XCTAssertNil(vm.endChartModel)

        for cardIdx in 0..<ShowdownRules14919.cardsPerRound {
            XCTAssertNil(vm.endChartModel)
            let answer = vm.cards[cardIdx].answer
            vm.setGuess(max(1, min(99, answer + 2)), forSeat: 0)
            vm.setGuess(answer > 50 ? 10 : 90, forSeat: 1)
            vm.revealCurrentCard()
            XCTAssertNil(vm.endChartModel)
            vm.advanceAfterReveal()
        }

        XCTAssertEqual(vm.phase, .final)
        let chart = try XCTUnwrap(vm.endChartModel)
        XCTAssertEqual(chart.cardCount, ShowdownRules14919.cardsPerRound)
        XCTAssertEqual(chart.series.count, 3)
        XCTAssertEqual(chart.series.map(\.seatIndex), vm.cardStandings.map(\.seat))

        let expectedSnapshots = vm.history
        XCTAssertEqual(expectedSnapshots.count, ShowdownRules14919.cardsPerRound + 1)

        for series in chart.series {
            XCTAssertEqual(series.points.count, ShowdownRules14919.cardsPerRound + 1)
            XCTAssertEqual(series.points.map(\.cardNumber), Array(0...ShowdownRules14919.cardsPerRound))
            for (idx, point) in series.points.enumerated() {
                XCTAssertEqual(point.value, expectedSnapshots[idx][series.seatIndex], accuracy: 1e-9)
            }
        }

        // Order follows cardStandings (Decision 743: A final standings), even when
        // the winner on cards has a higher total miss than second place.
        let syntheticSeats = [
            ShowdownSeat14919(name: "Eli", misses: [5, 5, 5, 2], isLuck: false),
            ShowdownSeat14919(name: "Tessa", misses: [1, 1, 1, 45], isLuck: false),
            ShowdownSeat14919(name: ShowdownRules14919.pureLuck, misses: [20, 20, 20, 20], isLuck: true),
        ]
        let orderedChart = try XCTUnwrap(
            ShowdownWinChanceChartModel15315.build(
                seats: syntheticSeats,
                history: [[33, 34, 33], [10, 80, 10]]
            )
        )
        XCTAssertEqual(orderedChart.series.map(\.name), ["Tessa", "Eli", ShowdownRules14919.pureLuck])
    }

    func testStep2MinusOneAndPlusOneClampingAndBounds() {
        let (defaults, suite) = makeIsolatedDefaults()
        defer { defaults.removePersistentDomain(forName: suite) }

        let vm = ShowdownViewModel14973(
            randomSource: fixedRNG(),
            winChanceRounds: 100,
            seenStore: ShowdownSeenStore14973(defaults: defaults),
            initialBank: makeBank(count: 14)
        )
        vm.updateTypedName(at: 0, value: "Maya")
        vm.updateTypedName(at: 1, value: "Devon")
        vm.startRound()

        vm.setGuess(42, forSeat: 0)
        vm.setGuess(vm.guessValue(forSeat: 0) + 1, forSeat: 0)
        XCTAssertEqual(vm.guessValue(forSeat: 0), 43)
        vm.setGuess(vm.guessValue(forSeat: 0) - 1, forSeat: 0)
        XCTAssertEqual(vm.guessValue(forSeat: 0), 42)

        vm.setGuess(1, forSeat: 0)
        vm.setGuess(vm.guessValue(forSeat: 0) - 1, forSeat: 0)
        XCTAssertEqual(vm.guessValue(forSeat: 0), 1)

        vm.setGuess(99, forSeat: 0)
        vm.setGuess(vm.guessValue(forSeat: 0) + 1, forSeat: 0)
        XCTAssertEqual(vm.guessValue(forSeat: 0), 99)
    }

    func testItem7DropsPlaceholderCardsFromBankAndReplacesInvalidCardInSavedRound15868() async throws {
        let (defaults, suite) = makeIsolatedDefaults()
        defer { defaults.removePersistentDomain(forName: suite) }

        let badPrompts = ["<empty>", "TBD", "N/A", "--- none ---", "\u{115F}\u{3164}\u{200B}"]
        let badCards = badPrompts.enumerated().map { idx, text in
            RodeoCard14919(
                id: "bad-\(idx)",
                topic: .sports,
                prompt: text,
                sub: "empty sub",
                answer: 50
            )
        }
        let goodCards = makeBank(count: 12)
        let mixedFetcher = ShowdownViewModel14973(
            cardsFetcher: {
                RodeoCardsResponse14919(
                    cards: badCards + goodCards,
                    readAt: "2026-12-15T06:00:00Z",
                    count: badCards.count + goodCards.count,
                    byTopic: [:],
                    minPercent: 5,
                    maxPercent: 95,
                    readyForSwitch: true
                )
            },
            randomSource: fixedRNG(0.1),
            winChanceRounds: 10,
            seenStore: ShowdownSeenStore14973(defaults: defaults)
        )
        await mixedFetcher.loadIfNeeded()
        XCTAssertEqual(mixedFetcher.phase, .setup)
        XCTAssertEqual(mixedFetcher.bank.count, goodCards.count)
        XCTAssertTrue(mixedFetcher.bank.allSatisfy { RodeoRules14919.hasReadableWords($0.prompt) })

        // Now save an in-progress round whose card #2 is `<empty>` while card #1 is already played/revealed.
        let store = ShowdownSeenStore14973(defaults: defaults)
        let poisonCard = RodeoCard14919(
            id: "bad-saved",
            topic: .sports,
            prompt: "<empty>",
            sub: "",
            answer: 45
        )
        let initialVM = ShowdownViewModel14973(
            randomSource: fixedRNG(0.25),
            winChanceRounds: 10,
            seenStore: store,
            initialBank: goodCards
        )
        initialVM.startRound()
        initialVM.revealCurrentCard()
        initialVM.advanceAfterReveal() // index 1, phase .guess

        // Inject the poisoned card at index 1 in the persisted deck and reload.
        let corruptedBank = [goodCards[0], poisonCard] + Array(goodCards.dropFirst())
        let encoder = JSONEncoder()
        let decoder = JSONDecoder()
        let deckKey = try XCTUnwrap(
            defaults.dictionaryRepresentation().keys.first(where: { $0.hasSuffix(".deck") }),
            "Expected persisted Showdown deck key"
        )
        let rawDeck = try XCTUnwrap(defaults.data(forKey: deckKey))
        struct DeckShadow: Codable {
            let id: UUID
            var bank: [RodeoCard14919]
            var positions: [Int]
            let readAt: String?
        }
        var decodedDeck = try decoder.decode(DeckShadow.self, from: rawDeck)
        var rewrittenBank = corruptedBank
        let replacementIndexInPositions = 1
        // Put poisonCard at bank index 0 and point slot `1` (current unrevealed guess) at it.
        rewrittenBank.insert(poisonCard, at: 0)
        decodedDeck.positions[replacementIndexInPositions] = 0
        decodedDeck.bank = rewrittenBank
        defaults.set(try encoder.encode(decodedDeck), forKey: deckKey)

        let reloaded = ShowdownViewModel14973(
            cardsFetcher: { throw URLError(.notConnectedToInternet) },
            randomSource: fixedRNG(0.35),
            winChanceRounds: 10,
            seenStore: store
        )
        XCTAssertEqual(reloaded.phase, .guess)
        XCTAssertEqual(reloaded.currentIndex, 1)
        XCTAssertNotEqual(reloaded.currentCard?.id, "bad-saved")
        XCTAssertTrue(RodeoRules14919.hasReadableWords(reloaded.currentCard?.prompt))
        XCTAssertTrue(reloaded.cards.allSatisfy { RodeoRules14919.hasReadableWords($0.prompt) })
    }

    private func renderOutDir() -> URL? {
        guard let raw = ProcessInfo.processInfo.environment["BL_SAVE_SHOWDOWN_RENDERS_DIR"], !raw.isEmpty else {
            return nil
        }
        let url = URL(fileURLWithPath: raw)
        try? FileManager.default.createDirectory(at: url, withIntermediateDirectories: true)
        return url
    }

    private func renderAndVerify<V: View>(
        view: V,
        fileName: String,
        dynamicType: DynamicTypeSize,
        height: CGFloat,
        expectedWords: [String],
        expectedAccessibilityWords: [String] = [],
        forbiddenWords: [String] = [],
        expectedAccessibilityLabelCounts: [String: Int] = [:]
    ) throws {
        DailyGameAXTreeCall227.ensureAutomationEnabled()
        let width: CGFloat = 390
        let bounds = CGRect(x: 0, y: 0, width: width, height: height)
        let wrapped = NavigationStack {
            view
        }
        .frame(width: width, height: height, alignment: .top)
        .background(DS.surface)
        .environment(\.colorScheme, .light)
        .environment(\.horizontalSizeClass, .compact)

        let host = hostForMeasurement(wrapped, at: dynamicType)
        host.safeAreaRegions = []
        host.overrideUserInterfaceStyle = .light
        host.traitOverrides.horizontalSizeClass = .compact

        let scene = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first
        let window: UIWindow = scene.map { UIWindow(windowScene: $0) } ?? UIWindow(frame: bounds)
        window.frame = bounds
        window.overrideUserInterfaceStyle = .light
        window.rootViewController = host
        window.isHidden = false
        window.makeKeyAndVisible()
        defer {
            window.isHidden = true
            window.rootViewController = nil
        }

        host.view.frame = bounds
        for _ in 0..<8 {
            host.view.setNeedsLayout()
            host.view.layoutIfNeeded()
            RunLoop.current.run(until: Date().addingTimeInterval(0.03))
        }

        let fmt = UIGraphicsImageRendererFormat()
        fmt.scale = 2.0
        fmt.opaque = true
        let image = UIGraphicsImageRenderer(size: bounds.size, format: fmt).image { _ in
            _ = host.view.drawHierarchy(in: host.view.bounds, afterScreenUpdates: true)
        }

        if let outDir = renderOutDir(), let png = image.pngData() {
            try png.write(to: outDir.appendingPathComponent(fileName))
        }

        guard let cg = image.cgImage else {
            XCTFail("Missing CGImage for \(fileName)")
            return
        }
        let req = VNRecognizeTextRequest()
        req.recognitionLevel = .accurate
        req.usesLanguageCorrection = false
        try VNImageRequestHandler(cgImage: cg, options: [:]).perform([req])
        let joined = (req.results ?? [])
            .compactMap { $0.topCandidates(1).first?.string }
            .joined(separator: " ")

        for phrase in expectedWords {
            XCTAssertTrue(
                joined.localizedCaseInsensitiveContains(phrase),
                "Missing '\(phrase)' in \(fileName) OCR: \(joined)"
            )
        }
        for bad in forbiddenWords {
            XCTAssertFalse(
                joined.localizedCaseInsensitiveContains(bad),
                "Unexpected '\(bad)' in \(fileName) OCR: \(joined)"
            )
        }
        if !expectedAccessibilityWords.isEmpty || !expectedAccessibilityLabelCounts.isEmpty {
            let strings = DailyGameAXTreeCall227.collectScrollAwareStrings(in: host)
            let axJoined = strings.joined(separator: " ")
            for phrase in expectedAccessibilityWords {
                XCTAssertTrue(
                    axJoined.localizedCaseInsensitiveContains(phrase),
                    "Missing accessibility '\(phrase)' in \(fileName): \(axJoined)"
                )
            }
            for (label, expectedCount) in expectedAccessibilityLabelCounts {
                let actual = strings.filter { $0 == label }.count
                XCTAssertEqual(actual, expectedCount, "Expected \(expectedCount) '\(label)' accessibility nodes in \(fileName), got \(actual): \(strings)")
            }
        }
    }
    #endif
}
