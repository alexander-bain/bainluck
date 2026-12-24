import XCTest
@testable import Bain_Luck

final class EmptyStates14708Tests: XCTestCase {

    private func decodeHub(_ json: String) throws -> TournamentHubResponse {
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        return try decoder.decode(TournamentHubResponse.self, from: Data(json.utf8))
    }

    private func searchViewSource() throws -> String {
        let url = URL(fileURLWithPath: #filePath)
            .deletingLastPathComponent()
            .deletingLastPathComponent()
            .appendingPathComponent("Bain Luck/Views/SearchView.swift")
        return try String(contentsOf: url, encoding: .utf8)
    }

    // MARK: - Row 1: Search no results offers taps onward

    func testSearchZeroResultsProvidesClearFilterAndQuickSearchActions() throws {
        let source = try searchViewSource()
        let emptyCase = try XCTUnwrap(source.range(of: "case .empty:"))
        let nextMarker = try XCTUnwrap(
            source.range(of: "// MARK: - Tournament Row", range: emptyCase.upperBound..<source.endIndex)
        )
        let emptySection = String(source[emptyCase.lowerBound..<nextMarker.lowerBound])

        XCTAssertTrue(emptySection.contains("Clear sport filter"), "Zero-result view must offer a filter reset button when filtered")
        XCTAssertTrue(emptySection.contains("Try searching for"), "Zero-result view must offer tappable search suggestions")
        XCTAssertTrue(emptySection.contains("ForEach(quickSearches)"), "Zero-result view must expose quickSearches taps onward")
    }

    // MARK: - Row 2: Discover end card makes no cadence timing promise

    func testDiscoverEndCardMatchesWebsiteCopyWithoutTimingPromise() {
        let withRefresh = NativeFeedEndCard.bodyCopy(hasRefreshAction: true)
        XCTAssertEqual(withRefresh, "That is every market in your feed right now.")
        XCTAssertFalse(withRefresh.contains("couple of hours"))

        let withoutRefresh = NativeFeedEndCard.bodyCopy(hasRefreshAction: false)
        XCTAssertEqual(withoutRefresh, "That is every market in your feed right now — pull to refresh.")
        XCTAssertFalse(withoutRefresh.contains("couple of hours"))
    }

    // MARK: - Row 3: Tournament hub separates nothing yet, could not be shown, and it is over

    func testTournamentHubSeparatesNothingYetCouldNotBeShownAndItIsOver() throws {
        // 1. Nothing yet (open tournament, zero finished matches)
        let nothingYetJSON = """
        {
          "slug": "us-open",
          "title": "US Open",
          "slate": {"matches": []},
          "results": {"matches": []},
          "boards": [],
          "bracket": {},
          "props": []
        }
        """
        let nothingYet = TournamentHubPresentation(response: try decodeHub(nothingYetJSON))
        XCTAssertEqual(nothingYet.resultsEmptyNote, "No completed matches yet.")
        XCTAssertEqual(
            nothingYet.propsEmptyNote,
            "No markets on this tournament yet. They appear here as they open."
        )

        // 2. Could not be shown (matches returned by feed, none could be drawn because players lacked 2 sides/winner)
        let unrenderableMatchesJSON = """
        {
          "slug": "us-open",
          "title": "US Open",
          "slate": {"matches": []},
          "results": {
            "matches": [
              {
                "matchup_key": "m1",
                "draw_label": "Men's Singles",
                "round": "R1",
                "players": [{"entity_key": "p1", "display_name": "Solo Entry"}],
                "winner_entity_key": null,
                "score": null,
                "completion": "final",
                "completed_at": "2026-09-01T12:00:00Z"
              }
            ]
          },
          "boards": [],
          "bracket": {},
          "props": []
        }
        """
        let couldNotBeShown = TournamentHubPresentation(response: try decodeHub(unrenderableMatchesJSON))
        XCTAssertTrue(couldNotBeShown.results.isEmpty)
        XCTAssertEqual(
            couldNotBeShown.resultsEmptyNote,
            "We have results for this tournament but can't show them right now."
        )
        XCTAssertNotEqual(couldNotBeShown.resultsEmptyNote, "No completed matches yet.")

        // 3. It is over (decided championship board, no results/props -> must never promise "yet" or "as they open")
        let finishedTournamentJSON = """
        {
          "slug": "us-open",
          "title": "US Open",
          "slate": {"matches": []},
          "results": {"matches": []},
          "boards": [
            {
              "draw": "mens-singles",
              "label": "Men's Singles",
              "decided": {
                "winner_entity_key": "jannik-sinner"
              },
              "rows": []
            }
          ],
          "bracket": {},
          "props": []
        }
        """
        let finished = TournamentHubPresentation(response: try decodeHub(finishedTournamentJSON))
        XCTAssertEqual(finished.resultsEmptyNote, "No completed matches were recorded for this tournament.")
        XCTAssertEqual(finished.propsEmptyNote, "No markets were opened for this tournament.")
        XCTAssertFalse(finished.resultsEmptyNote?.localizedCaseInsensitiveContains("yet") ?? true)
        XCTAssertFalse(finished.propsEmptyNote?.localizedCaseInsensitiveContains("open them") ?? true)

        for note in [
            nothingYet.resultsEmptyNote,
            nothingYet.propsEmptyNote,
            couldNotBeShown.resultsEmptyNote,
            couldNotBeShown.propsEmptyNote,
            finished.resultsEmptyNote,
            finished.propsEmptyNote,
        ].compactMap({ $0 }) {
            XCTAssertFalse(note.localizedCaseInsensitiveContains("curated"), "Disallowed word 'curated' in: \(note)")
            XCTAssertFalse(note.localizedCaseInsensitiveContains("feed"), "Disallowed word 'feed' in: \(note)")
            XCTAssertFalse(note.localizedCaseInsensitiveContains("kalshi"), "Disallowed venue 'kalshi' in: \(note)")
            XCTAssertFalse(note.localizedCaseInsensitiveContains("polymarket"), "Disallowed venue 'polymarket' in: \(note)")
        }
    }
}
