import Combine
import SwiftUI
import UIKit
import XCTest
@testable import Bain_Luck

/// `#14341` ("Screens hold still"): Sports tab holds `Pinned` (including backfill-only pins
/// after the 90s retained-backfill TTL expires) and the short-list footer notice still during
/// a background return while backfill is still in flight (`performReturnReload14338`).
@MainActor
final class SportsReturnPinAndFooterHoldStill14341Tests: XCTestCase {

    private final class HostedWindow {
        let window: UIWindow
        let host: UIViewController

        init(window: UIWindow, host: UIViewController) {
            self.window = window
            self.host = host
        }

        func layout(loops: Int = 5) async {
            for _ in 0..<loops {
                host.view.setNeedsLayout()
                host.view.layoutIfNeeded()
                await Task.yield()
                try? await Task.sleep(for: .milliseconds(25))
            }
            host.view.setNeedsLayout()
            host.view.layoutIfNeeded()
        }

        func tearDown() {
            window.isHidden = true
            window.rootViewController = nil
        }
    }

    private final class SceneCtrl: ObservableObject {
        @Published var phase: ScenePhase = .active
    }

    private struct SceneHost<Content: View>: View {
        @ObservedObject var ctrl: SceneCtrl
        @ViewBuilder let content: () -> Content
        var body: some View {
            content().environment(\.scenePhase, ctrl.phase)
        }
    }

    private nonisolated final class Gate: @unchecked Sendable {
        private let lock = NSLock()
        private var continuations: [CheckedContinuation<Void, Never>] = []
        private var opened = false

        func wait() async {
            if lock.withLock({ opened }) { return }
            await withCheckedContinuation { cont in
                let now = lock.withLock { () -> Bool in
                    if opened { return true }
                    continuations.append(cont)
                    return false
                }
                if now { cont.resume() }
            }
        }

        func open() {
            let pending = lock.withLock { () -> [CheckedContinuation<Void, Never>] in
                opened = true
                let list = continuations
                continuations.removeAll()
                return list
            }
            for cont in pending { cont.resume() }
        }
    }

