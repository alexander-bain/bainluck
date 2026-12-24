import Combine
import Foundation
import SwiftUI
import UIKit
import XCTest
@testable import Bain_Luck

@MainActor
final class DailyGamePackVersion545Tests: XCTestCase {
    private var createdSuiteNames: [String] = []

    override func tearDown() {
        for suite in createdSuiteNames {
            UserDefaults(suiteName: suite)?.removePersistentDomain(forName: suite)
        }
        createdSuiteNames.removeAll()
        super.tearDown()
    }

    private func makeIsolatedStore() -> DailyGameGroupStore12619 {
        let suite = "Call545Group.\(UUID().uuidString)"
        createdSuiteNames.append(suite)
        let defaults = UserDefaults(suiteName: suite)!
        defaults.removePersistentDomain(forName: suite)
        return DailyGameGroupStore12619(defaults: defaults)
    }

    private func makeIsolatedTracker() -> DailyGameReturnPing12619 {
        let suite = "Call545Tracker.\(UUID().uuidString)"
        createdSuiteNames.append(suite)
        let defaults = UserDefaults(suiteName: suite)!
        defaults.removePersistentDomain(forName: suite)
        return DailyGameReturnPing12619(defaults: defaults, deliveryAllowed: { false })
    }

    private nonisolated func makeThreeCardPack(day: String = "2026-12-21") -> DailyGamePack12619 {
        DailyGamePack12619(
            id: day,
            code: day,
            asOf: "\(day)T08:00:00Z",
            perRound: 1,
            steps: [
                DailyGameStepInfo12619(name: "Easy", how: "Pick"),
                DailyGameStepInfo12619(name: "Medium", how: "Pick"),
                DailyGameStepInfo12619(name: "Hard", how: "Slide"),
            ],
            coinTaps: [1, 0, nil],
            topics: ["Sports", "News", "Tech"],
            cards: [
                DailyGameCard12619(
                    id: "inv-c1",
                    kind: .side,
                    topic: "Sports",
                    emoji: "🏀",
                    prompt: "Invented side card one",
                    short: "Inv1",
                    context: "Invented context",
                    answer: 0,
                    tapOptions: [
                        DailyGameTapOption12619(label: "Team Alpha", short: "Alpha", emoji: nil, percent: 62),
                        DailyGameTapOption12619(label: "Team Beta", short: "Beta", emoji: nil, percent: 38),
                    ]
                ),
                DailyGameCard12619(
                    id: "inv-c2",
                    kind: .side,
                    topic: "News",
                    emoji: "🗞️",
                    prompt: "Invented side card two",
                    short: "Inv2",
                    context: "Invented context",
                    answer: 1,
                    tapOptions: [
                        DailyGameTapOption12619(label: "Yes", short: "Yes", emoji: nil, percent: 55),
                        DailyGameTapOption12619(label: "No", short: "No", emoji: nil, percent: 45),
                    ]
                ),
                DailyGameCard12619(
                    id: "inv-c3",
                    kind: .chance,
                    topic: "Tech",
                    emoji: "💻",
                    prompt: "Invented slider card three",
                    short: "Inv3",
                    context: "Invented context",
                    answer: 64
                ),
            ]
        )
    }

    private nonisolated func makeEdition(day: String = "2026-12-21", packVersion: String?) -> DailyGameEdition12619 {
        DailyGameEdition12619(
            day: day,
            todayDay: day,
            isToday: true,
            editionCode: day,
            frozenAt: "\(day)T08:00:00Z",
            pack: makeThreeCardPack(day: day),
            packVersion: packVersion
        )
    }

    private nonisolated func makeBoardResponse(
        day: String = "2026-12-21",
        groupCode: String,
        nickname: String,
        entryId: Int = 701,
        entryKey: String? = "key-701",
        packVersion: String? = "v1"
    ) -> DailyGameGroupBoardResponse12619 {
        DailyGameGroupBoardResponse12619(
            day: day,
            editionCode: day,
            groupCode: groupCode,
            entries: [
                DailyGameGroupBoardEntry12619(
                    entryId: entryId,
                    nickname: nickname,
                    answers: [0, 1, 64],
                    stepTimes: [10, 12, 14],
                    points: 180,
                    totalTimeSeconds: 36
                )
            ],
            entryId: entryId,
            entryKey: entryKey,
            packVersion: packVersion
        )
    }

    private final class SendRecorder: @unchecked Sendable {
        var calls: [(groupCode: String, submission: DailyGameGroupEntrySubmission12619)] = []
    }

    private static let topLevelPackChangedBody =
        #"{"reason":"daily_pack_changed","detail":"Today's game was updated."}"#
    private static let nestedPackChangedBody =
        #"{"detail":{"reason":"daily_pack_changed","message":"Today's game was updated."}}"#
    private static let duplicateName409Body =
        #"{"reason":"nickname_taken","detail":"That name is already on this board."}"#
    private static let nicknameRefused422Body =
        #"{"reason":"nickname_refused","detail":"Pick a different name."}"#

    // MARK: - Codable model serialization

