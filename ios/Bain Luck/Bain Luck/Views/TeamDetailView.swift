import Combine
import SwiftUI

/// Pure copy & state helper for `#13604` (`futures_unavailable` and `futures_partial` on `/api/teams/{slug}`).
enum TeamFuturesAvailabilityCopy13604 {
    static let unavailableTitle = "Couldn't load season futures"
    static let unavailableDetail = "This team's futures didn't finish loading."

    static func partialMessage(omittedCount: Int?) -> String {
        if let count = omittedCount, count == 1 {
            return "1 more future couldn't be loaded right now."
        }
        if let count = omittedCount, count > 1 {
            return "\(count) more futures couldn't be loaded right now."
        }
        return "Some season futures couldn't be loaded right now."
    }
}

@MainActor
final class TeamFuturesRetryController13604: ObservableObject {
    @Published var pageOverride: TeamPageResponse?
    @Published var isRetrying = false
    @Published var retryFailed = false

    func retry(
        fetcher: @Sendable () async throws -> TeamPageResponse
    ) async -> TeamPageResponse? {
        guard !isRetrying else { return nil }
        isRetrying = true
        retryFailed = false
        defer { isRetrying = false }
        do {
            let reloaded = try await fetcher()
            pageOverride = reloaded
            return reloaded
        } catch {
            retryFailed = true
            return nil
        }
    }
}

/// #7036, fourth arm — the team page's own 64pt identity tile, resolved through
/// the contrast floor.
///
/// The tile is `.fill(Color(hex: primaryColor))` with
/// `.overlay(Text(abbreviation).foregroundStyle(.white))`, so the letters are
/// WHITE and the fill is the club's. That is the same judgement as a colour
/// painted as text on a white card and not a second one: the pair being weighed
/// is (white, colour) in both directions, so `(1.05)/(L + 0.05)` is the same
/// ratio and `TeamTextContrast`'s floor answers it unchanged.
///
/// **What this is reachable BY, measured rather than inferred (2026-09-20).** The
/// tile is `AsyncImage`'s `placeholder:`, so it is on screen while the crest
/// loads and stays on screen when the fetch fails — it is not the state of a
/// club that has no crest. There are no such clubs: `teams` holds **0** rows
/// with a `primary_color` and no logo url. So this is the FAILURE path, and what
/// it fixes is that for the 146 clubs under 3:1 the fallback was itself blank.
/// A fallback that exists to survive a dead image, and is invisible for one club
/// in ten, is not a fallback. Do not restate this as "Fulham's team page is
/// blank" — Fulham's crest returns 200.
///
/// `#6B7280` (4.83:1) is the fill this view already used for a team with no
/// stored colour.
enum TeamDetailTeamColour {
    static let fallbackHex = "#6B7280"

    /// The tile's letters are white, so the white-card floor comes first in both appearances. In
    /// dark appearance the fill is then lifted off the dark page as well (#13764).
    static func logoTileHex(_ storedHex: String?, colorScheme: ColorScheme = .light) -> String {
        TeamTextContrast.textHexOnSurface(
            TeamTextContrast.usableForText(storedHex),
            fallback: fallbackHex,
            colorScheme: colorScheme
        )
    }
}

/// #14911 — distinguishes genuine 404 missing-team responses from refused/failed
/// reads (429 / 5xx / timeout) so the Team Page never labels a rate-limit refusal "Team Not Found".
enum TeamPageLoadError14911: Equatable {
    case notFound
    case loadFailed

    static func classify(_ error: Error) -> TeamPageLoadError14911 {
        if let apiError = error as? APIError,
           case .httpError(let statusCode, _) = apiError,
           statusCode == 404 {
            return .notFound
        }
        return .loadFailed
    }
}

struct TeamDetailView: View {
    let slug: String
    @Environment(\.colorScheme) private var colorScheme
    @Environment(\.dynamicTypeSize) private var dynamicTypeSize

    @EnvironmentObject private var pinManager: PinManager
    @State private var data: TeamPageResponse?
    @State private var loading = true
    @State private var loadError: TeamPageLoadError14911?
    /// #9368 — best-effort, like the web page: a failed or absent grid hides the
    /// Division Race and changes nothing else.
    @State private var race: TeamDivisionRace.Race?
    /// #10234 — the grid fetch has finished (or was never needed).
    @State private var raceSettled = false
    /// #14653 — distinguish a failed championship grid fetch from an absent division race.
    @State private var raceLoadFailed = false
    @State private var retryingRace = false
    /// #12823 — outcome labels resolved from `/api/futures/{id}` for unquantified totals
    /// containers (`"Pro Football: 2026 Regular Season Win Totals"` -> `"O 9.5 — New England Patriots"` -> `"10+ wins"`).
    @State private var resolvedTotalsOutcomeNames: [Int: String] = [:]
    @StateObject private var retryController: TeamFuturesRetryController13604
    private let skipNetworkLoad: Bool
    private let preloadedAvatarImages: [URL: Image]
    private let retryTeamPageOverride: (@Sendable () async throws -> TeamPageResponse)?
    private let teamPageFetchOverride: (@Sendable (_ slug: String) async throws -> TeamPageResponse)?
    private let championshipGridFetchOverride: (@Sendable (_ gridSlug: String) async throws -> ChampionshipGridResponse)?
    private let futuresDetailFetchOverride: (@Sendable (_ marketId: Int) async throws -> FuturesMarketDetail)?
    private let gridLoadBudget: Duration

