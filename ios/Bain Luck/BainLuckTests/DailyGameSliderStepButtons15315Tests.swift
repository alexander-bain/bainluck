import Foundation
import SwiftUI
#if canImport(UIKit)
import UIKit
#endif
import XCTest
@testable import Bain_Luck

/// `#15315` step 3 (`Call 269`): `-1` and `+1` step buttons beside every Daily slider (`.chance`, `.count`, `.duo`).
@MainActor
final class DailyGameSliderStepButtons15315Tests: XCTestCase {
    #if os(iOS)
    override class func setUp() {
        super.setUp()
        DailyGameAXTreeCall227.ensureAutomationEnabled()
    }
    #endif

    private func makeEdition() -> DailyGameEdition12619 {
        let cards: [DailyGameCard12619] = [
            DailyGameCard12619(
                id: "c-chance",
                kind: .chance,
                topic: "Sports",
                emoji: "🎯",
                prompt: "What chance that the Harbor Gulls win the 2027 cup?",
                short: "Harbor Gulls win the cup",
                context: "Top seed heading into spring.",
                answer: 64
            ),
            DailyGameCard12619(
                id: "c-count",
                kind: .count,
                topic: "Sports",
                emoji: "🥅",
                prompt: "How many wins for the Harbor Gulls?",
                short: "Harbor Gulls wins",
                context: "Regular season benchmark.",
                answer: 12,
                maxCount: 20,
                stepPenalty: 2,
                noun: "wins"
            ),
            DailyGameCard12619(
                id: "c-duo",
                kind: .duo,
                topic: "Sports",
                emoji: "⚖️",
                prompt: "Split the 2027 cup chances",
                short: "Harbor Gulls vs Iron Bay",
                context: "Two division contenders.",
                parts: [
                    DailyGameAnswerPart12619(label: "Harbor Gulls", short: "Gulls", emoji: "🕊️", percent: 64, answer: 64),
                    DailyGameAnswerPart12619(label: "Iron Bay", short: "Iron Bay", emoji: "🐺", percent: 36, answer: 36),
                ]
            ),
        ]
        let pack = DailyGamePack12619(
            id: "2027-01-15",
            code: "GULLS",
            asOf: "9:00 AM PT",
            perRound: 1,
            steps: [
                DailyGameStepInfo12619(name: "Easy", how: "Pick a chance."),
                DailyGameStepInfo12619(name: "Medium", how: "Pick a count."),
                DailyGameStepInfo12619(name: "Hard", how: "Split the pair."),
            ],
            coinTaps: [nil, nil, nil],
            coinSliders: [50, 10, 50 * DailyGameScoring12619.duoBase + 50],
            topics: ["Sports"],
            cards: cards
        )
        return DailyGameEdition12619(
            day: "2027-01-15",
            todayDay: "2027-01-15",
            isToday: true,
            editionCode: "GULLS",
            frozenAt: nil,
            pack: pack
        )
    }

    private func makeIsolatedTracker() -> DailyGameReturnPing12619 {
        let suiteName = "DailyGameSlider15315.\(UUID().uuidString)"
        let defaults = UserDefaults(suiteName: suiteName)!
        defaults.removePersistentDomain(forName: suiteName)
        return DailyGameReturnPing12619(defaults: defaults, deliveryAllowed: { false })
    }

    private func makeIsolatedGroupStore() -> DailyGameGroupStore12619 {
        let suiteName = "DailyGameSlider15315Group.\(UUID().uuidString)"
        let defaults = UserDefaults(suiteName: suiteName)!
        defaults.removePersistentDomain(forName: suiteName)
        return DailyGameGroupStore12619(defaults: defaults)
    }

    func testDailySliderGuessClampsAtZeroAndUpperBound() {
        let edition = makeEdition()
        let vm = DailyGameViewModel12619(tracker: makeIsolatedTracker(), runClockLoop: false)

        // Chance card (0...100)
        vm.seedForTesting(edition, startAtIndex: 0, answers: [], phase: .playingCard, betCheckCompletedOnDevice: true)
        vm.updateSliderGuess(0)
        XCTAssertEqual(vm.draftGuess, 0)
        vm.updateSliderGuess(-1)
        XCTAssertEqual(vm.draftGuess, 0)
        vm.updateSliderGuess(58)
        XCTAssertEqual(vm.draftGuess, 58)
        vm.updateSliderGuess(100)
        XCTAssertEqual(vm.draftGuess, 100)
        vm.updateSliderGuess(101)
        XCTAssertEqual(vm.draftGuess, 100)

        // Count card (0...maxCount=20)
        vm.seedForTesting(edition, startAtIndex: 1, answers: [50], phase: .playingCard, betCheckCompletedOnDevice: true)
        vm.updateSliderGuess(-1)
        XCTAssertEqual(vm.draftGuess, 0)
        vm.updateSliderGuess(20)
        XCTAssertEqual(vm.draftGuess, 20)
        vm.updateSliderGuess(21)
        XCTAssertEqual(vm.draftGuess, 20)
    }

