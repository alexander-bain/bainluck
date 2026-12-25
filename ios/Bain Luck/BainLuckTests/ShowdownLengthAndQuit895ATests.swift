import XCTest
import SwiftUI
@testable import Bain_Luck

#if os(iOS)
import UIKit
#endif

/// `895 A` / `#16671` — Same-phone iPhone Showdown:
/// selectable round length (`5`, `10`, `15` where available, defaulting to `10`),
/// save/resume across all lengths, and confirmed mid-round `Quit game` without
/// recording a result (leaving ordinary `Back` resume behavior intact).
@MainActor
final class ShowdownLengthAndQuit895ATests: XCTestCase {

    // MARK: - Helpers

    private func makeBank(count: Int) -> [RodeoCard14919] {
        let topics = RodeoTopic14919.allCases
        let answers = [34, 62, 47, 73, 28, 56, 81, 19, 64, 41, 77, 30, 68, 52, 23, 85, 39, 71, 44, 59]
        return (0..<count).map { idx in
            let num = idx + 1
            return RodeoCard14919(
                id: "sd895-\(num)",
                cardId: num,
                marketId: 89500 + num,
                outcomeId: 99500 + num,
                topic: topics[idx % topics.count],
                prompt: "Synthetic card prompt #\(num) stays crisp and readable on iPhone.",
                sub: "Made-up example card #\(num) for round-length checks.",
                answer: answers[idx % answers.count]
            )
        }
    }

    private func makeIsolatedDefaults() -> (UserDefaults, String) {
        let suite = "ShowdownLengthAndQuit895ATests-\(UUID().uuidString)"
        let defaults = UserDefaults(suiteName: suite)!
        defaults.removePersistentDomain(forName: suite)
        return (defaults, suite)
    }

    private func fixedRNG(_ seed: UInt64 = 17) -> () -> Double {
        var state = seed
        return {
            state = (1_664_525 &* state &+ 1_013_904_223) & 0xffff_ffff
            return Double(state) / 4_294_967_296
        }
    }

    private func makeResponse(count: Int) -> RodeoCardsResponse14919 {
        let bank = makeBank(count: count)
        return RodeoCardsResponse14919(
            cards: bank,
            readAt: "2026-12-24T18:00:00+00:00",
            count: bank.count,
            byTopic: [:],
            minPercent: 5,
            maxPercent: 95,
            readyForSwitch: true
        )
    }

    // MARK: - Bank Availability & Defaults

    func testAvailableRoundLengthsAndDefaultsMatchBankSize() async {
        let cases: [(bankCount: Int, expectedOptions: [Int], expectedDefault: Int, shouldFail: Bool)] = [
            (4, [], 10, true),
            (5, [5], 5, false),
            (9, [5], 5, false),
            (10, [5, 10], 10, false),
            (14, [5, 10], 10, false),
            (15, [5, 10, 15], 10, false),
            (20, [5, 10, 15], 10, false),
        ]

        for testCase in cases {
            let (defaults, suite) = makeIsolatedDefaults()
            defer { defaults.removePersistentDomain(forName: suite) }

            XCTAssertEqual(
                ShowdownRules14919.availableRoundLengths(bankCount: testCase.bankCount),
                testCase.expectedOptions,
                "Unexpected options for bankCount=\(testCase.bankCount)"
            )
            XCTAssertEqual(
                ShowdownRules14919.defaultRoundLength(bankCount: testCase.bankCount),
                testCase.expectedDefault,
                "Unexpected default for bankCount=\(testCase.bankCount)"
            )

            let vm = ShowdownViewModel14973(
                cardsFetcher: { self.makeResponse(count: testCase.bankCount) },
                randomSource: fixedRNG(),
                winChanceRounds: 50,
                seenStore: ShowdownSeenStore14973(defaults: defaults)
            )
            await vm.loadIfNeeded()

            if testCase.shouldFail {
                XCTAssertEqual(vm.phase, .failed(ShowdownCopy14973.notEnoughCardsMessage))
            } else {
                XCTAssertEqual(vm.phase, .setup, "Expected setup for bankCount=\(testCase.bankCount)")
                XCTAssertEqual(vm.availableCardCounts, testCase.expectedOptions)
                XCTAssertEqual(vm.selectedCardCount, testCase.expectedDefault)
            }
        }
    }

