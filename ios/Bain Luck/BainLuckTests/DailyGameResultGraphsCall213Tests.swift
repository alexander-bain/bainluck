import Foundation
import SwiftUI
#if canImport(UIKit)
import UIKit
#endif
import XCTest
@testable import Bain_Luck

@MainActor
final class DailyGameResultGraphsCall213Tests: XCTestCase {

    private func makeFifteenCardPack(coinTaps: [Int?]? = nil) -> DailyGamePack12619 {
        var cards: [DailyGameCard12619] = []
        for idx in 0..<5 {
            cards.append(
                DailyGameCard12619(
                    id: "easy-\(idx)",
                    kind: .side,
                    topic: "Sports",
                    emoji: "🏀",
                    prompt: "Easy card \(idx)",
                    short: "Easy \(idx)",
                    context: "Context \(idx)",
                    answer: 0,
                    tapOptions: [
                        DailyGameTapOption12619(label: "Yes", short: "Yes", emoji: nil, percent: 60),
                        DailyGameTapOption12619(label: "No", short: "No", emoji: nil, percent: 40),
                    ]
                )
            )
        }
        for idx in 5..<10 {
            cards.append(
                DailyGameCard12619(
                    id: "med-\(idx)",
                    kind: .versus,
                    topic: "News",
                    emoji: "🗞️",
                    prompt: "Medium card \(idx)",
                    short: "Med \(idx)",
                    context: "Context \(idx)",
                    answer: 1,
                    tapOptions: [
                        DailyGameTapOption12619(label: "A", short: "A", emoji: nil, percent: 35),
                        DailyGameTapOption12619(label: "B", short: "B", emoji: nil, percent: 30),
                        DailyGameTapOption12619(label: "C", short: "C", emoji: nil, percent: 20),
                        DailyGameTapOption12619(label: "D", short: "D", emoji: nil, percent: 15),
                    ]
                )
            )
        }
        for idx in 10..<15 {
            cards.append(
                DailyGameCard12619(
                    id: "hard-\(idx)",
                    kind: .chance,
                    topic: "Tech",
                    emoji: "💻",
                    prompt: "Hard slider \(idx)",
                    short: "Hard \(idx)",
                    context: "Context \(idx)",
                    answer: 72
                )
            )
        }

        return DailyGamePack12619(
            id: "2026-12-08",
            code: "2026-12-08",
            asOf: "2026-12-08T08:00:00Z",
            perRound: 5,
            steps: [
                DailyGameStepInfo12619(name: "Easy", how: "Pick one"),
                DailyGameStepInfo12619(name: "Medium", how: "Pick one of four"),
                DailyGameStepInfo12619(name: "Hard", how: "Slide to guess"),
            ],
            coinTaps: coinTaps,
            topics: ["Sports", "News", "Tech"],
            cards: cards
        )
    }

    func testPointsAndWinChanceSeriesMatchInPlayScoreboardAtEveryCard() throws {
        let coinTaps: [Int?] = [1, 1, 1, 1, 1, 0, 0, 0, 0, 0, nil, nil, nil, nil, nil]
        let pack = makeFifteenCardPack(coinTaps: coinTaps)
        let answers: [Int?] = [0, 0, 0, 0, 0, 1, 1, 1, 1, 1, 72, 70, 68, 72, 74]

        let model = DailyGameResultGraphsModelCall213.build(
            pack: pack,
            playerAnswers: answers,
            playerName: "Alex"
        )

        XCTAssertEqual(model.playerName, "Alex")
        XCTAssertEqual(model.totalCards, 15)
        XCTAssertEqual(model.playerPoints.count, 16)
        XCTAssertEqual(model.pureLuckPoints.count, 16)
        XCTAssertEqual(model.playerWinChancePct.count, 16)
        XCTAssertEqual(model.pureLuckWinChancePct.count, 16)

        XCTAssertEqual(model.playerPoints[0], 0)
        XCTAssertEqual(model.pureLuckPoints[0], 0)
        // Before the first card a person is already well ahead of Pure Luck, which picks at random.
        XCTAssertGreaterThan(model.playerWinChancePct[0], 75.0)
        XCTAssertLessThan(model.playerWinChancePct[0], 90.0)
        XCTAssertEqual(model.playerWinChancePct[0] + model.pureLuckWinChancePct[0], 100.0, accuracy: 0.0001)

        for done in 1...15 {
            let liveBar = try XCTUnwrap(
                DailyGameWinChanceA9.inPlayScoreboard(
                    pack: pack,
                    playerAnswers: answers,
                    completedCount: done,
                    playerName: "Alex"
                )
            )
            XCTAssertEqual(model.playerPoints[done], liveBar.playerPoints)
            XCTAssertEqual(model.pureLuckPoints[done], liveBar.pureLuckPoints)

            if done < 15 {
                let expectedPct = try XCTUnwrap(liveBar.winChance) * 100.0
                XCTAssertEqual(model.playerWinChancePct[done], expectedPct, accuracy: 0.0001)
                XCTAssertEqual(
                    model.playerWinChancePct[done] + model.pureLuckWinChancePct[done],
                    100.0,
                    accuracy: 0.0001
                )
            }
        }

        XCTAssertGreaterThan(model.playerPoints[15], model.pureLuckPoints[15])
        XCTAssertEqual(model.playerWinChancePct[15], 100.0, accuracy: 0.0001)
        XCTAssertEqual(model.pureLuckWinChancePct[15], 0.0, accuracy: 0.0001)
        XCTAssertEqual(model.topPoints, max(20, model.playerPoints[15], model.pureLuckPoints[15]))
    }

