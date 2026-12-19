import Foundation
import XCTest
@testable import Bain_Luck

@MainActor
final class DailyGameBoardAutoSenderCall211Tests: XCTestCase {
    private var createdSuiteNames: [String] = []

    override func tearDown() {
        for suite in createdSuiteNames {
            UserDefaults(suiteName: suite)?.removePersistentDomain(forName: suite)
        }
        createdSuiteNames.removeAll()
        super.tearDown()
    }

    private func makeIsolatedStore() -> DailyGameGroupStore12619 {
        let suite = "Call211Group.\(UUID().uuidString)"
        createdSuiteNames.append(suite)
        let defaults = UserDefaults(suiteName: suite)!
        defaults.removePersistentDomain(forName: suite)
        return DailyGameGroupStore12619(defaults: defaults)
    }

    private func makeIsolatedTracker() -> DailyGameReturnPing12619 {
        let suite = "Call211Tracker.\(UUID().uuidString)"
        createdSuiteNames.append(suite)
        let defaults = UserDefaults(suiteName: suite)!
        defaults.removePersistentDomain(forName: suite)
        return DailyGameReturnPing12619(defaults: defaults, deliveryAllowed: { false })
    }

    private func makeThreeCardPack(coinTaps: [Int?]? = [1, 0, nil]) -> DailyGamePack12619 {
        DailyGamePack12619(
            id: "2026-12-08",
            code: "2026-12-08",
            asOf: "2026-12-08T08:00:00Z",
            perRound: 1,
            steps: [
                DailyGameStepInfo12619(name: "Easy", how: "Pick"),
                DailyGameStepInfo12619(name: "Medium", how: "Pick"),
                DailyGameStepInfo12619(name: "Hard", how: "Slide"),
            ],
            coinTaps: coinTaps,
            topics: ["Sports", "News", "Tech"],
            cards: [
                DailyGameCard12619(
                    id: "c1",
                    kind: .side,
                    topic: "Sports",
                    emoji: "🏀",
                    prompt: "Card 1",
                    short: "C1",
                    context: "Ctx",
                    answer: 0,
                    tapOptions: [
                        DailyGameTapOption12619(label: "A", short: "A", emoji: nil, percent: 60),
                        DailyGameTapOption12619(label: "B", short: "B", emoji: nil, percent: 40),
                    ]
                ),
                DailyGameCard12619(
                    id: "c2",
                    kind: .side,
                    topic: "News",
                    emoji: "🗞️",
                    prompt: "Card 2",
                    short: "C2",
                    context: "Ctx",
                    answer: 1,
                    tapOptions: [
                        DailyGameTapOption12619(label: "Yes", short: "Yes", emoji: nil, percent: 55),
                        DailyGameTapOption12619(label: "No", short: "No", emoji: nil, percent: 45),
                    ]
                ),
                DailyGameCard12619(
                    id: "c3",
                    kind: .chance,
                    topic: "Tech",
                    emoji: "💻",
                    prompt: "Card 3",
                    short: "C3",
                    context: "Ctx",
                    answer: 64
                ),
            ]
        )
    }

    private final class SendRecorder: @unchecked Sendable {
        var calls: [(groupCode: String, submission: DailyGameGroupEntrySubmission12619)] = []
    }

    func testGuestSoloFinishSubmitsOnceWithGeneratedPlayerNameAndDeduplicatesSecondCall() async {
        let store = makeIsolatedStore()
        let tracker = makeIsolatedTracker()
        let recorder = SendRecorder()

        let sender = DailyGameBoardAutoSenderCall211(
            store: store,
            tracker: tracker,
            submitter: { groupCode, submission in
                recorder.calls.append((groupCode, submission))
                return DailyGameGroupBoardResponse12619(
                    day: submission.day ?? "2026-12-08",
                    editionCode: "2026-12-08",
                    groupCode: groupCode,
                    entries: [
                        DailyGameGroupBoardEntry12619(
                            entryId: 401,
                            nickname: submission.nickname,
                            answers: submission.answers,
                            stepTimes: submission.stepTimes,
                            points: 180,
                            totalTimeSeconds: 45
                        )
                    ]
                )
            },
            codeGenerator: { "solo1234ab" },
            playerNumberGenerator: { 4242 }
        )

        let first = await sender.sendFinishedGame(
            dayPT: "2026-12-08",
            answers: [0, 1, 64],
            stepTimes: [12, 15, 18]
        )
        XCTAssertEqual(first, .sent(groupCode: "solo1234ab", nickname: "Player 4242", entryId: 401))
        XCTAssertEqual(recorder.calls.count, 1)
        XCTAssertEqual(recorder.calls.first?.submission.nickname, "Player 4242")
        XCTAssertTrue(store.hasSubmitted(groupCode: "solo1234ab", dayPT: "2026-12-08"))

        let second = await sender.sendFinishedGame(
            dayPT: "2026-12-08",
            answers: [0, 1, 64],
            stepTimes: [12, 15, 18]
        )
        XCTAssertEqual(second, .alreadySent(groupCode: "solo1234ab", nickname: "Player 4242"))
        XCTAssertEqual(recorder.calls.count, 1)
    }

