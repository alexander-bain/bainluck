import Combine
import Foundation
import SwiftUI

/// Parsed `/guess?day=YYYY-MM-DD&card=<1..15>&ask=<0..100>` single-card friend link (`#15273`),
/// mirroring `frontend/lib/guess/oneQuestion.ts` (`readCardNumber`, `readAsk`, `comparePicks`)
/// with strict raw matching (no whitespace trimming).
nonisolated struct DailyFriendCardLink15273: Equatable, Sendable, Hashable {
    let day: String
    let cardNumber: Int
    let cardIndex: Int
    let ask: Int

    private static let isoDayRegex = try! NSRegularExpression(pattern: "\\A\\d{4}-\\d{2}-\\d{2}\\z")
    private static let cardNumberRegex = try! NSRegularExpression(pattern: "\\A(?:[1-9]|1[0-5])\\z")
    private static let askRegex = try! NSRegularExpression(pattern: "\\A(?:100|[1-9]?\\d)\\z")

    private static func matches(_ regex: NSRegularExpression, _ value: String) -> Bool {
        regex.firstMatch(in: value, range: NSRange(location: 0, length: value.utf16.count)) != nil
    }

    static func parse(queryItems: [URLQueryItem]?) -> DailyFriendCardLink15273? {
        guard let queryItems, !queryItems.isEmpty else { return nil }
        if let rawGroup = queryItems.first(where: { $0.name == "group" })?.value,
           !rawGroup.isEmpty {
            return nil
        }
        guard let rawDay = queryItems.first(where: { $0.name == "day" })?.value,
              matches(isoDayRegex, rawDay) else {
            return nil
        }
        guard let rawAsk = queryItems.first(where: { $0.name == "ask" })?.value,
              matches(askRegex, rawAsk),
              let ask = Int(rawAsk) else {
            return nil
        }
        let rawCard = queryItems.first(where: { $0.name == "card" })?.value
        let cardNumber: Int
        if rawCard == nil || rawCard == "" {
            cardNumber = 1
        } else if let rawCard,
                  matches(cardNumberRegex, rawCard),
                  let card = Int(rawCard),
                  DailyGameCallHighlights.supportedSingleCardNumbers.contains(card) {
            cardNumber = card
        } else {
            return nil
        }
        return DailyFriendCardLink15273(
            day: rawDay,
            cardNumber: cardNumber,
            cardIndex: cardNumber - 1,
            ask: ask
        )
    }

    static func comparePicks(mine: Int, friend: Int, right: Int, isTap: Bool = true) -> String {
        if !isTap {
            let myMiss = abs(mine - right)
            let friendMiss = abs(friend - right)
            if myMiss == friendMiss {
                return "You and your friend were tied."
            }
            return myMiss < friendMiss ? "You were closer." : "Your friend was closer."
        }
        if mine == friend {
            return mine == right ? "You and your friend both got it." : "You and your friend both missed it."
        }
        if mine == right {
            return "You got it. Your friend didn't."
        }
        if friend == right {
            return "Your friend got this one."
        }
        return "Neither of you got it."
    }
}

/// Tab identifiers for programmatic tab switching.
enum AppTab: Int, Hashable {
    case feed = 0
    case discover = 1
    case leagues = 2
    case search = 3
    case myStuff = 4
    // Quick Links (iPad sidebar only — not shown as iPhone tabs)
    case futures = 5
    case weather = 6
    case economics = 7
    case politics = 8
    case entertainment = 9
    case preferences = 10
    case calibration = 11
    case play = 12
}

