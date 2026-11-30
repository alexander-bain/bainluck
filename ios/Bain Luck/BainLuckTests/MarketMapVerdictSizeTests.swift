import SwiftUI
import XCTest
@testable import Bain_Luck

/// Item 2 (Fable on #14034): the market map's settled verdict check/cross
/// matches the row label's `.caption` text size and grows with Dynamic Type.
final class MarketMapVerdictSizeTests: XCTestCase {

    @MainActor
    private func naturalHeight<V: View>(of view: V, at size: DynamicTypeSize) -> CGFloat {
        let host = hostForMeasurement(view, at: size)
        host.view.setNeedsLayout()
        host.view.layoutIfNeeded()
        return host.sizeThatFits(
            in: CGSize(width: 200, height: CGFloat.greatestFiniteMagnitude)
        ).height
    }

    @MainActor
    func testMarketMapAndSpectrumVerdictMarksScaleWithDynamicType() {
        let spectrumDefault = naturalHeight(
            of: Text("✓").font(TotalPointsSpectrumView.verdictMarkFont),
            at: .large
        )
        let spectrumLargest = naturalHeight(
            of: Text("✓").font(TotalPointsSpectrumView.verdictMarkFont),
            at: .accessibility5
        )
        XCTAssertGreaterThan(
            spectrumLargest,
            spectrumDefault * 1.8,
            "TotalPointsSpectrumView verdict mark must scale strongly with Dynamic Type"
        )

        let mapDefault = naturalHeight(
            of: Text("✗").font(MarketMapView.ladderVerdictFont),
            at: .large
        )
        let mapLargest = naturalHeight(
            of: Text("✗").font(MarketMapView.ladderVerdictFont),
            at: .accessibility5
        )
        XCTAssertGreaterThan(
            mapLargest,
            mapDefault * 1.8,
            "MarketMapView verdict mark must scale strongly with Dynamic Type"
        )
    }

    func testSettledVerdictMarksNoLongerUseFixedSmallSystemFont() throws {
        let componentsDir = URL(fileURLWithPath: #filePath)
            .deletingLastPathComponent()
            .deletingLastPathComponent()
            .appendingPathComponent("Bain Luck/Components")

        let spectrumSrc = try String(
            contentsOf: componentsDir.appendingPathComponent("TotalPointsSpectrumView.swift"),
            encoding: .utf8
        )
        XCTAssertTrue(spectrumSrc.contains("static let verdictMarkFont = Font.caption.weight(.bold)"))
        XCTAssertTrue(spectrumSrc.contains(".font(Self.verdictMarkFont)"))
        XCTAssertFalse(
            spectrumSrc.contains(".font(.system(size: 9, weight: .bold))"),
            "TotalPointsSpectrumView settled verdict mark must not use a fixed 9pt system font"
        )

        let mapSrc = try String(
            contentsOf: componentsDir.appendingPathComponent("MarketMapView.swift"),
            encoding: .utf8
        )
        XCTAssertTrue(mapSrc.contains("static let ladderVerdictFont = Font.caption.weight(.bold)"))
        XCTAssertTrue(mapSrc.contains(".font(Self.ladderVerdictFont)"))
    }
}
