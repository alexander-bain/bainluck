import SwiftUI
#if os(iOS)
import UIKit
import Vision
#endif
import XCTest
@testable import Bain_Luck

/// Failing-first tests and 390pt/AX5 board renders for `#15024` promise 2 (iPhone):
/// - Finishing the Daily adds the player's score with no extra tap using explicit name,
///   signed-in given name, or stable device `"Player XXXX"`.
/// - Pasting a friend's challenge link or group code joins their board and marks the sender.
@MainActor
final class DailyGameBoards15024Tests: XCTestCase {
    private func makeDefaults(_ suffix: String = UUID().uuidString) -> (UserDefaults, String) {
        let suiteName = "DailyGameBoards15024.\(suffix)"
        let defaults = UserDefaults(suiteName: suiteName)!
        defaults.removePersistentDomain(forName: suiteName)
        return (defaults, suiteName)
    }

    private final class MockServerState: @unchecked Sendable {
        private let lock = NSLock()
        private var boardsByKey: [String: [DailyGameGroupBoardEntry12619]] = [:]
        private var nextEntryId = 1

        func load(groupCode: String, day: String) -> DailyGameGroupBoardResponse12619 {
            lock.lock()
            let entries = boardsByKey["\(day)|\(groupCode)"] ?? []
            lock.unlock()
            return DailyGameGroupBoardResponse12619(
                day: day,
                editionCode: "4M",
                groupCode: groupCode,
                entries: entries
            )
        }

        func submit(groupCode: String, submission: DailyGameGroupEntrySubmission12619) throws -> DailyGameGroupBoardResponse12619 {
            let day = submission.day ?? "2026-12-07"
            lock.lock()
            defer { lock.unlock() }
            var entries = boardsByKey["\(day)|\(groupCode)"] ?? []
            if entries.contains(where: { $0.nickname.lowercased() == submission.nickname.lowercased() }) {
                throw APIError.httpError(statusCode: 409, body: #"{"detail":"That nickname already finished in this group today."}"#)
            }
            let id = nextEntryId
            nextEntryId += 1
            entries.append(
                DailyGameGroupBoardEntry12619(
                    entryId: id,
                    nickname: submission.nickname,
                    answers: submission.answers,
                    stepTimes: submission.stepTimes,
                    points: id == 1 ? 180 : 165,
                    totalTimeSeconds: id == 1 ? 41 : 52
                )
            )
            boardsByKey["\(day)|\(groupCode)"] = entries
            return DailyGameGroupBoardResponse12619(
                day: day,
                editionCode: "4M",
                groupCode: groupCode,
                entries: entries
            )
        }
    }

    private final class RetryTracker: @unchecked Sendable {
        private let lock = NSLock()
        var seenNicknames: [String] = []
        var calls = 0

        func recordAndSubmit(groupCode: String, submission: DailyGameGroupEntrySubmission12619) throws -> DailyGameGroupBoardResponse12619 {
            lock.lock()
            calls += 1
            let currentCall = calls
            seenNicknames.append(submission.nickname)
            lock.unlock()
            if currentCall == 1 {
                throw APIError.httpError(statusCode: 409, body: #"{"detail":"That nickname already finished in this group today."}"#)
            }
            return DailyGameGroupBoardResponse12619(
                day: submission.day ?? "2026-12-07",
                editionCode: "4M",
                groupCode: groupCode,
                entries: [
                    DailyGameGroupBoardEntry12619(entryId: 9, nickname: submission.nickname, points: 140, totalTimeSeconds: 30)
                ]
            )
        }
    }

