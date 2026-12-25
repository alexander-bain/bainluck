import Foundation
import XCTest
@testable import Bain_Luck

#if os(iOS)
/// #16313: a pair the server dealt comes back, however and whenever the Arena screen
/// was closed. The pairs are made up, and the stand-in answers for the server.
@MainActor
final class TasteArenaDealKey16313Tests: XCTestCase {
    private let storedKeys = "taste_arena_pending_deal_keys"
    private var signedInBefore: String?

    override func setUp() async throws {
        try await super.setUp()
        signedInBefore = APIClient.persistedLastKnownUserId()
        UserDefaults.standard.removeObject(forKey: storedKeys)
    }

    override func tearDown() async throws {
        APIClient.setPersistedLastKnownUserId(signedInBefore)
        UserDefaults.standard.removeObject(forKey: storedKeys)
        try await super.tearDown()
    }

    // MARK: The reply to Next is late

    func testDoneWhileNextLoadsKeepsTheLastPairOfAWave() async {
        let server = ArenaServer16313(pairsLeft: 2)
        let first = server.openArena()
        await first.loadInitial()
        XCTAssertEqual(first.currentDuel?.duelId, "pair_1")
        await first.submitVerdict("a_better")

        server.replies.holdNext()
        let next = Task { await first.loadNextDuel() }
        await waitUntil { server.replies.isHolding }
        first.screenClosed()
        server.replies.letThrough()
        await next.value
        XCTAssertEqual(first.currentDuel?.duelId, "pair_1", "a closed screen took the late reply")

        await finishTheWave(on: server)
    }

    func testAReplyThatLandsBeforeTheScreenIsGoneStillKeepsAWavePair() async {
        let server = ArenaServer16313(pairsLeft: 2)
        let first = server.openArena()
        await first.loadInitial()
        await first.submitVerdict("a_better")
        await first.loadNextDuel()
        XCTAssertEqual(first.currentDuel?.duelId, "pair_2")
        first.screenClosed()

        await finishTheWave(on: server)
    }

    func testDoneWhileTheFirstPairLoadsKeepsThatPair() async {
        for pairsLeft in [1, nil] {
            UserDefaults.standard.removeObject(forKey: storedKeys)
            let server = ArenaServer16313(pairsLeft: pairsLeft)
            server.replies.holdNext()
            let first = server.openArena()
            let opening = Task { await first.loadInitial() }
            await waitUntil { server.replies.isHolding }
            first.screenClosed()
            server.replies.letThrough()
            await opening.value
            XCTAssertNil(first.currentDuel)

            let second = server.openArena()
            await second.loadInitial()
            XCTAssertEqual(second.currentDuel?.duelId, "pair_1")
            XCTAssertEqual(server.dealt, 1)
        }
    }

    func testBackOnTheLastPairThenDoneKeepsThatPair() async {
        let server = ArenaServer16313(pairsLeft: 2)
        let first = server.openArena()
        await first.loadInitial()
        await first.submitVerdict("a_better")
        await first.loadNextDuel()
        await first.goBackToPreviousDuel()
        XCTAssertEqual(first.currentDuel?.duelId, "pair_1")
        await first.submitVerdict("b_better")
        XCTAssertEqual(server.answered, ["pair_1"])
        first.screenClosed()

        await finishTheWave(on: server)
    }