/// Coordinates deep link and universal link URL handling with tab navigation.
@MainActor
final class NavigationCoordinator: ObservableObject {
    @Published var selectedTab: AppTab = .discover {
        didSet {
            let normalized: AppTab
            if usesSidebarQuickLinks {
                // On iPad split and Mac sidebars, Browse (.leagues) stays in the sidebar
                // alongside Play (.play) when dailyGameEnabledForTabRouting is true (#14822 A2).
                normalized = (!dailyGameEnabledForTabRouting && selectedTab == .play) ? .discover : selectedTab
            } else {
                normalized = PhoneTabLayout624A.normalizedTab(
                    selectedTab,
                    dailyGameEnabled: dailyGameEnabledForTabRouting
                )
            }
            if normalized != selectedTab {
                selectedTab = normalized
                return
            }
            // #10878 / #4940 — choosing Search while Search is already showing
            // (`.search` → `.search`) is the Mac menu's Command-K or Command-3
            // pressed again; the sidebar never re-sets the tab it is on. Arriving
            // at Search from another tab is NOT an ask: a sidebar click must
            // reopen the reader's kept place (#10903) and arrowing down the
            // sidebar must not fall into the field. The menu commands (#10909)
            // only set this on the focused window's own coordinator, so the ask
            // stays in that window.
            if selectedTab == .search, oldValue == .search, selectingSearchRequestsFocus {
                searchFocus.request()
            }
        }
    }
    /// #10878 / #4940 — whether choosing Search again asks its field for focus.
    /// On by default only on the Mac, where Search is reached from the keyboard;
    /// a phone that raised its keyboard on a tab re-tap would cover the tab bar
    /// (#6446). Settable so the iOS test target can exercise both answers.
    var selectingSearchRequestsFocus: Bool = {
        #if os(macOS)
        true
        #else
        false
        #endif
    }()
    /// #12601 — whether quiz links (`daily`, `challenge/<code>`) open the
    /// challenge screens or land on Discover while the quiz is switched off.
    /// Defaults to `ReleaseSurfaces.predictionsExperienceEnabled`; settable so
    /// unit tests can exercise both answers.
    var predictionsExperienceEnabled: Bool = ReleaseSurfaces.predictionsExperienceEnabled
    /// Whether compact iPhone tab routing merges `.leagues` into `.search` (`624: A`),
    /// and whether `.play` is exposed in navigation across iPhone, iPad, and Mac (`#14822 A2`).
    var dailyGameEnabledForTabRouting: Bool = ReleaseSurfaces.dailyGameEnabled
    /// Whether the active window mounts Quick Links (`Preferences`, `Accuracy`)
    /// directly in its sidebar (Mac and iPad split) rather than pushing them
    /// inside a phone tab's `NavigationStack`. Defaults to `MacMainWindow10878.runsOnMac`;
    /// `MainTabView` updates it for `.iPadSplit` vs `.phoneTabs`.
    var usesSidebarQuickLinks: Bool = MacMainWindow10878.runsOnMac
    /// This window's outstanding ask for Search field focus; SearchView drains it.
    @Published private(set) var searchFocus = MacSearchFocusTicket10878()
    @Published var pendingRoute: Route?
    @Published var pendingSearchQuery: String?
    @Published var liveGameCount: Int = 0
    @Published var isDailyGamePlayedToday625A: Bool = DailyGameReturnPing12619.shared.isPlayedToday(
        dayPT: DailyGameBadge625A.pacificDayString()
    )
    @Published var activeDailyGameGroupCode: String?
    @Published var linkedEarlierBoard: DailyGameGroupBoardLogic12619.EarlierBoard?
    @Published var pendingDailyFriendCardLink15273: DailyFriendCardLink15273?
    @Published var playDoorPath: [PlayDoorRoute14973] = []
    @Published var showBugReport = false
    @Published var liveGameTitle: String = "Bain Luck"

    /// Handoff carries only a canonical identity; the phone loads its own current detail.
    func handleGameContinuation(_ activity: NSUserActivity) -> Bool {
        guard activity.activityType == GameContinuation.activityType,
              let id = GameContinuation.eventID(from: activity.webpageURL),
              let url = GameContinuation.url(eventID: id) else { return false }
        return handleURL(url)
    }

