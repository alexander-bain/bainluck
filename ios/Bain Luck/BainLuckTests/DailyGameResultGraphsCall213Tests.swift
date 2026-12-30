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
}
