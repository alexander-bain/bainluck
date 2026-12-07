import Foundation
import SwiftUI
import XCTest
@testable import Bain_Luck

#if os(iOS)
import UIKit
import Vision
#endif

@MainActor
final class DailyGameWinnerCrownSwitch640ATests: XCTestCase {

    private func makeDefaults() -> (UserDefaults, String) {
        let suiteName = "DailyGameCrown640A.\(UUID().uuidString)"
        let defaults = UserDefaults(suiteName: suiteName)!
        defaults.removePersistentDomain(forName: suiteName)
        return (defaults, suiteName)
    }

    func testBundleDefaultsKeep423AListIntactAndRecordStandingWithoutSilentSwitchBeforeArtworkArrives() {
        XCTAssertEqual(
            AppIconChoice423A.alternateIconNames,
            ["AppIconWinter", "AppIconNewYearsEve", "AppIconHappy"]
        )
        XCTAssertTrue(DailyGameWinnerCrownIcon640A.isArtworkInstalled())
        XCTAssertFalse(
            DailyGameWinnerCrownIcon640A.isArtworkInstalled(bundleInfo: [
                "CFBundleIcons": [
                    "CFBundleAlternateIcons": [
                        "AppIconWinter": [:],
                    ]
                ]
            ])
        )

        XCTAssertTrue(
            DailyGameWinnerCrownIcon640A.isArtworkInstalled(bundleInfo: [
                "CFBundleIcons": [
                    "CFBundleAlternateIcons": [
                        "AppIconWinter": [:],
                        "AppIconCrownWinner": [:],
                    ]
                ]
            ])
        )

        let (defaults, suiteName) = makeDefaults()
        defer { defaults.removePersistentDomain(forName: suiteName) }

        var calls: [String?] = []
        let crownSwitch = DailyGameWinnerCrownSwitch640A(
            defaults: defaults,
            supportsAlternateIcons: { true },
            isArtworkInstalled: { false },
            currentIconName: { nil },
            setIconName: { calls.append($0) }
        )

        let outcome = crownSwitch.recordGroupStanding(
            dayPT: "2026-12-04",
            isDayGroupWinner: true
        )
        XCTAssertEqual(outcome, .artworkNotInstalled)
        XCTAssertTrue(calls.isEmpty)
        XCTAssertTrue(crownSwitch.isCrownEarned)
        XCTAssertEqual(crownSwitch.earnedDayPT, "2026-12-04")
        XCTAssertFalse(crownSwitch.shouldOfferCrown(isCurrentDayGroupWinner: true))
    }

