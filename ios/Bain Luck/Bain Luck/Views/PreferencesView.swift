import Combine
import SwiftUI
import UserNotifications

// MARK: - Affinity row layout metrics

/// The geometry of one Settings → Your Interests card, named in one place so the
/// guard test measures the layout the view actually draws (#6681, #14221).
///
/// The four choices are spelled out (Decision 530: A, #14221) and named for what they
/// do ("More", "Normal", "Less", "Hide": Decision 548: A, #14346), so each card uses two
/// rows: `[emoji | name]` on top, and `[four spelled-out capsules]` underneath
/// (falling back to 2×2 via `ViewThatFits` when narrow or at AX sizes).
enum AffinityRowMetrics {
    /// `VStack(spacing: 6) { … }.padding(.horizontal)` around the cards.
    /// SwiftUI's default horizontal padding is 16pt on iPhone.
    static let gridHorizontalPadding: CGFloat = 16
    /// The card's own inset, inside the grid padding.
    static let cardHorizontalPadding: CGFloat = 14
    /// Legacy 1-row `HStack(spacing:)` kept so #6681 / #14221 control guards can
    /// prove a single row cannot carry spelled-out choices alongside long names.
    static let rowSpacing: CGFloat = 10
    static let emojiWidth: CGFloat = 28
    static let emojiNameSpacing: CGFloat = 8
    /// Gaps between the four capsules — three of them.
    static let capsuleSpacing: CGFloat = 5
    /// Applied to each side of every capsule label.
    static let capsuleHorizontalPadding: CGFloat = 10
    static let capsuleFontSize: CGFloat = 11

    /// Horizontal width inside a card at screen `width` points across.
    static func cardContentWidth(screenWidth: CGFloat) -> CGFloat {
        screenWidth
            - 2 * gridHorizontalPadding
            - 2 * cardHorizontalPadding
    }

    /// Width available to the sport/category name on its dedicated top row.
    static func nameRowBudget(screenWidth: CGFloat) -> CGFloat {
        cardContentWidth(screenWidth: screenWidth)
            - emojiWidth
            - emojiNameSpacing
    }

    /// Width left for the name in the legacy 1-row layout (used by control guards).
    static func nameBudget(screenWidth: CGFloat, capsuleBlockWidth: CGFloat) -> CGFloat {
        cardContentWidth(screenWidth: screenWidth)
            - emojiWidth
            - emojiNameSpacing
            - 2 * rowSpacing
            - capsuleBlockWidth
    }
}

// MARK: - Affinity button colors

private let affinityColor: [AffinityLevel: Color] = [
    .more: Color(red: 0.16, green: 0.65, blue: 0.32),       // green
    .normal: Color(red: 0.20, green: 0.45, blue: 0.90),     // blue
    .less: Color(red: 0.92, green: 0.55, blue: 0.15),       // orange
    .hide: Color(red: 0.55, green: 0.55, blue: 0.58),       // gray
]

// MARK: - Relation type display

private let relationEmoji: [String: String] = [
    "teams": "\u{2764}\u{FE0F}",       // heart
    "follow": "\u{2764}\u{FE0F}",      // heart
    "local": "\u{1F3E0}",              // house
    "alma_mater": "\u{1F393}",         // grad cap
    "rival": "\u{1F525}",              // fire
]

private let relationLabel: [String: String] = [
    "teams": "Teams",
    "follow": "Following",
    "local": "Local",
    "alma_mater": "Alma Maters",
    "rival": "Rivals",
]

enum PreferencesOnboardingDestination14217: String, Identifiable {
    case checklist
    case follow

    var id: String { rawValue }
}

struct PreferencesView: View {
    @EnvironmentObject private var authManager: AuthManager
    @StateObject private var viewModel: PreferencesViewModel
    @ObservedObject private var dailyLabelingStore14562 = DailyLabelingStore14562.shared
    @Environment(\.dismiss) private var dismiss
    @Environment(\.followManager295A) private var followManager
    @Environment(\.horizontalSizeClass) private var sizeClass
    @Environment(\.dynamicTypeSize) private var dynamicTypeSize
    @Environment(\.scenePhase) private var scenePhase
    @Environment(\.accessibilityReduceMotion) private var accessibilityReduceMotion
    @ScaledMetric(relativeTo: .subheadline) private var interestNameSizeAX: CGFloat = 15
    @ScaledMetric(relativeTo: .caption2) private var capsuleFontSizeAX: CGFloat = 11

    private let notificationStatusReader: @Sendable () async -> UNAuthorizationStatus

    init() {
        _viewModel = StateObject(wrappedValue: PreferencesViewModel())
        self.notificationStatusReader = { await NotificationManager.shared.notificationAuthorizationStatus() }
    }

    #if DEBUG
    /// The page around a model a test has already driven (#15268).
    init(viewModelForTest: PreferencesViewModel) {
        _viewModel = StateObject(wrappedValue: viewModelForTest)
        self.notificationStatusReader = { await NotificationManager.shared.notificationAuthorizationStatus() }
    }

    init(
        loadedPrefsForTest: PreferencesResponse,
        scrollToActionsForTest: Bool = false,
        deletionCoordinatorForTest: AccountDeletionCoordinator15370? = nil,
        showEveryInterestForTest: Bool = false,
        developerToolsExpandedForTest: Bool = false
    ) {
        _viewModel = StateObject(wrappedValue: PreferencesViewModel(loadedPrefs: loadedPrefsForTest))
        _scrollToActionsForTest = State(initialValue: scrollToActionsForTest)
        _showsEveryInterest14346 = State(initialValue: showEveryInterestForTest)
        _ = developerToolsExpandedForTest
        _deletionCoordinator = StateObject(wrappedValue: deletionCoordinatorForTest ?? AccountDeletionCoordinator15370())
        self.notificationStatusReader = { await NotificationManager.shared.notificationAuthorizationStatus() }
    }

    init(gameAlertsEnabledForTest: Bool, notificationAuthStatusForTest: UNAuthorizationStatus) {
        _viewModel = StateObject(wrappedValue: PreferencesViewModel())
        _gameAlertsEnabled = State(initialValue: gameAlertsEnabledForTest)
        _notificationAuthStatus = State(initialValue: notificationAuthStatusForTest)
        _pinGameAlertsStateForTest = State(initialValue: true)
        self.notificationStatusReader = { await NotificationManager.shared.notificationAuthorizationStatus() }
    }

    init(notificationStatusReaderForTest: @escaping @Sendable () async -> UNAuthorizationStatus) {
        _viewModel = StateObject(wrappedValue: PreferencesViewModel())
        self.notificationStatusReader = notificationStatusReaderForTest
    }

    #if os(iOS)
    init(appIconSwitcherForTest: AppIconSwitcher423A) {
        _viewModel = StateObject(wrappedValue: PreferencesViewModel())
        _appIconSwitcher = State(initialValue: appIconSwitcherForTest)
        _selectedAppIconOption = State(initialValue: AppIconListOption640A.from(alternateIconName: appIconSwitcherForTest.currentIconName()))
        self.notificationStatusReader = { await NotificationManager.shared.notificationAuthorizationStatus() }
    }
    #endif
    #endif
    @State private var activeOnboardingSheet: PreferencesOnboardingDestination14217? = nil
    /// "Fine-tune each sport" is open: every sport and topic with its four choices (#14346).
    @State private var showsEveryInterest14346 = false
    @State private var showSignInSheet = false
    @State private var showDeleteConfirmation = false
    @StateObject private var deletionCoordinator = AccountDeletionCoordinator15370()
    /// Mirrors `TelemetryConsent` so the toggle re-renders on change. The
    /// authority remains the source of truth — this is a view cache, seeded in
    /// `onAppear`, never the thing that decides.
    @State private var analyticsConsentGranted = TelemetryConsent.shared.isGranted
    @State private var telemetryPersistence = TelemetryConsent.shared.persistence
    @State private var gameAlertsEnabled = GameAlertsPreference13083.shared.isEnabled
    @State private var dailyReminderEnabled = DailyGameMorningReminder14725.shared.isEnabled
    @State private var labelerReminderEnabled = false
    @State private var labelerReminderTime: LabelerDailyReminder14562.ReminderTimeOfDay = .defaultTime
    @State private var labelerReminderPermissionNotGranted = false
    @State private var awaitingLabelerSettingsReturn = false
    @State private var notificationAuthStatus: UNAuthorizationStatus = NotificationManager.shared.cachedAuthorizationStatus
    @State private var wasBackgroundedForNotificationRefresh = false
    #if DEBUG
    @State private var pinGameAlertsStateForTest = false
    @State private var scrollToActionsForTest = false
    #endif
    #if os(iOS)
    @State private var appIconSwitcher = AppIconSwitcher423A.live
    @State private var selectedAppIconOption = AppIconListOption640A.from(alternateIconName: AppIconSwitcher423A.live.currentIconName())
    #endif

