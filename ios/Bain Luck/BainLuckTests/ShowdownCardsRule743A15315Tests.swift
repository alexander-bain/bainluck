import XCTest
import SwiftUI
@testable import Bain_Luck

#if os(iOS)
import UIKit
import Vision
#endif

/// `#15315` Step 6 / Decision `743: A` — Showdown is won on cards.
/// Guards `ShowdownRules14919` cards-won math, tiebreaks, 1st/2nd place simulation,
/// Pure Luck plain `0...100` draws & note copy, and `390pt` light renders with 0 clipping.
@MainActor
final class ShowdownCardsRule743A15315Tests: XCTestCase {

    private func makeBank(count: Int = 14) -> [RodeoCard14919] {
        let topics = RodeoTopic14919.allCases
        let answers = [35, 61, 48, 61, 72, 24, 55, 81, 19, 64, 42, 77, 30, 68]
        return (0..<count).map { idx in
            let num = idx + 1
            return RodeoCard14919(
                id: "sd743-\(num)",
                cardId: 500 + num,
                marketId: 3000 + num,
                outcomeId: 4000 + num,
                topic: topics[idx % topics.count],
                prompt: "Synthetic card #\(num): will a made-up team finish top four?",
                sub: "Synthetic context line for card #\(num).",
                answer: answers[idx % answers.count]
            )
        }
    }

    private func makeIsolatedDefaults() -> (UserDefaults, String) {
        let suite = "ShowdownCardsRule743A-\(UUID().uuidString)"
        let defaults = UserDefaults(suiteName: suite)!
        defaults.removePersistentDomain(forName: suite)
        return (defaults, suite)
    }

    // MARK: - Math & Rules

    func testDrawPureLuckGuessBoundsAndRoundCount() {
        XCTAssertEqual(ShowdownRules14919.drawPureLuckGuess { 0.0 }, 0)
        XCTAssertEqual(ShowdownRules14919.drawPureLuckGuess { 0.999999 }, 100)
        XCTAssertEqual(ShowdownRules14919.drawPureLuckGuess { 0.5 }, 50)

        var idx = 0
        let sample = [0.0, 0.25, 0.5, 0.75, 0.99]
        let round = ShowdownRules14919.drawPureLuckRound(count: 10) {
            let v = sample[idx % sample.count]
            idx += 1
            return v
        }
        XCTAssertEqual(round.count, 10)
        XCTAssertTrue(round.allSatisfy { (0...100).contains($0) })
    }

    func testCardsWonTieOnCardAndTotalMissTiebreak() {
        let seats = [
            // Card 0: tie between Maya and Devon (miss 4); Card 1: Maya wins (miss 2); Card 2: Devon wins (miss 1)
            // Maya: 2 cards, total miss = 4 + 2 + 20 = 26
            // Devon: 2 cards, total miss = 4 + 10 + 1 = 15 (wins tiebreak!)
            // Pure Luck: 0 cards, total miss = 12 + 12 + 12 = 36
            ShowdownSeat14919(name: "Maya", misses: [4, 2, 20], isLuck: false),
            ShowdownSeat14919(name: "Devon", misses: [4, 10, 1], isLuck: false),
            ShowdownSeat14919(name: ShowdownRules14919.pureLuck, misses: [12, 12, 12], isLuck: true),
        ]
        XCTAssertEqual(ShowdownRules14919.cardsWonBySeat(seats), [2, 2, 0])

        let rows = ShowdownRules14919.standingsByCards(seats)
        XCTAssertEqual(rows.map(\.name), ["Devon", "Maya", ShowdownRules14919.pureLuck])
        XCTAssertEqual(rows.map(\.cardsWon), [2, 2, 0])
        XCTAssertEqual(rows.map(\.totalMiss), [15, 26, 36])

        let winners = ShowdownRules14919.winnersByCards(seats)
        XCTAssertEqual(winners.map(\.name), ["Devon"])
    }

    func testMostCardsBeatsLowerTotalMiss() {
        // Tessa wins 3 cards with miss [1, 1, 1, 45] (total 48)
        // Eli wins 1 card with miss [5, 5, 5, 2] (total 17, lower miss!)
        // Under 743: A, most cards wins even with larger total miss.
        let seats = [
            ShowdownSeat14919(name: "Eli", misses: [5, 5, 5, 2], isLuck: false),
            ShowdownSeat14919(name: "Tessa", misses: [1, 1, 1, 45], isLuck: false),
        ]
        let winners = ShowdownRules14919.winnersByCards(seats)
        XCTAssertEqual(winners.map(\.name), ["Tessa"])
    }

