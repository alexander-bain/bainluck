import SwiftUI
import Combine
#if canImport(UIKit)
import UIKit
#endif

// MARK: - Recent Searches

enum RecentSearches {
    private static let key = "recentSearches"
    private static let maxCount = 10

    static func load() -> [String] {
        UserDefaults.standard.stringArray(forKey: key) ?? []
    }

    static func save(_ query: String) {
        var searches = load()
        // Remove if already present, then insert at front
        searches.removeAll { $0.caseInsensitiveCompare(query) == .orderedSame }
        searches.insert(query, at: 0)
        if searches.count > maxCount {
            searches = Array(searches.prefix(maxCount))
        }
        UserDefaults.standard.set(searches, forKey: key)
    }

    static func remove(_ query: String) {
        var searches = load()
        searches.removeAll { $0.caseInsensitiveCompare(query) == .orderedSame }
        UserDefaults.standard.set(searches, forKey: key)
    }

    static func clear() {
        UserDefaults.standard.removeObject(forKey: key)
    }
}

// MARK: - Sport Filter for Search

private struct SearchSportFilter: Identifiable, Hashable {
    let key: String // "" means "All"
    let label: String
    let icon: String

    var id: String { key }
}

/// The filter row for one search, derived from the server's `sports` facet.
///
/// This replaces a hard-coded list of seven sport FAMILIES. The API's `sport`
/// parameter is an exact `Sport.key` match, so none of those seven ever matched
/// anything (`?q=lakers&sport=basketball` → 0 results while the same query
/// unfiltered returns 5 NBA events). Building the row from the facet fixes all
/// seven and answers Alex's report at the same time: search a tennis player and
/// a tennis pill is there, because the results are tennis.
private func searchSportFilters(for facets: [SportFacet]) -> [SearchSportFilter] {
    guard !facets.isEmpty else { return [] }
    return [.init(key: "", label: "All", icon: "")] + facets.map {
        .init(key: $0.key, label: $0.name, icon: sportSymbolName(forSportKey: $0.key))
    }
}

// MARK: - Quick Search Item

private struct QuickSearchItem: Identifiable {
    let icon: String
    let label: String
    let query: String
    var id: String { query }
}

private struct SearchAllSetsDestination14896: Hashable {}

// MARK: - View

struct SearchView: View {
    @StateObject private var viewModel: SearchViewModel
    @StateObject private var discoveryVM: ContainerDiscoveryViewModel
    @EnvironmentObject private var navCoordinator: NavigationCoordinator
    @FocusState private var isSearchFocused: Bool
    @Environment(\.horizontalSizeClass) private var sizeClass
    @Environment(\.colorScheme) private var colorScheme
    @Environment(\.dynamicTypeSize) private var dynamicTypeSize
    @Environment(\.firstRunChecklistStore364A) private var checklistStore
    @State private var path: NavigationPath
    /// #10878 — the Mac window's kept place for this screen: the query and
    /// results (the view model), the open detail and the results' scroll
    /// offset. `nil` everywhere else, which is today's behaviour.
    private let macPlace: MacReadingPlace<SearchViewModel>?
    private let previewSets: [BrowsePublicSet402A]
    private let publicSetsService: (any BrowsePublicSetsLoading)?
    private let maxSetPillsInEmptyState: Int?
    private let preloadedDoorAnswers: [String: SearchDoorAnswer14896]
    private let hasPreloadedTrending: Bool
    private let usesLiveEmptyStateDiscovery: Bool
    private let usesLiveTrending: Bool
    @State private var committedSets: [BrowsePublicSet402A]
    @State private var setsAboveCategories: Bool
    @State private var committedTrending: [TrendingQuery]
    @State private var trendingAboveHint: Bool
    @State private var hasResolvedTrendingLoad: Bool
    @State private var leftSearchTab14341 = false
    /// #10878 / #4940 — the result row the Mac arrow keys have picked, by its
    /// canonical route. Never set anywhere else, so iPhone and iPad draw and
    /// behave exactly as before.
    @State private var keyboardSelection = MacKeyboardSelection10878<Route>()
    @State private var showAllRecentSearches = false

    /// Fable review call (#12538 decided-without-you #34) — Search empty state shows the first six sets and an "All sets" chip.
    static let defaultMaxSetPillsInEmptyState = 6

    /// 499: A — show the five newest recent searches with "See more" for the rest.
    static let initialRecentSearchCount = 5

    static func visibleRecentSearches(_ all: [String], expanded: Bool) -> [String] {
        expanded ? all : Array(all.prefix(initialRecentSearchCount))
    }

    init(
        macPlace: MacReadingPlace<SearchViewModel>? = nil,
        discoveryService: any ContainerDiscoveryLoading = ContainerDiscoveryService(),
        previewSets: [BrowsePublicSet402A] = [],
        publicSetsService: (any BrowsePublicSetsLoading)? = nil,
        maxSetPillsInEmptyState: Int? = SearchView.defaultMaxSetPillsInEmptyState,
        preloadedDoorAnswers: [String: SearchDoorAnswer14896] = [:],
        preloadedTrendingSearches: [TrendingQuery] = [],
        preloadedRecentSearches: [String] = [],
        trendingFetch: SearchViewModel.TrendingFetching? = nil,
        searchFetch: SearchViewModel.SearchFetching? = nil,
        typeaheadFetch: SearchViewModel.TypeaheadFetching? = nil,
        completionsFetch: SearchViewModel.CompletionsFetching? = nil,
        debounceNanoseconds: UInt64 = 200_000_000,
        preloadedResults: SearchResponse? = nil,
        preloadedSelectedResultType: SearchTypeChoices840D.Kind? = nil,
        preloadedQuery: String? = nil,
        preloadedSuggestions: [TypeaheadSuggestion] = [],
        preloadedCompletions: [SearchCompletion840D] = []
    ) {
        self.macPlace = macPlace
        self.previewSets = previewSets
        self.maxSetPillsInEmptyState = maxSetPillsInEmptyState
        self.preloadedDoorAnswers = preloadedDoorAnswers
        self.hasPreloadedTrending = !preloadedTrendingSearches.isEmpty
        let liveDiscovery = discoveryService is ContainerDiscoveryService && previewSets.isEmpty && publicSetsService == nil
        self.usesLiveEmptyStateDiscovery = liveDiscovery
        let liveTrending = preloadedTrendingSearches.isEmpty && trendingFetch == nil && macPlace == nil
        self.usesLiveTrending = liveTrending

        if let publicSetsService {
            self.publicSetsService = publicSetsService
        } else if discoveryService is ContainerDiscoveryService && previewSets.isEmpty {
            self.publicSetsService = FeedPublicSetsService402A()
        } else {
            self.publicSetsService = nil
        }

        let seededSets: [BrowsePublicSet402A] = {
            if !previewSets.isEmpty { return previewSets }
            if liveDiscovery { return BrowseSetsCache14341.load() }
            return []
        }()
        let seededTrending: [TrendingQuery] = {
            if !preloadedTrendingSearches.isEmpty { return preloadedTrendingSearches }
            if liveTrending { return SearchTrendingCache14341.load() }
            return []
        }()

        let makeVM = { () -> SearchViewModel in
            SearchViewModel(
                searchFetch: searchFetch ?? { query, sport in
                    let forceFresh = NumberSearchShortcuts15578.isNumberSearchQuery(query)
                    return try await APIClient.shared.fetchSearch(
                        query: query,
                        sport: sport,
                        requiresNetwork: forceFresh
                    )
                },
                trendingFetch: trendingFetch ?? {
                    try await APIClient.shared.fetchTrendingSearches()
                },
                typeaheadFetch: typeaheadFetch ?? { query in
                    try await APIClient.shared.fetchTypeahead(query: query)
                },
                completionsFetch: completionsFetch ?? { query in
                    try await APIClient.shared.fetchSearchCompletions(query: query)
                },
                debounceNanoseconds: debounceNanoseconds
            )
        }
        let vm = macPlace?.models(orMake: makeVM) ?? makeVM()
        if let preloadedResults {
            vm.query = preloadedResults.query
            vm.results = preloadedResults
        }
        if let preloadedSelectedResultType {
            vm.selectedResultType = preloadedSelectedResultType
        }
        if !preloadedSuggestions.isEmpty || !preloadedCompletions.isEmpty {
            vm.setTypeaheadAndCompletionsForTesting(
                query: preloadedQuery ?? "",
                suggestions: preloadedSuggestions,
                completions: preloadedCompletions
            )
        }
        if !preloadedTrendingSearches.isEmpty {
            vm.setTrendingSearchesForTesting(preloadedTrendingSearches)
        }
        if !preloadedRecentSearches.isEmpty {
            vm.setRecentSearchesForTesting(preloadedRecentSearches)
        }
        _viewModel = StateObject(wrappedValue: vm)
        _discoveryVM = StateObject(wrappedValue: ContainerDiscoveryViewModel(service: discoveryService))
        _path = State(initialValue: macPlace?.path ?? NavigationPath())
        _committedSets = State(initialValue: seededSets)
        _setsAboveCategories = State(initialValue: !seededSets.isEmpty)
        _committedTrending = State(initialValue: seededTrending)
        _trendingAboveHint = State(initialValue: !seededTrending.isEmpty)
        _hasResolvedTrendingLoad = State(initialValue: !seededTrending.isEmpty)
    }

    /// Width available to the iPad card grids, in points. 0 until the first
    /// geometry pass resolves, which `DiscoverMasonry` reads as one column
    /// (#3723). Shared by both grids because they are two sections of the same
    /// `List` and are therefore always the same width.
    @State private var gridWidth: CGFloat = 0

    private let quickSearches: [QuickSearchItem] = [
        .init(icon: "basketball.fill", label: "NBA", query: "NBA"),
        .init(icon: "football.fill", label: "NFL", query: "NFL"),
        .init(icon: "baseball.fill", label: "MLB", query: "MLB"),
        .init(icon: "hockey.puck.fill", label: "NHL", query: "NHL"),
        .init(icon: "soccerball", label: "Soccer", query: "Soccer"),
        .init(icon: "figure.golf", label: "Golf", query: "Golf"),
        .init(icon: "figure.boxing", label: "UFC", query: "UFC"),
    ]

    private let fallbackTrendingSearches: [QuickSearchItem] = [
        .init(icon: "chart.bar.fill", label: "Championship", query: "Championship"),
        .init(icon: "trophy.fill", label: "MVP", query: "MVP"),
    ]

