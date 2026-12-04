import SwiftUI
import UIKit
import Vision
import XCTest
@testable import Bain_Luck

#if os(iOS)
@MainActor
final class FilmBoxOfficeCard14555Tests: XCTestCase {

    // MARK: - Unit Tests (Ruling 603 Truth Kicker + 592: A Pill + Leader Resolution)

    func testTruthKickerReadsOpeningWeekendOnlyOnFirstWeekend() {
        XCTAssertEqual(FilmBoxOfficeCard14555.kickerText(weekendNumber: 1), "Opening weekend")
        XCTAssertEqual(FilmBoxOfficeCard14555.kickerText(weekendNumber: 2), "Weekend box office")
        XCTAssertEqual(FilmBoxOfficeCard14555.kickerText(weekendNumber: 3), "Weekend box office")
        XCTAssertEqual(
            FilmBoxOfficeCard14555.hungerGamesThirdWeekendFixture.truthKicker,
            "Weekend box office"
        )
        XCTAssertEqual(
            FilmBoxOfficeCard14555.violentNightOpeningWeekendFixture.truthKicker,
            "Opening weekend"
        )
    }

    func testChancePillAndLeaderSelection() {
        let hg = FilmBoxOfficeCard14555.hungerGamesThirdWeekendFixture
        XCTAssertEqual(hg.badgeText, "40% chance")
        XCTAssertEqual(FilmBoxOfficeCard14555.leaderIndex(in: hg.ranges), 2)
        XCTAssertEqual(hg.ranges.map(\.percent).reduce(0, +), 100)

        let implicitRanges = [
            FilmBoxOfficeRange14555(label: "Low", percent: 15),
            FilmBoxOfficeRange14555(label: "High", percent: 55),
        ]
        XCTAssertEqual(FilmBoxOfficeCard14555.leaderIndex(in: implicitRanges), 1)
    }

    // MARK: - Hosted 390 pt Light Tests (Default + Largest Standard Text)

    func testBuiltDrawing1CardRendersLegiblyAt390PtLightDefaultAndLargestText() throws {
        let hg = FilmBoxOfficeCard14555.hungerGamesThirdWeekendFixture

        let defaultImg = try renderCard390Light(data: hg, typeSize: .large, height: 460)
        let defaultText = try recognizeText(in: defaultImg)
        XCTAssertTrue(defaultText.uppercased().contains("WEEKEND BOX OFFICE"), "Later weekend must use Weekend box office kicker: \(defaultText)")
        XCTAssertFalse(defaultText.uppercased().contains("OPENING WEEKEND"), "3rd weekend fixture must NOT show Opening weekend kicker: \(defaultText)")
        XCTAssertTrue(defaultText.contains("Hunger Games"), "Expected title in default render: \(defaultText)")
        XCTAssertTrue(defaultText.contains("$22.5M"), "Expected top range in default render: \(defaultText)")
        XCTAssertTrue(defaultText.contains("40% chance"), "Expected 592: A badge text in default render: \(defaultText)")
        XCTAssertTrue(defaultText.contains("12%"), "Expected column 1 percent: \(defaultText)")
        XCTAssertTrue(defaultText.contains("27%"), "Expected column 2 percent: \(defaultText)")
        XCTAssertTrue(defaultText.contains("40%"), "Expected column 3 percent: \(defaultText)")
        XCTAssertTrue(defaultText.contains("21%"), "Expected column 4 percent: \(defaultText)")

        let largestImg = try renderCard390Light(data: hg, typeSize: .xxxLarge, height: 670)
        let largestText = try recognizeText(in: largestImg)
        XCTAssertTrue(largestText.uppercased().contains("WEEKEND BOX OFFICE"), "Expected kicker at xxxLarge: \(largestText)")
        XCTAssertTrue(largestText.contains("Reaping"), "Title must not truncate at xxxLarge: \(largestText)")
        XCTAssertTrue(largestText.contains("40% chance"), "Chance pill must render untruncated at xxxLarge: \(largestText)")
        XCTAssertTrue(largestText.contains("Under"), "Expected first range column label at xxxLarge: \(largestText)")
        XCTAssertTrue(largestText.contains("$25M+"), "Expected fourth range column label at xxxLarge: \(largestText)")

        // Opening weekend fixture uses Opening weekend kicker
        let openingImg = try renderCard390Light(
            data: FilmBoxOfficeCard14555.violentNightOpeningWeekendFixture,
            typeSize: .large,
            height: 460
        )
        let openingText = try recognizeText(in: openingImg)
        XCTAssertTrue(openingText.uppercased().contains("OPENING WEEKEND"), "First weekend must read Opening weekend: \(openingText)")
    }

