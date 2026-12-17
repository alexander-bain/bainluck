import Foundation
import SwiftUI
import XCTest
@testable import Bain_Luck

@MainActor
final class OwnerDiscoverReviewTests: XCTestCase {
    private func card(_ id: Int, _ reason: String = "top") -> [String: Any] {
        ["id": id, "market_id": id, "type": "futures", "item_type": "futures", "rank": id,
         "card_fingerprint": "fixture-\(id)", "selection_reason": reason, "category": "Culture",
         "name": "Will the Cloudberry Fair open early?", "resolution_date": "2030-05-12T00:00:00Z",
         "top_outcomes": [["name": "Yes", "rendered_percent": 58], ["name": "No", "rendered_percent": 42]]]
    }

    private func round(_ items: [[String: Any]]) throws -> OwnerDiscoverRound {
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        let choices = ["great", "keep", "fix", "dull", "drop"].map {
            ["value": $0, "label": $0.capitalized, "hint": "Sample description"]
        }
        let object: [String: Any] = ["items": items, "choices": choices, "total": 16, "held_back": 3]
        return try decoder.decode(OwnerDiscoverRound.self, from: JSONSerialization.data(withJSONObject: object))
    }

    func testServerOrderAndShortRoundsWithoutPaddingOrMalformedCards() throws {
        let packet = try round([card(2), card(14, "edge"), card(23, "random")])
        XCTAssertTrue(packet.valid)
        XCTAssertEqual(packet.items.map(\.marketId), [2, 14, 23])
        XCTAssertEqual(packet.items.map(\.selectionReason.line), ["In today’s top 10", "The ranker is unsure", "Picked at random"])
        XCTAssertTrue(try round([]).valid)
        let full = (1...20).map { card($0, $0 <= 10 ? "top" : $0 <= 16 ? "edge" : "random") }
        XCTAssertTrue(try round(full).valid)
        XCTAssertFalse(try round(full + [card(21, "random")]).valid)
        XCTAssertFalse(try round([card(1), card(1)]).valid)
        for (reason, excess) in [("top", 11), ("edge", 7), ("random", 5)] {
            XCTAssertFalse(try round((1...excess).map { card($0, reason) }).valid)
        }
        for (field, value) in ["name": "<hidden>", "card_fingerprint": "  ", "market_id": 7,
                               "item_type": "event", "top_outcomes": [["name": "", "rendered_percent": 58]]] as [String: Any] {
            var broken = card(1)
            broken[field] = value
            XCTAssertFalse(try round([broken]).valid)
        }
        XCTAssertThrowsError(try round([card(1, "other")]))
        XCTAssertFalse(OwnerDiscoverCounts(total: 1, heldBack: 2).valid)
    }

    func testUsesServedPercentsOrTheWholeCardFallbackAndNeverInventsZero() throws {
        var sample = card(1)
        XCTAssertEqual(try round([sample]).items[0].rows.map(\.percent), [58, 42])
        sample["top_outcomes"] = [["name": "Yes", "probability": 0.705], ["name": "No", "probability": 0.305]]
        XCTAssertEqual(try round([sample]).items[0].rows.map(\.percent), [70, 30])
        sample["top_outcomes"] = [["name": "Yes", "rendered_percent": 56], ["name": "No"]]
        let rows = try round([sample]).items[0].rows
        XCTAssertEqual(rows.map(\.percent), [56, nil])
        XCTAssertEqual(rows.last?.displayValue, "No number")
    }

    func testNoAutomaticDrawAndNoOtherAccountAccessEvenAfterReset() async throws {
        let packet = try round([card(1)])
        var draws = 0
        let model = OwnerDiscoverReview(draw: { draws += 1; return packet }, readCounts: {
            XCTFail("Counts require the owner")
            return packet.counts
        }, write: { _ in
            XCTFail("Private verdicts require the active owner")
            throw URLError(.badServerResponse)
        })
        await model.start(owner: false)
        await model.refreshCounts(owner: false)
        XCTAssertEqual(draws, 0)
        await model.start(owner: true)
        await model.start(owner: true)
        XCTAssertEqual(draws, 1)
        await model.answer(.drop, marketId: 1, owner: false)
        model.skip(marketId: 1, owner: false)
        XCTAssertEqual(model.index, 0)
        DailyLabelingStore14562.shared.reset()
        XCTAssertNil(model.current)
        await model.answer(.great, marketId: 1, owner: true)
        await model.start(owner: true)
        XCTAssertEqual(draws, 1)
    }

