import Foundation
import XCTest
@testable import Bain_Luck

/// `#14919` Call 178 Job 2 — Verifies pure Swift Rodeo & Showdown rules parity against
/// `frontend/lib/guess/rodeo.ts` + `showdown.ts` (via `Fixtures/rodeo_and_showdown_parity_14919_fixture.json`),
/// `#14978` yardstick & cross-game unseen-first ordering, and `APIClient.fetchRodeoCards14919`.
final class RodeoAndShowdownRules14919Tests: XCTestCase {

    /// Deterministic 32-bit LCG in `[0, 1)` matching `makeRng` in `rodeoAndShowdownParity14919.test.ts`.
    private final class DeterministicRNG {
        private var state: UInt32
        init(seed: UInt32) {
            self.state = seed
        }
        func next() -> Double {
            state = state &* 1_664_525 &+ 1_013_904_223
            return Double(state) / 4_294_967_296.0
        }
    }

    private struct ParityFixture: Decodable {
        struct MissCase: Decodable {
            let answer: Int
            let guess: Int
            let expectedMiss: Int
            let expectedSafe: Bool
        }
        struct OneDecimalCase: Decodable {
            let input: Double
            let expected: String
        }
        struct RodeoScenario: Decodable {
            let name: String
            let plays: [RodeoPlay14919]
            let bankIds: [String]
            let alsoSeenIds: [String]
            let savedBest: Int
            let rngSeed: UInt32
            let expectedHandicap: Double?
            let expectedLuckHandicap: Double?
            let expectedYardstickLine: String?
            let expectedByTopic: [RodeoTopicLine14919]
            let expectedLean: RodeoLeanLine14919?
            let expectedByRange: [RodeoRangeLine14919]
            let expectedInsightLines: [String]
            let expectedCurrentRun: Int
            let expectedResume: RodeoResume14919
        }
        struct SeatNameCase: Decodable {
            let typed: String
            let seat: Int
            let expected: String
        }
        struct StandingCase: Decodable {
            let name: String
            let seats: [ShowdownSeat14919]
            let expectedStandings: [ShowdownStanding14919]
            let expectedWinners: [String]
        }
        struct DealCase: Decodable {
            let name: String
            let bankIds: [String]
            let seenIds: [String]
            let rngSeed: UInt32
            let expectedRound: [Int]
            let expectedUnseenCount: Int
        }
        struct WinChanceCase: Decodable {
            let name: String
            let seats: [ShowdownSeat14919]
            let remaining: Int
            let answers: [Int]
            let rngSeed: UInt32
            let rounds: Int
            let expectedPool: [Int]
            let expectedChances: [Double]
            let expectedShownRemainTrue: [Int]
            let expectedShownRemainFalse: [Int]
        }

        let missAndSafeCases: [MissCase]
        let oneDecimalCases: [OneDecimalCase]
        let rodeoScenarios: [RodeoScenario]
        let seatNameCases: [SeatNameCase]
        let showdownStandingCases: [StandingCase]
        let showdownDealCases: [DealCase]
        let showdownWinChanceCases: [WinChanceCase]
    }

    private nonisolated final class StubRodeoURLProtocol: URLProtocol, @unchecked Sendable {
        struct ResponseSpec {
            let statusCode: Int
            let headers: [String: String]
            let body: Data
        }

        private static let lock = NSLock()
        nonisolated(unsafe) private static var nextSpec: ResponseSpec?
        nonisolated(unsafe) private static var lastURL: URL?

        static func setNext(_ spec: ResponseSpec) {
            lock.withLock {
                nextSpec = spec
                lastURL = nil
            }
        }

        static func capturedURL() -> URL? {
            lock.withLock { lastURL }
        }

        override class func canInit(with request: URLRequest) -> Bool { true }
        override class func canonicalRequest(for request: URLRequest) -> URLRequest { request }

        override func startLoading() {
            let spec: ResponseSpec? = Self.lock.withLock {
                Self.lastURL = request.url
                return Self.nextSpec
            }
            guard let url = request.url, let spec else {
                client?.urlProtocol(self, didFailWithError: URLError(.badServerResponse))
                return
            }
            let response = HTTPURLResponse(
                url: url,
                statusCode: spec.statusCode,
                httpVersion: "HTTP/1.1",
                headerFields: spec.headers
            )!
            client?.urlProtocol(self, didReceive: response, cacheStoragePolicy: .notAllowed)
            client?.urlProtocol(self, didLoad: spec.body)
            client?.urlProtocolDidFinishLoading(self)
        }

        override func stopLoading() {}
    }

