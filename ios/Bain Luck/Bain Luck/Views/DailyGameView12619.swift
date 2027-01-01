import Combine
import Network
import SwiftUI
#if canImport(UIKit)
import UIKit
#endif
import UserNotifications

/// #12619 PR 1 — Playable iPhone 15-card daily game (`GET /api/guess/today`).
///
/// Reuses `CenteredPageContent(maxContentWidth: DailyChallengeLayout.maxContentWidth)`
/// and `DS` light/dark tokens. Every reader-facing string comes from `DailyGameCopy12619`.
struct DailyGameView12619: View {
    @ObservedObject var vm: DailyGameViewModel12619
    let isSignedIn: Bool
    let accountUserId: String?
    let playerName: String?
    let groupCode: String?
    let isSigningIn: Bool
    let authErrorMessage: String?
    let onClearAuthError: () -> Void
    let onAppleSignIn: () -> Void
    let onGoogleSignIn: () -> Void
    let onRequestSignIn: (() async -> Bool)?
    let onRequestReminder: (() async throws -> Bool)?
    let onExploreDiscover: () -> Void
    @StateObject private var groupBoardVM: DailyGameGroupBoardViewModel12619
    @StateObject private var publicBoardVM: DailyGamePublicBoardViewModel12619
    @StateObject private var boardReportController: DailyGameBoardReportController15010
    @StateObject private var cardRatingController: DailyGameCardRatingController15018
    @StateObject private var accountSyncController: DailyGameAccountSyncController15290
    private let groupStore: DailyGameGroupStore12619
    private let crownSwitch: DailyGameWinnerCrownSwitch640A
    private let boardAutoSender: DailyGameBoardAutoSenderCall211
    private let morningReminder: DailyGameMorningReminder14725
    private let comeBackDismissStore: DailyGameComeBackDismissStore15642
    private let initialNotificationsAuthorized: Bool?
    private let initialMorningReminderEnabled: Bool?
    private let friendCardLink15273: DailyFriendCardLink15273?
    private let onConsumeFriendCardLink15273: ((DailyFriendCardLink15273) -> Void)?
    private let rivalsService15273: DailyGameRivalsServiceProtocol15273
    private let crowdSender15273: DailyGameCrowdSender15273
    private let preloadedCrowd15273: Bool
    private let preloadedBots15273: Bool
    private let preloadedLivePulse15273: Bool
    private let preloadedDay15273: String?

    @Environment(\.colorScheme) private var colorScheme
    @Environment(\.followManager295A) private var followManager
    @Environment(\.dynamicTypeSize) private var dynamicTypeSize
    @ScaledMetric(relativeTo: .largeTitle) private var finishedScoreFontSize: CGFloat = 32
    @ScaledMetric(relativeTo: .title2) private var revealVerdictMarkSize: CGFloat = 24
    @ScaledMetric(relativeTo: .subheadline) private var revealRowMarkSize: CGFloat = 18
    @Environment(\.scenePhase) private var scenePhase
    @Environment(\.accessibilityReduceMotion) private var accessibilityReduceMotion
    @Environment(\.firstRunChecklistStore364A) private var checklistStore364A
    @State private var reminderSchedulingFailed: Bool
    @State private var isReminderBusy = false
    @State private var isSignInBusy = false
    @State private var firstForecastAccountKey: String?

    private var forecastAccountKey: String? {
        guard isSignedIn, let user = accountUserId, let day = vm.edition?.day else { return nil }
        return "\(user)|\(day)"
    }

    private var offersFirstForecast: Bool {
        guard vm.isFirstForecastDayOnDevice else { return false }
        if vm.backTomorrowChoice != nil { return true }
        return !isSignedIn || (forecastAccountKey != nil && firstForecastAccountKey == forecastAccountKey)
    }

    @State private var reminderPermissionNote: String?
    @State private var notificationsAuthorizedState = false
    @State private var morningReminderEnabledState = false
    @State private var confirmLeaveOlderDaily = false
    @State private var showChecklistSignInChoices = false
    @State private var showAccountSignInChoices = false
    @State private var lastLoadedBoardKey: String?
    @State private var canReloadExistingBoard = false
    @State private var moreDetailsExpanded15642 = false
    @State private var inlineLeaderboardExpandedOverride: Bool? = nil
    @State private var yourCardsExpanded15642 = false
    @State private var shareMode15273: DailyGameShareMode = .allFifteen
    @State private var selectedSingleCardIsTwist15273 = false
    @State private var displayedFriendCardLink15273: DailyFriendCardLink15273? = nil
    @State private var comeBackAskDismissed15642: Bool
    @State private var comeBackAskAcceptedInSession15642 = false
    @State private var selectedMarketId15642: Int?
    @State private var selectedEventId15273: Int?
    @State private var crowd15273: DailyGameCrowd15273?
    @State private var bots15273: [DailyGameBotGame15273]
    @State private var livePulse15273: DailyGameLivePulseResponse15273?
    @State private var crowdDay15273: String?
    @State private var botsDay15273: String?
    @State private var livePulseDay15273: String?
    @State private var isLoadingStatsSlot15642 = false
    @State private var sendNameAsked15642: Bool
    @State private var sendNameAskOrigin15642: SendNameAskOrigin15642?
    @State private var sendNameDraft15642 = ""
    @State private var sendNameError15642: String?
    @State private var keptGroupCodeState: String?
    @State private var savedBoardNameState: String?
    @State private var activeBoardNicknameState: String?
    @State private var boardPostError: String?
    @State private var boardPostPackChangedMessage: String?
    @State private var isPostingFinishedScore = false
    @State private var unnamedRenameDraft858A = ""
    @State private var unnamedRenameError858A: String?
    @State private var isRenamingUnnamed858A = false
    @State private var draftBoardName: String = ""
    @State private var boardNamePromptPurpose: BoardNamePromptPurpose?
    @State private var challengeShareFailed: Bool
    @State private var pendingShareItem: DailyGameShareItem12619?
    @State private var queuedShareItemAfterNameSheet: DailyGameShareItem12619?
    @State private var isPreparingChallenge = false
    @State private var crownOfferApplying = false
    @State private var crownOfferAppliedInSession = false
    @State private var crownOfferError: String?
    @State private var showPrePlayPublicBoard = false
    @State private var pastedEarlierBoard: DailyGameGroupBoardLogic12619.EarlierBoard?
    @State private var gameOnScreen = false
    @State private var showPrePlayBoardSheet = false
    @State private var showInPlayGraphsCall218 = false
    @State private var heldGroupSlotKey: String? = nil
    @State private var heldGroupHeadlineSlotKey: String? = nil
    @State private var heldSoloContextSlotKey: String? = nil
    @State private var heldKeptNoteSlotKey: String? = nil
    @State private var deferredLateCrownOfferSlotKey: String? = nil
    @State private var heldUnnamedRenameSlotKey858A: String? = nil
    @State private var latestRouteGroupCode545: String? = nil
    @State private var sessionVerifiedBoardEntryIds555: [String: Int] = [:]
    @State private var sessionSubmittedGraphEntryIds548: [String: Int] = [:]
    @State private var joinedGroupCodeOverride548: String? = nil
    @State private var joinLinkGeneration548: Int = 0
    @State private var joinAccountGeneration548: Int = 0
    @State private var latestRouteGroupCode548: String? = nil

    private enum SendNameAskOrigin15642: Equatable {
        case hero
        case ask
    }

    private enum BoardNamePromptPurpose: String, Identifiable {
        case challenge
        case joinBoard
        var id: String { rawValue }
    }

    private struct DailyGameShareItem12619: Identifiable {
        let id = UUID()
        let text: String
        let dayPT: String
    }

    init(
        vm: DailyGameViewModel12619,
        isSignedIn: Bool = false,
        accountUserId: String? = nil,
        playerName: String? = nil,
        groupCode: String? = nil,
        isSigningIn: Bool = false,
        authErrorMessage: String? = nil,
        onClearAuthError: @escaping () -> Void = {},
        onAppleSignIn: @escaping () -> Void = {},
        onGoogleSignIn: @escaping () -> Void = {},
        onRequestSignIn: (() async -> Bool)? = nil,
        onRequestReminder: (() async throws -> Bool)? = nil,
        groupBoardVM: DailyGameGroupBoardViewModel12619? = nil,
        groupStore: DailyGameGroupStore12619 = .shared,
        crownSwitch: DailyGameWinnerCrownSwitch640A = .shared,
        publicBoardVM: DailyGamePublicBoardViewModel12619? = nil,
        boardReportController: DailyGameBoardReportController15010? = nil,
        cardRatingController: DailyGameCardRatingController15018? = nil,
        accountSyncController: DailyGameAccountSyncController15290? = nil,
        boardAutoSender: DailyGameBoardAutoSenderCall211? = nil,
        morningReminder: DailyGameMorningReminder14725 = .shared,
        comeBackDismissStore: DailyGameComeBackDismissStore15642 = .shared,
        onExploreDiscover: @escaping () -> Void = {},
        initialShowInPlayGraphsCall218: Bool = false,
        initialNotificationsAuthorized: Bool? = nil,
        initialMorningReminderEnabled: Bool? = nil,
        initialChallengeShareFailed: Bool = false,
        initialReminderPermissionNote: String? = nil,
        initialReminderSchedulingFailed: Bool = false,
        initialMoreDetailsExpanded15642: Bool = false,
        initialYourCardsExpanded15642: Bool = false,
        initialComeBackReminderDismissed15642: Bool? = nil,
        friendCardLink15273: DailyFriendCardLink15273? = nil,
        onConsumeFriendCardLink15273: ((DailyFriendCardLink15273) -> Void)? = nil,
        rivalsService15273: DailyGameRivalsServiceProtocol15273 = APIClient.shared,
        crowdSender15273: DailyGameCrowdSender15273? = nil,
        initialCrowd15273: DailyGameCrowd15273? = nil,
        initialBots15273: [DailyGameBotGame15273]? = nil,
        initialLivePulse15273: DailyGameLivePulseResponse15273? = nil
    ) {
        self.vm = vm
        self.isSignedIn = isSignedIn
        self.accountUserId = accountUserId
        self.playerName = playerName
        self.groupCode = groupCode
        self.isSigningIn = isSigningIn
        self.authErrorMessage = authErrorMessage
        self.onClearAuthError = onClearAuthError
        self.onAppleSignIn = onAppleSignIn
        self.onGoogleSignIn = onGoogleSignIn
        self.onRequestSignIn = onRequestSignIn
        self.onRequestReminder = onRequestReminder
        self._groupBoardVM = StateObject(
            wrappedValue: groupBoardVM ?? DailyGameGroupBoardViewModel12619(snapshotStore: groupStore)
        )
        self._publicBoardVM = StateObject(
            wrappedValue: publicBoardVM ?? DailyGamePublicBoardViewModel12619(snapshotStore: groupStore)
        )
        self._boardReportController = StateObject(wrappedValue: boardReportController ?? .shared)
        self._cardRatingController = StateObject(wrappedValue: cardRatingController ?? DailyGameCardRatingController15018())
        self._accountSyncController = StateObject(wrappedValue: accountSyncController ?? DailyGameAccountSyncController15290())
        self.groupStore = groupStore
        self.crownSwitch = crownSwitch
        self.boardAutoSender = boardAutoSender ?? DailyGameBoardAutoSenderCall211(store: groupStore)
        self.morningReminder = morningReminder
        self.comeBackDismissStore = comeBackDismissStore
        self.onExploreDiscover = onExploreDiscover
        self.initialNotificationsAuthorized = initialNotificationsAuthorized
        self.initialMorningReminderEnabled = initialMorningReminderEnabled
        self.friendCardLink15273 = friendCardLink15273
        self.onConsumeFriendCardLink15273 = onConsumeFriendCardLink15273
        self.rivalsService15273 = rivalsService15273
        self.crowdSender15273 = crowdSender15273 ?? DailyGameCrowdSender15273()
        let initialRivalsDay = vm.pack?.id ?? vm.edition?.day
        self.preloadedCrowd15273 = initialCrowd15273 != nil
        self.preloadedBots15273 = initialBots15273 != nil
        self.preloadedLivePulse15273 = initialLivePulse15273 != nil
        self.preloadedDay15273 = initialRivalsDay
        self._crowd15273 = State(initialValue: initialCrowd15273)
        self._bots15273 = State(initialValue: initialBots15273 ?? [])
        self._livePulse15273 = State(initialValue: initialLivePulse15273)
        self._crowdDay15273 = State(initialValue: initialCrowd15273 != nil ? initialRivalsDay : nil)
        self._botsDay15273 = State(initialValue: initialBots15273 != nil ? initialRivalsDay : nil)
        self._livePulseDay15273 = State(initialValue: initialLivePulse15273 != nil ? (initialLivePulse15273?.day ?? initialRivalsDay) : nil)
        self._notificationsAuthorizedState = State(initialValue: initialNotificationsAuthorized ?? false)
        self._morningReminderEnabledState = State(initialValue: initialMorningReminderEnabled ?? morningReminder.isEnabled)
        self._keptGroupCodeState = State(initialValue: groupStore.keptGroupCode)
        self._savedBoardNameState = State(initialValue: groupStore.boardName)
        self._activeBoardNicknameState = State(initialValue: groupStore.boardName)
        self._showInPlayGraphsCall218 = State(initialValue: initialShowInPlayGraphsCall218)
        self._challengeShareFailed = State(initialValue: initialChallengeShareFailed)
        self._reminderPermissionNote = State(initialValue: initialReminderPermissionNote)
        self._reminderSchedulingFailed = State(initialValue: initialReminderSchedulingFailed)
        self._moreDetailsExpanded15642 = State(initialValue: initialMoreDetailsExpanded15642)
        self._yourCardsExpanded15642 = State(initialValue: initialYourCardsExpanded15642)
        self._comeBackAskDismissed15642 = State(initialValue: initialComeBackReminderDismissed15642 ?? comeBackDismissStore.isDismissed())
        self._sendNameAsked15642 = State(initialValue: groupStore.hasAnsweredSendNameAsk)
    }

    var body: some View {
        Group {
            switch vm.phase {
            case .loading:
                VStack(spacing: 12) {
                    ProgressView()
                    Text(DailyGameCopy12619.loadingMessage)
                        .font(.subheadline)
                        .foregroundStyle(DS.textSecondaryReadable)
                }
                .frame(maxWidth: .infinity, maxHeight: .infinity)
                .background(DS.surface)

            case .failed(let message):
                VStack(spacing: 14) {
                    Image(systemName: "exclamationmark.triangle")
                        .font(.largeTitle)
                        .foregroundStyle(DS.textSecondaryReadable)
                    Text(message)
                        .font(.subheadline)
                        .foregroundStyle(DS.textSecondaryReadable)
                        .multilineTextAlignment(.center)
                    Button(DailyGameCopy12619.retryButton) {
                        Task { await vm.load(restoreSavedCompletion: true) }
                    }
                    .buttonStyle(.borderedProminent)
                    .tint(DS.blueReadable)
                }
                .padding()
                .frame(maxWidth: .infinity, maxHeight: .infinity)
                .background(DS.surface)

            case .betCheckGate:
                dailyGameScrollPage {
                    firstReturnReceipt
                    betCheckCard(choice: vm.betCheckChoice)
                }

            case .playingCard:
                if let pack = vm.pack, let card = vm.currentCard {
                    dailyGameScrollPage {
                        VStack(alignment: .leading, spacing: dynamicTypeSize.isAccessibilitySize ? 14 : 10) {
                            if vm.currentIndex == 0 && !vm.isOnStandaloneFriendCard15273 { firstReturnReceipt }
                            headerSection(pack: pack)
                            if vm.isOnLaterStandaloneFriendCard15273 {
                                Text("Card from a friend")
                                    .font(.caption.weight(.semibold))
                                    .foregroundStyle(DS.blueReadable)
                                    .accessibilityIdentifier("dailyGame12619.friendCardHeader")
                            } else {
                                cardProgressMarksRow(pack: pack, currentPlayed: false)
                                if let scoreboard = vm.inPlayScoreboard {
                                    inPlayScoreboardSection(
                                        pack: pack,
                                        scoreboard: scoreboard,
                                        pureLuckPose: currentInPlayPureLuckPose(pack: pack)
                                    )
                                }
                            }
                            if vm.currentIndex == 0 && vm.answers.allSatisfy({ $0 == nil }) && !vm.isOnStandaloneFriendCard15273 {
                                card1IntroBanner(
                                    betCheckChoice: vm.betCheckBannerChoice,
                                    yesPercent: vm.edition?.betCheckYesPct
                                )
                            }
                            cardPlaySection(card: card, pack: pack)
                            if vm.currentIndex == 0 && vm.answers.allSatisfy({ $0 == nil }) && !vm.isOnStandaloneFriendCard15273 {
                                prePlayPublicBoardSheetButton
                            }
                        }
                    }
                }

            case .revealedCard(let reveal):
                if let pack = vm.pack, let card = vm.currentCard {
                    dailyGameScrollPage {
                        VStack(alignment: .leading, spacing: 14) {
                            headerSection(pack: pack)
                            if vm.isOnLaterStandaloneFriendCard15273 {
                                Text("Card from a friend")
                                    .font(.caption.weight(.semibold))
                                    .foregroundStyle(DS.blueReadable)
                                    .accessibilityIdentifier("dailyGame12619.friendCardHeader")
                            } else {
                                cardProgressMarksRow(pack: pack, currentPlayed: true)
                                if let scoreboard = vm.inPlayScoreboard {
                                    inPlayScoreboardSection(
                                        pack: pack,
                                        scoreboard: scoreboard,
                                        pureLuckPose: currentInPlayPureLuckPose(pack: pack)
                                    )
                                }
                            }
                            cardRevealSection(card: card, pack: pack, reveal: reveal)
                        }
                    }
                    .task(id: "\(pack.id)|crowdSend10|\(reveal.cardIndex)|\(vm.isPracticeReplay)") {
                        guard !vm.isPracticeReplay,
                              reveal.cardIndex == DailyGameCrowd15273.cardCount - 1,
                              let rightFirstTen = DailyGameCrowd15273.rightOfFirstTen(pack: pack, answers: vm.answers) else {
                            return
                        }
                        await crowdSender15273.sendIfNeeded(
                            day: pack.id,
                            right: rightFirstTen,
                            service: rivalsService15273
                        )
                    }
                }

            case .stepComplete(let stepIndex):
                if let pack = vm.pack {
                    dailyGameScrollPage {
                        VStack(alignment: .leading, spacing: 14) {
                            cardProgressMarksRow(pack: pack, currentPlayed: true, stepIndexOverride: stepIndex)
                            stepCompleteSection(pack: pack, stepIndex: stepIndex)
                        }
                    }
                }

            case .finished:
                if let pack = vm.pack {
                    ScrollViewReader { scrollProxy in
                        dailyGameScrollPage {
                            VStack(alignment: .leading, spacing: 14) {
                                firstReturnReceipt
                                headerSection(pack: pack)
                                finishedSection(pack: pack, scrollProxy: scrollProxy)
                            }
                        }
                    }
                    .refreshable {
                        await performFinishedPullRefresh545()
                    }
                }
            }
        }
        .safeAreaInset(edge: .top) {
            if vm.newerDailyAvailable {
                VStack(spacing: 0) {
                    Group {
                        if dynamicTypeSize.isAccessibilitySize {
                            VStack(alignment: .leading, spacing: 8) {
                                Text("This is an earlier Daily.")
                                    .foregroundStyle(DS.textSecondaryReadable)
                                    .fixedSize(horizontal: false, vertical: true)
                                playTodaysDailyBannerButton
                            }
                            .frame(maxWidth: .infinity, alignment: .leading)
                        } else {
                            HStack(spacing: 12) {
                                Text("This is an earlier Daily.")
                                    .foregroundStyle(DS.textSecondaryReadable)
                                    .fixedSize(horizontal: false, vertical: true)
                                Spacer()
                                playTodaysDailyBannerButton
                            }
                        }
                    }
                    .font(.subheadline)
                    .padding(.horizontal, 16)
                    .padding(.vertical, 10)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .background(DS.surface)
                    Divider()
                }
            }
        }
        .safeAreaInset(edge: .bottom) {
            if case .playingCard = vm.phase, vm.pack != nil, vm.currentCard != nil {
                VStack(spacing: 0) {
                    Divider()
                    lockInButton12619
                        .padding(.horizontal, DailyChallengeLayout.pagePadding)
                        .padding(.vertical, 10)
                        .frame(maxWidth: DailyChallengeLayout.maxContentWidth, alignment: .leading)
                        .frame(maxWidth: .infinity)
                }
                .background(DS.surface)
                .accessibilityElement(children: .contain)
                .accessibilityIdentifier("dailyGame.lockInFooter")
            }
        }
        .confirmationDialog("Leave this unfinished game?", isPresented: $confirmLeaveOlderDaily) {
            Button("Leave and play today", role: .destructive) { Task { await vm.load() } }
            Button("Keep playing", role: .cancel) {}
        }
        .navigationTitle(DailyGameCopy12619.navigationTitle)
        #if os(iOS)
        .navigationBarTitleDisplayMode(.inline)
        #endif
        .sheet(item: $pastedEarlierBoard) { board in
            EarlierGroupBoardSheet(board: board)
        }
        .sheet(isPresented: $showPrePlayBoardSheet) {
            prePlayPublicBoardSheet
        }
        .navigationDestination(item: $selectedMarketId15642) { marketId in
            FuturesDetailView(marketId: marketId)
        }
        .navigationDestination(item: $selectedEventId15273) { eventId in
            EventDetailView(eventId: eventId)
        }
        .onAppear {
            gameOnScreen = true
            vm.setGameVisible(scenePhase == .active)
            AnalyticsService.trackScreen(name: "daily_game", type: "daily_game")
            let validGroup = DailyGameGroupBoardLogic12619.isValidGroupCode(groupCode) ? groupCode : nil
            if let incoming = validGroup {
                latestRouteGroupCode545 = incoming
                latestRouteGroupCode548 = incoming
                groupStore.saveKeptGroupCode(incoming)
                keptGroupCodeState = incoming
                vm.resetStandaloneFriendCardToStart15273()
            } else {
                vm.routeToFriendCardIfEligible15273(friendCardLink15273)
            }
        }
        .onDisappear {
            gameOnScreen = false
            vm.setGameVisible(false)
        }
        .task {
            await refreshNotificationAuthorizationState()
        }
        .onChange(of: scenePhase) { _, phase in
            vm.setGameVisible(gameOnScreen && phase == .active)
            if phase == .active {
                Task { await refreshNotificationAuthorizationState() }
            }
        }
        .onReceive(MinuteClock.shared.$now) { date in
            guard !vm.newerDailyAvailable, !vm.answers.isEmpty, vm.phase != .finished,
                  let day = vm.pack?.id, day != DailyGameBadge625A.pacificDayString(for: date) else { return }
            Task { await vm.reloadIfPacificDayChanged(date: date) }
        }
        .onChange(of: isSignedIn) { _, signedIn in
            joinedGroupCodeOverride548 = nil
            joinAccountGeneration548 &+= 1
            if signedIn {
                showChecklistSignInChoices = false
                showAccountSignInChoices = false
            }
        }
        .onChange(of: accountUserId) { _, _ in
            joinedGroupCodeOverride548 = nil
            joinAccountGeneration548 &+= 1
        }
        .task(id: forecastAccountKey) {
            firstForecastAccountKey = nil
            guard vm.isFirstForecastDayOnDevice, let key = forecastAccountKey, let day = vm.edition?.day else { return }
            let eligible = try? await APIClient.shared.canOfferFirstSessionForecast(day: day)
            if !Task.isCancelled, eligible == true { firstForecastAccountKey = key }
        }
        .onChange(of: groupCode) { _, newCode in
            joinedGroupCodeOverride548 = nil
            joinLinkGeneration548 &+= 1
            let validIncoming = DailyGameGroupBoardLogic12619.isValidGroupCode(newCode) ? newCode : nil
            latestRouteGroupCode545 = validIncoming
            latestRouteGroupCode548 = validIncoming
            if let incoming = validIncoming {
                groupStore.saveKeptGroupCode(incoming)
                keptGroupCodeState = incoming
                vm.resetStandaloneFriendCardToStart15273()
            } else {
                vm.routeToFriendCardIfEligible15273(friendCardLink15273)
            }
        }
        .onChange(of: vm.isPlayedToday) { played in
            guard played else { return }
            let streak = vm.currentStreak
            Task {
                if vm.newerDailyAvailable {
                    await DailyGameMorningReminder14725.shared.syncFromDeviceState()
                } else {
                    await DailyGameMorningReminder14725.shared.sync(playedToday: true, streak: streak)
                }
            }
        }
        .onChange(of: vm.pack?.id) { _, newDay in
            resetRivalsIfDayChanged15273(to: newDay)
        }
        .onChange(of: vm.edition?.day) { _, _ in
            resetRivalsIfDayChanged15273(to: vm.pack?.id ?? vm.edition?.day)
        }
        .onChange(of: vm.currentIndex) { _, _ in
            displayedFriendCardLink15273 = nil
        }
        .onChange(of: friendCardLink15273) { _, newLink in
            let validGroup = DailyGameGroupBoardLogic12619.isValidGroupCode(groupCode)
            vm.routeToFriendCardIfEligible15273(validGroup ? nil : newLink)
        }
        .onChange(of: vm.phase) { oldPhase, newPhase in
            switch newPhase {
            case .loading, .stepComplete:
                showInPlayGraphsCall218 = false
                displayedFriendCardLink15273 = nil
            case .finished:
                showInPlayGraphsCall218 = false
                displayedFriendCardLink15273 = nil
                if !vm.isPracticeReplay, vm.restoredAccountGame == nil, let pack = vm.pack, isSignedIn {
                    let uid = resolvedAccountUserId
                    accountSyncController.restorePendingState(dayPT: pack.id, isSignedIn: true, userId: uid)
                    let payload = buildFinishedSyncPayload(pack: pack, source: oldPhase == .loading ? "device" : "live")
                    if oldPhase == .loading {
                        if accountSyncController.state == .failed {
                            accountSyncController.flushPendingIfNeeded(isSignedIn: true, userId: uid)
                        } else if accountSyncController.state == .idle {
                            accountSyncController.carryInIfNeeded(payload: payload, isSignedIn: true, userId: uid)
                        }
                    } else {
                        accountSyncController.saveFinishedDaily(payload: payload, isSignedIn: true, userId: uid)
                    }
                }
            case .failed:
                displayedFriendCardLink15273 = nil
            case .betCheckGate, .playingCard:
                displayedFriendCardLink15273 = nil
                let validGroup = DailyGameGroupBoardLogic12619.isValidGroupCode(groupCode)
                vm.routeToFriendCardIfEligible15273(validGroup ? nil : friendCardLink15273)
            case .revealedCard:
                break
            }
        }
        .onChange(of: scenePhase) { _, phase in
            if phase == .active {
                handleForegroundActivationTrack3()
            }
        }
        #if os(iOS)
        .onReceive(NotificationCenter.default.publisher(for: UIScene.didActivateNotification)) { _ in
            handleForegroundActivationTrack3()
        }
        #endif
        .onChange(of: isSignedIn) { _, signedIn in
            guard signedIn else { return }
            vm.flushPendingBackTomorrowIfNeeded(isSignedIn: true)
            guard vm.phase == .finished, !vm.isPracticeReplay,
                  vm.restoredAccountGame == nil || vm.restoredAccountGame?.boardEntryId == nil,
                  let pack = vm.pack else { return }
            let uid = resolvedAccountUserId
            accountSyncController.restorePendingState(dayPT: pack.id, isSignedIn: true, userId: uid)
            let payload = buildFinishedSyncPayload(pack: pack, source: "device")
            accountSyncController.carryInIfNeeded(payload: payload, isSignedIn: true, userId: uid)
        }
        .task(id: "\(vm.phase == .finished)-\(isSignedIn)-\(vm.backTomorrowSyncState == .failed)") {
            guard vm.phase == .finished,
                  isSignedIn,
                  vm.backTomorrowSyncState == .failed else {
                return
            }
            await monitorBackTomorrowReconnect()
        }
        .task(id: "\(vm.phase == .finished)-\(isSignedIn)-\(accountSyncController.state == .failed)") {
            guard vm.phase == .finished,
                  isSignedIn,
                  accountSyncController.state == .failed else {
                return
            }
            await monitorAccountSyncReconnect15290()
        }
        .task(id: "\(vm.phase == .finished)-\(boardPostError != nil)") {
            guard vm.phase == .finished,
                  boardPostError != nil,
                  let pack = vm.pack else {
                return
            }
            await monitorBoardPostReconnectTrack3(pack: pack)
        }
        .sheet(
            item: $boardNamePromptPurpose,
            onDismiss: {
                if let queued = queuedShareItemAfterNameSheet {
                    queuedShareItemAfterNameSheet = nil
                    pendingShareItem = queued
                }
            }
        ) { purpose in
            boardNameSheet(purpose: purpose)
                .presentationDetents([.medium])
        }
        .sheet(item: $pendingShareItem, onDismiss: {
            let outcome: DailyGameShareOutcome12619 = challengeShareFailed
                ? .failed
                : (vm.hasSentChallengeToday ? .finished : .cancelled)
            if Self.shouldAdvancePostResultAskOnShareDismiss(outcome) {
                vm.advancePostResultAsk(isSignedIn: isSignedIn)
            }
        }) { item in
            DailyGameShareSheet12619(text: item.text, onFailure: {
                challengeShareFailed = true
            }) { completed in
                Self.handleChallengeShareCompletion728(completed: completed, vm: vm)
            }
                .onAppear {
                    AnalyticsService.trackShareOpened(
                        contentType: OutgoingShareContentType14758.game.rawValue,
                        itemId: item.dayPT,
                        method: "native",
                        sourceSection: OutgoingShareSurface14758.game.rawValue
                    )
                }
        }
    }

    private var playTodaysDailyBannerButton: some View {
        Button("Play today’s Daily") {
            if vm.phase == .finished {
                Task { await vm.load() }
            } else {
                confirmLeaveOlderDaily = true
            }
        }
        .fontWeight(.semibold)
        .foregroundStyle(DS.blueReadable)
    }

    /// Top-aligned scrolling page wrapper so shorter reveal/summary phases stay directly
    /// under the navigation title instead of floating mid-screen (`#14709`).
    private func dailyGameScrollPage<Content: View>(@ViewBuilder content: () -> Content) -> some View {
        ScrollView {
            content()
                .padding(DailyChallengeLayout.pagePadding)
                .frame(maxWidth: DailyChallengeLayout.maxContentWidth, alignment: .topLeading)
                .frame(maxWidth: .infinity, alignment: .top)
        }
        .background(DS.surface)
    }

    // MARK: - Header & Steps

    private func headerSection(pack: DailyGamePack12619) -> some View {
        let titleBlock = VStack(alignment: .leading, spacing: 2) {
            Text(DailyGameCopy12619.inlineHeaderTitle)
                .font(.title3.weight(.bold))
                .foregroundStyle(DS.textPrimary)
                .fixedSize(horizontal: false, vertical: true)
            let subtitle = DailyGameCopy12619.editionSubtitle(asOf: pack.asOf)
            if !subtitle.isEmpty {
                Text(subtitle)
                    .font(.caption.weight(.medium))
                    .foregroundStyle(DS.textSecondaryReadable)
                    .fixedSize(horizontal: false, vertical: true)
            }
        }
        return Group {
            if dynamicTypeSize.isAccessibilitySize {
                VStack(alignment: .leading, spacing: 8) {
                    titleBlock
                    if vm.hasPlayedCurrentPacificDay {
                        playedTodayBadgeView
                    }
                }
            } else {
                HStack(alignment: .center, spacing: 10) {
                    titleBlock
                    Spacer()
                    if vm.hasPlayedCurrentPacificDay {
                        playedTodayBadgeView
                    }
                }
            }
        }
    }

    private var playedTodayBadgeView: some View {
        Label(DailyGameCopy12619.playedTodayBadge, systemImage: "checkmark.circle.fill")
            .font(.caption.weight(.bold))
            .foregroundStyle(DS.greenReadable)
            .fixedSize(horizontal: false, vertical: true)
            .padding(.horizontal, 10)
            .padding(.vertical, 6)
            .background(DS.greenReadable.opacity(0.14))
            .clipShape(RoundedRectangle(cornerRadius: dynamicTypeSize.isAccessibilitySize ? 12 : 999, style: .continuous))
    }

