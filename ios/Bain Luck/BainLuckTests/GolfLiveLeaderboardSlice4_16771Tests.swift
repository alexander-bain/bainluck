#if os(iOS)
import SwiftUI
import UIKit
import Vision
import XCTest
@testable import Bain_Luck

/// Golf 2027 Slice 4 (#16771) — Tests `#16777` JSON contract parity, explicit `nil` vs `0.0`
/// probability handling, verified headshot guards, all 4 tournament states (`pre_tournament`,
/// Round 2 `in_play` projected vs final cut line, `delayed` with `nil` win prob staying `delayed`,
/// and `settled`), 320pt/390pt default & AX5 layout stability, Golf/Sports auto-surfacing,
/// and 390px simulator screenshot capture (gated behind `GOLF_16771_RENDER_DIR`).
@MainActor
final class GolfLiveLeaderboardSlice4_16771Tests: XCTestCase {

    private let fixedNow = ISO8601DateFormatter().date(from: "2027-01-09T20:00:00Z")!
    private let freshISO = "2027-01-09T19:55:00Z"

    private func makeDecoder() -> JSONDecoder {
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        return decoder
    }

    private func decodeJSON<T: Decodable>(_ type: T.Type, from dict: [String: Any]) throws -> T {
        let data = try JSONSerialization.data(withJSONObject: dict)
        return try makeDecoder().decode(T.self, from: data)
    }

    // MARK: - 1. Contract Decoding, Backwards Compatibility & nil vs 0.0

    func testBackwardsCompatibleLegacyPayloadDecodesCleanly() throws {
        let legacyDetail: [String: Any] = [
            "tournament": [
                "name": "Pinehurst Valley Invitational",
                "slug": "pinehurst-valley-invitational",
                "tour": "pga",
                "tour_label": "PGA Tour",
                "schedule_status": "upcoming",
                "start_date": "2027-01-14",
                "end_date": "2027-01-17",
            ],
            "golfers": [
                ["name": "Callum Reed", "probability": 0.145, "rank": 1],
                ["name": "Devon Brooks", "probability": 0.092, "rank": 2],
            ],
            "markets": [],
            "round_top_groups": [],
        ]
        let response = try decodeJSON(GolfTournamentDetailResponse.self, from: legacyDetail)
        XCTAssertNil(response.tournament.liveState)
        XCTAssertNil(response.tournament.cutLine)
        XCTAssertNil(response.tournament.playStatus)
        XCTAssertNil(response.tournament.delayReason)
        XCTAssertTrue(response.movers1h.isEmpty)
        XCTAssertEqual(response.golfers.count, 2)
        XCTAssertEqual(response.golfers[0].rawWinProbability ?? -1, 0.145, accuracy: 0.0001)

        // Legacy leaderboard with missing new fields also decodes cleanly.
        let legacyLB: [String: Any] = [
            "status": "live",
            "event_name": "Pinehurst Valley Invitational",
            "current_round": 2,
            "players": [
                [
                    "position": "1",
                    "name": "Callum Reed",
                    "score": "-9",
                    "total_score_raw": -9,
                    "today": "-4",
                    "today_raw": -4,
                    "thru": 14,
                    "hole": 15,
                    "win_prob": 22.4,
                ],
            ],
        ]
        let lb = try decodeJSON(GolfLeaderboardResponse.self, from: legacyLB)
        XCTAssertNil(lb.liveState)
        XCTAssertNil(lb.cutLine)
        XCTAssertTrue(lb.movers1h.isEmpty)
        XCTAssertEqual(lb.players.first?.thru, "14")
        XCTAssertEqual(lb.players.first?.winProb ?? -1, 22.4, accuracy: 0.001)
    }

    func testExplicitNilVsZeroAndVerifiedHeadshotGuard() throws {
        // Explicit nil vs 0.0 vs tiny active probability
        XCTAssertEqual(GolfLiveSurfacing16771.formatFinishProbability(nil), absentProbabilityMarker)
        XCTAssertEqual(GolfLiveSurfacing16771.formatFinishProbability(0.0), "0%")
        XCTAssertEqual(GolfLiveSurfacing16771.formatFinishProbability(0.002), "<1%")
        XCTAssertEqual(GolfLiveSurfacing16771.formatFinishProbability(0.996), ">99%")
        XCTAssertEqual(GolfLiveSurfacing16771.formatFinishProbability(0.244), "24%")

        // Verified headshot policy
        XCTAssertNotNil(
            GolfLiveSurfacing16771.verifiedHeadshotURL(
                from: "https://cdn.example.com/headshots/golf/callum-reed.png",
                presentation: "portrait"
            )
        )
        XCTAssertNil(
            GolfLiveSurfacing16771.verifiedHeadshotURL(
                from: "https://images.pexels.com/photos/1234/golf.jpg",
                presentation: "portrait"
            )
        )
        XCTAssertNil(
            GolfLiveSurfacing16771.verifiedHeadshotURL(
                from: "https://cdn.example.com/headshots/nba/scottie-barnes.png",
                presentation: "portrait"
            )
        )
        XCTAssertNil(
            GolfLiveSurfacing16771.verifiedHeadshotURL(
                from: "https://cdn.example.com/headshots/golf/callum-reed.png",
                presentation: "monogram"
            )
        )
        XCTAssertEqual(
            GolfLiveSurfacing16771.monogramInitials(for: "Tariq Al-Mansoor", monogram: nil),
            "TA"
        )
        XCTAssertEqual(
            GolfLiveSurfacing16771.monogramInitials(
                for: "Callum Reed",
                monogram: GolfHeadshotMonogram(initials: "cr")
            ),
            "CR"
        )

        // CodingKeys verification: movement_1h -> movement1H, movers_1h -> movers1H
        let lbDict: [String: Any] = [
            "status": "live",
            "live_state": "in_play",
            "event_name": "Pinehurst Valley Invitational",
            "current_round": 2,
            "movers_1h": [
                [
                    "name": "Callum Reed",
                    "probability": 0.244,
                    "win_prob": 24.4,
                    "movement_1h": 0.042,
                    "movement_1h_points": 4.2,
                ],
            ],
            "players": [
                [
                    "position": "1",
                    "name": "Callum Reed",
                    "score": "-9",
                    "total_score_raw": -9,
                    "today": "-5",
                    "today_raw": -5,
                    "thru": "16",
                    "hole": "17",
                    "win_prob": NSNull(),
                    "is_cut": false,
                    "finish_probabilities": [
                        "win": NSNull(),
                        "top_5": 0.61,
                        "top_10": 0.78,
                        "top_20": 0.89,
                        "make_cut": 0.996,
                    ],
                    "movement_1h": 0.042,
                    "movement_1h_points": 4.2,
                ],
                [
                    "position": "CUT",
                    "name": "Owen Gallagher",
                    "score": "+3",
                    "total_score_raw": 3,
                    "today": "+2",
                    "today_raw": 2,
                    "thru": "F",
                    "hole": "F",
                    "win_prob": 0.0,
                    "is_cut": true,
                    "finish_probabilities": [
                        "win": 0.0,
                        "top_5": 0.0,
                        "top_10": 0.0,
                        "top_20": 0.0,
                        "make_cut": 0.0,
                    ],
                ],
            ],
        ]
        let lb = try decodeJSON(GolfLeaderboardResponse.self, from: lbDict)
        XCTAssertEqual(lb.liveState, .inPlay)
        XCTAssertEqual(lb.movers1h.count, 1)
        XCTAssertEqual(lb.movers1h[0].movement1h ?? 0, 0.042, accuracy: 0.0001)
        XCTAssertEqual(lb.movers1h[0].movement1hPoints ?? 0, 4.2, accuracy: 0.01)

        XCTAssertNil(lb.players[0].winProb)
        XCTAssertNil(lb.players[0].finishProbabilities?.win)
        XCTAssertEqual(lb.players[0].finishProbabilities?.makeCut ?? 0, 0.996, accuracy: 0.0001)
        XCTAssertEqual(lb.players[0].movement1h ?? 0, 0.042, accuracy: 0.0001)

        XCTAssertEqual(lb.players[1].winProb, 0.0)
        XCTAssertEqual(lb.players[1].finishProbabilities?.win, 0.0)
        XCTAssertEqual(lb.players[1].isCut, true)
    }

