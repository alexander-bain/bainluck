import Foundation
import SwiftUI
#if canImport(UIKit)
import UIKit
#endif
import XCTest
@testable import Bain_Luck

/// Wire bus interconnecting two or more `ShowdownSharePlayViewModel15250` peers in tests (#15250).
private final class InMemorySharePlayBus15250 {
    final class Endpoint: ShowdownSharePlayTransport15250 {
        let peerID: String
        unowned let bus: InMemorySharePlayBus15250
        var onReceive: ((ShowdownSharePlayMessage15250) -> Void)?

        init(peerID: String, bus: InMemorySharePlayBus15250) {
            self.peerID = peerID
            self.bus = bus
        }

        func send(_ message: ShowdownSharePlayMessage15250) async {
            bus.relay(message, from: peerID)
        }
    }

    private(set) var sentWireLog: [(from: String, message: ShowdownSharePlayMessage15250)] = []
    var dropIncomingForPeerIDs: Set<String> = []
    private var endpoints: [Endpoint] = []

    func makeEndpoint(peerID: String) -> Endpoint {
        let ep = Endpoint(peerID: peerID, bus: self)
        endpoints.append(ep)
        return ep
    }

    func relay(_ message: ShowdownSharePlayMessage15250, from senderID: String) {
        sentWireLog.append((from: senderID, message: message))
        for endpoint in endpoints where endpoint.peerID != senderID && !dropIncomingForPeerIDs.contains(endpoint.peerID) {
            endpoint.onReceive?(message)
        }
    }
}

@MainActor
final class ShowdownSharePlay15250Tests: XCTestCase {

    #if canImport(UIKit)
    override class func setUp() {
        super.setUp()
        DailyGameAXTreeCall227.ensureAutomationEnabled()
    }
    #endif

    private func makeBank(count: Int = 14) -> [RodeoCard14919] {
        let topics = RodeoTopic14919.allCases
        let answers = [35, 61, 48, 61, 72, 24, 55, 81, 19, 64, 42, 77, 30, 68]
        return (0..<count).map { idx in
            let num = idx + 1
            return RodeoCard14919(
                id: "sp-card-\(num)",
                cardId: 9000 + num,
                marketId: 80000 + num,
                outcomeId: 1,
                topic: topics[idx % topics.count],
                prompt: idx == 3
                    ? "Will the Fed cut rates at least twice before July?"
                    : "Synthetic card #\(num) for Showdown SharePlay verification.",
                sub: idx == 3
                    ? "Prediction market benchmark · macro outlook"
                    : "Concise benchmark note for card #\(num).",
                answer: answers[idx % answers.count]
            )
        }
    }

    private func drainAsyncQueue() async {
        for _ in 0..<12 {
            await Task.yield()
        }
        try? await Task.sleep(nanoseconds: 20_000_000)
        for _ in 0..<6 {
            await Task.yield()
        }
    }

    // MARK: - Functional Sync & Privacy Tests (#15250)

    func testTwoMadeUpPlayersStayInStepThroughTenCards() async {
        let bank = makeBank(count: 14)
        let bus = InMemorySharePlayBus15250()
        let hostEndpoint = bus.makeEndpoint(peerID: "host")
        let guestEndpoint = bus.makeEndpoint(peerID: "guest")

        let host = ShowdownSharePlayViewModel15250(
            localPlayerID: "host",
            localNickname: "Maya",
            bank: bank,
            starterID: "host",
            transport: hostEndpoint,
            randomSource: { 0.25 },
            winChanceRounds: 100
        )
        let guest = ShowdownSharePlayViewModel15250(
            localPlayerID: "guest",
            localNickname: "Jordan",
            bank: bank,
            starterID: "host",
            transport: guestEndpoint,
            randomSource: { 0.25 },
            winChanceRounds: 100
        )

        host.joinLobby()
        guest.joinLobby()
        await drainAsyncQueue()

        host.dealRound(roundID: "round-10")
        await drainAsyncQueue()

        XCTAssertEqual(host.phase, .guess)
        XCTAssertEqual(guest.phase, .guess)
        XCTAssertEqual(host.cards.map(\.id), guest.cards.map(\.id))
        XCTAssertEqual(host.cards.count, ShowdownRules14919.cardsPerRound)

        let hostGuesses = [30, 65, 50, 58, 70, 20, 55, 80, 15, 62]
        let guestGuesses = [45, 52, 42, 40, 60, 35, 48, 70, 30, 50]

        for idx in 0..<ShowdownRules14919.cardsPerRound {
            XCTAssertEqual(host.currentIndex, idx)
            XCTAssertEqual(guest.currentIndex, idx)
            XCTAssertEqual(host.currentCard?.id, guest.currentCard?.id)

            host.setLocalGuess(hostGuesses[idx])
            guest.setLocalGuess(guestGuesses[idx])
            host.lockIn()
            guest.lockIn()
            await drainAsyncQueue()

            XCTAssertEqual(host.phase, .reveal)
            XCTAssertEqual(guest.phase, .reveal)
            XCTAssertEqual(host.saidGuessesBySeat, guest.saidGuessesBySeat)
            XCTAssertEqual(host.seats, guest.seats)
            XCTAssertEqual(host.history, guest.history)

            host.advanceAfterReveal()
            await drainAsyncQueue()
        }

        XCTAssertEqual(host.phase, .final)
        XCTAssertEqual(guest.phase, .final)
        XCTAssertEqual(host.seats, guest.seats)
        XCTAssertEqual(host.roundWinners, guest.roundWinners)
        XCTAssertEqual(host.standingsRows, guest.standingsRows)
        XCTAssertEqual(host.seats.last?.name, ShowdownRules14919.pureLuck)
        XCTAssertEqual(host.seats.last?.misses.count, 10)
    }

    func testLateJoinerLandsOnCurrentCardWithScoresSoFar() async {
        let bank = makeBank(count: 14)
        let bus = InMemorySharePlayBus15250()
        let hostEndpoint = bus.makeEndpoint(peerID: "host")
        let guest1Endpoint = bus.makeEndpoint(peerID: "p1")

        let host = ShowdownSharePlayViewModel15250(
            localPlayerID: "host",
            localNickname: "Maya",
            bank: bank,
            starterID: "host",
            transport: hostEndpoint,
            randomSource: { 0.25 },
            winChanceRounds: 100
        )
        let p1 = ShowdownSharePlayViewModel15250(
            localPlayerID: "p1",
            localNickname: "Jordan",
            bank: bank,
            starterID: "host",
            transport: guest1Endpoint,
            randomSource: { 0.25 },
            winChanceRounds: 100
        )

        host.joinLobby()
        p1.joinLobby()
        await drainAsyncQueue()
        host.dealRound(roundID: "round-late")
        await drainAsyncQueue()

        for cardIdx in 0..<3 {
            host.setLocalGuess(32 + cardIdx * 5)
            p1.setLocalGuess(48 + cardIdx * 5)
            host.lockIn()
            p1.lockIn()
            await drainAsyncQueue()
            host.advanceAfterReveal()
            await drainAsyncQueue()
        }

        XCTAssertEqual(host.currentIndex, 3)
        XCTAssertEqual(host.phase, .guess)
        host.setLocalGuess(77)

        let lateEndpoint = bus.makeEndpoint(peerID: "late")
        let late = ShowdownSharePlayViewModel15250(
            localPlayerID: "late",
            localNickname: "Devon",
            bank: bank,
            starterID: "host",
            transport: lateEndpoint,
            randomSource: { 0.25 },
            winChanceRounds: 100
        )
        late.joinLobby()
        await drainAsyncQueue()

        XCTAssertEqual(late.phase, .guess)
        XCTAssertEqual(late.currentIndex, 3)
        XCTAssertEqual(late.currentCard?.id, host.currentCard?.id)
        XCTAssertTrue(late.revealedGuessesByPlayerID.isEmpty)
        XCTAssertEqual(late.seats.first(where: { $0.id == "host" })?.misses.count, 3)
        XCTAssertEqual(late.seats.first(where: { $0.id == "p1" })?.misses.count, 3)
        XCTAssertNotNil(late.seats.first(where: { $0.id == "late" }))

        host.lockIn()
        p1.lockIn()
        late.setLocalGuess(60)
        late.lockIn()
        await drainAsyncQueue()

        XCTAssertEqual(late.phase, .reveal)
        XCTAssertEqual(host.phase, .reveal)
        XCTAssertEqual(late.seats.first(where: { $0.id == "late" })?.misses.count, 1)
    }