    func testCoinSlidersOverrideValidSliderCardsAndFallbackToMiddle() {
        let coinTaps: [Int?] = [1, 0, 1, 0, 1, 2, 2, 2, 2, 2, nil, nil, nil, nil, nil]
        let pack = makeFifteenCardPack(coinTaps: coinTaps)
        let coinSliders: [Int?] = Array(repeating: nil, count: 10) + [72, 140, nil, 15, 99]

        XCTAssertEqual(
            DailyGameResultGraphsModelCall213.pureLuckGuess(pack: pack, index: 0, coinSliders: coinSliders),
            1
        )
        XCTAssertEqual(
            DailyGameResultGraphsModelCall213.pureLuckGuess(pack: pack, index: 5, coinSliders: coinSliders),
            2
        )
        XCTAssertEqual(
            DailyGameResultGraphsModelCall213.pureLuckGuess(pack: pack, index: 10, coinSliders: coinSliders),
            72
        )
        XCTAssertEqual(
            DailyGameResultGraphsModelCall213.pureLuckGuess(pack: pack, index: 11, coinSliders: coinSliders),
            50
        )
        XCTAssertEqual(
            DailyGameResultGraphsModelCall213.pureLuckGuess(pack: pack, index: 12, coinSliders: coinSliders),
            50
        )
        XCTAssertEqual(
            DailyGameResultGraphsModelCall213.pureLuckGuess(pack: pack, index: 13, coinSliders: coinSliders),
            15
        )
        XCTAssertEqual(
            DailyGameResultGraphsModelCall213.pureLuckGuess(pack: pack, index: 14, coinSliders: coinSliders),
            99
        )

        let baseline = DailyGameResultGraphsModelCall213.build(pack: pack, playerAnswers: [])
        let withSliders = DailyGameResultGraphsModelCall213.build(
            pack: pack,
            playerAnswers: [],
            coinSliders: coinSliders
        )
        XCTAssertGreaterThan(withSliders.pureLuckPoints[11], baseline.pureLuckPoints[11])
    }

    func testRoundDividerIndicesAndCopyStrings() {
        let pack = makeFifteenCardPack()
        let model = DailyGameResultGraphsModelCall213.build(pack: pack, playerAnswers: [])

        XCTAssertEqual(model.roundDividerIndices, [5, 10])
        XCTAssertEqual(DailyGameResultGraphsCopyCall213.pointsTitle, "Points, card by card")
        XCTAssertEqual(DailyGameResultGraphsCopyCall213.winChanceTitle, "Chance of winning, card by card")
        XCTAssertEqual(
            DailyGameResultGraphsCopyCall213.winChanceNote,
            "Our estimate after each card, from the cards played so far."
        )
        XCTAssertEqual(DailyGameResultGraphsCopyCall213.pureLuckLabel, "Pure Luck")
    }

    func testSoFarSeriesTruncatesAtCompletedCountWhileKeepingFullAxisAndStepParity() throws {
        let coinTaps: [Int?] = [1, 1, 1, 1, 1, 0, 0, 0, 0, 0, nil, nil, nil, nil, nil]
        let pack = makeFifteenCardPack(coinTaps: coinTaps)
        let answers: [Int?] = [0, 0, 0, 0, 0, 1, 1, 1, 1, 1]
        let full = DailyGameResultGraphsModelCall213.build(pack: pack, playerAnswers: answers)

        for done in [1, 5, 10] {
            let partial = DailyGameResultGraphsModelCall213.build(
                pack: pack,
                playerAnswers: answers,
                completedCount: done
            )
            XCTAssertEqual(partial.completedCount, done)
            XCTAssertEqual(partial.totalCards, 15)
            XCTAssertEqual(partial.roundDividerIndices, [5, 10])
            XCTAssertEqual(partial.playerPoints, Array(full.playerPoints.prefix(done + 1)))
            XCTAssertEqual(partial.pureLuckPoints, Array(full.pureLuckPoints.prefix(done + 1)))
            XCTAssertEqual(partial.playerWinChancePct.count, done + 1)
            XCTAssertEqual(partial.pureLuckWinChancePct.count, done + 1)
            for idx in 0...done {
                XCTAssertEqual(partial.playerWinChancePct[idx], full.playerWinChancePct[idx], accuracy: 0.0001)
                XCTAssertEqual(partial.pureLuckWinChancePct[idx], full.pureLuckWinChancePct[idx], accuracy: 0.0001)
            }
        }

        let soFarView = DailyGameResultGraphsViewCall213(
            pack: pack,
            playerAnswers: answers,
            playerName: "Taylor",
            completedCount: 5
        )
        .frame(width: 390)
        .padding(.vertical, 8)
        .background(DS.surface)

        #if canImport(UIKit)
        let renderer = rendererForMeasurement(soFarView)
        renderer.proposedSize = ProposedViewSize(width: 390, height: nil)
        renderer.scale = 2.0
        XCTAssertNotNil(renderer.uiImage)
        #endif
    }

    func testViewRendersAt390Width() {
        let pack = makeFifteenCardPack()
        let answers: [Int?] = [0, 1, 0, 0, 1, 1, 0, 1, 2, 1, 72, 65, 50, 72, 80]
        let view = DailyGameResultGraphsViewCall213(
            pack: pack,
            playerAnswers: answers,
            playerName: "Taylor"
        )
        .frame(width: 390)
        .padding(.vertical, 8)
        .background(DS.surface)

        #if canImport(UIKit)
        let renderer = rendererForMeasurement(view)
        renderer.proposedSize = ProposedViewSize(width: 390, height: nil)
        renderer.scale = 2.0
        let image = renderer.uiImage
        XCTAssertNotNil(image)
        XCTAssertEqual(image?.size.width ?? 0, 390, accuracy: 2.0)
        XCTAssertGreaterThan(image?.size.height ?? 0, 320)
        #endif
    }

