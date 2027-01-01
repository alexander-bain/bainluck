import SwiftUI
import UserNotifications
#if canImport(UIKit)
import UIKit
#elseif canImport(AppKit)
import AppKit
#endif

enum PlayDoorRoute14973: Hashable {
    case daily
    case rodeo
    case showdown
    case showdownLink(roundCode: String)
}

/// Prefetches and caches up to three validated landing examples (`695: A`, #15061)
/// ahead of `PlayDoorView14973`'s first frame so an appearance never shifts after drawing.
@MainActor
final class PlayDoorExamplesStore14966 {
    static let shared = PlayDoorExamplesStore14966()

    private var cachedExamples: [GuessFirstScreenExample14966] = []
    private var fetchedAt: Date?
    var examples: [GuessFirstScreenExample14966] {
        let now = nowProvider()
        guard let fetchedAt, now.timeIntervalSince(fetchedAt) < 600,
              DailyGameBadge625A.pacificDayString(for: fetchedAt) == DailyGameBadge625A.pacificDayString(for: now)
        else { return [] }
        return cachedExamples
    }
    private var inFlightTask: Task<[GuessFirstScreenExample14966], Never>?
    private let defaultLoader: @Sendable () async throws -> [GuessFirstScreenExample14966]
    private let nowProvider: @Sendable () -> Date

    init(
        loader: (@Sendable () async throws -> [GuessFirstScreenExample14966])? = nil,
        nowProvider: @escaping @Sendable () -> Date = { Date() }
    ) {
        self.defaultLoader = loader ?? { try await APIClient.shared.fetchGuessFirstScreenExamples() }
        self.nowProvider = nowProvider
    }

    func seedForTesting(_ items: [GuessFirstScreenExample14966]) {
        cachedExamples = GuessFirstScreenExample14966.validatedThree(items)
        fetchedAt = nowProvider()
    }

    func prefetch(loader: (@Sendable () async throws -> [GuessFirstScreenExample14966])? = nil) async {
        if let inFlightTask {
            _ = await inFlightTask.value
            return
        }
        let requestedAt = nowProvider()
        let chosenLoader = loader ?? defaultLoader
        let task = Task { @MainActor in
            let fetched = (try? await chosenLoader()) ?? []
            return GuessFirstScreenExample14966.validatedThree(fetched)
        }
        inFlightTask = task
        let validated = await task.value
        inFlightTask = nil
        if !validated.isEmpty {
            cachedExamples = validated
            fetchedAt = requestedAt
        }
    }
}

/// Decision `819` (#15868 item 10, replacing `674: A`): everyone sees all three doors on Play.
/// Today's Daily stays the promoted primary button, with compact Rodeo and Showdown emoji doors right below it.
struct PlayDoorView14973<DailyContent: View, RodeoContent: View, ShowdownContent: View>: View {
    let isPlayedToday: Bool
    let hasFinishedAnyGame: Bool
    let isSignedIn: Bool
    let returningSummary: PlayDoorWelcomeBackSummary15310?
    let myStats: DailyGameMyStats15594?
    let myStatsLoadFailed: Bool
    let onRetryMyStats: (() async -> Void)?
    let isSigningIn: Bool
    let authErrorMessage: String?
    let onClearAuthError: () -> Void
    let onAppleSignIn: () -> Void
    let onGoogleSignIn: () -> Void
    let notificationAuthorizationStatus: UNAuthorizationStatus
    let onRemindMeTomorrow: (() async -> Void)?
    let preloadedExamples: [GuessFirstScreenExample14966]?
    private let examplesStore: PlayDoorExamplesStore14966
    let sharePlayEnabled: Bool
    let isEligibleForSharePlayOverride: Bool?
    private let showdownLinkService: any ShowdownLinkRoundServiceProtocol15350
    private let showdownLinkShareObserver: ((String) -> Void)?
    private let onOpenDailyFromDoor: (() -> Void)?
    @ViewBuilder let dailyDestination: () -> DailyContent
    @ViewBuilder let rodeoDestination: () -> RodeoContent
    @ViewBuilder let showdownDestination: () -> ShowdownContent

    @ObservedObject private var sharePlayCoordinator: ShowdownSharePlayCoordinator15250
    @Environment(\.colorScheme) private var colorScheme
    @Environment(\.dynamicTypeSize) private var dynamicTypeSize
    @State private var showQuietSignInSheet = false
    @State private var isReminderBusy15236 = false
    @State private var isStatsRetryBusy15594 = false
    @State private var showSharePlayShowdown = false
    /// Locked once before the appearance's first frame so a late fetch never shifts this screen.
    @State private var examplesDay = DailyGameBadge625A.pacificDayString()
    @State private var lockedExamplesForAppearance: [GuessFirstScreenExample14966]
    /// Locked once per appearance so late-arriving account history never swaps the hero
    /// header above `todayCard` while a reader is on Play (#14341).
    @State private var lockedHasFinishedAnyGameForAppearance: Bool
    @State private var lockedWelcomeSummaryForAppearance: PlayDoorWelcomeBackSummary15310?
    @State private var inlinePlayButtonMaxY: CGFloat? = nil
    @State private var viewportHeight: CGFloat? = nil

