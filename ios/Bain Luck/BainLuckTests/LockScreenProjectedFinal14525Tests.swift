#if os(iOS) && canImport(ActivityKit)
import ActivityKit
import SwiftUI
import UIKit
import Vision
import XCTest
@testable import Bain_Luck

/// #14525 — Lock Screen card displays admitted projected final scores before the
/// game starts and while live, refuses pregame projections on live snapshots,
/// shows final score only after completion, and avoids clipping at AX sizes.
@MainActor
final class LockScreenProjectedFinal14525Tests: XCTestCase {
    private static let fixedNow = Date()
    private static let liveCommenceStamp = ISO8601DateFormatter().string(from: fixedNow.addingTimeInterval(-3600))
    private static let freshStamp = ISO8601DateFormatter().string(from: fixedNow.addingTimeInterval(-60))
    private static let futureCommenceStamp = ISO8601DateFormatter().string(from: fixedNow.addingTimeInterval(3600))
    private static let finalCommenceStamp = ISO8601DateFormatter().string(from: fixedNow.addingTimeInterval(-14400))

    private func decode<T: Decodable>(_ type: T.Type, json: String) throws -> T {
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        return try decoder.decode(T.self, from: Data(json.utf8))
    }

    private func renderAndRecognizeText<V: View>(
        _ view: V,
        width: CGFloat = 390,
        dynamicTypeSize: DynamicTypeSize = .large
    ) async throws -> (image: UIImage, height: CGFloat, lines: [String]) {
        let root = view
            .frame(width: width)
            .fixedSize(horizontal: false, vertical: true)
            .environmentObject(PinManager(
                defaults: UserDefaults(suiteName: "LockScreenProjectedFinal14525Tests")!,
                serverLoad: { PinsResponse(events: [], futures: []) },
                serverSync: { _, _, _ in }
            ))
            .environmentObject(NavigationCoordinator())
            .environment(\.colorScheme, .light)

        let host = hostForMeasurement(root, at: dynamicTypeSize)
        host.additionalSafeAreaInsets = .zero
        host.view.insetsLayoutMarginsFromSafeArea = false
        if #available(iOS 16.4, *) {
            host.safeAreaRegions = []
        }
        host.overrideUserInterfaceStyle = .light
        let measured = host.sizeThatFits(in: CGSize(width: width, height: 2200))
        let fittedH = max(80, min(ceil(measured.height) + 4, 2200))
        host.view.frame = CGRect(origin: .zero, size: CGSize(width: width, height: fittedH))

        let window = UIWindow(frame: host.view.bounds)
        window.overrideUserInterfaceStyle = .light
        window.rootViewController = host
        window.makeKeyAndVisible()
        host.view.setNeedsLayout()
        host.view.layoutIfNeeded()
        try await Task.sleep(nanoseconds: 80_000_000)

        let format = UIGraphicsImageRendererFormat()
        format.scale = 3
        let image = UIGraphicsImageRenderer(size: host.view.bounds.size, format: format).image { _ in
            host.view.drawHierarchy(in: host.view.bounds, afterScreenUpdates: true)
        }
        window.isHidden = true

