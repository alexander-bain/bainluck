import Foundation
import SwiftUI
#if canImport(UIKit)
import UIKit
#endif
import XCTest
@testable import Bain_Luck

/// `#14822` Row A9 / Decision `670: A`: verifies exact website parity (`frontend/lib/guess/winChance.ts`
/// + `engine.ts`), ViewModel lifecycle, wording rules (`Pure Luck`, `74% chance to win`, no `0%`
/// or `100%` while cards remain), non-overlapping 30s clock layout, and `390pt` default + `.accessibility5`
/// renders against `Fixtures/ServerBuilt/guess_today.json` + `Fixtures/daily_game_win_chance_a9_fixture.json`.
@MainActor
final class DailyGameWinChanceA9Tests: XCTestCase {

    private struct ParityFixture: Decodable {
        struct Scenario: Decodable {
            let name: String
            let useCoinTaps: Bool
            let useCoinSliders: Bool?
            let upTo: Int
            let guesses: [Int?]
            let expectedPlayerPoints: Int
            let expectedPureLuckPoints: Int
            let expectedPlayerWinChance: Double?
            let expectedPureLuckWinChance: Double?
            let expectedLabel: String?
        }
        let scenarios: [Scenario]
    }

    private func fixturesDirectoryURL() -> URL {
        URL(fileURLWithPath: #filePath)
            .deletingLastPathComponent()
            .appendingPathComponent("Fixtures", isDirectory: true)
    }

    private func loadServerBuiltEdition() throws -> DailyGameEdition12619 {
        let url = fixturesDirectoryURL()
            .appendingPathComponent("ServerBuilt", isDirectory: true)
            .appendingPathComponent("guess_today.json")
        let data = try Data(contentsOf: url)
        return try JSONDecoder().decode(DailyGameEdition12619.self, from: data)
    }

    private func loadParityFixture() throws -> ParityFixture {
        let url = fixturesDirectoryURL()
            .appendingPathComponent("daily_game_win_chance_a9_fixture.json")
        let data = try Data(contentsOf: url)
        return try JSONDecoder().decode(ParityFixture.self, from: data)
    }

    private func makeIsolatedTracker() -> DailyGameReturnPing12619 {
        let suiteName = "DailyGameWinChanceA9.\(UUID().uuidString)"
        let defaults = UserDefaults(suiteName: suiteName)!
        defaults.removePersistentDomain(forName: suiteName)
        return DailyGameReturnPing12619(defaults: defaults, deliveryAllowed: { false })
    }

    private func makeIsolatedGroupStore() -> DailyGameGroupStore12619 {
        let suiteName = "DailyGameWinChanceA9Group.\(UUID().uuidString)"
        let defaults = UserDefaults(suiteName: suiteName)!
        defaults.removePersistentDomain(forName: suiteName)
        return DailyGameGroupStore12619(defaults: defaults)
    }

    func testMatchesWebsiteWinChancesAndPointsAcrossAllScenariosInServerBuiltFixture() throws {
        let edition = try loadServerBuiltEdition()
        let fixture = try loadParityFixture()
        XCTAssertFalse(fixture.scenarios.isEmpty)

        for scenario in fixture.scenarios {
            let activePack = DailyGamePack12619(
                id: edition.pack.id,
                code: edition.pack.code,
                asOf: edition.pack.asOf,
                perRound: edition.pack.perRound,
                steps: edition.pack.steps,
                coinTaps: scenario.useCoinTaps ? edition.pack.coinTaps : nil,
                coinSliders: (scenario.useCoinSliders ?? false) ? edition.pack.coinSliders : nil,
                topics: edition.pack.topics,
                cards: edition.pack.cards
            )

            let snapshot = try XCTUnwrap(
                DailyGameWinChanceA9.inPlayScoreboard(
                    pack: activePack,
                    playerAnswers: scenario.guesses,
                    completedCount: scenario.upTo
                ),
                "Missing snapshot for \(scenario.name)"
            )

            XCTAssertEqual(
                snapshot.playerPoints,
                scenario.expectedPlayerPoints,
                "Player points mismatch on \(scenario.name)"
            )
            XCTAssertEqual(
                snapshot.pureLuckPoints,
                scenario.expectedPureLuckPoints,
                "Pure Luck points mismatch on \(scenario.name)"
            )
            XCTAssertEqual(
                snapshot.winChanceLabel,
                scenario.expectedLabel,
                "Win chance label mismatch on \(scenario.name)"
            )

            if let expectedWin = scenario.expectedPlayerWinChance,
               let expectedCoin = scenario.expectedPureLuckWinChance {
                let actualWin = try XCTUnwrap(snapshot.winChance, "Missing winChance on \(scenario.name)")
                XCTAssertEqual(actualWin, expectedWin, accuracy: 1e-12, "Player chance mismatch on \(scenario.name)")

                let playerEntry = DailyGameWinChanceA9.PlayerEntry(
                    name: "You",
                    guesses: scenario.guesses,
                    from: .here
                )
                let coinEntry = DailyGameWinChanceA9.coinEntry(for: activePack)
                let pair = DailyGameWinChanceA9.winChances(
                    pack: activePack,
                    entries: [playerEntry, coinEntry],
                    upTo: scenario.upTo
                )
                XCTAssertEqual(pair.count, 2)
                XCTAssertEqual(pair[0], expectedWin, accuracy: 1e-12, "Player chance pair[0] on \(scenario.name)")
                XCTAssertEqual(pair[1], expectedCoin, accuracy: 1e-12, "Coin chance pair[1] on \(scenario.name)")
                XCTAssertNotEqual(snapshot.winChanceLabel, "0% chance to win")
                XCTAssertNotEqual(snapshot.winChanceLabel, "100% chance to win")
                XCTAssertNotEqual(snapshot.winChanceLabel, "0% chance")
                XCTAssertNotEqual(snapshot.winChanceLabel, "100% chance")
            } else {
                XCTAssertNil(snapshot.winChance, "Expected nil chance when all cards done on \(scenario.name)")
            }
        }
    }

    func testPeopleStartLevelWithEachOtherAndAheadOfPureLuck() throws {
        let pack = try loadServerBuiltEdition().pack
        let blank: [Int?] = Array(repeating: nil, count: pack.cards.count)
        let you = DailyGameWinChanceA9.PlayerEntry(name: "You", guesses: blank)
        let friend = DailyGameWinChanceA9.PlayerEntry(name: "Sam", guesses: blank, from: .server)
        let coin = DailyGameWinChanceA9.coinEntry(for: pack)

        XCTAssertEqual(DailyGameWinChanceA9.winChances(pack: pack, entries: [you, friend], upTo: 0), [0.5, 0.5])

        // The same range as the website's own test: people really finish above Pure Luck about 85 times in 100.
        let alone = DailyGameWinChanceA9.winChances(pack: pack, entries: [you, coin], upTo: 0)
        XCTAssertGreaterThan(alone[0], 0.75)
        XCTAssertLessThan(alone[0], 0.9)

        let three = DailyGameWinChanceA9.winChances(pack: pack, entries: [you, friend, coin], upTo: 0)
        XCTAssertEqual(three[0], three[1])
        XCTAssertLessThan(three[2], three[0])
        XCTAssertEqual(three.reduce(0, +), 1.0, accuracy: 1e-9)
    }

    func testChanceWordingClampsExtremeProbabilitiesAndFormatsExactPercents() {
        XCTAssertEqual(DailyGameWinChanceA9.coinName, "Pure Luck")
        XCTAssertEqual(DailyGameWinChanceA9.formatChance(0.74), "74% chance to win")
        XCTAssertEqual(DailyGameWinChanceA9.formatChance(0.735), "74% chance to win")
        XCTAssertEqual(DailyGameWinChanceA9.formatChance(0.0), "<1% chance to win")
        XCTAssertEqual(DailyGameWinChanceA9.formatChance(0.0049), "<1% chance to win")
        XCTAssertEqual(DailyGameWinChanceA9.formatChance(0.005), "1% chance to win")
        XCTAssertEqual(DailyGameWinChanceA9.formatChance(0.9949), "99% chance to win")
        XCTAssertEqual(DailyGameWinChanceA9.formatChance(0.995), "99%+ chance to win")
        XCTAssertEqual(DailyGameWinChanceA9.formatChance(1.0), "99%+ chance to win")
    }

    func testCoinSlidersReadsValidValuesAndFallsBackToMiddleWhenMissingNilOrInvalid() throws {
        let baseEdition = try loadServerBuiltEdition()
        let cards = baseEdition.pack.cards
        let sliderIndices = cards.indices.filter { !DailyGameScoring12619.isTap(cards[$0]) }
        XCTAssertGreaterThanOrEqual(sliderIndices.count, 3)

        let firstSliderIdx = sliderIndices[0]
        let secondSliderIdx = sliderIndices[1]
        let thirdSliderIdx = sliderIndices[2]

        var customSliders: [Int?] = Array(repeating: nil, count: cards.count)
        customSliders[firstSliderIdx] = 18
        customSliders[secondSliderIdx] = 101 // out of 0...100 range -> must fall back to middle
        // thirdSliderIdx stays nil -> must fall back to middle

        let rawFixture = try Data(
            contentsOf: URL(fileURLWithPath: #filePath)
                .deletingLastPathComponent()
                .appendingPathComponent("Fixtures")
                .appendingPathComponent("ServerBuilt")
                .appendingPathComponent("guess_today.json")
        )
        var jsonObj = try XCTUnwrap(JSONSerialization.jsonObject(with: rawFixture) as? [String: Any])
        var packObj = try XCTUnwrap(jsonObj["pack"] as? [String: Any])
        packObj["coinSliders"] = customSliders.map { $0 as Any? ?? NSNull() }
        jsonObj["pack"] = packObj
        let modifiedData = try JSONSerialization.data(withJSONObject: jsonObj)
        let decoded = try JSONDecoder().decode(DailyGameEdition12619.self, from: modifiedData)

        XCTAssertEqual(decoded.pack.coinSliders?.count, cards.count)
        XCTAssertEqual(DailyGameWinChanceA9.coinGuess(pack: decoded.pack, index: firstSliderIdx), 18)
        XCTAssertEqual(
            DailyGameWinChanceA9.coinGuess(pack: decoded.pack, index: secondSliderIdx),
            DailyGameWinChanceA9.coinSliderStartGuess(for: cards[secondSliderIdx])
        )
        XCTAssertEqual(
            DailyGameWinChanceA9.coinGuess(pack: decoded.pack, index: thirdSliderIdx),
            DailyGameWinChanceA9.coinSliderStartGuess(for: cards[thirdSliderIdx])
        )

        let coin = DailyGameWinChanceA9.coinEntry(for: decoded.pack)
        XCTAssertEqual(coin.guesses[firstSliderIdx], 18)
        let vm = DailyGameViewModel12619(runClockLoop: false)
        vm.seedForTesting(decoded, startAtIndex: 14, answers: Array(repeating: 50, count: cards.count), phase: .finished)
        let expectedTotal = DailyGameWinChanceA9.totalPoints(pack: decoded.pack, guesses: coin.guesses)
        XCTAssertEqual(vm.pureLuckTotalPoints, expectedTotal)
    }

    func testViewModelInPlayScoreboardLifecycleAcrossCardsAndSteps() throws {
        let serverEdition = try loadServerBuiltEdition()
        let legacyPack = DailyGamePack12619(
            id: serverEdition.pack.id,
            code: serverEdition.pack.code,
            asOf: serverEdition.pack.asOf,
            perRound: serverEdition.pack.perRound,
            steps: serverEdition.pack.steps,
            coinTaps: serverEdition.pack.coinTaps,
            coinSliders: nil,
            topics: serverEdition.pack.topics,
            cards: serverEdition.pack.cards
        )
        let edition = DailyGameEdition12619(
            day: serverEdition.day,
            todayDay: serverEdition.todayDay,
            isToday: serverEdition.isToday,
            editionCode: serverEdition.editionCode,
            frozenAt: serverEdition.frozenAt,
            returnForecastPercent: serverEdition.returnForecastPercent,
            pack: legacyPack
        )
        let fixture = try loadParityFixture()
        let mixedAfter1 = try XCTUnwrap(fixture.scenarios.first { $0.name == "mixed_after_1" })
        let mixedAfter5 = try XCTUnwrap(fixture.scenarios.first { $0.name == "mixed_after_5" || $0.name == "mixed_after_3" })
        let mixedAfter15 = try XCTUnwrap(fixture.scenarios.first { $0.name == "mixed_after_15" })

        let tracker = makeIsolatedTracker()
        let vm = DailyGameViewModel12619(
            loader: { edition },
            tracker: tracker,
            runClockLoop: false,
            todayDayPT: edition.pack.id
        )

        // Before Card 1: betCheckGate and Card 1 in play both hide the in-play scoreboard.
        vm.seedForTesting(edition, startAtIndex: 0, answers: [], phase: .betCheckGate)
        XCTAssertNil(vm.inPlayScoreboard)

        vm.seedForTesting(edition, startAtIndex: 0, answers: [], phase: .playingCard)
        XCTAssertNil(vm.inPlayScoreboard)

        // Card 1 reveal shows scores + chance after card 1.
        let card0Guess = mixedAfter1.guesses[0]
        vm.seedForTesting(
            edition,
            startAtIndex: 0,
            answers: [card0Guess],
            phase: .revealedCard(
                DailyGameViewModel12619.CardReveal(
                    cardIndex: 0,
                    guess: card0Guess,
                    points: DailyGameScoring12619.pointsFor(edition.pack.cards[0], guess: card0Guess),
                    timedOut: false,
                    coinTapIndex: edition.pack.coinTaps?.first ?? nil
                )
            )
        )
        let after1 = try XCTUnwrap(vm.inPlayScoreboard)
        XCTAssertEqual(after1.playerPoints, mixedAfter1.expectedPlayerPoints)
        XCTAssertEqual(after1.pureLuckPoints, mixedAfter1.expectedPureLuckPoints)
        XCTAssertEqual(after1.winChanceLabel, mixedAfter1.expectedLabel)

        // Playing Card 4 carries cumulative score through 3 cards.
        vm.seedForTesting(
            edition,
            startAtIndex: mixedAfter5.upTo,
            answers: Array(mixedAfter5.guesses.prefix(mixedAfter5.upTo)),
            phase: .playingCard
        )
        let whilePlaying = try XCTUnwrap(vm.inPlayScoreboard)
        XCTAssertEqual(whilePlaying.playerPoints, mixedAfter5.expectedPlayerPoints)
        XCTAssertEqual(whilePlaying.pureLuckPoints, mixedAfter5.expectedPureLuckPoints)
        XCTAssertEqual(whilePlaying.winChanceLabel, mixedAfter5.expectedLabel)

        // Step 1 summary shows 5-card cumulative totals + win chance.
        vm.seedForTesting(
            edition,
            startAtIndex: 4,
            answers: Array(mixedAfter15.guesses.prefix(5)),
            phase: .stepComplete(0)
        )
        let atStepComplete = try XCTUnwrap(vm.inPlayScoreboard)
        XCTAssertEqual(atStepComplete.completedCount, 5)
        XCTAssertNotNil(atStepComplete.winChanceLabel)

        // Last card reveal shows final running scores with winChanceLabel omitted (0 cards remain).
        vm.seedForTesting(
            edition,
            startAtIndex: 14,
            answers: mixedAfter15.guesses,
            phase: .revealedCard(
                DailyGameViewModel12619.CardReveal(
                    cardIndex: 14,
                    guess: mixedAfter15.guesses[14],
                    points: DailyGameScoring12619.pointsFor(edition.pack.cards[14], guess: mixedAfter15.guesses[14]),
                    timedOut: false,
                    coinTapIndex: nil
                )
            )
        )
        let after15 = try XCTUnwrap(vm.inPlayScoreboard)
        XCTAssertEqual(after15.playerPoints, mixedAfter15.expectedPlayerPoints)
        XCTAssertEqual(after15.pureLuckPoints, mixedAfter15.expectedPureLuckPoints)
        XCTAssertNil(after15.winChanceLabel)

        // Finished screen uses its own recap card.
        vm.seedForTesting(edition, startAtIndex: 14, answers: mixedAfter15.guesses, phase: .finished)
        XCTAssertNil(vm.inPlayScoreboard)

        // Real server-built edition carrying `coinSliders` scores Pure Luck from `coinSliders` (`Call 212`).
        if let coinSliders = serverEdition.pack.coinSliders, !coinSliders.isEmpty {
            let serverVM = DailyGameViewModel12619(runClockLoop: false)
            serverVM.seedForTesting(serverEdition, startAtIndex: 14, answers: mixedAfter15.guesses, phase: .finished)
            let expectedCoinTotal = DailyGameWinChanceA9.totalPoints(
                pack: serverEdition.pack,
                guesses: DailyGameWinChanceA9.coinEntry(for: serverEdition.pack).guesses
            )
            XCTAssertEqual(serverVM.pureLuckTotalPoints, expectedCoinTotal)
            XCTAssertNotEqual(serverVM.pureLuckTotalPoints, mixedAfter15.expectedPureLuckPoints)
        }
    }

    func testPureLuckFallbackParity15560MatchesSharedFixture() throws {
        struct RawStep: Decodable {
            let name: String
            let how: String?
        }
        struct RawPack: Decodable {
            let id: String?
            let code: String
            let asOf: String?
            let perRound: Int?
            let steps: [RawStep]
            let coinTaps: [Int?]?
            let coinSliders: [Int?]?
            let topics: [String]?
            let cards: [DailyGameCard12619]
        }
        struct ExpectedVariant: Decodable {
            let answers: [Int]
            let points: Int
            let stepPoints: [Int]

            enum CodingKeys: String, CodingKey {
                case answers, points
                case stepPoints = "step_points"
            }
        }
        struct ExpectedAll: Decodable {
            let withDraws: ExpectedVariant
            let missingTaps: ExpectedVariant
            let missingSliders: ExpectedVariant
            let missingBoth: ExpectedVariant

            enum CodingKeys: String, CodingKey {
                case withDraws = "with_draws"
                case missingTaps = "missing_taps"
                case missingSliders = "missing_sliders"
                case missingBoth = "missing_both"
            }
        }
        struct ParityFixture: Decodable {
            let pack: RawPack
            let expected: ExpectedAll
        }

        let fixtureURL = URL(fileURLWithPath: #filePath)
            .deletingLastPathComponent() // BainLuckTests
            .deletingLastPathComponent() // Bain Luck
            .deletingLastPathComponent() // ios
            .deletingLastPathComponent() // repo root
            .appendingPathComponent("shared")
            .appendingPathComponent("guess")
            .appendingPathComponent("pure_luck_fallback_parity_15560.json")

        let data = try Data(contentsOf: fixtureURL)
        let decoded = try JSONDecoder().decode(ParityFixture.self, from: data)
        let perRound = decoded.pack.perRound ?? 5
        let steps = decoded.pack.steps.map { DailyGameStepInfo12619(name: $0.name, how: $0.how ?? "") }

        func makePack(coinTaps: [Int?]?, coinSliders: [Int?]?, code: String? = nil, id: String? = nil) -> DailyGamePack12619 {
            DailyGamePack12619(
                id: id ?? decoded.pack.id ?? "",
                code: code ?? decoded.pack.code,
                asOf: decoded.pack.asOf ?? "",
                perRound: perRound,
                steps: steps,
                coinTaps: coinTaps,
                coinSliders: coinSliders,
                topics: decoded.pack.topics ?? [],
                cards: decoded.pack.cards
            )
        }

        let variants: [(String, DailyGamePack12619, ExpectedVariant)] = [
            ("with_draws", makePack(coinTaps: decoded.pack.coinTaps, coinSliders: decoded.pack.coinSliders), decoded.expected.withDraws),
            ("missing_taps", makePack(coinTaps: nil, coinSliders: decoded.pack.coinSliders), decoded.expected.missingTaps),
            ("missing_sliders", makePack(coinTaps: decoded.pack.coinTaps, coinSliders: nil), decoded.expected.missingSliders),
            ("missing_both", makePack(coinTaps: nil, coinSliders: nil), decoded.expected.missingBoth),
        ]

        for (label, pack, expected) in variants {
            let coin = DailyGameWinChanceA9.coinEntry(for: pack)
            let answers = pack.cards.indices.map { DailyGameWinChanceA9.coinGuess(pack: pack, index: $0) }
            XCTAssertEqual(answers, expected.answers, "Per-card coinGuess mismatch for \(label)")
            XCTAssertEqual(coin.guesses.compactMap { $0 }, expected.answers, "coinEntry mismatch for \(label)")

            let total = DailyGameWinChanceA9.totalPoints(pack: pack, guesses: coin.guesses)
            XCTAssertEqual(total, expected.points, "totalPoints mismatch for \(label)")

            let stepPoints = pack.steps.indices.map { stepIdx -> Int in
                let start = stepIdx * pack.perRound
                let end = min(pack.cards.count, start + pack.perRound)
                return (start..<end).reduce(0) { sum, idx in
                    sum + DailyGameScoring12619.pointsFor(pack.cards[idx], guess: coin.guesses[idx])
                }
            }
            XCTAssertEqual(stepPoints, expected.stepPoints, "step_points mismatch for \(label)")
        }

        // Odd-max count slider helper in DailyGameRoast14803 matches DailyGameWinChanceA9 and fixture.
        for (idx, card) in decoded.pack.cards.enumerated() where card.kind == .count {
            XCTAssertEqual(
                DailyGameRoast14803.coinStartGuess(for: card),
                DailyGameWinChanceA9.coinSliderStartGuess(for: card)
            )
            XCTAssertEqual(
                DailyGameRoast14803.coinStartGuess(for: card),
                decoded.expected.missingBoth.answers[idx]
            )
        }

        // Empty code falls back to pack.id for the SHA-256 coin seed, matching Python & TS.
        let emptyCodePack = makePack(coinTaps: nil, coinSliders: nil, code: "", id: decoded.pack.code)
        XCTAssertEqual(
            DailyGameWinChanceA9.coinEntry(for: emptyCodePack).guesses.compactMap { $0 },
            decoded.expected.missingBoth.answers
        )
    }

    #if canImport(UIKit)
    private func renderOutDir() -> URL? {
        guard let dir = ProcessInfo.processInfo.environment["BL_A9_RENDER_DIR"]
            ?? ProcessInfo.processInfo.environment["TEST_RUNNER_BL_A9_RENDER_DIR"],
              !dir.isEmpty else {
            return nil
        }
        let url = URL(fileURLWithPath: dir, isDirectory: true)
        try? FileManager.default.createDirectory(at: url, withIntermediateDirectories: true)
        return url
    }

    private func findAccessibilityElement(identifier: String, in view: UIView) -> UIView? {
        if view.accessibilityIdentifier == identifier {
            return view
        }
        for sub in view.subviews {
            if let found = findAccessibilityElement(identifier: identifier, in: sub) {
                return found
            }
        }
        return nil
    }

    private func captureAndVerify390(
        _ view: some View,
        fileName: String,
        dynamicType: DynamicTypeSize,
        expectClock: Bool,
        requiredTextSubstrings: [String]
    ) throws {
        let width: CGFloat = 390
        let height: CGFloat = dynamicType.isAccessibilitySize ? 1400 : 844
        let bounds = CGRect(x: 0, y: 0, width: width, height: height)
        let wrapped = view
            .frame(width: width, height: height, alignment: .top)
            .background(Color.white)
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

        if let sbView = findAccessibilityElement(identifier: "dailyGame.inPlayScoreboard", in: host.view),
           expectClock,
           let clockView = findAccessibilityElement(identifier: "dailyGame.clockBanner", in: host.view) {
            let sbRect = sbView.convert(sbView.bounds, to: host.view)
            let clockRect = clockView.convert(clockView.bounds, to: host.view)
            XCTAssertGreaterThan(sbRect.height, 20, "Scoreboard must have non-zero height in \(fileName)")
            XCTAssertGreaterThan(clockRect.height, 30, "Clock banner must have non-zero height in \(fileName)")
            XCTAssertFalse(
                sbRect.intersects(clockRect),
                "Scoreboard \(sbRect) must never overlap clock banner \(clockRect) in \(fileName)"
            )
            XCTAssertLessThanOrEqual(
                sbRect.maxY,
                clockRect.minY,
                "Scoreboard must sit cleanly above the 30s clock in \(fileName)"
            )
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

        guard image.cgImage != nil else {
            XCTFail("Missing CGImage for \(fileName)")
            return
        }
        let joined = DailyGameAXTreeCall227.collectScrollAwareStrings(in: host).joined(separator: " ")

        for needle in requiredTextSubstrings {
            XCTAssertTrue(
                joined.localizedCaseInsensitiveContains(needle),
                "Expected OCR substring '\(needle)' in \(fileName); got: \(joined)"
            )
        }
    }

    func testInPlayScoreboardAndClockLayoutAtDefaultAndLargestTextOn390pt() throws {
        let edition = try loadServerBuiltEdition()
        let fixture = try loadParityFixture()
        let strongAfter5 = try XCTUnwrap(fixture.scenarios.first { $0.name == "strong_after_5" })

        let playVM = DailyGameViewModel12619(
            loader: { edition },
            tracker: makeIsolatedTracker(),
            runClockLoop: false,
            todayDayPT: edition.pack.id
        )
        playVM.seedForTesting(
            edition,
            startAtIndex: 5,
            answers: Array(strongAfter5.guesses.prefix(5)),
            phase: .playingCard,
            secondsRemaining: 24,
            betCheckCompletedOnDevice: true
        )

        let playView = DailyGameView12619(
            vm: playVM,
            isSignedIn: false,
            groupStore: makeIsolatedGroupStore()
        )
        let expectedPlayStrings = [
            "You 50",
            "Pure Luck 20",
            "96% chance to win",
        ]
        try captureAndVerify390(
            playView,
            fileName: "a9-play-card6-default-390.png",
            dynamicType: .large,
            expectClock: false,
            requiredTextSubstrings: expectedPlayStrings
        )
        try captureAndVerify390(
            playView,
            fileName: "a9-play-card6-largest-390.png",
            dynamicType: .accessibility5,
            expectClock: false,
            requiredTextSubstrings: expectedPlayStrings
        )

        let mixedAfter7 = try XCTUnwrap(fixture.scenarios.first { $0.name == "mixed_after_7" })
        let revealVM = DailyGameViewModel12619(
            loader: { edition },
            tracker: makeIsolatedTracker(),
            runClockLoop: false,
            todayDayPT: edition.pack.id
        )
        revealVM.seedForTesting(
            edition,
            startAtIndex: 6,
            answers: Array(mixedAfter7.guesses.prefix(7)),
            phase: .revealedCard(
                DailyGameViewModel12619.CardReveal(
                    cardIndex: 6,
                    guess: mixedAfter7.guesses[6],
                    points: DailyGameScoring12619.pointsFor(edition.pack.cards[6], guess: mixedAfter7.guesses[6]),
                    timedOut: false,
                    coinTapIndex: edition.pack.coinTaps?[6] ?? nil
                )
            ),
            betCheckCompletedOnDevice: true
        )

        let revealView = DailyGameView12619(
            vm: revealVM,
            isSignedIn: false,
            groupStore: makeIsolatedGroupStore()
        )
        let expectedRevealStrings = [
            "You 35",
            "Pure Luck 20",
            "93% chance to win",
            "+15 pts",
        ]
        try captureAndVerify390(
            revealView,
            fileName: "a9-reveal-card7-default-390.png",
            dynamicType: .large,
            expectClock: false,
            requiredTextSubstrings: expectedRevealStrings
        )
        try captureAndVerify390(
            revealView,
            fileName: "a9-reveal-card7-largest-390.png",
            dynamicType: .accessibility5,
            expectClock: false,
            requiredTextSubstrings: expectedRevealStrings
        )
    }
    #endif
}