    func testGeneratedPlayerNameMapsToYouWithCachedRegex() {
        let pack = makeFifteenCardPack()
        let answers: [Int?] = Array(repeating: 0, count: 15)

        let generatedModel = DailyGameResultGraphsModelCall213.build(
            pack: pack,
            playerAnswers: answers,
            playerName: "Player 42"
        )
        XCTAssertEqual(generatedModel.playerName, "You")

        let blankModel = DailyGameResultGraphsModelCall213.build(
            pack: pack,
            playerAnswers: answers,
            playerName: "   "
        )
        XCTAssertEqual(blankModel.playerName, "You")

        let namedModel = DailyGameResultGraphsModelCall213.build(
            pack: pack,
            playerAnswers: answers,
            playerName: "Taylor"
        )
        XCTAssertEqual(namedModel.playerName, "Taylor")
        XCTAssertEqual(namedModel.groupBoardStatus, .noGroup)
        XCTAssertFalse(namedModel.hasOtherGroupPlayers)
        XCTAssertFalse(namedModel.showsAloneInGroupNote, "A player in no group must never see the alone-in-group line")
        XCTAssertTrue(namedModel.coinOn)
        XCTAssertEqual(
            DailyGameResultGraphsCopyCall213.aloneOnBoardNote,
            "Nobody else in your group has played yet."
        )

        let loadingModel = DailyGameResultGraphsModelCall213.build(
            pack: pack,
            playerAnswers: answers,
            playerName: "Taylor",
            groupBoardStatus: .loading
        )
        XCTAssertFalse(loadingModel.showsAloneInGroupNote, "While group board is loading, show no alone-in-group line")

        let failedModel = DailyGameResultGraphsModelCall213.build(
            pack: pack,
            playerAnswers: answers,
            playerName: "Taylor",
            groupBoardStatus: .failed
        )
        XCTAssertFalse(failedModel.showsAloneInGroupNote, "On a failed group board read, carry no line about others")

        let loadedAloneModel = DailyGameResultGraphsModelCall213.build(
            pack: pack,
            playerAnswers: answers,
            playerName: "Taylor",
            groupEntries: [
                DailyGameGroupBoardEntry12619(entryId: 99, nickname: "Taylor", answers: answers, points: 100, totalTimeSeconds: 30)
            ],
            selfGroupEntryId: 99,
            groupBoardStatus: .loaded
        )
        XCTAssertTrue(loadedAloneModel.showsAloneInGroupNote, "Alone-in-group line appears only when loaded in a group with no other players")
    }

    func testThreeBoardPlayersDrawThreeNamedLinesAndOmitPureLuck15797() {
        let pack = makeFifteenCardPack()
        let aliceAnswers: [Int?] = [0, 0, 0, 0, 0, 1, 1, 1, 1, 1, 72, 72, 72, 72, 72]
        let bobAnswers: [Int?] = [0, 1, 0, 1, 0, 1, 0, 1, 0, 1, 60, 65, 70, 75, 80]
        let carolAnswers: [Int?] = [1, 1, 1, 0, 0, 0, 0, 1, 1, 0, 40, 45, 50, 55, 60]

        let groupEntries: [DailyGameGroupBoardEntry12619] = [
            DailyGameGroupBoardEntry12619(entryId: 101, nickname: "Alice", answers: aliceAnswers, points: 240, totalTimeSeconds: 45),
            DailyGameGroupBoardEntry12619(entryId: 102, nickname: "Bob", answers: bobAnswers, points: 185, totalTimeSeconds: 52),
            DailyGameGroupBoardEntry12619(entryId: 103, nickname: "Carol", answers: carolAnswers, points: 110, totalTimeSeconds: 60),
        ]

        let model = DailyGameResultGraphsModelCall213.build(
            pack: pack,
            playerAnswers: aliceAnswers,
            playerName: "Alice",
            groupEntries: groupEntries,
            selfGroupEntryId: 101,
            groupBoardStatus: .loaded
        )

        XCTAssertTrue(model.hasOtherGroupPlayers)
        XCTAssertFalse(model.showsAloneInGroupNote)
        XCTAssertFalse(model.coinOn, "Website coinOn = people.length <= 2 omits Pure Luck with 3 players")
        XCTAssertGreaterThanOrEqual(model.series.count, 3, "Three board players must yield at least three named lines")
        XCTAssertEqual(Set(model.series.map(\.name)), Set(["Alice", "Bob", "Carol"]))
        XCTAssertFalse(model.series.contains(where: { $0.isPureLuck }))

        for line in model.series {
            XCTAssertEqual(line.points.count, 16)
            XCTAssertEqual(line.winChancePct.count, 16)
            XCTAssertEqual(line.pointMarks.count, 16)
            XCTAssertEqual(line.winChanceMarks.count, 16)
        }

        // Website coinOn rule with 2 players keeps Pure Luck as a 3rd line.
        let twoPlayerModel = DailyGameResultGraphsModelCall213.build(
            pack: pack,
            playerAnswers: aliceAnswers,
            playerName: "Alice",
            groupEntries: Array(groupEntries.prefix(2)),
            selfGroupEntryId: 101,
            groupBoardStatus: .loaded
        )
        XCTAssertTrue(twoPlayerModel.hasOtherGroupPlayers)
        XCTAssertFalse(twoPlayerModel.showsAloneInGroupNote)
        XCTAssertTrue(twoPlayerModel.coinOn)
        XCTAssertEqual(Set(twoPlayerModel.series.map(\.name)), Set(["Alice", "Bob", "Pure Luck"]))
    }

