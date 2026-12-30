import SwiftUI

// MARK: - Ruling 295: A — My Stuff Landing View (#11934)
//
// Strict section order:
// 1. Live now
// 2. Next for you
// 3. Moved since your last visit
// 4. From Discover (2–3 cards + link to all of Discover)
//
// Zero model-written text in 1.0.8.

/// Said wherever the teams' futures could not load. Teams are followed, never "saved" (#14724).
nonisolated enum MyStuffTeamFuturesCopy14724 {
    static let teamsStillHere = "Your teams are still here. This part didn't load."
}

/// #13770 part 2: Keep My Stuff rows readable on iPad without stretching full screen width.
nonisolated enum MyStuffLandingLayout13770 {
    static let singleColumnMaxWidth: CGFloat = 560
    static let multiColumnMaxWidth: CGFloat = 880
    static let cardSpacing: CGFloat = 12
    static let twoColumnMinimumWidth: CGFloat = 700

    static func columnCount(
        availableWidth: CGFloat,
        itemCount: Int,
        isAccessibilitySize: Bool
    ) -> Int {
        guard !isAccessibilitySize,
              itemCount >= 2,
              availableWidth >= twoColumnMinimumWidth else {
            return 1
        }
        return 2
    }

    static func containerMaxWidth(
        availableWidth: CGFloat,
        hasMultiItemSection: Bool,
        isAccessibilitySize: Bool
    ) -> CGFloat {
        let cols = columnCount(
            availableWidth: availableWidth,
            itemCount: hasMultiItemSection ? 2 : 1,
            isAccessibilitySize: isAccessibilitySize
        )
        return cols >= 2 ? multiColumnMaxWidth : singleColumnMaxWidth
    }
}

private struct MyStuffGroupedRowKey15829: EnvironmentKey {
    static let defaultValue = false
}

extension EnvironmentValues {
    var myStuffGroupedRow15829: Bool {
        get { self[MyStuffGroupedRowKey15829.self] }
        set { self[MyStuffGroupedRowKey15829.self] = newValue }
    }
}

struct MyStuffLandingView295A: View {
    @ObservedObject var landingVM: MyStuffLandingViewModel295A
    @Binding var path: NavigationPath
    let onOpenDiscover: () -> Void
    let onManagePins: () -> Void
    let onRefresh: () async -> Void
    var onRetryTeamFutures: (() async -> Void)? = nil
    var showsEarnedSignIn212A: Bool = false
    var isWaitingForSessionOrFeed14107: Bool = false
    var isSigningIn212A: Bool = false
    var signInErrorMessage212A: String? = nil
    var onClearSignInError212A: (() -> Void)? = nil
    var onAppleSignIn212A: () -> Void = {}
    var onGoogleSignIn212A: () -> Void = {}
    var showsChecklistBanner364A: Bool = false
    var onOpenChecklistRow364A: (FirstRunChecklistRowID364A) -> Void = { _ in }
    var pinContent: SavedPinContentViewModel? = nil
    var signedInItemsForPins14337: [FeedItem] = []
    var onRetryPins14337: (() async -> Void)? = nil
    var onRemovePin14337: ((SavedPin) -> Void)? = nil
    var showsDailyLabeling14562: Bool = false
    var dailyLabelingRemainingCount14562: Int = 0
    var dailyLabelingStreak14562: Int = 0
    var dailyLabelingNextSetLabel14562: String? = nil

    @Environment(\.followManager295A) private var followManager
    @EnvironmentObject private var pinManager: PinManager
    @Environment(\.colorScheme) private var colorScheme

    static func disambiguatedChipLabel(
        for subject: FollowedSubject295A,
        in subjects: [FollowedSubject295A]
    ) -> String {
        let normalizedName = subject.name.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        let matchesCount = subjects.reduce(into: 0) { count, item in
            if item.name.trimmingCharacters(in: .whitespacesAndNewlines).lowercased() == normalizedName {
                count += 1
            }
        }
        guard matchesCount > 1 else { return subject.name }

        let tag: String? = {
            switch subject.kind {
            case .team:
                if let key = subject.sportKey?.trimmingCharacters(in: .whitespacesAndNewlines), !key.isEmpty {
                    let label = sportCategoryDisplayName(key)
                    if !label.isEmpty { return label }
                }
                return "Team"
            case .league:
                if let key = subject.sportKey?.trimmingCharacters(in: .whitespacesAndNewlines), !key.isEmpty {
                    let label = sportCategoryDisplayName(key)
                    if !label.isEmpty { return label }
                }
                return "League"
            case .set:
                switch subject.setKind ?? .container {
                case .golfTournament: return "Golf"
                case .tournament: return "Tournament"
                case .concept: return "Spotlight"
                case .container: return "Collection"
                }
            case .subject:
                if let cat = subject.affinityCategory?.trimmingCharacters(in: .whitespacesAndNewlines), !cat.isEmpty {
                    return cat.capitalized
                }
                return "Topic"
            }
        }()

        guard let tag, !tag.isEmpty else { return subject.name }
        if normalizedName.contains(tag.lowercased()) {
            return subject.name
        }
        return "\(subject.name) · \(tag)"
    }

    /// #13726: "Live now, 3 items", not a bare number with nothing to count.
    static func spokenSectionHeader13726(title: String, count: Int?) -> String {
        guard let count else { return title }
        return "\(title), \(count) \(count == 1 ? "item" : "items")"
    }

    var body: some View {
        MyStuffLandingBody295A(
            landingVM: landingVM,
            followManager: followManager,
            pinManager: pinManager,
            path: $path,
            onOpenDiscover: onOpenDiscover,
            onManagePins: onManagePins,
            onRefresh: onRefresh,
            onRetryTeamFutures: onRetryTeamFutures,
            showsEarnedSignIn212A: showsEarnedSignIn212A,
            isWaitingForSessionOrFeed14107: isWaitingForSessionOrFeed14107,
            isSigningIn212A: isSigningIn212A,
            signInErrorMessage212A: signInErrorMessage212A,
            onClearSignInError212A: onClearSignInError212A,
            onAppleSignIn212A: onAppleSignIn212A,
            onGoogleSignIn212A: onGoogleSignIn212A,
            showsChecklistBanner364A: showsChecklistBanner364A,
            onOpenChecklistRow364A: onOpenChecklistRow364A,
            pinContent: pinContent,
            signedInItemsForPins14337: signedInItemsForPins14337,
            onRetryPins14337: onRetryPins14337,
            onRemovePin14337: onRemovePin14337,
            showsDailyLabeling14562: showsDailyLabeling14562,
            dailyLabelingRemainingCount14562: dailyLabelingRemainingCount14562,
            dailyLabelingStreak14562: dailyLabelingStreak14562,
            dailyLabelingNextSetLabel14562: dailyLabelingNextSetLabel14562
        )
    }
}