    var body: some View {
        NavigationStack(path: $path) {
            VStack(spacing: 0) {
                searchField
                    .padding(.horizontal)
                    .padding(.vertical, 8)

                // Sport filter chips. Gated on the FACET, not on "there is a
                // query": with the row derived from the results there is nothing
                // honest to draw until a search has come back.
                let sportFilters = searchSportFilters(for: viewModel.sportFacets)
                if !sportFilters.isEmpty {
                    sportFilterChips(sportFilters)
                        .padding(.bottom, 4)
                }

                if viewModel.loading {
                    Spacer()
                    ProgressView()
                    Spacer()
                } else if let results = viewModel.results {
                    searchResults(results)
                } else if !viewModel.suggestions.isEmpty || !viewModel.filteredCompletions.isEmpty || viewModel.didYouMean != nil {
                    suggestionList
                } else if viewModel.query.trimmingCharacters(in: .whitespaces).count >= 2 {
                    Spacer()
                    ContentUnavailableView(
                        "Search",
                        systemImage: "magnifyingglass",
                        description: Text("Press return to search")
                    )
                    Spacer()
                } else {
                    emptyStateContent
                }
            }
            .navigationTitle("Search")
            #if os(iOS)
            .navigationBarTitleDisplayMode(.large)
            // #6446 — Alex, 2026-09-15, on a physical iPhone: "When I went to
            // leave the Search experience to click on the My Stuff tab, I
            // couldn't get the keyboard to go away to make the My Stuff tab
            // clickable."
            //
            // The field had a `@FocusState` and nothing that ever cleared it:
            // no keyboard toolbar, no scroll dismissal, and the tab bar sits
            // UNDER the keyboard on a phone. So focusing the field took the
            // bottom of the app away and the only exits were the back gesture
            // or force-quitting. Two dismissals, deliberately, because they
            // answer two different gestures and each one alone leaves a reader
            // stuck:
            //
            //   * Scrolling the suggestions — what Alex was doing when he hit
            //     it. `.immediately` and not `.interactively`: the reader is
            //     scrolling to READ, not to peel the keyboard down by hand, and
            //     an interactive dismissal that needs a deliberate downward
            //     drag is the affordance he already could not find.
            //   * A Done button above the keys, for the reader who has typed
            //     and wants the screen back without scrolling anything. This is
            //     the one that is visible, which is what "obvious" means here.
            //
            // Neither touches `viewModel.query`: dismissing the keyboard must
            // keep the typed text and the drawn results, or the reader has to
            // retype to get back where he was.
            .scrollDismissesKeyboard(.immediately)
            .toolbar {
                ToolbarItemGroup(placement: .keyboard) {
                    Spacer()
                    Button("Done") { isSearchFocused = false }
                        .fontWeight(.semibold)
                        .accessibilityLabel("Dismiss keyboard")
                }
            }
            #endif
            .navigationDestination(for: Route.self) { RouteDestination(route: $0) }
            .navigationDestination(for: SearchAllSetsDestination14896.self) { _ in
                BrowseAllSetsView(sets: committedSets)
            }
        }
        .onAppear {
            AnalyticsService.trackScreen(name: "search", type: "search")
        }
        .onDisappear {
            // Navigating away invalidates any in-flight typeahead/search so a
            // late response can't publish onto an absent surface (L2-198).
            viewModel.cancelInFlightWork()
        }
        .onChange(of: path) { _, newPath in macPlace?.path = newPath }
        .task {
            consumePendingSearchQuery()
            consumeSearchFocusRequest()
            await loadEmptyStateData(promoteAfterRefresh: false)
        }
        .onChange(of: navCoordinator.selectedTab) { oldTab, newTab in
            if oldTab == .search && newTab != .search {
                leftSearchTab14341 = true
            } else if leftSearchTab14341 && newTab == .search {
                leftSearchTab14341 = false
                Task { await loadEmptyStateData(promoteAfterRefresh: true) }
            }
        }
        .onChange(of: navCoordinator.pendingSearchQuery) { _, _ in
            consumePendingSearchQuery()
        }
        // #10878 / #4940 — mount (above) AND change, as with the query: a cold
        // Command-K asks before this view exists, a warm one only moves the ask.
        .onChange(of: navCoordinator.searchFocus.requested) { _, _ in
            consumeSearchFocusRequest()
        }
        #if os(macOS)
        // A replaced answer keeps the same row picked if it still draws it.
        // Skipped while a search runs: the rows are empty then only because the
        // spinner is up, and the pick should survive to the answer.
        .onChange(of: keyboardRoutes) { _, routes in
            guard !viewModel.loading else { return }
            keyboardSelection.reconcile(with: routes)
        }
        #endif
        .onChange(of: navCoordinator.pendingRoute, initial: true) { _, _ in
            Self.consumePendingRouteIfSelected(navCoordinator: navCoordinator, path: &path)
        }
        // The orientation observer that used to live here drove
        // `landscapeColumns`, which nothing read (#3723). Its only real effect
        // was a `UIScreen.main.bounds` read — gotcha #27, the Stage Manager
        // trap, which measures the SCREEN and not the window. Column count now
        // comes from a `GeometryReader` on the grid itself, which IS the window
        // and updates on rotation without an observer.
    }

    /// Consumes a queued `pendingRoute` when Search owns the active tab (`624: A`).
    /// Cold starts need `initial: true` on `.onChange(of: navCoordinator.pendingRoute)`
    /// (matching `LeaguesView`) because `TabView` builds `SearchView` lazily after
    /// `handleURL` has already switched `selectedTab` to `.search` and set `pendingRoute`.
    @MainActor
    static func consumePendingRouteIfSelected(
        navCoordinator: NavigationCoordinator,
        path: inout NavigationPath
    ) {
        if navCoordinator.selectedTab == .search,
           let route = navCoordinator.consumeRoute() {
            path.append(route)
        }
    }

    /// Drains a deep-link query (`bainluck://search?q=…`) onto the field.
    ///
    /// Called on mount AND on change, because neither alone is enough. A TabView
    /// builds SearchView lazily, and `NavigationCoordinator.handleURL` selects
    /// the tab and sets the query in the same tick — so on a cold open the
    /// value has already changed by the time this view exists and `.onChange`
    /// never fires, and the reader who followed a search link lands on an empty
    /// Search screen. `.onAppear` alone would miss the warm case, where the view
    /// is already mounted and only the value moves. The query stays pending in
    /// the coordinator until one of the two drains it, so exactly one does
    /// (#3157).
    private func consumePendingSearchQuery() {
        guard navCoordinator.selectedTab == .search,
              let query = navCoordinator.consumeSearchQuery() else { return }
        if !path.isEmpty { path = NavigationPath() }
        if NumberSearchShortcuts15578.isNumberSearchQuery(query) {
            viewModel.selectedSport = ""
        }
        viewModel.query = query
        Task { await viewModel.search() }
    }

    /// #10878 / #4940 — Command-K's ask for the field. Only a Mac window ever
    /// asks (`NavigationCoordinator.selectedTab`), and only its own SearchView
    /// can drain it, so a second window's Search is untouched.
    ///
    /// An open detail is closed first: the field is on the results screen, and
    /// Command-K is the reader asking for it. The query and results are kept.
    /// The focus write waits one turn so a view that has only just mounted has
    /// its field in the window to take it.
    private func consumeSearchFocusRequest() {
        guard navCoordinator.selectedTab == .search,
              navCoordinator.consumeSearchFocusRequest() else { return }
        if !path.isEmpty { path = NavigationPath() }
        DispatchQueue.main.async { isSearchFocused = true }
    }

    /// #14827: collapsed family rows drawn inline (headline + first 3 members = 4 max),
    /// shared identically between `searchResults` and Mac `keyboardRoutes`.
    nonisolated static func displayedFamilyEntries14827(
        for family: SearchFuturesFamily
    ) -> [(market: SearchFuturesMarket, isHeadline: Bool)] {
        let all: [(market: SearchFuturesMarket, isHeadline: Bool)] =
            [(family.headline, true)] + family.members.map { ($0, false) }
        return Array(all.prefix(4))
    }

    nonisolated static func displayedFamilyMarkets14827(
        for family: SearchFuturesFamily
    ) -> [SearchFuturesMarket] {
        displayedFamilyEntries14827(for: family).map(\.market)
    }

    #if os(macOS)
    /// #10878 / #4940 — every result row the arrow keys can stop on, in the
    /// order `searchResults` draws them, each destination once. It reads the
    /// same helpers that view does, so the two cannot disagree about which rows
    /// exist. Empty while a search runs, so the arrows and Return act only on an
    /// answer that is on screen; empty without an answer, so on suggestions and
    /// the empty state the arrows keep their ordinary text-field meaning.
    private var keyboardRoutes: [Route] {
        guard !viewModel.loading, let results = viewModel.results else { return [] }
        let families = results.futuresFamilies ?? []
        let flatFutures = SearchGrouping.flatFutures(results.futures, families: families)
        let concepts = SearchGrouping.novelConcepts(
            results.eventConcepts ?? [],
            families: families,
            flatFutures: flatFutures
        )
        let linkedConcepts = concepts.filter { $0.marketId != nil }
        let linkedTeams = (results.teams ?? []).filter { $0.slug != nil }
        let collectionEntries = SearchCollectionRows.entries(in: results)
        let typeChoices = SearchTypeChoices840D.classify(
            query: results.query,
            linkedTeams: linkedTeams,
            events: results.results,
            flatFutures: flatFutures,
            families: families,
            novelConcepts: linkedConcepts,
            collections: collectionEntries,
            isNumberSearch: results.numberSearch != nil
        )
        let activeFilter: SearchTypeChoices840D.Kind? = {
            guard typeChoices.mode == .labeledChoices,
                  let picked = viewModel.selectedResultType,
                  typeChoices.groups.contains(where: { $0.kind == picked }) else {
                return nil
            }
            return picked
        }()
        let exactHitKind: SearchTypeChoices840D.Kind? =
            typeChoices.mode == .exactHit ? typeChoices.uniqueExactHit?.kind : nil

        let hubRoutes = featuredTournaments(matching: results.query)
            .map { Route.tournamentHub(slug: $0.slug, name: $0.title) }
        let collectionRoutes = (activeFilter == nil || activeFilter == .collection)
            ? collectionEntries.map(\.route) : []
        let teamRoutes = (activeFilter == nil || activeFilter == .team)
            ? linkedTeams.compactMap { $0.slug }.map { Route.teamDetail(slug: $0) } : []
        let eventRoutes = (activeFilter == nil || activeFilter == .event)
            ? results.results.map { Route.eventDetail(id: $0.id) } : []
        let futuresRoutes = (activeFilter == nil || activeFilter == .futures)
            ? (families.flatMap { family -> [Route] in
                Self.displayedFamilyMarkets14827(for: family).map { Route.futuresDetail(id: $0.id) }
            } + flatFutures.map { Route.futuresDetail(id: $0.id) })
            : []
        let conceptRoutes = (activeFilter == nil || activeFilter == .eventConcept)
            ? linkedConcepts.compactMap { $0.marketId }.map { Route.futuresDetail(id: $0) } : []

        var buckets: [[Route]] = [hubRoutes]
        let drawnKinds = SearchTypeChoices840D.sectionOrder(
            activeFilter: activeFilter,
            exactHit: exactHitKind,
            namesTeam: linkedTeams.contains { $0.queryNamesTeam == true }
        )
        for kind in drawnKinds {
            switch kind {
            case .collection: buckets.append(collectionRoutes)
            case .eventConcept: buckets.append(conceptRoutes)
            case .team: buckets.append(teamRoutes)
            case .event: buckets.append(eventRoutes)
            case .futures: buckets.append(futuresRoutes)
            }
        }

        return MacKeyboardSelection10878<Route>.order(buckets)
    }

    /// Escape drops a picked row first, then leaves the field. Neither touches
    /// the query or the results (#6446's rule for dismissing the keyboard).
    private func handleEscape() -> KeyPress.Result {
        if keyboardSelection.clear() { return .handled }
        guard isSearchFocused else { return .ignored }
        isSearchFocused = false
        return .handled
    }

    /// Holding any of these turns an arrow into one of the field's own editing
    /// shortcuts (⇧↓ extends the selection, ⌘↓ jumps to the end, ⌥↑ moves by
    /// paragraph), so it never moves the pick. Named one by one on purpose:
    /// macOS marks arrow presses `.function` and `.numericPad`, so refusing any
    /// modifier at all would refuse plain arrows too.
    private static let arrowEditingModifiers: EventModifiers = [.shift, .command, .option, .control]
    #endif

    // MARK: - Search Field

    private var searchField: some View {
        HStack(spacing: 8) {
            Image(systemName: "magnifyingglass")
                .font(.subheadline)
                .foregroundStyle(isSearchFocused ? .primary : .secondary)
            TextField(
                dynamicTypeSize.isAccessibilitySize ? "Search" : "Search teams, games, futures...",
                text: $viewModel.query
            )
                .textFieldStyle(.plain)
                .autocorrectionDisabled()
                .focused($isSearchFocused)
                #if os(iOS)
                .textInputAutocapitalization(.never)
                #endif
                .submitLabel(.search)
                .onSubmit {
                    #if os(macOS)
                    // #10878 / #4940 — Return on a picked row opens it through
                    // the same route its row links to; with no pick, Return
                    // searches exactly as before.
                    if let route = keyboardSelection.activation(in: keyboardRoutes) {
                        path.append(route)
                        return
                    }
                    #endif
                    Task { await viewModel.search() }
                }
                .onChange(of: viewModel.query) { _, _ in
                    viewModel.onQueryChange()
                    #if os(macOS)
                    // Typing means Return should search the new text, not open
                    // a row picked from the old answer.
                    keyboardSelection.clear()
                    #endif
                }
                #if os(macOS)
                // #10878 / #4940 — up/down move through the results only while
                // an answer is drawn; otherwise `.ignored` hands the key back to
                // the field, so caret movement and every editing shortcut stay
                // the system's. A modified arrow is always the field's.
                .onKeyPress(keys: [.downArrow, .upArrow], phases: [.down, .repeat]) { press in
                    guard press.modifiers.isDisjoint(with: Self.arrowEditingModifiers) else { return .ignored }
                    let moved = press.key == .downArrow
                        ? keyboardSelection.moveDown(in: keyboardRoutes)
                        : keyboardSelection.moveUp(in: keyboardRoutes)
                    return moved ? .handled : .ignored
                }
                .onKeyPress(.escape) { handleEscape() }
                #endif
            if !viewModel.query.isEmpty {
                Button {
                    // Cancels in-flight work first so a late response can't
                    // repopulate the field we're clearing (L2-198), then resets
                    // every piece of search state including the facet row.
                    viewModel.clear()
                } label: {
                    Image(systemName: "xmark.circle.fill")
                        .font(.subheadline)
                        .foregroundStyle(.secondary)
                }
            }
        }
        .padding(10)
        .background(colorScheme == .dark ? Color.cardBackground : DS.cardBg)
        .clipShape(RoundedRectangle(cornerRadius: 12, style: .continuous))
        .overlay(
            RoundedRectangle(cornerRadius: 12, style: .continuous)
                .stroke(
                    isSearchFocused
                        ? Color.accentColor.opacity(0.6)
                        : (colorScheme == .dark ? Color.white.opacity(0.18) : DS.border),
                    lineWidth: isSearchFocused ? 1.5 : 1
                )
        )
        .animation(.easeInOut(duration: 0.2), value: isSearchFocused)
    }

