//
//  Bain_LuckApp.swift
//  Bain Luck
//
//  Created by bain on 2/27/26.
//

import AuthenticationServices
import FirebaseCore
import FirebaseCrashlytics
import GoogleSignIn
import SwiftUI
#if canImport(UIKit)
import UIKit
#elseif canImport(AppKit)
import AppKit
#endif

@main
struct Bain_LuckApp: App {
    #if os(iOS)
    @UIApplicationDelegateAdaptor(BainLuckAppDelegate.self) var appDelegate
    #elseif os(macOS)
    @NSApplicationDelegateAdaptor(BainLuckMacAppDelegate.self) var macAppDelegate
    #endif
    @StateObject private var authManager = AuthManager()
    @StateObject private var navCoordinator = NavigationCoordinator()
    @Environment(\.scenePhase) private var scenePhase
    #if os(macOS)
    @FocusedObject private var focusedMacNavigation: NavigationCoordinator?
    @FocusedValue(\.macBrowsingCommandsEnabled) private var macBrowsingCommandsEnabled: Bool?
    #endif
    #if DEBUG
    @StateObject private var pinManager = Bain_LuckApp.makePinManager()

    private static func makePinManager() -> PinManager {
        if let runtime = PinManagementRuntime9875.shared { return runtime.makeManager() }
        return PinManager(
            allowLegacyGuestPins: APIClient.persistedLastKnownUserId() == nil,
            initialBinding: PinAccountBinding(userID: APIClient.persistedLastKnownUserId(), authenticated: false)
        )
    }

    private func bindPins(_ identity: PinAccountBinding) {
        if let runtime = PinManagementRuntime9875.shared {
            runtime.bindRealIdentity(identity, to: pinManager)
            return
        }
        pinManager.bindAccount(identity)
    }
    #else
    @StateObject private var pinManager = PinManager(
        allowLegacyGuestPins: APIClient.persistedLastKnownUserId() == nil,
        initialBinding: PinAccountBinding(userID: APIClient.persistedLastKnownUserId(), authenticated: false)
    )
    #endif
    /// Whether the consent ask is showing. Deferred past the `212-A` first-run
    /// onboarding so a friend's first launch never meets an up-front telemetry modal
    /// before seeing value (off by default per ruling 007; togglable anytime in Preferences).
    @State private var showTelemetryConsent = TelemetryConsent.shared.needsChoice
        && UserDefaults.standard.bool(forKey: FirstRunStorageKeys212A.onboardedKey)


