import SwiftUI
import UIKit
import XCTest
@testable import Bain_Luck

@MainActor
final class DailyGameRoastAndStepStrip14803Tests: XCTestCase {

    // MARK: - Row 1: Token fill matching frontend/lib/guess/roast.ts

    func testFillsAllSupportedTokensForNamedSoloPlayer() {
        let high = DailyGameRoast14803.fillLine(
            "{g}% on that?! {n} {is} way too optimistic — the world {has} it at {w}%, off by {d}. Check {n}.",
            names: ["Sam"],
            values: ["g": "88", "w": "42", "d": "46"]
        )
        XCTAssertEqual(
            high,
            "88% on that?! Sam is way too optimistic — the world has it at 42%, off by 46. Check Sam."
        )

        let verbs = DailyGameRoast14803.fillLine(
            "{n} {was} convinced and still believe{s} it.",
            names: ["Sam"]
        )
        XCTAssertEqual(verbs, "Sam was convinced and still believes it.")
    }

    func testFillsUnnamedSoloAsYouWithPluralVerbAgreement() {
        let card = DailyGameCard12619(
            id: "c-low",
            kind: .chance,
            flavor: "straight",
            ours: false,
            topic: "Sports",
            emoji: "🏀",
            prompt: "Hawks reach 50 wins",
            short: "Hawks 50 wins",
            context: "Season win total.",
            answer: 70,
            roastHigh: "{g}% is steep, {n}!",
            roastLow: "{n} {is} skeptical at {g}% — {n} think{s} differently."
        )

        let unnamedLow = DailyGameRoast14803.renderLine(for: card, guess: 20, playerName: nil)
        XCTAssertEqual(unnamedLow, "You are skeptical at 20% — you think differently.")

        let youPlaceholderLow = DailyGameRoast14803.renderLine(for: card, guess: 20, playerName: "You")
        XCTAssertEqual(youPlaceholderLow, "You are skeptical at 20% — you think differently.")

        let namedLow = DailyGameRoast14803.renderLine(for: card, guess: 20, playerName: "  Sam  Lee ")
        XCTAssertEqual(namedLow, "Sam Lee is skeptical at 20% — Sam Lee thinks differently.")
    }

    func testSpokenNamesUsesFirstWordUnlessTwoPlayersClashAndGroupsSharedWorstGuess() {
        let nonClashing = DailyGameRoast14803.spokenNames(["Sam Lee", "Maya Patel", "Jordan"])
        XCTAssertEqual(nonClashing["Sam Lee"], "Sam")
        XCTAssertEqual(nonClashing["Maya Patel"], "Maya")
        XCTAssertEqual(nonClashing["Jordan"], "Jordan")

        let clashing = DailyGameRoast14803.spokenNames(["Sam Lee", "sam Park", "Maya Patel"])
        XCTAssertEqual(clashing["Sam Lee"], "Sam Lee")
        XCTAssertEqual(clashing["sam Park"], "sam Park")
        XCTAssertEqual(clashing["Maya Patel"], "Maya Patel")

        let card = DailyGameCard12619(
            id: "c-group",
            kind: .chance,
            flavor: "straight",
            ours: false,
            topic: "Sports",
            emoji: "🏀",
            prompt: "Team wins title",
            short: "Team title",
            context: "Season market.",
            answer: 70,
            roastHigh: "{g}% is steep, {n}!",
            roastLow: "{n} {is} skeptical at {g}% — check {n}."
        )

        // Two players share the worst guess while a third does not -> groups the two, uses first words + plural verb.
        let sharedTwo = DailyGameRoast14803.renderLine(
            for: card,
            cardIndex: 0,
            players: [
                DailyGameRoastPlayer14803(name: "Sam Lee", guesses: [20]),
                DailyGameRoastPlayer14803(name: "Maya Patel", guesses: [20]),
                DailyGameRoastPlayer14803(name: "Jordan Ray", guesses: [65]),
            ]
        )
        XCTAssertEqual(sharedTwo, "Sam and Maya are skeptical at 20% — check Sam and Maya.")

        // Three+ players sharing the same worst guess (everyone) -> "all of you".
        let everyone = DailyGameRoast14803.renderLine(
            for: card,
            cardIndex: 0,
            players: [
                DailyGameRoastPlayer14803(name: "Sam Lee", guesses: [20]),
                DailyGameRoastPlayer14803(name: "Maya Patel", guesses: [20]),
                DailyGameRoastPlayer14803(name: "Jordan Ray", guesses: [20]),
            ]
        )
        XCTAssertEqual(everyone, "All of you are skeptical at 20% — check all of you.")

        // Collision on first name keeps whole names in the group line.
        let collidedWorst = DailyGameRoast14803.renderLine(
            for: card,
            cardIndex: 0,
            players: [
                DailyGameRoastPlayer14803(name: "Sam Lee", guesses: [20]),
                DailyGameRoastPlayer14803(name: "Sam Park", guesses: [68]),
            ]
        )
        XCTAssertEqual(collidedWorst, "Sam Lee is skeptical at 20% — check Sam Lee.")
    }

