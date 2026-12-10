import os
import SwiftUI
import XCTest
@testable import Bain_Luck

#if os(iOS)
import UIKit
import Vision
#endif

/// Native Oddly Fun Rodeo tests (`#14973`, `#14919`):
/// - Made-up cards only (never real daily cards).
/// - Shared `ShowdownSeenStore14973` key (`bl_14919_seen_card_ids`) works both ways.
/// - Run increments, outside-20 run ends + resets cleanly on next card, progress persists, startOver resets cleanly.
/// - Empty deck & fetch failure surface `.failed(...)`.
/// - Copy omits old prototype/static-bank footnote.
/// - `390pt` default + `.accessibility5` renders pass Vision OCR without overlap or clipping.
@MainActor
final class Rodeo14973Tests: XCTestCase {

    private func makeDefaults(_ suffix: String) -> (UserDefaults, String) {
        let suiteName = "Rodeo14973Tests.\(suffix).\(UUID().uuidString)"
        let defaults = UserDefaults(suiteName: suiteName)!
        defaults.removePersistentDomain(forName: suiteName)
        return (defaults, suiteName)
    }

    private func makeCards(_ count: Int, prefix: String = "madeup") -> [RodeoCard14919] {
        let topics = RodeoTopic14919.allCases
        return (0..<count).map { idx in
            RodeoCard14919(
                id: "\(prefix)-\(idx)",
                topic: topics[idx % topics.count],
                prompt: "Example statement number \(idx + 1) reaches the benchmark before Friday.",
                sub: "Resolves after official figures publish.",
                answer: 25 + ((idx * 17) % 50)
            )
        }
    }

    func testCopyOmitsPrototypeFootnote() {
        let joined = [
            RodeoCopy14973.navigationTitle,
            RodeoCopy14973.title,
            RodeoCopy14973.subtitle,
            RodeoCopy14973.quizNote,
            RodeoCopy14973.handicapEmpty,
            RodeoCopy14973.startOverButton,
        ]
        .joined(separator: " ")
        .lowercased()

        XCTAssertFalse(joined.contains("prototype"))
        XCTAssertFalse(joined.contains("do not update"))
    }

    func testReopeningAnUnansweredCardRestoresItsSliderWithoutScoringIt() async throws {
        let (defaults, suite) = makeDefaults("draft")
        defer { defaults.removePersistentDomain(forName: suite) }
        let progress = RodeoProgressStore14973(defaults: defaults)
        let seen = ShowdownSeenStore14973(defaults: defaults)
        let deck = makeCards(3)
        let before = RodeoViewModel14973(
            progressStore: progress,
            seenStore: seen,
            randomSource: { 0.999 },
            initialBank: deck
        )
        before.setGuess(try XCTUnwrap(before.currentCard).answer)
        before.lockGuess()
        before.advanceToNextCard()
        let expected = try XCTUnwrap(before.currentCard)
        before.setGuess(73)
        let reopened = RodeoViewModel14973(
            cardsFetcher: {
                RodeoCardsResponse14919(
                    cards: deck,
                    readAt: "",
                    count: deck.count,
                    byTopic: [:],
                    minPercent: 5,
                    maxPercent: 95,
                    readyForSwitch: true
                )
            },
            progressStore: progress,
            seenStore: seen,
            randomSource: { 0.6 }
        )
        await reopened.loadIfNeeded()
        XCTAssertEqual(reopened.phase, .guess)
        XCTAssertEqual(reopened.currentCard, expected)
        XCTAssertEqual(reopened.guess, 73)
        XCTAssertEqual(reopened.run, 1)
        XCTAssertEqual(reopened.plays.count, 1)
        reopened.lockGuess()
        XCTAssertEqual(reopened.plays.count, 2)
    }