    // MARK: - 2. Fixture Builder (4 States, Invented Names Only)

    private func makeTournamentDetail(
        liveState: String,
        scheduleStatus: String,
        currentRound: Int?,
        cutLine: [String: Any]?,
        playStatus: String? = nil,
        delayReason: String? = nil,
        movers1h: [[String: Any]] = [],
        golfers: [[String: Any]]
    ) throws -> GolfTournamentDetailResponse {
        var tourDict: [String: Any] = [
            "name": "Pinehurst Valley Invitational",
            "slug": "pinehurst-valley-invitational",
            "key": "pinehurst",
            "is_major": false,
            "tour": "pga",
            "tour_label": "PGA Tour",
            "start_date": "2027-01-08",
            "end_date": "2027-01-11",
            "venue": "Pinehurst Valley Club",
            "location": "Pinehurst, NC",
            "schedule_status": scheduleStatus,
            "commence_time": "2027-01-08T13:00:00Z",
            "live_state": liveState,
            "leaderboard_updated_at": freshISO,
        ]
        if let currentRound { tourDict["current_round"] = currentRound }
        if let cutLine { tourDict["cut_line"] = cutLine }
        if let playStatus { tourDict["play_status"] = playStatus }
        if let delayReason { tourDict["delay_reason"] = delayReason }

        let root: [String: Any] = [
            "tournament": tourDict,
            "golfers": golfers,
            "movers_1h": movers1h,
            "markets": [],
            "round_top_groups": [],
        ]
        return try decodeJSON(GolfTournamentDetailResponse.self, from: root)
    }

    private func makePreTournamentResponse() throws -> GolfTournamentDetailResponse {
        try makeTournamentDetail(
            liveState: "pre_tournament",
            scheduleStatus: "upcoming",
            currentRound: nil,
            cutLine: nil,
            golfers: [
                [
                    "name": "Callum Reed", "rank": 1, "probability": 0.184,
                    "finish_probabilities": ["win": 0.184, "top_5": 0.44, "top_10": 0.61, "top_20": 0.78, "make_cut": 0.91],
                    "headshot_monogram": ["initials": "CR", "bg_hex": "#14532d", "accent_hex": "#16a34a"],
                ],
                [
                    "name": "Devon Brooks", "rank": 2, "probability": 0.121,
                    "finish_probabilities": ["win": 0.121, "top_5": 0.34, "top_10": 0.50, "top_20": 0.69, "make_cut": 0.85],
                    "headshot_monogram": ["initials": "DB", "bg_hex": "#14532d", "accent_hex": "#16a34a"],
                ],
                [
                    "name": "Tariq Al-Mansoor", "rank": 3, "probability": 0.088,
                    "finish_probabilities": ["win": 0.088, "top_5": 0.25, "top_10": 0.40, "top_20": 0.60, "make_cut": 0.79],
                ],
                [
                    "name": "Henrik Lind", "rank": 4, "probability": 0.004,
                    "finish_probabilities": ["win": 0.004, "top_5": 0.02, "top_10": 0.05, "top_20": 0.14, "make_cut": 0.42],
                ],
            ]
        )
    }

    private func makeRound2Response(cutStatus: String, cutScore: Int, cutDisplay: String) throws -> GolfTournamentDetailResponse {
        try makeTournamentDetail(
            liveState: "in_play",
            scheduleStatus: "in_progress",
            currentRound: 2,
            cutLine: [
                "cut_line_score": cutScore,
                "cut_line_display": cutDisplay,
                "cut_line_status": cutStatus,
                "players_making_cut": 65,
                "players_missed_cut": 71,
            ],
            movers1h: [
                ["name": "Callum Reed", "probability": 0.244, "win_prob": 24.4, "movement_1h": 0.042, "movement_1h_points": 4.2],
                ["name": "Devon Brooks", "probability": 0.132, "win_prob": 13.2, "movement_1h": -0.021, "movement_1h_points": -2.1],
                ["name": "Tariq Al-Mansoor", "probability": 0.095, "win_prob": 9.5, "movement_1h": 0.018, "movement_1h_points": 1.8],
            ],
            golfers: [
                [
                    "name": "Callum Reed", "rank": 1, "position": "1", "probability": 0.244,
                    "total_score": -9, "total_score_display": "-9", "today_score": -5, "today_score_display": "-5",
                    "thru": "16", "current_round": 2, "is_cut": false,
                    "finish_probabilities": ["win": 0.244, "top_5": 0.62, "top_10": 0.79, "top_20": 0.90, "make_cut": 0.996],
                    "movement_1h": 0.042, "movement_1h_points": 4.2,
                ],
                [
                    "name": "Devon Brooks", "rank": 2, "position": "T2", "probability": 0.132,
                    "total_score": -6, "total_score_display": "-6", "today_score": -2, "today_score_display": "-2",
                    "thru": "15", "current_round": 2, "is_cut": false,
                    "finish_probabilities": ["win": 0.132, "top_5": 0.44, "top_10": 0.65, "top_20": 0.82, "make_cut": 0.97],
                    "movement_1h": -0.021, "movement_1h_points": -2.1,
                ],
                [
                    "name": "Tariq Al-Mansoor", "rank": 3, "position": "T2", "probability": 0.095,
                    "total_score": -6, "total_score_display": "-6", "today_score": -4, "today_score_display": "-4",
                    "thru": "F", "current_round": 2, "is_cut": false,
                    "finish_probabilities": ["win": 0.095, "top_5": 0.36, "top_10": 0.57, "top_20": 0.76, "make_cut": 0.96],
                    "movement_1h": 0.018, "movement_1h_points": 1.8,
                ],
                [
                    "name": "Henrik Lind", "rank": 4, "position": "T54", "probability": 0.004,
                    "total_score": cutScore, "total_score_display": cutDisplay, "today_score": 0, "today_score_display": "E",
                    "thru": "14", "current_round": 2, "is_cut": false,
                    "finish_probabilities": ["win": 0.004, "top_5": 0.03, "top_10": 0.09, "top_20": 0.24, "make_cut": 0.58],
                ],
                [
                    "name": "Mateo Silva", "rank": 5, "position": "CUT", "probability": 0.0,
                    "total_score": cutScore + 2, "total_score_display": "+\(max(1, cutScore + 2))", "today_score": 2, "today_score_display": "+2",
                    "thru": "F", "current_round": 2, "is_cut": true,
                    "finish_probabilities": ["win": 0.0, "top_5": 0.0, "top_10": 0.0, "top_20": 0.0, "make_cut": 0.0],
                ],
                [
                    "name": "Owen Gallagher", "rank": 6, "position": "CUT", "probability": 0.0,
                    "total_score": cutScore + 4, "total_score_display": "+\(max(3, cutScore + 4))", "today_score": 3, "today_score_display": "+3",
                    "thru": "F", "current_round": 2, "is_cut": true,
                    "finish_probabilities": ["win": 0.0, "top_5": 0.0, "top_10": 0.0, "top_20": 0.0, "make_cut": 0.0],
                ],
            ]
        )
    }

