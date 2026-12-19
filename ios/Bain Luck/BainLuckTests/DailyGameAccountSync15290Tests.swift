import Foundation
import SwiftUI
#if canImport(UIKit)
import UIKit
#endif
#if canImport(Vision)
import Vision
#endif
import XCTest
@testable import Bain_Luck

@MainActor
final class DailyGameAccountSync15290Tests: XCTestCase {

    private func makeDefaults() -> (UserDefaults, String) {
        let suite = "DailyGameAccountSync15290.\(UUID().uuidString)"
        let defaults = UserDefaults(suiteName: suite)!
        defaults.removePersistentDomain(forName: suite)
        return (defaults, suite)
    }

    private func makeEditionIncludingDuoAndCount() throws -> DailyGameEdition12619 {
        let json = """
        {
          "day": "2026-12-04",
          "today_day": "2026-12-04",
          "is_today": true,
          "edition_code": "4M",
          "frozen_at": "2026-12-04T14:00:00Z",
          "pack": {
            "id": "2026-12-04",
            "code": "4M",
            "asOf": "Fri Dec 4, 6:00 AM PT",
            "perRound": 5,
            "steps": [
              {"name": "Easy", "how": "Above or below 50%? Which is more likely? One tap each."},
              {"name": "Medium", "how": "Pick one of four."},
              {"name": "Hard", "how": "Slide to the number. Closest wins."}
            ],
            "coinTaps": [0, 1, 0, 1, 0, 2, 1, 0, 3, 1],
            "topics": ["Civic", "Science", "Odd stuff"],
            "cards": [
              {"id":"srv-101","kind":"side","flavor":"side","ours":false,"topic":"Civic","emoji":"⛴️","extras":["🌊","🌉"],"prompt":"Northline Ferry opens a winter pier route","short":"Northline Ferry winter route","context":"Regional transit schedule.","answer":24},
              {"id":"m-202-a","kind":"versus","flavor":"versus","ours":true,"topic":"Science","emoji":"🔭","prompt":"Which happens first?","short":"Comet or launch","context":"Sky calendar.","options":[{"label":"Comet brightens past magnitude 4","short":"Comet mag 4","emoji":"☄️","percent":31},{"label":"Moon orbiter reaches polar track","short":"Moon orbiter","emoji":"🛰️","percent":62}]},
              {"id":"market-303","kind":"side","flavor":"side","ours":false,"topic":"Odd stuff","emoji":"❄️","extras":["🏔️","🌲"],"prompt":"Early thaw on Cedar Pass before March","short":"Cedar Pass thaw","context":"Mountain snowpack reading.","answer":12},
              {"id":"e4","kind":"versus","flavor":"versus","ours":true,"topic":"Civic","emoji":"🚋","prompt":"Which hits milestone first?","short":"Rail or bridge","context":"Public works timeline.","options":[{"label":"East rail opens south spur","short":"East rail","emoji":"🚆","percent":70},{"label":"Harbor span repaint finishes","short":"Harbor span","emoji":"🎨","percent":18}]},
              {"id":"e5","kind":"side","flavor":"side","ours":false,"topic":"Science","emoji":"🌧️","extras":["☁️","🌡️"],"prompt":"Coast buoy tops wave height mark","short":"Coast buoy mark","context":"Offshore weather record.","answer":74},

              {"id":"m1","kind":"four","flavor":"four","ours":false,"topic":"Civic","emoji":"🏛️","extras":["📜","⚖️"],"prompt":"Civic charter measure passes cleanly","short":"Charter measure","context":"Local ballot projections.","answer":15,"options":[7,15,28,42]},
              {"id":"m2","kind":"leader","flavor":"leader","ours":false,"topic":"Odd stuff","emoji":"⛵","prompt":"Pick the Pacific regatta leader","short":"Regatta leader","context":"Wind forecast rankings.","independent":false,"options":[{"label":"Silver Tern","short":"Silver Tern","emoji":"🕊️","percent":32},{"label":"Harbor Fox","short":"Harbor Fox","emoji":"🦊","percent":26},{"label":"North Gale","short":"North Gale","emoji":"🌬️","percent":18},{"label":"Bay Wren","short":"Bay Wren","emoji":"🐦","percent":11}]},
              {"id":"m3","kind":"four","flavor":"four","ours":false,"topic":"Science","emoji":"🛰️","extras":["🚀","🌕"],"prompt":"Orbital payload deploys on window one","short":"Orbital deploy","context":"Scheduled manifest.","answer":68,"options":[35,51,68,84]},
              {"id":"m4","kind":"leader","flavor":"leader","ours":false,"topic":"Civic","emoji":"🎭","prompt":"Highest-rated winter festival night","short":"Festival night","context":"Ticket pace.","independent":false,"options":[{"label":"Friday","short":"Friday","emoji":"⭐","percent":41},{"label":"Saturday","short":"Saturday","emoji":"🌙","percent":24},{"label":"Sunday","short":"Sunday","emoji":"🎆","percent":19},{"label":"Thursday","short":"Thursday","emoji":"🎵","percent":10}]},
              {"id":"m5","kind":"four","flavor":"four","ours":false,"topic":"Odd stuff","emoji":"🌫️","extras":["🌡️","🏙️"],"prompt":"Dense fog advisory issued twice","short":"Fog advisory","context":"Bay climatology.","answer":21,"options":[9,21,36,52]},

              {"id":"h1","kind":"chance","flavor":"straight","ours":false,"topic":"Science","emoji":"🔋","extras":["⚡","☀️"],"prompt":"Grid solar hits new monthly peak","short":"Grid solar peak","context":"Clear-sky outlook.","answer":64},
              {"id":"h2","kind":"count","flavor":"count","ours":false,"topic":"Odd stuff","emoji":"🚗","extras":["🔌","🛣️"],"prompt":"Electric buses delivered this year","short":"Electric buses","context":"Fleet count.","answer":140,"max":250,"step":1},
              {"id":"h3","kind":"duo","flavor":"duo","ours":false,"topic":"Civic","emoji":"📚","extras":["🏛️","📖"],"prompt":"North vs South branch loan odds","short":"Branch loans","context":"Dual branch tracking.","parts":[{"label":"North","answer":40},{"label":"South","answer":60}]},
              {"id":"h4","kind":"chance","flavor":"straight","ours":false,"topic":"Science","emoji":"🌲","extras":["🦌","💧"],"prompt":"Reservoir fills above 75% by April","short":"Reservoir fill","context":"Watershed tracking.","answer":77},
              {"id":"h5","kind":"chance","flavor":"straight","ours":false,"topic":"Odd stuff","emoji":"🌧️","extras":["☔","🌁"],"prompt":"Measurable rain recorded Friday","short":"Friday rain","context":"Coast 48h outlook.","answer":81}
            ]
          }
        }
        """
        return try JSONDecoder().decode(DailyGameEdition12619.self, from: Data(json.utf8))
    }

