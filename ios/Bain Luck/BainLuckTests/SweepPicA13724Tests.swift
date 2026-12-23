import Foundation
import SwiftUI
import UIKit
import XCTest
@testable import Bain_Luck

/// Scratch only, never merged: the first-run sets, a My Stuff screen and a market card, with made-up data.
@MainActor
final class SweepPicA13724Tests: XCTestCase {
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

    private func sampleSets() -> [FirstRunSetChoice364A] {
        let race = MachineryCardContract(
            slug: "harbor-cup",
            formId: .contenderSpotlight,
            kicker: "Sailing",
            title: "Harbor Cup winner",
            subtitle: "Twelve boats",
            outcomeRows: [
                MachineryOutcomeVisual(outcomeId: 1, name: "Blue Heron", probability: 0.41, renderedPercent: 41),
                MachineryOutcomeVisual(outcomeId: 2, name: "Red Kite", probability: 0.22, renderedPercent: 22),
                MachineryOutcomeVisual(outcomeId: 3, name: "Night Swan", probability: 0.15, renderedPercent: 15),
            ]
        )
        let slate = MachineryCardContract(
            slug: "friday-matches",
            formId: .matchupSlate,
            kicker: "Soccer",
            title: "Friday matches",
            eventRows: [
                MachineryEventVisualItem(eventId: 7, awayShort: "Harbor", homeShort: "Ridge", awayPct: 45, homePct: 55),
                MachineryEventVisualItem(eventId: 8, awayShort: "Cedar", homeShort: "Valley", awayPct: 38, homePct: 62),
            ]
        )
        return [choice(race), choice(slate)]
    }

    func testFirstRunSets() throws {
        for (scheme, tag) in [(ColorScheme.light, "light"), (ColorScheme.dark, "dark")] {
            let shot = SweepShot1223(
                FirstRunExploreSetsStepView364A(
                    sets: sampleSets(),
                    selectedSlugs: .constant(["harbor-cup"])
                ),
                height: 844,
                scheme: scheme
            )
            try shot.save("first-run-sets-\(tag)")
            if tag == "light" {
                try SweepShot1223.saveText(shot.spokenStops(), "first-run-sets-spoken")
            }
            shot.close()
        }
    }

    private func mark(_ probability: Double) -> SourceMark {
        SourceMark(
            state: .blend,
            sources: [
                SourceMark.Source(key: "kalshi", name: "Kalshi", probability: probability, observedAt: "2026-12-23T14:00:00Z"),
                SourceMark.Source(key: "polymarket", name: "Polymarket", probability: probability, observedAt: "2026-12-23T14:00:00Z"),
            ],
            settled: nil,
            method: nil,
            settlementNote: nil
        )
    }

    private func pairMarket() -> MyStuffMarketItem295A {
        MyStuffMarketItem295A(
            id: "995202:yes",
            marketId: 995202,
            marketTitle: "Will Alder County open the Pier 4 rail station by 2028?",
            outcomeLabel: "Yes",
            subjectName: "Alder County",
            logoUrl: nil,
            primaryColor: nil,
            probability: 0.46,
            changePoints: nil,
            movementNote: nil,
            sourceMark: mark(0.46),
            twoOutcomeRows: [
                TwoOutcomePairDisplay15205.Row(id: "1", name: "Yes", probability: 0.46, renderedPercent: 46, sourceMark: mark(0.46)),
                TwoOutcomePairDisplay15205.Row(id: "2", name: "No", probability: 0.54, renderedPercent: 54, sourceMark: mark(0.54)),
            ]
        )
    }

    private func teamMarket() -> MyStuffMarketItem295A {
        MyStuffMarketItem295A(
            id: "995203:comets",
            marketId: 995203,
            marketTitle: "North Cup winner",
            outcomeLabel: "Harbor City Comets",
            subjectName: "Harbor City Comets",
            logoUrl: nil,
            primaryColor: "#0A5C8F",
            probability: 0.24,
            changePoints: 5,
            movementNote: "Up 5 points since your last visit",
            sourceMark: mark(0.24)
        )
    }

    private func event(_ json: String) throws -> FeedEventData {
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        return try decoder.decode(FeedEventData.self, from: Data(json.utf8))
    }

