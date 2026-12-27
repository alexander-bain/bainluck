import SwiftUI

/// One golf tournament: who is in the field and what the market thinks of them
/// (#1471).
///
/// ## Why this screen exists
///
/// Alex, 2026-09-16, on his phone: tapping the golf card on Discover took him to
/// the generic Golf page, which showed him **the same card again**, and tapping
/// that produced **"Couldn't load Biltmore Championship Asheville"** — and the
/// retry button could not fix it, because it re-made the same call.
///
/// Every step of that was real. `Route.golfTournament` discarded its slug
/// (`case .golfTournament(_, let name): SportCategoryView(categoryKey: "golf" …)`)
/// so every tournament row on the Golf page led back to a golf-shaped list —
/// the "duplicate card". And `SportCategoryView` sent feed tournament rows to
/// `Route.tournamentHub`, which calls `/api/tournaments/{slug}`: the registered
/// **tennis** hub, a guaranteed 404 for a golf slug.
///
/// There was nowhere for a golf tournament to go. This is the somewhere. The
/// data was there the whole time — `/api/golf/tournaments/biltmore-championship-asheville`
/// answered 200 with 132 golfers while the phone was printing an error.
struct GolfTournamentView: View {
    @Environment(\.accessibilityReduceMotion) private var accessibilityReduceMotion
    let slug: String
    let displayName: String

    @StateObject private var vm: GolfTournamentViewModel
    @State private var showingWholeField = false

    init(slug: String, displayName: String) {
        self.slug = slug
        self.displayName = displayName
        _vm = StateObject(wrappedValue: GolfTournamentViewModel(slug: slug))
    }

    #if DEBUG
    init(
        slug: String,
        displayName: String,
        loadedPresentationForTest: GolfTournamentPresentation,
        atlasDataForTest: EventAtlasGolfTournament11666.TournamentAtlasData = .init()
    ) {
        self.slug = slug
        self.displayName = displayName
        _vm = StateObject(
            wrappedValue: GolfTournamentViewModel(
                slug: slug,
                loadedPresentation: loadedPresentationForTest,
                atlasData: atlasDataForTest
            )
        )
    }

    init(
        slug: String,
        displayName: String,
        tournamentFetchForTest: @escaping GolfTournamentViewModel.TournamentFetch,
        atlasDataFetchForTest: GolfTournamentViewModel.AtlasDataFetch? = nil,
        leaderboardFetchForTest: GolfTournamentViewModel.LeaderboardFetch? = nil,
        atlasLoadBudget: Duration = .milliseconds(1500)
    ) {
        self.slug = slug
        self.displayName = displayName
        _vm = StateObject(
            wrappedValue: GolfTournamentViewModel(
                slug: slug,
                tournamentFetchForTest: tournamentFetchForTest,
                atlasDataFetchForTest: atlasDataFetchForTest,
                leaderboardFetchForTest: leaderboardFetchForTest,
                atlasLoadBudget: atlasLoadBudget
            )
        )
    }
    #endif

    var body: some View {
        Group {
            switch vm.state {
            case .loading:
                ProgressView()
                    .frame(maxWidth: .infinity, maxHeight: .infinity)
            case .loaded(let presentation):
                loaded(presentation)
            case .error(let message):
                errorState(message)
            }
        }
        .navigationTitle(displayName)
        #if os(iOS)
        .navigationBarTitleDisplayMode(.inline)
        #endif
        .toolbar {
            FollowToolbarItem295A(
                subject: .set(slug: slug, setKind: .golfTournament, name: displayName),
                pageContextId: "golf-tournament:\(slug)"
            )
        }
        .task {
            await vm.load()
            AnalyticsService.trackScreen(name: "golf_tournament", type: "tournament")
        }
    }

    // MARK: - Loaded