    func testBlockedPlayerIsOmittedFromResultGraphsAndRendersAt390Width15797() {
        let pack = makeFifteenCardPack()
        let aliceAnswers: [Int?] = [0, 0, 0, 0, 0, 1, 1, 1, 1, 1, 72, 72, 72, 72, 72]
        let bobAnswers: [Int?] = [0, 1, 0, 1, 0, 1, 0, 1, 0, 1, 60, 65, 70, 75, 80]
        let carolAnswers: [Int?] = [1, 1, 1, 0, 0, 0, 0, 1, 1, 0, 40, 45, 50, 55, 60]

        let groupEntries: [DailyGameGroupBoardEntry12619] = [
            DailyGameGroupBoardEntry12619(entryId: 201, nickname: "Alice", answers: aliceAnswers, points: 240, totalTimeSeconds: 45),
            DailyGameGroupBoardEntry12619(entryId: 202, nickname: "Bob", answers: bobAnswers, points: 185, totalTimeSeconds: 52),
            DailyGameGroupBoardEntry12619(entryId: 203, nickname: "BlockedBen", answers: carolAnswers, points: 150, totalTimeSeconds: 55),
            DailyGameGroupBoardEntry12619(entryId: 204, nickname: "Carol", answers: carolAnswers, points: 110, totalTimeSeconds: 60),
        ]

        let model = DailyGameResultGraphsModelCall213.build(
            pack: pack,
            playerAnswers: aliceAnswers,
            playerName: "Alice",
            groupEntries: groupEntries,
            selfGroupEntryId: 201,
            blockedNicknames: [" blockedben "],
            groupBoardStatus: .loaded
        )

        XCTAssertFalse(model.series.contains(where: { $0.name.localizedCaseInsensitiveContains("BlockedBen") }))
        XCTAssertEqual(Set(model.series.map(\.name)), Set(["Alice", "Bob", "Carol"]))

        #if canImport(UIKit)
        let afterView = DailyGameResultGraphsViewCall213(model: model)
            .padding(16)
            .frame(width: 390)
            .background(DS.surface)
        let renderer = rendererForMeasurement(afterView)
        renderer.proposedSize = ProposedViewSize(width: 390, height: nil)
        renderer.scale = 2.0
        let afterImage = renderer.uiImage
        XCTAssertNotNil(afterImage)

        if let dir = ProcessInfo.processInfo.environment["BAINLUCK_RENDER_15797_DIR"], !dir.isEmpty {
            let dirURL = URL(fileURLWithPath: dir, isDirectory: true)
            try? FileManager.default.createDirectory(at: dirURL, withIntermediateDirectories: true)

            if let data = afterImage?.pngData() {
                try? data.write(to: dirURL.appendingPathComponent("15797-after-3player-390.png"))
            }

            let loadingModel = DailyGameResultGraphsModelCall213.build(
                pack: pack,
                playerAnswers: aliceAnswers,
                playerName: "Alice",
                groupBoardStatus: .loading
            )
            let loadingView = DailyGameResultGraphsViewCall213(model: loadingModel)
                .padding(16)
                .frame(width: 390)
                .background(DS.surface)
            let loadingRenderer = rendererForMeasurement(loadingView)
            loadingRenderer.proposedSize = ProposedViewSize(width: 390, height: nil)
            loadingRenderer.scale = 2.0
            if let data = loadingRenderer.uiImage?.pngData() {
                try? data.write(to: dirURL.appendingPathComponent("15797-after-loading-390.png"))
            }

            let aloneModel = DailyGameResultGraphsModelCall213.build(
                pack: pack,
                playerAnswers: aliceAnswers,
                playerName: "Alice",
                groupEntries: [groupEntries[0]],
                selfGroupEntryId: 201,
                groupBoardStatus: .loaded
            )
            let aloneView = DailyGameResultGraphsViewCall213(model: aloneModel)
                .padding(16)
                .frame(width: 390)
                .background(DS.surface)
            let aloneRenderer = rendererForMeasurement(aloneView)
            aloneRenderer.proposedSize = ProposedViewSize(width: 390, height: nil)
            aloneRenderer.scale = 2.0
            if let data = aloneRenderer.uiImage?.pngData() {
                try? data.write(to: dirURL.appendingPathComponent("15797-after-alone-390.png"))
            }

            // Before state (master): only player + Pure Luck shown, no friend lines and no alone note.
            let beforeModel = DailyGameResultGraphsModelCall213(
                playerName: aloneModel.playerName,
                totalCards: aloneModel.totalCards,
                completedCount: aloneModel.completedCount,
                perRound: aloneModel.perRound,
                roundDividerIndices: aloneModel.roundDividerIndices,
                groupBoardStatus: .noGroup,
                hasOtherGroupPlayers: true,
                coinOn: true,
                series: aloneModel.series,
                playerPoints: aloneModel.playerPoints,
                pureLuckPoints: aloneModel.pureLuckPoints,
                topPoints: aloneModel.topPoints,
                playerWinChancePct: aloneModel.playerWinChancePct,
                pureLuckWinChancePct: aloneModel.pureLuckWinChancePct
            )
            let beforeView = DailyGameResultGraphsViewCall213(model: beforeModel)
                .padding(16)
                .frame(width: 390)
                .background(DS.surface)
            let beforeRenderer = rendererForMeasurement(beforeView)
            beforeRenderer.proposedSize = ProposedViewSize(width: 390, height: nil)
            beforeRenderer.scale = 2.0
            if let data = beforeRenderer.uiImage?.pngData() {
                try? data.write(to: dirURL.appendingPathComponent("15797-before-390.png"))
            }
        }
        #endif
    }

    /// #16927 — distinct server entries sharing a display name must all stay on both graphs,
    /// keyed by unique `seriesId` so Swift Charts never merges their lines.
    func testDistinctEntryIDsWithSharedDisplayNameStaySeparateOnBothGraphs16927() {
        let pack = makeFifteenCardPack()
        let firstAnswers: [Int?] = [0, 0, 0, 0, 0, 1, 1, 1, 1, 1, 72, 72, 72, 72, 72]
        let peerAnswers: [Int?] = [0, 1, 0, 1, 0, 1, 0, 1, 0, 1, 60, 65, 70, 75, 80]
        let thirdAnswers: [Int?] = [1, 1, 1, 0, 0, 0, 0, 1, 1, 0, 40, 45, 50, 55, 60]

        let entries: [DailyGameGroupBoardEntry12619] = [
            DailyGameGroupBoardEntry12619(entryId: 301, nickname: "Taylor", answers: firstAnswers, points: 240, totalTimeSeconds: 40),
            DailyGameGroupBoardEntry12619(entryId: 302, nickname: "taylor", answers: peerAnswers, points: 185, totalTimeSeconds: 48),
            DailyGameGroupBoardEntry12619(entryId: 303, nickname: "Jordan", answers: thirdAnswers, points: 110, totalTimeSeconds: 55),
            // Legacy id-less duplicate still collapses by name.
            DailyGameGroupBoardEntry12619(entryId: 0, nickname: "Jordan", answers: thirdAnswers, points: 110, totalTimeSeconds: 55),
        ]

        let model = DailyGameResultGraphsModelCall213.build(
            pack: pack,
            playerAnswers: firstAnswers,
            playerName: "Taylor",
            groupEntries: entries,
            selfGroupEntryId: 301,
            groupBoardStatus: .loaded
        )

        XCTAssertTrue(model.hasOtherGroupPlayers)
        XCTAssertFalse(model.showsAloneInGroupNote)
        XCTAssertFalse(model.coinOn)
        XCTAssertEqual(model.series.count, 3, "Both distinct Taylor entries plus Jordan must stay on the graph")
        XCTAssertEqual(Set(model.series.map(\.id)), Set(["self", "board-302", "board-303"]))
        XCTAssertEqual(Set(model.series.flatMap { $0.pointMarks.map(\.seriesId) }).count, 3)
        XCTAssertEqual(Set(model.series.flatMap { $0.winChanceMarks.map(\.seriesId) }).count, 3)
    }

