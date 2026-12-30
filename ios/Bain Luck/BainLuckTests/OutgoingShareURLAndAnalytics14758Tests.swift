import Foundation
import XCTest
@testable import Bain_Luck

/// #14758 — The one outgoing share-link builder for the iOS/macOS app and its `"share"` analytics event.
///
/// Matches `frontend/lib/share.ts` (`utm_source=share`, `utm_medium=native`, `utm_campaign=<surface>`,
/// `content_type`, `item_id`) and the website's `"share"` analytics event (`ShareParams`).
final class OutgoingShareURLAndAnalytics14758Tests: XCTestCase {

    func testStampsCanonicalParamsForEveryOutgoingSurface() throws {
        for surface in OutgoingShareSurface14758.allCases {
            let url = buildOutgoingShareURL14758(
                path: "/events/15327537",
                surface: surface,
                contentType: .event,
                itemId: "15327537"
            )
            let components = try XCTUnwrap(URLComponents(url: url, resolvingAgainstBaseURL: false))
            let items = queryDict(components)
            XCTAssertEqual(components.host, "www.bainluck.com")
            XCTAssertEqual(components.path, "/events/15327537")
            XCTAssertEqual(items["utm_source"], "share")
            XCTAssertEqual(items["utm_medium"], "native")
            XCTAssertEqual(items["utm_campaign"], surface.rawValue)
            XCTAssertEqual(items["content_type"], "event")
            XCTAssertEqual(items["item_id"], "15327537")
        }
    }

    func testPreservesExtraParamsAndFragmentAndPreventsOverrides() throws {
        let url = buildOutgoingShareURL14758(
            path: "guess?utm_source=evil&utm_medium=web&keep=1",
            surface: .game,
            contentType: .game,
            itemId: "  2026-12-04  ",
            params: [
                ("utm_source", "override"),
                ("utm_campaign", "override"),
                ("group", "crew-8f2a"),
                ("empty", ""),
                ("nilVal", nil),
            ],
            fragment: "#g-crew-8f2a"
        )
        let components = try XCTUnwrap(URLComponents(url: url, resolvingAgainstBaseURL: false))
        let items = queryDict(components)
        XCTAssertEqual(components.path, "/guess")
        XCTAssertEqual(components.fragment, "g-crew-8f2a")
        XCTAssertEqual(items["keep"], "1")
        XCTAssertEqual(items["group"], "crew-8f2a")
        XCTAssertNil(items["empty"])
        XCTAssertNil(items["nilVal"])
        XCTAssertEqual(items["utm_source"], "share")
        XCTAssertEqual(items["utm_medium"], "native")
        XCTAssertEqual(items["utm_campaign"], "game")
        XCTAssertEqual(items["content_type"], "game")
        XCTAssertEqual(items["item_id"], "2026-12-04")
    }

    func testEventFuturesCollectionAndChallengeHelpersRouteThroughBuilder() throws {
        let pageEvent = try XCTUnwrap(URLComponents(string: eventShareURL(42, surface: .page)))
        XCTAssertEqual(pageEvent.host, "www.bainluck.com")
        XCTAssertEqual(pageEvent.path, "/events/42")
        XCTAssertEqual(queryDict(pageEvent)["utm_campaign"], "page")
        XCTAssertEqual(queryDict(pageEvent)["content_type"], "event")
        XCTAssertEqual(queryDict(pageEvent)["item_id"], "42")

        let myStuffFutures = try XCTUnwrap(URLComponents(string: futuresShareURL(99, surface: .myStuff)))
        XCTAssertEqual(myStuffFutures.host, "www.bainluck.com")
        XCTAssertEqual(myStuffFutures.path, "/futures/99")
        XCTAssertEqual(queryDict(myStuffFutures)["utm_campaign"], "my_stuff")
        XCTAssertEqual(queryDict(myStuffFutures)["content_type"], "futures")
        XCTAssertEqual(queryDict(myStuffFutures)["item_id"], "99")

        let menuCollection = try XCTUnwrap(URLComponents(string: collectionShareURL("oscars-2027", surface: .menu)))
        XCTAssertEqual(menuCollection.host, "www.bainluck.com")
        XCTAssertEqual(menuCollection.path, "/containers/oscars-2027")
        XCTAssertEqual(queryDict(menuCollection)["utm_campaign"], "menu")
        XCTAssertEqual(queryDict(menuCollection)["content_type"], "collection")
        XCTAssertEqual(queryDict(menuCollection)["item_id"], "oscars-2027")

        let dailyURL = DailyGameChallengeLink639A.buildURL(
            score: 180,
            maxScore: 225,
            playerName: "Sam",
            day: "2026-12-04",
            groupCode: "crew8f2a99"
        )
        let daily = try XCTUnwrap(URLComponents(url: dailyURL, resolvingAgainstBaseURL: false))
        XCTAssertEqual(daily.host, "www.bainluck.com")
        XCTAssertEqual(daily.path, "/guess")
        let dailyQuery = queryDict(daily)
        XCTAssertEqual(dailyQuery["group"], "crew8f2a99")
        XCTAssertEqual(dailyQuery["day"], "2026-12-04")
        XCTAssertEqual(dailyQuery["n"], "Sam")
        XCTAssertEqual(dailyQuery["s"], "180")
        XCTAssertEqual(dailyQuery["utm_source"], "share")
        XCTAssertEqual(dailyQuery["utm_medium"], "native")
        XCTAssertEqual(dailyQuery["utm_campaign"], "game")
        XCTAssertEqual(dailyQuery["content_type"], "game")
        XCTAssertEqual(dailyQuery["item_id"], "2026-12-04")

        // When day is absent, item_id is "daily" — never the private group code.
        let noDayWithGroup = DailyGameChallengeLink639A.buildURL(
            score: 165,
            maxScore: 225,
            playerName: "Sam",
            day: nil,
            groupCode: "crew8f2a99"
        )
        let noDayComponents = try XCTUnwrap(URLComponents(url: noDayWithGroup, resolvingAgainstBaseURL: false))
        XCTAssertEqual(noDayComponents.host, "www.bainluck.com")
        let noDayQuery = queryDict(noDayComponents)
        XCTAssertEqual(noDayQuery["group"], "crew8f2a99")
        XCTAssertEqual(noDayQuery["content_type"], "game")
        XCTAssertEqual(noDayQuery["item_id"], "daily")
        XCTAssertNotEqual(noDayQuery["item_id"], "crew8f2a99")
    }

