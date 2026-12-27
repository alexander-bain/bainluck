import AuthenticationServices
import Combine
import GoogleSignIn
import Network
import os
import SwiftUI
#if canImport(UIKit)
import UIKit
#elseif canImport(AppKit)
import AppKit
#endif

private let logger = Logger(subsystem: "com.bainluck", category: "auth")

// Single source of truth shared with `APIClient.hasRestorableSessionCredential()`
// so the returning-user credential check and the token load can never drift apart
// (L2-212 Item 1 / C76).
private let keychainTokenKey = APIClient.sessionTokenKeychainKey
private let keychainAppleUserIdKey = "com.bainluck.appleUserId"

/// Owns the app's authenticated session state and exchanges provider
/// credentials for Bain Luck backend session tokens stored in Keychain.
@MainActor
final class AuthManager: ObservableObject {
    /// The signed-in Bain Luck profile, or nil when the app is anonymous.
    /// On every change (login, logout, account switch, restore) the Discover
    /// feed-cache identity is updated so last-good content is partitioned per
    /// account and never crosses a logout/switch boundary (#1465).
    @Published var user: AuthUser? {
        didSet {
            GroupingMachineryGate12288.setActiveUser(user)
            #if os(iOS) && canImport(ActivityKit)
            let sessionBearer = KeychainHelper.load(key: keychainTokenKey)
                .flatMap { String(data: $0, encoding: .utf8) }
            GameActivityRegistrationCoordinator.shared.setSession(
                owner: user?.id,
                bearer: sessionBearer)
            Task {
                await LiveActivityPushStartCoordinator254A.shared.updateSession(
                    bearer: user != nil ? sessionBearer : nil
                )
            }
            #endif
            #if os(iOS)
            ShowdownLinkStore15350.syncSignedInDisplayName(user?.displayName)
            #endif
            let userId = user.map { String($0.id) }
            activeFeedUserId = userId
            Task { await APIClient.shared.setFeedCacheIdentity(userId: userId) }
        }
    }

    /// The identity the Discover feed cache should currently be bound to
    /// (`String(user.id)` when signed in, nil when anonymous). This is a SEPARATE
    /// signal from `user` because the returning-user cold path optimistically binds
    /// to the last-known persisted id BEFORE `restoreSession()` resolves — so on a
    /// failed restore the effective identity changes from `"<id>"` back to `nil`
    /// even though `user` was `nil` the whole time (an `onChange(of: user)` would
    /// miss it). `DiscoverView` observes this to rebind in-memory feed state and
    /// never leave one identity's cards presented under another (L2-206 Item 1).
    @Published private(set) var activeFeedUserId: String? = APIClient.persistedLastKnownUserId()
    /// True while launch-time Keychain restore or token validation is running.
    @Published var isLoading = true
    /// Last user-facing sign-in error for auth screens to present.
    @Published var error: String?
    /// True while an interactive Apple or Google sign-in attempt is in flight.
    @Published private(set) var isSigningIn = false
    /// Non-PII structured diagnostic for the most recent auth failure (#13516).
    @Published private(set) var lastAuthErrorDiagnostic: String?
    /// Server-verified access tier (`labeler`, `admin`, `owner`, `reader`, or `nil`) (#14562).
    @Published private(set) var accessLevel: String?

    enum AccessLevelRefreshTrigger {
        case signIn
        case launch
        case foreground
    }

    static let readerAccessCacheTTL: TimeInterval = 24 * 60 * 60
    private static let accessLevelDefaultsPrefix = "bainluck_access_level_v1_"
    private static let accessLevelCheckedAtDefaultsPrefix = "bainluck_access_level_at_v1_"

    private var checkedAccessThisLaunchUserId: Int?
    private var appleSignInCoordinator: AppleSignInCoordinator?

    static let googleFreshInstallPurgedDefaultsKey = "bainluck_gid_fresh_install_purged"
    static let googleSignInErrorDomain = GIDSignInError.errorDomain

    enum AuthFailureStage: String, Sendable {
        case networkCheck = "network_check"
        case googleConfig = "google_config"
        case presentingViewController = "presenting_vc"
        case googleSDK = "google_sdk"
        case appleSDK = "apple_sdk"
        case backendExchange = "backend_exchange"
        case sessionSave = "session_save"
    }

    struct GoogleSignInTokenPayload: Sendable {
        let accessToken: String
    }

    /// True when a backend session has been restored or established.
    var isAuthenticated: Bool { user != nil }

    /// Admin email addresses that unlock internal-only features in the app.
    /// Mirrors ``DEFAULT_ADMIN_EMAILS`` in ``backend/app/routes/admin_utils.py``.
    private static let adminEmails: Set<String> = [
        "alex.bain@gmail.com",
        "alex.bain@bainluck.com",
        "olivercbain@gmail.com",
        "daphnegardinerbain@gmail.com",
        "dexterhbain@gmail.com",
        "lisacbain@gmail.com",
    ]

    /// True when the signed-in user's email matches a known admin address
    /// or their server access tier is `admin` / `owner`.
    var isAdmin: Bool {
        if LabelerAccessLevel14562.isAdminLevel(accessLevel) {
            return true
        }
        guard let email = user?.email?.lowercased() else { return false }
        return Self.adminEmails.contains(email)
    }

    /// True ONLY when the authenticated user is listed as `labeler`, `admin`, or `owner` (#14562).
    var isListedLabeler: Bool {
        isAuthenticated && LabelerAccessLevel14562.isListedLabeler(accessLevel)
    }

    /// True ONLY for Alex's owner account (`#12288`).
    var isOwnerAccount: Bool {
        GroupingMachineryGate12288.isOwnerUser(user)
    }

