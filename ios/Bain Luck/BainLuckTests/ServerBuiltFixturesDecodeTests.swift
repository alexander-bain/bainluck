import Foundation
import XCTest
@testable import Bain_Luck

/// Lesson 497 — decodes server-built synthetic JSON fixtures whole through the
/// app's exact `APIClient` decoding paths (`GET /api/guess/today`,
/// `GET /api/guess/groups/{group_code}`, `GET /api/admin/access-levels/me`,
/// `GET /api/admin/ranking/label/batches`, and
/// `GET /api/admin/ranking/label/batch/{batch_id}`).
@MainActor
final class ServerBuiltFixturesDecodeTests: XCTestCase {

    private nonisolated final class ServerFixtureURLProtocol: URLProtocol, @unchecked Sendable {
        private static let lock = NSLock()
        nonisolated(unsafe) private static var bodiesByPath: [String: Data] = [:]

        static func setRoutes(_ routes: [String: Data]) {
            lock.lock()
            defer { lock.unlock() }
            bodiesByPath = routes
        }

        static func reset() {
            lock.lock()
            defer { lock.unlock() }
            bodiesByPath = [:]
        }

        override class func canInit(with request: URLRequest) -> Bool { true }
        override class func canonicalRequest(for request: URLRequest) -> URLRequest { request }

        override func startLoading() {
            let path = request.url?.path ?? ""
            let data: Data? = Self.lock.withLock { Self.bodiesByPath[path] }
            guard let url = request.url, let data else {
                client?.urlProtocol(self, didFailWithError: URLError(.fileDoesNotExist))
                return
            }
            let response = HTTPURLResponse(
                url: url,
                statusCode: 200,
                httpVersion: "HTTP/1.1",
                headerFields: ["Content-Type": "application/json"]
            )!
            client?.urlProtocol(self, didReceive: response, cacheStoragePolicy: .notAllowed)
            client?.urlProtocol(self, didLoad: data)
            client?.urlProtocolDidFinishLoading(self)
        }

        override func stopLoading() {}
    }

