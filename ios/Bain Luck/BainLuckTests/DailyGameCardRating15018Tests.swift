import Foundation
import SwiftUI
import XCTest
@testable import Bain_Luck

#if os(iOS)
import UIKit
#endif

@MainActor
final class DailyGameCardRating15018Tests: XCTestCase {

    private func makeDefaults() -> (UserDefaults, String) {
        let suiteName = "DailyGameRating15018.\(UUID().uuidString)"
        let defaults = UserDefaults(suiteName: suiteName)!
        defaults.removePersistentDomain(forName: suiteName)
        return (defaults, suiteName)
    }

    func testServerGuessRateAnswerDecodesThroughAPIClientSharedDecoder() async throws {
        let serverJSON = Data(#"{"status":"recorded","day":"2026-12-08","card_id":"c01","target":"card","vote":"up"}"#.utf8)
        let decoded = try await APIClient.shared.decodeWithSharedDecoderForTesting(
            DailyGameCardRatingResponse15018.self,
            from: serverJSON
        )
        XCTAssertEqual(decoded.status, "recorded")
        XCTAssertEqual(decoded.day, "2026-12-08")
        XCTAssertEqual(decoded.cardId, "c01")
        XCTAssertEqual(decoded.target, "card")
        XCTAssertEqual(decoded.vote, "up")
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

        // Failed send leaves thumb unmarked and unlocked and shows "Not saved. Tap again."
        await controller.submitVote(day: "2026-12-07", cardId: "c01", vote: .down)
        XCTAssertEqual(mock.requests.count, 1)
        XCTAssertNil(controller.vote(forDay: "2026-12-07", cardId: "c01"))
        XCTAssertFalse(controller.isLocked(day: "2026-12-07", cardId: "c01"))
        XCTAssertEqual(
            controller.errorMessage(forDay: "2026-12-07", cardId: "c01"),
            DailyGameCopy12619.cardRatingNotSaved
        )

        // Second tap succeeds -> chosen thumb stays marked, both thumbs lock, error clears.
        mock.shouldFail = false
        await controller.submitVote(day: "2026-12-07", cardId: "c01", vote: .up)
        XCTAssertEqual(mock.requests.count, 2)
        XCTAssertEqual(controller.vote(forDay: "2026-12-07", cardId: "c01"), .up)
        XCTAssertTrue(controller.isLocked(day: "2026-12-07", cardId: "c01"))
        XCTAssertNil(controller.errorMessage(forDay: "2026-12-07", cardId: "c01"))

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

        // Failed reason send leaves reason nil and shows "Not saved. Tap again." so choices stay tappable.
        await controller.submitReason(day: "2026-12-07", cardId: "c04", reason: .unknownSubject)
        XCTAssertEqual(mock.requests.count, 2)
        XCTAssertNil(controller.reason(forDay: "2026-12-07", cardId: "c04"))
        XCTAssertEqual(
            controller.errorMessage(forDay: "2026-12-07", cardId: "c04"),
            DailyGameCopy12619.cardRatingNotSaved
        )

        // Retrying succeeds, clears the error, persists, and blocks repeat reason taps.
        mock.failReason = false
        await controller.submitReason(day: "2026-12-07", cardId: "c04", reason: .unknownSubject)
        XCTAssertEqual(mock.requests.count, 3)
        XCTAssertEqual(mock.requests[2].vote, .down)
        XCTAssertEqual(mock.requests[2].reason, .unknownSubject)
        XCTAssertEqual(controller.reason(forDay: "2026-12-07", cardId: "c04"), .unknownSubject)
        XCTAssertNil(controller.errorMessage(forDay: "2026-12-07", cardId: "c04"))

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
            DailyGameCopy12619.cardRatingNotSaved,
        ]
        for s in strings {
            XCTAssertFalse(s.contains("—"), "Long dash found in: \(s)")
        }
        XCTAssertEqual(DailyGameCopy12619.cardRatingPrompt, "Was this a good card?")
        XCTAssertEqual(DailyGameCopy12619.cardRatingUpAccessibilityLabel, "Good card")
        XCTAssertEqual(DailyGameCopy12619.cardRatingDownAccessibilityLabel, "Not a good card")
        XCTAssertEqual(DailyGameCopy12619.cardRatingNotSaved, "Not saved. Tap again.")
        XCTAssertEqual(DailyGameCopy12619.cardRatingReasonTitle(.unknownSubject), "Didn't know the subject")
        XCTAssertEqual(DailyGameCopy12619.cardRatingReasonTitle(.tooHard), "Too hard to guess")
        XCTAssertEqual(DailyGameCopy12619.cardRatingReasonTitle(.confusing), "Confusing")
        XCTAssertEqual(DailyGameCopy12619.cardRatingReasonTitle(.notInteresting), "Not interesting")
    }