    init(slug: String) {
        self.slug = slug
        self.skipNetworkLoad = false
        self.preloadedAvatarImages = [:]
        self.retryTeamPageOverride = nil
        self.teamPageFetchOverride = nil
        self.championshipGridFetchOverride = nil
        self.futuresDetailFetchOverride = nil
        self.gridLoadBudget = .milliseconds(1500)
        self._retryController = StateObject(wrappedValue: TeamFuturesRetryController13604())
    }

    #if DEBUG
    init(
        slug: String,
        loadedPageForTest: TeamPageResponse,
        raceForTest: TeamDivisionRace.Race? = nil,
        preloadedAvatarImagesForTest: [URL: Image] = [:],
        resolvedTotalsOutcomeNamesForTest: [Int: String] = [:],
        retryTeamPageForTest: (@Sendable () async throws -> TeamPageResponse)? = nil,
        retryControllerForTest: TeamFuturesRetryController13604? = nil
    ) {
        self.slug = slug
        self.skipNetworkLoad = true
        self.preloadedAvatarImages = preloadedAvatarImagesForTest
        self.retryTeamPageOverride = retryTeamPageForTest
        self.teamPageFetchOverride = nil
        self.championshipGridFetchOverride = nil
        self.futuresDetailFetchOverride = nil
        self.gridLoadBudget = .milliseconds(1500)
        self._retryController = StateObject(wrappedValue: retryControllerForTest ?? TeamFuturesRetryController13604())
        self._data = State(initialValue: loadedPageForTest)
        self._loading = State(initialValue: false)
        self._race = State(initialValue: raceForTest)
        self._raceSettled = State(initialValue: true)
        self._resolvedTotalsOutcomeNames = State(initialValue: resolvedTotalsOutcomeNamesForTest)
    }

    init(
        slug: String,
        teamPageFetchForTest: @escaping @Sendable (_ slug: String) async throws -> TeamPageResponse,
        championshipGridFetchForTest: (@Sendable (_ gridSlug: String) async throws -> ChampionshipGridResponse)? = nil,
        futuresDetailFetchForTest: (@Sendable (_ marketId: Int) async throws -> FuturesMarketDetail)? = nil,
        gridLoadBudget: Duration = .milliseconds(1500)
    ) {
        self.slug = slug
        self.skipNetworkLoad = false
        self.preloadedAvatarImages = [:]
        self.retryTeamPageOverride = nil
        self.teamPageFetchOverride = teamPageFetchForTest
        self.championshipGridFetchOverride = championshipGridFetchForTest
        self.futuresDetailFetchOverride = futuresDetailFetchForTest
        self.gridLoadBudget = gridLoadBudget
        self._retryController = StateObject(wrappedValue: TeamFuturesRetryController13604())
    }
    #endif

    var body: some View {
        Group {
            if loading {
                ProgressView()
            } else if let loadError {
                switch loadError {
                case .notFound:
                    ContentUnavailableView(
                        "Team not found",
                        systemImage: "person.crop.circle.badge.questionmark",
                        description: Text("We couldn't find that team.")
                    )
                case .loadFailed:
                    ScrollView {
                        VStack(spacing: 16) {
                            Image(systemName: "arrow.clockwise")
                                .font(.title2)
                                .foregroundStyle(DS.textSecondaryReadable)
                                .accessibilityHidden(true)
                            Text("Couldn't load team")
                                .font(.subheadline.weight(.medium))
                                .foregroundStyle(DS.textPrimary)
                                .multilineTextAlignment(.center)
                                .fixedSize(horizontal: false, vertical: true)
                            Text("Try again in a moment.")
                                .font(.caption)
                                .foregroundStyle(DS.textSecondaryReadable)
                                .multilineTextAlignment(.center)
                                .fixedSize(horizontal: false, vertical: true)
                            Button("Try again") {
                                Task { await loadTeam() }
                            }
                            .font(.subheadline.weight(.semibold))
                            .buttonStyle(.borderedProminent)
                            .tint(DS.blueReadable)
                            .frame(minHeight: 44)
                            .accessibilityIdentifier("team-detail-retry-button")
                        }
                        .frame(maxWidth: .infinity)
                        .padding(.horizontal, 24)
                        .padding(.vertical, 60)
                    }
                    .frame(maxWidth: .infinity, maxHeight: .infinity)
                    .background(DS.surface)
                    .noteReviewPromptTrouble12304()
                }
            } else if let activeData = retryController.pageOverride ?? data {
                teamContent(activeData)
            }
        }
        .onAppear { AnalyticsService.trackScreen(name: "team_\(slug)", type: "team") }
        .task { await loadTeam() }
    }

    private enum GridLoadOutcome14653: Sendable {
        case loaded(ChampionshipGridResponse)
        case failed
        case timedOut
    }

