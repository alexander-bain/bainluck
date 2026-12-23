import Combine
import Darwin
import SwiftUI
import UIKit
import XCTest
@testable import Bain_Luck

/// #14993 — `PeriodLabel` regex precompilation/memoization and chart period-marker caching.
final class PeriodLabelAndChartRegex14993Tests: XCTestCase {

    private static let benchmarkSamples: [(String, String?)] = [
        ("14:54 - 1st Quarter", "americanfootball_nfl"),
        ("8:47 - 2nd Quarter", "basketball_nba"),
        ("End of 3rd Quarter", "americanfootball_nfl"),
        ("1:23 - 2nd Overtime", "basketball_nba"),
        ("7:56 - 1st Half", "basketball_ncaab"),
        ("5:00 - 3rd Period", "icehockey_nhl"),
        ("Top 7", "baseball_mlb"),
        ("Bottom 9th", "baseball_mlb"),
        ("Round 3", "mma_mixed_martial_arts"),
        ("3", "americanfootball_nfl"),
        ("Mon at 7:00 PM", nil),
        ("January 15", nil),
        ("Final", nil),
        ("Halftime", nil),
        ("2:05 - Q4", "basketball_nba"),
        ("5.4 - 4th Quarter", "basketball_nba")
    ]

    private static func threadCPUMilliseconds() -> Double {
        var ts = timespec()
        clock_gettime(CLOCK_THREAD_CPUTIME_ID, &ts)
        return Double(ts.tv_sec) * 1000.0 + Double(ts.tv_nsec) / 1_000_000.0
    }

    func testFunctionalParityAcrossBranches() {
        let cases: [(String, String?, String)] = [
            ("14:54 - 1st Quarter", "americanfootball_nfl", "Q1"),
            ("End of 2nd Half", "basketball_ncaab", "2H"),
            ("1:23 - 2nd Overtime", "basketball_nba", "OT2"),
            ("5:00 - 3rd Period", "icehockey_nhl", "P3"),
            ("Top 7", "baseball_mlb", "7th"),
            ("6th inning", "baseball_mlb", "6th"),
            ("4th", "baseball_mlb", "Q4"),
            ("R2", nil, "R2"),
            ("Round 3", nil, "R3"),
            ("Q4", nil, "Q4"),
            ("3", "americanfootball_nfl", "Q3"),
            ("Mon at 7:00 PM", nil, ""),
            ("November 4, 2026", nil, ""),
            ("Halftime", nil, "HT"),
            ("Final", nil, "Final")
        ]
        for (raw, sport, expected) in cases {
            XCTAssertEqual(PeriodLabel.normalize(raw, sport: sport), expected, "normalize(\(raw))")
            XCTAssertEqual(PeriodLabel.normalizeUncached(raw, sport: sport), expected, "normalizeUncached(\(raw))")
        }

        XCTAssertEqual(PeriodLabel.columnLabel("7:56 - 1st Half"), "1H")
        XCTAssertEqual(PeriodLabel.columnLabel("14:54 - 1st Quarter"), "Q1")
        XCTAssertEqual(PeriodLabel.columnLabel("5th"), "5")
        XCTAssertEqual(PeriodLabel.columnLabel("OT2"), "OT2")

        XCTAssertEqual(PeriodLabel.liveBadgeLabel("4:12 - Top 6"), "Top 6")
        XCTAssertEqual(PeriodLabel.liveBadgeLabelUncached("4:12 - Top 6"), "Top 6")
        XCTAssertEqual(PeriodLabel.liveBadgeLabel("8:47 - 2nd Quarter"), "Q2")
        XCTAssertEqual(PeriodLabel.liveBadgeLabelUncached("8:47 - 2nd Quarter"), "Q2")
        XCTAssertEqual(PeriodLabel.liveStatusText(period: "Top 6", gameClock: "1 out"), "Top 6 1 out")
        XCTAssertEqual(PeriodLabel.liveStatusText(period: "2nd Quarter", gameClock: "8:47"), "Q2 8:47")
    }

