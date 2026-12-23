import Foundation
import SwiftUI
import UIKit
import XCTest
@testable import Bain_Luck

/// Scratch only, never merged: a finished ladder, a team search, the Rodeo and a pinned card a
/// reader comes back to. Made-up teams, people and markets.
@MainActor
final class SweepPicISixFixesTests: XCTestCase {
    private func decode<T: Decodable>(_ type: T.Type, _ json: String) throws -> T {
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        return try decoder.decode(type, from: Data(json.utf8))
    }

    // MARK: - A finished ladder

    func testAFinishedLadder() throws {
        let won: [Int: Bool] = [26: true, 29: true, 32: true, 35: true, 38: true, 41: true, 44: true, 47: false, 50: false]
        let served = [38, 26, 29, 35, 41, 32, 44, 47, 50]
        var outcomes: [[String: Any]] = []
        for (index, points) in served.enumerated() {
            let reached = won[points] == true
            outcomes.append([
                "id": index + 1, "name": "Mara Quill, \(points)+ pts", "probability": reached ? 1.0 : 0.0,
                "is_winner": reached, "resolution_source": "api_settlement",
                "observed_at": "2026-12-08T05:00:00Z", "last_updated": "2026-12-08T05:00:00Z",
            ])
        }
        let payload: [String: Any] = [
            "id": 9153661, "name": "Points in the Harbor Cup final", "category": "basketball",
            "llm_sport_category": "basketball", "status": "resolved", "source": "kalshi",
            "mutually_exclusive": false, "outcomes": outcomes,
        ]
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        let market = try decoder.decode(FuturesMarketDetail.self, from: JSONSerialization.data(withJSONObject: payload))
        var points: [[String: Any]] = []
        for (stamp, low, high) in [("2026-12-07T20:00:00Z", 0.71, 0.18), ("2026-12-08T01:00:00Z", 0.88, 0.41), ("2026-12-08T04:30:00Z", 0.99, 0.97)] {
            points.append(["timestamp": stamp, "outcomes": [
                "Mara Quill, 38+ pts": low, "Mara Quill, 41+ pts": (low + high) / 2,
                "Mara Quill, 44+ pts": high, "Mara Quill, 47+ pts": high / 4, "Mara Quill, 50+ pts": high / 9,
                "Mara Quill, 26+ pts": 0.99, "Mara Quill, 29+ pts": 0.98, "Mara Quill, 32+ pts": 0.96, "Mara Quill, 35+ pts": 0.93,
            ]])
        }
        let meta: [[String: Any]] = served.enumerated().map { index, value in
            ["id": index + 1, "name": "Mara Quill, \(value)+ pts", "current_probability": won[value] == true ? 1.0 : 0.0]
        }
        let linePayload: [String: Any] = [
            "market_id": 9153661, "market_name": "Points in the Harbor Cup final", "hours": 168, "top": 10,
            "bucket_seconds": 3600, "coverage_hours": 9.0, "observation_times": 3, "outcomes": meta, "timeline": points,
        ]
        let line = try decoder.decode(ProbabilityTimelineResponse.self, from: JSONSerialization.data(withJSONObject: linePayload))
        let suite = "SweepPicI.\(UUID().uuidString)"
        let defaults = try XCTUnwrap(UserDefaults(suiteName: suite))
        defer { defaults.removePersistentDomain(forName: suite) }
        let pins = PinManager(defaults: defaults, allowLegacyGuestPins: false)
        let view = NavigationStack {
            ScrollView {
                FuturesAtlasPageView11666(
                    market: market,
                    marketId: 9153661,
                    shareMessage: "Share",
                    onShare: {},
                    golfTournamentStart: nil,
                    golfTournamentEnd: nil,
                    chartRefreshToken: 0,
                    representation: .source,
                    preloadedTimeline: line,
                    referenceNow: ISO8601DateFormatter().date(from: "2026-12-08T18:00:00Z")!
                )
            }
            .navigationTitle("Market Details")
            .navigationBarTitleDisplayMode(.inline)
        }
        .environmentObject(pins)
        let shot = SweepShot1223(view, height: 844)
        try shot.save("finished-ladder")
        try SweepShot1223.saveText(shot.spokenStops(), "finished-ladder-spoken")
        shot.close()
    }

    // MARK: - A search that names a team

    func testASearchThatNamesATeam() throws {
        let response = try decode(SearchResponse.self, """
        {
          "query": "Falcons",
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
              "slug": "tavora-falcons", "logo": null, "query_names_team": true }
          ],
          "event_concepts": [],
          "results": [],
          "futures": [
            { "id": 8001, "name": "Tavora Cup Winner", "sport": "basketball_nba", "category": "basketball",
              "status": "open", "top_outcomes": [ { "id": 1, "name": "Tavora Falcons", "probability": 0.44 } ],
              "outcome_count": 6 }
          ],
          "futures_families": []
        }
        """)
        let shot = SweepShot1223(
            SearchView(
                discoveryService: SweepOfflineDiscovery1223(),
                previewSets: [],
                publicSetsService: SweepOfflinePublicSets1223(),
                preloadedResults: response
            )
            .environmentObject(NavigationCoordinator()),
            height: 700
        )
        try shot.save("search-names-a-team")
        try SweepShot1223.saveText(shot.spokenStops(), "search-names-a-team-spoken")
        shot.close()
    }

    // MARK: - The Rodeo

