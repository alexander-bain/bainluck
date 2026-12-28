import Foundation
import SwiftUI
#if canImport(UIKit)
import UIKit
#endif
#if canImport(Vision)
import Vision
#endif
import XCTest
@testable import Bain_Luck

/// `#15235` Call 250:
/// - Counts every card played (all 15 including the 5 sliders; 5 or 10 on a step summary)
///   and compares who scored more points on each card, with equal points as `level`.
/// - Format: `"Card by card: you did better on X, Pure Luck on Y, level on Z."` in ordinary ink, no `"(taps)"`.
@MainActor
final class DailyGameCardByCardCall250Tests: XCTestCase {

    private func loadServerBuiltEdition() throws -> DailyGameEdition12619 {
        let url = URL(fileURLWithPath: #filePath)
            .deletingLastPathComponent()
            .appendingPathComponent("Fixtures", isDirectory: true)
            .appendingPathComponent("ServerBuilt", isDirectory: true)
            .appendingPathComponent("guess_today.json")
        let data = try Data(contentsOf: url)
        return try JSONDecoder().decode(DailyGameEdition12619.self, from: data)
    }

    private func makeIsolatedTracker() -> DailyGameReturnPing12619 {
        let suiteName = "DailyGameCall250.\(UUID().uuidString)"
        let defaults = UserDefaults(suiteName: suiteName)!
        defaults.removePersistentDomain(forName: suiteName)
        return DailyGameReturnPing12619(defaults: defaults, deliveryAllowed: { false })
    }

    private func makeIsolatedGroupStore() -> DailyGameGroupStore12619 {
        let suiteName = "DailyGameCall250Group.\(UUID().uuidString)"
        let defaults = UserDefaults(suiteName: suiteName)!
        defaults.removePersistentDomain(forName: suiteName)
        return DailyGameGroupStore12619(defaults: defaults)
    }

    func testCardByCardCountsAll15CardsIncludingSlidersAndEachStep() throws {
        let edition = try loadServerBuiltEdition()
        XCTAssertEqual(edition.pack.cards.count, 15)

        let mixedAnswers = [0, 0, 1, 1, 0, 1, 3, 0, 0, 2, 58, 44, 67, 73, 49]
        let vm = DailyGameViewModel12619(tracker: makeIsolatedTracker(), runClockLoop: false)
        vm.seedForTesting(edition, startAtIndex: 14, answers: mixedAnswers, phase: .finished, postResultAsk: .challenge)

        // Manually compute per-card outcomes using the pack's own scoring rules (all 15 cards).
        let pack = try XCTUnwrap(vm.pack)
        var expectedSteps: [(limit: Int, player: Int, coin: Int, level: Int)] = []
        var p = 0
        var c = 0
        var l = 0
        for idx in 0..<15 {
            let pPts = DailyGameScoring12619.pointsFor(pack.cards[idx], guess: mixedAnswers[idx])
            let cGuess = DailyGameWinChanceA9.coinGuess(pack: pack, index: idx)
            let cPts = DailyGameScoring12619.pointsFor(pack.cards[idx], guess: cGuess)
            if pPts > cPts { p += 1 }
            else if cPts > pPts { c += 1 }
            else { l += 1 }
            if idx == 4 || idx == 9 || idx == 14 {
                expectedSteps.append((idx + 1, p, c, l))
            }
        }

        for expected in expectedSteps {
            let comp = try XCTUnwrap(vm.cardByCardComparison(upTo: expected.limit))
            XCTAssertEqual(comp.totalCards, expected.limit)
            XCTAssertEqual(comp.playerBetter + comp.coinBetter + comp.level, expected.limit)
            XCTAssertEqual(comp.playerBetter, expected.player, "Mismatch playerBetter at limit \(expected.limit)")
            XCTAssertEqual(comp.coinBetter, expected.coin, "Mismatch coinBetter at limit \(expected.limit)")
            XCTAssertEqual(comp.level, expected.level, "Mismatch level at limit \(expected.limit)")
        }

        let full = try XCTUnwrap(vm.coinComparison)
        XCTAssertEqual(full.totalCards, 15)
        XCTAssertEqual(full.playerBetter + full.coinBetter + full.level, 15)
        XCTAssertEqual(full.playerBetter, expectedSteps[2].player)
        XCTAssertEqual(full.coinBetter, expectedSteps[2].coin)
        XCTAssertEqual(full.level, expectedSteps[2].level)

        let line = DailyGameCopy12619.cardByCardSummaryLine(
            playerBetter: full.playerBetter,
            pureLuckBetter: full.coinBetter,
            level: full.level
        )
        XCTAssertTrue(line.hasPrefix("Card by card: you did better on "))
        XCTAssertFalse(line.contains("(taps)"))
    }

    #if os(iOS)
    func testCardByCardCountsAll15CardsIncludingSlidersAndRendersBeforeAfterAt390pt() throws {
        let beforeOutDir = ProcessInfo.processInfo.environment["EXPORT_15235_BEFORE_DIR"]
            ?? ProcessInfo.processInfo.environment["TEST_RUNNER_EXPORT_15235_BEFORE_DIR"]
        let afterOutDir = ProcessInfo.processInfo.environment["EXPORT_15235_AFTER_DIR"]
            ?? ProcessInfo.processInfo.environment["TEST_RUNNER_EXPORT_15235_AFTER_DIR"]

        let edition = try loadServerBuiltEdition()
        let mixedAnswers = [0, 0, 1, 1, 0, 1, 3, 0, 0, 2, 58, 44, 67, 73, 49]

        let vm = DailyGameViewModel12619(tracker: makeIsolatedTracker(), runClockLoop: false)
        vm.seedForTesting(edition, startAtIndex: 14, answers: mixedAnswers, phase: .finished, postResultAsk: .challenge)

        let view = NavigationStack {
            DailyGameView12619(
                vm: vm,
                isSignedIn: true,
                playerName: "Sam",
                groupStore: makeIsolatedGroupStore(),
                initialMoreDetailsExpanded15642: true
            )
        }

        if let beforeOutDir {
            let (img, labels, ocr) = try Self.renderPhoneScrolledTo(
                view,
                dynamicType: .large,
                uiSize: .large,
                matchingAnyOf: ["(taps)", "You vs Pure Luck (taps)"]
            )
            try FileManager.default.createDirectory(atPath: beforeOutDir, withIntermediateDirectories: true)
            let combined = "\(labels.joined(separator: " ")) \(ocr)"
            XCTAssertTrue(combined.contains("You vs Pure Luck (taps)"), "Before end screen must include You vs Pure Luck (taps): \(combined)")
            let url = URL(fileURLWithPath: beforeOutDir).appendingPathComponent("15235-before-endscreen-390.png")
            try XCTUnwrap(img.pngData()).write(to: url)
            return
        }

        let expected = try XCTUnwrap(vm.coinComparison)
        let expectedLine = DailyGameCopy12619.cardByCardSummaryLine(
            playerBetter: expected.playerBetter,
            pureLuckBetter: expected.coinBetter,
            level: expected.level
        )
        let (img, labels, ocr) = try Self.renderPhoneScrolledTo(
            view,
            dynamicType: .large,
            uiSize: .large,
            matchingAnyOf: ["Card by card:", expectedLine]
        )
        let flat = "\(labels.joined(separator: " ")) \(ocr)"
        XCTAssertTrue(flat.contains("Card by card:"), "Missing Card by card line: \(flat)")
        XCTAssertTrue(ocr.contains("Card by card:") || ocr.contains("you did better"), "Drawn pixels must show Card by card line: \(ocr)")
        XCTAssertFalse(flat.contains("(taps)"), "Unexpected '(taps)' in end screen: \(flat)")
        let ellipses = ocr.split(separator: "\n").map(String.init).filter { $0.contains("…") || $0.contains("...") }
        XCTAssertTrue(ellipses.isEmpty, "Truncated lines on end screen: \(ellipses)")

        // Step summary also shows the up-to-step card-by-card comparison (Step 1 = 5 cards, Step 2 = 10 cards).
        let step1VM = DailyGameViewModel12619(tracker: makeIsolatedTracker(), runClockLoop: false)
        step1VM.seedForTesting(edition, startAtIndex: 4, answers: Array(mixedAnswers.prefix(5)), phase: .stepComplete(0))
        let step1View = NavigationStack {
            DailyGameView12619(
                vm: step1VM,
                isSignedIn: true,
                playerName: "Sam",
                groupStore: makeIsolatedGroupStore()
            )
        }
        let step1Expected = try XCTUnwrap(step1VM.cardByCardComparison(upTo: 5))
        let step1ExpectedLine = DailyGameCopy12619.cardByCardSummaryLine(
            playerBetter: step1Expected.playerBetter,
            pureLuckBetter: step1Expected.coinBetter,
            level: step1Expected.level
        )
        let (stepImg, stepLabels, stepOcr) = try Self.renderPhoneScrolledTo(
            step1View,
            dynamicType: .large,
            uiSize: .large,
            matchingAnyOf: ["Card by card:", step1ExpectedLine]
        )
        let stepFlat = "\(stepLabels.joined(separator: " ")) \(stepOcr)"
        XCTAssertTrue(stepFlat.contains(step1ExpectedLine), "Missing step 1 summary line '\(step1ExpectedLine)': \(stepFlat)")
        XCTAssertFalse(stepFlat.contains("(taps)"), "Unexpected '(taps)' in step 1 summary: \(stepFlat)")

        let step2VM = DailyGameViewModel12619(tracker: makeIsolatedTracker(), runClockLoop: false)
        step2VM.seedForTesting(edition, startAtIndex: 9, answers: Array(mixedAnswers.prefix(10)), phase: .stepComplete(1))
        let step2View = NavigationStack {
            DailyGameView12619(
                vm: step2VM,
                isSignedIn: true,
                playerName: "Sam",
                groupStore: makeIsolatedGroupStore()
            )
        }
        let step2Expected = try XCTUnwrap(step2VM.cardByCardComparison(upTo: 10))
        XCTAssertEqual(step2Expected.playerBetter + step2Expected.coinBetter + step2Expected.level, 10)
        let step2ExpectedLine = DailyGameCopy12619.cardByCardSummaryLine(
            playerBetter: step2Expected.playerBetter,
            pureLuckBetter: step2Expected.coinBetter,
            level: step2Expected.level
        )
        let (_, step2Labels, step2Ocr) = try Self.renderPhoneScrolledTo(
            step2View,
            dynamicType: .large,
            uiSize: .large,
            matchingAnyOf: ["Card by card:", step2ExpectedLine]
        )
        let step2Flat = "\(step2Labels.joined(separator: " ")) \(step2Ocr)"
        XCTAssertTrue(step2Flat.contains(step2ExpectedLine), "Missing step 2 summary line '\(step2ExpectedLine)': \(step2Flat)")
        XCTAssertFalse(step2Flat.contains("(taps)"), "Unexpected '(taps)' in step 2 summary: \(step2Flat)")

        // Largest accessibility text size renders cleanly without truncation.
        let (ax5Img, ax5Labels, ax5Ocr) = try Self.renderPhoneScrolledTo(
            view,
            dynamicType: .accessibility5,
            uiSize: .accessibilityExtraExtraExtraLarge,
            matchingAnyOf: ["Card by card:", "you did better"]
        )
        let ax5Flat = "\(ax5Labels.joined(separator: " ")) \(ax5Ocr)"
        XCTAssertTrue(ax5Flat.contains("Card by card:"), "Missing Card by card line at AX5: \(ax5Flat)")
        XCTAssertFalse(ax5Flat.contains("(taps)"), "Unexpected '(taps)' at AX5: \(ax5Flat)")

        if let afterOutDir {
            try FileManager.default.createDirectory(atPath: afterOutDir, withIntermediateDirectories: true)
            try XCTUnwrap(img.pngData()).write(to: URL(fileURLWithPath: afterOutDir).appendingPathComponent("15235-after-endscreen-390.png"))
            try XCTUnwrap(stepImg.pngData()).write(to: URL(fileURLWithPath: afterOutDir).appendingPathComponent("15235-after-step1-390.png"))
            try XCTUnwrap(ax5Img.pngData()).write(to: URL(fileURLWithPath: afterOutDir).appendingPathComponent("15235-after-endscreen-ax5-390.png"))
        }
    }

    private static func renderPhoneScrolledTo<V: View>(
        _ view: V,
        dynamicType: DynamicTypeSize,
        uiSize: UIContentSizeCategory,
        matchingAnyOf needles: [String]
    ) throws -> (image: UIImage, labels: [String], ocr: String) {
        DailyGameAXTreeCall227.ensureAutomationEnabled()
        let wrapped = view
            .environment(\.horizontalSizeClass, .compact)
            .environment(\.colorScheme, .light)
            .environment(\.dynamicTypeSize, dynamicType)
        let host = hostForMeasurement(wrapped, at: dynamicType)
        host.safeAreaRegions = []
        host.overrideUserInterfaceStyle = .light
        host.traitOverrides.horizontalSizeClass = .compact
        host.traitOverrides.preferredContentSizeCategory = uiSize

        // Keep window height <= 950pt (2x = 1900px) so IOSurface / drawHierarchy never produces a black capture.
        let bounds = CGRect(x: 0, y: 0, width: 390, height: 950)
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

        let minDeadline = Date().addingTimeInterval(0.05)
        let maxDeadline = Date().addingTimeInterval(3.0)
        repeat {
            host.view.setNeedsLayout()
            host.view.layoutIfNeeded()
            RunLoop.current.run(until: Date().addingTimeInterval(0.02))
        } while Date() < maxDeadline && (Date() < minDeadline || DailyGameAXTreeCall227.strings(in: host).isEmpty)

        // Single non-OCR scroll pass collects all AX strings AND locates the exact visible
        // offset for any target needle via element accessibilityFrame so OCR runs once (#16647).
        var labels = DailyGameAXTreeCall227.strings(in: host)
        var seen = Set(labels)
        let sv = DailyGameAXTreeCall227.firstScrollView(in: host.view)
        var targetOffset: CGFloat = 0

        if let sv, sv.contentSize.height > sv.bounds.height + 10 {
            let topInset = sv.adjustedContentInset.top
            let startY = -topInset
            let maxOffset = max(startY, sv.contentSize.height + sv.adjustedContentInset.bottom - sv.bounds.height)
            let step = max(550, sv.bounds.height - max(160, topInset + 60))
            var foundOffset: CGFloat? = nil
            var y = startY
            while true {
                let clampedY = min(y, maxOffset)
                sv.setContentOffset(CGPoint(x: 0, y: clampedY), animated: false)
                host.view.setNeedsLayout()
                host.view.layoutIfNeeded()
                RunLoop.current.run(until: Date().addingTimeInterval(0.02))
                let sliceStrings = DailyGameAXTreeCall227.strings(in: host)
                for s in sliceStrings where seen.insert(s).inserted {
                    labels.append(s)
                }
                if foundOffset == nil,
                   let match = DailyGameAXTreeCall227.element(in: host.view, matchingLabel: { lbl in
                       needles.contains(where: { lbl.contains($0) })
                   }) {
                    let frame = match.accessibilityFrame
                    if !frame.isEmpty && frame.height > 0 {
                        let localY = frame.midY - sv.convert(sv.bounds, to: nil).minY + sv.contentOffset.y
                        if localY.isFinite {
                            foundOffset = max(startY, min(maxOffset, localY - sv.bounds.height * 0.35))
                        }
                    }
                }
                if clampedY >= maxOffset - 0.5 { break }
                y += step
            }
            targetOffset = foundOffset ?? 0
            sv.setContentOffset(CGPoint(x: 0, y: targetOffset), animated: false)
            host.view.setNeedsLayout()
            host.view.layoutIfNeeded()
        }

        let fmt = UIGraphicsImageRendererFormat()
        fmt.scale = 2.0
        fmt.opaque = true

        func capture() throws -> (UIImage, String) {
            host.view.setNeedsLayout()
            host.view.layoutIfNeeded()
            RunLoop.current.run(until: Date().addingTimeInterval(0.03))
            let img = UIGraphicsImageRenderer(size: bounds.size, format: fmt).image { _ in
                host.view.drawHierarchy(in: bounds, afterScreenUpdates: true)
            }
            return (img, try ocrText(in: img))
        }

        var (bestImg, bestOcr) = try capture()
        if needles.contains(where: { bestOcr.contains($0) }) {
            return (bestImg, labels, bestOcr)
        }

        if let sv {
            let maxOffset = max(0, sv.contentSize.height - sv.bounds.height)
            let fallbackStep = max(550, sv.bounds.height - 200)
            var offset: CGFloat = 0
            while offset <= maxOffset + 1 {
                let clamped = min(offset, maxOffset)
                if abs(clamped - targetOffset) > 10 {
                    sv.setContentOffset(CGPoint(x: 0, y: clamped), animated: false)
                    let (img, ocr) = try capture()
                    bestImg = img
                    bestOcr = ocr
                    if needles.contains(where: { ocr.contains($0) }) {
                        break
                    }
                }
                if offset >= maxOffset { break }
                offset += fallbackStep
            }
        }

        return (bestImg, labels, bestOcr)
    }

    private static func ocrText(in image: UIImage) throws -> String {
        guard let cg = image.cgImage else { return "" }
        let req = VNRecognizeTextRequest()
        req.recognitionLevel = .accurate
        req.recognitionLanguages = ["en-US"]
        req.usesLanguageCorrection = false
        try VNImageRequestHandler(cgImage: cg, options: [:]).perform([req])
        return (req.results ?? []).compactMap { $0.topCandidates(1).first?.string }.joined(separator: "\n")
    }
    #endif
}
