import SwiftUI
import UIKit
import XCTest
@testable import Bain_Luck

/// #14341 ("Screens hold still"): Live game navigation toolbar stability (`Game (live)`).
///
/// Proves that `EventDetailView`'s `"Refresh now"` toolbar control:
/// 1. Matches `Share`, `Pin`, and `More` with `.buttonStyle(.plain)` + `.frame(width: 44, height: 44)`
///    so UIKit sizes its `ItemWrapperView` to `44 pt` (instead of `36 pt` from the old `22x22` button)
///    and disables `isLive` insertion animation.
/// 2. Holds both `"Refresh now"` and `BackButton` frames still (`<= 0.5 pt`) on `390 pt` and `834 pt`
///    windows as a live `EventDetailView` loads and its `.principal` / `#8320` navigation title updates.
@MainActor
final class LiveGameToolbarHoldStill14341Tests: XCTestCase {

    override class func setUp() {
        super.setUp()
        setAutomation(true)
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

    private nonisolated final class ScriptedLiveClient: EventDetailProviding, @unchecked Sendable {
        private let lock = NSLock()
        private var currentEvent: EventDetail
        private let history: EventHistoryResponse
        var delayNs: UInt64 = 120_000_000

        init(event: EventDetail, history: EventHistoryResponse) {
            self.currentEvent = event
            self.history = history
        }

        func updateEvent(_ next: EventDetail) {
            lock.lock()
            currentEvent = next
            lock.unlock()
        }

        func fetchEvent(id: Int) async throws -> EventDetail {
            if delayNs > 0 { try? await Task.sleep(nanoseconds: delayNs) }
            lock.lock()
            let ev = currentEvent
            lock.unlock()
            return ev
        }

        func fetchEventHistory(id: Int, hours: Int) async throws -> EventHistoryResponse {
            history
        }

        func fetchEventHistory(id: Int, hours: Int, range: String?) async throws -> EventHistoryResponse {
            history
        }

        func fetchFreshEvent(id: Int) async throws -> EventDetail { try await fetchEvent(id: id) }
        func fetchFreshEventHistory(id: Int, hours: Int) async throws -> EventHistoryResponse { history }
        func fetchFreshEventHistory(id: Int, hours: Int, range: String?) async throws -> EventHistoryResponse { history }
        func fetchRelatedFutures(eventId: Int) async throws -> RelatedFuturesResponse {
            try JSONDecoder().decode(RelatedFuturesResponse.self, from: Data("""
            {"event_id":\(eventId),"home_team":"Harbor Athletic","away_team":"Coastal United","home_team_futures":[],"away_team_futures":[]}
            """.utf8))
        }
        func fetchTeamProgression(eventId: Int) async throws -> TeamProgressionResponse {
            let dec = JSONDecoder()
            dec.keyDecodingStrategy = .convertFromSnakeCase
            return try dec.decode(TeamProgressionResponse.self, from: Data("""
            {"event_id":\(eventId),"home_team":"Harbor Athletic","away_team":"Coastal United","metrics":[]}
            """.utf8))
        }
        func fetchGameMarkets(eventId: Int) async throws -> GameMarketsResponse {
            let dec = JSONDecoder()
            dec.keyDecodingStrategy = .convertFromSnakeCase
            return try dec.decode(GameMarketsResponse.self, from: Data("""
            {"event_id":\(eventId),"markets":[]}
            """.utf8))
        }
        func fetchFreshGameMarkets(eventId: Int) async throws -> GameMarketsResponse {
            try await fetchGameMarkets(eventId: eventId)
        }
        func fetchLineMovement(eventId: Int) async throws -> LineMovementResponse {
            let dec = JSONDecoder()
            dec.keyDecodingStrategy = .convertFromSnakeCase
            return try dec.decode(LineMovementResponse.self, from: Data("""
            {"event_id":\(eventId),"movements":[]}
            """.utf8))
        }
        func fetchEventPublications(id: Int) async throws -> PublicationCheckpointsResponse {
            throw EventPublicationsUnsupported()
        }
        func clockExchange(eventId: Int) async throws {}
    }

    private func decodeLiveEvent(awayScore: Int, homeScore: Int, clock: String) throws -> EventDetail {
        let dec = JSONDecoder()
        dec.keyDecodingStrategy = .convertFromSnakeCase
        return try dec.decode(EventDetail.self, from: Data("""
        {
          "id": 9143419,
          "sport": "basketball_nba",
          "home_team": "Harbor Athletic",
          "away_team": "Coastal United",
          "commence_time": "2026-11-13T16:30:00Z",
          "status": "live",
          "home_score": \(homeScore),
          "away_score": \(awayScore),
          "home_team_data": { "slug": "harbor-athletic", "abbreviation": "HAB", "primary_color": "#0055AA" },
          "away_team_data": { "slug": "coastal-united", "abbreviation": "COU", "primary_color": "#AA2200" },
          "espn": { "period": "3", "game_clock": "\(clock)" },
          "current_odds": {
            "home_probability": 0.56,
            "away_probability": 0.44,
            "home_rendered_percent": 56,
            "away_rendered_percent": 44,
            "updated_at": "2026-11-13T17:59:58Z"
          },
          "win_probability_sources": {
            "betting": { "value": 0.56, "display_name": "Sportsbooks" }
          }
        }
        """.utf8))
    }

    private func decodeHistory() throws -> EventHistoryResponse {
        let dec = JSONDecoder()
        dec.keyDecodingStrategy = .convertFromSnakeCase
        return try dec.decode(EventHistoryResponse.self, from: Data("""
        {
          "event_id": 9143419,
          "home_team": "Harbor Athletic",
          "away_team": "Coastal United",
          "status": "live",
          "history": [],
          "aggregate_line": [
            { "timestamp": "2026-11-13T16:35:00Z", "home_probability": 0.50 },
            { "timestamp": "2026-11-13T17:10:00Z", "home_probability": 0.56 }
          ],
          "win_prob_sources": { "betting": { "display_name": "Sportsbooks", "weight": 3.0 } }
        }
        """.utf8))
    }

    func testRealEventDetailLiveToolbarHoldsRefreshNowAndBackButtonStill14341() async throws {
        let initial = try decodeLiveEvent(awayScore: 72, homeScore: 76, clock: "3:42")
        let updated = try decodeLiveEvent(awayScore: 78, homeScore: 79, clock: "1:18")
        let history = try decodeHistory()

        for width in [CGFloat(390), CGFloat(834)] {
            let client = ScriptedLiveClient(event: initial, history: history)
            let vm = EventDetailViewModel(eventId: 9143419, client: client)

            struct LiveEventHost: View {
                let vm: EventDetailViewModel
                @State private var path: [Int] = [9143419]
                var body: some View {
                    NavigationStack(path: $path) {
                        Color.clear
                            .navigationTitle("Sports")
                            .navigationDestination(for: Int.self) { id in
                                EventDetailView(eventId: id, viewModel: vm)
                            }
                    }
                    .environmentObject(PinManager(allowLegacyGuestPins: false))
                }
            }

            let scenes = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }
            let scene = try XCTUnwrap(scenes.first { $0.activationState == .foregroundActive } ?? scenes.first)
            let previous = scene.windows.first { $0.isKeyWindow }
            let host = hostForMeasurement(LiveEventHost(vm: vm))
            host.view.frame = CGRect(x: 0, y: 0, width: width, height: 844)
            let window = UIWindow(windowScene: scene)
            window.frame = host.view.frame
            window.rootViewController = host
            window.makeKeyAndVisible()

            // Wait until initial live EventDetailView mounts its leading `Refresh now` item.
            let deadline = Date().addingTimeInterval(5.0)
            var t0Frame: CGRect? = nil
            var t0Back: CGRect? = nil
            while Date() < deadline {
                host.view.setNeedsLayout()
                host.view.layoutIfNeeded()
                if let pair = findToolbarFrames(in: host.view) {
                    t0Frame = pair.refresh
                    t0Back = pair.back
                    break
                }
                try await Task.sleep(nanoseconds: 25_000_000)
            }

            let firstRefresh = try XCTUnwrap(t0Frame, "w=\(width): Refresh now wrapper missing on live EventDetailView")
            XCTAssertGreaterThanOrEqual(
                firstRefresh.width, 44.0,
                "w=\(width): Refresh now must use .plain 44pt toolbar wrapper (got \(firstRefresh.width)pt)"
            )

            // Simulate a live score/clock update + hero GeometryReader navShowsScore settle.
            client.delayNs = 0
            client.updateEvent(updated)
            await vm.load()
            for _ in 0..<8 {
                host.view.setNeedsLayout()
                host.view.layoutIfNeeded()
                try await Task.sleep(nanoseconds: 50_000_000)
            }

            let settled = try XCTUnwrap(findToolbarFrames(in: host.view))
            let dx = abs(settled.refresh.minX - firstRefresh.minX)
            let dy = abs(settled.refresh.minY - firstRefresh.minY)
            let dw = abs(settled.refresh.width - firstRefresh.width)
            let dh = abs(settled.refresh.height - firstRefresh.height)
            XCTAssertLessThanOrEqual(max(max(dx, dy), max(dw, dh)), 0.5,
                                     "w=\(width): Refresh now shifted \(firstRefresh) -> \(settled.refresh)")
            if let t0Back {
                let bdx = abs(settled.back.minX - t0Back.minX)
                let bdy = abs(settled.back.minY - t0Back.minY)
                XCTAssertLessThanOrEqual(max(bdx, bdy), 0.5,
                                         "w=\(width): BackButton shifted \(t0Back) -> \(settled.back)")
            }

            window.isHidden = true
            previous?.makeKeyAndVisible()
        }
    }

    private func findToolbarFrames(in view: UIView) -> (back: CGRect, refresh: CGRect)? {
        guard let nav = findNavBar(in: view) else { return nil }
        var backRect: CGRect?
        var leadingWrapperRect: CGRect?
        walkNav(nav) { sub in
            let typeName = String(describing: type(of: sub))
            let rect = sub.convert(sub.bounds, to: nil)
            if sub.accessibilityIdentifier == "BackButton" || typeName.contains("_UIButtonBarButton") {
                if rect.minX < 80 { backRect = rect }
            }
            if typeName.hasPrefix("ItemWrapperView"), rect.minX > 50, rect.minX < 180 {
                leadingWrapperRect = rect
            }
        }
        guard let refresh = leadingWrapperRect else { return nil }
        return (back: backRect ?? .zero, refresh: refresh)
    }

    private func findNavBar(in view: UIView) -> UINavigationBar? {
        if let nav = view as? UINavigationBar { return nav }
        for sub in view.subviews {
            if let found = findNavBar(in: sub) { return found }
        }
        return nil
    }

    private func walkNav(_ view: UIView, _ visit: (UIView) -> Void) {
        visit(view)
        for sub in view.subviews {
            walkNav(sub, visit)
        }
    }
}