    @ViewBuilder
    private func cardProgressMarksRow(
        pack: DailyGamePack12619,
        currentPlayed: Bool,
        stepIndexOverride: Int? = nil
    ) -> some View {
        let perRound = vm.perStepCount
        let total = pack.cards.count
        let activeIndex: Int = {
            if let stepIndexOverride {
                return min(max(0, (stepIndexOverride + 1) * perRound - 1), max(0, total - 1))
            }
            return min(max(0, vm.currentIndex), max(0, total - 1))
        }()
        let stepIdx = stepIndexOverride ?? min(max(0, pack.steps.count - 1), vm.currentStepIndex)
        let stepName = pack.steps.indices.contains(stepIdx) ? pack.steps[stepIdx].name : ""
        let stepLabel = DailyGameCopy12619.overallCardProgressLabel(
            stepName: stepName,
            cardNumber: min(total, activeIndex + 1),
            totalCards: total
        )

        let markSize: CGFloat = dynamicTypeSize.isAccessibilitySize ? 14 : 12
        let dotsRow: (Int, Int) -> AnyView = { start, end in
            AnyView(
                HStack(spacing: 2) {
                    ForEach(start..<end, id: \.self) { idx in
                        let card = pack.cards[idx]
                        let isPlayed = currentPlayed ? idx <= activeIndex : idx < activeIndex
                        let isCurrent = !currentPlayed && idx == activeIndex
                        if isPlayed {
                            let guess = idx < vm.answers.count ? vm.answers[idx] : nil
                            let right = DailyGameScoring12619.isCardMarkRight(card, guess: guess)
                            if right {
                                ZStack {
                                    Circle()
                                        .fill(DS.greenReadable)
                                    Image(systemName: "checkmark")
                                        .font(.system(size: markSize * 0.62, weight: .bold))
                                        .foregroundStyle(Color.white)
                                }
                                .frame(width: markSize, height: markSize)
                                .accessibilityElement(children: .ignore)
                                .accessibilityAddTraits(.isStaticText)
                                .accessibilityLabel(DailyGameCopy12619.cardProgressMarkAccessibilityLabel(cardNumber: idx + 1, state: "right"))
                                .accessibilityIdentifier("dailyGame12619.progressMark.\(idx + 1)")
                            } else {
                                ZStack {
                                    RoundedRectangle(cornerRadius: 3, style: .continuous)
                                        .fill(DS.danger)
                                    Image(systemName: "xmark")
                                        .font(.system(size: markSize * 0.62, weight: .bold))
                                        .foregroundStyle(Color.white)
                                }
                                .frame(width: markSize, height: markSize)
                                .accessibilityElement(children: .ignore)
                                .accessibilityAddTraits(.isStaticText)
                                .accessibilityLabel(DailyGameCopy12619.cardProgressMarkAccessibilityLabel(cardNumber: idx + 1, state: "missed"))
                                .accessibilityIdentifier("dailyGame12619.progressMark.\(idx + 1)")
                            }
                        } else if isCurrent {
                            Circle()
                                .fill(DS.cardBg)
                                .overlay(Circle().stroke(DS.textPrimary, lineWidth: 2))
                                .frame(width: markSize, height: markSize)
                                .accessibilityElement(children: .ignore)
                                .accessibilityAddTraits(.isStaticText)
                                .accessibilityLabel(DailyGameCopy12619.cardProgressMarkAccessibilityLabel(cardNumber: idx + 1, state: "in play"))
                                .accessibilityIdentifier("dailyGame12619.progressMark.\(idx + 1)")
                        } else {
                            Circle()
                                .fill(DS.cardBg)
                                .overlay(Circle().stroke(DS.border, lineWidth: 1))
                                .frame(width: markSize, height: markSize)
                                .accessibilityElement(children: .ignore)
                                .accessibilityAddTraits(.isStaticText)
                                .accessibilityLabel(DailyGameCopy12619.cardProgressMarkAccessibilityLabel(cardNumber: idx + 1, state: "not played yet"))
                                .accessibilityIdentifier("dailyGame12619.progressMark.\(idx + 1)")
                        }
                    }
                }
                .accessibilityElement(children: .contain)
            )
        }
        let horizontalMarks = HStack(alignment: .top, spacing: dynamicTypeSize.isAccessibilitySize ? 10 : 8) {
            ForEach(0..<max(1, pack.steps.count), id: \.self) { groupIdx in
                let start = groupIdx * perRound
                let end = min(total, start + perRound)
                let groupStepName = pack.steps.indices.contains(groupIdx) ? pack.steps[groupIdx].name : ""
                let isCurrentStep = groupIdx == stepIdx
                VStack(alignment: .center, spacing: 3) {
                    if start < end {
                        dotsRow(start, end)
                    }

                    if !groupStepName.isEmpty {
                        Text(groupStepName)
                            .font(.caption2.weight(isCurrentStep ? .bold : .medium))
                            .foregroundStyle(isCurrentStep ? DS.textPrimary : DS.textSecondaryReadable)
                            .fixedSize(horizontal: true, vertical: false)
                            .accessibilityHidden(true)
                    }
                }
            }
        }
        let stackedMarks = VStack(alignment: .leading, spacing: 6) {
            ForEach(0..<max(1, pack.steps.count), id: \.self) { groupIdx in
                let start = groupIdx * perRound
                let end = min(total, start + perRound)
                let groupStepName = pack.steps.indices.contains(groupIdx) ? pack.steps[groupIdx].name : ""
                let isCurrentStep = groupIdx == stepIdx
                HStack(spacing: 8) {
                    if start < end {
                        dotsRow(start, end)
                    }
                    if !groupStepName.isEmpty {
                        Text(groupStepName)
                            .font(.caption2.weight(isCurrentStep ? .bold : .medium))
                            .foregroundStyle(isCurrentStep ? DS.textPrimary : DS.textSecondaryReadable)
                            .fixedSize(horizontal: true, vertical: false)
                            .accessibilityHidden(true)
                    }
                }
            }
        }
        let marksView = ViewThatFits(in: .horizontal) {
            horizontalMarks
            stackedMarks
        }
        .accessibilityElement(children: .contain)
        let labelView = Text(stepLabel)
            .font(.caption.weight(.bold).monospacedDigit())
            .foregroundStyle(DS.textSecondaryReadable)
            .fixedSize(horizontal: false, vertical: true)
            .accessibilityIdentifier("dailyGame12619.progressLabel")

        return Group {
            if dynamicTypeSize.isAccessibilitySize {
                VStack(alignment: .leading, spacing: 6) {
                    marksView
                    labelView
                }
                .frame(maxWidth: .infinity, alignment: .leading)
            } else {
                HStack(spacing: 8) {
                    marksView
                    Spacer(minLength: 4)
                    labelView
                }
            }
        }
        .padding(.horizontal, 12)
        .padding(.vertical, 8)
        .background(DS.cardBg)
        .clipShape(RoundedRectangle(cornerRadius: 14, style: .continuous))
        .overlay(
            RoundedRectangle(cornerRadius: 14, style: .continuous)
                .stroke(DS.border, lineWidth: 1)
        )
        .accessibilityElement(children: .contain)
        .accessibilityIdentifier("dailyGame12619.progressMarks")
    }

    private func card1IntroBanner(betCheckChoice: DailyGameBetCheckChoice12619?, yesPercent: Int? = nil) -> some View {
        VStack(alignment: .leading, spacing: 6) {
            if let choice = betCheckChoice {
                Text(DailyGameCopy12619.betCheckReply(choice, yesPercent: yesPercent))
                    .font(.subheadline.weight(.bold))
                    .foregroundStyle(DS.textPrimary)
                    .fixedSize(horizontal: false, vertical: true)
                    .accessibilityIdentifier("dailyGame12619.betCheck.reply.\(choice.rawValue)")
            }
            HStack(alignment: .top, spacing: 10) {
                PureLuckFaceView716A(pose: .idle, size: 40)
                Text(DailyGameCopy12619.pureLuckCard1Intro)
                    .font(.subheadline.weight(betCheckChoice == nil ? .semibold : .medium))
                    .foregroundStyle(betCheckChoice == nil ? DS.textPrimary : DS.textSecondaryReadable)
                    .fixedSize(horizontal: false, vertical: true)
                    .accessibilityIdentifier("dailyGame12619.pureLuckIntro")
            }
        }
        .padding(.horizontal, 14)
        .padding(.vertical, 10)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(DS.cardBg)
        .clipShape(RoundedRectangle(cornerRadius: 14, style: .continuous))
        .overlay(
            RoundedRectangle(cornerRadius: 14, style: .continuous)
                .stroke(DS.border, lineWidth: 1.5)
        )
    }

    private func stepStrip(pack: DailyGamePack12619) -> some View {
        let steps = Array(pack.steps.enumerated())
        return Group {
            if dynamicTypeSize.isAccessibilitySize {
                VStack(alignment: .leading, spacing: 8) {
                    ForEach(steps, id: \.offset) { idx, info in
                        stepStripTabCard(idx: idx, info: info, pack: pack)
                    }
                }
            } else {
                HStack(alignment: .top, spacing: 8) {
                    ForEach(steps, id: \.offset) { idx, info in
                        stepStripTabCard(idx: idx, info: info, pack: pack)
                    }
                }
                .fixedSize(horizontal: false, vertical: true)
            }
        }
        .accessibilityElement(children: .contain)
        .accessibilityIdentifier("dailyGame12619.stepStrip")
    }

    private func stepStripTabCard(
        idx: Int,
        info: DailyGameStepInfo12619,
        pack: DailyGamePack12619
    ) -> some View {
        let isActive = idx == vm.currentStepIndex
        let done = vm.completedCount(inStep: idx)
        let per = max(1, pack.perRound)
        let isDone = done >= per
        let countText = "\(done)/\(per)"

        return VStack(alignment: .leading, spacing: 3) {
            ViewThatFits(in: .horizontal) {
                HStack(spacing: 4) {
                    Text(info.name)
                        .font(.caption.weight(.bold))
                        .foregroundStyle(DS.textPrimary)
                        .fixedSize(horizontal: true, vertical: false)
                    Spacer(minLength: 2)
                    Text(countText)
                        .font(.caption.weight(.bold).monospacedDigit())
                        .foregroundStyle(isDone ? DS.greenReadable : DS.textSecondaryReadable)
                        .fixedSize(horizontal: true, vertical: false)
                }

                VStack(alignment: .leading, spacing: 1) {
                    Text(info.name)
                        .font(.caption.weight(.bold))
                        .foregroundStyle(DS.textPrimary)
                        .fixedSize(horizontal: false, vertical: true)
                    Text(countText)
                        .font(.caption.weight(.bold).monospacedDigit())
                        .foregroundStyle(isDone ? DS.greenReadable : DS.textSecondaryReadable)
                        .fixedSize(horizontal: true, vertical: false)
                }
            }
            Text(DailyGameCopy12619.stepStripHint(stepIndex: idx, serverHow: info.how))
                .font(.caption2)
                .foregroundStyle(DS.textSecondaryReadable)
                .fixedSize(horizontal: false, vertical: true)
            Spacer(minLength: 0)
        }
        .padding(9)
        .frame(maxWidth: .infinity, maxHeight: dynamicTypeSize.isAccessibilitySize ? nil : .infinity, alignment: .topLeading)
        .background(
            RoundedRectangle(cornerRadius: 12, style: .continuous)
                .fill(isActive ? DS.blueReadable.opacity(0.10) : DS.cardBg)
        )
        .overlay(
            RoundedRectangle(cornerRadius: 12, style: .continuous)
                .stroke(
                    isDone ? DS.greenReadable : (isActive ? DS.blueReadable : DS.border),
                    lineWidth: isActive || isDone ? 1.5 : 1
                )
        )
    }

    // MARK: - In-Play Scoreboard (`#14822` Row A9 / Decision `670: A`)

    private func currentInPlayPureLuckPose(pack: DailyGamePack12619) -> PureLuckPose716A {
        switch vm.phase {
        case .playingCard:
            return .picking
        case .revealedCard(let reveal):
            return pureLuckRevealPose(pack: pack, cardIndex: reveal.cardIndex)
        case .loading, .failed, .betCheckGate, .stepComplete, .finished:
            return .idle
        }
    }

    private func pureLuckRevealPose(pack: DailyGamePack12619, cardIndex: Int) -> PureLuckPose716A {
        guard pack.cards.indices.contains(cardIndex) else { return .idle }
        let card = pack.cards[cardIndex]
        let luckGuess = DailyGameWinChanceA9.coinGuess(pack: pack, index: cardIndex)
        return DailyGameScoring12619.isCardMarkRight(card, guess: luckGuess) ? .right : .wrong
    }

    @ViewBuilder
    private func inPlayScoreboardSection(
        pack: DailyGamePack12619,
        scoreboard: DailyGameInPlayScoreboardA9,
        pureLuckPose: PureLuckPose716A
    ) -> some View {
        VStack(alignment: .leading, spacing: 10) {
            Button {
                showInPlayGraphsCall218.toggle()
            } label: {
                inPlayScoreboardBar(scoreboard, pureLuckPose: pureLuckPose)
            }
            .buttonStyle(.plain)
            .accessibilityHint("Toggles your points and win-chance graphs so far.")

            if showInPlayGraphsCall218 {
                DailyGameResultGraphsViewCall213(
                    pack: pack,
                    playerAnswers: vm.answers,
                    playerName: activeGroupBoardCode.flatMap { activeBoardDisplayNickname(for: $0) }
                        ?? savedBoardNameState
                        ?? groupStore.boardName
                        ?? "You",
                    coinSliders: pack.coinSliders,
                    completedCount: scoreboard.completedCount,
                    groupEntries: activeResultGraphEntries15797(forPackId: pack.id),
                    selfGroupEntryId: resolvedResultGraphSelfEntryId15797(forPackId: pack.id),
                    blockedNicknames: Set(boardReportController.blockedEntries.map(\.key)),
                    groupBoardStatus: loadedOnlyResultGraphBoardStatus16927(forPackId: pack.id)
                )
                .task(id: "\(activeGroupBoardCode ?? "")|\(effectiveGroupDay ?? pack.id)|inPlay") {
                    await loadGroupBoardForGraphsIfNeeded16927(forPackId: pack.id)
                }
            }
        }
    }

    @ViewBuilder
    private func inPlayScoreboardBar(
        _ snapshot: DailyGameInPlayScoreboardA9,
        pureLuckPose: PureLuckPose716A = .picking
    ) -> some View {
        let playerText = Text(DailyGameCopy12619.inPlayPlayerScoreText(snapshot.playerPoints))
            .font(.subheadline.weight(.heavy).monospacedDigit())
            .foregroundStyle(DS.textPrimary)
            .fixedSize(horizontal: false, vertical: true)
            .accessibilityIdentifier("dailyGame.inPlayScoreboard.you")

        let pureLuckText = HStack(spacing: 5) {
            PureLuckFaceView716A(pose: pureLuckPose, size: 22)
            Text(DailyGameCopy12619.inPlayPureLuckScoreText(snapshot.pureLuckPoints))
                .font(.subheadline.weight(.bold).monospacedDigit())
                .foregroundStyle(DS.textSecondaryReadable)
                .fixedSize(horizontal: false, vertical: true)
        }
        .accessibilityElement(children: .combine)
        .accessibilityIdentifier("dailyGame.inPlayScoreboard.pureLuck")

        let chanceBadge = snapshot.winChanceLabel.map { label in
            Text(label)
                .font(.caption.weight(.heavy).monospacedDigit())
                .foregroundStyle(DS.blueReadable)
                .fixedSize(horizontal: false, vertical: true)
                .padding(.horizontal, 10)
                .padding(.vertical, 5)
                .background(DS.blueReadable.opacity(0.12))
                .clipShape(RoundedRectangle(cornerRadius: dynamicTypeSize.isAccessibilitySize ? 12 : 999, style: .continuous))
                .accessibilityIdentifier("dailyGame.inPlayScoreboard.chance")
        }

        Group {
            if dynamicTypeSize.isAccessibilitySize {
                VStack(alignment: .leading, spacing: 6) {
                    playerText
                    pureLuckText
                    if let chanceBadge {
                        chanceBadge
                    }
                }
                .frame(maxWidth: .infinity, alignment: .leading)
            } else {
                ViewThatFits(in: .horizontal) {
                    HStack(spacing: 8) {
                        playerText
                        Text("·")
                            .font(.subheadline.weight(.bold))
                            .foregroundStyle(DS.textSecondaryReadable)
                        pureLuckText
                        Spacer(minLength: 8)
                        if let chanceBadge {
                            chanceBadge
                        }
                    }
                    VStack(alignment: .leading, spacing: 6) {
                        HStack(spacing: 8) {
                            playerText
                            Text("·")
                                .font(.subheadline.weight(.bold))
                                .foregroundStyle(DS.textSecondaryReadable)
                            pureLuckText
                        }
                        if let chanceBadge {
                            chanceBadge
                        }
                    }
                }
                .frame(maxWidth: .infinity, alignment: .leading)
            }
        }
        .padding(.horizontal, 12)
        .padding(.vertical, 10)
        .background(DS.cardBg)
        .clipShape(RoundedRectangle(cornerRadius: 14, style: .continuous))
        .overlay(
            RoundedRectangle(cornerRadius: 14, style: .continuous)
                .stroke(DS.border, lineWidth: 1)
        )
        .accessibilityElement(children: .contain)
        .accessibilityIdentifier("dailyGame.inPlayScoreboard")
    }

    // MARK: - Card In Play

    private func cardPlaySection(card: DailyGameCard12619, pack: DailyGamePack12619) -> some View {
        let stepName = pack.steps.indices.contains(vm.currentStepIndex) ? pack.steps[vm.currentStepIndex].name : ""
        let topicChip = Text(card.topic)
            .font(.caption.weight(.bold))
            .foregroundStyle(DS.greenReadable)
            .fixedSize(horizontal: false, vertical: true)
            .padding(.horizontal, 10)
            .padding(.vertical, 5)
            .background(DS.greenReadable.opacity(0.12))
            .clipShape(RoundedRectangle(cornerRadius: dynamicTypeSize.isAccessibilitySize ? 12 : 999, style: .continuous))

        let isCompactMultiLeader = !dynamicTypeSize.isAccessibilitySize
            && card.kind == .leader
            && card.tapOptions.count > 2
        return VStack(alignment: .leading, spacing: dynamicTypeSize.isAccessibilitySize ? 12 : (isCompactMultiLeader ? 6 : 10)) {
            if dynamicTypeSize.isAccessibilitySize {
                VStack(alignment: .leading, spacing: 6) {
                    topicChip
                    Text(stepName)
                        .font(.caption.weight(.semibold))
                        .foregroundStyle(DS.textSecondaryReadable)
                }
            } else {
                HStack {
                    topicChip
                    Spacer()
                    Text(stepName)
                        .font(.caption.weight(.semibold))
                        .foregroundStyle(DS.textSecondaryReadable)
                }
            }

            emojiStage(card: card)

            Text(card.prompt)
                .font(.title3.weight(.bold))
                .foregroundStyle(DS.textPrimary)
                .fixedSize(horizontal: false, vertical: true)
                .accessibilityIdentifier("dailyGame12619.cardPrompt")

            if let sub = card.sub, !sub.isEmpty {
                Text(sub)
                    .font(.subheadline)
                    .foregroundStyle(DS.textSecondaryReadable)
                    .fixedSize(horizontal: false, vertical: true)
            }

            if !card.context.isEmpty {
                Text(card.context)
                    .font(.footnote)
                    .foregroundStyle(DS.textSecondaryReadable)
                    .fixedSize(horizontal: false, vertical: true)
                    .accessibilityIdentifier("dailyGame12619.cardContext")
            }

            answerControls(card: card)
        }
        .padding(.horizontal, dynamicTypeSize.isAccessibilitySize ? 14 : 12)
        .padding(.vertical, dynamicTypeSize.isAccessibilitySize ? 14 : (isCompactMultiLeader ? 10 : 12))
        .background(DS.cardBg)
        .clipShape(RoundedRectangle(cornerRadius: 18, style: .continuous))
        .overlay(
            RoundedRectangle(cornerRadius: 18, style: .continuous)
                .stroke(DS.border, lineWidth: 1.5)
        )
    }

    private var lockInButton12619: some View {
        Button {
            vm.lockInCurrentAnswer()
        } label: {
            Text(DailyGameCopy12619.lockInButton)
                .font(.headline)
                .foregroundStyle(vm.canLockInDraft ? DS.textOnAccent : DS.textSecondaryReadable)
                .frame(maxWidth: .infinity)
                .padding(.vertical, 13)
                .background(vm.canLockInDraft ? DS.blueReadable : DS.trackBg)
                .clipShape(RoundedRectangle(cornerRadius: 14, style: .continuous))
                .overlay(
                    RoundedRectangle(cornerRadius: 14, style: .continuous)
                        .stroke(vm.canLockInDraft ? DS.blueReadable : DS.border, lineWidth: 1.2)
                )
        }
        .buttonStyle(DailyGameLockInButtonStyle())
        .disabled(!vm.canLockInDraft)
        .accessibilityIdentifier("dailyGame.lockIn")
    }

    private func emojiStage(card: DailyGameCard12619) -> some View {
        let compactMultiOptionLeader = !dynamicTypeSize.isAccessibilitySize
            && card.kind == .leader
            && card.tapOptions.count > 2
        return HStack(spacing: 18) {
            if card.extras.indices.contains(0) {
                Text(card.extras[0]).font(dynamicTypeSize.isAccessibilitySize ? .title2 : (compactMultiOptionLeader ? .body : .title3))
            }
            Text(card.emoji).font(.system(size: dynamicTypeSize.isAccessibilitySize ? 38 : (compactMultiOptionLeader ? 20 : 30)))
            if card.extras.indices.contains(1) {
                Text(card.extras[1]).font(dynamicTypeSize.isAccessibilitySize ? .title2 : (compactMultiOptionLeader ? .body : .title3))
            }
        }
        .frame(maxWidth: .infinity)
        .frame(height: dynamicTypeSize.isAccessibilitySize ? 76 : (compactMultiOptionLeader ? 28 : 48))
        .background(DS.trackBg)
        .clipShape(RoundedRectangle(cornerRadius: 14, style: .continuous))
        .accessibilityHidden(true)
    }

    @ViewBuilder
    private func answerControls(card: DailyGameCard12619) -> some View {
        switch card.kind {
        case .side:
            VStack(alignment: .leading, spacing: 8) {
                Text(DailyGameCopy12619.sideQuestionHint)
                    .font(.caption.weight(.medium))
                    .foregroundStyle(DS.textSecondaryReadable)
                if dynamicTypeSize.isAccessibilitySize {
                    VStack(spacing: 10) {
                        choiceButton(title: DailyGameCopy12619.sideBelowLabel, index: 0)
                        choiceButton(title: DailyGameCopy12619.sideAboveLabel, index: 1)
                    }
                } else {
                    HStack(spacing: 10) {
                        choiceButton(title: DailyGameCopy12619.sideBelowLabel, index: 0)
                        choiceButton(title: DailyGameCopy12619.sideAboveLabel, index: 1)
                    }
                }
            }

        case .versus:
            VStack(alignment: .leading, spacing: 8) {
                Text(DailyGameCopy12619.versusQuestionHint)
                    .font(.caption.weight(.medium))
                    .foregroundStyle(DS.textSecondaryReadable)
                ForEach(Array(card.tapOptions.enumerated()), id: \.offset) { idx, opt in
                    choiceRowButton(
                        title: "\(opt.emoji ?? "") \(opt.label)".trimmingCharacters(in: .whitespaces),
                        index: idx
                    )
                }
            }

        case .four:
            VStack(alignment: .leading, spacing: 8) {
                Text(DailyGameCopy12619.fourQuestionHint)
                    .font(.caption.weight(.medium))
                    .foregroundStyle(DS.textSecondaryReadable)
                let columns = dynamicTypeSize.isAccessibilitySize
                    ? [GridItem(.flexible())]
                    : [GridItem(.flexible()), GridItem(.flexible())]
                LazyVGrid(columns: columns, spacing: 10) {
                    ForEach(Array(card.percentOptions.enumerated()), id: \.offset) { idx, pct in
                        choiceButton(title: "\(pct)%", index: idx)
                    }
                }
            }

        case .leader:
            let hasMoreThanTwo = card.tapOptions.count > 2
            let compactMulti = hasMoreThanTwo && !dynamicTypeSize.isAccessibilitySize
            VStack(alignment: .leading, spacing: compactMulti ? 5 : 8) {
                if hasMoreThanTwo {
                    if dynamicTypeSize.isAccessibilitySize {
                        VStack(alignment: .leading, spacing: 2) {
                            Text(DailyGameCopy12619.leaderQuestionHint)
                                .font(.caption.weight(.medium))
                                .foregroundStyle(DS.textSecondaryReadable)
                                .fixedSize(horizontal: false, vertical: true)
                            Text(DailyGameCopy12619.leaderOptionsCountLabel(card.tapOptions.count))
                                .font(.caption.weight(.bold))
                                .foregroundStyle(DS.blueReadable)
                                .fixedSize(horizontal: false, vertical: true)
                                .accessibilityIdentifier("dailyGame12619.leaderOptionsCount")
                        }
                    } else {
                        HStack(alignment: .firstTextBaseline, spacing: 8) {
                            Text(DailyGameCopy12619.leaderQuestionHint)
                                .font(.caption.weight(.medium))
                                .foregroundStyle(DS.textSecondaryReadable)
                            Spacer(minLength: 4)
                            Text(DailyGameCopy12619.leaderOptionsCountLabel(card.tapOptions.count))
                                .font(.caption.weight(.bold))
                                .foregroundStyle(DS.blueReadable)
                                .accessibilityIdentifier("dailyGame12619.leaderOptionsCount")
                        }
                    }
                } else {
                    Text(DailyGameCopy12619.leaderQuestionHint)
                        .font(.caption.weight(.medium))
                        .foregroundStyle(DS.textSecondaryReadable)
                }
                ForEach(Array(card.tapOptions.enumerated()), id: \.offset) { idx, opt in
                    choiceRowButton(
                        title: "\(opt.emoji ?? "") \(opt.label)".trimmingCharacters(in: .whitespaces),
                        index: idx,
                        compact: compactMulti
                    )
                }
            }

        case .chance:
            let current = vm.draftGuess ?? 50
            VStack(alignment: .leading, spacing: 10) {
                if let given = card.given {
                    Text(given.text)
                        .font(.caption.weight(.semibold))
                        .foregroundStyle(DS.textSecondaryReadable)
                        .padding(8)
                        .frame(maxWidth: .infinity, alignment: .leading)
                        .background(DS.trackBg)
                        .clipShape(RoundedRectangle(cornerRadius: 10, style: .continuous))
                }
                if dynamicTypeSize.isAccessibilitySize {
                    VStack(alignment: .leading, spacing: 4) {
                        Text(DailyGameCopy12619.chanceSliderHint)
                            .font(.caption.weight(.medium))
                            .foregroundStyle(DS.textSecondaryReadable)
                            .fixedSize(horizontal: false, vertical: true)
                        Text("\(current)%")
                            .font(.title2.weight(.heavy).monospacedDigit())
                            .foregroundStyle(DS.blueReadable)
                    }
                } else {
                    HStack {
                        Text(DailyGameCopy12619.chanceSliderHint)
                            .font(.caption.weight(.medium))
                            .foregroundStyle(DS.textSecondaryReadable)
                        Spacer()
                        Text("\(current)%")
                            .font(.title2.weight(.heavy).monospacedDigit())
                            .foregroundStyle(DS.blueReadable)
                    }
                }
                PercentSliderStepRow15315(
                    value: current,
                    range: 0...100,
                    sliderLabel: DailyGameCopy12619.chanceSliderHint,
                    sliderIdentifier: "dailyGame12619.chanceSlider",
                    stepDownIdentifier: "dailyGame12619.chanceSlider.stepDown",
                    stepUpIdentifier: "dailyGame12619.chanceSlider.stepUp",
                    onChange: { vm.updateSliderGuess($0) }
                )
            }

        case .count:
            let upper = max(1, card.maxCount ?? 10)
            let current = vm.draftGuess ?? (upper / 2)
            VStack(alignment: .leading, spacing: 10) {
                HStack {
                    Text(DailyGameCopy12619.countSliderHint)
                        .font(.caption.weight(.medium))
                        .foregroundStyle(DS.textSecondaryReadable)
                    Spacer()
                    Text("\(current) \(card.noun ?? "")".trimmingCharacters(in: .whitespaces))
                        .font(.title3.weight(.heavy).monospacedDigit())
                        .foregroundStyle(DS.blueReadable)
                }
                PercentSliderStepRow15315(
                    value: current,
                    range: 0...upper,
                    sliderLabel: DailyGameCopy12619.countSliderHint,
                    sliderIdentifier: "dailyGame12619.countSlider",
                    stepDownIdentifier: "dailyGame12619.countSlider.stepDown",
                    stepUpIdentifier: "dailyGame12619.countSlider.stepUp",
                    onChange: { vm.updateSliderGuess($0) }
                )
            }

        case .duo:
            let encoded = vm.draftGuess ?? (50 * DailyGameScoring12619.duoBase + 50)
            let first = encoded / DailyGameScoring12619.duoBase
            let second = encoded % DailyGameScoring12619.duoBase
            VStack(alignment: .leading, spacing: 10) {
                if card.parts.indices.contains(0) {
                    Text("\(card.parts[0].label): \(first)%")
                        .font(.subheadline.weight(.bold).monospacedDigit())
                    PercentSliderStepRow15315(
                        value: first,
                        range: 0...100,
                        sliderLabel: card.parts[0].label,
                        stepSubjectLabel: card.parts[0].label,
                        sliderIdentifier: "dailyGame12619.duoSlider.0",
                        stepDownIdentifier: "dailyGame12619.duoSlider.0.stepDown",
                        stepUpIdentifier: "dailyGame12619.duoSlider.0.stepUp",
                        onChange: { vm.updateSliderGuess($0 * DailyGameScoring12619.duoBase + second) }
                    )
                }
                if card.parts.indices.contains(1) {
                    Text("\(card.parts[1].label): \(second)%")
                        .font(.subheadline.weight(.bold).monospacedDigit())
                    PercentSliderStepRow15315(
                        value: second,
                        range: 0...100,
                        sliderLabel: card.parts[1].label,
                        stepSubjectLabel: card.parts[1].label,
                        sliderIdentifier: "dailyGame12619.duoSlider.1",
                        stepDownIdentifier: "dailyGame12619.duoSlider.1.stepDown",
                        stepUpIdentifier: "dailyGame12619.duoSlider.1.stepUp",
                        onChange: { vm.updateSliderGuess(first * DailyGameScoring12619.duoBase + $0) }
                    )
                }
            }
        }
    }

    private func choiceButton(title: String, index: Int) -> some View {
        let selected = vm.draftGuess == index
        return Button {
            vm.selectTapOption(index)
        } label: {
            Text(title)
                .font(.subheadline.weight(.bold))
                .foregroundStyle(selected ? DS.textOnAccent : DS.textPrimary)
                .multilineTextAlignment(.center)
                .fixedSize(horizontal: false, vertical: true)
                .frame(maxWidth: .infinity)
                .padding(.vertical, 13)
                .padding(.horizontal, 10)
                .background(selected ? DS.blueReadable : DS.trackBg)
                .clipShape(RoundedRectangle(cornerRadius: 12, style: .continuous))
                .overlay(
                    RoundedRectangle(cornerRadius: 12, style: .continuous)
                        .stroke(selected ? DS.blueReadable : DS.border, lineWidth: 1.2)
                )
        }
        .buttonStyle(.plain)
    }

    private func choiceRowButton(title: String, index: Int, compact: Bool = false) -> some View {
        let selected = vm.draftGuess == index
        return Button {
            vm.selectTapOption(index)
        } label: {
            HStack {
                Text(title)
                    .font(.subheadline.weight(.semibold))
                    .foregroundStyle(selected ? DS.textOnAccent : DS.textPrimary)
                    .multilineTextAlignment(.leading)
                Spacer()
                if selected {
                    Image(systemName: "checkmark.circle.fill")
                        .foregroundStyle(DS.textOnAccent)
                }
            }
            .padding(.horizontal, 12)
            .padding(.vertical, compact ? 9 : 12)
            .frame(maxWidth: .infinity, alignment: .leading)
            .background(selected ? DS.blueReadable : DS.trackBg)
            .clipShape(RoundedRectangle(cornerRadius: 12, style: .continuous))
            .overlay(
                RoundedRectangle(cornerRadius: 12, style: .continuous)
                    .stroke(selected ? DS.blueReadable : DS.border, lineWidth: 1.2)
            )
        }
        .buttonStyle(.plain)
    }

    // MARK: - Card Reveal