    func testExplicitPlayerNameIsUsedAndSavedWhileLiteralYouFallsBackToPlayerNumber() async {
        let store = makeIsolatedStore()
        let tracker = makeIsolatedTracker()
        let recorder = SendRecorder()

        let sender = DailyGameBoardAutoSenderCall211(
            store: store,
            tracker: tracker,
            submitter: { groupCode, submission in
                recorder.calls.append((groupCode, submission))
                return DailyGameGroupBoardResponse12619(
                    day: "2026-12-08",
                    editionCode: "2026-12-08",
                    groupCode: groupCode,
                    entries: [
                        DailyGameGroupBoardEntry12619(
                            entryId: 501,
                            nickname: submission.nickname,
                            points: 200,
                            totalTimeSeconds: 30
                        )
                    ]
                )
            },
            codeGenerator: { "board5678cd" },
            playerNumberGenerator: { 7777 }
        )

        let namedResult = await sender.sendFinishedGame(
            dayPT: "2026-12-08",
            answers: [0, 1, 64],
            stepTimes: [10, 10, 10],
            preferredNickname: "Taylor"
        )
        XCTAssertEqual(namedResult, .sent(groupCode: "board5678cd", nickname: "Taylor", entryId: 501))
        XCTAssertEqual(store.boardName, "Taylor")

        let youStore = makeIsolatedStore()
        let youSender = DailyGameBoardAutoSenderCall211(
            store: youStore,
            tracker: makeIsolatedTracker(),
            submitter: { groupCode, submission in
                DailyGameGroupBoardResponse12619(
                    day: "2026-12-09",
                    editionCode: "2026-12-09",
                    groupCode: groupCode,
                    entries: [
                        DailyGameGroupBoardEntry12619(
                            entryId: 502,
                            nickname: submission.nickname,
                            points: 150,
                            totalTimeSeconds: 30
                        )
                    ]
                )
            },
            codeGenerator: { "board9999ef" },
            playerNumberGenerator: { 8181 }
        )
        let youResult = await youSender.sendFinishedGame(
            dayPT: "2026-12-09",
            answers: [0, 1, 64],
            stepTimes: [10, 10, 10],
            preferredNickname: "You"
        )
        XCTAssertEqual(youResult, .sent(groupCode: "board9999ef", nickname: "Player 8181", entryId: 502))
        XCTAssertNil(youStore.boardName)
    }

    func testConflict409OnGeneratedNameRetriesWithFreshPlayerNumber() async {
        let store = makeIsolatedStore()
        let tracker = makeIsolatedTracker()
        let recorder = SendRecorder()
        let numbers = [1111, 2222]
        var idx = 0

        let sender = DailyGameBoardAutoSenderCall211(
            store: store,
            tracker: tracker,
            submitter: { groupCode, submission in
                recorder.calls.append((groupCode, submission))
                if submission.nickname == "Player 1111" {
                    throw APIError.httpError(
                        statusCode: 409,
                        body: #"{"detail":"That name is already taken on today's board."}"#
                    )
                }
                return DailyGameGroupBoardResponse12619(
                    day: "2026-12-08",
                    editionCode: "2026-12-08",
                    groupCode: groupCode,
                    entries: [
                        DailyGameGroupBoardEntry12619(
                            entryId: 601,
                            nickname: submission.nickname,
                            points: 120,
                            totalTimeSeconds: 20
                        )
                    ]
                )
            },
            codeGenerator: { "retry1234gh" },
            playerNumberGenerator: {
                let value = numbers[min(idx, numbers.count - 1)]
                idx += 1
                return value
            }
        )

        let outcome = await sender.sendFinishedGame(
            dayPT: "2026-12-08",
            answers: [0, 1, 64],
            stepTimes: [5, 8, 7]
        )
        XCTAssertEqual(outcome, .sent(groupCode: "retry1234gh", nickname: "Player 2222", entryId: 601))
        XCTAssertEqual(recorder.calls.map(\.submission.nickname), ["Player 1111", "Player 2222"])
    }