    func testPlayerLeavingKeepsAverageAndGameContinues() async {
        let bank = makeBank(count: 14)
        let bus = InMemorySharePlayBus15250()
        let hostEndpoint = bus.makeEndpoint(peerID: "host")
        let guestEndpoint = bus.makeEndpoint(peerID: "guest")

        let host = ShowdownSharePlayViewModel15250(
            localPlayerID: "host",
            localNickname: "Maya",
            bank: bank,
            starterID: "host",
            transport: hostEndpoint,
            randomSource: { 0.25 },
            winChanceRounds: 100
        )
        let guest = ShowdownSharePlayViewModel15250(
            localPlayerID: "guest",
            localNickname: "Jordan",
            bank: bank,
            starterID: "host",
            transport: guestEndpoint,
            randomSource: { 0.25 },
            winChanceRounds: 100
        )

        host.joinLobby()
        guest.joinLobby()
        await drainAsyncQueue()
        host.dealRound(roundID: "round-leave")
        await drainAsyncQueue()

        host.setLocalGuess(30)
        guest.setLocalGuess(45)
        host.lockIn()
        guest.lockIn()
        await drainAsyncQueue()

        let guestFirstCardAverage = host.seats.first(where: { $0.id == "guest" })
            .flatMap { ShowdownRules14919.averageMiss($0.misses) }
        XCTAssertNotNil(guestFirstCardAverage)

        host.advanceAfterReveal()
        await drainAsyncQueue()

        guest.leaveGame()
        await drainAsyncQueue()

        XCTAssertEqual(host.activeHumanCount, 1)
        let guestRowAfterLeave = host.standingsRows.first(where: { $0.name == "Jordan" })
        XCTAssertEqual(guestRowAfterLeave?.average, guestFirstCardAverage)

        host.setLocalGuess(59)
        host.lockIn()
        await drainAsyncQueue()

        XCTAssertEqual(host.phase, .reveal)
        XCTAssertEqual(host.standingsRows.first(where: { $0.name == "Jordan" })?.average, guestFirstCardAverage)
        XCTAssertNil(host.standingsRows.first(where: { $0.name == "Jordan" })?.last)
    }

    func testLockedInWireMessageCarriesNoGuessAndGuessesLeaveOnlyAtReveal() async throws {
        let bank = makeBank(count: 14)
        let bus = InMemorySharePlayBus15250()
        let hostEndpoint = bus.makeEndpoint(peerID: "host")
        let guestEndpoint = bus.makeEndpoint(peerID: "guest")

        let host = ShowdownSharePlayViewModel15250(
            localPlayerID: "host",
            localNickname: "Maya",
            bank: bank,
            starterID: "host",
            transport: hostEndpoint,
            randomSource: { 0.25 },
            winChanceRounds: 100
        )
        let guest = ShowdownSharePlayViewModel15250(
            localPlayerID: "guest",
            localNickname: "Jordan",
            bank: bank,
            starterID: "host",
            transport: guestEndpoint,
            randomSource: { 0.25 },
            winChanceRounds: 100
        )

        host.joinLobby()
        guest.joinLobby()
        await drainAsyncQueue()
        host.dealRound(roundID: "round-privacy")
        await drainAsyncQueue()

        guest.setLocalGuess(83)
        guest.lockIn()
        await drainAsyncQueue()

        let encoder = JSONEncoder()
        let lockedWireTexts: [String] = try bus.sentWireLog.compactMap { entry in
            switch entry.message {
            case .lockedIn:
                let data = try encoder.encode(entry.message)
                return String(decoding: data, as: UTF8.self)
            default:
                return nil
            }
        }
        XCTAssertEqual(lockedWireTexts.count, 1)
        XCTAssertFalse(lockedWireTexts[0].lowercased().contains("guess"))
        XCTAssertFalse(lockedWireTexts[0].contains("83"))

        let preRevealHasGuessMessage = bus.sentWireLog.contains { entry in
            if case .guessReveal = entry.message { return true }
            return false
        }
        XCTAssertFalse(preRevealHasGuessMessage)

        host.setLocalGuess(27)
        host.lockIn()
        await drainAsyncQueue()

        let revealGuesses = bus.sentWireLog.compactMap { entry -> Int? in
            if case .guessReveal(_, _, let pid, let guess) = entry.message, pid == "guest" {
                return guess
            }
            return nil
        }
        XCTAssertEqual(revealGuesses, [83])
    }

    // MARK: - Checker #15250 Source Read Responses (9 findings)

    func testCheckerFinding1TwoPhonesConvergeOnSingleStarterAndAutoSeatUnjoinedPeer() async {
        let bank = makeBank(count: 14)
        let bus = InMemorySharePlayBus15250()
        let alpha = ShowdownSharePlayViewModel15250(
            localPlayerID: "alpha-peer",
            localNickname: "Maya",
            bank: bank,
            transport: bus.makeEndpoint(peerID: "alpha-peer"),
            randomSource: { 0.25 },
            winChanceRounds: 100
        )
        let zulu = ShowdownSharePlayViewModel15250(
            localPlayerID: "zulu-peer",
            localNickname: "Devon",
            bank: bank,
            transport: bus.makeEndpoint(peerID: "zulu-peer"),
            randomSource: { 0.25 },
            winChanceRounds: 100
        )

        zulu.joinLobby()
        await drainAsyncQueue()
        // Wait: alpha hasn't submitted its own name yet, yet alpha's join reply converges both on alpha-peer;
        // also test unjoined peer auto-joining on roundDealt when starter deals first:
        let peerOnlyBus = InMemorySharePlayBus15250()
        let mara = ShowdownSharePlayViewModel15250(
            localPlayerID: "mara",
            localNickname: "Mara",
            bank: bank,
            transport: peerOnlyBus.makeEndpoint(peerID: "mara"),
            randomSource: { 0.25 },
            winChanceRounds: 100
        )
        let devon = ShowdownSharePlayViewModel15250(
            localPlayerID: "devon",
            localNickname: "Devon",
            bank: bank,
            transport: peerOnlyBus.makeEndpoint(peerID: "devon"),
            randomSource: { 0.25 },
            winChanceRounds: 100
        )

        XCTAssertTrue(alpha.isStarter)
        XCTAssertTrue(zulu.lobbyMemberNames.contains("Maya"))
        XCTAssertTrue(zulu.lobbyMemberNames.contains("Devon"))
        XCTAssertEqual(zulu.starterID, alpha.starterID)

        // Mara deals before Devon ever submitted his name -> Devon automatically registers a seat via snapshot
        mara.joinLobby()
        await drainAsyncQueue()
        mara.dealRound(roundID: "round-auto-seat")
        await drainAsyncQueue()

        XCTAssertTrue(devon.isLocalSeated)
        XCTAssertEqual(devon.seats.filter { $0.id == "devon" }.count, 1)
    }

    func testCheckerFinding2LateJoinerDoesNotCapPriorCardWinsOrShowPhantomFiftyPercent() async {
        let bank = makeBank(count: 14)
        let bus = InMemorySharePlayBus15250()
        let host = ShowdownSharePlayViewModel15250(
            localPlayerID: "host",
            localNickname: "Maya",
            bank: bank,
            starterID: "host",
            transport: bus.makeEndpoint(peerID: "host"),
            randomSource: { 0.25 },
            winChanceRounds: 100
        )
        let p1 = ShowdownSharePlayViewModel15250(
            localPlayerID: "p1",
            localNickname: "Jordan",
            bank: bank,
            starterID: "host",
            transport: bus.makeEndpoint(peerID: "p1"),
            randomSource: { 0.25 },
            winChanceRounds: 100
        )

        host.joinLobby()
        p1.joinLobby()
        await drainAsyncQueue()
        host.dealRound(roundID: "round-f2")
        await drainAsyncQueue()

        // Cards 0..2: host wins 2, p1 wins 1; pause DURING reveal of card 2
        for cardIdx in 0..<3 {
            let answer = host.currentCard!.answer
            host.setLocalGuess(cardIdx == 2 ? max(1, answer - 10) : answer)
            p1.setLocalGuess(cardIdx == 2 ? answer : max(1, answer - 15))
            host.lockIn()
            p1.lockIn()
            await drainAsyncQueue()
            if cardIdx < 2 {
                host.advanceAfterReveal()
                await drainAsyncQueue()
            }
        }
        XCTAssertEqual(host.phase, .reveal)
        XCTAssertEqual(host.currentIndex, 2)

        // Late player joins while card 2 is in .reveal
        let late = ShowdownSharePlayViewModel15250(
            localPlayerID: "late",
            localNickname: "Devon",
            bank: bank,
            starterID: "host",
            transport: bus.makeEndpoint(peerID: "late"),
            randomSource: { 0.25 },
            winChanceRounds: 100
        )
        late.joinLobby()
        await drainAsyncQueue()

        let standingsDuringReveal = late.cardStandings
        let lateRow = standingsDuringReveal.first(where: { $0.name == "Devon" })
        let hostRow = standingsDuringReveal.first(where: { $0.name == "Maya" })
        XCTAssertEqual(hostRow?.cardsWon, 2)
        XCTAssertNil(lateRow?.last, "Late joiner during reveal must not carry a phantom pick column")

        // Advance to card 3: everyone plays card 3 on equal footing without dropping cards 0..2
        host.advanceAfterReveal()
        await drainAsyncQueue()
        let ans3 = host.currentCard!.answer
        host.setLocalGuess(max(1, ans3 - 20))
        p1.setLocalGuess(max(1, ans3 - 25))
        late.setLocalGuess(ans3)
        host.lockIn()
        p1.lockIn()
        late.lockIn()
        await drainAsyncQueue()

        XCTAssertEqual(host.cardStandings.first(where: { $0.name == "Maya" })?.cardsWon, 2)
        XCTAssertEqual(host.cardStandings.first(where: { $0.name == "Devon" })?.cardsWon, 1)
    }

