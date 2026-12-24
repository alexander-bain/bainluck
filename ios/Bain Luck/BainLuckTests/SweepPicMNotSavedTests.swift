import Foundation
import SwiftUI
import UIKit
import XCTest
@testable import Bain_Luck

/// Scratch only, never merged, and only for the branch that adds these: every sport with its four
/// choices, a choice the account did not get, and Discover's last card with sports hidden. Made up.
@MainActor
final class SweepPicMNotSavedTests: XCTestCase {
    private var prefs: PreferencesResponse {
        PreferencesResponse(
            homeLocation: nil, sportAffinities: ["nfl": 1.0, "nba": 1.0], onboardingCompleted: true, favorites: [])
    }

    private func signedIn() -> AuthManager {
        let auth = AuthManager(restoreOnInit: false)
        auth.setAuthenticatedUserForTest14562(
            AuthUser(id: 14346, email: nil, displayName: "Sample Reader", photoUrl: nil, onboardingCompleted: true, createdAt: nil),
            accessLevel: nil)
        return auth
    }

    private func draw(_ page: PreferencesView, _ name: String, _ scheme: ColorScheme) async throws {
        let shot = SweepShot1223(
            NavigationStack { page }.environmentObject(signedIn()), height: 844, scheme: scheme, loops: 6)
        await shot.wait(1)
        if let line = DailyGameAXTreeCall227.element(in: shot.host.view, matchingLabel: { $0.contains("Your Interests") }),
           let list = DailyGameAXTreeCall227.firstScrollView(in: shot.host.view) {
            let most = max(0, list.contentSize.height - list.bounds.height)
            let target = min(most, max(0, list.contentOffset.y + line.accessibilityFrame.minY - 150))
            list.setContentOffset(CGPoint(x: 0, y: target), animated: false)
            await shot.wait(0.6)
        }
        try shot.save("\(name)-\(scheme == .dark ? "dark" : "light")")
        if scheme == .light { try SweepShot1223.saveText(shot.spokenStops(), "\(name)-spoken") }
        shot.close()
    }

    func testEverySportWithItsFourChoices() async throws {
        for scheme in [ColorScheme.light, .dark] {
            try await draw(
                PreferencesView(loadedPrefsForTest: prefs, showEveryInterestForTest: true), "interests-2-every-sport", scheme)
        }
    }

    func testAChoiceTheAccountDidNotGet() async throws {
        for scheme in [ColorScheme.light, .dark] {
            let model = PreferencesViewModel(
                morningDigestUpdater: { $0 },
                interestsSaver: { _ in throw URLError(.notConnectedToInternet) })
            model.apply(loaded: prefs)
            model.setAffinity("tennis", level: .hide)
            await model.saveInterests()
            try await draw(PreferencesView(viewModelForTest: model), "interests-3-not-saved", scheme)
        }
    }

    func testTheLastCardOfDiscoverWithSportsHidden() async throws {
        for scheme in [ColorScheme.light, .dark] {
            let view = VStack {
                NativeFeedEndCard(
                    onRefresh: {}, phase: .idle,
                    hiddenSportsNotice: "You hid 6 sports, so few cards are left.", onReviewInterests: {})
                    .padding(16)
                Spacer(minLength: 0)
            }
            .background(Color(UIColor.systemGroupedBackground))
            let shot = SweepShot1223(view, height: 420, scheme: scheme, loops: 6)
            await shot.wait(0.8)
            try shot.save("discover-last-card-\(scheme == .dark ? "dark" : "light")")
            shot.close()
        }
    }
}
