import XCTest
@testable import Bain_Luck

/// Decision 656: A & Call 159 — tests iOS share sentences match `frontend/lib/share.ts`
/// across games, markets, tournaments, concepts, bundles/sets, and fallbacks.
final class ShareSentenceParity656ATests: XCTestCase {

    // MARK: - Title prefix & fallback helpers (Call 159)

    func testTitlePrefixStopsDoublePunctuationAndDropsEmDash() {
        XCTAssertEqual(shareTitlePrefix656A("Will Bitcoin reach $100K?"), "Will Bitcoin reach $100K? ")
        XCTAssertEqual(shareTitlePrefix656A("NFL Super Bowl Winner"), "NFL Super Bowl Winner: ")
        XCTAssertFalse(shareTitlePrefix656A("Will X win?").contains("?."))
        XCTAssertFalse(shareTitlePrefix656A("NFL Super Bowl Winner").contains("—"))
    }

    func testQuestionFallbackStaysBareQuestionWhileNonQuestionUsesOnBainLuckPeriod() {
        XCTAssertEqual(formatMarketShareFallback656A("Will X win?"), "Will X win?")
        XCTAssertEqual(formatMarketShareFallback656A("NFL Super Bowl Winner"), "NFL Super Bowl Winner on Bain Luck.")
        XCTAssertEqual(formatMarketShareFallback656A("   "), "Check this out on Bain Luck.")
    }

    func testBoundaryPercentsAndRounding() {
        XCTAssertEqual(formatOpenShareProbability656A(0.004), "<1%")
        XCTAssertEqual(formatOpenShareProbability656A(0.004, renderedPercent: 0), "<1%")
        XCTAssertEqual(formatOpenShareProbability656A(0.996), ">99%")
        XCTAssertEqual(formatOpenShareProbability656A(0.996, renderedPercent: 100), ">99%")
        XCTAssertEqual(formatOpenShareProbability656A(0.45), "45%")
        XCTAssertNil(formatOpenShareProbability656A(Double.nan))
        XCTAssertEqual(formatOpenSharePercent656A(0), "<1%")
        XCTAssertEqual(formatOpenSharePercent656A(100), ">99%")
        XCTAssertEqual(formatOpenSharePercentText656A("0.4%"), "<1%")
        XCTAssertEqual(formatOpenSharePercentText656A("99.6%"), ">99%")
        XCTAssertNil(formatOpenSharePercentText656A("  "))
    }

    // MARK: - Games

    @MainActor
    func testGameSentencesCoverTwoWayThreeWayFinishedAndFallbacks() async throws {
        XCTAssertEqual(
            eventShareMessage(away: "Duke", home: "UNC", awayPercent: 61, homePercent: 39),
            "UNC 39% chance, Duke 61%."
        )
        XCTAssertEqual(
            eventShareMessage(away: "Arsenal", home: "Chelsea", awayPercent: 48, homePercent: 27, drawPercent: 25),
            "Chelsea 27% chance, Arsenal 48%, draw 25%."
        )
        XCTAssertEqual(
            eventShareMessage(away: "Duke", home: "UNC", awayPercent: nil, homePercent: nil, isFinished: true, winnerName: "Duke"),
            "Duke at UNC: Duke won."
        )
        XCTAssertEqual(
            eventShareMessage(away: "Arsenal", home: "Chelsea", awayPercent: nil, homePercent: nil, isFinished: true, winnerName: nil, isDrawResult: true),
            "Arsenal at Chelsea: draw."
        )
        XCTAssertEqual(
            eventShareMessage(away: "Duke", home: "UNC", awayPercent: nil, homePercent: nil, isFinished: true, winnerName: nil),
            "Duke vs UNC on Bain Luck."
        )
        XCTAssertEqual(
            eventShareMessage(away: "Duke", home: "UNC", awayPercent: nil, homePercent: nil),
            "Duke vs UNC on Bain Luck."
        )

        // Game card orders home first; game page preserves headline row order (away first when away leads in headline rows).
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        let feedGameJson = """
        {
            "id": 7001,
            "sport": "basketball_nba",
            "home_team": "Boston Celtics",
            "away_team": "New York Knicks",
            "status": "scheduled",
            "current_odds": { "home_probability": 0.38, "away_probability": 0.62 }
        }
        """
        let feedGame = try decoder.decode(FeedEventData.self, from: Data(feedGameJson.utf8))
        XCTAssertEqual(eventShareMessage(for: feedGame), "Celtics 38% chance, Knicks 62%.")

        let pageGameJson = """
        {
            "id": 7001,
            "sport": "basketball_nba",
            "home_team": "Boston Celtics",
            "away_team": "New York Knicks",
            "status": "scheduled",
            "hero_probability": 0.38,
            "hero_probability_away": 0.62,
            "current_odds": { "home_probability": 0.38, "away_probability": 0.62 }
        }
        """
        let pageGame = try decoder.decode(EventDetail.self, from: Data(pageGameJson.utf8))
        let headline = await EventDetailView.resolvedHeadlineModel(for: pageGame)
        let firstSide = headline.rows.first(where: { $0.role != .draw })?.shortName
        XCTAssertEqual(firstSide, "Knicks", "NBA away-first / favorite headline puts Knicks before Celtics")
        XCTAssertEqual(
            eventPageShareMessage(for: pageGame, headlineModel: headline),
            "Knicks 62% chance, Celtics 38%."
        )
    }

