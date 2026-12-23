import Combine
import SwiftUI
import UIKit
import XCTest
@testable import Bain_Luck

/// #14341 ("Screens hold still"): Game page layout-stability tests.
///
/// Proves both empirical late-arrival defects fixed on `EventSportHeadlineCard12472`
/// and `OddsChartView`:
/// 1. On a live game, stripping `sourceMark` when an SSE price frame / provisional
///    preview arrives must not shift `ekg-heartbeat-button` horizontally (`dx = 30pt`
///    before) or shrink `topBar` vertically (`dy = 3.7–3.8pt` across every row below).
/// 2. On cold open with known blend sources, `OddsChartView` (`vm.loading == true`)
///    must hold the same vertical height once `vm.history` lands (`expectsLegendWhileLoading`).
@MainActor
final class GamePageHoldsStill14341Tests: XCTestCase {

    private let fixedNow = ISO8601DateFormatter().date(from: "2026-11-13T18:00:00Z")!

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

    private func decodeEvent(_ json: String) throws -> EventDetail {
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        return try decoder.decode(EventDetail.self, from: Data(json.utf8))
    }

    private func decodeHistory(_ json: String) throws -> EventHistoryResponse {
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        return try decoder.decode(EventHistoryResponse.self, from: Data(json.utf8))
    }

    private func nbaLiveEvent(includeSourceMark: Bool) throws -> EventDetail {
        let markJSON = includeSourceMark ? """
          ,"source_mark": {
            "state": "blend",
            "sources": [
              { "key": "kalshi", "name": "Kalshi", "probability": 0.585, "observed_at": "2026-11-13T17:59:30Z" },
              { "key": "polymarket", "name": "Polymarket", "probability": 0.59, "observed_at": "2026-11-13T17:59:20Z" },
              { "key": "betting", "name": "Sportsbooks", "probability": 0.59, "count": 5, "observed_at": "2026-11-13T17:59:10Z" }
            ]
          }
        """ : ""
        return try decodeEvent("""
        {
          "id": 9143411,
          "sport": "basketball_nba",
          "home_team": "Oklahoma City Thunder",
          "away_team": "Brooklyn Nets",
          "commence_time": "2026-11-13T16:30:00Z",
          "status": "live",
          "home_score": 79,
          "away_score": 84,
          "home_team_data": { "slug": "oklahoma-city-thunder", "abbreviation": "OKC", "primary_color": "#007AC1", "record": "9-2" },
          "away_team_data": { "slug": "brooklyn-nets", "abbreviation": "BKN", "primary_color": "#111111", "record": "4-7" },
          "current_odds": {
            "home_probability": 0.537,
            "away_probability": 0.463,
            "home_rendered_percent": 54,
            "away_rendered_percent": 46,
            "projected_home_score": 112.0,
            "projected_away_score": 110.0,
            "updated_at": "2026-11-13T17:59:58Z"
          },
          "prematch_odds": {
            "home_probability": 0.82,
            "away_probability": 0.18,
            "home_rendered_percent": 82,
            "away_rendered_percent": 18,
            "projected_home_score": 118.0,
            "projected_away_score": 106.0,
            "source": "kalshi"
          },
          "hero_probability": 0.537,
          "hero_probability_away": 0.463,
          "hero_probability_source": "blend",
          "hero_probability_observed_at": "2026-11-13T17:59:58Z",
          "espn": { "period": "Q3", "game_clock": "1:28" },
          "win_probability_sources": {
            "betting": { "value": 0.54, "display_name": "Sportsbooks" },
            "kalshi": { "value": 0.535, "display_name": "Kalshi" },
            "polymarket": { "value": 0.537, "display_name": "Polymarket" }
          }
          \(markJSON)
        }
        """)
    }

    private func activeEkgTracker() -> EkgTracker {
        let obs = EkgTracker.Observation(
            eventId: 9143411,
            transportOpen: true,
            confirmedAt: fixedNow.addingTimeInterval(-1),
            priceObservedAt: fixedNow.addingTimeInterval(-1),
            activityAt: fixedNow.addingTimeInterval(-1)
        )
        let primed = EkgTracker().stepped(obs, now: fixedNow.addingTimeInterval(-2))
        let obs2 = EkgTracker.Observation(
            eventId: 9143411,
            transportOpen: true,
            confirmedAt: fixedNow,
            priceObservedAt: fixedNow,
            activityAt: fixedNow
        )
        return primed.stepped(obs2, now: fixedNow)
    }

    private func headlineCardView(
        includeSourceMark: Bool,
        activeEkg: Bool,
        size: DynamicTypeSize = .large
    ) throws -> some View {
        let event = try nbaLiveEvent(includeSourceMark: includeSourceMark)
        let model = EventSportHeadlines12472.resolve(
            event: event,
            awayFullName: event.awayTeam,
            homeFullName: event.homeTeam,
            liveStatusText: "Q3 1:28",
            hasScore: true,
            numberStreams: true,
            ladderHome: 112.0,
            ladderAway: 110.0,
            gameMarkets: nil,
            now: fixedNow
        )
        return EventSportHeadlineCard12472(
            model: model,
            colors: (away: .black, home: .blue),
            ekgTracker: activeEkg ? activeEkgTracker() : .empty,
            liveUpdateStatus: .live,
            displayAsOf: fixedNow,
            updateStream: LiveUpdateStream(),
            showUpdateStream: .constant(false),
            showProbabilityDetails: .constant(false),
            priceStreamingEligible: true,
            lastReceivedAt: fixedNow,
            confirmedAt: fixedNow,
            revealForecast: nil
        )
        .padding(.horizontal, 16)
        .frame(width: 390)
        .environment(\.dynamicTypeSize, size)
    }

    private func renderedHeight<V: View>(_ view: V, size: DynamicTypeSize = .large) throws -> CGFloat {
        let renderer = rendererForMeasurement(view, at: size)
        renderer.scale = 3
        let image = try XCTUnwrap(renderer.uiImage)
        return image.size.height
    }

    private func elementFrame(identifier: String, labelPrefix: String? = nil, in root: NSObject) -> CGRect? {
        let ident = (root as? UIAccessibilityIdentification)?.accessibilityIdentifier
            ?? {
                let sel = NSSelectorFromString("accessibilityIdentifier")
                guard root.responds(to: sel) else { return nil }
                return root.perform(sel)?.takeUnretainedValue() as? String
            }()
        let matchesIdent = (ident == identifier)
        let matchesLabel = labelPrefix.flatMap { prefix in
            root.accessibilityLabel?.hasPrefix(prefix) == true
        } ?? false
        if matchesIdent || matchesLabel {
            let frame = (root as? UIView).map { $0.convert($0.bounds, to: nil) } ?? root.accessibilityFrame
            if !frame.isEmpty {
                return frame
            }
        }
        var children: [NSObject] = []
        if let elements = root.accessibilityElements as? [NSObject] { children += elements }
        let count = root.accessibilityElementCount()
        if count != NSNotFound, count > 0 {
            children += (0..<count).compactMap { root.accessibilityElement(at: $0) as? NSObject }
        }
        if let view = root as? UIView { children += view.subviews }
        for child in children {
            if let found = elementFrame(identifier: identifier, labelPrefix: labelPrefix, in: child) {
                return found
            }
        }
        return nil
    }

