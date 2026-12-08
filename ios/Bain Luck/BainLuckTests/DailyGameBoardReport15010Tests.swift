import Foundation
import SwiftUI
import XCTest
@testable import Bain_Luck

#if os(iOS)
import UIKit
import Vision
#endif

@MainActor
final class DailyGameBoardReport15010Tests: XCTestCase {

    private func makeDefaults() -> (UserDefaults, String) {
        let suiteName = "DailyGameReport15010.\(UUID().uuidString)"
        let defaults = UserDefaults(suiteName: suiteName)!
        defaults.removePersistentDomain(forName: suiteName)
        return (defaults, suiteName)
    }

    func testReportableRowSkipsOwnRowPureLuckAndInvalidIds() {
        XCTAssertTrue(DailyGameBoardReportPayload15010.isReportableRow(isCurrentPlayer: false, entryId: 202, nickname: "Rowdy"))
        XCTAssertFalse(DailyGameBoardReportPayload15010.isReportableRow(isCurrentPlayer: true, entryId: 101, nickname: "Alex"))
        XCTAssertFalse(DailyGameBoardReportPayload15010.isReportableRow(isCurrentPlayer: false, entryId: 99, nickname: "Pure Luck"))
        XCTAssertFalse(DailyGameBoardReportPayload15010.isReportableRow(isCurrentPlayer: false, entryId: 0, nickname: "Rowdy"))
    }

    func testSubmissionPayloadsForPublicAndGroupBoardsOmitReporterAnswers() throws {
        let pub = DailyGameBoardReportPayload15010.makeSubmission(
            day: "2026-12-07",
            board: .publicBoard,
            entryId: 202
        )
        XCTAssertNil(pub.screenshotBase64)
        XCTAssertFalse(pub.notifyOnFix)
        XCTAssertEqual(pub.description, "Reported board name")
        XCTAssertEqual(pub.appState?["kind"], "guess_board_name_report")
        XCTAssertEqual(pub.appState?["surface"], "ios")
        XCTAssertEqual(pub.appState?["day"], "2026-12-07")
        XCTAssertEqual(pub.appState?["board"], "public")
        XCTAssertEqual(pub.appState?["entry_id"], "202")
        XCTAssertNil(pub.appState?["group_code"])

        let grp = DailyGameBoardReportPayload15010.makeSubmission(
            day: "2026-12-07",
            board: .group,
            entryId: 303,
            groupCode: "grp15010ab"
        )
        XCTAssertEqual(grp.description, "Reported board name")
        XCTAssertEqual(grp.appState?["board"], "group")
        XCTAssertEqual(grp.appState?["group_code"], "grp15010ab")
        XCTAssertEqual(grp.appState?["entry_id"], "303")

        // Verify JSON encoding uses snake_case fields without any answers/guesses keys.
        let encoder = JSONEncoder()
        encoder.keyEncodingStrategy = .convertToSnakeCase
        let raw = String(decoding: try encoder.encode(grp), as: UTF8.self)
        XCTAssertFalse(raw.contains("answers"))
        XCTAssertFalse(raw.contains("guesses"))
        XCTAssertFalse(raw.contains("step_times"))
    }

    func testTwoTapConfirmationPersistsPerDayAndFailedSendAllowsRetry() async {
        struct SendFailure: Error {}
        final class MockSubmitter: @unchecked Sendable {
            var sentPayloads: [BugReportSubmission] = []
            var shouldFail = true
            func send(_ submission: BugReportSubmission) throws -> BugReportResponse {
                sentPayloads.append(submission)
                if shouldFail { throw SendFailure() }
                return BugReportResponse(status: "ok", id: 901)
            }
        }
        let (defaults, suiteName) = makeDefaults()
        defer { defaults.removePersistentDomain(forName: suiteName) }

        let mock = MockSubmitter()
        let store = DailyGameBoardReportedStore15010(defaults: defaults)
        let controller = DailyGameBoardReportController15010(store: store) { submission in
            try mock.send(submission)
        }

        XCTAssertEqual(controller.state(for: 202, day: "2026-12-07"), .idle)

        controller.beginConfirm(entryId: 202, day: "2026-12-07")
        XCTAssertEqual(controller.state(for: 202, day: "2026-12-07"), .confirming)

        controller.cancelConfirm(entryId: 202)
        XCTAssertEqual(controller.state(for: 202, day: "2026-12-07"), .idle)

        controller.beginConfirm(entryId: 202, day: "2026-12-07")
        await controller.submitReport(
            day: "2026-12-07",
            board: .group,
            groupCode: "grp15010ab",
            entryId: 202
        )
        XCTAssertEqual(mock.sentPayloads.count, 1)
        XCTAssertEqual(
            controller.state(for: 202, day: "2026-12-07"),
            .failed(DailyGameCopy12619.boardReportError)
        )

        // Retrying succeeds and persists across a fresh controller on the same day.
        mock.shouldFail = false
        await controller.submitReport(
            day: "2026-12-07",
            board: .group,
            groupCode: "grp15010ab",
            entryId: 202
        )
        XCTAssertEqual(mock.sentPayloads.count, 2)
        XCTAssertEqual(controller.state(for: 202, day: "2026-12-07"), .reported)

        let reloaded = DailyGameBoardReportController15010(store: DailyGameBoardReportedStore15010(defaults: defaults))
        XCTAssertEqual(reloaded.state(for: 202, day: "2026-12-07"), .reported)
        XCTAssertEqual(reloaded.state(for: 202, day: "2026-12-08"), .idle)
    }

