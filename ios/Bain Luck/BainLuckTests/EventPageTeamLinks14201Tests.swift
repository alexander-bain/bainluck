import Combine
import SwiftUI
import UIKit
import XCTest
@testable import Bain_Luck

#if os(iOS)
private final class Router14201: ObservableObject {
    @Published var path: [Route] = []
}

private struct LinkedGameStack14201: View {
    @ObservedObject var router: Router14201
    let eventId: Int
    let viewModel: EventDetailViewModel
    let displayAsOf: Date
    let celticsPage: TeamPageResponse?

    var body: some View {
        NavigationStack(path: $router.path) {
            EventDetailView(eventId: eventId, viewModel: viewModel, displayAsOf: displayAsOf)
                .navigationDestination(for: Route.self) { route in
                    switch route {
                    case .teamDetail(let slug):
                        if let celticsPage {
                            TeamDetailView(slug: slug, loadedPageForTest: celticsPage)
                        } else {
                            RouteDestination(route: route)
                        }
                    default:
                        RouteDestination(route: route)
                    }
                }
        }
    }
}

private final class TraitOverrideContainer14201: UIViewController {
    private let child: UIViewController
    private let overrideTraits: UITraitCollection

    init(child: UIViewController, traits: UITraitCollection) {
        self.child = child
        self.overrideTraits = traits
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
        child.view.backgroundColor = .clear
        view.addSubview(child.view)
        setOverrideTraitCollection(overrideTraits, forChild: child)
        child.didMove(toParent: self)
    }
}

/// #14201 (Call 78 Change 1) — On a game's page (`EventDetailView` -> `EventSportHeadlineCard12472`),
/// tapping a team's crest or name opens `Route.teamDetail(slug:)`, while list cards on `LeagueGridView`
/// remain single links to `Route.eventDetail` and `+ Follow` chips keep toggling follows.
@MainActor
final class EventPageTeamLinks14201Tests: XCTestCase {

    /// See #11703: UIKit automation mode builds the SwiftUI accessibility tree a unit-test
    /// process otherwise never receives.
    override class func setUp() { super.setUp(); setAutomation(true) }
    override class func tearDown() { setAutomation(false); super.tearDown() }
    private static func setAutomation(_ enabled: Bool) {
        guard let lib = dlopen("/usr/lib/libAccessibility.dylib", RTLD_NOW),
              let symbol = dlsym(lib, "_AXSSetAutomationEnabled") else { return }
        typealias SetEnabled = @convention(c) (Int32) -> Void
        unsafeBitCast(symbol, to: SetEnabled.self)(enabled ? 1 : 0)
    }

    private let fixedNow = ISO8601DateFormatter().date(from: "2026-12-01T18:00:00Z")!

    private struct StubProvider14201: EventDetailProviding {
        let detail: EventDetail
        let history: EventHistoryResponse

