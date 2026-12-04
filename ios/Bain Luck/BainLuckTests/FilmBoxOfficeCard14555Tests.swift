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

    func testRenders14555BuiltCardPicturesWhenRequested() throws {
        guard let outDir = ProcessInfo.processInfo.environment["RENDER_14555_BUILD_DIR"], !outDir.isEmpty else {
            return
        }
        let dir = URL(fileURLWithPath: outDir, isDirectory: true)
        try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)

        let defaultImg = try renderCard390Light(
            data: FilmBoxOfficeCard14555.hungerGamesThirdWeekendFixture,
            typeSize: .large,
            height: 460
        )
        try XCTUnwrap(defaultImg.pngData()).write(
            to: dir.appendingPathComponent("14555-drawing1-built-light-default-390.png")
        )

        let largestImg = try renderCard390Light(
            data: FilmBoxOfficeCard14555.hungerGamesThirdWeekendFixture,
            typeSize: .xxxLarge,
            height: 670
        )
        try XCTUnwrap(largestImg.pngData()).write(
            to: dir.appendingPathComponent("14555-drawing1-built-light-largest-390.png")
        )
    }

    // MARK: - Hosting & OCR

    private func renderCard390Light(
        data: FilmBoxOfficeCardData14555,
        typeSize: DynamicTypeSize,
        height: CGFloat
    ) throws -> UIImage {
        let canvas = ZStack(alignment: .top) {
            DS.surface.ignoresSafeArea()
            FilmBoxOfficeCardView14555(data: data)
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