private struct MyStuffLandingBody295A: View {
    @ObservedObject var landingVM: MyStuffLandingViewModel295A
    @ObservedObject var followManager: FollowManager295A
    @ObservedObject var pinManager: PinManager
    @Binding var path: NavigationPath
    let onOpenDiscover: () -> Void
    let onManagePins: () -> Void
    let onRefresh: () async -> Void
    let onRetryTeamFutures: (() async -> Void)?
    var showsEarnedSignIn212A: Bool = false
    var isWaitingForSessionOrFeed14107: Bool = false
    var isSigningIn212A: Bool = false
    var signInErrorMessage212A: String? = nil
    var onClearSignInError212A: (() -> Void)? = nil
    var onAppleSignIn212A: () -> Void = {}
    var onGoogleSignIn212A: () -> Void = {}
    var showsChecklistBanner364A: Bool = false
    var onOpenChecklistRow364A: (FirstRunChecklistRowID364A) -> Void = { _ in }
    var pinContent: SavedPinContentViewModel? = nil
    var signedInItemsForPins14337: [FeedItem] = []
    var onRetryPins14337: (() async -> Void)? = nil
    var onRemovePin14337: ((SavedPin) -> Void)? = nil
    var showsDailyLabeling14562: Bool = false
    var dailyLabelingRemainingCount14562: Int = 0
    var dailyLabelingStreak14562: Int = 0
    var dailyLabelingNextSetLabel14562: String? = nil

    @AppStorage(FirstRunStorageKeys212A.earnedSignInDismissedKey) private var earnedSignInDismissed = false
    @State private var measuredWidth: CGFloat = 0
    @Environment(\.firstRunChecklistStore364A) private var checklistStore
    @Environment(\.colorScheme) private var colorScheme
    @Environment(\.dynamicTypeSize) private var dynamicTypeSize
    @Environment(\.horizontalSizeClass) private var horizontalSizeClass

    private var effectiveCanvasWidth: CGFloat {
        if measuredWidth > 0 { return measuredWidth }
        return horizontalSizeClass == .regular ? 834 : 390
    }

    private var pinsConfirmed14460: Bool {
        pinManager.boundUserID == nil || pinManager.loadState != .loading
    }

    private var displayedPinnedPins: [SavedPin] {
        let base: [SavedPin]
        if landingVM.isPreloadedSnapshot {
            base = landingVM.committedPinnedPins ?? []
        } else {
            guard pinsConfirmed14460 else { return [] }
            let current = Set(pinManager.savedPins)
            if let committed = landingVM.committedPinnedPins {
                base = committed.filter { current.contains($0) }
            } else {
                base = pinManager.savedPins
            }
        }
        return SavedPinContent.dedupePins(base, content: pinContent?.content ?? [:])
    }

    private var stripPinnedCount: Int {
        landingVM.isPreloadedSnapshot ? pinManager.savedPins.count : displayedPinnedPins.count
    }

    private var hasAnyMultiItemSection: Bool {
        displayedPinnedPins.count >= 2
            || landingVM.liveEvents.count >= 2
            || (landingVM.nextEvents.count + landingVM.nextMarkets.count) >= 2
            || landingVM.movedEntries.count >= 2
            || landingVM.discoverItems.count >= 2
    }

    private var containerMaxWidth: CGFloat {
        MyStuffLandingLayout13770.containerMaxWidth(
            availableWidth: effectiveCanvasWidth,
            hasMultiItemSection: hasAnyMultiItemSection,
            isAccessibilitySize: dynamicTypeSize.isAccessibilitySize
        )
    }

    private var cardSurface: Color {
        colorScheme == .dark ? Color.cardBackground : DS.cardBg
    }

    private var cardBorder: Color {
        colorScheme == .dark ? HeadlineStyleTable199.cardBorderInk : DS.border
    }

    private var liveSectionTitle: String {
        EventState.liveSectionTitle(hasSuspended: false)
    }

    private var isShowingInitialLoadingPlaceholder: Bool {
        (landingVM.loading || isWaitingForSessionOrFeed14107)
            && landingVM.liveEvents.isEmpty
            && landingVM.nextEvents.isEmpty
            && landingVM.nextMarkets.isEmpty
            && landingVM.movedEntries.isEmpty
            && landingVM.discoverItems.isEmpty
    }

    private var showsLoadErrorBanner: Bool {
        landingVM.loadFailed && !landingVM.loading && !isWaitingForSessionOrFeed14107
    }

    private var showsTeamFuturesErrorBanner: Bool {
        !landingVM.loadFailed && landingVM.teamFuturesFailed && !landingVM.loading && !isWaitingForSessionOrFeed14107
    }

    @ScaledMetric(relativeTo: .caption) private var sectionIconSize12312: CGFloat = 11

