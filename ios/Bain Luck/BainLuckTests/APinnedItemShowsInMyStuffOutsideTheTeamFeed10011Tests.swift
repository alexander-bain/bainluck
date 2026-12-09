import SwiftUI
import XCTest
@testable import Bain_Luck

/// #10011 — Build 33: Manage pins listed every saved item, but My Stuff drew a
/// pin only when the followed-team feed also carried it, so pinned markets and
/// other sports' games had no content anywhere.
@MainActor
final class APinnedItemShowsInMyStuffOutsideTheTeamFeed10011Tests: XCTestCase {
    private let game = SavedPin(type: "event", value: 501)
    private let market = SavedPin(type: "future", value: 902)
    private let teamGame = SavedPin(type: "event", value: 77)

    private func decode<T: Decodable>(_ type: T.Type, _ json: String) throws -> T {
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        return try decoder.decode(type, from: Data(json.utf8))
    }

    private func eventDetail(_ id: Int = 501, status: String = "live") throws -> EventDetail {
        try decode(EventDetail.self, #"""
        {"id": \#(id), "home_team": "Kansas City Chiefs", "away_team": "Buffalo Bills",
         "commence_time": "2026-10-04T20:25:00+00:00", "status": "\#(status)",
         "home_score": 14, "away_score": 10,
         "current_odds": {"home_probability": 0.64, "away_probability": 0.36}}
        """#)
    }

    private func marketDetail(winner: Bool = false) throws -> FuturesMarketDetail {
        try decode(FuturesMarketDetail.self, #"""
        {"id": 902, "name": "Who will win the 2026 World Series?", "status": "open",
         "llm_sport_category": "baseball", "outcome_count": 5,
         "outcomes": [
           {"id": 1, "name": "Dodgers", "probability": 0.31},
           {"id": 2, "name": "Yankees", "probability": 0.22, "is_winner": \#(winner)},
           {"id": 3, "name": "Phillies", "probability": 0.18},
           {"id": 4, "name": "Mets", "probability": null},
           {"id": 5, "name": "Brewers", "probability": 0.12}
         ]}
        """#)
    }

    private func feedItem(eventID: Int) throws -> FeedItem {
        try decode(FeedItem.self, #"""
        {"type": "event", "score": 80, "reason": "Your team",
         "data": {"id": \#(eventID), "home_team": "Boston Red Sox", "away_team": "New York Yankees", "status": "scheduled"}}
        """#)
    }

    // MARK: - The section: every pin, not the feed intersection

    func testPinsOutsideTheTeamFeedBecomeCardsInSavedOrder() throws {
        let content: [SavedPin: SavedPinContent] = [
            game: .event(FeedEventData(savedPinDetail: try eventDetail())),
            market: .market(FeedFuturesData(savedPinDetail: try marketDetail())),
        ]
        let section = SavedPinContent.section(pins: [game, market], feed: [], content: content)
        XCTAssertEqual(section.items.map(\.id), ["event-501", "futures-902"])
        XCTAssertEqual(section.items.map(\.type), ["event", "futures"])
        XCTAssertTrue(section.fallbacks.isEmpty)
    }

    /// Strawman: the Build 33 rule (feed ∩ saved IDs) shows nothing for these pins.
    func testControlTheBuild33FeedIntersectionShowsNoneOfThem() throws {
        let feed = [try feedItem(eventID: 77)]
        let intersection = feed.filter { $0.event.map { [501].contains($0.id) } ?? false }
        XCTAssertTrue(intersection.isEmpty)
        let section = SavedPinContent.section(
            pins: [game], feed: feed,
            content: [game: .event(FeedEventData(savedPinDetail: try eventDetail()))])
        XCTAssertEqual(section.items.map(\.id), ["event-501"])
    }

    func testAPinTheFeedAlreadyCarriesKeepsItsFeedCard() throws {
        let feed = [try feedItem(eventID: 77)]
        let section = SavedPinContent.section(pins: [teamGame], feed: feed, content: [:])
        XCTAssertEqual(section.items.map(\.id), ["event-77"])
        XCTAssertEqual(section.items.first?.reason, "Your team")
        XCTAssertTrue(section.fallbacks.isEmpty)
    }

    /// Acceptance 4 (Sol's bug bash, 10/1): the feed still carried event 801
    /// after its detail answered 410, and the section drew the stale feed card
    /// with no removable fallback.
    func testAGoneAnswerOutranksTheFeedCardForTheSameItem() async throws {
        let pin = SavedPin(type: "event", value: 801)
        let vm = SavedPinContentViewModel { _ in .unavailable }
        await vm.load([pin])
        let section = SavedPinContent.section(
            pins: [pin], feed: [try feedItem(eventID: 801)], content: vm.content)
        XCTAssertTrue(section.items.isEmpty)
        XCTAssertEqual(section.fallbacks, [pin])
    }

    /// Sol's review of b16dea19: a failed refresh overwrote the confirmed gone
    /// answer, and the section then revived the stale feed card.
    func testAFailedRefreshKeepsTheGoneAnswerSoTheFeedCardStaysDown() async throws {
        let pin = SavedPin(type: "event", value: 801)
        let offline = Flag()
        let vm = SavedPinContentViewModel { _ in await offline.value ? .failed : .unavailable }
        await vm.load([pin])
        await offline.set(true)
        await vm.load([pin], refresh: true)
        XCTAssertEqual(vm.content[pin]?.metadata, .unavailable)
        let section = SavedPinContent.section(
            pins: [pin], feed: [try feedItem(eventID: 801)], content: vm.content)
        XCTAssertTrue(section.items.isEmpty)
        XCTAssertEqual(section.fallbacks, [pin])
    }

    func testAFailedOrFreshReadKeepsTheFeedCard() throws {
        for answer in [SavedPinContent.failed, .event(FeedEventData(savedPinDetail: try eventDetail(77)))] {
            let section = SavedPinContent.section(
                pins: [teamGame], feed: [try feedItem(eventID: 77)], content: [teamGame: answer])
            XCTAssertEqual(section.items.map(\.id), ["event-77"])
            XCTAssertEqual(section.items.first?.reason, "Your team")
            XCTAssertTrue(section.fallbacks.isEmpty)
        }
    }

    func testUnloadedGoneAndFailedPinsStayListedAsFallbacks() {
        let gone = SavedPin(type: "event", value: 3)
        let section = SavedPinContent.section(
            pins: [game, market, gone], feed: [],
            content: [market: .failed, gone: .unavailable])
        XCTAssertTrue(section.items.isEmpty)
        XCTAssertEqual(section.fallbacks, [game, market, gone])
        XCTAssertEqual(gone.displayTitle(for: SavedPinContent.unavailable.metadata),
                       "A pinned game that's no longer listed")
    }

    func testContentOfTheWrongTypeIsNeverDrawnForAPin() throws {
        let section = SavedPinContent.section(
            pins: [SavedPin(type: "future", value: 501)], feed: [],
            content: [SavedPin(type: "future", value: 501): .event(FeedEventData(savedPinDetail: try eventDetail()))])
        XCTAssertTrue(section.items.isEmpty)
        XCTAssertEqual(section.fallbacks.count, 1)
    }

    // MARK: - The card models

    func testTheGameCardCarriesTheDetailPayloadsStateScoreAndBlend() throws {
        let card = FeedEventData(savedPinDetail: try eventDetail(status: "final"))
        XCTAssertEqual(card.id, 501)
        XCTAssertEqual(card.awayTeam, "Buffalo Bills")
        XCTAssertEqual(card.status, "final")
        XCTAssertEqual(card.homeScore, 14)
        XCTAssertEqual(card.awayScore, 10)
        XCTAssertEqual(card.currentOdds?.homeProbability, 0.64)
    }

    func testTheMarketCardLeadsWithTheHighestPricedOutcomes() throws {
        let card = FeedFuturesData(savedPinDetail: try marketDetail())
        XCTAssertEqual(card.topOutcomes?.map(\.name), ["Dodgers", "Yankees", "Phillies"])
        XCTAssertEqual(card.topOutcomes?.map(\.rank), [1, 2, 3])
        XCTAssertEqual(card.outcomeCount, 5)
        XCTAssertNil(card.winner)
        XCTAssertFalse(FeedLifecycle.futuresIsSettled(card, now: Date(timeIntervalSince1970: 0)))
    }

    func testAGradedMarketLeadsWithItsWinnerAndReadsSettled() throws {
        let card = FeedFuturesData(savedPinDetail: try marketDetail(winner: true))
        XCTAssertEqual(card.topOutcomes?.first?.name, "Yankees")
        XCTAssertEqual(card.winner, "Yankees")
        XCTAssertTrue(FeedLifecycle.futuresIsSettled(card, now: Date(timeIntervalSince1970: 0)))
    }

    func testSportsAndMyStuffShowTheSameFiveTitleRows13500() throws {
        let rows = #"""
        {"id": 1, "name": "San Francisco 49ers", "probability": 0.20, "rendered_percent": 20},
        {"id": 2, "name": "Buffalo Bills", "probability": 0.16, "rendered_percent": 16},
        {"id": 3, "name": "Chicago Bears", "probability": 0.09, "rendered_percent": 9},
        {"id": 4, "name": "Kansas City Chiefs", "probability": 0.08, "rendered_percent": 8},
        {"id": 5, "name": "Cincinnati Bengals", "probability": 0.07, "rendered_percent": 7}
        """#
        let detail = try decode(FuturesMarketDetail.self, #"""
        {"id": 86832, "name": "NFL Super Bowl Winner", "status": "open",
         "preview_outcome_limit": 5,
         "outcomes": [{"id": 6, "name": "Denver", "probability": 0.04}, \#(rows)]}
        """#)
        let sports = try decode(FeedFuturesData.self, #"""
        {"id": 86832, "name": "NFL Super Bowl Winner", "status": "open",
         "preview_outcome_limit": 5, "top_outcomes": [\#(rows)], "outcome_count": 6}
        """#)
        let pin = SavedPin(type: "future", value: detail.id)
        let state = MyStuffPinnedSlotState14337.resolve(
            pin: pin,
            feed: [],
            content: [pin: .market(FeedFuturesData(savedPinDetail: detail))]
        )
        guard case .market(let saved) = state else {
            return XCTFail("The pinned slot should use the market detail")
        }
        XCTAssertTrue(MyStuffPinnedSlotLayout14337.usesExpandedMarketPreview(for: pin))
        XCTAssertFalse(MyStuffPinnedSlotLayout14337.usesExpandedMarketPreview(for: market))
        let sportsRows = FuturesCardView(futures: sports).displayedOutcomes.rows
        let savedRows = FuturesCardView(futures: saved).displayedOutcomes.rows
        XCTAssertEqual(sportsRows.map(\.id), [1, 2, 3, 4, 5])
        XCTAssertEqual(savedRows.map(\.id), sportsRows.map(\.id))
        XCTAssertEqual(savedRows.compactMap(\.renderedPercent), [20, 16, 9, 8, 7])
        XCTAssertEqual(savedRows.map(\.probability), sportsRows.map(\.probability))

        let defaults = try XCTUnwrap(UserDefaults(suiteName: "bainluck.tests.13500.\(UUID())"))
        let pinManager = PinManager(defaults: defaults)
        var savedWithSources = saved
        savedWithSources.sourceMark = try decode(SourceMark.self, #"""
        {"state":"blend","sources":[
            {"key":"kalshi","name":"Kalshi","probability":0.20},
            {"key":"polymarket","name":"Polymarket","probability":0.20}
        ]}
        """#)
        for size in DynamicTypeSize.allCases {
            let titleCard = UIHostingController(
                rootView: FuturesCardView(futures: savedWithSources)
                    .environmentObject(pinManager)
                    .environment(\.dynamicTypeSize, size)
            )
            let cardHeight = titleCard.sizeThatFits(in: CGSize(width: 334, height: 2_000)).height
            let reserved = MyStuffPinnedSlotLayout14337.slotHeight(for: pin, dynamicTypeSize: size)
            XCTAssertGreaterThan(cardHeight, 0)
            XCTAssertLessThanOrEqual(cardHeight + 16, reserved, "Five rows must fit at \(size)")
            XCTAssertEqual(
                MyStuffPinnedSlotLayout14337.slotHeight(for: market, dynamicTypeSize: size),
                MyStuffPinnedSlotLayout14337.slotHeight(for: "future", dynamicTypeSize: size)
            )
        }

        var compact = sports
        compact.previewOutcomeLimit = nil
        XCTAssertEqual(FuturesCardView(futures: compact).displayedOutcomes.rows.count, 3)
    }

    // MARK: - Hydration

    private actor Calls {
        var pins: [SavedPin] = []
        func record(_ pin: SavedPin) { pins.append(pin) }
    }

    func testEverySavedPinIsReadWithoutAnyTeamFeed() async throws {
        let calls = Calls()
        let detail = try eventDetail()
        let vm = SavedPinContentViewModel { pin in
            await calls.record(pin)
            return pin.type == "event" ? .event(FeedEventData(savedPinDetail: detail)) : .unavailable
        }
        await vm.load([game, market])
        let read = await calls.pins
        XCTAssertEqual(Set(read), [game, market])
        XCTAssertTrue(vm.content[game]?.hasCard == true)
        XCTAssertEqual(vm.content[market]?.metadata, .unavailable)
    }

    func testARemovedPinDropsItsCardAndAKnownPinIsNotReReadWithoutRefresh() async throws {
        let calls = Calls()
        let detail = try eventDetail()
        let vm = SavedPinContentViewModel { pin in
            await calls.record(pin)
            return .event(FeedEventData(savedPinDetail: detail))
        }
        await vm.load([game, teamGame])
        await vm.load([game])
        XCTAssertNil(vm.content[teamGame])
        let read = await calls.pins
        XCTAssertEqual(read.filter { $0 == game }.count, 1)
    }

    func testRefreshRereadsButAFailedRereadKeepsTheLastCard() async throws {
        let detail = try eventDetail()
        let fail = Flag()
        let vm = SavedPinContentViewModel { _ in
            await fail.value ? .failed : .event(FeedEventData(savedPinDetail: detail))
        }
        await vm.load([game])
        await fail.set(true)
        await vm.load([game], refresh: true)
        XCTAssertTrue(vm.content[game]?.hasCard == true)
    }

    func testRefreshReplacesACardWhoseItemIsGone() async throws {
        let detail = try eventDetail()
        let gone = Flag()
        let vm = SavedPinContentViewModel { _ in
            await gone.value ? .unavailable : .event(FeedEventData(savedPinDetail: detail))
        }
        await vm.load([game])
        await gone.set(true)
        await vm.load([game], refresh: true)
        XCTAssertEqual(vm.content[game]?.metadata, .unavailable)
    }

    func testRetryReadsOnlyFailedPins() async throws {
        let calls = Calls()
        let detail = try eventDetail()
        let first = Flag()
        let market = market
        let vm = SavedPinContentViewModel { pin in
            await calls.record(pin)
            if pin == market, !(await first.value) { return .failed }
            return pin.type == "event" ? .event(FeedEventData(savedPinDetail: detail)) : .unavailable
        }
        await vm.load([game, market])
        XCTAssertEqual(vm.content[market]?.metadata, .failed)
        await first.set(true)
        await vm.load([game, market], retryFailed: true)
        let read = await calls.pins
        XCTAssertEqual(read.filter { $0 == game }.count, 1)
        XCTAssertEqual(read.filter { $0 == market }.count, 2)
        XCTAssertEqual(vm.content[market]?.metadata, .unavailable)
    }

    func testResetClearsTheLastAccountsContent() async throws {
        let detail = try eventDetail()
        let vm = SavedPinContentViewModel { _ in .event(FeedEventData(savedPinDetail: detail)) }
        await vm.load([game])
        vm.reset()
        XCTAssertTrue(vm.content.isEmpty)
    }

    // MARK: - #15187: board + condition-twin container_member collapse to one row in My Stuff

    func testBoardAndConditionTwinMemberCollapseToBoardRowOnly() throws {
        let board = try decode(FuturesMarketDetail.self, #"""
        {"id": 900101, "name": "Harbor Gulls win the 2027 cup?", "market_type": "field",
         "group_id": "venue:harbor-gulls-2027", "status": "open", "outcome_count": 3,
         "outcomes": [
           {"id": 1, "name": "December 31, 2027", "probability": 0.795},
           {"id": 2, "name": "June 30, 2027", "probability": 0.725},
           {"id": 3, "name": "December 31, 2026", "probability": 0.26}
         ]}
        """#)
        let otherBoard = try decode(FuturesMarketDetail.self, #"""
        {"id": 900102, "name": "Silver Owls win the 2027 cup?", "market_type": "field",
         "group_id": "venue:silver-owls-2027", "status": "open", "outcome_count": 2,
         "outcomes": [
           {"id": 4, "name": "Yes", "probability": 0.42},
           {"id": 5, "name": "No", "probability": 0.58}
         ]}
        """#)
        let memberA = try decode(FuturesMarketDetail.self, #"""
        {"id": 900201, "name": "Harbor Gulls win before 2028?", "market_type": "container_member",
         "group_id": "venue:harbor-gulls-2027",
         "parent_ladder": {"id": 900101, "name": "Harbor Gulls win the 2027 cup"},
         "status": "open", "outcome_count": 2,
         "outcomes": [{"id": 11, "name": "Yes", "probability": 0.795}, {"id": 12, "name": "No", "probability": 0.205}]}
        """#)
        let memberB = try decode(FuturesMarketDetail.self, #"""
        {"id": 900202, "name": "Harbor Gulls win before 2027?", "market_type": "container_member",
         "group_id": "venue:harbor-gulls-2027",
         "parent_ladder": {"id": 900101, "name": "Harbor Gulls win the 2027 cup"},
         "status": "open", "outcome_count": 2,
         "outcomes": [{"id": 21, "name": "Yes", "probability": 0.26}, {"id": 22, "name": "No", "probability": 0.74}]}
        """#)
        let memberGroupOnly = try decode(FuturesMarketDetail.self, #"""
        {"id": 900203, "name": "Harbor Gulls win regular season?", "market_type": "container_member",
         "group_id": "venue:harbor-gulls-2027",
         "status": "open", "outcome_count": 2,
         "outcomes": [{"id": 31, "name": "Yes", "probability": 0.61}, {"id": 32, "name": "No", "probability": 0.39}]}
        """#)
        let memberOtherGroup = try decode(FuturesMarketDetail.self, #"""
        {"id": 900204, "name": "Maple Falcons win the 2027 cup?", "market_type": "container_member",
         "group_id": "venue:other-cup-2027",
         "status": "open", "outcome_count": 2,
         "outcomes": [{"id": 41, "name": "Yes", "probability": 0.33}, {"id": 42, "name": "No", "probability": 0.67}]}
        """#)

        XCTAssertEqual(board.groupId, "venue:harbor-gulls-2027")
        XCTAssertEqual(memberA.parentLadder?.id, 900101)

        let boardPin = SavedPin(type: "future", value: 900101)
        let otherBoardPin = SavedPin(type: "future", value: 900102)
        let memberAPin = SavedPin(type: "future", value: 900201)
        let memberBPin = SavedPin(type: "future", value: 900202)
        let groupOnlyPin = SavedPin(type: "future", value: 900203)
        let otherGroupPin = SavedPin(type: "future", value: 900204)
        let content: [SavedPin: SavedPinContent] = [
            boardPin: .market(FeedFuturesData(savedPinDetail: board)),
            otherBoardPin: .market(FeedFuturesData(savedPinDetail: otherBoard)),
            memberAPin: .market(FeedFuturesData(savedPinDetail: memberA)),
            memberBPin: .market(FeedFuturesData(savedPinDetail: memberB)),
            groupOnlyPin: .market(FeedFuturesData(savedPinDetail: memberGroupOnly)),
            otherGroupPin: .market(FeedFuturesData(savedPinDetail: memberOtherGroup)),
        ]

        // 1. Board + member -> collapses to board row only
        let bothSection = SavedPinContent.section(pins: [memberAPin, boardPin], feed: [], content: content)
        XCTAssertEqual(bothSection.items.map(\.id), ["futures-900101"])

        // 2. Member alone -> stays 1 row
        let aloneSection = SavedPinContent.section(pins: [memberAPin], feed: [], content: content)
        XCTAssertEqual(aloneSection.items.map(\.id), ["futures-900201"])

        // 3. Two distinct members without board -> stay 2 rows
        let twoMembersSection = SavedPinContent.section(pins: [memberAPin, memberBPin], feed: [], content: content)
        XCTAssertEqual(twoMembersSection.items.map(\.id), ["futures-900201", "futures-900202"])

        // 4. group_id-only branch (no parent_ladder): matching board collapses; non-matching stays
        let groupOnlyMatch = SavedPinContent.section(pins: [groupOnlyPin, boardPin], feed: [], content: content)
        XCTAssertEqual(groupOnlyMatch.items.map(\.id), ["futures-900101"])
        let groupOnlyKeep = SavedPinContent.section(pins: [otherGroupPin, boardPin], feed: [], content: content)
        XCTAssertEqual(groupOnlyKeep.items.map(\.id), ["futures-900204", "futures-900101"])

        // 5. Lesson 553: loaded member never draws then vanishes while other pinned futures are unloaded
        let partialParentLoaded: [SavedPin: SavedPinContent] = [
            memberAPin: .market(FeedFuturesData(savedPinDetail: memberA)),
        ]
        XCTAssertEqual(
            SavedPinContent.dedupePins([memberAPin, boardPin], content: partialParentLoaded),
            [boardPin]
        )

        let partialGroupLoaded: [SavedPin: SavedPinContent] = [
            otherGroupPin: .market(FeedFuturesData(savedPinDetail: memberOtherGroup)),
        ]
        XCTAssertEqual(
            SavedPinContent.dedupePins([otherGroupPin, otherBoardPin], content: partialGroupLoaded),
            [otherBoardPin]
        )
        XCTAssertEqual(
            SavedPinContent.dedupePins([otherGroupPin, otherBoardPin], content: content),
            [otherGroupPin, otherBoardPin]
        )
    }

    private actor Flag {
        var value = false
        func set(_ v: Bool) { value = v }
    }
}