    private func cardRevealSection(
        card: DailyGameCard12619,
        pack: DailyGamePack12619,
        reveal: DailyGameViewModel12619.CardReveal
    ) -> some View {
        let full = DailyGameScoring12619.fullPoints(card)
        let isExact = reveal.points == full
        let isRight = DailyGameScoring12619.isCardMarkRight(card, guess: reveal.guess)
        let hasRows = !card.tapOptions.isEmpty
        let rightOptionIndex: Int? = hasRows ? DailyGameScoring12619.fullGuess(card) : nil
        let isLastCard = reveal.cardIndex + 1 >= pack.cards.count
        let isStepEnd = (reveal.cardIndex + 1) % vm.perStepCount == 0
        let currentStepName = pack.steps.indices.contains(vm.currentStepIndex) ? pack.steps[vm.currentStepIndex].name : ""
        let buttonTitle: String = {
            if vm.isOnLaterStandaloneFriendCard15273 { return "Play today's Daily" }
            if isLastCard { return DailyGameCopy12619.seeFinalRecapButton(isTodaysDaily: vm.isShowingTodaysDaily) }
            if isStepEnd { return DailyGameCopy12619.seeStepSummaryButton(stepName: currentStepName) }
            return DailyGameCopy12619.nextCardButton
        }()
        let verdictHeading: String? = isExact ? DailyGameCopy12619.correctHeading : nil
        let missDistance = reveal.guess.map { DailyGameScoring12619.missFor(card, guess: $0) }
        let pointsString = DailyGameCopy12619.revealScoreLine(
            points: reveal.points,
            miss: missDistance,
            isChance: card.kind == .chance,
            isExact: isExact
        )

        return VStack(alignment: .leading, spacing: 12) {
            if reveal.timedOut {
                Text(DailyGameCopy12619.clockTimedOutBanner)
                    .font(.caption.weight(.bold))
                    .foregroundStyle(DS.amber)
                    .padding(.horizontal, 10)
                    .padding(.vertical, 5)
                    .background(DS.amber.opacity(0.14))
                    .clipShape(Capsule())
            }

            if !card.prompt.isEmpty {
                Text(card.prompt)
                    .font(.subheadline.weight(.bold))
                    .foregroundStyle(DS.textPrimary)
                    .fixedSize(horizontal: false, vertical: true)
                    .accessibilityIdentifier("dailyGame12619.revealPrompt")
            }

            let verdictCircle = ZStack {
                Circle()
                    .fill(isRight ? DS.greenReadable : DS.danger)
                Image(systemName: isRight ? "checkmark" : "xmark")
                    .font(.system(size: revealVerdictMarkSize * 0.52, weight: .heavy))
                    .foregroundStyle(.white)
            }
            .frame(width: revealVerdictMarkSize, height: revealVerdictMarkSize)
            .accessibilityElement(children: .ignore)
            .accessibilityLabel(isRight ? "Right" : "Not right")
            .accessibilityIdentifier(
                isRight
                    ? "dailyGame12619.revealVerdictMark.right"
                    : "dailyGame12619.revealVerdictMark.wrong"
            )

            let verdictPointsText = Text(pointsString)
                .font(.title2.weight(.heavy).monospacedDigit())
                .foregroundStyle(isRight ? DS.greenReadable : DS.textPrimary)
                .fixedSize(horizontal: false, vertical: true)

            ViewThatFits(in: .horizontal) {
                HStack(alignment: .center, spacing: 8) {
                    verdictCircle
                    if let verdictHeading {
                        Text(verdictHeading)
                            .font(.title2.weight(.bold))
                            .foregroundStyle(DS.textPrimary)
                            .lineLimit(1)
                    }
                    Spacer(minLength: 6)
                    Text(pointsString)
                        .font(.title2.weight(.heavy).monospacedDigit())
                        .foregroundStyle(isRight ? DS.greenReadable : DS.textPrimary)
                        .lineLimit(1)
                }

                VStack(alignment: .leading, spacing: 6) {
                    HStack(alignment: .center, spacing: 8) {
                        verdictCircle
                        if let verdictHeading {
                            Text(verdictHeading)
                                .font(.title2.weight(.bold))
                                .foregroundStyle(DS.textPrimary)
                                .fixedSize(horizontal: false, vertical: true)
                        }
                    }
                    verdictPointsText
                }
            }

            if !hasRows {
                Text(DailyGameCopy12619.worldAnswerSummary(DailyGameScoring12619.answerSummaryText(for: card)))
                    .font(.headline.weight(.bold))
                    .foregroundStyle(DS.textPrimary)
                    .fixedSize(horizontal: false, vertical: true)

                Text(DailyGameCopy12619.yourPickSummary(DailyGameScoring12619.guessSummaryText(for: card, guess: reveal.guess)))
                    .font(.subheadline.weight(.medium))
                    .foregroundStyle(DS.textSecondaryReadable)
                    .fixedSize(horizontal: false, vertical: true)
            }

            let luckPose = pureLuckRevealPose(pack: pack, cardIndex: reveal.cardIndex)
            let luckGuess = DailyGameWinChanceA9.coinGuess(pack: pack, index: reveal.cardIndex)

            if hasRows {
                VStack(spacing: 6) {
                    ForEach(Array(card.tapOptions.enumerated()), id: \.offset) { idx, opt in
                        let isRightRow = rightOptionIndex == idx
                        let isPlayerRow = reveal.guess == idx
                        let isPureLuckRow = luckGuess == idx
                        let rowLabel = "\(opt.emoji ?? "") \(opt.label)".trimmingCharacters(in: .whitespaces)

                        let rightMarkView = ZStack {
                            Circle()
                                .fill(DS.greenReadable)
                            Image(systemName: "checkmark")
                                .font(.system(size: revealRowMarkSize * 0.52, weight: .heavy))
                                .foregroundStyle(.white)
                        }
                        .frame(width: revealRowMarkSize, height: revealRowMarkSize)
                        .accessibilityElement(children: .ignore)
                        .accessibilityLabel("Right answer")
                        .accessibilityIdentifier("dailyGame12619.revealRowRight")

                        let youChipView = Text("You")
                            .font(.caption2.weight(.bold))
                            .foregroundStyle(DS.textPrimary)
                            .fixedSize(horizontal: true, vertical: false)
                            .padding(.horizontal, 7)
                            .padding(.vertical, 3)
                            .background(DS.cardBg)
                            .clipShape(Capsule())
                            .overlay(Capsule().stroke(DS.textPrimary, lineWidth: 1))
                            .accessibilityIdentifier("dailyGame12619.revealOptionYouChip")

                        let pureLuckChipView = HStack(spacing: 4) {
                            PureLuckFaceView716A(pose: luckPose, size: 24)
                            Text(DailyGameCopy12619.inPlayPureLuckLabel)
                                .font(.caption2.weight(.bold))
                                .foregroundStyle(DS.textSecondaryReadable)
                                .fixedSize(horizontal: true, vertical: false)
                        }
                        .padding(.horizontal, 7)
                        .padding(.vertical, 3)
                        .background(DS.cardBg)
                        .clipShape(Capsule())
                        .overlay(Capsule().stroke(DS.border, lineWidth: 1))
                        .accessibilityElement(children: .combine)
                        .accessibilityIdentifier("dailyGame12619.revealOptionPureLuckChip")
                        let percentText = Text("\(opt.percent)%")
                            .font(.caption.weight(.bold).monospacedDigit())
                            .foregroundStyle(DS.textPrimary)
                            .fixedSize(horizontal: true, vertical: false)

                        let trailingBadges = ViewThatFits(in: .horizontal) {
                            HStack(spacing: 6) {
                                if isPlayerRow {
                                    youChipView
                                }
                                if isPureLuckRow {
                                    pureLuckChipView
                                }
                                percentText
                            }

                            VStack(alignment: .trailing, spacing: 4) {
                                HStack(spacing: 6) {
                                    if isPlayerRow {
                                        youChipView
                                    }
                                    percentText
                                }
                                if isPureLuckRow {
                                    pureLuckChipView
                                }
                            }
                        }

                        ViewThatFits(in: .horizontal) {
                            HStack(spacing: 6) {
                                if isRightRow {
                                    rightMarkView
                                }
                                Text(rowLabel)
                                    .font(.caption.weight(isRightRow ? .bold : .medium))
                                    .foregroundStyle(DS.textPrimary)
                                    .lineLimit(2)
                                Spacer(minLength: 4)
                                trailingBadges
                            }

                            VStack(alignment: .leading, spacing: 6) {
                                HStack(alignment: .top, spacing: 6) {
                                    if isRightRow {
                                        rightMarkView
                                    }
                                    Text(rowLabel)
                                        .font(.caption.weight(isRightRow ? .bold : .medium))
                                        .foregroundStyle(DS.textPrimary)
                                        .fixedSize(horizontal: false, vertical: true)
                                }
                                HStack(spacing: 6) {
                                    Spacer(minLength: 0)
                                    trailingBadges
                                }
                            }
                        }
                        .padding(8)
                        .background(DS.trackBg)
                        .clipShape(RoundedRectangle(cornerRadius: 8, style: .continuous))
                        .overlay(
                            RoundedRectangle(cornerRadius: 8, style: .continuous)
                                .stroke(isRightRow ? DS.textPrimary : DS.border, lineWidth: isRightRow ? 2 : 1)
                        )
                    }
                }
            }

            if let roast = roastLine(for: card, guess: reveal.guess) {
                Text(roast)
                    .font(.subheadline.weight(.medium))
                    .foregroundStyle(DS.textPrimary)
                    .padding(10)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .background(DS.blueReadable.opacity(0.08))
                    .clipShape(RoundedRectangle(cornerRadius: 10, style: .continuous))
            }

            if !card.context.isEmpty {
                Text(card.context)
                    .font(.footnote)
                    .foregroundStyle(DS.textSecondaryReadable)
                    .fixedSize(horizontal: false, vertical: true)
                    .accessibilityIdentifier("dailyGame12619.cardContext")
            }

            if card.tapOptions.isEmpty {
                let coinSummary = DailyGameScoring12619.guessSummaryText(for: card, guess: luckGuess)
                HStack(alignment: .center, spacing: 6) {
                    PureLuckFaceView716A(pose: luckPose, size: 24)
                    Text(luckGuess == reveal.guess
                         ? DailyGameCopy12619.coinSamePick
                         : "\(DailyGameCopy12619.coinCompareTitle): \(coinSummary)")
                        .font(.caption.weight(.medium))
                        .foregroundStyle(DS.textSecondaryReadable)
                        .fixedSize(horizontal: false, vertical: true)
                }
            }

            if let friendLink = displayedFriendCardLink15273 ?? friendCardLink15273,
               let myGuess = reveal.guess,
               friendLink.day == (vm.edition?.day ?? pack.id),
               friendLink.cardIndex == vm.currentIndex,
               DailyGameCallHighlights.isSingleCardShareSupported(card: card, cardIndex: vm.currentIndex),
               DailyGameScoring12619.isValidGuess(card, guess: friendLink.ask) {
                let friendSummary = DailyGameScoring12619.guessSummaryText(for: card, guess: friendLink.ask)
                let compareLine = DailyFriendCardLink15273.comparePicks(
                    mine: myGuess,
                    friend: friendLink.ask,
                    right: DailyGameScoring12619.fullGuess(card),
                    isTap: DailyGameScoring12619.isTap(card)
                )
                Text("Friend said \(friendSummary). \(compareLine)")
                    .font(.caption.weight(.semibold))
                    .foregroundStyle(DS.blueReadable)
                    .fixedSize(horizontal: false, vertical: true)
                    .padding(.horizontal, 10)
                    .padding(.vertical, 6)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .background(DS.surface)
                    .clipShape(RoundedRectangle(cornerRadius: 10, style: .continuous))
                    .accessibilityIdentifier("dailyGame12619.friendCardComparison")
                    .onAppear {
                        if displayedFriendCardLink15273 != friendLink {
                            displayedFriendCardLink15273 = friendLink
                        }
                        onConsumeFriendCardLink15273?(friendLink)
                    }
            }

            if vm.canAdvanceCurrentReveal {
                Button {
                    vm.advanceAfterReveal()
                } label: {
                    Text(buttonTitle)
                        .font(.headline)
                        .foregroundStyle(DS.textOnAccent)
                        .frame(maxWidth: .infinity)
                        .padding(.vertical, 13)
                        .background(DS.blueReadable)
                        .clipShape(RoundedRectangle(cornerRadius: 14, style: .continuous))
                }
                .buttonStyle(.plain)
                .accessibilityIdentifier("dailyGame.nextAfterReveal")
            }

            DailyGameCardRatingBar15018(
                controller: cardRatingController,
                day: vm.edition?.day ?? pack.id,
                cardId: card.id
            )
        }
        .padding(14)
        .background(DS.cardBg)
        .clipShape(RoundedRectangle(cornerRadius: 18, style: .continuous))
        .overlay(
            RoundedRectangle(cornerRadius: 18, style: .continuous)
                .stroke(DS.border, lineWidth: 1.5)
        )
    }

    @ViewBuilder
    private func betCheckCard(choice: DailyGameBetCheckChoice12619?) -> some View {
        VStack(alignment: .leading, spacing: 14) {
            (
                Text(DailyGameCopy12619.betCheckPromptLead)
                    + Text(DailyGameCopy12619.betCheckPromptBoldWord).bold()
                    + Text(DailyGameCopy12619.betCheckPromptTail)
            )
            .font(.title3)
            .foregroundStyle(DS.textPrimary)
            .fixedSize(horizontal: false, vertical: true)

            Group {
                if dynamicTypeSize.isAccessibilitySize {
                    VStack(spacing: 8) {
                        betCheckButtons
                    }
                } else {
                    HStack(spacing: 10) {
                        betCheckButtons
                    }
                }
            }
        }
        .padding(16)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(DS.cardBg)
        .clipShape(RoundedRectangle(cornerRadius: 18, style: .continuous))
        .overlay(
            RoundedRectangle(cornerRadius: 18, style: .continuous)
                .stroke(DS.border, lineWidth: 1.5)
        )
        .accessibilityIdentifier("dailyGame12619.betCheckCard")
    }

    @ViewBuilder
    private var betCheckButtons: some View {
        ForEach(DailyGameBetCheckChoice12619.allCases) { option in
            Button {
                vm.selectBetCheck(option)
            } label: {
                Text(DailyGameCopy12619.betCheckOptionLabel(option))
                    .font(.subheadline.weight(.semibold))
                    .frame(maxWidth: .infinity)
                    .padding(.vertical, 10)
                    .padding(.horizontal, 12)
                    .foregroundStyle(DS.textPrimary)
                    .background(
                        RoundedRectangle(cornerRadius: 12, style: .continuous)
                            .fill(DS.cardBg)
                    )
                    .overlay(
                        RoundedRectangle(cornerRadius: 12, style: .continuous)
                            .stroke(DS.border, lineWidth: 1)
                    )
            }
            .buttonStyle(.plain)
            .accessibilityIdentifier("dailyGame12619.betCheck.\(option.rawValue)")
        }
    }

    private func roastLine(for card: DailyGameCard12619, guess: Int?) -> String? {
        let localName = savedBoardNameState ?? groupStore.boardName
        let localClean = DailyGameChallengeLink639A.cleanNickname(localName) ?? "You"
        var localGuesses = vm.answers
        if vm.currentIndex >= 0 {
            if vm.currentIndex < localGuesses.count {
                localGuesses[vm.currentIndex] = guess
            } else {
                while localGuesses.count < vm.currentIndex {
                    localGuesses.append(nil)
                }
                localGuesses.append(guess)
            }
        }
        let selfGroupEntryId = currentPlayerGroupEntryId()
        var players: [DailyGameRoastPlayer14803] = []
        if case .loaded(let board) = groupBoardVM.state, !board.entries.isEmpty {
            let visibleEntries = boardReportController.visibleGroupEntries(
                from: board.entries,
                day: board.day,
                currentPlayerEntryId: selfGroupEntryId,
                currentPlayerNickname: localClean
            )
            for entry in visibleEntries where !entry.answers.isEmpty {
                let entryClean = DailyGameChallengeLink639A.cleanNickname(entry.nickname) ?? "You"
                if let selfGroupEntryId {
                    if entry.entryId != selfGroupEntryId {
                        players.append(DailyGameRoastPlayer14803(name: entryClean, guesses: entry.answers))
                    }
                } else if entryClean.caseInsensitiveCompare(localClean) != .orderedSame {
                    players.append(DailyGameRoastPlayer14803(name: entryClean, guesses: entry.answers))
                }
            }
        }
        players.insert(DailyGameRoastPlayer14803(name: localClean, guesses: localGuesses), at: 0)
        if let pack = vm.pack, pack.cards.indices.contains(vm.currentIndex) {
            let coinGuesses = players.count <= 2 ? DailyGameRoast14803.coinGuesses(for: pack) : nil
            let history = DailyGameRoast14803.roastHistory(
                pack: pack,
                upTo: vm.currentIndex,
                players: players,
                coinGuesses: coinGuesses
            )
            return history.indices.contains(vm.currentIndex) ? history[vm.currentIndex]?.text : nil
        }
        return DailyGameRoast14803.renderLine(
            for: card,
            cardIndex: vm.currentIndex,
            guess: guess,
            playerName: localName
        )
    }

    // MARK: - Step Complete (`702: A`, Call 206)

    private func stepCompleteSection(pack: DailyGamePack12619, stepIndex: Int) -> some View {
        let stepName = pack.steps.indices.contains(stepIndex) ? pack.steps[stepIndex].name : ""
        let parts = DailyGameScoring12619.stepScoreParts(pack: pack, stepIndex: stepIndex, answers: vm.answers)
        let completedCards = min(pack.cards.count, (stepIndex + 1) * vm.perStepCount)
        let cardsLeft = max(0, pack.cards.count - completedCards)
        let headline = DailyGameCopy12619.stepCompleteShortHeadline(
            stepName: stepName,
            scoreText: parts.scoreText,
            cardsLeft: cardsLeft
        )
        let totals = vm.runningTotals(upTo: completedCards)
        let nextStep = pack.steps.indices.contains(stepIndex + 1) ? pack.steps[stepIndex + 1] : nil

        return VStack(alignment: .leading, spacing: 14) {
            Text(headline)
                .font(.title2.weight(.bold))
                .foregroundStyle(DS.textPrimary)
                .fixedSize(horizontal: false, vertical: true)
                .accessibilityIdentifier("dailyGame12619.stepComplete.headline")

            Text(DailyGameCopy12619.stepRunningTotalsLine(yourTotal: totals.yourTotal, pureLuckTotal: totals.pureLuckTotal))
                .font(.subheadline.weight(.semibold).monospacedDigit())
                .foregroundStyle(DS.textPrimary)
                .fixedSize(horizontal: false, vertical: true)
                .accessibilityIdentifier("dailyGame12619.stepComplete.runningTotals")

            if let stepComparison = vm.cardByCardComparison(upTo: completedCards) {
                Text(
                    DailyGameCopy12619.cardByCardSummaryLine(
                        playerBetter: stepComparison.playerBetter,
                        pureLuckBetter: stepComparison.coinBetter,
                        level: stepComparison.level
                    )
                )
                .font(.subheadline.weight(.medium).monospacedDigit())
                .foregroundStyle(DS.textPrimary)
                .fixedSize(horizontal: false, vertical: true)
                .accessibilityIdentifier("dailyGame12619.stepComplete.cardByCard")
            }

            if stepIndex == 1,
               completedCards == DailyGameCrowd15273.cardCount,
               let rightFirstTen = DailyGameCrowd15273.rightOfFirstTen(pack: pack, answers: vm.answers) {
                let activeCrowd = (crowdDay15273 == pack.id) ? crowd15273 : nil
                let activeBots = (botsDay15273 == pack.id) ? bots15273 : []
                if let crowd = activeCrowd {
                    DailyGameCrowdCard15273(
                        right: rightFirstTen,
                        totalCards: pack.cards.count,
                        crowd: crowd,
                        bots: activeBots
                    )
                }
                Color.clear
                    .frame(width: 0, height: 0)
                    .accessibilityHidden(true)
                    .task(id: "\(pack.id)|crowd15273|\(rightFirstTen)") {
                        let requestedDay = pack.id
                        resetRivalsIfDayChanged15273(to: requestedDay)
                        let skipPreloadedCrowd = preloadedCrowd15273 && preloadedDay15273 == requestedDay
                        if !skipPreloadedCrowd {
                            let loadedCrowd = await rivalsService15273.fetchCrowd(day: requestedDay)
                            if !Task.isCancelled, vm.pack?.id == requestedDay {
                                crowd15273 = loadedCrowd
                                crowdDay15273 = requestedDay
                            }
                        }
                        let skipPreloadedBots = preloadedBots15273 && preloadedDay15273 == requestedDay
                        if !skipPreloadedBots && (botsDay15273 != requestedDay || bots15273.isEmpty) {
                            let loadedBots = await rivalsService15273.fetchBots(pack: pack)
                            if !Task.isCancelled, vm.pack?.id == requestedDay {
                                bots15273 = loadedBots
                                botsDay15273 = requestedDay
                            }
                        }
                    }
            }

            DailyGameResultGraphsViewCall213(
                pack: pack,
                playerAnswers: vm.answers,
                playerName: activeGroupBoardCode.flatMap { activeBoardDisplayNickname(for: $0) }
                    ?? savedBoardNameState
                    ?? groupStore.boardName
                    ?? "You",
                coinSliders: pack.coinSliders,
                completedCount: completedCards,
                groupEntries: activeResultGraphEntries15797(forPackId: pack.id),
                selfGroupEntryId: resolvedResultGraphSelfEntryId15797(forPackId: pack.id),
                blockedNicknames: Set(boardReportController.blockedEntries.map(\.key)),
                groupBoardStatus: loadedOnlyResultGraphBoardStatus16927(forPackId: pack.id)
            )
            .task(id: "\(activeGroupBoardCode ?? "")|\(effectiveGroupDay ?? pack.id)|stepEnd|\(completedCards)") {
                await loadGroupBoardForGraphsIfNeeded16927(forPackId: pack.id)
            }

            if let nextStep {
                Button {
                    vm.advanceToNextStep()
                } label: {
                    Text(DailyGameCopy12619.continueToStepButton(nextStepName: nextStep.name))
                        .font(.headline)
                        .foregroundStyle(DS.textOnAccent)
                        .frame(maxWidth: .infinity)
                        .padding(.vertical, 13)
                        .background(DS.blueReadable)
                        .clipShape(RoundedRectangle(cornerRadius: 14, style: .continuous))
                }
                .buttonStyle(.plain)
                .accessibilityIdentifier("dailyGame12619.stepComplete.continue")

                Text(DailyGameCopy12619.nextRoundInstruction(nextStepName: nextStep.name, serverHow: nextStep.how))
                    .font(.subheadline)
                    .foregroundStyle(DS.textSecondaryReadable)
                    .fixedSize(horizontal: false, vertical: true)
            }
        }
        .padding(14)
        .background(DS.cardBg)
        .clipShape(RoundedRectangle(cornerRadius: 18, style: .continuous))
        .overlay(
            RoundedRectangle(cornerRadius: 18, style: .continuous)
                .stroke(DS.border, lineWidth: 1.5)
        )
    }

    // MARK: - Finished Summary

    private func finishedSection(pack: DailyGamePack12619, scrollProxy: ScrollViewProxy) -> some View {
        let groupIds = resolvedGroupHumanEntryIds
        let fullOverlap = isFullDayOverlap(groupHumanEntryIds: groupIds)
        let groupRows = activeGroupAnnotatedRows()
        let distinctGroupHumanCount: Int = {
            var seenPositiveIds = Set<Int>()
            var seenZeroKeys = Set<String>()
            for row in groupRows {
                let entry = row.ranked.entry
                if entry.entryId > 0 {
                    seenPositiveIds.insert(entry.entryId)
                } else {
                    seenZeroKeys.insert(entry.nickname.trimmingCharacters(in: .whitespacesAndNewlines).lowercased())
                }
            }
            return seenPositiveIds.count + seenZeroKeys.count
        }()
        let isInMultiPlayerGroup = distinctGroupHumanCount >= 2
        let isPendingJoinActive = activeGroupBoardCode.map { isPendingJoinBoard(for: $0) } ?? false
        let isGroupBoardLoadedForCurrentDay: Bool = {
            guard let code = activeGroupBoardCode,
                  case .loaded(let board) = groupBoardVM.state else {
                return false
            }
            guard board.groupCode == code else { return false }
            if let targetDay = effectiveGroupDay {
                return board.day == targetDay
            }
            return true
        }()
        let isSoloOrNoGroup = activeGroupBoardCode == nil
            || (isGroupBoardLoadedForCurrentDay && !isInMultiPlayerGroup && !isPendingJoinActive)
        let showGroupBoardCard = !isSoloOrNoGroup
        let effectiveInlineLeaderboardExpanded = inlineLeaderboardExpandedOverride ?? isSoloOrNoGroup
        let hasSenderInGroup = groupRows.contains { $0.isSender }
        let humanMaxPts = groupRows.map(\.ranked.entry.points).max() ?? Int.min
        let activeGroupDayKey = effectiveGroupDay ?? currentBoardDayPT ?? ""
        let hasKnownMultiPlayerToday = activeGroupBoardCode.map {
            groupStore.hasKnownMultiPlayerGroup(groupCode: $0, dayPT: activeGroupDayKey)
        } ?? false
        let storedSenderNickname = activeGroupBoardCode.flatMap {
            boardReportController.visibleSenderNickname(groupStore.senderNickname(forGroupCode: $0))
        }
        let hasStoredSenderForActiveGroup = storedSenderNickname != nil
        let boardAlreadyLoaded = {
            if case .loaded = groupBoardVM.state { return true }
            return false
        }()
        let startsAsKnownMultiPlayerGroup = isInMultiPlayerGroup
            || hasKnownMultiPlayerToday
            || (!boardAlreadyLoaded && hasStoredSenderForActiveGroup)
        let summaryDayHoldSlotKey = pack.id
        let summaryHoldSlotKey = "\(pack.id)|\(activeGroupBoardCode ?? "")"
        let keepTopHoldSlot = isInMultiPlayerGroup
            && heldGroupSlotKey == summaryHoldSlotKey
        let headlineText = resolvedFinishedHeadline(isTodaysDaily: vm.isShowingTodaysDaily)
        let soloHeadlineText = resolvedSoloFinishedHeadline()
        let isHoldingLateHeadlineSlot = activeGroupBoardCode != nil
            && (!isInMultiPlayerGroup || heldGroupHeadlineSlotKey == summaryHoldSlotKey)
        let reservedGroupHeadlineSample: String? = {
            guard isHoldingLateHeadlineSlot else {
                return nil
            }
            if let storedSenderNickname {
                return "\(storedSenderNickname) beat you, 100 to 100."
            }
            return "You, Alexandria and Christopher tied for first in your group."
        }()

        return VStack(alignment: .leading, spacing: 14) {
            VStack(alignment: .leading, spacing: 4) {
                Group {
                    if isHoldingLateHeadlineSlot {
                        ZStack(alignment: .topLeading) {
                            if let reservedGroupHeadlineSample {
                                Text(reservedGroupHeadlineSample)
                                    .font(.title2.weight(.bold))
                                    .fixedSize(horizontal: false, vertical: true)
                                    .hidden()
                                    .accessibilityHidden(true)
                            }
                            Text(soloHeadlineText)
                                .font(.title2.weight(.bold))
                                .fixedSize(horizontal: false, vertical: true)
                                .hidden()
                                .accessibilityHidden(true)
                        }
                        .frame(minHeight: dynamicTypeSize.isAccessibilitySize ? nil : 56, alignment: .topLeading)
                        .overlay(alignment: .topLeading) {
                            ViewThatFits(in: .vertical) {
                                Text(headlineText)
                                    .font(.title2.weight(.bold))
                                    .foregroundStyle(DS.textPrimary)
                                    .fixedSize(horizontal: false, vertical: true)
                                Text(headlineText)
                                    .font(.title2.weight(.bold))
                                    .foregroundStyle(DS.textPrimary)
                                    .minimumScaleFactor(0.55)
                                    .allowsTightening(true)
                                    .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
                            }
                        }
                    } else {
                        Text(headlineText)
                            .font(.title2.weight(.bold))
                            .foregroundStyle(DS.textPrimary)
                            .fixedSize(horizontal: false, vertical: true)
                            .frame(minHeight: dynamicTypeSize.isAccessibilitySize ? nil : 56, alignment: .topLeading)
                    }
                }
                .accessibilityIdentifier("dailyGame12619.finishedHeadline")

                let totalsSummaryRow = HStack(alignment: .center, spacing: 10) {
                    let finishedLuckPose = PureLuckPose716A.finalResultPose(
                        playerScore: vm.totalPoints,
                        pureLuckScore: vm.pureLuckTotalPoints
                    )
                    PureLuckFaceView716A(pose: finishedLuckPose, size: 48)
                    Text(
                        DailyGameCopy12619.finishedTotalsSummaryLine(
                            yourTotal: vm.totalPoints,
                            pureLuckTotal: vm.pureLuckTotalPoints,
                            maxPoints: vm.maxPossiblePoints
                        )
                    )
                        .font(.subheadline.weight(.semibold).monospacedDigit())
                        .foregroundStyle(DS.textPrimary)
                        .fixedSize(horizontal: false, vertical: true)
                        .accessibilityIdentifier("dailyGame12619.finishedTotalsLine")
                }

                VStack(alignment: .leading, spacing: 4) {
                    if !startsAsKnownMultiPlayerGroup {
                        totalsSummaryRow
                        Text(DailyGameCopy12619.pureLuckBeatSentence(pack: pack, targetScore: vm.totalPoints))
                            .font(.subheadline.weight(.medium))
                            .foregroundStyle(DS.textPrimary)
                            .fixedSize(horizontal: false, vertical: true)
                            .accessibilityIdentifier("dailyGame12619.pureLuckBeatSentence")
                    } else {
                        if keepTopHoldSlot {
                            totalsSummaryRow
                                .hidden()
                                .accessibilityHidden(true)
                        }
                        let groupLuckPose: PureLuckPose716A? = (!hasSenderInGroup && !keepTopHoldSlot && !hasStoredSenderForActiveGroup)
                            ? PureLuckPose716A.finalResultPose(
                                playerScore: vm.totalPoints,
                                pureLuckScore: vm.pureLuckTotalPoints
                            )
                            : nil
                        HStack(alignment: .center, spacing: 8) {
                            if let groupLuckPose {
                                PureLuckFaceView716A(pose: groupLuckPose, size: 24)
                            }
                            Text(DailyGameCopy12619.pureLuckBeatSentence(pack: pack, targetScore: vm.totalPoints))
                                .font(.subheadline.weight(.medium))
                                .foregroundStyle(DS.textPrimary)
                                .fixedSize(horizontal: false, vertical: true)
                                .accessibilityIdentifier("dailyGame12619.pureLuckBeatSentence")
                        }
                    }

                    if vm.isShowingTodaysDaily {
                        if dynamicTypeSize.isAccessibilitySize {
                            Text(DailyGameCopy12619.hoursUntilNextDailyCards())
                                .font(.subheadline.weight(.medium))
                                .foregroundStyle(DS.textPrimary)
                                .fixedSize(horizontal: false, vertical: true)
                                .accessibilityIdentifier("dailyGame12619.nextCardsHoursLine")
                            if !vm.isPracticeReplay {
                                heroGlobalRankPillSlot15273
                                    .padding(.top, 2)
                            }
                        } else {
                            HStack(alignment: .center, spacing: 8) {
                                Text(DailyGameCopy12619.hoursUntilNextDailyCards())
                                    .font(.subheadline.weight(.medium))
                                    .foregroundStyle(DS.textPrimary)
                                    .lineLimit(1)
                                    .minimumScaleFactor(0.8)
                                    .accessibilityIdentifier("dailyGame12619.nextCardsHoursLine")
                                Spacer(minLength: 4)
                                if !vm.isPracticeReplay {
                                    heroGlobalRankPillSlot15273
                                }
                            }
                        }
                    } else if !vm.isPracticeReplay {
                        heroGlobalRankPillSlot15273
                            .padding(.top, 2)
                    }
                }
                .onAppear {
                    if activeGroupBoardCode != nil && !startsAsKnownMultiPlayerGroup {
                        heldGroupSlotKey = summaryHoldSlotKey
                    }
                    if activeGroupBoardCode != nil && !isInMultiPlayerGroup {
                        heldGroupHeadlineSlotKey = summaryHoldSlotKey
                    }
                    if isPostingFinishedScore || isPublicBoardLoading || (activeGroupBoardCode != nil && isGroupBoardLoading) {
                        heldSoloContextSlotKey = summaryDayHoldSlotKey
                    }
                    if !hasSentFinishedScoreToBoard && !isSignedIn && postResultBoardContextLine == nil {
                        heldKeptNoteSlotKey = summaryDayHoldSlotKey
                    }
                    if activeGroupBoardCode != nil && !crownSwitch.shouldOfferCrown(isCurrentDayGroupWinner: isCurrentBoardWinner) && !crownOfferAppliedInSession {
                        deferredLateCrownOfferSlotKey = summaryDayHoldSlotKey
                    }
                    if isPostingFinishedScore,
                       !groupStore.hasExplicitBoardName,
                       savedBoardNameState == nil,
                       !isPendingJoinBoard(for: activeGroupBoardCode, dayPT: pack.id) {
                        heldUnnamedRenameSlotKey858A = summaryDayHoldSlotKey
                    }
                }
                .onChange(of: isPostingFinishedScore) { _, posting in
                    if posting {
                        heldSoloContextSlotKey = summaryDayHoldSlotKey
                        if !groupStore.hasExplicitBoardName,
                           savedBoardNameState == nil,
                           !isPendingJoinBoard(for: activeGroupBoardCode, dayPT: pack.id) {
                            heldUnnamedRenameSlotKey858A = summaryDayHoldSlotKey
                        }
                    }
                }
                if !vm.isPracticeReplay {
                    let isSyncedSignedIn = isSignedIn
                        && (accountSyncController.state == .saved || vm.restoredAccountGame != nil)
                    let showSoloReadFailedNote = activeGroupBoardCode == nil
                        && hasSentFinishedScoreToBoard
                        && isActiveBoardReadFailed
                    let showFailedSync = isSignedIn && accountSyncController.state == .failed
                    let showKeptOnPhone = !showFailedSync
                        && postResultBoardContextLine == nil
                        && !isSyncedSignedIn
                        && !hasSentFinishedScoreToBoard
                    let holdKeptNoteHeight = !showFailedSync
                        && !isSyncedSignedIn
                        && heldKeptNoteSlotKey == summaryDayHoldSlotKey
                    if showFailedSync || (postResultBoardContextLine == nil && !isSyncedSignedIn && showSoloReadFailedNote) || showKeptOnPhone || holdKeptNoteHeight {
                        ZStack(alignment: .topLeading) {
                            if holdKeptNoteHeight {
                                Text(DailyGameCopy12619.keptOnPhoneNote)
                                    .font(.caption)
                                    .fixedSize(horizontal: false, vertical: true)
                                    .hidden()
                                    .accessibilityHidden(true)
                            }
                            if showFailedSync {
                                Button {
                                    accountSyncController.flushPendingIfNeeded(isSignedIn: true, userId: resolvedAccountUserId)
                                } label: {
                                    Text(DailyGameCopy12619.cardRatingNotSaved)
                                        .font(.caption.weight(.medium))
                                        .foregroundStyle(DS.textPrimary)
                                        .fixedSize(horizontal: false, vertical: true)
                                }
                                .buttonStyle(.plain)
                                .accessibilityIdentifier("dailyGame15290.result.notSavedRetry")
                            } else if postResultBoardContextLine == nil,
                                      !isSyncedSignedIn {
                                if showSoloReadFailedNote {
                                    Text(
                                        DailyGameCopy12619.boardSentReadFailedNote(
                                            isTodaysDaily: vm.isShowingTodaysDaily,
                                            isGroupBoard: false
                                        )
                                    )
                                        .font(.caption)
                                        .foregroundStyle(DS.textSecondaryReadable)
                                        .fixedSize(horizontal: false, vertical: true)
                                        .accessibilityIdentifier("dailyGame12619.boardSentReadFailedNote")
                                } else if showKeptOnPhone {
                                    Text(DailyGameCopy12619.keptOnPhoneNote)
                                        .font(.caption)
                                        .foregroundStyle(DS.textSecondaryReadable)
                                        .fixedSize(horizontal: false, vertical: true)
                                        .accessibilityIdentifier("dailyGame12619.keptOnPhoneNote")
                                }
                            }
                        }
                    }
                }
            }
            .padding(14)
            .frame(maxWidth: .infinity, alignment: .leading)
            .background(DS.cardBg)
            .clipShape(RoundedRectangle(cornerRadius: 18, style: .continuous))
            .overlay(
                RoundedRectangle(cornerRadius: 18, style: .continuous)
                    .stroke(DS.border, lineWidth: 1.5)
            )

            // 2. Call Sheet highlights + dual-mode share hero right below the headline.
            sendChallengeHeroCard(pack: pack)

            if challengeShareFailed {
                Text("The challenge couldn’t be sent. Try sending it again.")
                    .font(.footnote)
            }

            if let boardContextLine = postResultBoardContextLine {
                Text(boardContextLine)
                    .font(.subheadline.weight(.bold))
                    .foregroundStyle(DS.textPrimary)
                    .fixedSize(horizontal: false, vertical: true)
                    .accessibilityIdentifier("dailyGame14966.boardContext")
            } else if let reservedBoardContextLine = reservedPostResultBoardContextLine14341 {
                Text(reservedBoardContextLine)
                    .font(.subheadline.weight(.bold))
                    .fixedSize(horizontal: false, vertical: true)
                    .hidden()
                    .accessibilityHidden(true)
            }

            // 3. Section 3 leaderboard: solo / 1-person-group players see "Everyone today"
            // expanded immediately; active 2+ human groups (or pending joins) keep "Your group"
            // at the top with a 1-tap inline "Everyone today" toggle directly beneath it.
            // Background group board sync stays attached to dayRankSlot so a friend joining
            // a saved code later automatically surfaces "Your group".
            if showGroupBoardCard, let activeGroupCode = activeGroupBoardCode {
                if isPendingJoinActive {
                    pendingJoinBoardPanel858A(groupCode: activeGroupCode)
                }

                DailyGameGroupBoardCard12619(
                    vm: groupBoardVM,
                    groupCode: activeGroupCode,
                    day: effectiveGroupDay,
                    currentPlayerEntryId: currentPlayerGroupEntryId(for: activeGroupCode, dayPT: effectiveGroupDay),
                    currentPlayerNickname: resolvedGroupBoardSelfNickname555(for: activeGroupCode, dayPT: effectiveGroupDay),
                    senderNickname: boardReportController.visibleSenderNickname(
                        groupStore.senderNickname(forGroupCode: activeGroupCode)
                    ),
                    addScoreTitle: nil,
                    onAddScore: nil,
                    reportController: boardReportController,
                    onChangeName: nil,
                    nameSavedNote: nil,
                    onJoinFriendInput: { rawInput in
                        await joinFriendBoard(rawInput: rawInput, pack: pack)
                    },
                    onChallengeFriend: {
                        triggerChecklistChallengeSend()
                    },
                    isChallengeBusy: isPreparingChallenge || groupBoardVM.isSubmitting,
                    isChecklistOpen: offersFirstForecast && vm.backTomorrowChoice == .yes,
                    stepNames: pack.steps.map(\.name),
                    pureLuckRow: DailyGameStepBoardRowModel15642.pureLuck(from: pack, playerScore: vm.totalPoints),
                    selfFallbackSteps: selfStepBreakdown(pack: pack),
                    isSubmittingAutoScore: isPostingFinishedScore,
                    isAutoScoreSubmitFailed: boardPostError != nil,
                    isPackChanged: boardPostPackChangedMessage != nil,
                    sentScoreReadFailedNote: (hasSentFinishedScoreToBoard && isActiveBoardReadFailed)
                        ? DailyGameCopy12619.boardSentReadFailedNote(
                            isTodaysDaily: vm.isShowingTodaysDaily,
                            isGroupBoard: true
                        )
                        : nil
                )
            }

            dayRankSlot(
                fullDayOverlap: fullOverlap,
                isLeaderboardExpanded: effectiveInlineLeaderboardExpanded,
                scrollProxy: scrollProxy
            )
                .task(id: "\(activeGroupBoardCode ?? "")|\(effectiveGroupDay ?? "")") {
                    if let activeGroupCode = activeGroupBoardCode {
                        await syncGroupBoardAndWinnerCrown(groupCode: activeGroupCode, day: effectiveGroupDay)
                    }
                }
                .onChange(of: scenePhase) { _, phase in
                    if phase == .active, let activeGroupCode = activeGroupBoardCode {
                        Task {
                            await reloadGroupBoardAndCrown(groupCode: activeGroupCode, day: effectiveGroupDay)
                        }
                    }
                }
                .onChange(of: groupBoardVM.state) { _, _ in
                    syncWinnerCrownFromLoadedBoard()
                }
                .task(id: "\(pack.id)|\(vm.edition?.day ?? "")") {
                    await autoSyncFinishedBoard(pack: pack)
                }
                .task(id: "\(currentBoardDayPT ?? "")|\(currentPlayerPublicBoardEntryId ?? -1)|\(vm.restoredAccountGame != nil ? 1 : 0)") {
                    await publicBoardVM.loadIfNeeded(
                        day: currentBoardDayPT,
                        page: currentPublicBoardPage,
                        entryId: currentPlayerPublicBoardEntryId,
                        groupCode: activeGroupBoardCode,
                        isRestoredAccount: vm.restoredAccountGame != nil
                    )
                }
                .onChange(of: activeGroupBoardCode) { _, newCode in
                    publicBoardVM.setActiveGroupCode545(
                        newCode,
                        day: currentBoardDayPT,
                        entryId: currentPlayerPublicBoardEntryId,
                        isRestoredAccount: vm.restoredAccountGame != nil
                    )
                }
                .onChange(of: currentPlayerPublicBoardEntryId) { _, newEntryId in
                    publicBoardVM.setActiveGroupCode545(
                        activeGroupBoardCode,
                        day: currentBoardDayPT,
                        entryId: newEntryId,
                        isRestoredAccount: vm.restoredAccountGame != nil
                    )
                }
                .task(id: "\(pack.id)|\(isSignedIn)|\(resolvedAccountUserId ?? "")") {
                    await refreshStatsSlot15642(pack: pack, force: false)
                }

            if !showGroupBoardCard,
               let activeGroupCode = activeGroupBoardCode,
               let reportDay = effectiveGroupDay ?? currentBoardDayPT,
               boardReportController.hasConfirmedReport(
                   board: .group,
                   groupCode: activeGroupCode,
                   day: reportDay
               ) {
                Text(DailyGameCopy12619.boardReportConfirmed)
                    .font(.caption.weight(.medium))
                    .foregroundStyle(DS.textSecondaryReadable)
                    .fixedSize(horizontal: false, vertical: true)
                    .accessibilityIdentifier("dailyGame12619.groupBoard.reportConfirmed")
            }

            if !fullOverlap && effectiveInlineLeaderboardExpanded {
                DailyGamePublicBoardCard12619(
                    vm: publicBoardVM,
                    currentPlayerEntryId: currentPlayerPublicBoardEntryId,
                    onPageChange: { nextPage in
                        Task {
                            await publicBoardVM.load(
                                day: currentBoardDayPT,
                                page: nextPage,
                                entryId: currentPlayerPublicBoardEntryId,
                                groupCode: activeGroupBoardCode,
                                isRestoredAccount: vm.restoredAccountGame != nil
                            )
                        }
                    },
                    onRetry: {
                        Task {
                            await publicBoardVM.load(
                                day: currentBoardDayPT,
                                page: currentPublicBoardPage,
                                entryId: currentPlayerPublicBoardEntryId,
                                groupCode: activeGroupBoardCode,
                                isRestoredAccount: vm.restoredAccountGame != nil
                            )
                        }
                    },
                    reportController: boardReportController,
                    isToday: vm.isShowingTodaysDaily,
                    groupEntryIds: groupIds,
                    playerScore: vm.totalPoints,
                    allowServerMeWithoutExplicitId: vm.restoredAccountGame == nil
                )
                .id("dailyGame12619.everyoneTodayAnchor")
            }

            if !showGroupBoardCard, activeGroupBoardCode != nil {
                DailyGameJoinFriendBoardSection12619(
                    vm: groupBoardVM,
                    onJoin: { rawInput in
                        await joinFriendBoard(rawInput: rawInput, pack: pack)
                    },
                    isDisabled: isPostingFinishedScore || isPreparingChallenge || groupBoardVM.isSubmitting || boardPostPackChangedMessage != nil
                )
                .padding(14)
                .frame(maxWidth: .infinity, alignment: .leading)
                .background(DS.cardBg)
                .clipShape(RoundedRectangle(cornerRadius: 16, style: .continuous))
                .overlay(
                    RoundedRectangle(cornerRadius: 16, style: .continuous)
                        .stroke(DS.border, lineWidth: 1)
                )
                .accessibilityElement(children: .contain)
                .accessibilityIdentifier("dailyGame12619.soloJoinFriendCard")
            }

            unnamedBoardRenameSlot858A(pack: pack, summaryDayHoldSlotKey: summaryDayHoldSlotKey)

            let showCrownOffer = activeGroupBoardCode != nil
                && (crownSwitch.shouldOfferCrown(isCurrentDayGroupWinner: isCurrentBoardWinner)
                    || crownOfferAppliedInSession)
            if showCrownOffer && deferredLateCrownOfferSlotKey != summaryDayHoldSlotKey {
                winnerCrownOfferCard640A
            }

            let activeFinishedBots = (botsDay15273 == pack.id) ? bots15273 : []
            if !activeFinishedBots.isEmpty {
                DailyGameBotsCard15273(
                    pack: pack,
                    mine: vm.totalPoints,
                    bots: activeFinishedBots
                )
                .id(pack.id)
            }

            // 4. Your 15 cards (`#15642` Slice 2: 3 visible + Show all 15 + thumbs + market tap-through).
            yourCardsSection15642(pack: pack)

            // 4b. You, over time (`#15642` Slice 5: fixed-height slot when signed in; signed-out ask below Your 15 cards).
            statsSlotSlot15642(pack: pack)

            // 4c. Watch your live calls tomorrow (Beat 4 live-pulse, #15273).
            if let pulse = livePulse15273,
               livePulseDay15273 == pack.id,
               pulse.day == pack.id,
               !pulse.displayItems.isEmpty {
                DailyGameLiveCallsPulseCard15273(pulse: pulse) { destination in
                    switch destination {
                    case .market(let marketId):
                        selectedMarketId15642 = marketId
                    case .event(let eventId):
                        selectedEventId15273 = eventId
                    }
                }
            }

            Color.clear
                .frame(width: 0, height: 0)
                .accessibilityHidden(true)
                .task(id: "\(pack.id)|bots15273") {
                    let requestedDay = pack.id
                    resetRivalsIfDayChanged15273(to: requestedDay)
                    let skipPreloadedBots = preloadedBots15273 && preloadedDay15273 == requestedDay
                    if !skipPreloadedBots {
                        let loadedBots = await rivalsService15273.fetchBots(pack: pack)
                        if !Task.isCancelled, vm.pack?.id == requestedDay {
                            bots15273 = loadedBots
                            botsDay15273 = requestedDay
                        }
                    }
                }
                .task(id: "\(pack.id)|pulse15273") {
                    let requestedDay = pack.id
                    resetRivalsIfDayChanged15273(to: requestedDay)
                    let skipPreloadedPulse = preloadedLivePulse15273 && preloadedDay15273 == requestedDay
                    if !skipPreloadedPulse {
                        let loadedPulse = await rivalsService15273.fetchLivePulse(dayPt: requestedDay)
                        if !Task.isCancelled, vm.pack?.id == requestedDay {
                            let validPulse = loadedPulse?.day == requestedDay ? loadedPulse : nil
                            livePulse15273 = validPulse
                            livePulseDay15273 = requestedDay
                        }
                    }
                }

            // 5. Come-back reminder ask (`#15642` Slice 3), middle asks, More to play, What Bain Luck is.
            if shouldShowComeBackReminderAsk15642 {
                DailyGameComeBackReminderCard15642(
                    isBusy: isReminderBusy,
                    isAccepted: comeBackAskAcceptedInSession15642,
                    statusNote: comeBackReminderStatusNote15642,
                    onRemind: {
                        triggerComeBackReminderOptIn15642()
                    },
                    onNoThanks: {
                        comeBackDismissStore.dismissForThreeDays()
                        comeBackAskDismissed15642 = true
                        vm.recordReminderOutcome(accepted: false)
                    }
                )
            }

            if offersFirstForecast {
                backTomorrowCard

                if let forecastPercent = vm.returnForecastPercent {
                    returnForecastBanner(percent: forecastPercent)
                }
            }

            if vm.postResultAsk != .challenge,
               vm.postResultAsk != .reminder,
               (!offersFirstForecast || vm.backTomorrowChoice != .yes) {
                postResultAskCard(pack: pack)
            }

            DailyGamePostResultPanel14966(
                isSignedIn: isSignedIn,
                showsSignInAsk: false,
                isSigningIn: isSigningIn,
                authErrorMessage: authErrorMessage,
                onClearAuthError: onClearAuthError,
                onAppleSignIn: onAppleSignIn,
                onGoogleSignIn: onGoogleSignIn
            )

            DailyGameWhatBainLuckIsCard15642 {
                AnalyticsService.trackGuessResultsTap(
                    guessDay: pack.id,
                    tapTarget: "open_discover",
                    hasGroup: activeGroupBoardCode != nil,
                    isLegacyPack: false
                )
                onExploreDiscover()
            }

            // 6. Folded behind one tap: step/topic breakdowns, charts, curve, and Everyone today.
            VStack(alignment: .leading, spacing: 0) {
                Button {
                    let nextOpen = !moreDetailsExpanded15642
                    moreDetailsExpanded15642 = nextOpen
                    if nextOpen {
                        AnalyticsService.trackGuessResultsTap(
                            guessDay: pack.id,
                            tapTarget: "open_more_details",
                            hasGroup: activeGroupBoardCode != nil,
                            isLegacyPack: false
                        )
                    }
                } label: {
                    HStack(spacing: 8) {
                        Text(DailyGameCopy12619.moreDetailsHeading)
                            .font(.subheadline.weight(.bold))
                            .foregroundStyle(DS.textPrimary)
                            .fixedSize(horizontal: false, vertical: true)
                        Spacer(minLength: 8)
                        Text(
                            moreDetailsExpanded15642
                                ? DailyGameCopy12619.moreDetailsHideHint
                                : DailyGameCopy12619.moreDetailsCollapsedHint
                        )
                        .font(.caption.weight(.semibold))
                        .foregroundStyle(DS.textSecondaryReadable)
                        .fixedSize(horizontal: false, vertical: true)
                        Image(systemName: moreDetailsExpanded15642 ? "chevron.up" : "chevron.down")
                            .font(.caption.weight(.bold))
                            .foregroundStyle(DS.textSecondaryReadable)
                            .accessibilityHidden(true)
                    }
                    .frame(minHeight: 44)
                    .contentShape(Rectangle())
                }
                .buttonStyle(.plain)
                .accessibilityIdentifier("dailyGame12619.moreDetailsToggle")

                if moreDetailsExpanded15642 {
                    VStack(alignment: .leading, spacing: 14) {
                    if !fullOverlap && !effectiveInlineLeaderboardExpanded {
                        DailyGamePublicBoardCard12619(
                            vm: publicBoardVM,
                            currentPlayerEntryId: currentPlayerPublicBoardEntryId,
                            onPageChange: { nextPage in
                                Task {
                                    await publicBoardVM.load(
                                        day: currentBoardDayPT,
                                        page: nextPage,
                                        entryId: currentPlayerPublicBoardEntryId,
                                        groupCode: activeGroupBoardCode,
                                        isRestoredAccount: vm.restoredAccountGame != nil
                                    )
                                }
                            },
                            onRetry: {
                                Task {
                                    await publicBoardVM.load(
                                        day: currentBoardDayPT,
                                        page: currentPublicBoardPage,
                                        entryId: currentPlayerPublicBoardEntryId,
                                        groupCode: activeGroupBoardCode,
                                        isRestoredAccount: vm.restoredAccountGame != nil
                                    )
                                }
                            },
                            reportController: boardReportController,
                            isToday: vm.isShowingTodaysDaily,
                            groupEntryIds: groupIds,
                            playerScore: vm.totalPoints,
                            allowServerMeWithoutExplicitId: vm.restoredAccountGame == nil
                        )
                        .id("dailyGame12619.everyoneTodayAnchor")
                    }

                    VStack(alignment: .leading, spacing: 8) {
                        Text(DailyGameCopy12619.stepBreakdownHeading)
                            .font(.caption.weight(.bold))
                            .foregroundStyle(DS.textSecondaryReadable)
                        if dynamicTypeSize.isAccessibilitySize {
                            VStack(spacing: 8) {
                                ForEach(Array(pack.steps.enumerated()), id: \.offset) { idx, info in
                                    stepBreakdownCard(pack: pack, idx: idx, info: info)
                                }
                            }
                        } else {
                            HStack(spacing: 8) {
                                ForEach(Array(pack.steps.enumerated()), id: \.offset) { idx, info in
                                    stepBreakdownCard(pack: pack, idx: idx, info: info)
                                }
                            }
                        }
                    }

                    if !vm.topicSummaries.isEmpty {
                        VStack(alignment: .leading, spacing: 8) {
                            Text(DailyGameCopy12619.topicBreakdownHeading)
                                .font(.caption.weight(.bold))
                                .foregroundStyle(DS.textSecondaryReadable)
                            if dynamicTypeSize.isAccessibilitySize {
                                VStack(spacing: 8) {
                                    ForEach(vm.topicSummaries) { topic in
                                        topicBreakdownCard(topic: topic)
                                    }
                                }
                            } else {
                                HStack(spacing: 8) {
                                    ForEach(vm.topicSummaries) { topic in
                                        topicBreakdownCard(topic: topic)
                                    }
                                }
                            }
                        }
                    }

                    if let comparison = vm.coinComparison {
                        Text(
                            DailyGameCopy12619.cardByCardSummaryLine(
                                playerBetter: comparison.playerBetter,
                                pureLuckBetter: comparison.coinBetter,
                                level: comparison.level
                            )
                        )
                        .font(.subheadline.weight(.medium).monospacedDigit())
                        .foregroundStyle(DS.textPrimary)
                        .fixedSize(horizontal: false, vertical: true)
                        .frame(maxWidth: .infinity, alignment: .leading)
                        .padding(12)
                        .background(DS.cardBg)
                        .clipShape(RoundedRectangle(cornerRadius: 14, style: .continuous))
                        .overlay(RoundedRectangle(cornerRadius: 14, style: .continuous).stroke(DS.border, lineWidth: 1))
                        .accessibilityIdentifier("dailyGame12619.cardByCardSummary")
                    }

                    DailyGameResultGraphsViewCall213(
                        pack: pack,
                        playerAnswers: vm.answers,
                        playerName: resolvedResultGraphPlayerName548(),
                        coinSliders: pack.coinSliders,
                        groupEntries: activeResultGraphEntries15797(forPackId: pack.id),
                        selfGroupEntryId: resolvedResultGraphSelfEntryId15797(forPackId: pack.id),
                        blockedNicknames: Set(boardReportController.blockedEntries.map(\.key)),
                        groupBoardStatus: resultGraphBoardStatus15797(forPackId: pack.id)
                    )

                    switch publicBoardVM.state {
                    case .idle, .loading:
                        DailyGameScoreCurvePlaceholderCard704A()
                    case .loaded(let board):
                        let verifiedMe = verifiedPublicBoardMe555(in: board)
                        if let scoreCurve = board.scoreCurve,
                           let curveModel = DailyGameScoreCurveModel704A.build(
                               scoreCurve: scoreCurve,
                               playerScore: vm.totalPoints,
                               possibleTopScore: vm.maxPossiblePoints,
                               excludedOwnScore: verifiedMe?.points
                           ) {
                            DailyGameScoreCurveCard704A(model: curveModel)
                        } else {
                            DailyGameScoreCurveNoticeCard704A(
                                message: board.totalCount == 0
                                    ? DailyGameScoreCurveCopy704A.noScoresCurveMessage
                                    : DailyGameScoreCurveCopy704A.missingDataCurveMessage
                            )
                        }
                    case .failed:
                        DailyGameScoreCurveNoticeCard704A(
                            message: DailyGameScoreCurveCopy704A.failedLoadCurveMessage
                        )
                    }
                    }
                    .padding(.top, 10)
                }
            }
            .padding(14)
            .frame(maxWidth: .infinity, alignment: .leading)
            .background(DS.cardBg)
            .clipShape(RoundedRectangle(cornerRadius: 16, style: .continuous))
            .overlay(RoundedRectangle(cornerRadius: 16, style: .continuous).stroke(DS.border, lineWidth: 1))
            .accessibilityIdentifier("dailyGame12619.moreDetails")

            if showCrownOffer && deferredLateCrownOfferSlotKey == summaryDayHoldSlotKey {
                winnerCrownOfferCard640A
            }

            if let boardPostPackChangedMessage {
                VStack(alignment: .leading, spacing: 6) {
                    Text(boardPostPackChangedMessage)
                        .font(.footnote)
                        .foregroundStyle(DS.textPrimary)
                        .fixedSize(horizontal: false, vertical: true)
                    Button("Start fresh") {
                        let preservedGroupCode = activeGroupBoardCode
                        if let preservedGroupCode {
                            keptGroupCodeState = preservedGroupCode
                            groupStore.saveKeptGroupCode(preservedGroupCode)
                        }
                        self.boardPostPackChangedMessage = nil
                        boardPostError = nil
                        boardAutoSender.invalidatePendingSubmissions()
                        groupBoardVM.clearSubmissionError()
                        groupBoardVM.clearRejectedPackVersions545()
                        publicBoardVM.clearConflicts545()
                        groupStore.bumpFreshRunGeneration(dayPT: vm.edition?.day ?? pack.id)
                        Task { await vm.startFreshAfterPackChange() }
                    }
                    .frame(minHeight: 44, alignment: .leading)
                }
                .accessibilityIdentifier("dailyGame12619.boardPostPackChangedSection")
            } else if let boardPostError {
                VStack(alignment: .leading, spacing: 6) {
                    Text(boardPostError)
                        .font(.footnote)
                        .foregroundStyle(DS.textSecondaryReadable)
                        .fixedSize(horizontal: false, vertical: true)
                    Button("Retry posting my score") {
                        Task { await autoSyncFinishedBoard(pack: pack, isExplicitRetry: true) }
                    }
                    .disabled(isPostingFinishedScore || isPreparingChallenge || groupBoardVM.isSubmitting)
                    .frame(minHeight: 44, alignment: .leading)
                }
                .accessibilityIdentifier("dailyGame12619.boardPostErrorSection")
            }
        }
    }

