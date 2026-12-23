#if os(iOS)
import SwiftUI
import UIKit
import Vision
import XCTest
@testable import Bain_Luck

/// #14536 (`590: A` + Call 139): iPhone "Make Bain Luck yours" non-blocking
/// pitch card across all 3 places:
/// - Place 1: First follow / first finished game / tenth swipe moment sheet
/// - Place 2: Empty signed-out `My Stuff`
/// - Place 3: Signed-out `My Stuff` with followed teams/markets
@MainActor
final class AccountPitchCard14536Tests: XCTestCase {

    // MARK: - Helpers

    private func makeIsolatedDefaults(_ suffix: String = UUID().uuidString) -> UserDefaults {
        let suite = "AccountPitchCard14536Tests.\(suffix)"
        let defaults = UserDefaults(suiteName: suite)!
        defaults.removePersistentDomain(forName: suite)
        return defaults
    }

    private func source(_ relativeToAppOrTests: String) throws -> String {
        let testsRoot = URL(fileURLWithPath: #filePath).deletingLastPathComponent()
        let projectRoot = testsRoot.deletingLastPathComponent()
        let url = projectRoot.appendingPathComponent(relativeToAppOrTests)
        return try String(contentsOf: url, encoding: .utf8)
    }

    private func decodeEvent(_ json: String) throws -> FeedEventData {
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        return try decoder.decode(FeedEventData.self, from: Data(json.utf8))
    }

    private func renderInWindow<V: View>(
        width: CGFloat = 390,
        minHeight: CGFloat = 680,
        maxHeight: CGFloat = 2400,
        exactHeight: CGFloat? = nil,
        scheme: ColorScheme,
        dynamicTypeSize: DynamicTypeSize,
        @ViewBuilder content: () -> V
    ) -> UIImage {
        let style: UIUserInterfaceStyle = scheme == .dark ? .dark : .light
        let root = content()
            .frame(width: width)
            .environment(\.colorScheme, scheme)
            .environment(\.horizontalSizeClass, .compact)
            .environmentObject(NavigationCoordinator())

        let host = hostForMeasurement(root, at: dynamicTypeSize)
        host.overrideUserInterfaceStyle = style
        let fittedHeight: CGFloat = {
            if let exactHeight { return exactHeight }
            let measured = host.sizeThatFits(in: CGSize(width: width, height: maxHeight))
            return max(minHeight, min(ceil(measured.height) + 16, maxHeight))
        }()
        let rect = CGRect(x: 0, y: 0, width: width, height: fittedHeight)
        host.view.frame = rect

        let window: UIWindow
        if let scene = UIApplication.shared.connectedScenes.compactMap({ $0 as? UIWindowScene }).first {
            window = UIWindow(windowScene: scene)
        } else {
            window = UIWindow(frame: rect)
        }
        window.frame = rect
        window.overrideUserInterfaceStyle = style
        window.rootViewController = host
        window.isHidden = false
        defer {
            window.isHidden = true
            window.rootViewController = nil
        }

        let until = Date().addingTimeInterval(0.18)
        repeat {
            host.view.setNeedsLayout()
            host.view.layoutIfNeeded()
            RunLoop.current.run(until: Date().addingTimeInterval(0.02))
        } while Date() < until

        let format = UIGraphicsImageRendererFormat()
        let baseScale: CGFloat = dynamicTypeSize.isAccessibilitySize ? 2.0 : 3.0
        format.scale = min(baseScale, fittedHeight * baseScale > 8000 ? 1.5 : baseScale)
        format.opaque = true
        return UIGraphicsImageRenderer(bounds: host.view.bounds, format: format).image { ctx in
            let bg = (scheme == .dark)
                ? UIColor(red: 0.059, green: 0.067, blue: 0.082, alpha: 1.0)
                : UIColor(red: 0.96, green: 0.96, blue: 0.97, alpha: 1.0)
            bg.setFill()
            ctx.fill(host.view.bounds)
            if !host.view.drawHierarchy(in: host.view.bounds, afterScreenUpdates: true) {
                host.view.layer.render(in: ctx.cgContext)
            }
        }
    }

    private func recognizeText(in image: UIImage) -> String {
        guard let cgImage = image.cgImage else { return "" }
        let width = cgImage.width
        let height = cgImage.height
        let tileHeight = 2000
        let strideStep = 1600
        var allLines: [String] = []
        var y = 0
        while y < height {
            let sliceHeight = min(tileHeight, height - y)
            if let slice = cgImage.cropping(to: CGRect(x: 0, y: y, width: width, height: sliceHeight)) {
                let request = VNRecognizeTextRequest()
                request.recognitionLevel = .accurate
                request.usesLanguageCorrection = false
                try? VNImageRequestHandler(cgImage: slice, options: [:]).perform([request])
                let lines = (request.results ?? []).compactMap { $0.topCandidates(1).first?.string }
                allLines.append(contentsOf: lines)
            }
            if y + tileHeight >= height { break }
            y += strideStep
        }
        return allLines.joined(separator: " ")
            .replacingOccurrences(of: "\\s+", with: " ", options: .regularExpression)
    }

    // MARK: - 1. Copy & Bullet Order

    func testCopyMatchesOwnerPitchAndLeadsCorrectlyPerMoment() {
        XCTAssertEqual(AccountPitchCopy14536.headline, "Make Bain Luck yours")
        XCTAssertEqual(AccountPitchCopy14536.exitButtonTitle, "Not now · keep on this iPhone")
        XCTAssertEqual(
            AccountPitchCopy14536.emptyMyStuffHeadline,
            "Follow a team or pin a game and it lands here."
        )
        XCTAssertEqual(
            AccountPitchCopy14536.emptyMyStuffHelper,
            "Tap Follow on any team or league. No account needed."
        )

        let followBullets = AccountPitchCopy14536.bullets(leadWithTeamsAndMarkets: true)
        XCTAssertEqual(followBullets.first?.text, AccountPitchCopy14536.syncBullet)
        XCTAssertEqual(followBullets.dropFirst().first?.text, AccountPitchCopy14536.discoverBullet)
        XCTAssertEqual(followBullets.last?.text, AccountPitchCopy14536.comingBullet)

        let defaultBullets = AccountPitchCopy14536.bullets(leadWithTeamsAndMarkets: false)
        XCTAssertEqual(defaultBullets.first?.text, AccountPitchCopy14536.discoverBullet)
        XCTAssertEqual(defaultBullets.dropFirst().first?.text, AccountPitchCopy14536.syncBullet)
        XCTAssertEqual(defaultBullets.last?.text, AccountPitchCopy14536.comingBullet)

        if !ReleaseSurfaces.predictionsExperienceEnabled {
            XCTAssertFalse(defaultBullets.contains { $0.text == "Your game record, kept." })
            XCTAssertFalse(followBullets.contains { $0.text == "Your game record, kept." })
        }
    }

    // MARK: - 2. Per-Moment Dismissal Persistence & Triggers (`done-when 1`)

    func testDismissingOneMomentIsPersistedPerMomentWithoutSuppressingOtherMoments() {
        let defaults = makeIsolatedDefaults("perMoment")
        var declinedCount = 0
        let controller = AccountPitchMomentController14536(
            defaults: defaults,
            onAccountDeclined: { declinedCount += 1 }
        )

        // Moment 1: First follow
        controller.recordFirstFollow(subjectName: "Boston Celtics", isAuthenticated: false)
        XCTAssertEqual(controller.activeMoment?.kind, .firstFollow)
        XCTAssertEqual(
            controller.activeMoment?.confirmationBannerText,
            "Following Boston Celtics — added to My Stuff"
        )
        XCTAssertTrue(controller.activeMoment?.leadWithTeamsAndMarkets == true)

        controller.dismissActiveMoment(recordDecline: true)
        XCTAssertNil(controller.activeMoment)
        XCTAssertEqual(declinedCount, 1)
        XCTAssertTrue(controller.isDismissed(.firstFollow))
        XCTAssertFalse(controller.isDismissed(.tenthSwipe))
        XCTAssertFalse(controller.isDismissed(.firstFinishedGame))

        // Repeating dismissal call does not double-record decline.
        controller.dismissActiveMoment(recordDecline: true)
        XCTAssertEqual(declinedCount, 1)

        // Following again must NOT re-show firstFollow.
        controller.recordFirstFollow(subjectName: "Lakers", isAuthenticated: false)
        XCTAssertNil(controller.activeMoment)

        // Swipes 1..9 do not fire; swipe 10 still fires even after firstFollow dismissal.
        for _ in 1..<AccountPitchMomentController14536.guestSwipeThreshold {
            controller.recordGuestSwipe(isAuthenticated: false)
            XCTAssertNil(controller.activeMoment)
        }
        controller.recordGuestSwipe(isAuthenticated: false)
        XCTAssertEqual(controller.activeMoment?.kind, .tenthSwipe)
        XCTAssertFalse(controller.activeMoment?.leadWithTeamsAndMarkets ?? true)

        controller.dismissActiveMoment(recordDecline: true)
        XCTAssertEqual(declinedCount, 2)
        XCTAssertTrue(controller.isDismissed(.tenthSwipe))

        // More swipes after dismissal do not re-trigger tenthSwipe.
        controller.recordGuestSwipe(isAuthenticated: false)
        XCTAssertNil(controller.activeMoment)

        // First finished game still fires independently.
        controller.recordFirstFinishedGame(isAuthenticated: false)
        XCTAssertEqual(controller.activeMoment?.kind, .firstFinishedGame)
        controller.dismissActiveMoment(recordDecline: true)
        XCTAssertEqual(declinedCount, 3)

        // Fresh controller with same UserDefaults remembers all three dismissals.
        let reloaded = AccountPitchMomentController14536(
            defaults: defaults,
            onAccountDeclined: {}
        )
        reloaded.recordFirstFollow(subjectName: "Celtics", isAuthenticated: false)
        reloaded.recordFirstFinishedGame(isAuthenticated: false)
        reloaded.recordGuestSwipe(isAuthenticated: false)
        XCTAssertNil(reloaded.activeMoment)
    }

    func testSignedInUsersNeverTriggerMomentsAndOtherSheetDefersSafely() {
        let defaults = makeIsolatedDefaults("signedInDefer")
        let controller = AccountPitchMomentController14536(defaults: defaults, onAccountDeclined: {})

        controller.recordFirstFollow(subjectName: "Celtics", isAuthenticated: true)
        controller.recordFirstFinishedGame(isAuthenticated: true)
        controller.recordGuestSwipe(isAuthenticated: true)
        XCTAssertNil(controller.activeMoment)
        XCTAssertEqual(controller.guestSwipeCount, 0)

        // Game alerts sheet open -> firstFollow queues and appears only after alerts sheet closes.
        controller.setOtherSheetPresented(true)
        controller.recordFirstFollow(subjectName: "Boston Celtics", isAuthenticated: false)
        XCTAssertNil(controller.activeMoment)

        controller.setOtherSheetPresented(false)
        XCTAssertEqual(controller.activeMoment?.kind, .firstFollow)

        // Signing in clears any active moment without marking local-only decline.
        controller.handleSignInSuccess()
        XCTAssertNil(controller.activeMoment)
        XCTAssertFalse(controller.isDismissed(.firstFollow))
    }

    // MARK: - 3. Source Wiring Integrity

    func testAllThreePlacesAreWiredInAppViewsAndServices() throws {
        let myStuff = try source("Bain Luck/Views/MyStuffView.swift")
        XCTAssertFalse(myStuff.contains("Sign in to unlock everything"))
        XCTAssertTrue(myStuff.contains("MyStuffEmptyFollowCard14536"))
        XCTAssertTrue(myStuff.contains("MakeBainLuckYoursCard14536"))
        XCTAssertTrue(myStuff.contains("AnonymousFunnelCounts608A.shared.recordAccountChoice(accepted: false)"))

        let landing = try source("Bain Luck/Views/MyStuffLandingView295A.swift")
        XCTAssertTrue(landing.contains("MakeBainLuckYoursCard14536"))
        XCTAssertFalse(landing.contains("EarnedSignInCard212A"))

        let followManager = try source("Bain Luck/Services/FollowManager295A.swift")
        XCTAssertTrue(followManager.contains("AccountPitchMomentController14536.shared.recordFirstFollow"))

        let discover = try source("Bain Luck/Views/DiscoverView.swift")
        XCTAssertTrue(discover.contains("AccountPitchMomentController14536.shared.recordGuestSwipe"))
        XCTAssertTrue(discover.contains("AccountPitchMomentController14536.shared.recordFirstFinishedGame"))

        let mainTab = try source("Bain Luck/Views/MainTabView.swift")
        XCTAssertTrue(mainTab.contains("AccountPitchMomentRootModifier14536"))
    }

    // MARK: - 4. All 12 Renders (3 Places x Light/Dark x Default/AX5) + OCR Check

    func testRenderAllTwelve14536SurfacesLightAndDarkDefaultAndAX5() throws {
        let celtics = FollowedSubject295A.team(
            slug: "boston-celtics",
            teamId: 2,
            name: "Boston Celtics",
            sportKey: "basketball_nba",
            logoUrl: nil,
            primaryColor: "#007A33"
        )
        let followDefaults = makeIsolatedDefaults("place3Follow")
        let followManager = FollowManager295A(defaults: followDefaults)
        _ = followManager.toggle(celtics)

        let alertsDefaults = makeIsolatedDefaults("place3Alerts")
        let alertsPrompt = GameAlertsPromptController295A(defaults: alertsDefaults, requestPermissionHandler: {})
        let pinDefaults = makeIsolatedDefaults("place3Pins")
        let pinManager = PinManager(defaults: pinDefaults, allowLegacyGuestPins: false)

        let nextGame = try decodeEvent("""
        {
          "id": 1453601,
          "sport": "basketball_nba",
          "sport_name": "NBA",
          "away_team": "Milwaukee Bucks",
          "home_team": "Boston Celtics",
          "commence_time": "2026-12-06T00:30:00Z",
          "status": "scheduled",
          "away_team_data": {
            "team_id": 15,
            "slug": "milwaukee-bucks",
            "primary_color": "#00471B",
            "abbreviation": "MIL"
          },
          "home_team_data": {
            "team_id": 2,
            "slug": "boston-celtics",
            "primary_color": "#007A33",
            "abbreviation": "BOS"
          },
          "prematch_odds": {
            "away_probability": 0.36,
            "home_probability": 0.64,
            "away_rendered_percent": 36,
            "home_rendered_percent": 64
          },
          "current_odds": {
            "away_probability": 0.36,
            "home_probability": 0.64
          }
        }
        """)
        let place3Snapshot = MyStuffLandingViewModel295A.PreloadedSnapshot(
            nextEvents: [(nextGame, false)]
        )

        let dismissedBackup = UserDefaults.standard.object(forKey: FirstRunStorageKeys212A.earnedSignInDismissedKey)
        UserDefaults.standard.set(false, forKey: FirstRunStorageKeys212A.earnedSignInDismissedKey)
        defer {
            if let dismissedBackup {
                UserDefaults.standard.set(dismissedBackup, forKey: FirstRunStorageKeys212A.earnedSignInDismissedKey)
            } else {
                UserDefaults.standard.removeObject(forKey: FirstRunStorageKeys212A.earnedSignInDismissedKey)
            }
        }

        let exportDir: URL? = {
            if let env = ProcessInfo.processInfo.environment["RENDER_14536_DIR"], !env.isEmpty {
                let u = URL(fileURLWithPath: env, isDirectory: true)
                try? FileManager.default.createDirectory(at: u, withIntermediateDirectories: true)
                return u
            }
            return nil
        }()

        let configs: [(ColorScheme, DynamicTypeSize, String)] = [
            (.light, .large, "light-default"),
            (.light, .accessibility5, "light-ax5"),
            (.dark, .large, "dark-default"),
            (.dark, .accessibility5, "dark-ax5"),
        ]

        for (scheme, size, tag) in configs {
            // Place 1: First-follow moment card (inside ScrollView matching MainTabView sheet)
            let place1Img = renderInWindow(
                exactHeight: size.isAccessibilitySize ? 2230 : 620,
                scheme: scheme,
                dynamicTypeSize: size
            ) {
                ScrollView {
                    VStack(spacing: 12) {
                        Capsule()
                            .fill(Color.secondary.opacity(0.35))
                            .frame(width: 36, height: 5)
                            .padding(.top, 10)

                        MakeBainLuckYoursCard14536(
                            leadWithTeamsAndMarkets: true,
                            confirmationBanner: "Following Boston Celtics — added to My Stuff",
                            onAppleSignIn: {},
                            onGoogleSignIn: {},
                            onDismissLocalOnly: {}
                        )
                        .padding(.horizontal, 16)
                        .padding(.bottom, 20)
                    }
                }
                .background(DS.surface)
            }
            let p1OCR = recognizeText(in: place1Img)
            XCTAssertFalse(p1OCR.contains("…"), "Ellipsis in Place 1 (\(tag)): \(p1OCR)")
            XCTAssertTrue(OCRTestText.contains(p1OCR, phrase: "Make Bain Luck yours", caseInsensitive: false), "Missing headline in Place 1 (\(tag)): \(p1OCR)")
            XCTAssertTrue(OCRTestText.contains(p1OCR, phrase: "Following Boston Celtics", caseInsensitive: false), "Missing follow confirmation in Place 1 (\(tag)): \(p1OCR)")
            XCTAssertTrue(OCRTestText.contains(p1OCR, phrase: "Continue", caseInsensitive: false) && OCRTestText.contains(p1OCR, phrase: "with Apple", caseInsensitive: false), "Missing Apple CTA in Place 1 (\(tag)): \(p1OCR)")
            XCTAssertTrue(OCRTestText.contains(p1OCR, phrase: "Continue", caseInsensitive: false) && OCRTestText.contains(p1OCR, phrase: "Google", caseInsensitive: false), "Missing Google CTA in Place 1 (\(tag)): \(p1OCR)")
            XCTAssertTrue(OCRTestText.contains(p1OCR, phrase: "Not now", caseInsensitive: false), "Missing exit CTA in Place 1 (\(tag)): \(p1OCR)")
            if let dir = exportDir, let data = place1Img.pngData() {
                try data.write(to: dir.appendingPathComponent("place1-moment-\(tag).png"))
            }

            // Place 2: Empty My Stuff (signed out, inside ScrollView matching MyStuffView.signInView)
            let place2Img = renderInWindow(
                exactHeight: size.isAccessibilitySize ? 2680 : 760,
                scheme: scheme,
                dynamicTypeSize: size
            ) {
                ScrollView {
                    VStack(alignment: .leading, spacing: 16) {
                        Text("My Stuff")
                            .font(.largeTitle.weight(.bold))
                            .foregroundStyle(DS.textPrimary)
                            .padding(.horizontal, 16)
                            .padding(.top, 18)

                        VStack(spacing: 16) {
                            MyStuffEmptyFollowCard14536()
                            MakeBainLuckYoursCard14536(
                                leadWithTeamsAndMarkets: false,
                                onAppleSignIn: {},
                                onGoogleSignIn: {},
                                onDismissLocalOnly: {}
                            )
                        }
                        .padding(.horizontal, 16)
                        .padding(.bottom, 24)
                    }
                }
                .background(DS.surface)
            }
            let p2OCR = recognizeText(in: place2Img)
            XCTAssertFalse(p2OCR.contains("…"), "Ellipsis in Place 2 (\(tag)): \(p2OCR)")
            XCTAssertTrue(OCRTestText.contains(p2OCR, phrase: "Follow a team or pin a game and it lands here.", caseInsensitive: false), "Missing empty headline in Place 2 (\(tag)): \(p2OCR)")
            XCTAssertTrue(OCRTestText.contains(p2OCR, phrase: "Tap Follow on any team or league", caseInsensitive: false), "Missing empty helper in Place 2 (\(tag)): \(p2OCR)")
            XCTAssertTrue(OCRTestText.contains(p2OCR, phrase: "Make Bain Luck yours", caseInsensitive: false), "Missing card headline in Place 2 (\(tag)): \(p2OCR)")
            XCTAssertTrue(OCRTestText.contains(p2OCR, phrase: "Not now", caseInsensitive: false), "Missing exit CTA in Place 2 (\(tag)): \(p2OCR)")
            if let dir = exportDir, let data = place2Img.pngData() {
                try data.write(to: dir.appendingPathComponent("place2-empty-mystuff-\(tag).png"))
            }

            // Place 3: My Stuff with a followed team + Make Bain Luck yours below
            let place3Img = renderInWindow(
                exactHeight: size.isAccessibilitySize ? 4100 : 1040,
                scheme: scheme,
                dynamicTypeSize: size
            ) {
                NavigationStack {
                    MyStuffLandingView295A(
                        landingVM: MyStuffLandingViewModel295A(preloaded: place3Snapshot),
                        path: .constant(NavigationPath()),
                        onOpenDiscover: {},
                        onManagePins: {},
                        onRefresh: {},
                        showsEarnedSignIn212A: true,
                        isWaitingForSessionOrFeed14107: false,
                        onAppleSignIn212A: {},
                        onGoogleSignIn212A: {}
                    )
                    .navigationTitle("My Stuff")
                    .navigationBarTitleDisplayMode(.large)
                }
                .environment(\.followManager295A, followManager)
                .environment(\.gameAlertsPrompt295A, alertsPrompt)
                .environmentObject(pinManager)
            }
            let p3OCR = recognizeText(in: place3Img)
            XCTAssertFalse(p3OCR.contains("…"), "Ellipsis in Place 3 (\(tag)): \(p3OCR)")
            XCTAssertTrue(OCRTestText.contains(p3OCR, phrase: "Boston Celtics", caseInsensitive: false) || OCRTestText.contains(p3OCR, phrase: "Celtics", caseInsensitive: false), "Missing followed team in Place 3 (\(tag)): \(p3OCR)")
            XCTAssertTrue(OCRTestText.contains(p3OCR, phrase: "Make Bain Luck yours", caseInsensitive: false), "Missing card headline in Place 3 (\(tag)): \(p3OCR)")
            XCTAssertTrue(OCRTestText.contains(p3OCR, phrase: "Continue", caseInsensitive: false) && OCRTestText.contains(p3OCR, phrase: "with Apple", caseInsensitive: false), "Missing Apple CTA in Place 3 (\(tag)): \(p3OCR)")
            XCTAssertTrue(OCRTestText.contains(p3OCR, phrase: "Continue", caseInsensitive: false) && OCRTestText.contains(p3OCR, phrase: "Google", caseInsensitive: false), "Missing Google CTA in Place 3 (\(tag)): \(p3OCR)")
            XCTAssertTrue(OCRTestText.contains(p3OCR, phrase: "Not now", caseInsensitive: false), "Missing exit CTA in Place 3 (\(tag)): \(p3OCR)")
            if let dir = exportDir, let data = place3Img.pngData() {
                try data.write(to: dir.appendingPathComponent("place3-followed-mystuff-\(tag).png"))
            }
        }
    }
}
#endif