    func testALivePairKeepsItsKeyOnlyUntilTheOpenScreenHasIt() async {
        let server = ArenaServer16313(pairsLeft: nil)
        let first = server.openArena()
        await first.loadInitial()
        await first.submitVerdict("a_better")
        server.replies.holdNext()
        let next = Task { await first.loadNextDuel() }
        await waitUntil { server.replies.isHolding }
        first.screenClosed()
        server.replies.letThrough()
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

    // MARK: The reply to an answer is late

    func testALateSaveReplyKeepsTheNextPairThatIsOnScreen() async {
        let server = ArenaServer16313(pairsLeft: 2)
        let saving = await closeWhileSaving(on: server)
        let second = server.openArena()
        await second.loadInitial()
        XCTAssertEqual(second.currentDuel?.duelId, "pair_2")
        await deliverTheSaveReply(to: saving, on: server)
        second.screenClosed()

        await finishTheWave(on: server)
    }

    func testALateSaveReplyKeepsTheNextPairThatIsStillLoading() async {
        for leavesBeforeThePairArrives in [true, false] {
            UserDefaults.standard.removeObject(forKey: storedKeys)
            let server = ArenaServer16313(pairsLeft: 2)
            let saving = await closeWhileSaving(on: server)
            server.replies.holdNext()
            let second = server.openArena()
            let opening = Task { await second.loadInitial() }
            await waitUntil { server.replies.isHolding }
            await deliverTheSaveReply(to: saving, on: server)
            if leavesBeforeThePairArrives { second.screenClosed() }
            server.replies.letThrough()
            await opening.value
            XCTAssertEqual(second.currentDuel?.duelId, leavesBeforeThePairArrives ? nil : "pair_2")
            second.screenClosed()

            await finishTheWave(on: server)
        }
    }

    func testALateSaveReplyKeepsTheNextPairWhoseReplyWasLost() async {
        let server = ArenaServer16313(pairsLeft: 2)
        let saving = await closeWhileSaving(on: server)
        server.replies.loseNext()
        let second = server.openArena()
        await second.loadInitial()
        XCTAssertNil(second.currentDuel)
        XCTAssertEqual(server.dealt, 2)
        await deliverTheSaveReply(to: saving, on: server)
        second.screenClosed()

        await finishTheWave(on: server)
    }

    func testALateSaveErrorKeepsTheNextPair() async {
        let server = ArenaServer16313(pairsLeft: 2)
        server.saveReplies.loseNext()
        let saving = await closeWhileSaving(on: server)
        let second = server.openArena()
        await second.loadInitial()
        await deliverTheSaveReply(to: saving, on: server)
        second.screenClosed()

        await finishTheWave(on: server)
    }

    func testARetryAfterALostSaveReplyGoesOnToTheNextPair() async {
        let server = ArenaServer16313(pairsLeft: 2)
        let screen = server.openArena()
        await screen.loadInitial()
        server.saveReplies.loseNext()
        await screen.submitVerdict("a_better")
        XCTAssertNil(screen.turnResult)
        await screen.submitVerdict("a_better")
        XCTAssertNotNil(screen.turnResult)
        await screen.loadNextDuel()
        XCTAssertEqual(screen.currentDuel?.duelId, "pair_2")
        screen.screenClosed()

        await finishTheWave(on: server)
    }

    func testALateSaveReplyLeavesAnotherAccountsPairAlone() async {
        APIClient.setPersistedLastKnownUserId("101")
        let server = ArenaServer16313(pairsLeft: 2)
        let saving = await closeWhileSaving(on: server)

        APIClient.setPersistedLastKnownUserId("202")
        let otherServer = ArenaServer16313(pairsLeft: 1)
        let screen = otherServer.openArena()
        await screen.loadInitial()
        XCTAssertNotEqual(otherServer.keys, server.keys)
        await deliverTheSaveReply(to: saving, on: server)
        screen.screenClosed()

        let again = otherServer.openArena()
        await again.loadInitial()
        XCTAssertEqual(again.currentDuel?.duelId, "pair_1")
        XCTAssertEqual(otherServer.dealt, 1)
    }

    // MARK: The request itself is late

    func testALateRequestFromAClosedScreenCostsNoPair() async {
        let server = ArenaServer16313(pairsLeft: 3)
        let first = server.openArena()
        await first.loadInitial()
        await first.submitVerdict("a_better")
        server.requests.holdNext()
        let next = Task { await first.loadNextDuel() }
        await waitUntil { server.requests.isHolding }
        first.screenClosed()

        let second = server.openArena()
        await second.loadInitial()
        XCTAssertEqual(second.currentDuel?.duelId, "pair_2")
        await second.submitVerdict("a_better")
        server.requests.letThrough()
        await next.value
        XCTAssertEqual(server.dealt, 3, "the late request gets the last pair")
        await second.loadNextDuel()
        XCTAssertEqual(second.currentDuel?.duelId, "pair_3")
    }

    /// The result screen counts the pair it shows. It used to say "48 of 50 answered" until Next.
    func testASavedPairIsCountedBeforeNextAndOnlyOnce() async {
        let server = ArenaServer16313(pairsLeft: 2)
        let screen = server.openArena()
        await screen.loadInitial()
        XCTAssertEqual(progress(on: screen), [0, 4, 4])

        await screen.submitVerdict("a_better")
        XCTAssertNotNil(screen.turnResult)
        XCTAssertEqual(progress(on: screen), [2, 4, nil], "what is left to pair is not known before the next deal")

        await screen.goBackToPreviousDuel()
        await screen.submitVerdict("b_better")
        XCTAssertEqual(progress(on: screen), [2, 4, nil], "a changed pick is the same pair")

        await screen.loadNextDuel()
        XCTAssertEqual(progress(on: screen), [2, 4, 2])
        server.saveReplies.loseNext()
        await screen.submitVerdict("a_better")
        XCTAssertNotNil(screen.errorMessage)
        XCTAssertEqual(progress(on: screen), [2, 4, 2], "nothing is counted before a save is confirmed")

        await screen.submitVerdict("a_better")
        XCTAssertEqual(progress(on: screen), [4, 4, nil])
        XCTAssertNotNil(screen.turnResult)
        XCTAssertEqual(screen.currentDuel?.deck?.mode, "staged_wave", "the result stays on screen until Next")
        XCTAssertEqual(screen.currentDuel?.deck?.waveComplete, false)
        XCTAssertEqual(server.answered, ["pair_1", "pair_2"])

        await screen.loadNextDuel()
        XCTAssertEqual(screen.currentDuel?.deck?.mode, "wave_complete")
        await screen.goBackToPreviousDuel()
        XCTAssertEqual(progress(on: screen), [4, 4, nil], "Back shows the saved pair with its count")
    }

    /// Practice has no wave to count.
    func testAPracticePairHasNoCountToMove() async {
        let server = ArenaServer16313(pairsLeft: nil)
        let screen = server.openArena()
        await screen.loadInitial()
        let dealt = screen.currentDuel?.deck
        await screen.submitVerdict("a_better")
        XCTAssertNotNil(screen.turnResult)
        XCTAssertEqual(screen.currentDuel?.deck, dealt)
    }

    // MARK: Steps

    /// Answered, all, and left to pair, as the bar above the cards reads them.
    private func progress(on screen: TasteArenaViewModel) -> [Int?] {
        let deck = screen.currentDuel?.deck
        return [deck?.answeredCards, deck?.totalCards, deck?.remainingCards]
    }

    /// Answers the first pair. The server saves the answer and only its reply waits. Then
    /// Done is tapped.
    private func closeWhileSaving(on server: ArenaServer16313) async -> Task<Void, Never> {
        let screen = server.openArena()
        await screen.loadInitial()
        XCTAssertEqual(screen.currentDuel?.duelId, "pair_1")
        server.saveReplies.holdNext()
        let saving = Task { await screen.submitVerdict("a_better") }
        await waitUntil { server.saveReplies.isHolding }
        XCTAssertEqual(server.answered, ["pair_1"])
        screen.screenClosed()
        return saving
    }

    private func deliverTheSaveReply(to saving: Task<Void, Never>, on server: ArenaServer16313) async {
        server.saveReplies.letThrough()
        await saving.value
    }

    /// Opens the Arena again, finds the last pair, answers it, and the wave is complete.
    private func finishTheWave(on server: ArenaServer16313) async {
        let screen = server.openArena()
        await screen.loadInitial()
        XCTAssertEqual(screen.currentDuel?.duelId, "pair_2")
        XCTAssertEqual(server.dealt, 2)
        await screen.submitVerdict("b_better")
        XCTAssertEqual(server.answered, ["pair_1", "pair_2"])
        await screen.loadNextDuel()
        XCTAssertEqual(screen.currentDuel?.deck?.mode, "wave_complete")
    }

    private func waitUntil(_ isDone: () -> Bool) async {
        let deadline = Date().addingTimeInterval(3)
        while !isDone(), Date() < deadline {
            await Task.yield()
            try? await Task.sleep(nanoseconds: 200_000)
        }
        XCTAssertTrue(isDone())
    }
}

/// One stretch of the way between the app and the server. The next message on it can be
/// held back, lost, or both.
@MainActor
private final class Road16313 {
    private var holdsNext = false
    private var losesNext = false
    private var held: [CheckedContinuation<Void, Never>] = []

