import XCTest
@testable import Bain_Luck

/// #15292 — a next-team market's page links the second market for the same player,
/// in the website's words. Both directions: the line's words when the reply names a
/// second board, and no board at all when it names none.
@MainActor
final class RelatedNextTeamBoard15292Tests: XCTestCase {

    private func market(_ extra: String) throws -> FuturesMarketDetail {
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        return try decoder.decode(FuturesMarketDetail.self, from: Data("""
        {"id": 888001, "name": "Jo Fairwater's Next Team", "market_type": "field", "status": "open",
         "outcomes": [{"id": 1, "name": "Harbor Lanterns", "probability": 0.55}]\(extra)}
        """.utf8))
    }

    func testTheLineSaysWhenTheSecondBoardCloses() throws {
        let board = try XCTUnwrap(
            market(#", "related_board": {"id": 888002, "closes": "2020-07-31T00:00:00+00:00"}"#).relatedBoard)
        XCTAssertEqual(board.id, 888002)
        XCTAssertEqual(FuturesDetailView.relatedBoardLine15292(board),
                       "Related: a second board for this player, closing Jul 31, 2020.")
    }

    func testABoardWithNoClosingDateMakesNoDateUp() throws {
        let board = try XCTUnwrap(market(#", "related_board": {"id": 888002, "closes": null}"#).relatedBoard)
        XCTAssertEqual(FuturesDetailView.relatedBoardLine15292(board), "Related: a second board for this player.")
    }

    func testAMarketWithNoSecondBoardHasNone() throws {
        XCTAssertNil(try market("").relatedBoard)
    }
}