    #if os(iOS)
    private func renderPlayCard(
        edition: DailyGameEdition12619,
        index: Int,
        answers: [Int?],
        draftGuess: Int,
        height: CGFloat = 900
    ) -> (image: UIImage, strings: [String]) {
        let vm = DailyGameViewModel12619(tracker: makeIsolatedTracker(), runClockLoop: false)
        vm.seedForTesting(edition, startAtIndex: index, answers: answers, phase: .playingCard, betCheckCompletedOnDevice: true)
        vm.updateSliderGuess(draftGuess)

        let view = NavigationStack {
            DailyGameView12619(vm: vm, isSignedIn: false, groupStore: makeIsolatedGroupStore())
        }
        .environment(\.horizontalSizeClass, .compact)
        .environment(\.colorScheme, .light)

        let host = hostForMeasurement(view, at: .large)
        host.safeAreaRegions = []
        host.overrideUserInterfaceStyle = .light
        host.traitOverrides.horizontalSizeClass = .compact

        let bounds = CGRect(x: 0, y: 0, width: 390, height: height)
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
        let image = UIGraphicsImageRenderer(size: bounds.size, format: fmt).image { _ in
            host.view.drawHierarchy(in: bounds, afterScreenUpdates: true)
        }
        let strings = DailyGameAXTreeCall227.strings(in: host)
        return (image, strings)
    }

    func testChanceCountAndDuoDailySlidersRenderStepButtonsWithoutTruncationAt390pt() throws {
        let edition = makeEdition()

        // 1. Chance card
        let chance = renderPlayCard(
            edition: edition,
            index: 0,
            answers: [],
            draftGuess: 58,
            height: 900
        )
        XCTAssertTrue(chance.strings.contains("58%"), "Missing chance value in \(chance.strings)")
        XCTAssertEqual(chance.strings.filter { $0 == "Down 1" }.count, 1, "Expected 1 Down 1 button on .chance")
        XCTAssertEqual(chance.strings.filter { $0 == "Up 1" }.count, 1, "Expected 1 Up 1 button on .chance")
        XCTAssertTrue(try DailyGameAXTreeCall227.drawnEllipsisLines(in: chance.image).isEmpty)

        if let outDir = ProcessInfo.processInfo.environment["EXPORT_15315_STEP3_DIR"]
            ?? ProcessInfo.processInfo.environment["TEST_RUNNER_EXPORT_15315_STEP3_DIR"],
           !outDir.isEmpty {
            try FileManager.default.createDirectory(atPath: outDir, withIntermediateDirectories: true)
            let url = URL(fileURLWithPath: outDir).appendingPathComponent("15315-step3-daily-slider-390.png")
            try XCTUnwrap(chance.image.pngData()).write(to: url)
        }

        // 2. Count card
        let count = renderPlayCard(
            edition: edition,
            index: 1,
            answers: [50],
            draftGuess: 11,
            height: 900
        )
        XCTAssertTrue(count.strings.contains("11 wins"), "Missing count value in \(count.strings)")
        XCTAssertEqual(count.strings.filter { $0 == "Down 1" }.count, 1, "Expected 1 Down 1 button on .count")
        XCTAssertEqual(count.strings.filter { $0 == "Up 1" }.count, 1, "Expected 1 Up 1 button on .count")
        XCTAssertTrue(try DailyGameAXTreeCall227.drawnEllipsisLines(in: count.image).isEmpty)

        // 3. Duo card (two sliders -> each pair names its own slider in VoiceOver)
        let duo = renderPlayCard(
            edition: edition,
            index: 2,
            answers: [50, 10],
            draftGuess: 64 * DailyGameScoring12619.duoBase + 36,
            height: 1100
        )
        XCTAssertTrue(duo.strings.contains { $0.contains("64%") }, "Missing duo first slider value in \(duo.strings)")
        XCTAssertTrue(duo.strings.contains { $0.contains("36%") }, "Missing duo second slider value in \(duo.strings)")
        XCTAssertEqual(duo.strings.filter { $0 == "Down 1, Harbor Gulls" }.count, 1, "Expected 1 Harbor Gulls step-down label in \(duo.strings)")
        XCTAssertEqual(duo.strings.filter { $0 == "Up 1, Harbor Gulls" }.count, 1, "Expected 1 Harbor Gulls step-up label in \(duo.strings)")
        XCTAssertEqual(duo.strings.filter { $0 == "Down 1, Iron Bay" }.count, 1, "Expected 1 Iron Bay step-down label in \(duo.strings)")
        XCTAssertEqual(duo.strings.filter { $0 == "Up 1, Iron Bay" }.count, 1, "Expected 1 Iron Bay step-up label in \(duo.strings)")
        XCTAssertEqual(duo.strings.filter { $0 == "Down 1" }.count, 0, "Duo buttons should not share unnamed Down 1 labels: \(duo.strings)")
        XCTAssertEqual(duo.strings.filter { $0 == "Up 1" }.count, 0, "Duo buttons should not share unnamed Up 1 labels: \(duo.strings)")
        XCTAssertTrue(try DailyGameAXTreeCall227.drawnEllipsisLines(in: duo.image).isEmpty)
    }
    #endif
}