    var body: some View {
        let checklistBinding = Binding<FirstRunChecklistState364A>(
            get: { checklistStore.state },
            set: { checklistStore.state = $0 }
        )
        ScrollView {
            LazyVStack(alignment: .leading, spacing: 20) {
                SiriProbabilityTip12315(horizontalPadding: 0)
                if showsChecklistBanner364A
                    && checklistStore.state.showsInMyStuff
                    && landingVM.sectionStabilityGuard.canDisplayAtNaturalPosition(.checklistBanner) {
                    MyStuffChecklistBanner364A(
                        state: checklistBinding,
                        onOpenRow: onOpenChecklistRow364A,
                        onDismiss: { checklistStore.dismissFromMyStuff() }
                    )
                }
                followingAndPinsStrip

                // 0. Pinned (reserved on frame 1 from on-device savedPins; fixed slot height -> 0 pt shift)
                if !displayedPinnedPins.isEmpty
                    && landingVM.sectionStabilityGuard.canDisplayAtNaturalPosition(.pinned) {
                    pinnedSectionBlock
                }

                if isShowingInitialLoadingPlaceholder {
                    reservedInitialLoadingPlaceholder
                }

                if showsLoadErrorBanner && landingVM.sectionStabilityGuard.canDisplayAtNaturalPosition(.loadErrorBanner) {
                    loadErrorBannerView
                }

                if showsTeamFuturesErrorBanner && landingVM.sectionStabilityGuard.canDisplayAtNaturalPosition(.teamFuturesBanner) {
                    teamFuturesErrorBannerView
                }

                // 1. Live now
                if !landingVM.liveEvents.isEmpty
                    && landingVM.sectionStabilityGuard.canDisplayAtNaturalPosition(.liveNow) {
                    sectionMasonryBlock(
                        title: liveSectionTitle,
                        systemImage: "circle.fill",
                        tint: .red,
                        count: landingVM.liveEvents.count,
                        identifier: "myStuff295A.section.liveNow",
                        items: landingVM.liveEvents.map(\.self),
                        id: \.event.id,
                        groupedSingleColumn: true
                    ) { pair in
                        eventCardButton(pair.event, awayVerified: pair.awayVerified)
                    }
                }

                // 2. Next for you
                let nextEntries: [NextSectionEntry13770] =
                    landingVM.nextEvents.map { .event($0.event, awayVerified: $0.awayVerified) }
                    + landingVM.nextMarkets.map { .market($0) }
                if !nextEntries.isEmpty
                    && landingVM.sectionStabilityGuard.canDisplayAtNaturalPosition(.nextForYou) {
                    sectionMasonryBlock(
                        title: "Next for you",
                        systemImage: "calendar",
                        tint: .blue,
                        count: nextEntries.count,
                        identifier: "myStuff295A.section.nextForYou",
                        items: nextEntries,
                        id: \.id,
                        groupedSingleColumn: true
                    ) { entry in
                        switch entry {
                        case .event(let event, let awayVerified):
                            eventCardButton(event, awayVerified: awayVerified)
                        case .market(let market):
                            marketCardButton(market)
                        }
                    }
                }

                // 3. Moved since your last visit
                if !landingVM.movedEntries.isEmpty
                    && landingVM.sectionStabilityGuard.canDisplayAtNaturalPosition(.moved) {
                    sectionMasonryBlock(
                        title: "Moved since your last visit",
                        systemImage: "arrow.up.right.circle.fill",
                        tint: colorScheme == .dark ? DS.emerald : DS.greenReadable,
                        count: landingVM.movedEntries.count,
                        identifier: "myStuff295A.section.moved",
                        items: landingVM.movedEntries,
                        id: \.id,
                        groupedSingleColumn: true
                    ) { entry in
                        movedEntryCard(entry)
                    }
                }

                // 4. From Discover (2–3 cards + link to all of it)
                if !landingVM.discoverItems.isEmpty
                    && landingVM.sectionStabilityGuard.canDisplayAtNaturalPosition(.fromDiscover) {
                    sectionBlock(
                        title: "From Discover",
                        systemImage: "safari",
                        tint: DS.textSecondaryReadable,
                        count: nil,
                        identifier: "myStuff295A.section.fromDiscover"
                    ) {
                        masonryCards(items: landingVM.discoverItems, id: \.id) { item in
                            discoverPreviewCard(item)
                        }

                        Button(action: onOpenDiscover) {
                            Group {
                                if dynamicTypeSize.isAccessibilitySize {
                                    VStack(alignment: .leading, spacing: 8) {
                                        HStack {
                                            Spacer()
                                            Image(systemName: "arrow.right")
                                                .font(.subheadline.weight(.semibold))
                                        }
                                        Text("See all on Discover")
                                            .font(.subheadline.weight(.semibold))
                                            .multilineTextAlignment(.leading)
                                            .fixedSize(horizontal: false, vertical: true)
                                    }
                                } else {
                                    HStack(spacing: 8) {
                                        Text("See all on Discover")
                                            .font(.subheadline.weight(.semibold))
                                            .fixedSize(horizontal: false, vertical: true)
                                        Spacer()
                                        Image(systemName: "arrow.right")
                                            .font(.subheadline.weight(.semibold))
                                    }
                                }
                            }
                            .foregroundStyle(colorScheme == .dark ? DS.emerald : DS.greenReadable)
                            .padding(.horizontal, 16)
                            .padding(.vertical, dynamicTypeSize.isAccessibilitySize ? 14 : (dynamicTypeSize >= .xLarge ? 10 : 0))
                            .frame(maxWidth: .infinity, minHeight: 48)
                            .background(RoundedRectangle(cornerRadius: 12, style: .continuous).fill(cardSurface))
                            .overlay(
                                RoundedRectangle(cornerRadius: 12, style: .continuous)
                                    .stroke(cardBorder, lineWidth: 1)
                            )
                            .contentShape(Rectangle())
                        }
                        .frame(maxWidth: MyStuffLandingLayout13770.singleColumnMaxWidth)
                        .buttonStyle(.plain)
                        .accessibilityIdentifier("myStuff295A.openAllDiscover")
                    }
                } else if !isShowingInitialLoadingPlaceholder {
                    Button(action: onOpenDiscover) {
                        Group {
                            if dynamicTypeSize.isAccessibilitySize {
                                VStack(alignment: .leading, spacing: 8) {
                                    HStack(spacing: 8) {
                                        Image(systemName: "safari")
                                        Spacer()
                                        Image(systemName: "arrow.right")
                                    }
                                    .font(.subheadline.weight(.semibold))
                                    Text("See all on Discover")
                                        .font(.subheadline.weight(.semibold))
                                        .multilineTextAlignment(.leading)
                                        .fixedSize(horizontal: false, vertical: true)
                                }
                            } else {
                                HStack(spacing: 8) {
                                    Label("See all on Discover", systemImage: "safari")
                                        .font(.subheadline.weight(.semibold))
                                        .fixedSize(horizontal: false, vertical: true)
                                    Spacer(minLength: 8)
                                    Image(systemName: "arrow.right")
                                        .font(.subheadline.weight(.semibold))
                                }
                            }
                        }
                        .foregroundStyle(colorScheme == .dark ? DS.emerald : DS.greenReadable)
                        .padding(.horizontal, 16)
                        .padding(.vertical, dynamicTypeSize.isAccessibilitySize ? 14 : (dynamicTypeSize >= .xLarge ? 10 : 0))
                        .frame(maxWidth: .infinity, minHeight: 48)
                        .background(RoundedRectangle(cornerRadius: 12, style: .continuous).fill(cardSurface))
                        .overlay(
                            RoundedRectangle(cornerRadius: 12, style: .continuous)
                                .stroke(cardBorder, lineWidth: 1)
                        )
                    }
                    .frame(maxWidth: MyStuffLandingLayout13770.singleColumnMaxWidth)
                    .buttonStyle(.plain)
                    .accessibilityIdentifier("myStuff295A.openAllDiscover")
                }

                // Post-draw failures render below already-visible sections so cards never jump downward (#14337).
                if showsLoadErrorBanner && !landingVM.sectionStabilityGuard.canDisplayAtNaturalPosition(.loadErrorBanner) {
                    loadErrorBannerView
                }

                if showsTeamFuturesErrorBanner && !landingVM.sectionStabilityGuard.canDisplayAtNaturalPosition(.teamFuturesBanner) {
                    teamFuturesErrorBannerView
                }

                if showsEarnedSignIn212A
                    && !earnedSignInDismissed
                    && !isShowingInitialLoadingPlaceholder
                    && !isWaitingForSessionOrFeed14107
                    && !landingVM.loading
                    && (!displayedFollowedSubjects.isEmpty || stripPinnedCount > 0) {
                    MakeBainLuckYoursCard14536(
                        leadWithTeamsAndMarkets: false,
                        isSigningIn: isSigningIn212A,
                        errorMessage: signInErrorMessage212A,
                        onClearError: onClearSignInError212A,
                        onAppleSignIn: onAppleSignIn212A,
                        onGoogleSignIn: onGoogleSignIn212A,
                        onDismissLocalOnly: {
                            earnedSignInDismissed = true
                            AnonymousFunnelCounts608A.shared.recordAccountChoice(accepted: false)
                        }
                    )
                    .frame(maxWidth: MyStuffLandingLayout13770.singleColumnMaxWidth)
                }

                if showsDailyLabeling14562 {
                    NavigationLink(value: Route.dailyLabeling14562()) {
                        TodayLabelingRow14562(
                            remainingCount: dailyLabelingRemainingCount14562,
                            dailyStreak: dailyLabelingStreak14562,
                            surfaceStyle: .card,
                            nextSetLabel: dailyLabelingNextSetLabel14562
                        )
                    }
                    .frame(maxWidth: MyStuffLandingLayout13770.singleColumnMaxWidth)
                    .buttonStyle(.plain)
                }

                NavigationLink(value: Route.about) {
                    HStack {
                        Label("About Bain Luck", systemImage: "info.circle")
                            .font(.footnote)
                            .foregroundStyle(DS.textSecondaryReadable)
                        Spacer()
                        Image(systemName: "chevron.right")
                            .font(.caption2.weight(.semibold))
                            .foregroundStyle(DS.textSecondaryReadable)
                    }
                    .padding(.horizontal, 14)
                    .padding(.vertical, 12)
                    .background(RoundedRectangle(cornerRadius: 12, style: .continuous).fill(cardSurface))
                    .overlay(RoundedRectangle(cornerRadius: 12, style: .continuous).stroke(cardBorder, lineWidth: 1))
                }
                .frame(maxWidth: MyStuffLandingLayout13770.singleColumnMaxWidth)
                .buttonStyle(.plain)
            }
            .padding(.horizontal, 16)
            .padding(.top, 8)
            .padding(.bottom, 48)
            .frame(maxWidth: containerMaxWidth)
            .frame(maxWidth: .infinity)
        }
        .background(
            GeometryReader { geo in
                Color.clear
                    .onAppear { measuredWidth = geo.size.width }
                    .onChange(of: geo.size.width) { _, w in measuredWidth = w }
            }
        )
        .background(colorScheme == .dark ? Color.groupedBackground : DS.surface)
        .refreshable {
            await refreshOnPull16327()
        }
    }

