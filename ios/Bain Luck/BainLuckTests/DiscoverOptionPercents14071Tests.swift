import SwiftUI
import XCTest
@testable import Bain_Luck

/// #14071: a Discover card prints the whole percent that the market's own page prints, for every
/// option it draws, also for one that is not among the three likeliest.
///
/// The markets are made up. `Fixtures/ServerBuilt/discover_option_percents.json` holds each one as
/// the server's own builders send it, on a card and on its page, and
/// `backend/tests/test_native_server_fixture_parity.py` fails when the two drift apart.
@MainActor
final class DiscoverOptionPercents14071Tests: XCTestCase {

    private struct Market: Decodable {
        let `case`: String
        let card: FeedFuturesData
        let page: FuturesMarketDetail
    }

    private struct Fixture: Decodable {
        let markets: [Market]
    }

    private let now = ISO8601DateFormatter().date(from: "2097-06-01T12:00:00Z")!

    private func decode<T: Decodable>(_ type: T.Type, _ data: Data) throws -> T {
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        return try decoder.decode(T.self, from: data)
    }

    private func fixtureData() throws -> Data {
        try Data(contentsOf: URL(fileURLWithPath: #filePath)
            .deletingLastPathComponent()
            .appendingPathComponent("Fixtures/ServerBuilt/discover_option_percents.json"))
    }

    private func served(_ name: String) throws -> Market {
        let markets = try decode(Fixture.self, fixtureData()).markets
        return try XCTUnwrap(markets.first { $0.case == name }, "no made-up market called \(name)")
    }

    /// The same market, with one change to the card before it is decoded.
    private func served(_ name: String, changing change: (inout [String: Any]) -> Void) throws -> FeedFuturesData {
        let root = try XCTUnwrap(JSONSerialization.jsonObject(with: fixtureData()) as? [String: Any])
        let markets = try XCTUnwrap(root["markets"] as? [[String: Any]])
        var card = try XCTUnwrap(markets.first { $0["case"] as? String == name }?["card"] as? [String: Any])
        change(&card)
        return try decode(FeedFuturesData.self, JSONSerialization.data(withJSONObject: card))
    }

    /// What the iPhone's market page prints for each option.
    private func page(_ market: Market) -> [String: String] {
        let rows = FuturesAtlasPresentation11666.build(market: market.page, now: now).body.allRows
        return Dictionary(uniqueKeysWithValues: rows.map { ($0.name, $0.displayValue.primaryLabel) })
    }

    private func ladder(_ data: FeedFuturesData) -> [String] {
        HeatMapCardView(data: data, navigationPath: .constant(NavigationPath()), now: now).drawnPercents
    }

    private func board(_ data: FeedFuturesData) -> [String] {
        DistributionCardView(data: data, navigationPath: .constant(NavigationPath())).drawnPercents
    }

    private func groupedRow(_ data: FeedFuturesData) throws -> [String] {
        let row = DiscoverGroupRows.compactSummary(for: data, now: now)
        return [
            try XCTUnwrap(row.label),
            formatProbability(try XCTUnwrap(row.probability), renderedPercent: row.renderedPercent),
        ]
    }

    // MARK: - The ladder card

    /// A one-winner market shares 100 over all its options, so its percents are not plain
    /// roundings. The card is sent the shares of the lower options on its board rows.
    func testALadderOfFourPrintsItsPagesNumbersInBothOrders() throws {
        try assertLadder("one winner of four, likeliest first", prints: ["43%", "35%", "18%", "4%"])
        try assertLadder("one winner of four, likeliest last", prints: ["8%", "20%", "34%", "38%"])
    }

    /// In the first market two amounts have one price and different shares, 12 and 11. The lower
    /// one keeps its own: it does not take the number of the option it shares a price with.
    func testALadderOfFivePrintsItsPagesNumbersInBothOrders() throws {
        try assertLadder("one winner of five, likeliest first", prints: ["41%", "26%", "12%", "11%", "10%"])
        try assertLadder("one winner of five, likeliest last", prints: ["4%", "7%", "24%", "32%", "33%"])
    }

    /// Nothing is shared here, so the page rounds each price. 56.5% is 57% there, and was 56% on
    /// the card, which rounded with another rule.
    func testALadderWithNoPercentForAnAmountRoundsAsThePageDoes() throws {
        try assertLadder("each amount has its own chance", prints: ["89%", "80%", "66%", "57%", "25%"])
    }

    /// The page of a yes-or-no market gives the spare point of a half to No, so 55.5% is 55%. The
    /// server says so with the three likeliest dates only. June 16 and June 17 are on a half too.
    func testALadderOfDatesPrintsItsPagesNumbers() throws {
        try assertLadder("each date is a market of its own", prints: ["34%", "52%", "55%", "79%", "88%"])
    }

    private func assertLadder(_ name: String, prints expected: [String], line: UInt = #line) throws {
        let market = try served(name)
        let numbers = page(market)
        let rungs = (market.card.discoverCard?.thresholdPoints ?? []).map(\.label)
        XCTAssertEqual(DiscoverGroupRows.fullCardStyle(for: market.card), .heatmap, name, line: line)
        XCTAssertEqual(ladder(market.card), expected, name, line: line)
        XCTAssertEqual(rungs.map { numbers[$0] }, expected.map { $0 }, "the page of: \(name)", line: line)
    }

    // MARK: - The board card

    func testABoardPrintsItsPagesNumbersInBothOrders() throws {
        try assertBoard(
            "one winner of four names",
            draws: ["Avery Stone", "Blake Rivers", "Casey Moor", "Dana Hill"],
            prints: ["44%", "35%", "17%", "4%"]
        )
        // Listed by date. The server sends no percent with these rows, only with the three likeliest.
        try assertBoard(
            "a board of dates, each a market of its own",
            draws: ["June 17, 2097", "June 18, 2097", "June 19, 2097", "Not in June 2097"],
            prints: ["55%", "55%", "79%", "88%"]
        )
    }

    private func assertBoard(
        _ name: String, draws labels: [String], prints expected: [String], line: UInt = #line
    ) throws {
        let market = try served(name)
        let numbers = page(market)
        let listed = DistributionBoardOrder.listedRows(
            market.card.discoverCard?.distributionOutcomes ?? [],
            order: market.card.discoverCard?.distributionOrder
        )
        XCTAssertEqual(DiscoverGroupRows.fullCardStyle(for: market.card), .distribution, name, line: line)
        XCTAssertEqual(listed.map(\.outcome.label), labels, name, line: line)
        XCTAssertEqual(board(market.card), expected, name, line: line)
        XCTAssertEqual(labels.map { numbers[$0] }, expected.map { $0 }, "the page of: \(name)", line: line)
    }

    // MARK: - The row of a closed grouped card

    /// The row names the first date over even, and the last amount over even. Both are the fourth
    /// likeliest of five, so neither came with a percent.
    func testAGroupedRowPrintsItsPagesNumberForALowerOption() throws {
        for (name, expected) in [
            ("each date is a market of its own", ["June 17, 2097", "52%"]),
            ("each amount has its own chance", ["Above 40,000", "57%"]),
        ] {
            let market = try served(name)
            let named = market.card.topOutcomes?.contains { $0.name == expected[0] }
            XCTAssertEqual(named, false, "\(name): the row's option is one of the three likeliest")
            XCTAssertEqual(try groupedRow(market.card), expected, name)
            XCTAssertEqual(page(market)[expected[0]], expected[1], "the page of: \(name)")
        }
    }

    // MARK: - What the server may send later, and the ends of the scale

    /// Today a date below the three likeliest comes without its percent. When the server sends one
    /// on the board's row, this build prints it: no other app release is needed.
    func testAPercentOnABoardRowIsPrintedOnTheLadderTheBoardAndTheGroupedRow() throws {
        func sendingPercents(_ card: inout [String: Any]) {
            var form = card["discover_card"] as! [String: Any]
            form["distribution_outcomes"] = (form["distribution_outcomes"] as! [[String: Any]]).map { row in
                var row = row
                if row["label"] as? String == "June 17, 2097" { row["rendered_percent"] = 51 }
                return row
            }
            card["discover_card"] = form
        }
        let dates = try served("each date is a market of its own", changing: sendingPercents)
        XCTAssertEqual(ladder(dates), ["34%", "51%", "55%", "79%", "88%"])
        XCTAssertEqual(try groupedRow(dates), ["June 17, 2097", "51%"])
        let listed = try served("a board of dates, each a market of its own", changing: sendingPercents)
        XCTAssertEqual(board(listed), ["51%", "55%", "79%", "88%"])
    }

    /// A percent belongs to one option at one price. Three options have one price here: one name is
    /// typed in another way, and one came without a percent. A board row has a price from earlier.
    func testAPercentIsNotTakenFromAnotherOptionOrAnotherPrice() throws {
        let card = try decode(FeedFuturesData.self, Data("""
        {"id": 2, "name": "How many ferries will Ashfern run?", "status": "open", "source": "polymarket",
         "top_outcomes": [{"id": 21, "name": "Above 20", "probability": 0.604, "rendered_percent": 59},
                          {"id": 22, "name": " above 10", "probability": 0.604, "rendered_percent": 58}],
         "discover_card": {"suggested_format": "threshold_heatmap",
          "threshold_points": [{"label": "Above 10", "value": 10, "source": "outcome", "probability": 0.604},
                               {"label": "Above 20", "value": 20, "source": "outcome", "probability": 0.604},
                               {"label": "Above 30", "value": 30, "source": "outcome", "probability": 0.604},
                               {"label": "Above 40", "value": 40, "source": "outcome", "probability": 0.305}],
          "distribution_outcomes": [{"label": "Above 40", "probability": 0.36, "rendered_percent": 36}]}}
        """.utf8))
        XCTAssertEqual(ladder(card), ["58%", "59%", "59%", "31%"])
    }

    /// 30.5% comes without a percent. It goes down to 30 only when a likeliest option on a half came
    /// with the lower number. In a one-winner market that says nothing: each share is its own.
    func testAHalfGoesDownOnlyWhenALikeliestOptionShowsIt() throws {
        for (oneWinner, sent, half) in [(false, 44, "30%"), (false, 45, "31%"), (true, 44, "31%")] {
            let card = try decode(FeedFuturesData.self, Data("""
            {"id": 3, "name": "How many locks will Ashfern open?", "status": "open", "source": "polymarket",
             "mutually_exclusive": \(oneWinner),
             "top_outcomes": [{"id": 31, "name": "Above 10", "probability": 0.445, "rendered_percent": \(sent)}],
             "discover_card": {"suggested_format": "threshold_heatmap",
              "threshold_points": [{"label": "Above 10", "value": 10, "source": "outcome", "probability": 0.445},
                                   {"label": "Above 20", "value": 20, "source": "outcome", "probability": 0.305},
                                   {"label": "Above 30", "value": 30, "source": "outcome", "probability": 0.302}]}}
            """.utf8))
            XCTAssertEqual(ladder(card), ["\(sent)%", half, "30%"], "one winner: \(oneWinner), 44.5% sent as \(sent)")
        }
    }

    /// An open option never reads 0% or 100%, whatever percent came with it.
    func testAnOpenOptionKeepsItsMarksAtBothEnds() throws {
        let card = try decode(FeedFuturesData.self, Data("""
        {"id": 1, "name": "How many bridges will Ashfern open?", "status": "open", "source": "polymarket",
         "top_outcomes": [{"id": 11, "name": "Above 10", "probability": 0.996, "rendered_percent": 100}],
         "discover_card": {"suggested_format": "threshold_heatmap",
          "threshold_points": [{"label": "Above 10", "value": 10, "source": "outcome", "probability": 0.996},
                               {"label": "Above 90", "value": 90, "source": "outcome", "probability": 0.004}],
          "distribution_outcomes": [{"label": "Above 10", "probability": 0.996, "rendered_percent": 100},
                                    {"label": "Above 90", "probability": 0.004, "rendered_percent": 0}]}}
        """.utf8))
        XCTAssertEqual(ladder(card), [">99%", "<1%"])
        XCTAssertEqual(try groupedRow(card), ["Above 10", ">99%"])
    }
}