    @MainActor
    private func loadTeam() async {
        guard !skipNetworkLoad else { return }
        loading = true
        loadError = nil
        let currentSlug = slug
        let pageFetcher = teamPageFetchOverride
        let gridFetcher = championshipGridFetchOverride
        let detailFetcher = futuresDetailFetchOverride
        let budget = gridLoadBudget
        do {
            let page: TeamPageResponse
            if let pageFetcher {
                page = try await pageFetcher(currentSlug)
            } else {
                page = try await APIClient.shared.fetchTeamPage(slug: currentSlug)
            }

            // #14341 — load resolved totals labels and the championship grid together
            // (bounded by `gridLoadBudget`) before clearing `loading`, so Division
            // Race, `#rank` badges, and Season Futures pruning publish in one frame.
            // On slow networks, worst-case first-paint wait adds up to `gridLoadBudget` (1.5s).
            let gridSlug = TeamDivisionRace.gridSlug(sportKey: page.team.sportKey)
            async let resolvedLinesTask = Self.resolveMissingTotalsOutcomeNames(
                for: page.futures,
                fetcher: detailFetcher
            )
            async let gridTask: GridLoadOutcome14653? = {
                guard let gridSlug else { return nil }
                return await Self.loadGridWithBudget(
                    slug: gridSlug,
                    budget: budget,
                    fetcher: gridFetcher
                )
            }()

            let resolvedLines = await resolvedLinesTask
            let gridOutcome = await gridTask
            guard !Task.isCancelled else { return }

            resolvedTotalsOutcomeNames = resolvedLines
            switch gridOutcome {
            case .loaded(let grid):
                race = TeamDivisionRace.build(grid: grid, teamId: page.team.id, teamName: page.team.name)
                raceLoadFailed = false
            case .failed:
                race = nil
                raceLoadFailed = true
            case .timedOut, nil:
                race = nil
                raceLoadFailed = false
            }
            raceSettled = true
            data = page
            loading = false
        } catch {
            guard !Task.isCancelled else { return }
            if DiscoverViewModel.isCancellation(error) { return }
            self.loadError = TeamPageLoadError14911.classify(error)
            loading = false
        }
    }

    private nonisolated static func loadGridWithBudget(
        slug: String,
        budget: Duration,
        fetcher: (@Sendable (_ gridSlug: String) async throws -> ChampionshipGridResponse)?
    ) async -> GridLoadOutcome14653 {
        await withTaskGroup(of: GridLoadOutcome14653.self) { group in
            group.addTask {
                do {
                    let grid: ChampionshipGridResponse
                    if let fetcher {
                        grid = try await fetcher(slug)
                    } else {
                        grid = try await APIClient.shared.fetchChampionshipGrid(slug: slug)
                    }
                    return .loaded(grid)
                } catch {
                    return DiscoverViewModel.isCancellation(error) ? .timedOut : .failed
                }
            }
            group.addTask {
                try? await Task.sleep(for: budget)
                return .timedOut
            }
            let first = await group.next() ?? .timedOut
            group.cancelAll()
            return first
        }
    }

    @MainActor
    private func retryDivisionRace() async {
        guard !retryingRace,
              let team = data?.team,
              let gridSlug = TeamDivisionRace.gridSlug(sportKey: team.sportKey) else { return }
        retryingRace = true
        defer { retryingRace = false }
        let fetcher = championshipGridFetchOverride
        do {
            let grid: ChampionshipGridResponse
            if let fetcher {
                grid = try await fetcher(gridSlug)
            } else {
                grid = try await APIClient.shared.fetchChampionshipGrid(slug: gridSlug)
            }
            guard !Task.isCancelled else { return }
            race = TeamDivisionRace.build(grid: grid, teamId: team.id, teamName: team.name)
            raceLoadFailed = false
            raceSettled = true
        } catch {
            guard !Task.isCancelled else { return }
            if !DiscoverViewModel.isCancellation(error) {
                raceLoadFailed = true
            }
        }
    }

    @MainActor
    private func retryFuturesLoad() async {
        let currentSlug = slug
        let fetcher: @Sendable () async throws -> TeamPageResponse = retryTeamPageOverride ?? {
            try await APIClient.shared.fetchTeamPage(slug: currentSlug, requiresNetwork: true)
        }
        if let reloaded = await retryController.retry(fetcher: fetcher) {
            let resolvedLines = await Self.resolveMissingTotalsOutcomeNames(
                for: reloaded.futures,
                fetcher: futuresDetailFetchOverride
            )
            resolvedTotalsOutcomeNames = resolvedLines
            data = reloaded
        }
    }

    private static func resolveMissingTotalsOutcomeNames(
        for futures: [TeamFutureItem],
        fetcher: (@Sendable (_ marketId: Int) async throws -> FuturesMarketDetail)? = nil
    ) async -> [Int: String] {
        var seenMarkets: Set<Int> = []
        let candidateMarketIds = futures
            .filter { TeamFutureRowPresentation.needsTotalsLineResolution($0) }
            .compactMap { item -> Int? in
                guard seenMarkets.insert(item.marketId).inserted else { return nil }
                return item.marketId
            }
            .prefix(3)
        guard !candidateMarketIds.isEmpty else { return [:] }

        return await withTaskGroup(of: [(Int, String)].self) { group in
            for marketId in candidateMarketIds {
                group.addTask {
                    let detail: FuturesMarketDetail?
                    if let fetcher {
                        detail = try? await fetcher(marketId)
                    } else {
                        detail = try? await APIClient.shared.fetchFuturesDetail(id: marketId)
                    }
                    guard let detail else { return [] }
                    return detail.outcomes.map { ($0.id, $0.name) }
                }
            }
            var map: [Int: String] = [:]
            for await pairs in group {
                for (oid, name) in pairs {
                    map[oid] = name
                }
            }
            return map
        }
    }

