import Combine
import Foundation
@preconcurrency import GroupActivities

/// Message transport abstraction for Showdown on SharePlay (#15250),
/// backed by `GroupSessionMessenger` in production and in-memory buses in unit tests.
protocol ShowdownSharePlayTransport15250: AnyObject {
    var onReceive: ((ShowdownSharePlayMessage15250) -> Void)? { get set }
    func send(_ message: ShowdownSharePlayMessage15250) async
}

/// Live `GroupActivities` bridge for multi-device Showdown (#15250, Call 253).
/// Manages session discovery, activation / fallback sharing sheet presentation,
/// participant departure, and `GroupSessionMessenger` delivery.
final class ShowdownSharePlayCoordinator15250: ObservableObject, ShowdownSharePlayTransport15250 {
    static let shared = ShowdownSharePlayCoordinator15250()

    @Published private(set) var isEligibleForGroupSession: Bool = false
    @Published private(set) var hasActiveSession: Bool = false
    @Published var showingSharingSheet: Bool = false
    @Published private(set) var lastErrorMessage: String?

    var onReceive: ((ShowdownSharePlayMessage15250) -> Void)?
    var onParticipantLeft: ((String) -> Void)?

    private var observer: GroupStateObserver?
    private var cancellables: Set<AnyCancellable> = []
    private var sessionListenerTask: Task<Void, Never>?
    private var messageTask: Task<Void, Never>?
    private var participantsTask: Task<Void, Never>?
    private var stateTask: Task<Void, Never>?
    private var activeSession: GroupSession<ShowdownSharePlayActivity15250>?
    private var messenger: GroupSessionMessenger?
    private var knownParticipantIDs: Set<String> = []

    init(startListening: Bool = true) {
        guard ShowdownSharePlayFeature15250.isEnabled else {
            self.isEligibleForGroupSession = false
            return
        }
        let groupObserver = GroupStateObserver()
        self.observer = groupObserver
        self.isEligibleForGroupSession = groupObserver.isEligibleForGroupSession
        groupObserver.$isEligibleForGroupSession
            .receive(on: DispatchQueue.main)
            .sink { [weak self] eligible in
                self?.isEligibleForGroupSession = eligible
            }
            .store(in: &cancellables)
        if startListening {
            startSessionListenerIfNeeded()
        }
    }

    deinit {
        sessionListenerTask?.cancel()
        messageTask?.cancel()
        participantsTask?.cancel()
        stateTask?.cancel()
    }

    func startSessionListenerIfNeeded() {
        guard ShowdownSharePlayFeature15250.isEnabled, sessionListenerTask == nil else { return }
        sessionListenerTask = Task { @MainActor [weak self] in
            for await session in ShowdownSharePlayActivity15250.sessions() {
                guard let self, !Task.isCancelled else { break }
                self.configureSession(session)
            }
        }
    }

    @MainActor
    func startSharePlay() async {
        guard ShowdownSharePlayFeature15250.isEnabled else { return }
        lastErrorMessage = nil
        let activity = ShowdownSharePlayActivity15250()
        switch await activity.prepareForActivation() {
        case .activationPreferred:
            do {
                _ = try await activity.activate()
            } catch {
                lastErrorMessage = error.localizedDescription
            }
        case .activationDisabled:
            showingSharingSheet = true
        case .cancelled:
            break
        @unknown default:
            showingSharingSheet = true
        }
    }

    @MainActor
    func leaveSession() {
        activeSession?.leave()
        teardownActiveSession()
    }

    func send(_ message: ShowdownSharePlayMessage15250) async {
        guard let messenger else { return }
        do {
            try await messenger.send(message)
        } catch {
            await MainActor.run {
                self.lastErrorMessage = error.localizedDescription
            }
        }
    }

