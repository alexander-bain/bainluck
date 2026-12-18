import SwiftUI
#if canImport(UIKit)
import UIKit
#endif

// MARK: - View

struct SportCategoryView: View {
    let categoryKey: String
    let categoryName: String
    @StateObject private var viewModel: SportCategoryViewModel
    @EnvironmentObject private var pinManager: PinManager
    @Environment(\.horizontalSizeClass) private var sizeClass
    @Environment(\.dynamicTypeSize) private var dynamicTypeSize

    /// Width available to the iPad card grid, in points. 0 until the first
    /// geometry pass resolves, which `DiscoverMasonry` reads as one column
    /// (#3709).
    @State private var gridWidth: CGFloat = 0

    private let isPreloadedForTest: Bool
    private let runLoadOnAppearForTest: Bool

    init(
        categoryKey: String,
        categoryName: String,
        preloadedViewModel: SportCategoryViewModel? = nil,
        runLoadOnAppearForTest: Bool = false
    ) {
        self.categoryKey = categoryKey
        self.categoryName = categoryName
        self.isPreloadedForTest = (preloadedViewModel != nil)
        self.runLoadOnAppearForTest = runLoadOnAppearForTest
        _viewModel = StateObject(wrappedValue: preloadedViewModel ?? SportCategoryViewModel(categoryKey: categoryKey))
    }

    var body: some View {
        Group {
            if viewModel.loading {
                SkeletonFeedView()
            } else if let error = viewModel.error, viewModel.items.isEmpty {
                VStack(spacing: 16) {
                    Spacer()
                    Image(systemName: "wifi.exclamationmark")
                        .font(.system(size: 48))
                        .foregroundStyle(.secondary.opacity(0.5))
                    Text("Couldn't Load")
                        .font(.title3)
                        .fontWeight(.semibold)
                    Text(error)
                        .font(.subheadline)
                        .foregroundStyle(.secondary)
                        .multilineTextAlignment(.center)
                    Button("Try Again") {
                        Task { await viewModel.load() }
                    }
                    .buttonStyle(.borderedProminent)
                    Spacer()
                }
                .padding(.horizontal, 40)
                .noteReviewPromptTrouble12304()
            } else if viewModel.drawsNoRows {
                // #1471: `viewModel.items.isEmpty` used to gate this, which asks
                // whether the PAYLOAD was empty rather than whether the page can
                // show anything. A payload the sections could not place fell
                // past this terminal into an empty `List` — a large title over
                // white, with no spinner and no explanation. An honest "nothing
                // here" beats a blank screen; the sections below are what stop
                // us needing it.
                VStack(spacing: 16) {
                    Spacer()
                    Image(systemName: sportIcon(for: categoryKey))
                        .font(.system(size: 48))
                        .foregroundStyle(.secondary.opacity(0.5))
                    Text("No \(categoryName) Right Now")
                        .font(.title3)
                        .fontWeight(.semibold)
                    Text("Check back later for \(categoryName.lowercased()) events and futures.")
                        .font(.subheadline)
                        .foregroundStyle(.secondary)
                        .multilineTextAlignment(.center)
                    Spacer()
                }
                .padding(.horizontal, 40)
            } else {
                categoryList
            }
        }
        .navigationTitle(categoryName)
        #if os(iOS)
        .navigationBarTitleDisplayMode(.large)
        #endif
        .toolbar {
            if FollowSupportPolicy14244.supportsCategoryPageFollow(categoryKey: categoryKey) {
                FollowToolbarItem295A(
                    subject: .league(slug: categoryKey, sportKey: categoryKey, name: categoryName),
                    pageContextId: "sport-category:\(categoryKey)"
                )
            }
        }
        .onAppear {
            AnalyticsService.trackScreen(name: "sport_category", type: "category")
        }
        .task {
            if !isPreloadedForTest || runLoadOnAppearForTest {
                await viewModel.load()
            }
        }
        .refreshable {
            await viewModel.load()
            #if os(iOS)
            UIImpactFeedbackGenerator(style: .light).impactOccurred()
            #endif
        }
    }

