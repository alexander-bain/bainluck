import XCTest
import SwiftUI
#if canImport(UIKit)
import UIKit
#endif
@testable import Bain_Luck

/// #14339 — Watch rectangle for a chosen futures market renders at game-rectangle
/// text sizes by shortening long market and outcome names by rule rather than shrinking.
final class WatchFuturesRectangle14339Tests: XCTestCase {
    private let obs = Date(timeIntervalSince1970: 1_794_000_000 - 45)
    private let now = Date(timeIntervalSince1970: 1_794_000_000)

    func testFuturesRectangleShortensByRuleAtCompactLimit() {
        let champ = WatchRectangularReading(
            version: 1,
            eventID: 143391,
            kind: .futureForecast,
            homeName: "2026 NBA Eastern Conference Champion",
            awayName: "Boston Celtics",
            home: nil,
            away: nil,
            homePercent: 32,
            homeScore: nil,
            awayScore: nil,
            commenceTime: nil,
            stateLabel: "Market",
            observedAt: obs,
            scoreObservedAt: nil
        )
        XCTAssertEqual(champ.headerLine(preferCompact: false), "2026 NBA Eastern Conference Champion")
        let compactHeader = champ.headerLine(preferCompact: true)
        XCTAssertLessThanOrEqual(compactHeader.count, WatchRectangularReading.maxCompactFutureHeaderCharacters)
        XCTAssertTrue(compactHeader.contains("NBA"), "unexpected compact header: \(compactHeader)")
        XCTAssertEqual(champ.primaryLine(preferCompact: false, at: now), "Boston Celtics 32%")
        XCTAssertEqual(champ.primaryLine(preferCompact: true, at: now), "Celtics 32%")

        let nom = WatchRectangularReading(
            version: 1,
            eventID: 143392,
            kind: .futureForecast,
            homeName: "2028 Democratic Nominee",
            awayName: "Gavin Newsom",
            home: nil,
            away: nil,
            homePercent: 23,
            homeScore: nil,
            awayScore: nil,
            commenceTime: nil,
            stateLabel: "Market",
            observedAt: obs,
            scoreObservedAt: nil
        )
        XCTAssertLessThanOrEqual(nom.headerLine(preferCompact: true).count, WatchRectangularReading.maxCompactFutureHeaderCharacters)
        XCTAssertEqual(nom.primaryLine(preferCompact: true, at: now), "Gavin Newsom 23%")

        let niners = WatchRectangularReading(
            version: 1,
            eventID: 143394,
            kind: .futureForecast,
            homeName: "Super Bowl Winner",
            awayName: "San Francisco 49ers",
            home: nil,
            away: nil,
            homePercent: 18,
            homeScore: nil,
            awayScore: nil,
            commenceTime: nil,
            stateLabel: "Market",
            observedAt: obs,
            scoreObservedAt: nil
        )
        XCTAssertEqual(niners.primaryLine(preferCompact: false, at: now), "San Francisco 49ers 18%")
        XCTAssertEqual(niners.primaryLine(preferCompact: true, at: now), "49ers 18%")

        let question = WatchRectangularReading(
            version: 1,
            eventID: 143393,
            kind: .futureForecast,
            homeName: "Will the Fed cut rates by Dec?",
            awayName: "Yes",
            home: nil,
            away: nil,
            homePercent: 68,
            homeScore: nil,
            awayScore: nil,
            commenceTime: nil,
            stateLabel: "Market",
            observedAt: obs,
            scoreObservedAt: nil
        )
        XCTAssertEqual(question.headerLine(preferCompact: true), "Fed cut rates by Dec")
        XCTAssertEqual(question.primaryLine(preferCompact: true, at: now), "Yes 68%")
    }