    static let readableDetailMaxWidth: CGFloat = 720

    @ViewBuilder
    private func teamHeroLogo(_ team: TeamPageTeam) -> some View {
        if let logo = team.logoLarge ?? team.logoSmall, let url = URL(string: logo) {
            if let preloaded = preloadedAvatarImages[url] {
                preloaded
                    .resizable()
                    .scaledToFit()
                    .frame(width: 64, height: 64)
            } else {
                AsyncImage(url: url) { image in
                    image.resizable().scaledToFit()
                } placeholder: {
                    RoundedRectangle(cornerRadius: 8)
                        .fill(Color(hex: TeamDetailTeamColour.logoTileHex(team.primaryColor, colorScheme: colorScheme)))
                        // #4720 — the served abbreviation still wins; the
                        // FALLBACK was one raw character ("1" for
                        // "1. FC Heidenheim 1846") and is now the app's badge.
                        .overlay(Text(team.abbreviation ?? TeamShortName.abbreviation(team.name)).font(.title2).bold().foregroundStyle(.white))
                }
                .frame(width: 64, height: 64)
            }
        }
    }

    private func teamHeroIdentity(_ team: TeamPageTeam, singleLineTitle: Bool) -> some View {
        VStack(alignment: .leading, spacing: 4) {
            Text(team.name)
                .font(singleLineTitle ? .title3.bold() : .title2.bold())
                .lineLimit(singleLineTitle ? 1 : nil)
                .fixedSize(horizontal: singleLineTitle, vertical: true)
            HStack(spacing: 8) {
                if let record = team.record {
                    Text(record).font(.subheadline).foregroundStyle(.secondary)
                }
                if let sport = team.sportName {
                    Text(sport).font(.caption).foregroundStyle(.secondary)
                }
            }
        }
    }

    private func teamHeroLogoCompact(_ team: TeamPageTeam) -> some View {
        teamHeroLogo(team)
            .scaleEffect(52.0 / 64.0)
            .frame(width: 52, height: 52)
    }

