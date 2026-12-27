import SwiftUI
#if canImport(UIKit)
import UIKit
#endif

// MARK: - View

struct FeedView: View {
    @StateObject private var vm: FeedViewModel
    @State private var path = NavigationPath()
    @State private var selectedCategory: String = "all"
    @State private var hoveredItemId: String?
    // Sports first-render attribution (L2-211 Item 2 / C73): the once-only guard keys
    // on the view model's IMMUTABLE render-generation id — NOT a boolean an `onAppear`
    // refire could desync — so a same-card-ID refresh (SwiftUI retains the rows and
    // does not re-fire `onAppear`) still emits its new generation via
    // `onChange(of:)`, and both the elapsed time and the item count reported come
    // from the frozen token, never a live `vm.items.count`.
    @State private var lastEmittedRenderGenerationId: Int?
    @State private var pinnedSnapshot: SportsPinnedSnapshot13669?
    @State private var tabStability14338 = SportsTabSessionStability14338()
    @State private var hasLeftSportsTab14338 = false
    @State private var leftToBackground14338 = false
    @State private var pendingExplicitRebuild14338 = false
    @State private var pendingReturnReconcile14338 = false
    @State private var selectedDayID: String
    @State private var dayExpansionTick14515 = 0
    @Environment(\.followManager295A) private var followManager
    @Environment(\.scenePhase) private var scenePhase
    @EnvironmentObject private var navCoordinator: NavigationCoordinator
    @EnvironmentObject private var pinManager: PinManager
    @Environment(\.horizontalSizeClass) private var sizeClass
    @Environment(\.dynamicTypeSize) private var dynamicTypeSize
    #if os(macOS)
    @Environment(\.openWindow) private var openWindow
    #endif

    private let expansionStore14338: SportsLeagueExpansionStore14338
    private let sportAffinitiesOverride14338: [String: Double]?
    private let dayRowNowOverride14515: Date?
    private let dayRowCalendarOverride14515: Calendar?

    /// #11288 / #14338 / #14515 — the view model, per-league tap store, and day
    /// overrides are injectable so hosted tests can drive every state
    /// deterministically. The app passes nothing.
    init(
        viewModel: @autoclosure @escaping () -> FeedViewModel = FeedViewModel(),
        leagueExpansionDefaults: UserDefaults = .standard,
        sportAffinitiesOverride: [String: Double]? = nil,
        initialSelectedDayID: String? = nil,
        dayRowNowOverride: Date? = nil,
        dayRowCalendarOverride: Calendar? = nil
    ) {
        _vm = StateObject(wrappedValue: viewModel())
        self.expansionStore14338 = SportsLeagueExpansionStore14338(defaults: leagueExpansionDefaults)
        self.sportAffinitiesOverride14338 = sportAffinitiesOverride
        self.dayRowNowOverride14515 = dayRowNowOverride
        self.dayRowCalendarOverride14515 = dayRowCalendarOverride
        let resolvedCal = dayRowCalendarOverride ?? .current
        let resolvedNow = dayRowNowOverride ?? Date()
        _selectedDayID = State(
            initialValue: initialSelectedDayID ?? SportsDayRow14515.todayID(now: resolvedNow, calendar: resolvedCal)
        )
    }