    @MainActor
    private func configureSession(_ session: GroupSession<ShowdownSharePlayActivity15250>) {
        teardownActiveSession()
        activeSession = session
        let messenger = GroupSessionMessenger(session: session)
        self.messenger = messenger
        self.hasActiveSession = true
        self.knownParticipantIDs = Set(session.activeParticipants.map { $0.id.uuidString })

        stateTask = Task { @MainActor [weak self] in
            for await state in session.$state.values {
                guard let self, !Task.isCancelled else { break }
                if case .invalidated = state {
                    self.teardownActiveSession()
                    break
                }
            }
        }

        participantsTask = Task { @MainActor [weak self] in
            for await participants in session.$activeParticipants.values {
                guard let self, !Task.isCancelled else { break }
                let currentIDs = Set(participants.map { $0.id.uuidString })
                let departed = self.knownParticipantIDs.subtracting(currentIDs)
                self.knownParticipantIDs = currentIDs
                for id in departed {
                    self.onParticipantLeft?(id)
                }
            }
        }

        messageTask = Task { @MainActor [weak self] in
            for await (message, _) in messenger.messages(of: ShowdownSharePlayMessage15250.self) {
                guard let self, !Task.isCancelled else { break }
                self.onReceive?(message)
            }
        }

        session.join()
    }

    @MainActor
    private func teardownActiveSession() {
        messageTask?.cancel()
        participantsTask?.cancel()
        stateTask?.cancel()
        messageTask = nil
        participantsTask = nil
        stateTask = nil
        activeSession = nil
        messenger = nil
        knownParticipantIDs.removeAll()
        hasActiveSession = false
    }
}

/// Synchronized state machine for a multi-phone Showdown game over SharePlay (#15250, Call 253).
/// Pure rules come from `ShowdownRules14919` and `RodeoRules14919` without touching `ShowdownViewModel14973`.
final class ShowdownSharePlayViewModel15250: ObservableObject {
    typealias RandomSource = () -> Double

    @Published private(set) var phase: ShowdownSharePlayPhase15250
    @Published private(set) var roundID: String
    @Published private(set) var starterID: String
    @Published private(set) var bank: [RodeoCard14919]
    @Published private(set) var cards: [RodeoCard14919]
    @Published private(set) var currentIndex: Int
    @Published private(set) var seats: [ShowdownSharePlaySeatState15250]
    @Published private(set) var lockedPlayerIDs: Set<String>
    @Published private(set) var revealedGuessesByPlayerID: [String: Int]
    @Published private(set) var history: [[Double]]
    @Published var localNickname: String
    @Published private(set) var localGuess: Int

    let localPlayerID: String
    private weak var transport: ShowdownSharePlayTransport15250?
    private let randomSource: RandomSource
    private let winChanceRounds: Int
    private var lobbyParticipants: [(id: String, nickname: String)] = []
    private var revealTriggeredForIndex: Int?
    private var pendingSendTask: Task<Void, Never>?

    init(
        localPlayerID: String = UUID().uuidString,
        localNickname: String = "",
        bank: [RodeoCard14919] = [],
        phase: ShowdownSharePlayPhase15250 = .lobby,
        starterID: String? = nil,
        transport: ShowdownSharePlayTransport15250? = nil,
        randomSource: @escaping RandomSource = { Double.random(in: 0..<1) },
        winChanceRounds: Int = ShowdownViewModel14973.defaultMonteCarloRounds
    ) {
        self.localPlayerID = localPlayerID
        self.localNickname = String(localNickname.prefix(ShowdownRules14919.maxNameLength))
        self.bank = bank
        self.phase = phase
        self.roundID = ""
        self.starterID = starterID ?? localPlayerID
        self.cards = []
        self.currentIndex = 0
        self.seats = []
        self.lockedPlayerIDs = []
        self.revealedGuessesByPlayerID = [:]
        self.history = []
        self.localGuess = ShowdownRules14919.pureLuckGuess
        self.transport = transport
        self.randomSource = randomSource
        self.winChanceRounds = winChanceRounds

        transport?.onReceive = { [weak self] message in
            self?.receive(message)
        }
    }

    var hasTransport: Bool {
        transport != nil
    }

    func attachTransport(_ transport: ShowdownSharePlayTransport15250) {
        self.transport = transport
        transport.onReceive = { [weak self] message in
            self?.receive(message)
        }
    }

    func updateBank(_ newBank: [RodeoCard14919]) {
        self.bank = newBank
    }

    // MARK: - Derived State

    var isStarter: Bool {
        starterID == localPlayerID
    }