    func testCheckerFinding3PlayerLeavingMidCardPreservesPriorWinsWithoutCappingRemainingCards() async {
        let bank = makeBank(count: 14)
        let bus = InMemorySharePlayBus15250()
        let host = ShowdownSharePlayViewModel15250(
            localPlayerID: "host",
            localNickname: "Maya",
            bank: bank,
            starterID: "host",
            transport: bus.makeEndpoint(peerID: "host"),
            randomSource: { 0.25 },
            winChanceRounds: 100
        )
        let guest = ShowdownSharePlayViewModel15250(
            localPlayerID: "guest",
            localNickname: "Jordan",
            bank: bank,
            starterID: "host",
            transport: bus.makeEndpoint(peerID: "guest"),
            randomSource: { 0.25 },
            winChanceRounds: 100
        )

        host.joinLobby()
        guest.joinLobby()
        await drainAsyncQueue()
        host.dealRound(roundID: "round-f3")
        await drainAsyncQueue()

        // Guest wins card 0 outright
        let ans0 = host.currentCard!.answer
        host.setLocalGuess(max(1, ans0 - 20))
        guest.setLocalGuess(ans0)
        host.lockIn()
        guest.lockIn()
        await drainAsyncQueue()
        host.advanceAfterReveal()
        await drainAsyncQueue()

        // Guest leaves on card 1; host plays cards 1 and 2 alone against Pure Luck
        guest.leaveGame()
        await drainAsyncQueue()
        for _ in 1...2 {
            host.setLocalGuess(host.currentCard!.answer)
            host.lockIn()
            await drainAsyncQueue()
            host.advanceAfterReveal()
            await drainAsyncQueue()
        }

        let hostRow = host.cardStandings.first(where: { $0.name == "Maya" })
        let guestRow = host.cardStandings.first(where: { $0.name == "Jordan" })
        XCTAssertEqual(guestRow?.cardsWon, 1)
        XCTAssertEqual(hostRow?.cardsWon, 2, "Departed seat must not cap card-win calculation for remaining cards")
    }

    func testCheckerFinding4StarterLeavingElectsNextStarterAndResetToLobbyClearsSession() async {
        let bank = makeBank(count: 14)
        let bus = InMemorySharePlayBus15250()
        let host = ShowdownSharePlayViewModel15250(
            localPlayerID: "host",
            localNickname: "Maya",
            bank: bank,
            starterID: "host",
            transport: bus.makeEndpoint(peerID: "host"),
            randomSource: { 0.25 },
            winChanceRounds: 100
        )
        let follower = ShowdownSharePlayViewModel15250(
            localPlayerID: "follower",
            localNickname: "Jordan",
            bank: bank,
            starterID: "host",
            transport: bus.makeEndpoint(peerID: "follower"),
            randomSource: { 0.25 },
            winChanceRounds: 100
        )

        host.joinLobby()
        follower.joinLobby()
        await drainAsyncQueue()
        host.dealRound(roundID: "round-f4")
        await drainAsyncQueue()

        follower.setLocalGuess(42)
        follower.lockIn()
        await drainAsyncQueue()

        // Host drops mid-card after follower locked in -> follower takes over as starter and reveals
        host.leaveGame()
        await drainAsyncQueue()

        XCTAssertTrue(follower.isStarter)
        XCTAssertEqual(follower.starterID, "follower")
        XCTAssertEqual(follower.phase, .reveal)

        follower.advanceAfterReveal()
        await drainAsyncQueue()
        XCTAssertEqual(follower.currentIndex, 1)

        // Ending the Apple session returns VM cleanly to .lobby and clears lobby participants
        follower.resetToLobby()
        XCTAssertEqual(follower.phase, .lobby)
        XCTAssertTrue(follower.cards.isEmpty)
        XCTAssertTrue(follower.lobbyMemberNames.isEmpty)
    }

    func testResetToLobbyClearsPriorLobbyParticipantsBeforeNewCallElection() async {
        let bank = makeBank(count: 14)
        let bus = InMemorySharePlayBus15250()
        let local = ShowdownSharePlayViewModel15250(
            localPlayerID: "zulu-local",
            localNickname: "Devon",
            bank: bank,
            transport: bus.makeEndpoint(peerID: "zulu-local"),
            randomSource: { 0.25 },
            winChanceRounds: 100
        )

        local.receive(.seatJoin(playerID: "alpha-old", nickname: "Alpha"))
        local.joinLobby()
        await drainAsyncQueue()
        XCTAssertEqual(local.starterID, "alpha-old")
        XCTAssertEqual(local.lobbyMemberNames, ["Alpha", "Devon"])

        local.dealRound(roundID: "round-old-call")
        await drainAsyncQueue()

        // Old call ends: reset must forget "alpha-old" before a second call joins
        local.resetToLobby()
        XCTAssertTrue(local.lobbyMemberNames.isEmpty)
        XCTAssertEqual(local.starterID, "zulu-local")

        local.receive(.seatJoin(playerID: "mike-new", nickname: "Mike"))
        local.joinLobby()
        await drainAsyncQueue()
        XCTAssertEqual(local.starterID, "mike-new")
        XCTAssertEqual(local.lobbyMemberNames, ["Mike", "Devon"])
    }

    func testQueuedSendFromEndedCallNeverCrossesIntoNewSession() async {
        final class BlockingTransport15250: ShowdownSharePlayTransport15250 {
            var onReceive: ((ShowdownSharePlayMessage15250) -> Void)?
            private(set) var delivered: [ShowdownSharePlayMessage15250] = []
            private var releaseFirst: CheckedContinuation<Void, Never>?
            private var onBlocked: CheckedContinuation<Void, Never>?
            private var firstBlocked = false

            func waitUntilBlocked() async {
                if releaseFirst != nil || delivered.count > 0 { return }
                await withCheckedContinuation { cont in
                    if releaseFirst != nil {
                        cont.resume()
                    } else {
                        onBlocked = cont
                    }
                }
            }

            func send(_ message: ShowdownSharePlayMessage15250) async {
                if !firstBlocked {
                    firstBlocked = true
                    await withCheckedContinuation { cont in
                        releaseFirst = cont
                        onBlocked?.resume()
                        onBlocked = nil
                    }
                }
                delivered.append(message)
            }

            func resumeBlockedSend() {
                releaseFirst?.resume()
                releaseFirst = nil
            }
        }

        let transport = BlockingTransport15250()
        let vm = ShowdownSharePlayViewModel15250(
            localPlayerID: "zulu-local",
            localNickname: "Devon",
            bank: makeBank(count: 14),
            transport: transport,
            randomSource: { 0.25 },
            winChanceRounds: 100
        )

        // First call send enters transport and blocks; follow-up message queues behind it
        vm.joinLobby(nickname: "CallOne")
        await transport.waitUntilBlocked()
        vm.receive(.seatJoin(playerID: "alpha-old", nickname: "OldPeer"))

        // Call ends before queued follow-up runs, then unblocks and a new call joins
        vm.resetToLobby()
        transport.resumeBlockedSend()
        vm.joinLobby(nickname: "CallTwo")
        await drainAsyncQueue()

        let joinedNicknames = transport.delivered.compactMap { msg -> String? in
            if case .seatJoin(_, let nickname) = msg { return nickname }
            return nil
        }
        XCTAssertTrue(joinedNicknames.contains("CallTwo"), "Expected CallTwo join to send: \(joinedNicknames)")
        XCTAssertEqual(joinedNicknames.filter { $0 == "CallOne" }.count, 1, "Only the already in-flight message may finish; queued CallOne follow-ups must be dropped on reset: \(joinedNicknames)")
        XCTAssertEqual(joinedNicknames.count, 2, "Queued follow-up from ended call must not leak after resetToLobby(): \(joinedNicknames)")
    }

    func testCheckerFinding5SimultaneousDealsConvergeDeterministically() async {
        let bank = makeBank(count: 14)
        let bus = InMemorySharePlayBus15250()
        let alpha = ShowdownSharePlayViewModel15250(
            localPlayerID: "alpha",
            localNickname: "Maya",
            bank: bank,
            starterID: "alpha",
            transport: bus.makeEndpoint(peerID: "alpha"),
            randomSource: { 0.25 },
            winChanceRounds: 100
        )
        let beta = ShowdownSharePlayViewModel15250(
            localPlayerID: "beta",
            localNickname: "Jordan",
            bank: bank,
            starterID: "beta",
            transport: bus.makeEndpoint(peerID: "beta"),
            randomSource: { 0.75 },
            winChanceRounds: 100
        )

        alpha.joinLobby()
        beta.joinLobby()
        await drainAsyncQueue()

        alpha.dealRound(roundID: "r-alpha")
        beta.dealRound(roundID: "r-beta")
        await drainAsyncQueue()

        XCTAssertEqual(alpha.roundID, "r-alpha")
        XCTAssertEqual(beta.roundID, "r-alpha")
        XCTAssertEqual(beta.starterID, "alpha")
    }

