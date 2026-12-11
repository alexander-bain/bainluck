//
//  NotificationManager.swift
//  Bain Luck
//
//  Created by bain on 5/13/26.
//

import Combine
import FirebaseMessaging
import Foundation
#if canImport(GoogleSignIn)
import GoogleSignIn
#endif
import os
import UserNotifications
#if canImport(UIKit)
import UIKit
#elseif canImport(AppKit)
import AppKit
#endif

private let logger = Logger(subsystem: "com.bainluck", category: "notifications")

/// Manages push notification registration and device token capture.
///
/// Usage: Create as a `@StateObject` in the app entry point and call
/// `requestPermissionAfterDelay()` once the app has loaded. When the user
/// is authenticated, call `setUser(id:)` so the token registration
/// includes the user identity.
final class NotificationManager: NSObject, ObservableObject, UNUserNotificationCenterDelegate, MessagingDelegate {
    static let shared = NotificationManager()

    /// The kinds of push token this app registers. Both are sent to the backend:
    /// the APNS hex is the historical path and the fallback if messaging init
    /// fails, and the FCM registration token is the only one the digest sender
    /// can actually deliver to (#1159).
    enum TokenKind: String {
        case apns
        case fcm
    }

    @Published var isPermissionGranted = false
    private static let cachedAuthStatusDefaultsKey = "bainluck_last_known_notification_auth_status_v1"

    /// Last observed OS notification permission status so Settings UI renders
    /// its initial state synchronously without a mid-read layout jump (`#14341`).
    @Published private(set) var cachedAuthorizationStatus: UNAuthorizationStatus = {
        guard UserDefaults.standard.object(forKey: cachedAuthStatusDefaultsKey) != nil else {
            return .notDetermined
        }
        return UNAuthorizationStatus(
            rawValue: UserDefaults.standard.integer(forKey: cachedAuthStatusDefaultsKey)
        ) ?? .notDetermined
    }()

    /// Why APNS registration failed, if it did — surfaced, not just logged.
    ///
    /// #2109 / UX-P125 item 4. The verdict on the zero-registration bug was
    /// "client side, before the wire", and the reason it took a verdict to
    /// establish that is sitting right here: the failure callback logged at
    /// `.info`, called the failure "skipped", and stored nothing. So a hard
    /// entitlement rejection and a simulator with no APNS at all produced the
    /// same single grey line, in a log nobody reads, on a device nobody is
    /// attached to — and `isPermissionGranted == true` alongside it read as
    /// "push is set up". Permission granted and registration failed is exactly
    /// the state the report described, and nothing in the app could say so.
    ///
    /// Non-nil here means: the OS refused to issue a device token. There will be
    /// no APNS token, therefore no FCM token, therefore no row in
    /// `device_tokens`, therefore no delivery — however green the permission
    /// prompt looked.
    @Published private(set) var apnsRegistrationFailure: String?

    /// True once APNS has handed us a device token. Paired with
    /// `isPermissionGranted` this distinguishes the three states that used to
    /// look alike: not asked, asked-and-refused, and granted-but-unregistered.
    @Published private(set) var isAPNSRegistered = false

    /// The raw APNS device token, hex-encoded. FCM CANNOT send to this.
    private(set) var deviceToken: String?

    /// The Firebase registration token. The digest CAN send to this.
    private(set) var fcmToken: String?

    /// The authenticated user's ID (set after sign-in).
    private var userId: Int?

    /// The token value last successfully registered, PER KIND.
    ///
    /// This used to be a single `tokenRegistered` Bool for a single token, and
    /// leaving it that way would have been the quiet way to lose this whole
    /// item: the second registration would hit the `guard` and return, so the
    /// FCM token — the entire point of the change — would never reach the
    /// backend, while the logs happily reported a successful registration.
    ///
    /// Keyed by value rather than a per-kind Bool so a ROTATED token
    /// re-registers instead of being mistaken for one already sent.
    private struct RegisteredEntry: Equatable {
        let token: String
        let userId: Int?
    }

    private var registeredByKind: [TokenKind: RegisteredEntry] = [:]
    private var inFlightByKind: [TokenKind: RegisteredEntry] = [:]

