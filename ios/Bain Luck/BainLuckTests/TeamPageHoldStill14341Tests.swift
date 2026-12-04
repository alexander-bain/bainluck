import SwiftUI
import UIKit
import Vision
import XCTest
@testable import Bain_Luck

@MainActor
final class TeamPageHoldStill14341Tests: XCTestCase {

    private struct TextObservation14341 {
        let text: String
        let topY: CGFloat
    }

    private final class TraitContainer14341: UIViewController {
        let child: UIViewController
        let customTraits: UITraitCollection

        init(child: UIViewController, traits: UITraitCollection) {
            self.child = child
            self.customTraits = traits
            super.init(nibName: nil, bundle: nil)
        }

        @available(*, unavailable)
        required init?(coder: NSCoder) {
            fatalError("init(coder:) has not been implemented")
        }

        override func viewDidLoad() {
            super.viewDidLoad()
            addChild(child)
            child.view.frame = view.bounds
            child.view.autoresizingMask = [.flexibleWidth, .flexibleHeight]
            view.addSubview(child.view)
            child.didMove(toParent: self)
            setOverrideTraitCollection(customTraits, forChild: child)
        }
    }

    private static let gridJSON = #"""
    {
     "league": "nfl",
     "name": "NFL Playoffs 2026-27",
     "season": "2026-27",
     "columns": [
      {"key": "make_playoffs", "label": "Make Playoffs", "order": 1},
      {"key": "division", "label": "Division", "order": 2},
      {"key": "conference", "label": "Conference", "order": 3},
      {"key": "championship", "label": "Super Bowl", "order": 4}
     ],
     "teams": [
      {
       "name": "Philadelphia Eagles",
       "short_name": "PHI",
       "team_id": 549,
       "logo_url": "https://a.espncdn.com/i/teamlogos/nfl/500/scoreboard/phi.png",
       "primary_color": "#06424d",
       "secondary_color": "#000000",
       "record": "2-0",
       "conference": "National Football Conference",
       "division": "NFC East",
       "region": null,
       "seed": null,
       "cells": {
        "make_playoffs": {"merged_probability": 0.765, "state": "live"},
        "division": {"merged_probability": 0.665, "state": "live"},
        "championship": {"merged_probability": 0.0533, "state": "live"}
       }
      },
      {
       "name": "Dallas Cowboys",
       "short_name": "DAL",
       "team_id": 552,
       "logo_url": "https://a.espncdn.com/i/teamlogos/nfl/500/scoreboard/dal.png",
       "primary_color": "#002a5c",
       "secondary_color": "#b0b7bc",
       "record": "1-2",
       "conference": "National Football Conference",
       "division": "NFC East",
       "region": null,
       "seed": null,
       "cells": {
        "make_playoffs": {"merged_probability": 0.4075, "state": "live"},
        "division": {"merged_probability": 0.2, "state": "live"},
        "championship": {"merged_probability": 0.025, "state": "live"}
       }
      },
      {
       "name": "Washington Commanders",
       "short_name": "WSH",
       "team_id": 542,
       "logo_url": "https://a.espncdn.com/i/teamlogos/nfl/500/scoreboard/wsh.png",
       "primary_color": "#5a1414",
       "secondary_color": "#ffb612",
       "record": "1-2",
       "conference": "National Football Conference",
       "division": "NFC East",
       "region": null,
       "seed": null,
       "cells": {
        "make_playoffs": {"merged_probability": 0.1525, "state": "live"},
        "division": {"merged_probability": 0.0465, "state": "live"},
        "championship": {"merged_probability": 0.0091, "state": "live"}
       }
      },
      {
       "name": "New York Giants",
       "short_name": "NYG",
       "team_id": 547,
       "logo_url": "https://a.espncdn.com/i/teamlogos/nfl/500/scoreboard/nyg.png",
       "primary_color": "#003c7f",
       "secondary_color": "#c9243f",
       "record": "2-1",
       "conference": "National Football Conference",
       "division": "NFC East",
       "region": null,
       "seed": null,
       "cells": {
        "make_playoffs": {"merged_probability": 0.2, "state": "live"},
        "division": {"merged_probability": 0.0875, "state": "live"},
        "championship": {"merged_probability": 0.0065, "state": "live"}
       }
      }
     ],
     "movers": [],
     "team_count": 4,
     "last_updated": null,
     "sources_available": [],
     "championship_market_id": null
    }
    """#

    private static let teamPageJSON = #"""
    {
      "team": {
        "id": 549,
        "slug": "philadelphia-eagles",
        "name": "Philadelphia Eagles",
        "abbreviation": "PHI",
        "location": "Philadelphia",
        "sport_key": "americanfootball_nfl",
        "sport_name": "NFL",
        "primary_color": "#06424d",
        "secondary_color": "#000000",
        "record": "2-0"
      },
      "championship_path": [
        {
          "tier": 2,
          "label": "Division",
          "market_name": "NFC East Division Winner",
          "market_id": 2,
          "probability": 0.665,
          "rank": null,
          "movement": null
        },
        {
          "tier": 1,
          "label": "Super Bowl",
          "market_name": "NFL Super Bowl Winner",
          "market_id": 25,
          "probability": 0.0533,
          "rank": null,
          "movement": null
        }
      ],
      "upcoming_events": [
        {
          "id": 9239010,
          "sport": "americanfootball_nfl",
          "sport_name": "NFL",
          "away_team": "Dallas Cowboys",
          "home_team": "Philadelphia Eagles",
          "commence_time": "2026-12-20T18:00:00Z",
          "status": "scheduled",
          "is_home": true,
          "win_probability": 0.64
        }
      ],
      "recent_events": [],
      "futures": [
        {
          "outcome_id": 101,
          "outcome_name": "Philadelphia Eagles",
          "market_id": 2,
          "market_name": "NFC East Division Winner",
          "market_tier": 4,
          "category": "football",
          "source": "kalshi",
          "probability": 0.68,
          "probability_change_24h": null,
          "rank": 1,
          "total_outcomes": 4,
          "resolution_date": null,
          "is_winner": false,
          "matched_team": null,
          "canonical_market_key": null
        },
        {
          "outcome_id": 102,
          "outcome_name": "Philadelphia Eagles",
          "market_id": 25,
          "market_name": "NFL Super Bowl Winner",
          "market_tier": 1,
          "category": "football",
          "source": "kalshi",
          "probability": 0.053,
          "probability_change_24h": null,
          "rank": 4,
          "total_outcomes": 32,
          "resolution_date": null,
          "is_winner": false,
          "matched_team": null,
          "canonical_market_key": null
        },
        {
          "outcome_id": 103,
          "outcome_name": "Philadelphia Eagles",
          "market_id": 50,
          "market_name": "Pro Football: 2026-27 Defensive Player of the Year",
          "market_tier": 3,
          "category": "football",
          "source": "kalshi",
          "probability": 0.14,
          "probability_change_24h": null,
          "rank": 2,
          "total_outcomes": 12,
          "resolution_date": null,
          "is_winner": false,
          "matched_team": null,
          "canonical_market_key": null
        }
      ]
    }
    """#

    private func decodeJSON<T: Decodable>(_ type: T.Type, json: String) throws -> T {
        let dec = JSONDecoder()
        dec.keyDecodingStrategy = .convertFromSnakeCase
        return try dec.decode(T.self, from: Data(json.utf8))
    }

    private func makeHostedTeam(
        teamPageDelayMs: UInt64,
        gridDelayMs: UInt64,
        gridBudget: Duration = .milliseconds(1500),
        dynamicTypeSize: DynamicTypeSize = .large,
        height: CGFloat = 1280
    ) throws -> (UIWindow, TraitContainer14341, String) {
        let teamPage = try decodeJSON(TeamPageResponse.self, json: Self.teamPageJSON)
        let grid = try decodeJSON(ChampionshipGridResponse.self, json: Self.gridJSON)

        let suiteName = "team-hold-still-\(UUID().uuidString)"
        let defaults = UserDefaults(suiteName: suiteName)!
        let pinManager = PinManager(defaults: defaults, allowLegacyGuestPins: false)
        let navCoordinator = NavigationCoordinator()
        let authManager = AuthManager(restoreOnInit: false)
        let followManager = FollowManager295A(defaults: defaults)
        let alertsPrompt = GameAlertsPromptController295A(defaults: defaults, requestPermissionHandler: {})

        let width: CGFloat = 390
        let uiSize: UIContentSizeCategory = {
            switch dynamicTypeSize {
            case .xxxLarge: return .extraExtraExtraLarge
            case .accessibility3: return .accessibilityExtraLarge
            default: return .large
            }
        }()

        let view = NavigationStack {
            TeamDetailView(
                slug: "philadelphia-eagles",
                teamPageFetchForTest: { _ in
                    if teamPageDelayMs > 0 {
                        try await Task.sleep(for: .milliseconds(teamPageDelayMs))
                    }
                    return teamPage
                },
                championshipGridFetchForTest: { _ in
                    if gridDelayMs > 0 {
                        try await Task.sleep(for: .milliseconds(gridDelayMs))
                    }
                    return grid
                },
                futuresDetailFetchForTest: { id in
                    throw APIError.httpError(statusCode: 404, body: "unused \(id)")
                },
                gridLoadBudget: gridBudget
            )
            .navigationBarTitleDisplayMode(.inline)
        }
        .frame(width: width, height: height, alignment: .topLeading)
        .background(Color(UIColor.systemGroupedBackground))
        .environment(\.horizontalSizeClass, .compact)
        .environment(\.colorScheme, .light)
        .environment(\.dynamicTypeSize, dynamicTypeSize)
        .environmentObject(pinManager)
        .environmentObject(navCoordinator)
        .environmentObject(authManager)
        .environment(\.followManager295A, followManager)
        .environment(\.gameAlertsPrompt295A, alertsPrompt)

        let host = hostForMeasurement(view, at: dynamicTypeSize)
        host.view.backgroundColor = UIColor.systemGroupedBackground

        let traits = UITraitCollection(traitsFrom: [
            UITraitCollection(horizontalSizeClass: .compact),
            UITraitCollection(userInterfaceStyle: .light),
            UITraitCollection(preferredContentSizeCategory: uiSize),
        ])
        let container = TraitContainer14341(child: host, traits: traits)
        let frame = CGRect(x: 0, y: 0, width: width, height: height)
        container.view.frame = frame

        let scene = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first
        let window: UIWindow = scene.map { UIWindow(windowScene: $0) } ?? UIWindow(frame: frame)
        window.frame = frame
        window.overrideUserInterfaceStyle = .light
        window.rootViewController = container
        window.isHidden = false
        window.makeKeyAndVisible()
        container.view.setNeedsLayout()
        container.view.layoutIfNeeded()
        return (window, container, suiteName)
    }

    private func snapshot(_ container: UIViewController, height: CGFloat) -> UIImage {
        container.view.setNeedsLayout()
        container.view.layoutIfNeeded()
        let fmt = UIGraphicsImageRendererFormat()
        fmt.scale = 2.0
        fmt.opaque = true
        return UIGraphicsImageRenderer(size: CGSize(width: 390, height: height), format: fmt).image { _ in
            container.view.drawHierarchy(in: container.view.bounds, afterScreenUpdates: true)
        }
    }

    private func ocrObservations(_ image: UIImage, heightPt: CGFloat) throws -> [TextObservation14341] {
        guard let cg = image.cgImage else { return [] }
        let req = VNRecognizeTextRequest()
        req.recognitionLevel = .accurate
        req.usesLanguageCorrection = false
        try VNImageRequestHandler(cgImage: cg, options: [:]).perform([req])
        return (req.results ?? []).compactMap { obs in
            guard let top = obs.topCandidates(1).first else { return nil }
            let topNormalized = 1.0 - (obs.boundingBox.origin.y + obs.boundingBox.size.height)
            return TextObservation14341(text: top.string, topY: topNormalized * heightPt)
        }
    }

    private func topY(containing needle: String, in observations: [TextObservation14341]) -> CGFloat? {
        observations
            .filter { $0.text.localizedCaseInsensitiveContains(needle) }
            .map(\.topY)
            .min()
    }

    private func saveRenderIfRequested(_ image: UIImage, filename: String) throws {
        let env = ProcessInfo.processInfo.environment
        guard let dir = env["BL_14341_TEAM_RENDER_DIR"] ?? env["TEST_RUNNER_BL_14341_TEAM_RENDER_DIR"],
              !dir.isEmpty,
              let png = image.pngData() else {
            return
        }
        let url = URL(fileURLWithPath: dir, isDirectory: true).appendingPathComponent(filename)
        try FileManager.default.createDirectory(at: url.deletingLastPathComponent(), withIntermediateDirectories: true)
        try png.write(to: url)
    }

    func testSlowChampionshipGridArrivesBeforeFirstContentPaintHoldStillDefault() async throws {
        let height: CGFloat = 1280
        let (window, container, suiteName) = try makeHostedTeam(
            teamPageDelayMs: 80,
            gridDelayMs: 260,
            gridBudget: .milliseconds(1500),
            dynamicTypeSize: .large,
            height: height
        )
        defer {
            window.isHidden = true
            window.rootViewController = nil
            UserDefaults.standard.removePersistentDomain(forName: suiteName)
        }

        // While grid is still in flight (~180ms), TeamDetailView must still be in its initial loading state
        // rather than painting unpruned Season Futures without Division Race and deleting/shifting later.
        try? await Task.sleep(for: .milliseconds(180))
        let obsLoading = try ocrObservations(snapshot(container, height: height), heightPt: height)
        let loadingText = obsLoading.map(\.text).joined(separator: " ")
        XCTAssertFalse(
            loadingText.localizedCaseInsensitiveContains("NFC East Division Winner"),
            "Season Futures painted redundant division row before Division Race resolved: \(loadingText)"
        )

        // First content frame after atomic batch resolves (~480ms total -> 0s after reveal)
        try? await Task.sleep(for: .milliseconds(320))
        let img0 = snapshot(container, height: height)
        try saveRenderIfRequested(img0, filename: "team-after-default-390.png")
        let obs0 = try ocrObservations(img0, heightPt: height)
        let text0 = obs0.map(\.text).joined(separator: " ")

        XCTAssertTrue(text0.localizedCaseInsensitiveContains("Championship Path"), "Missing Championship Path on frame 1: \(text0)")
        XCTAssertTrue(text0.localizedCaseInsensitiveContains("Upcoming"), "Missing Upcoming on frame 1: \(text0)")
        XCTAssertTrue(text0.localizedCaseInsensitiveContains("Division Race"), "Missing Division Race on frame 1: \(text0)")
        XCTAssertTrue(text0.localizedCaseInsensitiveContains("Season Futures"), "Missing Season Futures on frame 1: \(text0)")
        XCTAssertTrue(text0.localizedCaseInsensitiveContains("Defensive Player"), "Expected Season Futures row missing: \(text0)")
        XCTAssertFalse(text0.localizedCaseInsensitiveContains("NFC East Division Winner"), "Redundant Division row should already be pruned on frame 1: \(text0)")

        let pathY0 = try XCTUnwrap(topY(containing: "Championship Path", in: obs0))
        let upcomingY0 = try XCTUnwrap(topY(containing: "Upcoming", in: obs0))
        let raceY0 = try XCTUnwrap(topY(containing: "Division Race", in: obs0))
        let futuresY0 = try XCTUnwrap(topY(containing: "Season Futures", in: obs0))

        try? await Task.sleep(for: .milliseconds(550))
        let obs1 = try ocrObservations(snapshot(container, height: height), heightPt: height)
        let pathY1 = try XCTUnwrap(topY(containing: "Championship Path", in: obs1))
        let upcomingY1 = try XCTUnwrap(topY(containing: "Upcoming", in: obs1))
        let raceY1 = try XCTUnwrap(topY(containing: "Division Race", in: obs1))
        let futuresY1 = try XCTUnwrap(topY(containing: "Season Futures", in: obs1))

        XCTAssertLessThanOrEqual(abs(pathY1 - pathY0), 1.0, "Championship Path shifted 0s->1s (\(pathY0) -> \(pathY1))")
        XCTAssertLessThanOrEqual(abs(upcomingY1 - upcomingY0), 1.0, "Upcoming shifted 0s->1s (\(upcomingY0) -> \(upcomingY1))")
        XCTAssertLessThanOrEqual(abs(raceY1 - raceY0), 1.0, "Division Race shifted 0s->1s (\(raceY0) -> \(raceY1))")
        XCTAssertLessThanOrEqual(abs(futuresY1 - futuresY0), 1.0, "Season Futures shifted 0s->1s (\(futuresY0) -> \(futuresY1))")

        try? await Task.sleep(for: .milliseconds(1950))
        let obs3 = try ocrObservations(snapshot(container, height: height), heightPt: height)
        let pathY3 = try XCTUnwrap(topY(containing: "Championship Path", in: obs3))
        let upcomingY3 = try XCTUnwrap(topY(containing: "Upcoming", in: obs3))
        let raceY3 = try XCTUnwrap(topY(containing: "Division Race", in: obs3))
        let futuresY3 = try XCTUnwrap(topY(containing: "Season Futures", in: obs3))

        XCTAssertLessThanOrEqual(abs(pathY3 - pathY0), 1.0, "Championship Path shifted 0s->3s (\(pathY0) -> \(pathY3))")
        XCTAssertLessThanOrEqual(abs(upcomingY3 - upcomingY0), 1.0, "Upcoming shifted 0s->3s (\(upcomingY0) -> \(upcomingY3))")
        XCTAssertLessThanOrEqual(abs(raceY3 - raceY0), 1.0, "Division Race shifted 0s->3s (\(raceY0) -> \(raceY3))")
        XCTAssertLessThanOrEqual(abs(futuresY3 - futuresY0), 1.0, "Season Futures shifted 0s->3s (\(futuresY0) -> \(futuresY3))")
    }

    func testSlowChampionshipGridHoldStillXXXLarge() async throws {
        let height: CGFloat = 1600
        let (window, container, suiteName) = try makeHostedTeam(
            teamPageDelayMs: 60,
            gridDelayMs: 220,
            gridBudget: .milliseconds(1500),
            dynamicTypeSize: .xxxLarge,
            height: height
        )
        defer {
            window.isHidden = true
            window.rootViewController = nil
            UserDefaults.standard.removePersistentDomain(forName: suiteName)
        }

        try? await Task.sleep(for: .milliseconds(480))
        let img0 = snapshot(container, height: height)
        try saveRenderIfRequested(img0, filename: "team-after-xxxl-390.png")
        let obs0 = try ocrObservations(img0, heightPt: height)
        let text0 = obs0.map(\.text).joined(separator: " ")

        XCTAssertTrue(text0.localizedCaseInsensitiveContains("Division Race"), "Missing Division Race at XXXLarge: \(text0)")
        XCTAssertTrue(text0.localizedCaseInsensitiveContains("Season Futures"), "Missing Season Futures at XXXLarge: \(text0)")
        let raceY0 = try XCTUnwrap(topY(containing: "Division Race", in: obs0))
        let futuresY0 = try XCTUnwrap(topY(containing: "Season Futures", in: obs0))

        try? await Task.sleep(for: .milliseconds(600))
        let obs1 = try ocrObservations(snapshot(container, height: height), heightPt: height)
        let raceY1 = try XCTUnwrap(topY(containing: "Division Race", in: obs1))
        let futuresY1 = try XCTUnwrap(topY(containing: "Season Futures", in: obs1))

        XCTAssertLessThanOrEqual(abs(raceY1 - raceY0), 1.0, "XXXLarge Division Race shifted (\(raceY0) -> \(raceY1))")
        XCTAssertLessThanOrEqual(abs(futuresY1 - futuresY0), 1.0, "XXXLarge Season Futures shifted (\(futuresY0) -> \(futuresY1))")
    }

    func testGridExceedingBudgetDoesNotPostDrawInsertDivisionRace() async throws {
        let height: CGFloat = 1280
        let (window, container, suiteName) = try makeHostedTeam(
            teamPageDelayMs: 40,
            gridDelayMs: 500,
            gridBudget: .milliseconds(120),
            dynamicTypeSize: .large,
            height: height
        )
        defer {
            window.isHidden = true
            window.rootViewController = nil
            UserDefaults.standard.removePersistentDomain(forName: suiteName)
        }

        // After teamPage (40ms) + gridBudget (120ms), page must reveal cleanly without Division Race.
        try? await Task.sleep(for: .milliseconds(260))
        let obs0 = try ocrObservations(snapshot(container, height: height), heightPt: height)
        let text0 = obs0.map(\.text).joined(separator: " ")
        XCTAssertTrue(text0.localizedCaseInsensitiveContains("Upcoming"), "Team page stayed stuck when grid timed out: \(text0)")
        XCTAssertTrue(text0.localizedCaseInsensitiveContains("Season Futures"), "Missing Season Futures on grid timeout: \(text0)")
        XCTAssertFalse(text0.localizedCaseInsensitiveContains("Division Race"), "Division Race should not be rendered after budget expiry: \(text0)")
        let upcomingY0 = try XCTUnwrap(topY(containing: "Upcoming", in: obs0))
        let futuresY0 = try XCTUnwrap(topY(containing: "Season Futures", in: obs0))

        // Wait past 500ms grid delay — page must NOT post-draw insert Division Race or delete rows.
        try? await Task.sleep(for: .milliseconds(550))
        let obsLate = try ocrObservations(snapshot(container, height: height), heightPt: height)
        let textLate = obsLate.map(\.text).joined(separator: " ")
        XCTAssertFalse(textLate.localizedCaseInsensitiveContains("Division Race"), "Timed-out grid must not insert Division Race post-draw: \(textLate)")
        let upcomingYLate = try XCTUnwrap(topY(containing: "Upcoming", in: obsLate))
        let futuresYLate = try XCTUnwrap(topY(containing: "Season Futures", in: obsLate))
        XCTAssertLessThanOrEqual(abs(upcomingYLate - upcomingY0), 1.0, "Upcoming shifted after grid timeout")
        XCTAssertLessThanOrEqual(abs(futuresYLate - futuresY0), 1.0, "Season Futures shifted after grid timeout")
    }
}