    func testSeenCardStoreSharedWithShowdownPrioritizesUnseenCardsAndAppendsPlayedId() {
        let (defaults, suiteName) = makeDefaults("seen")
        defer { defaults.removePersistentDomain(forName: suiteName) }

        let seenStore = ShowdownSeenStore14973(defaults: defaults, key: ShowdownSeenStore14973.defaultKey)
        seenStore.appendSeenIds(["madeup-0", "madeup-1", "madeup-2"])

        let progressStore = RodeoProgressStore14973(defaults: defaults, key: "rodeo_progress")
        let cards = makeCards(5)

        let vm = RodeoViewModel14973(
            progressStore: progressStore,
            seenStore: seenStore,
            randomSource: { 0.0 },
            initialBank: cards
        )

        let firstTwoDealt = Array(vm.order.prefix(2)).map { cards[$0].id }
        XCTAssertEqual(Set(firstTwoDealt), Set(["madeup-3", "madeup-4"]))

        let currentId = try! XCTUnwrap(vm.currentCard?.id)
        vm.setGuess(cards.first { $0.id == currentId }!.answer)
        vm.lockGuess()

        XCTAssertTrue(seenStore.loadSeenIds().contains(currentId))
    }

    func testRunLifecyclePersistsBestResetsAfterMissOutsideWindowAndRestoresOnResume() {
        let (defaults, suiteName) = makeDefaults("lifecycle")
        defer { defaults.removePersistentDomain(forName: suiteName) }

        let seenStore = ShowdownSeenStore14973(defaults: defaults, key: "seen")
        let progressStore = RodeoProgressStore14973(defaults: defaults, key: "progress")
        let cards = [
            RodeoCard14919(id: "c1", topic: .sports, prompt: "Sample statement one.", sub: "Sample context.", answer: 60),
            RodeoCard14919(id: "c2", topic: .spaceAndTech, prompt: "Sample statement two.", sub: "Sample context.", answer: 20),
            RodeoCard14919(id: "c3", topic: .worldAndMoney, prompt: "Sample statement three.", sub: "Sample context.", answer: 45),
        ]

        let vm = RodeoViewModel14973(
            progressStore: progressStore,
            seenStore: seenStore,
            randomSource: { 0.999 },
            initialBank: cards
        )

        // With random=0.999, Fisher-Yates leaves order as [0, 1, 2].
        vm.setGuess(55) // answer 60, miss 5 -> safe
        vm.lockGuess()
        XCTAssertEqual(vm.phase, .reveal)
        XCTAssertTrue(vm.isSafeReveal)
        XCTAssertEqual(vm.run, 1)
        XCTAssertEqual(vm.best, 1)

        vm.advanceToNextCard()
        XCTAssertEqual(vm.phase, .guess)
        XCTAssertEqual(vm.run, 1)

        vm.setGuess(85) // answer 20, miss 65 -> ends run
        vm.lockGuess()
        XCTAssertFalse(vm.isSafeReveal)
        XCTAssertEqual(vm.run, 1)
        XCTAssertEqual(vm.best, 1)

        // A player who closed the result has not tapped Ride again yet.
        let resumed = RodeoViewModel14973(
            progressStore: progressStore,
            seenStore: seenStore,
            randomSource: { 0.999 },
            initialBank: cards
        )
        XCTAssertEqual(resumed.phase, .reveal)
        XCTAssertEqual(resumed.currentCard, cards[1])
        XCTAssertEqual(resumed.lastMiss, 65)
        XCTAssertEqual(resumed.run, 1)
        XCTAssertEqual(resumed.best, 1)
        XCTAssertEqual(resumed.plays.count, 2)
        resumed.advanceToNextCard()
        XCTAssertEqual(resumed.phase, .guess)
        XCTAssertEqual(resumed.run, 0)
        XCTAssertEqual(resumed.currentCard, cards[2])
        XCTAssertEqual(resumed.plays.count, 2)

        vm.advanceToNextCard()
        XCTAssertEqual(vm.phase, .guess)
        XCTAssertEqual(vm.run, 0)
    }

