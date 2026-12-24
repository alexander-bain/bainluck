import Combine
import Foundation
#if os(iOS)
import UIKit
#endif

private struct TasteArenaCompletedSnapshot {
    let duel: TasteArenaNextDuelResponse
    let guessA: TasteArenaGuessValue?
    let guessB: TasteArenaGuessValue?
    let selectedTags: Set<String>
    let verdict: String
    let result: TasteArenaTurnResponse
}

private struct TasteArenaStashedDuel {
    let duel: TasteArenaNextDuelResponse
    let guessA: TasteArenaGuessValue?
    let guessB: TasteArenaGuessValue?
    let selectedTags: Set<String>
    let elapsedMsSoFar: Int
}

final class TasteArenaViewModel: ObservableObject {
    @Published private(set) var clover: TasteArenaCloverState?
    @Published private(set) var wallet: TasteArenaWalletState?
    @Published private(set) var isOwner = false
    @Published private(set) var currentDuel: TasteArenaNextDuelResponse?
    @Published private(set) var guessA: TasteArenaGuessValue?
    @Published private(set) var guessB: TasteArenaGuessValue?
    @Published private(set) var selectedTags: Set<String> = []
    @Published private(set) var selectedVerdict: String?
    @Published private(set) var turnResult: TasteArenaTurnResponse?
    @Published private(set) var loading = false
    @Published private(set) var loadingNext = false
    @Published private(set) var undoing = false
    @Published private(set) var submitting = false
    @Published private(set) var errorMessage: String?
    @Published private(set) var xpPulse: Int?
    @Published private(set) var walletPulseCents: Int?
    @Published private(set) var didStageUp = false
    @Published private(set) var ownerOverview: TasteArenaOwnerOverviewResponse?
    @Published private(set) var overviewLoading = false
    @Published private(set) var overviewError: String?
    @Published private(set) var hasPreviousDuel = false
    @Published private(set) var isRevising = false
    @Published private(set) var priorVerdict: String?
    @Published private(set) var freePlayMode = false

    private var freePlayIntent = false
    private let readState: () async throws -> TasteArenaStateResponse
    private let fetchNextDuel: (_ freePlay: Bool, _ dealKey: String) async throws -> TasteArenaNextDuelResponse
    private let submitTurn: (TasteArenaTurnRequest) async throws -> TasteArenaTurnResponse
    private var previousTurn: TasteArenaCompletedSnapshot?

    init(
        readState: @escaping () async throws -> TasteArenaStateResponse = {
            try await APIClient.shared.fetchTasteArenaState()
        },
        fetchNextDuel: @escaping (_ freePlay: Bool, _ dealKey: String) async throws -> TasteArenaNextDuelResponse = {
            try await APIClient.shared.fetchTasteArenaNextDuel(freePlay: $0, clientRequestId: $1)
        },
        submitTurn: @escaping (TasteArenaTurnRequest) async throws -> TasteArenaTurnResponse = {
            try await APIClient.shared.submitTasteArenaTurn($0)
        }
    ) {
        self.readState = readState
        self.fetchNextDuel = fetchNextDuel
        self.submitTurn = submitTurn
    }
    private var stashedNextDuel: TasteArenaStashedDuel?
    private var duelStartedAt: Date = Date()
    private var elapsedMsSoFar = 0
    private static let pendingPayoutDefaultsKey = "taste_arena_pending_payout_keys"
    private static let pendingDealDefaultsKey = "taste_arena_pending_deal_keys"
    /// A pair the server dealt, with the key it was asked for with and where that key is kept.
    private typealias DealtPair = (duel: TasteArenaNextDuelResponse, slot: String, key: String)
    private var currentUserId: Int?
    private var pendingPayoutKeys: [String: String] = [:]
    private var nextDuelGeneration = 0
    private var submitGeneration = 0
    private var activeDuelId: String?

