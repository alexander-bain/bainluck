import Combine
import Foundation

/// Testable wrapper over `AnonymousFunnelCounts608A` so Slice 1 unit tests can assert exact
/// funnel emission counts without relying on global `UserDefaults` deduplication.
nonisolated struct DailyGameFunnelRecorder12619: Sendable {
    let recordFirstCardAnswered: @Sendable () -> Void
    let recordEasyFinished: @Sendable () -> Void
    let recordAllFifteenFinished: @Sendable () -> Void
    let recordInviteSent: @Sendable () -> Void
    let recordReminderChoice: @Sendable (Bool) -> Void
    let recordAccountChoice: @Sendable (Bool) -> Void

    static let live = DailyGameFunnelRecorder12619(
        recordFirstCardAnswered: { AnonymousFunnelCounts608A.shared.recordFirstCardAnswered() },
        recordEasyFinished: { AnonymousFunnelCounts608A.shared.recordEasyFinished() },
        recordAllFifteenFinished: { AnonymousFunnelCounts608A.shared.recordAllFifteenFinished() },
        recordInviteSent: { AnonymousFunnelCounts608A.shared.recordInviteSent() },
        recordReminderChoice: { AnonymousFunnelCounts608A.shared.recordReminderChoice(accepted: $0) },
        recordAccountChoice: { AnonymousFunnelCounts608A.shared.recordAccountChoice(accepted: $0) }
    )
}

/// Playable state machine for the iPhone daily game (`#12619` PR 1).
///
/// Drives:
/// - `GET /api/guess/today` loading
/// - 3 steps (Easy / Medium / Hard, 5 cards each)
/// - Per-card elapsed time recorded (`703: A`: no countdown clock or timeout lock)
/// - `"Played today"` milestone at 5 Easy cards + isolated no-op Day-N ping (`569: A`)
@MainActor
final class DailyGameViewModel12619: ObservableObject {
    enum Phase: Equatable {
        case loading
        case failed(String)
        case betCheckGate
        case playingCard
        case revealedCard(CardReveal)
        case stepComplete(Int)
        case finished
    }

    struct CardReveal: Equatable {
        let cardIndex: Int
        let guess: Int?
        let points: Int
        let timedOut: Bool
        let coinTapIndex: Int?
    }

    struct TopicSummary: Identifiable, Equatable {
        let topic: String
        let points: Int
        let maxPoints: Int
        var id: String { topic }
    }

    enum BackTomorrowSyncState15268: Equatable, Sendable {
        case idle
        case saving
        case saved
        case failed
    }

    @Published private(set) var phase: Phase = .loading
    @Published private(set) var newerDailyAvailable = false
    @Published private(set) var edition: DailyGameEdition12619?
    @Published private(set) var currentIndex: Int = 0
    @Published private(set) var answers: [Int?] = []
    @Published private(set) var stepTimes: [Int] = []
    @Published private(set) var timedOutIndices: Set<Int> = []
    @Published private(set) var cardElapsedSeconds: Int = 0
    private var lastCardTick: ContinuousClock.Instant?
    private var cardTailTenths = 0
    private var stepRemainderTenths = 0
    @Published private(set) var isPlayedToday: Bool
    @Published var draftGuess: Int?
    @Published private(set) var betCheckChoice: DailyGameBetCheckChoice12619?
    @Published private(set) var betCheckBannerChoice: DailyGameBetCheckChoice12619?
    @Published private(set) var likedCardIds: Set<String> = []
    @Published private(set) var betCheckCompletedOnDevice: Bool
    @Published private(set) var backTomorrowChoice: DailyGameBackTomorrowChoice12619?
    @Published private(set) var backTomorrowSyncState: BackTomorrowSyncState15268 = .idle
    @Published private(set) var hasSentChallengeToday: Bool = false
    @Published private(set) var liveReturnForecastPercent: Int?
    @Published private(set) var postResultAsk: DailyGamePostResultAsk12619 = .challenge
    @Published private(set) var isPracticeReplay: Bool = false
    @Published private(set) var playedPackVersion: String? = nil
    @Published private(set) var activeFriendCardTargetIndex15273: Int? = nil
    private var activeFriendCardLink15273: DailyFriendCardLink15273? = nil
    private var handledFriendCardLinks15273: Set<DailyFriendCardLink15273> = []

    private(set) var restoredAccountGame: DailyGameAccountRead15290.Game?
    @Published private(set) var restoredAccountDaysPlayed: Int?
    @Published private(set) var restoredAccountStreak = 0
    @Published private(set) var restoredAccountStats15594: DailyGameMyStats15594?
    @Published private(set) var accountStatsLoadFailed15594 = false
    private var restoredAccountIncludesDayPT: String?
    private var restoredAccountFetchedDayPT: String?
    private var restoredAccountStatsDayPT15594: String?
    private var restoredAccountStatsIncludesToday15594 = false
    private var accountUserID: String?
    private var accountAPI = APIClient.shared
    private var midnightTask: Task<Void, Never>?
    private var watchedDayPT: String?
    private let loader: @Sendable () async throws -> DailyGameEdition12619
    private let tracker: DailyGameReturnPing12619
    private let funnel: DailyGameFunnelRecorder12619
    private let signedInBackTomorrowSender: @Sendable (String, DailyGameBackTomorrowChoice12619) async throws -> APIClient.ReturnForecastSelectionResult15268
    private let anonymousBackTomorrowRecorder: @Sendable (DailyGameBackTomorrowChoice12619) -> Void
    private var isGameVisible = false
    private let usesLegacyGuestFallbackOnNil: Bool
    private let runClockLoop: Bool
    private var clockTask: Task<Void, Never>?
    private var backTomorrowTask: Task<Void, Never>?
    private var loadingDayPT: String?
    private var loadID = UUID()
    private var lastAttemptedDayPT: String?
    private let initialTodayDayPT: String

    init(
        loader: (@Sendable () async throws -> DailyGameEdition12619)? = nil,
        tracker: DailyGameReturnPing12619 = .shared,
        funnel: DailyGameFunnelRecorder12619 = .live,
        backTomorrowSender: (@Sendable (String, DailyGameBackTomorrowChoice12619, Bool) async -> Int?)? = nil,
        signedInBackTomorrowSender: (@Sendable (String, DailyGameBackTomorrowChoice12619) async throws -> APIClient.ReturnForecastSelectionResult15268)? = nil,
        anonymousBackTomorrowRecorder: (@Sendable (DailyGameBackTomorrowChoice12619) -> Void)? = nil,
        runClockLoop: Bool = true,
        todayDayPT: String = DailyGameBadge625A.pacificDayString()
    ) {
        self.initialTodayDayPT = todayDayPT
        self.loader = loader ?? { try await APIClient.shared.fetchDailyGameToday12619() }
        self.tracker = tracker
        self.funnel = funnel
        if let signedInBackTomorrowSender {
            self.signedInBackTomorrowSender = signedInBackTomorrowSender
            self.anonymousBackTomorrowRecorder = anonymousBackTomorrowRecorder
                ?? { AnonymousFunnelCounts608A.shared.recordBackTomorrowChoice($0) }
            self.usesLegacyGuestFallbackOnNil = false
        } else if let backTomorrowSender {
            self.signedInBackTomorrowSender = { dayPT, choice in
                let pct = await backTomorrowSender(dayPT, choice, true)
                return APIClient.ReturnForecastSelectionResult15268(
                    recorded: pct != nil,
                    predictedPct: pct
                )
            }
            self.anonymousBackTomorrowRecorder = anonymousBackTomorrowRecorder ?? { choice in
                Task { @Sendable in
                    _ = await backTomorrowSender(todayDayPT, choice, false)
                }
            }
            self.usesLegacyGuestFallbackOnNil = true
        } else {
            self.signedInBackTomorrowSender = { dayPT, choice in
                try await APIClient.shared.recordGuessReturnForecastSelection(
                    dayPT: dayPT,
                    selfForecast: choice.rawValue
                )
            }
            self.anonymousBackTomorrowRecorder = anonymousBackTomorrowRecorder
                ?? { AnonymousFunnelCounts608A.shared.recordBackTomorrowChoice($0) }
            self.usesLegacyGuestFallbackOnNil = false
        }
        self.runClockLoop = runClockLoop
        self.betCheckCompletedOnDevice = tracker.hasAnsweredBetCheck
        let hasLocalCompletion = tracker.loadLocalCompletion(for: todayDayPT) != nil
        self.isPlayedToday = tracker.isPlayedToday(dayPT: todayDayPT) || hasLocalCompletion
    }

