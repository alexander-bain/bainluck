import SwiftUI
#if canImport(UIKit)
import UIKit
#endif

// MARK: - View

struct MyStuffView: View {
    @EnvironmentObject private var authManager: AuthManager
    @EnvironmentObject private var navCoordinator: NavigationCoordinator
    @EnvironmentObject private var pinManager: PinManager
    @Environment(\.followManager295A) private var followManager
    @Environment(\.firstRunChecklistStore364A) private var checklistStore
    @StateObject private var vm: MyStuffViewModel
    @StateObject private var pinContent: SavedPinContentViewModel
    @StateObject private var landingVM: MyStuffLandingViewModel295A
    @ObservedObject private var dailyLabelingStore14562 = DailyLabelingStore14562.shared
    @State private var predictionStats: PredictionStats?
    @State private var path: NavigationPath
    @State private var showOnboarding = false
    @State private var showPinManagement = false
    @State private var checklistStepToOpen364A: FirstRunChecklistRowID364A? = nil
    /// Width available to the iPad card grid (#3709), kept so `DiscoverMasonry`
    /// measures the actual card-area width and never emits a multi-column layout on Split View.
    @State private var gridWidth: CGFloat = 0
    /// The render generation already reported to the first-card rail (L2-217 Item 3
    /// / C88). Keying the once-only guard on the token's IMMUTABLE id — not a
    /// boolean an `onAppear` refire could desync — is what lets a same-row-ID
    /// refresh emit its new generation while a stale re-appear cannot double-emit.
    @State private var lastEmittedRenderGenerationId: Int?
    @State private var hasLeftMyStuffTab14337 = false
    @State private var lastAppliedFollowRevision14337: Int = -1
    @State private var leftToBackground14363 = false
    @State private var lastConsumedFeedPublishRevision14363: Int = 0
    @State private var isExplicitFeedReloadInFlight14363 = false
    @State private var liveFeedRefreshTask14363: Task<Void, Never>? = nil
    @Environment(\.scenePhase) private var scenePhase
    @Environment(\.horizontalSizeClass) private var sizeClass
    @Environment(\.dynamicTypeSize) private var dynamicTypeSize
    @Environment(\.colorScheme) private var colorScheme
    #if os(macOS)
    @Environment(\.openWindow) private var openWindow
    #endif
    /// #10878 — the Mac window's kept place for this screen: both models, the
    /// open detail and the team feed's scroll offset. `nil` everywhere else,
    /// which is today's behaviour. The account-change rebind below still runs
    /// on whichever models the screen holds.
    private let macPlace: MacReadingPlace<MacReadingState10878.MyStuffModels>?
    private let forceTeamFeedForTest: Bool

    init(macPlace: MacReadingPlace<MacReadingState10878.MyStuffModels>? = nil) {
        self.macPlace = macPlace
        self.forceTeamFeedForTest = false
        #if DEBUG
        if LaunchRig.isMyStuffColdOpenDemo14107Active {
            _vm = StateObject(wrappedValue: MyStuffViewModel(
                client: LaunchRig.DemoMyStuffFeedProvider14107(),
                telemetry: nil,
                autoRefreshEnabled: false
            ))
        } else {
            _vm = StateObject(wrappedValue: macPlace?.models(orMake: { MacReadingState10878.MyStuffModels() }).feed ?? MyStuffViewModel())
        }
        #else
        _vm = StateObject(wrappedValue: macPlace?.models(orMake: { MacReadingState10878.MyStuffModels() }).feed ?? MyStuffViewModel())
        #endif
        _pinContent = StateObject(wrappedValue: macPlace?.models(orMake: { MacReadingState10878.MyStuffModels() }).pins ?? SavedPinContentViewModel())
        _landingVM = StateObject(wrappedValue: MyStuffLandingViewModel295A())
        _path = State(initialValue: macPlace?.path ?? NavigationPath())
    }

    #if DEBUG
    init(viewModelForTest: MyStuffViewModel) {
        self.macPlace = nil
        self.forceTeamFeedForTest = true
        _vm = StateObject(wrappedValue: viewModelForTest)
        _pinContent = StateObject(wrappedValue: SavedPinContentViewModel())
        _landingVM = StateObject(wrappedValue: MyStuffLandingViewModel295A())
        _path = State(initialValue: NavigationPath())
    }

    init(preloadedLandingForTest: MyStuffLandingViewModel295A.PreloadedSnapshot) {
        self.macPlace = nil
        self.forceTeamFeedForTest = false
        _vm = StateObject(wrappedValue: MyStuffViewModel())
        _pinContent = StateObject(wrappedValue: SavedPinContentViewModel())
        _landingVM = StateObject(wrappedValue: MyStuffLandingViewModel295A(preloaded: preloadedLandingForTest))
        _path = State(initialValue: NavigationPath())
    }

    init(
        landingVMForTest: MyStuffLandingViewModel295A,
        pinContentForTest: SavedPinContentViewModel,
        feedVMForTest: MyStuffViewModel? = nil
    ) {
        self.macPlace = nil
        self.forceTeamFeedForTest = false
        _vm = StateObject(wrappedValue: feedVMForTest ?? MyStuffViewModel(autoRefreshEnabled: false))
        _pinContent = StateObject(wrappedValue: pinContentForTest)
        _landingVM = StateObject(wrappedValue: landingVMForTest)
        _path = State(initialValue: NavigationPath())
    }
    #endif

    /// Whether the gear that leads to Preferences — and so to Delete Account —
    /// is offered. Being signed in is the whole test.
    ///
    /// This used to also require `onboardingCompleted`, and on iPhone the gear
    /// is the ONLY route to Preferences (there is no Preferences tab; iPad has
    /// a sidebar item instead). So a freshly created account that had not
    /// finished onboarding could not reach account deletion at all — which is
    /// what App Review found on 2026-05-25 under Guideline 5.1.1(v) (#678).
    /// `onboardingCompleted` is taken as a parameter deliberately: it is the
    /// thing that must NOT matter, and a caller passing either value gets the
    /// same answer.
    static func showsSettingsEntry(isAuthenticated: Bool, onboardingCompleted: Bool) -> Bool {
        isAuthenticated
    }

    static let signInMaxWidth: CGFloat = 560
    static let signedInManagePinsMaxWidth: CGFloat = 800

    #if os(iOS)
    private var myStuffTitleDisplayMode: NavigationBarItem.TitleDisplayMode {
        if sizeClass == .regular { return .inline }
        return .large
    }
    #endif

    static func showsEarnedSignInCard(isLoading: Bool, isAuthenticated: Bool) -> Bool {
        !isLoading && !isAuthenticated
    }

    static func signedInLoadTaskKey(isAuthenticated: Bool, activeFeedUserId: String?) -> String {
        "\(isAuthenticated)|\(activeFeedUserId ?? "anon")"
    }

    private var usesLandingView295A: Bool {
        guard !forceTeamFeedForTest else { return false }
        return !followManager.subjects.isEmpty
            || hasPins
            || (authManager.isAuthenticated && authManager.user?.onboardingCompleted == true)
    }

    private var isWaitingForInitialSessionOrFeed295A: Bool {
        if authManager.isLoading { return true }
        if !pinsConfirmed14460 && !landingVM.hasSettledInitialLoad { return true }
        if authManager.isAuthenticated && vm.loading && vm.items.isEmpty && vm.error == nil {
            return true
        }
        return false
    }

    private var supportedFollowSubjects14337: [FollowedSubject295A] {
        followManager.subjects.filter(FollowSupportPolicy14244.isSupportedForMyStuff)
    }

    private var pinsConfirmed14460: Bool {
        pinManager.boundUserID == nil || pinManager.loadState != .loading
    }

    private var hasTopStripForInitialLock14460: Bool {
        !supportedFollowSubjects14337.isEmpty || (pinsConfirmed14460 && !pinManager.savedPins.isEmpty)
    }

    private var landingRefreshKey295A: String {
        // #14337 — never key landing refresh on pin loading state (`pinContent.content`),
        // late background pin sync, or post-settle 15s polling so rendered sections stay put.
        let authKey = "\(authManager.isLoading)|\(authManager.isAuthenticated)|\(authManager.activeFeedUserId ?? "anon")"
        let feedReadyKey: String = {
            guard authManager.isAuthenticated else { return "anon" }
            if landingVM.hasSettledInitialLoad { return "settled" }
            return "\(vm.loading)|\(vm.items.count)|\(vm.error != nil)"
        }()
        let pinConfirmKey = landingVM.hasSettledInitialLoad ? "confirmed" : (pinsConfirmed14460 ? "ready" : "loading")
        let followKey = "\(followManager.userActionRevision)|\(followManager.subjects.isEmpty)"
        return "\(followKey)|\(authKey)|\(feedReadyKey)|\(pinConfirmKey)"
    }

    private func handleExplicitReturnToMyStuffTab14337() {
        liveFeedRefreshTask14363?.cancel()
        liveFeedRefreshTask14363 = nil
        let hasStrip = hasTopStripForInitialLock14460
        let pinsToReload = pinsConfirmed14460 ? pinManager.savedPins : []
        landingVM.prepareForExplicitReturn14337(
            savedPins: pinsToReload,
            hasTopStrip: hasStrip,
            hasChecklistBanner: checklistStore.state.showsInMyStuff
        )
        if !isWaitingForInitialSessionOrFeed295A && !landingVM.isPreloadedSnapshot {
            Task {
                isExplicitFeedReloadInFlight14363 = true
                defer { isExplicitFeedReloadInFlight14363 = false }
                if authManager.isAuthenticated {
                    vm.viewDidStart()
                    await vm.startLoad(bypassCache: true)
                    lastConsumedFeedPublishRevision14363 = vm.feedPublishRevision
                }
                if !pinsToReload.isEmpty {
                    await pinContent.load(pinsToReload, retryFailed: true)
                }
                await landingVM.refresh(
                    followedSubjects: followManager.subjects,
                    savedPins: pinsToReload,
                    pinContent: pinContent.content,
                    signedInItems: authManager.isAuthenticated ? vm.items : [],
                    signedInTeamFutures: authManager.isAuthenticated ? vm.teamFutures : nil,
                    signedInTeamFeedFailed: authManager.isAuthenticated && vm.error != nil,
                    signedInTeamFuturesFailed: authManager.isAuthenticated && vm.teamFuturesFailed,
                    signedInTeamFuturesLoading: authManager.isAuthenticated && vm.teamFuturesLoading,
                    authLoading: authManager.isLoading,
                    signedInTeamFeedLoading: authManager.isAuthenticated && vm.loading,
                    signedInFeedLoaded: authManager.isAuthenticated && !vm.loading && vm.error == nil,
                    userInitiated: true
                )
            }
        }
    }

    @ViewBuilder
    private var managePinsHeaderRow13661: some View {
        Button {
            showPinManagement = true
        } label: {
            ManagePinsHeaderRowLabel13941(savedPinCount: pinManager.savedPins.count)
                .padding(.horizontal, 16)
            .padding(.vertical, 12)
            .background(Color.cardBackgroundDark)
            .clipShape(RoundedRectangle(cornerRadius: 12, style: .continuous))
            .overlay(
                RoundedRectangle(cornerRadius: 12, style: .continuous)
                    .stroke(Color.primary.opacity(0.06), lineWidth: 1)
            )
        }
        .buttonStyle(.plain)
        .padding(.horizontal, 16)
        .padding(.top, 8)
        .padding(.bottom, 4)
        .frame(maxWidth: authManager.isAuthenticated ? Self.signedInManagePinsMaxWidth : Self.signInMaxWidth)
        .frame(maxWidth: .infinity)
        .accessibilityIdentifier("myStuffManagePins")

        if checklistStore.state.showsInMyStuff {
            let bannerBinding = Binding<FirstRunChecklistState364A>(
                get: { checklistStore.state },
                set: { checklistStore.state = $0 }
            )
            MyStuffChecklistBanner364A(
                state: bannerBinding,
                onOpenRow: { checklistStepToOpen364A = $0 },
                onDismiss: { checklistStore.dismissFromMyStuff() }
            )
            .padding(.horizontal, 16)
            .padding(.top, 8)
        }
    }

