import Foundation
import SwiftUI
import XCTest
@testable import Bain_Luck

#if os(iOS)
import UIKit
#endif

/// `840: D` — Ambiguous search result-type disambiguation (`SearchTypeChoices840D`)
/// and catalog title completions (`GET /api/events/search/completions`,
/// `SearchCompletionsLogic840D`).
@MainActor
final class Search840DTests: XCTestCase {
    #if canImport(UIKit)
    override class func setUp() {
        super.setUp()
        DailyGameAXTreeCall227.ensureAutomationEnabled()
    }
    #endif

    #if os(iOS)
    override func setUp() async throws {
        try await super.setUp()
        DailyGameAXTreeCall227.ensureAutomationEnabled()
    }
    #endif

    // MARK: - Part (a): SearchTypeChoices840D pure classification

    func testSingleTypeResultSuppressesBanner() throws {
        let response = try decodeSearchResponse("""
        {
          "query": "Tavora",
          "teams": [
            { "id": 1, "name": "Tavora Falcons", "abbreviation": "TF", "sport_key": "basketball_nba", "slug": "tavora-falcons", "logo": null }
          ],
          "event_concepts": [],
          "results": [],
          "futures": [],
          "futures_families": []
        }
        """)
        let decision = classify(response)
        XCTAssertEqual(decision.mode, .singleType)
        XCTAssertEqual(decision.groups.map(\.kind), [.team])
        XCTAssertEqual(decision.groups.map(\.count), [1])
    }

    func testMultiTypeAmbiguousQueryShowsLabeledChoicesInOrderWithTrueCounts() throws {
        let response = try decodeSearchResponse("""
        {
          "query": "Tavora",
          "collections": [
            {
              "type": "collection",
              "id": 501,
              "name": "Tavora Series",
              "text": "Tavora Series",
              "slug": "tavora-series",
              "state": "published",
              "revision": 3,
              "edition": {
                "kind": "theme_continuing",
                "subject": "tavora"
              },
              "status": "open",
              "window_end": null,
              "game_count": 2,
              "question_count": 4,
              "matched_event_ids": [],
              "destination": {
                "kind": "container",
                "slug": "tavora-series",
                "web": "/collections/tavora-series",
                "api": "/api/containers/tavora-series"
              }
            }
          ],
          "teams": [
            { "id": 1, "name": "Tavora Falcons", "abbreviation": "TF", "sport_key": "basketball_nba", "slug": "tavora-falcons", "logo": null },
            { "id": 2, "name": "Tavora Ghost Unlinked", "abbreviation": "TGU", "sport_key": null, "slug": null, "logo": null }
          ],
          "event_concepts": [
            { "key": "event:entertainment:tavora-gala", "name": "Tavora Gala Nights", "domain": "entertainment", "market_id": 5001 }
          ],
          "results": [
            {
              "id": 9001,
              "sport": "basketball_nba",
              "home_team": "Tavora Falcons",
              "away_team": "Maren Wolves",
              "commence_time": "2026-12-20T01:00:00Z",
              "status": "upcoming"
            }
          ],
          "futures": [
            { "id": 8001, "name": "Tavora Cup Winner", "status": "open", "outcome_count": 4, "top_outcomes": [] },
            { "id": 8002, "name": "Tavora MVP Winner", "status": "open", "outcome_count": 6, "top_outcomes": [] }
          ],
          "futures_families": [
            {
              "family_key": "fam-tavora",
              "label": "Tavora Awards",
              "headline": { "id": 8001, "name": "Tavora Cup Winner", "status": "open", "outcome_count": 4, "top_outcomes": [] },
              "members": []
            }
          ],
          "pagination": { "page": 1, "per_page": 20, "total_results": 14, "total_pages": 1, "has_next": false, "has_prev": false }
        }
        """)

        let decision = classify(response)
        XCTAssertEqual(decision.mode, .labeledChoices)
        // Collections -> Events (concepts) -> Teams (only linked, #16071) -> Games (rendered page count, not total_results) -> Markets (families + flat)
        XCTAssertEqual(decision.groups.map(\.kind), [.collection, .eventConcept, .team, .event, .futures])
        XCTAssertEqual(decision.groups.map(\.label), ["Collections", "Events", "Teams", "Games", "Markets"])
        // #16053: Markets count = 1 family + 1 remaining flat future (8002); Games = 1 rendered row (not total_results 14); Teams = 1 (unlinked dropped)
        XCTAssertEqual(decision.groups.map(\.count), [1, 1, 1, 1, 2])
    }