    deinit {
        clockTask?.cancel()
        midnightTask?.cancel()
        backTomorrowTask?.cancel()
    }

    var pack: DailyGamePack12619? { edition?.pack }

    private func watchForPacificMidnight(after date: Date) {
        let day = DailyGameBadge625A.pacificDayString(for: date)
        guard runClockLoop, watchedDayPT != day else { return }
        watchedDayPT = day
        midnightTask?.cancel()
        midnightTask = Task { [weak self] in
            do { try await DailyGameBadge625A.waitForPacificMidnight(after: date) }
            catch { return }
            guard let self, !Task.isCancelled else { return }
            self.midnightTask = nil
            // A visible result or untouched edition can roll forward immediately.
            // Do not take answers away from someone still playing this edition.
            guard self.phase == .finished || self.answers.isEmpty else { return }
            await self.reloadIfPacificDayChanged()
        }
    }

    var currentCard: DailyGameCard12619? {
        guard let pack, pack.cards.indices.contains(currentIndex) else { return nil }
        return pack.cards[currentIndex]
    }

    var perStepCount: Int {
        max(1, pack?.perRound ?? 5)
    }

    var currentStepIndex: Int {
        currentIndex / perStepCount
    }

    var indexWithinStep: Int {
        (currentIndex % perStepCount) + 1
    }

    var totalPoints: Int {
        guard let pack else { return 0 }
        var sum = 0
        for (idx, card) in pack.cards.enumerated() where idx < answers.count {
            sum += DailyGameScoring12619.pointsFor(card, guess: answers[idx])
        }
        return sum
    }

    var maxPossiblePoints: Int {
        guard let pack else { return 0 }
        return DailyGameScoring12619.packMaxPoints(pack)
    }

    var pureLuckTotalPoints: Int {
        guard let pack else { return 0 }
        return runningTotals(upTo: pack.cards.count).pureLuckTotal
    }

    func runningTotals(upTo completedCount: Int) -> (yourTotal: Int, pureLuckTotal: Int) {
        guard let pack else { return (0, 0) }
        let upTo = max(0, min(completedCount, pack.cards.count))
        let padded: [Int?] = (0..<pack.cards.count).map { idx in
            idx < answers.count ? answers[idx] : nil
        }
        let coin = DailyGameWinChanceA9.coinEntry(for: pack)
        let mine = DailyGameWinChanceA9.totalPoints(pack: pack, guesses: padded, upTo: upTo)
        let luck = DailyGameWinChanceA9.totalPoints(pack: pack, guesses: coin.guesses, upTo: upTo)
        return (mine, luck)
    }

    func toggleLikedCard(_ id: String) {
        if likedCardIds.contains(id) {
            likedCardIds.remove(id)
        } else {
            likedCardIds.insert(id)
        }
    }

    /// Validated per-step elapsed seconds (`1...3` entries) ready for `POST /api/guess/groups/{code}/entries`.
    var submissionStepTimes: [Int] {
        let stepCount = min(3, max(1, pack?.steps.count ?? 3))
        let maxPerStep = perStepCount * DailyGameScoring12619.maxReportedSecondsPerCard
        return Self.normalizedStepTimes(stepTimes, stepCount: stepCount, maxPerStep: maxPerStep)
    }

    private static func normalizedStepTimes(_ raw: [Int]?, stepCount: Int, maxPerStep: Int) -> [Int] {
        (0..<stepCount).map { idx in
            guard let raw, idx < raw.count else { return 0 }
            return min(maxPerStep, max(0, raw[idx]))
        }
    }

    /// Server-only return forecast percentage (`633`). Remains `nil` (slot hidden) until
    /// `GET /api/guess/today` or `POST /api/guess/return-forecast/activity` supplies a valid `0...100` integer;
    /// never computed or defaulted on-device.
    var returnForecastPercent: Int? {
        if let live = liveReturnForecastPercent, (0...100).contains(live) {
            return live
        }
        guard let pct = edition?.returnForecastPercent, (0...100).contains(pct) else {
            return nil
        }
        return pct
    }

    /// True when the edition on screen is today's Daily rather than an earlier day
    /// carried past midnight Pacific (`newerDailyAvailable`) or marked non-today by the server.
    var isShowingTodaysDaily: Bool {
        guard !newerDailyAvailable else { return false }
        guard let edition else { return true }
        if edition.isToday == false { return false }
        if let todayDay = edition.todayDay, !todayDay.isEmpty, edition.day != todayDay {
            return false
        }
        return true
    }

    var hasPlayedCurrentPacificDay: Bool {
        if newerDailyAvailable {
            return tracker.isPlayedToday(dayPT: DailyGameBadge625A.pacificDayString())
        }
        return isPlayedToday
    }

    /// Consecutive Pacific-day streak reported by the device tracker or restored account game for reminders.
    var currentStreak: Int {
        let dayPT = edition?.day ?? edition?.pack.id ?? lastAttemptedDayPT ?? initialTodayDayPT
        if restoredAccountGame?.dayPt == dayPT {
            return restoredAccountStreak
        }
        return tracker.currentStreak(on: dayPT)
    }

    /// Up to three distinct followable subjects drawn from the pack's `follow_targets`.
    var followBridgeTargets: [DailyGameFollowTarget12619] {
        guard let pack else { return [] }
        var seenMarketIds = Set<Int>()
        var collected: [DailyGameFollowTarget12619] = []
        for card in pack.cards {
            for target in card.followTargets {
                guard target.marketId > 0,
                      !target.short.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty,
                      seenMarketIds.insert(target.marketId).inserted else {
                    continue
                }
                collected.append(target)
                if collected.count == 3 {
                    return collected
                }
            }
        }
        return collected
    }

