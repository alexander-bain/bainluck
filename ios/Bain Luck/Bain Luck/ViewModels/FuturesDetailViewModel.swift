import Combine
import Foundation
import os

private let logger = Logger(subsystem: "com.bainluck", category: "futuresDetail")

protocol FuturesDetailProviding: Sendable {
    func fetchFuturesDetail(id: Int) async throws -> FuturesMarketDetail
    /// #9387 opt-in. A provider that predates it serves its default body.
    func fetchFuturesDetail(id: Int, representation: FuturesRepresentation) async throws -> FuturesMarketDetail
    /// #12577 / #12849: optional server-hydrated paired-metric set (`Nominated %` + `Wins %`).
    func fetchPairedMetricByMarket(marketId: Int) async throws -> PairedMetricSet?
}
extension FuturesDetailProviding {
    func fetchFuturesDetail(id: Int, representation: FuturesRepresentation) async throws -> FuturesMarketDetail {
        try await fetchFuturesDetail(id: id)
    }
    func fetchPairedMetricByMarket(marketId: Int) async throws -> PairedMetricSet? {
        nil
    }
}
extension APIClient: FuturesDetailProviding {}

final class FuturesDetailViewModel: ObservableObject {
    @Published private(set) var market: FuturesMarketDetail?
    @Published private(set) var pairedMetricSet: PairedMetricSet?
    @Published private(set) var lockedOutcomeOrder: [Int] = []
    @Published private(set) var loading = true
    @Published private(set) var error: String?
    @Published private(set) var chartRefreshToken = 0
    @Published private(set) var streamConnected = false

    private let requestedMarketId: Int
    var marketId: Int { market?.id ?? requestedMarketId }
    /// #9387 — what this page ASKS for. The response says what it IS
    /// (`market.effectiveRepresentation`); an ineligible board answers in source
    /// mode and the page draws exactly what it drew before.
    let representation: FuturesRepresentation
    private let client: FuturesDetailProviding
    private let makeStreamHandle: MarketStreamSubscription.Factory?
    private let now: () -> TimeInterval
    private let refreshSleep: @Sendable (TimeInterval) async -> Void
    private let minimumRefreshInterval: TimeInterval
    private var lastRefreshAt: TimeInterval?
    private var retryAt: TimeInterval = 0
    private let sleep: @Sendable (TimeInterval) async -> Void
    private let pairedSleep: @Sendable (TimeInterval) async -> Void
    private let pairedWaitBudget: TimeInterval
    private var subscription: MarketStreamSubscription?
    private var fallbackTask: Task<Void, Never>?
    private var refreshTask: Task<Void, Never>?
    private var refreshPending = false
    private var loadGeneration = 0
    private var visibilityGeneration = 0
    private var visible = false
    private var hasCompletedInitialLoad = false
    private var withdrawals: [Int: FuturesPriceReconciliation.Withdrawal] = [:]

    init(marketId: Int, representation: FuturesRepresentation = .verifiedTitle,
         client: FuturesDetailProviding = APIClient.shared,
         makeStreamHandle: MarketStreamSubscription.Factory? = nil,
         now: @escaping () -> TimeInterval = { Date().timeIntervalSince1970 },
         minimumRefreshInterval: TimeInterval = 2,
         refreshSleep: @escaping @Sendable (TimeInterval) async -> Void = {
             try? await Task.sleep(nanoseconds: UInt64($0 * 1_000_000_000))
         },
         sleep: @escaping @Sendable (TimeInterval) async -> Void = {
             try? await Task.sleep(nanoseconds: UInt64($0 * 1_000_000_000))
         },
         pairedWaitBudget: TimeInterval = 2.0,
         pairedSleep: @escaping @Sendable (TimeInterval) async -> Void = {
             try? await Task.sleep(nanoseconds: UInt64($0 * 1_000_000_000))
         }) {
        self.requestedMarketId = marketId
        self.representation = representation
        self.client = client
        self.makeStreamHandle = makeStreamHandle
        self.sleep = sleep
        self.pairedSleep = pairedSleep
        self.now = now
        self.minimumRefreshInterval = minimumRefreshInterval
        self.refreshSleep = refreshSleep
        self.pairedWaitBudget = max(0, pairedWaitBudget)
    }