    init(
        isPlayedToday: Bool,
        hasFinishedAnyGame: Bool = false,
        isSignedIn: Bool,
        returningSummary: PlayDoorWelcomeBackSummary15310? = nil,
        myStats: DailyGameMyStats15594? = nil,
        myStatsLoadFailed: Bool = false,
        onRetryMyStats: (() async -> Void)? = nil,
        isSigningIn: Bool = false,
        authErrorMessage: String? = nil,
        onClearAuthError: @escaping () -> Void = {},
        onAppleSignIn: @escaping () -> Void = {},
        onGoogleSignIn: @escaping () -> Void = {},
        notificationAuthorizationStatus: UNAuthorizationStatus = .authorized,
        onRemindMeTomorrow: (() async -> Void)? = nil,
        preloadedExamples: [GuessFirstScreenExample14966]? = nil,
        examplesStore: PlayDoorExamplesStore14966 = .shared,
        sharePlayEnabled: Bool = ShowdownSharePlayFeature15250.isEnabled,
        isEligibleForSharePlay: Bool? = nil,
        sharePlayCoordinator: ShowdownSharePlayCoordinator15250 = .shared,
        showdownLinkService: any ShowdownLinkRoundServiceProtocol15350 = APIClient.shared,
        showdownLinkShareObserver: ((String) -> Void)? = nil,
        onOpenDailyFromDoor: (() -> Void)? = nil,
        @ViewBuilder dailyDestination: @escaping () -> DailyContent,
        @ViewBuilder rodeoDestination: @escaping () -> RodeoContent,
        @ViewBuilder showdownDestination: @escaping () -> ShowdownContent
    ) {
        self.isPlayedToday = isPlayedToday
        self.hasFinishedAnyGame = hasFinishedAnyGame
        self.isSignedIn = isSignedIn
        self.returningSummary = returningSummary
        self.myStats = myStats
        self.myStatsLoadFailed = myStatsLoadFailed
        self.onRetryMyStats = onRetryMyStats
        self.isSigningIn = isSigningIn
        self.authErrorMessage = authErrorMessage
        self.onClearAuthError = onClearAuthError
        self.onAppleSignIn = onAppleSignIn
        self.onGoogleSignIn = onGoogleSignIn
        self.notificationAuthorizationStatus = notificationAuthorizationStatus
        self.onRemindMeTomorrow = onRemindMeTomorrow
        self.preloadedExamples = preloadedExamples
        self.examplesStore = examplesStore
        self.sharePlayEnabled = sharePlayEnabled
        self.isEligibleForSharePlayOverride = isEligibleForSharePlay
        self.showdownLinkService = showdownLinkService
        self.showdownLinkShareObserver = showdownLinkShareObserver
        self.onOpenDailyFromDoor = onOpenDailyFromDoor
        _sharePlayCoordinator = ObservedObject(wrappedValue: sharePlayCoordinator)
        let initial = GuessFirstScreenExample14966.validatedThree(preloadedExamples ?? examplesStore.examples)
        self._lockedExamplesForAppearance = State(initialValue: initial)
        self._lockedHasFinishedAnyGameForAppearance = State(initialValue: hasFinishedAnyGame)
        self._lockedWelcomeSummaryForAppearance = State(
            initialValue: (isSignedIn && hasFinishedAnyGame) ? returningSummary : nil
        )
        self.dailyDestination = dailyDestination
        self.rodeoDestination = rodeoDestination
        self.showdownDestination = showdownDestination
    }

    @ScaledMetric(relativeTo: .subheadline) private var introMarkCircleSize: CGFloat = 18
    @ScaledMetric(relativeTo: .title3) private var exampleEmojiColumnWidth: CGFloat = 28
    @ScaledMetric(relativeTo: .title3) private var examplePercentColumnWidth: CGFloat = 58

    private var validatedExamples: [GuessFirstScreenExample14966] {
        guard examplesDay == DailyGameBadge625A.pacificDayString() else { return [] }
        return GuessFirstScreenExample14966.validatedThree(lockedExamplesForAppearance)
    }

    private var isPlayButtonPinned: Bool {
        guard !isPlayedToday else { return false }
        if let maxY = inlinePlayButtonMaxY, let vh = viewportHeight, vh > 0 {
            return maxY > vh - 1
        }
        if let vh = viewportHeight, vh > 0 {
            return (validatedExamples.count == 3 && vh < 650)
                || (dynamicTypeSize.isAccessibilitySize && vh < 1000)
        }
        return false
    }

    var body: some View {
        let isPinned = isPlayButtonPinned
        ScrollView {
            VStack(alignment: .leading, spacing: 16) {
                heroHeader
                todayCard(isButtonPinned: isPinned)

                moreWaysSection

                if sharePlayEnabled && (isEligibleForSharePlayOverride ?? sharePlayCoordinator.isEligibleForGroupSession) {
                    ShowdownSharePlayEntryCard15250(
                        errorMessage: sharePlayCoordinator.lastErrorMessage,
                        includeInviteShareLink: false
                    ) {
                        Task { await sharePlayCoordinator.startSharePlay(from: .playDoor) }
                    }
                    .padding(14)
                    .background(DS.cardBg)
                    .clipShape(RoundedRectangle(cornerRadius: 18, style: .continuous))
                    .overlay(
                        RoundedRectangle(cornerRadius: 18, style: .continuous)
                            .stroke(DS.border, lineWidth: 1.5)
                    )
                }

                if !isPlayedToday && !isSignedIn && lockedHasFinishedAnyGameForAppearance {
                    quietSignInButton
                }

                dailyStatsSection
            }
            .padding(.horizontal, 16)
            .padding(.vertical, 16)
            .frame(maxWidth: 520, alignment: .leading)
            .frame(maxWidth: .infinity)
        }
        .coordinateSpace(name: "playDoorScroll14973")
        .onGeometryChange(for: CGFloat.self) { $0.size.height } action: { newHeight in
            viewportHeight = newHeight
        }
        .overlay(alignment: .bottom) {
            if isPinned {
                pinnedPlayTodayBar
            }
        }
        .background(DS.surface.ignoresSafeArea())
        .navigationTitle(PlayDoorCopy14973.navigationTitle)
        #if os(iOS)
        .navigationBarTitleDisplayMode(.inline)
        #endif
        .navigationDestination(for: PlayDoorRoute14973.self) { route in
            switch route {
            case .daily:
                dailyDestination()
            case .rodeo:
                rodeoDestination()
            case .showdown:
                showdownDestination()
            case .showdownLink(let roundCode):
                ShowdownLinkRoundView15350(
                    roundCode: roundCode,
                    service: showdownLinkService,
                    onShareOpened: showdownLinkShareObserver
                )
                .id(roundCode)
            }
        }
        .navigationDestination(isPresented: $showSharePlayShowdown) {
            showdownDestination()
        }
        .onChange(of: sharePlayCoordinator.hasActiveSession) { _, active in
            if sharePlayEnabled && active {
                showSharePlayShowdown = true
            }
        }
        .onAppear {
            examplesDay = DailyGameBadge625A.pacificDayString()
            lockedExamplesForAppearance = GuessFirstScreenExample14966.validatedThree(preloadedExamples ?? examplesStore.examples)
            syncAppearanceHeaderLock()
            AnalyticsService.trackScreen(name: "play_door", type: "guess_start")
        }
        .onChange(of: isSignedIn) { _, signedIn in
            if signedIn {
                showQuietSignInSheet = false
            }
            syncAppearanceHeaderLock()
        }
        .onChange(of: isPlayedToday) { _, _ in
            syncAppearanceHeaderLock()
        }
        .sheet(isPresented: $showQuietSignInSheet) {
            NavigationStack {
                ScrollView {
                    signInCard
                        .padding(16)
                }
                .background(DS.surface.ignoresSafeArea())
                .toolbar {
                    ToolbarItem(placement: .cancellationAction) {
                        Button(PlayDoorCopy14973.signInSheetCancel) {
                            showQuietSignInSheet = false
                        }
                    }
                }
            }
            .presentationDetents([.medium, .large])
        }
        #if os(iOS)
        .sheet(isPresented: Binding(
            get: { sharePlayEnabled && sharePlayCoordinator.isPresentingSharingSheet(on: .playDoor) },
            set: { sharePlayCoordinator.setPresentingSharingSheet($0, on: .playDoor) }
        )) {
            GroupActivitySharingSheet15250(activity: ShowdownSharePlayActivity15250())
        }
        #endif
    }