    init(restoreOnInit: Bool = true) {
        #if DEBUG
        if LaunchRig.isMyStuffColdOpenDemo14107Active {
            LaunchRig.seedMyStuffColdOpenDemo14107IfAsked()
            self.activeFeedUserId = "14107"
            Task {
                try? await Task.sleep(for: .milliseconds(350))
                self.user = AuthUser(
                    id: 14107,
                    email: "reader@bainluck.com",
                    displayName: "Demo Reader",
                    photoUrl: nil,
                    onboardingCompleted: true,
                    createdAt: nil
                )
                self.isLoading = false
            }
            return
        }
        #endif
        guard restoreOnInit else {
            isLoading = false
            return
        }
        Task {
            await restoreSession()
        }
    }

    /// #13516 — Pre-configures `GIDSignIn.sharedInstance` at launch and purges
    /// any Keychain entry left over from an earlier install once `_keychainStore`
    /// is initialized. (`GIDSignIn.initWithKeychainStore:` v8.0.0 calls
    /// `removeAllKeychainEntries` before assigning `_keychainStore`, so its own
    /// fresh-install purge is a no-op against `nil`.) Never invokes App Check.
    static func prepareGoogleSignIn(
        defaults: UserDefaults = .standard,
        hasStoredSession: (() -> Bool)? = nil,
        clientIDProvider: (() -> String?)? = nil,
        configureClient: ((String) -> Void)? = nil,
        purgeGoogleKeychain: (() -> Void)? = nil
    ) {
        let resolveClientID = clientIDProvider ?? { Self.bundleGoogleClientID() }
        let applyConfig = configureClient ?? { GIDSignIn.sharedInstance.configuration = GIDConfiguration(clientID: $0) }
        let checkSession = hasStoredSession ?? { KeychainHelper.load(key: keychainTokenKey) != nil }
        let purgeKeychain = purgeGoogleKeychain ?? { GIDSignIn.sharedInstance.signOut() }

        if let clientID = resolveClientID() {
            applyConfig(clientID)
        }
        if !defaults.bool(forKey: googleFreshInstallPurgedDefaultsKey) {
            if !checkSession() {
                purgeKeychain()
            }
            defaults.set(true, forKey: googleFreshInstallPurgedDefaultsKey)
        }
    }

    // MARK: - Session Restore

    private func restoreSession() async {
        guard let tokenData = KeychainHelper.load(key: keychainTokenKey),
              String(data: tokenData, encoding: .utf8) != nil else {
            // No credential — a persisted last-known id must NOT keep the app
            // optimistically reading a signed-in cache namespace (L2-208 Item 1 /
            // C67 P2). If the credential store and the last-known-id store diverge
            // (id present, token gone), the returning-user cold path seeded
            // `activeFeedUserId = "<id>"` at line 42, so without this the app is
            // anonymous yet keeps reading `user:<id>` last-good with no transition
            // to tell Discover to clear it. Treat it as a resolved anonymous
            // identity: clear the optimistic seed so Discover rebinds before its
            // first cache read, and evict/clear the APIClient namespace + persisted id.
            clearOptimisticSignedInIdentity()
            isLoading = false
            return
        }

        // Wire token to APIClient before verifying
        await APIClient.shared.setAuthTokenProvider {
            KeychainHelper.load(key: keychainTokenKey).flatMap { String(data: $0, encoding: .utf8) }
        }

        do {
            let profile: AuthUser = try await APIClient.shared.fetchProfile()
            self.user = profile
            AnalyticsService.setUserId(String(profile.id))
            AnalyticsService.setUserProperty("logged_in", forName: "login_status")
            logger.info("Session restored for user \(profile.id)")
            await refreshAccessLevel(trigger: .launch)
        } catch let apiError as APIError {
            switch apiError {
            case .httpError(let statusCode, _) where statusCode == 401 || statusCode == 403:
                // Token is invalid/expired — try silent Google re-auth before giving up
                logger.warning("Session token rejected (\(statusCode)). Attempting silent Google restore.")
                // Resolution below owns the rejection boundary after silent restore.
            default:
                // Network error, timeout, decoding — keep token and stay signed out temporarily
                logger.warning("Session restore failed (transient): \(apiError.errorDescription ?? "unknown"). Keeping stored token.")
            }
            await Self.resolveSessionRestoreFailure(apiError,
                attemptSilentRestore: { await self.attemptSilentGoogleRestore() },
                clearCredentials: { self.clearStoredAuth() })
        } catch {
            // Non-API errors — keep token for retry on next launch
            logger.warning("Session restore failed (unknown): \(error). Keeping stored token.")
        }
        isLoading = false
    }

    // MARK: - Apple Sign-In

    /// Starts native Apple Sign-In and exchanges the Apple identity token with
    /// the backend for a Bain Luck session token.
    func signInWithApple() {
        guard !isSigningIn else { return }
        isSigningIn = true
        lastAuthErrorDiagnostic = nil
        Task {
            guard await checkNetworkAvailable() else {
                let diagnostic = "stage=\(AuthFailureStage.networkCheck.rawValue) unavailable"
                self.lastAuthErrorDiagnostic = diagnostic
                self.error = "No internet connection. Connect to Wi-Fi or cellular and try again."
                self.isSigningIn = false
                AnalyticsService.trackAuthSignInFailed(
                    method: "apple",
                    stage: AuthFailureStage.networkCheck.rawValue,
                    errorDomain: "NWPathMonitor",
                    errorCode: 0
                )
                logger.error("Apple sign-in failed: \(diagnostic, privacy: .public)")
                return
            }

            #if os(iOS)
            guard Self.findRootViewController() != nil else {
                let diagnostic = "stage=\(AuthFailureStage.presentingViewController.rawValue) nil_root_vc"
                self.lastAuthErrorDiagnostic = diagnostic
                self.error = "Cannot present sign-in. Please try again."
                self.isSigningIn = false
                AnalyticsService.trackAuthSignInFailed(
                    method: "apple",
                    stage: AuthFailureStage.presentingViewController.rawValue,
                    errorDomain: "presenting_vc",
                    errorCode: 0
                )
                logger.error("Apple sign-in failed: \(diagnostic, privacy: .public)")
                return
            }
            #endif

            let coordinator = AppleSignInCoordinator { [weak self] result in
                Task { @MainActor [weak self] in
                    guard let self else { return }
                    switch result {
                    case .success(let credential):
                        await self.handleAppleCredential(credential)
                        self.isSigningIn = false
                    case .failure(let error):
                        defer { self.isSigningIn = false }
                        if let authError = error as? ASAuthorizationError, authError.code == .canceled {
                            return
                        }
                        Self.handleAppleSDKFailureTelemetry(error)
                        let diagnostic = Self.describeErrorForLog(error, stage: .appleSDK)
                        self.lastAuthErrorDiagnostic = diagnostic
                        self.error = Self.userFacingAuthError(error)
                        logger.error("Apple sign-in failed: \(diagnostic, privacy: .public)")
                    }
                }
            }
            self.appleSignInCoordinator = coordinator
            coordinator.performRequest()
        }
    }

