import Foundation
import SwiftUI
#if canImport(UIKit)
import UIKit
#endif
import XCTest
@testable import Bain_Luck

/// `#15232` Call 249:
/// - Reveal verdict first at title size: Call 247 circle mark + heading + points.
/// - Right (Call 207 rule) uses green check circle + green points; not-right uses red cross circle + ordinary ink.
/// - Row cards (`.versus`, `.leader`) mark the right row with a green check + heavier border and the player's
///   tapped row with a `"You"` chip, removing `"Your pick:"` and `"The world:"` sentences.
/// - Slider cards (and cards without `tapOptions`) keep `"The world:"` and `"Your pick:"`.
@MainActor
final class DailyGameRevealCall249Tests: XCTestCase {

    private func makeIsolatedTracker() -> DailyGameReturnPing12619 {
        let suiteName = "DailyGameRevealCall249.\(UUID().uuidString)"
        let defaults = UserDefaults(suiteName: suiteName)!
        defaults.removePersistentDomain(forName: suiteName)
        return DailyGameReturnPing12619(defaults: defaults, deliveryAllowed: { false })
    }

    private func makeIsolatedGroupStore() -> DailyGameGroupStore12619 {
        let suiteName = "DailyGameRevealCall249Group.\(UUID().uuidString)"
        let defaults = UserDefaults(suiteName: suiteName)!
        defaults.removePersistentDomain(forName: suiteName)
        return DailyGameGroupStore12619(defaults: defaults)
    }

    private func harborGullsPack() -> DailyGamePack12619 {
        let cards: [DailyGameCard12619] = [
            DailyGameCard12619(
                id: "c01",
                kind: .side,
                topic: "Sports",
                emoji: "⛵️",
                prompt: "More likely than even that the Harbor Gulls win the 2027 cup?",
                short: "the Harbor Gulls win the 2027 cup",
                context: "Harbor Gulls have reached three straight finals.",
                answer: 64
            ),
            DailyGameCard12619(
                id: "c02",
                kind: .versus,
                topic: "Sports",
                emoji: "🏒",
                prompt: "Which team is likelier?",
                short: "the Harbor Gulls win the 2027 cup",
                context: "Harbor Gulls return their top line.",
                tapOptions: [
                    DailyGameTapOption12619(label: "the Harbor Gulls win the 2027 cup", short: "Harbor Gulls", emoji: "🕊️", percent: 64),
                    DailyGameTapOption12619(label: "the Iron Bay Wolves win the 2027 cup", short: "Iron Bay Wolves", emoji: "🐺", percent: 36),
                ]
            ),
            DailyGameCard12619(
                id: "c03",
                kind: .four,
                topic: "Sports",
                emoji: "🏆",
                prompt: "What chance do the Harbor Gulls have to win the 2027 cup?",
                short: "the Harbor Gulls win the 2027 cup",
                context: "Season opens in October.",
                answer: 64,
                percentOptions: [20, 42, 64, 85]
            ),
            DailyGameCard12619(
                id: "c04",
                kind: .leader,
                topic: "Sports",
                emoji: "🥇",
                prompt: "Who leads the 2027 cup race?",
                short: "2027 cup favorite",
                context: "Top contenders heading into camp.",
                tapOptions: [
                    DailyGameTapOption12619(label: "the Harbor Gulls win the 2027 cup", short: "Harbor Gulls", emoji: "🕊️", percent: 54),
                    DailyGameTapOption12619(label: "the North Pier Foxes win the 2027 cup", short: "North Pier Foxes", emoji: "🦊", percent: 26),
                    DailyGameTapOption12619(label: "the South Shoal Bears win the 2027 cup", short: "South Shoal Bears", emoji: "🐻", percent: 20),
                ]
            ),
            DailyGameCard12619(
                id: "c05",
                kind: .chance,
                topic: "Sports",
                emoji: "🎯",
                prompt: "What chance that the Harbor Gulls win the 2027 cup?",
                short: "the Harbor Gulls win the 2027 cup",
                context: "Strong goaltending keeps the Harbor Gulls near the top.",
                answer: 64
            ),
            DailyGameCard12619(
                id: "c06",
                kind: .count,
                topic: "Sports",
                emoji: "🥅",
                prompt: "How many wins for the Harbor Gulls?",
                short: "Harbor Gulls wins",
                context: "Short season benchmark.",
                answer: 12,
                maxCount: 20,
                stepPenalty: 2,
                noun: "wins"
            ),
            DailyGameCard12619(
                id: "c07",
                kind: .duo,
                topic: "Sports",
                emoji: "⚖️",
                prompt: "Split the 2027 cup chances",
                short: "Harbor Gulls vs Iron Bay",
                context: "Two division rivals.",
                parts: [
                    DailyGameAnswerPart12619(label: "Harbor Gulls", short: "Gulls", emoji: "🕊️", percent: 64, answer: 64),
                    DailyGameAnswerPart12619(label: "Iron Bay", short: "Iron Bay", emoji: "🐺", percent: 36, answer: 36),
                ]
            ),
        ]
        return DailyGamePack12619(
            id: "2027-01-15",
            code: "GULLS",
            asOf: "9:00 AM ET",
            perRound: 4,
            steps: [
                DailyGameStepInfo12619(name: "Easy", how: "Tap the better pick."),
                DailyGameStepInfo12619(name: "Hard", how: "Slide closer to the world."),
            ],
            coinTaps: [1, 1, 2, 0, nil, nil, nil],
            coinSliders: [nil, nil, nil, nil, 40, 8, 40 * DailyGameScoring12619.duoBase + 60],
            topics: ["Sports"],
            cards: cards
        )
    }