    var body: some View {
        let selectedDay = selectedDayPill14515
        NavigationStack(path: $path) {
            Group {
                if !selectedDay.isToday {
                    feedList(.content)
                } else {
                    let state = tabState
                    switch state {
                    case .loading:
                        SkeletonFeedView(caption: "Loading games…")
                    case .failed(let error):
                        VStack(spacing: 16) {
                            Spacer()
                            Image(systemName: "wifi.exclamationmark")
                                .font(.system(size: 48))
                                .foregroundStyle(.secondary.opacity(0.5))
                            Text("Couldn't Load Feed")
                                .font(.title3)
                                .fontWeight(.semibold)
                            Text(error)
                                .font(.subheadline)
                                .foregroundStyle(DS.textSecondaryReadable)
                                .multilineTextAlignment(.center)
                            Button("Try Again") {
                                Task { await vm.startLoad() }
                            }
                            .buttonStyle(.borderedProminent)
                            Spacer()
                        }
                        .padding(.horizontal, 40)
                        .noteReviewPromptTrouble12304()
                    case .content, .nothingInCategory, .nothingToShow:
                        feedList(state)
                    }
                }
            }
            .navigationTitle("Bain Luck")
            #if os(iOS)
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .principal) {
                    HStack(spacing: 6) {
                        BainLuckMarkView(size: 20)
                        Text("Bain Luck")
                            .font(.headline.weight(.semibold))
                    }
                    .lineLimit(1)
                }
            }
            #endif
            .navigationDestination(for: Route.self) { RouteDestination(route: $0) }
        }
        .onAppear {
            followManager.backfillSportKeysFromEvents14514(vm.items)
            Task {
                await followManager.backfillMissingTeamSportKeys14514()
            }
            if hasLeftSportsTab14338 {
                hasLeftSportsTab14338 = false
                performReturnReload14338()
            } else {
                syncPinnedSnapshot()
                reconcileTabStability14338()
            }
            AnalyticsService.trackScreen(name: "feed", type: "feed")
        }
        .onChange(of: navCoordinator.selectedTab) { oldTab, newTab in
            if oldTab == .feed && newTab != .feed {
                hasLeftSportsTab14338 = true
            } else if oldTab != .feed && newTab == .feed && hasLeftSportsTab14338 {
                hasLeftSportsTab14338 = false
                performReturnReload14338()
            }
        }
        .onChange(of: scenePhase) { _, newPhase in
            switch newPhase {
            case .background:
                leftToBackground14338 = true
            case .active:
                guard leftToBackground14338 else { break }
                leftToBackground14338 = false
                if !hasLeftSportsTab14338 {
                    performReturnReload14338()
                }
            default:
                break
            }
        }
        .onChange(of: selectedCategory) { _, _ in
            syncPinnedSnapshot()
            tabStability14338.resetForExplicitReload(preserveCategories: true)
            reconcileTabStability14338()
        }
        .onChange(of: pinManager.identityGeneration) { _, _ in
            syncPinnedSnapshot()
        }
        .task {
            // Route every load through the single owned rail (L2-211 Item 1 / C73):
            // (re)appearance re-arms after a prior stop, then supersedes any prior
            // owned load.
            vm.viewDidStart()
            if vm.items.isEmpty {
                // 🔴 Arm the felt-number rail on tab activation with an empty
                // screen (CERT-782): the cold/warm label is claimed now instead of
                // when the first card finally lands, and a Sports load that renders
                // nothing reports `no_card` rather than nothing at all. Guarded on
                // `items.isEmpty` because a tab switch back to a populated Sports
                // stamps no new render generation to settle the arm with.
                ScreenTimingSession.armScreen(surface: ScreenTimingSurface.sports)
            }
            await vm.startLoad()
        }
        .task(id: selectedDayID) {
            let pill = selectedDayPill14515
            guard !pill.isToday else { return }
            await vm.loadSportsDayIfNeeded(pill, calendar: dayRowCalendar14515)
        }
        .onChange(of: vm.loading) { _, loading in
            guard !loading, vm.items.isEmpty else { return }
            ScreenTimingSession.reportOutcome(
                surface: ScreenTimingSurface.sports,
                outcome: vm.error == nil ? "empty" : "error"
            )
        }
        .onChange(of: vm.firstRenderGeneration) { _, _ in
            // Generation-keyed acknowledgement (L2-211 Item 2 / C73): fires when the
            // view model stamps a new render token even if the refresh retains the
            // same card IDs (SwiftUI would not re-run `onAppear` for those rows).
            handleModelUpdate14338()
            emitSportsFirstRenderIfNeeded()
        }
        .onChange(of: vm.mainAnswered) { _, answered in
            guard answered else { return }
            handleModelUpdate14338()
        }
        .onChange(of: vm.items.map(\.id)) { _, _ in
            followManager.backfillSportKeysFromEvents14514(vm.items)
            handleModelUpdate14338()
        }
        .onChange(of: followManager.subjects) { _, newSubjects in
            let allGroups = (
                SportsLeagueBands401B.grouped(vm.filteredLiveNow(for: selectedCategory), band: .live)
                    + SportsLeagueBands401B.grouped(vm.filteredUpcoming(for: selectedCategory), band: .upcoming)
                    + SportsLeagueBands401B.grouped(vm.filteredJustHappened(for: selectedCategory), band: .justHappened)
            )
            tabStability14338.applyNewlyResolvedFollows14514(
                allGroupsAcrossBands: allGroups,
                followedSubjects: newSubjects,
                pinnedEventIDs: pinManager.pinnedEventIDs,
                sportAffinities: effectiveAffinities14338,
                userOverrides: expansionStore14338.loadOverrides()
            )
            reconcileTabStability14338()
        }
        .onChange(of: vm.groupedItems.map(\.id)) { _, _ in
            handleModelUpdate14338()
        }
        .onChange(of: vm.siblingsPending) { _, _ in
            handleModelUpdate14338()
        }
        .onDisappear {
            // Cancel + join the owned load and its siblings, invalidate the load
            // generation, and stop the timer so a timer-driven refresh already in
            // flight can't mutate state after the tab closes (L2-211 Item 1 / C73).
            hasLeftSportsTab14338 = true
            vm.viewDidStop()
            ScreenTimingSession.disarmScreen(surface: ScreenTimingSurface.sports)
        }
        // The orientation observer that used to live here drove
        // `landscapeColumns`, which nothing read (#3723). #3709 replaced this
        // view's column count with a `GeometryReader` and left the dead state
        // behind; deleting it removes the last live `UIScreen.main.bounds` read
        // on a layout path here — gotcha #27, the Stage Manager trap, which
        // measures the SCREEN and not the window.
        // #10090 — a pushed page covers the list without making this stack
        // disappear, so the live refresh pauses here and catches up on return.
        .onChange(of: path.isEmpty) { _, visible in
            if visible {
                Task { await vm.feedUncovered() }
            } else {
                vm.feedCovered()
            }
        }
        .onChange(of: vm.liveCount) { _, count in
            navCoordinator.liveGameCount = count
        }
        .onChange(of: navCoordinator.pendingRoute, initial: true) { _, _ in
            if navCoordinator.selectedTab == .feed,
               let route = navCoordinator.consumeRoute() {
                path.append(route)
            }
        }
    }

    // MARK: - Feed List

    // MARK: - iPad Grid

    /// Width available to the iPad card grid, in points. 0 until the first
    /// geometry pass resolves, which `DiscoverMasonry` reads as one column
    /// (#3709).
    @State private var gridWidth: CGFloat = 0

    private var pinnedItems: [FeedItem] { pinnedItems(for: selectedCategory) }

    private func syncPinnedSnapshot() {
        pinnedSnapshot = SportsPinnedSnapshot13669(
            eventIDs: pinManager.pinnedEventIDs,
            futuresIDs: pinManager.pinnedFuturesIDs
        )
    }

    private func livePinnedItems(for categoryID: String) -> [FeedItem] {
        let activeSnapshot = pinnedSnapshot ?? SportsPinnedSnapshot13669(
            eventIDs: pinManager.pinnedEventIDs,
            futuresIDs: pinManager.pinnedFuturesIDs
        )
        return activeSnapshot.pinnedItems(in: vm.filteredItems(for: categoryID))
    }

    private func pinnedItems(for categoryID: String) -> [FeedItem] {
        if tabStability14338.hasLockedBands {
            return vm.filteredItems(tabStability14338.lockedPinnedItems, for: categoryID)
        }
        return livePinnedItems(for: categoryID)
    }

    /// #11288 — see `FeedViewModel.tabState`.
    private var tabState: SportsTabState {
        let pinnedHere = !pinnedItems.isEmpty
        return vm.tabState(
            for: selectedCategory,
            pinnedAnywhere: pinnedHere || !pinnedItems(for: "all").isEmpty,
            pinnedInCategory: pinnedHere
        )
    }

    private func feedList(_ state: SportsTabState) -> some View {
        List {
            // #14341: non-blocking refresh-failure notice moved out of row 0 into
            // `.safeAreaInset(edge: .bottom)` so showing it never shoves the day
            // row, league chips, or pinned/live cards down.

            // Day row (Yesterday .. weekend) above league & category chips (#14515)
            Section {
                VStack(spacing: 4) {
                    SportsDayPickerRow14515(
                        pills: dayPills14515,
                        selectedDayID: $selectedDayID
                    )
                    .fixedSize(horizontal: false, vertical: true)
                    SportFilterChips(
                        selectedCategory: $selectedCategory,
                        items: chipItemsForCurrentDay14515,
                        now: dayRowNow14515,
                        calendar: dayRowCalendar14515,
                        lockedCategories: (selectedDayPill14515.isToday && tabStability14338.hasLockedCategories)
                            ? tabStability14338.lockedCategories
                            : nil
                    ) { route in
                        path.append(route)
                    }
                    .fixedSize(horizontal: false, vertical: true)
                }
                .listRowInsets(EdgeInsets())
                .listRowBackground(Color.clear)
                .listRowSeparator(.hidden)
            }

            if !selectedDayPill14515.isToday {
                nonTodayDaySections14515(day: selectedDayPill14515)
            } else {
                if case .nothingToShow(let refreshFailed) = state {
                    Section {
                        VStack(spacing: 12) {
                            Text(refreshFailed ? "Couldn't load games" : "No games to show right now")
                                .font(.headline)
                                .multilineTextAlignment(.center)
                            Button("Retry") {
                                performExplicitReload14338()
                            }
                            .buttonStyle(.borderedProminent)
                        }
                        .frame(maxWidth: .infinity)
                        .padding(.vertical, 24)
                        .listRowBackground(Color.clear)
                        .noteReviewPromptTrouble12304(when: refreshFailed)
                    }
                } else if case .nothingInCategory(let stillLoading) = state {
                    Section {
                        if stillLoading {
                            HStack(spacing: 8) {
                                ProgressView()
                                Text("Loading games…")
                                    .font(.subheadline)
                                    .foregroundStyle(DS.textSecondaryReadable)
                            }
                            .frame(maxWidth: .infinity)
                            .accessibilityElement(children: .combine)
                        } else {
                            VStack(spacing: 12) {
                                Text("Nothing to show for \(categoryName) right now")
                                    .font(.headline)
                                    .multilineTextAlignment(.center)
                                Button("Show All") { selectedCategory = "all" }
                                    .buttonStyle(.bordered)
                            }
                            .frame(maxWidth: .infinity)
                            .padding(.vertical, 24)
                        }
                    }
                    .listRowBackground(Color.clear)
                }

                if !pinnedItems.isEmpty {
                    feedSection(title: "Pinned", systemImage: "bookmark.fill", imageColor: .orange, items: pinnedItems)
                }

                // Auto-surface active (`in_play` / `delayed`) golf tournaments near the top
                // of Sports during Thursday–Sunday play (#16771).
                let pinnedKeys = Set(pinnedItems.map(\.id))
                let liveGolfTournaments = vm.filteredLiveGolfTournaments(for: selectedCategory)
                    .filter { !pinnedKeys.contains($0.id) }
                if !liveGolfTournaments.isEmpty {
                    liveGolfSection16771(liveGolfTournaments)
                }

                let live = vm.filteredLiveNow(for: selectedCategory)
                let up = vm.filteredUpcoming(for: selectedCategory)
                let happened = vm.filteredJustHappened(for: selectedCategory)
                let freshLiveGroups = SportsLeagueBands401B.grouped(live, band: .live)
                let freshUpGroups = SportsLeagueBands401B.grouped(up, band: .upcoming)
                let freshHappenedGroups = SportsLeagueBands401B.grouped(happened, band: .justHappened)
                let liveGroups = tabStability14338.hasLockedBands ? tabStability14338.lockedLiveGroups : freshLiveGroups
                let upGroups = tabStability14338.hasLockedBands ? tabStability14338.lockedUpcomingGroups : freshUpGroups
                let happenedGroups = tabStability14338.hasLockedBands ? tabStability14338.lockedJustHappenedGroups : freshHappenedGroups
                let liveCount = liveGroups.reduce(0) { $0 + $1.items.count }
                let upCount = upGroups.reduce(0) { $0 + $1.items.count }
                let happenedCount = happenedGroups.reduce(0) { $0 + $1.items.count }
                let allGroups = liveGroups + upGroups + happenedGroups
                let openStateByLeague = resolvedLeagueOpenState14338(allGroups: allGroups)
                let shelfLimit = sizeClass == .regular ? nil : SportsFuturesShelf13013.maxCompactShelfCards
                let freshShelfCards = vm.filteredFuturesShelfCards(for: selectedCategory, limit: shelfLimit)
                let freshShelfLeads = vm.futuresShelfLeads(for: selectedCategory)
                let shelfCards = tabStability14338.hasLockedShelf ? tabStability14338.lockedShelfCards : freshShelfCards
                let shelfLeads = tabStability14338.hasLockedShelf ? tabStability14338.lockedShelfLeads : freshShelfLeads

                if shelfLeads, !shelfCards.isEmpty {
                    futuresShelfSection(cards: shelfCards)
                }

                if !liveGroups.isEmpty {
                    // live/048 + 401:B + #14338 — open leagues first (big-leagues order), then closed 1-line rows.
                    bandedSections(
                        band: .live,
                        groups: liveGroups,
                        allGroupsForLock: allGroups,
                        openStateByLeague: openStateByLeague,
                        title: EventState.liveSectionTitle(hasSuspended: vm.filteredLiveNowHasSuspended(for: selectedCategory)),
                        systemImage: "circle.fill",
                        imageColor: .red,
                        totalCount: liveCount
                    )
                }

                if !upGroups.isEmpty {
                    bandedSections(
                        band: .upcoming,
                        groups: upGroups,
                        allGroupsForLock: allGroups,
                        openStateByLeague: openStateByLeague,
                        title: "Upcoming",
                        systemImage: "calendar",
                        imageColor: .blue,
                        totalCount: upCount
                    )
                }

                if !happenedGroups.isEmpty {
                    bandedSections(
                        band: .justHappened,
                        groups: happenedGroups,
                        allGroupsForLock: allGroups,
                        openStateByLeague: openStateByLeague,
                        title: "Just Happened",
                        systemImage: "clock.arrow.circlepath",
                        imageColor: .secondary,
                        totalCount: happenedCount
                    )
                }

                // #14515 (`584: B` #5 + `593`): futures shelf leaves the bottom on game nights;
                // only leading shelf on a quiet day stays. Today ends cleanly with closing line + Search row.
                // #15300: never draw an incomplete/short list as the whole list.
                if case .content = state {
                    let loadedCount = liveCount + upCount + happenedCount
                    let holdReturnFooter = tabStability14338.hasLockedBands && vm.siblingsPending
                    let isShortList = holdReturnFooter
                        ? tabStability14338.lockedIsShortList
                        : (vm.siblingsPending || !vm.isGamesListComplete)
                    let shortListTotal = holdReturnFooter
                        ? (selectedCategory == "all" ? tabStability14338.lockedServerGamesTotal : nil)
                        : ((selectedCategory == "all") ? vm.serverGamesTotal : nil)
                    let showShortListNotice = holdReturnFooter
                        ? tabStability14338.lockedShowShortListNotice
                        : (!vm.siblingsPending && isShortList)
                    dayFooterSection14515(
                        pill: selectedDayPill14515,
                        count: loadedCount,
                        truncated: isShortList,
                        shortListTotal: shortListTotal,
                        showShortListNotice: showShortListNotice
                    )
                }
            }
        }
        #if os(iOS)
        .listStyle(.insetGrouped)
        .contentMargins(.top, 4, for: .scrollContent)
        #endif
        .safeAreaInset(edge: .bottom, spacing: 0) {
            if vm.refreshFailed, state != .nothingToShow(refreshFailed: true) {
                let icon = Image(systemName: "wifi.exclamationmark")
                    .font(.title3)
                    .foregroundStyle(.orange)
                let title = Text("Showing recent games")
                    .font(.caption.weight(.semibold))
                    .fixedSize(horizontal: false, vertical: true)
                let subtitle = Text("Couldn't refresh. Pull down or retry")
                    .font(.caption2)
                    .foregroundStyle(DS.textSecondaryReadable)
                    .fixedSize(horizontal: false, vertical: true)
                let retryButton = Button("Retry") {
                    performExplicitReload14338()
                }
                .font(.caption.weight(.semibold))
                .foregroundStyle(.blue)
                .buttonStyle(.borderless)
                .fixedSize(horizontal: true, vertical: false)
                .frame(minHeight: 44)
                .accessibilityIdentifier("sports-stale-retry-button")

                Group {
                    if dynamicTypeSize.isAccessibilitySize {
                        VStack(alignment: .leading, spacing: 6) {
                            HStack(alignment: .firstTextBaseline, spacing: 8) {
                                icon
                                title
                            }
                            subtitle
                            retryButton
                        }
                        .frame(maxWidth: .infinity, alignment: .leading)
                    } else {
                        HStack(spacing: 12) {
                            icon
                            VStack(alignment: .leading, spacing: 2) {
                                title
                                subtitle
                            }
                            Spacer(minLength: 8)
                            retryButton
                        }
                    }
                }
                .padding(.horizontal, 12)
                .padding(.vertical, 8)
                .background(
                    Color.cardBackground
                        .overlay(Color.orange.opacity(0.08))
                )
                .clipShape(RoundedRectangle(cornerRadius: 12))
                .overlay(
                    RoundedRectangle(cornerRadius: 12)
                        .stroke(Color.barTrack.opacity(0.45), lineWidth: 1)
                )
                .shadow(color: .black.opacity(0.08), radius: 6, y: 2)
                .padding(.horizontal)
                .padding(.vertical, 6)
                .accessibilityElement(children: .combine)
                .accessibilityLabel("Showing recent games. Couldn't refresh.")
                .accessibilityHint("Double-tap Retry to reload the latest games")
                .accessibilityIdentifier("sports-stale-retry-banner")
                .noteReviewPromptTrouble12304()
            }
        }
        .refreshable {
            let day = selectedDayPill14515
            if !day.isToday {
                await vm.loadSportsDayIfNeeded(day, calendar: dayRowCalendar14515, force: true)
            } else {
                pendingExplicitRebuild14338 = true
                vm.viewDidStart()
                await vm.startLoad()
                if vm.refreshFailed {
                    pendingExplicitRebuild14338 = false
                } else if pendingExplicitRebuild14338 || vm.mainAnswered {
                    pendingExplicitRebuild14338 = false
                    syncPinnedSnapshot()
                    tabStability14338.resetForExplicitReload()
                    reconcileTabStability14338()
                }
            }
            #if os(iOS)
            UIImpactFeedbackGenerator(style: .light).impactOccurred()
            #endif
        }
    }

    private var effectiveAffinities14338: [String: Double] {
        sportAffinitiesOverride14338 ?? SportsInterestsCache14338.shared.loadTileAffinities()
    }

    private func resolvedLeagueOpenState14338(allGroups: [SportsLeagueGroup401B]) -> [String: Bool] {
        let overrides = expansionStore14338.loadOverrides()
        if tabStability14338.hasLockedSession || !tabStability14338.leagueOpenState.isEmpty {
            var resolved = tabStability14338.leagueOpenState
            let freshState = tabStability14338.hasLockedSession
                ? [:]
                : SportsLeagueVisibility14338.resolvedOpenState(
                    allGroupsAcrossBands: allGroups,
                    followedSubjects: followManager.subjects,
                    pinnedEventIDs: pinManager.pinnedEventIDs,
                    sportAffinities: effectiveAffinities14338,
                    userOverrides: overrides
                )
            for group in allGroups {
                let key = SportsLeagueVisibility14338.normalizedKey(group.leagueKey)
                if resolved[key] == nil {
                    resolved[key] = tabStability14338.hasLockedSession
                        ? (overrides[key] ?? false)
                        : (freshState[key] ?? false)
                }
            }
            return resolved
        }
        return SportsLeagueVisibility14338.resolvedOpenState(
            allGroupsAcrossBands: allGroups,
            followedSubjects: followManager.subjects,
            pinnedEventIDs: pinManager.pinnedEventIDs,
            sportAffinities: effectiveAffinities14338,
            userOverrides: overrides
        )
    }

    private func handleModelUpdate14338() {
        if pendingExplicitRebuild14338 && vm.mainAnswered && !vm.refreshFailed {
            pendingExplicitRebuild14338 = false
            syncPinnedSnapshot()
            tabStability14338.resetForExplicitReload()
            reconcileTabStability14338(afterReturn: false)
            return
        }
        if pendingReturnReconcile14338 {
            guard vm.mainAnswered && !vm.siblingsPending && !vm.refreshFailed else {
                // Keep painted layout stationary while the return refresh's backfill is in flight.
                return
            }
            pendingReturnReconcile14338 = false
            syncPinnedSnapshot()
            reconcileTabStability14338(afterReturn: true)
            return
        }
        reconcileTabStability14338(afterReturn: false)
    }

    private func performReturnReload14338() {
        pendingReturnReconcile14338 = true
        vm.viewDidStart()
        Task { @MainActor in
            await vm.startLoad()
            if vm.refreshFailed {
                pendingReturnReconcile14338 = false
                reconcileTabStability14338(afterReturn: false)
            } else if pendingReturnReconcile14338 && vm.mainAnswered && !vm.siblingsPending {
                handleModelUpdate14338()
            } else if pendingReturnReconcile14338 {
                // Bounded fallback: ensure any category/follow updates made during a stalled
                // return reload are reconciled once `startLoad()` completes.
                pendingReturnReconcile14338 = false
                syncPinnedSnapshot()
                reconcileTabStability14338(afterReturn: vm.mainAnswered)
            }
        }
    }

    private func performExplicitReload14338() {
        pendingExplicitRebuild14338 = true
        pendingReturnReconcile14338 = false
        vm.viewDidStart()
        Task { @MainActor in
            await vm.startLoad()
            if vm.refreshFailed {
                pendingExplicitRebuild14338 = false
            } else if pendingExplicitRebuild14338 && vm.mainAnswered {
                handleModelUpdate14338()
            }
        }
    }

    private func reconcileTabStability14338(afterReturn: Bool = false) {
        let liveGroups = SportsLeagueBands401B.grouped(vm.filteredLiveNow(for: selectedCategory), band: .live)
        let upGroups = SportsLeagueBands401B.grouped(vm.filteredUpcoming(for: selectedCategory), band: .upcoming)
        let happenedGroups = SportsLeagueBands401B.grouped(vm.filteredJustHappened(for: selectedCategory), band: .justHappened)
        let shelfLimit = sizeClass == .regular ? nil : SportsFuturesShelf13013.maxCompactShelfCards
        let freshCards = vm.filteredFuturesShelfCards(for: selectedCategory, limit: shelfLimit)
        let freshLeads = vm.futuresShelfLeads(for: selectedCategory)
        let freshCategories = SportFilterChips.orderedCategories(
            items: vm.items,
            now: dayRowNow14515,
            calendar: dayRowCalendar14515
        )
        let freshPinnedItems = livePinnedItems(for: "all")
        let freshIsShortList = vm.siblingsPending || !vm.isGamesListComplete
        let freshShowShortListNotice = !vm.siblingsPending && freshIsShortList
        let overrides = expansionStore14338.loadOverrides()
        if afterReturn {
            tabStability14338.reconcileAfterReturn(
                liveGroups: liveGroups,
                upcomingGroups: upGroups,
                justHappenedGroups: happenedGroups,
                followedSubjects: followManager.subjects,
                pinnedEventIDs: pinManager.pinnedEventIDs,
                sportAffinities: effectiveAffinities14338,
                userOverrides: overrides,
                freshShelfCards: freshCards,
                freshShelfLeads: freshLeads,
                freshCategories: freshCategories,
                freshPinnedItems: freshPinnedItems,
                freshIsShortList: freshIsShortList,
                freshServerGamesTotal: vm.serverGamesTotal,
                freshShowShortListNotice: freshShowShortListNotice,
                siblingsPending: vm.siblingsPending,
                mainAnswered: vm.mainAnswered
            )
        } else {
            tabStability14338.reconcile(
                liveGroups: liveGroups,
                upcomingGroups: upGroups,
                justHappenedGroups: happenedGroups,
                followedSubjects: followManager.subjects,
                pinnedEventIDs: pinManager.pinnedEventIDs,
                sportAffinities: effectiveAffinities14338,
                userOverrides: overrides,
                freshShelfCards: freshCards,
                freshShelfLeads: freshLeads,
                freshCategories: freshCategories,
                freshPinnedItems: freshPinnedItems,
                freshIsShortList: freshIsShortList,
                freshServerGamesTotal: vm.serverGamesTotal,
                freshShowShortListNotice: freshShowShortListNotice,
                siblingsPending: vm.siblingsPending,
                mainAnswered: vm.mainAnswered
            )
        }
    }

    private func toggleLeague14338(_ leagueKey: String, allGroups _: [SportsLeagueGroup401B]) {
        if !selectedDayPill14515.isToday {
            let normalized = SportsLeagueVisibility14338.normalizedKey(leagueKey)
            let currentOpen: Bool
            if case .loaded(let response) = vm.dayFeedStates[selectedDayPill14515.dayISO] {
                let dayItems = SportsDayRow14515.filteredDayItems(response.items, categoryID: selectedCategory)
                let dayGroups = SportsDayRow14515.leagueGroups(items: dayItems)
                let openState = SportsLeagueVisibility14338.resolvedOpenState(
                    allGroupsAcrossBands: dayGroups,
                    followedSubjects: followManager.subjects,
                    pinnedEventIDs: pinManager.pinnedEventIDs,
                    sportAffinities: effectiveAffinities14338,
                    userOverrides: expansionStore14338.loadOverrides()
                )
                currentOpen = openState[normalized] ?? false
            } else {
                currentOpen = false
            }
            expansionStore14338.setExpanded(!currentOpen, forLeagueKey: normalized)
            dayExpansionTick14515 &+= 1
            return
        }
        if !tabStability14338.hasLockedSession {
            reconcileTabStability14338()
        }
        tabStability14338.toggleLeague(leagueKey, store: expansionStore14338)
    }

    // MARK: - Day Row Helpers (#14515)

    private var dayRowCalendar14515: Calendar {
        dayRowCalendarOverride14515 ?? .current
    }

    private var dayRowNow14515: Date {
        dayRowNowOverride14515 ?? Date()
    }

    private var dayPills14515: [SportsDayPill14515] {
        SportsDayRow14515.pills(now: dayRowNow14515, calendar: dayRowCalendar14515)
    }

    private var selectedDayPill14515: SportsDayPill14515 {
        dayPills14515.first(where: { $0.id == selectedDayID })
            ?? dayPills14515.first(where: \.isToday)
            ?? SportsDayPill14515(
                id: selectedDayID,
                dayISO: selectedDayID,
                shortLabel: "Today",
                accessibilityLabel: "Today",
                closingDayName: "Today",
                kind: .today
            )
    }

    private var chipItemsForCurrentDay14515: [FeedItem] {
        let day = selectedDayPill14515
        guard !day.isToday else { return vm.items }
        if case .loaded(let response) = vm.dayFeedStates[day.dayISO] {
            return response.items
        }
        return vm.items
    }

    @ViewBuilder
    private func nonTodayDaySections14515(day: SportsDayPill14515) -> some View {
        let _ = dayExpansionTick14515
        switch vm.dayFeedStates[day.dayISO] {
        case .loading, nil:
            Section {
                HStack(spacing: 8) {
                    ProgressView()
                    Text("Loading games…")
                        .font(.subheadline)
                        .foregroundStyle(DS.textSecondaryReadable)
                }
                .frame(maxWidth: .infinity)
                .padding(.vertical, 20)
                .listRowBackground(Color.clear)
                .listRowSeparator(.hidden)
            }

        case .failed:
            Section {
                VStack(spacing: 12) {
                    Text("Couldn't load games")
                        .font(.subheadline)
                        .foregroundStyle(DS.textSecondaryReadable)
                        .multilineTextAlignment(.center)
                    Button("Retry") {
                        Task { await vm.loadSportsDayIfNeeded(day, calendar: dayRowCalendar14515, force: true) }
                    }
                    .buttonStyle(.borderedProminent)
                }
                .frame(maxWidth: .infinity)
                .padding(.vertical, 20)
                .listRowBackground(Color.clear)
                .listRowSeparator(.hidden)
            }

        case .loaded(let response):
            let dayItems = SportsDayRow14515.filteredDayItems(response.items, categoryID: selectedCategory)
            let dayGroups = SportsDayRow14515.leagueGroups(items: dayItems)
            let openStateByLeague = SportsLeagueVisibility14338.resolvedOpenState(
                allGroupsAcrossBands: dayGroups,
                followedSubjects: followManager.subjects,
                pinnedEventIDs: pinManager.pinnedEventIDs,
                sportAffinities: effectiveAffinities14338,
                userOverrides: expansionStore14338.loadOverrides()
            )
            let bandTitle = day.kind == .past ? "Finals" : day.closingDayName
            let bandIcon = day.kind == .past ? "clock.arrow.circlepath" : "calendar"
            let bandColor: Color = day.kind == .past ? .secondary : .blue

            if !dayGroups.isEmpty {
                bandedSections(
                    band: .dayBiggestFirst,
                    groups: dayGroups,
                    allGroupsForLock: dayGroups,
                    openStateByLeague: openStateByLeague,
                    title: bandTitle,
                    systemImage: bandIcon,
                    imageColor: bandColor,
                    totalCount: dayItems.count
                )
            }

            dayFooterSection14515(pill: day, count: dayItems.count, truncated: response.truncated)
        }
    }

    @ViewBuilder
    private func dayFooterSection14515(
        pill: SportsDayPill14515,
        count: Int,
        truncated: Bool = false,
        shortListTotal: Int? = nil,
        showShortListNotice: Bool = false
    ) -> some View {
        Section {
            Button {
                navCoordinator.selectedTab = .search
                navCoordinator.requestSearchFocus()
            } label: {
                HStack(spacing: 10) {
                    Image(systemName: "magnifyingglass")
                        .font(.subheadline.weight(.semibold))
                        .foregroundStyle(.blue)
                    Text(SportsDayRow14515.searchRowTitle)
                        .font(.subheadline.weight(.medium))
                        .foregroundStyle(.primary)
                        .lineLimit(1)
                    Spacer(minLength: 8)
                    Image(systemName: "chevron.right")
                        .font(.caption2.weight(.semibold))
                        .foregroundStyle(DS.textSecondaryReadable)
                }
                .frame(maxWidth: .infinity, minHeight: 44, alignment: .leading)
                .contentShape(Rectangle())
            }
            .buttonStyle(.plain)
            .accessibilityIdentifier("sports.daySearchRow")
        } footer: {
            if showShortListNotice {
                HStack(spacing: 8) {
                    Text(
                        (shortListTotal ?? 0) > count
                            ? "Showing \(count) of \(shortListTotal!) games"
                            : "Couldn't load the full list"
                    )
                    .font(.footnote)
                    .foregroundStyle(DS.textSecondaryReadable)
                    .fixedSize(horizontal: false, vertical: true)
                    Spacer(minLength: 8)
                    Button("Try again") {
                        performExplicitReload14338()
                    }
                    .font(.footnote.weight(.semibold))
                    .foregroundStyle(.blue)
                    .buttonStyle(.borderless)
                    .fixedSize(horizontal: true, vertical: false)
                }
                .padding(.top, 4)
                .accessibilityElement(children: .contain)
                .accessibilityIdentifier("sports.shortListNotice")
            } else if let closingLine = SportsDayRow14515.closingLine(for: pill, count: count, truncated: truncated) {
                Text(closingLine)
                    .font(.footnote)
                    .foregroundStyle(DS.textSecondaryReadable)
                    .padding(.top, 4)
                    .accessibilityIdentifier("sports.dayClosingLine")
            }
        }
    }

    private var categoryName: String {
        sportCategories.first { $0.id == selectedCategory }?.name ?? "this sport"
    }

    /// Emit the on-screen first-render milestone once per render generation (L2-211
    /// Item 2 / C73), when the first renderable Sports card appears OR when the view
    /// model stamps a new render token (a same-id refresh that retains its rows). The
    /// once-only guard keys on the token's IMMUTABLE generation id — not a boolean an
    /// `onAppear` refire could desync — and BOTH the elapsed time and the item count
    /// reported come from that frozen token, never a live `vm.items.count` a later
    /// backfill merge or a superseding load could have changed. An empty successful
    /// main stamps no token, so it emits nothing; the per-stage data-ready milestone
    /// (model assignment) stays distinct from this on-screen first-card render.
    private func emitSportsFirstRenderIfNeeded() {
        guard let decision = SportsFirstRender.generationDecision(
            generation: vm.firstRenderGeneration,
            lastEmittedGenerationId: lastEmittedRenderGenerationId,
            now: Date()
        ) else { return }
        lastEmittedRenderGenerationId = decision.generation.generation
        AnalyticsService.trackSportsFirstRender(
            firstRenderMs: decision.ms,
            itemCount: decision.generation.itemCount
        )
    }

    // MARK: - Section Builders

    @ViewBuilder
    private func bandedSections(
        band _: SportsBandKind401B,
        groups: [SportsLeagueGroup401B],
        allGroupsForLock: [SportsLeagueGroup401B],
        openStateByLeague: [String: Bool],
        title: String,
        systemImage: String,
        imageColor: Color,
        totalCount: Int
    ) -> some View {
        let partitioned = SportsLeagueVisibility14338.partitionedForBand(groups, openStateByLeague: openStateByLeague)
        let openGroups = partitioned.open
        let closedGroups = partitioned.closed

        if sizeClass == .regular && !dynamicTypeSize.isAccessibilitySize {
            let blocks = SportsRegularGridLayout13869.blocks(from: openGroups)
            ForEach(Array(blocks.enumerated()), id: \.element.id) { index, block in
                switch block {
                case .singletons(_, let singletonGroups):
                    Section {
                        regularSingletonsBody(singletonGroups, allGroupsForLock: allGroupsForLock)
                    } header: {
                        if index == 0 {
                            bandHeaderRow(
                                title: title,
                                systemImage: systemImage,
                                imageColor: imageColor,
                                count: totalCount
                            )
                        }
                    }
                case .league(let group):
                    Section {
                        sectionItemsBody(group.items)
                    } header: {
                        VStack(alignment: .leading, spacing: 6) {
                            if index == 0 {
                                bandHeaderRow(
                                    title: title,
                                    systemImage: systemImage,
                                    imageColor: imageColor,
                                    count: totalCount
                                )
                            }
                            leagueHeaderRow(group, isExpanded: true, allGroupsForLock: allGroupsForLock)
                        }
                    }
                }
            }
        } else {
            ForEach(Array(openGroups.enumerated()), id: \.element.id) { index, group in
                Section {
                    sectionItemsBody(group.items)
                } header: {
                    VStack(alignment: .leading, spacing: 6) {
                        if index == 0 {
                            bandHeaderRow(
                                title: title,
                                systemImage: systemImage,
                                imageColor: imageColor,
                                count: totalCount
                            )
                        }
                        leagueHeaderRow(group, isExpanded: true, allGroupsForLock: allGroupsForLock)
                    }
                }
            }
        }

        if !closedGroups.isEmpty {
            Section {
                ForEach(closedGroups) { group in
                    closedLeagueRow(group, allGroupsForLock: allGroupsForLock)
                }
            } header: {
                if openGroups.isEmpty {
                    bandHeaderRow(
                        title: title,
                        systemImage: systemImage,
                        imageColor: imageColor,
                        count: totalCount
                    )
                }
            }
        }
    }

    private func regularColumnCount(for itemCount: Int) -> Int {
        let baseColumns = DiscoverMasonry.listColumnCount(availableWidth: gridWidth)
        guard !dynamicTypeSize.isAccessibilitySize else { return 1 }
        return SportsRegularGridLayout13869.effectiveColumnCount(
            baseColumns: baseColumns,
            itemCount: itemCount
        )
    }

    private func regularSingletonsBody(_ groups: [SportsLeagueGroup401B], allGroupsForLock: [SportsLeagueGroup401B]) -> some View {
        let columnCount = regularColumnCount(for: groups.count)
        let masonryColumns = DiscoverMasonry.columns(
            cardCount: groups.count,
            columnCount: columnCount
        )
        return HStack(alignment: .top, spacing: DiscoverMasonry.listCardSpacing) {
            ForEach(Array(masonryColumns.enumerated()), id: \.offset) { _, indices in
                VStack(alignment: .leading, spacing: DiscoverMasonry.listCardSpacing) {
                    ForEach(indices, id: \.self) { idx in
                        let group = groups[idx]
                        if let item = group.items.first {
                            VStack(alignment: .leading, spacing: 6) {
                                leagueHeaderRow(group, isExpanded: true, allGroupsForLock: allGroupsForLock)
                                    .padding(.horizontal, 4)
                                gridCard(item)
                                    .onAppear { emitSportsFirstRenderIfNeeded() }
                            }
                        }
                    }
                }
                .frame(maxWidth: .infinity, alignment: .topLeading)
            }
        }
        .onGeometryChange(for: CGFloat.self) { $0.size.width } action: { newWidth in
            if newWidth > 0 {
                gridWidth = newWidth
            }
        }
        .listRowInsets(EdgeInsets(top: 6, leading: 4, bottom: 10, trailing: 4))
        .listRowBackground(Color.clear)
        .listRowSeparator(.hidden)
    }

    private func feedSection(title: String, systemImage: String, imageColor: Color, items: [FeedItem]) -> some View {
        Section {
            sectionItemsBody(items)
        } header: {
            bandHeaderRow(title: title, systemImage: systemImage, imageColor: imageColor, count: items.count)
        }
    }

    @ViewBuilder
    private func sectionItemsBody(_ items: [FeedItem]) -> some View {
        if sizeClass == .regular {
            // iPad: multi-column masonry with context menu for pin.
            //
            // #3709 — see `DiscoverMasonry`. `LazyVGrid` lays out in ROWS
            // and pads every cell to the tallest in its row; `items` mixes
            // the tall `EventCardView` with the short futures strip, so the
            // shorter card in a row carried the surplus as dead space
            // BELOW it.
            let columnCount = regularColumnCount(for: items.count)
            let masonryColumns = DiscoverMasonry.columns(
                cardCount: items.count,
                columnCount: columnCount
            )
            HStack(alignment: .top, spacing: DiscoverMasonry.listCardSpacing) {
                ForEach(Array(masonryColumns.enumerated()), id: \.offset) { _, indices in
                    VStack(spacing: DiscoverMasonry.listCardSpacing) {
                        ForEach(indices, id: \.self) { idx in
                            gridCard(items[idx])
                                .onAppear { emitSportsFirstRenderIfNeeded() }
                        }
                    }
                    .frame(maxWidth: .infinity)
                }
            }
            .onGeometryChange(for: CGFloat.self) { $0.size.width } action: { newWidth in
                if newWidth > 0 {
                    gridWidth = newWidth
                }
            }
            .listRowInsets(EdgeInsets(top: 6, leading: 4, bottom: 10, trailing: 4))
            .listRowBackground(Color.clear)
            .listRowSeparator(.hidden)
        } else {
            ForEach(items) { item in
                feedRow(item)
                    .onAppear { emitSportsFirstRenderIfNeeded() }
                    .swipeActions(edge: .trailing, allowsFullSwipe: true) {
                        pinSwipeButton(item)
                    }
            }
        }
    }

    private func bandHeaderRow(
        title: String,
        systemImage: String,
        imageColor: Color,
        count: Int
    ) -> some View {
        SectionBandHeaderView(
            title: title,
            systemImage: systemImage,
            imageColor: imageColor,
            count: count
        )
    }

    private func leagueHeaderRow(
        _ group: SportsLeagueGroup401B,
        isExpanded: Bool,
        allGroupsForLock: [SportsLeagueGroup401B]
    ) -> some View {
        Button {
            toggleLeague14338(group.leagueKey, allGroups: allGroupsForLock)
        } label: {
            HStack(spacing: 6) {
                Image(systemName: group.systemImage)
                    .font(.footnote.weight(.semibold))
                    .foregroundStyle(DS.textSecondaryReadable)
                    .dynamicTypeSize(...DynamicTypeSize.accessibility3)
                Text(group.title)
                    .font(.footnote.weight(.bold))
                    .foregroundStyle(.primary)
                    .textCase(nil)
                    .lineLimit(2)
                    .allowsTightening(true)
                    .minimumScaleFactor(0.75)
                    .fixedSize(horizontal: false, vertical: true)
                    .layoutPriority(1)
                Text("\(group.items.count)")
                    .font(.caption2.weight(.medium))
                    .foregroundStyle(DS.textSecondaryReadable)
                    .dynamicTypeSize(...DynamicTypeSize.accessibility3)
                    .fixedSize()
                Spacer(minLength: 4)
                Image(systemName: isExpanded ? "chevron.down" : "chevron.right")
                    .font(.caption2.weight(.semibold))
                    .foregroundStyle(DS.textSecondaryReadable)
                    .dynamicTypeSize(...DynamicTypeSize.accessibility3)
            }
            .frame(maxWidth: .infinity, minHeight: 44, alignment: .leading)
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .accessibilityElement(children: .combine)
        .accessibilityLabel("\(group.title), \(group.items.count) \(group.items.count == 1 ? "game" : "games")")
        .accessibilityValue(isExpanded ? "Expanded" : "Collapsed")
        .accessibilityHint("Double tap to \(isExpanded ? "collapse" : "expand") \(group.title) games")
        .accessibilityAddTraits(.isHeader)
        .accessibilityIdentifier("sports.leagueToggle.\(group.leagueKey)")
    }

    private func closedLeagueRow(
        _ group: SportsLeagueGroup401B,
        allGroupsForLock: [SportsLeagueGroup401B]
    ) -> some View {
        let summary = SportsLeagueVisibility14338.closedRowSummary(for: group)
        return Button {
            toggleLeague14338(group.leagueKey, allGroups: allGroupsForLock)
        } label: {
            HStack(spacing: 8) {
                Image(systemName: group.systemImage)
                    .font(.footnote.weight(.semibold))
                    .foregroundStyle(DS.textSecondaryReadable)
                    .dynamicTypeSize(...DynamicTypeSize.accessibility3)
                Text(summary)
                    .font(.footnote.weight(.semibold))
                    .foregroundStyle(.primary)
                    .textCase(nil)
                    .lineLimit(dynamicTypeSize.isAccessibilitySize ? 2 : 1)
                    .allowsTightening(true)
                    .minimumScaleFactor(0.72)
                    .frame(maxWidth: .infinity, alignment: .leading)
                Image(systemName: "chevron.right")
                    .font(.caption2.weight(.semibold))
                    .foregroundStyle(DS.textSecondaryReadable)
                    .dynamicTypeSize(...DynamicTypeSize.accessibility3)
            }
            .frame(maxWidth: .infinity, minHeight: 44, alignment: .leading)
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .accessibilityElement(children: .combine)
        .accessibilityLabel(summary)
        .accessibilityValue("Collapsed")
        .accessibilityHint("Double tap to expand \(group.title) games")
        .accessibilityIdentifier("sports.leagueToggle.\(group.leagueKey)")
    }

    // MARK: - Single Futures Shelf (#13013 `246: A` + `256: B`)

    private var compactShelfCardSurface: Color {
        #if os(iOS)
        return Color(uiColor: .secondarySystemGroupedBackground)
        #else
        return Color.cardBackgroundDark
        #endif
    }

    private func liveGolfSection16771(_ items: [FeedItem]) -> some View {
        let hasDelay = items.contains { item in
            guard let t = item.tournament else { return false }
            return t.liveState == .delayed
                || GolfLiveSurfacing16771.isDelayStatus(t.playStatus)
                || GolfLiveSurfacing16771.isDelayStatus(t.scheduleStatus)
        }
        return Section {
            ForEach(items) { item in
                if let tournament = item.tournament {
                    Button {
                        if let slug = tournament.slug, !slug.isEmpty {
                            path.append(Route.golfTournament(slug: slug, name: tournament.name))
                        } else {
                            path.append(Route.golfCategory)
                        }
                    } label: {
                        SportsLiveGolfTournamentCard16771(tournament: tournament)
                    }
                    .buttonStyle(.plain)
                    .contentShape(Rectangle())
                    .onAppear { emitSportsFirstRenderIfNeeded() }
                }
            }
        } header: {
            Label(hasDelay ? "Golf · Delayed" : "Live Golf", systemImage: "figure.golf")
                .foregroundStyle(hasDelay ? Color(hex: "#B45309") : DS.emeraldDark)
                .font(.subheadline)
                .fontWeight(.semibold)
                .textCase(nil)
        }
    }

    private func futuresShelfSection(cards: [SportsFuturesShelf13013.ShelfCard]) -> some View {
        Section {
            if sizeClass == .regular {
                // #3709 — DiscoverMasonry deal for regular iPad/Mac widths.
                let columnCount = regularColumnCount(for: cards.count)
                let masonryColumns = DiscoverMasonry.columns(
                    cardCount: cards.count,
                    columnCount: columnCount
                )
                HStack(alignment: .top, spacing: DiscoverMasonry.listCardSpacing) {
                    ForEach(Array(masonryColumns.enumerated()), id: \.offset) { _, indices in
                        VStack(spacing: DiscoverMasonry.listCardSpacing) {
                            ForEach(indices, id: \.self) { idx in
                                shelfCardBody(cards[idx])
                                    .padding(12)
                                    .background(regularGridCardSurface)
                                    .clipShape(RoundedRectangle(cornerRadius: 12))
                                    .overlay(
                                        RoundedRectangle(cornerRadius: 12)
                                            .stroke(Color.primary.opacity(0.06), lineWidth: 1)
                                    )
                                    .onAppear { emitSportsFirstRenderIfNeeded() }
                            }
                        }
                        .frame(maxWidth: .infinity)
                    }
                }
                .onGeometryChange(for: CGFloat.self) { $0.size.width } action: { newWidth in
                    if newWidth > 0 {
                        gridWidth = newWidth
                    }
                }
                .listRowInsets(EdgeInsets(top: 6, leading: 4, bottom: 10, trailing: 4))
                .listRowBackground(Color.clear)
                .listRowSeparator(.hidden)
            } else {
                ScrollView(.horizontal, showsIndicators: false) {
                    HStack(alignment: .top, spacing: 12) {
                        ForEach(cards) { card in
                            shelfCardBody(card)
                                .padding(12)
                                .frame(width: 286, alignment: .topLeading)
                                .background(compactShelfCardSurface)
                                .clipShape(RoundedRectangle(cornerRadius: 12, style: .continuous))
                                .overlay(
                                    RoundedRectangle(cornerRadius: 12, style: .continuous)
                                        .stroke(Color.primary.opacity(0.07), lineWidth: 1)
                                )
                                .onAppear { emitSportsFirstRenderIfNeeded() }
                        }
                    }
                    .padding(.horizontal, 4)
                    .padding(.vertical, 2)
                }
                .listRowInsets(EdgeInsets(top: 2, leading: 0, bottom: 6, trailing: 0))
                .listRowBackground(Color.clear)
                .listRowSeparator(.hidden)
            }
        } header: {
            HStack(spacing: 6) {
                Label("Futures", systemImage: "chart.bar.fill")
                    .foregroundStyle(.purple)
                    .font(.subheadline)
                    .fontWeight(.semibold)
                    .textCase(nil)
                Text("\(cards.count)")
                    .font(.caption2)
                    .fontWeight(.medium)
                    .foregroundStyle(DS.textSecondaryReadable)
                    .padding(.horizontal, 5)
                    .padding(.vertical, 1)
                    .background(Color.secondary.opacity(0.12))
                    .clipShape(Capsule())
            }
        }
    }

    @ViewBuilder
    private func shelfCardBody(_ card: SportsFuturesShelf13013.ShelfCard) -> some View {
        switch card {
        case .futures(let item, let futures):
            Button {
                AnonymousFunnelCounts608A.shared.recordMarketTapThrough()
                path.append(Route.futuresDetail(id: futures.id))
            } label: {
                FuturesCardView(futures: futures)
            }
            .contentShape(Rectangle())
            .buttonStyle(.plain)
            .contextMenu { cardContextMenu(item) }
        case .tournament(_, let tournament):
            Button {
                if let slug = tournament.slug, !slug.isEmpty {
                    path.append(Route.golfTournament(slug: slug, name: tournament.name))
                } else {
                    path.append(Route.golfCategory)
                }
            } label: {
                SportsShelfTournamentCardView13013(tournament: tournament)
            }
            .contentShape(Rectangle())
            .buttonStyle(.plain)
        case .playoffLadder(let group):
            if let entityName = group.entityName, let stages = group.stages {
                LadderCardView(
                    title: entityName,
                    logoUrl: group.logoUrl,
                    teamColor: group.teamColors?.primary.map { Color(rgb: $0) } ?? DS.emeraldDark,
                    rungs: stages.prefix(5).map { LadderRung(stage: $0) }
                )
            }
        }
    }

    // MARK: - Grid Card (iPad/Mac with hover + context menu)

    private var regularGridCardSurface: Color {
        #if os(iOS)
        return Color(uiColor: .secondarySystemGroupedBackground)
        #else
        return Color.cardBackgroundDark
        #endif
    }

    private func gridCard(_ item: FeedItem) -> some View {
        let isHovered = hoveredItemId == item.id
        return feedRow(item)
            .padding(12)
            .background(regularGridCardSurface)
            .clipShape(RoundedRectangle(cornerRadius: 12))
            .overlay(
                RoundedRectangle(cornerRadius: 12)
                    .stroke(Color.primary.opacity(0.06), lineWidth: 1)
            )
            #if os(macOS)
            .focusable()
            .focusEffectDisabled()
            .onHover { hovering in hoveredItemId = hovering ? item.id : nil }
            .scaleEffect(isHovered ? 1.015 : 1.0)
            .shadow(color: .black.opacity(isHovered ? 0.1 : 0), radius: 4)
            .animation(.easeInOut(duration: 0.15), value: hoveredItemId)
            .overlay(
                RoundedRectangle(cornerRadius: 12)
                    .stroke(isHovered ? Color.accentColor.opacity(0.4) : .clear, lineWidth: 2)
            )
            #endif
            .contextMenu { cardContextMenu(item) }
    }

    // MARK: - Row

    @ViewBuilder
    private func feedRow(_ item: FeedItem) -> some View {
        if item.type == "event", let event = item.event {
            Button {
                AnalyticsService.trackEventCardClick(eventId: event.id, sport: event.sport, status: event.status)
                AnonymousFunnelCounts608A.shared.recordMarketTapThrough()
                path.append(Route.eventDetail(id: event.id))
            } label: {
                EventCardView(
                    event: event,
                    reason: item.reason,
                    personalizationReasons: item.personalizationReasons,
                    headline: item.headline,
                    showsTeamFollowBar: false
                )
            }
            .contentShape(Rectangle())
            .buttonStyle(.plain)
            .contextMenu { cardContextMenu(item) }
        } else if item.type == "futures", let futures = item.futures {
            Button {
                AnonymousFunnelCounts608A.shared.recordMarketTapThrough()
                path.append(Route.futuresDetail(id: futures.id))
            } label: {
                FuturesCardView(futures: futures)
            }
            .contentShape(Rectangle())
            .buttonStyle(.plain)
            .contextMenu { cardContextMenu(item) }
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

    @ViewBuilder
    private func cardContextMenu(_ item: FeedItem) -> some View {
        #if os(macOS)
        CardContextMenu(
            item: item,
            pin: contextMenuPin(for: item),
            onOpenEventInNewWindow: { eventId in
                openWindow(value: eventId)
            }
        )
        #else
        CardContextMenu(
            item: item,
            pin: contextMenuPin(for: item)
        )
        #endif
    }

    private func contextMenuPin(for item: FeedItem) -> CardContextMenuPin? {
        guard let pinInfo = pinInfo(for: item) else { return nil }
        return CardContextMenuPin(
            isPinned: pinManager.isPinned(type: pinInfo.type, id: pinInfo.id),
            toggle: {
                pinManager.togglePin(type: pinInfo.type, id: pinInfo.id)
            }
        )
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
