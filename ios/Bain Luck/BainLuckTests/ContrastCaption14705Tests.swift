import SwiftUI
import UIKit
import XCTest
@testable import Bain_Luck

final class ContrastCaption14705Tests: XCTestCase {

    private func wcagContrast(_ a: Color, against b: Color, style: UIUserInterfaceStyle) -> Double {
        let traits = UITraitCollection(userInterfaceStyle: style)
        let ua = UIColor(a).resolvedColor(with: traits)
        let ub = UIColor(b).resolvedColor(with: traits)

        var r1: CGFloat = 0, g1: CGFloat = 0, b1: CGFloat = 0, a1: CGFloat = 0
        var r2: CGFloat = 0, g2: CGFloat = 0, b2: CGFloat = 0, a2: CGFloat = 0
        ua.getRed(&r1, green: &g1, blue: &b1, alpha: &a1)
        ub.getRed(&r2, green: &g2, blue: &b2, alpha: &a2)

        func relativeLuminance(_ r: Double, _ g: Double, _ b: Double) -> Double {
            func linear(_ c: Double) -> Double {
                c <= 0.03928 ? (c / 12.92) : pow((c + 0.055) / 1.055, 2.4)
            }
            return 0.2126 * linear(r) + 0.7152 * linear(g) + 0.0722 * linear(b)
        }

        let l1 = relativeLuminance(Double(r1), Double(g1), Double(b1))
        let l2 = relativeLuminance(Double(r2), Double(g2), Double(b2))
        let lighter = max(l1, l2)
        let darker = min(l1, l2)
        return (lighter + 0.05) / (darker + 0.05)
    }

    private func source(_ directory: String, _ file: String) throws -> String {
        let url = URL(fileURLWithPath: #filePath)
            .deletingLastPathComponent()
            .deletingLastPathComponent()
            .appendingPathComponent("Bain Luck")
            .appendingPathComponent(directory)
            .appendingPathComponent(file)
        return try String(contentsOf: url, encoding: .utf8)
    }

    func testReadableCaptionColorMeetsWCAGAAContrastInLightAndDark() {
        for style in [UIUserInterfaceStyle.light, .dark] {
            let onCard = wcagContrast(DS.textSecondaryReadable, against: DS.cardBg, style: style)
            let onSurface = wcagContrast(DS.textSecondaryReadable, against: DS.surface, style: style)
            XCTAssertGreaterThanOrEqual(onCard, 4.5, "Expected >= 4.5:1 on cardBg in style \(style.rawValue), got \(onCard)")
            XCTAssertGreaterThanOrEqual(onSurface, 4.5, "Expected >= 4.5:1 on surface in style \(style.rawValue), got \(onSurface)")
        }
    }

    func testSearchPromptAndLiveStatusCaptionsUseHigherContrastTokenInsteadOfSecondaryGrey() throws {
        let searchView = try source("Views", "SearchView.swift")
        let hintRange = try XCTUnwrap(searchView.range(of: "Try searching for a team name, player, or market"))
        let hintWindow = String(searchView[hintRange.lowerBound...].prefix(180))
        XCTAssertTrue(
            hintWindow.contains("foregroundStyle(DS.textSecondaryReadable)"),
            "Search prompt caption must use DS.textSecondaryReadable: \(hintWindow)"
        )
        XCTAssertFalse(
            hintWindow.contains("foregroundStyle(.secondary)"),
            "Search prompt caption must not fall back to system .secondary"
        )

        let liveStatusView = try source("Components", "LiveUpdateStatusView.swift")
        let statusRange = try XCTUnwrap(liveStatusView.range(of: "Text(status.title)"))
        let statusWindow = String(liveStatusView[statusRange.lowerBound...].prefix(220))
        XCTAssertTrue(
            statusWindow.contains("foregroundStyle(DS.textSecondaryReadable)"),
            "LiveUpdateStatusView caption must use DS.textSecondaryReadable: \(statusWindow)"
        )
        XCTAssertFalse(
            statusWindow.contains("foregroundStyle(.secondary)"),
            "LiveUpdateStatusView caption must not fall back to system .secondary"
        )

        let liveFeedback = try source("Components", "LivePriceChangeFeedback.swift")
        let clockRange = try XCTUnwrap(liveFeedback.range(of: "Received on this device at"))
        let clockWindow = String(liveFeedback[clockRange.lowerBound...].prefix(160))
        XCTAssertTrue(
            clockWindow.contains("foregroundStyle(DS.textSecondaryReadable)"),
            "Receipt clock caption must use DS.textSecondaryReadable: \(clockWindow)"
        )
        XCTAssertFalse(
            clockWindow.contains("foregroundStyle(.secondary)"),
            "Receipt clock caption must not fall back to system .secondary"
        )

        let basisRange = try XCTUnwrap(liveFeedback.range(of: "Text(Confidence.heroBasis)"))
        let basisWindow = String(liveFeedback[basisRange.lowerBound...].prefix(140))
        XCTAssertTrue(
            basisWindow.contains("foregroundStyle(DS.textSecondaryReadable)"),
            "Confidence hero basis caption must use DS.textSecondaryReadable: \(basisWindow)"
        )
        XCTAssertFalse(
            basisWindow.contains("foregroundStyle(.secondary)"),
            "Confidence hero basis caption must not fall back to system .secondary"
        )
    }
}