        let cgImage = try XCTUnwrap(image.cgImage)
        let req = VNRecognizeTextRequest()
        req.recognitionLevel = .accurate
        req.usesLanguageCorrection = false
        try VNImageRequestHandler(cgImage: cgImage, options: [:]).perform([req])
        let lines = (req.results ?? []).compactMap { $0.topCandidates(1).first?.string }
        return (image, fittedH, lines)
    }

    private func ocrBlob(_ lines: [String]) -> String {
        lines.joined(separator: " | ")
    }

    // MARK: - 1. Live Lock Screen card draws admitted in-play projected pair beside real score

    func testLiveSnapshotWithAdmittedPairDrawsProjectedFinalBesideRealScore() async throws {
        let eventDetail = try decode(EventDetail.self, json: """
        {
          "id": 1452501,
          "sport": "basketball_nba",
          "sport_name": "NBA",
          "status": "live",
          "commence_time": "\(Self.liveCommenceStamp)",
          "away_team": "Indiana Pacers",
          "home_team": "Boston Celtics",
          "away_score": 88,
          "home_score": 96,
          "score_source": "espn",
          "score_observed_at": "\(Self.freshStamp)",
          "espn": { "period": "Q3", "game_clock": "05:12" },
          "away_team_data": { "abbreviation": "IND", "primary_color": "#002D62", "secondary_color": "#FDBB30" },
          "home_team_data": { "abbreviation": "BOS", "primary_color": "#007A33" },
          "hero_probability": 0.66,
          "hero_probability_away": 0.34,
          "hero_probability_observed_at": "\(Self.freshStamp)",
          "current_odds": {
            "home_probability": 0.66,
            "away_probability": 0.34,
            "live_projection": {
              "projected_away_score": 112.2,
              "projected_home_score": 118.4,
              "source": "sportsbooks",
              "basis": "consensus_spread_total",
              "bookmaker_count": 15,
              "unit": "points",
              "period": "full_game",
              "kind": "in_play",
              "boundary": "commence_time",
              "boundary_at": "\(Self.liveCommenceStamp)",
              "earliest_confirmed_at": "\(Self.freshStamp)",
              "latest_captured_at": "\(Self.freshStamp)"
            }
          }
        }
        """)

        let snapshot = try XCTUnwrap(GameActivitySnapshot.liveActivityReading(for: eventDetail, now: Self.fixedNow))
        XCTAssertEqual(snapshot.lifecycle, .live)
        XCTAssertEqual(snapshot.projectedAwayScore, 112)
        XCTAssertEqual(snapshot.projectedHomeScore, 118)
        XCTAssertEqual(snapshot.projectionLabel, "Projected final")

        let reading = GameActivityReading(snapshot: snapshot, eventID: snapshot.eventID)
        XCTAssertTrue(reading.hasProjection)
        XCTAssertEqual(reading.projectedText(.away), "112")
        XCTAssertEqual(reading.projectedText(.home), "118")

        let rendered = try await renderAndRecognizeText(
            GameActivityLockScreenView(reading: reading)
                .background(Color.white, in: RoundedRectangle(cornerRadius: 20, style: .continuous))
                .padding(12)
        )
        let blob = ocrBlob(rendered.lines)
        XCTAssertTrue(blob.contains("Score"), "Missing Score header in \(blob)")
        XCTAssertTrue(blob.contains("Proj"), "Missing Proj. header in \(blob)")
        XCTAssertTrue(blob.contains("Now"), "Missing Now header in \(blob)")
        XCTAssertTrue(blob.contains("88"), "Missing live away score in \(blob)")
        XCTAssertTrue(blob.contains("96"), "Missing live home score in \(blob)")
        XCTAssertTrue(blob.contains("112"), "Missing projected away score in \(blob)")
        XCTAssertTrue(blob.contains("118"), "Missing projected home score in \(blob)")
        XCTAssertTrue(blob.contains("34%"), "Missing away win chance in \(blob)")
        XCTAssertTrue(blob.contains("66%"), "Missing home win chance in \(blob)")
    }

    // MARK: - 2. Before start: pregame projected pair renders with event card words

    func testScheduledEventAndSnapshotDrawPregameProjectionOnLockScreen() async throws {
        let scheduledDetail = try decode(EventDetail.self, json: """
        {
          "id": 1452502,
          "sport": "basketball_nba",
          "sport_name": "NBA",
          "status": "scheduled",
          "commence_time": "\(Self.futureCommenceStamp)",
          "away_team": "Indiana Pacers",
          "home_team": "Boston Celtics",
          "away_team_data": { "abbreviation": "IND", "primary_color": "#002D62", "secondary_color": "#FDBB30" },
          "home_team_data": { "abbreviation": "BOS", "primary_color": "#007A33" },
          "hero_probability": 0.64,
          "hero_probability_away": 0.36,
          "hero_probability_observed_at": "\(Self.freshStamp)",
          "current_odds": {
            "home_probability": 0.64,
            "away_probability": 0.36,
            "projected_away_score": 109.2,
            "projected_home_score": 117.4
          }
        }
        """)

        let snapshot = try XCTUnwrap(GameActivitySnapshot.liveActivityReading(for: scheduledDetail, now: Self.fixedNow))
        XCTAssertEqual(snapshot.lifecycle, .scheduled)
        XCTAssertNil(snapshot.homeScore)
        XCTAssertNil(snapshot.awayScore)
        XCTAssertEqual(snapshot.projectedAwayScore, 109)
        XCTAssertEqual(snapshot.projectedHomeScore, 117)
        XCTAssertEqual(snapshot.projectionLabel, "Projected final")

        let reading = GameActivityReading(snapshot: snapshot, eventID: snapshot.eventID)
        XCTAssertTrue(reading.hasProjection)
        XCTAssertFalse(reading.showsScore)

        let rendered = try await renderAndRecognizeText(
            GameActivityLockScreenView(reading: reading)
                .background(Color.white, in: RoundedRectangle(cornerRadius: 20, style: .continuous))
                .padding(12)
        )
        let blob = ocrBlob(rendered.lines)
        XCTAssertTrue(blob.contains("Proj"), "Missing Proj. header on scheduled card in \(blob)")
        XCTAssertTrue(blob.contains("Chance"), "Missing Chance header on scheduled card in \(blob)")
        XCTAssertTrue(blob.contains("109"), "Missing pregame away projected score in \(blob)")
        XCTAssertTrue(blob.contains("117"), "Missing pregame home projected score in \(blob)")
        XCTAssertTrue(blob.contains("36%"), "Missing scheduled away chance in \(blob)")
        XCTAssertTrue(blob.contains("64%"), "Missing scheduled home chance in \(blob)")
    }

    // MARK: - 3. Pregame pair never slips onto a live game

    func testPregameProjectionIsRefusedOnLiveSnapshotAndLiveBareOddsWithheld() throws {
        for badLabel in ["Pregame projection", "Pregame projection (90 min)", "Projection before scheduled start"] {
            let liveWithPregame = try XCTUnwrap(GameActivitySnapshot(
                eventID: 1452503,
                homeTeam: "Boston Celtics",
                awayTeam: "Indiana Pacers",
                lifecycle: .live,
                homeScore: 80,
                awayScore: 76,
                homeProbability: 0.62,
                awayProbability: 0.38,
                sport: "basketball_nba",
                scoreObservedAt: Self.fixedNow,
                probabilityObservedAt: Self.fixedNow,
                projectedHomeScore: 117,
                projectedAwayScore: 109,
                projectionLabel: badLabel
            ))
            XCTAssertNil(liveWithPregame.projectedHomeScore, "Must refuse \(badLabel) on live snapshot")
            XCTAssertNil(liveWithPregame.projectedAwayScore)
            XCTAssertNil(liveWithPregame.projectionLabel)
        }

        // Bare current_odds.projected_* without live_projection must never render on live Lock Screen
        let liveBareOnly = try decode(EventDetail.self, json: """
        {
          "id": 1452504,
          "sport": "basketball_nba",
          "sport_name": "NBA",
          "status": "live",
          "commence_time": "2026-12-03T22:00:00Z",
          "away_team": "Indiana Pacers",
          "home_team": "Boston Celtics",
          "away_score": 88,
          "home_score": 96,
          "score_source": "espn",
          "score_observed_at": "\(Self.freshStamp)",
          "current_odds": {
            "home_probability": 0.66,
            "away_probability": 0.34,
            "projected_away_score": 109.0,
            "projected_home_score": 117.0
          }
        }
        """)
        let liveReading = try XCTUnwrap(GameActivitySnapshot.liveActivityReading(for: liveBareOnly, now: Self.fixedNow))
        XCTAssertNil(liveReading.projectedHomeScore)
        XCTAssertNil(liveReading.projectedAwayScore)
        XCTAssertNil(liveReading.projectionLabel)
        XCTAssertFalse(GameActivityReading(snapshot: liveReading, eventID: liveReading.eventID).hasProjection)
    }

    // MARK: - 4. After final: real score only, never projected final

    func testFinalSnapshotShowsRealScoreOnlyAndDropsProjection() async throws {
        let finalSnap = try XCTUnwrap(GameActivitySnapshot(
            eventID: 1452505,
            homeTeam: "Boston Celtics",
            awayTeam: "Indiana Pacers",
            lifecycle: .final,
            homeScore: 112,
            awayScore: 104,
            sport: "basketball_nba",
            homeAbbreviation: "BOS",
            awayAbbreviation: "IND",
            homeColorHex: "#007A33",
            awayColorHex: "#002D62",
            projectedHomeScore: 118,
            projectedAwayScore: 110,
            projectionLabel: "Projected final",
            servedResult: "home",
            pregameAwayPercent: 36,
            pregameHomePercent: 64
        ))
        XCTAssertNil(finalSnap.projectedHomeScore)
        XCTAssertNil(finalSnap.projectedAwayScore)
        XCTAssertNil(finalSnap.projectionLabel)

        let reading = GameActivityReading(snapshot: finalSnap, eventID: finalSnap.eventID)
        XCTAssertFalse(reading.hasProjection)

        let rendered = try await renderAndRecognizeText(
            GameActivityLockScreenView(reading: reading)
                .background(Color.white, in: RoundedRectangle(cornerRadius: 20, style: .continuous))
                .padding(12)
        )
        let blob = ocrBlob(rendered.lines)
        XCTAssertTrue(blob.contains("Final"), "Missing Final header in \(blob)")
        XCTAssertTrue(blob.contains("104"), "Missing away final score in \(blob)")
        XCTAssertTrue(blob.contains("112"), "Missing home final score in \(blob)")
        XCTAssertFalse(blob.contains("Proj"), "Final Lock Screen card must not show Proj. in \(blob)")
        XCTAssertFalse(blob.contains("118"), "Final Lock Screen card must not show projected score in \(blob)")
    }

    // MARK: - 5. Larger Dynamic Type sizes do not cut off projected final

    func testLargerTextSizesStackCleanlyWithoutCuttingOffNumbers() async throws {
        let snap = try XCTUnwrap(GameActivitySnapshot(
            eventID: 1452506,
            homeTeam: "Boston Celtics",
            awayTeam: "Indiana Pacers",
            lifecycle: .live,
            homeScore: 96,
            awayScore: 88,
            homeProbability: 0.66,
            awayProbability: 0.34,
            sport: "basketball_nba",
            scoreObservedAt: Self.fixedNow,
            probabilityObservedAt: Self.fixedNow,
            homeAbbreviation: "BOS",
            awayAbbreviation: "IND",
            homeColorHex: "#007A33",
            awayColorHex: "#002D62",
            periodLabel: "Q3",
            projectedHomeScore: 118,
            projectedAwayScore: 112,
            projectionLabel: "Projected final"
        ))
        let card = GameActivityLockScreenView(reading: GameActivityReading(snapshot: snap, eventID: snap.eventID))
            .background(Color.white, in: RoundedRectangle(cornerRadius: 20, style: .continuous))
            .padding(12)

        for size in [DynamicTypeSize.xxLarge, DynamicTypeSize.accessibility5] {
            let rendered = try await renderAndRecognizeText(card, width: 390, dynamicTypeSize: size)
            XCTAssertGreaterThan(rendered.height, 90)
            let blob = ocrBlob(rendered.lines)
            XCTAssertTrue(blob.contains("88"), "Missing real away score at \(size): \(blob)")
            XCTAssertTrue(blob.contains("96"), "Missing real home score at \(size): \(blob)")
            XCTAssertTrue(blob.contains("112"), "Missing projected away score at \(size): \(blob)")
            XCTAssertTrue(blob.contains("118"), "Missing projected home score at \(size): \(blob)")
            if size.isAccessibilitySize {
                XCTAssertTrue(blob.contains("Projected"), "Expected stacked Projected line at \(size): \(blob)")
            }
        }
    }

    // MARK: - 6. Side-by-side 390 pt renders: EventCardView vs GameActivityLockScreenView across all 3 states

    func testRenderEventCardBesideLockScreenCardInAllThreeStates390pt() async throws {
        let outDir = ProcessInfo.processInfo.environment["BAINLUCK_EXPORT_14525_DIR"]
            .flatMap { $0.isEmpty ? nil : URL(fileURLWithPath: $0, isDirectory: true) }
        if let outDir {
            try FileManager.default.createDirectory(at: outDir, withIntermediateDirectories: true)
        }

        let beforeFeed = try decode(FeedEventData.self, json: """
        {
          "id": 1452510,
          "sport": "basketball_nba",
          "sport_name": "NBA",
          "status": "scheduled",
          "commence_time": "\(Self.futureCommenceStamp)",
          "away_team": "Indiana Pacers",
          "home_team": "Boston Celtics",
          "away_team_data": { "abbreviation": "IND", "primary_color": "#002D62", "secondary_color": "#FDBB30" },
          "home_team_data": { "abbreviation": "BOS", "primary_color": "#007A33" },
          "hero_probability": 0.64,
          "hero_probability_away": 0.36,
          "hero_probability_observed_at": "\(Self.freshStamp)",
          "current_odds": {
            "home_probability": 0.64,
            "away_probability": 0.36,
            "away_rendered_percent": 36,
            "home_rendered_percent": 64,
            "projected_away_score": 109.0,
            "projected_home_score": 117.0
          }
        }
        """)
        let beforeSnap = try XCTUnwrap(GameActivitySnapshot(
            eventID: 1452510,
            homeTeam: "Boston Celtics",
            awayTeam: "Indiana Pacers",
            lifecycle: .scheduled,
            homeProbability: 0.64,
            awayProbability: 0.36,
            sport: "basketball_nba",
            probabilityObservedAt: Self.fixedNow,
            homeAbbreviation: "BOS",
            awayAbbreviation: "IND",
            homeColorHex: "#007A33",
            awayColorHex: "#002D62",
            projectedHomeScore: 117,
            projectedAwayScore: 109,
            projectionLabel: "Projected final"
        ))

        let liveFeed = try decode(FeedEventData.self, json: """
        {
          "id": 1452511,
          "sport": "basketball_nba",
          "sport_name": "NBA",
          "status": "live",
          "commence_time": "\(Self.liveCommenceStamp)",
          "away_team": "Indiana Pacers",
          "home_team": "Boston Celtics",
          "away_score": 88,
          "home_score": 96,
          "espn": { "period": "Q3", "game_clock": "05:12" },
          "away_team_data": { "abbreviation": "IND", "primary_color": "#002D62", "secondary_color": "#FDBB30" },
          "home_team_data": { "abbreviation": "BOS", "primary_color": "#007A33" },
          "hero_probability": 0.66,
          "hero_probability_away": 0.34,
          "hero_probability_observed_at": "\(Self.freshStamp)",
          "current_odds": {
            "home_probability": 0.66,
            "away_probability": 0.34,
            "away_rendered_percent": 34,
            "home_rendered_percent": 66,
            "live_projection": {
              "projected_away_score": 112.0,
              "projected_home_score": 118.0,
              "source": "sportsbooks",
              "basis": "consensus_spread_total",
              "bookmaker_count": 15,
              "unit": "points",
              "period": "full_game",
              "kind": "in_play",
              "boundary": "commence_time",
              "boundary_at": "\(Self.liveCommenceStamp)",
              "earliest_confirmed_at": "\(Self.freshStamp)",
              "latest_captured_at": "\(Self.freshStamp)"
            }
          }
        }
        """)
        let liveSnap = try XCTUnwrap(GameActivitySnapshot(
            eventID: 1452511,
            homeTeam: "Boston Celtics",
            awayTeam: "Indiana Pacers",
            lifecycle: .live,
            homeScore: 96,
            awayScore: 88,
            homeProbability: 0.66,
            awayProbability: 0.34,
            sport: "basketball_nba",
            scoreObservedAt: Self.fixedNow,
            probabilityObservedAt: Self.fixedNow,
            homeAbbreviation: "BOS",
            awayAbbreviation: "IND",
            homeColorHex: "#007A33",
            awayColorHex: "#002D62",
            periodLabel: "Q3",
            projectedHomeScore: 118,
            projectedAwayScore: 112,
            projectionLabel: "Projected final"
        ))

        let finalFeed = try decode(FeedEventData.self, json: """
        {
          "id": 1452512,
          "sport": "basketball_nba",
          "sport_name": "NBA",
          "status": "completed",
          "commence_time": "2026-12-03T18:00:00Z",
          "away_team": "Indiana Pacers",
          "home_team": "Boston Celtics",
          "away_score": 104,
          "home_score": 112,
          "away_team_data": { "abbreviation": "IND", "primary_color": "#002D62", "secondary_color": "#FDBB30" },
          "home_team_data": { "abbreviation": "BOS", "primary_color": "#007A33" },
          "prematch_odds": {
            "away_probability": 0.36,
            "home_probability": 0.64,
            "away_rendered_percent": 36,
            "home_rendered_percent": 64
          }
        }
        """)
        let finalSnap = try XCTUnwrap(GameActivitySnapshot(
            eventID: 1452512,
            homeTeam: "Boston Celtics",
            awayTeam: "Indiana Pacers",
            lifecycle: .final,
            homeScore: 112,
            awayScore: 104,
            sport: "basketball_nba",
            homeAbbreviation: "BOS",
            awayAbbreviation: "IND",
            homeColorHex: "#007A33",
            awayColorHex: "#002D62",
            servedResult: "home",
            pregameAwayPercent: 36,
            pregameHomePercent: 64
        ))

        let cases: [(filename: String, title: String, feed: FeedEventData, snap: GameActivitySnapshot)] = [
            ("14525-before-390.png", "BEFORE START · Event Card vs Lock Screen", beforeFeed, beforeSnap),
            ("14525-live-390.png", "WHILE LIVE · Event Card vs Lock Screen", liveFeed, liveSnap),
            ("14525-final-390.png", "AFTER FINAL · Event Card vs Lock Screen", finalFeed, finalSnap),
        ]

        for item in cases {
            let panel = VStack(alignment: .leading, spacing: 12) {
                Text(item.title)
                    .font(.subheadline.weight(.bold))
                    .foregroundStyle(.primary)
                    .fixedSize(horizontal: false, vertical: true)

                Text("Event card")
                    .font(.caption.weight(.semibold))
                    .foregroundStyle(.secondary)
                EventCardView(event: item.feed, reason: nil)
                    .padding(.horizontal, 14)
                    .padding(.vertical, 8)
                    .background(Color.cardBackground, in: RoundedRectangle(cornerRadius: 16, style: .continuous))
                    .overlay(
                        RoundedRectangle(cornerRadius: 16, style: .continuous)
                            .stroke(HeadlineStyleTable199.cardBorderInk, lineWidth: 1)
                    )

                Text("Lock Screen card")
                    .font(.caption.weight(.semibold))
                    .foregroundStyle(.secondary)
                GameActivityLockScreenView(
                    reading: GameActivityReading(snapshot: item.snap, eventID: item.snap.eventID)
                )
                .background(Color.white, in: RoundedRectangle(cornerRadius: 20, style: .continuous))
                .overlay(
                    RoundedRectangle(cornerRadius: 20, style: .continuous)
                        .stroke(HeadlineStyleTable199.cardBorderInk, lineWidth: 1)
                )
            }
            .padding(16)
            .frame(width: 390, alignment: .leading)
            .background(Color(uiColor: .systemGroupedBackground))

            let rendered = try await renderAndRecognizeText(panel, width: 390, dynamicTypeSize: .large)
            let data = try XCTUnwrap(rendered.image.pngData())
            XCTAssertGreaterThan(data.count, 1024)

            let attachment = XCTAttachment(data: data, uniformTypeIdentifier: "public.png")
            attachment.name = item.filename
            attachment.lifetime = .keepAlways
            add(attachment)

            if let outDir {
                try data.write(to: outDir.appendingPathComponent(item.filename))
            }
        }
    }
}
#endif