    private var winnerCrownOfferCard640A: some View {
        DailyGameCrownOfferCard640A(
            isApplying: crownOfferApplying,
            hasApplied: crownOfferAppliedInSession,
            errorMessage: crownOfferError,
            onWearCrown: {
                applyWinnerCrownFromOffer()
            }
        )
    }

    @ViewBuilder
    private var heroGlobalRankPillSlot15273: some View {
        let livePillText: String? = {
            guard case .loaded(let board) = publicBoardVM.state,
                  let me = verifiedPublicBoardMe555(in: board) else {
                return nil
            }
            return DailyGameCallHighlights.globalRankPillText(
                rank: me.rank,
                totalCount: board.totalCount,
                isToday: vm.isShowingTodaysDaily
            )
        }()

        ZStack(alignment: dynamicTypeSize.isAccessibilitySize ? .leading : .trailing) {
            Text("#12 of 48 · Top 25%")
                .font(.caption.weight(.bold).monospacedDigit())
                .lineLimit(dynamicTypeSize.isAccessibilitySize ? 2 : 1)
                .padding(.horizontal, 8)
                .padding(.vertical, 2)
                .hidden()
                .accessibilityHidden(true)

            if let livePillText {
                Text(livePillText)
                    .font(.caption.weight(.bold).monospacedDigit())
                    .foregroundStyle(DS.blueReadable)
                    .lineLimit(dynamicTypeSize.isAccessibilitySize ? 2 : 1)
                    .minimumScaleFactor(0.75)
                    .fixedSize(horizontal: dynamicTypeSize.isAccessibilitySize ? false : true, vertical: true)
                    .padding(.horizontal, 8)
                    .padding(.vertical, 2)
                    .background(DS.surface)
                    .clipShape(Capsule())
                    .overlay(
                        Capsule()
                            .stroke(DS.blueReadable.opacity(0.35), lineWidth: 1)
                    )
                    .accessibilityLabel(livePillText)
                    .accessibilityIdentifier("dailyGame12619.heroGlobalRankPill")
            }
        }
    }

    private func sendChallengeHeroCard(pack: DailyGamePack12619) -> some View {
        let highlights = DailyGameCallHighlights.compute(pack: pack, answers: vm.answers)
        let shareableSingleCards = DailyGameCallHighlights.shareableSingleCardHighlights(pack: pack, answers: vm.answers)
        let hasDistinctTwist: Bool = {
            guard let s = highlights.sharpestCall, let t = highlights.biggestTwist else { return false }
            return s.id != t.id
        }()
        let activeShareMode: DailyGameShareMode = shareableSingleCards.isEmpty ? .allFifteen : shareMode15273

        return VStack(alignment: .leading, spacing: 10) {
            Text(DailyGameCopy12619.challengeHeading(score: vm.totalPoints))
                .font(.headline.weight(.bold))
                .foregroundStyle(DS.textPrimary)
                .fixedSize(horizontal: false, vertical: true)
            Text(DailyGameCopy12619.challengeSendFriendSubtitle(score: vm.totalPoints))
                .font(.subheadline)
                .foregroundStyle(DS.textSecondaryReadable)
                .fixedSize(horizontal: false, vertical: true)

            if let sharpest = highlights.sharpestCall {
                VStack(alignment: .leading, spacing: 8) {
                    Text("Your Call Sheet")
                        .font(.caption.weight(.bold))
                        .foregroundStyle(DS.textSecondaryReadable)
                        .fixedSize(horizontal: false, vertical: true)

                    callHighlightRow15273(
                        badge: "Your sharpest call",
                        highlight: sharpest,
                        accent: DS.greenReadable,
                        accessibilityId: "dailyGame12619.callHighlights.sharpest"
                    )

                    if hasDistinctTwist, let twist = highlights.biggestTwist {
                        Divider().overlay(DS.border)
                        callHighlightRow15273(
                            badge: highlights.isPerfectRun ? "Closest call" : "Biggest twist",
                            highlight: twist,
                            accent: highlights.isPerfectRun ? DS.blueReadable : DS.amber,
                            accessibilityId: "dailyGame12619.callHighlights.twist"
                        )
                    }
                }
                .padding(10)
                .frame(maxWidth: .infinity, alignment: .leading)
                .background(DS.surface)
                .clipShape(RoundedRectangle(cornerRadius: 12, style: .continuous))
                .overlay(
                    RoundedRectangle(cornerRadius: 12, style: .continuous)
                        .stroke(DS.border, lineWidth: 1)
                )
                .accessibilityElement(children: .contain)
                .accessibilityIdentifier("dailyGame12619.callHighlights")

                if !shareableSingleCards.isEmpty {
                    shareModeToggle15273
                }
            }

            if activeShareMode == .singleCard, let firstShareable = shareableSingleCards.first {
                let secondShareable = shareableSingleCards.count >= 2 ? shareableSingleCards[1] : nil
                let chosenHighlight: DailyGameCallHighlightCard = (
                    selectedSingleCardIsTwist15273 ? secondShareable : firstShareable
                ) ?? firstShareable

                if let secondShareable {
                    singleCardChoiceRow15273(
                        firstLabel: "Card \(firstShareable.cardIndex + 1): \(firstShareable.card.short)",
                        secondLabel: "Card \(secondShareable.cardIndex + 1): \(secondShareable.card.short)"
                    )
                }

                Button {
                    let dayPT = currentBoardDayPT ?? pack.id
                    AnalyticsService.trackGuessResultsTap(
                        guessDay: dayPT,
                        tapTarget: "share_single_card",
                        hasGroup: activeGroupBoardCode != nil,
                        isLegacyPack: false
                    )
                    let text = DailyGameCallHighlights.singleCardShareText(
                        highlight: chosenHighlight,
                        day: dayPT
                    )
                    pendingShareItem = DailyGameShareItem12619(text: text, dayPT: dayPT)
                } label: {
                    Text("Send this card")
                        .font(.subheadline.weight(.bold))
                        .foregroundStyle(DS.textOnAccent)
                        .frame(maxWidth: .infinity, minHeight: 44)
                        .padding(.horizontal, 14)
                        .padding(.vertical, 10)
                        .background(DS.blueReadable)
                        .clipShape(RoundedRectangle(cornerRadius: 12, style: .continuous))
                }
                .buttonStyle(.plain)
                .accessibilityIdentifier("dailyGame12619.sendSingleCardButton")
            } else if sendNameAskOrigin15642 == .hero {
                sendNameAskInlineCard15642
            } else {
                challengeShareControl(fillWidth: true, origin: .hero)
            }
        }
        .padding(14)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(DS.cardBg)
        .clipShape(RoundedRectangle(cornerRadius: 16, style: .continuous))
        .overlay(RoundedRectangle(cornerRadius: 16, style: .continuous).stroke(DS.border, lineWidth: 1))
        .accessibilityElement(children: .contain)
        .accessibilityIdentifier("dailyGame12619.challengeHero")
    }