    var topicSummaries: [TopicSummary] {
        guard let pack else { return [] }
        let orderedTopics = pack.topics.isEmpty
            ? Array(NSOrderedSet(array: pack.cards.map(\.topic))) as? [String] ?? []
            : pack.topics
        return orderedTopics.map { topic in
            var earned = 0
            var possible = 0
            for (idx, card) in pack.cards.enumerated() where card.topic == topic {
                possible += DailyGameScoring12619.fullPoints(card)
                if idx < answers.count {
                    earned += DailyGameScoring12619.pointsFor(card, guess: answers[idx])
                }
            }
            return TopicSummary(topic: topic, points: earned, maxPoints: possible)
        }
    }

    var coinComparison: (playerBetter: Int, coinBetter: Int, level: Int, totalCards: Int)? {
        cardByCardComparison(upTo: pack?.cards.count ?? 0)
    }

    func cardByCardComparison(upTo limit: Int) -> (playerBetter: Int, coinBetter: Int, level: Int, totalCards: Int)? {
        guard let pack, !pack.cards.isEmpty else { return nil }
        let playedCount = min(limit, min(pack.cards.count, answers.count))
        guard playedCount > 0 else { return nil }
        var playerBetter = 0
        var coinBetter = 0
        var level = 0
        for idx in 0..<playedCount {
            let card = pack.cards[idx]
            let playerPts = DailyGameScoring12619.pointsFor(card, guess: answers[idx])
            let coinPick = DailyGameWinChanceA9.coinGuess(pack: pack, index: idx)
            let coinPts = DailyGameScoring12619.pointsFor(card, guess: coinPick)
            if playerPts > coinPts {
                playerBetter += 1
            } else if coinPts > playerPts {
                coinBetter += 1
            } else {
                level += 1
            }
        }
        return (playerBetter, coinBetter, level, playedCount)
    }

    var canLockInDraft: Bool {
        guard let card = currentCard, phase == .playingCard else { return false }
        return DailyGameScoring12619.isValidGuess(card, guess: draftGuess)
    }

    /// Decision `670: A` (`#14822` Row A9): running score against Pure Luck plus Monte Carlo
    /// win chance (matching `frontend/lib/guess/winChance.ts`) after every completed card.
    var inPlayScoreboard: DailyGameInPlayScoreboardA9? {
        guard let pack, !pack.cards.isEmpty else { return nil }
        let completedCount: Int
        switch phase {
        case .playingCard:
            completedCount = min(pack.cards.count, min(currentIndex, answers.count))
        case .revealedCard(let reveal):
            completedCount = min(pack.cards.count, reveal.cardIndex + 1)
        case .stepComplete(let stepIndex):
            completedCount = min(pack.cards.count, (stepIndex + 1) * perStepCount)
        case .loading, .failed, .betCheckGate, .finished:
            return nil
        }
        return DailyGameWinChanceA9.inPlayScoreboard(
            pack: pack,
            playerAnswers: answers,
            completedCount: completedCount
        )
    }

    func completedCount(inStep stepIndex: Int) -> Int {
        guard let pack else { return 0 }
        let per = perStepCount
        let start = stepIndex * per
        let end = min(pack.cards.count, start + per)
        guard start < end else { return 0 }
        return (start..<end).filter { $0 < answers.count }.count
    }

    /// The Play door promises a result only after a full Daily.
    func hasCompletedTodayOnDevice(date: Date = Date()) -> Bool {
        let day = DailyGameBadge625A.pacificDayString(for: date)
        if edition?.pack.id == day, phase == .finished || restoredAccountGame != nil { return true }
        return tracker.loadLocalCompletion(for: day) != nil
    }

    /// Refreshes `isPlayedToday` synchronously from on-device completion storage.
    func refreshPlayedTodayFromTracker(date: Date = Date()) {
        watchForPacificMidnight(after: date)
        if tracker.isPlayedToday(dayPT: DailyGameBadge625A.pacificDayString(for: date)) {
            isPlayedToday = true
        }
    }

    /// True once this device has finished at least one Daily game (`Call 214`).
    func hasFinishedAnyGameOnDevice(date: Date = Date()) -> Bool {
        hasCompletedTodayOnDevice(date: date) || tracker.hasFinishedAnyGame()
    }

    /// True when the active signed-in account or this device has finished at least one Daily game (`#15310`).
    func hasFinishedAnyGame(date: Date = Date()) -> Bool {
        if hasFinishedAnyGameOnDevice(date: date) { return true }
        guard accountUserID != nil else { return false }
        if let days = restoredAccountDaysPlayed {
            return days > 0
        }
        return (restoredAccountStats15594?.available == true) && (restoredAccountStats15594?.daysPlayed ?? 0) > 0
    }

    /// Returning-player summary on the Play door for signed-in players with finished Daily history (`#15310`).
    /// Reads account-backed counts from `GET /api/guess/me/games` atomically when signed in so website and
    /// prior-device history appear on a new phone without client-side count/streak drift; falls back to
    /// on-device stats when offline or before any game has been saved to the account.
    func returningPlayDoorSummary(
        date: Date = Date(),
        playerGivenName: String?
    ) -> PlayDoorWelcomeBackSummary15310? {
        let day = DailyGameBadge625A.pacificDayString(for: date)
        if accountUserID != nil, let accountDays = restoredAccountDaysPlayed {
            if accountDays > 0 {
                // A game finished on this phone counts at once. The account read says whether it already
                // holds today, so today is added only until it does, and never twice.
                let today = hasCompletedTodayOnDevice(date: date) && restoredAccountIncludesDayPT != day ? 1 : 0
                return PlayDoorWelcomeBackSummary15310(
                    givenName: playerGivenName,
                    gamesPlayed: accountDays + today,
                    streakDays: max(0, restoredAccountStreak) + today
                )
            }
            guard hasFinishedAnyGameOnDevice(date: date) else { return nil }
        }
        guard hasFinishedAnyGameOnDevice(date: date) else { return nil }
        let gamesPlayed = max(1, tracker.playedDaysCount())
        let streakDays = tracker.currentStreak(on: day)
        return PlayDoorWelcomeBackSummary15310(
            givenName: playerGivenName,
            gamesPlayed: gamesPlayed,
            streakDays: streakDays
        )
    }

    /// Reloads today's edition when nothing has loaded yet or when the Pacific
    /// calendar day has rolled over since the loaded edition (`#12619` Piece 1b).
    func reloadIfPacificDayChanged(date: Date = Date()) async {
        refreshPlayedTodayFromTracker(date: date)
        let currentDay = DailyGameBadge625A.pacificDayString(for: date)
        guard loadingDayPT != currentDay else { return }
        if case .loading = phase {
            await load(restoreSavedCompletion: true, expectedDayPT: currentDay)
            return
        }
        let loadedDay = edition?.day ?? edition?.pack.id ?? lastAttemptedDayPT
        if loadedDay != currentDay {
            if pack != nil, !isPracticeReplay, !answers.isEmpty,
               phase != .finished || newerDailyAvailable {
                newerDailyAvailable = true
                return
            }
            await load(restoreSavedCompletion: true, expectedDayPT: currentDay)
        }
    }