    private func loadParityFixture() throws -> ParityFixture {
        let url = URL(fileURLWithPath: #filePath)
            .deletingLastPathComponent()
            .appendingPathComponent("Fixtures", isDirectory: true)
            .appendingPathComponent("rodeo_and_showdown_parity_14919_fixture.json")
        let data = try Data(contentsOf: url)
        return try JSONDecoder().decode(ParityFixture.self, from: data)
    }

    func testRodeoRulesMatchWebsiteParityFixture() throws {
        let fixture = try loadParityFixture()

        for c in fixture.missAndSafeCases {
            let miss = RodeoRules14919.missOf(answer: c.answer, guess: c.guess)
            XCTAssertEqual(miss, c.expectedMiss, "answer=\(c.answer) guess=\(c.guess)")
            XCTAssertEqual(RodeoRules14919.isSafe(miss), c.expectedSafe)
        }

        for c in fixture.oneDecimalCases {
            XCTAssertEqual(RodeoRules14919.oneDecimal(c.input), c.expected, "input=\(c.input)")
        }

        for s in fixture.rodeoScenarios {
            let hand = RodeoRules14919.handicap(s.plays)
            if let exp = s.expectedHandicap {
                XCTAssertEqual(try XCTUnwrap(hand), exp, accuracy: 1e-9, "\(s.name) handicap")
            } else {
                XCTAssertNil(hand, "\(s.name) handicap should be nil")
            }

            let luckHand = RodeoRules14919.luckHandicap(s.plays)
            if let expLuck = s.expectedLuckHandicap {
                XCTAssertEqual(try XCTUnwrap(luckHand), expLuck, accuracy: 1e-9, "\(s.name) luckHandicap")
            } else {
                XCTAssertNil(luckHand, "\(s.name) luckHandicap should be nil")
            }

            XCTAssertEqual(RodeoRules14919.yardstickLine(s.plays), s.expectedYardstickLine, "\(s.name) yardstick")

            let topics = RodeoRules14919.byTopic(s.plays)
            XCTAssertEqual(topics.count, s.expectedByTopic.count, "\(s.name) byTopic count")
            for (actual, exp) in zip(topics, s.expectedByTopic) {
                XCTAssertEqual(actual.topic, exp.topic)
                XCTAssertEqual(actual.cards, exp.cards)
                XCTAssertEqual(actual.averageMiss, exp.averageMiss, accuracy: 1e-9)
            }

            let lean = RodeoRules14919.leanOf(s.plays)
            if let expLean = s.expectedLean {
                let actualLean = try XCTUnwrap(lean, "\(s.name) leanOf")
                XCTAssertEqual(actualLean.lean, expLean.lean)
                XCTAssertEqual(actualLean.cards, expLean.cards)
                XCTAssertEqual(actualLean.by, expLean.by, accuracy: 1e-9)
            } else {
                XCTAssertNil(lean, "\(s.name) leanOf should be nil")
            }

            let ranges = RodeoRules14919.byRange(s.plays)
            XCTAssertEqual(ranges.count, s.expectedByRange.count, "\(s.name) byRange count")
            for (actual, exp) in zip(ranges, s.expectedByRange) {
                XCTAssertEqual(actual.range, exp.range)
                XCTAssertEqual(actual.cards, exp.cards)
                XCTAssertEqual(actual.averageMiss, exp.averageMiss, accuracy: 1e-9)
                XCTAssertEqual(actual.signed, exp.signed, accuracy: 1e-9)
            }

            XCTAssertEqual(RodeoRules14919.insightLines(s.plays), s.expectedInsightLines, "\(s.name) insights")
            XCTAssertEqual(RodeoRules14919.currentRun(s.plays), s.expectedCurrentRun, "\(s.name) currentRun")

            let rng = DeterministicRNG(seed: s.rngSeed)
            let resume = RodeoRules14919.resumeRodeo(
                plays: s.plays,
                savedBest: s.savedBest,
                bankIds: s.bankIds,
                random: rng.next,
                alsoSeenIds: s.alsoSeenIds
            )
            XCTAssertEqual(resume, s.expectedResume, "\(s.name) resume")
        }
    }

    func testYardstickLineBehindByCaseMatches14978() {
        let plays = [
            RodeoPlay14919(cardId: "ex-1", topic: .sports, answer: 52, guess: 82),
            RodeoPlay14919(cardId: "ex-2", topic: .spaceAndTech, answer: 49, guess: 12),
        ]
        XCTAssertEqual(
            RodeoRules14919.yardstickLine(plays),
            "Pure Luck, who always says 50%, missed the same cards by 1.5 on average. You are behind by 32.0."
        )
    }

    func testShowdownRulesMatchWebsiteParityFixture() throws {
        let fixture = try loadParityFixture()

        for c in fixture.seatNameCases {
            XCTAssertEqual(ShowdownRules14919.seatName(c.typed, seat: c.seat), c.expected)
        }

        for c in fixture.showdownStandingCases {
            let standings = ShowdownRules14919.standingsByAverage(c.seats)
            XCTAssertEqual(standings.count, c.expectedStandings.count, "\(c.name) standings count")
            for (actual, exp) in zip(standings, c.expectedStandings) {
                XCTAssertEqual(actual.seat, exp.seat)
                XCTAssertEqual(actual.name, exp.name)
                XCTAssertEqual(actual.isLuck, exp.isLuck)
                XCTAssertEqual(actual.last, exp.last)
                if let expAvg = exp.average {
                    XCTAssertEqual(try XCTUnwrap(actual.average), expAvg, accuracy: 1e-9)
                } else {
                    XCTAssertNil(actual.average)
                }
            }
            XCTAssertEqual(ShowdownRules14919.winners(c.seats), c.expectedWinners, "\(c.name) winners")
        }

        for c in fixture.showdownDealCases {
            let rng = DeterministicRNG(seed: c.rngSeed)
            let dealt = ShowdownRules14919.dealRound(bankIds: c.bankIds, seenIds: c.seenIds, random: rng.next)
            XCTAssertEqual(dealt, c.expectedRound, "\(c.name) dealRound")
            XCTAssertEqual(ShowdownRules14919.unseenCount(bankIds: c.bankIds, seenIds: c.seenIds), c.expectedUnseenCount)
        }

        for c in fixture.showdownWinChanceCases {
            let pool = ShowdownRules14919.luckPool(answers: c.answers)
            XCTAssertEqual(pool, c.expectedPool, "\(c.name) luckPool")
            let rng = DeterministicRNG(seed: c.rngSeed)
            let chances = ShowdownRules14919.winChances(
                seats: c.seats,
                remaining: c.remaining,
                pool: pool,
                random: rng.next,
                rounds: c.rounds
            )
            XCTAssertEqual(chances.count, c.expectedChances.count)
            for (actual, exp) in zip(chances, c.expectedChances) {
                XCTAssertEqual(actual, exp, accuracy: 1e-9, "\(c.name) winChance")
            }
            XCTAssertEqual(chances.map { ShowdownRules14919.shownChance(percent: $0, cardsRemain: true) }, c.expectedShownRemainTrue)
            XCTAssertEqual(chances.map { ShowdownRules14919.shownChance(percent: $0, cardsRemain: false) }, c.expectedShownRemainFalse)
        }
    }

    func testStep4PlainDrawCoversZeroToHundredAndSimulatesComingPureLuckCards() {
        XCTAssertEqual(ShowdownRules14919.drawPureLuckGuess(random: { 0.0 }), 0)
        XCTAssertEqual(ShowdownRules14919.drawPureLuckGuess(random: { 0.5 }), 50)
        XCTAssertEqual(ShowdownRules14919.drawPureLuckGuess(random: { 0.999999 }), 100)

        let rng1 = DeterministicRNG(seed: 17)
        let round1 = ShowdownRules14919.drawPureLuckRound(count: ShowdownRules14919.cardsPerRound, random: rng1.next)
        let rng2 = DeterministicRNG(seed: 17)
        let round2 = ShowdownRules14919.drawPureLuckRound(count: ShowdownRules14919.cardsPerRound, random: rng2.next)
        XCTAssertEqual(round1, round2)
        XCTAssertEqual(round1.count, ShowdownRules14919.cardsPerRound)
        XCTAssertTrue(round1.allSatisfy { (0...100).contains($0) })

        // With all answers at 50, a fixed-50 Pure Luck would take 0 miss on every remaining card
        // and dominate Maya (who averages 10 miss). Under Decision 742 plain 0...100 draw, Maya wins > 80%.
        let seats = [
            ShowdownSeat14919(name: "Maya", misses: [10], isLuck: false),
            ShowdownSeat14919(name: ShowdownRules14919.pureLuck, misses: [10], isLuck: true),
        ]
        let simRng = DeterministicRNG(seed: 42)
        let probs = ShowdownRules14919.winChancesPlainDraw(
            seats: seats,
            remaining: 9,
            answers: [50, 50, 50, 50],
            random: simRng.next,
            rounds: 1000
        )
        XCTAssertEqual(probs.count, 2)
        XCTAssertGreaterThan(probs[0], 80.0)
        XCTAssertLessThan(probs[1], 20.0)
    }

    func testFetchRodeoCards14919DecodesServerShapeAndSurfaces503() async throws {
        let config = URLSessionConfiguration.ephemeral
        config.protocolClasses = [StubRodeoURLProtocol.self]
        let session = URLSession(configuration: config)
        let client = APIClient(session: session)

        let payload = """
        {
          "cards": [
            {
              "id": "srv-101",
              "card_id": 101,
              "market_id": 55501,
              "outcome_id": 88801,
              "topic": "Space and tech",
              "prompt": "A major phone maker ships an under-display selfie camera before 2028.",
              "sub": "Made-up example card for decoding verification.",
              "answer": 42,
              "tags": {
                "kind": "stock",
                "rank": 1,
                "score": 0.95,
                "active": true,
                "labels": ["tech", "phones"]
              },
              "version": 2
            }
          ],
          "read_at": "2026-12-07T06:00:00+00:00",
          "count": 1,
          "by_topic": {
            "Sports": 0,
            "Screen and music": 0,
            "Space and tech": 1,
            "World and money": 0
          },
          "min_percent": 5,
          "max_percent": 95,
          "ready_for_switch": false
        }
        """.data(using: .utf8)!

        StubRodeoURLProtocol.setNext(.init(
            statusCode: 200,
            headers: ["Content-Type": "application/json"],
            body: payload
        ))

        let decoded = try await client.fetchRodeoCards14919(limit: 80)
        XCTAssertEqual(StubRodeoURLProtocol.capturedURL()?.path, "/api/guess/rodeo/cards")
        XCTAssertEqual(StubRodeoURLProtocol.capturedURL()?.query, "limit=80")
        XCTAssertEqual(decoded.count, 1)
        XCTAssertEqual(decoded.minPercent, 5)
        XCTAssertEqual(decoded.maxPercent, 95)
        XCTAssertFalse(decoded.readyForSwitch)
        XCTAssertEqual(decoded.byTopic["Space and tech"], 1)
        let card = try XCTUnwrap(decoded.cards.first)
        XCTAssertEqual(card.id, "srv-101")
        XCTAssertEqual(card.cardId, 101)
        XCTAssertEqual(card.marketId, 55501)
        XCTAssertEqual(card.outcomeId, 88801)
        XCTAssertEqual(card.topic, .spaceAndTech)
        XCTAssertEqual(card.answer, 42)
        XCTAssertEqual(card.version, 2)
        XCTAssertEqual(card.tags?["kind"], .string("stock"))
        XCTAssertEqual(card.tags?["rank"], .int(1))
        XCTAssertEqual(card.tags?["active"], .bool(true))

        // Verify 503 ("Rodeo card bank unavailable.") surfaces as APIError.httpError(503, ...)
        let errBody = #"{"detail":"Rodeo card bank unavailable."}"#.data(using: .utf8)!
        StubRodeoURLProtocol.setNext(.init(
            statusCode: 503,
            headers: ["Content-Type": "application/json"],
            body: errBody
        ))
        do {
            _ = try await client.fetchRodeoCards14919()
            XCTFail("Expected APIError.httpError(503)")
        } catch let APIError.httpError(statusCode, body) {
            XCTAssertEqual(statusCode, 503)
            XCTAssertTrue(body?.contains("Rodeo card bank unavailable.") == true)
        }
    }

    func testFetchRodeoCards14919SkipsMalformedOrUnknownTopicCardInsteadOfFailingDeck() async throws {
        let config = URLSessionConfiguration.ephemeral
        config.protocolClasses = [StubRodeoURLProtocol.self]
        let client = APIClient(session: URLSession(configuration: config))

        let payload = """
        {
          "cards": [
            {
              "id": "srv-bad-topic",
              "topic": "Unknown future topic",
              "prompt": "Bad card should be skipped.",
              "sub": "Malformed context",
              "answer": 40
            },
            {
              "id": "srv-bad-shape",
              "prompt": 123
            },
            {
              "id": "srv-good-1",
              "topic": "Sports",
              "prompt": "Team A reaches the final.",
              "sub": "Good card stays readable.",
              "answer": 55
            }
          ],
          "read_at": "2026-12-07T06:00:00+00:00",
          "count": 3,
          "by_topic": {"Sports": 1},
          "min_percent": 5,
          "max_percent": 95,
          "ready_for_switch": true
        }
        """.data(using: .utf8)!

        StubRodeoURLProtocol.setNext(.init(
            statusCode: 200,
            headers: ["Content-Type": "application/json"],
            body: payload
        ))

        let decoded = try await client.fetchRodeoCards14919()
        XCTAssertEqual(decoded.cards.map(\.id), ["srv-good-1"])
        XCTAssertEqual(decoded.cards.first?.topic, .sports)
    }

    func testReadAtLabelFormatsPacificTimeEndingInPT() {
        XCTAssertEqual(RodeoRules14919.readAtLabel("2026-12-07T08:05:00Z"), "12:05 AM PT on Mon Dec 7")
        XCTAssertEqual(RodeoRules14919.readAtLabel("2026-07-04T19:30:00Z"), "12:30 PM PT on Sat Jul 4")
        XCTAssertEqual(RodeoRules14919.readAtLabel("2026-12-07T12:21:00.123Z"), "4:21 AM PT on Mon Dec 7")
        XCTAssertEqual(
            RodeoRules14919.numbersReadSentence("2026-12-07T12:21:00Z"),
            "The numbers on these cards were read at 4:21 AM PT on Mon Dec 7."
        )
        XCTAssertNil(RodeoRules14919.readAtLabel(nil))
        XCTAssertNil(RodeoRules14919.readAtLabel("this morning"))
        XCTAssertNil(RodeoRules14919.numbersReadSentence("bad"))
    }

    /// The route answers `read_at` as Python writes it: six digits of a second and `+00:00`, not `Z`.
    /// These two are that shape, copied from the route's own answers. If the label could not read
    /// it, the line under both games would be left out without a word (#14973).
    func testReadAtLabelReadsTheRoutesOwnShapeOfTime() {
        XCTAssertEqual(
            RodeoRules14919.readAtLabel("2026-12-07T10:41:07.935359+00:00"),
            "2:41 AM PT on Mon Dec 7"
        )
        XCTAssertEqual(
            RodeoRules14919.readAtLabel("2026-12-07T07:00:00+00:00"),
            "11:00 PM PT on Sun Dec 6"
        )
        XCTAssertEqual(
            RodeoRules14919.numbersReadSentence("2026-12-07T10:41:07.935359+00:00"),
            "The numbers on these cards were read at 2:41 AM PT on Mon Dec 7."
        )
    }
}
