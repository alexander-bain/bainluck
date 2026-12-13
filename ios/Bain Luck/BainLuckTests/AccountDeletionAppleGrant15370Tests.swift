import AuthenticationServices
import SwiftUI
import XCTest
@testable import Bain_Luck

#if os(iOS)
import UIKit
#endif

@MainActor
final class AccountDeletionAppleGrant15370Tests: XCTestCase {

    // MARK: - Ephemeral URLProtocol Stub

    private nonisolated final class StubAuthURLProtocol: URLProtocol, @unchecked Sendable {
        struct CannedResponse {
            let statusCode: Int
            let jsonObject: Any
        }

        struct CapturedRequest {
            let method: String
            let path: String
            let bodyJSON: [String: Any]?
        }

        private static let lock = NSLock()
        nonisolated(unsafe) private static var queue: [CannedResponse] = []
        nonisolated(unsafe) private static var captured: [CapturedRequest] = []

        static func reset(with responses: [CannedResponse]) {
            lock.lock()
            queue = responses
            captured = []
            lock.unlock()
        }

        static func recordedRequests() -> [CapturedRequest] {
            lock.lock()
            defer { lock.unlock() }
            return captured
        }

        override class func canInit(with request: URLRequest) -> Bool { true }
        override class func canonicalRequest(for request: URLRequest) -> URLRequest { request }

        override func startLoading() {
            let bodyData = Self.extractBody(from: request)
            let bodyJSON = bodyData.flatMap { try? JSONSerialization.jsonObject(with: $0) as? [String: Any] }
            let capturedReq = CapturedRequest(
                method: request.httpMethod ?? "",
                path: request.url?.path ?? "",
                bodyJSON: bodyJSON
            )

            Self.lock.lock()
            Self.captured.append(capturedReq)
            let next = Self.queue.isEmpty
                ? CannedResponse(statusCode: 500, jsonObject: ["detail": "unexpected_request"])
                : Self.queue.removeFirst()
            Self.lock.unlock()

            let data = (try? JSONSerialization.data(withJSONObject: next.jsonObject)) ?? Data()
            let response = HTTPURLResponse(
                url: request.url ?? URL(string: "https://api.bainluck.com")!,
                statusCode: next.statusCode,
                httpVersion: nil,
                headerFields: ["Content-Type": "application/json"]
            )!
            client?.urlProtocol(self, didReceive: response, cacheStoragePolicy: .notAllowed)
            client?.urlProtocol(self, didLoad: data)
            client?.urlProtocolDidFinishLoading(self)
        }

        override func stopLoading() {}

        private static func extractBody(from request: URLRequest) -> Data? {
            if let data = request.httpBody {
                return data
            }
            guard let stream = request.httpBodyStream else { return nil }
            stream.open()
            defer { stream.close() }
            var data = Data()
            let bufferSize = 1024
            let buffer = UnsafeMutablePointer<UInt8>.allocate(capacity: bufferSize)
            defer { buffer.deallocate() }
            while stream.hasBytesAvailable {
                let count = stream.read(buffer, maxLength: bufferSize)
                if count <= 0 { break }
                data.append(buffer, count: count)
            }
            return data
        }
    }

    private func makeStubClient() -> APIClient {
        let config = URLSessionConfiguration.ephemeral
        config.protocolClasses = [StubAuthURLProtocol.self]
        return APIClient(session: URLSession(configuration: config))
    }

    // MARK: - 1. Sign in with Apple sends authorization_code

    func testAppleSignInSendsAuthorizationCodeBesideIdentityToken() async throws {
        StubAuthURLProtocol.reset(with: [
            .init(
                statusCode: 200,
                jsonObject: [
                    "id_token": "session-jwt",
                    "uid": "apple-uid-1",
                    "expires_in": 28800,
                    "user": [
                        "id": 42,
                        "email": "jordan@example.com",
                        "display_name": "Jordan Rivera",
                        "onboarding_completed": true
                    ]
                ]
            )
        ])

        let client = makeStubClient()
        let response = try await client.signInWithApple(
            idToken: "apple-id-token-123",
            firstName: "Jordan",
            lastName: "Rivera",
            authorizationCode: "apple-auth-code-456"
        )

        XCTAssertEqual(response.user.id, 42)
        let requests = StubAuthURLProtocol.recordedRequests()
        XCTAssertEqual(requests.count, 1)
        XCTAssertEqual(requests[0].method, "POST")
        XCTAssertEqual(requests[0].path, "/api/auth/apple")
        XCTAssertEqual(requests[0].bodyJSON?["id_token"] as? String, "apple-id-token-123")
        XCTAssertEqual(requests[0].bodyJSON?["authorization_code"] as? String, "apple-auth-code-456")
        XCTAssertEqual(requests[0].bodyJSON?["first_name"] as? String, "Jordan")
        XCTAssertEqual(requests[0].bodyJSON?["last_name"] as? String, "Rivera")
    }

