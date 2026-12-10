import SwiftUI
import XCTest
@testable import Bain_Luck

#if os(iOS)
import UIKit
import Vision
#endif

/// `#15393` (Pure Luck guess hidden with `.picking` face until card reveal) and
/// `#15394` Row 2 (Play door Showdown sentence matches `standingsByCards`).
@MainActor
final class ShowdownPureLuckHiddenAndRuleLine15393Tests: XCTestCase {

    private func makeBank(count: Int = 14) -> [RodeoCard14919] {
        let topics = RodeoTopic14919.allCases
        return (0..<count).map { idx in
            let num = idx + 1
            return RodeoCard14919(
                id: "sd15393-\(num)",
                cardId: num,
                marketId: 3000 + num,
                outcomeId: 4000 + num,
                topic: topics[idx % topics.count],
                prompt: "Made-up card prompt #\(num) stays crisp on iPhone.",
                sub: "Made-up context for synthetic card #\(num).",
                answer: [35, 61, 48, 61, 72, 24, 55, 81, 19, 64, 42, 77, 30, 68][idx % 14]
            )
        }
    }

    func testPlayDoorShowdownLineMatchesStandingsByCardsAndDropsLowestAverageMiss15394() {
        let line = PlayDoorCopy14973.showdownLine
        XCTAssertTrue(
            line.localizedCaseInsensitiveContains("most cards"),
            "Expected Showdown Play door sentence to state most cards wins: \(line)"
        )
        XCTAssertFalse(
            line.localizedCaseInsensitiveContains("lowest average miss"),
            "Old misstated Showdown Play door phrase must be gone: \(line)"
        )

        // Rule alignment guard: most cards won outranks lower average miss.
        let standings = ShowdownRules14919.standingsByCards([
            ShowdownSeat14919(name: "Eli", misses: [1, 1, 20, 20], isLuck: false),   // 42 total miss, 2 wins
            ShowdownSeat14919(name: "Tessa", misses: [5, 5, 5, 25], isLuck: false),  // 40 total miss, 1 win
            ShowdownSeat14919(name: ShowdownRules14919.pureLuck, misses: [3, 3, 22, 10], isLuck: true), // 38 total, 1 win
        ])
        XCTAssertEqual(standings.first?.name, "Eli")
        XCTAssertGreaterThan(standings[0].cardsWon, standings[1].cardsWon)
        XCTAssertGreaterThan(standings[0].totalMiss, standings[1].totalMiss)
    }

    #if os(iOS)
    private func renderShowdown(
        _ vm: ShowdownViewModel14973,
        height: CGFloat = 1000,
        saveFilename: String? = nil
    ) throws -> (strings: [String], ocr: String) {
        let view = NavigationStack {
            ShowdownView14973(viewModel: vm)
        }
        .environment(\.horizontalSizeClass, .compact)
        .environment(\.colorScheme, .light)
        .frame(width: 390, height: height)

        DailyGameAXTreeCall227.ensureAutomationEnabled()
        let bounds = CGRect(x: 0, y: 0, width: 390, height: height)
        let host = hostForMeasurement(view, at: .large)
        host.overrideUserInterfaceStyle = .light
        host.traitOverrides.horizontalSizeClass = .compact

        let scene = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first
        let window = scene.map { UIWindow(windowScene: $0) } ?? UIWindow(frame: bounds)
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
        let image = UIGraphicsImageRenderer(size: bounds.size, format: fmt).image { ctx in
            if !host.view.drawHierarchy(in: host.view.bounds, afterScreenUpdates: true) {
                host.view.layer.render(in: ctx.cgContext)
            }
        }

        if let saveFilename,
           let rawDir = ProcessInfo.processInfo.environment["TEST_RUNNER_BL_SAVE_15393_DIR"]
            ?? ProcessInfo.processInfo.environment["BL_SAVE_15393_DIR"],
           !rawDir.isEmpty,
           let png = image.pngData() {
            let url = URL(fileURLWithPath: rawDir, isDirectory: true)
            try FileManager.default.createDirectory(at: url, withIntermediateDirectories: true)
            try png.write(to: url.appendingPathComponent(saveFilename))
        }

        let cg = try XCTUnwrap(image.cgImage)
        let req = VNRecognizeTextRequest()
        req.recognitionLevel = .accurate
        req.usesLanguageCorrection = false
        try VNImageRequestHandler(cgImage: cg, options: [:]).perform([req])
        let ocr = (req.results ?? [])
            .compactMap { $0.topCandidates(1).first?.string }
            .joined(separator: " ")

        let strings = DailyGameAXTreeCall227.collectScrollAwareStrings(in: host)
        return (strings, ocr)
    }

    func testPureLuckGuessIsHiddenWithPickingFaceDuringGuessAndAppearsOnReveal15393() throws {
        let suite = "Showdown15393-\(UUID().uuidString)"
        let defaults = UserDefaults(suiteName: suite)!
        defaults.removePersistentDomain(forName: suite)
        defer { defaults.removePersistentDomain(forName: suite) }

        // Pick RNG so Pure Luck's pre-drawn guess is distinct from human default 50 and card answers.
        let vm = ShowdownViewModel14973(
            randomSource: { 0.87 },
            winChanceRounds: 100,
            seenStore: ShowdownSeenStore14973(defaults: defaults),
            initialBank: makeBank(count: 14)
        )
        vm.updateTypedName(at: 0, value: "Maya")
        vm.updateTypedName(at: 1, value: "Devon")
        vm.startRound()

        let card = try XCTUnwrap(vm.currentCard)
        let luckPercent = "\(vm.currentLuckGuess)%"
        XCTAssertNotEqual(vm.currentLuckGuess, 50, "Pre-drawn luck guess must differ from default 50% for this guard")
        XCTAssertNotEqual(vm.currentLuckGuess, card.answer)

        // Ensure neither human shows Pure Luck's number while guessing
        vm.setGuess(50, forSeat: 0)
        vm.setGuess(50, forSeat: 1)

        let (guessStrings, guessOCR) = try renderShowdown(
            vm,
            height: 1000,
            saveFilename: "showdown-luck-hidden-390.png"
        )
        XCTAssertTrue(guessStrings.contains(ShowdownRules14919.pureLuck))
        XCTAssertTrue(
            guessStrings.contains(PureLuckPose716A.picking.accessibilityLabel),
            "Expected Pure Luck picking accessibility label during .guess: \(guessStrings)"
        )
        XCTAssertFalse(
            guessOCR.contains(luckPercent),
            "Pure Luck's guess \(luckPercent) leaked into rendered .guess OCR: \(guessOCR)"
        )
        XCTAssertFalse(
            guessStrings.contains(where: { $0.contains(luckPercent) }),
            "Pure Luck's guess \(luckPercent) leaked into .guess AX strings: \(guessStrings)"
        )

        // Reveal: Pure Luck's drawn guess now appears alongside everyone else's.
        vm.revealCurrentCard()
        let (revealStrings, revealOCR) = try renderShowdown(vm, height: 1120)
        XCTAssertTrue(
            revealOCR.contains(luckPercent) || revealStrings.contains(where: { $0.contains(luckPercent) }),
            "Expected Pure Luck's \(luckPercent) after reveal. OCR=\(revealOCR) AX=\(revealStrings)"
        )
        XCTAssertTrue(revealStrings.contains(where: { $0.contains(luckPercent) }))
    }
    #endif
}