    var body: some View {
        NavigationStack(path: $path) {
            Group {
                if usesLandingView295A {
                    MyStuffLandingView295A(
                        landingVM: landingVM,
                        path: $path,
                        onOpenDiscover: { navCoordinator.selectedTab = .discover },
                        onManagePins: { showPinManagement = true },
                        onRefresh: {
                            liveFeedRefreshTask14363?.cancel()
                            liveFeedRefreshTask14363 = nil
                            isExplicitFeedReloadInFlight14363 = true
                            defer { isExplicitFeedReloadInFlight14363 = false }
                            let pinsToRefresh = pinManager.savedPins
                            let hasStrip = !supportedFollowSubjects14337.isEmpty || !pinsToRefresh.isEmpty
                            landingVM.prepareForExplicitReturn14337(
                                savedPins: pinsToRefresh,
                                hasTopStrip: hasStrip,
                                hasChecklistBanner: checklistStore.state.showsInMyStuff
                            )
                            async let pins: Void = pinContent.load(pinsToRefresh, refresh: true)
                            if authManager.isAuthenticated {
                                vm.viewDidStart()
                                await vm.startLoad(bypassCache: true)
                                lastConsumedFeedPublishRevision14363 = vm.feedPublishRevision
                            }
                            await landingVM.refresh(
                                followedSubjects: followManager.subjects,
                                savedPins: pinsToRefresh,
                                pinContent: pinContent.content,
                                signedInItems: authManager.isAuthenticated ? vm.items : [],
                                signedInTeamFutures: authManager.isAuthenticated ? vm.teamFutures : nil,
                                signedInTeamFeedFailed: authManager.isAuthenticated && vm.error != nil,
                                signedInTeamFuturesFailed: authManager.isAuthenticated && vm.teamFuturesFailed,
                                signedInTeamFuturesLoading: authManager.isAuthenticated && vm.teamFuturesLoading,
                                authLoading: authManager.isLoading,
                                signedInTeamFeedLoading: authManager.isAuthenticated && vm.loading,
                                signedInFeedLoaded: authManager.isAuthenticated && !vm.loading && vm.error == nil,
                                userInitiated: true
                            )
                            await pins
                        },
                        onRetryTeamFutures: {
                            if authManager.isAuthenticated {
                                if vm.items.isEmpty && vm.error != nil {
                                    await vm.startLoad()
                                } else {
                                    await vm.retryTeamFutures()
                                }
                            } else {
                                let lockedPins = landingVM.committedPinnedPins ?? pinManager.savedPins
                                await landingVM.refresh(
                                    followedSubjects: followManager.subjects,
                                    savedPins: lockedPins,
                                    pinContent: pinContent.content,
                                    signedInItems: [],
                                    signedInTeamFutures: nil,
                                    userInitiated: true
                                )
                            }
                        },
                        showsEarnedSignIn212A: Self.showsEarnedSignInCard(
                            isLoading: authManager.isLoading,
                            isAuthenticated: authManager.isAuthenticated
                        ),
                        isWaitingForSessionOrFeed14107: isWaitingForInitialSessionOrFeed295A,
                        onAppleSignIn212A: { authManager.signInWithApple() },
                        onGoogleSignIn212A: { authManager.signInWithGoogle() },
                        showsChecklistBanner364A: true,
                        onOpenChecklistRow364A: { checklistStepToOpen364A = $0 },
                        pinContent: pinContent,
                        signedInItemsForPins14337: authManager.isAuthenticated ? vm.items : [],
                        onRetryPins14337: {
                            let pinsToRetry = landingVM.committedPinnedPins ?? pinManager.savedPins
                            await pinContent.load(pinsToRetry, retryFailed: true)
                        },
                        onRemovePin14337: { pin in
                            pinManager.togglePin(type: pin.type, id: pin.value)
                            landingVM.removeCommittedPin14337(pin)
                        },
                        showsDailyLabeling14562: authManager.isListedLabeler,
                        dailyLabelingRemainingCount14562: dailyLabelingStore14562.remainingDailyCount,
                        dailyLabelingStreak14562: dailyLabelingStore14562.dailyStreak
                    )
                    .onAppear {
                        let hasStrip = hasTopStripForInitialLock14460
                        if hasLeftMyStuffTab14337 {
                            hasLeftMyStuffTab14337 = false
                            handleExplicitReturnToMyStuffTab14337()
                        } else {
                            landingVM.lockInitialPresentationIfNeeded(
                                savedPins: pinManager.savedPins,
                                hasTopStrip: hasStrip,
                                hasChecklistBanner: checklistStore.state.showsInMyStuff,
                                pinsConfirmed: pinsConfirmed14460
                            )
                        }
                    }
                    .onChange(of: pinManager.savedPins) { _, newPins in
                        landingVM.reconcilePinnedPins14460(
                            savedPins: newPins,
                            pinsConfirmed: pinsConfirmed14460,
                            hasTopStrip: hasTopStripForInitialLock14460,
                            hasChecklistBanner: checklistStore.state.showsInMyStuff
                        )
                    }
                    .onChange(of: pinManager.loadState) { _, _ in
                        landingVM.reconcilePinnedPins14460(
                            savedPins: pinManager.savedPins,
                            pinsConfirmed: pinsConfirmed14460,
                            hasTopStrip: hasTopStripForInitialLock14460,
                            hasChecklistBanner: checklistStore.state.showsInMyStuff
                        )
                    }
                    .onDisappear {
                        hasLeftMyStuffTab14337 = true
                        liveFeedRefreshTask14363?.cancel()
                        liveFeedRefreshTask14363 = nil
                        vm.stopRefresh()
                    }
                    .onChange(of: navCoordinator.selectedTab) { oldTab, newTab in
                        if oldTab == .myStuff && newTab != .myStuff {
                            hasLeftMyStuffTab14337 = true
                        } else if oldTab != .myStuff && newTab == .myStuff {
                            hasLeftMyStuffTab14337 = false
                            handleExplicitReturnToMyStuffTab14337()
                        }
                    }
                    .task(id: Self.signedInLoadTaskKey(
                        isAuthenticated: authManager.isAuthenticated,
                        activeFeedUserId: authManager.activeFeedUserId
                    )) {
                        guard authManager.isAuthenticated else { return }
                        vm.viewDidStart()
                        await vm.startLoad()
                    }
                    .task(id: landingRefreshKey295A) {
                        let hasStrip = hasTopStripForInitialLock14460
                        landingVM.lockInitialPresentationIfNeeded(
                            savedPins: pinManager.savedPins,
                            hasTopStrip: hasStrip,
                            hasChecklistBanner: checklistStore.state.showsInMyStuff,
                            pinsConfirmed: pinsConfirmed14460
                        )
                        guard !isWaitingForInitialSessionOrFeed295A else { return }
                        lastConsumedFeedPublishRevision14363 = vm.feedPublishRevision
                        let isExplicitFollowChange = landingVM.hasSettledInitialLoad
                            && followManager.userActionRevision != lastAppliedFollowRevision14337
                        lastAppliedFollowRevision14337 = followManager.userActionRevision
                        let pinsForRefresh = isExplicitFollowChange
                            ? pinManager.savedPins
                            : (landingVM.committedPinnedPins ?? pinManager.savedPins)
                        await landingVM.refresh(
                            followedSubjects: followManager.subjects,
                            savedPins: pinsForRefresh,
                            pinContent: pinContent.content,
                            signedInItems: authManager.isAuthenticated ? vm.items : [],
                            signedInTeamFutures: authManager.isAuthenticated ? vm.teamFutures : nil,
                            signedInTeamFeedFailed: authManager.isAuthenticated && vm.error != nil,
                            signedInTeamFuturesFailed: authManager.isAuthenticated && vm.teamFuturesFailed,
                            signedInTeamFuturesLoading: authManager.isAuthenticated && vm.teamFuturesLoading,
                            authLoading: authManager.isLoading,
                            signedInTeamFeedLoading: authManager.isAuthenticated && vm.loading,
                            signedInFeedLoaded: authManager.isAuthenticated && !vm.loading && vm.error == nil,
                            userInitiated: isExplicitFollowChange
                        )
                    }
                    .onChange(of: vm.teamFuturesFailed) { _, _ in
                        guard authManager.isAuthenticated else { return }
                        landingVM.applyTeamFuturesUpdate(
                            teamFutures: vm.teamFutures,
                            failed: vm.teamFuturesFailed,
                            loading: vm.teamFuturesLoading
                        )
                    }
                    .onChange(of: vm.teamFuturesLoading) { _, _ in
                        guard authManager.isAuthenticated else { return }
                        landingVM.applyTeamFuturesUpdate(
                            teamFutures: vm.teamFutures,
                            failed: vm.teamFuturesFailed,
                            loading: vm.teamFuturesLoading
                        )
                    }
                    .onChange(of: vm.teamFutures?.items.count ?? -1) { _, _ in
                        guard authManager.isAuthenticated else { return }
                        landingVM.applyTeamFuturesUpdate(
                            teamFutures: vm.teamFutures,
                            failed: vm.teamFuturesFailed,
                            loading: vm.teamFuturesLoading
                        )
                    }
                    .onChange(of: vm.feedPublishRevision) { _, newRevision in
                        guard authManager.isAuthenticated,
                              !isWaitingForInitialSessionOrFeed295A,
                              landingVM.hasSettledInitialLoad,
                              !landingVM.isPreloadedSnapshot,
                              !isExplicitFeedReloadInFlight14363,
                              newRevision > lastConsumedFeedPublishRevision14363 else {
                            return
                        }
                        lastConsumedFeedPublishRevision14363 = newRevision
                        let pinsForRefresh = landingVM.committedPinnedPins ?? pinManager.savedPins
                        liveFeedRefreshTask14363?.cancel()
                        liveFeedRefreshTask14363 = Task {
                            await landingVM.refresh(
                                followedSubjects: followManager.subjects,
                                savedPins: pinsForRefresh,
                                pinContent: pinContent.content,
                                signedInItems: vm.items,
                                signedInTeamFutures: vm.teamFutures,
                                signedInTeamFeedFailed: vm.error != nil,
                                signedInTeamFuturesFailed: vm.teamFuturesFailed,
                                signedInTeamFuturesLoading: vm.teamFuturesLoading,
                                authLoading: authManager.isLoading,
                                signedInTeamFeedLoading: vm.loading,
                                signedInFeedLoaded: !vm.loading && vm.error == nil,
                                userInitiated: false
                            )
                        }
                    }
                    .onChange(of: scenePhase) { _, newPhase in
                        switch newPhase {
                        case .background:
                            leftToBackground14363 = true
                            liveFeedRefreshTask14363?.cancel()
                            liveFeedRefreshTask14363 = nil
                            vm.stopRefresh()
                        case .active:
                            if leftToBackground14363 && !hasLeftMyStuffTab14337 {
                                leftToBackground14363 = false
                                handleExplicitReturnToMyStuffTab14337()
                            }
                        default:
                            break
                        }
                    }
                } else if authManager.isLoading {
                    ScrollView {
                        VStack(spacing: 16) {
                            managePinsHeaderRow13661
                            SiriProbabilityTip12315()
                            ProgressView()
                                .padding(.top, 48)
                        }
                        .frame(maxWidth: .infinity)
                    }
                } else if !authManager.isAuthenticated {
                    signInView
                } else if authManager.user?.onboardingCompleted != true {
                    onboardingPromptView
                } else {
                    teamFeedView
                }
            }
            .navigationTitle("My Stuff")
            #if os(iOS)
            .navigationBarTitleDisplayMode(myStuffTitleDisplayMode)
            #endif
            .toolbar {
                // Gated on being SIGNED IN and nothing else. It used to also
                // require `onboardingCompleted`, which on iPhone hid the only
                // route to Preferences — and so the only route to Delete
                // Account — from exactly the account App Review creates: a
                // brand-new sign-in that has not finished onboarding. That is
                // the "no option to initiate account deletion was found" of
                // the May 25 rejection (Guideline 5.1.1(v), #678).
                if Self.showsSettingsEntry(
                    isAuthenticated: authManager.isAuthenticated,
                    onboardingCompleted: authManager.user?.onboardingCompleted == true
                ) {
                    ToolbarItem(placement: .confirmationAction) {
                        NavigationLink(value: Route.preferences) {
                            Image(systemName: "gearshape")
                                .font(.body)
                                .accessibilityLabel("Settings")
                        }
                    }
                }
            }
            .navigationDestination(for: Route.self) { RouteDestination(route: $0) }
        }
        .sheet(isPresented: $showPinManagement, onDismiss: {
            let hasStrip = !supportedFollowSubjects14337.isEmpty || !pinManager.savedPins.isEmpty
            landingVM.syncPinnedPinsOnExplicitReturn14337(
                savedPins: pinManager.savedPins,
                hasTopStrip: hasStrip,
                hasChecklistBanner: checklistStore.state.showsInMyStuff
            )
        }) {
            PinManagementView().environmentObject(pinManager)
        }
        .sheet(item: $checklistStepToOpen364A) { row in
            FirstRunChecklistRootView364A(initialStep: row, entryPoint: "my_stuff_banner")
                .environmentObject(authManager)
                .environmentObject(pinManager)
                .environment(\.followManager295A, followManager)
                .environment(\.firstRunChecklistStore364A, checklistStore)
        }
        // #10011 — pinned content is read from the saved IDs themselves, so it
        // never depends on the team feed, onboarding or sign-in state.
        .task(id: pinManager.savedPins) {
            vm.setHasPins(hasPins)
            await pinContent.load(pinManager.savedPins)
        }
        // #10874 — saved pins it described (or found gone) reach Spotlight.
        .spotlightSavedContent10874(pinContent, pins: pinManager)
        .onChange(of: pinManager.identityGeneration) { _, _ in
            pinContent.reset()
            Task { await pinContent.load(pinManager.savedPins) }
        }
        .onAppear {
            vm.setHasPins(hasPins)
            AnalyticsService.trackScreen(name: "my_stuff", type: "my_stuff")
            let nonSetCount = followManager.nonFirstRunSetFollowCount14488
            checklistStore.syncFollowCount(nonSetCount, markFollowCompleted: nonSetCount > 0)
            checklistStore.syncAuthState(isAuthenticated: authManager.isAuthenticated)
            checklistStore.syncAlertsState(isEnabled: GameAlertsPreference13083.shared.isEnabled)
            if authManager.isListedLabeler && dailyLabelingStore14562.batches.isEmpty {
                Task { await dailyLabelingStore14562.refreshIfListedLabeler(true) }
            }
        }
        .onChange(of: followManager.nonFirstRunSetFollowCount14488) { _, newCount in
            checklistStore.syncFollowCount(newCount, markFollowCompleted: newCount > 0)
        }
        .onChange(of: authManager.isAuthenticated) { _, authed in
            checklistStore.syncAuthState(isAuthenticated: authed)
        }
        .onReceive(NotificationCenter.default.publisher(for: .gameAlertsPreferenceDidChange13083)) { _ in
            checklistStore.syncAlertsState(isEnabled: GameAlertsPreference13083.shared.isEnabled)
        }
        .task {
            predictionStats = try? await APIClient.shared.fetchPredictionStats()
        }
        .onChange(of: navCoordinator.pendingRoute, initial: true) { _, _ in
            if navCoordinator.selectedTab == .myStuff,
               let route = navCoordinator.consumeRoute() {
                path.append(route)
            }
        }
        .onChange(of: path) { _, newPath in macPlace?.path = newPath }
        // Rebind on ANY auth identity change — login, logout, account switch, or a
        // failed restore dropping back to anonymous (L2-217 Item 2 / C88).
        // `activeFeedUserId` fires even on the nil→nil `user` restore-failure case
        // that `onChange(of: user)` would miss. Order matters: clear the previous
        // account's published state FIRST so its team cards cannot survive into the
        // new session even for a frame, then load under the new principal.
        .onChange(of: authManager.activeFeedUserId) { _, _ in
            lastEmittedRenderGenerationId = nil
            liveFeedRefreshTask14363?.cancel()
            liveFeedRefreshTask14363 = nil
            lastConsumedFeedPublishRevision14363 = 0
            leftToBackground14363 = false
            landingVM.resetPresentationStabilityForAccountChange()
            vm.resetForIdentityChange()
            Task { await vm.startLoad() }
        }
        // Acknowledge a newly stamped render generation even when SwiftUI retains
        // the same rows across a refresh and therefore does not re-fire `onAppear`.
        .onChange(of: vm.firstRenderGeneration) { _, _ in
            emitMyStuffFirstRenderIfNeeded()
        }
    }