    func testSpokenNamesKeepsGeneratedPlayerNumberWhole() {
        let withOther = DailyGameRoast14803.spokenNames(["Player 3724", "Sam Lee"])
        XCTAssertEqual(withOther["Player 3724"], "Player 3724")
        XCTAssertEqual(withOther["Sam Lee"], "Sam")

        let twoGenerated = DailyGameRoast14803.spokenNames(["Player 3724", "Player 9001", "Sam Lee"])
        XCTAssertEqual(twoGenerated["Player 3724"], "Player 3724")
        XCTAssertEqual(twoGenerated["Player 9001"], "Player 9001")
        XCTAssertEqual(twoGenerated["Sam Lee"], "Sam")

        let exactGeneratedClash = DailyGameRoast14803.spokenNames(["Player 3724", "player 3724", "Sam Lee"])
        XCTAssertEqual(exactGeneratedClash["Player 3724"], "Player 3724")
        XCTAssertEqual(exactGeneratedClash["player 3724"], "player 3724")
        XCTAssertEqual(exactGeneratedClash["Sam Lee"], "Sam Lee")

        let literalPlayerWord = DailyGameRoast14803.spokenNames(["Player One", "Sam Lee"])
        XCTAssertEqual(literalPlayerWord["Player One"], "Player")
        XCTAssertEqual(literalPlayerWord["Sam Lee"], "Sam")

        let card = DailyGameCard12619(
            id: "c-player-num",
            kind: .chance,
            flavor: "straight",
            ours: false,
            topic: "Sports",
            emoji: "🏀",
            prompt: "Team wins title",
            short: "Team title",
            context: "Season market.",
            answer: 70,
            roastHigh: "{n} said {g}%.",
            roastLow: "{n} said {g}%."
        )
        let line = DailyGameRoast14803.renderLine(
            for: card,
            cardIndex: 0,
            players: [
                DailyGameRoastPlayer14803(name: "Player 3724", guesses: [20]),
                DailyGameRoastPlayer14803(name: "Sam Lee", guesses: [68]),
            ]
        )
        XCTAssertEqual(line, "Player 3724 said 20%.")
    }

    func testUnknownOrMalformedTokenFailsClosedToNil() {
        XCTAssertNil(
            DailyGameRoast14803.fillLine(
                "{n} guessed {mystery}% on this one.",
                names: ["Sam"],
                values: ["g": "75"]
            )
        )
        XCTAssertNil(
            DailyGameRoast14803.fillLine(
                "{g}% left an unclosed {brace",
                names: ["Sam"],
                values: ["g": "75"]
            )
        )
        XCTAssertNil(
            DailyGameRoast14803.fillLine(
                "{g}% left an unmatched brace}",
                names: ["Sam"],
                values: ["g": "75"]
            )
        )
    }

