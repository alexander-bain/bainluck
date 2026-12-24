import SwiftUI
import UIKit
import XCTest
@testable import Bain_Luck

/// #12740 — Golf `"Pregame"` reads the server's first-tee cutoff blend (`pregame_probability`),
/// never the first stored `opening_probability`. When `pregame_probability` is absent, `"Pregame"`
/// stays empty (`nil` / `"Not recorded"` / hidden).
@MainActor
final class GolfPregameCutoff12740Tests: XCTestCase {
    private let refNow = Date(timeIntervalSince1970: 1_762_639_200) // 2025-11-08T22:00:00Z
    private let freshISO = "2025-11-08T21:50:00Z"

    private func makeDecoder() -> JSONDecoder {
        let d = JSONDecoder()
        d.keyDecodingStrategy = .convertFromSnakeCase
        return d
    }

    private func makeMarket(
        id: Int,
        name: String,
        status: String = "open",
        commenceTime: String = "2025-11-06T12:00:00Z",
        createdAt: String = "2025-11-03T12:00:00Z",
        outcomes: [[String: Any]]
    ) throws -> FuturesMarketDetail {
        let dict: [String: Any] = [
            "id": id,
            "name": name,
            "status": status,
            "source": "datagolf",
            "commence_time": commenceTime,
            "created_at": createdAt,
            "updated_at": freshISO,
            "outcomes": outcomes,
        ]
        return try makeDecoder().decode(
            FuturesMarketDetail.self,
            from: JSONSerialization.data(withJSONObject: dict)
        )
    }

    private func makePresentation(
        scheduleStatus: String,
        golferDicts: [[String: Any]]
    ) throws -> GolfTournamentPresentation {
        let dict: [String: Any] = [
            "tournament": [
                "name": "Hero World Challenge",
                "slug": "hero-world-challenge",
                "key": "hero_world_challenge",
                "is_major": false,
                "tour": "pga",
                "tour_label": "PGA Tour",
                "start_date": "2025-11-06",
                "end_date": "2025-11-09",
                "schedule_status": scheduleStatus,
                "commence_time": "2025-11-06T12:00:00Z",
                "pregame_as_of": "2025-11-06T12:00:00Z",
                "pregame_cutoff_basis": "first_play",
            ],
            "golfers": golferDicts,
            "evolution_market_id": 9801,
            "markets": [
                ["type": "winner", "label": "Tournament Winner", "market_ids": [9801], "market_names": ["Hero World Challenge Winner"]],
            ],
            "round_top_groups": [],
        ]
        let response = try makeDecoder().decode(
            GolfTournamentDetailResponse.self,
            from: JSONSerialization.data(withJSONObject: dict)
        )
        return GolfTournamentPresentation(response: response)
    }

    func testDecodesPregameProbabilityDistinctFromOpeningProbabilityAndPreservesNil() throws {
        let json = """
        {
          "tournament": {
            "name": "Hero World Challenge",
            "slug": "hero-world-challenge",
            "key": "hero_world_challenge",
            "schedule_status": "in_progress",
            "pregame_as_of": "2025-11-06T12:05:00Z",
            "pregame_cutoff_basis": "first_play"
          },
          "golfers": [
            {
              "name": "Scottie Scheffler",
              "probability": 0.278,
              "opening_probability": 0.35,
              "pregame_probability": 0.24,
              "pregame_source_mark": {
                "state": "blend",
                "sources": [
                  { "key": "datagolf", "name": "DataGolf", "probability": 0.24 }
                ]
              },
              "rank": 1
            },
            {
              "name": "Sepp Straka",
              "probability": 0.08,
              "opening_probability": 0.29,
              "pregame_probability": null,
              "pregame_source_mark": null,
              "rank": 2
            }
          ]
        }
        """
        let response = try makeDecoder().decode(
            GolfTournamentDetailResponse.self,
            from: Data(json.utf8)
        )
        XCTAssertEqual(response.tournament.pregameCutoffBasis, "first_play")
        XCTAssertEqual(response.golfers.count, 2)
        XCTAssertEqual(response.golfers[0].openingProbability, 0.35)
        XCTAssertEqual(response.golfers[0].pregameProbability, 0.24)
        XCTAssertEqual(response.golfers[0].pregameSourceMark?.sources.first?.name, "DataGolf")
        XCTAssertEqual(response.golfers[1].openingProbability, 0.29)
        XCTAssertNil(response.golfers[1].pregameProbability)

        let presentation = GolfTournamentPresentation(response: response)
        XCTAssertEqual(presentation.field[0].pregameProbability, 0.24)
        XCTAssertNil(presentation.field[1].pregameProbability)
    }

