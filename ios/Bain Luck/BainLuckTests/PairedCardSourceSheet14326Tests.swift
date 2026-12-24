import Foundation
import SwiftUI
import UIKit
import Vision
import XCTest
@testable import Bain_Luck

/// #14326: Tapping `(i)` on any Nominated or Wins number of a paired Discover card opens
/// `"Where this number comes from"` with a subtitle and headline for THAT stage's market —
/// never the whole-card `title` narrative (which on Oscars Best Actor cites `"at 46%"`
/// directly above `"97%"`).
@MainActor
final class PairedCardSourceSheet14326Tests: XCTestCase {

    private func decodePairedSet(_ json: String) throws -> PairedMetricSet {
        try JSONDecoder().decode(PairedMetricSet.self, from: Data(json.utf8))
    }

    private static let bestActorJSON = #"""
    {
      "set_id": "oscars-2027-best-actor",
      "category": "entertainment",
      "kicker": "OSCARS 2027 · BEST ACTOR",
      "title": "John Malkovich leads Best Actor at 46%, with 3 contenders at 75% or better to be nominated",
      "subtitle": "Top 6 actors by win %",
      "stage_1_label": "Nominated",
      "stage_2_label": "Wins",
      "stage_1_settled_yes_label": "Nominated",
      "stage_1_settled_no_label": "Not nominated",
      "stage_1_market": {
        "id": 5388752,
        "source": "kalshi",
        "name": "Oscar nominees: Best Actor"
      },
      "stage_2_market": {
        "id": 5869749,
        "source": "kalshi",
        "name": "Oscar winner: Best Actor"
      },
      "entries": [
        {
          "subject_key": "person:john-malkovich",
          "subject": "John Malkovich",
          "detail": "The Black Ball",
          "stage_1_market_id": 5388752,
          "stage_1_outcome": "John Malkovich",
          "stage_1_probability": 0.97,
          "stage_1_rendered_percent": 97,
          "stage_1_source_mark": {
            "state": "single",
            "sources": [
              {
                "key": "kalshi",
                "name": "Kalshi",
                "probability": 0.97,
                "observed_at": null,
                "reason": "observation_unknown"
              }
            ]
          },
          "stage_2_market_id": 5869749,
          "stage_2_outcome": "John Malkovich",
          "stage_2_probability": 0.46,
          "stage_2_rendered_percent": 46,
          "stage_2_source_mark": {
            "state": "single",
            "sources": [
              {
                "key": "kalshi",
                "name": "Kalshi",
                "probability": 0.46,
                "observed_at": null,
                "reason": "observation_unknown"
              }
            ]
          }
        },
        {
          "subject_key": "person:michael-b-jordan",
          "subject": "Michael B. Jordan",
          "detail": "Sinners",
          "stage_1_market_id": 5388752,
          "stage_1_outcome": "Michael B. Jordan",
          "stage_1_probability": 0.85,
          "stage_1_rendered_percent": 85,
          "stage_1_source_mark": {
            "state": "single",
            "sources": [
              {
                "key": "kalshi",
                "name": "Kalshi",
                "probability": 0.85,
                "observed_at": null,
                "reason": "observation_unknown"
              }
            ]
          },
          "stage_2_market_id": 5869749,
          "stage_2_outcome": "Michael B. Jordan",
          "stage_2_probability": 0.24,
          "stage_2_rendered_percent": 24,
          "stage_2_source_mark": {
            "state": "single",
            "sources": [
              {
                "key": "kalshi",
                "name": "Kalshi",
                "probability": 0.24,
                "observed_at": null,
                "reason": "observation_unknown"
              }
            ]
          }
        }
      ]
    }
    """#

    private static let nhlPlayoffsAndCupJSON = #"""
    {
      "set_id": "nhl-2026-27-playoffs-and-cup",
      "category": "hockey",
      "kicker": "NHL 2026–27 · PLAYOFF BERTH TO STANLEY CUP",
      "title": "Carolina Hurricanes leads Playoff Berth To Stanley Cup, with 9 teams at 75% or better to make the playoffs",
      "subtitle": "Top clubs by Stanley Cup %",
      "stage_1_label": "Make Playoffs",
      "stage_2_label": "Win Cup",
      "stage_1_settled_yes_label": "Made playoffs",
      "stage_1_settled_no_label": "Missed playoffs",
      "stage_1_market": {
        "id": 63068142,
        "source": "polymarket",
        "name": "Which teams will make the NHL Playoffs?"
      },
      "stage_2_market": {
        "id": 52755659,
        "source": "kalshi",
        "name": "2026-27 Stanley Cup® Final Winner"
      },
      "entries": [
        {
          "subject_key": "team:carolina-hurricanes",
          "subject": "Carolina Hurricanes",
          "detail": "Metropolitan",
          "stage_1_market_id": 63068142,
          "stage_1_outcome": "Carolina Hurricanes",
          "stage_1_probability": 0.91,
          "stage_1_rendered_percent": 91,
          "stage_1_source_mark": {
            "state": "single",
            "sources": [
              {
                "key": "polymarket",
                "name": "Polymarket",
                "probability": 0.91,
                "observed_at": null,
                "reason": "observation_unknown"
              }
            ]
          },
          "stage_2_market_id": 52755659,
          "stage_2_outcome": "Carolina Hurricanes",
          "stage_2_probability": 0.14,
          "stage_2_rendered_percent": 14,
          "stage_2_source_mark": {
            "state": "single",
            "sources": [
              {
                "key": "kalshi",
                "name": "Kalshi",
                "probability": 0.14,
                "observed_at": null,
                "reason": "observation_unknown"
              }
            ]
          }
        }
      ]
    }
    """#

    private func renderSheet(
        context: PairedMetricPresentation.PairedSourceSheetContext,
        width: CGFloat = 390,
        height: CGFloat = 380,
        scheme: ColorScheme
    ) throws -> UIImage {
        let mark = try XCTUnwrap(context.mark)
        let bg = scheme == .dark ? Color.black : Color(UIColor.systemGroupedBackground)
        let sheet = SourceMarkSheet(
            mark: mark,
            number: context.number,
            renderedPercent: context.renderedPercent,
            subject: context.subject,
            subtitle: context.subtitle
        )
        .frame(width: width, height: height, alignment: .topLeading)
        .background(bg)
        .environment(\.colorScheme, scheme)

        let host = hostForMeasurement(sheet, at: .large)
        host.overrideUserInterfaceStyle = scheme == .dark ? .dark : .light
        let scene = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first
        let window: UIWindow = scene.map { UIWindow(windowScene: $0) }
            ?? UIWindow(frame: CGRect(x: 0, y: 0, width: width, height: height))
        window.frame = CGRect(x: 0, y: 0, width: width, height: height)
        host.view.frame = window.bounds
        window.overrideUserInterfaceStyle = scheme == .dark ? .dark : .light
        window.rootViewController = host
        window.isHidden = false
        defer {
            window.isHidden = true
            window.rootViewController = nil
        }

        for _ in 0..<3 {
            host.view.setNeedsLayout()
            host.view.layoutIfNeeded()
            RunLoop.current.run(until: Date().addingTimeInterval(0.02))
        }

        let fmt = UIGraphicsImageRendererFormat()
        fmt.scale = 3.0
        return UIGraphicsImageRenderer(size: host.view.bounds.size, format: fmt).image { _ in
            _ = host.view.drawHierarchy(
                in: CGRect(origin: .zero, size: host.view.bounds.size),
                afterScreenUpdates: true
            )
        }
    }

    private func ocrStrings(_ image: UIImage) throws -> [String] {
        let cgImage = try XCTUnwrap(image.cgImage)
        var lines: [String] = []
        let request = VNRecognizeTextRequest { req, _ in
            let obs = (req.results as? [VNRecognizedTextObservation]) ?? []
            lines = obs.compactMap { $0.topCandidates(1).first?.string }
        }
        request.recognitionLevel = .accurate
        request.usesLanguageCorrection = false
        try VNImageRequestHandler(cgImage: cgImage, options: [:]).perform([request])
        return lines
    }

    private func writeCaptureIfConfigured(_ image: UIImage, filename: String) throws {
        guard let dir = ProcessInfo.processInfo.environment["BAINLUCK_CAPTURE_14326_DIR"],
              !dir.isEmpty else {
            return
        }
        let dirURL = URL(fileURLWithPath: dir, isDirectory: true)
        try FileManager.default.createDirectory(at: dirURL, withIntermediateDirectories: true)
        let data = try XCTUnwrap(image.pngData())
        try data.write(to: dirURL.appendingPathComponent(filename))
    }

    // MARK: - 1. Live-Shape Decoding & Stage-Specific Subtitles

    func testPairedMarketNamesDecodeAndDriveStageSpecificSubtitles() throws {
        let bestActor = try decodePairedSet(Self.bestActorJSON)
        XCTAssertEqual(bestActor.stage1Market?.name, "Oscar nominees: Best Actor")
        XCTAssertEqual(bestActor.stage2Market?.name, "Oscar winner: Best Actor")

        let malkovich = try XCTUnwrap(bestActor.entries.first)
        let runnerUp = try XCTUnwrap(bestActor.entries.last)

        let malkovichNom = PairedMetricPresentation.sourceSheetContext(for: malkovich, in: bestActor, stage: .stage1)
        XCTAssertEqual(malkovichNom.subject, "John Malkovich")
        XCTAssertEqual(malkovichNom.subtitle, "Oscar nominees: Best Actor")
        XCTAssertEqual(malkovichNom.renderedPercent, 97)
        XCTAssertFalse(malkovichNom.subtitle.contains("46%"))
        XCTAssertFalse(malkovichNom.subtitle.contains("leads Best Actor"))
        XCTAssertFalse(malkovichNom.subtitle.contains("75%"))

        let malkovichWins = PairedMetricPresentation.sourceSheetContext(for: malkovich, in: bestActor, stage: .stage2)
        XCTAssertEqual(malkovichWins.subject, "John Malkovich")
        XCTAssertEqual(malkovichWins.subtitle, "Oscar winner: Best Actor")
        XCTAssertEqual(malkovichWins.renderedPercent, 46)
        XCTAssertFalse(malkovichWins.subtitle.contains("leads Best Actor"))
        XCTAssertFalse(malkovichWins.subtitle.contains("75%"))

        let runnerNom = PairedMetricPresentation.sourceSheetContext(for: runnerUp, in: bestActor, stage: .stage1)
        let runnerWins = PairedMetricPresentation.sourceSheetContext(for: runnerUp, in: bestActor, stage: .stage2)
        XCTAssertEqual(runnerNom.subtitle, "Oscar nominees: Best Actor")
        XCTAssertEqual(runnerNom.renderedPercent, 85)
        XCTAssertEqual(runnerWins.subtitle, "Oscar winner: Best Actor")
        XCTAssertEqual(runnerWins.renderedPercent, 24)

        let nhl = try decodePairedSet(Self.nhlPlayoffsAndCupJSON)
        let hurricanes = try XCTUnwrap(nhl.entries.first)
        let nhlStage1 = PairedMetricPresentation.sourceSheetContext(for: hurricanes, in: nhl, stage: .stage1)
        let nhlStage2 = PairedMetricPresentation.sourceSheetContext(for: hurricanes, in: nhl, stage: .stage2)
        XCTAssertEqual(nhlStage1.subtitle, "Which teams will make the NHL Playoffs?")
        XCTAssertEqual(nhlStage2.subtitle, "2026-27 Stanley Cup® Final Winner")
        XCTAssertFalse(nhlStage1.subtitle.contains("Carolina Hurricanes leads"))
        XCTAssertFalse(nhlStage2.subtitle.contains("Carolina Hurricanes leads"))
        XCTAssertFalse(nhlStage1.subtitle.contains("75%"))
        XCTAssertFalse(nhlStage2.subtitle.contains("75%"))
    }

    // MARK: - 2. Fallback Without Market Name Never Leakes Set Headline

    func testMissingStageMarketNameFallsBackToFormattedKickerAndStageLabel() throws {
        let bestActor = try decodePairedSet(Self.bestActorJSON)
        let bestActorNoMarketNames = PairedMetricSet(
            setId: bestActor.setId,
            category: bestActor.category,
            kicker: bestActor.kicker,
            title: bestActor.title,
            subtitle: bestActor.subtitle,
            stage1Label: bestActor.stage1Label,
            stage2Label: bestActor.stage2Label,
            stage1SettledYesLabel: bestActor.stage1SettledYesLabel,
            stage1SettledNoLabel: bestActor.stage1SettledNoLabel,
            entries: bestActor.entries,
            preferredVisualForm: bestActor.preferredVisualForm,
            stage1Market: PairedStageMarketRef(id: 5388752, name: nil),
            stage2Market: PairedStageMarketRef(id: 5869749, name: "   "),
            stage1Settled: bestActor.stage1Settled
        )
        let malkovich = try XCTUnwrap(bestActorNoMarketNames.entries.first)
        let nomCtx = PairedMetricPresentation.sourceSheetContext(for: malkovich, in: bestActorNoMarketNames, stage: .stage1)
        let winCtx = PairedMetricPresentation.sourceSheetContext(for: malkovich, in: bestActorNoMarketNames, stage: .stage2)
        XCTAssertEqual(nomCtx.subtitle, "Oscars 2027 · Best Actor · Nominated")
        XCTAssertEqual(winCtx.subtitle, "Oscars 2027 · Best Actor · Wins")
        XCTAssertFalse(nomCtx.subtitle.contains("46%"))
        XCTAssertFalse(nomCtx.subtitle.contains("75%"))
        XCTAssertFalse(winCtx.subtitle.contains("75%"))

        let nhl = try decodePairedSet(Self.nhlPlayoffsAndCupJSON)
        let nhlNoMarketNames = PairedMetricSet(
            setId: nhl.setId,
            category: nhl.category,
            kicker: nhl.kicker,
            title: nhl.title,
            subtitle: nhl.subtitle,
            stage1Label: nhl.stage1Label,
            stage2Label: nhl.stage2Label,
            stage1SettledYesLabel: nhl.stage1SettledYesLabel,
            stage1SettledNoLabel: nhl.stage1SettledNoLabel,
            entries: nhl.entries,
            preferredVisualForm: nhl.preferredVisualForm,
            stage1Market: nil,
            stage2Market: nil,
            stage1Settled: nhl.stage1Settled
        )
        let hurricanes = try XCTUnwrap(nhlNoMarketNames.entries.first)
        let nhlFallbackS1 = PairedMetricPresentation.sourceSheetContext(for: hurricanes, in: nhlNoMarketNames, stage: .stage1)
        let nhlFallbackS2 = PairedMetricPresentation.sourceSheetContext(for: hurricanes, in: nhlNoMarketNames, stage: .stage2)
        XCTAssertTrue(nhlFallbackS1.subtitle.hasPrefix("NHL 2026–27 · "), "Must preserve NHL acronym: \(nhlFallbackS1.subtitle)")
        XCTAssertTrue(nhlFallbackS1.subtitle.hasSuffix(" · Make Playoffs"), "Unexpected fallback: \(nhlFallbackS1.subtitle)")
        XCTAssertTrue(nhlFallbackS2.subtitle.hasSuffix(" · Win Cup"), "Unexpected fallback: \(nhlFallbackS2.subtitle)")
        XCTAssertFalse(nhlFallbackS1.subtitle.contains("Carolina Hurricanes leads"))
        XCTAssertFalse(nhlFallbackS2.subtitle.contains("75%"))
    }

    // MARK: - 3. Source Regression Guard on DiscoverPairedMetricCardView

    func testDiscoverPairedMetricCardRoutesAllSourceSheetsThroughPresentationHelper() throws {
        let testsDir = URL(fileURLWithPath: #filePath).deletingLastPathComponent()
        let appRoot = testsDir.deletingLastPathComponent().appendingPathComponent("Bain Luck")
        let cardSource = try String(
            contentsOf: appRoot.appendingPathComponent("Components/DiscoverPairedMetricCardView.swift"),
            encoding: .utf8
        )

        let s1Start = try XCTUnwrap(cardSource.range(of: "private func stage1SourceMarkButton("))
        let s2Start = try XCTUnwrap(cardSource.range(of: "private func stage2SourceMarkButton(", range: s1Start.upperBound..<cardSource.endIndex))
        let s2End = try XCTUnwrap(cardSource.range(of: "private func stage1BarLine(", range: s2Start.upperBound..<cardSource.endIndex))

        let s1Body = String(cardSource[s1Start.lowerBound..<s2Start.lowerBound])
        let s2Body = String(cardSource[s2Start.lowerBound..<s2End.lowerBound])

        XCTAssertFalse(s1Body.contains("metricSet.title"), "Stage 1 source sheet must never pass whole-card metricSet.title")
        XCTAssertFalse(s2Body.contains("metricSet.title"), "Stage 2 source sheet must never pass whole-card metricSet.title")
        XCTAssertTrue(s1Body.contains("PairedMetricPresentation.sourceSheetContext(for: entry, in: metricSet, stage: .stage1)"))
        XCTAssertTrue(s2Body.contains("PairedMetricPresentation.sourceSheetContext(for: entry, in: metricSet, stage: .stage2)"))
        XCTAssertTrue(s1Body.contains("renderedPercent: ctx.renderedPercent"))
        XCTAssertTrue(s2Body.contains("renderedPercent: ctx.renderedPercent"))

        let directInitRegex = try NSRegularExpression(pattern: #"\bSourceMarkButton\("#)
        let nsSource = cardSource as NSString
        let buttonOccurrences = directInitRegex.numberOfMatches(
            in: cardSource,
            range: NSRange(location: 0, length: nsSource.length)
        )
        XCTAssertEqual(buttonOccurrences, 2, "Every paired-card Look 1 & Look 2 mark must route through stage1/stage2SourceMarkButton")
    }

    // MARK: - 4. 390pt Rendered Light & Dark Vision OCR Guard

    func testRendered390SourceSheetsShowOnlyMatchingStageCopyInLightAndDark() throws {
        let bestActor = try decodePairedSet(Self.bestActorJSON)
        let malkovich = try XCTUnwrap(bestActor.entries.first)

        let nomContext = PairedMetricPresentation.sourceSheetContext(for: malkovich, in: bestActor, stage: .stage1)
        let winsContext = PairedMetricPresentation.sourceSheetContext(for: malkovich, in: bestActor, stage: .stage2)

        for scheme in [ColorScheme.light, ColorScheme.dark] {
            let nomImage = try renderSheet(context: nomContext, width: 390, height: 380, scheme: scheme)
            let nomText = try ocrStrings(nomImage).joined(separator: "\n")
            XCTAssertTrue(nomText.contains("Where this number comes from"), "Missing sheet title (\(scheme)): \(nomText)")
            XCTAssertTrue(nomText.contains("John Malkovich"), "Missing subject (\(scheme)): \(nomText)")
            XCTAssertTrue(nomText.contains("Oscar nominees: Best Actor"), "Missing stage 1 market subtitle (\(scheme)): \(nomText)")
            XCTAssertTrue(nomText.contains("97%"), "Missing 97% headline (\(scheme)): \(nomText)")
            XCTAssertTrue(nomText.contains("From Kalshi"), "Missing attribution (\(scheme)): \(nomText)")
            XCTAssertFalse(nomText.contains("46%"), "Stage 1 sheet leaked Wins 46% (\(scheme)): \(nomText)")
            XCTAssertFalse(nomText.contains("leads Best Actor"), "Stage 1 sheet leaked card headline (\(scheme)): \(nomText)")
            XCTAssertFalse(nomText.contains("75%"), "Stage 1 sheet leaked nomination count clause (\(scheme)): \(nomText)")

            let filename = scheme == .light
                ? "after-14326-nominated-390-light.png"
                : "after-14326-nominated-390-dark.png"
            try writeCaptureIfConfigured(nomImage, filename: filename)
        }

        let winsLightImage = try renderSheet(context: winsContext, width: 390, height: 380, scheme: .light)
        let winsLightText = try ocrStrings(winsLightImage).joined(separator: "\n")
        XCTAssertTrue(winsLightText.contains("Where this number comes from"), "Missing Wins sheet title: \(winsLightText)")
        XCTAssertTrue(winsLightText.contains("John Malkovich"), "Missing Wins subject: \(winsLightText)")
        XCTAssertTrue(winsLightText.contains("Oscar winner: Best Actor"), "Missing stage 2 market subtitle: \(winsLightText)")
        XCTAssertTrue(winsLightText.contains("46%"), "Missing 46% headline: \(winsLightText)")
        XCTAssertTrue(winsLightText.contains("From Kalshi"), "Missing Wins attribution: \(winsLightText)")
        XCTAssertFalse(winsLightText.contains("97%"), "Stage 2 sheet leaked Nominated 97%: \(winsLightText)")
        XCTAssertFalse(winsLightText.contains("leads Best Actor"), "Stage 2 sheet leaked card headline: \(winsLightText)")
        XCTAssertFalse(winsLightText.contains("75%"), "Stage 2 sheet leaked nomination count clause: \(winsLightText)")
        try writeCaptureIfConfigured(winsLightImage, filename: "after-14326-wins-390-light.png")
    }
}