    func testHandicapTopicsAndTipsDescribeTheSameTwentyPlaysAsTheHeadline() {
        let (defaults, suite) = makeDefaults("handicap-window")
        defer { defaults.removePersistentDomain(forName: suite) }
        let progress = RodeoProgressStore14973(defaults: defaults)
        let old = (0..<3).map { RodeoPlay14919(cardId: "old-\($0)", topic: .spaceAndTech, answer: 10, guess: 29) }
        let recent = (0..<20).map { RodeoPlay14919(cardId: "recent-\($0)", topic: .sports, answer: 50, guess: 50) }
        progress.save(plays: old + recent, best: 23)
        let game = RodeoViewModel14973(
            progressStore: progress,
            seenStore: ShowdownSeenStore14973(defaults: defaults),
            initialBank: makeCards(2)
        )
        XCTAssertEqual(game.handicapScore, 0)
        XCTAssertEqual(game.topicLines.map(\.topic), [.sports])
        XCTAssertEqual(game.topicLines.map(\.cards), [20])
        XCTAssertTrue(game.insightLines.isEmpty)
        XCTAssertEqual(game.run, 23)
    }

    func testShuffleDoesNotImmediatelyAskTheCardWhoseAnswerWasRevealed() throws {
        let (defaults, suite) = makeDefaults("shuffle-edge")
        defer { defaults.removePersistentDomain(forName: suite) }
        let progress = RodeoProgressStore14973(defaults: defaults)
        let seen = ShowdownSeenStore14973(defaults: defaults)
        let deck = makeCards(2)
        let firstFlag = OSAllocatedUnfairLock(initialState: true)
        let draw: @Sendable () -> Double = {
            firstFlag.withLock { isFirst in
                let value = isFirst ? 0.999 : 0.0
                isFirst = false
                return value
            }
        }
        let game = RodeoViewModel14973(
            progressStore: progress,
            seenStore: seen,
            randomSource: draw,
            initialBank: deck
        )
        for idx in 0..<deck.count {
            XCTAssertEqual(game.currentCard?.id, deck[idx].id)
            game.setGuess(try XCTUnwrap(game.currentCard).answer)
            game.lockGuess()
            game.advanceToNextCard()
        }
        XCTAssertEqual(game.currentCard?.id, deck[0].id)
        XCTAssertEqual(Set(game.order), Set(deck.indices))
        let restored = RodeoViewModel14973(
            progressStore: progress,
            seenStore: seen,
            randomSource: { 0 },
            initialBank: deck
        )
        XCTAssertEqual(restored.currentCard?.id, deck[0].id)
    }

    func testLongFirstRunSurvivesClosingTheAppBeyondTheHistoryLimit() async throws {
        let (defaults, suite) = makeDefaults("long-run")
        defer { defaults.removePersistentDomain(forName: suite) }
        let progress = RodeoProgressStore14973(defaults: defaults)
        let seen = ShowdownSeenStore14973(defaults: defaults)
        let deck = makeCards(2)
        let game = RodeoViewModel14973(progressStore: progress, seenStore: seen, initialBank: deck)
        for _ in 0...RodeoRules14919.keptPlays {
            game.setGuess(try XCTUnwrap(game.currentCard).answer)
            game.lockGuess()
            game.advanceToNextCard()
        }
        let count = RodeoRules14919.keptPlays + 1
        XCTAssertEqual(game.run, count)
        let reopened = RodeoViewModel14973(
            cardsFetcher: {
                RodeoCardsResponse14919(
                    cards: deck,
                    readAt: "",
                    count: 2,
                    byTopic: [:],
                    minPercent: 5,
                    maxPercent: 95,
                    readyForSwitch: true
                )
            },
            progressStore: progress,
            seenStore: seen
        )
        await reopened.loadIfNeeded()
        XCTAssertEqual(reopened.run, count)
        XCTAssertEqual(reopened.best, count)
        XCTAssertEqual(reopened.plays.count, RodeoRules14919.keptPlays)
    }