    init() {
        // #15087: Block production network access before any client or session initializes under XCTest.
        ProductionNetworkBlockerURLProtocol15087.installIfRunningUnderXCTest()
        // Pin the launch reference as early as app code can run, so "cold" means
        // time since launch rather than time since whichever screen happened to
        // measure itself first (latency/121).
        AppLaunchClock.touch()
        // Ruling 208-A — Siri learns the team names its phrases may carry
        // ("Ask Bain Luck about the Patriots") from the app at launch.
        SiriPhrases208B.refreshTeamNames()
        #if DEBUG
        LaunchRig.seedMyStuffColdOpenDemo14107IfAsked()
        #endif
        #if DEBUG && os(iOS) && canImport(ActivityKit)
        // #10864 — the simulator's Live Activity demo; launch argument only.
        GameActivityDemo10864.runIfAsked()
        #endif
        // Decode the last-good deck while Firebase and the window bootstrap run,
        // instead of starting disk I/O only after Discover's appearance task.
        // Detached work enters APIClient's actor; it does not touch UI or relax
        // the identity/credential gates that admit this data on first paint.
        Task.detached(priority: .userInitiated) {
            await APIClient.shared.prepareLastGoodFeedForLaunch()
        }
        FirebaseConfiguration.shared.setLoggerLevel(.min)
        FirebaseApp.configure()
        // Pre-configure Google Sign-In and purge any leftover keychain state once
        // on clean install after `_keychainStore` is initialized (#13516).
        AuthManager.prepareGoogleSignIn()
        // Resolve consent BEFORE the first telemetry call below (Queue 311 A3 /
        // ruling 007, #1632). Collection is off by default in the plist, so
        // this either leaves it off (no choice yet, or a refusal) or restores a
        // previous grant. Everything after this line is gated; nothing before
        // it may touch Firebase.
        TelemetryConsent.shared.initialize()
        AnalyticsService.flushMessagesShowdownEventsIfConsented()
        AnonymousFunnelCounts608A.shared.handleAppLaunch()
        AnonymousLifecycleCounts424A.shared.handleAppLaunch()
        #if os(iOS)
        WatchTelemetryReceiver.shared.start()
        // #12309 — Apple's diagnostics, forwarded only under the grant above.
        MetricKitSubscriber12309.shared.start()
        #if canImport(ActivityKit)
        // #13081 — start observing ActivityKit push-started Live Activities at launch,
        // even if launched headless into the background by an APNs start push.
        LiveActivityPushStartCoordinator254A.shared.start()
        #endif
        #endif
        // Subscribe to FCM registration tokens. After `configure()`, by
        // requirement — the delegate is ignored before it (#1159).
        NotificationManager.shared.startMessaging()
        #if os(macOS)
        AnalyticsService.setUserProperty("macos", forName: "platform")
        #else
        AnalyticsService.setUserProperty("ios", forName: "platform")
        #endif

        // App version
        if let version = Bundle.main.infoDictionary?["CFBundleShortVersionString"] as? String {
            AnalyticsService.setUserProperty(version, forName: "app_version")
        }

        // Return visit + session count tracking
        let defaults = UserDefaults.standard
        let sessionCount = defaults.integer(forKey: "bainluck_session_count") + 1
        defaults.set(sessionCount, forKey: "bainluck_session_count")
        SessionOpenTracker13261.shared.recordLaunch(sessionNumber: sessionCount)
        let today = Calendar.current.startOfDay(for: Date())
        if let lastVisit = defaults.object(forKey: "bainluck_last_visit") as? Date {
            let daysSince = Calendar.current.dateComponents([.day], from: lastVisit, to: today).day ?? 0
            if daysSince > 0 {
                AnalyticsService.trackReturnVisit(daysSinceLast: daysSince, sessionNumber: sessionCount)
            }
        }
        defaults.set(today, forKey: "bainluck_last_visit")

        // Days since install
        if defaults.object(forKey: "bainluck_install_date") == nil {
            defaults.set(today, forKey: "bainluck_install_date")
        }
        if let installDate = defaults.object(forKey: "bainluck_install_date") as? Date {
            let daysSinceInstall = Calendar.current.dateComponents([.day], from: installDate, to: today).day ?? 0
            AnalyticsService.setUserProperty(String(daysSinceInstall), forName: "days_since_install")
        }
    }