    func testPlaceChancesByCardsSumsAndSettledZeroRemaining() {
        var rngState: UInt64 = 12345
        let lcg: () -> Double = {
            rngState = (rngState &* 1664525 &+ 1013904223) & 0xFFFFFFFF
            return Double(rngState) / 4294967296.0
        }

        let midGameSeats = [
            ShowdownSeat14919(name: "Maya", misses: [3, 8, 12], isLuck: false),
            ShowdownSeat14919(name: "Devon", misses: [10, 4, 6], isLuck: false),
            ShowdownSeat14919(name: ShowdownRules14919.pureLuck, misses: [18, 22, 15], isLuck: true),
        ]
        let midChances = ShowdownRules14919.placeChancesByCards(
            seats: midGameSeats,
            remaining: 7,
            answers: [25, 45, 60, 75],
            random: lcg,
            rounds: 600
        )
        XCTAssertEqual(midChances.first.reduce(0, +), 100.0, accuracy: 0.01)
        XCTAssertEqual(midChances.second.reduce(0, +), 100.0, accuracy: 0.01)

        // Settled round: remaining = 0
        let settledSeats = [
            ShowdownSeat14919(name: "Maya", misses: [2, 2, 2], isLuck: false),
            ShowdownSeat14919(name: "Devon", misses: [6, 6, 1], isLuck: false),
            ShowdownSeat14919(name: ShowdownRules14919.pureLuck, misses: [20, 20, 20], isLuck: true),
        ]
        let settled = ShowdownRules14919.placeChancesByCards(
            seats: settledSeats,
            remaining: 0,
            answers: [50]
        )
        XCTAssertEqual(settled.first, [100.0, 0.0, 0.0])
        XCTAssertEqual(settled.second, [0.0, 100.0, 0.0])
    }

    func testPureLuckWinningNoteAndBestHumanCopy() {
        let luckSole = [
            ShowdownRules14919.CardStanding(
                seat: 2,
                name: ShowdownRules14919.pureLuck,
                isLuck: true,
                cardsWon: 6,
                totalMiss: 110,
                average: 11.0,
                last: 5,
                wonLast: true
            ),
        ]
        XCTAssertEqual(
            ShowdownCopy14973.pureLuckTookMostCardsNote(winners: luckSole),
            "Pure Luck took the most cards with random guesses from 0 to 100."
        )
        XCTAssertEqual(
            ShowdownCopy14973.pureLuckGuessesLine([10, 55]),
            "Pure Luck's guesses: 10%, 55%"
        )

        let seats = [
            ShowdownSeat14919(name: "Maya", misses: [12, 14, 18, 22, 9, 11, 15, 20, 16, 13], isLuck: false),
            ShowdownSeat14919(name: "Devon", misses: [24, 21, 25, 29, 19, 17, 23, 28, 26, 22], isLuck: false),
            ShowdownSeat14919(name: ShowdownRules14919.pureLuck, misses: [3, 4, 5, 2, 6, 4, 5, 3, 2, 4], isLuck: true),
        ]
        let bestHuman = ShowdownRules14919.bestHumanByCards(seats)
        XCTAssertEqual(bestHuman.map(\.name), ["Maya"])
        XCTAssertEqual(
            ShowdownCopy14973.bestPersonLine(bestHumans: bestHuman),
            "Best person: Maya (0 cards, miss 150)"
        )
    }

    // MARK: - 390pt Light Renders