    func testStartOverClearsProgressAndAdvancesOffReveal() {
        let (defaults, suiteName) = makeDefaults("startover")
        defer { defaults.removePersistentDomain(forName: suiteName) }

        let seenStore = ShowdownSeenStore14973(defaults: defaults, key: "seen")
        let progressStore = RodeoProgressStore14973(defaults: defaults, key: "progress")
        let cards = makeCards(4)

        let vm = RodeoViewModel14973(
            progressStore: progressStore,
            seenStore: seenStore,
            randomSource: { 0.999 },
            initialBank: cards
        )
        let firstId = vm.currentCard?.id
        vm.setGuess(vm.currentCard!.answer)
        vm.lockGuess()
        XCTAssertEqual(vm.phase, .reveal)

        vm.startOver()
        XCTAssertEqual(vm.phase, .guess)
        XCTAssertEqual(vm.run, 0)
        XCTAssertEqual(vm.best, 0)
        XCTAssertTrue(vm.plays.isEmpty)
        XCTAssertTrue(progressStore.load().plays.isEmpty)
        XCTAssertNotEqual(vm.currentCard?.id, firstId)
    }

    func testOnlyCardCannotExtendTheRunUntilTheBankHasAnotherCard() async throws {
        let (defaults, suite) = makeDefaults("one-card")
        defer { defaults.removePersistentDomain(forName: suite) }
        let progress = RodeoProgressStore14973(defaults: defaults)
        let seen = ShowdownSeenStore14973(defaults: defaults)
        let deck = makeCards(2)
        func response(_ cards: [RodeoCard14919]) -> RodeoCardsResponse14919 {
            RodeoCardsResponse14919(
                cards: cards,
                readAt: "",
                count: cards.count,
                byTopic: [:],
                minPercent: 5,
                maxPercent: 95,
                readyForSwitch: false
            )
        }
        let only = response([deck[0]])
        let more = response(deck)
        let game = RodeoViewModel14973(cardsFetcher: { only }, progressStore: progress, seenStore: seen)
        await game.loadIfNeeded()
        game.setGuess(try XCTUnwrap(game.currentCard).answer)
        game.lockGuess()
        game.advanceToNextCard()
        guard case .failed = game.phase else { return XCTFail("Repeated the only available card") }
        await game.loadBank()
        guard case .failed = game.phase else { return XCTFail("Retry dealt the same card again") }
        XCTAssertEqual(game.run, 1)
        let later = RodeoViewModel14973(cardsFetcher: { more }, progressStore: progress, seenStore: seen)
        await later.loadIfNeeded()
        XCTAssertEqual(later.phase, .guess)
        XCTAssertEqual(later.currentCard, deck[1])
        XCTAssertEqual(later.run, 1)
    }

    func testEarlyHandicapNoteMatchesTheFirstPossibleTip() {
        let plays = (0..<RodeoRules14919.minCardsForALine).map { i in
            RodeoPlay14919(cardId: "example-\(i)", topic: .sports, answer: 10, guess: 25)
        }
        XCTAssertTrue(RodeoRules14919.insightLines(Array(plays.dropLast())).isEmpty)
        XCTAssertFalse(RodeoRules14919.insightLines(plays).isEmpty)
        XCTAssertTrue(RodeoCopy14973.insightsEarlyNote.contains("\(plays.count) similar cards"))
    }