        func fetchEvent(id: Int) async throws -> EventDetail { detail }
        func fetchEventHistory(id: Int, hours: Int) async throws -> EventHistoryResponse { history }
        func fetchRelatedFutures(eventId: Int) async throws -> RelatedFuturesResponse {
            let decoder = JSONDecoder()
            decoder.keyDecodingStrategy = .convertFromSnakeCase
            return try decoder.decode(
                RelatedFuturesResponse.self,
                from: Data(#"{"event_id":\#(eventId),"home_team":"\#(detail.homeTeam)","away_team":"\#(detail.awayTeam)","markets":[]}"#.utf8)
            )
        }
        func fetchTeamProgression(eventId: Int) async throws -> TeamProgressionResponse {
            let decoder = JSONDecoder()
            decoder.keyDecodingStrategy = .convertFromSnakeCase
            return try decoder.decode(
                TeamProgressionResponse.self,
                from: Data(#"{"event_id":\#(eventId),"home":null,"away":null}"#.utf8)
            )
        }
        func fetchGameMarkets(eventId: Int) async throws -> GameMarketsResponse {
            let decoder = JSONDecoder()
            decoder.keyDecodingStrategy = .convertFromSnakeCase
            return try decoder.decode(
                GameMarketsResponse.self,
                from: Data(#"{"event_id":\#(eventId),"player_props":[],"period_markets":[],"other_markets":[]}"#.utf8)
            )
        }
        func fetchLineMovement(eventId: Int) async throws -> LineMovementResponse {
            LineMovementResponse(
                eventId: eventId,
                movements: [],
                explanation: nil,
                disagreementExplanation: nil,
                disagreementData: nil,
                context: nil,
                cached: nil,
                createdAt: nil
            )
        }
    }

    private func decoder() -> JSONDecoder {
        let d = JSONDecoder()
        d.keyDecodingStrategy = .convertFromSnakeCase
        return d
    }

    private func decodeEventDetail(_ json: String) throws -> EventDetail {
        try decoder().decode(EventDetail.self, from: Data(json.utf8))
    }

    private func decodeHistory(_ json: String) throws -> EventHistoryResponse {
        try decoder().decode(EventHistoryResponse.self, from: Data(json.utf8))
    }

    private func decodeTeamPage(_ json: String) throws -> TeamPageResponse {
        try decoder().decode(TeamPageResponse.self, from: Data(json.utf8))
    }

    private func finishedNBAEventJSON(includeTeamLinks: Bool) -> String {
        let awayIdentity = includeTeamLinks ? #""team_id": 2, "slug": "boston-celtics","# : ""
        let homeIdentity = includeTeamLinks ? #""team_id": 18, "slug": "new-york-knicks","# : ""
        return """
        {
          "id": 15356780,
          "sport": "basketball_nba",
          "home_team": "New York Knicks",
          "away_team": "Boston Celtics",
          "commence_time": "2026-12-01T00:30:00Z",
          "status": "completed",
          "home_score": 108,
          "away_score": 114,
          "home_team_data": {
            \(homeIdentity)
            "primary_color": "#006BB6",
            "secondary_color": "#F58426",
            "record": "12-8",
            "abbreviation": "NYK"
          },
          "away_team_data": {
            \(awayIdentity)
            "primary_color": "#007A33",
            "secondary_color": "#BA9653",
            "record": "16-4",
            "abbreviation": "BOS"
          },
          "pregame_odds": {
            "home_probability": 0.42,
            "away_probability": 0.58
          },
          "hero_probability": 0.0,
          "hero_probability_away": 1.0,
          "hero_probability_source": "settled",
          "hero_probability_observed_at": "2026-12-01T03:05:00Z"
        }
        """
    }

    // MARK: - Unit Tests: Slug Resolution across States & Sports

    func testFinishedUpcomingAndLiveNBAEventsResolveTeamRouteSlugs() throws {
        let finished = try decodeEventDetail(finishedNBAEventJSON(includeTeamLinks: true))
        let finishedModel = EventSportHeadlines12472.resolve(
            event: finished,
            awayFullName: finished.awayTeam,
            homeFullName: finished.homeTeam,
            liveStatusText: nil,
            hasScore: true,
            numberStreams: false,
            now: fixedNow
        )
        XCTAssertEqual(finishedModel.rows.count, 2)
        XCTAssertEqual(finishedModel.rows[0].role, .away)
        XCTAssertEqual(finishedModel.rows[0].teamRouteSlug, "boston-celtics")
        XCTAssertEqual(finishedModel.rows[1].role, .home)
        XCTAssertEqual(finishedModel.rows[1].teamRouteSlug, "new-york-knicks")

        let upcomingJSON = """
        {
          "id": 15356801,
          "sport": "basketball_nba",
          "home_team": "Miami Heat",
          "away_team": "Boston Celtics",
          "commence_time": "2026-12-03T00:30:00Z",
          "status": "scheduled",
          "home_team_data": { "team_id": 14, "slug": "miami-heat", "abbreviation": "MIA", "record": "10-10" },
          "away_team_data": { "team_id": 2, "slug": "boston-celtics", "abbreviation": "BOS", "record": "16-4" },
          "current_odds": { "home_probability": 0.38, "away_probability": 0.62, "home_rendered_percent": 38, "away_rendered_percent": 62 },
          "hero_probability": 0.38,
          "hero_probability_away": 0.62
        }
        """
        let upcoming = try decodeEventDetail(upcomingJSON)
        let upcomingModel = EventSportHeadlines12472.resolve(
            event: upcoming,
            awayFullName: upcoming.awayTeam,
            homeFullName: upcoming.homeTeam,
            liveStatusText: nil,
            hasScore: false,
            numberStreams: false,
            now: fixedNow
        )
        XCTAssertEqual(upcomingModel.rows[0].teamRouteSlug, "boston-celtics")
        XCTAssertEqual(upcomingModel.rows[1].teamRouteSlug, "miami-heat")

        let liveJSON = """
        {
          "id": 15356802,
          "sport": "basketball_nba",
          "home_team": "New York Knicks",
          "away_team": "Boston Celtics",
          "commence_time": "2026-12-01T17:00:00Z",
          "status": "in_progress",
          "home_score": 52,
          "away_score": 55,
          "home_team_data": { "team_id": 18, "slug": "new-york-knicks", "abbreviation": "NYK" },
          "away_team_data": { "team_id": 2, "slug": "boston-celtics", "abbreviation": "BOS" },
          "current_odds": { "home_probability": 0.44, "away_probability": 0.56, "home_rendered_percent": 44, "away_rendered_percent": 56 },
          "hero_probability": 0.44,
          "hero_probability_away": 0.56,
          "hero_probability_observed_at": "2026-12-01T17:59:30Z"
        }
        """
        let live = try decodeEventDetail(liveJSON)
        let liveModel = EventSportHeadlines12472.resolve(
            event: live,
            awayFullName: live.awayTeam,
            homeFullName: live.homeTeam,
            liveStatusText: "Q2 3:12",
            hasScore: true,
            numberStreams: false,
            now: fixedNow
        )
        XCTAssertEqual(liveModel.rows[0].teamRouteSlug, "boston-celtics")
        XCTAssertEqual(liveModel.rows[1].teamRouteSlug, "new-york-knicks")
    }

    func testTeamRouteSlugFallsBackToTeamIdAndSoccerDrawRemainsUnlinked() throws {
        let idOnly = TeamData(
            primaryColor: nil, secondaryColor: nil, logoSmall: nil, logoLarge: nil,
            record: nil, standings: nil, abbreviation: "BOS", teamId: 2, slug: nil
        )
        let blankSlug = TeamData(
            primaryColor: nil, secondaryColor: nil, logoSmall: nil, logoLarge: nil,
            record: nil, standings: nil, abbreviation: "NYK", teamId: 18, slug: "   "
        )
        let unbacked = TeamData(
            primaryColor: nil, secondaryColor: nil, logoSmall: nil, logoLarge: nil,
            record: nil, standings: nil, abbreviation: nil, teamId: nil, slug: nil
        )
        XCTAssertEqual(EventSportHeadlines12472.teamRouteSlug(for: idOnly), "2")
        XCTAssertEqual(EventSportHeadlines12472.teamRouteSlug(for: blankSlug), "18")
        XCTAssertNil(EventSportHeadlines12472.teamRouteSlug(for: unbacked))
        XCTAssertNil(EventSportHeadlines12472.teamRouteSlug(for: nil))

        let soccerJSON = """
        {
          "id": 9127041,
          "sport": "soccer_epl",
          "home_team": "Arsenal",
          "away_team": "Chelsea",
          "commence_time": "2026-12-01T19:00:00Z",
          "status": "scheduled",
          "home_team_data": { "team_id": 359, "slug": "arsenal-epl", "abbreviation": "ARS" },
          "away_team_data": { "team_id": 363, "slug": "chelsea-epl", "abbreviation": "CHE" },
          "current_odds": { "home_probability": 0.52, "away_probability": 0.24, "draw_probability": 0.24 }
        }
        """
        let soccer = try decodeEventDetail(soccerJSON)
        let model = EventSportHeadlines12472.resolve(
            event: soccer,
            awayFullName: soccer.awayTeam,
            homeFullName: soccer.homeTeam,
            liveStatusText: nil,
            hasScore: false,
            numberStreams: false,
            now: fixedNow
        )
        let homeRow = try XCTUnwrap(model.rows.first { $0.role == .home })
        let drawRow = try XCTUnwrap(model.rows.first { $0.role == .draw })
        let awayRow = try XCTUnwrap(model.rows.first { $0.role == .away })
        XCTAssertEqual(homeRow.teamRouteSlug, "arsenal-epl")
        XCTAssertEqual(awayRow.teamRouteSlug, "chelsea-epl")
        XCTAssertNil(drawRow.teamRouteSlug, "Draw row must never become a team link")
    }

    // MARK: - Source-Level Contract: List Cards & Follow Chip Untouched, Game Page Links to Team Page

    func testNavigationChainAndSurfaceContractsRemainIntact() throws {
        let appRoot = URL(fileURLWithPath: #filePath)
            .deletingLastPathComponent()
            .deletingLastPathComponent()
            .appendingPathComponent("Bain Luck")

        let leagueGrid = try String(contentsOf: appRoot.appendingPathComponent("Views/LeagueGridView.swift"), encoding: .utf8)
        XCTAssertTrue(leagueGrid.contains("NavigationLink(value: Route.eventDetail(id: event.id))"))
        XCTAssertFalse(leagueGrid.contains("Route.teamDetail"), "List cards on LeagueGridView stay one link to the game")

        let followButton = try String(contentsOf: appRoot.appendingPathComponent("Components/FollowButton295A.swift"), encoding: .utf8)
        XCTAssertTrue(followButton.contains("manager.toggle(subject)"), "+ Follow chip must keep toggling follow state")

        let card = try String(contentsOf: appRoot.appendingPathComponent("Components/EventSportHeadlineCard12472.swift"), encoding: .utf8)
        XCTAssertTrue(card.contains("private func competitorIdentityControl("))
        XCTAssertTrue(card.contains("NavigationLink(value: Route.teamDetail(slug: slug))"))
        XCTAssertTrue(card.contains(".buttonStyle(.plain)"))
        XCTAssertTrue(card.contains(".accessibilityIdentifier(teamLinkAccessibilityIdentifier(for: row.role))"))

        let route = try String(contentsOf: appRoot.appendingPathComponent("Views/Route.swift"), encoding: .utf8)
        XCTAssertTrue(route.contains("case .teamDetail(let slug): TeamDetailView(slug: slug)"))

        let teamDetail = try String(contentsOf: appRoot.appendingPathComponent("Views/TeamDetailView.swift"), encoding: .utf8)
        XCTAssertTrue(teamDetail.contains(#"Section("Upcoming")"#))
        XCTAssertTrue(teamDetail.contains("!data.upcomingEvents.isEmpty"))
    }

    // MARK: - Mounted 390x844 Simulator Verification (Light & Dark, Pixel Parity, Accessibility, Team Upcoming)

    func testMountedGamePageTeamLinksZeroPixelShiftInLightAndDarkAndTeamPageUpcoming() async throws {
        let teamJSON = """
        {
          "team": {
            "id": 2,
            "slug": "boston-celtics",
            "name": "Boston Celtics",
            "abbreviation": "BOS",
            "location": "Boston",
            "sport_key": "basketball_nba",
            "sport_name": "NBA",
            "primary_color": "#007A33",
            "secondary_color": "#BA9653",
            "record": "16-4"
          },
          "upcoming_events": [
            {
              "id": 15356801,
              "home_team": "Miami Heat",
              "away_team": "Boston Celtics",
              "status": "scheduled",
              "commence_time": "2026-12-03T00:30:00Z",
              "sport_key": "basketball_nba",
              "is_home": false,
              "opponent": "Miami Heat",
              "win_probability": 0.62
            }
          ],
          "recent_events": [],
          "futures": [],
          "championship_path": []
        }
        """
        let celticsPage = try decodeTeamPage(teamJSON)

        let historyJSON = """
        {
          "event_id": 15356780,
          "home_team": "New York Knicks",
          "away_team": "Boston Celtics",
          "history": [
            { "timestamp": "2026-12-01T00:00:00Z", "home_probability": 0.42, "away_probability": 0.58, "source": "aggregate" },
            { "timestamp": "2026-12-01T01:30:00Z", "home_probability": 0.35, "away_probability": 0.65, "source": "aggregate" },
            { "timestamp": "2026-12-01T02:30:00Z", "home_probability": 0.14, "away_probability": 0.86, "source": "aggregate" },
            { "timestamp": "2026-12-01T03:05:00Z", "home_probability": 0.0, "away_probability": 1.0, "source": "aggregate" }
          ]
        }
        """
        let history = try decodeHistory(historyJSON)
        let linkedEvent = try decodeEventDetail(finishedNBAEventJSON(includeTeamLinks: true))
        let unlinkedEvent = try decodeEventDetail(finishedNBAEventJSON(includeTeamLinks: false))

        // Warm up light and dark mounts before pixel comparison so one-time Metal chart pipeline
        // compilation and tip-state initialization do not skew either snapshot.
        let warmupVM = EventDetailViewModel(
            eventId: unlinkedEvent.id,
            client: StubProvider14201(detail: unlinkedEvent, history: history)
        )
        await warmupVM.load()
        warmupVM.stopRefresh()
        _ = await captureGamePage390(eventId: unlinkedEvent.id, viewModel: warmupVM, scheme: .light)
        _ = await captureGamePage390(eventId: unlinkedEvent.id, viewModel: warmupVM, scheme: .dark)

        for (scheme, schemeName) in [(ColorScheme.light, "light"), (ColorScheme.dark, "dark")] {
            let linkedVM = EventDetailViewModel(
                eventId: linkedEvent.id,
                client: StubProvider14201(detail: linkedEvent, history: history)
            )
            await linkedVM.load()
            linkedVM.stopRefresh()

            let unlinkedVM = EventDetailViewModel(
                eventId: unlinkedEvent.id,
                client: StubProvider14201(detail: unlinkedEvent, history: history)
            )
            await unlinkedVM.load()
            unlinkedVM.stopRefresh()

            let (linkedImage, linkedAX) = await captureGamePage390(
                eventId: linkedEvent.id,
                viewModel: linkedVM,
                scheme: scheme
            )
            let (unlinkedImage, unlinkedAX) = await captureGamePage390(
                eventId: unlinkedEvent.id,
                viewModel: unlinkedVM,
                scheme: scheme
            )

            // Guard pixel identity below y=224px alongside the layout-frame checks.
            // Transient toolbar pill noise is ~10px whereas any link tint/restyle
            // alters thousands of pixels, so a 500px ceiling ignores noise while catching restyles.
            let diffCount = try differingPixelCount(linkedImage, unlinkedImage, startingAtY: 224)
            XCTAssertLessThanOrEqual(
                diffCount, 500,
                "\(schemeName): linking team names & crests altered \(diffCount) pixels compared to unlinked baseline (limit 500)"
            )

            // Guard that linking team names & crests shifts zero layout frames across
            // the team controls, scores, and chart header in both light and dark mode.
            // NavigationLink exposes the link button while unlinked rows use .combine,
            // so compare shared narrow leaf frames (<250pt) cleanly and row minY/height
            // for competitor rows rather than mixing a 330pt container against a 105pt leaf.
            let linkedHeader = try XCTUnwrap(
                linkedAX.first(where: {
                    $0.frame.width > 0 && $0.frame.width < 250
                        && $0.label.localizedCaseInsensitiveContains("Win Probability")
                })?.frame,
                "\(schemeName): missing linked accessibility frame for chart header"
            )
            let unlinkedHeader = try XCTUnwrap(
                unlinkedAX.first(where: {
                    $0.frame.width > 0 && $0.frame.width < 250
                        && $0.label.localizedCaseInsensitiveContains("Win Probability")
                })?.frame,
                "\(schemeName): missing unlinked accessibility frame for chart header"
            )
            XCTAssertEqual(linkedHeader.minX, unlinkedHeader.minX, accuracy: 0.5, "\(schemeName) chart header minX shifted")
            XCTAssertEqual(linkedHeader.minY, unlinkedHeader.minY, accuracy: 0.5, "\(schemeName) chart header minY shifted")
            XCTAssertEqual(linkedHeader.width, unlinkedHeader.width, accuracy: 0.5, "\(schemeName) chart header width shifted")
            XCTAssertEqual(linkedHeader.height, unlinkedHeader.height, accuracy: 0.5, "\(schemeName) chart header height shifted")

            let rowChecks: [(name: String, team: String, score: String)] = [
                ("away row", "Celtics", "114"),
                ("home row", "Knicks", "108"),
            ]
            for check in rowChecks {
                let lLeaf = linkedAX.first(where: {
                    $0.frame.width > 0 && $0.frame.width < 250 && $0.label.contains(check.score)
                })?.frame
                let uLeaf = unlinkedAX.first(where: {
                    $0.frame.width > 0 && $0.frame.width < 250 && $0.label.contains(check.score)
                })?.frame
                if let lLeaf, let uLeaf {
                    XCTAssertEqual(lLeaf.minX, uLeaf.minX, accuracy: 0.5, "\(schemeName) \(check.name) score minX shifted")
                    XCTAssertEqual(lLeaf.minY, uLeaf.minY, accuracy: 0.5, "\(schemeName) \(check.name) score minY shifted")
                    XCTAssertEqual(lLeaf.width, uLeaf.width, accuracy: 0.5, "\(schemeName) \(check.name) score width shifted")
                    XCTAssertEqual(lLeaf.height, uLeaf.height, accuracy: 0.5, "\(schemeName) \(check.name) score height shifted")
                }
                let lTeam = try XCTUnwrap(
                    linkedAX.first(where: { $0.frame.width > 0 && $0.label.contains(check.team) })?.frame,
                    "\(schemeName): missing linked accessibility frame for \(check.name)"
                )
                let uTeam = try XCTUnwrap(
                    unlinkedAX.first(where: { $0.frame.width > 0 && $0.label.contains(check.team) })?.frame,
                    "\(schemeName): missing unlinked accessibility frame for \(check.name)"
                )
                XCTAssertEqual(lTeam.minY, uTeam.minY, accuracy: 0.5, "\(schemeName) \(check.name) minY shifted")
                XCTAssertEqual(lTeam.height, uTeam.height, accuracy: 0.5, "\(schemeName) \(check.name) height shifted")
                if lTeam.width < 250 && uTeam.width < 250 {
                    XCTAssertEqual(lTeam.minX, uTeam.minX, accuracy: 0.5, "\(schemeName) \(check.name) minX shifted")
                    XCTAssertEqual(lTeam.width, uTeam.width, accuracy: 0.5, "\(schemeName) \(check.name) width shifted")
                }
            }

            let text = linkedAX.map(\.label).joined(separator: "\n")
            XCTAssertTrue(text.contains("Celtics"), "\(schemeName) missing Celtics: \(text)")
            XCTAssertTrue(text.contains("Knicks"), "\(schemeName) missing Knicks: \(text)")
            XCTAssertTrue(text.contains("114") && text.contains("108"), "\(schemeName) missing scores: \(text)")

            if let dir = ProcessInfo.processInfo.environment["BAINLUCK_14201_RENDER_DIR"], !dir.isEmpty {
                let dirURL = URL(fileURLWithPath: dir, isDirectory: true)
                try FileManager.default.createDirectory(at: dirURL, withIntermediateDirectories: true)
                let outURL = dirURL.appendingPathComponent("14201-game-page-\(schemeName)-390.png")
                try XCTUnwrap(linkedImage.pngData()).write(to: outURL)
            }
        }

        // Runtime navigation check: find both team link controls on mounted EventDetailView,
        // activate the Boston Celtics link, and verify TeamDetailView renders with its Upcoming game.
        let navVM = EventDetailViewModel(
            eventId: linkedEvent.id,
            client: StubProvider14201(detail: linkedEvent, history: history)
        )
        await navVM.load()
        navVM.stopRefresh()
        try await assertGamePageTeamLinkPushesTeamPage(
            eventId: linkedEvent.id,
            viewModel: navVM,
            celticsPage: celticsPage
        )
    }

    // MARK: - Helpers

    private func captureGamePage390(
        eventId: Int,
        viewModel: EventDetailViewModel,
        scheme: ColorScheme
    ) async -> (image: UIImage, axElements: [(label: String, frame: CGRect)]) {
        let router = Router14201()
        let bg = scheme == .dark ? Color.black : Color(UIColor.systemGroupedBackground)
        let root = LinkedGameStack14201(
            router: router,
            eventId: eventId,
            viewModel: viewModel,
            displayAsOf: fixedNow,
            celticsPage: nil
        )
        .frame(width: 390, height: 844, alignment: .topLeading)
        .background(bg)
        .environment(\.horizontalSizeClass, .compact)
        .environment(\.colorScheme, scheme)
        .environment(\.dynamicTypeSize, .large)
        .environment(\.scenePhase, .active)
        .environmentObject(NavigationCoordinator())
        .environmentObject(PinManager())
        .environmentObject(AuthManager())

        let traits = UITraitCollection(traitsFrom: [
            UITraitCollection(horizontalSizeClass: .compact),
            UITraitCollection(userInterfaceStyle: scheme == .dark ? .dark : .light),
        ])
        let host = hostForMeasurement(root, at: .large)
        let container = TraitOverrideContainer14201(child: host, traits: traits)
        container.view.frame = CGRect(x: 0, y: 0, width: 390, height: 844)

        let scene = await activeScene()
        let previous = scene?.windows.first { $0.isKeyWindow }
        let window: UIWindow = scene.map { UIWindow(windowScene: $0) } ?? UIWindow(frame: container.view.frame)
        window.frame = container.view.frame
        window.overrideUserInterfaceStyle = scheme == .dark ? .dark : .light
        window.rootViewController = container
        window.makeKeyAndVisible()

        for _ in 0..<18 {
            container.view.setNeedsLayout()
            container.view.layoutIfNeeded()
            try? await Task.sleep(nanoseconds: 45_000_000)
        }

        let format = UIGraphicsImageRendererFormat()
        format.scale = 2.0
        format.opaque = true
        let renderer = UIGraphicsImageRenderer(size: container.view.bounds.size, format: format)
        let img = renderer.image { _ in
            container.view.drawHierarchy(in: container.view.bounds, afterScreenUpdates: true)
        }
        let axElements = collectAccessibilityElements(in: window, window: window)
        window.isHidden = true
        window.rootViewController = nil
        previous?.makeKey()
        return (img, axElements)
    }

    private func assertGamePageTeamLinkPushesTeamPage(
        eventId: Int,
        viewModel: EventDetailViewModel,
        celticsPage: TeamPageResponse
    ) async throws {
        let router = Router14201()
        let root = LinkedGameStack14201(
            router: router,
            eventId: eventId,
            viewModel: viewModel,
            displayAsOf: fixedNow,
            celticsPage: celticsPage
        )
        .environment(\.horizontalSizeClass, .compact)
        .environment(\.colorScheme, .light)
        .environment(\.dynamicTypeSize, .large)
        .environment(\.scenePhase, .active)
        .environmentObject(NavigationCoordinator())
        .environmentObject(PinManager())
        .environmentObject(AuthManager())

        let host = hostForMeasurement(root, at: .large)
        host.overrideUserInterfaceStyle = .light

        let bounds = CGRect(x: 0, y: 0, width: 390, height: 844)
        let scene = await activeScene()
        let previous = scene?.windows.first { $0.isKeyWindow }
        let window: UIWindow = scene.map { UIWindow(windowScene: $0) } ?? UIWindow(frame: bounds)
        window.frame = bounds
        window.overrideUserInterfaceStyle = .light
        host.view.frame = window.bounds
        host.view.autoresizingMask = [.flexibleWidth, .flexibleHeight]
        window.rootViewController = host
        window.makeKeyAndVisible()
        defer {
            window.isHidden = true
            window.rootViewController = nil
            previous?.makeKey()
        }

        var awayLink: NSObject?
        var homeLink: NSObject?
        let findDeadline = Date().addingTimeInterval(4.0)
        while Date() < findDeadline {
            host.view.setNeedsLayout()
            host.view.layoutIfNeeded()
            let pageView = topPage(host)
            awayLink = awayLink
                ?? findTeamLink(named: "Boston Celtics", in: pageView)
                ?? findTeamLink(named: "Boston Celtics", in: host.view)
                ?? findTeamLink(named: "Boston Celtics", in: window)
            homeLink = homeLink
                ?? findTeamLink(named: "New York Knicks", in: pageView)
                ?? findTeamLink(named: "New York Knicks", in: host.view)
                ?? findTeamLink(named: "New York Knicks", in: window)
            if awayLink != nil && homeLink != nil { break }
            RunLoop.main.run(until: Date().addingTimeInterval(0.03))
            try? await Task.sleep(nanoseconds: 25_000_000)
        }

        let foundDebug = debugAccessibilitySummary(in: topPage(host))
            + debugAccessibilitySummary(in: host.view)
            + debugAccessibilitySummary(in: window)
        let celticsControl = try XCTUnwrap(
            awayLink,
            "Missing Boston Celtics NavigationLink button in EventDetailView accessibility tree. Found: \(foundDebug)"
        )
        let knicksControl = try XCTUnwrap(
            homeLink,
            "Missing New York Knicks NavigationLink button in EventDetailView accessibility tree. Found: \(foundDebug)"
        )
        XCTAssertGreaterThan(celticsControl.accessibilityFrame.width, 0)
        XCTAssertGreaterThan(celticsControl.accessibilityFrame.height, 0)
        XCTAssertGreaterThan(knicksControl.accessibilityFrame.width, 0)
        XCTAssertGreaterThan(knicksControl.accessibilityFrame.height, 0)

        XCTAssertTrue(celticsControl.accessibilityActivate(), "Boston Celtics team link must activate")

        let pushDeadline = Date().addingTimeInterval(3.0)
        while Date() < pushDeadline {
            host.view.setNeedsLayout()
            host.view.layoutIfNeeded()
            if router.path == [Route.teamDetail(slug: "boston-celtics")] {
                break
            }
            RunLoop.main.run(until: Date().addingTimeInterval(0.03))
            try? await Task.sleep(nanoseconds: 25_000_000)
        }
        XCTAssertEqual(
            router.path,
            [Route.teamDetail(slug: "boston-celtics")],
            "Activating Boston Celtics crest/name link must push Route.teamDetail(slug: \"boston-celtics\")"
        )

        let teamDeadline = Date().addingTimeInterval(2.5)
        var teamText = ""
        while Date() < teamDeadline {
            host.view.setNeedsLayout()
            host.view.layoutIfNeeded()
            RunLoop.main.run(until: Date().addingTimeInterval(0.03))
            let combined = collectAccessibilityElements(in: topPage(host), window: window)
                + collectAccessibilityElements(in: window, window: window)
            teamText = combined.map(\.label).joined(separator: "\n")
            if teamText.contains("Upcoming")
                && (teamText.contains("Heat") || teamText.contains("Miami"))
                && (teamText.contains("62%") || teamText.contains("62 percent")) {
                break
            }
            try? await Task.sleep(nanoseconds: 35_000_000)
        }
        let format = UIGraphicsImageRendererFormat()
        format.scale = 2.0
        format.opaque = true
        let renderer = UIGraphicsImageRenderer(size: host.view.bounds.size, format: format)
        let pushedTeamImage = renderer.image { _ in
            host.view.drawHierarchy(in: host.view.bounds, afterScreenUpdates: true)
        }
        XCTAssertGreaterThan(pushedTeamImage.size.width, 0)
        XCTAssertTrue(teamText.contains("Upcoming"), "TeamDetailView missing Upcoming section: \(teamText)")
        XCTAssertTrue(teamText.contains("Heat") || teamText.contains("Miami"), "TeamDetailView missing Celtics next opponent: \(teamText)")
        XCTAssertTrue(teamText.contains("62%") || teamText.contains("62 percent"), "TeamDetailView missing Celtics next-game chance: \(teamText)")
    }

    private func activeScene() async -> UIWindowScene? {
        let deadline = Date().addingTimeInterval(3.0)
        while Date() < deadline {
            let scenes = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }
            if let active = scenes.first(where: { $0.activationState == .foregroundActive }) {
                return active
            }
            if let inactive = scenes.first(where: { $0.activationState == .foregroundInactive }) {
                return inactive
            }
            if let any = scenes.first {
                return any
            }
            try? await Task.sleep(nanoseconds: 25_000_000)
        }
        return UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first
    }

    private func topPage(_ controller: UIViewController) -> UIView {
        func stack(_ c: UIViewController) -> UINavigationController? {
            if let nav = c as? UINavigationController { return nav }
            return c.children.lazy.compactMap(stack).first
        }
        return stack(controller)?.topViewController?.view ?? controller.view
    }

    private func findTeamLink(named label: String, in root: NSObject) -> NSObject? {
        var visited = Set<ObjectIdentifier>()
        var stack: [NSObject] = [root]
        while let current = stack.popLast() {
            let oid = ObjectIdentifier(current)
            guard visited.insert(oid).inserted else { continue }
            if current.isAccessibilityElement,
               current.accessibilityLabel == label,
               current.accessibilityHint == "Opens team page",
               current.accessibilityTraits.contains(.button) {
                return current
            }
            var children: [NSObject] = []
            if let elements = current.accessibilityElements as? [NSObject], !elements.isEmpty {
                children += elements
            }
            let count = current.accessibilityElementCount()
            if count != NSNotFound, count > 0 {
                children += (0..<count).compactMap { current.accessibilityElement(at: $0) as? NSObject }
            }
            if let view = current as? UIView {
                children += view.subviews
            }
            stack.append(contentsOf: children)
        }
        return nil
    }

    private func debugAccessibilitySummary(in root: NSObject) -> [String] {
        var out: [String] = []
        var visited = Set<ObjectIdentifier>()
        var stack: [NSObject] = [root]
        while let current = stack.popLast() {
            let oid = ObjectIdentifier(current)
            guard visited.insert(oid).inserted else { continue }
            if current.isAccessibilityElement || !(current.accessibilityLabel ?? "").isEmpty {
                let lbl = current.accessibilityLabel ?? ""
                let hint = current.accessibilityHint ?? ""
                let isBtn = current.accessibilityTraits.contains(.button)
                out.append("label='\(lbl)' hint='\(hint)' btn=\(isBtn)")
            }
            if let elements = current.accessibilityElements as? [NSObject], !elements.isEmpty {
                stack.append(contentsOf: elements)
            }
            let count = current.accessibilityElementCount()
            if count != NSNotFound, count > 0 {
                for i in 0..<count {
                    if let child = current.accessibilityElement(at: i) as? NSObject {
                        stack.append(child)
                    }
                }
            }
            if let view = current as? UIView {
                stack.append(contentsOf: view.subviews)
            }
        }
        return out
    }

    private func collectAccessibilityElements(in root: NSObject, window: UIWindow) -> [(label: String, frame: CGRect)] {
        var out: [(label: String, frame: CGRect)] = []
        var visited = Set<ObjectIdentifier>()
        var queue: [NSObject] = [root]
        while !queue.isEmpty {
            let current = queue.removeFirst()
            let oid = ObjectIdentifier(current)
            guard visited.insert(oid).inserted else { continue }
            if let lbl = current.accessibilityLabel?.trimmingCharacters(in: .whitespacesAndNewlines),
               !lbl.isEmpty {
                let frame = window.convert(current.accessibilityFrame, from: nil)
                out.append((lbl, frame))
            }
            if let val = current.accessibilityValue?.trimmingCharacters(in: .whitespacesAndNewlines),
               !val.isEmpty {
                let frame = window.convert(current.accessibilityFrame, from: nil)
                out.append((val, frame))
            }
            if let elements = current.accessibilityElements as? [NSObject], !elements.isEmpty {
                queue.append(contentsOf: elements)
            }
            let count = current.accessibilityElementCount()
            if count != NSNotFound, count > 0 {
                for i in 0..<count {
                    if let child = current.accessibilityElement(at: i) as? NSObject {
                        queue.append(child)
                    }
                }
            }
            if let view = current as? UIView {
                queue.append(contentsOf: view.subviews)
            } else if let vc = current as? UIViewController {
                queue.append(vc.view)
            }
        }
        return out
    }

    private func differingPixelCount(_ lhs: UIImage, _ rhs: UIImage, startingAtY: Int = 200) throws -> Int {
        let cg1 = try XCTUnwrap(lhs.cgImage)
        let cg2 = try XCTUnwrap(rhs.cgImage)
        XCTAssertEqual(cg1.width, cg2.width)
        XCTAssertEqual(cg1.height, cg2.height)
        let width = cg1.width
        let height = cg1.height
        let yStart = max(0, min(startingAtY, height))
        let byteCount = width * height * 4
        var buf1 = [UInt8](repeating: 0, count: byteCount)
        var buf2 = [UInt8](repeating: 0, count: byteCount)
        let cs = CGColorSpaceCreateDeviceRGB()
        let bitmapInfo = CGImageAlphaInfo.premultipliedLast.rawValue

        guard let ctx1 = CGContext(
            data: &buf1, width: width, height: height,
            bitsPerComponent: 8, bytesPerRow: width * 4, space: cs, bitmapInfo: bitmapInfo
        ), let ctx2 = CGContext(
            data: &buf2, width: width, height: height,
            bitsPerComponent: 8, bytesPerRow: width * 4, space: cs, bitmapInfo: bitmapInfo
        ) else {
            XCTFail("Failed to allocate RGBA8 bitmap contexts")
            return Int.max
        }
        let rect = CGRect(x: 0, y: 0, width: width, height: height)
        ctx1.draw(cg1, in: rect)
        ctx2.draw(cg2, in: rect)

        var diffs = 0
        var minX = width, maxX = -1, minY = height, maxY = -1
        for y in yStart..<height {
            for x in 0..<width {
                let i = (y * width + x) * 4
                if buf1[i] != buf2[i] || buf1[i + 1] != buf2[i + 1] || buf1[i + 2] != buf2[i + 2] || buf1[i + 3] != buf2[i + 3] {
                    diffs += 1
                    minX = min(minX, x); maxX = max(maxX, x)
                    minY = min(minY, y); maxY = max(maxY, y)
                }
            }
        }
        if diffs > 0 {
            print("differingPixelCount=\(diffs) bounds=(\(minX)..\(maxX), \(minY)..\(maxY))")
        }
        return diffs
    }
}
#endif