    var body: some View {
        Group {
            if authManager.isAuthenticated && viewModel.loading {
                ProgressView("Loading preferences...")
            } else if authManager.isAuthenticated, let error = viewModel.error, viewModel.prefs == nil {
                ContentUnavailableView(
                    "Couldn't Load Preferences",
                    systemImage: "wifi.exclamationmark",
                    description: Text(error)
                )
                .noteReviewPromptTrouble12304()
            } else {
                preferencesContent
            }
        }
        .navigationTitle("Preferences")
        #if os(iOS)
        .navigationBarTitleDisplayMode(preferencesTitleDisplayMode)
        #endif
        .task {
            #if DEBUG
            if !pinGameAlertsStateForTest {
                gameAlertsEnabled = GameAlertsPreference13083.shared.isEnabled
                dailyReminderEnabled = DailyGameMorningReminder14725.shared.isEnabled
                notificationAuthStatus = await notificationStatusReader()
            }
            #else
            gameAlertsEnabled = GameAlertsPreference13083.shared.isEnabled
            dailyReminderEnabled = DailyGameMorningReminder14725.shared.isEnabled
            notificationAuthStatus = await notificationStatusReader()
            #endif
            if authManager.isAuthenticated {
                await viewModel.load()
                if let favorites = viewModel.prefs?.favorites {
                    followManager.mergeServerFavorites(favorites)
                }
            }
            AnalyticsService.trackScreen(name: "preferences", type: "preferences")
            refreshLabelerReminderState()
            dailyReminderEnabled = DailyGameMorningReminder14725.shared.isEnabled
        }
        .onAppear {
            refreshLabelerReminderState()
            dailyReminderEnabled = DailyGameMorningReminder14725.shared.isEnabled
        }
        .onChange(of: authManager.user?.id) { _, _ in
            viewModel.forgetUnsavedInterests()
            refreshLabelerReminderState()
            dailyReminderEnabled = DailyGameMorningReminder14725.shared.isEnabled
        }
        .onChange(of: scenePhase) { _, phase in
            switch phase {
            case .background:
                wasBackgroundedForNotificationRefresh = true
            case .active:
                if labelerReminderPermissionNotGranted || awaitingLabelerSettingsReturn {
                    let userId = authManager.user?.id
                    let remaining = dailyLabelingStore14562.remainingDailyCount
                    let awaiting = awaitingLabelerSettingsReturn
                    let listed = authManager.isListedLabeler
                    Task {
                        let refreshed = await LabelerDailyReminder14562.shared.refreshAfterSettingsReturn(
                            userId: userId,
                            isListedLabeler: listed,
                            remainingCount: remaining,
                            awaitingSettingsReturn: awaiting
                        )
                        labelerReminderEnabled = refreshed.isEnabled
                        labelerReminderPermissionNotGranted = refreshed.permissionNotGranted
                        if refreshed.resolved {
                            awaitingLabelerSettingsReturn = false
                        }
                    }
                }
                guard wasBackgroundedForNotificationRefresh else { return }
                wasBackgroundedForNotificationRefresh = false
                #if DEBUG
                guard !pinGameAlertsStateForTest else { return }
                #endif
                Task {
                    notificationAuthStatus = await notificationStatusReader()
                    dailyReminderEnabled = DailyGameMorningReminder14725.shared.isEnabled
                }
            default:
                break
            }
        }
        .onReceive(NotificationCenter.default.publisher(for: .gameAlertsPreferenceDidChange13083)) { _ in
            #if DEBUG
            guard !pinGameAlertsStateForTest else { return }
            #endif
            gameAlertsEnabled = GameAlertsPreference13083.shared.isEnabled
        }
        #if os(iOS)
        .fullScreenCover(item: $activeOnboardingSheet) { destination in
            Group {
                switch destination {
                case .checklist:
                    OnboardingView(entryPoint: "preferences")
                case .follow:
                    FirstRunChecklistRootView364A(
                        initialStep: .follow,
                        standaloneStep: true,
                        entryPoint: "preferences",
                        onComplete: { activeOnboardingSheet = nil }
                    )
                }
            }
            .environmentObject(authManager)
            .environment(\.checklistComplete14351, { activeOnboardingSheet = nil })
        }
        #else
        .sheet(item: $activeOnboardingSheet) { destination in
            Group {
                switch destination {
                case .checklist:
                    OnboardingView(entryPoint: "preferences")
                case .follow:
                    FirstRunChecklistRootView364A(
                        initialStep: .follow,
                        standaloneStep: true,
                        entryPoint: "preferences",
                        onComplete: { activeOnboardingSheet = nil }
                    )
                }
            }
            .environmentObject(authManager)
            .environment(\.checklistComplete14351, { activeOnboardingSheet = nil })
            .frame(minWidth: 500, minHeight: 400)
        }
        #endif
        .onChange(of: activeOnboardingSheet) { _, newValue in
            if newValue == nil, authManager.isAuthenticated {
                Task {
                    await viewModel.load()
                    if let favorites = viewModel.prefs?.favorites {
                        followManager.mergeServerFavorites(favorites)
                    }
                }
                Task { await authManager.refreshProfile() }
            }
        }
        .sheet(isPresented: $showSignInSheet) {
            MyStuffView()
                .environmentObject(authManager)
        }
        // Both dialogs hang off the whole screen, not off the Delete Account
        // button: deleting flips `isAuthenticated`, which removes that button
        // from the hierarchy, and an alert attached to it would go with it.
        .confirmationDialog(
            AccountDeletionCopy15370.appleAuthDialogTitle,
            isPresented: $deletionCoordinator.showAppleDeletionOptions,
            titleVisibility: .visible
        ) {
            Button(AccountDeletionCopy15370.useAppleAndDeleteButton) {
                deletionCoordinator.startDeletion(useApple: true, using: authManager)
            }
            Button(AccountDeletionCopy15370.deleteWithoutAppleButton, role: .destructive) {
                deletionCoordinator.startDeletion(manualIfMissing: true, using: authManager)
            }
            Button("Cancel", role: .cancel) {}
        } message: {
            Text(AccountDeletionCopy15370.appleAuthDialogMessage)
        }
        .alert(
            deletionCoordinator.activeNotice?.title ?? "",
            isPresented: Binding(
                get: { deletionCoordinator.activeNotice != nil },
                set: { if !$0 { deletionCoordinator.activeNotice = nil } }
            ),
            presenting: deletionCoordinator.activeNotice
        ) { notice in
            switch notice {
            case .completed:
                Button("OK") { dismiss() }
            case .appleUnavailable:
                Button(AccountDeletionCopy15370.tryAgainButton) {
                    deletionCoordinator.retryLastAttempt(using: authManager)
                }
                Button("Cancel", role: .cancel) {}
            case .deletionPending, .wrongAppleAccount, .failed:
                Button("OK", role: .cancel) {}
            }
        } message: { notice in
            Text(notice.message)
        }
    }

    // MARK: - Main Content

    static let readableDetailMaxWidth: CGFloat = 720

    #if os(iOS)
    private var preferencesTitleDisplayMode: NavigationBarItem.TitleDisplayMode {
        if sizeClass == .regular || dynamicTypeSize.isAccessibilitySize { return .inline }
        return .large
    }
    #endif

    private var preferencesContent: some View {
        ScrollViewReader { proxy in
            ScrollView {
                VStack(spacing: 24) {
                    if authManager.isAuthenticated || viewModel.prefs != nil {
                        accountHero
                        teamsSection
                        interestsSection
                    } else {
                        signedOutInterestsSection
                    }
                    notificationsSection
                    #if os(iOS)
                    appIconSection
                    #endif
                    privacySection
                    if authManager.isAuthenticated || viewModel.prefs != nil {
                        actionsSection
                            .id("preferences-actions-section")
                        ownerGroupingMachinerySection
                    }
                }
                .padding(.vertical)
                .frame(maxWidth: Self.readableDetailMaxWidth)
                .frame(maxWidth: .infinity)
            }
            .background(Color.groupedBackground)
            .onAppear {
                #if DEBUG
                if scrollToActionsForTest {
                    DispatchQueue.main.asyncAfter(deadline: .now() + 0.05) {
                        proxy.scrollTo("preferences-actions-section", anchor: .bottom)
                    }
                }
                #endif
                // Re-read the authority: it can have changed since this view was
                // constructed (the first-run prompt, or a previous visit).
                analyticsConsentGranted = TelemetryConsent.shared.isGranted
                telemetryPersistence = TelemetryConsent.shared.persistence
                #if os(iOS)
                selectedAppIconOption = AppIconListOption640A.from(alternateIconName: appIconSwitcher.currentIconName())
                #endif
            }
            .onChange(of: scenePhase) { _, phase in
                #if os(iOS)
                if phase == .active {
                    selectedAppIconOption = AppIconListOption640A.from(alternateIconName: appIconSwitcher.currentIconName())
                }
                #endif
            }
        }
    }

    // MARK: - Account Hero

    private var accountHero: some View {
        VStack(spacing: 14) {
            // Avatar
            if let photoUrl = authManager.user?.photoUrl, let url = URL(string: photoUrl) {
                AsyncImage(url: url) { image in
                    image.resizable().scaledToFill()
                } placeholder: {
                    accountInitialCircle(size: 72)
                }
                .frame(width: 72, height: 72)
                .clipShape(Circle())
                .overlay(
                    Circle()
                        .stroke(Color.cardBackground, lineWidth: 3)
                )
                .shadow(color: .black.opacity(0.10), radius: 6, x: 0, y: 3)
            } else {
                accountInitialCircle(size: 72)
                    .overlay(
                        Circle()
                            .stroke(Color.cardBackground, lineWidth: 3)
                    )
                    .shadow(color: .black.opacity(0.10), radius: 6, x: 0, y: 3)
            }

            // Name & email
            VStack(spacing: 4) {
                if let name = authManager.user?.displayName {
                    Text(name)
                        .font(.title3)
                        .fontWeight(.bold)
                        .multilineTextAlignment(.center)
                        .fixedSize(horizontal: false, vertical: true)
                }
                if let email = authManager.user?.email {
                    Text(email)
                        .font(.footnote)
                        .foregroundStyle(DS.textSecondaryReadable)
                        .multilineTextAlignment(.center)
                        .fixedSize(horizontal: false, vertical: true)
                }
            }

            // Stats row — stays horizontal when room allows, stacks cleanly at narrow/AX sizes (#17021).
            ViewThatFits(in: .horizontal) {
                HStack(spacing: 20) {
                    accountStatBadges
                }
                VStack(spacing: 10) {
                    accountStatBadges
                }
            }
            .padding(.top, 2)
        }
        .padding(.vertical, 20)
        .padding(.horizontal, 16)
        .frame(maxWidth: .infinity)
        .background(
            ZStack {
                Color.cardBackground
                LinearGradient(
                    colors: [
                        Color.accentColor.opacity(0.08),
                        Color.accentColor.opacity(0.02),
                        Color.clear
                    ],
                    startPoint: .top,
                    endPoint: .bottom
                )
            }
        )
        .clipShape(RoundedRectangle(cornerRadius: 16, style: .continuous))
        .overlay(
            RoundedRectangle(cornerRadius: 16, style: .continuous)
                .stroke(Color.barTrack.opacity(0.45), lineWidth: 0.5)
        )
        .shadow(color: .black.opacity(0.04), radius: 6, x: 0, y: 3)
        .padding(.horizontal)
    }

