import Foundation
import SwiftUI
#if canImport(UIKit)
import UIKit
#endif
import XCTest
@testable import Bain_Luck

@MainActor
final class DailyGameTrack3BoardSyncTests: XCTestCase {
    private var createdSuiteNames: [String] = []

    override func tearDown() {
        StubBoardURLProtocol.reset()
        for suite in createdSuiteNames {
            UserDefaults(suiteName: suite)?.removePersistentDomain(forName: suite)
        }
        createdSuiteNames.removeAll()
        super.tearDown()
    }

    private nonisolated final class StubBoardURLProtocol: URLProtocol, @unchecked Sendable {
        struct RecordedRequest: Sendable {
            let method: String
            let path: String
            let authorization: String?
        }

        private static let lock = NSLock()
        private static var _requests: [RecordedRequest] = []
        private static var _handler: (@Sendable (URLRequest) -> (Int, Data))?

        static var requests: [RecordedRequest] { lock.withLock { _requests } }

        static func configure(_ handler: @escaping @Sendable (URLRequest) -> (Int, Data)) {
            lock.withLock {
                _requests.removeAll()
                _handler = handler
            }
        }

        static func reset() {
            lock.withLock {
                _requests.removeAll()
                _handler = nil
            }
        }

        override class func canInit(with request: URLRequest) -> Bool { true }
        override class func canonicalRequest(for request: URLRequest) -> URLRequest { request }

        override func startLoading() {
            guard let url = request.url else {
                client?.urlProtocol(self, didFailWithError: URLError(.badURL))
                return
            }
            let handler = Self.lock.withLock { () -> (@Sendable (URLRequest) -> (Int, Data))? in
                Self._requests.append(
                    RecordedRequest(
                        method: request.httpMethod ?? "GET",
                        path: url.path,
                        authorization: request.value(forHTTPHeaderField: "Authorization")
                    )
                )
                return Self._handler
            }
            let (statusCode, bodyData) = handler?(request) ?? (200, Data("{}".utf8))
            let response = HTTPURLResponse(
                url: url,
                statusCode: statusCode,
                httpVersion: "HTTP/1.1",
                headerFields: ["Content-Type": "application/json"]
            )!
            client?.urlProtocol(self, didReceive: response, cacheStoragePolicy: .notAllowed)
            client?.urlProtocol(self, didLoad: bodyData)
            client?.urlProtocolDidFinishLoading(self)
        }

        override func stopLoading() {}
    }

    private final class CounterBox: @unchecked Sendable {
        var submits = 0
        var submittedGroupCodes: [String] = []
        var accountSaves = 0
        var savedBoardEntryIds: [Int?] = []
    }

    private func makeIsolatedStore() -> DailyGameGroupStore12619 {
        let suite = "Track3Group.\(UUID().uuidString)"
        createdSuiteNames.append(suite)
        let defaults = UserDefaults(suiteName: suite)!
        defaults.removePersistentDomain(forName: suite)
        return DailyGameGroupStore12619(defaults: defaults)
    }

    private func makeIsolatedTracker() -> DailyGameReturnPing12619 {
        let suite = "Track3Tracker.\(UUID().uuidString)"
        createdSuiteNames.append(suite)
        let defaults = UserDefaults(suiteName: suite)!
        defaults.removePersistentDomain(forName: suite)
        return DailyGameReturnPing12619(defaults: defaults, deliveryAllowed: { false })
    }

    private func makeIsolatedAccountSyncController(counts: CounterBox) -> DailyGameAccountSyncController15290 {
        let suite = "Track3Acct.\(UUID().uuidString)"
        createdSuiteNames.append(suite)
        let defaults = UserDefaults(suiteName: suite)!
        defaults.removePersistentDomain(forName: suite)
        let syncStore = DailyGameAccountSyncStore15290(defaults: defaults)
        return DailyGameAccountSyncController15290(
            store: syncStore,
            saveHandler: { payload in
                counts.accountSaves += 1
                counts.savedBoardEntryIds.append(payload.boardEntryId)
                return DailyGameSyncSaveResponse15290(
                    status: "saved",
                    game: DailyGameSyncedGame15290(
                        id: 1,
                        gameKind: payload.gameKind,
                        dayPt: payload.dayPt,
                        clientGameId: payload.clientGameId,
                        editionCode: payload.editionCode,
                        boardEntryId: payload.boardEntryId,
                        score: payload.score,
                        correctCount: payload.correctCount,
                        cardsCount: payload.cardsCount,
                        avgMiss: payload.avgMiss,
                        stepTimes: payload.stepTimes,
                        completedAt: nil
                    )
                )
            },
            carryInHandler: { items in
                DailyGameSyncCarryInResponse15290(
                    savedCount: items.count,
                    alreadySavedCount: 0,
                    keptExistingDailyCount: 0,
                    results: []
                )
            }
        )
    }