    private func makeDelayedNilWinResponse() throws -> GolfTournamentDetailResponse {
        try makeTournamentDetail(
            liveState: "delayed",
            scheduleStatus: "in_progress",
            currentRound: 2,
            cutLine: [
                "cut_line_score": -1,
                "cut_line_display": "-1",
                "cut_line_status": "projected",
            ],
            playStatus: "rain_delay",
            delayReason: "Play suspended due to lightning in the area.",
            movers1h: [],
            golfers: [
                [
                    "name": "Callum Reed", "rank": 1, "position": "1",
                    "probability": NSNull(),
                    "total_score": -8, "total_score_display": "-8", "today_score": -3, "today_score_display": "-3",
                    "thru": "8", "current_round": 2, "is_cut": false,
                    "finish_probabilities": ["win": NSNull(), "top_5": NSNull(), "top_10": 0.72, "top_20": 0.85, "make_cut": 0.96],
                ],
                [
                    "name": "Devon Brooks", "rank": 2, "position": "2",
                    "probability": 0.0,
                    "total_score": -5, "total_score_display": "-5", "today_score": -1, "today_score_display": "-1",
                    "thru": "7", "current_round": 2, "is_cut": false,
                    "finish_probabilities": ["win": 0.0, "top_5": 0.0, "top_10": 0.0, "top_20": 0.0, "make_cut": 0.0],
                ],
            ]
        )
    }

    private func makeSettledResponseWithStaleDelayMetadata() throws -> GolfTournamentDetailResponse {
        try makeTournamentDetail(
            liveState: "settled",
            scheduleStatus: "completed",
            currentRound: 4,
            cutLine: [
                "cut_line_score": 0,
                "cut_line_display": "E",
                "cut_line_status": "final",
                "players_making_cut": 68,
                "players_missed_cut": 68,
            ],
            playStatus: "rain_delay",
            delayReason: "Stale delay text that must never show once settled",
            movers1h: [
                ["name": "Callum Reed", "probability": 0.95, "movement_1h": 0.25, "movement_1h_points": 25.0],
            ],
            golfers: [
                [
                    "name": "Callum Reed", "rank": 1, "position": "1", "probability": 1.0,
                    "total_score": -16, "total_score_display": "-16",
                    "is_winner": true, "won": true, "is_cut": false,
                ],
                [
                    "name": "Devon Brooks", "rank": 2, "position": "2", "probability": 0.0,
                    "total_score": -14, "total_score_display": "-14",
                    "is_winner": false, "won": false, "is_cut": false,
                ],
                [
                    "name": "Mateo Silva", "rank": 3, "position": "CUT", "probability": 0.0,
                    "total_score": 3, "total_score_display": "+3",
                    "is_winner": false, "won": false, "is_cut": true,
                ],
            ]
        )
    }

    // MARK: - 3. Rendering & OCR Helpers

    private func renderImage<V: View>(
        _ view: V,
        width: CGFloat = 390,
        height: CGFloat = 1100,
        dynamicTypeSize: DynamicTypeSize = .large
    ) throws -> UIImage {
        let host = hostForMeasurement(
            view.frame(width: width, alignment: .topLeading)
                .background(Color(uiColor: .systemGroupedBackground))
                .environment(\.colorScheme, .light)
                .environment(\.horizontalSizeClass, .compact),
            at: dynamicTypeSize
        )
        let measuredH = ceil(host.sizeThatFits(in: CGSize(width: width, height: 3200)).height)
        let targetH = max(180, min(height, measuredH + 24))
        let frame = CGRect(x: 0, y: 0, width: width, height: targetH)
        host.view.frame = frame

        let scene = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first
        let window = scene.map { UIWindow(windowScene: $0) } ?? UIWindow(frame: frame)
        window.frame = frame
        window.overrideUserInterfaceStyle = .light
        window.rootViewController = host
        window.isHidden = false
        window.makeKeyAndVisible()
        defer {
            window.isHidden = true
            window.rootViewController = nil
        }

        let until = Date().addingTimeInterval(0.35)
        repeat {
            host.view.setNeedsLayout()
            host.view.layoutIfNeeded()
            RunLoop.current.run(until: Date().addingTimeInterval(0.02))
        } while Date() < until

        let fmt = UIGraphicsImageRendererFormat()
        fmt.scale = 2.0
        fmt.opaque = true
        return UIGraphicsImageRenderer(size: frame.size, format: fmt).image { _ in
            _ = host.view.drawHierarchy(in: frame, afterScreenUpdates: true)
        }
    }

    private func ocrText(_ image: UIImage) throws -> String {
        guard let cg = image.cgImage else { return "" }
        let req = VNRecognizeTextRequest()
        req.recognitionLevel = .accurate
        req.recognitionLanguages = ["en-US"]
        req.usesLanguageCorrection = false
        try VNImageRequestHandler(cgImage: cg, options: [:]).perform([req])
        return (req.results ?? []).compactMap { $0.topCandidates(1).first?.string }.joined(separator: "\n")
    }

    private func saveIfRequested(_ image: UIImage, filename: String) throws {
        let env = ProcessInfo.processInfo.environment
        guard let dir = env["GOLF_16771_RENDER_DIR"] ?? env["TEST_RUNNER_GOLF_16771_RENDER_DIR"],
              !dir.isEmpty,
              let png = image.pngData() else {
            return
        }
        let url = URL(fileURLWithPath: dir, isDirectory: true).appendingPathComponent(filename)
        try FileManager.default.createDirectory(at: url.deletingLastPathComponent(), withIntermediateDirectories: true)
        try png.write(to: url)
    }

    // MARK: - 4. State Tests (Model + View + OCR + 320/390 AX5 Layout)