    var currentCard: RodeoCard14919? {
        guard currentIndex >= 0 && currentIndex < cards.count else { return nil }
        return cards[currentIndex]
    }

    var activeHumanSeats: [ShowdownSharePlaySeatState15250] {
        seats.filter { !$0.isLuck && !$0.hasLeft }
    }

    var humanPlayerCount: Int {
        seats.filter { !$0.isLuck }.count
    }

    var activeHumanCount: Int {
        activeHumanSeats.count
    }

    var lockedActiveHumanCount: Int {
        let activeIDs = Set(activeHumanSeats.map(\.id))
        return lockedPlayerIDs.intersection(activeIDs).count
    }

    var isLocalLockedIn: Bool {
        lockedPlayerIDs.contains(localPlayerID)
    }

    var isLocalSeated: Bool {
        seats.contains(where: { $0.id == localPlayerID && !$0.hasLeft })
    }

    var lobbyMemberNames: [String] {
        lobbyParticipants.enumerated().map { idx, entry in
            ShowdownRules14919.seatName(entry.nickname, seat: idx)
        }
    }

    var luckPool: [Int] {
        ShowdownRules14919.luckPool(answers: bank.map(\.answer))
    }

    var standingsRows: [ShowdownStanding14919] {
        let raw = ShowdownRules14919.standingsByAverage(seats.map(\.asSeat14919))
        return raw.map { row in
            let seat = seats[row.seat]
            let answeredCurrentCard = phase == .reveal
                && !seat.hasLeft
                && seat.misses.count == currentIndex + 1
            return ShowdownStanding14919(
                seat: row.seat,
                name: row.name,
                isLuck: row.isLuck,
                average: row.average,
                last: answeredCurrentCard ? row.last : nil
            )
        }
    }

    var cardStandings: [ShowdownRules14919.CardStanding] {
        let raw = ShowdownRules14919.standingsByCards(seats.map(\.asSeat14919))
        return raw.map { row in
            let seat = seats[row.seat]
            let answeredCurrentCard = phase == .reveal
                && !seat.hasLeft
                && seat.misses.count == currentIndex + 1
            return ShowdownRules14919.CardStanding(
                seat: row.seat,
                name: row.name,
                isLuck: row.isLuck,
                cardsWon: row.cardsWon,
                totalMiss: row.totalMiss,
                average: row.average,
                last: answeredCurrentCard ? row.last : nil,
                wonLast: answeredCurrentCard && row.wonLast
            )
        }
    }

    var saidGuessesBySeat: [Int]? {
        guard phase == .reveal, !seats.isEmpty else { return nil }
        return seats.map { seat in
            if seat.isLuck {
                return ShowdownRules14919.pureLuckGuess
            }
            return revealedGuessesByPlayerID[seat.id] ?? ShowdownRules14919.pureLuckGuess
        }
    }

    var cardsRemainForBoard: Bool {
        phase == .guess || currentIndex + 1 < ShowdownRules14919.cardsPerRound
    }

    var showBoardInPlay: Bool {
        phase == .reveal || (phase == .guess && currentIndex > 0)
    }

    var roundWinners: [String] {
        ShowdownRules14919.winners(seats.map(\.asSeat14919))
    }

    var winningAverageMiss: Double? {
        seats.map(\.asSeat14919).compactMap { ShowdownRules14919.averageMiss($0.misses) }.min()
    }

    func displayedChance(forSeat seatIndex: Int) -> Int? {
        guard let latest = history.last, seatIndex >= 0 && seatIndex < latest.count else { return nil }
        return ShowdownRules14919.displayedChances(latest, cardsRemain: cardsRemainForBoard)[seatIndex]
    }

    func chanceDelta(forSeat seatIndex: Int) -> Int? {
        guard phase == .reveal || phase == .final,
              history.count > 1,
              let latest = history.last,
              seatIndex >= 0 && seatIndex < latest.count
        else {
            return nil
        }
        let previous = history[history.count - 2]
        guard seatIndex < previous.count else { return nil }
        let current = ShowdownRules14919.displayedChances(latest, cardsRemain: cardsRemainForBoard)[seatIndex]
        let prior = ShowdownRules14919.displayedChances(previous, cardsRemain: true)[seatIndex]
        return current - prior
    }

