import Foundation
import SwiftUI
import XCTest
@testable import Bain_Luck

@MainActor
final class OwnerDiscoverReviewTests: XCTestCase {
    private func card(_ id: Int, _ reason: String = "top") -> [String: Any] {
        ["id": id, "market_id": id, "type": "futures", "in_roundup": false, "item_type": "futures", "rank": id,
         "card_fingerprint": "fixture-\(id)", "selection_reason": reason, "category": "Culture",
         "name": "Will the Cloudberry Fair open early?", "resolution_date": "2030-05-12T00:00:00Z",
         "top_outcomes": [["name": "Yes", "rendered_percent": 58], ["name": "No", "rendered_percent": 42]]]
    }

    private func round(_ items: [[String: Any]]) throws -> OwnerDiscoverRound {
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        let object: [String: Any] = ["items": items, "total": 16, "held_back": 3]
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
        await model.answer(.kill, marketId: 1, owner: false)
        model.skip(marketId: 1, owner: false)
        XCTAssertEqual(model.index, 0)
        DailyLabelingStore14562.shared.reset()
        XCTAssertNil(model.current)
        await model.answer(.love, marketId: 1, owner: true)
        await model.start(owner: true)
        XCTAssertEqual(draws, 1)
    }

    func testSkipIsLocalUndoDeletesOnlyTheLastReceiptAndFinishStartsFresh() async throws {
        let first = try round([card(1), card(12, "edge"), card(29, "random")])
        let next = try round([card(5)])
        var draws = 0
        var saved = [OwnerDiscoverGrade]()
        var deleted = [Int]()
        let model = OwnerDiscoverReview(draw: {
            draws += 1
            return draws == 1 ? first : next
        }, write: { grade in
            saved.append(grade)
            return .init(status: "ok", id: saved.count, label: grade.label, total: 16 + saved.count,
                         heldBack: 3, hidden: grade.label == .kill, inRoundup: false)
        }, remove: { id in
            deleted.append(id)
            return .init(status: "deleted", id: id, label: .kill, total: 17, heldBack: 3, hidden: nil, inRoundup: false)
        })
        await model.start(owner: true)
        await model.answer(.fine, marketId: 1, reason: .stale, owner: true)
        await model.answer(.bad, marketId: 1, reason: .unclear, owner: true)
        await model.answer(.kill, marketId: 1, owner: true)
        XCTAssertEqual(saved.count, 1)
        XCTAssertEqual(saved.first?.reasonTags, ["unclear"])
        XCTAssertEqual(model.answered, 1)
        let encoder = JSONEncoder()
        encoder.keyEncodingStrategy = .convertToSnakeCase
        let payload = try XCTUnwrap(JSONSerialization.jsonObject(with: encoder.encode(XCTUnwrap(saved.first))) as? [String: Any])
        XCTAssertEqual(Set(payload.keys), ["market_id", "rank_seen", "label", "reason_tags", "card_fingerprint"])
        XCTAssertEqual(payload["card_fingerprint"] as? String, "fixture-1")
        model.skip(marketId: 12, owner: true)
        XCTAssertEqual(model.current?.id, 29)
        await model.undo(step: 2, owner: true)
        XCTAssertTrue(deleted.isEmpty)
        await model.answer(.kill, marketId: 12, owner: true)
        XCTAssertEqual(model.hidden, 1)
        XCTAssertEqual(model.notice, "Hidden from everyone")
        await model.undo(step: 2, owner: false)
        await model.undo(step: 2, owner: true)
        await model.undo(step: 2, owner: true)
        XCTAssertEqual(deleted, [2])
        XCTAssertEqual(model.hidden, 0)
        XCTAssertEqual(model.current?.cardFingerprint, "fixture-12")
        XCTAssertEqual(model.counts?.total, 17)
        model.stop()
        XCTAssertNil(model.current)
        XCTAssertEqual(model.answered, 1)
        await model.start(owner: true)
        XCTAssertEqual(model.current?.id, 5)
        XCTAssertEqual(model.index, 0)
        XCTAssertTrue(saved.count == 2 && draws == 2)
    }

    func testBadReasonsAreOptionalAndUseExistingTags() throws {
        let row = try XCTUnwrap(round([card(1)]).items.first)
        XCTAssertEqual(DiscoverBadReason.allCases.map(\.rawValue),
                       ["stale", "wrong_probability", "unclear", "duplicate", "bad_image", "low_stakes"])
        for tag in DiscoverBadReason.allCases {
            XCTAssertEqual(OwnerDiscoverGrade(card: row, label: .bad, reason: tag)?.reasonTags, [tag.rawValue])
        }
        for label: DiscoverVerdict in [.bad, .fine, .love, .kill] {
            XCTAssertEqual(OwnerDiscoverGrade(card: row, label: label, reason: nil)?.reasonTags, [])
        }
    }

