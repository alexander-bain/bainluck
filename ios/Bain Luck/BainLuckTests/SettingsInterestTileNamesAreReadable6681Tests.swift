#if canImport(UIKit)
import UIKit
import XCTest
@testable import Bain_Luck

/// #6681 + Decision 530: A (#14221) — every Settings → Your Interests card
/// name AND all four spelled-out choices ("Love it", "Big moments",
/// "If wild", "Nah") remain readable without truncation.
///
/// Under Decision 530: A (#14221), spelling out all four choices instead of
/// 1-word abbreviations makes the four-capsule block ~256pt wide, so each card
/// places `[emoji | name]` on its own top row (`AffinityRowMetrics.nameRowBudget`)
/// above the capsules (`AffinityRowMetrics.cardContentWidth`).
///
/// `AffinityRowMetrics` is shared directly with `PreferencesView` so geometry
/// changes move both the view and these measurements together.
@MainActor
final class SettingsInterestTileNamesAreReadable6681Tests: XCTestCase {

    /// The device #6681 was filed from — iPhone 17 / 17 Pro, 402pt across.
    private let referenceWidth: CGFloat = 402

    /// Every tile the grid draws, both sections.
    private var allTileNames: [String] {
        (OnboardingSportsData.sports + OnboardingSportsData.beyondSports).map(\.name)
    }

    // MARK: - Measurement

    private var traits: UITraitCollection {
        UITraitCollection(preferredContentSizeCategory: .large)
    }

    private func nameFont(weight: UIFont.Weight) -> UIFont {
        let base = UIFont.preferredFont(forTextStyle: .subheadline, compatibleWith: traits)
        return UIFont.systemFont(ofSize: base.pointSize, weight: weight)
    }

    private func width(_ string: String, font: UIFont) -> CGFloat {
        (string as NSString).size(withAttributes: [.font: font]).width
    }

    /// The four spelled-out capsules plus their padding and gaps.
    private var spelledOutCapsuleBlockWidth: CGFloat {
        let bold = UIFont.systemFont(ofSize: AffinityRowMetrics.capsuleFontSize, weight: .bold)
        let medium = UIFont.systemFont(ofSize: AffinityRowMetrics.capsuleFontSize, weight: .medium)
        let labels = AffinityLevel.allCases.map(\.label)
        let capsules = labels.reduce(CGFloat.zero) { total, label in
            total + max(width(label, font: bold), width(label, font: medium))
                + 2 * AffinityRowMetrics.capsuleHorizontalPadding
        }
        return capsules + CGFloat(labels.count - 1) * AffinityRowMetrics.capsuleSpacing
    }

    private func widestRenderedName(_ name: String) -> CGFloat {
        width(name, font: nameFont(weight: .semibold))
    }

    // MARK: - The ship

    /// Every category name fits unscaled (`1.0`) across every shipped iPhone
    /// width (`320pt` through `440pt`) in the 2-row card geometry.
    func testEveryTileNameFitsUnscaledAcrossAllPhoneWidths() {
        for screenWidth in [320, 375, 390, 393, 402, 440] as [CGFloat] {
            let budget = AffinityRowMetrics.nameRowBudget(screenWidth: screenWidth)
            XCTAssertGreaterThan(budget, 0, "Invalid name budget at \(Int(screenWidth))pt")
            for name in allTileNames {
                let rendered = widestRenderedName(name)
                XCTAssertLessThanOrEqual(
                    rendered,
                    budget,
                    "\"\(name)\" (\(String(format: "%.1f", rendered))pt) overflows name row budget (\(String(format: "%.1f", budget))pt) at \(Int(screenWidth))pt"
                )
            }
        }
    }

    /// All four spelled-out capsules ("Love it", "Big moments", "If wild", "Nah")
    /// fit on a single row at 390pt and wider phones.
    func testAllFourSpelledOutCapsulesFitOnOneRowAt390AndAbove() {
        let block = spelledOutCapsuleBlockWidth
        for screenWidth in [390, 393, 402, 440] as [CGFloat] {
            let cardWidth = AffinityRowMetrics.cardContentWidth(screenWidth: screenWidth)
            XCTAssertLessThanOrEqual(
                block,
                cardWidth,
                "Four spelled-out capsules (\(String(format: "%.1f", block))pt) overflow single card row (\(String(format: "%.1f", cardWidth))pt) at \(Int(screenWidth))pt"
            )
        }
    }

    /// CONTROL — proves why 2-row cards are required under Decision 530: A:
    /// keeping the legacy 1-row horizontal split alongside spelled-out capsules
    /// leaves far too little room for long category names even on 402pt.
    func testLegacyOneRowGeometryCannotHoldLongNamesBesideSpelledOutCapsules() {
        let legacyBudget = AffinityRowMetrics.nameBudget(
            screenWidth: referenceWidth,
            capsuleBlockWidth: spelledOutCapsuleBlockWidth
        )
        let overflowing = allTileNames
            .filter { widestRenderedName($0) > legacyBudget }
            .sorted()

        XCTAssertTrue(
            overflowing.contains("College Basketball")
                && overflowing.contains("College Football")
                && overflowing.contains("Entertainment"),
            "Control check expected College Basketball, College Football, and Entertainment to overflow legacy 1-row layout with spelled-out capsules (budget=\(legacyBudget), overflowing=\(overflowing))"
        )
    }
}
#endif
