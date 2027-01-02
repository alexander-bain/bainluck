import SwiftUI
import UIKit
import Vision
import XCTest
@testable import Bain_Luck

@MainActor
final class PreferencesProfileCleanup17021Tests: XCTestCase {

    private func makeOwnerUser() -> AuthUser {
        AuthUser(
            id: GroupingMachineryGate12288.ownerUserId,
            email: "owner@example.com",
            displayName: "Owner Preview",
            photoUrl: nil,
            onboardingCompleted: true,
            createdAt: nil
        )
    }

    private func makeReaderUser() -> AuthUser {
        AuthUser(
            id: 9421,
            email: "jordan@example.com",
            displayName: "Jordan Ellis",
            photoUrl: nil,
            onboardingCompleted: true,
            createdAt: nil
        )
    }

    private func makePopulatedPrefs() -> PreferencesResponse {
        PreferencesResponse(
            homeLocation: "Boston",
            sportAffinities: ["nfl": 1.0, "nba": 0.3],
            onboardingCompleted: true,
            favorites: [
                FavoriteItem(
                    teamId: 101,
                    teamName: "New England Patriots",
                    relationType: "follow",
                    sportKey: "americanfootball_nfl",
                    logoUrl: nil,
                    source: "onboarding"
                ),
                FavoriteItem(
                    teamId: 102,
                    teamName: "Boston Celtics",
                    relationType: "follow",
                    sportKey: "basketball_nba",
                    logoUrl: nil,
                    source: "onboarding"
                ),
            ],
            pushPreferences: PushPreferences(morningDigest: true)
        )
    }

    private func renderView<V: View>(
        _ view: V,
        style: UIUserInterfaceStyle = .light,
        dynamicType: DynamicTypeSize = .large,
        width: CGFloat = 390,
        maxHeight: CGFloat = 2_000
    ) -> UIImage {
        let host = hostForMeasurement(
            view
                .environment(\.colorScheme, style == .dark ? .dark : .light)
                .environment(\.dynamicTypeSize, dynamicType),
            at: dynamicType
        )
        host.overrideUserInterfaceStyle = style
        host.view.backgroundColor = style == .dark ? UIColor.black : UIColor.systemGroupedBackground
        let fitted = host.sizeThatFits(in: CGSize(width: width, height: maxHeight))
        let height = min(maxHeight, max(600, ceil(fitted.height)))
        let frame = CGRect(x: 0, y: 0, width: width, height: height)
        host.view.frame = frame

        let scene = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first
        let window = scene.map { UIWindow(windowScene: $0) } ?? UIWindow(frame: frame)
        window.frame = frame
        window.overrideUserInterfaceStyle = style
        window.rootViewController = host
        window.isHidden = false
        window.makeKeyAndVisible()
        defer {
            window.isHidden = true
            window.rootViewController = nil
        }
        host.view.setNeedsLayout()
        host.view.layoutIfNeeded()
        RunLoop.main.run(until: Date().addingTimeInterval(0.05))
        host.view.setNeedsLayout()
        host.view.layoutIfNeeded()

        let fmt = UIGraphicsImageRendererFormat()
        fmt.scale = 2.0
        fmt.opaque = true
        return UIGraphicsImageRenderer(size: frame.size, format: fmt).image { _ in
            host.view.drawHierarchy(in: frame, afterScreenUpdates: true)
        }
    }

    private func recognizeLines(in image: UIImage) throws -> [String] {
        guard let cgImage = image.cgImage else { return [] }
        let req = VNRecognizeTextRequest()
        req.recognitionLevel = .accurate
        req.recognitionLanguages = ["en-US"]
        req.usesLanguageCorrection = false
        try VNImageRequestHandler(cgImage: cgImage, options: [:]).perform([req])
        return (req.results ?? []).compactMap { $0.topCandidates(1).first?.string }
    }

    private func writePNG(_ image: UIImage, name: String, to dir: String?) {
        guard let dir, !dir.isEmpty, let data = image.pngData() else { return }
        try? FileManager.default.createDirectory(atPath: dir, withIntermediateDirectories: true)
        try? data.write(to: URL(fileURLWithPath: dir).appendingPathComponent(name))
    }

