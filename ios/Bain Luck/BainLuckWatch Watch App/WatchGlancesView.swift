import Combine
import os.log
import SwiftUI
import WatchKit

private let logger = Logger(subsystem: "com.bainluck.watch", category: "Glances")

struct WatchGlancesView: View {
    @StateObject private var vm = WatchGlancesViewModel()

    var body: some View {
        ScrollView {
            if vm.loading && vm.markets.isEmpty {
                VStack(spacing: 10) {
                    ProgressView()
                        .scaleEffect(1.3)
                    Text("Loading...")
                        .font(.system(size: 14, weight: .medium))
                        .foregroundStyle(.secondary)
                }
                .padding(.top, 20)
            } else if let error = vm.error, vm.markets.isEmpty {
                VStack(spacing: 8) {
                    Image(systemName: "wifi.exclamationmark")
                        .font(.title3)
                        .foregroundStyle(.orange)
                    Text(error)
                        .font(.system(size: 14))
                        .foregroundStyle(.secondary)
                    Button("Retry") { Task { await vm.load(force: true) } }
                        .font(.system(size: 13, weight: .semibold))
                }
                .padding(.top, 20)
            } else if vm.markets.isEmpty {
                VStack(spacing: 8) {
                    Image(systemName: "chart.line.uptrend.xyaxis")
                        .font(.title3)
                        .foregroundStyle(.secondary)
                    Text("No markets yet")
                        .font(.system(size: 15, weight: .medium))
                        .foregroundStyle(.secondary)
                }
                .padding(.top, 20)
            } else {
                LazyVStack(spacing: 4) {
                    ForEach(vm.markets) { market in
                        glanceRow(market)
                    }
                    if let ago = vm.lastUpdated {
                        Text(ago)
                            .font(.system(size: 11))
                            .foregroundStyle(.tertiary)
                            .frame(maxWidth: .infinity)
                            .padding(.top, 4)
                    }
                }
                .padding(.horizontal, 4)
            }
        }
        .navigationTitle("Trending")
        .task { await vm.load() }
        .task(id: "auto-retry") {
            while !Task.isCancelled {
                try? await Task.sleep(for: .seconds(15))
                if vm.error != nil || vm.markets.isEmpty {
                    await vm.load(force: true)
                }
            }
        }
    }

    private func glanceRow(_ market: WatchMarket) -> some View {
        HStack(spacing: 6) {
            Circle()
                .fill(market.dotColor)
                .frame(width: 8, height: 8)

            if let secondLeader = market.secondaryLeader,
               let secondPctText = market.secondaryProbabilityText {
                VStack(alignment: .leading, spacing: 2) {
                    Text(market.name)
                        .font(.system(size: 13, weight: .semibold))
                        .lineLimit(1)
                        .truncationMode(.tail)
                    HStack {
                        Text(market.leader)
                            .font(.system(size: 12))
                            .foregroundStyle(.primary)
                            .lineLimit(1)
                        Spacer(minLength: 2)
                        Text(market.probabilityText)
                            .font(.system(size: 13, weight: .bold, design: .rounded).monospacedDigit())
                    }
                    HStack {
                        Text(secondLeader)
                            .font(.system(size: 12))
                            .foregroundStyle(.primary)
                            .lineLimit(1)
                        Spacer(minLength: 2)
                        Text(secondPctText)
                            .font(.system(size: 13, weight: .bold, design: .rounded).monospacedDigit())
                    }
                }
            } else {
                VStack(alignment: .leading, spacing: 2) {
                    Text(market.name)
                        .font(.system(size: 14, weight: .semibold))
                        .lineLimit(1)
                        .truncationMode(.tail)
                    Text(market.leader)
                        .font(.system(size: 12))
                        .foregroundStyle(.secondary)
                        .lineLimit(1)
                }

                Spacer(minLength: 2)

                VStack(alignment: .trailing, spacing: 2) {
                    Text(market.probabilityText)
                        .font(.system(size: 22, weight: .bold, design: .rounded))
                        .accessibilityLabel(spokenProbabilityText(market.probabilityText))

                    if let movement = market.movement, movement != 0 {
                        let delta = movement * 100.0
                        let points = abs(Int(delta.rounded()))
                        HStack(spacing: 1) {
                            Image(systemName: movement > 0 ? "arrow.up" : "arrow.down")
                                .font(.system(size: 11, weight: .bold))
                            Text("\(points)")
                                .font(.system(size: 12, weight: .semibold))
                        }
                        .foregroundStyle(movement > 0 ? .green : .red)
                    }
                }
            }
        }
        .padding(.vertical, 6)
        .padding(.horizontal, 8)
        .background(Color.white.opacity(0.05))
        .clipShape(RoundedRectangle(cornerRadius: 10))
    }
}