    /// Emit the on-screen first-render milestone once per render generation
    /// (L2-217 Item 3 / C88), when the first real team card appears OR when the
    /// view model stamps a new token. BOTH the elapsed time and the item count come
    /// from that frozen token — never a live `vm.items.count` the optional futures
    /// merge could have changed. The view model stamps no token for an empty
    /// success, a required failure, a cancellation, or a superseded identity, so
    /// none of those can emit a first-card time.
    private func emitMyStuffFirstRenderIfNeeded() {
        guard let decision = MyStuffFirstRender.generationDecision(
            generation: vm.firstRenderGeneration,
            lastEmittedGenerationId: lastEmittedRenderGenerationId,
            now: Date()
        ) else { return }
        lastEmittedRenderGenerationId = decision.generation.generation
        AnalyticsService.trackMyStuffFirstRender(
            firstRenderMs: decision.ms,
            itemCount: decision.generation.itemCount,
            fromCache: decision.generation.fromCache
        )
    }

    // MARK: - State 1: Sign In

    private var signInView: some View {
        ScrollView {
            VStack(spacing: 32) {
                VStack(spacing: 8) {
                    managePinsHeaderRow13661
                    SiriProbabilityTip12315()
                }
                pinnedStack
                    .padding(.top, 8)
                VStack(spacing: 12) {
                    BainLuckMarkView(size: 48)
                    // #6501: the headline is the loudest half of the pitch, and
                    // it led with the surface `ReleaseSurfaces` switched off.
                    // The two perks below that survive the flag are teams and
                    // the feed, so that is what the headline promises.
                    Text(ReleaseSurfaces.predictionsExperienceEnabled
                         ? "Your Predictions,\nYour Teams"
                         : "Your Teams,\nYour Feed")
                        .font(.largeTitle.weight(.black))
                        .multilineTextAlignment(.center)
                    Text("Sign in to unlock everything")
                        .font(.subheadline)
                        .foregroundStyle(DS.textSecondaryReadable)
                }
                .padding(.top, 40)

                VStack(spacing: 12) {
                    signInPerk(icon: "heart.fill", color: .red, title: "Follow your teams", desc: "See all your teams' probabilities, futures, and playoff paths in one place")
                    signInPerk(icon: "safari.fill", color: .blue, title: "Personalized Discover", desc: "Your feed learns what you care about and surfaces more of it")
                    // #6501: the sign-in wall is the third entry point to the
                    // experience #6445 hid — it SELLS it. A reader who signed in
                    // on the strength of these two rows found neither, because
                    // the same build gates the summary they promise.
                    if ReleaseSurfaces.predictionsExperienceEnabled {
                        signInPerk(icon: "flame.fill", color: .orange, title: "Prediction streaks", desc: "Track your Higher/Lower accuracy and streaks across devices")
                        signInPerk(icon: "chart.line.uptrend.xyaxis", color: .purple, title: "Prediction history", desc: "See your accuracy, category breakdowns, and badges")
                    }
                }
                .padding(.horizontal, 24)

                VStack(spacing: 12) {
                    Button {
                        authManager.signInWithApple()
                    } label: {
                        HStack {
                            Image(systemName: "apple.logo")
                            Text("Sign in with Apple")
                                .fontWeight(.semibold)
                        }
                        .frame(maxWidth: .infinity)
                        .frame(height: 50)
                        .foregroundStyle(.white)
                        .background(.black)
                        .clipShape(RoundedRectangle(cornerRadius: 12))
                    }
                    .disabled(authManager.isSigningIn)

                    Button {
                        authManager.signInWithGoogle()
                    } label: {
                        HStack {
                            Image(systemName: "g.circle.fill")
                            Text("Sign in with Google")
                                .fontWeight(.semibold)
                        }
                        .frame(maxWidth: .infinity)
                        .frame(height: 50)
                        .foregroundStyle(.white)
                        .background(Color(red: 0.102, green: 0.392, blue: 0.839))
                        .clipShape(RoundedRectangle(cornerRadius: 12))
                    }
                    .disabled(authManager.isSigningIn)

                    if let error = authManager.error {
                        Text(error)
                            .font(.caption)
                            .foregroundStyle(.red)
                            .multilineTextAlignment(.center)
                            .onTapGesture { authManager.error = nil }
                    }
                }
                .padding(.horizontal, 40)

                Text("You can browse everything without signing in.")
                    .font(.caption)
                    .foregroundStyle(DS.textSecondaryReadable)
                    .padding(.bottom, 40)
            }
            .frame(maxWidth: Self.signInMaxWidth)
            .frame(maxWidth: .infinity)
        }
    }

    private func signInPerk(icon: String, color: Color, title: String, desc: String) -> some View {
        HStack(alignment: .top, spacing: 14) {
            Image(systemName: icon)
                .font(.title3)
                .foregroundStyle(color)
                .frame(width: 32)
            VStack(alignment: .leading, spacing: 2) {
                Text(title)
                    .font(.subheadline.weight(.semibold))
                Text(desc)
                    .font(.caption)
                    .foregroundStyle(DS.textSecondaryReadable)
            }
            Spacer()
        }
        .padding(14)
        .background(Color.secondary.opacity(0.06), in: RoundedRectangle(cornerRadius: 12))
    }

    // MARK: - State 2: Onboarding Prompt

    private var onboardingPromptView: some View {
        ScrollView {
            VStack(spacing: 24) {
                VStack(spacing: 8) {
                    managePinsHeaderRow13661
                    SiriProbabilityTip12315()
                }
                if hasPins {
                    // #10011 — saved pins are shown before onboarding finishes.
                    pinnedStack
                }
                onboardingPromptContent
                    .padding(.vertical, 24)
            }
            .frame(maxWidth: .infinity)
        }
        #if os(iOS)
        .fullScreenCover(isPresented: $showOnboarding) {
            OnboardingView(entryPoint: "my_stuff")
                .environmentObject(authManager)
        }
        #else
        .sheet(isPresented: $showOnboarding) {
            OnboardingView(entryPoint: "my_stuff")
                .environmentObject(authManager)
                .frame(minWidth: 500, minHeight: 400)
        }
        #endif
    }

    private var onboardingPromptContent: some View {
        VStack(spacing: 20) {
            Image(systemName: "heart.circle.fill")
                .font(.system(size: 56))
                .foregroundStyle(.blue)

            Text("Follow some teams to get started")
                .font(.title2)
                .fontWeight(.semibold)

            Text("Tell us what you're into and we'll personalize your feed.")
                .font(.subheadline)
                .foregroundStyle(.secondary)
                .multilineTextAlignment(.center)
                .padding(.horizontal, 40)

            if let name = authManager.user?.displayName ?? authManager.user?.email {
                Text("Signed in as \(name)")
                    .font(.caption)
                    .foregroundStyle(.tertiary)
            }

            Button {
                showOnboarding = true
            } label: {
                Text("Get Started")
                    .fontWeight(.semibold)
                    .frame(maxWidth: .infinity)
                    .frame(height: 50)
                    .foregroundStyle(.white)
                    .background(.blue)
                    .clipShape(RoundedRectangle(cornerRadius: 12))
            }
            .padding(.horizontal, 40)
        }
    }

    // MARK: - State 3: Team Feed