    @ViewBuilder
    private var accountStatBadges: some View {
        statBadge(
            icon: "heart.fill",
            value: "\(viewModel.unifiedTeams.count)",
            label: "Teams"
        )
        .accessibilityElement(children: .combine)
        .accessibilityLabel("\(viewModel.unifiedTeams.count) Teams")
        .accessibilityIdentifier("preferences.teamsBadge")
        statBadge(
            icon: "sparkles",
            value: "\(viewModel.interests(at: .more).count)",
            label: "Interests"
        )
        if let location = viewModel.prefs?.homeLocation, !location.isEmpty {
            statBadge(
                icon: "location.fill",
                value: location,
                label: "Location"
            )
        }
    }

    private func statBadge(icon: String, value: String, label: String) -> some View {
        VStack(spacing: 3) {
            HStack(spacing: 4) {
                Image(systemName: icon)
                    .font(.caption2.weight(.bold))
                    .foregroundStyle(Color.accentColor)
                    .accessibilityHidden(true)
                Text(value)
                    .font(.subheadline.weight(.bold))
                    .monospacedDigit()
                    .foregroundStyle(.primary)
                    .fixedSize(horizontal: false, vertical: true)
            }
            Text(label)
                .font(.caption.weight(.medium))
                .foregroundStyle(DS.textSecondaryReadable)
                .fixedSize(horizontal: false, vertical: true)
        }
    }

    private func accountInitialCircle(size: CGFloat) -> some View {
        ZStack {
            Circle()
                .fill(
                    LinearGradient(
                        colors: [Color.accentColor.opacity(0.3), Color.accentColor.opacity(0.15)],
                        startPoint: .topLeading,
                        endPoint: .bottomTrailing
                    )
                )
            Text(String((authManager.user?.displayName ?? authManager.user?.email ?? "?").prefix(1)).uppercased())
                .font(.system(size: size * 0.4, weight: .bold))
                .foregroundStyle(Color.accentColor)
        }
        .frame(width: size, height: size)
    }

    // MARK: - Teams Section

    @ViewBuilder
    private var teamsSection: some View {
        VStack(alignment: .leading, spacing: 12) {
            sectionHeader(
                emoji: "\u{1F3C6}", // trophy
                title: "Your Teams",
                count: viewModel.uniqueTeamCount
            )

            if !viewModel.hasAnyTeams {
                emptyTeamsCard
            } else {
                VStack(spacing: 10) {
                    teamGroupCard(type: "teams", items: viewModel.unifiedTeams, showHeader: false)
                    teamGroupCard(type: "rival", items: viewModel.rivalTeams, showHeader: true)
                }
                .padding(.horizontal)

                editTeamsButton
            }
        }
    }

    private var emptyTeamsCard: some View {
        VStack(spacing: 12) {
            Image(systemName: "sportscourt")
                .font(.system(size: 32))
                .foregroundStyle(.tertiary)
            Text("No teams yet")
                .font(.subheadline)
                .foregroundStyle(.secondary)
            Button {
                activeOnboardingSheet = .follow
            } label: {
                Text("Follow your teams")
                    .font(.subheadline)
                    .fontWeight(.semibold)
                    .foregroundStyle(.white)
                    .multilineTextAlignment(.center)
                    .fixedSize(horizontal: false, vertical: true)
                    .padding(.horizontal, 20)
                    .padding(.vertical, dynamicTypeSize.isAccessibilitySize ? 12 : 10)
                    .background(
                        Color.accentColor,
                        in: RoundedRectangle(
                            cornerRadius: dynamicTypeSize.isAccessibilitySize ? 16 : 999,
                            style: .continuous
                        )
                    )
            }
        }
        .padding(.horizontal, 16)
        .frame(maxWidth: .infinity)
        .padding(.vertical, 24)
        .background(Color.cardBackground)
        .clipShape(RoundedRectangle(cornerRadius: 16))
        .overlay(RoundedRectangle(cornerRadius: 16).stroke(Color.barTrack.opacity(0.5), lineWidth: 0.5))
        .shadow(color: .black.opacity(0.04), radius: 6, x: 0, y: 3)
        .padding(.horizontal)
    }

    @ViewBuilder
    private func teamGroupCard(type: String, items: [FavoriteItem], showHeader: Bool = true) -> some View {
        if !items.isEmpty {
            VStack(alignment: .leading, spacing: 8) {
                if showHeader {
                    // Group header
                    HStack(spacing: 6) {
                        Text(relationEmoji[type] ?? "")
                            .font(.caption)
                        Text(relationLabel[type] ?? type.capitalized)
                            .font(.caption)
                            .fontWeight(.bold)
                            .foregroundStyle(.secondary)
                            .textCase(.uppercase)
                    }
                    .padding(.leading, 4)
                }

                ForEach(items) { item in
                    teamCard(item, clearsMergedLists: type == "teams")
                }
            }
        }
    }

    private func teamCard(_ item: FavoriteItem, clearsMergedLists: Bool) -> some View {
        let logo = TeamLogoView(
            url: item.logoUrl,
            teamName: item.teamName,
            color: .accentColor,
            size: 36
        )
        let labels = VStack(alignment: .leading, spacing: 2) {
            Text(item.teamName)
                .font(.subheadline)
                .fontWeight(.medium)
                .lineLimit(dynamicTypeSize.isAccessibilitySize ? nil : 1)
                .fixedSize(horizontal: false, vertical: true)

            if let sport = item.sportKey {
                Text(sportDisplayName(for: sport))
                    .font(.caption2)
                    .foregroundStyle(.secondary)
                    .lineLimit(dynamicTypeSize.isAccessibilitySize ? nil : 1)
                    .fixedSize(horizontal: false, vertical: true)
            }
        }
        let removeButton = Button(role: .destructive) {
            ReduceMotionSupport.withMotion(.easeInOut(duration: 0.25), reduceMotion: accessibilityReduceMotion) {
                if clearsMergedLists {
                    viewModel.removeFromUnifiedTeams(teamId: item.teamId)
                } else {
                    viewModel.removeFavorite(teamId: item.teamId, relationType: item.relationType)
                }
            }
        } label: {
            Image(systemName: "xmark.circle.fill")
                .foregroundStyle(.secondary.opacity(0.5))
                .font(.system(size: 18))
        }
        .buttonStyle(.plain)

        return Group {
            if dynamicTypeSize.isAccessibilitySize {
                // Give long team names full card width at AX sizes so words
                // wrap on spaces instead of hyphenating mid-word beside logo + ×.
                VStack(alignment: .leading, spacing: 8) {
                    HStack {
                        logo
                        Spacer(minLength: 8)
                        removeButton
                    }
                    labels
                }
            } else {
                HStack(spacing: 12) {
                    logo
                    labels
                    Spacer(minLength: 8)
                    removeButton
                }
            }
        }
        .padding(.horizontal, 14)
        .padding(.vertical, 10)
        .background(Color.cardBackground)
        .clipShape(RoundedRectangle(cornerRadius: 14))
        .overlay(RoundedRectangle(cornerRadius: 14).stroke(Color.barTrack.opacity(0.4), lineWidth: 0.5))
        .shadow(color: .black.opacity(0.03), radius: 4, x: 0, y: 2)
    }

    private var editTeamsButton: some View {
        Button {
            activeOnboardingSheet = .follow
        } label: {
            HStack(spacing: 8) {
                Image(systemName: "pencil.circle.fill")
                    .font(.system(size: 16))
                Text("Edit what you follow")
                    .font(.subheadline)
                    .fontWeight(.semibold)
                    .fixedSize(horizontal: false, vertical: true)
            }
            .foregroundStyle(Color.accentColor)
            .padding(.horizontal, 20)
            .padding(.vertical, 10)
            .background(Color.accentColor.opacity(0.08), in: Capsule())
            .overlay(Capsule().stroke(Color.accentColor.opacity(0.15), lineWidth: 0.5))
        }
        .buttonStyle(.plain)
        .frame(maxWidth: .infinity)
        .padding(.top, 4)
    }

    // MARK: - Interests Section

    static let interestsExplanationCopy14221 = "How much of each you see on Discover."
    static let signedOutInterestsCopy14603 = "Sign in to choose More, Less, or Hide for each sport on Discover."

