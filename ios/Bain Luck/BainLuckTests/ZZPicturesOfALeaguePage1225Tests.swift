import SwiftUI
import UIKit
import Vision
import XCTest
@testable import Bain_Luck

/// #16703 — on these pages iOS called a pull's request off within a twentieth of a second. The spinner went away and
/// the page kept its old numbers. Each test pulls a page, holds the request open for a second, and then answers it.
@MainActor
final class ZZPicturesOfALeaguePage1225Tests: XCTestCase {
    private var swapped: [(Method, IMP)] = []

    override func setUp() async throws {
        try await super.setUp()
        let blocker: AnyClass = ProductionNetworkBlockerURLProtocol15087.self
        let pairs: [(Selector, Selector)] = [
            (#selector(URLProtocol.startLoading), #selector(URLProtocol.wireLP1225StartLoading)),
            (#selector(URLProtocol.stopLoading), #selector(URLProtocol.wireLP1225StopLoading)),
        ]
        for (theirs, mine) in pairs {
            let blocked = try XCTUnwrap(class_getInstanceMethod(blocker, theirs))
            let wired = try XCTUnwrap(class_getInstanceMethod(URLProtocol.self, mine))
            swapped.append((blocked, method_setImplementation(blocked, method_getImplementation(wired))))
        }
    }

    override func tearDown() async throws {
        for (method, old) in swapped.reversed() { _ = method_setImplementation(method, old) }
        swapped = []
        await APIClient.shared.setFeedCacheIdentity(userId: nil)
        try await super.tearDown()
    }

    // MARK: - The pages

    func skipped_testWeather() async throws {
        func answer(_ chance: Int) -> [String: String] {
            let market: String = "{\"q\":\"Will it snow in Riverton on Friday?\",\"prob\":\(chance),\"src\":\"Kalshi\",\"tag\":\"snow\",\"closes\":\"Fri\"}"
            return ["/api/weather/featured": "[\(market)]", "/api/weather/cities": "[]"]
        }
        try await pull("/api/weather/featured", answer(40), then: answer(70), shows: "40%", then: "70%") { WeatherView() }
    }

    func skipped_testEconomics() async throws {
        func answer(_ markets: Int) -> [String: String] {
            ["/api/economics": "{\"total_markets\":\(markets),\"themes\":{}}"]
        }
        try await pull("/api/economics", answer(3), then: answer(8), shows: "3 active", then: "8 active") { EconomicsView() }
    }

    func skipped_testPolitics() async throws {
        func answer(_ markets: Int) -> [String: String] {
            ["/api/politics": "{\"total_markets\":\(markets),\"themes\":{},\"by_source\":{\"kalshi\":1,\"polymarket\":2}}"]
        }
        try await pull("/api/politics", answer(3), then: answer(8), shows: "3 markets", then: "8 markets") { PoliticsView() }
    }

    func skipped_testPredictionStats() async throws {
        func answer(_ accuracy: Double) -> [String: String] {
            let counts: String = "\"total\":20,\"correct\":15,\"current_streak\":2,\"best_streak\":2"
            return ["/api/predictions/detailed-stats": "{\(counts),\"accuracy\":\(accuracy),\"by_category\":{},\"badges\":[]}"]
        }
        try await pull("/api/predictions/detailed-stats", answer(0.75), then: answer(0.5), shows: "75%", then: "50%") {
            PredictionStatsView()
        }
    }

    func skipped_testCollection() async throws {
        let path = "/api/containers/riverton-week"
        func answer(_ line: String) -> [String: String] {
            let head: String = "\"state\":\"published\",\"slug\":\"riverton-week\",\"revision\":1,\"subtitle\":\"\(line)\""
            let container: String = "{\"id\":1,\"kind\":\"roundup\",\"name\":\"Riverton Week\",\"slug\":\"riverton-week\"}"
            return [path: "{\(head),\"container\":\(container),\"children\":[],\"sections\":[]}"]
        }
        try await pull(path, answer("Three games today"), then: answer("Seven games today"),
                       shows: "Three games", then: "Seven games") {
            ContainerHubView(slug: "riverton-week", displayName: "Riverton Week")
        }
    }

    /// This one asks for the name it was given first, and then for the live collections.
    func skipped_testLiveCollection() async throws {
        func answer(_ chance: Double) -> [String: String] {
            let member: String = "{\"id\":7101,\"name\":\"Harbor Signal ships late\",\"probability\":\(chance)}"
            let collection: String = "{\"slug\":\"release-delays\",\"title\":\"Release Delays\",\"members\":[\(member)]}"
            return ["/api/containers/live-sets": "{\"status\":\"live\",\"count\":1,\"collections\":[\(collection)]}"]
        }
        try await pull("/api/containers/release-delays", answer(0.44), then: answer(0.61), shows: "44%", then: "61%") {
            ContainerHubView(slug: "release-delays", displayName: "Release Delays")
        }
    }

    func skipped_testMarket() async throws {
        func answer(_ chance: Double) -> [String: String] {
            let first: String = "{\"id\":1,\"name\":\"Northside Hawks\",\"probability\":\(chance)}"
            let second: String = "{\"id\":2,\"name\":\"Harbor Foxes\",\"probability\":0.2}"
            let head: String = "\"id\":9167031,\"name\":\"Metropolis Cup winner\",\"status\":\"open\",\"outcome_count\":2"
            return ["/api/futures/9167031": "{\(head),\"outcomes\":[\(first),\(second)]}"]
        }
        try await pull("/api/futures/9167031", answer(0.42), then: answer(0.57), shows: "42%", then: "57%") {
            FuturesDetailView(marketId: 9_167_031)
        }
    }

    private func game(_ score: Int) -> String {
        let teams: String = "\"home_team\":\"Harbor Herons\",\"away_team\":\"Ridge Foxes\",\"sport\":\"basketball_nba\",\"sport_name\":\"NBA\""
        let start = ISO8601DateFormatter().string(from: Date().addingTimeInterval(-40 * 60))
        let play: String = "\"status\":\"live\",\"home_score\":\(score),\"away_score\":73,\"commence_time\":\"\(start)\""
        return "{\"id\":9167032,\(teams),\(play),\"current_odds\":{\"home_probability\":0.6,\"away_probability\":0.4}}"
    }

    func skipped_testGame() async throws {
        let path = "/api/events/9167032"
        try await pull(path, [path: game(88)], then: [path: game(91)], shows: "88", then: "91") {
            EventDetailView(eventId: 9_167_032)
        }
    }

    func skipped_testSearchResults() async throws {
        func body(_ score: Int) -> String { "{\"query\":\"herons\",\"results\":[\(game(score))],\"futures\":[]}" }
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        let found = try decoder.decode(SearchResponse.self, from: Data(body(88).utf8))
        let path = "/api/events/search"
        try await pull(path, [path: body(88)], then: [path: body(91)], shows: "88", then: "91", inStack: false) {
            SearchView(preloadedResults: found)
        }
    }

    /// The finished page of the Daily reads the group's board, and then everyone's. A pull there ended in two errors.
    func skipped_testTheDailysBoards() async throws {
        let day = DailyGameBadge625A.pacificDayString()
        let steps: String = #"{"name":"Easy","how":"Pick higher or lower."},{"name":"Medium","how":"Pick one of four."},{"name":"Hard","how":"Slide."}"#
        let easy: String = #"{"id":"e1","kind":"side","flavor":"side","ours":false,"topic":"Sports","emoji":"⚽","extras":[],"prompt":"Home side wins","short":"Opener","context":"Line.","answer":24}"#
        let medium: String = #"{"id":"m1","kind":"four","flavor":"four","ours":false,"topic":"Sports","emoji":"⛳","extras":[],"prompt":"Player wins","short":"Open","context":"Line.","answer":15,"options":[7,15,28,42]}"#
        let hard: String = #"{"id":"h1","kind":"chance","flavor":"straight","ours":false,"topic":"Sports","emoji":"🏒","extras":[],"prompt":"Club gets in","short":"Playoffs","context":"Line.","answer":64}"#
        let pack: String = "{\"id\":\"\(day)\",\"code\":\"K9\",\"asOf\":\"6:00 AM PT\",\"perRound\":1,\"steps\":[\(steps)],\"coinTaps\":[0,0,null],\"topics\":[\"Sports\"],\"cards\":[\(easy),\(medium),\(hard)]}"
        let head: String = "\"day\":\"\(day)\",\"today_day\":\"\(day)\",\"is_today\":true,\"edition_code\":\"K9\",\"frozen_at\":\"\(day)T14:00:00Z\""
        let edition = try JSONDecoder().decode(DailyGameEdition12619.self, from: Data("{\(head),\"pack\":\(pack)}".utf8))

        let suite = "pull16703.\(UUID().uuidString)"
        let defaults = try XCTUnwrap(UserDefaults(suiteName: suite))
        defer { defaults.removePersistentDomain(forName: suite) }
        let store = DailyGameGroupStore12619(defaults: defaults)
        store.saveBoardName("Maya")
        store.saveKeptGroupCode("crew16703")
        store.recordSubmitted(groupCode: "crew16703", dayPT: day, nickname: "Maya", entryId: 101)

        let line = HeldLineLP1225()
        let friends: [DailyGameGroupBoardEntry12619] = ["Maya", "Devon", "Quinn", "Rowan", "Avery"].enumerated().map { place, name in
            DailyGameGroupBoardEntry12619(entryId: 101 + place, nickname: name, points: 190 - place * 10, totalTimeSeconds: 30)
        }
        let group = DailyGameGroupBoardViewModel12619(loader: { _, _ in
            let players = try await line.answer()
            return DailyGameGroupBoardResponse12619(
                day: day, editionCode: "K9", groupCode: "crew16703", entries: Array(friends.prefix(players))
            )
        })
        let everyone = DailyGamePublicBoardViewModel12619(loader: { _, _, _, _ in
            let players = try await line.answer()
            return DailyGamePublicBoardResponse12619(
                day: day, editionCode: "K9", totalCount: players, page: 1, totalPages: 1, entries: [],
                me: DailyGamePublicBoardEntry12619(entryId: 101, rank: 1, nickname: "Maya", points: 190)
            )
        })
        let play = DailyGameViewModel12619(
            tracker: DailyGameReturnPing12619(defaults: defaults, deliveryAllowed: { false }), runClockLoop: false
        )
        play.seedForTesting(edition, startAtIndex: 2, answers: [0, 1, 64], phase: .finished)
        func players() -> [Int] {
            var shown: [Int] = []
            if case .loaded(let board) = group.state { shown.append(board.entries.count) }
            if case .loaded(let board) = everyone.state { shown.append(board.totalCount) }
            return shown
        }

        let window = try open(NavigationStack {
            DailyGameView12619(vm: play, isSignedIn: false, playerName: "Maya", groupCode: "crew16703", groupBoardVM: group,
                               groupStore: store, publicBoardVM: everyone)
        }, defaults)
        defer { close(window) }
        for _ in 0..<60 where players() != [2, 2] { await wait(0.1, window) }
        XCTAssertEqual(players(), [2, 2], "Both boards are on the page")
        await wait(0.5, window)

        line.hold(next: 5)
        try XCTUnwrap(control(under: window), "The page can be pulled").sendActions(for: .valueChanged)
        await wait(1, window)
        line.release()
        for _ in 0..<40 where players() != [5, 5] { await wait(0.1, window) }
        XCTAssertEqual(players(), [5, 5])
        XCTAssertNil(group.refreshError)
        XCTAssertNil(everyone.refreshError)
    }

    // MARK: - #16478: the league page before and after the server reads its live game again, and that game's own page

    private func dated(_ json: String) -> String {
        let stamp = ISO8601DateFormatter()
        return json.replacingOccurrences(of: "LIVE_SINCE", with: stamp.string(from: Date().addingTimeInterval(-100 * 60)))
            .replacingOccurrences(of: "LATER_ON", with: stamp.string(from: Date().addingTimeInterval(26 * 3600)))
    }

    /// Both answers are the league route's own, for the same made-up game: the page as it was stored, and as it is served.
    func testTheLeaguePage() async throws {
        let empty = #"{"items":[],"total":0,"limit":20,"offset":0,"has_more":false}"#
        let stored = dated(#"{"sport_key": "baseball_mlb", "sections": {}, "upcoming_games": [{"id": 9167051, "external_id": "made-up-9167051", "sport": "baseball_mlb", "home_team": "Harbor Herons", "away_team": "Ridge Foxes", "commence_time": "LIVE_SINCE", "completed_at": null, "status": "live", "home_score": 1, "away_score": 0, "home_win_probability": 0.7, "current_odds": {"home_probability": 0.7, "away_probability": 0.3}, "source_mark": {"state": "single", "sources": [{"key": "betting", "name": "Sportsbooks", "probability": 0.7, "observed_at": null, "reason": "observation_unknown"}]}, "away_source_mark": {"state": "single", "sources": [{"key": "betting", "name": "Sportsbooks", "probability": 0.3, "observed_at": null, "reason": "observation_unknown"}]}, "espn": {"period": "Top 3rd"}, "sport_name": "MLB"}, {"id": 9167052, "external_id": "made-up-9167052", "sport": "baseball_mlb", "home_team": "Lakeside Otters", "away_team": "Summit Rams", "commence_time": "LATER_ON", "completed_at": null, "status": "scheduled", "home_score": null, "away_score": null, "home_win_probability": 0.55, "current_odds": {"home_probability": 0.55, "away_probability": 0.45}, "source_mark": {"state": "single", "sources": [{"key": "betting", "name": "Sportsbooks", "probability": 0.55, "observed_at": null, "reason": "observation_unknown"}]}, "away_source_mark": {"state": "single", "sources": [{"key": "betting", "name": "Sportsbooks", "probability": 0.45, "observed_at": null, "reason": "observation_unknown"}]}, "sport_name": "MLB"}], "recent_results": [], "unreported_games": [], "built_at": "LIVE_SINCE", "availability": "fresh", "total_markets": 0}"#)
        let served = dated(#"{"sport_key": "baseball_mlb", "sections": {}, "upcoming_games": [{"id": 9167051, "external_id": "made-up-9167051", "sport": "baseball_mlb", "home_team": "Harbor Herons", "away_team": "Ridge Foxes", "commence_time": "LIVE_SINCE", "completed_at": null, "status": "live", "home_score": 4, "away_score": 1, "home_win_probability": 0.79, "current_odds": {"home_probability": 0.79, "away_probability": 0.21}, "source_mark": {"state": "single", "sources": [{"key": "betting", "name": "Sportsbooks", "probability": 0.79, "observed_at": null, "reason": "observation_unknown"}]}, "away_source_mark": {"state": "single", "sources": [{"key": "betting", "name": "Sportsbooks", "probability": 0.21, "observed_at": null, "reason": "observation_unknown"}]}, "espn": {"period": "Bottom 7th"}, "sport_name": "MLB"}, {"id": 9167052, "external_id": "made-up-9167052", "sport": "baseball_mlb", "home_team": "Lakeside Otters", "away_team": "Summit Rams", "commence_time": "LATER_ON", "completed_at": null, "status": "scheduled", "home_score": null, "away_score": null, "home_win_probability": 0.55, "current_odds": {"home_probability": 0.55, "away_probability": 0.45}, "source_mark": {"state": "single", "sources": [{"key": "betting", "name": "Sportsbooks", "probability": 0.55, "observed_at": null, "reason": "observation_unknown"}]}, "away_source_mark": {"state": "single", "sources": [{"key": "betting", "name": "Sportsbooks", "probability": 0.45, "observed_at": null, "reason": "observation_unknown"}]}, "sport_name": "MLB"}], "recent_results": [], "unreported_games": [], "built_at": "LIVE_SINCE", "availability": "fresh", "in_play_read_at": "LIVE_SINCE", "total_markets": 0}"#)
        let path = "/api/leagues/baseball_mlb"
        try await pull(path, ["/api/feed": empty, path: stored], then: ["/api/feed": empty, path: served], shows: "70%", then: "79%") {
            SportCategoryView(categoryKey: "baseball_mlb", categoryName: "MLB")
        }
    }

    func testTheGameItOpens() async throws {
        let detail = dated(#"{"id": 9167051, "home_team": "Harbor Herons", "away_team": "Ridge Foxes", "sport": "baseball_mlb", "sport_name": "MLB", "status": "live", "home_score": 4, "away_score": 1, "commence_time": "LIVE_SINCE", "current_odds": {"home_probability": 0.79, "away_probability": 0.21}, "espn": {"period": "Bottom 7th"}}"#)
        WireLP1225.shared.open(["/api/events/9167051": detail])
        await APIClient.shared.setFeedCacheIdentity(userId: "pull-16478-" + UUID().uuidString)
        let suite = "league16478.\(UUID().uuidString)"
        let defaults = try XCTUnwrap(UserDefaults(suiteName: suite))
        defer { defaults.removePersistentDomain(forName: suite) }
        let window = try open(NavigationStack { EventDetailView(eventId: 9_167_051) }, defaults)
        defer { close(window) }
        try await see("79", in: window)
        await wait(0.6, window)
        shoot(window, "league-16478-its-game")
    }

    // MARK: - Pulling a page

    private func pull<Page: View>(
        _ path: String, _ first: [String: String], then next: [String: String], shows before: String, then after: String,
        inStack: Bool = true, page: () -> Page
    ) async throws {
        let wire = WireLP1225.shared
        wire.open(first)
        // A new reader, so the phone has no saved copy to give instead of asking.
        await APIClient.shared.setFeedCacheIdentity(userId: "pull-16703-" + UUID().uuidString)
        let suite = "pull16703.\(UUID().uuidString)"
        let defaults = try XCTUnwrap(UserDefaults(suiteName: suite))
        defer { defaults.removePersistentDomain(forName: suite) }
        let content = page()
        let window = try open(Group { if inStack { NavigationStack { content } } else { content } }, defaults)
        defer { close(window) }
        for _ in 0..<60 where control(under: window) == nil { await wait(0.1, window) }
        try await see(before, in: window)
        let label = "league-16478-" + path.replacingOccurrences(of: "/api/", with: "").replacingOccurrences(of: "/", with: "-")
        shoot(window, label + "-1-before")
        XCTAssertFalse(try words(in: window).contains { $0.contains(after) }, "\(after) isn't on the page yet")

        await APIClient.shared.setFeedCacheIdentity(userId: "pull-16703-" + UUID().uuidString)
        wire.hold(next: next)
        try XCTUnwrap(control(under: window), "The page can be pulled").sendActions(for: .valueChanged)
        await wait(1, window)
        XCTAssertTrue(wire.asked.contains(path), "The pull asks for \(path), not \(wire.asked)")
        XCTAssertFalse(wire.calledOff.contains(path), "The pull's request was called off")
        shoot(window, label + "-2-pulling")
        wire.release()
        try await see(after, in: window)
        await wait(0.6, window)
        shoot(window, label + "-3-after")
    }

    /// Scratch only: a picture for the pull request.
    private func shoot(_ window: UIWindow, _ name: String) {
        guard let dir = ProcessInfo.processInfo.environment["PINNED_GAME_16702_DIR"], !dir.isEmpty else { return }
        let format = UIGraphicsImageRendererFormat()
        format.scale = 2
        let image = UIGraphicsImageRenderer(size: window.bounds.size, format: format).image { _ in
            _ = window.drawHierarchy(in: window.bounds, afterScreenUpdates: true)
        }
        try? FileManager.default.createDirectory(atPath: dir, withIntermediateDirectories: true)
        try? image.pngData()?.write(to: URL(fileURLWithPath: dir).appendingPathComponent(name + ".png"))
    }

    private func open<Page: View>(_ page: Page, _ defaults: UserDefaults) throws -> UIWindow {
        let host = hostForMeasurement(
            page.environment(\.followManager295A, FollowManager295A(defaults: defaults))
                .environmentObject(PinManager(defaults: defaults, allowLegacyGuestPins: false))
                .environmentObject(NavigationCoordinator())
                .environmentObject(AuthManager(restoreOnInit: false))
        )
        let bounds = CGRect(x: 0, y: 0, width: 390, height: 844)
        let scene = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first
        let window: UIWindow = scene.map { UIWindow(windowScene: $0) } ?? UIWindow(frame: bounds)
        window.frame = bounds
        window.overrideUserInterfaceStyle = .light
        window.rootViewController = host
        window.isHidden = false
        return window
    }

    private func close(_ window: UIWindow) {
        window.isHidden = true
        window.rootViewController = nil
    }

    private func wait(_ seconds: Double, _ window: UIWindow) async {
        let until = Date().addingTimeInterval(seconds)
        while Date() < until {
            try? await Task.sleep(for: .milliseconds(40))
            window.layoutIfNeeded()
        }
    }

    /// The control a finger's pull works.
    private func control(under view: UIView) -> UIRefreshControl? {
        if let found = (view as? UIScrollView)?.refreshControl { return found }
        for child in view.subviews {
            if let found = control(under: child) { return found }
        }
        return nil
    }

    private func see(_ text: String, in window: UIWindow) async throws {
        var seen: [String] = []
        for _ in 0..<10 {
            await wait(0.3, window)
            seen = try words(in: window)
            if seen.contains(where: { $0.contains(text) }) { return }
        }
        XCTFail("\(text) isn't on the page: \(seen)")
    }

    private func words(in window: UIWindow) throws -> [String] {
        let format = UIGraphicsImageRendererFormat()
        format.scale = 3
        let image = UIGraphicsImageRenderer(size: window.bounds.size, format: format).image { _ in
            _ = window.drawHierarchy(in: window.bounds, afterScreenUpdates: true)
        }
        let request = VNRecognizeTextRequest()
        request.recognitionLevel = .accurate
        request.usesLanguageCorrection = false
        try VNImageRequestHandler(cgImage: XCTUnwrap(image.cgImage), options: [:]).perform([request])
        return (request.results ?? []).compactMap { $0.topCandidates(1).first?.string }
    }
}

/// The app's own client, answered here. The app keeps its tests off the live site by failing every request to it in
/// `ProductionNetworkBlockerURLProtocol15087`. During these tests that class hands each request to this one.
private nonisolated final class WireLP1225: @unchecked Sendable {
    static let shared = WireLP1225()

    private let lock = NSLock()
    private var answers: [String: String] = [:]
    private var holding = false
    private var held: [(wire: URLProtocol, path: String, loop: RunLoop)] = []
    private var paths: [String] = []
    private var stopped: [String] = []

    /// What was asked since `hold`, and which of it was called off before it was answered.
    var asked: [String] { lock.withLock { paths } }
    var calledOff: [String] { lock.withLock { stopped } }

    func open(_ first: [String: String]) { set(first, holding: false) }
    func hold(next: [String: String]) { set(next, holding: true) }

    private func set(_ next: [String: String], holding holds: Bool) {
        lock.lock()
        answers = next
        holding = holds
        held = []
        paths = []
        stopped = []
        lock.unlock()
    }

    func release() {
        lock.lock()
        let all = held
        held = []
        holding = false
        lock.unlock()
        for one in all {
            one.loop.perform { self.reply(to: one.wire, one.path) }
            CFRunLoopWakeUp(one.loop.getCFRunLoop())
        }
    }

    func start(_ wire: URLProtocol) {
        let path = wire.request.url?.path ?? ""
        lock.lock()
        paths.append(path)
        let holds = holding
        if holds { held.append((wire, path, RunLoop.current)) }
        lock.unlock()
        if !holds { reply(to: wire, path) }
    }

    func stop(_ wire: URLProtocol) {
        lock.lock()
        if let spot = held.firstIndex(where: { $0.wire === wire }) { stopped.append(held.remove(at: spot).path) }
        lock.unlock()
    }

    private func reply(to wire: URLProtocol, _ path: String) {
        let body = lock.withLock { answers[path] }
        guard let client = wire.client, let url = wire.request.url,
              let response = HTTPURLResponse(url: url, statusCode: body == nil ? 404 : 200, httpVersion: "HTTP/1.1",
                                             headerFields: ["Content-Type": "application/json"]) else { return }
        client.urlProtocol(wire, didReceive: response, cacheStoragePolicy: .notAllowed)
        client.urlProtocol(wire, didLoad: Data((body ?? "{}").utf8))
        client.urlProtocolDidFinishLoading(wire)
    }
}

private extension URLProtocol {
    @objc nonisolated func wireLP1225StartLoading() { WireLP1225.shared.start(self) }
    @objc nonisolated func wireLP1225StopLoading() { WireLP1225.shared.stop(self) }
}

/// The same, for the Daily's two boards, which are handed their readers. A cancelled request fails, as a real one does.
private nonisolated final class HeldLineLP1225: @unchecked Sendable {
    private let lock = NSLock()
    private var players = 2
    private var holding = false

    func hold(next: Int) {
        lock.withLock {
            players = next
            holding = true
        }
    }

    func release() { lock.withLock { holding = false } }

    func answer() async throws -> Int {
        while lock.withLock({ holding }), !Task.isCancelled { try? await Task.sleep(for: .milliseconds(20)) }
        guard !Task.isCancelled else { throw URLError(.cancelled) }
        return lock.withLock { players }
    }
}
