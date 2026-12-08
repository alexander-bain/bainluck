import Foundation
import SwiftUI
import XCTest
@testable import Bain_Luck

#if os(iOS)
import UIKit
import Vision
#endif

@MainActor
final class DailyGameCardRating15018Tests: XCTestCase {

    private func makeDefaults() -> (UserDefaults, String) {
        let suiteName = "DailyGameRating15018.\(UUID().uuidString)"
        let defaults = UserDefaults(suiteName: suiteName)!
        defaults.removePersistentDomain(forName: suiteName)
        return (defaults, suiteName)
    }

    func testRequestEncodesExactGuessRateBodyWithAndWithoutReason() throws {
        let reqUp = DailyGameCardRatingRequest15018(
            day: "2026-12-07",
            cardId: "c01",
            vote: .up
        )
        let encoder = JSONEncoder()
        encoder.keyEncodingStrategy = .convertToSnakeCase
        let objUp = try XCTUnwrap(
            JSONSerialization.jsonObject(with: try encoder.encode(reqUp)) as? [String: Any]
        )
        XCTAssertEqual(Set(objUp.keys), ["day", "card_id", "target", "vote"])
        XCTAssertEqual(objUp["day"] as? String, "2026-12-07")
        XCTAssertEqual(objUp["card_id"] as? String, "c01")
        XCTAssertEqual(objUp["target"] as? String, "card")
        XCTAssertEqual(objUp["vote"] as? String, "up")
        XCTAssertNil(objUp["reason"])

        let reqDown = DailyGameCardRatingRequest15018(
            day: "2026-12-07",
            cardId: "c02",
            vote: .down
        )
        let objDown = try XCTUnwrap(
            JSONSerialization.jsonObject(with: try encoder.encode(reqDown)) as? [String: Any]
        )
        XCTAssertEqual(Set(objDown.keys), ["day", "card_id", "target", "vote"])
        XCTAssertEqual(objDown["card_id"] as? String, "c02")
        XCTAssertEqual(objDown["vote"] as? String, "down")

        for reason in DailyGameCardDownvoteReason15020.allCases {
            let reqReason = DailyGameCardRatingRequest15018(
                day: "2026-12-07",
                cardId: "c03",
                vote: .down,
                reason: reason
            )
            let objReason = try XCTUnwrap(
                JSONSerialization.jsonObject(with: try encoder.encode(reqReason)) as? [String: Any]
            )
            XCTAssertEqual(Set(objReason.keys), ["day", "card_id", "target", "vote", "reason"])
            XCTAssertEqual(objReason["vote"] as? String, "down")
            XCTAssertEqual(objReason["reason"] as? String, reason.rawValue)
        }
    }