    func testWayBMultiFilmPillsRenderWithoutEllipsisAndKeepUniformCardHeight() throws {
        let slate = FilmBoxOfficeCard14555.weekendSlateFixture
        XCTAssertEqual(slate.map(\.shortPillTitle), ["Hunger Games", "Violent Night 2", "Behemoth!"])
        XCTAssertFalse(slate.contains(where: { $0.shortPillTitle.contains("...") || $0.shortPillTitle.contains("…") }))

        for typeSize in [DynamicTypeSize.large, .xxxLarge] {
            let canvasHeight: CGFloat = typeSize == .xxxLarge ? 740 : 510
            let sizeZero = try measureSlateCardSize(
                films: slate,
                selectedIndex: 0,
                typeSize: typeSize,
                height: canvasHeight
            )
            let sizeOne = try measureSlateCardSize(
                films: slate,
                selectedIndex: 1,
                typeSize: typeSize,
                height: canvasHeight
            )
            let sizeTwo = try measureSlateCardSize(
                films: slate,
                selectedIndex: 2,
                typeSize: typeSize,
                height: canvasHeight
            )
            XCTAssertEqual(sizeZero.height, sizeOne.height, accuracy: 0.5, "Switching pills must not change card height at \(typeSize)")
            XCTAssertEqual(sizeZero.height, sizeTwo.height, accuracy: 0.5, "Switching to film 2 must not change card height at \(typeSize)")
        }

        let defaultSlateImg = try renderSlate390Light(films: slate, selectedIndex: 0, typeSize: .large, height: 500)
        let defaultText = try recognizeText(in: defaultSlateImg)
        XCTAssertTrue(defaultText.contains("Hunger Games"), "Expected first pill in render: \(defaultText)")
        XCTAssertTrue(defaultText.contains("Violent Night 2"), "Expected second pill in render: \(defaultText)")
        XCTAssertTrue(defaultText.uppercased().contains("WEEKEND BOX OFFICE"), "Active film 0 uses Weekend box office: \(defaultText)")
        XCTAssertFalse(defaultText.contains("..."), "Pills must never truncate with ellipsis: \(defaultText)")

        let switchedSlateImg = try renderSlate390Light(films: slate, selectedIndex: 1, typeSize: .large, height: 500)
        let switchedText = try recognizeText(in: switchedSlateImg)
        XCTAssertTrue(switchedText.uppercased().contains("OPENING WEEKEND"), "Active film 1 uses Opening weekend: \(switchedText)")
        XCTAssertTrue(switchedText.contains("$8M"), "Expected Violent Night 2 range when selected: \(switchedText)")
        XCTAssertTrue(switchedText.contains("58% chance"), "Expected Violent Night 2 chance pill: \(switchedText)")

        let largestSlateImg = try renderSlate390Light(films: slate, selectedIndex: 0, typeSize: .xxxLarge, height: 740)
        let largestText = try recognizeText(in: largestSlateImg)
        XCTAssertTrue(largestText.contains("Hunger Games"), "Expected Hunger Games pill at xxxLarge: \(largestText)")
        XCTAssertTrue(largestText.contains("40% chance"), "Expected 40% chance pill at xxxLarge: \(largestText)")
        XCTAssertFalse(largestText.contains("..."), "No ellipsis truncation at xxxLarge: \(largestText)")
    }

    func testRenders14555BuiltCardPicturesWhenRequested() throws {
        let env = ProcessInfo.processInfo.environment
        guard let outDir = env["RENDER_14555_BUILD_DIR"] ?? env["TEST_RUNNER_RENDER_14555_BUILD_DIR"],
              !outDir.isEmpty else {
            return
        }
        let dir = URL(fileURLWithPath: outDir, isDirectory: true)
        try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)

        let slate = FilmBoxOfficeCard14555.weekendSlateFixture

        let wayBDefault = try renderSlate390Light(films: slate, selectedIndex: 0, typeSize: .large, height: 500)
        try XCTUnwrap(wayBDefault.pngData()).write(
            to: dir.appendingPathComponent("14555-way-b-light-default-390.png")
        )

        let wayBFilm2 = try renderSlate390Light(films: slate, selectedIndex: 1, typeSize: .large, height: 500)
        try XCTUnwrap(wayBFilm2.pngData()).write(
            to: dir.appendingPathComponent("14555-way-b-film2-light-default-390.png")
        )