    // MARK: - 2. POST /api/auth/me/deletion contract & legacy server compatibility

    func testDeleteAccountPostsExpectedPayloadAndFallsBackOnlyOnMissingRoute() async throws {
        StubAuthURLProtocol.reset(with: [
            .init(statusCode: 200, jsonObject: ["status": "deleted"])
        ])

        let client = makeStubClient()
        let ok = try await client.deleteAccount(authorizationCode: "code-789", manualIfMissing: false)
        XCTAssertEqual(ok["status"], "deleted")

        var requests = StubAuthURLProtocol.recordedRequests()
        XCTAssertEqual(requests.count, 1)
        XCTAssertEqual(requests[0].method, "POST")
        XCTAssertEqual(requests[0].path, "/api/auth/me/deletion")
        XCTAssertEqual(requests[0].bodyJSON?["authorization_code"] as? String, "code-789")
        XCTAssertEqual(requests[0].bodyJSON?["manual_if_missing"] as? Bool, false)

        // Legacy server rollout compatibility: 404/405 falls back to DELETE /api/auth/me.
        StubAuthURLProtocol.reset(with: [
            .init(statusCode: 404, jsonObject: ["detail": "Not Found"]),
            .init(statusCode: 200, jsonObject: ["status": "deleted"])
        ])
        let legacyOK = try await client.deleteAccount()
        XCTAssertEqual(legacyOK["status"], "deleted")
        requests = StubAuthURLProtocol.recordedRequests()
        XCTAssertEqual(requests.map(\.method), ["POST", "DELETE"])
        XCTAssertEqual(requests.map(\.path), ["/api/auth/me/deletion", "/api/auth/me"])

        // Contract errors (409 / 403 / 503) never fall back to legacy DELETE /api/auth/me.
        StubAuthURLProtocol.reset(with: [
            .init(statusCode: 409, jsonObject: ["detail": "apple_authorization_required"])
        ])
        do {
            _ = try await client.deleteAccount()
            XCTFail("Expected 409 error")
        } catch APIError.httpError(let code, _) {
            XCTAssertEqual(code, 409)
        }
        XCTAssertEqual(StubAuthURLProtocol.recordedRequests().count, 1)
    }

    // MARK: - 3. All four server answers in contract + coordinator state machine

    func testDeleteConfirmationCopyOmitsAllYourDataPerCall287() {
        let copy = AccountDeletionCopy15370.deleteConfirmMessage
        XCTAssertEqual(
            copy,
            "This will permanently delete your account, including your predictions, favorites, and preferences. This action cannot be undone."
        )
        XCTAssertFalse(copy.localizedCaseInsensitiveContains("all your data"))
    }

    func testServerAnswerPlainDeletedAndManualWithoutAppleSteps() async {
        // Plain "deleted" -> completed without Settings instructions
        let coordinator = AccountDeletionCoordinator15370()
        coordinator.startDeletion { _, _ in }
        try? await Task.sleep(nanoseconds: 50_000_000)

        XCTAssertTrue(coordinator.isDeleted)
        XCTAssertEqual(coordinator.activeNotice, .completed(manualAppleSteps: false))
        XCTAssertEqual(coordinator.activeNotice?.message, AccountDeletionCopy15370.completedMessage)

        // Manual without Apple -> completed with iPhone Settings steps
        let manualCoordinator = AccountDeletionCoordinator15370()
        manualCoordinator.startDeletion(manualIfMissing: true) { _, manual in
            XCTAssertTrue(manual)
        }
        try? await Task.sleep(nanoseconds: 50_000_000)

        XCTAssertTrue(manualCoordinator.isDeleted)
        XCTAssertEqual(manualCoordinator.activeNotice, .completed(manualAppleSteps: true))
        let msg = manualCoordinator.activeNotice?.message ?? ""
        XCTAssertTrue(msg.contains("Settings"))
        XCTAssertTrue(msg.contains("Sign in with Apple"))
        XCTAssertTrue(msg.contains("Bain Luck"))
        XCTAssertTrue(msg.contains("Stop Using Apple ID"))
    }