    func testPerformanceOfTenThousandNormalizeCalls() {
        let samples = Self.benchmarkSamples
        _ = PeriodLabel.normalize("14:54 - 1st Quarter", sport: "americanfootball_nfl")

        let uncachedStart = CFAbsoluteTimeGetCurrent()
        let uncachedCpuStart = Self.threadCPUMilliseconds()
        var uncachedSink = 0
        for i in 0..<10_000 {
            let pair = samples[i % samples.count]
            uncachedSink &+= PeriodLabel.normalizeUncached(pair.0, sport: pair.1).utf8.count
        }
        let uncachedWallMs = (CFAbsoluteTimeGetCurrent() - uncachedStart) * 1000.0
        let uncachedCpuMs = Self.threadCPUMilliseconds() - uncachedCpuStart
        XCTAssertGreaterThan(uncachedSink, 0)
        XCTAssertLessThan(uncachedWallMs, 100.0, "Precompiled regexes alone should run 10k uncached calls well under 100ms (got \(uncachedWallMs)ms)")

        let cachedStart = CFAbsoluteTimeGetCurrent()
        let cachedCpuStart = Self.threadCPUMilliseconds()
        var cachedSink = 0
        for i in 0..<10_000 {
            let pair = samples[i % samples.count]
            cachedSink &+= PeriodLabel.normalize(pair.0, sport: pair.1).utf8.count
        }
        let cachedWallMs = (CFAbsoluteTimeGetCurrent() - cachedStart) * 1000.0
        let cachedCpuMs = Self.threadCPUMilliseconds() - cachedCpuStart
        XCTAssertEqual(cachedSink, uncachedSink)
        XCTAssertLessThan(cachedWallMs, 30.0, "Memoized 10k calls should complete well under 30ms (got \(cachedWallMs)ms)")

        print(String(
            format: "BENCHMARK_14993_AFTER_NORMALIZE_10K CACHED_WALL_MS=%.2f CACHED_CPU_MS=%.2f UNCACHED_WALL_MS=%.2f UNCACHED_CPU_MS=%.2f",
            cachedWallMs, cachedCpuMs, uncachedWallMs, uncachedCpuMs
        ))
    }