    func testUnlinkedTeamAlongsideSoleGameDoesNotShowEmptyTeamsChoice16071() throws {
        // #16071: a team missing `slug` is not rendered as a team card in SearchView,
        // so counting it would offer `Teams (1)` that hides the sole working game.
        let response = try decodeSearchResponse("""
        {
          "query": "Kestrel",
          "teams": [
            { "id": 10, "name": "Kestrel Unlinked", "abbreviation": "KU", "sport_key": null, "slug": null, "logo": null }
          ],
          "event_concepts": [],
          "results": [
            {
              "id": 9002,
              "sport": "basketball_nba",
              "home_team": "Kestrel Hawks",
              "away_team": "Maren Wolves",
              "commence_time": "2026-12-20T01:00:00Z",
              "status": "upcoming"
            }
          ],
          "futures": [],
          "futures_families": []
        }
        """)
        let decision = classify(response)
        XCTAssertEqual(decision.mode, .singleType)
        XCTAssertEqual(decision.groups.map(\.kind), [.event])
    }

    func testUniqueExactTitleMatchSuppressesBannerAndIdentifiesWinningSection() throws {
        let response = try decodeSearchResponse("""
        {
          "query": "Tavora Cup Winner",
          "teams": [
            { "id": 1, "name": "Tavora Falcons", "abbreviation": "TF", "sport_key": "basketball_nba", "slug": "tavora-falcons", "logo": null }
          ],
          "event_concepts": [],
          "results": [
            {
              "id": 9003,
              "sport": "basketball_nba",
              "home_team": "Maren Wolves",
              "away_team": "Kestrel Hawks",
              "commence_time": "2026-12-20T01:00:00Z",
              "status": "upcoming"
            }
          ],
          "futures": [
            { "id": 8001, "name": "Tavora Cup Winner", "status": "open", "outcome_count": 4, "top_outcomes": [] }
          ],
          "futures_families": []
        }
        """)
        let decision = classify(response)
        XCTAssertEqual(decision.mode, .exactHit)
        XCTAssertEqual(decision.uniqueExactHit?.kind, .futures)
        XCTAssertEqual(decision.uniqueExactHit?.title, "Tavora Cup Winner")
    }

    // MARK: - #15792: words that name a team put Teams first, as on the website

    func testWordsThatNameATeamPutTeamsFirst15792() throws {
        func drawnOrder(query: String, namesTeam: Bool?) throws -> [SearchTypeChoices840D.Kind] {
            let mark = namesTeam.map { ", \"query_names_team\": \($0)" } ?? ""
            let response = try decodeSearchResponse("""
            {
              "query": "\(query)",
              "collections": [
                {
                  "type": "collection", "id": 501, "name": "Tavora Series", "text": "Tavora Series",
                  "slug": "tavora-series", "state": "published", "revision": 3,
                  "edition": { "kind": "theme_continuing", "subject": "tavora" },
                  "status": "open", "window_end": null, "game_count": 2, "question_count": 4,
                  "matched_event_ids": [],
                  "destination": {
                    "kind": "container", "slug": "tavora-series",
                    "web": "/collections/tavora-series", "api": "/api/containers/tavora-series"
                  }
                }
              ],
              "teams": [
                { "id": 1, "name": "Tavora Falcons", "abbreviation": "TF", "sport_key": "basketball_nba",
                  "slug": "tavora-falcons", "logo": null\(mark) }
              ],
              "event_concepts": [],
              "results": [],
              "futures": [],
              "futures_families": []
            }
            """)
            let decision = classify(response)
            XCTAssertEqual(decision.groups.map(\.kind), [.collection, .team])
            let linkedTeams = (response.teams ?? []).filter { $0.slug != nil }
            return SearchTypeChoices840D.sectionOrder(
                activeFilter: nil,
                exactHit: decision.mode == .exactHit ? decision.uniqueExactHit?.kind : nil,
                namesTeam: linkedTeams.contains { $0.queryNamesTeam == true }
            )
        }

        XCTAssertEqual(try drawnOrder(query: "Falcons", namesTeam: true), [.team, .collection, .eventConcept, .event, .futures])
        let usual: [SearchTypeChoices840D.Kind] = [.collection, .eventConcept, .team, .event, .futures]
        XCTAssertEqual(try drawnOrder(query: "Falcons", namesTeam: nil), usual)
        XCTAssertEqual(try drawnOrder(query: "Falcons", namesTeam: false), usual)
        // The exact title of a collection still leads.
        XCTAssertEqual(try drawnOrder(query: "Tavora Series", namesTeam: true), usual)
    }