@MainActor
final class WatchGlancesViewModel: ObservableObject {
    @Published var markets: [WatchMarket] = []
    @Published var loading = true
    @Published var error: String?
    @Published var lastUpdated: String?

    func load(force: Bool = false) async {
        logger.info("Glances load started (force=\(force), existing=\(self.markets.count))")
        if markets.isEmpty { loading = true }
        error = nil
        defer { loading = false }

        do {
            // L2-179: fetch a wider window. Glances renders only futures markets;
            // when a marquee concept/tournament card is pinned atop the feed it
            // pushed the usable markets past a limit:5 window and the list showed
            // "No markets yet" despite plenty of usable later stories.
            let feed = try await WatchAPIClient.shared.fetchFeed(limit: 20, forceRefresh: force)
            logger.info("Glances feed received: \(feed.items.count) items")
            markets = feed.items.compactMap { item -> WatchMarket? in
                guard let f = item.futures,
                      // L2-225: glances is a probability-only surface — a settled
                      // market here reads as a live call with no way to tell.
                      !f.isSettled(),
                      let leader = f.topOutcomes?.first,
                      let prob = leader.probability else { return nil }
                if (f.outcomeCount ?? f.topOutcomes?.count) == 2,
                   let outcomes = f.topOutcomes,
                   outcomes.count == 2,
                   let p1 = outcomes[1].probability,
                   prob.isFinite, p1.isFinite {
                    let i0: Int
                    let i1: Int
                    if let r0 = outcomes[0].renderedPercent, let r1 = outcomes[1].renderedPercent {
                        i0 = r0
                        i1 = r1
                    } else {
                        let fitted = renderedCardPercents([prob, p1])
                        i0 = fitted.indices.contains(0) ? (fitted[0] ?? Int((prob * 100.0).rounded())) : Int((prob * 100.0).rounded())
                        i1 = fitted.indices.contains(1) ? (fitted[1] ?? Int((p1 * 100.0).rounded())) : Int((p1 * 100.0).rounded())
                    }
                    return WatchMarket(
                        id: f.id,
                        name: f.name,
                        leader: leader.name,
                        probability: i0,
                        movement: leader.movement,
                        category: f.llmSportCategory,
                        rawProbability: prob,
                        secondaryLeader: outcomes[1].name,
                        secondaryProbability: i1,
                        secondaryRawProbability: p1
                    )
                }
                return WatchMarket(
                    id: f.id,
                    name: f.name,
                    leader: leader.name,
                    probability: leader.renderedPercent ?? renderedPercent(prob) ?? {
                        let scaled = prob * 100.0
                        return Int(scaled.rounded())
                    }(),
                    movement: leader.movement,
                    category: f.llmSportCategory,
                    rawProbability: prob
                )
            }
            logger.info("Glances: \(self.markets.count) markets from \(feed.items.count) items")
            if let t = await WatchAPIClient.shared.lastFetchTime {
                let ago = Int(Date().timeIntervalSince(t))
                lastUpdated = ago < 5 ? "Just now" : "\(ago)s ago"
            }
            WKInterfaceDevice.current().play(.click)
        } catch {
            logger.error("Glances load failed: \(error.localizedDescription)")
            if markets.isEmpty {
                self.error = "Couldn't load"
            }
        }
    }
}
