import Foundation
import XCTest
@testable import Bain_Luck

#if os(iOS)
/// #16313: a pair the server dealt comes back, however and whenever the Arena screen
/// was closed. The pairs are made up, and the stand-in answers for the server.
@MainActor
final class TasteArenaDealKey16313Tests: XCTestCase {
    private let storedKeys = "taste_arena_pending_deal_keys"

    override func setUp() async throws {
        try await super.setUp()
        UserDefaults.standard.removeObject(forKey: storedKeys)
    }

    override func tearDown() async throws {
        UserDefaults.standard.removeObject(forKey: storedKeys)
        try await super.tearDown()
    }

    func testDoneWhileNextLoadsKeepsTheLastPairOfAWave() async {
        let server = ArenaServer16313(wave: true)
        let first = server.openArena()
        await first.loadInitial()
        XCTAssertEqual(first.currentDuel?.duelId, "pair_1")
        await first.submitVerdict("a_better")

        server.holdReplies()
        let next = Task { await first.loadNextDuel() }
        await waitForRequests(2, on: server)
        first.screenClosed()
        server.letRepliesThrough()
        await next.value
        XCTAssertEqual(first.currentDuel?.duelId, "pair_1", "a closed screen took the late reply")

        let second = server.openArena()
        await second.loadInitial()
        XCTAssertEqual(second.currentDuel?.duelId, "pair_2")
        XCTAssertEqual(server.keys[2], server.keys[1])
        XCTAssertEqual(server.dealt, 2)

        await second.submitVerdict("b_better")
        XCTAssertEqual(server.answered, ["pair_1", "pair_2"])
        await second.loadNextDuel()
        XCTAssertNotEqual(server.keys[3], server.keys[2], "an answered pair must let go of its key")
    }

    func testAReplyThatLandsBeforeTheScreenIsGoneStillKeepsAWavePair() async {
        let server = ArenaServer16313(wave: true)
        let first = server.openArena()
        await first.loadInitial()
        await first.submitVerdict("a_better")
        await first.loadNextDuel()
        XCTAssertEqual(first.currentDuel?.duelId, "pair_2")
        first.screenClosed()

        let second = server.openArena()
        await second.loadInitial()
        XCTAssertEqual(second.currentDuel?.duelId, "pair_2")
        XCTAssertEqual(server.dealt, 2)
    }

    func testDoneWhileTheFirstPairLoadsKeepsThatPair() async {
        for wave in [true, false] {
            UserDefaults.standard.removeObject(forKey: storedKeys)
            let server = ArenaServer16313(wave: wave)
            server.holdReplies()
            let first = server.openArena()
            let opening = Task { await first.loadInitial() }
            await waitForRequests(1, on: server)
            first.screenClosed()
            server.letRepliesThrough()
            await opening.value
            XCTAssertNil(first.currentDuel)

            let second = server.openArena()
            await second.loadInitial()
            XCTAssertEqual(second.currentDuel?.duelId, "pair_1")
            XCTAssertEqual(server.keys[1], server.keys[0])
            XCTAssertEqual(server.dealt, 1)
        }
    }

    func testBackOnTheLastPairThenDoneKeepsThatPair() async {
        let server = ArenaServer16313(wave: true)
        let first = server.openArena()
        await first.loadInitial()
        await first.submitVerdict("a_better")
        await first.loadNextDuel()
        await first.goBackToPreviousDuel()
        XCTAssertEqual(first.currentDuel?.duelId, "pair_1")
        await first.submitVerdict("b_better")
        XCTAssertEqual(server.answered, ["pair_1", "pair_1"])
        first.screenClosed()

        let second = server.openArena()
        await second.loadInitial()
        XCTAssertEqual(second.currentDuel?.duelId, "pair_2")
        XCTAssertEqual(server.dealt, 2)
    }

    func testALivePairKeepsItsKeyOnlyUntilTheOpenScreenHasIt() async {
        let server = ArenaServer16313(wave: false)
        let first = server.openArena()
        await first.loadInitial()
        await first.submitVerdict("a_better")
        server.holdReplies()
        let next = Task { await first.loadNextDuel() }
        await waitForRequests(2, on: server)
        first.screenClosed()
        server.letRepliesThrough()
        await next.value

        let second = server.openArena()
        await second.loadInitial()
        XCTAssertEqual(second.currentDuel?.duelId, "pair_2")
        XCTAssertEqual(server.keys[2], server.keys[1])
        second.screenClosed()

        let third = server.openArena()
        await third.loadInitial()
        XCTAssertNotEqual(server.keys[3], server.keys[2])
        XCTAssertEqual(third.currentDuel?.duelId, "pair_3")
    }