    func testVoteLocksChosenThumbAndFailureLeavesThumbUnmarkedForRetry() async {
        struct NetworkFailure: Error {}
        final class MockSubmitter: @unchecked Sendable {
            var requests: [DailyGameCardRatingRequest15018] = []
            var shouldFail = true

            func send(_ req: DailyGameCardRatingRequest15018) throws -> DailyGameCardRatingResponse15018 {
                requests.append(req)
                if shouldFail { throw NetworkFailure() }
                return DailyGameCardRatingResponse15018(
                    status: "recorded",
                    day: req.day,
                    cardId: req.cardId,
                    target: req.target,
                    vote: req.vote.rawValue
                )
            }
        }

        let (defaults, suiteName) = makeDefaults()
        defer { defaults.removePersistentDomain(forName: suiteName) }

        let mock = MockSubmitter()
        let store = DailyGameCardRatingStore15018(defaults: defaults)
        let controller = DailyGameCardRatingController15018(store: store) { req in
            try mock.send(req)
        }

        // Failed send leaves thumb unmarked and unlocked so the player can tap again.
        await controller.submitVote(day: "2026-12-07", cardId: "c01", vote: .down)
        XCTAssertEqual(mock.requests.count, 1)
        XCTAssertNil(controller.vote(forDay: "2026-12-07", cardId: "c01"))
        XCTAssertFalse(controller.isLocked(day: "2026-12-07", cardId: "c01"))

        // Second tap succeeds -> chosen thumb stays marked and both thumbs lock.
        mock.shouldFail = false
        await controller.submitVote(day: "2026-12-07", cardId: "c01", vote: .up)
        XCTAssertEqual(mock.requests.count, 2)
        XCTAssertEqual(controller.vote(forDay: "2026-12-07", cardId: "c01"), .up)
        XCTAssertTrue(controller.isLocked(day: "2026-12-07", cardId: "c01"))

        // Locked card ignores subsequent taps and thumb-up rejects reason submission.
        await controller.submitVote(day: "2026-12-07", cardId: "c01", vote: .down)
        await controller.submitReason(day: "2026-12-07", cardId: "c01", reason: .confusing)
        XCTAssertEqual(mock.requests.count, 2)
        XCTAssertEqual(controller.vote(forDay: "2026-12-07", cardId: "c01"), .up)
        XCTAssertNil(controller.reason(forDay: "2026-12-07", cardId: "c01"))

        // Fresh controller sees the persisted locked vote for the same day/card, and nil for others.
        let reloaded = DailyGameCardRatingController15018(
            store: DailyGameCardRatingStore15018(defaults: defaults)
        )
        XCTAssertEqual(reloaded.vote(forDay: "2026-12-07", cardId: "c01"), .up)
        XCTAssertTrue(reloaded.isLocked(day: "2026-12-07", cardId: "c01"))
        XCTAssertNil(reloaded.vote(forDay: "2026-12-07", cardId: "c02"))
        XCTAssertFalse(reloaded.isLocked(day: "2026-12-07", cardId: "c02"))
    }

    func testDownvoteReasonSendsSecondRequestPersistsAndRetriesOnFailure() async {
        struct NetworkFailure: Error {}
        final class MockSubmitter: @unchecked Sendable {
            var requests: [DailyGameCardRatingRequest15018] = []
            var failReason = true

            func send(_ req: DailyGameCardRatingRequest15018) throws -> DailyGameCardRatingResponse15018 {
                requests.append(req)
                if req.reason != nil && failReason { throw NetworkFailure() }
                return DailyGameCardRatingResponse15018(
                    status: req.reason == nil ? "recorded" : "already_recorded",
                    day: req.day,
                    cardId: req.cardId,
                    target: req.target,
                    vote: req.vote.rawValue
                )
            }
        }

        let (defaults, suiteName) = makeDefaults()
        defer { defaults.removePersistentDomain(forName: suiteName) }

        let mock = MockSubmitter()
        let store = DailyGameCardRatingStore15018(defaults: defaults)
        let controller = DailyGameCardRatingController15018(store: store) { req in
            try mock.send(req)
        }

        // Reason cannot fire before thumb down is recorded.
        await controller.submitReason(day: "2026-12-07", cardId: "c04", reason: .tooHard)
        XCTAssertTrue(mock.requests.isEmpty)

        await controller.submitVote(day: "2026-12-07", cardId: "c04", vote: .down)
        XCTAssertEqual(controller.vote(forDay: "2026-12-07", cardId: "c04"), .down)

        // Failed reason send leaves reason nil so the four choices stay tappable.
        await controller.submitReason(day: "2026-12-07", cardId: "c04", reason: .unknownSubject)
        XCTAssertEqual(mock.requests.count, 2)
        XCTAssertNil(controller.reason(forDay: "2026-12-07", cardId: "c04"))

        // Retrying succeeds, persists, and blocks repeat reason taps.
        mock.failReason = false
        await controller.submitReason(day: "2026-12-07", cardId: "c04", reason: .unknownSubject)
        XCTAssertEqual(mock.requests.count, 3)
        XCTAssertEqual(mock.requests[2].vote, .down)
        XCTAssertEqual(mock.requests[2].reason, .unknownSubject)
        XCTAssertEqual(controller.reason(forDay: "2026-12-07", cardId: "c04"), .unknownSubject)

        await controller.submitReason(day: "2026-12-07", cardId: "c04", reason: .notInteresting)
        XCTAssertEqual(mock.requests.count, 3)

        let reloaded = DailyGameCardRatingController15018(
            store: DailyGameCardRatingStore15018(defaults: defaults)
        )
        XCTAssertEqual(reloaded.vote(forDay: "2026-12-07", cardId: "c04"), .down)
        XCTAssertEqual(reloaded.reason(forDay: "2026-12-07", cardId: "c04"), .unknownSubject)
    }