    var body: some Scene {
        #if os(macOS)
        Window("Bain Luck", id: MacNotificationDelivery10878.primaryWindowID) {
            MacSceneNavigationRoot(sharedLiveNavigation: navCoordinator) { navigation in
                mainWindowContent(navigation: navigation)
            }
            .environmentObject(authManager)
            .environmentObject(pinManager)
        }
        .defaultSize(width: 1200, height: 800)
        .commands {
            CommandGroup(replacing: .newItem) { }
            CommandMenu("Navigate") {
                Group {
                    Button("Discover") { selectMacTab(.discover) }
                        .keyboardShortcut("5", modifiers: .command)
                    Button("Sports") { selectMacTab(.feed) }
                        .keyboardShortcut("1", modifiers: .command)
                    Button("Browse") { selectMacTab(.leagues) }
                        .keyboardShortcut("2", modifiers: .command)
                    Button("Search") { selectMacTab(.search) }
                        .keyboardShortcut("3", modifiers: .command)
                    Button("My Stuff") { selectMacTab(.myStuff) }
                        .keyboardShortcut("4", modifiers: .command)
                    Divider()
                    Button("Quick Search") {
                        _ = MacSceneCommands10878.quickSearch(
                            target: focusedMacNavigation,
                            permitsBrowsing: macBrowsingCommandsEnabled == true
                        )
                    }
                    .keyboardShortcut("k", modifiers: .command)
                }
                .disabled(focusedMacNavigation == nil || macBrowsingCommandsEnabled != true)
            }
            CommandGroup(after: .help) {
                Button("Report a Bug") {
                    _ = MacSceneCommands10878.reportBug(target: focusedMacNavigation)
                }
                .keyboardShortcut("b", modifiers: [.command, .shift])
                .disabled(focusedMacNavigation == nil)
            }
        }
        .onChange(of: focusedMacNavigation.map { ObjectIdentifier($0) }) { _, _ in
            bindFocusedMacNavigation()
        }
        .onChange(of: macBrowsingCommandsEnabled) { _, _ in
            bindFocusedMacNavigation()
        }
        #else
        WindowGroup {
            mainWindowContent(navigation: navCoordinator)
        }
        #endif

        #if os(macOS)
        MenuBarExtra {
            MenuBarView()
        } label: {
            HStack(spacing: 3) {
                Image(systemName: "chart.line.uptrend.xyaxis")
                if navCoordinator.liveGameCount > 0 {
                    Text("\(navCoordinator.liveGameCount)")
                        .font(.system(size: 10, weight: .bold).monospacedDigit())
                }
            }
        }
        .menuBarExtraStyle(.window)

        WindowGroup(for: Int.self) { $eventId in
            if let id = eventId {
                MacSceneNavigationRoot(
                    sharedLiveNavigation: navCoordinator,
                    permitsBrowsingCommands: false,
                    initialTab: .feed
                ) { navigation in
                    NavigationStack {
                        EventDetailView(eventId: id)
                            .environmentObject(navigation)
                    }
                }
                .environmentObject(authManager)
                .environmentObject(pinManager)
            }
        }
        .defaultSize(width: 900, height: 700)
        #endif
    }