    func testOptimisticThumbAndReasonMarkImmediatelyAndRevertWithMessageOnFailure() async {
        struct NetworkFailure: Error {}
        let (defaults, suiteName) = makeDefaults()
        defer { defaults.removePersistentDomain(forName: suiteName) }

        var pendingContinuation: CheckedContinuation<DailyGameCardRatingResponse15018, Error>?
        let controller = DailyGameCardRatingController15018(
            store: DailyGameCardRatingStore15018(defaults: defaults)
        ) { _ in
            try await withCheckedThrowingContinuation { continuation in
                pendingContinuation = continuation
            }
        }

        // Vote fills optimistically before the server responds.
        let voteTask = Task {
            await controller.submitVote(day: "2026-12-08", cardId: "c09", vote: .up)
        }
        await Task.yield()
        XCTAssertEqual(controller.vote(forDay: "2026-12-08", cardId: "c09"), .up)
        XCTAssertTrue(controller.isLocked(day: "2026-12-08", cardId: "c09"))
        XCTAssertNil(controller.errorMessage(forDay: "2026-12-08", cardId: "c09"))

        pendingContinuation?.resume(throwing: NetworkFailure())
        pendingContinuation = nil
        await voteTask.value

        XCTAssertNil(controller.vote(forDay: "2026-12-08", cardId: "c09"))
        XCTAssertFalse(controller.isLocked(day: "2026-12-08", cardId: "c09"))
        XCTAssertEqual(controller.errorMessage(forDay: "2026-12-08", cardId: "c09"), "Not saved. Tap again.")

        // Retrying thumb down clears the error immediately, marks optimistically, and saves on 200.
        let downTask = Task {
            await controller.submitVote(day: "2026-12-08", cardId: "c09", vote: .down)
        }
        await Task.yield()
        XCTAssertEqual(controller.vote(forDay: "2026-12-08", cardId: "c09"), .down)
        XCTAssertNil(controller.errorMessage(forDay: "2026-12-08", cardId: "c09"))
        pendingContinuation?.resume(
            returning: DailyGameCardRatingResponse15018(
                status: "recorded",
                day: "2026-12-08",
                cardId: "c09",
                target: "card",
                vote: "down"
            )
        )
        pendingContinuation = nil
        await downTask.value
        XCTAssertEqual(controller.vote(forDay: "2026-12-08", cardId: "c09"), .down)

        // Reason also marks optimistically while in flight, then reverts + shows "Not saved. Tap again." on failure.
        let reasonTask = Task {
            await controller.submitReason(day: "2026-12-08", cardId: "c09", reason: .confusing)
        }
        await Task.yield()
        XCTAssertEqual(controller.reason(forDay: "2026-12-08", cardId: "c09"), .confusing)
        XCTAssertNil(controller.errorMessage(forDay: "2026-12-08", cardId: "c09"))

        pendingContinuation?.resume(throwing: NetworkFailure())
        pendingContinuation = nil
        await reasonTask.value
        XCTAssertNil(controller.reason(forDay: "2026-12-08", cardId: "c09"))
        XCTAssertEqual(controller.errorMessage(forDay: "2026-12-08", cardId: "c09"), "Not saved. Tap again.")
    }

