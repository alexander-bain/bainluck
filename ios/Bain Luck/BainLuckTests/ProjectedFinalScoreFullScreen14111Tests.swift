import SwiftUI
import UIKit
import Vision
import XCTest
@testable import Bain_Luck

/// #14111 — Projected final score chart:
/// 1. Expanding on iOS opens `.fullScreenCover` and fills the screen vertically (`maxHeight: .infinity`)
///    like `OddsChartView`, rather than a scrollable sheet with a fixed 400 pt plot.
/// 2. All user-facing titles/copy say "Projected final score" (not "Projected final points").
@MainActor
final class ProjectedFinalScoreFullScreen14111Tests: XCTestCase {

    private final class TraitContainer14111: UIViewController {
        let child: UIViewController
        let traits: UITraitCollection

        init(child: UIViewController, traits: UITraitCollection) {
            self.child = child
            self.traits = traits
            super.init(nibName: nil, bundle: nil)
        }

        required init?(coder: NSCoder) { fatalError("unused") }

        override func viewDidLoad() {
            super.viewDidLoad()
            addChild(child)
            child.view.frame = view.bounds
            child.view.autoresizingMask = [.flexibleWidth, .flexibleHeight]
            view.addSubview(child.view)
            child.didMove(toParent: self)
            setOverrideTraitCollection(traits, forChild: child)
        }
    }