    typealias RegisterTokenHandler = @Sendable (String, String, Int?, String) async throws -> NotificationRegisterResponse
    typealias UnregisterTokenHandler = @Sendable (String, String, String, String) async throws -> NotificationRegisterResponse

    private let registerHandler: RegisterTokenHandler
    private let unregisterHandler: UnregisterTokenHandler
    private var pendingSignOutDetachTask: Task<Void, Never>?

    /// Reference to the nav coordinator for deep linking from notifications.
    weak var navCoordinator: NavigationCoordinator?

    #if os(macOS)
    @MainActor
    func bindMacNavigation(_ navigation: NavigationCoordinator?) {
        navCoordinator = navigation
        MacNotificationDelivery10878.shared.bind(navigation, permitsBrowsing: navigation != nil)
    }

    #endif

    private convenience override init() {
        self.init(
            registerHandler: { token, platform, userId, tokenKind in
                try await APIClient.shared.registerDeviceToken(
                    deviceToken: token,
                    platform: platform,
                    userId: userId,
                    tokenKind: tokenKind
                )
            },
            unregisterHandler: { token, platform, tokenKind, authToken in
                try await APIClient.shared.unregisterDeviceToken(
                    deviceToken: token,
                    platform: platform,
                    tokenKind: tokenKind,
                    authToken: authToken
                )
            }
        )
    }

    init(
        registerHandler: @escaping RegisterTokenHandler,
        unregisterHandler: @escaping UnregisterTokenHandler
    ) {
        self.registerHandler = registerHandler
        self.unregisterHandler = unregisterHandler
        super.init()
        UNUserNotificationCenter.current().delegate = self
        registerNotificationCategories()
    }

    // MARK: - Notification routing (#2060 item 6)

    /// Where a notification interaction lands. An explicit `.none` rather than an
    /// Optional: "this payload names nowhere" is a real answer a test should be
    /// able to assert, not an absence.
    nonisolated enum NotificationDestination: Equatable {
        case labeling
        case dailyGame
        case url(URL)
        case event(id: Int)
        case market(id: Int)
        case none
    }

    // MARK: - Notification categories (#2060 item 6)

    /// The category the morning digest's admin variant declares, and the action
    /// on it. Must match `LABELING_NOTIFICATION_CATEGORY` in
    /// `backend/app/utils/morning_digest.py`; asserted by
    /// `LabelingNudgeContractTests`.
    static let labelingCategoryId = "morning_digest_admin"
    static let labelingActionId = "label_today"

    /// Where one notification interaction should land.
    ///
    /// ── PURE, BECAUSE THE ORDERING IS THE BUG AND A GREP CANNOT CATCH IT ─────
    ///
    /// `UNNotificationResponse` cannot be constructed in a test without private
    /// API, so the delegate method itself is untestable and the only guard on it
    /// was a source grep asserting the action check appears ABOVE the `url` read.
    /// Mutation M14 defanged the condition without moving it and the grep stayed
    /// green — it was checking line order, which is a proxy for the decision, not
    /// the decision.
    ///
    /// So the decision moves here, where a test can execute it. `static` and
    /// `nonisolated` for the same reason `driftRefusalMessage` is: a test should
    /// not need the manager or the main actor to ask what a payload means.
    ///
    /// The action takes precedence over `url` because BOTH keys are present on an
    /// admin digest — the action's destination is the labelling queue, the body
    /// tap's is the market. Reading `url` first sends every action tap to the
    /// market: the button is there, it animates, and it silently does the wrong
    /// thing.
    nonisolated static func notificationDestination(
        actionIdentifier: String,
        userInfo: [AnyHashable: Any]
    ) -> NotificationDestination {
        if actionIdentifier == labelingActionId {
            return .labeling
        }
        if (userInfo["route"] as? String) == LabelerDailyReminder14562.routeKey
            || (userInfo["kind"] as? String) == LabelerDailyReminder14562.kindKey {
            return .labeling
        }
        if (userInfo["route"] as? String) == DailyGameMorningReminder14725.routeKey
            || (userInfo["kind"] as? String) == DailyGameMorningReminder14725.kindKey {
            return .dailyGame
        }
        if let urlString = userInfo["url"] as? String,
           let url = URL(string: urlString) {
            return .url(url)
        }
        if let eventId = Self.positiveInt(from: userInfo["event_id"]) {
            return .event(id: eventId)
        }
        if let marketId = Self.positiveInt(from: userInfo["market_id"]) {
            return .market(id: marketId)
        }
        return .none
    }

