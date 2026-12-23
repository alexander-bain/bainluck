import Foundation
import SwiftUI
import UIKit
import Vision
import XCTest
@testable import Bain_Luck

/// #15829 Item 1 — Side-by-side render & parity verification for the exact same
/// games drawn on My Stuff (`MyStuffLandingView295A`) vs Sports (`FeedView`) at 390pt.
@MainActor
final class MyStuffVsSportsCardParity15829Tests: XCTestCase {

    private nonisolated struct StaticSportsProvider15829: SportsFeedProviding, @unchecked Sendable {
        let main: FeedResponse
        let backfill: FeedResponse
        let grouped: GroupedFeedResponse

        nonisolated func fetchSportsFeed() async throws -> FeedResponse { main }
        nonisolated func fetchSportsEventBackfill(limit: Int) async throws -> FeedResponse { backfill }
        nonisolated func fetchSportsGroupedFeed(limit: Int) async throws -> GroupedFeedResponse { grouped }
    }

    private final class TraitContainer15829: UIViewController {
        let child: UIViewController
        let traits: UITraitCollection

        init(child: UIViewController, traits: UITraitCollection) {
            self.child = child
            self.traits = traits
            super.init(nibName: nil, bundle: nil)
        }

        required init?(coder: NSCoder) { fatalError("unused") }

        override func viewDidLoad() {
            super.viewDidLoad()
            addChild(child)
            child.view.frame = view.bounds
            child.view.autoresizingMask = [.flexibleWidth, .flexibleHeight]
            view.addSubview(child.view)
            child.didMove(toParent: self)
            setOverrideTraitCollection(traits, forChild: child)
        }
    }

