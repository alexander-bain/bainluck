import XCTest
import SwiftUI
#if canImport(UIKit)
import UIKit
#elseif canImport(AppKit)
import AppKit
#endif
@testable import Bain_Luck

/// #12317 — WCAG AA (>= 4.5:1) contrast guards across Light and Dark tokens fixed on iPhone.
final class Contrast12317Tests: XCTestCase {

    private func srgbComponents(_ color: Color, isDark: Bool) -> (r: Double, g: Double, b: Double) {
        var r: CGFloat = 0
        var g: CGFloat = 0
        var b: CGFloat = 0
        var a: CGFloat = 0
        #if os(watchOS)
        UIColor(color).getRed(&r, green: &g, blue: &b, alpha: &a)
        #elseif canImport(UIKit)
        let traits = UITraitCollection(userInterfaceStyle: isDark ? .dark : .light)
        UIColor(color).resolvedColor(with: traits).getRed(&r, green: &g, blue: &b, alpha: &a)
        #elseif canImport(AppKit)
        let appearance = NSAppearance(named: isDark ? .darkAqua : .aqua)
        var resolved: NSColor?
        if let appearance {
            appearance.performAsCurrentDrawingAppearance {
                resolved = NSColor(color).usingColorSpace(.sRGB)
            }
        }
        (resolved ?? NSColor(color).usingColorSpace(.sRGB))?.getRed(&r, green: &g, blue: &b, alpha: &a)
        #endif
        return (Double(r), Double(g), Double(b))
    }

    private func wcagContrast(_ fg: (r: Double, g: Double, b: Double), _ bg: (r: Double, g: Double, b: Double)) -> Double {
        func lum(_ c: (r: Double, g: Double, b: Double)) -> Double {
            func lin(_ v: Double) -> Double {
                let s = max(0, min(1, v))
                return s <= 0.03928 ? s / 12.92 : pow((s + 0.055) / 1.055, 2.4)
            }
            return 0.2126 * lin(c.r) + 0.7152 * lin(c.g) + 0.0722 * lin(c.b)
        }
        let l1 = lum(fg)
        let l2 = lum(bg)
        return (max(l1, l2) + 0.05) / (min(l1, l2) + 0.05)
    }

    private func contrast(_ fg: Color, against bg: Color, isDark: Bool) -> Double {
        wcagContrast(srgbComponents(fg, isDark: isDark), srgbComponents(bg, isDark: isDark))
    }

    func testHeadlineQuietInkMeetsWCAGAAInLightAndDark() {
        let lightCard = Color(red: 1.0, green: 1.0, blue: 1.0)
        let darkCard = Color(red: 28.0 / 255.0, green: 28.0 / 255.0, blue: 30.0 / 255.0)
        XCTAssertGreaterThanOrEqual(
            contrast(HeadlineStyleTable199.quietInk, against: lightCard, isDark: false),
            4.5,
            "HeadlineStyleTable199.quietInk failed WCAG AA on Light card surface"
        )
        XCTAssertGreaterThanOrEqual(
            contrast(HeadlineStyleTable199.quietInk, against: darkCard, isDark: true),
            4.5,
            "HeadlineStyleTable199.quietInk failed WCAG AA on Dark card surface"
        )
        XCTAssertGreaterThanOrEqual(
            contrast(HeadlineStyleTable199.winnerTickInk, against: lightCard, isDark: false),
            4.5,
            "HeadlineStyleTable199.winnerTickInk failed WCAG AA on Light card surface"
        )
        XCTAssertGreaterThanOrEqual(
            contrast(HeadlineStyleTable199.winnerTickInk, against: darkCard, isDark: true),
            4.5,
            "HeadlineStyleTable199.winnerTickInk failed WCAG AA on Dark card surface"
        )
    }

