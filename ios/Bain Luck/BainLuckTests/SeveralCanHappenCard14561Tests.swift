import SwiftUI
import UIKit
import Vision
import XCTest
@testable import Bain_Luck

#if os(iOS)
@MainActor
final class SeveralCanHappenCard14561Tests: XCTestCase {

    private func makeDecoder() -> JSONDecoder {
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        return decoder
    }

    private func makeSeveralCanHappenData(mutuallyExclusive: Bool? = false) throws -> FeedFuturesData {
        let mutLine: String
        if let mutuallyExclusive {
            mutLine = "\"mutually_exclusive\": \(mutuallyExclusive),"
        } else {
            mutLine = ""
        }
        let json = """
        {
          "id": 9145619,
          "name": "What genre will Beyoncé’s next album be?",
          "llm_sport_category": "entertainment",
          "resolution_date": "2026-12-31T00:00:00Z",
          "status": "open",
          \(mutLine)
          "discover_card": {
            "suggested_format": "outcome_distribution",
            "remaining_outcome_count": 5,
            "distribution_outcomes": [
              {"label": "Rock", "probability": 0.68, "rendered_percent": 68},
              {"label": "R&B/Hip-Hop", "probability": 0.48, "rendered_percent": 48},
              {"label": "Americana/Folk", "probability": 0.21, "rendered_percent": 21},
              {"label": "Gospel", "probability": 0.21, "rendered_percent": 21}
            ]
          }
        }
        """
        return try makeDecoder().decode(FeedFuturesData.self, from: Data(json.utf8))
    }

    // MARK: - Unit contract

    func testSeveralCanHappenHelpersAndBarScale() throws {
        let several = try makeSeveralCanHappenData(mutuallyExclusive: false)
        let oneWinner = try makeSeveralCanHappenData(mutuallyExclusive: true)
        let omitted = try makeSeveralCanHappenData(mutuallyExclusive: nil)

        XCTAssertTrue(SeveralCanHappenCard14561.isSeveralCanHappen(several))
        XCTAssertFalse(SeveralCanHappenCard14561.isSeveralCanHappen(oneWinner))
        XCTAssertFalse(SeveralCanHappenCard14561.isSeveralCanHappen(omitted))

        XCTAssertEqual(SeveralCanHappenCard14561.calloutCopy, "More than one can happen")
        XCTAssertEqual(SeveralCanHappenCard14561.footerTagCopy, "Several can happen")
        XCTAssertEqual(SeveralCanHappenCard14561.remainingRowText(count: 5), "5 more outcomes")
        XCTAssertEqual(SeveralCanHappenCard14561.remainingRowText(count: 1), "1 more outcome")

        // Out of 0–100% (leader at 68% fills 68% of the track, never 100%).
        XCTAssertEqual(
            SeveralCanHappenCard14561.barFillFraction(probability: 0.68, maxProbability: 0.68, isSeveralCanHappen: true),
            0.68,
            accuracy: 0.0001
        )
        XCTAssertEqual(
            SeveralCanHappenCard14561.barFillFraction(probability: 0.48, maxProbability: 0.68, isSeveralCanHappen: true),
            0.48,
            accuracy: 0.0001
        )
        XCTAssertEqual(
            SeveralCanHappenCard14561.barFillFraction(probability: 0.21, maxProbability: 0.68, isSeveralCanHappen: true),
            0.21,
            accuracy: 0.0001
        )
        XCTAssertEqual(
            SeveralCanHappenCard14561.barFillFraction(probability: 0.004, maxProbability: 0.68, isSeveralCanHappen: true),
            0.05,
            accuracy: 0.0001
        )

        // Mutually-exclusive keeps normalizing leader to 1.0.
        XCTAssertEqual(
            SeveralCanHappenCard14561.barFillFraction(probability: 0.68, maxProbability: 0.68, isSeveralCanHappen: false),
            1.0,
            accuracy: 0.0001
        )
    }

    // MARK: - Hosted 390pt Light rendering & OCR + pixel assertions

