import SwiftUI
import XCTest
@testable import Bain_Luck

#if os(iOS)
import UIKit
#endif

/// `#16275` — Universal Links (`NSUserActivityTypeBrowsingWeb` and `handleURL`)
/// route every Messages/Safari game link into the exact Daily, group, Rodeo, or
/// Showdown screen across `bainluck.com`, `www.bainluck.com`, mixed-case hosts,
/// and `bainluck://`, while keeping signed-in session state untouched.
@MainActor
final class GameUniversalLinks16275Tests: XCTestCase {

    private func makeCoordinator(dailyEnabled: Bool = true) -> NavigationCoordinator {
        let nav = NavigationCoordinator()
        nav.usesSidebarQuickLinks = false
        nav.dailyGameEnabledForTabRouting = dailyEnabled
        nav.selectedTab = .feed
        return nav
    }

    private func makeWebActivity(_ urlString: String) throws -> NSUserActivity {
        let activity = NSUserActivity(activityType: NSUserActivityTypeBrowsingWeb)
        activity.webpageURL = try XCTUnwrap(URL(string: urlString))
        return activity
    }

    func testWebUserActivityRoutesShowdownDailyGroupRodeoAndStartAcrossHosts() throws {
        let hosts = ["https://bainluck.com", "https://www.bainluck.com", "https://BainLuck.com", "bainluck:/"]

        for base in hosts {
            let nav = makeCoordinator()
            let open: (String) throws -> Bool = { urlString in
                if base.hasPrefix("https://") {
                    return nav.handleWebUserActivity(try self.makeWebActivity(urlString))
                } else {
                    return nav.handleURL(try XCTUnwrap(URL(string: urlString)))
                }
            }

            // Showdown round invite link
            XCTAssertTrue(
                try open("\(base)/guess/showdown/r/maraDevon1?utm_source=share"),
                "Showdown round failed for \(base)"
            )
            XCTAssertEqual(nav.selectedTab, .play)
            XCTAssertEqual(nav.playDoorPath, [.showdownLink(roundCode: "maraDevon1")])
            XCTAssertNil(nav.activeDailyGameGroupCode)
            XCTAssertNil(nav.linkedEarlierBoard)

            // Showdown hub
            XCTAssertTrue(try open("\(base)/guess/showdown"))
            XCTAssertEqual(nav.selectedTab, .play)
            XCTAssertEqual(nav.playDoorPath, [.showdown])

            // Rodeo & known-for-rodeo
            for slug in ["rodeo", "known-for-rodeo"] {
                nav.selectedTab = .discover
                XCTAssertTrue(try open("\(base)/guess/\(slug)"))
                XCTAssertEqual(nav.selectedTab, .play)
                XCTAssertEqual(nav.playDoorPath, [.rodeo])
                XCTAssertNil(nav.activeDailyGameGroupCode)
                XCTAssertNil(nav.linkedEarlierBoard)
            }

            // /guess/start opens the Play door root (no auto-push)
            XCTAssertTrue(try open("\(base)/guess/start"))
            XCTAssertEqual(nav.selectedTab, .play)
            XCTAssertTrue(nav.playDoorPath.isEmpty)
            XCTAssertNil(nav.activeDailyGameGroupCode)
            XCTAssertNil(nav.linkedEarlierBoard)

            // Plain /guess and /guess?utm_source=share push directly into Daily
            XCTAssertTrue(try open("\(base)/guess?utm_source=share&utm_medium=native"))
            XCTAssertEqual(nav.selectedTab, .play)
            XCTAssertEqual(nav.playDoorPath, [.daily])
            XCTAssertNil(nav.activeDailyGameGroupCode)
            XCTAssertNil(nav.linkedEarlierBoard)

            // Next.js rewrite destination /guess/shared?s=12&n=Mara pushes into Daily
            XCTAssertTrue(try open("\(base)/guess/shared?s=12&n=Mara"))
            XCTAssertEqual(nav.selectedTab, .play)
            XCTAssertEqual(nav.playDoorPath, [.daily])
            XCTAssertNil(nav.activeDailyGameGroupCode)
            XCTAssertNil(nav.linkedEarlierBoard)

            // Valid group invite link sets group code on Play root
            XCTAssertTrue(try open("\(base)/guess?group=crew8f2a99"))
            XCTAssertEqual(nav.selectedTab, .play)
            XCTAssertEqual(nav.activeDailyGameGroupCode, "crew8f2a99")
            XCTAssertNil(nav.linkedEarlierBoard)
            XCTAssertTrue(nav.playDoorPath.isEmpty)

            // Earlier-day group invite link opens the earlier board sheet on Play root
            XCTAssertTrue(try open("\(base)/guess/shared?group=crew8f2a99&day=2020-01-02"))
            XCTAssertEqual(nav.selectedTab, .play)
            XCTAssertEqual(nav.linkedEarlierBoard?.group, "crew8f2a99")
            XCTAssertEqual(nav.linkedEarlierBoard?.day, "2020-01-02")
            XCTAssertNil(nav.activeDailyGameGroupCode)
            XCTAssertTrue(nav.playDoorPath.isEmpty)

            // Malformed group code falls back to Daily rather than getting stranded on Play root
            XCTAssertTrue(try open("\(base)/guess?group=bad!&day=invalid"))
            XCTAssertEqual(nav.selectedTab, .play)
            XCTAssertNil(nav.activeDailyGameGroupCode)
            XCTAssertNil(nav.linkedEarlierBoard)
            XCTAssertEqual(nav.playDoorPath, [.daily])
        }
    }

