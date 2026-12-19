import XCTest
@testable import Bain_Luck

final class ProductionNetworkGuard15087Tests: XCTestCase {
    func testWriteShapedRequestThroughAppClientNeverLeavesProcessUnderXCTest() async {
        ProductionNetworkBlockerURLProtocol15087.installIfRunningUnderXCTest()
        ProductionNetworkBlockerURLProtocol15087.resetRecordedBlockedRequests()

        XCTAssertTrue(ProductionNetworkBlockerURLProtocol15087.isRunningUnderXCTest)
        XCTAssertTrue(ProductionNetworkBlockerURLProtocol15087.isProductionHost("api.bainluck.com"))
        XCTAssertTrue(ProductionNetworkBlockerURLProtocol15087.isProductionHost("bainluck.com"))
        XCTAssertTrue(ProductionNetworkBlockerURLProtocol15087.isProductionHost("www.bainluck.com"))
        XCTAssertFalse(ProductionNetworkBlockerURLProtocol15087.isProductionHost("127.0.0.1"))
        XCTAssertFalse(ProductionNetworkBlockerURLProtocol15087.isProductionHost("localhost"))

        do {
            _ = try await APIClient.shared.submitDailyGameGroupEntry12619(
                groupCode: "not-a-group-15087",
                submission: DailyGameGroupEntrySubmission12619(
                    day: "2026-12-07",
                    nickname: "GuardTest",
                    answers: [],
                    stepTimes: []
                )
            )
            XCTFail("Expected APIClient.shared write to be blocked under XCTest before leaving process")
        } catch let apiError as APIError {
            guard case .networkError(let underlying) = apiError else {
                return XCTFail("Expected .networkError wrapping local block, got \(apiError)")
            }
            let nsError = underlying as NSError
            XCTAssertEqual(nsError.domain, ProductionNetworkBlockerURLProtocol15087.errorDomain)
            XCTAssertEqual(nsError.code, ProductionNetworkBlockerURLProtocol15087.blockedErrorCode)
        } catch {
            XCTFail("Expected APIError.networkError from production blocker, got \(error)")
        }

        let blocked = ProductionNetworkBlockerURLProtocol15087.recordedBlockedRequests
        XCTAssertTrue(
            blocked.contains {
                $0.method == "POST"
                    && $0.urlString.contains("api.bainluck.com")
                    && $0.urlString.contains("/api/guess/groups/not-a-group-15087/entries")
            },
            "Expected blocked POST entry in \(blocked)"
        )
    }

    func testURLSessionSharedAlsoBlocksProductionHostUnderXCTest() async throws {
        ProductionNetworkBlockerURLProtocol15087.installIfRunningUnderXCTest()
        ProductionNetworkBlockerURLProtocol15087.resetRecordedBlockedRequests()

        let url = try XCTUnwrap(URL(string: "https://api.bainluck.com/api/health"))
        do {
            _ = try await URLSession.shared.data(from: url)
            XCTFail("Expected URLSession.shared production request to be blocked under XCTest")
        } catch {
            let nsError = error as NSError
            XCTAssertEqual(nsError.domain, ProductionNetworkBlockerURLProtocol15087.errorDomain)
            XCTAssertEqual(nsError.code, ProductionNetworkBlockerURLProtocol15087.blockedErrorCode)
        }

        let blocked = ProductionNetworkBlockerURLProtocol15087.recordedBlockedRequests
        XCTAssertTrue(
            blocked.contains { $0.method == "GET" && $0.urlString == "https://api.bainluck.com/api/health" },
            "Expected blocked GET in \(blocked)"
        )
    }
}
