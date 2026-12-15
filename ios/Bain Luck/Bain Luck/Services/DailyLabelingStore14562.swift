import Combine
import Foundation

/// Tracks listed-labeler batch progress and remaining count for the My Stuff badge (#14562).
/// Never fetches or reveals anything when `isListedLabeler` is false.
@MainActor
final class DailyLabelingStore14562: ObservableObject {
    static let shared = DailyLabelingStore14562()

    @Published private(set) var batches: [UnifiedBatchSummaryOption14562] = []
    @Published private(set) var dailyStreak: Int = 0
    @Published private(set) var flaggedResolvedMessage: String?
    @Published private(set) var dailyStatusMessage: String?
    @Published private(set) var isRefreshing: Bool = false

    private let fetchBatchesHandler: () async throws -> UnifiedBatchListResponse14562

    init(
        fetchBatchesHandler: @escaping () async throws -> UnifiedBatchListResponse14562 = {
            try await APIClient.shared.fetchUnifiedLabelBatches14562(grader: nil)
        }
    ) {
        self.fetchBatchesHandler = fetchBatchesHandler
    }

    var primaryDailyBatch: UnifiedBatchSummaryOption14562? {
        batches.first(where: { $0.isDailyTriage })
    }

    /// Matches the batch-selection priority of `DailyLabelingViewModel14562.load`:
    /// today's unfinished daily set first, then the next unfinished set in server order,
    /// then the first available set when all are finished.
    static func nextOpenBatch(from batches: [UnifiedBatchSummaryOption14562]) -> UnifiedBatchSummaryOption14562? {
        batches.first(where: { $0.isDailyTriage && $0.remainingCount > 0 })
            ?? batches.first(where: { $0.remainingCount > 0 })
            ?? batches.first
    }

    var nextOpenBatch: UnifiedBatchSummaryOption14562? {
        Self.nextOpenBatch(from: batches)
    }

    var nextOpenRemainingCount: Int {
        nextOpenBatch?.remainingCount ?? 0
    }

    var nextOpenNonDailyLabel: String? {
        guard let batch = nextOpenBatch,
              batch.remainingCount > 0,
              !batch.isDailyTriage else {
            return nil
        }
        let short = batch.shortLabel.trimmingCharacters(in: .whitespacesAndNewlines)
        if !short.isEmpty {
            return short
        }
        let title = batch.title.trimmingCharacters(in: .whitespacesAndNewlines)
        return title.isEmpty ? nil : title
    }

    var remainingDailyCount: Int {
        batches.first(where: { $0.isDailyTriage })?.remainingCount ?? 0
    }

    var hasPendingDailyCards: Bool {
        remainingDailyCount > 0
    }

    func reset() {
        batches = []
        dailyStreak = 0
        flaggedResolvedMessage = nil
        dailyStatusMessage = nil
        isRefreshing = false
    }

    func refreshIfListedLabeler(_ isListed: Bool) async {
        guard isListed else {
            reset()
            return
        }
        guard !isRefreshing else { return }
        isRefreshing = true
        defer { isRefreshing = false }

        do {
            let response = try await fetchBatchesHandler()
            apply(batchList: response)
        } catch {
            // Transient fetch failure preserves prior count without leaking data.
        }
    }

    func apply(batchList: UnifiedBatchListResponse14562) {
        batches = batchList.batches
        if let streak = batchList.dailyStreak {
            dailyStreak = streak
        }
        flaggedResolvedMessage = batchList.flaggedResolvedMessage
        dailyStatusMessage = batchList.dailyStatusMessage
    }

    /// Immediately decrements the remaining badge count after an in-app answer
    /// so returning to My Stuff clears the badge to 0 on the final card.
    func applyAnsweredCard(
        batchId: String,
        dailyStreak updatedStreak: Int?
    ) {
        if let updatedStreak {
            dailyStreak = updatedStreak
        }
        guard let idx = batches.firstIndex(where: { $0.batchId == batchId }) else { return }
        let existing = batches[idx]
        let nextCompleted = min(existing.totalItems, existing.completedCount + 1)
        batches[idx] = UnifiedBatchSummaryOption14562(
            batchId: existing.batchId,
            surface: existing.surface,
            questionKind: existing.questionKind,
            title: existing.title,
            shortLabel: existing.shortLabel,
            intro: existing.intro,
            exampleCount: existing.exampleCount,
            totalItems: existing.totalItems,
            completedCount: nextCompleted
        )
    }

    /// Synchronizes local batch completion against a freshly loaded detail payload.
    func syncBatchDetail(_ detail: UnifiedBatchDetailResponse14562) {
        if let streak = detail.dailyStreak {
            dailyStreak = streak
        }
        if let resolvedMsg = detail.flaggedResolvedMessage {
            flaggedResolvedMessage = resolvedMsg
        }
        guard let idx = batches.firstIndex(where: { $0.batchId == detail.batchId }) else { return }
        let existing = batches[idx]
        batches[idx] = UnifiedBatchSummaryOption14562(
            batchId: existing.batchId,
            surface: existing.surface,
            questionKind: existing.questionKind,
            title: existing.title,
            shortLabel: existing.shortLabel,
            intro: existing.intro,
            exampleCount: existing.exampleCount,
            totalItems: detail.totalItems,
            completedCount: min(detail.totalItems, detail.alreadyCompleted)
        )
    }
}