    // MARK: - Sport Filter Chips

    private func sportFilterChips(_ filters: [SearchSportFilter]) -> some View {
        ScrollView(.horizontal, showsIndicators: false) {
            HStack(spacing: 8) {
                ForEach(filters) { filter in
                    let isSelected = viewModel.selectedSport == filter.key
                    Button {
                        withAnimation(.easeInOut(duration: 0.2)) {
                            viewModel.selectedSport = filter.key
                        }
                        viewModel.onSportFilterChange()
                    } label: {
                        HStack(spacing: 4) {
                            if !filter.icon.isEmpty {
                                Image(systemName: filter.icon)
                                    .font(.system(size: 10))
                            }
                            Text(filter.label)
                                .font(.caption)
                                .fontWeight(isSelected ? .semibold : .regular)
                        }
                        .padding(.horizontal, 12)
                        .padding(.vertical, 6)
                        .background(
                            Capsule().fill(
                                isSelected
                                    ? Color.blue.opacity(0.15)
                                    : (colorScheme == .dark ? Color.cardBackground : DS.cardBg)
                            )
                        )
                        .overlay(
                            Capsule().stroke(
                                isSelected
                                    ? Color.blue.opacity(0.45)
                                    : (colorScheme == .dark ? Color.white.opacity(0.14) : DS.border),
                                lineWidth: 1
                            )
                        )
                        .foregroundStyle(isSelected ? .blue : (colorScheme == .dark ? Color.primary : DS.textPrimary))
                        .clipShape(Capsule())
                    }
                }
            }
            .padding(.horizontal)
        }
    }

    // MARK: - Empty State with Recent + Quick Searches

