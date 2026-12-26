#if os(iOS)
import ImageIO
import Messages
import SwiftUI
import UIKit
import Vision
import XCTest
@testable import Bain_Luck

/// `#15351` (`769: A`) — Oddly Fun Showdown iMessage extension (`BainLuckMessages`):
/// - Remote kill switch (`frontend/public/messages-showdown.json`): defaults `true`,
///   hides game when `"enabled": false`, preserves last answer across HTTP/decode/network errors.
/// - Bubble & composer URLs carry `item_id=showdown` & `content_type=game` with `round_code`
///   only in path `/guess/showdown/r/<round_code>`, zero spoilers in caption/subcaption/summaryText,
///   fresh `MSSession` on invite & rematch, and reused `MSSession` on reply.
/// - `ShowdownMessagesAPIClient15351` calls `/api/guess/showdown/rounds*` with error mapping.
/// - Coordinator reuses shared `ShowdownLinkRoundViewModel15350`, `ShowdownLinkStore15350`,
///   and `ShowdownRules14919`, flushes coarse telemetry strictly under `TelemetryConsent`,
///   validates all 12 `iMessage App Icon.stickersiconset` slots, and renders cleanly at 390pt.
@MainActor
final class MessagesShowdown15351Tests: XCTestCase {

    // MARK: - Test Helpers

    private final class MockService15351: ShowdownLinkRoundServiceProtocol15350, @unchecked Sendable {
        var createResult: Result<ShowdownLinkRoundCreateResponse15350, Error>?
        var fetchResults: [Result<ShowdownLinkRoundState15350, Error>] = []
        var submitResults: [Result<ShowdownLinkRoundState15350, Error>] = []
        var rematchResult: Result<ShowdownLinkRematchResponse15350, Error>?
        var onCreateRound: ((String) async throws -> ShowdownLinkRoundCreateResponse15350)?
        var onFetchRound: ((String, String?) async throws -> ShowdownLinkRoundState15350)?

        private(set) var createCalls: [String] = []
        private(set) var fetchCalls: [(String, String?)] = []
        private(set) var submitCalls: [(String, ShowdownLinkEntrySubmission15350)] = []
        private(set) var rematchCalls: [(String, String)] = []

        func createShowdownLinkRound15350(createKey: String) async throws -> ShowdownLinkRoundCreateResponse15350 {
            createCalls.append(createKey)
            if let onCreateRound {
                return try await onCreateRound(createKey)
            }
            if let createResult {
                return try createResult.get()
            }
            throw ShowdownLinkError15350.unavailable(nil)
        }

        func fetchShowdownLinkRound15350(roundCode: String, seatToken: String?) async throws -> ShowdownLinkRoundState15350 {
            fetchCalls.append((roundCode, seatToken))
            if let onFetchRound {
                return try await onFetchRound(roundCode, seatToken)
            }
            if !fetchResults.isEmpty {
                return try fetchResults.removeFirst().get()
            }
            throw ShowdownLinkError15350.notFound(nil)
        }

        func submitShowdownLinkEntry15350(
            roundCode: String,
            submission: ShowdownLinkEntrySubmission15350
        ) async throws -> ShowdownLinkRoundState15350 {
            submitCalls.append((roundCode, submission))
            if !submitResults.isEmpty {
                return try submitResults.removeFirst().get()
            }
            throw ShowdownLinkError15350.unavailable(nil)
        }

        func createShowdownLinkRematch15350(
            roundCode: String,
            seatToken: String
        ) async throws -> ShowdownLinkRematchResponse15350 {
            rematchCalls.append((roundCode, seatToken))
            if let rematchResult {
                return try rematchResult.get()
            }
            throw ShowdownLinkError15350.unavailable(nil)
        }
    }

    private final class SpySink15351: TelemetrySink {
        func setAnalyticsCollectionEnabled(_ enabled: Bool) {}
        func setCrashlyticsCollectionEnabled(_ enabled: Bool) {}
        func resetAnalyticsData() {}
    }

    private final class MockURLProtocol15351: URLProtocol {
        nonisolated(unsafe) static var handler: ((URLRequest) throws -> (HTTPURLResponse, Data))?

        override class func canInit(with request: URLRequest) -> Bool { true }
        override class func canonicalRequest(for request: URLRequest) -> URLRequest { request }