    func testAllServerShapedTokenLinesSubstituteWithZeroBracesRemaining() throws {
        let decoder = JSONDecoder()

        let payload = """
        {
          "day": "2025-04-15",
          "today_day": "2025-04-15",
          "is_today": true,
          "edition_code": "T1",
          "frozen_at": "2025-04-15T12:00:00Z",
          "pack": {
            "id": "2025-04-15",
            "code": "T1",
            "asOf": "Tue Apr 15, 5:00 AM PT",
            "perRound": 2,
            "steps": [
              {"name": "Easy", "how": "Above or below 50%."},
              {"name": "Medium", "how": "Pick one of four."},
              {"name": "Hard", "how": "Slide to the number. Closest wins."}
            ],
            "topics": ["Sports", "Stars", "Odd stuff"],
            "cards": [
              {"id": "e1", "kind": "side", "flavor": "side", "ours": false, "topic": "Sports", "emoji": "⚾", "extras": ["🏟️", "🧢"], "prompt": "Club A reaches 90 wins", "short": "Club A 90 wins", "context": "Season market.", "answer": 58},
              {"id": "m1", "kind": "four", "flavor": "four", "ours": false, "topic": "Stars", "emoji": "🎬", "extras": ["🎭", "🏆"], "prompt": "Title B wins top award", "short": "Title B award", "context": "Awards market.", "answer": 35, "options": [15, 35, 55, 75]},
              {"id": "h1", "kind": "chance", "flavor": "straight", "ours": false, "topic": "Sports", "emoji": "🏈", "prompt": "Team C wins division", "short": "Team C division", "context": "Division market.", "answer": 45, "roastHigh": "{g}%? {n} {is} all in against {w}% (off by {d}).", "roastLow": "{n} said {g}% and think{s} Team C fades ({w}%)."},
              {"id": "h2", "kind": "chance", "flavor": "straight", "ours": false, "topic": "Odd stuff", "emoji": "🌧️", "prompt": "Rain hits 2 inches", "short": "Rain 2 inches", "context": "Weather market.", "answer": 50, "roastHigh": "{g}% on rain — {n} {has} an umbrella budget of {d}.", "roastLow": "{n} {was} dry at {g}% against {w}%."}
            ],
            "coinTaps": [1, 0, null, null]
          }
        }
        """

        let today = try decoder.decode(DailyGameEdition12619.self, from: Data(payload.utf8))
        let sliders = today.pack.cards.filter { $0.kind == .chance }
        XCTAssertEqual(sliders.count, 2)

        for card in sliders {
            let answer = try XCTUnwrap(card.answer)
            for name in [nil, "Jordan"] as [String?] {
                let highLine = try XCTUnwrap(
                    DailyGameRoast14803.renderLine(for: card, guess: min(99, answer + 25), playerName: name),
                    "Missing high line for \(card.id)"
                )
                XCTAssertFalse(highLine.contains("{") || highLine.contains("}"), "Unfilled brace in: \(highLine)")

                let lowLine = try XCTUnwrap(
                    DailyGameRoast14803.renderLine(for: card, guess: max(1, answer - 25), playerName: name),
                    "Missing low line for \(card.id)"
                )
                XCTAssertFalse(lowLine.contains("{") || lowLine.contains("}"), "Unfilled brace in: \(lowLine)")
            }
        }
    }

    // MARK: - Row 2: Call 158 between-rounds instruction

    func testBetweenRoundsInstructionMatchesCall158ForMediumAndHard() {
        XCTAssertEqual(
            DailyGameCopy12619.nextRoundInstruction(nextStepName: "Medium", serverHow: "Pick one of four."),
            "Next round, Medium: pick one of four."
        )
        XCTAssertEqual(
            DailyGameCopy12619.nextRoundInstruction(
                nextStepName: "Hard",
                serverHow: "Slide to the number. Closest wins."
            ),
            "Next round, Hard: slide to the number. Closest wins."
        )
    }

    // MARK: - Row 3: Step strip round names never truncate at narrowest width or largest text size

    func testStepStripShowsFullRoundNamesAtNarrowWidthDefaultAndAX5() async throws {
        let editionJSON = """
        {
          "day": "2025-04-15",
          "today_day": "2025-04-15",
          "is_today": true,
          "edition_code": "T1",
          "frozen_at": "2025-04-15T12:00:00Z",
          "pack": {
            "id": "2025-04-15",
            "code": "T1",
            "asOf": "Tue Apr 15, 5:00 AM PT",
            "perRound": 5,
            "steps": [
              {"name": "Easy", "how": "Above or below 50%."},
              {"name": "Medium", "how": "Pick one of four."},
              {"name": "Hard", "how": "Slide to the number. Closest wins."}
            ],
            "topics": ["Sports"],
            "cards": [
              {"id": "e1", "kind": "side", "flavor": "side", "ours": false, "topic": "Sports", "emoji": "🏀", "prompt": "Fixture prompt", "short": "Fixture short", "context": "Fixture context", "answer": 60}
            ],
            "coinTaps": [1]
          }
        }
        """
        let edition = try JSONDecoder().decode(DailyGameEdition12619.self, from: Data(editionJSON.utf8))
        let scenes = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }
        let scene = try XCTUnwrap(scenes.first { $0.activationState == .foregroundActive } ?? scenes.first)