    /// Validate the public story identity before using the existing entity router.
    func handleStoryContinuation(_ activity: NSUserActivity) -> Bool {
        guard activity.activityType == StoryContinuation.activityType,
              let destination = StoryContinuation.destination(from: activity.webpageURL),
              let url = StoryContinuation.url(for: destination) else { return false }
        return handleURL(url)
    }

    /// Handles an incoming Universal Link (`NSUserActivityTypeBrowsingWeb`) through the same router as `onOpenURL`.
    func handleWebUserActivity(_ activity: NSUserActivity) -> Bool {
        guard activity.activityType == NSUserActivityTypeBrowsingWeb,
              let url = activity.webpageURL else { return false }
        return handleURL(url)
    }

    /// Handles supported app links by selecting the destination tab and queuing any route payload.
    /// Returns `true` when the URL maps to a known Bain Luck route.
    func handleURL(_ url: URL) -> Bool {
        // Custom scheme: bainluck://events/123
        // Universal link: https://bainluck.com/events/123
        let pathComponents: [String]
        let queryItems: [URLQueryItem]?
        let loweredScheme = url.scheme?.lowercased()
        let loweredHost = url.host?.lowercased()

        if loweredScheme == "bainluck" {
            // bainluck://events/123 → host="events", path="/123"
            var components = [url.host].compactMap { $0 }
            components += url.pathComponents.filter { $0 != "/" }
            pathComponents = components
            queryItems = URLComponents(url: url, resolvingAgainstBaseURL: false)?.queryItems
        } else if loweredHost == "bainluck.com" || loweredHost == "www.bainluck.com" {
            pathComponents = url.pathComponents.filter { $0 != "/" }
            queryItems = URLComponents(url: url, resolvingAgainstBaseURL: false)?.queryItems
        } else {
            return false
        }

        guard !pathComponents.isEmpty else { return false }

        guard routeSupportedPath(url: url, pathComponents: pathComponents, queryItems: queryItems) else {
            return false
        }

        let descriptor = Self.linkDestinationDescriptor(for: pathComponents)
        if let arrival = FirstWeekTelemetry13261.classifyArrival(
            url: url,
            destinationType: descriptor.destinationType,
            firstScreen: descriptor.firstScreen
        ) {
            SessionOpenTracker13261.shared.recordArrival(arrival)
        }
        let destinationType = WidgetAndAlertTelemetry13261.destinationType(for: pathComponents)
        if let widgetOpen = WidgetAndAlertTelemetry13261.parseWidgetOpen(
            url: url,
            destinationType: destinationType
        ) {
            AnalyticsService.trackWidgetOpen(
                widgetKind: widgetOpen.widgetKind,
                destinationType: widgetOpen.destinationType
            )
        }
        return true
    }

