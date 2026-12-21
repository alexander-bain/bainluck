import SwiftUI
import XCTest
@testable import Bain_Luck

private actor LiveCollectionsScriptedHubService16165: ContainerHubLoading {
    enum PrimaryOutcome: Sendable {
        case http(Int)
        case response(ContainerHubResponse)
    }

    enum LiveOutcome: Sendable {
        case envelope(LiveSetsEnvelope16165)
        case failure(Int)
    }

    private var primaryOutcomes: [PrimaryOutcome]
    private var liveOutcomes: [LiveOutcome]
    private(set) var primaryCalls = 0
    private(set) var liveCalls = 0

    init(primary: [PrimaryOutcome], live: [LiveOutcome]) {
        self.primaryOutcomes = primary
        self.liveOutcomes = live
    }

    func load(slug: String) async throws -> ContainerHubResponse {
        primaryCalls += 1
        guard !primaryOutcomes.isEmpty else {
            throw APIError.httpError(statusCode: 404, body: nil)
        }
        switch primaryOutcomes.removeFirst() {
        case .http(let code):
            throw APIError.httpError(statusCode: code, body: nil)
        case .response(let response):
            return response
        }
    }

    func loadLiveCollections() async throws -> LiveSetsEnvelope16165 {
        liveCalls += 1
        guard !liveOutcomes.isEmpty else {
            return .empty
        }
        switch liveOutcomes.removeFirst() {
        case .envelope(let envelope):
            return envelope
        case .failure(let code):
            throw APIError.httpError(statusCode: code, body: nil)
        }
    }
}

final class Now23LiveCollectionsReaderTests: XCTestCase {
    private static func decodeWithAPIClientDecoder<T: Decodable>(_ type: T.Type, jsonObject: Any) throws -> T {
        let data = try JSONSerialization.data(withJSONObject: jsonObject)
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        return try decoder.decode(T.self, from: data)
    }

    private static func sampleLivePayload() -> [String: Any] {
        [
            "kit_page_version": 1,
            "status": "live",
            "refilled_at": "2026-12-17T08:30:00+00:00",
            "count": 1,
            "collections": [
                [
                    "kit_page_version": 1,
                    "state": "live",
                    "kind": "question_kind",
                    "question_kind": "release_delays",
                    "slug": "release-delays",
                    "title": "Release Delays",
                    "kicker": "ENTERTAINMENT & TECH",
                    "caption": "1 view across 3 open markets",
                    "market_count": 3,
                    "section_count": 1,
                    "variants": ["plain_bar_stack"],
                    "covered_market_ids": [7101, 7102, 7103],
                    "members": [
                        ["id": 7101, "name": "Will Comet Project be delayed past June?", "probability": 0.44],
                        ["id": 7102, "name": "Will Harbor Signal ship late?", "probability": NSNull()],
                        ["id": 7103, "name": "Will Beacon Quest be pushed back?", "outcomes": []],
                    ],
                    "sections": [
                        [
                            "kit_version": 1,
                            "id": "sec-delays-1",
                            "layout": "stack",
                            "variant": "plain_bar_stack",
                            "kicker": "ENTERTAINMENT & TECH",
                            "common_headline": "Delayed launches",
                            "body": [
                                "items": [
                                    [
                                        "id": "row-7101",
                                        "route": ["kind": "market", "id": 7101, "slug": NSNull()],
                                        "provenance": ["market_id": 7101],
                                        "marks": [
                                            ["mark": "word", "text": "Comet Project", "width": "flex"],
                                            ["mark": "number", "value": 44, "display": "44%", "unit": "%"],
                                        ],
                                    ],
                                    [
                                        "id": "row-7102",
                                        "route": ["kind": "market", "id": 7102, "slug": NSNull()],
                                        "provenance": ["market_id": 7102],
                                        "marks": [
                                            ["mark": "word", "text": "Harbor Signal", "width": "flex"],
                                            ["mark": "number", "value": NSNull(), "display": "0%", "unit": "%"],
                                        ],
                                    ],
                                    [
                                        "id": "row-7103",
                                        "route": ["kind": "market", "id": 7103, "slug": NSNull()],
                                        "provenance": ["market_id": 7103],
                                        "marks": [
                                            ["mark": "word", "text": "Beacon Quest", "width": "flex"],
                                            ["mark": "number", "value": 140, "display": "140%", "unit": "%"],
                                        ],
                                    ],
                                ],
                            ],
                        ],
                    ],
                ],
            ],
        ]
    }

