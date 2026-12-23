import Foundation
import XCTest
@testable import Bain_Luck

@MainActor
final class ContainerHubServiceTests: XCTestCase {
    private nonisolated final class Origin: URLProtocol, @unchecked Sendable {
        private static let lock = NSLock()
        nonisolated(unsafe) private static var body = Data()
        nonisolated(unsafe) private static var status = 200
        nonisolated(unsafe) private static var captured: [URLRequest] = []
        nonisolated(unsafe) private static var missing: Set<String> = []

        static func reset(body: Data, status: Int = 200, missing: Set<String> = []) {
            lock.lock(); defer { lock.unlock() }
            self.body = body
            self.status = status
            self.missing = missing
            captured = []
        }

        static func replace(body: Data, status: Int = 200) {
            lock.lock(); defer { lock.unlock() }
            self.body = body
            self.status = status
        }

        static var requests: [URLRequest] {
            lock.lock(); defer { lock.unlock() }
            return captured
        }

        override class func canInit(with request: URLRequest) -> Bool { true }
        override class func canonicalRequest(for request: URLRequest) -> URLRequest { request }
        override func startLoading() {
            Self.lock.lock()
            Self.captured.append(request)
            let data = Self.body, status = Self.missing.contains(request.url?.path ?? "") ? 404 : Self.status
            Self.lock.unlock()
            let response = HTTPURLResponse(url: request.url!, statusCode: status, httpVersion: "HTTP/1.1",
                headerFields: ["Content-Type": "application/json", "Cache-Control": "max-age=3600"])!
            client?.urlProtocol(self, didReceive: response, cacheStoragePolicy: .allowed)
            client?.urlProtocol(self, didLoad: data)
            client?.urlProtocolDidFinishLoading(self)
        }
        override func stopLoading() {}
    }

    private func service() -> ContainerHubService {
        let configuration = URLSessionConfiguration.ephemeral
        configuration.protocolClasses = [Origin.self]
        configuration.urlCache = URLCache(memoryCapacity: 1_000_000, diskCapacity: 0, diskPath: nil)
        return ContainerHubService(client: APIClient(session: URLSession(configuration: configuration)))
    }

    func testFreshPublishedReadCannotReuseWarmSlugCacheAfterWithdrawal() async throws {
        Origin.reset(body: try ContainerHubFixture.responseData("representative_nfl_week"))
        let service = service()
        let first = try await service.load(slug: "nfl-2026-week-5")
        XCTAssertEqual(first.revision, 4)
        var object = try JSONSerialization.jsonObject(with: ContainerHubFixture.responseData("representative_nfl_week")) as! [String: Any]
        object["state"] = "withdrawn"
        object["revision"] = 5
        Origin.replace(body: try JSONSerialization.data(withJSONObject: object))
        let second = try await service.load(slug: "nfl-2026-week-5")
        XCTAssertEqual(second.revision, 5)
        XCTAssertEqual(second.state, .withdrawn)
        XCTAssertTrue(second.sections.isEmpty)
        XCTAssertEqual(Origin.requests.count, 2)
        XCTAssertTrue(Origin.requests.allSatisfy { $0.url?.path == "/api/containers/nfl-2026-week-5" && $0.httpMethod == "GET" })
    }

    func testFlagOffOrMissingCollection404RemainsUnavailable() async throws {
        Origin.reset(body: Data(#"{"detail":{"state":"unavailable","slug":"mlb-2026-postseason"}}"#.utf8), status: 404)
        do {
            _ = try await service().load(slug: "mlb-2026-postseason")
            XCTFail("404 must not synthesize an empty published response")
        } catch let error as APIError {
            guard case .httpError(statusCode: 404, body: _) = error else { return XCTFail("Wrong error") }
        }
        XCTAssertEqual(
            Origin.requests.map { $0.url?.path },
            ["/api/containers/mlb-2026-postseason", "/api/containers/machinery-mlb-2026-postseason"]
        )
    }

    /// #15382: a shared address leaves out the stored name's internal start; the set still opens, under its stored name.
    func testSharedNameOpensTheSetStoredWithTheInternalStart() async throws {
        Origin.reset(body: Data(#"""
        {"state": "published", "slug": "machinery-harbor-week", "revision": 1, "member_count": 0,
         "children": [], "sections": [],
         "container": {"id": 7, "kind": "roundup", "name": "Harbor Week", "slug": "machinery-harbor-week"}}
        """#.utf8), missing: ["/api/containers/harbor-week"])
        let vm = ContainerHubViewModel(slug: "harbor-week", service: service())
        await vm.load()
        guard case .loaded(let shown) = vm.state else { return XCTFail("A shared address must open its set") }
        XCTAssertEqual(shown.response.slug, "machinery-harbor-week")
        XCTAssertEqual(
            Origin.requests.map { $0.url?.path },
            ["/api/containers/harbor-week", "/api/containers/machinery-harbor-week"]
        )
    }

    /// #15382: the next page, and a refresh that reads it again, ask under the name the set answered with.
    func testLaterPagesOfASharedSetAskUnderItsStoredName15382() async throws {
        func stored(_ page: String) throws -> Data {
            let text = String(decoding: try ContainerHubFixture.responseData(page), as: UTF8.self)
            return Data(text.replacingOccurrences(of: "\"ai\"", with: "\"machinery-ai\"").utf8)
        }
        let short = "/api/containers/ai", full = "/api/containers/machinery-ai"
        Origin.reset(body: try stored("representative_ai_page_1"), missing: [short])
        let vm = ContainerHubViewModel(slug: "ai", service: service())
        await vm.load()
        Origin.replace(body: try stored("representative_ai_page_2"))
        await vm.loadMore()
        XCTAssertNil(vm.pageError)
        guard case .loaded(let shown) = vm.state else { return XCTFail("The next page must not close the set") }
        XCTAssertEqual(shown.members.count, 2)
        XCTAssertEqual(Origin.requests.map { $0.url?.path }, [short, full, full])
        Origin.replace(body: try stored("representative_ai_page_1"))
        await vm.load()
        XCTAssertEqual(Origin.requests.map { $0.url?.path }, [short, full, full, short, full, full])
    }

    func testStoredNameIsAskedForOnlyOnce15382() async throws {
        Origin.reset(body: Data("{}".utf8), status: 404)
        _ = try? await service().load(slug: "machinery-harbor-week")
        XCTAssertEqual(Origin.requests.map { $0.url?.path }, ["/api/containers/machinery-harbor-week"])
    }

    func testThemePageCarriesBothCursorAndRevisionThroughFreshSharedTransport() async throws {
        Origin.reset(body: try ContainerHubFixture.responseData("representative_ai_page_2"))
        let response = try await service().loadPage(slug: "ai", cursor: "WzIsOTIwMV0", revision: 7, limit: 1)
        XCTAssertEqual(response.counts?.shownCount, 2)
        let request = try XCTUnwrap(Origin.requests.first)
        let components = try XCTUnwrap(URLComponents(url: try XCTUnwrap(request.url), resolvingAgainstBaseURL: false))
        XCTAssertEqual(components.path, "/api/containers/ai")
        let query = Dictionary((components.queryItems ?? []).map { ($0.name, $0.value ?? "") }, uniquingKeysWith: { _, last in last })
        XCTAssertEqual(query, ["cursor": "WzIsOTIwMV0", "revision": "7", "limit": "1"])
    }

}