    /// Bounds how long optional paired-metric hydration can delay initial paint
    /// after the primary futures response arrives (#14341). Once initial paint
    /// commits, a timed-out paired request is cancelled rather than mutating layout later.
    @MainActor
    private func awaitPairedWithinBudget(
        _ pairedTask: Task<PairedMetricSet?, Never>,
        budget: TimeInterval
    ) async -> PairedMetricSet? {
        guard budget > 0 else {
            pairedTask.cancel()
            return nil
        }
        let pairedSleepFn = self.pairedSleep
        return await withCheckedContinuation { continuation in
            var resumed = false
            var timeoutTask: Task<Void, Never>?
            let fetchWaitTask = Task { @MainActor in
                let value = await pairedTask.value
                guard !resumed else { return }
                resumed = true
                timeoutTask?.cancel()
                continuation.resume(returning: value)
            }
            timeoutTask = Task { @MainActor in
                await pairedSleepFn(budget)
                guard !resumed else { return }
                resumed = true
                pairedTask.cancel()
                fetchWaitTask.cancel()
                continuation.resume(returning: nil)
            }
        }
    }

    @MainActor
    func load() async {
        await performLoad(allowLayoutRebuild: false)
    }

    @MainActor
    private func performLoad(allowLayoutRebuild: Bool) async {
        loadGeneration += 1
        let generation = loadGeneration
        // #10874 — no visibility fence here: hiding already advances
        // `loadGeneration`, so it only ever refused a page SHOWN mid-read. A
        // market opened from outside the app (Spotlight, a link) is pushed
        // before the scene is active, so its first read always crossed that
        // and the page sat on its spinner until the stream rescued it.
        loading = market == nil
        var activePairedTask: Task<PairedMetricSet?, Never>?
        do {
            let id = marketId
            async let detailTask = client.fetchFuturesDetail(id: id, representation: representation)
            let initialPairedTask = Task<PairedMetricSet?, Never> {
                try? await client.fetchPairedMetricByMarket(marketId: id)
            }
            activePairedTask = initialPairedTask
            var fetched = try await detailTask
            guard !Task.isCancelled, generation == loadGeneration, fetched.id == id else {
                initialPairedTask.cancel()
                return
            }
            var fetchedPaired = await awaitPairedWithinBudget(initialPairedTask, budget: pairedWaitBudget)
            if let canonicalID = fetched.canonicalMarketId, canonicalID > 0, canonicalID != id {
                initialPairedTask.cancel()
                async let canonicalDetail = client.fetchFuturesDetail(id: canonicalID, representation: representation)
                let canonicalPairedTask = Task<PairedMetricSet?, Never> {
                    try? await client.fetchPairedMetricByMarket(marketId: canonicalID)
                }
                activePairedTask = canonicalPairedTask
                fetched = try await canonicalDetail
                guard !Task.isCancelled, generation == loadGeneration else {
                    canonicalPairedTask.cancel()
                    return
                }
                guard fetched.id == canonicalID,
                      fetched.canonicalMarketId == nil || fetched.canonicalMarketId == canonicalID else {
                    canonicalPairedTask.cancel()
                    throw URLError(.badServerResponse)
                }
                fetchedPaired = await awaitPairedWithinBudget(canonicalPairedTask, budget: pairedWaitBudget)
            }
            guard !Task.isCancelled, generation == loadGeneration else {
                activePairedTask?.cancel()
                return
            }
            let previousMarket = market
            let isFirstCommitOrManualRefresh = !hasCompletedInitialLoad || allowLayoutRebuild
            adopt(fetched)
            if let currentMarket = market {
                let previousOutById = Dictionary(
                    (previousMarket?.outcomes ?? []).map { ($0.id, $0.isOut == true) },
                    uniquingKeysWith: { first, _ in first }
                )
                let outStateChanged = previousMarket != nil && currentMarket.outcomes.contains { outcome in
                    previousOutById[outcome.id] != (outcome.isOut == true)
                }
                let mustRebuildOrder = isFirstCommitOrManualRefresh
                    || FuturesPriceReconciliation.isSettled(currentMarket)
                    || outStateChanged
                if mustRebuildOrder {
                    lockedOutcomeOrder = FuturesAtlasPresentation11666.initialOrderedOutcomeIds(
                        for: currentMarket,
                        now: Date(timeIntervalSince1970: now())
                    )
                }
            }
            if isFirstCommitOrManualRefresh {
                if let fetchedPaired, !fetchedPaired.entries.isEmpty {
                    pairedMetricSet = fetchedPaired
                } else if allowLayoutRebuild {
                    pairedMetricSet = nil
                }
                hasCompletedInitialLoad = true
            } else if pairedMetricSet != nil, let fetchedPaired, !fetchedPaired.entries.isEmpty {
                pairedMetricSet = fetchedPaired
            }
            error = nil
        } catch {
            activePairedTask?.cancel()
            guard !Task.isCancelled, generation == loadGeneration else { return }
            if let seconds = FuturesPriceReadCooldown.seconds(for: error) {
                retryAt = max(retryAt, now() + seconds)
                // A refused final invalidation is still owed, even on a healthy wire.
                if refreshTask != nil { refreshPending = true }
            }
            self.error = error.localizedDescription
            logger.error("Failed to load futures \(self.marketId): \(error)")
        }
        loading = false
        configureStream()
    }