    /// Binds the active signed-in account before loading so a finish saved elsewhere opens directly on this phone.
    func refreshForPlayDoor(
        accountUserID userID: String?,
        date: Date = Date(),
        api: APIClient = .shared,
        forceStatsRefresh: Bool = false
    ) async {
        let changedOwner = userID != accountUserID
        accountUserID = userID
        accountAPI = api
        let day = DailyGameBadge625A.pacificDayString(for: date)
        if changedOwner || userID == nil {
            restoredAccountDaysPlayed = nil
            restoredAccountStreak = 0
            restoredAccountIncludesDayPT = nil
            restoredAccountFetchedDayPT = nil
            restoredAccountStats15594 = nil
            accountStatsLoadFailed15594 = false
            restoredAccountStatsDayPT15594 = nil
            restoredAccountStatsIncludesToday15594 = false
        }
        let completedTodayLocally = hasCompletedTodayOnDevice(date: date)
        if changedOwner, restoredAccountGame != nil {
            restoredAccountGame = nil
            await load(restoreSavedCompletion: true, expectedDayPT: day)
            if userID != nil, restoredAccountFetchedDayPT != day || restoredAccountDaysPlayed == nil {
                await refreshAccountSummaryOnly(dayPT: day)
            }
            if userID != nil {
                await refreshAccountStats15594IfNeeded(dayPT: day, completedToday: completedTodayLocally, force: forceStatsRefresh)
            }
            return
        }
        if edition?.pack.id == day,
           phase != .loading,
           !isPracticeReplay,
           let pack {
            let needsAccountRead = restoredAccountGame == nil
                || restoredAccountDaysPlayed == nil
                || restoredAccountFetchedDayPT != day
                || (completedTodayLocally && restoredAccountIncludesDayPT != day)
            if needsAccountRead {
                _ = await restoreAccountResult(for: pack, expectedPackVersion: edition?.packVersion)
            }
        } else {
            await reloadIfPacificDayChanged(date: date)
            if userID != nil,
               restoredAccountFetchedDayPT != day
                || restoredAccountDaysPlayed == nil
                || (completedTodayLocally && restoredAccountIncludesDayPT != day) {
                await refreshAccountSummaryOnly(dayPT: day)
            }
        }
        if userID != nil {
            await refreshAccountStats15594IfNeeded(dayPT: day, completedToday: completedTodayLocally, force: forceStatsRefresh)
        }
    }

    private func refreshAccountStats15594IfNeeded(
        dayPT: String,
        completedToday: Bool,
        force: Bool
    ) async {
        let needsRefresh = force
            || restoredAccountStats15594 == nil
            || accountStatsLoadFailed15594
            || restoredAccountStatsDayPT15594 != dayPT
            || (completedToday && !restoredAccountStatsIncludesToday15594)
        guard needsRefresh else { return }
        await refreshAccountStats15594(dayPT: dayPT, completedToday: completedToday)
    }

    /// Loads `GET /api/guess/me/stats` for the signed-in account with a stale-owner guard (`#15594`).
    func refreshAccountStats15594(
        dayPT: String = DailyGameBadge625A.pacificDayString(),
        completedToday: Bool? = nil,
        force: Bool = false
    ) async {
        if force {
            accountStatsLoadFailed15594 = false
        }
        let finishedToday = completedToday ?? hasCompletedTodayOnDevice()
        while let owner = accountUserID {
            do {
                let response = try await accountAPI.fetchMyGuessStats15594()
                guard !Task.isCancelled else { return }
                guard accountUserID == owner else { continue }
                restoredAccountStats15594 = response
                accountStatsLoadFailed15594 = !response.available
                if response.available {
                    restoredAccountStatsDayPT15594 = dayPT
                    restoredAccountStatsIncludesToday15594 = finishedToday || response.recentPlays.contains(where: { $0.day == dayPT })
                }
                return
            } catch {
                guard !Task.isCancelled else { return }
                guard accountUserID == owner else { continue }
                if restoredAccountStats15594 == nil {
                    accountStatsLoadFailed15594 = true
                }
                return
            }
        }
    }

    private func applyAccountStats(
        from response: DailyGameAccountRead15290,
        defaultDayPT: String,
        excludeUnusableToday: Bool = false
    ) {
        let serverClaimsToday = response.dailyPlayed == true || response.dailyGame != nil
        // A saved result this phone cannot open is offered again, so both numbers leave today out.
        let leftOut = (excludeUnusableToday && serverClaimsToday) ? 1 : 0
        if let rawDays = response.dailyDaysPlayed ?? (response.dailyGame != nil ? 1 : nil) {
            restoredAccountDaysPlayed = max(0, rawDays - leftOut)
        }
        restoredAccountStreak = max(0, response.dailyStreak - leftOut)
        restoredAccountFetchedDayPT = response.dayPt ?? defaultDayPT
        if !excludeUnusableToday && serverClaimsToday {
            restoredAccountIncludesDayPT = response.dayPt ?? defaultDayPT
        } else {
            restoredAccountIncludesDayPT = nil
        }
    }

    private func refreshAccountSummaryOnly(dayPT: String) async {
        // Re-fetch once if accountUserID changes mid-flight; exits as soon as owner matches or signs out.
        while let owner = accountUserID {
            let response = try? await accountAPI.fetchAccountDaily15290(dayPT: dayPT)
            guard !Task.isCancelled else { return }
            guard accountUserID == owner else { continue }
            guard let response else { return }
            applyAccountStats(from: response, defaultDayPT: dayPT)
            return
        }
    }

    private func restoreAccountResult(
        for pack: DailyGamePack12619,
        expectedPackVersion: String?
    ) async -> Bool {
        let capturedLoadID = loadID
        while let owner = accountUserID {
            let response = try? await accountAPI.fetchAccountDaily15290(dayPT: pack.id)
            guard loadID == capturedLoadID,
                  edition?.pack.id == pack.id,
                  edition?.packVersion == expectedPackVersion,
                  !Task.isCancelled,
                  !isPracticeReplay else { return false }
            guard accountUserID == owner else { continue }
            guard let response else {
                return false
            }
            let restoredCompletion = response.dailyGame?.completion(
                for: pack,
                expectedPackVersion: expectedPackVersion
            )
            let serverClaimsToday = response.dailyPlayed == true || response.dailyGame != nil
            let unusableTodayGame = serverClaimsToday && restoredCompletion == nil
            applyAccountStats(from: response, defaultDayPT: pack.id, excludeUnusableToday: unusableTodayGame)
            guard let result = response.dailyGame,
                  let saved = restoredCompletion else {
                return false
            }
            if result.clientGameId == DailyGameAccountSyncBuilder15290.stableClientGameId(dayPT: pack.id),
               let local = tracker.loadLocalCompletion(for: pack.id),
               local.answers == saved.answers,
               local.packVersion == saved.packVersion {
                return false
            }
            restoredAccountGame = result
            restore(saved, pack: pack)
            return true
        }
        return false
    }