    func testNoChartsFileOrPeriodUtilityUsesUncachedRangeRegularExpression() throws {
        let testFileURL = URL(fileURLWithPath: #filePath)
        let appRootURL = testFileURL
            .deletingLastPathComponent()
            .deletingLastPathComponent()
            .appendingPathComponent("Bain Luck")

        let fm = FileManager.default
        guard let enumerator = fm.enumerator(at: appRootURL, includingPropertiesForKeys: [.isRegularFileKey]) else {
            XCTFail("Could not enumerate \(appRootURL.path)")
            return
        }

        let blockCommentRegex = try NSRegularExpression(pattern: #"/\*[\s\S]*?\*/"#, options: [])
        let lineCommentRegex = try NSRegularExpression(pattern: #"(?m)//.*$"#, options: [])
        let rangeRegexCall = try NSRegularExpression(pattern: #"range\s*\([^)]*options\s*:[^)]*\.regularExpression"#, options: [.dotMatchesLineSeparators])

        var checkedTargets: [String] = []
        var violations: [String] = []

        for case let fileURL as URL in enumerator where fileURL.pathExtension == "swift" {
            let source = try String(contentsOf: fileURL, encoding: .utf8)
            let isPeriodHelper = [
                "PeriodLabel.swift",
                "WinProbPeriodSightings.swift",
                "HalfScores.swift",
                "ObservedPlayStart.swift"
            ].contains(fileURL.lastPathComponent)
            let importsCharts = source.contains("import Charts")
            guard importsCharts || isPeriodHelper else { continue }

            checkedTargets.append(fileURL.lastPathComponent)
            let nsSource = source as NSString
            let noBlock = blockCommentRegex.stringByReplacingMatches(
                in: source,
                options: [],
                range: NSRange(location: 0, length: nsSource.length),
                withTemplate: ""
            )
            let nsNoBlock = noBlock as NSString
            let stripped = lineCommentRegex.stringByReplacingMatches(
                in: noBlock,
                options: [],
                range: NSRange(location: 0, length: nsNoBlock.length),
                withTemplate: ""
            )
            let nsStripped = stripped as NSString
            if rangeRegexCall.firstMatch(in: stripped, options: [], range: NSRange(location: 0, length: nsStripped.length)) != nil {
                violations.append(fileURL.path)
            }
        }

        XCTAssertTrue(checkedTargets.contains("PeriodLabel.swift"), "Expected PeriodLabel.swift to be checked")
        XCTAssertTrue(checkedTargets.contains("OddsChartView.swift"), "Expected OddsChartView.swift to be checked")
        XCTAssertTrue(checkedTargets.contains("ScoreDifferentialChartView.swift"), "Expected ScoreDifferentialChartView.swift to be checked")
        XCTAssertEqual(violations, [], "Charts-importing files and PeriodLabel utilities must never call range(of:options:) with .regularExpression: \(violations)")
    }

    private final class LiveChartUpdateDriver: ObservableObject {
        @Published var range: OddsTimeRange = .sinceStart
        @Published var sportKey: String = "basketball_nba"
        @Published var markers: [PeriodMarkerPayload]
        init(markers: [PeriodMarkerPayload]) {
            self.markers = markers
        }
    }

    private struct HostedScoreDiffFixture: View {
        @ObservedObject var driver: LiveChartUpdateDriver
        let history: EventHistoryResponse
        let commence: String
        let onBuilt: () -> Void

        var body: some View {
            ScoreDifferentialChartView(
                history: history,
                homeTeam: "Maya",
                awayTeam: "Devon",
                sportKey: driver.sportKey,
                commenceTime: commence,
                eventStatus: "live",
                range: driver.range,
                onPeriodMarkersBuiltForTesting: onBuilt
            )
            .frame(width: 390, height: 260)
        }
    }

    private struct HostedProjectedPointsFixture: View {
        @ObservedObject var driver: LiveChartUpdateDriver
        let input: ProjectedFinalPointsSeries.Input
        let onBuilt: () -> Void

        var body: some View {
            ProjectedFinalPointsChartView(
                input: input,
                homeTeam: "Maya",
                awayTeam: "Devon",
                homeColor: .blue,
                awayColor: .red,
                periodMarkers: driver.markers,
                sportKey: driver.sportKey,
                onPeriodMarkersBuiltForTesting: onBuilt
            )
            .frame(width: 390, height: 340)
        }
    }

    private static func makeHistory(kickoff: Date) throws -> EventHistoryResponse {
        var espnRows: [String] = []
        var wpRows: [String] = []
        var scoreRows: [String] = []
        var aggRows: [String] = []
        for idx in 0..<180 {
            let ts = kickoff.addingTimeInterval(Double(idx * 60)).ISO8601Format()
            let period = idx < 45 ? "12:00 - 1st Quarter"
                : idx < 90 ? "10:00 - 2nd Quarter"
                : idx < 135 ? "8:00 - 3rd Quarter"
                : "4:00 - 4th Quarter"
            espnRows.append(
                #"{"timestamp":"\#(ts)","home_probability":0.55,"game_clock":"10:00","period":"\#(period)","home_score":\#(idx),"away_score":\#(idx / 2)}"#
            )
            wpRows.append(#"{"timestamp":"\#(ts)","home_probability":0.55,"game_state":{"period":"\#(period)"}}"#)
            scoreRows.append(#"{"timestamp":"\#(ts)","home_score":\#(idx),"away_score":\#(idx / 2)}"#)
            aggRows.append(#"{"timestamp":"\#(ts)","home_probability":0.55}"#)
        }
        let json = """
        {"event_id":9999,"home_team":"Maya","away_team":"Devon","status":"live",
         "history":[],
         "score_history":[\(scoreRows.joined(separator: ","))],
         "win_prob_history":{"kalshi":[\(wpRows.joined(separator: ","))]},
         "aggregate_line":[\(aggRows.joined(separator: ","))],
         "espn_history":[\(espnRows.joined(separator: ","))]}
        """
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        return try decoder.decode(EventHistoryResponse.self, from: Data(json.utf8))
    }

    @MainActor
    private func mountWindow(_ root: UIViewController) -> UIWindow {
        let window = UIWindow(frame: CGRect(x: 0, y: 0, width: 390, height: 500))
        window.rootViewController = root
        window.makeKeyAndVisible()
        pump(root)
        return window
    }

    @MainActor
    private func pump(_ root: UIViewController, rounds: Int = 3) {
        for _ in 0..<rounds {
            root.view.setNeedsLayout()
            root.view.layoutIfNeeded()
            RunLoop.current.run(until: Date().addingTimeInterval(0.02))
        }
    }

    @MainActor
    func testLiveChartRedrawAndCachingAfterFix() throws {
        let kickoff = Date(timeIntervalSince1970: 1_793_275_200)
        let commence = kickoff.ISO8601Format()
        let history = try Self.makeHistory(kickoff: kickoff)

        let wpStart = CFAbsoluteTimeGetCurrent()
        var totalMarkers = 0
        for _ in 0..<100 {
            let sightings = WinProbPeriodSightings.earliest(in: history.winProbHistory, sportKey: "basketball_nba")
            totalMarkers += sightings.count
        }
        let wpWallMs = (CFAbsoluteTimeGetCurrent() - wpStart) * 1000.0
        XCTAssertEqual(totalMarkers, 400)
        XCTAssertLessThan(wpWallMs, 150.0)
        print(String(format: "BENCHMARK_14993_AFTER_WINPROB_SIGHTINGS_100X_MS=%.2f", wpWallMs))

        let initialMarkers = [
            PeriodMarkerPayload(timestamp: kickoff.ISO8601Format(), period: "1st Quarter", source: "espn_box"),
            PeriodMarkerPayload(timestamp: kickoff.addingTimeInterval(900).ISO8601Format(), period: "2nd Quarter", source: "espn_box")
        ]
        let driver = LiveChartUpdateDriver(markers: initialMarkers)

        var scoreDiffBuilds = 0
        let scoreHost = hostForMeasurement(HostedScoreDiffFixture(
            driver: driver,
            history: history,
            commence: commence,
            onBuilt: { scoreDiffBuilds += 1 }
        ), at: .large)
        let scoreWindow = mountWindow(scoreHost)
        defer { scoreWindow.isHidden = true }
        XCTAssertEqual(scoreDiffBuilds, 1, "Initial render computes score-diff period markers once")

        let redrawWallStart = CFAbsoluteTimeGetCurrent()
        let redrawCpuStart = Self.threadCPUMilliseconds()
        for step in 0..<10 {
            driver.range = step.isMultiple(of: 2) ? .all : .sinceStart
            pump(scoreHost, rounds: 1)
        }
        let redrawWallMs = (CFAbsoluteTimeGetCurrent() - redrawWallStart) * 1000.0
        let redrawCpuMs = Self.threadCPUMilliseconds() - redrawCpuStart
        XCTAssertEqual(scoreDiffBuilds, 1, "Unrelated range changes must reuse cached period markers")

        driver.sportKey = "americanfootball_nfl"
        pump(scoreHost)
        XCTAssertEqual(scoreDiffBuilds, 2, "Changing sportKey invalidates score-diff period marker cache")

        var projBuilds = 0
        let projInput = ProjectedFinalPointsSeries.Input(
            sportKey: "basketball_nba",
            sourceKey: "draftkings",
            basis: .sameBookSameCaptureFullGameSpreadAndTotal,
            pairs: [
                .init(at: kickoff, home: 112, away: 108, homeProbability: 0.56, kind: .recorded),
                .init(at: kickoff.addingTimeInterval(1800), home: 115, away: 109, homeProbability: 0.62, kind: .recorded)
            ],
            actuals: [
                .init(at: kickoff.addingTimeInterval(600), home: 28, away: 24),
                .init(at: kickoff.addingTimeInterval(1800), home: 58, away: 51)
            ],
            kickoffAt: kickoff,
            scoreObservationStartAt: kickoff,
            finalAt: nil,
            asOf: kickoff.addingTimeInterval(2000),
            windowStartAt: nil,
            requestCutoffAt: nil
        )
        let projHost = hostForMeasurement(HostedProjectedPointsFixture(
            driver: driver,
            input: projInput,
            onBuilt: { projBuilds += 1 }
        ), at: .large)
        let projWindow = mountWindow(projHost)
        defer { projWindow.isHidden = true }
        XCTAssertEqual(projBuilds, 1, "Initial render computes projected-points period markers once")

        driver.range = .all
        pump(projHost)
        XCTAssertEqual(projBuilds, 1, "Unrelated state change must reuse projected-points markers")

        driver.markers.append(
            PeriodMarkerPayload(timestamp: kickoff.addingTimeInterval(1500).ISO8601Format(), period: "3rd Quarter", source: "espn_box")
        )
        pump(projHost)
        XCTAssertEqual(projBuilds, 2, "Appending a period marker invalidates projected-points marker cache")

        print(String(
            format: "BENCHMARK_14993_AFTER_HOSTED_SCORE_DIFF_10_TICKS WALL_MS=%.2f CPU_MS=%.2f",
            redrawWallMs, redrawCpuMs
        ))
    }

    func testTwentyHistoriesOfTwoThousandDistinctClockPeriodsNeverEvictCache() {
        // 20 histories × 2,000 points = 40,000 distinct "MM:SS - Period" inputs.
        let suffixes: [(String, String?)] = [
            ("1st Quarter", "americanfootball_nfl"),
            ("2nd Quarter", "americanfootball_nfl"),
            ("3rd Quarter", "americanfootball_nfl"),
            ("4th Quarter", "americanfootball_nfl"),
            ("1st Half", "basketball_ncaab"),
            ("2nd Half", "basketball_ncaab"),
            ("1st Period", "icehockey_nhl"),
            ("2nd Overtime", "basketball_nba")
        ]
        var inputs: [(String, String?)] = []
        inputs.reserveCapacity(40_000)
        for historyIdx in 0..<20 {
            for pointIdx in 0..<2_000 {
                let totalSec = (historyIdx * 2_000 + pointIdx) % 3_600
                let mins = totalSec / 60
                let secs = totalSec % 60
                let pair = suffixes[pointIdx % suffixes.count]
                let stamp = String(format: "%d:%02d.%d - %@", mins, secs, historyIdx % 10, pair.0)
                inputs.append((stamp, pair.1))
            }
        }

        // Uncached precompiled regex pass baseline across all 40,000 distinct strings
        let uncachedStart = CFAbsoluteTimeGetCurrent()
        var uncachedSink = 0
        for item in inputs {
            uncachedSink &+= PeriodLabel.normalizeUncached(item.0, sport: item.1).utf8.count
        }
        let uncachedMs = (CFAbsoluteTimeGetCurrent() - uncachedStart) * 1000.0

        // Pass 1 (cold cache) across all 40,000 distinct clock strings
        PeriodLabel.resetCachesForTesting()
        let coldStart = CFAbsoluteTimeGetCurrent()
        var coldSink = 0
        for item in inputs {
            coldSink &+= PeriodLabel.normalize(item.0, sport: item.1).utf8.count
        }
        let coldMs = (CFAbsoluteTimeGetCurrent() - coldStart) * 1000.0
        let entriesAfterCold = PeriodLabel.normalizeCacheCountForTesting

        // Pass 2 (warm cache) across all 40,000 distinct clock strings
        let warmStart = CFAbsoluteTimeGetCurrent()
        var warmSink = 0
        for item in inputs {
            warmSink &+= PeriodLabel.normalize(item.0, sport: item.1).utf8.count
        }
        let warmMs = (CFAbsoluteTimeGetCurrent() - warmStart) * 1000.0
        let entriesAfterWarm = PeriodLabel.normalizeCacheCountForTesting

        XCTAssertEqual(coldSink, uncachedSink)
        XCTAssertEqual(warmSink, uncachedSink)
        XCTAssertLessThanOrEqual(entriesAfterCold, 32, "Post-clock cache key must collapse 40,000 clocks into distinct period suffixes only")
        XCTAssertEqual(entriesAfterWarm, entriesAfterCold)
        XCTAssertLessThan(warmMs, 80.0, "40k distinct clock+period calls must stay far under frame budget (got \(warmMs)ms)")
        XCTAssertLessThan(warmMs, uncachedMs * 0.5, "Post-clock cached pass (\(warmMs)ms) must beat uncached regex pass (\(uncachedMs)ms)")

        print(String(
            format: "BENCHMARK_14993_40K_DISTINCT_CLOCKS UNCACHED_MS=%.2f COLD_MS=%.2f WARM_MS=%.2f CACHE_ENTRIES=%d",
            uncachedMs, coldMs, warmMs, entriesAfterWarm
        ))
    }
}