    private var quietSignInButton: some View {
        Button {
            showQuietSignInSheet = true
        } label: {
            Text(PlayDoorCopy14973.alreadyHaveAccountSignInLine)
                .font(.subheadline.weight(.medium))
                .foregroundStyle(DS.blueReadable)
                .multilineTextAlignment(.center)
                .fixedSize(horizontal: false, vertical: true)
                .frame(maxWidth: .infinity, minHeight: 44)
        }
        .buttonStyle(.plain)
        .accessibilityIdentifier("playDoor14973.quietSignIn")
    }

    // MARK: - Sections

    private func syncAppearanceHeaderLock() {
        lockedHasFinishedAnyGameForAppearance = hasFinishedAnyGame
        lockedWelcomeSummaryForAppearance = (isSignedIn && hasFinishedAnyGame) ? returningSummary : nil
    }

    private var showsWelcomeBack: Bool {
        isSignedIn && lockedHasFinishedAnyGameForAppearance && lockedWelcomeSummaryForAppearance != nil
    }

    private var heroHeader: some View {
        VStack(spacing: 14) {
            if showsWelcomeBack, let summary = lockedWelcomeSummaryForAppearance {
                welcomeBackHeader(summary)
            } else {
                Text(PlayDoorCopy14973.title)
                    .font(.largeTitle.weight(.black))
                    .foregroundStyle(DS.textPrimary)
                    .multilineTextAlignment(.center)
                    .fixedSize(horizontal: false, vertical: true)

                if !isPlayedToday {
                    VStack(alignment: .leading, spacing: 6) {
                        crossedOutIntroRow(
                            visibleText: PlayDoorCopy14973.notGamblingVisible,
                            accessibilityText: PlayDoorCopy14973.notGamblingAccessibility,
                            identifier: "playDoor14973.notGambling"
                        )
                        crossedOutIntroRow(
                            visibleText: PlayDoorCopy14973.notPredictionMarketVisible,
                            accessibilityText: PlayDoorCopy14973.notPredictionMarketAccessibility,
                            identifier: "playDoor14973.notPredictionMarket"
                        )
                        checkedIntroRow(
                            text: PlayDoorCopy14973.freeDailyGuessingGame,
                            identifier: "playDoor14973.freeDailyGuessingGame"
                        )
                    }
                    .padding(.horizontal, 8)

                    Text(PlayDoorCopy14973.subtitle)
                        .font(.body)
                        .fontWeight(.regular)
                        .foregroundStyle(DS.textPrimary)
                        .multilineTextAlignment(.center)
                        .fixedSize(horizontal: false, vertical: true)
                        .frame(maxWidth: dynamicTypeSize.isAccessibilitySize ? .infinity : 272)
                        .padding(.horizontal, dynamicTypeSize.isAccessibilitySize ? 14 : 0)

                    if validatedExamples.count == 3 {
                        examplesCard(validatedExamples)
                    }
                }

                Text(PlayDoorCopy14973.quizNote)
                    .font(.subheadline.weight(.bold))
                    .foregroundStyle(DS.textPrimary)
                    .multilineTextAlignment(.center)
                    .fixedSize(horizontal: false, vertical: true)
            }
        }
        .frame(maxWidth: .infinity)
        .padding(.top, isPlayedToday ? 2 : 12)
    }

    private func welcomeBackHeader(_ summary: PlayDoorWelcomeBackSummary15310) -> some View {
        VStack(spacing: 12) {
            Text(PlayDoorCopy14973.welcomeBackHeading(givenName: summary.givenName))
                .font(.title.weight(.black))
                .foregroundStyle(DS.textPrimary)
                .multilineTextAlignment(.center)
                .fixedSize(horizontal: false, vertical: true)
                .accessibilityIdentifier("playDoor14973.welcomeBackHeading")

            Text(isPlayedToday ? PlayDoorCopy14973.welcomeBackTodayDone : PlayDoorCopy14973.welcomeBackTodayReady)
                .font(.subheadline)
                .foregroundStyle(DS.textSecondaryReadable)
                .multilineTextAlignment(.center)
                .fixedSize(horizontal: false, vertical: true)

            ViewThatFits(in: .horizontal) {
                HStack(spacing: 10) {
                    welcomeBackStatBox(
                        label: PlayDoorCopy14973.welcomeBackGamesPlayedLabel,
                        value: "\(summary.gamesPlayed)",
                        identifier: "playDoor14973.welcomeBack.gamesPlayed"
                    )
                    if summary.streakDays > 0 {
                        welcomeBackStatBox(
                            label: PlayDoorCopy14973.welcomeBackDaysInARowLabel,
                            value: "\(summary.streakDays)",
                            identifier: "playDoor14973.welcomeBack.streak"
                        )
                    }
                }
                VStack(spacing: 10) {
                    welcomeBackStatBox(
                        label: PlayDoorCopy14973.welcomeBackGamesPlayedLabel,
                        value: "\(summary.gamesPlayed)",
                        identifier: "playDoor14973.welcomeBack.gamesPlayed"
                    )
                    if summary.streakDays > 0 {
                        welcomeBackStatBox(
                            label: PlayDoorCopy14973.welcomeBackDaysInARowLabel,
                            value: "\(summary.streakDays)",
                            identifier: "playDoor14973.welcomeBack.streak"
                        )
                    }
                }
            }
            .accessibilityIdentifier("playDoor14973.welcomeBackStats")
        }
    }