    /// Accepts either JSON integer (`Int` / `NSNumber`, rejecting `Bool`) or numeric `String`
    /// so APNs payloads from `GameAlertPush` (#13088, integer `event_id`) and legacy string
    /// payloads both route directly to the event or market page (#13082 / #13083).
    nonisolated private static func positiveInt(from raw: Any?) -> Int? {
        if let number = raw as? NSNumber {
            // `CFGetTypeID(number) == CFBooleanGetTypeID()` rejects JSON booleans that bridge to NSNumber.
            if CFGetTypeID(number) == CFBooleanGetTypeID() { return nil }
            let intValue = number.intValue
            return intValue > 0 && number.doubleValue == Double(intValue) ? intValue : nil
        }
        if let text = raw as? String, let intValue = Int(text), intValue > 0 {
            return intValue
        }
        return nil
    }

    nonisolated static func notificationOpenDescriptor(
        actionIdentifier: String,
        userInfo: [AnyHashable: Any]
    ) -> (payloadId: String?, surface: String, destinationType: String)? {
        let payloadId = userInfo["payload_id"] as? String
        let destination = notificationDestination(actionIdentifier: actionIdentifier, userInfo: userInfo)
        let destinationType: String
        switch destination {
        case .labeling:
            destinationType = "discover_labeling"
        case .dailyGame:
            destinationType = "daily_game"
        case .event:
            destinationType = "event"
        case .market:
            destinationType = "futures"
        case .url(let url):
            var components = url.pathComponents.filter { $0 != "/" }
            if url.scheme?.lowercased() == "bainluck", let host = url.host, !host.isEmpty {
                components.insert(host, at: 0)
            }
            destinationType = WidgetAndAlertTelemetry13261.destinationType(for: components)
        case .none:
            guard payloadId != nil else { return nil }
            destinationType = "other"
        }
        let surface = (payloadId != nil) ? "digest" : "game_alert"
        return (payloadId: payloadId, surface: surface, destinationType: destinationType)
    }

    /// Registering the category is what makes the "Label today" button exist.
    ///
    /// ** REGISTERED UNCONDITIONALLY, SURFACED CONDITIONALLY. ** Categories are a
    /// client-side table consulted when a push names one, so registering costs
    /// nothing and shows nobody anything. The server puts `category` on the
    /// payload only for an admin recipient, so on every other device this entry
    /// is simply never referenced — the gate is on the send, where it can be
    /// tested against the recipient's identity, not on the client, where it would
    /// depend on a build flag being right.
    private func registerNotificationCategories() {
        let labelToday = UNNotificationAction(
            identifier: Self.labelingActionId,
            title: "Label today",
            options: [.foreground]
        )
        let digestAdmin = UNNotificationCategory(
            identifier: Self.labelingCategoryId,
            actions: [labelToday],
            intentIdentifiers: [],
            options: []
        )
        UNUserNotificationCenter.current().setNotificationCategories([digestAdmin])
    }

    /// Attach to Firebase Messaging. Must be called AFTER `FirebaseApp.configure()`
    /// — setting the delegate earlier silently does nothing, which would look
    /// exactly like Firebase never issuing a token.
    func startMessaging() {
        Messaging.messaging().delegate = self
        // Ask for the current token as well as subscribing to rotations: the
        // delegate callback fires on issue/refresh, and on a launch where the
        // token is already cached there is nothing to fire.
        Messaging.messaging().token { [weak self] token, error in
            if let error {
                logger.warning("FCM token fetch failed: \(error.localizedDescription)")
                return
            }
            guard let token else { return }
            self?.handleFCMToken(token)
        }
    }

    // MARK: - UNUserNotificationCenterDelegate

    /// Show notifications as banners even when the app is in the foreground.
    func userNotificationCenter(
        _ center: UNUserNotificationCenter,
        willPresent notification: UNNotification,
        withCompletionHandler completionHandler: @escaping (UNNotificationPresentationOptions) -> Void
    ) {
        completionHandler([.banner, .sound, .badge])
    }