    func testRefusalAndUnconfirmedKillNeverAdvanceRetryOrClaimAHide() async throws {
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
                return .init(status: "ok", id: 4, label: .kill, total: 17, heldBack: 3, hidden: false, inRoundup: false)
            })
            await model.start(owner: true)
            await model.answer(.kill, marketId: 1, owner: true)
            await model.answer(.kill, marketId: 1, owner: true)
            XCTAssertEqual(posts, 1)
            XCTAssertEqual(counts, stale ? 0 : 1)
            XCTAssertEqual(model.counts?.total, stale ? 16 : 18)
            XCTAssertNotNil(model.error)
            XCTAssertNil(model.current)
            XCTAssertNil(model.notice)
            XCTAssertEqual(model.answered, 0)
            XCTAssertEqual(model.hidden, 0)
        }
    }

    func testConflictCoversPreviouslyReviewedAndUnavailableStoriesWithoutEchoingServerText() async throws {
        let packet = try round([card(3)])
        for detail in ["This card changed.", "This card is no longer available.", "You already reviewed this story."] {
            let model = OwnerDiscoverReview(draw: { packet }, write: { _ in
                throw APIError.httpError(statusCode: 409, body: detail)
            })
            await model.start(owner: true)
            await model.answer(.love, marketId: 3, owner: true)
            let message = try XCTUnwrap(model.error)
            XCTAssertTrue(message.contains("changed or closed"))
            XCTAssertTrue(message.contains("already reviewed this story"))
            XCTAssertTrue(message.contains("No new answer was saved"))
            XCTAssertEqual(model.answered, 0)
            XCTAssertNil(model.current)
        }
    }

    func testUnconfirmedUndoDoesNotRewindOrAllowAnotherVote() async throws {
        let packet = try round([card(3)])
        let model = OwnerDiscoverReview(draw: { packet }, readCounts: { throw URLError(.notConnectedToInternet) },
            write: { _ in .init(status: "ok", id: 7, label: .fine, total: 17, heldBack: 3, hidden: false, inRoundup: false) },
            remove: { _ in .init(status: "deleted", id: 8, label: .fine, total: 16, heldBack: 3, hidden: nil, inRoundup: false) })
        await model.start(owner: true)
        await model.answer(.fine, marketId: 3, owner: true)
        await model.undo(step: 1, owner: true)
        XCTAssertNotNil(model.error)
        XCTAssertNil(model.current)
        XCTAssertNil(model.counts)
        XCTAssertEqual(model.answered, 1)
    }

    func testRoundupQuestionAndReceiptMustAgree() async throws {
        var item = card(7)
        item["in_roundup"] = true
        let deck = try round([item])
        XCTAssertTrue(deck.items[0].hideQuestion.contains("roundup"))
        for confirmation in [false, true] {
            let model = OwnerDiscoverReview(draw: { deck }, readCounts: { deck.counts }, write: { _ in
                .init(status: "ok", id: 1, label: .kill, total: 17, heldBack: 3, hidden: true, inRoundup: confirmation)
            })
            await model.start(owner: true)
            await model.answer(.kill, marketId: 7, owner: true)
            XCTAssertEqual(model.hidden, confirmation ? 1 : 0)
            if confirmation {
                XCTAssertEqual(model.notice, "Hidden from everyone, with the roundup it sits in.")
            } else {
                XCTAssertNotNil(model.error)
            }
        }
    }

    func testOwnerRoundAt390Points() throws {
        let packet = try round([card(1)])
        try LabelAssignedSetTests.capture("discover-guide") { OwnerDiscoverGuide() }
        try LabelAssignedSetTests.capture("discover-card") {
            OwnerDiscoverCard(card: packet.items[0], position: 1, total: 1, skip: {}) { _, _ in }
        }
        var grouped = card(2)
        grouped["in_roundup"] = true
        let group = try round([grouped])
        try LabelAssignedSetTests.capture("discover-confirm") {
            OwnerDiscoverConfirmation(card: group.items[0], cancel: {}, confirm: {})
        }
        try LabelAssignedSetTests.capture("discover-finish") {
            OwnerDiscoverSummary(empty: false, answered: 3, skipped: 1, hidden: 1, counts: packet.counts)
        }
    }
}