    private func teamContent(_ data: TeamPageResponse) -> some View {
        let team = data.team
        let followSubject = FollowedSubject295A.team(
            slug: team.slug,
            teamId: team.id,
            name: team.name,
            sportKey: team.sportKey,
            logoUrl: team.logoSmall ?? team.logoLarge,
            primaryColor: team.primaryColor
        )
        let alertsContextId = "team-page:\(team.slug)"
        return List {
            // Hero
            Section {
                VStack(alignment: .leading, spacing: 12) {
                    ViewThatFits(in: .horizontal) {
                        HStack(spacing: 12) {
                            teamHeroLogoCompact(team)
                            teamHeroIdentity(team, singleLineTitle: true)
                            Spacer(minLength: 6)
                            FollowButton295A(subject: followSubject, pageContextId: alertsContextId, compact: true)
                        }

                        VStack(alignment: .leading, spacing: 12) {
                            HStack(spacing: 14) {
                                teamHeroLogo(team)
                                teamHeroIdentity(team, singleLineTitle: false)
                            }
                            FollowButton295A(subject: followSubject, pageContextId: alertsContextId)
                        }
                    }

                    GameAlertsInlinePageSlot295A(contextId: alertsContextId)
                }
                .listRowBackground(Color.clear)
            }

            // Championship Path
            if !data.championshipPath.isEmpty {
                Section("Championship Path") {
                    ForEach(data.championshipPath) { entry in
                        NavigationLink(value: Route.futuresDetail(id: entry.marketId)) {
                            HStack {
                                Text(entry.label).font(.subheadline)
                                Spacer()
                                // #11493: the grid's verdict, never the residual 0.1%.
                                switch ChampionshipPathPresentation.value(entry) {
                                case .percent(let text):
                                    HStack(spacing: 4) {
                                        Text(text)
                                            .font(.subheadline).bold().monospacedDigit()
                                        if let mark = SourceMarkButton(entry.sourceMark, number: entry.probability, numberSize: 15, compactRow: true) {
                                            mark.buttonStyle(.borderless)
                                        }
                                    }
                                case .out:
                                    HStack(spacing: 4) {
                                        Text(TeamFutureRowPresentation.outBadge)
                                            .font(.subheadline).bold()
                                            .foregroundStyle(.secondary)
                                        if let mark = SourceMarkButton(entry.sourceMark, number: nil, numberSize: 15, compactRow: true) {
                                            mark.buttonStyle(.borderless)
                                        }
                                    }
                                case .won:
                                    HStack(spacing: 4) {
                                        Text(TeamFutureRowPresentation.wonBadge)
                                            .font(.subheadline).bold()
                                            .foregroundStyle(.green)
                                        if let mark = SourceMarkButton(entry.sourceMark, number: nil, numberSize: 15, compactRow: true) {
                                            mark.buttonStyle(.borderless)
                                        }
                                    }
                                case .none:
                                    EmptyView()
                                }
                                // #10234: the division rank agrees with the race below.
                                if let rank = TeamDivisionRace.pathRank(
                                    entry, race: race, raceSettled: raceSettled) {
                                    Text("#\(rank)").font(.caption).foregroundStyle(.secondary)
                                }
                            }
                        }
                        .macBrowseRowMenu(.futuresDetail(id: entry.marketId), pinManager: pinManager)
                    }
                }
            }

            // Upcoming Games (Ruling 183-A: unified game card, Size S)
            if !data.upcomingEvents.isEmpty {
                Section("Upcoming") {
                    ForEach(data.upcomingEvents) { event in
                        NavigationLink(value: Route.eventDetail(id: event.id)) {
                            teamGameCard183A(event, team: team)
                        }
                        .macBrowseRowMenu(.eventDetail(id: event.id), pinManager: pinManager)
                    }
                }
            }

            // Recent Games (Ruling 183-A: unified game card, Size S)
            if !data.recentEvents.isEmpty {
                Section("Recent") {
                    ForEach(data.recentEvents) { event in
                        NavigationLink(value: Route.eventDetail(id: event.id)) {
                            teamGameCard183A(event, team: team)
                        }
                        .macBrowseRowMenu(.eventDetail(id: event.id), pinManager: pinManager)
                    }
                }
            }

            // #9368 — web's order: the race, then the list it makes honest.
            if let race {
                divisionRaceSection(race)
            } else if raceLoadFailed {
                divisionRaceFailedSection
            }

            // #9396: only omit questions actually answered above; a tier
            // alone cannot distinguish titles from seeds, advancement or awards.
            let seasonFutures = TeamDivisionRace.seasonFutures(
                data.futures, championshipPath: data.championshipPath, race: race,
                sportKey: data.team.sportKey)
            let rowsByOutcomeId = Dictionary(
                seasonFutures.compactMap { future in
                    TeamFutureRowPresentation.fastCutRow12823(
                        future,
                        team: team,
                        resolvedOutcomeName: resolvedTotalsOutcomeNames[future.outcomeId]
                    ).map { (future.outcomeId, $0) }
                },
                uniquingKeysWith: { first, _ in first }
            )
            let futures = seasonFutures.filter { rowsByOutcomeId[$0.outcomeId] != nil }
            let isUnavailable = data.futuresUnavailable == true
            let isPartial = data.futuresPartial == true
            if !futures.isEmpty || isUnavailable || isPartial {
                Section("Season Futures") {
                    ForEach(futures) { future in
                        // #9091 + #12823 (1.0.7 fast cut): circular player headshots
                        // with crest fallback, subject-first titles, quantified lines
                        // ("10+ wins"), redundant sport/season prefixes stripped, and
                        // zero venue names on rows.
                        if let row = rowsByOutcomeId[future.outcomeId] {
                            NavigationLink(value: Route.futuresDetail(id: future.marketId)) {
                                teamSeasonFutureRow12823(row)
                            }
                        }
                        .macBrowseRowMenu(.futuresDetail(id: future.marketId), pinManager: pinManager)
                    }

                    if futures.isEmpty && (isUnavailable || isPartial) {
                        VStack(alignment: .leading, spacing: 10) {
                            HStack(spacing: 8) {
                                Image(systemName: "exclamationmark.triangle")
                                    .foregroundStyle(.secondary)
                                    .accessibilityHidden(true)
                                Text(isPartial
                                     ? TeamFuturesAvailabilityCopy13604.partialMessage(omittedCount: data.futuresOmittedCount)
                                     : TeamFuturesAvailabilityCopy13604.unavailableTitle)
                                    .font(.subheadline.weight(.semibold))
                                    .fixedSize(horizontal: false, vertical: true)
                            }
                            if !isPartial {
                                Text(TeamFuturesAvailabilityCopy13604.unavailableDetail)
                                    .font(.caption)
                                    .foregroundStyle(.secondary)
                                    .fixedSize(horizontal: false, vertical: true)
                            }
                            if retryController.retryFailed {
                                Text("Still couldn't refresh futures. Try again shortly.")
                                    .font(.caption)
                                    .foregroundStyle(.secondary)
                                    .fixedSize(horizontal: false, vertical: true)
                            }
                            Button {
                                Task { await retryFuturesLoad() }
                            } label: {
                                if retryController.isRetrying {
                                    ProgressView()
                                        .frame(minHeight: 36)
                                } else {
                                    Text("Try again")
                                        .fontWeight(.semibold)
                                        .frame(minHeight: 36)
                                }
                            }
                            .buttonStyle(.borderedProminent)
                            .disabled(retryController.isRetrying)
                            .accessibilityIdentifier("teamDetail.retryFutures")
                        }
                        .padding(.vertical, 6)
                    } else if isPartial || isUnavailable {
                        VStack(alignment: .leading, spacing: 8) {
                            Text(TeamFuturesAvailabilityCopy13604.partialMessage(omittedCount: data.futuresOmittedCount))
                                .font(.caption)
                                .foregroundStyle(.secondary)
                                .fixedSize(horizontal: false, vertical: true)
                            if retryController.retryFailed {
                                Text("Still couldn't refresh all futures.")
                                    .font(.caption2)
                                    .foregroundStyle(.secondary)
                                    .fixedSize(horizontal: false, vertical: true)
                            }
                            Button {
                                Task { await retryFuturesLoad() }
                            } label: {
                                if retryController.isRetrying {
                                    ProgressView()
                                        .frame(minHeight: 32)
                                } else {
                                    Text("Try again")
                                        .font(.caption.weight(.semibold))
                                        .frame(minHeight: 32)
                                }
                            }
                            .buttonStyle(.bordered)
                            .disabled(retryController.isRetrying)
                            .accessibilityIdentifier("teamDetail.retryFutures")
                        }
                        .padding(.vertical, 4)
                    }
                }
            }
        }
        #if os(iOS)
        .scrollContentBackground(.hidden)
        #endif
        .frame(maxWidth: Self.readableDetailMaxWidth)
        .frame(maxWidth: .infinity, maxHeight: .infinity)
        .background(Color.groupedBackground)
        .navigationTitle(team.name)
        #if os(iOS)
        .navigationBarTitleDisplayMode(.inline)
        #endif
    }