    private nonisolated final class ReturnPinSportsProvider: SportsFeedProviding, @unchecked Sendable {
        private let lock = NSLock()
        private let mainFeed: FeedResponse
        private let backfillFeed: FeedResponse
        private var _blockBackfill = false
        private let returnBackfillGate: Gate

        init(mainFeed: FeedResponse, backfillFeed: FeedResponse, returnBackfillGate: Gate) {
            self.mainFeed = mainFeed
            self.backfillFeed = backfillFeed
            self.returnBackfillGate = returnBackfillGate
        }

        nonisolated func enableReturnGate() {
            lock.withLock { _blockBackfill = true }
        }

        nonisolated func fetchSportsFeed() async throws -> FeedResponse {
            mainFeed
        }

        nonisolated func fetchSportsEventBackfill(limit: Int, offset: Int) async throws -> FeedResponse {
            if offset > 0 {
                return try JSONDecoder().decode(
                    FeedResponse.self,
                    from: Data("{\"items\":[],\"total\":5,\"limit\":\(limit),\"offset\":\(offset),\"has_more\":false}".utf8)
                )
            }
            return try await fetchSportsEventBackfill(limit: limit)
        }

        nonisolated func fetchSportsEventBackfill(limit: Int) async throws -> FeedResponse {
            let shouldWait = lock.withLock { _blockBackfill }
            if shouldWait {
                await returnBackfillGate.wait()
            }
            return backfillFeed
        }

        nonisolated func fetchSportsGroupedFeed(limit: Int) async throws -> GroupedFeedResponse {
            try JSONDecoder().decode(
                GroupedFeedResponse.self,
                from: Data(#"{"feed":[],"total":0,"limit":20,"offset":0}"#.utf8)
            )
        }
    }

    private let baseNow = ISO8601DateFormatter().date(from: "2026-12-13T18:00:00Z")!

    override class func setUp() {
        super.setUp()
        setAutomation(true)
        DailyGameAXTreeCall227.ensureAutomationEnabled()
    }

    override class func tearDown() {
        setAutomation(false)
        super.tearDown()
    }

    private static func setAutomation(_ enabled: Bool) {
        guard let lib = dlopen("/usr/lib/libAccessibility.dylib", RTLD_NOW),
              let symbol = dlsym(lib, "_AXSSetAutomationEnabled") else { return }
        typealias SetEnabled = @convention(c) (Int32) -> Void
        unsafeBitCast(symbol, to: SetEnabled.self)(enabled ? 1 : 0)
    }

    override func setUp() async throws {
        try await super.setUp()
        DailyGameAXTreeCall227.ensureAutomationEnabled()
    }

    private func makeDefaults() -> UserDefaults {
        let suite = "bainluck.sports14341.\(UUID().uuidString)"
        let d = UserDefaults(suiteName: suite)!
        d.removePersistentDomain(forName: suite)
        addTeardownBlock { d.removePersistentDomain(forName: suite) }
        return d
    }

    private func decodeFeed(_ json: String) throws -> FeedResponse {
        let d = JSONDecoder()
        d.keyDecodingStrategy = .convertFromSnakeCase
        return try d.decode(FeedResponse.self, from: Data(json.utf8))
    }

    private func mount<V: View>(_ view: V, width: CGFloat = 390, height: CGFloat = 1400) -> HostedWindow {
        let bounds = CGRect(x: 0, y: 0, width: width, height: height)
        let scene = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first
        let window = scene.map { UIWindow(windowScene: $0) } ?? UIWindow(frame: bounds)
        window.frame = bounds
        window.overrideUserInterfaceStyle = .light
        let host = hostForMeasurement(
            view
                .environment(\.colorScheme, .light)
                .environment(\.horizontalSizeClass, .compact)
                .frame(width: width, height: height),
            at: .large
        )
        host.safeAreaRegions = []
        host.overrideUserInterfaceStyle = .light
        host.traitOverrides.horizontalSizeClass = .compact
        host.view.frame = bounds
        window.rootViewController = host
        window.makeKeyAndVisible()
        return HostedWindow(window: window, host: host)
    }

    private func rectsByKey(in root: UIView) -> [String: CGRect] {
        var result: [String: CGRect] = [:]
        var visited = Set<ObjectIdentifier>()

        func walk(_ obj: NSObject) {
            let oid = ObjectIdentifier(obj)
            guard visited.insert(oid).inserted else { return }
            let ident: String = (obj as? UIAccessibilityIdentification)?.accessibilityIdentifier
                ?? {
                    let sel = NSSelectorFromString("accessibilityIdentifier")
                    guard obj.responds(to: sel) else { return nil }
                    return obj.perform(sel)?.takeUnretainedValue() as? String
                }() ?? ""
            let cleanId = ident.trimmingCharacters(in: .whitespacesAndNewlines)
            let label = (obj.accessibilityLabel ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
            let frame = (obj as? UIView).map { $0.convert($0.bounds, to: nil) } ?? obj.accessibilityFrame
            if frame.width > 1, frame.height > 1 {
                if !cleanId.isEmpty, result[cleanId] == nil {
                    result[cleanId] = frame
                }
                if !label.isEmpty, result[label] == nil {
                    result[label] = frame
                }
            }
            if let els = obj.accessibilityElements as? [NSObject] {
                for el in els { walk(el) }
            }
            let count = obj.accessibilityElementCount()
            if count != NSNotFound, count > 0 {
                for i in 0..<min(count, 250) {
                    if let el = obj.accessibilityElement(at: i) as? NSObject { walk(el) }
                }
            }
            if let v = obj as? UIView {
                for sub in v.subviews { walk(sub) }
            }
        }
        walk(root)
        return result
    }

    func testBackfillPinnedGameAndShortListFooterHoldStillAcrossFiveMinuteReturn() async throws {
        let liveTime = ISO8601DateFormatter().string(from: baseNow.addingTimeInterval(-1800))
        let soonTime = ISO8601DateFormatter().string(from: baseNow.addingTimeInterval(3600))

        let mainFeed = try decodeFeed("""
        {
          "items": [
            {
              "type": "event",
              "score": 90,
              "data": {
                "id": 99401,
                "sport": "basketball_nba",
                "sport_name": "NBA",
                "home_team": "Harbor Hawks",
                "away_team": "Metro Owls",
                "commence_time": "\(liveTime)",
                "status": "live",
                "home_score": 60,
                "away_score": 58,
                "home_team_data": { "team_id": 1, "slug": "harbor-hawks", "abbreviation": "HHK", "primary_color": "#0055AA" },
                "away_team_data": { "team_id": 2, "slug": "metro-owls", "abbreviation": "MOW", "primary_color": "#AA2200" },
                "current_odds": { "home_probability": 0.62, "away_probability": 0.38 },
                "ei": { "tier": "HIGH", "composite": 84 }
              }
            }
          ],
          "total": 4,
          "limit": 50,
          "offset": 0,
          "has_more": true
        }
        """)

        // Backfill carries a pinned NFL game (99402) and reports total=5 > 2 items (incomplete short list).
        let backfillFeed = try decodeFeed("""
        {
          "items": [
            {
              "type": "event",
              "score": 88,
              "data": {
                "id": 99402,
                "sport": "americanfootball_nfl",
                "sport_name": "NFL",
                "home_team": "Valley Wolves",
                "away_team": "Creek Bears",
                "commence_time": "\(soonTime)",
                "status": "scheduled",
                "home_team_data": { "team_id": 3, "slug": "valley-wolves", "abbreviation": "VWV", "primary_color": "#114488" },
                "away_team_data": { "team_id": 4, "slug": "creek-bears", "abbreviation": "CB", "primary_color": "#772200" },
                "current_odds": { "home_probability": 0.54, "away_probability": 0.46 },
                "ei": { "tier": "HIGH", "composite": 88 }
              }
            }
          ],
          "total": 5,
          "limit": 200,
          "offset": 0,
          "has_more": false
        }
        """)

        let clockLock = NSLock()
        var simNow = baseNow
        let defaults = makeDefaults()
        let follow = FollowManager295A(defaults: defaults)
        let pin = PinManager(defaults: defaults, allowLegacyGuestPins: false)
        // Pin the backfill-only NFL game BEFORE opening Sports.
        pin.togglePin(type: "event", id: 99402)

        let returnGate = Gate()
        let provider = ReturnPinSportsProvider(
            mainFeed: mainFeed,
            backfillFeed: backfillFeed,
            returnBackfillGate: returnGate
        )
        let vm = FeedViewModel(
            client: provider,
            telemetry: nil,
            clock: { clockLock.withLock { simNow } },
            autoRefreshEnabled: false
        )
        let sceneCtrl = SceneCtrl()
        let view = SceneHost(ctrl: sceneCtrl) {
            FeedView(
                viewModel: vm,
                leagueExpansionDefaults: defaults,
                sportAffinitiesOverride: [:],
                dayRowNowOverride: self.baseNow
            )
            .environment(\.followManager295A, follow)
            .environmentObject(pin)
            .environmentObject(NavigationCoordinator())
        }

        let hosted = mount(view)
        defer { hosted.tearDown() }

        for _ in 0..<50 {
            if vm.mainAnswered && !vm.siblingsPending && !vm.loading { break }
            try? await Task.sleep(for: .milliseconds(25))
        }
        await hosted.layout()

        let before = rectsByKey(in: hosted.host.view)
        let nbaBefore = try XCTUnwrap(before["sports.leagueToggle.basketball_nba"], "Missing NBA toggle before return")
        let searchBefore = try XCTUnwrap(before["sports.daySearchRow"], "Missing search row before return")
        let shortNoticeBefore = try XCTUnwrap(before["Showing 2 of 5 games"], "Missing 'Showing 2 of 5 games' before return")

        // Background 5 minutes (> 90s backfill retention TTL), then return while return backfill waits.
        provider.enableReturnGate()
        sceneCtrl.phase = .background
        await hosted.layout(loops: 3)
        clockLock.withLock { simNow = baseNow.addingTimeInterval(300) }
        sceneCtrl.phase = .active
        try? await Task.sleep(for: .milliseconds(250))
        await hosted.layout()

        XCTAssertTrue(vm.siblingsPending, "Return backfill should still be pending behind gate")
        let mid = rectsByKey(in: hosted.host.view)
        let nbaMid = try XCTUnwrap(mid["sports.leagueToggle.basketball_nba"], "Missing NBA toggle mid return")
        let searchMid = try XCTUnwrap(mid["sports.daySearchRow"], "Missing search row mid return")
        let shortNoticeMid = try XCTUnwrap(mid["Showing 2 of 5 games"], "Short-list footer notice vanished during return while backfill was pending")

        XCTAssertEqual(nbaMid.minY, nbaBefore.minY, accuracy: 1.0, "Live Now shifted when backfill-only pin vanished on 5m return")
        XCTAssertEqual(searchMid.minY, searchBefore.minY, accuracy: 1.0, "Search row shifted during 5m return")
        XCTAssertEqual(shortNoticeMid.minY, shortNoticeBefore.minY, accuracy: 1.0, "Short-list footer notice shifted during 5m return")

        returnGate.open()
        try? await Task.sleep(for: .milliseconds(250))
        await hosted.layout()

        let after = rectsByKey(in: hosted.host.view)
        let nbaAfter = try XCTUnwrap(after["sports.leagueToggle.basketball_nba"], "Missing NBA toggle after return")
        let shortNoticeAfter = try XCTUnwrap(after["Showing 2 of 5 games"], "Missing 'Showing 2 of 5 games' after return")
        XCTAssertEqual(nbaAfter.minY, nbaBefore.minY, accuracy: 1.0)
        XCTAssertEqual(shortNoticeAfter.minY, shortNoticeBefore.minY, accuracy: 1.0)
    }
}