        for size in [DynamicTypeSize.large, DynamicTypeSize.accessibility5] {
            let suiteName = "StepStrip14803.\(UUID().uuidString)"
            let defaults = UserDefaults(suiteName: suiteName)!
            defaults.removePersistentDomain(forName: suiteName)
            defer { defaults.removePersistentDomain(forName: suiteName) }

            let tracker = DailyGameReturnPing12619(defaults: defaults, sender: nil)
            tracker.recordBetCheckAnswered()
            let store = DailyGameGroupStore12619(defaults: defaults)
            let vm = DailyGameViewModel12619(loader: { edition }, tracker: tracker, runClockLoop: false)
            await vm.load()

            let view = DailyGameView12619(vm: vm, groupStore: store)
                .environment(\.colorScheme, .light)
                .frame(width: 320, height: 680, alignment: .top)
                .background(Color.white)

            let host = hostForMeasurement(view, at: size)
            let window = UIWindow(windowScene: scene)
            window.frame = CGRect(x: 0, y: 0, width: 320, height: 680)
            window.overrideUserInterfaceStyle = .light
            window.rootViewController = host
            window.makeKeyAndVisible()
            defer {
                window.isHidden = true
                window.rootViewController = nil
            }

            host.view.frame = window.bounds
            host.view.setNeedsLayout()
            host.view.layoutIfNeeded()
            try? await Task.sleep(nanoseconds: 150_000_000)
            host.view.layoutIfNeeded()

            let format = UIGraphicsImageRendererFormat()
            format.scale = 2
            let renderer = UIGraphicsImageRenderer(size: CGSize(width: 320, height: 680), format: format)
            let image = renderer.image { _ in
                host.view.drawHierarchy(in: host.view.bounds, afterScreenUpdates: true)
            }
            guard image.cgImage != nil else {
                XCTFail("Missing snapshot image for size \(size)")
                continue
            }

            let lines = DailyGameAXTreeCall227.strings(in: host)
            let joined = lines.joined(separator: " | ")
            XCTAssertTrue(
                lines.contains { $0.contains("Easy · 1 of 1") },
                "Expected full 'Easy · 1 of 1' at \(size); AX saw: \(joined)"
            )
            XCTAssertTrue(
                lines.contains { $0.contains("Card 1: in play") },
                "Expected 'Card 1: in play' at \(size); AX saw: \(joined)"
            )
            XCTAssertTrue(
                lines.contains { $0.contains("Lock in") },
                "Expected 'Lock in' at \(size); AX saw: \(joined)"
            )
            XCTAssertFalse(
                lines.contains { $0.contains("…") || $0.contains("...") },
                "Unexpected truncation at \(size); AX saw: \(joined)"
            )
        }

        let here = URL(fileURLWithPath: #filePath)
        let viewURL = here
            .deletingLastPathComponent()
            .deletingLastPathComponent()
            .appendingPathComponent("Bain Luck/Views/DailyGameView12619.swift")
        let viewSource = try String(contentsOf: viewURL, encoding: .utf8)
        XCTAssertTrue(
            viewSource.contains("ViewThatFits(in: .horizontal)") && viewSource.contains("Text(groupStepName)"),
            "cardProgressMarksRow must wrap horizontal/stacked group step labels in ViewThatFits"
        )
        XCTAssertTrue(
            viewSource.contains(".fixedSize(horizontal: true, vertical: false)"),
            "Group step labels must use .fixedSize(horizontal: true, vertical: false) so 'Medium' never truncates"
        )
        for category in [UIContentSizeCategory.large, .accessibilityExtraExtraExtraLarge] {
            let traits = UITraitCollection(preferredContentSizeCategory: category)
            let font = UIFont.preferredFont(forTextStyle: .caption2, compatibleWith: traits)
            let mediumWidth = ("Medium" as NSString).size(withAttributes: [.font: font]).width
            XCTAssertLessThan(mediumWidth, 320 - 32, "'Medium' label must fit cleanly within 320pt narrow width at \(category)")
        }
    }

    // MARK: - 429: A Gap 3 — Two-Slider Duo (roastFlip & roastFar)

