import Foundation
import XCTest
@testable import Bain_Luck

/// `#15868` Call 384 — Verifies `RodeoRules14919.spreadDeal` and `dealUnplayedFirst(cards:)`
/// against the server-built `shared/guess/deal_cases_call384.json` cases, plus fallback
/// cluster resolution (`cluster` -> `marketId` -> `id`) and `RodeoCard14919` decoding.
final class RodeoSpreadDealCall384Tests: XCTestCase {

    private struct SharedCaseCard: Decodable {
        let id: String
        let cluster: String?
        let marketId: Int?
        let topic: RodeoTopic14919

        enum CodingKeys: String, CodingKey {
            case id
            case cluster
            case marketId = "market_id"
            case topic
        }

        func toCard(answer: Int = 50) -> RodeoCard14919 {
            RodeoCard14919(
                id: id,
                marketId: marketId,
                topic: topic,
                prompt: "Made-up fixture card \(id)",
                sub: "Example market",
                answer: answer,
                cluster: cluster
            )
        }
    }

    private struct SharedDealCase: Decodable {
        let name: String
        let description: String
        let first: [SharedCaseCard]
        let rest: [SharedCaseCard]
        let expectedIds: [String]

        enum CodingKeys: String, CodingKey {
            case name
            case description
            case first
            case rest
            case expectedIds = "expected_ids"
        }
    }

    private struct SharedCasesFile: Decodable {
        let cases: [SharedDealCase]
    }

