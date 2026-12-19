import SwiftUI
import UIKit
import XCTest
@testable import Bain_Luck

/// Guards `#15642` Slice 2 (`"Your 15 cards"` panel, `cardAnswerLabel`, `cardResultGuessLabel`,
/// `resolveCardMarketId`, thumbs up/down + 4 reasons + `"Thanks."`, `"Open market"` tap-through,
/// and 390pt light / AX5 layout with zero truncation).
@MainActor
final class DailyGameYourCardsSlice2_15642Tests: XCTestCase {

    func testCardAnswerLabelGuessLabelAndResolveCardMarketIdMatchWebsiteRules() {
        let sideCard = DailyGameCard12619(
            id: "s1", kind: .side, topic: "Sports", emoji: "⚽",
            prompt: "Home club wins opener", short: "Opener", context: "Line", answer: 64,
            followTargets: [DailyGameFollowTarget12619(marketId: 8101, short: "Opener", topic: "Sports")]
        )
        XCTAssertEqual(DailyGameScoring12619.cardAnswerLabel(sideCard), "64%")
        XCTAssertEqual(DailyGameScoring12619.cardResultGuessLabel(for: sideCard, guess: 1), "Above 50%")
        XCTAssertEqual(DailyGameScoring12619.cardResultGuessLabel(for: sideCard, guess: nil), "--")
        XCTAssertEqual(DailyGameScoring12619.resolveCardMarketId(sideCard), 8101)

        let fourCard = DailyGameCard12619(
            id: "f1", kind: .four, topic: "Odd stuff", emoji: "🌦️",
            prompt: "Rain by noon", short: "Rain", context: "Forecast",
            answer: 40, percentOptions: [15, 40, 65, 85]
        )
        XCTAssertEqual(DailyGameScoring12619.cardAnswerLabel(fourCard), "40%")
        XCTAssertEqual(DailyGameScoring12619.cardResultGuessLabel(for: fourCard, guess: 1), "40%")

        let countCard = DailyGameCard12619(
            id: "cnt1", kind: .count, topic: "Stars", emoji: "🎬",
            prompt: "How many top-ten weeks?", short: "Top ten", context: "Chart",
            answer: 6, maxCount: 12
        )
        XCTAssertEqual(DailyGameScoring12619.cardAnswerLabel(countCard), "6 of 12")
        XCTAssertEqual(DailyGameScoring12619.cardResultGuessLabel(for: countCard, guess: 4), "4 of 12")

        let duoCard = DailyGameCard12619(
            id: "duo1", kind: .duo, topic: "Sports", emoji: "🏀",
            prompt: "Two series leaders", short: "Leaders", context: "Standings",
            parts: [
                DailyGameAnswerPart12619(label: "North", short: "North", emoji: nil, percent: 55, answer: 55),
                DailyGameAnswerPart12619(label: "South", short: "South", emoji: nil, percent: 30, answer: 30),
            ],
            followTargets: [
                DailyGameFollowTarget12619(marketId: 901, short: "North", topic: "Sports"),
                DailyGameFollowTarget12619(marketId: 902, short: "South", topic: "Sports"),
            ]
        )
        XCTAssertEqual(DailyGameScoring12619.cardAnswerLabel(duoCard), "55% and 30%")
        XCTAssertEqual(DailyGameScoring12619.cardResultGuessLabel(for: duoCard, guess: 40 * DailyGameScoring12619.duoBase + 60), "40% and 60%")
        XCTAssertNil(DailyGameScoring12619.resolveCardMarketId(duoCard), "Ambiguous multi-target non-versus card returns nil")

        let versusCard = DailyGameCard12619(
            id: "v1", kind: .versus, topic: "Sports", emoji: "🏒",
            prompt: "Who finishes higher?", short: "East vs West", context: "Odds",
            tapOptions: [
                DailyGameTapOption12619(label: "North Bay", short: "North Bay", emoji: nil, percent: 38),
                DailyGameTapOption12619(label: "Harbor City", short: "Harbor", emoji: nil, percent: 62),
            ],
            followTargets: [
                DailyGameFollowTarget12619(marketId: 5001, short: "North Bay", topic: "Sports"),
                DailyGameFollowTarget12619(marketId: 5002, short: "Harbor", topic: "Sports"),
            ]
        )
        XCTAssertEqual(DailyGameScoring12619.cardAnswerLabel(versusCard), "Harbor 62%")
        XCTAssertEqual(DailyGameScoring12619.resolveCardMarketId(versusCard), 5002)
    }