    var isHolding: Bool { !held.isEmpty }

    func holdNext() {
        holdsNext = true
    }

    func loseNext() {
        losesNext = true
    }

    func letThrough() {
        let waiting = held
        held = []
        for message in waiting { message.resume() }
    }

    func travel() async throws {
        let isHeld = holdsNext
        let isLost = losesNext
        holdsNext = false
        losesNext = false
        if isHeld {
            await withCheckedContinuation { held.append($0) }
        }
        if isLost { throw URLError(.networkConnectionLost) }
    }
}

/// Keeps the server's rule: a key brings back its pair until that pair is answered, and
/// a new pair after that.
@MainActor
private final class ArenaServer16313 {
    let requests = Road16313()
    let replies = Road16313()
    let saveReplies = Road16313()
    private(set) var keys: [String] = []
    private(set) var dealt = 0
    /// Each pair once, however often its answer is changed.
    private(set) var answered: [String] = []
    /// The pairs a wave can still deal. Live pairs have no end.
    private let pairsLeft: Int?
    private var offers: [String: TasteArenaNextDuelResponse] = [:]

    init(pairsLeft: Int?) {
        self.pairsLeft = pairsLeft
    }

    func openArena() -> TasteArenaViewModel {
        TasteArenaViewModel(
            readState: { self.state() },
            fetchNextDuel: { _, dealKey in try await self.nextDuel(dealKey) },
            submitTurn: { turn in try await self.save(turn) }
        )
    }

