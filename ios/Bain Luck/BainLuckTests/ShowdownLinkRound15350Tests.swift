import XCTest
import SwiftUI
@testable import Bain_Luck

#if os(iOS)
import UIKit
import Vision
#endif

/// `#15350` Step 5 (App) + Step 6 (Pictures) + Call 273 + Decision `743: A`:
/// - `POST /api/guess/showdown/rounds` returns public cards with NO `answer` or `luck_guesses`.
/// - Pre-persists private `seat_token` before `POST /entries` so retries recover idempotently.
/// - Refused/offline creation deals locally via `ShowdownViewModel14973` with no send link.
/// - Unsubmitted friend sees `.inviteLanding` with finished nicknames + equal starting chances (`#15315`),
///   plays 10 cards blind, submits, and sees shared `743: A` standings + `"Rematch"`.
/// - Returning maker refreshes waiting state -> shared result.
/// - Navigation routes `/guess/showdown/r/<roundCode>` -> `PlayDoorRoute14973.showdownLink`.
/// - Outgoing share URL uses `#14758` params (`utm_source=share`, `utm_medium=native`, `utm_campaign=game`,
///   `content_type=game`, `item_id=showdown`), and 390pt default + AX5 snapshots render cleanly.
@MainActor
final class ShowdownLinkRound15350Tests: XCTestCase {

    // MARK: - Helpers

    private final class MockShowdownLinkService15350: ShowdownLinkRoundServiceProtocol15350, @unchecked Sendable {
        var createResult: Result<ShowdownLinkRoundCreateResponse15350, Error>?
        var fetchResults: [Result<ShowdownLinkRoundState15350, Error>] = []
        var submitResults: [Result<ShowdownLinkRoundState15350, Error>] = []
        var rematchResult: Result<ShowdownLinkRematchResponse15350, Error>?

        private(set) var recordedCreateKeys: [String] = []
        private(set) var recordedFetchArgs: [(roundCode: String, seatToken: String?)] = []
        private(set) var recordedSubmissions: [(roundCode: String, submission: ShowdownLinkEntrySubmission15350)] = []
        private(set) var recordedRematchArgs: [(roundCode: String, seatToken: String)] = []

        func createShowdownLinkRound15350(createKey: String) async throws -> ShowdownLinkRoundCreateResponse15350 {
            recordedCreateKeys.append(createKey)
            if let createResult {
                return try createResult.get()
            }
            throw ShowdownLinkError15350.unavailable(nil)
        }

        func fetchShowdownLinkRound15350(roundCode: String, seatToken: String?) async throws -> ShowdownLinkRoundState15350 {
            recordedFetchArgs.append((roundCode, seatToken))
            if !fetchResults.isEmpty {
                let next = fetchResults.removeFirst()
                return try next.get()
            }
            throw ShowdownLinkError15350.notFound(nil)
        }

        func submitShowdownLinkEntry15350(roundCode: String, submission: ShowdownLinkEntrySubmission15350) async throws -> ShowdownLinkRoundState15350 {
            recordedSubmissions.append((roundCode, submission))
            if !submitResults.isEmpty {
                let next = submitResults.removeFirst()
                return try next.get()
            }
            throw ShowdownLinkError15350.unavailable(nil)
        }

        func createShowdownLinkRematch15350(roundCode: String, seatToken: String) async throws -> ShowdownLinkRematchResponse15350 {
            recordedRematchArgs.append((roundCode, seatToken))
            if let rematchResult {
                return try rematchResult.get()
            }
            throw ShowdownLinkError15350.unavailable(nil)
        }
    }