    func testServerAnswerAppleAuthorizationRequiredAndCancelDoNotCompleteDeletion() async {
        let coordinator = AccountDeletionCoordinator15370()
        coordinator.startDeletion { _, _ in
            throw APIError.httpError(statusCode: 409, body: #"{"detail":"apple_authorization_required"}"#)
        }
        try? await Task.sleep(nanoseconds: 50_000_000)

        XCTAssertFalse(coordinator.isDeleted)
        XCTAssertTrue(coordinator.showAppleDeletionOptions)
        XCTAssertNil(coordinator.activeNotice)

        // Canceling the second Apple prompt returns cleanly to the two choices.
        let canceledOutcome = AccountDeletionFlow15370.classify(error: ASAuthorizationError(.canceled))
        XCTAssertEqual(canceledOutcome, .appleAuthorizationRequired)
    }

    func testServerAnswerDeletionPendingSaysStartedAndWillFinishByItself() async {
        let coordinator = AccountDeletionCoordinator15370()
        coordinator.startDeletion { _, _ in
            throw APIError.httpError(statusCode: 503, body: #"{"detail":"deletion_pending"}"#)
        }
        try? await Task.sleep(nanoseconds: 50_000_000)

        XCTAssertFalse(coordinator.isDeleted)
        XCTAssertEqual(coordinator.activeNotice, .deletionPending)
        XCTAssertEqual(coordinator.activeNotice?.title, "Deletion Started")
        XCTAssertEqual(
            coordinator.activeNotice?.message,
            "Your account deletion has started and will finish by itself."
        )
    }

    func testServerAnswerAppleUnreachableOffersRetryAndPreservesAttempt() async {
        let coordinator = AccountDeletionCoordinator15370()
        coordinator.startDeletion(useApple: true, manualIfMissing: false) { _, _ in
            throw APIError.httpError(statusCode: 503, body: #"{"detail":"Apple is unavailable. Try again."}"#)
        }
        try? await Task.sleep(nanoseconds: 50_000_000)

        XCTAssertFalse(coordinator.isDeleted)
        XCTAssertEqual(coordinator.activeNotice, .appleUnavailable)
        XCTAssertEqual(coordinator.activeNotice?.title, "Apple Unavailable")
        XCTAssertEqual(coordinator.lastAttempt.useApple, true)
        XCTAssertEqual(coordinator.lastAttempt.manualIfMissing, false)
        XCTAssertEqual(
            coordinator.activeNotice?.message,
            "Apple could not be reached. Your account has not been deleted."
        )
    }

    // MARK: - 4. Failed step is never shown as done or signed out

    func testServerAnswerDeletionPendingRotatesSessionIdentityAndSignsOutWithoutShowingDeleted() async {
        let authManager = AuthManager()
        let pendingResponses: [() async throws -> [String: String]] = [
            { throw APIError.httpError(statusCode: 503, body: #"{"detail":"deletion_pending"}"#) },
            { ["status": "deletion_pending"] },
        ]

        for attempt in pendingResponses {
            var rotated = false
            var signedOut = false
            let coordinator = AccountDeletionCoordinator15370()
            coordinator.startDeletion { useApple, manualIfMissing in
                try await authManager.performDeleteAccount(
                    useApple: useApple,
                    manualIfMissing: manualIfMissing,
                    submitDeletion: { _, _ in try await attempt() },
                    rotateSession: { rotated = true },
                    onSignedOut: { signedOut = true }
                )
            }
            try? await Task.sleep(nanoseconds: 50_000_000)

            XCTAssertTrue(rotated, "deletion_pending must replace the install session identity")
            XCTAssertTrue(signedOut, "deletion_pending must sign the person out")
            XCTAssertFalse(coordinator.isDeleted)
            XCTAssertEqual(coordinator.activeNotice, .deletionPending)
            XCTAssertEqual(coordinator.activeNotice?.title, "Deletion Started")
            XCTAssertEqual(
                coordinator.activeNotice?.message,
                "Your account deletion has started and will finish by itself."
            )
        }
    }

    func testFailedOrNonDeletedStepNeverRotatesSessionSignsOutOrReportsDeleted() async {
        let authManager = AuthManager()
        let failures: [() async throws -> [String: String]] = [
            { ["status": "pending"] },
            { throw APIError.httpError(statusCode: 409, body: #"{"detail":"apple_authorization_required"}"#) },
            { throw APIError.httpError(statusCode: 403, body: #"{"detail":"Apple account does not match"}"#) },
            { throw APIError.httpError(statusCode: 503, body: #"{"detail":"Apple is unavailable. Try again."}"#) },
            { throw APIError.httpError(statusCode: 500, body: "Internal Server Error") },
            { throw APIError.networkError(underlying: URLError(.notConnectedToInternet)) },
        ]

        for attempt in failures {
            var rotated = false
            var signedOut = false
            do {
                try await authManager.performDeleteAccount(
                    submitDeletion: { _, _ in try await attempt() },
                    rotateSession: { rotated = true },
                    onSignedOut: { signedOut = true }
                )
                XCTFail("Expected non-deleted attempt to throw")
            } catch {
                XCTAssertFalse(rotated, "Failed step must never rotate session identity")
                XCTAssertFalse(signedOut, "Failed step must never sign out")
                let resultOutcome = AccountDeletionFlow15370.outcome(from: .failure(error), manualIfMissing: false)
                if case .deleted = resultOutcome {
                    XCTFail("Failed step classified as deleted: \(error)")
                }
            }
        }

        // Direct response outcome guard when status != "deleted".
        let pendingResult = AccountDeletionFlow15370.outcome(
            from: .success(["status": "pending"]),
            manualIfMissing: false
        )
        if case .deleted = pendingResult {
            XCTFail("Non-deleted status must never classify as deleted")
        }
    }

    // MARK: - 5. 390pt Simulator Screenshots of Every New State

    #if os(iOS)
    func testRender390ptScreenshotsOfAllFourNewStates() throws {
        let env = ProcessInfo.processInfo.environment
        guard let outDir = env["TEST_RUNNER_BAINLUCK_RENDER_15370_OUT"] ?? env["BAINLUCK_RENDER_15370_OUT"],
              !outDir.isEmpty else {
            return
        }

        let dirURL = URL(fileURLWithPath: outDir, isDirectory: true)
        try FileManager.default.createDirectory(at: dirURL, withIntermediateDirectories: true)

        try renderPreferencesState(
            fileName: "15370-apple-auth-required-390.png",
            in: dirURL,
            configure: { coordinator in
                coordinator.apply(outcome: .appleAuthorizationRequired)
            }
        )
        try renderPreferencesState(
            fileName: "15370-deleted-manual-apple-steps-390.png",
            in: dirURL,
            configure: { coordinator in
                coordinator.apply(outcome: .deleted(manualAppleSteps: true))
            }
        )
        try renderPreferencesState(
            fileName: "15370-deletion-pending-390.png",
            in: dirURL,
            configure: { coordinator in
                coordinator.apply(outcome: .pending)
            }
        )
        try renderPreferencesState(
            fileName: "15370-apple-unreachable-390.png",
            in: dirURL,
            configure: { coordinator in
                coordinator.apply(outcome: .appleUnavailable)
            }
        )
    }

    private func renderPreferencesState(
        fileName: String,
        in dirURL: URL,
        configure: (AccountDeletionCoordinator15370) -> Void
    ) throws {
        let authManager = AuthManager()
        authManager.user = AuthUser(
            id: 9991,
            email: "jordan@example.com",
            displayName: "Jordan Rivera",
            photoUrl: nil,
            onboardingCompleted: true,
            createdAt: "2026-10-01T12:00:00Z"
        )
        let prefs = PreferencesResponse(
            homeLocation: "Chicago, IL",
            sportAffinities: ["basketball_nba": 0.9, "baseball_mlb": 0.6],
            onboardingCompleted: true,
            favorites: [],
            pushPreferences: PushPreferences()
        )
        let coordinator = AccountDeletionCoordinator15370()
        let rootView = NavigationStack {
            PreferencesView(
                loadedPrefsForTest: prefs,
                scrollToActionsForTest: true,
                deletionCoordinatorForTest: coordinator
            )
            .environmentObject(authManager)
        }
        .environment(\.dynamicTypeSize, .large)
        .preferredColorScheme(.light)

        let scene = UIApplication.shared.connectedScenes
            .compactMap { $0 as? UIWindowScene }
            .first
        let window: UIWindow
        if let scene {
            window = UIWindow(windowScene: scene)
        } else {
            window = UIWindow(frame: CGRect(x: 0, y: 0, width: 390, height: 844))
        }
        window.frame = CGRect(x: 0, y: 0, width: 390, height: 844)
        let host = hostForMeasurement(rootView, at: .large)
        window.rootViewController = host
        window.makeKeyAndVisible()
        pumpRunLoop(seconds: 0.2)

        configure(coordinator)
        pumpRunLoop(seconds: 0.45)

        let bounds = CGRect(x: 0, y: 0, width: 390, height: 844)
        let format = UIGraphicsImageRendererFormat()
        format.scale = 2
        let renderer = UIGraphicsImageRenderer(bounds: bounds, format: format)
        let image = renderer.image { _ in
            let windowsToDraw: [UIWindow]
            if let activeScene = window.windowScene {
                windowsToDraw = activeScene.windows
                    .filter { !$0.isHidden && $0.alpha > 0 && $0.windowLevel >= window.windowLevel }
                    .sorted { $0.windowLevel < $1.windowLevel }
            } else {
                windowsToDraw = [window]
            }
            for target in windowsToDraw {
                _ = target.drawHierarchy(in: bounds, afterScreenUpdates: true)
            }
        }
        guard let pngData = image.pngData() else {
            throw NSError(domain: "Render15370", code: 1)
        }
        try pngData.write(to: dirURL.appendingPathComponent(fileName))

        window.isHidden = true
        window.rootViewController = nil
        pumpRunLoop(seconds: 0.1)
    }

    private func pumpRunLoop(seconds: TimeInterval) {
        let deadline = Date().addingTimeInterval(seconds)
        while Date() < deadline {
            RunLoop.current.run(mode: .default, before: Date().addingTimeInterval(0.02))
        }
    }
    #endif

    // MARK: - Checker Row 2: Apple credential revocation race across account switches

    func testCheckCredentialStateSkipsSignOutWhenAppleUserIdChangedAfterSwitch() async throws {
        let manager = AuthManager(restoreOnInit: false)
        let originalUser = AuthUser(
            id: 99,
            email: "mara@example.com",
            displayName: "Mara",
            photoUrl: nil,
            onboardingCompleted: true,
            createdAt: nil
        )

        var storedAppleUserId: String? = "apple-user-A"
        var capturedCompletion: (@Sendable (ASAuthorizationAppleIDProvider.CredentialState) -> Void)?

        // 1. Account switches before Apple's revocation callback returns: must NOT sign out current user.
        manager.setAuthenticatedUserForTest14562(originalUser, accessLevel: "reader")
        manager.checkCredentialState(
            readAppleUserId: { storedAppleUserId },
            fetchCredentialState: { queriedId, completion in
                XCTAssertEqual(queriedId, "apple-user-A")
                capturedCompletion = completion
            }
        )
        storedAppleUserId = "apple-user-B"
        capturedCompletion?(.revoked)
        try await Task.sleep(nanoseconds: 80_000_000)
        XCTAssertEqual(manager.user?.id, 99, "Revocation reply for old Apple user must not sign out switched session")

        // Also stays signed in if user already switched away from Apple (storedAppleUserId == nil).
        storedAppleUserId = "apple-user-B"
        capturedCompletion = nil
        manager.checkCredentialState(
            readAppleUserId: { storedAppleUserId },
            fetchCredentialState: { _, completion in
                capturedCompletion = completion
            }
        )
        storedAppleUserId = nil
        capturedCompletion?(.revoked)
        try await Task.sleep(nanoseconds: 80_000_000)
        XCTAssertEqual(manager.user?.id, 99, "Stale revocation reply after clearing Apple user ID must not sign out")

        // 2. Same stored Apple user ID + .revoked still signs out.
        storedAppleUserId = "apple-user-B"
        capturedCompletion = nil
        manager.checkCredentialState(
            readAppleUserId: { storedAppleUserId },
            fetchCredentialState: { _, completion in
                capturedCompletion = completion
            }
        )
        capturedCompletion?(.revoked)
        for _ in 0..<25 where manager.user != nil {
            try await Task.sleep(nanoseconds: 20_000_000)
        }
        XCTAssertNil(manager.user, "Matching stored Apple user ID on .revoked must sign out")
    }
}