    func testPriceFormatterNeverInventsZeroWhilePreservingGenuineZero() throws {
        XCTAssertEqual(
            LiveCollectionPriceFormatter16165.formatMemberPrice(
                probability: nil,
                renderedPercent: nil,
                outcomeId: nil,
                primaryOutcomeId: nil,
                outcomes: nil
            ),
            "—"
        )
        XCTAssertEqual(
            LiveCollectionPriceFormatter16165.formatMemberPrice(
                probability: .nan,
                renderedPercent: nil,
                outcomeId: nil,
                primaryOutcomeId: nil,
                outcomes: nil
            ),
            "—"
        )
        XCTAssertEqual(
            LiveCollectionPriceFormatter16165.formatMemberPrice(
                probability: 1.4,
                renderedPercent: nil,
                outcomeId: nil,
                primaryOutcomeId: nil,
                outcomes: nil
            ),
            "—"
        )
        XCTAssertEqual(
            LiveCollectionPriceFormatter16165.formatMemberPrice(
                probability: -0.1,
                renderedPercent: nil,
                outcomeId: nil,
                primaryOutcomeId: nil,
                outcomes: nil
            ),
            "—"
        )
        XCTAssertEqual(
            LiveCollectionPriceFormatter16165.formatMemberPrice(
                probability: 0.0,
                renderedPercent: nil,
                outcomeId: nil,
                primaryOutcomeId: nil,
                outcomes: nil
            ),
            "0%"
        )
        XCTAssertEqual(
            LiveCollectionPriceFormatter16165.formatMemberPrice(
                probability: 0.0,
                renderedPercent: 0,
                outcomeId: nil,
                primaryOutcomeId: nil,
                outcomes: nil
            ),
            "0%"
        )
        XCTAssertEqual(
            LiveCollectionPriceFormatter16165.formatMemberPrice(
                probability: 0.44,
                renderedPercent: nil,
                outcomeId: nil,
                primaryOutcomeId: nil,
                outcomes: nil
            ),
            "44%"
        )

        let yesNo = [
            LiveCollectionRawOutcome16165(id: 1, outcomeId: nil, name: "No", label: nil, currentProbability: 0.8, probability: nil, renderedPercent: nil),
            LiveCollectionRawOutcome16165(id: 2, outcomeId: nil, name: "Yes", label: nil, currentProbability: 0.2, probability: nil, renderedPercent: nil),
        ]
        XCTAssertEqual(
            LiveCollectionPriceFormatter16165.formatMemberPrice(
                probability: nil,
                renderedPercent: nil,
                outcomeId: nil,
                primaryOutcomeId: nil,
                outcomes: yesNo
            ),
            "20%"
        )

        let yesNull = [
            LiveCollectionRawOutcome16165(id: 1, outcomeId: nil, name: "No", label: nil, currentProbability: 0.8, probability: nil, renderedPercent: nil),
            LiveCollectionRawOutcome16165(id: 2, outcomeId: nil, name: "Yes", label: nil, currentProbability: nil, probability: nil, renderedPercent: nil),
        ]
        XCTAssertEqual(
            LiveCollectionPriceFormatter16165.formatMemberPrice(
                probability: nil,
                renderedPercent: nil,
                outcomeId: nil,
                primaryOutcomeId: nil,
                outcomes: yesNull
            ),
            "—"
        )

        let ambiguousMulti = [
            LiveCollectionRawOutcome16165(id: 11, outcomeId: nil, name: "Harbor", label: nil, currentProbability: 0.6, probability: nil, renderedPercent: nil),
            LiveCollectionRawOutcome16165(id: 12, outcomeId: nil, name: "Beacon", label: nil, currentProbability: 0.4, probability: nil, renderedPercent: nil),
        ]
        XCTAssertEqual(
            LiveCollectionPriceFormatter16165.formatMemberPrice(
                probability: nil,
                renderedPercent: nil,
                outcomeId: nil,
                primaryOutcomeId: nil,
                outcomes: ambiguousMulti
            ),
            "—"
        )
        XCTAssertEqual(
            LiveCollectionPriceFormatter16165.formatMemberPrice(
                probability: nil,
                renderedPercent: nil,
                outcomeId: 12,
                primaryOutcomeId: nil,
                outcomes: ambiguousMulti
            ),
            "40%"
        )
        XCTAssertEqual(
            LiveCollectionPriceFormatter16165.formatMemberPrice(
                probability: nil,
                renderedPercent: nil,
                outcomeId: nil,
                primaryOutcomeId: 11,
                outcomes: ambiguousMulti
            ),
            "60%"
        )
    }