    /// iPhone/iPad keep the app coordinator; each Mac scene supplies its own.
    @ViewBuilder
    private func mainWindowContent(navigation navCoordinator: NavigationCoordinator) -> some View {
        // #10236 / #10238: a DEBUG-only synthetic host drives the real matrix through
        // real delivery from retained local inputs. Release, and any launch
        // without the argument, is the regular app.
        Group {
            #if DEBUG
            if let directory = UserDefaults.standard.string(forKey: "launch_during_matrix_10236_directory"),
               !directory.isEmpty {
                EventPropsMatrixCurrentnessActivation10236(directory: URL(fileURLWithPath: directory, isDirectory: true))
            } else if let directory = UserDefaults.standard.string(forKey: "launch_question_matrix_10238_directory"),
                      !directory.isEmpty {
                // #10238: the same kind of host for the Game and Series sections.
                EventQuestionMatrixCurrentnessActivation10238(directory: URL(fileURLWithPath: directory, isDirectory: true))
            } else if UserDefaults.standard.bool(forKey: "launch_daily_labeling_keyboard_fixture_15800") {
                DailyLabelingKeyboardFixtureHost15800()
            } else {
                ContentView()
            }
            #else
            ContentView()
            #endif
        }
            .environmentObject(authManager)
            .environmentObject(navCoordinator)
            .environmentObject(pinManager)
            // #10875 — the saved items (and their account) the Home/Lock Screen widget may show.
            .savedItemWidgets10875(pins: pinManager)
            #if os(iOS) && canImport(ActivityKit)
            // #13052 / 254: A — push-to-start Live Activity token & pin sync (no account required).
            .liveActivityPushStart254A(pins: pinManager)
            #endif
            .overlay {
                PinFeedbackToast()
                    .environmentObject(pinManager)
            }
            #if DEBUG
            .overlay(alignment: .topLeading) {
                if let runtime = PinManagementRuntime9875.shared {
                    PinRuntime9875Setup(runtime: runtime, manager: pinManager, navigation: navCoordinator)
                }
            }
            #endif
            // The consent ask (Queue 311 A3 / #1632). Presented when no
            // choice has been recorded — and only then, so it never
            // re-nags someone who declined. Nothing is collected while it
            // is up: no-choice IS a denial, so an ignored prompt is the
            // safe state rather than a leak with a timer on it.
            .sheet(isPresented: $showTelemetryConsent) {
                TelemetryConsentPrompt { _ in
                    showTelemetryConsent = false
                    SessionOpenTracker13261.shared.handleConsentChange()
                }
            }
            #if os(macOS)
            .navigationTitle(navCoordinator.liveGameTitle)
            .task { await pollLiveGames() }
            #endif
            .onChange(of: PinAccountBinding(userID: authManager.activeFeedUserId, authenticated: authManager.isAuthenticated)) { _, identity in
                let isAuth = identity.authenticated
                FirstRunChecklistStore364A.shared.syncAuthState(isAuthenticated: isAuth)
                #if DEBUG
                bindPins(identity)
                #else
                pinManager.bindAccount(identity)
                #endif
                NotificationManager.shared.setUser(id: isAuth ? authManager.user?.id : nil)
                AnalyticsService.setCrashReportingUserId(
                    isAuth ? ((authManager.user?.id).map { String($0) } ?? "") : ""
                )
                Task {
                    await pinManager.loadPins()
                }
            }
            .task {
                #if DEBUG
                bindPins(PinAccountBinding(userID: authManager.activeFeedUserId, authenticated: authManager.isAuthenticated))
                #else
                pinManager.bindAccount(PinAccountBinding(userID: authManager.activeFeedUserId, authenticated: authManager.isAuthenticated))
                #endif
                FirstRunChecklistStore364A.shared.syncAuthState(isAuthenticated: authManager.isAuthenticated)
                FirstRunChecklistStore364A.shared.syncAlertsState(isEnabled: GameAlertsPreference13083.shared.isEnabled)
                await pinManager.loadPins()
                // Wire up notification deep linking and request permission
                #if os(macOS)
                if focusedMacNavigation === navCoordinator {
                    bindFocusedMacNavigation()
                }
                #else
                NotificationManager.shared.navCoordinator = navCoordinator
                #endif
                // #13083 / Ruling 212: A — retire cold-launch permission ask; only register
                // for APNs silently if the reader already granted notification access.
                await NotificationManager.shared.registerIfAlreadyAuthorized()
                if let userId = authManager.user?.id {
                    NotificationManager.shared.setUser(id: userId)
                    AnalyticsService.setCrashReportingUserId(String(userId))
                }
                // The LOOK rig's one way to reach a screen that is not the
                // default tab (#3157). Routed through `handleURL`, so it can
                // only ever open something a real link could open, and only
                // when `-launch_route` was passed. Last in this task on
                // purpose: nothing above it is allowed to depend on the
                // rig's presence.
                if let route = LaunchRig.route() {
                    try? await Task.sleep(
                        nanoseconds: UInt64(LaunchRig.routeDelay * 1_000_000_000)
                    )
                    _ = navCoordinator.handleURL(route)
                }
                // …and then, if asked, put that screen below its own fold so
                // the camera can see the maps (`-launch_scroll`). Separate
                // wait, because this one is for the screen's network loads
                // rather than for the app to mount. Works with or without a
                // route: the default tab is scrollable too.
                #if os(iOS)
                if let points = LaunchRig.scrollOffset() {
                    try? await Task.sleep(
                        nanoseconds: UInt64(LaunchRig.scrollDelay * 1_000_000_000)
                    )
                    LaunchRigScroll.scrollPage(to: points)
                }
                #endif
            }
            .onReceive(NotificationCenter.default.publisher(for: ASAuthorizationAppleIDProvider.credentialRevokedNotification)) { _ in
                authManager.checkCredentialState()
            }
            .onChange(of: scenePhase) { _, phase in
                if phase == .active && authManager.isAuthenticated {
                    Task { await pinManager.refreshPinsIfStale() }
                }
            }
            #if os(iOS)
            .onReceive(NotificationCenter.default.publisher(for: UIScene.didActivateNotification)) { _ in
                authManager.checkCredentialState()
                authManager.retrySessionIfNeeded()
                if authManager.isAuthenticated {
                    Task { await authManager.refreshAccessLevel(trigger: .foreground) }
                    Task { await pinManager.refreshPinsIfStale() }
                }
                AnonymousLifecycleCounts424A.shared.markSessionBecameActive()
                Task {
                    _ = await NotificationManager.shared.notificationAuthorizationStatus()
                    await LabelerDailyReminder14562.syncOnSceneActiveIfListed(
                        userId: authManager.user?.id,
                        isListedLabeler: authManager.isListedLabeler,
                        remainingCount: DailyLabelingStore14562.shared.remainingDailyCount
                    )
                    await DailyGameMorningReminder14725.shared.syncFromDeviceState()
                    await PlayDoorExamplesStore14966.shared.prefetch()
                    await runDailyCatchUpIfNeeded()
                }
            }
            .onChange(of: authManager.isLoading) { _, loading in
                if !loading {
                    Task { await runDailyCatchUpIfNeeded() }
                }
            }
            .onChange(of: authManager.user?.id) { _, id in
                if id != nil {
                    Task { await runDailyCatchUpIfNeeded() }
                }
            }
            .onChange(of: authManager.activeFeedUserId) { _, id in
                if id == nil && !authManager.isLoading {
                    Task { await runDailyCatchUpIfNeeded() }
                }
            }
            .onReceive(NotificationCenter.default.publisher(for: UIApplication.didEnterBackgroundNotification)) { _ in
                SessionOpenTracker13261.shared.persistPendingToHeldQueueIfUnanswered()
                AnonymousLifecycleCounts424A.shared.markSessionCleanBackgroundOrExit()
                AnonymousFunnelCounts608A.shared.flush()
            }
            .onReceive(NotificationCenter.default.publisher(for: UIApplication.willTerminateNotification)) { _ in
                SessionOpenTracker13261.shared.persistPendingToHeldQueueIfUnanswered()
                AnonymousLifecycleCounts424A.shared.markSessionCleanBackgroundOrExit()
                AnonymousFunnelCounts608A.shared.flush()
            }
            #elseif os(macOS)
            .onReceive(NotificationCenter.default.publisher(for: NSApplication.didBecomeActiveNotification)) { _ in
                authManager.checkCredentialState()
                authManager.retrySessionIfNeeded()
                if authManager.isAuthenticated {
                    Task { await authManager.refreshAccessLevel(trigger: .foreground) }
                    Task { await pinManager.refreshPinsIfStale() }
                }
                AnonymousLifecycleCounts424A.shared.markSessionBecameActive()
            }
            .onReceive(NotificationCenter.default.publisher(for: NSApplication.willResignActiveNotification)) { _ in
                SessionOpenTracker13261.shared.persistPendingToHeldQueueIfUnanswered()
                AnonymousLifecycleCounts424A.shared.markSessionCleanBackgroundOrExit()
                AnonymousFunnelCounts608A.shared.flush()
            }
            .onReceive(NotificationCenter.default.publisher(for: NSApplication.willTerminateNotification)) { _ in
                SessionOpenTracker13261.shared.persistPendingToHeldQueueIfUnanswered()
                AnonymousLifecycleCounts424A.shared.markSessionCleanBackgroundOrExit()
                AnonymousFunnelCounts608A.shared.flush()
            }
            #endif
            .onOpenURL { url in
                // Google Sign-In uses the reversed client ID scheme
                if url.scheme?.contains("googleusercontent") == true {
                    GIDSignIn.sharedInstance.handle(url)
                } else {
                    // #12482: every door below opens in front of the reader, not behind a sheet
                    // or full-screen view they left open.
                    LinkInFront12482.open(url, with: navCoordinator)
                }
            }
            .onContinueUserActivity(GameContinuation.activityType) { activity in
                LinkInFront12482.closingWhatIsOpen { _ = navCoordinator.handleGameContinuation(activity) }
            }
            .onContinueUserActivity(StoryContinuation.activityType) { activity in
                LinkInFront12482.closingWhatIsOpen { _ = navCoordinator.handleStoryContinuation(activity) }
            }
            .onContinueUserActivity(NSUserActivityTypeBrowsingWeb) { activity in
                if let url = activity.webpageURL {
                    LinkInFront12482.open(url, with: navCoordinator)
                }
            }
            // #10874 — saved/recent Spotlight index + opening a tapped result.
            .spotlight10874(userID: authManager.activeFeedUserId, pins: pinManager, navigation: navCoordinator)
            // #12304 — an App Store rating, asked once at a calm moment.
            .reviewPrompt12304(navigation: navCoordinator)
    }

