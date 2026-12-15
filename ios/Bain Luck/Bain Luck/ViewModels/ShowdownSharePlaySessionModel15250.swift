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

    enum SharingSheetOwner15250: Equatable, Sendable {
        case playDoor
        case showdown
    }

    @Published private(set) var isEligibleForGroupSession: Bool = false
    @Published private(set) var hasActiveSession: Bool = false
    @Published var sharingSheetOwner: SharingSheetOwner15250? = nil
    @Published private(set) var lastErrorMessage: String?

    var showingSharingSheet: Bool {
        get { sharingSheetOwner != nil }
        set {
            if newValue {
                sharingSheetOwner = sharingSheetOwner ?? .showdown
            } else {
                sharingSheetOwner = nil
            }
        }
    }

    func isPresentingSharingSheet(on owner: SharingSheetOwner15250) -> Bool {
        ShowdownSharePlayFeature15250.isEnabled && sharingSheetOwner == owner
    }

    func setPresentingSharingSheet(_ isPresented: Bool, on owner: SharingSheetOwner15250) {
        if isPresented {
            sharingSheetOwner = owner
        } else if sharingSheetOwner == owner {
            sharingSheetOwner = nil
        }
    }

    var onReceive: ((ShowdownSharePlayMessage15250) -> Void)?
    var onParticipantLeft: ((String) -> Void)?
    var onSessionJoined: ((String) -> Void)?
    var onSessionEnded: (() -> Void)?
    @Published private(set) var localParticipantID: String?

    private var observer: GroupStateObserver?
    private var cancellables: Set<AnyCancellable> = []
    private var sessionListenerTask: Task<Void, Never>?
    private var messageTask: Task<Void, Never>?
    private var participantsTask: Task<Void, Never>?
    private var stateTask: Task<Void, Never>?
    private var activeSession: GroupSession<ShowdownSharePlayActivity15250>?
    private var messenger: GroupSessionMessenger?
    private var knownParticipantIDs: Set<String> = []
    private var sessionGeneration: Int = 0
    private let startSharePlayHandler: (@Sendable () async throws -> Bool)?
    private let sendHandler: (@Sendable (ShowdownSharePlayMessage15250) async throws -> Void)?

    init(
        startListening: Bool = true,
        startSharePlayHandler: (@Sendable () async throws -> Bool)? = nil,
        sendHandler: (@Sendable (ShowdownSharePlayMessage15250) async throws -> Void)? = nil
    ) {
        self.startSharePlayHandler = startSharePlayHandler
        self.sendHandler = sendHandler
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
    func startSharePlay(from owner: SharingSheetOwner15250 = .showdown) async {
        guard ShowdownSharePlayFeature15250.isEnabled else { return }
        lastErrorMessage = nil
        if let startSharePlayHandler {
            do {
                let started = try await startSharePlayHandler()
                if !started {
                    sharingSheetOwner = owner
                }
            } catch {
                lastErrorMessage = ShowdownSharePlayCopy15250.startFailedMessage
            }
            return
        }
        let activity = ShowdownSharePlayActivity15250()
        switch await activity.prepareForActivation() {
        case .activationPreferred:
            do {
                let activated = try await activity.activate()
                if !activated {
                    lastErrorMessage = ShowdownSharePlayCopy15250.startFailedMessage
                }
            } catch {
                lastErrorMessage = ShowdownSharePlayCopy15250.startFailedMessage
            }
        case .activationDisabled:
            sharingSheetOwner = owner
        case .cancelled:
            break
        @unknown default:
            sharingSheetOwner = owner
        }
    }

    @MainActor
    func leaveSession(sending finalMessage: ShowdownSharePlayMessage15250? = nil) {
        let sessionToLeave = activeSession
        let messengerToUse = messenger
        let customSend = sendHandler
        teardownActiveSession()
        if let finalMessage, customSend != nil || messengerToUse != nil {
            Task {
                if let customSend {
                    try? await customSend(finalMessage)
                } else if let messengerToUse {
                    try? await messengerToUse.send(finalMessage)
                }
                sessionToLeave?.leave()
            }
        } else {
            sessionToLeave?.leave()
        }
    }

    func send(_ message: ShowdownSharePlayMessage15250) async {
        let (customHandler, targetMessenger, targetGeneration) = await MainActor.run {
            (self.sendHandler, self.messenger, self.sessionGeneration)
        }
        if let customHandler {
            do {
                try await customHandler(message)
                await MainActor.run {
                    if self.sessionGeneration == targetGeneration {
                        self.lastErrorMessage = nil
                    }
                }
            } catch {
                await MainActor.run {
                    if self.sessionGeneration == targetGeneration {
                        self.lastErrorMessage = ShowdownSharePlayCopy15250.sendFailedMessage
                    }
                }
            }
            return
        }
        guard let targetMessenger else { return }
        do {
            try await targetMessenger.send(message)
            await MainActor.run {
                if self.sessionGeneration == targetGeneration {
                    self.lastErrorMessage = nil
                }
            }
        } catch {
            await MainActor.run {
                if self.sessionGeneration == targetGeneration {
                    self.lastErrorMessage = ShowdownSharePlayCopy15250.sendFailedMessage
                }
            }
        }
    }

    @MainActor
    private func configureSession(_ session: GroupSession<ShowdownSharePlayActivity15250>) {
        teardownActiveSession()
        sessionGeneration += 1
        lastErrorMessage = nil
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

        let participantID = session.localParticipant.id.uuidString
        self.localParticipantID = participantID
        session.join()
        self.onSessionJoined?(participantID)
    }

    @MainActor
    private func teardownActiveSession() {
        sessionGeneration += 1
        messageTask?.cancel()
        participantsTask?.cancel()
        stateTask?.cancel()
        messageTask = nil
        participantsTask = nil
        stateTask = nil
        activeSession = nil
        messenger = nil
        knownParticipantIDs.removeAll()
        localParticipantID = nil
        lastErrorMessage = nil
        sharingSheetOwner = nil
        hasActiveSession = false
        onSessionEnded?()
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
    @Published private(set) var luckGuesses: [Int]
    @Published private(set) var currentIndex: Int
    @Published private(set) var seats: [ShowdownSharePlaySeatState15250]
    @Published private(set) var lockedPlayerIDs: Set<String>
    @Published private(set) var revealedGuessesByPlayerID: [String: Int]
    @Published private(set) var history: [[Double]]
    @Published var localNickname: String
    @Published private(set) var localGuess: Int

    private(set) var localPlayerID: String
    private let explicitStarterOverride: Bool
    private weak var transport: ShowdownSharePlayTransport15250?
    private let randomSource: RandomSource
    private let winChanceRounds: Int
    private var lobbyParticipants: [(id: String, nickname: String)] = []
    private var repliedLobbyPeerIDs: Set<String> = []
    private var revealTriggeredForIndex: Int?
    private var stateVersion: Int = 0
    private var seenRoundIDs: Set<String> = []
    private var autoJoinedRoundIDs: Set<String> = []
    private var pendingAdvanceCardIndex: Int?
    private var sendGeneration: Int = 0
    private var callEpoch: Int = 0
    private var hasResetSinceLastActivity: Bool = false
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
        self.bank = RodeoRules14919.sanitizedCards(bank)
        self.phase = phase
        self.roundID = ""
        self.explicitStarterOverride = (starterID != nil)
        self.starterID = starterID ?? localPlayerID
        self.cards = []
        self.luckGuesses = []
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

    func usesTransport(_ candidate: AnyObject) -> Bool {
        guard let transport else { return false }
        return (transport as AnyObject) === candidate
    }

    func attachTransport(_ transport: ShowdownSharePlayTransport15250) {
        self.transport = transport
        transport.onReceive = { [weak self] message in
            self?.receive(message)
        }
    }

    func updateBank(_ newBank: [RodeoCard14919]) {
        self.bank = RodeoRules14919.sanitizedCards(newBank)
    }

    func adoptSessionParticipantID(_ participantID: String) {
        let trimmed = participantID.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty, trimmed != localPlayerID else { return }
        let oldID = localPlayerID
        localPlayerID = trimmed
        if let idx = lobbyParticipants.firstIndex(where: { $0.id == oldID }) {
            lobbyParticipants[idx].id = trimmed
        }
        repliedLobbyPeerIDs.removeAll()
        if phase == .lobby {
            if explicitStarterOverride && starterID == oldID {
                starterID = trimmed
            } else if !explicitStarterOverride {
                electLobbyStarter()
            }
        } else if starterID == oldID {
            starterID = trimmed
        }
    }

    func resetToLobby() {
        sendGeneration += 1
        hasResetSinceLastActivity = true
        pendingSendTask?.cancel()
        pendingSendTask = nil
        phase = .lobby
        roundID = ""
        cards = []
        luckGuesses = []
        currentIndex = 0
        seats = []
        lockedPlayerIDs = []
        revealedGuessesByPlayerID = [:]
        history = []
        lobbyParticipants = []
        repliedLobbyPeerIDs = []
        seenRoundIDs = []
        autoJoinedRoundIDs = []
        revealTriggeredForIndex = nil
        pendingAdvanceCardIndex = nil
        stateVersion = 0
        localGuess = ShowdownRules14919.pureLuckGuess
        if !explicitStarterOverride {
            electLobbyStarter()
        }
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

    var currentLuckGuess: Int {
        guard currentIndex >= 0 && currentIndex < luckGuesses.count else {
            return ShowdownRules14919.pureLuckGuess
        }
        return luckGuesses[currentIndex]
    }

    var playedCardCount: Int {
        switch phase {
        case .lobby:
            return 0
        case .guess:
            return currentIndex
        case .reveal:
            return currentIndex + 1
        case .final:
            return cards.isEmpty ? ShowdownRules14919.cardsPerRound : cards.count
        }
    }

    var standingsRows: [ShowdownStanding14919] {
        let raw = ShowdownRules14919.standingsByAverage(seats.map(\.asSeat14919))
        return raw.map { row in
            let seat = seats[row.seat]
            let answeredCurrentCard = phase == .reveal
                && !seat.hasLeft
                && seat.cardMisses[currentIndex] != nil
            return ShowdownStanding14919(
                seat: row.seat,
                name: row.name,
                isLuck: row.isLuck,
                average: row.average,
                last: answeredCurrentCard ? seat.cardMisses[currentIndex] : nil
            )
        }
    }

    var cardStandings: [ShowdownRules14919.CardStanding] {
        guard !seats.isEmpty else { return [] }
        let count = playedCardCount
        let wonCounts = Self.cardsWonBySeat(seats, cardCount: count)
        let activeCardMisses = seats.compactMap { seat -> Int? in
            guard phase == .reveal, !seat.hasLeft else { return nil }
            return seat.cardMisses[currentIndex]
        }
        let lastBest = activeCardMisses.min()
        return seats.enumerated().map { index, seat in
            let currentMiss = (phase == .reveal && !seat.hasLeft) ? seat.cardMisses[currentIndex] : nil
            return ShowdownRules14919.CardStanding(
                seat: index,
                name: seat.name,
                isLuck: seat.isLuck,
                cardsWon: wonCounts[index],
                totalMiss: ShowdownRules14919.totalMiss(seat.misses),
                average: ShowdownRules14919.averageMiss(seat.misses),
                last: currentMiss,
                wonLast: currentMiss != nil && lastBest != nil && currentMiss == lastBest
            )
        }
        .sorted { lhs, rhs in
            let lPlayed = !seats[lhs.seat].misses.isEmpty
            let rPlayed = !seats[rhs.seat].misses.isEmpty
            if lPlayed != rPlayed {
                return lPlayed
            }
            if !lPlayed {
                return lhs.seat < rhs.seat
            }
            if lhs.cardsWon != rhs.cardsWon {
                return lhs.cardsWon > rhs.cardsWon
            }
            if lhs.totalMiss != rhs.totalMiss {
                return lhs.totalMiss < rhs.totalMiss
            }
            return lhs.seat < rhs.seat
        }
    }

    var cardWinnerStandings: [ShowdownRules14919.CardStanding] {
        let played = cardStandings.filter { !seats[$0.seat].misses.isEmpty }
        guard let bestCards = played.map(\.cardsWon).max() else { return [] }
        let topCards = played.filter { $0.cardsWon == bestCards }
        guard let bestMiss = topCards.map(\.totalMiss).min() else { return [] }
        return topCards.filter { $0.totalMiss == bestMiss }
    }

    var cardWinners: [String] {
        cardWinnerStandings.map(\.name)
    }

    var pureLuckTookMostCards: Bool {
        cardWinnerStandings.contains(where: \.isLuck)
    }

    var bestHumanCardStandings: [ShowdownRules14919.CardStanding] {
        let humans = cardStandings.filter { !$0.isLuck && !seats[$0.seat].misses.isEmpty }
        guard let bestCards = humans.map(\.cardsWon).max() else { return [] }
        let topCards = humans.filter { $0.cardsWon == bestCards }
        guard let bestMiss = topCards.map(\.totalMiss).min() else { return [] }
        return topCards.filter { $0.totalMiss == bestMiss }
    }

    var saidGuessesBySeat: [Int]? {
        guard phase == .reveal, !seats.isEmpty else { return nil }
        return seats.map { seat in
            if seat.isLuck {
                return currentLuckGuess
            }
            guard seat.cardMisses[currentIndex] != nil else { return 0 }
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
        cardWinners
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

    private func markNewCallEpochIfReset() {
        if hasResetSinceLastActivity {
            callEpoch += 1
            hasResetSinceLastActivity = false
        }
    }

    func joinLobby(nickname: String? = nil) {
        markNewCallEpochIfReset()
        if let nickname {
            updateLocalNickname(nickname)
        }
        let msg = ShowdownSharePlayMessage15250.seatJoin(playerID: localPlayerID, nickname: localNickname)
        dispatch(msg)
    }

    func dealRound(seenIds: [String] = [], roundID newRoundID: String = UUID().uuidString) {
        markNewCallEpochIfReset()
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

        let drawnLuck = ShowdownRules14919.drawPureLuckRound(
            count: ShowdownRules14919.cardsPerRound,
            random: randomSource
        )
        let initialChances = computeFirstPlaceChances(
            seats: freshSeats,
            playedCards: 0,
            remaining: ShowdownRules14919.cardsPerRound,
            answers: dealtCards.map(\.answer),
            roundKey: ShowdownRules14919.roundKey(cardIds: dealtCards.map(\.id), fallbackId: newRoundID)
        )

        let msg = ShowdownSharePlayMessage15250.roundDealt(
            roundID: newRoundID,
            starterID: localPlayerID,
            cards: dealtCards,
            cardIDs: dealtCards.map(\.id),
            luckGuesses: drawnLuck,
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

    var hasPendingAdvanceFromStarter: Bool {
        phase == .reveal && !isStarter && pendingAdvanceCardIndex == currentIndex + 1
    }

    func consumePendingAdvance() {
        guard phase == .reveal, let pending = pendingAdvanceCardIndex, pending == currentIndex + 1 else { return }
        applyAdvance(to: pending)
    }

    func leaveGame(notifyTransport: Bool = true) {
        let msg = ShowdownSharePlayMessage15250.playerLeft(playerID: localPlayerID)
        let currentTransport = notifyTransport ? transport : nil
        let epoch = callEpoch
        receive(msg)
        guard let currentTransport else { return }
        Task { [weak self] in
            guard let self else { return }
            let sameCall = await MainActor.run { self.callEpoch == epoch }
            guard sameCall else { return }
            await currentTransport.send(msg)
        }
    }

    // MARK: - Transport Dispatch & Receive

    private func dispatch(_ message: ShowdownSharePlayMessage15250) {
        enqueueSend(message)
        receive(message)
    }

    private func enqueueSend(_ message: ShowdownSharePlayMessage15250) {
        guard let transport else { return }
        let generation = sendGeneration
        let prior = pendingSendTask
        pendingSendTask = Task { [weak self] in
            await prior?.value
            guard !Task.isCancelled, let self else { return }
            let stillCurrent = await MainActor.run { self.sendGeneration == generation }
            guard stillCurrent else { return }
            await transport.send(message)
        }
    }

    func receive(_ message: ShowdownSharePlayMessage15250) {
        switch message {
        case .seatJoin(let playerID, let nickname):
            markNewCallEpochIfReset()
            handleSeatJoin(playerID: playerID, nickname: nickname)

        case .roundDealt(let dealtRoundID, let starter, let wireCards, let cardIDs, let wireLuckGuesses, let initialSeats, let initialHistory):
            markNewCallEpochIfReset()
            guard !seenRoundIDs.contains(dealtRoundID) else { return }
            if phase != .lobby, !roundID.isEmpty,
               !Self.winsRoundTiebreak(candidateStarter: starter, candidateRoundID: dealtRoundID,
                                       currentStarter: self.starterID, currentRoundID: self.roundID) {
                return
            }
            let resolvedRaw = wireCards.count == ShowdownRules14919.cardsPerRound ? wireCards : resolveCards(cardIDs: cardIDs)
            let resolved = RodeoRules14919.sanitizedCards(resolvedRaw)
            guard resolved.count == ShowdownRules14919.cardsPerRound else { return }
            seenRoundIDs.insert(dealtRoundID)
            self.roundID = dealtRoundID
            self.starterID = starter
            self.cards = resolved
            self.luckGuesses = wireLuckGuesses.count == ShowdownRules14919.cardsPerRound
                ? wireLuckGuesses
                : Array(repeating: ShowdownRules14919.pureLuckGuess, count: ShowdownRules14919.cardsPerRound)
            self.seats = initialSeats
            self.history = initialHistory
            self.currentIndex = 0
            self.lockedPlayerIDs = []
            self.revealedGuessesByPlayerID = [:]
            self.revealTriggeredForIndex = nil
            self.pendingAdvanceCardIndex = nil
            self.stateVersion = 0
            self.localGuess = ShowdownRules14919.pureLuckGuess
            self.phase = .guess
            if hasTransport, !isLocalSeated, !autoJoinedRoundIDs.contains(dealtRoundID) {
                autoJoinedRoundIDs.insert(dealtRoundID)
                enqueueSend(.seatJoin(playerID: localPlayerID, nickname: localNickname))
            }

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
            guard msgRoundID == roundID,
                  cardIndex == currentIndex,
                  phase == .guess,
                  revealTriggeredForIndex == currentIndex
            else {
                return
            }
            revealedGuessesByPlayerID[playerID] = min(99, max(1, guess))
            tryFinalizeRevealIfReady()

        case .advanceCard(let msgRoundID, let nextCardIndex):
            guard msgRoundID == roundID, nextCardIndex == currentIndex + 1 else { return }
            if phase == .guess {
                // Hold early advance until local reveal runs so we never skip the reveal screen,
                // while still automatically advancing once reveal completes (#15250, Finding 6).
                pendingAdvanceCardIndex = max(pendingAdvanceCardIndex ?? -1, nextCardIndex)
                return
            }
            guard phase == .reveal else { return }
            applyAdvance(to: nextCardIndex)
            if isStarter {
                sendSnapshotFromStarter()
            }

        case .stateSnapshot(let snapshot):
            markNewCallEpochIfReset()
            applySnapshot(snapshot)

        case .playerLeft(let playerID):
            handlePlayerLeft(playerID: playerID)
        }
    }

    private func handleSeatJoin(playerID: String, nickname: String) {
        let isNewMember: Bool
        if let existingIdx = lobbyParticipants.firstIndex(where: { $0.id == playerID }) {
            lobbyParticipants[existingIdx].nickname = nickname
            isNewMember = false
        } else if lobbyParticipants.count < ShowdownRules14919.maxPlayers {
            lobbyParticipants.append((id: playerID, nickname: nickname))
            isNewMember = true
        } else {
            isNewMember = false
        }

        if phase == .lobby {
            if !explicitStarterOverride {
                electLobbyStarter()
            }
            if isNewMember, playerID != localPlayerID, hasTransport,
               !repliedLobbyPeerIDs.contains(playerID) {
                repliedLobbyPeerIDs.insert(playerID)
                dispatch(.seatJoin(playerID: localPlayerID, nickname: localNickname))
            }
        } else if isStarter, !seats.contains(where: { $0.id == playerID }),
                  humanPlayerCount < ShowdownRules14919.maxPlayers {
            let newSeatIndex = humanPlayerCount
            let insertedSeat = ShowdownSharePlaySeatState15250(
                id: playerID,
                name: ShowdownRules14919.seatName(nickname, seat: newSeatIndex),
                misses: [],
                cardMisses: [:],
                isLuck: false,
                hasLeft: false
            )
            let luckIdx = seats.firstIndex(where: { $0.isLuck }) ?? seats.count
            seats.insert(insertedSeat, at: luckIdx)

            let remaining = phase == .guess
                ? max(0, ShowdownRules14919.cardsPerRound - currentIndex)
                : max(0, ShowdownRules14919.cardsPerRound - (currentIndex + 1))
            let updatedChances = computeFirstPlaceChances(
                seats: seats,
                playedCards: playedCardCount,
                remaining: remaining,
                answers: roundAnswers,
                roundKey: ShowdownRules14919.roundKey(cardIds: cards.map(\.id), fallbackId: roundID)
            )
            if history.isEmpty {
                history = [updatedChances]
            } else {
                history[history.count - 1] = updatedChances
            }
            stateVersion += 1
            sendSnapshotFromStarter()
        } else if phase != .lobby, isStarter {
            sendSnapshotFromStarter()
        }
    }

    private func handlePlayerLeft(playerID: String) {
        lobbyParticipants.removeAll { $0.id == playerID }
        repliedLobbyPeerIDs.remove(playerID)
        if phase == .lobby {
            if !explicitStarterOverride {
                electLobbyStarter()
            }
            return
        }
        guard let idx = seats.firstIndex(where: { $0.id == playerID }) else { return }
        let wasStarterLeaving = (playerID == starterID)
        seats[idx].hasLeft = true
        if wasStarterLeaving {
            if let nextStarter = seats.first(where: { !$0.isLuck && !$0.hasLeft }) {
                starterID = nextStarter.id
            }
        }
        checkAllLockedInForStarter()
        if phase == .guess, revealTriggeredForIndex == currentIndex {
            tryFinalizeRevealIfReady()
        }
        if wasStarterLeaving, isStarter {
            stateVersion += 1
            sendSnapshotFromStarter()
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

        let cardIndex = currentIndex
        let luckGuess = currentLuckGuess
        let updatedSeats: [ShowdownSharePlaySeatState15250] = seats.map { seat in
            if seat.isLuck {
                let miss = RodeoRules14919.missOf(answer: card.answer, guess: luckGuess)
                var cardMisses = seat.cardMisses
                cardMisses[cardIndex] = miss
                return ShowdownSharePlaySeatState15250(
                    id: seat.id,
                    name: seat.name,
                    cardMisses: cardMisses,
                    isLuck: true,
                    hasLeft: false
                )
            }
            guard !seat.hasLeft, let guess = revealedGuessesByPlayerID[seat.id] else {
                return seat
            }
            let miss = RodeoRules14919.missOf(answer: card.answer, guess: guess)
            var cardMisses = seat.cardMisses
            cardMisses[cardIndex] = miss
            return ShowdownSharePlaySeatState15250(
                id: seat.id,
                name: seat.name,
                cardMisses: cardMisses,
                isLuck: false,
                hasLeft: false
            )
        }
        seats = updatedSeats
        let remaining = max(0, ShowdownRules14919.cardsPerRound - (currentIndex + 1))
        let nextChances = computeFirstPlaceChances(
            seats: updatedSeats,
            playedCards: currentIndex + 1,
            remaining: remaining,
            answers: roundAnswers,
            roundKey: ShowdownRules14919.roundKey(cardIds: cards.map(\.id), fallbackId: roundID)
        )
        history.append(nextChances)
        phase = .reveal
        stateVersion += 1
        if isStarter {
            sendSnapshotFromStarter()
        }
    }

    private func applyAdvance(to nextCardIndex: Int) {
        pendingAdvanceCardIndex = nil
        if nextCardIndex < cards.count {
            currentIndex = nextCardIndex
            lockedPlayerIDs = []
            revealedGuessesByPlayerID = [:]
            revealTriggeredForIndex = nil
            stateVersion += 1
            localGuess = ShowdownRules14919.pureLuckGuess
            phase = .guess
        } else {
            stateVersion += 1
            phase = .final
        }
    }

    private func sendSnapshotFromStarter() {
        guard isStarter else { return }
        let snapshot = ShowdownSharePlaySnapshot15250(
            roundID: roundID,
            starterID: starterID,
            cards: cards,
            cardIDs: cards.map(\.id),
            luckGuesses: luckGuesses,
            currentIndex: currentIndex,
            phase: phase,
            stateVersion: stateVersion,
            seats: seats,
            lockedPlayerIDs: Array(lockedPlayerIDs).sorted(),
            revealedGuessesByPlayerID: phase == .reveal ? revealedGuessesByPlayerID : [:],
            history: history
        )
        enqueueSend(.stateSnapshot(snapshot))
    }

    private func applySnapshot(_ snapshot: ShowdownSharePlaySnapshot15250) {
        if snapshot.roundID == self.roundID {
            guard !isStarter else { return }
            let incomingTuple = (snapshot.currentIndex, snapshot.phase.rank, snapshot.stateVersion)
            let localTuple = (self.currentIndex, self.phase.rank, self.stateVersion)
            guard incomingTuple > localTuple else { return }
        } else if phase != .lobby, !roundID.isEmpty,
                  !Self.winsRoundTiebreak(candidateStarter: snapshot.starterID, candidateRoundID: snapshot.roundID,
                                          currentStarter: self.starterID, currentRoundID: self.roundID) {
            return
        }

        let resolved = snapshot.cards.count == ShowdownRules14919.cardsPerRound
            ? snapshot.cards
            : resolveCards(cardIDs: snapshot.cardIDs)
        guard resolved.count == ShowdownRules14919.cardsPerRound else { return }
        seenRoundIDs.insert(snapshot.roundID)
        let indexChanged = self.currentIndex != snapshot.currentIndex || self.roundID != snapshot.roundID
        self.roundID = snapshot.roundID
        self.starterID = snapshot.starterID
        self.cards = resolved
        self.luckGuesses = snapshot.luckGuesses.count == ShowdownRules14919.cardsPerRound
            ? snapshot.luckGuesses
            : Array(repeating: ShowdownRules14919.pureLuckGuess, count: ShowdownRules14919.cardsPerRound)
        self.currentIndex = snapshot.currentIndex
        self.phase = snapshot.phase
        self.stateVersion = snapshot.stateVersion
        self.seats = snapshot.seats
        self.lockedPlayerIDs = Set(snapshot.lockedPlayerIDs)
        self.revealedGuessesByPlayerID = snapshot.phase == .reveal ? snapshot.revealedGuessesByPlayerID : [:]
        self.history = snapshot.history
        if indexChanged {
            self.localGuess = ShowdownRules14919.pureLuckGuess
            self.revealTriggeredForIndex = nil
            self.pendingAdvanceCardIndex = nil
        } else if let pending = self.pendingAdvanceCardIndex,
                  pending <= self.currentIndex || self.phase == .final {
            self.pendingAdvanceCardIndex = nil
        }
        if hasTransport, !isLocalSeated, !autoJoinedRoundIDs.contains(snapshot.roundID) {
            autoJoinedRoundIDs.insert(snapshot.roundID)
            enqueueSend(.seatJoin(playerID: localPlayerID, nickname: localNickname))
        }
    }

    private var roundAnswers: [Int] {
        let source = cards.isEmpty ? bank : cards
        return source.map(\.answer)
    }

    private func electLobbyStarter() {
        let candidateIDs = lobbyParticipants.map(\.id)
        if let minID = candidateIDs.min() {
            starterID = minID
        } else {
            starterID = localPlayerID
        }
    }

    private static func winsRoundTiebreak(
        candidateStarter: String,
        candidateRoundID: String,
        currentStarter: String,
        currentRoundID: String
    ) -> Bool {
        if candidateStarter != currentStarter {
            return candidateStarter < currentStarter
        }
        return candidateRoundID < currentRoundID
    }

    private static func cardsWonBySeat(
        _ seats: [ShowdownSharePlaySeatState15250],
        cardCount: Int
    ) -> [Int] {
        guard !seats.isEmpty, cardCount > 0 else {
            return Array(repeating: 0, count: seats.count)
        }
        var wins = Array(repeating: 0, count: seats.count)
        for cardIdx in 0..<cardCount {
            let participating: [(seatIndex: Int, miss: Int)] = seats.enumerated().compactMap { index, seat in
                guard let miss = seat.cardMisses[cardIdx] else { return nil }
                return (index, miss)
            }
            guard let best = participating.map(\.miss).min() else { continue }
            for entry in participating where entry.miss == best {
                wins[entry.seatIndex] += 1
            }
        }
        return wins
    }

    private func computeFirstPlaceChances(
        seats: [ShowdownSharePlaySeatState15250],
        playedCards: Int,
        remaining: Int,
        answers: [Int],
        roundKey: String
    ) -> [Double] {
        guard !seats.isEmpty else { return [] }
        let baseCards = Self.cardsWonBySeat(seats, cardCount: playedCards)
        let baseTotals = seats.map { ShowdownRules14919.totalMiss($0.misses) }
        let plays = remaining == 0 ? 1 : winChanceRounds
        var first = Array(repeating: 0.0, count: seats.count)
        let rng = ShowdownRules14919.seededChanceRandom(roundKey: roundKey, card: playedCards)

        @inline(__always)
        func pick(from list: [Int]) -> Int {
            let idx = min(list.count - 1, Int(floor(rng() * Double(list.count))))
            return list[idx]
        }

        for _ in 0..<plays {
            var simCards = baseCards
            var simTotals = baseTotals
            for _ in 0..<remaining {
                let answer = answers.isEmpty ? ShowdownRules14919.pureLuckGuess : pick(from: answers)
                var cardMiss: [Int?] = Array(repeating: nil, count: seats.count)
                var bestCardMiss = Int.max
                for seatIndex in 0..<seats.count {
                    let seat = seats[seatIndex]
                    if !seat.isLuck && seat.hasLeft {
                        continue
                    }
                    let own = seat.misses
                    let miss: Int
                    if seat.isLuck {
                        miss = abs(ShowdownRules14919.drawPureLuckGuess(random: rng) - answer)
                    } else if own.isEmpty
                        || rng() < ShowdownRules14919.startingWeight / (ShowdownRules14919.startingWeight + Double(own.count)) {
                        miss = pick(from: ShowdownRules14919.startingMisses)
                    } else {
                        miss = pick(from: own)
                    }
                    cardMiss[seatIndex] = miss
                    simTotals[seatIndex] += miss
                    if miss < bestCardMiss {
                        bestCardMiss = miss
                    }
                }
                for seatIndex in 0..<seats.count where cardMiss[seatIndex] == bestCardMiss {
                    simCards[seatIndex] += 1
                }
            }
            let maxCards = simCards.max() ?? 0
            let topCardSeats = (0..<seats.count).filter { simCards[$0] == maxCards }
            let bestTopMiss = topCardSeats.map { simTotals[$0] }.min() ?? 0
            let winners = topCardSeats.filter { simTotals[$0] == bestTopMiss }
            let share = 1.0 / Double(winners.count)
            for seatIndex in winners {
                first[seatIndex] += share
            }
        }

        let peers = Dictionary(grouping: seats.indices.filter { !seats[$0].isLuck && !seats[$0].hasLeft }) { index in
            let misses = seats[index].misses.sorted().map(String.init).joined(separator: ",")
            return "\(baseCards[index]):\(misses)"
        }
        for group in peers.values where group.count > 1 {
            let share = group.reduce(0.0) { $0 + first[$1] } / Double(group.count)
            for index in group {
                first[index] = share
            }
        }
        return first.map { ($0 / Double(plays)) * 100.0 }
    }

    private func resolveCards(cardIDs: [String]) -> [RodeoCard14919] {
        let byID = Dictionary(uniqueKeysWithValues: bank.map { ($0.id, $0) })
        return cardIDs.compactMap { byID[$0] }
    }
}