    func testWinnerStandingOffersCrownSilentlyAndNeverChangesOrRestoresWithoutTap() async throws {
        let (defaults, suiteName) = makeDefaults()
        defer { defaults.removePersistentDomain(forName: suiteName) }

        var current: String? = "AppIconWinter"
        var calls: [String?] = []
        let crownSwitch = DailyGameWinnerCrownSwitch640A(
            defaults: defaults,
            supportsAlternateIcons: { true },
            isArtworkInstalled: { true },
            currentIconName: { current },
            setIconName: { name in
                calls.append(name)
                current = name
            }
        )

        let sam = DailyGameGroupBoardEntry12619(
            entryId: 1,
            nickname: "Sam",
            points: 145,
            stepPoints: [45, 50, 50],
            stepLabels: ["W", "M", "H"],
            totalTimeSeconds: 95
        )
        let quinn = DailyGameGroupBoardEntry12619(
            entryId: 2,
            nickname: "Quinn",
            points: 120,
            stepPoints: [40, 40, 40],
            stepLabels: ["W", "M", "H"],
            totalTimeSeconds: 112
        )

        // Fable item 1: matching the #1 nickname without this phone having submitted to today's
        // group board must NOT unlock or offer the crown.
        let unsubmittedMatch = DailyGameGroupBoardLogic12619.isCurrentPlayerDayWinner(
            entries: [sam, quinn],
            playerNickname: "Sam",
            hasSubmittedOnThisDevice: false
        )
        XCTAssertFalse(unsubmittedMatch)

        let unsubmittedStanding = crownSwitch.recordGroupStanding(
            dayPT: "2026-12-04",
            isDayGroupWinner: unsubmittedMatch
        )
        XCTAssertEqual(unsubmittedStanding, .noChange)
        XCTAssertFalse(crownSwitch.isCrownEarned)
        XCTAssertFalse(crownSwitch.shouldOfferCrown(isCurrentDayGroupWinner: unsubmittedMatch))

        let submittedMatch = DailyGameGroupBoardLogic12619.isCurrentPlayerDayWinner(
            entries: [sam, quinn],
            playerNickname: "Sam",
            hasSubmittedOnThisDevice: true
        )
        XCTAssertTrue(submittedMatch)

        // Reaching #1 never silently triggers iOS's icon-change alert; it unlocks and offers.
        let winStanding = crownSwitch.recordGroupStanding(dayPT: "2026-12-04", isDayGroupWinner: submittedMatch)
        XCTAssertEqual(winStanding, .eligibleForOffer(dayPT: "2026-12-04"))
        XCTAssertTrue(calls.isEmpty)
        XCTAssertEqual(current, "AppIconWinter")
        XCTAssertTrue(crownSwitch.isCrownEarned)
        XCTAssertEqual(crownSwitch.earnedDayPT, "2026-12-04")
        XCTAssertTrue(crownSwitch.shouldOfferCrown(isCurrentDayGroupWinner: submittedMatch))

        // Only an explicit user tap calls setIconName("AppIconCrownWinner").
        let applied = try await crownSwitch.applyCrownIcon()
        XCTAssertEqual(applied, .appliedCrown)
        XCTAssertEqual(current, "AppIconCrownWinner")
        XCTAssertEqual(calls, ["AppIconCrownWinner"])
        XCTAssertFalse(crownSwitch.shouldOfferCrown(isCurrentDayGroupWinner: submittedMatch))

        let idempotent = try await crownSwitch.applyCrownIcon()
        XCTAssertEqual(idempotent, .alreadyWearingCrown)
        XCTAssertEqual(calls, ["AppIconCrownWinner"])

        // Dropping off #1 tomorrow never silently restores away from the crown, and never
        // removes Crown from the player's earned icon list.
        let lossStanding = crownSwitch.recordGroupStanding(dayPT: "2026-12-05", isDayGroupWinner: false)
        XCTAssertEqual(lossStanding, .noChange)
        XCTAssertEqual(current, "AppIconCrownWinner")
        XCTAssertTrue(crownSwitch.isCrownEarned)
        XCTAssertTrue(calls.count == 1)
    }

    #if os(iOS)
    func testSharedSwitchCanApplyCrownWhenArtworkIsBundled() {
        XCTAssertTrue(DailyGameWinnerCrownIcon640A.isArtworkInstalled())
        XCTAssertTrue(DailyGameWinnerCrownSwitch640A.shared.canApplyCrown)
        if !DailyGameWinnerCrownSwitch640A.shared.isWearingCrown {
            XCTAssertTrue(DailyGameWinnerCrownSwitch640A.shared.shouldOfferCrown(isCurrentDayGroupWinner: true))
        }
    }
    #endif

    func testFailureApplyingCrownPreservesPriorIcon() async {
        let (defaults, suiteName) = makeDefaults()
        defer { defaults.removePersistentDomain(forName: suiteName) }

        struct IconError: Error {}
        let current: String? = "AppIconWinter"
        let crownSwitch = DailyGameWinnerCrownSwitch640A(
            defaults: defaults,
            supportsAlternateIcons: { true },
            isArtworkInstalled: { true },
            currentIconName: { current },
            setIconName: { _ in throw IconError() }
        )

        do {
            _ = try await crownSwitch.applyCrownIcon()
            XCTFail("Expected IconError")
        } catch is IconError {
            XCTAssertEqual(current, "AppIconWinter")
            XCTAssertFalse(crownSwitch.isCrownEarned)
        } catch {
            XCTFail("Unexpected error: \(error)")
        }
    }