    func testSelectingUnavailableLengthIsIgnored() {
        let (defaults, suite) = makeIsolatedDefaults()
        defer { defaults.removePersistentDomain(forName: suite) }

        let vm = ShowdownViewModel14973(
            randomSource: fixedRNG(),
            winChanceRounds: 50,
            seenStore: ShowdownSeenStore14973(defaults: defaults),
            initialBank: makeBank(count: 10)
        )
        XCTAssertEqual(vm.availableCardCounts, [5, 10])
        XCTAssertEqual(vm.selectedCardCount, 10)

        vm.selectCardCount(15)
        XCTAssertEqual(vm.selectedCardCount, 10)

        vm.selectCardCount(5)
        XCTAssertEqual(vm.selectedCardCount, 5)
    }

    // MARK: - Full Rounds at 5 and 15 Cards

    func testFullFiveCardAndFifteenCardRoundsCompleteAndRetainSelection() {
        for length in [5, 15] {
            let (defaults, suite) = makeIsolatedDefaults()
            defer { defaults.removePersistentDomain(forName: suite) }

            let vm = ShowdownViewModel14973(
                randomSource: fixedRNG(UInt64(length)),
                winChanceRounds: 40,
                seenStore: ShowdownSeenStore14973(defaults: defaults),
                initialBank: makeBank(count: 20)
            )
            vm.typedNames = ["Sora", "Mina"]
            vm.selectCardCount(length)
            vm.startRound()

            XCTAssertEqual(vm.phase, .guess)
            XCTAssertEqual(vm.cards.count, length)
            XCTAssertEqual(vm.activeRoundCardCount, length)
            XCTAssertEqual(vm.luckGuesses.count, length)

            for cardIdx in 0..<length {
                XCTAssertEqual(vm.currentIndex, cardIdx)
                vm.setGuess(45, forSeat: 0)
                vm.setGuess(55, forSeat: 1)
                vm.revealCurrentCard()
                XCTAssertEqual(vm.phase, .reveal)
                XCTAssertEqual(vm.cardsRemainForBoard, cardIdx + 1 < length)
                vm.advanceAfterReveal()
            }

            XCTAssertEqual(vm.phase, .final)
            XCTAssertEqual(vm.endChartModel?.cardCount, length)
            let headline = ShowdownCopy14973.finalHeadline(winners: vm.cardWinners, totalCards: vm.activeRoundCardCount)
            XCTAssertTrue(headline.contains(" of \(length) cards"), "Unexpected headline: \(headline)")
            let luckLine = ShowdownCopy14973.pureLuckGuessesLine(vm.luckGuesses, totalCards: vm.activeRoundCardCount)
            XCTAssertEqual(luckLine.components(separatedBy: "%").count - 1, length)

            // Play again keeps chosen length.
            vm.startRound()
            XCTAssertEqual(vm.phase, .guess)
            XCTAssertEqual(vm.cards.count, length)
            XCTAssertEqual(vm.selectedCardCount, length)
        }
    }

    // MARK: - Save & Resume Across Lengths (Back Unchanged)