    func testSeveralCanHappenCardRendersCalloutChanceUniformBarsAndNoFieldOrDistributionAt390Light() throws {
        let data = try makeSeveralCanHappenData(mutuallyExclusive: false)

        let env = ProcessInfo.processInfo.environment
        let exportDir = env["RENDER_14561_SEVERAL_DIR"] ?? env["TEST_RUNNER_RENDER_14561_SEVERAL_DIR"]
        if let exportDir, !exportDir.isEmpty {
            try FileManager.default.createDirectory(atPath: exportDir, withIntermediateDirectories: true)
        }

        for (tag, typeSize, height) in [
            ("default", DynamicTypeSize.large, CGFloat(430)),
            ("largest", DynamicTypeSize.accessibility5, CGFloat(1100)),
        ] {
            let img = try renderCard390Light(
                DistributionCardView(data: data, navigationPath: .constant(NavigationPath())),
                typeSize: typeSize,
                height: height
            )

            if let exportDir, !exportDir.isEmpty {
                let url = URL(fileURLWithPath: exportDir, isDirectory: true)
                    .appendingPathComponent("14561-several-built-\(tag)-390.png")
                try XCTUnwrap(img.pngData()).write(to: url)
            }

            let lines = try recognizeLines(in: img)
            let flat = lines.joined(separator: " ")

            XCTAssertFalse(flat.contains("\u{2026}"), "Truncated with ellipsis at \(tag): \(lines)")
            XCTAssertTrue(flat.contains("More than one can happen"), "Missing callout copy at \(tag): \(lines)")
            XCTAssertTrue(flat.localizedCaseInsensitiveContains("Chance"), "Missing Chance column header at \(tag): \(lines)")
            XCTAssertTrue(flat.contains("Rock"), "Missing Rock at \(tag): \(lines)")
            XCTAssertTrue(flat.contains("68%"), "Missing 68% at \(tag): \(lines)")
            XCTAssertTrue(flat.contains("R&B/Hip-Hop"), "Missing R&B/Hip-Hop at \(tag): \(lines)")
            XCTAssertTrue(flat.contains("48%"), "Missing 48% at \(tag): \(lines)")
            XCTAssertTrue(flat.contains("Americana/Folk"), "Missing Americana/Folk at \(tag): \(lines)")
            XCTAssertTrue(flat.contains("Gospel"), "Missing Gospel at \(tag): \(lines)")
            XCTAssertTrue(flat.contains("21%"), "Missing 21% at \(tag): \(lines)")
            XCTAssertTrue(flat.contains("5 more outcomes"), "Missing '5 more outcomes' at \(tag): \(lines)")
            XCTAssertTrue(flat.contains("Several can happen"), "Missing 'Several can happen' foot tag at \(tag): \(lines)")

            // Forbidden strings from one-winner leaderboard cards:
            XCTAssertFalse(flat.localizedCaseInsensitiveContains("Field"), "Must not show 'Field' at \(tag): \(lines)")
            XCTAssertFalse(flat.contains("Distribution"), "Must not show 'Distribution' tag at \(tag): \(lines)")
            XCTAssertFalse(flat.contains("+5"), "Must not show '+5' at \(tag): \(lines)")

            // Verify no standalone rank numbers precede outcome labels or overflow row.
            let standaloneRanks = lines.filter { ["1", "2", "3", "4", "5"].contains($0.trimmingCharacters(in: .whitespacesAndNewlines)) }
            XCTAssertTrue(standaloneRanks.isEmpty, "Must not render rank digits at \(tag): found \(standaloneRanks) in \(lines)")

            for forbiddenPrefix in ["1 Rock", "2 R&B", "3 Americana", "4 Gospel", "5 5 more"] {
                XCTAssertFalse(flat.contains(forbiddenPrefix), "Unexpected rank prefix '\(forbiddenPrefix)' at \(tag): \(lines)")
            }
        }
    }

    func testSeveralCanHappenBarsAllShareOneColorAndLeaderBarDoesNotFillToFullTrackWidth() throws {
        let several = try makeSeveralCanHappenData(mutuallyExclusive: false)
        let severalImg = try renderCard390Light(
            DistributionCardView(data: several, navigationPath: .constant(NavigationPath())),
            typeSize: .large,
            height: 430
        )

        let oneWinner = try makeSeveralCanHappenData(mutuallyExclusive: true)
        let oneWinnerImg = try renderCard390Light(
            DistributionCardView(data: oneWinner, navigationPath: .constant(NavigationPath())),
            typeSize: .large,
            height: 430
        )

        let severalBars = try detectBlueBarRuns(in: severalImg)
        XCTAssertEqual(severalBars.count, 4, "Expected 4 uniform-color outcome bars in several-can-happen card, got \(severalBars)")

        // In default layout, left track width covers the outcome name + bar column (~255pt / ~765px at @3x).
        // Leader at 68% (~520px) must stay well short of the track end measured on the one-winner card (~765px).
        let emeraldLeaderSpan = try detectMaxEmeraldBarSpan(in: oneWinnerImg)
        let severalLeaderSpan = severalBars[0].width
        XCTAssertGreaterThan(emeraldLeaderSpan, 150, "Sanity: one-winner leader bar should render wide")
        XCTAssertLessThan(
            Double(severalLeaderSpan),
            Double(emeraldLeaderSpan) * 0.80,
            "68% bar (\(severalLeaderSpan)px) must not fill to 100% leader track width (\(emeraldLeaderSpan)px)"
        )

        // All 4 rows share decreasing/equal proportional spans matching 68 : 48 : 21 : 21.
        XCTAssertGreaterThan(severalBars[0].width, severalBars[1].width)
        XCTAssertGreaterThan(severalBars[1].width, severalBars[2].width)
        XCTAssertLessThanOrEqual(abs(severalBars[2].width - severalBars[3].width), 4)
    }