    func testCheckerFinding6OutOfOrderAndDuplicateMessagesAreIgnored() async {
        let bank = makeBank(count: 14)
        let bus = InMemorySharePlayBus15250()
        let host = ShowdownSharePlayViewModel15250(
            localPlayerID: "host",
            localNickname: "Maya",
            bank: bank,
            starterID: "host",
            transport: bus.makeEndpoint(peerID: "host"),
            randomSource: { 0.25 },
            winChanceRounds: 100
        )
        let guest = ShowdownSharePlayViewModel15250(
            localPlayerID: "guest",
            localNickname: "Jordan",
            bank: bank,
            starterID: "host",
            transport: bus.makeEndpoint(peerID: "guest"),
            randomSource: { 0.25 },
            winChanceRounds: 100
        )

        host.joinLobby()
        guest.joinLobby()
        await drainAsyncQueue()
        host.dealRound(roundID: "round-f6")
        await drainAsyncQueue()

        // Premature advanceCard while in .guess must not skip past reveal
        guest.receive(.advanceCard(roundID: "round-f6", nextCardIndex: 1))
        XCTAssertEqual(guest.phase, .guess)
        XCTAssertEqual(guest.currentIndex, 0)

        // Advance to card 1 cleanly
        host.lockIn()
        guest.lockIn()
        await drainAsyncQueue()
        host.advanceAfterReveal()
        await drainAsyncQueue()
        XCTAssertEqual(guest.currentIndex, 1)

        // Stale snapshot from card 0 or lower stateVersion must be rejected
        let staleSnap = ShowdownSharePlaySnapshot15250(
            roundID: "round-f6",
            starterID: "host",
            cards: host.cards,
            cardIDs: host.cards.map(\.id),
            luckGuesses: host.luckGuesses,
            currentIndex: 0,
            phase: .reveal,
            stateVersion: 1,
            seats: host.seats,
            lockedPlayerIDs: [],
            revealedGuessesByPlayerID: [:],
            history: host.history
        )
        guest.receive(.stateSnapshot(staleSnap))
        XCTAssertEqual(guest.currentIndex, 1)
        XCTAssertEqual(guest.phase, .guess)

        // Duplicate roundDealt for same roundID must be rejected
        guest.receive(.roundDealt(
            roundID: "round-f6",
            starterID: "host",
            cards: host.cards,
            cardIDs: host.cards.map(\.id),
            luckGuesses: host.luckGuesses,
            seats: host.seats,
            initialHistory: host.history
        ))
        XCTAssertEqual(guest.currentIndex, 1)
    }

    func testEarlyAdvanceHeldUntilRevealAndAdvanceSnapshotCatchesUpLaggingFollower() async {
        let bank = makeBank(count: 14)

        // (a) Early advanceCard arriving during .guess waits until reveal completes locally
        let busA = InMemorySharePlayBus15250()
        let hostA = ShowdownSharePlayViewModel15250(
            localPlayerID: "host",
            localNickname: "Maya",
            bank: bank,
            starterID: "host",
            transport: busA.makeEndpoint(peerID: "host"),
            randomSource: { 0.25 },
            winChanceRounds: 100
        )
        let guestA = ShowdownSharePlayViewModel15250(
            localPlayerID: "guest",
            localNickname: "Jordan",
            bank: bank,
            starterID: "host",
            transport: busA.makeEndpoint(peerID: "guest"),
            randomSource: { 0.25 },
            winChanceRounds: 100
        )
        hostA.joinLobby()
        guestA.joinLobby()
        await drainAsyncQueue()
        hostA.dealRound(roundID: "round-f6-hold")
        await drainAsyncQueue()

        guestA.receive(.advanceCard(roundID: "round-f6-hold", nextCardIndex: 1))
        XCTAssertEqual(guestA.phase, .guess)
        XCTAssertEqual(guestA.currentIndex, 0)

        hostA.lockIn()
        guestA.lockIn()
        await drainAsyncQueue()
        XCTAssertEqual(hostA.phase, .reveal)
        XCTAssertEqual(hostA.currentIndex, 0)
        // Reveal answer stays visible on the follower while holding the starter's early advance
        XCTAssertEqual(guestA.phase, .reveal)
        XCTAssertEqual(guestA.currentIndex, 0)
        XCTAssertTrue(guestA.hasPendingAdvanceFromStarter)

        guestA.consumePendingAdvance()
        XCTAssertEqual(guestA.phase, .guess)
        XCTAssertEqual(guestA.currentIndex, 1)
        XCTAssertFalse(guestA.hasPendingAdvanceFromStarter)

        // (b) Starter advance sends a snapshot that catches up a lagging follower who missed reveal
        let busB = InMemorySharePlayBus15250()
        let hostB = ShowdownSharePlayViewModel15250(
            localPlayerID: "host",
            localNickname: "Maya",
            bank: bank,
            starterID: "host",
            transport: busB.makeEndpoint(peerID: "host"),
            randomSource: { 0.25 },
            winChanceRounds: 100
        )
        let followerB = ShowdownSharePlayViewModel15250(
            localPlayerID: "follower",
            localNickname: "Jordan",
            bank: bank,
            starterID: "host",
            transport: busB.makeEndpoint(peerID: "follower"),
            randomSource: { 0.25 },
            winChanceRounds: 100
        )
        hostB.joinLobby()
        followerB.joinLobby()
        await drainAsyncQueue()
        hostB.dealRound(roundID: "round-f6-snap")
        await drainAsyncQueue()

        // Complete card 0 together
        hostB.lockIn()
        followerB.lockIn()
        await drainAsyncQueue()
        hostB.advanceAfterReveal()
        await drainAsyncQueue()
        XCTAssertEqual(followerB.currentIndex, 1)
        XCTAssertEqual(followerB.phase, .guess)

        // Simulate follower missing card 1 reveal messages while host reaches reveal and then advances
        busB.dropIncomingForPeerIDs.insert("follower")
        hostB.receive(.lockedIn(roundID: "round-f6-snap", cardIndex: 1, playerID: "host"))
        hostB.receive(.lockedIn(roundID: "round-f6-snap", cardIndex: 1, playerID: "follower"))
        hostB.receive(.guessReveal(roundID: "round-f6-snap", cardIndex: 1, playerID: "follower", guess: 62))
        await drainAsyncQueue()
        XCTAssertEqual(hostB.phase, .reveal)
        XCTAssertEqual(hostB.currentIndex, 1)
        XCTAssertEqual(followerB.phase, .guess)
        XCTAssertEqual(followerB.currentIndex, 1)

        busB.dropIncomingForPeerIDs.remove("follower")
        let priorLogCount = busB.sentWireLog.count
        hostB.advanceAfterReveal()
        await drainAsyncQueue()

        let sentSnapshots = busB.sentWireLog.dropFirst(priorLogCount).compactMap { entry -> ShowdownSharePlaySnapshot15250? in
            if case .stateSnapshot(let snap) = entry.message { return snap }
            return nil
        }
        XCTAssertEqual(sentSnapshots.last?.currentIndex, 2)
        XCTAssertEqual(sentSnapshots.last?.phase, .guess)
        XCTAssertEqual(followerB.currentIndex, 2)
        XCTAssertEqual(followerB.phase, .guess)
        XCTAssertEqual(followerB.seats, hostB.seats)
        XCTAssertEqual(followerB.history, hostB.history)
    }

    func testCheckerFinding7RevealRequestedSentBeforeGuessRevealAndPreRevealGuessRejected() async {
        let bank = makeBank(count: 14)
        let bus = InMemorySharePlayBus15250()
        let host = ShowdownSharePlayViewModel15250(
            localPlayerID: "host",
            localNickname: "Maya",
            bank: bank,
            starterID: "host",
            transport: bus.makeEndpoint(peerID: "host"),
            randomSource: { 0.25 },
            winChanceRounds: 100
        )
        let guest = ShowdownSharePlayViewModel15250(
            localPlayerID: "guest",
            localNickname: "Jordan",
            bank: bank,
            starterID: "host",
            transport: bus.makeEndpoint(peerID: "guest"),
            randomSource: { 0.25 },
            winChanceRounds: 100
        )

        host.joinLobby()
        guest.joinLobby()
        await drainAsyncQueue()
        host.dealRound(roundID: "round-f7")
        await drainAsyncQueue()

        // Premature guessReveal before revealRequested arrives must be dropped
        guest.receive(.guessReveal(roundID: "round-f7", cardIndex: 0, playerID: "host", guess: 12))
        XCTAssertNil(guest.revealedGuessesByPlayerID["host"])

        guest.lockIn()
        await drainAsyncQueue()
        host.setLocalGuess(44)
        host.lockIn()
        await drainAsyncQueue()

        let hostRevealReqIdx = bus.sentWireLog.firstIndex {
            if case .revealRequested("round-f7", 0) = $0.message { return true }
            return false
        }
        let hostGuessRevealIdx = bus.sentWireLog.firstIndex {
            if case .guessReveal("round-f7", 0, "host", _) = $0.message { return true }
            return false
        }
        XCTAssertNotNil(hostRevealReqIdx)
        XCTAssertNotNil(hostGuessRevealIdx)
        XCTAssertLessThan(hostRevealReqIdx!, hostGuessRevealIdx!)
    }