    var canGoBack: Bool {
        !submitting && !undoing && !isRevising && (previousTurn != nil || hasPreviousDuel)
    }

    @MainActor
    func loadInitial() async {
        loading = true
        errorMessage = nil
        nextDuelGeneration &+= 1
        let targetNextGen = nextDuelGeneration
        defer { loading = false }
        do {
            async let stateTask = arenaState()
            async let duelTask = deal(freePlay: false)
            let (state, dealt) = try await (stateTask, duelTask)
            guard nextDuelGeneration == targetNextGen else { return }
            settleDealKey(of: dealt)
            currentUserId = state.userId
            clover = state.clover
            wallet = state.wallet
            isOwner = state.isOwner
            hasPreviousDuel = state.hasPreviousDuel ?? false
            resetDuelState(with: dealt.duel)
        } catch {
            guard nextDuelGeneration == targetNextGen else { return }
            errorMessage = "Could not load Taste Arena right now. Try again in a moment."
        }
    }

    /// Done, a swipe down, or anything else that takes the screen away. A reply that
    /// lands later was never seen, so it is ignored and its key stays (#16313).
    @MainActor
    func screenClosed() {
        nextDuelGeneration &+= 1
        loadingNext = false
        undoing = false
    }

    @MainActor
    func startFreePlay() async {
        await loadNextDuel(freePlay: true)
    }

    @MainActor
    func loadNextDuel(freePlay: Bool? = nil) async {
        guard !submitting && !undoing && !loadingNext else { return }
        if freePlay == true {
            freePlayIntent = true
        } else if freePlay == false {
            freePlayIntent = false
            freePlayMode = false
        }
        let useFreePlay = freePlay ?? (freePlayMode || freePlayIntent)
        errorMessage = nil
        nextDuelGeneration &+= 1
        let targetNextGen = nextDuelGeneration
        submitGeneration &+= 1
        if let stashed = stashedNextDuel, freePlay == nil {
            stashedNextDuel = nil
            currentDuel = stashed.duel
            activeDuelId = stashed.duel.duelId
            guessA = stashed.guessA
            guessB = stashed.guessB
            selectedTags = stashed.selectedTags
            elapsedMsSoFar = stashed.elapsedMsSoFar
            selectedVerdict = nil
            priorVerdict = nil
            isRevising = false
            turnResult = nil
            xpPulse = nil
            walletPulseCents = nil
            didStageUp = false
            loadingNext = false
            duelStartedAt = Date()
            return
        }
        loadingNext = true
        defer { if nextDuelGeneration == targetNextGen { loadingNext = false } }
        do {
            let dealt = try await deal(freePlay: useFreePlay)
            // A reply that arrives after Back, or after the screen was closed, keeps its
            // key, so the next request brings the same pair.
            guard nextDuelGeneration == targetNextGen else { return }
            settleDealKey(of: dealt)
            let next = dealt.duel
            let isStopResponse =
                next.duelId.hasPrefix("stop_")
                || next.deck?.mode == "wave_complete"
                || next.deck?.mode == "no_pairs_left"
                || next.deck?.mode == "practice_exhausted"
            if !useFreePlay {
                freePlayMode = false
                freePlayIntent = false
                if freePlay == false {
                    stashedNextDuel = nil
                }
            } else if !isStopResponse || next.deck?.mode == "practice_exhausted" {
                freePlayMode = true
                stashedNextDuel = nil
            }
            resetDuelState(with: next)
        } catch {
            guard nextDuelGeneration == targetNextGen else { return }
            errorMessage = "Could not deal the next duel."
        }
    }