    func testPackVersionDecodesAndEncodesAcrossEditionResponseAndSubmission() throws {
        let editionJSON = """
        {
          "day": "2026-12-21",
          "today_day": "2026-12-21",
          "is_today": true,
          "edition_code": "2026-12-21",
          "pack_version": "pv-alpha-1",
          "frozen_at": "2026-12-21T08:00:00Z",
          "pack": {
            "id": "2026-12-21",
            "code": "2026-12-21",
            "asOf": "2026-12-21T08:00:00Z",
            "perRound": 1,
            "steps": [{"name": "Easy", "how": "Pick"}],
            "topics": ["Sports"],
            "cards": []
          }
        }
        """
        let edition = try JSONDecoder().decode(DailyGameEdition12619.self, from: Data(editionJSON.utf8))
        XCTAssertEqual(edition.packVersion, "pv-alpha-1")

        let legacyEditionJSON = editionJSON.replacingOccurrences(of: #"  "pack_version": "pv-alpha-1","#, with: "")
        let legacyEdition = try JSONDecoder().decode(DailyGameEdition12619.self, from: Data(legacyEditionJSON.utf8))
        XCTAssertNil(legacyEdition.packVersion)

        let boardJSON = """
        {
          "day": "2026-12-21",
          "edition_code": "2026-12-21",
          "pack_version": "pv-alpha-1",
          "group_code": "board545ab",
          "entries": []
        }
        """
        let board = try JSONDecoder().decode(DailyGameGroupBoardResponse12619.self, from: Data(boardJSON.utf8))
        XCTAssertEqual(board.packVersion, "pv-alpha-1")

        let legacyBoard = try JSONDecoder().decode(
            DailyGameGroupBoardResponse12619.self,
            from: Data(boardJSON.replacingOccurrences(of: #"  "pack_version": "pv-alpha-1","#, with: "").utf8)
        )
        XCTAssertNil(legacyBoard.packVersion)

        let versioned = DailyGameGroupEntrySubmission12619(
            day: "2026-12-21",
            nickname: "Casey",
            answers: [0, 1, 60],
            stepTimes: [10, 12, 14],
            packVersion: "pv-alpha-1"
        )
        let versionedDict = try JSONSerialization.jsonObject(with: JSONEncoder().encode(versioned)) as? [String: Any]
        XCTAssertEqual(versionedDict?["pack_version"] as? String, "pv-alpha-1")

        let unversioned = DailyGameGroupEntrySubmission12619(
            day: "2026-12-21",
            nickname: "Casey",
            answers: [0, 1, 60],
            stepTimes: [10, 12, 14]
        )
        let unversionedDict = try JSONSerialization.jsonObject(with: JSONEncoder().encode(unversioned)) as? [String: Any]
        XCTAssertNil(unversionedDict?["pack_version"])
    }

    // MARK: - Auto-sender (`DailyGameBoardAutoSenderCall211`)

    func testAutoSenderStopsAfterOneSendOnTopLevel409DailyPackChanged() async {
        let store = makeIsolatedStore()
        let tracker = makeIsolatedTracker()
        let recorder = SendRecorder()
        store.recordSubmitted(groupCode: "prior545gr", dayPT: "2026-12-20", nickname: "Casey", entryId: 11, entryKey: "k11")
        var nextNumber = 4000

        let sender = DailyGameBoardAutoSenderCall211(
            store: store,
            tracker: tracker,
            submitter: { groupCode, submission in
                recorder.calls.append((groupCode, submission))
                throw APIError.httpError(statusCode: 409, body: Self.topLevelPackChangedBody)
            },
            codeGenerator: { "pack545grp" },
            playerNumberGenerator: {
                nextNumber += 1
                return nextNumber
            }
        )

        let outcome = await sender.sendFinishedGame(
            dayPT: "2026-12-21",
            answers: [0, 1, 60],
            stepTimes: [10, 12, 14],
            packVersion: "pv-old"
        )

        XCTAssertEqual(recorder.calls.count, 1, "409 daily_pack_changed must not retry generated player names")
        XCTAssertEqual(recorder.calls.first?.submission.packVersion, "pv-old")
        XCTAssertEqual(outcome, .packChanged(DailyGameGroupBoardViewModel12619.dailyPackChangedMessage))
        XCTAssertNil(store.boardName)
        XCTAssertFalse(store.hasSubmitted(groupCode: "pack545grp", dayPT: "2026-12-21"))
        XCTAssertTrue(store.hasSubmitted(groupCode: "prior545gr", dayPT: "2026-12-20"), "Prior entries must stay intact")
    }

    func testAutoSenderStopsAfterOneSendOnNested409DailyPackChanged() async {
        let store = makeIsolatedStore()
        let tracker = makeIsolatedTracker()
        let recorder = SendRecorder()
        var nextNumber = 5000

        let sender = DailyGameBoardAutoSenderCall211(
            store: store,
            tracker: tracker,
            submitter: { groupCode, submission in
                recorder.calls.append((groupCode, submission))
                throw APIError.httpError(statusCode: 409, body: Self.nestedPackChangedBody)
            },
            codeGenerator: { "pack545nst" },
            playerNumberGenerator: {
                nextNumber += 1
                return nextNumber
            }
        )

        let outcome = await sender.sendFinishedGame(
            dayPT: "2026-12-21",
            answers: [0, 1, 60],
            stepTimes: [10, 12, 14],
            packVersion: "pv-old"
        )

        XCTAssertEqual(recorder.calls.count, 1, "Nested 409 daily_pack_changed must not retry generated player names")
        XCTAssertEqual(outcome, .packChanged(DailyGameGroupBoardViewModel12619.dailyPackChangedMessage))
        XCTAssertFalse(store.hasSubmitted(groupCode: "pack545nst", dayPT: "2026-12-21"))
    }

    func testAutoSenderPreservesGenuine409NameRetryAnd422And502Controls() async {
        // Genuine 409 name conflict retries with a fresh generated name and succeeds.
        let store409 = makeIsolatedStore()
        let recorder409 = SendRecorder()
        var num = 7000
        let sender409 = DailyGameBoardAutoSenderCall211(
            store: store409,
            tracker: makeIsolatedTracker(),
            submitter: { groupCode, submission in
                recorder409.calls.append((groupCode, submission))
                if recorder409.calls.count == 1 {
                    throw APIError.httpError(statusCode: 409, body: Self.duplicateName409Body)
                }
                return self.makeBoardResponse(groupCode: groupCode, nickname: submission.nickname, packVersion: submission.packVersion)
            },
            codeGenerator: { "ctrl409grp" },
            playerNumberGenerator: {
                num += 1
                return num
            }
        )
        let outcome409 = await sender409.sendFinishedGame(
            dayPT: "2026-12-21",
            answers: [0, 1, 60],
            stepTimes: [10, 12, 14],
            packVersion: "pv-1"
        )
        XCTAssertEqual(recorder409.calls.count, 2)
        XCTAssertNotEqual(recorder409.calls[0].submission.nickname, recorder409.calls[1].submission.nickname)
        if case .sent(_, _, _) = outcome409 {} else {
            XCTFail("Expected .sent after genuine 409 name conflict retry, got \(outcome409)")
        }

        // Genuine 422 nickname_refused fails without retrying and preserves refusal copy.
        let recorder422 = SendRecorder()
        let sender422 = DailyGameBoardAutoSenderCall211(
            store: makeIsolatedStore(),
            tracker: makeIsolatedTracker(),
            submitter: { groupCode, submission in
                recorder422.calls.append((groupCode, submission))
                throw APIError.httpError(statusCode: 422, body: Self.nicknameRefused422Body)
            },
            codeGenerator: { "ctrl422grp" },
            playerNumberGenerator: { 7101 }
        )
        let outcome422 = await sender422.sendFinishedGame(
            dayPT: "2026-12-21",
            answers: [0, 1, 60],
            stepTimes: [10, 12, 14],
            preferredNickname: "BadName",
            packVersion: "pv-1"
        )
        XCTAssertEqual(recorder422.calls.count, 1)
        XCTAssertEqual(outcome422, .failed("Pick a different name."))

        // Transient 502 fails with retryable fallback message and 1 send.
        let recorder502 = SendRecorder()
        let sender502 = DailyGameBoardAutoSenderCall211(
            store: makeIsolatedStore(),
            tracker: makeIsolatedTracker(),
            submitter: { groupCode, submission in
                recorder502.calls.append((groupCode, submission))
                throw APIError.httpError(statusCode: 502, body: "Bad Gateway")
            },
            codeGenerator: { "ctrl502grp" },
            playerNumberGenerator: { 7102 }
        )
        let outcome502 = await sender502.sendFinishedGame(
            dayPT: "2026-12-21",
            answers: [0, 1, 60],
            stepTimes: [10, 12, 14],
            packVersion: "pv-1"
        )
        XCTAssertEqual(recorder502.calls.count, 1)
        XCTAssertEqual(outcome502, .failed("Could not add your score right now."))
    }

    // MARK: - GroupBoardViewModel (`DailyGameGroupBoardViewModel12619`)

    func testManualAddScoreDoesNotClassify409DailyPackChangedAsNameRefusal() async {
        let store = makeIsolatedStore()
        store.saveBoardName("Casey")
        store.recordSubmitted(groupCode: "prior545gr", dayPT: "2026-12-20", nickname: "Casey", entryId: 12, entryKey: "k12")
        let recorder = SendRecorder()

        let vm = DailyGameGroupBoardViewModel12619(
            submitter: { groupCode, submission in
                recorder.calls.append((groupCode, submission))
                throw APIError.httpError(statusCode: 409, body: Self.topLevelPackChangedBody)
            }
        )

        let result = await vm.addScoreToBoard(
            dayPT: "2026-12-21",
            answers: [0, 1, 60],
            stepTimes: [10, 12, 14],
            groupCode: "manual545a",
            boardName: "Casey",
            store: store,
            packVersion: "pv-v1"
        )

        XCTAssertEqual(recorder.calls.count, 1)
        XCTAssertEqual(recorder.calls.first?.submission.packVersion, "pv-v1")
        XCTAssertFalse(result.posted)
        XCTAssertFalse(result.blockedByNameError, "409 daily_pack_changed must not be treated as a name refusal")
        XCTAssertFalse(vm.lastSubmitWasNameRefusal, "lastSubmitWasNameRefusal must stay false on daily_pack_changed")
        XCTAssertTrue(vm.lastSubmitWasPackChanged)
        XCTAssertEqual(vm.submissionError, DailyGameGroupBoardViewModel12619.dailyPackChangedMessage)
        XCTAssertEqual(store.boardName, "Casey")
        XCTAssertFalse(store.hasSubmitted(groupCode: "manual545a", dayPT: "2026-12-21"))
        XCTAssertTrue(store.hasSubmitted(groupCode: "prior545gr", dayPT: "2026-12-20"))
    }

    func testAutoAddFinishedScoreDoesNotRetryOrClassify409DailyPackChangedAsNameRefusal() async {
        let store = makeIsolatedStore()
        let recorder = SendRecorder()
        var nextNumber = 6000

        let vm = DailyGameGroupBoardViewModel12619(
            submitter: { groupCode, submission in
                recorder.calls.append((groupCode, submission))
                throw APIError.httpError(statusCode: 409, body: Self.nestedPackChangedBody)
            }
        )

        let result = await vm.autoAddFinishedScore(
            dayPT: "2026-12-21",
            answers: [0, 1, 60],
            stepTimes: [10, 12, 14],
            incomingGroupCode: "auto545grp",
            store: store,
            playerNumberGenerator: {
                nextNumber += 1
                return nextNumber
            },
            packVersion: "pv-v1"
        )

        XCTAssertEqual(recorder.calls.count, 1, "autoAddFinishedScore must not retry with a regenerated name on daily_pack_changed")
        XCTAssertEqual(recorder.calls.first?.submission.packVersion, "pv-v1")
        XCTAssertFalse(result.posted)
        XCTAssertFalse(vm.lastSubmitWasNameRefusal)
        XCTAssertTrue(vm.lastSubmitWasPackChanged)
        XCTAssertFalse(store.hasSubmitted(groupCode: "auto545grp", dayPT: "2026-12-21"))
    }

    func testCommitSendNameDoesNotMarkAskAnsweredOrRefuseNameOnPackChanged() async {
        let store = makeIsolatedStore()
        store.saveBoardName("Jordan")
        let recorder = SendRecorder()

        let vm = DailyGameGroupBoardViewModel12619(
            submitter: { groupCode, submission in
                recorder.calls.append((groupCode, submission))
                throw APIError.httpError(statusCode: 409, body: Self.topLevelPackChangedBody)
            }
        )

        let result = await vm.commitSendName15642(
            dayPT: "2026-12-21",
            answers: [0, 1, 60],
            stepTimes: [10, 12, 14],
            incomingGroupCode: "send545grp",
            rawName: "Morgan",
            store: store,
            packVersion: "pv-v1"
        )

        XCTAssertEqual(recorder.calls.count, 1)
        XCTAssertEqual(recorder.calls.first?.submission.packVersion, "pv-v1")
        XCTAssertFalse(result.posted)
        XCTAssertFalse(result.blockedByNameError)
        XCTAssertTrue(vm.lastSubmitWasPackChanged)
        XCTAssertFalse(vm.lastSubmitWasNameRefusal)
        XCTAssertEqual(store.boardName, "Jordan", "Saved board name must not be cleared or overwritten on daily_pack_changed")
        XCTAssertFalse(store.hasAnsweredSendNameAsk, "Send-name ask must not be marked answered on daily_pack_changed")
    }

    func testViewModelPreservesGenuine409NameConflictAnd422NicknameRefusal() async {
        let store = makeIsolatedStore()
        let vm409 = DailyGameGroupBoardViewModel12619(
            submitter: { _, _ in throw APIError.httpError(statusCode: 409, body: Self.duplicateName409Body) }
        )
        let res409 = await vm409.addScoreToBoard(
            dayPT: "2026-12-21",
            answers: [0, 1, 60],
            stepTimes: [10, 12, 14],
            groupCode: "name409grp",
            boardName: "Casey",
            store: store,
            packVersion: "pv-v1"
        )
        XCTAssertFalse(res409.posted)
        XCTAssertTrue(res409.blockedByNameError)
        XCTAssertTrue(vm409.lastSubmitWasNameRefusal)
        XCTAssertFalse(vm409.lastSubmitWasPackChanged)
        XCTAssertEqual(vm409.submissionError, "That name is already on this board.")

        let vm422 = DailyGameGroupBoardViewModel12619(
            submitter: { _, _ in throw APIError.httpError(statusCode: 422, body: Self.nicknameRefused422Body) }
        )
        let res422 = await vm422.addScoreToBoard(
            dayPT: "2026-12-21",
            answers: [0, 1, 60],
            stepTimes: [10, 12, 14],
            groupCode: "name422grp",
            boardName: "Casey",
            store: store,
            packVersion: "pv-v1"
        )
        XCTAssertFalse(res422.posted)
        XCTAssertTrue(res422.blockedByNameError)
        XCTAssertTrue(vm422.lastSubmitWasNameRefusal)
        XCTAssertFalse(vm422.lastSubmitWasPackChanged)
        XCTAssertEqual(vm422.submissionError, "Pick a different name.")
    }

    func testDelayedStaleSubmitResponseIsIgnoredAfterInvalidateOrFreshLoad() async {
        var continuation: CheckedContinuation<DailyGameGroupBoardResponse12619, Error>?
        let freshBoard = makeBoardResponse(groupCode: "stale545gr", nickname: "FreshPlayer", packVersion: "pv-v2")

        let vm = DailyGameGroupBoardViewModel12619(
            loader: { _, _ in freshBoard },
            submitter: { _, _ in
                try await withCheckedThrowingContinuation { cont in
                    continuation = cont
                }
            },
            snapshotStore: makeIsolatedStore()
        )

        let submitTask = Task {
            await vm.submit(
                groupCode: "stale545gr",
                submission: DailyGameGroupEntrySubmission12619(
                    day: "2026-12-21",
                    nickname: "OldPlayer",
                    answers: [0, 1, 60],
                    stepTimes: [10, 12, 14],
                    packVersion: "pv-v1"
                )
            )
        }
        await Task.yield()
        await vm.load(groupCode: "stale545gr", day: "2026-12-21")
        continuation?.resume(throwing: APIError.httpError(statusCode: 409, body: Self.topLevelPackChangedBody))
        let submitResult = await submitTask.value

        XCTAssertFalse(submitResult)
        XCTAssertTrue(vm.isSubmitting == false, "isSubmitting must be cleared when load supersedes an in-flight submit")
        XCTAssertFalse(vm.lastSubmitWasPackChanged, "Delayed 409 after fresh load must be ignored")
        XCTAssertFalse(vm.lastSubmitWasNameRefusal)
        XCTAssertNil(vm.submissionError)
        XCTAssertEqual(vm.state, .loaded(freshBoard))
    }

    func testRefreshDuringInFlightSubmitAndRenameClearsBusyAndAllowsNextAction() async {
        // Submit superseded by load -> isSubmitting resets immediately and subsequent submit succeeds.
        let freshBoard = makeBoardResponse(groupCode: "busy545grp", nickname: "FreshPlayer", packVersion: "pv-v2")
        let nextBoard = makeBoardResponse(groupCode: "busy545grp", nickname: "SecondPlayer", entryId: 702, packVersion: "pv-v2")
        var submitCall = 0
        var submitContinuation: CheckedContinuation<DailyGameGroupBoardResponse12619, Error>?
        let submitVM = DailyGameGroupBoardViewModel12619(
            loader: { _, _ in freshBoard },
            submitter: { _, _ in
                submitCall += 1
                if submitCall == 1 {
                    return try await withCheckedThrowingContinuation { cont in
                        submitContinuation = cont
                    }
                }
                return nextBoard
            },
            snapshotStore: makeIsolatedStore()
        )

        let firstSubmit = Task {
            await submitVM.submit(
                groupCode: "busy545grp",
                submission: DailyGameGroupEntrySubmission12619(
                    day: "2026-12-21",
                    nickname: "FirstPlayer",
                    answers: [0, 1, 64],
                    stepTimes: [10, 12, 14],
                    packVersion: "pv-v1"
                )
            )
        }
        await Task.yield()
        XCTAssertTrue(submitVM.isSubmitting, "submitVM must be busy while submit is suspended")
        await submitVM.load(groupCode: "busy545grp", day: "2026-12-21")
        XCTAssertFalse(submitVM.isSubmitting, "load must clear isSubmitting when superseding an in-flight submit")
        submitContinuation?.resume(returning: makeBoardResponse(groupCode: "busy545grp", nickname: "OldPlayer", packVersion: "pv-v1"))
        let firstPosted = await firstSubmit.value
        XCTAssertFalse(firstPosted)
        XCTAssertFalse(submitVM.isSubmitting)
        XCTAssertEqual(submitVM.state, .loaded(freshBoard))

        let secondPosted = await submitVM.submit(
            groupCode: "busy545grp",
            submission: DailyGameGroupEntrySubmission12619(
                day: "2026-12-21",
                nickname: "SecondPlayer",
                answers: [0, 1, 64],
                stepTimes: [10, 12, 14],
                packVersion: "pv-v2"
            )
        )
        XCTAssertTrue(secondPosted)
        XCTAssertFalse(submitVM.isSubmitting)
        XCTAssertEqual(submitVM.state, .loaded(nextBoard))

        // Rename superseded by load -> isSubmitting resets immediately and subsequent rename succeeds.
        let store = makeIsolatedStore()
        store.recordSubmitted(groupCode: "busy545ren", dayPT: "2026-12-21", nickname: "Player 1111", entryId: 901, entryKey: "k901")
        var renameCall = 0
        var renameContinuation: CheckedContinuation<DailyGameGroupBoardResponse12619, Error>?
        let renamedBoard = makeBoardResponse(groupCode: "busy545ren", nickname: "Morgan", entryId: 901, entryKey: "k901", packVersion: "pv-v2")
        let renameVM = DailyGameGroupBoardViewModel12619(
            loader: { _, _ in freshBoard },
            renamer: { _, _, _, _ in
                renameCall += 1
                if renameCall == 1 {
                    return try await withCheckedThrowingContinuation { cont in
                        renameContinuation = cont
                    }
                }
                return renamedBoard
            }
        )
        let firstRename = Task {
            await renameVM.renameBoardEntry(
                groupCode: "busy545ren",
                dayPT: "2026-12-21",
                rawName: "Taylor",
                store: store
            )
        }
        await Task.yield()
        XCTAssertTrue(renameVM.isSubmitting, "renameVM must be busy while rename is suspended")
        await renameVM.load(groupCode: "busy545ren", day: "2026-12-21")
        XCTAssertFalse(renameVM.isSubmitting, "load must clear isSubmitting when superseding an in-flight rename")
        renameContinuation?.resume(returning: makeBoardResponse(groupCode: "busy545ren", nickname: "Taylor", entryId: 901, entryKey: "k901", packVersion: "pv-v1"))
        let firstRenameResult = await firstRename.value
        XCTAssertFalse(firstRenameResult.renamed)
        XCTAssertFalse(renameVM.isSubmitting)

        let secondRenameResult = await renameVM.renameBoardEntry(
            groupCode: "busy545ren",
            dayPT: "2026-12-21",
            rawName: "Morgan",
            store: store
        )
        XCTAssertTrue(secondRenameResult.renamed)
        XCTAssertFalse(renameVM.isSubmitting)
        XCTAssertEqual(renameVM.state, .loaded(renamedBoard))
    }

    func testResponsePackVersionMismatchIsRejectedBeforeRecordingOrUpdatingBoard() async {
        // Auto-sender rejects decodable success carrying a mismatched pack_version before recording.
        let senderStore = makeIsolatedStore()
        let recorder = SendRecorder()
        let sender = DailyGameBoardAutoSenderCall211(
            store: senderStore,
            tracker: makeIsolatedTracker(),
            submitter: { groupCode, submission in
                recorder.calls.append((groupCode, submission))
                return self.makeBoardResponse(groupCode: groupCode, nickname: submission.nickname, packVersion: "pv-v2")
            },
            codeGenerator: { "resp545mis" },
            playerNumberGenerator: { 8301 }
        )
        let outcome = await sender.sendFinishedGame(
            dayPT: "2026-12-21",
            answers: [0, 1, 64],
            stepTimes: [10, 12, 14],
            packVersion: "pv-v1"
        )
        XCTAssertEqual(recorder.calls.count, 1)
        XCTAssertEqual(outcome, .packChanged(DailyGameGroupBoardViewModel12619.dailyPackChangedMessage))
        XCTAssertFalse(senderStore.hasSubmitted(groupCode: "resp545mis", dayPT: "2026-12-21"))

        // Auto-sender ignores delayed success released after invalidatePendingSubmissions and allows a fresh v2 send.
        let staleStore = makeIsolatedStore()
        var staleCall = 0
        var staleCont: CheckedContinuation<DailyGameGroupBoardResponse12619, Error>?
        let staleSender = DailyGameBoardAutoSenderCall211(
            store: staleStore,
            tracker: makeIsolatedTracker(),
            submitter: { groupCode, submission in
                staleCall += 1
                if staleCall == 1 {
                    return try await withCheckedThrowingContinuation { cont in
                        staleCont = cont
                    }
                }
                return self.makeBoardResponse(groupCode: groupCode, nickname: submission.nickname, packVersion: "pv-v2")
            },
            codeGenerator: { "resp545stl" },
            playerNumberGenerator: { 8302 }
        )
        let firstTask = Task {
            await staleSender.sendFinishedGame(
                dayPT: "2026-12-21",
                answers: [0, 1, 64],
                stepTimes: [10, 12, 14],
                packVersion: "pv-v1"
            )
        }
        await Task.yield()
        staleSender.invalidatePendingSubmissions()
        staleCont?.resume(returning: makeBoardResponse(groupCode: "resp545stl", nickname: "Player 8302", packVersion: "pv-v1"))
        let staleOutcome = await firstTask.value
        XCTAssertEqual(staleOutcome, .staleIgnored)
        XCTAssertFalse(staleStore.hasSubmitted(groupCode: "resp545stl", dayPT: "2026-12-21"))

        let freshOutcome = await staleSender.sendFinishedGame(
            dayPT: "2026-12-21",
            answers: [0, 1, 64],
            stepTimes: [10, 12, 14],
            packVersion: "pv-v2"
        )
        if case .sent(_, _, _) = freshOutcome {} else {
            XCTFail("Expected fresh v2 send to succeed after stale invalidation, got \(freshOutcome)")
        }
        XCTAssertTrue(staleStore.hasSubmitted(groupCode: "resp545stl", dayPT: "2026-12-21"))

        // GroupBoardViewModel rejects mismatched pack_version before updating state or recording submission.
        let vmStore = makeIsolatedStore()
        let vm = DailyGameGroupBoardViewModel12619(
            submitter: { groupCode, submission in
                self.makeBoardResponse(groupCode: groupCode, nickname: submission.nickname, packVersion: "pv-v2")
            }
        )
        let res = await vm.addScoreToBoard(
            dayPT: "2026-12-21",
            answers: [0, 1, 64],
            stepTimes: [10, 12, 14],
            groupCode: "resp545vm",
            boardName: "Casey",
            store: vmStore,
            packVersion: "pv-v1"
        )
        XCTAssertFalse(res.posted)
        XCTAssertFalse(res.blockedByNameError)
        XCTAssertTrue(vm.lastSubmitWasPackChanged)
        XCTAssertEqual(vm.state, .idle)
        XCTAssertFalse(vmStore.hasSubmitted(groupCode: "resp545vm", dayPT: "2026-12-21"))
    }

    // MARK: - Queued catch-up retries (`DailyGameAppOpenCatchUpCall211` + `DailyGameViewModel12619`)

    func testCatchUpRefusesVersionMismatchWithZeroPosts() async {
        let store = makeIsolatedStore()
        let tracker = makeIsolatedTracker()
        let recorder = SendRecorder()
        tracker.saveLocalCompletion(
            DailyGameReturnPing12619.CompletionSnapshot(
                dayPT: "2026-12-21",
                answers: [0, 1, 64],
                timedOutIndices: [],
                stepTimes: [10, 12, 14],
                packVersion: "pv-v1"
            )
        )
        let sender = DailyGameBoardAutoSenderCall211(
            store: store,
            tracker: tracker,
            submitter: { groupCode, submission in
                recorder.calls.append((groupCode, submission))
                return self.makeBoardResponse(groupCode: groupCode, nickname: submission.nickname, packVersion: submission.packVersion)
            },
            codeGenerator: { "catch545no" },
            playerNumberGenerator: { 8101 }
        )

        let outcome = await DailyGameAppOpenCatchUpCall211.runIfNeeded(
            dayPT: "2026-12-21",
            store: store,
            tracker: tracker,
            sender: sender,
            packLoader: { _ in self.makeEdition(day: "2026-12-21", packVersion: "pv-v2") }
        )

        XCTAssertEqual(recorder.calls.count, 0, "Catch-up must never attach pv-v2 or POST mismatched v1 answers")
        XCTAssertEqual(outcome, .packChanged(DailyGameGroupBoardViewModel12619.dailyPackChangedMessage))
    }

    func testCatchUpSendsSavedVersionWhenMatchingAndNeverAttachesNewerVersionForLegacySnapshot() async {
        // Matching version sends saved pack_version and matches readback.
        let storeMatch = makeIsolatedStore()
        let trackerMatch = makeIsolatedTracker()
        let recorderMatch = SendRecorder()
        trackerMatch.saveLocalCompletion(
            DailyGameReturnPing12619.CompletionSnapshot(
                dayPT: "2026-12-21",
                answers: [0, 1, 64],
                timedOutIndices: [],
                stepTimes: [10, 12, 14],
                packVersion: "pv-v1"
            )
        )
        let senderMatch = DailyGameBoardAutoSenderCall211(
            store: storeMatch,
            tracker: trackerMatch,
            submitter: { groupCode, submission in
                recorderMatch.calls.append((groupCode, submission))
                return self.makeBoardResponse(groupCode: groupCode, nickname: submission.nickname, packVersion: "pv-v1")
            },
            codeGenerator: { "catch545ok" },
            playerNumberGenerator: { 8201 }
        )
        let matchOutcome = await DailyGameAppOpenCatchUpCall211.runIfNeeded(
            dayPT: "2026-12-21",
            store: storeMatch,
            tracker: trackerMatch,
            sender: senderMatch,
            packLoader: { _ in self.makeEdition(day: "2026-12-21", packVersion: "pv-v1") }
        )
        XCTAssertEqual(recorderMatch.calls.count, 1)
        XCTAssertEqual(recorderMatch.calls.first?.submission.packVersion, "pv-v1")
        if case .sent(_, _, _) = matchOutcome {} else {
            XCTFail("Expected .sent for matching pack version, got \(matchOutcome)")
        }

        // Legacy snapshot (packVersion == nil) MUST NOT adopt freshly fetched pv-v2.
        let storeLegacy = makeIsolatedStore()
        let trackerLegacy = makeIsolatedTracker()
        let recorderLegacy = SendRecorder()
        trackerLegacy.saveLocalCompletion(
            DailyGameReturnPing12619.CompletionSnapshot(
                dayPT: "2026-12-21",
                answers: [0, 1, 64],
                timedOutIndices: [],
                stepTimes: [10, 12, 14],
                packVersion: nil
            )
        )
        let senderLegacy = DailyGameBoardAutoSenderCall211(
            store: storeLegacy,
            tracker: trackerLegacy,
            submitter: { groupCode, submission in
                recorderLegacy.calls.append((groupCode, submission))
                return self.makeBoardResponse(groupCode: groupCode, nickname: submission.nickname, packVersion: nil)
            },
            codeGenerator: { "catch545lg" },
            playerNumberGenerator: { 8202 }
        )
        _ = await DailyGameAppOpenCatchUpCall211.runIfNeeded(
            dayPT: "2026-12-21",
            store: storeLegacy,
            tracker: trackerLegacy,
            sender: senderLegacy,
            packLoader: { _ in self.makeEdition(day: "2026-12-21", packVersion: "pv-v2") }
        )
        XCTAssertEqual(recorderLegacy.calls.count, 1)
        XCTAssertNil(recorderLegacy.calls.first?.submission.packVersion, "Legacy answers must never receive a newer fetched pack_version")
    }

    func testPartialInProgressDoesNotRebindToDifferentOrNewerPackVersion() async {
        let packA = makeThreeCardPack(day: "2026-12-21")
        let cardIDs = packA.cards.map(\.id)

        // Saved partial under pv-v1 with identical ordered card IDs must not resume under pv-v2.
        for length in [1, 2] {
            let tracker = makeIsolatedTracker()
            tracker.saveInProgress(
                DailyGameReturnPing12619.CompletionSnapshot(
                    dayPT: "2026-12-21",
                    answers: Array(repeating: 0, count: length),
                    timedOutIndices: [],
                    stepTimes: [10, 0, 0],
                    packVersion: "pv-v1"
                ),
                cardIDs: cardIDs
            )
            XCTAssertNil(tracker.loadInProgress(for: packA, expectedPackVersion: "pv-v2"))
            XCTAssertNotNil(tracker.loadInProgress(for: packA, expectedPackVersion: "pv-v1"))

            let vm = DailyGameViewModel12619(
                loader: { self.makeEdition(day: "2026-12-21", packVersion: "pv-v2") },
                tracker: tracker,
                runClockLoop: false
            )
            await vm.load(restoreSavedCompletion: true, expectedDayPT: "2026-12-21")
            XCTAssertEqual(vm.playedPackVersion, "pv-v2")
            XCTAssertTrue(vm.answers.isEmpty, "Partial answers from pv-v1 (len \(length)) must not acquire pv-v2")
        }

        // Legacy partial (nil packVersion) must not be relabeled as pv-v2.
        let legacyTracker = makeIsolatedTracker()
        legacyTracker.saveInProgress(
            DailyGameReturnPing12619.CompletionSnapshot(
                dayPT: "2026-12-21",
                answers: [0],
                timedOutIndices: [],
                stepTimes: [10, 0, 0],
                packVersion: nil
            ),
            cardIDs: cardIDs
        )
        XCTAssertNil(legacyTracker.loadInProgress(for: packA, expectedPackVersion: "pv-v2"))
        let legacyVM = DailyGameViewModel12619(
            loader: { self.makeEdition(day: "2026-12-21", packVersion: "pv-v2") },
            tracker: legacyTracker,
            runClockLoop: false
        )
        await legacyVM.load(restoreSavedCompletion: true, expectedDayPT: "2026-12-21")
        XCTAssertTrue(legacyVM.answers.isEmpty)
        XCTAssertEqual(legacyVM.playedPackVersion, "pv-v2")

        // Control: unchanged pv-v1 restores partial cleanly.
        let matchTracker = makeIsolatedTracker()
        matchTracker.saveInProgress(
            DailyGameReturnPing12619.CompletionSnapshot(
                dayPT: "2026-12-21",
                answers: [0],
                timedOutIndices: [],
                stepTimes: [10, 0, 0],
                packVersion: "pv-v1"
            ),
            cardIDs: cardIDs
        )
        let matchVM = DailyGameViewModel12619(
            loader: { self.makeEdition(day: "2026-12-21", packVersion: "pv-v1") },
            tracker: matchTracker,
            runClockLoop: false
        )
        await matchVM.load(restoreSavedCompletion: true, expectedDayPT: "2026-12-21")
        XCTAssertEqual(matchVM.answers, [0])
        XCTAssertEqual(matchVM.playedPackVersion, "pv-v1")
    }

    func testCompletedPackAMatchesScoreAndRefusesMismatchedRestoreAgainstPackB() async {
        let packA = makeThreeCardPack(day: "2026-12-21")
        // Pack B has the same card count and IDs, but opposite answers/slider truth so scoring differs.
        let packB = DailyGamePack12619(
            id: "2026-12-21",
            code: "2026-12-21",
            asOf: "2026-12-21T09:00:00Z",
            perRound: 1,
            steps: packA.steps,
            coinTaps: [0, 1, nil],
            topics: packA.topics,
            cards: [
                DailyGameCard12619(
                    id: "inv-c1",
                    kind: .side,
                    topic: "Sports",
                    emoji: "🏀",
                    prompt: "Invented side card one revised",
                    short: "Inv1",
                    context: "Invented context",
                    answer: 1,
                    tapOptions: packA.cards[0].tapOptions
                ),
                DailyGameCard12619(
                    id: "inv-c2",
                    kind: .side,
                    topic: "News",
                    emoji: "🗞️",
                    prompt: "Invented side card two revised",
                    short: "Inv2",
                    context: "Invented context",
                    answer: 0,
                    tapOptions: packA.cards[1].tapOptions
                ),
                DailyGameCard12619(
                    id: "inv-c3",
                    kind: .chance,
                    topic: "Tech",
                    emoji: "💻",
                    prompt: "Invented slider card three revised",
                    short: "Inv3",
                    context: "Invented context",
                    answer: 10
                ),
            ]
        )
        let savedAnswers: [Int?] = [0, 1, 64]
        let expectedScoreA = zip(packA.cards, savedAnswers).reduce(0) { acc, pair in
            acc + DailyGameScoring12619.pointsFor(pair.0, guess: pair.1)
        }
        let mismatchedScoreB = zip(packB.cards, savedAnswers).reduce(0) { acc, pair in
            acc + DailyGameScoring12619.pointsFor(pair.0, guess: pair.1)
        }
        XCTAssertNotEqual(expectedScoreA, mismatchedScoreB, "Fixture packs must produce distinct scores")

        let tracker = makeIsolatedTracker()
        _ = tracker.recordPlayedToday(dayPT: "2026-12-20")
        tracker.saveLocalCompletion(
            DailyGameReturnPing12619.CompletionSnapshot(
                dayPT: "2026-12-21",
                answers: savedAnswers,
                timedOutIndices: [],
                stepTimes: [10, 12, 14],
                packVersion: "pv-v1"
            )
        )

        // Loading matching pack A restores exact score and version.
        let vmA = DailyGameViewModel12619(
            loader: {
                DailyGameEdition12619(
                    day: "2026-12-21",
                    todayDay: "2026-12-21",
                    isToday: true,
                    editionCode: "2026-12-21",
                    frozenAt: "2026-12-21T08:00:00Z",
                    pack: packA,
                    packVersion: "pv-v1"
                )
            },
            tracker: tracker,
            runClockLoop: false
        )
        await vmA.load(restoreSavedCompletion: true, expectedDayPT: "2026-12-21")
        XCTAssertEqual(vmA.phase, .finished)
        XCTAssertEqual(vmA.playedPackVersion, "pv-v1")
        XCTAssertEqual(vmA.totalPoints, expectedScoreA)

        // Loading mismatched pack B must NOT score A's answers against B.
        let vmB = DailyGameViewModel12619(
            loader: {
                DailyGameEdition12619(
                    day: "2026-12-21",
                    todayDay: "2026-12-21",
                    isToday: true,
                    editionCode: "2026-12-21",
                    frozenAt: "2026-12-21T09:00:00Z",
                    pack: packB,
                    packVersion: "pv-v2"
                )
            },
            tracker: tracker,
            runClockLoop: false
        )
        await vmB.load(restoreSavedCompletion: true, expectedDayPT: "2026-12-21")
        XCTAssertNotEqual(vmB.phase, .finished)
        XCTAssertTrue(vmB.answers.isEmpty)
        XCTAssertEqual(vmB.totalPoints, 0)
        XCTAssertEqual(vmB.playedPackVersion, "pv-v2")
        XCTAssertFalse(vmB.isPlayedToday)

        // Explicit startFreshAfterPackChange clears only today while preserving prior day history.
        await vmA.startFreshAfterPackChange()
        XCTAssertNil(tracker.loadLocalCompletion(for: "2026-12-21"))
        XCTAssertEqual(vmA.playedPackVersion, "pv-v1")
        XCTAssertTrue(tracker.isPlayedToday(dayPT: "2026-12-20") || tracker.currentStreak(on: "2026-12-20") >= 1)
        if case .finished = vmA.phase {
            XCTFail("startFreshAfterPackChange must reload a fresh run instead of staying finished")
        }
    }

    func testMixed422NameRefusalPreservesDisplayedPackVersionThroughCorrectionThenStopsOn409() async {
        // Daily 543 MIXED_ERROR: server returns 422 before 409 when both name is invalid and version is stale.
        let store = makeIsolatedStore()
        let recorder = SendRecorder()
        let vm = DailyGameGroupBoardViewModel12619(
            submitter: { groupCode, submission in
                recorder.calls.append((groupCode, submission))
                if recorder.calls.count == 1 {
                    throw APIError.httpError(statusCode: 422, body: Self.nicknameRefused422Body)
                }
                throw APIError.httpError(
                    statusCode: 409,
                    body: #"{"detail":{"reason":"daily_pack_changed","day":"2026-12-21","message":"Today's game was updated."}}"#
                )
            }
        )

        let first = await vm.addScoreToBoard(
            dayPT: "2026-12-21",
            answers: [0, 1, 64],
            stepTimes: [10, 12, 14],
            groupCode: "mixed545gr",
            boardName: "BadName",
            store: store,
            packVersion: "pv-displayed"
        )
        XCTAssertFalse(first.posted)
        XCTAssertTrue(first.blockedByNameError)
        XCTAssertTrue(vm.lastSubmitWasNameRefusal)
        XCTAssertFalse(vm.lastSubmitWasPackChanged)
        XCTAssertEqual(recorder.calls[0].submission.packVersion, "pv-displayed")

        let second = await vm.addScoreToBoard(
            dayPT: "2026-12-21",
            answers: [0, 1, 64],
            stepTimes: [10, 12, 14],
            groupCode: "mixed545gr",
            boardName: "Casey",
            store: store,
            packVersion: "pv-displayed"
        )
        XCTAssertFalse(second.posted)
        XCTAssertFalse(second.blockedByNameError)
        XCTAssertFalse(vm.lastSubmitWasNameRefusal)
        XCTAssertTrue(vm.lastSubmitWasPackChanged)
        XCTAssertEqual(recorder.calls.count, 2)
        XCTAssertEqual(recorder.calls[1].submission.packVersion, "pv-displayed")
        XCTAssertFalse(store.hasSubmitted(groupCode: "mixed545gr", dayPT: "2026-12-21"))
    }

    // MARK: - Coordinator 7908523434 / 7908586612 & Checker 7908681873 regressions

    func testStaleCommitSendNameDoesNotSaveNameOrMarkAskAnsweredWithoutOrWithNewerSuccess() async {
        // Case A: First commitSendName15642 superseded by load -> late nested 409 must not save name or mark ask answered.
        let storeA = makeIsolatedStore()
        let freshBoard = makeBoardResponse(groupCode: "stale545na", nickname: "FreshPlayer", packVersion: "pv-v2")
        var contA: CheckedContinuation<DailyGameGroupBoardResponse12619, Error>?
        let vmA = DailyGameGroupBoardViewModel12619(
            loader: { _, _ in freshBoard },
            submitter: { _, _ in
                try await withCheckedThrowingContinuation { cont in
                    contA = cont
                }
            }
        )

        let staleTaskA = Task {
            await vmA.commitSendName15642(
                dayPT: "2026-12-21",
                answers: [0, 1, 64],
                stepTimes: [10, 12, 14],
                incomingGroupCode: "stale545na",
                rawName: "OldName",
                store: storeA,
                packVersion: "pv-v1"
            )
        }
        await Task.yield()
        await vmA.load(groupCode: "stale545na", day: "2026-12-21")
        contA?.resume(
            throwing: APIError.httpError(
                statusCode: 409,
                body: #"{"detail":{"reason":"daily_pack_changed","day":"2026-12-21","message":"Today's game was updated."}}"#
            )
        )
        let resA = await staleTaskA.value
        XCTAssertFalse(resA.posted)
        XCTAssertFalse(resA.blockedByNameError)
        XCTAssertNil(storeA.boardName, "Stale invalidated commitSendName15642 must not save OldName")
        XCTAssertFalse(storeA.hasAnsweredSendNameAsk, "Stale invalidated commitSendName15642 must not mark ask answered")
        XCTAssertFalse(vmA.lastSubmitWasPackChanged)
        XCTAssertNil(vmA.submissionError)
        XCTAssertEqual(vmA.state, .loaded(freshBoard))

        // Case B: Newer successful commitSendName15642 completes before the stale reply arrives.
        let storeB = makeIsolatedStore()
        let newerBoard = makeBoardResponse(groupCode: "stale545nb", nickname: "NewName", entryId: 888, packVersion: "pv-v2")
        var callB = 0
        var contB: CheckedContinuation<DailyGameGroupBoardResponse12619, Error>?
        let vmB = DailyGameGroupBoardViewModel12619(
            loader: { _, _ in freshBoard },
            submitter: { _, _ in
                callB += 1
                if callB == 1 {
                    return try await withCheckedThrowingContinuation { cont in
                        contB = cont
                    }
                }
                return newerBoard
            }
        )

        let staleTaskB = Task {
            await vmB.commitSendName15642(
                dayPT: "2026-12-21",
                answers: [0, 1, 64],
                stepTimes: [10, 12, 14],
                incomingGroupCode: "stale545nb",
                rawName: "OldName",
                store: storeB,
                packVersion: "pv-v1"
            )
        }
        await Task.yield()
        let newerRes = await vmB.commitSendName15642(
            dayPT: "2026-12-21",
            answers: [0, 1, 64],
            stepTimes: [10, 12, 14],
            incomingGroupCode: "stale545nb",
            rawName: "NewName",
            store: storeB,
            packVersion: "pv-v2"
        )
        XCTAssertTrue(newerRes.posted)
        XCTAssertEqual(storeB.boardName, "NewName")

        contB?.resume(
            throwing: APIError.httpError(
                statusCode: 409,
                body: #"{"detail":{"reason":"daily_pack_changed","day":"2026-12-21","message":"Today's game was updated."}}"#
            )
        )
        let staleResB = await staleTaskB.value
        XCTAssertFalse(staleResB.posted)
        XCTAssertEqual(storeB.boardName, "NewName", "Late stale reply must not clobber newer saved name")
        XCTAssertEqual(vmB.state, .loaded(newerBoard), "Late stale reply must not clobber newer board")
        XCTAssertFalse(vmB.lastSubmitWasPackChanged)
        XCTAssertNil(vmB.submissionError)
    }

    func testReadBeforeSubmitKeepsNewerSubmittedBoardInBothCompletionOrders() async {
        let olderBoard = makeBoardResponse(groupCode: "order545gr", nickname: "EarlierPlayer", entryId: 10, packVersion: "pv-v2")
        let submittedBoard = DailyGameGroupBoardResponse12619(
            day: "2026-12-21",
            editionCode: "2026-12-21",
            groupCode: "order545gr",
            entries: olderBoard.entries + [
                DailyGameGroupBoardEntry12619(
                    entryId: 11,
                    nickname: "NewEntry",
                    answers: [0, 1, 64],
                    stepTimes: [10, 12, 14],
                    points: 180,
                    totalTimeSeconds: 36
                )
            ],
            entryId: 11,
            entryKey: "key-11",
            packVersion: "pv-v2"
        )

        // Order 1: GET starts first, POST finishes first, older GET returns last -> newer board stays.
        var getCont: CheckedContinuation<DailyGameGroupBoardResponse12619, Error>?
        let vm1 = DailyGameGroupBoardViewModel12619(
            loader: { _, _ in
                try await withCheckedThrowingContinuation { cont in
                    getCont = cont
                }
            },
            submitter: { _, _ in submittedBoard },
            snapshotStore: makeIsolatedStore()
        )
        let getTask = Task { await vm1.load(groupCode: "order545gr", day: "2026-12-21") }
        await Task.yield()
        let posted1 = await vm1.submit(
            groupCode: "order545gr",
            submission: DailyGameGroupEntrySubmission12619(
                day: "2026-12-21",
                nickname: "NewEntry",
                answers: [0, 1, 64],
                stepTimes: [10, 12, 14],
                packVersion: "pv-v2"
            )
        )
        XCTAssertTrue(posted1)
        XCTAssertEqual(vm1.state, .loaded(submittedBoard))
        getCont?.resume(returning: olderBoard)
        await getTask.value
        XCTAssertEqual(vm1.state, .loaded(submittedBoard), "Older in-flight GET must not overwrite newer submitted board")
        XCTAssertFalse(vm1.isRefreshing)

        // Order 2: GET finishes first, POST finishes second -> newer board stays.
        let vm2 = DailyGameGroupBoardViewModel12619(
            loader: { _, _ in olderBoard },
            submitter: { _, _ in submittedBoard },
            snapshotStore: makeIsolatedStore()
        )
        await vm2.load(groupCode: "order545gr", day: "2026-12-21")
        let posted2 = await vm2.submit(
            groupCode: "order545gr",
            submission: DailyGameGroupEntrySubmission12619(
                day: "2026-12-21",
                nickname: "NewEntry",
                answers: [0, 1, 64],
                stepTimes: [10, 12, 14],
                packVersion: "pv-v2"
            )
        )
        XCTAssertTrue(posted2)
        XCTAssertEqual(vm2.state, .loaded(submittedBoard))
    }

    func testAccountRestoreRequiresMatchingPackVersionAndPreservesPartialAndHistory() async throws {
        let packB = DailyGamePack12619(
            id: "2026-12-21",
            code: "2026-12-21",
            asOf: "2026-12-21T09:00:00Z",
            perRound: 1,
            steps: makeThreeCardPack().steps,
            coinTaps: [0, 1, nil],
            topics: makeThreeCardPack().topics,
            cards: [
                DailyGameCard12619(
                    id: "inv-c1",
                    kind: .side,
                    topic: "Sports",
                    emoji: "🏀",
                    prompt: "Invented side card one revised",
                    short: "Inv1",
                    context: "Invented context",
                    answer: 1,
                    tapOptions: makeThreeCardPack().cards[0].tapOptions
                ),
                DailyGameCard12619(
                    id: "inv-c2",
                    kind: .side,
                    topic: "News",
                    emoji: "🗞️",
                    prompt: "Invented side card two revised",
                    short: "Inv2",
                    context: "Invented context",
                    answer: 0,
                    tapOptions: makeThreeCardPack().cards[1].tapOptions
                ),
                DailyGameCard12619(
                    id: "inv-c3",
                    kind: .chance,
                    topic: "Tech",
                    emoji: "💻",
                    prompt: "Invented slider card three revised",
                    short: "Inv3",
                    context: "Invented context",
                    answer: 10
                ),
            ]
        )

        // Verify builder encodes pack_version inside meta_json with zero top-level extra fields.
        let payload = DailyGameAccountSyncBuilder15290.buildDailyPayload(
            pack: packB,
            dayPT: "2026-12-21",
            answers: [1, 0, 10],
            stepTimes: [5, 5, 5],
            boardEntryId: nil,
            groupCode: nil,
            source: "live",
            packVersion: "pv-v2"
        )
        let enc = JSONEncoder()
        enc.keyEncodingStrategy = .convertToSnakeCase
        let dict = try XCTUnwrap(JSONSerialization.jsonObject(with: try enc.encode(payload)) as? [String: Any])
        XCTAssertNil(dict["pack_version"])
        XCTAssertEqual((dict["meta_json"] as? [String: Any])?["pack_version"] as? String, "pv-v2")

        let makeAccountJSON: (String?) -> Data = { metaVersion in
            let metaField = metaVersion.map { #""pack_version":"\#($0)","group_code":null"# } ?? #""group_code":null"#
            return Data(#"""
            {
              "day_pt": "2026-12-21",
              "daily_played": true,
              "daily_days_played": 4,
              "daily_streak": 3,
              "daily_game": {
                "day_pt": "2026-12-21",
                "client_game_id": "web-daily-2026-12-21",
                "edition_code": "2026-12-21",
                "board_entry_id": 55,
                "step_times": [5, 5, 5],
                "meta_json": { \#(metaField) },
                "answers": [
                  {"card_index": 0, "card_id": "inv-c1", "guess_value": 0},
                  {"card_index": 1, "card_id": "inv-c2", "guess_value": 1},
                  {"card_index": 2, "card_id": "inv-c3", "guess_value": 64}
                ]
              }
            }
            """#.utf8)
        }

        let editionB = DailyGameEdition12619(
            day: "2026-12-21",
            todayDay: "2026-12-21",
            isToday: true,
            editionCode: "2026-12-21",
            frozenAt: "2026-12-21T09:00:00Z",
            pack: packB,
            packVersion: "pv-v2"
        )
        let packDate = try XCTUnwrap(ISO8601DateFormatter().date(from: "2026-12-21T20:00:00Z"))

        // Both mismatched ("pv-v1") and missing (nil) account games must NOT displace packB's partial.
        for badVersion in ["pv-v1", nil] as [String?] {
            let tracker = makeIsolatedTracker()
            tracker.saveInProgress(
                DailyGameReturnPing12619.CompletionSnapshot(
                    dayPT: "2026-12-21",
                    answers: [1],
                    timedOutIndices: [],
                    stepTimes: [4, 0, 0],
                    packVersion: "pv-v2"
                ),
                cardIDs: packB.cards.map(\.id)
            )
            let config = URLSessionConfiguration.ephemeral
            config.protocolClasses = [Call545AccountOrigin.self]
            Call545AccountOrigin.handler = { _ in (200, makeAccountJSON(badVersion)) }
            let api = APIClient(session: URLSession(configuration: config))

            let vm = DailyGameViewModel12619(loader: { editionB }, tracker: tracker, runClockLoop: false)
            await vm.refreshForPlayDoor(accountUserID: "user-545", date: packDate, api: api)
            XCTAssertNotEqual(vm.phase, .finished, "Unverified/mismatched account game (\(badVersion ?? "nil")) must not displace B partial")
            XCTAssertEqual(vm.answers, [1])
            XCTAssertEqual(vm.playedPackVersion, "pv-v2")
            XCTAssertEqual(vm.restoredAccountDaysPlayed, 3, "Prior days history preserved without counting unverified today")
        }

        // Control: matching meta_json.pack_version == "pv-v2" restores cleanly.
        let matchTracker = makeIsolatedTracker()
        let matchConfig = URLSessionConfiguration.ephemeral
        matchConfig.protocolClasses = [Call545AccountOrigin.self]
        Call545AccountOrigin.handler = { _ in (200, makeAccountJSON("pv-v2")) }
        let matchAPI = APIClient(session: URLSession(configuration: matchConfig))
        let matchVM = DailyGameViewModel12619(loader: { editionB }, tracker: matchTracker, runClockLoop: false)
        await matchVM.refreshForPlayDoor(accountUserID: "user-545", date: packDate, api: matchAPI)
        XCTAssertEqual(matchVM.phase, .finished)
        XCTAssertEqual(matchVM.playedPackVersion, "pv-v2")
        XCTAssertEqual(matchVM.restoredAccountDaysPlayed, 4)
    }

    func testLateAccountReadAfterPacificRolloverDoesNotLoadOldDayPartialUnderNewDay() async {
        let tracker = makeIsolatedTracker()
        let packA = makeThreeCardPack(day: "2026-12-20")
        let editionA = DailyGameEdition12619(
            day: "2026-12-20",
            todayDay: "2026-12-20",
            isToday: true,
            editionCode: "2026-12-20",
            frozenAt: "2026-12-20T08:00:00Z",
            pack: packA,
            packVersion: "pv-a"
        )
        let editionB = makeEdition(day: "2026-12-21", packVersion: "pv-b")
        // Save a partial run on day A.
        tracker.saveInProgress(
            DailyGameReturnPing12619.CompletionSnapshot(
                dayPT: "2026-12-20",
                answers: [0],
                timedOutIndices: [],
                stepTimes: [5, 0, 0],
                packVersion: "pv-a"
            ),
            cardIDs: packA.cards.map(\.id)
        )

        let gateA = DispatchSemaphore(value: 0)
        let enteredA = DispatchSemaphore(value: 0)
        let holdLock = NSLock()
        var didHoldA = false
        var loadCall = 0
        let config = URLSessionConfiguration.ephemeral
        config.protocolClasses = [Call545AccountOrigin.self]
        Call545AccountOrigin.handler = { req in
            let day = URLComponents(url: req.url!, resolvingAgainstBaseURL: false)?
                .queryItems?.first(where: { $0.name == "day" })?.value
            if day == "2026-12-20" {
                let shouldHold: Bool = {
                    holdLock.lock()
                    defer { holdLock.unlock() }
                    guard !didHoldA else { return false }
                    didHoldA = true
                    return true
                }()
                if shouldHold {
                    enteredA.signal()
                    _ = gateA.wait(timeout: .now() + 5)
                }
            }
            return (200, Data(#"{"day_pt":"\#(day ?? "")","daily_played":false,"daily_days_played":0,"daily_streak":0}"#.utf8))
        }
        let api = APIClient(session: URLSession(configuration: config))

        let vm = DailyGameViewModel12619(
            loader: {
                loadCall += 1
                return loadCall == 1 ? editionA : editionB
            },
            tracker: tracker,
            runClockLoop: false
        )
        let df = ISO8601DateFormatter()
        let dateA = df.date(from: "2026-12-20T20:00:00Z")!
        let dateB = df.date(from: "2026-12-21T09:00:00Z")!

        let taskA = Task { await vm.refreshForPlayDoor(accountUserID: "user-roll", date: dateA, api: api) }
        let waitResult = await Task.detached { enteredA.wait(timeout: .now() + 5) }.value
        XCTAssertEqual(waitResult, .success, "Day A account read must be held before advancing to day B")
        // Advance PT day to B and finish loading B while A's account read is still held.
        await vm.refreshForPlayDoor(accountUserID: "user-roll", date: dateB, api: api)
        XCTAssertEqual(vm.edition?.pack.id, "2026-12-21")
        XCTAssertEqual(vm.playedPackVersion, "pv-b")
        XCTAssertTrue(vm.answers.isEmpty)

        // Release day A's held account read; outer load(A) must NOT restore A's partial under B.
        gateA.signal()
        await taskA.value
        XCTAssertEqual(vm.edition?.pack.id, "2026-12-21")
        XCTAssertEqual(vm.playedPackVersion, "pv-b")
        XCTAssertTrue(vm.answers.isEmpty, "Late account read after PT rollover must not load day A partial under day B")
    }

    // MARK: - Checker 7909257353 regressions (`JOIN_SELF_REFRESH`, `STALE_RENAME_SHARE`, `422 EXTRA_FORBIDDEN`)

    func testJoinFriendBoardDoesNotPersistKeptGroupBeforePostSucceedsOrOnPackChanged() async {
        // Nested 409 daily_pack_changed on Join Y must keep settled group X unchanged and return packChanged = true.
        let storeFail = makeIsolatedStore()
        storeFail.saveKeptGroupCode("grp545xxx")
        var checkedKeptDuringPost: String?
        let vmFail = DailyGameGroupBoardViewModel12619(
            submitter: { _, _ in
                checkedKeptDuringPost = storeFail.keptGroupCode
                throw APIError.httpError(
                    statusCode: 409,
                    body: #"{"detail":{"reason":"daily_pack_changed","day":"2026-12-21","message":"Today's game was updated."}}"#
                )
            }
        )
        let failRes = await vmFail.autoAddFinishedScoreDetailed(
            dayPT: "2026-12-21",
            answers: [0, 1, 64],
            stepTimes: [10, 12, 14],
            incomingGroupCode: "grp545yyy",
            store: storeFail,
            playerNumberGenerator: { 4100 },
            packVersion: "pv-v1"
        )
        XCTAssertEqual(checkedKeptDuringPost, "grp545xxx", "Join Y must not persist Y as kept group before POST succeeds")
        XCTAssertFalse(failRes.posted)
        XCTAssertTrue(failRes.packChanged)
        XCTAssertFalse(failRes.staleIgnored)
        XCTAssertEqual(storeFail.keptGroupCode, "grp545xxx")
        XCTAssertFalse(storeFail.hasSubmitted(groupCode: "grp545yyy", dayPT: "2026-12-21"))

        // Matching success on Join Y persists Y only after POST succeeds and does not mark itself stale.
        let storeOK = makeIsolatedStore()
        storeOK.saveKeptGroupCode("grp545xxx")
        let boardY = makeBoardResponse(groupCode: "grp545yyy", nickname: "Player 4101", packVersion: "pv-v2")
        let vmOK = DailyGameGroupBoardViewModel12619(
            submitter: { _, _ in boardY }
        )
        let okRes = await vmOK.autoAddFinishedScoreDetailed(
            dayPT: "2026-12-21",
            answers: [0, 1, 64],
            stepTimes: [10, 12, 14],
            incomingGroupCode: "grp545yyy",
            store: storeOK,
            playerNumberGenerator: { 4101 },
            packVersion: "pv-v2"
        )
        XCTAssertTrue(okRes.posted)
        XCTAssertFalse(okRes.packChanged)
        XCTAssertFalse(okRes.staleIgnored)
        XCTAssertEqual(storeOK.keptGroupCode, "grp545yyy")
        XCTAssertTrue(storeOK.hasSubmitted(groupCode: "grp545yyy", dayPT: "2026-12-21"))
        XCTAssertEqual(vmOK.state, .loaded(boardY))
    }

    func testStaleRenameSupersededByJoinYReturnsStaleIgnoredAcrossAllFiveOutcomes() async {
        let outcomes: [(String, () throws -> DailyGameGroupBoardResponse12619)] = [
            ("success", { self.makeBoardResponse(groupCode: "grp545ren", nickname: "Morgan", entryId: 901, entryKey: "k901", packVersion: "pv-v2") }),
            ("name409", { throw APIError.httpError(statusCode: 409, body: Self.duplicateName409Body) }),
            ("refused422", { throw APIError.httpError(statusCode: 422, body: Self.nicknameRefused422Body) }),
            ("pack409", { throw APIError.httpError(statusCode: 409, body: Self.nestedPackChangedBody) }),
            ("server500", { throw APIError.httpError(statusCode: 500, body: "Internal Server Error") }),
        ]

        for (label, produceResult) in outcomes {
            let store = makeIsolatedStore()
            store.saveKeptGroupCode("grp545ren")
            store.recordSubmitted(groupCode: "grp545ren", dayPT: "2026-12-21", nickname: "Player 1111", entryId: 901, entryKey: "k901", packVersion: "pv-v2")

            var renameCont: CheckedContinuation<DailyGameGroupBoardResponse12619, Error>?
            var joinCont: CheckedContinuation<DailyGameGroupBoardResponse12619, Error>?
            let vm = DailyGameGroupBoardViewModel12619(
                submitter: { _, _ in
                    try await withCheckedThrowingContinuation { cont in
                        joinCont = cont
                    }
                },
                renamer: { _, _, _, _ in
                    try await withCheckedThrowingContinuation { cont in
                        renameCont = cont
                    }
                }
            )
            let refreshGenBefore = vm.boardRefreshGeneration

            let patchTask = Task {
                await vm.commitSendName15642Detailed(
                    dayPT: "2026-12-21",
                    answers: [0, 1, 64],
                    stepTimes: [10, 12, 14],
                    incomingGroupCode: "grp545ren",
                    rawName: "Morgan",
                    store: store,
                    packVersion: "pv-v2"
                )
            }
            await Task.yield()
            let joinTask = Task {
                await vm.autoAddFinishedScoreDetailed(
                    dayPT: "2026-12-21",
                    answers: [0, 1, 64],
                    stepTimes: [10, 12, 14],
                    incomingGroupCode: "grp545yyy",
                    store: store,
                    playerNumberGenerator: { 4200 },
                    packVersion: "pv-v2"
                )
            }
            await Task.yield()
            // Join Y increments submitGeneration without changing boardRefreshGeneration.
            XCTAssertEqual(vm.boardRefreshGeneration, refreshGenBefore)

            do {
                let b = try produceResult()
                renameCont?.resume(returning: b)
            } catch {
                renameCont?.resume(throwing: error)
            }
            let patchRes = await patchTask.value
            XCTAssertTrue(patchRes.staleIgnored, "[\(label)] superseded PATCH must return staleIgnored = true")
            XCTAssertFalse(patchRes.posted, "[\(label)] superseded PATCH must return posted = false")
            XCTAssertFalse(patchRes.blockedByNameError)
            XCTAssertFalse(patchRes.packChanged)
            XCTAssertNil(store.boardName, "[\(label)] stale PATCH must not save boardName")
            XCTAssertFalse(store.hasAnsweredSendNameAsk, "[\(label)] stale PATCH must not mark ask answered")

            joinCont?.resume(returning: makeBoardResponse(groupCode: "grp545yyy", nickname: "Player 4200", packVersion: "pv-v2"))
            let joinRes = await joinTask.value
            XCTAssertTrue(joinRes.posted, "[\(label)] newer Join Y must still succeed")
        }
    }

    func testExtraForbidden422WithoutOverlapRoutesToGenericFailureWithoutNameChanges() async {
        let extraForbiddenBody =
            #"{"detail":[{"type":"extra_forbidden","loc":["body","pack_version"],"msg":"Extra inputs are not permitted"}]}"#
        let store = makeIsolatedStore()
        store.saveBoardName("Casey")

        let vm = DailyGameGroupBoardViewModel12619(
            submitter: { _, _ in
                throw APIError.httpError(statusCode: 422, body: extraForbiddenBody)
            }
        )

        let manualRes = await vm.addScoreToBoardDetailed(
            dayPT: "2026-12-21",
            answers: [0, 1, 64],
            stepTimes: [10, 12, 14],
            groupCode: "extra545mn",
            boardName: "Casey",
            store: store,
            packVersion: "pv-v1"
        )
        XCTAssertFalse(manualRes.posted)
        XCTAssertFalse(manualRes.blockedByNameError)
        XCTAssertFalse(manualRes.packChanged)
        XCTAssertFalse(manualRes.staleIgnored)
        XCTAssertEqual(vm.submissionError, "Could not add your score right now.")
        XCTAssertEqual(store.boardName, "Casey")

        let autoRes = await vm.autoAddFinishedScoreDetailed(
            dayPT: "2026-12-21",
            answers: [0, 1, 64],
            stepTimes: [10, 12, 14],
            incomingGroupCode: "extra545au",
            store: store,
            playerNumberGenerator: { 4300 },
            packVersion: "pv-v1"
        )
        XCTAssertFalse(autoRes.posted)
        XCTAssertFalse(autoRes.packChanged)
        XCTAssertFalse(autoRes.staleIgnored)
        XCTAssertEqual(store.boardName, "Casey")

        let sendRes = await vm.commitSendName15642Detailed(
            dayPT: "2026-12-21",
            answers: [0, 1, 64],
            stepTimes: [10, 12, 14],
            incomingGroupCode: "extra545sn",
            rawName: "Morgan",
            store: store,
            packVersion: "pv-v1"
        )
        XCTAssertFalse(sendRes.posted)
        XCTAssertFalse(sendRes.blockedByNameError)
        XCTAssertFalse(sendRes.packChanged)
        XCTAssertFalse(sendRes.staleIgnored)
        XCTAssertEqual(store.boardName, "Casey")
        XCTAssertFalse(store.hasAnsweredSendNameAsk)

        // Checker 7909612557 SHARE_AFTER_REJECTED_SEND: prepareChallengeSendDetailed (explicit-name Send)
        // and autoAddFinishedScoreDetailed (Skip, including generated name refused twice) must return posted == false.
        let prepRes = await vm.prepareChallengeSendDetailed(
            dayPT: "2026-12-21",
            answers: [0, 1, 64],
            stepTimes: [10, 12, 14],
            incomingGroupCode: "extra545pr",
            boardName: "Casey",
            store: store,
            packVersion: "pv-v1"
        )
        XCTAssertFalse(prepRes.posted)
        XCTAssertFalse(prepRes.blockedByNameError)
        XCTAssertFalse(prepRes.packChanged)
        XCTAssertFalse(prepRes.staleIgnored)

        let storeTwice = makeIsolatedStore()
        var num = 4400
        let vmTwice = DailyGameGroupBoardViewModel12619(
            submitter: { _, _ in
                throw APIError.httpError(statusCode: 409, body: Self.duplicateName409Body)
            }
        )
        let skipRes = await vmTwice.autoAddFinishedScoreDetailed(
            dayPT: "2026-12-21",
            answers: [0, 1, 64],
            stepTimes: [10, 12, 14],
            incomingGroupCode: "skip545two",
            store: storeTwice,
            playerNumberGenerator: {
                num += 1
                return num
            },
            packVersion: "pv-v1"
        )
        XCTAssertFalse(skipRes.posted, "Generated name refused twice on Skip must report posted == false")
        XCTAssertTrue(skipRes.blockedByNameError, "Generated name refused twice on Skip must preserve final name refusal")
        XCTAssertFalse(skipRes.packChanged)
        XCTAssertFalse(skipRes.staleIgnored)
        XCTAssertFalse(storeTwice.hasSubmitted(groupCode: "skip545two", dayPT: "2026-12-21"))
    }

    func testSendSkipAndAddScoreOutcomeRoutingPreserves654BAndDistinguishesAllFailures() async {
        // 1. Send (remembered name) + 503 -> .offerInviteWithRetry (654 B preserved), retry succeeds once with playedPackVersion.
        let store503 = makeIsolatedStore()
        store503.saveBoardName("Casey")
        let vm503 = DailyGameGroupBoardViewModel12619(
            submitter: { _, _ in throw APIError.httpError(statusCode: 503, body: "Unavailable") },
            snapshotStore: store503
        )
        let send503 = await vm503.prepareChallengeSendDetailed(
            dayPT: "2026-12-21",
            answers: [0, 1, 64],
            stepTimes: [10, 12, 14],
            incomingGroupCode: "send503grp",
            boardName: "Casey",
            store: store503,
            packVersion: "pv-played"
        )
        let send503Action = DailyGameView12619.challengeSendAction545(
            groupCode: send503.groupCode,
            nickname: store503.boardName,
            posted: send503.posted,
            blockedByNameError: send503.blockedByNameError,
            packChanged: send503.packChanged,
            clientError: send503.clientError,
            staleIgnored: send503.staleIgnored,
            errorMessage: vm503.submissionError
        )
        XCTAssertEqual(
            send503Action,
            .offerInviteWithRetry(
                groupCode: "send503grp",
                nickname: "Casey",
                retryError: "Could not add your score right now."
            )
        )
        XCTAssertFalse(store503.hasSubmitted(groupCode: "send503grp", dayPT: "2026-12-21"))

        let retryRecorder = SendRecorder()
        let autoSender = DailyGameBoardAutoSenderCall211(
            store: store503,
            tracker: makeIsolatedTracker(),
            submitter: { code, submission in
                retryRecorder.calls.append((code, submission))
                return self.makeBoardResponse(groupCode: code, nickname: submission.nickname, packVersion: "pv-played")
            },
            codeGenerator: { "send503grp" },
            playerNumberGenerator: { 4501 }
        )
        let firstRetry = await autoSender.sendFinishedGame(
            dayPT: "2026-12-21",
            answers: [0, 1, 64],
            stepTimes: [10, 12, 14],
            incomingGroupCode: "send503grp",
            packVersion: "pv-played"
        )
        let secondRetry = await autoSender.sendFinishedGame(
            dayPT: "2026-12-21",
            answers: [0, 1, 64],
            stepTimes: [10, 12, 14],
            incomingGroupCode: "send503grp",
            packVersion: "pv-played"
        )
        XCTAssertEqual(retryRecorder.calls.count, 1, "Retry must not double-post")
        XCTAssertEqual(retryRecorder.calls.first?.submission.packVersion, "pv-played")
        if case .sent(_, _, _) = firstRetry {} else {
            XCTFail("Expected .sent on retry, got \(firstRetry)")
        }
        if case .alreadySent(_, _) = secondRetry {} else {
            XCTFail("Expected .alreadySent on second retry, got \(secondRetry)")
        }

        // RETRY_ACCEPTED_BUT_ERROR_REMAINS & RETRY_ACCEPTED_AFTER_REFRESH: successful retry clears
        // the matching failed attempt's submissionError (even if a read/load bumped submitGeneration
        // while the retry was in flight) without erasing a newer error (higher submissionErrorGeneration).
        XCTAssertEqual(vm503.submissionError, "Could not add your score right now.")
        let errorGenBeforeRetry = vm503.submissionErrorGeneration
        // Interleaved read bumps submitGeneration, NOT submissionErrorGeneration.
        let readVM = DailyGameGroupBoardViewModel12619(
            loader: { groupCode, day in self.makeBoardResponse(groupCode: groupCode, nickname: "Casey", packVersion: "pv-played") },
            submitter: { _, _ in throw APIError.httpError(statusCode: 503, body: "Unavailable") },
            snapshotStore: makeIsolatedStore()
        )
        let readFailRes = await readVM.prepareChallengeSendDetailed(
            dayPT: "2026-12-21",
            answers: [0, 1, 64],
            stepTimes: [10, 12, 14],
            incomingGroupCode: "send503rdg",
            boardName: "Casey",
            store: makeIsolatedStore(),
            packVersion: "pv-played"
        )
        XCTAssertFalse(readFailRes.posted)
        let capturedErrGen = readVM.submissionErrorGeneration
        let submitGenBeforeRead = readVM.submitGeneration
        await readVM.load(groupCode: "send503rdg", day: "2026-12-21")
        XCTAssertGreaterThan(readVM.submitGeneration, submitGenBeforeRead)
        XCTAssertEqual(readVM.submissionErrorGeneration, capturedErrGen)
        readVM.clearSubmissionErrorIfMatching(errorGeneration: capturedErrGen)
        XCTAssertNil(readVM.submissionError, "Interleaved read must not prevent matching retry recovery from clearing submissionError")

        let cardHostBefore = hostForMeasurement(
            DailyGameGroupBoardCard12619(vm: vm503, groupCode: "send503grp", day: "2026-12-21")
        )
        cardHostBefore.view.frame = CGRect(x: 0, y: 0, width: 390, height: 600)
        cardHostBefore.view.layoutIfNeeded()
        XCTAssertEqual(vm503.submissionError, "Could not add your score right now.")

        vm503.clearSubmissionErrorIfMatching(errorGeneration: errorGenBeforeRetry)
        XCTAssertNil(vm503.submissionError, "Matching retry recovery must clear stale submissionError rendered on DailyGameGroupBoardCard12619")
        let cardHostAfter = hostForMeasurement(
            DailyGameGroupBoardCard12619(vm: vm503, groupCode: "send503grp", day: "2026-12-21")
        )
        cardHostAfter.view.frame = CGRect(x: 0, y: 0, width: 390, height: 600)
        cardHostAfter.view.layoutIfNeeded()
        XCTAssertNil(vm503.submissionError)

        // Newer failed attempt bumps submissionErrorGeneration; stale recovery generation must NOT erase it.
        let newerErrVM = DailyGameGroupBoardViewModel12619(
            submitter: { _, _ in throw APIError.httpError(statusCode: 503, body: "Unavailable") },
            snapshotStore: makeIsolatedStore()
        )
        let staleErrorGen = newerErrVM.submissionErrorGeneration
        let newerRes = await newerErrVM.prepareChallengeSendDetailed(
            dayPT: "2026-12-21",
            answers: [0, 1, 64],
            stepTimes: [10, 12, 14],
            incomingGroupCode: "newerr503g",
            boardName: "Casey",
            store: makeIsolatedStore(),
            packVersion: "pv-played"
        )
        XCTAssertFalse(newerRes.posted)
        XCTAssertEqual(newerErrVM.submissionError, "Could not add your score right now.")
        newerErrVM.clearSubmissionErrorIfMatching(errorGeneration: staleErrorGen)
        XCTAssertEqual(
            newerErrVM.submissionError,
            "Could not add your score right now.",
            "Older retry recovery must never erase a newer attempt's submissionError"
        )

        // 2. Skip + 503 -> .offerInviteWithRetry (654 B preserved) with zero recorded post.
        let storeSkip503 = makeIsolatedStore()
        let skip503 = await vm503.autoAddFinishedScoreDetailed(
            dayPT: "2026-12-21",
            answers: [0, 1, 64],
            stepTimes: [10, 12, 14],
            incomingGroupCode: "skip503grp",
            store: storeSkip503,
            playerNumberGenerator: { 4502 },
            packVersion: "pv-played"
        )
        let skip503Action = DailyGameView12619.challengeSendAction545(
            groupCode: skip503.groupCode,
            nickname: skip503.nickname,
            posted: skip503.posted,
            blockedByNameError: skip503.blockedByNameError,
            packChanged: skip503.packChanged,
            clientError: skip503.clientError,
            staleIgnored: skip503.staleIgnored,
            errorMessage: vm503.submissionError
        )
        XCTAssertEqual(
            skip503Action,
            .offerInviteWithRetry(
                groupCode: "skip503grp",
                nickname: "Player 4502",
                retryError: "Could not add your score right now."
            )
        )
        XCTAssertFalse(storeSkip503.hasSubmitted(groupCode: "skip503grp", dayPT: "2026-12-21"))

        // 3. Skip + 2x generated-name 409 -> .promptNameCorrection (NO share).
        let storeSkip409 = makeIsolatedStore()
        var num = 4510
        let vmName409 = DailyGameGroupBoardViewModel12619(
            submitter: { _, _ in throw APIError.httpError(statusCode: 409, body: Self.duplicateName409Body) }
        )
        let skip409 = await vmName409.autoAddFinishedScoreDetailed(
            dayPT: "2026-12-21",
            answers: [0, 1, 64],
            stepTimes: [10, 12, 14],
            incomingGroupCode: "skip409grp",
            store: storeSkip409,
            playerNumberGenerator: {
                num += 1
                return num
            },
            packVersion: "pv-played"
        )
        XCTAssertEqual(
            DailyGameView12619.challengeSendAction545(
                groupCode: skip409.groupCode,
                nickname: skip409.nickname,
                posted: skip409.posted,
                blockedByNameError: skip409.blockedByNameError,
                packChanged: skip409.packChanged,
                clientError: skip409.clientError,
                staleIgnored: skip409.staleIgnored,
                errorMessage: vmName409.submissionError
            ),
            .promptNameCorrection(groupCode: "skip409grp")
        )

        // 4. Send / Skip + 422 EXTRA_FORBIDDEN -> .showRejectedWithoutShare (NO share).
        let extraBody = #"{"detail":[{"type":"extra_forbidden","loc":["body","pack_version"],"msg":"Extra inputs are not permitted"}]}"#
        let vmExtra = DailyGameGroupBoardViewModel12619(
            submitter: { _, _ in throw APIError.httpError(statusCode: 422, body: extraBody) }
        )
        let extraSend = await vmExtra.prepareChallengeSendDetailed(
            dayPT: "2026-12-21",
            answers: [0, 1, 64],
            stepTimes: [10, 12, 14],
            incomingGroupCode: "ext545send",
            boardName: "Casey",
            store: makeIsolatedStore(),
            packVersion: "pv-played"
        )
        XCTAssertEqual(
            DailyGameView12619.challengeSendAction545(
                groupCode: extraSend.groupCode,
                nickname: "Casey",
                posted: extraSend.posted,
                blockedByNameError: extraSend.blockedByNameError,
                packChanged: extraSend.packChanged,
                clientError: extraSend.clientError,
                staleIgnored: extraSend.staleIgnored,
                errorMessage: vmExtra.submissionError
            ),
            .showRejectedWithoutShare("Could not add your score right now.")
        )

        // 5. Nested 409 daily_pack_changed -> .requireFreshPlay (NO share).
        XCTAssertEqual(
            DailyGameView12619.challengeSendAction545(
                groupCode: "chg545grp",
                nickname: "Casey",
                posted: false,
                blockedByNameError: false,
                packChanged: true,
                clientError: true,
                staleIgnored: false,
                errorMessage: DailyGameGroupBoardViewModel12619.dailyPackChangedMessage
            ),
            .requireFreshPlay(DailyGameGroupBoardViewModel12619.dailyPackChangedMessage)
        )

        // 6. Stale reply -> .ignoreStale.
        XCTAssertEqual(
            DailyGameView12619.challengeSendAction545(
                groupCode: "stl545grp",
                nickname: "Casey",
                posted: false,
                blockedByNameError: false,
                packChanged: false,
                clientError: false,
                staleIgnored: true,
                errorMessage: nil
            ),
            .ignoreStale
        )

        // 7. Add Score remains distinct (never shares).
        XCTAssertEqual(
            DailyGameView12619.addScoreAction545(
                groupCode: "add545grp",
                nickname: "Casey",
                posted: false,
                blockedByNameError: false,
                packChanged: false,
                staleIgnored: false,
                errorMessage: "Could not add your score right now."
            ),
            .showFailure("Could not add your score right now.")
        )
        XCTAssertEqual(
            DailyGameView12619.addScoreAction545(
                groupCode: "add545grp",
                nickname: "Casey",
                posted: false,
                blockedByNameError: true,
                packChanged: false,
                staleIgnored: false,
                errorMessage: "Pick a different name."
            ),
            .promptNameCorrection(groupCode: "add545grp")
        )
        XCTAssertEqual(
            DailyGameView12619.addScoreAction545(
                groupCode: "add545grp",
                nickname: "Casey",
                posted: false,
                blockedByNameError: false,
                packChanged: true,
                staleIgnored: false,
                errorMessage: DailyGameGroupBoardViewModel12619.dailyPackChangedMessage
            ),
            .requireFreshPlay(DailyGameGroupBoardViewModel12619.dailyPackChangedMessage)
        )
        XCTAssertEqual(
            DailyGameView12619.addScoreAction545(
                groupCode: "add545grp",
                nickname: "Casey",
                posted: false,
                blockedByNameError: false,
                packChanged: false,
                staleIgnored: true,
                errorMessage: nil
            ),
            .ignoreStale
        )
        XCTAssertEqual(
            DailyGameView12619.addScoreAction545(
                groupCode: "add545grp",
                nickname: "Casey",
                posted: true,
                blockedByNameError: false,
                packChanged: false,
                staleIgnored: false,
                errorMessage: nil
            ),
            .posted(groupCode: "add545grp", nickname: "Casey")
        )
    }

    // MARK: - Checker 7910541309 regressions (`RETRY_PENDING_GROUP`, `LATE_PUBLIC_READ_SHARE`, `LATER_BOARD_CONFLICT`)

    func testLaterBoardReadRejectsConflictingVersionTotalOrStepsAndAcceptsUnchanged() async {
        func makeBoard(packVersion: String?, points: Int, stepPoints: [Int]) -> DailyGameGroupBoardResponse12619 {
            DailyGameGroupBoardResponse12619(
                day: "2026-12-21",
                editionCode: "2026-12-21",
                groupCode: "conf545grp",
                entries: [
                    DailyGameGroupBoardEntry12619(
                        entryId: 777,
                        nickname: "Casey",
                        answers: [0, 1, 64],
                        stepTimes: [10, 12, 14],
                        points: points,
                        stepPoints: stepPoints,
                        totalTimeSeconds: 36
                    )
                ],
                entryId: 777,
                entryKey: "key-777",
                packVersion: packVersion
            )
        }

        let confirmed = makeBoard(packVersion: "pv-v1", points: 180, stepPoints: [60, 60, 60])
        var nextLoad = confirmed
        let vm = DailyGameGroupBoardViewModel12619(
            loader: { _, _ in nextLoad },
            submitter: { _, _ in confirmed },
            snapshotStore: makeIsolatedStore()
        )

        let posted = await vm.submit(
            groupCode: "conf545grp",
            submission: DailyGameGroupEntrySubmission12619(
                day: "2026-12-21",
                nickname: "Casey",
                answers: [0, 1, 64],
                stepTimes: [10, 12, 14],
                packVersion: "pv-v1"
            )
        )
        XCTAssertTrue(posted)
        XCTAssertEqual(vm.state, .loaded(confirmed))

        // 4 conflicting reads: altered steps at equal total, higher total, lower total, explicit version mismatch.
        let conflicts: [(String, DailyGameGroupBoardResponse12619)] = [
            ("equalTotalAlteredSteps", makeBoard(packVersion: "pv-v1", points: 180, stepPoints: [50, 70, 60])),
            ("higherTotal", makeBoard(packVersion: "pv-v1", points: 200, stepPoints: [70, 70, 60])),
            ("lowerTotal", makeBoard(packVersion: "pv-v1", points: 150, stepPoints: [50, 50, 50])),
            ("versionMismatch", makeBoard(packVersion: "pv-v2", points: 180, stepPoints: [60, 60, 60])),
        ]
        for (label, badBoard) in conflicts {
            nextLoad = badBoard
            await vm.load(groupCode: "conf545grp", day: "2026-12-21")
            XCTAssertEqual(vm.state, .loaded(confirmed), "[\(label)] conflicting later board read must not overwrite confirmed self row")
            XCTAssertEqual(vm.refreshError, DailyGameGroupBoardViewModel12619.dailyPackChangedMessage, "[\(label)] expected conflict refreshError")
        }

        // Unchanged read is accepted cleanly.
        nextLoad = confirmed
        await vm.load(groupCode: "conf545grp", day: "2026-12-21")
        XCTAssertEqual(vm.state, .loaded(confirmed))
        XCTAssertNil(vm.refreshError)
    }

    func testLatePublicReadShareGuardBlocksStaleInvitationsAfterJoinOrStartFresh() {
        // Unchanged state permits queueing the invitation.
        XCTAssertTrue(
            DailyGameView12619.shouldQueueShareAfterPublicRead545(
                isFinished: true,
                currentDayPT: "2026-12-21",
                expectedDayPT: "2026-12-21",
                currentPackVersion: "pv-v1",
                expectedPackVersion: "pv-v1",
                hasPackChangedMessage: false,
                currentSubmitGeneration: 2,
                expectedSubmitGeneration: 2,
                currentRefreshGeneration: 1,
                expectedRefreshGeneration: 1
            )
        )
        // Join Y incremented submitGeneration -> blocked.
        XCTAssertFalse(
            DailyGameView12619.shouldQueueShareAfterPublicRead545(
                isFinished: true,
                currentDayPT: "2026-12-21",
                expectedDayPT: "2026-12-21",
                currentPackVersion: "pv-v1",
                expectedPackVersion: "pv-v1",
                hasPackChangedMessage: false,
                currentSubmitGeneration: 3,
                expectedSubmitGeneration: 2,
                currentRefreshGeneration: 1,
                expectedRefreshGeneration: 1
            )
        )
        // Pack changed message set -> blocked.
        XCTAssertFalse(
            DailyGameView12619.shouldQueueShareAfterPublicRead545(
                isFinished: true,
                currentDayPT: "2026-12-21",
                expectedDayPT: "2026-12-21",
                currentPackVersion: "pv-v1",
                expectedPackVersion: "pv-v1",
                hasPackChangedMessage: true,
                currentSubmitGeneration: 2,
                expectedSubmitGeneration: 2,
                currentRefreshGeneration: 1,
                expectedRefreshGeneration: 1
            )
        )
        // Start fresh moved phase off finished / bumped refreshGeneration / switched packVersion -> blocked.
        XCTAssertFalse(
            DailyGameView12619.shouldQueueShareAfterPublicRead545(
                isFinished: false,
                currentDayPT: "2026-12-21",
                expectedDayPT: "2026-12-21",
                currentPackVersion: "pv-v2",
                expectedPackVersion: "pv-v1",
                hasPackChangedMessage: false,
                currentSubmitGeneration: 3,
                expectedSubmitGeneration: 2,
                currentRefreshGeneration: 2,
                expectedRefreshGeneration: 1
            )
        )
    }

    func testExplicitRetryPostsToPendingGroupYWhenGroupXWasAlreadySubmitted() async {
        let store = makeIsolatedStore()
        store.recordSubmitted(groupCode: "prior545gr", dayPT: "2026-12-21", nickname: "Casey", entryId: 10, entryKey: "k10")
        let recorder = SendRecorder()
        let sender = DailyGameBoardAutoSenderCall211(
            store: store,
            tracker: makeIsolatedTracker(),
            submitter: { code, submission in
                recorder.calls.append((code, submission))
                return self.makeBoardResponse(groupCode: code, nickname: submission.nickname, packVersion: "pv-v1")
            },
            codeGenerator: { "pend545yyy" },
            playerNumberGenerator: { 4601 }
        )

        let outcome = await sender.sendFinishedGame(
            dayPT: "2026-12-21",
            answers: [0, 1, 64],
            stepTimes: [10, 12, 14],
            incomingGroupCode: "pend545yyy",
            packVersion: "pv-v1"
        )
        XCTAssertEqual(recorder.calls.count, 1)
        XCTAssertEqual(recorder.calls.first?.groupCode, "pend545yyy")
        XCTAssertEqual(recorder.calls.first?.submission.packVersion, "pv-v1")
        XCTAssertTrue(store.hasSubmitted(groupCode: "prior545gr", dayPT: "2026-12-21"))
        XCTAssertTrue(store.hasSubmitted(groupCode: "pend545yyy", dayPT: "2026-12-21"))
        if case .sent(let code, _, _) = outcome {
            XCTAssertEqual(code, "pend545yyy")
        } else {
            XCTFail("Expected .sent for pending group Y retry, got \(outcome)")
        }
    }

    // MARK: - Checker 7911210863 regressions (`AUTO_READBACK_CONFLICT`, `lastAcceptedBoard` lifecycle)

    func testAutoSenderAcceptedBoardSnapshotSurvivesGroupSwitchAndRejectsConflicts() async {
        func makeBoard(
            groupCode: String,
            packVersion: String?,
            entryId: Int = 777,
            nickname: String = "Casey",
            points: Int = 180,
            stepPoints: [Int] = [60, 60, 60]
        ) -> DailyGameGroupBoardResponse12619 {
            DailyGameGroupBoardResponse12619(
                day: "2026-12-21",
                editionCode: "2026-12-21",
                groupCode: groupCode,
                entries: [
                    DailyGameGroupBoardEntry12619(
                        entryId: entryId,
                        nickname: nickname,
                        answers: [0, 1, 64],
                        stepTimes: [10, 12, 14],
                        points: points,
                        stepPoints: stepPoints,
                        totalTimeSeconds: 36
                    )
                ],
                entryId: entryId,
                entryKey: "key-\(entryId)",
                packVersion: packVersion
            )
        }

        let accepted = makeBoard(groupCode: "auto545grp", packVersion: "pv-v1", entryId: 777, nickname: "Casey", points: 180, stepPoints: [60, 60, 60])
        let otherGroup = makeBoard(groupCode: "other545gr", packVersion: "pv-v1", entryId: 901, nickname: "Robin", points: 120, stepPoints: [40, 40, 40])
        let store = makeIsolatedStore()
        let sender = DailyGameBoardAutoSenderCall211(
            store: store,
            tracker: makeIsolatedTracker(),
            submitter: { _, _ in accepted },
            codeGenerator: { "auto545grp" },
            playerNumberGenerator: { 4701 }
        )

        let outcome = await sender.sendFinishedGame(
            dayPT: "2026-12-21",
            answers: [0, 1, 64],
            stepTimes: [10, 12, 14],
            preferredNickname: "Casey",
            incomingGroupCode: "auto545grp",
            packVersion: "pv-v1"
        )
        guard case .sent(let syncedCode, let syncedNickname, let explicitEntryId) = outcome else {
            XCTFail("Expected .sent, got \(outcome)")
            return
        }
        XCTAssertEqual(sender.lastAcceptedBoard, accepted)

        var nextLoad = otherGroup
        let groupVM = DailyGameGroupBoardViewModel12619(
            loader: { _, _ in nextLoad },
            submitter: { _, _ in accepted },
            snapshotStore: store
        )
        groupVM.recordConfirmedSelfSnapshot(
            board: accepted,
            entryId: explicitEntryId,
            nickname: syncedNickname
        )

        // Switching to another group and back must NOT drop the confirmed snapshot for auto545grp.
        await groupVM.load(groupCode: "other545gr", day: "2026-12-21")
        XCTAssertEqual(groupVM.state, .loaded(otherGroup))
        XCTAssertNil(groupVM.refreshError)

        let conflicts: [(String, DailyGameGroupBoardResponse12619)] = [
            ("equalTotalAlteredSteps", makeBoard(groupCode: syncedCode, packVersion: "pv-v1", points: 180, stepPoints: [50, 70, 60])),
            ("higherTotal", makeBoard(groupCode: syncedCode, packVersion: "pv-v1", points: 200, stepPoints: [70, 70, 60])),
            ("lowerTotal", makeBoard(groupCode: syncedCode, packVersion: "pv-v1", points: 150, stepPoints: [50, 50, 50])),
            ("versionMismatch", makeBoard(groupCode: syncedCode, packVersion: "pv-v2", points: 180, stepPoints: [60, 60, 60])),
        ]
        for (label, badBoard) in conflicts {
            nextLoad = badBoard
            await groupVM.load(groupCode: syncedCode, day: "2026-12-21")
            XCTAssertEqual(
                groupVM.state,
                .failed(DailyGameGroupBoardViewModel12619.dailyPackChangedMessage),
                "[\(label)] conflicting read after group switch must fail rather than load bad board or stay stuck loading"
            )
            XCTAssertEqual(
                groupVM.refreshError,
                DailyGameGroupBoardViewModel12619.dailyPackChangedMessage,
                "[\(label)] expected conflict refreshError"
            )
        }

        // Aligned read loads cleanly.
        nextLoad = accepted
        await groupVM.load(groupCode: syncedCode, day: "2026-12-21")
        XCTAssertEqual(groupVM.state, .loaded(accepted))
        XCTAssertNil(groupVM.refreshError)

        // While already loaded for syncedCode, a conflicting read preserves the aligned board.
        nextLoad = conflicts[0].1
        await groupVM.load(groupCode: syncedCode, day: "2026-12-21")
        XCTAssertEqual(groupVM.state, .loaded(accepted))
        XCTAssertEqual(groupVM.refreshError, DailyGameGroupBoardViewModel12619.dailyPackChangedMessage)

        // invalidatePendingSubmissions clears both lastAcceptedBoard and confirmedSelfSnapshots.
        sender.invalidatePendingSubmissions()
        XCTAssertNil(sender.lastAcceptedBoard)

        groupVM.invalidatePendingSubmissions()
        nextLoad = conflicts[3].1
        await groupVM.load(groupCode: syncedCode, day: "2026-12-21")
        XCTAssertEqual(groupVM.state, .loaded(conflicts[3].1))
        XCTAssertNil(groupVM.refreshError)
    }

    func testAutoSenderInvalidatesLastAcceptedBoardAndMatchesExplicitEntryId() async {
        let boardWithTwoEntries = DailyGameGroupBoardResponse12619(
            day: "2026-12-21",
            editionCode: "2026-12-21",
            groupCode: "id545match",
            entries: [
                DailyGameGroupBoardEntry12619(
                    entryId: 101,
                    nickname: "Other",
                    answers: [1, 0, 10],
                    stepTimes: [5, 5, 5],
                    points: 40,
                    stepPoints: [20, 10, 10],
                    totalTimeSeconds: 15
                ),
                DailyGameGroupBoardEntry12619(
                    entryId: 202,
                    nickname: "Casey",
                    answers: [0, 1, 64],
                    stepTimes: [10, 12, 14],
                    points: 180,
                    stepPoints: [60, 60, 60],
                    totalTimeSeconds: 36
                ),
            ],
            entryId: 202,
            entryKey: "key-202",
            packVersion: "pv-v1"
        )
        let renamedConflict = DailyGameGroupBoardResponse12619(
            day: "2026-12-21",
            editionCode: "2026-12-21",
            groupCode: "id545match",
            entries: [
                boardWithTwoEntries.entries[0],
                DailyGameGroupBoardEntry12619(
                    entryId: 202,
                    nickname: "Casey",
                    answers: [0, 1, 64],
                    stepTimes: [10, 12, 14],
                    points: 180,
                    stepPoints: [55, 65, 60],
                    totalTimeSeconds: 36
                ),
            ],
            entryId: 202,
            entryKey: "key-202",
            packVersion: "pv-v1"
        )
        let vm = DailyGameGroupBoardViewModel12619(
            loader: { _, _ in renamedConflict },
            submitter: { _, _ in boardWithTwoEntries },
            snapshotStore: makeIsolatedStore()
        )
        vm.recordConfirmedSelfSnapshot(board: boardWithTwoEntries, entryId: 202, nickname: "")
        await vm.load(groupCode: "id545match", day: "2026-12-21")
        XCTAssertEqual(vm.state, .failed(DailyGameGroupBoardViewModel12619.dailyPackChangedMessage))
        XCTAssertEqual(vm.refreshError, DailyGameGroupBoardViewModel12619.dailyPackChangedMessage)
    }

    // MARK: - Coordinator 7911441479 / 7911517187 & Checker 7911508286 regressions

    func testRemountAlreadySentLoadsPersistedConfirmedSnapshotAndRejectsConflictingGet() async {
        func makeBoard(packVersion: String?, points: Int = 180, stepPoints: [Int] = [60, 60, 60]) -> DailyGameGroupBoardResponse12619 {
            DailyGameGroupBoardResponse12619(
                day: "2026-12-21",
                editionCode: "2026-12-21",
                groupCode: "remnt545gr",
                entries: [
                    DailyGameGroupBoardEntry12619(
                        entryId: 333,
                        nickname: "Casey",
                        answers: [0, 1, 64],
                        stepTimes: [10, 12, 14],
                        points: points,
                        stepPoints: stepPoints,
                        totalTimeSeconds: 36
                    )
                ],
                entryId: 333,
                entryKey: "key-333",
                packVersion: packVersion
            )
        }

        let store = makeIsolatedStore()
        let accepted = makeBoard(packVersion: "pv-v1", points: 180, stepPoints: [60, 60, 60])
        let sender = DailyGameBoardAutoSenderCall211(
            store: store,
            tracker: makeIsolatedTracker(),
            submitter: { _, _ in accepted },
            codeGenerator: { "remnt545gr" },
            playerNumberGenerator: { 4801 }
        )
        let firstOutcome = await sender.sendFinishedGame(
            dayPT: "2026-12-21",
            answers: [0, 1, 64],
            stepTimes: [10, 12, 14],
            preferredNickname: "Casey",
            incomingGroupCode: "remnt545gr",
            packVersion: "pv-v1"
        )
        guard case .sent = firstOutcome else {
            XCTFail("Expected .sent, got \(firstOutcome)")
            return
        }

        // Remount: autoSender reports .alreadySent (skips snapshot recording in view), and a brand-new
        // DailyGameGroupBoardViewModel12619 is created sharing the same DailyGameGroupStore12619.
        let remountOutcome = await sender.sendFinishedGame(
            dayPT: "2026-12-21",
            answers: [0, 1, 64],
            stepTimes: [10, 12, 14],
            preferredNickname: "Casey",
            incomingGroupCode: "remnt545gr",
            packVersion: "pv-v1"
        )
        guard case .alreadySent = remountOutcome else {
            XCTFail("Expected .alreadySent on remount, got \(remountOutcome)")
            return
        }

        var nextLoad = accepted
        let remountedVM = DailyGameGroupBoardViewModel12619(
            loader: { _, _ in nextLoad },
            submitter: { _, _ in accepted },
            snapshotStore: store
        )
        await remountedVM.load(groupCode: "remnt545gr", day: "2026-12-21")
        XCTAssertEqual(remountedVM.state, .loaded(accepted))
        XCTAssertNil(remountedVM.refreshError)

        let conflicts: [(String, DailyGameGroupBoardResponse12619)] = [
            ("equalTotalAlteredSteps", makeBoard(packVersion: "pv-v1", points: 180, stepPoints: [50, 70, 60])),
            ("higherTotal", makeBoard(packVersion: "pv-v1", points: 200, stepPoints: [70, 70, 60])),
            ("lowerTotal", makeBoard(packVersion: "pv-v1", points: 150, stepPoints: [50, 50, 50])),
            ("versionMismatch", makeBoard(packVersion: "pv-v2", points: 180, stepPoints: [60, 60, 60])),
        ]
        for (label, badBoard) in conflicts {
            nextLoad = badBoard
            await remountedVM.load(groupCode: "remnt545gr", day: "2026-12-21")
            XCTAssertEqual(remountedVM.state, .loaded(accepted), "[\(label)] remounted VM must retain aligned board")
            XCTAssertEqual(remountedVM.refreshError, DailyGameGroupBoardViewModel12619.dailyPackChangedMessage, "[\(label)] expected conflict error")
        }

        // Clearing the day removes persisted snapshots without throwing.
        store.clearConfirmedSelfSnapshots(dayPT: "2026-12-21")
        XCTAssertNil(store.confirmedSelfSnapshot(groupCode: "remnt545gr", dayPT: "2026-12-21"))
    }

    func testAutoReadFirstConflictingGetReplacedByAcceptedAutoPostSnapshot() async {
        func makeBoard(packVersion: String?, points: Int, stepPoints: [Int]) -> DailyGameGroupBoardResponse12619 {
            DailyGameGroupBoardResponse12619(
                day: "2026-12-21",
                editionCode: "2026-12-21",
                groupCode: "readf545gr",
                entries: [
                    DailyGameGroupBoardEntry12619(
                        entryId: 444,
                        nickname: "Casey",
                        answers: [0, 1, 64],
                        stepTimes: [10, 12, 14],
                        points: points,
                        stepPoints: stepPoints,
                        totalTimeSeconds: 36
                    )
                ],
                entryId: 444,
                entryKey: "key-444",
                packVersion: packVersion
            )
        }

        let store = makeIsolatedStore()
        let conflicting = makeBoard(packVersion: "pv-v2", points: 180, stepPoints: [50, 70, 60])
        let accepted = makeBoard(packVersion: "pv-v1", points: 180, stepPoints: [60, 60, 60])
        var nextLoad = conflicting
        let vm = DailyGameGroupBoardViewModel12619(
            loader: { _, _ in nextLoad },
            submitter: { _, _ in accepted },
            snapshotStore: store
        )

        // Conflicting GET arrives first on idle VM and lands in .loaded(conflicting).
        await vm.load(groupCode: "readf545gr", day: "2026-12-21")
        XCTAssertEqual(vm.state, .loaded(conflicting))

        // Accepted auto 201 records confirmed snapshot -> must replace the conflicting .loaded board.
        vm.recordConfirmedSelfSnapshot(board: accepted, entryId: 444, nickname: "Casey")
        XCTAssertEqual(vm.state, .loaded(accepted))
        XCTAssertNil(vm.refreshError)

        // Subsequent conflicting GET is rejected while keeping the accepted 201 board visible.
        nextLoad = conflicting
        await vm.load(groupCode: "readf545gr", day: "2026-12-21")
        XCTAssertEqual(vm.state, .loaded(accepted))
        XCTAssertEqual(vm.refreshError, DailyGameGroupBoardViewModel12619.dailyPackChangedMessage)
    }

    func testFirstNamePostOrdinaryFailureRoutesTo654BWhileRenameAnd4xxStayBlocked() async {
        // 1. First-name POST (unsubmitted group) + 503 -> wasRename == false, clientError == false, 654 B invite with retry.
        let storeFirst503 = makeIsolatedStore()
        let vm503 = DailyGameGroupBoardViewModel12619(
            submitter: { _, _ in throw APIError.httpError(statusCode: 503, body: "Unavailable") },
            renamer: { _, _, _, _ in throw APIError.httpError(statusCode: 503, body: "Unavailable") },
            snapshotStore: storeFirst503
        )
        let first503 = await vm503.commitSendName15642Detailed(
            dayPT: "2026-12-21",
            answers: [0, 1, 64],
            stepTimes: [10, 12, 14],
            incomingGroupCode: "fname503gr",
            rawName: "Casey",
            store: storeFirst503,
            packVersion: "pv-v1"
        )
        XCTAssertFalse(first503.posted)
        XCTAssertFalse(first503.wasRename)
        XCTAssertFalse(first503.clientError)
        XCTAssertFalse(first503.blockedByNameError)
        XCTAssertFalse(first503.packChanged)
        XCTAssertFalse(storeFirst503.hasSubmitted(groupCode: "fname503gr", dayPT: "2026-12-21"))
        XCTAssertFalse(storeFirst503.hasAnsweredSendNameAsk)
        let first503Action = DailyGameView12619.challengeSendAction545(
            groupCode: first503.groupCode,
            nickname: first503.nickname,
            posted: first503.posted,
            blockedByNameError: first503.blockedByNameError,
            packChanged: first503.packChanged,
            clientError: first503.clientError,
            staleIgnored: first503.staleIgnored,
            errorMessage: vm503.submissionError
        )
        XCTAssertEqual(
            first503Action,
            .offerInviteWithRetry(
                groupCode: "fname503gr",
                nickname: "Casey",
                retryError: "Could not add your score right now."
            )
        )

        // 2. Rename of existing submitted entry + 503 -> wasRename == true (must NOT take 654 B invite path).
        let storeRename = makeIsolatedStore()
        storeRename.recordSubmitted(
            groupCode: "rname503gr",
            dayPT: "2026-12-21",
            nickname: "Player 4901",
            entryId: 501,
            entryKey: "key-501",
            packVersion: "pv-v1"
        )
        let rename503 = await vm503.commitSendName15642Detailed(
            dayPT: "2026-12-21",
            answers: [0, 1, 64],
            stepTimes: [10, 12, 14],
            incomingGroupCode: "rname503gr",
            rawName: "Casey",
            store: storeRename,
            packVersion: "pv-v1"
        )
        XCTAssertFalse(rename503.posted)
        XCTAssertTrue(rename503.wasRename)
        XCTAssertFalse(rename503.clientError)

        // 3. First-name POST + 422 nickname_refused -> blocked, no share.
        let storeRefused = makeIsolatedStore()
        let vmRefused = DailyGameGroupBoardViewModel12619(
            submitter: { _, _ in throw APIError.httpError(statusCode: 422, body: Self.nicknameRefused422Body) },
            snapshotStore: storeRefused
        )
        let refused = await vmRefused.commitSendName15642Detailed(
            dayPT: "2026-12-21",
            answers: [0, 1, 64],
            stepTimes: [10, 12, 14],
            incomingGroupCode: "fnref545gr",
            rawName: "Casey",
            store: storeRefused,
            packVersion: "pv-v1"
        )
        XCTAssertFalse(refused.posted)
        XCTAssertFalse(refused.wasRename)
        XCTAssertTrue(refused.blockedByNameError)
        XCTAssertTrue(refused.clientError)

        // 4. First-name POST + 422 EXTRA_FORBIDDEN -> clientError == true, no share.
        let storeExtra = makeIsolatedStore()
        let vmExtra = DailyGameGroupBoardViewModel12619(
            submitter: { _, _ in throw APIError.httpError(statusCode: 422, body: #"{"detail":[{"type":"extra_forbidden","msg":"Extra inputs are not permitted"}]}"#) },
            snapshotStore: storeExtra
        )
        let extra = await vmExtra.commitSendName15642Detailed(
            dayPT: "2026-12-21",
            answers: [0, 1, 64],
            stepTimes: [10, 12, 14],
            incomingGroupCode: "fnext545gr",
            rawName: "Casey",
            store: storeExtra,
            packVersion: "pv-v1"
        )
        XCTAssertFalse(extra.posted)
        XCTAssertFalse(extra.wasRename)
        XCTAssertFalse(extra.blockedByNameError)
        XCTAssertTrue(extra.clientError)

        // 5. First-name POST + 409 daily_pack_changed -> packChanged == true, no share.
        let storePack = makeIsolatedStore()
        let vmPack = DailyGameGroupBoardViewModel12619(
            submitter: { _, _ in
                throw APIError.httpError(
                    statusCode: 409,
                    body: #"{"detail":{"reason":"daily_pack_changed","day":"2026-12-21","message":"Today's game was updated."}}"#
                )
            },
            snapshotStore: storePack
        )
        let packErr = await vmPack.commitSendName15642Detailed(
            dayPT: "2026-12-21",
            answers: [0, 1, 64],
            stepTimes: [10, 12, 14],
            incomingGroupCode: "fnpck545gr",
            rawName: "Casey",
            store: storePack,
            packVersion: "pv-v1"
        )
        XCTAssertFalse(packErr.posted)
        XCTAssertFalse(packErr.wasRename)
        XCTAssertTrue(packErr.packChanged)
        XCTAssertTrue(packErr.clientError)
    }

    func testRetryJoinOverlapInvalidatesHeldAutoRetryWithoutDoublePostOrOverwrite() async {
        let store = makeIsolatedStore()
        var holdContinuation: CheckedContinuation<DailyGameGroupBoardResponse12619, Error>?
        let retryEntered = expectation(description: "retry POST entered")
        let sender = DailyGameBoardAutoSenderCall211(
            store: store,
            tracker: makeIsolatedTracker(),
            submitter: { _, _ in
                retryEntered.fulfill()
                return try await withCheckedThrowingContinuation { cont in
                    holdContinuation = cont
                }
            },
            codeGenerator: { "hold545grp" },
            playerNumberGenerator: { 4951 }
        )

        let heldRetry = Task {
            await sender.sendFinishedGame(
                dayPT: "2026-12-21",
                answers: [0, 1, 64],
                stepTimes: [10, 12, 14],
                incomingGroupCode: "hold545grp",
                packVersion: "pv-v1"
            )
        }
        await fulfillment(of: [retryEntered], timeout: 2.0)

        // Join invalidates pending auto-submissions before posting to the target group.
        sender.invalidatePendingSubmissions()
        let lateReply = makeBoardResponse(groupCode: "hold545grp", nickname: "Player 4951", packVersion: "pv-v1")
        holdContinuation?.resume(returning: lateReply)

        let retryOutcome = await heldRetry.value
        XCTAssertEqual(retryOutcome, .staleIgnored)
        XCTAssertFalse(store.hasSubmitted(groupCode: "hold545grp", dayPT: "2026-12-21"))
        XCTAssertNil(sender.lastAcceptedBoard)
    }

    // MARK: - Checker 7912243702 & 7911994532 regressions

    func testPublicBoardRejectsDriftedSelfRowIncludingEqualTotalSwapAndAliasWhileAllowingAlignedAlias() async {
        func makePublicBoard(
            entryId: Int,
            points: Int,
            stepPoints: [Int]
        ) -> DailyGamePublicBoardResponse12619 {
            let row = DailyGamePublicBoardEntry12619(
                entryId: entryId,
                rank: 1,
                nickname: "Casey",
                points: points,
                stepPoints: stepPoints,
                stepLabels: ["Easy", "Medium", "Hard"],
                totalTimeSeconds: 36
            )
            return DailyGamePublicBoardResponse12619(
                day: "2026-12-21",
                editionCode: "2026-12-21",
                totalCount: 1,
                page: 1,
                totalPages: 1,
                entries: [row],
                me: row
            )
        }

        let store = makeIsolatedStore()
        store.saveConfirmedSelfSnapshot(
            DailyGameGroupBoardViewModel12619.ConfirmedSelfBoardSnapshot545(
                groupCode: "pub545grp1",
                day: "2026-12-21",
                packVersion: "pv-v1",
                entryId: 700,
                nickname: "Casey",
                points: 180,
                stepPoints: [60, 60, 60]
            )
        )
        // Multiple same-day persisted snapshots remain intact for remount verification (AFTER_FRESH_REMOUNT).
        store.saveConfirmedSelfSnapshot(
            DailyGameGroupBoardViewModel12619.ConfirmedSelfBoardSnapshot545(
                groupCode: "pub545grp2",
                day: "2026-12-21",
                packVersion: "pv-v1",
                entryId: 701,
                nickname: "Casey",
                points: 180,
                stepPoints: [60, 60, 60]
            )
        )
        XCTAssertEqual(store.confirmedSelfSnapshots(dayPT: "2026-12-21").count, 2)

        let alignedDirect = makePublicBoard(entryId: 700, points: 180, stepPoints: [60, 60, 60])
        let alignedAlias = makePublicBoard(entryId: 999, points: 180, stepPoints: [60, 60, 60])
        let driftedConflicts: [(String, DailyGamePublicBoardResponse12619)] = [
            ("directEqualTotalStepSwap", makePublicBoard(entryId: 700, points: 180, stepPoints: [50, 70, 60])),
            ("directHigherTotal", makePublicBoard(entryId: 700, points: 200, stepPoints: [70, 70, 60])),
            ("directLowerTotal", makePublicBoard(entryId: 700, points: 150, stepPoints: [50, 50, 50])),
            ("aliasEqualTotalStepSwap", makePublicBoard(entryId: 999, points: 180, stepPoints: [50, 70, 60])),
            ("aliasDifferentTotal", makePublicBoard(entryId: 999, points: 160, stepPoints: [50, 50, 60])),
        ]

        // Unloaded state: conflicted public board fails cleanly instead of reaching the table.
        var nextPublic = driftedConflicts[0].1
        let unloadedVM = DailyGamePublicBoardViewModel12619(
            loader: { _, _, _, _ in nextPublic },
            snapshotStore: store
        )
        for (label, badBoard) in driftedConflicts {
            nextPublic = badBoard
            await unloadedVM.load(day: "2026-12-21", page: 1, entryId: 700)
            XCTAssertEqual(
                unloadedVM.state,
                .failed(DailyGameGroupBoardViewModel12619.dailyPackChangedMessage),
                "[\(label)] drifted public self row must not load into the table"
            )
            XCTAssertEqual(unloadedVM.refreshError, DailyGameGroupBoardViewModel12619.dailyPackChangedMessage)
        }

        // Aligned direct ID and aligned alias ID (ID difference alone is never a conflict) both load cleanly.
        nextPublic = alignedDirect
        await unloadedVM.load(day: "2026-12-21", page: 1, entryId: 700)
        XCTAssertEqual(unloadedVM.state, .loaded(alignedDirect))
        XCTAssertNil(unloadedVM.refreshError)

        // Loaded state: later drifted read keeps aligned board and sets refreshError.
        for (label, badBoard) in driftedConflicts {
            nextPublic = badBoard
            await unloadedVM.load(day: "2026-12-21", page: 1, entryId: 700)
            XCTAssertEqual(unloadedVM.state, .loaded(alignedDirect), "[\(label)] must preserve aligned public board")
            XCTAssertEqual(unloadedVM.refreshError, DailyGameGroupBoardViewModel12619.dailyPackChangedMessage)
        }

        // Aligned alias ID succeeds cleanly.
        nextPublic = alignedAlias
        await unloadedVM.load(day: "2026-12-21", page: 1, entryId: 999)
        XCTAssertEqual(unloadedVM.state, .loaded(alignedAlias))
        XCTAssertNil(unloadedVM.refreshError)
    }

    func testRecoveryGenerationIncrementsOnRecoveredPostAndCardAcceptsPackChangedState() {
        let vm = DailyGameGroupBoardViewModel12619(snapshotStore: makeIsolatedStore())
        XCTAssertEqual(vm.recoveryGeneration, 0)
        vm.recordRecoveredPost()
        XCTAssertEqual(vm.recoveryGeneration, 1)
        vm.recordRecoveredPost()
        XCTAssertEqual(vm.recoveryGeneration, 2)

        let hostNormal = hostForMeasurement(
            DailyGameGroupBoardCard12619(vm: vm, groupCode: "pack545grp", day: "2026-12-21", isPackChanged: false)
        )
        hostNormal.view.frame = CGRect(x: 0, y: 0, width: 390, height: 600)
        hostNormal.view.layoutIfNeeded()

        let hostPackChanged = hostForMeasurement(
            DailyGameGroupBoardCard12619(vm: vm, groupCode: "pack545grp", day: "2026-12-21", isPackChanged: true)
        )
        hostPackChanged.view.frame = CGRect(x: 0, y: 0, width: 390, height: 600)
        hostPackChanged.view.layoutIfNeeded()
    }

    // MARK: - Coordinator 7912964251 & Checker 7912943191 regressions

    func testPublicConflictFlagPreIdReconcileAndOtherGroupAliasScoping() async {
        func makePublicBoard(entryId: Int, points: Int, stepPoints: [Int]) -> DailyGamePublicBoardResponse12619 {
            let row = DailyGamePublicBoardEntry12619(
                entryId: entryId,
                rank: 1,
                nickname: "Casey",
                points: points,
                stepPoints: stepPoints,
                stepLabels: ["Easy", "Medium", "Hard"],
                totalTimeSeconds: 36
            )
            return DailyGamePublicBoardResponse12619(
                day: "2026-12-21",
                editionCode: "2026-12-21",
                totalCount: 1,
                page: 1,
                totalPages: 1,
                entries: [row],
                me: row
            )
        }

        // 1. PRE_ID_BOARD: pre-ID public board loads drifted row X before snapshot X is recorded;
        // once snapshot X arrives, reconcileLoadedBoardWithSnapshots replaces it with .failed and sets conflict flag.
        let store = makeIsolatedStore()
        let driftedX = makePublicBoard(entryId: 800, points: 180, stepPoints: [50, 70, 60])
        let alignedX = makePublicBoard(entryId: 800, points: 180, stepPoints: [60, 60, 60])
        var nextPublic = driftedX
        let pubVM = DailyGamePublicBoardViewModel12619(
            loader: { _, _, _, _ in nextPublic },
            snapshotStore: store
        )

        await pubVM.load(day: "2026-12-21", page: 1, entryId: nil, groupCode: "grp545xxxx")
        XCTAssertEqual(pubVM.state, .loaded(driftedX))
        XCTAssertFalse(pubVM.lastLoadDetectedConflict545)

        store.saveConfirmedSelfSnapshot(
            DailyGameGroupBoardViewModel12619.ConfirmedSelfBoardSnapshot545(
                groupCode: "grp545xxxx",
                day: "2026-12-21",
                packVersion: "pv-v1",
                entryId: 800,
                nickname: "Casey",
                points: 180,
                stepPoints: [60, 60, 60]
            )
        )
        pubVM.reconcileLoadedBoardWithSnapshots(day: "2026-12-21", entryId: 800, groupCode: "grp545xxxx")
        XCTAssertEqual(pubVM.state, .failed(DailyGameGroupBoardViewModel12619.dailyPackChangedMessage))
        XCTAssertTrue(pubVM.lastLoadDetectedConflict545)

        // 2. PUBLIC_CONFLICT_STILL_SHARES: clean load clears flag; subsequent conflicting load sets it.
        nextPublic = alignedX
        await pubVM.load(day: "2026-12-21", page: 1, entryId: 800, groupCode: "grp545xxxx")
        XCTAssertEqual(pubVM.state, .loaded(alignedX))
        XCTAssertFalse(pubVM.lastLoadDetectedConflict545)

        nextPublic = driftedX
        await pubVM.load(day: "2026-12-21", page: 1, entryId: 800, groupCode: "grp545xxxx")
        XCTAssertTrue(pubVM.lastLoadDetectedConflict545)
        XCTAssertEqual(pubVM.state, .loaded(alignedX))

        // Ordinary network error resets conflict flag to false.
        let netErrVM = DailyGamePublicBoardViewModel12619(
            loader: { _, _, _, _ in throw URLError(.notConnectedToInternet) },
            snapshotStore: store
        )
        await netErrVM.load(day: "2026-12-21", page: 1, entryId: 800, groupCode: "grp545xxxx")
        XCTAssertFalse(netErrVM.lastLoadDetectedConflict545)

        // 3. OTHER_GROUP_ALIAS: drifted group Z snapshot matching alias row must NOT validate group X read.
        store.saveConfirmedSelfSnapshot(
            DailyGameGroupBoardViewModel12619.ConfirmedSelfBoardSnapshot545(
                groupCode: "grp545zzzz",
                day: "2026-12-21",
                packVersion: "pv-v2",
                entryId: 900,
                nickname: "Casey",
                points: 180,
                stepPoints: [50, 70, 60]
            )
        )
        let aliasMatchingZ = makePublicBoard(entryId: 950, points: 180, stepPoints: [50, 70, 60])
        XCTAssertTrue(
            DailyGamePublicBoardViewModel12619.isConflictingPublicBoard545(
                incoming: aliasMatchingZ,
                snapshots: store.confirmedSelfSnapshots(dayPT: "2026-12-21"),
                entryId: 950,
                groupCode: "grp545xxxx"
            ),
            "Alias matching a different group Z's snapshot must be rejected when reading group X"
        )
    }

    func testFreshReplayReceiptRequiresMatchingPackVersionWhilePreservingPriorEntry() async {
        let store = makeIsolatedStore()
        store.recordSubmitted(
            groupCode: "frsh545grp",
            dayPT: "2026-12-21",
            nickname: "Casey",
            entryId: 601,
            entryKey: "key-601",
            packVersion: "pv-A"
        )
        XCTAssertTrue(store.hasSubmitted(groupCode: "frsh545grp", dayPT: "2026-12-21", packVersion: "pv-A"))
        XCTAssertFalse(store.hasSubmitted(groupCode: "frsh545grp", dayPT: "2026-12-21", packVersion: "pv-B"))

        let recorder = SendRecorder()
        let sender = DailyGameBoardAutoSenderCall211(
            store: store,
            tracker: makeIsolatedTracker(),
            submitter: { code, submission in
                recorder.calls.append((code, submission))
                return self.makeBoardResponse(groupCode: code, nickname: submission.nickname, entryId: 602, packVersion: "pv-B")
            },
            codeGenerator: { "frsh545grp" },
            playerNumberGenerator: { 5101 }
        )
        let outcome = await sender.sendFinishedGame(
            dayPT: "2026-12-21",
            answers: [0, 1, 64],
            stepTimes: [10, 12, 14],
            preferredNickname: "Casey",
            incomingGroupCode: "frsh545grp",
            packVersion: "pv-B"
        )
        XCTAssertEqual(recorder.calls.count, 1, "Receipt for pack A must not satisfy pack B after Start fresh")
        XCTAssertEqual(recorder.calls.first?.submission.packVersion, "pv-B")
        if case .sent = outcome {} else {
            XCTFail("Expected .sent for pack B, got \(outcome)")
        }
        XCTAssertTrue(store.hasSubmitted(groupCode: "frsh545grp", dayPT: "2026-12-21", packVersion: "pv-B"))
    }

    func testHeldJoinRefreshStillRecordsRejectedPackVersionOnStale409() async {
        var holdCont: CheckedContinuation<DailyGameGroupBoardResponse12619, Error>?
        let entered = expectation(description: "held join POST entered")
        let freshBoard = makeBoardResponse(groupCode: "hldj545grp", nickname: "FreshPlayer", packVersion: "pv-v2")
        let vm = DailyGameGroupBoardViewModel12619(
            loader: { _, _ in freshBoard },
            submitter: { _, _ in
                entered.fulfill()
                return try await withCheckedThrowingContinuation { cont in
                    holdCont = cont
                }
            },
            snapshotStore: makeIsolatedStore()
        )

        let joinTask = Task {
            await vm.autoAddFinishedScoreDetailed(
                dayPT: "2026-12-21",
                answers: [0, 1, 64],
                stepTimes: [10, 12, 14],
                incomingGroupCode: "hldj545grp",
                store: makeIsolatedStore(),
                packVersion: "pv-v1"
            )
        }
        await fulfillment(of: [entered], timeout: 2.0)

        // Interleaved refresh supersedes submitGeneration while Join is held.
        await vm.load(groupCode: "hldj545grp", day: "2026-12-21")
        holdCont?.resume(throwing: APIError.httpError(statusCode: 409, body: Self.nestedPackChangedBody))
        let res = await joinTask.value

        XCTAssertTrue(res.staleIgnored)
        XCTAssertEqual(vm.state, .loaded(freshBoard), "Stale reply must still not clobber refreshed board state")
        XCTAssertNil(vm.submissionError, "Stale reply must still not clobber submissionError")
        XCTAssertTrue(
            vm.isPackVersionRejected545(packVersion: "pv-v1", dayPT: "2026-12-21"),
            "Late nested 409 daily_pack_changed must record rejected packVersion even when superseded by load()"
        )
        XCTAssertFalse(vm.isPackVersionRejected545(packVersion: "pv-v2", dayPT: "2026-12-21"))

        // EDIT_AFTER_REJECTION: editing draft calls clearSubmissionError(), which must NOT clear
        // the recorded pack rejection, and autoAddFinishedScoreDetailed refuses with packChanged: true.
        vm.clearSubmissionError()
        XCTAssertTrue(
            vm.isPackVersionRejected545(packVersion: "pv-v1", dayPT: "2026-12-21"),
            "clearSubmissionError() must not reset rejected pack versions before Start fresh"
        )
        let blockedJoin = await vm.autoAddFinishedScoreDetailed(
            dayPT: "2026-12-21",
            answers: [0, 1, 64],
            stepTimes: [10, 12, 14],
            incomingGroupCode: "hldj545grp",
            store: makeIsolatedStore(),
            packVersion: "pv-v1"
        )
        XCTAssertFalse(blockedJoin.posted)
        XCTAssertTrue(blockedJoin.packChanged)

        vm.clearRejectedPackVersions545()
        XCTAssertFalse(vm.isPackVersionRejected545(packVersion: "pv-v1", dayPT: "2026-12-21"))
    }

    func testStickyPublicConflictSurvivesOverlappingReadAndNetworkError() async {
        func makePublicBoard(entryId: Int, points: Int, stepPoints: [Int]) -> DailyGamePublicBoardResponse12619 {
            let row = DailyGamePublicBoardEntry12619(
                entryId: entryId,
                rank: 1,
                nickname: "Casey",
                points: points,
                stepPoints: stepPoints,
                stepLabels: ["Easy", "Medium", "Hard"],
                totalTimeSeconds: 36
            )
            return DailyGamePublicBoardResponse12619(
                day: "2026-12-21",
                editionCode: "2026-12-21",
                totalCount: 1,
                page: 1,
                totalPages: 1,
                entries: [row],
                me: row
            )
        }

        let store = makeIsolatedStore()
        store.saveConfirmedSelfSnapshot(
            DailyGameGroupBoardViewModel12619.ConfirmedSelfBoardSnapshot545(
                groupCode: "stky545grp",
                day: "2026-12-21",
                packVersion: "pv-v1",
                entryId: 880,
                nickname: "Casey",
                points: 180,
                stepPoints: [60, 60, 60]
            )
        )
        let drifted = makePublicBoard(entryId: 880, points: 180, stepPoints: [50, 70, 60])
        let aligned = makePublicBoard(entryId: 880, points: 180, stepPoints: [60, 60, 60])
        var failNetwork = false
        var nextBoard = drifted
        let pubVM = DailyGamePublicBoardViewModel12619(
            loader: { _, _, _, _ in
                if failNetwork {
                    throw URLError(.notConnectedToInternet)
                }
                return nextBoard
            },
            snapshotStore: store
        )

        await pubVM.load(day: "2026-12-21", page: 1, entryId: 880, groupCode: "stky545grp")
        XCTAssertTrue(pubVM.hasConflict545(day: "2026-12-21", groupCode: "stky545grp"))

        // Subsequent network failure must NOT clear the sticky conflict.
        failNetwork = true
        await pubVM.load(day: "2026-12-21", page: 1, entryId: 880, groupCode: "stky545grp")
        XCTAssertTrue(pubVM.hasConflict545(day: "2026-12-21", groupCode: "stky545grp"))

        // Aligned load clears the sticky conflict.
        failNetwork = false
        nextBoard = aligned
        await pubVM.load(day: "2026-12-21", page: 1, entryId: 880, groupCode: "stky545grp")
        XCTAssertFalse(pubVM.hasConflict545(day: "2026-12-21", groupCode: "stky545grp"))

        // Conflict clears cleanly on explicit clearConflicts545() (Start fresh).
        nextBoard = drifted
        await pubVM.load(day: "2026-12-21", page: 1, entryId: 880, groupCode: "stky545grp")
        XCTAssertTrue(pubVM.hasConflict545(day: "2026-12-21", groupCode: "stky545grp"))
        pubVM.clearConflicts545()
        XCTAssertFalse(pubVM.hasConflict545(day: "2026-12-21", groupCode: "stky545grp"))
    }

    func testFreshRunGenerationRequiresNewPostEvenWithoutPackVersionAndCatchUpRespectsVersion() async {
        let store = makeIsolatedStore()
        store.saveKeptGroupCode("frgen545gr")
        store.recordSubmitted(
            groupCode: "frgen545gr",
            dayPT: "2026-12-21",
            nickname: "Casey",
            entryId: 910,
            entryKey: "key-910",
            packVersion: nil
        )
        XCTAssertTrue(store.hasSubmitted(groupCode: "frgen545gr", dayPT: "2026-12-21", packVersion: nil))

        // Start fresh bumps freshRunGeneration; prior receipt/entryId stay intact, but new run is NOT marked submitted.
        store.bumpFreshRunGeneration(dayPT: "2026-12-21")
        XCTAssertEqual(store.submittedEntryId(groupCode: "frgen545gr", dayPT: "2026-12-21"), 910)
        XCTAssertFalse(store.hasSubmitted(groupCode: "frgen545gr", dayPT: "2026-12-21", packVersion: nil))

        // App-open catch-up must NOT skip a distinct-version saved game because of an older receipt.
        let storeCU = makeIsolatedStore()
        storeCU.saveKeptGroupCode("cuver545gr")
        storeCU.recordSubmitted(
            groupCode: "cuver545gr",
            dayPT: "2026-12-21",
            nickname: "Casey",
            entryId: 920,
            entryKey: "key-920",
            packVersion: "pv-old"
        )
        let trackerCU = makeIsolatedTracker()
        trackerCU.saveLocalCompletion(
            DailyGameReturnPing12619.CompletionSnapshot(
                dayPT: "2026-12-21",
                answers: [0, 1, 64],
                timedOutIndices: [],
                stepTimes: [10, 12, 14],
                packVersion: "pv-new"
            )
        )
        let recorder = SendRecorder()
        let sender = DailyGameBoardAutoSenderCall211(
            store: storeCU,
            tracker: trackerCU,
            submitter: { code, submission in
                recorder.calls.append((code, submission))
                return self.makeBoardResponse(groupCode: code, nickname: submission.nickname, entryId: 921, packVersion: "pv-new")
            },
            codeGenerator: { "cuver545gr" },
            playerNumberGenerator: { 5201 }
        )
        let catchUpOutcome = await DailyGameAppOpenCatchUpCall211.runIfNeeded(
            dayPT: "2026-12-21",
            store: storeCU,
            tracker: trackerCU,
            sender: sender,
            packLoader: { _ in self.makeEdition(day: "2026-12-21", packVersion: "pv-new") }
        )
        XCTAssertEqual(recorder.calls.count, 1, "App-open catch-up must post pv-new instead of skipping on pv-old receipt")
        XCTAssertEqual(recorder.calls.first?.submission.packVersion, "pv-new")
        if case .sent = catchUpOutcome {} else {
            XCTFail("Expected .sent for distinct-version catch-up, got \(catchUpOutcome)")
        }
    }

    func testOverlappingSupersededPublicReadStillLatchesConflict545() async {
        func makePublicBoard(entryId: Int, points: Int, stepPoints: [Int]) -> DailyGamePublicBoardResponse12619 {
            let row = DailyGamePublicBoardEntry12619(
                entryId: entryId,
                rank: 1,
                nickname: "Casey",
                points: points,
                stepPoints: stepPoints,
                stepLabels: ["Easy", "Medium", "Hard"],
                totalTimeSeconds: 36
            )
            return DailyGamePublicBoardResponse12619(
                day: "2026-12-21",
                editionCode: "2026-12-21",
                totalCount: 1,
                page: 1,
                totalPages: 1,
                entries: [row],
                me: row
            )
        }

        let store = makeIsolatedStore()
        store.saveConfirmedSelfSnapshot(
            DailyGameGroupBoardViewModel12619.ConfirmedSelfBoardSnapshot545(
                groupCode: "ovlp545grp",
                day: "2026-12-21",
                packVersion: "pv-v1",
                entryId: 930,
                nickname: "Casey",
                points: 180,
                stepPoints: [60, 60, 60]
            )
        )
        let drifted = makePublicBoard(entryId: 930, points: 180, stepPoints: [50, 70, 60])

        final class GateBox: @unchecked Sendable {
            private let lock = NSLock()
            private var _count = 0
            private var _firstEntered = false
            private var _secondEntered = false
            private var _firstStarted: CheckedContinuation<Void, Never>?
            private var _secondStarted: CheckedContinuation<Void, Never>?
            private var _firstRelease: CheckedContinuation<Void, Never>?
            private var _secondRelease: CheckedContinuation<Void, Never>?
            private var _firstReleased = false
            private var _secondReleased = false

            func nextIndex() -> Int {
                lock.lock(); defer { lock.unlock() }
                _count += 1
                return _count
            }
            func markEntered(_ idx: Int) {
                let cont: CheckedContinuation<Void, Never>?
                lock.lock()
                if idx == 1 {
                    _firstEntered = true
                    cont = _firstStarted
                    _firstStarted = nil
                } else {
                    _secondEntered = true
                    cont = _secondStarted
                    _secondStarted = nil
                }
                lock.unlock()
                cont?.resume()
            }
            func waitEntered(_ idx: Int) async {
                await withCheckedContinuation { (cont: CheckedContinuation<Void, Never>) in
                    lock.lock()
                    let done = (idx == 1) ? _firstEntered : _secondEntered
                    if done {
                        lock.unlock()
                        cont.resume()
                    } else if idx == 1 {
                        _firstStarted = cont
                        lock.unlock()
                    } else {
                        _secondStarted = cont
                        lock.unlock()
                    }
                }
            }
            func waitRelease(_ idx: Int) async {
                await withCheckedContinuation { (cont: CheckedContinuation<Void, Never>) in
                    lock.lock()
                    let already = (idx == 1) ? _firstReleased : _secondReleased
                    if already {
                        lock.unlock()
                        cont.resume()
                    } else if idx == 1 {
                        _firstRelease = cont
                        lock.unlock()
                    } else {
                        _secondRelease = cont
                        lock.unlock()
                    }
                }
            }
            func release(_ idx: Int) {
                let cont: CheckedContinuation<Void, Never>?
                lock.lock()
                if idx == 1 {
                    _firstReleased = true
                    cont = _firstRelease
                    _firstRelease = nil
                } else {
                    _secondReleased = true
                    cont = _secondRelease
                    _secondRelease = nil
                }
                lock.unlock()
                cont?.resume()
            }
        }
        let gates = GateBox()
        let pubVM = DailyGamePublicBoardViewModel12619(
            loader: { _, _, _, _ in
                let idx = gates.nextIndex()
                gates.markEntered(idx)
                await gates.waitRelease(idx)
                return drifted
            },
            snapshotStore: store
        )

        let firstTask = Task {
            await pubVM.load(day: "2026-12-21", page: 1, entryId: 930, groupCode: "ovlp545grp")
        }
        await gates.waitEntered(1)
        // Start second overlapping load (superseding requestNumber of firstTask).
        let secondTask = Task {
            await pubVM.load(day: "2026-12-21", page: 1, entryId: 930, groupCode: "ovlp545grp")
        }
        await gates.waitEntered(2)
        // Release first (now superseded) conflicting response BEFORE second finishes.
        gates.release(1)
        await firstTask.value

        XCTAssertTrue(
            pubVM.hasConflict545(day: "2026-12-21", groupCode: "ovlp545grp"),
            "Superseded public read detecting conflict must still latch sticky conflict before second read finishes"
        )
        gates.release(2)
        await secondTask.value
        XCTAssertTrue(pubVM.hasConflict545(day: "2026-12-21", groupCode: "ovlp545grp"))
    }

    func testNoSelfPublicReadPreservesConflictUntilAlignedSelfRow545() async {
        func makePublicBoard(entries: [DailyGamePublicBoardEntry12619], me: DailyGamePublicBoardEntry12619?) -> DailyGamePublicBoardResponse12619 {
            DailyGamePublicBoardResponse12619(
                day: "2026-12-21",
                editionCode: "2026-12-21",
                totalCount: entries.count,
                page: 1,
                totalPages: 1,
                entries: entries,
                me: me
            )
        }

        let store = makeIsolatedStore()
        store.saveConfirmedSelfSnapshot(
            DailyGameGroupBoardViewModel12619.ConfirmedSelfBoardSnapshot545(
                groupCode: "noself545g",
                day: "2026-12-21",
                packVersion: "pv-v1",
                entryId: 940,
                nickname: "Casey",
                points: 180,
                stepPoints: [60, 60, 60]
            )
        )
        let driftedSelf = DailyGamePublicBoardEntry12619(
            entryId: 940, rank: 1, nickname: "Casey", points: 180,
            stepPoints: [50, 70, 60], stepLabels: ["Easy", "Medium", "Hard"], totalTimeSeconds: 36
        )
        let alignedSelf = DailyGamePublicBoardEntry12619(
            entryId: 940, rank: 1, nickname: "Casey", points: 180,
            stepPoints: [60, 60, 60], stepLabels: ["Easy", "Medium", "Hard"], totalTimeSeconds: 36
        )
        let outsider = DailyGamePublicBoardEntry12619(
            entryId: 999, rank: 1, nickname: "Jordan", points: 120,
            stepPoints: [40, 40, 40], stepLabels: ["Easy", "Medium", "Hard"], totalTimeSeconds: 45
        )
        var nextBoard = makePublicBoard(entries: [driftedSelf], me: driftedSelf)
        let pubVM = DailyGamePublicBoardViewModel12619(
            loader: { _, _, _, _ in nextBoard },
            snapshotStore: store
        )

        // Latch conflict via groupCode=nil (day-wide) read.
        await pubVM.load(day: "2026-12-21", page: 1, entryId: 940, groupCode: nil)
        XCTAssertTrue(pubVM.hasConflict545(day: "2026-12-21", groupCode: "noself545g"))

        // Empty 200 board must NOT clear conflict.
        nextBoard = makePublicBoard(entries: [], me: nil)
        await pubVM.load(day: "2026-12-21", page: 1, entryId: 940, groupCode: "noself545g")
        XCTAssertTrue(pubVM.hasConflict545(day: "2026-12-21", groupCode: "noself545g"))
        XCTAssertEqual(pubVM.refreshError, DailyGameGroupBoardViewModel12619.dailyPackChangedMessage)

        // Outsiders-only 200 board (no me / no matching entryId) must NOT clear conflict.
        nextBoard = makePublicBoard(entries: [outsider], me: nil)
        await pubVM.load(day: "2026-12-21", page: 1, entryId: 940, groupCode: "noself545g")
        XCTAssertTrue(pubVM.hasConflict545(day: "2026-12-21", groupCode: "noself545g"))
        XCTAssertEqual(pubVM.refreshError, DailyGameGroupBoardViewModel12619.dailyPackChangedMessage)

        // Aligned self row clears both group-scoped and day-wide conflict.
        nextBoard = makePublicBoard(entries: [alignedSelf], me: alignedSelf)
        await pubVM.load(day: "2026-12-21", page: 1, entryId: 940, groupCode: "noself545g")
        XCTAssertFalse(pubVM.hasConflict545(day: "2026-12-21", groupCode: "noself545g"))
        XCTAssertNil(pubVM.refreshError)
    }

    func testInlineRenameAfterStartFreshDoesNotStampNewRunGeneration545() async {
        for version in ["pv-same", nil] as [String?] {
            let store = makeIsolatedStore()
            store.saveKeptGroupCode("ren545grp")
            store.recordSubmitted(
                groupCode: "ren545grp",
                dayPT: "2026-12-21",
                nickname: "Player 4321",
                entryId: 950,
                entryKey: "key-950",
                packVersion: version
            )
            XCTAssertTrue(store.hasSubmitted(groupCode: "ren545grp", dayPT: "2026-12-21", packVersion: version))

            // Start fresh bumps generation for the day; old receipt is no longer current.
            store.bumpFreshRunGeneration(dayPT: "2026-12-21")
            XCTAssertFalse(store.hasSubmitted(groupCode: "ren545grp", dayPT: "2026-12-21", packVersion: version))

            let vm = DailyGameGroupBoardViewModel12619(
                renamer: { code, entryId, _, nickname in
                    self.makeBoardResponse(groupCode: code, nickname: nickname, entryId: entryId, packVersion: version)
                },
                snapshotStore: store
            )
            let rename = await vm.renameBoardEntry(
                groupCode: "ren545grp",
                dayPT: "2026-12-21",
                rawName: "Riley",
                store: store
            )
            XCTAssertTrue(rename.renamed)
            XCTAssertFalse(
                store.hasSubmitted(groupCode: "ren545grp", dayPT: "2026-12-21", packVersion: version),
                "Inline rename of an old receipt must NOT stamp the new freshRunGeneration (version: \(version ?? "nil"))"
            )
        }
    }

    func testRenamePackChangedRecordsRejectionEvenWhenSuperseded545() async {
        let nested409 = #"{"detail":{"reason":"daily_pack_changed","message":"Updated"}}"#

        // Case 1: direct non-stale 409 daily_pack_changed on rename records rejection.
        let storeDirect = makeIsolatedStore()
        storeDirect.saveKeptGroupCode("r409dir545")
        storeDirect.recordSubmitted(
            groupCode: "r409dir545",
            dayPT: "2026-12-21",
            nickname: "Player 4100",
            entryId: 960,
            entryKey: "key-960",
            packVersion: "pv-v1"
        )
        let vmDirect = DailyGameGroupBoardViewModel12619(
            renamer: { _, _, _, _ in
                throw APIError.httpError(statusCode: 409, body: nested409)
            },
            snapshotStore: storeDirect
        )
        let directRes = await vmDirect.commitSendName15642Detailed(
            dayPT: "2026-12-21",
            answers: [0, 1, 64],
            stepTimes: [5, 5, 5],
            incomingGroupCode: "r409dir545",
            rawName: "Riley",
            store: storeDirect,
            packVersion: "pv-v1"
        )
        XCTAssertTrue(directRes.packChanged)
        XCTAssertTrue(vmDirect.isPackVersionRejected545(packVersion: "pv-v1", dayPT: "2026-12-21"))

        // Case 2: superseded (stale) 409 daily_pack_changed during concurrent load still blocks subsequent send/skip.
        let storeStale = makeIsolatedStore()
        storeStale.saveKeptGroupCode("r409stl545")
        storeStale.recordSubmitted(
            groupCode: "r409stl545",
            dayPT: "2026-12-21",
            nickname: "Player 4200",
            entryId: 961,
            entryKey: "key-961",
            packVersion: "pv-v1"
        )
        final class RenameGate: @unchecked Sendable {
            private let lock = NSLock()
            private var _entered = false
            private var _started: CheckedContinuation<Void, Never>?
            private var _release: CheckedContinuation<Void, Never>?
            private var _released = false
            private var _submitCount = 0

            var submitCount: Int {
                lock.lock(); defer { lock.unlock() }
                return _submitCount
            }
            func incrementSubmit() {
                lock.lock(); _submitCount += 1; lock.unlock()
            }
            func waitForRelease() async {
                let startedCont: CheckedContinuation<Void, Never>?
                lock.lock()
                _entered = true
                startedCont = _started
                _started = nil
                lock.unlock()
                startedCont?.resume()
                await withCheckedContinuation { (cont: CheckedContinuation<Void, Never>) in
                    lock.lock()
                    if _released {
                        lock.unlock()
                        cont.resume()
                    } else {
                        _release = cont
                        lock.unlock()
                    }
                }
            }
            func waitEntered() async {
                await withCheckedContinuation { (cont: CheckedContinuation<Void, Never>) in
                    lock.lock()
                    if _entered {
                        lock.unlock()
                        cont.resume()
                    } else {
                        _started = cont
                        lock.unlock()
                    }
                }
            }
            func release() {
                let cont: CheckedContinuation<Void, Never>?
                lock.lock()
                _released = true
                cont = _release
                _release = nil
                lock.unlock()
                cont?.resume()
            }
        }
        let gate = RenameGate()
        let vmStale = DailyGameGroupBoardViewModel12619(
            loader: { code, day in
                DailyGameGroupBoardResponse12619(
                    day: day ?? "2026-12-21",
                    editionCode: "2026-12-21",
                    groupCode: code,
                    entries: []
                )
            },
            submitter: { code, submission in
                gate.incrementSubmit()
                return self.makeBoardResponse(groupCode: code, nickname: submission.nickname, entryId: 962, packVersion: "pv-v1")
            },
            renamer: { _, _, _, _ in
                await gate.waitForRelease()
                throw APIError.httpError(statusCode: 409, body: nested409)
            },
            snapshotStore: storeStale
        )
        let renameTask = Task {
            await vmStale.commitSendName15642Detailed(
                dayPT: "2026-12-21",
                answers: [0, 1, 64],
                stepTimes: [5, 5, 5],
                incomingGroupCode: "r409stl545",
                rawName: "Riley",
                store: storeStale,
                packVersion: "pv-v1"
            )
        }
        await gate.waitEntered()
        // Concurrent load bumps submitGeneration so rename returns staleIgnored.
        await vmStale.load(groupCode: "r409stl545", day: "2026-12-21")
        gate.release()
        let staleRes = await renameTask.value
        XCTAssertTrue(staleRes.staleIgnored)
        XCTAssertTrue(vmStale.isPackVersionRejected545(packVersion: "pv-v1", dayPT: "2026-12-21"))

        let blockedAuto = await vmStale.autoAddFinishedScoreDetailed(
            dayPT: "2026-12-21",
            answers: [0, 1, 64],
            stepTimes: [5, 5, 5],
            incomingGroupCode: "r409stl545",
            store: storeStale,
            packVersion: "pv-v1"
        )
        XCTAssertFalse(blockedAuto.posted)
        XCTAssertTrue(blockedAuto.packChanged)
        XCTAssertEqual(gate.submitCount, 0)
    }

    func testRestoredAccountGroupCodeOverridesPriorKeptGroupOnAutoSync545() async throws {
        let dayPT = "2026-12-21"
        let edition = makeEdition(day: dayPT, packVersion: "pv-v1")
        let accountJSON = Data(#"""
        {
          "day_pt": "2026-12-21",
          "daily_played": true,
          "daily_days_played": 2,
          "daily_streak": 2,
          "daily_game": {
            "day_pt": "2026-12-21",
            "client_game_id": "web-daily-2026-12-21",
            "edition_code": "2026-12-21",
            "board_entry_id": null,
            "step_times": [5, 5, 5],
            "meta_json": { "pack_version": "pv-v1", "group_code": "restoredx5" },
            "answers": [
              {"card_index": 0, "card_id": "inv-c1", "guess_value": 0},
              {"card_index": 1, "card_id": "inv-c2", "guess_value": 1},
              {"card_index": 2, "card_id": "inv-c3", "guess_value": 64}
            ]
          }
        }
        """#.utf8)
        let config = URLSessionConfiguration.ephemeral
        config.protocolClasses = [Call545AccountOrigin.self]
        Call545AccountOrigin.handler = { req in
            if req.url?.path == "/api/guess/me/stats" {
                return (200, Data(#"{"available":false,"days_played":0,"current_streak":0,"best_streak":0,"accuracy_by_topic":{},"recent_plays":[]}"#.utf8))
            }
            return (200, accountJSON)
        }
        let api = APIClient(session: URLSession(configuration: config))
        let formatter = ISO8601DateFormatter()
        let packDate = try XCTUnwrap(formatter.date(from: "\(dayPT)T18:00:00Z"))

        let vm = DailyGameViewModel12619(
            loader: { edition },
            tracker: makeIsolatedTracker(),
            anonymousBackTomorrowRecorder: { _ in },
            runClockLoop: false
        )
        await vm.load(restoreSavedCompletion: false, expectedDayPT: dayPT)
        await vm.refreshForPlayDoor(accountUserID: "user-545-target", date: packDate, api: api)
        XCTAssertEqual(vm.restoredAccountGame?.metaJson?.groupCode, "restoredx5")
        XCTAssertNil(vm.restoredAccountGame?.boardEntryId)

        let store = makeIsolatedStore()
        store.saveKeptGroupCode("priory545g")
        let recorder = SendRecorder()
        let sender = DailyGameBoardAutoSenderCall211(
            store: store,
            tracker: makeIsolatedTracker(),
            submitter: { code, submission in
                recorder.calls.append((code, submission))
                return self.makeBoardResponse(groupCode: code, nickname: submission.nickname, entryId: 970, packVersion: "pv-v1")
            },
            codeGenerator: { "fallback545" },
            playerNumberGenerator: { 5450 }
        )
        let syncSuite = "Call545Acct.\(UUID().uuidString)"
        createdSuiteNames.append(syncSuite)
        let syncDefaults = UserDefaults(suiteName: syncSuite)!
        syncDefaults.removePersistentDomain(forName: syncSuite)
        let syncStore = DailyGameAccountSyncStore15290(defaults: syncDefaults)
        let accountSync = DailyGameAccountSyncController15290(
            store: syncStore,
            saveHandler: { payload in
                DailyGameSyncSaveResponse15290(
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
        let view = DailyGameView12619(
            vm: vm,
            isSignedIn: true,
            accountUserId: "user-545-target",
            playerName: nil,
            groupBoardVM: DailyGameGroupBoardViewModel12619(
                loader: { code, day in
                    DailyGameGroupBoardResponse12619(day: day ?? dayPT, editionCode: edition.pack.code, groupCode: code, entries: [])
                },
                snapshotStore: store
            ),
            groupStore: store,
            publicBoardVM: DailyGamePublicBoardViewModel12619(
                loader: { day, page, pageSize, _ in
                    DailyGamePublicBoardResponse12619(
                        day: day ?? dayPT,
                        editionCode: edition.pack.code,
                        totalCount: 0,
                        page: page,
                        pageSize: pageSize,
                        totalPages: 1,
                        entries: []
                    )
                },
                snapshotStore: store
            ),
            accountSyncController: accountSync,
            boardAutoSender: sender
        )
        await view.autoSyncFinishedBoard(pack: edition.pack)
        XCTAssertEqual(recorder.calls.count, 1)
        XCTAssertEqual(recorder.calls.first?.groupCode, "restoredx5", "Restored account groupCode must override prior-day kept groupCode on auto-sync")
    }

    func testRenameRejectsChangedVersionTotalOrEqualTotalStepsAndPreservesConfirmedSnapshot545() async {
        let dayPT = "2026-12-21"
        let confirmedEntry = DailyGameGroupBoardEntry12619(
            entryId: 980,
            nickname: "Player 4800",
            answers: [0, 1, 64],
            stepTimes: [5, 5, 5],
            points: 180,
            stepPoints: [60, 60, 60],
            totalTimeSeconds: 15
        )
        let originalConfirmed = DailyGameGroupBoardViewModel12619.ConfirmedSelfBoardSnapshot545(
            groupCode: "rencon545g",
            day: dayPT,
            packVersion: "pv-v1",
            entryId: 980,
            nickname: "Player 4800",
            points: 180,
            stepPoints: [60, 60, 60]
        )

        func makeRenameBoard(version: String?, points: Int, stepPoints: [Int]) -> DailyGameGroupBoardResponse12619 {
            let entry = DailyGameGroupBoardEntry12619(
                entryId: 980,
                nickname: "Riley",
                answers: [0, 1, 64],
                stepTimes: [5, 5, 5],
                points: points,
                stepPoints: stepPoints,
                totalTimeSeconds: 15
            )
            return DailyGameGroupBoardResponse12619(
                day: dayPT,
                editionCode: dayPT,
                groupCode: "rencon545g",
                entries: [entry],
                entryId: 980,
                packVersion: version
            )
        }

        // Inline and prompted renames must reject version drift, total drift, and equal-total step drift.
        let badCases: [(String, DailyGameGroupBoardResponse12619)] = [
            ("version_drift", makeRenameBoard(version: "pv-v2", points: 180, stepPoints: [60, 60, 60])),
            ("total_drift", makeRenameBoard(version: "pv-v1", points: 170, stepPoints: [50, 60, 60])),
            ("equal_total_step_drift", makeRenameBoard(version: "pv-v1", points: 180, stepPoints: [50, 70, 60])),
        ]
        for (label, badBoard) in badCases {
            for mode in ["inline", "prompted"] {
                let store = makeIsolatedStore()
                store.saveKeptGroupCode("rencon545g")
                store.recordSubmitted(
                    groupCode: "rencon545g", dayPT: dayPT, nickname: "Player 4800",
                    entryId: 980, entryKey: "key-980", packVersion: "pv-v1"
                )
                store.saveConfirmedSelfSnapshot(originalConfirmed)
                let vm = DailyGameGroupBoardViewModel12619(
                    renamer: { _, _, _, _ in badBoard },
                    snapshotStore: store
                )
                if mode == "inline" {
                    let res = await vm.renameBoardEntry(groupCode: "rencon545g", dayPT: dayPT, rawName: "Riley", store: store)
                    XCTAssertFalse(res.renamed, "\(mode)/\(label) must reject conflicting rename")
                } else {
                    let res = await vm.commitSendName15642Detailed(
                        dayPT: dayPT, answers: [0, 1, 64], stepTimes: [5, 5, 5],
                        incomingGroupCode: "rencon545g", rawName: "Riley", store: store, packVersion: "pv-v1"
                    )
                    XCTAssertFalse(res.posted, "\(mode)/\(label) must reject conflicting rename")
                    XCTAssertTrue(res.packChanged, "\(mode)/\(label) must flag packChanged")
                }
                XCTAssertEqual(store.confirmedSelfSnapshot(groupCode: "rencon545g", dayPT: dayPT), originalConfirmed, "\(mode)/\(label) must keep original confirmed snapshot")
                XCTAssertTrue(vm.isPackVersionRejected545(packVersion: "pv-v1", dayPT: dayPT))
                // Defense-in-depth: direct recordConfirmedSelfSnapshot also refuses to overwrite same entryId on conflict.
                vm.recordConfirmedSelfSnapshot(board: badBoard, entryId: 980, nickname: "Riley", targetStore: store)
                XCTAssertEqual(store.confirmedSelfSnapshot(groupCode: "rencon545g", dayPT: dayPT), originalConfirmed)
            }
        }

        // Aligned rename control succeeds and keeps snapshot aligned.
        let alignedStore = makeIsolatedStore()
        alignedStore.saveKeptGroupCode("rencon545g")
        alignedStore.recordSubmitted(
            groupCode: "rencon545g", dayPT: dayPT, nickname: "Player 4800",
            entryId: 980, entryKey: "key-980", packVersion: "pv-v1"
        )
        alignedStore.saveConfirmedSelfSnapshot(originalConfirmed)
        let alignedBoard = makeRenameBoard(version: "pv-v1", points: 180, stepPoints: [60, 60, 60])
        let alignedVM = DailyGameGroupBoardViewModel12619(
            renamer: { _, _, _, _ in alignedBoard },
            snapshotStore: alignedStore
        )
        let alignedRes = await alignedVM.renameBoardEntry(groupCode: "rencon545g", dayPT: dayPT, rawName: "Riley", store: alignedStore)
        XCTAssertTrue(alignedRes.renamed)
        XCTAssertEqual(alignedStore.confirmedSelfSnapshot(groupCode: "rencon545g", dayPT: dayPT)?.nickname, "Riley")
        XCTAssertEqual(alignedStore.confirmedSelfSnapshot(groupCode: "rencon545g", dayPT: dayPT)?.points, confirmedEntry.points)
        XCTAssertFalse(alignedVM.isPackVersionRejected545(packVersion: "pv-v1", dayPT: dayPT))
    }

    func testShouldQueueShareAfterPublicReadBlocksLateRenameRejection545() {
        XCTAssertFalse(
            DailyGameView12619.shouldQueueShareAfterPublicRead545(
                isFinished: true,
                currentDayPT: "2026-12-21",
                expectedDayPT: "2026-12-21",
                currentPackVersion: "pv-v1",
                expectedPackVersion: "pv-v1",
                hasPackChangedMessage: false,
                currentSubmitGeneration: 2,
                expectedSubmitGeneration: 2,
                currentRefreshGeneration: 1,
                expectedRefreshGeneration: 1,
                isPackVersionRejected: true
            ),
            "Late rename 409 rejection recorded while public GET was in flight must block invite queuing"
        )
        XCTAssertTrue(
            DailyGameView12619.shouldQueueShareAfterPublicRead545(
                isFinished: true,
                currentDayPT: "2026-12-21",
                expectedDayPT: "2026-12-21",
                currentPackVersion: "pv-v1",
                expectedPackVersion: "pv-v1",
                hasPackChangedMessage: false,
                currentSubmitGeneration: 2,
                expectedSubmitGeneration: 2,
                currentRefreshGeneration: 1,
                expectedRefreshGeneration: 1,
                isPackVersionRejected: false
            )
        )
    }

    func testStartFreshClearsStaleReceiptFromFirstAccountPayloadAndSentNote545() async throws {
        let dayPT = "2026-12-21"
        let edition = makeEdition(day: dayPT, packVersion: "pv-v1")
        let store = makeIsolatedStore()
        store.saveKeptGroupCode("freshac545")
        store.recordSubmitted(
            groupCode: "freshac545",
            dayPT: dayPT,
            nickname: "Player 4900",
            entryId: 990,
            entryKey: "key-990",
            packVersion: "pv-v1"
        )
        let vm = DailyGameViewModel12619(
            loader: { edition },
            tracker: makeIsolatedTracker(),
            anonymousBackTomorrowRecorder: { _ in },
            runClockLoop: false
        )
        await vm.load(restoreSavedCompletion: false, expectedDayPT: dayPT)

        let syncSuite = "Call545StaleAcc.\(UUID().uuidString)"
        createdSuiteNames.append(syncSuite)
        let syncDefaults = UserDefaults(suiteName: syncSuite)!
        syncDefaults.removePersistentDomain(forName: syncSuite)
        let accountSync = DailyGameAccountSyncController15290(
            store: DailyGameAccountSyncStore15290(defaults: syncDefaults),
            saveHandler: { payload in
                DailyGameSyncSaveResponse15290(
                    status: "saved",
                    game: DailyGameSyncedGame15290(
                        id: 1, gameKind: payload.gameKind, dayPt: payload.dayPt,
                        clientGameId: payload.clientGameId, editionCode: payload.editionCode,
                        boardEntryId: payload.boardEntryId, score: payload.score,
                        correctCount: payload.correctCount, cardsCount: payload.cardsCount,
                        avgMiss: payload.avgMiss, stepTimes: payload.stepTimes, completedAt: nil
                    )
                )
            },
            carryInHandler: { _ in
                DailyGameSyncCarryInResponse15290(savedCount: 0, alreadySavedCount: 0, keptExistingDailyCount: 0, results: [])
            }
        )
        let view = DailyGameView12619(
            vm: vm,
            isSignedIn: true,
            accountUserId: "user-545-fresh",
            playerName: nil,
            groupBoardVM: DailyGameGroupBoardViewModel12619(snapshotStore: store),
            groupStore: store,
            publicBoardVM: DailyGamePublicBoardViewModel12619(snapshotStore: store),
            accountSyncController: accountSync
        )

        // Before Start fresh, current-run receipt is valid.
        XCTAssertTrue(view.hasSentFinishedScoreToBoard)
        XCTAssertEqual(view.buildFinishedSyncPayload(pack: edition.pack, source: "live").boardEntryId, 990)

        // After Start fresh (same packVersion!), history stays intact, but neither sent note nor first account payload uses old entry 990.
        store.bumpFreshRunGeneration(dayPT: dayPT)
        XCTAssertEqual(store.submittedEntryId(groupCode: "freshac545", dayPT: dayPT), 990)
        XCTAssertFalse(view.hasSentFinishedScoreToBoard)
        let freshPayload = view.buildFinishedSyncPayload(pack: edition.pack, source: "live")
        XCTAssertNil(freshPayload.boardEntryId, "First account save after Start fresh must not carry prior run's board_entry_id")
        XCTAssertNil(freshPayload.metaJson.groupCode)
    }

    func testRestoredGroupCodePersistsAfterAutoSyncPackChanged545() async throws {
        let dayPT = "2026-12-21"
        let edition = makeEdition(day: dayPT, packVersion: "pv-v1")
        let accountJSON = Data(#"""
        {
          "day_pt": "2026-12-21",
          "daily_played": true,
          "daily_days_played": 2,
          "daily_streak": 2,
          "daily_game": {
            "day_pt": "2026-12-21",
            "client_game_id": "web-daily-2026-12-21",
            "edition_code": "2026-12-21",
            "board_entry_id": null,
            "step_times": [5, 5, 5],
            "meta_json": { "pack_version": "pv-v1", "group_code": "restoredx6" },
            "answers": [
              {"card_index": 0, "card_id": "inv-c1", "guess_value": 0},
              {"card_index": 1, "card_id": "inv-c2", "guess_value": 1},
              {"card_index": 2, "card_id": "inv-c3", "guess_value": 64}
            ]
          }
        }
        """#.utf8)
        let config = URLSessionConfiguration.ephemeral
        config.protocolClasses = [Call545AccountOrigin.self]
        Call545AccountOrigin.handler = { req in
            if req.url?.path == "/api/guess/me/stats" {
                return (200, Data(#"{"available":false,"days_played":0,"current_streak":0,"best_streak":0,"accuracy_by_topic":{},"recent_plays":[]}"#.utf8))
            }
            return (200, accountJSON)
        }
        let api = APIClient(session: URLSession(configuration: config))
        let formatter = ISO8601DateFormatter()
        let packDate = try XCTUnwrap(formatter.date(from: "\(dayPT)T18:00:00Z"))
        let vm = DailyGameViewModel12619(
            loader: { edition },
            tracker: makeIsolatedTracker(),
            anonymousBackTomorrowRecorder: { _ in },
            runClockLoop: false
        )
        await vm.load(restoreSavedCompletion: false, expectedDayPT: dayPT)
        await vm.refreshForPlayDoor(accountUserID: "user-545-fresh-tgt", date: packDate, api: api)

        let store = makeIsolatedStore()
        store.saveKeptGroupCode("priory545k")
        let sender = DailyGameBoardAutoSenderCall211(
            store: store,
            tracker: makeIsolatedTracker(),
            submitter: { _, _ in
                throw APIError.httpError(statusCode: 409, body: #"{"detail":{"reason":"daily_pack_changed"}}"#)
            },
            codeGenerator: { "fallback546" },
            playerNumberGenerator: { 5460 }
        )
        let syncSuite = "Call545FreshTgt.\(UUID().uuidString)"
        createdSuiteNames.append(syncSuite)
        let syncDefaults = UserDefaults(suiteName: syncSuite)!
        syncDefaults.removePersistentDomain(forName: syncSuite)
        let accountSync = DailyGameAccountSyncController15290(
            store: DailyGameAccountSyncStore15290(defaults: syncDefaults),
            saveHandler: { payload in
                DailyGameSyncSaveResponse15290(
                    status: "saved",
                    game: DailyGameSyncedGame15290(
                        id: 1, gameKind: payload.gameKind, dayPt: payload.dayPt,
                        clientGameId: payload.clientGameId, editionCode: payload.editionCode,
                        boardEntryId: payload.boardEntryId, score: payload.score,
                        correctCount: payload.correctCount, cardsCount: payload.cardsCount,
                        avgMiss: payload.avgMiss, stepTimes: payload.stepTimes, completedAt: nil
                    )
                )
            },
            carryInHandler: { _ in
                DailyGameSyncCarryInResponse15290(savedCount: 0, alreadySavedCount: 0, keptExistingDailyCount: 0, results: [])
            }
        )
        let view = DailyGameView12619(
            vm: vm,
            isSignedIn: true,
            accountUserId: "user-545-fresh-tgt",
            playerName: nil,
            groupBoardVM: DailyGameGroupBoardViewModel12619(snapshotStore: store),
            groupStore: store,
            publicBoardVM: DailyGamePublicBoardViewModel12619(snapshotStore: store),
            accountSyncController: accountSync,
            boardAutoSender: sender
        )
        await view.autoSyncFinishedBoard(pack: edition.pack)
        XCTAssertEqual(store.keptGroupCode, "restoredx6", "Pack-changed auto-sync on restored X must preserve X over prior-day Y")
    }

    func testEmptyStepPointsPublicSelfReadDoesNotClearPriorConflict545() async {
        func makePublicBoard(stepPoints: [Int]) -> DailyGamePublicBoardResponse12619 {
            let row = DailyGamePublicBoardEntry12619(
                entryId: 995, rank: 1, nickname: "Casey", points: 180,
                stepPoints: stepPoints, stepLabels: ["Easy", "Medium", "Hard"], totalTimeSeconds: 30
            )
            return DailyGamePublicBoardResponse12619(
                day: "2026-12-21", editionCode: "2026-12-21",
                totalCount: 1, page: 1, totalPages: 1, entries: [row], me: row
            )
        }
        let store = makeIsolatedStore()
        store.saveConfirmedSelfSnapshot(
            DailyGameGroupBoardViewModel12619.ConfirmedSelfBoardSnapshot545(
                groupCode: "empty545gr", day: "2026-12-21", packVersion: "pv-v1",
                entryId: 995, nickname: "Casey", points: 180, stepPoints: [60, 60, 60]
            )
        )
        var nextBoard = makePublicBoard(stepPoints: [50, 70, 60])
        let pubVM = DailyGamePublicBoardViewModel12619(
            loader: { _, _, _, _ in nextBoard },
            snapshotStore: store
        )
        await pubVM.load(day: "2026-12-21", page: 1, entryId: 995, groupCode: "empty545gr")
        XCTAssertTrue(pubVM.hasConflict545(day: "2026-12-21", groupCode: "empty545gr"))

        // Empty stepPoints array with matching total must NOT clear prior step drift conflict.
        nextBoard = makePublicBoard(stepPoints: [])
        await pubVM.load(day: "2026-12-21", page: 1, entryId: 995, groupCode: "empty545gr")
        XCTAssertTrue(pubVM.hasConflict545(day: "2026-12-21", groupCode: "empty545gr"))
        XCTAssertEqual(pubVM.refreshError, DailyGameGroupBoardViewModel12619.dailyPackChangedMessage)

        // Exact matching stepPoints clears cleanly.
        nextBoard = makePublicBoard(stepPoints: [60, 60, 60])
        await pubVM.load(day: "2026-12-21", page: 1, entryId: 995, groupCode: "empty545gr")
        XCTAssertFalse(pubVM.hasConflict545(day: "2026-12-21", groupCode: "empty545gr"))
    }

    func testDelayedGroupAPublicLoadChecksActiveGroupBAtCompletionAndPreservesNoAutoRetry545() async {
        let dayPT = "2026-12-21"
        let entryId = 996
        func makePublicBoard(points: Int, stepPoints: [Int]) -> DailyGamePublicBoardResponse12619 {
            let row = DailyGamePublicBoardEntry12619(
                entryId: entryId, rank: 1, nickname: "Sora", points: points,
                stepPoints: stepPoints, stepLabels: ["Easy", "Medium", "Hard"], totalTimeSeconds: 28
            )
            return DailyGamePublicBoardResponse12619(
                day: dayPT, editionCode: dayPT,
                totalCount: 1, page: 1, totalPages: 1, entries: [row], me: row
            )
        }
        func makeSnapshot(groupCode: String, points: Int, stepPoints: [Int]) -> DailyGameGroupBoardViewModel12619.ConfirmedSelfBoardSnapshot545 {
            DailyGameGroupBoardViewModel12619.ConfirmedSelfBoardSnapshot545(
                groupCode: groupCode, day: dayPT, packVersion: "pv-v1",
                entryId: entryId, nickname: "Sora", points: points, stepPoints: stepPoints
            )
        }

        // Case 1: First load for group A held in flight -> switch to conflicting group B -> release A.
        let store1 = makeIsolatedStore()
        store1.saveConfirmedSelfSnapshot(makeSnapshot(groupCode: "grpa545x", points: 180, stepPoints: [60, 60, 60]))
        store1.saveConfirmedSelfSnapshot(makeSnapshot(groupCode: "grpb545x", points: 150, stepPoints: [50, 50, 50]))
        var calls1 = 0
        var cont1: CheckedContinuation<DailyGamePublicBoardResponse12619, Never>?
        var entered1Cont: AsyncStream<Void>.Continuation?
        let entered1 = AsyncStream<Void> { cont in
            entered1Cont = cont
        }
        var entered1Iter = entered1.makeAsyncIterator()
        let vm1 = DailyGamePublicBoardViewModel12619(
            loader: { _, _, _, _ in
                calls1 += 1
                entered1Cont?.yield(())
                return await withCheckedContinuation { cont in
                    cont1 = cont
                }
            },
            snapshotStore: store1
        )
        let task1 = Task {
            await vm1.load(day: dayPT, page: 1, entryId: entryId, groupCode: "grpa545x")
        }
        _ = await entered1Iter.next()
        XCTAssertEqual(vm1.state, .loading)
        // Switch active group to conflicting B while A is still loading.
        vm1.setActiveGroupCode545("grpb545x", day: dayPT, entryId: entryId)
        cont1?.resume(returning: makePublicBoard(points: 180, stepPoints: [60, 60, 60]))
        await task1.value
        XCTAssertEqual(vm1.state, .failed(DailyGameGroupBoardViewModel12619.dailyPackChangedMessage))
        XCTAssertEqual(vm1.refreshError, DailyGameGroupBoardViewModel12619.dailyPackChangedMessage)
        XCTAssertTrue(vm1.hasConflict545(day: dayPT, groupCode: "grpb545x"))
        XCTAssertEqual(calls1, 1)

        // Case 4 (no-auto-retry): calling setActiveGroupCode545 while failed must NOT trigger a new loader call.
        vm1.setActiveGroupCode545("grpc545x", day: dayPT, entryId: entryId)
        XCTAssertEqual(vm1.state, .failed(DailyGameGroupBoardViewModel12619.dailyPackChangedMessage))
        XCTAssertEqual(calls1, 1, "Group switch on failed public board must not auto-retry")

        // Case 2: Refresh for group A held in flight while existing board matches B -> switch to B -> delayed A conflicts with B.
        let store2 = makeIsolatedStore()
        store2.saveConfirmedSelfSnapshot(makeSnapshot(groupCode: "grpb545x", points: 140, stepPoints: [40, 50, 50]))
        let initialBoardB = makePublicBoard(points: 140, stepPoints: [40, 50, 50])
        let conflictingBoardA = makePublicBoard(points: 180, stepPoints: [60, 60, 60])
        var shouldHold2 = false
        var cont2: CheckedContinuation<DailyGamePublicBoardResponse12619, Never>?
        var entered2Cont: AsyncStream<Void>.Continuation?
        let entered2 = AsyncStream<Void> { cont in
            entered2Cont = cont
        }
        var entered2Iter = entered2.makeAsyncIterator()
        let vm2 = DailyGamePublicBoardViewModel12619(
            loader: { _, _, _, _ in
                if shouldHold2 {
                    entered2Cont?.yield(())
                    return await withCheckedContinuation { cont in
                        cont2 = cont
                    }
                }
                return initialBoardB
            },
            snapshotStore: store2
        )
        await vm2.load(day: dayPT, page: 1, entryId: entryId, groupCode: "grpb545x")
        XCTAssertEqual(vm2.state, .loaded(initialBoardB))
        shouldHold2 = true
        let task2 = Task {
            await vm2.load(day: dayPT, page: 1, entryId: entryId, groupCode: "grpa545x")
        }
        _ = await entered2Iter.next()
        // Reconcile sees existing board matching B (140), so only A's delayed completion (180) catches the conflict with B.
        vm2.setActiveGroupCode545("grpb545x", day: dayPT, entryId: entryId)
        XCTAssertEqual(vm2.state, .loaded(initialBoardB))
        cont2?.resume(returning: conflictingBoardA)
        await task2.value
        XCTAssertEqual(vm2.state, .loaded(initialBoardB), "Refresh conflict must retain existing aligned board")
        XCTAssertEqual(vm2.refreshError, DailyGameGroupBoardViewModel12619.dailyPackChangedMessage)
        XCTAssertTrue(vm2.hasConflict545(day: dayPT, groupCode: "grpb545x"))
        XCTAssertFalse(vm2.isRefreshing)

        // Case 3: Delayed A -> switch to aligned B -> B clears cleanly while unrelated group C conflict is retained.
        let store3 = makeIsolatedStore()
        store3.saveConfirmedSelfSnapshot(makeSnapshot(groupCode: "grpa545x", points: 180, stepPoints: [60, 60, 60]))
        store3.saveConfirmedSelfSnapshot(makeSnapshot(groupCode: "grpb545x", points: 180, stepPoints: [60, 60, 60]))
        store3.saveConfirmedSelfSnapshot(makeSnapshot(groupCode: "grpc545x", points: 120, stepPoints: [40, 40, 40]))
        var nextBoard3 = makePublicBoard(points: 180, stepPoints: [60, 60, 60])
        var holdAligned = false
        var cont3: CheckedContinuation<DailyGamePublicBoardResponse12619, Never>?
        var entered3Cont: AsyncStream<Void>.Continuation?
        let entered3 = AsyncStream<Void> { cont in
            entered3Cont = cont
        }
        var entered3Iter = entered3.makeAsyncIterator()
        let vm3Both = DailyGamePublicBoardViewModel12619(
            loader: { _, _, _, _ in
                if holdAligned {
                    entered3Cont?.yield(())
                    return await withCheckedContinuation { cont in
                        cont3 = cont
                    }
                }
                return nextBoard3
            },
            snapshotStore: store3
        )
        // First hit group C conflict (points 180 vs C snapshot 120).
        await vm3Both.load(day: dayPT, page: 1, entryId: entryId, groupCode: "grpc545x")
        XCTAssertTrue(vm3Both.hasConflict545(day: dayPT, groupCode: "grpc545x"))
        // Seed group B conflict (points 170 vs B snapshot 180).
        nextBoard3 = makePublicBoard(points: 170, stepPoints: [50, 60, 60])
        await vm3Both.load(day: dayPT, page: 1, entryId: entryId, groupCode: "grpb545x")
        XCTAssertTrue(vm3Both.hasConflict545(day: dayPT, groupCode: "grpb545x"))
        // Now hold a delayed request for A returning 180/[60,60,60], switch active group to B, release A.
        let alignedBoard = makePublicBoard(points: 180, stepPoints: [60, 60, 60])
        nextBoard3 = alignedBoard
        holdAligned = true
        let task3 = Task {
            await vm3Both.load(day: dayPT, page: 1, entryId: entryId, groupCode: "grpa545x")
        }
        _ = await entered3Iter.next()
        vm3Both.setActiveGroupCode545("grpb545x", day: dayPT, entryId: entryId)
        cont3?.resume(returning: alignedBoard)
        await task3.value
        XCTAssertEqual(vm3Both.state, .loaded(alignedBoard))
        XCTAssertNil(vm3Both.refreshError)
        XCTAssertFalse(vm3Both.hasConflict545(day: dayPT, groupCode: "grpb545x"), "Aligned B must clear B conflict")
        XCTAssertTrue(vm3Both.hasConflict545(day: dayPT, groupCode: "grpc545x"), "Unrelated group C conflict must be retained")
    }

    func testDistinctIdOverlappingGroupSwitchDoesNotPoisonBInEitherCompletionOrder545() async {
        let dayPT = "2026-12-21"
        func makeBoard(
            rowA: DailyGamePublicBoardEntry12619,
            rowB: DailyGamePublicBoardEntry12619,
            me: DailyGamePublicBoardEntry12619?
        ) -> DailyGamePublicBoardResponse12619 {
            DailyGamePublicBoardResponse12619(
                day: dayPT, editionCode: dayPT, totalCount: 2, page: 1, totalPages: 1,
                entries: [rowA, rowB], me: me
            )
        }
        let orientations = [(901, 902), (902, 901)]
        for (idA, idB) in orientations {
            for bCompletesFirst in [true, false] {
                let store = makeIsolatedStore()
                store.saveConfirmedSelfSnapshot(
                    DailyGameGroupBoardViewModel12619.ConfirmedSelfBoardSnapshot545(
                        groupCode: "grpa545d", day: dayPT, packVersion: "pv-v1",
                        entryId: idA, nickname: "Sora", points: 180, stepPoints: [60, 60, 60]
                    )
                )
                store.saveConfirmedSelfSnapshot(
                    DailyGameGroupBoardViewModel12619.ConfirmedSelfBoardSnapshot545(
                        groupCode: "grpb545d", day: dayPT, packVersion: "pv-v1",
                        entryId: idB, nickname: "Mina", points: 150, stepPoints: [50, 50, 50]
                    )
                )
                let rowA = DailyGamePublicBoardEntry12619(
                    entryId: idA, rank: 1, nickname: "Sora", points: 180,
                    stepPoints: [60, 60, 60], stepLabels: ["Easy", "Med", "Hard"], totalTimeSeconds: 22
                )
                let rowB = DailyGamePublicBoardEntry12619(
                    entryId: idB, rank: 2, nickname: "Mina", points: 150,
                    stepPoints: [50, 50, 50], stepLabels: ["Easy", "Med", "Hard"], totalTimeSeconds: 28
                )
                let boardA = makeBoard(rowA: rowA, rowB: rowB, me: rowA)
                let boardB = makeBoard(rowA: rowA, rowB: rowB, me: rowB)
                let noSelfBoard = makeBoard(rowA: rowA, rowB: rowB, me: nil)

                var contA: CheckedContinuation<DailyGamePublicBoardResponse12619, Error>?
                var contB: CheckedContinuation<DailyGamePublicBoardResponse12619, Error>?
                var enteredACont: AsyncStream<Void>.Continuation?
                var enteredBCont: AsyncStream<Void>.Continuation?
                var enteredAIter = AsyncStream<Void> { enteredACont = $0 }.makeAsyncIterator()
                var enteredBIter = AsyncStream<Void> { enteredBCont = $0 }.makeAsyncIterator()
                var mode = "hold"

                let pubVM = DailyGamePublicBoardViewModel12619(
                    loader: { _, _, _, reqEntryId in
                        if mode == "fail" {
                            throw APIError.httpError(statusCode: 500, body: "offline")
                        }
                        if mode == "noself" {
                            return noSelfBoard
                        }
                        if reqEntryId == idA {
                            enteredACont?.yield(())
                            return try await withCheckedThrowingContinuation { contA = $0 }
                        } else {
                            enteredBCont?.yield(())
                            return try await withCheckedThrowingContinuation { contB = $0 }
                        }
                    },
                    snapshotStore: store
                )

                let taskA = Task {
                    await pubVM.load(day: dayPT, page: 1, entryId: idA, groupCode: "grpa545d")
                }
                _ = await enteredAIter.next()

                // Switch active group to B with B's own distinct entry ID and start B's read.
                pubVM.setActiveGroupCode545("grpb545d", day: dayPT, entryId: idB)
                let taskB = Task {
                    await pubVM.load(day: dayPT, page: 1, entryId: idB, groupCode: "grpb545d")
                }
                _ = await enteredBIter.next()

                if bCompletesFirst {
                    contB?.resume(returning: boardB)
                    await taskB.value
                    contA?.resume(returning: boardA)
                    await taskA.value
                } else {
                    contA?.resume(returning: boardA)
                    await taskA.value
                    contB?.resume(returning: boardB)
                    await taskB.value
                }

                let label = "A=\(idA)/B=\(idB)/bFirst=\(bCompletesFirst)"
                XCTAssertEqual(pubVM.state, .loaded(boardB), "[\(label)] B must stay loaded")
                XCTAssertNil(pubVM.refreshError, "[\(label)] distinct late A must not set refreshError on B")
                XCTAssertFalse(pubVM.hasConflict545(day: dayPT, groupCode: "grpb545d"), "[\(label)] distinct late A must not poison B")
                XCTAssertFalse(pubVM.lastLoadDetectedConflict545, "[\(label)] lastLoadDetectedConflict545 must stay false")

                // Follow-up network error must not surface a phantom conflict on B.
                mode = "fail"
                await pubVM.load(day: dayPT, page: 1, entryId: idB, groupCode: "grpb545d")
                XCTAssertEqual(pubVM.refreshError, DailyGameCopy12619.publicBoardRefreshError, "[\(label)] follow-up network error should show generic refresh error")
                XCTAssertFalse(pubVM.hasConflict545(day: dayPT, groupCode: "grpb545d"), "[\(label)] no phantom B conflict after network error")

                // Follow-up no-self read must remain conflict-free on B.
                mode = "noself"
                await pubVM.load(day: dayPT, page: 1, entryId: idB, groupCode: "grpb545d")
                XCTAssertNil(pubVM.refreshError, "[\(label)] no-self read must remain clean")
                XCTAssertFalse(pubVM.hasConflict545(day: dayPT, groupCode: "grpb545d"), "[\(label)] no phantom B conflict after no-self read")
            }
        }
    }

    func testSameIdAliasLoadedSwitchAndBeforeBStart7921183898_545() async {
        let dayPT = "2026-12-21"
        func makeEntry(id: Int, rank: Int, nickname: String, points: Int, steps: [Int]) -> DailyGamePublicBoardEntry12619 {
            DailyGamePublicBoardEntry12619(
                entryId: id, rank: rank, nickname: nickname, points: points,
                stepPoints: steps, stepLabels: ["Easy", "Med", "Hard"], totalTimeSeconds: 25
            )
        }

        // 1. SAME_ID_ALIAS: same restored request ID (950), canonical duplicate alias me.entryId = 900.
        for onPage in [true, false] {
            let aliasDrifted = makeEntry(id: 900, rank: 1, nickname: "Sora", points: 170, steps: [50, 60, 60])
            let aliasAligned = makeEntry(id: 900, rank: 1, nickname: "Sora", points: 180, steps: [60, 60, 60])
            let peer = makeEntry(id: 999, rank: 2, nickname: "Riley", points: 120, steps: [40, 40, 40])
            let driftBoard = DailyGamePublicBoardResponse12619(
                day: dayPT, editionCode: dayPT, totalCount: 2, page: 1, totalPages: 1,
                entries: onPage ? [aliasDrifted, peer] : [peer], me: aliasDrifted
            )
            let alignedBoard = DailyGamePublicBoardResponse12619(
                day: dayPT, editionCode: dayPT, totalCount: 2, page: 1, totalPages: 1,
                entries: onPage ? [aliasAligned, peer] : [peer], me: aliasAligned
            )

            let storeDrift = makeIsolatedStore()
            storeDrift.saveConfirmedSelfSnapshot(
                DailyGameGroupBoardViewModel12619.ConfirmedSelfBoardSnapshot545(
                    groupCode: "grpb545a", day: dayPT, packVersion: "pv-v1",
                    entryId: 900, nickname: "Sora", points: 180, stepPoints: [60, 60, 60]
                )
            )
            var contDrift: CheckedContinuation<DailyGamePublicBoardResponse12619, Never>?
            var enteredDriftCont: AsyncStream<Void>.Continuation?
            var enteredDriftIter = AsyncStream<Void> { enteredDriftCont = $0 }.makeAsyncIterator()
            let vmDrift = DailyGamePublicBoardViewModel12619(
                loader: { _, _, _, _ in
                    enteredDriftCont?.yield(())
                    return await withCheckedContinuation { contDrift = $0 }
                },
                snapshotStore: storeDrift
            )
            let taskDrift = Task { await vmDrift.load(day: dayPT, page: 1, entryId: 950, groupCode: "grpa545a") }
            _ = await enteredDriftIter.next()
            // Switch to B with the SAME restored request ID (950), no replacement read.
            vmDrift.setActiveGroupCode545("grpb545a", day: dayPT, entryId: 950)
            contDrift?.resume(returning: driftBoard)
            await taskDrift.value
            XCTAssertEqual(vmDrift.state, .failed(DailyGameGroupBoardViewModel12619.dailyPackChangedMessage), "onPage=\(onPage): SAME_ID_ALIAS drift must be detected")
            XCTAssertTrue(vmDrift.hasConflict545(day: dayPT, groupCode: "grpb545a"), "onPage=\(onPage): B conflict must be latched")

            // Aligned alias clears cleanly without false conflict.
            var contAlign: CheckedContinuation<DailyGamePublicBoardResponse12619, Never>?
            var enteredAlignCont: AsyncStream<Void>.Continuation?
            var enteredAlignIter = AsyncStream<Void> { enteredAlignCont = $0 }.makeAsyncIterator()
            let vmAlign = DailyGamePublicBoardViewModel12619(
                loader: { _, _, _, _ in
                    enteredAlignCont?.yield(())
                    return await withCheckedContinuation { contAlign = $0 }
                },
                snapshotStore: storeDrift
            )
            let taskAlign = Task { await vmAlign.load(day: dayPT, page: 1, entryId: 950, groupCode: "grpa545a") }
            _ = await enteredAlignIter.next()
            vmAlign.setActiveGroupCode545("grpb545a", day: dayPT, entryId: 950)
            contAlign?.resume(returning: alignedBoard)
            await taskAlign.value
            XCTAssertEqual(vmAlign.state, .loaded(alignedBoard), "onPage=\(onPage): SAME_ID_ALIAS aligned board must load cleanly")
            XCTAssertFalse(vmAlign.hasConflict545(day: dayPT, groupCode: "grpb545a"))
        }

        // 2. LOADED_SWITCH: distinct IDs (901, 902), COMPLETE_A(901) -> SWITCH_B(902) drops foreign A me with no false conflict.
        let store2 = makeIsolatedStore()
        store2.saveConfirmedSelfSnapshot(
            DailyGameGroupBoardViewModel12619.ConfirmedSelfBoardSnapshot545(
                groupCode: "grpa545l", day: dayPT, packVersion: "pv-v1",
                entryId: 901, nickname: "Sora", points: 180, stepPoints: [60, 60, 60]
            )
        )
        store2.saveConfirmedSelfSnapshot(
            DailyGameGroupBoardViewModel12619.ConfirmedSelfBoardSnapshot545(
                groupCode: "grpb545l", day: dayPT, packVersion: "pv-v1",
                entryId: 902, nickname: "Mina", points: 150, stepPoints: [50, 50, 50]
            )
        )
        let rowA = makeEntry(id: 901, rank: 1, nickname: "Sora", points: 180, steps: [60, 60, 60])
        let rowB = makeEntry(id: 902, rank: 2, nickname: "Mina", points: 150, steps: [50, 50, 50])
        let boardA = DailyGamePublicBoardResponse12619(
            day: dayPT, editionCode: dayPT, totalCount: 2, page: 1, totalPages: 1,
            entries: [rowA, rowB], me: rowA
        )
        let noSelfBoard = DailyGamePublicBoardResponse12619(
            day: dayPT, editionCode: dayPT, totalCount: 2, page: 1, totalPages: 1,
            entries: [rowA, rowB], me: nil
        )
        var mode2 = "a"
        let vm2 = DailyGamePublicBoardViewModel12619(
            loader: { _, _, _, _ in
                if mode2 == "fail" { throw APIError.httpError(statusCode: 500, body: "offline") }
                if mode2 == "noself" { return noSelfBoard }
                return boardA
            },
            snapshotStore: store2
        )
        await vm2.load(day: dayPT, page: 1, entryId: 901, groupCode: "grpa545l")
        XCTAssertEqual(vm2.state, .loaded(boardA))
        vm2.setActiveGroupCode545("grpb545l", day: dayPT, entryId: 902)
        XCTAssertFalse(vm2.hasConflict545(day: dayPT, groupCode: "grpb545l"), "LOADED_SWITCH must not flag distinct B against A's me")
        XCTAssertEqual(vm2.state, .loaded(noSelfBoard), "LOADED_SWITCH must clear foreign A me from loaded board")
        mode2 = "fail"
        await vm2.load(day: dayPT, page: 1, entryId: 902, groupCode: "grpb545l")
        XCTAssertFalse(vm2.hasConflict545(day: dayPT, groupCode: "grpb545l"))
        XCTAssertEqual(vm2.refreshError, DailyGameCopy12619.publicBoardRefreshError)
        mode2 = "noself"
        await vm2.load(day: dayPT, page: 1, entryId: 902, groupCode: "grpb545l")
        XCTAssertFalse(vm2.hasConflict545(day: dayPT, groupCode: "grpb545l"))
        XCTAssertNil(vm2.refreshError)

        // 3. BEFORE_B_START: HOLD_A(901) -> SWITCH_B(902) -> RELEASE_A -> START_B(902) -> NETWORK_ERROR keeps me == nil (no double-self).
        var cont3: CheckedContinuation<DailyGamePublicBoardResponse12619, Error>?
        var entered3Cont: AsyncStream<Void>.Continuation?
        var entered3Iter = AsyncStream<Void> { entered3Cont = $0 }.makeAsyncIterator()
        var failB = false
        let vm3 = DailyGamePublicBoardViewModel12619(
            loader: { _, _, _, _ in
                if failB { throw APIError.httpError(statusCode: 500, body: "offline") }
                entered3Cont?.yield(())
                return try await withCheckedThrowingContinuation { cont3 = $0 }
            },
            snapshotStore: store2
        )
        let task3 = Task { await vm3.load(day: dayPT, page: 1, entryId: 901, groupCode: "grpa545l") }
        _ = await entered3Iter.next()
        vm3.setActiveGroupCode545("grpb545l", day: dayPT, entryId: 902)
        cont3?.resume(returning: boardA)
        await task3.value
        XCTAssertEqual(vm3.state, .loaded(noSelfBoard), "BEFORE_B_START must store board with foreign A me stripped")
        failB = true
        await vm3.load(day: dayPT, page: 1, entryId: 902, groupCode: "grpb545l")
        XCTAssertEqual(vm3.state, .loaded(noSelfBoard), "Network error on B must keep me == nil")

        let card = DailyGamePublicBoardCard12619(
            vm: vm3,
            currentPlayerEntryId: 902,
            onPageChange: { _ in },
            onRetry: {},
            reportController: DailyGameBoardReportController15010(
                store: DailyGameBoardReportedStore15010(defaults: UserDefaults(suiteName: "Call545R7921.\(UUID().uuidString)")!),
                blockedStore: DailyGameBoardBlockedNamesStore15642(defaults: UserDefaults(suiteName: "Call545B7921.\(UUID().uuidString)")!)
            ),
            isToday: true
        )
        let host = hostForMeasurement(NavigationStack { card.padding(16) }.environment(\.colorScheme, .light), at: .large)
        let bounds = CGRect(x: 0, y: 0, width: 390, height: 700)
        host.view.frame = bounds
        let scene = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first
        let window = scene.map { UIWindow(windowScene: $0) } ?? UIWindow(frame: bounds)
        window.frame = bounds
        window.rootViewController = host
        window.isHidden = false
        window.makeKeyAndVisible()
        defer { window.isHidden = true; window.rootViewController = nil }
        for _ in 0..<6 {
            host.view.setNeedsLayout()
            host.view.layoutIfNeeded()
            RunLoop.current.run(until: Date().addingTimeInterval(0.02))
        }
        let strings = DailyGameAXTreeCall227.collectScrollAwareStrings(in: host)
        let flat = strings.joined(separator: " | ")
        XCTAssertFalse(flat.contains("You finished 1st of 2"), "BEFORE_B_START must not show A's rank banner under B: \(flat)")
        XCTAssertEqual(strings.filter { $0 == "More row actions" }.count, 1, "Only A (901) may be reportable — zero double-self: \(strings)")
        XCTAssertTrue(flat.contains("Sora"), "Foreign row A (Sora) must keep its own name: \(flat)")
    }

    func testSameGroupIdChangeAndReturnAfterFailedRead7921792375_545() async {
        let dayPT = "2026-12-21"
        func makeEntry(id: Int, rank: Int, nickname: String, points: Int, steps: [Int]) -> DailyGamePublicBoardEntry12619 {
            DailyGamePublicBoardEntry12619(
                entryId: id, rank: rank, nickname: nickname, points: points,
                stepPoints: steps, stepLabels: ["Easy", "Med", "Hard"], totalTimeSeconds: 25
            )
        }

        // 1. SAME_GROUP_ID_CHANGE: activate group B with nil or oldId -> load(entryId: newValidId, groupCode: B) retains me & banner.
        for initialId in [nil, Optional(901)] {
            for onPage in [true, false] {
                let selfRow = makeEntry(id: 902, rank: 1, nickname: "Sora", points: 180, steps: [60, 60, 60])
                let peerRow = makeEntry(id: 909, rank: 2, nickname: "Riley", points: 120, steps: [40, 40, 40])
                let boardWithMe = DailyGamePublicBoardResponse12619(
                    day: dayPT, editionCode: dayPT, totalCount: 2, page: 1, totalPages: 1,
                    entries: onPage ? [selfRow, peerRow] : [peerRow], me: selfRow
                )
                let store = makeIsolatedStore()
                store.saveConfirmedSelfSnapshot(
                    DailyGameGroupBoardViewModel12619.ConfirmedSelfBoardSnapshot545(
                        groupCode: "grpb545s", day: dayPT, packVersion: "pv-v1",
                        entryId: 902, nickname: "Sora", points: 180, stepPoints: [60, 60, 60]
                    )
                )
                let vm = DailyGamePublicBoardViewModel12619(
                    loader: { _, _, _, _ in boardWithMe },
                    snapshotStore: store
                )
                vm.setActiveGroupCode545("grpb545s", day: dayPT, entryId: initialId)
                await vm.load(day: dayPT, page: 1, entryId: 902, groupCode: "grpb545s")
                if case .loaded(let loaded) = vm.state {
                    XCTAssertEqual(loaded.me?.entryId, 902, "initialId=\(String(describing: initialId)) onPage=\(onPage): valid new ID in same group must retain me")
                } else {
                    XCTFail("Expected loaded state for initialId=\(String(describing: initialId)) onPage=\(onPage), got \(vm.state)")
                }
                XCTAssertNil(vm.refreshError)
                XCTAssertFalse(vm.hasConflict545(day: dayPT, groupCode: "grpb545s"))
            }
        }

        // 2. RETURN_AFTER_FAILED_READ: VALID_A_LOADED -> SWITCH_B -> B_NETWORK_ERROR -> SWITCH_A -> loadIfNeeded(A) reloads A and restores me.
        let rowA = makeEntry(id: 901, rank: 1, nickname: "Sora", points: 180, steps: [60, 60, 60])
        let rowB = makeEntry(id: 902, rank: 2, nickname: "Mina", points: 150, steps: [50, 50, 50])
        let boardA = DailyGamePublicBoardResponse12619(
            day: dayPT, editionCode: dayPT, totalCount: 2, page: 1, totalPages: 1,
            entries: [rowA, rowB], me: rowA
        )
        let storeR = makeIsolatedStore()
        var failB = false
        var loadCallsA = 0
        let vmR = DailyGamePublicBoardViewModel12619(
            loader: { _, _, _, reqId in
                if failB && reqId == 902 {
                    throw APIError.httpError(statusCode: 500, body: "offline")
                }
                if reqId == 901 {
                    loadCallsA += 1
                }
                return boardA
            },
            snapshotStore: storeR
        )
        await vmR.loadIfNeeded(day: dayPT, page: 1, entryId: 901, groupCode: "grpa545r")
        XCTAssertEqual(loadCallsA, 1)
        if case .loaded(let loaded1) = vmR.state {
            XCTAssertEqual(loaded1.me?.entryId, 901)
        } else {
            XCTFail("Expected A loaded with me=901")
        }

        // Switch to B (strips A's me and clears lastLoadedRequestKey), then B fails with network error.
        vmR.setActiveGroupCode545("grpb545r", day: dayPT, entryId: 902)
        failB = true
        await vmR.load(day: dayPT, page: 1, entryId: 902, groupCode: "grpb545r")
        XCTAssertEqual(vmR.refreshError, DailyGameCopy12619.publicBoardRefreshError)

        // Return to A via loadIfNeeded: must reload A (not skip on stale key) and restore me=901.
        vmR.setActiveGroupCode545("grpa545r", day: dayPT, entryId: 901)
        await vmR.loadIfNeeded(day: dayPT, page: 1, entryId: 901, groupCode: "grpa545r")
        XCTAssertEqual(loadCallsA, 2, "Returning to A after sanitized switch + failed B read must reload A")
        if case .loaded(let loaded2) = vmR.state {
            XCTAssertEqual(loaded2.me?.entryId, 901, "Reloaded A must restore me=901 and banner")
        } else {
            XCTFail("Expected A reloaded with me=901")
        }
        XCTAssertNil(vmR.refreshError)
    }

    func testSupersededPriorEntryConflictDoesNotBlockCurrentJoinOrShareCase3AndCase5Preserved545() async {
        let dayPT = "2026-12-21"
        let groupCode = "group549a"
        func makeBoard(entryId: Int, points: Int, steps: [Int]) -> DailyGamePublicBoardResponse12619 {
            let row = DailyGamePublicBoardEntry12619(
                entryId: entryId, rank: 1, nickname: "Row\(entryId)", points: points,
                stepPoints: steps, stepLabels: ["Easy", "Med", "Hard"], totalTimeSeconds: 30
            )
            return DailyGamePublicBoardResponse12619(
                day: dayPT, editionCode: dayPT, totalCount: 1, page: 1, totalPages: 1,
                entries: [row], me: row
            )
        }
        func makeStore() -> DailyGameGroupStore12619 {
            let s = makeIsolatedStore()
            s.saveConfirmedSelfSnapshot(
                DailyGameGroupBoardViewModel12619.ConfirmedSelfBoardSnapshot545(
                    groupCode: groupCode, day: dayPT, packVersion: "pv-1",
                    entryId: 101, nickname: "Row101", points: 100, stepPoints: [30, 30, 40]
                )
            )
            s.saveConfirmedSelfSnapshot(
                DailyGameGroupBoardViewModel12619.ConfirmedSelfBoardSnapshot545(
                    groupCode: groupCode, day: dayPT, packVersion: "pv-1",
                    entryId: 102, nickname: "Row102", points: 100, stepPoints: [30, 30, 40]
                )
            )
            return s
        }
        final class OverlapGate: @unchecked Sendable {
            private let lock = NSLock()
            private var enteredA = false
            private var releasedA = false
            private var onEnteredA: CheckedContinuation<Void, Never>?
            private var onReleaseA: CheckedContinuation<Void, Never>?
            func markEnteredA() {
                lock.lock(); enteredA = true; let c = onEnteredA; onEnteredA = nil; lock.unlock()
                c?.resume()
            }
            func waitEnteredA() async {
                await withCheckedContinuation { (c: CheckedContinuation<Void, Never>) in
                    lock.lock()
                    if enteredA { lock.unlock(); c.resume() } else { onEnteredA = c; lock.unlock() }
                }
            }
            func waitReleaseA() async {
                await withCheckedContinuation { (c: CheckedContinuation<Void, Never>) in
                    lock.lock()
                    if releasedA { lock.unlock(); c.resume() } else { onReleaseA = c; lock.unlock() }
                }
            }
            func releaseA() {
                lock.lock(); releasedA = true; let c = onReleaseA; onReleaseA = nil; lock.unlock()
                c?.resume()
            }
        }

        // Case 3: prior entry 101 late conflict after current entry 102 loaded aligned.
        // Immediate tap/join/share check (hasConflict545) BEFORE next refresh must stay clear!
        let gate3 = OverlapGate()
        let boardAConflict = makeBoard(entryId: 101, points: 999, steps: [30, 30, 40])
        let boardBAligned = makeBoard(entryId: 102, points: 100, steps: [30, 30, 40])
        let store3 = makeStore()
        let vm3 = DailyGamePublicBoardViewModel12619(
            loader: { _, _, _, entryId in
                if entryId == 101 {
                    gate3.markEnteredA()
                    await gate3.waitReleaseA()
                    return boardAConflict
                }
                return boardBAligned
            },
            snapshotStore: store3
        )
        vm3.setActiveGroupCode545(groupCode, day: dayPT, entryId: 101)
        let taskA3 = Task { await vm3.load(day: dayPT, page: 1, entryId: 101, groupCode: groupCode) }
        await gate3.waitEnteredA()
        vm3.setActiveGroupCode545(groupCode, day: dayPT, entryId: 102)
        await vm3.load(day: dayPT, page: 1, entryId: 102, groupCode: groupCode)
        gate3.releaseA()
        await taskA3.value
        XCTAssertFalse(vm3.hasConflict545(day: dayPT, groupCode: groupCode), "Case 3: late conflict for superseded entry 101 must not block current entry 102 join/share before next refresh")
        XCTAssertFalse(vm3.lastLoadDetectedConflict545)
        XCTAssertNil(vm3.refreshError)
        if case .loaded(let loaded3) = vm3.state {
            XCTAssertEqual(loaded3.me?.entryId, 102)
        } else {
            XCTFail("Case 3 must keep current aligned entry 102 loaded")
        }

        // Case 5: current entry 102 already conflicted -> delayed aligned A (101) must NOT clear conflict.
        let gate5 = OverlapGate()
        let boardAAligned = makeBoard(entryId: 101, points: 100, steps: [30, 30, 40])
        let boardBConflict = makeBoard(entryId: 102, points: 777, steps: [30, 30, 40])
        let store5 = makeStore()
        let vm5 = DailyGamePublicBoardViewModel12619(
            loader: { _, _, _, entryId in
                if entryId == 101 {
                    gate5.markEnteredA()
                    await gate5.waitReleaseA()
                    return boardAAligned
                }
                return boardBConflict
            },
            snapshotStore: store5
        )
        vm5.setActiveGroupCode545(groupCode, day: dayPT, entryId: 101)
        let taskA5 = Task { await vm5.load(day: dayPT, page: 1, entryId: 101, groupCode: groupCode) }
        await gate5.waitEnteredA()
        vm5.setActiveGroupCode545(groupCode, day: dayPT, entryId: 102)
        await vm5.load(day: dayPT, page: 1, entryId: 102, groupCode: groupCode)
        gate5.releaseA()
        await taskA5.value
        XCTAssertTrue(vm5.hasConflict545(day: dayPT, groupCode: groupCode), "Case 5: delayed aligned prior entry 101 must never clear real conflict on current entry 102")
        XCTAssertTrue(vm5.lastLoadDetectedConflict545)
        XCTAssertEqual(vm5.refreshError, DailyGameGroupBoardViewModel12619.dailyPackChangedMessage)
    }

    func testTwoGroupDelayedConflictRetainsGroupAWhileKeepingGroupBClear545() async {
        let dayPT = "2026-12-21"
        let groupA = "group545a"
        let groupB = "group545b"
        func makeEntry(id: Int, name: String, points: Int, steps: [Int]) -> DailyGamePublicBoardEntry12619 {
            DailyGamePublicBoardEntry12619(
                entryId: id, rank: 1, nickname: name, points: points,
                stepPoints: steps, stepLabels: ["Easy", "Med", "Hard"], totalTimeSeconds: 30
            )
        }
        final class TwoGroupGate: @unchecked Sendable {
            private let lock = NSLock()
            private var enteredA = false
            private var releasedA = false
            private var onEnteredA: CheckedContinuation<Void, Never>?
            private var onReleaseA: CheckedContinuation<Void, Never>?
            func markEnteredA() {
                lock.lock(); enteredA = true; let c = onEnteredA; onEnteredA = nil; lock.unlock()
                c?.resume()
            }
            func waitEnteredA() async {
                await withCheckedContinuation { (c: CheckedContinuation<Void, Never>) in
                    lock.lock()
                    if enteredA { lock.unlock(); c.resume() } else { onEnteredA = c; lock.unlock() }
                }
            }
            func waitReleaseA() async {
                await withCheckedContinuation { (c: CheckedContinuation<Void, Never>) in
                    lock.lock()
                    if releasedA { lock.unlock(); c.resume() } else { onReleaseA = c; lock.unlock() }
                }
            }
            func releaseA() {
                lock.lock(); releasedA = true; let c = onReleaseA; onReleaseA = nil; lock.unlock()
                c?.resume()
            }
        }
        final class FailSwitch: @unchecked Sendable {
            private let lock = NSLock()
            private var mode: Int = 0
            func set(_ m: Int) { lock.lock(); mode = m; lock.unlock() }
            func get() -> Int { lock.lock(); defer { lock.unlock() }; return mode }
        }

        // Check both drift kinds (total + equal-total breakdown) and returning to A with failed or missing-self refresh.
        for driftSteps in [false, true] {
            for returnMode in ["failed", "missing_self"] {
                let store = makeIsolatedStore()
                store.saveConfirmedSelfSnapshot(
                    DailyGameGroupBoardViewModel12619.ConfirmedSelfBoardSnapshot545(
                        groupCode: groupA, day: dayPT, packVersion: "pv-1",
                        entryId: 101, nickname: "SoraA", points: 100, stepPoints: [30, 30, 40]
                    )
                )
                store.saveConfirmedSelfSnapshot(
                    DailyGameGroupBoardViewModel12619.ConfirmedSelfBoardSnapshot545(
                        groupCode: groupB, day: dayPT, packVersion: "pv-1",
                        entryId: 202, nickname: "SoraB", points: 120, stepPoints: [40, 40, 40]
                    )
                )
                let gate = TwoGroupGate()
                let ret = FailSwitch()
                let peer = makeEntry(id: 909, name: "Mina", points: 80, steps: [20, 30, 30])
                let driftedA = driftSteps
                    ? makeEntry(id: 101, name: "SoraA", points: 100, steps: [20, 40, 40])
                    : makeEntry(id: 101, name: "SoraA", points: 999, steps: [30, 30, 40])
                let alignedB = makeEntry(id: 202, name: "SoraB", points: 120, steps: [40, 40, 40])
                let vm = DailyGamePublicBoardViewModel12619(
                    loader: { _, _, _, entryId in
                        if entryId == 101 {
                            if ret.get() == 0 {
                                gate.markEnteredA()
                                await gate.waitReleaseA()
                                // Off-page self row (in `me`, not `entries`)
                                return DailyGamePublicBoardResponse12619(
                                    day: dayPT, editionCode: dayPT, totalCount: 2, page: 1, totalPages: 1,
                                    entries: [peer], me: driftedA
                                )
                            } else if returnMode == "failed" {
                                throw URLError(.notConnectedToInternet)
                            } else {
                                return DailyGamePublicBoardResponse12619(
                                    day: dayPT, editionCode: dayPT, totalCount: 1, page: 1, totalPages: 1,
                                    entries: [peer], me: nil
                                )
                            }
                        }
                        return DailyGamePublicBoardResponse12619(
                            day: dayPT, editionCode: dayPT, totalCount: 2, page: 1, totalPages: 1,
                            entries: [peer, alignedB], me: alignedB
                        )
                    },
                    snapshotStore: store
                )
                vm.setActiveGroupCode545(groupA, day: dayPT, entryId: 101)
                let taskA = Task { await vm.load(day: dayPT, page: 1, entryId: 101, groupCode: groupA) }
                await gate.waitEnteredA()
                vm.setActiveGroupCode545(groupB, day: dayPT, entryId: 202)
                await vm.load(day: dayPT, page: 1, entryId: 202, groupCode: groupB)
                gate.releaseA()
                await taskA.value

                XCTAssertFalse(vm.hasConflict545(day: dayPT, groupCode: groupB), "driftSteps=\(driftSteps) ret=\(returnMode): group B must stay clear")
                XCTAssertFalse(vm.lastLoadDetectedConflict545, "driftSteps=\(driftSteps) ret=\(returnMode): active group B must not show conflict flag")
                XCTAssertNil(vm.refreshError)
                XCTAssertTrue(vm.hasConflict545(day: dayPT, groupCode: groupA), "driftSteps=\(driftSteps) ret=\(returnMode): group A must retain its own delayed conflict")

                ret.set(1)
                vm.setActiveGroupCode545(groupA, day: dayPT, entryId: 101)
                await vm.load(day: dayPT, page: 1, entryId: 101, groupCode: groupA)
                XCTAssertTrue(vm.hasConflict545(day: dayPT, groupCode: groupA), "driftSteps=\(driftSteps) ret=\(returnMode): returning to A without aligned self row must retain A's conflict")
                XCTAssertFalse(vm.hasConflict545(day: dayPT, groupCode: groupB), "driftSteps=\(driftSteps) ret=\(returnMode): group B must remain clear after returning to A")
            }
        }
    }

    func testCachedReturnToGroupBAfterFailedGroupARefreshStaysClear545() async {
        final class Counter: @unchecked Sendable {
            private let lock = NSLock()
            private var value = 0
            func inc() { lock.lock(); value += 1; lock.unlock() }
            func get() -> Int { lock.lock(); defer { lock.unlock() }; return value }
        }
        final class Flag: @unchecked Sendable {
            private let lock = NSLock()
            private var value = false
            func set(_ v: Bool) { lock.lock(); value = v; lock.unlock() }
            func get() -> Bool { lock.lock(); defer { lock.unlock() }; return value }
        }
        final class Gate: @unchecked Sendable {
            private let lock = NSLock()
            private var entered = false
            private var released = false
            private var enterCont: CheckedContinuation<Void, Never>?
            private var releaseCont: CheckedContinuation<Void, Never>?
            func markEntered() {
                lock.lock()
                entered = true
                let c = enterCont
                enterCont = nil
                lock.unlock()
                c?.resume()
            }
            func waitEntered() async {
                await withCheckedContinuation { cont in
                    lock.lock()
                    if entered { lock.unlock(); cont.resume() }
                    else { enterCont = cont; lock.unlock() }
                }
            }
            func release() {
                lock.lock()
                released = true
                let c = releaseCont
                releaseCont = nil
                lock.unlock()
                c?.resume()
            }
            func waitRelease() async {
                await withCheckedContinuation { cont in
                    lock.lock()
                    if released { lock.unlock(); cont.resume() }
                    else { releaseCont = cont; lock.unlock() }
                }
            }
        }

        let dayPT = "2026-12-21"
        let groupA = "cache545a"
        let groupB = "cache545b"
        func makeEntry(id: Int, name: String, points: Int, steps: [Int]) -> DailyGamePublicBoardEntry12619 {
            DailyGamePublicBoardEntry12619(
                entryId: id, rank: 1, nickname: name, points: points,
                stepPoints: steps, stepLabels: ["Easy", "Med", "Hard"], totalTimeSeconds: 30
            )
        }
        let peer = makeEntry(id: 909, name: "Mina", points: 80, steps: [20, 30, 30])
        let driftedA = makeEntry(id: 101, name: "SoraA", points: 999, steps: [30, 30, 40])

        for order in ["A_first", "B_first"] {
            let store = makeIsolatedStore()
            store.saveConfirmedSelfSnapshot(
                DailyGameGroupBoardViewModel12619.ConfirmedSelfBoardSnapshot545(
                    groupCode: groupA, day: dayPT, packVersion: "pv-1",
                    entryId: 101, nickname: "SoraA", points: 100, stepPoints: [30, 30, 40]
                )
            )
            store.saveConfirmedSelfSnapshot(
                DailyGameGroupBoardViewModel12619.ConfirmedSelfBoardSnapshot545(
                    groupCode: groupB, day: dayPT, packVersion: "pv-1",
                    entryId: 202, nickname: "SoraB", points: 120, stepPoints: [40, 40, 40]
                )
            )
            let gate = Gate()
            let failA = Flag()
            let bReads = Counter()
            let vm = DailyGamePublicBoardViewModel12619(
                loader: { _, _, _, entryId in
                    if entryId == 101 {
                        if failA.get() {
                            throw URLError(.notConnectedToInternet)
                        }
                        if order == "B_first" {
                            gate.markEntered()
                            await gate.waitRelease()
                        }
                        return DailyGamePublicBoardResponse12619(
                            day: dayPT, editionCode: dayPT, totalCount: 2, page: 1, totalPages: 1,
                            entries: [peer], me: driftedA
                        )
                    }
                    bReads.inc()
                    // Successful B read with no self row or matching entry (clear and cached).
                    return DailyGamePublicBoardResponse12619(
                        day: dayPT, editionCode: dayPT, totalCount: 1, page: 1, totalPages: 1,
                        entries: [peer], me: nil
                    )
                },
                snapshotStore: store
            )

            if order == "A_first" {
                vm.setActiveGroupCode545(groupA, day: dayPT, entryId: 101)
                await vm.load(day: dayPT, page: 1, entryId: 101, groupCode: groupA)
                vm.setActiveGroupCode545(groupB, day: dayPT, entryId: 202)
                await vm.load(day: dayPT, page: 1, entryId: 202, groupCode: groupB)
            } else {
                vm.setActiveGroupCode545(groupA, day: dayPT, entryId: 101)
                let taskA = Task { await vm.load(day: dayPT, page: 1, entryId: 101, groupCode: groupA) }
                await gate.waitEntered()
                vm.setActiveGroupCode545(groupB, day: dayPT, entryId: 202)
                await vm.load(day: dayPT, page: 1, entryId: 202, groupCode: groupB)
                gate.release()
                await taskA.value
            }

            XCTAssertTrue(vm.hasConflict545(day: dayPT, groupCode: groupA), "\(order): A must hold conflict")
            XCTAssertFalse(vm.hasConflict545(day: dayPT, groupCode: groupB), "\(order): B must be clear before returning to A")

            // Return to A and fail A's refresh.
            failA.set(true)
            vm.setActiveGroupCode545(groupA, day: dayPT, entryId: 101)
            await vm.load(day: dayPT, page: 1, entryId: 101, groupCode: groupA)
            XCTAssertTrue(vm.hasConflict545(day: dayPT, groupCode: groupA), "\(order): failed A refresh must keep A's conflict")

            // Reactivate B and call loadIfNeeded (cache hit — zero new reads).
            let bReadsBeforeCacheHit = bReads.get()
            vm.setActiveGroupCode545(groupB, day: dayPT, entryId: 202)
            await vm.loadIfNeeded(day: dayPT, page: 1, entryId: 202, groupCode: groupB)
            XCTAssertEqual(bReads.get(), bReadsBeforeCacheHit, "\(order): loadIfNeeded must hit cache without a new B read")
            XCTAssertFalse(vm.lastLoadDetectedConflict545, "\(order): cached B must not inherit A's lastLoadDetectedConflict545")
            XCTAssertFalse(vm.hasConflict545(day: dayPT, groupCode: groupB), "\(order): cached B must stay clear after failed A refresh")
            XCTAssertNotEqual(vm.refreshError, DailyGameGroupBoardViewModel12619.dailyPackChangedMessage, "\(order): cached B must not show A's pack-changed warning")
            XCTAssertTrue(vm.hasConflict545(day: dayPT, groupCode: groupA), "\(order): A must retain its conflict")

            // Explicit B read keeps B clear and A conflicted.
            await vm.load(day: dayPT, page: 1, entryId: 202, groupCode: groupB)
            XCTAssertEqual(bReads.get(), bReadsBeforeCacheHit + 1, "\(order): explicit load must read B once")
            XCTAssertFalse(vm.hasConflict545(day: dayPT, groupCode: groupB), "\(order): explicit B read stays clear")
            XCTAssertTrue(vm.hasConflict545(day: dayPT, groupCode: groupA), "\(order): explicit B read preserves A's conflict")
        }
    }

    func testInFlightGroupAFinishingAfterCachedGroupBReturnNeverWarnsB545() async {
        final class Counter: @unchecked Sendable {
            private let lock = NSLock()
            private var value = 0
            func inc() { lock.lock(); value += 1; lock.unlock() }
            func get() -> Int { lock.lock(); defer { lock.unlock() }; return value }
        }
        final class Flag: @unchecked Sendable {
            private let lock = NSLock()
            private var value = false
            func set(_ v: Bool) { lock.lock(); value = v; lock.unlock() }
            func get() -> Bool { lock.lock(); defer { lock.unlock() }; return value }
        }
        final class Gate: @unchecked Sendable {
            private let lock = NSLock()
            private var enteredCount = 0
            private var released = false
            private var enterWaiters: [(target: Int, cont: CheckedContinuation<Void, Never>)] = []
            private var releaseConts: [CheckedContinuation<Void, Never>] = []
            func markEntered() {
                lock.lock()
                enteredCount += 1
                let count = enteredCount
                let ready = enterWaiters.filter { count >= $0.target }.map(\.cont)
                enterWaiters.removeAll { count >= $0.target }
                lock.unlock()
                ready.forEach { $0.resume() }
            }
            func waitEntered() async {
                await waitEnteredCount(1)
            }
            func waitEnteredCount(_ target: Int) async {
                await withCheckedContinuation { cont in
                    lock.lock()
                    if enteredCount >= target {
                        lock.unlock()
                        cont.resume()
                    } else {
                        enterWaiters.append((target: target, cont: cont))
                        lock.unlock()
                    }
                }
            }
            func release() {
                lock.lock(); released = true; let conts = releaseConts; releaseConts.removeAll(); lock.unlock()
                conts.forEach { $0.resume() }
            }
            func waitRelease() async {
                await withCheckedContinuation { cont in
                    lock.lock()
                    if released { lock.unlock(); cont.resume() }
                    else { releaseConts.append(cont); lock.unlock() }
                }
            }
        }

        let dayPT = "2026-12-21"
        let groupA = "infl545aa"
        let groupB = "infl545bb"
        func makeEntry(id: Int, name: String, points: Int, steps: [Int]) -> DailyGamePublicBoardEntry12619 {
            DailyGamePublicBoardEntry12619(
                entryId: id, rank: 1, nickname: name, points: points,
                stepPoints: steps, stepLabels: ["Easy", "Med", "Hard"], totalTimeSeconds: 30
            )
        }
        let peer = makeEntry(id: 909, name: "Mina", points: 80, steps: [20, 30, 30])
        let driftedA = makeEntry(id: 101, name: "SoraA", points: 999, steps: [30, 30, 40])

        for responseMode in ["drift", "missing_self"] {
            let store = makeIsolatedStore()
            store.saveConfirmedSelfSnapshot(
                DailyGameGroupBoardViewModel12619.ConfirmedSelfBoardSnapshot545(
                    groupCode: groupA, day: dayPT, packVersion: "pv-1",
                    entryId: 101, nickname: "SoraA", points: 100, stepPoints: [30, 30, 40]
                )
            )
            store.saveConfirmedSelfSnapshot(
                DailyGameGroupBoardViewModel12619.ConfirmedSelfBoardSnapshot545(
                    groupCode: groupB, day: dayPT, packVersion: "pv-1",
                    entryId: 202, nickname: "SoraB", points: 120, stepPoints: [40, 40, 40]
                )
            )
            let gateA2 = Gate()
            let holdA = Flag()
            let bReads = Counter()
            let vm = DailyGamePublicBoardViewModel12619(
                loader: { _, _, _, entryId in
                    if entryId == 101 {
                        if holdA.get() {
                            gateA2.markEntered()
                            await gateA2.waitRelease()
                            return DailyGamePublicBoardResponse12619(
                                day: dayPT, editionCode: dayPT, totalCount: 2, page: 1, totalPages: 1,
                                entries: [peer], me: responseMode == "drift" ? driftedA : nil
                            )
                        }
                        return DailyGamePublicBoardResponse12619(
                            day: dayPT, editionCode: dayPT, totalCount: 2, page: 1, totalPages: 1,
                            entries: [peer], me: driftedA
                        )
                    }
                    bReads.inc()
                    return DailyGamePublicBoardResponse12619(
                        day: dayPT, editionCode: dayPT, totalCount: 1, page: 1, totalPages: 1,
                        entries: [peer], me: nil
                    )
                },
                snapshotStore: store
            )

            // Seed A conflict and cached clear B.
            vm.setActiveGroupCode545(groupA, day: dayPT, entryId: 101)
            await vm.load(day: dayPT, page: 1, entryId: 101, groupCode: groupA)
            vm.setActiveGroupCode545(groupB, day: dayPT, entryId: 202)
            await vm.load(day: dayPT, page: 1, entryId: 202, groupCode: groupB)
            XCTAssertTrue(vm.hasConflict545(day: dayPT, groupCode: groupA))
            XCTAssertFalse(vm.hasConflict545(day: dayPT, groupCode: groupB))

            // Start A's second read and gate it in flight.
            holdA.set(true)
            vm.setActiveGroupCode545(groupA, day: dayPT, entryId: 101)
            let taskA2 = Task { await vm.load(day: dayPT, page: 1, entryId: 101, groupCode: groupA) }
            await gateA2.waitEntered()

            // Switch to cached B via loadIfNeeded (zero new reads) BEFORE releasing A.
            let bReadsBefore = bReads.get()
            vm.setActiveGroupCode545(groupB, day: dayPT, entryId: 202)
            await vm.loadIfNeeded(day: dayPT, page: 1, entryId: 202, groupCode: groupB)
            XCTAssertEqual(bReads.get(), bReadsBefore, "\(responseMode): loadIfNeeded must hit cache")

            // Now release in-flight A with drift or missing_self.
            gateA2.release()
            await taskA2.value

            // B must stay completely clear (including on a second cache hit), while A keeps its conflict.
            XCTAssertFalse(vm.hasConflict545(day: dayPT, groupCode: groupB), "\(responseMode): late A must never conflict cached B")
            XCTAssertFalse(vm.lastLoadDetectedConflict545, "\(responseMode): late A must not set lastLoadDetectedConflict545 on B")
            XCTAssertNil(vm.refreshError, "\(responseMode): late A must not put warning on B")
            XCTAssertFalse(vm.isRefreshing, "\(responseMode): cache hit must clear isRefreshing")
            XCTAssertTrue(vm.hasConflict545(day: dayPT, groupCode: groupA), "\(responseMode): A must keep its conflict key")

            // Second cache hit on B still shows zero warning.
            await vm.loadIfNeeded(day: dayPT, page: 1, entryId: 202, groupCode: groupB)
            XCTAssertEqual(bReads.get(), bReadsBefore, "\(responseMode): second loadIfNeeded must stay cached")
            XCTAssertFalse(vm.hasConflict545(day: dayPT, groupCode: groupB), "\(responseMode): second cache hit on B must stay clear")
            XCTAssertNil(vm.refreshError, "\(responseMode): second cache hit on B must stay warning-free")

            // Returning to A keeps A's warning.
            vm.setActiveGroupCode545(groupA, day: dayPT, entryId: 101)
            XCTAssertTrue(vm.hasConflict545(day: dayPT, groupCode: groupA), "\(responseMode): returning to A retains A's warning")
            XCTAssertTrue(vm.lastLoadDetectedConflict545, "\(responseMode): returning to A restores lastLoadDetectedConflict545")
        }
    }

    func testSameKeyLoadIfNeededDuringExplicitRefreshPreservesResultConflictAndError545() async {
        final class ModeBox: @unchecked Sendable {
            private let lock = NSLock()
            private var value = "aligned_initial"
            func set(_ v: String) { lock.lock(); value = v; lock.unlock() }
            func get() -> String { lock.lock(); defer { lock.unlock() }; return value }
        }
        final class Gate: @unchecked Sendable {
            private let lock = NSLock()
            private var enteredCount = 0
            private var released = false
            private var enterWaiters: [(target: Int, cont: CheckedContinuation<Void, Never>)] = []
            private var releaseConts: [CheckedContinuation<Void, Never>] = []
            func markEntered() {
                lock.lock()
                enteredCount += 1
                let count = enteredCount
                let ready = enterWaiters.filter { count >= $0.target }.map(\.cont)
                enterWaiters.removeAll { count >= $0.target }
                lock.unlock()
                ready.forEach { $0.resume() }
            }
            func waitEntered() async {
                await waitEnteredCount(1)
            }
            func waitEnteredCount(_ target: Int) async {
                await withCheckedContinuation { cont in
                    lock.lock()
                    if enteredCount >= target {
                        lock.unlock()
                        cont.resume()
                    } else {
                        enterWaiters.append((target: target, cont: cont))
                        lock.unlock()
                    }
                }
            }
            func release() {
                lock.lock(); released = true; let conts = releaseConts; releaseConts.removeAll(); lock.unlock()
                conts.forEach { $0.resume() }
            }
            func waitRelease() async {
                await withCheckedContinuation { cont in
                    lock.lock()
                    if released { lock.unlock(); cont.resume() }
                    else { releaseConts.append(cont); lock.unlock() }
                }
            }
        }

        let dayPT = "2026-12-21"
        let groupA = "samek545a"
        func makeEntry(id: Int, name: String, points: Int, steps: [Int]) -> DailyGamePublicBoardEntry12619 {
            DailyGamePublicBoardEntry12619(
                entryId: id, rank: 1, nickname: name, points: points,
                stepPoints: steps, stepLabels: ["Easy", "Med", "Hard"], totalTimeSeconds: 30
            )
        }
        let alignedSelf = makeEntry(id: 101, name: "Sora", points: 100, steps: [30, 30, 40])
        let peerInitial = makeEntry(id: 901, name: "Mina", points: 80, steps: [20, 30, 30])
        let peerUpdated = makeEntry(id: 902, name: "Ren", points: 85, steps: [25, 30, 30])
        let pointsDriftSelf = makeEntry(id: 101, name: "Sora", points: 999, steps: [30, 30, 40])
        let stepsDriftSelf = makeEntry(id: 101, name: "Sora", points: 100, steps: [20, 40, 40])

        for page in [1, 2] {
            for outcome in ["updated_peer_aligned_self", "points_drift", "steps_drift", "network_error"] {
                let store = makeIsolatedStore()
                store.saveConfirmedSelfSnapshot(
                    DailyGameGroupBoardViewModel12619.ConfirmedSelfBoardSnapshot545(
                        groupCode: groupA, day: dayPT, packVersion: "pv-1",
                        entryId: 101, nickname: "Sora", points: 100, stepPoints: [30, 30, 40]
                    )
                )
                let mode = ModeBox()
                let gate = Gate()
                let vm = DailyGamePublicBoardViewModel12619(
                    loader: { _, reqPage, _, _ in
                        let current = mode.get()
                        if current == "aligned_initial" {
                            return DailyGamePublicBoardResponse12619(
                                day: dayPT, editionCode: dayPT, totalCount: 2, page: reqPage, totalPages: 2,
                                entries: [peerInitial, alignedSelf], me: alignedSelf
                            )
                        }
                        gate.markEntered()
                        await gate.waitRelease()
                        switch current {
                        case "updated_peer_aligned_self":
                            return DailyGamePublicBoardResponse12619(
                                day: dayPT, editionCode: dayPT, totalCount: 2, page: reqPage, totalPages: 2,
                                entries: [peerUpdated, alignedSelf], me: alignedSelf
                            )
                        case "points_drift":
                            return DailyGamePublicBoardResponse12619(
                                day: dayPT, editionCode: dayPT, totalCount: 2, page: reqPage, totalPages: 2,
                                entries: [peerInitial, pointsDriftSelf], me: pointsDriftSelf
                            )
                        case "steps_drift":
                            return DailyGamePublicBoardResponse12619(
                                day: dayPT, editionCode: dayPT, totalCount: 2, page: reqPage, totalPages: 2,
                                entries: [peerInitial, stepsDriftSelf], me: stepsDriftSelf
                            )
                        default:
                            throw URLError(.notConnectedToInternet)
                        }
                    },
                    snapshotStore: store
                )

                vm.setActiveGroupCode545(groupA, day: dayPT, entryId: 101)
                await vm.load(day: dayPT, page: page, entryId: 101, groupCode: groupA)
                XCTAssertFalse(vm.isRefreshing)
                XCTAssertFalse(vm.hasConflict545(day: dayPT, groupCode: groupA))

                // Start explicit refresh and hold it in flight.
                mode.set(outcome)
                let refreshTask = Task {
                    await vm.load(day: dayPT, page: page, entryId: 101, groupCode: groupA)
                }
                await gate.waitEntered()
                XCTAssertTrue(vm.isRefreshing, "p\(page)/\(outcome): explicit refresh must set isRefreshing")

                // Intervening loadIfNeeded with the identical key must NOT cancel or hide the in-flight refresh.
                await vm.loadIfNeeded(day: dayPT, page: page, entryId: 101, groupCode: groupA)
                XCTAssertTrue(vm.isRefreshing, "p\(page)/\(outcome): same-key loadIfNeeded must keep spinner alive")

                gate.release()
                await refreshTask.value
                XCTAssertFalse(vm.isRefreshing, "p\(page)/\(outcome): spinner clears after refresh finishes")

                switch outcome {
                case "updated_peer_aligned_self":
                    XCTAssertNil(vm.refreshError, "p\(page)/\(outcome): no error expected")
                    XCTAssertFalse(vm.hasConflict545(day: dayPT, groupCode: groupA))
                    if case .loaded(let board) = vm.state {
                        XCTAssertTrue(board.entries.contains { $0.nickname == "Ren" }, "p\(page): updated peer must publish")
                    } else {
                        XCTFail("p\(page): expected loaded board")
                    }
                case "points_drift", "steps_drift":
                    XCTAssertTrue(vm.hasConflict545(day: dayPT, groupCode: groupA), "p\(page)/\(outcome): drift must latch conflict")
                    XCTAssertEqual(vm.refreshError, DailyGameGroupBoardViewModel12619.dailyPackChangedMessage, "p\(page)/\(outcome): visible warning must publish")
                default:
                    XCTAssertEqual(vm.refreshError, DailyGameCopy12619.publicBoardRefreshError, "p\(page)/\(outcome): visible network error must publish")
                    XCTAssertFalse(vm.hasConflict545(day: dayPT, groupCode: groupA), "p\(page)/\(outcome): network error must not fake conflict")
                }
            }
        }
    }

    func testSameGroupPaginationPreservedWhenOldPageLoadIfNeededHitsCache545() async {
        final class ModeBox: @unchecked Sendable {
            private let lock = NSLock()
            private var value = "aligned_initial"
            func set(_ v: String) { lock.lock(); value = v; lock.unlock() }
            func get() -> String { lock.lock(); defer { lock.unlock() }; return value }
        }
        final class Gate: @unchecked Sendable {
            private let lock = NSLock()
            private var enteredCount = 0
            private var released = false
            private var enterWaiters: [(target: Int, cont: CheckedContinuation<Void, Never>)] = []
            private var releaseConts: [CheckedContinuation<Void, Never>] = []
            func markEntered() {
                lock.lock()
                enteredCount += 1
                let count = enteredCount
                let ready = enterWaiters.filter { count >= $0.target }.map(\.cont)
                enterWaiters.removeAll { count >= $0.target }
                lock.unlock()
                ready.forEach { $0.resume() }
            }
            func waitEntered() async {
                await waitEnteredCount(1)
            }
            func waitEnteredCount(_ target: Int) async {
                await withCheckedContinuation { cont in
                    lock.lock()
                    if enteredCount >= target {
                        lock.unlock()
                        cont.resume()
                    } else {
                        enterWaiters.append((target: target, cont: cont))
                        lock.unlock()
                    }
                }
            }
            func release() {
                lock.lock(); released = true; let conts = releaseConts; releaseConts.removeAll(); lock.unlock()
                conts.forEach { $0.resume() }
            }
            func waitRelease() async {
                await withCheckedContinuation { cont in
                    lock.lock()
                    if released { lock.unlock(); cont.resume() }
                    else { releaseConts.append(cont); lock.unlock() }
                }
            }
        }

        let dayPT = "2026-12-21"
        let groupA = "pagin545a"
        func makeEntry(id: Int, name: String, points: Int, steps: [Int]) -> DailyGamePublicBoardEntry12619 {
            DailyGamePublicBoardEntry12619(
                entryId: id, rank: 1, nickname: name, points: points,
                stepPoints: steps, stepLabels: ["Easy", "Med", "Hard"], totalTimeSeconds: 30
            )
        }
        let alignedSelf = makeEntry(id: 101, name: "Sora", points: 100, steps: [30, 30, 40])
        let page1Peer = makeEntry(id: 901, name: "Mina", points: 80, steps: [20, 30, 30])
        let page2Peer = makeEntry(id: 902, name: "Ren", points: 75, steps: [20, 25, 30])
        let pointsDriftSelf = makeEntry(id: 101, name: "Sora", points: 999, steps: [30, 30, 40])
        let stepsDriftSelf = makeEntry(id: 101, name: "Sora", points: 100, steps: [20, 40, 40])

        let directions: [(name: String, startPage: Int, targetPage: Int)] = [
            ("Next", 1, 2),
            ("Previous", 2, 1),
        ]
        for dir in directions {
            for outcome in ["aligned_update", "points_drift", "steps_drift", "network_error"] {
                let label = "\(dir.name)/\(outcome)"
                let store = makeIsolatedStore()
                store.saveConfirmedSelfSnapshot(
                    DailyGameGroupBoardViewModel12619.ConfirmedSelfBoardSnapshot545(
                        groupCode: groupA, day: dayPT, packVersion: "pv-1",
                        entryId: 101, nickname: "Sora", points: 100, stepPoints: [30, 30, 40]
                    )
                )
                let mode = ModeBox()
                let gate = Gate()
                let vm = DailyGamePublicBoardViewModel12619(
                    loader: { _, reqPage, _, _ in
                        let current = mode.get()
                        let peer = reqPage == 1 ? page1Peer : page2Peer
                        if current == "aligned_initial" {
                            return DailyGamePublicBoardResponse12619(
                                day: dayPT, editionCode: dayPT, totalCount: 2, page: reqPage, totalPages: 2,
                                entries: [peer, alignedSelf], me: alignedSelf
                            )
                        }
                        gate.markEntered()
                        await gate.waitRelease()
                        switch current {
                        case "aligned_update":
                            return DailyGamePublicBoardResponse12619(
                                day: dayPT, editionCode: dayPT, totalCount: 2, page: reqPage, totalPages: 2,
                                entries: [peer, alignedSelf], me: alignedSelf
                            )
                        case "points_drift":
                            return DailyGamePublicBoardResponse12619(
                                day: dayPT, editionCode: dayPT, totalCount: 2, page: reqPage, totalPages: 2,
                                entries: [peer, pointsDriftSelf], me: pointsDriftSelf
                            )
                        case "steps_drift":
                            return DailyGamePublicBoardResponse12619(
                                day: dayPT, editionCode: dayPT, totalCount: 2, page: reqPage, totalPages: 2,
                                entries: [peer, stepsDriftSelf], me: stepsDriftSelf
                            )
                        default:
                            throw URLError(.notConnectedToInternet)
                        }
                    },
                    snapshotStore: store
                )

                vm.setActiveGroupCode545(groupA, day: dayPT, entryId: 101)
                await vm.load(day: dayPT, page: dir.startPage, entryId: 101, groupCode: groupA)
                XCTAssertEqual(vm.currentPage, dir.startPage, "\(label): initial page must load")
                XCTAssertFalse(vm.isRefreshing)

                // Start explicit Next/Previous page request and hold it in flight.
                mode.set(outcome)
                let pageTask = Task {
                    await vm.load(day: dayPT, page: dir.targetPage, entryId: 101, groupCode: groupA)
                }
                await gate.waitEntered()
                XCTAssertTrue(vm.isRefreshing, "\(label): explicit page load must set isRefreshing")

                // Stalled automatic callback calls loadIfNeeded for the old cached page in the same group/day/entryId.
                await vm.loadIfNeeded(day: dayPT, page: dir.startPage, entryId: 101, groupCode: groupA)
                XCTAssertTrue(vm.isRefreshing, "\(label): old-page loadIfNeeded cache hit must preserve explicit pagination")

                gate.release()
                await pageTask.value
                XCTAssertFalse(vm.isRefreshing, "\(label): spinner clears once page load completes")

                switch outcome {
                case "aligned_update":
                    XCTAssertNil(vm.refreshError, "\(label): no error expected")
                    XCTAssertFalse(vm.hasConflict545(day: dayPT, groupCode: groupA))
                    XCTAssertEqual(vm.currentPage, dir.targetPage, "\(label): explicit pagination must land on target page")
                    let expectedPeer = dir.targetPage == 1 ? "Mina" : "Ren"
                    if case .loaded(let board) = vm.state {
                        XCTAssertEqual(board.page, dir.targetPage, "\(label): loaded board page must match target")
                        XCTAssertTrue(board.entries.contains { $0.nickname == expectedPeer }, "\(label): expected peer \(expectedPeer) on target page")
                    } else {
                        XCTFail("\(label): expected loaded board")
                    }
                case "points_drift", "steps_drift":
                    XCTAssertTrue(vm.hasConflict545(day: dayPT, groupCode: groupA), "\(label): drift must latch conflict")
                    XCTAssertEqual(vm.refreshError, DailyGameGroupBoardViewModel12619.dailyPackChangedMessage, "\(label): drift warning must survive")
                default:
                    XCTAssertEqual(vm.refreshError, DailyGameCopy12619.publicBoardRefreshError, "\(label): network error must survive")
                    XCTAssertFalse(vm.hasConflict545(day: dayPT, groupCode: groupA), "\(label): network error must not fake conflict")
                }
            }
        }
    }

    func testStaleGroupAAutoCallbackAfterLinkToBNeverCancelsBPagination545() async throws {
        final class ModeBox: @unchecked Sendable {
            private let lock = NSLock()
            private var value = "aligned_initial"
            func set(_ v: String) { lock.lock(); value = v; lock.unlock() }
            func get() -> String { lock.lock(); defer { lock.unlock() }; return value }
        }
        final class Gate: @unchecked Sendable {
            private let lock = NSLock()
            private var enteredCount = 0
            private var released = false
            private var enterWaiters: [(target: Int, cont: CheckedContinuation<Void, Never>)] = []
            private var releaseConts: [CheckedContinuation<Void, Never>] = []
            func markEntered() {
                lock.lock()
                enteredCount += 1
                let count = enteredCount
                let ready = enterWaiters.filter { count >= $0.target }.map(\.cont)
                enterWaiters.removeAll { count >= $0.target }
                lock.unlock()
                ready.forEach { $0.resume() }
            }
            func waitEntered() async {
                await waitEnteredCount(1)
            }
            func waitEnteredCount(_ target: Int) async {
                await withCheckedContinuation { cont in
                    lock.lock()
                    if enteredCount >= target {
                        lock.unlock()
                        cont.resume()
                    } else {
                        enterWaiters.append((target: target, cont: cont))
                        lock.unlock()
                    }
                }
            }
            func release() {
                lock.lock(); released = true; let conts = releaseConts; releaseConts.removeAll(); lock.unlock()
                conts.forEach { $0.resume() }
            }
            func waitRelease() async {
                await withCheckedContinuation { cont in
                    lock.lock()
                    if released { lock.unlock(); cont.resume() }
                    else { releaseConts.append(cont); lock.unlock() }
                }
            }
        }
        final class CallLog: @unchecked Sendable {
            private let lock = NSLock()
            private var items: [String] = []
            func append(_ s: String) { lock.lock(); items.append(s); lock.unlock() }
            func all() -> [String] { lock.lock(); defer { lock.unlock() }; return items }
        }
        final class RouteHostState: ObservableObject {
            @Published var routeGroup: String?
            init(routeGroup: String?) { self.routeGroup = routeGroup }
        }
        struct WrapperView: View {
            @ObservedObject var hostState: RouteHostState
            let vm: DailyGameViewModel12619
            let grpVM: DailyGameGroupBoardViewModel12619
            let store: DailyGameGroupStore12619
            let pubVM: DailyGamePublicBoardViewModel12619
            let sync: DailyGameAccountSyncController15290
            let sender: DailyGameBoardAutoSenderCall211
            var body: some View {
                DailyGameView12619(
                    vm: vm,
                    isSignedIn: false,
                    accountUserId: nil,
                    playerName: nil,
                    groupCode: hostState.routeGroup,
                    groupBoardVM: grpVM,
                    groupStore: store,
                    publicBoardVM: pubVM,
                    accountSyncController: sync,
                    boardAutoSender: sender
                )
            }
        }

        let dayPT = "2026-12-21"
        let groupA = "stale545a"
        let groupB = "stale545b"
        let edition = makeEdition(day: dayPT, packVersion: "pv-1")
        func makePubEntry(id: Int, name: String, points: Int, steps: [Int]) -> DailyGamePublicBoardEntry12619 {
            DailyGamePublicBoardEntry12619(
                entryId: id, rank: 1, nickname: name, points: points,
                stepPoints: steps, stepLabels: ["Easy", "Med", "Hard"], totalTimeSeconds: 30
            )
        }
        let selfA = makePubEntry(id: 101, name: "SoraA", points: 100, steps: [30, 30, 40])
        let selfB = makePubEntry(id: 202, name: "SoraB", points: 100, steps: [30, 30, 40])
        let peer1 = makePubEntry(id: 901, name: "Mina", points: 80, steps: [20, 30, 30])
        let peer2 = makePubEntry(id: 902, name: "Ren", points: 75, steps: [20, 25, 30])
        let driftPointsB = makePubEntry(id: 202, name: "SoraB", points: 999, steps: [30, 30, 40])
        let driftStepsB = makePubEntry(id: 202, name: "SoraB", points: 100, steps: [20, 40, 40])

        let directions: [(name: String, startPage: Int, targetPage: Int)] = [
            ("Next", 1, 2),
            ("Previous", 2, 1),
        ]
        for hasAReceipt in [true, false] {
            for dir in directions {
                for outcome in ["aligned_update", "points_drift", "steps_drift", "network_error"] {
                    let label = "aReceipt=\(hasAReceipt)/\(dir.name)/\(outcome)"
                    let store = makeIsolatedStore()
                    store.saveKeptGroupCode(groupA)
                    if hasAReceipt {
                        store.recordSubmitted(groupCode: groupA, dayPT: dayPT, nickname: "SoraA", entryId: 101, entryKey: "k-a", packVersion: "pv-1")
                    }
                    store.recordSubmitted(groupCode: groupB, dayPT: dayPT, nickname: "SoraB", entryId: 202, entryKey: "k-b", packVersion: "pv-1")
                store.saveConfirmedSelfSnapshot(
                    DailyGameGroupBoardViewModel12619.ConfirmedSelfBoardSnapshot545(
                        groupCode: groupA, day: dayPT, packVersion: "pv-1",
                        entryId: 101, nickname: "SoraA", points: 100, stepPoints: [30, 30, 40]
                    )
                )
                store.saveConfirmedSelfSnapshot(
                    DailyGameGroupBoardViewModel12619.ConfirmedSelfBoardSnapshot545(
                        groupCode: groupB, day: dayPT, packVersion: "pv-1",
                        entryId: 202, nickname: "SoraB", points: 100, stepPoints: [30, 30, 40]
                    )
                )
                let vm = DailyGameViewModel12619(
                    loader: { edition },
                    tracker: makeIsolatedTracker(),
                    anonymousBackTomorrowRecorder: { _ in },
                    runClockLoop: false
                )
                await vm.load(restoreSavedCompletion: false, expectedDayPT: dayPT)
                vm.seedForTesting(edition, startAtIndex: 2, answers: [0, 1, 64], phase: .finished)
                XCTAssertEqual(vm.phase, .finished)

                let gateA = Gate()
                let gatePageB = Gate()
                let mode = ModeBox()
                let pubCalls = CallLog()
                let grpVM = DailyGameGroupBoardViewModel12619(
                    loader: { code, _ in
                        if code == groupA {
                            gateA.markEntered()
                            await gateA.waitRelease()
                        }
                        return self.makeBoardResponse(
                            groupCode: code,
                            nickname: code == groupA ? "SoraA" : "SoraB",
                            entryId: code == groupA ? 101 : 202,
                            packVersion: "pv-1"
                        )
                    },
                    snapshotStore: store
                )
                let pubVM = DailyGamePublicBoardViewModel12619(
                    loader: { _, reqPage, _, entryId in
                        pubCalls.append("p\(reqPage):id\(entryId ?? -1)")
                        let current = mode.get()
                        let peer = reqPage == 1 ? peer1 : peer2
                        if current == "aligned_initial" {
                            let me = entryId == 101 ? selfA : selfB
                            return DailyGamePublicBoardResponse12619(
                                day: dayPT, editionCode: dayPT, totalCount: 2, page: reqPage, totalPages: 2,
                                entries: [peer, me], me: me
                            )
                        }
                        if entryId == 202 {
                            gatePageB.markEntered()
                            await gatePageB.waitRelease()
                        }
                        switch current {
                        case "aligned_update":
                            return DailyGamePublicBoardResponse12619(
                                day: dayPT, editionCode: dayPT, totalCount: 2, page: reqPage, totalPages: 2,
                                entries: [peer, selfB], me: selfB
                            )
                        case "points_drift":
                            return DailyGamePublicBoardResponse12619(
                                day: dayPT, editionCode: dayPT, totalCount: 2, page: reqPage, totalPages: 2,
                                entries: [peer, driftPointsB], me: driftPointsB
                            )
                        case "steps_drift":
                            return DailyGamePublicBoardResponse12619(
                                day: dayPT, editionCode: dayPT, totalCount: 2, page: reqPage, totalPages: 2,
                                entries: [peer, driftStepsB], me: driftStepsB
                            )
                        default:
                            throw URLError(.notConnectedToInternet)
                        }
                    },
                    snapshotStore: store
                )
                let syncSuite = "Call545Stale.\(UUID().uuidString)"
                createdSuiteNames.append(syncSuite)
                let syncDefaults = UserDefaults(suiteName: syncSuite)!
                syncDefaults.removePersistentDomain(forName: syncSuite)
                let sync = DailyGameAccountSyncController15290(store: DailyGameAccountSyncStore15290(defaults: syncDefaults))
                let sender = DailyGameBoardAutoSenderCall211(
                    store: store,
                    tracker: makeIsolatedTracker(),
                    submitter: { code, submission in
                        self.makeBoardResponse(groupCode: code, nickname: submission.nickname, entryId: 101, packVersion: "pv-1")
                    },
                    codeGenerator: { groupA },
                    playerNumberGenerator: { 5451 }
                )
                let hostState = RouteHostState(routeGroup: nil)
                let host = hostForMeasurement(
                    WrapperView(
                        hostState: hostState, vm: vm, grpVM: grpVM, store: store,
                        pubVM: pubVM, sync: sync, sender: sender
                    ),
                    at: .large
                )
                let win = UIWindow(frame: CGRect(x: 0, y: 0, width: 390, height: 844))
                win.rootViewController = host
                win.isHidden = false
                win.makeKeyAndVisible()
                defer { win.isHidden = true; win.rootViewController = nil }

                await gateA.waitEnteredCount(1)

                // Incoming link switches mounted view A -> B while A's auto group load is held.
                hostState.routeGroup = groupB
                host.view.setNeedsLayout()
                host.view.layoutIfNeeded()
                await Task.yield()
                try? await Task.sleep(for: .milliseconds(80))

                await grpVM.load(groupCode: groupB, day: dayPT)
                pubVM.setActiveGroupCode545(groupB, day: dayPT, entryId: 202)
                await pubVM.load(day: dayPT, page: dir.startPage, entryId: 202, groupCode: groupB)
                let callsBeforePageB = pubCalls.all().count

                // Start explicit Next/Previous on B and hold it.
                mode.set(outcome)
                let pageTaskB = Task {
                    await pubVM.load(day: dayPT, page: dir.targetPage, entryId: 202, groupCode: groupB)
                }
                await gatePageB.waitEnteredCount(1)
                XCTAssertTrue(pubVM.isRefreshing, "\(label): B pagination must be refreshing")

                // Release stale A load; its autoSyncFinishedBoard callback must skip publicBoardVM.loadIfNeeded for A.
                gateA.release()
                try? await Task.sleep(for: .milliseconds(150))
                    let extraCalls = Array(pubCalls.all().dropFirst(callsBeforePageB))
                    XCTAssertEqual(
                        extraCalls,
                        ["p\(dir.targetPage):id202"],
                        "\(label): stale A callback must emit zero extra public-board reads (neither A nor duplicate B) after link switched to B: \(extraCalls)"
                    )
                    XCTAssertTrue(pubVM.isRefreshing, "\(label): stale A callback must NOT cancel B pagination spinner")

                    gatePageB.release()
                    await pageTaskB.value
                    XCTAssertFalse(pubVM.isRefreshing, "\(label): B spinner clears after completion")
                    switch outcome {
                    case "aligned_update":
                        XCTAssertNil(pubVM.refreshError, "\(label): no error expected")
                        XCTAssertEqual(pubVM.currentPage, dir.targetPage, "\(label): B must land on target page")
                    case "points_drift", "steps_drift":
                        XCTAssertTrue(pubVM.hasConflict545(day: dayPT, groupCode: groupB), "\(label): B drift conflict must survive")
                        XCTAssertEqual(pubVM.refreshError, DailyGameGroupBoardViewModel12619.dailyPackChangedMessage, "\(label): B drift warning must survive")
                    default:
                        XCTAssertEqual(pubVM.refreshError, DailyGameCopy12619.publicBoardRefreshError, "\(label): B network error must survive")
                    }
                }
            }
        }
    }

    func testPullToRefreshDuringPaginationPreservesExplicitPageAndWarning545() async {
        final class ModeBox: @unchecked Sendable {
            private let lock = NSLock()
            private var value = "aligned_initial"
            func set(_ v: String) { lock.lock(); value = v; lock.unlock() }
            func get() -> String { lock.lock(); defer { lock.unlock() }; return value }
        }
        final class Gate: @unchecked Sendable {
            private let lock = NSLock()
            private var enteredCount = 0
            private var released = false
            private var enterWaiters: [(target: Int, cont: CheckedContinuation<Void, Never>)] = []
            private var releaseConts: [CheckedContinuation<Void, Never>] = []
            func markEntered() {
                lock.lock()
                enteredCount += 1
                let count = enteredCount
                let ready = enterWaiters.filter { count >= $0.target }.map(\.cont)
                enterWaiters.removeAll { count >= $0.target }
                lock.unlock()
                ready.forEach { $0.resume() }
            }
            func waitEnteredCount(_ target: Int) async {
                await withCheckedContinuation { cont in
                    lock.lock()
                    if enteredCount >= target {
                        lock.unlock()
                        cont.resume()
                    } else {
                        enterWaiters.append((target: target, cont: cont))
                        lock.unlock()
                    }
                }
            }
            func release() {
                lock.lock(); released = true; let conts = releaseConts; releaseConts.removeAll(); lock.unlock()
                conts.forEach { $0.resume() }
            }
            func waitRelease() async {
                await withCheckedContinuation { cont in
                    lock.lock()
                    if released { lock.unlock(); cont.resume() }
                    else { releaseConts.append(cont); lock.unlock() }
                }
            }
        }
        final class CallLog: @unchecked Sendable {
            private let lock = NSLock()
            private var items: [String] = []
            func append(_ s: String) { lock.lock(); items.append(s); lock.unlock() }
            func all() -> [String] { lock.lock(); defer { lock.unlock() }; return items }
        }

        let dayPT = "2026-12-21"
        let groupCode = "pull545a"
        let edition = makeEdition(day: dayPT, packVersion: "pv-1")
        func makePubEntry(id: Int, name: String, points: Int, steps: [Int]) -> DailyGamePublicBoardEntry12619 {
            DailyGamePublicBoardEntry12619(
                entryId: id, rank: 1, nickname: name, points: points,
                stepPoints: steps, stepLabels: ["Easy", "Med", "Hard"], totalTimeSeconds: 30
            )
        }
        let alignedSelf = makePubEntry(id: 101, name: "Sora", points: 100, steps: [30, 30, 40])
        let peer1 = makePubEntry(id: 901, name: "Mina", points: 80, steps: [20, 30, 30])
        let peer2 = makePubEntry(id: 902, name: "Ren", points: 75, steps: [20, 25, 30])
        let driftPointsSelf = makePubEntry(id: 101, name: "Sora", points: 999, steps: [30, 30, 40])
        let driftStepsSelf = makePubEntry(id: 101, name: "Sora", points: 100, steps: [20, 40, 40])

        let directions: [(name: String, startPage: Int, targetPage: Int)] = [
            ("Next", 1, 2),
            ("Previous", 2, 1),
        ]
        for dir in directions {
            for outcome in ["aligned_update", "points_drift", "steps_drift", "network_error"] {
                let label = "\(dir.name)/\(outcome)"
                let store = makeIsolatedStore()
                store.saveKeptGroupCode(groupCode)
                store.recordSubmitted(groupCode: groupCode, dayPT: dayPT, nickname: "Sora", entryId: 101, entryKey: "k-pull", packVersion: "pv-1")
                store.saveConfirmedSelfSnapshot(
                    DailyGameGroupBoardViewModel12619.ConfirmedSelfBoardSnapshot545(
                        groupCode: groupCode, day: dayPT, packVersion: "pv-1",
                        entryId: 101, nickname: "Sora", points: 100, stepPoints: [30, 30, 40]
                    )
                )
                let vm = DailyGameViewModel12619(
                    loader: { edition },
                    tracker: makeIsolatedTracker(),
                    anonymousBackTomorrowRecorder: { _ in },
                    runClockLoop: false
                )
                await vm.load(restoreSavedCompletion: false, expectedDayPT: dayPT)
                vm.seedForTesting(edition, startAtIndex: 2, answers: [0, 1, 64], phase: .finished)

                let gatePullGroup = Gate()
                let gatePage = Gate()
                let holdGroup = ModeBox()
                holdGroup.set("no")
                let mode = ModeBox()
                let pubCalls = CallLog()

                let grpVM = DailyGameGroupBoardViewModel12619(
                    loader: { code, _ in
                        if holdGroup.get() == "yes" {
                            gatePullGroup.markEntered()
                            await gatePullGroup.waitRelease()
                        }
                        return self.makeBoardResponse(groupCode: code, nickname: "Sora", entryId: 101, packVersion: "pv-1")
                    },
                    snapshotStore: store
                )
                let pubVM = DailyGamePublicBoardViewModel12619(
                    loader: { _, reqPage, _, reqEntryId in
                        pubCalls.append("p\(reqPage):id\(reqEntryId ?? -1)")
                        let current = mode.get()
                        let peer = reqPage == 1 ? peer1 : peer2
                        if current == "aligned_initial" {
                            return DailyGamePublicBoardResponse12619(
                                day: dayPT, editionCode: dayPT, totalCount: 2, page: reqPage, totalPages: 2,
                                entries: [peer, alignedSelf], me: alignedSelf
                            )
                        }
                        gatePage.markEntered()
                        await gatePage.waitRelease()
                        switch current {
                        case "aligned_update":
                            return DailyGamePublicBoardResponse12619(
                                day: dayPT, editionCode: dayPT, totalCount: 2, page: reqPage, totalPages: 2,
                                entries: [peer, alignedSelf], me: alignedSelf
                            )
                        case "points_drift":
                            return DailyGamePublicBoardResponse12619(
                                day: dayPT, editionCode: dayPT, totalCount: 2, page: reqPage, totalPages: 2,
                                entries: [peer, driftPointsSelf], me: driftPointsSelf
                            )
                        case "steps_drift":
                            return DailyGamePublicBoardResponse12619(
                                day: dayPT, editionCode: dayPT, totalCount: 2, page: reqPage, totalPages: 2,
                                entries: [peer, driftStepsSelf], me: driftStepsSelf
                            )
                        default:
                            throw URLError(.notConnectedToInternet)
                        }
                    },
                    snapshotStore: store
                )
                let syncSuite = "Call545Pull.\(UUID().uuidString)"
                createdSuiteNames.append(syncSuite)
                let syncDefaults = UserDefaults(suiteName: syncSuite)!
                syncDefaults.removePersistentDomain(forName: syncSuite)
                let sync = DailyGameAccountSyncController15290(store: DailyGameAccountSyncStore15290(defaults: syncDefaults))
                let sender = DailyGameBoardAutoSenderCall211(
                    store: store,
                    tracker: makeIsolatedTracker(),
                    submitter: { code, submission in
                        self.makeBoardResponse(groupCode: code, nickname: submission.nickname, entryId: 101, packVersion: "pv-1")
                    },
                    codeGenerator: { groupCode },
                    playerNumberGenerator: { 5452 }
                )

                await grpVM.load(groupCode: groupCode, day: dayPT)
                pubVM.setActiveGroupCode545(groupCode, day: dayPT, entryId: 101)
                await pubVM.load(day: dayPT, page: dir.startPage, entryId: 101, groupCode: groupCode)
                XCTAssertEqual(pubVM.currentPage, dir.startPage, "\(label): initial page must load")

                let view = DailyGameView12619(
                    vm: vm,
                    isSignedIn: false,
                    accountUserId: nil,
                    playerName: nil,
                    groupCode: groupCode,
                    groupBoardVM: grpVM,
                    groupStore: store,
                    publicBoardVM: pubVM,
                    accountSyncController: sync,
                    boardAutoSender: sender
                )

                let callsBeforeRace = pubCalls.all().count
                holdGroup.set("yes")
                let pullTask = Task { @MainActor in
                    await view.performFinishedPullRefresh545()
                }
                await gatePullGroup.waitEnteredCount(1)

                mode.set(outcome)
                let pageTask = Task { @MainActor in
                    await pubVM.load(day: dayPT, page: dir.targetPage, entryId: 101, groupCode: groupCode)
                }
                await gatePage.waitEnteredCount(1)
                XCTAssertTrue(pubVM.isRefreshing, "\(label): pagination must be refreshing")

                // Pull finishes its group GET while pagination is still in flight; it must skip publicBoardVM.load for the old page.
                gatePullGroup.release()
                await pullTask.value

                let callsAfterPullFinished = Array(pubCalls.all().dropFirst(callsBeforeRace))
                XCTAssertEqual(
                    callsAfterPullFinished,
                    ["p\(dir.targetPage):id101"],
                    "\(label): pull continuation must emit zero extra public-board reads during pagination: \(callsAfterPullFinished)"
                )
                XCTAssertTrue(pubVM.isRefreshing, "\(label): pull continuation must preserve active pagination spinner")

                gatePage.release()
                await pageTask.value
                XCTAssertFalse(pubVM.isRefreshing, "\(label): spinner clears when pagination finishes")

                switch outcome {
                case "aligned_update":
                    XCTAssertNil(pubVM.refreshError, "\(label): no error expected")
                    XCTAssertFalse(pubVM.hasConflict545(day: dayPT, groupCode: groupCode))
                    XCTAssertEqual(pubVM.currentPage, dir.targetPage, "\(label): target page must survive")
                    let expectedPeer = dir.targetPage == 1 ? "Mina" : "Ren"
                    if case .loaded(let board) = pubVM.state {
                        XCTAssertEqual(board.page, dir.targetPage, "\(label): loaded board page must match target")
                        XCTAssertTrue(board.entries.contains { $0.nickname == expectedPeer }, "\(label): expected peer \(expectedPeer)")
                    } else {
                        XCTFail("\(label): expected loaded board")
                    }
                case "points_drift", "steps_drift":
                    XCTAssertTrue(pubVM.hasConflict545(day: dayPT, groupCode: groupCode), "\(label): drift conflict must survive")
                    XCTAssertEqual(pubVM.refreshError, DailyGameGroupBoardViewModel12619.dailyPackChangedMessage, "\(label): drift warning must survive")
                default:
                    XCTAssertEqual(pubVM.refreshError, DailyGameCopy12619.publicBoardRefreshError, "\(label): network error must survive")
                    XCTAssertFalse(pubVM.hasConflict545(day: dayPT, groupCode: groupCode), "\(label): network error must not fake conflict")
                }

                // Control: a plain pull-to-refresh with no concurrent pagination still refreshes the public board.
                holdGroup.set("no")
                mode.set("aligned_initial")
                let callsBeforePlainPull = pubCalls.all().count
                await view.performFinishedPullRefresh545()
                let plainPullCalls = Array(pubCalls.all().dropFirst(callsBeforePlainPull))
                XCTAssertEqual(plainPullCalls.count, 1, "\(label): plain pull-to-refresh must still issue one public-board read")
            }
        }
    }

    func testLateAutoJoinPostAfterIncomingLinkBNeverLoadsOldGroupA545() async {
        final class Gate: @unchecked Sendable {
            private let lock = NSLock()
            private var enteredCount = 0
            private var released = false
            private var enterWaiters: [(target: Int, cont: CheckedContinuation<Void, Never>)] = []
            private var releaseConts: [CheckedContinuation<Void, Never>] = []
            func markEntered() {
                lock.lock()
                enteredCount += 1
                let count = enteredCount
                let ready = enterWaiters.filter { count >= $0.target }.map(\.cont)
                enterWaiters.removeAll { count >= $0.target }
                lock.unlock()
                ready.forEach { $0.resume() }
            }
            func waitEnteredCount(_ target: Int) async {
                await withCheckedContinuation { cont in
                    lock.lock()
                    if enteredCount >= target {
                        lock.unlock()
                        cont.resume()
                    } else {
                        enterWaiters.append((target: target, cont: cont))
                        lock.unlock()
                    }
                }
            }
            func release() {
                lock.lock(); released = true; let conts = releaseConts; releaseConts.removeAll(); lock.unlock()
                conts.forEach { $0.resume() }
            }
            func waitRelease() async {
                await withCheckedContinuation { cont in
                    lock.lock()
                    if released { lock.unlock(); cont.resume() }
                    else { releaseConts.append(cont); lock.unlock() }
                }
            }
        }
        final class CallLog: @unchecked Sendable {
            private let lock = NSLock()
            private var items: [String] = []
            func append(_ s: String) { lock.lock(); items.append(s); lock.unlock() }
            func all() -> [String] { lock.lock(); defer { lock.unlock() }; return items }
        }
        final class RouteHostState: ObservableObject {
            @Published var routeGroup: String?
            init(routeGroup: String?) { self.routeGroup = routeGroup }
        }
        struct WrapperView: View {
            @ObservedObject var hostState: RouteHostState
            let vm: DailyGameViewModel12619
            let grpVM: DailyGameGroupBoardViewModel12619
            let store: DailyGameGroupStore12619
            let pubVM: DailyGamePublicBoardViewModel12619
            let sync: DailyGameAccountSyncController15290
            let sender: DailyGameBoardAutoSenderCall211
            var body: some View {
                DailyGameView12619(
                    vm: vm,
                    isSignedIn: false,
                    accountUserId: nil,
                    playerName: nil,
                    groupCode: hostState.routeGroup,
                    groupBoardVM: grpVM,
                    groupStore: store,
                    publicBoardVM: pubVM,
                    accountSyncController: sync,
                    boardAutoSender: sender
                )
            }
        }

        let dayPT = "2026-12-21"
        let groupA = "latejoin545a"
        let groupB = "latejoin545b"
        let edition = makeEdition(day: dayPT, packVersion: "pv-1")
        let store = makeIsolatedStore()
        // Fresh link A: no prior receipt or restore for A.
        let vm = DailyGameViewModel12619(
            loader: { edition },
            tracker: makeIsolatedTracker(),
            anonymousBackTomorrowRecorder: { _ in },
            runClockLoop: false
        )
        await vm.load(restoreSavedCompletion: false, expectedDayPT: dayPT)
        vm.seedForTesting(edition, startAtIndex: 2, answers: [0, 1, 64], phase: .finished)
        XCTAssertEqual(vm.phase, .finished)

        let gatePostA = Gate()
        let groupGetLog = CallLog()
        let pubGetLog = CallLog()
        let boardA = DailyGameGroupBoardResponse12619(
            day: dayPT, editionCode: dayPT, groupCode: groupA,
            entries: [
                DailyGameGroupBoardEntry12619(
                    entryId: 101, nickname: "SoraA", points: 100,
                    stepPoints: [30, 30, 40], stepLabels: ["Easy", "Med", "Hard"], totalTimeSeconds: 30
                ),
                DailyGameGroupBoardEntry12619(
                    entryId: 102, nickname: "PeerA", points: 90,
                    stepPoints: [30, 30, 30], stepLabels: ["Easy", "Med", "Hard"], totalTimeSeconds: 35
                ),
            ],
            entryId: 101, entryKey: "k-a", packVersion: "pv-1"
        )
        let boardB = DailyGameGroupBoardResponse12619(
            day: dayPT, editionCode: dayPT, groupCode: groupB,
            entries: [
                DailyGameGroupBoardEntry12619(
                    entryId: 202, nickname: "SoraB", points: 100,
                    stepPoints: [30, 30, 40], stepLabels: ["Easy", "Med", "Hard"], totalTimeSeconds: 28
                ),
                DailyGameGroupBoardEntry12619(
                    entryId: 203, nickname: "PeerB", points: 85,
                    stepPoints: [25, 30, 30], stepLabels: ["Easy", "Med", "Hard"], totalTimeSeconds: 34
                ),
            ],
            entryId: 202, entryKey: "k-b", packVersion: "pv-1"
        )
        let grpVM = DailyGameGroupBoardViewModel12619(
            loader: { code, _ in
                groupGetLog.append(code)
                return code == groupA ? boardA : boardB
            },
            snapshotStore: store
        )
        let pubVM = DailyGamePublicBoardViewModel12619(
            loader: { _, reqPage, _, reqEntryId in
                pubGetLog.append("p\(reqPage):id\(reqEntryId ?? -1)")
                let me = DailyGamePublicBoardEntry12619(
                    entryId: reqEntryId ?? 202, rank: 1, nickname: reqEntryId == 101 ? "SoraA" : "SoraB",
                    points: 100, stepPoints: [30, 30, 40], stepLabels: ["Easy", "Med", "Hard"], totalTimeSeconds: 30
                )
                return DailyGamePublicBoardResponse12619(
                    day: dayPT, editionCode: dayPT, totalCount: 1, page: reqPage, totalPages: 1,
                    entries: [me], me: me
                )
            },
            snapshotStore: store
        )
        let syncSuite = "Call545LateJoin.\(UUID().uuidString)"
        createdSuiteNames.append(syncSuite)
        let syncDefaults = UserDefaults(suiteName: syncSuite)!
        syncDefaults.removePersistentDomain(forName: syncSuite)
        let sync = DailyGameAccountSyncController15290(store: DailyGameAccountSyncStore15290(defaults: syncDefaults))
        let sender = DailyGameBoardAutoSenderCall211(
            store: store,
            tracker: makeIsolatedTracker(),
            submitter: { code, _ in
                if code == groupA {
                    gatePostA.markEntered()
                    await gatePostA.waitRelease()
                    return boardA
                }
                return boardB
            },
            codeGenerator: { groupA },
            playerNumberGenerator: { 5453 }
        )
        let hostState = RouteHostState(routeGroup: groupA)
        let host = hostForMeasurement(
            WrapperView(
                hostState: hostState, vm: vm, grpVM: grpVM, store: store,
                pubVM: pubVM, sync: sync, sender: sender
            ),
            at: .large
        )
        let win = UIWindow(frame: CGRect(x: 0, y: 0, width: 390, height: 844))
        win.rootViewController = host
        win.isHidden = false
        win.makeKeyAndVisible()
        defer { win.isHidden = true; win.rootViewController = nil }

        // Wait until the auto-join POST for group A is in flight.
        await gatePostA.waitEnteredCount(1)

        // Incoming link switches mounted view A -> B while A's auto-join POST is held.
        hostState.routeGroup = groupB
        host.view.setNeedsLayout()
        host.view.layoutIfNeeded()
        await Task.yield()
        try? await Task.sleep(for: .milliseconds(80))

        await grpVM.load(groupCode: groupB, day: dayPT)
        let groupGetsBeforeRelease = groupGetLog.all()
        let pubGetsBeforeRelease = pubGetLog.all()

        // Release A's late auto-join POST returning .sent(groupA).
        gatePostA.release()
        try? await Task.sleep(for: .milliseconds(150))

        let groupGetsAfterRelease = Array(groupGetLog.all().dropFirst(groupGetsBeforeRelease.count))
        let pubGetsAfterRelease = Array(pubGetLog.all().dropFirst(pubGetsBeforeRelease.count))
        XCTAssertFalse(
            groupGetsAfterRelease.contains(groupA),
            "Late auto-join POST for A must NEVER trigger a GET for A after link switched to B: \(groupGetsAfterRelease)"
        )
        XCTAssertFalse(
            pubGetsAfterRelease.contains { $0.hasSuffix(":id101") },
            "Late auto-join POST for A must NEVER trigger a public-board read for A's entry id 101: \(pubGetsAfterRelease)"
        )
        if case .loaded(let loaded) = grpVM.state {
            XCTAssertEqual(loaded.groupCode, groupB, "groupBoardVM must remain on group B")
            XCTAssertTrue(loaded.entries.contains { $0.nickname == "PeerB" }, "group B peers must remain loaded")
            XCTAssertFalse(loaded.entries.contains { $0.nickname == "PeerA" }, "group A peers must never bleed into group B")
        } else {
            XCTFail("Expected groupBoardVM to remain loaded with group B, got \(grpVM.state)")
        }
        XCTAssertEqual(store.keptGroupCode, groupB, "keptGroupCode must remain group B (not overwritten back to group A)")
    }
}

private nonisolated final class Call545AccountOrigin: URLProtocol, @unchecked Sendable {
    nonisolated(unsafe) static var handler: ((URLRequest) -> (Int, Data))?
    override class func canInit(with request: URLRequest) -> Bool { true }
    override class func canonicalRequest(for request: URLRequest) -> URLRequest { request }
    override func startLoading() {
        let (status, body) = Self.handler?(request) ?? (404, Data())
        let response = HTTPURLResponse(
            url: request.url!,
            statusCode: status,
            httpVersion: nil,
            headerFields: ["Content-Type": "application/json"]
        )!
        client?.urlProtocol(self, didReceive: response, cacheStoragePolicy: .notAllowed)
        client?.urlProtocol(self, didLoad: body)
        client?.urlProtocolDidFinishLoading(self)
    }
    override func stopLoading() {}
}