    #if os(iOS)
    @MainActor
    private func runDailyCatchUpIfNeeded() async {
        let isAuthPending = authManager.isLoading || (!authManager.isAuthenticated && authManager.activeFeedUserId != nil)
        await DailyGameAppOpenCatchUpCall211.runIfNeeded(
            isSignedIn: authManager.isAuthenticated,
            accountUserID: authManager.user.map { String($0.id) },
            signedInDisplayName: authManager.user?.displayName,
            isAuthPending: isAuthPending
        )
    }
    #endif

    #if os(macOS)
    /// Keep external notification routing on the eligible focused main scene,
    /// rather than whichever background window happened to finish its task last.
    private func bindFocusedMacNavigation() {
        NotificationManager.shared.bindMacNavigation(
            macBrowsingCommandsEnabled == true ? focusedMacNavigation : nil
        )
    }

    private func selectMacTab(_ tab: AppTab) {
        _ = MacSceneCommands10878.selectTab(
            tab,
            target: focusedMacNavigation,
            permitsBrowsing: macBrowsingCommandsEnabled == true
        )
    }
    #endif

    #if os(macOS)
    @MainActor
    private func pollLiveGames() async {
        while !Task.isCancelled {
            do {
                let feed = try await APIClient.shared.fetchFeed(
                    limit: 10,
                    myTeamsOnly: true,
                    includeFutures: false
                )
                let liveEvents = feed.items
                    .compactMap { $0.event }
                    .filter { $0.status == "live" }

                if let best = liveEvents.first {
                    // #3430 — one matchup, both sides, one line of text.
                    let (away, home) = TeamShortName.shortPair(
                        away: best.awayTeam, home: best.homeTeam,
                        sportKey: best.sport
                    )
                    let score = "\(away) \(best.awayScore ?? 0) - \(home) \(best.homeScore ?? 0)"
                    // #5057 — the seventh site. This was a FALLBACK, not a join,
                    // so it never doubled and #4880 left it: it printed ESPN's
                    // period verbatim, and the dropdown row right underneath it
                    // (`MenuBarView`) already said `Q4 6:34`. Delegating also
                    // gains the clock this dropped on football, where the raw
                    // period carries it as a prefix rather than beside it.
                    let period = PeriodLabel.liveStatusText(
                        period: best.espn?.period, gameClock: best.espn?.gameClock) ?? ""
                    navCoordinator.liveGameTitle = period.isEmpty ? score : "\(score) • \(period)"
                    navCoordinator.liveGameCount = liveEvents.count
                } else {
                    navCoordinator.liveGameTitle = "Bain Luck"
                    navCoordinator.liveGameCount = 0
                }
            } catch {
                navCoordinator.liveGameTitle = "Bain Luck"
            }
            try? await Task.sleep(nanoseconds: 30_000_000_000) // 30s
        }
    }
    #endif
}