    private var emptyStateContent: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 20) {
                // Recent Searches
                if !viewModel.recentSearches.isEmpty {
                    VStack(alignment: .leading, spacing: 10) {
                        HStack {
                            emptySectionHeader13672("Recent")
                            Spacer()
                            Button {
                                viewModel.clearRecentSearches()
                            } label: {
                                Text("Clear")
                                    .font(.caption.weight(.semibold))
                                    .foregroundStyle(.blue)
                            }
                        }

                        let visibleRecent = Self.visibleRecentSearches(
                            viewModel.recentSearches,
                            expanded: showAllRecentSearches
                        )
                        ForEach(visibleRecent, id: \.self) { recent in
                            HStack(spacing: 10) {
                                Button {
                                    viewModel.query = recent
                                    Task { await viewModel.search() }
                                } label: {
                                    HStack(spacing: 8) {
                                        Image(systemName: "clock.arrow.circlepath")
                                            .font(.caption)
                                            .foregroundStyle(.secondary)
                                            .frame(width: 20)
                                        Text(recent)
                                            .font(.subheadline)
                                            .foregroundStyle(.primary)
                                            .fixedSize(horizontal: false, vertical: true)
                                            .multilineTextAlignment(.leading)
                                        Spacer()
                                        Image(systemName: "arrow.up.left")
                                            .font(.caption2)
                                            .foregroundStyle(.tertiary)
                                    }
                                }
                                .buttonStyle(.plain)

                                Button {
                                    viewModel.removeRecentSearch(recent)
                                } label: {
                                    Image(systemName: "xmark")
                                        .font(.caption2)
                                        .foregroundStyle(.tertiary)
                                }
                                .buttonStyle(.plain)
                            }
                            .padding(.vertical, 4)
                        }
                        if viewModel.recentSearches.count > Self.initialRecentSearchCount {
                            Button {
                                showAllRecentSearches.toggle()
                            } label: {
                                Text(showAllRecentSearches ? "Show less" : "See more")
                                    .font(.caption.weight(.semibold))
                                    .foregroundStyle(.blue)
                                    .frame(minHeight: 44, alignment: .leading)
                                    .contentShape(Rectangle())
                            }
                            .buttonStyle(.plain)
                            .accessibilityIdentifier("search-recent-see-more")
                        }
                    }

                    Divider()
                        .padding(.vertical, 4)
                }

                // Tournaments currently being played, with a hub screen (#13671: omit
                // finished tournaments from Browse/empty-state discovery while typed search
                // below can still surface their archive hub when queried directly).
                let activeTournaments = featuredTournaments.filter { $0.isBeingPlayed() }
                if !activeTournaments.isEmpty {
                    VStack(alignment: .leading, spacing: 10) {
                        emptySectionHeader13672("Tournaments")

                        FlowLayout(spacing: 8) {
                            ForEach(activeTournaments) { hub in
                                quickSearchChip(icon: hub.icon, label: hub.title) {
                                    path.append(Route.tournamentHub(slug: hub.slug, name: hub.title))
                                }
                            }
                        }
                    }
                }

                // Sets matching Browse (402: A, never finished/archive hubs).
                // #14341 — hold above Categories only when known synchronously on Frame 1
                // or promoted by an explicit pull-to-refresh / tab return; late cold
                // arrivals append below Hint so nothing already on screen shifts downward.
                if setsAboveCategories, !committedSets.isEmpty {
                    emptySetsSection(committedSets)
                }

                // Categories (#14896 Design B: colored two-column doors, single column at AX sizes)
                VStack(alignment: .leading, spacing: 10) {
                    emptySectionHeader13672("Categories")

                    SearchCategoryDoorsGrid14896(
                        doors: SearchCategoryDoor14896.defaultDoors(answersByCategoryId: preloadedDoorAnswers)
                    ) { destination in
                        switch destination {
                        case .route(let route):
                            path.append(route)
                        case .tab(let tab):
                            navCoordinator.selectedTab = tab
                        }
                    }
                }

                // Quick Search by Sport
                VStack(alignment: .leading, spacing: 10) {
                    emptySectionHeader13672("Browse by Sport")

                    FlowLayout(spacing: 8) {
                        ForEach(quickSearches) { item in
                            quickSearchChip(icon: item.icon, label: item.label) {
                                viewModel.query = item.query
                                Task { await viewModel.search() }
                            }
                        }
                    }
                }

                chanceSearchShortcutsSection

                // Trending / Explore when known at Frame 1 or promoted on refresh/return (#14341).
                if trendingAboveHint {
                    emptyTrendingOrExploreSection
                }

                // Hint
                HStack {
                    Spacer()
                    VStack(spacing: 6) {
                        Image(systemName: "lightbulb.min")
                            .font(.title3)
                            .foregroundStyle(.secondary.opacity(0.5))
                        Text("Try searching for a team name, player, or market")
                            .font(.caption)
                            .foregroundStyle(DS.textSecondaryReadable)
                            .multilineTextAlignment(.center)
                    }
                    Spacer()
                }
                .padding(.top, 8)

                if !setsAboveCategories, !committedSets.isEmpty {
                    emptySetsSection(committedSets)
                }

                if !trendingAboveHint, hasResolvedTrendingLoad {
                    emptyTrendingOrExploreSection
                }
            }
            .padding(.horizontal)
            .padding(.top, 12)
        }
        .refreshable {
            await loadEmptyStateData(promoteAfterRefresh: true)
        }
        .background(colorScheme == .dark ? Color.groupedBackground : DS.surface)
    }

    @ViewBuilder
    private func emptySetsSection(_ sets: [BrowsePublicSet402A]) -> some View {
        VStack(alignment: .leading, spacing: 10) {
            emptySectionHeader13672("Sets")

            let visibleSets: [BrowsePublicSet402A] = {
                if let limit = maxSetPillsInEmptyState, limit > 0, sets.count > limit {
                    return Array(sets.prefix(limit))
                }
                return sets
            }()
            let showsAllSetsPill = maxSetPillsInEmptyState.map { $0 > 0 && sets.count > $0 } ?? false

            SearchSetDoorsGrid14896(
                sets: visibleSets,
                showsAllSets: showsAllSetsPill,
                onSelectSet: { setItem in
                    path.append(setItem.route)
                },
                onSelectAllSets: {
                    switch SearchSetDoorsGrid14896.allSetsAction14896(
                        dailyGameEnabled: navCoordinator.dailyGameEnabledForTabRouting,
                        usesSidebarQuickLinks: navCoordinator.usesSidebarQuickLinks
                    ) {
                    case .pushAllSetsScreen:
                        path.append(SearchAllSetsDestination14896())
                    case .switchToBrowseTab:
                        navCoordinator.selectedTab = .leagues
                    }
                }
            )
        }
    }

    @ViewBuilder
    private var emptyTrendingOrExploreSection: some View {
        let items = committedTrending
        VStack(alignment: .leading, spacing: 10) {
            emptySectionHeader13672(items.isEmpty ? "Explore" : "Trending")

            if items.isEmpty {
                FlowLayout(spacing: 8) {
                    ForEach(fallbackTrendingSearches) { item in
                        quickSearchChip(icon: item.icon, label: item.label) {
                            viewModel.query = item.query
                            Task { await viewModel.search() }
                        }
                    }
                }
            } else {
                SearchTrendingTopicsSection14896(
                    items: items,
                    formatLabel: { Self.formatTrendingQueryLabel($0) },
                    onSelect: { trend in
                        viewModel.query = trend.query
                        Task { await viewModel.search() }
                    }
                )
            }
        }
    }

    @MainActor
    private func loadEmptyStateData(promoteAfterRefresh: Bool) async {
        let publicService = publicSetsService
        let shouldLoadTrending = !hasPreloadedTrending || promoteAfterRefresh
        async let trendingTask: Bool = {
            if shouldLoadTrending {
                return await viewModel.loadTrending()
            }
            return false
        }()
        async let discoveryTask: Void = discoveryVM.load()
        async let publicSetsTask: Result<[BrowsePublicSet402A], Error>? = {
            guard let publicService else { return nil }
            do {
                return .success(try await publicService.loadPublicSets())
            } catch {
                return .failure(error)
            }
        }()

        let trendingSucceeded = await trendingTask
        _ = await discoveryTask
        let publicSetsResult = await publicSetsTask
        guard !Task.isCancelled else { return }

        let publicSetsSucceeded: Bool
        let publicSets: [BrowsePublicSet402A]
        switch publicSetsResult {
        case .success(let sets):
            publicSetsSucceeded = true
            publicSets = sets
        case .failure:
            publicSetsSucceeded = false
            publicSets = []
        case nil:
            publicSetsSucceeded = true
            publicSets = []
        }
        let setsFetchFailed = !publicSetsSucceeded || !discoveryVM.failedLeagues.isEmpty

        let mergedSets = BrowseCollectionsView.mergeSets(
            previewSets: previewSets,
            publicSets: publicSets,
            discoveryEntries: discoveryVM.entries
        )

        if usesLiveEmptyStateDiscovery, !mergedSets.isEmpty {
            BrowseSetsCache14341.save(mergedSets)
        }
        if usesLiveTrending, trendingSucceeded, !viewModel.trendingSearches.isEmpty {
            SearchTrendingCache14341.save(viewModel.trendingSearches)
        }

        if promoteAfterRefresh {
            if !setsFetchFailed {
                committedSets = mergedSets
                setsAboveCategories = !mergedSets.isEmpty
            } else if committedSets.isEmpty, !mergedSets.isEmpty {
                committedSets = mergedSets
                setsAboveCategories = true
            }
            if shouldLoadTrending, trendingSucceeded {
                committedTrending = viewModel.trendingSearches
                trendingAboveHint = true
                hasResolvedTrendingLoad = true
            }
            return
        }

        if committedSets.isEmpty, !mergedSets.isEmpty {
            committedSets = mergedSets
        }
        if !hasResolvedTrendingLoad {
            committedTrending = viewModel.trendingSearches
            hasResolvedTrendingLoad = true
        }
    }

    private func emptySectionHeader13672(_ title: String) -> some View {
        Text(title)
            .font(.caption.weight(.semibold))
            .textCase(.uppercase)
            .tracking(0.5)
            .foregroundStyle(colorScheme == .dark ? Color.secondary : DS.textSecondary)
            .padding(.horizontal, 4)
    }

    private func quickSearchChip(icon: String, label: String, action: @escaping () -> Void) -> some View {
        let chipShape = RoundedRectangle(
            cornerRadius: dynamicTypeSize.isAccessibilitySize ? 16 : 19,
            style: .continuous
        )
        return Button(action: action) {
            HStack(spacing: 6) {
                Image(systemName: icon)
                    .font(.system(size: 12, weight: .semibold))
                    .foregroundStyle(colorScheme == .dark ? Color.secondary : DS.textSecondary)
                Text(label)
                    .font(.subheadline.weight(.medium))
                    .foregroundStyle(colorScheme == .dark ? Color.primary : DS.textPrimary)
                    .multilineTextAlignment(.leading)
                    .fixedSize(horizontal: false, vertical: true)
            }
            .padding(.horizontal, 14)
            .padding(.vertical, 9)
            .frame(minHeight: 38)
            .background(
                chipShape.fill(colorScheme == .dark ? Color.cardBackground : DS.cardBg)
            )
            .overlay(
                chipShape.stroke(
                    colorScheme == .dark ? Color.white.opacity(0.14) : DS.border,
                    lineWidth: 1
                )
            )
            .shadow(
                color: colorScheme == .dark ? .clear : Color.black.opacity(0.03),
                radius: 2,
                x: 0,
                y: 1
            )
            .contentShape(chipShape)
        }
        .buttonStyle(.plain)
        .accessibilityIdentifier("search.quickChip.\(label)")
    }

    private nonisolated static let preservedTrendingUpperTokens: Set<String> = [
        "NBA", "NFL", "NHL", "MLB", "MLS", "EPL", "UCL", "UFC", "PGA", "ATP", "WTA",
        "F1", "NCAA", "NCAAB", "NCAAF", "WNBA", "WNCAAB", "MVP", "AI", "GDP", "CPI",
        "US", "USA", "UK", "EU", "UN", "GOP", "CEO", "IPO", "SEC", "FOMC", "NASCAR",
        "LIV", "LPGA", "FIFA"
    ]

    /// Preserves canonical entity casing sent by the server (e.g. `"Los Angeles FC"`,
    /// `"LAFC"`, `"St. Louis City SC"`, `"McLaren"`) while still formatting legacy
    /// all-lowercase fallback strings with league & macro acronyms (`NBA`, `NFL`, etc.).
    nonisolated static func formatTrendingQueryLabel(_ raw: String) -> String {
        let trimmed = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty else { return raw }
        if trimmed != trimmed.lowercased() {
            return trimmed
        }
        return trimmed
            .split(whereSeparator: \.isWhitespace)
            .map { token -> String in
                let word = String(token)
                let alnum = word.trimmingCharacters(in: CharacterSet.alphanumerics.inverted)
                let upperAlnum = alnum.uppercased()
                if !alnum.isEmpty, preservedTrendingUpperTokens.contains(upperAlnum) {
                    return word.replacingOccurrences(of: alnum, with: upperAlnum)
                }
                let lower = word.lowercased()
                guard let firstLetterIdx = lower.firstIndex(where: \.isLetter) else {
                    return word
                }
                let chars = Array(lower)
                let pos = lower.distance(from: lower.startIndex, to: firstLetterIdx)
                let upperFirst = String(chars[pos]).uppercased()
                return String(chars[..<pos]) + upperFirst + String(chars[(pos + 1)...])
            }
            .joined(separator: " ")
    }

    // MARK: - Suggestions

    private var suggestionList: some View {
        List {
            if let dym = viewModel.didYouMean {
                Section {
                    Button {
                        viewModel.query = dym
                        viewModel.didYouMean = nil
                    } label: {
                        HStack(spacing: 4) {
                            Text("Showing results for")
                                .font(.caption)
                                .foregroundStyle(.secondary)
                            Text(dym)
                                .font(.caption)
                                .fontWeight(.medium)
                        }
                        // Same defect as the suggestion rows below (#6268), one row
                        // up: without these two the tappable area is the width of the
                        // caption text, so most of this row does nothing. Fixed here
                        // too rather than left for the next walkthrough to re-find —
                        // it is the same component and the same reader.
                        .frame(maxWidth: .infinity, alignment: .leading)
                        .contentShape(Rectangle())
                    }
                    .buttonStyle(.plain)
                }
            }

            ForEach(viewModel.suggestions) { suggestion in
                Button {
                    checklistStore.markCompleted(.lookUp)
                    RecentSearches.save(suggestion.text)
                    viewModel.recentSearches = RecentSearches.load()

                    switch suggestion.type {
                    case "team":
                        if let slug = suggestion.teamSlug {
                            trackSearchTap(type: "team", position: 0)
                            path.append(Route.teamDetail(slug: slug))
                        } else {
                            viewModel.query = suggestion.text
                            Task { await viewModel.search() }
                        }
                    case "event":
                        if let eventId = suggestion.eventId {
                            trackSearchTap(type: "event", position: 0)
                            path.append(Route.eventDetail(id: eventId))
                        } else {
                            viewModel.query = suggestion.text
                            Task { await viewModel.search() }
                        }
                    case "futures":
                        if let marketId = suggestion.marketId {
                            trackSearchTap(type: "futures", position: 0)
                            path.append(Route.futuresDetail(id: marketId))
                        }
                    default:
                        viewModel.query = suggestion.text
                        Task { await viewModel.search() }
                    }
                } label: {
                    HStack(spacing: 10) {
                        suggestionIcon(suggestion)
                            .frame(width: 24)
                        VStack(alignment: .leading, spacing: 1) {
                            Text(suggestion.text)
                                .font(.subheadline)
                                .lineLimit(1)
                            if suggestion.type == "event", let status = suggestion.status {
                                HStack(spacing: 4) {
                                    // #4021 — the badge needs the clock to tell a
                                    // suspended-and-played row from a future-dated one.
                                    StatusBadge(status: status, commenceTime: suggestion.commenceTime,
                                                // #9208 — the authority's stoppage word ("Canceled").
                                                period: suggestion.stoppage)
                                    // #10598 — who won, away - home, as the results row,
                                    // beside the badge as web's "Final · 3 – 4".
                                    if let score = suggestion.finalScoreText {
                                        Text(score)
                                            .font(.caption)
                                            .fontWeight(.medium)
                                            .monospacedDigit()
                                    }
                                    if let commenceTime = suggestion.commenceTime {
                                        // #10598 — a finished row prints the day (#6444).
                                        RelativeTimeText(dateString: commenceTime,
                                                         style: suggestion.timeStyle)
                                    }
                                }
                            }
                            if suggestion.type == "futures", let listing = suggestion.relatedGameListing {
                                // #10298 — the game's own listing names its questions, not a type.
                                relatedGameListingText(listing, font: .caption2)
                            } else if suggestion.type == "futures", let label = suggestion.marketTypeLabel {
                                Text(label)
                                    .font(.caption2)
                                    .foregroundStyle(.blue)
                            }
                        }
                        Spacer()
                        Text(suggestion.type == "team" ? "Team" : suggestion.type == "event" ? "Game" : "Futures")
                            .font(.caption2)
                            .foregroundStyle(.secondary)
                    }
                    // #6268 — THE MIDDLE OF THIS ROW WAS DEAD, AND THE SHORTER THE
                    // NAME THE DEADER IT WAS. `.buttonStyle(.plain)` hit-tests the
                    // rendered CONTENT, and a `Spacer()` renders nothing, so the gap
                    // between the name and the trailing kind label took no touches at
                    // all. Measured on iPhone 17: the row is 402 pt wide, so a tap
                    // lands at x=201, while "Boston Red Sox" ends at x=158 — the
                    // reader's thumb landed in the hole and the action never ran.
                    // "Golden State Warriors" reaches past 201 and worked, which is
                    // why this read as "some team rows are dead" for a day.
                    .contentShape(Rectangle())
                }
                .buttonStyle(.plain)
            }

            let catalogCompletions = viewModel.filteredCompletions
            if !catalogCompletions.isEmpty {
                Section {
                    ForEach(catalogCompletions) { completion in
                        Button {
                            checklistStore.markCompleted(.lookUp)
                            RecentSearches.save(completion.text)
                            viewModel.recentSearches = RecentSearches.load()

                            switch completion.type {
                            case "team":
                                if let slug = completion.teamSlug {
                                    trackSearchTap(type: "team", position: 0)
                                    path.append(Route.teamDetail(slug: slug))
                                } else {
                                    viewModel.query = completion.text
                                    Task { await viewModel.search() }
                                }
                            case "event":
                                if let eventId = completion.eventId {
                                    trackSearchTap(type: "event", position: 0)
                                    path.append(Route.eventDetail(id: eventId))
                                } else {
                                    viewModel.query = completion.text
                                    Task { await viewModel.search() }
                                }
                            case "futures":
                                if let marketId = completion.marketId {
                                    trackSearchTap(type: "futures", position: 0)
                                    path.append(Route.futuresDetail(id: marketId))
                                } else {
                                    viewModel.query = completion.text
                                    Task { await viewModel.search() }
                                }
                            default:
                                viewModel.query = completion.text
                                Task { await viewModel.search() }
                            }
                        } label: {
                            HStack(spacing: 10) {
                                Image(systemName: completionSymbol(for: completion.type))
                                    .font(.caption)
                                    .foregroundStyle(colorScheme == .dark ? Color.secondary : DS.textSecondaryReadable)
                                    .frame(width: 24)
                                Text(completion.text)
                                    .font(.subheadline)
                                    .foregroundStyle(colorScheme == .dark ? Color.primary : DS.textPrimary)
                                    .lineLimit(2)
                                    .fixedSize(horizontal: false, vertical: true)
                                Spacer(minLength: 8)
                                Text(SearchCompletionsLogic840D.typeLabel(for: completion.type))
                                    .font(.caption2.weight(.medium))
                                    .foregroundStyle(colorScheme == .dark ? Color.secondary : DS.textSecondaryReadable)
                            }
                            .frame(minHeight: 44)
                            .contentShape(Rectangle())
                        }
                        .buttonStyle(.plain)
                        .accessibilityIdentifier("search.completion.\(completion.id)")
                    }
                } header: {
                    Text("Completions")
                        .font(.caption.weight(.semibold))
                        .foregroundStyle(colorScheme == .dark ? Color.secondary : DS.textSecondaryReadable)
                }
            }
        }
        .listStyle(.plain)
    }

    private func completionSymbol(for type: String) -> String {
        switch type {
        case "team": return "person.3.fill"
        case "event": return "sportscourt"
        default: return "chart.line.uptrend.xyaxis"
        }
    }

    @ViewBuilder
    private func suggestionIcon(_ s: TypeaheadSuggestion) -> some View {
        if s.type == "team", let logo = s.logo, let url = URL(string: logo) {
            AsyncImage(url: url) { image in
                image.resizable().scaledToFit()
            } placeholder: {
                Image(systemName: "basketball.fill").font(.caption).foregroundStyle(.secondary)
            }
            .frame(width: 24, height: 24)
        } else if s.type == "event" {
            Image(systemName: s.status == "live" ? "circle.fill" : "calendar")
                .font(.caption)
                .foregroundStyle(s.status == "live" ? .red : .secondary)
        } else {
            Image(systemName: "chart.line.uptrend.xyaxis")
                .font(.caption)
                .foregroundStyle(.secondary)
        }
    }

    // MARK: - iPad Grid

    /// Both iPad card grids on this screen — Events and More markets — rendered
    /// as a masonry deal rather than a `LazyVGrid` (#3723).
    ///
    /// `LazyVGrid` lays out in ROWS and pads every cell to the tallest cell in
    /// its row; see `DiscoverMasonry` for the whole story. #3709 fixed three
    /// other `List`-backed surfaces and deliberately excused this file, on the
    /// grounds that each of its two grids is built by a single row function and
    /// so has no tall/short pairing. **One row builder is not one shape.**
    /// `searchFuturesRow` has a `lineLimit(2)` title, a badge row that is empty
    /// when the market has neither a category nor a source, and a top-outcome
    /// row that is absent when there are no outcomes — at least four heights,
    /// and any width.
    ///
    /// MEASURED on `bainluck://search?q=US%20Open`, iPad Pro 11-inch, "More
    /// markets" (`artifacts-native-046/MEASUREMENT.md`). "US Open Winner" is a
    /// one-line title with no outcome row; every other card in the grid has a
    /// two-line title and an outcome row:
    ///
    ///     card               width    height
    ///     US Open Winner     291 px   164 px
    ///     all the others    ~721 px   204 px
    ///
    /// Two separate defects, and the grid is only one of them:
    ///
    /// 1. **The row padding**, 20 px above the short card and 20 px below it.
    ///    The left column's inter-row gap read 44 px against the right column's
    ///    24 px, and 24 px *is* the 12 pt design spacing — so the right column
    ///    is the control and it does not move. Fixed by the deal: a `VStack`
    ///    packs its children at exactly its spacing, so no cell can be padded
    ///    to a neighbour at any column count.
    ///
    /// 2. **The card does not fill its column** — 291 px of a ~721 px column,
    ///    centred, with 261 px of empty page to its left and 269 px to its
    ///    right, lining up with nothing. `searchFuturesRow` is a
    ///    `VStack(alignment: .leading)` whose intrinsic width is its longest
    ///    line, and nothing asked it to fill the cell. A grid is not what was
    ///    wrong here and the deal alone would not have fixed it: the
    ///    `.frame(maxWidth: .infinity, alignment: .leading)` below is what does,
    ///    and it sits INSIDE the `.padding(12)` so the card grows to the column
    ///    rather than to the column plus 24 px.
    ///
    /// The three surfaces #3709 converted do not have the second defect —
    /// measured at 750 px in both columns on
    /// `artifacts-native-045/AFTER-ipad-category-tennis.png` — because their
    /// cards' content fills on its own. This is why the fix is scoped here.
    ///
    /// The scaffolding below is now the fifth inline copy of the deal
    /// (`FeedView` has two, `SportCategoryView` and `MyStuffView` one each).
    /// Lifting it into one shared view is the right end state and is filed
    /// rather than done here: it would touch `MyStuffView`, which cannot be
    /// photographed behind its sign-in wall, on top of a #3709 that has not yet
    /// reached production.
    @ViewBuilder
    private func iPadCardGrid<Item: Identifiable, Card: View>(
        _ items: [Item],
        @ViewBuilder card: @escaping (Item) -> Card
    ) -> some View {
        let columnCount = DiscoverMasonry.listColumnCount(availableWidth: gridWidth)
        let masonryColumns = DiscoverMasonry.columns(
            cardCount: items.count,
            columnCount: columnCount
        )
        HStack(alignment: .top, spacing: DiscoverMasonry.listCardSpacing) {
            ForEach(Array(masonryColumns.enumerated()), id: \.offset) { _, indices in
                VStack(spacing: DiscoverMasonry.listCardSpacing) {
                    ForEach(indices, id: \.self) { idx in
                        card(items[idx])
                            .buttonStyle(.plain)
                            .padding(12)
                            .frame(maxWidth: .infinity, alignment: .leading)
                            .background(Color.cardBackgroundDark)
                            .clipShape(RoundedRectangle(cornerRadius: 12))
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
    }

    // MARK: - Search Results

    private func trackSearchTap(type: String, position: Int) {
        AnalyticsService.trackSearchResultClick(
            query: viewModel.query,
            resultType: type,
            position: position
        )
    }

    @ViewBuilder
    private func searchNavRow<Content: View>(
        route: Route,
        analyticsType: String,
        position: Int,
        showChevron: Bool = true,
        @ViewBuilder label: () -> Content
    ) -> some View {
        Button {
            trackSearchTap(type: analyticsType, position: position)
            path.append(route)
        } label: {
            HStack(spacing: 8) {
                label()
                if showChevron {
                    Image(systemName: "chevron.right")
                        .font(.caption.weight(.semibold))
                        .foregroundStyle(.tertiary)
                }
            }
            .frame(maxWidth: .infinity, alignment: .leading)
            .contentShape(Rectangle())
        }
        #if !os(iOS)
        .buttonStyle(.plain)
        #endif
        .foregroundStyle(.primary)
    }

    @ViewBuilder
    private var chanceSearchShortcutsSection: some View {
        VStack(alignment: .leading, spacing: 10) {
            emptySectionHeader13672("Search by chance")

            let shortcuts = NumberSearchShortcuts15578.all
            if dynamicTypeSize.isAccessibilitySize {
                VStack(spacing: 8) {
                    ForEach(shortcuts) { shortcut in
                        chanceSearchShortcutButton(shortcut)
                    }
                }
            } else {
                Grid(alignment: .topLeading, horizontalSpacing: 8, verticalSpacing: 8) {
                    GridRow {
                        ForEach(shortcuts.prefix(2)) { shortcut in
                            chanceSearchShortcutButton(shortcut)
                        }
                    }
                    GridRow {
                        ForEach(shortcuts.dropFirst(2)) { shortcut in
                            chanceSearchShortcutButton(shortcut)
                        }
                    }
                }
            }
        }
        .accessibilityElement(children: .contain)
        .accessibilityIdentifier("search15578.chanceShortcuts")
    }

    private func chanceSearchShortcutButton(_ shortcut: NumberSearchShortcut15578) -> some View {
        Button {
            viewModel.selectedSport = ""
            viewModel.query = shortcut.query
            Task { await viewModel.search() }
        } label: {
            VStack(alignment: .leading, spacing: 3) {
                HStack(spacing: 6) {
                    Image(systemName: shortcut.icon)
                        .font(.caption.weight(.semibold))
                        .foregroundStyle(colorScheme == .dark ? Color.blue : DS.blueReadable)
                    Text(shortcut.title)
                        .font(.subheadline.weight(.bold))
                        .foregroundStyle(colorScheme == .dark ? Color.primary : DS.textPrimary)
                        .fixedSize(horizontal: false, vertical: true)
                }
                Text(shortcut.explanation)
                    .font(.caption)
                    .foregroundStyle(DS.textSecondaryReadable)
                    .fixedSize(horizontal: false, vertical: true)
                    .multilineTextAlignment(.leading)
            }
            .padding(.horizontal, 12)
            .padding(.vertical, 10)
            .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
            .background(
                colorScheme == .dark ? Color.cardBackground : DS.cardBg,
                in: RoundedRectangle(cornerRadius: 12, style: .continuous)
            )
            .overlay(
                RoundedRectangle(cornerRadius: 12, style: .continuous)
                    .stroke(colorScheme == .dark ? Color.white.opacity(0.14) : DS.border, lineWidth: 1)
            )
        }
        .buttonStyle(.plain)
        .accessibilityElement(children: .combine)
        .accessibilityIdentifier("search15578.shortcut.\(shortcut.id)")
    }

    @ViewBuilder
    private func numberSearchExplanationSection(_ meta: SearchNumberSearchMeta15578) -> some View {
        let categoryDisplay = meta.category.map { sportCategoryDisplayName($0) }
        Section {
            HStack(alignment: .center, spacing: 10) {
                VStack(alignment: .leading, spacing: 3) {
                    Text(NumberSearchShortcuts15578.title(for: meta))
                        .font(.subheadline.weight(.bold))
                        .foregroundStyle(colorScheme == .dark ? Color.primary : DS.textPrimary)
                        .fixedSize(horizontal: false, vertical: true)
                    Text(NumberSearchShortcuts15578.resultsExplanation(for: meta, categoryDisplay: categoryDisplay))
                        .font(.caption)
                        .foregroundStyle(DS.textSecondaryReadable)
                        .fixedSize(horizontal: false, vertical: true)
                }
                Spacer(minLength: 8)
                Button {
                    Task { await viewModel.search() }
                } label: {
                    Text("Refresh")
                        .font(.caption.weight(.semibold))
                        .foregroundStyle(colorScheme == .dark ? Color.blue : DS.blueReadable)
                        .padding(.horizontal, 10)
                        .padding(.vertical, 6)
                        .background(
                            (colorScheme == .dark ? Color.blue : DS.blueReadable).opacity(0.12),
                            in: Capsule()
                        )
                }
                .buttonStyle(.plain)
                .accessibilityIdentifier("search15578.refresh")
            }
            .padding(.vertical, 2)
        }
    }

    private func searchResults(_ results: SearchResponse) -> some View {
        let hubs = featuredTournaments(matching: results.query)
        let collectionEntries = SearchCollectionRows.entries(in: results)
        let linkedTeams = (results.teams ?? []).filter { $0.slug != nil }
        let families = results.futuresFamilies ?? []
        let flatFutures = SearchGrouping.flatFutures(results.futures, families: families)
        let concepts = SearchGrouping.novelConcepts(
            results.eventConcepts ?? [],
            families: families,
            flatFutures: flatFutures
        )
        let linkedConcepts = concepts.filter { $0.marketId != nil }
        let typeChoices = SearchTypeChoices840D.classify(
            query: results.query,
            linkedTeams: linkedTeams,
            events: results.results,
            flatFutures: flatFutures,
            families: families,
            novelConcepts: linkedConcepts,
            collections: collectionEntries,
            isNumberSearch: results.numberSearch != nil
        )
        let activeTypeFilter: SearchTypeChoices840D.Kind? = {
            guard typeChoices.mode == .labeledChoices,
                  let selected = viewModel.selectedResultType,
                  typeChoices.groups.contains(where: { $0.kind == selected }) else {
                return nil
            }
            return selected
        }()
        let exactHitKind: SearchTypeChoices840D.Kind? =
            typeChoices.mode == .exactHit ? typeChoices.uniqueExactHit?.kind : nil
        let visibleKinds = SearchTypeChoices840D.sectionOrder(
            activeFilter: activeTypeFilter,
            exactHit: exactHitKind,
            namesTeam: linkedTeams.contains { $0.queryNamesTeam == true }
        )

        return List {
            if let nsMeta = results.numberSearch {
                numberSearchExplanationSection(nsMeta)
            }
            // Tournament hubs the query names, above everything else.
            //
            // Searching "US Open" during the US Open returned no events at all —
            // the matches are there (`tennis_atp_us_open`, Alcaraz vs Paul) but
            // nothing in an event's searchable text says "US Open", so the whole
            // tournament came back as ten loose futures rows and no way in. The
            // hub is the answer to that query and it goes first.
            if !hubs.isEmpty {
                Section {
                    ForEach(Array(hubs.enumerated()), id: \.element.id) { idx, hub in
                        searchNavRow(
                            route: .tournamentHub(slug: hub.slug, name: hub.title),
                            analyticsType: "tournament",
                            position: idx
                        ) {
                            searchTournamentRow(hub)
                        }
                        .macKeyboardRow(.tournamentHub(slug: hub.slug, name: hub.title), in: keyboardSelection)
                    }
                } header: {
                    Label("Tournament", systemImage: "trophy.fill")
                        .font(.subheadline)
                        .fontWeight(.semibold)
                        .textCase(nil)
                }
            }

            searchDidYouMeanSection(results.didYouMean)

            if typeChoices.mode == .labeledChoices {
                searchTypeChoicesBanner(
                    query: results.query,
                    groups: typeChoices.groups,
                    activeFilter: activeTypeFilter
                )
            }

            ForEach(visibleKinds, id: \.self) { kind in
                switch kind {
                case .collection:
                    searchCollectionsSection(collectionEntries)
                case .eventConcept:
                    searchConceptsSection(linkedConcepts)
                case .team:
                    searchTeamsSection(linkedTeams)
                case .event:
                    searchEventsSection(
                        results.results,
                        useGamesLabel: typeChoices.mode == .labeledChoices
                    )
                case .futures:
                    searchFuturesSection(
                        families: families,
                        flatFutures: flatFutures,
                        useMarketsLabel: typeChoices.mode == .labeledChoices
                    )
                }
            }

            // A hub counts as a result. Saying "No results found for US Open"
            // above a US Open hub row would be the page contradicting itself.
            // Families count too: they can carry a headline the flat `futures`
            // slice had no room for, so a page with a family is never empty.
            //
            // And when there is nothing at all, WHICH nothing it is decides what
            // we may say (#1740). The search route sheds stages against its
            // deadline and names them in `degraded`; "No results found" over one
            // of those is an absence claim built from a request we gave up on.
            // `SearchAnswerState` owns that call so it is testable and so the
            // phone and the web cannot answer it differently.
            switch SearchAnswerState.resolve(
                hasEvents: !results.results.isEmpty,
                hasFutures: !results.futures.isEmpty,
                hasFamilies: !families.isEmpty,
                hasConcepts: !concepts.isEmpty,
                hasTeams: !(results.teams ?? []).isEmpty,
                hasHubs: !hubs.isEmpty || !collectionEntries.isEmpty,
                degraded: results.degraded
            ) {
            case .present:
                EmptyView()

            case .degraded:
                // Never claims the thing is absent, and offers the retry: the
                // failure is transient by construction — the answer was shed for
                // time — so asking again is the correct next step. Deliberately
                // not the error treatment: nothing errored, the request
                // succeeded and came back partial. Same copy as the web's
                // `SearchDegradedState`, and no stage names (notice 34).
                ContentUnavailableView {
                    Label("We didn't finish searching", systemImage: "hourglass")
                } description: {
                    Text("This one took too long, so we stopped early — there may well be results waiting. Nothing here means we ran out of time, not that we came up empty.")
                } actions: {
                    Button("Try Again") {
                        Task { await viewModel.search() }
                    }
                    .buttonStyle(.borderedProminent)
                }
                .listRowBackground(Color.clear)
                .noteReviewPromptTrouble12304()

            case .empty:
                if results.numberSearch != nil {
                    VStack(spacing: 16) {
                        Text("Nothing fits right now. The numbers move, so try again later.")
                            .font(.subheadline)
                            .foregroundStyle(DS.textSecondaryReadable)
                            .multilineTextAlignment(.center)
                            .fixedSize(horizontal: false, vertical: true)
                            .frame(maxWidth: .infinity)
                            .padding(.vertical, 12)
                            .accessibilityIdentifier("search15578.emptyNote")

                        chanceSearchShortcutsSection
                            .padding(.bottom, 8)
                    }
                    .listRowBackground(Color.clear)
                } else {
                    VStack(spacing: 16) {
                        ContentUnavailableView {
                            Label("No Results", systemImage: "magnifyingglass")
                        } description: {
                            Text("We couldn't find any teams, games, or markets matching \"\(results.query)\".")
                        } actions: {
                            if !viewModel.selectedSport.isEmpty {
                                Button("Clear sport filter") {
                                    viewModel.selectedSport = ""
                                    Task { await viewModel.search() }
                                }
                                .buttonStyle(.borderedProminent)
                            }
                        }

                        VStack(spacing: 10) {
                            Text("Try searching for")
                                .font(.caption.weight(.medium))
                                .foregroundStyle(DS.textSecondaryReadable)
                            FlowLayout(spacing: 8) {
                                ForEach(quickSearches) { item in
                                    quickSearchChip(icon: item.icon, label: item.label) {
                                        viewModel.query = item.query
                                        Task { await viewModel.search() }
                                    }
                                }
                            }
                        }
                        .padding(.bottom, 8)

                        chanceSearchShortcutsSection
                            .padding(.bottom, 8)
                    }
                    .listRowBackground(Color.clear)
                }
            }
        }
        .refreshable {
            await viewModel.search()
        }
        #if os(iOS)
        .listStyle(.insetGrouped)
        #endif
        .macReadingOffset(macPlace)
        .macKeyboardScroll(to: keyboardSelection.selected)
    }

    @ViewBuilder
    private func searchTypeChoicesBanner(
        query: String,
        groups: [SearchTypeChoices840D.GroupSummary],
        activeFilter: SearchTypeChoices840D.Kind?
    ) -> some View {
        let totalCount = groups.reduce(0) { $0 + $1.count }
        Section {
            VStack(alignment: .leading, spacing: 10) {
                VStack(alignment: .leading, spacing: 2) {
                    Text("Multiple result types for \"\(query)\"")
                        .font(.subheadline.weight(.semibold))
                        .foregroundStyle(colorScheme == .dark ? Color.primary : DS.textPrimary)
                        .fixedSize(horizontal: false, vertical: true)
                    Text("Pick a type or scan each labeled group below.")
                        .font(.caption)
                        .foregroundStyle(colorScheme == .dark ? Color.secondary : DS.textSecondaryReadable)
                        .fixedSize(horizontal: false, vertical: true)
                }

                FlowLayout(spacing: 8) {
                    typeChoiceChip(
                        title: "All (\(totalCount))",
                        isSelected: activeFilter == nil,
                        identifier: "search840d.typeChoice.all"
                    ) {
                        viewModel.selectedResultType = nil
                    }

                    ForEach(groups) { group in
                        typeChoiceChip(
                            title: "\(group.label) (\(group.count))",
                            isSelected: activeFilter == group.kind,
                            identifier: "search840d.typeChoice.\(group.kind.rawValue)"
                        ) {
                            viewModel.selectedResultType = (activeFilter == group.kind) ? nil : group.kind
                        }
                    }
                }
            }
            .padding(.vertical, 4)
            .accessibilityIdentifier("search840d.typeChoicesBanner")
        }
        .listRowBackground(colorScheme == .dark ? Color.cardBackground : DS.cardBg)
    }

    private func typeChoiceChip(
        title: String,
        isSelected: Bool,
        identifier: String,
        action: @escaping () -> Void
    ) -> some View {
        Button(action: action) {
            Text(title)
                .font(.caption.weight(.semibold))
                .multilineTextAlignment(.center)
                .fixedSize(horizontal: false, vertical: true)
                .padding(.horizontal, 12)
                .padding(.vertical, 8)
                .frame(minHeight: 44)
                .background(
                    RoundedRectangle(cornerRadius: 8)
                        .fill(
                            isSelected
                                ? (colorScheme == .dark ? Color.primary : DS.textPrimary)
                                : (colorScheme == .dark ? Color.cardBackground : DS.surface)
                        )
                )
                .overlay(
                    RoundedRectangle(cornerRadius: 8)
                        .stroke(
                            isSelected
                                ? (colorScheme == .dark ? Color.primary : DS.textPrimary)
                                : (colorScheme == .dark ? Color.white.opacity(0.16) : DS.border),
                            lineWidth: 1
                        )
                )
                .foregroundStyle(
                    isSelected
                        ? (colorScheme == .dark ? Color.black : DS.surface)
                        : (colorScheme == .dark ? Color.primary : DS.textPrimary)
                )
        }
        .buttonStyle(.plain)
        .accessibilityAddTraits(isSelected ? .isSelected : [])
        .accessibilityIdentifier(identifier)
    }

    @ViewBuilder
    private func searchCollectionsSection(_ collectionEntries: [ContainerDiscoveryEntry]) -> some View {
        // Eligible collection cards are server-selected from this answer's
        // event IDs. No client name matching, ranking or extra Browse read.
        if !collectionEntries.isEmpty {
            Section {
                ForEach(Array(collectionEntries.enumerated()), id: \.element.id) { idx, entry in
                    searchNavRow(
                        route: entry.route,
                        analyticsType: "collection",
                        position: idx
                    ) {
                        SearchCollectionRow(entry: entry)
                    }
                    .macKeyboardRow(entry.route, in: keyboardSelection)
                    .macResultMenu(entry.route)
                }
            } header: {
                Label("Collections", systemImage: "square.stack.3d.up.fill")
                    .font(.subheadline)
                    .fontWeight(.semibold)
                    .textCase(nil)
            }
        }
    }

    // Did you mean
    @ViewBuilder
    private func searchDidYouMeanSection(_ dym: String?) -> some View {
        if let dym {
            Section {
                HStack(spacing: 4) {
                    Text("Showing results for")
                        .font(.caption)
                        .foregroundStyle(.secondary)
                    Text(dym)
                        .font(.caption)
                        .fontWeight(.medium)
                }
            }
        }
    }

    @ViewBuilder
    private func searchTeamsSection(_ teams: [SearchTeam]) -> some View {
        if !teams.isEmpty {
            Section {
                ForEach(Array(teams.enumerated()), id: \.element.id) { idx, team in
                    if let slug = team.slug {
                        searchNavRow(
                            route: .teamDetail(slug: slug),
                            analyticsType: "team",
                            position: idx
                        ) {
                            searchTeamRow(team)
                        }
                        .macKeyboardRow(.teamDetail(slug: slug), in: keyboardSelection)
                    }
                }
            } header: {
                HStack(spacing: 6) {
                    Label("Teams", systemImage: "person.3.fill")
                        .font(.subheadline)
                        .fontWeight(.semibold)
                        .textCase(nil)
                    Text("\(teams.count)")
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
    }

    @ViewBuilder
    private func searchEventsSection(_ events: [SearchEvent], useGamesLabel: Bool) -> some View {
        if !events.isEmpty {
            Section {
                if sizeClass == .regular {
                    // #3723. `searchEventRow` is an `HStack` with a
                    // `Spacer()` and a title that was `lineLimit(1)` then,
                    // so this grid really was close to uniform and it is
                    // not the one the measurement caught. It was converted
                    // anyway: it held the same idiom, and "close to
                    // uniform" is the excuse that left the futures grid
                    // broken for two sessions. #5760 took that title to two
                    // lines, so the grid is now genuinely ragged and the
                    // masonry deal is what keeps it packed.
                    iPadCardGrid(events) { event in
                        Button {
                            let pos = events.firstIndex(where: { $0.id == event.id }) ?? 0
                            trackSearchTap(type: "event", position: pos)
                            path.append(Route.eventDetail(id: event.id))
                        } label: {
                            searchEventCard183A(event)
                        }
                        .macKeyboardRow(.eventDetail(id: event.id), in: keyboardSelection)
                        .macResultMenu(.eventDetail(id: event.id))
                    }
                    .listRowInsets(EdgeInsets(top: 8, leading: 16, bottom: 8, trailing: 16))
                } else {
                    ForEach(Array(events.enumerated()), id: \.element.id) { idx, event in
                        searchNavRow(
                            route: .eventDetail(id: event.id),
                            analyticsType: "event",
                            position: idx,
                            showChevron: false
                        ) {
                            searchEventCard183A(event)
                        }
                        .macKeyboardRow(.eventDetail(id: event.id), in: keyboardSelection)
                        .macResultMenu(.eventDetail(id: event.id))
                    }
                }
            } header: {
                HStack(spacing: 6) {
                    Label(useGamesLabel ? "Games" : "Events", systemImage: "figure.run")
                        .font(.subheadline)
                        .fontWeight(.semibold)
                        .textCase(nil)
                    Text("\(events.count)")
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
    }

    @ViewBuilder
    private func searchFuturesSection(
        families: [SearchFuturesFamily],
        flatFutures: [SearchFuturesMarket],
        useMarketsLabel: Bool
    ) -> some View {
        // #3124 / #14657: backend groups repeating markets into `futures_families`
        // and excludes them from `flatFutures`. Draw each family as a card with up to
        // four standard market rows (leader + percent), header `label` + `{N} markets`,
        // and a `See all {N}` footer row only when more members remain.
        ForEach(families) { family in
            let allMembers: [(market: SearchFuturesMarket, isHeadline: Bool)] =
                [(family.headline, true)] + family.members.map { ($0, false) }
            let cardMembers = Self.displayedFamilyEntries14827(for: family)
            let carriedCount = allMembers.count
            let hasMoreMembers = carriedCount > cardMembers.count

            Section {
                ForEach(Array(cardMembers.enumerated()), id: \.element.market.id) { idx, item in
                    searchNavRow(
                        route: .futuresDetail(id: item.market.id),
                        analyticsType: "futures",
                        position: idx
                    ) {
                        searchFamilyRow(item.market, prominent: item.isHeadline)
                    }
                    .macKeyboardRow(.futuresDetail(id: item.market.id), in: keyboardSelection)
                    .macResultMenu(.futuresDetail(id: item.market.id))
                }

                if hasMoreMembers {
                    NavigationLink {
                        searchFamilyDetailView14657(for: family)
                    } label: {
                        Text("See all \(carriedCount)")
                            .font(.subheadline.weight(.medium))
                            .foregroundStyle(DS.blueReadable)
                            .fixedSize(horizontal: false, vertical: true)
                    }
                    .accessibilityIdentifier("search-family-see-all-\(family.familyKey)")
                }
            } header: {
                searchFamilySectionHeader(label: family.label, totalCount: carriedCount)
            }
        }

        if !flatFutures.isEmpty {
            Section {
                if sizeClass == .regular {
                    // #3723 — the grid that was measured. This is where
                    // "US Open Winner" was drawn 291 px wide in a 721 px
                    // column, centred, with 20 px of dead space above and
                    // below it.
                    iPadCardGrid(flatFutures) { market in
                        Button {
                            let pos = flatFutures.firstIndex(where: { $0.id == market.id }) ?? 0
                            trackSearchTap(type: "futures", position: pos)
                            path.append(Route.futuresDetail(id: market.id))
                        } label: {
                            searchFuturesRow(market)
                        }
                        .macKeyboardRow(.futuresDetail(id: market.id), in: keyboardSelection)
                        .macResultMenu(.futuresDetail(id: market.id))
                    }
                    .listRowInsets(EdgeInsets(top: 8, leading: 16, bottom: 8, trailing: 16))
                } else {
                    ForEach(Array(flatFutures.enumerated()), id: \.element.id) { idx, market in
                        searchNavRow(
                            route: .futuresDetail(id: market.id),
                            analyticsType: "futures",
                            position: idx
                        ) {
                            searchFuturesRow(market)
                        }
                        .macKeyboardRow(.futuresDetail(id: market.id), in: keyboardSelection)
                        .macResultMenu(.futuresDetail(id: market.id))
                    }
                }
            } header: {
                HStack(spacing: 6) {
                    // "More markets" once families have taken the headline
                    // answers: calling this section "Futures" above a family
                    // card would imply the family was something else.
                    Label(families.isEmpty ? (useMarketsLabel ? "Markets" : "Futures") : "More markets",
                          systemImage: "chart.line.uptrend.xyaxis")
                        .font(.subheadline)
                        .fontWeight(.semibold)
                        .textCase(nil)
                    Text("\(flatFutures.count)")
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
    }

    @ViewBuilder
    private func searchConceptsSection(_ concepts: [SearchEventConcept]) -> some View {
        // Concepts the page does not already draw as markets. Almost always
        // empty — see `SearchGrouping.novelConcepts` for the measurement and
        // why drawing them unfiltered would re-create the very duplication
        // the families above remove.
        if !concepts.isEmpty {
            Section {
                ForEach(Array(concepts.enumerated()), id: \.element.id) { idx, concept in
                    if let marketId = concept.marketId {
                        searchNavRow(
                            route: .futuresDetail(id: marketId),
                            analyticsType: "event_concept",
                            position: idx
                        ) {
                            searchConceptRow(concept)
                        }
                        .macKeyboardRow(.futuresDetail(id: marketId), in: keyboardSelection)
                        .macResultMenu(.futuresDetail(id: marketId))
                    }
                }
            } header: {
                Label("Events", systemImage: "calendar")
                    .font(.subheadline)
                    .fontWeight(.semibold)
                    .textCase(nil)
            }
        }
    }

    // MARK: - Tournament Row

    private func searchTournamentRow(_ hub: FeaturedTournament) -> some View {
        HStack(spacing: 10) {
            Image(systemName: hub.icon)
                .font(.subheadline.weight(.semibold))
                .foregroundStyle(.white)
                .frame(width: 32, height: 32)
                .background(Color.yellow.gradient, in: RoundedRectangle(cornerRadius: 8))

            VStack(alignment: .leading, spacing: 2) {
                Text(hub.title)
                    .font(.subheadline)
                    .fontWeight(.semibold)
                Text(hub.subtitle())
                    .font(.caption2)
                    .foregroundStyle(.secondary)
                    .lineLimit(1)
            }

            Spacer()
        }
        .padding(.vertical, 2)
    }

    // MARK: - Event Row

    private func searchEventCard183A(_ event: SearchEvent) -> some View {
        let sportLabel = sportKeyDisplayName(event.sport, facets: viewModel.sportFacets)
        let adapted = SearchEventCardAdapter183A.fromSearchResult(event, sportDisplayName: sportLabel)
        return EventCardView(
            event: adapted,
            reason: event.highlight?.label
        )
    }

    private func searchEventRow(_ event: SearchEvent) -> some View {
        HStack(spacing: 10) {
            VStack(alignment: .leading, spacing: 3) {
                // #5760 — two lines, the same as every other title on this
                // screen. At one line the right arm (short name, probability,
                // EI badge) left roughly 250pt here and "Kansas City Royals vs
                // Boston Red Sox" does not fit in it, so a reader who searched
                // "red sox" got a live row that never said "Red Sox" and two
                // rows they could only tell apart by their chips. The dropped
                // words are always the home side, which is the half a search
                // term most often matches.
                Text("\(event.awayTeam) vs \(event.homeTeam)")
                    .font(.subheadline)
                    .fontWeight(.medium)
                    .lineLimit(2)

                HStack(spacing: 6) {
                    // #5780 — the server's own name for the sport when this page
                    // has it, then the shared rule. Five of six Alcaraz rows read
                    // "OPEN" before this, under a pill saying "ATP US Open".
                    if let sport = sportKeyDisplayName(event.sport, facets: viewModel.sportFacets) {
                        Text(sport)
                            .font(.caption2)
                            .foregroundStyle(.secondary)
                    }
                    // #4021 — see StatusBadge: the suspended arm is clock-gated.
                    StatusBadge(
                        status: event.status, commenceTime: event.commenceTime,
                        // #9208 — the authority's stoppage word ("Canceled").
                        period: event.authorityPeriod,
                        startIsTbd: event.startIsTbd == true,
                        // #5811 — `/api/events/search` serves it.
                        venueClosedNoWinner: event.venueClosedNoWinner == true)
                    // #6444 — EVERY ROW SAYS WHEN. This was gated on
                    // `status == "scheduled"`, which drew the date on the rows
                    // whose badge already reads "In 3h" and withheld it from
                    // the finished ones, where it is the only thing that tells
                    // two fixtures apart. Alex's screenshot is three identical
                    // "Boston Red Sox vs Baltimore Orioles · MLB · FINAL" rows.
                    // The rule is `EventState`'s so the team schedule and the
                    // next row that wants it read one answer.
                    if EventState.listRowPrintsDate(event.status),
                       let commenceTime = event.commenceTime {
                        // A played game prints the DAY and not the clock: see
                        // RelativeTimeText.Style, and the wrapped "Aug 28," /
                        // "4:15 PM" this row measured at before it.
                        RelativeTimeText(
                            dateString: commenceTime,
                            style: EventState.isFinished(event.status) ? .dayOnly : .full,
                            // #8841 — an unannounced start prints "Sep 29 · TBD".
                            startIsTbd: event.startIsTbd == true
                        )
                    }
                }
            }

            Spacer()

            if EventState.isFinished(event.status) {
                if let away = event.awayScore, let home = event.homeScore {
                    Text("\(away) - \(home)")
                        .font(.subheadline)
                        .fontWeight(.medium)
                        .monospacedDigit()
                }
            } else if
                      // #4306 — the title above is away-first and the score arm
                      // above prints `away - home`, so the lone number here
                      // describes the side named FIRST. It used to draw
                      // `homeProbability`, which inverted every scheduled row.
                      //
                      // #4967 — and it drew nothing at all unless `current_odds`
                      // was present, discarding a blend the server had already
                      // computed. The preference order and the served-percent
                      // rule both live in the helper, not here.
                      //
                      // #5363 — and on a draw-priced sport the first-named side
                      // is exactly the side we have no price for, so the helper
                      // hands back HOME instead and this row names it. A bare
                      // number worked here only because it was positional; the
                      // moment it stops describing the side read first, the
                      // position is a lie and the name has to be printed.
                      let firstNamed = firstNamedSideNumber(
                          oddsAway: event.currentOdds?.awayProbability,
                          oddsHome: event.currentOdds?.homeProbability,
                          servedAway: event.currentOdds?.awayRenderedPercent,
                          servedHome: event.currentOdds?.homeRenderedPercent,
                          servedDraw: event.currentOdds?.drawRenderedPercent,
                          heroAway: event.heroProbabilityAway,
                          heroHome: event.heroProbability,
                          sport: event.sport
                      ) {
                HStack(spacing: 4) {
                    if firstNamed.isHome {
                        // #3430 — the PAIR decides the short name: "Tigers" is
                        // not a name when both sides shorten to it.
                        Text(TeamShortName.shortPair(
                            away: event.awayTeam, home: event.homeTeam,
                            sportKey: event.sport
                        ).home)
                            .font(.caption2)
                            .fontWeight(.medium)
                            .lineLimit(1)
                            .foregroundStyle(.secondary)
                    }
                    Text(formatProbability(firstNamed.probability, renderedPercent: firstNamed.percent))
                        .font(.subheadline)
                        .fontWeight(.medium)
                        .monospacedDigit()
                        .foregroundStyle(.blue)
                }
            }

            if let ei = event.ei ?? event.pulse {
                EIBadgeView(ei: ei, size: .sm)
            }
        }
        .padding(.vertical, 2)
    }

    // MARK: - Team Row

    private func searchTeamRow(_ team: SearchTeam) -> some View {
        HStack(spacing: 10) {
            if let logo = team.logo, let url = URL(string: logo) {
                AsyncImage(url: url) { image in
                    image.resizable().scaledToFit()
                } placeholder: {
                    RoundedRectangle(cornerRadius: 4).fill(Color.secondary.opacity(0.2))
                }
                .frame(width: 32, height: 32)
            } else {
                RoundedRectangle(cornerRadius: 4)
                    .fill(Color.secondary.opacity(0.2))
                    .frame(width: 32, height: 32)
                    // #4720 — same served-first fallback as TeamDetailView; fixed
                    // badge font + minimumScaleFactor prevents "K..." / "G..." at .xxxLarge.
                    .overlay(
                        Text(team.abbreviation ?? TeamShortName.abbreviation(team.name))
                            .font(.system(size: 10, weight: .bold))
                            .lineLimit(1)
                            .minimumScaleFactor(0.6)
                            .padding(.horizontal, 2)
                    )
            }
            VStack(alignment: .leading, spacing: 2) {
                Text(team.name).font(.subheadline).fontWeight(.medium)
                HStack(spacing: 6) {
                    if let record = team.record {
                        Text(record).font(.caption2).foregroundStyle(.secondary)
                    }
                    if let sport = sportKeyDisplayName(team.sportKey, facets: viewModel.sportFacets) {
                        Text(sport)
                            .font(.caption2).foregroundStyle(.secondary)
                    }
                }
            }
            Spacer()
        }
        .padding(.vertical, 2)
    }

    // MARK: - Family Rows (#3124)

    /// One answer inside a family card: the question on the left, its leader and
    /// probability on the right.
    ///
    /// Deliberately NOT `searchFuturesRow`. That row exists to tell loose results
    /// apart, so it prints the source badge and the category — and inside a family
    /// those are the two things that made the page look broken, because the
    /// duplicate pair differs by nothing else. Here the source is dropped: which
    /// venue is quoting is not the reader's question (the blend is the product),
    /// and a family is a set of questions, so the answer belongs on each row.
    @ViewBuilder
    private func searchFamilySectionHeader(label: String, totalCount: Int) -> some View {
        let countText = "\(totalCount) market\(totalCount == 1 ? "" : "s")"
        if dynamicTypeSize.isAccessibilitySize {
            VStack(alignment: .leading, spacing: 2) {
                Text(label)
                    .font(.subheadline.weight(.semibold))
                    .foregroundStyle(DS.textPrimary)
                    .textCase(nil)
                    .fixedSize(horizontal: false, vertical: true)
                Text(countText)
                    .font(.caption.weight(.medium))
                    .foregroundStyle(DS.textSecondaryReadable)
                    .textCase(nil)
            }
        } else {
            HStack(alignment: .firstTextBaseline, spacing: 8) {
                Text(label)
                    .font(.subheadline.weight(.semibold))
                    .foregroundStyle(DS.textPrimary)
                    .textCase(nil)
                Spacer(minLength: 4)
                Text(countText)
                    .font(.caption.weight(.medium))
                    .foregroundStyle(DS.textSecondaryReadable)
                    .textCase(nil)
                    .fixedSize(horizontal: true, vertical: false)
            }
        }
    }

    /// Standard Search market row inside a family card (#14657 / #10298):
    /// question on the left (stacked above leader+percent at accessibility text sizes),
    /// its leader and bold monospaced percent beside it.
    private func searchFamilyRow(
        _ market: SearchFuturesMarket,
        prominent: Bool,
        isAccessibilitySize: Bool? = nil
    ) -> some View {
        SearchFamilyMarketRowView15205(
            market: market,
            prominent: prominent,
            isAccessibilitySize: isAccessibilitySize ?? dynamicTypeSize.isAccessibilitySize
        )
    }

    /// #15205: two-outcome family rows show both outcomes & fitted percentages,
    /// while multi-outcome/ladder/verdict/related-game rows keep their leader readout.
    struct SearchFamilyMarketRowView15205: View {
        let market: SearchFuturesMarket
        var prominent: Bool = true
        var isAccessibilitySize: Bool = false

        var body: some View {
            Group {
                if let pair = TwoOutcomePairDisplay15205.pair(for: market) {
                    VStack(alignment: .leading, spacing: 6) {
                        Text(market.name)
                            .font(.subheadline)
                            .fontWeight(prominent ? .semibold : .regular)
                            .foregroundStyle(Color.primary)
                            .lineLimit(isAccessibilitySize ? nil : 2)
                            .fixedSize(horizontal: false, vertical: true)

                        TwoOutcomeRowsView15205(
                            rows: pair.rows,
                            nameFont: .subheadline,
                            percentFont: .subheadline.weight(.semibold),
                            spacing: 4
                        )
                    }
                } else if isAccessibilitySize {
                    VStack(alignment: .leading, spacing: 4) {
                        Text(market.name)
                            .font(.subheadline)
                            .fontWeight(prominent ? .semibold : .regular)
                            .foregroundStyle(Color.primary)
                            .fixedSize(horizontal: false, vertical: true)

                        searchFamilyRowTrailing(market, isAccessibilitySize: true)
                    }
                } else {
                    HStack(alignment: .firstTextBaseline, spacing: 8) {
                        Text(market.name)
                            .font(.subheadline)
                            .fontWeight(prominent ? .semibold : .regular)
                            .foregroundStyle(Color.primary)
                            .lineLimit(2)

                        Spacer(minLength: 4)

                        searchFamilyRowTrailing(market, isAccessibilitySize: false)
                    }
                }
            }
            .padding(.vertical, 2)
        }

        @ViewBuilder
        private func searchFamilyRowTrailing(
            _ market: SearchFuturesMarket,
            isAccessibilitySize: Bool
        ) -> some View {
            if let listing = market.relatedGameListing {
                Text(listing.label)
                    .font(.caption)
                    .foregroundStyle(.blue)
                    .lineLimit(1)
                    .layoutPriority(1)
            } else if let leader = market.dateLadderAnswer ?? SearchGrouping.leaderOutcome(market),
                      let probability = leader.probability {
                HStack(alignment: .firstTextBaseline, spacing: 4) {
                    Text(leader.name)
                        .font(.caption)
                        .foregroundStyle(DS.textSecondaryReadable)
                        .lineLimit(isAccessibilitySize ? nil : 1)
                        .fixedSize(horizontal: false, vertical: isAccessibilitySize)
                    // #8640: a leader the venue has already called is a result,
                    // not a price — "Kevin Warsh Won", never "Kevin Warsh >99%".
                    if let verdict = leader.verdict(in: market) {
                        Text(verdict.label)
                            .font(.subheadline)
                            .fontWeight(verdict == .won ? .semibold : .regular)
                            .foregroundStyle(verdict == .won ? DS.emerald : Color.secondary)
                            .fixedSize(horizontal: true, vertical: false)
                    } else {
                        Text(formatProbability(probability, renderedPercent: leader.renderedPercent))
                            .font(.subheadline)
                            .fontWeight(.semibold)
                            .monospacedDigit()
                            .foregroundStyle(Color.primary)
                            .fixedSize(horizontal: true, vertical: false)
                    }
                }
                .layoutPriority(1)
            } else if market.noRecentProbability == true {
                Text("No recent probability")
                    .font(.caption)
                    .foregroundStyle(.secondary)
                    .layoutPriority(1)
            } else if let count = market.outcomeCount {
                // No priced leader is a real state, not a blank: a market with 48
                // runners and no quote should say so rather than print nothing.
                Text("\(count) outcome\(count == 1 ? "" : "s")")
                    .font(.caption)
                    .foregroundStyle(.secondary)
                    .layoutPriority(1)
            }
        }
    }

    /// A tournament/ceremony concept — named as the thing, not as the market.
    private func searchConceptRow(_ concept: SearchEventConcept) -> some View {
        VStack(alignment: .leading, spacing: 2) {
            if let domain = concept.domain {
                Text(domain.uppercased())
                    .font(.system(size: 10, weight: .medium))
                    .foregroundStyle(.secondary)
            }
            Text(concept.name)
                .font(.subheadline)
                .fontWeight(.medium)
                .lineLimit(2)
        }
        .padding(.vertical, 2)
    }

    // MARK: - Futures Row

    private func searchFuturesRow(_ market: SearchFuturesMarket) -> some View {
        SearchFuturesRowView15205(market: market)
    }

    /// #15205: draws both outcomes + fitted percentages on two-outcome Search rows.
    struct SearchFuturesRowView15205: View {
        let market: SearchFuturesMarket
        @Environment(\.dynamicTypeSize) private var dynamicTypeSize

        var body: some View {
            VStack(alignment: .leading, spacing: 4) {
                if dynamicTypeSize.isAccessibilitySize {
                    Text(market.name)
                        .font(.subheadline)
                        .fontWeight(.medium)
                        .foregroundStyle(.primary)
                        .fixedSize(horizontal: false, vertical: true)
                } else {
                    Text(market.name)
                        .font(.subheadline)
                        .fontWeight(.medium)
                        .foregroundStyle(.primary)
                        .lineLimit(2)
                }

                HStack(spacing: 6) {
                    if let category = market.llmSportCategory ?? market.category {
                        // #5723: `.capitalized` printed the raw key — "ufc" returns
                        // ten futures rows all labelled "Mma" (Alex, bug report 145,
                        // the half #1938 closed without checking this tab), and a
                        // table-tennis row read "Table_Tennis".
                        Text(sportCategoryDisplayName(category))
                            .font(.caption2)
                            .foregroundStyle(.secondary)
                    }
                    if let source = market.source,
                       let sourceLabel = SourceLabels.cardFaceLabel(for: source) {
                        let sourceColor: Color = source == "odds_api" ? Color(hex: "#d97706") : .secondary
                        Text(sourceLabel)
                            .font(.system(size: 9, weight: .medium))
                            .foregroundStyle(sourceColor)
                            .padding(.horizontal, 5)
                            .padding(.vertical, 1)
                            .background(sourceColor.opacity(0.12))
                            .clipShape(Capsule())
                    }
                }

                if let listing = market.relatedGameListing {
                    Text(listing.label)
                        .font(.caption)
                        .foregroundStyle(.blue)
                        .lineLimit(1)
                } else if let pair = TwoOutcomePairDisplay15205.pair(for: market) {
                    TwoOutcomeRowsView15205(
                        rows: pair.rows,
                        nameFont: .caption,
                        percentFont: .caption.weight(.semibold),
                        spacing: 3
                    )
                } else if let top = market.dateLadderAnswer ?? market.numericalLadderAnswer ?? market.topOutcomes?.first {
                    HStack(spacing: 4) {
                        Text(top.name)
                            .font(.caption)
                            .foregroundStyle(.secondary)
                        if let verdict = top.verdict(in: market) {
                            Text(verdict.label)
                                .font(.caption)
                                .fontWeight(verdict == .won ? .semibold : .regular)
                                .foregroundStyle(verdict == .won ? DS.emerald : Color.secondary)
                        } else if let prob = top.probability {
                            Text(formatProbability(prob, renderedPercent: top.renderedPercent))
                                .font(.caption)
                                .fontWeight(.medium)
                                .monospacedDigit()
                        }
                    }
                } else if market.noRecentProbability == true {
                    Text("No recent probability")
                        .font(.caption)
                        .foregroundStyle(.secondary)
                }

                if let ns = market.numberSearch,
                   let reason = NumberSearchShortcuts15578.cardReasonLabel(for: ns) {
                    Text(reason)
                        .font(.caption2.weight(.semibold).monospacedDigit())
                        .foregroundStyle(DS.blueReadable)
                        .padding(.horizontal, 7)
                        .padding(.vertical, 2)
                        .background(DS.blueReadable.opacity(0.12), in: Capsule())
                        .fixedSize(horizontal: false, vertical: true)
                        .accessibilityIdentifier("search15578.cardReason")
                }
            }
            .padding(.vertical, 2)
        }
    }

    /// #10298 — a game's own venue listing, beside that game's card: a link
    /// to its questions in place of a leader and a percentage (#10089).
    private func relatedGameListingText(_ listing: RelatedGameListing, font: Font) -> some View {
        Text(listing.label)
            .font(font)
            .foregroundStyle(.blue)
            .lineLimit(1)
    }

    /// "Won" / "Lost" in the slot the percentage would take (#8640). Web's
    /// ANSWERS row colours them the same way: a win in the live accent, a loss
    /// muted.
    private func searchVerdictText(_ verdict: OutcomeVerdict, font: Font) -> some View {
        Text(verdict.label)
            .font(font)
            .fontWeight(verdict == .won ? .semibold : .regular)
            .foregroundStyle(verdict == .won ? DS.emerald : Color.secondary)
    }

    @ViewBuilder
    private func searchSourceBadge(_ source: String) -> some View {
        if let label = SourceLabels.cardFaceLabel(for: source) {
            let color: Color = {
                switch source {
                case "odds_api": return Color(hex: "#d97706")
                default: return .secondary
                }
            }()
            Text(label)
                .font(.system(size: 9, weight: .medium))
                .foregroundStyle(color)
                .padding(.horizontal, 5)
                .padding(.vertical, 1)
                .background(color.opacity(0.12))
                .clipShape(Capsule())
        }
    }
}

// MARK: - Mac keyboard selection (#10878 / #4940)

private extension View {
    /// Marks the result row the Mac arrow keys picked — a tint and an outline,
    /// and the selected trait so VoiceOver says so — and gives the row its route
    /// as a scroll id. iPhone and iPad get the row back untouched.
    @ViewBuilder
    func macKeyboardRow(_ route: Route, in selection: MacKeyboardSelection10878<Route>) -> some View {
        #if os(macOS)
        let selected = selection.isSelected(route)
        self
            .background(
                RoundedRectangle(cornerRadius: 8)
                    .fill(selected ? Color.accentColor.opacity(0.14) : Color.clear)
            )
            .overlay(
                RoundedRectangle(cornerRadius: 8)
                    .stroke(selected ? Color.accentColor.opacity(0.6) : Color.clear, lineWidth: 1.5)
            )
            .accessibilityAddTraits(selected ? .isSelected : [])
            .id(route)
        #else
        self
        #endif
    }

    /// #10878 — right-click on a game or market result: Copy Link, Share, and
    /// for a game Open in New Window. Attached where `macKeyboardRow` is, so the
    /// right-click target is the keyboard-highlight area; a right-click never
    /// navigates and never moves the pick. iPhone and iPad get the row back
    /// untouched.
    @ViewBuilder
    func macResultMenu(_ route: Route) -> some View {
        #if os(macOS)
        modifier(MacSearchResultMenu(route: route))
        #else
        self
        #endif
    }

    /// Keeps the picked row on screen as the arrows move past the visible edge.
    @ViewBuilder
    func macKeyboardScroll(to route: Route?) -> some View {
        #if os(macOS)
        ScrollViewReader { proxy in
            self.onChange(of: route) { _, route in
                guard let route else { return }
                proxy.scrollTo(route)
            }
        }
        #else
        self
        #endif
    }
}

#if os(macOS)
/// #10878 — the right-click menu `macResultMenu` attaches. Every item comes
/// from `MacSearchResultAction10878`, so a route with no actions gets no menu
/// and the links are exactly the ones Sports and My Stuff copy.
private struct MacSearchResultMenu: ViewModifier {
    let route: Route
    @Environment(\.openWindow) private var openWindow

    @ViewBuilder
    func body(content: Content) -> some View {
        let actions = MacSearchResultAction10878.actions(for: route)
        if actions.isEmpty {
            content
        } else {
            content.contextMenu {
                ForEach(actions, id: \.self) { action in
                    switch action {
                    case .copyLink(let link):
                        Button {
                            MacSearchResultAction10878.trackCopyLink(for: route)
                            copyToClipboard(link)
                        } label: {
                            Label(action.title, systemImage: action.systemImage)
                        }
                    case .share(let url):
                        ShareLink(item: url) {
                            Label(action.title, systemImage: action.systemImage)
                        }
                    case .openInNewWindow(let eventID):
                        Button {
                            openWindow(value: eventID)
                        } label: {
                            Label(action.title, systemImage: action.systemImage)
                        }
                    }
                }
            }
        }
    }
}
#endif

extension SearchView {
    /// Standard Search family detail view using the exact Search family row styling (#14657).
    func searchFamilyDetailView14657(for family: SearchFuturesFamily) -> some View {
        SearchFuturesFamilyDetailView14657(family: family) { market, isHeadline, isAX in
            searchFamilyRow(market, prominent: isHeadline, isAccessibilitySize: isAX)
        }
    }
}

/// Detail list opened from a `SearchFuturesFamily` card's `See all` footer (#14657),
/// listing the headline market followed by all returned member markets.
struct SearchFuturesFamilyDetailView14657<RowContent: View>: View {
    let family: SearchFuturesFamily
    let rowContent: (SearchFuturesMarket, Bool, Bool) -> RowContent
    @Environment(\.dynamicTypeSize) private var dynamicTypeSize

    private var allMarkets: [(market: SearchFuturesMarket, isHeadline: Bool)] {
        [(family.headline, true)] + family.members.map { ($0, false) }
    }

    var body: some View {
        List {
            Section {
                ForEach(allMarkets, id: \.market.id) { item in
                    NavigationLink(value: Route.futuresDetail(id: item.market.id)) {
                        rowContent(item.market, item.isHeadline, dynamicTypeSize.isAccessibilitySize)
                    }
                }
            } header: {
                Text("\(allMarkets.count) markets")
            } footer: {
                if let more = SearchGrouping.moreBelowLabel(family) {
                    Text(more)
                        .font(.caption2)
                        .foregroundStyle(.secondary)
                }
            }
        }
        #if os(iOS)
        .listStyle(.insetGrouped)
        #endif
        .navigationTitle(family.label)
        #if os(iOS)
        .navigationBarTitleDisplayMode(.inline)
        #endif
    }
}
