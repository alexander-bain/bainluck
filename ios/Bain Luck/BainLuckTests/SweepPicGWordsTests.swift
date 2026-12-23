import Foundation
import SwiftUI
import UIKit
import XCTest
@testable import Bain_Luck

/// Scratch only, never merged: places that print the words and clock times that changed.
@MainActor
final class SweepPicGWordsTests: XCTestCase {
    private func event(_ json: String) throws -> FeedEventData {
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        return try decoder.decode(FeedEventData.self, from: Data(json.utf8))
    }

    func testEndOfDiscoverAndTheSourceSheet() throws {
        let mark = SourceMark(
            state: .blend,
            sources: [
                SourceMark.Source(key: "kalshi", name: "Kalshi", probability: 0.61, observedAt: nil),
                SourceMark.Source(key: "polymarket", name: "Polymarket", probability: 0.63, observedAt: nil),
            ],
            settled: nil,
            method: nil,
            settlementNote: nil
        )
        let shot = SweepShot1223(
            VStack(spacing: 0) {
                SourceMarkSheet(mark: mark, number: 0.62, renderedPercent: 62, subject: "Harbor City Comets")
                    .frame(height: 470)
                Divider()
                NativeFeedEndCard(onRefresh: {}, phase: .refreshed)
                Spacer(minLength: 0)
            }
            .background(DS.surface),
            height: 760
        )
        try shot.save("words-source-sheet-and-end-of-discover")
        try SweepShot1223.saveText(shot.spokenStops(), "words-source-sheet-and-end-of-discover-spoken")
        shot.close()
    }

    func testMyStuffWithTimesAndTheTeamsNotice() throws {
        let suite = "SweepPicG.\(UUID().uuidString)"
        let defaults = try XCTUnwrap(UserDefaults(suiteName: suite))
        defer { defaults.removePersistentDomain(forName: suite) }
        let iso = ISO8601DateFormatter()
        var calendar = Calendar(identifier: .gregorian)
        calendar.timeZone = TimeZone.current
        let tomorrow = calendar.startOfDay(for: Date()).addingTimeInterval(86_400 + 19 * 3600)
        let nextWeek = tomorrow.addingTimeInterval(8 * 86_400)
        func game(_ id: Int, _ away: String, _ home: String, _ start: Date) throws -> FeedEventData {
            try event("""
            {
              "id": \(id), "sport": "basketball_nba", "sport_name": "NBA",
              "away_team": "\(away)", "home_team": "\(home)",
              "commence_time": "\(iso.string(from: start))", "status": "scheduled",
              "away_team_data": {"team_id": \(id + 1), "slug": "away-\(id)", "abbreviation": "AWY", "primary_color": "#0A5C8F"},
              "home_team_data": {"team_id": \(id + 2), "slug": "home-\(id)", "abbreviation": "HOM", "primary_color": "#1D6B3A"},
              "current_odds": {"away_probability": 0.54, "home_probability": 0.46, "projected_away_score": 114.2, "projected_home_score": 111.8, "bookmaker_count": 21}
            }
            """)
        }
        let snapshot = MyStuffLandingViewModel295A.PreloadedSnapshot(
            nextEvents: [
                (try game(9158300, "Harbor City Comets", "Lakeside Gulls", tomorrow), false),
                (try game(9158310, "Cedar Valley Owls", "Harbor City Comets", nextWeek), false),
            ],
            teamFuturesFailed: true
        )
        let follow = FollowManager295A(defaults: defaults)
        _ = follow.toggle(.team(slug: "harbor-city-comets", teamId: 99002, name: "Harbor City Comets", sportKey: "basketball_nba"))
        let shot = SweepShot1223(
            NavigationStack {
                MyStuffLandingView295A(
                    landingVM: MyStuffLandingViewModel295A(preloaded: snapshot),
                    path: .constant(NavigationPath()),
                    onOpenDiscover: {},
                    onManagePins: {},
                    onRefresh: {}
                )
                .navigationTitle("My Stuff")
                .navigationBarTitleDisplayMode(.large)
            }
            .environment(\.followManager295A, follow)
            .environment(\.gameAlertsPrompt295A, GameAlertsPromptController295A(defaults: defaults, requestPermissionHandler: {}))
            .environmentObject(PinManager(defaults: defaults, allowLegacyGuestPins: false))
            .environmentObject(AuthManager(restoreOnInit: false))
            .environmentObject(NavigationCoordinator()),
            height: 800
        )
        try shot.save("words-my-stuff")
        try SweepShot1223.saveText(shot.spokenStops(), "words-my-stuff-spoken")
        shot.close()
    }
}