    // Card 12 (`count`, answer 140) guess 135; card 13 (`duo`, duoBase 101) encoded 42 * 101 + 58 = 4300.
    private let sampleAnswers: [Int?] = [0, 1, 0, 1, 0, 1, 0, 2, 0, 1, 64, 135, 4300, 77, 81]
    private let sampleStepTimes: [Int] = [14, 19, 27]

    nonisolated private static func makeSyncedGameStub(
        from payload: DailyGameSyncSavePayload15290,
        boardEntryIdOverride: Int?? = nil
    ) -> DailyGameSyncedGame15290 {
        DailyGameSyncedGame15290(
            id: 901,
            gameKind: payload.gameKind,
            dayPt: payload.dayPt,
            clientGameId: payload.clientGameId,
            editionCode: payload.editionCode,
            boardEntryId: boardEntryIdOverride ?? payload.boardEntryId,
            score: payload.score,
            correctCount: payload.correctCount,
            cardsCount: payload.cardsCount,
            avgMiss: payload.avgMiss,
            stepTimes: payload.stepTimes,
            completedAt: "2026-12-04T20:00:00Z"
        )
    }

    func testSignedInWebsiteFinishOpensThatResultAndBoardOnThePhone() async throws {
        let edition = try makeEditionIncludingDuoAndCount()
        let (defaults, suite) = makeDefaults()
        defer { defaults.removePersistentDomain(forName: suite) }
        let tracker = DailyGameReturnPing12619(defaults: defaults, endpointURLProvider: { nil }, deliveryAllowed: { false })
        let vm = DailyGameViewModel12619(loader: { edition }, tracker: tracker, runClockLoop: false)
        let day = edition.pack.id
        let date = try XCTUnwrap(ISO8601DateFormatter().date(from: "\(day)T20:00:00Z"))
        let sample = DailyGameAccountSyncBuilder15290.buildDailyPayload(
            pack: edition.pack, answers: sampleAnswers, stepTimes: sampleStepTimes,
            boardEntryId: 77, groupCode: "friends123", source: "live"
        )
        let encoder = JSONEncoder()
        encoder.keyEncodingStrategy = .convertToSnakeCase
        var webGame = try XCTUnwrap(JSONSerialization.jsonObject(with: encoder.encode(sample)) as? [String: Any])
        webGame["client_game_id"] = "web-daily-\(day)"
        WebFinishOrigin.reply = try JSONSerialization.data(withJSONObject: ["daily_game": webGame, "daily_streak": 2])
        let configuration = URLSessionConfiguration.ephemeral
        configuration.protocolClasses = [WebFinishOrigin.self]
        let api = APIClient(session: URLSession(configuration: configuration))
        await api.setAuthTokenProvider { "fixture-session" }

        await vm.refreshForPlayDoor(accountUserID: "fixture-account", date: date, api: api)
        guard vm.phase == .finished else { return XCTFail("The iPhone offered a new game after the account had finished.") }
        XCTAssertTrue(vm.hasCompletedTodayOnDevice(date: date))
        XCTAssertEqual(vm.answers, sampleAnswers)
        XCTAssertEqual(vm.stepTimes, sampleStepTimes)
        XCTAssertEqual(vm.totalPoints, sample.score)
        XCTAssertEqual(vm.currentStreak, 2)
        #if canImport(UIKit)
        let boardRead = expectation(description: "Read the web finisher's original public board entry")
        let groupRead = expectation(description: "Read the original group on the same day")
        let publicBoard = DailyGamePublicBoardViewModel12619 { requestedDay, _, _, entryId in
            if requestedDay == day && entryId == 77 { boardRead.fulfill() }
            throw URLError(.notConnectedToInternet)
        }
        let groupBoard = DailyGameGroupBoardViewModel12619(loader: { code, requestedDay in
            if code == "friends123" && requestedDay == day { groupRead.fulfill() }
            throw URLError(.notConnectedToInternet)
        })
        let screen = DailyGameView12619(vm: vm, isSignedIn: true, accountUserId: "fixture-account",
                                        groupBoardVM: groupBoard, publicBoardVM: publicBoard)
        let host = hostForMeasurement(screen, at: .large)
        let scene = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first
        let window = scene.map { UIWindow(windowScene: $0) } ?? UIWindow(frame: CGRect(x: 0, y: 0, width: 390, height: 844))
        window.rootViewController = host
        window.makeKeyAndVisible()
        await fulfillment(of: [boardRead, groupRead], timeout: 5)
        window.isHidden = true
        window.rootViewController = nil
        #endif
        XCTAssertNil(tracker.loadLocalCompletion(for: day), "An account result must not be copied into guest history.")

        await vm.refreshForPlayDoor(accountUserID: nil, date: date, api: api)
        XCTAssertFalse(vm.hasCompletedTodayOnDevice(date: date))
    }

    func testPayloadEncodesExactGuessSyncServerContractWithNoExtraFields() throws {
        let edition = try makeEditionIncludingDuoAndCount()
        let payload = DailyGameAccountSyncBuilder15290.buildDailyPayload(
            pack: edition.pack,
            dayPT: edition.day,
            answers: sampleAnswers,
            stepTimes: sampleStepTimes,
            boardEntryId: 77,
            groupCode: "harbor123",
            source: "live"
        )

        let encoder = JSONEncoder()
        encoder.keyEncodingStrategy = .convertToSnakeCase
        let data = try encoder.encode(payload)
        let rawObj = try XCTUnwrap(JSONSerialization.jsonObject(with: data) as? [String: Any])

        // Backend `GuessUserGameSaveIn` uses `ConfigDict(extra="forbid")`.
        let allowedGameKeys: Set<String> = [
            "game_kind", "day_pt", "client_game_id", "edition_code", "board_entry_id",
            "score", "correct_count", "cards_count", "avg_miss", "step_times",
            "meta_json", "completed_at", "answers",
        ]
        XCTAssertTrue(Set(rawObj.keys).isSubset(of: allowedGameKeys), "Unexpected keys: \(rawObj.keys)")
        XCTAssertEqual(rawObj["game_kind"] as? String, "daily")
        XCTAssertEqual(rawObj["day_pt"] as? String, "2026-12-04")
        XCTAssertEqual(rawObj["client_game_id"] as? String, "ios-daily-2026-12-04")
        XCTAssertEqual(rawObj["edition_code"] as? String, "4M")
        XCTAssertEqual(rawObj["board_entry_id"] as? Int, 77)
        XCTAssertEqual(rawObj["cards_count"] as? Int, 15)

        let meta = try XCTUnwrap(rawObj["meta_json"] as? [String: Any])
        XCTAssertEqual(meta["source"] as? String, "live")
        XCTAssertEqual(meta["group_code"] as? String, "harbor123")
        let overrides = try XCTUnwrap(meta["raw_guess_overrides"] as? [String: Int])
        XCTAssertEqual(overrides["11"], 135)
        XCTAssertEqual(overrides["12"], 4300)

        let rawAnswers = try XCTUnwrap(rawObj["answers"] as? [[String: Any]])
        XCTAssertEqual(rawAnswers.count, 15)
        let allowedAnswerKeys: Set<String> = [
            "card_index", "card_id", "card_kind", "market_id", "outcome_id", "topic",
            "categories_snapshot", "guess_value", "answer_value", "abs_error",
            "signed_bias", "is_correct", "points", "answered_at",
        ]
        for row in rawAnswers {
            XCTAssertTrue(Set(row.keys).isSubset(of: allowedAnswerKeys))
            let gv = try XCTUnwrap(row["guess_value"] as? Int)
            let av = try XCTUnwrap(row["answer_value"] as? Int)
            XCTAssertTrue((0...100).contains(gv))
            XCTAssertTrue((0...100).contains(av))
        }
        XCTAssertEqual(rawAnswers[0]["market_id"] as? Int, 101)
        XCTAssertEqual(rawAnswers[1]["market_id"] as? Int, 202)
        XCTAssertEqual(rawAnswers[2]["market_id"] as? Int, 303)
        XCTAssertNil(rawAnswers[3]["market_id"])
    }