    func testShareAnalyticsEventSurvivesPrivacySanitizeMatchingWebSchema() throws {
        XCTAssertTrue(AnalyticsPrivacy.allowedEventNames.contains("share"))

        let eventSanitized = try XCTUnwrap(AnalyticsPrivacy.sanitize(
            event: "share",
            parameters: [
                "content_type": "event",
                "item_id": "15327537",
                "method": "native",
                "item_name": "Buffalo Bills vs Kansas City Chiefs",
                "source_section": "event_detail",
                "url": "https://bainluck.com/events/15327537",
            ]
        ))
        XCTAssertEqual(eventSanitized["content_type"] as? String, "event")
        XCTAssertEqual(eventSanitized["item_id"] as? String, "15327537")
        XCTAssertEqual(eventSanitized["method"] as? String, "native")
        XCTAssertEqual(eventSanitized["item_name"] as? String, "Buffalo Bills vs Kansas City Chiefs")
        XCTAssertEqual(eventSanitized["source_section"] as? String, "event_detail")
        XCTAssertNil(eventSanitized["url"], "raw url stays hard-dropped by AnalyticsPrivacy")

        let slugSanitized = try XCTUnwrap(AnalyticsPrivacy.sanitize(
            event: "share",
            parameters: [
                "content_type": "collection",
                "item_id": "academy-awards-best-picture-2027",
                "method": "clipboard",
                "source_section": "menu",
            ]
        ))
        XCTAssertEqual(slugSanitized["item_id"] as? String, "academy-awards-best-picture-2027")
    }

    func testNoHandBuiltShareCampaignStringsOutsideShareURLs() throws {
        let appRoot = URL(fileURLWithPath: #filePath)
            .deletingLastPathComponent()
            .deletingLastPathComponent()
            .appendingPathComponent("Bain Luck")

        let enumerator = try XCTUnwrap(FileManager.default.enumerator(at: appRoot, includingPropertiesForKeys: nil))
        var offenders: [String] = []
        for case let fileURL as URL in enumerator where fileURL.pathExtension == "swift" {
            let filename = fileURL.lastPathComponent
            if filename == "ShareURLs.swift" { continue }
            let rawSource = try String(contentsOf: fileURL, encoding: .utf8)
            let codeOnly = rawSource
                .replacingOccurrences(of: "/\\*[\\s\\S]*?\\*/", with: "", options: .regularExpression)
                .components(separatedBy: .newlines)
                .map { line in
                    line.replacingOccurrences(of: "(?m)^\\s*//.*$", with: "", options: .regularExpression)
                }
                .joined(separator: "\n")
            if codeOnly.contains("utm_source=share") || codeOnly.contains("utm_medium=native") {
                offenders.append(filename)
            }
        }
        XCTAssertEqual(offenders, [], "All outgoing share URLs must come from ShareURLs.swift")
    }

    private func queryDict(_ components: URLComponents) -> [String: String] {
        Dictionary(
            uniqueKeysWithValues: (components.queryItems ?? []).compactMap { item in
                item.value.map { (item.name, $0) }
            }
        )
    }
}
