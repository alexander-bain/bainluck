import XCTest
@testable import Bain_Luck

/// #15378 Fault 2 — iOS search rows render "No recent probability" when an open
/// market has withheld live prices (`no_recent_probability: true`) instead of
/// falling back to a bare title or "N outcomes".
final class SearchNoRecentProbability15378Tests: XCTestCase {

    private func decode(_ json: String) throws -> SearchFuturesMarket {
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        return try decoder.decode(SearchFuturesMarket.self, from: Data(json.utf8))
    }

    func testDecodesNoRecentProbabilityAndPricesWithheld() throws {
        let json = """
        {
          "id": 990001,
          "name": "Harbor Awards Song of the Year",
          "category": "entertainment",
          "llm_sport_category": "entertainment",
          "status": "open",
          "source": "kalshi",
          "resolution_date": null,
          "top_outcomes": [],
          "outcome_count": 10,
          "updated_at": "2026-12-08T12:00:00+00:00",
          "prices_withheld": 4,
          "no_recent_probability": true
        }
        """
        let market = try decode(json)
        XCTAssertEqual(market.pricesWithheld, 4)
        XCTAssertEqual(market.noRecentProbability, true)
        XCTAssertEqual(market.topOutcomes?.isEmpty, true)
    }

    func testDecodesLegacyPayloadWithoutNoRecentProbabilityKeys() throws {
        let json = """
        {
          "id": 990002,
          "name": "Legacy Market",
          "status": "open",
          "source": "kalshi",
          "top_outcomes": [],
          "outcome_count": 5
        }
        """
        let market = try decode(json)
        XCTAssertNil(market.pricesWithheld)
        XCTAssertNil(market.noRecentProbability)
    }

    func testSearchViewRendersNoRecentProbabilityInFamilyAndFlatRows() throws {
        let testFile = URL(fileURLWithPath: #filePath)
        let projectDir = testFile
            .deletingLastPathComponent()
            .deletingLastPathComponent()
        let searchViewURL = projectDir
            .appendingPathComponent("Bain Luck")
            .appendingPathComponent("Views")
            .appendingPathComponent("SearchView.swift")
        let src = try String(contentsOf: searchViewURL, encoding: .utf8)
        let occurrences = src.components(separatedBy: #"market.noRecentProbability == true"#).count - 1
        XCTAssertGreaterThanOrEqual(occurrences, 2)
        XCTAssertTrue(src.contains(#"Text("No recent probability")"#))
    }
}
