import SwiftUI
#if canImport(UIKit)
import UIKit
#endif
import XCTest
@testable import Bain_Luck

/// Item 5 (#13662) — VoiceOver spoken probability and control coverage across
/// Widgets, Lock Screen matchups, Live Activities, Apple Watch app, and Watch complications.
final class VoiceOverExternalSurfaces13662Tests: XCTestCase {
    private static func repoFile(_ relative: String) -> URL {
        URL(fileURLWithPath: #filePath)
            .deletingLastPathComponent()
            .deletingLastPathComponent()
            .appendingPathComponent(relative)
    }

    func testSavedWidgetSpokenLabelsExpandShortAndLongshotPercents() throws {
        let now = ISO8601DateFormatter().date(from: "2026-11-28T10:00:00Z")!
        let json = """
        {
          "id": 9305,
          "name": "Who will win the primary?",
          "category": "Politics",
          "source": "kalshi",
          "status": "open",
          "updated_at": "2026-11-28T09:59:00Z",
          "outcomes": [
            {"id": 1, "name": "Underdog", "probability": 0.004, "observed_at": "2026-11-28T09:59:00Z"},
            {"id": 2, "name": "Favorite", "probability": 0.996, "observed_at": "2026-11-28T09:59:00Z"},
            {"id": 3, "name": "Contender", "probability": 0.53, "observed_at": "2026-11-28T09:59:00Z"}
          ]
        }
        """
        let market = try SavedWidgetDetailDecoding10875.decoder().decode(
            SavedWidgetMarketDetail10875.self,
            from: Data(json.utf8)
        )

        let low = SavedWidgetReadingRules10875.market(market, outcomeID: 1, now: now)
        XCTAssertTrue(low.spoken.contains("less than 1 percent"), "Got: \(low.spoken)")
        XCTAssertFalse(low.spoken.contains("<1%"), "Raw symbol leaked in spoken: \(low.spoken)")

        let high = SavedWidgetReadingRules10875.market(market, outcomeID: 2, now: now)
        XCTAssertTrue(high.spoken.contains("more than 99 percent"), "Got: \(high.spoken)")
        XCTAssertFalse(high.spoken.contains(">99%"), "Raw symbol leaked in spoken: \(high.spoken)")

        let mid = SavedWidgetReadingRules10875.market(market, outcomeID: 3, now: now)
        XCTAssertTrue(mid.spoken.contains("53 percent"), "Got: \(mid.spoken)")
        XCTAssertFalse(mid.spoken.contains("53%"), "Raw percent leaked in spoken: \(mid.spoken)")
    }

    func testLiveGamesWidgetVoiceOverSummariesSpeakHumanPercentsAndScores() {
        let gameSummary = liveGamesWidgetGameVoiceOverSummary(
            sport: "NFL",
            periodSpoken: PeriodLabel.spoken("Q3 4:12"),
            awayTeam: "Cincinnati Bengals",
            awayScore: 14,
            awayProb: 26,
            homeTeam: "Baltimore Ravens",
            homeScore: 21,
            homeProb: 74
        )
        XCTAssertTrue(gameSummary.contains("26 percent"), gameSummary)
        XCTAssertTrue(gameSummary.contains("74 percent"), gameSummary)
        XCTAssertFalse(gameSummary.contains("%"), gameSummary)

        let discoverSummary = liveGamesWidgetDiscoverVoiceOverSummary(
            category: "Politics",
            name: "2028 Nominee",
            leader: "Newsom",
            probability: 23,
            movement: 2
        )
        XCTAssertTrue(discoverSummary.contains("23 percent"), discoverSummary)
        XCTAssertTrue(discoverSummary.contains("up 2 points"), discoverSummary)
        XCTAssertFalse(discoverSummary.contains("%"), discoverSummary)

        let game = WidgetGame(
            id: 9306,
            homeTeam: "Boston Celtics",
            awayTeam: "Charlotte Hornets",
            homeAbbrev: "BOS",
            awayAbbrev: "CHA",
            homeScore: 108,
            awayScore: 72,
            homeProb: 99,
            awayProb: 1,
            period: "Q4",
            sport: "NBA",
            homeColor: "#007A33",
            awayColor: "#1D1160",
            homeProbability: 0.996,
            awayProbability: 0.004
        )
        let extremeGameSummary = liveGamesWidgetGameVoiceOverSummary(
            sport: game.sport,
            periodSpoken: PeriodLabel.spoken(game.period),
            awayTeam: game.awayTeam,
            awayScore: game.awayScore,
            awayProb: game.awayProb,
            awayProbText: game.awayProbText,
            homeTeam: game.homeTeam,
            homeScore: game.homeScore,
            homeProb: game.homeProb,
            homeProbText: game.homeProbText
        )
        XCTAssertTrue(extremeGameSummary.contains("less than 1 percent"), extremeGameSummary)
        XCTAssertTrue(extremeGameSummary.contains("more than 99 percent"), extremeGameSummary)
        XCTAssertFalse(extremeGameSummary.contains("%"), extremeGameSummary)

        let item = WidgetDiscoverItem(
            id: 9307,
            name: "Championship",
            category: "NBA",
            leader: "Hornets",
            probability: 0,
            movement: nil,
            hookDescription: nil,
            headline: nil,
            rawProbability: 0.004
        )
        let extremeDiscoverSummary = liveGamesWidgetDiscoverVoiceOverSummary(
            category: item.category,
            name: item.name,
            leader: item.leader,
            probability: item.probability,
            probabilityText: item.probabilityText,
            movement: item.movement
        )
        XCTAssertTrue(extremeDiscoverSummary.contains("less than 1 percent"), extremeDiscoverSummary)
        XCTAssertFalse(extremeDiscoverSummary.contains("%"), extremeDiscoverSummary)

        let openZeroRaw = liveGamesWidgetGameVoiceOverSummary(
            sport: "NBA",
            periodSpoken: "Q4",
            awayTeam: "Away",
            awayScore: 70,
            awayProb: 0,
            homeTeam: "Home",
            homeScore: 100,
            homeProb: 100
        )
        XCTAssertTrue(openZeroRaw.contains("less than 1 percent"), openZeroRaw)
        XCTAssertTrue(openZeroRaw.contains("more than 99 percent"), openZeroRaw)

        XCTAssertEqual(spokenProbabilityText("<1%"), "less than 1 percent")
        XCTAssertEqual(spokenProbabilityText(">99%"), "more than 99 percent")
        XCTAssertEqual(spokenProbabilityText(absentProbabilityMarker), "No recent probability")
    }

    func testLiveActivityAndWatchComplicationSpokenCopyExpandPercentSymbols() throws {
        let now = ISO8601DateFormatter().date(from: "2026-11-28T10:00:00Z")!
        let snapshotJSON = """
        {
          "eventID": 1001,
          "homeTeam": "Kansas City Chiefs",
          "awayTeam": "Buffalo Bills",
          "homeScore": 24,
          "awayScore": 21,
          "lifecycle": "live",
          "homeRenderedPercent": 64,
          "awayRenderedPercent": 36,
          "scoreObservedAt": "2026-11-28T09:59:30Z",
          "probabilityObservedAt": "2026-11-28T09:59:30Z",
          "homeAbbreviation": "KC",
          "awayAbbreviation": "BUF",
          "periodLabel": "Q4 3:10"
        }
        """
        let activitySnapshot = try JSONDecoder.savedActivity13662Decoder.decode(
            GameActivitySnapshot.self,
            from: Data(snapshotJSON.utf8)
        )
        let reading = GameActivityReading(snapshot: activitySnapshot, eventID: 1001)
        XCTAssertTrue(reading.rowSpoken(.home).contains("64 percent"), reading.rowSpoken(.home))
        XCTAssertTrue(reading.rowSpoken(.away).contains("36 percent"), reading.rowSpoken(.away))
        XCTAssertFalse(reading.compactSpoken.contains("%"), reading.compactSpoken)

        let subOneRect = WatchRectangularReading(
            version: 1,
            eventID: 55,
            kind: .futureForecast,
            homeName: "Test Market",
            awayName: "Longshot",
            home: WatchCompactTeamIdentity(teamID: 1, abbreviation: "MKT"),
            away: WatchCompactTeamIdentity(teamID: 2, abbreviation: "LNG"),
            homePercent: 1,
            homeScore: nil,
            awayScore: nil,
            commenceTime: nil,
            stateLabel: "Longshot",
            observedAt: now.addingTimeInterval(-30),
            scoreObservedAt: nil,
            subOnePercent: true,
            aboveNinetyNinePercent: nil
        )
        let rectSpoken = subOneRect.accessibilityDescription(at: now)
        XCTAssertTrue(rectSpoken.contains("less than 1 percent"), rectSpoken)
        XCTAssertFalse(rectSpoken.contains("<1%"), rectSpoken)

        let above99Rect = WatchRectangularReading(
            version: 1,
            eventID: 56,
            kind: .futureForecast,
            homeName: "Test Market",
            awayName: "Favorite",
            home: WatchCompactTeamIdentity(teamID: 1, abbreviation: "MKT"),
            away: WatchCompactTeamIdentity(teamID: 2, abbreviation: "FAV"),
            homePercent: 99,
            homeScore: nil,
            awayScore: nil,
            commenceTime: nil,
            stateLabel: "Favorite",
            observedAt: now.addingTimeInterval(-30),
            scoreObservedAt: nil,
            subOnePercent: nil,
            aboveNinetyNinePercent: true
        )
        let aboveSpoken = above99Rect.accessibilityDescription(at: now)
        XCTAssertTrue(aboveSpoken.contains("more than 99 percent"), aboveSpoken)
        XCTAssertFalse(aboveSpoken.contains(">99%"), aboveSpoken)
    }

    func testExternalSurfaceSourceContractsHaveNoNoNumberAndExpandSpokenPercents() throws {
        let savedWidget = try String(contentsOf: Self.repoFile("BainLuckWidget/SavedItemWidget10875.swift"), encoding: .utf8)
        let savedLooks = try String(contentsOf: Self.repoFile("BainLuckWidget/SavedWidgetLooks12466.swift"), encoding: .utf8)
        XCTAssertFalse(savedWidget.contains(#".accessibilityLabel("No number")"#))
        XCTAssertFalse(savedLooks.contains(#".accessibilityLabel("No number")"#))
        XCTAssertTrue(savedWidget.contains(#".accessibilityLabel("No recent probability")"#))
        XCTAssertTrue(savedLooks.contains(#".accessibilityLabel("No recent probability")"#))

        let wristTile = try String(contentsOf: Self.repoFile("Bain Luck/Utilities/WatchWristTile12616.swift"), encoding: .utf8)
        XCTAssertTrue(wristTile.contains("spokenProbabilityText(model.heroFigureText)"))
        XCTAssertTrue(wristTile.contains("spokenTextExpandingProbabilitySymbols(model.supportingLine)"))

        let pinsHome = try String(contentsOf: Self.repoFile("BainLuckWatch Watch App/WatchPinnedHomeView12640.swift"), encoding: .utf8)
        let futureDetail = try String(contentsOf: Self.repoFile("BainLuckWatch Watch App/WatchFutureDetailView15195.swift"), encoding: .utf8)
        XCTAssertTrue(pinsHome.contains("spokenProbabilityText(formatted.display)"))
        XCTAssertTrue(pinsHome.contains("spokenProbabilityText(probabilityText)"))
        XCTAssertTrue(pinsHome.contains("WatchRectangularReading.spokenAge") || futureDetail.contains("WatchRectangularReading.spokenAge"))

        for rel in [
            "BainLuckWatch Watch App/WatchMatchupGamePageHero297A.swift",
            "BainLuckWatch Watch App/WatchMatchupReading217.swift",
            "BainLuckWatch Watch App/WatchFutureDetailView15195.swift",
            "BainLuckWatch Watch App/WatchLiveView.swift",
            "BainLuckWatch Watch App/WatchHomeView.swift",
            "BainLuckWatch Watch App/WatchMarquee.swift",
            "BainLuckWatch Watch App/WatchGuessView.swift",
        ] {
            let src = try String(contentsOf: Self.repoFile(rel), encoding: .utf8)
            XCTAssertTrue(
                src.contains("spokenProbabilityText") || src.contains("spokenTextExpandingProbabilitySymbols"),
                "\(rel) must expand spoken probabilities for VoiceOver"
            )
        }
    }

    func testSubOnePercentOpenMarketIsSpokenLessThanOnePercentOnWatchGlanceGuessAndHome() throws {
        let glanceMarket = WatchMarket(
            id: 7001,
            name: "Longshot Open Market",
            leader: "Longshot",
            probability: 0,
            movement: nil,
            category: "politics",
            rawProbability: 0.004
        )
        XCTAssertEqual(glanceMarket.probabilityText, "<1%")
        XCTAssertEqual(spokenProbabilityText(glanceMarket.probabilityText), "less than 1 percent")

        let guessResult = GuessQuestion(
            id: 7002,
            title: "Will Longshot win?",
            subject: "Longshot Open Market",
            actualProb: 0.004,
            threshold: 5,
            category: "politics"
        )
        XCTAssertEqual(guessResult.actualProbabilityText, "<1%")
        XCTAssertEqual(spokenProbabilityText(guessResult.actualProbabilityText), "less than 1 percent")
        XCTAssertEqual(guessResult.thresholdText, "5%")
        XCTAssertEqual(spokenProbabilityText(guessResult.thresholdText), "5 percent")

        let homeStory = WatchTopStory(
            id: "story-7003",
            badge: .live,
            clock: nil,
            categoryLabel: "Politics",
            title: "Longshot Open Market",
            bigLabel: "Longshot",
            bigNumber: 0,
            headline: nil,
            split: nil,
            rawProbability: 0.004
        )
        XCTAssertEqual(homeStory.bigNumberText, "<1%")
        XCTAssertEqual(spokenProbabilityText(homeStory.bigNumberText), "less than 1 percent")

        let glancesSrc = try String(contentsOf: Self.repoFile("BainLuckWatch Watch App/WatchGlancesView.swift"), encoding: .utf8)
        XCTAssertTrue(glancesSrc.contains("WatchGlanceRowView15205(market: market)"))
        XCTAssertFalse(glancesSrc.contains(#"\(market.probability)%"#))

        let marqueeSrc = try String(contentsOf: Self.repoFile("BainLuckWatch Watch App/WatchMarquee.swift"), encoding: .utf8)
        XCTAssertTrue(marqueeSrc.contains(".accessibilityLabel(spokenProbabilityText(market.probabilityText))"))
        XCTAssertTrue(marqueeSrc.contains(".accessibilityLabel(spokenProbabilityText(secondPctText))"))
        XCTAssertFalse(marqueeSrc.contains(#"\(market.probability)%"#))

        let guessSrc = try String(contentsOf: Self.repoFile("BainLuckWatch Watch App/WatchGuessView.swift"), encoding: .utf8)
        XCTAssertTrue(guessSrc.contains(".accessibilityLabel(spokenProbabilityText(q.actualProbabilityText))"))
        XCTAssertTrue(guessSrc.contains(".accessibilityLabel(spokenProbabilityText(q.thresholdText))"))
        XCTAssertFalse(guessSrc.contains(#"\(q.actualPct)%"#))
        XCTAssertFalse(guessSrc.contains(#"\(q.threshold)%"#))

        let homeSrc = try String(contentsOf: Self.repoFile("BainLuckWatch Watch App/WatchHomeView.swift"), encoding: .utf8)
        XCTAssertTrue(homeSrc.contains(".accessibilityLabel(spokenProbabilityText(story.bigNumberText))"))
        XCTAssertFalse(homeSrc.contains(#"\(story.bigNumber)%"#))
    }

    #if os(iOS)
    @MainActor
    func testWatchGlanceTwoOutcomeRowsSpeakBothProbabilitiesForVoiceOver() throws {
        let standardMarket = WatchMarket(
            id: 7004,
            name: "Will Harbor Ferry keep late night runs?",
            leader: "Yes",
            probability: 32,
            movement: nil,
            category: "politics",
            rawProbability: 0.32,
            secondaryLeader: "No",
            secondaryProbability: 68,
            secondaryRawProbability: 0.68
        )
        let extremeMarket = WatchMarket(
            id: 7005,
            name: "Will Cedar Bridge open before Friday?",
            leader: "Yes",
            probability: 0,
            movement: nil,
            category: "politics",
            rawProbability: 0.004,
            secondaryLeader: "No",
            secondaryProbability: 100,
            secondaryRawProbability: 0.996
        )

        func axStrings(for market: WatchMarket) throws -> [String] {
            let view = WatchGlanceRowView15205(market: market)
                .frame(width: 162, height: 197, alignment: .topLeading)
            let host = hostForMeasurement(view, at: .large)
            let bounds = CGRect(x: 0, y: 0, width: 162, height: 197)
            let scene = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first
            let window: UIWindow = scene.map { UIWindow(windowScene: $0) } ?? UIWindow(frame: bounds)
            window.frame = bounds
            window.rootViewController = host
            window.isHidden = false
            window.makeKeyAndVisible()
            defer {
                window.isHidden = true
                window.rootViewController = nil
            }
            host.view.frame = bounds
            for _ in 0..<4 {
                host.view.setNeedsLayout()
                host.view.layoutIfNeeded()
                RunLoop.current.run(until: Date().addingTimeInterval(0.02))
            }
            return DailyGameAXTreeCall227.strings(in: host)
        }

        let standardAX = try axStrings(for: standardMarket)
        let standardJoined = standardAX.joined(separator: " | ")
        XCTAssertTrue(standardJoined.contains("32 percent"), "Expected '32 percent' in Watch glance AX: \(standardJoined)")
        XCTAssertTrue(standardJoined.contains("68 percent"), "Expected '68 percent' in Watch glance AX: \(standardJoined)")
        XCTAssertFalse(standardJoined.contains("%"), "Raw '%' leaked into Watch glance AX: \(standardJoined)")

        let extremeAX = try axStrings(for: extremeMarket)
        let extremeJoined = extremeAX.joined(separator: " | ")
        XCTAssertTrue(extremeJoined.contains("less than 1 percent"), "Expected 'less than 1 percent' in Watch glance AX: \(extremeJoined)")
        XCTAssertTrue(extremeJoined.contains("more than 99 percent"), "Expected 'more than 99 percent' in Watch glance AX: \(extremeJoined)")
        XCTAssertFalse(extremeJoined.contains("%"), "Raw '%' leaked into extreme Watch glance AX: \(extremeJoined)")
    }
    #endif
}

private extension JSONDecoder {
    static var savedActivity13662Decoder: JSONDecoder {
        let decoder = JSONDecoder()
        decoder.dateDecodingStrategy = .iso8601
        return decoder
    }
}