    #if os(iOS)
    func testStep6RendersSetupReveal3SeatsFinalHumanAndFinalPureLuckAt390Light() throws {
        let (defaults, suite) = makeIsolatedDefaults()
        defer { defaults.removePersistentDomain(forName: suite) }

        let bank = makeBank(count: 14)

        // 1) Setup phase shows rule line
        let setupVM = ShowdownViewModel14973(
            winChanceRounds: 100,
            seenStore: ShowdownSeenStore14973(defaults: defaults),
            initialBank: bank
        )
        setupVM.updateTypedName(at: 0, value: "Maya")
        setupVM.updateTypedName(at: 1, value: "Devon")
        try renderAndVerify(
            view: ShowdownView14973(viewModel: setupVM),
            fileName: "showdown-step6-setup-390.png",
            height: 844,
            expectedWords: ["Closest guess wins each card", "All ten cards always play"]
        )

        // 2) Reveal phase with 3 human players + Pure Luck (4 seats -> Chance 1st & Chance 2nd)
        var rngState: UInt64 = 99
        let lcg: () -> Double = {
            rngState = (rngState &* 1664525 &+ 1013904223) & 0xFFFFFFFF
            return Double(rngState) / 4294967296.0
        }
        let multiVM = ShowdownViewModel14973(
            randomSource: lcg,
            winChanceRounds: 300,
            seenStore: ShowdownSeenStore14973(defaults: defaults),
            initialBank: bank
        )
        multiVM.addPlayer() // 3 humans + Pure Luck
        multiVM.updateTypedName(at: 0, value: "Maya")
        multiVM.updateTypedName(at: 1, value: "Devon")
        multiVM.updateTypedName(at: 2, value: "Tessa")
        multiVM.startRound()

        for cardIdx in 0..<3 {
            let answer = multiVM.cards[cardIdx].answer
            multiVM.setGuess(max(1, min(99, answer + 3)), forSeat: 0)
            multiVM.setGuess(max(1, min(99, answer - 9)), forSeat: 1)
            multiVM.setGuess(max(1, min(99, answer + 15)), forSeat: 2)
            multiVM.revealCurrentCard()
            multiVM.advanceAfterReveal()
        }
        let ans4 = multiVM.cards[3].answer
        multiVM.setGuess(max(1, min(99, ans4 + 2)), forSeat: 0)
        multiVM.setGuess(max(1, min(99, ans4 - 12)), forSeat: 1)
        multiVM.setGuess(max(1, min(99, ans4 + 19)), forSeat: 2)
        multiVM.revealCurrentCard()

        try renderAndVerify(
            view: ShowdownView14973(viewModel: multiVM),
            fileName: "showdown-step6-reveal-3seats-390.png",
            height: 980,
            expectedWords: ["CARDS", "CHANCE", "1ST", "2ND", "Maya", "Devon", "Tessa"]
        )

        // 3) Final phase where Maya wins on cards
        for cardIdx in 4..<ShowdownRules14919.cardsPerRound {
            multiVM.advanceAfterReveal()
            let a = multiVM.cards[cardIdx].answer
            multiVM.setGuess(max(1, min(99, a + 1)), forSeat: 0)
            multiVM.setGuess(a > 50 ? 15 : 85, forSeat: 1)
            multiVM.setGuess(a > 50 ? 20 : 80, forSeat: 2)
            multiVM.revealCurrentCard()
        }
        multiVM.advanceAfterReveal()
        try renderAndVerify(
            view: ShowdownView14973(viewModel: multiVM),
            fileName: "showdown-step6-final-human-390.png",
            height: 920,
            expectedWords: ["Closest guess wins each card", "FINAL STANDINGS", "Maya"]
        )

        // 4) Final phase where Pure Luck takes the most cards (drawn guesses match answers while humans miss wide)
        // Use bank where all answers are 50 so fixedRNG = 0.50 draws 50% for Pure Luck!
        let flatBank = (0..<12).map { idx in
            RodeoCard14919(
                id: "sd743-flat-\(idx + 1)",
                cardId: 800 + idx,
                marketId: 8000 + idx,
                outcomeId: 9000 + idx,
                topic: .sports,
                prompt: "Synthetic flat card #\(idx + 1) for Pure Luck render verification.",
                sub: "Made-up card context.",
                answer: 50
            )
        }
        let luckWinVM = ShowdownViewModel14973(
            randomSource: { 0.5 }, // floor(0.5 * 101) = 50 -> exact 0 miss vs answer 50!
            winChanceRounds: 100,
            seenStore: ShowdownSeenStore14973(defaults: defaults),
            initialBank: flatBank
        )
        luckWinVM.updateTypedName(at: 0, value: "Maya")
        luckWinVM.updateTypedName(at: 1, value: "Devon")
        luckWinVM.startRound()
        for _ in 0..<ShowdownRules14919.cardsPerRound {
            luckWinVM.setGuess(20, forSeat: 0)
            luckWinVM.setGuess(85, forSeat: 1)
            luckWinVM.revealCurrentCard()
            luckWinVM.advanceAfterReveal()
        }
        XCTAssertTrue(luckWinVM.pureLuckTookMostCards)
        try renderAndVerify(
            view: ShowdownView14973(viewModel: luckWinVM),
            fileName: "showdown-step6-final-luck-390.png",
            height: 960,
            expectedWords: [
                "Pure Luck wins with 10 of 10 cards",
                "Pure Luck took the most cards",
                "Pure Luck's guesses:",
                "Best person: Maya"
            ]
        )
    }

