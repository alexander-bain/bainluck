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
        WatchGlanceRowView15205(market: market)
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
                guard let f = item.futures else { return nil }
                return WatchMarquee.glanceMarket(from: f)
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
