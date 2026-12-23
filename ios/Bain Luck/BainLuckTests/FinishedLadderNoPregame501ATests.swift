import SwiftUI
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

    @MainActor
    func testBeforeAndDuringLaddersWithNilPregameKeepNormalLayout() {
        let collapsedCard = NBALadderCard9483(
            family: .total,
            phase: .after,
            points: [
                makePoint(key: "o:1", x: 204.5, label: "Over 204.5", chance: nil, result: true),
                makePoint(key: "o:2", x: 206.5, label: "Over 206.5", chance: nil, result: false),
            ],
            actual: 205,
            forecast: nil,
            awayShort: "Warriors",
            homeShort: "Clippers"
        )
        let collapsedHeight = measuredHeight(of: NBALadderCardView9483(
            card: collapsedCard, awayColor: .blue, homeColor: .red, state: NFLCardDeckState9483()
        ))

        for phase in [NBALadderCard9483.Phase.before, .during] {
            let card = NBALadderCard9483(
                family: .total,
                phase: phase,
                points: [
                    makePoint(key: "o:1", x: 204.5, label: "Over 204.5", chance: nil, result: phase == .during ? true : nil),
                    makePoint(key: "o:2", x: 206.5, label: "Over 206.5", chance: nil, result: nil),
                ],
                actual: phase == .during ? 98 : nil,
                forecast: nil,
                awayShort: "Warriors",
                homeShort: "Clippers"
            )
            XCTAssertFalse(card.isFinishedWithoutPregame, "\(phase) ladder must not collapse")
            XCTAssertNil(card.finishedResultSummary, "\(phase) ladder must not produce collapsed summary")
            let height = measuredHeight(of: NBALadderCardView9483(
                card: card, awayColor: .blue, homeColor: .red, state: NFLCardDeckState9483()
            ))
            XCTAssertGreaterThan(
                height, collapsedHeight + 80,
                "\(phase) ladder with nil pregame must draw full chart view rather than one-line result"
            )
        }
    }

    func testSingularUnitsForOneRunOneGameAndOneGoal() {
        let cases: [(unit: String, singular: String, plural: String, line: String, result: Bool, spoken: String)] = [
            ("runs", "1 run", "2 runs", "Over 7.5", false, "did not happen"),
            ("games", "1 game", "2 games", "Over 0.5", true, "happened"),
            ("goals", "1 goal", "2 goals", "Over 0.5", true, "happened"),
        ]
        for entry in cases {
            let singularCard = NBALadderCard9483(
                family: .total,
                phase: .after,
                points: [makePoint(key: "o:1", x: 7.5, label: entry.line, chance: nil, result: entry.result)],
                actual: 1,
                forecast: nil,
                awayShort: "Away",
                homeShort: "Home",
                unit: entry.unit
            )
            let mark = entry.result ? "✓" : "✗"
            XCTAssertEqual(singularCard.finishedResultSummary?.text, "Final: \(entry.singular) · \(mark) \(entry.line)")
            XCTAssertEqual(
                singularCard.finishedResultSummary?.accessibilityLabel,
                "Final: \(entry.singular), \(entry.line) \(entry.spoken)"
            )

            let pluralCard = NBALadderCard9483(
                family: .total,
                phase: .after,
                points: [makePoint(key: "o:1", x: 7.5, label: entry.line, chance: nil, result: entry.result)],
                actual: 2,
                forecast: nil,
                awayShort: "Away",
                homeShort: "Home",
                unit: entry.unit
            )
            XCTAssertEqual(pluralCard.finishedResultSummary?.text, "Final: \(entry.plural) · \(mark) \(entry.line)")
        }
    }

    @MainActor
    private func measuredHeight<V: View>(of view: V) -> CGFloat {
        let host = hostForMeasurement(view.frame(width: 358), at: .large)
        host.view.setNeedsLayout()
        host.view.layoutIfNeeded()
        return host.sizeThatFits(in: CGSize(width: 358, height: CGFloat.greatestFiniteMagnitude)).height
    }
}