    // MARK: - Tournaments

    func testTournamentWonRequiresMarqueeWhathit() throws {
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase

        let finishedWithoutWhathitJson = """
        {
            "key": "masters_2026",
            "name": "The Masters",
            "schedule_status": "finished",
            "marquee_whathit": false,
            "golfers": [
                { "name": "Scottie Scheffler", "probability": 0.44, "rank": 1 }
            ]
        }
        """
        let finishedNotWhathit = try decoder.decode(FeedTournamentData.self, from: Data(finishedWithoutWhathitJson.utf8))
        let notWhathitSentence = tournamentShareMessage(for: finishedNotWhathit)
        XCTAssertFalse(notWhathitSentence.contains("won."))
        XCTAssertEqual(notWhathitSentence, "The Masters: Scottie Scheffler, 44% chance.")

        let finishedUnpricedJson = """
        {
            "key": "masters_2026",
            "name": "The Masters",
            "schedule_status": "finished",
            "marquee_whathit": false,
            "golfers": [
                { "name": "Scottie Scheffler", "probability": 0.0, "rank": 1 }
            ]
        }
        """
        let finishedUnpriced = try decoder.decode(FeedTournamentData.self, from: Data(finishedUnpricedJson.utf8))
        XCTAssertEqual(tournamentShareMessage(for: finishedUnpriced), "The Masters on Bain Luck.")

        let finishedEmptyGolfersJson = """
        {
            "key": "masters_2026",
            "name": "The Masters",
            "schedule_status": "finished",
            "marquee_whathit": false,
            "golfers": []
        }
        """
        let finishedEmptyGolfers = try decoder.decode(FeedTournamentData.self, from: Data(finishedEmptyGolfersJson.utf8))
        XCTAssertEqual(tournamentShareMessage(for: finishedEmptyGolfers), "The Masters on Bain Luck.")

        let whathitJson = """
        {
            "key": "masters_2026",
            "name": "The Masters",
            "schedule_status": "finished",
            "marquee_whathit": true,
            "golfers": [
                { "name": "Scottie Scheffler", "probability": 0.99, "rank": 1 }
            ]
        }
        """
        let whathit = try decoder.decode(FeedTournamentData.self, from: Data(whathitJson.utf8))
        XCTAssertEqual(tournamentShareMessage(for: whathit), "The Masters: Scottie Scheffler won.")
    }

    // MARK: - Markets (binary Yes/No, multi-outcome, settled)

    func testMarketSentencesBinaryYesNoAlwaysQuotesYesSide() throws {
        let json = """
        {
            "id": 9001,
            "name": "Will the Fed cut rates in June?",
            "top_outcomes": [
                { "id": 1, "name": "No", "probability": 0.65 },
                { "id": 2, "name": "Yes", "probability": 0.35 }
            ]
        }
        """
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        let futures = try decoder.decode(FeedFuturesData.self, from: Data(json.utf8))
        XCTAssertEqual(
            futuresShareMessage(for: futures),
            "Will the Fed cut rates in June? 35% chance."
        )
    }