    /// #9368 — the Division Race: every club in the division, one blended number
    /// per stage, the team's own row in bold. A column appears only when some
    /// club has a number or a result in it.
    private func divisionRaceSection(_ race: TeamDivisionRace.Race) -> some View {
        let columns: [(label: String, cell: (TeamDivisionRace.Row) -> TeamDivisionRace.Cell)] =
            [("Division", { $0.division }), ("Playoffs", { $0.playoffs }),
             ("Champion", { $0.championship })]
            .enumerated()
            .filter { [race.hasDivision, race.hasPlayoffs, race.hasChampionship][$0.offset] }
            .map(\.element)
        let width: CGFloat = 64
        return Section {
            HStack {
                Text("Team")
                Spacer()
                ForEach(columns, id: \.label) { column in
                    Text(column.label).frame(width: width, alignment: .trailing)
                }
            }
            .font(.caption2).foregroundStyle(.secondary)
            ForEach(race.rows) { row in
                HStack {
                    Text(row.name)
                        .font(.subheadline)
                        .fontWeight(row.isTeam ? .bold : .regular)
                        .lineLimit(1)
                        .minimumScaleFactor(0.8)
                    Spacer()
                    ForEach(columns, id: \.label) { column in
                        let cell = column.cell(row)
                        Text(cell.text)
                            .font(.subheadline).monospacedDigit()
                            .fontWeight(row.isTeam ? .bold : .regular)
                            .foregroundStyle(cell.state == .eliminated ? Color.secondary : Color.primary)
                            .frame(width: width, alignment: .trailing)
                    }
                }
                .accessibilityElement(children: .combine)
            }
        } header: {
            Text("Division Race · \(race.divisionLabel)")
        }
    }

    private var divisionRaceFailedSection: some View {
        Section {
            Group {
                if dynamicTypeSize.isAccessibilitySize {
                    VStack(alignment: .leading, spacing: 8) {
                        Text("Couldn't load Division Race.")
                            .font(.subheadline)
                            .foregroundStyle(DS.textSecondaryReadable)
                            .fixedSize(horizontal: false, vertical: true)
                        Button {
                            Task { await retryDivisionRace() }
                        } label: {
                            if retryingRace {
                                ProgressView()
                                    .frame(minHeight: 44, alignment: .leading)
                            } else {
                                Text("Try again")
                                    .font(.subheadline.weight(.semibold))
                                    .foregroundStyle(DS.blueReadable)
                                    .frame(minHeight: 44, alignment: .leading)
                            }
                        }
                        .buttonStyle(.borderless)
                        .disabled(retryingRace)
                    }
                } else {
                    HStack(spacing: 12) {
                        Text("Couldn't load Division Race.")
                            .font(.subheadline)
                            .foregroundStyle(DS.textSecondaryReadable)
                            .fixedSize(horizontal: false, vertical: true)
                        Spacer(minLength: 8)
                        Button {
                            Task { await retryDivisionRace() }
                        } label: {
                            if retryingRace {
                                ProgressView()
                                    .frame(minHeight: 44)
                            } else {
                                Text("Try again")
                                    .font(.subheadline.weight(.semibold))
                                    .foregroundStyle(DS.blueReadable)
                                    .frame(minHeight: 44)
                            }
                        }
                        .buttonStyle(.borderless)
                        .disabled(retryingRace)
                    }
                }
            }
            .frame(maxWidth: .infinity, alignment: .leading)
            .accessibilityIdentifier("teamDetail.retryDivisionRace")
            .noteReviewPromptTrouble12304()
        } header: {
            Text("Division Race")
        }
    }

    /// One row of the Upcoming or Recent rail.
    ///
    /// #6444 — every one of these drew a percentage from
    /// `event.currentOdds?.homeProbability`, and **`/api/teams/{slug}` has never
    /// served `current_odds`**: its brief carries `win_probability` and
    /// `pregame_win_probability` (see ``SearchEvent/winProbability``). So the
    /// `else if` could not bind on any row of any team page, and the whole rail
    /// drew no number — the state Alex reported, including on a game an hour
    /// from first pitch.
    ///
    /// The `DrawPricedWinner` call that lived here is gone rather than repointed,
    /// and that is deliberate. #5363's hazard was a CLIENT-SIDE `1 − P(home)` on
    /// a raw three-way book price; this route serves neither the raw price nor a
    /// home-oriented number — the server already oriented it off the two-way
    /// normalised blend (`teams.py:559`). Putting the served number through the
    /// draw guard would be asking a question about an input that is not here, and
    /// its answer would silently blank the soccer rows it was built to protect.
    private func teamGameCard183A(_ event: SearchEvent, team: TeamPageTeam) -> some View {
        let adapted = SearchEventCardAdapter183A.fromTeamScheduleBrief(event, team: team)
        return EventCardView(
            event: adapted.feedEvent,
            reason: nil,
            compactScheduleStyle: true,
            awayReadingIsServerVerified: adapted.awayReadingIsServerVerified
        )
    }

