import SwiftUI
import UIKit
import Vision
import XCTest
@testable import Bain_Luck

@MainActor
final class TodayLabelingRowNextSet14562Tests: XCTestCase {
    private func renderAndRecognizeText<V: View>(
        of view: V,
        pngOutputEnvName: String? = nil,
        width: CGFloat = 390,
        height: CGFloat = 120
    ) throws -> (UIImage, String) {
        let host = hostForMeasurement(view, at: .large)
        let frame = CGRect(x: 0, y: 0, width: width, height: height)
        host.view.frame = frame

        let scene = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first
        let window: UIWindow = scene.map { UIWindow(windowScene: $0) } ?? UIWindow(frame: frame)
        window.frame = frame
        window.overrideUserInterfaceStyle = .light
        window.backgroundColor = .systemGroupedBackground
        window.rootViewController = host
        window.isHidden = false
        window.makeKeyAndVisible()
        host.view.setNeedsLayout()
        host.view.layoutIfNeeded()

        let fmt = UIGraphicsImageRendererFormat()
        fmt.scale = 2.0
        fmt.opaque = true
        let image = UIGraphicsImageRenderer(size: frame.size, format: fmt).image { _ in
            host.view.drawHierarchy(in: host.view.bounds, afterScreenUpdates: true)
        }

        if let pngOutputEnvName,
           let outPath = ProcessInfo.processInfo.environment[pngOutputEnvName],
           !outPath.isEmpty {
            let outURL = URL(fileURLWithPath: outPath)
            let gateURL = outURL.deletingLastPathComponent().appendingPathComponent(".capture")
            if FileManager.default.fileExists(atPath: gateURL.path), let png = image.pngData() {
                try png.write(to: outURL)
            }
        }

        guard let cg = image.cgImage else {
            return (image, "")
        }
        let req = VNRecognizeTextRequest()
        req.recognitionLevel = .accurate
        req.usesLanguageCorrection = false
        try VNImageRequestHandler(cgImage: cg, options: [:]).perform([req])
        let text = (req.results ?? [])
            .compactMap { $0.topCandidates(1).first?.string }
            .joined(separator: " ")
        return (image, text)
    }

    func testRowCountsNextUnfinishedSetInsteadOfSayingAllCaughtUp() throws {
        let store = DailyLabelingStore14562()
        let dailyDone = UnifiedBatchSummaryOption14562(
            batchId: "label-triage-daily-2026-12-04",
            surface: "label_triage",
            questionKind: "keep_fix_drop",
            title: "Today's Discover Cards",
            shortLabel: "Today's set",
            intro: "Daily set",
            exampleCount: 0,
            totalItems: 19,
            completedCount: 19
        )
        let gameCards = UnifiedBatchSummaryOption14562(
            batchId: "label-game-cards-v1",
            surface: "label_triage",
            questionKind: "keep_fix_drop",
            title: "Game cards",
            shortLabel: "Game cards",
            intro: "Grade Rodeo game cards.",
            exampleCount: 5,
            totalItems: 200,
            completedCount: 0
        )
        store.apply(batchList: UnifiedBatchListResponse14562(
            grader: "helper",
            allowedCategories: nil,
            dailyStreak: 2,
            flaggedResolvedCount: 0,
            flaggedResolvedMessage: nil,
            dailyStatusMessage: nil,
            batches: [dailyDone, gameCards]
        ))

        // Daily morning reminder count stays 0 so daily reminders are not falsely altered.
        XCTAssertEqual(store.remainingDailyCount, 0)
        XCTAssertFalse(store.hasPendingDailyCards)

        // Entry row tracks what DailyLabelingViewModel14562.load will actually open next.
        XCTAssertEqual(store.nextOpenBatch?.batchId, "label-game-cards-v1")
        XCTAssertEqual(store.nextOpenRemainingCount, 200)
        XCTAssertEqual(store.nextOpenNonDailyLabel, "Game cards")

        let beforeRow = VStack {
            TodayLabelingRow14562(
                remainingCount: store.remainingDailyCount,
                dailyStreak: store.dailyStreak,
                surfaceStyle: .card
            )
            .padding(16)
        }
        .frame(width: 390, height: 120)
        .background(Color.pageBackground)
        _ = try renderAndRecognizeText(of: beforeRow, pngOutputEnvName: "BL_ROW_BEFORE_PNG")

        let row = VStack {
            TodayLabelingRow14562(
                remainingCount: store.nextOpenRemainingCount,
                dailyStreak: store.dailyStreak,
                surfaceStyle: .card,
                nextSetLabel: store.nextOpenNonDailyLabel
            )
            .padding(16)
        }
        .frame(width: 390, height: 120)
        .background(Color.pageBackground)

        let (_, rendered) = try renderAndRecognizeText(of: row, pngOutputEnvName: "BL_ROW_AFTER_PNG")
        XCTAssertTrue(rendered.contains("200"), "Expected 200 remaining when Game cards has 200 left; got: \(rendered)")
        XCTAssertTrue(rendered.contains("Game cards"), "Expected next set label Game cards; got: \(rendered)")
        XCTAssertFalse(rendered.contains("All caught up today"), "Row must not say All caught up today when 200 remain; got: \(rendered)")
    }