    /// Handle notification taps — deep link into the relevant content.
    func userNotificationCenter(
        _ center: UNUserNotificationCenter,
        didReceive response: UNNotificationResponse,
        withCompletionHandler completionHandler: @escaping () -> Void
    ) {
        let userInfo = response.notification.request.content.userInfo

        if let open = Self.notificationOpenDescriptor(
            actionIdentifier: response.actionIdentifier,
            userInfo: userInfo
        ) {
            AnalyticsService.trackPushOpened(
                payloadId: open.payloadId,
                surface: open.surface,
                destinationType: open.destinationType
            )
        }

        // The decision is `notificationDestination`, which is pure and tested.
        // This method's remaining job is dispatch — see that function for why the
        // precedence between the action and `url` is load-bearing.
        #if os(macOS)
        let destination = Self.notificationDestination(
            actionIdentifier: response.actionIdentifier,
            userInfo: userInfo
        )
        Task { @MainActor in
            MacNotificationDelivery10878.shared.receive(destination)
        }
        #else
        let destination = Self.notificationDestination(
            actionIdentifier: response.actionIdentifier,
            userInfo: userInfo
        )
        Task { @MainActor in
            Self.routeDestinationOnIOS(destination, navCoordinator: self.navCoordinator)
        }

        #endif
        completionHandler()
    }

    #if os(iOS)
    /// Routes a tapped push notification on iOS, dismissing any open sheet or full-screen modal
    /// first (`IntentRouteCloser10873` / `IntentRouteHandoff10873`) and surviving cold launch
    /// before `navCoordinator` mounts (#13082, #12482).
    @MainActor
    static func routeDestinationOnIOS(
        _ destination: NotificationDestination,
        navCoordinator: NavigationCoordinator?,
        closePresentations: ((@escaping @MainActor () -> Void) -> Void)? = nil,
        handoff: ((URL) -> Bool)? = nil
    ) {
        let performClose: (@escaping @MainActor () -> Void) -> Void = { route in
            if let closePresentations {
                closePresentations(route)
            } else {
                IntentRouteCloser10873.closePresentations(
                    over: IntentRouteCloser10873.foregroundRoots(),
                    then: route
                )
            }
        }
        let performHandoff: (URL) -> Bool = { url in
            if let handoff {
                return handoff(url)
            }
            return IntentRouteHandoff10873.shared.post(url)
        }

        switch destination {
        case .labeling:
            performClose {
                navCoordinator?.navigate(to: .dailyLabeling14562(), tab: .myStuff)
            }
        case .dailyGame:
            guard navCoordinator != nil else {
                _ = performHandoff(IntentLinks10873.dailyGame)
                return
            }
            performClose {
                if let guessURL = URL(string: "https://bainluck.com/guess"),
                   navCoordinator?.handleURL(guessURL) == true {
                    return
                }
                if navCoordinator?.dailyGameEnabledForTabRouting == true {
                    navCoordinator?.selectedTab = .play
                    navCoordinator?.pendingRoute = nil
                    return
                }
                navCoordinator?.selectedTab = .discover
                navCoordinator?.pendingRoute = nil
            }
        case .url(let url):
            if performHandoff(url) { return }
            performClose {
                _ = navCoordinator?.handleURL(url)
            }
        case .event(let eventId):
            if let url = IntentLinks10873.event(id: eventId), performHandoff(url) {
                return
            }
            performClose {
                navCoordinator?.navigate(to: .eventDetail(id: eventId), tab: .feed)
            }
        case .market(let marketId):
            if let url = IntentLinks10873.market(id: marketId), performHandoff(url) {
                return
            }
            performClose {
                navCoordinator?.navigate(to: .futuresDetail(id: marketId), tab: .feed)
            }
        case .none:
            break
        }
    }
    #endif

    // MARK: - Public API

    /// Launch-argument key that skips the first-run permission prompt (#3141).
    ///
    /// A headless screenshot rig cannot dismiss a system alert — there are no
    /// Apple events in the sandbox — so `UNUserNotificationCenter`'s dialog sits
    /// over the app for the rest of the session and every unattended shot of
    /// Discover photographs the dialog instead of the feed. Neither
    /// `simctl privacy … deny notifications` nor erasing the device helps: the
    /// request is re-issued unconditionally on every launch, so there is nothing
    /// for a reinstall to clear.
    ///
    /// `xcrun simctl launch <sim> <bundle> -suppress_notification_prompt YES`.
    static let suppressPromptKey = "suppress_notification_prompt"