    // MARK: - Google Sign-In

    /// Starts Google Sign-In and exchanges the Google access token with the
    /// backend for a Bain Luck session token.
    func signInWithGoogle() {
        guard !isSigningIn else { return }
        Task {
            await handleGoogleSignIn()
        }
    }

    // MARK: - Delete Account

    /// Deletes the user's account on the backend, then clears all local state.
    ///
    /// The session identity is rotated, not merely signed out of. The server
    /// keeps three de-identified rows — a prediction challenge another person
    /// joined, a filed bug report, the search-quality log — and blanks the
    /// account id on each. They also carry a `session_id`, and this device's
    /// is persistent, so continuing to send it would keep those rows tied to
    /// this installation and to everything it did afterwards (#678,
    /// Guideline 5.1.1(v), CERT-2870). Ordered after the request so a failed
    /// deletion does not throw away an identity the account still uses.
    func deleteAccount(useApple: Bool = false, manualIfMissing: Bool = false) async throws {
        try await performDeleteAccount(
            useApple: useApple,
            manualIfMissing: manualIfMissing
        )
    }

    /// Testable core for account deletion: fetches a fresh Apple
    /// `authorization_code` when `useApple == true`, posts to the server, and
    /// rotates the local session identity and signs out when the server confirms
    /// `"deleted"` or `"deletion_pending"` (Call 286). Fails closed on every
    /// other response so transient/auth errors keep the session intact.
    internal func performDeleteAccount(
        useApple: Bool = false,
        manualIfMissing: Bool = false,
        requestAppleAuthorizationCode: (() async throws -> String?)? = nil,
        submitDeletion: ((_ authorizationCode: String?, _ manualIfMissing: Bool) async throws -> [String: String])? = nil,
        rotateSession: (() async -> Void)? = nil,
        clearDeviceGuessData: (() -> Void)? = nil,
        onSignedOut: (() -> Void)? = nil
    ) async throws {
        var code: String?
        if useApple {
            if let requestAppleAuthorizationCode {
                code = try await requestAppleAuthorizationCode()
            } else {
                let credential: ASAuthorizationAppleIDCredential = try await withCheckedThrowingContinuation { continuation in
                    let coordinator = AppleSignInCoordinator { [weak self] result in
                        self?.appleSignInCoordinator = nil
                        continuation.resume(with: result)
                    }
                    self.appleSignInCoordinator = coordinator
                    coordinator.performRequest()
                }
                code = credential.authorizationCode.flatMap { String(data: $0, encoding: .utf8) }
            }
            guard let code, !code.isEmpty else {
                throw APIError.httpError(statusCode: 409, body: "apple_authorization_required")
            }
        }

        let pendingError: Error?
        do {
            let response: [String: String]
            if let submitDeletion {
                response = try await submitDeletion(code, manualIfMissing)
            } else {
                response = try await APIClient.shared.deleteAccount(
                    authorizationCode: code,
                    manualIfMissing: manualIfMissing
                )
            }

            if response["status"] == "deleted" {
                pendingError = nil
            } else if response["status"] == "deletion_pending" {
                pendingError = APIError.httpError(statusCode: 503, body: "deletion_pending")
            } else {
                throw APIError.httpError(statusCode: 503, body: response["status"])
            }
        } catch {
            if case .pending = AccountDeletionFlow15370.classify(error: error) {
                pendingError = error
            } else {
                throw error
            }
        }

        if let rotateSession {
            await rotateSession()
        } else {
            await APIClient.shared.rotateSessionIdentity()
        }
        if let clearDeviceGuessData {
            clearDeviceGuessData()
        } else {
            DailyGameBoardReportController15010.shared.clearAllDeviceState()
            DailyGameDeviceStorageCleanup15642.clearAll()
        }
        if let onSignedOut {
            onSignedOut()
        } else {
            signOut()
        }
        if let pendingError {
            logger.info("Account deletion started (pending), session identity rotated, and signed out")
            throw pendingError
        }
        logger.info("Account deleted, session identity rotated, and signed out")
    }

    // MARK: - Sign Out

    /// Clears local session state, provider state, and analytics identity.
    func signOut() {
        let signedOutUserId = user?.id
        let signOutToken = KeychainHelper.load(key: keychainTokenKey)
            .flatMap { String(data: $0, encoding: .utf8) }
        NotificationManager.shared.detachAllTokensForSignOut(authToken: signOutToken)
        clearStoredAuth()
        clearCachedAccessLevel(for: signedOutUserId)
        GIDSignIn.sharedInstance.signOut()
        user = nil
        accessLevel = nil
        DailyLabelingStore14562.shared.reset()
        LabelerDailyReminder14562.shared.cancelAll()
        error = nil
        AnalyticsService.trackLogout()
        AnalyticsService.setUserId(nil)
        AnalyticsService.setUserProperty("anonymous", forName: "login_status")
        logger.info("User signed out")
    }