    func testInvalidRenderedPercentOverridesIgnoreExtremesAndRetainValidProbability() throws {
        XCTAssertNil(LiveCollectionPriceFormatter16165.sanitizedRenderedPercent(nil))
        XCTAssertNil(LiveCollectionPriceFormatter16165.sanitizedRenderedPercent(.nan))
        XCTAssertNil(LiveCollectionPriceFormatter16165.sanitizedRenderedPercent(.infinity))
        XCTAssertNil(LiveCollectionPriceFormatter16165.sanitizedRenderedPercent(-.infinity))
        XCTAssertNil(LiveCollectionPriceFormatter16165.sanitizedRenderedPercent(1e20))
        XCTAssertNil(LiveCollectionPriceFormatter16165.sanitizedRenderedPercent(-1e20))
        XCTAssertNil(LiveCollectionPriceFormatter16165.sanitizedRenderedPercent(150))
        XCTAssertNil(LiveCollectionPriceFormatter16165.sanitizedRenderedPercent(-5))
        XCTAssertEqual(LiveCollectionPriceFormatter16165.sanitizedRenderedPercent(0), 0)
        XCTAssertEqual(LiveCollectionPriceFormatter16165.sanitizedRenderedPercent(50), 50)
        XCTAssertEqual(LiveCollectionPriceFormatter16165.sanitizedRenderedPercent(100), 100)

        let payload: [String: Any] = [
            "kit_page_version": 1,
            "status": "live",
            "count": 1,
            "collections": [
                [
                    "kit_page_version": 1,
                    "state": "live",
                    "kind": "question_kind",
                    "slug": "harbor-schedule-outlook",
                    "title": "Harbor Schedule",
                    "members": [
                        ["id": 9101, "name": "Cedar Line extreme high", "probability": 0.5, "rendered_percent": 1e20],
                        ["id": 9102, "name": "Cedar Line extreme low", "probability": 0.5, "rendered_percent": -1e20],
                        ["id": 9103, "name": "Cedar Line above hundred", "probability": 0.5, "rendered_percent": 150],
                        ["id": 9104, "name": "Cedar Line below zero", "probability": 0.5, "rendered_percent": -5],
                        [
                            "id": 9105,
                            "name": "Birch Dock outcome extreme high",
                            "outcome_id": 501,
                            "outcomes": [
                                ["id": 501, "name": "Yes", "probability": 0.5, "rendered_percent": 1e20],
                                ["id": 502, "name": "No", "probability": 0.5, "rendered_percent": 50],
                            ],
                        ],
                        [
                            "id": 9106,
                            "name": "Birch Dock outcome extreme low",
                            "outcome_id": 601,
                            "outcomes": [
                                ["id": 601, "name": "Yes", "probability": 0.5, "rendered_percent": -1e20],
                                ["id": 602, "name": "No", "probability": 0.5, "rendered_percent": 50],
                            ],
                        ],
                        ["id": 9107, "name": "Maple Pier zero control", "probability": 0.0, "rendered_percent": 0],
                        ["id": 9108, "name": "Maple Pier fifty control", "probability": 0.5, "rendered_percent": 50],
                        ["id": 9109, "name": "Maple Pier hundred control", "probability": 1.0, "rendered_percent": 100],
                        ["id": 9110, "name": "Alder Quay missing probability", "rendered_percent": 1e20],
                    ],
                ],
            ],
        ]

        let envelope = try Self.decodeWithAPIClientDecoder(
            LiveSetsEnvelope16165.self,
            jsonObject: payload
        )
        let collection = try XCTUnwrap(envelope.findCollection(matchingSlug: "harbor-schedule-outlook"))
        XCTAssertEqual(
            collection.members,
            [
                LiveCollectionMember16165(id: 9101, name: "Cedar Line extreme high", priceLabel: "50%"),
                LiveCollectionMember16165(id: 9102, name: "Cedar Line extreme low", priceLabel: "50%"),
                LiveCollectionMember16165(id: 9103, name: "Cedar Line above hundred", priceLabel: "50%"),
                LiveCollectionMember16165(id: 9104, name: "Cedar Line below zero", priceLabel: "50%"),
                LiveCollectionMember16165(id: 9105, name: "Birch Dock outcome extreme high", priceLabel: "50%"),
                LiveCollectionMember16165(id: 9106, name: "Birch Dock outcome extreme low", priceLabel: "50%"),
                LiveCollectionMember16165(id: 9107, name: "Maple Pier zero control", priceLabel: "0%"),
                LiveCollectionMember16165(id: 9108, name: "Maple Pier fifty control", priceLabel: "50%"),
                LiveCollectionMember16165(id: 9109, name: "Maple Pier hundred control", priceLabel: "100%"),
                LiveCollectionMember16165(id: 9110, name: "Alder Quay missing probability", priceLabel: "—"),
            ]
        )
    }