    @ViewBuilder
    private func callHighlightRow15273(
        badge: String,
        highlight: DailyGameCallHighlightCard,
        accent: Color,
        accessibilityId: String
    ) -> some View {
        let metaLine = "Your call: \(highlight.yourCallDisplay) · World: \(highlight.worldDisplay) · \(highlight.points) pts"
        VStack(alignment: .leading, spacing: 3) {
            if dynamicTypeSize.isAccessibilitySize {
                VStack(alignment: .leading, spacing: 2) {
                    Text(badge)
                        .font(.caption.weight(.bold))
                        .foregroundStyle(accent)
                        .fixedSize(horizontal: false, vertical: true)
                    Text(highlight.card.prompt)
                        .font(.subheadline.weight(.semibold))
                        .foregroundStyle(DS.textPrimary)
                        .fixedSize(horizontal: false, vertical: true)
                    Text(metaLine)
                        .font(.caption.weight(.medium).monospacedDigit())
                        .foregroundStyle(DS.textSecondaryReadable)
                        .fixedSize(horizontal: false, vertical: true)
                }
            } else {
                HStack(alignment: .firstTextBaseline, spacing: 6) {
                    Text(badge)
                        .font(.caption.weight(.bold))
                        .foregroundStyle(accent)
                        .fixedSize(horizontal: false, vertical: true)
                    Spacer(minLength: 4)
                    Text("\(highlight.points) pts")
                        .font(.caption.weight(.bold).monospacedDigit())
                        .foregroundStyle(DS.textPrimary)
                }
                Text(highlight.card.prompt)
                    .font(.subheadline.weight(.semibold))
                    .foregroundStyle(DS.textPrimary)
                    .fixedSize(horizontal: false, vertical: true)
                Text("Your call: \(highlight.yourCallDisplay) · World: \(highlight.worldDisplay)")
                    .font(.caption.weight(.medium).monospacedDigit())
                    .foregroundStyle(DS.textSecondaryReadable)
                    .fixedSize(horizontal: false, vertical: true)
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .accessibilityElement(children: .combine)
        .accessibilityIdentifier(accessibilityId)
    }

    @ViewBuilder
    private var shareModeToggle15273: some View {
        if dynamicTypeSize.isAccessibilitySize {
            VStack(spacing: 6) {
                shareModeButton15273(
                    mode: .allFifteen,
                    title: "Challenge on all 15",
                    accessibilityId: "dailyGame12619.shareMode.allFifteen"
                )
                shareModeButton15273(
                    mode: .singleCard,
                    title: "Send this card",
                    accessibilityId: "dailyGame12619.shareMode.singleCard"
                )
            }
        } else {
            HStack(spacing: 6) {
                shareModeButton15273(
                    mode: .allFifteen,
                    title: "Challenge on all 15",
                    accessibilityId: "dailyGame12619.shareMode.allFifteen"
                )
                shareModeButton15273(
                    mode: .singleCard,
                    title: "Send this card",
                    accessibilityId: "dailyGame12619.shareMode.singleCard"
                )
            }
        }
    }

    private func shareModeButton15273(
        mode: DailyGameShareMode,
        title: String,
        accessibilityId: String
    ) -> some View {
        let isSelected = shareMode15273 == mode
        return Button {
            shareMode15273 = mode
        } label: {
            Text(title)
                .font(.caption.weight(.bold))
                .foregroundStyle(isSelected ? DS.textOnAccent : DS.textPrimary)
                .multilineTextAlignment(.center)
                .fixedSize(horizontal: false, vertical: true)
                .padding(.horizontal, 10)
                .padding(.vertical, 8)
                .frame(maxWidth: .infinity, minHeight: 44)
                .background(isSelected ? DS.textPrimary : DS.surface)
                .clipShape(RoundedRectangle(cornerRadius: 10, style: .continuous))
                .overlay(
                    RoundedRectangle(cornerRadius: 10, style: .continuous)
                        .stroke(isSelected ? DS.textPrimary : DS.border, lineWidth: 1)
                )
        }
        .buttonStyle(.plain)
        .accessibilityAddTraits(isSelected ? [.isSelected] : [])
        .accessibilityIdentifier(accessibilityId)
    }

    @ViewBuilder
    private func singleCardChoiceRow15273(firstLabel: String, secondLabel: String) -> some View {
        if dynamicTypeSize.isAccessibilitySize {
            VStack(spacing: 6) {
                singleCardChoicePill15273(isTwist: false, title: firstLabel)
                singleCardChoicePill15273(isTwist: true, title: secondLabel)
            }
        } else {
            HStack(spacing: 6) {
                singleCardChoicePill15273(isTwist: false, title: firstLabel)
                singleCardChoicePill15273(isTwist: true, title: secondLabel)
            }
        }
    }

    private func singleCardChoicePill15273(isTwist: Bool, title: String) -> some View {
        let isSelected = selectedSingleCardIsTwist15273 == isTwist
        return Button {
            selectedSingleCardIsTwist15273 = isTwist
        } label: {
            Text(title)
                .font(.caption2.weight(.bold))
                .foregroundStyle(isSelected ? DS.blueReadable : DS.textSecondaryReadable)
                .fixedSize(horizontal: false, vertical: true)
                .padding(.horizontal, 10)
                .padding(.vertical, 6)
                .frame(maxWidth: .infinity, minHeight: 44)
                .background(isSelected ? DS.blueReadable.opacity(0.12) : DS.surface)
                .clipShape(Capsule())
                .overlay(
                    Capsule()
                        .stroke(isSelected ? DS.blueReadable : DS.border, lineWidth: 1)
                )
        }
        .buttonStyle(.plain)
        .accessibilityAddTraits(isSelected ? [.isSelected] : [])
        .accessibilityIdentifier(
            isTwist
                ? "dailyGame12619.singleCardChoice.twist"
                : "dailyGame12619.singleCardChoice.sharpest"
        )
    }

    private var resolvedGroupHumanEntryIds: Set<Int> {
        var ids: Set<Int> = []
        if case .loaded(let board) = groupBoardVM.state {
            let visibleEntries = boardReportController.visibleGroupEntries(
                from: board.entries,
                day: board.day,
                currentPlayerEntryId: currentPlayerGroupEntryId(for: board.groupCode, dayPT: board.day, boardEntries: board.entries),
                currentPlayerNickname: resolvedGroupBoardSelfNickname555(for: board.groupCode, dayPT: board.day)
            )
            for entry in visibleEntries where entry.entryId > 0 {
                ids.insert(entry.entryId)
            }
        }
        if let activeGroupCode = activeGroupBoardCode,
           let ownGroupId = currentPlayerGroupEntryId(for: activeGroupCode, dayPT: effectiveGroupDay),
           ownGroupId > 0 {
            ids.insert(ownGroupId)
        }
        return ids
    }

    private func isFullDayOverlap(groupHumanEntryIds: Set<Int>) -> Bool {
        guard case .loaded(let board) = publicBoardVM.state,
              board.totalCount > 1 else {
            return false
        }
        let dayHumanEntries: [DailyGamePublicBoardEntry12619] = board.entries.isEmpty
            ? (board.me.map { [$0] } ?? [])
            : board.entries
        let hasMatchedSelf = verifiedPublicBoardMe555(in: board) != nil
            || currentPlayerPublicBoardEntryId.map { id in
                dayHumanEntries.contains(where: { $0.entryId == id })
            } == true
        guard hasMatchedSelf,
              !dayHumanEntries.isEmpty,
              board.totalCount == dayHumanEntries.count else {
            return false
        }
        return dayHumanEntries.allSatisfy { groupHumanEntryIds.contains($0.entryId) }
    }

    /// Starts a non-blocking group-board load for the active saved group code when the
    /// player opens the scoreboard graph or reaches the between-round graph (`#16927`).
    /// Never blocks gameplay, never shows a loading spinner mid-game, and never reveals
    /// answers past `completedCount` (peers' curves are sliced to `0...completedCount`).
    /// Allows a single deliberate retry when `groupBoardVM.state` is `.failed` on a fresh
    /// presentation/task transition (reopening the chart or advancing to step end); the
    /// `.task(id:)` key excludes `groupBoardVM.state` so failed reads never loop.
    func loadGroupBoardForGraphsIfNeeded16927(forPackId packId: String) async {
        guard !vm.isPracticeReplay,
              let activeGroupCode = activeGroupBoardCode else {
            return
        }
        let targetDay = effectiveGroupDay ?? packId
        let needsLoad: Bool = {
            switch groupBoardVM.state {
            case .idle, .failed:
                return true
            case .loading:
                return false
            case .loaded(let board):
                return board.groupCode != activeGroupCode || board.day != targetDay
            }
        }()
        guard needsLoad else { return }
        await reloadGroupBoardAndCrown(groupCode: activeGroupCode, day: targetDay)
    }

    func loadedOnlyResultGraphBoardStatus16927(forPackId packId: String) -> DailyGameResultGraphsGroupState15797 {
        guard let activeGroupCode = activeGroupBoardCode,
              case .loaded(let board) = groupBoardVM.state,
              board.groupCode == activeGroupCode,
              board.day == packId else {
            return .noGroup
        }
        return .loaded
    }

    func resultGraphBoardStatus15797(forPackId packId: String) -> DailyGameResultGraphsGroupState15797 {
        guard let activeGroupCode = activeGroupBoardCode else {
            return .noGroup
        }
        switch groupBoardVM.state {
        case .idle, .loading:
            return .loading
        case .loaded(let board):
            return (board.groupCode == activeGroupCode && board.day == packId) ? .loaded : .loading
        case .failed:
            return .failed
        }
    }

    func resolvedResultGraphPlayerName548() -> String {
        // On a restored account game, derive the graph self label strictly from the verified
        // restored entry row on the active group board so a prior account's local store name
        // cannot leak onto the graphs (`Call 548`).
        if vm.restoredAccountGame != nil {
            return "You"
        }
        return activeGroupBoardCode.flatMap { activeBoardDisplayNickname(for: $0) }
            ?? savedBoardNameState
            ?? groupStore.boardName
            ?? "You"
    }

    func activeResultGraphEntries15797(forPackId packId: String) -> [DailyGameGroupBoardEntry12619] {
        guard let activeGroupCode = activeGroupBoardCode,
              case .loaded(let board) = groupBoardVM.state,
              board.groupCode == activeGroupCode,
              board.day == packId else {
            return []
        }
        let selfId = resolvedResultGraphSelfEntryId15797(forPackId: packId)
        let selfName = vm.restoredAccountGame != nil
            ? nil
            : (activeBoardDisplayNickname(for: board.groupCode)
                ?? savedBoardNameState
                ?? groupStore.boardName
                ?? playerName)
        return boardReportController.visibleGroupEntries(
            from: board.entries,
            day: board.day,
            currentPlayerEntryId: selfId,
            currentPlayerNickname: selfName
        )
    }

    func resolvedResultGraphPlayerName555(forPackId packId: String) -> String {
        if let restored = vm.restoredAccountGame, restored.dayPt == packId {
            if let selfId = resolvedResultGraphSelfEntryId15797(forPackId: packId),
               case .loaded(let board) = groupBoardVM.state,
               board.day == packId,
               let matched = board.entries.first(where: { $0.entryId == selfId }) {
                let cleaned = DailyGameChallengeLink639A.cleanNickname(matched.nickname)
                    ?? matched.nickname.trimmingCharacters(in: .whitespacesAndNewlines)
                if !cleaned.isEmpty {
                    return cleaned
                }
            }
            return "You"
        }
        return activeGroupBoardCode.flatMap { activeBoardDisplayNickname(for: $0) }
            ?? savedBoardNameState
            ?? groupStore.boardName
            ?? "You"
    }

    /// Returns a verified self entry ID strictly for the active group and day (`Call 548`).
    /// Never infers self by matching equal answers when `restoredAccountGame.boardEntryId == nil`,
    /// and never lets a retained local `groupStore.submittedEntryId` override a restored account game.
    func resolvedResultGraphSelfEntryId15797(forPackId packId: String) -> Int? {
        guard let activeGroupCode = activeGroupBoardCode,
              case .loaded(let board) = groupBoardVM.state,
              board.groupCode == activeGroupCode,
              board.day == packId else {
            return nil
        }
        if let restored = vm.restoredAccountGame {
            guard restored.dayPt == packId else { return nil }
            if let uid = resolvedAccountUserId, !uid.isEmpty,
               let sessionId = sessionSubmittedGraphEntryIds548["\(uid)|\(packId)|\(activeGroupCode)"],
               sessionId > 0,
               board.entries.contains(where: { $0.entryId == sessionId }) {
                return sessionId
            }
            if let metaGroup = restored.metaJson?.groupCode,
               !metaGroup.isEmpty,
               metaGroup != activeGroupCode {
                return nil
            }
            if let restoredId = restored.boardEntryId, restoredId > 0 {
                return board.entries.contains(where: { $0.entryId == restoredId }) ? restoredId : nil
            }
            return nil
        }
        if let storedId = groupStore.submittedEntryId(groupCode: activeGroupCode, dayPT: packId),
           storedId > 0,
           board.entries.contains(where: { $0.entryId == storedId }) {
            return storedId
        }
        return nil
    }

    private func activeGroupAnnotatedRows() -> [DailyGameGroupBoardLogic12619.AnnotatedRow15024] {
        guard let activeGroupCode = activeGroupBoardCode,
              case .loaded(let board) = groupBoardVM.state else {
            return []
        }
        let selfId = currentPlayerGroupEntryId(for: activeGroupCode, dayPT: board.day, boardEntries: board.entries)
        return boardReportController.visibleGroupRows(
            from: board.entries,
            day: board.day,
            currentPlayerEntryId: selfId,
            currentPlayerNickname: resolvedGroupBoardSelfNickname555(for: activeGroupCode, dayPT: board.day),
            senderNickname: groupStore.senderNickname(forGroupCode: activeGroupCode)
        )
    }

    private func selfStepBreakdown(pack: DailyGamePack12619) -> ([Int?], [String]) {
        var pts: [Int?] = []
        var labels: [String] = []
        for idx in pack.steps.indices {
            let parts = DailyGameScoring12619.stepScoreParts(pack: pack, stepIndex: idx, answers: vm.answers)
            pts.append(parts.points)
            labels.append(parts.isTapStep ? parts.scoreText : "\(parts.points)")
        }
        return (pts, labels)
    }

    private func resolvedFinishedHeadline(isTodaysDaily _: Bool) -> String {
        let rows = activeGroupAnnotatedRows()
        if rows.count >= 2 {
            if let senderRow = rows.first(where: { $0.isSender }) {
                let myTotal = rows.first(where: { $0.isSelf })?.ranked.entry.points ?? vm.totalPoints
                let senderTotal = senderRow.ranked.entry.points
                let senderName = senderRow.ranked.entry.nickname
                if myTotal > senderTotal {
                    return "You beat \(senderName), \(myTotal) to \(senderTotal)."
                } else if myTotal < senderTotal {
                    return "\(senderName) beat you, \(senderTotal) to \(myTotal)."
                } else {
                    return "You and \(senderName) tied at \(myTotal)."
                }
            }

            let coinTotal = vm.pureLuckTotalPoints
            let humanMax = rows.map(\.ranked.entry.points).max() ?? Int.min
            let overallMax = max(humanMax, coinTotal)
            var winnerLabels = rows
                .filter { $0.ranked.entry.points == overallMax }
                .map {
                    DailyGameCopy12619.boardDisplayName(
                        forEntryNickname: $0.ranked.entry.nickname,
                        isSelf: $0.isSelf
                    )
                }
            if coinTotal == overallMax {
                winnerLabels.append(DailyGameCopy12619.pureLuckName)
            }
            if winnerLabels == [DailyGameCopy12619.pureLuckName] {
                return "Pure Luck wins. Ouch."
            }
            if winnerLabels.count == 1, let soleWinner = winnerLabels.first {
                return "\(soleWinner) won your group."
            }
            if winnerLabels.count >= 2 {
                return "\(DailyGameCopy12619.joinNames(winnerLabels)) tied for first in your group."
            }
        }

        return resolvedSoloFinishedHeadline()
    }

    private func resolvedSoloFinishedHeadline() -> String {
        let myTotal = vm.totalPoints
        let coinTotal = vm.pureLuckTotalPoints
        let soloSubject = DailyGameCopy12619.boardDisplayName(
            forEntryNickname: savedBoardNameState ?? groupStore.boardName ?? activeBoardNicknameState,
            isSelf: true
        )
        if myTotal > coinTotal {
            return "\(soloSubject) beat Pure Luck."
        } else if myTotal < coinTotal {
            return "Pure Luck wins. Ouch."
        } else {
            return "\(soloSubject) tied Pure Luck."
        }
    }

    @ViewBuilder
    private func dayRankSlot(
        fullDayOverlap: Bool,
        isLeaderboardExpanded: Bool,
        scrollProxy: ScrollViewProxy
    ) -> some View {
        let noun = vm.isShowingTodaysDaily
            ? "today"
            : "on \(DailyGameCopy12619.formattedBoardDay(currentBoardDayPT ?? ""))"
        ZStack(alignment: .leading) {
            if dynamicTypeSize.isAccessibilitySize {
                Text("1st\n2nd\n3rd")
                    .font(.subheadline.weight(.bold))
                    .lineLimit(3)
                    .fixedSize(horizontal: false, vertical: true)
                    .hidden()
                    .accessibilityHidden(true)
            }
            HStack(alignment: .center) {
                if case .loaded(let board) = publicBoardVM.state {
                    let verifiedMe = verifiedPublicBoardMe555(in: board)
                    let hasMatchedOwnRow = verifiedMe != nil
                        || currentPlayerPublicBoardEntryId.map { id in
                            board.entries.contains(where: { $0.entryId == id })
                        } == true
                    if fullDayOverlap, let me = verifiedMe {
                        Text("You are \(DailyGamePublicBoardLogic12619.ordinal(me.rank)) of \(board.totalCount) \(noun).")
                            .font(.subheadline.weight(.semibold))
                            .foregroundStyle(DS.textPrimary)
                            .lineLimit(dynamicTypeSize.isAccessibilitySize ? 3 : 2)
                            .minimumScaleFactor(0.75)
                            .fixedSize(horizontal: false, vertical: true)
                            .frame(minHeight: 44, alignment: .leading)
                            .accessibilityIdentifier("dailyGame12619.groupDayRankLine")
                    } else if board.totalCount == 1 && hasMatchedOwnRow {
                        Text(DailyGameCopy12619.firstToPlayLine(dayPT: currentBoardDayPT, isToday: vm.isShowingTodaysDaily))
                            .font(.subheadline.weight(.semibold))
                            .foregroundStyle(DS.textPrimary)
                            .lineLimit(dynamicTypeSize.isAccessibilitySize ? 3 : 2)
                            .minimumScaleFactor(0.75)
                            .fixedSize(horizontal: false, vertical: true)
                            .frame(minHeight: 44, alignment: .leading)
                            .accessibilityIdentifier("dailyGame12619.firstToPlayToday")
                    } else if board.totalCount > 0 {
                        let toggleSuffix = isLeaderboardExpanded ? "Hide board" : "See board"
                        let buttonLabel = verifiedMe.map {
                            "\(DailyGamePublicBoardLogic12619.ordinal($0.rank)) of \(board.totalCount) \(noun) · \(toggleSuffix)"
                        } ?? "See all \(board.totalCount) \(noun) · \(toggleSuffix)"
                        Button {
                            AnalyticsService.trackGuessResultsTap(
                                guessDay: vm.pack?.id ?? currentBoardDayPT ?? "",
                                tapTarget: "jump_everyone_today",
                                hasGroup: activeGroupBoardCode != nil,
                                isLegacyPack: false
                            )
                            inlineLeaderboardExpandedOverride = !isLeaderboardExpanded
                        } label: {
                            Text(buttonLabel)
                                .font(.subheadline.weight(.bold))
                                .foregroundStyle(DS.blueReadable)
                                .underline()
                                .lineLimit(dynamicTypeSize.isAccessibilitySize ? 3 : 2)
                                .minimumScaleFactor(0.75)
                                .fixedSize(horizontal: false, vertical: true)
                        }
                        .buttonStyle(.plain)
                        .frame(minHeight: 44, alignment: .leading)
                        .contentShape(Rectangle())
                        .accessibilityIdentifier("dailyGame12619.everyoneTodayLink")
                    }
                }
                Spacer(minLength: 0)
            }
        }
        .frame(minHeight: 44, alignment: .leading)
        .accessibilityElement(children: .contain)
        .accessibilityIdentifier("dailyGame12619.dayRankSlot")
    }

    private func stepBreakdownCard(pack: DailyGamePack12619, idx: Int, info: DailyGameStepInfo12619) -> some View {
        let parts = DailyGameScoring12619.stepScoreParts(pack: pack, stepIndex: idx, answers: vm.answers)
        let completedCards = min(pack.cards.count, (idx + 1) * vm.perStepCount)
        let totals = vm.runningTotals(upTo: completedCards)
        return VStack(alignment: .leading, spacing: 4) {
            Text(info.name)
                .font(.caption.weight(.semibold))
                .foregroundStyle(DS.textSecondaryReadable)
                .fixedSize(horizontal: false, vertical: true)
            Text(DailyGameCopy12619.stepScorePoints(parts.points))
                .font(.subheadline.weight(.bold).monospacedDigit())
                .foregroundStyle(DS.textPrimary)
                .fixedSize(horizontal: false, vertical: true)
            if parts.isTapStep {
                Text(parts.scoreText)
                    .font(.caption2.weight(.medium).monospacedDigit())
                    .foregroundStyle(DS.textSecondaryReadable)
                    .fixedSize(horizontal: false, vertical: true)
            }
            Text(DailyGameCopy12619.stepRunningTotalsLine(yourTotal: totals.yourTotal, pureLuckTotal: totals.pureLuckTotal))
                .font(.caption2.weight(.medium).monospacedDigit())
                .foregroundStyle(DS.textSecondaryReadable)
                .fixedSize(horizontal: false, vertical: true)
        }
        .padding(10)
        .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
        .background(DS.cardBg)
        .clipShape(RoundedRectangle(cornerRadius: 12, style: .continuous))
        .overlay(RoundedRectangle(cornerRadius: 12, style: .continuous).stroke(DS.border, lineWidth: 1))
    }

    private func yourCardsSection15642(pack: DailyGamePack12619) -> some View {
        let day = vm.edition?.day ?? pack.id
        let hasGroup = activeGroupBoardCode != nil
        return DailyGameYourCardsPanel15642(
            pack: pack,
            dayPT: day,
            answers: vm.answers,
            hasGroup: hasGroup,
            ratingController: cardRatingController,
            initialExpanded: yourCardsExpanded15642,
            onTapMarket: { marketId in
                selectedMarketId15642 = marketId
            },
            onTrackTap: { tapTarget, cardIndex, marketId in
                AnalyticsService.trackGuessResultsTap(
                    guessDay: pack.id,
                    tapTarget: tapTarget,
                    cardIndex: cardIndex,
                    marketId: marketId,
                    hasGroup: hasGroup,
                    isLegacyPack: false
                )
            }
        )
    }

    private func likedCardsSection(pack: DailyGamePack12619) -> some View {
        VStack(alignment: .leading, spacing: 10) {
            Text(DailyGameCopy12619.likedCardsHeading)
                .font(.subheadline.weight(.bold))
                .foregroundStyle(DS.textPrimary)
                .fixedSize(horizontal: false, vertical: true)

            LazyVGrid(
                columns: [
                    GridItem(
                        .adaptive(minimum: dynamicTypeSize.isAccessibilitySize ? 160 : 120),
                        spacing: 8,
                        alignment: .leading
                    )
                ],
                alignment: .leading,
                spacing: 8
            ) {
                ForEach(pack.cards) { card in
                    let isSelected = vm.likedCardIds.contains(card.id)
                    Button {
                        Self.handleLikedCardTap(
                            vm: vm,
                            cardRatingController: cardRatingController,
                            day: vm.edition?.day ?? pack.id,
                            cardId: card.id
                        )
                    } label: {
                        VStack(alignment: .leading, spacing: 2) {
                            Text("\(card.emoji) \(card.short)")
                            if let error = cardRatingController.errorMessage(forDay: vm.edition?.day ?? pack.id, cardId: card.id),
                               cardRatingController.vote(forDay: vm.edition?.day ?? pack.id, cardId: card.id) == nil {
                                Text(error)
                            }
                        }
                            .font(.caption.weight(.semibold))
                            .foregroundStyle(isSelected ? DS.textOnAccent : DS.textPrimary)
                            .fixedSize(horizontal: false, vertical: true)
                            .padding(.horizontal, 10)
                            .padding(.vertical, 8)
                            .frame(maxWidth: .infinity, minHeight: 38, alignment: .leading)
                            .background(isSelected ? DS.textPrimary : DS.surface)
                            .clipShape(RoundedRectangle(cornerRadius: 12, style: .continuous))
                            .overlay(
                                RoundedRectangle(cornerRadius: 12, style: .continuous)
                                    .stroke(isSelected ? DS.textPrimary : DS.border, lineWidth: 1)
                            )
                    }
                    .buttonStyle(.plain)
                    .accessibilityAddTraits(isSelected ? [.isSelected] : [])
                    .accessibilityIdentifier("dailyGame12619.likedCard.\(card.id)")
                }
            }
        }
        .padding(14)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(DS.cardBg)
        .clipShape(RoundedRectangle(cornerRadius: 16, style: .continuous))
        .overlay(
            RoundedRectangle(cornerRadius: 16, style: .continuous)
                .stroke(DS.border, lineWidth: 1)
        )
        .accessibilityIdentifier("dailyGame12619.likedCards")
    }

    @discardableResult
    static func handleLikedCardTap(
        vm: DailyGameViewModel12619,
        cardRatingController: DailyGameCardRatingController15018,
        day: String,
        cardId: String
    ) -> Task<Void, Never>? {
        let wasSelected = vm.likedCardIds.contains(cardId)
        vm.toggleLikedCard(cardId)
        guard !wasSelected else { return nil }
        return Task { @MainActor in
            await cardRatingController.submitVote(day: day, cardId: cardId, vote: .up)
            if cardRatingController.vote(forDay: day, cardId: cardId) == nil,
               vm.likedCardIds.contains(cardId) {
                vm.toggleLikedCard(cardId)
            }
        }
    }

    private func topicBreakdownCard(topic: DailyGameViewModel12619.TopicSummary) -> some View {
        VStack(alignment: .leading, spacing: 4) {
            Text(topic.topic)
                .font(.caption.weight(.semibold))
                .foregroundStyle(DS.textSecondaryReadable)
                .fixedSize(horizontal: false, vertical: true)
            Text(DailyGameCopy12619.topicScoreValue(points: topic.points, maxPoints: topic.maxPoints))
                .font(.headline.weight(.bold).monospacedDigit())
                .foregroundStyle(DS.textPrimary)
                .fixedSize(horizontal: false, vertical: true)
        }
        .padding(10)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(DS.cardBg)
        .clipShape(RoundedRectangle(cornerRadius: 12, style: .continuous))
        .overlay(RoundedRectangle(cornerRadius: 12, style: .continuous).stroke(DS.border, lineWidth: 1))
    }

    // MARK: - Group Board & Winner Crown (`#12619` Slice 2 + `640: A`)

    private var activeGroupBoardCode: String? {
        if let joined = joinedGroupCodeOverride548, DailyGameGroupBoardLogic12619.isValidGroupCode(joined) {
            return joined
        }
        if let groupCode, DailyGameGroupBoardLogic12619.isValidGroupCode(groupCode) {
            return groupCode
        }
        if let group = vm.restoredAccountGame?.metaJson?.groupCode,
           DailyGameGroupBoardLogic12619.isValidGroupCode(group) {
            return group
        }
        return keptGroupCodeState ?? groupStore.keptGroupCode
    }

    private var effectiveGroupDay: String? {
        vm.edition?.day
    }

    private var currentBoardDayPT: String? {
        vm.edition?.day ?? vm.pack?.id
    }

    private func activeBoardDisplayNickname(for groupCode: String? = nil) -> String? {
        if let code = groupCode ?? activeGroupBoardCode,
           let dayPT = currentBoardDayPT,
           groupStore.hasSubmitted(groupCode: code, dayPT: dayPT, packVersion: vm.playedPackVersion),
           let submitted = groupStore.submittedNickname(groupCode: code, dayPT: dayPT) {
            return submitted
        }
        if let code = groupCode ?? activeGroupBoardCode,
           let dayPT = currentBoardDayPT,
           isPendingJoinBoard(for: code, dayPT: dayPT) {
            return nil
        }
        return activeBoardNicknameState
            ?? savedBoardNameState
            ?? groupStore.boardName
    }

    private func isPendingJoinBoard(for targetGroupCode: String?, dayPT: String? = nil) -> Bool {
        guard !vm.isPracticeReplay,
              let code = targetGroupCode,
              DailyGameGroupBoardLogic12619.isValidGroupCode(code),
              let day = dayPT ?? currentBoardDayPT,
              !day.isEmpty else {
            return false
        }
        if vm.restoredAccountGame?.metaJson?.groupCode == code,
           vm.restoredAccountGame?.boardEntryId != nil {
            return false
        }
        if groupStore.hasSubmitted(groupCode: code, dayPT: day, packVersion: vm.playedPackVersion) {
            return false
        }
        let knownPublicSelfId: Int? = {
            if let restoredId = vm.restoredAccountGame?.boardEntryId, restoredId > 0 {
                return restoredId
            }
            if vm.restoredAccountGame == nil,
               case .loaded(let pubBoard) = publicBoardVM.state,
               pubBoard.day == day,
               let meId = pubBoard.me?.entryId,
               meId > 0 {
                return meId
            }
            return nil
        }()
        if case .loaded(let board) = groupBoardVM.state,
           board.groupCode == code,
           board.day == day,
           let knownId = knownPublicSelfId,
           board.entries.contains(where: { $0.entryId == knownId }) {
            return false
        }
        if vm.restoredAccountGame?.boardEntryId != nil {
            return true
        }
        if vm.restoredAccountGame != nil,
           DailyGameGroupBoardLogic12619.isValidGroupCode(groupCode),
           groupCode == code {
            return true
        }
        return groupStore.submittedGroupCodes(dayPT: day).contains {
            groupStore.hasSubmitted(groupCode: $0, dayPT: day, packVersion: vm.playedPackVersion)
        }
    }

    private var currentPublicBoardPage: Int {
        guard case .loaded(let board) = publicBoardVM.state, board.day == currentBoardDayPT else { return 1 }
        return publicBoardVM.currentPage
    }

    private func resolvedGroupBoardSelfNickname555(
        for groupCode: String? = nil,
        dayPT: String? = nil
    ) -> String? {
        let targetDay = dayPT ?? currentBoardDayPT ?? effectiveGroupDay
        if let restored = vm.restoredAccountGame,
           targetDay == nil || restored.dayPt == targetDay {
            return nil
        }
        return activeBoardDisplayNickname(for: groupCode)
    }

    private func verifiedPublicBoardMe555(
        in board: DailyGamePublicBoardResponse12619
    ) -> DailyGamePublicBoardEntry12619? {
        publicBoardVM.verifiedMe555(
            for: board,
            expectedEntryId: currentPlayerPublicBoardEntryId,
            allowWithoutExplicitId: vm.restoredAccountGame == nil
        )
    }

    func currentPlayerGroupEntryId(
        for groupCode: String? = nil,
        dayPT: String? = nil,
        boardEntries: [DailyGameGroupBoardEntry12619]? = nil
    ) -> Int? {
        let code = groupCode ?? activeGroupBoardCode
        let targetDay = dayPT ?? currentBoardDayPT ?? effectiveGroupDay
        let loadedEntries: [DailyGameGroupBoardEntry12619]? = {
            if let boardEntries { return boardEntries }
            if case .loaded(let board) = groupBoardVM.state,
               code == nil || board.groupCode == code,
               targetDay == nil || board.day == targetDay {
                return board.entries
            }
            return nil
        }()
        if let restored = vm.restoredAccountGame,
           targetDay == nil || restored.dayPt == targetDay {
            if let uid = resolvedAccountUserId, !uid.isEmpty,
               let code, let targetDay,
               let sessionId = sessionVerifiedBoardEntryIds555["\(uid)|\(targetDay)|\(code)"]
                   ?? sessionSubmittedGraphEntryIds548["\(uid)|\(targetDay)|\(code)"],
               sessionId > 0 {
                if let loadedEntries {
                    return loadedEntries.contains(where: { $0.entryId == sessionId }) ? sessionId : nil
                }
                return sessionId
            }
            if let restoredId = restored.boardEntryId, restoredId > 0 {
                if let metaGroup = restored.metaJson?.groupCode,
                   !metaGroup.isEmpty,
                   let code,
                   metaGroup != code {
                    return nil
                }
                if let loadedEntries {
                    return loadedEntries.contains(where: { $0.entryId == restoredId }) ? restoredId : nil
                }
                if code == nil || restored.metaJson?.groupCode == code {
                    return restoredId
                }
                return nil
            }
            return nil
        }
        if let code, let targetDay,
           groupStore.hasSubmitted(groupCode: code, dayPT: targetDay, packVersion: vm.playedPackVersion),
           let storedId = groupStore.submittedEntryId(groupCode: code, dayPT: targetDay) {
            return storedId
        }
        guard case .loaded(let board) = groupBoardVM.state,
              code == nil || board.groupCode == code else {
            return nil
        }
        let boardDay = targetDay ?? board.day
        guard groupStore.hasSubmitted(groupCode: board.groupCode, dayPT: boardDay, packVersion: vm.playedPackVersion) else {
            return nil
        }
        let boardNickname = activeBoardDisplayNickname(for: board.groupCode)
        return DailyGamePublicBoardLogic12619.currentPlayerEntryId(
            from: board,
            playerNickname: boardNickname
        )
    }

    private var currentPlayerPublicBoardEntryId: Int? {
        let targetDay = currentBoardDayPT
        if let restored = vm.restoredAccountGame,
           targetDay == nil || restored.dayPt == targetDay {
            if let uid = resolvedAccountUserId, !uid.isEmpty,
               let code = activeGroupBoardCode,
               let day = currentBoardDayPT ?? effectiveGroupDay,
               let sessionId = sessionVerifiedBoardEntryIds555["\(uid)|\(day)|\(code)"],
               sessionId > 0 {
                return sessionId
            }
            if let restoredId = restored.boardEntryId, restoredId > 0 {
                return restoredId
            }
            return nil
        }
        if let stored = currentPlayerGroupEntryId() {
            return stored
        }
        if case .loaded(let pubBoard) = publicBoardVM.state,
           let meEntryId = pubBoard.me?.entryId,
           meEntryId > 0 {
            if groupStore.freshRunGeneration(dayPT: pubBoard.day) == 0 {
                return meEntryId
            }
            if let code = activeGroupBoardCode,
               groupStore.hasSubmitted(groupCode: code, dayPT: pubBoard.day, packVersion: vm.playedPackVersion) {
                return meEntryId
            }
        }
        return nil
    }

    @ViewBuilder
    private var prePlayPublicBoardInlineSection: some View {
        VStack(alignment: .leading, spacing: 10) {
            Button {
                showPrePlayPublicBoard.toggle()
            } label: {
                Text(
                    showPrePlayPublicBoard
                        ? DailyGameCopy12619.publicBoardHideButton
                        : DailyGameCopy12619.publicBoardSeeButton
                )
                .font(.subheadline.weight(.semibold))
                .foregroundStyle(DS.textPrimary)
                .frame(maxWidth: .infinity, minHeight: 40)
                .padding(.horizontal, 14)
                .background(DS.cardBg)
                .clipShape(RoundedRectangle(cornerRadius: 12, style: .continuous))
                .overlay(
                    RoundedRectangle(cornerRadius: 12, style: .continuous)
                        .stroke(DS.border, lineWidth: 1)
                )
            }
            .buttonStyle(.plain)
            .accessibilityIdentifier("dailyGame.prePlayBoardToggle")

            if showPrePlayPublicBoard {
                DailyGamePublicBoardCard12619(
                    vm: publicBoardVM,
                    currentPlayerEntryId: nil,
                    onPageChange: { nextPage in
                        Task {
                            await publicBoardVM.load(day: currentBoardDayPT, page: nextPage, entryId: nil)
                        }
                    },
                    onRetry: {
                        Task {
                            await publicBoardVM.load(
                                day: currentBoardDayPT,
                                page: currentPublicBoardPage,
                                entryId: nil
                            )
                        }
                    },
                    reportController: boardReportController
                )
                .task(id: currentBoardDayPT ?? "") {
                    await publicBoardVM.loadIfNeeded(day: currentBoardDayPT, page: 1, entryId: nil)
                }
            }
        }
    }

    private var prePlayPublicBoardSheetButton: some View {
        Button {
            showPrePlayBoardSheet = true
        } label: {
            Text(DailyGameCopy12619.publicBoardSeeButton)
                .font(.subheadline.weight(.semibold))
                .foregroundStyle(DS.textPrimary)
                .frame(maxWidth: .infinity, minHeight: 40)
                .padding(.horizontal, 14)
                .background(DS.cardBg)
                .clipShape(RoundedRectangle(cornerRadius: 12, style: .continuous))
                .overlay(
                    RoundedRectangle(cornerRadius: 12, style: .continuous)
                        .stroke(DS.border, lineWidth: 1)
                )
        }
        .buttonStyle(.plain)
        .accessibilityIdentifier("dailyGame.prePlayBoardSheetButton")
    }

    private var prePlayPublicBoardSheet: some View {
        NavigationStack {
            ScrollView {
                DailyGamePublicBoardCard12619(
                    vm: publicBoardVM,
                    currentPlayerEntryId: nil,
                    onPageChange: { nextPage in
                        Task {
                            await publicBoardVM.load(day: currentBoardDayPT, page: nextPage, entryId: nil)
                        }
                    },
                    onRetry: {
                        Task {
                            await publicBoardVM.load(
                                day: currentBoardDayPT,
                                page: currentPublicBoardPage,
                                entryId: nil
                            )
                        }
                    },
                    reportController: boardReportController
                )
                .padding(DailyChallengeLayout.pagePadding)
            }
            .background(DS.surface)
            .navigationTitle(DailyGameCopy12619.publicBoardSheetTitle)
            #if os(iOS)
            .navigationBarTitleDisplayMode(.inline)
            #endif
            .toolbar {
                ToolbarItem(placement: .confirmationAction) {
                    Button(DailyGameCopy12619.publicBoardDone) {
                        showPrePlayBoardSheet = false
                    }
                }
            }
            .task(id: currentBoardDayPT ?? "") {
                await publicBoardVM.load(day: currentBoardDayPT, page: 1, entryId: nil)
            }
        }
    }

    private func boardAddScoreTitle(for groupCode: String) -> String? {
        guard !isPostingFinishedScore,
              boardPostError == nil,
              let dayPT = currentBoardDayPT,
              vm.restoredAccountGame?.metaJson?.groupCode != groupCode,
              !groupStore.hasSubmitted(groupCode: groupCode, dayPT: dayPT) else {
            return nil
        }
        return groupBoardVM.submissionError != nil
            ? DailyGameCopy12619.boardTryAgainCTA
            : DailyGameCopy12619.boardAddMyScoreCTA
    }

    @ViewBuilder
    private func pendingJoinBoardPanel858A(groupCode targetCode: String) -> some View {
        let chosenName = savedBoardNameState ?? groupStore.boardName
        VStack(alignment: .leading, spacing: 8) {
            Text(DailyGameCopy12619.alreadyFinishedDayHeading(playerName: chosenName))
                .font(.subheadline.weight(.bold))
                .foregroundStyle(DS.textPrimary)
                .fixedSize(horizontal: false, vertical: true)
            Text(DailyGameCopy12619.alreadyFinishedDayBody)
                .font(.subheadline)
                .foregroundStyle(DS.textSecondaryReadable)
                .fixedSize(horizontal: false, vertical: true)
            if let submissionError = groupBoardVM.submissionError {
                Text(submissionError)
                    .font(.caption.weight(.medium))
                    .foregroundStyle(DS.danger)
                    .fixedSize(horizontal: false, vertical: true)
            }
            Button {
                Task { await addPendingGameToBoard858A(groupCode: targetCode) }
            } label: {
                Text(DailyGameCopy12619.boardAddMyScoreCTA)
                    .font(.subheadline.weight(.bold))
                    .foregroundStyle(DS.textOnAccent)
                    .frame(maxWidth: .infinity, minHeight: 44)
                    .background(DS.blueReadable, in: RoundedRectangle(cornerRadius: 12, style: .continuous))
            }
            .buttonStyle(.plain)
            .disabled(groupBoardVM.isSubmitting || isPostingFinishedScore || isPreparingChallenge || boardPostPackChangedMessage != nil)
            .accessibilityIdentifier("dailyGame12619.groupBoard.addScore")
        }
        .padding(14)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(DS.cardBg)
        .clipShape(RoundedRectangle(cornerRadius: 16, style: .continuous))
        .overlay(
            RoundedRectangle(cornerRadius: 16, style: .continuous)
                .stroke(DS.border, lineWidth: 1)
        )
        .accessibilityElement(children: .contain)
        .accessibilityIdentifier("dailyGame15642.pendingJoinPanel")
    }

    @MainActor
    private func addPendingGameToBoard858A(groupCode targetCode: String) async {
        guard !vm.isPracticeReplay,
              !isPostingFinishedScore,
              !isPreparingChallenge,
              !groupBoardVM.isSubmitting,
              boardPostPackChangedMessage == nil,
              let pack = vm.pack else { return }
        if groupBoardVM.isPackVersionRejected545(packVersion: vm.playedPackVersion, dayPT: vm.edition?.day ?? pack.id) {
            boardPostPackChangedMessage = DailyGameGroupBoardViewModel12619.dailyPackChangedMessage
            boardPostError = nil
            return
        }
        isPostingFinishedScore = true
        defer { isPostingFinishedScore = false }
        let dayPT = vm.edition?.day ?? pack.id
        let hadSubmittedBefore = groupStore.hasSubmitted(groupCode: targetCode, dayPT: dayPT, packVersion: vm.playedPackVersion)
        let cleanAnswers = DailyGameScoring12619.submissionAnswers(pack: pack, answers: vm.answers)
        groupBoardVM.clearSubmissionError()
        if let explicit = savedBoardNameState ?? groupStore.boardName {
            let result = await groupBoardVM.addScoreToBoardDetailed(
                dayPT: dayPT,
                answers: cleanAnswers,
                stepTimes: vm.submissionStepTimes,
                groupCode: targetCode,
                boardName: explicit,
                store: groupStore,
                packVersion: vm.playedPackVersion
            )
            guard !result.staleIgnored else { return }
            if result.packChanged {
                boardPostPackChangedMessage = groupBoardVM.submissionError
                    ?? DailyGameGroupBoardViewModel12619.dailyPackChangedMessage
                boardPostError = nil
                return
            }
            keptGroupCodeState = targetCode
            if result.blockedByNameError {
                draftBoardName = explicit
                boardNamePromptPurpose = .joinBoard
                return
            }
            if result.posted {
                boardPostError = nil
                boardPostPackChangedMessage = nil
                groupBoardVM.recordRecoveredPost()
                savedBoardNameState = groupStore.boardName
                activeBoardNicknameState = groupStore.boardName
                canReloadExistingBoard = true
                lastLoadedBoardKey = "\(targetCode)|\(dayPT)"
                syncWinnerCrownFromLoadedBoard()
                syncBoardEntryIdToAccountIfNeeded(
                    pack: pack,
                    groupCode: targetCode,
                    entryId: groupStore.submittedEntryId(groupCode: targetCode, dayPT: dayPT),
                    isFreshSubmission: !hadSubmittedBefore && groupBoardVM.lastSubmitVerifiedOwnReceipt555
                )
                publicBoardVM.reconcileLoadedBoardWithSnapshots(
                    day: dayPT,
                    entryId: currentPlayerPublicBoardEntryId,
                    groupCode: targetCode,
                    isRestoredAccount: vm.restoredAccountGame != nil
                )
                await publicBoardVM.load(
                    day: dayPT,
                    page: 1,
                    entryId: currentPlayerPublicBoardEntryId,
                    groupCode: targetCode,
                    isRestoredAccount: vm.restoredAccountGame != nil
                )
            }
        } else {
            let result = await groupBoardVM.autoAddFinishedScoreDetailed(
                dayPT: dayPT,
                answers: cleanAnswers,
                stepTimes: vm.submissionStepTimes,
                incomingGroupCode: targetCode,
                store: groupStore,
                packVersion: vm.playedPackVersion
            )
            guard !result.staleIgnored else { return }
            if result.packChanged {
                boardPostPackChangedMessage = groupBoardVM.submissionError
                    ?? DailyGameGroupBoardViewModel12619.dailyPackChangedMessage
                boardPostError = nil
                return
            }
            keptGroupCodeState = result.groupCode
            activeBoardNicknameState = result.nickname
            if result.posted {
                boardPostError = nil
                boardPostPackChangedMessage = nil
                groupBoardVM.recordRecoveredPost()
                canReloadExistingBoard = true
                lastLoadedBoardKey = "\(result.groupCode)|\(dayPT)"
                syncWinnerCrownFromLoadedBoard()
                syncBoardEntryIdToAccountIfNeeded(
                    pack: pack,
                    groupCode: result.groupCode,
                    entryId: groupStore.submittedEntryId(groupCode: result.groupCode, dayPT: dayPT),
                    isFreshSubmission: !hadSubmittedBefore && groupBoardVM.lastSubmitVerifiedOwnReceipt555
                )
                publicBoardVM.reconcileLoadedBoardWithSnapshots(
                    day: dayPT,
                    entryId: currentPlayerPublicBoardEntryId,
                    groupCode: result.groupCode,
                    isRestoredAccount: vm.restoredAccountGame != nil
                )
                await publicBoardVM.load(
                    day: dayPT,
                    page: 1,
                    entryId: currentPlayerPublicBoardEntryId,
                    groupCode: result.groupCode,
                    isRestoredAccount: vm.restoredAccountGame != nil
                )
            }
        }
    }
    private func syncGroupBoardAndWinnerCrown(groupCode activeGroupCode: String, day: String?) async {
        let boardKey = "\(activeGroupCode)|\(day ?? "")"
        let needsLoad: Bool = {
            if case .idle = groupBoardVM.state { return true }
            if canReloadExistingBoard { return true }
            return lastLoadedBoardKey != nil && lastLoadedBoardKey != boardKey
        }()
        if needsLoad {
            await reloadGroupBoardAndCrown(groupCode: activeGroupCode, day: day)
        } else {
            syncWinnerCrownFromLoadedBoard()
        }
    }

    func performFinishedPullRefresh545() async {
        let pubReqBeforePull = publicBoardVM.requestNumber
        let pullStartGroup = liveActiveGroupCode545() ?? activeGroupBoardCode
        if let activeGroupCode = activeGroupBoardCode {
            await reloadGroupBoardAndCrown(groupCode: activeGroupCode, day: effectiveGroupDay)
        } else {
            await vm.reloadIfPacificDayChanged()
        }
        let liveGroupAfterPull = liveActiveGroupCode545() ?? activeGroupBoardCode
        guard publicBoardVM.requestNumber == pubReqBeforePull,
              !publicBoardVM.isRefreshing,
              liveGroupAfterPull == pullStartGroup else {
            return
        }
        await publicBoardVM.load(
            day: currentBoardDayPT,
            page: currentPublicBoardPage,
            entryId: currentPlayerPublicBoardEntryId,
            groupCode: activeGroupBoardCode,
            isRestoredAccount: vm.restoredAccountGame != nil
        )
    }

    private func reloadGroupBoardAndCrown(groupCode activeGroupCode: String, day: String?) async {
        canReloadExistingBoard = true
        lastLoadedBoardKey = "\(activeGroupCode)|\(day ?? "")"
        await groupBoardVM.load(groupCode: activeGroupCode, day: day)
        syncWinnerCrownFromLoadedBoard()
    }

    var isCurrentBoardWinner: Bool {
        guard case .loaded(let board) = groupBoardVM.state else { return false }
        let boardNickname = resolvedGroupBoardSelfNickname555(for: board.groupCode, dayPT: board.day)
        let selfId = currentPlayerGroupEntryId(for: board.groupCode, dayPT: board.day, boardEntries: board.entries)
        let visibleEntries = boardReportController.visibleGroupEntries(
            from: board.entries,
            day: board.day,
            currentPlayerEntryId: selfId,
            currentPlayerNickname: boardNickname
        )
        let hasSubmitted: Bool = {
            if let restored = vm.restoredAccountGame, restored.dayPt == board.day {
                return selfId != nil
            }
            return groupStore.hasSubmitted(
                groupCode: board.groupCode,
                dayPT: board.day,
                packVersion: vm.playedPackVersion
            )
        }()
        return DailyGameGroupBoardLogic12619.isCurrentPlayerDayWinner(
            entries: visibleEntries,
            currentPlayerEntryId: selfId,
            playerNickname: boardNickname,
            hasSubmittedOnThisDevice: hasSubmitted
        )
    }

    private func syncWinnerCrownFromLoadedBoard() {
        guard case .loaded(let board) = groupBoardVM.state else { return }
        groupStore.recordMultiPlayerGroup(
            groupCode: board.groupCode,
            dayPT: board.day,
            entryCount: board.entries.count
        )
        _ = crownSwitch.recordGroupStanding(
            dayPT: board.day,
            isDayGroupWinner: isCurrentBoardWinner
        )
    }

    private func applyWinnerCrownFromOffer() {
        guard !crownOfferApplying else { return }
        crownOfferApplying = true
        crownOfferError = nil
        Task { @MainActor in
            do {
                let outcome = try await crownSwitch.applyCrownIcon()
                if outcome == .appliedCrown || outcome == .alreadyWearingCrown {
                    crownOfferAppliedInSession = true
                }
            } catch {
                crownOfferError = DailyGameCopy12619.crownOfferError
            }
            crownOfferApplying = false
        }
    }

    var hasSentFinishedScoreToBoard: Bool {
        if vm.restoredAccountGame != nil { return true }
        if let code = activeGroupBoardCode,
           let dayPT = currentBoardDayPT,
           groupStore.hasSubmitted(groupCode: code, dayPT: dayPT, packVersion: vm.playedPackVersion) {
            return true
        }
        return false
    }

    private var isActiveBoardReadFailed: Bool {
        if activeGroupBoardCode != nil {
            if case .failed = groupBoardVM.state { return true }
            return false
        }
        if case .failed = publicBoardVM.state { return true }
        return false
    }

    private var postResultBoardContextLine: String? {
        let targetDay = effectiveGroupDay ?? currentBoardDayPT
        if let activeGroupCode = activeGroupBoardCode {
            guard case .loaded(let board) = groupBoardVM.state,
                  board.groupCode == activeGroupCode,
                  targetDay == nil || board.day == targetDay else {
                return nil
            }
            let sender = boardReportController.visibleSenderNickname(
                groupStore.senderNickname(forGroupCode: activeGroupCode)
            )
            let resolvedSelfId = currentPlayerGroupEntryId(
                for: activeGroupCode,
                dayPT: targetDay,
                boardEntries: board.entries
            )
            let rows = boardReportController.visibleGroupRows(
                from: board.entries,
                day: board.day,
                currentPlayerEntryId: resolvedSelfId,
                currentPlayerNickname: activeBoardDisplayNickname(for: activeGroupCode),
                senderNickname: sender
            )
            let pending = isPendingJoinBoard(for: activeGroupCode, dayPT: targetDay)
            let selfRow = rows.first(where: { $0.isSelf })
            if !pending, let selfRow {
                let ownNorm = selfRow.ranked.entry.nickname
                    .trimmingCharacters(in: .whitespacesAndNewlines)
                    .lowercased()
                if let sender, !sender.isEmpty, sender.lowercased() != ownNorm {
                    return DailyGameCopy12619.postResultBoardInviteContext(sender: sender)
                }
                return DailyGameCopy12619.postResultBoardContext(
                    dayPT: targetDay ?? board.day,
                    isToday: vm.isShowingTodaysDaily
                )
            }
            if pending, let sender, !sender.isEmpty {
                return DailyGameCopy12619.postResultBoardInviteContext(sender: sender)
            }
            return nil
        }
        guard case .loaded(let pubBoard) = publicBoardVM.state,
              targetDay == nil || pubBoard.day == targetDay else {
            return nil
        }
        let verifiedMe = verifiedPublicBoardMe555(in: pubBoard)
        let selfId = currentPlayerPublicBoardEntryId
        let hasSelfRow = (selfId != nil && (verifiedMe?.entryId == selfId || pubBoard.entries.contains(where: { $0.entryId == selfId })))
            || (selfId == nil && verifiedMe != nil)
        return hasSelfRow
            ? DailyGameCopy12619.postResultBoardContext(
                dayPT: targetDay ?? pubBoard.day,
                isToday: vm.isShowingTodaysDaily
            )
            : nil
    }

    private var isPublicBoardLoading: Bool {
        if case .loading = publicBoardVM.state {
            return true
        }
        return false
    }

    private var isGroupBoardLoading: Bool {
        if case .loading = groupBoardVM.state {
            return true
        }
        return false
    }

    private var currentSummaryHoldSlotKey: String {
        vm.pack?.id ?? ""
    }

    private var reservedPostResultBoardContextLine14341: String? {
        if let activeGroupCode = activeGroupBoardCode {
            if case .loaded = groupBoardVM.state,
               !isPostingFinishedScore,
               heldSoloContextSlotKey != currentSummaryHoldSlotKey {
                return nil
            }
            let sender = boardReportController.visibleSenderNickname(
                groupStore.senderNickname(forGroupCode: activeGroupCode)
            )
            let ownNorm = (activeBoardDisplayNickname(for: activeGroupCode) ?? "")
                .trimmingCharacters(in: .whitespacesAndNewlines)
                .lowercased()
            if let sender, !sender.isEmpty, sender.lowercased() != ownNorm {
                return DailyGameCopy12619.postResultBoardInviteContext(sender: sender)
            }
            return DailyGameCopy12619.postResultBoardSoloContext
        }
        guard heldSoloContextSlotKey == currentSummaryHoldSlotKey
            || isPostingFinishedScore
            || isPublicBoardLoading else {
            return nil
        }
        return DailyGameCopy12619.postResultBoardSoloContext
    }

    // MARK: - Post-Result Cards (`627: A` & `633`)

    private var resolvedAccountUserId: String? {
        guard isSignedIn else { return nil }
        let trimmed = accountUserId?.trimmingCharacters(in: .whitespacesAndNewlines)
        return (trimmed?.isEmpty == false) ? trimmed : "signed-in"
    }

    func buildFinishedSyncPayload(
        pack: DailyGamePack12619,
        source: String,
        overrideBoardEntryId: Int? = nil,
        overrideGroupCode: String? = nil
    ) -> DailyGameSyncSavePayload15290 {
        let resolvedBoardEntryId = overrideBoardEntryId ?? currentPlayerPublicBoardEntryId
        return DailyGameAccountSyncBuilder15290.buildDailyPayload(
            pack: pack,
            dayPT: vm.edition?.day ?? pack.id,
            answers: vm.answers,
            stepTimes: vm.stepTimes,
            boardEntryId: resolvedBoardEntryId,
            groupCode: overrideGroupCode ?? (resolvedBoardEntryId != nil ? activeGroupBoardCode : nil),
            source: source,
            packVersion: vm.playedPackVersion
        )
    }

    func syncBoardEntryIdToAccountIfNeeded(
        pack: DailyGamePack12619,
        groupCode: String,
        entryId: Int?,
        isFreshSubmission: Bool = false
    ) {
        guard isSignedIn, !vm.isPracticeReplay else { return }
        let dayPT = vm.edition?.day ?? pack.id
        let uid = resolvedAccountUserId
        if isFreshSubmission, let entryId, entryId > 0, let uid, !uid.isEmpty {
            sessionSubmittedGraphEntryIds548["\(uid)|\(dayPT)|\(groupCode)"] = entryId
            sessionVerifiedBoardEntryIds555["\(uid)|\(dayPT)|\(groupCode)"] = entryId
        }
        if vm.restoredAccountGame != nil && !isFreshSubmission {
            return
        }
        guard vm.restoredAccountGame == nil || vm.restoredAccountGame?.boardEntryId == nil else { return }
        let resolvedEntryId: Int? = {
            if let entryId, entryId > 0 { return entryId }
            guard vm.restoredAccountGame == nil else { return nil }
            return groupStore.submittedEntryId(groupCode: groupCode, dayPT: dayPT)
                ?? currentPlayerPublicBoardEntryId
        }()
        guard let resolvedEntryId, resolvedEntryId > 0 else { return }
        if let uid, !uid.isEmpty {
            sessionVerifiedBoardEntryIds555["\(uid)|\(dayPT)|\(groupCode)"] = resolvedEntryId
        }
        accountSyncController.restorePendingState(dayPT: pack.id, isSignedIn: true, userId: uid)
        let payload = buildFinishedSyncPayload(
            pack: pack,
            source: "live",
            overrideBoardEntryId: resolvedEntryId,
            overrideGroupCode: groupCode
        )
        accountSyncController.saveFinishedDaily(payload: payload, isSignedIn: true, userId: uid)
    }

    @MainActor
    private func handleForegroundActivationTrack3() {
        vm.flushPendingBackTomorrowIfNeeded(isSignedIn: isSignedIn)
        if isSignedIn {
            accountSyncController.flushPendingIfNeeded(isSignedIn: true, userId: resolvedAccountUserId)
        }
        if vm.phase == .finished, boardPostError != nil, let pack = vm.pack {
            Task { await autoSyncFinishedBoard(pack: pack) }
        }
    }

    @MainActor
    private func waitForNetworkReconnect(label: String) async -> Bool {
        let monitor = NWPathMonitor()
        let queue = DispatchQueue(label: label)
        var sawOffline = false
        let stream = AsyncStream<NWPath.Status> { continuation in
            monitor.pathUpdateHandler = { path in
                continuation.yield(path.status)
            }
            continuation.onTermination = { _ in
                monitor.cancel()
            }
            monitor.start(queue: queue)
        }
        for await status in stream {
            if Task.isCancelled { break }
            if status != .satisfied {
                sawOffline = true
            } else if sawOffline {
                monitor.cancel()
                return true
            }
        }
        monitor.cancel()
        return false
    }

    @MainActor
    private func monitorAccountSyncReconnect15290() async {
        guard await waitForNetworkReconnect(label: "com.bainluck.daily-sync-reconnect") else { return }
        accountSyncController.flushPendingIfNeeded(isSignedIn: true, userId: resolvedAccountUserId)
    }

    @MainActor
    private func monitorBoardPostReconnectTrack3(pack: DailyGamePack12619) async {
        guard await waitForNetworkReconnect(label: "com.bainluck.daily-board-post-reconnect"),
              vm.phase == .finished,
              boardPostError != nil else {
            return
        }
        await autoSyncFinishedBoard(pack: pack)
    }

    @ViewBuilder
    private var backTomorrowCard: some View {
        VStack(alignment: .leading, spacing: 10) {
            Text(DailyGameCopy12619.backTomorrowPrompt)
                .font(.subheadline.weight(.bold))
                .foregroundStyle(DS.textPrimary)

            Group {
                if dynamicTypeSize.isAccessibilitySize {
                    VStack(spacing: 8) {
                        backTomorrowOptionButtons
                    }
                } else {
                    HStack(spacing: 8) {
                        backTomorrowOptionButtons
                    }
                }

                if let chosen = vm.backTomorrowChoice {
                    if vm.backTomorrowSyncState == .failed && isSignedIn {
                        Button {
                            vm.retryPendingBackTomorrow(isSignedIn: isSignedIn)
                        } label: {
                            Text(DailyGameCopy12619.cardRatingNotSaved)
                                .font(.caption.weight(.medium))
                                .foregroundStyle(DS.textPrimary)
                                .fixedSize(horizontal: false, vertical: true)
                                .frame(maxWidth: .infinity, alignment: .leading)
                        }
                        .buttonStyle(.plain)
                        .accessibilityIdentifier("dailyGame12619.backTomorrow.notSavedRetry")
                    } else if chosen == .yes {
                        backTomorrowChecklistView
                    } else {
                        HStack(spacing: 6) {
                            Image(systemName: "checkmark.circle.fill")
                                .font(.caption)
                                .foregroundStyle(DS.blueReadable)
                            Text(DailyGameCopy12619.backTomorrowConfirmation(for: chosen))
                                .font(.caption.weight(.medium))
                                .foregroundStyle(DS.textSecondaryReadable)
                                .fixedSize(horizontal: false, vertical: true)
                        }
                        .accessibilityIdentifier("dailyGame12619.backTomorrow.confirmation")
                    }
                }
            }
        }
        .padding(14)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(DS.cardBg)
        .clipShape(RoundedRectangle(cornerRadius: 16, style: .continuous))
        .overlay(
            RoundedRectangle(cornerRadius: 16, style: .continuous)
                .stroke(DS.border, lineWidth: 1)
        )
        .accessibilityElement(children: .contain)
        .accessibilityIdentifier("dailyGame12619.backTomorrowCard")
    }

    @MainActor
    private func monitorBackTomorrowReconnect() async {
        let monitor = NWPathMonitor()
        let queue = DispatchQueue(label: "com.bainluck.back-tomorrow-reconnect")
        var sawOffline = false
        let stream = AsyncStream<NWPath.Status> { continuation in
            monitor.pathUpdateHandler = { path in
                continuation.yield(path.status)
            }
            continuation.onTermination = { _ in
                monitor.cancel()
            }
            monitor.start(queue: queue)
        }
        for await status in stream {
            if Task.isCancelled { break }
            if status != .satisfied {
                sawOffline = true
            } else if sawOffline {
                vm.flushPendingBackTomorrowIfNeeded(isSignedIn: true)
                break
            }
        }
        monitor.cancel()
    }

    @ViewBuilder
    private var backTomorrowOptionButtons: some View {
        ForEach(DailyGameBackTomorrowChoice12619.allCases) { choice in
            let isSelected = vm.backTomorrowChoice == choice
            Button {
                vm.selectBackTomorrow(choice, isSignedIn: isSignedIn)
            } label: {
                Text(DailyGameCopy12619.backTomorrowChoiceLabel(choice))
                    .font(.subheadline.weight(.semibold))
                    .frame(maxWidth: .infinity)
                    .padding(.vertical, 10)
                    .padding(.horizontal, 12)
                    .foregroundStyle(isSelected ? Color.white : DS.textPrimary)
                    .background(
                        RoundedRectangle(cornerRadius: 12, style: .continuous)
                            .fill(isSelected ? DS.blueReadable : DS.surface)
                    )
                    .overlay(
                        RoundedRectangle(cornerRadius: 12, style: .continuous)
                            .stroke(isSelected ? DS.blueReadable : DS.border, lineWidth: 1)
                    )
            }
            .buttonStyle(.plain)
            .accessibilityIdentifier("dailyGame12619.backTomorrow.\(choice.rawValue)")
        }
    }

    private var isChecklistReminderDone: Bool {
        notificationsAuthorizedState && morningReminderEnabledState
    }

    private var backTomorrowChecklistDoneCount: Int {
        (isSignedIn ? 1 : 0)
            + (isChecklistReminderDone ? 1 : 0)
            + (vm.hasSentChallengeToday ? 1 : 0)
    }

    @ViewBuilder
    private var backTomorrowChecklistView: some View {
        let doneCount = backTomorrowChecklistDoneCount
        let allDone = doneCount == 3
        VStack(alignment: .leading, spacing: 12) {
            Divider()
                .overlay(DS.border)

            Group {
                if dynamicTypeSize.isAccessibilitySize {
                    VStack(alignment: .leading, spacing: 2) {
                        Text(DailyGameCopy12619.backTomorrowChecklistHeading)
                            .font(.subheadline.weight(.bold))
                            .foregroundStyle(DS.textPrimary)
                            .fixedSize(horizontal: false, vertical: true)
                        Text(DailyGameCopy12619.backTomorrowChecklistCount(done: doneCount))
                            .font(.caption.weight(.bold).monospacedDigit())
                            .foregroundStyle(DS.textSecondaryReadable)
                            .accessibilityIdentifier("dailyGame12619.backTomorrow.checklistCount")
                    }
                } else {
                    HStack(alignment: .firstTextBaseline, spacing: 8) {
                        Text(DailyGameCopy12619.backTomorrowChecklistHeading)
                            .font(.subheadline.weight(.bold))
                            .foregroundStyle(DS.textPrimary)
                            .fixedSize(horizontal: false, vertical: true)
                        Spacer(minLength: 8)
                        Text(DailyGameCopy12619.backTomorrowChecklistCount(done: doneCount))
                            .font(.caption.weight(.bold).monospacedDigit())
                            .foregroundStyle(DS.textSecondaryReadable)
                            .accessibilityIdentifier("dailyGame12619.backTomorrow.checklistCount")
                    }
                }
            }

            DailyGameChecklistRowView728(
                showStatusCircle: true,
                isDone: isSignedIn,
                showActionButton: !allDone && !isSignedIn,
                title: DailyGameCopy12619.checklistSignInTitle,
                line: DailyGameCopy12619.checklistSignInLine,
                cta: DailyGameCopy12619.checklistSignInCTA,
                isBusy: isSignInBusy || isSigningIn,
                isEnabled: true,
                buttonAccessibilityId: "dailyGame12619.backTomorrow.checklist.signIn",
                onTap: triggerChecklistSignIn
            )
            .accessibilityIdentifier("dailyGame12619.backTomorrow.checklistRow.signIn")

            if showChecklistSignInChoices && !isSignedIn && !allDone {
                signInProviderButtons(
                    appleAccessibilityId: "dailyGame12619.backTomorrow.checklist.appleSignIn",
                    googleAccessibilityId: "dailyGame12619.backTomorrow.checklist.googleSignIn",
                    leadingPadding: 28
                )
            }

            DailyGameChecklistRowView728(
                showStatusCircle: true,
                isDone: isChecklistReminderDone,
                showActionButton: !allDone && !isChecklistReminderDone,
                title: DailyGameCopy12619.checklistNotificationsTitle,
                line: DailyGameCopy12619.checklistNotificationsLine,
                cta: DailyGameCopy12619.checklistNotificationsCTA,
                isBusy: isReminderBusy,
                isEnabled: true,
                buttonAccessibilityId: "dailyGame12619.backTomorrow.checklist.notifications",
                onTap: triggerChecklistReminderOptIn
            )
            .accessibilityIdentifier("dailyGame12619.backTomorrow.checklistRow.notifications")
            if reminderSchedulingFailed {
                Text("Couldn’t turn on the reminder. Try again.").font(.footnote)
            } else if let reminderPermissionNote, !notificationsAuthorizedState {
                Text(reminderPermissionNote).font(.footnote)
            }

            DailyGameChecklistRowView728(
                showStatusCircle: true,
                isDone: vm.hasSentChallengeToday,
                showActionButton: !allDone && !vm.hasSentChallengeToday,
                title: DailyGameCopy12619.checklistChallengeTitle,
                line: DailyGameCopy12619.checklistChallengeLine,
                cta: DailyGameCopy12619.checklistChallengeCTA,
                isBusy: isPreparingChallenge || groupBoardVM.isSubmitting,
                isEnabled: true,
                buttonAccessibilityId: "dailyGame12619.backTomorrow.checklist.challenge",
                onTap: triggerChecklistChallengeSend
            )
            .accessibilityIdentifier("dailyGame12619.backTomorrow.checklistRow.challenge")
        }
        .accessibilityElement(children: .contain)
        .accessibilityIdentifier("dailyGame12619.backTomorrow.checklist")
    }

    private func signInProviderButtons(
        appleAccessibilityId: String,
        googleAccessibilityId: String,
        leadingPadding: CGFloat = 0
    ) -> some View {
        VStack(alignment: .leading, spacing: 8) {
            Button {
                onClearAuthError()
                onAppleSignIn()
            } label: {
                HStack(spacing: 8) {
                    Image(systemName: "apple.logo")
                        .font(.subheadline.weight(.semibold))
                    Text(PlayDoorCopy14973.appleSignInButton)
                        .font(.subheadline.weight(.semibold))
                        .fixedSize(horizontal: false, vertical: true)
                }
                .padding(.horizontal, 12)
                .padding(.vertical, 12)
                .frame(maxWidth: .infinity, minHeight: 44)
                .foregroundStyle(Color.white)
                .background(Color.black, in: RoundedRectangle(cornerRadius: 12, style: .continuous))
                .overlay(
                    RoundedRectangle(cornerRadius: 12, style: .continuous)
                        .strokeBorder(colorScheme == .dark ? Color.white.opacity(0.22) : Color.clear, lineWidth: 1)
                )
            }
            .buttonStyle(.plain)
            .disabled(isSigningIn)
            .accessibilityIdentifier(appleAccessibilityId)

            Button {
                onClearAuthError()
                onGoogleSignIn()
            } label: {
                HStack(spacing: 8) {
                    Image(systemName: "g.circle.fill")
                        .font(.subheadline.weight(.semibold))
                    Text(PlayDoorCopy14973.googleSignInButton)
                        .font(.subheadline.weight(.semibold))
                        .fixedSize(horizontal: false, vertical: true)
                }
                .padding(.horizontal, 12)
                .padding(.vertical, 12)
                .frame(maxWidth: .infinity, minHeight: 44)
                .foregroundStyle(DS.textPrimary)
                .background(DS.surface, in: RoundedRectangle(cornerRadius: 12, style: .continuous))
                .overlay(
                    RoundedRectangle(cornerRadius: 12, style: .continuous)
                        .stroke(DS.border, lineWidth: 1)
                )
            }
            .buttonStyle(.plain)
            .disabled(isSigningIn)
            .accessibilityIdentifier(googleAccessibilityId)

            if let authErrorMessage, !authErrorMessage.isEmpty {
                Text(authErrorMessage)
                    .font(.caption)
                    .foregroundStyle(DS.danger)
                    .fixedSize(horizontal: false, vertical: true)
            }
        }
        .padding(.leading, leadingPadding)
    }

    @MainActor
    private func refreshNotificationAuthorizationState() async {
        if initialNotificationsAuthorized == nil {
            let settings = await UNUserNotificationCenter.current().notificationSettings()
            notificationsAuthorizedState = GameAlertsPreference13083.isNotificationAuthorized(settings.authorizationStatus)
        }
        if initialMorningReminderEnabled == nil {
            morningReminderEnabledState = morningReminder.isEnabled
        }
    }

    private func triggerChecklistSignIn() {
        if onRequestSignIn != nil {
            triggerAccountSignIn()
        } else {
            showChecklistSignInChoices.toggle()
        }
    }

    @MainActor
    @discardableResult
    static func performChecklistReminderOptIn728(
        notificationsAuthorized: Bool,
        vm: DailyGameViewModel12619,
        isSignedIn: Bool,
        playedToday: Bool,
        onRequestReminder: (() async throws -> Bool)?,
        morningReminder: DailyGameMorningReminder14725 = .shared,
        fallbackPermissionRequester: () async -> Bool = {
            let status = await GameAlertsPreference13083.shared.optInAndRequestPermission()
            return GameAlertsPreference13083.isNotificationAuthorized(status)
        }
    ) async -> (accepted: Bool, authorized: Bool, reminderEnabled: Bool) {
        if notificationsAuthorized {
            morningReminder.setEnabled(true)
            guard await morningReminder.sync(playedToday: playedToday, streak: vm.currentStreak) else {
                morningReminder.setEnabled(false)
                return (false, true, false)
            }
            vm.recordReminderOutcome(accepted: true)
            vm.advancePostResultAsk(isSignedIn: isSignedIn)
            return (true, true, morningReminder.isEnabled)
        }
        var authorizedDuringRequest = false
        let accepted = await performReminderOptIn14725(
            vm: vm,
            isSignedIn: isSignedIn,
            playedToday: playedToday,
            onRequestReminder: onRequestReminder,
            morningReminder: morningReminder,
            fallbackPermissionRequester: fallbackPermissionRequester,
            onSchedulingFailure: { authorizedDuringRequest = true }
        )
        return (accepted, accepted || authorizedDuringRequest, accepted && morningReminder.isEnabled)
    }

    private var shouldShowComeBackReminderAsk15642: Bool {
        guard vm.isShowingTodaysDaily, !comeBackAskDismissed15642 else { return false }
        return comeBackAskAcceptedInSession15642 || !isChecklistReminderDone
    }

    private var comeBackReminderStatusNote15642: String? {
        if reminderSchedulingFailed {
            return "Couldn’t turn on the reminder. Try again."
        }
        if let reminderPermissionNote, !notificationsAuthorizedState {
            return reminderPermissionNote
        }
        return nil
    }

    private func resetRivalsIfDayChanged15273(to newDay: String?) {
        if let crowdDay15273, crowdDay15273 != newDay {
            crowd15273 = nil
            self.crowdDay15273 = nil
        }
        if let botsDay15273, botsDay15273 != newDay {
            bots15273 = []
            self.botsDay15273 = nil
        }
        if let livePulseDay15273, livePulseDay15273 != newDay {
            livePulse15273 = nil
            self.livePulseDay15273 = nil
        }
    }

    private func triggerComeBackReminderOptIn15642() {
        guard !isReminderBusy else { return }
        isReminderBusy = true
        reminderSchedulingFailed = false
        reminderPermissionNote = nil
        Task {
            defer { isReminderBusy = false }
            let result = await Self.performChecklistReminderOptIn728(
                notificationsAuthorized: notificationsAuthorizedState,
                vm: vm,
                isSignedIn: isSignedIn,
                playedToday: vm.hasPlayedCurrentPacificDay,
                onRequestReminder: onRequestReminder,
                morningReminder: morningReminder
            )
            if result.authorized {
                notificationsAuthorizedState = true
            } else {
                await showReminderPermissionNote()
            }
            morningReminderEnabledState = result.reminderEnabled
            reminderSchedulingFailed = result.authorized && !result.reminderEnabled
            if result.accepted && result.reminderEnabled {
                comeBackAskAcceptedInSession15642 = true
            }
        }
    }

    private func triggerChecklistReminderOptIn() {
        guard !isReminderBusy else { return }
        isReminderBusy = true
        reminderSchedulingFailed = false
        reminderPermissionNote = nil
        Task {
            defer { isReminderBusy = false }
            let result = await Self.performChecklistReminderOptIn728(
                notificationsAuthorized: notificationsAuthorizedState,
                vm: vm,
                isSignedIn: isSignedIn,
                playedToday: vm.hasPlayedCurrentPacificDay,
                onRequestReminder: onRequestReminder,
                morningReminder: morningReminder
            )
            if result.authorized {
                notificationsAuthorizedState = true
            } else {
                await showReminderPermissionNote()
            }
            morningReminderEnabledState = result.reminderEnabled
            reminderSchedulingFailed = result.authorized && !result.reminderEnabled
        }
    }

    @MainActor
    private func showReminderPermissionNote() async {
        let settings = await UNUserNotificationCenter.current().notificationSettings()
        reminderPermissionNote = settings.authorizationStatus == .denied
            ? "Notifications are off. You can turn them on in Settings."
            : "Couldn’t turn on the reminder. Try again."
    }

    private var needsSendNameAsk15642: Bool {
        let activeNick = activeBoardDisplayNickname()
        let hasExplicitNameOnActiveBoard = activeNick.map { !DailyGameCopy12619.isStandInBoardNickname($0) } ?? false
        return !groupStore.hasExplicitBoardName
            && savedBoardNameState == nil
            && !hasExplicitNameOnActiveBoard
            && !sendNameAsked15642
            && !groupStore.hasAnsweredSendNameAsk
    }

    private func openSendNameAsk15642(origin: SendNameAskOrigin15642) {
        sendNameDraft15642 = groupStore.prefilledChangeName(signedInGivenName: playerName)
        sendNameError15642 = nil
        groupBoardVM.clearSubmissionError()
        sendNameAskOrigin15642 = origin
    }

    private func handleChallengeSendTap15642(origin: SendNameAskOrigin15642) {
        if needsSendNameAsk15642 {
            openSendNameAsk15642(origin: origin)
            return
        }
        let shareName = activeBoardDisplayNickname()
            ?? groupStore.effectiveBoardName()
        Task { await runChallengeSend(usingName: shareName, persistExplicitName: groupStore.hasExplicitBoardName) }
    }

    private func triggerChecklistChallengeSend() {
        handleChallengeSendTap15642(origin: .hero)
    }

    @ViewBuilder
    private func statsSlotSlot15642(pack: DailyGamePack12619) -> some View {
        let dayPossessive = vm.isShowingTodaysDaily ? "today's" : "this game's"
        DailyGameStatsSlotCard15642(
            isSignedIn: isSignedIn,
            stats: vm.restoredAccountStats15594,
            isLoading: isLoadingStatsSlot15642,
            loadFailed: vm.accountStatsLoadFailed15594,
            dayPossessive: dayPossessive,
            isSigningIn: isSigningIn,
            authErrorMessage: authErrorMessage,
            onClearAuthError: onClearAuthError,
            onAppleSignIn: onAppleSignIn,
            onGoogleSignIn: onGoogleSignIn,
            onRetryStats: {
                Task { await refreshStatsSlot15642(pack: pack, force: true) }
            }
        )
    }

    @MainActor
    private func refreshStatsSlot15642(pack: DailyGamePack12619, force: Bool) async {
        guard isSignedIn, !vm.isPracticeReplay else { return }
        guard force || vm.restoredAccountStats15594 == nil || vm.accountStatsLoadFailed15594 else { return }
        if vm.restoredAccountStats15594 == nil || force {
            isLoadingStatsSlot15642 = true
        }
        defer { isLoadingStatsSlot15642 = false }
        let dayPT = vm.edition?.day ?? pack.id
        await vm.refreshAccountStats15594(dayPT: dayPT, completedToday: vm.isShowingTodaysDaily, force: force)
    }

    private var sendNameAskInlineCard15642: some View {
        DailyGameSendNameAskCard15642(
            draft: $sendNameDraft15642,
            isBusy: isPreparingChallenge || groupBoardVM.isSubmitting,
            serverError: sendNameError15642,
            dayPT: currentBoardDayPT,
            isToday: vm.isShowingTodaysDaily,
            onClearError: {
                if sendNameError15642 != nil { sendNameError15642 = nil }
                groupBoardVM.clearSubmissionError()
            },
            onSaveAndSend: {
                Task { await saveNameAndSendChallenge15642() }
            },
            onSkip: {
                skipNameAndSendChallenge15642()
            }
        )
    }

    @ViewBuilder
    private func unnamedBoardRenameSlot858A(
        pack: DailyGamePack12619,
        summaryDayHoldSlotKey: String
    ) -> some View {
        if !vm.isPracticeReplay,
           let activeCode = activeGroupBoardCode,
           !isPendingJoinBoard(for: activeCode) {
            let dayPT = vm.edition?.day ?? pack.id
            let hasCurrentRunReceipt = groupStore.hasSubmitted(groupCode: activeCode, dayPT: dayPT, packVersion: vm.playedPackVersion)
            let hasExplicitName = groupStore.hasExplicitBoardName || savedBoardNameState != nil
            let entryId = hasCurrentRunReceipt ? groupStore.submittedEntryId(groupCode: activeCode, dayPT: dayPT) : nil
            let entryKey = hasCurrentRunReceipt ? groupStore.submittedEntryKey(groupCode: activeCode, dayPT: dayPT) : nil
            let standInName = activeBoardDisplayNickname(for: activeCode)
            let showRealCard = !hasExplicitName
                && entryId != nil
                && entryKey != nil
                && standInName.map { DailyGameCopy12619.isStandInBoardNickname($0) } == true
            let reservePlaceholder = !showRealCard
                && !hasExplicitName
                && heldUnnamedRenameSlotKey858A == summaryDayHoldSlotKey
                && (isPostingFinishedScore || boardPostError != nil)
            if showRealCard, let standInName {
                DailyGameUnnamedBoardRenameCard858A(
                    standInName: standInName,
                    dayPT: dayPT,
                    isToday: vm.isShowingTodaysDaily,
                    draft: $unnamedRenameDraft858A,
                    isBusy: isRenamingUnnamed858A || groupBoardVM.isSubmitting,
                    serverError: unnamedRenameError858A,
                    onClearError: {
                        if unnamedRenameError858A != nil { unnamedRenameError858A = nil }
                        groupBoardVM.clearSubmissionError()
                    },
                    onSave: {
                        Task { await submitUnnamedBoardRename858A(groupCode: activeCode, dayPT: dayPT, pack: pack) }
                    }
                )
            } else if reservePlaceholder {
                DailyGameUnnamedBoardRenameCard858A(
                    standInName: "Player 0000",
                    dayPT: dayPT,
                    isToday: vm.isShowingTodaysDaily,
                    draft: .constant(""),
                    isBusy: false,
                    serverError: nil,
                    onClearError: {},
                    onSave: {}
                )
                .hidden()
                .accessibilityHidden(true)
            }
        }
    }

    @MainActor
    private func submitUnnamedBoardRename858A(
        groupCode: String,
        dayPT: String,
        pack: DailyGamePack12619
    ) async {
        guard !vm.isPracticeReplay, !isRenamingUnnamed858A else { return }
        guard DailyGameChallengeLink639A.isAllowedNicknameChars(unnamedRenameDraft858A),
              let cleaned = DailyGameChallengeLink639A.cleanNickname(unnamedRenameDraft858A),
              cleaned.lowercased() != "you" else {
            unnamedRenameError858A = DailyGameCopy12619.sendNameInvalidError
            return
        }
        isRenamingUnnamed858A = true
        defer { isRenamingUnnamed858A = false }
        let res = await groupBoardVM.renameBoardEntry(
            groupCode: groupCode,
            dayPT: dayPT,
            rawName: unnamedRenameDraft858A,
            store: groupStore
        )
        if !res.renamed {
            if groupBoardVM.lastSubmitWasPackChanged {
                boardPostPackChangedMessage = groupBoardVM.submissionError
                    ?? DailyGameGroupBoardViewModel12619.dailyPackChangedMessage
                boardPostError = nil
            }
            unnamedRenameError858A = groupBoardVM.submissionError ?? "Could not update your name right now."
            return
        }
        unnamedRenameDraft858A = ""
        unnamedRenameError858A = nil
        savedBoardNameState = groupStore.boardName ?? res.nickname
        activeBoardNicknameState = res.nickname
        sendNameAsked15642 = true
        syncWinnerCrownFromLoadedBoard()
        syncBoardEntryIdToAccountIfNeeded(
            pack: pack,
            groupCode: groupCode,
            entryId: groupStore.submittedEntryId(groupCode: groupCode, dayPT: dayPT)
        )
        await publicBoardVM.load(
            day: dayPT,
            page: 1,
            entryId: currentPlayerPublicBoardEntryId,
            groupCode: groupCode,
            isRestoredAccount: vm.restoredAccountGame != nil
        )
    }

    @MainActor
    private func saveNameAndSendChallenge15642() async {
        guard !vm.isPracticeReplay else { return }
        guard !isPreparingChallenge, !isPostingFinishedScore, !groupBoardVM.isSubmitting else { return }
        if let packChanged = boardPostPackChangedMessage {
            sendNameError15642 = packChanged
            return
        }
        guard let pack = vm.pack else { return }
        if groupBoardVM.isPackVersionRejected545(packVersion: vm.playedPackVersion, dayPT: vm.edition?.day ?? pack.id) {
            let msg = DailyGameGroupBoardViewModel12619.dailyPackChangedMessage
            boardPostPackChangedMessage = msg
            boardPostError = nil
            sendNameError15642 = msg
            return
        }
        guard DailyGameChallengeLink639A.isAllowedNicknameChars(sendNameDraft15642),
              DailyGameChallengeLink639A.cleanNickname(sendNameDraft15642) != nil else {
            sendNameError15642 = DailyGameCopy12619.sendNameInvalidError
            return
        }

        let dayPT = vm.edition?.day ?? pack.id
        AnalyticsService.trackGuessResultsTap(
            guessDay: dayPT,
            tapTarget: "send_name_save",
            hasGroup: activeGroupBoardCode != nil,
            isLegacyPack: false
        )

        challengeShareFailed = false
        isPreparingChallenge = true
        defer { isPreparingChallenge = false }

        let cleanAnswers = DailyGameScoring12619.submissionAnswers(pack: pack, answers: vm.answers)
        let joinedOverride = DailyGameGroupBoardLogic12619.isValidGroupCode(joinedGroupCodeOverride548)
            ? joinedGroupCodeOverride548
            : nil
        let restoredGroupCode = DailyGameGroupBoardLogic12619.isValidGroupCode(vm.restoredAccountGame?.metaJson?.groupCode)
            ? vm.restoredAccountGame?.metaJson?.groupCode
            : nil
        let incoming = joinedOverride
            ?? (DailyGameGroupBoardLogic12619.isValidGroupCode(groupCode) ? groupCode : nil)
            ?? restoredGroupCode
            ?? keptGroupCodeState
        let preSubmitCode = incoming ?? groupStore.keptGroupCode
        let hadSubmittedBefore = preSubmitCode.map {
            groupStore.hasSubmitted(groupCode: $0, dayPT: dayPT, packVersion: vm.playedPackVersion)
        } ?? false
        let result = await groupBoardVM.commitSendName15642Detailed(
            dayPT: dayPT,
            answers: cleanAnswers,
            stepTimes: vm.submissionStepTimes,
            incomingGroupCode: incoming,
            rawName: sendNameDraft15642,
            store: groupStore,
            packVersion: vm.playedPackVersion
        )
        guard !result.staleIgnored else { return }
        if result.packChanged {
            boardPostPackChangedMessage = groupBoardVM.submissionError
                ?? DailyGameGroupBoardViewModel12619.dailyPackChangedMessage
            boardPostError = nil
            sendNameError15642 = boardPostPackChangedMessage
            return
        }
        if result.blockedByNameError {
            sendNameError15642 = groupBoardVM.submissionError ?? DailyGameCopy12619.sendNameInvalidError
            return
        }
        guard result.posted else {
            if !result.wasRename, !result.clientError, !result.groupCode.isEmpty {
                let action = Self.challengeSendAction545(
                    groupCode: result.groupCode,
                    nickname: result.nickname,
                    posted: false,
                    blockedByNameError: false,
                    packChanged: false,
                    clientError: false,
                    staleIgnored: false,
                    errorMessage: groupBoardVM.submissionError
                )
                if case .offerInviteWithRetry(let code, let nickname, let retryError) = action {
                    keptGroupCodeState = code
                    boardPostPackChangedMessage = nil
                    boardPostError = retryError
                    sendNameError15642 = nil
                    sendNameAskOrigin15642 = nil
                    activeBoardNicknameState = nickname
                    let shareText = DailyGameCopy12619.challengeShareText(
                        score: vm.totalPoints,
                        maxScore: vm.maxPossiblePoints,
                        playerName: nickname,
                        day: dayPT,
                        groupCode: code
                    )
                    pendingShareItem = DailyGameShareItem12619(text: shareText, dayPT: dayPT)
                    return
                }
            }
            sendNameError15642 = groupBoardVM.submissionError ?? "Could not update your name right now."
            return
        }

        keptGroupCodeState = result.groupCode
        savedBoardNameState = groupStore.boardName ?? result.nickname
        activeBoardNicknameState = result.nickname
        sendNameAsked15642 = true
        sendNameError15642 = nil
        sendNameAskOrigin15642 = nil
        boardPostError = nil
        boardPostPackChangedMessage = nil
        groupBoardVM.recordRecoveredPost()
        canReloadExistingBoard = true
        lastLoadedBoardKey = "\(result.groupCode)|\(dayPT)"
        syncWinnerCrownFromLoadedBoard()
        syncBoardEntryIdToAccountIfNeeded(
            pack: pack,
            groupCode: result.groupCode,
            entryId: groupStore.submittedEntryId(groupCode: result.groupCode, dayPT: dayPT),
            isFreshSubmission: !hadSubmittedBefore && result.posted && groupBoardVM.lastSubmitVerifiedOwnReceipt555
        )
        publicBoardVM.reconcileLoadedBoardWithSnapshots(
            day: dayPT,
            entryId: currentPlayerPublicBoardEntryId,
            groupCode: result.groupCode,
            isRestoredAccount: vm.restoredAccountGame != nil
        )
        let expectedPackVersionBeforePublicRead = vm.playedPackVersion
        let expectedSubmitGenBeforePublicRead = groupBoardVM.submitGeneration
        let expectedRefreshGenBeforePublicRead = groupBoardVM.boardRefreshGeneration
        await publicBoardVM.load(
            day: dayPT,
            page: 1,
            entryId: currentPlayerPublicBoardEntryId,
            groupCode: result.groupCode,
            isRestoredAccount: vm.restoredAccountGame != nil
        )
        if publicBoardVM.hasConflict545(day: dayPT, groupCode: result.groupCode)
            || groupBoardVM.isPackVersionRejected545(packVersion: vm.playedPackVersion, dayPT: dayPT) {
            boardPostPackChangedMessage = DailyGameGroupBoardViewModel12619.dailyPackChangedMessage
            boardPostError = nil
            boardNamePromptPurpose = nil
            return
        }
        guard Self.shouldQueueShareAfterPublicRead545(
            isFinished: vm.phase == .finished,
            currentDayPT: vm.edition?.day ?? vm.pack?.id,
            expectedDayPT: dayPT,
            currentPackVersion: vm.playedPackVersion,
            expectedPackVersion: expectedPackVersionBeforePublicRead,
            hasPackChangedMessage: boardPostPackChangedMessage != nil,
            currentSubmitGeneration: groupBoardVM.submitGeneration,
            expectedSubmitGeneration: expectedSubmitGenBeforePublicRead,
            currentRefreshGeneration: groupBoardVM.boardRefreshGeneration,
            expectedRefreshGeneration: expectedRefreshGenBeforePublicRead,
            isPackVersionRejected: groupBoardVM.isPackVersionRejected545(packVersion: vm.playedPackVersion, dayPT: dayPT)
        ) else { return }

        let shareText = DailyGameCopy12619.challengeShareText(
            score: vm.totalPoints,
            maxScore: vm.maxPossiblePoints,
            playerName: result.nickname,
            day: dayPT,
            groupCode: result.groupCode
        )
        pendingShareItem = DailyGameShareItem12619(text: shareText, dayPT: dayPT)
    }

    @MainActor
    private func skipNameAndSendChallenge15642() {
        let dayPT = currentBoardDayPT ?? ""
        groupStore.markSendNameAskAnswered()
        sendNameAsked15642 = true
        sendNameError15642 = nil
        sendNameAskOrigin15642 = nil
        if !dayPT.isEmpty {
            AnalyticsService.trackGuessResultsTap(
                guessDay: dayPT,
                tapTarget: "send_name_skip",
                hasGroup: activeGroupBoardCode != nil,
                isLegacyPack: false
            )
        }
        let shareName = activeBoardDisplayNickname()
            ?? groupStore.effectiveBoardName()
        Task { await runChallengeSend(usingName: shareName, persistExplicitName: false) }
    }

    nonisolated enum DailyGameShareOutcome12619: Equatable, Sendable {
        case finished
        case cancelled
        case failed
    }

    nonisolated static func shouldAdvancePostResultAskOnShareDismiss(
        _ outcome: DailyGameShareOutcome12619
    ) -> Bool {
        outcome != .failed
    }

    @MainActor
    static func handleChallengeShareCompletion728(
        completed: Bool,
        vm: DailyGameViewModel12619
    ) {
        guard completed else { return }
        vm.recordChallengeInviteSent()
    }

    @ViewBuilder
    private var firstReturnReceipt: some View {
        if isSignedIn, !vm.isPracticeReplay, let user = accountUserId, let day = vm.edition?.day {
            FirstReturnReceipt15395(day: day)
                .id("\(user)|\(day)")
        }
    }

    private func returnForecastBanner(percent: Int) -> some View {
        Text(DailyGameCopy12619.returnForecastText(percent: percent))
            .font(.footnote.weight(.semibold).monospacedDigit())
            .foregroundStyle(DS.textPrimary)
            .padding(.horizontal, 14)
            .padding(.vertical, 10)
            .frame(maxWidth: .infinity, alignment: .leading)
            .background(DS.cardBg)
            .clipShape(RoundedRectangle(cornerRadius: 14, style: .continuous))
            .overlay(
                RoundedRectangle(cornerRadius: 14, style: .continuous)
                    .stroke(DS.border, lineWidth: 1)
            )
            .accessibilityIdentifier("dailyGame12619.returnForecast")
    }

    @ViewBuilder
    private func postResultAskCard(pack: DailyGamePack12619) -> some View {
        switch vm.postResultAsk {
        case .challenge:
            challengeAskCard
        case .follows:
            followBridgeAskCard
        case .reminder:
            reminderAskCard
        case .account:
            if !isSignedIn {
                accountAskCard
            } else {
                doneAskBanner
            }
        case .done:
            doneAskBanner
        }
    }

    private var challengeAskCard: some View {
        return VStack(alignment: .leading, spacing: 10) {
            Text(DailyGameCopy12619.challengeHeading(score: vm.totalPoints))
                .font(.headline.weight(.bold))
                .foregroundStyle(DS.textPrimary)
                .fixedSize(horizontal: false, vertical: true)
            Text(DailyGameCopy12619.challengeBody)
                .font(.subheadline)
                .foregroundStyle(DS.textSecondaryReadable)
                .fixedSize(horizontal: false, vertical: true)

            if sendNameAskOrigin15642 == .ask {
                sendNameAskInlineCard15642
            } else if dynamicTypeSize.isAccessibilitySize {
                VStack(alignment: .leading, spacing: 8) {
                    challengeShareControl(fillWidth: true, origin: .ask)

                    Button(DailyGameCopy12619.notNowCTA) {
                        vm.advancePostResultAsk(isSignedIn: isSignedIn)
                    }
                    .buttonStyle(.borderless)
                    .foregroundStyle(DS.textSecondaryReadable)
                }
            } else {
                HStack(spacing: 10) {
                    challengeShareControl(fillWidth: false, origin: .ask)

                    Button(DailyGameCopy12619.notNowCTA) {
                        vm.advancePostResultAsk(isSignedIn: isSignedIn)
                    }
                    .font(.subheadline.weight(.medium))
                    .foregroundStyle(DS.textSecondaryReadable)
                    .buttonStyle(.plain)

                    Spacer()
                }
            }
        }
        .padding(14)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(DS.cardBg)
        .clipShape(RoundedRectangle(cornerRadius: 16, style: .continuous))
        .overlay(
            RoundedRectangle(cornerRadius: 16, style: .continuous)
                .stroke(DS.border, lineWidth: 1)
        )
        .accessibilityIdentifier("dailyGame12619.ask.challenge")
    }

    private func challengeShareControl(
        fillWidth: Bool,
        origin: SendNameAskOrigin15642 = .ask
    ) -> some View {
        Button {
            handleChallengeSendTap15642(origin: origin)
        } label: {
            Text(DailyGameCopy12619.challengeShareCTA)
                .font(.subheadline.weight(.semibold))
                .frame(maxWidth: fillWidth ? .infinity : nil)
        }
        .buttonStyle(.borderedProminent)
        .tint(DS.blueReadable)
        .disabled(isPreparingChallenge || groupBoardVM.isSubmitting)
        .accessibilityIdentifier("dailyGame12619.challenge.send")
    }

    private func boardNameSheet(purpose: BoardNamePromptPurpose) -> some View {
        let isChallenge = purpose == .challenge
        let trimmedDraft = draftBoardName.trimmingCharacters(in: .whitespacesAndNewlines)
        let cleanedDraft = DailyGameChallengeLink639A.cleanNickname(draftBoardName)
        let hasInvalidDraft = !trimmedDraft.isEmpty && (
            !DailyGameChallengeLink639A.isAllowedNicknameChars(draftBoardName)
                || cleanedDraft?.lowercased() == "you"
        )
        let activeError: String? = hasInvalidDraft
            ? DailyGameCopy12619.sendNameInvalidError
            : groupBoardVM.submissionError
        let isConfirmDisabled = isPreparingChallenge
            || groupBoardVM.isSubmitting
            || cleanedDraft == nil
            || hasInvalidDraft
        return NavigationStack {
            VStack(alignment: .leading, spacing: 14) {
                Text(DailyGameCopy12619.boardNameSheetBody)
                    .font(.subheadline)
                    .foregroundStyle(DS.textSecondaryReadable)
                    .fixedSize(horizontal: false, vertical: true)

                TextField(DailyGameCopy12619.boardNameFieldPlaceholder, text: $draftBoardName)
                    .textFieldStyle(.roundedBorder)
                    #if os(iOS)
                    .textInputAutocapitalization(.words)
                    #endif
                    .autocorrectionDisabled()
                    .onChange(of: draftBoardName) { _, newValue in
                        let scalars = newValue.unicodeScalars
                        if scalars.count > 12 {
                            draftBoardName = String(String.UnicodeScalarView(scalars.prefix(12)))
                        }
                        if groupBoardVM.submissionError != nil {
                            groupBoardVM.clearSubmissionError()
                        }
                    }
                    .accessibilityIdentifier("dailyGame12619.boardName.field")

                if let activeError {
                    Text(activeError)
                        .font(.caption.weight(.medium))
                        .foregroundStyle(DS.danger)
                        .fixedSize(horizontal: false, vertical: true)
                }

                Button {
                    Task {
                        switch purpose {
                        case .challenge:
                            await runChallengeSend(usingName: draftBoardName, persistExplicitName: true)
                        case .joinBoard:
                            if let code = activeGroupBoardCode {
                                await runAddScore(usingName: draftBoardName, groupCode: code)
                            }
                        }
                    }
                } label: {
                    Text(DailyGameCopy12619.boardNameConfirmCTA(forChallenge: isChallenge))
                        .font(.headline)
                        .frame(maxWidth: .infinity)
                        .padding(.vertical, 6)
                }
                .buttonStyle(.borderedProminent)
                .tint(DS.blueReadable)
                .disabled(isConfirmDisabled)
                .accessibilityIdentifier("dailyGame12619.boardName.confirm")

                Spacer(minLength: 0)
            }
            .padding(DailyChallengeLayout.pagePadding)
            .background(DS.surface)
            .navigationTitle(DailyGameCopy12619.boardNameSheetTitle)
            #if os(iOS)
            .navigationBarTitleDisplayMode(.inline)
            #endif
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    Button(DailyGameCopy12619.boardNameCancelCTA) {
                        boardNamePromptPurpose = nil
                    }
                }
            }
        }
    }