    private func makeEdition() -> DailyGameEdition12619 {
        DailyGameEdition12619(
            day: "2027-01-15",
            todayDay: "2027-01-15",
            isToday: true,
            editionCode: "GULLS",
            frozenAt: nil,
            pack: harborGullsPack()
        )
    }

    #if os(iOS)
    func testLockedSliderShowsTheSamePureLuckGuessAsTheScore() {
        let edition = makeEdition()
        let index = 4
        let vm = DailyGameViewModel12619(tracker: makeIsolatedTracker(), runClockLoop: false)
        vm.seedForTesting(edition, startAtIndex: index, answers: Array(repeating: 0, count: index), phase: .playingCard)
        vm.updateSliderGuess(58)
        vm.lockInCurrentAnswer()
        let view = NavigationStack {
            DailyGameView12619(vm: vm, isSignedIn: false, groupStore: makeIsolatedGroupStore())
        }
        let (image, labels, _) = Self.renderReveal(view, dynamicType: .large, uiSize: .large)
        if let exportDir = ProcessInfo.processInfo.environment["EXPORT_15329_C1_DIR"]
            ?? ProcessInfo.processInfo.environment["TEST_RUNNER_EXPORT_15329_C1_DIR"],
           let png = image.pngData() {
            try? FileManager.default.createDirectory(atPath: exportDir, withIntermediateDirectories: true)
            try? png.write(to: URL(fileURLWithPath: exportDir).appendingPathComponent("15329-f03-slider-reveal-390.png"))
        }
        XCTAssertTrue(labels.joined(separator: " ").contains("Pure Luck picked: 40%"), "\(labels)")
    }

