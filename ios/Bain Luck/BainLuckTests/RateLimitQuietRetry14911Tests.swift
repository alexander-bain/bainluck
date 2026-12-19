import Foundation
import XCTest
@testable import Bain_Luck

/// #14911 Part 3 — A refused read (`HTTP 429`) waits the server's `Retry-After`
/// delay and retries once quietly before anything is shown; mutations never retry.
final class RateLimitQuietRetry14911Tests: XCTestCase {

    private nonisolated final class RateLimitStubURLProtocol: URLProtocol, @unchecked Sendable {
        struct ResponseSpec {
            let statusCode: Int
            let headers: [String: String]
            let body: Data
        }

        private static let lock = NSLock()
        nonisolated(unsafe) private static var queuesByPath: [String: [ResponseSpec]] = [:]
        nonisolated(unsafe) private static var recordedPaths: [String] = []

        static func reset() {
            lock.withLock {
                queuesByPath = [:]
                recordedPaths = []
            }
        }

        static func enqueue(path: String, specs: [ResponseSpec]) {
            lock.withLock {
                queuesByPath[path] = specs
            }
        }

        static func requestCount(forPath path: String) -> Int {
            lock.withLock {
                recordedPaths.filter { $0 == path }.count
            }
        }

        override class func canInit(with request: URLRequest) -> Bool { true }
        override class func canonicalRequest(for request: URLRequest) -> URLRequest { request }

        override func startLoading() {
            let path = request.url?.path ?? ""
            let spec: ResponseSpec? = Self.lock.withLock {
                Self.recordedPaths.append(path)
                guard var list = Self.queuesByPath[path], !list.isEmpty else { return nil }
                let first = list.removeFirst()
                Self.queuesByPath[path] = list
                return first
            }
            guard let url = request.url, let spec else {
                client?.urlProtocol(self, didFailWithError: URLError(.resourceUnavailable))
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

    private final class SleepRecorder: @unchecked Sendable {
        private let lock = NSLock()
        private var recorded: [TimeInterval] = []

        var delays: [TimeInterval] {
            lock.withLock { recorded }
        }

        func record(_ delay: TimeInterval) {
            lock.withLock { recorded.append(delay) }
        }
    }

    override func setUp() {
        super.setUp()
        RateLimitStubURLProtocol.reset()
    }

    override func tearDown() {
        RateLimitStubURLProtocol.reset()
        super.tearDown()
    }

    private func makeClient(
        sleepRecorder: SleepRecorder,
        sleepOverride: (@Sendable (TimeInterval) async throws -> Void)? = nil
    ) -> APIClient {
        let config = URLSessionConfiguration.ephemeral
        config.protocolClasses = [RateLimitStubURLProtocol.self]
        return APIClient(
            session: URLSession(configuration: config),
            rateLimitSleep: { delay in
                sleepRecorder.record(delay)
                if let sleepOverride {
                    try await sleepOverride(delay)
                }
            }
        )
    }

    private func loadServerBuiltFixture(_ filename: String) throws -> Data {
        let dir = URL(fileURLWithPath: #filePath)
            .deletingLastPathComponent()
            .appendingPathComponent("Fixtures")
            .appendingPathComponent("ServerBuilt")
        return try Data(contentsOf: dir.appendingPathComponent(filename))
    }

    private static let syntheticTeamPageData = Data(#"""
    {
      "team": {
        "id": 9001,
        "slug": "harbor-hawks",
        "name": "Harbor Hawks",
        "abbreviation": "HHK",
        "location": "Harbor City",
        "sport_key": "basketball_nba",
        "sport_name": "Basketball",
        "primary_color": "#112233",
        "secondary_color": "#AABBCC",
        "record": "10-4"
      },
      "championship_path": [],
      "upcoming_events": [],
      "recent_events": [],
      "futures": []
    }
    """#.utf8)

    private static let syntheticEmptyFeedData = Data(#"""
    {
      "items": [],
      "total": 0,
      "limit": 20,
      "offset": 0,
      "has_more": false
    }
    """#.utf8)

    private static let syntheticPublicBoardData = Data(#"""
    {
      "day": "2025-04-15",
      "edition_code": "ED-SYNTH-01",
      "steps": [
        { "name": "Warm-up" },
        { "name": "Medium" },
        { "name": "Hard" }
      ],
      "total_count": 1,
      "page": 1,
      "page_size": 20,
      "total_pages": 1,
      "entries": [
        {
          "entry_id": 501,
          "rank": 1,
          "nickname": "Sam",
          "points": 150,
          "step_points": [50, 50, 50],
          "step_labels": ["50", "50", "50"],
          "total_time_seconds": 75
        }
      ],
      "me": null
    }
    """#.utf8)

    func testFetchReadRetriesOnceAfterNumericRetryAfterHeaderAndSucceedsQuietly() async throws {
        let recorder = SleepRecorder()
        RateLimitStubURLProtocol.enqueue(path: "/api/teams/harbor-hawks", specs: [
            .init(
                statusCode: 429,
                headers: ["Retry-After": "3", "Content-Type": "application/json"],
                body: Data(#"{"detail":"Too Many Requests","retry_after":9}"#.utf8)
            ),
            .init(
                statusCode: 200,
                headers: ["Content-Type": "application/json"],
                body: Self.syntheticTeamPageData
            ),
        ])

        let client = makeClient(sleepRecorder: recorder)
        let page = try await client.fetchTeamPage(slug: "harbor-hawks")

        XCTAssertEqual(page.team.slug, "harbor-hawks")
        XCTAssertEqual(page.team.name, "Harbor Hawks")
        XCTAssertEqual(RateLimitStubURLProtocol.requestCount(forPath: "/api/teams/harbor-hawks"), 2)
        XCTAssertEqual(recorder.delays, [3.0])
    }

    func testFetchReadHonorsHTTPDateRetryAfterHeader() async throws {
        let now = Date(timeIntervalSince1970: 1_760_000_000)
        let target = now.addingTimeInterval(7)
        let formatter = DateFormatter()
        formatter.locale = Locale(identifier: "en_US_POSIX")
        formatter.timeZone = TimeZone(secondsFromGMT: 0)
        formatter.dateFormat = "EEE, dd MMM yyyy HH:mm:ss 'GMT'"
        let headerValue = formatter.string(from: target)

        let url = URL(string: "https://api.bainluck.com/api/teams/harbor-hawks")!
        let http = HTTPURLResponse(
            url: url,
            statusCode: 429,
            httpVersion: "HTTP/1.1",
            headerFields: ["Retry-After": headerValue]
        )!
        let parsedDelay = try XCTUnwrap(APIClient.rateLimitRetryDelay(response: http, bodyData: Data(), now: now))
        XCTAssertEqual(parsedDelay, 7.0, accuracy: 0.01)

        // End-to-end transport test using a live future HTTP-date header.
        let futureTarget = Date().addingTimeInterval(4)
        let futureHeader = formatter.string(from: futureTarget)
        let recorder = SleepRecorder()
        RateLimitStubURLProtocol.enqueue(path: "/api/teams/harbor-hawks", specs: [
            .init(statusCode: 429, headers: ["Retry-After": futureHeader], body: Data()),
            .init(statusCode: 200, headers: ["Content-Type": "application/json"], body: Self.syntheticTeamPageData),
        ])

        let client = makeClient(sleepRecorder: recorder)
        let page = try await client.fetchTeamPage(slug: "harbor-hawks")
        XCTAssertEqual(page.team.name, "Harbor Hawks")
        XCTAssertEqual(RateLimitStubURLProtocol.requestCount(forPath: "/api/teams/harbor-hawks"), 2)
        XCTAssertEqual(recorder.delays.count, 1)
        XCTAssertGreaterThan(recorder.delays[0], 0.5)
        XCTAssertLessThanOrEqual(recorder.delays[0], 5.0)
    }

    func testFetchReadFallsBackToJsonRetryAfterBodyWhenHeaderAbsent() async throws {
        let recorder = SleepRecorder()
        RateLimitStubURLProtocol.enqueue(path: "/api/teams/harbor-hawks", specs: [
            .init(
                statusCode: 429,
                headers: ["Content-Type": "application/json"],
                body: Data(#"{"detail":"Rate limit exceeded","retry_after":4}"#.utf8)
            ),
            .init(
                statusCode: 200,
                headers: ["Content-Type": "application/json"],
                body: Self.syntheticTeamPageData
            ),
        ])

        let client = makeClient(sleepRecorder: recorder)
        let page = try await client.fetchTeamPage(slug: "harbor-hawks")
        XCTAssertEqual(page.team.slug, "harbor-hawks")
        XCTAssertEqual(RateLimitStubURLProtocol.requestCount(forPath: "/api/teams/harbor-hawks"), 2)
        XCTAssertEqual(recorder.delays, [4.0])
    }

    func testFetchReadStopsAfterSingleRetryWhenSecondResponseAlso429() async throws {
        let recorder = SleepRecorder()
        RateLimitStubURLProtocol.enqueue(path: "/api/teams/harbor-hawks", specs: [
            .init(statusCode: 429, headers: ["Retry-After": "2"], body: Data()),
            .init(statusCode: 429, headers: ["Retry-After": "5"], body: Data(#"{"retry_after":5}"#.utf8)),
            .init(statusCode: 200, headers: [:], body: Self.syntheticTeamPageData),
        ])

        let client = makeClient(sleepRecorder: recorder)
        do {
            _ = try await client.fetchTeamPage(slug: "harbor-hawks")
            XCTFail("Expected second 429 to surface to caller without a third request")
        } catch let error as APIError {
            guard case .httpError(let code, _) = error else {
                XCTFail("Unexpected APIError: \(error)")
                return
            }
            XCTAssertEqual(code, 429)
        }

        XCTAssertEqual(RateLimitStubURLProtocol.requestCount(forPath: "/api/teams/harbor-hawks"), 2)
        XCTAssertEqual(recorder.delays, [2.0])
    }

    func testFeedFetchRawAndDailyGameEndpointsAllRetryOnceQuietly() async throws {
        let todayFixture = try loadServerBuiltFixture("guess_today.json")
        let groupBoardFixture = try loadServerBuiltFixture("guess_group_board.json")
        let recorder = SleepRecorder()

        RateLimitStubURLProtocol.enqueue(path: "/api/feed", specs: [
            .init(statusCode: 429, headers: ["Retry-After": "2"], body: Data()),
            .init(statusCode: 200, headers: ["Content-Type": "application/json"], body: Self.syntheticEmptyFeedData),
        ])
        RateLimitStubURLProtocol.enqueue(path: "/api/guess/today", specs: [
            .init(statusCode: 429, headers: ["Retry-After": "3"], body: Data()),
            .init(statusCode: 200, headers: ["Content-Type": "application/json"], body: todayFixture),
        ])
        RateLimitStubURLProtocol.enqueue(path: "/api/guess/groups/fixture-board", specs: [
            .init(statusCode: 429, headers: ["Retry-After": "5"], body: Data()),
            .init(statusCode: 200, headers: ["Content-Type": "application/json"], body: groupBoardFixture),
        ])
        RateLimitStubURLProtocol.enqueue(path: "/api/guess/board", specs: [
            .init(statusCode: 429, headers: ["Retry-After": "6"], body: Data()),
            .init(statusCode: 200, headers: ["Content-Type": "application/json"], body: Self.syntheticPublicBoardData),
        ])

        let client = makeClient(sleepRecorder: recorder)

        let feedResult = try await client.fetchDiscoverFeedResolvingPrincipal(
            limit: 20,
            offset: 0,
            eventPct: 0.15,
            edition: nil,
            cacheTTL: nil
        )
        XCTAssertEqual(feedResult.response.items.count, 0)

        let edition = try await client.fetchDailyGameToday12619()
        XCTAssertEqual(edition.pack.cards.count, 15)

        let groupBoard = try await client.fetchDailyGameGroupBoard12619(groupCode: "fixture-board")
        XCTAssertEqual(groupBoard.groupCode, "fixture-board")

        let publicBoard = try await client.fetchDailyGamePublicBoard12619()
        XCTAssertEqual(publicBoard.entries.first?.nickname, "Sam")

        XCTAssertEqual(RateLimitStubURLProtocol.requestCount(forPath: "/api/feed"), 2)
        XCTAssertEqual(RateLimitStubURLProtocol.requestCount(forPath: "/api/guess/today"), 2)
        XCTAssertEqual(RateLimitStubURLProtocol.requestCount(forPath: "/api/guess/groups/fixture-board"), 2)
        XCTAssertEqual(RateLimitStubURLProtocol.requestCount(forPath: "/api/guess/board"), 2)
        XCTAssertEqual(recorder.delays, [2.0, 3.0, 5.0, 6.0])
    }

    func testPostMutationIsNeverRetriedOn429() async throws {
        let recorder = SleepRecorder()
        RateLimitStubURLProtocol.enqueue(path: "/api/notifications/register", specs: [
            .init(statusCode: 429, headers: ["Retry-After": "2"], body: Data()),
            .init(statusCode: 200, headers: ["Content-Type": "application/json"], body: Data(#"{"status":"ok"}"#.utf8)),
        ])

        let client = makeClient(sleepRecorder: recorder)
        do {
            _ = try await client.registerDeviceToken(
                deviceToken: "synth-token-01",
                platform: "ios",
                userId: nil
            )
            XCTFail("Expected POST 429 to throw without retrying")
        } catch let error as APIError {
            guard case .httpError(let code, _) = error else {
                XCTFail("Unexpected error: \(error)")
                return
            }
            XCTAssertEqual(code, 429)
        }

        XCTAssertEqual(RateLimitStubURLProtocol.requestCount(forPath: "/api/notifications/register"), 1)
        XCTAssertTrue(recorder.delays.isEmpty)
    }

    func testCancellationDuringRetryAfterWaitAbortsWithoutSecondRequest() async throws {
        let recorder = SleepRecorder()
        RateLimitStubURLProtocol.enqueue(path: "/api/teams/harbor-hawks", specs: [
            .init(statusCode: 429, headers: ["Retry-After": "10"], body: Data()),
            .init(statusCode: 200, headers: ["Content-Type": "application/json"], body: Self.syntheticTeamPageData),
        ])

        let client = makeClient(
            sleepRecorder: recorder,
            sleepOverride: { _ in
                throw CancellationError()
            }
        )

        do {
            _ = try await client.fetchTeamPage(slug: "harbor-hawks")
            XCTFail("Expected cancellation error during Retry-After wait")
        } catch let error as APIError {
            XCTAssertTrue(error.isCancellation, "Expected cancellation error, got \(error)")
        }

        XCTAssertEqual(RateLimitStubURLProtocol.requestCount(forPath: "/api/teams/harbor-hawks"), 1)
        XCTAssertEqual(recorder.delays, [10.0])
    }

    func testRetryAfterExceeding10SecondsSkipsSleepAndReturns429StraightBack() async throws {
        let url = URL(string: "https://api.bainluck.com/api/feed")!
        let tooLongHeader = HTTPURLResponse(
            url: url,
            statusCode: 429,
            httpVersion: "HTTP/1.1",
            headerFields: ["Retry-After": "99999"]
        )!
        XCTAssertNil(APIClient.rateLimitRetryDelay(response: tooLongHeader, bodyData: Data()))

        let borderlineOverHeader = HTTPURLResponse(
            url: url,
            statusCode: 429,
            httpVersion: "HTTP/1.1",
            headerFields: ["Retry-After": "11"]
        )!
        XCTAssertNil(APIClient.rateLimitRetryDelay(response: borderlineOverHeader, bodyData: Data()))

        let tenSecHeader = HTTPURLResponse(
            url: url,
            statusCode: 429,
            httpVersion: "HTTP/1.1",
            headerFields: ["Retry-After": "10"]
        )!
        XCTAssertEqual(APIClient.rateLimitRetryDelay(response: tenSecHeader, bodyData: Data()), 10.0)

        let recorder = SleepRecorder()
        RateLimitStubURLProtocol.enqueue(path: "/api/teams/harbor-hawks", specs: [
            .init(
                statusCode: 429,
                headers: ["Retry-After": "45"],
                body: Data(#"{"detail":"Rate limit exceeded","retry_after":45}"#.utf8)
            ),
            .init(
                statusCode: 200,
                headers: ["Content-Type": "application/json"],
                body: Self.syntheticTeamPageData
            ),
        ])

        let client = makeClient(sleepRecorder: recorder)
        do {
            _ = try await client.fetchTeamPage(slug: "harbor-hawks")
            XCTFail("Expected >10s 429 to return straight back without quiet retry")
        } catch let error as APIError {
            guard case .httpError(let code, _) = error else {
                XCTFail("Unexpected error: \(error)")
                return
            }
            XCTAssertEqual(code, 429)
        }

        XCTAssertEqual(RateLimitStubURLProtocol.requestCount(forPath: "/api/teams/harbor-hawks"), 1)
        XCTAssertTrue(recorder.delays.isEmpty)
    }
}