    func testAllFourStatesRenderCleanlyAndDelayedWithNilWinStaysDelayed() throws {
        // State 1: Pre-tournament
        let preResp = try makePreTournamentResponse()
        let prePres = GolfTournamentPresentation(response: preResp)
        XCTAssertEqual(prePres.resolvedLiveState(now: fixedNow), .preTournament)
        let preSection = EventAtlasGolfTournamentSection11666(presentation: prePres, atlasData: .init(), now: fixedNow)
            .padding(.horizontal, 16).padding(.vertical, 12)
        let preImg = try renderImage(preSection, height: 1400)
        try saveIfRequested(preImg, filename: "golf-16771-state1-pre-tournament-390.png")
        let preOCR = try ocrText(preImg)
        XCTAssertTrue(preOCR.contains("PRE-TOURNAMENT"), preOCR)
        XCTAssertTrue(preOCR.contains("Callum Reed"), preOCR)
        XCTAssertTrue(preOCR.contains("<1%"), "Tiny active pre-tournament win prob must show <1%: \(preOCR)")
        XCTAssertFalse(preOCR.contains("Projected cut"), preOCR)
        XCTAssertFalse(preOCR.contains("Play delayed"), preOCR)
        XCTAssertFalse(preOCR.contains("What just moved"), preOCR)

        // State 2a: Round 2 live — projected cut line
        let r2ProjResp = try makeRound2Response(cutStatus: "projected", cutScore: -1, cutDisplay: "-1")
        let r2ProjPres = GolfTournamentPresentation(response: r2ProjResp)
        XCTAssertEqual(r2ProjPres.resolvedLiveState(now: fixedNow), .inPlay)
        let r2ProjSection = EventAtlasGolfTournamentSection11666(presentation: r2ProjPres, atlasData: .init(), now: fixedNow)
            .padding(.horizontal, 16).padding(.vertical, 12)
        let r2ProjImg = try renderImage(r2ProjSection, height: 1700)
        try saveIfRequested(r2ProjImg, filename: "golf-16771-state2-round2-projected-cut-390.png")
        let r2ProjAX5Card = try XCTUnwrap(
            EventAtlasGolfTournament11666.buildUnifiedLiveLeaderboardCard(
                from: r2ProjPres,
                atlasData: .init(),
                resolvedState: .inPlay
            )
        )
        let r2ProjAX5View = VStack(alignment: .leading, spacing: 12) {
            GolfWhatJustMovedStrip16771(movers: r2ProjPres.movers1h)
            GolfLiveLeaderboardCardView16771(card: r2ProjAX5Card, liveState: .inPlay)
        }
        .padding(.horizontal, 16)
        .padding(.vertical, 12)
        // Cap at 1900pt so the AX5 backing store stays below CoreAnimation's 8192px limit.
        let r2ProjAX5Img = try renderImage(r2ProjAX5View, height: 1900, dynamicTypeSize: .accessibility5)
        try saveIfRequested(r2ProjAX5Img, filename: "golf-16771-state2-round2-ax5-390.png")
        let r2ProjOCR = try ocrText(r2ProjImg)
        XCTAssertTrue(r2ProjOCR.contains("LIVE"), r2ProjOCR)
        XCTAssertTrue(r2ProjOCR.contains("What just moved"), r2ProjOCR)
        XCTAssertTrue(r2ProjOCR.contains("Projected cut"), r2ProjOCR)
        XCTAssertTrue(r2ProjOCR.contains("Mateo Silva"), r2ProjOCR)
        XCTAssertTrue(r2ProjOCR.contains("+4.2pp"), r2ProjOCR)
        XCTAssertTrue(r2ProjOCR.contains("T10"), r2ProjOCR)
        XCTAssertTrue(r2ProjOCR.contains("Cut"), r2ProjOCR)
        XCTAssertFalse(r2ProjOCR.contains("Play delayed"), r2ProjOCR)

        // State 2b: Round 2 live — final cut line
        let r2FinalResp = try makeRound2Response(cutStatus: "final", cutScore: 0, cutDisplay: "E")
        let r2FinalPres = GolfTournamentPresentation(response: r2FinalResp)
        let r2FinalCard = try XCTUnwrap(
            EventAtlasGolfTournament11666.buildUnifiedLiveLeaderboardCard(
                from: r2FinalPres,
                atlasData: .init(),
                resolvedState: .inPlay
            )
        )
        let r2FinalDividerImg = try renderImage(
            GolfLiveLeaderboardCardView16771(card: r2FinalCard, liveState: .inPlay).padding(16),
            height: 1100
        )
        let r2FinalOCR = try ocrText(r2FinalDividerImg)
        XCTAssertTrue(r2FinalOCR.contains("Cut line"), r2FinalOCR)
        XCTAssertTrue(r2FinalOCR.contains("Final"), r2FinalOCR)

        // State 3: Delayed with nil win prob on golfer 1 and 0.0 on golfer 2 -> MUST STAY DELAYED
        let delayedResp = try makeDelayedNilWinResponse()
        let delayedPres = GolfTournamentPresentation(response: delayedResp)
        XCTAssertEqual(delayedPres.resolvedLiveState(now: fixedNow), .delayed)
        XCTAssertNil(delayedResp.golfers[0].rawWinProbability)
        XCTAssertEqual(delayedResp.golfers[1].rawWinProbability, 0.0)
        let delayedPhase = EventAtlasGolfTournament11666.resolvePhase(
            scheduleStatus: delayedPres.scheduleStatus,
            commenceTime: delayedPres.commenceTime,
            winnerMarket: nil,
            field: delayedPres.field,
            now: fixedNow,
            liveState: delayedPres.liveState
        )
        XCTAssertEqual(delayedPhase, .recorded)
        let delayedSection = EventAtlasGolfTournamentSection11666(presentation: delayedPres, atlasData: .init(), now: fixedNow)
            .padding(.horizontal, 16).padding(.vertical, 12)
        let delayedImg = try renderImage(delayedSection, height: 1500)
        try saveIfRequested(delayedImg, filename: "golf-16771-state3-delayed-nil-win-390.png")
        let delayedOCR = try ocrText(delayedImg)
        XCTAssertTrue(delayedOCR.contains("Play delayed"), delayedOCR)
        XCTAssertTrue(delayedOCR.contains("lightning"), delayedOCR)
        XCTAssertTrue(delayedOCR.contains("DELAYED"), delayedOCR)
        XCTAssertFalse(delayedOCR.contains("0.0%"), "Missing nil win probability must NEVER render as 0.0%: \(delayedOCR)")
        XCTAssertFalse(delayedOCR.contains("FINAL"), "Delayed tournament with nil win prob must NEVER show FINAL: \(delayedOCR)")

        // State 4: Settled — stale delay & movers ignored
        let settledResp = try makeSettledResponseWithStaleDelayMetadata()
        let settledPres = GolfTournamentPresentation(response: settledResp)
        XCTAssertEqual(settledPres.resolvedLiveState(now: fixedNow), .settled)
        let settledSection = EventAtlasGolfTournamentSection11666(presentation: settledPres, atlasData: .init(), now: fixedNow)
            .padding(.horizontal, 16).padding(.vertical, 12)
        let settledImg = try renderImage(settledSection, height: 1400)
        try saveIfRequested(settledImg, filename: "golf-16771-state4-settled-390.png")
        let settledOCR = try ocrText(settledImg)
        XCTAssertTrue(settledOCR.contains("FINAL"), settledOCR)
        XCTAssertTrue(settledOCR.contains("Won"), settledOCR)
        XCTAssertFalse(settledOCR.contains("Play delayed"), "Stale delay must be suppressed on settled tournament: \(settledOCR)")
        XCTAssertFalse(settledOCR.contains("What just moved"), "1h movers must be suppressed on settled tournament: \(settledOCR)")
        XCTAssertFalse(settledOCR.contains("LIVE"), settledOCR)
    }

    func testNoHorizontalOverflowAt320And390DefaultAndAX5() throws {
        let resp = try makeRound2Response(cutStatus: "projected", cutScore: -1, cutDisplay: "-1")
        let pres = GolfTournamentPresentation(response: resp)
        let card = try XCTUnwrap(
            EventAtlasGolfTournament11666.buildUnifiedLiveLeaderboardCard(
                from: pres,
                atlasData: .init(),
                resolvedState: .inPlay
            )
        )
        let view = VStack(alignment: .leading, spacing: 12) {
            GolfRainDelayBannerView16771(currentRound: 2, delayReason: "Play suspended due to lightning.")
            GolfWhatJustMovedStrip16771(movers: pres.movers1h)
            GolfLiveLeaderboardCardView16771(card: card, liveState: .inPlay)
        }
        .padding(.horizontal, 16)

        for width in [CGFloat(320), CGFloat(390)] {
            for size in [DynamicTypeSize.large, .accessibility5] {
                let host = hostForMeasurement(
                    view.frame(width: width, alignment: .topLeading),
                    at: size
                )
                let measured = host.sizeThatFits(in: CGSize(width: width, height: 4000))
                XCTAssertLessThanOrEqual(
                    measured.width,
                    width + 0.5,
                    "Overflow at width=\(width), size=\(size): measured=\(measured.width)"
                )
                XCTAssertGreaterThan(measured.height, 250)
            }
        }
    }