    func testDraftD3AndCall290ShowAwayPhraseOnlyOnNonExactChanceReveals() throws {
        XCTAssertEqual(
            DailyGameCopy12619.revealScoreLine(points: 16, miss: 4, isChance: true, isExact: false),
            "4 points away. +16 pts"
        )
        XCTAssertEqual(
            DailyGameCopy12619.revealScoreLine(points: 19, miss: 1, isChance: true, isExact: false),
            "1 point away. +19 pts"
        )
        XCTAssertEqual(
            DailyGameCopy12619.revealScoreLine(points: 20, miss: 0, isChance: true, isExact: true),
            "+20 pts"
        )
        XCTAssertEqual(
            DailyGameCopy12619.revealScoreLine(points: 18, miss: 3, isChance: false, isExact: false),
            "+18 pts"
        )
        XCTAssertEqual(
            DailyGameCopy12619.revealScoreLine(points: 10, miss: 0, isChance: false, isExact: true),
            "+10 pts"
        )
        XCTAssertEqual(
            DailyGameCopy12619.revealScoreLine(points: 0, miss: 1, isChance: false, isExact: false),
            "+0 pts"
        )
        XCTAssertEqual(
            DailyGameCopy12619.revealScoreLine(points: 0, miss: nil, isChance: true, isExact: false),
            "+0 pts"
        )

        let edition = makeEdition()

        // 1. .chance (index 4, answer 64) with non-exact guess 58 => "6 points away. +14 pts".
        let chanceCard = edition.pack.cards[4]
        let chancePts = DailyGameScoring12619.pointsFor(chanceCard, guess: 58)
        let awayView = makeRevealView(edition: edition, cardIndex: 4, guess: 58, points: chancePts)
        let (awayImg, awayLabels, _) = Self.renderReveal(awayView, dynamicType: .large, uiSize: .large)
        XCTAssertTrue(awayLabels.contains("6 points away. +14 pts"), "Missing '6 points away. +14 pts' in \(awayLabels)")
        XCTAssertTrue(try DailyGameAXTreeCall227.drawnEllipsisLines(in: awayImg).isEmpty)

        // 2. .count (index 5) with non-exact guess 11 => earned points alone, no "away" phrase.
        let countCard = edition.pack.cards[5]
        let countPts = DailyGameScoring12619.pointsFor(countCard, guess: 11)
        let countView = makeRevealView(edition: edition, cardIndex: 5, guess: 11, points: countPts)
        let (_, countLabels, _) = Self.renderReveal(countView, dynamicType: .large, uiSize: .large)
        XCTAssertTrue(countLabels.contains("+\(countPts) pts"), "Missing '+\(countPts) pts' on .count reveal: \(countLabels)")
        XCTAssertFalse(countLabels.joined(separator: " ").contains("away"), ".count reveal must not show 'away': \(countLabels)")

        // 3. .duo two-slider (index 6) with non-exact guess => earned points alone, no "away" phrase.
        let duoCard = edition.pack.cards[6]
        let duoGuess = 62 * DailyGameScoring12619.duoBase + 38
        let duoPts = DailyGameScoring12619.pointsFor(duoCard, guess: duoGuess)
        let duoView = makeRevealView(edition: edition, cardIndex: 6, guess: duoGuess, points: duoPts)
        let (_, duoLabels, _) = Self.renderReveal(duoView, dynamicType: .large, uiSize: .large)
        XCTAssertTrue(duoLabels.contains("+\(duoPts) pts"), "Missing '+\(duoPts) pts' on .duo reveal: \(duoLabels)")
        XCTAssertFalse(duoLabels.joined(separator: " ").contains("away"), ".duo reveal must not show 'away': \(duoLabels)")

        // 4. Tap card (.side, index 0) => earned points alone, no "away" phrase.
        let sideCard = edition.pack.cards[0]
        let sidePts = DailyGameScoring12619.pointsFor(sideCard, guess: 1)
        let sideView = makeRevealView(edition: edition, cardIndex: 0, guess: 1, points: sidePts)
        let (_, sideLabels, _) = Self.renderReveal(sideView, dynamicType: .large, uiSize: .large)
        XCTAssertTrue(sideLabels.contains("+\(sidePts) pts"), "Missing '+\(sidePts) pts' on tap reveal: \(sideLabels)")
        XCTAssertFalse(sideLabels.joined(separator: " ").contains("away"), "Tap reveal must not show 'away': \(sideLabels)")
    }

    func testEveryCardKindDrawsVerdictMarkAndRowCardsShowChipsWithoutSentencesAndWholeAX5() throws {
        let beforeOutDir = ProcessInfo.processInfo.environment["EXPORT_15232_BEFORE_DIR"]
            ?? ProcessInfo.processInfo.environment["TEST_RUNNER_EXPORT_15232_BEFORE_DIR"]
        let afterOutDir = ProcessInfo.processInfo.environment["EXPORT_15232_AFTER_DIR"]
            ?? ProcessInfo.processInfo.environment["TEST_RUNNER_EXPORT_15232_AFTER_DIR"]

        if let beforeOutDir {
            try FileManager.default.createDirectory(atPath: beforeOutDir, withIntermediateDirectories: true)
            try exportPictures(to: beforeOutDir, prefix: "15232-before", assertAfterRules: false)
            return
        }

        if let afterOutDir {
            try FileManager.default.createDirectory(atPath: afterOutDir, withIntermediateDirectories: true)
        }
        try exportPictures(to: afterOutDir, prefix: "15232-after", assertAfterRules: true)
    }