    private func welcomeBackStatBox(
        label: String,
        value: String,
        identifier: String
    ) -> some View {
        VStack(alignment: .leading, spacing: 2) {
            Text(label.uppercased())
                .font(.caption.weight(.heavy))
                .foregroundStyle(DS.textSecondaryReadable)
                .fixedSize(horizontal: false, vertical: true)
            Text(value)
                .font(.title2.weight(.black).monospacedDigit())
                .foregroundStyle(DS.textPrimary)
                .fixedSize(horizontal: false, vertical: true)
        }
        .padding(.horizontal, 14)
        .padding(.vertical, 10)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(DS.cardBg, in: RoundedRectangle(cornerRadius: 16, style: .continuous))
        .overlay(
            RoundedRectangle(cornerRadius: 16, style: .continuous)
                .stroke(DS.border, lineWidth: 1.5)
        )
        .accessibilityElement(children: .combine)
        .accessibilityIdentifier(identifier)
    }

    /// Call 247 (#15230, amended): drawn danger strikethrough thickness (~1/10 of text height, 3 pt at ordinary size).
    nonisolated static func crossedOutLineThickness15230(lineHeight: CGFloat) -> CGFloat {
        max(3.0, lineHeight * 0.1)
    }

    private func crossedOutIntroRow(
        visibleText: String,
        accessibilityText: String,
        identifier: String
    ) -> some View {
        return HStack(alignment: .center, spacing: 10) {
            ZStack {
                Circle()
                    .fill(DS.danger)
                Image(systemName: "xmark")
                    .font(.system(size: introMarkCircleSize * 0.52, weight: .heavy))
                    .foregroundStyle(.white)
            }
            .frame(width: introMarkCircleSize, height: introMarkCircleSize)
            .accessibilityHidden(true)

            Text(visibleText)
                .font(.subheadline)
                .foregroundStyle(DS.textPrimary)
                .fixedSize(horizontal: false, vertical: true)
                .multilineTextAlignment(.leading)
                .overlay(alignment: .topLeading) {
                    GeometryReader { geo in
                        let segments = CrossedOutLineMetrics15230.segments(
                            for: visibleText,
                            availableWidth: geo.size.width,
                            dynamicTypeSize: dynamicTypeSize
                        )
                        ForEach(Array(segments.enumerated()), id: \.offset) { _, seg in
                            Rectangle()
                                .fill(DS.danger)
                                .frame(width: seg.width, height: seg.thickness)
                                .position(
                                    x: seg.x + (seg.width * 0.5),
                                    y: seg.midY
                                )
                        }
                    }
                    .allowsHitTesting(false)
                }
        }
        .accessibilityElement(children: .ignore)
        .accessibilityLabel(accessibilityText)
        .accessibilityIdentifier(identifier)
    }

    private func checkedIntroRow(text: String, identifier: String) -> some View {
        HStack(alignment: .center, spacing: 10) {
            ZStack {
                Circle()
                    .fill(DS.greenReadable)
                Image(systemName: "checkmark")
                    .font(.system(size: introMarkCircleSize * 0.52, weight: .heavy))
                    .foregroundStyle(.white)
            }
            .frame(width: introMarkCircleSize, height: introMarkCircleSize)
            .accessibilityHidden(true)

            Text(text)
                .font(.headline.weight(.bold))
                .foregroundStyle(DS.textPrimary)
                .fixedSize(horizontal: false, vertical: true)
                .multilineTextAlignment(.leading)
        }
        .accessibilityElement(children: .combine)
        .accessibilityIdentifier(identifier)
    }

    private func examplesCard(_ items: [GuessFirstScreenExample14966]) -> some View {
        let showEmoji = GuessFirstScreenExample14966.showsEmojiColumn(for: items)
        return VStack(alignment: .leading, spacing: 12) {
            Text(PlayDoorCopy14973.examplesCardTitle)
                .font(.subheadline.weight(.bold))
                .foregroundStyle(DS.textPrimary)
                .fixedSize(horizontal: false, vertical: true)
                .frame(maxWidth: .infinity, alignment: .leading)

            VStack(alignment: .leading, spacing: 12) {
                ForEach(Array(items.enumerated()), id: \.offset) { idx, item in
                    Group {
                        if dynamicTypeSize.isAccessibilitySize {
                            VStack(alignment: .leading, spacing: 4) {
                                HStack(alignment: .firstTextBaseline, spacing: 8) {
                                    if showEmoji, let emoji = item.emoji {
                                        Text(emoji)
                                            .font(.title2)
                                            .accessibilityHidden(true)
                                    }
                                    Text("\(item.percent)%")
                                        .font(.title3.weight(.heavy))
                                        .monospacedDigit()
                                        .foregroundStyle(DS.textPrimary)
                                }
                                Text("\(PlayDoorCopy14973.exampleChanceBridge) \(item.clause)")
                                    .font(.subheadline)
                                    .foregroundStyle(DS.textPrimary)
                                    .fixedSize(horizontal: false, vertical: true)
                                    .multilineTextAlignment(.leading)
                            }
                        } else {
                            HStack(alignment: .center, spacing: 10) {
                                if showEmoji, let emoji = item.emoji {
                                    Text(emoji)
                                        .font(.title2)
                                        .frame(width: exampleEmojiColumnWidth, alignment: .center)
                                        .accessibilityHidden(true)
                                }

                                Text("\(item.percent)%")
                                    .font(.title3.weight(.heavy))
                                    .monospacedDigit()
                                    .foregroundStyle(DS.textPrimary)
                                    .frame(minWidth: examplePercentColumnWidth, alignment: .leading)
                                    .fixedSize(horizontal: true, vertical: false)

                                Text("\(PlayDoorCopy14973.exampleChanceBridge) \(item.clause)")
                                    .font(.subheadline)
                                    .foregroundStyle(DS.textPrimary)
                                    .fixedSize(horizontal: false, vertical: true)
                                    .multilineTextAlignment(.leading)
                                    .frame(maxWidth: .infinity, alignment: .leading)
                            }
                        }
                    }
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .accessibilityElement(children: .combine)
                    .accessibilityIdentifier("playDoor14973.exampleRow.\(idx)")
                }
            }
        }
        .padding(16)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(DS.cardBg, in: RoundedRectangle(cornerRadius: 18, style: .continuous))
        .overlay(
            RoundedRectangle(cornerRadius: 18, style: .continuous)
                .stroke(DS.border, lineWidth: 1.5)
        )
        .accessibilityIdentifier("playDoor14973.examplesCard")
    }

