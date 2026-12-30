import Foundation
import XCTest
@testable import Bain_Luck

/// #15557: in the Rodeo, Pure Luck picks one random whole number per card, as in the Daily and in
/// Showdown, and the topic prints as "Movies, TV and music". The made-up cards, numbers and words here
/// are the ones the website's `rodeoPureLuck15557.json` holds, so both sides must print the same.
final class RodeoPureLuck15557Tests: XCTestCase {

    private let pureLuckByCard: [(cardId: String, pureLuck: Int)] = [
        (cardId: "harbor-cup-blue-heron", pureLuck: 61),
        (cardId: "maple-award-red-kite", pureLuck: 34),
        (cardId: "lantern-prize-silver-finch", pureLuck: 85),
        (cardId: "orbit-launch-paper-moon", pureLuck: 10),
        (cardId: "pebble-index-green-otter", pureLuck: 41),
    ]

    private let plays: [RodeoPlay14919] = [
        RodeoPlay14919(cardId: "harbor-cup-blue-heron", topic: .sports, answer: 40, guess: 52),
        RodeoPlay14919(cardId: "maple-award-red-kite", topic: .screenAndMusic, answer: 62, guess: 50),
        RodeoPlay14919(cardId: "lantern-prize-silver-finch", topic: .screenAndMusic, answer: 70, guess: 41),
        RodeoPlay14919(cardId: "orbit-launch-paper-moon", topic: .spaceAndTech, answer: 35, guess: 60),
        RodeoPlay14919(cardId: "pebble-index-green-otter", topic: .worldAndMoney, answer: 55, guess: 48),
    ]

    func testEachMadeUpCardGetsTheNumberTheWebsiteGivesIt() {
        for card in pureLuckByCard {
            XCTAssertEqual(RodeoRules14919.luckGuess(cardId: card.cardId), card.pureLuck, card.cardId)
        }
    }

    func testThePicksCoverTheWholeScaleInWholeNumbers() {
        let picks = (0..<5000).map { RodeoRules14919.luckGuess(cardId: "made-up-\($0)") }
        XCTAssertTrue(picks.allSatisfy { (0...100).contains($0) })
        XCTAssertEqual(Set(picks).count, 101, "every number from 0 to 100 comes up")
        XCTAssertEqual(RodeoRules14919.luckGuess(cardId: "made-up-7"), picks[7], "the same card, the same pick")
    }

    func testTheYardstickSaysPureLuckPicksAtRandom() throws {
        XCTAssertEqual(try XCTUnwrap(RodeoRules14919.handicap(plays)), 17, accuracy: 1e-9)
        XCTAssertEqual(try XCTUnwrap(RodeoRules14919.luckHandicap(plays)), 20.6, accuracy: 1e-9)
        let many = try XCTUnwrap(RodeoRules14919.yardstickLine(plays))
        let one = try XCTUnwrap(RodeoRules14919.yardstickLine(Array(plays.prefix(1))))
        XCTAssertEqual(
            many,
            "Pure Luck, guessing at random, missed the same cards by 20.6 on average. You are ahead by 3.6.")
        XCTAssertEqual(one, "Pure Luck, guessing at random, missed the same card by 21.0. You are ahead by 9.0.")
        for line in [many, one] {
            XCTAssertFalse(line.contains("always says"))
            XCTAssertFalse(line.contains("50%"))
        }
    }

    func testTheSliderStillStartsInTheMiddle() {
        XCTAssertEqual(RodeoRules14919.sliderStart, 50)
        XCTAssertEqual(RodeoCopy14973.sliderMidLabel, "50% even chance")
    }

    func testTheTopicPrintsItsNewNameAndKeepsItsStoredOne() throws {
        XCTAssertEqual(
            RodeoTopic14919.allCases.map(\.label),
            ["Sports", "Movies, TV and music", "Space and tech", "World and money"])
        XCTAssertEqual(
            RodeoTopic14919.allCases.map(\.rawValue),
            ["Sports", "Screen and music", "Space and tech", "World and money"])
        XCTAssertEqual(RodeoTopic14919.label(forServed: "Screen and music"), "Movies, TV and music")
        XCTAssertEqual(RodeoTopic14919.label(forServed: "A topic of tomorrow"), "A topic of tomorrow")

        let saved = try JSONEncoder().encode(plays[1])
        XCTAssertTrue(String(decoding: saved, as: UTF8.self).contains("\"Screen and music\""))
    }

    func testBothTopicSentencesUseTheNewName() {
        func three(_ topic: RodeoTopic14919, missedBy miss: Int) -> [RodeoPlay14919] {
            (0..<3).map { RodeoPlay14919(cardId: "\(topic.rawValue)-\($0)", topic: topic, answer: 50, guess: 50 + miss) }
        }
        XCTAssertEqual(
            RodeoRules14919.insightLines(three(.screenAndMusic, missedBy: 2) + three(.sports, missedBy: 12)).first,
            "Your best topic is Movies, TV and music: off by 2.0 on average over 3 cards.")
        XCTAssertEqual(
            RodeoRules14919.insightLines(three(.screenAndMusic, missedBy: 12) + three(.sports, missedBy: 2))[1],
            "Movies, TV and music costs you the most: off by 12.0 on average over 3 cards.")
    }

    /// No screen may print the stored name: a card's topic reaches a `Text` only through its label.
    func testNoGameScreenPrintsTheStoredTopicName() throws {
        let app = URL(fileURLWithPath: #filePath).deletingLastPathComponent().deletingLastPathComponent()
        let screens = [
            "Bain Luck/Views/RodeoView14973.swift",
            "Bain Luck/Views/ShowdownView14973.swift",
            "Bain Luck/Views/ShowdownSharePlayViews15250.swift",
            "Bain Luck/Views/ShowdownLinkRoundView15350.swift",
            "BainLuckMessages/MessagesShowdownView15351.swift",
        ]
        for screen in screens {
            let source = try String(contentsOf: app.appendingPathComponent(screen), encoding: .utf8)
            XCTAssertFalse(source.contains("topic.rawValue"), screen)
            XCTAssertFalse(source.contains("Text(card.topic)"), screen)
            XCTAssertFalse(source.contains("\\(card.topic)"), screen)
        }
    }
}