    func load(restoreSavedCompletion: Bool = true, expectedDayPT: String? = nil) async {
        let targetDayPT = expectedDayPT ?? DailyGameBadge625A.pacificDayString()
        guard loadingDayPT != targetDayPT else { return }
        let request = UUID()
        loadID = request
        loadingDayPT = targetDayPT
        defer { if loadID == request { loadingDayPT = nil } }
        lastAttemptedDayPT = targetDayPT
        isPlayedToday = tracker.isPlayedToday(dayPT: targetDayPT)
            || tracker.loadLocalCompletion(for: targetDayPT) != nil
        stopClock()
        newerDailyAvailable = false
        phase = .loading
        isPracticeReplay = false
        restoredAccountGame = nil
        activeFriendCardTargetIndex15273 = nil
        activeFriendCardLink15273 = nil
        do {
            let loaded = try await loader()
            guard loadID == request else { return }
            if let expectedDayPT, (loaded.day ?? loaded.pack.id) != expectedDayPT {
                edition = nil
                phase = .failed(DailyGameCopy12619.loadErrorFallback)
                return
            }
            edition = loaded
            playedPackVersion = loaded.packVersion
            let dayPT = loaded.pack.id
            lastAttemptedDayPT = loaded.day ?? dayPT
            if restoreSavedCompletion,
               await restoreAccountResult(for: loaded.pack, expectedPackVersion: loaded.packVersion) {
                return
            }
            guard loadID == request,
                  edition?.pack.id == loaded.pack.id,
                  edition?.packVersion == loaded.packVersion else {
                return
            }
            if restoreSavedCompletion,
               let saved = tracker.loadLocalCompletion(for: dayPT),
               saved.answers.count == loaded.pack.cards.count,
               saved.packVersion == loaded.packVersion {
                restore(saved, pack: loaded.pack)
                return
            }
            let mismatchedLocalCompletion = restoreSavedCompletion
                && (tracker.loadLocalCompletion(for: dayPT).map { $0.packVersion != loaded.packVersion } ?? false)
            isPlayedToday = mismatchedLocalCompletion ? false : tracker.isPlayedToday(dayPT: dayPT)
            betCheckCompletedOnDevice = tracker.hasAnsweredBetCheck
            betCheckChoice = nil
            betCheckBannerChoice = nil
            likedCardIds = []
            backTomorrowChoice = nil
            backTomorrowSyncState = .idle
            hasSentChallengeToday = tracker.hasSentChallengeInvite(for: dayPT)
            liveReturnForecastPercent = nil
            postResultAsk = .challenge
            answers = []
            stepTimes = Array(repeating: 0, count: max(1, loaded.pack.steps.count))
            timedOutIndices = []
            currentIndex = 0
            if restoreSavedCompletion, let partial = tracker.loadInProgress(for: loaded.pack, expectedPackVersion: loaded.packVersion) {
                answers = partial.answers
                timedOutIndices = Set(partial.timedOutIndices)
                stepTimes = Self.normalizedStepTimes(
                    partial.stepTimes,
                    stepCount: stepTimes.count,
                    maxPerStep: perStepCount * DailyGameScoring12619.maxReportedSecondsPerCard
                )
                if answers.count.isMultiple(of: perStepCount) {
                    currentIndex = answers.count - 1
                    phase = .stepComplete(currentStepIndex)
                } else {
                    currentIndex = answers.count
                    prepareCurrentCard()
                }
            } else if !betCheckCompletedOnDevice {
                phase = .betCheckGate
            } else {
                prepareCurrentCard()
            }
        } catch let error as APIError {
            guard loadID == request else { return }
            if case .httpError(503, let body) = error, let body,
               let response = try? JSONDecoder().decode(DailyGameUnavailable12619.self, from: Data(body.utf8)),
               response.reason == "unscheduled" {
                phase = .failed(DailyGameCopy12619.unscheduledDetailFallback)
            } else {
                phase = .failed(error.errorDescription ?? DailyGameCopy12619.loadErrorFallback)
            }
        } catch {
            guard loadID == request else { return }
            phase = .failed(DailyGameCopy12619.loadErrorFallback)
        }
    }

    private func restore(_ saved: DailyGameReturnPing12619.CompletionSnapshot, pack: DailyGamePack12619) {
        let dayPT = pack.id
        stopClock()
        playedPackVersion = saved.packVersion
        activeFriendCardTargetIndex15273 = nil
        activeFriendCardLink15273 = nil
        answers = saved.answers
        cardElapsedSeconds = 0
        let count = max(1, pack.steps.count)
        stepTimes = Self.normalizedStepTimes(
            saved.stepTimes,
            stepCount: count,
            maxPerStep: max(1, pack.perRound) * DailyGameScoring12619.maxReportedSecondsPerCard
        )
        timedOutIndices = Set(saved.timedOutIndices)
        currentIndex = max(0, pack.cards.count - 1)
        isPlayedToday = DailyGameScoring12619.hasPlayedToday(completedCardCount: answers.count)
        if let pending = tracker.loadPendingBackTomorrowChoice(for: dayPT) {
            backTomorrowChoice = pending
            backTomorrowSyncState = .failed
        } else {
            backTomorrowChoice = tracker.loadBackTomorrowChoice(for: dayPT)
            backTomorrowSyncState = backTomorrowChoice != nil ? .saved : .idle
        }
        hasSentChallengeToday = tracker.hasSentChallengeInvite(for: dayPT)
        betCheckBannerChoice = nil
        likedCardIds = []
        liveReturnForecastPercent = nil
        postResultAsk = .challenge
        phase = .finished
    }

    /// Clears only the current day's stale local completion/in-progress snapshot and reloads
    /// today's latest edition without restoring old answers (used after `409 daily_pack_changed`).
    func startFreshAfterPackChange() async {
        let staleDay = edition?.day ?? edition?.pack.id ?? lastAttemptedDayPT ?? DailyGameBadge625A.pacificDayString()
        tracker.clearLocalCompletion(for: staleDay)
        if let packDay = edition?.pack.id, packDay != staleDay {
            tracker.clearLocalCompletion(for: packDay)
        }
        playedPackVersion = nil
        await load(restoreSavedCompletion: false)
    }

    /// Loads an edition directly (used in deterministic SwiftUI snapshot & unit tests).
    func seedForTesting(
        _ loaded: DailyGameEdition12619,
        startAtIndex: Int = 0,
        answers prefilled: [Int?] = [],
        phase overridePhase: Phase? = nil,
        secondsRemaining overrideSeconds: Int? = nil,
        cardElapsedSeconds overrideElapsed: Int? = nil,
        betCheckChoice overrideBetCheckChoice: DailyGameBetCheckChoice12619? = nil,
        betCheckBannerChoice overrideBetCheckBannerChoice: DailyGameBetCheckChoice12619? = nil,
        betCheckCompletedOnDevice overrideBetCheckCompleted: Bool? = nil,
        backTomorrowChoice overrideBackTomorrowChoice: DailyGameBackTomorrowChoice12619? = nil,
        backTomorrowSyncState overrideBackTomorrowSyncState: BackTomorrowSyncState15268? = nil,
        hasSentChallengeToday overrideHasSentChallengeToday: Bool? = nil,
        postResultAsk overridePostResultAsk: DailyGamePostResultAsk12619 = .challenge,
        isPracticeReplay overrideIsPracticeReplay: Bool = false
    ) {
        stopClock()
        edition = loaded
        playedPackVersion = loaded.packVersion
        answers = prefilled
        stepTimes = Array(repeating: 0, count: max(1, loaded.pack.steps.count))
        currentIndex = min(max(0, startAtIndex), max(0, loaded.pack.cards.count - 1))
        isPlayedToday = DailyGameScoring12619.hasPlayedToday(completedCardCount: answers.count)
        betCheckChoice = overrideBetCheckChoice
        betCheckBannerChoice = overrideBetCheckBannerChoice
        likedCardIds = []
        betCheckCompletedOnDevice = overrideBetCheckCompleted ?? tracker.hasAnsweredBetCheck
        backTomorrowChoice = overrideBackTomorrowChoice
        backTomorrowSyncState = overrideBackTomorrowSyncState ?? (overrideBackTomorrowChoice != nil ? .saved : .idle)
        hasSentChallengeToday = overrideHasSentChallengeToday ?? tracker.hasSentChallengeInvite(for: loaded.day ?? loaded.pack.id)
        postResultAsk = overridePostResultAsk
        isPracticeReplay = overrideIsPracticeReplay
        activeFriendCardTargetIndex15273 = nil
        activeFriendCardLink15273 = nil
        handledFriendCardLinks15273 = []
        let seededElapsed = overrideElapsed
            ?? overrideSeconds.map { max(0, DailyGameScoring12619.cardTimeLimitSeconds - $0) }
            ?? 0
        if let overridePhase {
            phase = overridePhase
            cardElapsedSeconds = seededElapsed
            if let card = currentCard, case .playingCard = overridePhase {
                draftGuess = defaultDraft(for: card)
            }
        } else {
            prepareCurrentCard()
            cardElapsedSeconds = seededElapsed
        }
    }