    @MainActor
    func goBackToPreviousDuel() async {
        guard canGoBack else { return }
        errorMessage = nil
        nextDuelGeneration &+= 1
        let backGen = nextDuelGeneration
        loadingNext = false
        #if os(iOS)
        UIImpactFeedbackGenerator(style: .light).impactOccurred()
        #endif

        // Case 1: Reopen the just-submitted duel for 1-tap verdict switch
        if let current = currentDuel, turnResult != nil,
           let prev = previousTurn, prev.duel.duelId == current.duelId {
            submitGeneration &+= 1
            isRevising = true
            priorVerdict = prev.verdict
            selectedVerdict = prev.verdict
            return
        }

        // Case 2: Restore previous duel from memory and stash the current unplayed duel
        if let prev = previousTurn {
            submitGeneration &+= 1
            if let current = currentDuel,
               !current.duelId.hasPrefix("stop_"),
               turnResult == nil,
               current.duelId != prev.duel.duelId {
                let accumulated = min(600_000, elapsedMsSoFar + max(0, Int(Date().timeIntervalSince(duelStartedAt) * 1000)))
                stashedNextDuel = TasteArenaStashedDuel(
                    duel: current,
                    guessA: guessA,
                    guessB: guessB,
                    selectedTags: selectedTags,
                    elapsedMsSoFar: accumulated
                )
            }
            currentDuel = prev.duel
            activeDuelId = prev.duel.duelId
            guessA = prev.guessA
            guessB = prev.guessB
            selectedTags = prev.selectedTags
            selectedVerdict = prev.verdict
            priorVerdict = prev.verdict
            turnResult = prev.result
            isRevising = true
            return
        }

        // Case 3: Restore from server-side durable profile after fresh launch
        if hasPreviousDuel, let existingClover = clover, let existingWallet = wallet {
            submitGeneration &+= 1
            // Capture elapsed play time BEFORE awaiting /undo so server latency
            // is never billed toward the current unplayed duel.
            let elapsedBeforeBack = min(600_000, elapsedMsSoFar + max(0, Int(Date().timeIntervalSince(duelStartedAt) * 1000)))
            undoing = true
            defer { if nextDuelGeneration == backGen { undoing = false } }
            do {
                let restored = try await APIClient.shared.undoTasteArenaTurn()
                guard nextDuelGeneration == backGen else { return }
                if let current = currentDuel, !current.duelId.hasPrefix("stop_"), turnResult == nil {
                    stashedNextDuel = TasteArenaStashedDuel(
                        duel: current,
                        guessA: guessA,
                        guessB: guessB,
                        selectedTags: selectedTags,
                        elapsedMsSoFar: elapsedBeforeBack
                    )
                }
                let restoredDuel = TasteArenaNextDuelResponse(
                    duelId: restored.duelId,
                    cardA: restored.cardA,
                    cardB: restored.cardB,
                    deck: nil
                )
                let snap = restored.result
                let fullResult = TasteArenaTurnResponse(
                    actualA: snap.actualA,
                    actualB: snap.actualB,
                    optionsA: snap.optionsA,
                    optionsB: snap.optionsB,
                    revealLineA: snap.revealLineA,
                    revealLineB: snap.revealLineB,
                    accuracyAPts: snap.accuracyAPts,
                    accuracyBPts: snap.accuracyBPts,
                    earnedCents: snap.earnedCents,
                    xpGained: snap.xpGained,
                    stageUp: snap.stageUp,
                    revised: snap.revised,
                    cloverState: existingClover,
                    wallet: existingWallet,
                    quip: snap.quip
                )
                currentDuel = restoredDuel
                activeDuelId = restoredDuel.duelId
                guessA = restored.guessA
                guessB = restored.guessB
                selectedTags = Set(restored.issueTags)
                selectedVerdict = restored.verdict
                priorVerdict = restored.verdict
                turnResult = fullResult
                isRevising = true
                previousTurn = TasteArenaCompletedSnapshot(
                    duel: restoredDuel,
                    guessA: restored.guessA,
                    guessB: restored.guessB,
                    selectedTags: Set(restored.issueTags),
                    verdict: restored.verdict,
                    result: fullResult
                )
            } catch {
                guard nextDuelGeneration == backGen else { return }
                elapsedMsSoFar = elapsedBeforeBack
                duelStartedAt = Date()
                errorMessage = "Could not restore the previous duel."
            }
        }
    }