    private var teamFeedView: some View {
        Group {
            if hasPins {
                // #10011 — the Pinned section stays reachable while the team
                // feed loads, fails or is empty; that state becomes a row.
                teamFeedList
            } else if vm.loading {
                ScrollView {
                    VStack(spacing: 12) {
                        managePinsHeaderRow13661
                        SiriProbabilityTip12315()
                        SkeletonFeedView()
                    }
                }
            } else if let error = vm.error, vm.items.isEmpty {
                ScrollView {
                    VStack(spacing: 24) {
                        VStack(spacing: 8) {
                            managePinsHeaderRow13661
                            SiriProbabilityTip12315()
                        }
                        ContentUnavailableView {
                            Label("Couldn't Load Feed", systemImage: "wifi.exclamationmark")
                        } description: {
                            Text(error)
                        } actions: {
                            Button {
                                Task { await vm.startLoad() }
                            } label: {
                                Text("Try again")
                                    .fontWeight(.semibold)
                                    .frame(minHeight: 36)
                            }
                            .buttonStyle(.borderedProminent)
                            .accessibilityIdentifier("myStuff.retryRequiredFeed")
                        }
                        .padding(.top, 32)
                    }
                }
                .noteReviewPromptTrouble12304()
            } else if vm.items.isEmpty && (vm.teamFuturesFailed || vm.teamFuturesLoading) {
                ScrollView {
                    VStack(spacing: 12) {
                        VStack(spacing: 8) {
                            managePinsHeaderRow13661
                            SiriProbabilityTip12315()
                        }
                        teamFuturesEmptyStateView
                    }
                }
            } else if vm.items.isEmpty {
                ScrollView {
                    VStack(spacing: 16) {
                        VStack(spacing: 8) {
                            managePinsHeaderRow13661
                            SiriProbabilityTip12315()
                        }
                        Image(systemName: "sportscourt")
                            .font(.system(size: 48))
                            .foregroundStyle(.secondary.opacity(0.5))
                            .padding(.top, 48)
                        Text("No Games Right Now")
                            .font(.title3)
                            .fontWeight(.semibold)
                        Text("Your teams don't have any games coming up.\nPull down to refresh.")
                            .font(.subheadline)
                            .foregroundStyle(.secondary)
                            .multilineTextAlignment(.center)
                    }
                    .padding(.horizontal, 40)
                }
            } else {
                teamFeedList
            }
        }
        .task {
            // Route every entry point through the single owned load rail so a
            // re-appearance supersedes (cancels + joins) the prior load rather than
            // running an overlapping one (L2-217 Item 2 / C88).
            vm.viewDidStart()
            if vm.items.isEmpty {
                // 🔴 Arm the felt-number rail on tab activation with an empty
                // screen (CERT-782). This branch only renders for a signed-in,
                // onboarded reader, so the sign-in and onboarding screens — which
                // legitimately show no cards — are never armed and can never
                // manufacture a `no_card` row.
                ScreenTimingSession.armScreen(surface: ScreenTimingSurface.myStuff)
            }
            await vm.startLoad()
        }
        .onChange(of: vm.loading) { _, loading in
            guard !loading, vm.items.isEmpty else { return }
            ScreenTimingSession.reportOutcome(
                surface: ScreenTimingSurface.myStuff,
                outcome: vm.error == nil ? "empty" : "error"
            )
        }
        .onDisappear {
            // Real termination, not just a discard: cancels the owned load and its
            // optional futures sibling, stops the refresh timer, and invalidates the
            // generation so a request that outraces cancellation cannot publish.
            vm.viewDidStop()
            ScreenTimingSession.disarmScreen(surface: ScreenTimingSurface.myStuff)
        }
    }

    private var hasPins: Bool { !pinManager.savedPins.isEmpty }

    private var landingCardSurface14337: Color {
        colorScheme == .dark ? Color.cardBackground : DS.cardBg
    }

    private var landingCardBorder14337: Color {
        colorScheme == .dark ? HeadlineStyleTable199.cardBorderInk : DS.border
    }

    @ViewBuilder
    private func pinnedSlotCard14337(for pin: SavedPin) -> some View {
        let state = MyStuffPinnedSlotState14337.resolve(
            pin: pin,
            feed: vm.items,
            content: pinContent.content
        )
        MyStuffPinnedSlotCard14337(
            pin: pin,
            state: state,
            cardSurface: landingCardSurface14337,
            cardBorder: landingCardBorder14337,
            onOpenEvent: { id in path.append(Route.eventDetail(id: id)) },
            onOpenMarket: { id in path.append(Route.futuresDetail(id: id)) },
            onRetry: { Task { await pinContent.load(pinManager.savedPins, retryFailed: true) } },
            onRemove: { pinManager.togglePin(type: pin.type, id: pin.value) }
        )
    }

    /// The Pinned section for a `List`: every pin sits in a fixed-height slot from
    /// frame 1 so loading, slow, and failed transitions never move rows below (#14337).
    @ViewBuilder
    private func pinnedListSections(twoColumns: Bool) -> some View {
        let pins = pinsConfirmed14460 ? pinManager.savedPins : []
        if !pins.isEmpty {
            Section {
                if twoColumns {
                    let masonryColumns = DiscoverMasonry.columns(
                        cardCount: pins.count,
                        columnCount: 2
                    )
                    let rankOrder = (0..<(masonryColumns.map(\.count).max() ?? 0)).flatMap { row in
                        masonryColumns.compactMap { row < $0.count ? $0[row] : nil }
                    }
                    TwoColumnMasonryLayout108(spacing: DiscoverMasonry.listCardSpacing) {
                        ForEach(Array(rankOrder.enumerated()), id: \.element) { rank, idx in
                            let pin = pins[idx]
                            pinnedSlotCard14337(for: pin)
                                .accessibilitySortPriority(RegularWidthTwoColumnGrid108.sortPriority(index: rank))
                        }
                    }
                    .listRowInsets(EdgeInsets(top: 8, leading: 16, bottom: 8, trailing: 16))
                    .listRowBackground(Color.clear)
                    .listRowSeparator(.hidden)
                } else {
                    ForEach(pins) { pin in
                        pinnedSlotCard14337(for: pin)
                            .listRowInsets(EdgeInsets(top: 5, leading: 16, bottom: 5, trailing: 16))
                            .listRowBackground(Color.clear)
                            .listRowSeparator(.hidden)
                            .swipeActions(edge: .trailing, allowsFullSwipe: true) {
                                Button {
                                    pinManager.togglePin(type: pin.type, id: pin.value)
                                } label: {
                                    Label("Unpin", systemImage: "bookmark.slash")
                                }
                                .tint(.gray)
                            }
                    }
                }
            } header: {
                SectionBandHeaderView(
                    title: "Pinned",
                    systemImage: "bookmark.fill",
                    imageColor: .orange,
                    count: pins.count
                )
            }
        }
    }

    /// The same fixed-height Pinned content for the signed-out and onboarding screens,
    /// which are scroll views rather than lists.
    @ViewBuilder
    private var pinnedStack: some View {
        let pins = pinsConfirmed14460 ? pinManager.savedPins : []
        if !pins.isEmpty {
            VStack(alignment: .leading, spacing: MyStuffPinnedSlotLayout14337.slotSpacing) {
                Label("Pinned", systemImage: "bookmark.fill")
                    .foregroundStyle(.orange)
                    .font(.subheadline.weight(.semibold))
                ForEach(pins) { pin in
                    pinnedSlotCard14337(for: pin)
                }
            }
            .padding(.horizontal, 16)
            .frame(maxWidth: sizeClass == .regular ? MyStuffLandingLayout13770.singleColumnMaxWidth : .infinity)
            .frame(maxWidth: .infinity)
            .accessibilityIdentifier("myStuffPinnedContent")
        }
    }

    @ViewBuilder
    private var teamFuturesEmptyStateView: some View {
        if vm.teamFuturesFailed {
            ContentUnavailableView {
                Label("Couldn't Load Your Teams' Futures", systemImage: "exclamationmark.triangle")
            } description: {
                Text("Your teams are still saved. This part didn't load.")
            } actions: {
                Button {
                    Task { await vm.retryTeamFutures() }
                } label: {
                    if vm.teamFuturesLoading {
                        ProgressView()
                            .frame(minHeight: 36)
                    } else {
                        Text("Try again")
                            .fontWeight(.semibold)
                            .frame(minHeight: 36)
                    }
                }
                .buttonStyle(.borderedProminent)
                .disabled(vm.teamFuturesLoading)
                .accessibilityIdentifier("myStuff.retryTeamFutures")
            }
            .accessibilityIdentifier("myStuff.teamFuturesEmptyError")
            .noteReviewPromptTrouble12304()
        } else {
            ProgressView("Loading your teams' futures…")
                .frame(maxWidth: .infinity, maxHeight: .infinity)
        }
    }

    /// With pins on screen, an unloaded / failed / empty team feed is one row
    /// under them instead of a full-screen state that would hide them.
    @ViewBuilder
    private var teamFeedStatusRow: some View {
        if vm.items.isEmpty {
            Section {
                if vm.loading {
                    HStack(spacing: 8) { ProgressView(); Text("Loading your teams…").foregroundStyle(.secondary) }
                } else if vm.error != nil {
                    HStack(spacing: 12) {
                        Text("Couldn't load your teams' games.")
                            .foregroundStyle(.secondary)
                        Spacer(minLength: 8)
                        Button("Try again") {
                            Task { await vm.startLoad() }
                        }
                        .buttonStyle(.bordered)
                        .accessibilityIdentifier("myStuff.retryStatusRowFeed")
                    }
                    .noteReviewPromptTrouble12304()
                } else if vm.teamFuturesFailed {
                    HStack(alignment: .center, spacing: 12) {
                        VStack(alignment: .leading, spacing: 2) {
                            Text("Couldn't load your teams' futures")
                                .font(.subheadline.weight(.semibold))
                            Text("Your teams are still saved. This part didn't load.")
                                .font(.caption)
                                .foregroundStyle(.secondary)
                        }
                        Spacer(minLength: 8)
                        Button {
                            Task { await vm.retryTeamFutures() }
                        } label: {
                            if vm.teamFuturesLoading {
                                ProgressView()
                                    .controlSize(.small)
                            } else {
                                Text("Try again")
                            }
                        }
                        .buttonStyle(.bordered)
                        .disabled(vm.teamFuturesLoading)
                        .accessibilityIdentifier("myStuff.retryStatusRowFutures")
                    }
                    .noteReviewPromptTrouble12304()
                } else if vm.teamFuturesLoading {
                    HStack(spacing: 8) {
                        ProgressView()
                            .controlSize(.small)
                        Text("Loading your teams' futures…")
                            .foregroundStyle(.secondary)
                    }
                } else {
                    Text("Your teams don't have any games coming up.").foregroundStyle(.secondary)
                }
            }
        }
    }

    private var teamFuturesErrorSection: some View {
        Section {
            HStack(alignment: .center, spacing: 12) {
                Image(systemName: "exclamationmark.triangle.fill")
                    .foregroundStyle(.orange)
                VStack(alignment: .leading, spacing: 2) {
                    Text("Couldn't load your teams' futures")
                        .font(.subheadline.weight(.semibold))
                    Text("Your teams are still saved. This part didn't load.")
                        .font(.caption)
                        .foregroundStyle(.secondary)
                }
                Spacer(minLength: 8)
                Button {
                    Task { await vm.retryTeamFutures() }
                } label: {
                    if vm.teamFuturesLoading {
                        ProgressView()
                            .controlSize(.small)
                    } else {
                        Text("Try again")
                    }
                }
                .buttonStyle(.bordered)
                .disabled(vm.teamFuturesLoading)
                .accessibilityIdentifier("myStuff.retrySectionFutures")
            }
            .noteReviewPromptTrouble12304()
        } header: {
            Label("Futures", systemImage: "trophy.fill")
        }
    }