    func testReasonCannotBeSubmittedWhileVoteIsInFlightAndVoteFailureClearsReason() async {
        struct NetworkFailure: Error {}
        let (defaults, suiteName) = makeDefaults()
        defer { defaults.removePersistentDomain(forName: suiteName) }

        let store = DailyGameCardRatingStore15018(defaults: defaults)
        // Seed a stale stored reason to verify a failing vote clears both memory and stored reason.
        store.saveReason(.tooHard, day: "2026-12-08", cardId: "c10")

        var submitterCallCount = 0
        var pendingContinuation: CheckedContinuation<DailyGameCardRatingResponse15018, Error>?
        let controller = DailyGameCardRatingController15018(store: store) { _ in
            submitterCallCount += 1
            return try await withCheckedThrowingContinuation { continuation in
                pendingContinuation = continuation
            }
        }

        let voteTask = Task {
            await controller.submitVote(day: "2026-12-08", cardId: "c10", vote: .down)
        }
        await Task.yield()

        XCTAssertEqual(controller.vote(forDay: "2026-12-08", cardId: "c10"), .down)
        XCTAssertTrue(controller.isSending(day: "2026-12-08", cardId: "c10"))
        XCTAssertEqual(submitterCallCount, 1)

        // Attempting to send a reason while thumb-down vote POST is still in flight must be ignored.
        await controller.submitReason(day: "2026-12-08", cardId: "c10", reason: .confusing)
        XCTAssertEqual(submitterCallCount, 1, "No reason request may be sent while vote is still in flight")
        XCTAssertFalse(controller.isSendingReason(day: "2026-12-08", cardId: "c10"))

        pendingContinuation?.resume(throwing: NetworkFailure())
        pendingContinuation = nil
        await voteTask.value

        XCTAssertNil(controller.vote(forDay: "2026-12-08", cardId: "c10"))
        XCTAssertNil(controller.reason(forDay: "2026-12-08", cardId: "c10"))
        XCTAssertNil(store.reason(forDay: "2026-12-08", cardId: "c10"))
        XCTAssertEqual(controller.errorMessage(forDay: "2026-12-08", cardId: "c10"), "Not saved. Tap again.")
    }