    func testHoldStillWithDetailLiveLeaderboardAndSlowAtlas() async throws {
        let resp = try makeRound2Response(cutStatus: "projected", cutScore: -1, cutDisplay: "-1")
        let suiteName = "golf-16771-holdstill-\(UUID().uuidString)"
        let defaults = UserDefaults(suiteName: suiteName)!
        let pinManager = PinManager(defaults: defaults, allowLegacyGuestPins: false)
        let followManager = FollowManager295A(defaults: defaults)
        let alertsPrompt = GameAlertsPromptController295A(defaults: defaults, requestPermissionHandler: {})
        defer { UserDefaults.standard.removePersistentDomain(forName: suiteName) }

        let view = NavigationStack {
            GolfTournamentView(
                slug: "pinehurst-valley-invitational",
                displayName: "Pinehurst Valley Invitational",
                tournamentFetchForTest: { _ in resp },
                atlasDataFetchForTest: { _, _ in
                    try? await Task.sleep(for: .milliseconds(160))
                    return EventAtlasGolfTournament11666.TournamentAtlasData()
                }
            )
        }
        .frame(width: 390, height: 1500)
        .environmentObject(pinManager)
        .environment(\.followManager295A, followManager)
        .environment(\.gameAlertsPrompt295A, alertsPrompt)

        let host = hostForMeasurement(view, at: .large)
        let frame = CGRect(x: 0, y: 0, width: 390, height: 1500)
        host.view.frame = frame
        let scene = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first
        let window = scene.map { UIWindow(windowScene: $0) } ?? UIWindow(frame: frame)
        window.frame = frame
        window.rootViewController = host
        window.isHidden = false
        window.makeKeyAndVisible()
        defer {
            window.isHidden = true
            window.rootViewController = nil
        }

        try? await Task.sleep(for: .milliseconds(450))
        func measureTopY(needle: String) throws -> CGFloat {
            host.view.setNeedsLayout()
            host.view.layoutIfNeeded()
            let fmt = UIGraphicsImageRendererFormat()
            fmt.scale = 2.0
            fmt.opaque = true
            let img = UIGraphicsImageRenderer(size: frame.size, format: fmt).image { _ in
                _ = host.view.drawHierarchy(in: frame, afterScreenUpdates: true)
            }
            let req = VNRecognizeTextRequest()
            req.recognitionLevel = .accurate
            req.recognitionLanguages = ["en-US"]
            req.usesLanguageCorrection = false
            try VNImageRequestHandler(cgImage: XCTUnwrap(img.cgImage), options: [:]).perform([req])
            let ys = (req.results ?? []).compactMap { obs -> CGFloat? in
                guard let s = obs.topCandidates(1).first?.string,
                      s.localizedCaseInsensitiveContains(needle) else { return nil }
                return (1.0 - (obs.boundingBox.origin.y + obs.boundingBox.size.height)) * frame.height
            }
            return try XCTUnwrap(ys.min(), "Needle '\(needle)' not found")
        }

        let y0 = try measureTopY(needle: "Leaderboard")
        try? await Task.sleep(for: .milliseconds(1000))
        let y1 = try measureTopY(needle: "Leaderboard")
        XCTAssertLessThanOrEqual(abs(y1 - y0), 1.0, "Leaderboard shifted \(y0) -> \(y1)")
    }

    // MARK: - 5. Golf & Sports Auto-Surfacing

    func testGolfAndSportsSurfacingIncludesInPlayAndDelayedExcludesPreAndSettled() async throws {
        let inPlayDict: [String: Any] = [
            "type": "tournament", "score": 90,
            "data": [
                "key": "pinehurst", "name": "Pinehurst Valley Invitational",
                "slug": "pinehurst-valley-invitational", "tour": "pga", "tour_label": "PGA Tour",
                "schedule_status": "in_progress", "live_state": "in_play", "current_round": 2,
                "cut_line": ["cut_line_score": -1, "cut_line_display": "-1", "cut_line_status": "projected"],
                "golfers": [
                    ["name": "Callum Reed", "probability": 0.244, "rank": 1],
                    ["name": "Devon Brooks", "probability": 0.132, "rank": 2],
                    ["name": "Tariq Al-Mansoor", "probability": 0.095, "rank": 3],
                ],
            ],
        ]
        let delayedDict: [String: Any] = [
            "type": "tournament", "score": 88,
            "data": [
                "key": "cypress", "name": "Cypress Cove Classic",
                "slug": "cypress-cove-classic", "tour": "pga", "tour_label": "PGA Tour",
                "schedule_status": "in_progress", "live_state": "delayed", "current_round": 3,
                "play_status": "rain_delay", "delay_reason": "Heavy rain on coastal holes.",
                "golfers": [["name": "Henrik Lind", "probability": 0.21, "rank": 1]],
            ],
        ]
        let preDict: [String: Any] = [
            "type": "tournament", "score": 70,
            "data": [
                "key": "desert", "name": "Desert Links Open",
                "slug": "desert-links-open", "tour": "pga",
                "schedule_status": "upcoming", "live_state": "pre_tournament",
                "golfers": [["name": "Mateo Silva", "probability": 0.15, "rank": 1]],
            ],
        ]
        let settledDict: [String: Any] = [
            "type": "tournament", "score": 95,
            "data": [
                "key": "harbor", "name": "Harbor Town Cup",
                "slug": "harbor-town-cup", "tour": "pga",
                "schedule_status": "completed", "live_state": "settled", "marquee_whathit": true,
                "golfers": [["name": "Owen Gallagher", "probability": 1.0, "rank": 1]],
            ],
        ]
        let inPlay = try decodeJSON(FeedItem.self, from: inPlayDict)
        let delayed = try decodeJSON(FeedItem.self, from: delayedDict)
        let pre = try decodeJSON(FeedItem.self, from: preDict)
        let settled = try decodeJSON(FeedItem.self, from: settledDict)

        XCTAssertTrue(inPlay.tournament?.isLiveOrDelayedSurfacing == true)
        XCTAssertTrue(delayed.tournament?.isLiveOrDelayedSurfacing == true)
        XCTAssertFalse(pre.tournament?.isLiveOrDelayedSurfacing == true)
        XCTAssertFalse(settled.tournament?.isLiveOrDelayedSurfacing == true)

        let feedData = try JSONSerialization.data(withJSONObject: [
            "items": [inPlayDict, delayedDict, preDict, settledDict],
            "total": 4,
            "limit": 50,
            "offset": 0,
            "has_more": false,
        ])
        // Drive FeedViewModel directly to prove auto-surfacing across Sports chips.
        let vm = FeedViewModel(
            client: FakeSportsFeed16771(feedJSON: feedData),
            telemetry: nil,
            autoRefreshEnabled: false
        )
        await vm.startLoad()
        XCTAssertEqual(vm.filteredLiveGolfTournaments(for: "all").compactMap { $0.tournament?.key }, ["pinehurst", "cypress"])
        XCTAssertEqual(vm.filteredLiveGolfTournaments(for: "golf").compactMap { $0.tournament?.key }, ["pinehurst", "cypress"])
        XCTAssertTrue(vm.filteredLiveGolfTournaments(for: "basketball").isEmpty)
        XCTAssertTrue(vm.showsCards(for: "golf"))

        // Render Sports live golf card at 390px
        let cardData = try XCTUnwrap(inPlay.tournament)
        let cardView = SportsLiveGolfTournamentCard16771(tournament: cardData)
            .padding(14)
            .background(Color.cardBackground, in: RoundedRectangle(cornerRadius: 14))
            .padding(16)
        let img = try renderImage(cardView, height: 600)
        try saveIfRequested(img, filename: "golf-16771-sports-live-card-390.png")
        let ocr = try ocrText(img)
        XCTAssertTrue(ocr.contains("LIVE"), ocr)
        XCTAssertTrue(ocr.contains("Pinehurst Valley Invitational"), ocr)
        XCTAssertTrue(ocr.contains("Callum Reed"), ocr)
    }

