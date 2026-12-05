import SwiftUI
import UIKit
import Vision
import XCTest
@testable import Bain_Luck

@MainActor
final class DailyGameGroupBoard12619Tests: XCTestCase {

    func testDecodesBackendGroupBoardPayload() throws {
        let json = """
        {
          "day": "2026-12-04",
          "edition_code": "4M",
          "group_code": "crew8f2a99",
          "entries": [
            {
              "entry_id": 41,
              "nickname": "Sam",
              "answers": [0, 1, 64],
              "step_times": [12, 18, 25],
              "points": 165,
              "step_points": [50, 60, 55],
              "step_labels": ["Easy", "Medium", "Hard"],
              "total_time_seconds": 55
            },
            {
              "entry_id": 42,
              "nickname": "Alex",
              "answers": [1, 1, 60],
              "step_times": [15, 20, 29],
              "points": 150,
              "step_points": [40, 60, 50],
              "step_labels": ["Easy", "Medium", "Hard"],
              "total_time_seconds": 64
            }
          ]
        }
        """
        let decoded = try JSONDecoder().decode(DailyGameGroupBoardResponse12619.self, from: Data(json.utf8))
        XCTAssertEqual(decoded.day, "2026-12-04")
        XCTAssertEqual(decoded.editionCode, "4M")
        XCTAssertEqual(decoded.groupCode, "crew8f2a99")
        XCTAssertEqual(decoded.entries.count, 2)
        XCTAssertEqual(decoded.entries[0].entryId, 41)
        XCTAssertEqual(decoded.entries[0].points, 165)
        XCTAssertEqual(decoded.entries[0].totalTimeSeconds, 55)
    }

    func testGroupCodeValidationGenerationRankingAndDayWinnerLogic() {
        XCTAssertTrue(DailyGameGroupBoardLogic12619.isValidGroupCode("crew8f2a99"))
        XCTAssertFalse(DailyGameGroupBoardLogic12619.isValidGroupCode("short"))
        XCTAssertFalse(DailyGameGroupBoardLogic12619.isValidGroupCode("Crew-Bad"))
        let generated = DailyGameGroupBoardLogic12619.generateGroupCode()
        XCTAssertEqual(generated.count, 10)
        XCTAssertTrue(DailyGameGroupBoardLogic12619.isValidGroupCode(generated))

        let sam = DailyGameGroupBoardEntry12619(entryId: 1, nickname: "Sam", points: 165, totalTimeSeconds: 50)
        let mayaTie = DailyGameGroupBoardEntry12619(entryId: 2, nickname: "Maya", points: 165, totalTimeSeconds: 50)
        let alex = DailyGameGroupBoardEntry12619(entryId: 3, nickname: "Alex", points: 140, totalTimeSeconds: 60)

        let ranked = DailyGameGroupBoardLogic12619.rankedRows(from: [alex, sam, mayaTie])
        XCTAssertEqual(ranked.map(\.entry.nickname), ["Maya", "Sam", "Alex"])
        XCTAssertEqual(ranked.map(\.rank), [1, 1, 3])
        XCTAssertEqual(ranked.map(\.isLeader), [true, true, false])

        // Solo entry does not earn a day winner crown (640: A).
        XCTAssertFalse(DailyGameGroupBoardLogic12619.isCurrentPlayerDayWinner(entries: [sam], playerNickname: "Sam"))
        // 2+ players: leader wins, runner-up does not.
        XCTAssertTrue(DailyGameGroupBoardLogic12619.isCurrentPlayerDayWinner(entries: [sam, alex], playerNickname: "sam"))
        XCTAssertFalse(DailyGameGroupBoardLogic12619.isCurrentPlayerDayWinner(entries: [sam, alex], playerNickname: "Alex"))
    }