    func testSaveAndResumePreservesFiveTenAndFifteenCardRoundsInGuessAndReveal() {
        for length in [5, 10, 15] {
            for expectReveal in [false, true] {
                let (defaults, suite) = makeIsolatedDefaults()
                defer { defaults.removePersistentDomain(forName: suite) }

                let store = ShowdownSeenStore14973(defaults: defaults)
                let first = ShowdownViewModel14973(
                    randomSource: fixedRNG(UInt64(length * 3)),
                    winChanceRounds: 30,
                    seenStore: store,
                    initialBank: makeBank(count: 20)
                )
                first.typedNames = ["Sora", "Mina"]
                first.selectCardCount(length)
                first.startRound()
                first.setGuess(37, forSeat: 0)
                first.setGuess(63, forSeat: 1)
                if expectReveal {
                    first.revealCurrentCard()
                }

                let reopened = ShowdownViewModel14973(
                    randomSource: fixedRNG(999),
                    winChanceRounds: 30,
                    seenStore: store
                )
                XCTAssertEqual(reopened.phase, expectReveal ? .reveal : .guess)
                XCTAssertEqual(reopened.cards.count, length)
                XCTAssertEqual(reopened.selectedCardCount, length)
                XCTAssertEqual(reopened.activeRoundCardCount, length)
                XCTAssertEqual(reopened.currentIndex, 0)
                XCTAssertEqual(reopened.typedNames, ["Sora", "Mina"])
                XCTAssertEqual(reopened.guesses, [37, 63])
            }
        }
    }

    // MARK: - Confirmed Quit From Guess & Reveal

    func testQuitRoundFromGuessAndRevealDiscardsOnlyUnfinishedRound() {
        for quitAfterReveal in [false, true] {
            let (defaults, suite) = makeIsolatedDefaults()
            defer { defaults.removePersistentDomain(forName: suite) }

            let store = ShowdownSeenStore14973(defaults: defaults)
            let vm = ShowdownViewModel14973(
                randomSource: fixedRNG(quitAfterReveal ? 31 : 29),
                winChanceRounds: 30,
                seenStore: store,
                initialBank: makeBank(count: 20)
            )
            vm.typedNames = ["Sora", "Mina"]
            vm.selectCardCount(5)
            vm.startRound()
            vm.setGuess(42, forSeat: 0)
            vm.setGuess(66, forSeat: 1)
            if quitAfterReveal {
                vm.revealCurrentCard()
            }

            vm.quitRound()

            XCTAssertEqual(vm.phase, .setup)
            XCTAssertTrue(vm.seats.isEmpty)
            XCTAssertTrue(vm.cards.isEmpty)
            XCTAssertTrue(vm.luckGuesses.isEmpty)
            XCTAssertTrue(vm.history.isEmpty)
            XCTAssertNil(vm.endChartModel)
            XCTAssertEqual(vm.typedNames, ["Sora", "Mina"])
            XCTAssertEqual(vm.selectedCardCount, 5)
            XCTAssertEqual(vm.availableCardCounts, [5, 10, 15])

            // Fresh reopen lands in loading (no saved round to resume), not guess/reveal/final.
            let reopened = ShowdownViewModel14973(
                randomSource: fixedRNG(123),
                winChanceRounds: 30,
                seenStore: store
            )
            XCTAssertEqual(reopened.phase, .loading)
            XCTAssertTrue(reopened.cards.isEmpty)
            XCTAssertTrue(reopened.seats.isEmpty)
        }
    }

    // MARK: - Copy Guard