    func testRejectedSaveReloadAndReconnectEndWithSingleAcknowledgedGame() async throws {
        struct ServerRejectedError: Error {}
        final class Recorder: @unchecked Sendable {
            private let lock = NSLock()
            var shouldFail = true
            var sentClientIds: [String] = []

            func recordAndMaybeFail(_ payload: DailyGameSyncSavePayload15290) throws {
                lock.lock()
                defer { lock.unlock() }
                sentClientIds.append(payload.clientGameId)
                if shouldFail { throw ServerRejectedError() }
            }

            func setFail(_ fail: Bool) {
                lock.lock()
                defer { lock.unlock() }
                shouldFail = fail
            }

            func clientIds() -> [String] {
                lock.lock()
                defer { lock.unlock() }
                return sentClientIds
            }
        }

        let (defaults, suite) = makeDefaults()
        defer { defaults.removePersistentDomain(forName: suite) }

        let edition = try makeEditionIncludingDuoAndCount()
        let payload = DailyGameAccountSyncBuilder15290.buildDailyPayload(
            pack: edition.pack,
            dayPT: "2026-12-04",
            answers: sampleAnswers,
            stepTimes: sampleStepTimes,
            source: "live"
        )
        let store = DailyGameAccountSyncStore15290(defaults: defaults)
        let recorder = Recorder()

        let controller1 = DailyGameAccountSyncController15290(
            store: store,
            saveHandler: { p in
                try recorder.recordAndMaybeFail(p)
                return DailyGameSyncSaveResponse15290(status: "saved", game: Self.makeSyncedGameStub(from: p))
            }
        )

        controller1.saveFinishedDaily(payload: payload, isSignedIn: true, userId: "user-42")
        for _ in 0..<30 where controller1.state == .saving {
            try await Task.sleep(nanoseconds: 20_000_000)
        }
        XCTAssertEqual(controller1.state, .failed)
        XCTAssertEqual(store.loadPending(userId: "user-42").map(\.clientGameId), ["ios-daily-2026-12-04"])
        XCTAssertFalse(store.hasCarriedIn(dayPT: "2026-12-04", userId: "user-42"))

        // Simulated reload: fresh controller reads persisted pending item cleanly as `.failed`.
        let controller2 = DailyGameAccountSyncController15290(
            store: store,
            saveHandler: { p in
                try recorder.recordAndMaybeFail(p)
                return DailyGameSyncSaveResponse15290(status: "already_saved", game: Self.makeSyncedGameStub(from: p))
            }
        )
        controller2.restorePendingState(dayPT: "2026-12-04", isSignedIn: true, userId: "user-42")
        XCTAssertEqual(controller2.state, .failed)

        // Simulated reconnect flush: succeeds once with exact same `client_game_id`.
        recorder.setFail(false)
        controller2.flushPendingIfNeeded(isSignedIn: true, userId: "user-42")
        for _ in 0..<30 where controller2.state == .saving {
            try await Task.sleep(nanoseconds: 20_000_000)
        }

        XCTAssertEqual(controller2.state, .saved)
        XCTAssertTrue(store.loadPending(userId: "user-42").isEmpty)
        XCTAssertTrue(store.hasCarriedIn(dayPT: "2026-12-04", userId: "user-42"))
        XCTAssertEqual(recorder.clientIds(), ["ios-daily-2026-12-04", "ios-daily-2026-12-04"])

        // Extra flush after acknowledgment makes zero additional network calls.
        controller2.flushPendingIfNeeded(isSignedIn: true, userId: "user-42")
        try await Task.sleep(nanoseconds: 30_000_000)
        XCTAssertEqual(recorder.clientIds().count, 2)
    }

    func testManualRetryAfterFailedSaveSendsSameClientGameIdAndClearsPending() async throws {
        struct NetworkDownError: Error {}
        final class RetryRecorder: @unchecked Sendable {
            private let lock = NSLock()
            var attempts = 0
            var failFirst = true
            var ids: [String] = []

            func record(_ payload: DailyGameSyncSavePayload15290) throws {
                lock.lock()
                defer { lock.unlock() }
                attempts += 1
                ids.append(payload.clientGameId)
                if failFirst && attempts == 1 { throw NetworkDownError() }
            }

            func summary() -> (Int, [String]) {
                lock.lock()
                defer { lock.unlock() }
                return (attempts, ids)
            }
        }

        let (defaults, suite) = makeDefaults()
        defer { defaults.removePersistentDomain(forName: suite) }

        let edition = try makeEditionIncludingDuoAndCount()
        let payload = DailyGameAccountSyncBuilder15290.buildDailyPayload(
            pack: edition.pack,
            dayPT: "2026-12-04",
            answers: sampleAnswers,
            stepTimes: sampleStepTimes,
            source: "live"
        )
        let store = DailyGameAccountSyncStore15290(defaults: defaults)
        let recorder = RetryRecorder()
        let controller = DailyGameAccountSyncController15290(
            store: store,
            saveHandler: { p in
                try recorder.record(p)
                return DailyGameSyncSaveResponse15290(status: "saved", game: Self.makeSyncedGameStub(from: p))
            }
        )

        controller.saveFinishedDaily(payload: payload, isSignedIn: true, userId: "user-7")
        for _ in 0..<30 where controller.state == .saving {
            try await Task.sleep(nanoseconds: 20_000_000)
        }
        XCTAssertEqual(controller.state, .failed)

        controller.flushPendingIfNeeded(isSignedIn: true, userId: "user-7")
        for _ in 0..<30 where controller.state == .saving {
            try await Task.sleep(nanoseconds: 20_000_000)
        }
        let (attempts, ids) = recorder.summary()
        XCTAssertEqual(attempts, 2)
        XCTAssertEqual(ids, ["ios-daily-2026-12-04", "ios-daily-2026-12-04"])
        XCTAssertEqual(controller.state, .saved)
        XCTAssertTrue(store.loadPending(userId: "user-7").isEmpty)
    }