    // MARK: - Local Actions

    func updateLocalNickname(_ value: String) {
        localNickname = String(value.prefix(ShowdownRules14919.maxNameLength))
    }

    func setLocalGuess(_ value: Int) {
        guard phase == .guess else { return }
        localGuess = min(99, max(1, value))
    }

    func joinLobby(nickname: String? = nil) {
        if let nickname {
            updateLocalNickname(nickname)
        }
        let msg = ShowdownSharePlayMessage15250.seatJoin(playerID: localPlayerID, nickname: localNickname)
        dispatch(msg)
    }

    func dealRound(seenIds: [String] = [], roundID newRoundID: String = UUID().uuidString) {
        guard bank.count >= ShowdownRules14919.cardsPerRound else { return }
        if !lobbyParticipants.contains(where: { $0.id == localPlayerID }) {
            lobbyParticipants.insert((id: localPlayerID, nickname: localNickname), at: 0)
        }
        let cappedHumans = Array(lobbyParticipants.prefix(ShowdownRules14919.maxPlayers))
        var freshSeats: [ShowdownSharePlaySeatState15250] = cappedHumans.enumerated().map { idx, entry in
            ShowdownSharePlaySeatState15250(
                id: entry.id,
                name: ShowdownRules14919.seatName(entry.nickname, seat: idx),
                misses: [],
                isLuck: false,
                hasLeft: false
            )
        }
        freshSeats.append(
            ShowdownSharePlaySeatState15250(
                id: "pure-luck",
                name: ShowdownRules14919.pureLuck,
                misses: [],
                isLuck: true,
                hasLeft: false
            )
        )

        let indices = ShowdownRules14919.dealRound(
            bankIds: bank.map(\.id),
            seenIds: seenIds,
            random: randomSource
        )
        let dealtCards = indices.compactMap { ($0 >= 0 && $0 < bank.count) ? bank[$0] : nil }
        guard dealtCards.count == ShowdownRules14919.cardsPerRound else { return }

        let initialChances = ShowdownRules14919.winChances(
            seats: freshSeats.map(\.asSeat14919),
            remaining: ShowdownRules14919.cardsPerRound,
            pool: luckPool,
            random: randomSource,
            rounds: winChanceRounds
        )

        let msg = ShowdownSharePlayMessage15250.roundDealt(
            roundID: newRoundID,
            starterID: localPlayerID,
            cardIDs: dealtCards.map(\.id),
            seats: freshSeats,
            initialHistory: [initialChances]
        )
        dispatch(msg)
    }

    /// Sends only `.lockedIn(roundID:cardIndex:playerID:)` with zero guess data.
    func lockIn() {
        guard phase == .guess, isLocalSeated, !isLocalLockedIn else { return }
        let msg = ShowdownSharePlayMessage15250.lockedIn(
            roundID: roundID,
            cardIndex: currentIndex,
            playerID: localPlayerID
        )
        dispatch(msg)
    }

    /// Triggers guess reveal across all devices (host button tap or auto on all locked in).
    func requestReveal() {
        guard phase == .guess, isStarter, revealTriggeredForIndex != currentIndex else { return }
        revealTriggeredForIndex = currentIndex
        dispatch(.revealRequested(roundID: roundID, cardIndex: currentIndex))
    }

    func advanceAfterReveal() {
        guard phase == .reveal, isStarter else { return }
        dispatch(.advanceCard(roundID: roundID, nextCardIndex: currentIndex + 1))
    }

    func leaveGame() {
        dispatch(.playerLeft(playerID: localPlayerID))
    }

    // MARK: - Transport Dispatch & Receive

    private func dispatch(_ message: ShowdownSharePlayMessage15250) {
        receive(message)
        enqueueSend(message)
    }

    private func enqueueSend(_ message: ShowdownSharePlayMessage15250) {
        guard let transport else { return }
        let prior = pendingSendTask
        pendingSendTask = Task {
            await prior?.value
            await transport.send(message)
        }
    }