    func testDynamicCopyMatchesTenCardDefaultsAndHasNoLongDashes() {
        XCTAssertEqual(ShowdownCopy14973.tagline(cardCount: 10), ShowdownCopy14973.tagline)
        XCTAssertEqual(ShowdownCopy14973.cardRuleLine(cardCount: 10), ShowdownCopy14973.cardRuleLine)
        XCTAssertEqual(ShowdownCopy14973.setupBulletAllCards(count: 10), ShowdownCopy14973.setupBulletAllTenCards)
        XCTAssertEqual(ShowdownCopy14973.dealCardsButton(count: 10), ShowdownCopy14973.dealTenCardsButton)
        XCTAssertEqual(ShowdownCopy14973.playAgainNewCardsButton(count: 10), ShowdownCopy14973.playAgainNewCardsButton)
        XCTAssertEqual(ShowdownCopy14973.playAgainMoreCardsButton(count: 10), ShowdownCopy14973.playAgainMoreCardsButton)

        let allNewCopy = [
            ShowdownCopy14973.tagline(cardCount: 5),
            ShowdownCopy14973.tagline(cardCount: 15),
            ShowdownCopy14973.cardRuleLine(cardCount: 5),
            ShowdownCopy14973.cardRuleLine(cardCount: 15),
            ShowdownCopy14973.setupBulletAllCards(count: 5),
            ShowdownCopy14973.setupBulletAllCards(count: 15),
            ShowdownCopy14973.howManyCardsHeading,
            ShowdownCopy14973.cardCountOptionLabel(5),
            ShowdownCopy14973.cardCountOptionLabel(10),
            ShowdownCopy14973.cardCountOptionLabel(15),
            ShowdownCopy14973.dealCardsButton(count: 5),
            ShowdownCopy14973.dealCardsButton(count: 15),
            ShowdownCopy14973.quitGameButton,
            ShowdownCopy14973.quitConfirmTitle,
            ShowdownCopy14973.quitConfirmMessage,
            ShowdownCopy14973.quitConfirmAction,
            ShowdownCopy14973.quitCancelAction,
            ShowdownLinkCopy15350.linkShortBankUnavailableNote,
        ]
        for line in allNewCopy {
            XCTAssertFalse(line.contains("—"), "Long dash found in: \(line)")
            XCTAssertFalse(line.contains("–"), "En dash found in: \(line)")
        }
    }

    // MARK: - Checker Fix 1: Setup Header After Change Players (8053325894)

    func testSetupHeaderMatchesSelectedLengthAfterChangePlayersBothDirections() {
        let transitions: [(first: Int, next: Int)] = [(5, 15), (15, 5)]
        for transition in transitions {
            let (defaults, suite) = makeIsolatedDefaults()
            defer { defaults.removePersistentDomain(forName: suite) }

            let vm = ShowdownViewModel14973(
                randomSource: fixedRNG(UInt64(transition.first + transition.next)),
                winChanceRounds: 30,
                seenStore: ShowdownSeenStore14973(defaults: defaults),
                initialBank: makeBank(count: 20)
            )
            vm.typedNames = ["Sora", "Mina"]
            vm.selectCardCount(transition.first)
            vm.startRound()

            for _ in 0..<transition.first {
                vm.revealCurrentCard()
                vm.advanceAfterReveal()
            }
            XCTAssertEqual(vm.phase, .final)

            vm.returnToSetup()
            XCTAssertEqual(vm.phase, .setup)
            // Previous round cards stay retained to avoid repeats on the next deal.
            XCTAssertEqual(vm.cards.count, transition.first)

            vm.selectCardCount(transition.next)
            XCTAssertEqual(vm.activeRoundCardCount, transition.next)

            #if os(iOS)
            let ax = renderAndCollectAX(
                view: ShowdownView14973(viewModel: vm),
                height: 1120,
                savePath: nil
            )
            XCTAssertTrue(ax.contains(ShowdownCopy14973.tagline(cardCount: transition.next)))
            XCTAssertTrue(ax.contains(ShowdownCopy14973.cardRuleLine(cardCount: transition.next)))
            XCTAssertTrue(ax.contains(ShowdownCopy14973.dealCardsButton(count: transition.next)))
            XCTAssertFalse(ax.contains(ShowdownCopy14973.tagline(cardCount: transition.first)))
            #endif

            vm.startRound()
            XCTAssertEqual(vm.phase, .guess)
            XCTAssertEqual(vm.cards.count, transition.next)
            XCTAssertEqual(vm.activeRoundCardCount, transition.next)
        }
    }

    // MARK: - Checker Fix 2: Link Button With 5-9 Usable Cards (8053351125)