    func testRejectsUnrecognizedGuessSubpathAndNonBrowsingWebActivity() throws {
        let nav = makeCoordinator()
        nav.selectedTab = .feed

        XCTAssertFalse(nav.handleURL(try XCTUnwrap(URL(string: "https://bainluck.com/guess/unknown-subpage"))))
        XCTAssertEqual(nav.selectedTab, .feed)

        let wrongActivity = NSUserActivity(activityType: "com.bainluck.other")
        wrongActivity.webpageURL = try XCTUnwrap(URL(string: "https://bainluck.com/guess/showdown/r/maraDevon1"))
        XCTAssertFalse(nav.handleWebUserActivity(wrongActivity))
        XCTAssertEqual(nav.selectedTab, .feed)

        let emptyActivity = NSUserActivity(activityType: NSUserActivityTypeBrowsingWeb)
        XCTAssertFalse(nav.handleWebUserActivity(emptyActivity))
        XCTAssertEqual(nav.selectedTab, .feed)
    }

    func testDeepLinkRoutingPreservesSignedInSession() throws {
        let auth = AuthManager(restoreOnInit: false)
        defer {
            auth.user = nil
            ShowdownLinkStore15350.syncSignedInDisplayName(nil)
        }
        let fixtureUser = AuthUser(
            id: 9916275,
            email: "mara@example.com",
            displayName: "Mara",
            photoUrl: nil,
            onboardingCompleted: true,
            createdAt: nil
        )
        auth.user = fixtureUser

        let nav = makeCoordinator()
        XCTAssertTrue(nav.handleWebUserActivity(try makeWebActivity("https://bainluck.com/guess/showdown/r/maraDevon1")))
        XCTAssertEqual(nav.selectedTab, .play)
        XCTAssertEqual(nav.playDoorPath, [.showdownLink(roundCode: "maraDevon1")])
        XCTAssertEqual(auth.user?.id, fixtureUser.id)
        XCTAssertEqual(auth.user?.displayName, "Mara")
        XCTAssertTrue(auth.isAuthenticated)

        XCTAssertTrue(nav.handleWebUserActivity(try makeWebActivity("https://www.bainluck.com/guess?group=crew8f2a99")))
        XCTAssertEqual(nav.activeDailyGameGroupCode, "crew8f2a99")
        XCTAssertEqual(auth.user?.id, fixtureUser.id)
        XCTAssertTrue(auth.isAuthenticated)
    }

    func testOutgoingShareBuildersEmitCanonicalWwwHost() throws {
        XCTAssertEqual(bainLuckFallbackURL.host, "www.bainluck.com")
        XCTAssertEqual(
            URLComponents(string: DailyGameChallengeLink639A.baseURLString)?.host,
            "www.bainluck.com"
        )

        let built = buildOutgoingShareURL14758(
            path: "/events/15327537",
            surface: .card,
            contentType: .event,
            itemId: "15327537"
        )
        XCTAssertEqual(URLComponents(url: built, resolvingAgainstBaseURL: false)?.host, "www.bainluck.com")
        XCTAssertEqual(URLComponents(string: eventShareURL(15327537, surface: .page))?.host, "www.bainluck.com")
        XCTAssertEqual(URLComponents(string: futuresShareURL(109085, surface: .card))?.host, "www.bainluck.com")
        XCTAssertEqual(URLComponents(string: collectionShareURL("oscars-2027", surface: .menu))?.host, "www.bainluck.com")
        XCTAssertEqual(URLComponents(string: collectionShareURL("   "))?.host, "www.bainluck.com")

        let dailyChallenge = DailyGameChallengeLink639A.buildURL(
            score: 165,
            maxScore: 225,
            playerName: "Maya",
            day: "2026-12-27",
            groupCode: "crew8f2a99"
        )
        XCTAssertEqual(URLComponents(url: dailyChallenge, resolvingAgainstBaseURL: false)?.host, "www.bainluck.com")

        let showdownShare = ShowdownLinkURL15350.shareURL(roundCode: "maraDevon1")
        XCTAssertEqual(URLComponents(url: showdownShare, resolvingAgainstBaseURL: false)?.host, "www.bainluck.com")

        let messagesInvite = ShowdownLinkURL15350.messagesShareURL(roundCode: "maraDevon1", phase: .invite)
        XCTAssertEqual(URLComponents(url: messagesInvite, resolvingAgainstBaseURL: false)?.host, "www.bainluck.com")

        let sharePlayFallback = try XCTUnwrap(ShowdownSharePlayActivity15250().metadata.fallbackURL)
        XCTAssertEqual(URLComponents(url: sharePlayFallback, resolvingAgainstBaseURL: false)?.host, "www.bainluck.com")
        XCTAssertEqual(sharePlayFallback.path, "/guess/showdown")
    }