    func selectTapOption(_ index: Int) {
        guard phase == .playingCard else { return }
        draftGuess = index
    }

    func updateSliderGuess(_ value: Int) {
        guard phase == .playingCard, let card = currentCard else { return }
        let clamped = min(max(0, value), DailyGameScoring12619.maxGuess(card))
        draftGuess = clamped
    }

    func lockInCurrentAnswer() {
        guard phase == .playingCard, let card = currentCard, let pack else { return }
        let chosen = DailyGameScoring12619.isValidGuess(card, guess: draftGuess) ? draftGuess : nil
        guard chosen != nil else { return }
        commitAnswer(chosen, timedOut: false, card: card, pack: pack)
    }

    /// Advances the active per-card elapsed clock by `seconds` (public for deterministic tests).
    /// Under Decision `703: A`, elapsed seconds are recorded without any countdown cap or auto-expiry.
    func advanceClock(by seconds: Int = 1) {
        guard phase == .playingCard, seconds > 0 else { return }
        cardElapsedSeconds += seconds
    }

    var isOnStandaloneFriendCard15273: Bool {
        guard let target = activeFriendCardTargetIndex15273 else { return false }
        return currentIndex == target
    }

    var isOnLaterStandaloneFriendCard15273: Bool {
        guard let target = activeFriendCardTargetIndex15273, target > 0 else { return false }
        return currentIndex == target
    }

    private var isOnStandaloneReveal15273: Bool {
        guard case .revealedCard(let reveal) = phase,
              let activeTarget = activeFriendCardTargetIndex15273,
              activeTarget > 0,
              answers.isEmpty,
              !isPracticeReplay,
              restoredAccountGame == nil else {
            return false
        }
        return reveal.cardIndex == activeTarget
    }

    /// Resets either an unanswered standalone friend card or an answered standalone reveal
    /// (with no real saved answers yet) back to normal card-1 entry (including bet-check if due).
    @discardableResult
    func resetStandaloneFriendCardToStart15273() -> Bool {
        guard let pack,
              answers.isEmpty,
              !isPracticeReplay,
              restoredAccountGame == nil else {
            return false
        }
        let isOnUnanswered: Bool = {
            guard phase == .playingCard, let activeTarget = activeFriendCardTargetIndex15273 else {
                return false
            }
            return currentIndex == activeTarget
        }()
        guard isOnUnanswered || isOnStandaloneReveal15273 else {
            return false
        }
        if case .revealedCard = phase, let activeLink = activeFriendCardLink15273 {
            handledFriendCardLinks15273.insert(activeLink)
        }
        activeFriendCardTargetIndex15273 = nil
        activeFriendCardLink15273 = nil
        currentIndex = 0
        betCheckChoice = nil
        betCheckBannerChoice = nil
        betCheckCompletedOnDevice = tracker.hasAnsweredBetCheck
        if !betCheckCompletedOnDevice {
            phase = .betCheckGate
        } else {
            prepareCurrentCard()
        }
        return true
    }

    /// Ruling 914: route a fresh recipient opening a valid single-card friend link straight to
    /// that target card without the intro banner or betting prompt, while preserving ordinary links
    /// and any saved or in-progress play.
    ///
    /// Also allows an **unanswered** standalone friend-card session (no real saved answers yet) to
    /// retarget cleanly to a new incoming valid friend-card link — or return to normal card-1 start
    /// when an ordinary Daily link (`nil`) arrives — and allows an **answered standalone reveal**
    /// to open a different valid incoming friend link directly without wiping its comparison when
    /// the original link is consumed (`nil`).
    @discardableResult
    func routeToFriendCardIfEligible15273(_ link: DailyFriendCardLink15273?) -> Bool {
        guard let pack,
              answers.isEmpty,
              !isPracticeReplay,
              restoredAccountGame == nil else {
            return false
        }

        let isAtFreshStart: Bool = {
            switch phase {
            case .betCheckGate:
                return true
            case .playingCard where currentIndex == 0:
                return true
            default:
                return false
            }
        }()
        let isOnUnansweredStandalone: Bool = {
            guard phase == .playingCard, let activeTarget = activeFriendCardTargetIndex15273 else {
                return false
            }
            return currentIndex == activeTarget
        }()
        let isOnAnsweredStandalone = isOnStandaloneReveal15273

        // Ordinary link (`nil`) arriving while an unanswered standalone friend card is active
        // returns the fresh recipient to normal Daily start. Never reset an answered reveal on `nil`,
        // because consuming the original link on reveal sets pending link to `nil`.
        guard let link else {
            guard isOnUnansweredStandalone else { return false }
            return resetStandaloneFriendCardToStart15273()
        }

        // Ignore redundant re-delivery of the already-active link without disturbing it.
        if activeFriendCardLink15273 == link {
            return false
        }

        // Any other incoming link that fails eligibility checks (wrong day, already handled,
        // out-of-range card index, unsupported card kind, or invalid ask) resets an abandoned
        // unanswered standalone session or answered standalone reveal cleanly to normal Daily start
        // (including bet-check if due).
        guard !handledFriendCardLinks15273.contains(link),
              isAtFreshStart || isOnUnansweredStandalone || isOnAnsweredStandalone,
              link.day == (edition?.day ?? pack.id),
              pack.cards.indices.contains(link.cardIndex) else {
            return resetStandaloneFriendCardToStart15273()
        }
        let targetCard = pack.cards[link.cardIndex]
        guard DailyGameCallHighlights.isSingleCardShareSupported(card: targetCard, cardIndex: link.cardIndex),
              DailyGameScoring12619.isValidGuess(targetCard, guess: link.ask) else {
            return resetStandaloneFriendCardToStart15273()
        }
        activeFriendCardLink15273 = link
        activeFriendCardTargetIndex15273 = link.cardIndex
        betCheckChoice = nil
        betCheckBannerChoice = nil
        currentIndex = link.cardIndex
        prepareCurrentCard()
        return true
    }