    func testCopyMatchesDecision691AAndContainsNoLongDash() {
        let strings = [
            DailyGameCopy12619.cardRatingPrompt,
            DailyGameCopy12619.cardRatingUpAccessibilityLabel,
            DailyGameCopy12619.cardRatingDownAccessibilityLabel,
            DailyGameCopy12619.cardRatingReasonUnknownSubject,
            DailyGameCopy12619.cardRatingReasonTooHard,
            DailyGameCopy12619.cardRatingReasonConfusing,
            DailyGameCopy12619.cardRatingReasonNotInteresting,
            DailyGameCopy12619.cardRatingReasonThanks,
        ]
        for s in strings {
            XCTAssertFalse(s.contains("—"), "Long dash found in: \(s)")
        }
        XCTAssertEqual(DailyGameCopy12619.cardRatingPrompt, "Was this a good card?")
        XCTAssertEqual(DailyGameCopy12619.cardRatingUpAccessibilityLabel, "Good card")
        XCTAssertEqual(DailyGameCopy12619.cardRatingDownAccessibilityLabel, "Not a good card")
        XCTAssertEqual(DailyGameCopy12619.cardRatingReasonTitle(.unknownSubject), "Didn't know the subject")
        XCTAssertEqual(DailyGameCopy12619.cardRatingReasonTitle(.tooHard), "Too hard to guess")
        XCTAssertEqual(DailyGameCopy12619.cardRatingReasonTitle(.confusing), "Confusing")
        XCTAssertEqual(DailyGameCopy12619.cardRatingReasonTitle(.notInteresting), "Not interesting")
    }

