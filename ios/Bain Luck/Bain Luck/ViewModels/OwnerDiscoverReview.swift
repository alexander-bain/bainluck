import Combine
import Foundation

/// A round lives only in its sheet. Each step is a confirmed receipt or a local skip.
@MainActor
final class OwnerDiscoverReview: ObservableObject {
    // Kept by the signed-in inbox across sheet presentations. Never persisted.
    final class Skips {
        fileprivate var marketIDs: Set<Int> = []
    }
    private let skips: Skips
    @Published private(set) var round: OwnerDiscoverRound?
    @Published private(set) var counts: OwnerDiscoverCounts?
    @Published private(set) var busy = false
    @Published private(set) var error: String?
    @Published private(set) var notice: String?
    @Published private(set) var stopped = false
    @Published private var history: [OwnerDiscoverReceipt?] = []

    private let session = DailyLabelingStore14562.shared.sessionGeneration
    private let draw: () async throws -> OwnerDiscoverRound
    private let readCounts: () async throws -> OwnerDiscoverCounts
    private let write: (OwnerDiscoverGrade) async throws -> OwnerDiscoverReceipt

    init(
        skips: Skips = Skips(),
        draw: @escaping () async throws -> OwnerDiscoverRound = { try await APIClient.shared.fetchOwnerDiscoverRound() },
        readCounts: @escaping () async throws -> OwnerDiscoverCounts = { try await APIClient.shared.fetchOwnerDiscoverCounts() },
        write: @escaping (OwnerDiscoverGrade) async throws -> OwnerDiscoverReceipt = { try await APIClient.shared.gradeOwnerDiscoverCard($0) }
    ) {
        self.skips = skips
        self.draw = draw
        self.readCounts = readCounts
        self.write = write
    }

    var currentSession: Bool { session == DailyLabelingStore14562.shared.sessionGeneration && !Task.isCancelled }
    var index: Int { history.count }
    var answered: Int { history.compactMap { $0 }.count }
    var current: OwnerDiscoverRound.Card? {
        guard currentSession, !stopped, error == nil, let round, round.items.indices.contains(index) else { return nil }
        return round.items[index]
    }

    func start(owner: Bool) async {
        guard owner, currentSession, !busy, current == nil else { return }
        busy = true
        defer { busy = false }
        do {
            let fresh = try await draw()
            guard currentSession else { return }
            guard fresh.valid else { throw URLError(.cannotParseResponse) }
            // Verify the full draw before filtering. Preserve its order, ranks and totals.
            round = OwnerDiscoverRound(
                items: fresh.items.filter { !skips.marketIDs.contains($0.marketId) },
                choices: fresh.choices, total: fresh.total, heldBack: fresh.heldBack
            )
            counts = fresh.counts
            history.removeAll()
            stopped = false
            notice = nil
            error = nil
        } catch {
            if currentSession { self.error = "Couldn’t load fresh cards. Try again." }
        }
    }

    func stop() {
        guard !busy, current != nil else { return }
        stopped = true
    }

    func skip(marketId: Int, owner: Bool) {
        guard owner, !busy, current?.marketId == marketId else { return }
        skips.marketIDs.insert(marketId)
        history.append(nil)
        notice = "Skipped. No judgment saved."
    }

    func answer(_ label: DiscoverVerdict, marketId: Int, owner: Bool) async {
        guard owner, !busy, let card = current, card.marketId == marketId,
              round?.choices.contains(where: { $0.value == label }) == true,
              let grade = OwnerDiscoverGrade(card: card, label: label) else { return }
        busy = true
        defer { busy = false }
        do {
            let saved = try await write(grade)
            guard currentSession else { return }
            guard saved.confirms(grade), !history.contains(where: { $0?.id == saved.id }) else {
                throw URLError(.badServerResponse)
            }
            history.append(saved)
            counts = saved.counts
            notice = "Grade saved."
        } catch APIError.httpError(statusCode: 409, _) {
            if currentSession {
                self.error = "No new answer was saved. The card may have changed or closed, "
                    + "or you may have already reviewed this story. Start a new round."
            }
        } catch {
            await uncertain("Couldn’t confirm that answer. Only confirmed answers are counted here.")
        }
    }

    // A lost reply might follow a successful write. Check totals before another round.
    private func uncertain(_ message: String) async {
        guard currentSession else { return }
        error = message
        notice = nil
        counts = nil
        await reloadCounts()
    }

    func refreshCounts(owner: Bool) async {
        guard owner, currentSession, !busy else { return }
        busy = true
        defer { busy = false }
        await reloadCounts()
    }

    private func reloadCounts() async {
        let fresh = try? await readCounts()
        guard currentSession else { return }
        counts = fresh?.valid == true ? fresh : nil
    }
}
