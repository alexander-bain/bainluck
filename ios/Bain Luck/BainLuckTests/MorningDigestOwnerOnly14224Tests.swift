import SwiftUI
import UIKit
import Vision
import XCTest
@testable import Bain_Luck

/// Decision 532: A (#14224) — Morning Digest switch shows ONLY to the owner account
/// (`GroupingMachineryGate12288.isOwnerUser`) until the digest is rebuilt.
///
/// Guards both directions:
/// 1. Signed-in owner sees `"Morning Digest"` in Preferences.
/// 2. Signed-in non-owner (including non-owner family/admin email) and signed-out
///    readers never see `"Morning Digest"` in Preferences, while `"Notifications"`
///    and `"Game alerts"` stay visible (proving the section itself is rendered).
@MainActor
final class MorningDigestOwnerOnly14224Tests: XCTestCase {

    override func setUp() {
        super.setUp()
        GroupingMachineryGate12288.setOverrideDefaultsForTesting(nil)
        GroupingMachineryGate12288.setActiveUser(nil)
    }

    override func tearDown() {
        GroupingMachineryGate12288.setOverrideDefaultsForTesting(nil)
        GroupingMachineryGate12288.setActiveUser(nil)
        super.tearDown()
    }

    // MARK: - Helpers

    private func samplePrefs() throws -> PreferencesResponse {
        let json = """
        {
          "home_location": null,
          "sport_affinities": {"nfl": 1.0, "nba": 0.75},
          "onboarding_completed": true,
          "favorites": [],
          "push_preferences": {
            "daily_challenge": true,
            "big_moves": true,
            "morning_digest": true
          }
        }
        """
        let dec = JSONDecoder()
        dec.keyDecodingStrategy = .convertFromSnakeCase
        return try dec.decode(PreferencesResponse.self, from: Data(json.utf8))
    }

    private func renderPreferences(
        user: AuthUser?,
        prefs: PreferencesResponse,
        style: UIUserInterfaceStyle = .light
    ) -> UIImage {
        let auth = AuthManager(restoreOnInit: false)
        auth.user = user
        let view = NavigationStack {
            PreferencesView(loadedPrefsForTest: prefs)
                .environmentObject(auth)
        }
        .frame(width: 390)

        let viewportHeight: CGFloat = 1_400
        let host = hostForMeasurement(view, at: .large)
        host.safeAreaRegions = []
        host.overrideUserInterfaceStyle = style

        let targetSize = CGSize(width: 390, height: viewportHeight)
        host.view.frame = CGRect(origin: .zero, size: targetSize)

        let window: UIWindow
        if let scene = UIApplication.shared.connectedScenes.compactMap({ $0 as? UIWindowScene }).first {
            window = UIWindow(windowScene: scene)
        } else {
            window = UIWindow(frame: host.view.frame)
        }
        window.frame = host.view.frame
        window.overrideUserInterfaceStyle = style
        window.rootViewController = host
        window.isHidden = false
        defer {
            window.isHidden = true
            window.rootViewController = nil
        }

        let deadline = Date().addingTimeInterval(0.25)
        repeat {
            host.view.setNeedsLayout()
            host.view.layoutIfNeeded()
            RunLoop.current.run(until: Date().addingTimeInterval(0.015))
        } while Date() < deadline

        host.view.frame = CGRect(origin: .zero, size: targetSize)
        window.frame = host.view.frame
        host.view.layoutIfNeeded()

        func findScrollView(in root: UIView) -> UIScrollView? {
            if let scroll = root as? UIScrollView, scroll.contentSize.height > scroll.bounds.height {
                return scroll
            }
            for child in root.subviews {
                if let found = findScrollView(in: child) { return found }
            }
            return nil
        }

        let fmt = UIGraphicsImageRendererFormat()
        fmt.scale = 2.0

        func snapshotViewport() -> UIImage {
            UIGraphicsImageRenderer(bounds: host.view.bounds, format: fmt).image { _ in
                _ = host.view.drawHierarchy(in: host.view.bounds, afterScreenUpdates: true)
            }
        }

        guard let scrollView = findScrollView(in: host.view) else {
            return snapshotViewport()
        }

        let minOffset = -scrollView.adjustedContentInset.top
        let maxOffset = max(minOffset, scrollView.contentSize.height - scrollView.bounds.height + scrollView.adjustedContentInset.bottom)
        let totalHeight = max(viewportHeight, scrollView.contentSize.height + scrollView.adjustedContentInset.top + 120)
        var slices: [(offset: CGFloat, image: UIImage)] = []
        var y: CGFloat = minOffset
        while true {
            scrollView.setContentOffset(CGPoint(x: 0, y: y), animated: false)
            host.view.setNeedsLayout()
            host.view.layoutIfNeeded()
            RunLoop.current.run(until: Date().addingTimeInterval(0.05))
            slices.append((y - minOffset, snapshotViewport()))
            if y >= maxOffset - 1 { break }
            y = min(maxOffset, y + viewportHeight - 240)
        }

        let stitchedSize = CGSize(width: 390, height: totalHeight)
        return UIGraphicsImageRenderer(size: stitchedSize, format: fmt).image { _ in
            for slice in slices {
                slice.image.draw(at: CGPoint(x: 0, y: slice.offset))
            }
        }
    }