    func testTeamLogoInitialsBackdropGuaranteesWCAGAACrossPalette() {
        let palette = ["#0033A0", "#1D4ED8", "#3B82F6", "#60A5FA", "#767676", "#777777", "#8E94A0", "#FACC15", "#FFFFFF", "#111827"]
        for hex in palette {
            let textColor = Color(hex: hex)
            for isDark in [false, true] {
                let fill = TeamLogoView.initialsBackdropFill(for: textColor, isDarkAppearance: isDark)
                let ratio = contrast(textColor, against: fill, isDark: isDark)
                XCTAssertGreaterThanOrEqual(
                    ratio,
                    4.5,
                    "initialsBackdropFill contrast for \(hex) in isDark=\(isDark) dropped to \(ratio)"
                )
            }
        }
    }

    func testAboutStartExploringButtonContrastInLightAndDark() {
        XCTAssertGreaterThanOrEqual(
            contrast(DS.surface, against: DS.textPrimary, isDark: false),
            4.5,
            "About Start exploring CTA ink failed Light WCAG AA"
        )
        XCTAssertGreaterThanOrEqual(
            contrast(DS.surface, against: DS.textPrimary, isDark: true),
            4.5,
            "About Start exploring CTA ink failed Dark WCAG AA"
        )
    }

    func testGoogleSignInAndOddsChartDarkRangeInkMeetWCAGAA() {
        let googleBlue = Color(red: 0.102, green: 0.392, blue: 0.839)
        XCTAssertGreaterThanOrEqual(
            contrast(.white, against: googleBlue, isDark: false),
            4.5,
            "Google Sign-In blue failed WCAG AA against white"
        )

        // Composite DS.blueReadable.opacity(0.15) over dark trackBg (~0.20, 0.24, 0.30)
        let darkSelectedPill = Color(red: 0.20, green: 0.24, blue: 0.30)
        XCTAssertGreaterThanOrEqual(
            contrast(OddsChartView.selectedRangeLabelInk(isDark: true), against: darkSelectedPill, isDark: true),
            4.5,
            "OddsChartView Dark Since Start label failed WCAG AA"
        )
        let lightSelectedPill = Color(red: 0.86, green: 0.90, blue: 0.95)
        XCTAssertGreaterThanOrEqual(
            contrast(OddsChartView.selectedRangeLabelInk(isDark: false), against: lightSelectedPill, isDark: false),
            4.5,
            "OddsChartView Light Since Start label failed WCAG AA"
        )
    }

