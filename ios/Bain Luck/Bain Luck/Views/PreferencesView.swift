import Combine
import SwiftUI
import UserNotifications

// MARK: - Affinity row layout metrics

/// The geometry of one Settings → Your Interests row, named in one place so the
/// guard test measures the row the view actually draws (#6681).
///
/// These were literals scattered through `affinityCard`, which is why nothing
/// could tell that the name label had only ~100pt to live in on the device the
/// defect was filed from. A test that re-declared them would drift from the
/// view on the first padding change and then pass forever; sharing them is what
/// makes `SettingsInterestTileNamesAreReadable6681Tests` a real check.
///
/// Not a full model of SwiftUI layout — the row is
/// `[emoji | name] Spacer() [four capsules]` inside two levels of horizontal
/// padding, and only the name is compressible. Validated against a photograph:
/// at 402pt these numbers predict exactly the three names that truncate on the
/// device, and no others.
enum AffinityRowMetrics {
    /// `VStack(spacing: 6) { … }.padding(.horizontal)` around the rows.
    /// SwiftUI's default horizontal padding is 16pt on iPhone.
    static let gridHorizontalPadding: CGFloat = 16
    /// The card's own inset, inside the grid padding.
    static let cardHorizontalPadding: CGFloat = 14
    /// `HStack(spacing:)` holding [name group, Spacer, capsules] — two gaps.
    static let rowSpacing: CGFloat = 10
    static let emojiWidth: CGFloat = 28
    static let emojiNameSpacing: CGFloat = 8
    /// Gaps between the four capsules — three of them.
    static let capsuleSpacing: CGFloat = 5
    /// Applied to each side of every capsule label.
    static let capsuleHorizontalPadding: CGFloat = 10
    static let capsuleFontSize: CGFloat = 11

    /// How far the tile name may shrink before it truncates instead.
    ///
    /// 0.65 and not the 0.85 first proposed on #6681. Measured against the real
    /// font at the three widths that matter, the scale each name NEEDS is:
    ///
    ///   | name               | 375pt | 393pt | 402pt |
    ///   |--------------------|-------|-------|-------|
    ///   | College Football   | 0.632 | 0.788 | 0.866 |
    ///   | College Basketball | 0.553 | 0.689 | 0.757 |
    ///   | Entertainment      | 0.718 | 0.894 | 0.983 |
    ///
    /// A floor of 0.85 clears College Football and Entertainment but leaves
    /// College Basketball truncated on every phone — the longest name, and the
    /// one whose neighbour two rows up shares its first eight characters. 0.65
    /// clears all three at 393pt and above with margin. 375pt (SE 3rd gen,
    /// 13 mini) keeps a named residual; see the guard test.
    static let nameMinimumScaleFactor: CGFloat = 0.65

    /// Width left for the name on a screen `width` points across, with the
    /// capsule block measured by the caller (it depends on the font).
    static func nameBudget(screenWidth: CGFloat, capsuleBlockWidth: CGFloat) -> CGFloat {
        screenWidth
            - 2 * gridHorizontalPadding
            - 2 * cardHorizontalPadding
            - emojiWidth
            - emojiNameSpacing
            - 2 * rowSpacing
            - capsuleBlockWidth
    }
}

// MARK: - Affinity button colors

private let affinityColor: [AffinityLevel: Color] = [
    .loveIt: Color(red: 0.16, green: 0.65, blue: 0.32),    // green
    .bigMoments: Color(red: 0.20, green: 0.45, blue: 0.90), // blue
    .ifWild: Color(red: 0.92, green: 0.55, blue: 0.15),     // orange
    .nah: Color(red: 0.55, green: 0.55, blue: 0.58),        // gray
]

// MARK: - Relation type display

private let relationEmoji: [String: String] = [
    "follow": "\u{2764}\u{FE0F}",      // heart
    "local": "\u{1F3E0}",              // house
    "alma_mater": "\u{1F393}",         // grad cap
    "rival": "\u{1F525}",              // fire
]