    /// #16927 — rows without any served per-card answers are never fabricated on the graph.
    func testEntriesWithoutServedAnswersAreNotFabricated16927() {
        let pack = makeFifteenCardPack()
        let selfAnswers: [Int?] = Array(repeating: 0, count: 15)
        let entries: [DailyGameGroupBoardEntry12619] = [
            DailyGameGroupBoardEntry12619(entryId: 401, nickname: "Taylor", answers: selfAnswers, points: 100, totalTimeSeconds: 30),
            DailyGameGroupBoardEntry12619(entryId: 402, nickname: "NoAnswers", answers: [], points: 90, totalTimeSeconds: 35),
        ]
        let model = DailyGameResultGraphsModelCall213.build(
            pack: pack,
            playerAnswers: selfAnswers,
            playerName: "Taylor",
            groupEntries: entries,
            selfGroupEntryId: 401,
            groupBoardStatus: .loaded
        )
        XCTAssertFalse(model.hasOtherGroupPlayers)
        XCTAssertFalse(model.series.contains(where: { $0.name == "NoAnswers" }))
    }

    /// #16927 — Fresh start with a saved group code and an idle `groupBoardVM` (no pre-injected
    /// loaded board): opening the scoreboard graph mid-game or entering the between-round graph
    /// triggers a non-blocking group-board load and slices peer lines strictly to `completedCount`.
    func testFreshStartInPlayAndStepEndGraphsStartGroupBoardLoadWithoutSpoilerLeak16927() async throws {
        let today = DailyGameBadge625A.pacificDayString(for: Date())
        let packBase = makeFifteenCardPack()
        let pack = DailyGamePack12619(
            id: today,
            code: "G16927",
            asOf: "\(today), 12:00 AM PT",
            perRound: packBase.perRound,
            steps: packBase.steps,
            coinTaps: packBase.coinTaps,
            coinSliders: packBase.coinSliders,
            topics: packBase.topics,
            cards: packBase.cards
        )
        let edition = DailyGameEdition12619(
            day: today,
            todayDay: today,
            isToday: true,
            editionCode: "G16927",
            frozenAt: "\(today)T08:00:00Z",
            pack: pack
        )
        let groupCode = "grp16927ab"
        let peer1Answers: [Int?] = [0, 1, 0, 1, 0, 1, 0, 1, 0, 1, 60, 65, 70, 75, 80]
        let peer2Answers: [Int?] = [1, 1, 1, 0, 0, 0, 0, 1, 1, 0, 40, 45, 50, 55, 60]
        let boardResponse = DailyGameGroupBoardResponse12619(
            day: today,
            editionCode: "G16927",
            groupCode: groupCode,
            entries: [
                DailyGameGroupBoardEntry12619(entryId: 501, nickname: "Maya", answers: peer1Answers, points: 185, totalTimeSeconds: 48),
                DailyGameGroupBoardEntry12619(entryId: 502, nickname: "Devon", answers: peer2Answers, points: 110, totalTimeSeconds: 55),
            ]
        )

        final class Counter: @unchecked Sendable {
            private let lock = NSLock()
            private var value = 0
            func bump() { lock.withLock { value += 1 } }
            var count: Int { lock.withLock { value } }
        }

        // 1) In-play scoreboard graph (`initialShowInPlayGraphsCall218: true`) with idle board VM.
        let suite1 = "Graph16927.InPlay.\(UUID().uuidString)"
        let defaults1 = UserDefaults(suiteName: suite1)!
        defaults1.removePersistentDomain(forName: suite1)
        defer { defaults1.removePersistentDomain(forName: suite1) }
        let store1 = DailyGameGroupStore12619(defaults: defaults1)
        store1.saveKeptGroupCode(groupCode)
        let counter1 = Counter()
        let boardVM1 = DailyGameGroupBoardViewModel12619(
            loader: { code, day in
                counter1.bump()
                XCTAssertEqual(code, groupCode)
                XCTAssertEqual(day, today)
                return boardResponse
            },
            snapshotStore: store1
        )
        XCTAssertEqual(boardVM1.state, .idle, "Must start fresh without a pre-injected loaded board")
        let vm1 = DailyGameViewModel12619(
            tracker: DailyGameReturnPing12619(defaults: defaults1, deliveryAllowed: { false }),
            runClockLoop: false
        )
        vm1.seedForTesting(
            edition,
            startAtIndex: 1,
            answers: [0],
            phase: .playingCard,
            secondsRemaining: 12,
            betCheckCompletedOnDevice: true
        )
        let view1 = DailyGameView12619(
            vm: vm1,
            groupBoardVM: boardVM1,
            groupStore: store1,
            initialShowInPlayGraphsCall218: true
        )
        #if canImport(UIKit)
        let host1 = hostForMeasurement(view1.frame(width: 390, height: 844), at: .large)
        let scene = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first
        let window1: UIWindow = scene.map { UIWindow(windowScene: $0) } ?? UIWindow(frame: CGRect(x: 0, y: 0, width: 390, height: 844))
        window1.frame = CGRect(x: 0, y: 0, width: 390, height: 844)
        window1.rootViewController = host1
        window1.isHidden = false
        window1.makeKeyAndVisible()
        let deadline1 = Date().addingTimeInterval(3.0)
        while Date() < deadline1 {
            if case .loaded = boardVM1.state { break }
            RunLoop.main.run(until: Date().addingTimeInterval(0.03))
            try? await Task.sleep(for: .milliseconds(20))
        }
        window1.isHidden = true
        window1.rootViewController = nil
        #else
        await view1.loadGroupBoardForGraphsIfNeeded16927(forPackId: today)
        #endif

        XCTAssertEqual(counter1.count, 1, "In-play graph must start a group-board load when idle")
        XCTAssertEqual(view1.loadedOnlyResultGraphBoardStatus16927(forPackId: today), .loaded)
        let loadedEntries1 = view1.activeResultGraphEntries15797(forPackId: today)
        XCTAssertEqual(Set(loadedEntries1.map(\.nickname)), Set(["Maya", "Devon"]))
        let model1 = DailyGameResultGraphsModelCall213.build(
            pack: pack,
            playerAnswers: vm1.answers,
            playerName: "Taylor",
            completedCount: 1,
            groupEntries: loadedEntries1,
            groupBoardStatus: .loaded
        )
        XCTAssertEqual(Set(model1.series.map(\.name)), Set(["Taylor", "Maya", "Devon"]))
        for line in model1.series {
            XCTAssertEqual(line.points.count, 2, "Must slice peer curves strictly to completedCount=1 (no spoiler leak)")
        }

        // 2) Between-round `stepComplete(0)` graph with idle board VM.
        let suite2 = "Graph16927.StepEnd.\(UUID().uuidString)"
        let defaults2 = UserDefaults(suiteName: suite2)!
        defaults2.removePersistentDomain(forName: suite2)
        defer { defaults2.removePersistentDomain(forName: suite2) }
        let store2 = DailyGameGroupStore12619(defaults: defaults2)
        store2.saveKeptGroupCode(groupCode)
        let counter2 = Counter()
        let boardVM2 = DailyGameGroupBoardViewModel12619(
            loader: { code, day in
                counter2.bump()
                XCTAssertEqual(code, groupCode)
                XCTAssertEqual(day, today)
                return boardResponse
            },
            snapshotStore: store2
        )
        XCTAssertEqual(boardVM2.state, .idle)
        let vm2 = DailyGameViewModel12619(
            tracker: DailyGameReturnPing12619(defaults: defaults2, deliveryAllowed: { false }),
            runClockLoop: false
        )
        vm2.seedForTesting(
            edition,
            startAtIndex: 5,
            answers: Array(repeating: 0, count: 5),
            phase: .stepComplete(0),
            secondsRemaining: 12,
            betCheckCompletedOnDevice: true
        )
        let view2 = DailyGameView12619(
            vm: vm2,
            groupBoardVM: boardVM2,
            groupStore: store2
        )
        #if canImport(UIKit)
        let host2 = hostForMeasurement(view2.frame(width: 390, height: 844), at: .large)
        let window2: UIWindow = scene.map { UIWindow(windowScene: $0) } ?? UIWindow(frame: CGRect(x: 0, y: 0, width: 390, height: 844))
        window2.frame = CGRect(x: 0, y: 0, width: 390, height: 844)
        window2.rootViewController = host2
        window2.isHidden = false
        window2.makeKeyAndVisible()
        let deadline2 = Date().addingTimeInterval(3.0)
        while Date() < deadline2 {
            if case .loaded = boardVM2.state { break }
            RunLoop.main.run(until: Date().addingTimeInterval(0.03))
            try? await Task.sleep(for: .milliseconds(20))
        }
        window2.isHidden = true
        window2.rootViewController = nil
        #else
        await view2.loadGroupBoardForGraphsIfNeeded16927(forPackId: today)
        #endif

        XCTAssertEqual(counter2.count, 1, "Between-round graph must start a group-board load when idle")
        XCTAssertEqual(view2.loadedOnlyResultGraphBoardStatus16927(forPackId: today), .loaded)
        let loadedEntries2 = view2.activeResultGraphEntries15797(forPackId: today)
        XCTAssertEqual(Set(loadedEntries2.map(\.nickname)), Set(["Maya", "Devon"]))
        let model2 = DailyGameResultGraphsModelCall213.build(
            pack: pack,
            playerAnswers: vm2.answers,
            playerName: "Taylor",
            completedCount: 5,
            groupEntries: loadedEntries2,
            groupBoardStatus: .loaded
        )
        XCTAssertEqual(Set(model2.series.map(\.name)), Set(["Taylor", "Maya", "Devon"]))
        for line in model2.series {
            XCTAssertEqual(line.points.count, 6, "Must slice peer curves strictly to completedCount=5 (no spoiler leak)")
        }
    }