    func testTwoClientsOneLinkClientBFinishesWithoutTypingNameAddsBothAndMarksSender() async throws {
        // Shared mock server board keyed by (day, groupCode)
        let server = MockServerState()

        func makeVM() -> DailyGameGroupBoardViewModel12619 {
            DailyGameGroupBoardViewModel12619(
                loader: { groupCode, day in
                    server.load(groupCode: groupCode, day: day ?? "2026-12-07")
                },
                submitter: { groupCode, submission in
                    try server.submit(groupCode: groupCode, submission: submission)
                }
            )
        }

        let (defaultsA, suiteA) = makeDefaults("ClientA")
        let (defaultsB, suiteB) = makeDefaults("ClientB")
        defer {
            defaultsA.removePersistentDomain(forName: suiteA)
            defaultsB.removePersistentDomain(forName: suiteB)
        }

        let storeA = DailyGameGroupStore12619(defaults: defaultsA)
        let storeB = DailyGameGroupStore12619(defaults: defaultsB)
        storeA.saveBoardName("Maya")

        // 1. Client A finishes and shares a challenge link carrying its group + sender name.
        let vmA = makeVM()
        let addedA = await vmA.autoAddFinishedScore(
            dayPT: "2026-12-07",
            answers: [0, 1],
            stepTimes: [12, 18],
            incomingGroupCode: nil,
            signedInGivenName: nil,
            store: storeA,
            codeGenerator: { "shared4821" },
            playerNumberGenerator: { 1111 }
        )
        XCTAssertTrue(addedA.posted)
        XCTAssertEqual(addedA.groupCode, "shared4821")
        XCTAssertEqual(addedA.nickname, "Maya")

        let challengeURL = DailyGameChallengeLink639A.buildURL(
            score: 180,
            maxScore: 200,
            playerName: addedA.nickname,
            day: "2026-12-07",
            groupCode: addedA.groupCode
        )

        // 2. Client B pastes/opens Client A's link, finishes without typing a name, and adds score automatically.
        let parsed = try XCTUnwrap(DailyGameGroupBoardLogic12619.parseJoinInput(challengeURL.absoluteString))
        XCTAssertEqual(parsed.groupCode, "shared4821")
        XCTAssertEqual(parsed.senderNickname, "Maya")
        storeB.saveKeptGroupCode(parsed.groupCode)
        storeB.saveSenderNickname(parsed.senderNickname, forGroupCode: parsed.groupCode)

        let vmB = makeVM()
        let addedB = await vmB.autoAddFinishedScore(
            dayPT: "2026-12-07",
            answers: [1, 1],
            stepTimes: [14, 19],
            incomingGroupCode: parsed.groupCode,
            signedInGivenName: nil,
            store: storeB,
            playerNumberGenerator: { 4821 }
        )
        XCTAssertTrue(addedB.posted)
        XCTAssertEqual(addedB.groupCode, "shared4821")
        XCTAssertEqual(addedB.nickname, "Player 4821")

        // 3. One read of the board returns both entries, with A marked as the sender for B.
        await vmB.load(groupCode: parsed.groupCode, day: "2026-12-07")
        guard case .loaded(let loadedBoard) = vmB.state else {
            return XCTFail("Expected loaded board, got \(vmB.state)")
        }
        XCTAssertEqual(loadedBoard.entries.count, 2)

        let rowsForB = DailyGameGroupBoardLogic12619.annotatedRows(
            from: loadedBoard.entries,
            currentPlayerNickname: addedB.nickname,
            senderNickname: storeB.senderNickname(forGroupCode: parsed.groupCode)
        )
        XCTAssertEqual(rowsForB.count, 2)
        let senderRow = try XCTUnwrap(rowsForB.first(where: { $0.ranked.entry.nickname == "Maya" }))
        let selfRow = try XCTUnwrap(rowsForB.first(where: { $0.ranked.entry.nickname == "Player 4821" }))
        XCTAssertTrue(senderRow.isSender)
        XCTAssertFalse(senderRow.isSelf)
        XCTAssertTrue(selfRow.isSelf)
        XCTAssertFalse(selfRow.isSender)

        // Next day: Client B reuses the same stable "Player 4821" identity on this device.
        let addedBNextDay = await vmB.autoAddFinishedScore(
            dayPT: "2026-12-08",
            answers: [0, 0],
            stepTimes: [10, 12],
            incomingGroupCode: nil,
            signedInGivenName: nil,
            store: storeB,
            playerNumberGenerator: { 9999 }
        )
        XCTAssertTrue(addedBNextDay.posted)
        XCTAssertEqual(addedBNextDay.nickname, "Player 4821")
    }