    func testNoAPIClientSharedDecoderResponseDeclaresUnpairedSnakeCaseCodingKeys() throws {
        let testsFile = URL(fileURLWithPath: #filePath)
        let appRoot = testsFile
            .deletingLastPathComponent()
            .deletingLastPathComponent()
            .appendingPathComponent("Bain Luck")
        let apiClientSource = try String(contentsOf: appRoot.appendingPathComponent("Services/APIClient.swift"), encoding: .utf8)

        // Collect Decodable response types decoded via APIClient's `.convertFromSnakeCase` decoder
        // (`fetch(...)`, `postEncodable(...)`, `delete(...)`, `decoder.decode(...)`).
        var decodedTypes: Set<String> = []
        let lines = apiClientSource.components(separatedBy: .newlines)
        var currentReturnType: String?
        var currentBodyUsesSharedDecoder = false
        let signatureRegex = try NSRegularExpression(pattern: #"func\s+\w+.*->\s*([A-Za-z0-9_\[\]\?]+)"#)
        for line in lines {
            let nsLine = line as NSString
            if let match = signatureRegex.firstMatch(in: line, range: NSRange(location: 0, length: nsLine.length)),
               let range = Range(match.range(at: 1), in: line) {
                if let prev = currentReturnType, currentBodyUsesSharedDecoder {
                    decodedTypes.insert(prev)
                }
                currentReturnType = line[range]
                    .replacingOccurrences(of: "[", with: "")
                    .replacingOccurrences(of: "]", with: "")
                    .replacingOccurrences(of: "?", with: "")
                currentBodyUsesSharedDecoder = false
            } else if currentReturnType != nil {
                if line.contains("try await fetch(")
                    || line.contains("try await postEncodable(")
                    || line.contains("try await delete(")
                    || line.contains("self.decoder.decode(")
                    || line.contains(" decoder.decode(") {
                    currentBodyUsesSharedDecoder = true
                }
            }
        }
        if let prev = currentReturnType, currentBodyUsesSharedDecoder {
            decodedTypes.insert(prev)
        }
        decodedTypes.insert("DailyGameCardRatingResponse15018")

        let enumerator = FileManager.default.enumerator(at: appRoot, includingPropertiesForKeys: nil)
        var offending: [String] = []
        let structRegex = try NSRegularExpression(pattern: #"\b(?:struct|class)\s+([A-Za-z0-9_]+)\b"#)
        let codingKeySnakeRegex = try NSRegularExpression(pattern: #"case\s+([A-Za-z0-9_]+)\s*=\s*"([^"]*_[^"]*)""#)

        while let url = enumerator?.nextObject() as? URL {
            guard url.pathExtension == "swift" else { continue }
            let src = try String(contentsOf: url, encoding: .utf8)
            let nsSrc = src as NSString
            let typeMatches = structRegex.matches(in: src, range: NSRange(location: 0, length: nsSrc.length))
            for (idx, m) in typeMatches.enumerated() {
                guard let nameRange = Range(m.range(at: 1), in: src) else { continue }
                let typeName = String(src[nameRange])
                guard decodedTypes.contains(typeName) else { continue }
                let start = m.range.location
                let end = (idx + 1 < typeMatches.count) ? typeMatches[idx + 1].range.location : nsSrc.length
                let slice = nsSrc.substring(with: NSRange(location: start, length: end - start))
                guard let ckRange = slice.range(of: "enum CodingKeys"),
                      !slice.contains("init(from") else { continue }
                let ckTail = String(slice[ckRange.lowerBound...])
                guard let openBrace = ckTail.firstIndex(of: "{"),
                      let closeBrace = ckTail[openBrace...].firstIndex(of: "}") else { continue }
                let ckBody = String(ckTail[openBrace...closeBrace])
                let nsCk = ckBody as NSString
                for km in codingKeySnakeRegex.matches(in: ckBody, range: NSRange(location: 0, length: nsCk.length)) {
                    let keyCase = nsCk.substring(with: km.range(at: 1))
                    let rawKey = nsCk.substring(with: km.range(at: 2))
                    if !keyCase.hasSuffix("Snake") && keyCase != "rawSettlementNote" {
                        offending.append("\(url.lastPathComponent): \(typeName).CodingKeys.\(keyCase) = \"\(rawKey)\"")
                    }
                }
            }
        }

        XCTAssertTrue(offending.isEmpty, "Unpaired snake_case CodingKeys on .convertFromSnakeCase types: \(offending)")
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

            let rendered = Self.renderPhoneFittingView(
                content,
                width: 390,
                fallbackHeight: v.height,
                style: .light,
                dynamicType: v.dynamicType,
                contentSize: v.uiSize,
                waitingFor: "Was this a good card?"
            )
            let ocr = rendered.strings.joined(separator: " | ")
            let flat = ocr.replacingOccurrences(of: " | ", with: " ")
            XCTAssertTrue(flat.localizedCaseInsensitiveContains("Was this a good card?"), "\(ocr)")
            XCTAssertTrue(flat.localizedCaseInsensitiveContains("Next card"), "\(ocr)")
            let ellipses = try DailyGameAXTreeCall227.drawnEllipsisLines(in: rendered.image)
            XCTAssertTrue(ellipses.isEmpty, "truncated: \(ellipses)")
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

            let rendered = Self.renderPhoneFittingView(
                content,
                width: 390,
                fallbackHeight: v.height,
                style: .light,
                dynamicType: v.dynamicType,
                contentSize: v.uiSize,
                waitingFor: "Thanks."
            )
            let img = rendered.image
            let ocr = rendered.strings.joined(separator: " | ")
            let flat = ocr.replacingOccurrences(of: " | ", with: " ")
            XCTAssertTrue(flat.localizedCaseInsensitiveContains("Didn't know the subject"), "\(v.name): \(ocr)")
            XCTAssertTrue(flat.localizedCaseInsensitiveContains("Too hard to guess"), "\(v.name): \(ocr)")
            XCTAssertTrue(flat.localizedCaseInsensitiveContains("Confusing"), "\(v.name): \(ocr)")
            XCTAssertTrue(flat.localizedCaseInsensitiveContains("Not interesting"), "\(v.name): \(ocr)")
            XCTAssertTrue(flat.localizedCaseInsensitiveContains("Thanks."), "\(v.name): \(ocr)")
            let ellipses = try DailyGameAXTreeCall227.drawnEllipsisLines(in: img)
            XCTAssertTrue(ellipses.isEmpty, "\(v.name) truncated: \(ellipses)")

            if let outDir {
                let url = URL(fileURLWithPath: outDir).appendingPathComponent("\(v.name).png")
                try XCTUnwrap(img.pngData()).write(to: url)
            }
        }
    }

    func testCall248BeforeAndAfterCardRatingRendersAt390ptLightAndAX5() async throws {
        struct NetworkFailure: Error {}
        let (defaults, suiteName) = makeDefaults()
        defer { defaults.removePersistentDomain(forName: suiteName) }

        let beforeController = DailyGameCardRatingController15018(
            store: DailyGameCardRatingStore15018(defaults: defaults)
        ) { req in
            DailyGameCardRatingResponse15018(
                status: "recorded",
                day: req.day,
                cardId: req.cardId,
                target: req.target,
                vote: req.vote.rawValue
            )
        }

        let afterFilledStore = DailyGameCardRatingStore15018(defaults: defaults)
        afterFilledStore.saveVote(.up, day: "2026-12-08", cardId: "c101")
        let afterFilledController = DailyGameCardRatingController15018(
            store: afterFilledStore
        ) { req in
            DailyGameCardRatingResponse15018(
                status: "recorded",
                day: req.day,
                cardId: req.cardId,
                target: req.target,
                vote: req.vote.rawValue
            )
        }

        let failedController = DailyGameCardRatingController15018(
            store: DailyGameCardRatingStore15018(defaults: defaults)
        ) { _ in
            throw NetworkFailure()
        }
        await failedController.submitVote(day: "2026-12-08", cardId: "c102", vote: .up)

        let outDir = ProcessInfo.processInfo.environment["EXPORT_15231_DIR"]
            ?? ProcessInfo.processInfo.environment["TEST_RUNNER_EXPORT_15231_DIR"]
        if let outDir {
            try FileManager.default.createDirectory(atPath: outDir, withIntermediateDirectories: true)
        }

        let states: [(
            name: String,
            controller: DailyGameCardRatingController15018,
            cardId: String,
            expectError: Bool,
            dynamicType: DynamicTypeSize,
            uiSize: UIContentSizeCategory,
            height: CGFloat
        )] = [
            ("15231-before-unfilled-390", beforeController, "c100", false, .large, .large, 160),
            ("15231-after-filled-390", afterFilledController, "c101", false, .large, .large, 160),
            ("15231-after-failed-390", failedController, "c102", true, .large, .large, 200),
            ("15231-after-failed-ax5-390", failedController, "c102", true, .accessibility5, .accessibilityExtraExtraExtraLarge, 320),
        ]

        for s in states {
            let view = VStack(alignment: .leading, spacing: 12) {
                DailyGameCardRatingBar15018(
                    controller: s.controller,
                    day: "2026-12-08",
                    cardId: s.cardId
                )
            }
            .padding(16)
            .background(DS.surface)
            .environment(\.horizontalSizeClass, .compact)
            .environment(\.colorScheme, .light)
            .environment(\.dynamicTypeSize, s.dynamicType)

            let rendered = Self.renderPhoneFittingView(
                view,
                width: 390,
                fallbackHeight: s.height,
                style: .light,
                dynamicType: s.dynamicType,
                contentSize: s.uiSize,
                waitingFor: "Was this a good card?"
            )
            let flat = rendered.strings.joined(separator: " ")
            XCTAssertTrue(flat.localizedCaseInsensitiveContains("Was this a good card?"), "\(s.name): \(flat)")
            if s.expectError {
                XCTAssertTrue(flat.localizedCaseInsensitiveContains("Not saved. Tap again."), "\(s.name): \(flat)")
            } else {
                XCTAssertFalse(flat.localizedCaseInsensitiveContains("Not saved. Tap again."), "\(s.name): \(flat)")
            }
            let ellipses = try DailyGameAXTreeCall227.drawnEllipsisLines(in: rendered.image)
            XCTAssertTrue(ellipses.isEmpty, "\(s.name) truncated: \(ellipses)")

            if let outDir {
                let url = URL(fileURLWithPath: outDir).appendingPathComponent("\(s.name).png")
                try XCTUnwrap(rendered.image.pngData()).write(to: url)
            }
        }
    }

    private static func renderPhoneFittingView<V: View>(
        _ view: V,
        width: CGFloat,
        fallbackHeight: CGFloat,
        style: UIUserInterfaceStyle,
        dynamicType: DynamicTypeSize,
        contentSize: UIContentSizeCategory,
        waitingFor expectedSubstring: String? = nil
    ) -> (image: UIImage, strings: [String]) {
        DailyGameAXTreeCall227.ensureAutomationEnabled()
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
        UIView.performWithoutAnimation {
            window.rootViewController = host
            window.makeKeyAndVisible()
            host.view.setNeedsLayout()
            host.view.layoutIfNeeded()
            CATransaction.flush()
        }
        defer {
            UIView.performWithoutAnimation {
                window.rootViewController = nil
                window.isHidden = true
                CATransaction.flush()
            }
            RunLoop.current.run(until: Date().addingTimeInterval(0.02))
        }

        // Wait deterministically for SwiftUI + UIKit Accessibility to materialize the view tree
        // instead of returning an empty AX snapshot when a loaded runner exceeds 1.0s (#16647 / #15018).
        let minDeadline = Date().addingTimeInterval(0.05)
        let maxDeadline = Date().addingTimeInterval(8.0)
        var strings: [String] = []
        repeat {
            host.view.setNeedsLayout()
            host.view.layoutIfNeeded()
            RunLoop.current.run(until: Date().addingTimeInterval(0.02))
            strings = DailyGameAXTreeCall227.strings(in: host)
            let ready: Bool
            if strings.isEmpty {
                ready = false
            } else if let expectedSubstring {
                ready = strings.joined(separator: " ").localizedCaseInsensitiveContains(expectedSubstring)
            } else {
                ready = true
            }
            if ready && Date() >= minDeadline {
                break
            }
        } while Date() < maxDeadline

        let fmt = UIGraphicsImageRendererFormat()
        fmt.scale = 3.0
        fmt.opaque = true
        let image = UIGraphicsImageRenderer(size: bounds.size, format: fmt).image { ctx in
            host.view.drawHierarchy(in: bounds, afterScreenUpdates: true)
            _ = ctx
        }
        if strings.isEmpty {
            strings = DailyGameAXTreeCall227.strings(in: host)
        }
        return (image, strings)
    }
    #endif
}
