import SwiftUI
import UIKit
import Vision
import XCTest
@testable import Bain_Luck

@MainActor
final class SettledRows14704Tests: XCTestCase {

    private func renderTexts<V: View>(_ view: V, width: CGFloat = 358) throws -> [String] {
        let wrapped = view
            .frame(width: width, alignment: .leading)
            .padding()
            .background(Color.white)
            .environment(\.colorScheme, .light)
        let renderer = rendererForMeasurement(wrapped, at: .large)
        renderer.scale = 2
        let image = try XCTUnwrap(renderer.uiImage)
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
        let texts = try renderTexts(view)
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
            ]
        )

        let model = try XCTUnwrap(
            DiscoverRoundupCardModel.build(title: "End-of-year markets", contract: contract, now: fixedNow)
        )

        let row0 = model.rows[0]
        XCTAssertTrue(row0.isSettledResult)
        XCTAssertEqual(row0.settledResultLabel, "Yes")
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
        XCTAssertEqual(row2.formattedPercentText, "Settled")
        XCTAssertEqual(row2.fill, 0.0)
        XCTAssertFalse(row2.showsRowAgeMark)

        let view = DiscoverRoundupCardView(model: model, collectionRef: nil, now: fixedNow)
        let texts = try renderTexts(view)
        let joined = texts.joined(separator: " | ")
        XCTAssertFalse(joined.contains("99%"), "Settled roundup row must not print 99% chance: \(joined)")
        XCTAssertTrue(joined.contains("Yes"), "Settled roundup row must print settled verdict Yes: \(joined)")
        XCTAssertTrue(joined.contains("Settled"), "Settled roundup row without explicit result text must print Settled: \(joined)")
        XCTAssertTrue(joined.contains("42%"), "Open sibling roundup row must still print 42%: \(joined)")
    }
}