    /// Whether the first-run permission prompt should be asked at all.
    ///
    /// Pure and injectable so the rig's contract is a test, not a convention.
    /// It can only ever SKIP the ask, which is what keeps it a test affordance
    /// rather than a product setting: not asking grants nothing, so the
    /// suppressed state is identical to a reader who ignored the prompt.
    static func shouldRequestPermission(defaults: UserDefaults = .standard) -> Bool {
        !defaults.bool(forKey: suppressPromptKey)
    }

    /// #13083 / Ruling 212: A — replaces the retired cold-launch permission ask:
    /// checks current system authorization without ever presenting a dialog, and
    /// registers for remote notifications only if the reader already granted access.
    @MainActor
    func registerIfAlreadyAuthorized() async {
        let status = await notificationAuthorizationStatus()
        #if os(iOS)
        let granted = status == .authorized || status == .provisional || status == .ephemeral
        #else
        let granted = status == .authorized || status == .provisional
        #endif
        isPermissionGranted = granted
        if granted {
            registerForRemoteNotifications()
        }
    }

    /// Reads the current system notification authorization status without prompting.
    @MainActor
    func notificationAuthorizationStatus() async -> UNAuthorizationStatus {
        let status = await UNUserNotificationCenter.current().notificationSettings().authorizationStatus
        recordAuthorizationStatus(status)
        return status
    }

    @MainActor
    func recordAuthorizationStatus(_ status: UNAuthorizationStatus) {
        if cachedAuthorizationStatus != status {
            cachedAuthorizationStatus = status
        }
        UserDefaults.standard.set(status.rawValue, forKey: Self.cachedAuthStatusDefaultsKey)
    }

    /// #13083 / Ruling 261: A — requests standard notification authorization (respects Focus,
    /// never Time Sensitive) when the reader opts in via Settings or the contextual pin ask.
    @MainActor
    func requestStandardPermissionForGameAlerts() async -> UNAuthorizationStatus {
        guard Self.shouldRequestPermission() else {
            logger.info("Notification permission prompt suppressed by launch argument")
            return await notificationAuthorizationStatus()
        }
        await requestPermission()
        return await notificationAuthorizationStatus()
    }

    /// Retired cold-launch prompt (#13083 / Ruling 212: A). Kept only for compatibility;
    /// `Bain_LuckApp` calls `registerIfAlreadyAuthorized()` instead.
    @available(*, deprecated, message: "Cold-launch notification prompt retired by #13083 (Ruling 212: A); ask in context instead.")
    func requestPermissionAfterDelay(seconds: TimeInterval = 5) {
        guard Self.shouldRequestPermission() else {
            logger.info("Notification permission prompt suppressed by launch argument")
            return
        }
        Task {
            try? await Task.sleep(nanoseconds: UInt64(seconds * 1_000_000_000))
            await requestPermission()
        }
    }

    /// Associate a user ID with this device. Re-registers the token if
    /// we already have one so the backend links token -> user.
    func setUser(id: Int?) {
        let changed = userId != id
        userId = id
        guard changed else { return }
        // Every kind we hold must be re-linked to the new identity, not just
        // the APNS one.
        registeredByKind.removeAll()
        Task { await registerAllTokens() }
    }

    /// Called from the AppDelegate when APNS returns a device token.
    func didRegisterForRemoteNotifications(deviceToken data: Data) {
        let hex = data.map { String(format: "%02x", $0) }.joined()
        let tokenChanged = self.deviceToken != hex
        self.deviceToken = hex
        if tokenChanged {
            registeredByKind[.apns] = nil
        }
        // Success clears the failure: a device that recovers (re-signed build,
        // network back) must not keep reporting the old refusal forever.
        apnsRegistrationFailure = nil
        isAPNSRegistered = true
        logger.info("APNS device token received (\(hex.prefix(8))...)")
        // Hand the raw token to Messaging so it can mint the FCM registration
        // token. Without this the SDK has no APNS token to pair and the fetch
        // in `startMessaging` can hang unresolved.
        Messaging.messaging().apnsToken = data
        #if os(iOS) && canImport(ActivityKit)
        Task { @MainActor in
            await LiveActivityPushStartCoordinator254A.shared.receiveNotificationToken(data)
        }
        #endif
        Task { await registerAllTokens() }
    }