    private var teamFeedList: some View {
        GeometryReader { geo in
            let innerWidth = RegularWidthTwoColumnGrid108.innerWidth(containerWidth: geo.size.width)
            let twoColumns = RegularWidthTwoColumnGrid108.columnCount(
                horizontalSizeClass: sizeClass,
                dynamicTypeSize: dynamicTypeSize,
                availableWidth: innerWidth
            ) == 2
            List {
                Section {
                    VStack(spacing: 8) {
                        managePinsHeaderRow13661
                        SiriProbabilityTip12315()
                    }
                    .listRowInsets(EdgeInsets())
                    .listRowBackground(Color.clear)
                    .listRowSeparator(.hidden)
                }

                // #6445: the same unfinished experience Discover's challenge card
                // and resolution digest promote. See `ReleaseSurfaces` — saved
                // predictions and history are untouched, only this summary is.
                if ReleaseSurfaces.predictionsExperienceEnabled,
                   let stats = predictionStats, stats.total > 0 {
                    Section {
                        NavigationLink(value: Route.predictionStats) {
                            HStack(spacing: 16) {
                                VStack(spacing: 2) {
                                    Text("\(Int(stats.accuracy * 100))%")
                                        .font(.title2.weight(.black).monospacedDigit())
                                        .foregroundStyle(stats.accuracy >= 0.6 ? .green : stats.accuracy >= 0.45 ? .primary : .red)
                                    Text("Accuracy")
                                        .font(.caption2)
                                        .foregroundStyle(.secondary)
                                }
                                .frame(width: 70)

                                VStack(alignment: .leading, spacing: 4) {
                                    HStack(spacing: 12) {
                                        Label("\(stats.total) predictions", systemImage: "target")
                                        if stats.currentStreak > 1 {
                                            Label("\(stats.currentStreak) streak", systemImage: "flame.fill")
                                                .foregroundStyle(.orange)
                                        }
                                    }
                                    .font(.caption.weight(.semibold))

                                    if stats.bestStreak > 1 {
                                        Text("Best streak: \(stats.bestStreak)")
                                            .font(.caption2)
                                            .foregroundStyle(.secondary)
                                    }
                                }

                                Spacer()
                            }
                            .padding(.vertical, 4)
                        }
                    } header: {
                        Label("Predictions", systemImage: "chart.bar.fill")
                    }
                }

                pinnedListSections(twoColumns: twoColumns)
                teamFeedStatusRow
                if !vm.liveNow.isEmpty {
                    // live/048 — the header reads the bucket. See `EventState`.
                    feedSection(title: EventState.liveSectionTitle(hasSuspended: vm.liveNowHasSuspended), systemImage: "circle.fill", imageColor: .red, items: vm.liveNow, twoColumns: twoColumns)
                }
                if !vm.justHappened.isEmpty {
                    feedSection(title: "Just Happened", systemImage: "clock.arrow.circlepath", imageColor: .secondary, items: vm.justHappened, twoColumns: twoColumns)
                }
                if !vm.upcoming.isEmpty {
                    feedSection(title: "Upcoming", systemImage: "calendar", imageColor: .blue, items: vm.upcoming, twoColumns: twoColumns)
                }
                if !vm.topMarkets.isEmpty {
                    feedSection(title: "Your Markets", systemImage: "chart.bar.fill", imageColor: .purple, items: vm.topMarkets, twoColumns: twoColumns)
                }
                if let futures = vm.teamFutures, !futures.items.isEmpty {
                    TeamFuturesSection(futures: futures, path: $path, twoColumns: twoColumns)
                } else if vm.teamFuturesFailed {
                    teamFuturesErrorSection
                }

                Section {
                    if authManager.isListedLabeler {
                        NavigationLink(value: Route.dailyLabeling14562()) {
                            TodayLabelingRow14562(
                                remainingCount: dailyLabelingStore14562.remainingDailyCount,
                                dailyStreak: dailyLabelingStore14562.dailyStreak,
                                surfaceStyle: .listRow
                            )
                        }
                    }
                    if authManager.isAdmin {
                        NavigationLink(value: Route.discoverLabeling) {
                            Label("Discover Labeling", systemImage: "tag.circle.fill")
                        }
                    }
                    NavigationLink(value: Route.about) {
                        Label("About Bain Luck", systemImage: "info.circle")
                    }
                }
            }
            .frame(maxWidth: .infinity, maxHeight: .infinity)
            #if os(iOS)
            .listStyle(.insetGrouped)
            #endif
            .refreshable {
                async let pins: Void = pinContent.load(pinManager.savedPins, refresh: true)
                await vm.startLoad()
                await pins
                #if os(iOS)
                UIImpactFeedbackGenerator(style: .light).impactOccurred()
                #endif
            }
            .macReadingOffset(macPlace)
        }
    }

    // MARK: - Section Builder

    private func feedSection(title: String, systemImage: String, imageColor: Color, items: [FeedItem], count: Int? = nil, twoColumns: Bool = false) -> some View {
        Section {
            if sizeClass == .regular {
                let detectedColumns = DiscoverMasonry.listColumnCount(availableWidth: gridWidth)
                let columnCount = (dynamicTypeSize.isAccessibilitySize || !twoColumns)
                    ? 1
                    : min(2, detectedColumns)
                let masonryColumns = DiscoverMasonry.columns(
                    cardCount: items.count,
                    columnCount: columnCount
                )
                let rankOrder = (0..<(masonryColumns.map(\.count).max() ?? 0)).flatMap { row in
                    masonryColumns.compactMap { row < $0.count ? $0[row] : nil }
                }
                Group {
                    if columnCount == 2 {
                        // Regular width >= 700 pt inner, non-AX: lay out cards round-robin in two
                        // top-aligned columns while keeping source rank order for VoiceOver.
                        TwoColumnMasonryLayout108(spacing: DiscoverMasonry.listCardSpacing) {
                            ForEach(Array(rankOrder.enumerated()), id: \.element) { rank, idx in
                                feedRow(items[idx])
                                    .padding(12)
                                    .background(Color.cardBackgroundDark)
                                    .clipShape(RoundedRectangle(cornerRadius: 12))
                                    .contextMenu { pinContextMenu(items[idx]) }
                                    .onAppear { emitMyStuffFirstRenderIfNeeded() }
                                    .accessibilitySortPriority(RegularWidthTwoColumnGrid108.sortPriority(index: rank))
                            }
                        }
                    } else {
                        VStack(spacing: DiscoverMasonry.listCardSpacing) {
                            ForEach(rankOrder, id: \.self) { idx in
                                feedRow(items[idx])
                                    .padding(12)
                                    .background(Color.cardBackgroundDark)
                                    .clipShape(RoundedRectangle(cornerRadius: 12))
                                    .contextMenu { pinContextMenu(items[idx]) }
                                    .onAppear { emitMyStuffFirstRenderIfNeeded() }
                            }
                        }
                        .frame(maxWidth: .infinity)
                    }
                }
                .background(
                    GeometryReader { geo in
                        Color.clear
                            .onAppear { gridWidth = geo.size.width }
                            .onChange(of: geo.size.width) { _, newValue in
                                gridWidth = newValue
                            }
                    }
                )
                .listRowInsets(EdgeInsets(top: 8, leading: 16, bottom: 8, trailing: 16))
                .listRowBackground(Color.clear)
                .listRowSeparator(.hidden)
            } else {
                ForEach(items) { item in
                    feedRow(item)
                        .listRowInsets(EdgeInsets(top: 8, leading: 12, bottom: 8, trailing: 12))
                        .swipeActions(edge: .trailing, allowsFullSwipe: true) {
                            pinSwipeButton(item)
                        }
                        .onAppear { emitMyStuffFirstRenderIfNeeded() }
                }
            }
        } header: {
            SectionBandHeaderView(
                title: title,
                systemImage: systemImage,
                imageColor: imageColor,
                count: count ?? items.count
            )
        }
    }

    // MARK: - Row

    @ViewBuilder
    private func feedRow(_ item: FeedItem) -> some View {
        if item.type == "event", let event = item.event {
            Button {
                path.append(Route.eventDetail(id: event.id))
            } label: {
                EventCardView(
                    event: event,
                    reason: item.reason,
                    personalizationReasons: item.personalizationReasons,
                    headline: item.headline
                )
            }
            .buttonStyle(.plain)
        } else if item.type == "futures", let futures = item.futures {
            Button {
                path.append(Route.futuresDetail(id: futures.id))
            } label: {
                if let matched = futures.matchedOutcomes, !matched.isEmpty {
                    MyTeamFuturesCard(futures: futures, matchedOutcomes: matched)
                } else {
                    FuturesCardView(futures: futures)
                }
            }
            .buttonStyle(.plain)
        }
    }

    // MARK: - Swipe to Pin

    @ViewBuilder
    private func pinSwipeButton(_ item: FeedItem) -> some View {
        if let pinInfo = pinInfo(for: item) {
            let isPinned = pinManager.isPinned(type: pinInfo.type, id: pinInfo.id)
            Button {
                pinManager.togglePin(type: pinInfo.type, id: pinInfo.id)
            } label: {
                Label(isPinned ? "Unpin" : "Pin", systemImage: isPinned ? "bookmark.slash" : "bookmark")
            }
            .tint(isPinned ? .gray : .orange)
        }
    }

    // MARK: - Context Menu Pin (iPad)

    static func eventCopyProbabilityText(_ event: FeedEventData) -> String? {
        guard !EventState.isFinished(event.status),
              event.heroProbabilitySource != "settled",
              let probability = CompactGameCard12616.currentOddsForCard(event)?.homeProbability else {
            return nil
        }
        return "\(event.homeTeam): \(formatProbability(probability))"
    }

    @ViewBuilder
    private func pinContextMenu(_ item: FeedItem) -> some View {
        if let pinInfo = pinInfo(for: item) {
            let isPinned = pinManager.isPinned(type: pinInfo.type, id: pinInfo.id)
            Button {
                pinManager.togglePin(type: pinInfo.type, id: pinInfo.id)
            } label: {
                Label(isPinned ? "Unpin" : "Pin", systemImage: isPinned ? "bookmark.slash" : "bookmark")
            }
        }
        if let event = item.event {
            if let text = Self.eventCopyProbabilityText(event) {
                Button {
                    copyToClipboard(text)
                } label: {
                    Label("Copy Probability", systemImage: "doc.on.doc")
                }
            }
            Divider()
            Button {
                copyToClipboard(eventShareURL(event.id))
            } label: {
                Label("Copy Link", systemImage: "link")
            }
            ShareLink(item: URL(string: eventShareURL(event.id)) ?? bainLuckFallbackURL) {
                Label("Share", systemImage: "square.and.arrow.up")
            }
            #if os(macOS)
            Button {
                openWindow(value: event.id)
            } label: {
                Label("Open in New Window", systemImage: "macwindow.badge.plus")
            }
            #endif
        } else if let futures = item.futures {
            if let leader = futures.topOutcomes?.first, let prob = leader.probability {
                Button {
                    let text = "\(leader.name): \(formatProbability(prob))"
                    copyToClipboard(text)
                } label: {
                    Label("Copy Probability", systemImage: "doc.on.doc")
                }
            }
            Divider()
            Button {
                copyToClipboard(futuresShareURL(futures.id))
            } label: {
                Label("Copy Link", systemImage: "link")
            }
            ShareLink(item: URL(string: futuresShareURL(futures.id)) ?? bainLuckFallbackURL) {
                Label("Share", systemImage: "square.and.arrow.up")
            }
        }
    }

    private func pinInfo(for item: FeedItem) -> (type: String, id: Int)? {
        if item.type == "event", let event = item.event {
            return ("event", event.id)
        } else if item.type == "futures", let futures = item.futures {
            return ("future", futures.id)
        }
        return nil
    }
}

// MARK: - Cross-Source Merging + Progression Detection

/// Source display metadata.
private let sourceColors: [String: Color] = [
    "polymarket": Color.blue,
    "kalshi": Color.green,
    "odds_api": Color(white: 0.6),
]
/// #7036 — the merged-future rows print their probability in the matched team's
/// colour, on a white card.
///
/// **Internal, and keyed on the hex rather than the row.** `TeamFuturesSection`
/// and `MergedTeamFuture` are both file-private, and `MergedTeamFuture` cannot be
/// widened without dragging `TeamFutureItem` with it — so a test can reach
/// neither the row nor the view that builds it. Taking the stored hex keeps the
/// decision drivable by a test while leaving those types alone.
enum MyStuffTeamTextColour {

    /// The grey these rows already used for a team with no stored colour.
    /// Measured 4.83:1 against the white card, so the fallback clears the floor
    /// it is standing in for.
    static let fallbackHex = "#6b7280"

    /// `DS.cardBg` dark (`#1A1D24`) sits slightly above `darkSurfaceLuminance` (`0.012`),
    /// so we pass `0.0125` luminance alongside WCAG AA (`4.5:1`).
    private static let darkCardSurfaceLuminance: Double = 0.0125

    /// The team's colour when it is readable against the active card surface.
    static func probabilityHex(_ primaryColor: String?, colorScheme: ColorScheme = .light) -> String {
        TeamTextContrast.textHexOnSurface(
            primaryColor,
            fallback: fallbackHex,
            colorScheme: colorScheme,
            darkSurfaceLuminance: darkCardSurfaceLuminance,
            darkMinimumRatio: TeamTextContrast.darkTextMinimumRatio
        )
    }

    /// #7036, fourth arm — the crest circle beside those same rows, and on the
    /// playoff-journey card's header.
    ///
    /// Arm 3 left these two call sites alone on the reading that a logo tint is
    /// colour-as-BACKGROUND — an invisible shape rather than an unreadable
    /// number. That is true of exactly one of `TeamLogoView`'s three states. The
    /// other two draw the badge's LETTERS in this colour
    /// (`Text(...).foregroundStyle(color)` in `initialsFallback`) — so the tint
    /// is text, and it belongs under the same floor as the number beside it.
    ///
    /// Reachable by a FAILED crest fetch, not by a crest-less club: `teams` holds
    /// 0 rows that have a `primary_color` and no `logo_url_small` (measured
    /// 2026-09-20). This makes the offline/dead-CDN rendering legible for the 146
    /// clubs under 3:1; it does not change a warm render.
    ///
    /// Same rule and same default as `probabilityHex`, named separately so the
    /// wiring test can anchor on the site rather than on the rule.
    static func logoTintHex(_ primaryColor: String?, colorScheme: ColorScheme = .light) -> String {
        TeamTextContrast.textHexOnSurface(
            primaryColor,
            fallback: fallbackHex,
            colorScheme: colorScheme,
            darkSurfaceLuminance: darkCardSurfaceLuminance,
            darkMinimumRatio: TeamTextContrast.darkTextMinimumRatio
        )
    }

