import SwiftUI
#if canImport(UIKit)
import UIKit
import Vision
#endif
import XCTest
@testable import Bain_Luck

/// #14772 / Job 8: Regression tests for the three reader-visible faults (#14825, #14826, #14827).
@MainActor
final class ThreeReaderFaults14772Job8Tests: XCTestCase {

    // MARK: - #14825: "Your Interests" heading never truncates at 320pt AX5 (Light & Dark)

    #if os(iOS)
    func testPreferencesYourInterestsHeaderDoesNotTruncateAt320ptAX5LightAndDark() throws {
        for style in [UIUserInterfaceStyle.light, UIUserInterfaceStyle.dark] {
            let colorScheme: ColorScheme = style == .dark ? .dark : .light
            let header = PreferencesView.signedOutInterestsHeaderForTesting()
                .padding(.vertical, 12)
                .frame(width: 320, alignment: .leading)
                .background(Color.pageBackground)
                .environment(\.colorScheme, colorScheme)
                .environment(\.dynamicTypeSize, .accessibility5)

            let host = hostForMeasurement(header, at: .accessibility5)
            let frame = CGRect(x: 0, y: 0, width: 320, height: 220)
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

            let fmt = UIGraphicsImageRendererFormat()
            fmt.scale = 2.0
            fmt.opaque = true
            let img = UIGraphicsImageRenderer(size: frame.size, format: fmt).image { _ in
                _ = host.view.drawHierarchy(in: host.view.bounds, afterScreenUpdates: true)
            }

            let cg = try XCTUnwrap(img.cgImage)
            let req = VNRecognizeTextRequest()
            req.recognitionLevel = .accurate
            req.usesLanguageCorrection = false
            try VNImageRequestHandler(cgImage: cg, options: [:]).perform([req])
            let text = (req.results ?? [])
                .compactMap { $0.topCandidates(1).first?.string }
                .joined(separator: " ")

            XCTAssertTrue(text.contains("Your"), "Missing 'Your' in [\(style)]: \(text)")
            XCTAssertTrue(text.contains("Interests"), "Missing full 'Interests' in [\(style)]: \(text)")
            XCTAssertFalse(text.contains("…"), "Header truncated in [\(style)]: \(text)")
        }
    }
    #endif

    // MARK: - #14827: Collapsed family keyboard routes match the 4 visible rows

    func testSearchFamilyKeyboardRoutesMatchDisplayedFourRows() throws {
        let json = """
        {
            "family_key": "nba_mvp",
            "label": "NBA MVP",
            "headline": { "id": 100, "name": "NBA MVP Winner" },
            "members": [
                { "id": 101, "name": "NBA MVP — Runner-Up" },
                { "id": 102, "name": "NBA MVP — Eastern Conf" },
                { "id": 103, "name": "NBA MVP — Western Conf" },
                { "id": 104, "name": "NBA MVP — Rookie Vote" },
                { "id": 105, "name": "NBA MVP — Defense" }
            ],
            "more_count": 2,
            "member_count": 6
        }
        """
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        let family = try decoder.decode(SearchFuturesFamily.self, from: Data(json.utf8))

        let visible = SearchView.displayedFamilyMarkets14827(for: family)
        XCTAssertEqual(visible.map(\.id), [100, 101, 102, 103])
        XCTAssertEqual(visible.count, 4, "Only the 4 inline rows may enter keyboardRoutes")
    }

    // MARK: - #14826: Standard fullscreen chart reserves space for "How to read this" and wraps in ScrollView

    func testFullscreenPlotHeightLeavesRoomForHowToReadThisAt390x844() throws {
        // 390x844 viewport inside NavigationStack (~719pt safe height on notched iPhone, ~800pt in tests)
        let h = ProjectedFinalPointsChartView.fullscreenPlotHeight14826(
            availableHeight: 719,
            isAccessibilitySize: false,
            hasMarkers: true
        )
        XCTAssertLessThanOrEqual(h + ProjectedFinalPointsChartView.markerStripHeight + 160, 719)
        XCTAssertGreaterThanOrEqual(h, 240)
    }
}