    func testWatchShorteningFollowUp14365PeopleSurnamesAndNoHangingHeaderWords() {
        let sindarov = WatchRectangularReading(
            version: 1,
            eventID: 143651,
            kind: .futureForecast,
            homeName: "Will Bitcoin be above $100k on Dec 31?",
            awayName: "Javokhir Sindarov",
            home: nil,
            away: nil,
            homePercent: 95,
            homeScore: nil,
            awayScore: nil,
            commenceTime: nil,
            stateLabel: "Market",
            observedAt: obs,
            scoreObservedAt: nil
        )
        let btcHeader = sindarov.headerLine(preferCompact: true)
        XCTAssertLessThanOrEqual(btcHeader.count, WatchRectangularReading.maxCompactFutureHeaderCharacters)
        XCTAssertTrue(btcHeader.contains("$100k"), "Expected threshold kept in \(btcHeader)")
        XCTAssertFalse(btcHeader.hasSuffix(" above"), "Must not end on hanging word: \(btcHeader)")
        XCTAssertEqual(sindarov.primaryLine(preferCompact: true, at: now), "Sindarov 95%")
        XCTAssertEqual(WatchRectangularReading.compactFutureOutcome("Javokhir Sindarov", percentText: "95%", limit: 12), "Sindarov")

        let smith = WatchRectangularReading(
            version: 1,
            eventID: 143652,
            kind: .futureForecast,
            homeName: "2026 Heisman Trophy Winner",
            awayName: "Jeremiah Smith",
            home: nil,
            away: nil,
            homePercent: 95,
            homeScore: nil,
            awayScore: nil,
            commenceTime: nil,
            stateLabel: "Market",
            observedAt: obs,
            scoreObservedAt: nil
        )
        XCTAssertEqual(smith.primaryLine(preferCompact: true, at: now), "Smith 95%")
        XCTAssertEqual(WatchRectangularReading.compactFutureOutcome("Jeremiah Smith", percentText: "95%", limit: 10), "Smith")

        // Non-person multi-word outcomes preserve their distinctive leading words instead of keeping a shared trailing noun.
        let dem = WatchRectangularReading.compactFutureOutcome("Democratic Party", percentText: "63%", limit: 17)
        let rep = WatchRectangularReading.compactFutureOutcome("Republican Party", percentText: "63%", limit: 17)
        XCTAssertNotEqual(dem, rep)
        XCTAssertEqual(dem, "Democratic")
        XCTAssertEqual(rep, "Republican")
        XCTAssertEqual(WatchRectangularReading.compactFutureOutcome("Before November", percentText: "45%", limit: 14), "Before")
        XCTAssertEqual(WatchRectangularReading.compactFutureOutcome("No change", percentText: "52%", limit: 12), "No")
        XCTAssertEqual(WatchRectangularReading.compactFutureOutcome("Rate cut", percentText: "52%", limit: 11), "Rate")

        // Never end a shortened header on a hanging preposition, article, or infinitive.
        let hangingCases: [(header: String, limit: Int, forbiddenSuffix: String)] = [
            ("Will Bitcoin be above $1,000,000 before Dec 31?", 15, " above"),
            ("Will inflation cool before November election?", 22, " before"),
            ("Will rates drop by December FOMC meeting?", 16, " by"),
            ("Will Ethereum be below $2,500 by June 30?", 16, " be"),
            ("Who wins the Championship Finals MVP award?", 14, " the"),
            ("President of the United States before 2030", 18, " of"),
            ("Will Fed decide to cut rates in December?", 16, " to"),
            ("Will Lakers win the Western Conference title?", 16, " win"),
        ]
        for testCase in hangingCases {
            let trimmed = WatchRectangularReading.compactFutureHeader(testCase.header, limit: testCase.limit)
            XCTAssertFalse(trimmed.lowercased().hasSuffix(testCase.forbiddenSuffix), "Ended on hanging word \(testCase.forbiddenSuffix): \(trimmed)")
        }
        let ethHeader = WatchRectangularReading.compactFutureHeader("Will Ethereum be below $2,500 by June 30?", limit: 22)
        XCTAssertTrue(ethHeader.contains("$2,500"), "Expected non-Bitcoin threshold preserved in \(ethHeader)")
        XCTAssertEqual(WatchRectangularReading.compactFutureHeader("Yankees win it all before October?", limit: 11), "Yankees")
    }