    private func todayCard(isButtonPinned: Bool) -> some View {
        VStack(alignment: .leading, spacing: 12) {
            Text(isPlayedToday ? PlayDoorCopy14973.todayDonePill : PlayDoorCopy14973.todayPill)
                .font(.caption.weight(.bold))
                .foregroundStyle(isPlayedToday ? DS.greenReadable : DS.blueReadable)
                .padding(.horizontal, 10)
                .padding(.vertical, 5)
                .background(
                    (isPlayedToday ? DS.greenReadable : DS.blueReadable).opacity(0.12),
                    in: Capsule()
                )
                .fixedSize(horizontal: false, vertical: true)

            if isPlayedToday {
                NavigationLink(value: PlayDoorRoute14973.daily) {
                    Text(PlayDoorCopy14973.seeTodayButton)
                        .font(.headline.weight(.bold))
                        .foregroundStyle(DS.textPrimary)
                        .multilineTextAlignment(.center)
                        .fixedSize(horizontal: false, vertical: true)
                        .padding(.horizontal, 14)
                        .padding(.vertical, 12)
                        .frame(maxWidth: .infinity, minHeight: 48)
                        .background(DS.cardBg, in: RoundedRectangle(cornerRadius: 14, style: .continuous))
                        .overlay(
                            RoundedRectangle(cornerRadius: 14, style: .continuous)
                                .stroke(DS.border, lineWidth: 1.5)
                        )
                }
                .buttonStyle(.plain)
                .accessibilityIdentifier("playDoor14973.seeToday")

                if !GameAlertsPreference13083.isNotificationAuthorized(notificationAuthorizationStatus) {
                    VStack(spacing: 8) {
                        Text(PlayDoorCopy14973.reminderPromptLine)
                            .font(.subheadline)
                            .foregroundStyle(DS.textSecondaryReadable)
                            .multilineTextAlignment(.center)
                            .fixedSize(horizontal: false, vertical: true)
                            .frame(maxWidth: .infinity)
                        Button {
                            guard !isReminderBusy15236 else { return }
                            isReminderBusy15236 = true
                            Task {
                                defer { isReminderBusy15236 = false }
                                await onRemindMeTomorrow?()
                            }
                        } label: {
                            Text(PlayDoorCopy14973.reminderButton)
                                .font(.subheadline.weight(.bold))
                                .foregroundStyle(DS.textOnAccent)
                                .multilineTextAlignment(.center)
                                .fixedSize(horizontal: false, vertical: true)
                                .padding(.horizontal, 14)
                                .padding(.vertical, 10)
                                .frame(maxWidth: .infinity, minHeight: 44)
                                .background(DS.blueReadable, in: RoundedRectangle(cornerRadius: 12, style: .continuous))
                        }
                        .buttonStyle(.plain)
                        .disabled(isReminderBusy15236)
                        .accessibilityIdentifier("playDoor14973.remindMeTomorrow")
                    }
                    .padding(.top, 2)
                    .accessibilityElement(children: .contain)
                    .accessibilityIdentifier("playDoor14973.reminderOffer")
                }
            } else {
                playTodayButtonView(isAccessibilityActive: !isButtonPinned)
                    .opacity(isButtonPinned ? 0 : 1)
                    .allowsHitTesting(!isButtonPinned)
                    .accessibilityHidden(isButtonPinned)
                    .onGeometryChange(for: CGFloat.self) { proxy in
                        proxy.frame(in: .named("playDoorScroll14973")).maxY
                    } action: { newMaxY in
                        inlinePlayButtonMaxY = newMaxY
                    }

                if !showsWelcomeBack {
                    Text(PlayDoorCopy14973.freeNoAccountNote)
                        .font(.subheadline)
                        .foregroundStyle(DS.textSecondaryReadable)
                        .multilineTextAlignment(.center)
                        .fixedSize(horizontal: false, vertical: true)
                        .frame(maxWidth: .infinity)
                }
            }
        }
        .padding(16)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(DS.cardBg, in: RoundedRectangle(cornerRadius: 20, style: .continuous))
        .overlay(
            RoundedRectangle(cornerRadius: 20, style: .continuous)
                .stroke(DS.border, lineWidth: 1.5)
        )
    }

    @ViewBuilder
    private func playTodayButtonView(isAccessibilityActive: Bool) -> some View {
        let label = Text(PlayDoorCopy14973.playTodayButton)
            .font(.headline.weight(.black))
            .foregroundStyle(Color.white)
            .multilineTextAlignment(.center)
            .fixedSize(horizontal: false, vertical: true)
            .padding(.horizontal, 14)
            .padding(.vertical, 14)
            .frame(maxWidth: .infinity, minHeight: 54)
            .background(DS.blueReadable, in: RoundedRectangle(cornerRadius: 14, style: .continuous))

        if let onOpenDailyFromDoor {
            let button = Button {
                onOpenDailyFromDoor()
            } label: {
                label
            }
            .buttonStyle(.plain)

            if isAccessibilityActive {
                button.accessibilityIdentifier("playDoor14973.playToday")
            } else {
                button
            }
        } else {
            let link = NavigationLink(value: PlayDoorRoute14973.daily) {
                label
            }
            .buttonStyle(.plain)

            if isAccessibilityActive {
                link.accessibilityIdentifier("playDoor14973.playToday")
            } else {
                link
            }
        }
    }

    private var pinnedPlayTodayBar: some View {
        VStack(spacing: 0) {
            Rectangle()
                .fill(DS.border)
                .frame(height: 1)

            playTodayButtonView(isAccessibilityActive: true)
                .padding(.horizontal, 16)
                .padding(.vertical, 10)
                .frame(maxWidth: 520)
                .frame(maxWidth: .infinity)
        }
        .background(DS.surface)
    }

    @ViewBuilder
    private var dailyStatsSection: some View {
        if isSignedIn && hasFinishedAnyGame {
            if let myStats, myStats.available, myStats.daysPlayed > 0 {
                dailyStatsPopulatedCard(myStats)
            } else if myStatsLoadFailed || (myStats != nil && myStats?.available == false) {
                dailyStatsUnavailableCard
            }
        }
    }