    private func makeIsolatedDefaults() -> (UserDefaults, String) {
        let suite = "ShowdownLink15350Tests-\(UUID().uuidString)"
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
                id: "fx-15350-\(idx + 1)",
                cardId: 500 + idx,
                prompt: prompts[idx],
                sub: "Made-up fixture \(idx + 1).",
                topic: topics[idx % topics.count],
                emoji: "🎯",
                answer: withAnswers ? answers[idx] : nil
            )
        }
    }

    private static func makeLocalBank(count: Int = 14) -> [RodeoCard14919] {
        let topics = RodeoTopic14919.allCases
        return (0..<count).map { idx in
            RodeoCard14919(
                id: "fx-local-\(idx + 1)",
                cardId: 800 + idx,
                marketId: 7000 + idx,
                outcomeId: 8000 + idx,
                topic: topics[idx % topics.count],
                prompt: "Synthetic card #\(idx + 1): River Owls reach the final?",
                sub: "Made-up series.",
                answer: 25 + ((idx * 9) % 65)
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
                submittedAt: "2026-12-11T14:00:00Z"
            )
        ]
        if seatCount >= 2 {
            seats.append(
                ShowdownLinkSeatView15350(
                    seatNumber: 2,
                    nickname: "Devon",
                    guesses: submitted ? devonGuesses : nil,
                    submittedAt: "2026-12-11T14:15:00Z"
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
            createdAt: "2026-12-11T14:00:00Z",
            expiresAt: "2026-12-18T14:00:00Z",
            seatCount: seats.count,
            seatsRemaining: max(0, 6 - seats.count),
            viewerSeat: viewerSeat,
            cards: makePublicCards(withAnswers: submitted),
            luckGuesses: submitted ? luckDraws : nil,
            seats: seats,
            result: result,
            rematchRoundCode: rematchRoundCode
        )
    }

    // MARK: - URL, Navigation, and Server Contract Tests

    func testOutgoingShareURLUses14758ParamsWithoutLeakingRoundCodeIntoItemID() {
        let url = ShowdownLinkURL15350.shareURL(roundCode: "roundXy123")
        let comps = URLComponents(url: url, resolvingAgainstBaseURL: false)
        XCTAssertEqual(comps?.scheme, "https")
        XCTAssertEqual(comps?.host, "www.bainluck.com")
        XCTAssertEqual(comps?.path, "/guess/showdown/r/roundXy123")
        let query = Dictionary(uniqueKeysWithValues: (comps?.queryItems ?? []).map { ($0.name, $0.value ?? "") })
        XCTAssertEqual(query["utm_source"], "share")
        XCTAssertEqual(query["utm_medium"], "native")
        XCTAssertEqual(query["utm_campaign"], "game")
        XCTAssertEqual(query["content_type"], "game")
        XCTAssertEqual(query["item_id"], "showdown")
        XCTAssertEqual(ShowdownLinkURL15350.roundCode(from: url), "roundXy123")
    }

    func testNavigationCoordinatorRoutesShowdownRoundURLAndShowdownRoot() throws {
        let nav = NavigationCoordinator()
        nav.dailyGameEnabledForTabRouting = true

        XCTAssertTrue(nav.handleURL(try XCTUnwrap(URL(string: "https://bainluck.com/guess/showdown/r/maraDevon1"))))
        XCTAssertEqual(nav.selectedTab, .play)
        XCTAssertEqual(nav.playDoorPath, [.showdownLink(roundCode: "maraDevon1")])

        XCTAssertTrue(nav.handleURL(try XCTUnwrap(URL(string: "bainluck://guess/showdown"))))
        XCTAssertEqual(nav.selectedTab, .play)
        XCTAssertEqual(nav.playDoorPath, [.showdown])

        XCTAssertEqual(ShowdownLinkURL15350.roundCode(from: try XCTUnwrap(URL(string: "https://bainluck.com/guess/showdown/r/bad!code"))), nil)
    }

    func testDecodesUnsubmittedAndSubmittedServerJSONPayloads() throws {
        let createJSON = """
        {
          "round_code": "demoRound12",
          "share_path": "/guess/showdown/r/demoRound12",
          "cards": [
            {"id": "srv-1", "card_id": 1, "prompt": "Card 1?", "sub": "Sub 1", "topic": "Sports", "emoji": "🏆"}
          ],
          "created_at": "2026-12-11T14:00:00Z",
          "expires_at": "2026-12-18T14:00:00Z"
        }
        """.data(using: .utf8)!

        let created = try JSONDecoder().decode(ShowdownLinkRoundCreateResponse15350.self, from: createJSON)
        XCTAssertEqual(created.roundCode, "demoRound12")
        XCTAssertEqual(created.sharePath, "/guess/showdown/r/demoRound12")
        XCTAssertNil(created.cards.first?.answer, "Create response must withhold answers (Call 273).")

        let unsubmittedJSON = """
        {
          "round_code": "demoRound12",
          "share_path": "/guess/showdown/r/demoRound12",
          "created_at": "2026-12-11T14:00:00Z",
          "expires_at": "2026-12-18T14:00:00Z",
          "seat_count": 1,
          "seats_remaining": 5,
          "cards": [
            {"id": "srv-1", "card_id": 1, "prompt": "Card 1?", "sub": "Sub 1", "topic": "Sports", "emoji": "🏆"}
          ],
          "seats": [
            {"seat_number": 1, "nickname": "Mara", "submitted_at": "2026-12-11T14:05:00Z"}
          ]
        }
        """.data(using: .utf8)!

        let unsubmitted = try JSONDecoder().decode(ShowdownLinkRoundState15350.self, from: unsubmittedJSON)
        XCTAssertNil(unsubmitted.viewerSeat)
        XCTAssertNil(unsubmitted.luckGuesses)
        XCTAssertNil(unsubmitted.result)
        XCTAssertNil(unsubmitted.seats.first?.guesses)

        let submittedJSON = """
        {
          "round_code": "demoRound12",
          "share_path": "/guess/showdown/r/demoRound12",
          "created_at": "2026-12-11T14:00:00Z",
          "expires_at": "2026-12-18T14:00:00Z",
          "seat_count": 2,
          "seats_remaining": 4,
          "viewer_seat": 1,
          "cards": [
            {"id": "srv-1", "card_id": 1, "prompt": "Card 1?", "sub": "Sub 1", "topic": "Sports", "emoji": "🏆", "answer": 42}
          ],
          "luck_guesses": [18],
          "seats": [
            {"seat_number": 1, "nickname": "Mara", "guesses": [40], "submitted_at": "2026-12-11T14:05:00Z"},
            {"seat_number": 2, "nickname": "Devon", "guesses": [43], "submitted_at": "2026-12-11T14:10:00Z"}
          ],
          "result": {
            "rankings": [
              {"seat_number": 2, "nickname": "Devon", "cards_won": 1, "total_miss": 1},
              {"seat_number": 1, "nickname": "Mara", "cards_won": 0, "total_miss": 2}
            ],
            "winner_seat_numbers": [2],
            "is_tie": false,
            "pure_luck": {"total_miss": 24}
          },
          "rematch_round_code": "childRound99"
        }
        """.data(using: .utf8)!

        let submitted = try JSONDecoder().decode(ShowdownLinkRoundState15350.self, from: submittedJSON)
        XCTAssertEqual(submitted.viewerSeat, 1)
        XCTAssertEqual(submitted.cards.first?.answer, 42)
        XCTAssertEqual(submitted.result?.winnerSeatNumbers, [2])
        XCTAssertEqual(submitted.rematchRoundCode, "childRound99")
    }

    func testCopyStringsContainNoLongDashes() {
        let samples = [
            ShowdownLinkCopy15350.navigationTitle,
            ShowdownLinkCopy15350.playAndSendLinkButton,
            ShowdownLinkCopy15350.playByLinkDescription,
            ShowdownLinkCopy15350.linkFallbackToLocalNote,
            ShowdownLinkCopy15350.linkProgressHint,
            ShowdownLinkCopy15350.invitedTitle,
            ShowdownLinkCopy15350.invitedSubtitle,
            ShowdownLinkCopy15350.makerLockedTitle,
            ShowdownLinkCopy15350.waitingForFriendTitle,
            ShowdownLinkCopy15350.waitingForFriendBody,
            ShowdownLinkCopy15350.sendToFriendButton,
            ShowdownLinkCopy15350.rematchButton,
            ShowdownLinkCopy15350.expiredMessage,
            ShowdownLinkCopy15350.notFoundMessage,
            ShowdownLinkCopy15350.roundFullMessage,
            ShowdownLinkCopy15350.shareMessage(roundCode: "demo123"),
        ]
        for text in samples {
            XCTAssertFalse(text.contains("\u{2014}"), "Long dash forbidden: \(text)")
            XCTAssertFalse(text.contains("\u{2013}"), "En dash forbidden: \(text)")
            XCTAssertFalse(text.isEmpty)
        }
    }

    // MARK: - Maker, Fallback, Replay, Friend, and Rematch Flows

    func testServerRefusalFallsBackToLocalShowdownWithNoShareButton() async {
        let (defaults, suite) = makeIsolatedDefaults()
        defer { defaults.removePersistentDomain(forName: suite) }
        let service = MockShowdownLinkService15350()
        service.createResult = .failure(ShowdownLinkError15350.rateLimited("Daily limit reached", retryAfterSeconds: 60))

        let vm = ShowdownViewModel14973(
            seenStore: ShowdownSeenStore14973(defaults: defaults),
            linkService: service,
            linkStore: ShowdownLinkStore15350(defaults: defaults),
            initialBank: Self.makeLocalBank()
        )
        await vm.startLinkRound()
        XCTAssertNil(vm.activeLinkRoundVM, "Refused creation must not open link share flow.")
        XCTAssertEqual(vm.phase, .guess)
        XCTAssertEqual(vm.linkFallbackNotice, ShowdownLinkCopy15350.linkFallbackToLocalNote)
    }

    func testMakerPrePersistsSeatTokenBeforeSubmitAndReusesExactTokenOnRetry() async {
        let (defaults, suite) = makeIsolatedDefaults()
        defer { defaults.removePersistentDomain(forName: suite) }
        let store = ShowdownLinkStore15350(defaults: defaults)
        let service = MockShowdownLinkService15350()
        let created = ShowdownLinkRoundCreateResponse15350(
            roundCode: "makerRound1",
            sharePath: "/guess/showdown/r/makerRound1",
            cards: Self.makePublicCards(withAnswers: false),
            createdAt: "2026-12-11T14:00:00Z",
            expiresAt: "2026-12-18T14:00:00Z"
        )
        let waitingState = Self.makeState(roundCode: "makerRound1", seatCount: 1, viewerSeat: 1)
        service.submitResults = [
            .failure(ShowdownLinkError15350.unavailable("Temporary failure")),
            .success(waitingState),
        ]

        let linkVM = ShowdownLinkRoundViewModel15350(
            preloadedCreation: created,
            initialNickname: "Mara",
            service: service,
            store: store
        )
        XCTAssertEqual(linkVM.phase, .playing)
        XCTAssertNil(linkVM.currentCard?.answer)

        for idx in 0..<(ShowdownRules14919.cardsPerRound - 1) {
            linkVM.setCurrentGuess(30 + idx)
            await linkVM.advanceOrSubmit()
        }
        XCTAssertEqual(linkVM.currentIndex, 9)
        linkVM.setCurrentGuess(65)
        await linkVM.advanceOrSubmit()

        // First attempt failed -> exact token was pre-saved and remains unsubmitted.
        XCTAssertNotNil(linkVM.submissionError)
        let persistedBeforeRetry = store.round(code: "makerRound1")
        XCTAssertEqual(persistedBeforeRetry?.hasSubmitted, false)

        await linkVM.submitGuesses()
        XCTAssertEqual(service.recordedSubmissions.count, 2)
        XCTAssertEqual(
            service.recordedSubmissions[0].submission.seatToken,
            service.recordedSubmissions[1].submission.seatToken
        )
        XCTAssertEqual(service.recordedSubmissions[1].submission.seatToken, persistedBeforeRetry?.seatToken)
        XCTAssertEqual(linkVM.phase, .result(waitingState))
        XCTAssertEqual(store.round(code: "makerRound1")?.hasSubmitted, true)
    }

    func testFriendOpensInvitePlaysTenSees743AResultAndStartsRematch() async {
        let (defaults, suite) = makeIsolatedDefaults()
        defer { defaults.removePersistentDomain(forName: suite) }
        let store = ShowdownLinkStore15350(defaults: defaults)
        let service = MockShowdownLinkService15350()

        let inviteState = Self.makeState(roundCode: "maraDevon1", seatCount: 1, viewerSeat: nil)
        let completedState = Self.makeState(roundCode: "maraDevon1", seatCount: 2, viewerSeat: 2)
        let rematchInvite = Self.makeState(roundCode: "rematchNine", seatCount: 0, viewerSeat: nil)
        service.fetchResults = [.success(inviteState), .success(rematchInvite)]
        service.submitResults = [.success(completedState)]
        service.rematchResult = .success(
            ShowdownLinkRematchResponse15350(
                roundCode: "rematchNine",
                sharePath: "/guess/showdown/r/rematchNine",
                parentRoundCode: "maraDevon1",
                createdAt: "2026-12-11T14:20:00Z",
                expiresAt: "2026-12-18T14:20:00Z"
            )
        )

        let friendVM = ShowdownLinkRoundViewModel15350(
            roundCode: "maraDevon1",
            initialNickname: "Devon",
            service: service,
            store: store
        )
        await friendVM.loadIfNeeded()
        XCTAssertEqual(friendVM.phase, .inviteLanding)
        XCTAssertEqual(friendVM.finishedSeatNames, ["Mara"])
        // #15350 + #15315 step 7: two-player pre-play starting chances are symmetric.
        let chances = friendVM.twoPlayerStartingChances ?? []
        XCTAssertEqual(chances.count, 3)
        XCTAssertEqual(chances[0].percent, chances[1].percent)

        friendVM.beginInvitePlay()
        XCTAssertEqual(friendVM.phase, .playing)
        for _ in 0..<ShowdownRules14919.cardsPerRound {
            await friendVM.advanceOrSubmit()
        }
        XCTAssertEqual(friendVM.phase, .result(completedState))

        await friendVM.startRematch()
        XCTAssertEqual(friendVM.roundCode, "rematchNine")
        XCTAssertEqual(friendVM.phase, .inviteLanding)
        XCTAssertEqual(service.recordedRematchArgs.first?.roundCode, "maraDevon1")
    }

    func testReturningSenderSeesWaitingThenRefreshesToTwoPlayerResult() async {
        let (defaults, suite) = makeIsolatedDefaults()
        defer { defaults.removePersistentDomain(forName: suite) }
        let store = ShowdownLinkStore15350(defaults: defaults)
        let returningCred = "mara-\(UUID().uuidString)"
        store.save(
            ShowdownLinkSavedRound15350(
                roundCode: "maraDevon1",
                sharePath: "/guess/showdown/r/maraDevon1",
                createKey: "ck-1",
                seatToken: returningCred,
                hasSubmitted: true,
                nickname: "Mara",
                cards: Self.makePublicCards(withAnswers: true),
                draftGuesses: Array(repeating: 50, count: 10),
                draftIndex: 9,
                createdAt: "2026-12-11T14:00:00Z",
                expiresAt: "2026-12-18T14:00:00Z",
                lastKnownSeatCount: 1,
                lastKnownSeatNames: ["Mara"]
            )
        )

        let service = MockShowdownLinkService15350()
        let waitingState = Self.makeState(roundCode: "maraDevon1", seatCount: 1, viewerSeat: 1)
        let bothPlayedState = Self.makeState(roundCode: "maraDevon1", seatCount: 2, viewerSeat: 1)
        service.fetchResults = [.success(waitingState), .success(bothPlayedState)]

        let returningVM = ShowdownLinkRoundViewModel15350(
            roundCode: "maraDevon1",
            service: service,
            store: store
        )
        await returningVM.loadIfNeeded()
        XCTAssertEqual(service.recordedFetchArgs.first?.seatToken, returningCred)
        XCTAssertEqual(returningVM.phase, .result(waitingState))

        await returningVM.refreshResult()
        XCTAssertEqual(returningVM.phase, .result(bothPlayedState))
    }

    func testExpiredAndUnknownRoundShowPlainErrors() async {
        let (defaults, suite) = makeIsolatedDefaults()
        defer { defaults.removePersistentDomain(forName: suite) }
        let service = MockShowdownLinkService15350()
        service.fetchResults = [
            .failure(ShowdownLinkError15350.expired(nil)),
            .failure(ShowdownLinkError15350.notFound(nil)),
        ]

        let vm = ShowdownLinkRoundViewModel15350(
            roundCode: "oldRound7d",
            service: service,
            store: ShowdownLinkStore15350(defaults: defaults)
        )
        await vm.loadIfNeeded()
        XCTAssertEqual(vm.phase, .failed(ShowdownLinkCopy15350.expiredMessage))

        await vm.loadRound(roundCode: "missingCode")
        XCTAssertEqual(vm.phase, .failed(ShowdownLinkCopy15350.notFoundMessage))
    }

    // MARK: - Checker Findings 1–5 Guards

    func testFinding1PureLuckWinsLinkedRoundWhenClosestAndAppearsInStandings() {
        let answers = [35, 61, 48, 62, 74, 26, 55, 80, 22, 66]
        let maraGuesses = answers.map { $0 + 8 }
        let state = ShowdownLinkRoundState15350(
            roundCode: "luckWins1",
            sharePath: "/guess/showdown/r/luckWins1",
            createdAt: "2026-12-11T14:00:00Z",
            expiresAt: "2026-12-18T14:00:00Z",
            seatCount: 1,
            seatsRemaining: 5,
            viewerSeat: 1,
            cards: Self.makePublicCards(withAnswers: true),
            luckGuesses: answers,
            seats: [
                ShowdownLinkSeatView15350(
                    seatNumber: 1,
                    nickname: "Mara",
                    guesses: maraGuesses,
                    submittedAt: "2026-12-11T14:05:00Z"
                )
            ],
            result: ShowdownLinkResult15350(
                rankings: [
                    ShowdownLinkRankingRow15350(seatNumber: 1, nickname: "Mara", cardsWon: 10, totalMiss: 80)
                ],
                winnerSeatNumbers: [1],
                isTie: false,
                pureLuck: ShowdownLinkPureLuckSummary15350(totalMiss: 0)
            ),
            rematchRoundCode: nil
        )

        let eval = ShowdownLinkRoundViewModel15350.evaluateStandings(for: state)
        XCTAssertEqual(eval.rows.first?.isLuck, true)
        XCTAssertEqual(eval.rows.first?.cardsWon, 10)
        XCTAssertEqual(eval.rows.first?.totalMiss, 0)
        XCTAssertEqual(eval.rows.last?.displayName, "Mara")
        XCTAssertEqual(eval.rows.last?.cardsWon, 0)
        XCTAssertEqual(eval.headline, "\(ShowdownRules14919.pureLuck) wins with 10 of 10 cards")
        XCTAssertNotNil(eval.pureLuckWonMostCardsNote)
        XCTAssertEqual(eval.bestPersonLine, "Best person: Mara (0 cards, miss 80)")
    }

    func testFinding2ReopeningPlayedRematchKeepsChildTokenNotParentToken() async {
        let (defaults, suite) = makeIsolatedDefaults()
        defer { defaults.removePersistentDomain(forName: suite) }
        let store = ShowdownLinkStore15350(defaults: defaults)

        let parentCred = "parent-\(UUID().uuidString)"
        let childCred = "child-\(UUID().uuidString)"
        store.save(
            ShowdownLinkSavedRound15350(
                roundCode: "parentR1",
                sharePath: "/guess/showdown/r/parentR1",
                createKey: "ck-parent",
                seatToken: parentCred,
                hasSubmitted: true,
                nickname: "Mara",
                cards: Self.makePublicCards(withAnswers: true),
                draftGuesses: Array(repeating: 50, count: 10),
                draftIndex: 9,
                createdAt: "2026-12-11T14:00:00Z",
                expiresAt: "2026-12-18T14:00:00Z",
                lastKnownSeatCount: 2,
                lastKnownSeatNames: ["Mara", "Devon"]
            )
        )
        store.save(
            ShowdownLinkSavedRound15350(
                roundCode: "childR2",
                sharePath: "/guess/showdown/r/childR2",
                createKey: "ck-child",
                seatToken: childCred,
                hasSubmitted: true,
                nickname: "Mara",
                cards: Self.makePublicCards(withAnswers: true),
                draftGuesses: Array(repeating: 45, count: 10),
                draftIndex: 9,
                createdAt: "2026-12-11T14:15:00Z",
                expiresAt: "2026-12-18T14:15:00Z",
                lastKnownSeatCount: 2,
                lastKnownSeatNames: ["Mara", "Devon"]
            )
        )

        let service = MockShowdownLinkService15350()
        let parentDone = Self.makeState(roundCode: "parentR1", seatCount: 2, viewerSeat: 1, rematchRoundCode: "childR2")
        let childDone = Self.makeState(roundCode: "childR2", seatCount: 2, viewerSeat: 1, rematchRoundCode: nil)
        service.fetchResults = [.success(parentDone), .success(childDone)]

        let vm = ShowdownLinkRoundViewModel15350(roundCode: "parentR1", service: service, store: store)
        await vm.loadIfNeeded()
        XCTAssertEqual(service.recordedFetchArgs.first?.seatToken, parentCred)

        await vm.startRematch()
        XCTAssertEqual(service.recordedFetchArgs.last?.roundCode, "childR2")
        XCTAssertEqual(service.recordedFetchArgs.last?.seatToken, childCred)
        XCTAssertEqual(store.round(code: "childR2")?.seatToken, childCred)
        XCTAssertEqual(store.round(code: "parentR1")?.seatToken, parentCred)
    }

    func testFinding3LostSubmitReplyRecoversCommittedResultEvenWhenFull() async {
        let (defaults, suite) = makeIsolatedDefaults()
        defer { defaults.removePersistentDomain(forName: suite) }
        let store = ShowdownLinkStore15350(defaults: defaults)
        let pendingCred = "devon-pending-\(UUID().uuidString)"

        store.save(
            ShowdownLinkSavedRound15350(
                roundCode: "fullRound6",
                sharePath: "/guess/showdown/r/fullRound6",
                createKey: "ck-full",
                seatToken: pendingCred,
                hasSubmitted: false,
                nickname: "Devon",
                cards: Self.makePublicCards(withAnswers: false),
                draftGuesses: Array(repeating: 55, count: 10),
                draftIndex: 9,
                createdAt: "2026-12-11T14:00:00Z",
                expiresAt: "2026-12-18T14:00:00Z",
                lastKnownSeatCount: 5,
                lastKnownSeatNames: ["Mara", "Alex", "Sam", "Jo", "Kay"]
            )
        )

        let recoveredState = ShowdownLinkRoundState15350(
            roundCode: "fullRound6",
            sharePath: "/guess/showdown/r/fullRound6",
            createdAt: "2026-12-11T14:00:00Z",
            expiresAt: "2026-12-18T14:00:00Z",
            seatCount: 6,
            seatsRemaining: 0,
            viewerSeat: 6,
            cards: Self.makePublicCards(withAnswers: true),
            luckGuesses: [15, 92, 12, 88, 14, 91, 10, 12, 85, 11],
            seats: [
                ShowdownLinkSeatView15350(seatNumber: 1, nickname: "Mara", guesses: Array(repeating: 40, count: 10), submittedAt: "2026-12-11T14:01:00Z"),
                ShowdownLinkSeatView15350(seatNumber: 6, nickname: "Devon", guesses: Array(repeating: 55, count: 10), submittedAt: "2026-12-11T14:12:00Z"),
            ],
            result: ShowdownLinkResult15350(
                rankings: [
                    ShowdownLinkRankingRow15350(seatNumber: 6, nickname: "Devon", cardsWon: 6, totalMiss: 90),
                    ShowdownLinkRankingRow15350(seatNumber: 1, nickname: "Mara", cardsWon: 4, totalMiss: 140),
                ],
                winnerSeatNumbers: [6],
                isTie: false,
                pureLuck: ShowdownLinkPureLuckSummary15350(totalMiss: 416)
            ),
            rematchRoundCode: nil
        )

        let service = MockShowdownLinkService15350()
        service.fetchResults = [.success(recoveredState)]

        let vm = ShowdownLinkRoundViewModel15350(roundCode: "fullRound6", service: service, store: store)
        await vm.loadIfNeeded()
        XCTAssertEqual(service.recordedFetchArgs.first?.seatToken, pendingCred)
        XCTAssertEqual(vm.phase, .result(recoveredState))
        XCTAssertEqual(store.round(code: "fullRound6")?.hasSubmitted, true)
    }

    func testFinding4DuplicateSeatNamesIncludeSeatNumbersAcrossInviteAndResult() async {
        let answers = [35, 61, 48, 62, 74, 26, 55, 80, 22, 66]
        let sam1 = ShowdownLinkSeatView15350(seatNumber: 1, nickname: "Sam", guesses: answers, submittedAt: "2026-12-11T14:00:00Z")
        let sam2 = ShowdownLinkSeatView15350(seatNumber: 2, nickname: "Sam", guesses: answers.map { $0 + 4 }, submittedAt: "2026-12-11T14:05:00Z")
        let jordan = ShowdownLinkSeatView15350(seatNumber: 3, nickname: "Jordan", guesses: answers.map { $0 + 8 }, submittedAt: "2026-12-11T14:10:00Z")

        let state = ShowdownLinkRoundState15350(
            roundCode: "dupNames3",
            sharePath: "/guess/showdown/r/dupNames3",
            createdAt: "2026-12-11T14:00:00Z",
            expiresAt: "2026-12-18T14:00:00Z",
            seatCount: 3,
            seatsRemaining: 3,
            viewerSeat: 3,
            cards: Self.makePublicCards(withAnswers: true),
            luckGuesses: answers.map { max(0, $0 - 20) },
            seats: [sam1, sam2, jordan],
            result: nil,
            rematchRoundCode: nil
        )

        let eval = ShowdownLinkRoundViewModel15350.evaluateStandings(for: state)
        XCTAssertEqual(eval.displayNameBySeatNumber[1], "Sam (Seat 1)")
        XCTAssertEqual(eval.displayNameBySeatNumber[2], "Sam (Seat 2)")
        XCTAssertEqual(eval.displayNameBySeatNumber[3], "Jordan")
        XCTAssertTrue(eval.rows.contains { $0.displayName == "Sam (Seat 1)" })
        XCTAssertTrue(eval.rows.contains { $0.displayName == "Sam (Seat 2)" })
        XCTAssertEqual(eval.headline, "Sam (Seat 1) wins with 10 of 10 cards")
    }

    func testFinding5DraftRoundSaysContinuePlayingUntilMakerSubmits() {
        var record = ShowdownLinkSavedRound15350(
            roundCode: "draft1",
            sharePath: "/guess/showdown/r/draft1",
            createKey: "ck-draft",
            seatToken: "draft-\(UUID().uuidString)",
            hasSubmitted: false,
            nickname: "Mara",
            cards: Self.makePublicCards(withAnswers: false),
            draftGuesses: Array(repeating: 50, count: 10),
            draftIndex: 2,
            createdAt: "2026-12-11T14:00:00Z",
            expiresAt: "2026-12-18T14:00:00Z",
            lastKnownSeatCount: 0,
            lastKnownSeatNames: []
        )
        XCTAssertEqual(ShowdownLinkCopy15350.savedRoundStatusTag(record), ShowdownLinkCopy15350.continuePlayingStatusTag)

        record.hasSubmitted = true
        record.lastKnownSeatCount = 1
        XCTAssertEqual(ShowdownLinkCopy15350.savedRoundStatusTag(record), ShowdownLinkCopy15350.waitingStatusTag)

        record.lastKnownSeatCount = 2
        XCTAssertEqual(ShowdownLinkCopy15350.savedRoundStatusTag(record), ShowdownLinkCopy15350.playedCountTag(2))
    }

    // MARK: - 390pt Step 6 Renders (Send, Friend's First Screen, Waiting, Both Results)

    #if os(iOS)
    private func renderExportDir() -> URL? {
        let raw = ProcessInfo.processInfo.environment["EXPORT_15350_DIR"]
            ?? ProcessInfo.processInfo.environment["TEST_RUNNER_EXPORT_15350_DIR"]
        guard let raw, !raw.isEmpty else { return nil }
        let url = URL(fileURLWithPath: raw, isDirectory: true)
        try? FileManager.default.createDirectory(at: url, withIntermediateDirectories: true)
        return url
    }

    private func renderLinkScreen(
        _ vm: ShowdownLinkRoundViewModel15350,
        fileName: String,
        dynamicType: DynamicTypeSize = .large,
        height: CGFloat = 844
    ) throws -> (image: UIImage, ocr: String) {
        DailyGameAXTreeCall227.ensureAutomationEnabled()
        let bounds = CGRect(x: 0, y: 0, width: 390, height: height)
        let view = NavigationStack {
            ShowdownLinkRoundView15350(viewModel: vm, ratingDay: "2026-12-11")
        }
        .frame(width: 390, height: height, alignment: .top)
        .background(DS.surface)
        .environment(\.colorScheme, .light)
        .environment(\.horizontalSizeClass, .compact)

        let host = hostForMeasurement(view, at: dynamicType)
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
        RunLoop.main.run(until: Date().addingTimeInterval(0.08))

        let renderer = UIGraphicsImageRenderer(size: bounds.size)
        let image = renderer.image { _ in
            host.view.drawHierarchy(in: bounds, afterScreenUpdates: true)
        }

        if let dir = renderExportDir(), let png = image.pngData() {
            try? png.write(to: dir.appendingPathComponent(fileName))
        }

        let ocr = try recognizeOCRText(in: image)
        return (image, ocr)
    }

    private func recognizeOCRText(in image: UIImage) throws -> String {
        guard let cgImage = image.cgImage else { return "" }
        let request = VNRecognizeTextRequest()
        request.recognitionLevel = .accurate
        request.usesLanguageCorrection = false
        let handler = VNImageRequestHandler(cgImage: cgImage, options: [:])
        try handler.perform([request])
        return (request.results ?? [])
            .compactMap { $0.topCandidates(1).first?.string }
            .joined(separator: "\n")
    }

    func testStep6PicturesAt390WidthRenderSendInviteWaitingAndBothResultsCleanly() throws {
        let (defaults, suite) = makeIsolatedDefaults()
        defer { defaults.removePersistentDomain(forName: suite) }
        let store = ShowdownLinkStore15350(defaults: defaults)

        // 1. Send / Waiting screen (Maker "Mara", 1 seat submitted)
        let sendService = MockShowdownLinkService15350()
        let waitingState = Self.makeState(roundCode: "maraDevon1", seatCount: 1, viewerSeat: 1)
        sendService.fetchResults = [.success(waitingState)]
        let sendVM = ShowdownLinkRoundViewModel15350(
            roundCode: "maraDevon1",
            initialNickname: "Mara",
            service: sendService,
            store: store
        )
        let waitingSeed = expectation(description: "wait state loaded")
        Task { @MainActor in
            store.save(
                ShowdownLinkSavedRound15350(
                    roundCode: "maraDevon1",
                    sharePath: "/guess/showdown/r/maraDevon1",
                    createKey: "ck-wait",
                    seatToken: "mara-wait-\(UUID().uuidString)",
                    hasSubmitted: true,
                    nickname: "Mara",
                    cards: Self.makePublicCards(withAnswers: true),
                    draftGuesses: Array(repeating: 50, count: 10),
                    draftIndex: 9,
                    createdAt: "2026-12-11T14:00:00Z",
                    expiresAt: "2026-12-18T14:00:00Z",
                    lastKnownSeatCount: 1,
                    lastKnownSeatNames: ["Mara"]
                )
            )
            await sendVM.loadIfNeeded()
            waitingSeed.fulfill()
        }
        wait(for: [waitingSeed], timeout: 3.0)

        let sendShot = try renderLinkScreen(sendVM, fileName: "15350-send-waiting-390.png")
        XCTAssertTrue(sendShot.ocr.contains("Waiting for a friend to play"), sendShot.ocr)
        XCTAssertTrue(sendShot.ocr.contains("Send to a friend"), sendShot.ocr)

        // 2. Friend's first screen (unsubmitted invite landing)
        let friendStoreDefaults = makeIsolatedDefaults()
        defer { friendStoreDefaults.0.removePersistentDomain(forName: friendStoreDefaults.1) }
        let friendStore = ShowdownLinkStore15350(defaults: friendStoreDefaults.0)
        let inviteService = MockShowdownLinkService15350()
        inviteService.fetchResults = [.success(Self.makeState(roundCode: "maraDevon1", seatCount: 1, viewerSeat: nil))]
        let inviteVM = ShowdownLinkRoundViewModel15350(
            roundCode: "maraDevon1",
            initialNickname: "Devon",
            service: inviteService,
            store: friendStore
        )
        let inviteSeed = expectation(description: "invite state loaded")
        Task { @MainActor in
            await inviteVM.loadIfNeeded()
            inviteSeed.fulfill()
        }
        wait(for: [inviteSeed], timeout: 3.0)

        let inviteShot = try renderLinkScreen(inviteVM, fileName: "15350-friend-first-390.png")
        XCTAssertTrue(inviteShot.ocr.contains("invited to Showdown"), inviteShot.ocr)
        XCTAssertTrue(inviteShot.ocr.contains("Mara"), inviteShot.ocr)
        XCTAssertTrue(inviteShot.ocr.contains("Play these ten cards"), inviteShot.ocr)

        // 3. Result on Maker's side (viewer_seat = 1)
        let makerResultService = MockShowdownLinkService15350()
        makerResultService.fetchResults = [.success(Self.makeState(roundCode: "maraDevon1", seatCount: 2, viewerSeat: 1))]
        let makerResultVM = ShowdownLinkRoundViewModel15350(
            roundCode: "maraDevon1",
            initialNickname: "Mara",
            service: makerResultService,
            store: store
        )
        let makerResultSeed = expectation(description: "maker result loaded")
        Task { @MainActor in
            await makerResultVM.loadIfNeeded()
            makerResultSeed.fulfill()
        }
        wait(for: [makerResultSeed], timeout: 3.0)

        let makerShot = try renderLinkScreen(makerResultVM, fileName: "15350-result-maker-390.png")
        let normalizedMakerOCR = makerShot.ocr
            .components(separatedBy: .whitespacesAndNewlines)
            .filter { !$0.isEmpty }
            .joined(separator: " ")
        XCTAssertTrue(normalizedMakerOCR.contains("Devon wins with 8 of 10 cards"), makerShot.ocr)
        XCTAssertTrue(makerShot.ocr.contains("won"), makerShot.ocr)
        XCTAssertTrue(makerShot.ocr.contains("Smaller miss is better: closest wins each card"), makerShot.ocr)
        XCTAssertTrue(makerShot.ocr.contains("Rematch"), makerShot.ocr)

        // 4. Result on Friend's side (viewer_seat = 2) + AX5 readability check
        let friendResultService = MockShowdownLinkService15350()
        let friendResultState = Self.makeState(roundCode: "maraDevon1", seatCount: 2, viewerSeat: 2)
        friendStore.save(
            ShowdownLinkSavedRound15350(
                roundCode: "maraDevon1",
                sharePath: "/guess/showdown/r/maraDevon1",
                createKey: "ck-devon",
                seatToken: "devon-render-\(UUID().uuidString)",
                hasSubmitted: true,
                nickname: "Devon",
                cards: Self.makePublicCards(withAnswers: true),
                draftGuesses: Array(repeating: 50, count: 10),
                draftIndex: 9,
                createdAt: "2026-12-11T14:00:00Z",
                expiresAt: "2026-12-18T14:00:00Z",
                lastKnownSeatCount: 2,
                lastKnownSeatNames: ["Mara", "Devon"]
            )
        )
        friendResultService.fetchResults = [.success(friendResultState)]
        let friendResultVM = ShowdownLinkRoundViewModel15350(
            roundCode: "maraDevon1",
            initialNickname: "Devon",
            service: friendResultService,
            store: friendStore
        )
        let friendResultSeed = expectation(description: "friend result loaded")
        Task { @MainActor in
            await friendResultVM.loadIfNeeded()
            friendResultSeed.fulfill()
        }
        wait(for: [friendResultSeed], timeout: 3.0)

        let friendShot = try renderLinkScreen(friendResultVM, fileName: "15350-result-friend-390.png")
        XCTAssertTrue(friendShot.ocr.contains("Devon"), friendShot.ocr)
        XCTAssertTrue(friendShot.ocr.contains("Mara"), friendShot.ocr)
        XCTAssertTrue(friendShot.ocr.contains("Rematch"), friendShot.ocr)

        let ax5Shot = try renderLinkScreen(
            friendResultVM,
            fileName: "15350-result-friend-ax5-390.png",
            dynamicType: .accessibility5,
            height: 980
        )
        XCTAssertTrue(ax5Shot.ocr.contains("Devon"), ax5Shot.ocr)
    }
    #endif

    func testItem7RefusesPlayableLinkRoundContainingCardWithoutWords15868() async {
        let (defaults, suite) = makeIsolatedDefaults()
        defer { defaults.removePersistentDomain(forName: suite) }
        let store = ShowdownLinkStore15350(defaults: defaults)
        var cards = Self.makePublicCards(withAnswers: false)
        cards[4] = ShowdownLinkPublicCard15350(
            id: "fx-bad",
            cardId: 599,
            prompt: "<empty>",
            sub: "TBD",
            topic: "Sports",
            emoji: "🎯",
            answer: nil
        )
        let creation = ShowdownLinkRoundCreateResponse15350(
            roundCode: "badCard1",
            sharePath: "/guess/showdown/r/badCard1",
            cards: cards,
            createdAt: "2026-12-15T10:00:00Z",
            expiresAt: "2026-12-22T10:00:00Z"
        )
        let vm = ShowdownLinkRoundViewModel15350(
            preloadedCreation: creation,
            initialNickname: "Maya",
            store: store
        )
        XCTAssertEqual(vm.phase, .failed(ShowdownLinkCopy15350.unavailableMessage))
        XCTAssertTrue(vm.cards.isEmpty)
    }

    // MARK: - Call 466 (#16275): Warm-App Showdown Link Swap & Late Response Guard

    private final class ControlledShowdownLinkService16275: ShowdownLinkRoundServiceProtocol15350, @unchecked Sendable {
        private let lock = NSLock()
        private var responses: [String: Result<ShowdownLinkRoundState15350, Error>] = [:]
        private var responseQueues: [String: [Result<ShowdownLinkRoundState15350, Error>]] = [:]
        private var heldCodes: Set<String> = []
        private var continuations: [String: CheckedContinuation<ShowdownLinkRoundState15350, Error>] = [:]
        private var requestedCodesStorage: [String] = []
        private var holdWaiters: [String: [CheckedContinuation<Void, Never>]] = [:]

        var requestedCodes: [String] {
            lock.lock()
            defer { lock.unlock() }
            return requestedCodesStorage
        }

        func setResponse(_ result: Result<ShowdownLinkRoundState15350, Error>, for roundCode: String) {
            lock.lock()
            responses[roundCode] = result
            lock.unlock()
        }

        func enqueueResponses(_ results: [Result<ShowdownLinkRoundState15350, Error>], for roundCode: String) {
            lock.lock()
            responseQueues[roundCode] = results
            lock.unlock()
        }

        func hold(roundCode: String) {
            lock.lock()
            heldCodes.insert(roundCode)
            lock.unlock()
        }

        func waitUntilHeld(roundCode: String) async {
            await withCheckedContinuation { continuation in
                lock.lock()
                if continuations[roundCode] != nil {
                    lock.unlock()
                    continuation.resume()
                    return
                }
                holdWaiters[roundCode, default: []].append(continuation)
                lock.unlock()
            }
        }

        func release(roundCode: String, with result: Result<ShowdownLinkRoundState15350, Error>) {
            lock.lock()
            heldCodes.remove(roundCode)
            let continuation = continuations.removeValue(forKey: roundCode)
            lock.unlock()
            continuation?.resume(with: result)
        }

        func createShowdownLinkRound15350(createKey: String) async throws -> ShowdownLinkRoundCreateResponse15350 {
            throw ShowdownLinkError15350.unavailable(nil)
        }

        func fetchShowdownLinkRound15350(roundCode: String, seatToken: String?) async throws -> ShowdownLinkRoundState15350 {
            lock.lock()
            requestedCodesStorage.append(roundCode)
            if heldCodes.contains(roundCode) {
                return try await withCheckedThrowingContinuation { continuation in
                    continuations[roundCode] = continuation
                    let waiters = holdWaiters.removeValue(forKey: roundCode) ?? []
                    lock.unlock()
                    for waiter in waiters {
                        waiter.resume()
                    }
                }
            }
            if var queue = responseQueues[roundCode], !queue.isEmpty {
                let next = queue.removeFirst()
                responseQueues[roundCode] = queue
                lock.unlock()
                return try next.get()
            }
            let result = responses[roundCode]
            lock.unlock()
            if let result {
                return try result.get()
            }
            throw ShowdownLinkError15350.notFound(nil)
        }

        func submitShowdownLinkEntry15350(roundCode: String, submission: ShowdownLinkEntrySubmission15350) async throws -> ShowdownLinkRoundState15350 {
            throw ShowdownLinkError15350.unavailable(nil)
        }

        func createShowdownLinkRematch15350(roundCode: String, seatToken: String) async throws -> ShowdownLinkRematchResponse15350 {
            throw ShowdownLinkError15350.unavailable(nil)
        }
    }

    private static func makeInviteState(roundCode: String, makerName: String) -> ShowdownLinkRoundState15350 {
        ShowdownLinkRoundState15350(
            roundCode: roundCode,
            sharePath: "/guess/showdown/r/\(roundCode)",
            createdAt: "2026-12-19T12:00:00Z",
            expiresAt: "2026-12-26T12:00:00Z",
            seatCount: 1,
            seatsRemaining: 5,
            viewerSeat: nil,
            cards: makePublicCards(withAnswers: false),
            luckGuesses: nil,
            seats: [
                ShowdownLinkSeatView15350(
                    seatNumber: 1,
                    nickname: makerName,
                    guesses: nil,
                    submittedAt: "2026-12-19T12:05:00Z"
                )
            ],
            result: nil,
            rematchRoundCode: nil
        )
    }

    private static func makeWaitingMakerState(roundCode: String, makerName: String) -> ShowdownLinkRoundState15350 {
        let guesses = [35, 60, 45, 65, 70, 30, 50, 75, 25, 65]
        let luckDraws = [15, 92, 12, 88, 14, 91, 10, 12, 85, 11]
        return ShowdownLinkRoundState15350(
            roundCode: roundCode,
            sharePath: "/guess/showdown/r/\(roundCode)",
            createdAt: "2026-12-19T12:00:00Z",
            expiresAt: "2026-12-26T12:00:00Z",
            seatCount: 1,
            seatsRemaining: 5,
            viewerSeat: 1,
            cards: makePublicCards(withAnswers: true),
            luckGuesses: luckDraws,
            seats: [
                ShowdownLinkSeatView15350(
                    seatNumber: 1,
                    nickname: makerName,
                    guesses: guesses,
                    submittedAt: "2026-12-19T12:05:00Z"
                )
            ],
            result: ShowdownLinkResult15350(
                rankings: [
                    ShowdownLinkRankingRow15350(seatNumber: 1, nickname: makerName, cardsWon: 10, totalMiss: 29)
                ],
                winnerSeatNumbers: [1],
                isTie: false,
                pureLuck: ShowdownLinkPureLuckSummary15350(totalMiss: 469)
            ),
            rematchRoundCode: nil
        )
    }

    func testLoadRoundIgnoresLateResponseFromSupersededRound() async {
        let (defaults, suite) = makeIsolatedDefaults()
        defer { defaults.removePersistentDomain(forName: suite) }
        let store = ShowdownLinkStore15350(defaults: defaults)
        let service = ControlledShowdownLinkService16275()
        service.hold(roundCode: "roundSlow1")
        service.setResponse(.success(Self.makeInviteState(roundCode: "roundFast2", makerName: "Devon")), for: "roundFast2")

        let vm = ShowdownLinkRoundViewModel15350(roundCode: "roundSlow1", service: service, store: store)
        let slowTask = Task {
            await vm.loadRound(roundCode: "roundSlow1")
        }
        await service.waitUntilHeld(roundCode: "roundSlow1")

        await vm.loadRound(roundCode: "roundFast2")
        XCTAssertEqual(vm.roundCode, "roundFast2")
        XCTAssertEqual(vm.finishedSeatNames, ["Devon"])

        service.release(roundCode: "roundSlow1", with: .success(Self.makeInviteState(roundCode: "roundSlow1", makerName: "Mara")))
        await slowTask.value

        XCTAssertEqual(vm.roundCode, "roundFast2")
        XCTAssertEqual(vm.finishedSeatNames, ["Devon"])
        XCTAssertEqual(vm.phase, .inviteLanding)
    }

    #if os(iOS)
    private struct WarmPlayDoorHost16275: View {
        @ObservedObject var coordinator: NavigationCoordinator
        let service: any ShowdownLinkRoundServiceProtocol15350
        let onShareOpened: ((String) -> Void)?

        var body: some View {
            NavigationStack(path: $coordinator.playDoorPath) {
                PlayDoorView14973(
                    isPlayedToday: false,
                    isSignedIn: false,
                    showdownLinkService: service,
                    showdownLinkShareObserver: onShareOpened,
                    dailyDestination: { Text("Daily") },
                    rodeoDestination: { Text("Rodeo") },
                    showdownDestination: { Text("Showdown") }
                )
            }
        }
    }

    private func pumpRunLoop(until predicate: () -> Bool, timeout: TimeInterval = 4.0) {
        let deadline = Date().addingTimeInterval(timeout)
        while Date() < deadline {
            if predicate() { return }
            RunLoop.main.run(until: Date().addingTimeInterval(0.05))
        }
    }

    private func makeWarmPlayDoorWindow(
        coordinator: NavigationCoordinator,
        service: any ShowdownLinkRoundServiceProtocol15350,
        onShareOpened: ((String) -> Void)? = nil
    ) -> (UIWindow, UIViewController) {
        DailyGameAXTreeCall227.ensureAutomationEnabled()
        let bounds = CGRect(x: 0, y: 0, width: 390, height: 844)
        let host = hostForMeasurement(
            WarmPlayDoorHost16275(
                coordinator: coordinator,
                service: service,
                onShareOpened: onShareOpened
            ),
            at: .large
        )
        host.overrideUserInterfaceStyle = .light
        let scene = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first
        let window = scene.map { UIWindow(windowScene: $0) } ?? UIWindow(frame: bounds)
        window.frame = bounds
        window.overrideUserInterfaceStyle = .light
        window.rootViewController = host
        window.isHidden = false
        window.makeKeyAndVisible()
        host.view.setNeedsLayout()
        host.view.layoutIfNeeded()
        RunLoop.main.run(until: Date().addingTimeInterval(0.1))
        return (window, host)
    }

    func testWarmAppShowdownLinkSwapDisplaysSecondRoundAndClearsFirst() {
        let service = ControlledShowdownLinkService16275()
        service.setResponse(.success(Self.makeInviteState(roundCode: "roundAlpha1", makerName: "Mara")), for: "roundAlpha1")
        service.setResponse(.success(Self.makeInviteState(roundCode: "roundBeta2", makerName: "Devon")), for: "roundBeta2")

        let coordinator = NavigationCoordinator()
        coordinator.dailyGameEnabledForTabRouting = true
        let (window, host) = makeWarmPlayDoorWindow(coordinator: coordinator, service: service)
        defer {
            window.isHidden = true
            window.rootViewController = nil
        }

        XCTAssertTrue(coordinator.handleURL(URL(string: "https://bainluck.com/guess/showdown/r/roundAlpha1")!))
        pumpRunLoop { DailyGameAXTreeCall227.strings(in: host).contains { $0.contains("Mara") } }
        let firstStrings = DailyGameAXTreeCall227.strings(in: host)
        XCTAssertTrue(firstStrings.contains { $0.contains("Mara") }, "Round Alpha (Mara) did not display: \(firstStrings)")

        XCTAssertTrue(coordinator.handleURL(URL(string: "https://bainluck.com/guess/showdown/r/roundBeta2")!))
        pumpRunLoop {
            let strings = DailyGameAXTreeCall227.strings(in: host)
            return strings.contains { $0.contains("Devon") } && !strings.contains { $0.contains("Mara") }
        }
        let secondStrings = DailyGameAXTreeCall227.strings(in: host)
        XCTAssertTrue(secondStrings.contains { $0.contains("Devon") }, "Round Beta (Devon) did not display: \(secondStrings)")
        XCTAssertFalse(secondStrings.contains { $0.contains("Mara") }, "Stale Round Alpha (Mara) remained displayed: \(secondStrings)")
        XCTAssertTrue(service.requestedCodes.contains("roundAlpha1"))
        XCTAssertTrue(service.requestedCodes.contains("roundBeta2"))
    }

    func testWarmAppShowdownLinkLateFirstResponseDoesNotReplaceSecondRound() {
        let service = ControlledShowdownLinkService16275()
        service.hold(roundCode: "roundSlow1")
        service.setResponse(.success(Self.makeInviteState(roundCode: "roundFast2", makerName: "Devon")), for: "roundFast2")

        let coordinator = NavigationCoordinator()
        coordinator.dailyGameEnabledForTabRouting = true
        let (window, host) = makeWarmPlayDoorWindow(coordinator: coordinator, service: service)
        defer {
            service.release(roundCode: "roundSlow1", with: .failure(ShowdownLinkError15350.notFound(nil)))
            window.isHidden = true
            window.rootViewController = nil
        }

        XCTAssertTrue(coordinator.handleURL(URL(string: "https://bainluck.com/guess/showdown/r/roundSlow1")!))
        pumpRunLoop { service.requestedCodes.contains("roundSlow1") }
        XCTAssertTrue(service.requestedCodes.contains("roundSlow1"))

        XCTAssertTrue(coordinator.handleURL(URL(string: "https://bainluck.com/guess/showdown/r/roundFast2")!))
        pumpRunLoop { DailyGameAXTreeCall227.strings(in: host).contains { $0.contains("Devon") } }
        let beforeLate = DailyGameAXTreeCall227.strings(in: host)
        XCTAssertTrue(beforeLate.contains { $0.contains("Devon") }, "Round Fast2 (Devon) did not display: \(beforeLate)")

        service.release(roundCode: "roundSlow1", with: .success(Self.makeInviteState(roundCode: "roundSlow1", makerName: "Mara")))
        RunLoop.main.run(until: Date().addingTimeInterval(0.35))
        let afterLate = DailyGameAXTreeCall227.strings(in: host)
        XCTAssertTrue(afterLate.contains { $0.contains("Devon") }, "Round Fast2 (Devon) was replaced after late response: \(afterLate)")
        XCTAssertFalse(afterLate.contains { $0.contains("Mara") }, "Late Round Slow1 (Mara) replaced Round Fast2 on screen: \(afterLate)")
    }

    // MARK: - Call 499 (#16275): Outgoing Share Target & Failed-Second-Fetch Retry Coverage

    private func findAXButton(id: String, label: String, in host: UIViewController) -> NSObject? {
        DailyGameAXTreeCall227.element(identifiedBy: id, in: host)
            ?? DailyGameAXTreeCall227.element(in: host) { $0 == label }
    }

    func testWarmAppOrdinarySwitchShareTargetsSecondRound() throws {
        let service = ControlledShowdownLinkService16275()
        service.setResponse(.success(Self.makeWaitingMakerState(roundCode: "roundAlpha1", makerName: "Mara")), for: "roundAlpha1")
        service.setResponse(.success(Self.makeWaitingMakerState(roundCode: "roundBeta2", makerName: "Devon")), for: "roundBeta2")

        var sharedMessages: [String] = []
        let coordinator = NavigationCoordinator()
        coordinator.dailyGameEnabledForTabRouting = true
        let (window, host) = makeWarmPlayDoorWindow(
            coordinator: coordinator,
            service: service,
            onShareOpened: { sharedMessages.append($0) }
        )
        defer {
            window.isHidden = true
            window.rootViewController = nil
        }

        XCTAssertTrue(coordinator.handleURL(URL(string: "https://bainluck.com/guess/showdown/r/roundAlpha1")!))
        pumpRunLoop { DailyGameAXTreeCall227.strings(in: host).contains { $0.contains("Mara") } }
        XCTAssertTrue(DailyGameAXTreeCall227.strings(in: host).contains { $0.contains("Mara") })

        XCTAssertTrue(coordinator.handleURL(URL(string: "https://bainluck.com/guess/showdown/r/roundBeta2")!))
        pumpRunLoop {
            let strings = DailyGameAXTreeCall227.strings(in: host)
            return strings.contains { $0.contains("Devon") }
                && !strings.contains { $0.contains("Mara") }
                && self.findAXButton(id: "showdown15350.sendToFriend", label: ShowdownLinkCopy15350.sendToFriendButton, in: host) != nil
        }
        let secondStrings = DailyGameAXTreeCall227.strings(in: host)
        XCTAssertTrue(secondStrings.contains { $0.contains("Devon") }, "Second round (Devon) did not display: \(secondStrings)")
        XCTAssertFalse(secondStrings.contains { $0.contains("Mara") }, "Stale first round (Mara) remained visible: \(secondStrings)")
        XCTAssertEqual(service.requestedCodes.filter { $0 == "roundBeta2" }.count, 1)

        let shareButton = try XCTUnwrap(
            findAXButton(id: "showdown15350.sendToFriend", label: ShowdownLinkCopy15350.sendToFriendButton, in: host)
        )
        XCTAssertTrue(shareButton.accessibilityActivate(), "Send to a friend button should activate")
        pumpRunLoop { sharedMessages.count == 1 }
        XCTAssertEqual(sharedMessages.count, 1)
        let message = try XCTUnwrap(sharedMessages.first)
        XCTAssertTrue(message.contains("/guess/showdown/r/roundBeta2"), "Share message did not target roundBeta2: \(message)")
        XCTAssertFalse(message.contains("roundAlpha1"), "Share message leaked stale roundAlpha1: \(message)")
        XCTAssertTrue(message.contains("item_id=showdown"), "Share message missing item_id=showdown: \(message)")
    }

    func testWarmAppLateFirstReplyShareStillTargetsSecondRound() throws {
        let service = ControlledShowdownLinkService16275()
        service.hold(roundCode: "roundSlow1")
        service.setResponse(.success(Self.makeWaitingMakerState(roundCode: "roundFast2", makerName: "Devon")), for: "roundFast2")

        var sharedMessages: [String] = []
        let coordinator = NavigationCoordinator()
        coordinator.dailyGameEnabledForTabRouting = true
        let (window, host) = makeWarmPlayDoorWindow(
            coordinator: coordinator,
            service: service,
            onShareOpened: { sharedMessages.append($0) }
        )
        defer {
            service.release(roundCode: "roundSlow1", with: .failure(ShowdownLinkError15350.notFound(nil)))
            window.isHidden = true
            window.rootViewController = nil
        }

        XCTAssertTrue(coordinator.handleURL(URL(string: "https://bainluck.com/guess/showdown/r/roundSlow1")!))
        pumpRunLoop { service.requestedCodes.contains("roundSlow1") }

        XCTAssertTrue(coordinator.handleURL(URL(string: "https://bainluck.com/guess/showdown/r/roundFast2")!))
        pumpRunLoop {
            DailyGameAXTreeCall227.strings(in: host).contains { $0.contains("Devon") }
        }
        service.release(roundCode: "roundSlow1", with: .success(Self.makeWaitingMakerState(roundCode: "roundSlow1", makerName: "Mara")))
        RunLoop.main.run(until: Date().addingTimeInterval(0.35))

        let afterLate = DailyGameAXTreeCall227.strings(in: host)
        XCTAssertTrue(afterLate.contains { $0.contains("Devon") }, "Second round (Devon) lost after late reply: \(afterLate)")
        XCTAssertFalse(afterLate.contains { $0.contains("Mara") }, "Late reply (Mara) replaced second round: \(afterLate)")
        XCTAssertEqual(service.requestedCodes.filter { $0 == "roundFast2" }.count, 1)

        let shareButton = try XCTUnwrap(
            findAXButton(id: "showdown15350.sendToFriend", label: ShowdownLinkCopy15350.sendToFriendButton, in: host)
        )
        XCTAssertTrue(shareButton.accessibilityActivate(), "Send to a friend button should activate")
        pumpRunLoop { sharedMessages.count == 1 }
        XCTAssertEqual(sharedMessages.count, 1)
        let message = try XCTUnwrap(sharedMessages.first)
        XCTAssertTrue(message.contains("/guess/showdown/r/roundFast2"), "Share message did not target roundFast2: \(message)")
        XCTAssertFalse(message.contains("roundSlow1"), "Share message leaked stale roundSlow1: \(message)")
        XCTAssertTrue(message.contains("item_id=showdown"), "Share message missing item_id=showdown: \(message)")
    }

    func testWarmAppFailedSecondFetchRetryTargetsSecondRoundAndRecoversShare() throws {
        let service = ControlledShowdownLinkService16275()
        service.setResponse(.success(Self.makeWaitingMakerState(roundCode: "roundAlpha1", makerName: "Mara")), for: "roundAlpha1")
        service.enqueueResponses(
            [
                .failure(ShowdownLinkError15350.unavailable("Temporary failure for roundFail2.")),
                .success(Self.makeWaitingMakerState(roundCode: "roundFail2", makerName: "Devon")),
            ],
            for: "roundFail2"
        )

        var sharedMessages: [String] = []
        let coordinator = NavigationCoordinator()
        coordinator.dailyGameEnabledForTabRouting = true
        let (window, host) = makeWarmPlayDoorWindow(
            coordinator: coordinator,
            service: service,
            onShareOpened: { sharedMessages.append($0) }
        )
        defer {
            window.isHidden = true
            window.rootViewController = nil
        }

        XCTAssertTrue(coordinator.handleURL(URL(string: "https://bainluck.com/guess/showdown/r/roundAlpha1")!))
        pumpRunLoop { DailyGameAXTreeCall227.strings(in: host).contains { $0.contains("Mara") } }
        XCTAssertTrue(DailyGameAXTreeCall227.strings(in: host).contains { $0.contains("Mara") })

        XCTAssertTrue(coordinator.handleURL(URL(string: "https://bainluck.com/guess/showdown/r/roundFail2")!))
        pumpRunLoop {
            self.findAXButton(id: "showdown15350.retry", label: ShowdownLinkCopy15350.tryAgainButton, in: host) != nil
        }
        let errorStrings = DailyGameAXTreeCall227.strings(in: host)
        XCTAssertTrue(errorStrings.contains { $0.contains("Temporary failure for roundFail2.") }, "Error state did not display: \(errorStrings)")
        XCTAssertFalse(errorStrings.contains { $0.contains("Mara") }, "Stale first round (Mara) remained on error screen: \(errorStrings)")
        XCTAssertEqual(service.requestedCodes, ["roundAlpha1", "roundFail2"])

        let retryButton = try XCTUnwrap(
            findAXButton(id: "showdown15350.retry", label: ShowdownLinkCopy15350.tryAgainButton, in: host)
        )
        XCTAssertTrue(retryButton.accessibilityActivate(), "Retry button should activate")
        pumpRunLoop {
            let strings = DailyGameAXTreeCall227.strings(in: host)
            return strings.contains { $0.contains("Devon") }
                && self.findAXButton(id: "showdown15350.sendToFriend", label: ShowdownLinkCopy15350.sendToFriendButton, in: host) != nil
        }
        XCTAssertEqual(service.requestedCodes, ["roundAlpha1", "roundFail2", "roundFail2"], "Retry must re-fetch roundFail2, never roundAlpha1")
        let recoveredStrings = DailyGameAXTreeCall227.strings(in: host)
        XCTAssertTrue(recoveredStrings.contains { $0.contains("Devon") }, "Recovered round (Devon) did not display: \(recoveredStrings)")
        XCTAssertFalse(recoveredStrings.contains { $0.contains("Mara") }, "Stale first round (Mara) leaked after retry: \(recoveredStrings)")

        let shareButton = try XCTUnwrap(
            findAXButton(id: "showdown15350.sendToFriend", label: ShowdownLinkCopy15350.sendToFriendButton, in: host)
        )
        XCTAssertTrue(shareButton.accessibilityActivate(), "Send to a friend button should activate after retry")
        pumpRunLoop { sharedMessages.count == 1 }
        XCTAssertEqual(sharedMessages.count, 1)
        let message = try XCTUnwrap(sharedMessages.first)
        XCTAssertTrue(message.contains("/guess/showdown/r/roundFail2"), "Share message after retry did not target roundFail2: \(message)")
        XCTAssertFalse(message.contains("roundAlpha1"), "Share message after retry leaked stale roundAlpha1: \(message)")
        XCTAssertTrue(message.contains("item_id=showdown"), "Share message missing item_id=showdown: \(message)")
    }
    #endif
}