    private func gameRow(_ event: SearchEvent, teamName: String) -> some View {
        let isHome = TeamGameRow.isHome(event, teamName: teamName)
        let opponent = TeamGameRow.opponent(event, teamName: teamName)
        let prefix = isHome ? "vs" : "@"
        let score = TeamGameRow.score(event, teamName: teamName)
        let result = TeamGameRow.result(event, teamName: teamName)
        let price = TeamGameRow.livePrice(event)
        let expectation = TeamGameRow.expectation(event, teamName: teamName)

        return HStack {
            VStack(alignment: .leading, spacing: 2) {
                Text("\(prefix) \(opponent)").font(.subheadline).fontWeight(.medium)
                HStack(spacing: 4) {
                    // #4021 — see StatusBadge: the suspended arm is clock-gated.
                    StatusBadge(
                        status: event.status, commenceTime: event.commenceTime,
                        // #9208 — the brief's `stoppage`: "Canceled", not
                        // "No result reported", on a called-off game.
                        period: event.authorityPeriod,
                        startIsTbd: event.startIsTbd == true)
                    if let commence = event.commenceTime {
                        // #8841 — an unannounced start prints "Sep 29 · TBD".
                        RelativeTimeText(
                            dateString: commence, startIsTbd: event.startIsTbd == true)
                    }
                }
                // The grade-our-call line, the web card's own words.
                if let expectation {
                    expectationLine(expectation)
                }
            }
            Spacer()
            VStack(alignment: .trailing, spacing: 2) {
                if let score {
                    // A score is drawn whenever both sides arrived; the WIN/LOSS
                    // styling is drawn only where a final may be claimed, so a
                    // suspended or live row shows the numbers without the verdict.
                    Text("\(score.team)–\(score.opp)")
                        .font(.subheadline).bold().monospacedDigit()
                        .foregroundStyle(result.map { $0.won ? Color.primary : Color.secondary } ?? Color.primary)
                }
                if let price {
                    Text(formatPct(price))
                        .font(.subheadline).bold().monospacedDigit().foregroundStyle(.blue)
                }
            }
        }
    }

    /// "we had them at 63%" / "Upset — beat 78% odds" — `TeamGameCards.tsx`'s two
    /// sentences, character for character, asserted against that file by
    /// `TeamGameRowWebParity6444Tests` rather than kept in step by hand.
    @ViewBuilder
    private func expectationLine(_ expectation: TeamGameRow.Expectation) -> some View {
        switch expectation {
        case .had(let pre):
            Text("we had them at \(formatPct(pre))")
                .font(.caption).foregroundStyle(.secondary)
        case .upset(let pre):
            Text("Upset — beat \(formatPct(1 - pre)) odds")
                .font(.caption).fontWeight(.medium).foregroundStyle(.blue)
        }
    }

    private func teamSeasonFutureRow12823(_ row: TeamFutureRowPresentation.FastCutRow12823) -> some View {
        HStack(alignment: .center, spacing: 12) {
            teamFutureAvatarView12823(row.avatar)

            VStack(alignment: .leading, spacing: 2) {
                HStack(alignment: .firstTextBaseline, spacing: 6) {
                    Text(row.title)
                        .font(.subheadline.weight(.semibold))
                        .foregroundStyle(.primary)
                        .lineLimit(1)
                        .minimumScaleFactor(0.82)
                    if case .playerHeadshot(_, let pos?, _, _, _) = row.avatar, !pos.isEmpty {
                        Text(pos)
                            .font(.caption2.weight(.semibold))
                            .foregroundStyle(.secondary)
                            .fixedSize()
                    }
                }
                Text(row.caption)
                    .font(.caption)
                    .foregroundStyle(.secondary)
                    .lineLimit(nil)
                    .fixedSize(horizontal: false, vertical: true)
            }
            .frame(maxWidth: .infinity, alignment: .leading)
            .layoutPriority(1)

            VStack(alignment: .trailing, spacing: 2) {
                if row.settledWon {
                    HStack(spacing: 4) {
                        Text(TeamFutureRowPresentation.wonBadge)
                            .font(.caption2.weight(.semibold))
                            .foregroundStyle(.green)
                            .padding(.horizontal, 6)
                            .padding(.vertical, 2)
                            .background(Color.green.opacity(0.12), in: Capsule())
                            .fixedSize()
                        if let mark = SourceMarkButton(row.sourceMark, number: nil, subject: row.title, subtitle: row.caption, numberSize: 14, compactRow: true) {
                            mark.buttonStyle(.borderless)
                        }
                    }
                    if let percent = row.percent {
                        Text(percent)
                            .font(.caption.weight(.bold).monospacedDigit())
                            .foregroundStyle(.green)
                    }
                } else if row.out {
                    HStack(spacing: 4) {
                        Text(TeamFutureRowPresentation.outBadge)
                            .font(.caption2.weight(.semibold))
                            .foregroundStyle(.secondary)
                            .padding(.horizontal, 6)
                            .padding(.vertical, 2)
                            .background(Color.secondary.opacity(0.12), in: Capsule())
                            .fixedSize()
                        if let mark = SourceMarkButton(row.sourceMark, number: nil, subject: row.title, subtitle: row.caption, numberSize: 14, compactRow: true) {
                            mark.buttonStyle(.borderless)
                        }
                    }
                } else if let percent = row.percent {
                    HStack(spacing: 4) {
                        Text(percent)
                            .font(.system(size: 16, weight: .bold, design: .rounded).monospacedDigit())
                            .foregroundStyle(.primary)
                            .fixedSize()
                        if let mark = SourceMarkButton(row.sourceMark, number: row.probability, subject: row.title, subtitle: row.caption, numberSize: 16, compactRow: true) {
                            mark.buttonStyle(.borderless)
                        }
                    }
                }

                if let rankLine = row.rankLine {
                    Text(rankLine)
                        .font(.caption2.monospacedDigit())
                        .foregroundStyle(.secondary)
                        .fixedSize()
                }
            }
            .fixedSize(horizontal: true, vertical: false)
        }
        .padding(.vertical, 2)
    }

