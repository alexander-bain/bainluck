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
        XCTAssertEqual(model.playerWinChancePct[0], 50.0, accuracy: 0.0001)
        XCTAssertEqual(model.pureLuckWinChancePct[0], 50.0, accuracy: 0.0001)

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
    }
}