    func testUnreportedPositionStaysDashInDetailFallbackAndMatchingLeaderboard() async throws {
        // Checker #16785#issuecomment-8109956203: an in-play favorite with no reported position
        // must show "—" (never a fabricated duplicate "1") on both detail-only fallback and
        // matching-leaderboard paths, at default and AX5 text sizes.
        let detailDict: [String: Any] = [
            "tournament": [
                "name": "Pinehurst Valley Invitational",
                "slug": "pinehurst-valley-invitational",
                "key": "pinehurst",
                "tour": "pga",
                "tour_label": "PGA Tour",
                "schedule_status": "in_progress",
                "live_state": "in_play",
                "current_round": 2,
            ],
            "golfers": [
                [
                    "name": "Callum Reed",
                    "rank": 1,
                    "probability": 0.65,
                    "position": NSNull(),
                ],
                [
                    "name": "Devon Brooks",
                    "rank": 2,
                    "probability": 0.35,
                    "position": "1",
                    "total_score": -8,
                    "total_score_display": "-8",
                ],
            ],
            "markets": [],
            "round_top_groups": [],
        ]
        let response = try decodeJSON(GolfTournamentDetailResponse.self, from: detailDict)
        let presentation = GolfTournamentPresentation(response: response)

        // Path A: detail-only fallback (no separate /leaderboard response)
        let detailCard = try XCTUnwrap(
            EventAtlasGolfTournament11666.buildUnifiedLiveLeaderboardCard(
                from: presentation,
                atlasData: .init(),
                resolvedState: .inPlay
            )
        )
        let callumA = try XCTUnwrap(detailCard.rows.first { $0.golferName == "Callum Reed" })
        let devonA = try XCTUnwrap(detailCard.rows.first { $0.golferName == "Devon Brooks" })
        XCTAssertEqual(callumA.position, "—", "Unreported position in detail-only fallback must stay dash")
        XCTAssertEqual(devonA.position, "1")
        XCTAssertEqual(detailCard.rows.filter { $0.position == "1" }.count, 1)

        // Path B: matching /leaderboard response carrying the same missing position
        let lbResp = try decodeJSON(GolfLeaderboardResponse.self, from: [
            "status": "live",
            "live_state": "in_play",
            "event_name": "Pinehurst Valley Invitational",
            "current_round": 2,
            "players": [
                [
                    "position": NSNull(),
                    "name": "Callum Reed",
                    "score": "",
                    "today": "",
                    "thru": "",
                    "hole": "",
                    "win_prob": 65.0,
                ],
                [
                    "position": "1",
                    "name": "Devon Brooks",
                    "score": "-8",
                    "total_score_raw": -8,
                    "today": "-4",
                    "today_raw": -4,
                    "thru": "12",
                    "hole": "13",
                    "win_prob": 35.0,
                ],
            ],
        ])
        let lbCard = try XCTUnwrap(
            EventAtlasGolfTournament11666.buildLiveLeaderboardCard(
                for: response.tournament,
                from: lbResp
            )
        )
        let mergedCard = try XCTUnwrap(
            EventAtlasGolfTournament11666.buildUnifiedLiveLeaderboardCard(
                from: presentation,
                atlasData: .init(liveLeaderboard: lbCard),
                resolvedState: .inPlay
            )
        )
        let callumB = try XCTUnwrap(mergedCard.rows.first { $0.golferName == "Callum Reed" })
        let devonB = try XCTUnwrap(mergedCard.rows.first { $0.golferName == "Devon Brooks" })
        XCTAssertEqual(callumB.position, "—", "Unreported position in matching leaderboard must stay dash")
        XCTAssertEqual(devonB.position, "1")
        XCTAssertEqual(mergedCard.rows.filter { $0.position == "1" }.count, 1)

        // Render both paths cleanly at 390pt default and AX5 with zero horizontal overflow.
        for card in [detailCard, mergedCard] {
            for size in [DynamicTypeSize.large, .accessibility5] {
                let view = GolfLiveLeaderboardCardView16771(card: card, liveState: .inPlay)
                    .padding(.horizontal, 16)
                let host = hostForMeasurement(view.frame(width: 390, alignment: .topLeading), at: size)
                let measured = host.sizeThatFits(in: CGSize(width: 390, height: 2400))
                XCTAssertLessThanOrEqual(measured.width, 390.5)
                XCTAssertGreaterThan(measured.height, 120)
            }
        }
    }

    func testTopLevelWinProbAlwaysConvertsPercentagePointsWithoutBranchingAtOne() throws {
        // golf.py sends top-level win_prob in percentage points (0..100), including sub-1% values like 0.2.
        let detailDict: [String: Any] = [
            "tournament": [
                "key": "pinehurst",
                "name": "Pinehurst Valley Invitational",
                "slug": "pinehurst-valley-invitational",
                "tour": "pga",
                "tour_label": "PGA Tour",
                "schedule_status": "in_progress",
                "live_state": "in_play",
                "current_round": 2,
                "start_date": "2027-01-08",
                "end_date": "2027-01-11",
            ],
            "golfers": [
                ["name": "Rowan Pike", "rank": 1, "probability": 0.0],
                ["name": "Callum Reed", "rank": 2, "probability": 0.002],
                ["name": "Devon Brooks", "rank": 3, "probability": 0.01],
                ["name": "Henrik Lind", "rank": 4, "probability": 0.011],
                ["name": "Mateo Silva", "rank": 5, "probability": 0.224],
                ["name": "Tariq Al-Mansoor", "rank": 6, "probability": 0.004],
            ],
            "markets": [],
            "round_top_groups": [],
        ]
        let detail = try decodeJSON(GolfTournamentDetailResponse.self, from: detailDict)
        let presentation = GolfTournamentPresentation(response: detail)

        let lbResp = try decodeJSON(GolfLeaderboardResponse.self, from: [
            "status": "live",
            "live_state": "in_play",
            "event_name": "Pinehurst Valley Invitational",
            "current_round": 2,
            "players": [
                ["position": "T60", "name": "Rowan Pike", "score": "E", "total_score_raw": 0, "today": "+1", "today_raw": 1, "thru": "10", "hole": "11", "win_prob": 0.0],
                ["position": "T45", "name": "Callum Reed", "score": "-2", "total_score_raw": -2, "today": "-1", "today_raw": -1, "thru": "10", "hole": "11", "win_prob": 0.2],
                ["position": "T28", "name": "Devon Brooks", "score": "-4", "total_score_raw": -4, "today": "-2", "today_raw": -2, "thru": "10", "hole": "11", "win_prob": 1.0],
                ["position": "T22", "name": "Henrik Lind", "score": "-5", "total_score_raw": -5, "today": "-2", "today_raw": -2, "thru": "10", "hole": "11", "win_prob": 1.1],
                ["position": "1", "name": "Mateo Silva", "score": "-9", "total_score_raw": -9, "today": "-4", "today_raw": -4, "thru": "10", "hole": "11", "win_prob": 22.4],
                // Nested finish_probabilities stays a 0..1 fraction even when top-level win_prob is absent.
                ["position": "T35", "name": "Tariq Al-Mansoor", "score": "-3", "total_score_raw": -3, "today": "-1", "today_raw": -1, "thru": "10", "hole": "11", "finish_probabilities": ["win": 0.004]],
            ],
        ])

        let lbCard = try XCTUnwrap(
            EventAtlasGolfTournament11666.buildLiveLeaderboardCard(
                for: detail.tournament,
                from: lbResp
            )
        )
        let unified = try XCTUnwrap(
            EventAtlasGolfTournament11666.buildUnifiedLiveLeaderboardCard(
                from: presentation,
                atlasData: .init(liveLeaderboard: lbCard),
                resolvedState: .inPlay
            )
        )

        let expected: [(String, Double, String)] = [
            ("Rowan Pike", 0.0, "0%"),
            ("Callum Reed", 0.002, "<1%"),
            ("Devon Brooks", 0.01, "1%"),
            ("Henrik Lind", 0.011, "1%"),
            ("Mateo Silva", 0.224, "22%"),
            ("Tariq Al-Mansoor", 0.004, "<1%"),
        ]
        for (name, fraction, formatted) in expected {
            let lbRow = try XCTUnwrap(lbCard.rows.first { $0.golferName == name }, "Missing \(name) in lbCard")
            let mergedRow = try XCTUnwrap(unified.rows.first { $0.golferName == name }, "Missing \(name) in unified")
            XCTAssertEqual(try XCTUnwrap(lbRow.winProbability), fraction, accuracy: 0.00001, "\(name) lb fraction")
            XCTAssertEqual(try XCTUnwrap(mergedRow.winProbability), fraction, accuracy: 0.00001, "\(name) merged fraction")
            XCTAssertEqual(GolfLiveSurfacing16771.formatFinishProbability(mergedRow.winProbability), formatted, "\(name) formatted")
        }
    }