    /// #7036, sixth arm — the playoff-journey card's probability CAPSULE.
    ///
    /// **This is the site the issue opened with, and five arms walked past it.**
    /// `TeamTextContrast`'s own docstring names *"the Relegated bar was a white
    /// capsule on a near-white track"* as one of the three things Fulham's card
    /// lost. Arms 1–5 fixed the other two and every grep aimed at
    /// `primaryColor` missed this one, because the journey card reads
    /// `journey.teamColor` — the same stored hex under a different local name.
    ///
    /// **Why a fill gets the floor here when `DiscoverView.teamBadge` does not.**
    /// Arm 3 deferred colour-as-fill as "the shape question": an invisible tile
    /// loses decoration, not information, and its label sits outside it in the
    /// default text colour. This capsule is the third case, and neither of the
    /// first two: **the filled fraction IS the number.** At 45.5% the bar is the
    /// only graphical read of that probability, and when its fill cannot be told
    /// from its track the bar reads EMPTY — not "unstyled", *wrong*, and
    /// contradicting the `45%` printed beside it. That is arms 1–5's
    /// unreadable-number defect wearing a capsule.
    ///
    /// **Reachable from served data today**, unlike arm 4's failure path.
    /// `/api/shared/team-futures` (2026-09-20) serves the New Orleans Saints at
    /// **45.5%** for *NFC South Division Winner* in `#d3bc8d` (1.85:1), the
    /// Nashville Predators' three-stage journey in `#fdba31` (1.72:1) and the
    /// Golden State Warriors' *NBA Championship Winner* in `#fdb927` (1.73:1).
    /// A person who follows any of them sees those bars today.
    ///
    /// 🪤 **The fill is drawn at 0.5 opacity over the TRACK, not over the card,**
    /// so the ratio this floor computes is not the ratio the eye gets — and the
    /// composite is worse than the raw number, not better: `#ffffff` at half
    /// alpha over the track lands *lighter* than the track itself, which is why
    /// a full bar reads as an empty one. The floor is still the right instrument
    /// (a colour clearing 3:1 against white is dark enough to separate from the
    /// track by construction), and the composite is asserted from the real
    /// resolved system colours in the tests rather than argued here.
    ///
    /// Falls back to `fallbackHex`, so a floored club's bar is drawn exactly as a
    /// club with no stored colour has always drawn it.
    static func progressFillHex(_ primaryColor: String?, colorScheme: ColorScheme = .light) -> String {
        TeamTextContrast.textHexOnSurface(primaryColor, fallback: fallbackHex, colorScheme: colorScheme)
    }

    /// #7036, sixth arm — the journey card's 3pt leading stripe, which is the
    /// one site here that really is decoration.
    ///
    /// **`nil` means no stripe, and that is deliberately NOT the fallback grey.**
    /// A club with no stored colour draws no stripe at all today
    /// (`if let c = journey.teamColor`), so absence is what this card already
    /// says about a colour it cannot use — handing an unreadable club the grey
    /// default would invent an accent the card has never drawn.
    ///
    /// **A reader sees no change, and that is the honest claim.** An invisible
    /// white stripe and no stripe are the same pixels. This exists so that every
    /// `Color(hex:` in this file resolves through a named floor, which is what
    /// lets the tests carry a blanket *no raw team colour here* assertion —
    /// the assertion that would have caught the capsule above three arms ago.
    static func edgeAccentHex(_ primaryColor: String?) -> String? {
        TeamTextContrast.usableForText(primaryColor)
    }
}

/// Merged view of the same outcome across sources.
private struct MergedTeamFuture: Identifiable {
    var primary: TeamFutureItem
    var sources: [(source: String, probability: Double?, change: Double?, marketId: Int)]
    var avgProbability: Double?
    var bestChange: Double?
    var marketType: String?

    var id: String { "\(primary.matchedTeam?.id ?? 0)-\(marketType ?? "nil")-\(primary.marketId)" }
}

/// Progression stage definitions.
private let progressionStages: [String: (order: Int, label: String)] = [
    "make_playoffs": (1, "Playoffs"),
    "division_winner": (2, "Division"),
    "conference_winner": (3, "Conf Finals"),
    "championship": (4, "Champion"),
]

private let noisyTeamFuturePatterns = [
    #"where will"#,
    #"next team"#,
    #"which team"#,
    #"draft(ed)? by"#,
    #"pick(ed)? in the"#,
    #"trade(d)? to"#,
    #"sign with"#,
    #"contract"#,
    #"jersey number"#,
    #"exact(ly)? \d+"#,
    #"how many"#,
]

/// Detect market type from name (mirrors web detectMarketTypeFromName).
private func detectMarketTypeFromName(_ name: String) -> String? {
    let n = name.lowercased()
    if n.range(of: #"make.*playoffs|playoffs.*qualification|will make.*playoffs"#, options: .regularExpression) != nil {
        return "make_playoffs"
    }
    if n.range(of: #"division\s*(winner|champion|title)|\b(afc|nfc|al|nl)\s+(east|west|north|south|central)\b"#, options: .regularExpression) != nil {
        return "division_winner"
    }
    if n.range(of: #"conference\s*(winner|champion|title|finals)|\b(afc|nfc)\s+(champion|winner)\b"#, options: .regularExpression) != nil,
       n.range(of: #"seed|#\d|mvp"#, options: .regularExpression) == nil {
        return "conference_winner"
    }
    if n.range(of: #"champion(ship)?\s*(winner|20\d{2})|win.*championship|nba\s+champion|nfl\s+champion|mlb\s+champion|nhl\s+champion|world\s+series|super\s+bowl|stanley\s+cup"#, options: .regularExpression) != nil {
        return "championship"
    }
    return nil
}

private func isNoisyTeamFuture(_ item: TeamFutureItem) -> Bool {
    let name = item.marketName.lowercased()
    let category = item.category?.lowercased() ?? ""

    if category == "game_prop" || category == "player_prop" || category == "other" {
        return detectMarketTypeFromName(item.marketName) == nil && !isAwardOrPlayerMarket(name)
    }

    return noisyTeamFuturePatterns.contains { pattern in
        name.range(of: pattern, options: .regularExpression) != nil
    }
}

private func isAwardOrPlayerMarket(_ lowercasedName: String) -> Bool {
    lowercasedName.contains("mvp") || lowercasedName.contains("award")
        || lowercasedName.contains("rookie") || lowercasedName.contains("defensive")
        || lowercasedName.contains("coach") || lowercasedName.contains("cy young")
        || lowercasedName.contains("heisman") || lowercasedName.contains("improved")
        || lowercasedName.contains("sixth man") || lowercasedName.contains("clutch")
}

/// Extract market type from canonical key (format: sport:league:type:season).
private func extractMarketType(_ key: String?) -> String? {
    guard let key else { return nil }
    let parts = key.split(separator: ":")
    return parts.count >= 3 ? String(parts[2]) : nil
}

/// Merge TeamFutureItems sharing the same market type + team.
private func mergeTeamFutures(_ items: [TeamFutureItem]) -> [MergedTeamFuture] {
    var byKey: [String: MergedTeamFuture] = [:]
    var keyOrder: [String] = []

    for item in items {
        // Name-based detection is the primary and only signal for progression
        // stage classification.  Canonical keys can be wrong — e.g., "Where
        // will Joey Bosa play in 2026-27?" may carry a championship canonical
        // key, which would misclassify a player-destination market.
        //
        // Canonical key is still used for non-progression grouping.
        let nameDetected = detectMarketTypeFromName(item.marketName)
        let keyDetected = extractMarketType(item.canonicalMarketKey)
        let detectedType = nameDetected ?? keyDetected

        // Only classify as progression if the NAME matches.
        let isProgression = nameDetected != nil && progressionStages[nameDetected!] != nil

        let groupKey: String
        if isProgression {
            groupKey = "progression:\(detectedType!):team_\(item.matchedTeam?.id ?? 0)"
        } else if let ck = item.canonicalMarketKey {
            groupKey = "\(ck)::\(item.outcomeName.lowercased().trimmingCharacters(in: .whitespaces))"
        } else {
            groupKey = "market_\(item.marketId)::\(item.outcomeName.lowercased().trimmingCharacters(in: .whitespaces))"
        }

        if byKey[groupKey] == nil {
            byKey[groupKey] = MergedTeamFuture(
                primary: item,
                sources: [],
                avgProbability: nil,
                bestChange: nil,
                // Guard: if canonical key gave a progression type but name
                // detection didn't confirm it, null it out so
                // detectPlayoffJourneys won't pick it up (e.g. "Where will
                // Joey Bosa play?" with championship canonical key).
                marketType: (!isProgression && detectedType != nil && progressionStages[detectedType!] != nil) ? nil : detectedType
            )
            keyOrder.append(groupKey)
        }

        let srcName = item.source ?? "unknown"
        if let existingIdx = byKey[groupKey]!.sources.firstIndex(where: { $0.source == srcName }) {
            // Same source already present — keep higher probability
            if let newP = item.probability,
               byKey[groupKey]!.sources[existingIdx].probability == nil
                || newP > (byKey[groupKey]!.sources[existingIdx].probability ?? 0) {
                byKey[groupKey]!.sources[existingIdx] = (
                    source: srcName,
                    probability: newP,
                    change: item.probabilityChange24h,
                    marketId: item.marketId
                )
            }
        } else {
            byKey[groupKey]!.sources.append((
                source: srcName,
                probability: item.probability,
                change: item.probabilityChange24h,
                marketId: item.marketId
            ))
        }

        // Use highest-ranked item as primary
        if let rank = item.rank,
           byKey[groupKey]!.primary.rank == nil || rank < (byKey[groupKey]!.primary.rank ?? Int.max) {
            byKey[groupKey]!.primary = item
        }
    }

    // Compute averages
    for key in keyOrder {
        guard var entry = byKey[key] else { continue }
        let probs = entry.sources.compactMap(\.probability).filter { $0 > 0 }
        entry.avgProbability = probs.isEmpty ? nil : probs.reduce(0, +) / Double(probs.count)

        var best: Double? = nil
        for s in entry.sources {
            if let c = s.change, (best == nil || abs(c) > abs(best!)) {
                best = c
            }
        }
        entry.bestChange = best
        byKey[key] = entry
    }

    return keyOrder.compactMap { byKey[$0] }
}

/// A team's playoff journey — multiple stages.
private struct PlayoffJourney: Identifiable {
    let teamId: Int
    let teamName: String
    let teamLogo: String?
    let teamColor: String?
    var stages: [(merged: MergedTeamFuture, order: Int, label: String)]
    var id: Int { teamId }
}

/// Detect playoff journeys from merged items.
private func detectPlayoffJourneys(_ merged: [MergedTeamFuture]) -> (journeys: [PlayoffJourney], remaining: [MergedTeamFuture]) {
    var teamStages: [Int: (team: TeamFutureTeam, stages: [(merged: MergedTeamFuture, order: Int, label: String)])] = [:]
    var remaining: [MergedTeamFuture] = []

    for m in merged {
        guard let mType = m.marketType, let stage = progressionStages[mType] else {
            remaining.append(m)
            continue
        }

        guard let matchedTeam = m.primary.matchedTeam else { continue }
        let teamId = matchedTeam.id
        if teamStages[teamId] == nil {
            teamStages[teamId] = (team: matchedTeam, stages: [])
        }
        teamStages[teamId]!.stages.append((merged: m, order: stage.order, label: stage.label))
    }

    var journeys: [PlayoffJourney] = []
    for (teamId, data) in teamStages {
        var sorted = data.stages
        sorted.sort { $0.order < $1.order }

        // NOTE: No monotonicity enforcement.  Division Winner is NOT a
        // prerequisite for Conference or Championship (wild card teams exist).
        // Showing actual market probabilities is more accurate than
        // artificially bumping earlier stages to match later ones.

        journeys.append(PlayoffJourney(
            teamId: teamId,
            teamName: data.team.name,
            teamLogo: data.team.logoSmall,
            teamColor: data.team.primaryColor,
            stages: sorted
        ))
    }

    // Sort by highest stage probability (championship preferred, fallback to any)
    journeys.sort { a, b in
        func bestProb(_ j: PlayoffJourney) -> Double {
            if let champ = j.stages.first(where: { $0.order == 4 })?.merged.avgProbability {
                return champ
            }
            return j.stages.last?.merged.avgProbability ?? 0
        }
        return bestProb(a) > bestProb(b)
    }

    return (journeys, remaining)
}

// MARK: - PlayoffJourneyCard (native SwiftUI)

private struct PlayoffJourneyCard: View {
    private let journey: PlayoffJourney
    private let onStageTap: (Int) -> Void
    @Environment(\.dynamicTypeSize) private var dynamicTypeSize
    @Environment(\.colorScheme) private var colorScheme
    @Environment(\.accessibilityReduceMotion) private var accessibilityReduceMotion

    init(journey: PlayoffJourney, onStageTap: @escaping (Int) -> Void) {
        self.journey = journey
        self.onStageTap = onStageTap
    }

    @ScaledMetric(relativeTo: .caption2) private var labelSize12312: CGFloat = 10
    private var isAX: Bool { dynamicTypeSize >= .xLarge }

    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            // Header: logo + name + PLAYOFFS label
            if isAX {
                HStack(alignment: .top, spacing: 8) {
                    TeamLogoView(
                        url: journey.teamLogo,
                        teamName: journey.teamName,
                        color: Color(hex: MyStuffTeamTextColour.logoTintHex(journey.teamColor, colorScheme: colorScheme)),
                        size: 28
                    )
                    VStack(alignment: .leading, spacing: 2) {
                        Text(journey.teamName)
                            .font(.subheadline)
                            .fontWeight(.medium)
                            .fixedSize(horizontal: false, vertical: true)
                        Text("PLAYOFFS")
                            .font(.system(size: labelSize12312, weight: .medium))
                            .foregroundStyle(.secondary)
                    }
                    .frame(maxWidth: .infinity, alignment: .leading)
                }
            } else {
                HStack(spacing: 8) {
                    TeamLogoView(
                        url: journey.teamLogo,
                        teamName: journey.teamName,
                        color: Color(hex: MyStuffTeamTextColour.logoTintHex(journey.teamColor, colorScheme: colorScheme)),
                        size: 28
                    )
                    Text(journey.teamName)
                        .font(.subheadline)
                        .fontWeight(.medium)
                        .lineLimit(1)
                    Spacer()
                    Text("PLAYOFFS")
                        .font(.system(size: labelSize12312, weight: .medium))
                        .foregroundStyle(.secondary)
                }
            }

            // Stage rows
            ForEach(journey.stages, id: \.order) { stage in
                let prob = stage.merged.avgProbability ?? 0
                let achieved = prob >= 0.99

                Button {
                    onStageTap(stage.merged.primary.marketId)
                } label: {
                    if isAX {
                        VStack(alignment: .leading, spacing: 4) {
                            HStack(alignment: .firstTextBaseline, spacing: 6) {
                                Circle()
                                    .fill(achieved ? Color.green : Color.secondary.opacity(0.3))
                                    .frame(width: 7, height: 7)
                                Text(stage.label)
                                    .font(.caption)
                                    .foregroundStyle(.secondary)
                                    .fixedSize(horizontal: false, vertical: true)
                                    .frame(maxWidth: .infinity, alignment: .leading)
                                Text(achieved ? "done" : formatProbability(prob))
                                    .font(.system(.caption, design: .monospaced))
                                    .fontWeight(.medium)
                                    .foregroundStyle(probTextColor(prob, achieved: achieved))
                            }
                            GeometryReader { geo in
                                ZStack(alignment: .leading) {
                                    Capsule()
                                        .fill(Color.secondary.opacity(0.15))
                                    Capsule()
                                        .fill(achieved
                                              ? Color.green
                                              : Color(hex: MyStuffTeamTextColour.progressFillHex(journey.teamColor, colorScheme: colorScheme)).opacity(0.65))
                                        .frame(width: geo.size.width * min(prob, 1.0))
                                }
                            }
                            .frame(height: 5)
                            if stage.merged.sources.count > 1 {
                                HStack(spacing: 3) {
                                    ForEach(stage.merged.sources, id: \.source) { s in
                                        Circle()
                                            .fill(sourceColors[s.source] ?? .gray)
                                            .frame(width: 4, height: 4)
                                    }
                                }
                            }
                        }
                        .padding(.vertical, 2)
                    } else {
                        HStack(spacing: 6) {
                            // Status dot
                            Circle()
                                .fill(achieved ? Color.green : Color.secondary.opacity(0.3))
                                .frame(width: 7, height: 7)

                            // Stage label
                            Text(stage.label)
                                .font(.caption)
                                .foregroundStyle(.secondary)
                                .frame(maxWidth: .infinity, alignment: .leading)

                            // Probability bar
                            GeometryReader { geo in
                                ZStack(alignment: .leading) {
                                    Capsule()
                                        .fill(Color.secondary.opacity(0.15))
                                    Capsule()
                                        .fill(achieved
                                              ? Color.green
                                              : Color(hex: MyStuffTeamTextColour.progressFillHex(journey.teamColor, colorScheme: colorScheme)).opacity(0.5))
                                        .frame(width: geo.size.width * min(prob, 1.0))
                                }
                            }
                            .frame(width: 40, height: 4)

                            // Probability value
                            Text(achieved ? "done" : formatProbability(prob))
                                .font(.system(.caption, design: .monospaced))
                                .fontWeight(.medium)
                                .foregroundStyle(probTextColor(prob, achieved: achieved))
                                .frame(minWidth: 34, alignment: .trailing)

                            // Source dots
                            if stage.merged.sources.count > 1 {
                                HStack(spacing: 2) {
                                    ForEach(stage.merged.sources, id: \.source) { s in
                                        Circle()
                                            .fill(sourceColors[s.source] ?? .gray)
                                            .frame(width: 4, height: 4)
                                    }
                                }
                            }
                        }
                    }
                }
                .buttonStyle(.plain)
            }
        }
        .padding(12)
        .background(Color.cardBackgroundDark)
        .clipShape(RoundedRectangle(cornerRadius: 10))
        .overlay(alignment: .leading) {
            if let c = MyStuffTeamTextColour.edgeAccentHex(journey.teamColor) {
                UnevenRoundedRectangle(topLeadingRadius: 10, bottomLeadingRadius: 10, bottomTrailingRadius: 0, topTrailingRadius: 0)
                    .fill(Color(hex: c))
                    .frame(width: 3)
            }
        }
    }

    private func probTextColor(_ p: Double, achieved: Bool) -> Color {
        if achieved { return .green }
        if p >= 0.7 { return .green }
        if p >= 0.4 { return .primary }
        if p >= 0.15 { return .orange }
        return .red
    }
}