    func testKitNumberMarkSanitizationInSectionsAndMembers() throws {
        let envelope = try Self.decodeWithAPIClientDecoder(
            LiveSetsEnvelope16165.self,
            jsonObject: Self.sampleLivePayload()
        )
        XCTAssertEqual(envelope.status, .live)
        let collection = try XCTUnwrap(envelope.findCollection(matchingSlug: "release-delays"))
        XCTAssertEqual(collection.members.map(\.priceLabel), ["44%", "—", "—"])

        guard case .stack(let stackBody) = try XCTUnwrap(collection.sections.first?.body) else {
            return XCTFail("Expected stack section")
        }
        guard case .number(let n0) = stackBody.items[0].marks[1],
              case .number(let n1) = stackBody.items[1].marks[1],
              case .number(let n2) = stackBody.items[2].marks[1] else {
            return XCTFail("Expected number marks on stack items")
        }
        XCTAssertEqual(n0.safeDisplayText, "44%")
        XCTAssertEqual(n1.safeDisplayText, "—")
        XCTAssertTrue(n1.isSanitizedNoReading)
        XCTAssertEqual(n2.safeDisplayText, "—")
        XCTAssertTrue(n2.isSanitizedNoReading)

        // Genuine 0% and non-percent days stay intact
        let zeroMark = KitV1NumberMark(value: 0, display: "0%", unit: .percent)
        XCTAssertFalse(zeroMark.isSanitizedNoReading)
        XCTAssertEqual(zeroMark.safeDisplayText, "0%")

        let daysMark = KitV1NumberMark(value: 140, display: "140d", unit: .days)
        XCTAssertFalse(daysMark.isSanitizedNoReading)
        XCTAssertEqual(daysMark.safeDisplayText, "140d")
    }