    func testIncomingDailyScoreChallengeLinksRouteCleanlyMatchingWeb() throws {
        for host in ["www.bainluck.com", "bainluck.com", "BainLuck.com"] {
            let nav = makeCoordinator()
            let standalone = "https://\(host)/guess?s=165&n=Maya&utm_source=share&utm_medium=native&utm_campaign=game&content_type=game&item_id=daily"
            XCTAssertTrue(nav.handleWebUserActivity(try makeWebActivity(standalone)), "standalone failed for \(host)")
            XCTAssertEqual(nav.selectedTab, .play)
            XCTAssertEqual(nav.playDoorPath, [.daily])
            XCTAssertNil(nav.activeDailyGameGroupCode)
            XCTAssertNil(nav.linkedEarlierBoard)

            let withGroup = "https://\(host)/guess?group=crew8f2a99&s=165&n=Maya&utm_source=share&utm_medium=native&utm_campaign=game&content_type=game&item_id=daily"
            XCTAssertTrue(nav.handleWebUserActivity(try makeWebActivity(withGroup)), "group challenge failed for \(host)")
            XCTAssertEqual(nav.selectedTab, .play)
            XCTAssertEqual(nav.activeDailyGameGroupCode, "crew8f2a99")
            XCTAssertNil(nav.linkedEarlierBoard)
            XCTAssertTrue(nav.playDoorPath.isEmpty)

            let parsed = try XCTUnwrap(DailyGameGroupBoardLogic12619.parseJoinInput(withGroup))
            XCTAssertEqual(parsed.groupCode, "crew8f2a99")
            XCTAssertEqual(parsed.senderNickname, "Maya")
            XCTAssertNil(parsed.day)
        }
    }

    #if os(iOS)
    private final class FixtureShowdownLinkService16275: ShowdownLinkRoundServiceProtocol15350, @unchecked Sendable {
        let state: ShowdownLinkRoundState15350
        init(state: ShowdownLinkRoundState15350) { self.state = state }

        func createShowdownLinkRound15350(createKey: String) async throws -> ShowdownLinkRoundCreateResponse15350 {
            throw ShowdownLinkError15350.unavailable(nil)
        }

        func fetchShowdownLinkRound15350(roundCode: String, seatToken: String?) async throws -> ShowdownLinkRoundState15350 {
            state
        }

        func submitShowdownLinkEntry15350(roundCode: String, submission: ShowdownLinkEntrySubmission15350) async throws -> ShowdownLinkRoundState15350 {
            state
        }

        func createShowdownLinkRematch15350(roundCode: String, seatToken: String) async throws -> ShowdownLinkRematchResponse15350 {
            throw ShowdownLinkError15350.unavailable(nil)
        }
    }

    private func makeFixtureShowdownState(roundCode: String) -> ShowdownLinkRoundState15350 {
        let topics = ["Sports", "Stars", "Odd stuff"]
        let prompts = (0..<ShowdownRules14919.cardsPerRound).map { idx in
            ShowdownLinkPublicCard15350(
                id: "fx-16275-\(idx + 1)",
                cardId: 900 + idx,
                prompt: "Harbor Gulls fixture card \(idx + 1)?",
                sub: "Made-up matchup.",
                topic: topics[idx % topics.count],
                emoji: "🎯",
                answer: nil
            )
        }
        return ShowdownLinkRoundState15350(
            roundCode: roundCode,
            sharePath: "/guess/showdown/r/\(roundCode)",
            createdAt: "2026-12-27T17:50:00Z",
            expiresAt: "2027-01-03T17:50:00Z",
            seatCount: 1,
            seatsRemaining: 7,
            viewerSeat: nil,
            cards: prompts,
            luckGuesses: nil,
            seats: [
                ShowdownLinkSeatView15350(
                    seatNumber: 1,
                    nickname: "Devon",
                    guesses: nil,
                    submittedAt: "2026-12-27T18:00:00Z"
                )
            ],
            result: nil,
            rematchRoundCode: nil
        )
    }