    func testCheckerFinding8FollowerWithEmptyOrMismatchedBankPlaysStartersDealtCards() async {
        let starterBank = makeBank(count: 14)
        let mismatchedFollowerBank = starterBank.map {
            RodeoCard14919(
                id: $0.id,
                cardId: $0.cardId,
                marketId: $0.marketId,
                outcomeId: $0.outcomeId,
                topic: $0.topic,
                prompt: $0.prompt,
                sub: $0.sub,
                answer: max(1, min(99, $0.answer + 11))
            )
        }
        let bus = InMemorySharePlayBus15250()
        let host = ShowdownSharePlayViewModel15250(
            localPlayerID: "host",
            localNickname: "Maya",
            bank: starterBank,
            starterID: "host",
            transport: bus.makeEndpoint(peerID: "host"),
            randomSource: { 0.25 },
            winChanceRounds: 100
        )
        let emptyBankFollower = ShowdownSharePlayViewModel15250(
            localPlayerID: "empty",
            localNickname: "Jordan",
            bank: [],
            starterID: "host",
            transport: bus.makeEndpoint(peerID: "empty"),
            randomSource: { 0.25 },
            winChanceRounds: 100
        )
        let mismatchedFollower = ShowdownSharePlayViewModel15250(
            localPlayerID: "mismatched",
            localNickname: "Devon",
            bank: mismatchedFollowerBank,
            starterID: "host",
            transport: bus.makeEndpoint(peerID: "mismatched"),
            randomSource: { 0.25 },
            winChanceRounds: 100
        )

        host.joinLobby()
        emptyBankFollower.joinLobby()
        mismatchedFollower.joinLobby()
        await drainAsyncQueue()
        host.dealRound(roundID: "round-f8")
        await drainAsyncQueue()

        XCTAssertEqual(emptyBankFollower.phase, .guess)
        XCTAssertEqual(emptyBankFollower.cards, host.cards)
        XCTAssertEqual(mismatchedFollower.currentCard?.answer, host.currentCard?.answer)
    }

    func testCheckerFinding9PureLuckDrawsPerCardAndFinalHeadlineMatchesCardsWon() async throws {
        let bank = makeBank(count: 14)
        let bus = InMemorySharePlayBus15250()
        var tick = 0
        let varyingRandom: () -> Double = {
            let values = [0.11, 0.73, 0.29, 0.87, 0.41, 0.63, 0.17, 0.91, 0.53, 0.37, 0.69]
            let v = values[tick % values.count]
            tick += 1
            return v
        }
        let host = ShowdownSharePlayViewModel15250(
            localPlayerID: "host",
            localNickname: "Maya",
            bank: bank,
            starterID: "host",
            transport: bus.makeEndpoint(peerID: "host"),
            randomSource: varyingRandom,
            winChanceRounds: 100
        )
        let guest = ShowdownSharePlayViewModel15250(
            localPlayerID: "guest",
            localNickname: "Jordan",
            bank: bank,
            starterID: "host",
            transport: bus.makeEndpoint(peerID: "guest"),
            randomSource: { 0.25 },
            winChanceRounds: 100
        )

        host.joinLobby()
        guest.joinLobby()
        await drainAsyncQueue()
        host.dealRound(roundID: "round-f9")
        await drainAsyncQueue()

        XCTAssertEqual(host.luckGuesses.count, ShowdownRules14919.cardsPerRound)
        XCTAssertGreaterThan(Set(host.luckGuesses).count, 1, "Pure Luck must draw afresh per card")
        XCTAssertEqual(host.luckGuesses, guest.luckGuesses)

        // Maya wins 6 cards narrowly; Jordan wins 4 cards closely and takes one huge outlier miss on card 0
        // so Jordan has LOWER average miss overall on cards 0..3 OR Maya wins more cards while Jordan has lower average:
        // Wait: Jordan guesses exact answer on 4 cards (miss 0) and misses 6 cards by 2 (avg 1.2),
        // while Maya guesses exact answer on 6 cards (miss 0) and misses 4 cards by 20 (avg 8.0)!
        for idx in 0..<ShowdownRules14919.cardsPerRound {
            let ans = host.currentCard!.answer
            if idx < 6 {
                host.setLocalGuess(ans)
                guest.setLocalGuess(ans >= 50 ? ans - 2 : ans + 2)
            } else {
                guest.setLocalGuess(ans)
                host.setLocalGuess(ans >= 50 ? ans - 20 : ans + 20)
            }
            host.lockIn()
            guest.lockIn()
            await drainAsyncQueue()
            host.advanceAfterReveal()
            await drainAsyncQueue()
        }

        XCTAssertEqual(host.phase, .final)
        XCTAssertEqual(host.cardStandings.first?.name, "Maya")
        XCTAssertEqual(host.cardWinners, ["Maya"], "Board leader and final headline must both use most cards won")

        #if canImport(UIKit)
        let sdVM = ShowdownViewModel14973(
            randomSource: { 0.25 },
            winChanceRounds: 100,
            initialBank: bank,
            initialPhase: .setup
        )
        let ax = try renderStringsInLightWindow(
            NavigationStack {
                ShowdownView14973(
                    viewModel: sdVM,
                    sharePlayViewModel: host,
                    sharePlayEnabled: true
                )
            },
            height: 844
        ).1.joined(separator: " | ")
        XCTAssertTrue(ax.contains("Maya wins"), "Final headline must name card winner Maya: \(ax)")
        XCTAssertTrue(ax.contains(ShowdownCopy14973.cardRuleLine))
        #endif
    }

    func testWinChancesMatchAcrossPhonesWithDifferentRandomStreams() async {
        let bank = makeBank(count: 14)
        let bus = InMemorySharePlayBus15250()
        var hostStep = 0.05
        var guestStep = 0.72
        let host = ShowdownSharePlayViewModel15250(
            localPlayerID: "host",
            localNickname: "Maya",
            bank: bank,
            starterID: "host",
            transport: bus.makeEndpoint(peerID: "host"),
            randomSource: {
                hostStep += 0.07
                return hostStep.truncatingRemainder(dividingBy: 1.0)
            },
            winChanceRounds: 200
        )
        let guest = ShowdownSharePlayViewModel15250(
            localPlayerID: "guest",
            localNickname: "Jordan",
            bank: bank,
            starterID: "host",
            transport: bus.makeEndpoint(peerID: "guest"),
            randomSource: {
                guestStep += 0.13
                return guestStep.truncatingRemainder(dividingBy: 1.0)
            },
            winChanceRounds: 200
        )

        host.joinLobby()
        guest.joinLobby()
        await drainAsyncQueue()
        host.dealRound(roundID: "round-seeded-chances")
        await drainAsyncQueue()

        for roundIdx in 0..<2 {
            host.setLocalGuess(roundIdx == 0 ? 48 : 63)
            guest.setLocalGuess(roundIdx == 0 ? 55 : 41)
            host.lockIn()
            guest.lockIn()
            await drainAsyncQueue()

            XCTAssertEqual(host.phase, .reveal)
            XCTAssertEqual(guest.phase, .reveal)
            XCTAssertEqual(host.history, guest.history, "Win chances must match without relying on snapshots at card \(roundIdx)")
            for seatIdx in 0..<host.seats.count {
                XCTAssertEqual(host.displayedChance(forSeat: seatIdx), guest.displayedChance(forSeat: seatIdx))
            }
            host.advanceAfterReveal()
            await drainAsyncQueue()
        }
    }

    #if canImport(UIKit)
    func testSystemBackDismissalLeavesSharePlaySession() async {
        DailyGameAXTreeCall227.ensureAutomationEnabled()
        let bank = makeBank(count: 14)
        let bus = InMemorySharePlayBus15250()
        let host = ShowdownSharePlayViewModel15250(
            localPlayerID: "host",
            localNickname: "Maya",
            bank: bank,
            starterID: "host",
            transport: bus.makeEndpoint(peerID: "host"),
            randomSource: { 0.25 },
            winChanceRounds: 100
        )
        let guest = ShowdownSharePlayViewModel15250(
            localPlayerID: "guest",
            localNickname: "Jordan",
            bank: bank,
            starterID: "host",
            transport: bus.makeEndpoint(peerID: "guest"),
            randomSource: { 0.25 },
            winChanceRounds: 100
        )
        host.joinLobby()
        guest.joinLobby()
        await drainAsyncQueue()
        host.dealRound(roundID: "round-system-back")
        await drainAsyncQueue()

        let sdVM = ShowdownViewModel14973(
            randomSource: { 0.25 },
            winChanceRounds: 100,
            initialBank: bank,
            initialPhase: .setup
        )
        let coordinator = ShowdownSharePlayCoordinator15250()
        let rootVC = UIViewController()
        let nav = UINavigationController(rootViewController: rootVC)
        let showdownHC = UIHostingController(
            rootView: ShowdownView14973(
                viewModel: sdVM,
                sharePlayViewModel: host,
                sharePlayCoordinator: coordinator,
                sharePlayEnabled: true
            )
            .environment(\.colorScheme, .light)
        )
        let bounds = CGRect(x: 0, y: 0, width: 390, height: 844)
        let scene = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first
        let previous = scene?.windows.first { $0.isKeyWindow }
        let window: UIWindow = scene.map { UIWindow(windowScene: $0) } ?? UIWindow(frame: bounds)
        window.frame = bounds
        window.rootViewController = nav
        window.isHidden = false
        window.makeKeyAndVisible()
        defer {
            window.isHidden = true
            window.rootViewController = nil
            previous?.makeKey()
        }

        nav.pushViewController(showdownHC, animated: false)
        for _ in 0..<4 {
            nav.view.layoutIfNeeded()
            RunLoop.current.run(until: Date().addingTimeInterval(0.05))
        }

        nav.popViewController(animated: false)
        for _ in 0..<6 {
            nav.view.layoutIfNeeded()
            RunLoop.current.run(until: Date().addingTimeInterval(0.05))
        }
        await drainAsyncQueue()

        let sentLeaves = bus.sentWireLog.contains { entry in
            if case .playerLeft(let playerID) = entry.message {
                return playerID == "host"
            }
            return false
        }
        XCTAssertTrue(sentLeaves, "System back dismissal must leave the SharePlay session")
        XCTAssertEqual(guest.seats.first(where: { $0.id == "host" })?.hasLeft, true)
    }