    #if os(iOS)
    func testSafeRangeNamesOnlyGuessesTheSliderCanMake() throws {
        for (answer, expected) in [(5, "Safe window: 1% to 25%"), (95, "Safe window: 75% to 99%")] {
            let (defaults, suite) = makeDefaults("safe-range")
            defer { defaults.removePersistentDomain(forName: suite) }
            let card = RodeoCard14919(
                id: "edge",
                topic: .sports,
                prompt: "Example statement.",
                sub: "",
                answer: answer
            )
            let game = RodeoViewModel14973(
                progressStore: RodeoProgressStore14973(defaults: defaults),
                seenStore: ShowdownSeenStore14973(defaults: defaults),
                initialBank: [card]
            )
            game.setGuess(answer)
            game.lockGuess()
            let host = hostForMeasurement(RodeoView14973(vm: game), at: .large)
            let scene = try XCTUnwrap(UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first)
            let window = UIWindow(windowScene: scene)
            window.frame = CGRect(x: 0, y: 0, width: 390, height: 760)
            window.rootViewController = host
            window.makeKeyAndVisible()
            defer { window.isHidden = true; window.rootViewController = nil }
            host.view.frame = window.bounds
            DailyGameAXTreeCall227.ensureAutomationEnabled()
            func settle() {
                host.view.setNeedsLayout()
                host.view.layoutIfNeeded()
                RunLoop.current.run(until: Date().addingTimeInterval(0.12))
            }
            settle()

            XCTAssertTrue(
                DailyGameAXTreeCall227.collectScrollAwareStrings(in: host)
                    .contains { $0.contains(expected) },
                "Expected the reachable window: " + expected
            )
        }
    }
    #endif
    func testEmptyDeckAndNetworkErrorTransitionToFailedPhase() async {
        let (defaults, suiteName) = makeDefaults("errors")
        defer { defaults.removePersistentDomain(forName: suiteName) }

        let emptyVM = RodeoViewModel14973(
            cardsFetcher: {
                RodeoCardsResponse14919(
                    cards: [],
                    readAt: "2026-12-07T08:00:00Z",
                    count: 0,
                    byTopic: [:],
                    minPercent: 5,
                    maxPercent: 95,
                    readyForSwitch: true
                )
            },
            progressStore: RodeoProgressStore14973(defaults: defaults, key: "p1"),
            seenStore: ShowdownSeenStore14973(defaults: defaults, key: "s1")
        )
        await emptyVM.loadBank()
        XCTAssertEqual(emptyVM.phase, .failed(RodeoCopy14973.notEnoughCardsMessage))

        let successVM = RodeoViewModel14973(
            cardsFetcher: {
                RodeoCardsResponse14919(
                    cards: self.makeCards(2),
                    readAt: "2026-12-07T12:21:00Z",
                    count: 2,
                    byTopic: [:],
                    minPercent: 5,
                    maxPercent: 95,
                    readyForSwitch: true
                )
            },
            progressStore: RodeoProgressStore14973(defaults: defaults, key: "p_ok"),
            seenStore: ShowdownSeenStore14973(defaults: defaults, key: "s_ok")
        )
        await successVM.loadBank()
        XCTAssertEqual(successVM.phase, .guess)
        XCTAssertEqual(
            successVM.numbersReadLine,
            "The numbers on these cards were read at 4:21 AM PT on Mon Dec 7."
        )

        struct TestBoom: Error {}
        let failingVM = RodeoViewModel14973(
            cardsFetcher: { throw TestBoom() },
            progressStore: RodeoProgressStore14973(defaults: defaults, key: "p2"),
            seenStore: ShowdownSeenStore14973(defaults: defaults, key: "s2")
        )
        await failingVM.loadBank()
        XCTAssertEqual(failingVM.phase, .failed(RodeoCopy14973.loadErrorFallback))
    }