    nonisolated static func linkDestinationDescriptor(for pathComponents: [String]) -> (destinationType: String, firstScreen: String) {
        guard let head = pathComponents.first else { return ("other", "other") }
        switch head {
        case "events":
            return pathComponents.count >= 2 && Int(pathComponents[1]) != nil
                ? ("event", "event_detail")
                : ("sports", "sports")
        case "futures":
            return pathComponents.count >= 2 && Int(pathComponents[1]) != nil
                ? ("futures", "futures_detail")
                : ("futures", "futures_list")
        case "ei":
            return ("sports", "sports")
        case "search":
            return ("search", "search")
        case "containers", "collections":
            return ("collection", "collection_hub")
        case "tournaments":
            return pathComponents.count >= 2 ? ("tournament", "tournament_hub") : ("tournament", "browse")
        case "golf":
            return pathComponents.count >= 2 ? ("golf", "golf_tournament") : ("golf", "golf_category")
        case "event":
            return ("concept", "concept_card")
        case "playoffs":
            return pathComponents.count >= 2 ? ("playoffs", "league_grid") : ("playoffs", "browse")
        case "team", "teams", "sport":
            return ("team", "team_detail")
        case "my-stuff":
            return ("my_stuff", "my_stuff")
        case "preferences":
            return ("preferences", "preferences")
        case "weather", "economics", "politics", "entertainment", "calibration", "about", "what-a-percentage-means", "bug-report":
            let slug = head.replacingOccurrences(of: "-", with: "_")
            return (slug, slug)
        case "daily", "challenge":
            return ("discover", "discover")
        case "guess":
            return ("daily_game", "daily_game")
        default:
            return ("other", "other")
        }
    }
    private func routeSupportedPath(url: URL, pathComponents: [String], queryItems: [URLQueryItem]?) -> Bool {
        switch pathComponents[0] {
        case "events":
            if pathComponents.count >= 2, let id = Int(pathComponents[1]) {
                navigate(to: .eventDetail(id: id), tab: .feed)
                return true
            }
            // A link to the collection, not to one row. `bainluck://events` is
            // what LiveGamesWidget's tap-through and every one of its empty
            // states hand out, and what MenuBarView opens — and it used to fall
            // out of this switch and return false, so a reader who tapped a
            // widget showing three live games got the app's default tab
            // instead of the list they were looking at.
            selectedTab = .feed
            return true

        case "futures":
            // Browse owns the "Futures Markets — All prediction markets" hub card
            // (`LeaguesView`) and consumes `pendingRoute` (#2998), so market links
            // highlight Browse on Mac, iPad, and iPhone rather than Sports.
            if pathComponents.count >= 2, let id = Int(pathComponents[1]) {
                navigate(to: .futuresDetail(id: id), tab: .leagues)
                return true
            }
            navigate(to: .futuresList, tab: .leagues)
            return true

        case "ei":
            selectedTab = .feed
            return true

        case "search":
            let query = queryItems?.first(where: { $0.name == "q" })?.value
            selectedTab = .search
            if let query, !query.isEmpty {
                pendingSearchQuery = query
            }
            return true

        case "containers" where url.scheme == "bainluck":
            // #9652: a native entry while surface owners place #9653 cards.
            // Edition/membership come from API.
            guard pathComponents.count == 2,
                  (try? ContainerHubService.path(for: pathComponents[1])) != nil else { return false }
            let name = queryItems?.first(where: { $0.name == "name" })?.value
            navigate(to: .containerHub(slug: pathComponents[1], name: name ?? "Collection"), tab: .leagues)
            return true

        case "containers", "collections":
            // #13103: shared set URLs (`https://bainluck.com/containers/<name>`, the older
            // `https://bainluck.com/collections/<slug>` (#15382), or `bainluck://collections/<slug>`)
            // open `ContainerHubView` directly on Discover so Back lands on the front page.
            guard pathComponents.count == 2 else { return false }
            let slug = pathComponents[1]
            guard slug.count <= 200,
                  slug.range(of: "^[a-z0-9]+(?:-[a-z0-9]+)*$", options: .regularExpression) != nil,
                  (try? ContainerHubService.path(for: slug)) != nil else { return false }
            let name = queryItems?.first(where: { $0.name == "name" })?.value
            navigate(to: .containerHub(slug: slug, name: name ?? ""), tab: .discover)
            return true

        case "tournaments":
            // The US Open link. `bainluck.com/tournaments/<slug>` is a real web
            // page and `Route.tournamentHub` is a real screen that Browse and
            // Search both push — but this switch had no case for it, so the one
            // surface Alex shops during a Grand Slam was the one surface no link
            // could open. Routed to Browse, which is where the hub is reached by
            // hand and the tab that consumes `pendingRoute` for it (#2998).
            if pathComponents.count >= 2 {
                let slug = pathComponents[1]
                // `?name=` lets a caller that already knows the real title pass
                // it, so the title bar does not have to be guessed from a slug.
                let name = queryItems?.first(where: { $0.name == "name" })?.value
                navigate(
                    to: .tournamentHub(slug: slug, name: name ?? tournamentDisplayName(forSlug: slug)),
                    tab: .leagues
                )
                return true
            }
            // A link to the collection: Browse is the list of hubs.
            selectedTab = .leagues
            return true

        case "golf":
            // #1471. The third instance of the gap the `tournaments` and
            // `about` cases above are both written about: a real destination
            // with no case in the one router. `GolfTournamentView` is reached
            // by hand from the Discover card, the Golf page's hero and its tour
            // rows — and until this case existed no link could open it, which
            // also meant the screen could not be photographed before a
            // submission.
            //
            // Browse, matching `tournaments`: same kind of destination, same
            // tab, and it is a tab that CONSUMES a pushed route
            // (PendingRouteReachabilityTests is the guard for that pairing).
            if pathComponents.count >= 2 {
                let slug = pathComponents[1]
                // `?name=` lets a caller that knows the real title pass it, so
                // the title bar is not guessed from a slug. The loaded screen
                // renders the server's own name regardless.
                let name = queryItems?.first(where: { $0.name == "name" })?.value
                navigate(
                    to: .golfTournament(
                        slug: slug,
                        name: name ?? toTitleCaseAcronymSafe(slug.replacingOccurrences(of: "-", with: " "))
                    ),
                    tab: .leagues
                )
                return true
            }
            // A link to the collection: the golf category is the list.
            navigate(to: .golfCategory, tab: .leagues)
            return true

        // #6667 — `bainluck://event/ufc/26sep19`, and the web's own
        // `https://bainluck.com/event/ufc/26sep19` (colon-free since L2-113).
        // Singular `event`; plural `events/<id>` above is a game. Only a domain
        // the fight-card screen can draw is claimed — any other concept URL
        // returns false, as it did before this case existed, rather than
        // opening a screen built for bouts on a golf tournament.
        //
        // Browse, matching `golf` and `tournaments`: a tab that CONSUMES a
        // pushed route (PendingRouteReachabilityTests guards that pairing).
        case "event":
            if pathComponents.count >= 3,
               let key = ConceptKey(domain: pathComponents[1], slug: pathComponents[2]),
               ConceptCardRouting.fightCardDomains.contains(key.domain) {
                let name = queryItems?.first(where: { $0.name == "name" })?.value
                navigate(
                    to: .conceptCard(key: key.canonical, name: name ?? sportCategoryDisplayName(key.domain)),
                    tab: .leagues
                )
                return true
            }
            return false

        case "playoffs":
            if pathComponents.count >= 2 {
                navigate(to: .leagueGrid(slug: pathComponents[1]), tab: .leagues)
            } else {
                selectedTab = .leagues
            }
            return true

        // A club's own page — `bainluck://team/boston-red-sox-mlb`, and the web's
        // `https://bainluck.com/sport/baseball/mlb/team/boston-red-sox`.
        //
        // #6444 — the app has rendered `TeamDetailView` for as long as search
        // could push it, and NO URL could reach it. Two costs, and the second is
        // why this ships beside the probability fix rather than after it: a team
        // link shared out of the web app opened the default tab, and the page was
        // unphotographable, so the before/after LOOK on a team-page change had
        // nowhere to stand (notice 4). A screen with no route is a screen no lane
        // can show Alex.
        //
        // The slug is passed through rather than parsed: web reads only the last
        // component of its own URL (`lib/teamRouteSport.ts`) and lets the server
        // resolve it, so a client-side sport/league check here would be a second,
        // stricter rule about a string this app does not own.
        case "team", "teams":
            if let slug = pathComponents.dropFirst().first, !slug.isEmpty {
                navigate(to: .teamDetail(slug: slug), tab: .feed)
                return true
            }
            return false

        case "sport":
            // Only the team URL under `/sport/...` is a screen this app has. Any
            // other `/sport/<sport>/<league>` path falls through to `false`
            // exactly as it did before, rather than opening a page that answers a
            // different question than the link asked.
            if let marker = pathComponents.firstIndex(of: "team"),
               marker + 1 < pathComponents.count,
               !pathComponents[marker + 1].isEmpty {
                navigate(to: .teamDetail(slug: pathComponents[marker + 1]), tab: .feed)
                return true
            }
            return false

        case "my-stuff":
            selectedTab = .myStuff
            return true

        case "preferences":
            if usesSidebarQuickLinks {
                pendingRoute = nil
                selectedTab = .preferences
            } else {
                navigate(to: .preferences, tab: .myStuff)
            }
            return true

        case "weather":
            navigate(to: .weather, tab: .leagues)
            return true

        case "economics":
            navigate(to: .economics, tab: .leagues)
            return true

        case "politics":
            navigate(to: .politics, tab: .leagues)
            return true

        case "entertainment":
            navigate(to: .entertainment, tab: .leagues)
            return true

        case "category":
            if pathComponents.count >= 2 {
                let key = pathComponents[1]
                // #5723: the shared rule for the fallback title. A deep link to
                // a category the served list does not carry used to title the
                // screen with the raw key ("Table_Tennis").
                let name = sportCategories.first(where: { $0.id == key })?.name
                    ?? sportCategoryDisplayName(key)
                navigate(to: .sportCategory(key: key, name: name), tab: .feed)
                return true
            }

        case "daily":
            // #12601 — while the quiz is switched off, a `bainluck://daily` or
            // `bainluck.com/daily` link lands on Discover rather than pushing
            // the Daily Challenge screen, matching web's `/daily` -> `/discover`
            // redirect.
            if predictionsExperienceEnabled {
                navigate(to: .dailyChallenge, tab: .discover)
            } else {
                pendingRoute = nil
                selectedTab = .discover
            }
            return true

        case "challenge":
            if pathComponents.count >= 2 {
                if predictionsExperienceEnabled {
                    navigate(to: .friendChallenge(code: pathComponents[1]), tab: .discover)
                } else {
                    pendingRoute = nil
                    selectedTab = .discover
                }
                return true
            }

        case "calibration":
            if usesSidebarQuickLinks {
                pendingRoute = nil
                selectedTab = .calibration
            } else {
                navigate(to: .calibration, tab: .leagues)
            }
            return true

        case "about", "what-a-percentage-means":
            // `Route.about` and `AboutView` open directly at the folded
            // `"What a percentage means"` first section (#14343).
            // are reached by hand from three places (My Stuff, Preferences,
            // Browse) — but no link could open them, so the screen could not be
            // photographed and had never been walked before a submission. Same
            // shape as the `tournaments` gap above: a real destination with no
            // case in the one router.
            //
            // My Stuff, matching `preferences`: it is the profile hub the row
            // lives in, and it is a tab that CONSUMES a pushed route
            // (PendingRouteReachabilityTests is the guard for that pairing).
            //
            // The universal link is not a hijack. `AboutView` is an in-app web
            // view of `https://bainluck.com/about` itself, so opening the app
            // shows a reader the same page the link named.
            navigate(to: .about, tab: .myStuff)
            return true

        case "bug-report":
            // The rage-shake form. Its two existing triggers are a physical
            // shake and a macOS menu command — neither of which the headless
            // LOOK rig can perform, so the app's primary feedback surface was
            // the one screen no screenshot had ever been taken of.
            //
            // No tab change on purpose: this presents as a sheet OVER whatever
            // the reader is looking at (ContentView observes the flag and
            // captures a screenshot of that screen to attach), and moving the
            // tab first would both change the attached screenshot and leave the
            // reader somewhere new when they dismiss the form.
            showBugReport = true
            return true

        case "guess":
            // #12619 Piece 6 / #15350 / #16275: route shared `/guess` / `bainluck://guess`
            // links inside the app to the Play tab when the switch is on (`#14725`),
            // matching the website routes (`/guess`, `/guess/shared`, `/guess/start`,
            // `/guess/rodeo`, `/guess/known-for-rodeo`, `/guess/showdown`, and
            // `/guess/showdown/r/<roundCode>`).
            guard dailyGameEnabledForTabRouting else { return false }
            if pathComponents.count >= 2 {
                switch pathComponents[1] {
                case "showdown":
                    linkedEarlierBoard = nil
                    activeDailyGameGroupCode = nil
                    pendingDailyFriendCardLink15273 = nil
                    if let roundCode = ShowdownLinkURL15350.roundCode(from: url) {
                        playDoorPath = [.showdownLink(roundCode: roundCode)]
                    } else {
                        playDoorPath = [.showdown]
                    }
                    pendingRoute = nil
                    selectedTab = .play
                    return true
                case "rodeo", "known-for-rodeo":
                    linkedEarlierBoard = nil
                    activeDailyGameGroupCode = nil
                    pendingDailyFriendCardLink15273 = nil
                    playDoorPath = [.rodeo]
                    pendingRoute = nil
                    selectedTab = .play
                    return true
                case "start":
                    linkedEarlierBoard = nil
                    activeDailyGameGroupCode = nil
                    pendingDailyFriendCardLink15273 = nil
                    playDoorPath = []
                    pendingRoute = nil
                    selectedTab = .play
                    return true
                case "shared":
                    break
                default:
                    return false
                }
            }
            let rawGroup = queryItems?.first(where: { $0.name == "group" })?.value
            let day = queryItems?.first(where: { $0.name == "day" })?.value
            linkedEarlierBoard = DailyGameGroupBoardLogic12619.earlierBoard(
                for: rawGroup, day: day, currentDay: DailyGameBadge625A.pacificDayString()
            )
            activeDailyGameGroupCode = linkedEarlierBoard == nil &&
                DailyGameGroupBoardLogic12619.isValidGroupCode(rawGroup) ? rawGroup : nil
            pendingDailyFriendCardLink15273 = (linkedEarlierBoard == nil && activeDailyGameGroupCode == nil)
                ? DailyFriendCardLink15273.parse(queryItems: queryItems)
                : nil
            playDoorPath = (linkedEarlierBoard == nil && activeDailyGameGroupCode == nil) ? [.daily] : []
            pendingRoute = nil
            selectedTab = .play
            return true

        default:
            break
        }

        return false
    }

