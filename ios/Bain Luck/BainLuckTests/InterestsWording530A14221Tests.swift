#if canImport(UIKit)
import SwiftUI
import UIKit
import Vision
import XCTest
@testable import Bain_Luck

/// Decision 530: A (#14221) spells out all four choices in Settings → Your Interests
/// under one dark sentence. Decision 548: A (#14346) names them for what they do
/// ("More", "Normal", "Less", "Hide"), and the sentence is now
/// "How much of each you see on Discover."
///
/// Done-when #3: pins the exact words and captures 390pt Simulator sheets in
/// Light and Dark at default (.large) and largest accessibility (.accessibility5)
/// text sizes with Vision OCR proving no cutoff or hyphen-break.
@MainActor
final class InterestsWording530A14221Tests: XCTestCase {

    func testCopyAndSpelledOutChoicesMatchDecision548A() {
        XCTAssertEqual(
            PreferencesView.interestsExplanationCopy14221,
            "How much of each you see on Discover."
        )
        XCTAssertEqual(
            AffinityLevel.allCases.map(\.label),
            ["More", "Normal", "Less", "Hide"]
        )
    }

    private func samplePrefs() throws -> PreferencesResponse {
        let json = """
        {
          "home_location": null,
          "sport_affinities": {
            "nfl": 1.0,
            "college_football": 0.3,
            "nba": 0.1,
            "college_basketball": 0.0,
            "entertainment": 1.0
          },
          "onboarding_completed": true,
          "favorites": [],
          "push_preferences": {
            "daily_challenge": true,
            "big_moves": true,
            "morning_digest": false
          }
        }
        """
        let dec = JSONDecoder()
        dec.keyDecodingStrategy = .convertFromSnakeCase
        return try dec.decode(PreferencesResponse.self, from: Data(json.utf8))
    }

    private func uiCategory(for size: DynamicTypeSize) -> UIContentSizeCategory {
        switch size {
        case .accessibility5: .accessibilityExtraExtraExtraLarge
        default: .large
        }
    }

    private func firstScrollView14881(in view: UIView) -> UIScrollView? {
        if let scrollView = view as? UIScrollView { return scrollView }
        for subview in view.subviews {
            if let found = firstScrollView14881(in: subview) { return found }
        }
        return nil
    }

    private func renderTallPreferences(
        prefs: PreferencesResponse,
        scheme: ColorScheme,
        dynamicTypeSize: DynamicTypeSize
    ) -> UIImage {
        let auth = AuthManager(restoreOnInit: false)
        let width: CGFloat = 390
        let initialHeight: CGFloat = dynamicTypeSize.isAccessibilitySize ? 2_200 : 1_500
        let uiStyle: UIUserInterfaceStyle = scheme == .dark ? .dark : .light

        let view = NavigationStack {
            PreferencesView(loadedPrefsForTest: prefs, showEveryInterestForTest: true)
                .environmentObject(auth)
        }
        .environment(\.colorScheme, scheme)
        .environment(\.horizontalSizeClass, .compact)

        let host = hostForMeasurement(view, at: dynamicTypeSize)
        host.safeAreaRegions = []
        host.additionalSafeAreaInsets = .zero
        host.overrideUserInterfaceStyle = uiStyle
        host.traitOverrides.horizontalSizeClass = .compact
        host.view.traitOverrides.preferredContentSizeCategory = uiCategory(for: dynamicTypeSize)
        host.view.frame = CGRect(x: 0, y: 0, width: width, height: initialHeight)

        let window: UIWindow
        if let scene = UIApplication.shared.connectedScenes.compactMap({ $0 as? UIWindowScene }).first {
            window = UIWindow(windowScene: scene)
        } else {
            window = UIWindow(frame: host.view.frame)
        }
        window.frame = host.view.frame
        window.overrideUserInterfaceStyle = uiStyle
        window.rootViewController = host
        window.isHidden = false
        defer {
            window.isHidden = true
            window.rootViewController = nil
        }

        let deadline = Date().addingTimeInterval(0.30)
        repeat {
            host.view.setNeedsLayout()
            host.view.layoutIfNeeded()
            RunLoop.current.run(until: Date().addingTimeInterval(0.015))
        } while Date() < deadline

        let measuredScrollHeight = firstScrollView14881(in: host.view)?.contentSize.height ?? 0
        let measuredFitHeight = host.sizeThatFits(in: CGSize(width: width, height: 6_000)).height
        let fullHeight = min(max(initialHeight, ceil(max(measuredScrollHeight, measuredFitHeight)) + 120), 6_000)
        host.view.frame = CGRect(x: 0, y: 0, width: width, height: fullHeight)
        window.frame = host.view.frame
        let resizeDeadline = Date().addingTimeInterval(0.12)
        repeat {
            host.view.setNeedsLayout()
            host.view.layoutIfNeeded()
            RunLoop.current.run(until: Date().addingTimeInterval(0.015))
        } while Date() < resizeDeadline

        let fmt = UIGraphicsImageRendererFormat()
        fmt.scale = 2.0
        fmt.opaque = true
        return UIGraphicsImageRenderer(bounds: host.view.bounds, format: fmt).image { ctx in
            let bg: UIColor = scheme == .dark ? .black : .systemGroupedBackground
            bg.setFill()
            ctx.fill(host.view.bounds)
            if !host.view.drawHierarchy(in: host.view.bounds, afterScreenUpdates: true) {
                host.view.layer.render(in: ctx.cgContext)
            }
        }
    }