    func testSideBySideSameGameOnMyStuffAndSports() async throws {
        let now = Date()
        let iso = ISO8601DateFormatter()
        let liveCommence = iso.string(from: now.addingTimeInterval(-4200))
        let tonightCommence = iso.string(from: now.addingTimeInterval(3 * 3600))
        let tomorrowCommence = iso.string(from: now.addingTimeInterval(27 * 3600))

        let dec = JSONDecoder()
        dec.keyDecodingStrategy = .convertFromSnakeCase

        let liveJSON = """
        {
          "id": 9158291,
          "sport": "basketball_nba",
          "sport_name": "NBA",
          "away_team": "Miami Heat",
          "home_team": "Boston Celtics",
          "commence_time": "\(liveCommence)",
          "status": "live",
          "away_score": 78,
          "home_score": 84,
          "away_team_data": {"team_id": 14, "slug": "miami-heat", "abbreviation": "MIA", "primary_color": "#98002E"},
          "home_team_data": {"team_id": 2, "slug": "boston-celtics", "abbreviation": "BOS", "primary_color": "#007A33"},
          "espn": {"period": "Q3", "game_clock": "4:18", "broadcast": "ESPN"},
          "current_odds": {
            "away_probability": 0.34,
            "home_probability": 0.66,
            "projected_away_score": 103.4,
            "projected_home_score": 112.6,
            "bookmaker_count": 18
          },
          "opening_odds": {"away_probability": 0.41, "home_probability": 0.59}
        }
        """

        let tonightJSON = """
        {
          "id": 9158292,
          "sport": "basketball_nba",
          "sport_name": "NBA",
          "away_team": "Boston Celtics",
          "home_team": "New York Knicks",
          "commence_time": "\(tonightCommence)",
          "status": "scheduled",
          "away_team_data": {"team_id": 2, "slug": "boston-celtics", "abbreviation": "BOS", "primary_color": "#007A33"},
          "home_team_data": {"team_id": 18, "slug": "new-york-knicks", "abbreviation": "NYK", "primary_color": "#006BB6"},
          "espn": {"broadcast": "TNT"},
          "current_odds": {
            "away_probability": 0.54,
            "home_probability": 0.46,
            "projected_away_score": 114.2,
            "projected_home_score": 111.8,
            "bookmaker_count": 21
          },
          "opening_odds": {"away_probability": 0.49, "home_probability": 0.51}
        }
        """

        let tomorrowNoProjJSON = """
        {
          "id": 9158293,
          "sport": "basketball_nba",
          "sport_name": "NBA",
          "away_team": "Washington Wizards",
          "home_team": "Boston Celtics",
          "commence_time": "\(tomorrowCommence)",
          "status": "scheduled",
          "away_team_data": {"team_id": 27, "slug": "washington-wizards", "abbreviation": "WAS", "primary_color": "#002B5C"},
          "home_team_data": {"team_id": 2, "slug": "boston-celtics", "abbreviation": "BOS", "primary_color": "#007A33"},
          "current_odds": {
            "away_probability": 0.17,
            "home_probability": 0.83,
            "bookmaker_count": 0
          }
        }
        """

        let feedJSON = """
        {
          "items": [
            {"type": "event", "score": 95, "data": \(liveJSON)},
            {"type": "event", "score": 90, "reason": "Virtually even", "data": \(tonightJSON)},
            {"type": "event", "score": 82, "data": \(tomorrowNoProjJSON)}
          ],
          "total": 3,
          "limit": 50,
          "offset": 0,
          "has_more": false
        }
        """

        let teamPageJSON = """
        {
          "team": {
            "id": 2,
            "name": "Boston Celtics",
            "slug": "boston-celtics",
            "sport_key": "basketball_nba",
            "sport_name": "NBA",
            "abbreviation": "BOS",
            "primary_color": "#007A33",
            "record": "19-7"
          },
          "upcoming_events": [
            {
              "id": 9158291,
              "home_team": "Boston Celtics",
              "away_team": "Miami Heat",
              "home_score": 84,
              "away_score": 78,
              "status": "live",
              "commence_time": "\(liveCommence)",
              "start_is_tbd": false,
              "sport_key": "basketball_nba",
              "is_home": true,
              "opponent": "Miami Heat",
              "win_probability": 0.66,
              "bookmaker_count": 18,
              "pregame_win_probability": 0.59
            },
            {
              "id": 9158292,
              "home_team": "New York Knicks",
              "away_team": "Boston Celtics",
              "status": "scheduled",
              "commence_time": "\(tonightCommence)",
              "start_is_tbd": false,
              "sport_key": "basketball_nba",
              "is_home": false,
              "opponent": "New York Knicks",
              "win_probability": 0.54,
              "bookmaker_count": 21
            },
            {
              "id": 9158293,
              "home_team": "Boston Celtics",
              "away_team": "Washington Wizards",
              "status": "scheduled",
              "commence_time": "\(tomorrowCommence)",
              "start_is_tbd": false,
              "sport_key": "basketball_nba",
              "is_home": true,
              "opponent": "Washington Wizards",
              "win_probability": 0.83,
              "bookmaker_count": 0
            }
          ],
          "recent_events": [],
          "championship_path": [],
          "futures": []
        }
        """

        let feed = try dec.decode(FeedResponse.self, from: Data(feedJSON.utf8))
        let emptyBackfill = try dec.decode(FeedResponse.self, from: Data(#"{"items":[],"total":0,"limit":200,"offset":0,"has_more":false}"#.utf8))
        let emptyGrouped = try dec.decode(GroupedFeedResponse.self, from: Data(#"{"feed":[],"total":0,"limit":20,"offset":0}"#.utf8))
        let teamPage = try dec.decode(TeamPageResponse.self, from: Data(teamPageJSON.utf8))

        let liveEv = try XCTUnwrap(feed.items[0].event)
        let tonightEv = try XCTUnwrap(feed.items[1].event)
        let tomorrowEv = try XCTUnwrap(feed.items[2].event)

        let suite = "MyStuffVsSportsCardParity15829.\(UUID().uuidString)"
        let defaults = UserDefaults(suiteName: suite)!
        defer { defaults.removePersistentDomain(forName: suite) }

        let followManager = FollowManager295A(defaults: defaults)
        _ = followManager.toggle(.team(slug: "boston-celtics", teamId: 2, name: "Boston Celtics", sportKey: "basketball_nba"))
        let pinManager = PinManager(defaults: defaults, allowLegacyGuestPins: false)
        let alertsPrompt = GameAlertsPromptController295A(defaults: defaults, requestPermissionHandler: {})
        let authManager = AuthManager(restoreOnInit: false)
        let navCoordinator = NavigationCoordinator()

        let sportsVM = FeedViewModel(
            client: StaticSportsProvider15829(main: feed, backfill: emptyBackfill, grouped: emptyGrouped),
            telemetry: nil,
            autoRefreshEnabled: false
        )
        await sportsVM.startLoad()

        let samePayloadSnapshot = MyStuffLandingViewModel295A.PreloadedSnapshot(
            liveEvents: [(liveEv, false)],
            nextEvents: [(tonightEv, false), (tomorrowEv, false)]
        )

        let briefAdapted = teamPage.upcomingEvents.map {
            SearchEventCardAdapter183A.fromTeamScheduleBrief($0, team: teamPage.team)
        }
        let briefSnapshot = MyStuffLandingViewModel295A.PreloadedSnapshot(
            liveEvents: [(briefAdapted[0].feedEvent, briefAdapted[0].awayReadingIsServerVerified)],
            nextEvents: [
                (briefAdapted[1].feedEvent, briefAdapted[1].awayReadingIsServerVerified),
                (briefAdapted[2].feedEvent, briefAdapted[2].awayReadingIsServerVerified)
            ]
        )

        let height: CGFloat = 1040

        let myStuffSameImg = await renderViewport(
            view: NavigationStack {
                MyStuffLandingView295A(
                    landingVM: MyStuffLandingViewModel295A(preloaded: samePayloadSnapshot),
                    path: .constant(NavigationPath()),
                    onOpenDiscover: {},
                    onManagePins: {},
                    onRefresh: {}
                )
                .navigationTitle("My Stuff")
                .navigationBarTitleDisplayMode(.large)
            },
            width: 390,
            height: height,
            scheme: .light,
            followManager: followManager,
            pinManager: pinManager,
            alertsPrompt: alertsPrompt,
            authManager: authManager,
            navCoordinator: navCoordinator
        )

        let myStuffBriefImg = await renderViewport(
            view: NavigationStack {
                MyStuffLandingView295A(
                    landingVM: MyStuffLandingViewModel295A(preloaded: briefSnapshot),
                    path: .constant(NavigationPath()),
                    onOpenDiscover: {},
                    onManagePins: {},
                    onRefresh: {}
                )
                .navigationTitle("My Stuff")
                .navigationBarTitleDisplayMode(.large)
            },
            width: 390,
            height: height,
            scheme: .light,
            followManager: followManager,
            pinManager: pinManager,
            alertsPrompt: alertsPrompt,
            authManager: authManager,
            navCoordinator: navCoordinator
        )

        let sportsImg = await renderViewport(
            view: FeedView(viewModel: sportsVM),
            width: 390,
            height: height,
            scheme: .light,
            followManager: followManager,
            pinManager: pinManager,
            alertsPrompt: alertsPrompt,
            authManager: authManager,
            navCoordinator: navCoordinator
        )

        let samePairSheet = combineSideBySide(
            left: myStuffSameImg, leftLabel: "My Stuff (390pt, same payload)",
            right: sportsImg, rightLabel: "Sports (390pt, same payload)"
        )
        let briefPairSheet = combineSideBySide(
            left: myStuffBriefImg, leftLabel: "My Stuff (390pt, /api/teams/{slug} brief)",
            right: sportsImg, rightLabel: "Sports (390pt, /api/feed?mode=sports)"
        )

        let env = ProcessInfo.processInfo.environment
        if let outDir = env["BUILDER_C_RENDER_15829_DIR"] ?? env["TEST_RUNNER_BUILDER_C_RENDER_15829_DIR"],
           !outDir.isEmpty {
            try FileManager.default.createDirectory(atPath: outDir, withIntermediateDirectories: true)
            let dirURL = URL(fileURLWithPath: outDir, isDirectory: true)
            try myStuffSameImg.pngData()?.write(to: dirURL.appendingPathComponent("mystuff-same-390.png"))
            try myStuffBriefImg.pngData()?.write(to: dirURL.appendingPathComponent("mystuff-brief-390.png"))
            try sportsImg.pngData()?.write(to: dirURL.appendingPathComponent("sports-390.png"))
            try samePairSheet.pngData()?.write(to: dirURL.appendingPathComponent("side-by-side-same-payload-390.png"))
            try briefPairSheet.pngData()?.write(to: dirURL.appendingPathComponent("side-by-side-brief-vs-sports-390.png"))
        }

        let myStuffOCR = try ocrLines(myStuffSameImg).joined(separator: " | ")
        let sportsOCR = try ocrLines(sportsImg).joined(separator: " | ")
        XCTAssertTrue(myStuffOCR.contains("Boston Celtics") || myStuffOCR.contains("Celtics"), "Missing Celtics on My Stuff: \(myStuffOCR)")
        XCTAssertTrue(sportsOCR.contains("Boston Celtics") || sportsOCR.contains("Celtics"), "Missing Celtics on Sports: \(sportsOCR)")

        // #15829 parity guards at 390pt Light:
        // 1. In-row team Follow chips omitted on My Stuff game rows just like Sports (495: A / #13013).
        XCTAssertFalse(myStuffOCR.contains("Follow"), "My Stuff game rows must omit Follow chips to match Sports: \(myStuffOCR)")
        XCTAssertFalse(myStuffOCR.contains("Following"), "My Stuff game rows must omit Following chips to match Sports: \(myStuffOCR)")

        // 2. Same game data renders identical core badges/columns on both screens when sharing FeedEventData.
        for token in ["Heat", "Celtics", "Knicks", "Wizards", "ESPN", "TNT", "Proj.", "Chance", "Score", "Now", "34%", "66%", "54%", "46%", "17%", "83%"] {
            XCTAssertTrue(myStuffOCR.contains(token), "My Stuff missing '\(token)': \(myStuffOCR)")
            XCTAssertTrue(sportsOCR.contains(token), "Sports missing '\(token)': \(sportsOCR)")
        }

        // 3. No truncation ellipsis on either screen at 390pt.
        XCTAssertFalse(myStuffOCR.contains("…"), "Unexpected ellipsis on My Stuff 390pt: \(myStuffOCR)")
        XCTAssertFalse(sportsOCR.contains("…"), "Unexpected ellipsis on Sports 390pt: \(sportsOCR)")

        // 4. Grouped container continuity guard: the two "Next for you" games must sit
        //    in one continuous white container on 390pt compact width (zero DS.surface split gap).
        XCTAssertTrue(
            hasContinuousWhiteGroupedSectionBetweenFirstAndSecondUpcomingRow(in: myStuffSameImg),
            "Next for you consecutive games must share one continuous grouped container without a 10pt page-background split"
        )

        // 5. ContextMenu and grouped-row shell wired on MyStuffLandingView295A game rows (parity with FeedView).
        let landingSrc = try String(
            contentsOf: URL(fileURLWithPath: #filePath)
                .deletingLastPathComponent()
                .deletingLastPathComponent()
                .appendingPathComponent("Bain Luck/Views/MyStuffLandingView295A.swift"),
            encoding: .utf8
        )
        XCTAssertTrue(landingSrc.contains("showsTeamFollowBar: false"), "MyStuffLandingView295A must pass showsTeamFollowBar: false")
        XCTAssertTrue(landingSrc.contains("CardContextMenu("), "MyStuffLandingView295A must attach CardContextMenu on event rows")
        XCTAssertTrue(landingSrc.contains("MyStuffCardRowShell15829"), "MyStuffLandingView295A must wrap rows in MyStuffCardRowShell15829 reading @Environment(\\.myStuffGroupedRow15829)")
    }

    private func hasContinuousWhiteGroupedSectionBetweenFirstAndSecondUpcomingRow(in image: UIImage) -> Bool {
        guard let cg = image.cgImage,
              let data = cg.dataProvider?.data,
              let ptr = CFDataGetBytePtr(data) else {
            return false
        }
        let width = cg.width
        let height = cg.height
        let bytesPerPixel = cg.bitsPerPixel / 8
        let bytesPerRow = cg.bytesPerRow
        guard bytesPerPixel >= 3 else { return false }

        // Check vertical band covering "Next for you" (50% to 88% down in 1040pt canvas)
        // at x = 22pt (inside card box edge, left of leading-inset Divider).
        let probeX = min(width - 1, Int(22.0 * image.scale))
        let yStart = Int(Double(height) * 0.50)
        let yEnd = Int(Double(height) * 0.88)
        var maxPureWhiteRun = 0
        var currentRun = 0
        for y in yStart..<yEnd {
            let offset = y * bytesPerRow + probeX * bytesPerPixel
            let r = ptr[offset]
            let g = ptr[offset + 1]
            let b = ptr[offset + 2]
            if r >= 252 && g >= 252 && b >= 252 {
                currentRun += 1
                maxPureWhiteRun = max(maxPureWhiteRun, currentRun)
            } else {
                currentRun = 0
            }
        }
        // Two combined game cards inside one grouped box exceed 280pt (~560px @ 2x) continuously at x=22pt,
        // whereas individual boxed cards split every ~115pt (~230px @ 2x) across a 10pt DS.surface gap.
        return maxPureWhiteRun >= Int(280.0 * image.scale)
    }

    private func combineSideBySide(
        left: UIImage,
        leftLabel: String,
        right: UIImage,
        rightLabel: String
    ) -> UIImage {
        let headerH: CGFloat = 34
        let gap: CGFloat = 16
        let pad: CGFloat = 12
        let w = pad * 2 + left.size.width + gap + right.size.width
        let h = pad * 2 + headerH + max(left.size.height, right.size.height)
        let fmt = UIGraphicsImageRendererFormat()
        fmt.scale = 2.0
        fmt.opaque = true
        fmt.preferredRange = .standard
        return UIGraphicsImageRenderer(size: CGSize(width: w, height: h), format: fmt).image { ctx in
            UIColor(white: 0.91, alpha: 1.0).setFill()
            ctx.fill(CGRect(x: 0, y: 0, width: w, height: h))
            let attrs: [NSAttributedString.Key: Any] = [
                .font: UIFont.systemFont(ofSize: 15, weight: .bold),
                .foregroundColor: UIColor.label
            ]
            (leftLabel as NSString).draw(at: CGPoint(x: pad, y: pad + 4), withAttributes: attrs)
            (rightLabel as NSString).draw(at: CGPoint(x: pad + left.size.width + gap, y: pad + 4), withAttributes: attrs)
            left.draw(in: CGRect(x: pad, y: pad + headerH, width: left.size.width, height: left.size.height))
            right.draw(in: CGRect(x: pad + left.size.width + gap, y: pad + headerH, width: right.size.width, height: right.size.height))
        }
    }

    private func renderViewport<V: View>(
        view: V,
        width: CGFloat,
        height: CGFloat,
        scheme: ColorScheme,
        followManager: FollowManager295A,
        pinManager: PinManager,
        alertsPrompt: GameAlertsPromptController295A,
        authManager: AuthManager,
        navCoordinator: NavigationCoordinator
    ) async -> UIImage {
        let wrapped = view
            .frame(width: width, height: height, alignment: .topLeading)
            .environment(\.horizontalSizeClass, .compact)
            .environment(\.colorScheme, scheme)
            .environment(\.dynamicTypeSize, .large)
            .environment(\.followManager295A, followManager)
            .environment(\.gameAlertsPrompt295A, alertsPrompt)
            .environmentObject(pinManager)
            .environmentObject(authManager)
            .environmentObject(navCoordinator)

        let host = hostForMeasurement(wrapped, at: .large)
        host.safeAreaRegions = []
        let traits = UITraitCollection(traitsFrom: [
            UITraitCollection(horizontalSizeClass: .compact),
            UITraitCollection(userInterfaceStyle: scheme == .dark ? .dark : .light),
            UITraitCollection(preferredContentSizeCategory: .large)
        ])
        let container = TraitContainer15829(child: host, traits: traits)
        let frame = CGRect(x: 0, y: 0, width: width, height: height)
        container.view.frame = frame

        let scene = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first
        let window: UIWindow = scene.map { UIWindow(windowScene: $0) } ?? UIWindow(frame: frame)
        window.frame = frame
        window.overrideUserInterfaceStyle = scheme == .dark ? .dark : .light
        window.rootViewController = container
        window.isHidden = false
        window.makeKeyAndVisible()
        defer {
            window.isHidden = true
            window.rootViewController = nil
        }

        for _ in 0..<8 {
            container.view.setNeedsLayout()
            container.view.layoutIfNeeded()
            try? await Task.sleep(for: .milliseconds(50))
        }

        let fmt = UIGraphicsImageRendererFormat()
        fmt.scale = 2.0
        fmt.opaque = true
        fmt.preferredRange = .standard
        return UIGraphicsImageRenderer(size: frame.size, format: fmt).image { _ in
            container.view.drawHierarchy(in: container.view.bounds, afterScreenUpdates: true)
        }
    }

    private func ocrLines(_ image: UIImage) throws -> [String] {
        guard let cg = image.cgImage else { return [] }
        let req = VNRecognizeTextRequest()
        req.recognitionLevel = .accurate
        req.usesLanguageCorrection = false
        try VNImageRequestHandler(cgImage: cg, options: [:]).perform([req])
        return (req.results ?? []).compactMap { $0.topCandidates(1).first?.string }
    }
}