    private func recognizeStrings(in cgImage: CGImage) throws -> [String] {
        var output: [String] = []
        let sliceHeight = 900
        let stride = 780
        var y = 0
        while y < cgImage.height {
            let h = min(sliceHeight, cgImage.height - y)
            let rect = CGRect(x: 0, y: y, width: cgImage.width, height: h)
            guard let band = cgImage.cropping(to: rect) else { break }
            let request = VNRecognizeTextRequest { req, _ in
                let observations = (req.results as? [VNRecognizedTextObservation]) ?? []
                output.append(contentsOf: observations.compactMap { $0.topCandidates(1).first?.string })
            }
            request.recognitionLevel = .accurate
            request.usesLanguageCorrection = false
            let handler = VNImageRequestHandler(cgImage: band, options: [:])
            try handler.perform([request])
            if y + sliceHeight >= cgImage.height { break }
            y += stride
        }
        return output
    }

    // MARK: - Visibility Gate Unit Proof (Both Directions)

    func testMorningDigestVisibilityGate14224() {
        let owner = AuthUser(
            id: GroupingMachineryGate12288.ownerUserId,
            email: "alex.bain@bainluck.com",
            displayName: "Owner",
            photoUrl: nil,
            onboardingCompleted: true,
            createdAt: nil
        )
        let nonOwner = AuthUser(
            id: 99_999,
            email: "reader@example.com",
            displayName: "Jamie Reader",
            photoUrl: nil,
            onboardingCompleted: true,
            createdAt: nil
        )
        let nonOwnerFamilyAdmin = AuthUser(
            id: 999,
            email: "olivercbain@gmail.com",
            displayName: "Family Member",
            photoUrl: nil,
            onboardingCompleted: true,
            createdAt: nil
        )

        XCTAssertTrue(
            PreferencesView.shouldShowMorningDigestRow14224(isAuthenticated: true, user: owner),
            "Signed-in owner must see the Morning Digest switch"
        )
        XCTAssertFalse(
            PreferencesView.shouldShowMorningDigestRow14224(isAuthenticated: false, user: owner),
            "Unauthenticated state must never show Morning Digest"
        )
        XCTAssertFalse(
            PreferencesView.shouldShowMorningDigestRow14224(isAuthenticated: true, user: nonOwner),
            "Signed-in non-owner must never see Morning Digest"
        )
        XCTAssertFalse(
            PreferencesView.shouldShowMorningDigestRow14224(isAuthenticated: true, user: nonOwnerFamilyAdmin),
            "Signed-in non-owner admin/family account must never see Morning Digest"
        )
        XCTAssertFalse(
            PreferencesView.shouldShowMorningDigestRow14224(isAuthenticated: true, user: nil),
            "Nil user must never see Morning Digest"
        )
        XCTAssertFalse(
            PreferencesView.shouldShowMorningDigestRow14224(isAuthenticated: false, user: nil),
            "Signed-out reader must never see Morning Digest"
        )
    }

    // MARK: - Rendered Preferences OCR Proof (Both Directions + Optional 390 Capture)