    // MARK: - Foreground Retry

    /// Call when app returns to foreground. If a stored token exists but user is nil
    /// (e.g., network failed on initial launch), retry session restore.
    func retrySessionIfNeeded() {
        retrySessionIfNeeded(
            hasStoredToken: { KeychainHelper.load(key: keychainTokenKey) != nil },
            startRestore: { await self.restoreSession() }
        )
    }

    @discardableResult
    func retrySessionIfNeeded(
        hasStoredToken: () -> Bool,
        startRestore: @escaping @MainActor () async -> Void
    ) -> Bool {
        guard !isAuthenticated, !isSigningIn, hasStoredToken() else { return false }
        Task {
            await startRestore()
        }
        return true
    }

    // MARK: - Refresh Profile

    /// Reloads the current backend profile without changing stored credentials.
    func refreshProfile() async {
        guard isAuthenticated else { return }
        do {
            let profile: AuthUser = try await APIClient.shared.fetchProfile()
            self.user = profile
        } catch {
            logger.error("Profile refresh failed: \(error)")
        }
        await refreshAccessLevel(trigger: .launch)
    }

    /// Queries `/api/admin/access-levels/me` to confirm whether this account is a listed labeler (#14562).
    /// Unlisted reader accounts receive HTTP 403, are cached locally as `"reader"` for 24h,
    /// and are not re-queried on subsequent foreground transitions during the launch.
    func refreshAccessLevel(
        trigger: AccessLevelRefreshTrigger = .launch,
        fetchAccess: (() async throws -> AccessLevelMeResponse14562)? = nil,
        badgeStore: DailyLabelingStore14562? = nil,
        reminderStore: LabelerDailyReminder14562? = nil,
        defaults: UserDefaults = .standard,
        now: Date = Date()
    ) async {
        let store = badgeStore ?? DailyLabelingStore14562.shared
        let reminder = reminderStore ?? LabelerDailyReminder14562.shared
        guard isAuthenticated, let userId = user?.id else {
            accessLevel = nil
            checkedAccessThisLaunchUserId = nil
            store.reset()
            reminder.cancelAll()
            return
        }

        let levelKey = "\(Self.accessLevelDefaultsPrefix)\(userId)"
        let checkedAtKey = "\(Self.accessLevelCheckedAtDefaultsPrefix)\(userId)"
        let cachedLevel = defaults.string(forKey: levelKey)
        let cachedAt = defaults.object(forKey: checkedAtKey) as? Double

        if accessLevel == nil, let cachedLevel {
            accessLevel = cachedLevel
        }

        if trigger != .signIn {
            if cachedLevel == "reader", let cachedAt,
               now.timeIntervalSince1970 - cachedAt < Self.readerAccessCacheTTL {
                accessLevel = "reader"
                checkedAccessThisLaunchUserId = userId
                store.reset()
                reminder.cancelAll()
                return
            }
            if trigger == .foreground, !isListedLabeler, checkedAccessThisLaunchUserId == userId {
                store.reset()
                if accessLevel != nil {
                    reminder.cancelAll()
                }
                return
            }
        }

        checkedAccessThisLaunchUserId = userId
        let fetcher = fetchAccess ?? { try await APIClient.shared.fetchMyAccessLevel14562() }
        do {
            let response = try await fetcher()
            let resolved = response.authorized ? response.accessLevel : "reader"
            accessLevel = resolved
            defaults.set(resolved, forKey: levelKey)
            defaults.set(now.timeIntervalSince1970, forKey: checkedAtKey)
        } catch let apiError as APIError {
            if case .httpError(let statusCode, _) = apiError, statusCode == 401 || statusCode == 403 {
                accessLevel = "reader"
                defaults.set("reader", forKey: levelKey)
                defaults.set(now.timeIntervalSince1970, forKey: checkedAtKey)
            }
        } catch {
            // Preserve prior access tier (and never cancel while level stays nil/unknown).
        }
        await store.refreshIfListedLabeler(isListedLabeler)
        if isListedLabeler {
            await reminder.sync(
                userId: userId,
                isListedLabeler: true,
                remainingCount: store.remainingDailyCount,
                now: now
            )
        } else if accessLevel != nil {
            // Cancel only when explicitly known to be reader/unlisted, never when level is unknown.
            reminder.cancelAll()
        }
    }

    func clearCachedAccessLevel(for userId: Int?, defaults: UserDefaults = .standard) {
        checkedAccessThisLaunchUserId = nil
        guard let userId else { return }
        defaults.removeObject(forKey: "\(Self.accessLevelDefaultsPrefix)\(userId)")
        defaults.removeObject(forKey: "\(Self.accessLevelCheckedAtDefaultsPrefix)\(userId)")
    }

    #if DEBUG
    func setAccessLevelForTest14562(_ level: String?) {
        accessLevel = level
    }

    func setAuthenticatedUserForTest14562(_ testUser: AuthUser?, accessLevel: String?) {
        self.user = testUser
        self.accessLevel = accessLevel
    }
    #endif

    // MARK: - Credential State Check

    /// Checks whether the stored Apple credential was revoked and signs out only if
    /// the stored Apple user id still matches the account that was queried.
    func checkCredentialState() {
        checkCredentialState(
            readAppleUserId: {
                KeychainHelper.load(key: keychainAppleUserIdKey)
                    .flatMap { String(data: $0, encoding: .utf8) }
            },
            fetchCredentialState: { userId, completion in
                ASAuthorizationAppleIDProvider().getCredentialState(forUserID: userId) { state, _ in
                    completion(state)
                }
            }
        )
    }