    private func dailyStatsPopulatedCard(_ stats: DailyGameMyStats15594) -> some View {
        let topics = stats.rankedTopics
        let showRepeatedWelcomeNumbers = !showsWelcomeBack
        return VStack(alignment: .leading, spacing: 14) {
            if showRepeatedWelcomeNumbers {
                ViewThatFits(in: .horizontal) {
                    HStack(alignment: .firstTextBaseline, spacing: 8) {
                        Text(PlayDoorCopy14973.dailyStatsHeading)
                            .font(.headline.weight(.black))
                            .foregroundStyle(DS.textPrimary)
                            .fixedSize(horizontal: false, vertical: true)
                        Spacer(minLength: 8)
                        Text(PlayDoorCopy14973.dailyStatsDaysPlayedLabel(stats.daysPlayed))
                            .font(.caption.weight(.bold))
                            .foregroundStyle(DS.textSecondaryReadable)
                            .fixedSize(horizontal: true, vertical: false)
                    }

                    VStack(alignment: .leading, spacing: 4) {
                        Text(PlayDoorCopy14973.dailyStatsHeading)
                            .font(.headline.weight(.black))
                            .foregroundStyle(DS.textPrimary)
                            .fixedSize(horizontal: false, vertical: true)
                        Text(PlayDoorCopy14973.dailyStatsDaysPlayedLabel(stats.daysPlayed))
                            .font(.caption.weight(.bold))
                            .foregroundStyle(DS.textSecondaryReadable)
                            .fixedSize(horizontal: false, vertical: true)
                    }
                }
            } else {
                Text(PlayDoorCopy14973.dailyStatsHeading)
                    .font(.headline.weight(.black))
                    .foregroundStyle(DS.textPrimary)
                    .fixedSize(horizontal: false, vertical: true)
            }

            if dynamicTypeSize.isAccessibilitySize {
                VStack(spacing: 10) {
                    if showRepeatedWelcomeNumbers {
                        dailyStatsTile(
                            label: PlayDoorCopy14973.dailyStatsStreakLabel,
                            value: PlayDoorCopy14973.dailyStatsStreakDaysValue(stats.currentStreak),
                            identifier: "playDoor14973.myStats.streak"
                        )
                    }
                    dailyStatsTile(
                        label: PlayDoorCopy14973.dailyStatsBestStreakLabel,
                        value: PlayDoorCopy14973.dailyStatsStreakDaysValue(stats.bestStreak),
                        identifier: "playDoor14973.myStats.bestStreak"
                    )
                    dailyStatsTile(
                        label: PlayDoorCopy14973.dailyStatsBestScoreLabel,
                        value: stats.formattedBestScore,
                        identifier: "playDoor14973.myStats.bestScore"
                    )
                    dailyStatsTile(
                        label: PlayDoorCopy14973.dailyStatsAverageScoreLabel,
                        value: stats.formattedAverageScore,
                        identifier: "playDoor14973.myStats.averageScore"
                    )
                }
            } else if showRepeatedWelcomeNumbers {
                VStack(spacing: 10) {
                    HStack(spacing: 10) {
                        dailyStatsTile(
                            label: PlayDoorCopy14973.dailyStatsStreakLabel,
                            value: PlayDoorCopy14973.dailyStatsStreakDaysValue(stats.currentStreak),
                            identifier: "playDoor14973.myStats.streak"
                        )
                        dailyStatsTile(
                            label: PlayDoorCopy14973.dailyStatsBestStreakLabel,
                            value: PlayDoorCopy14973.dailyStatsStreakDaysValue(stats.bestStreak),
                            identifier: "playDoor14973.myStats.bestStreak"
                        )
                    }
                    HStack(spacing: 10) {
                        dailyStatsTile(
                            label: PlayDoorCopy14973.dailyStatsBestScoreLabel,
                            value: stats.formattedBestScore,
                            identifier: "playDoor14973.myStats.bestScore"
                        )
                        dailyStatsTile(
                            label: PlayDoorCopy14973.dailyStatsAverageScoreLabel,
                            value: stats.formattedAverageScore,
                            identifier: "playDoor14973.myStats.averageScore"
                        )
                    }
                }
            } else {
                Grid(alignment: .topLeading, horizontalSpacing: 10, verticalSpacing: 10) {
                    GridRow {
                        dailyStatsTile(
                            label: PlayDoorCopy14973.dailyStatsBestStreakLabel,
                            value: PlayDoorCopy14973.dailyStatsStreakDaysValue(stats.bestStreak),
                            identifier: "playDoor14973.myStats.bestStreak",
                            equalRowHeight: true
                        )
                        dailyStatsTile(
                            label: PlayDoorCopy14973.dailyStatsBestScoreLabel,
                            value: stats.formattedBestScore,
                            identifier: "playDoor14973.myStats.bestScore",
                            equalRowHeight: true
                        )
                        dailyStatsTile(
                            label: PlayDoorCopy14973.dailyStatsAverageScoreLabel,
                            value: stats.formattedAverageScore,
                            identifier: "playDoor14973.myStats.averageScore",
                            equalRowHeight: true
                        )
                    }
                }
            }

            VStack(alignment: .leading, spacing: 8) {
                Text(PlayDoorCopy14973.dailyStatsTopicsHeading.uppercased())
                    .font(.caption.weight(.heavy))
                    .tracking(0.5)
                    .foregroundStyle(DS.textSecondaryReadable)
                    .fixedSize(horizontal: false, vertical: true)

                if topics.isEmpty {
                    Text(PlayDoorCopy14973.dailyStatsTopicsEmptyNote)
                        .font(.subheadline)
                        .foregroundStyle(DS.textSecondaryReadable)
                        .fixedSize(horizontal: false, vertical: true)
                        .accessibilityIdentifier("playDoor14973.myStats.topicsEmpty")
                } else {
                    if stats.isSparseTopicSample {
                        Text(PlayDoorCopy14973.dailyStatsSparseTopicsNote(daysPlayed: stats.daysPlayed))
                            .font(.caption)
                            .foregroundStyle(DS.textSecondaryReadable)
                            .fixedSize(horizontal: false, vertical: true)
                            .accessibilityIdentifier("playDoor14973.myStats.sparseNote")
                    }

                    VStack(spacing: 8) {
                        ForEach(topics) { row in
                            dailyStatsTopicRow(row)
                        }
                    }
                }
            }
        }
        .padding(16)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(DS.cardBg, in: RoundedRectangle(cornerRadius: 20, style: .continuous))
        .overlay(
            RoundedRectangle(cornerRadius: 20, style: .continuous)
                .stroke(DS.border, lineWidth: 1.5)
        )
        .accessibilityIdentifier("playDoor14973.myStatsCard")
    }

