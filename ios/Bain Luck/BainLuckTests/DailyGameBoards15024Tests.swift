import SwiftUI
#if os(iOS)
import UIKit
#endif
import XCTest
@testable import Bain_Luck

/// Failing-first tests and 390pt/AX5 board renders for `#15024` promise 2 (iPhone):
/// - Finishing the Daily adds the player's score with no extra tap using explicit name,
///   signed-in given name, or stable device `"Player XXXX"`.
/// - Pasting a friend's challenge link or group code joins their board and marks the sender.
@MainActor
final class DailyGameBoards15024Tests: XCTestCase {
    #if os(iOS)
    override class func setUp() { super.setUp(); setAutomation(true) }
    override class func tearDown() { setAutomation(false); super.tearDown() }

    private static func setAutomation(_ enabled: Bool) {
        guard let lib = dlopen("/usr/lib/libAccessibility.dylib", RTLD_NOW),
              let symbol = dlsym(lib, "_AXSSetAutomationEnabled") else { return }
        typealias SetEnabled = @convention(c) (Int32) -> Void
        unsafeBitCast(symbol, to: SetEnabled.self)(enabled ? 1 : 0)
    }
    #endif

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
            store: storeB,
            playerNumberGenerator: { 9999 }
        )
        XCTAssertTrue(addedBNextDay.posted)
        XCTAssertEqual(addedBNextDay.nickname, "Player 4821")
    }

    func testCollisionRetryOnDefaultPlayerNameAndCall186SignedInGivenNameOnlyPrefillsChangeName() async throws {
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
            store: store,
            playerNumberGenerator: {
                generated.isEmpty ? 5555 : generated.removeFirst()
            }
        )
        XCTAssertTrue(retried.posted)
        XCTAssertEqual(tracker.seenNicknames, ["Player 4821", "Player 7319"])
        XCTAssertEqual(retried.nickname, "Player 7319")

        // Signed-in person with a given name ("Jordan") and no saved boardName:
        // - Direct autoAddFinishedScore without preferredNickname still uses "Player XXXX"
        //   while prefilledChangeName returns "Jordan".
        let (signedDefaults, signedSuite) = makeDefaults("SignedIn")
        defer { signedDefaults.removePersistentDomain(forName: signedSuite) }
        let signedStore = DailyGameGroupStore12619(defaults: signedDefaults)
        let signedResultVM = DailyGameGroupBoardViewModel12619(submitter: { groupCode, submission in
            DailyGameGroupBoardResponse12619(
                day: submission.day ?? "2026-12-07",
                editionCode: "4M",
                groupCode: groupCode,
                entries: [
                    DailyGameGroupBoardEntry12619(entryId: 12, nickname: submission.nickname, points: 155, totalTimeSeconds: 28)
                ]
            )
        })
        let signedResult = await signedResultVM.autoAddFinishedScore(
            dayPT: "2026-12-07",
            answers: [1],
            stepTimes: [12],
            incomingGroupCode: "crew8f2a99",
            store: signedStore,
            playerNumberGenerator: { 6420 }
        )
        XCTAssertTrue(signedResult.posted)
        XCTAssertEqual(signedResult.nickname, "Player 6420")
        XCTAssertEqual(signedStore.prefilledChangeName(signedInGivenName: "Jordan"), "Jordan")

        #if os(iOS)
        let editionJSON = """
        {
          "day": "2026-12-07",
          "today_day": "2026-12-07",
          "is_today": true,
          "edition_code": "4M",
          "frozen_at": "2026-12-07T08:00:00Z",
          "pack": {
            "id": "2026-12-07",
            "code": "4M",
            "asOf": "4:00 AM PT",
            "perRound": 1,
            "steps": [{"name": "Easy", "how": "Pick"}],
            "coinTaps": [0],
            "topics": ["Sports"],
            "cards": [
              {"id":"e1","kind":"side","flavor":"side","ours":false,"topic":"Sports","emoji":"🏒","prompt":"Card 1","short":"C1","context":"C","answer":24}
            ]
          }
        }
        """
        let edition = try JSONDecoder().decode(DailyGameEdition12619.self, from: Data(editionJSON.utf8))
        let scenes = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }
        let scene = try XCTUnwrap(scenes.first { $0.activationState == .foregroundActive } ?? scenes.first)

        // 1) Mounted signed-in view with clean first name ("Jordan") defaults to "Jordan" without
        // saving an explicit device boardName or showing the unnamed stand-in rename card.
        do {
            let (viewDefaults, viewSuite) = makeDefaults("FirstNameDefaultView")
            defer { viewDefaults.removePersistentDomain(forName: viewSuite) }
            let pingTracker = DailyGameReturnPing12619(defaults: viewDefaults, sender: nil)
            let viewStore = DailyGameGroupStore12619(defaults: viewDefaults)
            pingTracker.saveLocalCompletion(
                DailyGameReturnPing12619.CompletionSnapshot(dayPT: "2026-12-07", answers: [0], timedOutIndices: [])
            )
            let gameVM = DailyGameViewModel12619(loader: { edition }, tracker: pingTracker, runClockLoop: false)
            await gameVM.load()

            var viewSubmittedNicknames: [String] = []
            let viewSubmitter: DailyGameBoardAutoSenderCall211.Submitter = { code, submission in
                viewSubmittedNicknames.append(submission.nickname)
                return DailyGameGroupBoardResponse12619(
                    day: "2026-12-07",
                    editionCode: "4M",
                    groupCode: code,
                    entries: [
                        DailyGameGroupBoardEntry12619(entryId: 1, nickname: submission.nickname, points: 10, totalTimeSeconds: 5)
                    ],
                    entryId: 1,
                    entryKey: "k-1"
                )
            }
            let boardVM = DailyGameGroupBoardViewModel12619(
                loader: { code, _ in
                    DailyGameGroupBoardResponse12619(
                        day: "2026-12-07",
                        editionCode: "4M",
                        groupCode: code,
                        entries: viewSubmittedNicknames.enumerated().map { idx, name in
                            DailyGameGroupBoardEntry12619(entryId: idx + 1, nickname: name, points: 10, totalTimeSeconds: 5)
                        }
                    )
                },
                submitter: viewSubmitter
            )
            let boardAutoSender = DailyGameBoardAutoSenderCall211(
                store: viewStore,
                tracker: pingTracker,
                submitter: viewSubmitter
            )

            let view = NavigationStack {
                DailyGameView12619(
                    vm: gameVM,
                    isSignedIn: true,
                    playerName: "Jordan",
                    groupCode: nil,
                    groupBoardVM: boardVM,
                    groupStore: viewStore,
                    boardAutoSender: boardAutoSender
                )
            }
            .environment(\.colorScheme, .light)
            .environment(\.horizontalSizeClass, .compact)

            let previousKey = scene.windows.first { $0.isKeyWindow }
            let bounds = CGRect(x: 0, y: 0, width: 390, height: 844)
            let host = hostForMeasurement(view.frame(width: 390, height: 844), at: .large)
            let window = UIWindow(windowScene: scene)
            window.frame = bounds
            window.rootViewController = host
            window.makeKeyAndVisible()
            defer {
                host.dismiss(animated: false)
                window.isHidden = true
                window.rootViewController = nil
                previousKey?.makeKey()
            }

            func pumpUntil(timeout: TimeInterval = 5, _ condition: () -> Bool) async -> Bool {
                let deadline = Date().addingTimeInterval(timeout)
                while Date() < deadline {
                    host.view.setNeedsLayout()
                    host.view.layoutIfNeeded()
                    if condition() { return true }
                    try? await Task.sleep(nanoseconds: 50_000_000)
                }
                return condition()
            }

            let posted = await pumpUntil { viewSubmittedNicknames.count == 1 }
            XCTAssertTrue(posted)
            XCTAssertEqual(viewSubmittedNicknames, ["Jordan"])
            XCTAssertNil(viewStore.boardName)
            XCTAssertNil(Self.findTextField(id: "dailyGame15642.unnamedRename.input", in: host.view))
            XCTAssertFalse(
                DailyGameAXTreeCall227.collectScrollAwareStrings(in: host)
                    .joined(separator: " ")
                    .contains("You are on this group's board as")
            )
        }

        // 2) Collision on "Jordan" falls back to a "Player XXXX" stand-in, shows the blank
        // inline rename field, and tapping Send prefills "What should we call you?" with "Jordan".
        do {
            let (viewDefaults, viewSuite) = makeDefaults("FirstNameCollisionView")
            defer { viewDefaults.removePersistentDomain(forName: viewSuite) }
            let pingTracker = DailyGameReturnPing12619(defaults: viewDefaults, sender: nil)
            let viewStore = DailyGameGroupStore12619(defaults: viewDefaults)
            pingTracker.saveLocalCompletion(
                DailyGameReturnPing12619.CompletionSnapshot(dayPT: "2026-12-07", answers: [0], timedOutIndices: [])
            )
            let gameVM = DailyGameViewModel12619(loader: { edition }, tracker: pingTracker, runClockLoop: false)
            await gameVM.load()

            var viewSubmittedNicknames: [String] = []
            let viewSubmitter: DailyGameBoardAutoSenderCall211.Submitter = { code, submission in
                viewSubmittedNicknames.append(submission.nickname)
                if viewSubmittedNicknames.count == 1 {
                    throw APIError.httpError(statusCode: 409, body: #"{"detail":"That nickname already finished in this group today."}"#)
                }
                return DailyGameGroupBoardResponse12619(
                    day: "2026-12-07",
                    editionCode: "4M",
                    groupCode: code,
                    entries: [
                        DailyGameGroupBoardEntry12619(entryId: 1, nickname: "Jordan", points: 12, totalTimeSeconds: 4),
                        DailyGameGroupBoardEntry12619(entryId: 2, nickname: submission.nickname, points: 10, totalTimeSeconds: 5)
                    ],
                    entryId: 2,
                    entryKey: "k-2"
                )
            }
            let boardVM = DailyGameGroupBoardViewModel12619(
                loader: { code, _ in
                    DailyGameGroupBoardResponse12619(
                        day: "2026-12-07",
                        editionCode: "4M",
                        groupCode: code,
                        entries: viewSubmittedNicknames.enumerated().map { idx, name in
                            DailyGameGroupBoardEntry12619(entryId: idx + 1, nickname: name, points: 10, totalTimeSeconds: 5)
                        }
                    )
                },
                submitter: viewSubmitter
            )
            let boardAutoSender = DailyGameBoardAutoSenderCall211(
                store: viewStore,
                tracker: pingTracker,
                submitter: viewSubmitter
            )

            let view = NavigationStack {
                DailyGameView12619(
                    vm: gameVM,
                    isSignedIn: true,
                    playerName: "Jordan",
                    groupCode: nil,
                    groupBoardVM: boardVM,
                    groupStore: viewStore,
                    boardAutoSender: boardAutoSender
                )
            }
            .environment(\.colorScheme, .light)
            .environment(\.horizontalSizeClass, .compact)

            let previousKey = scene.windows.first { $0.isKeyWindow }
            let bounds = CGRect(x: 0, y: 0, width: 390, height: 844)
            let host = hostForMeasurement(view.frame(width: 390, height: 844), at: .large)
            let window = UIWindow(windowScene: scene)
            window.frame = bounds
            window.rootViewController = host
            window.makeKeyAndVisible()
            defer {
                host.dismiss(animated: false)
                window.isHidden = true
                window.rootViewController = nil
                previousKey?.makeKey()
            }

            func pumpUntil(timeout: TimeInterval = 5, _ condition: () -> Bool) async -> Bool {
                let deadline = Date().addingTimeInterval(timeout)
                while Date() < deadline {
                    host.view.setNeedsLayout()
                    host.view.layoutIfNeeded()
                    if condition() { return true }
                    try? await Task.sleep(nanoseconds: 50_000_000)
                }
                return condition()
            }

            let posted = await pumpUntil { viewSubmittedNicknames.count >= 2 }
            XCTAssertTrue(posted)
            XCTAssertEqual(viewSubmittedNicknames.first, "Jordan")
            XCTAssertTrue(viewSubmittedNicknames.last?.hasPrefix("Player ") == true)

            var inlineField: UITextField?
            let foundInlineField = await pumpUntil {
                inlineField = Self.findFirstTextField(in: host.view)
                return inlineField?.accessibilityIdentifier == "dailyGame15642.unnamedRename.input"
                    || DailyGameAXTreeCall227.collectScrollAwareStrings(in: host).joined(separator: " ").contains("You are on this group's board as")
            }
            XCTAssertTrue(foundInlineField)
            if let tf = Self.findTextField(id: "dailyGame15642.unnamedRename.input", in: host.view) {
                XCTAssertEqual(tf.text, "", "Inline stand-in rename field starts blank, never prefilled with account name")
            }

            var sendControl: NSObject?
            let foundSend = await pumpUntil {
                sendControl = Self.findAccessibilityElement(id: "dailyGame12619.challenge.send", in: host.view)
                    ?? Self.findAccessibilityElement(id: DailyGameCopy12619.challengeShareCTA, in: host.view)
                return sendControl != nil
            }
            XCTAssertTrue(foundSend)
            XCTAssertTrue(try XCTUnwrap(sendControl).accessibilityActivate())

            var sendInput: UITextField?
            let openedAsk = await pumpUntil {
                sendInput = Self.findTextField(id: "dailyGame15642.sendName.input", in: host.view)
                return sendInput != nil
            }
            XCTAssertTrue(openedAsk)
            XCTAssertEqual(try XCTUnwrap(sendInput).text, "Jordan")
        }
        #endif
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

        let scenarios: [(slug: String, response: DailyGameGroupBoardResponse12619, sender: String?, requiredText: [String], forbiddenText: [String])] = [
            ("solo", soloResponse, nil, ["Your group", "You", "Challenge a friend", "Same 15 cards. Bragging rights.", "Send", "On today's board as Player 4821", "Join a friend's board"], ["Player 4821 (You)"]),
            ("friend", friendResponse, "Maya", ["Your group", "Maya", "sent the link", "You"], ["Player 4821 (You)"]),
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
                let lines = DailyGameAXTreeCall227.strings(in: host)
                window.isHidden = true
                window.rootViewController = nil

                if let outDir {
                    let path = (outDir as NSString).appendingPathComponent("boards-15024-\(scenario.slug)-\(variant.suffix).png")
                    try XCTUnwrap(image.pngData()).write(to: URL(fileURLWithPath: path))
                }

                if variant.size == .large {
                    let joined = lines.joined(separator: " | ")
                    for token in scenario.requiredText {
                        XCTAssertTrue(joined.contains(token), "Missing '\(token)' in \(scenario.slug): \(joined)")
                    }
                    for forbidden in scenario.forbiddenText {
                        XCTAssertFalse(joined.contains(forbidden), "Unexpected '\(forbidden)' in \(scenario.slug): \(joined)")
                    }
                }
            }
        }
    }
    #endif

    #if os(iOS)
    private static func findAccessibilityElement(id target: String, in root: NSObject) -> NSObject? {
        if let ident = (root as? UIAccessibilityIdentification)?.accessibilityIdentifier, ident == target {
            return root
        }
        if let label = root.accessibilityLabel, label == target || label.hasPrefix(target) {
            return root
        }
        var children: [NSObject] = []
        if let elements = root.accessibilityElements as? [NSObject] { children += elements }
        let count = root.accessibilityElementCount()
        if count != NSNotFound, count > 0 {
            children += (0..<count).compactMap { root.accessibilityElement(at: $0) as? NSObject }
        }
        if let view = root as? UIView { children += view.subviews }
        for child in children {
            if let found = findAccessibilityElement(id: target, in: child) { return found }
        }
        return nil
    }

    private static func findFirstTextField(in view: UIView) -> UITextField? {
        if let tf = view as? UITextField { return tf }
        for subview in view.subviews {
            if let found = findFirstTextField(in: subview) { return found }
        }
        return nil
    }

    private static func findTextField(id target: String, in view: UIView) -> UITextField? {
        if let tf = view as? UITextField, tf.accessibilityIdentifier == target { return tf }
        for subview in view.subviews {
            if let found = findTextField(id: target, in: subview) { return found }
        }
        return nil
    }
    #endif
}