    private func loadServerBuiltEdition() throws -> DailyGameEdition12619 {
        let url = URL(fileURLWithPath: #filePath)
            .deletingLastPathComponent()
            .appendingPathComponent("Fixtures", isDirectory: true)
            .appendingPathComponent("ServerBuilt", isDirectory: true)
            .appendingPathComponent("guess_today.json")
        let data = try Data(contentsOf: url)
        return try JSONDecoder().decode(DailyGameEdition12619.self, from: data)
    }

    func testSubmitDailyGameGroupEntryAttachesBearerTokenWhenSignedInAndOmitsWhenSignedOut() async throws {
        let responseJSON = """
        {
          "day": "2026-12-08",
          "edition_code": "TEST1",
          "group_code": "abcd1234",
          "entry_id": 501,
          "entry_key": "key501",
          "entries": []
        }
        """
        StubBoardURLProtocol.configure { _ in (201, Data(responseJSON.utf8)) }
        let config = URLSessionConfiguration.ephemeral
        config.protocolClasses = [StubBoardURLProtocol.self]
        let client = APIClient(session: URLSession(configuration: config))

        let submission = DailyGameGroupEntrySubmission12619(
            day: "2026-12-08",
            nickname: "Player 4123",
            answers: Array(repeating: 0, count: 15),
            stepTimes: [10, 12, 14]
        )

        await client.setAuthTokenProvider { "signed-in-jwt-850a" }
        _ = try await client.submitDailyGameGroupEntry12619(groupCode: "abcd1234", submission: submission)

        await client.setAuthTokenProvider { nil }
        _ = try await client.submitDailyGameGroupEntry12619(groupCode: "abcd1234", submission: submission)

        let requests = StubBoardURLProtocol.requests
        XCTAssertEqual(requests.count, 2)
        XCTAssertEqual(requests[0].method, "POST")
        XCTAssertEqual(requests[0].path, "/api/guess/groups/abcd1234/entries")
        XCTAssertEqual(requests[0].authorization, "Bearer signed-in-jwt-850a")
        XCTAssertEqual(requests[1].method, "POST")
        XCTAssertEqual(requests[1].path, "/api/guess/groups/abcd1234/entries")
        XCTAssertNil(requests[1].authorization)
    }

    func testAutoSyncFinishedBoardSubmitsWhenRestoredAccountGameHasNilBoardEntryIdAndSkipsWhenPresent() async throws {
        let edition = try loadServerBuiltEdition()
        let dayPT = edition.day ?? edition.pack.id
        let validGuesses = DailyGameScoring12619.submissionAnswers(
            pack: edition.pack,
            answers: Array(repeating: 0, count: edition.pack.cards.count)
        )

        func makeAccountJSON(boardEntryId: Int?) throws -> Data {
            let answerRows: [[String: Any]] = edition.pack.cards.enumerated().map { idx, card in
                let trimmed = card.id.trimmingCharacters(in: .whitespacesAndNewlines)
                let storedId = trimmed.isEmpty ? "card-\(idx)" : String(trimmed.prefix(80))
                return [
                    "card_index": idx,
                    "card_id": storedId,
                    "guess_value": validGuesses[idx]
                ]
            }
            var dailyGame: [String: Any] = [
                "day_pt": edition.pack.id,
                "client_game_id": "web-daily-\(edition.pack.id)",
                "edition_code": edition.pack.code,
                "step_times": [10, 12, 14],
                "answers": answerRows,
                "meta_json": ["group_code": "restored88"]
            ]
            if let boardEntryId {
                dailyGame["board_entry_id"] = boardEntryId
            }
            let envelope: [String: Any] = [
                "day_pt": edition.pack.id,
                "daily_played": true,
                "daily_game": dailyGame,
                "daily_days_played": 1,
                "daily_streak": 1
            ]
            return try JSONSerialization.data(withJSONObject: envelope)
        }

        // Case 1: Restored account game without a board_entry_id MUST submit & backfill.
        let nilEntryData = try makeAccountJSON(boardEntryId: nil)
        StubBoardURLProtocol.configure { req in
            if req.url?.path == "/api/guess/me/stats" {
                return (200, Data("{\"available\":false,\"days_played\":0,\"current_streak\":0,\"best_streak\":0,\"accuracy_by_topic\":{},\"recent_plays\":[]}".utf8))
            }
            return (200, nilEntryData)
        }
        let config1 = URLSessionConfiguration.ephemeral
        config1.protocolClasses = [StubBoardURLProtocol.self]
        let stubAPI1 = APIClient(session: URLSession(configuration: config1))
        await stubAPI1.setAuthTokenProvider { "tok-1" }

        let dayFormatter = ISO8601DateFormatter()
        let packDate = try XCTUnwrap(dayFormatter.date(from: "\(dayPT)T18:00:00Z"))

        let vm1 = DailyGameViewModel12619(
            loader: { edition },
            tracker: makeIsolatedTracker(),
            anonymousBackTomorrowRecorder: { _ in },
            runClockLoop: false
        )
        await vm1.load(restoreSavedCompletion: false, expectedDayPT: dayPT)
        await vm1.refreshForPlayDoor(accountUserID: "user-track3", date: packDate, api: stubAPI1)
        XCTAssertNotNil(vm1.restoredAccountGame)
        XCTAssertNil(vm1.restoredAccountGame?.boardEntryId)

        let counts1 = CounterBox()
        let store1 = makeIsolatedStore()
        let sender1 = DailyGameBoardAutoSenderCall211(
            store: store1,
            tracker: makeIsolatedTracker(),
            submitter: { code, submission in
                counts1.submits += 1
                counts1.submittedGroupCodes.append(code)
                return DailyGameGroupBoardResponse12619(
                    day: submission.day ?? dayPT,
                    editionCode: edition.pack.code,
                    groupCode: code,
                    entries: [
                        DailyGameGroupBoardEntry12619(
                            entryId: 901,
                            nickname: submission.nickname,
                            answers: submission.answers,
                            stepTimes: submission.stepTimes,
                            points: 200,
                            totalTimeSeconds: 36
                        )
                    ],
                    entryId: 901
                )
            },
            codeGenerator: { "fallback99" },
            playerNumberGenerator: { 4123 }
        )
        let acctSync1 = makeIsolatedAccountSyncController(counts: counts1)
        let view1 = DailyGameView12619(
            vm: vm1,
            isSignedIn: true,
            accountUserId: "user-track3",
            playerName: nil,
            groupBoardVM: DailyGameGroupBoardViewModel12619(
                loader: { code, day in
                    DailyGameGroupBoardResponse12619(day: day ?? dayPT, editionCode: edition.pack.code, groupCode: code, entries: [])
                }
            ),
            groupStore: store1,
            publicBoardVM: DailyGamePublicBoardViewModel12619(
                loader: { day, page, pageSize, _ in
                    DailyGamePublicBoardResponse12619(
                        day: day ?? dayPT,
                        editionCode: edition.pack.code,
                        totalCount: 1,
                        page: page,
                        pageSize: pageSize,
                        totalPages: 1,
                        entries: []
                    )
                }
            ),
            accountSyncController: acctSync1,
            boardAutoSender: sender1
        )
        await view1.autoSyncFinishedBoard(pack: edition.pack)
        let saveDeadline = Date().addingTimeInterval(2.0)
        while Date() < saveDeadline && counts1.accountSaves == 0 {
            try await Task.sleep(nanoseconds: 25_000_000)
        }
        XCTAssertEqual(counts1.submits, 1)
        XCTAssertEqual(counts1.submittedGroupCodes, ["restored88"])
        XCTAssertEqual(counts1.accountSaves, 1)
        XCTAssertEqual(counts1.savedBoardEntryIds, [901])

        // Case 2: Restored account game with an existing board_entry_id skips re-posting.
        let existingEntryData = try makeAccountJSON(boardEntryId: 777)
        StubBoardURLProtocol.configure { req in
            if req.url?.path == "/api/guess/me/stats" {
                return (200, Data("{\"available\":false,\"days_played\":0,\"current_streak\":0,\"best_streak\":0,\"accuracy_by_topic\":{},\"recent_plays\":[]}".utf8))
            }
            return (200, existingEntryData)
        }
        let config2 = URLSessionConfiguration.ephemeral
        config2.protocolClasses = [StubBoardURLProtocol.self]
        let stubAPI2 = APIClient(session: URLSession(configuration: config2))
        await stubAPI2.setAuthTokenProvider { "tok-2" }

        let vm2 = DailyGameViewModel12619(
            loader: { edition },
            tracker: makeIsolatedTracker(),
            anonymousBackTomorrowRecorder: { _ in },
            runClockLoop: false
        )
        await vm2.load(restoreSavedCompletion: false, expectedDayPT: dayPT)
        await vm2.refreshForPlayDoor(accountUserID: "user-track3", date: packDate, api: stubAPI2)
        XCTAssertEqual(vm2.restoredAccountGame?.boardEntryId, 777)

        let counts2 = CounterBox()
        let store2 = makeIsolatedStore()
        let sender2 = DailyGameBoardAutoSenderCall211(
            store: store2,
            tracker: makeIsolatedTracker(),
            submitter: { _, _ in
                counts2.submits += 1
                return DailyGameGroupBoardResponse12619(day: dayPT, editionCode: edition.pack.code, groupCode: "restored88", entries: [])
            },
            codeGenerator: { "fallback99" },
            playerNumberGenerator: { 4123 }
        )
        let view2 = DailyGameView12619(
            vm: vm2,
            isSignedIn: true,
            accountUserId: "user-track3",
            playerName: nil,
            groupBoardVM: DailyGameGroupBoardViewModel12619(
                loader: { code, day in
                    DailyGameGroupBoardResponse12619(day: day ?? dayPT, editionCode: edition.pack.code, groupCode: code, entries: [])
                }
            ),
            groupStore: store2,
            publicBoardVM: DailyGamePublicBoardViewModel12619(
                loader: { day, page, pageSize, _ in
                    DailyGamePublicBoardResponse12619(
                        day: day ?? dayPT,
                        editionCode: edition.pack.code,
                        totalCount: 1,
                        page: page,
                        pageSize: pageSize,
                        totalPages: 1,
                        entries: []
                    )
                }
            ),
            accountSyncController: makeIsolatedAccountSyncController(counts: counts2),
            boardAutoSender: sender2
        )
        await view2.autoSyncFinishedBoard(pack: edition.pack)
        XCTAssertEqual(counts2.submits, 0)
    }

    #if os(iOS)
    func testFailedBoardPostRetriesOnForegroundActivationAndClearsErrorBanner() async throws {
        let edition = try loadServerBuiltEdition()
        let dayPT = edition.day ?? edition.pack.id
        let validGuesses = DailyGameScoring12619.submissionAnswers(
            pack: edition.pack,
            answers: Array(repeating: 0, count: edition.pack.cards.count)
        )

        let vm = DailyGameViewModel12619(
            loader: { edition },
            tracker: makeIsolatedTracker(),
            anonymousBackTomorrowRecorder: { _ in },
            runClockLoop: false
        )
        vm.seedForTesting(
            edition,
            answers: validGuesses.map { Optional($0) },
            phase: .finished
        )
        let totalPointsSnapshot = vm.totalPoints

        let counts = CounterBox()
        let store = makeIsolatedStore()
        let sender = DailyGameBoardAutoSenderCall211(
            store: store,
            tracker: makeIsolatedTracker(),
            submitter: { code, submission in
                counts.submits += 1
                counts.submittedGroupCodes.append(code)
                if counts.submits == 1 {
                    throw URLError(.notConnectedToInternet)
                }
                return DailyGameGroupBoardResponse12619(
                    day: submission.day ?? dayPT,
                    editionCode: edition.pack.code,
                    groupCode: code,
                    entries: [
                        DailyGameGroupBoardEntry12619(
                            entryId: 905,
                            nickname: submission.nickname,
                            answers: submission.answers,
                            stepTimes: submission.stepTimes,
                            points: totalPointsSnapshot,
                            totalTimeSeconds: 36
                        )
                    ],
                    entryId: 905,
                    entryKey: "key905"
                )
            },
            codeGenerator: { "retrycode88" },
            playerNumberGenerator: { 4123 }
        )

        let groupVM = DailyGameGroupBoardViewModel12619(
            loader: { code, day in
                DailyGameGroupBoardResponse12619(
                    day: day ?? dayPT,
                    editionCode: edition.pack.code,
                    groupCode: code,
                    entries: [
                        DailyGameGroupBoardEntry12619(
                            entryId: 905,
                            nickname: "Player 4123",
                            answers: validGuesses,
                            stepTimes: [10, 12, 14],
                            points: totalPointsSnapshot,
                            totalTimeSeconds: 36
                        )
                    ]
                )
            }
        )
        let publicVM = DailyGamePublicBoardViewModel12619(
            loader: { day, page, pageSize, entryId in
                let me = DailyGamePublicBoardEntry12619(
                    entryId: 905,
                    rank: 1,
                    nickname: "Player 4123",
                    points: totalPointsSnapshot,
                    totalTimeSeconds: 36
                )
                return DailyGamePublicBoardResponse12619(
                    day: day ?? dayPT,
                    editionCode: edition.pack.code,
                    totalCount: 1,
                    page: page,
                    pageSize: pageSize,
                    totalPages: 1,
                    entries: [me],
                    me: entryId == 905 ? me : nil
                )
            }
        )

        let view = DailyGameView12619(
            vm: vm,
            isSignedIn: true,
            accountUserId: "user-retry-1",
            playerName: "Riley",
            groupBoardVM: groupVM,
            groupStore: store,
            publicBoardVM: publicVM,
            accountSyncController: makeIsolatedAccountSyncController(counts: counts),
            boardAutoSender: sender
        )

        DailyGameAXTreeCall227.ensureAutomationEnabled()
        let host = hostForMeasurement(view, at: .large)
        host.overrideUserInterfaceStyle = UIUserInterfaceStyle.light
        let scene = try XCTUnwrap(
            UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first
        )
        let window = UIWindow(windowScene: scene)
        window.frame = CGRect(x: 0, y: 0, width: 390, height: 844)
        window.rootViewController = host
        window.makeKeyAndVisible()
        defer {
            window.isHidden = true
            window.rootViewController = nil
        }

        let failDeadline = Date().addingTimeInterval(3.0)
        var collected: [String] = []
        while Date() < failDeadline {
            host.view.setNeedsLayout()
            host.view.layoutIfNeeded()
            try await Task.sleep(nanoseconds: 50_000_000)
            collected = DailyGameAXTreeCall227.strings(in: window)
            if counts.submits >= 1 && collected.contains(where: { $0.contains("Retry posting my score") }) {
                break
            }
        }
        XCTAssertEqual(counts.submits, 1)
        XCTAssertTrue(
            collected.contains(where: { $0.contains("Retry posting my score") }),
            "Expected failure banner before foreground retry:\n\(collected.joined(separator: "\n"))"
        )

        NotificationCenter.default.post(name: UIScene.didActivateNotification, object: scene)

        let retryDeadline = Date().addingTimeInterval(3.0)
        while Date() < retryDeadline {
            host.view.setNeedsLayout()
            host.view.layoutIfNeeded()
            try await Task.sleep(nanoseconds: 50_000_000)
            collected = DailyGameAXTreeCall227.strings(in: window)
            if counts.submits >= 2 && !collected.contains(where: { $0.contains("Retry posting my score") }) {
                break
            }
        }

        XCTAssertEqual(counts.submits, 2, "Expected automatic retry on scene activation after failed post")
        XCTAssertFalse(
            collected.contains(where: { $0.contains("Retry posting my score") }),
            "Error banner should clear after automatic retry succeeds:\n\(collected.joined(separator: "\n"))"
        )
        let retrySaveDeadline = Date().addingTimeInterval(2.0)
        while Date() < retrySaveDeadline && counts.savedBoardEntryIds.isEmpty {
            try await Task.sleep(nanoseconds: 25_000_000)
        }
        XCTAssertEqual(counts.savedBoardEntryIds, [905])

        if let exportDir = ProcessInfo.processInfo.environment["TRACK3_SCREENSHOT_DIR"], !exportDir.isEmpty {
            let fmt = UIGraphicsImageRendererFormat()
            fmt.scale = 2
            let image = UIGraphicsImageRenderer(size: window.bounds.size, format: fmt).image { _ in
                window.drawHierarchy(in: window.bounds, afterScreenUpdates: true)
            }
            if let png = image.pngData() {
                let dirURL = URL(fileURLWithPath: exportDir, isDirectory: true)
                try FileManager.default.createDirectory(at: dirURL, withIntermediateDirectories: true)
                try png.write(to: dirURL.appendingPathComponent("track3-daily-board-synced-390.png"))
            }
        }
    }
    #endif
}
