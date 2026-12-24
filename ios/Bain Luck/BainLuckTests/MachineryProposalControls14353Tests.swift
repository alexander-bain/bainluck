import Foundation
import SwiftUI
import XCTest
@testable import Bain_Luck

/// `#14353` — Owner Keep / Kill controls + `"Proposed"` mark on iPhone Discover proposal cards.
@MainActor
final class MachineryProposalControls14353Tests: XCTestCase {

    private final class MockURLProtocol: URLProtocol, @unchecked Sendable {
        nonisolated(unsafe) static var handler: ((URLRequest) throws -> (HTTPURLResponse, Data))?
        nonisolated(unsafe) static var requestCount = 0

        override class func canInit(with request: URLRequest) -> Bool { true }
        override class func canonicalRequest(for request: URLRequest) -> URLRequest { request }

        override func startLoading() {
            Self.requestCount += 1
            guard let handler = Self.handler else {
                client?.urlProtocol(self, didFailWithError: URLError(.badServerResponse))
                return
            }
            do {
                let (response, data) = try handler(request)
                client?.urlProtocol(self, didReceive: response, cacheStoragePolicy: .notAllowed)
                client?.urlProtocol(self, didLoad: data)
                client?.urlProtocolDidFinishLoading(self)
            } catch {
                client?.urlProtocol(self, didFailWithError: error)
            }
        }

        override func stopLoading() {}
    }

    func testProposedSlugAndGroupingIdNormalization() {
        XCTAssertTrue(MachineryProposalHelper14353.isProposedSlug("machinery-fed-and-macro"))
        XCTAssertTrue(MachineryProposalHelper14353.isProposedSlug(" roundup:machinery-ai-race "))
        XCTAssertFalse(MachineryProposalHelper14353.isProposedSlug("by-december-31"))
        XCTAssertFalse(MachineryProposalHelper14353.isProposedSlug("roundup-oscars-best-picture"))

        XCTAssertEqual(
            MachineryProposalHelper14353.groupingId(forSlug: "machinery-fed-and-macro"),
            "roundup:machinery-fed-and-macro"
        )
        XCTAssertEqual(
            MachineryProposalHelper14353.groupingId(forSlug: "roundup:machinery-ai-race"),
            "roundup:machinery-ai-race"
        )
        XCTAssertNil(MachineryProposalHelper14353.groupingId(forSlug: "oscars-best-picture"))
    }

    func testMemberMetadataExtractsDistinctIdsAndNamesFromMachineryCard() {
        let card = MachineryCardContract(
            slug: "machinery-ai-race",
            formId: .contenderSpotlight,
            kicker: "PROPOSED",
            title: "AI Race",
            outcomeRows: [
                MachineryOutcomeVisual(
                    outcomeId: 10,
                    marketId: 1001,
                    name: "OpenAI",
                    probability: 0.55,
                    renderedPercent: 55
                ),
                MachineryOutcomeVisual(
                    outcomeId: 11,
                    marketId: 1002,
                    name: "Anthropic",
                    probability: 0.35,
                    renderedPercent: 35
                ),
            ]
        )

        let meta = MachineryProposalHelper14353.memberMetadata(from: card)
        XCTAssertEqual(meta.ids, [1001, 1002])
        XCTAssertEqual(meta.names, ["OpenAI", "Anthropic"])
    }

    func testMemberMetadataOmitsOutcomeIdFallbackWhenMarketIdIsNil() {
        let card = MachineryCardContract(
            slug: "machinery-ai-race",
            formId: .contenderSpotlight,
            kicker: "PROPOSED",
            title: "AI Race",
            outcomeRows: [
                MachineryOutcomeVisual(
                    outcomeId: 10,
                    marketId: nil,
                    name: "OpenAI",
                    probability: 0.55,
                    renderedPercent: 55
                ),
                MachineryOutcomeVisual(
                    outcomeId: 11,
                    marketId: 1002,
                    name: "Anthropic",
                    probability: 0.35,
                    renderedPercent: 35
                ),
            ],
            unpricedOutcomes: [
                MachineryOutcomeVisual(
                    outcomeId: 12,
                    marketId: nil,
                    name: "DeepMind",
                    probability: 0.0,
                    renderedPercent: 0
                ),
            ]
        )

        let meta = MachineryProposalHelper14353.memberMetadata(from: card)
        XCTAssertEqual(meta.ids, [1002])
        XCTAssertEqual(meta.names, ["OpenAI", "Anthropic", "DeepMind"])
    }

