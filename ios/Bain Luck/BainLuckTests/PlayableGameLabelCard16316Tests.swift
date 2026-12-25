import SwiftUI
import UIKit
import XCTest
@testable import Bain_Luck

/// #16316: a saved Game card in the grading inbox plays like the game. No chance is on screen
/// before a guess or a peek, every choice can be reached, and a card saved without chances draws.
@MainActor
final class PlayableGameLabelCard16316Tests: XCTestCase {

    private func card(
        rows: String, layout: String = "rows", footer: String? = nil, source: String = "guess"
    ) throws -> UnifiedCardPayload14562 {
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        let note = footer.map { "\"\($0)\"" } ?? "null"
        return try decoder.decode(UnifiedCardPayload14562.self, from: Data("""
        {
          "title": "Pick the favorite", "headline": "Who wins the made-up cup?", "source": "\(source)",
          "category": "Soccer", "date_line": "2020-07-26", "layout": "\(layout)",
          "preview_rows": [\(rows)], "footer_note": \(note)
        }
        """.utf8))
    }

    private let fourTeams = """
    {"label": "Aqua", "percent": 21}, {"label": "Birch", "percent": 37},
    {"label": "Cedar", "percent": 37}, {"label": "Dune", "percent": 5}
    """

    // MARK: - What each saved shape asks

    func testEachSavedShapeGetsItsOwnWayToPlay() throws {
        let side = SavedGameCard16316(try card(rows: """
        {"label": "What the player does", "display_value": "Higher or lower than 50%"}, {"label": "The answer", "percent": 50}
        """))
        XCTAssertEqual(side.mode, .side)
        XCTAssertEqual(side.verdict(for: .below), .right, "exactly 50% counts as Below, as in the game")
        XCTAssertEqual(side.verdict(for: .above), .missed)
        XCTAssertEqual(side.revealRows.map(\.label), ["The world says"])

        let four = SavedGameCard16316(try card(rows: """
        {"label": "What the player does", "display_value": "12% · 30% · 55% · 81%"}, {"label": "The answer", "percent": 30}
        """))
        XCTAssertEqual(four.mode, .four)
        XCTAssertEqual(four.numbers, [12, 30, 55, 81])
        XCTAssertEqual(four.verdict(for: .option(1)), .right)
        XCTAssertEqual(four.verdict(for: .option(3)), .missed)

        let chance = SavedGameCard16316(try card(rows: """
        {"label": "What the player does", "display_value": "Slide 0–100%"}, {"label": "The answer", "percent": 62}
        """))
        XCTAssertEqual(chance.mode, .chance)
        XCTAssertEqual(chance.verdict(for: .number(50)), .off(12))

        let leader = SavedGameCard16316(try card(rows: fourTeams))
        XCTAssertEqual(leader.mode, .leader)
        XCTAssertEqual(leader.verdict(for: .option(1)), .right, "the first of two equal favorites wins the tie")
        XCTAssertEqual(leader.verdict(for: .option(2)), .missed)
        XCTAssertEqual(leader.revealRows.map(\.label), ["Birch", "Cedar", "Aqua", "Dune"])

        let two = #"{"label": "Yes", "percent": 40}, {"label": "No", "percent": 60}"#
        XCTAssertEqual(SavedGameCard16316(try card(rows: two)).mode, .versus)
        let binary = SavedGameCard16316(try card(rows: two, layout: "binary"))
        XCTAssertEqual(binary.mode, .binary)
        XCTAssertEqual(binary.revealRows.map(\.label), ["Yes", "No"], "two sides keep the order they were saved in")
    }

    func testACardSavedWithoutChancesHasNoVerdictToGive() throws {
        let draft = SavedGameCard16316(try card(rows: """
        {"label": "Aqua", "display_value": "Unresolved option"}, {"label": "Birch", "display_value": "Unresolved option"}
        """))
        XCTAssertEqual(draft.mode, .versus)
        XCTAssertNil(draft.verdict(for: .option(0)))
        XCTAssertEqual(draft.revealRows.map(\.words), ["Unresolved option", "Unresolved option"])

        let bare = SavedGameCard16316(try card(rows: ""))
        XCTAssertEqual(bare.mode, .plain)
        XCTAssertFalse(bare.hasReveal)
    }

    func testADiscoverDateSaysResolvesOnce() {
        XCTAssertEqual(DiscoverLabelCard16316.dateWords("Jul 26, 2020"), "Resolves Jul 26, 2020")
        XCTAssertEqual(DiscoverLabelCard16316.dateWords("Resolves Jul 26, 2020"), "Resolves Jul 26, 2020")
        XCTAssertEqual(DiscoverLabelCard16316.dateWords("Final"), "Final")
        XCTAssertEqual(DiscoverLabelCard16316.dateWords(""), "")
    }

    // MARK: - On screen

    private func show(
        _ card: UnifiedCardPayload14562, kind: String = "keep_fix_drop"
    ) -> (host: UIViewController, window: UIWindow) {
        DailyGameAXTreeCall227.ensureAutomationEnabled()
        let view = UnifiedLabelCard14562(kind: kind, prompt: "Great, keep, fix, or drop?", card: card)
            .padding(16)
        let host = hostForMeasurement(view)
        let frame = CGRect(x: 0, y: 0, width: 390, height: 844)
        let scene = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first
        let window: UIWindow = scene.map { UIWindow(windowScene: $0) } ?? UIWindow(frame: frame)
        window.frame = frame
        window.rootViewController = host
        window.makeKeyAndVisible()
        settle(host)
        return (host, window)
    }