    private func renderViewToPNG(_ view: AnyView, to url: URL) throws {
        let bounds = CGRect(x: 0, y: 0, width: 390, height: 844)
        let host = hostForMeasurement(view, at: .large)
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

        host.view.setNeedsLayout()
        host.view.layoutIfNeeded()
        RunLoop.main.run(until: Date().addingTimeInterval(0.15))

        let renderer = UIGraphicsImageRenderer(size: bounds.size)
        let image = renderer.image { _ in
            _ = host.view.drawHierarchy(in: bounds, afterScreenUpdates: true)
        }
        let png = try XCTUnwrap(image.pngData())
        try png.write(to: url)
    }

    func testRenderOptional390ptDeepLinkDestinations() async throws {
        let env = ProcessInfo.processInfo.environment
        guard let renderDir = env["ULINKS_16275_RENDER_DIR"] ?? env["TEST_RUNNER_ULINKS_16275_RENDER_DIR"],
              !renderDir.isEmpty else {
            return
        }

        let fm = FileManager.default
        let dirURL = URL(fileURLWithPath: renderDir, isDirectory: true)
        try fm.createDirectory(at: dirURL, withIntermediateDirectories: true)

        // 1. /guess/start -> real PlayDoorView14973 root
        let navStart = makeCoordinator()
        XCTAssertTrue(navStart.handleWebUserActivity(try makeWebActivity("https://www.bainluck.com/guess/start")))
        XCTAssertEqual(navStart.selectedTab, .play)
        XCTAssertTrue(navStart.playDoorPath.isEmpty)

        let suite = "GameUniversalLinks16275Tests-\(UUID().uuidString)"
        let defaults = try XCTUnwrap(UserDefaults(suiteName: suite))
        defer { defaults.removePersistentDomain(forName: suite) }

        let showdownRoundCode = "maraDevon1"
        let mockService = FixtureShowdownLinkService16275(state: makeFixtureShowdownState(roundCode: showdownRoundCode))

        let playDoorView = NavigationStack {
            PlayDoorView14973(
                isPlayedToday: false,
                isSignedIn: true,
                isSigningIn: false,
                authErrorMessage: nil,
                onClearAuthError: {},
                onAppleSignIn: {},
                onGoogleSignIn: {},
                notificationAuthorizationStatus: .authorized,
                showdownLinkService: mockService,
                dailyDestination: { Text("Daily") },
                rodeoDestination: { Text("Rodeo") },
                showdownDestination: { Text("Showdown") }
            )
        }
        .frame(width: 390, height: 844, alignment: .top)
        .background(DS.surface)
        .environment(\.colorScheme, .light)
        .environment(\.horizontalSizeClass, .compact)

        try renderViewToPNG(AnyView(playDoorView), to: dirURL.appendingPathComponent("after-16275-play-door-390.png"))

        // 2. /guess/showdown/r/maraDevon1 -> real ShowdownLinkRoundView15350 invite landing
        let navShowdown = makeCoordinator()
        XCTAssertTrue(navShowdown.handleWebUserActivity(try makeWebActivity("https://www.bainluck.com/guess/showdown/r/\(showdownRoundCode)")))
        guard case .showdownLink(let resolvedRound) = navShowdown.playDoorPath.first else {
            return XCTFail("Expected showdownLink route")
        }

        let showdownVM = ShowdownLinkRoundViewModel15350(
            roundCode: resolvedRound,
            initialNickname: "Mara",
            service: mockService,
            store: ShowdownLinkStore15350(defaults: defaults)
        )
        await showdownVM.loadIfNeeded()

        let showdownView = NavigationStack {
            ShowdownLinkRoundView15350(viewModel: showdownVM, ratingDay: "2026-12-27")
        }
        .frame(width: 390, height: 844, alignment: .top)
        .background(DS.surface)
        .environment(\.colorScheme, .light)
        .environment(\.horizontalSizeClass, .compact)

        try renderViewToPNG(AnyView(showdownView), to: dirURL.appendingPathComponent("after-16275-showdown-round-390.png"))
    }
    #endif
}