    func testExtractsMembersFromSectionsAndResolvesQuestionKindAliasSlug() throws {
        let aliasPayload: [String: Any] = [
            "kit_page_version": 1,
            "status": "live",
            "refilled_at": "2026-12-17T08:30:00+00:00",
            "count": 1,
            "collections": [
                [
                    "kit_page_version": 1,
                    "state": "live",
                    "kind": "question_kind",
                    "question_kind": "casting",
                    "slug": "casting-outlook",
                    "title": "Casting Announcements",
                    "kicker": "ENTERTAINMENT & TECH",
                    "caption": "2 views across 3 open markets",
                    "covered_market_ids": [8201, 8202, 8203],
                    "sections": [
                        [
                            "kit_version": 1,
                            "id": "sec-casting-stack",
                            "layout": "stack",
                            "common_headline": "Lead roles",
                            "body": [
                                "items": [
                                    [
                                        "id": "s-8201",
                                        "provenance": ["market_id": 8201],
                                        "marks": [
                                            ["mark": "word", "text": "Will Northbound Studio cast a newcomer?"],
                                            ["mark": "number", "value": 12, "display": "12d", "unit": "days"],
                                            ["mark": "number", "value": 0, "display": "0%", "unit": "%"],
                                        ],
                                    ],
                                ],
                            ],
                        ],
                        [
                            "kit_version": 1,
                            "id": "sec-casting-grid",
                            "layout": "grid",
                            "common_headline": "Studio grid",
                            "body": [
                                "show_column_headers": true,
                                "row_layout": "matrix",
                                "columns": [["key": "yes", "label": "Chance"]],
                                "rows": [
                                    [
                                        "id": "r-8202",
                                        "leading": [["mark": "word", "text": "Will Silverpine Film pick a comedy lead?"]],
                                        "cells": [[
                                            "column_key": "yes",
                                            "provenance": ["market_id": 8202],
                                            "marks": [["mark": "number", "value": 63, "display": "63%", "unit": "%"]],
                                        ]],
                                    ],
                                ],
                            ],
                        ],
                    ],
                ],
            ],
        ]

        let envelope = try Self.decodeWithAPIClientDecoder(
            LiveSetsEnvelope16165.self,
            jsonObject: aliasPayload
        )
        let byCanonical = try XCTUnwrap(envelope.findCollection(matchingSlug: "casting-outlook"))
        let byAlias = try XCTUnwrap(envelope.findCollection(matchingSlug: "casting"))
        let byPrefixed = try XCTUnwrap(envelope.findCollection(matchingSlug: "machinery-casting"))
        XCTAssertEqual(byCanonical, byAlias)
        XCTAssertEqual(byCanonical, byPrefixed)
        XCTAssertNil(envelope.findCollection(matchingSlug: "bad/slug"))
        XCTAssertEqual(
            byAlias.members,
            [
                LiveCollectionMember16165(id: 8201, name: "Will Northbound Studio cast a newcomer?", priceLabel: "0%"),
                LiveCollectionMember16165(id: 8202, name: "Will Silverpine Film pick a comedy lead?", priceLabel: "63%"),
            ]
        )
    }

    func testEnvelopeStatusDistinctions() throws {
        for status in ["empty", "not_available", "stale", "unavailable"] {
            let env = try Self.decodeWithAPIClientDecoder(
                LiveSetsEnvelope16165.self,
                jsonObject: [
                    "kit_page_version": 1,
                    "status": status,
                    "refilled_at": NSNull(),
                    "count": NSNull(),
                    "collections": [],
                ]
            )
            XCTAssertEqual(env.status.rawValue, status)
            XCTAssertTrue(env.collections.isEmpty)
        }
    }

    @MainActor
    func testViewModelFallsBackToLiveSetsOn404AndRetainsOnRefreshFailure() async throws {
        let envelope = try Self.decodeWithAPIClientDecoder(
            LiveSetsEnvelope16165.self,
            jsonObject: Self.sampleLivePayload()
        )
        let service = LiveCollectionsScriptedHubService16165(
            primary: [.http(404), .http(404)],
            live: [.envelope(envelope), .failure(503)]
        )
        let vm = ContainerHubViewModel(slug: "release-delays", service: service, retryDelayNanoseconds: 0)
        await vm.load()

        guard case .liveCollection(let loaded) = vm.state else {
            return XCTFail("Expected .liveCollection after 404 fallback")
        }
        XCTAssertEqual(loaded.title, "Release Delays")
        XCTAssertNil(vm.refreshError)

        // Failed reload must keep the previously loaded live collection and mark refreshError.
        await vm.load()
        guard case .liveCollection(let retained) = vm.state else {
            return XCTFail("Expected retained .liveCollection after 503 reload failure")
        }
        XCTAssertEqual(retained.slug, "release-delays")
        XCTAssertNotNil(vm.refreshError)
    }

    @MainActor
    func testViewModel503OnLiveSetsShowsErrorWithRetryNeverEmpty() async throws {
        let service = LiveCollectionsScriptedHubService16165(
            primary: [.http(404)],
            live: [.failure(503)]
        )
        let vm = ContainerHubViewModel(slug: "release-delays", service: service, retryDelayNanoseconds: 0)
        await vm.load()

        guard case .error(let message) = vm.state else {
            return XCTFail("503 from /api/containers/live-sets must set .error, not .unavailable")
        }
        XCTAssertFalse(message.isEmpty)
    }

    @MainActor
    func testViewModelStaleLiveSetsRemainsUnavailable() async throws {
        let staleEnvelope = try Self.decodeWithAPIClientDecoder(
            LiveSetsEnvelope16165.self,
            jsonObject: [
                "kit_page_version": 1,
                "status": "stale",
                "refilled_at": "2026-12-10T00:00:00+00:00",
                "count": NSNull(),
                "collections": [],
            ]
        )
        let service = LiveCollectionsScriptedHubService16165(
            primary: [.http(404)],
            live: [.envelope(staleEnvelope)]
        )
        let vm = ContainerHubViewModel(slug: "release-delays", service: service, retryDelayNanoseconds: 0)
        await vm.load()

        guard case .unavailable = vm.state else {
            return XCTFail("stale envelope without collection must stay .unavailable")
        }
    }