    /// SwiftUI calls off a pull's own task when the page redraws under it, and this refresh redraws
    /// the page first thing. Its reads were called off with it: the old numbers stayed up, and a page
    /// with only pins was left at "Loading your stuff". So the refresh runs in a task of its own, as
    /// Discover's does (#7170), and the spinner still waits for it.
    private func refreshOnPull16327() async {
        await Task { await onRefresh() }.value
    }

    // MARK: - Error Banners & Pinned Section (#14337)

    @ViewBuilder
    private var loadErrorBannerView: some View {
        HStack(spacing: 12) {
            Image(systemName: "wifi.exclamationmark")
                .font(.subheadline.weight(.semibold))
                .foregroundStyle(DS.textSecondaryReadable)
            Text("Couldn't load your stuff.")
                .font(.subheadline)
                .foregroundStyle(.primary)
                .fixedSize(horizontal: false, vertical: true)
            Spacer(minLength: 8)
            Button {
                Task { await onRefresh() }
            } label: {
                Text("Try again")
                    .font(.subheadline.weight(.semibold))
                    .foregroundStyle(colorScheme == .dark ? DS.emerald : DS.greenReadable)
                    .padding(.horizontal, 12)
                    .frame(minHeight: 44)
                    .background(
                        Capsule()
                            .fill((colorScheme == .dark ? DS.emerald : DS.greenReadable).opacity(0.12))
                    )
            }
            .buttonStyle(.plain)
            .accessibilityIdentifier("myStuff295A.retryLoad")
        }
        .padding(.horizontal, 14)
        .padding(.vertical, 12)
        .background(RoundedRectangle(cornerRadius: 12, style: .continuous).fill(cardSurface))
        .overlay(
            RoundedRectangle(cornerRadius: 12, style: .continuous)
                .stroke(cardBorder, lineWidth: 1)
        )
        .accessibilityIdentifier("myStuff295A.loadErrorBanner")
        .noteReviewPromptTrouble12304()
    }

    @ViewBuilder
    private var teamFuturesErrorBannerView: some View {
        HStack(alignment: .center, spacing: 12) {
            Image(systemName: "exclamationmark.triangle.fill")
                .font(.subheadline.weight(.semibold))
                .foregroundStyle(.orange)
            VStack(alignment: .leading, spacing: 2) {
                Text("Couldn't load your teams' futures")
                    .font(.subheadline.weight(.semibold))
                    .foregroundStyle(.primary)
                    .fixedSize(horizontal: false, vertical: true)
                Text(MyStuffTeamFuturesCopy14724.teamsStillHere)
                    .font(.caption)
                    .foregroundStyle(DS.textSecondaryReadable)
                    .fixedSize(horizontal: false, vertical: true)
            }
            Spacer(minLength: 8)
            Button {
                Task { await (onRetryTeamFutures ?? onRefresh)() }
            } label: {
                Group {
                    if landingVM.teamFuturesRetrying {
                        ProgressView()
                            .controlSize(.small)
                    } else {
                        Text("Try again")
                            .font(.subheadline.weight(.semibold))
                    }
                }
                .foregroundStyle(colorScheme == .dark ? DS.emerald : DS.greenReadable)
                .padding(.horizontal, 12)
                .frame(minHeight: 44)
                .background(
                    Capsule()
                        .fill((colorScheme == .dark ? DS.emerald : DS.greenReadable).opacity(0.12))
                )
            }
            .buttonStyle(.plain)
            .disabled(landingVM.teamFuturesRetrying)
            .accessibilityIdentifier("myStuff295A.retryTeamFutures")
        }
        .noteReviewPromptTrouble12304()
        .padding(.horizontal, 14)
        .padding(.vertical, 12)
        .background(RoundedRectangle(cornerRadius: 12, style: .continuous).fill(cardSurface))
        .overlay(
            RoundedRectangle(cornerRadius: 12, style: .continuous)
                .stroke(cardBorder, lineWidth: 1)
        )
        .accessibilityIdentifier("myStuff295A.teamFuturesErrorBanner")
    }

    @ViewBuilder
    private var pinnedSectionBlock: some View {
        sectionBlock(
            title: "Pinned",
            systemImage: "bookmark.fill",
            tint: .orange,
            count: displayedPinnedPins.count,
            identifier: "myStuff295A.section.pinned"
        ) {
            if let pinContent {
                MyStuffPinnedLiveObserver14337(pinContent: pinContent) { content in
                    pinnedCardsGrid(content: content)
                }
            } else {
                pinnedCardsGrid(content: [:])
            }
        }
    }