    func testSignedInGivenNameAndCollisionRetryOnDefaultPlayerName() async {
        let (defaults, suite) = makeDefaults("Collision")
        defer { defaults.removePersistentDomain(forName: suite) }
        let store = DailyGameGroupStore12619(defaults: defaults)

        let tracker = RetryTracker()
        let vm = DailyGameGroupBoardViewModel12619(submitter: { groupCode, submission in
            try tracker.recordAndSubmit(groupCode: groupCode, submission: submission)
        })

        var generated = [4821, 7319]
        let retried = await vm.autoAddFinishedScore(
            dayPT: "2026-12-07",
            answers: [0],
            stepTimes: [10],
            incomingGroupCode: "crew8f2a99",
            signedInGivenName: nil,
            store: store,
            playerNumberGenerator: {
                generated.isEmpty ? 5555 : generated.removeFirst()
            }
        )
        XCTAssertTrue(retried.posted)
        XCTAssertEqual(tracker.seenNicknames, ["Player 4821", "Player 7319"])
        XCTAssertEqual(retried.nickname, "Player 7319")

        // Signed-in person with no saved boardName uses their account given name once.
        let (signedDefaults, signedSuite) = makeDefaults("SignedIn")
        defer { signedDefaults.removePersistentDomain(forName: signedSuite) }
        let signedStore = DailyGameGroupStore12619(defaults: signedDefaults)
        let signedVM = DailyGameGroupBoardViewModel12619(submitter: { groupCode, submission in
            DailyGameGroupBoardResponse12619(
                day: submission.day ?? "2026-12-07",
                editionCode: "4M",
                groupCode: groupCode,
                entries: [
                    DailyGameGroupBoardEntry12619(entryId: 12, nickname: submission.nickname, points: 155, totalTimeSeconds: 28)
                ]
            )
        })
        let signedResult = await signedVM.autoAddFinishedScore(
            dayPT: "2026-12-07",
            answers: [1],
            stepTimes: [12],
            incomingGroupCode: "crew8f2a99",
            signedInGivenName: "Alex",
            store: signedStore
        )
        XCTAssertTrue(signedResult.posted)
        XCTAssertEqual(signedResult.nickname, "Alex")
    }

    func testParseJoinInputSupportsFullShareTextSchemeLessURLAndRawCode() {
        let shareText = "I scored 180 / 200 on Oddly Fun. Think you can beat it?\nhttps://bainluck.com/guess?group=ab12cd34ef&day=2026-12-07&n=Maya&s=180&utm_source=share"
        let fromShare = DailyGameGroupBoardLogic12619.parseJoinInput(shareText)
        XCTAssertEqual(fromShare?.groupCode, "ab12cd34ef")
        XCTAssertEqual(fromShare?.senderNickname, "Maya")
        XCTAssertEqual(fromShare?.day, "2026-12-07")

        let schemeLess = DailyGameGroupBoardLogic12619.parseJoinInput("bainluck.com/guess?group=crew8f2a99&n=Sam")
        XCTAssertEqual(schemeLess?.groupCode, "crew8f2a99")
        XCTAssertEqual(schemeLess?.senderNickname, "Sam")

        let rawCode = DailyGameGroupBoardLogic12619.parseJoinInput("  CREW8F2A99 ")
        XCTAssertEqual(rawCode?.groupCode, "crew8f2a99")
        XCTAssertNil(rawCode?.senderNickname)

        XCTAssertNil(DailyGameGroupBoardLogic12619.parseJoinInput("bad"))
        XCTAssertNil(DailyGameGroupBoardLogic12619.parseJoinInput("https://bainluck.com/guess?day=2026-12-07"))
    }