    func testCopyContainsNoLongDash() {
        XCTAssertEqual(DailyGameCopy12619.boardReportError, "Could not send that report right now.")
        XCTAssertFalse(DailyGameCopy12619.boardReportError.contains(DailyGameCopy12619.boardReportRetry))
        let strings = [
            DailyGameCopy12619.boardReportButton,
            DailyGameCopy12619.boardReportConfirmPrompt,
            DailyGameCopy12619.boardReportConfirmAction,
            DailyGameCopy12619.boardReportCancel,
            DailyGameCopy12619.boardReportSending,
            DailyGameCopy12619.boardReportConfirmed,
            DailyGameCopy12619.boardReportError,
            DailyGameCopy12619.boardReportRetry,
        ]
        for s in strings {
            XCTAssertFalse(s.contains("—"), "Long dash found in: \(s)")
        }
    }

    #if os(iOS)
    func testGroupAndPublicBoardsRenderReportStatesCleanlyAt390ptDefaultAndAX5() async throws {
        let (defaults, suiteName) = makeDefaults()
        defer { defaults.removePersistentDomain(forName: suiteName) }

        struct Boom: Error {}
        let store = DailyGameBoardReportedStore15010(defaults: defaults)
        _ = store.markReported(day: "2026-12-07", entryId: 103)

        let controller = DailyGameBoardReportController15010(store: store) { _ in
            throw Boom()
        }
        // Trigger failed state for entry 104, and confirming state for entry 102.
        await controller.submitReport(day: "2026-12-07", board: .publicBoard, groupCode: nil, entryId: 104)
        controller.beginConfirm(entryId: 102, day: "2026-12-07")

        let sam = DailyGameGroupBoardEntry12619(entryId: 101, nickname: "Sam", points: 150, totalTimeSeconds: 82)
        let quinn = DailyGameGroupBoardEntry12619(entryId: 102, nickname: "Quinn", points: 135, totalTimeSeconds: 95)
        let morgan = DailyGameGroupBoardEntry12619(entryId: 103, nickname: "Morgan", points: 120, totalTimeSeconds: 105)
        let groupBoard = DailyGameGroupBoardResponse12619(
            day: "2026-12-07",
            editionCode: "ED-TEST",
            groupCode: "grp15010ab",
            entries: [sam, quinn, morgan]
        )
        let groupVM = DailyGameGroupBoardViewModel12619(loader: { _, _ in groupBoard }, submitter: { _, _ in groupBoard })
        await groupVM.load(groupCode: "grp15010ab", day: "2026-12-07")

        let pubEntries = [
            DailyGamePublicBoardEntry12619(entryId: 101, rank: 1, nickname: "Sam", points: 150),
            DailyGamePublicBoardEntry12619(entryId: 104, rank: 2, nickname: "Taylor", points: 140),
            DailyGamePublicBoardEntry12619(entryId: 105, rank: 3, nickname: "Jordan", points: 125),
        ]
        let pubBoard = DailyGamePublicBoardResponse12619(
            day: "2026-12-07",
            editionCode: "ED-TEST",
            totalCount: 12,
            page: 1,
            pageSize: 20,
            totalPages: 1,
            entries: pubEntries,
            me: pubEntries[0]
        )
        let pubVM = DailyGamePublicBoardViewModel12619(loader: { _, _, _, _ in pubBoard })
        await pubVM.load(day: "2026-12-07", page: 1, entryId: 101)

        let outDir = ProcessInfo.processInfo.environment["EXPORT_15010_REPORT_DIR"]
        if let outDir {
            try FileManager.default.createDirectory(atPath: outDir, withIntermediateDirectories: true)
        }

        let variants: [(name: String, dynamicType: DynamicTypeSize, uiSize: UIContentSizeCategory, height: CGFloat)] = [
            ("board-report-390-light", .large, .large, 860),
            ("board-report-390-ax5-light", .accessibility5, .accessibilityExtraExtraExtraLarge, 1800),
        ]

        for v in variants {
            let content = ScrollView {
                VStack(alignment: .leading, spacing: 14) {
                    DailyGameGroupBoardCard12619(
                        vm: groupVM,
                        groupCode: "grp15010ab",
                        day: "2026-12-07",
                        currentPlayerNickname: "Sam",
                        reportController: controller
                    )
                    DailyGamePublicBoardCard12619(
                        vm: pubVM,
                        currentPlayerEntryId: 101,
                        onPageChange: { _ in },
                        onRetry: {},
                        reportController: controller
                    )
                }
                .padding(16)
            }
            .background(DS.surface)
            .environment(\.horizontalSizeClass, .compact)
            .environment(\.colorScheme, .light)
            .environment(\.dynamicTypeSize, v.dynamicType)

            let img = Self.renderPhoneFittingView(
                content,
                width: 390,
                fallbackHeight: v.height,
                style: .light,
                dynamicType: v.dynamicType,
                contentSize: v.uiSize
            )
            let ocr = try Self.recognizeText(in: XCTUnwrap(img.cgImage))
            let flat = ocr.replacingOccurrences(of: " | ", with: " ")
            XCTAssertTrue(flat.localizedCaseInsensitiveContains("Report this name?"), "\(v.name): \(ocr)")
            XCTAssertTrue(flat.localizedCaseInsensitiveContains("Report name"), "\(v.name): \(ocr)")
            XCTAssertTrue(flat.localizedCaseInsensitiveContains("Reported. Thank you."), "\(v.name): \(ocr)")
            XCTAssertTrue(flat.localizedCaseInsensitiveContains("Try again"), "\(v.name): \(ocr)")
            XCTAssertTrue(flat.localizedCaseInsensitiveContains("Report"), "\(v.name): \(ocr)")
            XCTAssertFalse(flat.contains("…") || flat.contains("..."), "\(v.name) truncated: \(ocr)")

            if let outDir {
                let url = URL(fileURLWithPath: outDir).appendingPathComponent("\(v.name).png")
                try XCTUnwrap(img.pngData()).write(to: url)
            }
        }
    }

