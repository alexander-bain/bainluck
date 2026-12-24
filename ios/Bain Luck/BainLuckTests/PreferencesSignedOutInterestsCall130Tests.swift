import SwiftUI
import UIKit
import UserNotifications
import Vision
import XCTest
@testable import Bain_Luck

/// Call 130 (614): When signed out, Preferences' Your Interests section renders
/// one plain explanation line and a Sign in button in place of the logged-in
/// affinity controls, matching the website wording.
@MainActor
final class PreferencesSignedOutInterestsCall130Tests: XCTestCase {

    private final class TraitContainer130: UIViewController {
        let child: UIViewController
        let customTraits: UITraitCollection

        init(child: UIViewController, traits: UITraitCollection) {
            self.child = child
            self.customTraits = traits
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
            setOverrideTraitCollection(customTraits, forChild: child)
        }
    }

    private func renderSignedOutPreferences(
        dynamicTypeSize: DynamicTypeSize,
        uiSize: UIContentSizeCategory,
        height: CGFloat
    ) async -> UIImage {
        let width: CGFloat = 390
        let view = NavigationStack {
            PreferencesView(notificationStatusReaderForTest: { .authorized })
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
        let container = TraitContainer130(child: host, traits: traits)
        let frame = CGRect(x: 0, y: 0, width: width, height: height)
        container.view.frame = frame

        let scene = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first
        let window: UIWindow = scene.map { UIWindow(windowScene: $0) } ?? UIWindow(frame: frame)
        window.frame = frame
        window.overrideUserInterfaceStyle = .light
        window.rootViewController = container
        window.isHidden = false
        window.makeKeyAndVisible()
        defer {
            window.isHidden = true
            window.rootViewController = nil
        }

        try? await Task.sleep(for: .milliseconds(120))
        container.view.setNeedsLayout()
        container.view.layoutIfNeeded()
        let fmt = UIGraphicsImageRendererFormat()
        fmt.scale = 2.0
        fmt.opaque = true
        return UIGraphicsImageRenderer(size: CGSize(width: width, height: height), format: fmt).image { _ in
            container.view.drawHierarchy(in: container.view.bounds, afterScreenUpdates: true)
        }
    }

    private func recognizeText(_ image: UIImage) throws -> String {
        guard let cg = image.cgImage else { return "" }
        let req = VNRecognizeTextRequest()
        req.recognitionLevel = .accurate
        req.usesLanguageCorrection = false
        try VNImageRequestHandler(cgImage: cg, options: [:]).perform([req])
        return (req.results ?? [])
            .compactMap { $0.topCandidates(1).first?.string }
            .joined(separator: " ")
    }

    func testSignedOutPreferencesShowsYourInterestsPlainLineAndSignInButton() async throws {
        XCTAssertEqual(
            PreferencesView.signedOutInterestsCopy14603,
            "Sign in to choose More, Less, or Hide for each sport on Discover."
        )

        let outDir = ProcessInfo.processInfo.environment["TEST_RUNNER_BL_CALL130_RENDER_DIR"]
            ?? ProcessInfo.processInfo.environment["BL_CALL130_RENDER_DIR"]

        let configs: [(DynamicTypeSize, UIContentSizeCategory, CGFloat, String)] = [
            (.large, .large, 920, "call130-prefs-signedout-default-390.png"),
            (.accessibility5, .accessibilityExtraExtraExtraLarge, 1800, "call130-prefs-signedout-ax5-390.png"),
        ]

        for (dtSize, uiSize, height, filename) in configs {
            let img = await renderSignedOutPreferences(
                dynamicTypeSize: dtSize,
                uiSize: uiSize,
                height: height
            )
            let ocr = try recognizeText(img)
            XCTAssertTrue(ocr.contains("Your Interests"), "Missing Your Interests heading [\(filename)]: \(ocr)")
            XCTAssertTrue(
                ocr.localizedCaseInsensitiveContains("Sign in to choose More, Less, or Hide"),
                "Missing signed-out explanation copy [\(filename)]: \(ocr)"
            )
            XCTAssertTrue(
                ocr.localizedCaseInsensitiveContains("Sign in"),
                "Missing Sign in button [\(filename)]: \(ocr)"
            )
            XCTAssertFalse(
                ocr.contains("Fine-tune") || ocr.contains("Football") || ocr.contains("Basketball"),
                "Signed-out Preferences must not show affinity picker rows [\(filename)]: \(ocr)"
            )

            if let outDir, !outDir.isEmpty {
                let dir = URL(fileURLWithPath: outDir, isDirectory: true)
                try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
                try XCTUnwrap(img.pngData()).write(to: dir.appendingPathComponent(filename))
            }
        }
    }
}
