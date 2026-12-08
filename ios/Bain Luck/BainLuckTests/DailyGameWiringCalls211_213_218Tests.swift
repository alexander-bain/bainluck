import Foundation
import SwiftUI
#if canImport(UIKit)
import UIKit
#endif
import XCTest
@testable import Bain_Luck

@MainActor
final class DailyGameWiringCalls211_213_218Tests: XCTestCase {
    private var createdSuiteNames: [String] = []

    override func tearDown() {
        for suite in createdSuiteNames {
            UserDefaults(suiteName: suite)?.removePersistentDomain(forName: suite)
        }
        createdSuiteNames.removeAll()
        super.tearDown()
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

    private func makeIsolatedStore() -> DailyGameGroupStore12619 {
        let suite = "WireCall211Group.\(UUID().uuidString)"
        createdSuiteNames.append(suite)
        let defaults = UserDefaults(suiteName: suite)!
        defaults.removePersistentDomain(forName: suite)
        return DailyGameGroupStore12619(defaults: defaults)
    }

    private func makeIsolatedTracker() -> DailyGameReturnPing12619 {
        let suite = "WireCall211Tracker.\(UUID().uuidString)"
        createdSuiteNames.append(suite)
        let defaults = UserDefaults(suiteName: suite)!
        defaults.removePersistentDomain(forName: suite)
        return DailyGameReturnPing12619(defaults: defaults, deliveryAllowed: { false })
    }

    private final class CounterBox: @unchecked Sendable {
        var packLoads = 0
        var submits = 0
    }

    func testAppOpenCatchUpMakesZeroCallsWithoutSavedGameAndSubmitsOnceWhenSaved() async throws {
        let edition = try loadServerBuiltEdition()
        let dayPT = edition.day ?? edition.pack.id
        let store = makeIsolatedStore()
        let tracker = makeIsolatedTracker()
        let counts = CounterBox()

        let sender = DailyGameBoardAutoSenderCall211(
            store: store,
            tracker: tracker,
            submitter: { groupCode, submission in
                counts.submits += 1
                return DailyGameGroupBoardResponse12619(
                    day: submission.day ?? dayPT,
                    editionCode: edition.pack.code,
                    groupCode: groupCode,
                    entries: [
                        DailyGameGroupBoardEntry12619(
                            entryId: 912,
                            nickname: submission.nickname,
                            answers: submission.answers,
                            stepTimes: submission.stepTimes,
                            points: 210,
                            totalTimeSeconds: 38
                        )
                    ]
                )
            },
            codeGenerator: { "wire211code" },
            playerNumberGenerator: { 5150 }
        )

        let packLoader: DailyGameAppOpenCatchUpCall211.PackLoader = { _ in
            counts.packLoads += 1
            return edition
        }

        let noGame = await DailyGameAppOpenCatchUpCall211.runIfNeeded(
            dayPT: dayPT,
            store: store,
            tracker: tracker,
            sender: sender,
            packLoader: packLoader
        )
        XCTAssertEqual(noGame, .skippedNoSavedGame)
        XCTAssertEqual(counts.packLoads, 0)
        XCTAssertEqual(counts.submits, 0)

        let savedAnswers = DailyGameScoring12619.submissionAnswers(
            pack: edition.pack,
            answers: Array(repeating: 0, count: edition.pack.cards.count)
        )
        tracker.saveLocalCompletion(
            DailyGameReturnPing12619.CompletionSnapshot(
                dayPT: dayPT,
                answers: savedAnswers.map { Optional($0) },
                timedOutIndices: [],
                stepTimes: [8, 12, 10]
            )
        )

        let firstOpen = await DailyGameAppOpenCatchUpCall211.runIfNeeded(
            dayPT: dayPT,
            store: store,
            tracker: tracker,
            sender: sender,
            packLoader: packLoader
        )
        XCTAssertEqual(firstOpen, .sent(groupCode: "wire211code", nickname: "Player 5150", entryId: 912))
        XCTAssertEqual(counts.packLoads, 1)
        XCTAssertEqual(counts.submits, 1)

        let secondOpen = await DailyGameAppOpenCatchUpCall211.runIfNeeded(
            dayPT: dayPT,
            store: store,
            tracker: tracker,
            sender: sender,
            packLoader: packLoader
        )
        XCTAssertEqual(secondOpen, .alreadySent(groupCode: "wire211code", nickname: "Player 5150"))
        XCTAssertEqual(counts.packLoads, 1)
        XCTAssertEqual(counts.submits, 1)
    }

    func testStepCompleteAndFinishedViewsRenderCleanlyWithGraphsAt390Width() throws {
        let edition = try loadServerBuiltEdition()
        let dayPT = edition.day ?? edition.pack.id
        let store = makeIsolatedStore()
        store.saveBoardName("Taylor")
        store.saveKeptGroupCode("wireview123")

        let pubVM = DailyGamePublicBoardViewModel12619(loader: { _, _, _, _ in
            DailyGamePublicBoardResponse12619(
                day: dayPT,
                editionCode: edition.pack.code,
                totalCount: 1,
                page: 1,
                pageSize: 20,
                totalPages: 1,
                entries: [],
                me: nil
            )
        })
        let emptyBoard = DailyGameGroupBoardResponse12619(
            day: dayPT,
            editionCode: edition.pack.code,
            groupCode: "wireview123",
            entries: []
        )
        let groupVM = DailyGameGroupBoardViewModel12619(
            loader: { _, _ in emptyBoard },
            submitter: { _, _ in emptyBoard }
        )

        let answers = DailyGameScoring12619.submissionAnswers(
            pack: edition.pack,
            answers: Array(repeating: 0, count: edition.pack.cards.count)
        ).map { Optional($0) }

        let stepVM = DailyGameViewModel12619(runClockLoop: false)
        stepVM.seedForTesting(
            edition,
            startAtIndex: 4,
            answers: Array(answers.prefix(5)) + Array(repeating: nil, count: max(0, edition.pack.cards.count - 5)),
            phase: .stepComplete(0)
        )
        let stepView = NavigationStack {
            DailyGameView12619(
                vm: stepVM,
                isSignedIn: false,
                playerName: "Taylor",
                groupBoardVM: groupVM,
                groupStore: store,
                publicBoardVM: pubVM
            )
        }
        .frame(width: 390, height: 1100)

        let finishedVM = DailyGameViewModel12619(runClockLoop: false)
        finishedVM.seedForTesting(
            edition,
            startAtIndex: max(0, edition.pack.cards.count - 1),
            answers: answers,
            phase: .finished,
            backTomorrowChoice: .yes,
            postResultAsk: .done
        )
        let finishedView = NavigationStack {
            DailyGameView12619(
                vm: finishedVM,
                isSignedIn: false,
                playerName: "Taylor",
                groupBoardVM: groupVM,
                groupStore: store,
                publicBoardVM: pubVM
            )
        }
        .frame(width: 390, height: 2200)

        #if canImport(UIKit)
        let stepRenderer = rendererForMeasurement(stepView)
        stepRenderer.proposedSize = ProposedViewSize(width: 390, height: 1100)
        stepRenderer.scale = 2.0
        XCTAssertNotNil(stepRenderer.uiImage)

        let finishedRenderer = rendererForMeasurement(finishedView)
        finishedRenderer.proposedSize = ProposedViewSize(width: 390, height: 2200)
        finishedRenderer.scale = 2.0
        XCTAssertNotNil(finishedRenderer.uiImage)
        #endif
    }
}