    func testSignedOutFinishFollowedBySignInCarriesInOnce() async throws {
        final class CarryInRecorder: @unchecked Sendable {
            private let lock = NSLock()
            var saveCalls = 0
            var carryInPayloads: [[DailyGameSyncSavePayload15290]] = []

            func recordSave() {
                lock.lock()
                defer { lock.unlock() }
                saveCalls += 1
            }

            func recordCarryIn(_ games: [DailyGameSyncSavePayload15290]) {
                lock.lock()
                defer { lock.unlock() }
                carryInPayloads.append(games)
            }

            func stats() -> (Int, [[DailyGameSyncSavePayload15290]]) {
                lock.lock()
                defer { lock.unlock() }
                return (saveCalls, carryInPayloads)
            }
        }

        let (defaults, suite) = makeDefaults()
        defer { defaults.removePersistentDomain(forName: suite) }

        let edition = try makeEditionIncludingDuoAndCount()
        let livePayload = DailyGameAccountSyncBuilder15290.buildDailyPayload(
            pack: edition.pack,
            dayPT: "2026-12-04",
            answers: sampleAnswers,
            stepTimes: sampleStepTimes,
            source: "live"
        )
        let devicePayload = DailyGameAccountSyncBuilder15290.buildDailyPayload(
            pack: edition.pack,
            dayPT: "2026-12-04",
            answers: sampleAnswers,
            stepTimes: sampleStepTimes,
            source: "device"
        )
        let store = DailyGameAccountSyncStore15290(defaults: defaults)
        let recorder = CarryInRecorder()

        let controller = DailyGameAccountSyncController15290(
            store: store,
            saveHandler: { p in
                recorder.recordSave()
                return DailyGameSyncSaveResponse15290(status: "saved", game: Self.makeSyncedGameStub(from: p))
            },
            carryInHandler: { games in
                recorder.recordCarryIn(games)
                return DailyGameSyncCarryInResponse15290(
                    savedCount: games.count,
                    alreadySavedCount: 0,
                    keptExistingDailyCount: 0,
                    results: games.map { g in
                        DailyGameCarryInResultItem15290(
                            status: "saved",
                            clientGameId: g.clientGameId,
                            gameKind: g.gameKind,
                            dayPt: g.dayPt,
                            game: Self.makeSyncedGameStub(from: g)
                        )
                    }
                )
            }
        )

        // 1. Signed-out finish makes zero calls and queues nothing.
        controller.saveFinishedDaily(payload: livePayload, isSignedIn: false, userId: nil)
        try await Task.sleep(nanoseconds: 30_000_000)
        XCTAssertEqual(controller.state, .idle)
        XCTAssertEqual(recorder.stats().0, 0)
        XCTAssertEqual(recorder.stats().1.count, 0)

        // 2. Player signs in -> carries in once with `source == "device"`.
        controller.carryInIfNeeded(payload: devicePayload, isSignedIn: true, userId: "user-99")
        for _ in 0..<30 where controller.state == .saving {
            try await Task.sleep(nanoseconds: 20_000_000)
        }
        XCTAssertEqual(controller.state, .saved)
        XCTAssertEqual(recorder.stats().1.count, 1)
        XCTAssertEqual(recorder.stats().1.first?.first?.metaJson.source, "device")
        XCTAssertEqual(recorder.stats().1.first?.first?.clientGameId, "ios-daily-2026-12-04")

        // 3. Repeat sign-in / reopen does not carry in twice.
        controller.carryInIfNeeded(payload: devicePayload, isSignedIn: true, userId: "user-99")
        try await Task.sleep(nanoseconds: 30_000_000)
        XCTAssertEqual(recorder.stats().0, 0)
        XCTAssertEqual(recorder.stats().1.count, 1)
    }

    func testSignedOutPlayerMakesNoSyncCallsAndQueuesNothing() async throws {
        let (defaults, suite) = makeDefaults()
        defer { defaults.removePersistentDomain(forName: suite) }

        final class Flag: @unchecked Sendable {
            private let lock = NSLock()
            var called = false
            func mark() { lock.lock(); called = true; lock.unlock() }
            func wasCalled() -> Bool { lock.lock(); defer { lock.unlock() }; return called }
        }
        let flag = Flag()
        let edition = try makeEditionIncludingDuoAndCount()
        let payload = DailyGameAccountSyncBuilder15290.buildDailyPayload(
            pack: edition.pack,
            dayPT: "2026-12-04",
            answers: sampleAnswers,
            stepTimes: sampleStepTimes,
            source: "live"
        )
        let store = DailyGameAccountSyncStore15290(defaults: defaults)
        let controller = DailyGameAccountSyncController15290(
            store: store,
            saveHandler: { p in
                flag.mark()
                return DailyGameSyncSaveResponse15290(status: "saved", game: Self.makeSyncedGameStub(from: p))
            },
            carryInHandler: { _ in
                flag.mark()
                return DailyGameSyncCarryInResponse15290(savedCount: 0, alreadySavedCount: 0, keptExistingDailyCount: 0, results: [])
            }
        )

        controller.saveFinishedDaily(payload: payload, isSignedIn: false, userId: nil)
        controller.carryInIfNeeded(payload: payload, isSignedIn: false, userId: "ignored-when-signed-out")
        controller.flushPendingIfNeeded(isSignedIn: false, userId: "ignored-when-signed-out")
        try await Task.sleep(nanoseconds: 40_000_000)

        XCTAssertFalse(flag.wasCalled())
        XCTAssertEqual(controller.state, .idle)
        XCTAssertTrue(store.loadPending(userId: "ignored-when-signed-out").isEmpty)
    }

    #if canImport(UIKit)
    override class func setUp() { super.setUp(); setAutomation(true) }
    override class func tearDown() { setAutomation(false); super.tearDown() }

    private static func setAutomation(_ enabled: Bool) {
        guard let lib = dlopen("/usr/lib/libAccessibility.dylib", RTLD_NOW),
              let symbol = dlsym(lib, "_AXSSetAutomationEnabled") else { return }
        typealias SetEnabled = @convention(c) (Int32) -> Void
        unsafeBitCast(symbol, to: SetEnabled.self)(enabled ? 1 : 0)
    }

    private func exportDir() -> URL? {
        let env = ProcessInfo.processInfo.environment
        guard let raw = env["BUILDER_C_EXPORT_15290_DIR"] ?? env["TEST_RUNNER_BUILDER_C_EXPORT_15290_DIR"],
              !raw.isEmpty else {
            return nil
        }
        let url = URL(fileURLWithPath: raw, isDirectory: true)
        try? FileManager.default.createDirectory(at: url, withIntermediateDirectories: true)
        return url
    }