    func testAPickedTypeDrawsAloneAndAnExactTitleLeads15792() {
        XCTAssertEqual(
            SearchTypeChoices840D.sectionOrder(activeFilter: .event, exactHit: nil, namesTeam: true), [.event])
        XCTAssertEqual(
            SearchTypeChoices840D.sectionOrder(activeFilter: nil, exactHit: .futures, namesTeam: true),
            [.futures, .collection, .eventConcept, .team, .event])
    }

    /// The Mac arrow keys and the page ask one function for the order, so they cannot disagree.
    func testThePageAndTheArrowKeysShareOneOrder15792() throws {
        let view = URL(fileURLWithPath: #filePath)
            .deletingLastPathComponent().deletingLastPathComponent()
            .appendingPathComponent("Bain Luck/Views/SearchView.swift")
        let source = try String(contentsOf: view, encoding: .utf8)
        let calls = source.components(separatedBy: "SearchTypeChoices840D.sectionOrder(").count - 1
        XCTAssertEqual(calls, 2, "one for the drawn sections, one for the arrow keys")
        let teamRule = "namesTeam: linkedTeams.contains { $0.queryNamesTeam == true }"
        XCTAssertEqual(source.components(separatedBy: teamRule).count - 1, 2)
    }

    func testTiedExactMatchesAcrossTypesStayLabeledChoices() throws {
        let response = try decodeSearchResponse("""
        {
          "query": "Tavora",
          "teams": [
            { "id": 1, "name": "Tavora", "abbreviation": "TV", "sport_key": "basketball_nba", "slug": "tavora", "logo": null }
          ],
          "event_concepts": [],
          "results": [],
          "futures": [
            { "id": 8010, "name": "Tavora", "status": "open", "outcome_count": 2, "top_outcomes": [] }
          ],
          "futures_families": []
        }
        """)
        let decision = classify(response)
        XCTAssertEqual(decision.mode, .labeledChoices)
        XCTAssertNil(decision.uniqueExactHit)
    }

    func testNonLatinSuffixesRemainDistinctUnderNormalization() {
        XCTAssertNotEqual(
            SearchTypeChoices840D.normalizeTitle("서울 1"),
            SearchTypeChoices840D.normalizeTitle("서울 2")
        )
        XCTAssertEqual(SearchTypeChoices840D.normalizeTitle("O'Connor's Team"), "oconnors team")
    }

    func testNumberSearchSuppressesTypeChoicesBanner() throws {
        let response = try decodeSearchResponse("""
        {
          "query": "close races",
          "teams": [
            { "id": 1, "name": "Tavora Falcons", "abbreviation": "TF", "sport_key": "basketball_nba", "slug": "tavora-falcons", "logo": null }
          ],
          "event_concepts": [],
          "results": [],
          "futures": [
            { "id": 8011, "name": "Maren City Winner", "status": "open", "outcome_count": 3, "top_outcomes": [] }
          ],
          "futures_families": [],
          "number_search": { "kind": "close_races", "target_pct": null, "category": null, "pool_limit": 200 }
        }
        """)
        let decision = classify(response)
        XCTAssertEqual(decision.mode, .singleType)
    }

    // MARK: - Part (b): Completions ViewModel, Deduplication, Stale Guard & Error Clear

    func testCompletionsRequireTwoCharsAndClearPriorResultsOnQueryChangeAndError16073() async throws {
        var completionCalls: [String] = []
        let vm = SearchViewModel(
            searchFetch: { _, _ in try self.emptySearchResponse(query: "") },
            trendingFetch: { TrendingSearchesResponse(trending: []) },
            typeaheadFetch: { query in
                try self.decodeTypeaheadResponse("""
                {
                  "query": "\(query)",
                  "suggestions": [
                    {
                      "type": "team",
                      "text": "Tavora Falcons",
                      "abbreviation": "TF",
                      "team_id": 1,
                      "team_slug": "tavora-falcons",
                      "sport_key": "basketball_nba"
                    }
                  ],
                  "did_you_mean": null
                }
                """)
            },
            completionsFetch: { query in
                completionCalls.append(query)
                if query == "fail" {
                    throw URLError(.badServerResponse)
                }
                return SearchCompletionsResponse840D(
                    query: query,
                    completions: [
                        SearchCompletion840D(
                            text: "tavora falcons",
                            type: "team",
                            sportKey: "basketball_nba",
                            teamSlug: "tavora-falcons",
                            eventId: nil,
                            marketId: nil
                        ),
                        SearchCompletion840D(
                            text: "Tavora Cup Winner",
                            type: "futures",
                            sportKey: "basketball_nba",
                            teamSlug: nil,
                            eventId: nil,
                            marketId: 8001
                        ),
                        SearchCompletion840D(
                            text: "Maren Wolves vs Tavora Falcons",
                            type: "event",
                            sportKey: "basketball_nba",
                            teamSlug: nil,
                            eventId: 9001,
                            marketId: nil
                        ),
                    ]
                )
            },
            debounceNanoseconds: 0
        )

        // Single character clears and never calls completions.
        vm.query = "t"
        vm.onQueryChange()
        try await Task.sleep(nanoseconds: 20_000_000)
        XCTAssertTrue(completionCalls.isEmpty)
        XCTAssertTrue(vm.completions.isEmpty)

        // Two+ chars fetches completions and deduplicates against typeahead suggestions.
        vm.query = "ta"
        vm.onQueryChange()
        try await waitUntil { completionCalls == ["ta"] && !vm.completions.isEmpty && !vm.suggestions.isEmpty }
        XCTAssertEqual(completionCalls, ["ta"])
        XCTAssertEqual(
            vm.filteredCompletions.map(\SearchCompletion840D.text),
            ["Tavora Cup Winner", "Maren Wolves vs Tavora Falcons"]
        )

        // #16073: changing to a new failing query clears prior query's completions immediately
        // and leaves them empty on error instead of showing stale matches under a failing query.
        vm.query = "fail"
        vm.onQueryChange()
        XCTAssertTrue(vm.completions.isEmpty, "Prior completions must clear synchronously on query change")
        try await waitUntil { completionCalls == ["ta", "fail"] }
        try await Task.sleep(nanoseconds: 20_000_000)
        XCTAssertEqual(completionCalls, ["ta", "fail"])
        XCTAssertTrue(vm.completions.isEmpty)
    }

    func testStaleCompletionsResponseCannotOverwriteNewerQuery() async throws {
        var startedOld = false
        var finishedOld = false
        let vm = SearchViewModel(
            searchFetch: { _, _ in try self.emptySearchResponse(query: "") },
            trendingFetch: { TrendingSearchesResponse(trending: []) },
            typeaheadFetch: { query in
                TypeaheadResponse(suggestions: [], query: query, didYouMean: nil)
            },
            completionsFetch: { query in
                if query == "old" {
                    startedOld = true
                    try? await Task.sleep(nanoseconds: 120_000_000)
                    finishedOld = true
                    return SearchCompletionsResponse840D(
                        query: "old",
                        completions: [
                            SearchCompletion840D(
                                text: "Stale Old Match",
                                type: "futures",
                                sportKey: nil,
                                teamSlug: nil,
                                eventId: nil,
                                marketId: 1
                            )
                        ]
                    )
                }
                return SearchCompletionsResponse840D(
                    query: query,
                    completions: [
                        SearchCompletion840D(
                            text: "Fresh New Match",
                            type: "futures",
                            sportKey: nil,
                            teamSlug: nil,
                            eventId: nil,
                            marketId: 2
                        )
                    ]
                )
            },
            debounceNanoseconds: 0
        )

        vm.query = "old"
        vm.onQueryChange()
        try await waitUntil { startedOld }

        vm.query = "new"
        vm.onQueryChange()
        try await waitUntil { vm.completions.map(\SearchCompletion840D.text) == ["Fresh New Match"] }
        try await waitUntil { finishedOld }
        try await Task.sleep(nanoseconds: 20_000_000)

        XCTAssertEqual(vm.completions.map(\.text), ["Fresh New Match"])
    }

    func testQueryChangeClearsStaleSuggestionsDidYouMeanAndLateTypeaheadReply() async throws {
        enum QueryChangeTestError: Error { case networkDown }
        var typeaheadCalls: [String] = []
        var startedOldTypeahead = false
        var finishedOldTypeahead = false

        let vm = SearchViewModel(
            searchFetch: { _, _ in try self.emptySearchResponse(query: "") },
            trendingFetch: { TrendingSearchesResponse(trending: []) },
            typeaheadFetch: { query in
                typeaheadCalls.append(query)
                if query == "ta" {
                    return try self.decodeTypeaheadResponse("""
                    {
                      "query": "ta",
                      "suggestions": [
                        {
                          "type": "team",
                          "text": "Tavora Falcons",
                          "abbreviation": "TF",
                          "team_id": 1,
                          "team_slug": "tavora-falcons",
                          "sport_key": "basketball_nba"
                        }
                      ],
                      "did_you_mean": "tavora falcons"
                    }
                    """)
                }
                if query == "zz" {
                    throw QueryChangeTestError.networkDown
                }
                if query == "ol" {
                    startedOldTypeahead = true
                    try? await Task.sleep(nanoseconds: 120_000_000)
                    finishedOldTypeahead = true
                    return try self.decodeTypeaheadResponse("""
                    {
                      "query": "ol",
                      "suggestions": [
                        {
                          "type": "team",
                          "text": "Old Stale Club",
                          "abbreviation": "OSC",
                          "team_id": 7,
                          "team_slug": "old-stale-club",
                          "sport_key": "basketball_nba"
                        }
                      ],
                      "did_you_mean": "old stale"
                    }
                    """)
                }
                return TypeaheadResponse(suggestions: [], query: query, didYouMean: "fresh hint")
            },
            completionsFetch: { query in
                if query == "zz" {
                    throw QueryChangeTestError.networkDown
                }
                return SearchCompletionsResponse840D(
                    query: query,
                    completions: [
                        SearchCompletion840D(
                            text: "Tavora Cup Winner",
                            type: "futures",
                            sportKey: "basketball_nba",
                            teamSlug: nil,
                            eventId: nil,
                            marketId: 8001
                        )
                    ]
                )
            },
            debounceNanoseconds: 0
        )

        vm.query = "ta"
        vm.onQueryChange()
        try await waitUntil { !vm.suggestions.isEmpty && !vm.completions.isEmpty && vm.didYouMean == "tavora falcons" }

        // Change to another two-character prefix whose typeahead and completions both fail:
        // stale team suggestion, completion row, and didYouMean hint must clear immediately and stay clear.
        vm.query = "zz"
        vm.onQueryChange()
        XCTAssertTrue(vm.suggestions.isEmpty)
        XCTAssertNil(vm.didYouMean)
        XCTAssertTrue(vm.completions.isEmpty)
        try await waitUntil { typeaheadCalls.contains("zz") }
        try await Task.sleep(nanoseconds: 25_000_000)
        XCTAssertTrue(vm.suggestions.isEmpty)
        XCTAssertNil(vm.didYouMean)
        XCTAssertTrue(vm.completions.isEmpty)

        // Late typeahead response for an older prefix must not overwrite a newer query's state.
        vm.query = "ol"
        vm.onQueryChange()
        try await waitUntil { startedOldTypeahead }
        vm.query = "nw"
        vm.onQueryChange()
        try await waitUntil { vm.didYouMean == "fresh hint" }
        try await waitUntil { finishedOldTypeahead }
        try await Task.sleep(nanoseconds: 25_000_000)
        XCTAssertTrue(vm.suggestions.isEmpty)
        XCTAssertEqual(vm.didYouMean, "fresh hint")
    }

    func testSelectedResultTypeResetsOnSearchSportFilterChangeAndClear() async throws {
        let multiResponse = try makeAmbiguousSearchResponse(query: "Tavora")
        let vm = SearchViewModel(
            searchFetch: { _, _ in multiResponse },
            trendingFetch: { TrendingSearchesResponse(trending: []) },
            typeaheadFetch: { q in TypeaheadResponse(suggestions: [], query: q, didYouMean: nil) },
            completionsFetch: { q in SearchCompletionsResponse840D(query: q, completions: []) },
            debounceNanoseconds: 0
        )

        vm.query = "Tavora"
        await vm.search()
        vm.selectedResultType = .event
        XCTAssertEqual(vm.selectedResultType, .event)

        vm.onSportFilterChange()
        XCTAssertNil(vm.selectedResultType)

        vm.selectedResultType = .team
        await vm.search()
        XCTAssertNil(vm.selectedResultType)

        vm.selectedResultType = .futures
        vm.clear()
        XCTAssertNil(vm.selectedResultType)
    }

    func testDecodesSearchCompletionsServerPayload() throws {
        let json = """
        {
          "query": "tavo",
          "completions": [
            {
              "text": "Tavora Falcons",
              "type": "team",
              "sport_key": "basketball_nba",
              "team_slug": "tavora-falcons",
              "event_id": null,
              "market_id": null
            },
            {
              "text": "Maren Wolves vs Tavora Falcons",
              "type": "event",
              "sport_key": "basketball_nba",
              "team_slug": null,
              "event_id": 9101,
              "market_id": null
            },
            {
              "text": "Tavora Cup Winner",
              "type": "futures",
              "sport_key": "basketball_nba",
              "team_slug": null,
              "event_id": null,
              "market_id": 8101
            }
          ]
        }
        """
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        let decoded = try decoder.decode(SearchCompletionsResponse840D.self, from: Data(json.utf8))
        XCTAssertEqual(decoded.query, "tavo")
        XCTAssertEqual(decoded.completions.count, 3)
        XCTAssertEqual(decoded.completions[0].teamSlug, "tavora-falcons")
        XCTAssertEqual(decoded.completions[1].eventId, 9101)
        XCTAssertEqual(decoded.completions[2].marketId, 8101)
    }

    // MARK: - Mounted SearchView UI checks (390 pt & AX3, zero clipping)

    func testMountedSearchViewRendersTypeChoicesFilteringExactHitOrderAndCompletions390() throws {
        let navCoordinator = NavigationCoordinator()

        let ambiguous = try makeAmbiguousSearchResponse(query: "Tavora")
        let ambiguousView = SearchView(
            discoveryService: OfflineDiscovery840D(),
            previewSets: [],
            publicSetsService: OfflinePublicSets840D(),
            preloadedResults: ambiguous
        )
        .environmentObject(navCoordinator)
        .environment(\.colorScheme, .light)

        try renderAndCheck(
            ambiguousView,
            fileName: "16071-840d-type-choices-390.png",
            dynamicType: .large,
            height: 980,
            expected: [
                "Multiple result types for \"Tavora\"",
                "Pick a type or scan each labeled group below.",
                "All (3)",
                "Teams (1)",
                "Games (1)",
                "Markets (1)",
                "Tavora Falcons",
                "Wolves",
                "Hawks",
                "Tavora Cup Winner",
            ],
            forbidden: [
                "Games (14)",
                "All (16)",
            ]
        )

        try renderAndCheck(
            ambiguousView,
            fileName: "16071-840d-type-choices-ax3-390.png",
            dynamicType: .accessibility3,
            height: 1550,
            expected: [
                "Multiple result types for \"Tavora\"",
                "All (3)",
                "Teams (1)",
                "Games (1)",
                "Markets (1)",
            ]
        )

        // Filtered by Games (1): hides Teams & Markets while keeping banner & Games visible.
        let filteredGamesView = SearchView(
            discoveryService: OfflineDiscovery840D(),
            previewSets: [],
            publicSetsService: OfflinePublicSets840D(),
            preloadedResults: ambiguous,
            preloadedSelectedResultType: .event
        )
        .environmentObject(navCoordinator)
        .environment(\.colorScheme, .light)

        try renderAndCheck(
            filteredGamesView,
            fileName: nil,
            dynamicType: .large,
            height: 844,
            expected: [
                "Multiple result types for \"Tavora\"",
                "Games (1)",
                "Wolves",
                "Hawks",
            ],
            forbidden: [
                "Tavora Falcons",
                "Tavora Cup Winner",
            ]
        )

        // Exact hit suppresses banner and puts the matching Markets section before Teams.
        let exactHit = try makeAmbiguousSearchResponse(query: "Tavora Cup Winner")
        let exactHitView = SearchView(
            discoveryService: OfflineDiscovery840D(),
            previewSets: [],
            publicSetsService: OfflinePublicSets840D(),
            preloadedResults: exactHit
        )
        .environmentObject(navCoordinator)
        .environment(\.colorScheme, .light)

        let exactStrings = try renderAndCheck(
            exactHitView,
            fileName: nil,
            dynamicType: .large,
            height: 980,
            expected: ["Tavora Cup Winner", "Tavora Falcons"],
            forbidden: ["Multiple result types"]
        )
        let marketIdx = exactStrings.firstIndex(where: { $0.contains("Tavora Cup Winner") }) ?? .max
        let teamIdx = exactStrings.firstIndex(where: { $0.contains("Tavora Falcons") }) ?? .min
        XCTAssertLessThan(marketIdx, teamIdx, "Exact market hit should appear above Teams section")

        // Completions section in SearchView suggestion list.
        let decodedTypeahead = try decodeTypeaheadResponse("""
        {
          "query": "tavo",
          "suggestions": [
            {
              "type": "team",
              "text": "Tavora Falcons",
              "abbreviation": "TF",
              "team_id": 1,
              "team_slug": "tavora-falcons",
              "sport_key": "basketball_nba"
            }
          ],
          "did_you_mean": null
        }
        """)
        let completionsView = SearchView(
            discoveryService: OfflineDiscovery840D(),
            previewSets: [],
            publicSetsService: OfflinePublicSets840D(),
            preloadedQuery: "tavo",
            preloadedSuggestions: decodedTypeahead.suggestions,
            preloadedCompletions: [
                SearchCompletion840D(
                    text: "tavora falcons",
                    type: "team",
                    sportKey: "basketball_nba",
                    teamSlug: "tavora-falcons",
                    eventId: nil,
                    marketId: nil
                ),
                SearchCompletion840D(
                    text: "Tavora Cup Winner",
                    type: "futures",
                    sportKey: "basketball_nba",
                    teamSlug: nil,
                    eventId: nil,
                    marketId: 8001
                ),
                SearchCompletion840D(
                    text: "Maren Wolves vs Tavora Falcons",
                    type: "event",
                    sportKey: "basketball_nba",
                    teamSlug: nil,
                    eventId: 9001,
                    marketId: nil
                ),
            ]
        )
        .environmentObject(navCoordinator)
        .environment(\.colorScheme, .light)

        try renderAndCheck(
            completionsView,
            fileName: "16071-840d-completions-390.png",
            dynamicType: .large,
            height: 844,
            expected: [
                "Tavora Falcons",
                "Completions",
                "Tavora Cup Winner",
                "Maren Wolves vs Tavora Falcons",
                "Market",
                "Game",
            ]
        )
    }

    // MARK: - Helpers

    private func classify(_ response: SearchResponse) -> SearchTypeChoices840D.Decision {
        let linkedTeams = (response.teams ?? []).filter { $0.slug != nil }
        let families = response.futuresFamilies ?? []
        let flatFutures = SearchGrouping.flatFutures(response.futures, families: families)
        let concepts = SearchGrouping.novelConcepts(
            response.eventConcepts ?? [],
            families: families,
            flatFutures: flatFutures
        ).filter { $0.marketId != nil }
        let collections = SearchCollectionRows.entries(in: response)
        return SearchTypeChoices840D.classify(
            query: response.query,
            linkedTeams: linkedTeams,
            events: response.results,
            flatFutures: flatFutures,
            families: families,
            novelConcepts: concepts,
            collections: collections,
            isNumberSearch: response.numberSearch != nil
        )
    }

    private func decodeSearchResponse(_ json: String) throws -> SearchResponse {
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        return try decoder.decode(SearchResponse.self, from: Data(json.utf8))
    }

    private func decodeTypeaheadResponse(_ json: String) throws -> TypeaheadResponse {
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        return try decoder.decode(TypeaheadResponse.self, from: Data(json.utf8))
    }

    private func emptySearchResponse(query: String) throws -> SearchResponse {
        try decodeSearchResponse("""
        {
          "query": "\(query)",
          "teams": [],
          "event_concepts": [],
          "results": [],
          "futures": [],
          "futures_families": []
        }
        """)
    }

    private func makeAmbiguousSearchResponse(query: String) throws -> SearchResponse {
        try decodeSearchResponse("""
        {
          "query": "\(query)",
          "teams": [
            {
              "id": 1,
              "name": "Tavora Falcons",
              "abbreviation": "TF",
              "sport_key": "basketball_nba",
              "slug": "tavora-falcons",
              "logo": null
            }
          ],
          "event_concepts": [],
          "results": [
            {
              "id": 9001,
              "sport": "basketball_nba",
              "home_team": "Kestrel Hawks",
              "away_team": "Maren Wolves",
              "commence_time": "2026-12-20T01:00:00Z",
              "status": "upcoming"
            }
          ],
          "futures": [
            {
              "id": 8001,
              "name": "Tavora Cup Winner",
              "sport": "basketball_nba",
              "category": "basketball",
              "status": "open",
              "top_outcomes": [
                { "id": 1, "name": "Tavora Falcons", "probability": 0.44 }
              ],
              "outcome_count": 6
            }
          ],
          "futures_families": [],
          "pagination": { "page": 1, "per_page": 20, "total_results": 14, "total_pages": 1, "has_next": false, "has_prev": false }
        }
        """)
    }

    private func waitUntil(
        timeoutSeconds: TimeInterval = 3.0,
        _ condition: () -> Bool
    ) async throws {
        let deadline = Date().addingTimeInterval(timeoutSeconds)
        while !condition() {
            if Date() >= deadline {
                return
            }
            try await Task.sleep(nanoseconds: 10_000_000)
        }
    }

    @discardableResult
    private func renderAndCheck<V: View>(
        _ view: V,
        fileName: String?,
        dynamicType: DynamicTypeSize,
        height: CGFloat,
        expected: [String],
        forbidden: [String] = []
    ) throws -> [String] {
        let bounds = CGRect(x: 0, y: 0, width: 390, height: height)
        let suiteName = "Search840DTests.\(UUID().uuidString)"
        let defaults = UserDefaults(suiteName: suiteName) ?? .standard
        let pinManager = PinManager(defaults: defaults, allowLegacyGuestPins: false)
        let wrapped = view
            .environmentObject(pinManager)
            .frame(width: 390, height: height, alignment: .top)
            .background(DS.surface)
            .environment(\.colorScheme, .light)
            .environment(\.horizontalSizeClass, .compact)

        let host = hostForMeasurement(wrapped, at: dynamicType)
        host.safeAreaRegions = []
        host.overrideUserInterfaceStyle = .light
        host.traitOverrides.horizontalSizeClass = .compact

        let scene = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first
        let window = scene.map { UIWindow(windowScene: $0) } ?? UIWindow(frame: bounds)
        window.frame = bounds
        window.overrideUserInterfaceStyle = .light
        window.rootViewController = host
        window.isHidden = false
        window.makeKeyAndVisible()
        defer {
            window.isHidden = true
            window.rootViewController = nil
        }

        host.view.frame = bounds
        for _ in 0..<8 {
            host.view.setNeedsLayout()
            host.view.layoutIfNeeded()
            RunLoop.current.run(until: Date().addingTimeInterval(0.03))
        }

        let fmt = UIGraphicsImageRendererFormat()
        fmt.scale = 2.0
        fmt.opaque = true
        let image = UIGraphicsImageRenderer(size: bounds.size, format: fmt).image { ctx in
            if !host.view.drawHierarchy(in: host.view.bounds, afterScreenUpdates: true) {
                host.view.layer.render(in: ctx.cgContext)
            }
        }

        if let fileName,
           let outRaw = ProcessInfo.processInfo.environment["TEST_RUNNER_EXPORT_840D_DIR"]
            ?? ProcessInfo.processInfo.environment["EXPORT_840D_DIR"],
           !outRaw.isEmpty,
           let png = image.pngData() {
            let dir = URL(fileURLWithPath: outRaw, isDirectory: true)
            try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
            try png.write(to: dir.appendingPathComponent(fileName))
        }

        let ellipsis = try DailyGameAXTreeCall227.drawnEllipsisLines(
            in: image,
            ignoringLinePrefixes: ["Search teams, games, futures", "Q Search teams, games, futures"]
        )
        XCTAssertTrue(ellipsis.isEmpty, "Unexpected truncation ellipses in \(fileName ?? "view"): \(ellipsis)")

        let strings = DailyGameAXTreeCall227.collectScrollAwareStrings(in: host)
        let joined = strings.joined(separator: " ")
        for word in expected {
            XCTAssertTrue(joined.localizedCaseInsensitiveContains(word), "Missing '\(word)' in: \(joined)")
        }
        for bad in forbidden {
            XCTAssertFalse(joined.localizedCaseInsensitiveContains(bad), "Forbidden '\(bad)' appeared in: \(joined)")
        }
        XCTAssertFalse(joined.contains("—"), "Long dash found in: \(joined)")
        return strings
    }
}

private struct OfflineDiscovery840D: ContainerDiscoveryLoading {
    func load(_ request: ContainerDiscoveryRequest) async throws -> ContainerDiscoveryResponse {
        let dec = JSONDecoder()
        dec.keyDecodingStrategy = .convertFromSnakeCase
        return try dec.decode(ContainerDiscoveryResponse.self, from: Data(#"{"collections":[]}"#.utf8))
    }
}

private struct OfflinePublicSets840D: BrowsePublicSetsLoading {
    func loadPublicSets() async throws -> [BrowsePublicSet402A] { [] }
}