    func testNetworkFailureDoesNotMarkSubmittedAndRetrySucceeds() async {
        let store = makeIsolatedStore()
        let tracker = makeIsolatedTracker()
        let recorder = SendRecorder()
        var shouldFail = true

        let sender = DailyGameBoardAutoSenderCall211(
            store: store,
            tracker: tracker,
            submitter: { groupCode, submission in
                recorder.calls.append((groupCode, submission))
                if shouldFail {
                    throw APIError.networkError(underlying: URLError(.notConnectedToInternet))
                }
                return DailyGameGroupBoardResponse12619(
                    day: "2026-12-08",
                    editionCode: "2026-12-08",
                    groupCode: groupCode,
                    entries: [
                        DailyGameGroupBoardEntry12619(
                            entryId: 701,
                            nickname: submission.nickname,
                            points: 160,
                            totalTimeSeconds: 25
                        )
                    ]
                )
            },
            codeGenerator: { "net12345ijk" },
            playerNumberGenerator: { 3333 }
        )

        let failed = await sender.sendFinishedGame(
            dayPT: "2026-12-08",
            answers: [0, 1, 64],
            stepTimes: [8, 9, 8]
        )
        XCTAssertEqual(failed, .failed("Could not add your score right now."))
        XCTAssertFalse(store.hasSubmitted(groupCode: "net12345ijk", dayPT: "2026-12-08"))

        shouldFail = false
        let retried = await sender.sendFinishedGame(
            dayPT: "2026-12-08",
            answers: [0, 1, 64],
            stepTimes: [8, 9, 8]
        )
        XCTAssertEqual(retried, .sent(groupCode: "net12345ijk", nickname: "Player 3333", entryId: 701))
        XCTAssertEqual(recorder.calls.count, 2)
    }

    func testCatchUpTodayIfNeededSendsSavedFinishedGameOnFirstOpenAndSkipsIncomplete() async {
        let pack = makeThreeCardPack()
        let store = makeIsolatedStore()
        let tracker = makeIsolatedTracker()
        let recorder = SendRecorder()

        let sender = DailyGameBoardAutoSenderCall211(
            store: store,
            tracker: tracker,
            submitter: { groupCode, submission in
                recorder.calls.append((groupCode, submission))
                return DailyGameGroupBoardResponse12619(
                    day: "2026-12-08",
                    editionCode: "2026-12-08",
                    groupCode: groupCode,
                    entries: [
                        DailyGameGroupBoardEntry12619(
                            entryId: 801,
                            nickname: submission.nickname,
                            points: 170,
                            totalTimeSeconds: 21
                        )
                    ]
                )
            },
            codeGenerator: { "catchup1234" },
            playerNumberGenerator: { 9001 }
        )

        let noneSaved = await sender.catchUpTodayIfNeeded(pack: pack)
        XCTAssertEqual(noneSaved, .skippedNoSavedGame)
        XCTAssertEqual(recorder.calls.count, 0)

        tracker.saveLocalCompletion(
            DailyGameReturnPing12619.CompletionSnapshot(
                dayPT: "2026-12-08",
                answers: [0],
                timedOutIndices: [],
                stepTimes: [5]
            )
        )
        let incomplete = await sender.catchUpTodayIfNeeded(pack: pack)
        XCTAssertEqual(incomplete, .skippedIncomplete)
        XCTAssertEqual(recorder.calls.count, 0)

        tracker.saveLocalCompletion(
            DailyGameReturnPing12619.CompletionSnapshot(
                dayPT: "2026-12-08",
                answers: [0, nil, 64],
                timedOutIndices: [1],
                stepTimes: [6, 30, 9]
            )
        )
        let sent = await sender.catchUpTodayIfNeeded(pack: pack)
        XCTAssertEqual(sent, .sent(groupCode: "catchup1234", nickname: "Player 9001", entryId: 801))
        XCTAssertEqual(recorder.calls.count, 1)
        XCTAssertEqual(recorder.calls.first?.submission.answers.count, 3)
        XCTAssertEqual(recorder.calls.first?.submission.stepTimes, [6, 30, 9])

        let secondOpen = await sender.catchUpTodayIfNeeded(pack: pack)
        XCTAssertEqual(secondOpen, .alreadySent(groupCode: "catchup1234", nickname: "Player 9001"))
        XCTAssertEqual(recorder.calls.count, 1)
    }

    func testCoinSlidersReadsValidSliderAndFallsBackToMiddleWhileKeepingCoinTaps() {
        let pack = makeThreeCardPack(coinTaps: [1, 0, nil])
        let coinSliders: [Int?] = [nil, nil, 64]

        XCTAssertEqual(DailyGamePureLuckSliderCall211.coinGuess(pack: pack, index: 0, coinSliders: coinSliders), 1)
        XCTAssertEqual(DailyGamePureLuckSliderCall211.coinGuess(pack: pack, index: 1, coinSliders: coinSliders), 0)
        XCTAssertEqual(DailyGamePureLuckSliderCall211.coinGuess(pack: pack, index: 2, coinSliders: coinSliders), 64)
        XCTAssertEqual(DailyGamePureLuckSliderCall211.coinGuess(pack: pack, index: 2, coinSliders: nil), 50)
        XCTAssertEqual(DailyGamePureLuckSliderCall211.coinGuess(pack: pack, index: 2, coinSliders: [nil, nil, 250]), 50)
    }
}