    func testResultCardShowsCall248NotSavedCopyAt390ptAndAX5WhenSyncFailed() throws {
        let (defaults, suite) = makeDefaults()
        defer { defaults.removePersistentDomain(forName: suite) }

        let edition = try makeEditionIncludingDuoAndCount()
        let tracker = DailyGameReturnPing12619(defaults: defaults, sender: nil)
        let store = DailyGameAccountSyncStore15290(defaults: defaults)
        let groupStore = DailyGameGroupStore12619(defaults: defaults)

        for (dynamicType, fileName) in [
            (DynamicTypeSize.large, "15290-result-not-saved-390.png"),
            (DynamicTypeSize.accessibility5, "15290-result-not-saved-ax5-390.png"),
        ] {
            let vm = DailyGameViewModel12619(
                loader: { edition },
                tracker: tracker,
                runClockLoop: false,
                todayDayPT: "2026-12-04"
            )
            vm.seedForTesting(edition, startAtIndex: 14, answers: sampleAnswers, phase: .finished)

            let syncController = DailyGameAccountSyncController15290(store: store)
            syncController.seedForTesting(state: .failed)

            let view = NavigationStack {
                DailyGameView12619(
                    vm: vm,
                    isSignedIn: true,
                    accountUserId: "42",
                    playerName: "Sam",
                    groupStore: groupStore,
                    accountSyncController: syncController
                )
            }
            .environment(\.followManager295A, FollowManager295A(defaults: defaults))
            .environment(\.colorScheme, .light)

            let bounds = CGRect(x: 0, y: 0, width: 390, height: dynamicType.isAccessibilitySize ? 1_100 : 844)
            let host = hostForMeasurement(view, at: dynamicType)
            host.overrideUserInterfaceStyle = UIUserInterfaceStyle.light
            host.view.frame = bounds
            let scene = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first
            let window: UIWindow = scene.map { UIWindow(windowScene: $0) } ?? UIWindow(frame: bounds)
            window.frame = bounds
            window.overrideUserInterfaceStyle = UIUserInterfaceStyle.light
            window.rootViewController = host
            window.isHidden = false
            window.makeKeyAndVisible()
            defer {
                window.isHidden = true
                window.rootViewController = nil
            }

            for _ in 0..<8 {
                host.view.setNeedsLayout()
                host.view.layoutIfNeeded()
                RunLoop.current.run(until: Date().addingTimeInterval(0.03))
            }

            let strings = DailyGameAXTreeCall227.strings(in: host).joined(separator: " ")
            XCTAssertTrue(
                strings.contains("You beat Pure Luck.") || strings.contains("Pure Luck wins. Ouch.") || strings.contains("You tied Pure Luck."),
                "Missing solo result heading: \(strings)"
            )
            XCTAssertTrue(
                strings.contains(DailyGameCopy12619.cardRatingNotSaved),
                "Expected Call 248 'Not saved. Tap again.' when signed-in save fails: \(strings)"
            )
            XCTAssertFalse(
                strings.contains(DailyGameCopy12619.keptOnPhoneNote),
                "Should replace guest keptOnPhoneNote with retry copy when signed-in save failed: \(strings)"
            )

            if let dir = exportDir() {
                let fmt = UIGraphicsImageRendererFormat(for: UITraitCollection(traitsFrom: [
                    UITraitCollection(displayScale: 2.0),
                    UITraitCollection(userInterfaceStyle: UIUserInterfaceStyle.light)
                ]))
                fmt.opaque = true
                let image = UIGraphicsImageRenderer(bounds: window.bounds, format: fmt).image { ctx in
                    UIColor.white.setFill()
                    ctx.fill(window.bounds)
                    if !window.drawHierarchy(in: window.bounds, afterScreenUpdates: true) {
                        window.layer.render(in: ctx.cgContext)
                    }
                }
                if let data = image.pngData() {
                    try data.write(to: dir.appendingPathComponent(fileName))
                }
            }
        }
    }

    func testSaveFinishedDailyResendsWhenBoardEntryIdArrivesAfterInitialIdlessSave() async throws {
        let (defaults, suite) = makeDefaults()
        defer { defaults.removePersistentDomain(forName: suite) }

        final class PayloadsRecorder: @unchecked Sendable {
            private let lock = NSLock()
            var received: [DailyGameSyncSavePayload15290] = []
            func append(_ p: DailyGameSyncSavePayload15290) { lock.lock(); received.append(p); lock.unlock() }
            func all() -> [DailyGameSyncSavePayload15290] { lock.lock(); defer { lock.unlock() }; return received }
        }

        let edition = try makeEditionIncludingDuoAndCount()
        let store = DailyGameAccountSyncStore15290(defaults: defaults)
        let recorder = PayloadsRecorder()
        let controller = DailyGameAccountSyncController15290(
            store: store,
            saveHandler: { payload in
                recorder.append(payload)
                return DailyGameSyncSaveResponse15290(status: "saved", game: Self.makeSyncedGameStub(from: payload))
            }
        )

        let idless = DailyGameAccountSyncBuilder15290.buildDailyPayload(
            pack: edition.pack,
            dayPT: "2026-12-04",
            answers: sampleAnswers,
            stepTimes: sampleStepTimes,
            boardEntryId: nil,
            groupCode: nil,
            source: "live"
        )
        controller.saveFinishedDaily(payload: idless, isSignedIn: true, userId: "user-42")
        for _ in 0..<30 where controller.state == .saving {
            try await Task.sleep(nanoseconds: 20_000_000)
        }
        XCTAssertEqual(controller.state, .saved)
        XCTAssertEqual(recorder.all().count, 1)
        XCTAssertNil(recorder.all().first?.boardEntryId)

        // Repeating the id-less save stays a no-op.
        controller.saveFinishedDaily(payload: idless, isSignedIn: true, userId: "user-42")
        try await Task.sleep(nanoseconds: 20_000_000)
        XCTAssertEqual(recorder.all().count, 1)

        // Once the board assigns entry_id, the controller must re-send with that id.
        let withEntryId = DailyGameAccountSyncBuilder15290.buildDailyPayload(
            pack: edition.pack,
            dayPT: "2026-12-04",
            answers: sampleAnswers,
            stepTimes: sampleStepTimes,
            boardEntryId: 901,
            groupCode: "grp15493",
            source: "live"
        )
        controller.saveFinishedDaily(payload: withEntryId, isSignedIn: true, userId: "user-42")
        for _ in 0..<30 where controller.state == .saving {
            try await Task.sleep(nanoseconds: 20_000_000)
        }
        XCTAssertEqual(controller.state, .saved)
        XCTAssertEqual(recorder.all().count, 2)
        XCTAssertEqual(recorder.all().last?.boardEntryId, 901)
        XCTAssertEqual(recorder.all().last?.metaJson.groupCode, "grp15493")

        // Sending the exact same entry_id again deduplicates cleanly.
        controller.saveFinishedDaily(payload: withEntryId, isSignedIn: true, userId: "user-42")
        try await Task.sleep(nanoseconds: 20_000_000)
        XCTAssertEqual(recorder.all().count, 2)
    }