    func testRecordedAndFinalUsePregameProbabilityAndLeaveAbsentPregameEmptyDespitePreTeeOpening() throws {
        // Recorded phase: market has pre-tee created_at + opening_probability (0.35 / 0.29).
        // Scottie carries pregame_probability = 0.24 -> Pregame must be 24% (never 35%).
        // Sepp carries pregame_probability = nil -> Pregame must be empty (never 29%).
        let recordedPres = try makePresentation(
            scheduleStatus: "in_progress",
            golferDicts: [
                ["name": "Scottie Scheffler", "probability": 0.31, "opening_probability": 0.35, "pregame_probability": 0.24, "rank": 1],
                ["name": "Sepp Straka", "probability": 0.11, "opening_probability": 0.29, "rank": 2],
            ]
        )
        let winMarket = try makeMarket(
            id: 9801,
            name: "Hero World Challenge Winner",
            outcomes: [
                ["id": 1, "name": "Scottie Scheffler", "probability": 0.31, "opening_probability": 0.35, "observed_at": freshISO],
                ["id": 2, "name": "Sepp Straka", "probability": 0.11, "opening_probability": 0.29, "observed_at": freshISO],
            ]
        )
        let top5WithoutPregame = try makeMarket(
            id: 9802,
            name: "Hero World Challenge Top 5",
            outcomes: [
                ["id": 11, "name": "Scottie Scheffler", "probability": 0.62, "opening_probability": 0.54, "observed_at": freshISO],
            ]
        )
        let atlas = EventAtlasGolfTournament11666.TournamentAtlasData(
            winnerMarket: winMarket,
            top5Market: top5WithoutPregame
        )

        let scottieRecorded = EventAtlasGolfTournament11666.buildFinishExpectations(
            selectedGolferName: "Scottie Scheffler",
            presentation: recordedPres,
            atlasData: atlas,
            now: refNow
        )
        XCTAssertEqual(scottieRecorded.phase, .recorded)
        XCTAssertEqual(scottieRecorded.win.before?.text, "24%")
        XCTAssertEqual(scottieRecorded.win.deltaText, "+7.0 points since pregame")
        XCTAssertNil(scottieRecorded.top5.before, "Without pregame_probability, top5 must not fall back to opening_probability")

        let seppRecorded = EventAtlasGolfTournament11666.buildFinishExpectations(
            selectedGolferName: "Sepp Straka",
            presentation: recordedPres,
            atlasData: atlas,
            now: refNow
        )
        XCTAssertNil(seppRecorded.win.before, "Absent pregame_probability must stay nil even when pre-tee opening_probability is 29%")
        XCTAssertEqual(seppRecorded.win.beforeMissing, "Not recorded")

        let contenders = EventAtlasGolfTournament11666.buildJourneyContenders(
            presentation: recordedPres,
            atlasData: atlas,
            selectedGolferName: nil,
            now: refNow
        )
        XCTAssertEqual(contenders.first(where: { $0.name == "Scottie Scheffler" })?.pregameProbability, 0.24)
        XCTAssertNil(contenders.first(where: { $0.name == "Sepp Straka" })?.pregameProbability)

        // When NO golfer has pregame_probability, all contenders have nil even if opening_probability is populated.
        let noPregamePres = try makePresentation(
            scheduleStatus: "in_progress",
            golferDicts: [
                ["name": "Scottie Scheffler", "probability": 0.31, "opening_probability": 0.35, "rank": 1],
                ["name": "Sepp Straka", "probability": 0.11, "opening_probability": 0.29, "rank": 2],
            ]
        )
        let noPregameContenders = EventAtlasGolfTournament11666.buildJourneyContenders(
            presentation: noPregamePres,
            atlasData: atlas,
            selectedGolferName: nil,
            now: refNow
        )
        XCTAssertTrue(noPregameContenders.allSatisfy { $0.pregameProbability == nil })

        // Final phase: pregame_probability renders 24%, absent pregame_probability stays nil ("Lost" in chooser).
        let finalPres = try makePresentation(
            scheduleStatus: "completed",
            golferDicts: [
                ["name": "Scottie Scheffler", "probability": 1.0, "opening_probability": 0.35, "pregame_probability": 0.24, "is_winner": true, "rank": 1],
                ["name": "Sepp Straka", "probability": 0.0, "opening_probability": 0.29, "is_winner": false, "rank": 2],
            ]
        )
        let settledMarket = try makeMarket(
            id: 9801,
            name: "Hero World Challenge Winner",
            status: "settled",
            outcomes: [
                ["id": 1, "name": "Scottie Scheffler", "probability": 1.0, "opening_probability": 0.35, "is_winner": true, "resolution_source": "datagolf"],
                ["id": 2, "name": "Sepp Straka", "probability": 0.0, "opening_probability": 0.29, "is_winner": false, "resolution_source": "datagolf"],
            ]
        )
        let finalAtlas = EventAtlasGolfTournament11666.TournamentAtlasData(winnerMarket: settledMarket)

        let scottieFinal = EventAtlasGolfTournament11666.buildFinishExpectations(
            selectedGolferName: "Scottie Scheffler",
            presentation: finalPres,
            atlasData: finalAtlas,
            now: refNow
        )
        XCTAssertEqual(scottieFinal.phase, .final)
        XCTAssertEqual(scottieFinal.win.before?.text, "24%")

        let seppFinal = EventAtlasGolfTournament11666.buildFinishExpectations(
            selectedGolferName: "Sepp Straka",
            presentation: finalPres,
            atlasData: finalAtlas,
            now: refNow
        )
        XCTAssertNil(seppFinal.win.before)
        XCTAssertEqual(seppFinal.win.beforeMissing, "Not recorded")

        // Also render Light + Dark 390pt composite when GOLF_PREGAME_12740_RENDER_DIR is set.
        if let outDir = ProcessInfo.processInfo.environment["GOLF_PREGAME_12740_RENDER_DIR"], !outDir.isEmpty {
            try renderSheet(
                recordedPres: recordedPres,
                noPregamePres: noPregamePres,
                finalPres: finalPres,
                recordedAtlas: atlas,
                finalAtlas: finalAtlas,
                outDir: outDir
            )
        }
    }

