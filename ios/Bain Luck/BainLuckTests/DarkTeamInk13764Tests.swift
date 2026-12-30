import SwiftUI
import XCTest
@testable import Bain_Luck

/// #13764: in dark appearance these screens still measured a team's colour against a white card,
/// so a navy team's chart line, big number and badge were drawn almost black on a dark card.
///
/// Every check is on the resolved hex. The words are on the screen either way; only the pixels
/// were wrong.
@MainActor
final class DarkTeamInk13764Tests: XCTestCase {
    private typealias C = TeamTextContrast

    /// Navy, dark green and near-black: fine on white, under 1.5:1 on a dark card.
    private let darkTeams = ["#0B2239", "#0F3D2E", "#101010"]

    private func darkRatio(_ hex: String) -> Double {
        C.contrast(hex, againstSurfaceLuminance: C.darkSurfaceLuminance) ?? 0
    }

    func testAChartLineAndItsNumberAreReadableOnADarkCard() {
        for team in darkTeams {
            XCTAssertLessThan(darkRatio(team), 1.5, "\(team) is only a case if it is nearly invisible as stored")
            let line = EvolutionOutcomeColour.markHex(team, index: 0, colorScheme: .dark)
            XCTAssertGreaterThanOrEqual(darkRatio(line), C.darkTextMinimumRatio, "\(team) drew \(line)")
            XCTAssertEqual(EvolutionOutcomeColour.markHex(team, index: 0), team, "light appearance changed")
        }
        for index in EvolutionOutcomeColour.paletteHexes.indices {
            let line = EvolutionOutcomeColour.markHex(nil, index: index, colorScheme: .dark)
            XCTAssertGreaterThanOrEqual(darkRatio(line), C.darkTextMinimumRatio, "slot \(index) drew \(line)")
        }
    }

    /// These two badges print white letters on the team's colour, so the colour has to stand off the
    /// dark card and still carry white letters.
    func testABadgeStandsOffADarkCardAndKeepsItsWhiteLetters() {
        for team in darkTeams + ["#FDB927", "#FFFFFF"] {
            for hex in [
                LadderCardTeamColour.badgeHex(team, colorScheme: .dark),
                TeamDetailTeamColour.logoTileHex(team, colorScheme: .dark),
            ] {
                XCTAssertGreaterThanOrEqual(darkRatio(hex), C.minimumRatio, "\(team) drew \(hex): lost in the card")
                XCTAssertTrue(C.readableOnCard(hex), "\(team) drew \(hex): white letters are lost on it")
            }
        }
        XCTAssertEqual(LadderCardTeamColour.badgeHex("#0B2239"), "#0B2239", "light appearance changed")
        XCTAssertEqual(TeamDetailTeamColour.logoTileHex("#0B2239"), "#0B2239", "light appearance changed")
    }

    func testTheGuessCardsBigNumberIsReadableOnADarkCard() throws {
        let json = """
        {
          "id": 13764,
          "sport": "soccer_epl",
          "home_team": "Harbor Town",
          "away_team": "Ridge Rovers",
          "home_team_data": { "primary_color": "#0B2239" },
          "away_team_data": { "primary_color": "#EF2F24" }
        }
        """
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        let event = try decoder.decode(FeedEventData.self, from: Data(json.utf8))
        let number = GuessCardTeamTextColour.homeHex(event, colorScheme: .dark)
        XCTAssertGreaterThanOrEqual(darkRatio(number), C.darkTextMinimumRatio, "the number drew \(number)")
        XCTAssertEqual(GuessCardTeamTextColour.homeHex(event), "#0B2239", "light appearance changed")
    }
}