    @ViewBuilder
    private func teamFutureAvatarView12823(_ avatar: TeamFutureRowPresentation.Avatar) -> some View {
        switch avatar {
        case .playerHeadshot(let url, _, let fallbackCrestURL, let fallbackAbbr, let fallbackHex):
            if let preloaded = preloadedAvatarImages[url] {
                ZStack {
                    Circle().fill(Color(red: 241.0 / 255.0, green: 245.0 / 255.0, blue: 249.0 / 255.0))
                    preloaded
                        .resizable()
                        .scaledToFill()
                        .offset(y: 2)
                }
                .frame(width: 40, height: 40)
                .clipShape(Circle())
                .overlay(Circle().strokeBorder(Color.primary.opacity(0.08), lineWidth: 0.75))
                .accessibilityHidden(true)
            } else {
                AsyncImage(url: url) { phase in
                    switch phase {
                    case .success(let image):
                        ZStack {
                            Circle().fill(Color(red: 241.0 / 255.0, green: 245.0 / 255.0, blue: 249.0 / 255.0))
                            image
                                .resizable()
                                .scaledToFill()
                                .offset(y: 2)
                        }
                        .frame(width: 40, height: 40)
                        .clipShape(Circle())
                        .overlay(Circle().strokeBorder(Color.primary.opacity(0.08), lineWidth: 0.75))
                    default:
                        teamFutureCrestBadge12823(url: fallbackCrestURL, abbreviation: fallbackAbbr, primaryHex: fallbackHex)
                    }
                }
                .frame(width: 40, height: 40)
                .accessibilityHidden(true)
            }

        case .teamCrest(let url, let abbreviation, let primaryHex):
            teamFutureCrestBadge12823(url: url, abbreviation: abbreviation, primaryHex: primaryHex)
        }
    }

    @ViewBuilder
    private func teamFutureCrestBadge12823(url: URL?, abbreviation: String, primaryHex: String?) -> some View {
        let tileHex = TeamDetailTeamColour.logoTileHex(primaryHex, colorScheme: colorScheme)
        if let url, let preloaded = preloadedAvatarImages[url] {
            ZStack {
                Circle().fill(Color(red: 248.0 / 255.0, green: 250.0 / 255.0, blue: 252.0 / 255.0))
                preloaded
                    .resizable()
                    .scaledToFit()
                    .padding(6)
            }
            .frame(width: 40, height: 40)
            .clipShape(Circle())
            .overlay(Circle().strokeBorder(Color.primary.opacity(0.08), lineWidth: 0.75))
            .accessibilityHidden(true)
        } else if let url {
            AsyncImage(url: url) { phase in
                switch phase {
                case .success(let image):
                    ZStack {
                        Circle().fill(Color(red: 248.0 / 255.0, green: 250.0 / 255.0, blue: 252.0 / 255.0))
                        image
                            .resizable()
                            .scaledToFit()
                            .padding(6)
                    }
                    .frame(width: 40, height: 40)
                    .clipShape(Circle())
                    .overlay(Circle().strokeBorder(Color.primary.opacity(0.08), lineWidth: 0.75))
                default:
                    Circle()
                        .fill(Color(hex: tileHex))
                        .frame(width: 40, height: 40)
                        .overlay(
                            Text(abbreviation)
                                .font(.caption.weight(.bold))
                                .foregroundStyle(.white)
                                .lineLimit(1)
                                .minimumScaleFactor(0.6)
                        )
                }
            }
            .frame(width: 40, height: 40)
            .accessibilityHidden(true)
        } else {
            Circle()
                .fill(Color(hex: tileHex))
                .frame(width: 40, height: 40)
                .overlay(
                    Text(abbreviation)
                        .font(.caption.weight(.bold))
                        .foregroundStyle(.white)
                        .lineLimit(1)
                        .minimumScaleFactor(0.6)
                )
                .accessibilityHidden(true)
        }
    }

    private func formatPct(_ p: Double) -> String {
        formatProbability(p)
    }
}