    private func hostInWindow<V: View>(_ view: V) async throws -> (host: UIViewController, window: UIWindow, previous: UIWindow?) {
        let deadline = Date().addingTimeInterval(5)
        func findScene() -> UIWindowScene? {
            let scenes = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }
            return scenes.first { $0.activationState == .foregroundActive }
                ?? scenes.first { $0.activationState == .foregroundInactive }
                ?? scenes.first
        }
        while findScene() == nil && Date() < deadline {
            try await Task.sleep(nanoseconds: 50_000_000)
        }
        let scene = try XCTUnwrap(findScene(), "Requires foreground UIWindowScene")
        let previous = scene.windows.first { $0.isKeyWindow }
        let host = hostForMeasurement(
            NavigationStack {
                view
            }
            .environment(\.scenePhase, .active)
            .environment(\.colorScheme, .light)
        )
        host.view.frame = CGRect(x: 0, y: 0, width: 390, height: 844)
        let window = UIWindow(windowScene: scene)
        window.frame = host.view.frame
        window.rootViewController = host
        window.makeKeyAndVisible()
        for _ in 0..<6 {
            host.view.setNeedsLayout()
            host.view.layoutIfNeeded()
            try await Task.sleep(nanoseconds: 30_000_000)
        }
        return (host, window, previous)
    }

    func testLiveHeadlineHoldsStillAcrossSourceMarkAndEkgTransitions14341() async throws {
        // 1. Height invariants at both default (.large) and expanded (.xxxLarge) across all 4 states
        for size in [DynamicTypeSize.large, .xxxLarge] {
            let hBoth = try renderedHeight(try headlineCardView(includeSourceMark: true, activeEkg: true, size: size), size: size)
            let hEkgOnly = try renderedHeight(try headlineCardView(includeSourceMark: false, activeEkg: true, size: size), size: size)
            let hMarkOnly = try renderedHeight(try headlineCardView(includeSourceMark: true, activeEkg: false, size: size), size: size)
            let hNeither = try renderedHeight(try headlineCardView(includeSourceMark: false, activeEkg: false, size: size), size: size)

            XCTAssertEqual(hBoth, hEkgOnly, accuracy: 0.5, "Headline height jumped at \(size) when sourceMark cleared")
            XCTAssertEqual(hBoth, hMarkOnly, accuracy: 0.5, "Headline height jumped at \(size) when EKG transitioned")
            XCTAssertEqual(hBoth, hNeither, accuracy: 0.5, "Headline height jumped at \(size) when both trailing controls toggled")
        }

        // 2. Hosted frame coordinates on Simulator window: ekg-heartbeat-button and team rows stay stationary
        let s1 = try await hostInWindow(try headlineCardView(includeSourceMark: true, activeEkg: true, size: .large))
        let ekgBefore = try XCTUnwrap(elementFrame(identifier: "ekg-heartbeat-button", labelPrefix: "Markets reporting:", in: s1.host.view))
        let awayBefore = try XCTUnwrap(elementFrame(identifier: "headline-12472-away-team-link", labelPrefix: "Brooklyn Nets", in: s1.host.view))
        let homeBefore = try XCTUnwrap(elementFrame(identifier: "headline-12472-home-team-link", labelPrefix: "Oklahoma City Thunder", in: s1.host.view))
        let pregameBefore = try XCTUnwrap(elementFrame(identifier: "headline-12472-pregame-summary", labelPrefix: "Pregame,", in: s1.host.view))
        XCTAssertNotNil(elementFrame(identifier: "source-mark-12581", labelPrefix: "Where this number comes from", in: s1.host.view))
        s1.window.isHidden = true
        s1.previous?.makeKeyAndVisible()

        let s2 = try await hostInWindow(try headlineCardView(includeSourceMark: false, activeEkg: true, size: .large))
        let ekgAfter = try XCTUnwrap(elementFrame(identifier: "ekg-heartbeat-button", labelPrefix: "Markets reporting:", in: s2.host.view))
        let awayAfter = try XCTUnwrap(elementFrame(identifier: "headline-12472-away-team-link", labelPrefix: "Brooklyn Nets", in: s2.host.view))
        let homeAfter = try XCTUnwrap(elementFrame(identifier: "headline-12472-home-team-link", labelPrefix: "Oklahoma City Thunder", in: s2.host.view))
        let pregameAfter = try XCTUnwrap(elementFrame(identifier: "headline-12472-pregame-summary", labelPrefix: "Pregame,", in: s2.host.view))
        XCTAssertNil(elementFrame(identifier: "source-mark-12581", labelPrefix: "Where this number comes from", in: s2.host.view), "Cleared sourceMark must not expose a tappable/accessibility element")
        s2.window.isHidden = true
        s2.previous?.makeKeyAndVisible()

        XCTAssertEqual(ekgBefore.minX, ekgAfter.minX, accuracy: 0.5, "ekg-heartbeat-button shifted horizontally (was 30pt)")
        XCTAssertEqual(ekgBefore.minY, ekgAfter.minY, accuracy: 0.5, "ekg-heartbeat-button shifted vertically")
        XCTAssertEqual(awayBefore.minY, awayAfter.minY, accuracy: 0.5, "Away row shifted vertically")
        XCTAssertEqual(homeBefore.minY, homeAfter.minY, accuracy: 0.5, "Home row shifted vertically")
        XCTAssertEqual(pregameBefore.minY, pregameAfter.minY, accuracy: 0.5, "Pregame summary shifted vertically")
    }

    func testOddsChartLoadingToLoadedHoldsStillWhenLegendExpected14341() throws {
        let loadingChart = OddsChartView(
            eventId: 9143411,
            commenceTime: "2026-11-13T16:30:00Z",
            status: "live",
            homeTeamName: "Oklahoma City Thunder",
            awayTeamName: "Brooklyn Nets",
            homeTeamAbbrev: "OKC",
            awayTeamAbbrev: "BKN",
            sportKey: "basketball_nba",
            servedHomeProbability: 0.537,
            servedAwayProbability: 0.463,
            preloadedHistory: nil,
            preloadedHistoryGeneration: 0,
            expectsLegendWhileLoading: true
        )
        .frame(width: 390)

        let loadedHistory = try decodeHistory("""
        {
          "event_id": 9143411,
          "home_team": "Oklahoma City Thunder",
          "away_team": "Brooklyn Nets",
          "status": "live",
          "history": [],
          "aggregate_line": [
            { "timestamp": "2026-11-13T16:35:00Z", "home_probability": 0.78 },
            { "timestamp": "2026-11-13T17:58:00Z", "home_probability": 0.537 }
          ],
          "win_prob_history": {
            "betting": [
              { "timestamp": "2026-11-13T16:35:00Z", "home_probability": 0.79 },
              { "timestamp": "2026-11-13T17:58:00Z", "home_probability": 0.54 }
            ],
            "kalshi": [
              { "timestamp": "2026-11-13T16:35:00Z", "home_probability": 0.76 },
              { "timestamp": "2026-11-13T17:58:00Z", "home_probability": 0.535 }
            ]
          },
          "win_prob_sources": {
            "betting": { "display_name": "Sportsbooks", "weight": 3.0 },
            "kalshi": { "display_name": "Kalshi", "weight": 0.8 }
          }
        }
        """)

        let loadedChart = OddsChartView(
            eventId: 9143411,
            commenceTime: "2026-11-13T16:30:00Z",
            status: "live",
            homeTeamName: "Oklahoma City Thunder",
            awayTeamName: "Brooklyn Nets",
            homeTeamAbbrev: "OKC",
            awayTeamAbbrev: "BKN",
            sportKey: "basketball_nba",
            servedHomeProbability: 0.537,
            servedAwayProbability: 0.463,
            preloadedHistory: loadedHistory,
            preloadedHistoryGeneration: 1,
            expectsLegendWhileLoading: true
        )
        .frame(width: 390)

        for size in [DynamicTypeSize.large, .xxxLarge] {
            let loadingH = try renderedHeight(loadingChart, size: size)
            let loadedH = try renderedHeight(loadedChart, size: size)
            XCTAssertEqual(loadingH, loadedH, accuracy: 1.0,
                           "OddsChartView jumped from loading (\(loadingH)pt) to loaded (\(loadedH)pt) at \(size)")
        }
    }

    func testSoccerThreeLineOddsChartLoadingToLoadedHoldsStill14341() throws {
        // Synthetic 3-way soccer match matching EventDetailView's loading-to-loaded transition:
        // EventDetailView previously gated `expectsLegendWhileLoading` on `drawProbability == nil`,
        // leaving 0pt while `vm.loading == true`, then jumping ~23.3pt downward when `vm.history`
        // arrived and rendered `SoccerThreeLineLegendView211A`.
        let soccerEvent = try decodeEvent("""
        {
          "id": 9143412,
          "sport": "soccer_spain_la_liga",
          "home_team": "Harbor Athletic",
          "away_team": "Coastal United",
          "commence_time": "2026-11-13T16:30:00Z",
          "status": "completed",
          "home_score": 2,
          "away_score": 2,
          "home_team_data": { "slug": "harbor-athletic", "abbreviation": "HAB", "primary_color": "#0055AA" },
          "away_team_data": { "slug": "coastal-united", "abbreviation": "COU", "primary_color": "#AA2200" },
          "current_odds": {
            "home_probability": 0.0,
            "away_probability": 0.0,
            "draw_probability": 1.0
          },
          "prematch_odds": {
            "home_probability": 0.72,
            "away_probability": 0.10,
            "draw_probability": 0.18
          },
          "win_probability_sources": {
            "betting": { "value": 0.72, "display_name": "Sportsbooks" },
            "kalshi": { "value": 0.70, "display_name": "Kalshi" }
          }
        }
        """)

        let expectation = EventDetailView.loadingChartLegendExpectation14341(for: soccerEvent)
        XCTAssertTrue(expectation.threeLineSoccer)
        XCTAssertFalse(expectation.blendSources)

        let nbaExpectation = EventDetailView.loadingChartLegendExpectation14341(
            for: try nbaLiveEvent(includeSourceMark: false)
        )
        XCTAssertTrue(nbaExpectation.blendSources)
        XCTAssertFalse(nbaExpectation.threeLineSoccer)

        let loadingChart = OddsChartView(
            eventId: soccerEvent.id,
            commenceTime: soccerEvent.commenceTime,
            status: soccerEvent.status,
            homeTeamName: soccerEvent.homeTeam,
            awayTeamName: soccerEvent.awayTeam,
            homeTeamAbbrev: soccerEvent.homeTeamData?.abbreviation,
            awayTeamAbbrev: soccerEvent.awayTeamData?.abbreviation,
            sportKey: soccerEvent.sport,
            servedHomeProbability: soccerEvent.currentOdds?.homeProbability,
            servedAwayProbability: soccerEvent.currentOdds?.awayProbability,
            preloadedHistory: nil,
            preloadedHistoryGeneration: 0,
            expectsLegendWhileLoading: expectation.blendSources,
            expectsThreeLineLegendWhileLoading: expectation.threeLineSoccer
        )
        .frame(width: 390)

        let loadedHistory = try decodeHistory("""
        {
          "event_id": 9143412,
          "home_team": "Harbor Athletic",
          "away_team": "Coastal United",
          "status": "completed",
          "history": [],
          "aggregate_line": [
            { "timestamp": "2026-11-13T16:35:00Z", "home_probability": 0.72, "away_probability": 0.10, "draw_probability": 0.18 },
            { "timestamp": "2026-11-13T18:10:00Z", "home_probability": 0.35, "away_probability": 0.25, "draw_probability": 0.40 }
          ],
          "win_prob_history": {
            "betting": [
              { "timestamp": "2026-11-13T16:35:00Z", "home_probability": 0.72, "away_probability": 0.10, "draw_probability": 0.18 },
              { "timestamp": "2026-11-13T18:10:00Z", "home_probability": 0.35, "away_probability": 0.25, "draw_probability": 0.40 }
            ],
            "kalshi": [
              { "timestamp": "2026-11-13T16:35:00Z", "home_probability": 0.70, "away_probability": 0.11, "draw_probability": 0.19 },
              { "timestamp": "2026-11-13T18:10:00Z", "home_probability": 0.36, "away_probability": 0.24, "draw_probability": 0.40 }
            ]
          },
          "win_prob_sources": {
            "betting": { "display_name": "Sportsbooks", "weight": 3.0 },
            "kalshi": { "display_name": "Kalshi", "weight": 0.8 }
          }
        }
        """)

        let loadedChart = OddsChartView(
            eventId: soccerEvent.id,
            commenceTime: soccerEvent.commenceTime,
            status: soccerEvent.status,
            homeTeamName: soccerEvent.homeTeam,
            awayTeamName: soccerEvent.awayTeam,
            homeTeamAbbrev: soccerEvent.homeTeamData?.abbreviation,
            awayTeamAbbrev: soccerEvent.awayTeamData?.abbreviation,
            sportKey: soccerEvent.sport,
            servedHomeProbability: soccerEvent.currentOdds?.homeProbability,
            servedAwayProbability: soccerEvent.currentOdds?.awayProbability,
            preloadedHistory: loadedHistory,
            preloadedHistoryGeneration: 1,
            expectsLegendWhileLoading: expectation.blendSources,
            expectsThreeLineLegendWhileLoading: expectation.threeLineSoccer
        )
        .frame(width: 390)

        for size in [DynamicTypeSize.large, .xxxLarge] {
            let loadingH = try renderedHeight(loadingChart, size: size)
            let loadedH = try renderedHeight(loadedChart, size: size)
            XCTAssertEqual(loadingH, loadedH, accuracy: 1.0,
                           "3-way soccer OddsChartView jumped from loading (\(loadingH)pt) to loaded (\(loadedH)pt) at \(size)")
        }
    }

    func testHeadlineCardCrestHidesTransientBadgeLettersFromAX14341() async throws {
        // When team crests are uncached on cold open, `TeamLogoView.initialsFallback`
        // paints an abbreviation badge (e.g. "HAB", "COU", "ATM") right next to
        // the team name. Without `.accessibilityHidden(true)` on the decorative crest,
        // those transient badge letters leak into VoiceOver / XCUITest and disappear once
        // the image loads (colliding with chart gutter keys like "ATM#1" in #14341).
        let noSlugEvent = try decodeEvent("""
        {
          "id": 9143413,
          "sport": "soccer_spain_la_liga",
          "home_team": "Harbor Athletic",
          "away_team": "Coastal United",
          "commence_time": "2026-11-13T16:30:00Z",
          "status": "completed",
          "home_score": 1,
          "away_score": 1,
          "home_team_data": { "abbreviation": "HAB", "primary_color": "#0055AA" },
          "away_team_data": { "abbreviation": "COU", "primary_color": "#AA2200" },
          "prematch_odds": { "home_probability": 0.50, "away_probability": 0.25, "draw_probability": 0.25 }
        }
        """)
        let model = EventSportHeadlines12472.resolve(
            event: noSlugEvent,
            awayFullName: noSlugEvent.awayTeam,
            homeFullName: noSlugEvent.homeTeam,
            liveStatusText: "Final",
            hasScore: true,
            numberStreams: false,
            ladderHome: nil,
            ladderAway: nil,
            gameMarkets: nil,
            now: fixedNow
        )
        let card = EventSportHeadlineCard12472(
            model: model,
            colors: (away: .red, home: .blue),
            ekgTracker: .empty,
            liveUpdateStatus: .hidden,
            displayAsOf: nil,
            updateStream: LiveUpdateStream(),
            showUpdateStream: .constant(false),
            showProbabilityDetails: .constant(false),
            priceStreamingEligible: false,
            lastReceivedAt: nil,
            confirmedAt: nil,
            revealForecast: nil
        )
        .padding(.horizontal, 16)
        .frame(width: 390)

        let hosted = try await hostInWindow(card)
        defer {
            hosted.window.isHidden = true
            hosted.previous?.makeKeyAndVisible()
        }
        let strings = DailyGameAXTreeCall227.collectScrollAwareStrings(in: hosted.host)
        XCTAssertFalse(
            strings.contains { $0.contains("HAB") || $0.contains("COU") },
            "Decorative crest badge letters leaked into headline AX strings: \(strings)"
        )
    }

    func testRenderLiveHeadlineBeforeAndAfterSourceMark390LightDark14341() throws {
        let outDir = URL(fileURLWithPath: "/tmp/renders_14341", isDirectory: true)
        try FileManager.default.createDirectory(at: outDir, withIntermediateDirectories: true)

        let configs: [(name: String, size: DynamicTypeSize, scheme: ColorScheme)] = [
            ("large-light", .large, .light),
            ("large-dark", .large, .dark),
            ("xxxLarge-light", .xxxLarge, .light),
            ("xxxLarge-dark", .xxxLarge, .dark),
        ]

        for cfg in configs {
            let beforeView = try headlineCardView(includeSourceMark: true, activeEkg: true, size: cfg.size)
                .padding(.vertical, 12)
                .background(cfg.scheme == .dark ? Color.black : Color(uiColor: .systemGroupedBackground))
                .environment(\.colorScheme, cfg.scheme)
            let afterView = try headlineCardView(includeSourceMark: false, activeEkg: true, size: cfg.size)
                .padding(.vertical, 12)
                .background(cfg.scheme == .dark ? Color.black : Color(uiColor: .systemGroupedBackground))
                .environment(\.colorScheme, cfg.scheme)

            let r1 = rendererForMeasurement(beforeView, at: cfg.size)
            r1.scale = 3
            let img1 = try XCTUnwrap(r1.uiImage)
            let png1 = try XCTUnwrap(img1.pngData())
            try png1.write(to: outDir.appendingPathComponent("after-14341-before-clear-\(cfg.name)-390.png"))

            let r2 = rendererForMeasurement(afterView, at: cfg.size)
            r2.scale = 3
            let img2 = try XCTUnwrap(r2.uiImage)
            let png2 = try XCTUnwrap(img2.pngData())
            try png2.write(to: outDir.appendingPathComponent("after-14341-after-clear-\(cfg.name)-390.png"))

            XCTAssertEqual(img1.size.width, img2.size.width, accuracy: 0.5, "Width drifted for \(cfg.name)")
            XCTAssertEqual(img1.size.height, img2.size.height, accuracy: 0.5, "Height drifted for \(cfg.name)")
        }
    }

    func testLiveHeadlineHoldsStillWhenEkgActivatesBesideSourceMark14341() async throws {
        // 1. SourceMark present, priceStreamingEligible flips false -> true (real t=0s -> t=1s SSE arrival):
        // ekgButton (40pt + 2pt spacing = 42pt) must not shift source-mark-12581 horizontally!
        let event = try nbaLiveEvent(includeSourceMark: true)
        let beforeModel = EventSportHeadlines12472.resolve(
            event: event,
            awayFullName: event.awayTeam,
            homeFullName: event.homeTeam,
            liveStatusText: "Q3 1:28",
            hasScore: true,
            numberStreams: false,
            ladderHome: 112.0,
            ladderAway: 110.0,
            gameMarkets: nil,
            now: fixedNow
        )
        let beforeCard = EventSportHeadlineCard12472(
            model: beforeModel,
            colors: (away: .black, home: .blue),
            ekgTracker: .empty,
            liveUpdateStatus: .awaitingUpdate,
            displayAsOf: fixedNow,
            updateStream: LiveUpdateStream(),
            showUpdateStream: .constant(false),
            showProbabilityDetails: .constant(false),
            priceStreamingEligible: false,
            lastReceivedAt: nil,
            confirmedAt: nil,
            revealForecast: nil
        )
        .padding(.horizontal, 16)
        .frame(width: 390)
        .environment(\.dynamicTypeSize, .large)

        let afterCard = try headlineCardView(includeSourceMark: true, activeEkg: true, size: .large)

        let s1 = try await hostInWindow(beforeCard)
        let markBefore = try XCTUnwrap(elementFrame(identifier: "source-mark-12581", labelPrefix: "Where this number comes from", in: s1.host.view))
        let awayBefore = try XCTUnwrap(elementFrame(identifier: "headline-12472-away-team-link", labelPrefix: "Brooklyn Nets", in: s1.host.view))
        s1.window.isHidden = true
        s1.previous?.makeKeyAndVisible()

        let s2 = try await hostInWindow(afterCard)
        let markAfter = try XCTUnwrap(elementFrame(identifier: "source-mark-12581", labelPrefix: "Where this number comes from", in: s2.host.view))
        let awayAfter = try XCTUnwrap(elementFrame(identifier: "headline-12472-away-team-link", labelPrefix: "Brooklyn Nets", in: s2.host.view))
        s2.window.isHidden = true
        s2.previous?.makeKeyAndVisible()

        XCTAssertEqual(markBefore.minX, markAfter.minX, accuracy: 0.5, "source-mark-12581 shifted horizontally when EKG became active (was 42pt)")
        XCTAssertEqual(awayBefore.minY, awayAfter.minY, accuracy: 0.5, "Away row shifted vertically when EKG became active")

        // 2. Same transition at .accessibility5 (stacksRowsVertically == true, left-aligned trailingControls):
        // without an EKG width reservation, source-mark-12581 shifts +42.0pt when ekgButton appears.
        let axBeforeCard = EventSportHeadlineCard12472(
            model: beforeModel,
            colors: (away: .black, home: .blue),
            ekgTracker: .empty,
            liveUpdateStatus: .awaitingUpdate,
            displayAsOf: fixedNow,
            updateStream: LiveUpdateStream(),
            showUpdateStream: .constant(false),
            showProbabilityDetails: .constant(false),
            priceStreamingEligible: false,
            lastReceivedAt: nil,
            confirmedAt: nil,
            revealForecast: nil
        )
        .padding(.horizontal, 16)
        .frame(width: 390)
        .environment(\.dynamicTypeSize, .accessibility5)

        let axAfterCard = try headlineCardView(includeSourceMark: true, activeEkg: true, size: .accessibility5)
            .environment(\.dynamicTypeSize, .accessibility5)

        let ax1 = try await hostInWindow(axBeforeCard)
        let axMarkBefore = try XCTUnwrap(elementFrame(identifier: "source-mark-12581", labelPrefix: "Where this number comes from", in: ax1.host.view))
        let axAwayBefore = try XCTUnwrap(elementFrame(identifier: "headline-12472-away-team-link", labelPrefix: "Brooklyn Nets", in: ax1.host.view))
        ax1.window.isHidden = true
        ax1.previous?.makeKeyAndVisible()

        let ax2 = try await hostInWindow(axAfterCard)
        let axMarkAfter = try XCTUnwrap(elementFrame(identifier: "source-mark-12581", labelPrefix: "Where this number comes from", in: ax2.host.view))
        let axAwayAfter = try XCTUnwrap(elementFrame(identifier: "headline-12472-away-team-link", labelPrefix: "Brooklyn Nets", in: ax2.host.view))
        ax2.window.isHidden = true
        ax2.previous?.makeKeyAndVisible()

        XCTAssertEqual(axMarkBefore.minX, axMarkAfter.minX, accuracy: 0.5, "AX5 source-mark-12581 shifted horizontally when EKG activated: \(axMarkBefore) -> \(axMarkAfter)")
        XCTAssertEqual(axAwayBefore.minY, axAwayAfter.minY, accuracy: 0.5, "AX5 away row shifted vertically when EKG activated")
    }

    func testLiveHeadlineHoldsScoreAndColumnsWhenProjectedScoreArrives14341() async throws {
        let baseNoProj = try decodeEvent("""
        {
          "id": 9143422,
          "sport": "basketball_nba",
          "home_team": "Oklahoma City Thunder",
          "away_team": "Brooklyn Nets",
          "commence_time": "2026-11-13T16:30:00Z",
          "status": "live",
          "home_score": 84,
          "away_score": 79,
          "home_team_data": { "slug": "oklahoma-city-thunder", "abbreviation": "OKC", "primary_color": "#007AC1", "record": "9-2" },
          "away_team_data": { "slug": "brooklyn-nets", "abbreviation": "BKN", "primary_color": "#111111", "record": "4-7" },
          "current_odds": {
            "home_probability": 0.572,
            "away_probability": 0.428
          },
          "prematch_odds": {
            "home_probability": 0.65,
            "away_probability": 0.35
          },
          "espn": { "period": "Q3", "game_clock": "1:28" },
          "source_mark": {
            "state": "blend",
            "sources": [
              { "key": "betting", "name": "Sportsbooks", "probability": 0.57 },
              { "key": "kalshi", "name": "Kalshi", "probability": 0.574 }
            ]
          }
        }
        """)
        let withProj = try decodeEvent("""
        {
          "id": 9143422,
          "sport": "basketball_nba",
          "home_team": "Oklahoma City Thunder",
          "away_team": "Brooklyn Nets",
          "commence_time": "2026-11-13T16:30:00Z",
          "status": "live",
          "home_score": 84,
          "away_score": 79,
          "home_team_data": { "slug": "oklahoma-city-thunder", "abbreviation": "OKC", "primary_color": "#007AC1", "record": "9-2" },
          "away_team_data": { "slug": "brooklyn-nets", "abbreviation": "BKN", "primary_color": "#111111", "record": "4-7" },
          "current_odds": {
            "home_probability": 0.572,
            "away_probability": 0.428,
            "projected_home_score": 112.0,
            "projected_away_score": 106.0
          },
          "prematch_odds": {
            "home_probability": 0.65,
            "away_probability": 0.35
          },
          "espn": { "period": "Q3", "game_clock": "1:28" },
          "source_mark": {
            "state": "blend",
            "sources": [
              { "key": "betting", "name": "Sportsbooks", "probability": 0.57 },
              { "key": "kalshi", "name": "Kalshi", "probability": 0.574 }
            ]
          }
        }
        """)

        func makeCard(_ ev: EventDetail, size: DynamicTypeSize) -> some View {
            let model = EventSportHeadlines12472.resolve(
                event: ev, awayFullName: ev.awayTeam, homeFullName: ev.homeTeam,
                liveStatusText: "Q3 1:28", hasScore: true, numberStreams: true,
                ladderHome: nil, ladderAway: nil, gameMarkets: nil, now: fixedNow
            )
            return EventSportHeadlineCard12472(
                model: model, colors: (away: .black, home: .blue),
                ekgTracker: activeEkgTracker(), liveUpdateStatus: .live, displayAsOf: fixedNow,
                updateStream: LiveUpdateStream(), showUpdateStream: .constant(false),
                showProbabilityDetails: .constant(false), priceStreamingEligible: true,
                lastReceivedAt: fixedNow, confirmedAt: fixedNow, revealForecast: nil
            )
            .padding(.horizontal, 16)
            .frame(width: 390)
            .environment(\.dynamicTypeSize, size)
        }

        for size in [DynamicTypeSize.large, .accessibility5] {
            let s1 = try await hostInWindow(makeCard(baseNoProj, size: size))
            let scoreBefore = try XCTUnwrap(elementFrame(identifier: "", labelPrefix: "Score 79", in: s1.host.view))
            let nowBefore = try XCTUnwrap(elementFrame(identifier: "", labelPrefix: "Now ", in: s1.host.view))
            s1.window.isHidden = true
            s1.previous?.makeKeyAndVisible()

            let s2 = try await hostInWindow(makeCard(withProj, size: size))
            let scoreAfter = try XCTUnwrap(elementFrame(identifier: "", labelPrefix: "Score 79", in: s2.host.view))
            let nowAfter = try XCTUnwrap(elementFrame(identifier: "", labelPrefix: "Now ", in: s2.host.view))
            s2.window.isHidden = true
            s2.previous?.makeKeyAndVisible()

            XCTAssertEqual(scoreBefore.minX, scoreAfter.minX, accuracy: 0.5, "Score X shifted when Proj. arrived at \(size): \(scoreBefore) -> \(scoreAfter)")
            XCTAssertEqual(scoreBefore.minY, scoreAfter.minY, accuracy: 0.5, "Score Y shifted when Proj. arrived at \(size): \(scoreBefore) -> \(scoreAfter)")
            XCTAssertEqual(nowBefore.minX, nowAfter.minX, accuracy: 0.5, "Now X shifted when Proj. arrived at \(size)")
        }
    }

    func testEventDetailToolbarHoldsRefreshAndBackStillDuringLiveTitleLoad14341() async throws {
        // Measure Refresh now (1.8pt) and back button / title bar alignment when vm.event loads
        // in-place inside an active pushed NavigationStack at phone (390) and iPad (834) widths.
        final class HostModel: ObservableObject {
            @Published var loaded = false
        }
        struct ToolbarTestHost: View {
            @ObservedObject var state: HostModel
            @State private var path: [Int] = [1]
            var body: some View {
                NavigationStack(path: $path) {
                    Color.clear
                        .navigationTitle("Bain Luck")
                        .navigationDestination(for: Int.self) { _ in
                            Color.clear
                                .navigationTitle(state.loaded ? "Brooklyn Nets at Oklahoma City Thunder" : "Game Details")
                                #if os(iOS)
                                .navigationBarTitleDisplayMode(.inline)
                                .toolbarBackground(Color.systemBackground, for: .navigationBar)
                                .toolbarBackground(.visible, for: .navigationBar)
                                #endif
                                .toolbar {
                                    #if os(iOS)
                                    ToolbarItem(placement: .principal) {
                                        ViewThatFits(in: .horizontal) {
                                            Text(state.loaded ? "Brooklyn Nets at Oklahoma City Thunder · Q3 1:28" : "Game Details").font(.headline).lineLimit(1)
                                            Text(state.loaded ? "BKN 84 - OKC 79" : "Game Details").font(.headline).lineLimit(1)
                                        }
                                    }
                                    #endif
                                    ToolbarItem(placement: .cancellationAction) {
                                        Button {} label: {
                                            Image(systemName: "arrow.clockwise")
                                                .font(.system(size: 13, weight: .medium))
                                                .frame(width: 22, height: 22)
                                        }
                                        .accessibilityLabel("Refresh now")
                                    }
                                    ToolbarItem(placement: .confirmationAction) {
                                        HStack(spacing: 4) {
                                            Image(systemName: "square.and.arrow.up").frame(width: 44, height: 44)
                                            Image(systemName: "pin").frame(width: 44, height: 44)
                                        }
                                    }
                                }
                        }
                }
            }
        }
        for width in [CGFloat(390), CGFloat(834)] {
            let model = HostModel()
            let scenes = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }
            let scene = try XCTUnwrap(scenes.first { $0.activationState == .foregroundActive } ?? scenes.first)
            let previous = scene.windows.first { $0.isKeyWindow }
            let host = hostForMeasurement(ToolbarTestHost(state: model).environment(\.scenePhase, .active))
            host.view.frame = CGRect(x: 0, y: 0, width: width, height: 844)
            let window = UIWindow(windowScene: scene)
            window.frame = host.view.frame
            window.rootViewController = host
            window.makeKeyAndVisible()
            for _ in 0..<8 {
                host.view.setNeedsLayout()
                host.view.layoutIfNeeded()
                try await Task.sleep(nanoseconds: 40_000_000)
            }
            let r1 = elementFrame(identifier: "", labelPrefix: "Refresh now", in: host.view)
            let b1 = elementFrame(identifier: "", labelPrefix: "Bain Luck", in: host.view)

            model.loaded = true
            for _ in 0..<8 {
                host.view.setNeedsLayout()
                host.view.layoutIfNeeded()
                try await Task.sleep(nanoseconds: 40_000_000)
            }
            let r2 = elementFrame(identifier: "", labelPrefix: "Refresh now", in: host.view)
            let b2 = elementFrame(identifier: "", labelPrefix: "Bain Luck", in: host.view)

            window.isHidden = true
            previous?.makeKeyAndVisible()

            if let r1, let r2 {
                XCTAssertEqual(r1.minX, r2.minX, accuracy: 0.5, "w=\(width) Refresh now X shifted: \(r1) -> \(r2)")
                XCTAssertEqual(r1.minY, r2.minY, accuracy: 0.5, "w=\(width) Refresh now Y shifted: \(r1) -> \(r2)")
            }
            if let b1, let b2 {
                XCTAssertEqual(b1.minX, b2.minX, accuracy: 0.5, "w=\(width) Bain Luck back X shifted: \(b1) -> \(b2)")
                XCTAssertEqual(b1.minY, b2.minY, accuracy: 0.5, "w=\(width) Bain Luck back Y shifted: \(b1) -> \(b2)")
            }
        }
    }

    func testSoccerDrawPricedWithoutThreeLineSeriesLoadingToLoaded14341() throws {
        let soccerEvent = try decodeEvent("""
        {
          "id": 9143414,
          "sport": "soccer_spain_la_liga",
          "home_team": "Harbor Athletic",
          "away_team": "Coastal United",
          "commence_time": "2026-11-13T16:30:00Z",
          "status": "live",
          "home_score": 1,
          "away_score": 1,
          "home_team_data": { "slug": "harbor-athletic", "abbreviation": "HAB", "primary_color": "#0055AA" },
          "away_team_data": { "slug": "coastal-united", "abbreviation": "COU", "primary_color": "#AA2200" },
          "current_odds": {
            "home_probability": 0.40,
            "away_probability": 0.30,
            "draw_probability": 0.30
          },
          "prematch_odds": {
            "home_probability": 0.50,
            "away_probability": 0.25,
            "draw_probability": 0.25
          },
          "win_probability_sources": {
            "betting": { "value": 0.40, "display_name": "Sportsbooks" },
            "kalshi": { "value": 0.41, "display_name": "Kalshi" }
          }
        }
        """)
        let expectation = EventDetailView.loadingChartLegendExpectation14341(for: soccerEvent)
        XCTAssertTrue(expectation.threeLineSoccer)

        func makeChart(history: EventHistoryResponse?, generation: Int) -> some View {
            OddsChartView(
                eventId: soccerEvent.id,
                commenceTime: soccerEvent.commenceTime,
                status: soccerEvent.status,
                homeTeamName: soccerEvent.homeTeam,
                awayTeamName: soccerEvent.awayTeam,
                homeTeamAbbrev: soccerEvent.homeTeamData?.abbreviation,
                awayTeamAbbrev: soccerEvent.awayTeamData?.abbreviation,
                sportKey: soccerEvent.sport,
                servedHomeProbability: soccerEvent.currentOdds?.homeProbability,
                servedAwayProbability: soccerEvent.currentOdds?.awayProbability,
                preloadedHistory: history,
                preloadedHistoryGeneration: generation,
                expectsLegendWhileLoading: expectation.blendSources,
                expectsThreeLineLegendWhileLoading: expectation.threeLineSoccer
            )
            .frame(width: 390)
        }

        // Case 1: Only one 3-way snapshot ("not enough to draw" emptyChartMessage;
        // SoccerThreeLineChart211A requires >= 2 points so soccerThreeLine == nil).
        let onePointSingleSourceHistory = try decodeHistory("""
        {
          "event_id": 9143414,
          "home_team": "Harbor Athletic",
          "away_team": "Coastal United",
          "status": "live",
          "history": [],
          "win_prob_history": {
            "kalshi": [
              { "timestamp": "2026-11-13T16:35:00Z", "home_probability": 0.50, "away_probability": 0.25, "draw_probability": 0.25 }
            ]
          },
          "win_prob_sources": {
            "kalshi": { "display_name": "Kalshi", "weight": 0.8 }
          }
        }
        """)

        // Case 2: Drawable 2-way single-source history (no draw_probability -> soccerThreeLine == nil,
        // chart draws one line with no legend row).
        let twoWaySingleSourceHistory = try decodeHistory("""
        {
          "event_id": 9143414,
          "home_team": "Harbor Athletic",
          "away_team": "Coastal United",
          "status": "live",
          "history": [],
          "win_prob_history": {
            "kalshi": [
              { "timestamp": "2026-11-13T16:35:00Z", "home_probability": 0.50 },
              { "timestamp": "2026-11-13T17:10:00Z", "home_probability": 0.42 }
            ]
          },
          "win_prob_sources": {
            "kalshi": { "display_name": "Kalshi", "weight": 0.8 }
          }
        }
        """)

        // Case 3: Drawable 2-way multi-source blend history (no draw_probability -> soccerThreeLine == nil,
        // chart draws "+ 2 sources" button row at 44pt min height).
        let twoWayBlendHistory = try decodeHistory("""
        {
          "event_id": 9143414,
          "home_team": "Harbor Athletic",
          "away_team": "Coastal United",
          "status": "live",
          "history": [],
          "aggregate_line": [
            { "timestamp": "2026-11-13T16:35:00Z", "home_probability": 0.50 },
            { "timestamp": "2026-11-13T17:10:00Z", "home_probability": 0.41 }
          ],
          "win_prob_history": {
            "betting": [
              { "timestamp": "2026-11-13T16:35:00Z", "home_probability": 0.50 },
              { "timestamp": "2026-11-13T17:10:00Z", "home_probability": 0.40 }
            ],
            "kalshi": [
              { "timestamp": "2026-11-13T16:35:00Z", "home_probability": 0.51 },
              { "timestamp": "2026-11-13T17:10:00Z", "home_probability": 0.42 }
            ]
          },
          "win_prob_sources": {
            "betting": { "display_name": "Sportsbooks", "weight": 3.0 },
            "kalshi": { "display_name": "Kalshi", "weight": 0.8 }
          }
        }
        """)

        // Case 4: Empty history (noReadings -> collapses to compact single-line note).
        let emptyHistory = try decodeHistory("""
        {
          "event_id": 9143414,
          "home_team": "Harbor Athletic",
          "away_team": "Coastal United",
          "status": "live",
          "history": []
        }
        """)

        for size in [DynamicTypeSize.large, .xxxLarge] {
            let loadingH = try renderedHeight(makeChart(history: nil, generation: 0), size: size)
            let onePointH = try renderedHeight(makeChart(history: onePointSingleSourceHistory, generation: 1), size: size)
            let twoWaySingleH = try renderedHeight(makeChart(history: twoWaySingleSourceHistory, generation: 1), size: size)
            let twoWayBlendH = try renderedHeight(makeChart(history: twoWayBlendHistory, generation: 1), size: size)
            let emptyH = try renderedHeight(makeChart(history: emptyHistory, generation: 1), size: size)

            print("MEASURE_14341_SOCCER_AFTER size=\(size) loading=\(loadingH) onePoint=\(onePointH) twoWaySingle=\(twoWaySingleH) twoWayBlend=\(twoWayBlendH) empty=\(emptyH)")

            // 1. "Not enough to draw" (1 snapshot, soccerThreeLine == nil && !chartIsDrawable):
            // Must hold still from loading.
            XCTAssertEqual(loadingH, onePointH, accuracy: 1.0,
                           "1-point 'not enough to draw' soccer chart jumped from loading (\(loadingH)pt) to loaded (\(onePointH)pt) at \(size)")

            // 2. Fallback / empty cases when history lacks a 3-way series on a draw-priced game:
            XCTAssertEqual(loadingH, twoWaySingleH, accuracy: 1.0,
                           "2-way single-source fallback jumped from loading (\(loadingH)pt) to loaded (\(twoWaySingleH)pt) at \(size)")
            XCTAssertEqual(loadingH, twoWayBlendH, accuracy: 1.0,
                           "2-way blend fallback jumped from loading (\(loadingH)pt) to loaded (\(twoWayBlendH)pt) at \(size)")
            XCTAssertLessThan(emptyH, 80.0, "Empty noReadings state collapses chart chrome under #3410")
        }
    }

    func testSoccerLegendCenteredVerticallyIn44ptRow15775() throws {
        // #15775 follow-up: the 3-line legend sits centered vertically inside its 44pt slot
        // (`alignment: .leading`), matching the vertical center of `+ N sources`.
        let legend = SoccerThreeLineLegendView211A(
            homeLabel: "Harbor",
            awayLabel: "Coastal",
            homeColor: .blue,
            awayColor: .red,
            rail: false
        )
        .frame(width: 390, alignment: .leading)
        .background(Color.white)

        let renderer = rendererForMeasurement(legend, at: .large)
        renderer.scale = 3
        let img = try XCTUnwrap(renderer.uiImage, "Expected rendered legend image")
        XCTAssertGreaterThanOrEqual(img.size.height, 45.5, "Expected 44pt slot plus 2pt top padding")

        guard let cgImage = img.cgImage, let data = cgImage.dataProvider?.data, let ptr = CFDataGetBytePtr(data) else {
            return XCTFail("Missing pixel data for legend render")
        }
        let width = cgImage.width
        let height = cgImage.height
        let bpp = cgImage.bitsPerPixel / 8
        let bpr = cgImage.bytesPerRow
        let scale = img.scale
        // Skip the 2pt top padding (`padding(.top, 2)`) to measure vertical ink bounds inside the 44pt row itself.
        let slotTopPx = Int((2.0 * scale).rounded())
        var minInkY = height
        var maxInkY = -1
        for y in slotTopPx..<height {
            for x in 0..<width {
                let offset = y * bpr + x * bpp
                let r = ptr[offset]
                let g = ptr[offset + 1]
                let b = ptr[offset + 2]
                if r < 245 || g < 245 || b < 245 {
                    if y < minInkY { minInkY = y }
                    if y > maxInkY { maxInkY = y }
                }
            }
        }
        XCTAssertLessThan(minInkY, maxInkY, "Expected legend ink pixels in rendered 44pt slot")
        let topMarginPt = CGFloat(minInkY - slotTopPx) / scale
        let bottomMarginPt = CGFloat((height - 1) - maxInkY) / scale
        let asymmetryPt = abs(topMarginPt - bottomMarginPt)
        XCTAssertLessThanOrEqual(
            asymmetryPt,
            3.5,
            "Legend row is not vertically centered in its 44pt slot: topMargin=\(topMarginPt)pt, bottomMargin=\(bottomMarginPt)pt"
        )
    }

    func testCall365HasPriceHistoryControlsSuppressionAndHoldsFullSeatWhenEmpty() throws {
        // 1. Begun game with has_price_history: false suppresses the chart seat & models link
        //    right from first paint (before /history arrives).
        let begunFalse = try decodeEvent("""
        {
          "id": 9143651,
          "sport": "americanfootball_nfl",
          "home_team": "Meadowlark Owls",
          "away_team": "Redwood Stags",
          "commence_time": "2026-11-13T16:00:00Z",
          "status": "completed",
          "home_score": 24,
          "away_score": 17,
          "has_price_history": false
        }
        """)
        XCTAssertEqual(begunFalse.hasPriceHistory, false)
        XCTAssertTrue(EventDetailView.shouldSuppressChartFromFirstPaint365(for: begunFalse, now: fixedNow))
        XCTAssertFalse(EventDetailView.hasAnyProbabilityEvidence(event: begunFalse, history: nil, now: fixedNow))

        // 2. Upcoming scheduled game with has_price_history: false keeps the pregame chart seat.
        let upcomingFalse = try decodeEvent("""
        {
          "id": 9143652,
          "sport": "americanfootball_nfl",
          "home_team": "Meadowlark Owls",
          "away_team": "Redwood Stags",
          "commence_time": "2026-11-13T21:00:00Z",
          "status": "scheduled",
          "has_price_history": false
        }
        """)
        XCTAssertEqual(upcomingFalse.hasPriceHistory, false)
        XCTAssertFalse(EventDetailView.shouldSuppressChartFromFirstPaint365(for: upcomingFalse, now: fixedNow))
        XCTAssertTrue(EventDetailView.hasAnyProbabilityEvidence(event: upcomingFalse, history: nil, now: fixedNow))

        // 3. Begun game with has_price_history: true holds the full chart seat at loading height
        //    even when /history resolves completely empty (zero collapse jump, plain line inside seat).
        let emptyHistory = try decodeHistory("""
        {
          "event_id": 9143653,
          "home_team": "Meadowlark Owls",
          "away_team": "Redwood Stags",
          "status": "live",
          "history": []
        }
        """)

        @ViewBuilder
        func makeChart(history: EventHistoryResponse?, generation: Int, holdFullSeat: Bool) -> some View {
            OddsChartView(
                eventId: 9143653,
                teamColors: (away: .red, home: .blue),
                commenceTime: "2026-11-13T16:00:00Z",
                status: "live",
                homeTeamName: "Meadowlark Owls",
                awayTeamName: "Redwood Stags",
                homeTeamAbbrev: "MOW",
                awayTeamAbbrev: "RWS",
                sportKey: "americanfootball_nfl",
                preloadedHistory: history,
                preloadedHistoryGeneration: generation,
                expectsLegendWhileLoading: true,
                holdFullSeatWhenEmpty: holdFullSeat
            )
            .frame(width: 390)
        }

        for size in [DynamicTypeSize.large, .xxxLarge] {
            let loadingH = try renderedHeight(makeChart(history: nil, generation: 0, holdFullSeat: true), size: size)
            let heldEmptyH = try renderedHeight(makeChart(history: emptyHistory, generation: 1, holdFullSeat: true), size: size)
            let legacyEmptyH = try renderedHeight(makeChart(history: emptyHistory, generation: 1, holdFullSeat: false), size: size)

            XCTAssertGreaterThan(heldEmptyH, 300.0, "has_price_history: true must keep full chart seat when /history arrives empty at \(size)")
            XCTAssertEqual(loadingH, heldEmptyH, accuracy: 1.0, "has_price_history: true jumped from loading (\(loadingH)pt) to loaded-empty (\(heldEmptyH)pt) at \(size)")
            XCTAssertLessThan(legacyEmptyH, 80.0, "Legacy nil/false without holdFullSeatWhenEmpty continues to collapse under #3410")
        }
    }

    func testGroupResultGraphsBlockHoldsSameFrameFromLoadingThroughBoardArrival15797() async throws {
        var cards: [DailyGameCard12619] = []
        for idx in 0..<5 {
            cards.append(
                DailyGameCard12619(
                    id: "e-\(idx)",
                    kind: .side,
                    topic: "Sports",
                    emoji: "🏀",
                    prompt: "Card \(idx)",
                    short: "Card \(idx)",
                    context: "Context \(idx)",
                    answer: 0,
                    tapOptions: [
                        DailyGameTapOption12619(label: "Yes", short: "Yes", emoji: nil, percent: 60),
                        DailyGameTapOption12619(label: "No", short: "No", emoji: nil, percent: 40),
                    ]
                )
            )
        }
        for idx in 5..<10 {
            cards.append(
                DailyGameCard12619(
                    id: "m-\(idx)",
                    kind: .versus,
                    topic: "News",
                    emoji: "🗞️",
                    prompt: "Card \(idx)",
                    short: "Card \(idx)",
                    context: "Context \(idx)",
                    answer: 1,
                    tapOptions: [
                        DailyGameTapOption12619(label: "A", short: "A", emoji: nil, percent: 40),
                        DailyGameTapOption12619(label: "B", short: "B", emoji: nil, percent: 30),
                        DailyGameTapOption12619(label: "C", short: "C", emoji: nil, percent: 20),
                        DailyGameTapOption12619(label: "D", short: "D", emoji: nil, percent: 10),
                    ]
                )
            )
        }
        for idx in 10..<15 {
            cards.append(
                DailyGameCard12619(
                    id: "h-\(idx)",
                    kind: .chance,
                    topic: "Tech",
                    emoji: "💻",
                    prompt: "Slider \(idx)",
                    short: "Slider \(idx)",
                    context: "Context \(idx)",
                    answer: 70
                )
            )
        }
        let pack = DailyGamePack12619(
            id: "2026-12-08",
            code: "2026-12-08",
            asOf: "2026-12-08T08:00:00Z",
            perRound: 5,
            steps: [
                DailyGameStepInfo12619(name: "Easy", how: "Pick one"),
                DailyGameStepInfo12619(name: "Medium", how: "Pick one"),
                DailyGameStepInfo12619(name: "Hard", how: "Slide"),
            ],
            coinTaps: [1, 1, 1, 1, 1, 0, 0, 0, 0, 0, nil, nil, nil, nil, nil],
            topics: ["Sports", "News", "Tech"],
            cards: cards
        )

        let aliceAnswers: [Int?] = [0, 0, 0, 0, 0, 1, 1, 1, 1, 1, 70, 70, 70, 70, 70]
        let bobAnswers: [Int?] = [0, 1, 0, 1, 0, 1, 0, 1, 0, 1, 55, 60, 65, 70, 75]
        let carolAnswers: [Int?] = [1, 1, 1, 0, 0, 0, 0, 1, 1, 0, 40, 45, 50, 55, 60]
        let eightEntries: [DailyGameGroupBoardEntry12619] = (0..<8).map { idx in
            DailyGameGroupBoardEntry12619(
                entryId: 300 + idx,
                nickname: "PlayerName\(idx)X",
                answers: idx == 0 ? aliceAnswers : (idx.isMultiple(of: 2) ? bobAnswers : carolAnswers),
                points: 200 - idx * 10,
                totalTimeSeconds: 40 + idx
            )
        }

        func makeBlock(
            entries: [DailyGameGroupBoardEntry12619],
            selfId: Int?,
            status: DailyGameResultGraphsGroupState15797
        ) -> some View {
            DailyGameResultGraphsViewCall213(
                pack: pack,
                playerAnswers: aliceAnswers,
                playerName: "PlayerName0X",
                groupEntries: entries,
                selfGroupEntryId: selfId,
                groupBoardStatus: status
            )
            .padding(.horizontal, 16)
            .frame(width: 390)
        }

        // 1. Rendered height holds identically across loading, 1-player, 3-player, 8-player, and failed states.
        for size in [DynamicTypeSize.large, .xxxLarge] {
            let loadingH = try renderedHeight(makeBlock(entries: [], selfId: 300, status: .loading), size: size)
            let aloneH = try renderedHeight(makeBlock(entries: [eightEntries[0]], selfId: 300, status: .loaded), size: size)
            let threeH = try renderedHeight(makeBlock(entries: Array(eightEntries.prefix(3)), selfId: 300, status: .loaded), size: size)
            let eightH = try renderedHeight(makeBlock(entries: eightEntries, selfId: 300, status: .loaded), size: size)
            let failedH = try renderedHeight(makeBlock(entries: [], selfId: 300, status: .failed), size: size)

            XCTAssertEqual(loadingH, aloneH, accuracy: 1.0, "Group graphs block shifted from loading to alone at \(size)")
            XCTAssertEqual(loadingH, threeH, accuracy: 1.0, "Group graphs block shifted from loading to 3-player at \(size)")
            XCTAssertEqual(loadingH, eightH, accuracy: 1.0, "Group graphs block shifted from loading to 8-player at \(size)")
            XCTAssertEqual(loadingH, failedH, accuracy: 1.0, "Group graphs block shifted from loading to failed at \(size)")
        }

        // 2. Live hosted window frame check: a card below the graphs holds its exact Y origin
        //    before and after a made-up 3-player group board arrives.
        final class HostModel: ObservableObject {
            @Published var status: DailyGameResultGraphsGroupState15797 = .loading
            @Published var entries: [DailyGameGroupBoardEntry12619] = []
        }
        struct HostedStack: View {
            @ObservedObject var state: HostModel
            let pack: DailyGamePack12619
            let answers: [Int?]
            var body: some View {
                ScrollView {
                    VStack(alignment: .leading, spacing: 12) {
                        DailyGameResultGraphsViewCall213(
                            pack: pack,
                            playerAnswers: answers,
                            playerName: "PlayerName0X",
                            groupEntries: state.entries,
                            selfGroupEntryId: 300,
                            groupBoardStatus: state.status
                        )
                        Text("Anchor below graphs")
                            .frame(maxWidth: .infinity, alignment: .leading)
                            .accessibilityIdentifier("graphsAnchor15797")
                    }
                    .padding(.horizontal, 16)
                }
            }
        }

        let state = HostModel()
        let hosted = try await hostInWindow(HostedStack(state: state, pack: pack, answers: aliceAnswers))
        defer {
            hosted.window.isHidden = true
            hosted.previous?.makeKeyAndVisible()
        }

        let beforeFrame = try XCTUnwrap(
            elementFrame(identifier: "graphsAnchor15797", in: hosted.host.view),
            "Expected below-graphs anchor while loading"
        )
        XCTAssertNotNil(elementFrame(identifier: "dailyGame.resultGraphs.loading", in: hosted.host.view))

        state.entries = Array(eightEntries.prefix(3))
        state.status = .loaded
        for _ in 0..<6 {
            hosted.host.view.setNeedsLayout()
            hosted.host.view.layoutIfNeeded()
            try await Task.sleep(nanoseconds: 30_000_000)
        }

        let afterFrame = try XCTUnwrap(
            elementFrame(identifier: "graphsAnchor15797", in: hosted.host.view),
            "Expected below-graphs anchor after board loaded"
        )
        XCTAssertEqual(
            beforeFrame.minY,
            afterFrame.minY,
            accuracy: 1.0,
            "Below-graphs anchor moved from \(beforeFrame.minY)pt to \(afterFrame.minY)pt when board arrived"
        )
    }

    func testColdOpenGamePageHoldsBelowChartSectionsStillWhenOptionalSectionsArrive14341() async throws {
        let dec = JSONDecoder()
        dec.keyDecodingStrategy = .convertFromSnakeCase

        let liveEvent = try dec.decode(EventDetail.self, from: Data("""
        {
          "id": 9143421,
          "sport": "basketball_nba",
          "home_team": "Harbor Hawks",
          "away_team": "Metro Owls",
          "commence_time": "2026-11-13T16:30:00Z",
          "status": "live",
          "home_score": 79,
          "away_score": 84,
          "has_price_history": true,
          "home_team_data": { "slug": "harbor-hawks", "abbreviation": "HHK", "primary_color": "#0055AA", "record": "9-2" },
          "away_team_data": { "slug": "metro-owls", "abbreviation": "MOW", "primary_color": "#AA2200", "record": "7-4" },
          "current_odds": {
            "home_probability": 0.44,
            "away_probability": 0.56,
            "home_rendered_percent": 44,
            "away_rendered_percent": 56,
            "updated_at": "2026-11-13T17:59:58Z"
          },
          "win_probability_sources": {
            "betting": { "value": 0.44, "display_name": "Sportsbooks" },
            "kalshi": { "value": 0.45, "display_name": "Kalshi" }
          }
        }
        """.utf8))

        let history = try dec.decode(EventHistoryResponse.self, from: Data("""
        {
          "event_id": 9143421,
          "home_team": "Harbor Hawks",
          "away_team": "Metro Owls",
          "status": "live",
          "history": [],
          "aggregate_line": [
            { "timestamp": "2026-11-13T16:35:00Z", "home_probability": 0.50 },
            { "timestamp": "2026-11-13T17:10:00Z", "home_probability": 0.44 }
          ],
          "win_prob_sources": {
            "betting": { "display_name": "Sportsbooks", "weight": 3.0 },
            "kalshi": { "display_name": "Kalshi", "weight": 0.8 }
          },
          "espn_history": [
            { "timestamp": "2026-11-13T16:35:00Z", "home_win_prob": 0.50, "home_score": 0, "away_score": 0, "period": "1" },
            { "timestamp": "2026-11-13T16:50:00Z", "home_win_prob": 0.46, "home_score": 28, "away_score": 32, "period": "1" },
            { "timestamp": "2026-11-13T17:05:00Z", "home_win_prob": 0.48, "home_score": 55, "away_score": 58, "period": "2" },
            { "timestamp": "2026-11-13T17:20:00Z", "home_win_prob": 0.44, "home_score": 79, "away_score": 84, "period": "3" }
          ]
        }
        """.utf8))

        let progression = try dec.decode(TeamProgressionResponse.self, from: Data("""
        {
          "event_id": 9143421,
          "league": "nba",
          "league_name": "NBA",
          "home_team": {
            "name": "Harbor Hawks",
            "short_name": "HHK",
            "stages": [
              { "key": "make_playoffs", "label": "Make Playoffs", "probability": 0.78 }
            ]
          },
          "away_team": {
            "name": "Metro Owls",
            "short_name": "MOW",
            "stages": [
              { "key": "make_playoffs", "label": "Make Playoffs", "probability": 0.62 }
            ]
          }
        }
        """.utf8))

        let relatedFutures = try dec.decode(RelatedFuturesResponse.self, from: Data("""
        {
          "event_id": 9143421,
          "home_team": "Harbor Hawks",
          "away_team": "Metro Owls",
          "home_team_futures": [
            {
              "market_id": 88201,
              "market_name": "2027 Harbor Championship",
              "display_category": "season_stat",
              "outcome_id": 901,
              "outcome_name": "Harbor Hawks",
              "probability": 0.55
            }
          ],
          "away_team_futures": []
        }
        """.utf8))

        let gameMarkets = try dec.decode(GameMarketsResponse.self, from: Data("""
        {
          "event_id": 9143421,
          "home_team": "Harbor Hawks",
          "away_team": "Metro Owls",
          "status": "live"
        }
        """.utf8))

        final class StagedOptionalClient: EventDetailProviding, @unchecked Sendable {
            let event: EventDetail
            let history: EventHistoryResponse
            let progression: TeamProgressionResponse
            let relatedFutures: RelatedFuturesResponse
            let gameMarkets: GameMarketsResponse

            init(
                event: EventDetail,
                history: EventHistoryResponse,
                progression: TeamProgressionResponse,
                relatedFutures: RelatedFuturesResponse,
                gameMarkets: GameMarketsResponse
            ) {
                self.event = event
                self.history = history
                self.progression = progression
                self.relatedFutures = relatedFutures
                self.gameMarkets = gameMarkets
            }

            func fetchEvent(id: Int) async throws -> EventDetail {
                try? await Task.sleep(for: .milliseconds(20))
                return event
            }
            func fetchFreshEvent(id: Int) async throws -> EventDetail {
                try await fetchEvent(id: id)
            }
            func fetchEventHistory(id: Int, hours: Int) async throws -> EventHistoryResponse {
                try? await Task.sleep(for: .milliseconds(160))
                return history
            }
            func fetchRelatedFutures(eventId: Int) async throws -> RelatedFuturesResponse {
                try? await Task.sleep(for: .milliseconds(180))
                return relatedFutures
            }
            func fetchTeamProgression(eventId: Int) async throws -> TeamProgressionResponse {
                try? await Task.sleep(for: .milliseconds(200))
                return progression
            }
            func fetchGameMarkets(eventId: Int) async throws -> GameMarketsResponse {
                try? await Task.sleep(for: .milliseconds(160))
                return gameMarkets
            }
            func fetchLineMovement(eventId: Int) async throws -> LineMovementResponse {
                struct EmptyErr: Error {}
                throw EmptyErr()
            }
        }

        let client = StagedOptionalClient(
            event: liveEvent,
            history: history,
            progression: progression,
            relatedFutures: relatedFutures,
            gameMarkets: gameMarkets
        )
        let vm = EventDetailViewModel(eventId: 9143421, client: client)

        let scenes = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }
        let deadlineScene = Date().addingTimeInterval(5)
        while scenes.isEmpty && Date() < deadlineScene {
            try await Task.sleep(nanoseconds: 50_000_000)
        }
        let activeScenes = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }
        let scene = try XCTUnwrap(activeScenes.first { $0.activationState == .foregroundActive } ?? activeScenes.first)
        let previous = scene.windows.first { $0.isKeyWindow }
        let host = hostForMeasurement(
            NavigationStack {
                EventDetailView(eventId: 9143421, viewModel: vm, displayAsOf: fixedNow)
            }
            .environment(\.scenePhase, .active)
            .environment(\.colorScheme, .light)
            .environmentObject(PinManager(allowLegacyGuestPins: false))
        )
        host.view.frame = CGRect(x: 0, y: 0, width: 390, height: 2200)
        let window = UIWindow(windowScene: scene)
        window.frame = host.view.frame
        window.rootViewController = host
        window.makeKeyAndVisible()
        defer {
            vm.stopRefresh()
            window.isHidden = true
            previous?.makeKeyAndVisible()
        }

        let renderDir15858 = URL(fileURLWithPath: "/tmp/renders_15858", isDirectory: true)
        try FileManager.default.createDirectory(at: renderDir15858, withIntermediateDirectories: true)
        func saveSnapshot15858(_ name: String) throws {
            let captureBounds = CGRect(x: 0, y: 0, width: 390, height: 844)
            let renderer = UIGraphicsImageRenderer(size: captureBounds.size)
            let img = renderer.image { _ in
                window.drawHierarchy(in: window.bounds, afterScreenUpdates: true)
            }
            if let data = img.pngData() {
                try data.write(to: renderDir15858.appendingPathComponent(name))
            }
        }

        // 1. As soon as primary event decodes (`!vm.loading`), headline/score/number & chart draw
        //    at once while optional sections are still pending (`!vm.initialRevealSettled`), and the
        //    below-chart stack waits without drawing partial cards.
        let decodeDeadline = Date().addingTimeInterval(3.0)
        var headlineWhileOptionalPending: CGRect?
        while Date() < decodeDeadline {
            host.view.setNeedsLayout()
            host.view.layoutIfNeeded()
            if !vm.loading, !vm.initialRevealSettled {
                headlineWhileOptionalPending = elementFrame(identifier: "__none__", labelPrefix: "Harbor Hawks", in: host.view)
                    ?? elementFrame(identifier: "__none__", labelPrefix: "Metro Owls", in: host.view)
                XCTAssertNil(
                    elementFrame(identifier: "__none__", labelPrefix: "Game Info", in: host.view),
                    "Below-chart sections must not paint piecemeal before initialRevealSettled"
                )
                try saveSnapshot15858("15858-before-decode-390.png")
                break
            }
            try await Task.sleep(nanoseconds: 10_000_000)
        }
        let headlineBefore = try XCTUnwrap(
            headlineWhileOptionalPending,
            "Headline team/number must appear on screen immediately once game decodes while optional reads are pending"
        )

        // 2. Wait for below-chart reveal (`initialRevealSettled`), then assert the whole stack
        //    appears once and neither the headline nor `Game Info` shifts afterwards (`<= 1.0 pt`).
        let revealDeadline = Date().addingTimeInterval(5.0)
        var initialGameInfoFrame: CGRect?
        while Date() < revealDeadline {
            host.view.setNeedsLayout()
            host.view.layoutIfNeeded()
            if vm.initialRevealSettled, let frame = elementFrame(identifier: "__none__", labelPrefix: "Game Info", in: host.view) {
                initialGameInfoFrame = frame
                break
            }
            try await Task.sleep(nanoseconds: 10_000_000)
        }

        let firstGameInfo = try XCTUnwrap(initialGameInfoFrame, "Expected Game Info to appear once below-chart sections settled")

        // Let any remaining work settle and verify zero post-reveal shift above or below the chart.
        try await Task.sleep(for: .milliseconds(450))
        for _ in 0..<6 {
            host.view.setNeedsLayout()
            host.view.layoutIfNeeded()
            try await Task.sleep(nanoseconds: 30_000_000)
        }

        let headlineAfter = try XCTUnwrap(
            elementFrame(identifier: "__none__", labelPrefix: "Harbor Hawks", in: host.view)
                ?? elementFrame(identifier: "__none__", labelPrefix: "Metro Owls", in: host.view)
        )
        XCTAssertEqual(headlineBefore.minY, headlineAfter.minY, accuracy: 1.0, "Headline shifted between decode and below-chart settle")

        let settledGameInfo = try XCTUnwrap(
            elementFrame(identifier: "__none__", labelPrefix: "Game Info", in: host.view),
            "Expected Game Info after optional sections settled"
        )
        try saveSnapshot15858("15858-after-settled-390.png")
        let fullSize = CGSize(width: 390, height: 1700)
        let prevFrame = window.frame
        window.frame = CGRect(origin: .zero, size: fullSize)
        host.view.frame = window.bounds
        host.view.setNeedsLayout()
        host.view.layoutIfNeeded()
        let fullImg = UIGraphicsImageRenderer(size: fullSize).image { _ in
            window.drawHierarchy(in: window.bounds, afterScreenUpdates: true)
        }
        if let fullPng = fullImg.pngData() {
            try fullPng.write(to: renderDir15858.appendingPathComponent("15858-after-settled-full-390.png"))
        }
        window.frame = prevFrame
        XCTAssertNotNil(vm.history, "Expected history to be loaded")
        XCTAssertNotNil(vm.teamProgression, "Expected teamProgression to be loaded")
        XCTAssertNotNil(vm.relatedFutures, "Expected relatedFutures to be loaded")
        XCTAssertEqual(
            firstGameInfo.minY,
            settledGameInfo.minY,
            accuracy: 1.0,
            "Game Info shifted from \(firstGameInfo.minY)pt to \(settledGameInfo.minY)pt after cold-open reveal while optional sections loaded"
        )
    }

    func testColdOpenGamePageSlowOptionalSectionsPastBudgetDoNotPostInsert14341() async throws {
        let dec = JSONDecoder()
        dec.keyDecodingStrategy = .convertFromSnakeCase

        let liveEvent = try dec.decode(EventDetail.self, from: Data("""
        {
          "id": 9143422,
          "sport": "basketball_nba",
          "home_team": "Harbor Hawks",
          "away_team": "Metro Owls",
          "commence_time": "2026-11-13T16:30:00Z",
          "status": "scheduled",
          "has_price_history": true,
          "home_team_data": { "slug": "harbor-hawks", "abbreviation": "HHK", "primary_color": "#0055AA", "record": "9-2" },
          "away_team_data": { "slug": "metro-owls", "abbreviation": "MOW", "primary_color": "#AA2200", "record": "7-4" },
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

        let progression = try dec.decode(TeamProgressionResponse.self, from: Data("""
        {
          "event_id": 9143422,
          "league": "nba",
          "league_name": "NBA",
          "home_team": {
            "name": "Harbor Hawks",
            "short_name": "HHK",
            "stages": [
              { "key": "make_playoffs", "label": "Make Playoffs", "probability": 0.78 }
            ]
          },
          "away_team": {
            "name": "Metro Owls",
            "short_name": "MOW",
            "stages": [
              { "key": "make_playoffs", "label": "Make Playoffs", "probability": 0.62 }
            ]
          }
        }
        """.utf8))

        let relatedFutures = try dec.decode(RelatedFuturesResponse.self, from: Data("""
        {
          "event_id": 9143422,
          "home_team": "Harbor Hawks",
          "away_team": "Metro Owls",
          "home_team_futures": [
            {
              "market_id": 88202,
              "market_name": "2027 Harbor Championship",
              "display_category": "season_stat",
              "outcome_id": 904,
              "outcome_name": "Harbor Hawks",
              "probability": 0.55
            }
          ],
          "away_team_futures": []
        }
        """.utf8))

        let gameMarkets = try dec.decode(GameMarketsResponse.self, from: Data("""
        {
          "event_id": 9143422,
          "home_team": "Harbor Hawks",
          "away_team": "Metro Owls",
          "status": "scheduled"
        }
        """.utf8))

        let feedByTag = try dec.decode(FeedResponse.self, from: Data("""
        {
          "items": [
            {
              "id": "event-9143499",
              "type": "event",
              "event": {
                "id": 9143499,
                "sport": "basketball_nba",
                "home_team": "River Bears",
                "away_team": "Summit Foxes",
                "commence_time": "2026-11-14T20:00:00Z",
                "status": "scheduled"
              }
            }
          ],
          "has_more": false,
          "total": 1
        }
        """.utf8))

        final class SlowDiscoveryClient: EventDetailProviding, @unchecked Sendable {
            struct Declined: Error {}
            let event: EventDetail
            let progression: TeamProgressionResponse
            let relatedFutures: RelatedFuturesResponse
            let gameMarkets: GameMarketsResponse
            let feedByTag: FeedResponse

            init(
                event: EventDetail,
                progression: TeamProgressionResponse,
                relatedFutures: RelatedFuturesResponse,
                gameMarkets: GameMarketsResponse,
                feedByTag: FeedResponse
            ) {
                self.event = event
                self.progression = progression
                self.relatedFutures = relatedFutures
                self.gameMarkets = gameMarkets
                self.feedByTag = feedByTag
            }

            func fetchEvent(id: Int) async throws -> EventDetail {
                try? await Task.sleep(for: .milliseconds(20))
                return event
            }
            func fetchFreshEvent(id: Int) async throws -> EventDetail {
                try await fetchEvent(id: id)
            }
            func fetchEventHistory(id: Int, hours: Int) async throws -> EventHistoryResponse {
                throw Declined()
            }
            func fetchGameMarkets(eventId: Int) async throws -> GameMarketsResponse {
                gameMarkets
            }
            func fetchRelatedFutures(eventId: Int) async throws -> RelatedFuturesResponse {
                try? await Task.sleep(for: .milliseconds(1150))
                return relatedFutures
            }
            func fetchTeamProgression(eventId: Int) async throws -> TeamProgressionResponse {
                try? await Task.sleep(for: .milliseconds(950))
                return progression
            }
            func fetchLineMovement(eventId: Int) async throws -> LineMovementResponse {
                throw Declined()
            }
            func fetchRelatedByTagFeed(tags: [String], limit: Int) async throws -> FeedResponse? {
                try? await Task.sleep(for: .milliseconds(750))
                return feedByTag
            }
        }

        let client = SlowDiscoveryClient(
            event: liveEvent,
            progression: progression,
            relatedFutures: relatedFutures,
            gameMarkets: gameMarkets,
            feedByTag: feedByTag
        )
        let vm = EventDetailViewModel(
            eventId: 9143422,
            client: client,
            optionalWaitBudget: .milliseconds(80)
        )

        let activeScenes = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }
        let scene = try XCTUnwrap(activeScenes.first { $0.activationState == .foregroundActive } ?? activeScenes.first)
        let previous = scene.windows.first { $0.isKeyWindow }
        let host = hostForMeasurement(
            NavigationStack {
                EventDetailView(eventId: 9143422, viewModel: vm, displayAsOf: fixedNow)
            }
            .environment(\.scenePhase, .active)
            .environment(\.colorScheme, .light)
            .environmentObject(PinManager(allowLegacyGuestPins: false))
        )
        host.view.frame = CGRect(x: 0, y: 0, width: 390, height: 2200)
        let window = UIWindow(windowScene: scene)
        window.frame = host.view.frame
        window.rootViewController = host
        window.makeKeyAndVisible()
        defer {
            vm.stopRefresh()
            window.isHidden = true
            previous?.makeKeyAndVisible()
        }

        // Verify headline renders immediately once primary event decodes while slow discovery waits.
        let decodeDeadline = Date().addingTimeInterval(3.0)
        var headlineWhileWaiting = false
        while Date() < decodeDeadline {
            host.view.setNeedsLayout()
            host.view.layoutIfNeeded()
            if !vm.loading, !vm.initialRevealSettled {
                if elementFrame(identifier: "__none__", labelPrefix: "Harbor Hawks", in: host.view) != nil
                    || elementFrame(identifier: "__none__", labelPrefix: "Metro Owls", in: host.view) != nil {
                    headlineWhileWaiting = true
                    break
                }
            }
            try await Task.sleep(nanoseconds: 10_000_000)
        }
        XCTAssertTrue(headlineWhileWaiting, "Headline should be on screen immediately after decode while slow discovery waits")

        // Wait for prompt below-chart reveal right after the 80ms budget expires (well before 350ms slow discovery fetches).
        let revealDeadline = Date().addingTimeInterval(3.0)
        var initialGameInfoFrame: CGRect?
        while Date() < revealDeadline {
            host.view.setNeedsLayout()
            host.view.layoutIfNeeded()
            if vm.initialRevealSettled, let frame = elementFrame(identifier: "__none__", labelPrefix: "Game Info", in: host.view) {
                initialGameInfoFrame = frame
                break
            }
            try await Task.sleep(nanoseconds: 10_000_000)
        }

        let firstGameInfo = try XCTUnwrap(initialGameInfoFrame, "Expected Game Info to reveal promptly after optional wait budget expired")

        let tagDeadline = Date().addingTimeInterval(2.5)
        var initialTagFrame: CGRect?
        while Date() < tagDeadline {
            host.view.setNeedsLayout()
            host.view.layoutIfNeeded()
            if let frame = elementFrame(identifier: "__none__", labelPrefix: "Summit Foxes", in: host.view)
                ?? elementFrame(identifier: "__none__", labelPrefix: "More Basketball", in: host.view) {
                initialTagFrame = frame
                break
            }
            try await Task.sleep(nanoseconds: 10_000_000)
        }
        if initialTagFrame == nil {
            let dump = DailyGameAXTreeCall227.collectScrollAwareStrings(in: host)
            XCTFail("Footer RelatedByTagView missing (relatedByTagItems=\(vm.relatedByTagItems?.count ?? -1), initialRevealSettled=\(vm.initialRevealSettled), strings=\(dump))")
            return
        }
        let firstTagFrame = try XCTUnwrap(initialTagFrame)

        // Now wait well past the 1150ms related-futures arrival and verify:
        // 1. Sections above Game Info (teamProgression) stay suppressed so nothing above moves.
        // 2. Game Info AND already-drawn footer RelatedByTagView shift <= 1.0pt.
        // 3. Footer RelatedFuturesView lands below RelatedByTagView at the bottom.
        try await Task.sleep(for: .milliseconds(700))
        for _ in 0..<6 {
            host.view.setNeedsLayout()
            host.view.layoutIfNeeded()
            try await Task.sleep(nanoseconds: 30_000_000)
        }

        let settledGameInfo = try XCTUnwrap(
            elementFrame(identifier: "__none__", labelPrefix: "Game Info", in: host.view),
            "Expected Game Info after slow discovery tasks finished"
        )
        let settledTagFrame = try XCTUnwrap(
            elementFrame(identifier: "__none__", labelPrefix: "Summit Foxes", in: host.view)
                ?? elementFrame(identifier: "__none__", labelPrefix: "More Basketball", in: host.view),
            "Expected RelatedByTagView to remain after RelatedFuturesView landed"
        )
        XCTAssertNil(elementFrame(identifier: "__none__", labelPrefix: "Make Playoffs", in: host.view), "Timed-out teamProgression sitting above Game Info must stay suppressed")
        XCTAssertNotNil(elementFrame(identifier: "__none__", labelPrefix: "2027 Harbor Championship", in: host.view), "Footer RelatedFuturesView must land at the very bottom when it arrives")
        XCTAssertEqual(
            firstGameInfo.minY,
            settledGameInfo.minY,
            accuracy: 1.0,
            "Game Info shifted from \(firstGameInfo.minY)pt to \(settledGameInfo.minY)pt"
        )
        XCTAssertEqual(
            firstTagFrame.minY,
            settledTagFrame.minY,
            accuracy: 1.0,
            "Footer RelatedByTagView shifted from \(firstTagFrame.minY)pt to \(settledTagFrame.minY)pt when RelatedFuturesView arrived"
        )

        // Manual pull-to-refresh lifts suppression on sections above Game Info (e.g. teamProgression).
        await vm.load()
        for _ in 0..<6 {
            host.view.setNeedsLayout()
            host.view.layoutIfNeeded()
            try await Task.sleep(nanoseconds: 30_000_000)
        }
        XCTAssertNotNil(vm.relatedFutures, "Manual refresh should populate relatedFutures")
        XCTAssertNotNil(vm.teamProgression, "Manual refresh should populate teamProgression")
        XCTAssertNotNil(
            elementFrame(identifier: "__none__", labelPrefix: "Make Playoffs", in: host.view),
            "Manual refresh must draw teamProgression once suppression lifts"
        )
    }

    func testFailedFirstLoadThenReloadShowsBelowChartBlocks14341() async throws {
        let dec = JSONDecoder()
        dec.keyDecodingStrategy = .convertFromSnakeCase

        let fixedNow = Date(timeIntervalSince1970: 1_760_000_000)
        let event = try dec.decode(EventDetail.self, from: Data("""
        {
          "id": 9143423,
          "sport": "basketball_nba",
          "home_team": "Harbor Hawks",
          "away_team": "Metro Owls",
          "home_score": 82,
          "away_score": 78,
          "commence_time": "2026-10-15T20:00:00Z",
          "status": "live",
          "current_odds": {
            "home_probability": 0.62,
            "home_spread": -4.5,
            "over_under": 218.5
          },
          "espn": {
            "venue": "Harbor Arena"
          }
        }
        """.utf8))

        let gameMarkets = try dec.decode(GameMarketsResponse.self, from: Data("""
        {
          "event_id": 9143423,
          "home_team": "Harbor Hawks",
          "away_team": "Metro Owls",
          "status": "live",
          "player_props": [
            {
              "market_name": "Player Points",
              "outcome_name": "Jordan Miles: 25+",
              "threshold": 25.0,
              "over_probability": 0.62
            }
          ]
        }
        """.utf8))

        let relatedFutures = try dec.decode(RelatedFuturesResponse.self, from: Data("""
        {
          "event_id": 9143423,
          "home_team": "Harbor Hawks",
          "away_team": "Metro Owls",
          "home_team_futures": [
            {
              "market_id": 88301,
              "market_name": "2027 Harbor Championship",
              "display_category": "season_stat",
              "outcome_id": 905,
              "outcome_name": "Harbor Hawks",
              "probability": 0.45
            }
          ],
          "away_team_futures": []
        }
        """.utf8))

        let progression = try dec.decode(TeamProgressionResponse.self, from: Data("""
        {
          "event_id": 9143423,
          "league": "nba",
          "league_name": "NBA",
          "home_team": {
            "name": "Harbor Hawks",
            "short_name": "HHK",
            "stages": [
              { "key": "make_playoffs", "label": "Make Playoffs", "probability": 0.76 }
            ]
          },
          "away_team": {
            "name": "Metro Owls",
            "short_name": "MOW",
            "stages": [
              { "key": "make_playoffs", "label": "Make Playoffs", "probability": 0.64 }
            ]
          }
        }
        """.utf8))

        final class FailThenSucceedClient: EventDetailProviding, @unchecked Sendable {
            struct TransientFailure: Error, LocalizedError {
                var errorDescription: String? { "Network connection lost." }
            }
            var failEventFetch = true
            let event: EventDetail
            let gameMarkets: GameMarketsResponse
            let relatedFutures: RelatedFuturesResponse
            let progression: TeamProgressionResponse

            init(event: EventDetail, gameMarkets: GameMarketsResponse, relatedFutures: RelatedFuturesResponse, progression: TeamProgressionResponse) {
                self.event = event
                self.gameMarkets = gameMarkets
                self.relatedFutures = relatedFutures
                self.progression = progression
            }

            func fetchEvent(id: Int) async throws -> EventDetail {
                if failEventFetch { throw TransientFailure() }
                return event
            }
            func fetchFreshEvent(id: Int) async throws -> EventDetail {
                try await fetchEvent(id: id)
            }
            func fetchEventHistory(id: Int, hours: Int) async throws -> EventHistoryResponse {
                throw TransientFailure()
            }
            func fetchGameMarkets(eventId: Int) async throws -> GameMarketsResponse {
                if failEventFetch { throw TransientFailure() }
                return gameMarkets
            }
            func fetchRelatedFutures(eventId: Int) async throws -> RelatedFuturesResponse {
                if failEventFetch { throw TransientFailure() }
                return relatedFutures
            }
            func fetchTeamProgression(eventId: Int) async throws -> TeamProgressionResponse {
                if failEventFetch { throw TransientFailure() }
                return progression
            }
            func fetchLineMovement(eventId: Int) async throws -> LineMovementResponse {
                throw TransientFailure()
            }
            func fetchRelatedByTagFeed(tags: [String], limit: Int) async throws -> FeedResponse? {
                nil
            }
        }

        let client = FailThenSucceedClient(
            event: event,
            gameMarkets: gameMarkets,
            relatedFutures: relatedFutures,
            progression: progression
        )
        let vm = EventDetailViewModel(
            eventId: 9143423,
            client: client,
            optionalWaitBudget: .milliseconds(300)
        )

        let activeScenes = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }
        let scene = try XCTUnwrap(activeScenes.first { $0.activationState == .foregroundActive } ?? activeScenes.first)
        let previous = scene.windows.first { $0.isKeyWindow }
        let host = hostForMeasurement(
            NavigationStack {
                EventDetailView(eventId: 9143423, viewModel: vm, displayAsOf: fixedNow)
            }
            .environment(\.scenePhase, .active)
            .environment(\.colorScheme, .light)
            .environmentObject(PinManager(allowLegacyGuestPins: false))
        )
        host.view.frame = CGRect(x: 0, y: 0, width: 390, height: 2600)
        let window = UIWindow(windowScene: scene)
        window.frame = host.view.frame
        window.rootViewController = host
        window.makeKeyAndVisible()
        defer {
            vm.stopRefresh()
            window.isHidden = true
            previous?.makeKeyAndVisible()
        }

        // Wait for initial load failure to settle (`loading == false`, `event == nil`).
        let failDeadline = Date().addingTimeInterval(3.0)
        while Date() < failDeadline {
            host.view.setNeedsLayout()
            host.view.layoutIfNeeded()
            if !vm.loading, vm.error != nil {
                break
            }
            try await Task.sleep(nanoseconds: 10_000_000)
        }
        XCTAssertNil(vm.event)
        XCTAssertFalse(vm.loading)
        XCTAssertFalse(vm.initialRevealSettled)

        // Now reload with healthy network: `initialRevealSettled` must become true and
        // all three below-chart blocks (`postChartBlock`, `propsAndMapsBlock`, `footerMarketsBlock`) must render.
        client.failEventFetch = false
        await vm.load()
        for _ in 0..<8 {
            host.view.setNeedsLayout()
            host.view.layoutIfNeeded()
            try await Task.sleep(nanoseconds: 30_000_000)
        }

        XCTAssertTrue(vm.initialRevealSettled, "Reload after failed first load must mark initialRevealSettled true")
        XCTAssertNil(vm.error)
        // postChartBlock (`ProjectedFinalPointsChartView`)
        XCTAssertNotNil(
            elementFrame(identifier: "__none__", labelPrefix: "Projected Final Score", in: host.view)
                ?? elementFrame(identifier: "__none__", labelPrefix: "Projected Score", in: host.view)
                ?? elementFrame(identifier: "__none__", labelPrefix: "Start Live Activity", in: host.view),
            "postChartBlock must render after reload"
        )
        // propsAndMapsBlock (`PlayerPropsCardView`)
        XCTAssertNotNil(
            elementFrame(identifier: "__none__", labelPrefix: "Jordan Miles", in: host.view)
                ?? elementFrame(identifier: "__none__", labelPrefix: "Player Props", in: host.view),
            "propsAndMapsBlock must render after reload"
        )
        // footerMarketsBlock (`Game Info` + `Make Playoffs`)
        XCTAssertNotNil(elementFrame(identifier: "__none__", labelPrefix: "Game Info", in: host.view), "footerMarketsBlock Game Info must render after reload")
        XCTAssertNotNil(elementFrame(identifier: "__none__", labelPrefix: "Make Playoffs", in: host.view), "footerMarketsBlock teamProgression must render after reload")
    }

    private func verifySlowWave2HoldsGameInfoStill(
        boxScoreJSON: String?,
        releaseHistoryFirst: Bool,
        expectsSegmentsBeforeRefresh: Bool,
        emptyHistoryAndMarkets: Bool = false,
        omitHasPriceHistoryWhenEmpty: Bool = false,
        failOptionalWave2: Bool = false,
        dynamicTypeSize: DynamicTypeSize = .large,
        scenario: String
    ) async throws {
        let dec = JSONDecoder()
        dec.keyDecodingStrategy = .convertFromSnakeCase

        let fixedNow = Date(timeIntervalSince1970: 1_760_000_000)
        let boxScoreField = boxScoreJSON.map { ",\n          \"box_score_data\": \($0)" } ?? ""
        let priceHistoryField = (emptyHistoryAndMarkets && !omitHasPriceHistoryWhenEmpty) ? ",\n          \"has_price_history\": true" : ""
        let event = try dec.decode(EventDetail.self, from: Data("""
        {
          "id": 9143424,
          "sport": "basketball_nba",
          "home_team": "Harbor Hawks",
          "away_team": "Metro Owls",
          "home_score": 68,
          "away_score": 64,
          "commence_time": "2026-10-15T19:00:00Z",
          "status": "live",
          "current_odds": {
            "home_probability": 0.61,
            "away_probability": 0.39,
            "home_spread": -3.5,
            "over_under": 212.5
          },
          "win_probability_sources": {
            "betting": { "value": 0.61, "display_name": "Sportsbooks" }
          },
          "espn": {
            "venue": "Harbor Arena"
          }\(priceHistoryField)\(boxScoreField)
        }
        """.utf8))

        let history = try dec.decode(EventHistoryResponse.self, from: Data((emptyHistoryAndMarkets ? """
        {
          "event_id": 9143424,
          "home_team": "Harbor Hawks",
          "away_team": "Metro Owls",
          "status": "live",
          "history": [],
          "espn_history": [],
          "aggregate_line": [],
          "win_prob_history": {},
          "win_prob_sources": {}
        }
        """ : """
        {
          "event_id": 9143424,
          "home_team": "Harbor Hawks",
          "away_team": "Metro Owls",
          "status": "live",
          "history": [],
          "espn_history": [
            { "timestamp": "2026-10-15T19:20:00Z", "period": "Q1", "home_score": 32, "away_score": 30 },
            { "timestamp": "2026-10-15T19:35:00Z", "period": "Q2", "home_score": 68, "away_score": 64 }
          ],
          "aggregate_line": [
            { "timestamp": "2026-10-15T19:05:00Z", "home_probability": 0.55 },
            { "timestamp": "2026-10-15T19:35:00Z", "home_probability": 0.61 }
          ],
          "win_prob_history": {
            "betting": [
              { "timestamp": "2026-10-15T19:05:00Z", "home_probability": 0.55 },
              { "timestamp": "2026-10-15T19:35:00Z", "home_probability": 0.61 }
            ]
          },
          "win_prob_sources": {
            "betting": { "display_name": "Sportsbooks", "weight": 3.0 }
          }
        }
        """).utf8))

        let gameMarkets = try dec.decode(GameMarketsResponse.self, from: Data((emptyHistoryAndMarkets ? """
        {
          "event_id": 9143424,
          "home_team": "Harbor Hawks",
          "away_team": "Metro Owls",
          "status": "live",
          "spreads": [],
          "totals": [],
          "player_props": []
        }
        """ : """
        {
          "event_id": 9143424,
          "home_team": "Harbor Hawks",
          "away_team": "Metro Owls",
          "status": "live",
          "spreads": [
            { "market_name": "Point Spread", "outcome_name": "Harbor Hawks -3.5", "probability": 0.56 }
          ],
          "totals": [
            { "market_name": "Total Points", "outcome_name": "Over 212.5", "probability": 0.52 }
          ],
          "player_props": [
            {
              "market_name": "Player Points",
              "outcome_name": "Jordan Miles: 25+",
              "threshold": 25.0,
              "over_probability": 0.62
            }
          ]
        }
        """).utf8))

        final class SlowMarketsAndHistoryClient: EventDetailProviding, @unchecked Sendable {
            struct Declined: Error {}
            let event: EventDetail
            let history: EventHistoryResponse
            let gameMarkets: GameMarketsResponse
            let failOptionalWave2: Bool
            private let lock = NSLock()
            private var historyReleased = false
            private var marketsReleased = false
            private var fastAfterRelease = false

            init(event: EventDetail, history: EventHistoryResponse, gameMarkets: GameMarketsResponse, failOptionalWave2: Bool = false) {
                self.event = event
                self.history = history
                self.gameMarkets = gameMarkets
                self.failOptionalWave2 = failOptionalWave2
            }

            func releaseHistory() {
                lock.withLock { historyReleased = true }
            }

            func releaseMarkets() {
                lock.withLock { marketsReleased = true }
            }

            func releaseWave2(fastAfterwards: Bool = false) {
                lock.withLock {
                    historyReleased = true
                    marketsReleased = true
                    if fastAfterwards { fastAfterRelease = true }
                }
            }

            private func waitHistory() async {
                while !lock.withLock({ historyReleased }) {
                    try? await Task.sleep(for: .milliseconds(10))
                }
                if !lock.withLock({ fastAfterRelease }) {
                    try? await Task.sleep(for: .milliseconds(20))
                }
            }

            private func waitMarkets() async {
                while !lock.withLock({ marketsReleased }) {
                    try? await Task.sleep(for: .milliseconds(10))
                }
                if !lock.withLock({ fastAfterRelease }) {
                    try? await Task.sleep(for: .milliseconds(20))
                }
            }

            func fetchEvent(id: Int) async throws -> EventDetail { event }
            func fetchFreshEvent(id: Int) async throws -> EventDetail { event }
            func fetchEventHistory(id: Int, hours: Int) async throws -> EventHistoryResponse {
                await waitHistory()
                if failOptionalWave2 { throw Declined() }
                return history
            }
            func fetchGameMarkets(eventId: Int) async throws -> GameMarketsResponse {
                await waitMarkets()
                if failOptionalWave2 { throw Declined() }
                return gameMarkets
            }
            func fetchRelatedFutures(eventId: Int) async throws -> RelatedFuturesResponse { throw Declined() }
            func fetchTeamProgression(eventId: Int) async throws -> TeamProgressionResponse { throw Declined() }
            func fetchLineMovement(eventId: Int) async throws -> LineMovementResponse { throw Declined() }
            func fetchRelatedByTagFeed(tags: [String], limit: Int) async throws -> FeedResponse? { nil }
        }

        let client = SlowMarketsAndHistoryClient(event: event, history: history, gameMarkets: gameMarkets, failOptionalWave2: failOptionalWave2)
        let vm = EventDetailViewModel(
            eventId: 9143424,
            client: client,
            optionalWaitBudget: .milliseconds(50)
        )

        let activeScenes = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }
        let scene = try XCTUnwrap(activeScenes.first { $0.activationState == .foregroundActive } ?? activeScenes.first)
        let previous = scene.windows.first { $0.isKeyWindow }
        let host = hostForMeasurement(
            NavigationStack {
                EventDetailView(eventId: 9143424, viewModel: vm, displayAsOf: fixedNow)
            }
            .environment(\.scenePhase, .active)
            .environment(\.colorScheme, .light)
            .environment(\.dynamicTypeSize, dynamicTypeSize)
            .environmentObject(PinManager(allowLegacyGuestPins: false))
        )
        host.view.frame = CGRect(x: 0, y: 0, width: 390, height: dynamicTypeSize.isAccessibilitySize ? 3800 : 2600)
        let window = UIWindow(windowScene: scene)
        window.frame = host.view.frame
        window.rootViewController = host
        window.makeKeyAndVisible()
        defer {
            vm.stopRefresh()
            window.isHidden = true
            previous?.makeKeyAndVisible()
        }

        let loadTask = Task { await vm.load(fresh: false, awaitingOptionalSections: true) }
        let settleDeadline = Date().addingTimeInterval(3.0)
        while Date() < settleDeadline && !vm.initialRevealSettled {
            host.view.setNeedsLayout()
            host.view.layoutIfNeeded()
            try await Task.sleep(for: .milliseconds(10))
        }
        XCTAssertTrue(vm.initialRevealSettled, "[\(scenario)] initialRevealSettled must settle after optionalWaitBudget")
        for _ in 0..<4 {
            host.view.setNeedsLayout()
            host.view.layoutIfNeeded()
            try await Task.sleep(for: .milliseconds(25))
        }

        let beforeGameInfo = try XCTUnwrap(
            elementFrame(identifier: "__none__", labelPrefix: "Game Info", in: host.view),
            "[\(scenario)] Game Info must render on initial reveal"
        )
        if expectsSegmentsBeforeRefresh {
            XCTAssertNotNil(
                elementFrame(identifier: "__none__", labelPrefix: "Game Segments", in: host.view),
                "[\(scenario)] Complete stored periods must render Game Segments immediately"
            )
        }

        if releaseHistoryFirst {
            client.releaseHistory()
            try await Task.sleep(for: .milliseconds(120))
            for _ in 0..<6 {
                host.view.setNeedsLayout()
                host.view.layoutIfNeeded()
                try await Task.sleep(for: .milliseconds(20))
            }
            let midGameInfo = try XCTUnwrap(
                elementFrame(identifier: "__none__", labelPrefix: "Game Info", in: host.view),
                "[\(scenario)] Game Info must stay rendered after history alone"
            )
            let midShift = abs(midGameInfo.minY - beforeGameInfo.minY)
            XCTAssertLessThanOrEqual(
                midShift, 1.0,
                "[\(scenario)] Game Info shifted by \(midShift) pt when history arrived first"
            )
            client.releaseMarkets()
        } else {
            client.releaseMarkets()
            try await Task.sleep(for: .milliseconds(120))
            for _ in 0..<6 {
                host.view.setNeedsLayout()
                host.view.layoutIfNeeded()
                try await Task.sleep(for: .milliseconds(20))
            }
            let midGameInfo = try XCTUnwrap(
                elementFrame(identifier: "__none__", labelPrefix: "Game Info", in: host.view),
                "[\(scenario)] Game Info must stay rendered after markets alone"
            )
            let midShift = abs(midGameInfo.minY - beforeGameInfo.minY)
            XCTAssertLessThanOrEqual(
                midShift, 1.0,
                "[\(scenario)] Game Info shifted by \(midShift) pt when markets arrived first"
            )
            client.releaseHistory()
        }

        await loadTask.value
        for _ in 0..<8 {
            host.view.setNeedsLayout()
            host.view.layoutIfNeeded()
            try await Task.sleep(for: .milliseconds(25))
        }

        let afterGameInfo = try XCTUnwrap(
            elementFrame(identifier: "__none__", labelPrefix: "Game Info", in: host.view),
            "[\(scenario)] Game Info must remain rendered after late wave-2"
        )
        let shift = abs(afterGameInfo.minY - beforeGameInfo.minY)
        XCTAssertLessThanOrEqual(
            shift, 1.0,
            "[\(scenario)] Game Info shifted \(shift) pt after late wave-2"
        )
        if !failOptionalWave2 {
            XCTAssertNotNil(vm.history, "[\(scenario)] Chart history must still load into the already-mounted chart")
        }

        if !emptyHistoryAndMarkets && !failOptionalWave2 {
            // Manual pull-to-refresh lifts suppression so late segments & game markets render cleanly.
            client.releaseWave2(fastAfterwards: true)
            await vm.load(fresh: true, awaitingOptionalSections: true)
            for _ in 0..<8 {
                host.view.setNeedsLayout()
                host.view.layoutIfNeeded()
                try await Task.sleep(for: .milliseconds(25))
            }
            XCTAssertNotNil(
                elementFrame(identifier: "__none__", labelPrefix: "Game Segments", in: host.view),
                "[\(scenario)] Manual refresh must unlock suppressed Game Segments"
            )
            XCTAssertNotNil(
                elementFrame(identifier: "__none__", labelPrefix: "Jordan Miles", in: host.view)
                    ?? elementFrame(identifier: "__none__", labelPrefix: "Player Props", in: host.view),
                "[\(scenario)] Manual refresh must unlock suppressed game_markets props"
            )
        }
    }

    func testColdOpenSlowGameMarketsAndHistoryPastBudgetHoldStill14341() async throws {
        try await verifySlowWave2HoldsGameInfoStill(
            boxScoreJSON: nil,
            releaseHistoryFirst: true,
            expectsSegmentsBeforeRefresh: false,
            scenario: "absent boxScoreData"
        )
    }

    func testPlayersOnlyBoxScoreWithLateHistoryPastBudgetHoldsGameInfoStill14341() async throws {
        let playersOnly = #"{"players": {"away": [], "home": []}}"#
        try await verifySlowWave2HoldsGameInfoStill(
            boxScoreJSON: playersOnly,
            releaseHistoryFirst: true,
            expectsSegmentsBeforeRefresh: false,
            scenario: "players-only boxScoreData (history first)"
        )
        try await verifySlowWave2HoldsGameInfoStill(
            boxScoreJSON: playersOnly,
            releaseHistoryFirst: false,
            expectsSegmentsBeforeRefresh: false,
            scenario: "players-only boxScoreData (markets first)"
        )
        let completePeriods = #"{"home_period_scores": [32, 36], "away_period_scores": [30, 34]}"#
        try await verifySlowWave2HoldsGameInfoStill(
            boxScoreJSON: completePeriods,
            releaseHistoryFirst: true,
            expectsSegmentsBeforeRefresh: true,
            scenario: "complete period scores boxScoreData"
        )
        try await verifySlowWave2HoldsGameInfoStill(
            boxScoreJSON: playersOnly,
            releaseHistoryFirst: true,
            expectsSegmentsBeforeRefresh: false,
            emptyHistoryAndMarkets: true,
            scenario: "players-only boxScoreData + empty wave-2"
        )
        try await verifySlowWave2HoldsGameInfoStill(
            boxScoreJSON: playersOnly,
            releaseHistoryFirst: true,
            expectsSegmentsBeforeRefresh: false,
            failOptionalWave2: true,
            scenario: "players-only boxScoreData + failed wave-2"
        )
        try await verifySlowWave2HoldsGameInfoStill(
            boxScoreJSON: playersOnly,
            releaseHistoryFirst: true,
            expectsSegmentsBeforeRefresh: false,
            dynamicTypeSize: .accessibility3,
            scenario: "players-only boxScoreData at AX3"
        )
    }

    func testLiveGamePastBudgetWithEmptyHistoryAndNilHasPriceHistoryHoldsWinProbabilityAndGameInfoStill16055() async throws {
        let playersOnly = #"{"players": {"away": [], "home": []}}"#
        try await verifySlowWave2HoldsGameInfoStill(
            boxScoreJSON: playersOnly,
            releaseHistoryFirst: true,
            expectsSegmentsBeforeRefresh: false,
            emptyHistoryAndMarkets: true,
            omitHasPriceHistoryWhenEmpty: true,
            scenario: "Checker #16055 live game past budget + empty wave-2 + omitted has_price_history (.large)"
        )
        try await verifySlowWave2HoldsGameInfoStill(
            boxScoreJSON: playersOnly,
            releaseHistoryFirst: true,
            expectsSegmentsBeforeRefresh: false,
            emptyHistoryAndMarkets: true,
            omitHasPriceHistoryWhenEmpty: true,
            dynamicTypeSize: .accessibility3,
            scenario: "Checker #16055 live game past budget + empty wave-2 + omitted has_price_history (AX3)"
        )
    }
}