    func checkCredentialState(
        readAppleUserId: @escaping @MainActor () -> String?,
        fetchCredentialState: (String, @escaping @Sendable (ASAuthorizationAppleIDProvider.CredentialState) -> Void) -> Void
    ) {
        guard let appleUserId = readAppleUserId(), !appleUserId.isEmpty else {
            return
        }

        fetchCredentialState(appleUserId) { state in
            guard state == .revoked else { return }
            Task { @MainActor [weak self] in
                guard let self, readAppleUserId() == appleUserId else { return }
                self.signOut()
                logger.info("Apple credential revoked — signed out")
            }
        }
    }

    // MARK: - Private Helpers

    /// Try to silently restore Google Sign-In and re-exchange for a fresh session token.
    /// Returns true if successful (user is now authenticated).
    private func attemptSilentGoogleRestore() async -> Bool {
        do {
            let result = try await GIDSignIn.sharedInstance.restorePreviousSignIn()
            let accessToken = result.accessToken.tokenString

            let response = try await APIClient.shared.signInWithGoogle(accessToken: accessToken)

            guard let tokenData = response.idToken.data(using: .utf8) else {
                return false
            }
            _ = KeychainHelper.save(key: keychainTokenKey, data: tokenData)

            await APIClient.shared.setAuthTokenProvider {
                KeychainHelper.load(key: keychainTokenKey).flatMap { String(data: $0, encoding: .utf8) }
            }

            self.user = response.user
            self.error = nil
            AnalyticsService.setUserId(String(response.user.id))
            AnalyticsService.setUserProperty("logged_in", forName: "login_status")
            logger.info("Silent Google restore successful: user \(response.user.id)")
            await refreshAccessLevel(trigger: .launch)
            return true
        } catch {
            logger.info("Silent Google restore failed: \(error)")
            return false
        }
    }

    private func checkNetworkAvailable() async -> Bool {
        let resumed = OSAllocatedUnfairLock(initialState: false)
        return await withCheckedContinuation { continuation in
            let monitor = NWPathMonitor()
            let queue = DispatchQueue(label: "com.bainluck.auth-network-check")
            monitor.pathUpdateHandler = { path in
                let shouldResume = resumed.withLock { alreadyResumed -> Bool in
                    guard !alreadyResumed else { return false }
                    alreadyResumed = true
                    return true
                }
                monitor.cancel()
                if shouldResume {
                    continuation.resume(returning: path.status == .satisfied)
                }
            }
            monitor.start(queue: queue)
        }
    }

    /// Clear an optimistically-seeded signed-in identity when a launch finds NO
    /// credential (L2-208 Item 1 / C67 P2). Unlike `clearStoredAuth()` this does
    /// not delete a (non-existent) session token — it only undoes the cold-launch
    /// optimism: publishing `activeFeedUserId = nil` fires `DiscoverView`'s rebind
    /// (clearing any in-memory cards seeded from the stale namespace), and
    /// `setFeedCacheIdentity(nil)` evicts the signed-in disk namespace and clears
    /// the persisted last-known id so the next launch starts clean. A no-op when
    /// there was no optimistic identity to clear (genuine anonymous launch).
    private func clearOptimisticSignedInIdentity() {
        #if os(iOS)
        ShowdownLinkStore15350.syncSignedInDisplayName(nil)
        #endif
        guard activeFeedUserId != nil else { return }
        activeFeedUserId = nil
        Task { await APIClient.shared.setFeedCacheIdentity(userId: nil) }
    }

    /// Rejected auth clears only after silent restore also fails. Transient errors
    /// retain credentials and activities, allowing a real foreground retry.
    static func resolveSessionRestoreFailure(_ error: APIError,
        attemptSilentRestore: () async -> Bool, clearCredentials: () -> Void) async {
        guard case .httpError(let statusCode, _) = error,
              statusCode == 401 || statusCode == 403 else { return }
        guard !(await attemptSilentRestore()) else { return }
        clearCredentials()
    }

    private func clearStoredAuth() {
        #if os(iOS)
        ShowdownLinkStore15350.syncSignedInDisplayName(nil)
        #endif
        #if os(iOS) && canImport(ActivityKit)
        // This also covers rejected cold restore, where user was never published.
        GameActivityRegistrationCoordinator.shared.invalidateSession()
        Task { await LiveActivityPushStartCoordinator254A.shared.updateSession(bearer: nil) }
        #endif
        KeychainHelper.delete(key: keychainTokenKey)
        KeychainHelper.delete(key: keychainAppleUserIdKey)
        // Rebind the feed identity to anonymous (L2-206 Item 1): a failed restore
        // must not leave the optimistically-seeded signed-in cache — on disk OR
        // in memory — presented as current. Publishing `activeFeedUserId = nil`
        // fires `DiscoverView`'s rebind (clearing in-memory cards) even though
        // `user` was nil throughout; `setFeedCacheIdentity(nil)` evicts the
        // signed-in disk namespace and clears the persisted last-known id.
        activeFeedUserId = nil
        Task {
            await APIClient.shared.setAuthTokenProvider(nil)
            await APIClient.shared.setFeedCacheIdentity(userId: nil)
        }
    }