    func testSkipOpenerFinishEarlyAndRestartExcludesItOnlyForThisInbox() async throws {
        let first = try round([card(1), card(2), card(3)])
        var changed = card(1)
        changed["card_fingerprint"] = "updated"
        let again = try round([changed, card(2), card(3)])
        let skips = OwnerDiscoverReview.Skips()
        var draw = first
        let review = OwnerDiscoverReview(skips: skips, draw: { draw }, write: { _ in
            XCTFail("Skip must not post a grade")
            throw URLError(.unsupportedURL)
        })
        await review.start(owner: true)
        review.skip(marketId: 1, owner: true)
        review.stop()
        draw = again
        await review.start(owner: true)
        XCTAssertEqual(review.round?.items.map(\.marketId), [2, 3])
        XCTAssertEqual(review.current?.rank, 2)
        XCTAssertEqual(review.index, 0)
        XCTAssertEqual(review.answered, 0)
        XCTAssertEqual(review.counts, first.counts)

        let reopened = OwnerDiscoverReview(skips: skips, draw: { again })
        await reopened.start(owner: true)
        XCTAssertEqual(reopened.current?.marketId, 2)
        reopened.skip(marketId: 2, owner: true)
        reopened.skip(marketId: 3, owner: true)
        await reopened.start(owner: true)
        XCTAssertEqual(reopened.round?.items.count, 0)
        XCTAssertEqual(reopened.index, 0)
        XCTAssertNil(reopened.error)
        let nextVisit = OwnerDiscoverReview(draw: { first })
        await nextVisit.start(owner: true)
        XCTAssertEqual(nextVisit.current?.marketId, 1)
    }

    func testAllFiveGradesFollowTheServedChoicesAndSkipIsLocal() async throws {
        let first = try round((1...6).map { card($0) })
        var saved = [OwnerDiscoverGrade]()
        let model = OwnerDiscoverReview(draw: { first }, write: { grade in
            saved.append(grade)
            return .init(status: "ok", id: saved.count, label: grade.label, total: 16 + saved.count, heldBack: 3)
        })
        await model.start(owner: true)
        model.skip(marketId: 1, owner: true)
        XCTAssertEqual(saved.count, 0)
        for (i, choice) in first.choices.enumerated() {
            await model.answer(choice.value, marketId: i + 2, owner: true)
            await model.answer(choice.value, marketId: i + 2, owner: true)
        }
        XCTAssertEqual(saved.map(\.label), [.great, .keep, .fix, .dull, .drop])
        XCTAssertEqual(model.answered, 5)
        XCTAssertEqual(model.notice, "Grade saved.")
        let encoder = JSONEncoder()
        encoder.keyEncodingStrategy = .convertToSnakeCase
        let payload = try XCTUnwrap(JSONSerialization.jsonObject(with: encoder.encode(XCTUnwrap(saved.last))) as? [String: Any])
        XCTAssertEqual(Set(payload.keys), ["market_id", "rank_seen", "label", "card_fingerprint"])
        XCTAssertEqual(payload["label"] as? String, "drop")
        XCTAssertNil(model.current)
    }

    func testRefusalAndMismatchedGradeNeverAdvanceOrRetry() async throws {
        let packet = try round([card(1)])
        for stale in [true, false] {
            var posts = 0
            var counts = 0
            let model = OwnerDiscoverReview(draw: { packet }, readCounts: {
                counts += 1
                return .init(total: 18, heldBack: 4)
            }, write: { _ in
                posts += 1
                if stale { throw APIError.httpError(statusCode: 409, body: nil) }
                return .init(status: "ok", id: 4, label: .keep, total: 17, heldBack: 3)
            })
            await model.start(owner: true)
            await model.answer(.drop, marketId: 1, owner: true)
            await model.answer(.drop, marketId: 1, owner: true)
            XCTAssertEqual(posts, 1)
            XCTAssertEqual(counts, stale ? 0 : 1)
            XCTAssertEqual(model.counts?.total, stale ? 16 : 18)
            XCTAssertNotNil(model.error)
            XCTAssertNil(model.current)
            XCTAssertNil(model.notice)
            XCTAssertEqual(model.answered, 0)
        }
    }

    func testConflictCoversPreviouslyReviewedAndUnavailableStoriesWithoutEchoingServerText() async throws {
        let packet = try round([card(3)])
        for detail in ["This card changed.", "This card is no longer available.", "You already reviewed this story."] {
            let model = OwnerDiscoverReview(draw: { packet }, write: { _ in
                throw APIError.httpError(statusCode: 409, body: detail)
            })
            await model.start(owner: true)
            await model.answer(.great, marketId: 3, owner: true)
            let message = try XCTUnwrap(model.error)
            XCTAssertTrue(message.contains("changed or closed"))
            XCTAssertTrue(message.contains("already reviewed this story"))
            XCTAssertTrue(message.contains("No new answer was saved"))
            XCTAssertEqual(model.answered, 0)
            XCTAssertNil(model.current)
        }
    }

    func testDuplicateOrMissingChoicesCannotBeOffered() throws {
        let valid = try round([card(1)])
        let duplicate = Array(valid.choices.dropLast()) + [valid.choices[0]]
        for choices in [duplicate, Array(valid.choices.dropLast())] {
            XCTAssertFalse(OwnerDiscoverRound(items: valid.items, choices: choices, total: 1, heldBack: 0).valid)
        }
    }

    func testOwnerRoundAt390Points() throws {
        let packet = try round([card(1)])
        try LabelAssignedSetTests.capture("discover-guide") { OwnerDiscoverGuide() }
        try LabelAssignedSetTests.capture("discover-card") {
            OwnerDiscoverCard(card: packet.items[0], position: 1, total: 1, choices: packet.choices, skip: {}) { _ in }
        }
        try LabelAssignedSetTests.capture("discover-finish") {
            OwnerDiscoverSummary(empty: false, answered: 3, skipped: 1, counts: packet.counts)
        }
    }
}
