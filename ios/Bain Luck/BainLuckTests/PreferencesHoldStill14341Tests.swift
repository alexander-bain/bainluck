import SwiftUI
import UIKit
import UserNotifications
import Vision
import XCTest
@testable import Bain_Luck

@MainActor
final class PreferencesHoldStill14341Tests: XCTestCase {

    private final class TraitContainer14341: UIViewController {
        let child: UIViewController
        let traits: UITraitCollection

        init(child: UIViewController, traits: UITraitCollection) {
            self.child = child
            self.traits = traits
            super.init(nibName: nil, bundle: nil)
        }

        required init?(coder: NSCoder) { fatalError("unused") }

        override func viewDidLoad() {
            super.viewDidLoad()
            addChild(child)
            child.view.frame = view.bounds
            child.view.autoresizingMask = [.flexibleWidth, .flexibleHeight]
            view.addSubview(child.view)
            child.didMove(toParent: self)
            setOverrideTraitCollection(traits, forChild: child)
        }
    }

    private struct TextObservation14341 {
        let text: String
        let topPt: CGFloat
    }

    private func makeHostedPreferences(
        dynamicTypeSize: DynamicTypeSize = .large,
        height: CGFloat = 920,
        notificationStatusReader: @escaping @Sendable () async -> UNAuthorizationStatus = { .denied }
    ) -> (UIWindow, TraitContainer14341) {
        let width: CGFloat = 390
        let uiSize: UIContentSizeCategory = dynamicTypeSize == .xxxLarge ? .extraExtraExtraLarge : .large

        let view = NavigationStack {
            PreferencesView(notificationStatusReaderForTest: notificationStatusReader)
        }
        .frame(width: width, height: height, alignment: .topLeading)
        .background(Color(UIColor.systemGroupedBackground))
        .environment(\.horizontalSizeClass, .compact)
        .environment(\.colorScheme, .light)
        .environment(\.dynamicTypeSize, dynamicTypeSize)
        .environmentObject(AuthManager(restoreOnInit: false))
        .environmentObject(PinManager(defaults: .standard, allowLegacyGuestPins: false))

        let host = hostForMeasurement(view, at: dynamicTypeSize)
        let traits = UITraitCollection(traitsFrom: [
            UITraitCollection(horizontalSizeClass: .compact),
            UITraitCollection(userInterfaceStyle: .light),
            UITraitCollection(preferredContentSizeCategory: uiSize),
        ])
        let container = TraitContainer14341(child: host, traits: traits)
        let frame = CGRect(x: 0, y: 0, width: width, height: height)
        container.view.frame = frame

        let scene = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first
        let window: UIWindow = scene.map { UIWindow(windowScene: $0) } ?? UIWindow(frame: frame)
        window.frame = frame
        window.overrideUserInterfaceStyle = .light
        window.rootViewController = container
        window.isHidden = false
        window.makeKeyAndVisible()
        container.view.setNeedsLayout()
        container.view.layoutIfNeeded()
        return (window, container)
    }

    private func snapshot(_ container: UIViewController, height: CGFloat = 920) -> UIImage {
        container.view.setNeedsLayout()
        container.view.layoutIfNeeded()
        let fmt = UIGraphicsImageRendererFormat()
        fmt.scale = 2.0
        fmt.opaque = true
        return UIGraphicsImageRenderer(size: CGSize(width: 390, height: height), format: fmt).image { _ in
            container.view.drawHierarchy(in: container.view.bounds, afterScreenUpdates: true)
        }
    }

    private func ocrObservations(_ image: UIImage, heightPt: CGFloat = 920) throws -> [TextObservation14341] {
        guard let cg = image.cgImage else { return [] }
        let req = VNRecognizeTextRequest()
        req.recognitionLevel = .accurate
        req.usesLanguageCorrection = false
        try VNImageRequestHandler(cgImage: cg, options: [:]).perform([req])
        return (req.results ?? []).compactMap { obs in
            guard let text = obs.topCandidates(1).first?.string else { return nil }
            let topPt = (1.0 - obs.boundingBox.maxY) * heightPt
            return TextObservation14341(text: text, topPt: topPt)
        }
    }

    private func topY(containing needle: String, in observations: [TextObservation14341]) -> CGFloat? {
        observations.first { $0.text.localizedCaseInsensitiveContains(needle) }?.topPt
    }