    private static func renderPhoneFittingView<V: View>(
        _ view: V,
        width: CGFloat,
        fallbackHeight: CGFloat,
        style: UIUserInterfaceStyle,
        dynamicType: DynamicTypeSize,
        contentSize: UIContentSizeCategory
    ) -> UIImage {
        let host = hostForMeasurement(view, at: dynamicType)
        host.safeAreaRegions = []
        host.overrideUserInterfaceStyle = style
        host.traitOverrides.horizontalSizeClass = .compact
        host.traitOverrides.preferredContentSizeCategory = contentSize

        let targetSize = host.sizeThatFits(in: CGSize(width: width, height: .greatestFiniteMagnitude))
        let resolvedHeight = max(fallbackHeight, ceil(targetSize.height))
        let bounds = CGRect(x: 0, y: 0, width: width, height: resolvedHeight)
        host.view.frame = bounds

        let window: UIWindow
        if let scene = UIApplication.shared.connectedScenes.compactMap({ $0 as? UIWindowScene }).first {
            window = UIWindow(windowScene: scene)
        } else {
            window = UIWindow(frame: bounds)
        }
        window.frame = bounds
        window.overrideUserInterfaceStyle = style
        window.rootViewController = host
        window.isHidden = false
        defer {
            window.isHidden = true
            window.rootViewController = nil
        }

        let deadline = Date().addingTimeInterval(0.25)
        repeat {
            host.view.setNeedsLayout()
            host.view.layoutIfNeeded()
            RunLoop.current.run(until: Date().addingTimeInterval(0.015))
        } while Date() < deadline

        let fmt = UIGraphicsImageRendererFormat()
        fmt.scale = 3.0
        fmt.opaque = true
        return UIGraphicsImageRenderer(size: bounds.size, format: fmt).image { ctx in
            host.view.drawHierarchy(in: bounds, afterScreenUpdates: true)
            _ = ctx
        }
    }

    private static func recognizeText(in cgImage: CGImage) throws -> String {
        let request = VNRecognizeTextRequest()
        request.recognitionLevel = .accurate
        request.usesLanguageCorrection = false
        let handler = VNImageRequestHandler(cgImage: cgImage, options: [:])
        try handler.perform([request])
        let strings = (request.results ?? []).compactMap { $0.topCandidates(1).first?.string }
        return strings.joined(separator: " | ")
    }
    #endif
}