        let wayBLargest = try renderSlate390Light(films: slate, selectedIndex: 0, typeSize: .xxxLarge, height: 740)
        try XCTUnwrap(wayBLargest.pngData()).write(
            to: dir.appendingPathComponent("14555-way-b-light-largest-390.png")
        )
    }

    // MARK: - Hosting & OCR

    private func renderCard390Light(
        data: FilmBoxOfficeCardData14555,
        typeSize: DynamicTypeSize,
        height: CGFloat
    ) throws -> UIImage {
        try renderCanvas390Light(typeSize: typeSize, height: height) {
            FilmBoxOfficeCardView14555(data: data)
        }
    }

    private func renderSlate390Light(
        films: [FilmBoxOfficeCardData14555],
        selectedIndex: Int,
        typeSize: DynamicTypeSize,
        height: CGFloat
    ) throws -> UIImage {
        try renderCanvas390Light(typeSize: typeSize, height: height) {
            FilmBoxOfficeCardView14555(films: films, initialSelectedIndex: selectedIndex)
        }
    }

    private func measureSlateCardSize(
        films: [FilmBoxOfficeCardData14555],
        selectedIndex: Int,
        typeSize: DynamicTypeSize,
        height: CGFloat
    ) throws -> CGSize {
        let host = hostForMeasurement(
            FilmBoxOfficeCardView14555(films: films, initialSelectedIndex: selectedIndex)
                .frame(width: 358),
            at: typeSize
        )
        host.overrideUserInterfaceStyle = .light
        let scene = UIApplication.shared.connectedScenes.compactMap({ $0 as? UIWindowScene }).first
        let window: UIWindow = scene.map { UIWindow(windowScene: $0) }
            ?? UIWindow(frame: CGRect(x: 0, y: 0, width: 390, height: height))
        window.frame = CGRect(x: 0, y: 0, width: 390, height: height)
        host.view.frame = window.bounds
        window.rootViewController = host
        window.isHidden = false
        defer {
            window.isHidden = true
            window.rootViewController = nil
        }
        host.view.setNeedsLayout()
        host.view.layoutIfNeeded()
        return host.sizeThatFits(in: CGSize(width: 358, height: CGFloat.greatestFiniteMagnitude))
    }

    private func renderCanvas390Light<Content: View>(
        typeSize: DynamicTypeSize,
        height: CGFloat,
        @ViewBuilder content: () -> Content
    ) throws -> UIImage {
        let canvas = ZStack(alignment: .top) {
            DS.surface.ignoresSafeArea()
            content()
                .padding(.horizontal, 16)
                .padding(.top, 16)
        }
        .environment(\.colorScheme, .light)

        let host = hostForMeasurement(canvas, at: typeSize)
        host.overrideUserInterfaceStyle = .light
        let scene = UIApplication.shared.connectedScenes.compactMap({ $0 as? UIWindowScene }).first
        let window: UIWindow = scene.map { UIWindow(windowScene: $0) }
            ?? UIWindow(frame: CGRect(x: 0, y: 0, width: 390, height: height))
        window.frame = CGRect(x: 0, y: 0, width: 390, height: height)
        host.view.frame = window.bounds
        window.overrideUserInterfaceStyle = .light
        window.rootViewController = host
        window.isHidden = false
        defer {
            window.isHidden = true
            window.rootViewController = nil
        }
        for _ in 0..<8 {
            host.view.setNeedsLayout()
            host.view.layoutIfNeeded()
            RunLoop.current.run(until: Date().addingTimeInterval(0.03))
        }
        let fmt = UIGraphicsImageRendererFormat()
        fmt.scale = 3.0
        fmt.opaque = true
        return UIGraphicsImageRenderer(size: CGSize(width: 390, height: height), format: fmt).image { _ in
            _ = host.view.drawHierarchy(in: host.view.bounds, afterScreenUpdates: true)
        }
    }

    private func recognizeText(in image: UIImage) throws -> String {
        let cg = try XCTUnwrap(image.cgImage)
        let request = VNRecognizeTextRequest()
        request.recognitionLevel = .accurate
        let handler = VNImageRequestHandler(cgImage: cg)
        try handler.perform([request])
        return (request.results ?? [])
            .compactMap { $0.topCandidates(1).first?.string }
            .joined(separator: " | ")
    }
}
#endif
