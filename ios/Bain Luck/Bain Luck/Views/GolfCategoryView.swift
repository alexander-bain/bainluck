import SwiftUI

// MARK: - Golf Category View (Tour-Based Layout)

struct GolfCategoryView: View {
    @StateObject private var vm: GolfCategoryViewModel

    init() {
        _vm = StateObject(wrappedValue: GolfCategoryViewModel())
    }

    #if DEBUG
    init(
        preloadedTourSectionsForTest: [TourSection],
        preloadedLiveTournamentForTest: GolfTournamentData? = nil,
        preloadedCurrentEventForTest: GolfCurrentEventData? = nil
    ) {
        _vm = StateObject(
            wrappedValue: GolfCategoryViewModel(
                preloadedTourSections: preloadedTourSectionsForTest,
                preloadedLiveTournament: preloadedLiveTournamentForTest,
                preloadedCurrentEvent: preloadedCurrentEventForTest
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
            case .error(let message):
                VStack(spacing: 8) {
                    Text("Error loading golf data")
                        .font(.headline)
                    Text(message)
                        .font(.caption)
                        .foregroundStyle(.secondary)
                    Button("Retry") { Task { await vm.load() } }
                }
                .padding()
                .noteReviewPromptTrouble12304()
            case .loaded:
                loadedView
            }
        }
        .navigationTitle("Golf")
        #if os(iOS)
        .navigationBarTitleDisplayMode(.large)
        #endif
        .task {
            await vm.load()
            AnalyticsService.trackScreen(name: "golf_category", type: "category")
        }
    }

    // MARK: - Loaded View

    private var loadedView: some View {
        ScrollView {
            LazyVStack(alignment: .leading, spacing: 0) {
                // Live or delayed tournament hero card
                if let tournament = vm.liveTournament {
                    liveSection(tournament)
                }

                // Tour sections
                ForEach(vm.tourSections, id: \.tour) { section in
                    tourSection(section)
                }

                // Championship grid link
                gridLink
            }
            .padding(.horizontal)
            .padding(.bottom, 40)
            .frame(maxWidth: Self.readableDetailMaxWidth)
            .frame(maxWidth: .infinity)
        }
        .refreshable { await vm.load() }
    }

    static let readableDetailMaxWidth: CGFloat = 720

    // MARK: - Live Section

    private func liveSection(_ tournament: GolfTournamentData) -> some View {
        let isDelayed = tournament.liveState == .delayed
            || GolfLiveSurfacing16771.isDelayStatus(tournament.playStatus)
            || GolfLiveSurfacing16771.isDelayStatus(tournament.scheduleStatus)
        let badgeLabel: String = {
            if isDelayed {
                if let r = tournament.currentRound, r >= 1 { return "PLAY DELAYED · R\(r)" }
                return "PLAY DELAYED"
            }
            if let r = tournament.currentRound, r >= 1 { return "LIVE · R\(r)" }
            return "LIVE NOW"
        }()

        return VStack(alignment: .leading, spacing: 8) {
            HStack(spacing: 5) {
                Circle()
                    .fill(isDelayed ? Color(hex: "#B45309") : Color.red)
                    .frame(width: 6, height: 6)
                Text(badgeLabel)
                    .font(.system(size: 11, weight: .semibold))
                    .foregroundStyle(isDelayed ? Color(hex: "#B45309") : Color.red)
            }
            .padding(.top, 16)

            NavigationLink(value: Route.golfTournament(slug: tournament.slug ?? "", name: tournament.name)) {
                TournamentHeroCard(tournament: tournament)
            }
            .buttonStyle(.plain)

            // Masters live leaderboard shortcut during Masters week
            if tournament.name.lowercased().contains("masters") || tournament.key?.lowercased() == "masters" {
                NavigationLink(value: Route.golfLeaderboard) {
                    HStack {
                        Image(systemName: "list.number")
                        Text("Ultra-Light Leaderboard")
                            .font(.caption)
                            .fontWeight(.medium)
                        Spacer()
                        Image(systemName: "chevron.right")
                            .font(.caption2)
                    }
                    .foregroundStyle(.blue)
                    .padding(.horizontal, 12)
                    .padding(.vertical, 8)
                    .background(Color.blue.opacity(0.08))
                    .clipShape(RoundedRectangle(cornerRadius: 8))
                }
                .buttonStyle(.plain)
            }
        }
        .padding(.bottom, 20)
    }

    // MARK: - Tour Section

    private func tourSection(_ section: TourSection) -> some View {
        VStack(alignment: .leading, spacing: 8) {
            // Tour header
            Text(section.displayName)
                .font(.title3)
                .fontWeight(.bold)
                .padding(.top, 8)
                .padding(.bottom, 2)

            // Upcoming tournaments
            if section.tournaments.isEmpty {
                Text("No upcoming events")
                    .font(.caption)
                    .foregroundStyle(.tertiary)
                    .padding(.vertical, 8)
            } else {
                ForEach(section.tournaments) { tournament in
                    NavigationLink(value: Route.golfTournament(slug: tournament.slug ?? "", name: tournament.name)) {
                        TournamentCompactRow(tournament: tournament)
                    }
                    .buttonStyle(.plain)
                }
            }

            Divider()
                .padding(.top, 8)
        }
    }

    // MARK: - Championship Grid Link

    private var gridLink: some View {
        NavigationLink(value: Route.leagueGrid(slug: "golf")) {
            HStack {
                VStack(alignment: .leading, spacing: 2) {
                    Text("Season Championship Grid")
                        .font(.subheadline)
                        .fontWeight(.semibold)
                    Text("Major winners, probabilities across the full season")
                        .font(.caption)
                        .foregroundStyle(.secondary)
                }
                Spacer()
                Text("View →")
                    .font(.caption)
                    .fontWeight(.medium)
                    .foregroundStyle(.blue)
            }
            .padding(12)
            .background(Color.systemGray6.opacity(0.7))
            .clipShape(RoundedRectangle(cornerRadius: 8))
        }
        .buttonStyle(.plain)
        .padding(.top, 16)
    }
}

// MARK: - Tour Section Model

struct TourSection: Sendable {
    let tour: String
    let displayName: String
    let tournaments: [GolfTournamentData]
}