    func testTheRodeo() throws {
        let suite = "SweepPicIRodeo.\(UUID().uuidString)"
        let defaults = try XCTUnwrap(UserDefaults(suiteName: suite))
        defer { defaults.removePersistentDomain(forName: suite) }
        let progress = RodeoProgressStore14973(defaults: defaults, key: "render_prog")
        progress.save(plays: [
            RodeoPlay14919(cardId: "p1", topic: .sports, answer: 62, guess: 55),
            RodeoPlay14919(cardId: "p2", topic: .sports, answer: 38, guess: 44),
            RodeoPlay14919(cardId: "p3", topic: .sports, answer: 71, guess: 64),
            RodeoPlay14919(cardId: "p4", topic: .screenAndMusic, answer: 18, guess: 42),
            RodeoPlay14919(cardId: "p5", topic: .screenAndMusic, answer: 29, guess: 51),
            RodeoPlay14919(cardId: "p6", topic: .screenAndMusic, answer: 52, guess: 50),
        ], best: 4)
        let deck = [
            RodeoCard14919(
                id: "card-1", topic: .screenAndMusic,
                prompt: "A film made in Cedar Valley opens at number one this month.",
                sub: "Based on weekend ticket counts.", answer: 64
            ),
            RodeoCard14919(
                id: "card-2", topic: .spaceAndTech,
                prompt: "The next test flight relights its engine on the first try.",
                sub: "Based on the flight log.", answer: 78
            ),
        ]
        let game = RodeoViewModel14973(
            progressStore: progress,
            seenStore: ShowdownSeenStore14973(defaults: defaults, key: "render_seen"),
            randomSource: { 0.999 },
            initialBank: deck,
            initialGuess: 61,
            initialReadAt: "2026-12-07T12:21:00Z"
        )
        let shot = SweepShot1223(RodeoView14973(vm: game), height: 1280)
        try shot.save("rodeo")
        try SweepShot1223.saveText(shot.spokenStops(), "rodeo-spoken")
        shot.close()
    }

    // MARK: - Coming back to a pinned card

    private final class Moved: @unchecked Sendable {
        private let lock = NSLock()
        private var value = false
        func set() { lock.lock(); value = true; lock.unlock() }
        func get() -> Bool { lock.lock(); defer { lock.unlock() }; return value }
    }

    private func cup(_ chance: Double) throws -> FeedFuturesData {
        let detail = try decode(FuturesMarketDetail.self, """
        {
          "id": 9163271, "name": "Metropolis Cup winner", "status": "open", "outcome_count": 3,
          "outcomes": [
            {"id": 1, "name": "Northside Hawks", "probability": \(chance)},
            {"id": 2, "name": "Harbor Foxes", "probability": \(0.9 - chance)},
            {"id": 3, "name": "River City Owls", "probability": 0.1}
          ]
        }
        """)
        return FeedFuturesData(savedPinDetail: detail)
    }

    func testComingBackToAPinnedCard() async throws {
        UserDefaults.standard.set(true, forKey: SiriProbabilityTipRule12315.dismissedKey)
        defer { UserDefaults.standard.removeObject(forKey: SiriProbabilityTipRule12315.dismissedKey) }
        let suite = "SweepPicIPins.\(UUID().uuidString)"
        let defaults = try XCTUnwrap(UserDefaults(suiteName: suite))
        defer { defaults.removePersistentDomain(forName: suite) }
        let before = try cup(0.42)
        let after = try cup(0.61)
        let emptyDiscover = try decode(FeedResponse.self, #"{"items":[],"total":0,"limit":20,"offset":0,"has_more":false}"#)
        let moved = Moved()
        let pinContent = SavedPinContentViewModel { _ in .market(moved.get() ? after : before) }
        let pins = PinManager(defaults: defaults, allowLegacyGuestPins: false)
        pins.togglePin(type: "future", id: 9163271)
        let landing = MyStuffLandingViewModel295A(
            defaults: defaults,
            singleSubjectHydrator: { _ in MyStuffLandingViewModel295A.HydratedSubjectPack() },
            discoverFetcher: { emptyDiscover },
            coldOpenSettleWindow: 0.05
        )
        let nav = NavigationCoordinator()
        nav.selectedTab = .myStuff
        let tabs = TabView(selection: Binding(get: { nav.selectedTab }, set: { nav.selectedTab = $0 })) {
            MyStuffView(landingVMForTest: landing, pinContentForTest: pinContent)
                .tag(AppTab.myStuff)
                .tabItem { Label("My Stuff", systemImage: "person.fill") }
            Text("Another tab")
                .tag(AppTab.discover)
                .tabItem { Label("Discover", systemImage: "safari") }
        }
        .environment(\.followManager295A, FollowManager295A(defaults: defaults))
        .environmentObject(pins)
        .environmentObject(nav)
        .environmentObject(AuthManager(restoreOnInit: false))
        let shot = SweepShot1223(tabs, height: 700, loops: 4)
        await shot.wait(2)
        try shot.save("pinned-card-1-first-look")
        nav.selectedTab = .discover
        await shot.wait(0.6)
        moved.set()
        nav.selectedTab = .myStuff
        await shot.wait(2)
        try shot.save("pinned-card-2-after-coming-back")
        try SweepShot1223.saveText(shot.spokenStops(), "pinned-card-spoken")
        shot.close()
    }
}

private struct SweepOfflineDiscovery1223: ContainerDiscoveryLoading {
    func load(_ request: ContainerDiscoveryRequest) async throws -> ContainerDiscoveryResponse {
        let dec = JSONDecoder()
        dec.keyDecodingStrategy = .convertFromSnakeCase
        return try dec.decode(ContainerDiscoveryResponse.self, from: Data(#"{"collections":[]}"#.utf8))
    }
}

private struct SweepOfflinePublicSets1223: BrowsePublicSetsLoading {
    func loadPublicSets() async throws -> [BrowsePublicSet402A] { [] }
}