    func testViewModelHandlesLoadFailureSubmitAndDuplicateConflictHonesty() async {
        struct Boom: Error {}

        let failVM = DailyGameGroupBoardViewModel12619(
            loader: { _, _ in throw Boom() }
        )
        await failVM.load(groupCode: "crew8f2a99")
        guard case .failed(let message) = failVM.state else {
            return XCTFail("Expected .failed state on transport error, never empty")
        }
        XCTAssertEqual(message, "Could not load this group's board right now.")

        let expectedBoard = DailyGameGroupBoardResponse12619(
            day: "2026-12-04",
            editionCode: "4M",
            groupCode: "crew8f2a99",
            entries: [
                DailyGameGroupBoardEntry12619(entryId: 10, nickname: "Sam", points: 170, totalTimeSeconds: 45),
                DailyGameGroupBoardEntry12619(entryId: 11, nickname: "Alex", points: 150, totalTimeSeconds: 60),
            ]
        )
        let okVM = DailyGameGroupBoardViewModel12619(
            loader: { _, _ in expectedBoard },
            submitter: { _, _ in
                throw APIError.httpError(
                    statusCode: 409,
                    body: #"{"detail":"That nickname already finished in this group today."}"#
                )
            }
        )
        await okVM.load(groupCode: "crew8f2a99")
        XCTAssertEqual(okVM.state, .loaded(expectedBoard))

        let didSubmit = await okVM.submit(
            groupCode: "crew8f2a99",
            submission: DailyGameGroupEntrySubmission12619(nickname: "Sam", answers: [0], stepTimes: [10])
        )
        XCTAssertFalse(didSubmit)
        XCTAssertEqual(okVM.submissionError, "That nickname already finished in this group today.")
    }

    func testRendersGroupStandingsAt390ptLightAndAX5() async throws {
        let board = DailyGameGroupBoardResponse12619(
            day: "2026-12-04",
            editionCode: "4M",
            groupCode: "crew8f2a99",
            entries: [
                DailyGameGroupBoardEntry12619(entryId: 1, nickname: "Sam", points: 175, totalTimeSeconds: 45),
                DailyGameGroupBoardEntry12619(entryId: 2, nickname: "Alex", points: 150, totalTimeSeconds: 60),
            ]
        )
        let vm = DailyGameGroupBoardViewModel12619(loader: { _, _ in board })
        await vm.load(groupCode: "crew8f2a99")
        let card = DailyGameGroupBoardCard12619(
            vm: vm,
            groupCode: "crew8f2a99",
            day: "2026-12-04",
            currentPlayerNickname: "Sam"
        )

        let defaultWrapped = card
            .frame(width: 358, alignment: .leading)
            .padding(16)
            .background(Color.white)
            .environment(\.colorScheme, .light)
        let defaultRenderer = rendererForMeasurement(defaultWrapped, at: .large)
        defaultRenderer.scale = 2
        let img = try XCTUnwrap(defaultRenderer.uiImage)
        let cg = try XCTUnwrap(img.cgImage)

        var lines: [String] = []
        let request = VNRecognizeTextRequest { req, _ in
            let obs = (req.results as? [VNRecognizedTextObservation]) ?? []
            lines = obs.compactMap { $0.topCandidates(1).first?.string }
        }
        request.recognitionLevel = .accurate
        try VNImageRequestHandler(cgImage: cg, options: [:]).perform([request])
        let joined = lines.joined(separator: " | ")
        XCTAssertTrue(joined.contains("Group standings"), "Missing heading: \(joined)")
        XCTAssertTrue(joined.contains("Sam (You)"), "Missing leader name: \(joined)")
        XCTAssertTrue(joined.contains("175 points"), "Missing leader points: \(joined)")
        XCTAssertFalse(joined.contains("175 pts"), "Should use 'points', not 'pts': \(joined)")
        XCTAssertTrue(joined.contains("Alex"), "Missing second player: \(joined)")

        let ax5Wrapped = card
            .frame(width: 358, alignment: .leading)
            .padding(16)
            .background(Color.white)
            .environment(\.colorScheme, .light)
        let ax5Renderer = rendererForMeasurement(ax5Wrapped, at: .accessibility5)
        ax5Renderer.scale = 2
        let ax5Img = try XCTUnwrap(ax5Renderer.uiImage)
        XCTAssertGreaterThan(ax5Img.size.width, 0)
    }