    @ViewBuilder
    private func pinnedCardsGrid(content: [SavedPin: SavedPinContent]) -> some View {
        masonryCards(items: SavedPinContent.dedupePins(displayedPinnedPins, content: content), id: \.id, groupedSingleColumn: false) { pin in
            let state = MyStuffPinnedSlotState14337.resolve(
                pin: pin,
                feed: signedInItemsForPins14337,
                content: content
            )
            MyStuffPinnedSlotCard14337(
                pin: pin,
                state: state,
                cardSurface: cardSurface,
                cardBorder: cardBorder,
                onOpenEvent: { id in path.append(Route.eventDetail(id: id)) },
                onOpenMarket: { id in path.append(Route.futuresDetail(id: id)) },
                onRetry: { Task { await (onRetryPins14337 ?? onRefresh)() } },
                onRemove: {
                    if let onRemovePin14337 {
                        onRemovePin14337(pin)
                    } else {
                        pinManager.togglePin(type: pin.type, id: pin.value)
                    }
                    landingVM.removeCommittedPin14337(pin)
                }
            )
        }
    }

    // MARK: - Top Following + Pins Strip

    private var displayedFollowedSubjects: [FollowedSubject295A] {
        followManager.subjects.filter(FollowSupportPolicy14244.isSupportedForMyStuff)
    }

    @ViewBuilder
    private var followingAndPinsStrip: some View {
        if (!displayedFollowedSubjects.isEmpty || stripPinnedCount > 0)
            && landingVM.sectionStabilityGuard.canDisplayAtNaturalPosition(.topStrip) {
            if dynamicTypeSize.isAccessibilitySize {
                VStack(alignment: .leading, spacing: 8) {
                    followingAndPinsStripItems(fullWidthWrapping: true)
                }
            } else {
                ScrollView(.horizontal, showsIndicators: false) {
                    HStack(spacing: 8) {
                        followingAndPinsStripItems(fullWidthWrapping: false)
                    }
                }
            }
        }
    }

    @ViewBuilder
    private func followingAndPinsStripItems(fullWidthWrapping: Bool) -> some View {
        ForEach(displayedFollowedSubjects) { subject in
            Button {
                path.append(subject.route)
            } label: {
                HStack(alignment: fullWidthWrapping ? .firstTextBaseline : .center, spacing: 6) {
                    if subject.kind == .team {
                        TeamLogoView(
                            url: subject.logoUrl,
                            teamName: subject.name,
                            color: Color(hex: MyStuffTeamTextColour.logoTintHex(subject.primaryColor, colorScheme: colorScheme)),
                            size: 18,
                            sportKey: subject.sportKey
                        )
                    } else if subject.kind == .subject {
                        ChecklistThumbnail364A(
                            urlString: subject.logoUrl,
                            sfSymbol: FirstRunCard212A.sfSymbol(
                                forCategory: subject.affinityCategory ?? subject.slug,
                                isSports: false
                            ),
                            accentHex: TeamTextContrast.textHexOnSurface(
                                subject.primaryColor,
                                fallback: "#005CC2",
                                colorScheme: colorScheme,
                                darkMinimumRatio: TeamTextContrast.darkTextMinimumRatio
                            ),
                            size: 18
                        )
                    } else {
                        Image(systemName: subject.kind == .league ? "trophy.fill" : "square.stack.3d.up.fill")
                            .font(.system(size: sectionIconSize12312, weight: .semibold))
                            .foregroundStyle(DS.textSecondaryReadable)
                    }
                    Text(MyStuffLandingView295A.disambiguatedChipLabel(for: subject, in: displayedFollowedSubjects))
                        .font(.caption.weight(.semibold))
                        .foregroundStyle(.primary)
                        .lineLimit(fullWidthWrapping ? nil : 1)
                        .multilineTextAlignment(.leading)
                        .fixedSize(horizontal: false, vertical: true)
                }
                .padding(.horizontal, 12)
                .padding(.vertical, fullWidthWrapping ? 8 : 0)
                .frame(maxWidth: fullWidthWrapping ? .infinity : nil, minHeight: 36, alignment: .leading)
                .background(RoundedRectangle(cornerRadius: fullWidthWrapping ? 16 : 18).fill(cardSurface))
                .overlay(RoundedRectangle(cornerRadius: fullWidthWrapping ? 16 : 18).stroke(cardBorder, lineWidth: 1))
            }
            .buttonStyle(.plain)
        }

        if stripPinnedCount > 0 {
            Button(action: onManagePins) {
                HStack(spacing: 5) {
                    Image(systemName: "bookmark.fill")
                        .font(.system(size: sectionIconSize12312, weight: .semibold))
                        .foregroundStyle(.orange)
                    Text("\(stripPinnedCount) pinned")
                        .font(.caption.weight(.semibold))
                        .foregroundStyle(.primary)
                        .lineLimit(fullWidthWrapping ? nil : 1)
                        .multilineTextAlignment(.leading)
                        .fixedSize(horizontal: false, vertical: true)
                }
                .padding(.horizontal, 12)
                .padding(.vertical, fullWidthWrapping ? 8 : 0)
                .frame(maxWidth: fullWidthWrapping ? .infinity : nil, minHeight: 36, alignment: .leading)
                .background(RoundedRectangle(cornerRadius: fullWidthWrapping ? 16 : 18).fill(cardSurface))
                .overlay(RoundedRectangle(cornerRadius: fullWidthWrapping ? 16 : 18).stroke(cardBorder, lineWidth: 1))
            }
            .buttonStyle(.plain)
            .accessibilityIdentifier("myStuffManagePins")
        }
    }

    // MARK: - Section Wrapper

    private enum NextSectionEntry13770: Identifiable {
        case event(FeedEventData, awayVerified: Bool)
        case market(MyStuffMarketItem295A)

        var id: String {
            switch self {
            case .event(let event, _): return "event:\(event.id)"
            case .market(let market): return "market:\(market.id)"
            }
        }
    }

    private func sectionMasonryBlock<Item, ID: Hashable, RowContent: View>(
        title: String,
        systemImage: String,
        tint: Color,
        count: Int?,
        identifier: String,
        items: [Item],
        id: KeyPath<Item, ID>,
        groupedSingleColumn: Bool = false,
        @ViewBuilder rowContent: @escaping (Item) -> RowContent
    ) -> some View {
        sectionBlock(
            title: title,
            systemImage: systemImage,
            tint: tint,
            count: count,
            identifier: identifier
        ) {
            masonryCards(
                items: items,
                id: id,
                groupedSingleColumn: groupedSingleColumn,
                rowContent: rowContent
            )
        }
    }

    private func sectionMasonryBlock<Item, RowContent: View>(
        title: String,
        systemImage: String,
        tint: Color,
        count: Int?,
        identifier: String,
        items: [Item],
        @ViewBuilder rowContent: @escaping (Item) -> RowContent
    ) -> some View {
        sectionBlock(
            title: title,
            systemImage: systemImage,
            tint: tint,
            count: count,
            identifier: identifier
        ) {
            masonryCards(items: items, rowContent: rowContent)
        }
    }