    func testMarketSentencesMultiOutcomeAndSettledWinner() throws {
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase

        let openJson = """
        {
            "id": 9002,
            "name": "NBA MVP",
            "top_outcomes": [
                { "id": 1, "name": "Nikola Jokic", "probability": 0.58 },
                { "id": 2, "name": "Shai Gilgeous-Alexander", "probability": 0.30 }
            ]
        }
        """
        let openFutures = try decoder.decode(FeedFuturesData.self, from: Data(openJson.utf8))
        XCTAssertEqual(
            futuresShareMessage(for: openFutures),
            "NBA MVP: Nikola Jokic, 58% chance."
        )

        let settledJson = """
        {
            "id": 9003,
            "name": "NBA MVP",
            "resolved": true,
            "winner": "Nikola Jokic"
        }
        """
        let settledFutures = try decoder.decode(FeedFuturesData.self, from: Data(settledJson.utf8))
        XCTAssertEqual(
            futuresShareMessage(for: settledFutures),
            "NBA MVP: Nikola Jokic won."
        )

        let settledQuestion = buildMarketShareSentence656A(
            name: "Who will win NBA MVP?",
            resolved: true,
            winner: "Nikola Jokic"
        )
        XCTAssertEqual(settledQuestion, "Who will win NBA MVP? Nikola Jokic won.")

        // Call 162 settled binary Yes/No markets (feed card + market page)
        let yesSettledCardJson = """
        {
            "id": 9004,
            "name": "Will the Fed cut rates in June?",
            "resolved": true,
            "winner": "Yes",
            "top_outcomes": [
                { "id": 1, "name": "Yes", "probability": 1.0 },
                { "id": 2, "name": "No", "probability": 0.0 }
            ]
        }
        """
        let yesCard = try decoder.decode(FeedFuturesData.self, from: Data(yesSettledCardJson.utf8))
        XCTAssertEqual(futuresShareMessage(for: yesCard), "Will the Fed cut rates in June? Happened.")

        let noSettledCardJson = """
        {
            "id": 9005,
            "name": "Will the Fed cut rates in June?",
            "resolved": true,
            "winner": "No",
            "top_outcomes": [
                { "id": 1, "name": "Yes", "probability": 0.0 },
                { "id": 2, "name": "No", "probability": 1.0 }
            ]
        }
        """
        let noCard = try decoder.decode(FeedFuturesData.self, from: Data(noSettledCardJson.utf8))
        XCTAssertEqual(futuresShareMessage(for: noCard), "Will the Fed cut rates in June? Did not happen.")

        let yesSettledDetailJson = """
        {
            "id": 9004,
            "name": "Will the Fed cut rates in June?",
            "status": "resolved",
            "outcomes": [
                { "id": 1, "name": "Yes", "probability": 1.0, "is_winner": true, "resolution_source": "settlement_sync" },
                { "id": 2, "name": "No", "probability": 0.0, "is_winner": false, "resolution_source": "settlement_sync" }
            ]
        }
        """
        let yesDetail = try decoder.decode(FuturesMarketDetail.self, from: Data(yesSettledDetailJson.utf8))
        XCTAssertEqual(futuresDetailShareMessage(yesDetail), "Will the Fed cut rates in June? Happened.")

        let noSettledDetailJson = """
        {
            "id": 9005,
            "name": "Will the Fed cut rates in June?",
            "status": "resolved",
            "outcomes": [
                { "id": 1, "name": "Yes", "probability": 0.0, "is_winner": false, "resolution_source": "settlement_sync" },
                { "id": 2, "name": "No", "probability": 1.0, "is_winner": true, "resolution_source": "settlement_sync" }
            ]
        }
        """
        let noDetail = try decoder.decode(FuturesMarketDetail.self, from: Data(noSettledDetailJson.utf8))
        XCTAssertEqual(futuresDetailShareMessage(noDetail), "Will the Fed cut rates in June? Did not happen.")
    }

    // MARK: - Sets / Collections / Themes & Decoding