    private func cropAroundYourInterests(_ full: UIImage, dynamicTypeSize: DynamicTypeSize) throws -> UIImage {
        let cg = try XCTUnwrap(full.cgImage)
        let sliceHeight = 900
        let stride = 780
        var headerTopPx: Int?
        var y = 0
        while y < cg.height && headerTopPx == nil {
            let h = min(sliceHeight, cg.height - y)
            let rect = CGRect(x: 0, y: y, width: cg.width, height: h)
            guard let band = cg.cropping(to: rect) else { break }
            var hitY: Int?
            let request = VNRecognizeTextRequest { req, _ in
                let observations = (req.results as? [VNRecognizedTextObservation]) ?? []
                for obs in observations {
                    if let text = obs.topCandidates(1).first?.string,
                       text.localizedCaseInsensitiveContains("Your Interests") {
                        // Vision boundingBox origin is bottom-left normalized in the band.
                        let bandTopPx = y + Int((1.0 - obs.boundingBox.maxY) * CGFloat(h))
                        hitY = bandTopPx
                        break
                    }
                }
            }
            request.recognitionLevel = .accurate
            request.usesLanguageCorrection = false
            try VNImageRequestHandler(cgImage: band, options: [:]).perform([request])
            if let hitY {
                headerTopPx = max(0, hitY - 28)
            }
            if y + sliceHeight >= cg.height { break }
            y += stride
        }

        let startY = headerTopPx ?? 0
        let cropHeightPx = min(cg.height - startY, dynamicTypeSize.isAccessibilitySize ? 2_800 : 1_680)
        let cropped = try XCTUnwrap(
            cg.cropping(to: CGRect(x: 0, y: startY, width: cg.width, height: cropHeightPx))
        )
        return UIImage(cgImage: cropped, scale: full.scale, orientation: .up)
    }

    private func recognizeStrings(in cgImage: CGImage) throws -> [String] {
        var output: [String] = []
        let request = VNRecognizeTextRequest { req, _ in
            let observations = (req.results as? [VNRecognizedTextObservation]) ?? []
            output.append(contentsOf: observations.compactMap { $0.topCandidates(1).first?.string })
        }
        request.recognitionLevel = .accurate
        request.usesLanguageCorrection = false
        try VNImageRequestHandler(cgImage: cgImage, options: [:]).perform([request])
        return output
    }

    func testYourInterestsRenderedSheets390LightDarkDefaultAndAX5() throws {
        let prefs = try samplePrefs()
        let outDirPath = ProcessInfo.processInfo.environment["TEST_RUNNER_CAPTURE_14221_DIR"]
            ?? ProcessInfo.processInfo.environment["CAPTURE_14221_DIR"]
        if let outDirPath, !outDirPath.isEmpty {
            try FileManager.default.createDirectory(atPath: outDirPath, withIntermediateDirectories: true)
        }

        let variants: [(filename: String, scheme: ColorScheme, dt: DynamicTypeSize)] = [
            ("light-large.png", .light, .large),
            ("dark-large.png", .dark, .large),
            ("light-ax5.png", .light, .accessibility5),
            ("dark-ax5.png", .dark, .accessibility5),
        ]

        for variant in variants {
            let full = renderTallPreferences(
                prefs: prefs,
                scheme: variant.scheme,
                dynamicTypeSize: variant.dt
            )
            let img = try cropAroundYourInterests(full, dynamicTypeSize: variant.dt)
            let cg = try XCTUnwrap(img.cgImage)
            let recognized = try recognizeStrings(in: cg)
                .joined(separator: " ")
                .replacingOccurrences(of: #"\s+"#, with: " ", options: .regularExpression)

            if variant.dt.isAccessibilitySize {
                XCTAssertTrue(
                    recognized.localizedCaseInsensitiveContains("Your")
                        && recognized.localizedCaseInsensitiveContains("Interests"),
                    "\(variant.filename) missing 'Your' / 'Interests': \(recognized)"
                )
                XCTAssertTrue(
                    recognized.localizedCaseInsensitiveContains("Follow your teams"),
                    "\(variant.filename) missing 'Follow your teams': \(recognized)"
                )
            } else {
                XCTAssertTrue(
                    recognized.localizedCaseInsensitiveContains("Your Interests"),
                    "\(variant.filename) missing 'Your Interests': \(recognized)"
                )
            }

            for needle in [
                "How much of each you see on Discover",
                "Fine-tune",
                "More",
                "Normal",
                "Less",
                "Hide",
                "College",
                "Football",
            ] {
                XCTAssertTrue(
                    recognized.localizedCaseInsensitiveContains(needle),
                    "\(variant.filename) missing '\(needle)': \(recognized)"
                )
            }
            if variant.dt == .large {
                XCTAssertTrue(
                    recognized.localizedCaseInsensitiveContains("Basketball"),
                    "\(variant.filename) missing 'Basketball': \(recognized)"
                )
            }

            for forbidden in [
                "More or less of a whole category",
                "Nothing is hidden",
                "Love it",
                "Big moments",
                "If wild",
                "Col-",
                "Basket-",
                "Foot-",
                "…",
            ] {
                XCTAssertFalse(
                    recognized.localizedCaseInsensitiveContains(forbidden),
                    "\(variant.filename) unexpectedly contained '\(forbidden)': \(recognized)"
                )
            }

            if let outDirPath, !outDirPath.isEmpty, let png = img.pngData() {
                let url = URL(fileURLWithPath: outDirPath).appendingPathComponent(variant.filename)
                try png.write(to: url)
            }
        }
    }
}
#endif
