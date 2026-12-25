import SwiftUI
import UIKit
import XCTest
@testable import Bain_Luck

// Throwaway, never merged. What iOS does to a pull on each page, and how tall a pinned game's card is.

private func save1225(_ name: String, _ text: String) {
    guard let dir = ProcessInfo.processInfo.environment["PROBE_1225_DIR"], !dir.isEmpty else { return }
    try? FileManager.default.createDirectory(atPath: dir, withIntermediateDirectories: true)
    try? text.write(toFile: dir + "/" + name, atomically: true, encoding: .utf8)
}

/// The app's own client, answered in the test. The app keeps its tests off the live site by failing every
/// request to it in `ProductionNetworkBlockerURLProtocol15087`; here that same class hands the request to this one.
private nonisolated final class Wire1225: @unchecked Sendable {
    static let shared = Wire1225()
    private struct Held {
        let wire: URLProtocol
        let path: String
        let loop: RunLoop
        let body: String?
    }
    private let lock = NSLock()
    private var answers: [String: String] = [:]
    private var holding = false
    private var held: [ObjectIdentifier: Held] = [:]
    private var answered: [String] = []
    private var lines: [String] = []
    private var begun = Date()

    func open(_ next: [String: String]) {
        lock.lock()
        answers = next
        holding = false
        held = [:]
        answered = []
        lines = []
        begun = Date()
        lock.unlock()
    }

    func hold() {
        lock.lock()
        holding = true
        lines = []
        begun = Date()
        lock.unlock()
    }

    func note(_ text: String) {
        lock.lock()
        lines.append(String(format: "%.2fs ", Date().timeIntervalSince(begun)) + text)
        lock.unlock()
    }

    func report() -> [String] {
        lock.lock()
        defer { lock.unlock() }
        return lines
    }

    func answeredPaths() -> [String] {
        lock.lock()
        defer { lock.unlock() }
        return answered
    }

    func start(_ wire: URLProtocol) {
        let path = wire.request.url?.path ?? ""
        lock.lock()
        let body = answers[path]
        let holds = holding
        if holds {
            held[ObjectIdentifier(wire)] = Held(wire: wire, path: path, loop: RunLoop.current, body: body)
        } else {
            answered.append(path + (body == nil ? " (404)" : ""))
        }
        lock.unlock()
        if holds {
            note("asked " + path)
        } else {
            Wire1225.reply(wire, body)
        }
    }

    func stop(_ wire: URLProtocol) {
        lock.lock()
        let gone = held.removeValue(forKey: ObjectIdentifier(wire))
        lock.unlock()
        if let gone { note("CALLED OFF " + gone.path) }
    }

    func release() {
        lock.lock()
        let all = Array(held.values)
        held = [:]
        holding = false
        lock.unlock()
        for one in all {
            one.loop.perform { Wire1225.reply(one.wire, one.body) }
            CFRunLoopWakeUp(one.loop.getCFRunLoop())
        }
    }

    static func reply(_ wire: URLProtocol, _ body: String?) {
        guard let client = wire.client, let url = wire.request.url,
              let response = HTTPURLResponse(url: url, statusCode: body == nil ? 404 : 200, httpVersion: "HTTP/1.1",
                                             headerFields: ["Content-Type": "application/json"]) else { return }
        client.urlProtocol(wire, didReceive: response, cacheStoragePolicy: .notAllowed)
        client.urlProtocol(wire, didLoad: Data((body ?? "{}").utf8))
        client.urlProtocolDidFinishLoading(wire)
    }
}

private extension URLProtocol {
    @objc nonisolated func wire1225StartLoading() { Wire1225.shared.start(self) }
    @objc nonisolated func wire1225StopLoading() { Wire1225.shared.stop(self) }
}

@MainActor
final class ZZPullProbe1225Tests: XCTestCase {
    private var swapped: [(Method, IMP)] = []