    #if os(iOS)
    func testAllRodeoStatesRenderCleanlyAt390DefaultAndAccessibility5() throws {
        let (defaults, suiteName) = makeDefaults("renders")
        defer { defaults.removePersistentDomain(forName: suiteName) }

        let priorPlays = [
            RodeoPlay14919(cardId: "p1", topic: .sports, answer: 62, guess: 55),
            RodeoPlay14919(cardId: "p2", topic: .sports, answer: 38, guess: 44),
            RodeoPlay14919(cardId: "p3", topic: .sports, answer: 71, guess: 64),
            RodeoPlay14919(cardId: "p4", topic: .screenAndMusic, answer: 18, guess: 42),
            RodeoPlay14919(cardId: "p5", topic: .screenAndMusic, answer: 29, guess: 51),
            RodeoPlay14919(cardId: "p6", topic: .spaceAndTech, answer: 52, guess: 50),
        ]
        let progressStore = RodeoProgressStore14973(defaults: defaults, key: "render_prog")
        progressStore.save(plays: priorPlays, best: 4)
        let seenStore = ShowdownSeenStore14973(defaults: defaults, key: "render_seen")

        let deck = [
            RodeoCard14919(
                id: "card-1",
                topic: .worldAndMoney,
                prompt: "Monthly port volume exceeds ten million containers before December ends.",
                sub: "Based on year-end customs tallies.",
                answer: 64
            ),
            RodeoCard14919(
                id: "card-2",
                topic: .spaceAndTech,
                prompt: "Next orbital test flight clears upper-stage relight on the first try.",
                sub: "Resolves after official flight log.",
                answer: 78
            ),
        ]

        let guessVM = RodeoViewModel14973(
            progressStore: progressStore,
            seenStore: seenStore,
            randomSource: { 0.999 },
            initialBank: deck,
            initialGuess: 61,
            initialReadAt: "2026-12-07T12:21:00Z"
        )
        try renderAndVerify(
            view: RodeoView14973(vm: guessVM),
            fileName: "rodeo-guess-default-390.png",
            dynamicType: .large,
            height: 1280,
            expectedWords: [
                "Oddly Fun Rodeo",
                "This run",
                "Best run",
                "Handicap",
                "What chance does the world give this?",
                "61%",
                "+1",
                "Lock it in",
                "Pure Luck",
                "The numbers on these cards were read at 4:21 AM PT on Mon Dec 7.",
            ],
            forbiddenWords: ["A prototype", "do not update"],
            expectedAccessibilityLabelCounts: [
                "Down 1": 1,
                "Up 1": 1,
            ]
        )
        try renderAndVerify(
            view: RodeoView14973(vm: guessVM),
            fileName: "rodeo-guess-ax5-390.png",
            dynamicType: .accessibility5,
            height: 5750,
            expectedWords: [
                "Oddly Fun Rodeo",
                "61%",
                "Lock it in",
                "Your handicap",
                "Pure Luck",
                "Start over",
                "4:21 AM PT on Mon Dec 7.",
            ],
            forbiddenWords: ["A prototype", "do not update"]
        )

        // Safe reveal
        let revealSafeVM = RodeoViewModel14973(
            progressStore: progressStore,
            seenStore: seenStore,
            randomSource: { 0.999 },
            initialBank: deck,
            initialReadAt: "2026-12-07T12:21:00Z"
        )
        revealSafeVM.setGuess(58) // answer 64 -> miss 6
        revealSafeVM.lockGuess()
        try renderAndVerify(
            view: RodeoView14973(vm: revealSafeVM),
            fileName: "rodeo-reveal-safe-default-390.png",
            dynamicType: .large,
            height: 1280,
            expectedWords: [
                "World 64%",
                "You 58%",
                "Safe window: 44% to 84%",
                "Safe. Off by 6 points.",
                "Next card",
                "Pure Luck",
                "The numbers on these cards were read at 4:21 AM PT on Mon Dec 7.",
            ],
            forbiddenWords: ["A prototype", "44%–84%"]
        )
        try renderAndVerify(
            view: RodeoView14973(vm: revealSafeVM),
            fileName: "rodeo-reveal-safe-ax5-390.png",
            dynamicType: .accessibility5,
            height: 6150,
            expectedWords: [
                "World 64%",
                "You 58%",
                "Safe window: 44% to 84%",
                "Safe.",
                "Next card",
                "Pure Luck",
                "Start over",
                "4:21 AM PT on Mon Dec 7.",
            ],
            forbiddenWords: ["A prototype", "44%–84%"]
        )

        // Ended reveal (fresh stores so card-1 is evaluated deterministically)
        let endedProgressStore = RodeoProgressStore14973(defaults: defaults, key: "render_prog_ended")
        endedProgressStore.save(plays: priorPlays, best: 4)
        let endedSeenStore = ShowdownSeenStore14973(defaults: defaults, key: "render_seen_ended")
        let endedVM = RodeoViewModel14973(
            progressStore: endedProgressStore,
            seenStore: endedSeenStore,
            randomSource: { 0.999 },
            initialBank: deck,
            initialReadAt: "2026-12-07T12:21:00Z"
        )
        endedVM.setGuess(15) // answer 64 -> miss 49
        endedVM.lockGuess()
        try renderAndVerify(
            view: RodeoView14973(vm: endedVM),
            fileName: "rodeo-reveal-ended-default-390.png",
            dynamicType: .large,
            height: 1300,
            expectedWords: [
                "World 64%",
                "You 15%",
                "Safe window: 44% to 84%",
                "Off by 49 points.",
                "Ride again",
                "Start over",
                "The numbers on these cards were read at 4:21 AM PT on Mon Dec 7.",
            ],
            forbiddenWords: ["A prototype", "44%–84%"]
        )
    }