    private func waitForRequests(_ count: Int, on server: ArenaServer16313) async {
        let deadline = Date().addingTimeInterval(3)
        while server.keys.count < count, Date() < deadline {
            await Task.yield()
            try? await Task.sleep(nanoseconds: 200_000)
        }
        XCTAssertEqual(server.keys.count, count)
    }
}

/// Keeps the server's rule: a key brings back its pair until that pair is answered.
@MainActor
private final class ArenaServer16313 {
    private let wave: Bool
    private(set) var keys: [String] = []
    private(set) var dealt = 0
    private(set) var answered: [String] = []
    private var offers: [String: TasteArenaNextDuelResponse] = [:]
    private var holding = false
    private var held: [CheckedContinuation<Void, Never>] = []

    init(wave: Bool) {
        self.wave = wave
    }

    func openArena() -> TasteArenaViewModel {
        TasteArenaViewModel(
            readState: { self.state() },
            fetchNextDuel: { _, dealKey in await self.nextDuel(dealKey) },
            submitTurn: { turn in self.save(turn) }
        )
    }

    /// The offer is saved at once. Only its reply waits.
    func holdReplies() {
        holding = true
    }

    func letRepliesThrough() {
        holding = false
        let waiting = held
        held = []
        for reply in waiting { reply.resume() }
    }

    private func nextDuel(_ dealKey: String) async -> TasteArenaNextDuelResponse {
        keys.append(dealKey)
        let pair: TasteArenaNextDuelResponse
        if let kept = offers[dealKey], !answered.contains(kept.duelId) {
            pair = kept
        } else {
            dealt += 1
            pair = makePair(dealt)
            offers[dealKey] = pair
        }
        if holding {
            await withCheckedContinuation { held.append($0) }
        }
        return pair
    }

    private func save(_ turn: TasteArenaTurnRequest) -> TasteArenaTurnResponse {
        answered.append(turn.duelId)
        return TasteArenaTurnResponse(
            actualA: 60,
            actualB: 40,
            optionsA: [],
            optionsB: [],
            revealLineA: "",
            revealLineB: "",
            accuracyAPts: nil,
            accuracyBPts: nil,
            earnedCents: 0,
            xpGained: 0,
            stageUp: false,
            revised: false,
            cloverState: clover,
            wallet: wallet,
            quip: ""
        )
    }

    private func state() -> TasteArenaStateResponse {
        TasteArenaStateResponse(
            userId: 7, clover: clover, wallet: wallet, isOwner: false, hasPreviousDuel: false
        )
    }

    private var clover: TasteArenaCloverState {
        TasteArenaCloverState(
            xp: 0, stage: 1, stageName: "Sprout Scout", minXp: 0, nextStageXp: 120, streak: 0,
            duelsToday: 0, duelsTotal: 0, mood: "curious", lastQuip: ""
        )
    }

    private var wallet: TasteArenaWalletState {
        TasteArenaWalletState(
            rateCents: 0, earnedTodayCents: 0, unpaidBalanceCents: 0, lifetimePaidCents: 0, recentPayouts: []
        )
    }

    private func makePair(_ number: Int) -> TasteArenaNextDuelResponse {
        TasteArenaNextDuelResponse(
            duelId: "pair_\(number)",
            cardA: makeCard(id: number * 10 + 1),
            cardB: makeCard(id: number * 10 + 2),
            deck: makeDeck()
        )
    }

    private func makeCard(id: Int) -> TasteArenaDuelCard {
        TasteArenaDuelCard(
            id: id,
            title: "Made-up card \(id)",
            category: "News",
            dateLine: "Open",
            kind: "binary",
            options: [
                TasteArenaCardOption(index: 0, optionId: "yes", label: "Yes"),
                TasteArenaCardOption(index: 1, optionId: "no", label: "No"),
            ]
        )
    }

    private func makeDeck() -> TasteArenaDeckProgress {
        TasteArenaDeckProgress(
            mode: wave ? "staged_wave" : "live_pool",
            waveLabel: wave ? "Wave 21" : nil,
            batchId: nil,
            batchLabel: wave ? "Wave 21 · Discover" : "Open Practice · Live Markets",
            completedCards: nil,
            answeredCards: nil,
            offeredUnansweredCards: nil,
            unpairedCards: nil,
            totalCards: nil,
            remainingCards: nil,
            allAnswered: nil,
            noPairsAvailable: nil,
            waveComplete: false
        )
    }
}
#endif