    /// #16927 — Checker finding #1: prefix tie-breaking, color assignment, and 8-line cap must
    /// be strictly independent of peers' later (unrevealed) results and input standings order.
    func testPartialGraphOrderColorsAndEightLineCapAreIndependentOfLaterResults16927() {
        let pack = makeFifteenCardPack()
        let selfAnswers: [Int?] = [0]

        // (a) Self + 2 finished peers tied on card 1; swap only peers' later results AND input standings order.
        let highTail: [Int?] = [0, 1, 0, 1, 0, 1, 0, 1, 0, 1, 60, 65, 70, 75, 80]
        let lowTail: [Int?] = [0, 0, 1, 0, 1, 0, 1, 0, 1, 0, 10, 10, 10, 10, 10]
        let pairAFirst = [
            DailyGameGroupBoardEntry12619(entryId: 601, nickname: "Maya", answers: highTail, points: 220, totalTimeSeconds: 40),
            DailyGameGroupBoardEntry12619(entryId: 602, nickname: "Devon", answers: lowTail, points: 70, totalTimeSeconds: 45),
        ]
        let pairBSwapped = [
            DailyGameGroupBoardEntry12619(entryId: 602, nickname: "Devon", answers: highTail, points: 220, totalTimeSeconds: 40),
            DailyGameGroupBoardEntry12619(entryId: 601, nickname: "Maya", answers: lowTail, points: 70, totalTimeSeconds: 45),
        ]

        let modelA = DailyGameResultGraphsModelCall213.build(
            pack: pack,
            playerAnswers: selfAnswers,
            playerName: "Taylor",
            completedCount: 1,
            groupEntries: pairAFirst,
            groupBoardStatus: .loaded
        )
        let modelB = DailyGameResultGraphsModelCall213.build(
            pack: pack,
            playerAnswers: selfAnswers,
            playerName: "Taylor",
            completedCount: 1,
            groupEntries: pairBSwapped,
            groupBoardStatus: .loaded
        )

        XCTAssertEqual(modelA.series.map(\.id), ["self", "board-601", "board-602"])
        XCTAssertEqual(modelB.series.map(\.id), modelA.series.map(\.id), "Swapping later results/order must not flip legend order")
        XCTAssertEqual(modelB.series.map(\.colorIndex), modelA.series.map(\.colorIndex), "Swapping later results/order must not flip colors")
        XCTAssertEqual(modelB.series.map(\.points), modelA.series.map(\.points))
        XCTAssertEqual(modelB.series.map(\.winChancePct), modelA.series.map(\.winChancePct))

        // (b) Self + 8 peers all tied on card 1 (9 humans > 8-line cap): every pairwise swap of
        // later results across both input orders must yield identical 8-line selection, order, and colors.
        let peerSpecs: [(id: Int, name: String)] = [
            (701, "Aria"), (702, "Bram"), (703, "Cora"), (704, "Dante"),
            (705, "Elin"), (706, "Finn"), (707, "Gwen"), (708, "Hugo"),
        ]
        func makeEightPeers(order: [(id: Int, name: String)], highIds: Set<Int>) -> [DailyGameGroupBoardEntry12619] {
            order.enumerated().map { idx, spec in
                let isHigh = highIds.contains(spec.id)
                return DailyGameGroupBoardEntry12619(
                    entryId: spec.id,
                    nickname: spec.name,
                    answers: isHigh ? highTail : lowTail,
                    points: isHigh ? (220 - idx) : (70 - idx),
                    totalTimeSeconds: 40 + idx
                )
            }
        }
        let baseline = DailyGameResultGraphsModelCall213.build(
            pack: pack,
            playerAnswers: selfAnswers,
            playerName: "Taylor",
            completedCount: 1,
            groupEntries: makeEightPeers(order: peerSpecs, highIds: [701]),
            groupBoardStatus: .loaded
        )
        XCTAssertEqual(baseline.series.count, DailyGameResultGraphsModelCall213.maxChartLines)
        XCTAssertEqual(baseline.series.map(\.id), ["self", "board-701", "board-702", "board-703", "board-704", "board-705", "board-706", "board-707"])

        let reversedOrder = Array(peerSpecs.reversed())
        for i in 0..<peerSpecs.count {
            for j in (i + 1)..<peerSpecs.count {
                let swappedHigh: Set<Int> = [peerSpecs[j].id]
                for inputOrder in [peerSpecs, reversedOrder] {
                    let candidate = DailyGameResultGraphsModelCall213.build(
                        pack: pack,
                        playerAnswers: selfAnswers,
                        playerName: "Taylor",
                        completedCount: 1,
                        groupEntries: makeEightPeers(order: inputOrder, highIds: swappedHigh),
                        groupBoardStatus: .loaded
                    )
                    XCTAssertEqual(candidate.series.map(\.id), baseline.series.map(\.id), "8-line selection/order leaked later results for swap (\(i),\(j))")
                    XCTAssertEqual(candidate.series.map(\.colorIndex), baseline.series.map(\.colorIndex), "8-line colors leaked later results for swap (\(i),\(j))")
                }
            }
        }
    }