    func testRestoredAccountGameOwnsItsGroupAndPublicRowsAt390pt() async throws {
        let (defaults, suite) = makeDefaults()
        defer { defaults.removePersistentDomain(forName: suite) }

        let edition = try makeEditionIncludingDuoAndCount()
        let tracker = DailyGameReturnPing12619(defaults: defaults, endpointURLProvider: { nil }, deliveryAllowed: { false })
        let day = edition.pack.id
        let date = try XCTUnwrap(ISO8601DateFormatter().date(from: "\(day)T20:00:00Z"))
        let ownSubmissionAnswers = DailyGameScoring12619.submissionAnswers(pack: edition.pack, answers: sampleAnswers)
        var rivalAnswers = ownSubmissionAnswers
        rivalAnswers[0] = (rivalAnswers[0] == 0 ? 1 : 0)

        // 1. Account restore with board_entry_id = 901 and own-name invite sender in groupStore.
        let vm = DailyGameViewModel12619(loader: { edition }, tracker: tracker, runClockLoop: false, todayDayPT: "2026-12-04")
        let sample = DailyGameAccountSyncBuilder15290.buildDailyPayload(
            pack: edition.pack,
            answers: sampleAnswers,
            stepTimes: sampleStepTimes,
            boardEntryId: 901,
            groupCode: "grp15493",
            source: "live"
        )
        let encoder = JSONEncoder()
        encoder.keyEncodingStrategy = .convertToSnakeCase
        var webGame = try XCTUnwrap(JSONSerialization.jsonObject(with: encoder.encode(sample)) as? [String: Any])
        webGame["client_game_id"] = "web-daily-\(day)"
        WebFinishOrigin.reply = try JSONSerialization.data(withJSONObject: ["daily_game": webGame, "daily_streak": 2])
        let configuration = URLSessionConfiguration.ephemeral
        configuration.protocolClasses = [WebFinishOrigin.self]
        let api = APIClient(session: URLSession(configuration: configuration))
        await api.setAuthTokenProvider { "fixture-session" }
        await vm.refreshForPlayDoor(accountUserID: "fixture-account", date: date, api: api)
        XCTAssertEqual(vm.phase, .finished)

        let groupStore = DailyGameGroupStore12619(defaults: defaults)
        groupStore.saveSenderNickname("Mara", forGroupCode: "grp15493")
        let groupResponse = DailyGameGroupBoardResponse12619(
            day: day,
            editionCode: "4M",
            groupCode: "grp15493",
            entries: [
                DailyGameGroupBoardEntry12619(entryId: 902, nickname: "Devon", answers: rivalAnswers, points: 165, totalTimeSeconds: 42),
                DailyGameGroupBoardEntry12619(entryId: 901, nickname: "Mara", answers: ownSubmissionAnswers, points: 152, totalTimeSeconds: 47),
            ]
        )
        let groupVM = DailyGameGroupBoardViewModel12619(loader: { _, _ in groupResponse }, submitter: { _, _ in groupResponse })
        await groupVM.load(groupCode: "grp15493", day: day)

        let mePublic = DailyGamePublicBoardEntry12619(entryId: 901, rank: 3, nickname: "Quiet Harbor", points: 152, totalTimeSeconds: 47)
        let publicResponse = DailyGamePublicBoardResponse12619(
            day: day,
            editionCode: "4M",
            totalCount: 3,
            page: 1,
            pageSize: 20,
            totalPages: 1,
            entries: [
                DailyGamePublicBoardEntry12619(entryId: 903, rank: 1, nickname: "Amber Pier", points: 170, totalTimeSeconds: 39),
                DailyGamePublicBoardEntry12619(entryId: 902, rank: 2, nickname: "Calm Beacon", points: 165, totalTimeSeconds: 42),
                mePublic,
            ],
            me: mePublic,
            pureLuck: DailyGamePublicBoardPureLuck12619(rank: 4, points: 100)
        )
        let pubVM = DailyGamePublicBoardViewModel12619(loader: { _, _, _, _ in publicResponse })
        await pubVM.load(day: day, page: 1, entryId: 901)

        let syncStore = DailyGameAccountSyncStore15290(defaults: defaults)
        let syncController = DailyGameAccountSyncController15290(store: syncStore)
        syncController.seedForTesting(state: .saved)

        let view = NavigationStack {
            DailyGameView12619(
                vm: vm,
                isSignedIn: true,
                accountUserId: "fixture-account",
                playerName: "Mara",
                groupBoardVM: groupVM,
                groupStore: groupStore,
                publicBoardVM: pubVM,
                accountSyncController: syncController,
                initialMoreDetailsExpanded15642: true
            )
        }
        .environment(\.followManager295A, FollowManager295A(defaults: defaults))
        .environment(\.colorScheme, .light)

        let bounds = CGRect(x: 0, y: 0, width: 390, height: 1950)
        let host = hostForMeasurement(view, at: .large)
        host.overrideUserInterfaceStyle = .light
        host.view.frame = bounds
        let scene = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first
        let window: UIWindow = scene.map { UIWindow(windowScene: $0) } ?? UIWindow(frame: bounds)
        window.frame = bounds
        window.overrideUserInterfaceStyle = .light
        window.rootViewController = host
        window.isHidden = false
        window.makeKeyAndVisible()

        for _ in 0..<8 {
            host.view.setNeedsLayout()
            host.view.layoutIfNeeded()
            RunLoop.current.run(until: Date().addingTimeInterval(0.03))
        }

        let strings = DailyGameAXTreeCall227.collectScrollAwareStrings(in: host)
        let flat = strings.joined(separator: " ")
        XCTAssertTrue(flat.contains("You"), "Restored player's group row must show 'You': \(flat)")
        XCTAssertFalse(flat.contains("Mara (You)"), "Reader row must say 'You', never 'Mara (You)': \(flat)")
        XCTAssertFalse(flat.contains("See how you and Mara did."), "Must never say 'See how you and <own name> did.': \(flat)")
        XCTAssertTrue(flat.contains(DailyGameCopy12619.postResultBoardSoloContext), "Expected solo board context line when sender matches own row: \(flat)")
        XCTAssertFalse(flat.contains("sent the link"), "Restored player's own row must not carry sender badge: \(flat)")
        XCTAssertEqual(strings.filter { $0 == "More row actions" }.count, 3, "Row menu must appear only on rival rows (Devon on group; Amber Pier and Calm Beacon on Everyone today), never on own rows: \(strings)")
        XCTAssertFalse(flat.contains("Quiet Harbor"), "Reader's own public board row must say 'You': \(flat)")

        window.isHidden = true
        window.rootViewController = nil

        // 2. Fallback: restored game has board_entry_id == nil, recovered uniquely by answers on the group board.
        let (defaults2, suite2) = makeDefaults()
        defer { defaults2.removePersistentDomain(forName: suite2) }
        let tracker2 = DailyGameReturnPing12619(defaults: defaults2, endpointURLProvider: { nil }, deliveryAllowed: { false })
        let vmNoId = DailyGameViewModel12619(loader: { edition }, tracker: tracker2, runClockLoop: false, todayDayPT: "2026-12-04")
        var idlessWebGame = try XCTUnwrap(JSONSerialization.jsonObject(with: encoder.encode(DailyGameAccountSyncBuilder15290.buildDailyPayload(
            pack: edition.pack,
            answers: sampleAnswers,
            stepTimes: sampleStepTimes,
            boardEntryId: nil,
            groupCode: "grp15493",
            source: "live"
        ))) as? [String: Any])
        idlessWebGame["client_game_id"] = "web-daily-\(day)"
        WebFinishOrigin.reply = try JSONSerialization.data(withJSONObject: ["daily_game": idlessWebGame, "daily_streak": 2])
        await vmNoId.refreshForPlayDoor(accountUserID: "fixture-account", date: date, api: api)
        XCTAssertEqual(vmNoId.phase, .finished)

        let pubResponseNoMe = DailyGamePublicBoardResponse12619(
            day: day,
            editionCode: "4M",
            totalCount: 2,
            page: 1,
            pageSize: 20,
            totalPages: 1,
            entries: [
                DailyGamePublicBoardEntry12619(entryId: 902, rank: 1, nickname: "Calm Beacon", points: 165, totalTimeSeconds: 42),
                DailyGamePublicBoardEntry12619(entryId: 901, rank: 2, nickname: "Quiet Harbor", points: 152, totalTimeSeconds: 47),
            ],
            me: nil,
            pureLuck: DailyGamePublicBoardPureLuck12619(rank: 3, points: 100)
        )
        let pubVM2 = DailyGamePublicBoardViewModel12619(loader: { _, _, _, _ in pubResponseNoMe })
        await pubVM2.load(day: day, page: 1, entryId: nil)

        let groupStore2 = DailyGameGroupStore12619(defaults: defaults2)
        groupStore2.saveSenderNickname("Mara", forGroupCode: "grp15493")
        let syncController2 = DailyGameAccountSyncController15290(store: DailyGameAccountSyncStore15290(defaults: defaults2))
        syncController2.seedForTesting(state: .saved)
        let host2 = hostForMeasurement(
            NavigationStack {
                DailyGameView12619(
                    vm: vmNoId,
                    isSignedIn: true,
                    accountUserId: "fixture-account",
                    playerName: "Mara",
                    groupBoardVM: groupVM,
                    groupStore: groupStore2,
                    publicBoardVM: pubVM2,
                    accountSyncController: syncController2
                )
            }
            .environment(\.followManager295A, FollowManager295A(defaults: defaults2))
            .environment(\.colorScheme, .light),
            at: .large
        )
        host2.view.frame = bounds
        let win2 = scene.map { UIWindow(windowScene: $0) } ?? UIWindow(frame: bounds)
        win2.frame = bounds
        win2.rootViewController = host2
        win2.isHidden = false
        win2.makeKeyAndVisible()
        defer { win2.isHidden = true; win2.rootViewController = nil }
        for _ in 0..<8 {
            host2.view.setNeedsLayout()
            host2.view.layoutIfNeeded()
            RunLoop.current.run(until: Date().addingTimeInterval(0.03))
        }
        let strings2 = DailyGameAXTreeCall227.strings(in: host2)
        let flat2 = strings2.joined(separator: " ")
        XCTAssertTrue(flat2.contains("You"), "Recovered row without board_entry_id must show 'You': \(flat2)")
        XCTAssertFalse(flat2.contains("Mara (You)"), "Recovered row must say 'You', never 'Mara (You)': \(flat2)")
        XCTAssertFalse(flat2.contains("See how you and Mara did."), "Recovered row must not say 'See how you and Mara did.': \(flat2)")
        XCTAssertEqual(strings2.filter { $0 == "More row actions" }.count, 1, "Recovered row must suppress Report menu on Mara: \(strings2)")
    }