    /// Pull-to-refresh: re-read the detail AND the chart. `adopt` already moves
    /// the chart when the body changed; an unchanged body still owes the reader
    /// a fresh chart read, exactly once (#9387), and rebuilds locked order (#14341).
    @MainActor
    func refresh() async {
        let token = chartRefreshToken
        // In a task of its own: a pull's task ends when the page redraws under it (#16703).
        await Task { await performLoad(allowLayoutRebuild: true) }.value
        if chartRefreshToken == token { chartRefreshToken += 1 }
    }

    @MainActor
    func setVisible(_ value: Bool) {
        guard value != visible else { return }
        visible = value
        visibilityGeneration += 1
        if !value {
            loadGeneration += 1
            subscription?.stop()
            fallbackTask?.cancel()
            fallbackTask = nil
            refreshTask?.cancel()
            refreshTask = nil
            refreshPending = false
        } else {
            configureStream()
        }
    }

    @MainActor
    private func adopt(_ fetched: FuturesMarketDetail) {
        let held = market
        let accepted = FuturesPriceReconciliation.adopting(fetched, over: held, withdrawals: &withdrawals)
        market = accepted
        if let held {
            // This token refreshes the chart, not a pushed-price receipt. An
            // accepted unclocked first quote still needs a matching chart.
            let changed = held.source != accepted.source
                || held.effectiveRepresentation != accepted.effectiveRepresentation
                || held.outcomes.map(\.id) != accepted.outcomes.map(\.id)
                || held.outcomes.map(\.probability) != accepted.outcomes.map(\.probability)
                || held.outcomes.map { $0.contributingSources ?? [] }
                    != accepted.outcomes.map { $0.contributingSources ?? [] }
            if changed || FuturesPriceReconciliation.hasNewObservation(accepted, over: held) {
                chartRefreshToken += 1
            }
        }
    }

    @MainActor
    private func configureStream() {
        guard visible else { return }
        if let market, FuturesPriceReconciliation.isSettled(market) {
            subscription?.stop()
            fallbackTask?.cancel()
            fallbackTask = nil
            return
        }
        if subscription == nil {
            subscription = MarketStreamSubscription(makeHandle: makeStreamHandle,
                onInvalidate: { [weak self] ids in
                    guard let self, ids.contains(self.marketId) else { return }
                    self.requestRefresh()
                }, onConnectionChange: { [weak self] connected in self?.streamConnected = connected })
        }
        subscription?.start(ids: [marketId])
        guard fallbackTask == nil else { return }
        let pause = sleep
        fallbackTask = Task { @MainActor [weak self] in
            while !Task.isCancelled {
                await pause(60)
                guard !Task.isCancelled, let self, self.visible else { return }
                // A socket can remain healthy after the final invalidation's
                // authoritative read failed. Keep retrying that unpaid read.
                if !self.streamConnected || self.error != nil { self.requestRefresh() }
            }
        }
    }

    /// At most one fetch plus one trailing fetch for a burst, no faster than
    /// two seconds between automatic dispatches. The latest
    /// invalidation cannot be dropped while an older response is in flight.
    @MainActor
    private func requestRefresh() {
        guard visible else { return }
        if refreshTask != nil { refreshPending = true; return }
        let visibility = visibilityGeneration
        refreshTask = Task { @MainActor [weak self] in
            guard let self else { return }
            repeat {
                let nextEligible = max(self.retryAt,
                    self.lastRefreshAt.map { $0 + self.minimumRefreshInterval } ?? self.now())
                let delay = nextEligible - self.now()
                if delay > 0 { await self.refreshSleep(delay) }
                guard !Task.isCancelled, self.visible,
                      self.visibilityGeneration == visibility else { return }
                // Everything received during the wait is covered by this read.
                self.refreshPending = false
                self.lastRefreshAt = self.now()
                await self.load()
                guard !Task.isCancelled, self.visible,
                      self.visibilityGeneration == visibility else { return }
            } while self.refreshPending
            self.refreshTask = nil
        }
    }
}