        override func startLoading() {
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

    private func makeIsolatedDefaults() -> (UserDefaults, String) {
        let suite = "MessagesShowdown15351-\(UUID().uuidString)"
        let defaults = UserDefaults(suiteName: suite)!
        defaults.removePersistentDomain(forName: suite)
        return (defaults, suite)
    }

    private static func makePublicCards(withAnswers: Bool = false) -> [ShowdownLinkPublicCard15350] {
        let topics = ["Sports", "Stars", "Odd stuff"]
        let prompts = [
            "Harbor Gulls take the opening series against River Owls?",
            "Cedar City Transit opens the eastbound line before autumn?",
            "Summit Film Guild picks a debut director for its annual prize?",
            "Pinehaven weather station logs 20+ rainy mornings in April?",
            "North Dock Ferries top one million riders this quarter?",
            "Redwood Chess Club crowns an unbeaten rapid champion?",
            "Solstice Observatory spots three bright meteors before midnight?",
            "Bayview Aquarium reopens its kelp gallery by midsummer?",
            "Meadowlark Mile sets a new meet record on opening night?",
            "Brighton Market extends Sunday hours into October?",
        ]
        let answers = [35, 61, 48, 62, 74, 26, 55, 80, 22, 66]
        return (0..<ShowdownRules14919.cardsPerRound).map { idx in
            ShowdownLinkPublicCard15350(
                id: "fx-15351-\(idx + 1)",
                cardId: 900 + idx,
                prompt: prompts[idx],
                sub: "Made-up fixture \(idx + 1).",
                topic: topics[idx % topics.count],
                emoji: "🎯",
                answer: withAnswers ? answers[idx] : nil
            )
        }
    }

    private static func makeState(
        roundCode: String = "maraDevon1",
        seatCount: Int = 2,
        viewerSeat: Int? = 1,
        rematchRoundCode: String? = nil
    ) -> ShowdownLinkRoundState15350 {
        let submitted = viewerSeat != nil
        let maraGuesses = [35, 60, 45, 65, 70, 30, 50, 75, 25, 65]
        let devonGuesses = [40, 58, 50, 62, 74, 24, 55, 81, 20, 66]
        let luckDraws = [15, 92, 12, 88, 14, 91, 10, 12, 85, 11]

        var seats: [ShowdownLinkSeatView15350] = [
            ShowdownLinkSeatView15350(
                seatNumber: 1,
                nickname: "Mara",
                guesses: submitted ? maraGuesses : nil,
                submittedAt: "2026-12-12T14:00:00Z"
            )
        ]
        if seatCount >= 2 {
            seats.append(
                ShowdownLinkSeatView15350(
                    seatNumber: 2,
                    nickname: "Devon",
                    guesses: submitted ? devonGuesses : nil,
                    submittedAt: "2026-12-12T14:15:00Z"
                )
            )
        }

        let result: ShowdownLinkResult15350?
        if submitted {
            if seatCount == 1 {
                result = ShowdownLinkResult15350(
                    rankings: [
                        ShowdownLinkRankingRow15350(seatNumber: 1, nickname: "Mara", cardsWon: 10, totalMiss: 29),
                    ],
                    winnerSeatNumbers: [1],
                    isTie: false,
                    pureLuck: ShowdownLinkPureLuckSummary15350(totalMiss: 469)
                )
            } else {
                result = ShowdownLinkResult15350(
                    rankings: [
                        ShowdownLinkRankingRow15350(seatNumber: 2, nickname: "Devon", cardsWon: 8, totalMiss: 15),
                        ShowdownLinkRankingRow15350(seatNumber: 1, nickname: "Mara", cardsWon: 2, totalMiss: 29),
                    ],
                    winnerSeatNumbers: [2],
                    isTie: false,
                    pureLuck: ShowdownLinkPureLuckSummary15350(totalMiss: 469)
                )
            }
        } else {
            result = nil
        }

        return ShowdownLinkRoundState15350(
            roundCode: roundCode,
            sharePath: "/guess/showdown/r/\(roundCode)",
            createdAt: "2026-12-12T14:00:00Z",
            expiresAt: "2026-12-19T14:00:00Z",
            seatCount: seats.count,
            seatsRemaining: max(0, ShowdownRules14919.maxPlayers - seats.count),
            viewerSeat: viewerSeat,
            cards: makePublicCards(withAnswers: submitted),
            luckGuesses: submitted ? luckDraws : nil,
            seats: seats,
            result: result,
            rematchRoundCode: rematchRoundCode
        )
    }

    private func repoRootURL() -> URL {
        // .../ios/Bain Luck/BainLuckTests/MessagesShowdown15351Tests.swift -> repo root
        URL(fileURLWithPath: #filePath)
            .deletingLastPathComponent()
            .deletingLastPathComponent()
            .deletingLastPathComponent()
            .deletingLastPathComponent()
    }

    // MARK: - 1. Remote Kill Switch

    func testKillSwitchDefaultsEnabledPersistsFalseAndPreservesLastAnswerOnFailures() async {
        let (defaults, suite) = makeIsolatedDefaults()
        defer { defaults.removePersistentDomain(forName: suite) }

        enum SwitchMode: Sendable {
            case okTrue, okFalse, status503, badJSON, offline
        }
        final class ModeBox: @unchecked Sendable {
            var mode: SwitchMode = .okFalse
            var seenURLs: [URL] = []
        }
        let box = ModeBox()

        let killSwitch = MessagesShowdownKillSwitch15351(
            defaults: defaults,
            key: "test.killSwitch",
            fetcher: { request in
                if let url = request.url {
                    box.seenURLs.append(url)
                }
                let url = request.url ?? MessagesShowdownKillSwitch15351.remoteURL
                switch box.mode {
                case .okTrue:
                    let resp = HTTPURLResponse(url: url, statusCode: 200, httpVersion: nil, headerFields: nil)!
                    return (Data(#"{"enabled":true}"#.utf8), resp)
                case .okFalse:
                    let resp = HTTPURLResponse(url: url, statusCode: 200, httpVersion: nil, headerFields: nil)!
                    return (Data(#"{"enabled":false}"#.utf8), resp)
                case .status503:
                    let resp = HTTPURLResponse(url: url, statusCode: 503, httpVersion: nil, headerFields: nil)!
                    return (Data(#"{"enabled":true}"#.utf8), resp)
                case .badJSON:
                    let resp = HTTPURLResponse(url: url, statusCode: 200, httpVersion: nil, headerFields: nil)!
                    return (Data("not-json".utf8), resp)
                case .offline:
                    throw URLError(.notConnectedToInternet)
                }
            }
        )

        // Never saved yet -> defaults ON
        XCTAssertTrue(killSwitch.cachedEnabled())

        // Remote says OFF -> returns false and persists false
        box.mode = .okFalse
        let afterOff = await killSwitch.refresh()
        XCTAssertFalse(afterOff)
        XCTAssertFalse(killSwitch.cachedEnabled())
        XCTAssertEqual(box.seenURLs.last, MessagesShowdownKillSwitch15351.remoteURL)

        // 503, invalid JSON, and offline errors preserve the last saved OFF answer
        for failure in [SwitchMode.status503, .badJSON, .offline] {
            box.mode = failure
            let preserved = await killSwitch.refresh()
            XCTAssertFalse(preserved)
            XCTAssertFalse(killSwitch.cachedEnabled())
        }

        // Flip back ON -> returns true and preserves true on later 503
        box.mode = .okTrue
        let afterOn = await killSwitch.refresh()
        XCTAssertTrue(afterOn)
        box.mode = .status503
        let preservedOn = await killSwitch.refresh()
        XCTAssertTrue(preservedOn)
    }

    // MARK: - 2. Bubble & Composer Links + Zero-Spoiler Payload

    func testBubbleBuilderCarriesItemIDShowdownPathOnlyCodeAndSessionRules() {
        let existingSession = MSSession()

        // 2a. Invite phase (1 seat submitted): item_id=showdown, utm_campaign=showdown_invite, new MSSession
        let invite = MessagesShowdownBubbleBuilder15351.prepareMessage(
            roundCode: "maraDevon1",
            sharePath: "/guess/showdown/r/maraDevon1",
            senderName: "Mara",
            seatCount: 1,
            existingSession: existingSession,
            isRematch: false
        )
        let invitePrepared = try! XCTUnwrap(invite)
        XCTAssertEqual(invitePrepared.phase, .invite)
        XCTAssertTrue(invitePrepared.message.session !== existingSession)

        let inviteURL = try! XCTUnwrap(invitePrepared.message.url)
        XCTAssertEqual(inviteURL, invitePrepared.composerURL)
        let inviteComps = URLComponents(url: inviteURL, resolvingAgainstBaseURL: false)
        XCTAssertEqual(inviteComps?.path, "/guess/showdown/r/maraDevon1")
        let inviteQuery = Dictionary(uniqueKeysWithValues: (inviteComps?.queryItems ?? []).map { ($0.name, $0.value ?? "") })
        XCTAssertEqual(inviteQuery["utm_source"], "messages")
        XCTAssertEqual(inviteQuery["utm_medium"], "imessage_ext")
        XCTAssertEqual(inviteQuery["utm_campaign"], "showdown_invite")
        XCTAssertEqual(inviteQuery["content_type"], "game")
        XCTAssertEqual(inviteQuery["item_id"], "showdown")
        XCTAssertNil(inviteQuery["round_code"])
        XCTAssertEqual(ShowdownLinkURL15350.roundCode(from: inviteURL), "maraDevon1")

        let layout = invitePrepared.message.layout as? MSMessageTemplateLayout
        XCTAssertEqual(layout?.subcaption, "Oddly Fun Showdown")
        XCTAssertTrue(layout?.caption?.contains("Mara") == true)
        XCTAssertTrue(layout?.caption?.contains("10 cards") == true)
        XCTAssertFalse(layout?.caption?.contains("%") == true, "no guesses or scores in bubble caption")
        XCTAssertFalse(invitePrepared.message.summaryText?.contains("%") == true)

        // 2b. Reply phase (2 seats submitted): utm_campaign=showdown_reply, reuses existing MSSession
        let replyPrepared = try! XCTUnwrap(
            MessagesShowdownBubbleBuilder15351.prepareMessage(
                roundCode: "maraDevon1",
                sharePath: "/guess/showdown/r/maraDevon1",
                senderName: "Devon",
                seatCount: 2,
                existingSession: existingSession,
                isRematch: false
            )
        )
        XCTAssertEqual(replyPrepared.phase, .reply)
        XCTAssertTrue(replyPrepared.message.session === existingSession)
        let replyComps = URLComponents(url: try! XCTUnwrap(replyPrepared.message.url), resolvingAgainstBaseURL: false)
        let replyQuery = Dictionary(uniqueKeysWithValues: (replyComps?.queryItems ?? []).map { ($0.name, $0.value ?? "") })
        XCTAssertEqual(replyQuery["utm_campaign"], "showdown_reply")
        XCTAssertEqual(replyQuery["item_id"], "showdown")
        XCTAssertEqual(replyQuery["content_type"], "game")

        // 2c. Rematch opens a fresh MSSession even if an existingSession is supplied
        let rematchPrepared = try! XCTUnwrap(
            MessagesShowdownBubbleBuilder15351.prepareMessage(
                roundCode: "rematch99",
                sharePath: "/guess/showdown/r/rematch99",
                senderName: "Devon",
                seatCount: 1,
                existingSession: existingSession,
                isRematch: true
            )
        )
        XCTAssertEqual(rematchPrepared.phase, .invite)
        XCTAssertTrue(rematchPrepared.message.session !== existingSession)

        // 2d. Invalid round code fails closed
        XCTAssertNil(
            MessagesShowdownBubbleBuilder15351.prepareMessage(
                roundCode: "../bad/code",
                sharePath: nil,
                senderName: "Mara",
                seatCount: 1
            )
        )
    }

    // MARK: - 3. Messages API Client

    func testMessagesAPIClientHitsSharedShowdownEndpointsAndMapsHTTPErrors() async throws {
        let config = URLSessionConfiguration.ephemeral
        config.protocolClasses = [MockURLProtocol15351.self]
        let session = URLSession(configuration: config)
        let client = ShowdownMessagesAPIClient15351(baseURL: "https://api.bainluck.com", session: session)
        defer { MockURLProtocol15351.handler = nil }

        // 3a. 429 rate-limit includes Retry-After
        MockURLProtocol15351.handler = { req in
            XCTAssertEqual(req.url?.path, "/api/guess/showdown/rounds")
            XCTAssertEqual(req.value(forHTTPHeaderField: "X-Showdown-Create-Key"), "ck-rate")
            let resp = HTTPURLResponse(
                url: req.url!,
                statusCode: 429,
                httpVersion: nil,
                headerFields: ["Retry-After": "45"]
            )!
            return (resp, Data(#"{"detail":"Too many requests"}"#.utf8))
        }
        do {
            _ = try await client.createShowdownLinkRound15350(createKey: "ck-rate")
            XCTFail("Expected rateLimited error")
        } catch let error as ShowdownLinkError15350 {
            XCTAssertEqual(error, .rateLimited("Too many requests", retryAfterSeconds: 45))
        }

        // 3b. fetch sends X-Showdown-Seat-Token and decodes state
        let state = Self.makeState(roundCode: "maraDevon1", seatCount: 2, viewerSeat: 2)
        let encodedState = try JSONEncoder().encode(state)
        MockURLProtocol15351.handler = { req in
            XCTAssertEqual(req.url?.path, "/api/guess/showdown/rounds/maraDevon1")
            XCTAssertEqual(req.httpMethod, "GET")
            XCTAssertEqual(req.value(forHTTPHeaderField: "X-Showdown-Seat-Token"), "tok-devon")
            let resp = HTTPURLResponse(url: req.url!, statusCode: 200, httpVersion: nil, headerFields: nil)!
            return (resp, encodedState)
        }
        let fetched = try await client.fetchShowdownLinkRound15350(roundCode: "maraDevon1", seatToken: "tok-devon")
        XCTAssertEqual(fetched.roundCode, "maraDevon1")
        XCTAssertEqual(fetched.result?.winnerSeatNumbers, [2])
    }

    // MARK: - 4. Coordinator Lifecycle & Shared Store

    func testCoordinatorRefusesCreateWhenKilledAndRunsFullInviteToComposeToRematchFlowWhenEnabled() async {
        let (defaults, suite) = makeIsolatedDefaults()
        defer { defaults.removePersistentDomain(forName: suite) }
        let store = ShowdownLinkStore15350(defaults: defaults)
        let service = MockService15351()

        // Pre-seed kill switch OFF
        let killSwitchDefaults = defaults
        killSwitchDefaults.set(false, forKey: "test.coord.switch")
        let killSwitch = MessagesShowdownKillSwitch15351(
            defaults: killSwitchDefaults,
            key: "test.coord.switch",
            fetcher: { req in
                let resp = HTTPURLResponse(url: req.url ?? MessagesShowdownKillSwitch15351.remoteURL, statusCode: 200, httpVersion: nil, headerFields: nil)!
                return (Data(#"{"enabled":false}"#.utf8), resp)
            }
        )

        let coordPaused = MessagesShowdownCoordinator15351(
            service: service,
            store: store,
            killSwitch: killSwitch,
            defaults: defaults
        )
        XCTAssertFalse(coordPaused.isExtensionEnabled)
        await coordPaused.startNewRound(requestExpand: false)
        XCTAssertTrue(service.createCalls.isEmpty, "Paused kill switch must prevent creating rounds")

        // Flip kill switch ON
        killSwitchDefaults.set(true, forKey: "test.coord.switch")
        let coord = MessagesShowdownCoordinator15351(
            service: service,
            store: store,
            killSwitch: killSwitch,
            defaults: defaults
        )
        var requestedStyles: [MSMessagesAppPresentationStyle] = []
        var insertedBubbles: [MessagesShowdownBubbleBuilder15351.PreparedInsert] = []
        coord.onRequestPresentationStyle = { requestedStyles.append($0) }
        coord.onInsertToConversation = { prepared, _, _ in
            insertedBubbles.append(prepared)
            return MessagesShowdownCoordinator15351.InsertResult(bubbleInserted: true, linkInserted: true)
        }

        let created = ShowdownLinkRoundCreateResponse15350(
            roundCode: "maraDevon1",
            sharePath: "/guess/showdown/r/maraDevon1",
            cards: Self.makePublicCards(withAnswers: false),
            createdAt: "2026-12-12T14:00:00Z",
            expiresAt: "2026-12-19T14:00:00Z"
        )
        service.createResult = .success(created)

        await coord.startNewRound(requestExpand: true)
        let vm = try! XCTUnwrap(coord.activeRoundViewModel)
        XCTAssertEqual(requestedStyles, [.expanded])
        XCTAssertEqual(vm.roundCode, "maraDevon1")
        XCTAssertFalse((store.round(code: "maraDevon1")?.seatToken ?? "").isEmpty)

        vm.typedNickname = "Mara"
        for idx in 0..<(ShowdownRules14919.cardsPerRound - 1) {
            vm.setCurrentGuess(35 + idx)
            await vm.advanceOrSubmit()
        }
        service.submitResults = [.success(Self.makeState(roundCode: "maraDevon1", seatCount: 1, viewerSeat: 1))]
        vm.setCurrentGuess(66)
        await vm.advanceOrSubmit()

        guard case .result(let waitingState) = vm.phase else {
            return XCTFail("Expected maker waiting result phase")
        }

        let inserted = await coord.insertPreparedMessage(for: waitingState)
        XCTAssertTrue(inserted)
        XCTAssertEqual(insertedBubbles.count, 1)
        XCTAssertEqual(insertedBubbles[0].phase, .invite)
        XCTAssertEqual(requestedStyles.last, .compact)

        let queued = MessagesShowdownTelemetryBridge15351.load(from: defaults)
        XCTAssertEqual(
            queued.map(\.name),
            [
                MessagesShowdownTelemetryBridge15351.EventName.started.rawValue,
                MessagesShowdownTelemetryBridge15351.EventName.completed.rawValue,
                MessagesShowdownTelemetryBridge15351.EventName.composerInserted.rawValue,
                MessagesShowdownTelemetryBridge15351.EventName.share.rawValue,
            ]
        )

        // Rematch clears incoming message session flag so bubble opens a new thread
        service.rematchResult = .success(
            ShowdownLinkRematchResponse15350(
                roundCode: "rematch22",
                sharePath: "/guess/showdown/r/rematch22",
                parentRoundCode: "maraDevon1",
                createdAt: "2026-12-12T15:00:00Z",
                expiresAt: "2026-12-19T15:00:00Z"
            )
        )
        service.fetchResults = [.success(Self.makeState(roundCode: "rematch22", seatCount: 1, viewerSeat: nil))]
        await coord.prepareRematchFromResult(vm: vm, parentCode: "maraDevon1")
        XCTAssertTrue(coord.isRematchSession)
        XCTAssertEqual(vm.roundCode, "rematch22")
    }

    // MARK: - 5. Telemetry Bridge & Privacy Consent Boundary

    func testTelemetryBridgeFlushesCleanlyThroughAnalyticsPrivacyOnlyWhenConsented() {
        let (defaults, suite) = makeIsolatedDefaults()
        defer { defaults.removePersistentDomain(forName: suite) }

        var emitted: [(String, [String: Any])] = []
        AnalyticsService.eventEmitterForTests = { name, params in
            emitted.append((name, params ?? [:]))
        }
        TelemetryConsent.shared.resetForTests(sink: SpySink15351())
        defer {
            AnalyticsService.eventEmitterForTests = nil
            TelemetryConsent.shared.resetForTests(sink: FirebaseTelemetrySink())
        }

        // Unanswered ("nil") holds bounded pre-consent activity until choice or 30d expiry
        MessagesShowdownTelemetryBridge15351.record(.started, phase: .invite, defaults: defaults)
        MessagesShowdownTelemetryBridge15351.record(.share, phase: .reply, defaults: defaults)
        AnalyticsService.flushMessagesShowdownEventsIfConsented(defaults: defaults)
        XCTAssertTrue(emitted.isEmpty)
        XCTAssertEqual(MessagesShowdownTelemetryBridge15351.load(from: defaults).count, 2)

        // Declining ("none") clears the queue and drops any activity recorded while declined (never replayed on later grant)
        TelemetryConsent.shared.set(.none)
        AnalyticsService.flushMessagesShowdownEventsIfConsented(defaults: defaults)
        MessagesShowdownTelemetryBridge15351.record(.completed, phase: .invite, defaults: defaults)
        XCTAssertTrue(MessagesShowdownTelemetryBridge15351.load(from: defaults).isEmpty)

        // Later grant ("analytics") flushes nothing from the cleared declined period
        TelemetryConsent.shared.set(.analytics)
        AnalyticsService.flushMessagesShowdownEventsIfConsented(defaults: defaults)
        XCTAssertTrue(emitted.isEmpty)

        // Recording after grant flushes cleanly through AnalyticsPrivacy
        MessagesShowdownTelemetryBridge15351.syncConsentLevelRaw(ConsentLevel.analytics.rawValue, defaults: defaults)
        MessagesShowdownTelemetryBridge15351.record(.started, phase: .invite, defaults: defaults)
        MessagesShowdownTelemetryBridge15351.record(.share, phase: .reply, defaults: defaults)
        AnalyticsService.flushMessagesShowdownEventsIfConsented(defaults: defaults)
        XCTAssertTrue(MessagesShowdownTelemetryBridge15351.load(from: defaults).isEmpty)
        XCTAssertEqual(emitted.count, 2)
        XCTAssertEqual(emitted[0].0, "messages_showdown_started")
        XCTAssertEqual(emitted[0].1["item_id"] as? String, "showdown")
        XCTAssertEqual(emitted[0].1["content_type"] as? String, "game")
        XCTAssertEqual(emitted[0].1["surface"] as? String, "messages")
        XCTAssertNil(emitted[0].1["round_code"])

        XCTAssertEqual(emitted[1].0, "share")
        XCTAssertEqual(emitted[1].1["item_id"] as? String, "showdown")
        XCTAssertEqual(emitted[1].1["source_section"] as? String, "showdown_reply")
    }

    // MARK: - 6. Kill Switch Config & iMessage App Icon Assets

    func testRepoConfigAndMessagesIconAssetsMatchRequirements() throws {
        let root = repoRootURL()

        // 6a. frontend/public/messages-showdown.json exists and decodes as {"enabled": true}
        let configURL = root.appendingPathComponent("frontend/public/messages-showdown.json")
        let configData = try Data(contentsOf: configURL)
        let decoded = try JSONDecoder().decode(MessagesShowdownKillSwitch15351.Payload.self, from: configData)
        XCTAssertTrue(decoded.enabled)

        // 6b. All 12 required stickersiconset slots exist and have exact pixel dimensions
        let iconSetURL = root.appendingPathComponent(
            "ios/Bain Luck/BainLuckMessages/Assets.xcassets/iMessage App Icon.stickersiconset"
        )
        let contentsData = try Data(contentsOf: iconSetURL.appendingPathComponent("Contents.json"))
        let json = try XCTUnwrap(JSONSerialization.jsonObject(with: contentsData) as? [String: Any])
        let images = try XCTUnwrap(json["images"] as? [[String: Any]])
        XCTAssertEqual(images.count, 12)

        for entry in images {
            let filename = try XCTUnwrap(entry["filename"] as? String)
            let sizeStr = try XCTUnwrap(entry["size"] as? String)
            let scaleStr = try XCTUnwrap(entry["scale"] as? String)
            let parts = sizeStr.split(separator: "x").compactMap { Int($0) }
            let scale = try XCTUnwrap(Int(scaleStr.replacingOccurrences(of: "x", with: "")))
            XCTAssertEqual(parts.count, 2)
            let expectedW = parts[0] * scale
            let expectedH = parts[1] * scale

            let fileURL = iconSetURL.appendingPathComponent(filename)
            let source = try XCTUnwrap(CGImageSourceCreateWithURL(fileURL as CFURL, nil))
            let props = try XCTUnwrap(CGImageSourceCopyPropertiesAtIndex(source, 0, nil) as? [CFString: Any])
            XCTAssertEqual(props[kCGImagePropertyPixelWidth] as? Int, expectedW, filename)
            XCTAssertEqual(props[kCGImagePropertyPixelHeight] as? Int, expectedH, filename)
        }
    }

    // MARK: - 7. 390pt Simulator Pictures (Made-Up Names)

    private func renderExportDir() -> URL? {
        let raw = ProcessInfo.processInfo.environment["EXPORT_15351_DIR"]
            ?? ProcessInfo.processInfo.environment["TEST_RUNNER_EXPORT_15351_DIR"]
        guard let raw, !raw.isEmpty else { return nil }
        let url = URL(fileURLWithPath: raw, isDirectory: true)
        try? FileManager.default.createDirectory(at: url, withIntermediateDirectories: true)
        return url
    }

    private func renderExtensionView(
        _ coordinator: MessagesShowdownCoordinator15351,
        fileName: String,
        height: CGFloat = 844
    ) throws -> (image: UIImage, ocr: String) {
        DailyGameAXTreeCall227.ensureAutomationEnabled()
        let bounds = CGRect(x: 0, y: 0, width: 390, height: height)
        let view = MessagesShowdownView15351(coordinator: coordinator)
            .frame(width: 390, height: height, alignment: .top)
            .background(DS.surface)
            .environment(\.colorScheme, .light)
            .environment(\.horizontalSizeClass, .compact)

        let host = hostForMeasurement(view, at: .large)
        host.safeAreaRegions = []
        host.overrideUserInterfaceStyle = .light
        host.traitOverrides.horizontalSizeClass = .compact

        let scene = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first
        let window = scene.map { UIWindow(windowScene: $0) } ?? UIWindow(frame: bounds)
        window.frame = bounds
        window.overrideUserInterfaceStyle = .light
        window.rootViewController = host
        window.isHidden = false
        window.makeKeyAndVisible()
        defer {
            window.isHidden = true
            window.rootViewController = nil
        }

        host.view.setNeedsLayout()
        host.view.layoutIfNeeded()
        RunLoop.main.run(until: Date().addingTimeInterval(0.10))

        let renderer = UIGraphicsImageRenderer(size: bounds.size)
        let image = renderer.image { _ in
            host.view.drawHierarchy(in: bounds, afterScreenUpdates: true)
        }

        if let dir = renderExportDir(), let png = image.pngData() {
            try? png.write(to: dir.appendingPathComponent(fileName))
        }

        guard let cgImage = image.cgImage else { return (image, "") }
        let request = VNRecognizeTextRequest()
        request.recognitionLevel = .accurate
        request.usesLanguageCorrection = false
        let handler = VNImageRequestHandler(cgImage: cgImage, options: [:])
        try handler.perform([request])
        let ocr = (request.results ?? [])
            .compactMap { $0.topCandidates(1).first?.string }
            .joined(separator: "\n")
        return (image, ocr)
    }

    func testMessagesShowdown390ptPicturesRenderCleanlyAcrossAllStates() throws {
        let (defaults, suite) = makeIsolatedDefaults()
        defer { defaults.removePersistentDomain(forName: suite) }
        let store = ShowdownLinkStore15350(defaults: defaults)
        store.save(
            ShowdownLinkSavedRound15350(
                roundCode: "maraDevon1",
                sharePath: "/guess/showdown/r/maraDevon1",
                createKey: "ck-pic",
                seatToken: "tok-mara-pic",
                hasSubmitted: true,
                nickname: "Mara",
                cards: Self.makePublicCards(withAnswers: true),
                draftGuesses: Array(repeating: 50, count: 10),
                draftIndex: 9,
                createdAt: "2026-12-12T14:00:00Z",
                expiresAt: "2026-12-19T14:00:00Z",
                lastKnownSeatCount: 1,
                lastKnownSeatNames: ["Mara"]
            )
        )

        // 7a. Launcher
        defaults.set(true, forKey: "pic.switch")
        let killSwitchOn = MessagesShowdownKillSwitch15351(
            defaults: defaults,
            key: "pic.switch",
            fetcher: { req in
                let resp = HTTPURLResponse(url: req.url ?? MessagesShowdownKillSwitch15351.remoteURL, statusCode: 200, httpVersion: nil, headerFields: nil)!
                return (Data(#"{"enabled":true}"#.utf8), resp)
            }
        )
        let launcherCoord = MessagesShowdownCoordinator15351(
            service: MockService15351(),
            store: store,
            killSwitch: killSwitchOn,
            defaults: defaults
        )
        let launcherShot = try renderExtensionView(launcherCoord, fileName: "15351-launcher-390.png")
        XCTAssertTrue(launcherShot.ocr.contains("Oddly Fun Showdown"), launcherShot.ocr)
        XCTAssertTrue(launcherShot.ocr.contains("Play 10 cards"), launcherShot.ocr)
        XCTAssertTrue(launcherShot.ocr.contains("Mara"), launcherShot.ocr)

        // 7b. Playing Card 1
        let playService = MockService15351()
        playService.createResult = .success(
            ShowdownLinkRoundCreateResponse15350(
                roundCode: "playCard1",
                sharePath: "/guess/showdown/r/playCard1",
                cards: Self.makePublicCards(withAnswers: false),
                createdAt: "2026-12-12T14:00:00Z",
                expiresAt: "2026-12-19T14:00:00Z"
            )
        )
        let playCoord = MessagesShowdownCoordinator15351(
            service: playService,
            store: store,
            killSwitch: killSwitchOn,
            defaults: defaults
        )
        let playExp = expectation(description: "start round")
        Task { @MainActor in
            await playCoord.startNewRound(requestExpand: false)
            playCoord.activeRoundViewModel?.typedNickname = "Mara"
            playExp.fulfill()
        }
        wait(for: [playExp], timeout: 3.0)
        let playShot = try renderExtensionView(playCoord, fileName: "15351-playing-card1-390.png")
        XCTAssertTrue(playShot.ocr.contains("All rounds"), playShot.ocr)
        XCTAssertTrue(playShot.ocr.contains("Card 1 of 10"), playShot.ocr)
        XCTAssertTrue(playShot.ocr.contains("Harbor Gulls"), playShot.ocr)

        // 7c. Waiting / Send bubble (Maker "Mara")
        let waitService = MockService15351()
        waitService.fetchResults = [.success(Self.makeState(roundCode: "maraDevon1", seatCount: 1, viewerSeat: 1))]
        let waitCoord = MessagesShowdownCoordinator15351(
            service: waitService,
            store: store,
            killSwitch: killSwitchOn,
            defaults: defaults
        )
        waitCoord.openRound(roundCode: "maraDevon1", requestExpand: false)
        let waitExp = expectation(description: "wait loaded")
        Task { @MainActor in
            try? await Task.sleep(nanoseconds: 100_000_000)
            waitExp.fulfill()
        }
        wait(for: [waitExp], timeout: 3.0)
        let waitShot = try renderExtensionView(waitCoord, fileName: "15351-send-waiting-390.png")
        XCTAssertTrue(waitShot.ocr.contains("All rounds"), waitShot.ocr)
        XCTAssertTrue(waitShot.ocr.contains("Send in Messages"), waitShot.ocr)

        // 7d. 2-player Result (Friend "Devon")
        let friendDefaults = makeIsolatedDefaults()
        defer { friendDefaults.0.removePersistentDomain(forName: friendDefaults.1) }
        let friendStore = ShowdownLinkStore15350(defaults: friendDefaults.0)
        friendStore.save(
            ShowdownLinkSavedRound15350(
                roundCode: "maraDevon1",
                sharePath: "/guess/showdown/r/maraDevon1",
                createKey: "ck-devon",
                seatToken: "tok-devon-pic",
                hasSubmitted: true,
                nickname: "Devon",
                cards: Self.makePublicCards(withAnswers: true),
                draftGuesses: Array(repeating: 50, count: 10),
                draftIndex: 9,
                createdAt: "2026-12-12T14:00:00Z",
                expiresAt: "2026-12-19T14:00:00Z",
                lastKnownSeatCount: 2,
                lastKnownSeatNames: ["Mara", "Devon"]
            )
        )
        let resultService = MockService15351()
        resultService.fetchResults = [.success(Self.makeState(roundCode: "maraDevon1", seatCount: 2, viewerSeat: 2))]
        let resultCoord = MessagesShowdownCoordinator15351(
            service: resultService,
            store: friendStore,
            killSwitch: killSwitchOn,
            defaults: friendDefaults.0
        )
        resultCoord.openRound(roundCode: "maraDevon1", requestExpand: false)
        let resultExp = expectation(description: "result loaded")
        Task { @MainActor in
            try? await Task.sleep(nanoseconds: 100_000_000)
            resultExp.fulfill()
        }
        wait(for: [resultExp], timeout: 3.0)
        let resultShot = try renderExtensionView(resultCoord, fileName: "15351-result-friend-390.png")
        XCTAssertTrue(resultShot.ocr.contains("Devon wins with 8 of 10 cards"), resultShot.ocr)
        XCTAssertTrue(resultShot.ocr.contains("Send reply in Messages"), resultShot.ocr)
        XCTAssertTrue(resultShot.ocr.contains("Rematch"), resultShot.ocr)

        // 7e. Kill switch OFF
        defaults.set(false, forKey: "pic.switch")
        let killSwitchOff = MessagesShowdownKillSwitch15351(
            defaults: defaults,
            key: "pic.switch",
            fetcher: { req in
                let resp = HTTPURLResponse(url: req.url ?? MessagesShowdownKillSwitch15351.remoteURL, statusCode: 200, httpVersion: nil, headerFields: nil)!
                return (Data(#"{"enabled":false}"#.utf8), resp)
            }
        )
        let pausedCoord = MessagesShowdownCoordinator15351(
            service: MockService15351(),
            store: store,
            killSwitch: killSwitchOff,
            defaults: defaults
        )
        let pausedShot = try renderExtensionView(pausedCoord, fileName: "15351-paused-off-390.png")
        XCTAssertTrue(pausedShot.ocr.contains("paused in Messages"), pausedShot.ocr)
    }

    // MARK: - 8. Checker Reliability Regression Guards

    func testDelayedSecondLoadSuccessAndDelayedFailureAfterCardOneDoNotInterruptPlay() async throws {
        // 1. Delayed stale success must not replace the original model's active play state, index, or guess.
        do {
            let (defaults, suite) = makeIsolatedDefaults()
            defer { defaults.removePersistentDomain(forName: suite) }

            let service = MockService15351()
            var staleCont: CheckedContinuation<ShowdownLinkRoundState15350, Error>?
            service.onFetchRound = { code, _ in
                if code == "staleA11" {
                    return try await withCheckedThrowingContinuation { cont in
                        staleCont = cont
                    }
                }
                return Self.makeState(roundCode: code, seatCount: 1, viewerSeat: nil)
            }
            let vm = ShowdownLinkRoundViewModel15350(
                roundCode: "staleA11",
                service: service,
                store: ShowdownLinkStore15350(defaults: defaults)
            )
            let staleLoad = Task { await vm.loadRound(roundCode: "staleA11") }
            for _ in 0..<20 where staleCont == nil {
                await Task.yield()
                try? await Task.sleep(nanoseconds: 5_000_000)
            }
            XCTAssertNotNil(staleCont)

            await vm.loadRound(roundCode: "activeB2")
            vm.beginInvitePlay()
            vm.setCurrentGuess(72)
            await vm.advanceOrSubmit()
            XCTAssertEqual(vm.roundCode, "activeB2")
            XCTAssertEqual(vm.phase, .playing)
            XCTAssertEqual(vm.currentIndex, 1)
            XCTAssertEqual(vm.guesses[0], 72)

            staleCont?.resume(returning: Self.makeState(roundCode: "staleA11", seatCount: 1, viewerSeat: nil))
            await staleLoad.value

            XCTAssertEqual(vm.roundCode, "activeB2")
            XCTAssertEqual(vm.phase, .playing)
            XCTAssertEqual(vm.currentIndex, 1)
            XCTAssertEqual(vm.guesses[0], 72)
        }

        // 2. Delayed stale failure must not replace the original model's active play state, index, or guess.
        do {
            let (defaults, suite) = makeIsolatedDefaults()
            defer { defaults.removePersistentDomain(forName: suite) }

            let service = MockService15351()
            var staleCont: CheckedContinuation<ShowdownLinkRoundState15350, Error>?
            service.onFetchRound = { code, _ in
                if code == "staleA22" {
                    return try await withCheckedThrowingContinuation { cont in
                        staleCont = cont
                    }
                }
                return Self.makeState(roundCode: code, seatCount: 1, viewerSeat: nil)
            }
            let vm = ShowdownLinkRoundViewModel15350(
                roundCode: "staleA22",
                service: service,
                store: ShowdownLinkStore15350(defaults: defaults)
            )
            let staleLoad = Task { await vm.loadRound(roundCode: "staleA22") }
            for _ in 0..<20 where staleCont == nil {
                await Task.yield()
                try? await Task.sleep(nanoseconds: 5_000_000)
            }
            XCTAssertNotNil(staleCont)

            await vm.loadRound(roundCode: "activeC3")
            vm.beginInvitePlay()
            vm.setCurrentGuess(61)
            await vm.advanceOrSubmit()
            XCTAssertEqual(vm.roundCode, "activeC3")
            XCTAssertEqual(vm.phase, .playing)
            XCTAssertEqual(vm.currentIndex, 1)
            XCTAssertEqual(vm.guesses[0], 61)

            staleCont?.resume(throwing: ShowdownLinkError15350.unavailable(nil))
            await staleLoad.value

            XCTAssertEqual(vm.roundCode, "activeC3")
            XCTAssertEqual(vm.phase, .playing)
            XCTAssertEqual(vm.currentIndex, 1)
            XCTAssertEqual(vm.guesses[0], 61)
        }

        // 3. Concurrent loadIfNeeded calls for the same round coalesce into a single fetch.
        let (dedupDefaults, dedupSuite) = makeIsolatedDefaults()
        defer { dedupDefaults.removePersistentDomain(forName: dedupSuite) }
        let dedupService = MockService15351()
        var firstFetchCont: CheckedContinuation<ShowdownLinkRoundState15350, Error>?
        dedupService.onFetchRound = { _, _ in
            try await withCheckedThrowingContinuation { cont in
                firstFetchCont = cont
            }
        }
        let dedupVM = ShowdownLinkRoundViewModel15350(
            roundCode: "dedup123",
            service: dedupService,
            store: ShowdownLinkStore15350(defaults: dedupDefaults)
        )
        let loadA = Task { await dedupVM.loadIfNeeded() }
        for _ in 0..<20 where firstFetchCont == nil {
            await Task.yield()
            try? await Task.sleep(nanoseconds: 5_000_000)
        }
        let loadB = Task { await dedupVM.loadIfNeeded() }
        await Task.yield()
        XCTAssertEqual(dedupService.fetchCalls.count, 1, "Concurrent loadIfNeeded must not issue a second fetch for the same round")
        firstFetchCont?.resume(returning: Self.makeState(roundCode: "dedup123", seatCount: 1, viewerSeat: nil))
        await loadA.value
        await loadB.value
        dedupVM.beginInvitePlay()
        guard case .playing = dedupVM.phase else {
            return XCTFail("Expected playing state after deduped load")
        }
    }

    func testOpeningInviteWhileDealInFlightIgnoresSupersededDealResponse() async throws {
        let (defaults, suite) = makeIsolatedDefaults()
        defer { defaults.removePersistentDomain(forName: suite) }

        defaults.set(true, forKey: "test.middeal.switch")
        let killSwitch = MessagesShowdownKillSwitch15351(
            defaults: defaults,
            key: "test.middeal.switch",
            fetcher: { req in
                let resp = HTTPURLResponse(url: req.url ?? MessagesShowdownKillSwitch15351.remoteURL, statusCode: 200, httpVersion: nil, headerFields: nil)!
                return (Data(#"{"enabled":true}"#.utf8), resp)
            }
        )
        let service = MockService15351()
        var createCont: CheckedContinuation<ShowdownLinkRoundCreateResponse15350, Error>?
        service.onCreateRound = { _ in
            try await withCheckedThrowingContinuation { cont in
                createCont = cont
            }
        }
        service.fetchResults = [.success(Self.makeState(roundCode: "devonInv1", seatCount: 1, viewerSeat: nil))]

        let coord = MessagesShowdownCoordinator15351(
            service: service,
            store: ShowdownLinkStore15350(defaults: defaults),
            killSwitch: killSwitch,
            defaults: defaults
        )

        let startDealTask = Task { await coord.startNewRound(requestExpand: false) }
        for _ in 0..<20 where createCont == nil {
            await Task.yield()
            try? await Task.sleep(nanoseconds: 5_000_000)
        }

        let devonMsg = MSMessage(session: MSSession())
        devonMsg.url = URL(string: "https://bainluck.com/guess/showdown/r/devonInv1")
        coord.handleSelectMessage(devonMsg)
        XCTAssertEqual(coord.activeRoundViewModel?.roundCode, "devonInv1")

        // Superseded deal finishes now; must NOT replace Devon's invite.
        createCont?.resume(
            returning: ShowdownLinkRoundCreateResponse15350(
                roundCode: "lateDeal9",
                sharePath: "/guess/showdown/r/lateDeal9",
                cards: Self.makePublicCards(withAnswers: false),
                createdAt: "2026-12-12T14:00:00Z",
                expiresAt: "2026-12-19T14:00:00Z"
            )
        )
        await startDealTask.value
        XCTAssertEqual(coord.activeRoundViewModel?.roundCode, "devonInv1")
        XCTAssertTrue(MessagesShowdownTelemetryBridge15351.load(from: defaults).isEmpty)
    }

    func testFailedAndPartialInsertsOfferRetryWithoutDuplicatingOrRecordingFailedShare() async {
        let (defaults, suite) = makeIsolatedDefaults()
        defer { defaults.removePersistentDomain(forName: suite) }

        defaults.set(true, forKey: "test.insert.switch")
        let killSwitch = MessagesShowdownKillSwitch15351(
            defaults: defaults,
            key: "test.insert.switch",
            fetcher: { req in
                let resp = HTTPURLResponse(url: req.url ?? MessagesShowdownKillSwitch15351.remoteURL, statusCode: 200, httpVersion: nil, headerFields: nil)!
                return (Data(#"{"enabled":true}"#.utf8), resp)
            }
        )
        let coord = MessagesShowdownCoordinator15351(
            service: MockService15351(),
            store: ShowdownLinkStore15350(defaults: defaults),
            killSwitch: killSwitch,
            defaults: defaults
        )
        var styles: [MSMessagesAppPresentationStyle] = []
        var insertAttempts: [(bubble: Bool, link: Bool)] = []
        var nextResults: [MessagesShowdownCoordinator15351.InsertResult] = [
            .init(bubbleInserted: false, linkInserted: false),
            .init(bubbleInserted: true, linkInserted: false),
            .init(bubbleInserted: false, linkInserted: true),
        ]
        coord.onRequestPresentationStyle = { styles.append($0) }
        coord.onInsertToConversation = { _, needBubble, needLink in
            insertAttempts.append((needBubble, needLink))
            return nextResults.removeFirst()
        }

        let state = Self.makeState(roundCode: "insertRetry1", seatCount: 1, viewerSeat: 1)

        // 1. Both fail -> no compact, no telemetry, retry offered
        let firstOK = await coord.insertPreparedMessage(for: state)
        XCTAssertFalse(firstOK)
        XCTAssertTrue(coord.needsInsertRetry)
        XCTAssertTrue(styles.isEmpty)
        XCTAssertTrue(MessagesShowdownTelemetryBridge15351.load(from: defaults).isEmpty)

        // 2. Bubble succeeds (without duplicate link text) -> completes immediately, compacts, counts share once
        let secondOK = await coord.insertPreparedMessage(for: state)
        XCTAssertTrue(secondOK)
        XCTAssertFalse(coord.needsInsertRetry)
        XCTAssertEqual(insertAttempts[1].bubble, true)
        XCTAssertEqual(insertAttempts[1].link, true)
        XCTAssertEqual(styles, [.compact])
        XCTAssertEqual(MessagesShowdownTelemetryBridge15351.load(from: defaults).count, 2)

        // 3. On a different round, fallback link succeeds when bubble fails -> still completes cleanly
        let fallbackState = Self.makeState(roundCode: "insertFallback2", seatCount: 1, viewerSeat: 1)
        let thirdOK = await coord.insertPreparedMessage(for: fallbackState)
        XCTAssertTrue(thirdOK)
        XCTAssertFalse(coord.needsInsertRetry)
        XCTAssertEqual(insertAttempts[2].bubble, true)
        XCTAssertEqual(insertAttempts[2].link, true)
        XCTAssertEqual(styles, [.compact, .compact])
        XCTAssertEqual(MessagesShowdownTelemetryBridge15351.load(from: defaults).count, 4)
    }

    func testSignedInDisplayNameSyncsFirstNameViaAppGroupAndClearsOnSignOut() async {
        let (defaults, suite) = makeIsolatedDefaults()
        defer { defaults.removePersistentDomain(forName: suite) }

        ShowdownLinkStore15350.syncSignedInDisplayName("Jordan Example", defaults: defaults)
        XCTAssertEqual(ShowdownLinkStore15350.signedInPlayerNickname(defaults: defaults), "Jordan")

        // Reserved names are ignored and clear any stale nickname.
        ShowdownLinkStore15350.syncSignedInDisplayName("You", defaults: defaults)
        XCTAssertNil(ShowdownLinkStore15350.signedInPlayerNickname(defaults: defaults))

        ShowdownLinkStore15350.syncSignedInDisplayName("Pure Luck", defaults: defaults)
        XCTAssertNil(ShowdownLinkStore15350.signedInPlayerNickname(defaults: defaults))

        // Sync again and confirm coordinator prefills a new round's nickname.
        ShowdownLinkStore15350.syncSignedInDisplayName("Jordan Example", defaults: defaults)
        defaults.set(true, forKey: "test.signedin.switch")
        let killSwitch = MessagesShowdownKillSwitch15351(
            defaults: defaults,
            key: "test.signedin.switch",
            fetcher: { req in
                let resp = HTTPURLResponse(url: req.url ?? MessagesShowdownKillSwitch15351.remoteURL, statusCode: 200, httpVersion: nil, headerFields: nil)!
                return (Data(#"{"enabled":true}"#.utf8), resp)
            }
        )
        let service = MockService15351()
        service.createResult = .success(
            ShowdownLinkRoundCreateResponse15350(
                roundCode: "signedIn01",
                sharePath: "/guess/showdown/r/signedIn01",
                cards: Self.makePublicCards(withAnswers: false),
                createdAt: "2026-12-12T14:00:00Z",
                expiresAt: "2026-12-19T14:00:00Z"
            )
        )
        let coord = MessagesShowdownCoordinator15351(
            service: service,
            store: ShowdownLinkStore15350(defaults: defaults),
            killSwitch: killSwitch,
            defaults: defaults
        )
        await coord.startNewRound(requestExpand: false)
        XCTAssertEqual(coord.activeRoundViewModel?.typedNickname, "Jordan")

        // Sign out clears the shared nickname so the next guest starts blank.
        ShowdownLinkStore15350.syncSignedInDisplayName(nil, defaults: defaults)
        XCTAssertNil(ShowdownLinkStore15350.signedInPlayerNickname(defaults: defaults))

        // Unclipped invalid / email-shaped display names are rejected cleanly.
        ShowdownLinkStore15350.syncSignedInDisplayName("user@ex.com", defaults: defaults)
        XCTAssertNil(ShowdownLinkStore15350.signedInPlayerNickname(defaults: defaults))
        ShowdownLinkStore15350.syncSignedInDisplayName("verylonguser@example.com", defaults: defaults)
        XCTAssertNil(ShowdownLinkStore15350.signedInPlayerNickname(defaults: defaults))
        ShowdownLinkStore15350.syncSignedInDisplayName("abcdefghijkl@example.com", defaults: defaults)
        XCTAssertNil(ShowdownLinkStore15350.signedInPlayerNickname(defaults: defaults))
        ShowdownLinkStore15350.syncSignedInDisplayName("abcdefghijkl!#", defaults: defaults)
        XCTAssertNil(ShowdownLinkStore15350.signedInPlayerNickname(defaults: defaults))
    }

    func testUnfinishedDraftDoesNotRestoreAutoNameAfterSignOutOrSwitchButKeepsExplicitEdit() async {
        let (defaults, suite) = makeIsolatedDefaults()
        defer { defaults.removePersistentDomain(forName: suite) }

        defaults.set(true, forKey: "test.draft.switch")
        let killSwitch = MessagesShowdownKillSwitch15351(
            defaults: defaults,
            key: "test.draft.switch",
            fetcher: { req in
                let resp = HTTPURLResponse(url: req.url ?? MessagesShowdownKillSwitch15351.remoteURL, statusCode: 200, httpVersion: nil, headerFields: nil)!
                return (Data(#"{"enabled":true}"#.utf8), resp)
            }
        )
        let store = ShowdownLinkStore15350(defaults: defaults)
        let service = MockService15351()
        service.createResult = .success(
            ShowdownLinkRoundCreateResponse15350(
                roundCode: "draftAuto1",
                sharePath: "/guess/showdown/r/draftAuto1",
                cards: Self.makePublicCards(withAnswers: false),
                createdAt: "2026-12-12T14:00:00Z",
                expiresAt: "2026-12-19T14:00:00Z"
            )
        )
        service.fetchResults = [
            .success(Self.makeState(roundCode: "draftAuto1", seatCount: 0, viewerSeat: nil)),
            .success(Self.makeState(roundCode: "draftAuto1", seatCount: 0, viewerSeat: nil)),
            .success(Self.makeState(roundCode: "draftAuto1", seatCount: 0, viewerSeat: nil)),
        ]
        service.submitResults = [
            .success(Self.makeState(roundCode: "draftAuto1", seatCount: 1, viewerSeat: 1)),
        ]

        // 1. Start round while signed in as Jordan, advance card 1 without editing name, leave.
        ShowdownLinkStore15350.syncSignedInDisplayName("Jordan Example", defaults: defaults)
        let coord = MessagesShowdownCoordinator15351(service: service, store: store, killSwitch: killSwitch, defaults: defaults)
        await coord.startNewRound(requestExpand: false)
        XCTAssertEqual(coord.activeRoundViewModel?.typedNickname, "Jordan")
        coord.activeRoundViewModel?.setCurrentGuess(62)
        XCTAssertEqual(store.round(code: "draftAuto1")?.nickname, "", "Untouched draft must not freeze automatic name")
        coord.backToLauncher()

        // 2. Sign out and reopen draft from Recent -> stays blank and submits as Player 1.
        ShowdownLinkStore15350.syncSignedInDisplayName(nil, defaults: defaults)
        coord.openRound(roundCode: "draftAuto1", requestExpand: false)
        for _ in 0..<25 where coord.activeRoundViewModel?.phase != .playing {
            try? await Task.sleep(nanoseconds: 10_000_000)
        }
        XCTAssertEqual(coord.activeRoundViewModel?.typedNickname, "")
        coord.backToLauncher()

        // 3. Switch to Avery and reopen untouched draft -> picks up Avery.
        ShowdownLinkStore15350.syncSignedInDisplayName("Avery Example", defaults: defaults)
        coord.openRound(roundCode: "draftAuto1", requestExpand: false)
        for _ in 0..<25 where coord.activeRoundViewModel?.phase != .playing {
            try? await Task.sleep(nanoseconds: 10_000_000)
        }
        XCTAssertEqual(coord.activeRoundViewModel?.typedNickname, "Avery")

        // 4. Submit without editing -> sends Avery; separately verify explicit edit survives sign-out.
        for _ in 0..<(ShowdownRules14919.cardsPerRound) {
            await coord.activeRoundViewModel?.advanceOrSubmit()
        }
        XCTAssertEqual(service.submitCalls.last?.1.nickname, "Avery")

        // Explicit edit test on a second draft.
        service.createResult = .success(
            ShowdownLinkRoundCreateResponse15350(
                roundCode: "draftEdit2",
                sharePath: "/guess/showdown/r/draftEdit2",
                cards: Self.makePublicCards(withAnswers: false),
                createdAt: "2026-12-12T14:00:00Z",
                expiresAt: "2026-12-19T14:00:00Z"
            )
        )
        ShowdownLinkStore15350.syncSignedInDisplayName("Jordan Example", defaults: defaults)
        await coord.startNewRound(requestExpand: false)
        coord.activeRoundViewModel?.updateNickname("Custom")
        XCTAssertEqual(store.round(code: "draftEdit2")?.nickname, "Custom")
        coord.backToLauncher()
        ShowdownLinkStore15350.syncSignedInDisplayName(nil, defaults: defaults)
        coord.openRound(roundCode: "draftEdit2", requestExpand: false)
        for _ in 0..<25 where coord.activeRoundViewModel?.phase != .playing {
            try? await Task.sleep(nanoseconds: 10_000_000)
        }
        XCTAssertEqual(coord.activeRoundViewModel?.typedNickname, "Custom")
    }

    func testOpenMessagesRoundRefreshesAutomaticNameOnReactivationAndReselectionButKeepsExplicitEdit() async {
        let (defaults, suite) = makeIsolatedDefaults()
        defer { defaults.removePersistentDomain(forName: suite) }

        defaults.set(true, forKey: "test.openrefresh.switch")
        let killSwitch = MessagesShowdownKillSwitch15351(
            defaults: defaults,
            key: "test.openrefresh.switch",
            fetcher: { req in
                let resp = HTTPURLResponse(url: req.url ?? MessagesShowdownKillSwitch15351.remoteURL, statusCode: 200, httpVersion: nil, headerFields: nil)!
                return (Data(#"{"enabled":true}"#.utf8), resp)
            }
        )
        let store = ShowdownLinkStore15350(defaults: defaults)
        let service = MockService15351()
        service.submitResults = [
            .success(Self.makeState(roundCode: "openRef1", seatCount: 1, viewerSeat: 1)),
            .success(Self.makeState(roundCode: "openRef2", seatCount: 1, viewerSeat: 1)),
            .success(Self.makeState(roundCode: "openRef3", seatCount: 1, viewerSeat: 1)),
        ]
        let coord = MessagesShowdownCoordinator15351(service: service, store: store, killSwitch: killSwitch, defaults: defaults)

        // 1. Open untouched round while signed in as Maya, sign out, reactivate SAME VM (no backToLauncher).
        ShowdownLinkStore15350.syncSignedInDisplayName("Maya Lane", defaults: defaults)
        service.createResult = .success(
            ShowdownLinkRoundCreateResponse15350(
                roundCode: "openRef1",
                sharePath: "/guess/showdown/r/openRef1",
                cards: Self.makePublicCards(withAnswers: false),
                createdAt: "2026-12-12T14:00:00Z",
                expiresAt: "2026-12-19T14:00:00Z"
            )
        )
        await coord.startNewRound(requestExpand: false)
        let vm1 = try! XCTUnwrap(coord.activeRoundViewModel)
        XCTAssertEqual(vm1.typedNickname, "Maya")

        ShowdownLinkStore15350.syncSignedInDisplayName(nil, defaults: defaults)
        coord.handleBecomeActive(selectedMessage: nil, presentationStyle: .expanded)
        XCTAssertTrue(coord.activeRoundViewModel === vm1)
        XCTAssertEqual(vm1.typedNickname, "")
        for _ in 0..<(ShowdownRules14919.cardsPerRound) {
            await vm1.advanceOrSubmit()
        }
        XCTAssertEqual(service.submitCalls.last?.1.nickname, "Player 1")

        // 2. Second untouched open round: switch to Devon, reselect same bubble (early-return openRound path).
        ShowdownLinkStore15350.syncSignedInDisplayName("Maya Lane", defaults: defaults)
        service.createResult = .success(
            ShowdownLinkRoundCreateResponse15350(
                roundCode: "openRef2",
                sharePath: "/guess/showdown/r/openRef2",
                cards: Self.makePublicCards(withAnswers: false),
                createdAt: "2026-12-12T14:00:00Z",
                expiresAt: "2026-12-19T14:00:00Z"
            )
        )
        await coord.startNewRound(requestExpand: false)
        let vm2 = try! XCTUnwrap(coord.activeRoundViewModel)
        XCTAssertEqual(vm2.typedNickname, "Maya")

        ShowdownLinkStore15350.syncSignedInDisplayName("Devon Park", defaults: defaults)
        coord.openRound(roundCode: "openRef2", requestExpand: false)
        XCTAssertTrue(coord.activeRoundViewModel === vm2)
        XCTAssertEqual(vm2.typedNickname, "Devon")
        for _ in 0..<(ShowdownRules14919.cardsPerRound) {
            await vm2.advanceOrSubmit()
        }
        XCTAssertEqual(service.submitCalls.last?.1.nickname, "Devon")

        // 3. Explicit edit survives sign-out and reactivation on the same open VM.
        ShowdownLinkStore15350.syncSignedInDisplayName("Maya Lane", defaults: defaults)
        service.createResult = .success(
            ShowdownLinkRoundCreateResponse15350(
                roundCode: "openRef3",
                sharePath: "/guess/showdown/r/openRef3",
                cards: Self.makePublicCards(withAnswers: false),
                createdAt: "2026-12-12T14:00:00Z",
                expiresAt: "2026-12-19T14:00:00Z"
            )
        )
        await coord.startNewRound(requestExpand: false)
        let vm3 = try! XCTUnwrap(coord.activeRoundViewModel)
        vm3.updateNickname("Sam")
        ShowdownLinkStore15350.syncSignedInDisplayName(nil, defaults: defaults)
        coord.handleBecomeActive(selectedMessage: nil, presentationStyle: .expanded)
        XCTAssertEqual(vm3.typedNickname, "Sam")
        for _ in 0..<(ShowdownRules14919.cardsPerRound) {
            await vm3.advanceOrSubmit()
        }
        XCTAssertEqual(service.submitCalls.last?.1.nickname, "Sam")
    }

    func testPhoneSetupTypedNameSurvivesDraftReopenAfterSetupEditWhileAutoNameStaysTransient() async {
        let (defaults, suite) = makeIsolatedDefaults()
        defer { defaults.removePersistentDomain(forName: suite) }

        let store = ShowdownLinkStore15350(defaults: defaults)
        let service = MockService15351()
        service.fetchResults = [
            .success(Self.makeState(roundCode: "setupTyped1", seatCount: 0, viewerSeat: nil)),
            .success(Self.makeState(roundCode: "setupAuto2", seatCount: 0, viewerSeat: nil)),
        ]
        let vm = ShowdownViewModel14973(
            linkService: service,
            linkStore: store,
            initialBank: Self.makePublicCards(withAnswers: true).map {
                RodeoCard14919(
                    id: $0.id,
                    topic: RodeoTopic14919(rawValue: $0.topic) ?? .sports,
                    prompt: $0.prompt,
                    sub: $0.sub,
                    answer: $0.answer ?? 50
                )
            }
        )

        // 1. Explicitly typed setup name survives closing draft, changing setup field, and reopening.
        service.createResult = .success(
            ShowdownLinkRoundCreateResponse15350(
                roundCode: "setupTyped1",
                sharePath: "/guess/showdown/r/setupTyped1",
                cards: Self.makePublicCards(withAnswers: false),
                createdAt: "2026-12-12T14:00:00Z",
                expiresAt: "2026-12-19T14:00:00Z"
            )
        )
        vm.typedNames = ["Sam", ""]
        await vm.startLinkRound()
        XCTAssertEqual(vm.activeLinkRoundVM?.typedNickname, "Sam")
        XCTAssertEqual(store.round(code: "setupTyped1")?.nickname, "Sam")
        vm.closeLinkRound()

        vm.typedNames = ["Jordan", ""]
        vm.openSavedLinkRound(roundCode: "setupTyped1")
        XCTAssertEqual(vm.activeLinkRoundVM?.typedNickname, "Sam")
        await vm.activeLinkRoundVM?.loadIfNeeded()
        XCTAssertEqual(vm.activeLinkRoundVM?.typedNickname, "Sam")

        // 2. Blank setup with signed-in automatic name stays transient across sign-out and reopen.
        vm.typedNames = ["", ""]
        let shared = ShowdownLinkStore15350.messagesSharedDefaults()
        let prevShared = shared.string(forKey: ShowdownLinkStore15350.signedInNicknameKey)
        defer {
            if let prevShared {
                shared.set(prevShared, forKey: ShowdownLinkStore15350.signedInNicknameKey)
            } else {
                shared.removeObject(forKey: ShowdownLinkStore15350.signedInNicknameKey)
            }
        }
        ShowdownLinkStore15350.syncSignedInDisplayName("Maya Lane", defaults: shared)
        service.createResult = .success(
            ShowdownLinkRoundCreateResponse15350(
                roundCode: "setupAuto2",
                sharePath: "/guess/showdown/r/setupAuto2",
                cards: Self.makePublicCards(withAnswers: false),
                createdAt: "2026-12-12T14:00:00Z",
                expiresAt: "2026-12-19T14:00:00Z"
            )
        )
        await vm.startLinkRound()
        XCTAssertEqual(vm.activeLinkRoundVM?.typedNickname, "Maya")
        XCTAssertEqual(store.round(code: "setupAuto2")?.nickname, "")
        vm.closeLinkRound()

        ShowdownLinkStore15350.syncSignedInDisplayName(nil, defaults: shared)
        vm.openSavedLinkRound(roundCode: "setupAuto2")
        await vm.activeLinkRoundVM?.loadIfNeeded()
        XCTAssertEqual(vm.activeLinkRoundVM?.typedNickname, "")
    }

    func testUnansweredExpiryRefusalPurgeAndNoReplayOnLaterGrant() {
        let (defaults, suite) = makeIsolatedDefaults()
        defer { defaults.removePersistentDomain(forName: suite) }

        let t0 = Date(timeIntervalSince1970: 1_760_000_000)
        MessagesShowdownTelemetryBridge15351.syncConsentLevelRaw(nil, defaults: defaults, now: t0)
        MessagesShowdownTelemetryBridge15351.record(.started, phase: .invite, defaults: defaults, now: t0)
        XCTAssertEqual(MessagesShowdownTelemetryBridge15351.load(from: defaults, now: t0).count, 1)

        // 30 days unanswered purges queued events permanently
        let expired = t0.addingTimeInterval(30 * 86_400 + 1)
        XCTAssertTrue(MessagesShowdownTelemetryBridge15351.load(from: defaults, now: expired).isEmpty)

        // Refusal clears queued events and blocks further recording even across later grant
        MessagesShowdownTelemetryBridge15351.syncConsentLevelRaw(nil, defaults: defaults, now: t0)
        MessagesShowdownTelemetryBridge15351.record(.started, phase: .invite, defaults: defaults, now: t0)
        MessagesShowdownTelemetryBridge15351.syncConsentLevelRaw("none", defaults: defaults, now: t0)
        MessagesShowdownTelemetryBridge15351.record(.completed, phase: .invite, defaults: defaults, now: t0)
        XCTAssertTrue(MessagesShowdownTelemetryBridge15351.load(from: defaults, now: t0).isEmpty)

        MessagesShowdownTelemetryBridge15351.syncConsentLevelRaw("analytics", defaults: defaults, now: t0)
        XCTAssertTrue(MessagesShowdownTelemetryBridge15351.drain(from: defaults, now: t0).isEmpty)
    }

    func testRefreshAfterFriendFinishesAndProcessReopenNeverDoubleCountSubmission() async {
        let (defaults, suite) = makeIsolatedDefaults()
        defer { defaults.removePersistentDomain(forName: suite) }

        defaults.set(true, forKey: "test.reopen.switch")
        let killSwitch = MessagesShowdownKillSwitch15351(
            defaults: defaults,
            key: "test.reopen.switch",
            fetcher: { req in
                let resp = HTTPURLResponse(url: req.url ?? MessagesShowdownKillSwitch15351.remoteURL, statusCode: 200, httpVersion: nil, headerFields: nil)!
                return (Data(#"{"enabled":true}"#.utf8), resp)
            }
        )
        let store = ShowdownLinkStore15350(defaults: defaults)
        let service = MockService15351()
        service.createResult = .success(
            ShowdownLinkRoundCreateResponse15350(
                roundCode: "maraWait1",
                sharePath: "/guess/showdown/r/maraWait1",
                cards: Self.makePublicCards(withAnswers: false),
                createdAt: "2026-12-12T14:00:00Z",
                expiresAt: "2026-12-19T14:00:00Z"
            )
        )

        let coord = MessagesShowdownCoordinator15351(service: service, store: store, killSwitch: killSwitch, defaults: defaults)
        await coord.startNewRound(requestExpand: false)
        let vm = try! XCTUnwrap(coord.activeRoundViewModel)
        vm.typedNickname = "Mara"
        for idx in 0..<(ShowdownRules14919.cardsPerRound - 1) {
            vm.setCurrentGuess(40 + idx)
            await vm.advanceOrSubmit()
        }
        service.submitResults = [.success(Self.makeState(roundCode: "maraWait1", seatCount: 1, viewerSeat: 1))]
        vm.setCurrentGuess(55)
        await vm.advanceOrSubmit()

        // Passive refresh when Devon finishes (seatCount becomes 2, viewerSeat stays 1) must NOT log replySubmitted
        service.fetchResults = [.success(Self.makeState(roundCode: "maraWait1", seatCount: 2, viewerSeat: 1))]
        await vm.refreshResult()
        let eventsAfterRefresh = MessagesShowdownTelemetryBridge15351.load(from: defaults)
        XCTAssertEqual(eventsAfterRefresh.filter { $0.name == "messages_showdown_completed" }.count, 1)
        XCTAssertEqual(eventsAfterRefresh.filter { $0.name == "messages_showdown_reply_submitted" }.count, 0)

        // Fresh coordinator process reopening same submitted round must NOT count completed again
        let reopenedService = MockService15351()
        reopenedService.fetchResults = [.success(Self.makeState(roundCode: "maraWait1", seatCount: 2, viewerSeat: 1))]
        let reopenedCoord = MessagesShowdownCoordinator15351(service: reopenedService, store: store, killSwitch: killSwitch, defaults: defaults)
        reopenedCoord.openRound(roundCode: "maraWait1", requestExpand: false)
        await reopenedCoord.activeRoundViewModel?.loadIfNeeded()
        let eventsAfterReopen = MessagesShowdownTelemetryBridge15351.load(from: defaults)
        XCTAssertEqual(eventsAfterReopen.filter { $0.name == "messages_showdown_completed" }.count, 1)
        XCTAssertEqual(eventsAfterReopen.filter { $0.name == "messages_showdown_reply_submitted" }.count, 0)
    }

    func testReenablingKillSwitchResumesPendingInvite() async {
        // 1. No prior active round: pending invite resumes once switch returns enabled.
        do {
            let (defaults, suite) = makeIsolatedDefaults()
            defer { defaults.removePersistentDomain(forName: suite) }

            defaults.set(false, forKey: "test.reenable.switch")
            let killSwitch = MessagesShowdownKillSwitch15351(
                defaults: defaults,
                key: "test.reenable.switch",
                fetcher: { req in
                    let resp = HTTPURLResponse(url: req.url ?? MessagesShowdownKillSwitch15351.remoteURL, statusCode: 200, httpVersion: nil, headerFields: nil)!
                    return (Data(#"{"enabled":true}"#.utf8), resp)
                }
            )
            let service = MockService15351()
            service.fetchResults = [.success(Self.makeState(roundCode: "resumeInv1", seatCount: 1, viewerSeat: nil))]
            let coord = MessagesShowdownCoordinator15351(
                service: service,
                store: ShowdownLinkStore15350(defaults: defaults),
                killSwitch: killSwitch,
                defaults: defaults
            )
            XCTAssertFalse(coord.isExtensionEnabled)

            coord.openRound(roundCode: "resumeInv1", requestExpand: true)
            XCTAssertNil(coord.activeRoundViewModel)

            await coord.refreshKillSwitchAndHistory()
            XCTAssertTrue(coord.isExtensionEnabled)
            XCTAssertEqual(coord.activeRoundViewModel?.roundCode, "resumeInv1")
        }

        // 2. Prior round A retained across pause: selecting invite B while paused takes precedence on re-enable.
        do {
            let (defaults, suite) = makeIsolatedDefaults()
            defer { defaults.removePersistentDomain(forName: suite) }

            var remoteEnabled = true
            defaults.set(true, forKey: "test.reenable.retained")
            let killSwitch = MessagesShowdownKillSwitch15351(
                defaults: defaults,
                key: "test.reenable.retained",
                fetcher: { req in
                    let resp = HTTPURLResponse(url: req.url ?? MessagesShowdownKillSwitch15351.remoteURL, statusCode: 200, httpVersion: nil, headerFields: nil)!
                    let body = remoteEnabled ? #"{"enabled":true}"# : #"{"enabled":false}"#
                    return (Data(body.utf8), resp)
                }
            )
            let service = MockService15351()
            service.onFetchRound = { code, _ in
                Self.makeState(roundCode: code, seatCount: 1, viewerSeat: nil)
            }
            let coord = MessagesShowdownCoordinator15351(
                service: service,
                store: ShowdownLinkStore15350(defaults: defaults),
                killSwitch: killSwitch,
                defaults: defaults
            )

            coord.openRound(roundCode: "roundA123", requestExpand: false)
            XCTAssertEqual(coord.activeRoundViewModel?.roundCode, "roundA123")

            remoteEnabled = false
            await coord.refreshKillSwitchAndHistory()
            XCTAssertFalse(coord.isExtensionEnabled)
            XCTAssertEqual(coord.activeRoundViewModel?.roundCode, "roundA123")

            let inviteB = MSMessage(session: MSSession())
            inviteB.url = URL(string: "https://bainluck.com/guess/showdown/r/inviteB45")
            coord.handleSelectMessage(inviteB)
            XCTAssertEqual(coord.activeRoundViewModel?.roundCode, "roundA123")

            remoteEnabled = true
            await coord.refreshKillSwitchAndHistory()
            XCTAssertTrue(coord.isExtensionEnabled)
            XCTAssertEqual(coord.activeRoundViewModel?.roundCode, "inviteB45")
        }
    }

    func testRematchAfterReopeningCompletedRoundRefreshesAutomaticNameAndKeepsExplicitEdit() async {
        func makeKillSwitch(defaults: UserDefaults, key: String) -> MessagesShowdownKillSwitch15351 {
            defaults.set(true, forKey: key)
            return MessagesShowdownKillSwitch15351(
                defaults: defaults,
                key: key,
                fetcher: { req in
                    let resp = HTTPURLResponse(url: req.url ?? MessagesShowdownKillSwitch15351.remoteURL, statusCode: 200, httpVersion: nil, headerFields: nil)!
                    return (Data(#"{"enabled":true}"#.utf8), resp)
                }
            )
        }

        func makeTwoPlayerParentState(code: String, playerName: String, rematchCode: String? = nil) -> ShowdownLinkRoundState15350 {
            let cards = Self.makePublicCards(withAnswers: true)
            let seats = [
                ShowdownLinkSeatView15350(seatNumber: 1, nickname: playerName, guesses: Array(repeating: 45, count: 10), submittedAt: "2026-12-12T14:01:00Z"),
                ShowdownLinkSeatView15350(seatNumber: 2, nickname: "Rowan", guesses: Array(repeating: 60, count: 10), submittedAt: "2026-12-12T14:02:00Z"),
            ]
            return ShowdownLinkRoundState15350(
                roundCode: code,
                sharePath: "/guess/showdown/r/\(code)",
                createdAt: "2026-12-12T14:00:00Z",
                expiresAt: "2026-12-19T14:00:00Z",
                seatCount: 2,
                seatsRemaining: 4,
                viewerSeat: 1,
                cards: cards,
                luckGuesses: Array(repeating: 50, count: 10),
                seats: seats,
                result: ShowdownLinkResult15350(
                    rankings: [
                        ShowdownLinkRankingRow15350(seatNumber: 1, nickname: playerName, cardsWon: 6, totalMiss: 60),
                        ShowdownLinkRankingRow15350(seatNumber: 2, nickname: "Rowan", cardsWon: 4, totalMiss: 90),
                    ],
                    winnerSeatNumbers: [1],
                    isTie: false,
                    pureLuck: ShowdownLinkPureLuckSummary15350(totalMiss: 110)
                ),
                rematchRoundCode: rematchCode
            )
        }

        // 1. Automatic name on parent round -> sign out -> reopen from Recent -> rematch submits guest fallback.
        do {
            let (defaults, suite) = makeIsolatedDefaults()
            defer { defaults.removePersistentDomain(forName: suite) }
            let store = ShowdownLinkStore15350(defaults: defaults)
            let service = MockService15351()
            let ks = makeKillSwitch(defaults: defaults, key: "test.rematch.guest")
            let coord = MessagesShowdownCoordinator15351(service: service, store: store, killSwitch: ks, defaults: defaults)

            ShowdownLinkStore15350.syncSignedInDisplayName("Maya Lane", defaults: defaults)
            service.createResult = .success(
                ShowdownLinkRoundCreateResponse15350(
                    roundCode: "parentAuto1",
                    sharePath: "/guess/showdown/r/parentAuto1",
                    cards: Self.makePublicCards(withAnswers: false),
                    createdAt: "2026-12-12T14:00:00Z",
                    expiresAt: "2026-12-19T14:00:00Z"
                )
            )
            await coord.startNewRound(requestExpand: false)
            let creatorVM = try! XCTUnwrap(coord.activeRoundViewModel)
            service.submitResults = [.success(makeTwoPlayerParentState(code: "parentAuto1", playerName: "Maya"))]
            for _ in 0..<ShowdownRules14919.cardsPerRound {
                await creatorVM.advanceOrSubmit()
            }
            XCTAssertEqual(store.round(code: "parentAuto1")?.nickname, "Maya")
            XCTAssertEqual(store.round(code: "parentAuto1")?.nicknameWasAutomatic, true)
            coord.backToLauncher()

            ShowdownLinkStore15350.syncSignedInDisplayName(nil, defaults: defaults)
            service.fetchResults = [
                .success(makeTwoPlayerParentState(code: "parentAuto1", playerName: "Maya")),
                .success(Self.makeState(roundCode: "rematchGuest1", seatCount: 0, viewerSeat: nil)),
            ]
            service.rematchResult = .success(
                ShowdownLinkRematchResponse15350(
                    roundCode: "rematchGuest1",
                    sharePath: "/guess/showdown/r/rematchGuest1",
                    parentRoundCode: "parentAuto1",
                    createdAt: "2026-12-12T15:00:00Z",
                    expiresAt: "2026-12-19T15:00:00Z"
                )
            )
            service.submitResults = [.success(Self.makeState(roundCode: "rematchGuest1", seatCount: 1, viewerSeat: 1))]

            coord.openRound(roundCode: "parentAuto1", requestExpand: false)
            for _ in 0..<25 {
                if case .result = coord.activeRoundViewModel?.phase { break }
                try? await Task.sleep(nanoseconds: 10_000_000)
            }
            let reopenedVM = try! XCTUnwrap(coord.activeRoundViewModel)
            XCTAssertEqual(reopenedVM.finishedSeatNames.first, "Maya")

            await coord.prepareRematchFromResult(vm: reopenedVM, parentCode: "parentAuto1")
            XCTAssertEqual(reopenedVM.roundCode, "rematchGuest1")
            XCTAssertEqual(reopenedVM.typedNickname, "")
            reopenedVM.beginInvitePlay()
            for _ in 0..<ShowdownRules14919.cardsPerRound {
                await reopenedVM.advanceOrSubmit()
            }
            XCTAssertEqual(service.submitCalls.last?.0, "rematchGuest1")
            XCTAssertEqual(service.submitCalls.last?.1.nickname, "Player 2")
            XCTAssertEqual(store.round(code: "parentAuto1")?.nickname, "Maya")
        }

        // 2. Automatic name on parent round -> switch to Devon -> reopen -> rematch submits Devon.
        do {
            let (defaults, suite) = makeIsolatedDefaults()
            defer { defaults.removePersistentDomain(forName: suite) }
            let store = ShowdownLinkStore15350(defaults: defaults)
            let service = MockService15351()
            let ks = makeKillSwitch(defaults: defaults, key: "test.rematch.switch")
            let coord = MessagesShowdownCoordinator15351(service: service, store: store, killSwitch: ks, defaults: defaults)

            ShowdownLinkStore15350.syncSignedInDisplayName("Maya Lane", defaults: defaults)
            service.createResult = .success(
                ShowdownLinkRoundCreateResponse15350(
                    roundCode: "parentAuto2",
                    sharePath: "/guess/showdown/r/parentAuto2",
                    cards: Self.makePublicCards(withAnswers: false),
                    createdAt: "2026-12-12T14:00:00Z",
                    expiresAt: "2026-12-19T14:00:00Z"
                )
            )
            await coord.startNewRound(requestExpand: false)
            let creatorVM = try! XCTUnwrap(coord.activeRoundViewModel)
            service.submitResults = [.success(makeTwoPlayerParentState(code: "parentAuto2", playerName: "Maya"))]
            for _ in 0..<ShowdownRules14919.cardsPerRound {
                await creatorVM.advanceOrSubmit()
            }
            coord.backToLauncher()

            ShowdownLinkStore15350.syncSignedInDisplayName("Devon Park", defaults: defaults)
            service.fetchResults = [
                .success(makeTwoPlayerParentState(code: "parentAuto2", playerName: "Maya")),
                .success(Self.makeState(roundCode: "rematchDevon2", seatCount: 0, viewerSeat: nil)),
            ]
            service.rematchResult = .success(
                ShowdownLinkRematchResponse15350(
                    roundCode: "rematchDevon2",
                    sharePath: "/guess/showdown/r/rematchDevon2",
                    parentRoundCode: "parentAuto2",
                    createdAt: "2026-12-12T15:00:00Z",
                    expiresAt: "2026-12-19T15:00:00Z"
                )
            )
            service.submitResults = [.success(Self.makeState(roundCode: "rematchDevon2", seatCount: 1, viewerSeat: 1))]

            coord.openRound(roundCode: "parentAuto2", requestExpand: false)
            for _ in 0..<25 {
                if case .result = coord.activeRoundViewModel?.phase { break }
                try? await Task.sleep(nanoseconds: 10_000_000)
            }
            let reopenedVM = try! XCTUnwrap(coord.activeRoundViewModel)
            await coord.prepareRematchFromResult(vm: reopenedVM, parentCode: "parentAuto2")
            XCTAssertEqual(reopenedVM.typedNickname, "Devon")
            reopenedVM.beginInvitePlay()
            for _ in 0..<ShowdownRules14919.cardsPerRound {
                await reopenedVM.advanceOrSubmit()
            }
            XCTAssertEqual(service.submitCalls.last?.0, "rematchDevon2")
            XCTAssertEqual(service.submitCalls.last?.1.nickname, "Devon")
        }

        // 3. Deliberate edit on parent round survives sign-out into rematch.
        do {
            let (defaults, suite) = makeIsolatedDefaults()
            defer { defaults.removePersistentDomain(forName: suite) }
            let store = ShowdownLinkStore15350(defaults: defaults)
            let service = MockService15351()
            let ks = makeKillSwitch(defaults: defaults, key: "test.rematch.edit")
            let coord = MessagesShowdownCoordinator15351(service: service, store: store, killSwitch: ks, defaults: defaults)

            ShowdownLinkStore15350.syncSignedInDisplayName("Maya Lane", defaults: defaults)
            service.createResult = .success(
                ShowdownLinkRoundCreateResponse15350(
                    roundCode: "parentEdit3",
                    sharePath: "/guess/showdown/r/parentEdit3",
                    cards: Self.makePublicCards(withAnswers: false),
                    createdAt: "2026-12-12T14:00:00Z",
                    expiresAt: "2026-12-19T14:00:00Z"
                )
            )
            await coord.startNewRound(requestExpand: false)
            let creatorVM = try! XCTUnwrap(coord.activeRoundViewModel)
            creatorVM.updateNickname("Sam")
            service.submitResults = [.success(makeTwoPlayerParentState(code: "parentEdit3", playerName: "Sam"))]
            for _ in 0..<ShowdownRules14919.cardsPerRound {
                await creatorVM.advanceOrSubmit()
            }
            XCTAssertEqual(store.round(code: "parentEdit3")?.nicknameWasAutomatic, false)
            coord.backToLauncher()

            ShowdownLinkStore15350.syncSignedInDisplayName(nil, defaults: defaults)
            service.fetchResults = [
                .success(makeTwoPlayerParentState(code: "parentEdit3", playerName: "Sam")),
                .success(Self.makeState(roundCode: "rematchSam3", seatCount: 0, viewerSeat: nil)),
            ]
            service.rematchResult = .success(
                ShowdownLinkRematchResponse15350(
                    roundCode: "rematchSam3",
                    sharePath: "/guess/showdown/r/rematchSam3",
                    parentRoundCode: "parentEdit3",
                    createdAt: "2026-12-12T15:00:00Z",
                    expiresAt: "2026-12-19T15:00:00Z"
                )
            )
            service.submitResults = [.success(Self.makeState(roundCode: "rematchSam3", seatCount: 1, viewerSeat: 1))]

            coord.openRound(roundCode: "parentEdit3", requestExpand: false)
            for _ in 0..<25 {
                if case .result = coord.activeRoundViewModel?.phase { break }
                try? await Task.sleep(nanoseconds: 10_000_000)
            }
            let reopenedVM = try! XCTUnwrap(coord.activeRoundViewModel)
            await coord.prepareRematchFromResult(vm: reopenedVM, parentCode: "parentEdit3")
            XCTAssertEqual(reopenedVM.typedNickname, "Sam")
            reopenedVM.beginInvitePlay()
            for _ in 0..<ShowdownRules14919.cardsPerRound {
                await reopenedVM.advanceOrSubmit()
            }
            XCTAssertEqual(service.submitCalls.last?.0, "rematchSam3")
            XCTAssertEqual(service.submitCalls.last?.1.nickname, "Sam")
        }
    }

    func testFailedInviteLoadRefreshesAutomaticNameOnReactivationAndRetry() async {
        func makeKillSwitch(defaults: UserDefaults, key: String) -> MessagesShowdownKillSwitch15351 {
            defaults.set(true, forKey: key)
            return MessagesShowdownKillSwitch15351(
                defaults: defaults,
                key: key,
                fetcher: { req in
                    let resp = HTTPURLResponse(url: req.url ?? MessagesShowdownKillSwitch15351.remoteURL, statusCode: 200, httpVersion: nil, headerFields: nil)!
                    return (Data(#"{"enabled":true}"#.utf8), resp)
                }
            )
        }

        // 1. Failed invite -> sign out -> reactivate -> Try again -> submits guest fallback Player 2.
        do {
            let (defaults, suite) = makeIsolatedDefaults()
            defer { defaults.removePersistentDomain(forName: suite) }
            let service = MockService15351()
            service.fetchResults = [
                .failure(ShowdownLinkError15350.network),
                .success(Self.makeState(roundCode: "failInv1", seatCount: 1, viewerSeat: nil)),
            ]
            service.submitResults = [.success(Self.makeState(roundCode: "failInv1", seatCount: 2, viewerSeat: 2))]
            let coord = MessagesShowdownCoordinator15351(
                service: service,
                store: ShowdownLinkStore15350(defaults: defaults),
                killSwitch: makeKillSwitch(defaults: defaults, key: "test.failretry.guest"),
                defaults: defaults
            )

            ShowdownLinkStore15350.syncSignedInDisplayName("Maya Lane", defaults: defaults)
            coord.openRound(roundCode: "failInv1", requestExpand: false)
            for _ in 0..<25 {
                if case .failed = coord.activeRoundViewModel?.phase { break }
                try? await Task.sleep(nanoseconds: 10_000_000)
            }
            let vm = try! XCTUnwrap(coord.activeRoundViewModel)
            if case .failed = vm.phase {} else { return XCTFail("Expected failed phase") }
            XCTAssertEqual(vm.typedNickname, "Maya")

            ShowdownLinkStore15350.syncSignedInDisplayName(nil, defaults: defaults)
            coord.handleBecomeActive(selectedMessage: nil, presentationStyle: .expanded)
            XCTAssertEqual(vm.typedNickname, "")
            await vm.loadIfNeeded()
            vm.beginInvitePlay()
            for _ in 0..<ShowdownRules14919.cardsPerRound {
                await vm.advanceOrSubmit()
            }
            XCTAssertEqual(service.submitCalls.last?.1.nickname, "Player 2")
        }

        // 2. Failed invite -> switch to Devon -> reactivate -> Try again -> submits Devon.
        do {
            let (defaults, suite) = makeIsolatedDefaults()
            defer { defaults.removePersistentDomain(forName: suite) }
            let service = MockService15351()
            service.fetchResults = [
                .failure(ShowdownLinkError15350.network),
                .success(Self.makeState(roundCode: "failInv2", seatCount: 1, viewerSeat: nil)),
            ]
            service.submitResults = [.success(Self.makeState(roundCode: "failInv2", seatCount: 2, viewerSeat: 2))]
            let coord = MessagesShowdownCoordinator15351(
                service: service,
                store: ShowdownLinkStore15350(defaults: defaults),
                killSwitch: makeKillSwitch(defaults: defaults, key: "test.failretry.switch"),
                defaults: defaults
            )

            ShowdownLinkStore15350.syncSignedInDisplayName("Maya Lane", defaults: defaults)
            coord.openRound(roundCode: "failInv2", requestExpand: false)
            for _ in 0..<25 {
                if case .failed = coord.activeRoundViewModel?.phase { break }
                try? await Task.sleep(nanoseconds: 10_000_000)
            }
            let vm = try! XCTUnwrap(coord.activeRoundViewModel)
            ShowdownLinkStore15350.syncSignedInDisplayName("Devon Park", defaults: defaults)
            coord.handleBecomeActive(selectedMessage: nil, presentationStyle: .expanded)
            XCTAssertEqual(vm.typedNickname, "Devon")
            await vm.loadIfNeeded()
            vm.beginInvitePlay()
            for _ in 0..<ShowdownRules14919.cardsPerRound {
                await vm.advanceOrSubmit()
            }
            XCTAssertEqual(service.submitCalls.last?.1.nickname, "Devon")
        }
    }

    func testPreUpgradeCompletedRoundRematchUsesSignedInFirstNameForPlaceholderAndKeepsChosenName() async throws {
        func makeKillSwitch(defaults: UserDefaults, key: String) -> MessagesShowdownKillSwitch15351 {
            defaults.set(true, forKey: key)
            return MessagesShowdownKillSwitch15351(
                defaults: defaults,
                key: key,
                fetcher: { req in
                    let resp = HTTPURLResponse(url: req.url ?? MessagesShowdownKillSwitch15351.remoteURL, statusCode: 200, httpVersion: nil, headerFields: nil)!
                    return (Data(#"{"enabled":true}"#.utf8), resp)
                }
            )
        }

        func makeParentState(code: String, playerName: String) -> ShowdownLinkRoundState15350 {
            let cards = Self.makePublicCards(withAnswers: true)
            let seats = [
                ShowdownLinkSeatView15350(seatNumber: 1, nickname: playerName, guesses: Array(repeating: 45, count: 10), submittedAt: "2026-12-12T14:01:00Z"),
                ShowdownLinkSeatView15350(seatNumber: 2, nickname: "Rowan", guesses: Array(repeating: 60, count: 10), submittedAt: "2026-12-12T14:02:00Z"),
            ]
            return ShowdownLinkRoundState15350(
                roundCode: code,
                sharePath: "/guess/showdown/r/\(code)",
                createdAt: "2026-12-12T14:00:00Z",
                expiresAt: "2026-12-19T14:00:00Z",
                seatCount: 2,
                seatsRemaining: 4,
                viewerSeat: 1,
                cards: cards,
                luckGuesses: Array(repeating: 50, count: 10),
                seats: seats,
                result: ShowdownLinkResult15350(
                    rankings: [
                        ShowdownLinkRankingRow15350(seatNumber: 1, nickname: playerName, cardsWon: 6, totalMiss: 60),
                        ShowdownLinkRankingRow15350(seatNumber: 2, nickname: "Rowan", cardsWon: 4, totalMiss: 90),
                    ],
                    winnerSeatNumbers: [1],
                    isTie: false,
                    pureLuck: ShowdownLinkPureLuckSummary15350(totalMiss: 110)
                ),
                rematchRoundCode: nil
            )
        }

        func seedLegacyRoundWithoutAutomaticFlag(
            store: ShowdownLinkStore15350,
            defaults: UserDefaults,
            code: String,
            nickname: String
        ) throws {
            let record = ShowdownLinkSavedRound15350(
                roundCode: code,
                sharePath: "/guess/showdown/r/\(code)",
                createKey: "ck-\(code)",
                seatToken: "tok-\(code)",
                hasSubmitted: true,
                nickname: nickname,
                cards: Self.makePublicCards(withAnswers: true),
                draftGuesses: Array(repeating: 45, count: 10),
                draftIndex: 9,
                createdAt: "2026-12-12T14:00:00Z",
                expiresAt: "2026-12-19T14:00:00Z",
                lastKnownSeatCount: 2,
                lastKnownSeatNames: [nickname, "Rowan"],
                nicknameWasAutomatic: nil
            )
            store.save(record)
            // Mirror master (`bc4584693b`) persisted JSON by stripping `nicknameWasAutomatic`.
            let key = ShowdownLinkStore15350.defaultKey + "." + (GroupingMachineryGate12288.activeUser.map { String($0.id) } ?? "guest")
            if let data = defaults.data(forKey: key),
               var list = try JSONSerialization.jsonObject(with: data) as? [[String: Any]] {
                for idx in list.indices {
                    list[idx].removeValue(forKey: "nicknameWasAutomatic")
                }
                let stripped = try JSONSerialization.data(withJSONObject: list)
                defaults.set(stripped, forKey: key)
            }
            XCTAssertNil(store.round(code: code)?.nicknameWasAutomatic)
        }

        // 1. Pre-upgrade blank submission saved `"Player 1"` without `nicknameWasAutomatic` ->
        //    signing in as Maya and starting a rematch keeps `"Player 1"` on old result and submits `"Maya"`.
        do {
            let (defaults, suite) = makeIsolatedDefaults()
            defer { defaults.removePersistentDomain(forName: suite) }
            let store = ShowdownLinkStore15350(defaults: defaults)
            try seedLegacyRoundWithoutAutomaticFlag(store: store, defaults: defaults, code: "legacyAuto1", nickname: "Player 1")

            let service = MockService15351()
            service.fetchResults = [
                .success(makeParentState(code: "legacyAuto1", playerName: "Player 1")),
                .success(Self.makeState(roundCode: "legacyRematch1", seatCount: 1, viewerSeat: nil)),
            ]
            service.rematchResult = .success(
                ShowdownLinkRematchResponse15350(
                    roundCode: "legacyRematch1",
                    sharePath: "/guess/showdown/r/legacyRematch1",
                    parentRoundCode: "legacyAuto1",
                    createdAt: "2026-12-12T15:00:00Z",
                    expiresAt: "2026-12-19T15:00:00Z"
                )
            )
            service.submitResults = [.success(Self.makeState(roundCode: "legacyRematch1", seatCount: 2, viewerSeat: 2))]
            let coord = MessagesShowdownCoordinator15351(
                service: service,
                store: store,
                killSwitch: makeKillSwitch(defaults: defaults, key: "test.legacy.auto"),
                defaults: defaults
            )

            ShowdownLinkStore15350.syncSignedInDisplayName("Maya Lane", defaults: defaults)
            coord.openRound(roundCode: "legacyAuto1", requestExpand: false)
            for _ in 0..<25 {
                if case .result = coord.activeRoundViewModel?.phase { break }
                try? await Task.sleep(nanoseconds: 10_000_000)
            }
            let vm = try XCTUnwrap(coord.activeRoundViewModel)
            XCTAssertEqual(vm.finishedSeatNames.first, "Player 1")

            await coord.prepareRematchFromResult(vm: vm, parentCode: "legacyAuto1")
            XCTAssertEqual(vm.roundCode, "legacyRematch1")
            XCTAssertEqual(vm.typedNickname, "Maya")
            vm.beginInvitePlay()
            for _ in 0..<ShowdownRules14919.cardsPerRound {
                await vm.advanceOrSubmit()
            }
            XCTAssertEqual(service.submitCalls.last?.0, "legacyRematch1")
            XCTAssertEqual(service.submitCalls.last?.1.nickname, "Maya")
            XCTAssertEqual(store.round(code: "legacyAuto1")?.nickname, "Player 1")
        }

        // 2. Pre-upgrade genuine chosen name `"Sam"` without `nicknameWasAutomatic` -> preserved into rematch.
        do {
            let (defaults, suite) = makeIsolatedDefaults()
            defer { defaults.removePersistentDomain(forName: suite) }
            let store = ShowdownLinkStore15350(defaults: defaults)
            try seedLegacyRoundWithoutAutomaticFlag(store: store, defaults: defaults, code: "legacyNamed2", nickname: "Sam")

            let service = MockService15351()
            service.fetchResults = [
                .success(makeParentState(code: "legacyNamed2", playerName: "Sam")),
                .success(Self.makeState(roundCode: "legacyRematch2", seatCount: 1, viewerSeat: nil)),
            ]
            service.rematchResult = .success(
                ShowdownLinkRematchResponse15350(
                    roundCode: "legacyRematch2",
                    sharePath: "/guess/showdown/r/legacyRematch2",
                    parentRoundCode: "legacyNamed2",
                    createdAt: "2026-12-12T15:00:00Z",
                    expiresAt: "2026-12-19T15:00:00Z"
                )
            )
            service.submitResults = [.success(Self.makeState(roundCode: "legacyRematch2", seatCount: 2, viewerSeat: 2))]
            let coord = MessagesShowdownCoordinator15351(
                service: service,
                store: store,
                killSwitch: makeKillSwitch(defaults: defaults, key: "test.legacy.named"),
                defaults: defaults
            )

            ShowdownLinkStore15350.syncSignedInDisplayName("Maya Lane", defaults: defaults)
            coord.openRound(roundCode: "legacyNamed2", requestExpand: false)
            for _ in 0..<25 {
                if case .result = coord.activeRoundViewModel?.phase { break }
                try? await Task.sleep(nanoseconds: 10_000_000)
            }
            let vm = try XCTUnwrap(coord.activeRoundViewModel)
            await coord.prepareRematchFromResult(vm: vm, parentCode: "legacyNamed2")
            XCTAssertEqual(vm.typedNickname, "Sam")
            vm.beginInvitePlay()
            for _ in 0..<ShowdownRules14919.cardsPerRound {
                await vm.advanceOrSubmit()
            }
            XCTAssertEqual(service.submitCalls.last?.0, "legacyRematch2")
            XCTAssertEqual(service.submitCalls.last?.1.nickname, "Sam")
        }
    }
}
#endif