    #if os(iOS)
    func testCardRatingBarRendersUnmarkedAndLockedStatesAt390ptDefaultAndAX5() async throws {
        let (defaults, suiteName) = makeDefaults()
        defer { defaults.removePersistentDomain(forName: suiteName) }

        let store = DailyGameCardRatingStore15018(defaults: defaults)
        store.saveVote(.up, day: "2026-12-07", cardId: "c02")
        let controller = DailyGameCardRatingController15018(store: store) { req in
            DailyGameCardRatingResponse15018(
                status: "recorded",
                day: req.day,
                cardId: req.cardId,
                target: req.target,
                vote: req.vote.rawValue
            )
        }

        let variants: [(dynamicType: DynamicTypeSize, uiSize: UIContentSizeCategory, height: CGFloat)] = [
            (.large, .large, 520),
            (.accessibility5, .accessibilityExtraExtraExtraLarge, 920),
        ]

        for v in variants {
            let content = ScrollView {
                VStack(alignment: .leading, spacing: 14) {
                    VStack(alignment: .leading, spacing: 12) {
                        Text("You picked 42%")
                            .font(.subheadline.weight(.medium))
                            .foregroundStyle(DS.textSecondaryReadable)
                        Text(DailyGameCopy12619.nextCardButton)
                            .font(.headline)
                            .foregroundStyle(DS.textOnAccent)
                            .frame(maxWidth: .infinity)
                            .padding(.vertical, 13)
                            .background(DS.blueReadable)
                            .clipShape(RoundedRectangle(cornerRadius: 14, style: .continuous))
                        DailyGameCardRatingBar15018(
                            controller: controller,
                            day: "2026-12-07",
                            cardId: "c01"
                        )
                    }
                    .padding(14)
                    .background(DS.cardBg)
                    .clipShape(RoundedRectangle(cornerRadius: 18, style: .continuous))
                    .overlay(
                        RoundedRectangle(cornerRadius: 18, style: .continuous)
                            .stroke(DS.border, lineWidth: 1.5)
                    )

                    DailyGameCardRatingBar15018(
                        controller: controller,
                        day: "2026-12-07",
                        cardId: "c02"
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
            XCTAssertTrue(flat.localizedCaseInsensitiveContains("Was this a good card?"), "\(ocr)")
            XCTAssertTrue(flat.localizedCaseInsensitiveContains("Next card"), "\(ocr)")
            XCTAssertFalse(flat.contains("…") || flat.contains("..."), "truncated: \(ocr)")
        }
    }

    func testDownvoteReasonsAndThanksRenderCleanlyAt390ptDefaultAndAX5() async throws {
        let (defaults, suiteName) = makeDefaults()
        defer { defaults.removePersistentDomain(forName: suiteName) }

        let store = DailyGameCardRatingStore15018(defaults: defaults)
        store.saveVote(.down, day: "2026-12-07", cardId: "c10")
        store.saveVote(.down, day: "2026-12-07", cardId: "c11")
        store.saveReason(.unknownSubject, day: "2026-12-07", cardId: "c11")

        let controller = DailyGameCardRatingController15018(store: store) { req in
            DailyGameCardRatingResponse15018(
                status: "recorded",
                day: req.day,
                cardId: req.cardId,
                target: req.target,
                vote: req.vote.rawValue
            )
        }

        let outDir = ProcessInfo.processInfo.environment["EXPORT_15020_REASONS_DIR"]
        if let outDir {
            try FileManager.default.createDirectory(atPath: outDir, withIntermediateDirectories: true)
        }

        let variants: [(name: String, dynamicType: DynamicTypeSize, uiSize: UIContentSizeCategory, height: CGFloat)] = [
            ("card-rating-reasons-390-light", .large, .large, 640),
            ("card-rating-reasons-390-ax5-light", .accessibility5, .accessibilityExtraExtraExtraLarge, 1250),
        ]

        for v in variants {
            let content = ScrollView {
                VStack(alignment: .leading, spacing: 14) {
                    VStack(alignment: .leading, spacing: 12) {
                        Text(DailyGameCopy12619.nextCardButton)
                            .font(.headline)
                            .foregroundStyle(DS.textOnAccent)
                            .frame(maxWidth: .infinity)
                            .padding(.vertical, 13)
                            .background(DS.blueReadable)
                            .clipShape(RoundedRectangle(cornerRadius: 14, style: .continuous))
                        DailyGameCardRatingBar15018(
                            controller: controller,
                            day: "2026-12-07",
                            cardId: "c10"
                        )
                    }
                    .padding(14)
                    .background(DS.cardBg)
                    .clipShape(RoundedRectangle(cornerRadius: 18, style: .continuous))
                    .overlay(
                        RoundedRectangle(cornerRadius: 18, style: .continuous)
                            .stroke(DS.border, lineWidth: 1.5)
                    )

                    VStack(alignment: .leading, spacing: 12) {
                        Text("After choosing a reason")
                            .font(.caption.weight(.medium))
                            .foregroundStyle(DS.textSecondaryReadable)
                        DailyGameCardRatingBar15018(
                            controller: controller,
                            day: "2026-12-07",
                            cardId: "c11"
                        )
                    }
                    .padding(14)
                    .background(DS.cardBg)
                    .clipShape(RoundedRectangle(cornerRadius: 18, style: .continuous))
                    .overlay(
                        RoundedRectangle(cornerRadius: 18, style: .continuous)
                            .stroke(DS.border, lineWidth: 1.5)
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
            XCTAssertTrue(flat.localizedCaseInsensitiveContains("Didn't know the subject"), "\(v.name): \(ocr)")
            XCTAssertTrue(flat.localizedCaseInsensitiveContains("Too hard to guess"), "\(v.name): \(ocr)")
            XCTAssertTrue(flat.localizedCaseInsensitiveContains("Confusing"), "\(v.name): \(ocr)")
            XCTAssertTrue(flat.localizedCaseInsensitiveContains("Not interesting"), "\(v.name): \(ocr)")
            XCTAssertTrue(flat.localizedCaseInsensitiveContains("Thanks."), "\(v.name): \(ocr)")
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