    #if os(iOS)
    @MainActor
    func testContainerHubRenders390WideLiveCollectionWithSanitizedPrices() throws {
        let envelope = try Self.decodeWithAPIClientDecoder(
            LiveSetsEnvelope16165.self,
            jsonObject: Self.sampleLivePayload()
        )
        let service = LiveCollectionsScriptedHubService16165(
            primary: [.http(404)],
            live: [.envelope(envelope)]
        )

        DailyGameAXTreeCall227.ensureAutomationEnabled()
        let rootView = NavigationStack {
            ContainerHubView(
                slug: "release-delays",
                displayName: "Release Delays",
                service: service
            )
            .navigationDestination(for: Route.self) { RouteDestination(route: $0) }
        }
        let host = hostForMeasurement(rootView, at: .large)
        host.overrideUserInterfaceStyle = .light
        let scene = try XCTUnwrap(
            UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first
        )
        let window = UIWindow(windowScene: scene)
        window.frame = CGRect(x: 0, y: 0, width: 390, height: 844)
        window.rootViewController = host
        window.makeKeyAndVisible()
        defer {
            window.isHidden = true
            window.rootViewController = nil
        }

        let deadline = Date().addingTimeInterval(3.0)
        var collected: [String] = []
        while Date() < deadline {
            host.view.setNeedsLayout()
            host.view.layoutIfNeeded()
            RunLoop.current.run(until: Date().addingTimeInterval(0.05))
            collected = DailyGameAXTreeCall227.strings(in: window)
            if collected.contains(where: { $0.contains("Will Beacon Quest be pushed back?") }) {
                break
            }
        }

        let joined = collected.joined(separator: "\n")
        XCTAssertTrue(joined.contains("ENTERTAINMENT & TECH"), "Missing kicker in:\n\(joined)")
        XCTAssertTrue(joined.contains("Release Delays"), "Missing title in:\n\(joined)")
        XCTAssertTrue(joined.contains("Markets in this collection"), "Missing members heading in:\n\(joined)")
        XCTAssertTrue(joined.contains("Will Comet Project be delayed past June?"), "Missing member 1 in:\n\(joined)")
        XCTAssertTrue(joined.contains("Will Harbor Signal ship late?"), "Missing member 2 in:\n\(joined)")
        XCTAssertTrue(joined.contains("Will Beacon Quest be pushed back?"), "Missing member 3 in:\n\(joined)")
        XCTAssertTrue(joined.contains("44%"), "Missing 44% reading in:\n\(joined)")
        XCTAssertTrue(joined.contains("—"), "Missing sanitized em-dash no-reading in:\n\(joined)")
        let marketAndCardStrings = collected.filter {
            $0.contains("Harbor") || $0.contains("Beacon") || $0.contains("Comet") || $0.contains("Delayed launches")
        }
        XCTAssertFalse(
            marketAndCardStrings.contains(where: { $0.contains("0%") || $0.contains("0 percent") }),
            "Missing price must never render as 0% in:\n\(joined)"
        )
        XCTAssertFalse(
            joined.contains("140%") || joined.contains("140 percent"),
            "Out-of-range percent must never render as 140% in:\n\(joined)"
        )

        if let exportDir = ProcessInfo.processInfo.environment["NOW23_SCREENSHOT_DIR"], !exportDir.isEmpty {
            let fmt = UIGraphicsImageRendererFormat()
            fmt.scale = 2
            let image = UIGraphicsImageRenderer(size: window.bounds.size, format: fmt).image { _ in
                window.drawHierarchy(in: window.bounds, afterScreenUpdates: true)
            }
            if let png = image.pngData() {
                let dirURL = URL(fileURLWithPath: exportDir, isDirectory: true)
                try FileManager.default.createDirectory(at: dirURL, withIntermediateDirectories: true)
                try png.write(to: dirURL.appendingPathComponent("now23-release-delays-ios-390.png"))
            }
        }
    }
    #endif
}
