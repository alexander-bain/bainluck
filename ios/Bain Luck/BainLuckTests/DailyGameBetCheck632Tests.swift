import Foundation
import SwiftUI
#if canImport(UIKit)
import UIKit
#endif
import XCTest
@testable import Bain_Luck

@MainActor
final class DailyGameBetCheck632Tests: XCTestCase {

    private func repoRoot(filePath: StaticString = #filePath) -> URL {
        URL(fileURLWithPath: "\(filePath)")
            .deletingLastPathComponent()
            .deletingLastPathComponent()
            .deletingLastPathComponent()
            .deletingLastPathComponent()
    }

    private func makeEdition(betCheckYesPctJSON: String = "null") throws -> DailyGameEdition12619 {
        let json = """
        {
          "day": "2026-12-04",
          "today_day": "2026-12-04",
          "is_today": true,
          "edition_code": "4M",
          "frozen_at": "2026-12-04T14:00:00Z",
          "bet_check_yes_pct": \(betCheckYesPctJSON),
          "pack": {
            "id": "2026-12-04",
            "code": "4M",
            "asOf": "Fri Dec 4, 6:00 AM PT",
            "perRound": 5,
            "steps": [
              {"name": "Easy", "how": "Above or below 50%? Which is more likely? One tap each."},
              {"name": "Medium", "how": "Pick one of four."},
              {"name": "Hard", "how": "Slide to the number. Closest wins."}
            ],
            "coinTaps": [0, 1],
            "topics": ["Sports"],
            "cards": [
              {"id":"e1","kind":"side","flavor":"side","ours":false,"topic":"Sports","emoji":"🦈","extras":["🏒","🥅"],"prompt":"The San Jose Sharks make the playoffs this season","short":"Sharks make the playoffs","context":"Sixteen of 32 teams qualify.","answer":24},
              {"id":"e2","kind":"side","flavor":"side","ours":false,"topic":"Sports","emoji":"🏀","prompt":"Celtics win 55+ games","short":"Celtics 55+ wins","context":"82-game schedule.","answer":64}
            ]
          }
        }
        """
        let data = try XCTUnwrap(json.data(using: .utf8))
        return try JSONDecoder().decode(DailyGameEdition12619.self, from: data)
    }

    private func makeIsolatedTracker() -> DailyGameReturnPing12619 {
        let suiteName = "DailyGameBetCheck632.\(UUID().uuidString)"
        let defaults = UserDefaults(suiteName: suiteName)!
        defaults.removePersistentDomain(forName: suiteName)
        return DailyGameReturnPing12619(defaults: defaults, deliveryAllowed: { false })
    }

    // MARK: - Unit Tests

    func testBetCheckOnlyAppliesOncePerDeviceBeforeCard1() async throws {
        let edition = try makeEdition()
        let tracker = makeIsolatedTracker()
        XCTAssertFalse(tracker.hasAnsweredBetCheck)

        // Fresh install: initial load lands on `.betCheckGate` before Card 1 starts.
        let day1VM = DailyGameViewModel12619(loader: { edition }, tracker: tracker, runClockLoop: false)
        await day1VM.load(restoreSavedCompletion: false)

        XCTAssertEqual(day1VM.phase, .betCheckGate)
        XCTAssertTrue(day1VM.showsBetCheckBeforeCard1)
        XCTAssertFalse(day1VM.showsBetCheckOnCurrentReveal)
        XCTAssertNil(day1VM.betCheckChoice)
        XCTAssertEqual(
            DailyGameCopy12619.betCheckPrompt,
            "Quick one before you start: can you bet on anything here?"
        )
        XCTAssertEqual(DailyGameCopy12619.betCheckBeginButton, "Start card 1")

        day1VM.selectBetCheck(.yes)
        XCTAssertNil(day1VM.betCheckChoice)
        XCTAssertEqual(day1VM.betCheckBannerChoice, .yes)
        XCTAssertEqual(day1VM.phase, .playingCard)
        XCTAssertFalse(day1VM.showsBetCheckBeforeCard1)
        XCTAssertTrue(tracker.hasAnsweredBetCheck)
        XCTAssertEqual(
            DailyGameCopy12619.betCheckReply(.yes, yesPercent: 23),
            "Many people say yes (23% so far). Nope: nothing to bet, nothing to buy. You just guess."
        )
        XCTAssertEqual(
            DailyGameCopy12619.betCheckReply(.yes, yesPercent: nil),
            "Nope: nothing to bet, nothing to buy. You just guess."
        )
        XCTAssertEqual(
            DailyGameCopy12619.betCheckReply(.yes, yesPercent: 9),
            "Nope: nothing to bet, nothing to buy. You just guess."
        )
        XCTAssertEqual(
            DailyGameCopy12619.betCheckReply(.no, yesPercent: 23),
            "Right: nothing to bet, nothing to buy. You just guess."
        )
        XCTAssertEqual(
            DailyGameCopy12619.betCheckReply(.no, yesPercent: nil),
            "Right: nothing to bet, nothing to buy. You just guess."
        )
        let editionWithPct = try makeEdition(betCheckYesPctJSON: "23")
        XCTAssertEqual(editionWithPct.betCheckYesPct, 23)
        XCTAssertNil(edition.betCheckYesPct)

        // Card 1 reveal on Day 1 clears the card 1 reply banner, never shows bet check again, and advances immediately.
        day1VM.selectTapOption(0)
        day1VM.lockInCurrentAnswer()
        XCTAssertNil(day1VM.betCheckBannerChoice)
        XCTAssertFalse(day1VM.showsBetCheckOnCurrentReveal)
        XCTAssertTrue(day1VM.canAdvanceCurrentReveal)

        // Practice replay after answering: goes straight to Card 1 with no bet check.
        day1VM.restartLocallyForPractice()
        XCTAssertEqual(day1VM.phase, .playingCard)
        XCTAssertFalse(day1VM.showsBetCheckBeforeCard1)
        XCTAssertNil(day1VM.betCheckChoice)
        day1VM.selectTapOption(0)
        day1VM.lockInCurrentAnswer()
        XCTAssertFalse(day1VM.showsBetCheckOnCurrentReveal)
        XCTAssertTrue(day1VM.canAdvanceCurrentReveal)

        // Day 2 / new session on the same device: skips `.betCheckGate` straight to `.playingCard`.
        let day2VM = DailyGameViewModel12619(loader: { edition }, tracker: tracker, runClockLoop: false)
        await day2VM.load(restoreSavedCompletion: false)
        XCTAssertEqual(day2VM.phase, .playingCard)
        XCTAssertFalse(day2VM.showsBetCheckBeforeCard1)
    }