    func testBundleAndCollectionPageSentences() {
        let questionMembers = [
            BundleShareMember656A(name: "Nov 2026", leaderLabel: "Yes", percentText: "18%"),
            BundleShareMember656A(name: "Jan 2027", leaderLabel: "Yes", percentText: "32%")
        ]
        XCTAssertEqual(
            buildCollectionPageShareSentence656A(
                title: "When will X launch?",
                isTheme: false,
                isPairedComparison: false,
                members: questionMembers
            ),
            "When will X launch? Jan 2027, 32% chance."
        )

        // Settled first member is never sent as a chance; picks open leader instead (or fallback if none open)
        let settledFirstMembers = [
            BundleShareMember656A(name: "Jan 2026", leaderLabel: "Yes", percentText: "99%", isResolved: true),
            BundleShareMember656A(name: "Nov 2026", leaderLabel: "Yes", percentText: "18%"),
            BundleShareMember656A(name: "Jan 2027", leaderLabel: "Yes", percentText: "32%")
        ]
        XCTAssertEqual(
            buildCollectionPageShareSentence656A(
                title: "When will X launch?",
                isTheme: false,
                isPairedComparison: false,
                members: settledFirstMembers
            ),
            "When will X launch? Jan 2027, 32% chance."
        )
        XCTAssertEqual(
            buildCollectionPageShareSentence656A(
                title: "When will X launch?",
                isTheme: false,
                isPairedComparison: false,
                members: [BundleShareMember656A(name: "Jan 2026", leaderLabel: "Yes", percentText: "99%", isResolved: true)]
            ),
            "When will X launch?"
        )

        // With non-question single-row label + shortName (Call 159 single comparison)
        let comparisonMembers = [
            BundleShareMember656A(name: "Kevin Warsh", leaderLabel: "Yes", percentText: "64%"),
            BundleShareMember656A(name: "Christopher Waller", leaderLabel: "Yes", percentText: "22%")
        ]
        XCTAssertEqual(
            buildCollectionPageShareSentence656A(
                title: "Who will be the next Fed Chair?",
                shortName: "Next Fed Chair",
                isTheme: false,
                isPairedComparison: true,
                members: comparisonMembers
            ),
            "Next Fed Chair: Kevin Warsh, 64% chance."
        )

        // Theme set always omits a single-outcome leader
        XCTAssertEqual(
            buildCollectionPageShareSentence656A(
                title: "Fed & Macro",
                isTheme: true,
                isPairedComparison: false,
                members: comparisonMembers
            ),
            "Fed & Macro on Bain Luck."
        )
    }

    func testDecodesShortNameAndShortLabelFromSnakeCaseJSON() throws {
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase

        let themeRefJson = """
        {
            "slug": "next-fed-chair",
            "name": "Who will be the next Fed Chair?",
            "revision": 1,
            "collection_count": 4,
            "short_name": "Next Fed Chair"
        }
        """
        let ref = try JSONDecoder().decode(FeedThemeCollectionRef.self, from: Data(themeRefJson.utf8))
        XCTAssertEqual(ref.shortName, "Next Fed Chair")

        let headerJson = """
        {
            "id": 42,
            "slug": "next-fed-chair",
            "name": "Who will be the next Fed Chair?",
            "kind": "collection",
            "member_count": 4,
            "short_name": "Next Fed Chair"
        }
        """
        let header = try decoder.decode(ContainerHubHeader.self, from: Data(headerJson.utf8))
        XCTAssertEqual(header.shortName, "Next Fed Chair")
    }