    func testCrownSwitchTreatsThrowAfterActualSwitchAsSuccess15054() async throws {
        let (defaults, suiteName) = makeDefaults()
        defer { defaults.removePersistentDomain(forName: suiteName) }

        struct IconError: Error {}
        var current: String? = nil
        let crownSwitch = DailyGameWinnerCrownSwitch640A(
            defaults: defaults,
            supportsAlternateIcons: { true },
            isArtworkInstalled: { true },
            currentIconName: { current },
            setIconName: { requested in
                current = requested
                throw IconError()
            }
        )

        let outcome = try await crownSwitch.applyCrownIcon()
        XCTAssertEqual(outcome, .appliedCrown)
        XCTAssertTrue(crownSwitch.isCrownEarned)
        XCTAssertTrue(crownSwitch.isWearingCrown)
    }

    #if os(iOS)
    func testEarnedCrownPersistsInIconListAndSwitchesCleanlyBackToOriginal() async throws {
        let (defaults, suiteName) = makeDefaults()
        defer { defaults.removePersistentDomain(forName: suiteName) }

        var current: String? = "AppIconCrownWinner"
        var calls: [String?] = []
        let switcher = AppIconSwitcher423A(
            supportsAlternateIcons: { true },
            currentIconName: { current },
            setIconName: { name in
                calls.append(name)
                current = name
            }
        )
        let crownStore = DailyGameWinnerCrownSwitch640A(
            defaults: defaults,
            supportsAlternateIcons: { true },
            isArtworkInstalled: { true },
            currentIconName: { current },
            setIconName: { _ in }
        )

        // Unearned & inactive: list has only the 423: A options (Original, Winter, New Year's Eve, Happy).
        let lockedOptions = AppIconListOption640A.availableOptions(crownUnlocked: false, activeAlternateIconName: nil)
        XCTAssertEqual(lockedOptions, AppIconChoice423A.allCases.map(AppIconListOption640A.standard))
        XCTAssertEqual(lockedOptions.count, 4)

        // Earned once -> stays in the player's list even after switching back to Original.
        _ = crownStore.recordGroupStanding(dayPT: "2026-12-04", isDayGroupWinner: true)
        let optionsWhileWearing = AppIconListOption640A.availableOptions(
            crownUnlocked: crownStore.isCrownEarned && crownStore.canApplyCrown,
            activeAlternateIconName: switcher.currentIconName()
        )
        XCTAssertEqual(optionsWhileWearing.count, 5)
        XCTAssertTrue(optionsWhileWearing.contains(.crown))

        XCTAssertEqual(AppIconListOption640A.from(alternateIconName: current), .crown)

        // Regression check: switching from AppIconCrownWinner -> Original passes nil to setIconName
        // rather than falling back via AppIconChoice423A.from == .original.
        try await switcher.setIconName(AppIconListOption640A.standard(.original).alternateIconName)
        XCTAssertNil(current)
        XCTAssertEqual(calls, [nil])

        let optionsAfterOriginal = AppIconListOption640A.availableOptions(
            crownUnlocked: crownStore.isCrownEarned && crownStore.canApplyCrown,
            activeAlternateIconName: switcher.currentIconName()
        )
        XCTAssertTrue(optionsAfterOriginal.contains(.crown))
    }