    private struct UnavailableLinkService895A: ShowdownLinkRoundServiceProtocol15350 {
        func createShowdownLinkRound15350(createKey: String) async throws -> ShowdownLinkRoundCreateResponse15350 {
            throw ShowdownLinkError15350.unavailable(nil)
        }
        func fetchShowdownLinkRound15350(roundCode: String, seatToken: String?) async throws -> ShowdownLinkRoundState15350 {
            throw ShowdownLinkError15350.unavailable(nil)
        }
        func submitShowdownLinkEntry15350(roundCode: String, submission: ShowdownLinkEntrySubmission15350) async throws -> ShowdownLinkRoundState15350 {
            throw ShowdownLinkError15350.unavailable(nil)
        }
        func createShowdownLinkRematch15350(roundCode: String, seatToken: String) async throws -> ShowdownLinkRematchResponse15350 {
            throw ShowdownLinkError15350.unavailable(nil)
        }
    }

    func testLinkButtonWithSevenCardsExplainsUnavailableAndKeepsFiveCardPlayUsable() async {
        let (defaults, suite) = makeIsolatedDefaults()
        defer { defaults.removePersistentDomain(forName: suite) }

        let vm = ShowdownViewModel14973(
            cardsFetcher: { self.makeResponse(count: 7) },
            randomSource: fixedRNG(71),
            winChanceRounds: 30,
            seenStore: ShowdownSeenStore14973(defaults: defaults),
            linkService: UnavailableLinkService895A(),
            linkStore: ShowdownLinkStore15350(defaults: defaults)
        )
        await vm.loadIfNeeded()
        XCTAssertEqual(vm.phase, .setup)
        XCTAssertEqual(vm.availableCardCounts, [5])
        XCTAssertEqual(vm.selectedCardCount, 5)

        await vm.startLinkRound()
        XCTAssertEqual(vm.phase, .setup)
        XCTAssertEqual(vm.linkFallbackNotice, ShowdownLinkCopy15350.linkShortBankUnavailableNote)
        XCTAssertNil(vm.activeLinkRoundVM)

        #if os(iOS)
        let ax = renderAndCollectAX(
            view: ShowdownView14973(viewModel: vm),
            height: 1120,
            savePath: nil
        )
        XCTAssertTrue(ax.contains(ShowdownLinkCopy15350.linkShortBankUnavailableNote))
        #endif

        // Same-phone five-card game remains playable and clears the link notice.
        vm.startRound()
        XCTAssertEqual(vm.phase, .guess)
        XCTAssertEqual(vm.cards.count, 5)
        XCTAssertNil(vm.linkFallbackNotice)
    }

    func testLinkButtonWithSevenCardsRecoveringToTenDealsTenCardLocalFallback() async {
        let (defaults, suite) = makeIsolatedDefaults()
        defer { defaults.removePersistentDomain(forName: suite) }

        let vm = ShowdownViewModel14973(
            cardsFetcher: { self.makeResponse(count: 10) },
            randomSource: fixedRNG(72),
            winChanceRounds: 30,
            seenStore: ShowdownSeenStore14973(defaults: defaults),
            linkService: UnavailableLinkService895A(),
            linkStore: ShowdownLinkStore15350(defaults: defaults),
            initialBank: makeBank(count: 7)
        )
        XCTAssertEqual(vm.phase, .setup)
        XCTAssertEqual(vm.availableCardCounts, [5])

        await vm.startLinkRound()
        XCTAssertEqual(vm.phase, .guess)
        XCTAssertEqual(vm.cards.count, 10)
        XCTAssertEqual(vm.selectedCardCount, 10)
        XCTAssertEqual(vm.linkFallbackNotice, ShowdownLinkCopy15350.linkFallbackToLocalNote)
    }

    // MARK: - Hosted View Checks & 390pt Captures