    private func dailyStatsTile(
        label: String,
        value: String,
        identifier: String,
        equalRowHeight: Bool = false
    ) -> some View {
        VStack(alignment: .leading, spacing: 2) {
            Text(label.uppercased())
                .font(.caption.weight(.heavy))
                .foregroundStyle(DS.textSecondaryReadable)
                .fixedSize(horizontal: false, vertical: true)
            if equalRowHeight {
                Spacer(minLength: 0)
            }
            Text(value)
                .font(.title3.weight(.black).monospacedDigit())
                .foregroundStyle(DS.textPrimary)
                .fixedSize(horizontal: false, vertical: true)
        }
        .padding(.horizontal, 12)
        .padding(.vertical, 10)
        .frame(
            maxWidth: .infinity,
            maxHeight: equalRowHeight ? .infinity : nil,
            alignment: equalRowHeight ? .topLeading : .leading
        )
        .background(DS.surface, in: RoundedRectangle(cornerRadius: 14, style: .continuous))
        .overlay(
            RoundedRectangle(cornerRadius: 14, style: .continuous)
                .stroke(DS.border, lineWidth: 1)
        )
        .accessibilityElement(children: .combine)
        .accessibilityIdentifier(identifier)
    }

    private func dailyStatsTopicRow(_ row: DailyGameMyStats15594.RankedTopic) -> some View {
        let detail = PlayDoorCopy14973.dailyStatsTopicDetail(
            percent: row.percent,
            hits: row.hits,
            cards: row.cards
        )
        return Group {
            if dynamicTypeSize.isAccessibilitySize {
                VStack(alignment: .leading, spacing: 2) {
                    Text(row.topic)
                        .font(.subheadline.weight(.bold))
                        .foregroundStyle(DS.textPrimary)
                        .fixedSize(horizontal: false, vertical: true)
                    Text(detail)
                        .font(.subheadline.weight(.semibold).monospacedDigit())
                        .foregroundStyle(DS.textSecondaryReadable)
                        .fixedSize(horizontal: false, vertical: true)
                }
            } else {
                HStack(alignment: .firstTextBaseline, spacing: 8) {
                    Text(row.topic)
                        .font(.subheadline.weight(.bold))
                        .foregroundStyle(DS.textPrimary)
                        .multilineTextAlignment(.leading)
                        .fixedSize(horizontal: false, vertical: true)
                    Spacer(minLength: 8)
                    Text(detail)
                        .font(.subheadline.weight(.semibold).monospacedDigit())
                        .foregroundStyle(DS.textSecondaryReadable)
                        .fixedSize(horizontal: true, vertical: false)
                }
            }
        }
        .padding(.horizontal, 12)
        .padding(.vertical, 10)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(DS.surface, in: RoundedRectangle(cornerRadius: 14, style: .continuous))
        .overlay(
            RoundedRectangle(cornerRadius: 14, style: .continuous)
                .stroke(DS.border, lineWidth: 1)
        )
        .accessibilityElement(children: .combine)
        .accessibilityIdentifier("playDoor14973.myStats.topic.\(row.topic)")
    }

    private var dailyStatsUnavailableCard: some View {
        VStack(alignment: .leading, spacing: 10) {
            Text(PlayDoorCopy14973.dailyStatsHeading)
                .font(.headline.weight(.black))
                .foregroundStyle(DS.textPrimary)
                .fixedSize(horizontal: false, vertical: true)
            Text(PlayDoorCopy14973.dailyStatsUnavailableNote)
                .font(.subheadline)
                .foregroundStyle(DS.textSecondaryReadable)
                .fixedSize(horizontal: false, vertical: true)
            if let onRetryMyStats {
                Button {
                    guard !isStatsRetryBusy15594 else { return }
                    isStatsRetryBusy15594 = true
                    Task {
                        defer { isStatsRetryBusy15594 = false }
                        await onRetryMyStats()
                    }
                } label: {
                    Text(PlayDoorCopy14973.dailyStatsRetryButton)
                        .font(.subheadline.weight(.bold))
                        .foregroundStyle(DS.textPrimary)
                        .padding(.horizontal, 14)
                        .padding(.vertical, 10)
                        .frame(maxWidth: .infinity, minHeight: 44)
                        .background(DS.surface, in: RoundedRectangle(cornerRadius: 12, style: .continuous))
                        .overlay(
                            RoundedRectangle(cornerRadius: 12, style: .continuous)
                                .stroke(DS.border, lineWidth: 1)
                        )
                }
                .buttonStyle(.plain)
                .disabled(isStatsRetryBusy15594)
                .accessibilityIdentifier("playDoor14973.myStats.retry")
            }
        }
        .padding(16)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(DS.cardBg, in: RoundedRectangle(cornerRadius: 20, style: .continuous))
        .overlay(
            RoundedRectangle(cornerRadius: 20, style: .continuous)
                .stroke(DS.border, lineWidth: 1.5)
        )
        .accessibilityIdentifier("playDoor14973.myStatsUnavailable")
    }

    private var moreWaysSection: some View {
        Group {
            if dynamicTypeSize.isAccessibilitySize {
                VStack(alignment: .leading, spacing: 10) {
                    wayRow(
                        emoji: PlayDoorCopy14973.rodeoEmoji,
                        title: PlayDoorCopy14973.rodeoShortTitle,
                        description: PlayDoorCopy14973.rodeoShortLine,
                        route: .rodeo,
                        accessibilityId: "playDoor14973.rodeo"
                    )

                    wayRow(
                        emoji: PlayDoorCopy14973.showdownEmoji,
                        title: PlayDoorCopy14973.showdownShortTitle,
                        description: PlayDoorCopy14973.showdownShortLine,
                        route: .showdown,
                        accessibilityId: "playDoor14973.showdown"
                    )
                }
            } else {
                HStack(alignment: .top, spacing: 10) {
                    wayRow(
                        emoji: PlayDoorCopy14973.rodeoEmoji,
                        title: PlayDoorCopy14973.rodeoShortTitle,
                        description: PlayDoorCopy14973.rodeoShortLine,
                        route: .rodeo,
                        accessibilityId: "playDoor14973.rodeo"
                    )

                    wayRow(
                        emoji: PlayDoorCopy14973.showdownEmoji,
                        title: PlayDoorCopy14973.showdownShortTitle,
                        description: PlayDoorCopy14973.showdownShortLine,
                        route: .showdown,
                        accessibilityId: "playDoor14973.showdown"
                    )
                }
            }
        }
        .accessibilityElement(children: .contain)
        .accessibilityIdentifier("playDoor14973.moreWays")
    }