    private func sportIcon(for key: String) -> String {
        switch key {
        case "basketball": return "basketball.fill"
        case "football": return "football.fill"
        case "baseball": return "baseball.fill"
        case "hockey": return "hockey.puck.fill"
        case "soccer": return "soccerball"
        case "golf": return "figure.golf"
        case "tennis": return "tennis.racket"
        case "mma": return "figure.boxing"
        case "politics": return "building.columns.fill"
        case "entertainment": return "film.fill"
        case "tech": return "cpu.fill"
        case "economics": return "chart.bar.fill"
        case "weather": return "cloud.sun.fill"
        case "crypto": return "bitcoinsign.circle.fill"
        default: return "sportscourt"
        }
    }

    private var categoryList: some View {
        List {
            if FollowSupportPolicy14244.supportsCategoryPageFollow(categoryKey: categoryKey) {
                Section {
                    GameAlertsInlinePageSlot295A(contextId: "sport-category:\(categoryKey)")
                        .listRowInsets(EdgeInsets())
                        .listRowBackground(Color.clear)
                }
            }

            if !viewModel.liveNow.isEmpty || !viewModel.leagueLiveGames.isEmpty {
                // live/048 — the header reads the bucket. See `EventState`.
                combinedGameSection(
                    title: EventState.liveSectionTitle(hasSuspended: viewModel.leagueLiveHasSuspended),
                    systemImage: "circle.fill",
                    imageColor: .red,
                    feedItems: viewModel.liveNow,
                    extraEvents: viewModel.leagueLiveGames
                )
            }
            // #13001: live -> upcoming -> recent -> events/futures.
            if !viewModel.upcoming.isEmpty || !viewModel.leagueUpcomingGames.isEmpty {
                combinedGameSection(
                    title: "Upcoming",
                    systemImage: "calendar",
                    imageColor: .blue,
                    feedItems: viewModel.upcoming,
                    extraEvents: viewModel.leagueUpcomingGames
                )
            }
            if !viewModel.justHappened.isEmpty || !viewModel.leagueRecentGames.isEmpty {
                combinedGameSection(
                    title: "Just Happened",
                    systemImage: "clock.arrow.circlepath",
                    imageColor: .secondary,
                    feedItems: viewModel.justHappened,
                    extraEvents: viewModel.leagueRecentGames
                )
            }
            // #1471: event concepts and tournaments — a UFC fight night, a Grand
            // Prix, a golf tournament. Placed ABOVE Markets because they are the
            // thing happening; the futures are context for it.
            if !viewModel.otherEvents.isEmpty {
                feedSection(title: "Events", systemImage: "calendar.badge.clock", imageColor: .indigo, items: viewModel.otherEvents)
            }
            if !viewModel.topMarkets.isEmpty {
                feedSection(title: "Markets", systemImage: "chart.bar.fill", imageColor: .purple, items: viewModel.topMarkets)
            }

            // League market sections. #888: this list used to be a second copy of
            // the five section keys, two of which the API has never emitted, so the
            // same silent drop that emptied the league page emptied this one. The
            // vocabulary is `LeagueMarketSections` and lives in exactly one place.
            if let leagueData = viewModel.leagueMarkets {
                ForEach(LeagueMarketSections.order, id: \.self) { key in
                    if let markets = leagueData.sections[key], !markets.isEmpty {
                        Section {
                            ForEach(markets.prefix(6)) { market in
                                NavigationLink(value: Route.futuresDetail(id: market.id)) {
                                    leagueMarketRow(market)
                                }
                                .macBrowseRowMenu(.futuresDetail(id: market.id), pinManager: pinManager)
                            }
                            if markets.count > 6 {
                                Text("+\(markets.count - 6) more")
                                    .font(.caption)
                                    .foregroundStyle(.secondary)
                            }
                        } header: {
                            Label(
                                LeagueMarketSections.label(for: key),
                                systemImage: LeagueMarketSections.icon(for: key)
                            )
                        }
                    }
                }
            } else if viewModel.leagueMarketsFailed {
                Section {
                    Group {
                        if dynamicTypeSize.isAccessibilitySize {
                            VStack(alignment: .leading, spacing: 8) {
                                Text("Couldn't load league markets.")
                                    .font(.subheadline)
                                    .foregroundStyle(DS.textSecondaryReadable)
                                    .fixedSize(horizontal: false, vertical: true)
                                Button {
                                    Task { await viewModel.retryLeagueMarkets() }
                                } label: {
                                    if viewModel.retryingLeagueMarkets {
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
                                .disabled(viewModel.retryingLeagueMarkets)
                            }
                        } else {
                            HStack(spacing: 12) {
                                Text("Couldn't load league markets.")
                                    .font(.subheadline)
                                    .foregroundStyle(DS.textSecondaryReadable)
                                    .fixedSize(horizontal: false, vertical: true)
                                Spacer(minLength: 8)
                                Button {
                                    Task { await viewModel.retryLeagueMarkets() }
                                } label: {
                                    if viewModel.retryingLeagueMarkets {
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
                                .disabled(viewModel.retryingLeagueMarkets)
                            }
                        }
                    }
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .accessibilityIdentifier("sportCategory.leagueMarkets.failedRow")
                    .noteReviewPromptTrouble12304()
                } header: {
                    Label("Futures & Markets", systemImage: "chart.bar.doc.horizontal")
                }
            }

            if viewModel.hasMore {
                Section {
                    if viewModel.loadingMore {
                        HStack {
                            Spacer()
                            ProgressView()
                            Spacer()
                        }
                        .listRowBackground(Color.clear)
                    } else if viewModel.loadMoreFailed {
                        Group {
                            if dynamicTypeSize.isAccessibilitySize {
                                VStack(alignment: .leading, spacing: 8) {
                                    Text("Couldn't load more right now.")
                                        .font(.subheadline)
                                        .foregroundStyle(DS.textSecondaryReadable)
                                        .fixedSize(horizontal: false, vertical: true)
                                    Button("Try again") {
                                        Task { await viewModel.loadMore() }
                                    }
                                    .font(.subheadline.weight(.semibold))
                                    .foregroundStyle(DS.blueReadable)
                                    .buttonStyle(.borderless)
                                    .frame(minHeight: 44, alignment: .leading)
                                }
                            } else {
                                HStack(spacing: 12) {
                                    Text("Couldn't load more right now.")
                                        .font(.subheadline)
                                        .foregroundStyle(DS.textSecondaryReadable)
                                        .fixedSize(horizontal: false, vertical: true)
                                    Spacer(minLength: 8)
                                    Button("Try again") {
                                        Task { await viewModel.loadMore() }
                                    }
                                    .font(.subheadline.weight(.semibold))
                                    .foregroundStyle(DS.blueReadable)
                                    .buttonStyle(.borderless)
                                    .frame(minHeight: 44)
                                }
                            }
                        }
                        .frame(maxWidth: .infinity, alignment: .leading)
                        .accessibilityIdentifier("sportCategory.loadMore.failedRow")
                        .noteReviewPromptTrouble12304()
                    } else {
                        Color.clear
                            .frame(height: 1)
                            .onAppear {
                                Task { await viewModel.loadMore() }
                            }
                            .listRowBackground(Color.clear)
                    }
                }
            }
        }
        #if os(iOS)
        .listStyle(.insetGrouped)
        #endif
    }

    private func combinedGameSection(
        title: String,
        systemImage: String,
        imageColor: Color,
        feedItems: [FeedItem],
        extraEvents: [FeedEventData]
    ) -> some View {
        let totalCount = feedItems.count + extraEvents.count
        return Section {
            ForEach(feedItems) { item in
                feedRow(item)
                    .swipeActions(edge: .trailing, allowsFullSwipe: true) {
                        pinSwipeButton(item)
                    }
            }
            ForEach(extraEvents) { event in
                NavigationLink(value: Route.eventDetail(id: event.id)) {
                    EventCardView(
                        event: event,
                        reason: nil,
                        personalizationReasons: nil,
                        headline: nil
                    )
                }
                .buttonStyle(.plain)
            }
        } header: {
            SectionBandHeaderView(
                title: title,
                systemImage: systemImage,
                imageColor: imageColor,
                count: totalCount
            )
        }
    }

    private func feedSection(title: String, systemImage: String, imageColor: Color, items: [FeedItem]) -> some View {
        Section {
            if sizeClass == .regular {
                // #3709 — see `DiscoverMasonry`. `LazyVGrid` lays out in ROWS
                // and pads every cell to the tallest in its row; `items` mixes
                // the tall `EventCardView` with the short futures strip, so the
                // shorter card in a row carried the surplus as dead space
                // BELOW it. This is the surface that was photographed:
                // `bainluck://category/tennis` on iPad Pro 11-inch, right-column
                // gap 50 px BEFORE and 30 px AFTER, against a left column that
                // did not move (28 px both times).
                let columnCount = DiscoverMasonry.listColumnCount(availableWidth: gridWidth)
                let masonryColumns = DiscoverMasonry.columns(
                    cardCount: items.count,
                    columnCount: columnCount
                )
                HStack(alignment: .top, spacing: DiscoverMasonry.listCardSpacing) {
                    ForEach(Array(masonryColumns.enumerated()), id: \.offset) { _, indices in
                        VStack(spacing: DiscoverMasonry.listCardSpacing) {
                            ForEach(indices, id: \.self) { idx in
                                feedRow(items[idx])
                                    .padding(12)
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
                .listRowInsets(EdgeInsets(top: 8, leading: 16, bottom: 8, trailing: 16))
            } else {
                ForEach(items) { item in
                    feedRow(item)
                        .swipeActions(edge: .trailing, allowsFullSwipe: true) {
                            pinSwipeButton(item)
                        }
                }
            }
        } header: {
            SectionBandHeaderView(
                title: title,
                systemImage: systemImage,
                imageColor: imageColor,
                count: items.count
            )
        }
    }

    private func leagueMarketRow(_ market: LeagueMarketItem) -> some View {
        VStack(alignment: .leading, spacing: 4) {
            Text(market.name)
                .font(.subheadline)
                .fontWeight(.medium)
                .lineLimit(2)

            if let outcomes = market.topOutcomes, !outcomes.isEmpty {
                let shown = NumericalMarketScaleOrder228.orderedSlice(
                    outcomes,
                    limit: 3,
                    label: \.name,
                    probability: { $0.prob / 100.0 },
                    totalOutcomeCount: market.outcomeCount ?? outcomes.count
                )?.map(\.element) ?? Array(outcomes.prefix(3))
                ForEach(Array(shown.enumerated()), id: \.offset) { _, o in
                    HStack(spacing: 4) {
                        Text(o.name)
                            .font(.caption)
                            .foregroundStyle(.secondary)
                            .lineLimit(1)
                        Spacer()
                        Text(formatProbability(o.prob / 100.0))
                            .font(.caption)
                            .fontWeight(.bold)
                            .monospacedDigit()
                    }
                }
            }

            HStack(spacing: 4) {
                if let sourceLabel = SourceLabels.cardFaceLabel(for: market.source) {
                    Text(sourceLabel)
                        .font(.caption2)
                        .padding(.horizontal, 5)
                        .padding(.vertical, 1)
                        .background(Color.secondary.opacity(0.1))
                        .clipShape(Capsule())
                }
                if let count = market.outcomeCount, count > 3 {
                    Text("+\(count - 3) more")
                        .font(.caption2)
                        .foregroundStyle(.tertiary)
                }
                Spacer()
            }
        }
        .padding(.vertical, 2)
    }

    @ViewBuilder
    private func feedRow(_ item: FeedItem) -> some View {
        if item.type == "event", let event = item.event {
            NavigationLink(value: Route.eventDetail(id: event.id)) {
                EventCardView(
                    event: event,
                    reason: item.reason,
                    personalizationReasons: item.personalizationReasons,
                    headline: item.headline
                )
            }
            .buttonStyle(.plain)
            .macBrowseRowMenu(.eventDetail(id: event.id), pinManager: pinManager)
        } else if item.type == "futures", let futures = item.futures {
            NavigationLink(value: Route.futuresDetail(id: futures.id)) {
                FuturesCardView(futures: futures)
            }
            .buttonStyle(.plain)
            .macBrowseRowMenu(.futuresDetail(id: futures.id), pinManager: pinManager)
        } else if let tournament = item.tournament {
            // #1471. A tournament has a real destination when it carries a slug;
            // without one there is nowhere to go, so the row is plain rather
            // than a link that does nothing. A tap that looks live and isn't is
            // the defect one layer in.
            if let slug = tournament.slug, !slug.isEmpty {
                // #1471, AND THE ROUTE MATTERS. This was `Route.tournamentHub`,
                // which calls `/api/tournaments/{slug}` — the registered TENNIS
                // hub. A feed `tournament` card is golf (pinned server-side by
                // `test_feed_tournament_destination_1471.py`), so that call
                // could only ever 404: measured 2026-09-16,
                // `/api/tournaments/biltmore-championship-asheville` →
                // `404 {"detail":"No registered tournament …"}`. That is the
                // "Couldn't load Biltmore Championship Asheville" on Alex's
                // phone, and why its Retry never helped — the retry re-made the
                // same call. `/api/golf/tournaments/{slug}` served 132 golfers
                // for the same slug in the same minute.
                NavigationLink(value: Route.golfTournament(slug: slug, name: tournament.name)) {
                    conceptLikeRow(
                        title: tournament.name,
                        subtitle: [tournament.tourLabel, tournament.venue]
                            .compactMap { $0 }.filter { !$0.isEmpty }
                            .joined(separator: " · "),
                        leaderName: tournament.golfers?.first?.name,
                        leaderProbability: tournament.golfers?.first?.probability,
                        badge: item.headline
                    )
                }
                .buttonStyle(.plain)
            } else {
                conceptLikeRow(
                    title: tournament.name,
                    subtitle: [tournament.tourLabel, tournament.venue]
                        .compactMap { $0 }.filter { !$0.isEmpty }
                        .joined(separator: " · "),
                    leaderName: tournament.golfers?.first?.name,
                    leaderProbability: tournament.golfers?.first?.probability,
                    badge: item.headline
                )
            }
        } else if let concept = item.concept {
            // #1471. An event concept has no detail screen of its own, and the
            // only route it could take — the sport category — is the page the
            // reader is already standing on. So this is a summary row and not a
            // link: it shows the bout and the favourite, which is what the
            // Discover card showed, instead of a tap that goes nowhere.
            conceptLikeRow(
                title: concept.name,
                subtitle: concept.fightCount.map { "\($0) \($0 == 1 ? "bout" : "bouts")" } ?? "",
                leaderName: concept.winner ?? concept.leader?.name,
                leaderProbability: concept.winner == nil ? concept.leader?.probability : nil,
                badge: item.headline
            )
        }
    }

    /// One compact row for the things that are not a game and not a market
    /// (#1471): a fight night, a Grand Prix, a tournament. Deliberately the same
    /// shape for both so the "Events" section reads as one list.
    private func conceptLikeRow(
        title: String,
        subtitle: String,
        leaderName: String?,
        leaderProbability: Double?,
        badge: String?
    ) -> some View {
        VStack(alignment: .leading, spacing: 6) {
            HStack(alignment: .firstTextBaseline, spacing: 8) {
                Text(title)
                    .font(.subheadline.weight(.semibold))
                    .foregroundStyle(.primary)
                Spacer(minLength: 8)
                if let badge, !badge.isEmpty {
                    Text(badge)
                        .font(.caption2.weight(.semibold))
                        .foregroundStyle(.secondary)
                        .padding(.horizontal, 6)
                        .padding(.vertical, 2)
                        .background(Color.secondary.opacity(0.12))
                        .clipShape(Capsule())
                }
            }
            if !subtitle.isEmpty {
                Text(subtitle)
                    .font(.caption)
                    .foregroundStyle(.secondary)
            }
            if let leaderName, !leaderName.isEmpty {
                HStack(spacing: 6) {
                    Text(leaderName)
                        .font(.caption.weight(.medium))
                    if let prob = leaderProbability, let p = renderedPercent(prob) {
                        Text(formatProbability(prob, renderedPercent: p))
                            .font(.caption.weight(.semibold).monospacedDigit())
                            .foregroundStyle(.secondary)
                    }
                }
            }
        }
        .padding(.vertical, 4)
        .frame(maxWidth: .infinity, alignment: .leading)
    }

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

    private func pinInfo(for item: FeedItem) -> (type: String, id: Int)? {
        if item.type == "event", let event = item.event {
            return ("event", event.id)
        } else if item.type == "futures", let futures = item.futures {
            return ("future", futures.id)
        }
        return nil
    }
}