    override func setUp() async throws {
        try await super.setUp()
        let blocker: AnyClass = ProductionNetworkBlockerURLProtocol15087.self
        let pairs: [(Selector, Selector)] = [
            (#selector(URLProtocol.startLoading), #selector(URLProtocol.wire1225StartLoading)),
            (#selector(URLProtocol.stopLoading), #selector(URLProtocol.wire1225StopLoading)),
        ]
        for (theirs, mine) in pairs {
            let a = try XCTUnwrap(class_getInstanceMethod(blocker, theirs))
            let b = try XCTUnwrap(class_getInstanceMethod(URLProtocol.self, mine))
            swapped.append((a, method_setImplementation(a, method_getImplementation(b))))
        }
    }

    override func tearDown() async throws {
        for (method, old) in swapped.reversed() { _ = method_setImplementation(method, old) }
        swapped = []
        await APIClient.shared.setFeedCacheIdentity(userId: nil)
        try await super.tearDown()
    }

    private func control(under view: UIView) -> UIRefreshControl? {
        if let found = (view as? UIScrollView)?.refreshControl { return found }
        for child in view.subviews {
            if let found = control(under: child) { return found }
        }
        return nil
    }

    private func picture(_ window: UIWindow, _ name: String) {
        guard let dir = ProcessInfo.processInfo.environment["PROBE_1225_DIR"], !dir.isEmpty else { return }
        let format = UIGraphicsImageRendererFormat()
        format.scale = 1
        let image = UIGraphicsImageRenderer(size: window.bounds.size, format: format).image { _ in
            _ = window.drawHierarchy(in: window.bounds, afterScreenUpdates: true)
        }
        try? image.pngData()?.write(to: URL(fileURLWithPath: dir + "/" + name))
    }

    /// Opens a page, lets its first load answer, pulls it, and leaves the pull's request open.
    private func pull<Page: View>(_ name: String, _ answers: [String: String], stack: Bool = true, @ViewBuilder page: () -> Page) async throws {
        let wire = Wire1225.shared
        wire.open(answers)
        await APIClient.shared.setFeedCacheIdentity(userId: "probe-" + UUID().uuidString)
        let suite = "probe1225." + UUID().uuidString
        let defaults = try XCTUnwrap(UserDefaults(suiteName: suite))
        let content = page()
        let root = Group {
            if stack { NavigationStack { content } } else { content }
        }
        .environment(\.followManager295A, FollowManager295A(defaults: defaults))
        .environmentObject(PinManager(defaults: defaults, allowLegacyGuestPins: false))
        .environmentObject(NavigationCoordinator())
        .environmentObject(AuthManager(restoreOnInit: false))
        let host = hostForMeasurement(root, at: .large)
        let bounds = CGRect(x: 0, y: 0, width: 390, height: 844)
        let scene = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first
        let window: UIWindow = scene.map { UIWindow(windowScene: $0) } ?? UIWindow(frame: bounds)
        window.frame = bounds
        window.overrideUserInterfaceStyle = .light
        window.rootViewController = host
        window.isHidden = false
        defer {
            window.isHidden = true
            window.rootViewController = nil
        }

        func wait(_ seconds: Double) async {
            let until = Date().addingTimeInterval(seconds)
            while Date() < until {
                try? await Task.sleep(for: .milliseconds(40))
                window.layoutIfNeeded()
            }
        }

        for _ in 0..<60 where control(under: window) == nil { await wait(0.1) }
        await wait(1.2)
        var out = ["PAGE " + name, "first load answered: " + wire.answeredPaths().joined(separator: ", ")]
        picture(window, "pull-\(name)-1-open.png")
        guard let refresh = control(under: window) else {
            out.append("NO PULL ON THIS PAGE")
            save1225("pull-\(name).txt", out.joined(separator: "\n"))
            return
        }

        // More than the saved copy's lifetime later, the same reader pulls.
        await APIClient.shared.setFeedCacheIdentity(userId: "probe-" + UUID().uuidString)
        wire.hold()
        refresh.sendActions(for: .valueChanged)
        wire.note("pulled")
        await wait(2.5)
        wire.note("still on the page; pull control on screen: \(control(under: window) != nil)")
        out += wire.report()
        picture(window, "pull-\(name)-2-pulled.png")
        wire.release()
        await wait(1.0)
        picture(window, "pull-\(name)-3-after.png")
        save1225("pull-\(name).txt", out.joined(separator: "\n"))
    }

    private let game = """
    {"id": 9163273, "sport": "basketball_nba", "sport_name": "NBA", "status": "live",
     "home_team": "Harbor Herons", "away_team": "Ridge Foxes",
     "commence_time": "2026-12-25T13:00:00Z", "home_score": 60, "away_score": 58,
     "current_odds": {"home_probability": 0.6, "away_probability": 0.4}}
    """
    private let market = """
    {"id": 9163271, "name": "Metropolis Cup winner", "status": "open", "outcome_count": 3,
     "outcomes": [{"id": 1, "name": "Northside Hawks", "probability": 0.42},
                  {"id": 2, "name": "Harbor Foxes", "probability": 0.2},
                  {"id": 3, "name": "River City Owls", "probability": 0.1}]}
    """

    func testWeather() async throws {
        try await pull("weather", [
            "/api/weather/featured": #"[{"q":"Will it snow in Riverton on Friday?","prob":40,"src":"Kalshi","tag":"snow","closes":"Fri"}]"#,
            "/api/weather/cities": "[]",
        ]) { WeatherView() }
    }

    func testEconomics() async throws {
        try await pull("economics", ["/api/economics": #"{"total_markets":3,"themes":{}}"#]) { EconomicsView() }
    }

    func testPolitics() async throws {
        try await pull("politics", [
            "/api/politics": #"{"total_markets":3,"themes":{},"by_source":{"kalshi":1,"polymarket":2}}"#,
        ]) { PoliticsView() }
    }

    func testEntertainment() async throws {
        try await pull("entertainment", [
            "/api/entertainment": #"{"total_markets":3,"themes":{},"by_source":{"kalshi":1,"polymarket":2}}"#,
        ]) { EntertainmentView() }
    }

    func testGolf() async throws {
        try await pull("golf", [
            "/api/golf": #"{"tournaments":[{"name":"Riverton Open","slug":"riverton-open","tour":"pga","golfers":[]}],"biggest_movers":[]}"#,
        ]) { GolfCategoryView() }
    }

    func testGolfTournament() async throws {
        try await pull("golf-tournament", [
            "/api/golf/tournaments/riverton-open": #"{"tournament":{"name":"Riverton Open","slug":"riverton-open","tour":"pga","golfers":[]},"golfers":[{"name":"Marek Rowan","probability":0.2},{"name":"Theo Lindqvist","probability":0.1}],"markets":[]}"#,
        ]) { GolfTournamentView(slug: "riverton-open", displayName: "Riverton Open") }
    }

    func testTournamentHub() async throws {
        try await pull("tournament-hub", [
            "/api/tournaments/riverton-cup": #"{"slug":"riverton-cup","title":"Riverton Cup"}"#,
        ]) { TournamentHubView(slug: "riverton-cup", displayName: "Riverton Cup") }
    }

    func testConcept() async throws {
        let key = "event:mma:riverton-fight-night"
        let body = #"{"event":{"key":"event:mma:riverton-fight-night","domain":"mma","name":"Riverton Fight Night","status":"upcoming"},"children":[]}"#
        let path = ConceptKey(key)?.apiPath ?? ""
        try await pull("concept", [path: body, path.removingPercentEncoding ?? path: body]) {
            ConceptCardView(key: key, displayName: "Riverton Fight Night")
        }
    }

    func testCollection() async throws {
        let body = String(decoding: try ContainerHubFixture.responseData("representative_nfl_week"), as: UTF8.self)
        try await pull("collection", ["/api/containers/nfl-2026-week-5": body]) {
            ContainerHubView(slug: "nfl-2026-week-5", displayName: "Week 5")
        }
    }

    func testPredictionStats() async throws {
        try await pull("prediction-stats", [
            "/api/predictions/detailed-stats": #"{"total":4,"correct":3,"accuracy":0.75,"current_streak":2,"best_streak":2,"by_category":{},"badges":[]}"#,
        ]) { PredictionStatsView() }
    }

    func testGame() async throws {
        try await pull("game", ["/api/events/9163273": game]) { EventDetailView(eventId: 9163273) }
    }

    func testMarket() async throws {
        try await pull("market", ["/api/futures/9163271": market]) { FuturesDetailView(marketId: 9163271) }
    }

    func testAllMarkets() async throws {
        try await pull("all-markets", [
            "/api/futures/faceted": #"{"total":1,"page":1,"per_page":20,"filters":[],"markets":[{"id":9163271,"name":"Metropolis Cup winner"}],"facets":{}}"#,
        ]) { FuturesListView() }
    }

    func testLeagueGrid() async throws {
        let grid = """
        {"league": "riverton", "name": "Riverton League", "season": "2026",
         "columns": [{"key": "championship", "label": "Title", "order": 1}],
         "teams": [{"name": "Harbor Herons", "short_name": "HAR", "team_id": 1, "record": "2-0", "conference": "East", "division": "East",
                    "cells": {"championship": {"merged_probability": 0.4, "state": "live"}}}],
         "movers": [], "team_count": 1, "last_updated": null}
        """
        try await pull("league-grid", [
            "/api/playoffs/riverton": grid,
            "/api/leagues/riverton": #"{"sport_key":"riverton","total_markets":0,"sections":{}}"#,
        ]) { LeagueGridView(slug: "riverton", preloadedViewModel: LeagueGridViewModel(slug: "riverton", useSharedCache: false)) }
    }

    func testSportCategory() async throws {
        let league: String = "{\"sport_key\":\"basketball_nba\",\"total_markets\":1,\"sections\":{},\"upcoming_games\":[\(game)],\"recent_results\":[]}"
        try await pull("sport-category", [
            "/api/feed": #"{"items":[],"total":0,"limit":20,"offset":0,"has_more":false}"#,
            "/api/leagues/basketball_nba": league,
        ]) { SportCategoryView(categoryKey: "basketball_nba", categoryName: "NBA") }
    }

    func testSearchResults() async throws {
        let body: String = "{\"query\":\"herons\",\"results\":[\(game)],\"futures\":[]}"
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        let results = try decoder.decode(SearchResponse.self, from: Data(body.utf8))
        try await pull("search-results", ["/api/events/search": body], stack: false) { SearchView(preloadedResults: results) }
    }

    func testSearchBeforeTyping() async throws {
        try await pull("search-before-typing", [:], stack: false) { SearchView() }
    }

    func testSportsTab() async throws {
        let feed: String = "{\"items\":[{\"type\":\"event\",\"score\":1,\"data\":\(game)}],\"total\":1,\"limit\":20,\"offset\":0,\"has_more\":false}"
        try await pull("sports-tab", ["/api/feed": feed], stack: false) { FeedView() }
    }
}

private nonisolated final class HeightBox1225: @unchecked Sendable {
    var heights: [String: CGFloat] = [:]
}

private struct Measured1225<Content: View>: View {
    let key: String
    let box: HeightBox1225
    @ViewBuilder let content: () -> Content

    var body: some View {
        content()
            .fixedSize(horizontal: false, vertical: true)
            .background(
                GeometryReader { geo in
                    Color.clear
                        .onAppear { box.heights[key] = geo.size.height }
                        .onChange(of: geo.size.height) { _, tall in box.heights[key] = tall }
                }
            )
    }
}

@MainActor
final class ZZPinnedHeights1225Tests: XCTestCase {
    private struct Case {
        let name: String
        let json: String
    }

    private func body(_ sport: String, _ league: String, _ away: String, _ home: String, _ rest: String) -> String {
        """
        {"id": 9163273, "sport": "\(sport)", "sport_name": "\(league)", "away_team": "\(away)", "home_team": "\(home)", \(rest)}
        """
    }

    private var cases: [Case] {
        let two: String = #""home_probability": 0.62, "away_probability": 0.38, "home_rendered_percent": 62, "away_rendered_percent": 38"#
        let three: String = #""home_probability": 0.51, "away_probability": 0.23, "draw_probability": 0.26, "home_rendered_percent": 51, "away_rendered_percent": 23, "draw_rendered_percent": 26"#
        let mark: String = #""source_mark": {"state": "blend", "sources": [{"key": "kalshi", "name": "Kalshi", "probability": 0.62}, {"key": "polymarket", "name": "Polymarket", "probability": 0.62}]}"#
        func states(_ odds: String, score: (Int, Int)) -> [(String, String)] {
            let when: String = #""commence_time": "2026-12-25T20:00:00Z""#
            let now: String = "\"current_odds\": {\(odds)}"
            let before: String = "\"prematch_odds\": {\(odds)}"
            let points: String = "\"home_score\": \(score.0), \"away_score\": \(score.1)"
            let clock: String = #""espn": {"period": "Q3", "game_clock": "4:15"}"#
            func status(_ word: String) -> String { "\"status\": \"\(word)\"" }
            let parts: [(String, [String])] = [
                ("coming", [status("scheduled"), when, now, mark]),
                ("coming-no-odds", [status("scheduled"), when]),
                ("coming-tbd", [status("scheduled"), #""start_is_tbd": true"#, when, now, mark]),
                ("live", [status("live"), when, points, clock, now, mark]),
                ("finished", [status("completed"), when, points, before, mark]),
                ("postponed", [status("postponed"), when, before, mark]),
                ("suspended", [status("suspended"), when, points, now, mark]),
            ]
            return parts.map { ($0.0, $0.1.joined(separator: ", ")) }
        }
        var all: [Case] = []
        let sides: [(String, String, String, String, String, String, (Int, Int))] = [
            ("nba", "basketball_nba", "NBA", "Ridge Foxes", "Harbor Herons", two, (104, 98)),
            ("nba-long", "basketball_nba", "NBA", "Northern Lakeshore Timberjacks", "South Meridian Thunderhawks", two, (104, 98)),
            ("cfb-long", "americanfootball_ncaaf", "College Football", "Northwestern Riverton State Lumberjacks", "University of Port Lindenwood Captains", two, (24, 17)),
            ("tennis", "tennis_atp", "ATP Tennis", "Marek Ostrowski-Lindqvist", "Theo Vandermeulen", two, (1, 1)),
            ("soccer", "soccer_epl", "Premier League", "Ridge United", "Harbor Town", three, (2, 1)),
            ("soccer-long", "soccer_uefa_champs_league", "Champions League", "Wolverstone Wanderers Athletic", "Blackmoor Rovers Mittelbach", three, (2, 1)),
        ]
        for (name, sport, league, away, home, odds, score) in sides {
            for (state, rest) in states(odds, score: score) {
                all.append(Case(name: name + "|" + state, json: body(sport, league, away, home, rest)))
            }
        }
        return all
    }

    private func decode<T: Decodable>(_ type: T.Type, _ json: String) throws -> T {
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        return try decoder.decode(type, from: Data(json.utf8))
    }

    private func mount<V: View>(_ view: V, _ bounds: CGRect, _ size: DynamicTypeSize) throws -> UIWindow {
        let defaults = try XCTUnwrap(UserDefaults(suiteName: "probe1225." + UUID().uuidString))
        let host = hostForMeasurement(
            view.environmentObject(PinManager(defaults: defaults, allowLegacyGuestPins: false))
                .environmentObject(NavigationCoordinator())
                .environmentObject(AuthManager(restoreOnInit: false)),
            at: size
        )
        host.safeAreaRegions = []
        host.traitOverrides.horizontalSizeClass = .compact
        let scene = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first
        let window: UIWindow = scene.map { UIWindow(windowScene: $0) } ?? UIWindow(frame: bounds)
        window.frame = bounds
        window.overrideUserInterfaceStyle = .light
        window.rootViewController = host
        window.isHidden = false
        return window
    }

    func testHeights() async throws {
        let all = try cases.map { one -> (String, FeedEventData, FeedEventData) in
            let feed = try decode(FeedEventData.self, one.json)
            let detail = try decode(EventDetail.self, one.json)
            return (one.name, feed, FeedEventData(savedPinDetail: detail))
        }
        var lines = ["case|state|route|page width|text size|card needs|slot reserves|cut"]
        for page in [320.0, 375.0, 390.0, 440.0] as [CGFloat] {
            for size in DynamicTypeSize.allCases {
                let box = HeightBox1225()
                let stack = ScrollView {
                    VStack(spacing: 0) {
                        ForEach(Array(all.enumerated()), id: \.offset) { _, one in
                            Measured1225(key: one.0 + "|feed", box: box) {
                                EventCardView(event: one.1, reason: nil, compactScheduleStyle: true, showsTeamFollowBar: false)
                                    .padding(.horizontal, 14)
                                    .padding(.vertical, 8)
                            }
                            Measured1225(key: one.0 + "|pin", box: box) {
                                EventCardView(event: one.2, reason: nil, compactScheduleStyle: true, showsTeamFollowBar: false)
                                    .padding(.horizontal, 14)
                                    .padding(.vertical, 8)
                            }
                        }
                    }
                    .frame(width: page - 28)
                }
                let window = try mount(stack, CGRect(x: 0, y: 0, width: page, height: 900), size)
                for _ in 0..<8 {
                    try? await Task.sleep(for: .milliseconds(30))
                    window.layoutIfNeeded()
                }
                let reserved = MyStuffPinnedSlotLayout14337.slotHeight(for: "event", dynamicTypeSize: size)
                for key in box.heights.keys.sorted() {
                    let tall = box.heights[key] ?? 0
                    lines.append("\(key)|\(Int(page))|\(size)|" + String(format: "%.1f|%.0f|%.1f", tall, reserved, tall - reserved))
                }
                window.isHidden = true
                window.rootViewController = nil
            }
        }
        save1225("pinned-heights.txt", lines.joined(separator: "\n"))
        XCTAssertGreaterThan(lines.count, 1000)
    }

    /// The slot as My Stuff draws it today.
    func testPictures() async throws {
        let pin = SavedPin(type: "event", value: 9163273)
        for one in cases where one.name.hasPrefix("nba|") || one.name.hasPrefix("soccer|") {
            let card = FeedEventData(savedPinDetail: try decode(EventDetail.self, one.json))
            let slot = MyStuffPinnedSlotCard14337(
                pin: pin, state: .event(card), cardSurface: .white, cardBorder: Color.gray.opacity(0.3),
                onOpenEvent: { _ in }, onOpenMarket: { _ in }, onRetry: {}, onRemove: {}
            )
            .padding(14)
            .frame(width: 390, height: 240, alignment: .top)
            .background(Color(white: 0.95))
            let window = try mount(slot, CGRect(x: 0, y: 0, width: 390, height: 240), .large)
            for _ in 0..<8 {
                try? await Task.sleep(for: .milliseconds(30))
                window.layoutIfNeeded()
            }
            let format = UIGraphicsImageRendererFormat()
            format.scale = 2
            let image = UIGraphicsImageRenderer(size: window.bounds.size, format: format).image { _ in
                _ = window.drawHierarchy(in: window.bounds, afterScreenUpdates: true)
            }
            if let dir = ProcessInfo.processInfo.environment["PROBE_1225_DIR"], !dir.isEmpty {
                let name = "slot-" + one.name.replacingOccurrences(of: "|", with: "-") + ".png"
                try? image.pngData()?.write(to: URL(fileURLWithPath: dir + "/" + name))
            }
            window.isHidden = true
            window.rootViewController = nil
        }
    }
}
