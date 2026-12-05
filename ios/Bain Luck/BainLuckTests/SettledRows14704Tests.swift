import SwiftUI
import UIKit
import Vision
import XCTest
@testable import Bain_Luck

@MainActor
final class SettledRows14704Tests: XCTestCase {

    private func renderOutDir() -> URL? {
        guard let dir = ProcessInfo.processInfo.environment["BL_14704_RENDER_DIR"]
            ?? ProcessInfo.processInfo.environment["TEST_RUNNER_BL_14704_RENDER_DIR"],
              !dir.isEmpty else {
            return nil
        }
        let url = URL(fileURLWithPath: dir, isDirectory: true)
        try? FileManager.default.createDirectory(at: url, withIntermediateDirectories: true)
        return url
    }

    private func renderTexts<V: View>(
        _ view: V,
        width: CGFloat = 390,
        dynamicType: DynamicTypeSize = .large,
        saveAs filename: String? = nil
    ) throws -> [String] {
        let wrapped = view
            .frame(width: width - 32, alignment: .leading)
            .padding(16)
            .background(Color.white)
            .environment(\.colorScheme, .light)
        let renderer = rendererForMeasurement(wrapped, at: dynamicType)
        renderer.scale = 2
        let image = try XCTUnwrap(renderer.uiImage)
        if let filename, let outDir = renderOutDir(), let data = image.pngData() {
            try data.write(to: outDir.appendingPathComponent(filename))
        }
        let cg = try XCTUnwrap(image.cgImage)

        var lines: [String] = []
        let request = VNRecognizeTextRequest { req, _ in
            let obs = (req.results as? [VNRecognizedTextObservation]) ?? []
            lines = obs.compactMap { $0.topCandidates(1).first?.string }
        }
        request.recognitionLevel = .accurate
        try VNImageRequestHandler(cgImage: cg, options: [:]).perform([request])
        return lines
    }

    // MARK: - Row 2: Fallback player prop field shows verdict without percentage or bar

    func testGradedFallbackPlayerPropFieldReadsResultWithNoPercentageOrBar() throws {
        XCTAssertEqual(PlayerPropsCardView.fieldResultText(hit: true), "✓ Happened")
        XCTAssertEqual(PlayerPropsCardView.fieldResultText(hit: false), "✗ Did not happen")
        XCTAssertNil(PlayerPropsCardView.fieldResultText(hit: nil))

        let dec = JSONDecoder()
        dec.keyDecodingStrategy = .convertFromSnakeCase
        let json = """
        [
         {"market_name": "Seattle vs Washington: Most Rushing Yards", "outcome_name": "Jacory Croskey-Merritt",
          "threshold": null, "over_probability": 0.85, "pregame_mark": 0.27, "hit": true, "source": "kalshi"},
         {"market_name": "Seattle vs Washington: Most Rushing Yards", "outcome_name": "Jadarian Price",
          "threshold": null, "over_probability": 0.15, "pregame_mark": 0.47, "hit": false, "source": "kalshi"}
        ]
        """
        let props = try dec.decode([GameMarketPlayerProp].self, from: Data(json.utf8))
        let view = PlayerPropsCardView(
            playerProps: props,
            homeTeam: "Washington Commanders",
            awayTeam: "Seattle Seahawks",
            homeColor: DS.blue,
            awayColor: DS.purple,
            eventStatus: "completed",
            commenceTime: Date(timeIntervalSince1970: 1_790_553_600),
            sportKey: "americanfootball_nfl"
        )
        let texts = try renderTexts(view, saveAs: "14704-props-field-default-390.png")
        let joined = texts.joined(separator: " | ")
        XCTAssertTrue(joined.contains("Happened"), "Graded fallback player prop row must print Happened: \(joined)")
        XCTAssertTrue(joined.contains("Did not happen"), "Graded fallback losing prop row must print Did not happen: \(joined)")
        XCTAssertFalse(joined.contains("85%"), "Graded fallback row must not print stale 85% probability: \(joined)")
        XCTAssertFalse(joined.contains("15%"), "Graded fallback row must not print stale 15% probability: \(joined)")
    }