    func testCrownOfferCardAndUnlockedPickerRenderCleanlyAt390AndAX5LightDark() async throws {
        let (defaults, suiteName) = makeDefaults()
        defer { defaults.removePersistentDomain(forName: suiteName) }

        var current: String? = nil
        let switcher = AppIconSwitcher423A(
            supportsAlternateIcons: { true },
            currentIconName: { current },
            setIconName: { current = $0 }
        )
        let crownStore = DailyGameWinnerCrownSwitch640A(
            defaults: defaults,
            supportsAlternateIcons: { true },
            isArtworkInstalled: { true },
            currentIconName: { current },
            setIconName: { current = $0 }
        )
        _ = crownStore.recordGroupStanding(dayPT: "2026-12-04", isDayGroupWinner: true)

        let sam = DailyGameGroupBoardEntry12619(
            entryId: 1,
            nickname: "Sam",
            points: 145,
            stepPoints: [45, 50, 50],
            stepLabels: ["W", "M", "H"],
            totalTimeSeconds: 95
        )
        let quinn = DailyGameGroupBoardEntry12619(
            entryId: 2,
            nickname: "Quinn",
            points: 120,
            stepPoints: [40, 40, 40],
            stepLabels: ["W", "M", "H"],
            totalTimeSeconds: 112
        )
        let board = DailyGameGroupBoardResponse12619(
            day: "2026-12-04",
            editionCode: "ED-TEST",
            groupCode: "samplegroup",
            entries: [sam, quinn]
        )
        let boardVM = DailyGameGroupBoardViewModel12619(
            loader: { _, _ in board },
            submitter: { _, _ in board }
        )
        await boardVM.load(groupCode: "samplegroup", day: "2026-12-04")

        let outDir = ProcessInfo.processInfo.environment["EXPORT_640A_CROWN_DIR"]
        if let outDir {
            try FileManager.default.createDirectory(atPath: outDir, withIntermediateDirectories: true)
        }

        let cardVariants: [(name: String, style: UIUserInterfaceStyle, scheme: ColorScheme, dynamicType: DynamicTypeSize, uiSize: UIContentSizeCategory)] = [
            ("crown-offer-card-390-light", .light, .light, .large, .large),
            ("crown-offer-card-390-dark", .dark, .dark, .large, .large),
            ("crown-offer-card-390-ax5-light", .light, .light, .accessibility5, .accessibilityExtraExtraExtraLarge),
            ("crown-offer-card-390-ax5-dark", .dark, .dark, .accessibility5, .accessibilityExtraExtraExtraLarge),
        ]

        for v in cardVariants {
            let content = ScrollView {
                VStack(alignment: .leading, spacing: 14) {
                    DailyGameGroupBoardCard12619(
                        vm: boardVM,
                        groupCode: "samplegroup",
                        day: "2026-12-04",
                        currentPlayerNickname: "Sam",
                        addScoreTitle: nil,
                        onAddScore: nil
                    )
                    DailyGameCrownOfferCard640A(
                        isApplying: false,
                        hasApplied: false,
                        errorMessage: nil,
                        onWearCrown: {}
                    )
                }
                .padding(16)
            }
            .background(DS.surface)
            .environment(\.horizontalSizeClass, .compact)
            .environment(\.colorScheme, v.scheme)
            .environment(\.dynamicTypeSize, v.dynamicType)

            let img = Self.renderPhoneFittingView(
                content,
                width: 390,
                fallbackHeight: v.dynamicType.isAccessibilitySize ? 1400 : 820,
                style: v.style,
                dynamicType: v.dynamicType,
                contentSize: v.uiSize
            )
            let ocr = try Self.recognizeText(in: XCTUnwrap(img.cgImage))
            let flat = ocr.replacingOccurrences(of: " | ", with: " ")
            XCTAssertFalse(flat.localizedCaseInsensitiveContains("Add my score"), "\(v.name) should reflect a submitted winner without 'Add my score': \(ocr)")
            XCTAssertTrue(flat.localizedCaseInsensitiveContains("Top of the board."), "\(v.name) OCR: \(ocr)")
            XCTAssertTrue(flat.localizedCaseInsensitiveContains("Wear the crown on your Home Screen."), "\(v.name) OCR: \(ocr)")
            XCTAssertTrue(flat.localizedCaseInsensitiveContains("Wear the crown"), "\(v.name) OCR: \(ocr)")
            XCTAssertTrue(flat.localizedCaseInsensitiveContains("Change it any time in Preferences."), "\(v.name) OCR: \(ocr)")
            XCTAssertFalse(flat.contains("…") || flat.contains("..."), "\(v.name) truncated: \(ocr)")

            if let outDir {
                let url = URL(fileURLWithPath: outDir).appendingPathComponent("\(v.name).png")
                try XCTUnwrap(img.pngData()).write(to: url)
            }
        }

        let pickerVariants: [(name: String, dynamicType: DynamicTypeSize, uiSize: UIContentSizeCategory, height: CGFloat)] = [
            ("crown-picker-unlocked-390-light", .large, .large, 640),
            ("crown-picker-unlocked-390-ax5-light", .accessibility5, .accessibilityExtraExtraExtraLarge, 1250),
        ]

        for v in pickerVariants {
            let picker = NavigationStack {
                AppIconPickerView423A(switcher: switcher, crownStore: crownStore)
            }
            .environment(\.horizontalSizeClass, .compact)
            .environment(\.colorScheme, .light)
            .environment(\.dynamicTypeSize, v.dynamicType)

            let img = Self.renderPhoneFittingView(
                picker,
                width: 390,
                fallbackHeight: v.height,
                style: .light,
                dynamicType: v.dynamicType,
                contentSize: v.uiSize
            )
            let ocr = try Self.recognizeText(in: XCTUnwrap(img.cgImage))
            let flat = ocr.replacingOccurrences(of: " | ", with: " ")
            XCTAssertTrue(flat.localizedCaseInsensitiveContains("Original"), "\(v.name) OCR: \(ocr)")
            XCTAssertTrue(flat.localizedCaseInsensitiveContains("Crown"), "\(v.name) OCR: \(ocr)")
            XCTAssertFalse(flat.contains("…") || flat.contains("..."), "\(v.name) truncated: \(ocr)")

            if let outDir {
                let url = URL(fileURLWithPath: outDir).appendingPathComponent("\(v.name).png")
                try XCTUnwrap(img.pngData()).write(to: url)
            }
        }
    }