    private func renderSheet(
        recordedPres: GolfTournamentPresentation,
        noPregamePres: GolfTournamentPresentation,
        finalPres: GolfTournamentPresentation,
        recordedAtlas: EventAtlasGolfTournament11666.TournamentAtlasData,
        finalAtlas: EventAtlasGolfTournament11666.TournamentAtlasData,
        outDir: String
    ) throws {
        let dir = URL(fileURLWithPath: outDir, isDirectory: true)
        try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)

        func card(title: String, presentation: GolfTournamentPresentation, atlas: EventAtlasGolfTournament11666.TournamentAtlasData, scheme: ColorScheme) -> some View {
            VStack(alignment: .leading, spacing: 6) {
                Text(title)
                    .font(.caption.weight(.bold))
                    .foregroundStyle(DS.textSecondaryReadable)
                EventAtlasGolfTournamentSection11666(
                    presentation: presentation,
                    atlasData: atlas,
                    now: refNow
                )
            }
            .padding(12)
            .frame(width: 390, alignment: .leading)
            .background(Color(uiColor: .systemGroupedBackground))
            .environment(\.colorScheme, scheme)
        }

        let composite = HStack(alignment: .top, spacing: 16) {
            VStack(alignment: .leading, spacing: 12) {
                Text("LIGHT · 390pt · #12740 Cutoff Blend").font(.headline)
                card(title: "Live (pregame_probability 24% vs opening 35%)", presentation: recordedPres, atlas: recordedAtlas, scheme: .light)
                card(title: "Live (pregame_probability nil -> column omitted, opening 29%)", presentation: noPregamePres, atlas: recordedAtlas, scheme: .light)
                card(title: "Final (pregame_probability 24%, Sepp nil -> Lost)", presentation: finalPres, atlas: finalAtlas, scheme: .light)
            }
            VStack(alignment: .leading, spacing: 12) {
                Text("DARK · 390pt · #12740 Cutoff Blend").font(.headline)
                card(title: "Live (pregame_probability 24% vs opening 35%)", presentation: recordedPres, atlas: recordedAtlas, scheme: .dark)
                card(title: "Live (pregame_probability nil -> column omitted, opening 29%)", presentation: noPregamePres, atlas: recordedAtlas, scheme: .dark)
                card(title: "Final (pregame_probability 24%, Sepp nil -> Lost)", presentation: finalPres, atlas: finalAtlas, scheme: .dark)
            }
        }
        .padding(16)
        .background(Color(uiColor: .systemBackground))

        let renderer = rendererForMeasurement(composite)
        renderer.scale = 2.0
        guard let image = renderer.uiImage, let data = image.pngData() else {
            XCTFail("Failed to render #12740 composite PNG")
            return
        }
        try data.write(to: dir.appendingPathComponent("sheet-12740-golf-pregame-390.png"), options: .atomic)
    }
}