    func advanceAfterReveal() {
        guard case .revealedCard = phase, let pack else { return }
        betCheckChoice = nil
        betCheckCompletedOnDevice = tracker.hasAnsweredBetCheck
        let justFinishedIndex = currentIndex
        if let target = activeFriendCardTargetIndex15273 {
            if let activeLink = activeFriendCardLink15273 {
                handledFriendCardLinks15273.insert(activeLink)
            }
            activeFriendCardLink15273 = nil
            activeFriendCardTargetIndex15273 = nil
            if target > 0 {
                currentIndex = 0
                answers = []
                timedOutIndices = []
                stepTimes = Array(repeating: 0, count: max(1, pack.steps.count))
                cardElapsedSeconds = 0
                cardTailTenths = 0
                stepRemainderTenths = 0
                if !betCheckCompletedOnDevice {
                    phase = .betCheckGate
                } else {
                    prepareCurrentCard()
                }
                return
            }
        }
        let isLastCardOverall = justFinishedIndex + 1 >= pack.cards.count
        if isLastCardOverall {
            backTomorrowChoice = nil
            backTomorrowSyncState = .idle
            postResultAsk = .challenge
            phase = .finished
            return
        }
        let stepEndBoundary = (justFinishedIndex + 1) % perStepCount == 0
        if stepEndBoundary {
            phase = .stepComplete(justFinishedIndex / perStepCount)
        } else {
            currentIndex = justFinishedIndex + 1
            prepareCurrentCard()
        }
    }

    func advanceToNextStep() {
        guard case .stepComplete(let completedStep) = phase, let pack else { return }
        let nextIndex = (completedStep + 1) * perStepCount
        if nextIndex >= pack.cards.count {
            backTomorrowChoice = nil
            backTomorrowSyncState = .idle
            postResultAsk = .challenge
            phase = .finished
        } else {
            currentIndex = nextIndex
            prepareCurrentCard()
        }
    }

    /// `653: C` (replacing reveal-time `632`): show the bet-check gate once per device
    /// before Card 1 on non-replay runs.
    var showsBetCheckBeforeCard1: Bool {
        phase == .betCheckGate
    }

    /// Bet check moved before Card 1 (`653: C`); reveal cards advance directly.
    var showsBetCheckOnCurrentReveal: Bool {
        false
    }

    var canAdvanceCurrentReveal: Bool {
        guard case .revealedCard = phase else { return false }
        return true
    }

    func selectBetCheck(_ choice: DailyGameBetCheckChoice12619) {
        guard phase == .betCheckGate else { return }
        betCheckChoice = nil
        betCheckBannerChoice = choice
        betCheckCompletedOnDevice = true
        tracker.recordBetCheckAnswered()
        prepareCurrentCard()
    }

    func beginCard1AfterBetCheck() {
        guard phase == .betCheckGate else { return }
        betCheckChoice = nil
        prepareCurrentCard()
    }

    private var currentBackTomorrowDayPT: String {
        edition?.day ?? edition?.pack.id ?? lastAttemptedDayPT ?? initialTodayDayPT
    }

    var isFirstForecastDayOnDevice: Bool {
        guard let first = tracker.firstPlayedDayPT() else { return true }
        return first >= currentBackTomorrowDayPT
    }

    func selectBackTomorrow(_ choice: DailyGameBackTomorrowChoice12619, isSignedIn: Bool = false) {
        guard phase == .finished, isFirstForecastDayOnDevice else { return }
        backTomorrowChoice = choice
        let dayPT = currentBackTomorrowDayPT
        tracker.saveBackTomorrowChoice(choice, for: dayPT)
        backTomorrowTask?.cancel()
        guard isSignedIn else {
            tracker.clearPendingBackTomorrowChoice(for: dayPT)
            backTomorrowSyncState = .saved
            anonymousBackTomorrowRecorder(choice)
            return
        }
        sendSignedInBackTomorrow(choice, for: dayPT)
    }

    func retryPendingBackTomorrow(isSignedIn: Bool) {
        guard phase == .finished, isSignedIn else { return }
        let dayPT = currentBackTomorrowDayPT
        guard let choice = tracker.loadPendingBackTomorrowChoice(for: dayPT) ?? backTomorrowChoice else { return }
        backTomorrowChoice = choice
        backTomorrowTask?.cancel()
        sendSignedInBackTomorrow(choice, for: dayPT)
    }

    func flushPendingBackTomorrowIfNeeded(isSignedIn: Bool) {
        guard phase == .finished, isSignedIn, backTomorrowSyncState != .saving else { return }
        let dayPT = currentBackTomorrowDayPT
        guard let pending = tracker.loadPendingBackTomorrowChoice(for: dayPT) else { return }
        backTomorrowChoice = pending
        backTomorrowTask?.cancel()
        sendSignedInBackTomorrow(pending, for: dayPT)
    }

    private func sendSignedInBackTomorrow(
        _ choice: DailyGameBackTomorrowChoice12619,
        for dayPT: String
    ) {
        tracker.savePendingBackTomorrowChoice(choice, for: dayPT)
        backTomorrowSyncState = .saving
        let sender = signedInBackTomorrowSender
        let fallbackRecorder = anonymousBackTomorrowRecorder
        let usesLegacyFallback = usesLegacyGuestFallbackOnNil
        backTomorrowTask = Task { @MainActor [weak self] in
            guard let self else { return }
            do {
                let result = try await sender(dayPT, choice)
                guard !Task.isCancelled, self.backTomorrowChoice == choice else { return }
                if result.recorded || result.isNotApplicable {
                    self.tracker.clearPendingBackTomorrowChoice(for: dayPT)
                    self.backTomorrowSyncState = .saved
                    if result.recorded, let updatedPct = result.predictedPct, (0...100).contains(updatedPct) {
                        self.liveReturnForecastPercent = updatedPct
                    }
                } else if usesLegacyFallback {
                    self.tracker.clearPendingBackTomorrowChoice(for: dayPT)
                    self.backTomorrowSyncState = .saved
                    fallbackRecorder(choice)
                } else {
                    // Server DB write failure or missing `recorded`: keep pending on device and do NOT fall back to guest.
                    self.backTomorrowSyncState = .failed
                }
            } catch {
                guard !Task.isCancelled, self.backTomorrowChoice == choice else { return }
                self.backTomorrowSyncState = .failed
            }
        }
    }

    /// `633` post-result single-ask progression:
    /// Challenge -> Follow bridge (when targets exist) -> Tomorrow reminder -> Account (when signed out) -> Done.
    func advancePostResultAsk(isSignedIn: Bool) {
        guard phase == .finished else { return }
        switch postResultAsk {
        case .challenge:
            postResultAsk = followBridgeTargets.isEmpty ? .reminder : .follows
        case .follows:
            postResultAsk = .reminder
        case .reminder:
            postResultAsk = isSignedIn ? .done : .account
        case .account, .done:
            postResultAsk = .done
        }
    }

    func recordChallengeInviteSent() {
        hasSentChallengeToday = true
        let dayPT = edition?.day ?? edition?.pack.id ?? lastAttemptedDayPT ?? DailyGameBadge625A.pacificDayString()
        tracker.saveChallengeInviteSent(for: dayPT)
        funnel.recordInviteSent()
    }