    private static func renderPhoneFittingView<V: View>(
        _ view: V,
        width: CGFloat,
        fallbackHeight: CGFloat,
        style: UIUserInterfaceStyle,
        dynamicType: DynamicTypeSize,
        contentSize: UIContentSizeCategory
    ) -> UIImage {
        let host = hostForMeasurement(view, at: dynamicType)
        host.safeAreaRegions = []
        host.overrideUserInterfaceStyle = style
        host.traitOverrides.horizontalSizeClass = .compact
        host.traitOverrides.preferredContentSizeCategory = contentSize

        let targetSize = host.sizeThatFits(in: CGSize(width: width, height: .greatestFiniteMagnitude))
        let resolvedHeight = max(fallbackHeight, ceil(targetSize.height))
        let bounds = CGRect(x: 0, y: 0, width: width, height: resolvedHeight)
        host.view.frame = bounds

        let window: UIWindow
        if let scene = UIApplication.shared.connectedScenes.compactMap({ $0 as? UIWindowScene }).first {
            window = UIWindow(windowScene: scene)
        } else {
            window = UIWindow(frame: bounds)
        }
        window.frame = bounds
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

        let fmt = UIGraphicsImageRendererFormat()
        fmt.scale = 3.0
        fmt.opaque = true
        return UIGraphicsImageRenderer(size: bounds.size, format: fmt).image { ctx in
            host.view.drawHierarchy(in: bounds, afterScreenUpdates: true)
            _ = ctx
        }
    }

    private static func recognizeText(in cgImage: CGImage) throws -> String {
        let request = VNRecognizeTextRequest()
        request.recognitionLevel = .accurate
        request.usesLanguageCorrection = false
        let handler = VNImageRequestHandler(cgImage: cgImage, options: [:])
        try handler.perform([request])
        let strings = (request.results ?? []).compactMap { $0.topCandidates(1).first?.string }
        return strings.joined(separator: " | ")
    }
    #endif
}
