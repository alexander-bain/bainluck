import XCTest
@testable import Bain_Luck

/// 501: A — on a finished game, a ladder card with no pregame chance on any line
/// collapses to one line with the result and no chart; a card that has any
/// pregame chance keeps its full picture.
final class FinishedLadderNoPregame501ATests: XCTestCase {

    private func makePoint(
        key: String,
        x: Double,
        label: String,
        chance: Double? = nil,
        result: Bool? = true
    ) -> NBALadderCard9483.Point {
        NBALadderCard9483.Point(
            optionKey: key,
            x: x,
            label: label,
            side: .game,
            chance: chance,
            now: nil,
            observedAt: nil,
            result: result,
            detail: .init(
                label: label,
                marketName: "Totals",
                source: "kalshi",
                quoted: nil,
                observedAt: nil,
                baseline: chance,
                baselineObservedAt: nil,
                result: result
            )
        )
    }

    func testFinishedTotalLadderWithNoPregameChanceCollapsesToOneResultLine() {
        let card = NBALadderCard9483(
            family: .total,
            phase: .after,
            points: [
                makePoint(key: "o:1", x: 204.5, label: "Over 204.5", chance: nil, result: true),
                makePoint(key: "o:2", x: 206.5, label: "Over 206.5", chance: nil, result: false),
            ],
            actual: 205,
            forecast: 208.5,
            awayShort: "Warriors",
            homeShort: "Clippers"
        )
        XCTAssertTrue(card.isFinishedWithoutPregame)
        let summary = card.finishedResultSummary
        XCTAssertEqual(summary?.text, "Final: 205 points · ✓ Over 204.5")
        XCTAssertEqual(summary?.accessibilityLabel, "Final: 205 points, Over 204.5 happened")
    }

    func testFinishedMarginLadderWithNoPregameChanceCollapsesToOneResultLine() {
        let card = NBALadderCard9483(
            family: .margin,
            phase: .after,
            points: [
                makePoint(key: "m:1", x: 2.5, label: "Clippers by 2.5+", chance: nil, result: true),
                makePoint(key: "m:2", x: 4.5, label: "Clippers by 4.5+", chance: nil, result: false),
            ],
            actual: 3,
            forecast: nil,
            awayShort: "Warriors",
            homeShort: "Clippers"
        )
        XCTAssertTrue(card.isFinishedWithoutPregame)
        let summary = card.finishedResultSummary
        XCTAssertEqual(summary?.text, "Final: Clippers by 3 · ✓ Clippers by 2.5+")
        XCTAssertEqual(summary?.accessibilityLabel, "Final: Clippers by 3, Clippers by 2.5+ happened")
    }

    func testFinishedLadderWithAnyPregameChanceKeepsItsChart() {
        let card = NBALadderCard9483(
            family: .total,
            phase: .after,
            points: [
                makePoint(key: "o:1", x: 204.5, label: "Over 204.5", chance: nil, result: true),
                makePoint(key: "o:2", x: 206.5, label: "Over 206.5", chance: 0.61, result: false),
            ],
            actual: 205,
            forecast: 208.5,
            awayShort: "Warriors",
            homeShort: "Clippers"
        )
        XCTAssertFalse(card.isFinishedWithoutPregame)
        XCTAssertNil(card.finishedResultSummary)
    }

    func testBeforeAndDuringLaddersWithNilPregameKeepNormalLayout() {
        for phase in [NBALadderCard9483.Phase.before, .during] {
            let card = NBALadderCard9483(
                family: .total,
                phase: phase,
                points: [makePoint(key: "o:1", x: 204.5, label: "Over 204.5", chance: nil, result: nil)],
                actual: phase == .during ? 98 : nil,
                forecast: nil,
                awayShort: "Warriors",
                homeShort: "Clippers"
            )
            XCTAssertFalse(card.isFinishedWithoutPregame)
            XCTAssertNil(card.finishedResultSummary)
        }
    }
}
