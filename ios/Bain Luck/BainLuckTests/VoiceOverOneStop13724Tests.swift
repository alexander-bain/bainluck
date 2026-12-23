import XCTest
@testable import Bain_Luck

/// #13724 and #13726: the words VoiceOver says for a first-run set and for a My Stuff heading.
@MainActor
final class VoiceOverOneStop13724Tests: XCTestCase {
    private func choice(_ card: MachineryCardContract, paired: PairedMetricSet? = nil) -> FirstRunSetChoice364A {
        FirstRunSetChoice364A(
            slug: card.slug,
            bundleTitle: card.title,
            category: "sample",
            imageUrl: nil,
            machineryCard: card,
            pairedMetricSet: paired,
            leadPercent: 40
        )
    }

    func testAFirstRunSetSaysItsNameBeforeItsRows() {
        let race = MachineryCardContract(
            slug: "harbor-cup",
            formId: .contenderSpotlight,
            kicker: "Sailing",
            title: "Harbor Cup winner",
            subtitle: "Twelve boats",
            outcomeRows: [
                MachineryOutcomeVisual(outcomeId: 1, name: "Blue Heron", probability: 0.41, renderedPercent: 41),
                MachineryOutcomeVisual(outcomeId: 2, name: "Red Kite", probability: 0.22, renderedPercent: 22),
            ]
        )
        XCTAssertEqual(
            choice(race).spokenSummary13724,
            "Harbor Cup winner. Twelve boats. Blue Heron 41 percent. Red Kite 22 percent"
        )

        let slate = MachineryCardContract(
            slug: "friday-matches",
            formId: .matchupSlate,
            kicker: "Soccer",
            title: "Friday matches",
            eventRows: [
                MachineryEventVisualItem(eventId: 7, awayShort: "Harbor", homeShort: "Ridge", awayPct: 45, homePct: 55),
            ]
        )
        XCTAssertEqual(
            choice(slate).spokenSummary13724,
            "Friday matches. Harbor at Ridge, 45 percent to 55 percent"
        )
    }

    func testAPairedFirstRunSetSaysTheRowsItDraws() {
        let card = MachineryCardContract(
            slug: "harbor-hopes",
            formId: .pairedStageBars,
            kicker: "Sailing",
            title: "Harbor hopes"
        )
        let paired = PairedMetricSet(
            setId: "harbor-hopes",
            category: "sailing",
            kicker: "Sailing",
            title: "Harbor hopes",
            subtitle: "Final and trophy",
            stage1Label: "Final",
            stage2Label: "Trophy",
            stage1SettledYesLabel: "In",
            stage1SettledNoLabel: "Out",
            entries: [
                PairedSubjectEntry(
                    subjectKey: "ridge", subject: "Ridge", detail: "",
                    stage1MarketId: 1, stage1Probability: 0.6,
                    stage2MarketId: 2, stage2Probability: 0.3
                ),
            ]
        )
        XCTAssertEqual(
            choice(card, paired: paired).spokenSummary13724,
            "Harbor hopes. Final and trophy. Ridge, Trophy: 30 percent"
        )
    }

    func testAMyStuffHeadingSaysWhatItsNumberCounts() {
        XCTAssertEqual(MyStuffLandingView295A.spokenSectionHeader13726(title: "Live now", count: 3), "Live now, 3 items")
        XCTAssertEqual(MyStuffLandingView295A.spokenSectionHeader13726(title: "Pinned", count: 1), "Pinned, 1 item")
        XCTAssertEqual(MyStuffLandingView295A.spokenSectionHeader13726(title: "From Discover", count: nil), "From Discover")
    }
}