// MARK: - Your Teams' Odds Section (with merging + progression)

private struct TeamFuturesSection: View {
    private let futures: TeamFuturesResponse
    @Binding private var path: NavigationPath
    private let twoColumns: Bool
    @State private var expanded = false
    @Environment(\.dynamicTypeSize) private var dynamicTypeSize
    @Environment(\.colorScheme) private var colorScheme
    @Environment(\.accessibilityReduceMotion) private var accessibilityReduceMotion
    @ScaledMetric(relativeTo: .caption2) private var groupLabelSize12312: CGFloat = 10

    private static let initialShow = 8

    init(futures: TeamFuturesResponse, path: Binding<NavigationPath>, twoColumns: Bool = false) {
        self.futures = futures
        self._path = path
        self.twoColumns = twoColumns
    }

    private var processed: (journeys: [PlayoffJourney], awards: [MergedTeamFuture], other: [MergedTeamFuture]) {
        let merged = mergeTeamFutures(futures.items)
        let (journeys, remaining) = detectPlayoffJourneys(merged)

        var awards: [MergedTeamFuture] = []
        var other: [MergedTeamFuture] = []

        for m in remaining {
            guard !isNoisyTeamFuture(m.primary) else { continue }

            let name = m.primary.marketName.lowercased()
            if isAwardOrPlayerMarket(name) {
                awards.append(m)
            } else {
                other.append(m)
            }
        }

        awards.sort { ($0.avgProbability ?? 0) > ($1.avgProbability ?? 0) }
        other.sort { ($0.avgProbability ?? 0) > ($1.avgProbability ?? 0) }

        return (journeys, awards, other)
    }

    var body: some View {
        let data = processed
        let allFlat = data.awards + data.other
        let displayedFlat = expanded
            ? allFlat
            : Array(allFlat.prefix(max(0, Self.initialShow - data.journeys.count)))
        let uniqueCount = data.journeys.count + allFlat.count

        Section {
            // Progression ladder cards
            if !data.journeys.isEmpty {
                if twoColumns && data.journeys.count >= 2 {
                    TwoColumnMasonryLayout108 {
                        ForEach(Array(data.journeys.enumerated()), id: \.element.id) { index, journey in
                            PlayoffJourneyCard(journey: journey) { marketId in
                                path.append(Route.futuresDetail(id: marketId))
                            }
                            .accessibilitySortPriority(RegularWidthTwoColumnGrid108.sortPriority(index: index))
                        }
                    }
                    .listRowInsets(EdgeInsets(top: 4, leading: 16, bottom: 4, trailing: 16))
                    .listRowBackground(Color.clear)
                    .listRowSeparator(.hidden)
                } else {
                    ForEach(data.journeys) { journey in
                        PlayoffJourneyCard(journey: journey) { marketId in
                            path.append(Route.futuresDetail(id: marketId))
                        }
                        .listRowInsets(EdgeInsets(top: 4, leading: 16, bottom: 4, trailing: 16))
                    }
                }
            }

            // Flat items (awards + other)
            let dispAwards = displayedFlat.filter { m in data.awards.contains(where: { $0.id == m.id }) }
            let dispOther = displayedFlat.filter { m in data.other.contains(where: { $0.id == m.id }) }

            if !dispAwards.isEmpty {
                mergedGroup(label: "Awards & Players", items: dispAwards)
            }
            if !dispOther.isEmpty {
                mergedGroup(label: "Team Markets", items: dispOther, borderTop: !dispAwards.isEmpty)
            }

            if allFlat.count + data.journeys.count > Self.initialShow {
                Button {
                    ReduceMotionSupport.withMotion(reduceMotion: accessibilityReduceMotion) { expanded.toggle() }
                } label: {
                    Text(expanded ? "Show less" : "See all \(uniqueCount) markets →")
                        .font(.caption)
                        .fontWeight(.medium)
                        .foregroundStyle(.blue)
                        .frame(maxWidth: .infinity)
                        .padding(.vertical, 4)
                }
            }
        } header: {
            HStack(spacing: 6) {
                Label {
                    Text("Your Teams' Probabilities")
                } icon: {
                    Image(systemName: "target")
                }
                .foregroundStyle(.green)
                .font(.subheadline)
                .fontWeight(.semibold)
                .textCase(nil)
                Text("\(processed.journeys.count + processed.awards.count + processed.other.count)")
                    .font(.caption2)
                    .fontWeight(.medium)
                    .foregroundStyle(.secondary)
                    .padding(.horizontal, 5)
                    .padding(.vertical, 1)
                    .background(Color.secondary.opacity(0.12))
                    .clipShape(Capsule())
            }
        }
    }

    @ViewBuilder
    private func mergedGroup(label: String, items: [MergedTeamFuture], borderTop: Bool = false) -> some View {
        VStack(alignment: .leading, spacing: 0) {
            Text(label.uppercased())
                .font(.system(size: groupLabelSize12312, weight: .medium))
                .tracking(dynamicTypeSize >= .xLarge ? 0.5 : 1.5)
                .foregroundStyle(.secondary)
                .fixedSize(horizontal: false, vertical: true)
                .padding(.horizontal, 4)
                .padding(.top, 8)
                .padding(.bottom, 4)

            ForEach(items) { item in
                Button {
                    path.append(Route.futuresDetail(id: item.primary.marketId))
                } label: {
                    mergedFutureRow(item)
                }
                .buttonStyle(.plain)
            }
        }
    }