    private func nextDuel(_ dealKey: String) async throws -> TasteArenaNextDuelResponse {
        try await requests.travel()
        keys.append(dealKey)
        let pair: TasteArenaNextDuelResponse
        if let kept = offers[dealKey], !answered.contains(kept.duelId) {
            pair = kept
        } else if let pairsLeft, dealt == pairsLeft {
            pair = makePair(0, id: "stop", mode: answered.count == dealt ? "wave_complete" : "no_pairs_left")
        } else {
            dealt += 1
            pair = makePair(dealt, id: "pair", mode: pairsLeft == nil ? "live_pool" : "staged_wave")
            offers[dealKey] = pair
        }
        try await replies.travel()
        return pair
    }

    private func save(_ turn: TasteArenaTurnRequest) async throws -> TasteArenaTurnResponse {
        if !answered.contains(turn.duelId) { answered.append(turn.duelId) }
        try await saveReplies.travel()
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

    private func makePair(_ number: Int, id: String, mode: String) -> TasteArenaNextDuelResponse {
        TasteArenaNextDuelResponse(
            duelId: "\(id)_\(number)",
            cardA: makeCard(id: number * 10 + 1),
            cardB: makeCard(id: number * 10 + 2),
            deck: makeDeck(mode)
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

    private func makeDeck(_ mode: String) -> TasteArenaDeckProgress {
        TasteArenaDeckProgress(
            mode: mode,
            waveLabel: pairsLeft == nil ? nil : "Wave 21",
            batchId: nil,
            batchLabel: pairsLeft == nil ? "Open Practice · Live Markets" : "Wave 21 · Discover",
            completedCards: pairsLeft.map { _ in answered.count * 2 },
            answeredCards: pairsLeft.map { _ in answered.count * 2 },
            offeredUnansweredCards: nil,
            unpairedCards: nil,
            totalCards: pairsLeft.map { $0 * 2 },
            remainingCards: pairsLeft.map { ($0 - answered.count) * 2 },
            allAnswered: nil,
            noPairsAvailable: nil,
            waveComplete: mode == "wave_complete"
        )
    }
}
#endif