    private func projectDir() -> URL {
        URL(fileURLWithPath: #filePath)
            .deletingLastPathComponent() // BainLuckTests
            .deletingLastPathComponent() // Bain Luck (project dir)
    }

    private func stripSwiftComments(_ source: String) -> String {
        var result = source
        while let start = result.range(of: "/*"),
              let end = result.range(of: "*/", range: start.upperBound..<result.endIndex) {
            result.removeSubrange(start.lowerBound..<end.upperBound)
        }
        return result
            .split(separator: "\n", omittingEmptySubsequences: false)
            .map { line -> String in
                let s = String(line)
                if let range = s.range(of: "//") {
                    // Only strip line comments outside URL schemes (`https://`).
                    let prefix = s[..<range.lowerBound]
                    if !prefix.hasSuffix(":") {
                        return String(prefix)
                    }
                }
                return s
            }
            .joined(separator: "\n")
    }

    func testFullScreenPresentationAndZeroProjectedFinalPointsInAppCode() throws {
        let chartURL = projectDir().appendingPathComponent("Bain Luck/Components/ProjectedFinalPointsChartView.swift")
        let chartSource = try String(contentsOf: chartURL, encoding: .utf8)

        XCTAssertTrue(
            chartSource.contains(".fullScreenCover(isPresented: $expanded)"),
            "iOS expand presentation must use .fullScreenCover matching OddsChartView"
        )
        XCTAssertTrue(
            chartSource.contains("maxHeight: .infinity"),
            "Full-screen chart plot must expand vertically to fill the screen"
        )
        XCTAssertEqual(ProjectedFinalPointsChartView.title, "Projected final score")

        // Sweep every non-test Swift file under Bain Luck/ for any stray "projected final points" copy.
        let appRoot = projectDir().appendingPathComponent("Bain Luck", isDirectory: true)
        let enumerator = try XCTUnwrap(FileManager.default.enumerator(at: appRoot, includingPropertiesForKeys: nil))
        var offendingFiles: [String] = []
        for case let fileURL as URL in enumerator where fileURL.pathExtension == "swift" {
            let content = stripSwiftComments(try String(contentsOf: fileURL, encoding: .utf8))
            if content.localizedCaseInsensitiveContains("projected final points") {
                offendingFiles.append(fileURL.lastPathComponent)
            }
        }
        XCTAssertEqual(offendingFiles, [], "Non-test app code still contains 'projected final points': \(offendingFiles)")
    }

    private func makeLiveCelticsMavsSample() throws -> (ProjectedFinalPointsSeries.Input, [PeriodMarkerPayload]) {
        let day = "2026-11-30"
        func rec(_ hhmm: String, _ home: Double, _ away: Double, _ prob: Double) -> String {
            #"{"timestamp":"\#(day)T\#(hhmm):00+00:00","home_probability":\#(prob),"projected_home_score":\#(home),"projected_away_score":\#(away),"kind":"recorded","observed_at":"\#(day)T\#(hhmm):15+00:00"}"#
        }
        let json = """
        {
          "event_id": 286001,
          "home_team": "Boston Celtics",
          "away_team": "Dallas Mavericks",
          "status": "live",
          "completed_at": null,
          "history": [],
          "bookmaker_history": {
            "draftkings": [
              \(rec("22:50", 110, 105, 0.62)),
              \(rec("23:05", 111, 104, 0.65)),
              \(rec("23:30", 113, 103, 0.70)),
              \(rec("23:55", 112, 103, 0.68))
            ]
          },
          "score_history": [
            {"timestamp": "\(day)T23:02:00+00:00", "home_score": 0, "away_score": 0},
            {"timestamp": "\(day)T23:25:00+00:00", "home_score": 28, "away_score": 24},
            {"timestamp": "\(day)T23:55:00+00:00", "home_score": 57, "away_score": 47}
          ],
          "period_markers": [
            {"timestamp": "\(day)T23:02:00+00:00", "period": "1st Quarter", "precision": "first_seen", "source": "espn_state", "not_before": "\(day)T23:02:00+00:00"},
            {"timestamp": "\(day)T23:30:00+00:00", "period": "2nd Quarter", "precision": "first_seen", "source": "espn_state", "not_before": "\(day)T23:30:00+00:00"}
          ]
        }
        """
        let dec = JSONDecoder()
        dec.keyDecodingStrategy = .convertFromSnakeCase
        let h = try dec.decode(EventHistoryResponse.self, from: Data(json.utf8))
        let input = try XCTUnwrap(ProjectedFinalPointsMount.input(
            sportKey: "basketball_nba",
            eventStatus: "live",
            history: h,
            finalHome: 57,
            finalAway: 47,
            asOf: "2026-11-30T23:58:00Z".asDate!
        ))
        return (input, h.periodMarkers ?? [])
    }

    func testInlineAndFullScreenProjectedFinalScoreRenderAndCopyAndFullHeight() async throws {
        let (input, markers) = try makeLiveCelticsMavsSample()
        let series = try XCTUnwrap(ProjectedFinalPointsSeries.build(input))
        XCTAssertTrue(ProjectedFinalPointsChartView.legend(for: series).contains("projected final score"))
        XCTAssertFalse(ProjectedFinalPointsChartView.legend(for: series).localizedCaseInsensitiveContains("projected final points"))
        XCTAssertTrue(ProjectedFinalPointsChartView.sourceExplanation(for: series).contains("projected final score"))
        XCTAssertFalse(ProjectedFinalPointsChartView.sourceExplanation(for: series).localizedCaseInsensitiveContains("projected final points"))

        let makeChart = {
            ProjectedFinalPointsChartView(
                input: input,
                homeTeam: "Boston Celtics",
                awayTeam: "Dallas Mavericks",
                homeColor: .green,
                awayColor: .blue,
                periodMarkers: markers,
                sportKey: "basketball_nba",
                pageProjectedPair: (away: 103, home: 112)
            )
        }

        let outDir = ProcessInfo.processInfo.environment["TEST_RUNNER_BUILDER_C_RENDER_14111_DIR"]
            ?? ProcessInfo.processInfo.environment["BUILDER_C_RENDER_14111_DIR"]
        if let outDir, !outDir.isEmpty {
            try FileManager.default.createDirectory(atPath: outDir, withIntermediateDirectories: true)
        }

        for (scheme, sTag) in [(ColorScheme.light, "light"), (ColorScheme.dark, "dark")] {
            let inlineImg = await renderViewport(
                view: ScrollView { makeChart().padding() },
                width: 390,
                height: 540,
                scheme: scheme,
                dynamicTypeSize: .large
            )
            let inlineOCR = try ocrLines(inlineImg).joined(separator: " ")
            XCTAssertTrue(inlineOCR.contains("Projected final score"), "Inline (\(sTag)) missing 'Projected final score': \(inlineOCR)")
            XCTAssertFalse(inlineOCR.localizedCaseInsensitiveContains("Projected final points"), "Inline (\(sTag)) still prints 'points': \(inlineOCR)")

            let fullView = makeChart().fullscreenViewForTesting()
            let fullImg = await renderViewport(
                view: fullView,
                width: 390,
                height: 844,
                scheme: scheme,
                dynamicTypeSize: .large
            )
            let fullObservations = try ocrObservations(fullImg)
            let fullOCR = fullObservations.map(\.0).joined(separator: " ")
            XCTAssertTrue(fullOCR.contains("Projected final score"), "Fullscreen (\(sTag)) missing 'Projected final score': \(fullOCR)")
            XCTAssertTrue(fullOCR.contains("Done"), "Fullscreen (\(sTag)) missing Done toolbar button: \(fullOCR)")
            XCTAssertFalse(fullOCR.localizedCaseInsensitiveContains("Projected final points"), "Fullscreen (\(sTag)) still prints 'points': \(fullOCR)")
            XCTAssertTrue(fullOCR.contains("112 projected") && fullOCR.contains("103 projected"), "Fullscreen (\(sTag)) missing projected score readout: \(fullOCR)")
            let disclosureObs = try XCTUnwrap(
                fullObservations.first { $0.0.localizedCaseInsensitiveContains("How to read this") },
                "Fullscreen (\(sTag)) missing 'How to read this' footer in \(fullOCR)"
            )
            // Vision coordinates have y=0 at the bottom of the image and y=1 at the top.
            // Filling an 844pt screen pushes "How to read this" into the bottom 12% (maxY < 0.12 -> top > 742pt).
            let disclosureTopPt = (1.0 - disclosureObs.1.maxY) * 844.0
            XCTAssertGreaterThan(disclosureTopPt, 720, "Fullscreen (\(sTag)) plot did not expand vertically to fill 844pt screen (disclosure top=\(disclosureTopPt)pt)")

            if let outDir, !outDir.isEmpty {
                let dir = URL(fileURLWithPath: outDir, isDirectory: true)
                try XCTUnwrap(inlineImg.pngData()).write(to: dir.appendingPathComponent("inline-\(sTag)-390.png"))
                try XCTUnwrap(fullImg.pngData()).write(to: dir.appendingPathComponent("fullscreen-\(sTag)-390.png"))
            }
        }

        let ax5Img = await renderViewport(
            view: makeChart().fullscreenViewForTesting(),
            width: 390,
            height: 1050,
            scheme: .light,
            dynamicTypeSize: .accessibility5
        )
        let ax5OCR = try ocrLines(ax5Img).joined(separator: " ")
        XCTAssertTrue(ax5OCR.contains("Projected final score"), "AX5 fullscreen missing title: \(ax5OCR)")
        XCTAssertFalse(ax5OCR.contains("…"), "AX5 fullscreen truncated text: \(ax5OCR)")
        if let outDir, !outDir.isEmpty {
            let dir = URL(fileURLWithPath: outDir, isDirectory: true)
            try XCTUnwrap(ax5Img.pngData()).write(to: dir.appendingPathComponent("fullscreen-ax5-390.png"))
        }
    }

    private func renderViewport<V: View>(
        view: V,
        width: CGFloat,
        height: CGFloat,
        scheme: ColorScheme,
        dynamicTypeSize: DynamicTypeSize
    ) async -> UIImage {
        let uiContentSize: UIContentSizeCategory = dynamicTypeSize.isAccessibilitySize
            ? .accessibilityExtraExtraExtraLarge
            : .large
        let bg = scheme == .dark ? Color.black : Color(UIColor.systemGroupedBackground)
        let wrapped = view
            .frame(width: width, height: height, alignment: .topLeading)
            .background(bg)
            .environment(\.horizontalSizeClass, .compact)
            .environment(\.colorScheme, scheme)
            .environment(\.dynamicTypeSize, dynamicTypeSize)

        let host = hostForMeasurement(wrapped, at: dynamicTypeSize)
        let traits = UITraitCollection(traitsFrom: [
            UITraitCollection(horizontalSizeClass: .compact),
            UITraitCollection(userInterfaceStyle: scheme == .dark ? .dark : .light),
            UITraitCollection(preferredContentSizeCategory: uiContentSize),
        ])
        let container = TraitContainer14111(child: host, traits: traits)
        let frame = CGRect(x: 0, y: 0, width: width, height: height)
        container.view.frame = frame

        let scene = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first
        let window: UIWindow = scene.map { UIWindow(windowScene: $0) } ?? UIWindow(frame: frame)
        window.frame = frame
        window.overrideUserInterfaceStyle = scheme == .dark ? .dark : .light
        window.rootViewController = container
        window.isHidden = false
        window.makeKeyAndVisible()
        defer {
            window.isHidden = true
            window.rootViewController = nil
        }

        for _ in 0..<8 {
            container.view.setNeedsLayout()
            container.view.layoutIfNeeded()
            try? await Task.sleep(for: .milliseconds(70))
        }

        let fmt = UIGraphicsImageRendererFormat()
        fmt.scale = 2.0
        fmt.opaque = true
        return UIGraphicsImageRenderer(size: frame.size, format: fmt).image { _ in
            container.view.drawHierarchy(in: container.view.bounds, afterScreenUpdates: true)
        }
    }

    private func ocrLines(_ image: UIImage) throws -> [String] {
        try ocrObservations(image).map(\.0)
    }

    private func ocrObservations(_ image: UIImage) throws -> [(String, CGRect)] {
        let cg = try XCTUnwrap(image.cgImage)
        let req = VNRecognizeTextRequest()
        req.recognitionLevel = .accurate
        req.usesLanguageCorrection = false
        try VNImageRequestHandler(cgImage: cg).perform([req])
        return (req.results ?? []).compactMap { obs in
            guard let candidate = obs.topCandidates(1).first?.string else { return nil }
            return (candidate, obs.boundingBox)
        }
    }
}
