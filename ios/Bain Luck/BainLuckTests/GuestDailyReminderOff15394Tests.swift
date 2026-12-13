import SwiftUI
import XCTest
@testable import Bain_Luck

#if os(iOS)
import UIKit
import Vision
#endif

/// `#15394` Row 1: a signed-out guest can reach Preferences via the gear and turn
/// the Daily reminder off while account-only rows (such as Delete Account) remain hidden.
@MainActor
final class GuestDailyReminderOff15394Tests: XCTestCase {

    func testSettingsGearIsShownWhenSignedOutSoGuestsCanReachPreferences() {
        XCTAssertTrue(MyStuffView.showsSettingsEntry(isAuthenticated: false, onboardingCompleted: false))
        XCTAssertTrue(MyStuffView.showsSettingsEntry(isAuthenticated: false, onboardingCompleted: true))
    }

    #if os(iOS)
    func testSignedOutPreferencesShowsDailyReminderOffSwitchAndHidesDeleteAccount() throws {
        let previousReminder = DailyGameMorningReminder14725.shared.isEnabled
        DailyGameMorningReminder14725.shared.setEnabled(true)
        defer { DailyGameMorningReminder14725.shared.setEnabled(previousReminder) }

        let suite = "GuestReminder15394-\(UUID().uuidString)"
        let defaults = UserDefaults(suiteName: suite)!
        defaults.removePersistentDomain(forName: suite)
        defer { defaults.removePersistentDomain(forName: suite) }

        let pins = PinManager(
            defaults: defaults,
            serverLoad: { PinsResponse(events: [], futures: []) },
            serverSync: { _, _, _ in }
        )

        let view = NavigationStack {
            PreferencesView(notificationStatusReaderForTest: { .authorized })
        }
        .environmentObject(AuthManager(restoreOnInit: false))
        .environmentObject(NavigationCoordinator())
        .environmentObject(pins)
        .environment(\.horizontalSizeClass, .compact)
        .environment(\.colorScheme, .light)
        .frame(width: 390, height: 1100)

        DailyGameAXTreeCall227.ensureAutomationEnabled()
        let bounds = CGRect(x: 0, y: 0, width: 390, height: 1100)
        let host = hostForMeasurement(view, at: .large)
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

        host.view.frame = bounds
        for _ in 0..<8 {
            host.view.setNeedsLayout()
            host.view.layoutIfNeeded()
            RunLoop.current.run(until: Date().addingTimeInterval(0.03))
        }

        let fmt = UIGraphicsImageRendererFormat()
        fmt.scale = 2.0
        fmt.opaque = true
        let image = UIGraphicsImageRenderer(size: bounds.size, format: fmt).image { ctx in
            if !host.view.drawHierarchy(in: host.view.bounds, afterScreenUpdates: true) {
                host.view.layer.render(in: ctx.cgContext)
            }
        }

        let cg = try XCTUnwrap(image.cgImage)
        let req = VNRecognizeTextRequest()
        req.recognitionLevel = .accurate
        req.usesLanguageCorrection = false
        try VNImageRequestHandler(cgImage: cg, options: [:]).perform([req])
        let ocr = (req.results ?? [])
            .compactMap { $0.topCandidates(1).first?.string }
            .joined(separator: " ")

        let strings = DailyGameAXTreeCall227.collectScrollAwareStrings(in: host)
        if ReleaseSurfaces.dailyGameEnabled {
            XCTAssertTrue(
                ocr.localizedCaseInsensitiveContains("Daily reminder"),
                "Expected Daily reminder in signed-out Preferences OCR: \(ocr)"
            )
            XCTAssertTrue(
                strings.contains { $0.localizedCaseInsensitiveContains("Daily reminder") },
                "Expected Daily reminder switch in signed-out Preferences AX strings: \(strings)"
            )
        }
        XCTAssertFalse(
            strings.contains { $0.localizedCaseInsensitiveContains("Delete Account") },
            "Account deletion must stay hidden when signed out: \(strings)"
        )
        XCTAssertFalse(
            strings.contains { $0.localizedCaseInsensitiveContains("Sign Out") },
            "Sign Out must stay hidden when signed out: \(strings)"
        )
    }
    #endif
}