    func testSoloBoardHidesCrownAndDailyGameViewMountsGroupBoardOnFinish() async throws {
        let soloBoard = DailyGameGroupBoardResponse12619(
            day: "2026-12-04",
            editionCode: "4M",
            groupCode: "crew8f2a99",
            entries: [
                DailyGameGroupBoardEntry12619(entryId: 1, nickname: "Sam", points: 175, totalTimeSeconds: 45),
            ]
        )
        let soloVM = DailyGameGroupBoardViewModel12619(loader: { _, _ in soloBoard })
        await soloVM.load(groupCode: "crew8f2a99")
        let soloCard = DailyGameGroupBoardCard12619(
            vm: soloVM,
            groupCode: "crew8f2a99",
            day: "2026-12-04",
            currentPlayerNickname: "Sam"
        )
        let soloSource = try String(
            contentsOf: URL(fileURLWithPath: #filePath)
                .deletingLastPathComponent()
                .deletingLastPathComponent()
                .appendingPathComponent("Bain Luck/Components/DailyGameGroupBoardCard12619.swift"),
            encoding: .utf8
        )
        XCTAssertTrue(soloSource.contains("rows.count >= 2 && row.isLeader"))
        XCTAssertFalse(soloSource.contains("pts"))

        let soloWrapped = soloCard
            .frame(width: 358, alignment: .leading)
            .padding(16)
            .background(Color.white)
            .environment(\.colorScheme, .light)
        let soloRenderer = rendererForMeasurement(soloWrapped, at: .large)
        soloRenderer.scale = 2
        let soloImg = try XCTUnwrap(soloRenderer.uiImage)
        XCTAssertGreaterThan(soloImg.size.width, 0)

        let editionJSON = """
        {
          "day": "2026-12-04",
          "today_day": "2026-12-04",
          "is_today": true,
          "edition_code": "4M",
          "frozen_at": "2026-12-04T08:00:00Z",
          "pack": {
            "id": "2026-12-04",
            "code": "4M",
            "asOf": "4:00 PM PT",
            "perRound": 1,
            "steps": [{"name": "Easy", "how": "Pick"}],
            "coinTaps": [0],
            "topics": ["Sports"],
            "cards": [
              {"id":"e1","kind":"side","flavor":"side","ours":false,"topic":"Sports","emoji":"🏀","prompt":"Celtics win 55+","short":"Celtics 55+","context":"82 games","answer":64}
            ]
          }
        }
        """
        let edition = try JSONDecoder().decode(DailyGameEdition12619.self, from: Data(editionJSON.utf8))
        let tracker = DailyGameReturnPing12619(defaults: UserDefaults(suiteName: "MountTest.\(UUID().uuidString)")!)
        let gameVM = DailyGameViewModel12619(loader: { edition }, tracker: tracker, runClockLoop: false)
        await gameVM.load(restoreSavedCompletion: false)
        gameVM.selectTapOption(0)
        gameVM.lockInCurrentAnswer()
        gameVM.advanceAfterReveal()
        XCTAssertEqual(gameVM.phase, .finished)

        let finishedView = NavigationStack {
            DailyGameView12619(
                vm: gameVM,
                playerName: "Sam",
                groupCode: "crew8f2a99",
                groupBoardVM: soloVM
            )
        }
        .environment(\.colorScheme, .light)
        .environment(\.horizontalSizeClass, .compact)
        .environment(\.dynamicTypeSize, .large)

        let bounds = CGRect(x: 0, y: 0, width: 390, height: 1150)
        let host = UIHostingController(rootView: finishedView.frame(width: 390, height: 1150))
        host.safeAreaRegions = []
        host.overrideUserInterfaceStyle = .light
        let scene = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first
        let window: UIWindow = scene.map { UIWindow(windowScene: $0) } ?? UIWindow(frame: bounds)
        window.frame = bounds
        window.overrideUserInterfaceStyle = .light
        window.rootViewController = host
        window.isHidden = false
        window.makeKeyAndVisible()
        host.view.frame = bounds
        host.view.setNeedsLayout()
        host.view.layoutIfNeeded()
        RunLoop.main.run(until: Date().addingTimeInterval(0.05))
        let mountImg = UIGraphicsImageRenderer(bounds: bounds).image { _ in
            host.view.drawHierarchy(in: bounds, afterScreenUpdates: true)
        }
        window.isHidden = true
        window.rootViewController = nil

        let mountCG = try XCTUnwrap(mountImg.cgImage)
        var mountLines: [String] = []
        let req = VNRecognizeTextRequest { r, _ in
            let obs = (r.results as? [VNRecognizedTextObservation]) ?? []
            mountLines = obs.compactMap { $0.topCandidates(1).first?.string }
        }
        req.recognitionLevel = .accurate
        try VNImageRequestHandler(cgImage: mountCG, options: [:]).perform([req])
        let mountJoined = mountLines.joined(separator: " | ")
        XCTAssertTrue(mountJoined.contains("Group standings"), "DailyGameView finished state should mount group board: \(mountJoined)")
        XCTAssertTrue(mountJoined.contains("175 points"), "Mounted group board should show player points: \(mountJoined)")
    }
}
