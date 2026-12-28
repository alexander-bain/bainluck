import Foundation
import XCTest
@testable import Bain_Luck

final class DailyGameChallengeLink639ATests: XCTestCase {

    func testCleanNicknameMatchesWebsiteRulesAndSuppressesEmptyOrYou() {
        XCTAssertEqual(DailyGameChallengeLink639A.cleanNickname("  Sam   "), "Sam")
        XCTAssertEqual(DailyGameChallengeLink639A.cleanNickname("O\u{2019}Connor"), "O'Connor")
        XCTAssertEqual(DailyGameChallengeLink639A.cleanNickname("Sam\n\t  Lee\u{007F}"), "Sam Lee")
        XCTAssertEqual(DailyGameChallengeLink639A.cleanNickname("Alexander Bain"), "Alexander Ba")
        XCTAssertEqual(DailyGameChallengeLink639A.cleanNickname("Alex  "), "Alex")
        XCTAssertNil(DailyGameChallengeLink639A.cleanNickname(nil))
        XCTAssertNil(DailyGameChallengeLink639A.cleanNickname("   \n\t "))
        XCTAssertNil(DailyGameChallengeLink639A.cleanNickname("You"))
        XCTAssertNil(DailyGameChallengeLink639A.cleanNickname("  you "))
    }

    func testBuildURLIncludesScoreAlwaysAndNameWhenPresent() throws {
        let unnamed = DailyGameChallengeLink639A.buildURL(
            score: 165,
            maxScore: 225,
            playerName: nil,
            day: "2026-12-04",
            groupCode: nil
        )
        let unnamedComponents = try XCTUnwrap(URLComponents(url: unnamed, resolvingAgainstBaseURL: false))
        XCTAssertEqual(unnamedComponents.host, "www.bainluck.com")
        let unnamedItems = Dictionary(
            uniqueKeysWithValues: (unnamedComponents.queryItems ?? []).compactMap { item in
                item.value.map { (item.name, $0) }
            }
        )
        XCTAssertEqual(unnamedComponents.path, "/guess")
        XCTAssertNil(unnamedItems["group"])
        XCTAssertEqual(unnamedItems["day"], "2026-12-04")
        XCTAssertNil(unnamedItems["n"])
        XCTAssertEqual(unnamedItems["s"], "165")

        let namedWithGroup = DailyGameChallengeLink639A.buildURL(
            score: 165,
            maxScore: 225,
            playerName: "  Sam   ",
            day: "2026-12-04",
            groupCode: "crew-8f2a"
        )
        let namedComponents = try XCTUnwrap(URLComponents(url: namedWithGroup, resolvingAgainstBaseURL: false))
        XCTAssertEqual(namedComponents.host, "www.bainluck.com")
        XCTAssertEqual(
            namedComponents.queryItems?.map(\.name),
            ["group", "day", "n", "s", "utm_source", "utm_medium", "utm_campaign", "content_type", "item_id"]
        )
        let namedItems = Dictionary(
            uniqueKeysWithValues: (namedComponents.queryItems ?? []).compactMap { item in
                item.value.map { (item.name, $0) }
            }
        )
        XCTAssertEqual(namedItems["group"], "crew-8f2a")
        XCTAssertEqual(namedItems["day"], "2026-12-04")
        XCTAssertEqual(namedItems["n"], "Sam")
        XCTAssertEqual(namedItems["s"], "165")
    }

    func testBuildURLDropsOutOfRangeScoreAndYouPlaceholderName() throws {
        let badScore = DailyGameChallengeLink639A.buildURL(
            score: 300,
            maxScore: 225,
            playerName: "You",
            day: "2026-12-04"
        )
        let badComponents = try XCTUnwrap(URLComponents(url: badScore, resolvingAgainstBaseURL: false))
        let badItems = Dictionary(
            uniqueKeysWithValues: (badComponents.queryItems ?? []).compactMap { item in
                item.value.map { (item.name, $0) }
            }
        )
        XCTAssertNil(badItems["n"])
        XCTAssertNil(badItems["s"])
        XCTAssertEqual(badItems["day"], "2026-12-04")

        let negativeScore = DailyGameChallengeLink639A.buildURL(
            score: -5,
            maxScore: 225,
            playerName: "Sam"
        )
        let negComponents = try XCTUnwrap(URLComponents(url: negativeScore, resolvingAgainstBaseURL: false))
        let negItems = Dictionary(
            uniqueKeysWithValues: (negComponents.queryItems ?? []).compactMap { item in
                item.value.map { (item.name, $0) }
            }
        )
        XCTAssertEqual(negItems["n"], "Sam")
        XCTAssertNil(negItems["s"])
    }

    func testChallengeShareTextEmbedsChallengeURLForNamedAndUnnamedFinishers() {
        let namedText = DailyGameCopy12619.challengeShareText(
            score: 165,
            maxScore: 225,
            playerName: "Sam",
            day: "2026-12-04",
            groupCode: "crew-8f2a"
        )
        XCTAssertTrue(namedText.contains("I scored 165 / 225 on Oddly Fun. Think you can beat it?"))
        XCTAssertTrue(namedText.contains("https://www.bainluck.com/guess?group=crew-8f2a&day=2026-12-04&n=Sam&s=165&utm_source=share&utm_medium=native&utm_campaign=game&content_type=game&item_id=2026-12-04"))

        let unnamedText = DailyGameCopy12619.challengeShareText(
            score: 140,
            maxScore: 225,
            playerName: nil,
            day: "2026-12-04"
        )
        XCTAssertTrue(unnamedText.contains("I scored 140 / 225 on Oddly Fun. Think you can beat it?"))
        XCTAssertTrue(unnamedText.contains("https://www.bainluck.com/guess?day=2026-12-04&s=140&utm_source=share&utm_medium=native&utm_campaign=game&content_type=game&item_id=2026-12-04"))
        XCTAssertFalse(unnamedText.contains("?n=") || unnamedText.contains("&n="))
    }
}