    func testSourceGuardsPreventContrastRegressions() throws {
        let root = URL(fileURLWithPath: #filePath)
            .deletingLastPathComponent()
            .deletingLastPathComponent()
            .appendingPathComponent("Bain Luck")

        let aboutSrc = try String(contentsOf: root.appendingPathComponent("Views/AboutView.swift"), encoding: .utf8)
        XCTAssertFalse(
            aboutSrc.contains("Text(AboutCopy12672.primaryCTA)\n                    .font(.subheadline.weight(.semibold))\n                    .foregroundStyle(Color.white)"),
            "About Start exploring CTA must use DS.surface, not hardcoded white"
        )

        let myStuffSrc = try String(contentsOf: root.appendingPathComponent("Views/MyStuffView.swift"), encoding: .utf8)
        XCTAssertFalse(
            myStuffSrc.contains("Color(red: 0.26, green: 0.52, blue: 0.96)"),
            "Google Sign-In button reverted to low-contrast blue"
        )
    }

    func testGameStoriesAndFirstRunChecklistInksMeetWCAGAAInLightAndDark() {
        let lightCard = Color(red: 1.0, green: 1.0, blue: 1.0)
        let darkCard = Color(red: 28.0 / 255.0, green: 28.0 / 255.0, blue: 30.0 / 255.0)
        for (name, ink) in [
            ("NFLFinishCardView9483.winnerBadgeInk", NFLFinishCardView9483.winnerBadgeInk),
            ("NFLEventCardDeckView9483.openerInk", NFLEventCardDeckView9483.openerInk),
            ("DS.textSecondaryReadable", DS.textSecondaryReadable),
            ("DS.blueReadable", DS.blueReadable),
            ("DS.greenReadable", DS.greenReadable),
        ] {
            XCTAssertGreaterThanOrEqual(
                contrast(ink, against: lightCard, isDark: false),
                4.5,
                "\(name) failed Light WCAG AA"
            )
            XCTAssertGreaterThanOrEqual(
                contrast(ink, against: darkCard, isDark: true),
                4.5,
                "\(name) failed Dark WCAG AA"
            )
        }
    }

    func testGameChartGutterTeamInksClearWCAGAAInLightAndDark() {
        let lightCard = Color(red: 1.0, green: 1.0, blue: 1.0)
        let darkCard = Color(red: 28.0 / 255.0, green: 28.0 / 255.0, blue: 30.0 / 255.0)
        // Commanders (#5a1414 / #ffb612) vs Cowboys (#002a5c / #b0b7bc) from bainluck://events/14781697
        let lightHexes = TeamTextContrast.surfaceColorHexes(
            awayHex: "#5a1414",
            homeHex: "#002a5c",
            awaySecondaryHex: "#ffb612",
            homeSecondaryHex: "#b0b7bc",
            colorScheme: .light,
            checkHueFamily: true
        )
        XCTAssertGreaterThanOrEqual(
            contrast(Color(hex: lightHexes.away), against: lightCard, isDark: false),
            4.5,
            "Commanders chart gutter ink failed Light WCAG AA"
        )
        XCTAssertGreaterThanOrEqual(
            contrast(Color(hex: lightHexes.home), against: lightCard, isDark: false),
            4.5,
            "Cowboys chart gutter ink failed Light WCAG AA"
        )

        let darkHexes = TeamTextContrast.surfaceColorHexes(
            awayHex: "#5a1414",
            homeHex: "#002a5c",
            awaySecondaryHex: "#ffb612",
            homeSecondaryHex: "#b0b7bc",
            colorScheme: .dark,
            darkMinimumRatio: TeamTextContrast.darkTextMinimumRatio,
            checkHueFamily: true
        )
        XCTAssertGreaterThanOrEqual(
            contrast(Color(hex: darkHexes.away), against: darkCard, isDark: true),
            4.5,
            "Commanders chart gutter ink failed Dark WCAG AA"
        )
        XCTAssertGreaterThanOrEqual(
            contrast(Color(hex: darkHexes.home), against: darkCard, isDark: true),
            4.5,
            "Cowboys chart gutter ink failed Dark WCAG AA"
        )
    }

    func testMyStuffDarkAndLightTeamProbabilityInksAndCountPillMeetWCAGAA() {
        let lightCard = Color(red: 1.0, green: 1.0, blue: 1.0)
        let darkCard = Color(red: 28.0 / 255.0, green: 28.0 / 255.0, blue: 30.0 / 255.0)
        let dsDarkCard = Color(hex: "#1A1D24")

        for (team, hex) in [
            ("Stanford Cardinal", "#8C1515"),
            ("Navy Dark", "#0C2340"),
            ("Indigo Dark", "#002D62"),
            ("Pure Black", "#000000"),
            ("Pure White", "#FFFFFF"),
            ("Missing", "")
        ] {
            let input: String? = hex.isEmpty ? nil : hex
            let darkInk = Color(hex: MyStuffTeamTextColour.probabilityHex(input, colorScheme: .dark))
            let lightInk = Color(hex: MyStuffTeamTextColour.probabilityHex(input, colorScheme: .light))

            XCTAssertGreaterThanOrEqual(
                contrast(darkInk, against: darkCard, isDark: true),
                4.5,
                "\(team) (\(hex)) My Stuff Dark probability ink failed WCAG AA against #1C1C1E"
            )
            XCTAssertGreaterThanOrEqual(
                contrast(darkInk, against: dsDarkCard, isDark: true),
                4.5,
                "\(team) (\(hex)) My Stuff Dark probability ink failed WCAG AA against #1A1D24"
            )
            XCTAssertGreaterThanOrEqual(
                contrast(lightInk, against: lightCard, isDark: false),
                3.0,
                "\(team) (\(hex)) My Stuff Light probability ink failed 3:1 large text contrast"
            )
        }

        // Section count badge pill: DS.textPrimary on Capsule().fill(Color.primary.opacity(0.08)) over DS.surface / groupedBackground
        // Light DS.surface #F5F5F7 (0.9608,0.9608,0.9686) composited with 8% black -> (0.8839,0.8839,0.8911)
        let lightPillBg = Color(red: 245.0 / 255.0 * 0.92, green: 245.0 / 255.0 * 0.92, blue: 247.0 / 255.0 * 0.92)
        // Dark DS.surface #0F1115 (15,17,21) composited with 8% white
        let darkPillBg = Color(
            red: (15.0 / 255.0) * 0.92 + 0.08,
            green: (17.0 / 255.0) * 0.92 + 0.08,
            blue: (21.0 / 255.0) * 0.92 + 0.08
        )
        XCTAssertGreaterThanOrEqual(
            contrast(DS.textPrimary, against: lightPillBg, isDark: false),
            4.5,
            "My Stuff Light count badge ink failed WCAG AA"
        )
        XCTAssertGreaterThanOrEqual(
            contrast(DS.textPrimary, against: darkPillBg, isDark: true),
            4.5,
            "My Stuff Dark count badge ink failed WCAG AA"
        )
    }

    func testPairedMetricFooterLinksMeetWCAGAAInLightAndDark() throws {
        let lightCard = Color(red: 1.0, green: 1.0, blue: 1.0)
        let darkCard = Color(red: 28.0 / 255.0, green: 28.0 / 255.0, blue: 30.0 / 255.0)
        let dsDarkCard = Color(hex: "#1A1D24")

        XCTAssertGreaterThanOrEqual(
            contrast(DiscoverPairedMetricCardView.readableGreenInk(for: .light), against: lightCard, isDark: false),
            4.5,
            "DiscoverPairedMetricCardView footer link ink failed Light WCAG AA"
        )
        XCTAssertGreaterThanOrEqual(
            contrast(DiscoverPairedMetricCardView.readableGreenInk(for: .dark), against: darkCard, isDark: true),
            4.5,
            "DiscoverPairedMetricCardView footer link ink failed Dark WCAG AA (#1C1C1E)"
        )
        XCTAssertGreaterThanOrEqual(
            contrast(DiscoverPairedMetricCardView.readableGreenInk(for: .dark), against: dsDarkCard, isDark: true),
            4.5,
            "DiscoverPairedMetricCardView footer link ink failed Dark WCAG AA (#1A1D24)"
        )

        let root = URL(fileURLWithPath: #filePath)
            .deletingLastPathComponent()
            .deletingLastPathComponent()
            .appendingPathComponent("Bain Luck")
        let cardSrc = try String(
            contentsOf: root.appendingPathComponent("Components/DiscoverPairedMetricCardView.swift"),
            encoding: .utf8
        )
        let footerMarker = "private func marketFooterLink"
        guard let footerStart = cardSrc.range(of: footerMarker)?.lowerBound,
              let rowEnd = cardSrc.range(of: "private var footerBlock", range: footerStart..<cardSrc.endIndex)?.lowerBound else {
            XCTFail("Expected marketFooterLink...footerBlock section in DiscoverPairedMetricCardView.swift")
            return
        }
        let footerSection = String(cardSrc[footerStart..<rowEnd])
        XCTAssertFalse(
            footerSection.contains("foregroundStyle(DS.emerald)"),
            "#14411: PairedMetric footer links must use greenReadableInk, not DS.emerald"
        )
        XCTAssertTrue(
            footerSection.contains("foregroundStyle(greenReadableInk)"),
            "#14411: PairedMetric footer links should use greenReadableInk"
        )
    }
}