    @ViewBuilder
    private func masonryCards<Item, RowContent: View>(
        items: [Item],
        @ViewBuilder rowContent: @escaping (Item) -> RowContent
    ) -> some View {
        let cols = MyStuffLandingLayout13770.columnCount(
            availableWidth: effectiveCanvasWidth,
            itemCount: items.count,
            isAccessibilitySize: dynamicTypeSize.isAccessibilitySize
        )
        if cols >= 2 {
            let columns = DiscoverMasonry.columns(cardCount: items.count, columnCount: cols)
            HStack(alignment: .top, spacing: MyStuffLandingLayout13770.cardSpacing) {
                ForEach(Array(columns.enumerated()), id: \.offset) { _, indices in
                    VStack(spacing: MyStuffLandingLayout13770.cardSpacing) {
                        ForEach(indices, id: \.self) { idx in
                            rowContent(items[idx])
                        }
                    }
                    .frame(maxWidth: .infinity)
                }
            }
        } else {
            VStack(alignment: .leading, spacing: 10) {
                ForEach(Array(items.enumerated()), id: \.offset) { _, item in
                    rowContent(item)
                        .frame(maxWidth: MyStuffLandingLayout13770.singleColumnMaxWidth, alignment: .leading)
                }
            }
            .frame(maxWidth: .infinity, alignment: .leading)
        }
    }

    @ViewBuilder
    private func masonryCards<Item, ID: Hashable, RowContent: View>(
        items: [Item],
        id: KeyPath<Item, ID>,
        groupedSingleColumn: Bool = true,
        @ViewBuilder rowContent: @escaping (Item) -> RowContent
    ) -> some View {
        let cols = MyStuffLandingLayout13770.columnCount(
            availableWidth: effectiveCanvasWidth,
            itemCount: items.count,
            isAccessibilitySize: dynamicTypeSize.isAccessibilitySize
        )
        if cols >= 2 {
            let columns = DiscoverMasonry.columns(cardCount: items.count, columnCount: cols)
            HStack(alignment: .top, spacing: MyStuffLandingLayout13770.cardSpacing) {
                ForEach(Array(columns.enumerated()), id: \.offset) { _, indices in
                    VStack(spacing: MyStuffLandingLayout13770.cardSpacing) {
                        ForEach(indices, id: \.self) { idx in
                            rowContent(items[idx])
                                .id(items[idx][keyPath: id])
                        }
                    }
                    .frame(maxWidth: .infinity)
                }
            }
            .environment(\.myStuffGroupedRow15829, false)
        } else if groupedSingleColumn {
            VStack(alignment: .leading, spacing: 0) {
                ForEach(Array(items.enumerated()), id: \.offset) { idx, item in
                    rowContent(item)
                        .id(item[keyPath: id])
                    if idx + 1 < items.count {
                        Divider()
                            .padding(.leading, 16)
                    }
                }
            }
            .environment(\.myStuffGroupedRow15829, true)
            .frame(maxWidth: MyStuffLandingLayout13770.singleColumnMaxWidth, alignment: .leading)
            .background(RoundedRectangle(cornerRadius: 20, style: .continuous).fill(cardSurface))
            .clipShape(RoundedRectangle(cornerRadius: 20, style: .continuous))
            .frame(maxWidth: .infinity, alignment: .leading)
        } else {
            VStack(alignment: .leading, spacing: 10) {
                ForEach(items, id: id) { item in
                    rowContent(item)
                        .frame(maxWidth: MyStuffLandingLayout13770.singleColumnMaxWidth, alignment: .leading)
                }
            }
            .environment(\.myStuffGroupedRow15829, false)
            .frame(maxWidth: .infinity, alignment: .leading)
        }
    }

    private func sectionBlock<Content: View>(
        title: String,
        systemImage: String,
        tint: Color,
        count: Int?,
        identifier: String,
        @ViewBuilder content: () -> Content
    ) -> some View {
        VStack(alignment: .leading, spacing: 10) {
            HStack(spacing: 6) {
                Image(systemName: systemImage)
                    .font(.system(size: sectionIconSize12312, weight: .bold))
                    .foregroundStyle(tint)
                    .accessibilityHidden(true)
                Text(title)
                    .font(.subheadline.weight(.bold))
                    .foregroundStyle(.primary)
                    .fixedSize(horizontal: false, vertical: true)
                if let count {
                    Text("\(count)")
                        .font(.caption2.weight(.semibold).monospacedDigit())
                        .foregroundStyle(DS.textPrimary)
                        .padding(.horizontal, 6)
                        .padding(.vertical, 2)
                        .background(Capsule().fill(Color.primary.opacity(0.08)))
                }
                Spacer(minLength: 0)
            }
            // #13726: one VoiceOver heading per section, so the Headings rotor can jump between them.
            .accessibilityElement(children: .combine)
            .accessibilityLabel(MyStuffLandingView295A.spokenSectionHeader13726(title: title, count: count))
            .accessibilityAddTraits(.isHeader)
            .accessibilityIdentifier(identifier)

            VStack(alignment: .leading, spacing: 10) {
                content()
            }
        }
    }

    // MARK: - Cards (Deterministic Only — Zero Model-Written Text)

    private static func contextMenuFeedItem(for event: FeedEventData) -> FeedItem {
        FeedItem(
            type: "event",
            score: 0,
            reason: nil,
            headline: nil,
            contextSummary: nil,
            event: event,
            futures: nil,
            tournament: nil,
            concept: nil,
            bundle: nil,
            personalized: nil,
            baseScore: nil,
            multiplier: nil,
            personalizationReasons: nil
        )
    }

    private func contextMenuPin(forEventId eventId: Int) -> CardContextMenuPin {
        CardContextMenuPin(
            isPinned: pinManager.isPinned(type: "event", id: eventId),
            toggle: { _ = pinManager.togglePin(type: "event", id: eventId) }
        )
    }

    private func eventCardButton(
        _ event: FeedEventData,
        awayVerified: Bool
    ) -> some View {
        Button {
            AnalyticsService.trackEventCardClick(eventId: event.id, sport: event.sport, status: event.status)
            path.append(Route.eventDetail(id: event.id))
        } label: {
            MyStuffCardRowShell15829(cardSurface: cardSurface, cardBorder: cardBorder) {
                EventCardView(
                    event: event,
                    reason: nil,
                    personalizationReasons: nil,
                    headline: nil,
                    awayReadingIsServerVerified: awayVerified,
                    showsTeamFollowBar: false
                )
            }
        }
        .contentShape(Rectangle())
        .buttonStyle(.plain)
        .contextMenu {
            CardContextMenu(
                item: Self.contextMenuFeedItem(for: event),
                shareSurface: .menu,
                pin: contextMenuPin(forEventId: event.id)
            )
        }
    }