    func testDuoCardDecodesRoastFlipAndRoastFar() throws {
        let json = """
        {
          "id": "duo-decode",
          "kind": "duo",
          "flavor": "duo",
          "ours": true,
          "topic": "Sports",
          "emoji": "⚖️",
          "prompt": "Compare two synthetic club outcomes",
          "short": "Club duo",
          "context": "Synthetic two-slider fixture.",
          "parts": [
            { "label": "North FC wins title", "short": "North", "emoji": "⚽", "answer": 35 },
            { "label": "South FC wins title", "short": "South", "emoji": "⚽", "answer": 65 }
          ],
          "roastFlip": "{n} flipped the order on this pair ({d} off).",
          "roastFar": "{n} missed {part} at {g} vs {w} (off by {d})."
        }
        """
        let card = try JSONDecoder().decode(DailyGameCard12619.self, from: Data(json.utf8))
        XCTAssertEqual(card.kind, .duo)
        XCTAssertEqual(card.parts.count, 2)
        XCTAssertEqual(card.roastFlip, "{n} flipped the order on this pair ({d} off).")
        XCTAssertEqual(card.roastFar, "{n} missed {part} at {g} vs {w} (off by {d}).")
    }

    func testDuoCardEarnsLineOnZeroPointsOrMissAtLeast40AndUsesRoastFlipWhenReversed() {
        let duoCard = DailyGameCard12619(
            id: "duo-roast",
            kind: .duo,
            flavor: "duo",
            ours: true,
            topic: "Sports",
            emoji: "⚖️",
            prompt: "Compare two synthetic club outcomes",
            short: "Club duo",
            context: "Synthetic two-slider fixture.",
            parts: [
                DailyGameAnswerPart12619(label: "North FC wins title", short: "North", emoji: "⚽", percent: nil, answer: 30),
                DailyGameAnswerPart12619(label: "South FC wins title", short: "South", emoji: "⚽", percent: nil, answer: 70),
            ],
            roastFlip: "{n} had them backwards ({d} off).",
            roastFar: "{n} had {part} at {g} vs {w} ({d} off)."
        )

        // Close enough to score on both sliders (worst miss = 15 < 40) -> nil.
        XCTAssertNil(DailyGameRoast14803.renderLine(for: duoCard, guess: 45 * 101 + 85, playerName: "Sam"))

        // Part 0 exact (20 pts) + Part 1 miss = 40 (0 pts -> average 10 pts, worstMiss = 40 >= 40) -> earns roastFar on part 1.
        XCTAssertEqual(
            DailyGameRoast14803.renderLine(for: duoCard, guess: 30 * 101 + 30, playerName: "Sam"),
            "Sam had South at 30% vs 70% (40 off)."
        )

        // Zero points overall with worstMiss < 40 (misses 25 & 25 -> 0 pts each) -> earns roastFar; ties pick part 0.
        XCTAssertEqual(
            DailyGameRoast14803.renderLine(for: duoCard, guess: 5 * 101 + 45, playerName: nil),
            "You had North at 5% vs 30% (25 off)."
        )

        // Reversed order (a > b while wa < wb) while earning line -> roastFlip.
        XCTAssertEqual(
            DailyGameRoast14803.renderLine(for: duoCard, guess: 80 * 101 + 20, playerName: "Quinn"),
            "Quinn had them backwards (50 off)."
        )

        // Equal guess on both sliders (a == b) is not flipped -> roastFar on worse part.
        XCTAssertEqual(
            DailyGameRoast14803.renderLine(for: duoCard, guess: 20 * 101 + 20, playerName: "Quinn"),
            "Quinn had South at 20% vs 70% (50 off)."
        )

        // Missing roastFlip when reversed falls back to roastFar.
        let noFlipCard = DailyGameCard12619(
            id: "duo-no-flip",
            kind: .duo,
            flavor: "duo",
            ours: true,
            topic: "Sports",
            emoji: "⚖️",
            prompt: "Compare two synthetic club outcomes",
            short: "Club duo",
            context: "Synthetic two-slider fixture.",
            parts: duoCard.parts,
            roastFlip: nil,
            roastFar: duoCard.roastFar
        )
        XCTAssertEqual(
            DailyGameRoast14803.renderLine(for: noFlipCard, guess: 80 * 101 + 30, playerName: "Sam"),
            "Sam had North at 80% vs 30% (50 off)."
        )

        // Malformed unknown token in roastFlip fails closed to nil instead of falling through to roastFar.
        let brokenFlipCard = DailyGameCard12619(
            id: "duo-broken-flip",
            kind: .duo,
            flavor: "duo",
            ours: true,
            topic: "Sports",
            emoji: "⚖️",
            prompt: "Compare two synthetic club outcomes",
            short: "Club duo",
            context: "Synthetic two-slider fixture.",
            parts: duoCard.parts,
            roastFlip: "{n} flipped {unknown}.",
            roastFar: duoCard.roastFar
        )
        XCTAssertNil(DailyGameRoast14803.renderLine(for: brokenFlipCard, guess: 80 * 101 + 20, playerName: "Sam"))

        // Multi-player group duo picks the worst-missing player and emits first-word spokenName.
        let groupLine = DailyGameRoast14803.renderLine(
            for: duoCard,
            cardIndex: 0,
            players: [
                DailyGameRoastPlayer14803(name: "Sam Lee", guesses: [40 * 101 + 80]),
                DailyGameRoastPlayer14803(name: "Alex Chen", guesses: [80 * 101 + 20]),
            ]
        )
        XCTAssertEqual(groupLine, "Alex had them backwards (50 off).")
    }

