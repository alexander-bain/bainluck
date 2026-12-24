import Foundation
import SwiftUI
import UIKit
import XCTest
@testable import Bain_Luck

/// Scratch only, never merged: the season markets under a game for #16562.
@MainActor
final class RunnerPic16562Tests: XCTestCase {
    func testDrawsTheRelatedMarkets() async throws {
        for side in ["before", "now"] {
            let given = try RunnerGiven1224.answer("16562_\(side)")
            for game in ["coming", "finished"] {
                let readers = try XCTUnwrap(given[game] as? [String: Any], game)
                for reader in ["first", "next"] {
                    let related = try RunnerGiven1224.read(RelatedFuturesResponse.self, readers[reader])
                    let screen = NavigationStack {
                        ScrollView {
                            RelatedFuturesView(
                                eventId: related.eventId,
                                awayTeamColor: Color(hex: "#B5471F"),
                                homeTeamColor: Color(hex: "#1E4E8C"),
                                awayTeam: related.awayTeam,
                                homeTeam: related.homeTeam,
                                sportKey: "icehockey_nhl",
                                preloadedData: related
                            )
                            .padding(16)
                        }
                        .background(DS.surface)
                        .navigationDestination(for: Route.self) { _ in EmptyView() }
                        .toolbar(.hidden, for: .navigationBar)
                    }
                    let shot = RunnerShot1224(screen, height: 1100)
                    await shot.wait(0.8)
                    try shot.save("16562-\(game)-\(reader)-reader-\(side)")
                    shot.close()
                }
            }
        }
    }
}