    private func handleAppleCredential(_ credential: ASAuthorizationAppleIDCredential) async {
        guard let identityTokenData = credential.identityToken,
              let identityToken = String(data: identityTokenData, encoding: .utf8) else {
            error = "Apple Sign-In failed: no identity token"
            AnalyticsService.trackAuthSignInFailed(
                method: "apple",
                stage: AuthFailureStage.appleSDK.rawValue,
                errorDomain: "apple_credential",
                errorCode: 0
            )
            logger.error("No identity token in Apple credential")
            return
        }

        let firstName = credential.fullName?.givenName
        let lastName = credential.fullName?.familyName

        let authorizationCode = credential.authorizationCode.flatMap { String(data: $0, encoding: .utf8) }

        if let userIdData = credential.user.data(using: .utf8) {
            _ = KeychainHelper.save(key: keychainAppleUserIdKey, data: userIdData)
        }

        do {
            let response = try await APIClient.shared.signInWithApple(
                idToken: identityToken,
                firstName: firstName,
                lastName: lastName,
                authorizationCode: authorizationCode
            )

            guard let tokenData = response.idToken.data(using: .utf8) else {
                error = "Failed to encode session token"
                AnalyticsService.trackAuthSignInFailed(
                    method: "apple",
                    stage: AuthFailureStage.sessionSave.rawValue,
                    errorDomain: "session_encode",
                    errorCode: 0
                )
                return
            }
            _ = KeychainHelper.save(key: keychainTokenKey, data: tokenData)

            await APIClient.shared.setAuthTokenProvider {
                KeychainHelper.load(key: keychainTokenKey).flatMap { String(data: $0, encoding: .utf8) }
            }

            self.user = response.user
            self.error = nil
            self.lastAuthErrorDiagnostic = nil
            AnalyticsService.trackLogin(method: "apple")
            AnonymousFunnelCounts608A.shared.recordAccountChoice(accepted: true)
            AnalyticsService.setUserId(String(response.user.id))
            AnalyticsService.setUserProperty("logged_in", forName: "login_status")
            logger.info("Apple sign-in successful: user \(response.user.id)")
            await refreshAccessLevel(trigger: .signIn)
        } catch {
            let metrics = Self.extractAuthFailureMetrics(from: error)
            AnalyticsService.trackAuthSignInFailed(
                method: "apple",
                stage: AuthFailureStage.backendExchange.rawValue,
                errorDomain: metrics.domain,
                errorCode: metrics.code,
                underlyingDomain: metrics.underlyingDomain,
                underlyingCode: metrics.underlyingCode
            )
            let diagnostic = Self.describeErrorForLog(error, stage: .backendExchange)
            self.lastAuthErrorDiagnostic = diagnostic
            self.error = Self.userFacingAuthError(error)
            logger.error("Apple sign-in failed: \(diagnostic, privacy: .public)")
        }
    }

    private func handleGoogleSignIn() async {
        await performGoogleSignInFlow(
            checkNetwork: { await self.checkNetworkAvailable() },
            clientIDProvider: { Self.bundleGoogleClientID() },
            configureClient: { clientID in
                GIDSignIn.sharedInstance.configuration = GIDConfiguration(clientID: clientID)
            },
            presentGoogleSignIn: {
                #if os(iOS)
                guard let rootViewController = Self.findRootViewController() else {
                    return nil
                }
                let result = try await GIDSignIn.sharedInstance.signIn(withPresenting: rootViewController)
                return GoogleSignInTokenPayload(accessToken: result.user.accessToken.tokenString)
                #elseif os(macOS)
                guard let window = NSApplication.shared.keyWindow else {
                    return nil
                }
                let result = try await GIDSignIn.sharedInstance.signIn(withPresenting: window)
                return GoogleSignInTokenPayload(accessToken: result.user.accessToken.tokenString)
                #endif
            },
            exchangeToken: { accessToken in
                try await APIClient.shared.signInWithGoogle(accessToken: accessToken)
            },
            saveSessionToken: { data in
                KeychainHelper.save(key: keychainTokenKey, data: data)
            },
            bindAuthTokenProvider: {
                await APIClient.shared.setAuthTokenProvider {
                    KeychainHelper.load(key: keychainTokenKey).flatMap { String(data: $0, encoding: .utf8) }
                }
            },
            onSuccessAnalytics: { userId in
                AnalyticsService.trackLogin(method: "google")
                AnonymousFunnelCounts608A.shared.recordAccountChoice(accepted: true)
                AnalyticsService.setUserId(String(userId))
                AnalyticsService.setUserProperty("logged_in", forName: "login_status")
            }
        )
    }