    private func marketCardButton(
        _ market: MyStuffMarketItem295A,
        movementBanner: String? = nil
    ) -> some View {
        Button {
            path.append(Route.futuresDetail(id: market.marketId))
        } label: {
            MyStuffMarketRowCardContent15205(
                market: market,
                movementBanner: movementBanner,
                cardSurface: cardSurface,
                cardBorder: cardBorder
            )
        }
        .contentShape(Rectangle())
        .buttonStyle(.plain)
        .modifier(MyStuffMarketCardActions13727(market: market, pinManager: pinManager))
    }

    @ViewBuilder
    private func movedEntryCard(_ entry: MyStuffMovedEntry295A) -> some View {
        switch entry.payload {
        case .event(let event, let awayVerified):
            Button {
                AnalyticsService.trackEventCardClick(eventId: event.id, sport: event.sport, status: event.status)
                path.append(Route.eventDetail(id: event.id))
            } label: {
                MyStuffCardRowShell15829(cardSurface: cardSurface, cardBorder: cardBorder) {
                    VStack(alignment: .leading, spacing: 6) {
                        Text(entry.movementSummary)
                            .font(.caption.weight(.semibold))
                            .foregroundStyle(colorScheme == .dark ? DS.emerald : DS.greenReadable)
                            .fixedSize(horizontal: false, vertical: true)

                        EventCardView(
                            event: event,
                            reason: nil,
                            personalizationReasons: nil,
                            headline: nil,
                            awayReadingIsServerVerified: awayVerified,
                            showsTeamFollowBar: false
                        )
                    }
                }
            }
            .contentShape(Rectangle())
            .buttonStyle(.plain)
            .contextMenu {
                CardContextMenu(
                    item: Self.contextMenuFeedItem(for: event),
                    shareSurface: .menu,
                    pin: contextMenuPin(forEventId: event.id)
                )
            }

        case .market(let market):
            marketCardButton(market, movementBanner: entry.movementSummary)
        }
    }

    @ViewBuilder
    private var reservedInitialLoadingPlaceholder: some View {
        VStack(alignment: .leading, spacing: 14) {
            if displayedFollowedSubjects.isEmpty {
                HStack(spacing: 8) {
                    ProgressView()
                        .controlSize(.small)
                    Text("Loading your stuff")
                        .font(.caption.weight(.medium))
                        .foregroundStyle(DS.textSecondaryReadable)
                    Spacer(minLength: 0)
                }
                .frame(minHeight: 22)
            } else {
                // #14519 item 6: followed teams appear immediately in the top strip above
                // quiet skeleton placeholders with no spinner before team cards arrive.
                RoundedRectangle(cornerRadius: 6, style: .continuous)
                    .fill(Color.secondary.opacity(0.14))
                    .frame(width: 110, height: 14)
                    .frame(minHeight: 22, alignment: .leading)
                    .accessibilityHidden(true)
            }

            ForEach(0..<2, id: \.self) { _ in
                VStack(alignment: .leading, spacing: 10) {
                    RoundedRectangle(cornerRadius: 6, style: .continuous)
                        .fill(Color.secondary.opacity(0.14))
                        .frame(width: 140, height: 14)
                    RoundedRectangle(cornerRadius: 6, style: .continuous)
                        .fill(Color.secondary.opacity(0.10))
                        .frame(maxWidth: .infinity)
                        .frame(height: 18)
                    RoundedRectangle(cornerRadius: 6, style: .continuous)
                        .fill(Color.secondary.opacity(0.08))
                        .frame(width: 200, height: 14)
                }
                .padding(.horizontal, 14)
                .padding(.vertical, 16)
                .frame(maxWidth: .infinity, minHeight: 112, alignment: .leading)
                .background(RoundedRectangle(cornerRadius: 14, style: .continuous).fill(cardSurface))
                .overlay(RoundedRectangle(cornerRadius: 14, style: .continuous).stroke(cardBorder, lineWidth: 1))
                .accessibilityHidden(true)
            }
        }
        .accessibilityElement(children: .contain)
        .accessibilityIdentifier("myStuff295A.reservedLoadingPlaceholder")
    }

    @ViewBuilder
    private func discoverPreviewCard(_ item: FeedItem) -> some View {
        if let event = item.event {
            eventCardButton(event, awayVerified: false)
        } else if let futures = item.futures {
            Button {
                path.append(Route.futuresDetail(id: futures.id))
            } label: {
                MyStuffCardRowShell15829(cardSurface: cardSurface, cardBorder: cardBorder) {
                    FuturesCardView(futures: futures)
                }
            }
            .contentShape(Rectangle())
            .buttonStyle(.plain)
        }
    }
}

private struct MyStuffCardRowShell15829<Content: View>: View {
    let cardSurface: Color
    let cardBorder: Color
    var verticalPadding: CGFloat = 10
    @ViewBuilder let content: () -> Content
    @Environment(\.myStuffGroupedRow15829) private var isGroupedRow

    var body: some View {
        content()
            .padding(.horizontal, isGroupedRow ? 16 : 14)
            .padding(.vertical, verticalPadding)
            .background {
                if !isGroupedRow {
                    RoundedRectangle(cornerRadius: 14, style: .continuous).fill(cardSurface)
                }
            }
            .overlay {
                if !isGroupedRow {
                    RoundedRectangle(cornerRadius: 14, style: .continuous).stroke(cardBorder, lineWidth: 1)
                }
            }
    }
}

/// #13727: Pin and the source note are drawn inside the card's own button, where VoiceOver cannot
/// land on them. The card offers each as a named action instead, so one stop does all a tap can.
private struct MyStuffMarketCardActions13727: ViewModifier {
    nonisolated struct SourceNote: Identifiable {
        let id: String
        let mark: SourceMark
        let number: Double
        let renderedPercent: Int?
        let subject: String
    }

    let market: MyStuffMarketItem295A
    @ObservedObject var pinManager: PinManager
    @State private var openNote: SourceNote?
    @Environment(\.devSourcesOverlay11920) private var devSources

    /// The marks this card draws: one per row of a two-outcome market, else the one number's own.
    private var notes: [SourceNote] {
        if market.twoOutcomeRows.count == 2 {
            return market.twoOutcomeRows.compactMap { row -> SourceNote? in
                guard let mark = row.sourceMark, mark.draws else { return nil }
                return SourceNote(
                    id: row.id, mark: mark, number: row.probability,
                    renderedPercent: row.renderedPercent, subject: row.name
                )
            }
        }
        guard let mark = market.sourceMark, mark.draws else { return [] }
        return [SourceNote(
            id: market.id, mark: mark, number: market.probability,
            renderedPercent: market.renderedPercent, subject: market.outcomeLabel
        )]
    }