    func testRenderedPreferencesShowsMorningDigestOnlyForOwner14224() throws {
        let prefs = try samplePrefs()

        let nonOwner = AuthUser(
            id: 99_999,
            email: "reader@example.com",
            displayName: "Jamie Reader",
            photoUrl: nil,
            onboardingCompleted: true,
            createdAt: nil
        )
        let nonOwnerFamilyAdmin = AuthUser(
            id: 999,
            email: "olivercbain@gmail.com",
            displayName: "Oliver Bain",
            photoUrl: nil,
            onboardingCompleted: true,
            createdAt: nil
        )
        let owner = AuthUser(
            id: GroupingMachineryGate12288.ownerUserId,
            email: "alex.bain@bainluck.com",
            displayName: "Alex Bain",
            photoUrl: nil,
            onboardingCompleted: true,
            createdAt: nil
        )

        // 1. Signed-in non-owner (Light + Dark, plus optional PNG captures)
        for (schemeName, style) in [("light", UIUserInterfaceStyle.light), ("dark", UIUserInterfaceStyle.dark)] {
            let img = renderPreferences(user: nonOwner, prefs: prefs, style: style)
            let ocr = try recognizeStrings(in: XCTUnwrap(img.cgImage)).joined(separator: " | ")

            XCTAssertTrue(ocr.contains("Jamie Reader"), "\(schemeName) non-owner Preferences missing profile header: \(ocr)")
            XCTAssertTrue(ocr.contains("Notifications"), "\(schemeName) non-owner Preferences missing Notifications section: \(ocr)")
            XCTAssertTrue(ocr.contains("Game alerts"), "\(schemeName) non-owner Preferences missing Game alerts row: \(ocr)")
            XCTAssertTrue(ocr.contains("Privacy"), "\(schemeName) non-owner Preferences clipped before Privacy: \(ocr)")

            XCTAssertFalse(
                ocr.localizedCaseInsensitiveContains("Morning Digest"),
                "\(schemeName) non-owner signed-in Preferences must NOT show Morning Digest: \(ocr)"
            )
            XCTAssertFalse(
                ocr.localizedCaseInsensitiveContains("most interesting odds moves"),
                "\(schemeName) non-owner signed-in Preferences must NOT show Morning Digest subtitle: \(ocr)"
            )

            if let dir = ProcessInfo.processInfo.environment["CAPTURE_14224_DIR"], !dir.isEmpty {
                try FileManager.default.createDirectory(atPath: dir, withIntermediateDirectories: true)
                let url = URL(fileURLWithPath: dir).appendingPathComponent("14224-prefs-nonowner-\(schemeName)-390.png")
                try XCTUnwrap(img.pngData()).write(to: url)
            }
        }

        // 2. Signed-in non-owner family/admin account
        let familyImg = renderPreferences(user: nonOwnerFamilyAdmin, prefs: prefs)
        let familyOCR = try recognizeStrings(in: XCTUnwrap(familyImg.cgImage)).joined(separator: " | ")
        XCTAssertTrue(familyOCR.contains("Notifications"), "Non-owner family Preferences missing Notifications: \(familyOCR)")
        XCTAssertTrue(familyOCR.contains("Game alerts"), "Non-owner family Preferences missing Game alerts: \(familyOCR)")
        XCTAssertTrue(familyOCR.contains("Privacy"), "Non-owner family Preferences clipped before Privacy: \(familyOCR)")
        XCTAssertFalse(
            familyOCR.localizedCaseInsensitiveContains("Morning Digest"),
            "Non-owner family account must NOT see Morning Digest: \(familyOCR)"
        )

        // 3. Signed-out reader
        let signedOutImg = renderPreferences(user: nil, prefs: prefs)
        let signedOutOCR = try recognizeStrings(in: XCTUnwrap(signedOutImg.cgImage)).joined(separator: " | ")
        XCTAssertTrue(signedOutOCR.contains("Notifications"), "Signed-out Preferences missing Notifications: \(signedOutOCR)")
        XCTAssertTrue(signedOutOCR.contains("Game alerts"), "Signed-out Preferences missing Game alerts: \(signedOutOCR)")
        XCTAssertTrue(signedOutOCR.contains("Privacy"), "Signed-out Preferences clipped before Privacy: \(signedOutOCR)")
        XCTAssertFalse(
            signedOutOCR.localizedCaseInsensitiveContains("Morning Digest"),
            "Signed-out reader must NOT see Morning Digest: \(signedOutOCR)"
        )

        // 4. Signed-in owner account
        let ownerImg = renderPreferences(user: owner, prefs: prefs)
        let ownerOCR = try recognizeStrings(in: XCTUnwrap(ownerImg.cgImage)).joined(separator: " | ")
        XCTAssertTrue(ownerOCR.contains("Notifications"), "Owner Preferences missing Notifications: \(ownerOCR)")
        XCTAssertTrue(ownerOCR.contains("Game alerts"), "Owner Preferences missing Game alerts: \(ownerOCR)")
        XCTAssertTrue(
            ownerOCR.contains("Morning Digest"),
            "Signed-in owner MUST still see Morning Digest in Preferences: \(ownerOCR)"
        )
    }
}