    #if os(iOS)
    func testRendersBoardsInBothStatesAt390ptDefaultAndAX5() async throws {
        let soloResponse = DailyGameGroupBoardResponse12619(
            day: "2026-12-07",
            editionCode: "4M",
            groupCode: "solo1234ab",
            entries: [
                DailyGameGroupBoardEntry12619(entryId: 1, nickname: "Player 4821", points: 165, totalTimeSeconds: 45),
            ]
        )
        let friendResponse = DailyGameGroupBoardResponse12619(
            day: "2026-12-07",
            editionCode: "4M",
            groupCode: "shared4821",
            entries: [
                DailyGameGroupBoardEntry12619(entryId: 1, nickname: "Maya", points: 180, totalTimeSeconds: 41),
                DailyGameGroupBoardEntry12619(entryId: 2, nickname: "Player 4821", points: 165, totalTimeSeconds: 52),
            ]
        )

        let outDir = ProcessInfo.processInfo.environment["EXPORT_15024_BOARDS_DIR"]
        if let outDir {
            try FileManager.default.createDirectory(atPath: outDir, withIntermediateDirectories: true)
        }

        let scenarios: [(slug: String, response: DailyGameGroupBoardResponse12619, sender: String?, requiredText: [String])] = [
            ("solo", soloResponse, nil, ["Group standings", "Player 4821 (You)", "On today's board as Player 4821", "Join a friend's board"]),
            ("friend", friendResponse, "Maya", ["Group standings", "Maya", "Sender", "Player 4821 (You)"]),
        ]

        let scenes = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }
        let scene = try XCTUnwrap(scenes.first { $0.activationState == .foregroundActive } ?? scenes.first)
        let previousKey = scene.windows.first { $0.isKeyWindow }
        defer { previousKey?.makeKey() }

        for scenario in scenarios {
            let vm = DailyGameGroupBoardViewModel12619(loader: { _, _ in scenario.response })
            await vm.load(groupCode: scenario.response.groupCode, day: "2026-12-07")

            let card = DailyGameGroupBoardCard12619(
                vm: vm,
                groupCode: scenario.response.groupCode,
                day: "2026-12-07",
                currentPlayerNickname: "Player 4821",
                senderNickname: scenario.sender,
                onChangeName: {},
                onJoinFriendInput: { _ in nil }
            )

            for variant in [(suffix: "390-light", size: DynamicTypeSize.large), (suffix: "390-ax5-light", size: DynamicTypeSize.accessibility5)] {
                let wrapped = VStack(alignment: .leading, spacing: 12) {
                    card
                }
                .padding(16)
                .frame(width: 390, alignment: .leading)
                .background(Color.white)
                .environment(\.colorScheme, .light)

                let host = hostForMeasurement(wrapped, at: variant.size)
                host.safeAreaRegions = []
                host.overrideUserInterfaceStyle = .light
                let measured = host.sizeThatFits(in: CGSize(width: 390, height: UIView.layoutFittingExpandedSize.height))
                let bounds = CGRect(x: 0, y: 0, width: 390, height: max(220, ceil(measured.height)))
                let window = UIWindow(windowScene: scene)
                window.frame = bounds
                window.overrideUserInterfaceStyle = .light
                window.rootViewController = host
                window.isHidden = false
                window.makeKeyAndVisible()
                host.view.frame = bounds
                host.view.setNeedsLayout()
                host.view.layoutIfNeeded()
                RunLoop.main.run(until: Date().addingTimeInterval(0.05))
                let image = UIGraphicsImageRenderer(bounds: bounds).image { _ in
                    host.view.drawHierarchy(in: bounds, afterScreenUpdates: true)
                }
                window.isHidden = true
                window.rootViewController = nil

                if let outDir {
                    let path = (outDir as NSString).appendingPathComponent("boards-15024-\(scenario.slug)-\(variant.suffix).png")
                    try XCTUnwrap(image.pngData()).write(to: URL(fileURLWithPath: path))
                }

                if variant.size == .large {
                    let cg = try XCTUnwrap(image.cgImage)
                    var lines: [String] = []
                    let request = VNRecognizeTextRequest { req, _ in
                        let obs = (req.results as? [VNRecognizedTextObservation]) ?? []
                        lines = obs.compactMap { $0.topCandidates(1).first?.string }
                    }
                    request.recognitionLevel = .accurate
                    try VNImageRequestHandler(cgImage: cg, options: [:]).perform([request])
                    let joined = lines.joined(separator: " | ")
                    for token in scenario.requiredText {
                        XCTAssertTrue(joined.contains(token), "Missing '\(token)' in \(scenario.slug): \(joined)")
                    }
                }
            }
        }
    }
    #endif
}