    private func renderOutDir() -> URL? {
        guard let raw = ProcessInfo.processInfo.environment["BL_SAVE_RODEO_RENDERS_DIR"], !raw.isEmpty else {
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
        forbiddenWords: [String],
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
        fmt.scale = height > 2400 ? 1.0 : 2.0
        fmt.opaque = true
        let image = UIGraphicsImageRenderer(size: bounds.size, format: fmt).image { ctx in
            if !host.view.drawHierarchy(in: host.view.bounds, afterScreenUpdates: true) {
                host.view.layer.render(in: ctx.cgContext)
            }
        }

        if let outDir = renderOutDir(), let png = image.pngData() {
            try png.write(to: outDir.appendingPathComponent(fileName))
        }

        guard let cg = image.cgImage else {
            XCTFail("Missing CGImage for \(fileName)")
            return
        }
        let joined = try recognizeTiledText(in: cg)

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
        if !expectedAccessibilityLabelCounts.isEmpty {
            let strings = DailyGameAXTreeCall227.collectScrollAwareStrings(in: host)
            for (label, expectedCount) in expectedAccessibilityLabelCounts {
                let actual = strings.filter { $0 == label }.count
                XCTAssertEqual(actual, expectedCount, "Expected \(expectedCount) '\(label)' accessibility nodes in \(fileName), got \(actual): \(strings)")
            }
        }
    }
    private func recognizeTiledText(in cgImage: CGImage) throws -> String {
        let bandHeight = 1400
        let overlap = 200
        if cgImage.height <= bandHeight {
            let req = VNRecognizeTextRequest()
            req.recognitionLevel = .accurate
            req.usesLanguageCorrection = false
            try VNImageRequestHandler(cgImage: cgImage, options: [:]).perform([req])
            return (req.results ?? [])
                .compactMap { $0.topCandidates(1).first?.string }
                .joined(separator: " ")
        }
        var chunks: [String] = []
        var y = 0
        while y < cgImage.height {
            let h = min(bandHeight, cgImage.height - y)
            let rect = CGRect(x: 0, y: y, width: cgImage.width, height: h)
            if let slice = cgImage.cropping(to: rect) {
                let req = VNRecognizeTextRequest()
                req.recognitionLevel = .accurate
                req.usesLanguageCorrection = false
                try VNImageRequestHandler(cgImage: slice, options: [:]).perform([req])
                chunks.append(contentsOf: (req.results ?? []).compactMap { $0.topCandidates(1).first?.string })
            }
            if y + h >= cgImage.height { break }
            y += bandHeight - overlap
        }
        return chunks.joined(separator: " ")
    }
    #endif
}