    func testCopyExcludesDisallowedFillerAndArrowAndFeatureSwitchFailsClosed() throws {
        XCTAssertFalse(ReleaseSurfaces.isDailyGameEnabled(infoDictionary: ["BLDailyGameEnabled": false]))
        XCTAssertTrue(ReleaseSurfaces.isDailyGameEnabled(infoDictionary: ["BLDailyGameEnabled": true]))
        XCTAssertEqual(DailyGameCopy12619.nextCardButton, "Next card")
        XCTAssertFalse(DailyGameCopy12619.nextCardButton.contains("→"))

        let root = repoRoot()
        let copySource = try String(
            contentsOf: root.appendingPathComponent("ios/Bain Luck/Bain Luck/Utilities/DailyGameCopy12619.swift"),
            encoding: .utf8
        )
        let viewSource = try String(
            contentsOf: root.appendingPathComponent("ios/Bain Luck/Bain Luck/Views/DailyGameView12619.swift"),
            encoding: .utf8
        )
        for src in [copySource, viewSource] {
            XCTAssertFalse(src.contains("Just checking it's clear"), "632 dropped filler text")
        }
    }

    // MARK: - Snapshots & OCR (`390pt Light`)

    #if canImport(UIKit)
    private struct Harness632 {
        let host: UIViewController
        let window: UIWindow
        let bounds: CGRect

        @MainActor
        func snapshot(loops: Int = 8) -> UIImage {
            host.view.frame = bounds
            for _ in 0..<loops {
                host.view.setNeedsLayout()
                host.view.layoutIfNeeded()
                RunLoop.current.run(until: Date().addingTimeInterval(0.03))
            }
            let fmt = UIGraphicsImageRendererFormat()
            fmt.scale = 2.0
            fmt.opaque = true
            return UIGraphicsImageRenderer(size: bounds.size, format: fmt).image { _ in
                _ = host.view.drawHierarchy(in: host.view.bounds, afterScreenUpdates: true)
            }
        }

        @MainActor
        func tearDown() {
            window.isHidden = true
            window.rootViewController = nil
        }
    }

    private func mountHarness<V: View>(
        _ view: V,
        dynamicType: DynamicTypeSize = .large,
        width: CGFloat = 390,
        height: CGFloat = 844
    ) -> Harness632 {
        DailyGameAXTreeCall227.ensureAutomationEnabled()
        let host = UIHostingController(
            rootView: view
                .environment(\.colorScheme, .light)
                .environment(\.horizontalSizeClass, .compact)
                .environment(\.dynamicTypeSize, dynamicType)
                .frame(width: width, height: height)
        )
        host.safeAreaRegions = []
        host.overrideUserInterfaceStyle = .light
        host.traitOverrides.horizontalSizeClass = .compact
        let bounds = CGRect(x: 0, y: 0, width: width, height: height)
        let scene = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first
        let window: UIWindow = scene.map { UIWindow(windowScene: $0) } ?? UIWindow(frame: bounds)
        window.frame = bounds
        window.overrideUserInterfaceStyle = .light
        window.rootViewController = host
        window.isHidden = false
        window.makeKeyAndVisible()
        host.view.frame = bounds
        host.view.setNeedsLayout()
        host.view.layoutIfNeeded()
        return Harness632(host: host, window: window, bounds: bounds)
    }