    func testKillSwitchOffLeavesShowdownAndPlayDoorUnchanged() throws {
        XCTAssertTrue(ShowdownSharePlayFeature15250.isEnabled)

        let vm = ShowdownViewModel14973(
            randomSource: { 0.25 },
            winChanceRounds: 100,
            initialBank: makeBank(count: 14),
            initialPhase: .setup
        )
        let showdownAX = try renderStringsInLightWindow(
            NavigationStack { ShowdownView14973(viewModel: vm, sharePlayEnabled: false) },
            height: 844
        ).1.joined(separator: " | ")
        XCTAssertTrue(showdownAX.contains(ShowdownCopy14973.dealTenCardsButton))
        XCTAssertFalse(showdownAX.contains(ShowdownSharePlayCopy15250.playOnSharePlayButton))
        XCTAssertFalse(showdownAX.contains(ShowdownSharePlayCopy15250.playOnSharePlaySubtitle))

        let playDoorOffAX = try renderStringsInLightWindow(
            NavigationStack {
                PlayDoorView14973(
                    isPlayedToday: true,
                    isSignedIn: true,
                    sharePlayEnabled: false,
                    isEligibleForSharePlay: true,
                    dailyDestination: { EmptyView() },
                    rodeoDestination: { EmptyView() },
                    showdownDestination: { EmptyView() }
                )
            },
            height: 844
        ).1.joined(separator: " | ")
        XCTAssertFalse(playDoorOffAX.contains(ShowdownSharePlayCopy15250.playOnSharePlayButton))

        let playDoorOnAX = try renderStringsInLightWindow(
            NavigationStack {
                PlayDoorView14973(
                    isPlayedToday: false,
                    isSignedIn: false,
                    sharePlayEnabled: true,
                    isEligibleForSharePlay: true,
                    dailyDestination: { EmptyView() },
                    rodeoDestination: { EmptyView() },
                    showdownDestination: { EmptyView() }
                )
            },
            height: 844
        ).1.joined(separator: " | ")
        XCTAssertTrue(playDoorOnAX.contains(ShowdownSharePlayCopy15250.playOnSharePlayButton))

        let showdownIneligibleAX = try renderStringsInLightWindow(
            NavigationStack { ShowdownView14973(viewModel: vm, sharePlayEnabled: true, isEligibleForSharePlay: false) },
            height: 844
        ).1.joined(separator: " | ")
        XCTAssertFalse(showdownIneligibleAX.contains(ShowdownSharePlayCopy15250.playOnSharePlayButton))
    }

    func testFailedStartAndFailedSendSurfacePlainErrorMessagesAndPlayDoorStaysPut() async throws {
        struct BoomError: LocalizedError {
            var errorDescription: String? { "Raw GroupActivities NSError -10814" }
        }

        let startFailCoordinator = ShowdownSharePlayCoordinator15250(
            startListening: false,
            startSharePlayHandler: { throw BoomError() }
        )
        await startFailCoordinator.startSharePlay()
        XCTAssertEqual(startFailCoordinator.lastErrorMessage, ShowdownSharePlayCopy15250.startFailedMessage)
        XCTAssertFalse(startFailCoordinator.lastErrorMessage?.contains("NSError") ?? true)
        XCTAssertFalse(startFailCoordinator.hasActiveSession)

        // Failed start renders plain error on Oddly Fun without pushing Showdown
        let playDoorFailAX = try renderStringsInLightWindow(
            NavigationStack {
                PlayDoorView14973(
                    isPlayedToday: true,
                    isSignedIn: true,
                    sharePlayEnabled: true,
                    isEligibleForSharePlay: true,
                    sharePlayCoordinator: startFailCoordinator,
                    dailyDestination: { EmptyView() },
                    rodeoDestination: { EmptyView() },
                    showdownDestination: { Text("SHOWDOWN_PUSHED_MARKER") }
                )
            },
            height: 844
        ).1.joined(separator: " | ")
        XCTAssertTrue(playDoorFailAX.contains(ShowdownSharePlayCopy15250.startFailedMessage), "Missing start error on Oddly Fun: \(playDoorFailAX)")
        XCTAssertFalse(playDoorFailAX.contains("SHOWDOWN_PUSHED_MARKER"), "Oddly Fun must not open Showdown when session is not active")

        // Failed start renders plain error on Showdown setup card
        let setupVM = ShowdownViewModel14973(
            randomSource: { 0.25 },
            winChanceRounds: 100,
            initialBank: makeBank(count: 14),
            initialPhase: .setup
        )
        let showdownFailAX = try renderStringsInLightWindow(
            NavigationStack {
                ShowdownView14973(
                    viewModel: setupVM,
                    sharePlayCoordinator: startFailCoordinator,
                    sharePlayEnabled: true,
                    isEligibleForSharePlay: true
                )
            },
            height: 844
        ).1.joined(separator: " | ")
        XCTAssertTrue(showdownFailAX.contains(ShowdownSharePlayCopy15250.startFailedMessage), "Missing start error on Showdown card: \(showdownFailAX)")

        // Failed send surfaces plain error inside the active SharePlay game view
        let sendFailCoordinator = ShowdownSharePlayCoordinator15250(
            startListening: false,
            sendHandler: { _ in throw BoomError() }
        )
        await sendFailCoordinator.send(.seatJoin(playerID: "host", nickname: "Maya"))
        XCTAssertEqual(sendFailCoordinator.lastErrorMessage, ShowdownSharePlayCopy15250.sendFailedMessage)
        XCTAssertFalse(sendFailCoordinator.lastErrorMessage?.contains("NSError") ?? true)

        let gameVM = ShowdownSharePlayViewModel15250(
            localPlayerID: "host",
            localNickname: "Maya",
            bank: makeBank(count: 14),
            starterID: "host"
        )
        let gameFailAX = try renderStringsInLightWindow(
            NavigationStack {
                ShowdownSharePlayGameView15250(
                    vm: gameVM,
                    errorMessage: sendFailCoordinator.lastErrorMessage,
                    onLeave: {}
                )
            },
            height: 844
        ).1.joined(separator: " | ")
        XCTAssertTrue(gameFailAX.contains(ShowdownSharePlayCopy15250.sendFailedMessage), "Missing send error on game view: \(gameFailAX)")

        // activationDisabled branch opens sharing sheet on Oddly Fun without error text or pushing Showdown
        let disabledCoordinator = ShowdownSharePlayCoordinator15250(
            startListening: false,
            startSharePlayHandler: { false }
        )
        await disabledCoordinator.startSharePlay()
        XCTAssertTrue(disabledCoordinator.showingSharingSheet)
        XCTAssertNil(disabledCoordinator.lastErrorMessage)
        XCTAssertFalse(disabledCoordinator.hasActiveSession)

        let playDoorDisabledAX = try renderStringsInLightWindow(
            NavigationStack {
                PlayDoorView14973(
                    isPlayedToday: true,
                    isSignedIn: true,
                    sharePlayEnabled: true,
                    isEligibleForSharePlay: true,
                    sharePlayCoordinator: disabledCoordinator,
                    dailyDestination: { EmptyView() },
                    rodeoDestination: { EmptyView() },
                    showdownDestination: { Text("SHOWDOWN_PUSHED_MARKER") }
                )
            },
            height: 844
        ).1.joined(separator: " | ")
        XCTAssertFalse(playDoorDisabledAX.contains("SHOWDOWN_PUSHED_MARKER"))
    }