    // MARK: - 429: A Gap 2 — Exact Hits & Count Cards

    func testExactHitCalloutRotatesThreeLinesAndFormatsChancePercentVsRawCount() {
        let chanceCard = DailyGameCard12619(
            id: "chance-exact",
            kind: .chance,
            flavor: "straight",
            topic: "Sports",
            emoji: "🏈",
            prompt: "Team wins division",
            short: "Team wins division",
            context: "Division title chance.",
            answer: 60,
            roastHigh: "{n} high",
            roastLow: "{n} low"
        )
        XCTAssertEqual(
            DailyGameRoast14803.renderLine(for: chanceCard, cardIndex: 0, guess: 60, playerName: "Sam"),
            "Sam said 60%. The world says 60%. Either Sam is a genius or Sam is the world."
        )
        XCTAssertEqual(
            DailyGameRoast14803.renderLine(for: chanceCard, cardIndex: 1, guess: 60, playerName: nil),
            "Dead on at 60%. You have clearly played this before."
        )
        XCTAssertEqual(
            DailyGameRoast14803.renderLine(for: chanceCard, cardIndex: 2, guess: 60, playerName: "Quinn"),
            "Quinn matched the world to the point. Check Quinn for notes."
        )

        let countCard = DailyGameCard12619(
            id: "count-exact",
            kind: .count,
            flavor: "count",
            topic: "Weather",
            emoji: "🌧️",
            prompt: "How many rainy days",
            short: "Rainy days",
            context: "Weekly rain count.",
            answer: 6,
            maxCount: 20,
            stepPenalty: 4,
            roastHigh: "{n} guessed {g} vs {w}",
            roastLow: "{n} guessed {g} vs {w}"
        )
        XCTAssertEqual(
            DailyGameRoast14803.renderLine(for: countCard, cardIndex: 1, guess: 6, playerName: "Sam"),
            "Dead on at 6. Sam has clearly played this before."
        )
        XCTAssertEqual(
            DailyGameRoast14803.renderLine(for: countCard, cardIndex: 0, guess: 6, playerName: nil),
            "You said 6. The world says 6. Either you are a genius or you are the world."
        )
    }

