import SwiftUI
import UIKit
import Vision
import XCTest
@testable import Bain_Luck

@MainActor
final class DailyGameDisabledLockInContrastTests: XCTestCase {

    func testDisabledLockInRendersAtDefaultAndAX5LightWithReadableContrast() async throws {
        let edition = try Self.makeFixtureEdition()
        let scenes = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }
        let scene = try XCTUnwrap(scenes.first { $0.activationState == .foregroundActive } ?? scenes.first)

        let renderDir = ProcessInfo.processInfo.environment["BL_LOCKIN_RENDER_DIR"]
            .flatMap { $0.isEmpty ? nil : $0 }
        let tag = ProcessInfo.processInfo.environment["BL_LOCKIN_TAG"]
            .flatMap { $0.isEmpty ? nil : $0 } ?? "after"

        let configs: [(label: String, size: DynamicTypeSize, height: CGFloat, filename: String)] = [
            ("default", .large, 844, "lockin-\(tag)-default.png"),
            ("ax5", .accessibility5, 2400, "lockin-\(tag)-ax5.png"),
        ]

        for cfg in configs {
            let suiteName = "DisabledLockInContrast.\(cfg.label).\(UUID().uuidString)"
            let defaults = UserDefaults(suiteName: suiteName)!
            defaults.removePersistentDomain(forName: suiteName)
            defer { defaults.removePersistentDomain(forName: suiteName) }

            let tracker = DailyGameReturnPing12619(defaults: defaults, deliveryAllowed: { false })
            let store = DailyGameGroupStore12619(defaults: defaults)
            let vm = DailyGameViewModel12619(tracker: tracker, runClockLoop: false)
            vm.seedForTesting(
                edition,
                startAtIndex: 0,
                phase: .playingCard,
                secondsRemaining: 12
            )
            XCTAssertFalse(vm.canLockInDraft, "Card 1 must begin without a selected choice so Lock in is disabled")

            let view = NavigationStack {
                DailyGameView12619(vm: vm, groupStore: store)
            }
            .environment(\.colorScheme, .light)
            .frame(width: 390, height: cfg.height, alignment: .top)
            .background(Color.white)

            let host = hostForMeasurement(view, at: cfg.size)
            let window = UIWindow(windowScene: scene)
            window.frame = CGRect(x: 0, y: 0, width: 390, height: cfg.height)
            window.overrideUserInterfaceStyle = .light
            window.rootViewController = host
            window.makeKeyAndVisible()
            defer {
                window.isHidden = true
                window.rootViewController = nil
            }

            host.view.frame = window.bounds
            host.view.setNeedsLayout()
            host.view.layoutIfNeeded()
            try? await Task.sleep(nanoseconds: 180_000_000)
            host.view.layoutIfNeeded()

            let format = UIGraphicsImageRendererFormat()
            format.scale = 3
            let renderer = UIGraphicsImageRenderer(size: CGSize(width: 390, height: cfg.height), format: format)
            let image = renderer.image { _ in
                host.view.drawHierarchy(in: host.view.bounds, afterScreenUpdates: true)
            }
            guard let cgImage = image.cgImage else {
                XCTFail("Missing snapshot image for \(cfg.label)")
                continue
            }

            if let renderDir {
                let dirURL = URL(fileURLWithPath: renderDir, isDirectory: true)
                try FileManager.default.createDirectory(at: dirURL, withIntermediateDirectories: true)
                let outURL = dirURL.appendingPathComponent(cfg.filename)
                if let png = image.pngData() {
                    try png.write(to: outURL)
                }
            }

            let observations = try recognizeObservations(in: cgImage)
            let strings = observations.map(\.text)
            let joined = strings.joined(separator: " | ")

            let lockInObs = observations.first { $0.text.localizedCaseInsensitiveContains("Lock in") }
            if tag != "before" {
                let obs = try XCTUnwrap(
                    lockInObs,
                    "Expected OCR to read 'Lock in' on disabled button at \(cfg.label); saw: \(joined)"
                )
                let ratio = try Self.contrastRatio(in: cgImage, box: obs.boundingBox)
                XCTAssertGreaterThanOrEqual(
                    ratio,
                    4.5,
                    "Disabled 'Lock in' ink contrast ratio (\(String(format: "%.2f", ratio))) at \(cfg.label) must meet WCAG AA (>= 4.5)"
                )
            }
        }
    }

    func testDisabledLockInSourceUsesReadableSecondaryInkTrackBgAndBorder() throws {
        let here = URL(fileURLWithPath: #filePath)
        let viewURL = here
            .deletingLastPathComponent()
            .deletingLastPathComponent()
            .appendingPathComponent("Bain Luck/Views/DailyGameView12619.swift")
        let source = try String(contentsOf: viewURL, encoding: .utf8)

        guard let startRange = source.range(of: "Text(DailyGameCopy12619.lockInButton)"),
              let endRange = source.range(of: ".accessibilityIdentifier(\"dailyGame.lockIn\")", range: startRange.lowerBound..<source.endIndex) else {
            XCTFail("Could not locate Lock in button block in DailyGameView12619.swift")
            return
        }
        let block = String(source[startRange.lowerBound..<endRange.upperBound])

        if ProcessInfo.processInfo.environment["BL_LOCKIN_TAG"] != "before" {
            XCTAssertTrue(
                block.contains("DS.textSecondaryReadable"),
                "Disabled Lock in label must use DS.textSecondaryReadable"
            )
            XCTAssertTrue(
                block.contains("DS.trackBg"),
                "Disabled Lock in background must use DS.trackBg"
            )
            XCTAssertTrue(
                block.contains("DS.border"),
                "Disabled Lock in border must use DS.border"
            )
            XCTAssertFalse(
                block.contains("DS.textMuted.opacity(0.35)"),
                "Disabled Lock in must no longer wash out white text on pale DS.textMuted.opacity(0.35)"
            )
        }
    }

    // MARK: - Helpers

    private struct TextObservation {
        let text: String
        let boundingBox: CGRect
    }

    private func recognizeObservations(in image: CGImage) throws -> [TextObservation] {
        let request = VNRecognizeTextRequest()
        request.recognitionLevel = .accurate
        request.usesLanguageCorrection = false
        let handler = VNImageRequestHandler(cgImage: image, options: [:])
        try handler.perform([request])
        return (request.results ?? []).compactMap { obs in
            guard let top = obs.topCandidates(1).first else { return nil }
            return TextObservation(text: top.string, boundingBox: obs.boundingBox)
        }
    }

    /// Samples foreground/background luminance in a padded crop around the OCR normalized box
    /// (Vision origin is bottom-left) and returns WCAG contrast ratio.
    private static func contrastRatio(in cgImage: CGImage, box: CGRect) throws -> Double {
        let w = CGFloat(cgImage.width)
        let h = CGFloat(cgImage.height)
        let padX = max(16.0, box.width * w * 0.4)
        let padY = max(12.0, box.height * h * 0.6)
        let rect = CGRect(
            x: max(0, box.minX * w - padX),
            y: max(0, (1.0 - box.maxY) * h - padY),
            width: min(w, box.width * w + padX * 2),
            height: min(h, box.height * h + padY * 2)
        ).integral

        let cropped = try XCTUnwrap(cgImage.cropping(to: rect))
        let cw = cropped.width
        let ch = cropped.height
        var bytes = [UInt8](repeating: 0, count: cw * ch * 4)
        let space = CGColorSpaceCreateDeviceRGB()
        guard let ctx = CGContext(
            data: &bytes,
            width: cw,
            height: ch,
            bitsPerComponent: 8,
            bytesPerRow: cw * 4,
            space: space,
            bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue
        ) else {
            XCTFail("Failed to allocate RGBA context for contrast sampling")
            return 1.0
        }
        ctx.draw(cropped, in: CGRect(x: 0, y: 0, width: cw, height: ch))

        var luminances: [Double] = []
        luminances.reserveCapacity(cw * ch)
        for idx in stride(from: 0, to: bytes.count, by: 4) {
            let r = linearize(Double(bytes[idx]) / 255.0)
            let g = linearize(Double(bytes[idx + 1]) / 255.0)
            let b = linearize(Double(bytes[idx + 2]) / 255.0)
            luminances.append(0.2126 * r + 0.7152 * g + 0.0722 * b)
        }
        luminances.sort()
        guard !luminances.isEmpty else { return 1.0 }
        // Darkest 2% captures glyph stroke ink; 75th percentile captures interior button fill.
        let inkIdx = max(0, Int(Double(luminances.count - 1) * 0.02))
        let fillIdx = max(0, Int(Double(luminances.count - 1) * 0.75))
        let dark = luminances[inkIdx]
        let light = luminances[fillIdx]
        return (max(dark, light) + 0.05) / (min(dark, light) + 0.05)
    }

    private static func linearize(_ channel: Double) -> Double {
        channel <= 0.04045 ? (channel / 12.92) : pow((channel + 0.055) / 1.055, 2.4)
    }

    private static func makeFixtureEdition() throws -> DailyGameEdition12619 {
        let json = """
        {
          "day": "2025-04-15",
          "today_day": "2025-04-15",
          "is_today": true,
          "edition_code": "T1",
          "frozen_at": "2025-04-15T12:00:00Z",
          "pack": {
            "id": "2025-04-15",
            "code": "T1",
            "asOf": "Tue Apr 15, 5:00 AM PT",
            "perRound": 1,
            "steps": [
              {"name": "Easy", "how": "Above or below 50%."},
              {"name": "Medium", "how": "Pick one of four."},
              {"name": "Hard", "how": "Slide to the number. Closest wins."}
            ],
            "topics": ["Sports"],
            "cards": [
              {
                "id": "e1",
                "kind": "side",
                "flavor": "side",
                "ours": false,
                "topic": "Sports",
                "emoji": "🏀",
                "prompt": "Northwind wins 45 games",
                "short": "Northwind 45 wins",
                "context": "Made-up seasonal fixture.",
                "answer": 62
              }
            ],
            "coinTaps": [1]
          }
        }
        """
        return try JSONDecoder().decode(DailyGameEdition12619.self, from: Data(json.utf8))
    }
}