    @MainActor
    func setGuessA(_ guess: TasteArenaGuessValue) {
        guard turnResult == nil, !submitting, !loadingNext, !undoing else { return }
        guessA = guess
    }

    @MainActor
    func setGuessB(_ guess: TasteArenaGuessValue) {
        guard turnResult == nil, !submitting, !loadingNext, !undoing else { return }
        guessB = guess
    }

    @MainActor
    func toggleIssueTag(_ tag: String) {
        guard (turnResult == nil || isRevising), !submitting, !loadingNext, !undoing else { return }
        if selectedTags.contains(tag) {
            selectedTags.remove(tag)
        } else {
            selectedTags.insert(tag)
        }
    }

    @MainActor
    func submitVerdict(_ verdict: String) async {
        guard let duel = currentDuel, !submitting, !loadingNext, !undoing, (turnResult == nil || isRevising) else { return }
        submitGeneration &+= 1
        let targetGen = submitGeneration
        let targetDuelId = duel.duelId
        let isFirstSave = turnResult == nil
        selectedVerdict = verdict
        submitting = true
        errorMessage = nil
        defer { if submitGeneration == targetGen { submitting = false } }

        let elapsedMs = min(600_000, elapsedMsSoFar + max(0, Int(Date().timeIntervalSince(duelStartedAt) * 1000)))
        let payload = TasteArenaTurnRequest(
            duelId: targetDuelId,
            cardAId: duel.cardA.id,
            cardBId: duel.cardB.id,
            guessA: guessA,
            guessB: guessB,
            verdict: verdict,
            issueTags: Array(selectedTags).sorted(),
            playMs: elapsedMs
        )
        do {
            let response = try await submitTurn(payload)
            guard submitGeneration == targetGen, activeDuelId == targetDuelId else { return }
            // The count moves with the save and not with Next. A changed pick was counted before (#16313).
            let saved = isFirstSave
                ? TasteArenaNextDuelResponse(
                    duelId: duel.duelId, cardA: duel.cardA, cardB: duel.cardB, deck: duel.deck?.afterSavingAPair()
                )
                : duel
            currentDuel = saved
            turnResult = response
            clover = response.cloverState
            wallet = response.wallet
            xpPulse = response.xpGained != 0 ? response.xpGained : nil
            walletPulseCents = response.earnedCents > 0 ? response.earnedCents : nil
            didStageUp = response.stageUp
            isRevising = false
            priorVerdict = verdict
            hasPreviousDuel = true
            previousTurn = TasteArenaCompletedSnapshot(
                duel: saved,
                guessA: guessA,
                guessB: guessB,
                selectedTags: selectedTags,
                verdict: verdict,
                result: response
            )
        } catch {
            guard submitGeneration == targetGen, activeDuelId == targetDuelId else { return }
            if !isRevising {
                elapsedMsSoFar = elapsedMs
                duelStartedAt = Date()
            }
            selectedVerdict = isRevising ? priorVerdict : nil
            errorMessage = "Could not save that round. Try again."
        }
    }

    @MainActor
    func loadOwnerOverview() async {
        overviewLoading = true
        overviewError = nil
        defer { overviewLoading = false }
        do {
            ownerOverview = try await APIClient.shared.fetchTasteArenaOwnerOverview()
        } catch {
            overviewError = "Could not load the owner overview."
        }
    }

    @MainActor
    func updateHelperRate(userId: Int, rateCents: Int) async {
        do {
            _ = try await APIClient.shared.updateTasteArenaHelperRate(
                TasteArenaHelperRateRequest(userId: userId, rateCents: rateCents)
            )
            await loadOwnerOverview()
        } catch {
            overviewError = "Could not update that rate."
        }
    }