    private func serverBuiltFixture(_ filename: String) throws -> Data {
        let dir = URL(fileURLWithPath: #filePath)
            .deletingLastPathComponent()
            .appendingPathComponent("Fixtures")
            .appendingPathComponent("ServerBuilt")
        return try Data(contentsOf: dir.appendingPathComponent(filename))
    }

    private func makeStubClient(routes: [String: Data]) -> APIClient {
        ServerFixtureURLProtocol.setRoutes(routes)
        let config = URLSessionConfiguration.ephemeral
        config.protocolClasses = [ServerFixtureURLProtocol.self]
        return APIClient(session: URLSession(configuration: config))
    }

    override func tearDown() {
        ServerFixtureURLProtocol.reset()
        super.tearDown()
    }

    func testAllFiveServerBuiltFixturesDecodeWholeThroughAPIClient() async throws {
        let todayData = try serverBuiltFixture("guess_today.json")
        let boardData = try serverBuiltFixture("guess_group_board.json")
        let accessData = try serverBuiltFixture("access_levels_me.json")
        let batchesData = try serverBuiltFixture("ranking_label_batches.json")
        let batchData = try serverBuiltFixture("ranking_label_batch.json")

        let client = makeStubClient(routes: [
            "/api/guess/today": todayData,
            "/api/guess/groups/fixture-board": boardData,
            "/api/admin/access-levels/me": accessData,
            "/api/admin/ranking/label/batches": batchesData,
            "/api/admin/ranking/label/batch/label-triage-daily-2025-04-15": batchData,
        ])

        // 1. Today's 15-card set (`GET /api/guess/today`) with null slider coinTaps.
        let edition = try await client.fetchDailyGameToday12619()
        XCTAssertEqual(edition.day, "2025-04-15")
        XCTAssertEqual(edition.pack.cards.count, 15)
        let coinTaps = try XCTUnwrap(edition.pack.coinTaps)
        XCTAssertEqual(coinTaps.count, 15)
        XCTAssertTrue(coinTaps.prefix(10).allSatisfy { $0 != nil })
        XCTAssertTrue(coinTaps.suffix(5).allSatisfy { $0 == nil })
        XCTAssertTrue(edition.pack.cards.allSatisfy { !$0.followTargets.isEmpty })

        // Fable addition (1): guess_today carries every card kind and all slider roast tokens
        // (`{g}`, `{n}`, `{w}`, `{d}`, `{has}`, `{is}`, `{was}`, `{s}`).
        let cardKinds = Set(edition.pack.cards.map(\.kind))
        XCTAssertEqual(cardKinds, [.side, .versus, .four, .leader, .chance])
        let sliderTemplates = edition.pack.cards
            .filter { $0.kind == .chance }
            .flatMap { [$0.roastHigh ?? "", $0.roastLow ?? ""] }
            .joined(separator: "\n")
        for token in ["{g}", "{n}", "{w}", "{d}", "{has}", "{is}", "{was}", "{s}"] {
            XCTAssertTrue(
                sliderTemplates.contains(token),
                "guess_today.json slider cards must exercise token \(token)"
            )
        }
        // Every slider card's high and low miss line renders through the app's real
        // token filler (`DailyGameRoast14803`) with zero braces remaining.
        let sliderCards = edition.pack.cards.filter { $0.kind == .chance }
        XCTAssertEqual(sliderCards.count, 5)
        for card in sliderCards {
            let answer = try XCTUnwrap(card.answer)
            for name in [nil, "Quinn"] as [String?] {
                let highLine = try XCTUnwrap(
                    DailyGameRoast14803.renderLine(
                        for: card,
                        guess: min(99, answer + 25),
                        playerName: name
                    ),
                    "Expected rendered high roast line for \(card.id)"
                )
                XCTAssertFalse(
                    highLine.contains("{") || highLine.contains("}"),
                    "Unfilled brace in \(card.id) high line: \(highLine)"
                )
                let lowLine = try XCTUnwrap(
                    DailyGameRoast14803.renderLine(
                        for: card,
                        guess: max(1, answer - 25),
                        playerName: name
                    ),
                    "Expected rendered low roast line for \(card.id)"
                )
                XCTAssertFalse(
                    lowLine.contains("{") || lowLine.contains("}"),
                    "Unfilled brace in \(card.id) low line: \(lowLine)"
                )
            }
        }

        // 2. Group board (`GET /api/guess/groups/{code}`).
        let board = try await client.fetchDailyGameGroupBoard12619(groupCode: "fixture-board")
        XCTAssertEqual(board.day, "2025-04-15")
        XCTAssertEqual(board.editionCode, edition.editionCode)
        XCTAssertEqual(board.groupCode, "fixture-board")
        XCTAssertEqual(board.entries.count, 2)
        XCTAssertEqual(Set(board.entries.map(\.nickname)), ["Quinn", "Morgan"])
        XCTAssertTrue(board.entries.allSatisfy { $0.answers.count == 15 && $0.stepLabels.count == 3 })

        // 3. Labeler access level (`GET /api/admin/access-levels/me`).
        let access = try await client.fetchMyAccessLevel14562()
        XCTAssertTrue(access.authorized)
        XCTAssertEqual(access.method, "account")
        XCTAssertEqual(access.email, "labeler@example.com")
        XCTAssertEqual(access.displayName, "Casey")
        XCTAssertEqual(access.accessLevel, "labeler")
        XCTAssertEqual(access.userId, 9001)
        XCTAssertTrue(LabelerAccessLevel14562.isListedLabeler(access.accessLevel))

        // 4. Labeling batch list (`GET /api/admin/ranking/label/batches`).
        let batchList = try await client.fetchUnifiedLabelBatches14562(grader: "casey")
        XCTAssertEqual(batchList.grader, "casey")
        XCTAssertEqual(batchList.dailyStreak, 2)
        XCTAssertFalse(batchList.batches.isEmpty)
        XCTAssertTrue(batchList.batches.allSatisfy { !$0.batchId.isEmpty && $0.totalItems > 0 })
        let dailySummary = try XCTUnwrap(batchList.batches.first(where: { $0.batchId == "label-triage-daily-2025-04-15" }))
        XCTAssertEqual(dailySummary.batchId, "label-triage-daily-2025-04-15")
        XCTAssertGreaterThan(dailySummary.totalItems, 0)

        // 5. Labeling batch detail (`GET /api/admin/ranking/label/batch/{id}`).
        let batchDetail = try await client.fetchUnifiedLabelBatch14562(
            batchId: dailySummary.batchId,
            grader: "casey"
        )
        XCTAssertEqual(batchDetail.batchId, "label-triage-daily-2025-04-15")
        XCTAssertEqual(dailySummary.surface, batchDetail.surface)
        XCTAssertEqual(dailySummary.questionKind, batchDetail.questionKind)
        XCTAssertEqual(dailySummary.exampleCount, batchDetail.examples.count)
        XCTAssertEqual(dailySummary.totalItems, batchDetail.totalItems)
        XCTAssertFalse(batchDetail.choices.isEmpty)
        XCTAssertTrue(batchDetail.choices.allSatisfy { !$0.value.isEmpty && !$0.label.isEmpty })
        XCTAssertFalse(batchDetail.examples.isEmpty)
        XCTAssertEqual(batchDetail.items.count, dailySummary.totalItems)
        XCTAssertEqual(batchDetail.checkScore?.checksTotal, 1)
    }
}