    // 1. Existing saved preferences survive mounting PreferencesView & DeveloperToolsView17021 with zero resets.
    func testExistingSavedPreferencesPreservedWithoutReset() {
        let suite = "PreferencesProfileCleanup17021.\(UUID().uuidString)"
        let isolatedDefaults = UserDefaults(suiteName: suite)!
        let owner = makeOwnerUser()
        let reader = makeReaderUser()

        let prevGroupingKey = GroupingMachineryGate12288.storageKey(for: owner)
        let prevOverlayKey = DevSourcesOverlay11920.defaultsName(for: owner)
        let prevGrouping = UserDefaults.standard.object(forKey: prevGroupingKey)
        let prevOverlay = UserDefaults.standard.object(forKey: prevOverlayKey)
        let prevGameAlerts = UserDefaults.standard.object(forKey: GameAlertsPreference13083.enabledKey)
        let prevDailyReminder = DailyGameMorningReminder14725.shared.isEnabled
        let prevConsentRaw = UserDefaults.standard.object(forKey: TelemetryConsent.storageKey)

        defer {
            isolatedDefaults.removePersistentDomain(forName: suite)
            GroupingMachineryGate12288.setOverrideDefaultsForTesting(nil)
            GroupingMachineryGate12288.setActiveUser(nil)
            if let prevGrouping { UserDefaults.standard.set(prevGrouping, forKey: prevGroupingKey) }
            else { UserDefaults.standard.removeObject(forKey: prevGroupingKey) }
            if let prevOverlay { UserDefaults.standard.set(prevOverlay, forKey: prevOverlayKey) }
            else { UserDefaults.standard.removeObject(forKey: prevOverlayKey) }
            if let prevGameAlerts { UserDefaults.standard.set(prevGameAlerts, forKey: GameAlertsPreference13083.enabledKey) }
            else { UserDefaults.standard.removeObject(forKey: GameAlertsPreference13083.enabledKey) }
            DailyGameMorningReminder14725.shared.setEnabled(prevDailyReminder)
            if let prevConsentStr = prevConsentRaw as? String, let prevLevel = ConsentLevel(rawValue: prevConsentStr) {
                _ = TelemetryConsent.shared.set(prevLevel)
            } else {
                UserDefaults.standard.removeObject(forKey: TelemetryConsent.storageKey)
            }
        }

        // Seed owner switches ON in both isolated and standard defaults (since DeveloperToolsView17021 reads default store).
        GroupingMachineryGate12288.setSwitchEnabled(true, for: owner, defaults: isolatedDefaults)
        DevSourcesOverlay11920.setSwitchEnabled(true, for: owner, defaults: isolatedDefaults)
        XCTAssertTrue(GroupingMachineryGate12288.isSwitchEnabled(for: owner, defaults: isolatedDefaults))
        XCTAssertTrue(DevSourcesOverlay11920.isSwitchEnabled(for: owner, defaults: isolatedDefaults))
        // Non-owner still evaluates false regardless of owner's saved flag.
        XCTAssertFalse(GroupingMachineryGate12288.isSwitchEnabled(for: reader, defaults: isolatedDefaults))
        XCTAssertFalse(DevSourcesOverlay11920.isSwitchEnabled(for: reader, defaults: isolatedDefaults))

        GroupingMachineryGate12288.setSwitchEnabled(true, for: owner)
        DevSourcesOverlay11920.setSwitchEnabled(true, for: owner)
        UserDefaults.standard.set(true, forKey: GameAlertsPreference13083.enabledKey)
        DailyGameMorningReminder14725.shared.setEnabled(true)
        _ = TelemetryConsent.shared.set(.none)

        let prefs = makePopulatedPrefs()
        let ownerAuth = AuthManager(restoreOnInit: false)
        ownerAuth.user = owner
        let ownerVM = PreferencesViewModel(loadedPrefs: prefs)
        _ = renderView(
            NavigationStack {
                PreferencesView(viewModelForTest: ownerVM)
                    .environmentObject(ownerAuth)
                    .environmentObject(PinManager(defaults: isolatedDefaults, allowLegacyGuestPins: false))
            }
            .frame(width: 390)
        )
        _ = renderView(
            NavigationStack {
                DeveloperToolsView17021()
                    .environmentObject(ownerAuth)
            }
            .frame(width: 390),
            maxHeight: 900
        )

        let readerAuth = AuthManager(restoreOnInit: false)
        readerAuth.user = reader
        _ = renderView(
            NavigationStack {
                PreferencesView(loadedPrefsForTest: prefs)
                    .environmentObject(readerAuth)
                    .environmentObject(PinManager(defaults: isolatedDefaults, allowLegacyGuestPins: false))
            }
            .frame(width: 390)
        )

        XCTAssertTrue(GroupingMachineryGate12288.isSwitchEnabled(for: owner), "Grouping machinery toggle must survive move without reset")
        XCTAssertTrue(DevSourcesOverlay11920.isSwitchEnabled(for: owner), "Source breadth overlay toggle must survive move without reset")
        XCTAssertTrue(UserDefaults.standard.bool(forKey: GameAlertsPreference13083.enabledKey), "Game alerts saved preference must persist")
        XCTAssertTrue(DailyGameMorningReminder14725.shared.isEnabled, "Daily reminder saved preference must persist")
        XCTAssertEqual(TelemetryConsent.shared.level, .some(.none), "Analytics consent choice must persist")
        XCTAssertEqual(ownerVM.unifiedTeams.count, 2, "Saved teams must persist")
        XCTAssertEqual(ownerVM.interests(at: .more).count, 2, "Saved interests must persist")
        XCTAssertEqual(ownerVM.prefs?.pushPreferences?.morningDigest, true, "Morning Digest preference must persist")
    }