    func receive(_ message: ShowdownSharePlayMessage15250) {
        switch message {
        case .seatJoin(let playerID, let nickname):
            handleSeatJoin(playerID: playerID, nickname: nickname)

        case .roundDealt(let dealtRoundID, let starter, let cardIDs, let initialSeats, let initialHistory):
            let resolved = resolveCards(cardIDs: cardIDs)
            guard resolved.count == ShowdownRules14919.cardsPerRound else { return }
            self.roundID = dealtRoundID
            self.starterID = starter
            self.cards = resolved
            self.seats = initialSeats
            self.history = initialHistory
            self.currentIndex = 0
            self.lockedPlayerIDs = []
            self.revealedGuessesByPlayerID = [:]
            self.revealTriggeredForIndex = nil
            self.localGuess = ShowdownRules14919.pureLuckGuess
            self.phase = .guess

        case .lockedIn(let msgRoundID, let cardIndex, let playerID):
            guard msgRoundID == roundID, cardIndex == currentIndex, phase == .guess else { return }
            lockedPlayerIDs.insert(playerID)
            checkAllLockedInForStarter()

        case .revealRequested(let msgRoundID, let cardIndex):
            guard msgRoundID == roundID, cardIndex == currentIndex, phase == .guess else { return }
            revealTriggeredForIndex = currentIndex
            if isLocalSeated && revealedGuessesByPlayerID[localPlayerID] == nil {
                dispatch(.guessReveal(roundID: roundID, cardIndex: currentIndex, playerID: localPlayerID, guess: localGuess))
            }

        case .guessReveal(let msgRoundID, let cardIndex, let playerID, let guess):
            guard msgRoundID == roundID, cardIndex == currentIndex else { return }
            if phase == .guess {
                revealedGuessesByPlayerID[playerID] = min(99, max(1, guess))
                tryFinalizeRevealIfReady()
            }

        case .advanceCard(let msgRoundID, let nextCardIndex):
            guard msgRoundID == roundID else { return }
            guard phase == .reveal || (phase == .guess && nextCardIndex > currentIndex) else { return }
            if nextCardIndex < cards.count {
                currentIndex = nextCardIndex
                lockedPlayerIDs = []
                revealedGuessesByPlayerID = [:]
                revealTriggeredForIndex = nil
                localGuess = ShowdownRules14919.pureLuckGuess
                phase = .guess
            } else {
                phase = .final
            }

        case .stateSnapshot(let snapshot):
            applySnapshot(snapshot)

        case .playerLeft(let playerID):
            handlePlayerLeft(playerID: playerID)
        }
    }

    private func handleSeatJoin(playerID: String, nickname: String) {
        if let existingIdx = lobbyParticipants.firstIndex(where: { $0.id == playerID }) {
            lobbyParticipants[existingIdx].nickname = nickname
        } else if lobbyParticipants.count < ShowdownRules14919.maxPlayers {
            lobbyParticipants.append((id: playerID, nickname: nickname))
        }

        if phase != .lobby, isStarter, !seats.contains(where: { $0.id == playerID }),
           humanPlayerCount < ShowdownRules14919.maxPlayers {
            let newSeatIndex = humanPlayerCount
            let insertedSeat = ShowdownSharePlaySeatState15250(
                id: playerID,
                name: ShowdownRules14919.seatName(nickname, seat: newSeatIndex),
                misses: [],
                isLuck: false,
                hasLeft: false
            )
            let luckIdx = seats.firstIndex(where: { $0.isLuck }) ?? seats.count
            seats.insert(insertedSeat, at: luckIdx)

            let remaining = phase == .guess
                ? max(0, ShowdownRules14919.cardsPerRound - currentIndex)
                : max(0, ShowdownRules14919.cardsPerRound - (currentIndex + 1))
            let updatedChances = ShowdownRules14919.winChances(
                seats: seats.map(\.asSeat14919),
                remaining: remaining,
                pool: luckPool,
                random: randomSource,
                rounds: winChanceRounds
            )
            if history.isEmpty {
                history = [updatedChances]
            } else {
                history[history.count - 1] = updatedChances
            }
            sendSnapshotFromStarter()
        } else if phase != .lobby, isStarter {
            sendSnapshotFromStarter()
        }
    }