    private func liveActiveGroupCode545() -> String? {
        latestRouteGroupCode545
            ?? (DailyGameGroupBoardLogic12619.isValidGroupCode(vm.restoredAccountGame?.metaJson?.groupCode)
                ? vm.restoredAccountGame?.metaJson?.groupCode
                : nil)
            ?? keptGroupCodeState
            ?? groupStore.keptGroupCode
    }

    @MainActor
    func autoSyncFinishedBoard(pack: DailyGamePack12619, isExplicitRetry: Bool = false) async {
        guard isExplicitRetry || vm.restoredAccountGame == nil || vm.restoredAccountGame?.boardEntryId == nil else { return }
        guard !vm.isPracticeReplay, !isPostingFinishedScore, !isPreparingChallenge, !groupBoardVM.isSubmitting, boardPostPackChangedMessage == nil else { return }
        if groupBoardVM.isPackVersionRejected545(packVersion: vm.playedPackVersion, dayPT: vm.edition?.day ?? pack.id) {
            boardPostPackChangedMessage = DailyGameGroupBoardViewModel12619.dailyPackChangedMessage
            boardPostError = nil
            return
        }
        isPostingFinishedScore = true
        defer { isPostingFinishedScore = false }
        let dayPT = vm.edition?.day ?? pack.id
        let cleanAnswers = DailyGameScoring12619.submissionAnswers(pack: pack, answers: vm.answers)
        let joinedOverride = DailyGameGroupBoardLogic12619.isValidGroupCode(joinedGroupCodeOverride548)
            ? joinedGroupCodeOverride548
            : nil
        let restoredGroupCode = DailyGameGroupBoardLogic12619.isValidGroupCode(vm.restoredAccountGame?.metaJson?.groupCode)
            ? vm.restoredAccountGame?.metaJson?.groupCode
            : nil
        let incoming = joinedOverride
            ?? (DailyGameGroupBoardLogic12619.isValidGroupCode(groupCode) ? groupCode : nil)
            ?? restoredGroupCode
            ?? keptGroupCodeState
        if !isExplicitRetry,
           let incoming,
           isPendingJoinBoard(for: incoming, dayPT: dayPT) {
            keptGroupCodeState = incoming
            canReloadExistingBoard = true
            lastLoadedBoardKey = "\(incoming)|\(dayPT)"
            if case .loaded(let loaded) = groupBoardVM.state,
               loaded.groupCode == incoming,
               loaded.day == dayPT {
                syncWinnerCrownFromLoadedBoard()
            } else {
                await groupBoardVM.load(groupCode: incoming, day: dayPT)
                let liveActiveCode545 = liveActiveGroupCode545()
                guard liveActiveCode545 == nil || liveActiveCode545 == incoming else {
                    return
                }
                syncWinnerCrownFromLoadedBoard()
            }
            let liveActiveCode545 = liveActiveGroupCode545()
            guard liveActiveCode545 == nil || liveActiveCode545 == incoming else {
                return
            }
            await publicBoardVM.loadIfNeeded(
                day: dayPT,
                page: currentPublicBoardPage,
                entryId: currentPlayerPublicBoardEntryId,
                groupCode: incoming,
                isRestoredAccount: vm.restoredAccountGame != nil
            )
            return
        }
        if !isExplicitRetry,
           vm.restoredAccountGame == nil,
           groupStore.submittedGroupCodes(dayPT: dayPT).contains(where: {
               groupStore.hasSubmitted(groupCode: $0, dayPT: dayPT, packVersion: vm.playedPackVersion)
           }) {
            let fallbackCode = incoming ?? groupStore.submittedGroupCodes(dayPT: dayPT).last
            if let fallbackCode,
               !groupStore.hasSubmitted(groupCode: fallbackCode, dayPT: dayPT, packVersion: vm.playedPackVersion) {
                return
            }
        }
        let expectedPackVersion = vm.playedPackVersion
        let errorGenBeforeAutoSend = groupBoardVM.submissionErrorGeneration
        let signedInDefaultName: String? = (isSignedIn && !groupStore.hasExplicitBoardName)
            ? {
                let candidate = groupStore.prefilledChangeName(signedInGivenName: playerName)
                return candidate.isEmpty ? nil : candidate
            }()
            : nil
        let outcome = await boardAutoSender.sendFinishedGame(
            dayPT: dayPT,
            answers: cleanAnswers,
            stepTimes: vm.submissionStepTimes,
            preferredNickname: signedInDefaultName,
            persistPreferredNickname: false,
            incomingGroupCode: incoming,
            packVersion: expectedPackVersion
        )
        guard vm.phase == .finished,
              vm.playedPackVersion == expectedPackVersion else { return }

        let syncedCode: String
        let syncedNickname: String?
        let explicitEntryId: Int?
        let wasAlreadySent: Bool
        switch outcome {
        case .sent(let code, let nickname, let entryId):
            syncedCode = code
            syncedNickname = nickname
            explicitEntryId = entryId
            wasAlreadySent = false
            if let entryId, entryId > 0,
               let uid = resolvedAccountUserId, !uid.isEmpty {
                sessionSubmittedGraphEntryIds548["\(uid)|\(dayPT)|\(code)"] = entryId
                sessionVerifiedBoardEntryIds555["\(uid)|\(dayPT)|\(code)"] = entryId
            }
        case .alreadySent(let code, let nickname):
            syncedCode = code
            syncedNickname = nickname
            explicitEntryId = nil
            wasAlreadySent = true
        case .staleIgnored:
            return
        case .packChanged(let message):
            let liveActiveCode545 = liveActiveGroupCode545()
            if let incoming {
                guard liveActiveCode545 == nil || liveActiveCode545 == incoming else {
                    return
                }
                keptGroupCodeState = incoming
                groupStore.saveKeptGroupCode(incoming)
            }
            boardPostPackChangedMessage = message
            boardPostError = nil
            return
        case .failed(let message):
            let liveActiveCode545 = liveActiveGroupCode545()
            if let incoming {
                guard liveActiveCode545 == nil || liveActiveCode545 == incoming else {
                    return
                }
            }
            boardPostError = message
            return
        case .skippedIncomplete, .skippedNoSavedGame:
            return
        }

        let liveActiveBeforeGroupLoad545 = liveActiveGroupCode545()
        guard liveActiveBeforeGroupLoad545 == nil || liveActiveBeforeGroupLoad545 == syncedCode else {
            return
        }

        boardPostPackChangedMessage = nil
        boardPostError = nil
        groupBoardVM.clearSubmissionErrorIfMatching(errorGeneration: errorGenBeforeAutoSend)
        groupBoardVM.recordRecoveredPost()
        keptGroupCodeState = syncedCode
        activeBoardNicknameState = syncedNickname
        canReloadExistingBoard = true
        lastLoadedBoardKey = "\(syncedCode)|\(dayPT)"
        let hasLoadedGroupBoardForDay: Bool = {
            if case .loaded(let existing) = groupBoardVM.state {
                return existing.groupCode == syncedCode && existing.day == dayPT
            }
            return false
        }()
        if !wasAlreadySent,
           explicitEntryId != nil,
           let acceptedBoard = boardAutoSender.lastAcceptedBoard,
           acceptedBoard.groupCode == syncedCode,
           acceptedBoard.day == dayPT {
            groupBoardVM.recordConfirmedSelfSnapshot(
                board: acceptedBoard,
                entryId: explicitEntryId,
                nickname: syncedNickname ?? "",
                targetStore: groupStore
            )
            publicBoardVM.reconcileLoadedBoardWithSnapshots(
                day: dayPT,
                entryId: explicitEntryId ?? currentPlayerPublicBoardEntryId,
                groupCode: syncedCode,
                isRestoredAccount: vm.restoredAccountGame != nil
            )
        }
        if !wasAlreadySent || !hasLoadedGroupBoardForDay {
            await groupBoardVM.load(groupCode: syncedCode, day: dayPT)
        }
        let liveActiveCode545 = liveActiveGroupCode545()
        guard liveActiveCode545 == nil || liveActiveCode545 == syncedCode else {
            return
        }
        syncWinnerCrownFromLoadedBoard()
        if !wasAlreadySent || vm.restoredAccountGame == nil {
            syncBoardEntryIdToAccountIfNeeded(
                pack: pack,
                groupCode: syncedCode,
                entryId: explicitEntryId,
                isFreshSubmission: !wasAlreadySent && explicitEntryId != nil
            )
        }
        if wasAlreadySent {
            await publicBoardVM.loadIfNeeded(
                day: dayPT,
                page: currentPublicBoardPage,
                entryId: explicitEntryId ?? currentPlayerPublicBoardEntryId,
                groupCode: syncedCode,
                isRestoredAccount: vm.restoredAccountGame != nil
            )
        } else {
            await publicBoardVM.load(
                day: dayPT,
                page: 1,
                entryId: explicitEntryId ?? currentPlayerPublicBoardEntryId,
                groupCode: syncedCode,
                isRestoredAccount: vm.restoredAccountGame != nil
            )
        }
    }