    /// A new or rotated FCM registration token.
    private func handleFCMToken(_ token: String) {
        guard fcmToken != token else { return }
        fcmToken = token
        registeredByKind[.fcm] = nil
        logger.info("FCM registration token received (\(token.prefix(8))...)")
        Task { await registerAllTokens() }
    }

    // MARK: - MessagingDelegate

    func messaging(_ messaging: Messaging, didReceiveRegistrationToken fcmToken: String?) {
        guard let fcmToken else { return }
        handleFCMToken(fcmToken)
    }

    /// Called from the AppDelegate when APNS registration FAILS.
    ///
    /// It used to say "APNS registration skipped", at `.info`, and stop there.
    /// Every word of that was wrong in a way that cost #2109 a whole cycle:
    /// "skipped" describes a decision not to try, this is the OS refusing after
    /// we tried; `.info` is the level for things that went to plan; and storing
    /// nothing meant the app's own state said push was fine. Zero device tokens
    /// with permission granted is precisely what this callback firing looks
    /// like from the server — and precisely what it looked like from the client
    /// too, which is to say, like nothing at all.
    ///
    /// So: `.error`, the NSError domain/code (the entitlement rejection and a
    /// simulator's "no APNS" are different codes and the distinction is the
    /// whole diagnosis), and a published field so the failure is legible
    /// somewhere other than a console nobody has attached.
    func didFailToRegisterForRemoteNotifications(error: Error) {
        let ns = error as NSError
        let detail = "\(ns.domain) \(ns.code): \(ns.localizedDescription)"
        apnsRegistrationFailure = detail
        isAPNSRegistered = false
        logger.error(
            """
            APNS registration FAILED — no device token will be issued, so no push \
            can be delivered to this install regardless of permission state. \
            \(detail, privacy: .public)
            """
        )
    }

    // MARK: - Private

    @MainActor
    private func requestPermission() async {
        let center = UNUserNotificationCenter.current()
        do {
            let granted = try await center.requestAuthorization(options: [.alert, .badge, .sound])
            isPermissionGranted = granted
            AnalyticsService.trackPushPermissionResult(granted: granted, surface: "system_prompt")
            logger.info("Notification permission \(granted ? "granted" : "denied")")
            if granted {
                registerForRemoteNotifications()
            }
        } catch {
            logger.error("Notification permission request failed: \(error.localizedDescription)")
        }
    }

    @MainActor
    private func registerForRemoteNotifications() {
        #if os(iOS)
        UIApplication.shared.registerForRemoteNotifications()
        #elseif os(macOS)
        NSApplication.shared.registerForRemoteNotifications()
        #endif
    }

    private static var currentPlatform: String {
        #if os(iOS)
        return "ios"
        #elseif os(macOS)
        return "macos"
        #else
        return "unknown"
        #endif
    }

    #if DEBUG
    func setTokensForTesting(apns: String?, fcm: String?) {
        self.deviceToken = apns
        self.fcmToken = fcm
        self.registeredByKind.removeAll()
        self.inFlightByKind.removeAll()
    }
    #endif

    /// Detach all held push tokens on the server while the session JWT is
    /// still valid, BEFORE `clearStoredAuth()` wipes Keychain (#12569 app half).
    @discardableResult
    func detachAllTokensForSignOut(authToken: String?) -> Task<Void, Never>? {
        guard let authToken, !authToken.isEmpty else { return nil }
        var tokens: [(token: String, kind: TokenKind)] = []
        if let deviceToken, !deviceToken.isEmpty {
            tokens.append((deviceToken, .apns))
        }
        if let fcmToken, !fcmToken.isEmpty {
            tokens.append((fcmToken, .fcm))
        }
        registeredByKind.removeAll()
        inFlightByKind.removeAll()
        guard !tokens.isEmpty else { return nil }

        let previousDetach = pendingSignOutDetachTask
        let unregister = unregisterHandler
        let platform = Self.currentPlatform
        let task = Task {
            if let previousDetach {
                await previousDetach.value
            }
            for entry in tokens {
                do {
                    let _: NotificationRegisterResponse = try await unregister(
                        entry.token,
                        platform,
                        entry.kind.rawValue,
                        authToken
                    )
                    logger.info("Device token detached on sign-out (kind=\(entry.kind.rawValue))")
                } catch {
                    logger.warning(
                        "Failed to detach \(entry.kind.rawValue) device token on sign-out: \(error.localizedDescription)"
                    )
                }
            }
        }
        pendingSignOutDetachTask = task
        return task
    }