    func testProjectedCutPreservesActivePositionWhileConfirmedCutShowsCutAcrossBothLayouts() throws {
        let projectedCut = GolfCutLineData(
            cutLineScore: 0,
            cutLineDisplay: "E",
            cutLineStatus: "projected",
            playersMakingCut: 68,
            playersMissedCut: 44
        )
        let finalCut = GolfCutLineData(
            cutLineScore: 0,
            cutLineDisplay: "E",
            cutLineStatus: "final",
            playersMakingCut: 68,
            playersMissedCut: 44
        )

        let activeAtEven = EventAtlasGolfTournament11666.LiveLeaderboardRow(
            golferName: "Callum Reed",
            position: "T60",
            parDisplay: "E",
            totalScoreRaw: 0,
            todayDisplay: "-1",
            thruDisplay: "11",
            isCut: false,
            winProbability: 0.01
        )
        let activeBelowProjectedCut = EventAtlasGolfTournament11666.LiveLeaderboardRow(
            golferName: "Devon Brooks",
            position: "T71",
            parDisplay: "+1",
            totalScoreRaw: 1,
            todayDisplay: "+1",
            thruDisplay: "7",
            isCut: true,
            winProbability: 0.002
        )
        let explicitCutRow = EventAtlasGolfTournament11666.LiveLeaderboardRow(
            golferName: "Henrik Lind",
            position: "CUT",
            parDisplay: "+5",
            totalScoreRaw: 5,
            todayDisplay: "+3",
            thruDisplay: "F",
            isCut: true,
            winProbability: 0.0
        )

        // Projected cut: T71 still playing through 7 holes keeps T71; explicit CUT stays CUT.
        XCTAssertFalse(GolfLiveLeaderboardCardView16771.isConfirmedCut(row: activeAtEven, cutLine: projectedCut))
        XCTAssertEqual(GolfLiveLeaderboardCardView16771.displayPosition(for: activeAtEven, cutLine: projectedCut), "T60")

        XCTAssertFalse(GolfLiveLeaderboardCardView16771.isConfirmedCut(row: activeBelowProjectedCut, cutLine: projectedCut))
        XCTAssertEqual(GolfLiveLeaderboardCardView16771.displayPosition(for: activeBelowProjectedCut, cutLine: projectedCut), "T71")

        XCTAssertTrue(GolfLiveLeaderboardCardView16771.isConfirmedCut(row: explicitCutRow, cutLine: projectedCut))
        XCTAssertEqual(GolfLiveLeaderboardCardView16771.displayPosition(for: explicitCutRow, cutLine: projectedCut), "CUT")

        // Confirmed final cut: isCut == true becomes CUT.
        XCTAssertTrue(GolfLiveLeaderboardCardView16771.isConfirmedCut(row: activeBelowProjectedCut, cutLine: finalCut))
        XCTAssertEqual(GolfLiveLeaderboardCardView16771.displayPosition(for: activeBelowProjectedCut, cutLine: finalCut), "CUT")

        // Render both compactRow (.large) and axRow (.accessibility5) for projected vs confirmed cut.
        let projectedCard = EventAtlasGolfTournament11666.LiveLeaderboardCard(
            eventName: "Pinehurst Valley Invitational",
            currentRound: 2,
            rows: [activeAtEven, activeBelowProjectedCut],
            liveState: .inPlay,
            cutLine: projectedCut
        )
        let finalCard = EventAtlasGolfTournament11666.LiveLeaderboardCard(
            eventName: "Pinehurst Valley Invitational",
            currentRound: 3,
            rows: [activeAtEven, explicitCutRow],
            liveState: .inPlay,
            cutLine: finalCut
        )

        for (size, height) in [(DynamicTypeSize.large, CGFloat(560)), (.accessibility5, CGFloat(1400))] {
            let projView = GolfLiveLeaderboardCardView16771(card: projectedCard, liveState: .inPlay)
                .padding(.horizontal, 16)
            let projOCR = try ocrText(try renderImage(projView, height: height, dynamicTypeSize: size))
            XCTAssertTrue(projOCR.contains("T60"), "Projected cut [\(size)] missing T60: \(projOCR)")
            XCTAssertTrue(projOCR.contains("T71"), "Projected cut [\(size)] replaced active T71 with CUT: \(projOCR)")
            XCTAssertTrue(projOCR.contains("Projected cut"), "Projected cut [\(size)] missing divider: \(projOCR)")

            let finalView = GolfLiveLeaderboardCardView16771(card: finalCard, liveState: .inPlay)
                .padding(.horizontal, 16)
            let finalOCR = try ocrText(try renderImage(finalView, height: height, dynamicTypeSize: size))
            XCTAssertTrue(finalOCR.contains("T60"), "Final cut [\(size)] missing T60: \(finalOCR)")
            XCTAssertTrue(finalOCR.contains("CUT"), "Final cut [\(size)] missing confirmed CUT: \(finalOCR)")
        }
    }

    func testGolfCategoryViewShowsLiveHeroWithoutCurrentEvent() throws {
        let resp = try makeRound2Response(cutStatus: "projected", cutScore: -1, cutDisplay: "-1")
        let view = NavigationStack {
            GolfCategoryView(
                preloadedTourSectionsForTest: [],
                preloadedLiveTournamentForTest: resp.tournament,
                preloadedCurrentEventForTest: nil
            )
        }
        let img = try renderImage(view, height: 900)
        let ocr = try ocrText(img)
        XCTAssertTrue(ocr.contains("LIVE"), ocr)
        XCTAssertTrue(ocr.contains("Pinehurst Valley Invitational"), ocr)
        XCTAssertTrue(ocr.contains("Proj. cut"), ocr)
    }

