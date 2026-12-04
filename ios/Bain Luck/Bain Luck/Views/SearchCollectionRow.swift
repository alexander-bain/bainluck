import SwiftUI

/// Search relevance and the two-card bound belong to the server. Validate only
/// the supplied edition/destination, using the unchanged Browse contract.
nonisolated enum SearchCollectionRows {
    static func entries(in response: SearchResponse, asOf now: Date = Date()) -> [ContainerDiscoveryEntry] {
        guard let discovery = response.collectionDiscovery else { return [] }
        var seen = Set<String>()
        return discovery.collections.compactMap { card in
            if let rawLeague = card.edition.league,
               let season = card.edition.season, season > 0,
               let league = ContainerDiscoveryLeague(rawValue: rawLeague) {
                let request = ContainerDiscoveryRequest(league: league, season: season)
                guard let entry = request.entries(in: discovery, asOf: now).first(where: {
                    $0.collection.id == card.id && $0.collection.slug == card.slug
                }), seen.insert(entry.id).inserted else { return nil }
                return entry
            }
            // #14657: also admit published non-sports/evergreen collections returned
            // by Search (e.g. `theme_continuing` / `theme_edition`) while still
            // refusing malformed sports-league cards.
            guard ContainerDiscoveryRequest.isValidNonLeagueCollection(card, asOf: now),
                  seen.insert(card.slug).inserted else { return nil }
            return ContainerDiscoveryEntry(collection: card)
        }
    }

    static func editionLabel(for entry: ContainerDiscoveryEntry) -> String? {
        guard let validated = DiscoverCollectionFeed.entry(for: entry.collection),
              let season = validated.collection.edition.season else { return nil }
        let edition = validated.collection.edition
        if edition.league == "mlb" { return "MLB \(season) · Postseason" }
        guard let week = edition.week else { return nil }
        let stage: String
        switch edition.stage {
        case "Pre Season": stage = "Preseason "
        case "Post Season": stage = "Postseason "
        default: stage = ""
        }
        return "NFL \(season) · \(stage)Week \(week)"
    }
}

struct SearchCollectionRow: View {
    let entry: ContainerDiscoveryEntry

    var body: some View {
        VStack(alignment: .leading, spacing: 4) {
            Text(entry.collection.name)
                .font(.subheadline.weight(.semibold))
                .foregroundStyle(DS.textPrimary)
                .fixedSize(horizontal: false, vertical: true)
            // The producer name ordinarily already states the edition. Spend a
            // second line on it only when the supplied name doesn't say it.
            if let edition = SearchCollectionRows.editionLabel(for: entry),
               entry.collection.name != edition {
                Text(edition).font(.caption).foregroundStyle(.secondary)
            }
            Text(entry.subtitle).font(.caption).foregroundStyle(.secondary)
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .contentShape(Rectangle())
        #if !os(macOS)
        .contextMenu {
            CollectionContextMenuItems(
                slug: entry.collection.slug,
                onShare: {
                    ShareInstrumentation.recordShareOpened(
                        itemType: "collection",
                        itemId: entry.collection.slug,
                        itemName: entry.collection.name,
                        category: nil,
                        surface: .discoverCard
                    )
                }
            )
        }
        #endif
        .accessibilityIdentifier("search-collection-\(entry.id)")
    }
}