    func testYourCardsPanel390CollapsedDownReasonsThanksExpandedAndAX5() async throws {
        DailyGameAXTreeCall227.ensureAutomationEnabled()
        let suiteName = "YourCardsSlice2.\(UUID().uuidString)"
        let defaults = UserDefaults(suiteName: suiteName)!
        defaults.removePersistentDomain(forName: suiteName)
        defer { defaults.removePersistentDomain(forName: suiteName) }

        let pack = Self.makePack()
        let answers: [Int?] = [0, 0, 1, 1, 1, 1, 0, 2, 0, 1, 64, 38, 73, 77, 81]
        let day = pack.id

        // 1. Collapsed default state (3 of 15 visible, "Show all 15", "Open market" tap callback)
        do {
            let store = DailyGameCardRatingStore15018(defaults: defaults)
            let controller = DailyGameCardRatingController15018(store: store) { req in
                DailyGameCardRatingResponse15018(status: "recorded", day: req.day, cardId: req.cardId, target: req.target, vote: req.vote.rawValue)
            }
            var tappedMarkets: [Int] = []
            var trackedEvents: [(String, Int?, Int?)] = []

            let panel = DailyGameYourCardsPanel15642(
                pack: pack,
                dayPT: day,
                answers: answers,
                hasGroup: true,
                ratingController: controller,
                initialExpanded: false,
                onTapMarket: { tappedMarkets.append($0) },
                onTrackTap: { target, idx, mId in trackedEvents.append((target, idx, mId)) }
            )
            .padding(16)
            .background(DS.surface)

            let rendered = try Self.renderAndCheck(panel, width: 390, height: 844, dynamicType: .large, fileName: "slice2-your-cards-collapsed-390.png") { host in
                let toggle = try XCTUnwrap(DailyGameAXTreeCall227.element(in: host, matchingLabel: { $0 == "Show all 15" }))
                XCTAssertGreaterThanOrEqual(toggle.accessibilityFrame.height, 44.0)
                let thumbUp = try XCTUnwrap(DailyGameAXTreeCall227.element(in: host, matchingLabel: { $0 == "Thumbs up Home opener" }))
                XCTAssertGreaterThanOrEqual(thumbUp.accessibilityFrame.width, 44.0)
                XCTAssertGreaterThanOrEqual(thumbUp.accessibilityFrame.height, 44.0)
                let firstCardPtsText = DailyGameCopy12619.yourCardsPoints(DailyGameScoring12619.pointsFor(pack.cards[0], guess: answers[0]))
                let belowGuessWorld = try XCTUnwrap(
                    DailyGameAXTreeCall227.element(in: host, matchingLabel: { $0.contains("Below 50%") && $0.contains("World 24%") })
                )
                XCTAssertFalse(belowGuessWorld.accessibilityLabel?.contains(firstCardPtsText) ?? false, "Points must sit on their own line below Below 50% / World 24%")
                let firstCardPts = try XCTUnwrap(
                    DailyGameAXTreeCall227.element(in: host, matchingLabel: { $0 == firstCardPtsText })
                )
                XCTAssertLessThanOrEqual(belowGuessWorld.accessibilityFrame.maxY, firstCardPts.accessibilityFrame.minY + 1.0)
            }
            let joined = rendered.strings.joined(separator: " | ")
            XCTAssertTrue(joined.contains("Your 15 cards"), joined)
            XCTAssertTrue(joined.contains("3 of 15"), joined)
            XCTAssertTrue(joined.contains("Show all 15"), joined)
            XCTAssertTrue(joined.contains("Home side wins opening match"), joined)
            XCTAssertTrue(joined.contains("Open market for Home opener"), joined)
            XCTAssertFalse(joined.contains("Film opens above target"), "Card 4 must stay collapsed until expanded: \(joined)")
            for s in rendered.strings {
                let trimmed = s.trimmingCharacters(in: .whitespacesAndNewlines)
                XCTAssertFalse(trimmed.hasSuffix("·"), "Your-cards summary line must never end in a trailing separator dot: '\(s)'")
            }
            _ = (tappedMarkets, trackedEvents)
        }

        // 2. Thumb down -> 4 one-tap reasons shown inline
        do {
            let store = DailyGameCardRatingStore15018(defaults: defaults)
            let controller = DailyGameCardRatingController15018(store: store) { req in
                DailyGameCardRatingResponse15018(status: "recorded", day: req.day, cardId: req.cardId, target: req.target, vote: req.vote.rawValue)
            }
            await controller.submitVote(day: day, cardId: "e1", vote: .down)

            let panel = DailyGameYourCardsPanel15642(
                pack: pack,
                dayPT: day,
                answers: answers,
                hasGroup: true,
                ratingController: controller,
                initialExpanded: false,
                onTapMarket: { _ in }
            )
            .padding(16)
            .background(DS.surface)

            let rendered = try Self.renderAndCheck(panel, width: 390, height: 900, dynamicType: .large, fileName: "slice2-your-cards-down-reasons-390.png")
            let joined = rendered.strings.joined(separator: " | ")
            for reason in DailyGameCardDownvoteReason15020.allCases {
                let title = DailyGameCopy12619.cardRatingReasonTitle(reason)
                XCTAssertTrue(joined.contains(title), "Missing reason '\(title)': \(joined)")
            }

            // Submit reason -> "Thanks." renders cleanly; also verify Expanded 15-card state + AX5
            await controller.submitReason(day: day, cardId: "e1", reason: .tooHard)
            await controller.submitVote(day: day, cardId: "e2", vote: .up)

            let expandedPanel = DailyGameYourCardsPanel15642(
                pack: pack,
                dayPT: day,
                answers: answers,
                hasGroup: true,
                ratingController: controller,
                initialExpanded: true,
                onTapMarket: { _ in }
            )
            .padding(16)
            .background(DS.surface)

            let expandedRendered = try Self.renderAndCheck(expandedPanel, width: 390, height: 2250, dynamicType: .large, fileName: "slice2-your-cards-expanded-thanks-390.png")
            let expandedJoined = expandedRendered.strings.joined(separator: " | ")
            XCTAssertTrue(expandedJoined.contains("15 of 15"), expandedJoined)
            XCTAssertTrue(expandedJoined.contains("Show first 3"), expandedJoined)
            XCTAssertTrue(expandedJoined.contains("Rain measured Friday"), expandedJoined)
            XCTAssertTrue(expandedJoined.contains(DailyGameCopy12619.cardRatingReasonThanks), expandedJoined)

            // AX5 check at 390pt (3 visible collapsed cards)
            let ax5Panel = DailyGameYourCardsPanel15642(
                pack: pack,
                dayPT: day,
                answers: answers,
                hasGroup: false,
                ratingController: controller,
                initialExpanded: false,
                onTapMarket: { _ in }
            )
            .padding(16)
            .background(DS.surface)

            let ax5Rendered = try Self.renderAndCheck(ax5Panel, width: 390, height: 2100, dynamicType: .accessibility5, fileName: nil)
            XCTAssertTrue(ax5Rendered.strings.joined(separator: " ").contains("Your 15 cards"))
        }

        // 3. Rating failure reverts choice and surfaces "Not saved. Tap again."
        do {
            let suiteErr = "YourCardsSlice2.Err.\(UUID().uuidString)"
            let errDefaults = UserDefaults(suiteName: suiteErr)!
            errDefaults.removePersistentDomain(forName: suiteErr)
            defer { errDefaults.removePersistentDomain(forName: suiteErr) }

            let failingController = DailyGameCardRatingController15018(
                store: DailyGameCardRatingStore15018(defaults: errDefaults)
            ) { _ in
                throw URLError(.notConnectedToInternet)
            }
            await failingController.submitVote(day: day, cardId: "e1", vote: .up)
            XCTAssertNil(failingController.vote(forDay: day, cardId: "e1"))
            XCTAssertEqual(failingController.errorMessage(forDay: day, cardId: "e1"), DailyGameCopy12619.cardRatingNotSaved)

            let errPanel = DailyGameYourCardsPanel15642(
                pack: pack,
                dayPT: day,
                answers: answers,
                hasGroup: false,
                ratingController: failingController,
                onTapMarket: { _ in }
            )
            .padding(16)
            .background(DS.surface)
            let errRendered = try Self.renderAndCheck(errPanel, width: 390, height: 844, dynamicType: .large, fileName: nil)
            XCTAssertTrue(errRendered.strings.joined(separator: " ").contains(DailyGameCopy12619.cardRatingNotSaved))
        }

        // Guard (Fable note on #15686): equal crowned totals share the exact same ink colour
        // whether the row is "You" (isSelf) or another tied leader.
        do {
            let tiedSelfRow = DailyGameStepBoardRowModel15642(
                id: "tie-self",
                displayName: DailyGameCopy12619.selfRowLabel,
                subtitle: nil,
                pillBadge: nil,
                dotColor: nil,
                isSelf: true,
                isHouse: false,
                showCrown: true,
                stepPoints: [30, 45, 100],
                stepLabels: ["3 of 5", "3 of 5", "100"],
                totalPoints: 175,
                accessibilityId: "dailyGame12619.groupBoard.row.me",
                reportConfig: nil
            )
            let tiedPeerRow = DailyGameStepBoardRowModel15642(
                id: "tie-peer",
                displayName: "Devon",
                subtitle: nil,
                pillBadge: nil,
                dotColor: nil,
                isSelf: false,
                isHouse: false,
                showCrown: true,
                stepPoints: [30, 45, 100],
                stepLabels: ["3 of 5", "3 of 5", "100"],
                totalPoints: 175,
                accessibilityId: "dailyGame12619.groupBoard.row.2",
                reportConfig: nil
            )
            XCTAssertEqual(
                DailyGameStepBoardTable15642.totalTextColor(tiedSelfRow),
                DS.greenReadable,
                "Crowned reader total must use greenReadable, matching other crowned leaders"
            )
            XCTAssertEqual(
                DailyGameStepBoardTable15642.totalTextColor(tiedSelfRow),
                DailyGameStepBoardTable15642.totalTextColor(tiedPeerRow)
            )
        }
    }