    /// Testable end-to-end Google Sign-In state machine (#13516).
    /// `presentGoogleSignIn` returns `nil` only when no presenting window/VC exists.
    func performGoogleSignInFlow(
        checkNetwork: () async -> Bool,
        clientIDProvider: () -> String?,
        configureClient: (String) -> Void,
        presentGoogleSignIn: () async throws -> GoogleSignInTokenPayload?,
        exchangeToken: (String) async throws -> AppleAuthResponse,
        saveSessionToken: (Data) -> Bool,
        bindAuthTokenProvider: () async -> Void,
        sleepNanoseconds: (UInt64) async -> Void = { ns in try? await Task.sleep(nanoseconds: ns) },
        onSuccessAnalytics: (Int) -> Void
    ) async {
        guard !isSigningIn else { return }
        isSigningIn = true
        defer { isSigningIn = false }

        lastAuthErrorDiagnostic = nil

        guard await checkNetwork() else {
            let diagnostic = "stage=\(AuthFailureStage.networkCheck.rawValue) unavailable"
            lastAuthErrorDiagnostic = diagnostic
            error = "No internet connection. Connect to Wi-Fi or cellular and try again."
            AnalyticsService.trackAuthSignInFailed(
                method: "google",
                stage: AuthFailureStage.networkCheck.rawValue,
                errorDomain: "NWPathMonitor",
                errorCode: 0
            )
            logger.error("Google sign-in failed: \(diagnostic, privacy: .public)")
            return
        }

        guard let clientID = clientIDProvider() else {
            let diagnostic = "stage=\(AuthFailureStage.googleConfig.rawValue) missing_client_id"
            lastAuthErrorDiagnostic = diagnostic
            error = "Google Sign-In not configured"
            AnalyticsService.trackAuthSignInFailed(
                method: "google",
                stage: AuthFailureStage.googleConfig.rawValue,
                errorDomain: "google_config",
                errorCode: 0
            )
            logger.error("Google sign-in failed: \(diagnostic, privacy: .public)")
            return
        }

        configureClient(clientID)

        let payload: GoogleSignInTokenPayload
        do {
            guard let presentedPayload = try await presentGoogleSignIn() else {
                let diagnostic = "stage=\(AuthFailureStage.presentingViewController.rawValue) nil_presenter"
                lastAuthErrorDiagnostic = diagnostic
                error = "Cannot present sign-in"
                AnalyticsService.trackAuthSignInFailed(
                    method: "google",
                    stage: AuthFailureStage.presentingViewController.rawValue,
                    errorDomain: "presenting_vc",
                    errorCode: 0
                )
                logger.error("Google sign-in failed: \(diagnostic, privacy: .public)")
                return
            }
            payload = presentedPayload
        } catch {
            if Self.isGoogleSignInCanceled(error) {
                return
            }
            let metrics = Self.extractAuthFailureMetrics(from: error)
            AnalyticsService.trackAuthSignInFailed(
                method: "google",
                stage: AuthFailureStage.googleSDK.rawValue,
                errorDomain: metrics.domain,
                errorCode: metrics.code,
                underlyingDomain: metrics.underlyingDomain,
                underlyingCode: metrics.underlyingCode
            )
            let diagnostic = Self.describeErrorForLog(error, stage: .googleSDK)
            lastAuthErrorDiagnostic = diagnostic
            self.error = Self.userFacingAuthError(error)
            logger.error("Google sign-in failed: \(diagnostic, privacy: .public)")
            return
        }

        let response: AppleAuthResponse
        do {
            response = try await Self.exchangeWithTransientRetry(sleepNanoseconds: sleepNanoseconds) {
                try await exchangeToken(payload.accessToken)
            }
        } catch {
            let metrics = Self.extractAuthFailureMetrics(from: error)
            AnalyticsService.trackAuthSignInFailed(
                method: "google",
                stage: AuthFailureStage.backendExchange.rawValue,
                errorDomain: metrics.domain,
                errorCode: metrics.code,
                underlyingDomain: metrics.underlyingDomain,
                underlyingCode: metrics.underlyingCode
            )
            let diagnostic = Self.describeErrorForLog(error, stage: .backendExchange)
            lastAuthErrorDiagnostic = diagnostic
            self.error = Self.userFacingAuthError(error)
            logger.error("Google sign-in failed: \(diagnostic, privacy: .public)")
            return
        }

        guard let tokenData = response.idToken.data(using: .utf8), saveSessionToken(tokenData) else {
            let diagnostic = "stage=\(AuthFailureStage.sessionSave.rawValue) keychain_save_failed"
            lastAuthErrorDiagnostic = diagnostic
            error = "Sign-in failed. Please try again."
            AnalyticsService.trackAuthSignInFailed(
                method: "google",
                stage: AuthFailureStage.sessionSave.rawValue,
                errorDomain: "keychain_save",
                errorCode: 0
            )
            logger.error("Google sign-in failed: \(diagnostic, privacy: .public)")
            return
        }

        await bindAuthTokenProvider()

        self.user = response.user
        self.error = nil
        self.lastAuthErrorDiagnostic = nil
        onSuccessAnalytics(response.user.id)
        logger.info("Google sign-in successful: user \(response.user.id)")
        await refreshAccessLevel(trigger: .signIn)
    }

    private static func exchangeWithTransientRetry(
        sleepNanoseconds: (UInt64) async -> Void,
        operation: () async throws -> AppleAuthResponse
    ) async throws -> AppleAuthResponse {
        do {
            return try await operation()
        } catch let apiError as APIError {
            guard case .networkError = apiError else { throw apiError }
            await sleepNanoseconds(300_000_000)
            return try await operation()
        }
    }

    static func bundleGoogleClientID() -> String? {
        guard let path = Bundle.main.path(forResource: "GoogleService-Info", ofType: "plist"),
              let dict = NSDictionary(contentsOfFile: path),
              let clientID = dict["CLIENT_ID"] as? String else {
            return nil
        }
        return clientID
    }

    // MARK: - Shared Helpers

    #if os(iOS)
    /// Returns the foreground scene's active topmost view controller for native
    /// auth UI presentation, walking presented sheets and preferring the key window.
    @MainActor
    static func findRootViewController() -> UIViewController? {
        let scene = UIApplication.shared.connectedScenes
            .compactMap { $0 as? UIWindowScene }
            .first(where: { $0.activationState == .foregroundActive })
            ?? UIApplication.shared.connectedScenes
                .compactMap { $0 as? UIWindowScene }
                .first
        var top = scene?.windows.first(where: { $0.isKeyWindow })?.rootViewController
            ?? scene?.windows.first?.rootViewController
        while let presented = top?.presentedViewController {
            top = presented
        }
        return top
    }
    #endif

    static func isGoogleSignInCanceled(_ error: Error) -> Bool {
        if let gidError = error as? GIDSignInError {
            return gidError.code == .canceled
        }
        let nsError = error as NSError
        return nsError.domain == googleSignInErrorDomain && nsError.code == GIDSignInError.canceled.rawValue
    }

    static func extractAuthFailureMetrics(
        from error: Error
    ) -> (domain: String, code: Int, underlyingDomain: String?, underlyingCode: Int?) {
        if let apiError = error as? APIError {
            switch apiError {
            case .networkError(let underlying):
                let ns = underlying as NSError
                return ("apiError.networkError", ns.code, ns.domain, ns.code)
            case .httpError(let statusCode, _):
                return ("apiError.httpError", statusCode, nil, nil)
            case .decodingError(let underlying):
                let ns = underlying as NSError
                return ("apiError.decodingError", ns.code, ns.domain, ns.code)
            case .invalidURL:
                return ("apiError.invalidURL", 0, nil, nil)
            }
        }
        let nsError = error as NSError
        let underlying = nsError.userInfo[NSUnderlyingErrorKey] as? NSError
        return (nsError.domain, nsError.code, underlying?.domain, underlying?.code)
    }

