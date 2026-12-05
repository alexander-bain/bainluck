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
        XCTAssertNil(formatOpenSharePercentText656A("  "))
    }

    // MARK: - Games

    func testGameSentencesCoverTwoWayThreeWayFinishedAndFallbacks() {
        XCTAssertEqual(
            eventShareMessage(away: "Duke", home: "UNC", awayPercent: 61, homePercent: 39),
            "Duke 61% chance, UNC 39%."
        )
        XCTAssertEqual(
            eventShareMessage(away: "Arsenal", home: "Chelsea", awayPercent: 48, homePercent: 27, drawPercent: 25),
            "Arsenal 48% chance, Chelsea 27%, draw 25%."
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
            "When will X launch? Nov 2026, 18% chance."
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
}