    func testLeaveSessionDeliversPlayerLeftBeforeSessionTeardown() async throws {
        DailyGameAXTreeCall227.ensureAutomationEnabled()
        var sentMessages: [ShowdownSharePlayMessage15250] = []
        let coordinator = ShowdownSharePlayCoordinator15250(
            startListening: false,
            sendHandler: { message in
                try? await Task.sleep(for: .milliseconds(25))
                await MainActor.run {
                    sentMessages.append(message)
                }
            }
        )
        let bank = makeBank(count: 14)
        let vm = ShowdownSharePlayViewModel15250(
            localPlayerID: "back-player",
            localNickname: "Maya",
            bank: bank,
            starterID: "back-player",
            transport: coordinator,
            randomSource: { 0.25 },
            winChanceRounds: 100
        )
        vm.joinLobby()
        vm.dealRound(roundID: "round-leave-back")
        for _ in 0..<20 where sentMessages.count < 2 {
            try await Task.sleep(for: .milliseconds(25))
        }
        sentMessages.removeAll()

        let sdVM = ShowdownViewModel14973(
            randomSource: { 0.25 },
            winChanceRounds: 100,
            initialBank: bank,
            initialPhase: .setup
        )
        let rootVC = UIViewController()
        let nav = UINavigationController(rootViewController: rootVC)
        let showdownHC = UIHostingController(
            rootView: ShowdownView14973(
                viewModel: sdVM,
                sharePlayViewModel: vm,
                sharePlayCoordinator: coordinator,
                sharePlayEnabled: true
            )
            .environment(\.colorScheme, .light)
        )
        let bounds = CGRect(x: 0, y: 0, width: 390, height: 844)
        let scene = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first
        let previous = scene?.windows.first { $0.isKeyWindow }
        let window: UIWindow = scene.map { UIWindow(windowScene: $0) } ?? UIWindow(frame: bounds)
        window.frame = bounds
        window.rootViewController = nav
        window.isHidden = false
        window.makeKeyAndVisible()
        defer {
            window.isHidden = true
            window.rootViewController = nil
            previous?.makeKey()
        }

        nav.pushViewController(showdownHC, animated: false)
        for _ in 0..<4 {
            nav.view.layoutIfNeeded()
            RunLoop.current.run(until: Date().addingTimeInterval(0.05))
        }

        // System Back triggers `.onDisappear` -> `leaveSharePlayIfActive()`, which tears down synchronously
        // yet must still deliver `.playerLeft` once over the coordinator's real send path.
        nav.popViewController(animated: false)
        for _ in 0..<6 {
            nav.view.layoutIfNeeded()
            RunLoop.current.run(until: Date().addingTimeInterval(0.05))
        }
        let hasPlayerLeft: () -> Bool = {
            sentMessages.contains {
                if case .playerLeft(let id) = $0 { return id == "back-player" }
                return false
            }
        }
        for _ in 0..<40 where !hasPlayerLeft() {
            try await Task.sleep(for: .milliseconds(25))
        }

        XCTAssertFalse(coordinator.hasActiveSession)
        let playerLeftCount = sentMessages.filter {
            if case .playerLeft(let id) = $0 { return id == "back-player" }
            return false
        }.count
        XCTAssertEqual(playerLeftCount, 1, "Back dismissal must deliver .playerLeft once across teardown (sentMessages=\(sentMessages.count))")
    }

    func testSharingSheetHasSingleScreenOwnerBetweenPlayDoorAndShowdown() async {
        let coordinator = ShowdownSharePlayCoordinator15250(
            startListening: false,
            startSharePlayHandler: { false }
        )

        await coordinator.startSharePlay(from: .playDoor)
        XCTAssertTrue(coordinator.isPresentingSharingSheet(on: .playDoor))
        XCTAssertFalse(coordinator.isPresentingSharingSheet(on: .showdown))
        XCTAssertTrue(coordinator.showingSharingSheet)

        // Closing Showdown's flag while Play Door owns it must not steal/clear Play Door's sheet;
        // dismissing Play Door clears it cleanly.
        coordinator.setPresentingSharingSheet(false, on: .showdown)
        XCTAssertTrue(coordinator.isPresentingSharingSheet(on: .playDoor))
        coordinator.setPresentingSharingSheet(false, on: .playDoor)
        XCTAssertFalse(coordinator.isPresentingSharingSheet(on: .playDoor))
        XCTAssertFalse(coordinator.showingSharingSheet)

        await coordinator.startSharePlay(from: .showdown)
        XCTAssertTrue(coordinator.isPresentingSharingSheet(on: .showdown))
        XCTAssertFalse(coordinator.isPresentingSharingSheet(on: .playDoor))
    }

    func testLateFollowerPreservesHeldNextCardAcrossDelayedRevealSnapshotAndCatchesUpOnRealAdvance() async {
        let bank = makeBank(count: 14)
        let bus = InMemorySharePlayBus15250()
        let host = ShowdownSharePlayViewModel15250(
            localPlayerID: "host",
            localNickname: "Maya",
            bank: bank,
            starterID: "host",
            transport: bus.makeEndpoint(peerID: "host"),
            randomSource: { 0.25 },
            winChanceRounds: 100
        )
        let follower = ShowdownSharePlayViewModel15250(
            localPlayerID: "follower",
            localNickname: "Devon",
            bank: bank,
            starterID: "host",
            transport: bus.makeEndpoint(peerID: "follower"),
            randomSource: { 0.25 },
            winChanceRounds: 100
        )

        host.joinLobby()
        follower.joinLobby()
        await drainAsyncQueue()
        host.dealRound(roundID: "round-late-follower")
        await drainAsyncQueue()

        // Follower holds early advanceCard(1) while still on card 0 .guess,
        // then receives the delayed same-card reveal snapshot -> must show card 0 reveal AND keep Next Card active.
        follower.receive(.advanceCard(roundID: "round-late-follower", nextCardIndex: 1))
        XCTAssertEqual(follower.phase, .guess)

        host.lockIn()
        follower.receive(.stateSnapshot(ShowdownSharePlaySnapshot15250(
            roundID: "round-late-follower",
            starterID: "host",
            cards: host.cards,
            cardIDs: host.cards.map(\.id),
            luckGuesses: host.luckGuesses,
            currentIndex: 0,
            phase: .reveal,
            stateVersion: 1,
            seats: host.seats,
            lockedPlayerIDs: ["host", "follower"],
            revealedGuessesByPlayerID: ["host": 50, "follower": 45],
            history: host.history
        )))
        XCTAssertEqual(follower.currentIndex, 0)
        XCTAssertEqual(follower.phase, .reveal)
        XCTAssertTrue(follower.hasPendingAdvanceFromStarter, "Same-card reveal snapshot must preserve held Next Card action")

        // Real starter `advanceAfterReveal()` sends both .advanceCard and .stateSnapshot -> late follower catches up cleanly to card 1 .guess.
        host.requestReveal()
        host.receive(.guessReveal(roundID: "round-late-follower", cardIndex: 0, playerID: "follower", guess: 45))
        await drainAsyncQueue()
        XCTAssertEqual(host.phase, .reveal)
        host.advanceAfterReveal()
        await drainAsyncQueue()
        XCTAssertEqual(host.currentIndex, 1)
        XCTAssertEqual(follower.currentIndex, 1)
        XCTAssertEqual(follower.phase, .guess)
        XCTAssertFalse(follower.hasPendingAdvanceFromStarter)
    }

    // MARK: - Three Phone-Width Light Mode Pictures (#15250)