    private func loadSharedCases() throws -> [SharedDealCase] {
        let repoRoot = URL(fileURLWithPath: #filePath)
            .deletingLastPathComponent() // BainLuckTests
            .deletingLastPathComponent() // Bain Luck
            .deletingLastPathComponent() // ios
            .deletingLastPathComponent() // repo root
        let url = repoRoot.appendingPathComponent("shared/guess/deal_cases_call384.json")
        let data = try Data(contentsOf: url)
        let decoded = try JSONDecoder().decode(SharedCasesFile.self, from: data)
        return decoded.cases
    }

    func testSharedCasesMatchServerSpreadDealAndDealUnplayedFirst() throws {
        let cases = try loadSharedCases()
        XCTAssertGreaterThanOrEqual(cases.count, 12)

        for item in cases {
            let firstCards = item.first.map { $0.toCard() }
            let restCards = item.rest.map { $0.toCard() }

            let directOrder = RodeoRules14919.spreadDeal(first: firstCards, rest: restCards).map(\.id)
            XCTAssertEqual(directOrder, item.expectedIds, "\(item.name) spreadDeal")

            let combined = firstCards + restCards
            let playedIds = restCards.map(\.id)
            // `0.9999999` keeps `dealOrder` in input order `[0..<count]` so the spread rule alone decides.
            let unplayedOrderIndices = RodeoRules14919.dealUnplayedFirst(
                cards: combined,
                playedIds: playedIds,
                random: { 0.9999999 }
            )
            let unplayedOrder = unplayedOrderIndices.map { combined[$0].id }
            XCTAssertEqual(unplayedOrder, item.expectedIds, "\(item.name) dealUnplayedFirst")

            // Invariants: no card dropped, no duplicate, every `first` card before every `rest` card.
            let expectedSet = Set(combined.map(\.id))
            XCTAssertEqual(unplayedOrder.count, combined.count, "\(item.name) count")
            XCTAssertEqual(Set(unplayedOrder), expectedSet, "\(item.name) set")
            let restSet = Set(playedIds)
            if let firstRestIdx = unplayedOrder.firstIndex(where: { restSet.contains($0) }),
               let lastFirstIdx = unplayedOrder.lastIndex(where: { !restSet.contains($0) }) {
                XCTAssertLessThan(lastFirstIdx, firstRestIdx, "\(item.name) first before rest")
            }
        }
    }

    func testClusterFallbackUsesMarketIdThenIdAndDecodesWithOrWithoutCluster() throws {
        let withClusterJSON = """
        {
          "id": "srv-101",
          "card_id": 101,
          "market_id": 9001,
          "topic": "Sports",
          "prompt": "Will made-up home team win on Friday?",
          "sub": "Friday matchup",
          "answer": 62,
          "cluster": "event:555"
        }
        """
        let withoutClusterJSON = """
        {
          "id": "srv-102",
          "card_id": 102,
          "market_id": 9002,
          "topic": "Space and tech",
          "prompt": "Will made-up rocket reach orbit this week?",
          "sub": "Orbital window",
          "answer": 71
        }
        """
        let decoder = JSONDecoder()
        let c1 = try decoder.decode(RodeoCard14919.self, from: Data(withClusterJSON.utf8))
        let c2 = try decoder.decode(RodeoCard14919.self, from: Data(withoutClusterJSON.utf8))
        let c3 = RodeoCard14919(
            id: "srv-103",
            marketId: nil,
            topic: .worldAndMoney,
            prompt: "Made-up card without market",
            sub: "Context",
            answer: 44,
            cluster: "   "
        )
        let c4 = RodeoCard14919(
            id: "srv-104",
            marketId: 9002,
            topic: .screenAndMusic,
            prompt: "Second outcome on same market without cluster",
            sub: "Outcome B",
            answer: 38,
            cluster: ""
        )

        XCTAssertEqual(c1.cluster, "event:555")
        XCTAssertEqual(c1.dealCluster14919, "event:555")
        XCTAssertNil(c2.cluster)
        XCTAssertEqual(c2.dealCluster14919, "9002")
        XCTAssertEqual(c3.dealCluster14919, "srv-103")
        XCTAssertEqual(c4.dealCluster14919, "9002")

        // Cards sharing fallback marketId (`9002`) cannot both stay adjacent in the same ten when alternatives exist.
        var deck: [RodeoCard14919] = [c2, c4]
        for idx in 1...8 {
            deck.append(
                RodeoCard14919(
                    id: "alt-\(idx)",
                    marketId: 8000 + idx,
                    topic: RodeoTopic14919.allCases[idx % RodeoTopic14919.allCases.count],
                    prompt: "Alternative market \(idx)",
                    sub: "Alt",
                    answer: 50
                )
            )
        }
        let dealt = RodeoRules14919.spreadDeal(first: deck, rest: []).map(\.id)
        XCTAssertEqual(dealt.count, 10)
        XCTAssertTrue(dealt.contains("srv-102"))
        XCTAssertTrue(dealt.contains("srv-104"))
        XCTAssertNotEqual(dealt[1], "srv-104", "Level 1 skips second card sharing marketId fallback cluster until needed")
    }

    func testShowdownDealRoundAndResumeRodeoApplySpreadDeal() {
        var deck: [RodeoCard14919] = []
        // First 12 cards are all Sports with cluster "g1", followed by 12 diverse clusters across all 4 topics.
        for idx in 1...12 {
            deck.append(
                RodeoCard14919(
                    id: "sp-\(idx)",
                    marketId: idx,
                    topic: .sports,
                    prompt: "Sports cluster card \(idx)",
                    sub: "Matchup",
                    answer: 50,
                    cluster: "g1"
                )
            )
        }
        for idx in 13...24 {
            let topic = RodeoTopic14919.allCases[idx % RodeoTopic14919.allCases.count]
            deck.append(
                RodeoCard14919(
                    id: "div-\(idx)",
                    marketId: idx,
                    topic: topic,
                    prompt: "Diverse card \(idx)",
                    sub: "Topic",
                    answer: 55,
                    cluster: "c-\(idx)"
                )
            )
        }

        let roundIndices = ShowdownRules14919.dealRound(cards: deck, seenIds: [], random: { 0.9999999 })
        let roundCards = roundIndices.map { deck[$0] }
        XCTAssertEqual(roundCards.count, ShowdownRules14919.cardsPerRound)
        let sportsCount = roundCards.filter { $0.topic == .sports }.count
        XCTAssertLessThanOrEqual(sportsCount, 3, "Showdown dealRound caps Sports to 3 in a 10 when diverse topics exist")
        let g1Count = roundCards.filter { $0.dealCluster14919 == "g1" }.count
        XCTAssertEqual(g1Count, 1, "Showdown dealRound includes cluster g1 at most once in a 10 when 10+ clusters exist")

        let resumed = RodeoRules14919.resumeRodeo(
            plays: [RodeoPlay14919(cardId: "div-13", topic: .screenAndMusic, answer: 55, guess: 55)],
            savedBest: 3,
            cards: deck,
            random: { 0.9999999 }
        )
        let firstTen = resumed.order.prefix(10).map { deck[$0] }
        XCTAssertFalse(firstTen.contains(where: { $0.id == "div-13" }), "Played card stays after unplayed cards")
        XCTAssertEqual(firstTen.filter { $0.dealCluster14919 == "g1" }.count, 1)
    }

    func testAvoidingFirstRunsBeforeSpreadDealWithoutMovingAdjacentClustersTogether() {
        // Every card is played (`first` is empty); `j` sits at index 0 and shares cluster `clu-B` with `b1`.
        // Moving `j` off index 0 before `spreadDealIndices` guarantees `j` is not dealt first and the
        // returned order is still a pure `spreadDeal` output (`[c1, j, d1...]` then `b1` in block 2).
        var restDeck: [RodeoCard14919] = [
            RodeoCard14919(id: "j", marketId: 1, topic: .sports, prompt: "Last played", sub: "Context", answer: 50, cluster: "clu-B"),
            RodeoCard14919(id: "c1", marketId: 2, topic: .spaceAndTech, prompt: "Card C1", sub: "Context", answer: 50, cluster: "clu-C"),
            RodeoCard14919(id: "b1", marketId: 3, topic: .screenAndMusic, prompt: "Card B1", sub: "Context", answer: 50, cluster: "clu-B"),
        ]
        for idx in 4...12 {
            let topic = RodeoTopic14919.allCases[idx % RodeoTopic14919.allCases.count]
            restDeck.append(
                RodeoCard14919(
                    id: "u-\(idx)",
                    marketId: idx,
                    topic: topic,
                    prompt: "Unique cluster \(idx)",
                    sub: "Context",
                    answer: 50,
                    cluster: "clu-\(idx)"
                )
            )
        }

        let order = RodeoRules14919.dealUnplayedFirst(
            cards: restDeck,
            playedIds: restDeck.map(\.id),
            avoidingFirst: "j",
            random: { 0.9999999 }
        )
        let dealt = order.map { restDeck[$0] }
        XCTAssertNotEqual(dealt.first?.id, "j", "avoidingFirst must move justPlayed off slot 0")
        XCTAssertEqual(dealt.first?.id, "c1")
        // Block 1 (first 10 cards) has zero duplicate clusters because pre-spread swap keeps spreadDeal intact.
        let firstTenClusters = dealt.prefix(10).map(\.dealCluster14919)
        XCTAssertEqual(Set(firstTenClusters).count, 10, "First 10 cards must all hold distinct clusters: \(firstTenClusters)")
        // Also matches spreadDeal directly on the pre-swapped pool.
        var preSwapped = restDeck
        preSwapped.swapAt(0, 1)
        XCTAssertEqual(dealt.map(\.id), RodeoRules14919.spreadDeal(first: preSwapped, rest: []).map(\.id))

        // When unplayed cards exist and avoidingFirst is passed for the leading unplayed card,
        // swapping within `first` keeps every `first` card ahead of `rest`.
        let mixedDeck = [
            RodeoCard14919(id: "u1", marketId: 10, topic: .sports, prompt: "Unplayed 1", sub: "Ctx", answer: 50, cluster: "clu-X"),
            RodeoCard14919(id: "u2", marketId: 11, topic: .spaceAndTech, prompt: "Unplayed 2", sub: "Ctx", answer: 50, cluster: "clu-Y"),
            RodeoCard14919(id: "r1", marketId: 12, topic: .worldAndMoney, prompt: "Played 1", sub: "Ctx", answer: 50, cluster: "clu-Z"),
        ]
        let mixedOrder = RodeoRules14919.dealUnplayedFirst(
            cards: mixedDeck,
            playedIds: ["r1"],
            avoidingFirst: "u1",
            random: { 0.9999999 }
        )
        XCTAssertEqual(mixedOrder.map { mixedDeck[$0].id }, ["u2", "u1", "r1"])
    }

    /// Checker #15868 (Call 384 item 4): across 200 seeded two-round Showdown deals on a
    /// 60-card, 30-paired-cluster, 4-topic bank, the second round must never open with (or reuse
    /// in its spread window) a cluster from the first round's final card or last 5 cards.
    func testShowdownCrossRoundNeverOpensOrReusesRecentFinalClustersAcross200Seeds() {
        let topics = RodeoTopic14919.allCases
        let deck: [RodeoCard14919] = (0..<60).map { idx in
            RodeoCard14919(
                id: "sd-\(idx)",
                marketId: 1586800 + idx,
                topic: topics[idx % topics.count],
                prompt: "Showdown bank card \(idx)",
                sub: "Market context",
                answer: 20 + (idx % 60),
                cluster: "cluster-\(idx / 2)"
            )
        }

        var immediateFinalClusterRepeats = 0
        var lastFiveClusterReuses = 0
        for trial in 0..<200 {
            var state: UInt64 = UInt64(9001 + trial) &* 6364136223846793005 &+ 1442695040888963407
            func nextRand() -> Double {
                state = state &* 6364136223846793005 &+ 1442695040888963407
                return Double((state >> 11) & 0x1F_FFFF_FFFF_FFFF) / Double(1 << 53)
            }
            let r1 = ShowdownRules14919.dealRound(cards: deck, seenIds: [], random: nextRand).map { deck[$0] }
            let seenIds = r1.map(\.id)
            let r2 = ShowdownRules14919.dealRound(cards: deck, seenIds: seenIds, random: nextRand).map { deck[$0] }

            XCTAssertEqual(r2.count, ShowdownRules14919.cardsPerRound)
            XCTAssertEqual(Set(r2.map(\.dealCluster14919)).count, 10)
            if r2[0].dealCluster14919 == r1[9].dealCluster14919 {
                immediateFinalClusterRepeats += 1
            }
            let r1TailClusters = Set(r1.suffix(RodeoRules14919.spreadNear).map(\.dealCluster14919))
            if r2.contains(where: { r1TailClusters.contains($0.dealCluster14919) }) {
                lastFiveClusterReuses += 1
            }
        }
        XCTAssertEqual(immediateFinalClusterRepeats, 0, "Round 2 opened with Round 1 final card's cluster in \(immediateFinalClusterRepeats)/200 trials")
        XCTAssertEqual(lastFiveClusterReuses, 0, "Round 2 reused a cluster from Round 1's last 5 cards in \(lastFiveClusterReuses)/200 trials")

        // Tiny 5-cluster (10-card) bank: even when all 5 clusters appear in Round 1's last 5 cards,
        // Round 2 never opens on Round 1's final card's cluster across 50 seeded trials.
        let tinyDeck: [RodeoCard14919] = (0..<10).map { idx in
            RodeoCard14919(
                id: "tiny-\(idx)",
                marketId: 1586900 + idx,
                topic: .sports,
                prompt: "Tiny bank card \(idx)",
                sub: "Market context",
                answer: 25 + idx,
                cluster: "pair-\(idx / 2)"
            )
        }
        for trial in 0..<50 {
            var state: UInt64 = UInt64(500 + trial * 2) &* 6364136223846793005 &+ 1442695040888963407
            func nextTiny() -> Double {
                state = state &* 6364136223846793005 &+ 1442695040888963407
                return Double((state >> 11) & 0x1F_FFFF_FFFF_FFFF) / Double(1 << 53)
            }
            let r1 = ShowdownRules14919.dealRound(cards: tinyDeck, seenIds: [], random: nextTiny).map { tinyDeck[$0] }
            let r2 = ShowdownRules14919.dealRound(cards: tinyDeck, seenIds: r1.map(\.id), random: nextTiny).map { tinyDeck[$0] }
            XCTAssertNotEqual(r2[0].dealCluster14919, r1[9].dealCluster14919)
        }
    }
}