    @MainActor
    func joinFriendBoard(rawInput: String, pack: DailyGamePack12619) async -> String? {
        guard !vm.isPracticeReplay,
              !isPostingFinishedScore,
              !isPreparingChallenge,
              !groupBoardVM.isSubmitting else { return nil }
        if let packChanged = boardPostPackChangedMessage {
            return packChanged
        }
        guard let parsed = DailyGameGroupBoardLogic12619.parseJoinInput(rawInput) else {
            return DailyGameCopy12619.boardJoinInvalidError
        }
        let dayPT = vm.edition?.day ?? pack.id
        if let earlier = DailyGameGroupBoardLogic12619.earlierBoard(
            for: parsed.groupCode, day: parsed.day, currentDay: dayPT
        ) {
            pastedEarlierBoard = earlier
            return nil
        }
        isPostingFinishedScore = true
        defer { isPostingFinishedScore = false }
        boardAutoSender.invalidatePendingSubmissions()
        let previousKeptCode = groupStore.keptGroupCode
        let joinStartLinkGeneration = joinLinkGeneration548
        let joinStartAccountGeneration = joinAccountGeneration548
        let hadSubmittedBefore = groupStore.hasSubmitted(groupCode: parsed.groupCode, dayPT: dayPT, packVersion: vm.playedPackVersion)
        let cleanAnswers = DailyGameScoring12619.submissionAnswers(pack: pack, answers: vm.answers)
        let result = await groupBoardVM.autoAddFinishedScoreDetailed(
            dayPT: dayPT,
            answers: cleanAnswers,
            stepTimes: vm.submissionStepTimes,
            incomingGroupCode: parsed.groupCode,
            store: groupStore,
            persistKeptCodeBeforeSubmit: false,
            packVersion: vm.playedPackVersion
        )
        if joinLinkGeneration548 != joinStartLinkGeneration
            || joinAccountGeneration548 != joinStartAccountGeneration {
            if joinLinkGeneration548 == joinStartLinkGeneration {
                if groupStore.keptGroupCode == parsed.groupCode {
                    groupStore.saveKeptGroupCode(previousKeptCode)
                }
                if keptGroupCodeState == parsed.groupCode {
                    keptGroupCodeState = previousKeptCode
                }
                if joinedGroupCodeOverride548 == parsed.groupCode {
                    joinedGroupCodeOverride548 = nil
                }
            }
            await reloadLatestActiveBoardAfterStaleJoin548(dayPT: dayPT)
            return nil
        }
        guard !result.staleIgnored else {
            if groupBoardVM.isPackVersionRejected545(packVersion: vm.playedPackVersion, dayPT: dayPT) {
                let msg = DailyGameGroupBoardViewModel12619.dailyPackChangedMessage
                boardPostPackChangedMessage = msg
                boardPostError = nil
                return msg
            }
            return nil
        }
        if result.packChanged {
            if groupStore.keptGroupCode == parsed.groupCode {
                groupStore.saveKeptGroupCode(previousKeptCode)
            }
            let msg = groupBoardVM.submissionError
                ?? DailyGameGroupBoardViewModel12619.dailyPackChangedMessage
            boardPostPackChangedMessage = msg
            boardPostError = nil
            return msg
        }
        guard result.posted else {
            if groupStore.keptGroupCode == parsed.groupCode {
                groupStore.saveKeptGroupCode(previousKeptCode)
            }
            return groupBoardVM.submissionError ?? "Could not join that group right now."
        }
        boardPostError = nil
        boardPostPackChangedMessage = nil
        groupBoardVM.recordRecoveredPost()
        if case .loaded(let loaded) = groupBoardVM.state,
           loaded.groupCode == result.groupCode,
           loaded.day == dayPT {
            // Already updated from submitter response.
        } else {
            await groupBoardVM.load(groupCode: result.groupCode, day: dayPT)
        }
        if joinLinkGeneration548 != joinStartLinkGeneration
            || joinAccountGeneration548 != joinStartAccountGeneration {
            if joinLinkGeneration548 == joinStartLinkGeneration {
                if groupStore.keptGroupCode == parsed.groupCode {
                    groupStore.saveKeptGroupCode(previousKeptCode)
                }
                if keptGroupCodeState == parsed.groupCode {
                    keptGroupCodeState = previousKeptCode
                }
                if joinedGroupCodeOverride548 == parsed.groupCode {
                    joinedGroupCodeOverride548 = nil
                }
            }
            await reloadLatestActiveBoardAfterStaleJoin548(dayPT: dayPT)
            return nil
        }
        groupStore.saveKeptGroupCode(result.groupCode)
        if let sender = parsed.senderNickname {
            groupStore.saveSenderNickname(sender, forGroupCode: result.groupCode)
        }
        keptGroupCodeState = result.groupCode
        activeBoardNicknameState = result.nickname
        joinedGroupCodeOverride548 = result.groupCode
        canReloadExistingBoard = true
        lastLoadedBoardKey = "\(result.groupCode)|\(dayPT)"
        syncWinnerCrownFromLoadedBoard()
        syncBoardEntryIdToAccountIfNeeded(
            pack: pack,
            groupCode: result.groupCode,
            entryId: groupStore.submittedEntryId(groupCode: result.groupCode, dayPT: dayPT),
            isFreshSubmission: !hadSubmittedBefore && result.posted && groupBoardVM.lastSubmitVerifiedOwnReceipt555
        )
        publicBoardVM.reconcileLoadedBoardWithSnapshots(
            day: dayPT,
            entryId: currentPlayerPublicBoardEntryId,
            groupCode: result.groupCode,
            isRestoredAccount: vm.restoredAccountGame != nil
        )
        await publicBoardVM.load(
            day: dayPT,
            page: 1,
            entryId: currentPlayerPublicBoardEntryId,
            groupCode: result.groupCode,
            isRestoredAccount: vm.restoredAccountGame != nil
        )
        return nil
    }

    nonisolated enum ChallengeSendAction545: Equatable, Sendable {
        case ignoreStale
        case requireFreshPlay(String)
        case promptNameCorrection(groupCode: String)
        case showRejectedWithoutShare(String)
        case offerInviteWithRetry(groupCode: String, nickname: String?, retryError: String)
        case offerInvitePosted(groupCode: String, nickname: String?)
    }

    nonisolated enum AddScoreAction545: Equatable, Sendable {
        case ignoreStale
        case requireFreshPlay(String)
        case promptNameCorrection(groupCode: String)
        case showFailure(String)
        case posted(groupCode: String, nickname: String?)
    }

    nonisolated static func challengeSendAction545(
        groupCode: String,
        nickname: String?,
        posted: Bool,
        blockedByNameError: Bool,
        packChanged: Bool,
        clientError: Bool,
        staleIgnored: Bool,
        errorMessage: String?
    ) -> ChallengeSendAction545 {
        if staleIgnored {
            return .ignoreStale
        }
        if packChanged {
            return .requireFreshPlay(errorMessage ?? DailyGameGroupBoardViewModel12619.dailyPackChangedMessage)
        }
        if blockedByNameError {
            return .promptNameCorrection(groupCode: groupCode)
        }
        if posted {
            return .offerInvitePosted(groupCode: groupCode, nickname: nickname)
        }
        let fallback = errorMessage ?? "Could not add your score right now."
        if clientError {
            return .showRejectedWithoutShare(fallback)
        }
        return .offerInviteWithRetry(groupCode: groupCode, nickname: nickname, retryError: fallback)
    }

    nonisolated static func addScoreAction545(
        groupCode: String,
        nickname: String?,
        posted: Bool,
        blockedByNameError: Bool,
        packChanged: Bool,
        staleIgnored: Bool,
        errorMessage: String?
    ) -> AddScoreAction545 {
        if staleIgnored {
            return .ignoreStale
        }
        if packChanged {
            return .requireFreshPlay(errorMessage ?? DailyGameGroupBoardViewModel12619.dailyPackChangedMessage)
        }
        if blockedByNameError {
            return .promptNameCorrection(groupCode: groupCode)
        }
        if posted {
            return .posted(groupCode: groupCode, nickname: nickname)
        }
        return .showFailure(errorMessage ?? "Could not add your score right now.")
    }

    nonisolated static func shouldQueueShareAfterPublicRead545(
        isFinished: Bool,
        currentDayPT: String?,
        expectedDayPT: String,
        currentPackVersion: String?,
        expectedPackVersion: String?,
        hasPackChangedMessage: Bool,
        currentSubmitGeneration: Int,
        expectedSubmitGeneration: Int,
        currentRefreshGeneration: Int,
        expectedRefreshGeneration: Int,
        isPackVersionRejected: Bool = false
    ) -> Bool {
        guard isFinished,
              !hasPackChangedMessage,
              !isPackVersionRejected,
              currentDayPT == expectedDayPT,
              currentPackVersion == expectedPackVersion,
              currentSubmitGeneration == expectedSubmitGeneration,
              currentRefreshGeneration == expectedRefreshGeneration else {
            return false
        }
        return true
    }

    @MainActor
    private func reloadLatestActiveBoardAfterStaleJoin548(dayPT: String) async {
        // Read @State-backed latestRouteGroupCode548 instead of stale captured `self.groupCode`.
        let targetCode: String? = {
            if let latest = latestRouteGroupCode548, DailyGameGroupBoardLogic12619.isValidGroupCode(latest) {
                return latest
            }
            return activeGroupBoardCode
        }()
        guard let targetCode else { return }
        let needsReload: Bool = {
            if case .loaded(let loaded) = groupBoardVM.state {
                return loaded.groupCode != targetCode || loaded.day != dayPT
            }
            return true
        }()
        if needsReload {
            await reloadGroupBoardAndCrown(groupCode: targetCode, day: effectiveGroupDay ?? dayPT)
        }
    }