    private func settle(_ host: UIViewController) {
        host.view.setNeedsLayout()
        host.view.layoutIfNeeded()
        RunLoop.current.run(until: Date().addingTimeInterval(0.2))
    }

    /// The tests below look a button up by its identifier. That must find it while it is drawn, and
    /// must find nothing when it is not.
    func testAButtonIsFoundByItsIdentifierOnlyWhileItIsDrawn() {
        struct Page: View {
            let hasButton: Bool
            var body: some View {
                VStack {
                    Text("Made-up card")
                    if hasButton { Button("Open it") {}.accessibilityIdentifier("made-up-button-16314") }
                }
            }
        }
        for hasButton in [true, false] {
            let host = hostForMeasurement(Page(hasButton: hasButton))
            let frame = CGRect(x: 0, y: 0, width: 390, height: 400)
            let scene = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first
            let window: UIWindow = scene.map { UIWindow(windowScene: $0) } ?? UIWindow(frame: frame)
            window.frame = frame
            window.rootViewController = host
            window.makeKeyAndVisible()
            settle(host)
            defer { window.isHidden = true }
            let words = DailyGameAXTreeCall227.text(in: host)
            XCTAssertTrue(words.contains("Made-up card"), words)
            let found = DailyGameAXTreeCall227.element(identifiedBy: "made-up-button-16314", in: host)
            XCTAssertEqual(found != nil, hasButton, words)
            XCTAssertNil(DailyGameAXTreeCall227.element(identifiedBy: "made-up-other-16314", in: host), words)
        }
    }

    func testNoChanceIsOnScreenUntilAGuessAndEveryChoiceCanBeReached() throws {
        for kind in ["keep_fix_drop", "assigned_card"] { try playFourTeams(kind: kind) }
    }

    private func playFourTeams(kind: String) throws {
        let shown = show(try card(rows: fourTeams, footer: "Birch won it last time."), kind: kind)
        defer { shown.window.isHidden = true }

        let before = DailyGameAXTreeCall227.text(in: shown.host)
        XCTAssertFalse(before.contains("%"), "a chance is on screen before a guess: \(before)")
        XCTAssertFalse(before.contains("Birch won it last time."), "the reveal is on screen before a guess: \(before)")
        XCTAssertTrue(before.contains("Peek reveal"), before)
        for index in 0..<4 {
            XCTAssertNotNil(
                DailyGameAXTreeCall227.element(identifiedBy: "label-game-choice-\(index)-16316", in: shown.host),
                "choice \(index) cannot be reached: \(before)"
            )
        }

        let pick = try XCTUnwrap(
            DailyGameAXTreeCall227.element(identifiedBy: "label-game-choice-1-16316", in: shown.host)
        )
        XCTAssertTrue(pick.accessibilityActivate())
        settle(shown.host)
        let after = DailyGameAXTreeCall227.text(in: shown.host)
        for expected in ["Got it right", "37%", "21%", "5%", "Birch won it last time.", "Hide reveal"] {
            XCTAssertTrue(after.contains(expected), "missing \(expected): \(after)")
        }
    }

    func testAPeekShowsTheChancesWithoutAVerdict() throws {
        let shown = show(try card(rows: fourTeams))
        defer { shown.window.isHidden = true }
        let peek = try XCTUnwrap(
            DailyGameAXTreeCall227.element(identifiedBy: "label-game-peek-16316", in: shown.host)
        )
        XCTAssertTrue(peek.accessibilityActivate())
        settle(shown.host)
        let after = DailyGameAXTreeCall227.text(in: shown.host)
        XCTAssertTrue(after.contains("37%"), after)
        XCTAssertFalse(after.contains("Got it right") || after.contains("Missed"), after)
    }

    func testACardSavedWithoutChancesStillDrawsItsWords() throws {
        let shown = show(try card(rows: ""))
        defer { shown.window.isHidden = true }
        let words = DailyGameAXTreeCall227.text(in: shown.host)
        XCTAssertTrue(words.contains("Who wins the made-up cup?"), words)
        XCTAssertFalse(words.contains("Peek reveal"), "there is nothing to peek at: \(words)")
    }

    func testASavedDiscoverCardShowsItsOwnChancesAtOnce() throws {
        for kind in ["keep_fix_drop", "assigned_card"] {
            let shown = show(try card(rows: fourTeams, source: "discover"), kind: kind)
            defer { shown.window.isHidden = true }
            let words = DailyGameAXTreeCall227.text(in: shown.host)
            for expected in ["Who wins the made-up cup?", "Resolves Jul 26, 2020", "Birch", "37%"] {
                XCTAssertTrue(words.contains(expected), "\(kind) is missing \(expected): \(words)")
            }
            XCTAssertFalse(words.contains("Peek reveal"), words)
        }
    }

    /// Another kind of task keeps its own layout, whatever the card is called.
    func testAComparisonOrAClaimIsNotTurnedIntoAGame() throws {
        for kind in ["compare_pair", "claim_truth"] {
            let shown = show(try card(rows: fourTeams), kind: kind)
            defer { shown.window.isHidden = true }
            XCTAssertNil(DailyGameAXTreeCall227.element(identifiedBy: "label-game-choice-0-16316", in: shown.host), kind)
        }
    }
}