    /// #16927 — Checker finding #2: after an initial offline read fails (`.failed`), keeping
    /// the chart open does NOT loop, while deliberately reopening the in-play chart or advancing
    /// to step end after connectivity returns triggers a single retry and renders the peers.
    func testOfflineFailedGroupLoadDoesNotLoopAndRetriesOnReopenOrStepEnd16927() async throws {
        let today = DailyGameBadge625A.pacificDayString(for: Date())
        let packBase = makeFifteenCardPack()
        let pack = DailyGamePack12619(
            id: today,
            code: "R16927",
            asOf: "\(today), 12:00 AM PT",
            perRound: packBase.perRound,
            steps: packBase.steps,
            coinTaps: packBase.coinTaps,
            coinSliders: packBase.coinSliders,
            topics: packBase.topics,
            cards: packBase.cards
        )
        let edition = DailyGameEdition12619(
            day: today,
            todayDay: today,
            isToday: true,
            editionCode: "R16927",
            frozenAt: "\(today)T08:00:00Z",
            pack: pack
        )
        let groupCode = "retry16927"
        let peer1Answers: [Int?] = [0, 1, 0, 1, 0, 1, 0, 1, 0, 1, 60, 65, 70, 75, 80]
        let peer2Answers: [Int?] = [1, 1, 1, 0, 0, 0, 0, 1, 1, 0, 40, 45, 50, 55, 60]
        let boardResponse = DailyGameGroupBoardResponse12619(
            day: today,
            editionCode: "R16927",
            groupCode: groupCode,
            entries: [
                DailyGameGroupBoardEntry12619(entryId: 801, nickname: "Maya", answers: peer1Answers, points: 185, totalTimeSeconds: 48),
                DailyGameGroupBoardEntry12619(entryId: 802, nickname: "Devon", answers: peer2Answers, points: 110, totalTimeSeconds: 55),
            ]
        )

        final class FlakySource: @unchecked Sendable {
            private let lock = NSLock()
            private let response: DailyGameGroupBoardResponse12619
            private var offline = true
            private var attempts = 0
            init(response: DailyGameGroupBoardResponse12619) { self.response = response }
            func setOnline() { lock.withLock { offline = false } }
            var count: Int { lock.withLock { attempts } }
            func load() throws -> DailyGameGroupBoardResponse12619 {
                let isOffline: Bool = lock.withLock {
                    attempts += 1
                    return offline
                }
                if isOffline {
                    throw URLError(.notConnectedToInternet)
                }
                return response
            }
        }

        // (1) Reopening the in-play graph after offline failure retries once without looping.
        do {
            let suite = "Graph16927.RetryInPlay.\(UUID().uuidString)"
            let defaults = UserDefaults(suiteName: suite)!
            defaults.removePersistentDomain(forName: suite)
            defer { defaults.removePersistentDomain(forName: suite) }
            let store = DailyGameGroupStore12619(defaults: defaults)
            store.saveKeptGroupCode(groupCode)
            let source = FlakySource(response: boardResponse)
            let boardVM = DailyGameGroupBoardViewModel12619(
                loader: { _, _ in try source.load() },
                snapshotStore: store
            )
            let vm = DailyGameViewModel12619(
                tracker: DailyGameReturnPing12619(defaults: defaults, deliveryAllowed: { false }),
                runClockLoop: false
            )
            vm.seedForTesting(
                edition,
                startAtIndex: 1,
                answers: [0],
                phase: .playingCard,
                secondsRemaining: 12,
                betCheckCompletedOnDevice: true
            )

            #if canImport(UIKit)
            let scene = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first
            let bounds = CGRect(x: 0, y: 0, width: 390, height: 844)
            let viewOpen1 = DailyGameView12619(
                vm: vm,
                groupBoardVM: boardVM,
                groupStore: store,
                initialShowInPlayGraphsCall218: true
            )
            let host1 = hostForMeasurement(viewOpen1.frame(width: 390, height: 844), at: .large)
            let win1: UIWindow = scene.map { UIWindow(windowScene: $0) } ?? UIWindow(frame: bounds)
            win1.frame = bounds
            win1.rootViewController = host1
            win1.isHidden = false
            win1.makeKeyAndVisible()

            let failDeadline = Date().addingTimeInterval(3.0)
            while Date() < failDeadline {
                if case .failed = boardVM.state { break }
                RunLoop.main.run(until: Date().addingTimeInterval(0.03))
                try? await Task.sleep(for: .milliseconds(20))
            }
            if case .failed = boardVM.state {} else {
                XCTFail("Expected initial offline read to settle in .failed, got \(boardVM.state)")
            }
            // Keep open for 300ms while still offline and verify zero retry loop.
            for _ in 0..<8 {
                host1.view.setNeedsLayout()
                host1.view.layoutIfNeeded()
                RunLoop.main.run(until: Date().addingTimeInterval(0.04))
                try? await Task.sleep(for: .milliseconds(35))
            }
            XCTAssertEqual(source.count, 1, "Failed offline read must NOT loop while chart stays open")
            win1.isHidden = true
            win1.rootViewController = nil

            // Restore connectivity and reopen the in-play graph -> retries once and loads peers.
            source.setOnline()
            let viewOpen2 = DailyGameView12619(
                vm: vm,
                groupBoardVM: boardVM,
                groupStore: store,
                initialShowInPlayGraphsCall218: true
            )
            let host2 = hostForMeasurement(viewOpen2.frame(width: 390, height: 844), at: .large)
            let win2: UIWindow = scene.map { UIWindow(windowScene: $0) } ?? UIWindow(frame: bounds)
            win2.frame = bounds
            win2.rootViewController = host2
            win2.isHidden = false
            win2.makeKeyAndVisible()

            let okDeadline = Date().addingTimeInterval(3.0)
            while Date() < okDeadline {
                if case .loaded = boardVM.state { break }
                RunLoop.main.run(until: Date().addingTimeInterval(0.03))
                try? await Task.sleep(for: .milliseconds(20))
            }
            win2.isHidden = true
            win2.rootViewController = nil

            XCTAssertEqual(source.count, 2, "Reopening chart after connectivity returns must retry exactly once")
            XCTAssertEqual(viewOpen2.loadedOnlyResultGraphBoardStatus16927(forPackId: today), .loaded)
            XCTAssertEqual(Set(viewOpen2.activeResultGraphEntries15797(forPackId: today).map(\.nickname)), Set(["Maya", "Devon"]))
            #endif
        }

        // (2) Advancing to step end while still offline does not loop; once online, retries once and renders peers.
        do {
            let suite = "Graph16927.RetryStepEnd.\(UUID().uuidString)"
            let defaults = UserDefaults(suiteName: suite)!
            defaults.removePersistentDomain(forName: suite)
            defer { defaults.removePersistentDomain(forName: suite) }
            let store = DailyGameGroupStore12619(defaults: defaults)
            store.saveKeptGroupCode(groupCode)
            let source = FlakySource(response: boardResponse)
            let boardVM = DailyGameGroupBoardViewModel12619(
                loader: { _, _ in try source.load() },
                snapshotStore: store
            )
            // Seed prior offline failure for the same group + day.
            await boardVM.load(groupCode: groupCode, day: today)
            if case .failed = boardVM.state {} else {
                XCTFail("Expected seeded .failed state")
            }
            XCTAssertEqual(source.count, 1)

            let vmOffline = DailyGameViewModel12619(
                tracker: DailyGameReturnPing12619(defaults: defaults, deliveryAllowed: { false }),
                runClockLoop: false
            )
            vmOffline.seedForTesting(
                edition,
                startAtIndex: 5,
                answers: Array(repeating: 0, count: 5),
                phase: .stepComplete(0),
                secondsRemaining: 12,
                betCheckCompletedOnDevice: true
            )
            #if canImport(UIKit)
            let scene = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first
            let bounds = CGRect(x: 0, y: 0, width: 390, height: 844)
            let viewOffline = DailyGameView12619(
                vm: vmOffline,
                groupBoardVM: boardVM,
                groupStore: store
            )
            let hostOffline = hostForMeasurement(viewOffline.frame(width: 390, height: 844), at: .large)
            let winOffline: UIWindow = scene.map { UIWindow(windowScene: $0) } ?? UIWindow(frame: bounds)
            winOffline.frame = bounds
            winOffline.rootViewController = hostOffline
            winOffline.isHidden = false
            winOffline.makeKeyAndVisible()
            let offlineDeadline = Date().addingTimeInterval(3.0)
            while Date() < offlineDeadline {
                if source.count >= 2 { break }
                RunLoop.main.run(until: Date().addingTimeInterval(0.03))
                try? await Task.sleep(for: .milliseconds(20))
            }
            XCTAssertEqual(source.count, 2, "Advancing to step end after .failed must trigger one retry")
            for _ in 0..<8 {
                hostOffline.view.setNeedsLayout()
                hostOffline.view.layoutIfNeeded()
                RunLoop.main.run(until: Date().addingTimeInterval(0.04))
                try? await Task.sleep(for: .milliseconds(35))
            }
            XCTAssertEqual(source.count, 2, "Staying on step end while offline must NOT loop")
            winOffline.isHidden = true
            winOffline.rootViewController = nil

            source.setOnline()
            let viewOnline = DailyGameView12619(
                vm: vmOffline,
                groupBoardVM: boardVM,
                groupStore: store
            )
            let hostOnline = hostForMeasurement(viewOnline.frame(width: 390, height: 844), at: .large)
            let winOnline: UIWindow = scene.map { UIWindow(windowScene: $0) } ?? UIWindow(frame: bounds)
            winOnline.frame = bounds
            winOnline.rootViewController = hostOnline
            winOnline.isHidden = false
            winOnline.makeKeyAndVisible()
            let okDeadline = Date().addingTimeInterval(3.0)
            while Date() < okDeadline {
                if case .loaded = boardVM.state { break }
                RunLoop.main.run(until: Date().addingTimeInterval(0.03))
                try? await Task.sleep(for: .milliseconds(20))
            }
            winOnline.isHidden = true
            winOnline.rootViewController = nil

            XCTAssertEqual(source.count, 3, "Re-entering step end after connectivity returns must retry exactly once")
            XCTAssertEqual(viewOnline.loadedOnlyResultGraphBoardStatus16927(forPackId: today), .loaded)
            XCTAssertEqual(Set(viewOnline.activeResultGraphEntries15797(forPackId: today).map(\.nickname)), Set(["Maya", "Devon"]))
            #endif
        }
    }
}