    private func exportPictures(to outDir: String?, prefix: String, assertAfterRules: Bool) throws {
        let edition = makeEdition()
        let rightGuessByKind: [DailyGameCardKind12619: Int] = [
            .side: 1,
            .versus: 0,
            .four: 2,
            .leader: 0,
            .chance: 58, // 14 / 20 pts (>= half -> Call 207 right)
            .count: 11,  // 18 / 20 pts
            .duo: 62 * DailyGameScoring12619.duoBase + 38,
        ]
        let wrongGuessByKind: [DailyGameCardKind12619: Int] = [
            .side: 0,
            .versus: 1,
            .four: 0,
            .leader: 2,
            .chance: 20, // 0 pts -> not right
            .count: 2,   // 0 pts -> not right
            .duo: 10 * DailyGameScoring12619.duoBase + 90,
        ]

        // 1. Guard every card kind (right draws check, wrong draws cross; row cards omit "Your pick" + show "You" chip).
        for (index, card) in edition.pack.cards.enumerated() {
            for isRightCase in [true, false] {
                let guess = isRightCase ? rightGuessByKind[card.kind]! : wrongGuessByKind[card.kind]!
                let points = DailyGameScoring12619.pointsFor(card, guess: guess)
                XCTAssertEqual(DailyGameScoring12619.isCardMarkRight(card, guess: guess), isRightCase, "Unexpected right classification for \(card.kind)")

                let view = makeRevealView(edition: edition, cardIndex: index, guess: guess, points: points)
                let (img, labels, host) = Self.renderReveal(view, dynamicType: .large, uiSize: .large)
                let flat = labels.joined(separator: " ")

                if assertAfterRules {
                    let expectedId = isRightCase ? "dailyGame12619.revealVerdictMark.right" : "dailyGame12619.revealVerdictMark.wrong"
                    let unexpectedId = isRightCase ? "dailyGame12619.revealVerdictMark.wrong" : "dailyGame12619.revealVerdictMark.right"
                    XCTAssertTrue(Self.hasElement(identifiedBy: expectedId, in: host), "\(card.kind) right=\(isRightCase) missing \(expectedId)")
                    XCTAssertFalse(Self.hasElement(identifiedBy: unexpectedId, in: host), "\(card.kind) right=\(isRightCase) unexpectedly drew \(unexpectedId)")

                    let isExact = points == DailyGameScoring12619.fullPoints(card)
                    XCTAssertFalse(flat.contains(DailyGameCopy12619.lockedHeading), "\(card.kind) right=\(isRightCase) must not show 'The world says' on verdict line: \(flat)")
                    if isExact {
                        XCTAssertTrue(flat.contains(DailyGameCopy12619.correctHeading), "\(card.kind) exact answer missing Right on heading: \(flat)")
                    } else {
                        XCTAssertFalse(flat.contains(DailyGameCopy12619.correctHeading), "\(card.kind) non-exact answer must not show Right on heading: \(flat)")
                    }
                    let miss = DailyGameScoring12619.missFor(card, guess: guess)
                    let expectedScoreLine = DailyGameCopy12619.revealScoreLine(
                        points: points,
                        miss: miss,
                        isChance: card.kind == .chance,
                        isExact: isExact
                    )
                    XCTAssertTrue(labels.contains(expectedScoreLine), "\(card.kind) right=\(isRightCase) missing '\(expectedScoreLine)' in \(labels)")

                    if !card.tapOptions.isEmpty {
                        XCTAssertFalse(flat.contains("Your pick:"), "\(card.kind) row card must not draw 'Your pick:' sentence: \(flat)")
                        XCTAssertFalse(flat.contains("The world:"), "\(card.kind) row card must not draw 'The world:' sentence: \(flat)")
                        XCTAssertTrue(Self.hasElement(identifiedBy: "dailyGame12619.revealOptionYouChip", in: host), "\(card.kind) missing You chip")
                        XCTAssertTrue(Self.hasElement(identifiedBy: "dailyGame12619.revealRowRight", in: host), "\(card.kind) missing right row mark")
                    } else {
                        XCTAssertTrue(flat.contains("Your pick:"), "\(card.kind) non-row card should keep 'Your pick:' sentence: \(flat)")
                        XCTAssertTrue(flat.contains("The world:"), "\(card.kind) non-row card should keep 'The world:' sentence: \(flat)")
                    }

                    let ellipses = try DailyGameAXTreeCall227.drawnEllipsisLines(in: img)
                    XCTAssertTrue(ellipses.isEmpty, "\(card.kind) right=\(isRightCase) truncated at default size: \(ellipses)")
                }

                // Export the 8 requested pictures: row card (.versus, index 1) and slider (.chance, index 4)
                if index == 1 || index == 4 {
                    let kindSlug = index == 1 ? "rows" : "slider"
                    let outcomeSlug = isRightCase ? "right" : "wrong"
                    if let outDir {
                        let url = URL(fileURLWithPath: outDir).appendingPathComponent("\(prefix)-\(kindSlug)-\(outcomeSlug)-default-390.png")
                        try XCTUnwrap(img.pngData()).write(to: url)
                    }

                    let (ax5Img, ax5Labels, ax5Host) = Self.renderReveal(
                        view,
                        dynamicType: .accessibility5,
                        uiSize: .accessibilityExtraExtraExtraLarge
                    )
                    if assertAfterRules {
                        let ax5Flat = ax5Labels.joined(separator: " ")
                        XCTAssertTrue(ax5Flat.contains("+\(points) pts"), "AX5 missing points on \(kindSlug)-\(outcomeSlug): \(ax5Flat)")
                        XCTAssertFalse(ax5Flat.contains(DailyGameCopy12619.lockedHeading), "AX5 must not show 'The world says' on \(kindSlug)-\(outcomeSlug): \(ax5Flat)")
                        if points == DailyGameScoring12619.fullPoints(card) {
                            XCTAssertTrue(
                                ax5Flat.contains(DailyGameCopy12619.correctHeading),
                                "AX5 missing Right on verdict heading on \(kindSlug)-\(outcomeSlug): \(ax5Flat)"
                            )
                        } else {
                            XCTAssertFalse(
                                ax5Flat.contains(DailyGameCopy12619.correctHeading),
                                "AX5 non-exact must not show Right on heading on \(kindSlug)-\(outcomeSlug): \(ax5Flat)"
                            )
                        }
                        let expectedId = isRightCase ? "dailyGame12619.revealVerdictMark.right" : "dailyGame12619.revealVerdictMark.wrong"
                        XCTAssertTrue(Self.hasElement(identifiedBy: expectedId, in: ax5Host), "AX5 missing \(expectedId)")
                        let ax5Ellipses = try DailyGameAXTreeCall227.drawnEllipsisLines(in: ax5Img)
                        XCTAssertTrue(ax5Ellipses.isEmpty, "AX5 truncated on \(kindSlug)-\(outcomeSlug): \(ax5Ellipses)")
                    }
                    if let outDir {
                        let url = URL(fileURLWithPath: outDir).appendingPathComponent("\(prefix)-\(kindSlug)-\(outcomeSlug)-ax5-390.png")
                        try XCTUnwrap(ax5Img.pngData()).write(to: url)
                    }
                }
            }
        }
    }