    #if os(iOS)
    func testSetupAndInPlayViewsExposeLengthOptionsAndQuitAndOptionallyCapture() throws {
        let (defaults, suite) = makeIsolatedDefaults()
        defer { defaults.removePersistentDomain(forName: suite) }

        let vm = ShowdownViewModel14973(
            randomSource: fixedRNG(55),
            winChanceRounds: 40,
            seenStore: ShowdownSeenStore14973(defaults: defaults),
            initialBank: makeBank(count: 20)
        )
        vm.typedNames = ["Sora", "Mina"]

        let renderDir = ProcessInfo.processInfo.environment["SHOWDOWN_895A_RENDER_DIR"]

        // 1. Setup (default 10, options 5 / 10 / 15)
        let setupAX = renderAndCollectAX(
            view: ShowdownView14973(viewModel: vm),
            height: 1120,
            savePath: renderDir.map { "\($0)/showdown-895a-setup-390.png" }
        )
        XCTAssertTrue(setupAX.contains(ShowdownCopy14973.howManyCardsHeading))
        XCTAssertTrue(setupAX.contains("5 cards"))
        XCTAssertTrue(setupAX.contains("10 cards"))
        XCTAssertTrue(setupAX.contains("15 cards"))
        XCTAssertTrue(setupAX.contains("Deal ten cards"))

        // 2. Select 5 cards -> Play -> Guess phase shows Quit game
        vm.selectCardCount(5)
        vm.startRound()
        vm.setGuess(40, forSeat: 0)
        vm.setGuess(65, forSeat: 1)

        let guessAX = renderAndCollectAX(
            view: ShowdownView14973(viewModel: vm),
            height: 1180,
            savePath: renderDir.map { "\($0)/showdown-895a-guess-quit-390.png" }
        )
        XCTAssertTrue(guessAX.contains("Card 1 of 5"))
        XCTAssertTrue(guessAX.contains(ShowdownCopy14973.quitGameButton))
        XCTAssertTrue(guessAX.contains(ShowdownCopy14973.backToOddlyFunButton))

        // 3. Reveal phase also shows Quit game
        vm.revealCurrentCard()
        let revealAX = renderAndCollectAX(
            view: ShowdownView14973(viewModel: vm),
            height: 1050,
            savePath: nil
        )
        XCTAssertTrue(revealAX.contains(ShowdownCopy14973.quitGameButton))

        // 4. Finish 5-card round -> Final screen uses "of 5 cards"
        vm.advanceAfterReveal()
        for _ in 1..<5 {
            vm.setGuess(44, forSeat: 0)
            vm.setGuess(58, forSeat: 1)
            vm.revealCurrentCard()
            vm.advanceAfterReveal()
        }
        let finalAX = renderAndCollectAX(
            view: ShowdownView14973(viewModel: vm),
            height: 1120,
            savePath: renderDir.map { "\($0)/showdown-895a-final-5-390.png" }
        )
        XCTAssertTrue(finalAX.contains("of 5 cards"))
        XCTAssertTrue(finalAX.contains("Most cards of five wins"))
    }

    private func renderAndCollectAX<V: View>(view: V, height: CGFloat, savePath: String?) -> String {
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

        var texts: [String] = []
        collectAXStrings(in: host.view, into: &texts)

        if let savePath {
            let fmt = UIGraphicsImageRendererFormat()
            fmt.scale = 2.0
            fmt.opaque = true
            let image = UIGraphicsImageRenderer(size: bounds.size, format: fmt).image { _ in
                _ = host.view.drawHierarchy(in: host.view.bounds, afterScreenUpdates: true)
            }
            if let data = image.pngData() {
                try? FileManager.default.createDirectory(
                    at: URL(fileURLWithPath: savePath).deletingLastPathComponent(),
                    withIntermediateDirectories: true
                )
                try? data.write(to: URL(fileURLWithPath: savePath))
            }
        }
        return texts.joined(separator: "\n")
    }

    private func collectAXStrings(in view: UIView, into out: inout [String]) {
        if let label = view.accessibilityLabel, !label.isEmpty {
            out.append(label)
        }
        if let value = view.accessibilityValue, !value.isEmpty {
            out.append(value)
        }
        if let elems = view.accessibilityElements {
            for elem in elems {
                if let obj = elem as? NSObject {
                    if let label = obj.accessibilityLabel, !label.isEmpty {
                        out.append(label)
                    }
                    if let value = obj.accessibilityValue, !value.isEmpty {
                        out.append(value)
                    }
                }
            }
        }
        for sub in view.subviews {
            collectAXStrings(in: sub, into: &out)
        }
    }
    #endif
}