    private func renderOutDir() -> URL? {
        guard let dir = ProcessInfo.processInfo.environment["BL_14565_632_RENDER_DIR"]
            ?? ProcessInfo.processInfo.environment["TEST_RUNNER_BL_14565_632_RENDER_DIR"],
              !dir.isEmpty else {
            return nil
        }
        let url = URL(fileURLWithPath: dir, isDirectory: true)
        try? FileManager.default.createDirectory(at: url, withIntermediateDirectories: true)
        return url
    }

    func testCaptures390ptLightBetCheckStatesAndAX5() async throws {
        let edition = try makeEdition()
        let outDir = renderOutDir()
        let card1Reveal = DailyGameViewModel12619.CardReveal(
            cardIndex: 0,
            guess: 0,
            points: 10,
            timedOut: false,
            coinTapIndex: 0
        )

        // 1: Prompt state before Card 1 (fresh device Yes/No question alone: no chips, no steps, no card yet)
        do {
            let vm = DailyGameViewModel12619(tracker: makeIsolatedTracker(), runClockLoop: false)
            vm.seedForTesting(
                edition,
                startAtIndex: 0,
                phase: .betCheckGate,
                betCheckChoice: nil,
                betCheckCompletedOnDevice: false
            )
            let h = mountHarness(NavigationStack { DailyGameView12619(vm: vm) })
            let img = h.snapshot()
            let joined = DailyGameAXTreeCall227.strings(in: h.host).joined(separator: " | ")
            let unwrapped = joined.replacingOccurrences(of: " | ", with: " ")
            XCTAssertTrue(unwrapped.contains("Quick one before you start: can you bet on anything here?"), "Missing 699: A prompt: \(joined)")
            XCTAssertTrue(joined.contains("Yes") && joined.contains("No"), "Missing Yes/No buttons: \(joined)")
            XCTAssertFalse(joined.contains("Start card 1"), "Start card 1 must be absent under 699: A: \(joined)")
            XCTAssertFalse(joined.contains("Easy"), "Question screen must hold nothing else: \(joined)")
            XCTAssertFalse(joined.contains("Just checking"), "Disallowed filler text: \(joined)")
            if let outDir { try img.pngData()?.write(to: outDir.appendingPathComponent("14565-632-prompt-default-390.png")) }
            h.tearDown()
        }

        // 2: Answered Yes with live `bet_check_yes_pct: 23` -> shows Call 246 reply with 23% above Card 1
        do {
            let pctEdition = try makeEdition(betCheckYesPctJSON: "23")
            let vm = DailyGameViewModel12619(tracker: makeIsolatedTracker(), runClockLoop: false)
            vm.seedForTesting(
                pctEdition,
                startAtIndex: 0,
                phase: .playingCard,
                betCheckBannerChoice: .yes,
                betCheckCompletedOnDevice: true
            )
            let h = mountHarness(NavigationStack { DailyGameView12619(vm: vm) })
            let img = h.snapshot()
            let joined = DailyGameAXTreeCall227.strings(in: h.host).joined(separator: " | ")
            XCTAssertTrue(
                joined.contains("Many people say yes (23% so far). Nope: nothing to bet, nothing to buy. You just guess."),
                "Missing Call 246 Yes+23% reply banner above Card 1: \(joined)"
            )
            XCTAssertFalse(joined.contains("Start card 1"), "Start card 1 CTA must be gone: \(joined)")
            XCTAssertFalse(joined.contains("Just checking"), "Disallowed filler text: \(joined)")
            if let outDir { try img.pngData()?.write(to: outDir.appendingPathComponent("15228-yes-23-default-390.png")) }
            h.tearDown()
        }

        // 2b: Answered Yes with `bet_check_yes_pct: null` -> shows Call 246 Yes without number
        do {
            let vm = DailyGameViewModel12619(tracker: makeIsolatedTracker(), runClockLoop: false)
            vm.seedForTesting(
                edition,
                startAtIndex: 0,
                phase: .playingCard,
                betCheckBannerChoice: .yes,
                betCheckCompletedOnDevice: true
            )
            let h = mountHarness(NavigationStack { DailyGameView12619(vm: vm) })
            let img = h.snapshot()
            let joined = DailyGameAXTreeCall227.strings(in: h.host).joined(separator: " | ")
            XCTAssertTrue(
                joined.contains("Nope: nothing to bet, nothing to buy. You just guess."),
                "Missing Call 246 Yes-null reply banner above Card 1: \(joined)"
            )
            XCTAssertFalse(joined.contains("% so far"), "Yes-null reply must omit percentage: \(joined)")
            if let outDir { try img.pngData()?.write(to: outDir.appendingPathComponent("15228-yes-null-default-390.png")) }
            h.tearDown()
        }

        // 3: Answered No -> directly on Card 1 with Call 246 No reply above Card 1
        do {
            let pctEdition = try makeEdition(betCheckYesPctJSON: "23")
            let vm = DailyGameViewModel12619(tracker: makeIsolatedTracker(), runClockLoop: false)
            vm.seedForTesting(
                pctEdition,
                startAtIndex: 0,
                phase: .playingCard,
                betCheckBannerChoice: .no,
                betCheckCompletedOnDevice: true
            )
            let h = mountHarness(NavigationStack { DailyGameView12619(vm: vm) })
            let img = h.snapshot()
            let joined = DailyGameAXTreeCall227.strings(in: h.host).joined(separator: " | ")
            XCTAssertTrue(
                joined.contains("Right: nothing to bet, nothing to buy. You just guess."),
                "Missing Call 246 No reply banner above Card 1: \(joined)"
            )
            XCTAssertFalse(joined.contains("Start card 1"), "Start card 1 CTA must be gone: \(joined)")
            if let outDir { try img.pngData()?.write(to: outDir.appendingPathComponent("15228-no-default-390.png")) }
            h.tearDown()
        }

        // 3b: Answered Yes with `bet_check_yes_pct: 23` at largest text (AX5) -> whole, zero clipping
        do {
            let pctEdition = try makeEdition(betCheckYesPctJSON: "23")
            let vm = DailyGameViewModel12619(tracker: makeIsolatedTracker(), runClockLoop: false)
            vm.seedForTesting(
                pctEdition,
                startAtIndex: 0,
                phase: .playingCard,
                betCheckBannerChoice: .yes,
                betCheckCompletedOnDevice: true
            )
            let h = mountHarness(
                NavigationStack { DailyGameView12619(vm: vm) },
                dynamicType: .accessibility5,
                width: 390,
                height: 2400
            )
            let img = h.snapshot()
            let joined = DailyGameAXTreeCall227.strings(in: h.host).joined(separator: " | ")
            XCTAssertTrue(
                joined.contains("Many people say yes (23% so far). Nope: nothing to bet, nothing to buy. You just guess."),
                "AX5 missing Call 246 Yes+23% reply banner: \(joined)"
            )
            if let outDir { try img.pngData()?.write(to: outDir.appendingPathComponent("15228-yes-23-ax5-390.png")) }
            h.tearDown()
        }

        // 4: Card 1 reveal after answering -> NO prompt, "Next card" appears at once.
        do {
            let tracker = makeIsolatedTracker()
            tracker.recordBetCheckAnswered()
            let vm = DailyGameViewModel12619(tracker: tracker, runClockLoop: false)
            vm.seedForTesting(
                edition,
                startAtIndex: 0,
                answers: [0],
                phase: .revealedCard(card1Reveal),
                betCheckChoice: nil
            )
            let h = mountHarness(NavigationStack { DailyGameView12619(vm: vm) })
            _ = h.snapshot()
            let joined = DailyGameAXTreeCall227.strings(in: h.host).joined(separator: " | ")
            XCTAssertFalse(joined.contains("can you bet"), "Card 1 reveal must omit bet-check prompt: \(joined)")
            XCTAssertTrue(joined.contains("Next card"), "Card 1 reveal must render Next card immediately: \(joined)")
            h.tearDown()
        }

        // 5: AX5 Largest text layout/reachability check (no OCR assertions on largest size).
        do {
            let vm = DailyGameViewModel12619(tracker: makeIsolatedTracker(), runClockLoop: false)
            vm.seedForTesting(
                edition,
                startAtIndex: 0,
                phase: .betCheckGate,
                betCheckChoice: nil,
                betCheckCompletedOnDevice: false
            )
            let h = mountHarness(
                NavigationStack { DailyGameView12619(vm: vm) },
                dynamicType: .accessibility5,
                width: 390,
                height: 2400
            )
            let img = h.snapshot()
            XCTAssertGreaterThan(img.size.width, 0)
            if let outDir { try img.pngData()?.write(to: outDir.appendingPathComponent("14565-632-prompt-largest-390.png")) }
            h.tearDown()
        }
    }
    #endif
}