    private func mergedFutureRow(_ merged: MergedTeamFuture) -> some View {
        let isMultiSource = merged.sources.count > 1
        let displayProb = isMultiSource ? merged.avgProbability : merged.primary.probability
        let item = merged.primary
        let isAX = dynamicTypeSize >= .xLarge
        let probHex = MyStuffTeamTextColour.probabilityHex(item.matchedTeam?.primaryColor, colorScheme: colorScheme)
        let logoHex = MyStuffTeamTextColour.logoTintHex(item.matchedTeam?.primaryColor, colorScheme: colorScheme)

        return Group {
            if isAX {
                VStack(alignment: .leading, spacing: 6) {
                    HStack(alignment: .top, spacing: 10) {
                        TeamLogoView(
                            url: item.matchedTeam?.logoSmall,
                            teamName: item.matchedTeam?.name ?? "",
                            color: Color(hex: logoHex),
                            size: 28
                        )
                        VStack(alignment: .leading, spacing: 2) {
                            Text(item.outcomeName)
                                .font(.subheadline)
                                .fontWeight(.medium)
                                .fixedSize(horizontal: false, vertical: true)
                            Text(cleanMarketName(item.marketName))
                                .font(.caption2)
                                .foregroundStyle(.secondary)
                                .fixedSize(horizontal: false, vertical: true)
                            if isMultiSource {
                                HStack(spacing: 3) {
                                    ForEach(merged.sources, id: \.source) { s in
                                        Circle()
                                            .fill(sourceColors[s.source] ?? .gray)
                                            .frame(width: 4, height: 4)
                                    }
                                }
                            }
                        }
                        .frame(maxWidth: .infinity, alignment: .leading)
                    }

                    HStack(spacing: 8) {
                        if let change = merged.bestChange, abs(change) >= 0.001 {
                            let isUp = change > 0
                            Text("\(isUp ? "↑" : "↓")\(String(format: "%.1f", abs(change * 100)))%")
                                .font(.caption2)
                                .fontWeight(.medium)
                                .foregroundStyle(isUp ? .green : .red)
                        }
                        Spacer(minLength: 0)
                        if isMultiSource {
                            Text(displayProb.map { formatProbability($0) } ?? "—")
                                .font(.subheadline)
                                .fontWeight(.semibold)
                                .monospacedDigit()
                                .foregroundStyle(Color(hex: probHex))
                        } else if let prob = displayProb {
                            HStack(spacing: 4) {
                                Text(formatProbability(prob))
                                    .font(.subheadline)
                                    .fontWeight(.semibold)
                                    .monospacedDigit()
                                    .foregroundStyle(Color(hex: probHex))
                                if let mark = SourceMarkButton(item.sourceMark, number: prob, subject: item.outcomeName, subtitle: cleanMarketName(item.marketName), numberSize: 15, compactRow: true) {
                                    mark.buttonStyle(.borderless)
                                }
                            }
                        }
                    }
                }
                .padding(.vertical, 6)
                .padding(.horizontal, 4)
            } else {
                HStack(spacing: 10) {
                    // Team logo
                    TeamLogoView(
                        url: item.matchedTeam?.logoSmall,
                        teamName: item.matchedTeam?.name ?? "",
                        color: Color(hex: logoHex),
                        size: 28
                    )

                    // Name + market + source dots
                    VStack(alignment: .leading, spacing: 2) {
                        Text(item.outcomeName)
                            .font(.subheadline)
                            .fontWeight(.medium)
                            .lineLimit(1)
                        Text(cleanMarketName(item.marketName))
                            .font(.caption2)
                            .foregroundStyle(.secondary)
                            .lineLimit(1)
                            .truncationMode(.tail)
                        if isMultiSource {
                            HStack(spacing: 3) {
                                ForEach(merged.sources, id: \.source) { s in
                                    Circle()
                                        .fill(sourceColors[s.source] ?? .gray)
                                        .frame(width: 4, height: 4)
                                }
                            }
                        }
                    }
                    .frame(maxWidth: .infinity, alignment: .leading)

                    // 24h change
                    if let change = merged.bestChange, abs(change) >= 0.001 {
                        let isUp = change > 0
                        Text("\(isUp ? "↑" : "↓")\(String(format: "%.1f", abs(change * 100)))%")
                            .font(.caption2)
                            .fontWeight(.medium)
                            .foregroundStyle(isUp ? .green : .red)
                            .lineLimit(1)
                    }

                    // Probability
                    if isMultiSource {
                        Text(displayProb.map { formatProbability($0) } ?? "—")
                            .font(.subheadline)
                            .fontWeight(.semibold)
                            .monospacedDigit()
                            .foregroundStyle(Color(hex: probHex))
                            .lineLimit(1)
                            .frame(minWidth: 44, alignment: .trailing)
                    } else if let prob = displayProb {
                        HStack(spacing: 4) {
                            Text(formatProbability(prob))
                                .font(.subheadline)
                                .fontWeight(.semibold)
                                .monospacedDigit()
                                .foregroundStyle(Color(hex: probHex))
                                .lineLimit(1)
                            if let mark = SourceMarkButton(item.sourceMark, number: prob, subject: item.outcomeName, subtitle: cleanMarketName(item.marketName), numberSize: 15, compactRow: true) {
                                mark.buttonStyle(.borderless)
                            }
                        }
                        .frame(minWidth: 44, alignment: .trailing)
                    }
                }
                .padding(.vertical, 6)
                .padding(.horizontal, 4)
            }
        }
    }

    private func cleanMarketName(_ name: String) -> String {
        var result = name
        if let range = result.range(of: #"\s*Winner\s*$"#, options: .regularExpression) {
            result.removeSubrange(range)
        }
        if let range = result.range(of: #"\s*20\d{2}(-\d{2})?\s*$"#, options: .regularExpression) {
            result.removeSubrange(range)
        }
        return result.trimmingCharacters(in: .whitespaces)
    }
}

// MARK: - My Team Futures Card

/// Futures card for My Stuff that highlights the user's team outcomes instead
/// of showing the global top 3 leaders. Shows the user's team probability,
/// rank, and movement in the context of the broader market.
struct MyTeamFuturesCard: View {
    private let futures: FeedFuturesData
    private let matchedOutcomes: [MatchedOutcome]
    @Environment(\.dynamicTypeSize) private var dynamicTypeSize
    @ScaledMetric(relativeTo: .caption2) private var movementArrowSize12312: CGFloat = 8

    init(futures: FeedFuturesData, matchedOutcomes: [MatchedOutcome]) {
        self.futures = futures
        self.matchedOutcomes = matchedOutcomes
    }

    var body: some View {
        let isAX = dynamicTypeSize >= .xLarge
        let hasAnySourceMark = futures.hasDrawableSourceMark || matchedOutcomes.contains(where: { $0.sourceMark?.draws == true })
        return VStack(alignment: .leading, spacing: 8) {
            // Header
            HStack {
                // #5723: the shared rule, not `.capitalized` — same form as
                // `FuturesCardView`, which keeps "Futures" for a missing
                // category rather than the helper's generic "Market".
                Text(futures.llmSportCategory.map(sportCategoryDisplayName) ?? "Futures")
                    .font(.caption)
                    .foregroundStyle(.secondary)
                Spacer()
                PinButton(type: "future", id: futures.id, compact: true)
                if !hasAnySourceMark,
                   let source = SourceLabels.cardFaceLabel(
                    for: futures.source,
                    sources: futures.sources,
                    sourceCount: futures.sourceCount
                ) {
                    Text(source)
                        .font(.caption2)
                        .foregroundStyle(.tertiary)
                }
            }

            // Market name
            Text(futures.name)
                .font(.subheadline)
                .fontWeight(.medium)
                .lineLimit(isAX ? nil : 4)
                .fixedSize(horizontal: false, vertical: true)

            // User's matched team outcomes — shown prominently
            ForEach(matchedOutcomes) { outcome in
                let rowLayout = isAX
                    ? AnyLayout(VStackLayout(alignment: .leading, spacing: 4))
                    : AnyLayout(HStackLayout(spacing: 8))
                rowLayout {
                    HStack(alignment: .firstTextBaseline, spacing: 8) {
                        if let rank = outcome.rank {
                            Text("#\(rank)")
                                .font(isAX ? .caption.weight(.semibold) : .system(size: 11, weight: .semibold, design: .rounded))
                                .foregroundStyle(.blue)
                                .lineLimit(1)
                                .fixedSize(horizontal: true, vertical: false)
                        }
                        Text(outcome.name)
                            .font(.subheadline)
                            .fontWeight(.medium)
                            .lineLimit(isAX ? nil : 1)
                            .fixedSize(horizontal: false, vertical: true)
                    }
                    if !isAX {
                        Spacer()
                    }
                    HStack(alignment: .firstTextBaseline, spacing: 6) {
                        if let m = outcome.movement, abs(m) >= 0.005 {
                            HStack(spacing: 1) {
                                Image(systemName: m > 0 ? "arrow.up" : "arrow.down")
                                    .font(.system(size: movementArrowSize12312))
                                Text(formatProbability(abs(m)))
                                    .font(isAX ? .caption2 : .system(size: 9))
                            }
                            .foregroundStyle(m > 0 ? .green : .red)
                            .fixedSize(horizontal: true, vertical: false)
                        }
                        if let prob = outcome.probability {
                            let resolvedMark = outcome.sourceMark
                                ?? futures.resolvedSourceMark(
                                    for: futures.topOutcomes?.first(where: { $0.name == outcome.name })
                                )
                            HStack(alignment: .firstTextBaseline, spacing: 3) {
                                Text(formatProbability(prob))
                                    .font(.subheadline)
                                    .fontWeight(.bold)
                                    .monospacedDigit()
                                    .lineLimit(1)
                                    .fixedSize(horizontal: true, vertical: false)
                                if let mark = SourceMarkButton(
                                    resolvedMark,
                                    number: prob,
                                    subject: outcome.name,
                                    subtitle: futures.name,
                                    numberSize: 15,
                                    compactRow: true
                                ) {
                                    mark.buttonStyle(.borderless)
                                }
                            }
                        }
                    }
                }
                .frame(maxWidth: .infinity, alignment: .leading)
                .padding(.vertical, 4)
                .padding(.horizontal, 8)
                .background(Color.blue.opacity(0.06))
                .clipShape(RoundedRectangle(cornerRadius: 6))
            }

            // Show the market leader for context (if different from matched)
            if let leader = futures.topOutcomes?.first,
               !matchedOutcomes.contains(where: { $0.name == leader.name }) {
                let leaderMark = futures.resolvedSourceMark(for: leader)
                if isAX {
                    VStack(alignment: .leading, spacing: 2) {
                        Text("Leader: \(leader.name)")
                            .font(.caption)
                            .foregroundStyle(.secondary)
                            .lineLimit(nil)
                            .fixedSize(horizontal: false, vertical: true)
                        if let prob = leader.probability {
                            HStack(alignment: .firstTextBaseline, spacing: 2) {
                                Text(formatProbability(prob))
                                    .font(.caption)
                                    .fontWeight(.semibold)
                                    .monospacedDigit()
                                    .foregroundStyle(.secondary)
                                    .lineLimit(1)
                                    .fixedSize(horizontal: true, vertical: false)
                                if let mark = SourceMarkButton(
                                    leaderMark,
                                    number: prob,
                                    subject: leader.name,
                                    subtitle: futures.name,
                                    numberSize: 12,
                                    compactRow: true
                                ) {
                                    mark.buttonStyle(.borderless)
                                }
                            }
                        }
                    }
                } else {
                    HStack(spacing: 8) {
                        Text("Leader:")
                            .font(.caption2)
                            .foregroundStyle(.tertiary)
                        Text(leader.name)
                            .font(.caption)
                            .lineLimit(1)
                        Spacer()
                        if let prob = leader.probability {
                            HStack(alignment: .firstTextBaseline, spacing: 2) {
                                Text(formatProbability(prob))
                                    .font(.caption)
                                    .fontWeight(.semibold)
                                    .monospacedDigit()
                                    .foregroundStyle(.secondary)
                                if let mark = SourceMarkButton(
                                    leaderMark,
                                    number: prob,
                                    subject: leader.name,
                                    subtitle: futures.name,
                                    numberSize: 12,
                                    compactRow: true
                                ) {
                                    mark.buttonStyle(.borderless)
                                }
                            }
                        }
                    }
                }
            }

            // Remaining count
            if let total = futures.outcomeCount, total > matchedOutcomes.count + 1 {
                Text("+\(total - matchedOutcomes.count) other outcomes")
                    .font(.caption2)
                    .foregroundStyle(.tertiary)
            }
        }
        .padding(.vertical, 6)
        .contentShape(Rectangle())
    }
}