    static func handleAppleSDKFailureTelemetry(_ error: Error) {
        if let authError = error as? ASAuthorizationError, authError.code == .canceled {
            return
        }
        let metrics = extractAuthFailureMetrics(from: error)
        AnalyticsService.trackAuthSignInFailed(
            method: "apple",
            stage: AuthFailureStage.appleSDK.rawValue,
            errorDomain: metrics.domain,
            errorCode: metrics.code,
            underlyingDomain: metrics.underlyingDomain,
            underlyingCode: metrics.underlyingCode
        )
    }

    /// Formats non-PII auth error details (stage, domain, code, and underlying chain)
    /// so release logs never collapse the reason into `<private>` (#13516).
    static func describeErrorForLog(_ error: Error, stage: AuthFailureStage) -> String {
        if let apiError = error as? APIError {
            switch apiError {
            case .networkError(let underlying):
                let ns = underlying as NSError
                return "stage=\(stage.rawValue) apiError=networkError domain=\(ns.domain) code=\(ns.code) desc=\(ns.localizedDescription)"
            case .httpError(let statusCode, _):
                return "stage=\(stage.rawValue) apiError=httpError code=\(statusCode)"
            case .decodingError(let underlying):
                let ns = underlying as NSError
                return "stage=\(stage.rawValue) apiError=decodingError domain=\(ns.domain) code=\(ns.code)"
            case .invalidURL:
                return "stage=\(stage.rawValue) apiError=invalidURL"
            }
        }
        let nsError = error as NSError
        var parts = [
            "stage=\(stage.rawValue)",
            "domain=\(nsError.domain)",
            "code=\(nsError.code)",
            "desc=\(nsError.localizedDescription)",
        ]
        if let underlying = nsError.userInfo[NSUnderlyingErrorKey] as? NSError {
            parts.append("underlying=\(underlying.domain)(\(underlying.code)): \(underlying.localizedDescription)")
        }
        return parts.joined(separator: " ")
    }

    /// Maps low-level auth and API failures to short messages safe for display.
    static func userFacingAuthError(_ error: Error) -> String {
        if let apiError = error as? APIError {
            switch apiError {
            case .networkError:
                return "Connection failed. Check your network and try again."
            case .httpError(let code, _) where code >= 500:
                return "Server error (\(code)). Please try again."
            case .httpError(let code, _):
                return "Sign-in rejected (\(code)). Please try again."
            case .decodingError:
                return "Unexpected server response. Please try again."
            case .invalidURL:
                return "Sign-in failed. Please try again."
            }
        }
        let nsError = error as NSError
        let urlError: NSError? = if nsError.domain == NSURLErrorDomain {
            nsError
        } else if let underlying = nsError.userInfo[NSUnderlyingErrorKey] as? NSError,
                  underlying.domain == NSURLErrorDomain {
            underlying
        } else {
            nil
        }
        if let urlError {
            switch urlError.code {
            case NSURLErrorNotConnectedToInternet, NSURLErrorNetworkConnectionLost:
                return "No internet connection. Connect to Wi-Fi or cellular and try again."
            case NSURLErrorTimedOut:
                return "Connection timed out. Check your network and try again."
            case NSURLErrorCannotFindHost, NSURLErrorCannotConnectToHost, NSURLErrorDNSLookupFailed:
                return "Cannot reach sign-in servers. Check your network and try again."
            default:
                return "Connection failed. Check your network and try again."
            }
        }

        return "Sign-in failed. Please try again."
    }
}

// MARK: - Apple Sign-In Coordinator

/// Bridges ASAuthorization delegate callbacks to a closure, avoiding NSObject
/// inheritance on AuthManager (which conflicts with @MainActor + ObservableObject).
private class AppleSignInCoordinator: NSObject, ASAuthorizationControllerDelegate, ASAuthorizationControllerPresentationContextProviding {
    private let completion: @Sendable (Result<ASAuthorizationAppleIDCredential, Error>) -> Void

    init(completion: @escaping @Sendable (Result<ASAuthorizationAppleIDCredential, Error>) -> Void) {
        self.completion = completion
    }

    func performRequest() {
        let provider = ASAuthorizationAppleIDProvider()
        let request = provider.createRequest()
        request.requestedScopes = [.email, .fullName]

        let controller = ASAuthorizationController(authorizationRequests: [request])
        controller.delegate = self
        controller.presentationContextProvider = self
        controller.performRequests()
    }

    func authorizationController(controller: ASAuthorizationController, didCompleteWithAuthorization authorization: ASAuthorization) {
        guard let credential = authorization.credential as? ASAuthorizationAppleIDCredential else {
            completion(.failure(ASAuthorizationError(.invalidResponse)))
            return
        }
        completion(.success(credential))
    }

    func authorizationController(controller: ASAuthorizationController, didCompleteWithError error: Error) {
        completion(.failure(error))
    }

    func presentationAnchor(for controller: ASAuthorizationController) -> ASPresentationAnchor {
        MainActor.assumeIsolated {
            #if os(iOS)
            let scene = UIApplication.shared.connectedScenes
                .compactMap { $0 as? UIWindowScene }
                .first(where: { $0.activationState == .foregroundActive })
                ?? UIApplication.shared.connectedScenes
                    .compactMap { $0 as? UIWindowScene }
                    .first
            return scene?.windows.first(where: { $0.isKeyWindow })
                ?? scene?.windows.first
                ?? ASPresentationAnchor()
            #elseif os(macOS)
            return NSApplication.shared.keyWindow ?? NSWindow()
            #endif
        }
    }
}
