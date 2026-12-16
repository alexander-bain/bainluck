import Combine
import Foundation

/// A round lives only in its sheet. Each step is a confirmed receipt or a local skip.
@MainActor
final class OwnerDiscoverReview: ObservableObject {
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
    private let remove: (Int) async throws -> OwnerDiscoverReceipt

    init(
        draw: @escaping () async throws -> OwnerDiscoverRound = { try await APIClient.shared.fetchOwnerDiscoverRound() },
        readCounts: @escaping () async throws -> OwnerDiscoverCounts = { try await APIClient.shared.fetchOwnerDiscoverCounts() },
        write: @escaping (OwnerDiscoverGrade) async throws -> OwnerDiscoverReceipt = { try await APIClient.shared.gradeOwnerDiscoverCard($0) },
        remove: @escaping (Int) async throws -> OwnerDiscoverReceipt = { try await APIClient.shared.undoOwnerDiscoverGrade($0) }
    ) {
        self.draw = draw
        self.readCounts = readCounts
        self.write = write
        self.remove = remove
    }

    var currentSession: Bool { session == DailyLabelingStore14562.shared.sessionGeneration && !Task.isCancelled }
    var index: Int { history.count }
    var answered: Int { history.compactMap { $0 }.count }
    var hidden: Int { history.filter { $0?.hidden == true }.count }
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
            round = fresh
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
        history.append(nil)
        notice = "Skipped. No judgment saved."
    }

    func answer(_ label: DiscoverVerdict, marketId: Int, reason: DiscoverBadReason? = nil, owner: Bool) async {
        guard owner, !busy, let card = current, card.marketId == marketId,
              let grade = OwnerDiscoverGrade(card: card, label: label, reason: reason) else { return }
        busy = true
        defer { busy = false }
        do {
            let saved = try await write(grade)
            guard currentSession else { return }
            guard saved.confirms(grade), saved.inRoundup == card.inRoundup, !history.contains(where: { $0?.id == saved.id }) else {
                throw URLError(.badServerResponse)
            }
            history.append(saved)
            counts = saved.counts
            if label == .kill {
                notice = card.inRoundup ? "Hidden from everyone, with the roundup it sits in." : "Hidden from everyone"
            } else {
                notice = "Saved for the Discover ranker."
            }
        } catch APIError.httpError(statusCode: 409, _) {
            if currentSession {
                self.error = "No new answer was saved. The card may have changed or closed, "
                    + "or you may have already reviewed this story. Start a new round."
            }
        } catch {
            await uncertain("Couldn’t confirm that answer. Only confirmed answers are counted here.")
        }
    }

    func undo(step: Int, owner: Bool) async {
        guard owner, currentSession, !busy, error == nil, step == index, let entry = history.last else { return }
        if let entry {
            busy = true
            defer { busy = false }
            do {
                let deleted = try await remove(entry.id)
                guard currentSession else { return }
                guard deleted.reverses(entry) else { throw URLError(.badServerResponse) }
                counts = deleted.counts
            } catch {
                await uncertain("Couldn’t confirm the undo. Check the latest totals before starting again.")
                return
            }
        }
        history.removeLast()
        stopped = false
        notice = entry == nil ? "Skip undone." : "Judgment removed."
    }

    // A lost reply might follow a successful write. Never retry it, draw a replacement
    // card silently or report that a card was hidden without the matching receipt.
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