    func testRestoredAccountGameWithMissingBoardEntryIdDoesNotClaimRivalWithIdenticalPicks() async throws {
        let (defaults, suite) = makeDefaults()
        defer { defaults.removePersistentDomain(forName: suite) }

        let edition = try makeEditionIncludingDuoAndCount()
        let tracker = DailyGameReturnPing12619(defaults: defaults, endpointURLProvider: { nil }, deliveryAllowed: { false })
        let day = edition.pack.id
        let date = try XCTUnwrap(ISO8601DateFormatter().date(from: "\(day)T20:00:00Z"))
        let ownPicks = DailyGameScoring12619.submissionAnswers(pack: edition.pack, answers: sampleAnswers)
        var otherPicks = ownPicks
        otherPicks[0] = (otherPicks[0] == 0 ? 1 : 0)

        let vm = DailyGameViewModel12619(loader: { edition }, tracker: tracker, runClockLoop: false, todayDayPT: "2026-12-04")
        let sample = DailyGameAccountSyncBuilder15290.buildDailyPayload(
            pack: edition.pack,
            answers: sampleAnswers,
            stepTimes: sampleStepTimes,
            boardEntryId: 901,
            groupCode: "grp15493",
            source: "live"
        )
        let encoder = JSONEncoder()
        encoder.keyEncodingStrategy = .convertToSnakeCase
        var webGame = try XCTUnwrap(JSONSerialization.jsonObject(with: encoder.encode(sample)) as? [String: Any])
        webGame["client_game_id"] = "web-daily-\(day)"
        WebFinishOrigin.reply = try JSONSerialization.data(withJSONObject: ["daily_game": webGame, "daily_streak": 1])
        let configuration = URLSessionConfiguration.ephemeral
        configuration.protocolClasses = [WebFinishOrigin.self]
        let api = APIClient(session: URLSession(configuration: configuration))
        await api.setAuthTokenProvider { "fixture-session" }
        await vm.refreshForPlayDoor(accountUserID: "fixture-account", date: date, api: api)
        XCTAssertEqual(vm.phase, .finished)
        XCTAssertEqual(vm.restoredAccountGame?.boardEntryId, 901)

        // Different group board without entryId 901, where a rival ("Mara" with identical picks!) exists.
        let rivalResponse = DailyGameGroupBoardResponse12619(
            day: day,
            editionCode: "4M",
            groupCode: "other1549",
            entries: [
                DailyGameGroupBoardEntry12619(entryId: 999, nickname: "Mara", answers: ownPicks, points: 152, totalTimeSeconds: 47),
                DailyGameGroupBoardEntry12619(entryId: 998, nickname: "Devon", answers: otherPicks, points: 165, totalTimeSeconds: 42),
            ]
        )
        let groupVM = DailyGameGroupBoardViewModel12619(
            loader: { _, _ in rivalResponse },
            submitter: { _, _ in rivalResponse }
        )
        await groupVM.load(groupCode: "other1549", day: day)

        let groupStore = DailyGameGroupStore12619(defaults: defaults)
        groupStore.saveKeptGroupCode("other1549")
        groupStore.saveSenderNickname("Mara", forGroupCode: "other1549")

        let publicResponse = DailyGamePublicBoardResponse12619(
            day: day,
            editionCode: "4M",
            totalCount: 1,
            page: 1,
            pageSize: 20,
            totalPages: 1,
            entries: [
                DailyGamePublicBoardEntry12619(entryId: 998, rank: 1, nickname: "Calm Beacon", points: 165, totalTimeSeconds: 42),
            ],
            me: nil,
            pureLuck: DailyGamePublicBoardPureLuck12619(rank: 2, points: 100)
        )
        let pubVM = DailyGamePublicBoardViewModel12619(loader: { _, _, _, _ in publicResponse })
        await pubVM.load(day: day, page: 1, entryId: 901)

        let syncController = DailyGameAccountSyncController15290(store: DailyGameAccountSyncStore15290(defaults: defaults))
        syncController.seedForTesting(state: .saved)

        let host = hostForMeasurement(
            NavigationStack {
                DailyGameView12619(
                    vm: vm,
                    isSignedIn: true,
                    accountUserId: "fixture-account",
                    playerName: "Mara",
                    groupBoardVM: groupVM,
                    groupStore: groupStore,
                    publicBoardVM: pubVM,
                    accountSyncController: syncController
                )
            }
            .environment(\.followManager295A, FollowManager295A(defaults: defaults))
            .environment(\.colorScheme, .light),
            at: .large
        )
        let bounds = CGRect(x: 0, y: 0, width: 390, height: 1500)
        host.view.frame = bounds
        let scene = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first
        let window = scene.map { UIWindow(windowScene: $0) } ?? UIWindow(frame: bounds)
        window.frame = bounds
        window.rootViewController = host
        window.isHidden = false
        window.makeKeyAndVisible()
        defer { window.isHidden = true; window.rootViewController = nil }
        for _ in 0..<8 {
            host.view.setNeedsLayout()
            host.view.layoutIfNeeded()
            RunLoop.current.run(until: Date().addingTimeInterval(0.03))
        }

        let strings = DailyGameAXTreeCall227.collectScrollAwareStrings(in: host)
        let flat = strings.joined(separator: " ")
        XCTAssertFalse(flat.contains("(You)"), "Must never mark rival as (You) when authoritative boardEntryId 901 is absent: \(flat)")
        XCTAssertFalse(flat.contains("Your score is on today's board."), "Must not claim own row is on a board lacking entryId 901: \(flat)")
        XCTAssertEqual(strings.filter { $0 == "More row actions" }.count, 2, "Devon and rival Mara must both offer Report row menu on group board: \(strings)")
    }