    private var signedOutInterestsSection: some View {
        VStack(alignment: .leading, spacing: 12) {
            sectionHeader(
                emoji: "\u{2728}", // sparkles
                title: "Your Interests",
                count: nil
            )

            VStack(alignment: .leading, spacing: 12) {
                Text(Self.signedOutInterestsCopy14603)
                    .font(.subheadline)
                    .foregroundStyle(.secondary)
                    .fixedSize(horizontal: false, vertical: true)

                Button {
                    showSignInSheet = true
                } label: {
                    Text("Sign in")
                        .font(.subheadline.weight(.semibold))
                        .padding(.horizontal, 16)
                        .padding(.vertical, 8)
                }
                .buttonStyle(.borderedProminent)
            }
            .frame(maxWidth: .infinity, alignment: .leading)
            .padding(.horizontal, 14)
            .padding(.vertical, 12)
            .background(Color.cardBackground)
            .clipShape(RoundedRectangle(cornerRadius: 14))
            .overlay(RoundedRectangle(cornerRadius: 14).stroke(Color.barTrack.opacity(0.4), lineWidth: 0.5))
            .shadow(color: .black.opacity(0.03), radius: 4, x: 0, y: 2)
            .padding(.horizontal)
        }
    }

    private var interestsSection: some View {
        VStack(alignment: .leading, spacing: 12) {
            sectionHeader(
                emoji: "\u{2728}", // sparkles
                title: "Your Interests",
                count: nil
            )

            Text(Self.interestsExplanationCopy14221)
                .font(.subheadline)
                .foregroundStyle(.primary)
                .fixedSize(horizontal: false, vertical: true)
                .padding(.horizontal)

            if viewModel.interestsNotSaved {
                interestsNotSavedNotice
            }

            if !showsEveryInterest14346 {
                chosenInterestsCard
            }
            fineTuneRow
            if showsEveryInterest14346 {
                everyInterestList
            }
        }
    }

    // MARK: Interests: not saved (#15268, Call 259)

    static let interestsNotSavedCopy15268 = "Not saved to your account."

    /// Says so beside the choice, and offers to send it again. The choice stays on screen.
    private var interestsNotSavedNotice: some View {
        VStack(alignment: .leading, spacing: 4) {
            Text(Self.interestsNotSavedCopy15268)
                .font(.subheadline.weight(.medium))
                .foregroundStyle(DS.danger)
                .fixedSize(horizontal: false, vertical: true)
            Button {
                Task { await viewModel.saveInterests() }
            } label: {
                Text(viewModel.savingInterests ? "Saving…" : "Try again")
                    .font(.subheadline.weight(.semibold))
                    .foregroundStyle(Color.accentColor)
                    .frame(minHeight: 44, alignment: .leading)
                    .contentShape(Rectangle())
            }
            .buttonStyle(.plain)
            .disabled(viewModel.savingInterests)
            .accessibilityIdentifier("preferences-interests-try-again")
        }
        .padding(.horizontal)
    }

    // MARK: Interests: the short list, and everything behind one row (548: A)

    static let noChosenInterestsCopy14346 = "Nothing is set to More or Hide yet."
    static let fineTuneTitle14346 = "Fine-tune each sport"