    func testLiveLeaderboardSortPreservesOfficialPlaceWithMissingTotalAndSortsConfirmedExitsBelowActive() throws {
        func makeRow(
            name: String,
            position: String,
            total: Int?,
            isCut: Bool? = nil,
            winProb: Double?
        ) -> EventAtlasGolfTournament11666.LiveLeaderboardRow {
            EventAtlasGolfTournament11666.LiveLeaderboardRow(
                golferName: name,
                position: position,
                parDisplay: total.map { $0 == 0 ? "E" : ($0 > 0 ? "+\($0)" : "\($0)") } ?? "—",
                totalScoreRaw: total,
                todayDisplay: "-1",
                thruDisplay: "10",
                isCut: isCut,
                winProbability: winProb
            )
        }

        let baseResp = try makeRound2Response(cutStatus: "final", cutScore: 0, cutDisplay: "E")
        let basePresentation = GolfTournamentPresentation(response: baseResp)

        func sortLive(
            round: Int,
            cutStatus: String?,
            rows: [EventAtlasGolfTournament11666.LiveLeaderboardRow]
        ) -> [String] {
            let cutLine: GolfCutLineData? = cutStatus.map {
                GolfCutLineData(cutLineScore: 0, cutLineDisplay: "E", cutLineStatus: $0)
            }
            let lb = EventAtlasGolfTournament11666.LiveLeaderboardCard(
                eventName: "Pinehurst Valley Invitational",
                currentRound: round,
                rows: rows,
                liveState: .inPlay,
                cutLine: cutLine
            )
            let atlasData = EventAtlasGolfTournament11666.TournamentAtlasData(
                liveLeaderboard: lb
            )
            let built = EventAtlasGolfTournament11666.buildUnifiedLiveLeaderboardCard(
                from: basePresentation,
                atlasData: atlasData,
                resolvedState: .inPlay
            )
            return built?.rows.map(\.golferName) ?? []
        }

        // Partial Case 1 (4 runs): rounds 3 & 4 × both input orders — reported leader missing total
        // must remain ahead of runner-up with higher win probability.
        let leaderMissingTotal = makeRow(name: "Callum Reed", position: "1", total: nil, isCut: false, winProb: 0.28)
        let runnerUpFavored = makeRow(name: "Devon Brooks", position: "2", total: -8, isCut: false, winProb: 0.48)
        for round in [3, 4] {
            XCTAssertEqual(
                sortLive(round: round, cutStatus: "final", rows: [leaderMissingTotal, runnerUpFavored]),
                ["Callum Reed", "Devon Brooks"],
                "Round \(round) forward order let runner-up pass reported leader missing total"
            )
            XCTAssertEqual(
                sortLive(round: round, cutStatus: "final", rows: [runnerUpFavored, leaderMissingTotal]),
                ["Callum Reed", "Devon Brooks"],
                "Round \(round) reversed order let runner-up pass reported leader missing total"
            )
        }

        // Partial Case 2 (4 runs): rounds 3 & 4 × both input orders — explicit CUT with retained
        // total and no separate isCut flag must sort below active players.
        let activeTrailing = makeRow(name: "Nolan Price", position: "T45", total: 1, isCut: nil, winProb: 0.01)
        let explicitCutNoFlag = makeRow(name: "Henrik Lind", position: "CUT", total: -2, isCut: nil, winProb: 0.0)
        for round in [3, 4] {
            XCTAssertEqual(
                sortLive(round: round, cutStatus: "final", rows: [explicitCutNoFlag, activeTrailing]),
                ["Nolan Price", "Henrik Lind"],
                "Round \(round) forward order placed explicit CUT above active player"
            )
            XCTAssertEqual(
                sortLive(round: round, cutStatus: "final", rows: [activeTrailing, explicitCutNoFlag]),
                ["Nolan Price", "Henrik Lind"],
                "Round \(round) reversed order placed explicit CUT above active player"
            )
        }

        // Additional explicit exit codes (MC, WD, DQ) also sort below active players.
        for exitPos in ["MC", "WD", "DQ"] {
            let exited = makeRow(name: "Owen Park", position: exitPos, total: -5, isCut: nil, winProb: 0.0)
            XCTAssertEqual(
                sortLive(round: 3, cutStatus: "final", rows: [exited, activeTrailing]),
                ["Nolan Price", "Owen Park"],
                "Explicit \(exitPos) must sort below active player"
            )
        }

        // Projected cut control (Round 2): T71 below projected cut stays active above explicit CUT.
        let t60Active = makeRow(name: "Mara Ellis", position: "T60", total: 0, isCut: false, winProb: 0.01)
        let t71ProjectedCut = makeRow(name: "Jonas Meyer", position: "T71", total: 2, isCut: true, winProb: 0.002)
        let explicitCutR2 = makeRow(name: "Soren Hale", position: "CUT", total: -1, isCut: nil, winProb: 0.0)
        XCTAssertEqual(
            sortLive(round: 2, cutStatus: "projected", rows: [explicitCutR2, t71ProjectedCut, t60Active]),
            ["Mara Ellis", "Jonas Meyer", "Soren Hale"]
        )
        XCTAssertEqual(
            sortLive(round: 2, cutStatus: "projected", rows: [t60Active, explicitCutR2, t71ProjectedCut]),
            ["Mara Ellis", "Jonas Meyer", "Soren Hale"]
        )

        // Complete controls (rounds 3 & 4 × both input orders): official order + tiebreak + confirmed CUT.
        let complete1 = makeRow(name: "Callum Reed", position: "1", total: -12, isCut: false, winProb: 0.55)
        let complete2 = makeRow(name: "Devon Brooks", position: "2", total: -10, isCut: false, winProb: 0.25)
        let complete3a = makeRow(name: "Theo Grant", position: "T3", total: -8, isCut: false, winProb: 0.12)
        let complete3b = makeRow(name: "Aria Patel", position: "T3", total: -8, isCut: false, winProb: 0.06)
        let completeCut = makeRow(name: "Henrik Lind", position: "CUT", total: 4, isCut: true, winProb: 0.0)
        let expectedComplete = ["Callum Reed", "Devon Brooks", "Theo Grant", "Aria Patel", "Henrik Lind"]
        for round in [3, 4] {
            XCTAssertEqual(
                sortLive(round: round, cutStatus: "final", rows: [complete1, complete2, complete3a, complete3b, completeCut]),
                expectedComplete
            )
            XCTAssertEqual(
                sortLive(round: round, cutStatus: "final", rows: [completeCut, complete3b, complete3a, complete2, complete1]),
                expectedComplete
            )
        }
    }
}

private struct FakeSportsFeed16771: SportsFeedProviding {
    let feedJSON: Data

    nonisolated func fetchSportsFeed() async throws -> FeedResponse {
        let dec = JSONDecoder()
        dec.keyDecodingStrategy = .convertFromSnakeCase
        return try dec.decode(FeedResponse.self, from: feedJSON)
    }

    nonisolated func fetchSportsEventBackfill(limit: Int) async throws -> FeedResponse {
        let dec = JSONDecoder()
        dec.keyDecodingStrategy = .convertFromSnakeCase
        return try dec.decode(FeedResponse.self, from: Data("{\"items\":[],\"total\":0,\"limit\":\(limit),\"offset\":0,\"has_more\":false}".utf8))
    }

    nonisolated func fetchSportsGroupedFeed(limit: Int) async throws -> GroupedFeedResponse {
        let dec = JSONDecoder()
        dec.keyDecodingStrategy = .convertFromSnakeCase
        return try dec.decode(GroupedFeedResponse.self, from: Data("{\"feed\":[],\"total\":0,\"limit\":\(limit),\"offset\":0,\"has_more\":false}".utf8))
    }
}
#endif