    func testOneWinnerDistributionCardStillKeepsFieldAndDistributionTag() throws {
        let oneWinner = try makeSeveralCanHappenData(mutuallyExclusive: true)
        let img = try renderCard390Light(
            DistributionCardView(data: oneWinner, navigationPath: .constant(NavigationPath())),
            typeSize: .large,
            height: 430
        )
        let flat = try recognizeLines(in: img).joined(separator: " ")
        XCTAssertTrue(flat.contains("Field and remaining outcomes"), "Missing Field row on mutuallyExclusive=true: \(flat)")
        XCTAssertTrue(flat.contains("+5"), "Missing +5 on mutuallyExclusive=true: \(flat)")
        XCTAssertTrue(flat.contains("Distribution"), "Missing Distribution tag on mutuallyExclusive=true: \(flat)")
        XCTAssertFalse(flat.contains("More than one can happen"), "Unexpected several-can-happen banner on mutuallyExclusive=true: \(flat)")
    }

    // MARK: - Hosting, OCR & Pixel inspection

    private func renderCard390Light<Content: View>(
        _ content: Content,
        typeSize: DynamicTypeSize,
        height: CGFloat
    ) throws -> UIImage {
        let canvas = ZStack(alignment: .top) {
            DS.surface.ignoresSafeArea()
            content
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

    private func recognizeLines(in image: UIImage) throws -> [String] {
        let cg = try XCTUnwrap(image.cgImage)
        let request = VNRecognizeTextRequest()
        request.recognitionLevel = .accurate
        let handler = VNImageRequestHandler(cgImage: cg)
        try handler.perform([request])
        return (request.results ?? [])
            .compactMap { $0.topCandidates(1).first?.string }
    }

    private struct BarRun {
        let y: Int
        let width: Int
    }

    private func detectBlueBarRuns(in image: UIImage) throws -> [BarRun] {
        let cg = try XCTUnwrap(image.cgImage)
        let width = cg.width
        let height = cg.height
        let bytesPerRow = width * 4
        var rgba = [UInt8](repeating: 0, count: bytesPerRow * height)
        let colorSpace = CGColorSpaceCreateDeviceRGB()
        guard let ctx = CGContext(
            data: &rgba,
            width: width,
            height: height,
            bitsPerComponent: 8,
            bytesPerRow: bytesPerRow,
            space: colorSpace,
            bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue
        ) else {
            XCTFail("Failed to allocate RGBA context")
            return []
        }
        ctx.draw(cg, in: CGRect(x: 0, y: 0, width: width, height: height))

        // Scan horizontal scanlines inside card left column for contiguous solid DS.blue horizontal bar runs.
        var bands: [(minY: Int, maxY: Int, maxSpan: Int)] = []
        for y in 200..<height {
            var currentRun = 0
            var longestRun = 0
            for x in 90..<max(91, width - 180) {
                let off = y * bytesPerRow + x * 4
                let r = Int(rgba[off])
                let g = Int(rgba[off + 1])
                let b = Int(rgba[off + 2])
                // DS.blue in Light mode has B well above G and R (B > 180, B - R > 80, B - G > 50).
                if b > 180 && (b - r) > 80 && (b - g) > 50 {
                    currentRun += 1
                    if currentRun > longestRun {
                        longestRun = currentRun
                    }
                } else {
                    currentRun = 0
                }
            }
            if longestRun >= 30 {
                if let last = bands.last, y - last.maxY <= 6 {
                    bands[bands.count - 1].maxY = y
                    bands[bands.count - 1].maxSpan = max(last.maxSpan, longestRun)
                } else {
                    bands.append((y, y, longestRun))
                }
            }
        }
        return bands
            .filter { ($0.maxY - $0.minY) >= 8 && ($0.maxY - $0.minY) <= 28 }
            .map { BarRun(y: $0.minY, width: $0.maxSpan) }
    }

    private func detectMaxEmeraldBarSpan(in image: UIImage) throws -> Int {
        let cg = try XCTUnwrap(image.cgImage)
        let width = cg.width
        let height = cg.height
        let bytesPerRow = width * 4
        var rgba = [UInt8](repeating: 0, count: bytesPerRow * height)
        let colorSpace = CGColorSpaceCreateDeviceRGB()
        guard let ctx = CGContext(
            data: &rgba,
            width: width,
            height: height,
            bitsPerComponent: 8,
            bytesPerRow: bytesPerRow,
            space: colorSpace,
            bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue
        ) else {
            XCTFail("Failed to allocate RGBA context")
            return 0
        }
        ctx.draw(cg, in: CGRect(x: 0, y: 0, width: width, height: height))

        var maxSpan = 0
        for y in 200..<height {
            var span = 0
            for x in 90..<max(91, width - 180) {
                let off = y * bytesPerRow + x * 4
                let r = Int(rgba[off])
                let g = Int(rgba[off + 1])
                let b = Int(rgba[off + 2])
                // DS.emerald: G clearly above R and B.
                if g > 130 && (g - r) > 50 && (g - b) > 15 {
                    span += 1
                }
            }
            maxSpan = max(maxSpan, span)
        }
        return maxSpan
    }
}
#endif