    func body(content: Content) -> some View {
        content
            .accessibilityActions {
                Button(pinManager.isPinned(type: "future", id: market.marketId) ? "Unpin" : "Pin") {
                    pinManager.togglePin(type: "future", id: market.marketId)
                }
                ForEach(notes) { note in
                    Button("\(SourceMarkButton.accessibilityLabelText(for: note.mark)), \(note.subject)") {
                        openNote = note
                    }
                }
            }
            .sheet(item: $openNote) { note in
                SourceMarkSheet(
                    mark: note.mark,
                    number: note.number,
                    renderedPercent: note.renderedPercent,
                    subject: note.subject,
                    subtitle: market.marketTitle
                )
                .environment(\.devSourcesOverlay11920, devSources)
                .presentationDetents([.medium, .large])
            }
    }
}

/// #15205: renders both outcomes and fitted percentages whenever a My Stuff
/// market row comes from an open two-outcome market, preserving existing
/// single-team/award row layout otherwise.
/// Its Pin and source marks are hidden from VoiceOver: the card button offers them as
/// actions (`MyStuffMarketCardActions13727`).
struct MyStuffMarketRowCardContent15205: View {
    let market: MyStuffMarketItem295A
    var movementBanner: String? = nil
    var cardSurface: Color = DS.cardBg
    var cardBorder: Color = DS.border
    var groupedRow: Bool? = nil

    @Environment(\.dynamicTypeSize) private var dynamicTypeSize
    @Environment(\.colorScheme) private var colorScheme
    @Environment(\.myStuffGroupedRow15829) private var envGroupedRow

    private var isGroupedRow: Bool { groupedRow ?? envGroupedRow }

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            if let movementBanner {
                Text(movementBanner)
                    .font(.caption.weight(.semibold))
                    .foregroundStyle(colorScheme == .dark ? DS.emerald : DS.greenReadable)
                    .fixedSize(horizontal: false, vertical: true)
            }

            if market.twoOutcomeRows.count == 2 {
                HStack(alignment: .top, spacing: 8) {
                    Text(market.marketTitle)
                        .font(.subheadline.weight(.semibold))
                        .foregroundStyle(.primary)
                        .fixedSize(horizontal: false, vertical: true)
                        .frame(maxWidth: .infinity, alignment: .leading)
                    PinButton(type: "future", id: market.marketId, compact: true)
                        .accessibilityHidden(true)
                }

                TwoOutcomeRowsView15205(
                    rows: market.twoOutcomeRows,
                    nameFont: .subheadline,
                    percentFont: .subheadline.weight(.bold),
                    marketTitleForMark: market.marketTitle,
                    spacing: 5,
                    includeSourceMark: true
                )
            } else if dynamicTypeSize >= .xxxLarge {
                HStack(alignment: .top, spacing: 10) {
                    if market.showsTeamLogo {
                        TeamLogoView(
                            url: market.logoUrl,
                            teamName: market.subjectName ?? market.outcomeLabel,
                            color: Color(hex: MyStuffTeamTextColour.logoTintHex(market.primaryColor, colorScheme: colorScheme)),
                            size: 28
                        )
                    }

                    VStack(alignment: .leading, spacing: 2) {
                        Text(market.outcomeLabel)
                            .font(.subheadline.weight(.semibold))
                            .foregroundStyle(.primary)
                            .fixedSize(horizontal: false, vertical: true)
                        Text(market.marketTitle)
                            .font(.caption)
                            .foregroundStyle(DS.textSecondaryReadable)
                            .fixedSize(horizontal: false, vertical: true)
                    }
                    .frame(maxWidth: .infinity, alignment: .leading)
                }

                HStack(alignment: .firstTextBaseline, spacing: 8) {
                    Text(formatProbability(market.probability, renderedPercent: market.renderedPercent))
                        .font(.title3.weight(.bold).monospacedDigit())
                        .foregroundStyle(
                            market.primaryColor != nil
                                ? Color(hex: MyStuffTeamTextColour.probabilityHex(market.primaryColor, colorScheme: colorScheme))
                                : .primary
                        )
                        .lineLimit(1)
                        .fixedSize(horizontal: true, vertical: false)

                    if let mark = SourceMarkButton(
                        market.sourceMark,
                        number: market.probability,
                        renderedPercent: market.renderedPercent,
                        subject: market.outcomeLabel,
                        subtitle: market.marketTitle,
                        numberSize: 16,
                        compactRow: true
                    ) {
                        mark.buttonStyle(.borderless)
                            .accessibilityHidden(true)
                    }

                    Spacer(minLength: 4)

                    PinButton(type: "future", id: market.marketId, compact: true)
                        .accessibilityHidden(true)
                }
            } else {
                HStack(alignment: .center, spacing: 10) {
                    if market.showsTeamLogo {
                        TeamLogoView(
                            url: market.logoUrl,
                            teamName: market.subjectName ?? market.outcomeLabel,
                            color: Color(hex: MyStuffTeamTextColour.logoTintHex(market.primaryColor, colorScheme: colorScheme)),
                            size: 28
                        )
                    }

                    VStack(alignment: .leading, spacing: 2) {
                        Text(market.outcomeLabel)
                            .font(.subheadline.weight(.semibold))
                            .foregroundStyle(.primary)
                            .fixedSize(horizontal: false, vertical: true)
                        Text(market.marketTitle)
                            .font(.caption)
                            .foregroundStyle(DS.textSecondaryReadable)
                            .fixedSize(horizontal: false, vertical: true)
                    }

                    Spacer(minLength: 8)

                    HStack(spacing: 4) {
                        Text(formatProbability(market.probability, renderedPercent: market.renderedPercent))
                            .font(.title3.weight(.bold).monospacedDigit())
                            .foregroundStyle(
                                market.primaryColor != nil
                                    ? Color(hex: MyStuffTeamTextColour.probabilityHex(market.primaryColor, colorScheme: colorScheme))
                                    : .primary
                            )
                            .lineLimit(1)
                            .fixedSize(horizontal: true, vertical: false)

                        if let mark = SourceMarkButton(
                            market.sourceMark,
                            number: market.probability,
                            renderedPercent: market.renderedPercent,
                            subject: market.outcomeLabel,
                            subtitle: market.marketTitle,
                            numberSize: 16,
                            compactRow: true
                        ) {
                            mark.buttonStyle(.borderless)
                                .accessibilityHidden(true)
                        }
                    }

                    PinButton(type: "future", id: market.marketId, compact: true)
                        .accessibilityHidden(true)
                }
            }
        }
        .padding(.horizontal, isGroupedRow ? 16 : 14)
        .padding(.vertical, isGroupedRow ? 10 : 12)
        .background {
            if !isGroupedRow {
                RoundedRectangle(cornerRadius: 14, style: .continuous).fill(cardSurface)
            }
        }
        .overlay {
            if !isGroupedRow {
                RoundedRectangle(cornerRadius: 14, style: .continuous).stroke(cardBorder, lineWidth: 1)
            }
        }
    }
}