    func testMemberMetadataWithBundleMatchesBundleItemsWithoutCardRows() throws {
        let bundleJSON = Data(#"""
        {
          "id": "roundup:machinery-ai-race",
          "title": "AI Race",
          "kind": "roundup",
          "items": [
            {
              "type": "futures",
              "score": 100,
              "data": {
                "id": 5001,
                "name": "First Bundle Market",
                "top_outcomes": []
              }
            },
            {
              "type": "futures",
              "score": 90,
              "data": {
                "id": 5002,
                "name": "Second Bundle Market",
                "top_outcomes": []
              }
            }
          ]
        }
        """#.utf8)
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        let bundle = try decoder.decode(FeedBundle.self, from: bundleJSON)

        let card = MachineryCardContract(
            slug: "machinery-ai-race",
            formId: .contenderSpotlight,
            kicker: "PROPOSED",
            title: "AI Race",
            eventRows: [
                MachineryEventVisualItem(
                    eventId: 2001,
                    awayShort: "AWY",
                    homeShort: "HME",
                    awayPct: 50,
                    homePct: 50
                ),
            ],
            outcomeRows: [
                MachineryOutcomeVisual(
                    outcomeId: 10,
                    marketId: 1001,
                    name: "Card Outcome",
                    probability: 0.55,
                    renderedPercent: 55
                ),
            ],
            unpricedOutcomes: [
                MachineryOutcomeVisual(
                    outcomeId: 12,
                    marketId: 1003,
                    name: "Unpriced Card Outcome",
                    probability: 0.0,
                    renderedPercent: 0
                ),
            ]
        )

        let meta = MachineryProposalHelper14353.memberMetadata(from: card, bundle: bundle)
        XCTAssertEqual(meta.ids, [5001, 5002])
        XCTAssertEqual(meta.names, ["First Bundle Market", "Second Bundle Market"])
    }

    func testNonOwnerAndDisabledSwitchPerformZeroNetworkRequestsAndRejectSubmit() async throws {
        let suiteName = "MachineryProposalControls14353Tests.Gate.\(UUID().uuidString)"
        let isolatedDefaults = try XCTUnwrap(UserDefaults(suiteName: suiteName))
        defer {
            isolatedDefaults.removePersistentDomain(forName: suiteName)
            GroupingMachineryGate12288.setOverrideDefaultsForTesting(nil)
            MockURLProtocol.handler = nil
            MockURLProtocol.requestCount = 0
        }
        GroupingMachineryGate12288.setOverrideDefaultsForTesting(isolatedDefaults)

        let config = URLSessionConfiguration.ephemeral
        config.protocolClasses = [MockURLProtocol.self]
        let client = APIClient(session: URLSession(configuration: config))
        MockURLProtocol.requestCount = 0

        let publicUser = AuthUser(
            id: 9001,
            email: nil,
            displayName: "Public Reader",
            photoUrl: nil,
            onboardingCompleted: true,
            createdAt: nil
        )
        let ownerAlex = AuthUser(
            id: 364,
            email: nil,
            displayName: "Owner",
            photoUrl: nil,
            onboardingCompleted: true,
            createdAt: nil
        )

        let signedOutVerdicts = try await client.fetchMachineryProposalFeedback(user: nil)
        let publicVerdicts = try await client.fetchMachineryProposalFeedback(user: publicUser)
        let switchOffVerdicts = try await client.fetchMachineryProposalFeedback(user: ownerAlex)

        XCTAssertTrue(signedOutVerdicts.isEmpty)
        XCTAssertTrue(publicVerdicts.isEmpty)
        XCTAssertTrue(switchOffVerdicts.isEmpty)
        XCTAssertEqual(MockURLProtocol.requestCount, 0)

        let payload = MachineryProposalFeedbackSubmission14353(
            groupingId: "roundup:machinery-ai-race",
            label: .keep,
            why: "coherent",
            title: "AI Race",
            memberIds: [1001],
            memberNames: ["OpenAI"]
        )
        do {
            _ = try await client.submitMachineryProposalFeedback(payload, user: ownerAlex)
            XCTFail("Expected unauthorized error when switch is off")
        } catch let APIError.httpError(statusCode, _) {
            XCTAssertEqual(statusCode, 403)
        }
        XCTAssertEqual(MockURLProtocol.requestCount, 0)
    }

    func testAuthorizedFetchAndSubmitDecodeSnakeCasePayloads() async throws {
        let suiteName = "MachineryProposalControls14353Tests.Auth.\(UUID().uuidString)"
        let isolatedDefaults = try XCTUnwrap(UserDefaults(suiteName: suiteName))
        defer {
            isolatedDefaults.removePersistentDomain(forName: suiteName)
            GroupingMachineryGate12288.setOverrideDefaultsForTesting(nil)
            MockURLProtocol.handler = nil
            MockURLProtocol.requestCount = 0
        }
        GroupingMachineryGate12288.setOverrideDefaultsForTesting(isolatedDefaults)

        let ownerAlex = AuthUser(
            id: 364,
            email: "owner@example.com",
            displayName: "Alex",
            photoUrl: nil,
            onboardingCompleted: true,
            createdAt: nil
        )
        GroupingMachineryGate12288.setSwitchEnabled(true, for: ownerAlex)

        var recordedMethods: [String] = []
        MockURLProtocol.requestCount = 0
        MockURLProtocol.handler = { req in
            recordedMethods.append(req.httpMethod ?? "")
            let url = try XCTUnwrap(req.url)
            let http = HTTPURLResponse(
                url: url,
                statusCode: 200,
                httpVersion: nil,
                headerFields: ["Content-Type": "application/json"]
            )!
            if req.httpMethod == "GET" {
                let json = #"""
                {
                  "today": "2026-12-03",
                  "today_verdicts": {
                    "roundup:machinery-ai-race": {
                      "grouping_id": "roundup:machinery-ai-race",
                      "label": "keep",
                      "why": "tight set",
                      "review_day": "2026-12-03"
                    }
                  },
                  "total_rows": 1
                }
                """#
                return (http, Data(json.utf8))
            }
            let json = #"""
            {
              "status": "ok",
              "id": 42,
              "grouping_id": "roundup:machinery-ai-race",
              "label": "kill",
              "why": "too noisy",
              "review_day": "2026-12-03"
            }
            """#
            return (http, Data(json.utf8))
        }

        let config = URLSessionConfiguration.ephemeral
        config.protocolClasses = [MockURLProtocol.self]
        let client = APIClient(session: URLSession(configuration: config))

        let fetched = try await client.fetchMachineryProposalFeedback(user: ownerAlex)
        XCTAssertEqual(
            fetched["roundup:machinery-ai-race"],
            MachineryProposalVerdict14353(
                groupingId: "roundup:machinery-ai-race",
                label: .keep,
                why: "tight set",
                reviewDay: "2026-12-03"
            )
        )

        let saved = try await client.submitMachineryProposalFeedback(
            MachineryProposalFeedbackSubmission14353(
                groupingId: "roundup:machinery-ai-race",
                label: .kill,
                why: "too noisy",
                title: "AI Race",
                memberIds: [1001],
                memberNames: ["OpenAI"]
            ),
            user: ownerAlex
        )
        XCTAssertEqual(saved.label, .kill)
        XCTAssertEqual(saved.why, "too noisy")
        XCTAssertEqual(recordedMethods, ["GET", "POST"])
    }
}
