import Foundation
import SwiftUI
#if canImport(UIKit)
import UIKit
#endif
import XCTest
@testable import Bain_Luck

/// Decision `862: B` item 2 (parity with website `cardHead(answered)` in `ChanceGame.tsx`):
/// The iPhone Daily reveal screen keeps `card.prompt` visible after an answer in a smaller bold style.
@MainActor
final class DailyGameRevealPrompt862BTests: XCTestCase {

    private func makeIsolatedTracker() -> DailyGameReturnPing12619 {
        let suiteName = "DailyGameRevealPrompt862B.\(UUID().uuidString)"
        let defaults = UserDefaults(suiteName: suiteName)!
        defaults.removePersistentDomain(forName: suiteName)
        return DailyGameReturnPing12619(defaults: defaults, deliveryAllowed: { false })
    }

    private func makeIsolatedGroupStore() -> DailyGameGroupStore12619 {
        let suiteName = "DailyGameRevealPrompt862BGroup.\(UUID().uuidString)"
        let defaults = UserDefaults(suiteName: suiteName)!
        defaults.removePersistentDomain(forName: suiteName)
        return DailyGameGroupStore12619(defaults: defaults)
    }

    private func sampleEdition() -> DailyGameEdition12619 {
        let cards: [DailyGameCard12619] = [
            DailyGameCard12619(
                id: "c01",
                kind: .chance,
                topic: "Sports",
                emoji: "🎯",
                prompt: "What chance do the Harbor Gulls have to win the 2027 cup?",
                short: "the Harbor Gulls win the 2027 cup",
                context: "Strong goaltending keeps the Harbor Gulls near the top.",
                answer: 64
            ),
            DailyGameCard12619(
                id: "c02",
                kind: .versus,
                topic: "Sports",
                emoji: "🏒",
                prompt: "Which team is likelier to reach the 2027 final?",
                short: "2027 final matchup",
                context: "Both clubs return their top lines.",
                tapOptions: [
                    DailyGameTapOption12619(label: "Harbor Gulls win the final", short: "Harbor Gulls", emoji: "🕊️", percent: 62),
                    DailyGameTapOption12619(label: "Iron Bay Wolves win the final", short: "Iron Bay Wolves", emoji: "🐺", percent: 38),
                ]
            ),
        ]
        let pack = DailyGamePack12619(
            id: "2027-01-16",
            code: "GULLS",
            asOf: "9:00 AM ET",
            perRound: 2,
            steps: [
                DailyGameStepInfo12619(name: "Warm up", how: "Two cards"),
            ],
            coinTaps: [nil, 0],
            coinSliders: [52, nil],
            topics: ["Sports"],
            cards: cards
        )
        return DailyGameEdition12619(
            day: "2027-01-16",
            todayDay: "2027-01-16",
            isToday: true,
            editionCode: "GULLS",
            frozenAt: nil,
            pack: pack
        )
    }

    private func renderReveal(
        edition: DailyGameEdition12619,
        cardIndex: Int,
        guess: Int,
        points: Int,
        size: CGSize = CGSize(width: 390, height: 844)
    ) -> (labels: [String], host: UIViewController, window: UIWindow) {
        DailyGameAXTreeCall227.ensureAutomationEnabled()
        let vm = DailyGameViewModel12619(tracker: makeIsolatedTracker(), runClockLoop: false)
        var answers: [Int?] = Array(repeating: nil, count: cardIndex + 1)
        answers[cardIndex] = guess
        let card = edition.pack.cards[cardIndex]
        let coinTap: Int? = DailyGameScoring12619.isTap(card)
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
        let root = NavigationStack {
            DailyGameView12619(
                vm: vm,
                isSignedIn: false,
                groupStore: makeIsolatedGroupStore()
            )
        }
        .environment(\.horizontalSizeClass, .compact)
        .environment(\.colorScheme, .light)
        .environment(\.dynamicTypeSize, .large)

        let host = hostForMeasurement(root, at: .large)
        host.safeAreaRegions = []
        host.overrideUserInterfaceStyle = .light
        host.traitOverrides.horizontalSizeClass = .compact
        host.traitOverrides.preferredContentSizeCategory = .large
        let targetSize = host.sizeThatFits(in: CGSize(width: size.width, height: .greatestFiniteMagnitude))
        let bounds = CGRect(x: 0, y: 0, width: size.width, height: max(size.height, ceil(targetSize.height)))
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

        let minDeadline = Date().addingTimeInterval(0.25)
        let maxDeadline = Date().addingTimeInterval(1.0)
        repeat {
            host.view.setNeedsLayout()
            host.view.layoutIfNeeded()
            RunLoop.main.run(until: Date().addingTimeInterval(0.02))
        } while Date() < maxDeadline && (Date() < minDeadline || DailyGameAXTreeCall227.strings(in: host).isEmpty)

        let fmt = UIGraphicsImageRendererFormat()
        fmt.scale = 3.0
        fmt.opaque = true
        _ = UIGraphicsImageRenderer(size: bounds.size, format: fmt).image { _ in
            host.view.drawHierarchy(in: bounds, afterScreenUpdates: true)
        }
        let labels = DailyGameAXTreeCall227.strings(in: host)
        return (labels, host, window)
    }

    private static func element(identifiedBy identifier: String, in root: NSObject) -> NSObject? {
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
                return current
            }
            for child in DailyGameAXTreeCall227.children(of: current) {
                if visited.insert(ObjectIdentifier(child)).inserted {
                    queue.append(child)
                }
            }
        }
        return nil
    }

    func testRevealShowsPromptForSliderAndTapOptionCards() throws {
        let edition = sampleEdition()
        let cases: [(index: Int, guess: Int, points: Int, expected: String)] = [
            (0, 58, 14, edition.pack.cards[0].prompt),
            (1, 0, 20, edition.pack.cards[1].prompt),
        ]

        for item in cases {
            let rendered = renderReveal(
                edition: edition,
                cardIndex: item.index,
                guess: item.guess,
                points: item.points
            )
            defer {
                rendered.window.isHidden = true
                rendered.window.rootViewController = nil
            }
            let promptEl = try XCTUnwrap(
                Self.element(identifiedBy: "dailyGame12619.revealPrompt", in: rendered.host),
                "Reveal card \(item.index) must keep card.prompt visible (labels=\(rendered.labels))"
            )
            XCTAssertEqual(
                promptEl.accessibilityLabel,
                item.expected,
                "Reveal prompt text mismatch on card \(item.index)"
            )
            XCTAssertTrue(
                rendered.labels.contains(item.expected),
                "Reveal labels must contain prompt on card \(item.index): \(rendered.labels)"
            )
        }
    }

    func testRevealPromptVisibleOnCompact375Width() throws {
        let edition = sampleEdition()
        let expected = edition.pack.cards[0].prompt
        let rendered = renderReveal(
            edition: edition,
            cardIndex: 0,
            guess: 58,
            points: 14,
            size: CGSize(width: 375, height: 667)
        )
        defer {
            rendered.window.isHidden = true
            rendered.window.rootViewController = nil
        }
        let promptEl = try XCTUnwrap(
            Self.element(identifiedBy: "dailyGame12619.revealPrompt", in: rendered.host),
            "Reveal card must keep card.prompt visible on 375x667 (labels=\(rendered.labels))"
        )
        XCTAssertEqual(promptEl.accessibilityLabel, expected)
        XCTAssertTrue(
            rendered.labels.contains(expected),
            "Reveal labels must contain prompt on 375x667: \(rendered.labels)"
        )
    }
}
