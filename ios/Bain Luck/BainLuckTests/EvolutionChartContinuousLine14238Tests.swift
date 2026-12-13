import XCTest
@testable import Bain_Luck

/// #14238 / #11989 — continuous lines on long-range and sparse iPhone futures charts.
///
/// Reproduces the two 90-day single-outcome PG14 dense SQL bucket shapes (`01:00 UTC`
/// alternating `[16h, 2h]` vs `03:00 UTC` alternating `[2h, 16h]` over 155 points)
/// and a 180-day multi-gap series, confirming `EvolutionChartView.chartPoints` keeps
/// every leg on a single run (`0`), emits zero `EvolutionGapBridge` splits, and sets
/// no standalone isolated-point marks (`standsAlone == false`).
@MainActor
final class EvolutionChartContinuousLine14238Tests: XCTestCase {
    private static let outcomeName = "Kansas City Chiefs"

    private static func isoTimestamp(_ date: Date) -> String {
        let f = DateFormatter()
        f.locale = Locale(identifier: "en_US_POSIX")
        f.timeZone = TimeZone(identifier: "UTC")
        f.dateFormat = "yyyy-MM-dd'T'HH:mm:ss'+00:00'"
        return f.string(from: date)
    }

    private static func decodeTimeline(
        points: [(date: Date, probability: Double)]
    ) throws -> ProbabilityTimelineResponse {
        let timelineJSON: [[String: Any]] = points.map { point in
            [
                "timestamp": isoTimestamp(point.date),
                "outcomes": [outcomeName: point.probability],
            ]
        }
        let body: [String: Any] = [
            "market_id": 56_775_566,
            "market_name": "Super Bowl LX Winner",
            "hours": 2160,
            "top": 50,
            "bucket_seconds": 3600,
            "timeline": timelineJSON,
            "outcomes": [],
        ]
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        return try decoder.decode(
            ProbabilityTimelineResponse.self,
            from: JSONSerialization.data(withJSONObject: body)
        )
    }

    /// Generates the 155-point PG14 `[2h, 16h]` dense-bucket series over ~57 days:
    /// - `01:00 UTC`: `78 × 16h`, `76 × 2h` -> median `16h` (above 16h, 0 bridges)
    /// - `03:00 UTC`: `78 × 2h`, `76 × 16h` -> median `2h`, legacy threshold `12h` (77 runs / 76 breaks)
    private static func ninetyDayAlternatingSeries(
        anchorHourUTC: Int,
        firstStepHours: Double
    ) -> [(date: Date, probability: Double)] {
        var calendar = Calendar(identifier: .gregorian)
        calendar.timeZone = TimeZone(identifier: "UTC")!
        let anchor = calendar.date(
            from: DateComponents(year: 2026, month: 10, day: 1, hour: anchorHourUTC)
        )!
        var cursor = anchor
        var series: [(Date, Double)] = []
        let secondStepHours = firstStepHours == 2 ? 16.0 : 2.0
        for i in 0..<155 {
            let p = i < 77 ? 0.14 : 0.21
            series.append((cursor, p))
            // Keep the last interval equal to `firstStepHours` so `154` gaps split `78` vs `76`.
            let stepHours = (i == 153) ? firstStepHours : ((i % 2 == 0) ? firstStepHours : secondStepHours)
            cursor = cursor.addingTimeInterval(stepHours * 3600)
        }
        return series
    }

    func testNinetyDayAlternatingDenseBucketShapesEmitZeroGapBridges() throws {
        // Under the pre-#11989 6*median rule:
        // - 01:00 UTC (78 x 16h, 76 x 2h -> median 16h? or 4h): 0 bridges
        // - 03:00 UTC (78 x 2h, 76 x 16h -> median 2h, threshold 12h): 75 bridges
        let utc01Instants = Self.ninetyDayAlternatingSeries(anchorHourUTC: 1, firstStepHours: 16)
        let utc03Instants = Self.ninetyDayAlternatingSeries(anchorHourUTC: 3, firstStepHours: 2)

        // Control: confirm the 03:00 UTC fixture genuinely exceeds the legacy 6*median rule.
        XCTAssertEqual(Set(EvolutionSeriesGaps.runs(utc03Instants.map(\.date))).count, 77)

        for (label, series) in [("01:00 UTC", utc01Instants), ("03:00 UTC", utc03Instants)] {
            let payload = try Self.decodeTimeline(points: series)
            let entries = EvolutionChartView.chartPoints(
                timeline: payload.timeline,
                names: [Self.outcomeName],
                selected: [Self.outcomeName],
                cutoff: nil,
                showCombined: false,
                supportsCombined: false
            )
            XCTAssertEqual(entries.count, 155, "\(label): retains every real observation")
            XCTAssertEqual(Set(entries.map(\.run)), [0], "\(label): draws one continuous run")
            XCTAssertTrue(entries.allSatisfy { !$0.standsAlone }, "\(label): no standalone dots")
            XCTAssertTrue(EvolutionChartView.gapBridges(entries).isEmpty, "\(label): zero dotted bridges")
        }
    }

    func testHundredEightyDayMultiGapSeriesDrawsContinuously() throws {
        let start = ISO8601DateFormatter().date(from: "2026-06-01T00:00:00Z")!
        // Hourly cadence punctuated by 42-hour and 9-day quiet stretches across 180d.
        var series: [(Date, Double)] = (0..<24).map {
            (start.addingTimeInterval(Double($0) * 3600), 0.12)
        }
        let after42h = series.last!.0.addingTimeInterval(42 * 3600)
        series.append(contentsOf: (0..<12).map {
            (after42h.addingTimeInterval(Double($0) * 3600), 0.18)
        })
        let after9d = series.last!.0.addingTimeInterval(9 * 86_400)
        series.append(contentsOf: (0..<12).map {
            (after9d.addingTimeInterval(Double($0) * 3600), 0.24)
        })

        // Control: confirm legacy cadence math would have split into 3 runs (2 bridges).
        XCTAssertEqual(Set(EvolutionSeriesGaps.runs(series.map(\.0))), [0, 1, 2])

        let payload = try Self.decodeTimeline(points: series)
        let entries = EvolutionChartView.chartPoints(
            timeline: payload.timeline,
            names: [Self.outcomeName],
            selected: [Self.outcomeName],
            cutoff: nil,
            showCombined: false,
            supportsCombined: false
        )
        XCTAssertEqual(entries.count, 48)
        XCTAssertEqual(Set(entries.map(\.run)), [0])
        XCTAssertTrue(entries.allSatisfy { !$0.standsAlone })
        XCTAssertTrue(EvolutionChartView.gapBridges(entries).isEmpty)
    }
}