    func testFuturesRectangleSourceNeverEntersWrappingFallbackCard() throws {
        let watchSource = try String(
            contentsOf: URL(fileURLWithPath: #filePath)
                .deletingLastPathComponent()
                .deletingLastPathComponent()
                .appendingPathComponent("BainLuckWatch Watch App/WatchSavedComplicationContent.swift"),
            encoding: .utf8
        )
        XCTAssertTrue(watchSource.contains("if reading.kind == .futureForecast {"))
        XCTAssertTrue(watchSource.contains("minimumScaleFactor(reading.kind == .futureForecast ? 1.0 : 0.85)"))
    }

    #if os(iOS)
    @MainActor
    func testWatchRectangleRenders41mmAnd45mmComparisonSheet14339() throws {
        let gameReading = WatchRectangularReading(
            version: 1,
            eventID: 143390,
            kind: .liveForecast,
            homeName: "Oklahoma City Thunder",
            awayName: "Los Angeles Lakers",
            home: WatchCompactTeamIdentity(teamID: 1, abbreviation: "OKC"),
            away: WatchCompactTeamIdentity(teamID: 2, abbreviation: "LAL"),
            homePercent: 64,
            homeScore: 78,
            awayScore: 72,
            commenceTime: nil,
            stateLabel: "Live",
            observedAt: obs,
            scoreObservedAt: obs
        )
        let gameSnap = WatchComplicationSnapshot(
            eventID: 143390,
            title: "Oklahoma City Thunder win",
            detail: "64% · Live",
            observedAt: obs,
            savedAt: now,
            circularReading: nil,
            rectangularReading: gameReading
        )

        func marketSnap(id: Int, title: String, outcome: String, pct: Int) -> WatchComplicationSnapshot {
            let r = WatchRectangularReading(
                version: 1,
                eventID: id,
                kind: .futureForecast,
                homeName: title,
                awayName: outcome,
                home: nil,
                away: nil,
                homePercent: pct,
                homeScore: nil,
                awayScore: nil,
                commenceTime: nil,
                stateLabel: "Market",
                observedAt: obs,
                scoreObservedAt: nil
            )
            return WatchComplicationSnapshot(
                eventID: id,
                title: title,
                detail: "\(outcome) \(pct)%",
                observedAt: obs,
                savedAt: now,
                circularReading: nil,
                rectangularReading: r
            )
        }

        let champsSnap = marketSnap(
            id: 143391,
            title: "2026 NBA Eastern Conference Champion",
            outcome: "Boston Celtics",
            pct: 32
        )
        let nomineeSnap = marketSnap(
            id: 143392,
            title: "2028 Democratic Nominee",
            outcome: "Gavin Newsom",
            pct: 23
        )
        let fedSnap = marketSnap(
            id: 143393,
            title: "Will the Fed cut rates by Dec?",
            outcome: "Yes",
            pct: 68
        )

        let sheet = WatchRectangleComparison14339View(
            now: now,
            snapshots: [
                ("Game (control)", gameSnap),
                ("NBA East Champ", champsSnap),
                ("Dem Nominee", nomineeSnap),
                ("Fed Cut", fedSnap),
            ]
        )

        let outDir = URL(fileURLWithPath: "/tmp/render_14339", isDirectory: true)
        try FileManager.default.createDirectory(at: outDir, withIntermediateDirectories: true)

        let renderer = rendererForMeasurement(sheet)
        renderer.scale = 3
        let image = try XCTUnwrap(renderer.uiImage)
        let data = try XCTUnwrap(image.pngData())
        try data.write(to: outDir.appendingPathComponent("watch-futures-rectangle-41mm-45mm.png"))
    }
    #endif
}

#if os(iOS)
private struct WatchRectangleComparison14339View: View {
    let now: Date
    let snapshots: [(String, WatchComplicationSnapshot)]

    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            Text("Watch Rectangles #14339 — 41mm (156pt) vs 45mm (162pt)")
                .font(.caption.bold().monospaced())
                .foregroundStyle(.white.opacity(0.85))
            ForEach(Array(snapshots.enumerated()), id: \.offset) { _, item in
                HStack(spacing: 12) {
                    slot("41mm · \(item.0)", width: 156, snapshot: item.1)
                    slot("45mm · \(item.0)", width: 162, snapshot: item.1)
                }
            }
        }
        .padding(16)
        .background(Color(red: 0.08, green: 0.09, blue: 0.12))
    }

    @ViewBuilder
    private func slot(_ label: String, width: CGFloat, snapshot: WatchComplicationSnapshot) -> some View {
        VStack(alignment: .leading, spacing: 4) {
            Text(label)
                .font(.system(size: 9).monospaced())
                .foregroundStyle(.white.opacity(0.6))
            WatchSavedComplicationContent(snapshot: snapshot, now: now)
                .frame(width: width, height: 68)
                .padding(8)
                .background(Color.black, in: RoundedRectangle(cornerRadius: 14))
                .environment(\.colorScheme, .dark)
                .environment(\.widgetRenderingMode, .fullColor)
        }
    }
}
#endif
