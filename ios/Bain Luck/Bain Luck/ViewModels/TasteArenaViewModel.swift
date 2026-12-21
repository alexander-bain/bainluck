import Combine
import Foundation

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
    @Published private(set) var submitting = false
    @Published private(set) var errorMessage: String?
    @Published private(set) var xpPulse: Int?
    @Published private(set) var walletPulseCents: Int?
    @Published private(set) var didStageUp = false
    @Published private(set) var ownerOverview: TasteArenaOwnerOverviewResponse?
    @Published private(set) var overviewLoading = false
    @Published private(set) var overviewError: String?

    private var duelStartedAt: Date = Date()

    @MainActor
    func loadInitial() async {
        loading = true
        errorMessage = nil
        defer { loading = false }
        do {
            async let stateTask = APIClient.shared.fetchTasteArenaState()
            async let duelTask = APIClient.shared.fetchTasteArenaNextDuel()
            let (state, duel) = try await (stateTask, duelTask)
            clover = state.clover
            wallet = state.wallet
            isOwner = state.isOwner
            resetDuelState(with: duel)
        } catch {
            errorMessage = "Could not load Taste Arena right now. Try again in a moment."
        }
    }

    @MainActor
    func loadNextDuel() async {
        errorMessage = nil
        do {
            let next = try await APIClient.shared.fetchTasteArenaNextDuel()
            resetDuelState(with: next)
        } catch {
            errorMessage = "Could not deal the next duel."
        }
    }

    @MainActor
    func setGuessA(_ guess: TasteArenaGuessValue) {
        guard turnResult == nil else { return }
        guessA = guess
    }

    @MainActor
    func setGuessB(_ guess: TasteArenaGuessValue) {
        guard turnResult == nil else { return }
        guessB = guess
    }

    @MainActor
    func toggleIssueTag(_ tag: String) {
        guard turnResult == nil else { return }
        if selectedTags.contains(tag) {
            selectedTags.remove(tag)
        } else {
            selectedTags.insert(tag)
        }
    }

    @MainActor
    func submitVerdict(_ verdict: String) async {
        guard let duel = currentDuel, !submitting, turnResult == nil else { return }
        selectedVerdict = verdict
        submitting = true
        errorMessage = nil
        defer { submitting = false }

        let elapsedMs = max(0, Int(Date().timeIntervalSince(duelStartedAt) * 1000))
        let payload = TasteArenaTurnRequest(
            duelId: duel.duelId,
            cardAId: duel.cardA.id,
            cardBId: duel.cardB.id,
            guessA: guessA,
            guessB: guessB,
            verdict: verdict,
            issueTags: Array(selectedTags).sorted(),
            playMs: elapsedMs
        )
        do {
            let response = try await APIClient.shared.submitTasteArenaTurn(payload)
            turnResult = response
            clover = response.cloverState
            wallet = response.wallet
            xpPulse = response.xpGained
            walletPulseCents = response.earnedCents > 0 ? response.earnedCents : nil
            didStageUp = response.stageUp
        } catch {
            selectedVerdict = nil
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

    @MainActor
    func markHelperPaid(userId: Int, amountCents: Int) async {
        guard amountCents > 0 else { return }
        do {
            _ = try await APIClient.shared.markTasteArenaHelperPaid(
                TasteArenaMarkPaidRequest(
                    userId: userId,
                    amountCents: amountCents,
                    note: "Recorded from iOS Taste Arena"
                )
            )
            await loadOwnerOverview()
        } catch {
            overviewError = "Could not record that payout."
        }
    }

    @MainActor
    private func resetDuelState(with duel: TasteArenaNextDuelResponse) {
        currentDuel = duel
        guessA = nil
        guessB = nil
        selectedTags = []
        selectedVerdict = nil
        turnResult = nil
        xpPulse = nil
        walletPulseCents = nil
        didStageUp = false
        duelStartedAt = Date()
    }
}