    func testDeniedNotificationStatusCachedFromAppLifecycleHoldsAppAndPrivacyStillAtZeroAndOneSecond() async throws {
        let prevEnabled = UserDefaults.standard.object(forKey: GameAlertsPreference13083.enabledKey)
        let cachedKey = "bainluck_last_known_notification_auth_status_v1"
        let prevAuth = UserDefaults.standard.object(forKey: cachedKey)
        let prevCachedEnum = NotificationManager.shared.cachedAuthorizationStatus

        defer {
            if let prevEnabled {
                UserDefaults.standard.set(prevEnabled, forKey: GameAlertsPreference13083.enabledKey)
            } else {
                UserDefaults.standard.removeObject(forKey: GameAlertsPreference13083.enabledKey)
            }
            if let prevAuth {
                UserDefaults.standard.set(prevAuth, forKey: cachedKey)
            } else {
                UserDefaults.standard.removeObject(forKey: cachedKey)
            }
            NotificationManager.shared.recordAuthorizationStatus(prevCachedEnum)
        }

        for (size, tag, h) in [
            (DynamicTypeSize.large, "default", CGFloat(920)),
            (DynamicTypeSize.xxxLarge, "xxxl", CGFloat(1220)),
        ] {
            GameAlertsPreference13083.shared.setEnabled(true)
            NotificationManager.shared.recordAuthorizationStatus(.denied)
            XCTAssertEqual(NotificationManager.shared.cachedAuthorizationStatus, .denied)

            let (window, container) = makeHostedPreferences(dynamicTypeSize: size, height: h)
            defer {
                window.isHidden = true
                window.rootViewController = nil
            }

            try? await Task.sleep(for: .milliseconds(50))
            let img0 = snapshot(container, height: h)
            let obs0 = try ocrObservations(img0, heightPt: h)
            let t0Text = obs0.map { $0.text }.joined(separator: " ")
            XCTAssertTrue(
                t0Text.localizedCaseInsensitiveContains("open Settings"),
                "Frame 0 must already show denied Settings banner from cached status [\(tag)]: \(t0Text)"
            )
            let appY0 = try XCTUnwrap(topY(containing: "App Icon", in: obs0), "Missing App Icon at t=0 [\(tag)] in \(obs0.map { $0.text })")
            let privacyY0 = try XCTUnwrap(topY(containing: "Privacy", in: obs0), "Missing Privacy at t=0 [\(tag)]")

            try? await Task.sleep(for: .milliseconds(900))
            let img1 = snapshot(container, height: h)
            let obs1 = try ocrObservations(img1, heightPt: h)
            let appY1 = try XCTUnwrap(topY(containing: "App Icon", in: obs1), "Missing App Icon at t=1s [\(tag)]")
            let privacyY1 = try XCTUnwrap(topY(containing: "Privacy", in: obs1), "Missing Privacy at t=1s [\(tag)]")

            XCTAssertLessThanOrEqual(abs(appY1 - appY0), 1.0, "App Icon shifted by \(abs(appY1 - appY0))pt [\(tag)]")
            XCTAssertLessThanOrEqual(abs(privacyY1 - privacyY0), 1.0, "Privacy shifted by \(abs(privacyY1 - privacyY0))pt [\(tag)]")

            if let outDir = ProcessInfo.processInfo.environment["TEST_RUNNER_BL_14341_PREFS_RENDER_DIR"]
                ?? ProcessInfo.processInfo.environment["BL_14341_PREFS_RENDER_DIR"], !outDir.isEmpty {
                let dir = URL(fileURLWithPath: outDir, isDirectory: true)
                try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
                try XCTUnwrap(img1.pngData()).write(to: dir.appendingPathComponent("prefs-after-\(tag)-390.png"))
            }
        }
    }

    func testStaleDeniedCacheClearsBannerWhenFreshOSStatusIsAuthorized() async throws {
        let prevEnabled = UserDefaults.standard.object(forKey: GameAlertsPreference13083.enabledKey)
        let cachedKey = "bainluck_last_known_notification_auth_status_v1"
        let prevAuth = UserDefaults.standard.object(forKey: cachedKey)
        let prevCachedEnum = NotificationManager.shared.cachedAuthorizationStatus

        defer {
            if let prevEnabled {
                UserDefaults.standard.set(prevEnabled, forKey: GameAlertsPreference13083.enabledKey)
            } else {
                UserDefaults.standard.removeObject(forKey: GameAlertsPreference13083.enabledKey)
            }
            if let prevAuth {
                UserDefaults.standard.set(prevAuth, forKey: cachedKey)
            } else {
                UserDefaults.standard.removeObject(forKey: cachedKey)
            }
            NotificationManager.shared.recordAuthorizationStatus(prevCachedEnum)
        }

        GameAlertsPreference13083.shared.setEnabled(true)
        NotificationManager.shared.recordAuthorizationStatus(.denied)

        let (window, container) = makeHostedPreferences(
            dynamicTypeSize: .large,
            height: 920,
            notificationStatusReader: {
                try? await Task.sleep(for: .milliseconds(150))
                return .authorized
            }
        )
        defer {
            window.isHidden = true
            window.rootViewController = nil
        }

        try? await Task.sleep(for: .milliseconds(40))
        let obs0 = try ocrObservations(snapshot(container, height: 920), heightPt: 920)
        let t0Text = obs0.map { $0.text }.joined(separator: " ")
        XCTAssertTrue(
            t0Text.localizedCaseInsensitiveContains("open Settings"),
            "Frame 0 should reflect seeded .denied cache before fresh status resolves: \(t0Text)"
        )

        var cleared = false
        for _ in 0..<20 {
            try? await Task.sleep(for: .milliseconds(100))
            let obs = try ocrObservations(snapshot(container, height: 920), heightPt: 920)
            let text = obs.map { $0.text }.joined(separator: " ")
            if !text.localizedCaseInsensitiveContains("open Settings") {
                cleared = true
                break
            }
        }
        XCTAssertTrue(cleared, "Stale .denied Settings banner must clear when fresh OS status is .authorized")
    }
}