    @MainActor
    func runChallengeSend(usingName rawName: String, persistExplicitName: Bool = true) async {
        guard !vm.isPracticeReplay else { return }
        guard !isPreparingChallenge, !isPostingFinishedScore, !groupBoardVM.isSubmitting else { return }
        if let packChanged = boardPostPackChangedMessage {
            sendNameError15642 = packChanged
            return
        }
        guard let pack = vm.pack else { return }
        if groupBoardVM.isPackVersionRejected545(packVersion: vm.playedPackVersion, dayPT: vm.edition?.day ?? pack.id) {
            let msg = DailyGameGroupBoardViewModel12619.dailyPackChangedMessage
            boardPostPackChangedMessage = msg
            boardPostError = nil
            sendNameError15642 = msg
            return
        }
        challengeShareFailed = false
        isPreparingChallenge = true
        defer { isPreparingChallenge = false }

        let dayPT = vm.edition?.day ?? pack.id
        let cleanAnswers = DailyGameScoring12619.submissionAnswers(pack: pack, answers: vm.answers)
        let joinedOverride = DailyGameGroupBoardLogic12619.isValidGroupCode(joinedGroupCodeOverride548)
            ? joinedGroupCodeOverride548
            : nil
        let restoredGroupCode = DailyGameGroupBoardLogic12619.isValidGroupCode(vm.restoredAccountGame?.metaJson?.groupCode)
            ? vm.restoredAccountGame?.metaJson?.groupCode
            : nil
        let incoming = joinedOverride
            ?? (DailyGameGroupBoardLogic12619.isValidGroupCode(groupCode) ? groupCode : nil)
            ?? restoredGroupCode
            ?? keptGroupCodeState
        let preSubmitCode = incoming ?? groupStore.keptGroupCode
        let hadSubmittedBefore = preSubmitCode.map {
            groupStore.hasSubmitted(groupCode: $0, dayPT: dayPT, packVersion: vm.playedPackVersion)
        } ?? false
        let postedFresh: Bool
        let action: ChallengeSendAction545
        if persistExplicitName {
            let result = await groupBoardVM.prepareChallengeSendDetailed(
                dayPT: dayPT,
                answers: cleanAnswers,
                stepTimes: vm.submissionStepTimes,
                incomingGroupCode: incoming,
                boardName: rawName,
                store: groupStore,
                packVersion: vm.playedPackVersion
            )
            action = Self.challengeSendAction545(
                groupCode: result.groupCode,
                nickname: groupStore.boardName,
                posted: result.posted,
                blockedByNameError: result.blockedByNameError,
                packChanged: result.packChanged,
                clientError: result.clientError,
                staleIgnored: result.staleIgnored,
                errorMessage: groupBoardVM.submissionError
            )
            postedFresh = !hadSubmittedBefore && result.posted && groupBoardVM.lastSubmitVerifiedOwnReceipt555
        } else {
            let result = await groupBoardVM.autoAddFinishedScoreDetailed(
                dayPT: dayPT,
                answers: cleanAnswers,
                stepTimes: vm.submissionStepTimes,
                incomingGroupCode: incoming,
                store: groupStore,
                packVersion: vm.playedPackVersion
            )
            action = Self.challengeSendAction545(
                groupCode: result.groupCode,
                nickname: result.nickname,
                posted: result.posted,
                blockedByNameError: result.blockedByNameError,
                packChanged: result.packChanged,
                clientError: result.clientError,
                staleIgnored: result.staleIgnored,
                errorMessage: groupBoardVM.submissionError
            )
            postedFresh = !hadSubmittedBefore && result.posted && groupBoardVM.lastSubmitVerifiedOwnReceipt555
        }

        let shareCode: String
        let shareNickname: String?
        let offerRetryOnly: Bool
        switch action {
        case .ignoreStale:
            return
        case .requireFreshPlay(let message):
            boardPostPackChangedMessage = message
            boardPostError = nil
            boardNamePromptPurpose = nil
            return
        case .promptNameCorrection(let code):
            keptGroupCodeState = code
            boardNamePromptPurpose = .challenge
            return
        case .showRejectedWithoutShare(let message):
            boardPostError = message
            boardNamePromptPurpose = nil
            return
        case .offerInviteWithRetry(let code, let nickname, let retryError):
            keptGroupCodeState = code
            boardPostError = retryError
            if persistExplicitName {
                savedBoardNameState = groupStore.boardName
            }
            shareCode = code
            shareNickname = nickname
            offerRetryOnly = true
        case .offerInvitePosted(let code, let nickname):
            keptGroupCodeState = code
            boardPostError = nil
            boardPostPackChangedMessage = nil
            groupBoardVM.recordRecoveredPost()
            if persistExplicitName {
                savedBoardNameState = groupStore.boardName
            }
            shareCode = code
            shareNickname = nickname
            offerRetryOnly = false
        }

        activeBoardNicknameState = shareNickname
        if !offerRetryOnly {
            canReloadExistingBoard = true
            lastLoadedBoardKey = "\(shareCode)|\(dayPT)"
            syncWinnerCrownFromLoadedBoard()
            syncBoardEntryIdToAccountIfNeeded(
                pack: pack,
                groupCode: shareCode,
                entryId: groupStore.submittedEntryId(groupCode: shareCode, dayPT: dayPT),
                isFreshSubmission: postedFresh
            )
            publicBoardVM.reconcileLoadedBoardWithSnapshots(
                day: dayPT,
                entryId: currentPlayerPublicBoardEntryId,
                groupCode: shareCode,
                isRestoredAccount: vm.restoredAccountGame != nil
            )
        }
        let expectedPackVersionBeforePublicRead = vm.playedPackVersion
        let expectedSubmitGenBeforePublicRead = groupBoardVM.submitGeneration
        let expectedRefreshGenBeforePublicRead = groupBoardVM.boardRefreshGeneration
        await publicBoardVM.load(
            day: dayPT,
            page: 1,
            entryId: currentPlayerPublicBoardEntryId,
            groupCode: shareCode,
            isRestoredAccount: vm.restoredAccountGame != nil
        )
        if publicBoardVM.hasConflict545(day: dayPT, groupCode: shareCode)
            || groupBoardVM.isPackVersionRejected545(packVersion: vm.playedPackVersion, dayPT: dayPT) {
            boardPostPackChangedMessage = DailyGameGroupBoardViewModel12619.dailyPackChangedMessage
            boardPostError = nil
            boardNamePromptPurpose = nil
            return
        }
        guard Self.shouldQueueShareAfterPublicRead545(
            isFinished: vm.phase == .finished,
            currentDayPT: vm.edition?.day ?? vm.pack?.id,
            expectedDayPT: dayPT,
            currentPackVersion: vm.playedPackVersion,
            expectedPackVersion: expectedPackVersionBeforePublicRead,
            hasPackChangedMessage: boardPostPackChangedMessage != nil,
            currentSubmitGeneration: groupBoardVM.submitGeneration,
            expectedSubmitGeneration: expectedSubmitGenBeforePublicRead,
            currentRefreshGeneration: groupBoardVM.boardRefreshGeneration,
            expectedRefreshGeneration: expectedRefreshGenBeforePublicRead,
            isPackVersionRejected: groupBoardVM.isPackVersionRejected545(packVersion: vm.playedPackVersion, dayPT: dayPT)
        ) else { return }

        let shareText = DailyGameCopy12619.challengeShareText(
            score: vm.totalPoints,
            maxScore: vm.maxPossiblePoints,
            playerName: shareNickname,
            day: dayPT,
            groupCode: shareCode
        )
        let shareItem = DailyGameShareItem12619(text: shareText, dayPT: dayPT)
        if boardNamePromptPurpose != nil {
            queuedShareItemAfterNameSheet = shareItem
            boardNamePromptPurpose = nil
        } else {
            pendingShareItem = shareItem
        }
    }

    @MainActor
    private func runAddScore(usingName rawName: String, groupCode targetGroupCode: String) async {
        guard !vm.isPracticeReplay else { return }
        guard let pack = vm.pack else { return }
        let dayPT = vm.edition?.day ?? pack.id
        let hadSubmittedBefore = groupStore.hasSubmitted(groupCode: targetGroupCode, dayPT: dayPT, packVersion: vm.playedPackVersion)
        let cleanAnswers = DailyGameScoring12619.submissionAnswers(pack: pack, answers: vm.answers)
        let result = await groupBoardVM.addScoreToBoardDetailed(
            dayPT: dayPT,
            answers: cleanAnswers,
            stepTimes: vm.submissionStepTimes,
            groupCode: targetGroupCode,
            boardName: rawName,
            store: groupStore,
            packVersion: vm.playedPackVersion
        )
        switch Self.addScoreAction545(
            groupCode: targetGroupCode,
            nickname: groupStore.boardName,
            posted: result.posted,
            blockedByNameError: result.blockedByNameError,
            packChanged: result.packChanged,
            staleIgnored: result.staleIgnored,
            errorMessage: groupBoardVM.submissionError
        ) {
        case .ignoreStale:
            return
        case .requireFreshPlay(let message):
            boardPostPackChangedMessage = message
            boardPostError = nil
            boardNamePromptPurpose = nil
            return
        case .promptNameCorrection(let code):
            keptGroupCodeState = code
            boardNamePromptPurpose = .joinBoard
            return
        case .showFailure(let message):
            boardPostError = message
            boardNamePromptPurpose = nil
            return
        case .posted(let code, let nickname):
            keptGroupCodeState = code
            boardPostError = nil
            savedBoardNameState = nickname
            activeBoardNicknameState = nickname
            canReloadExistingBoard = true
            lastLoadedBoardKey = "\(code)|\(dayPT)"
            syncWinnerCrownFromLoadedBoard()
            syncBoardEntryIdToAccountIfNeeded(
                pack: pack,
                groupCode: code,
                entryId: groupStore.submittedEntryId(groupCode: code, dayPT: dayPT),
                isFreshSubmission: !hadSubmittedBefore && result.posted && groupBoardVM.lastSubmitVerifiedOwnReceipt555
            )
            await publicBoardVM.load(
                day: dayPT,
                page: 1,
                entryId: currentPlayerPublicBoardEntryId,
                groupCode: code,
                isRestoredAccount: vm.restoredAccountGame != nil
            )
            boardNamePromptPurpose = nil
        }
    }

    private var followBridgeAskCard: some View {
        VStack(alignment: .leading, spacing: 10) {
            Text(DailyGameCopy12619.followBridgeHeading)
                .font(.headline.weight(.bold))
                .foregroundStyle(DS.textPrimary)
                .fixedSize(horizontal: false, vertical: true)
            Text(DailyGameCopy12619.followBridgeBody)
                .font(.subheadline)
                .foregroundStyle(DS.textSecondaryReadable)
                .fixedSize(horizontal: false, vertical: true)

            VStack(spacing: 8) {
                ForEach(vm.followBridgeTargets) { target in
                    if let subject = target.toFollowedSubject() {
                        let isFollowing = followManager.isFollowing(subject)
                        followBridgeRow(target: target, subject: subject, isFollowing: isFollowing)
                    }
                }
            }

            HStack(spacing: 12) {
                Button(DailyGameCopy12619.continueCTA) {
                    vm.advancePostResultAsk(isSignedIn: isSignedIn)
                }
                .buttonStyle(.borderedProminent)
                .tint(DS.blueReadable)

                Button(DailyGameCopy12619.notNowCTA) {
                    vm.advancePostResultAsk(isSignedIn: isSignedIn)
                }
                .font(.subheadline.weight(.medium))
                .foregroundStyle(DS.textSecondaryReadable)
                .buttonStyle(.plain)
                Spacer()
            }
        }
        .padding(14)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(DS.cardBg)
        .clipShape(RoundedRectangle(cornerRadius: 16, style: .continuous))
        .overlay(
            RoundedRectangle(cornerRadius: 16, style: .continuous)
                .stroke(DS.border, lineWidth: 1)
        )
        .accessibilityIdentifier("dailyGame12619.ask.follows")
    }

    @ViewBuilder
    private func followBridgeRow(
        target: DailyGameFollowTarget12619,
        subject: FollowedSubject295A,
        isFollowing: Bool
    ) -> some View {
        let buttonLabel = isFollowing
            ? DailyGameCopy12619.followingActionLabel
            : DailyGameCopy12619.followActionLabel
        let toggleAction = {
            _ = followManager.toggle(subject)
        }

        Group {
            if dynamicTypeSize.isAccessibilitySize {
                VStack(alignment: .leading, spacing: 6) {
                    Text(target.short)
                        .font(.subheadline.weight(.semibold))
                        .foregroundStyle(DS.textPrimary)
                        .fixedSize(horizontal: false, vertical: true)
                    Text(target.topic)
                        .font(.caption)
                        .foregroundStyle(DS.textSecondaryReadable)
                    Button(buttonLabel, action: toggleAction)
                        .buttonStyle(.bordered)
                        .tint(isFollowing ? DS.greenReadable : DS.blueReadable)
                }
            } else {
                HStack(spacing: 10) {
                    VStack(alignment: .leading, spacing: 2) {
                        Text(target.short)
                            .font(.subheadline.weight(.semibold))
                            .foregroundStyle(DS.textPrimary)
                            .lineLimit(1)
                        Text(target.topic)
                            .font(.caption)
                            .foregroundStyle(DS.textSecondaryReadable)
                            .lineLimit(1)
                    }
                    Spacer(minLength: 8)
                    Button(buttonLabel, action: toggleAction)
                        .font(.caption.weight(.semibold))
                        .padding(.horizontal, 12)
                        .padding(.vertical, 6)
                        .foregroundStyle(isFollowing ? Color.white : DS.blueReadable)
                        .background(
                            Capsule()
                                .fill(isFollowing ? DS.greenReadable : DS.surface)
                        )
                        .overlay(
                            Capsule()
                                .stroke(isFollowing ? DS.greenReadable : DS.blueReadable, lineWidth: 1)
                        )
                        .buttonStyle(.plain)
                }
            }
        }
        .padding(10)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(DS.surface)
        .clipShape(RoundedRectangle(cornerRadius: 12, style: .continuous))
        .accessibilityIdentifier("dailyGame12619.followTarget.\(target.marketId)")
    }

    private var reminderAskCard: some View {
        VStack(alignment: .leading, spacing: 10) {
            Text(DailyGameCopy12619.reminderHeading)
                .font(.headline.weight(.bold))
                .foregroundStyle(DS.textPrimary)
                .fixedSize(horizontal: false, vertical: true)
            if reminderSchedulingFailed {
                Text("Couldn’t turn on the reminder. Try again.").font(.footnote)
            } else if let reminderPermissionNote {
                Text(reminderPermissionNote).font(.footnote)
            }
            Text(DailyGameCopy12619.reminderBody)
                .font(.subheadline)
                .foregroundStyle(DS.textSecondaryReadable)
                .fixedSize(horizontal: false, vertical: true)

            Group {
                if dynamicTypeSize.isAccessibilitySize {
                    VStack(alignment: .leading, spacing: 8) {
                        Button(DailyGameCopy12619.reminderAcceptCTA) {
                            triggerReminderOptIn()
                        }
                        .buttonStyle(.borderedProminent)
                        .tint(DS.blueReadable)
                        .disabled(isReminderBusy)

                        Button(DailyGameCopy12619.notNowCTA) {
                            vm.recordReminderOutcome(accepted: false)
                            vm.advancePostResultAsk(isSignedIn: isSignedIn)
                        }
                        .buttonStyle(.borderless)
                        .foregroundStyle(DS.textSecondaryReadable)
                    }
                } else {
                    HStack(spacing: 12) {
                        Button(DailyGameCopy12619.reminderAcceptCTA) {
                            triggerReminderOptIn()
                        }
                        .buttonStyle(.borderedProminent)
                        .tint(DS.blueReadable)
                        .disabled(isReminderBusy)

                        Button(DailyGameCopy12619.notNowCTA) {
                            vm.recordReminderOutcome(accepted: false)
                            vm.advancePostResultAsk(isSignedIn: isSignedIn)
                        }
                        .font(.subheadline.weight(.medium))
                        .foregroundStyle(DS.textSecondaryReadable)
                        .buttonStyle(.plain)

                        Spacer()
                    }
                }
            }
        }
        .padding(14)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(DS.cardBg)
        .clipShape(RoundedRectangle(cornerRadius: 16, style: .continuous))
        .overlay(
            RoundedRectangle(cornerRadius: 16, style: .continuous)
                .stroke(DS.border, lineWidth: 1)
        )
        .accessibilityIdentifier("dailyGame12619.ask.reminder")
    }

    @MainActor
    @discardableResult
    static func performReminderOptIn14725(
        vm: DailyGameViewModel12619,
        isSignedIn: Bool,
        playedToday: Bool,
        onRequestReminder: (() async throws -> Bool)?,
        morningReminder: DailyGameMorningReminder14725 = .shared,
        authorizationStatusProvider: (() async -> UNAuthorizationStatus)? = nil,
        openSettingsHandler: (() -> Void)? = nil,
        advancePostResultAsk: Bool = true,
        fallbackPermissionRequester: () async -> Bool = {
            let status = await GameAlertsPreference13083.shared.optInAndRequestPermission()
            return GameAlertsPreference13083.isNotificationAuthorized(status)
        },
        onSchedulingFailure: () -> Void = {}
    ) async -> Bool {
        if let authorizationStatusProvider {
            let currentStatus = await authorizationStatusProvider()
            if currentStatus == .denied {
                if let openSettingsHandler {
                    openSettingsHandler()
                } else {
                    #if os(iOS) || os(macOS)
                    GameAlertsPreference13083.openAppNotificationSettings()
                    #endif
                }
                return false
            }
        } else if onRequestReminder == nil {
            let settings = await UNUserNotificationCenter.current().notificationSettings()
            if settings.authorizationStatus == .denied {
                #if os(iOS) || os(macOS)
                GameAlertsPreference13083.openAppNotificationSettings()
                #endif
                return false
            }
        }

        let accepted: Bool
        if let onRequestReminder {
            do {
                accepted = try await onRequestReminder()
            } catch {
                return false
            }
        } else {
            accepted = await fallbackPermissionRequester()
        }
        guard accepted else {
            vm.recordReminderOutcome(accepted: false)
            return false
        }
        morningReminder.setEnabled(true)
        guard await morningReminder.sync(playedToday: playedToday, streak: vm.currentStreak) else {
            morningReminder.setEnabled(false)
            onSchedulingFailure()
            return false
        }
        vm.recordReminderOutcome(accepted: true)
        if advancePostResultAsk {
            vm.advancePostResultAsk(isSignedIn: isSignedIn)
        }
        return true
    }

    private func triggerReminderOptIn() {
        guard !isReminderBusy else { return }
        isReminderBusy = true
        reminderSchedulingFailed = false
        reminderPermissionNote = nil
        Task {
            defer { isReminderBusy = false }
            var schedulingFailed = false
            let accepted = await Self.performReminderOptIn14725(
                vm: vm,
                isSignedIn: isSignedIn,
                playedToday: vm.hasPlayedCurrentPacificDay,
                onRequestReminder: onRequestReminder,
                morningReminder: morningReminder,
                onSchedulingFailure: { schedulingFailed = true }
            )
            if schedulingFailed {
                reminderSchedulingFailed = true
            } else if !accepted {
                await showReminderPermissionNote()
            }
        }
    }

    private var accountAskCard: some View {
        VStack(alignment: .leading, spacing: 10) {
            Text(DailyGameCopy12619.accountHeading)
                .font(.headline.weight(.bold))
                .foregroundStyle(DS.textPrimary)
                .fixedSize(horizontal: false, vertical: true)
            Text(DailyGameCopy12619.accountBody)
                .font(.subheadline)
                .foregroundStyle(DS.textSecondaryReadable)
                .fixedSize(horizontal: false, vertical: true)

            HStack(spacing: 12) {
                Button(DailyGameCopy12619.accountSignInCTA) {
                    triggerAccountSignIn()
                }
                .buttonStyle(.borderedProminent)
                .tint(DS.blueReadable)
                .disabled(isSignInBusy)
                .accessibilityIdentifier("dailyGame12619.ask.account.signIn")

                Button(DailyGameCopy12619.notNowCTA) {
                    vm.recordAccountOutcome(accepted: false)
                    vm.advancePostResultAsk(isSignedIn: isSignedIn)
                }
                .font(.subheadline.weight(.medium))
                .foregroundStyle(DS.textSecondaryReadable)
                .buttonStyle(.plain)

                Spacer()
            }

            if showAccountSignInChoices && !isSignedIn {
                signInProviderButtons(
                    appleAccessibilityId: "dailyGame12619.ask.account.appleSignIn",
                    googleAccessibilityId: "dailyGame12619.ask.account.googleSignIn"
                )
            }
        }
        .padding(14)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(DS.cardBg)
        .clipShape(RoundedRectangle(cornerRadius: 16, style: .continuous))
        .overlay(
            RoundedRectangle(cornerRadius: 16, style: .continuous)
                .stroke(DS.border, lineWidth: 1)
        )
        .accessibilityElement(children: .contain)
        .accessibilityIdentifier("dailyGame12619.ask.account")
    }

    private func triggerAccountSignIn() {
        guard !isSignInBusy else { return }
        guard let onRequestSignIn else {
            onClearAuthError()
            showAccountSignInChoices.toggle()
            return
        }
        isSignInBusy = true
        Task {
            defer { isSignInBusy = false }
            let signedIn = await onRequestSignIn()
            if signedIn {
                vm.recordAccountOutcome(accepted: true)
                vm.advancePostResultAsk(isSignedIn: true)
            }
        }
    }

    private var doneAskBanner: some View {
        Text(DailyGameCopy12619.postResultDoneNote)
            .font(.footnote.weight(.medium))
            .foregroundStyle(DS.textSecondaryReadable)
            .padding(.horizontal, 14)
            .padding(.vertical, 10)
            .frame(maxWidth: .infinity, alignment: .leading)
            .background(DS.cardBg)
            .clipShape(RoundedRectangle(cornerRadius: 14, style: .continuous))
            .overlay(
                RoundedRectangle(cornerRadius: 14, style: .continuous)
                    .stroke(DS.border, lineWidth: 1)
            )
            .accessibilityIdentifier("dailyGame12619.ask.done")
    }
}

private struct FirstReturnReceipt15395: View {
    @Environment(\.scenePhase) private var scenePhase
    @Environment(\.accessibilityReduceMotion) private var accessibilityReduceMotion
    @Environment(\.firstRunChecklistStore364A) private var checklistStore364A
    let day: String
    @State private var line: String?

    var body: some View {
        VStack(alignment: .leading) {
            if let line {
                Text(line)
                    .font(.subheadline.weight(.semibold))
                    .foregroundStyle(DS.textPrimary)
                    .accessibilityIdentifier("dailyGame.returnSettlement")
                    .task(id: scenePhase) {
                        guard scenePhase == .active else { return }
                        // Consume the server's one-time receipt only after the grade renders in the foreground.
                        try? await APIClient.shared.markFirstReturnGradeShown(day: day)
                    }
            }
        }
        .task {
            let fetched = try? await APIClient.shared.firstReturnLine(day: day)
            if !Task.isCancelled { line = fetched }
        }
    }
}

/// Host view for the `#12619` Play tab (`624: A` & `625: A`).
/// Kept inside `DailyGameView12619.swift` (which emits `daily_game` screen tracking)
/// and mounted only when `ReleaseSurfaces.dailyGameEnabled` is true.
struct DailyGameTabHost12619: View {
    private let notificationAuthStatusReader15236: @Sendable () async -> UNAuthorizationStatus
    @StateObject private var vm: DailyGameViewModel12619
    @StateObject private var accountSyncController = DailyGameAccountSyncController15290()
    @EnvironmentObject private var authManager: AuthManager
    @EnvironmentObject private var navCoordinator: NavigationCoordinator
    @Environment(\.scenePhase) private var scenePhase
    @Environment(\.accessibilityReduceMotion) private var accessibilityReduceMotion
    @Environment(\.firstRunChecklistStore364A) private var checklistStore364A
    @State private var notificationAuthStatus15236: UNAuthorizationStatus

    @MainActor
    init(
        vm: DailyGameViewModel12619? = nil,
        initialNotificationAuthorizationStatus: UNAuthorizationStatus? = nil,
        notificationAuthStatusReader: (@Sendable () async -> UNAuthorizationStatus)? = nil
    ) {
        self.notificationAuthStatusReader15236 = notificationAuthStatusReader ?? {
            await NotificationManager.shared.notificationAuthorizationStatus()
        }
        _vm = StateObject(wrappedValue: vm ?? DailyGameViewModel12619())
        _notificationAuthStatus15236 = State(
            initialValue: initialNotificationAuthorizationStatus ?? NotificationManager.shared.cachedAuthorizationStatus
        )
    }

    var body: some View {
        NavigationStack(path: $navCoordinator.playDoorPath) {
            if let groupCode = navCoordinator.activeDailyGameGroupCode, !groupCode.isEmpty {
                dailyGameContent(groupCode: groupCode)
                    .navigationTitle("Play")
                    #if os(iOS)
                    .navigationBarTitleDisplayMode(.inline)
                    #endif
            } else {
                PlayDoorView14973(
                    isPlayedToday: vm.hasCompletedTodayOnDevice(),
                    hasFinishedAnyGame: vm.hasFinishedAnyGame(),
                    isSignedIn: authManager.isAuthenticated,
                    returningSummary: authManager.isAuthenticated
                        ? vm.returningPlayDoorSummary(
                            playerGivenName: DailyGameChallengeLink639A.givenName(from: authManager.user?.displayName)
                        )
                        : nil,
                    myStats: authManager.isAuthenticated ? vm.restoredAccountStats15594 : nil,
                    myStatsLoadFailed: authManager.isAuthenticated && vm.accountStatsLoadFailed15594,
                    onRetryMyStats: {
                        await vm.refreshAccountStats15594(force: true)
                    },
                    isSigningIn: authManager.isSigningIn,
                    authErrorMessage: authManager.error,
                    onClearAuthError: { authManager.error = nil },
                    onAppleSignIn: { authManager.signInWithApple() },
                    onGoogleSignIn: { authManager.signInWithGoogle() },
                    notificationAuthorizationStatus: notificationAuthStatus15236,
                    onRemindMeTomorrow: {
                        await DailyGameView12619.performReminderOptIn14725(
                            vm: vm,
                            isSignedIn: authManager.isAuthenticated,
                            playedToday: vm.hasCompletedTodayOnDevice(),
                            onRequestReminder: {
                                await requestDailyReminderPermission()
                            },
                            authorizationStatusProvider: {
                                await currentNotificationAuthorizationStatus()
                            },
                            advancePostResultAsk: false
                        )
                        await refreshNotificationAuthStatus15236()
                    },
                    onOpenDailyFromDoor: {
                        clearAbandonedFriendCardForOrdinaryPlay()
                        navCoordinator.playDoorPath = [.daily]
                    },
                    dailyDestination: {
                        dailyGameContent(groupCode: nil)
                            .navigationTitle(PlayDoorCopy14973.navigationTitle)
                            #if os(iOS)
                            .navigationBarTitleDisplayMode(.inline)
                            #endif
                    },
                    rodeoDestination: {
                        RodeoView14973()
                    },
                    showdownDestination: {
                        ShowdownView14973()
                    }
                )
                .safeAreaInset(edge: .top, spacing: 0) {
                    if navCoordinator.selectedTab == .play, let user = authManager.user, let day = vm.edition?.day {
                        FirstReturnReceipt15395(day: day)
                            .id("\(user.id)|\(day)")
                            .padding(.horizontal)
                    }
                }
            }
        }
        .onAppear {
            vm.refreshPlayedTodayFromTracker()
            Task { await refreshNotificationAuthStatus15236() }
        }
        .task {
            vm.refreshPlayedTodayFromTracker()
            async let authRefresh: Void = refreshNotificationAuthStatus15236()
            await reloadIfPacificDayChanged()
            _ = await authRefresh
        }
        .task {
            await PlayDoorExamplesStore14966.shared.prefetch()
        }
        .onChange(of: scenePhase) { _, phase in
            if phase == .active {
                Task {
                    await refreshNotificationAuthStatus15236()
                    await reloadIfPacificDayChanged()
                }
            }
        }
        .onChange(of: navCoordinator.selectedTab) { _, tab in
            if tab == .play {
                Task {
                    await refreshNotificationAuthStatus15236()
                    await reloadIfPacificDayChanged()
                }
            }
        }
        .onChange(of: authManager.user?.id) { _, _ in
            Task { await reloadIfPacificDayChanged() }
        }
        .onChange(of: accountSyncController.state) { _, newState in
            if newState == .saved {
                Task { await reloadIfPacificDayChanged(forceStatsRefresh: true) }
            }
        }
        .onChange(of: navCoordinator.playDoorPath) { oldPath, newPath in
            if oldPath.contains(.daily) && newPath.isEmpty {
                clearAbandonedFriendCardForOrdinaryPlay()
            }
        }
        .onChange(of: vm.isPlayedToday) { _, played in
            if played {
                checklistStore364A.syncPlayedTodayState(isPlayedToday: true)
            }
            Task { await syncBadgeState(playedToday: played) }
        }
        .sheet(item: $navCoordinator.linkedEarlierBoard) { board in
            EarlierGroupBoardSheet(board: board)
        }
    }

    private func dailyGameContent(groupCode: String?) -> some View {
        DailyGameView12619(
            vm: vm,
            isSignedIn: authManager.isAuthenticated,
            accountUserId: authManager.user.map { String($0.id) },
            playerName: DailyGameChallengeLink639A.givenName(from: authManager.user?.displayName),
            groupCode: groupCode,
            isSigningIn: authManager.isSigningIn,
            authErrorMessage: authManager.error,
            onClearAuthError: { authManager.error = nil },
            onAppleSignIn: { authManager.signInWithApple() },
            onGoogleSignIn: { authManager.signInWithGoogle() },
            onRequestReminder: {
                await requestDailyReminderPermission()
            },
            accountSyncController: accountSyncController,
            onExploreDiscover: {
                navCoordinator.playDoorPath = []
                navCoordinator.selectedTab = .discover
            },
            friendCardLink15273: groupCode == nil ? navCoordinator.pendingDailyFriendCardLink15273 : nil,
            onConsumeFriendCardLink15273: { link in
                navCoordinator.consumeDailyFriendCardLink15273(link)
            }
        )
    }

    @MainActor
    private func clearAbandonedFriendCardForOrdinaryPlay() {
        if let abandoned = navCoordinator.pendingDailyFriendCardLink15273 {
            navCoordinator.consumeDailyFriendCardLink15273(abandoned)
        }
        vm.resetStandaloneFriendCardToStart15273()
    }

    @MainActor
    private func currentNotificationAuthorizationStatus() async -> UNAuthorizationStatus {
        await notificationAuthStatusReader15236()
    }

    @MainActor
    private func refreshNotificationAuthStatus15236() async {
        notificationAuthStatus15236 = await currentNotificationAuthorizationStatus()
    }

    @MainActor
    private func requestDailyReminderPermission() async -> Bool {
        let granted = (try? await UNUserNotificationCenter.current().requestAuthorization(
            options: [.alert, .sound, .badge]
        )) ?? false
        DailyGameBadge625A.setDailyReminderEnabled(granted)
        await DailyGameBadge625A.syncAppIconBadge(
            isPlayedToday: vm.isPlayedToday,
            dailyReminderEnabled: granted
        )
        return granted
    }

    @MainActor
    private func reloadIfPacificDayChanged(forceStatsRefresh: Bool = false) async {
        await vm.refreshForPlayDoor(
            accountUserID: authManager.user.map { String($0.id) },
            forceStatsRefresh: forceStatsRefresh
        )
        vm.flushPendingBackTomorrowIfNeeded(isSignedIn: authManager.isAuthenticated)
        syncFinishedDailyAccountState15290(source: "device")
        await syncBadgeState(playedToday: vm.isPlayedToday)
    }

    @MainActor
    private func syncFinishedDailyAccountState15290(source: String) {
        guard authManager.isAuthenticated,
              vm.phase == .finished,
              vm.restoredAccountGame == nil,
              !vm.isPracticeReplay,
              let pack = vm.pack,
              let userId = authManager.user.map({ String($0.id) }) else {
            return
        }
        accountSyncController.restorePendingState(dayPT: pack.id, isSignedIn: true, userId: userId)
        if accountSyncController.state == .failed {
            accountSyncController.flushPendingIfNeeded(isSignedIn: true, userId: userId)
        } else if accountSyncController.state == .idle {
            let payload = DailyGameAccountSyncBuilder15290.buildDailyPayload(
                pack: pack,
                dayPT: vm.edition?.day ?? pack.id,
                answers: vm.answers,
                stepTimes: vm.stepTimes,
                source: source,
                packVersion: vm.playedPackVersion
            )
            accountSyncController.carryInIfNeeded(payload: payload, isSignedIn: true, userId: userId)
        }
    }

    @MainActor
    private func syncBadgeState(playedToday: Bool) async {
        if vm.newerDailyAvailable {
            await navCoordinator.refreshDailyGamePlayedToday625A()
            return
        }
        navCoordinator.isDailyGamePlayedToday625A = playedToday
        await DailyGameBadge625A.syncAppIconBadge(
            isPlayedToday: playedToday,
            dailyReminderEnabled: DailyGameBadge625A.isDailyReminderEnabled()
        )
    }
}

private struct DailyGameLockInButtonStyle: ButtonStyle {
    func makeBody(configuration: Configuration) -> some View {
        configuration.label
            .environment(\.isEnabled, true)
            .opacity(configuration.isPressed ? 0.85 : 1.0)
    }
}

#if os(iOS)
struct DailyGameShareSheet12619: UIViewControllerRepresentable {
    let text: String
    var onFailure: (@MainActor () -> Void)? = nil
    var onCompletion: (@MainActor (Bool) -> Void)? = nil

    func makeActivityViewController() -> UIActivityViewController {
        let controller = UIActivityViewController(activityItems: [text], applicationActivities: nil)
        let completionHandler = onCompletion
        let failureHandler = onFailure
        controller.completionWithItemsHandler = { _, completed, _, error in
            let failed = error != nil
            if Thread.isMainThread {
                MainActor.assumeIsolated {
                    if failed {
                        failureHandler?()
                    } else {
                        completionHandler?(completed)
                    }
                }
            } else {
                Task { @MainActor in
                    if failed {
                        failureHandler?()
                    } else {
                        completionHandler?(completed)
                    }
                }
            }
        }
        return controller
    }

    func makeUIViewController(context: Context) -> UIActivityViewController {
        makeActivityViewController()
    }
    func updateUIViewController(_ vc: UIActivityViewController, context: Context) {}
}
#else
struct DailyGameShareSheet12619: View {
    let text: String
    var onFailure: (@MainActor () -> Void)? = nil
    var onCompletion: (@MainActor (Bool) -> Void)? = nil
    var body: some View {
        VStack(spacing: 12) {
            Text(DailyGameCopy12619.challengeShareCTA)
                .font(.headline)
            Text(text)
                .font(.subheadline)
                .foregroundStyle(DS.textSecondaryReadable)
                .textSelection(.enabled)
        }
        .padding()
    }
}
#endif

struct EarlierGroupBoardSheet: View {
    let board: DailyGameGroupBoardLogic12619.EarlierBoard
    @StateObject private var model: DailyGameGroupBoardViewModel12619
    @Environment(\.dismiss) private var dismiss

    @MainActor
    init(
        board: DailyGameGroupBoardLogic12619.EarlierBoard,
        model: DailyGameGroupBoardViewModel12619? = nil
    ) {
        self.board = board
        self._model = StateObject(wrappedValue: model ?? DailyGameGroupBoardViewModel12619())
    }

    var body: some View {
        NavigationStack {
            ScrollView {
                VStack(alignment: .leading, spacing: 12) {
                    Text(DailyGameGroupBoardLogic12619.earlierBoardHeading(forDayPT: board.day))
                        .font(.title3.weight(.bold))
                        .foregroundStyle(DS.textPrimary)
                        .fixedSize(horizontal: false, vertical: true)
                    DailyGameGroupBoardCard12619(
                        vm: model, groupCode: board.group, day: board.day, isChecklistOpen: true
                    )
                }
                .padding()
            }
            #if os(iOS)
            .navigationBarTitleDisplayMode(.inline)
            #endif
            .toolbar {
                ToolbarItem(placement: .confirmationAction) {
                    Button("Done") { dismiss() }
                }
            }
        }
        .task(id: board.id) { await model.load(groupCode: board.group, day: board.day) }
    }
}