    // 2. Everyday reader sees clean Profile/Preferences with zero internal toggles; owner gets Developer Tools
    //    sub-screen at the bottom; light, dark, and AX5 render cleanly without truncation.
    func testReaderAndOwnerMainPreferencesAndDeveloperToolsVisibilityAndAX5() throws {
        let outDir = ProcessInfo.processInfo.environment["PROFILE_17021_RENDER_DIR"]
        let suite = "PreferencesProfileCleanup17021.Render.\(UUID().uuidString)"
        let isolatedDefaults = UserDefaults(suiteName: suite)!
        defer { isolatedDefaults.removePersistentDomain(forName: suite) }

        let prefs = makePopulatedPrefs()
        let readerAuth = AuthManager(restoreOnInit: false)
        readerAuth.user = makeReaderUser()
        let ownerAuth = AuthManager(restoreOnInit: false)
        ownerAuth.user = makeOwnerUser()

        // Reader Light & Dark
        let readerLight = renderView(
            NavigationStack {
                PreferencesView(loadedPrefsForTest: prefs)
                    .environmentObject(readerAuth)
                    .environmentObject(PinManager(defaults: isolatedDefaults, allowLegacyGuestPins: false))
            }
            .frame(width: 390),
            style: .light
        )
        let readerDark = renderView(
            NavigationStack {
                PreferencesView(loadedPrefsForTest: prefs)
                    .environmentObject(readerAuth)
                    .environmentObject(PinManager(defaults: isolatedDefaults, allowLegacyGuestPins: false))
            }
            .frame(width: 390),
            style: .dark
        )
        let readerAX5 = renderView(
            NavigationStack {
                PreferencesView(loadedPrefsForTest: prefs)
                    .environmentObject(readerAuth)
                    .environmentObject(PinManager(defaults: isolatedDefaults, allowLegacyGuestPins: false))
            }
            .frame(width: 390),
            style: .light,
            dynamicType: .accessibility5,
            maxHeight: 1_800
        )

        // Owner Light & Dark (main Preferences + Developer Tools sub-screen)
        let ownerLight = renderView(
            NavigationStack {
                PreferencesView(loadedPrefsForTest: prefs)
                    .environmentObject(ownerAuth)
                    .environmentObject(PinManager(defaults: isolatedDefaults, allowLegacyGuestPins: false))
            }
            .frame(width: 390),
            style: .light
        )
        let ownerDark = renderView(
            NavigationStack {
                PreferencesView(loadedPrefsForTest: prefs)
                    .environmentObject(ownerAuth)
                    .environmentObject(PinManager(defaults: isolatedDefaults, allowLegacyGuestPins: false))
            }
            .frame(width: 390),
            style: .dark
        )
        let devToolsOwnerLight = renderView(
            NavigationStack {
                DeveloperToolsView17021()
                    .environmentObject(ownerAuth)
            }
            .frame(width: 390),
            style: .light,
            maxHeight: 844
        )
        let devToolsOwnerDark = renderView(
            NavigationStack {
                DeveloperToolsView17021()
                    .environmentObject(ownerAuth)
            }
            .frame(width: 390),
            style: .dark,
            maxHeight: 844
        )
        let devToolsOwnerAX5 = renderView(
            NavigationStack {
                DeveloperToolsView17021()
                    .environmentObject(ownerAuth)
            }
            .frame(width: 390),
            style: .light,
            dynamicType: .accessibility5,
            maxHeight: 1_200
        )
        let devToolsReader = renderView(
            NavigationStack {
                DeveloperToolsView17021()
                    .environmentObject(readerAuth)
            }
            .frame(width: 390),
            style: .light,
            maxHeight: 844
        )

        writePNG(readerLight, name: "prefs-reader-light-390.png", to: outDir)
        writePNG(readerDark, name: "prefs-reader-dark-390.png", to: outDir)
        writePNG(ownerLight, name: "prefs-owner-light-390.png", to: outDir)
        writePNG(ownerDark, name: "prefs-owner-dark-390.png", to: outDir)
        writePNG(devToolsOwnerLight, name: "dev-tools-owner-light-390.png", to: outDir)
        writePNG(devToolsOwnerDark, name: "dev-tools-owner-dark-390.png", to: outDir)

        for (label, img) in [("reader-light", readerLight), ("reader-dark", readerDark), ("reader-ax5", readerAX5)] {
            let ocr = try recognizeLines(in: img).joined(separator: " ")
            XCTAssertTrue(ocr.localizedCaseInsensitiveContains("Your Teams"), "\(label) missing Your Teams: \(ocr)")
            XCTAssertFalse(ocr.localizedCaseInsensitiveContains("Developer Tools"), "\(label) must hide Developer Tools: \(ocr)")
            XCTAssertFalse(ocr.localizedCaseInsensitiveContains("Grouping machinery preview"), "\(label) must hide grouping toggle: \(ocr)")
            XCTAssertFalse(ocr.localizedCaseInsensitiveContains("Source breadth overlay"), "\(label) must hide source breadth toggle: \(ocr)")
            XCTAssertFalse(ocr.localizedCaseInsensitiveContains("Test Crash"), "\(label) must hide Test Crash: \(ocr)")
            XCTAssertFalse(ocr.contains("…"), "\(label) truncated text: \(ocr)")
        }

        for (label, img) in [("owner-light", ownerLight), ("owner-dark", ownerDark)] {
            let ocr = try recognizeLines(in: img).joined(separator: " ")
            XCTAssertTrue(ocr.localizedCaseInsensitiveContains("Your Teams"), "\(label) missing Your Teams: \(ocr)")
            XCTAssertTrue(ocr.localizedCaseInsensitiveContains("Developer Tools"), "\(label) missing Developer Tools link: \(ocr)")
            XCTAssertFalse(ocr.localizedCaseInsensitiveContains("Grouping machinery preview"), "\(label) must keep grouping toggle off main screen: \(ocr)")
            XCTAssertFalse(ocr.localizedCaseInsensitiveContains("Source breadth overlay"), "\(label) must keep source breadth toggle off main screen: \(ocr)")
            XCTAssertFalse(ocr.localizedCaseInsensitiveContains("Test Crash"), "\(label) must move Test Crash out of main screen: \(ocr)")
        }

        for (label, img) in [("dev-owner-light", devToolsOwnerLight), ("dev-owner-dark", devToolsOwnerDark), ("dev-owner-ax5", devToolsOwnerAX5)] {
            let ocr = try recognizeLines(in: img).joined(separator: " ")
            XCTAssertTrue(ocr.localizedCaseInsensitiveContains("Grouping machinery preview"), "\(label) missing grouping toggle: \(ocr)")
            XCTAssertTrue(ocr.localizedCaseInsensitiveContains("Source breadth overlay"), "\(label) missing source breadth toggle: \(ocr)")
            XCTAssertFalse(ocr.contains("…"), "\(label) truncated text: \(ocr)")
        }

        let readerDevOCR = try recognizeLines(in: devToolsReader).joined(separator: " ")
        XCTAssertFalse(readerDevOCR.localizedCaseInsensitiveContains("Grouping machinery preview"), "Non-owner must never see grouping toggle on DeveloperToolsView17021")
        XCTAssertFalse(readerDevOCR.localizedCaseInsensitiveContains("Source breadth overlay"), "Non-owner must never see source breadth toggle on DeveloperToolsView17021")
    }
}