    private func dealKeySlot(freePlay: Bool) -> String {
        "\(APIClient.persistedLastKnownUserId() ?? "unknown"):\(freePlay ? "practice" : "wave")"
    }

    private func readStoredDealKeys() -> [String: String] {
        UserDefaults.standard.dictionary(forKey: Self.pendingDealDefaultsKey) as? [String: String] ?? [:]
    }

    @MainActor
    private func arenaState() async throws -> TasteArenaStateResponse {
        try await readState()
    }

    @MainActor
    private func deal(freePlay: Bool) async throws -> DealtPair {
        let slot = dealKeySlot(freePlay: freePlay)
        let key = keepDealKey(in: slot)
        let duel = try await fetchNextDuel(freePlay, key)
        return (duel: duel, slot: slot, key: key)
    }

    /// The key a pair is asked for with. For one key the server gives the same pair until
    /// that pair is answered, and then a new one. So a lost reply, a retry and a fresh
    /// launch bring the pair back, and a saved answer has nothing to clear (#16313).
    private func keepDealKey(in slot: String) -> String {
        var stored = readStoredDealKeys()
        if let kept = stored[slot] { return kept }
        let fresh = "next-\(UUID().uuidString)"
        stored[slot] = fresh
        UserDefaults.standard.set(stored, forKey: Self.pendingDealDefaultsKey)
        return fresh
    }

    /// The only place that clears a key, and only for a live pair on the open screen, so
    /// that the next visit starts with new cards. A wave has only so many pairs. Its key
    /// stays, because a newer screen may be using it when an old reply arrives.
    private func settleDealKey(of dealt: DealtPair) {
        var stored = readStoredDealKeys()
        guard dealt.duel.deck?.mode == "live_pool", stored[dealt.slot] == dealt.key else { return }
        stored.removeValue(forKey: dealt.slot)
        UserDefaults.standard.set(stored, forKey: Self.pendingDealDefaultsKey)
    }

    private func readStoredPayoutKeys() -> [String: String] {
        UserDefaults.standard.dictionary(forKey: Self.pendingPayoutDefaultsKey) as? [String: String] ?? [:]
    }

    private func writeStoredPayoutKeys(_ map: [String: String]) {
        UserDefaults.standard.set(map, forKey: Self.pendingPayoutDefaultsKey)
    }

    @MainActor
    func markHelperPaid(userId: Int, amountCents: Int) async {
        guard amountCents > 0 else { return }
        let slot = "\(currentUserId ?? 0):\(userId)"
        var stored = readStoredPayoutKeys()
        let idemKey = pendingPayoutKeys[slot] ?? stored[slot] ?? "pay-\(UUID().uuidString)"
        pendingPayoutKeys[slot] = idemKey
        stored[slot] = idemKey
        writeStoredPayoutKeys(stored)
        do {
            _ = try await APIClient.shared.markTasteArenaHelperPaid(
                TasteArenaMarkPaidRequest(
                    userId: userId,
                    amountCents: amountCents,
                    note: "Recorded from iOS Taste Arena",
                    idempotencyKey: idemKey
                )
            )
            if pendingPayoutKeys[slot] == idemKey {
                pendingPayoutKeys.removeValue(forKey: slot)
            }
            var latest = readStoredPayoutKeys()
            if latest[slot] == idemKey {
                latest.removeValue(forKey: slot)
                writeStoredPayoutKeys(latest)
            }
            await loadOwnerOverview()
        } catch {
            overviewError = "Could not record that payout."
        }
    }

    @MainActor
    private func resetDuelState(with duel: TasteArenaNextDuelResponse) {
        currentDuel = duel
        activeDuelId = duel.duelId
        guessA = nil
        guessB = nil
        selectedTags = []
        selectedVerdict = nil
        priorVerdict = nil
        isRevising = false
        turnResult = nil
        xpPulse = nil
        walletPulseCents = nil
        didStageUp = false
        elapsedMsSoFar = 0
        duelStartedAt = Date()
    }
}