    private var chosenInterestsCard: some View {
        let chosen = viewModel.chosenInterests14346
        return VStack(alignment: .leading, spacing: 10) {
            if chosen.isEmpty {
                Text(Self.noChosenInterestsCopy14346)
                    .font(.subheadline)
                    .foregroundStyle(DS.textSecondaryReadable)
                    .fixedSize(horizontal: false, vertical: true)
            }
            ForEach(chosen) { item in
                chosenInterestRow(item)
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .padding(.horizontal, 14)
        .padding(.vertical, 12)
        .background(Color.cardBackground)
        .clipShape(RoundedRectangle(cornerRadius: 14))
        .overlay(RoundedRectangle(cornerRadius: 14).stroke(Color.barTrack.opacity(0.4), lineWidth: 0.5))
        .padding(.horizontal)
    }

    /// The section's own cap at the largest text sizes, as on the cards below, so
    /// "Basketball" is never broken in the middle beside its level.
    private var interestRowFont: Font {
        dynamicTypeSize.isAccessibilitySize ? .system(size: min(interestNameSizeAX, 27)) : .subheadline
    }

    private func chosenInterestRow(_ item: SportItem) -> some View {
        HStack(alignment: .firstTextBaseline, spacing: 8) {
            Text(item.emoji)
                .font(interestRowFont)
                .accessibilityHidden(true)
            Text(verbatim: item.name)
                .font(interestRowFont)
                .foregroundStyle(.primary)
                .fixedSize(horizontal: false, vertical: true)
            Spacer(minLength: 8)
            Text(viewModel.affinityLevel(for: item.key).label)
                .font(interestRowFont.weight(.semibold))
                .foregroundStyle(DS.textSecondaryReadable)
                .fixedSize()
        }
        .accessibilityElement(children: .combine)
    }

    private var fineTuneRow: some View {
        Button {
            ReduceMotionSupport.withMotion(.easeInOut(duration: 0.2), reduceMotion: accessibilityReduceMotion) {
                showsEveryInterest14346.toggle()
            }
        } label: {
            fineTuneLabel
        }
        .buttonStyle(.plain)
        .accessibilityValue(showsEveryInterest14346 ? "Open" : "Closed")
        .accessibilityIdentifier("preferences-fine-tune-interests")
        .padding(.horizontal)
    }

    private var fineTuneLabel: some View {
        HStack(spacing: 8) {
            Text(Self.fineTuneTitle14346)
                .font(interestRowFont.weight(.semibold))
                .foregroundStyle(Color.accentColor)
                .fixedSize(horizontal: false, vertical: true)
            Spacer(minLength: 8)
            Text(showsEveryInterest14346 ? "Close" : "All \(OnboardingSportsData.allItems.count)")
                .font(interestRowFont)
                .foregroundStyle(DS.textSecondaryReadable)
                .fixedSize()
            Image(systemName: showsEveryInterest14346 ? "chevron.up" : "chevron.down")
                .font(.caption.weight(.semibold))
                .foregroundStyle(DS.textSecondaryReadable)
                .accessibilityHidden(true)
        }
        .padding(.horizontal, 14)
        .padding(.vertical, 8)
        .frame(maxWidth: .infinity, minHeight: 44)
        .background(Color.cardBackground)
        .clipShape(RoundedRectangle(cornerRadius: 14))
        .overlay(RoundedRectangle(cornerRadius: 14).stroke(Color.barTrack.opacity(0.4), lineWidth: 0.5))
        .contentShape(Rectangle())
    }

    private var everyInterestList: some View {
        VStack(alignment: .leading, spacing: 12) {
            // Sports
            VStack(spacing: 6) {
                ForEach(OnboardingSportsData.sports) { item in
                    affinityCard(item: item)
                }
            }
            .padding(.horizontal)

            // Beyond Sports sub-header
            HStack(spacing: 6) {
                Text("\u{1F30D}")
                    .font(.subheadline)
                Text("Beyond Sports")
                    .font(.caption)
                    .fontWeight(.bold)
                    .foregroundStyle(.secondary)
                    .textCase(.uppercase)
            }
            .padding(.horizontal)
            .padding(.top, 8)

            VStack(spacing: 6) {
                ForEach(OnboardingSportsData.beyondSports) { item in
                    affinityCard(item: item)
                }
            }
            .padding(.horizontal)
        }
    }

    private func affinityCard(item: SportItem) -> some View {
        let currentLevel = viewModel.affinityLevel(for: item.key)
        let isActive = currentLevel != .hide
        let activeColor = affinityColor[currentLevel] ?? .gray
        let isAX = dynamicTypeSize.isAccessibilitySize

        return VStack(alignment: .leading, spacing: 8) {
            HStack(alignment: .firstTextBaseline, spacing: AffinityRowMetrics.emojiNameSpacing) {
                Text(item.emoji)
                    .font(isAX ? .system(size: min(interestNameSizeAX * 1.15, 28)) : .title3)
                    .frame(width: isAX ? nil : AffinityRowMetrics.emojiWidth, alignment: .center)
                    .frame(minWidth: isAX ? AffinityRowMetrics.emojiWidth : nil)

                Text(item.name)
                    .font(
                        isAX
                            ? .system(size: min(interestNameSizeAX, 27), weight: isActive ? .semibold : .regular)
                            : .subheadline.weight(isActive ? .semibold : .regular)
                    )
                    .foregroundStyle(isActive ? .primary : .secondary)
                    .lineLimit(nil)
                    .fixedSize(horizontal: false, vertical: true)
            }

            ViewThatFits(in: .horizontal) {
                affinityCapsulesRow(
                    itemKey: item.key,
                    currentLevel: currentLevel,
                    isAccessibility: isAX
                )
                VStack(alignment: .leading, spacing: 6) {
                    affinityCapsulesSubset(
                        itemKey: item.key,
                        levels: Array(AffinityLevel.allCases.prefix(2)),
                        currentLevel: currentLevel,
                        isAccessibility: isAX
                    )
                    affinityCapsulesSubset(
                        itemKey: item.key,
                        levels: Array(AffinityLevel.allCases.dropFirst(2)),
                        currentLevel: currentLevel,
                        isAccessibility: isAX
                    )
                }
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .padding(.horizontal, AffinityRowMetrics.cardHorizontalPadding)
        .padding(.vertical, 9)
        .background(
            isActive
                ? AnyShapeStyle(activeColor.opacity(0.04))
                : AnyShapeStyle(Color.cardBackground)
        )
        .clipShape(RoundedRectangle(cornerRadius: 14))
        .overlay(
            RoundedRectangle(cornerRadius: 14)
                .stroke(
                    isActive ? activeColor.opacity(0.15) : Color.barTrack.opacity(0.4),
                    lineWidth: 0.5
                )
        )
        .shadow(color: .black.opacity(isActive ? 0.04 : 0.02), radius: 4, x: 0, y: 2)
    }

    private func affinityCapsulesRow(
        itemKey: String,
        currentLevel: AffinityLevel,
        isAccessibility: Bool
    ) -> some View {
        affinityCapsulesSubset(
            itemKey: itemKey,
            levels: AffinityLevel.allCases,
            currentLevel: currentLevel,
            isAccessibility: isAccessibility
        )
    }

    private func affinityCapsulesSubset(
        itemKey: String,
        levels: [AffinityLevel],
        currentLevel: AffinityLevel,
        isAccessibility: Bool
    ) -> some View {
        HStack(spacing: AffinityRowMetrics.capsuleSpacing) {
            ForEach(levels, id: \.rawValue) { level in
                let selected = currentLevel == level
                let color = affinityColor[level] ?? .gray

                Button {
                    ReduceMotionSupport.withMotion(.easeInOut(duration: 0.2), reduceMotion: accessibilityReduceMotion) {
                        viewModel.setAffinity(itemKey, level: level)
                    }
                } label: {
                    Text(level.label)
                        .font(
                            isAccessibility
                                ? .system(
                                    size: min(capsuleFontSizeAX, 15),
                                    weight: selected ? .bold : .medium
                                )
                                : .system(
                                    size: AffinityRowMetrics.capsuleFontSize,
                                    weight: selected ? .bold : .medium
                                )
                        )
                        .lineLimit(1)
                        .fixedSize()
                        .padding(.horizontal, AffinityRowMetrics.capsuleHorizontalPadding)
                        .padding(.vertical, 6)
                        .foregroundStyle(selected ? .white : color.opacity(0.7))
                        .background(
                            selected
                                ? AnyShapeStyle(color)
                                : AnyShapeStyle(color.opacity(0.08))
                        )
                        .clipShape(Capsule())
                        .overlay(
                            Capsule()
                                .stroke(
                                    selected ? color.opacity(0.3) : color.opacity(0.12),
                                    lineWidth: selected ? 1.5 : 0.5
                                )
                        )
                }
                .buttonStyle(.plain)
            }
        }
    }

    // MARK: - Actions Section

    private var actionsSection: some View {
        VStack(spacing: 10) {
            Button {
                activeOnboardingSheet = .checklist
            } label: {
                HStack(spacing: 10) {
                    Image(systemName: "arrow.counterclockwise.circle.fill")
                        .font(.system(size: 20))
                        .foregroundStyle(.secondary)
                    VStack(alignment: .leading, spacing: 2) {
                        Text("Open the checklist")
                            .font(.subheadline)
                            .fontWeight(.medium)
                            .foregroundStyle(.primary)
                            .fixedSize(horizontal: false, vertical: true)
                        Text("Follow teams and topics, pick sets, turn on alerts")
                            .font(.caption2)
                            .foregroundStyle(DS.textSecondaryReadable)
                            .fixedSize(horizontal: false, vertical: true)
                    }
                    Spacer()
                    Image(systemName: "chevron.right")
                        .font(.system(size: 12, weight: .semibold))
                        .foregroundStyle(DS.textSecondaryReadable)
                }
                .padding(.horizontal, 16)
                .padding(.vertical, 14)
                .background(Color.cardBackground)
                .clipShape(RoundedRectangle(cornerRadius: 14))
                .overlay(RoundedRectangle(cornerRadius: 14).stroke(Color.barTrack.opacity(0.4), lineWidth: 0.5))
                .shadow(color: .black.opacity(0.03), radius: 4, x: 0, y: 2)
            }
            .buttonStyle(.plain)

            NavigationLink {
                AboutView()
            } label: {
                HStack(spacing: 10) {
                    Image(systemName: "info.circle.fill")
                        .font(.system(size: 20))
                        .foregroundStyle(.secondary)
                    VStack(alignment: .leading, spacing: 2) {
                        Text("About Bain Luck")
                            .font(.subheadline)
                            .fontWeight(.medium)
                            .foregroundStyle(.primary)
                        Text("What Bain Luck is, and the story behind the numbers")
                            .font(.caption2)
                            .foregroundStyle(DS.textSecondaryReadable)
                    }
                    Spacer()
                    Image(systemName: "chevron.right")
                        .font(.system(size: 12, weight: .semibold))
                        .foregroundStyle(DS.textSecondaryReadable)
                }
                .padding(.horizontal, 16)
                .padding(.vertical, 14)
                .background(Color.cardBackground)
                .clipShape(RoundedRectangle(cornerRadius: 14))
                .overlay(RoundedRectangle(cornerRadius: 14).stroke(Color.barTrack.opacity(0.4), lineWidth: 0.5))
                .shadow(color: .black.opacity(0.03), radius: 4, x: 0, y: 2)
            }
            .buttonStyle(.plain)
            .accessibilityIdentifier("preferences-about-row")

            if authManager.isListedLabeler {
                NavigationLink {
                    DailyLabelingView14562()
                } label: {
                    TodayLabelingRow14562(
                        remainingCount: dailyLabelingStore14562.nextOpenRemainingCount,
                        dailyStreak: dailyLabelingStore14562.dailyStreak,
                        surfaceStyle: .card,
                        nextSetLabel: dailyLabelingStore14562.nextOpenNonDailyLabel
                    )
                }
                .buttonStyle(.plain)

                LabelerDailyReminderCard14562(
                    userId: authManager.user?.id,
                    isListedLabeler: true,
                    remainingCount: dailyLabelingStore14562.remainingDailyCount,
                    reminderEnabled: $labelerReminderEnabled,
                    reminderTime: $labelerReminderTime,
                    permissionNotGranted: $labelerReminderPermissionNotGranted,
                    awaitingSettingsReturn: $awaitingLabelerSettingsReturn,
                    cardPadding: 14,
                    cornerRadius: 14,
                    borderOpacity: 0.4,
                    borderWidth: 0.5,
                    titleWeight: .medium,
                    subtitleFont: .caption2
                )
            }

            accountActions
        }
        .padding(.horizontal)
    }

    // MARK: - Account Actions

    /// Sign Out and Delete Account. Both act on a session, so both are hidden
    /// when there is no session — a signed-out reader was previously offered a
    /// Delete Account button whose request could only ever come back 401.
    @ViewBuilder
    private var accountActions: some View {
        if authManager.isAuthenticated {
            Button {
                authManager.signOut()
                dismiss()
            } label: {
                HStack(spacing: 10) {
                    Image(systemName: "rectangle.portrait.and.arrow.right")
                        .font(.system(size: 20))
                        .foregroundStyle(.red.opacity(0.7))
                    Text("Sign Out")
                        .font(.subheadline)
                        .fontWeight(.medium)
                        .foregroundStyle(.red)
                    Spacer()
                    Image(systemName: "chevron.right")
                        .font(.system(size: 12, weight: .semibold))
                        .foregroundStyle(.tertiary)
                }
                .padding(.horizontal, 16)
                .padding(.vertical, 14)
                .background(Color.cardBackground)
                .clipShape(RoundedRectangle(cornerRadius: 14))
                .overlay(RoundedRectangle(cornerRadius: 14).stroke(Color.red.opacity(0.12), lineWidth: 0.5))
                .shadow(color: .black.opacity(0.03), radius: 4, x: 0, y: 2)
            }
            .buttonStyle(.plain)

            Button {
                showDeleteConfirmation = true
            } label: {
                HStack(spacing: 10) {
                    Image(systemName: "trash")
                        .font(.system(size: 20))
                        .foregroundStyle(.red.opacity(0.7))
                    Text("Delete Account")
                        .font(.subheadline)
                        .fontWeight(.medium)
                        .foregroundStyle(.red)
                    Spacer()
                    if deletionCoordinator.isDeletingAccount {
                        ProgressView()
                            .tint(.red)
                    } else {
                        Image(systemName: "chevron.right")
                            .font(.system(size: 12, weight: .semibold))
                            .foregroundStyle(.tertiary)
                    }
                }
                .padding(.horizontal, 16)
                .padding(.vertical, 14)
                .background(Color.cardBackground)
                .clipShape(RoundedRectangle(cornerRadius: 14))
                .overlay(RoundedRectangle(cornerRadius: 14).stroke(Color.red.opacity(0.12), lineWidth: 0.5))
                .shadow(color: .black.opacity(0.03), radius: 4, x: 0, y: 2)
            }
            .buttonStyle(.plain)
            .disabled(deletionCoordinator.isDeletingAccount)
            .confirmationDialog(
                "Delete Account",
                isPresented: $showDeleteConfirmation,
                titleVisibility: .visible
            ) {
                Button("Delete Account", role: .destructive) {
                    deletionCoordinator.startDeletion(using: authManager)
                }
                Button("Cancel", role: .cancel) {}
            } message: {
                Text(AccountDeletionCopy15370.deleteConfirmMessage)
            }
        }
    }

    /// Turns a deletion failure into one sentence a reader can act on. Kept
    /// deliberately short and jargon-free (D102): what happened, what to do.
    static func deletionFailureMessage(for error: Error) -> String {
        if let apiError = error as? APIError {
            switch apiError {
            case .httpError(let statusCode, _) where statusCode == 401 || statusCode == 403:
                return "Your session has expired. Sign out, sign back in, and try again."
            case .networkError:
                return "No connection. Check your network and try again."
            case .httpError(let statusCode, _) where statusCode >= 500:
                return "Something went wrong on our end. Your account has not been deleted. Try again in a moment."
            default:
                break
            }
        }
        return "We couldn't delete your account. Your account has not been deleted. Try again in a moment."
    }

    #if os(iOS)
    // MARK: - App Icon (#13767, 423: A)

    private var appIconSection: some View {
        VStack(spacing: 10) {
            sectionHeader(emoji: "\u{1F3A8}", title: "App", count: nil)
            appIconRow
                .padding(.horizontal)
        }
    }

    private var appIconRow: some View {
        NavigationLink {
            AppIconPickerView423A(
                switcher: appIconSwitcher,
                onSelectOption: { option in
                    selectedAppIconOption = option
                }
            )
        } label: {
            Group {
                if dynamicTypeSize.isAccessibilitySize {
                    VStack(alignment: .leading, spacing: 8) {
                        HStack {
                            AppIconPreviewBadge423A(option: selectedAppIconOption, size: 36)
                            Spacer(minLength: 8)
                            Image(systemName: "chevron.right")
                                .font(.system(size: 12, weight: .semibold))
                                .foregroundStyle(.secondary)
                                .accessibilityHidden(true)
                        }
                        VStack(alignment: .leading, spacing: 2) {
                            Text("App icon")
                                .font(.subheadline)
                                .fontWeight(.medium)
                                .foregroundStyle(.primary)
                                .fixedSize(horizontal: false, vertical: true)
                            Text(selectedAppIconOption.displayName)
                                .font(.caption2)
                                .foregroundStyle(DS.textSecondaryReadable)
                                .fixedSize(horizontal: false, vertical: true)
                        }
                    }
                } else {
                    HStack(spacing: 12) {
                        AppIconPreviewBadge423A(option: selectedAppIconOption, size: 32)
                        VStack(alignment: .leading, spacing: 2) {
                            Text("App icon")
                                .font(.subheadline)
                                .fontWeight(.medium)
                                .foregroundStyle(.primary)
                                .fixedSize(horizontal: false, vertical: true)
                            Text(selectedAppIconOption.displayName)
                                .font(.caption2)
                                .foregroundStyle(DS.textSecondaryReadable)
                                .fixedSize(horizontal: false, vertical: true)
                        }
                        Spacer(minLength: 8)
                        Image(systemName: "chevron.right")
                            .font(.system(size: 12, weight: .semibold))
                            .foregroundStyle(DS.textSecondaryReadable)
                            .accessibilityHidden(true)
                    }
                }
            }
            .padding(.horizontal, 16)
            .padding(.vertical, 14)
            .frame(maxWidth: .infinity, alignment: .leading)
            .contentShape(Rectangle())
            .background(Color.cardBackground)
            .clipShape(RoundedRectangle(cornerRadius: 14))
            .overlay(RoundedRectangle(cornerRadius: 14).stroke(Color.barTrack.opacity(0.4), lineWidth: 0.5))
            .shadow(color: .black.opacity(0.03), radius: 4, x: 0, y: 2)
        }
        .buttonStyle(.plain)
        .accessibilityElement(children: .combine)
        .accessibilityLabel("App icon")
        .accessibilityValue(selectedAppIconOption.displayName)
        .accessibilityHint("Choose an app icon")
        .accessibilityIdentifier("preferences.appIconRow")
    }
    #endif

    // MARK: - Notifications

    /// Decision 532: A (#14224) — Morning Digest shows only to the owner account
    /// (`GroupingMachineryGate12288.isOwnerUser`) until the digest is rebuilt.
    static func shouldShowMorningDigestRow14224(
        isAuthenticated: Bool,
        user: AuthUser?
    ) -> Bool {
        isAuthenticated && GroupingMachineryGate12288.isOwnerUser(user)
    }

    /// Notification preferences. On iPhone, "Game alerts" is kept on-device (262: A)
    /// and shown signed in or signed out (177: A); "Morning Digest" is owner-only (#14224).
    @ViewBuilder
    private var notificationsSection: some View {
        #if os(iOS)
        VStack(spacing: 10) {
            sectionHeader(emoji: "\u{1F514}", title: "Notifications", count: nil)
            gameAlertsRow
                .padding(.horizontal)
            if ReleaseSurfaces.dailyGameEnabled {
                dailyReminderRow
                    .padding(.horizontal)
            }
            if Self.shouldShowMorningDigestRow14224(
                isAuthenticated: authManager.isAuthenticated,
                user: authManager.user
            ) {
                morningDigestRow
                    .padding(.horizontal)
            }
        }
        #else
        if Self.shouldShowMorningDigestRow14224(
            isAuthenticated: authManager.isAuthenticated,
            user: authManager.user
        ) {
            VStack(spacing: 10) {
                sectionHeader(emoji: "\u{1F514}", title: "Notifications", count: nil)
                morningDigestRow
                    .padding(.horizontal)
            }
        }
        #endif
    }

    #if os(iOS)
    private var gameAlertsRow: some View {
        VStack(alignment: .leading, spacing: 10) {
            preferenceSwitchContent(
                title: "Game alerts",
                subtitle: GameAlertsPreference13083.subtitle,
                subtitleColor: DS.textSecondaryReadable,
                iconName: "bell.badge.fill",
                iconAlignment: .top,
                isOn: Binding(
                    get: { gameAlertsEnabled },
                    set: { enabled in
                        gameAlertsEnabled = enabled
                        if enabled {
                            Task {
                                let status = await GameAlertsPreference13083.shared.optInAndRequestPermission()
                                notificationAuthStatus = status
                                gameAlertsEnabled = GameAlertsPreference13083.shared.isEnabled
                            }
                        } else {
                            GameAlertsPreference13083.shared.setEnabled(false)
                        }
                    }
                ),
                accessibilityIdentifier: "preferences.gameAlertsToggle"
            )

            if notificationAuthStatus == .denied {
                Divider()
                Button {
                    GameAlertsPreference13083.openAppNotificationSettings()
                } label: {
                    HStack(alignment: .center, spacing: 8) {
                        Text(GameAlertsPreference13083.settingsOffActionTitle)
                            .font(.caption.weight(.medium))
                            .foregroundStyle(Color.orange)
                            .multilineTextAlignment(.leading)
                            .fixedSize(horizontal: false, vertical: true)
                        Spacer(minLength: 4)
                        Image(systemName: "chevron.right")
                            .font(.caption.weight(.semibold))
                            .foregroundStyle(Color.orange)
                    }
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .contentShape(Rectangle())
                }
                .buttonStyle(.plain)
                .accessibilityIdentifier("preferences.gameAlertsOpenSettings")
            }
        }
        .padding(.horizontal, 16)
        .padding(.vertical, 14)
        .background(Color.cardBackground)
        .clipShape(RoundedRectangle(cornerRadius: 14))
        .overlay(RoundedRectangle(cornerRadius: 14).stroke(Color.barTrack.opacity(0.4), lineWidth: 0.5))
        .shadow(color: .black.opacity(0.03), radius: 4, x: 0, y: 2)
    }

    private var dailyReminderRow: some View {
        VStack(alignment: .leading, spacing: 10) {
            preferenceSwitchContent(
                title: "Daily reminder",
                subtitle: "9:00 AM reminder when today's game is ready.",
                subtitleColor: DS.textSecondaryReadable,
                iconName: "alarm.fill",
                iconAlignment: .top,
                isOn: Binding(
                    get: { dailyReminderEnabled },
                    set: { enabled in
                        dailyReminderEnabled = enabled
                        if enabled {
                            Task {
                                let status = await DailyGameMorningReminder14725.shared.optInAndRequestPermission()
                                notificationAuthStatus = status
                                let granted = DailyGameMorningReminder14725.shared.isEnabled
                                dailyReminderEnabled = granted
                                let dayPT = DailyGameBadge625A.pacificDayString()
                                let playedToday = DailyGameReturnPing12619.shared.isPlayedToday(dayPT: dayPT)
                                if granted {
                                    await DailyGameMorningReminder14725.shared.syncFromDeviceState()
                                }
                                await DailyGameBadge625A.syncAppIconBadge(
                                    isPlayedToday: playedToday,
                                    dailyReminderEnabled: granted
                                )
                            }
                        } else {
                            DailyGameMorningReminder14725.shared.setEnabled(false)
                            Task {
                                let dayPT = DailyGameBadge625A.pacificDayString()
                                let playedToday = DailyGameReturnPing12619.shared.isPlayedToday(dayPT: dayPT)
                                await DailyGameBadge625A.syncAppIconBadge(
                                    isPlayedToday: playedToday,
                                    dailyReminderEnabled: false
                                )
                            }
                        }
                    }
                ),
                accessibilityIdentifier: "preferences.dailyReminderToggle"
            )
        }
        .padding(.horizontal, 16)
        .padding(.vertical, 14)
        .background(Color.cardBackground)
        .clipShape(RoundedRectangle(cornerRadius: 14))
        .overlay(RoundedRectangle(cornerRadius: 14).stroke(Color.barTrack.opacity(0.4), lineWidth: 0.5))
        .shadow(color: .black.opacity(0.03), radius: 4, x: 0, y: 2)
    }
    #endif

    private var morningDigestSubtitle: String {
        if let error = viewModel.morningDigestError { return error }
        if viewModel.morningDigestSaving { return "Saving\u{2026}" }
        return "A daily push with the most interesting odds moves"
    }

    private var morningDigestRow: some View {
        Toggle(isOn: Binding(
            get: { viewModel.morningDigestEnabled },
            set: { viewModel.setMorningDigest($0) }
        )) {
            HStack(spacing: 10) {
                Image(systemName: "sun.horizon.fill")
                    .font(.system(size: 20))
                    .foregroundStyle(.secondary)
                VStack(alignment: .leading, spacing: 2) {
                    Text("Morning Digest")
                        .font(.subheadline)
                        .fontWeight(.medium)
                        .foregroundStyle(.primary)
                    Text(morningDigestSubtitle)
                        .font(.caption2)
                        .foregroundStyle(viewModel.morningDigestError == nil ? DS.textSecondaryReadable : Color.red)
                }
            }
        }
        .toggleStyle(.switch)
        .tint(Color.accentColor)
        .padding(.horizontal, 16)
        .padding(.vertical, 14)
        .background(Color.cardBackground)
        .clipShape(RoundedRectangle(cornerRadius: 14))
        .overlay(RoundedRectangle(cornerRadius: 14).stroke(Color.barTrack.opacity(0.4), lineWidth: 0.5))
        .shadow(color: .black.opacity(0.03), radius: 4, x: 0, y: 2)
        .accessibilityIdentifier("preferences.morningDigestToggle")
    }

    // MARK: - Owner-Only Developer Tools Entry (#12288, #11920, #17021)

    /// Shown ONLY to the owner account (`id == 364`), tucked at the bottom of Preferences
    /// as a quiet `NavigationLink` into `DeveloperToolsView17021` so internal grouping
    /// machinery and source-breadth toggles never live on the main reader-facing Profile /
    /// Preferences screen. Non-owner and signed-out accounts never see this row or sub-screen.
    @ViewBuilder
    private var ownerGroupingMachinerySection: some View {
        if GroupingMachineryGate12288.isOwnerUser(authManager.user) {
            NavigationLink {
                DeveloperToolsView17021()
            } label: {
                HStack(spacing: 10) {
                    Image(systemName: "wrench.and.screwdriver")
                        .font(.system(size: 16, weight: .medium))
                        .foregroundStyle(.secondary)
                        .accessibilityHidden(true)
                    VStack(alignment: .leading, spacing: 2) {
                        Text("Developer Tools")
                            .font(.subheadline)
                            .fontWeight(.medium)
                            .foregroundStyle(.primary)
                            .fixedSize(horizontal: false, vertical: true)
                        Text("Internal display switches")
                            .font(.caption2)
                            .foregroundStyle(DS.textSecondaryReadable)
                            .fixedSize(horizontal: false, vertical: true)
                    }
                    Spacer(minLength: 8)
                    Image(systemName: "chevron.right")
                        .font(.system(size: 12, weight: .semibold))
                        .foregroundStyle(DS.textSecondaryReadable)
                        .accessibilityHidden(true)
                }
                .padding(.horizontal, 16)
                .padding(.vertical, 14)
                .frame(maxWidth: .infinity, alignment: .leading)
                .contentShape(Rectangle())
                .background(Color.cardBackground)
                .clipShape(RoundedRectangle(cornerRadius: 14))
                .overlay(RoundedRectangle(cornerRadius: 14).stroke(Color.barTrack.opacity(0.4), lineWidth: 0.5))
                .shadow(color: .black.opacity(0.03), radius: 4, x: 0, y: 2)
            }
            .buttonStyle(.plain)
            .padding(.horizontal)
            .accessibilityIdentifier("preferences.developerToolsDisclosure")
        }
    }

    // MARK: - Privacy

    /// Analytics consent, always visible — signed in or not (Queue 311 A3 /
    /// #1632). Deliberately NOT behind authentication like the notifications
    /// section above: telemetry is collected from anonymous users too, so
    /// gating the control on sign-in would leave exactly the people with no
    /// account unable to revoke.
    private var privacySection: some View {
        VStack(spacing: 10) {
            sectionHeader(emoji: "\u{1F512}", title: "Privacy", count: nil)
            analyticsConsentRow
                .padding(.horizontal)
            anonymousCountsDisclosureRow
                .padding(.horizontal)
        }
    }

    private var anonymousCountsDisclosureRow: some View {
        Text(AnonymousLifecycleCounts424A.privacyDisclosureSentence)
            .font(.footnote)
            .foregroundStyle(DS.textSecondaryReadable)
            .fixedSize(horizontal: false, vertical: true)
            .frame(maxWidth: .infinity, alignment: .leading)
            .padding(.horizontal, 16)
            .padding(.vertical, 12)
            .background(Color.cardBackground)
            .clipShape(RoundedRectangle(cornerRadius: 14))
            .overlay(RoundedRectangle(cornerRadius: 14).stroke(Color.barTrack.opacity(0.4), lineWidth: 0.5))
            .shadow(color: .black.opacity(0.03), radius: 4, x: 0, y: 2)
            .accessibilityIdentifier("preferences.anonymousCountsDisclosure")
    }

    private var analyticsConsentSubtitle: String {
        switch telemetryPersistence {
        case .unavailable:
            // The choice is in force now but will not survive a relaunch. Say
            // so rather than claiming it was saved.
            return "In effect for now \u{2014} this device wouldn\u{2019}t save the choice"
        case .unknown, .saved:
            return analyticsConsentGranted
                ? "Anonymous usage stats help us find what\u{2019}s broken"
                : "Off \u{2014} optional usage analytics and crash reports are off"
        }
    }

    private var analyticsConsentRow: some View {
        preferenceSwitchContent(
            title: "Share usage analytics",
            subtitle: analyticsConsentSubtitle,
            subtitleColor: telemetryPersistence == .unavailable
                ? Color.orange
                : DS.textSecondaryReadable,
            iconName: "chart.bar.doc.horizontal",
            iconAlignment: .center,
            isOn: Binding(
                get: { analyticsConsentGranted },
                set: { granted in
                    telemetryPersistence = TelemetryConsent.shared.set(granted ? .analytics : .none)
                    analyticsConsentGranted = TelemetryConsent.shared.isGranted
                }
            ),
            accessibilityIdentifier: nil
        )
        .padding(.horizontal, 16)
        .padding(.vertical, 14)
        .background(Color.cardBackground)
        .clipShape(RoundedRectangle(cornerRadius: 14))
        .overlay(RoundedRectangle(cornerRadius: 14).stroke(Color.barTrack.opacity(0.4), lineWidth: 0.5))
        .shadow(color: .black.opacity(0.03), radius: 4, x: 0, y: 2)
    }

    @ViewBuilder
    private func preferenceSwitchContent(
        title: String,
        subtitle: String,
        subtitleColor: Color,
        iconName: String,
        iconAlignment: VerticalAlignment,
        isOn: Binding<Bool>,
        accessibilityIdentifier: String?
    ) -> some View {
        if dynamicTypeSize.isAccessibilitySize {
            let switchControl = Toggle(title, isOn: isOn)
                .labelsHidden()
                .toggleStyle(.switch)
                .tint(Color.accentColor)
                .accessibilityLabel(title)
                .modifier(OptionalAccessibilityIdentifierModifier(identifier: accessibilityIdentifier))
            VStack(alignment: .leading, spacing: 6) {
                ViewThatFits(in: .horizontal) {
                    HStack(alignment: .center, spacing: 10) {
                        Text(title)
                            .font(.subheadline)
                            .fontWeight(.medium)
                            .foregroundStyle(.primary)
                            .fixedSize(horizontal: true, vertical: false)
                        Spacer(minLength: 8)
                        switchControl
                    }
                    VStack(alignment: .leading, spacing: 6) {
                        Text(title)
                            .font(.subheadline)
                            .fontWeight(.medium)
                            .foregroundStyle(.primary)
                            .fixedSize(horizontal: false, vertical: true)
                        HStack {
                            Spacer(minLength: 0)
                            switchControl
                        }
                    }
                }
                Text(subtitle)
                    .font(.caption2)
                    .foregroundStyle(subtitleColor)
                    .fixedSize(horizontal: false, vertical: true)
            }
        } else {
            Toggle(isOn: isOn) {
                HStack(alignment: iconAlignment, spacing: 10) {
                    Image(systemName: iconName)
                        .font(.system(size: 20))
                        .foregroundStyle(.secondary)
                        .padding(.top, iconAlignment == .top ? 2 : 0)
                        .accessibilityHidden(true)
                    VStack(alignment: .leading, spacing: 2) {
                        Text(title)
                            .font(.subheadline)
                            .fontWeight(.medium)
                            .foregroundStyle(.primary)
                            .fixedSize(horizontal: false, vertical: true)
                        Text(subtitle)
                            .font(.caption2)
                            .foregroundStyle(subtitleColor)
                            .fixedSize(horizontal: false, vertical: true)
                    }
                }
            }
            .toggleStyle(.switch)
            .tint(Color.accentColor)
            .modifier(OptionalAccessibilityIdentifierModifier(identifier: accessibilityIdentifier))
        }
    }

    // MARK: - Shared Components

    private func sectionHeader(emoji: String, title: String, count: Int?) -> some View {
        let trimmedTitle = title.trimmingCharacters(in: .whitespacesAndNewlines)
        let isSingleWordTitle = !trimmedTitle.isEmpty && trimmedTitle.rangeOfCharacter(from: .whitespacesAndNewlines) == nil
        return HStack(alignment: .firstTextBaseline, spacing: 8) {
            HStack(alignment: .firstTextBaseline, spacing: 6) {
                Text(emoji)
                    .font(.title3)
                    .accessibilityHidden(true)
                Text(title)
                    .font(.title3).fontWeight(.bold)
                    .lineLimit(isSingleWordTitle ? 1 : 2)
                    .allowsTightening(true)
                    .minimumScaleFactor(isSingleWordTitle ? 0.55 : 0.78)
                    .fixedSize(horizontal: false, vertical: true)
            }
            .frame(maxWidth: .infinity, alignment: .leading)
            .accessibilityElement(children: .combine)
            .accessibilityLabel("\(emoji) \(title)")
            if let count, count > 0 {
                HStack(spacing: 2) {
                    Text("\(count)")
                        .font(.system(size: 11, weight: .bold, design: .rounded))
                        .monospacedDigit()
                        .foregroundStyle(.secondary)
                    Text(count == 1 ? "item" : "items")
                        .font(.system(size: 11, weight: .medium))
                        .foregroundStyle(.tertiary)
                }
                .fixedSize()
            }
        }
        .padding(.horizontal)
    }

    private func refreshLabelerReminderState() {
        let userId = authManager.user?.id
        labelerReminderEnabled = LabelerDailyReminder14562.shared.isEnabled(for: userId)
        labelerReminderTime = LabelerDailyReminder14562.shared.reminderTime(for: userId)
    }

    static func signedOutInterestsHeaderForTesting() -> some View {
        HStack(alignment: .firstTextBaseline, spacing: 8) {
            Text("✨ Your Interests")
                .font(.title3).fontWeight(.bold)
                .lineLimit(nil)
                .fixedSize(horizontal: false, vertical: true)
            Spacer(minLength: 4)
        }
        .padding(.horizontal)
    }
}

private struct OptionalAccessibilityIdentifierModifier: ViewModifier {
    let identifier: String?

    func body(content: Content) -> some View {
        if let identifier, !identifier.isEmpty {
            content.accessibilityIdentifier(identifier)
        } else {
            content
        }
    }
}

// MARK: - Owner-Only Developer Tools Sub-Screen (#17021, #12288, #11920)

/// Dedicated sub-screen pushed from the bottom of Preferences so internal grouping
/// machinery and source-breadth switches never appear on the main reader-facing Profile /
/// Preferences screen. Double-gated on `GroupingMachineryGate12288.isOwnerUser` and
/// backed by the exact existing `GroupingMachineryGate12288` / `DevSourcesOverlay11920`
/// persistence so existing saved values are preserved with zero resets.
struct DeveloperToolsView17021: View {
    @EnvironmentObject private var authManager: AuthManager
    @Environment(\.dynamicTypeSize) private var dynamicTypeSize
    @State private var groupingMachineryEnabled = false
    @State private var devSourcesOverlayEnabled = false

    var body: some View {
        Group {
            if GroupingMachineryGate12288.isOwnerUser(authManager.user) {
                ScrollView {
                    VStack(spacing: 16) {
                        VStack(alignment: .leading, spacing: 10) {
                            Text("Internal display switches")
                                .font(.footnote.weight(.semibold))
                                .foregroundStyle(DS.textSecondaryReadable)
                                .textCase(.uppercase)
                                .padding(.horizontal, 4)

                            VStack(spacing: 12) {
                                switchRow(
                                    title: "Grouping machinery preview",
                                    subtitle: "Show proposed machinery groupings on Discover (default off)",
                                    iconName: "rectangle.grid.2x2.fill",
                                    isOn: Binding(
                                        get: { groupingMachineryEnabled },
                                        set: { enabled in
                                            groupingMachineryEnabled = enabled
                                            GroupingMachineryGate12288.setSwitchEnabled(enabled, for: authManager.user)
                                        }
                                    ),
                                    accessibilityIdentifier: "preferences.ownerGroupingMachineryToggle"
                                )

                                Divider()

                                switchRow(
                                    title: "Source breadth overlay",
                                    subtitle: "Show source counts and weights in the source sheet (default off)",
                                    iconName: "info.circle",
                                    isOn: Binding(
                                        get: { devSourcesOverlayEnabled },
                                        set: { enabled in
                                            devSourcesOverlayEnabled = enabled
                                            DevSourcesOverlay11920.setSwitchEnabled(enabled, for: authManager.user)
                                        }
                                    ),
                                    accessibilityIdentifier: "preferences.ownerDevSourcesOverlayToggle11920"
                                )
                            }
                            .padding(.horizontal, 16)
                            .padding(.vertical, 14)
                            .background(Color.cardBackground)
                            .clipShape(RoundedRectangle(cornerRadius: 14))
                            .overlay(RoundedRectangle(cornerRadius: 14).stroke(Color.barTrack.opacity(0.4), lineWidth: 0.5))
                            .shadow(color: .black.opacity(0.03), radius: 4, x: 0, y: 2)
                        }
                        .padding(.horizontal)

                        #if DEBUG
                        VStack(alignment: .leading, spacing: 10) {
                            Text("Diagnostics")
                                .font(.footnote.weight(.semibold))
                                .foregroundStyle(DS.textSecondaryReadable)
                                .textCase(.uppercase)
                                .padding(.horizontal, 4)

                            Button {
                                fatalError("Crashlytics test crash")
                            } label: {
                                HStack(spacing: 10) {
                                    Image(systemName: "ant.circle.fill")
                                        .font(.system(size: 20))
                                        .foregroundStyle(.orange)
                                        .accessibilityHidden(true)
                                    VStack(alignment: .leading, spacing: 2) {
                                        Text("Test Crash")
                                            .font(.subheadline)
                                            .fontWeight(.medium)
                                            .foregroundStyle(.primary)
                                            .fixedSize(horizontal: false, vertical: true)
                                        Text("Trigger a test crash for Crashlytics")
                                            .font(.caption2)
                                            .foregroundStyle(DS.textSecondaryReadable)
                                            .fixedSize(horizontal: false, vertical: true)
                                    }
                                    Spacer(minLength: 8)
                                    Image(systemName: "chevron.right")
                                        .font(.system(size: 12, weight: .semibold))
                                        .foregroundStyle(DS.textSecondaryReadable)
                                        .accessibilityHidden(true)
                                }
                                .padding(.horizontal, 16)
                                .padding(.vertical, 14)
                                .background(Color.cardBackground)
                                .clipShape(RoundedRectangle(cornerRadius: 14))
                                .overlay(RoundedRectangle(cornerRadius: 14).stroke(Color.orange.opacity(0.2), lineWidth: 0.5))
                                .shadow(color: .black.opacity(0.03), radius: 4, x: 0, y: 2)
                            }
                            .buttonStyle(.plain)
                        }
                        .padding(.horizontal)
                        #endif
                    }
                    .padding(.vertical)
                    .frame(maxWidth: PreferencesView.readableDetailMaxWidth)
                    .frame(maxWidth: .infinity)
                }
                .background(Color.groupedBackground)
                .onAppear { syncSwitchesFromAuthority() }
                .onChange(of: authManager.user?.id) { _, _ in syncSwitchesFromAuthority() }
            } else {
                Color.groupedBackground
                    .ignoresSafeArea()
            }
        }
        .navigationTitle("Developer Tools")
        #if os(iOS)
        .navigationBarTitleDisplayMode(.inline)
        #endif
    }

    private func syncSwitchesFromAuthority() {
        groupingMachineryEnabled = GroupingMachineryGate12288.isSwitchEnabled(for: authManager.user)
        devSourcesOverlayEnabled = DevSourcesOverlay11920.isSwitchEnabled(for: authManager.user)
    }

    @ViewBuilder
    private func switchRow(
        title: String,
        subtitle: String,
        iconName: String,
        isOn: Binding<Bool>,
        accessibilityIdentifier: String
    ) -> some View {
        if dynamicTypeSize.isAccessibilitySize {
            let switchControl = Toggle(title, isOn: isOn)
                .labelsHidden()
                .toggleStyle(.switch)
                .tint(Color.accentColor)
                .accessibilityLabel(title)
                .accessibilityIdentifier(accessibilityIdentifier)
            VStack(alignment: .leading, spacing: 6) {
                ViewThatFits(in: .horizontal) {
                    HStack(alignment: .center, spacing: 10) {
                        Text(title)
                            .font(.subheadline)
                            .fontWeight(.medium)
                            .foregroundStyle(.primary)
                            .fixedSize(horizontal: true, vertical: false)
                        Spacer(minLength: 8)
                        switchControl
                    }
                    VStack(alignment: .leading, spacing: 6) {
                        Text(title)
                            .font(.subheadline)
                            .fontWeight(.medium)
                            .foregroundStyle(.primary)
                            .fixedSize(horizontal: false, vertical: true)
                        HStack {
                            Spacer(minLength: 0)
                            switchControl
                        }
                    }
                }
                Text(subtitle)
                    .font(.caption2)
                    .foregroundStyle(DS.textSecondaryReadable)
                    .fixedSize(horizontal: false, vertical: true)
            }
        } else {
            Toggle(isOn: isOn) {
                HStack(spacing: 10) {
                    Image(systemName: iconName)
                        .font(.system(size: 18))
                        .foregroundStyle(.secondary)
                        .accessibilityHidden(true)
                    VStack(alignment: .leading, spacing: 2) {
                        Text(title)
                            .font(.subheadline)
                            .fontWeight(.medium)
                            .foregroundStyle(.primary)
                            .fixedSize(horizontal: false, vertical: true)
                        Text(subtitle)
                            .font(.caption2)
                            .foregroundStyle(DS.textSecondaryReadable)
                            .fixedSize(horizontal: false, vertical: true)
                    }
                }
            }
            .toggleStyle(.switch)
            .tint(Color.accentColor)
            .accessibilityIdentifier(accessibilityIdentifier)
        }
    }
}