    func testNextOpenPrefersPendingDailyBatchAheadOfSecondarySetAndClearsWhenAllFinished() throws {
        let store = DailyLabelingStore14562()
        let dailyPending = UnifiedBatchSummaryOption14562(
            batchId: "label-triage-daily-2026-12-04",
            surface: "label_triage",
            questionKind: "keep_fix_drop",
            title: "Today's Discover Cards",
            shortLabel: "Today's set",
            intro: "Daily set",
            exampleCount: 0,
            totalItems: 19,
            completedCount: 16
        )
        let gameCards = UnifiedBatchSummaryOption14562(
            batchId: "label-game-cards-v1",
            surface: "label_triage",
            questionKind: "keep_fix_drop",
            title: "Game cards",
            shortLabel: "Game cards",
            intro: "Grade Rodeo game cards.",
            exampleCount: 5,
            totalItems: 200,
            completedCount: 0
        )
        store.apply(batchList: UnifiedBatchListResponse14562(
            grader: "helper",
            allowedCategories: nil,
            dailyStreak: 4,
            flaggedResolvedCount: 0,
            flaggedResolvedMessage: nil,
            dailyStatusMessage: nil,
            batches: [gameCards, dailyPending]
        ))

        XCTAssertEqual(store.nextOpenBatch?.batchId, "label-triage-daily-2026-12-04")
        XCTAssertEqual(store.nextOpenRemainingCount, 3)
        XCTAssertNil(store.nextOpenNonDailyLabel)

        let allDoneDaily = UnifiedBatchSummaryOption14562(
            batchId: dailyPending.batchId,
            surface: dailyPending.surface,
            questionKind: dailyPending.questionKind,
            title: dailyPending.title,
            shortLabel: dailyPending.shortLabel,
            intro: dailyPending.intro,
            exampleCount: 0,
            totalItems: 19,
            completedCount: 19
        )
        let allDoneGame = UnifiedBatchSummaryOption14562(
            batchId: gameCards.batchId,
            surface: gameCards.surface,
            questionKind: gameCards.questionKind,
            title: gameCards.title,
            shortLabel: gameCards.shortLabel,
            intro: gameCards.intro,
            exampleCount: 5,
            totalItems: 200,
            completedCount: 200
        )
        store.apply(batchList: UnifiedBatchListResponse14562(
            grader: "helper",
            allowedCategories: nil,
            dailyStreak: 4,
            flaggedResolvedCount: 0,
            flaggedResolvedMessage: nil,
            dailyStatusMessage: nil,
            batches: [allDoneGame, allDoneDaily]
        ))

        XCTAssertEqual(store.nextOpenRemainingCount, 0)
        XCTAssertNil(store.nextOpenNonDailyLabel)

        let caughtUpRow = VStack {
            TodayLabelingRow14562(
                remainingCount: store.nextOpenRemainingCount,
                dailyStreak: store.dailyStreak,
                surfaceStyle: .card,
                nextSetLabel: store.nextOpenNonDailyLabel
            )
            .padding(16)
        }
        .frame(width: 390, height: 120)
        .background(Color.pageBackground)

        let (_, caughtUpText) = try renderAndRecognizeText(of: caughtUpRow)
        XCTAssertTrue(caughtUpText.contains("All caught up today"), "Expected All caught up today when every set is complete; got: \(caughtUpText)")
    }
}