    // MARK: - Helpers

    private static func renderAndCheck<V: View>(
        _ content: V,
        width: CGFloat,
        height: CGFloat,
        dynamicType: DynamicTypeSize,
        fileName: String?,
        afterMount: ((UIViewController) throws -> Void)? = nil
    ) throws -> (host: UIViewController, strings: [String]) {
        DailyGameAXTreeCall227.ensureAutomationEnabled()
        let wrapped = content
            .environment(\.colorScheme, .light)
            .environment(\.horizontalSizeClass, .compact)
            .environment(\.dynamicTypeSize, dynamicType)
            .frame(width: width, height: height, alignment: .top)
            .background(DS.surface)
        let host = hostForMeasurement(wrapped, at: dynamicType)
        host.safeAreaRegions = []
        host.overrideUserInterfaceStyle = .light
        host.traitOverrides.horizontalSizeClass = .compact
        host.traitOverrides.preferredContentSizeCategory = contentSizeCategory(for: dynamicType)

        let scenes = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }
        let scene = try XCTUnwrap(scenes.first { $0.activationState == .foregroundActive } ?? scenes.first)
        let window = UIWindow(windowScene: scene)
        window.frame = CGRect(x: 0, y: 0, width: width, height: height)
        window.overrideUserInterfaceStyle = .light
        window.rootViewController = host
        window.makeKeyAndVisible()
        defer {
            window.isHidden = true
            window.rootViewController = nil
        }
        host.view.frame = window.bounds
        host.view.setNeedsLayout()
        host.view.layoutIfNeeded()
        RunLoop.current.run(until: Date().addingTimeInterval(0.06))