    @ViewBuilder
    private func wayRow(
        emoji: String,
        title: String,
        description: String,
        route: PlayDoorRoute14973,
        accessibilityId: String
    ) -> some View {
        let cardContent = HStack(alignment: .center, spacing: 8) {
            Text(emoji)
                .font(.title3)
                .accessibilityHidden(true)

            VStack(alignment: .leading, spacing: 2) {
                Text(title)
                    .font(.subheadline.weight(.bold))
                    .foregroundStyle(DS.textPrimary)
                    .fixedSize(horizontal: false, vertical: true)
                    .multilineTextAlignment(.leading)

                Text(description)
                    .font(.caption)
                    .foregroundStyle(DS.textSecondaryReadable)
                    .fixedSize(horizontal: false, vertical: true)
                    .multilineTextAlignment(.leading)
            }
        }
        .padding(.horizontal, 12)
        .padding(.vertical, 10)
        .frame(maxWidth: .infinity, minHeight: 54, alignment: .leading)
        .background(
            DS.cardBg,
            in: RoundedRectangle(cornerRadius: 16, style: .continuous)
        )
        .overlay(
            RoundedRectangle(cornerRadius: 16, style: .continuous)
                .stroke(DS.border, lineWidth: 1.5)
        )

        NavigationLink(value: route) {
            cardContent
        }
        .buttonStyle(.plain)
        .accessibilityIdentifier(accessibilityId)
    }

    private var signInCard: some View {
        VStack(alignment: .leading, spacing: 10) {
            Text(PlayDoorCopy14973.alreadyHaveAccountSignInLine)
                .font(.headline.weight(.bold))
                .foregroundStyle(DS.textPrimary)
                .fixedSize(horizontal: false, vertical: true)

            SystemAppleSignInButton14822(
                minHeight: 50,
                accessibilityIdentifier: "playDoor14973.appleSignIn",
                action: onAppleSignIn
            )
            .disabled(isSigningIn)

            Button(action: onGoogleSignIn) {
                HStack(spacing: 8) {
                    Image(systemName: "g.circle.fill")
                        .font(.subheadline.weight(.semibold))
                    Text(PlayDoorCopy14973.googleSignInButton)
                        .font(.subheadline.weight(.semibold))
                        .multilineTextAlignment(.center)
                        .fixedSize(horizontal: false, vertical: true)
                }
                .padding(.horizontal, 12)
                .padding(.vertical, 14)
                .frame(maxWidth: .infinity, minHeight: 50)
                .foregroundStyle(DS.textPrimary)
                .background(
                    DS.trackBg,
                    in: RoundedRectangle(cornerRadius: 12, style: .continuous)
                )
                .overlay(
                    RoundedRectangle(cornerRadius: 12, style: .continuous)
                        .stroke(DS.border, lineWidth: 1)
                )
            }
            .buttonStyle(.plain)
            .disabled(isSigningIn)
            .accessibilityIdentifier("playDoor14973.googleSignIn")

            if let authErrorMessage, !authErrorMessage.isEmpty {
                Text(authErrorMessage)
                    .font(.caption)
                    .foregroundStyle(DS.danger)
                    .multilineTextAlignment(.center)
                    .fixedSize(horizontal: false, vertical: true)
                    .frame(maxWidth: .infinity)
                    .onTapGesture {
                        onClearAuthError()
                    }
            }
        }
        .padding(16)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(DS.cardBg, in: RoundedRectangle(cornerRadius: 20, style: .continuous))
        .overlay(
            RoundedRectangle(cornerRadius: 20, style: .continuous)
                .stroke(DS.blueReadable, lineWidth: 1.5)
        )
        .accessibilityIdentifier("playDoor14973.signInCard")
    }
}

nonisolated struct CrossedOutStrikeSegment15230: Equatable, Sendable {
    let x: CGFloat
    let width: CGFloat
    let midY: CGFloat
    let thickness: CGFloat
}

enum CrossedOutLineMetrics15230 {
    nonisolated static func segments(
        for text: String,
        availableWidth: CGFloat,
        dynamicTypeSize: DynamicTypeSize
    ) -> [CrossedOutStrikeSegment15230] {
        guard !text.isEmpty, availableWidth > 0 else { return [] }
        #if canImport(UIKit)
        let traits = UITraitCollection(preferredContentSizeCategory: UIContentSizeCategory(dynamicTypeSize))
        let font = UIFont.preferredFont(forTextStyle: .subheadline, compatibleWith: traits)
        let ascender = font.ascender
        let xHeight = font.xHeight
        let lineHeight = font.lineHeight
        #elseif canImport(AppKit)
        let font = NSFont.preferredFont(forTextStyle: .subheadline)
        let ascender = font.ascender
        let xHeight = font.xHeight
        let lineHeight = font.ascender - font.descender + font.leading
        #endif
        let storage = NSTextStorage(string: text, attributes: [.font: font])
        let container = NSTextContainer(size: CGSize(width: max(1, availableWidth), height: .greatestFiniteMagnitude))
        container.lineFragmentPadding = 0
        container.lineBreakMode = .byWordWrapping
        container.maximumNumberOfLines = 0
        let layoutManager = NSLayoutManager()
        layoutManager.addTextContainer(container)
        storage.addLayoutManager(layoutManager)
        layoutManager.ensureLayout(for: container)

        let thickness = PlayDoorView14973<Text, Text, Text>.crossedOutLineThickness15230(lineHeight: lineHeight)
        let glyphRange = layoutManager.glyphRange(for: container)
        var result: [CrossedOutStrikeSegment15230] = []
        layoutManager.enumerateLineFragments(forGlyphRange: glyphRange) { lineRect, usedRect, _, _, _ in
            let segWidth = min(availableWidth, max(0, usedRect.width))
            guard segWidth > 0 else { return }
            let midY = lineRect.minY + ascender - (xHeight * 0.5)
            result.append(CrossedOutStrikeSegment15230(
                x: usedRect.minX,
                width: segWidth,
                midY: midY,
                thickness: thickness
            ))
        }
        return result
    }
}