    private func myStuff(_ pinManager: PinManager, defaults: UserDefaults) throws -> some View {
        let iso = ISO8601DateFormatter()
        let now = Date()
        let live = try event("""
        {
          "id": 9158291,
          "sport": "basketball_nba",
          "sport_name": "NBA",
          "away_team": "Cedar Valley Owls",
          "home_team": "Harbor City Comets",
          "commence_time": "\(iso.string(from: now.addingTimeInterval(-4200)))",
          "status": "live",
          "away_score": 78,
          "home_score": 84,
          "away_team_data": {"team_id": 99014, "slug": "cedar-valley-owls", "abbreviation": "CVO", "primary_color": "#98002E"},
          "home_team_data": {"team_id": 99002, "slug": "harbor-city-comets", "abbreviation": "HCC", "primary_color": "#0A5C8F"},
          "espn": {"period": "Q3", "game_clock": "4:18"},
          "current_odds": {"away_probability": 0.34, "home_probability": 0.66, "projected_away_score": 103.4, "projected_home_score": 112.6, "bookmaker_count": 18},
          "opening_odds": {"away_probability": 0.41, "home_probability": 0.59}
        }
        """)
        let next = try event("""
        {
          "id": 9158292,
          "sport": "basketball_nba",
          "sport_name": "NBA",
          "away_team": "Harbor City Comets",
          "home_team": "Lakeside Gulls",
          "commence_time": "\(iso.string(from: now.addingTimeInterval(27 * 3600)))",
          "status": "scheduled",
          "away_team_data": {"team_id": 99002, "slug": "harbor-city-comets", "abbreviation": "HCC", "primary_color": "#0A5C8F"},
          "home_team_data": {"team_id": 99018, "slug": "lakeside-gulls", "abbreviation": "LAG", "primary_color": "#1D6B3A"},
          "current_odds": {"away_probability": 0.54, "home_probability": 0.46, "projected_away_score": 114.2, "projected_home_score": 111.8, "bookmaker_count": 21}
        }
        """)
        let follow = FollowManager295A(defaults: defaults)
        _ = follow.toggle(.team(slug: "harbor-city-comets", teamId: 99002, name: "Harbor City Comets", sportKey: "basketball_nba"))
        let alerts = GameAlertsPromptController295A(defaults: defaults, requestPermissionHandler: {})
        let snapshot = MyStuffLandingViewModel295A.PreloadedSnapshot(
            liveEvents: [(live, false)],
            nextEvents: [(next, false)],
            nextMarkets: [pairMarket()],
            movedEntries: [
                MyStuffMovedEntry295A(
                    id: "moved-1",
                    movementSummary: "Up 5 points since your last visit",
                    magnitudePoints: 5,
                    payload: .market(teamMarket())
                ),
            ]
        )
        return NavigationStack {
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
        .environment(\.gameAlertsPrompt295A, alerts)
        .environmentObject(pinManager)
        .environmentObject(AuthManager(restoreOnInit: false))
        .environmentObject(NavigationCoordinator())
    }

    func testMyStuffScreen() throws {
        let suite = "SweepPicA13724.\(UUID().uuidString)"
        let defaults = try XCTUnwrap(UserDefaults(suiteName: suite))
        defer { defaults.removePersistentDomain(forName: suite) }
        let pinManager = PinManager(defaults: defaults, allowLegacyGuestPins: false)
        for (scheme, tag) in [(ColorScheme.light, "light"), (ColorScheme.dark, "dark")] {
            let shot = SweepShot1223(try myStuff(pinManager, defaults: defaults), height: 1240, scheme: scheme)
            try shot.save("my-stuff-\(tag)")
            if tag == "light" {
                try SweepShot1223.saveText(shot.spokenStops(), "my-stuff-spoken")
            }
            shot.close()
        }
    }

    func testMarketCards() throws {
        let suite = "SweepPicA13724Cards.\(UUID().uuidString)"
        let defaults = try XCTUnwrap(UserDefaults(suiteName: suite))
        defer { defaults.removePersistentDomain(forName: suite) }
        let pinManager = PinManager(defaults: defaults, allowLegacyGuestPins: false)
        let shot = SweepShot1223(
            VStack(spacing: 14) {
                MyStuffMarketRowCardContent15205(market: pairMarket())
                MyStuffMarketRowCardContent15205(
                    market: teamMarket(),
                    movementBanner: "Up 5 points since your last visit"
                )
            }
            .padding(16)
            .frame(maxHeight: .infinity, alignment: .top)
            .background(DS.surface)
            .environmentObject(pinManager),
            height: 380
        )
        try shot.save("market-cards-light")
        try SweepShot1223.saveText(shot.spokenStops(), "market-cards-spoken")
        shot.close()
    }
}