    private func loaded(_ presentation: GolfTournamentPresentation) -> some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 16) {
                GameAlertsInlinePageSlot295A(contextId: "golf-tournament:\(slug)")
                    .padding(.top, 4)

                if presentation.field.isEmpty {
                    header(presentation)
                    // The tournament is real and the field is not published yet
                    // — a normal state for an event days out, and it is said in
                    // one short line rather than explained (notice 34).
                    Text("No odds yet")
                        .font(.subheadline)
                        .foregroundStyle(.secondary)
                        .frame(maxWidth: .infinity, alignment: .leading)
                        .padding(.top, 8)
                } else if ReleaseSurfaces.isEventPageAtlasEnabled() {
                    atlasSection(presentation)
                        .padding(.top, 8)
                } else {
                    header(presentation)
                    let liveState = presentation.resolvedLiveState(
                        winnerMarket: vm.atlasData.winnerMarket,
                        leaderboard: vm.atlasData.liveLeaderboard
                    )
                    if liveState == .delayed {
                        GolfRainDelayBannerView16771(
                            currentRound: presentation.currentRound ?? vm.atlasData.liveLeaderboard?.currentRound,
                            delayReason: presentation.delayReason ?? vm.atlasData.liveLeaderboard?.delayReason,
                            playStatus: presentation.playStatus ?? vm.atlasData.liveLeaderboard?.playStatus
                        )
                    }
                    if liveState != .settled && !presentation.movers1h.isEmpty {
                        GolfWhatJustMovedStrip16771(movers: presentation.movers1h)
                    }
                    if let unified = EventAtlasGolfTournament11666.buildUnifiedLiveLeaderboardCard(
                        from: presentation,
                        atlasData: vm.atlasData,
                        resolvedState: liveState
                    ) {
                        GolfLiveLeaderboardCardView16771(
                            card: unified,
                            liveState: liveState
                        )
                    } else {
                        fieldSection(presentation)
                    }
                }
            }
            .padding(.horizontal)
            .padding(.bottom, 40)
            .frame(maxWidth: Self.readableDetailMaxWidth)
            .frame(maxWidth: .infinity)
        }
        .refreshable { await vm.load() }
    }

    static let readableDetailMaxWidth: CGFloat = 720

    @inline(never)
    private func atlasSection(_ presentation: GolfTournamentPresentation) -> some View {
        EventAtlasGolfTournamentSection11666(
            presentation: presentation,
            atlasData: vm.atlasData,
            retryingLiveLeaderboard: vm.retryingLiveLeaderboard,
            onRetryLiveLeaderboard: { Task { await vm.retryLiveLeaderboard() } }
        )
    }

    /// The title bar already says the tournament's name, so this does not.
    ///
    /// MEASURED — the first shot of this screen printed "Biltmore Championship
    /// Asheville" in the navigation bar and again, in bold, directly beneath
    /// it. `TournamentHubView` is the house idiom here and draws no title of its
    /// own for exactly this reason. What a reader needs under the bar is the
    /// information the bar does not have: where it is being played and when.
    private func header(_ presentation: GolfTournamentPresentation) -> some View {
        VStack(alignment: .leading, spacing: 6) {
            if presentation.isMajor {
                Text("MAJOR")
                    .font(.system(size: 10, weight: .bold))
                    .foregroundStyle(.white)
                    .padding(.horizontal, 6)
                    .padding(.vertical, 3)
                    .background(Color.yellow.opacity(0.8))
                    .clipShape(RoundedRectangle(cornerRadius: 4))
            }

            if let venue = presentation.venue {
                HStack(spacing: 4) {
                    Image(systemName: "mappin.circle.fill")
                        .font(.system(size: 11))
                        .foregroundStyle(.mint.opacity(0.7))
                    // Promoted to primary now that the page draws no title of
                    // its own: without it the whole header was tertiary grey
                    // under an inline bar, and the screen opened with nothing
                    // for the eye to land on.
                    Text(venue)
                        .font(.headline)
                        .fixedSize(horizontal: false, vertical: true)
                }
            }

            // Location, tour and dates are one quiet line, in the order a person
            // reads them: where, which tour, when.
            let details = [presentation.location, presentation.tourLabel, presentation.dateRange]
                .compactMap { $0 }
                .filter { !$0.isEmpty }
            if !details.isEmpty {
                Text(details.joined(separator: " · "))
                    .font(.caption)
                    .foregroundStyle(.tertiary)
            }
        }
        .padding(.top, 8)
    }

    private func fieldSection(_ presentation: GolfTournamentPresentation) -> some View {
        let shown = showingWholeField
            ? presentation.field
            : Array(presentation.field.prefix(GolfTournamentPresentation.initiallyShown))

        return VStack(alignment: .leading, spacing: 8) {
            Text("Winner")
                .font(.headline)

            VStack(spacing: 6) {
                ForEach(shown) { row in
                    fieldRow(row)
                }
                ForEach(presentation.overflowOutcomes) { outcome in
                    let outcomePriceText = outcome.renderedPercent.map { formatProbability(outcome.probability, renderedPercent: $0) } ?? String(format: "%.1f%%", outcome.probability * 100)
                    HStack(spacing: 4) {
                        Text(outcome.name)
                        Spacer()
                        Text(outcomePriceText)
                            .monospacedDigit()
                        if let mark = SourceMarkButton(
                            outcome.sourceMark,
                            number: outcome.sourceMark?.state == .settled ? nil : outcome.probability,
                            renderedPercent: outcome.sourceMark?.state == .settled ? nil : outcome.renderedPercent,
                            subject: outcome.name,
                            numberSize: 15,
                            compactRow: true,
                            showsTenths: outcomePriceText.contains(".")
                        ) {
                            mark
                        }
                    }
                    .font(.subheadline)
                    .foregroundStyle(.secondary)
                }
            }

            // The rest of the field is behind a toggle rather than 132 rows of
            // scroll (D102's collapsed-toggle shape). The count is on the
            // control so the reader knows what they are asking for.
            if presentation.field.count > GolfTournamentPresentation.initiallyShown {
                Button {
                    ReduceMotionSupport.withMotion(reduceMotion: accessibilityReduceMotion) { showingWholeField.toggle() }
                } label: {
                    Text(showingWholeField
                         ? "Show less"
                         : "Show all \(presentation.field.count)")
                        .font(.subheadline)
                        .fontWeight(.medium)
                        .foregroundStyle(.blue)
                }
                .buttonStyle(.plain)
                .padding(.top, 4)
            }
        }
    }

    private func fieldRow(_ row: GolfTournamentFieldRow) -> some View {
        HStack(spacing: 8) {
            Text("\(row.position)")
                .font(.caption2)
                .fontWeight(.bold)
                .frame(width: 20, alignment: .trailing)
                .foregroundStyle(row.position == 1 ? .orange : .secondary)

            Text(row.name)
                .font(.subheadline)
                .fontWeight(row.position == 1 ? .semibold : .medium)

            if row.hasMeaningfulMovement, let movement = row.movement24h {
                HStack(spacing: 1) {
                    Image(systemName: movement > 0 ? "arrow.up" : "arrow.down")
                        .font(.system(size: 7))
                    Text(String(format: "%.1f", abs(movement * 100)))
                        .font(.system(size: 9))
                }
                .foregroundStyle(movement > 0 ? .green : .red)
            }

            Spacer()

            HStack(spacing: 4) {
                Text(row.probabilityLabel)
                    .font(.subheadline)
                    .fontWeight(.semibold)
                    .monospacedDigit()
                    .foregroundStyle(row.position == 1 ? .blue : .secondary)

                if let mark = SourceMarkButton(
                    row.sourceMark,
                    number: (row.isWinner == true || row.sourceMark?.state == .settled) ? nil : row.probability,
                    renderedPercent: (row.isWinner == true || row.sourceMark?.state == .settled) ? nil : row.renderedPercent,
                    subject: row.name,
                    numberSize: 15,
                    compactRow: true,
                    showsTenths: row.probabilityLabel.contains(".")
                ) {
                    mark
                }
            }
        }
    }

    // MARK: - Error

    /// The state Alex was stuck in, now with a retry that can actually succeed.
    ///
    /// It says the tournament's name because "Couldn't load" on its own, on a
    /// screen whose title bar is the only other text, tells a reader nothing
    /// about what failed.
    private func errorState(_ message: String) -> some View {
        VStack(spacing: 12) {
            Image(systemName: "arrow.clockwise")
                .font(.title2)
                .foregroundStyle(.secondary)
            Text("Couldn't load \(displayName)")
                .font(.subheadline.weight(.medium))
                .multilineTextAlignment(.center)
            Text(message)
                .font(.caption)
                .foregroundStyle(.secondary)
                .multilineTextAlignment(.center)
            Button("Retry") { Task { await vm.load() } }
                .font(.subheadline.weight(.medium))
                .foregroundStyle(.blue)
        }
        .padding()
        .frame(maxWidth: .infinity, maxHeight: .infinity)
        .noteReviewPromptTrouble12304()
    }
}