    /// Register every token we currently hold, one call per kind.
    ///
    /// Additive by design: the APNS registration is kept exactly as it was.
    /// It is the fallback if messaging init fails, and keeping it is what makes
    /// a partial rollout observable — if the FCM half silently never works,
    /// the backend still shows an `apns` row rather than nothing at all.
    private func registerAllTokens() async {
        if let detach = pendingSignOutDetachTask {
            await detach.value
        }
        if let deviceToken {
            await register(token: deviceToken, kind: .apns)
        }
        if let fcmToken {
            await register(token: fcmToken, kind: .fcm)
        }
    }

    private func register(token: String, kind: TokenKind) async {
        let entry = RegisteredEntry(token: token, userId: userId)
        guard registeredByKind[kind] != entry, inFlightByKind[kind] != entry else { return }
        inFlightByKind[kind] = entry
        defer {
            if inFlightByKind[kind] == entry {
                inFlightByKind[kind] = nil
            }
        }

        let platform = Self.currentPlatform

        do {
            let _: NotificationRegisterResponse = try await registerHandler(
                token,
                platform,
                entry.userId,
                kind.rawValue
            )
            registeredByKind[kind] = entry
            logger.info("Device token registered with backend (kind=\(kind.rawValue))")
        } catch {
            logger.warning(
                "Failed to register \(kind.rawValue) device token: \(error.localizedDescription)"
            )
            // Will retry on next app launch or user change
        }
    }
}

// MARK: - Response Model

nonisolated struct NotificationRegisterResponse: Decodable, Sendable {
    let status: String
}

// MARK: - AppDelegate for APNS Callbacks

#if os(iOS)
class BainLuckAppDelegate: NSObject, UIApplicationDelegate {
    func application(
        _ application: UIApplication,
        didFinishLaunchingWithOptions launchOptions: [UIApplication.LaunchOptionsKey: Any]? = nil
    ) -> Bool {
        #if canImport(ActivityKit)
        // #13081 — begin observing push-started Live Activities immediately when iOS
        // wakes the app in the background (without requiring a SwiftUI scene `.task`).
        MainActor.assumeIsolated {
            LiveActivityPushStartCoordinator254A.shared.start()
        }
        #endif
        return true
    }

    func application(
        _ application: UIApplication,
        didRegisterForRemoteNotificationsWithDeviceToken deviceToken: Data
    ) {
        NotificationManager.shared.didRegisterForRemoteNotifications(deviceToken: deviceToken)
    }

    func application(
        _ application: UIApplication,
        didFailToRegisterForRemoteNotificationsWithError error: Error
    ) {
        NotificationManager.shared.didFailToRegisterForRemoteNotifications(error: error)
    }

    func application(
        _ app: UIApplication,
        open url: URL,
        options: [UIApplication.OpenURLOptionsKey: Any] = [:]
    ) -> Bool {
        #if canImport(GoogleSignIn)
        return GIDSignIn.sharedInstance.handle(url)
        #else
        return false
        #endif
    }
}
#elseif os(macOS)
class BainLuckMacAppDelegate: NSObject, NSApplicationDelegate {
    func applicationDidFinishLaunching(_ notification: Notification) {
        if let iconURL = Bundle.main.url(forResource: "AppIcon", withExtension: "icns"),
           let icon = NSImage(contentsOf: iconURL) {
            NSApplication.shared.applicationIconImage = icon
        }
    }

    func application(
        _ application: NSApplication,
        didRegisterForRemoteNotificationsWithDeviceToken deviceToken: Data
    ) {
        NotificationManager.shared.didRegisterForRemoteNotifications(deviceToken: deviceToken)
    }

    func application(
        _ application: NSApplication,
        didFailToRegisterForRemoteNotificationsWithError error: Error
    ) {
        NotificationManager.shared.didFailToRegisterForRemoteNotifications(error: error)
    }
}
#endif
