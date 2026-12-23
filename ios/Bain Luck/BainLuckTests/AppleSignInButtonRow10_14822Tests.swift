import AuthenticationServices
import SwiftUI
import XCTest
@testable import Bain_Luck

#if os(iOS)
import UIKit
#endif

/// `#14822` Row 10: verifies the four App Review sign-in screens mount the system
/// `ASAuthorizationAppleIDButton` control wired to the existing Apple sign-in action,
/// with the Google sign-in button beside it.
@MainActor
final class AppleSignInButtonRow10_14822Tests: XCTestCase {

    #if os(iOS)
    func testFourScreensMountSystemAppleSignInControlWithActionAndGoogleBesideIt() throws {
        var playDoorTaps = 0
        let playDoorView = PlayDoorView14973(
            isPlayedToday: false,
            hasFinishedAnyGame: true,
            isSignedIn: false,
            onAppleSignIn: { playDoorTaps += 1 },
            onGoogleSignIn: {},
            dailyDestination: { Text("Daily") },
            rodeoDestination: { Text("Rodeo") },
            showdownDestination: { Text("Showdown") }
        )
        let playDoorButtons = try mountAndFindAppleButtons(
            playDoorView,
            identifier: "playDoor14973.appleSignIn",
            expandSignInLabel: PlayDoorCopy14973.alreadyHaveAccountSignInLine
        )
        XCTAssertEqual(playDoorButtons.count, 1)
        playDoorButtons[0].sendActions(for: .touchUpInside)
        XCTAssertEqual(playDoorTaps, 1)

        var postResultTaps = 0
        let postResultView = DailyGamePostResultPanel14966(
            isSignedIn: false,
            onAppleSignIn: { postResultTaps += 1 },
            onGoogleSignIn: {},
            rodeoDestination: { Text("Rodeo") },
            showdownDestination: { Text("Showdown") }
        )
        let postResultButtons = try mountAndFindAppleButtons(
            postResultView,
            identifier: "dailyGame14966.postResult.appleSignIn",
            expandSignInLabel: DailyGameCopy12619.accountSignInCTA
        )
        XCTAssertEqual(postResultButtons.count, 1)
        postResultButtons[0].sendActions(for: .touchUpInside)
        XCTAssertEqual(postResultTaps, 1)

        var earnedTaps = 0
        let earnedView = EarnedSignInCard212A(
            onAppleSignIn: { earnedTaps += 1 },
            onGoogleSignIn: {},
            onDismissLocalOnly: {}
        )
        let earnedButtons = try mountAndFindAppleButtons(earnedView, identifier: "earnedSignIn212A.apple")
        XCTAssertEqual(earnedButtons.count, 1)
        earnedButtons[0].sendActions(for: .touchUpInside)
        XCTAssertEqual(earnedTaps, 1)

        var makeYoursTaps = 0
        let makeYoursView = MakeBainLuckYoursCard14536(
            leadWithTeamsAndMarkets: true,
            confirmationBanner: nil,
            isSigningIn: false,
            errorMessage: nil,
            onClearError: nil,
            onAppleSignIn: { makeYoursTaps += 1 },
            onGoogleSignIn: {},
            onDismissLocalOnly: {}
        )
        let makeYoursButtons = try mountAndFindAppleButtons(makeYoursView, identifier: "earnedSignIn212A.apple")
        XCTAssertEqual(makeYoursButtons.count, 1)
        makeYoursButtons[0].sendActions(for: .touchUpInside)
        XCTAssertEqual(makeYoursTaps, 1)
    }

    private func mountAndFindAppleButtons<V: View>(
        _ view: V,
        identifier: String,
        expandSignInLabel: String? = nil
    ) throws -> [ASAuthorizationAppleIDButton] {
        DailyGameAXTreeCall227.ensureAutomationEnabled()
        let bounds = CGRect(x: 0, y: 0, width: 390, height: 900)
        let wrapped = NavigationStack { view }
            .frame(width: 390, height: 900, alignment: .top)
            .environment(\.colorScheme, .light)
        let host = hostForMeasurement(wrapped, at: .large)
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
        host.view.frame = bounds
        for _ in 0..<8 {
            host.view.setNeedsLayout()
            host.view.layoutIfNeeded()
            RunLoop.current.run(until: Date().addingTimeInterval(0.03))
        }

        if let expandSignInLabel,
           let signInBtn = DailyGameAXTreeCall227.element(in: host, matchingLabel: { $0 == expandSignInLabel }) {
            _ = signInBtn.accessibilityActivate()
            for _ in 0..<8 {
                host.view.setNeedsLayout()
                host.view.layoutIfNeeded()
                RunLoop.current.run(until: Date().addingTimeInterval(0.03))
            }
        }

        let searchController: UIViewController = {
            var top: UIViewController = host
            while let presented = top.presentedViewController {
                top = presented
            }
            return top
        }()
        let found = findViews(ofType: ASAuthorizationAppleIDButton.self, in: searchController.view)
        for btn in found {
            XCTAssertEqual(btn.accessibilityIdentifier, identifier)
        }
        let strings = DailyGameAXTreeCall227.collectScrollAwareStrings(in: searchController)
        XCTAssertTrue(
            strings.contains { $0.localizedCaseInsensitiveContains("Continue with Google") },
            "Google sign-in button must remain beside Apple sign-in: \(strings)"
        )
        return found
    }

    private func findViews<T: UIView>(ofType type: T.Type, in root: UIView) -> [T] {
        var result: [T] = []
        if let match = root as? T {
            result.append(match)
        }
        for sub in root.subviews {
            result.append(contentsOf: findViews(ofType: type, in: sub))
        }
        return result
    }
    #endif
}