    // MARK: - Row 3: Settled Discover roundup row shows settled result without probability or pulse

    func testSettledDiscoverRoundupRowModelsAndViewsOmitPercentagesAndAgeMarks() throws {
        let fixedNow = Date(timeIntervalSince1970: 1_796_418_000)
        let settledMark = SourceMark(
            state: .settled,
            sources: [],
            settled: .init(source: "Kalshi", result: "Yes", at: "2026-12-03T18:00:00Z")
        )
        let liveMark = SourceMark(
            state: .single,
            sources: [.init(key: "kalshi", name: "Kalshi", probability: 0.42, observedAt: "2026-12-04T20:00:00Z")]
        )
        let losingSettledMark = SourceMark(
            state: .settled,
            sources: [],
            settled: .init(source: "Kalshi", result: "No", at: "2026-12-03T18:00:00Z")
        )
        let fallbackSettledMark = SourceMark(
            state: .settled,
            sources: [],
            settled: .init(source: "Polymarket", result: nil, at: "2026-12-03T18:00:00Z")
        )

        let contract = FeedRoundupContract(
            kicker: "AWARDS & EVENTS",
            footer: "Full board",
            order: "canonical",
            rows: [
                FeedRoundupRow(
                    marketId: 101,
                    outcomeId: 1,
                    label: "Winner announced early",
                    probability: 0.99,
                    renderedPercent: 99,
                    observedAt: "2026-12-01T12:00:00Z",
                    sourceMark: settledMark
                ),
                FeedRoundupRow(
                    marketId: 102,
                    outcomeId: 2,
                    label: "Surprise upset",
                    probability: 0.42,
                    renderedPercent: 42,
                    observedAt: "2026-12-04T20:00:00Z",
                    sourceMark: liveMark
                ),
                FeedRoundupRow(
                    marketId: 103,
                    outcomeId: 3,
                    label: "Settled without text",
                    probability: 0.01,
                    renderedPercent: 1,
                    observedAt: "2026-12-01T12:00:00Z",
                    sourceMark: fallbackSettledMark
                ),
                FeedRoundupRow(
                    marketId: 104,
                    outcomeId: 4,
                    label: "Longshot outcome misses",
                    probability: 0.12,
                    renderedPercent: 12,
                    observedAt: "2026-12-01T12:00:00Z",
                    sourceMark: losingSettledMark
                ),
            ]
        )

        let model = try XCTUnwrap(
            DiscoverRoundupCardModel.build(title: "End-of-year markets", contract: contract, now: fixedNow)
        )

        let row0 = model.rows[0]
        XCTAssertTrue(row0.isSettledResult)
        XCTAssertEqual(row0.settledResultLabel, "Yes")
        XCTAssertEqual(row0.settledResultTone, .positive)
        XCTAssertEqual(row0.formattedPercentText, "Yes")
        XCTAssertEqual(row0.fill, 0.0)
        XCTAssertFalse(row0.showsRowAgeMark)

        let row1 = model.rows[1]
        XCTAssertFalse(row1.isSettledResult)
        XCTAssertNil(row1.settledResultLabel)
        XCTAssertEqual(row1.formattedPercentText, "42%")

        let row2 = model.rows[2]
        XCTAssertTrue(row2.isSettledResult)
        XCTAssertEqual(row2.settledResultLabel, "Settled")
        XCTAssertEqual(row2.settledResultTone, .neutral)
        XCTAssertEqual(row2.formattedPercentText, "Settled")
        XCTAssertEqual(row2.fill, 0.0)
        XCTAssertFalse(row2.showsRowAgeMark)

        let row3 = model.rows[3]
        XCTAssertTrue(row3.isSettledResult)
        XCTAssertEqual(row3.settledResultLabel, "No")
        XCTAssertEqual(row3.settledResultTone, .negative)
        XCTAssertEqual(row3.fill, 0.0)

        let view = DiscoverRoundupCardView(model: model, collectionRef: nil, now: fixedNow)
        let texts = try renderTexts(view, saveAs: "14704-roundup-standard-default-390.png")
        let joined = texts.joined(separator: " | ")
        XCTAssertFalse(joined.contains("99%"), "Settled roundup row must not print 99% chance: \(joined)")
        XCTAssertFalse(joined.contains("12%"), "Losing settled roundup row must not print 12% chance: \(joined)")
        XCTAssertTrue(joined.contains("Yes"), "Settled roundup row must print settled verdict Yes: \(joined)")
        XCTAssertTrue(joined.contains("No"), "Losing settled roundup row must print No: \(joined)")
        XCTAssertTrue(joined.contains("Settled"), "Settled roundup row without explicit result text must print Settled: \(joined)")
        XCTAssertTrue(joined.contains("42%"), "Open sibling roundup row must still print 42%: \(joined)")

        // Strip layout (3-up ScheduleStrip) at default + AX5 390pt Light
        let stripContract = FeedRoundupContract(
            kicker: "TOURNAMENT STRIP",
            footer: "Full schedule",
            order: "canonical",
            presentation: "strip",
            rows: [
                FeedRoundupRow(
                    marketId: 201,
                    outcomeId: 1,
                    label: "Opening match",
                    opponentLabel: "Player A",
                    dateLabel: "Dec 3",
                    probability: 0.78,
                    renderedPercent: 78,
                    observedAt: "2026-12-01T12:00:00Z",
                    sourceMark: settledMark
                ),
                FeedRoundupRow(
                    marketId: 202,
                    outcomeId: 2,
                    label: "Second match",
                    opponentLabel: "Player B",
                    dateLabel: "Dec 3",
                    probability: 0.22,
                    renderedPercent: 22,
                    observedAt: "2026-12-01T12:00:00Z",
                    sourceMark: losingSettledMark
                ),
                FeedRoundupRow(
                    marketId: 203,
                    outcomeId: 3,
                    label: "Third match",
                    opponentLabel: "Player C",
                    dateLabel: "Dec 3",
                    probability: 0.55,
                    renderedPercent: 55,
                    observedAt: "2026-12-04T20:00:00Z",
                    sourceMark: liveMark
                ),
            ]
        )
        let stripModel = try XCTUnwrap(
            DiscoverRoundupCardModel.build(title: "Three matches", contract: stripContract, now: fixedNow)
        )
        XCTAssertEqual(stripModel.presentation, .strip)
        let stripView = DiscoverRoundupCardView(model: stripModel, collectionRef: nil, now: fixedNow)
        let stripDefaultTexts = try renderTexts(
            stripView,
            dynamicType: .large,
            saveAs: "14704-roundup-strip-default-390.png"
        )
        let stripJoinedDefault = stripDefaultTexts.joined(separator: " | ")
        XCTAssertFalse(stripJoinedDefault.contains("78%"))
        XCTAssertFalse(stripJoinedDefault.contains("22%"))
        XCTAssertTrue(stripJoinedDefault.contains("Yes"))
        XCTAssertTrue(stripJoinedDefault.contains("No"))
        XCTAssertTrue(stripJoinedDefault.contains("55%"))

        let stripTexts = try renderTexts(
            stripView,
            dynamicType: .accessibility5,
            saveAs: "14704-roundup-strip-ax5-390.png"
        )
        let stripJoined = stripTexts.joined(separator: " | ")
        XCTAssertFalse(stripJoined.isEmpty)
        XCTAssertFalse(stripJoined.contains("78%"), "Settled strip tile must not print 78%: \(stripJoined)")
        XCTAssertFalse(stripJoined.contains("22%"), "Settled strip tile must not print 22%: \(stripJoined)")
    }
}