    private func renderOutDir() -> URL? {
        guard let raw = ProcessInfo.processInfo.environment["BL_SAVE_SHOWDOWN743_RENDERS_DIR"], !raw.isEmpty else {
            return nil
        }
        let url = URL(fileURLWithPath: raw)
        try? FileManager.default.createDirectory(at: url, withIntermediateDirectories: true)
        return url
    }

    private func renderAndVerify<V: View>(
        view: V,
        fileName: String,
        height: CGFloat,
        expectedWords: [String]
    ) throws {
        let width: CGFloat = 390
        let bounds = CGRect(x: 0, y: 0, width: width, height: height)
        let wrapped = NavigationStack {
            view
        }
        .frame(width: width, height: height, alignment: .top)
        .background(DS.surface)
        .environment(\.colorScheme, .light)
        .environment(\.horizontalSizeClass, .compact)

        let host = hostForMeasurement(wrapped, at: .large)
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
        let handler = VNImageRequestHandler(cgImage: cg, options: [:])
        try handler.perform([req])
        let lines = (req.results ?? []).compactMap { $0.topCandidates(1).first?.string }
        let joined = lines.joined(separator: " ")

        for word in expectedWords {
            XCTAssertTrue(
                joined.localizedCaseInsensitiveContains(word),
                "Expected '\(word)' in \(fileName). Recognized: \(lines)"
            )
        }

        let ellipses = try DailyGameAXTreeCall227.drawnEllipsisLines(in: image, ignoring: [])
        XCTAssertTrue(ellipses.isEmpty, "Unexpected truncation in \(fileName): \(ellipses)")
    }