        let fmt = UIGraphicsImageRendererFormat()
        fmt.scale = 2
        let img = UIGraphicsImageRenderer(size: CGSize(width: width, height: height), format: fmt).image { ctx in
            UIColor.white.setFill()
            ctx.fill(CGRect(x: 0, y: 0, width: width, height: height))
            if !window.drawHierarchy(in: window.bounds, afterScreenUpdates: true) {
                window.layer.render(in: ctx.cgContext)
            }
        }
        let ellipses = try DailyGameAXTreeCall227.drawnEllipsisLines(in: img)
        XCTAssertTrue(ellipses.isEmpty, "Unexpected truncation ellipses in \(fileName ?? "view"): \(ellipses)")
        try afterMount?(host)

        if let fileName,
           let outRaw = ProcessInfo.processInfo.environment["TEST_RUNNER_BL_SAVE_15642_SLICE2_RENDERS_DIR"]
            ?? ProcessInfo.processInfo.environment["BL_SAVE_15642_SLICE2_RENDERS_DIR"],
           !outRaw.isEmpty {
            let dir = URL(fileURLWithPath: outRaw, isDirectory: true)
            try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
            try XCTUnwrap(img.pngData()).write(to: dir.appendingPathComponent(fileName))
        }
        let strings = DailyGameAXTreeCall227.collectScrollAwareStrings(in: host)
        return (host, strings)
    }

    private static func contentSizeCategory(for size: DynamicTypeSize) -> UIContentSizeCategory {
        size == .accessibility5 ? .accessibilityExtraExtraExtraLarge : .large
    }

    private static func makePack() -> DailyGamePack12619 {
        let day = DailyGameBadge625A.pacificDayString()
        let sideTargets = [DailyGameFollowTarget12619(marketId: 8101, short: "Home opener", topic: "Sports")]
        return DailyGamePack12619(
            id: day,
            code: "K9",
            asOf: "Thu Dec 10, 6:00 AM PT",
            perRound: 5,
            steps: [
                DailyGameStepInfo12619(name: "Easy", how: "Pick higher or lower."),
                DailyGameStepInfo12619(name: "Medium", how: "Pick one of four."),
                DailyGameStepInfo12619(name: "Hard", how: "Slide to the number."),
            ],
            coinTaps: [0, 1, 0, 1, 0, 2, 1, 0, 3, 1, nil, nil, nil, nil, nil],
            topics: ["Sports", "Stars", "Odd stuff"],
            cards: [
                DailyGameCard12619(id: "e1", kind: .side, flavor: "side", topic: "Sports", emoji: "⚽", prompt: "Home side wins opening match", short: "Home opener", context: "Fixture line.", answer: 24, followTargets: sideTargets),
                DailyGameCard12619(id: "e2", kind: .side, flavor: "side", topic: "Sports", emoji: "🏀", prompt: "Team B clears the second round", short: "Round 2", context: "Roster.", answer: 62),
                DailyGameCard12619(id: "e3", kind: .side, flavor: "side", topic: "Odd stuff", emoji: "🛰️", prompt: "Launch occurs before Friday", short: "Rocket launch", context: "Manifest.", answer: 12),
                DailyGameCard12619(id: "e4", kind: .side, flavor: "side", topic: "Stars", emoji: "🎬", prompt: "Film opens above target", short: "Box office", context: "Box office.", answer: 70),
                DailyGameCard12619(id: "e5", kind: .side, flavor: "side", topic: "Stars", emoji: "🎵", prompt: "Tour opens in June", short: "Summer tour", context: "Schedule.", answer: 74),
                DailyGameCard12619(id: "m1", kind: .four, flavor: "four", topic: "Sports", emoji: "⛳", prompt: "Player wins tournament", short: "Golf open", context: "Odds.", answer: 15, percentOptions: [7, 15, 28, 42]),
                DailyGameCard12619(id: "m2", kind: .four, flavor: "four", topic: "Sports", emoji: "🏈", prompt: "Conference favorite seeded first", short: "Seed one", context: "Odds.", answer: 32, percentOptions: [11, 18, 26, 32]),
                DailyGameCard12619(id: "m3", kind: .four, flavor: "four", topic: "Odd stuff", emoji: "❄️", prompt: "First snow before month end", short: "First snow", context: "Forecast.", answer: 68, percentOptions: [35, 51, 68, 84]),
                DailyGameCard12619(id: "m4", kind: .four, flavor: "four", topic: "Stars", emoji: "📺", prompt: "Series tops weekly chart", short: "Weekly chart", context: "Ratings.", answer: 41, percentOptions: [10, 19, 24, 41]),
                DailyGameCard12619(id: "m5", kind: .four, flavor: "four", topic: "Odd stuff", emoji: "🚆", prompt: "Ridership exceeds target", short: "Transit", context: "Report.", answer: 21, percentOptions: [9, 21, 36, 52]),
                DailyGameCard12619(id: "h1", kind: .chance, flavor: "straight", topic: "Sports", emoji: "🏒", prompt: "Home club reaches playoffs", short: "Playoffs", context: "Standings.", answer: 64),
                DailyGameCard12619(id: "h2", kind: .chance, flavor: "straight", topic: "Odd stuff", emoji: "⚡", prompt: "Grid share tops 12%", short: "Grid share", context: "Data.", answer: 38),
                DailyGameCard12619(id: "h3", kind: .chance, flavor: "straight", topic: "Stars", emoji: "🎮", prompt: "Game ships 10M copies", short: "10M copies", context: "Tracking.", answer: 73),
                DailyGameCard12619(id: "h4", kind: .chance, flavor: "straight", topic: "Sports", emoji: "⚾", prompt: "Club repeats division title", short: "Division title", context: "Projection.", answer: 77),
                DailyGameCard12619(id: "h5", kind: .chance, flavor: "straight", topic: "Odd stuff", emoji: "🌧️", prompt: "Rain measured Friday", short: "Friday rain", context: "Forecast.", answer: 81),
            ]
        )
    }
}