    func testExportsThreeSharePlayShowdownPhonePicturesLight390pt() async throws {
        let outDir = URL(fileURLWithPath: "/tmp/renders-15250", isDirectory: true)
        try FileManager.default.createDirectory(at: outDir, withIntermediateDirectories: true)

        let bank = makeBank(count: 14)

        // 1. First screen with Play on SharePlay button + subtitle above Deal ten cards
        do {
            let sdVM = ShowdownViewModel14973(
                randomSource: { 0.25 },
                winChanceRounds: 100,
                initialBank: bank,
                initialPhase: .setup
            )
            let spVM = ShowdownSharePlayViewModel15250(
                localPlayerID: "host",
                localNickname: "Maya",
                bank: bank,
                starterID: "host",
                randomSource: { 0.25 },
                winChanceRounds: 100
            )
            let view = NavigationStack {
                ShowdownView14973(
                    viewModel: sdVM,
                    sharePlayViewModel: spVM,
                    sharePlayEnabled: true,
                    isEligibleForSharePlay: true
                )
            }
            let (image, ax) = try renderStringsInLightWindow(view, height: 844, writeTo: outDir.appendingPathComponent("showdown-shareplay-15250-1-first-screen.png"))
            let joined = ax.joined(separator: " | ")
            XCTAssertTrue(joined.contains(ShowdownSharePlayCopy15250.playOnSharePlayButton), "Missing Play on SharePlay: \(joined)")
            XCTAssertTrue(joined.contains(ShowdownSharePlayCopy15250.playOnSharePlaySubtitle), "Missing subtitle: \(joined)")
            XCTAssertTrue(joined.contains(ShowdownCopy14973.dealTenCardsButton), "Missing Deal ten cards: \(joined)")
            let ellipses = try DailyGameAXTreeCall227.drawnEllipsisLines(in: image)
            XCTAssertTrue(ellipses.isEmpty, "Unexpected ellipsis in first screen: \(ellipses)")
        }

        // Play through cards 0..2 with 3 players for pictures 2 and 3
        let bus = InMemorySharePlayBus15250()
        let host = ShowdownSharePlayViewModel15250(
            localPlayerID: "host",
            localNickname: "Maya",
            bank: bank,
            starterID: "host",
            transport: bus.makeEndpoint(peerID: "host"),
            randomSource: { 0.25 },
            winChanceRounds: 200
        )
        let p2 = ShowdownSharePlayViewModel15250(
            localPlayerID: "p2",
            localNickname: "Jordan",
            bank: bank,
            starterID: "host",
            transport: bus.makeEndpoint(peerID: "p2"),
            randomSource: { 0.25 },
            winChanceRounds: 200
        )
        let p3 = ShowdownSharePlayViewModel15250(
            localPlayerID: "p3",
            localNickname: "Devon",
            bank: bank,
            starterID: "host",
            transport: bus.makeEndpoint(peerID: "p3"),
            randomSource: { 0.25 },
            winChanceRounds: 200
        )
        host.joinLobby()
        p2.joinLobby()
        p3.joinLobby()
        await drainAsyncQueue()
        host.dealRound(roundID: "round-pic")
        await drainAsyncQueue()

        for (i, g) in [(28, 42, 60), (54, 65, 58), (44, 49, 55)].enumerated() {
            host.setLocalGuess(g.0)
            p2.setLocalGuess(g.1)
            p3.setLocalGuess(g.2)
            host.lockIn()
            p2.lockIn()
            p3.lockIn()
            await drainAsyncQueue()
            XCTAssertEqual(host.phase, .reveal, "Card \(i) did not reveal")
            host.advanceAfterReveal()
            await drainAsyncQueue()
        }

        // Card 4 in .guess rendered via an isolated bus so .onDisappear cleanup on Picture 2 does not leave Picture 3's host
        do {
            let bus2 = InMemorySharePlayBus15250()
            let host2 = ShowdownSharePlayViewModel15250(
                localPlayerID: "host",
                localNickname: "Maya",
                bank: bank,
                starterID: "host",
                transport: bus2.makeEndpoint(peerID: "host"),
                randomSource: { 0.25 },
                winChanceRounds: 200
            )
            let p2_2 = ShowdownSharePlayViewModel15250(
                localPlayerID: "p2",
                localNickname: "Jordan",
                bank: bank,
                starterID: "host",
                transport: bus2.makeEndpoint(peerID: "p2"),
                randomSource: { 0.25 },
                winChanceRounds: 200
            )
            let p3_2 = ShowdownSharePlayViewModel15250(
                localPlayerID: "p3",
                localNickname: "Devon",
                bank: bank,
                starterID: "host",
                transport: bus2.makeEndpoint(peerID: "p3"),
                randomSource: { 0.25 },
                winChanceRounds: 200
            )
            host2.joinLobby()
            p2_2.joinLobby()
            p3_2.joinLobby()
            await drainAsyncQueue()
            host2.dealRound(roundID: "round-pic-guess")
            await drainAsyncQueue()
            for g in [(28, 42, 60), (54, 65, 58), (44, 49, 55)] {
                host2.setLocalGuess(g.0)
                p2_2.setLocalGuess(g.1)
                p3_2.setLocalGuess(g.2)
                host2.lockIn()
                p2_2.lockIn()
                p3_2.lockIn()
                await drainAsyncQueue()
                host2.advanceAfterReveal()
                await drainAsyncQueue()
            }
            host2.setLocalGuess(64)
            p2_2.setLocalGuess(57)
            p2_2.lockIn()
            p3_2.setLocalGuess(71)
            p3_2.lockIn()
            await drainAsyncQueue()

            let sdVM = ShowdownViewModel14973(
                randomSource: { 0.25 },
                winChanceRounds: 100,
                initialBank: bank,
                initialPhase: .setup
            )
            let view = NavigationStack {
                ShowdownView14973(
                    viewModel: sdVM,
                    sharePlayViewModel: host2,
                    sharePlayCoordinator: ShowdownSharePlayCoordinator15250(),
                    sharePlayEnabled: true
                )
            }
            let (image, ax) = try renderStringsInLightWindow(view, height: 844, writeTo: outDir.appendingPathComponent("showdown-shareplay-15250-2-card-locked-in.png"))
            let joined = ax.joined(separator: " | ")
            XCTAssertTrue(joined.contains("2 of 3 locked in"), "Missing locked-in count: \(joined)")
            let ellipses = try DailyGameAXTreeCall227.drawnEllipsisLines(in: image)
            XCTAssertTrue(ellipses.isEmpty, "Unexpected ellipsis in card screen: \(ellipses)")
        }

        // Card 4 locked-in and reveal for Picture 3
        host.setLocalGuess(64)
        p2.setLocalGuess(57)
        p2.lockIn()
        p3.setLocalGuess(71)
        p3.lockIn()
        await drainAsyncQueue()
        host.lockIn()
        await drainAsyncQueue()
        XCTAssertEqual(host.phase, .reveal)

        do {
            let sdVM = ShowdownViewModel14973(
                randomSource: { 0.25 },
                winChanceRounds: 100,
                initialBank: bank,
                initialPhase: .setup
            )
            let view = NavigationStack {
                ShowdownView14973(
                    viewModel: sdVM,
                    sharePlayViewModel: host,
                    sharePlayEnabled: true
                )
            }
            let (image, ax) = try renderStringsInLightWindow(view, height: 960, writeTo: outDir.appendingPathComponent("showdown-shareplay-15250-3-reveal.png"))
            let joined = ax.joined(separator: " | ")
            XCTAssertTrue(joined.contains("is what the world gives it"), "Missing reveal caption: \(joined)")
            XCTAssertTrue(joined.contains(ShowdownRules14919.pureLuck), "Missing Pure Luck row: \(joined)")
            let ellipses = try DailyGameAXTreeCall227.drawnEllipsisLines(in: image)
            XCTAssertTrue(ellipses.isEmpty, "Unexpected ellipsis in reveal screen: \(ellipses)")
        }
    }

    private func renderStringsInLightWindow<V: View>(
        _ view: V,
        width: CGFloat = 390,
        height: CGFloat = 844,
        writeTo fileURL: URL? = nil
    ) throws -> (UIImage, [String]) {
        DailyGameAXTreeCall227.ensureAutomationEnabled()
        let host = UIHostingController(
            rootView: view
                .environment(\.colorScheme, .light)
                .environment(\.dynamicTypeSize, .large)
        )
        host.overrideUserInterfaceStyle = .light
        let bounds = CGRect(x: 0, y: 0, width: width, height: height)
        let scene = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first
        let previous = scene?.windows.first { $0.isKeyWindow }
        let window: UIWindow = scene.map { UIWindow(windowScene: $0) } ?? UIWindow(frame: bounds)
        window.frame = bounds
        window.overrideUserInterfaceStyle = .light
        host.view.frame = window.bounds
        window.rootViewController = host
        window.isHidden = false
        window.makeKeyAndVisible()
        defer {
            window.isHidden = true
            window.rootViewController = nil
            previous?.makeKey()
        }
        for _ in 0..<4 {
            host.view.setNeedsLayout()
            host.view.layoutIfNeeded()
            RunLoop.current.run(until: Date().addingTimeInterval(0.05))
        }
        let axStrings = DailyGameAXTreeCall227.strings(in: window)
        let fmt = UIGraphicsImageRendererFormat.default()
        fmt.scale = 3
        let image = UIGraphicsImageRenderer(size: bounds.size, format: fmt).image { _ in
            _ = host.view.drawHierarchy(in: host.view.bounds, afterScreenUpdates: true)
        }
        if let fileURL, let png = image.pngData() {
            try png.write(to: fileURL)
        }
        return (image, axStrings)
    }
    #endif

    func testItem7SharePlayDropsPlaceholderCardsFromBankAndIncomingDeal15868() {
        let bad = RodeoCard14919(id: "sp-bad", topic: .sports, prompt: "TBD", sub: "", answer: 50)
        let good = (0..<10).map { i in
            RodeoCard14919(id: "sp-\(i)", topic: .sports, prompt: "Readable SharePlay card #\(i).", sub: "Made-up sub.", answer: 40 + i)
        }
        let starter = ShowdownSharePlayViewModel15250(
            localPlayerID: "p1",
            localNickname: "Maya",
            bank: [bad] + good,
            winChanceRounds: 10
        )
        XCTAssertEqual(starter.bank.count, 10)
        starter.dealRound(roundID: "sp-r1")
        XCTAssertEqual(starter.cards.count, 10)
        XCTAssertFalse(starter.cards.contains(where: { $0.id == "sp-bad" }))

        let follower = ShowdownSharePlayViewModel15250(localPlayerID: "p2", localNickname: "Devon", winChanceRounds: 10)
        var badDeal = good
        badDeal[0] = bad
        follower.receive(.roundDealt(
            roundID: "sp-r2",
            starterID: "p1",
            cards: badDeal,
            cardIDs: badDeal.map(\.id),
            luckGuesses: Array(repeating: 50, count: 10),
            seats: [],
            initialHistory: []
        ))
        XCTAssertEqual(follower.phase, .lobby, "Incoming SharePlay deal holding an unreadable card must not open")
    }
}