    func testCall481ExplainsSharedCardAndHumanTiebreakWithoutChangingRules() throws {
        // Copy hygiene: no long dashes in updated/new explanations.
        XCTAssertFalse(ShowdownCopy14973.standingsMissRule.contains("—"))
        XCTAssertFalse(ShowdownCopy14973.standingsMissRule.contains("–"))
        XCTAssertTrue(ShowdownCopy14973.standingsMissRule.contains("tied closest players each earn a card"))

        let flatBank = (0..<12).map { idx in
            RodeoCard14919(
                id: "sd481-flat-\(idx + 1)",
                cardId: 900 + idx,
                marketId: 9000 + idx,
                outcomeId: 9500 + idx,
                topic: .sports,
                prompt: "Synthetic fixture question \(idx + 1)?",
                sub: "Call 481 invented data.",
                answer: 50
            )
        }

        func playRound(
            label: String,
            guesses: [(Int, Int)]
        ) -> ShowdownViewModel14973 {
            let (defaults, suite) = makeIsolatedDefaults()
            defer { defaults.removePersistentDomain(forName: suite) }
            let vm = ShowdownViewModel14973(
                randomSource: { 0.0 },
                winChanceRounds: 100,
                seenStore: ShowdownSeenStore14973(defaults: defaults),
                initialBank: flatBank
            )
            vm.updateTypedName(at: 0, value: "Mara")
            vm.updateTypedName(at: 1, value: "Devon")
            vm.startRound()
            for (idx, pair) in guesses.enumerated() {
                vm.setGuess(pair.0, forSeat: 0)
                vm.setGuess(pair.1, forSeat: 1)
                vm.revealCurrentCard()
                if idx < ShowdownRules14919.cardsPerRound - 1 {
                    vm.advanceAfterReveal()
                }
            }
            vm.advanceAfterReveal()
            guard case .final = vm.phase else {
                XCTFail("Round \(label) did not reach .final: \(vm.phase)")
                return vm
            }
            return vm
        }

        // 1) Shared closest card (card 5 tied -> 6 + 5 = 11 total cards awarded).
        let sharedGuesses = (0..<10).map { idx -> (Int, Int) in
            if idx < 5 { return (40, 20) } // Mara miss 10, Devon miss 30
            if idx == 5 { return (40, 60) } // Both miss 10 -> shared card
            return (20, 40) // Mara miss 30, Devon miss 10
        }
        let sharedVM = playRound(label: "shared", guesses: sharedGuesses)
        XCTAssertEqual(sharedVM.cardWinners.map(\.name), ["Mara"])
        XCTAssertEqual(sharedVM.cardStandings.reduce(0) { $0 + $1.cardsWon }, 11)
        XCTAssertEqual(
            ShowdownCopy14973.sharedCardNote(standings: sharedVM.cardStandings),
            "Cards won add up to 11 because tied closest guesses each earn a card."
        )
        XCTAssertNil(ShowdownCopy14973.finalTiebreakNote(standings: sharedVM.cardStandings, winners: sharedVM.cardWinners))
        try renderAndVerify(
            view: ShowdownView14973(viewModel: sharedVM),
            fileName: "call481-shared-card-390.png",
            height: 980,
            expectedWords: ["Mara wins with 6 of 10 cards", "Cards won add up to 11", "tied closest players each earn a card"]
        )

        // 2) Human tiebreak on total miss (5-5, Devon 200 vs Mara 225).
        let tiebreakGuesses = (0..<10).map { idx -> (Int, Int) in
            if idx < 5 { return (40, 10) } // Mara miss 10, Devon miss 40
            return (15, 50) // Mara miss 35, Devon miss 0
        }
        let tiebreakVM = playRound(label: "tiebreak", guesses: tiebreakGuesses)
        XCTAssertEqual(tiebreakVM.cardWinners.map(\.name), ["Devon"])
        XCTAssertEqual(tiebreakVM.cardStandings.first(where: { $0.name == "Devon" })?.cardsWon, 5)
        XCTAssertEqual(tiebreakVM.cardStandings.first(where: { $0.name == "Mara" })?.cardsWon, 5)
        XCTAssertEqual(
            ShowdownCopy14973.finalTiebreakNote(standings: tiebreakVM.cardStandings, winners: tiebreakVM.cardWinners),
            "Devon won the tiebreak on total miss (200 vs 225 for Mara)."
        )
        XCTAssertNil(ShowdownCopy14973.sharedCardNote(standings: tiebreakVM.cardStandings))
        try renderAndVerify(
            view: ShowdownView14973(viewModel: tiebreakVM),
            fileName: "call481-human-tiebreak-390.png",
            height: 980,
            expectedWords: ["Devon wins with 5 of 10 cards", "Devon won the tiebreak on total miss (200 vs 225 for Mara)."]
        )

        // 3) Exact tie on both cardsWon and totalMiss (5-5, 200 vs 200).
        let exactTieGuesses = (0..<10).map { idx -> (Int, Int) in
            idx < 5 ? (40, 20) : (20, 40)
        }
        let exactTieVM = playRound(label: "exactTie", guesses: exactTieGuesses)
        XCTAssertEqual(exactTieVM.cardWinners.map(\.name), ["Mara", "Devon"])
        XCTAssertNil(ShowdownCopy14973.finalTiebreakNote(standings: exactTieVM.cardStandings, winners: exactTieVM.cardWinners))
        XCTAssertNil(ShowdownCopy14973.sharedCardNote(standings: exactTieVM.cardStandings))
        try renderAndVerify(
            view: ShowdownView14973(viewModel: exactTieVM),
            fileName: "call481-exact-tie-390.png",
            height: 980,
            expectedWords: ["Mara and Devon tie with 5 of 10 cards", "tied closest players each earn a card"]
        )

        // 4) Clear win (6-4, no tiebreak note and no shared-card note).
        let clearWinGuesses = (0..<10).map { idx -> (Int, Int) in
            idx < 6 ? (40, 20) : (20, 40)
        }
        let clearWinVM = playRound(label: "clearWin", guesses: clearWinGuesses)
        XCTAssertEqual(clearWinVM.cardWinners.map(\.name), ["Mara"])
        XCTAssertEqual(clearWinVM.cardStandings.reduce(0) { $0 + $1.cardsWon }, 10)
        XCTAssertNil(ShowdownCopy14973.finalTiebreakNote(standings: clearWinVM.cardStandings, winners: clearWinVM.cardWinners))
        XCTAssertNil(ShowdownCopy14973.sharedCardNote(standings: clearWinVM.cardStandings))
        try renderAndVerify(
            view: ShowdownView14973(viewModel: clearWinVM),
            fileName: "call481-clear-win-390.png",
            height: 980,
            expectedWords: ["Mara wins with 6 of 10 cards", "tied closest players each earn a card"]
        )

        // 5) Pure Luck tiebreak stays covered by pureLuckTookMostCardsNote (no duplicate human tiebreak note).
        let luckTieStandings = [
            ShowdownRules14919.CardStanding(seat: 0, name: "Mara", isLuck: false, cardsWon: 5, totalMiss: 110, average: 11.0, last: 10, wonLast: true),
            ShowdownRules14919.CardStanding(seat: 1, name: ShowdownRules14919.pureLuck, isLuck: true, cardsWon: 5, totalMiss: 175, average: 17.5, last: 20, wonLast: false),
        ]
        XCTAssertNil(ShowdownCopy14973.finalTiebreakNote(standings: luckTieStandings, winners: [luckTieStandings[0]]))
    }
    #endif
}