    private func makeRevealView(
        edition: DailyGameEdition12619,
        cardIndex: Int,
        guess: Int,
        points: Int
    ) -> some View {
        let vm = DailyGameViewModel12619(tracker: makeIsolatedTracker(), runClockLoop: false)
        var answers: [Int?] = Array(repeating: nil, count: cardIndex + 1)
        answers[cardIndex] = guess
        let coinTap: Int? = cardIndex < edition.pack.cards.count && DailyGameScoring12619.isTap(edition.pack.cards[cardIndex])
            ? (edition.pack.coinTaps?[cardIndex] ?? nil)
            : (edition.pack.coinSliders?[cardIndex] ?? nil)
        vm.seedForTesting(
            edition,
            startAtIndex: cardIndex,
            answers: answers,
            phase: .revealedCard(
                DailyGameViewModel12619.CardReveal(
                    cardIndex: cardIndex,
                    guess: guess,
                    points: points,
                    timedOut: false,
                    coinTapIndex: coinTap
                )
            ),
            betCheckCompletedOnDevice: true
        )
        return NavigationStack {
            DailyGameView12619(
                vm: vm,
                isSignedIn: false,
                groupStore: makeIsolatedGroupStore()
            )
        }
    }

    private static func renderReveal<V: View>(
        _ view: V,
        dynamicType: DynamicTypeSize,
        uiSize: UIContentSizeCategory
    ) -> (image: UIImage, labels: [String], host: UIViewController) {
        DailyGameAXTreeCall227.ensureAutomationEnabled()
        let framed = view
            .environment(\.horizontalSizeClass, .compact)
            .environment(\.colorScheme, .light)
            .environment(\.dynamicTypeSize, dynamicType)
        let host = hostForMeasurement(framed, at: dynamicType)
        host.safeAreaRegions = []
        host.overrideUserInterfaceStyle = .light
        host.traitOverrides.horizontalSizeClass = .compact
        host.traitOverrides.preferredContentSizeCategory = uiSize

        let width: CGFloat = 390
        let fallbackHeight: CGFloat = dynamicType.isAccessibilitySize ? 2250 : 844
        let targetSize = host.sizeThatFits(in: CGSize(width: width, height: .greatestFiniteMagnitude))
        let bounds = CGRect(x: 0, y: 0, width: width, height: max(fallbackHeight, ceil(targetSize.height)))
        host.view.frame = bounds

        let window: UIWindow
        if let scene = UIApplication.shared.connectedScenes.compactMap({ $0 as? UIWindowScene }).first {
            window = UIWindow(windowScene: scene)
        } else {
            window = UIWindow(frame: bounds)
        }
        window.frame = bounds
        window.overrideUserInterfaceStyle = .light
        window.rootViewController = host
        window.makeKeyAndVisible()
        defer {
            window.isHidden = true
            window.rootViewController = nil
            RunLoop.current.run(until: Date().addingTimeInterval(0.05))
        }

        let minDeadline = Date().addingTimeInterval(0.25)
        let maxDeadline = Date().addingTimeInterval(1.0)
        repeat {
            host.view.setNeedsLayout()
            host.view.layoutIfNeeded()
            RunLoop.current.run(until: Date().addingTimeInterval(0.02))
        } while Date() < maxDeadline && (Date() < minDeadline || DailyGameAXTreeCall227.strings(in: host).isEmpty)

        let fmt = UIGraphicsImageRendererFormat()
        fmt.scale = 3.0
        fmt.opaque = true
        let image = UIGraphicsImageRenderer(size: bounds.size, format: fmt).image { ctx in
            host.view.drawHierarchy(in: bounds, afterScreenUpdates: true)
            _ = ctx
        }
        let labels = DailyGameAXTreeCall227.strings(in: host)
        return (image, labels, host)
    }

    private static func hasElement(identifiedBy identifier: String, in root: NSObject) -> Bool {
        var queue: [NSObject] = [root]
        var visited: Set<ObjectIdentifier> = [ObjectIdentifier(root)]
        while !queue.isEmpty {
            let current = queue.removeFirst()
            let direct = (current as? UIAccessibilityIdentification)?.accessibilityIdentifier
            let kvc: String? = direct ?? (
                current.responds(to: NSSelectorFromString("accessibilityIdentifier"))
                    ? current.value(forKey: "accessibilityIdentifier") as? String
                    : nil
            )
            if kvc == identifier {
                return true
            }
            for child in DailyGameAXTreeCall227.children(of: current) {
                if visited.insert(ObjectIdentifier(child)).inserted {
                    queue.append(child)
                }
            }
        }
        return false
    }
    #endif
}