    private func handlePlayerLeft(playerID: String) {
        lobbyParticipants.removeAll { $0.id == playerID }
        guard let idx = seats.firstIndex(where: { $0.id == playerID }) else { return }
        seats[idx].hasLeft = true
        checkAllLockedInForStarter()
        if phase == .guess, revealTriggeredForIndex == currentIndex {
            tryFinalizeRevealIfReady()
        }
    }

    private func checkAllLockedInForStarter() {
        guard isStarter, phase == .guess, revealTriggeredForIndex != currentIndex else { return }
        let activeIDs = Set(activeHumanSeats.map(\.id))
        guard !activeIDs.isEmpty, activeIDs.isSubset(of: lockedPlayerIDs) else { return }
        requestReveal()
    }

    private func tryFinalizeRevealIfReady() {
        guard phase == .guess, let card = currentCard else { return }
        let activeIDs = Set(activeHumanSeats.map(\.id))
        guard !activeIDs.isEmpty, activeIDs.isSubset(of: Set(revealedGuessesByPlayerID.keys)) else { return }

        let updatedSeats: [ShowdownSharePlaySeatState15250] = seats.map { seat in
            if seat.isLuck {
                let miss = RodeoRules14919.missOf(answer: card.answer, guess: ShowdownRules14919.pureLuckGuess)
                return ShowdownSharePlaySeatState15250(
                    id: seat.id,
                    name: seat.name,
                    misses: seat.misses + [miss],
                    isLuck: true,
                    hasLeft: false
                )
            }
            guard !seat.hasLeft, let guess = revealedGuessesByPlayerID[seat.id] else {
                return seat
            }
            let miss = RodeoRules14919.missOf(answer: card.answer, guess: guess)
            return ShowdownSharePlaySeatState15250(
                id: seat.id,
                name: seat.name,
                misses: seat.misses + [miss],
                isLuck: false,
                hasLeft: false
            )
        }
        seats = updatedSeats
        let remaining = max(0, ShowdownRules14919.cardsPerRound - (currentIndex + 1))
        let nextChances = ShowdownRules14919.winChances(
            seats: updatedSeats.map(\.asSeat14919),
            remaining: remaining,
            pool: luckPool,
            random: randomSource,
            rounds: winChanceRounds
        )
        history.append(nextChances)
        phase = .reveal
        if isStarter {
            sendSnapshotFromStarter()
        }
    }

    private func sendSnapshotFromStarter() {
        guard isStarter else { return }
        let snapshot = ShowdownSharePlaySnapshot15250(
            roundID: roundID,
            starterID: starterID,
            cardIDs: cards.map(\.id),
            currentIndex: currentIndex,
            phase: phase,
            seats: seats,
            lockedPlayerIDs: Array(lockedPlayerIDs).sorted(),
            revealedGuessesByPlayerID: phase == .reveal ? revealedGuessesByPlayerID : [:],
            history: history
        )
        enqueueSend(.stateSnapshot(snapshot))
    }

    private func applySnapshot(_ snapshot: ShowdownSharePlaySnapshot15250) {
        guard !isStarter || roundID != snapshot.roundID else { return }
        let resolved = resolveCards(cardIDs: snapshot.cardIDs)
        guard resolved.count == ShowdownRules14919.cardsPerRound else { return }
        let indexChanged = self.currentIndex != snapshot.currentIndex || self.roundID != snapshot.roundID
        self.roundID = snapshot.roundID
        self.starterID = snapshot.starterID
        self.cards = resolved
        self.currentIndex = snapshot.currentIndex
        self.phase = snapshot.phase
        self.seats = snapshot.seats
        self.lockedPlayerIDs = Set(snapshot.lockedPlayerIDs)
        self.revealedGuessesByPlayerID = snapshot.phase == .reveal ? snapshot.revealedGuessesByPlayerID : [:]
        self.history = snapshot.history
        if indexChanged {
            self.localGuess = ShowdownRules14919.pureLuckGuess
            self.revealTriggeredForIndex = nil
        }
    }

    private func resolveCards(cardIDs: [String]) -> [RodeoCard14919] {
        let byID = Dictionary(uniqueKeysWithValues: bank.map { ($0.id, $0) })
        return cardIDs.compactMap { byID[$0] }
    }
}
