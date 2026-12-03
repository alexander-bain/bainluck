import SwiftUI
import UIKit
import Vision
import XCTest
@testable import Bain_Luck

/// #14225 (Decision `536: A`):
/// 1. `AboutBainLuckView212A` becomes the focused `"What a percentage means"` explainer,
///    holding no line from `AboutView` while preserving the worked `64%` card verbatim.
/// 2. `EntertainmentView`'s footer drops `"Not financial advice"`.
@MainActor
final class PercentageExplainerAndEntertainmentFooter14225Tests: XCTestCase {
    private static var viewsDirectory: URL {
        URL(fileURLWithPath: #filePath)
            .deletingLastPathComponent()
            .deletingLastPathComponent()
            .appendingPathComponent("Bain Luck/Views", isDirectory: true)
    }

    private func renderAndRecognize<V: View>(
        _ content: V,
        width: CGFloat,
        height: CGFloat,
        colorScheme: ColorScheme,
        size: DynamicTypeSize
    ) throws -> (UIImage, [String]) {
        let screen = NavigationStack {
            content
        }
        .environment(\.colorScheme, colorScheme)
        .frame(width: width, height: height)

        let host = hostForMeasurement(screen, at: size)
        let uiStyle: UIUserInterfaceStyle = colorScheme == .dark ? .dark : .light
        host.overrideUserInterfaceStyle = uiStyle
        host.view.frame = CGRect(origin: .zero, size: CGSize(width: width, height: height))

        let window: UIWindow
        if let scene = UIApplication.shared.connectedScenes.compactMap({ $0 as? UIWindowScene }).first {
            window = UIWindow(windowScene: scene)
        } else {
            window = UIWindow(frame: host.view.frame)
        }
        window.frame = host.view.frame
        window.overrideUserInterfaceStyle = uiStyle
        window.rootViewController = host
        window.isHidden = false
        defer {
            window.isHidden = true
            window.rootViewController = nil
        }

        let until = Date().addingTimeInterval(0.3)
        repeat {
            host.view.setNeedsLayout()
            host.view.layoutIfNeeded()
            RunLoop.current.run(until: Date().addingTimeInterval(0.02))
        } while Date() < until

        let fmt = UIGraphicsImageRendererFormat()
        fmt.scale = 3.0
        let image = UIGraphicsImageRenderer(bounds: host.view.bounds, format: fmt).image { ctx in
            if !host.view.drawHierarchy(in: host.view.bounds, afterScreenUpdates: true) {
                host.view.layer.render(in: ctx.cgContext)
            }
        }

        let req = VNRecognizeTextRequest()
        req.recognitionLevel = .accurate
        try VNImageRequestHandler(cgImage: XCTUnwrap(image.cgImage), options: [:]).perform([req])
        let lines = (req.results ?? []).compactMap { $0.topCandidates(1).first?.string }
        return (image, lines)
    }

    private func exportPNGIfRequested(_ image: UIImage, name: String) throws {
        let env = ProcessInfo.processInfo.environment
        guard let dir = env["BAINLUCK_14225_RENDER_DIR"], !dir.isEmpty else { return }
        let prefix = env["BAINLUCK_14225_PREFIX"].flatMap { $0.isEmpty ? nil : $0 } ?? "after"
        let outDir = URL(fileURLWithPath: dir, isDirectory: true)
        try FileManager.default.createDirectory(at: outDir, withIntermediateDirectories: true)
        let data = try XCTUnwrap(image.pngData())
        try data.write(to: outDir.appendingPathComponent("\(prefix)-\(name).png"))
    }

    private func normalizeLine(_ raw: String) -> String {
        raw.lowercased()
            .split(whereSeparator: \.isWhitespace)
            .joined(separator: " ")
    }

    private func assertNoTruncationOrMidWordBreaks(in lines: [String], label: String) {
        let joined = lines.joined(separator: "\n")
        XCTAssertFalse(
            joined.contains("…") || joined.contains("..."),
            "\(label) truncated with ellipsis:\n\(joined)"
        )
        let hyphenatedBreaks = lines.filter { line in
            let trimmed = line.trimmingCharacters(in: .whitespacesAndNewlines)
            guard trimmed.hasSuffix("-") else { return false }
            let chars = Array(trimmed)
            return chars.count >= 2 && chars[chars.count - 2].isLetter
        }
        XCTAssertTrue(
            hyphenatedBreaks.isEmpty,
            "\(label) broke word mid-line with hyphenation \(hyphenatedBreaks):\n\(joined)"
        )
    }

    func testPercentageExplainerHoldsNoLineFromAboutViewAndPreservesWorkedCard() throws {
        let viewURL = Self.viewsDirectory.appendingPathComponent("AboutBainLuckView212A.swift")
        let source = try String(contentsOf: viewURL, encoding: .utf8)

        // Source contracts for 536: A
        XCTAssertTrue(source.contains(#".navigationTitle("What a percentage means")"#))
        for forbiddenSource in [
            "About Bain Luck",
            "Combined from",
            "Back to Discover",
            "Discover",
            "Done",
            "AboutCopy12672.eyebrow",
            "AboutCopy12672.heroTitle",
            "AboutCopy12672.heroSubtitle",
            "headerRow",
            "taglineCard",
            "bottomCTA",
        ] {
            XCTAssertFalse(
                source.contains(forbiddenSource),
                "AboutBainLuckView212A.swift must not contain '\(forbiddenSource)'"
            )
        }
        for requiredWorkedCardSource in [
            #"Text("What \(AboutCopy12672.examplePercent) means")"#,
            #"Text("About 2 times out of 3 — not a sure thing.")"#,
            #"Text("Across 10 games where a team starts at 64%:")"#,
            #"The 64% favorite wins 6 or 7 times, and the 36% underdog still wins 3 or 4 times."#,
        ] {
            XCTAssertTrue(
                source.contains(requiredWorkedCardSource),
                "AboutBainLuckView212A.swift must preserve worked card text: \(requiredWorkedCardSource)"
            )
        }

        // Rendered OCR comparison on 390pt Light vs AboutView, plus Dark and AX5
        let (_, aboutLines) = try renderAndRecognize(
            AboutView().environmentObject(NavigationCoordinator()),
            width: 390,
            height: 1520,
            colorScheme: .light,
            size: .large
        )
        let aboutNormalizedLines = Set(
            aboutLines
                .map(normalizeLine)
                .filter { $0.count > 2 && $0 != "64%" }
        )

        let specs: [(name: String, height: CGFloat, scheme: ColorScheme, size: DynamicTypeSize)] = [
            ("light-390", 844, .light, .large),
            ("dark-390", 844, .dark, .large),
            ("ax5-390", 1620, .light, .accessibility5),
        ]

        for spec in specs {
            let (image, lines) = try renderAndRecognize(
                AboutBainLuckView212A(),
                width: 390,
                height: spec.height,
                colorScheme: spec.scheme,
                size: spec.size
            )
            try exportPNGIfRequested(image, name: spec.name)

            assertNoTruncationOrMidWordBreaks(in: lines, label: spec.name)

            let normalizedLines = lines
                .map(normalizeLine)
                .filter { $0.count > 2 && $0 != "64%" }
            let sharedWithAboutView = normalizedLines.filter { aboutNormalizedLines.contains($0) }
            XCTAssertTrue(
                sharedWithAboutView.isEmpty,
                "\(spec.name) shared lines with AboutView: \(sharedWithAboutView)\nExplainer OCR:\n\(lines.joined(separator: "\n"))"
            )

            let normalizedFull = normalizeLine(lines.joined(separator: " "))
            for requiredFragment in [
                "what a percentage means",
                "what 64% means",
                "about 2 times out of 3",
                "across 10 games",
                "the 64% favorite wins 6 or 7 times",
                "36% happening.",
            ] {
                XCTAssertTrue(
                    normalizedFull.contains(requiredFragment),
                    "\(spec.name) missing required fragment '\(requiredFragment)'\nOCR:\n\(lines.joined(separator: "\n"))"
                )
            }

            for forbiddenFragment in [
                "about bain luck",
                "real score",
                "back to discover",
                "combined from",
            ] {
                XCTAssertFalse(
                    normalizedFull.contains(forbiddenFragment),
                    "\(spec.name) still rendered forbidden fragment '\(forbiddenFragment)'\nOCR:\n\(lines.joined(separator: "\n"))"
                )
            }

            for aboutString in AboutCopy12672.allCopyStrings where aboutString != AboutCopy12672.examplePercent {
                let normalizedAboutString = normalizeLine(aboutString)
                XCTAssertFalse(
                    normalizedFull.contains(normalizedAboutString),
                    "\(spec.name) rendered AboutView copy '\(aboutString)'"
                )
            }
        }
    }

    func testEntertainmentFooterHasNoAdvice() throws {
        let viewURL = Self.viewsDirectory.appendingPathComponent("EntertainmentView.swift")
        let source = try String(contentsOf: viewURL, encoding: .utf8)

        XCTAssertFalse(
            source.localizedCaseInsensitiveContains("advice"),
            "EntertainmentView.swift must not contain 'advice'"
        )
        XCTAssertFalse(
            source.contains("Not financial advice"),
            "EntertainmentView.swift must not contain 'Not financial advice'"
        )
        XCTAssertTrue(
            source.contains(#"Text("\(data.totalMarkets) markets")"#),
            "EntertainmentView.swift footer must keep 'Text(\"\\(data.totalMarkets) markets\")'"
        )
    }
}