private let relationLabel: [String: String] = [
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
    @Environment(\.dismiss) private var dismiss
    @Environment(\.followManager295A) private var followManager
    @Environment(\.horizontalSizeClass) private var sizeClass
    @Environment(\.dynamicTypeSize) private var dynamicTypeSize
    @Environment(\.scenePhase) private var scenePhase
    @Environment(\.accessibilityReduceMotion) private var accessibilityReduceMotion
    @ScaledMetric(relativeTo: .subheadline) private var interestNameSizeAX: CGFloat = 15
    @ScaledMetric(relativeTo: .caption2) private var capsuleFontSizeAX: CGFloat = 11
    @State private var interestsRowWidth: CGFloat = 0

    init() {
        _viewModel = StateObject(wrappedValue: PreferencesViewModel())
    }

    #if DEBUG
    init(loadedPrefsForTest: PreferencesResponse) {
        _viewModel = StateObject(wrappedValue: PreferencesViewModel(loadedPrefs: loadedPrefsForTest))
    }

    init(gameAlertsEnabledForTest: Bool, notificationAuthStatusForTest: UNAuthorizationStatus) {
        _viewModel = StateObject(wrappedValue: PreferencesViewModel())
        _gameAlertsEnabled = State(initialValue: gameAlertsEnabledForTest)
        _notificationAuthStatus = State(initialValue: notificationAuthStatusForTest)
        _pinGameAlertsStateForTest = State(initialValue: true)
    }

    #if os(iOS)
    init(appIconSwitcherForTest: AppIconSwitcher423A) {
        _viewModel = StateObject(wrappedValue: PreferencesViewModel())
        _appIconSwitcher = State(initialValue: appIconSwitcherForTest)
        _selectedAppIconChoice = State(initialValue: appIconSwitcherForTest.activeChoice)
    }
    #endif
    #endif
    @State private var activeOnboardingSheet: PreferencesOnboardingDestination14217? = nil
    @State private var showDeleteConfirmation = false
    @State private var isDeletingAccount = false
    /// Set when deletion SUCCEEDS. The reader is told in words that the
    /// account is gone before this screen goes away — a silent dismiss is
    /// indistinguishable from a tap that did nothing, and App Review has to be
    /// able to see the flow complete (#678).
    @State private var showDeletionComplete = false
    /// Set when deletion FAILS. Nil means no failure to report. This used to
    /// be swallowed: the catch reset the spinner and said nothing, so a
    /// server-side failure looked exactly like a successful no-op.
    @State private var deletionErrorMessage: String?
    /// Mirrors `TelemetryConsent` so the toggle re-renders on change. The
    /// authority remains the source of truth — this is a view cache, seeded in
    /// `onAppear`, never the thing that decides.
    @State private var analyticsConsentGranted = TelemetryConsent.shared.isGranted
    @State private var telemetryPersistence = TelemetryConsent.shared.persistence
    @State private var groupingMachineryEnabled = false
    @State private var gameAlertsEnabled = GameAlertsPreference13083.shared.isEnabled
    @State private var notificationAuthStatus: UNAuthorizationStatus = .notDetermined
    #if DEBUG
    @State private var pinGameAlertsStateForTest = false
    #endif
    @State private var devSourcesOverlayEnabled = false
    #if os(iOS)
    @State private var appIconSwitcher = AppIconSwitcher423A.live
    @State private var selectedAppIconChoice = AppIconSwitcher423A.live.activeChoice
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
                notificationAuthStatus = await NotificationManager.shared.notificationAuthorizationStatus()
            }
            #else
            gameAlertsEnabled = GameAlertsPreference13083.shared.isEnabled
            notificationAuthStatus = await NotificationManager.shared.notificationAuthorizationStatus()
            #endif
            if authManager.isAuthenticated {
                await viewModel.load()
                if let favorites = viewModel.prefs?.favorites {
                    followManager.mergeServerFavorites(favorites)
                }
            }
            AnalyticsService.trackScreen(name: "preferences", type: "preferences")
        }
        .onChange(of: scenePhase) { _, phase in
            guard phase == .active else { return }
            #if DEBUG
            guard !pinGameAlertsStateForTest else { return }
            #endif
            Task {
                notificationAuthStatus = await NotificationManager.shared.notificationAuthorizationStatus()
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
            switch destination {
            case .checklist:
                OnboardingView(entryPoint: "preferences")
                    .environmentObject(authManager)
            case .follow:
                FirstRunChecklistRootView364A(
                    initialStep: .follow,
                    standaloneStep: true,
                    entryPoint: "preferences"
                )
                .environmentObject(authManager)
            }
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
                        entryPoint: "preferences"
                    )
                }
            }
            .environmentObject(authManager)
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
        // Both alerts hang off the whole screen, not off the Delete Account
        // button: deleting flips `isAuthenticated`, which removes that button
        // from the hierarchy, and an alert attached to it would go with it.
        .alert("Account Deleted", isPresented: $showDeletionComplete) {
            Button("OK") { dismiss() }
        } message: {
            Text("Your account and all associated data have been permanently deleted.")
        }
        .alert(
            "Couldn't Delete Account",
            isPresented: Binding(
                get: { deletionErrorMessage != nil },
                set: { if !$0 { deletionErrorMessage = nil } }
            )
        ) {
            Button("OK", role: .cancel) { deletionErrorMessage = nil }
        } message: {
            Text(deletionErrorMessage ?? "")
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
        ScrollView {
            VStack(spacing: 24) {
                if authManager.isAuthenticated || viewModel.prefs != nil {
                    accountHero
                    ownerGroupingMachinerySection
                    teamsSection
                    interestsSection
                }
                notificationsSection
                #if os(iOS)
                appIconSection
                #endif
                privacySection
                if authManager.isAuthenticated || viewModel.prefs != nil {
                    actionsSection
                }
            }
            .padding(.vertical)
            .frame(maxWidth: Self.readableDetailMaxWidth)
            .frame(maxWidth: .infinity)
        }
        .background(Color.groupedBackground)
        .onAppear {
            // Re-read the authority: it can have changed since this view was
            // constructed (the first-run prompt, or a previous visit).
            analyticsConsentGranted = TelemetryConsent.shared.isGranted
            telemetryPersistence = TelemetryConsent.shared.persistence
            groupingMachineryEnabled = GroupingMachineryGate12288.isSwitchEnabled(for: authManager.user)
            devSourcesOverlayEnabled = DevSourcesOverlay11920.isSwitchEnabled(for: authManager.user)
            #if os(iOS)
            selectedAppIconChoice = appIconSwitcher.activeChoice
            #endif
        }
        .onChange(of: scenePhase) { _, phase in
            #if os(iOS)
            if phase == .active {
                selectedAppIconChoice = appIconSwitcher.activeChoice
            }
            #endif
        }
        .onChange(of: authManager.user?.id) { _, _ in
            groupingMachineryEnabled = GroupingMachineryGate12288.isSwitchEnabled(for: authManager.user)
            devSourcesOverlayEnabled = DevSourcesOverlay11920.isSwitchEnabled(for: authManager.user)
        }
    }

    // MARK: - Account Hero

    private var accountHero: some View {
        VStack(spacing: 16) {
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
                        .stroke(Color.white, lineWidth: 3)
                )
                .shadow(color: .black.opacity(0.12), radius: 8, x: 0, y: 4)
            } else {
                accountInitialCircle(size: 72)
                    .overlay(
                        Circle()
                            .stroke(Color.white, lineWidth: 3)
                    )
                    .shadow(color: .black.opacity(0.12), radius: 8, x: 0, y: 4)
            }

            // Name & email
            VStack(spacing: 4) {
                if let name = authManager.user?.displayName {
                    Text(name)
                        .font(.title3)
                        .fontWeight(.bold)
                }
                if let email = authManager.user?.email {
                    Text(email)
                        .font(.caption)
                        .foregroundStyle(.secondary)
                }
            }

            // Stats row
            HStack(spacing: 20) {
                statBadge(
                    icon: "heart.fill",
                    value: "\(viewModel.followTeams.count + viewModel.localTeams.count + viewModel.almaMaterTeams.count + viewModel.rivalTeams.count)",
                    label: "Teams"
                )
                statBadge(
                    icon: "sparkles",
                    value: "\(viewModel.sportAffinities.filter { $0.value > 0 }.count)",
                    label: "Interests"
                )
                if viewModel.prefs?.homeLocation != nil {
                    statBadge(
                        icon: "location.fill",
                        value: viewModel.prefs?.homeLocation ?? "",
                        label: "Location"
                    )
                }
            }
        }
        .padding(.vertical, 20)
        .padding(.horizontal, 16)
        .frame(maxWidth: .infinity)
        .background(
            LinearGradient(
                colors: [
                    Color.accentColor.opacity(0.08),
                    Color.accentColor.opacity(0.03),
                    Color.clear
                ],
                startPoint: .top,
                endPoint: .bottom
            )
        )
        .clipShape(RoundedRectangle(cornerRadius: 18))
        .overlay(
            RoundedRectangle(cornerRadius: 18)
                .stroke(Color.accentColor.opacity(0.12), lineWidth: 0.5)
        )
        .shadow(color: .black.opacity(0.04), radius: 8, x: 0, y: 4)
        .padding(.horizontal)
    }

    private func statBadge(icon: String, value: String, label: String) -> some View {
        VStack(spacing: 4) {
            HStack(spacing: 4) {
                Image(systemName: icon)
                    .font(.system(size: 10, weight: .bold))
                    .foregroundStyle(Color.accentColor)
                Text(value)
                    .font(.system(size: 14, weight: .bold, design: .rounded))
                    .monospacedDigit()
            }
            Text(label)
                .font(.system(size: 10, weight: .medium))
                .foregroundStyle(.tertiary)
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
                count: viewModel.followTeams.count + viewModel.localTeams.count + viewModel.almaMaterTeams.count + viewModel.rivalTeams.count
            )

            if !viewModel.hasAnyTeams {
                emptyTeamsCard
            } else {
                VStack(spacing: 10) {
                    teamGroupCard(type: "follow", items: viewModel.followTeams)
                    teamGroupCard(type: "local", items: viewModel.localTeams)
                    teamGroupCard(type: "alma_mater", items: viewModel.almaMaterTeams)
                    teamGroupCard(type: "rival", items: viewModel.rivalTeams)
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
                    .fixedSize(horizontal: false, vertical: true)
                    .padding(.horizontal, 20)
                    .padding(.vertical, 10)
                    .background(Color.accentColor, in: Capsule())
            }
        }
        .frame(maxWidth: .infinity)
        .padding(.vertical, 24)
        .background(Color.cardBackground)
        .clipShape(RoundedRectangle(cornerRadius: 16))
        .overlay(RoundedRectangle(cornerRadius: 16).stroke(Color.barTrack.opacity(0.5), lineWidth: 0.5))
        .shadow(color: .black.opacity(0.04), radius: 6, x: 0, y: 3)
        .padding(.horizontal)
    }

    @ViewBuilder
    private func teamGroupCard(type: String, items: [FavoriteItem]) -> some View {
        if !items.isEmpty {
            VStack(alignment: .leading, spacing: 8) {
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

                ForEach(items) { item in
                    teamCard(item)
                }
            }
        }
    }

    private func teamCard(_ item: FavoriteItem) -> some View {
        HStack(spacing: 12) {
            TeamLogoView(
                url: item.logoUrl,
                teamName: item.teamName,
                color: .accentColor,
                size: 36
            )

            VStack(alignment: .leading, spacing: 2) {
                Text(item.teamName)
                    .font(.subheadline)
                    .fontWeight(.medium)
                    .lineLimit(1)

                if let sport = item.sportKey {
                    Text(sportDisplayName(for: sport))
                        .font(.caption2)
                        .foregroundStyle(.secondary)
                        .lineLimit(1)
                }
            }

            Spacer()

            Button(role: .destructive) {
                ReduceMotionSupport.withMotion(.easeInOut(duration: 0.25), reduceMotion: accessibilityReduceMotion) {
                    viewModel.removeFavorite(teamId: item.teamId, relationType: item.relationType)
                }
            } label: {
                Image(systemName: "xmark.circle.fill")
                    .foregroundStyle(.secondary.opacity(0.5))
                    .font(.system(size: 18))
            }
            .buttonStyle(.plain)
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

    private var interestsSection: some View {
        VStack(alignment: .leading, spacing: 12) {
            sectionHeader(
                emoji: "\u{2728}", // sparkles
                title: "Your Interests",
                count: viewModel.sportAffinities.filter { $0.value > 0 }.count
            )

            Text("More or less of a whole category")
                .font(.caption)
                .foregroundStyle(.secondary)
                .fixedSize(horizontal: false, vertical: true)
                .padding(.horizontal)

            // Legend
            HStack(spacing: 8) {
                ForEach(AffinityLevel.allCases, id: \.rawValue) { level in
                    legendChip(level)
                }
                Spacer()
            }
            .padding(.horizontal)

            // Sports
            VStack(spacing: 6) {
                ForEach(OnboardingSportsData.sports) { item in
                    affinityCard(item: item)
                }
            }
            .onGeometryChange(for: CGFloat.self) { $0.size.width } action: { w in
                if w > 0 { interestsRowWidth = w }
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
            .onGeometryChange(for: CGFloat.self) { $0.size.width } action: { w in
                if w > 0 { interestsRowWidth = w }
            }
            .padding(.horizontal)
        }
    }

    private func legendChip(_ level: AffinityLevel) -> some View {
        let color = affinityColor[level] ?? .gray
        return HStack(spacing: 4) {
            Circle()
                .fill(color)
                .frame(width: 6, height: 6)
            Text(level.shortLabel)
                .font(.system(size: 10, weight: .medium))
                .foregroundStyle(.secondary)
        }
    }

    private func affinityCard(item: SportItem) -> some View {
        let currentLevel = viewModel.affinityLevel(for: item.key)
        let isActive = currentLevel != .nah
        let activeColor = affinityColor[currentLevel] ?? .gray
        let isAX = dynamicTypeSize.isAccessibilitySize
        // #6681 + #13832: keep the 1-line AffinityRowMetrics layout first (and
        // active at 390pt+ where the row width >= 345pt) so the #6681 guard and
        // 402pt width arithmetic hold unchanged, while stacking cleanly below 345pt
        // (e.g. 320pt) and at accessibility sizes so long names never break mid-word.
        let stackVertical = isAX || (interestsRowWidth > 0 && interestsRowWidth < 345)

        return Group {
            if !stackVertical {
                HStack(spacing: AffinityRowMetrics.rowSpacing) {
                    // Emoji + name
                    HStack(spacing: AffinityRowMetrics.emojiNameSpacing) {
                        Text(item.emoji)
                            .font(.title3)
                            .frame(width: AffinityRowMetrics.emojiWidth)

                        // #6681 — the four capsules are `.fixedSize()` and the Spacer
                        // absorbs nothing, so the name is the only thing in this row
                        // that can give, and three of the 22 gave: "College Foo…",
                        // "College Basketball", "Entertainm…". The name is also the
                        // ONLY thing telling one row from the next — every row's
                        // capsules read Love/Big/Wild/Nah — so a truncated name is a
                        // row a reader cannot identify.
                        //
                        // A floor, not a size: `minimumScaleFactor` shrinks only the
                        // labels that would otherwise truncate, so 19 of 22 are
                        // untouched. Wrapping to two lines was the alternative and was
                        // weighed — it keeps full size but makes 3 of 22 rows taller,
                        // and the ragged rhythm costs more scanning than a slightly
                        // smaller label on three rows.
                        Text(item.name)
                            .font(.subheadline)
                            .fontWeight(isActive ? .semibold : .regular)
                            .foregroundStyle(isActive ? .primary : .secondary)
                            .lineLimit(2)
                            .allowsTightening(true)
                            .minimumScaleFactor(AffinityRowMetrics.nameMinimumScaleFactor)
                            .fixedSize(horizontal: false, vertical: true)
                    }

                    Spacer()

                    // Affinity capsules
                    affinityCapsulesRow(
                        itemKey: item.key,
                        currentLevel: currentLevel,
                        isAccessibility: false
                    )
                }
            } else {
                VStack(alignment: .leading, spacing: 10) {
                    HStack(alignment: .firstTextBaseline, spacing: AffinityRowMetrics.emojiNameSpacing) {
                        Text(item.emoji)
                            .font(.system(size: min(interestNameSizeAX * 1.15, 28)))
                            .frame(minWidth: AffinityRowMetrics.emojiWidth)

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
            }
        }
        .padding(.horizontal, AffinityRowMetrics.cardHorizontalPadding)
        .padding(.vertical, 10)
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
                    Text(level.shortLabel)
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

            NavigationLink {
                AboutBainLuckView212A()
            } label: {
                HStack(spacing: 10) {
                    Image(systemName: "questionmark.circle.fill")
                        .font(.system(size: 20))
                        .foregroundStyle(.secondary)
                    VStack(alignment: .leading, spacing: 2) {
                        Text("What a percentage means")
                            .font(.subheadline)
                            .fontWeight(.medium)
                            .foregroundStyle(.primary)
                        Text("How to read 64%, and why upsets happen")
                            .font(.caption2)
                            .foregroundStyle(.tertiary)
                    }
                    Spacer()
                    Image(systemName: "chevron.right")
                        .font(.system(size: 12, weight: .semibold))
                        .foregroundStyle(.tertiary)
                }
                .padding(.horizontal, 16)
                .padding(.vertical, 14)
                .background(Color.cardBackground)
                .clipShape(RoundedRectangle(cornerRadius: 14))
                .overlay(RoundedRectangle(cornerRadius: 14).stroke(Color.barTrack.opacity(0.4), lineWidth: 0.5))
                .shadow(color: .black.opacity(0.03), radius: 4, x: 0, y: 2)
            }
            .buttonStyle(.plain)

            if authManager.isAdmin {
                NavigationLink {
                    DiscoverLabelingView()
                } label: {
                    HStack(spacing: 10) {
                        Image(systemName: "tag.circle.fill")
                            .font(.system(size: 20))
                            .foregroundStyle(Color.accentColor)
                        VStack(alignment: .leading, spacing: 2) {
                            Text("Discover Labeling")
                                .font(.subheadline)
                                .fontWeight(.medium)
                                .foregroundStyle(.primary)
                            Text("Admin-gated review of Discover debug cards")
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
                    .overlay(RoundedRectangle(cornerRadius: 14).stroke(Color.accentColor.opacity(0.12), lineWidth: 0.5))
                    .shadow(color: .black.opacity(0.03), radius: 4, x: 0, y: 2)
                }
                .buttonStyle(.plain)
            }

            #if DEBUG
            Button {
                fatalError("Crashlytics test crash")
            } label: {
                HStack(spacing: 10) {
                    Image(systemName: "ant.circle.fill")
                        .font(.system(size: 20))
                        .foregroundStyle(.orange)
                    VStack(alignment: .leading, spacing: 2) {
                        Text("Test Crash")
                            .font(.subheadline)
                            .fontWeight(.medium)
                            .foregroundStyle(.primary)
                        Text("Trigger a test crash for Crashlytics")
                            .font(.caption2)
                            .foregroundStyle(.tertiary)
                    }
                    Spacer()
                    Image(systemName: "chevron.right")
                        .font(.system(size: 12, weight: .semibold))
                        .foregroundStyle(.tertiary)
                }
                .padding(.horizontal, 16)
                .padding(.vertical, 14)
                .background(Color.cardBackground)
                .clipShape(RoundedRectangle(cornerRadius: 14))
                .overlay(RoundedRectangle(cornerRadius: 14).stroke(Color.orange.opacity(0.12), lineWidth: 0.5))
                .shadow(color: .black.opacity(0.03), radius: 4, x: 0, y: 2)
            }
            .buttonStyle(.plain)
            #endif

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
                    if isDeletingAccount {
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
            .disabled(isDeletingAccount)
            .confirmationDialog(
                "Delete Account",
                isPresented: $showDeleteConfirmation,
                titleVisibility: .visible
            ) {
                Button("Delete Account", role: .destructive) {
                    isDeletingAccount = true
                    deletionErrorMessage = nil
                    Task {
                        do {
                            try await authManager.deleteAccount()
                            isDeletingAccount = false
                            showDeletionComplete = true
                        } catch {
                            isDeletingAccount = false
                            deletionErrorMessage = Self.deletionFailureMessage(for: error)
                        }
                    }
                }
                Button("Cancel", role: .cancel) {}
            } message: {
                Text("This will permanently delete your account and all your data including predictions, favorites, and preferences. This action cannot be undone.")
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
            AppIconPickerView423A(switcher: appIconSwitcher) { choice in
                selectedAppIconChoice = choice
            }
        } label: {
            Group {
                if dynamicTypeSize.isAccessibilitySize {
                    VStack(alignment: .leading, spacing: 8) {
                        HStack {
                            AppIconPreviewBadge423A(choice: selectedAppIconChoice, size: 36)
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
                            Text(selectedAppIconChoice.displayName)
                                .font(.caption2)
                                .foregroundStyle(DS.textSecondaryReadable)
                                .fixedSize(horizontal: false, vertical: true)
                        }
                    }
                } else {
                    HStack(spacing: 12) {
                        AppIconPreviewBadge423A(choice: selectedAppIconChoice, size: 32)
                        VStack(alignment: .leading, spacing: 2) {
                            Text("App icon")
                                .font(.subheadline)
                                .fontWeight(.medium)
                                .foregroundStyle(.primary)
                                .fixedSize(horizontal: false, vertical: true)
                            Text(selectedAppIconChoice.displayName)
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
        .accessibilityValue(selectedAppIconChoice.displayName)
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
                                notificationAuthStatus = await GameAlertsPreference13083.shared.optInAndRequestPermission()
                            }
                        } else {
                            GameAlertsPreference13083.shared.setEnabled(false)
                        }
                    }
                ),
                accessibilityIdentifier: "preferences.gameAlertsToggle"
            )

            if gameAlertsEnabled && notificationAuthStatus == .denied {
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

    // MARK: - Owner-Only Grouping Machinery Preview (#12288)

    /// Shown ONLY to the owner account (`id == 364`), default `off`.
    /// Non-owner and signed-out accounts never see this section or toggle.
    @ViewBuilder
    private var ownerGroupingMachinerySection: some View {
        if GroupingMachineryGate12288.isOwnerUser(authManager.user) {
            VStack(spacing: 10) {
                sectionHeader(emoji: "\u{1F9EA}", title: "Owner Preview", count: nil)
                Toggle(isOn: Binding(
                    get: { groupingMachineryEnabled },
                    set: { enabled in
                        groupingMachineryEnabled = enabled
                        GroupingMachineryGate12288.setSwitchEnabled(enabled, for: authManager.user)
                    }
                )) {
                    HStack(spacing: 10) {
                        Image(systemName: "rectangle.grid.2x2.fill")
                            .font(.system(size: 20))
                            .foregroundStyle(.secondary)
                        VStack(alignment: .leading, spacing: 2) {
                            Text("Grouping machinery preview")
                                .font(.subheadline)
                                .fontWeight(.medium)
                                .foregroundStyle(.primary)
                                .fixedSize(horizontal: false, vertical: true)
                            Text("Show the 5 machinery-built groupings on Discover (private owner switch, default off)")
                                .font(.caption2)
                                .foregroundStyle(Color.secondary.opacity(0.75))
                                .fixedSize(horizontal: false, vertical: true)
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
                .padding(.horizontal)
                .accessibilityIdentifier("preferences.ownerGroupingMachineryToggle")

                Toggle(isOn: Binding(
                    get: { devSourcesOverlayEnabled },
                    set: { enabled in
                        devSourcesOverlayEnabled = enabled
                        DevSourcesOverlay11920.setSwitchEnabled(enabled, for: authManager.user)
                    }
                )) {
                    HStack(spacing: 10) {
                        Image(systemName: "info.circle")
                            .font(.system(size: 20))
                            .foregroundStyle(.secondary)
                        VStack(alignment: .leading, spacing: 2) {
                            Text("Source breadth overlay")
                                .font(.subheadline)
                                .fontWeight(.medium)
                                .foregroundStyle(.primary)
                                .fixedSize(horizontal: false, vertical: true)
                            Text("Show source counts and weights beside source marks (owner dev view, default off)")
                                .font(.caption2)
                                .foregroundStyle(Color.secondary.opacity(0.75))
                                .fixedSize(horizontal: false, vertical: true)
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
                .padding(.horizontal)
                .accessibilityIdentifier("preferences.ownerDevSourcesOverlayToggle11920")
            }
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
            watchDiagnosticsInfoRow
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

    private var watchDiagnosticsInfoRow: some View {
        HStack(spacing: 10) {
            Image(systemName: "applewatch")
                .font(.system(size: 20))
                .foregroundStyle(.secondary)
                .accessibilityHidden(true)
            VStack(alignment: .leading, spacing: 2) {
                Text("Apple Watch diagnostics")
                    .font(.subheadline)
                    .fontWeight(.medium)
                    .foregroundStyle(.primary)
                Text(
                    analyticsConsentGranted
                        ? "Requires Share Watch diagnostics on Watch (off by default on Watch)"
                        : "Off \u{2014} allow analytics above and turn on Diagnostics on your Watch to share Watch stats"
                )
                .font(.caption2)
                .foregroundStyle(DS.textSecondaryReadable)
                .fixedSize(horizontal: false, vertical: true)
            }
            Spacer(minLength: 0)
        }
        .padding(.horizontal, 16)
        .padding(.vertical, 12)
        .background(Color.cardBackground)
        .clipShape(RoundedRectangle(cornerRadius: 14))
        .overlay(RoundedRectangle(cornerRadius: 14).stroke(Color.barTrack.opacity(0.4), lineWidth: 0.5))
        .shadow(color: .black.opacity(0.03), radius: 4, x: 0, y: 2)
        .accessibilityIdentifier("preferences.watchDiagnosticsInfo")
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
        HStack {
            Text("\(emoji) \(title)")
                .font(.title3).fontWeight(.bold)
                .lineLimit(dynamicTypeSize.isAccessibilitySize ? 1 : nil)
                .minimumScaleFactor(dynamicTypeSize.isAccessibilitySize ? 0.68 : 1.0)
                .allowsTightening(true)
            Spacer()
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
            }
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