    func testCountCardFiresFarRoastOnlyWhenZeroPointsAndTapCardNeverEarnsLine() {
        let countCard = DailyGameCard12619(
            id: "count-far",
            kind: .count,
            flavor: "count",
            topic: "Sports",
            emoji: "⚾",
            prompt: "How many doubles",
            short: "Doubles hit",
            context: "Game doubles count.",
            answer: 4,
            maxCount: 20,
            stepPenalty: 4,
            roastHigh: "{n} said {g} against {w} (off by {d}).",
            roastLow: "{n} went under at {g} vs {w} (short by {d})."
        )
        // stepPenalty = 4, miss = 4 -> 20 - 16 = 4 pts (partial score) -> quiet nil.
        XCTAssertNil(DailyGameRoast14803.renderLine(for: countCard, cardIndex: 3, guess: 8, playerName: "Sam"))

        // miss = 5 -> 20 - 20 = 0 pts -> earns roastHigh.
        XCTAssertEqual(
            DailyGameRoast14803.renderLine(for: countCard, cardIndex: 3, guess: 9, playerName: "Sam"),
            "Sam said 9 against 4 (off by 5)."
        )
        // miss = 4 under (`guess = 0`) -> 20 - 16 = 4 pts -> quiet; stepPenalty = 5, guess = 0 -> 0 pts -> roastLow.
        let strictCountCard = DailyGameCard12619(
            id: "count-strict",
            kind: .count,
            flavor: "count",
            topic: "Sports",
            emoji: "⚾",
            prompt: "How many doubles",
            short: "Doubles hit",
            context: "Strict step count.",
            answer: 5,
            maxCount: 20,
            stepPenalty: 5,
            roastHigh: "{n} high {g}",
            roastLow: "{n} went under at {g} vs {w} (short by {d})."
        )
        XCTAssertEqual(
            DailyGameRoast14803.renderLine(for: strictCountCard, cardIndex: 4, guess: 1, playerName: "Quinn"),
            "Quinn went under at 1 vs 5 (short by 4)."
        )

        let tapCard = DailyGameCard12619(
            id: "tap-no-line",
            kind: .side,
            flavor: "side",
            topic: "Sports",
            emoji: "🏀",
            prompt: "Tap card",
            short: "Tap card",
            context: "Two-way tap.",
            answer: 1,
            roastHigh: "Should not print",
            roastLow: "Should not print"
        )
        XCTAssertNil(DailyGameRoast14803.renderLine(for: tapCard, cardIndex: 0, guess: 1, playerName: "Sam"))
    }

    func testGroupExactHitFiresUnlessChanceHowlerMissesByAtLeast30AndSupportsCountCards() {
        let chanceCard = DailyGameCard12619(
            id: "chance-group-exact",
            kind: .chance,
            flavor: "straight",
            topic: "Sports",
            emoji: "🏈",
            prompt: "Club reaches final",
            short: "Club final",
            context: "Synthetic tournament odds.",
            answer: 40,
            roastHigh: "{n} reached {g}% against {w}% ({d} off).",
            roastLow: "{n} dropped to {g}% against {w}%."
        )

        // Exact hit fires when worst other miss is < 30 (65 - 40 = 25).
        let withSmallMiss = DailyGameRoast14803.renderLine(
            for: chanceCard,
            cardIndex: 1,
            players: [
                DailyGameRoastPlayer14803(name: "Sam Lee", guesses: [0, 40]),
                DailyGameRoastPlayer14803(name: "Alex Chen", guesses: [0, 65]),
            ]
        )
        XCTAssertEqual(withSmallMiss, "Dead on at 40%. Sam has clearly played this before.")

        // Exact hit is suppressed on `.chance` when another player missed by >= 30 (70 - 40 = 30), falling back to far line.
        let withHowler = DailyGameRoast14803.renderLine(
            for: chanceCard,
            cardIndex: 1,
            players: [
                DailyGameRoastPlayer14803(name: "Sam Lee", guesses: [0, 40]),
                DailyGameRoastPlayer14803(name: "Alex Chen", guesses: [0, 70]),
            ]
        )
        XCTAssertEqual(withHowler, "Alex reached 70% against 40% (30 off).")

        // `.count` card exact hit is NOT suppressed by a large miss (roast.ts checks `card.kind === "chance" && worst >= 30`).
        let countCard = DailyGameCard12619(
            id: "count-group-exact",
            kind: .count,
            flavor: "count",
            topic: "Weather",
            emoji: "🌧️",
            prompt: "How many clear days",
            short: "Clear days",
            context: "Weekly forecast.",
            answer: 3,
            maxCount: 40,
            stepPenalty: 1,
            roastHigh: "{n} guessed {g} vs {w}.",
            roastLow: "{n} guessed {g} vs {w}."
        )
        let countExact = DailyGameRoast14803.renderLine(
            for: countCard,
            cardIndex: 2,
            players: [
                DailyGameRoastPlayer14803(name: "Sam Lee", guesses: [0, 0, 3]),
                DailyGameRoastPlayer14803(name: "Alex Chen", guesses: [0, 0, 38]),
            ]
        )
        XCTAssertEqual(countExact, "Sam matched the world to the point. Check Sam for notes.")
    }
}