    @MainActor
    func testSettledSetMemberUsesWebStatusesAndWinnerAcrossBothSetBuilders() throws {
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase

        // 1) Shared predicate recognizes all web settled statuses and a winner present.
        XCTAssertTrue(isShareMemberSettled656A(status: "settled"))
        XCTAssertTrue(isShareMemberSettled656A(status: "closed"))
        XCTAssertTrue(isShareMemberSettled656A(status: "final"))
        XCTAssertTrue(isShareMemberSettled656A(status: "finalized"))
        XCTAssertTrue(isShareMemberSettled656A(status: "resolved"))
        XCTAssertTrue(isShareMemberSettled656A(status: "open", resolved: true))
        XCTAssertTrue(isShareMemberSettled656A(status: "open", winner: "Yes"))
        XCTAssertTrue(isShareMemberSettled656A(status: "open", hasWinnerOutcome: true))
        XCTAssertFalse(isShareMemberSettled656A(status: "open", resolved: false, winner: "  "))

        // 2) ShareURLs.bundleShareMessage excludes members with status "settled"/"closed"/"final" or a winner.
        let bundleItemsJson = """
        [
            {
                "type": "futures",
                "score": 0,
                "data": {
                    "id": 9101,
                    "name": "Will X launch by Jan 2026?",
                    "short_label": "Jan 2026",
                    "status": "closed",
                    "top_outcomes": [{ "id": 1, "name": "Yes", "probability": 0.99 }]
                }
            },
            {
                "type": "futures",
                "score": 0,
                "data": {
                    "id": 9102,
                    "name": "Will X launch by Jun 2026?",
                    "short_label": "Jun 2026",
                    "status": "open",
                    "winner": "Yes",
                    "top_outcomes": [{ "id": 2, "name": "Yes", "probability": 0.96 }]
                }
            },
            {
                "type": "futures",
                "score": 0,
                "data": {
                    "id": 9103,
                    "name": "Will X launch by Jan 2027?",
                    "short_label": "Jan 2027",
                    "status": "open",
                    "top_outcomes": [{ "id": 3, "name": "Yes", "probability": 0.34 }]
                }
            }
        ]
        """
        let bundleItems = try decoder.decode([FeedItem].self, from: Data(bundleItemsJson.utf8))
        XCTAssertEqual(
            bundleShareMessage(
                title: "When will X launch?",
                items: bundleItems,
                kind: "collection",
                collectionRef: nil
            ),
            "When will X launch? Jan 2027, 34% chance."
        )

        // 3) ContainerHubPresentation.shareSentence excludes members with "settled"/"final" or a winner.
        let hubJson = """
        {
            "slug": "when-will-x-launch",
            "state": "published",
            "revision": 1,
            "container": {
                "id": 9200,
                "slug": "when-will-x-launch",
                "name": "When will X launch?",
                "kind": "roundup",
                "member_count": 4
            },
            "children": [],
            "sections": [
                {
                    "class": "markets",
                    "title": "Questions",
                    "count": 4,
                    "members": [
                        {
                            "type": "market",
                            "id": 9101,
                            "short_label": "Jan 2026",
                            "destination": { "kind": "market", "id": 9101, "api": "/api/futures/9101" },
                            "card": {
                                "id": 9101,
                                "name": "Will X launch by Jan 2026?",
                                "short_label": "Jan 2026",
                                "status": "settled",
                                "top_outcomes": [{ "id": 1, "name": "Yes", "probability": 0.99 }]
                            }
                        },
                        {
                            "type": "market",
                            "id": 9102,
                            "short_label": "Jun 2026",
                            "destination": { "kind": "market", "id": 9102, "api": "/api/futures/9102" },
                            "card": {
                                "id": 9102,
                                "name": "Will X launch by Jun 2026?",
                                "short_label": "Jun 2026",
                                "status": "open",
                                "winner": "Yes",
                                "top_outcomes": [{ "id": 2, "name": "Yes", "probability": 0.97, "is_winner": true }]
                            }
                        },
                        {
                            "type": "market",
                            "id": 9103,
                            "short_label": "Jan 2027",
                            "destination": { "kind": "market", "id": 9103, "api": "/api/futures/9103" },
                            "card": {
                                "id": 9103,
                                "name": "Will X launch by Jan 2027?",
                                "short_label": "Jan 2027",
                                "status": "final",
                                "top_outcomes": [{ "id": 3, "name": "Yes", "probability": 0.88 }]
                            }
                        },
                        {
                            "type": "market",
                            "id": 9104,
                            "short_label": "Jul 2027",
                            "destination": { "kind": "market", "id": 9104, "api": "/api/futures/9104" },
                            "card": {
                                "id": 9104,
                                "name": "Will X launch by Jul 2027?",
                                "short_label": "Jul 2027",
                                "status": "open",
                                "top_outcomes": [{ "id": 4, "name": "Yes", "probability": 0.41 }]
                            }
                        }
                    ]
                }
            ]
        }
        """
        let hubResponse = try decoder.decode(ContainerHubResponse.self, from: Data(hubJson.utf8))
        let presentation = ContainerHubPresentation(response: hubResponse)
        XCTAssertEqual(presentation.shareSentence, "When will X launch? Jul 2027, 41% chance.")
    }
}