    /// Selects the destination tab, then queues the route after the tab transition can begin.
    func navigate(to route: Route, tab: AppTab) {
        selectedTab = tab
        // Brief delay to let tab switch animate before pushing
        DispatchQueue.main.asyncAfter(deadline: .now() + 0.1) { [weak self] in
            self?.pendingRoute = route
        }
    }

    /// Returns and clears the next route waiting for the active tab view.
    func consumeRoute() -> Route? {
        let route = pendingRoute
        pendingRoute = nil
        return route
    }

    /// Returns and clears the search query captured from a deep link.
    func consumeSearchQuery() -> String? {
        let query = pendingSearchQuery
        pendingSearchQuery = nil
        return query
    }

    /// Clears a single-card friend link once its comparison has been shown on the reveal screen.
    func consumeDailyFriendCardLink15273(_ link: DailyFriendCardLink15273) {
        if pendingDailyFriendCardLink15273 == link {
            pendingDailyFriendCardLink15273 = nil
        }
    }

    /// Command-K from another tab: the menu selects Search, then asks. Separate
    /// from the selection because arriving at Search by itself is not an ask
    /// (see `selectedTab`).
    func requestSearchFocus() {
        searchFocus.request()
    }

    /// Refreshes today's Play tab dot and app icon badge state when returning to foreground.
    func refreshDailyGamePlayedToday625A(
        date: Date = Date(),
        tracker: DailyGameReturnPing12619 = .shared
    ) async {
        let playedToday = tracker.isPlayedToday(dayPT: DailyGameBadge625A.pacificDayString(for: date))
        isDailyGamePlayedToday625A = playedToday
        await DailyGameBadge625A.syncAppIconBadge(
            isPlayedToday: playedToday,
            dailyReminderEnabled: DailyGameBadge625A.isDailyReminderEnabled()
        )
    }

    /// True once per outstanding Search-focus ask (see `MacSearchFocusTicket10878`).
    func consumeSearchFocusRequest() -> Bool {
        searchFocus.consume()
    }
}