    func recordReminderOutcome(accepted: Bool) {
        funnel.recordReminderChoice(accepted)
    }

    func recordAccountOutcome(accepted: Bool) {
        funnel.recordAccountChoice(accepted)
    }

    func restartLocallyForPractice() {
        guard let pack else { return }
        stopClock()
        isPracticeReplay = true
        activeFriendCardTargetIndex15273 = nil
        activeFriendCardLink15273 = nil
        isPlayedToday = restoredAccountGame != nil || tracker.isPlayedToday(dayPT: pack.id)
        betCheckCompletedOnDevice = tracker.hasAnsweredBetCheck
        betCheckChoice = nil
        betCheckBannerChoice = nil
        likedCardIds = []
        backTomorrowChoice = nil
        backTomorrowSyncState = .idle
        hasSentChallengeToday = tracker.hasSentChallengeInvite(for: edition?.day ?? pack.id)
        postResultAsk = .challenge
        answers = []
        stepTimes = Array(repeating: 0, count: max(1, pack.steps.count))
        timedOutIndices = []
        cardElapsedSeconds = 0
        cardTailTenths = 0
        stepRemainderTenths = 0
        currentIndex = 0
        prepareCurrentCard()
    }

    // MARK: - Private helpers

    private func commitAnswer(
        _ guess: Int?,
        timedOut: Bool,
        card: DailyGameCard12619,
        pack: DailyGamePack12619
    ) {
        stopClock()
        if let target = activeFriendCardTargetIndex15273, target > 0, currentIndex == target {
            // Standalone friend question (cards 2...15): do not pad `answers` with leading nils,
            // do not mark the 5-card Easy milestone played, and do not persist a skipped in-progress run.
            if let activeLink = activeFriendCardLink15273 {
                handledFriendCardLinks15273.insert(activeLink)
            }
            if !isPracticeReplay && tracker.loadLocalCompletion(for: pack.id) == nil {
                funnel.recordFirstCardAnswered()
            }
            let pts = DailyGameScoring12619.pointsFor(card, guess: guess)
            let coinPick: Int? = {
                guard DailyGameScoring12619.isTap(card),
                      let coinTaps = pack.coinTaps,
                      coinTaps.indices.contains(currentIndex) else {
                    return nil
                }
                return coinTaps[currentIndex]
            }()
            phase = .revealedCard(
                CardReveal(
                    cardIndex: currentIndex,
                    guess: guess,
                    points: pts,
                    timedOut: timedOut,
                    coinTapIndex: coinPick
                )
            )
            return
        }
        if currentIndex == 0 {
            betCheckBannerChoice = nil
        }
        while answers.count <= currentIndex {
            answers.append(nil)
        }
        answers[currentIndex] = guess
        if timedOut {
            timedOutIndices.insert(currentIndex)
        }
        let stepCount = max(1, pack.steps.count)
        if stepTimes.count != stepCount {
            stepTimes = Array(repeating: 0, count: stepCount)
        }
        let stepIdx = min(stepCount - 1, currentIndex / perStepCount)
        // Preserve each card's final partial second and round each step cleanly, matching web.
        let carry = currentIndex.isMultiple(of: perStepCount) ? 0 : stepRemainderTenths
        let tenths = max(0, cardElapsedSeconds) * 10 + cardTailTenths + carry
        let unclampedElapsed = (tenths + 5) / 10
        let elapsed = min(DailyGameScoring12619.maxReportedSecondsPerCard, unclampedElapsed)
        stepRemainderTenths = elapsed == unclampedElapsed ? (tenths - elapsed * 10) : 0
        stepTimes[stepIdx] += elapsed

        let completedCount = answers.count
        let wasPlayedTodayBeforeCommit = isPlayedToday
        let isFirstDayPlaythrough = !isPracticeReplay && tracker.loadLocalCompletion(for: pack.id) == nil

        if completedCount == 1 && isFirstDayPlaythrough {
            funnel.recordFirstCardAnswered()
        }
        if DailyGameScoring12619.hasPlayedToday(completedCardCount: completedCount) {
            isPlayedToday = true
            _ = tracker.recordPlayedToday(dayPT: pack.id)
            if isFirstDayPlaythrough && !wasPlayedTodayBeforeCommit {
                funnel.recordEasyFinished()
            }
        }
        if !isPracticeReplay {
            let snapshot = DailyGameReturnPing12619.CompletionSnapshot(
                dayPT: pack.id,
                answers: answers,
                timedOutIndices: Array(timedOutIndices).sorted(),
                stepTimes: submissionStepTimes,
                packVersion: playedPackVersion ?? edition?.packVersion,
                accountUserID: accountUserID
            )
            if completedCount == pack.cards.count {
                tracker.saveLocalCompletion(snapshot)
            } else {
                tracker.saveInProgress(snapshot, cardIDs: pack.cards.map(\.id))
            }
        }
        if completedCount == pack.cards.count && isFirstDayPlaythrough {
            funnel.recordAllFifteenFinished()
        }

        let pts = DailyGameScoring12619.pointsFor(card, guess: guess)
        let coinPick: Int? = {
            guard DailyGameScoring12619.isTap(card),
                  let coinTaps = pack.coinTaps,
                  coinTaps.indices.contains(currentIndex) else {
                return nil
            }
            return coinTaps[currentIndex]
        }()

        phase = .revealedCard(
            CardReveal(
                cardIndex: currentIndex,
                guess: guess,
                points: pts,
                timedOut: timedOut,
                coinTapIndex: coinPick
            )
        )
    }

    private func prepareCurrentCard() {
        guard let card = currentCard else { return }
        cardElapsedSeconds = 0
        cardTailTenths = 0
        draftGuess = defaultDraft(for: card)
        phase = .playingCard
        startClockLoopIfNeeded()
    }

    private func defaultDraft(for card: DailyGameCard12619) -> Int? {
        switch card.kind {
        case .chance:
            return 50
        case .count:
            return max(0, (card.maxCount ?? 0) / 2)
        case .duo:
            return 50 * DailyGameScoring12619.duoBase + 50
        case .side, .versus, .four, .leader:
            return nil
        }
    }

    func setGameVisible(_ visible: Bool) {
        guard isGameVisible != visible else { return }
        isGameVisible = visible
        if visible && phase == .playingCard {
            startClockLoopIfNeeded()
        } else {
            stopClock()
        }
    }

    private func startClockLoopIfNeeded() {
        stopClock()
        guard runClockLoop, isGameVisible else { return }
        clockTask = Task { [weak self] in
            while !Task.isCancelled {
                try? await Task.sleep(for: .seconds(1))
                guard !Task.isCancelled else { break }
                guard let self, self.phase == .playingCard else { break }
                self.lastCardTick = .now
                self.advanceClock(by: 1)
            }
        }
        lastCardTick = .now
    }

    private func stopClock() {
        if let lastCardTick {
            let elapsed = lastCardTick.duration(to: .now).components
            // Capture at most the final sub-second interval so backgrounding never inflates step time.
            let seconds = Double(elapsed.seconds) + Double(elapsed.attoseconds) / 1e18
            cardTailTenths += Int((min(1, max(0, seconds)) * 10).rounded())
            self.lastCardTick = nil
        }
        clockTask?.cancel()
        clockTask = nil
    }
}