    func testSaveFinishedDailyDoesNotResendWhenServerKeepsDifferentBoardEntryId() async throws {
        let (defaults, suite) = makeDefaults()
        defer { defaults.removePersistentDomain(forName: suite) }

        final class Counter: @unchecked Sendable {
            private let lock = NSLock()
            var count = 0
            func next() -> Int { lock.lock(); defer { lock.unlock() }; count += 1; return count }
            func value() -> Int { lock.lock(); defer { lock.unlock() }; return count }
        }

        let edition = try makeEditionIncludingDuoAndCount()
        let store = DailyGameAccountSyncStore15290(defaults: defaults)
        let counter = Counter()
        let controller = DailyGameAccountSyncController15290(
            store: store,
            saveHandler: { payload in
                let call = counter.next()
                // Call 1 (initial id-less save) & Call 2 (older server before backfill): server returns boardEntryId = nil.
                // Call 3 (server confirms existing boardEntryId 500): stops subsequent resends.
                let confirmedId: Int? = call <= 2 ? nil : 500
                return DailyGameSyncSaveResponse15290(
                    status: "saved",
                    game: Self.makeSyncedGameStub(from: payload, boardEntryIdOverride: .some(confirmedId))
                )
            }
        )

        let idlessPayload = DailyGameAccountSyncBuilder15290.buildDailyPayload(
            pack: edition.pack,
            dayPT: "2026-12-04",
            answers: sampleAnswers,
            stepTimes: sampleStepTimes,
            boardEntryId: nil,
            groupCode: nil,
            source: "live"
        )
        controller.saveFinishedDaily(payload: idlessPayload, isSignedIn: true, userId: "user-1")
        for _ in 0..<30 where controller.state == .saving {
            try await Task.sleep(nanoseconds: 20_000_000)
        }
        XCTAssertEqual(controller.state, .saved)
        XCTAssertEqual(counter.value(), 1)

        let withEntryId901 = DailyGameAccountSyncBuilder15290.buildDailyPayload(
            pack: edition.pack,
            dayPT: "2026-12-04",
            answers: sampleAnswers,
            stepTimes: sampleStepTimes,
            boardEntryId: 901,
            groupCode: "grp1",
            source: "live"
        )
        // Call 2: server still returns nil -> backfill must stay armed and retry on Call 3!
        controller.saveFinishedDaily(payload: withEntryId901, isSignedIn: true, userId: "user-1")
        for _ in 0..<30 where controller.state == .saving {
            try await Task.sleep(nanoseconds: 20_000_000)
        }
        XCTAssertEqual(controller.state, .saved)
        XCTAssertEqual(counter.value(), 2)

        // Call 3: retries because call 2's server reply did not confirm any boardEntryId; server confirms 500.
        controller.saveFinishedDaily(payload: withEntryId901, isSignedIn: true, userId: "user-1")
        for _ in 0..<30 where controller.state == .saving {
            try await Task.sleep(nanoseconds: 20_000_000)
        }
        XCTAssertEqual(controller.state, .saved)
        XCTAssertEqual(counter.value(), 3)

        // Subsequent calls after server confirmed 500 must not re-send in a loop.
        controller.saveFinishedDaily(payload: withEntryId901, isSignedIn: true, userId: "user-1")
        try await Task.sleep(nanoseconds: 50_000_000)
        XCTAssertEqual(counter.value(), 3)

        let withServerEntryId500 = DailyGameAccountSyncBuilder15290.buildDailyPayload(
            pack: edition.pack,
            dayPT: "2026-12-04",
            answers: sampleAnswers,
            stepTimes: sampleStepTimes,
            boardEntryId: 500,
            groupCode: "grp1",
            source: "live"
        )
        controller.saveFinishedDaily(payload: withServerEntryId500, isSignedIn: true, userId: "user-1")
        try await Task.sleep(nanoseconds: 50_000_000)
        XCTAssertEqual(counter.value(), 3)
    }
    #endif
}

private nonisolated final class WebFinishOrigin: URLProtocol, @unchecked Sendable {
    nonisolated(unsafe) static var reply = Data()
    override class func canInit(with request: URLRequest) -> Bool { true }
    override class func canonicalRequest(for request: URLRequest) -> URLRequest { request }
    override func startLoading() {
        let query = URLComponents(url: request.url!, resolvingAgainstBaseURL: false)?.queryItems ?? []
        let correct = request.httpMethod == "GET" && request.url?.path == "/api/guess/me/games"
            && request.value(forHTTPHeaderField: "Authorization") == "Bearer fixture-session"
            && query.contains(URLQueryItem(name: "include_answers", value: "true"))
            && query.contains(URLQueryItem(name: "day", value: "2026-12-04"))
        let response = HTTPURLResponse(url: request.url!, statusCode: correct ? 200 : 400, httpVersion: nil, headerFields: nil)!
        client?.urlProtocol(self, didReceive: response, cacheStoragePolicy: .notAllowed)
        client?.urlProtocol(self, didLoad: Self.reply)
        client?.urlProtocolDidFinishLoading(self)
    }
    override func stopLoading() {}
}
