import XCTest
@testable import Bain_Luck

/// #14350 — A row on My Stuff shows the right logo or none:
/// non-team sets/subjects without a logo draw no fake team initials badge,
/// league championship movers attribute their crest/name to the moving team (`mover.name`),
/// `.subject` rows never reuse generic `detail.imageUrl` art as a team crest,
/// and `TeamLogoView` invalidates cached `@State` images when `resolvedURL` changes.
final class MyStuffLogoTruth14350Tests: XCTestCase {

    private var repoRoot: URL {
        URL(fileURLWithPath: #filePath)
            .deletingLastPathComponent()
            .deletingLastPathComponent()
            .deletingLastPathComponent()
            .deletingLastPathComponent()
    }

    func testShowsTeamLogoRejectsNonTeamContainersAndSubjectsWithoutLogoURL() {
        let bestPicture = MyStuffMarketItem295A(
            id: "101:anora",
            marketId: 101,
            marketTitle: "Best Picture Winner",
            outcomeLabel: "Anora",
            subjectName: "Best Picture",
            logoUrl: nil,
            primaryColor: nil,
            probability: 0.42,
            changePoints: nil,
            movementNote: nil,
            sourceMark: nil,
            isTeamSubject: false
        )
        XCTAssertFalse(bestPicture.showsTeamLogo, "Non-team set rows without a logoUrl must not draw a fake team badge")

        let election = MyStuffMarketItem295A(
            id: "102:vance",
            marketId: 102,
            marketTitle: "US Presidential Election 2028",
            outcomeLabel: "JD Vance",
            subjectName: "US Presidential Election 2028",
            logoUrl: nil,
            primaryColor: nil,
            probability: 0.34,
            changePoints: 1,
            movementNote: "+1 pt",
            sourceMark: nil
        )
        XCTAssertFalse(election.showsTeamLogo, "Election rows without a team logo must draw no logo")

        let masters = MyStuffMarketItem295A(
            id: "103:scheffler",
            marketId: 103,
            marketTitle: "The Masters",
            outcomeLabel: "Scottie Scheffler",
            subjectName: "The Masters",
            logoUrl: nil,
            primaryColor: nil,
            probability: 0.18,
            changePoints: nil,
            movementNote: nil,
            sourceMark: nil,
            isTeamSubject: false
        )
        XCTAssertFalse(masters.showsTeamLogo)

        let unknownTeamNoLogo = MyStuffMarketItem295A(
            id: "104:club",
            marketId: 104,
            marketTitle: "League Title",
            outcomeLabel: "Unknown Local FC",
            subjectName: "Unknown Local FC",
            logoUrl: nil,
            primaryColor: nil,
            probability: 0.05,
            changePoints: nil,
            movementNote: nil,
            sourceMark: nil,
            isTeamSubject: true
        )
        XCTAssertFalse(unknownTeamNoLogo.showsTeamLogo)
    }

    func testShowsTeamLogoAllowsVerifiedTeamCrestOrExplicitURL() {
        let celticsNoUrl = MyStuffMarketItem295A(
            id: "201:celtics",
            marketId: 201,
            marketTitle: "NBA Championship",
            outcomeLabel: "Boston Celtics",
            subjectName: "Boston Celtics",
            logoUrl: nil,
            primaryColor: "#007A33",
            probability: 0.25,
            changePoints: nil,
            movementNote: nil,
            sourceMark: nil,
            isTeamSubject: true
        )
        XCTAssertTrue(celticsNoUrl.showsTeamLogo, "Verified ESPN-known team rows should resolve their crest")

        let teamWithUrl = MyStuffMarketItem295A(
            id: "202:arsenal",
            marketId: 202,
            marketTitle: "Premier League",
            outcomeLabel: "Arsenal",
            subjectName: "Arsenal",
            logoUrl: "https://example.com/arsenal.png",
            primaryColor: "#EF0107",
            probability: 0.44,
            changePoints: nil,
            movementNote: nil,
            sourceMark: nil,
            isTeamSubject: true
        )
        XCTAssertTrue(teamWithUrl.showsTeamLogo)

        let blankUrl = MyStuffMarketItem295A(
            id: "203:blank",
            marketId: 203,
            marketTitle: "Politics",
            outcomeLabel: "Yes",
            subjectName: "Topic",
            logoUrl: "   ",
            primaryColor: nil,
            probability: 0.50,
            changePoints: nil,
            movementNote: nil,
            sourceMark: nil,
            isTeamSubject: false
        )
        XCTAssertFalse(blankUrl.showsTeamLogo)
    }

    func testHydrateLeagueSubjectTagsMoversWithMoverNameNotLeagueName() async throws {
        let json = """
        {
          "league": "nba",
          "name": "NBA Championship",
          "columns": [
            {"key": "championship", "label": "Championship", "order": 0}
          ],
          "teams": [
            {
              "name": "Boston Celtics",
              "team_id": 2,
              "logo_url": "https://a.espncdn.com/i/teamlogos/nba/500/2.png",
              "primary_color": "#007A33",
              "cells": {
                "championship": {"merged_probability": 0.24}
              }
            }
          ],
          "movers": [
            {
              "name": "Boston Celtics",
              "column": "championship",
              "change_24h": 0.04,
              "direction": "up",
              "logo_url": "https://a.espncdn.com/i/teamlogos/nba/500/2.png",
              "primary_color": "#007A33"
            }
          ],
          "team_count": 1,
          "sources_available": ["betting"],
          "championship_market_id": 9901
        }
        """
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        let grid = try decoder.decode(ChampionshipGridResponse.self, from: Data(json.utf8))
        let leagueMarkets = try decoder.decode(
            LeagueMarketsResponse.self,
            from: Data("{\"sport_key\":\"basketball_nba\",\"sections\":{},\"total_markets\":0,\"upcoming_games\":[],\"recent_results\":[]}".utf8)
        )
        let subject = FollowedSubject295A(
            kind: .league,
            slug: "nba",
            sportKey: "basketball_nba",
            name: "NBA"
        )
        let pack = await MyStuffLandingViewModel295A.hydrateLeagueSubject(
            subject,
            fetchMarkets: { _ in leagueMarkets },
            fetchGrid: { _ in grid }
        )
        let market = try XCTUnwrap(pack.markets.first)
        XCTAssertEqual(market.subjectName, "Boston Celtics")
        XCTAssertTrue(market.isTeamSubject)
        XCTAssertTrue(market.showsTeamLogo)
    }

    @MainActor
    func testTeamLogoViewInvalidatesStaleImageWhenResolvedURLChanges() {
        let urlA = "https://example.com/a.png"
        let urlB = "https://example.com/b.png"
        XCTAssertTrue(TeamLogoView.shouldDisplayLoadedImage(loadedURL: urlA, currentURL: urlA))
        XCTAssertFalse(TeamLogoView.shouldDisplayLoadedImage(loadedURL: urlA, currentURL: urlB))
        XCTAssertFalse(TeamLogoView.shouldDisplayLoadedImage(loadedURL: urlA, currentURL: nil))
        XCTAssertFalse(TeamLogoView.shouldDisplayLoadedImage(loadedURL: nil, currentURL: urlA))
    }

    func testMyStuffViewAndViewModelEnforceLogoTruthContracts() throws {
        let viewSrc = try String(
            contentsOf: repoRoot.appendingPathComponent("ios/Bain Luck/Bain Luck/Views/MyStuffLandingView295A.swift"),
            encoding: .utf8
        )
        let vmSrc = try String(
            contentsOf: repoRoot.appendingPathComponent("ios/Bain Luck/Bain Luck/ViewModels/MyStuffLandingViewModel295A.swift"),
            encoding: .utf8
        )
        XCTAssertTrue(viewSrc.contains("if market.showsTeamLogo"))
        XCTAssertFalse(viewSrc.contains("if market.logoUrl != nil || market.subjectName != nil"))
        XCTAssertTrue(viewSrc.contains("id: \\.event.id"))
        XCTAssertTrue(viewSrc.contains("masonryCards(items: landingVM.discoverItems, id: \\.id)"))
        XCTAssertFalse(vmSrc.contains("subject.logoUrl ?? detail.imageUrl"))
    }

    func testChecklistNonTeamRowsDoNotBorrowCategoryOrFollowTeamLogos() throws {
        let subjectArt = [
            "team:boston celtics": "https://example.com/celtics.png",
            "awards": "https://example.com/oscars.jpg",
            "entertainment": "https://example.com/movies.jpg",
            "economy": "https://example.com/fed.jpg",
        ]

        let teamRow = FirstRunSuggestion212A(
            id: "team-1",
            name: "Boston Celtics",
            sportOrCategoryLabel: "NBA",
            contextLine: "Title contender",
            logoUrl: nil,
            primaryColorHex: "#007A33",
            teamId: 12,
            sportKey: "basketball_nba",
            followedSubject: nil,
            affinityCategory: nil,
            marketId: nil,
            matchKeywords: []
        )
        XCTAssertEqual(
            FirstRunSubjectArt364A.imageURL(for: teamRow, subjectArt: subjectArt),
            "https://example.com/celtics.png"
        )

        let nonTeamWithoutOwnArt = FirstRunSuggestion212A(
            id: "award-1",
            name: "Best Director",
            sportOrCategoryLabel: "Awards",
            contextLine: "Oscars 2027",
            logoUrl: nil,
            primaryColorHex: "#7C3AED",
            teamId: nil,
            sportKey: nil,
            followedSubject: nil,
            affinityCategory: "awards",
            marketId: 5001,
            matchKeywords: []
        )
        XCTAssertNil(
            FirstRunSubjectArt364A.imageURL(for: nonTeamWithoutOwnArt, subjectArt: subjectArt),
            "Non-team checklist suggestion without its own image must not borrow category/team art"
        )

        let checklistViewSrc = try String(
            contentsOf: repoRoot.appendingPathComponent("ios/Bain Luck/Bain Luck/Views/FirstRunChecklistView364A.swift"),
            encoding: .utf8
        )
        XCTAssertFalse(
            checklistViewSrc.contains("content.followRowPreview?.imageUrl"),
            "Sync across devices row must keep its device icon rather than borrowing Follow's team logo"
        )
    }
}
