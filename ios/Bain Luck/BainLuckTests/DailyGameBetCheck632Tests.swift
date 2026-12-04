import Foundation
import SwiftUI
#if canImport(UIKit)
import UIKit
import Vision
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

    private func makeEdition() throws -> DailyGameEdition12619 {
        let json = """
        {
          "day": "2026-12-04",
          "today_day": "2026-12-04",
          "is_today": true,
          "edition_code": "4M",
          "frozen_at": "2026-12-04T14:00:00Z",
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

    // MARK: - Unit Tests

    func testBetCheckOnlyAppliesToCard1RevealAndResetsOnPractice() throws {
        let edition = try makeEdition()
        let vm = DailyGameViewModel12619(runClockLoop: false)
        vm.seedForTesting(edition, startAtIndex: 0, phase: .playingCard)

        XCTAssertFalse(vm.requiresBetCheckOnCurrentReveal)
        vm.selectBetCheck(.yes)
        XCTAssertNil(vm.betCheckChoice)

        // Commit Card 1 -> Card 1 reveal requires the 632 check.
        vm.selectTapOption(0)
        vm.lockInCurrentAnswer()
        XCTAssertTrue(vm.requiresBetCheckOnCurrentReveal)
        XCTAssertNil(vm.betCheckChoice)

        vm.selectBetCheck(.yes)
        XCTAssertEqual(vm.betCheckChoice, .yes)
        XCTAssertEqual(
            DailyGameCopy12619.betCheckReply(.yes),
            "Nope. Nothing to bet, nothing to buy."
        )

        vm.selectBetCheck(.no)
        XCTAssertEqual(vm.betCheckChoice, .no)
        XCTAssertEqual(
            DailyGameCopy12619.betCheckReply(.no),
            "Right. Nothing to bet, nothing to buy."
        )

        // Card 2 reveal does not require the 632 check.
        vm.advanceAfterReveal()
        vm.selectTapOption(1)
        vm.lockInCurrentAnswer()
        XCTAssertFalse(vm.requiresBetCheckOnCurrentReveal)

        // Practice replay resets betCheckChoice.
        vm.restartLocallyForPractice()
        XCTAssertNil(vm.betCheckChoice)
    }

    func testCopyExcludesDisallowedFillerAndArrowAndKeepsSwitchOff() throws {
        XCTAssertFalse(ReleaseSurfaces.dailyGameEnabled)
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

    private func ocrStrings(_ image: UIImage) throws -> [String] {
        let req = VNRecognizeTextRequest()
        req.recognitionLevel = .accurate
        req.usesLanguageCorrection = false
        let cg = try XCTUnwrap(image.cgImage)
        try VNImageRequestHandler(cgImage: cg, options: [:]).perform([req])
        return (req.results ?? []).compactMap { $0.topCandidates(1).first?.string }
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

        // 1: Prompt state (Card 1 reveal + Yes/No question, no Next card CTA yet)
        do {
            let vm = DailyGameViewModel12619(runClockLoop: false)
            vm.seedForTesting(
                edition,
                startAtIndex: 0,
                answers: [0],
                phase: .revealedCard(card1Reveal),
                betCheckChoice: nil
            )
            let h = mountHarness(NavigationStack { DailyGameView12619(vm: vm) })
            let img = h.snapshot()
            let joined = try ocrStrings(img).joined(separator: " | ")
            XCTAssertTrue(joined.contains("Quick one: can you bet on anything here?"), "Missing 632 prompt: \(joined)")
            XCTAssertTrue(joined.contains("Yes") && joined.contains("No"), "Missing Yes/No buttons: \(joined)")
            XCTAssertFalse(joined.contains("Next card"), "Next card must wait until 632 is answered: \(joined)")
            XCTAssertFalse(joined.contains("Just checking"), "Disallowed filler text: \(joined)")
            if let outDir { try img.pngData()?.write(to: outDir.appendingPathComponent("14565-632-prompt-default-390.png")) }
            h.tearDown()
        }

        // 2: Answered Yes -> "Nope. Nothing to bet, nothing to buy." + "Next card"
        do {
            let vm = DailyGameViewModel12619(runClockLoop: false)
            vm.seedForTesting(
                edition,
                startAtIndex: 0,
                answers: [0],
                phase: .revealedCard(card1Reveal),
                betCheckChoice: .yes
            )
            let h = mountHarness(NavigationStack { DailyGameView12619(vm: vm) })
            let img = h.snapshot()
            let joined = try ocrStrings(img).joined(separator: " | ")
            XCTAssertTrue(joined.contains("Nope. Nothing to bet, nothing to buy."), "Missing Yes reply: \(joined)")
            XCTAssertTrue(joined.contains("Next card"), "Missing Next card CTA after Yes: \(joined)")
            XCTAssertFalse(joined.contains("Just checking"), "Disallowed filler text: \(joined)")
            if let outDir { try img.pngData()?.write(to: outDir.appendingPathComponent("14565-632-reply-yes-default-390.png")) }
            h.tearDown()
        }

        // 3: Answered No -> "Right. Nothing to bet, nothing to buy." + "Next card"
        do {
            let vm = DailyGameViewModel12619(runClockLoop: false)
            vm.seedForTesting(
                edition,
                startAtIndex: 0,
                answers: [0],
                phase: .revealedCard(card1Reveal),
                betCheckChoice: .no
            )
            let h = mountHarness(NavigationStack { DailyGameView12619(vm: vm) })
            let img = h.snapshot()
            let joined = try ocrStrings(img).joined(separator: " | ")
            XCTAssertTrue(joined.contains("Right. Nothing to bet, nothing to buy."), "Missing No reply: \(joined)")
            XCTAssertTrue(joined.contains("Next card"), "Missing Next card CTA after No: \(joined)")
            if let outDir { try img.pngData()?.write(to: outDir.appendingPathComponent("14565-632-reply-no-default-390.png")) }
            h.tearDown()
        }

        // 4: AX5 Largest text layout/reachability check (no OCR assertions on largest size).
        do {
            let vm = DailyGameViewModel12619(runClockLoop: false)
            vm.seedForTesting(
                edition,
                startAtIndex: 0,
                answers: [0],
                phase: .revealedCard(card1Reveal),
                betCheckChoice: nil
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
