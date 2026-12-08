import SwiftUI

/// Real public set entry for 402: A Browse & Search discovery (`machinery-*` / container hubs),
/// carrying its own verified cover image rather than one generic icon repeated across sets.
struct BrowsePublicSet402A: Identifiable, Hashable, Codable, Sendable {
    let slug: String
    let title: String
    let subtitle: String
    let imageURL: URL?

    var id: String { slug }
    @MainActor var route: Route { .containerHub(slug: slug, name: title) }

    nonisolated static func extractFromFeedItems(_ items: [FeedItem], limit: Int = 8) -> [BrowsePublicSet402A] {
        var seen = Set<String>()
        var extracted: [BrowsePublicSet402A] = []
        for item in items {
            guard item.type == "bundle", let bundle = item.bundle else { continue }
            let rawSlug = bundle.collectionRef?.slug
                ?? (bundle.id.hasPrefix("roundup:") ? String(bundle.id.dropFirst("roundup:".count)) : bundle.id)
            guard rawSlug.hasPrefix("machinery-"), seen.insert(rawSlug).inserted else { continue }
            let rawTitle = (bundle.collectionRef?.name ?? bundle.title)
                .trimmingCharacters(in: .whitespacesAndNewlines)
            guard !rawTitle.isEmpty else { continue }
            let marketCount = max(bundle.collectionRef?.collectionCount ?? 0, bundle.items.count)
            let subtitle = Self.formatSetSubtitle(kicker: bundle.roundupContract?.kicker, count: marketCount)
            let url = bundle.imageUrl.flatMap(URL.init(string:))
            extracted.append(
                BrowsePublicSet402A(
                    slug: rawSlug,
                    title: rawTitle,
                    subtitle: subtitle,
                    imageURL: url
                )
            )
            if extracted.count >= limit { break }
        }
        return extracted
    }

    nonisolated static func formatSetSubtitle(kicker: String?, count: Int) -> String {
        let countText = count > 0 ? "\(count) \(count == 1 ? "market" : "markets")" : ""
        let topic = humanizedTopic(from: kicker)
        if !topic.isEmpty && !countText.isEmpty {
            return "\(topic) · \(countText)"
        }
        return !topic.isEmpty ? topic : countText
    }

    private nonisolated static func humanizedTopic(from kicker: String?) -> String {
        guard let raw = kicker?.trimmingCharacters(in: .whitespacesAndNewlines), !raw.isEmpty else {
            return ""
        }
        let segments = raw
            .split(separator: "·")
            .map { $0.trimmingCharacters(in: .whitespacesAndNewlines) }
            .filter { !$0.isEmpty }
        let chosen: String = {
            if segments.count >= 2, segments.first?.uppercased() == "ODD" {
                return segments.dropFirst().joined(separator: " · ")
            }
            return segments.last ?? raw
        }()
        let keepUpper: Set<String> = ["AI", "US", "UK", "EU", "GDP", "SNL", "NBA", "NFL", "MLB", "NHL", "UFC", "FOMC"]
        return chosen
            .split(separator: " ")
            .map { token -> String in
                let upper = token.uppercased()
                if keepUpper.contains(upper) { return upper }
                return token.lowercased().capitalized
            }
            .joined(separator: " ")
    }

    /// Maps an item from `GET /api/containers/sets` (496: A) into the unified Browse/Search set model.
    nonisolated static func fromAPI(_ item: ContainerPublicSetItem) -> BrowsePublicSet402A? {
        let slug = item.slug.trimmingCharacters(in: .whitespacesAndNewlines)
        let title = item.title.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !slug.isEmpty, !title.isEmpty else { return nil }
        let explicitSub = item.subtitle?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
        let subtitle = !explicitSub.isEmpty
            ? explicitSub
            : Self.formatSetSubtitle(kicker: item.kicker, count: item.marketCount ?? 0)
        let url = item.imageUrl.flatMap(URL.init(string:))
        return BrowsePublicSet402A(slug: slug, title: title, subtitle: subtitle, imageURL: url)
    }
}

protocol BrowsePublicSetsLoading: Sendable {
    func loadPublicSets() async throws -> [BrowsePublicSet402A]
}

struct FeedPublicSetsService402A: BrowsePublicSetsLoading {
    static let defaultLimit = 50

    func loadPublicSets() async throws -> [BrowsePublicSet402A] {
        let response = try await APIClient.shared.fetchPublicSets(limit: Self.defaultLimit)
        return response.sets.compactMap(BrowsePublicSet402A.fromAPI)
    }
}

/// Shared category catalog for Browse tiles and Search empty-state pills (402: A draft 2),
/// ordered identically across both screens: Entertainment, Tech and business, Economics, Weather, Politics.
struct BrowseCategoryLink402A: Identifiable, Sendable {
    let id: String
    let label: String
    let desc: String
    let icon: String
    let searchIcon: String
    let color: Color
    let route: Route

    static let orderedAll: [BrowseCategoryLink402A] = [
        BrowseCategoryLink402A(
            id: "entertainment",
            label: "Entertainment",
            desc: "Awards, box office, culture",
            icon: "film.fill",
            searchIcon: "star.fill",
            color: .pink,
            route: .entertainment
        ),
        BrowseCategoryLink402A(
            id: "tech-and-business",
            label: "Tech and business",
            desc: "AI, frontier tech, big caps",
            icon: "cpu.fill",
            searchIcon: "cpu.fill",
            color: .blue,
            route: .sportCategory(key: "tech", name: "Tech and business")
        ),
        BrowseCategoryLink402A(
            id: "economics",
            label: "Economics",
            desc: "Fed rates, inflation, GDP",
            icon: "chart.bar.fill",
            searchIcon: "chart.line.uptrend.xyaxis",
            color: .purple,
            route: .economics
        ),
        BrowseCategoryLink402A(
            id: "weather",
            label: "Weather",
            desc: "Temperature, rainfall, storms",
            icon: "cloud.sun.fill",
            searchIcon: "cloud.sun.fill",
            color: .orange,
            route: .weather
        ),
        BrowseCategoryLink402A(
            id: "politics",
            label: "Politics",
            desc: "Elections, policy, geopolitics",
            icon: "building.columns.fill",
            searchIcon: "building.columns.fill",
            color: .indigo,
            route: .politics
        ),
    ]
}

/// Synchronous last-known Sets snapshot for cold Browse & Search opens (`#14341`).
/// Only consulted when production services are active so injected test
/// services stay isolated and deterministic.
enum BrowseSetsCache14341 {
    private static let defaultsKey = "bainluck_browse_public_sets_cache_v1"

    static func load() -> [BrowsePublicSet402A] {
        guard let data = UserDefaults.standard.data(forKey: defaultsKey),
              let decoded = try? JSONDecoder().decode([BrowsePublicSet402A].self, from: data) else {
            return []
        }
        return decoded
    }

    static func save(_ sets: [BrowsePublicSet402A]) {
        guard let encoded = try? JSONEncoder().encode(sets) else { return }
        UserDefaults.standard.set(encoded, forKey: defaultsKey)
    }
}

private struct BrowseCollectionsHeightKey14341: PreferenceKey {
    static let defaultValue: CGFloat = 0
    static func reduce(value: inout CGFloat, nextValue: () -> CGFloat) {
        let next = nextValue()
        if next > 0 { value = next }
    }
}

/// Reserves the cold-open Sets slot at exact settled height so Categories and
/// Leagues never shift downward when Sets resolve (`#14341`).
struct BrowseCollectionsView: View {
    @StateObject private var vm: ContainerDiscoveryViewModel
    private let previewSets: [BrowsePublicSet402A]
    private let preloadedSetImages: [String: Image]
    private let publicSetsService: (any BrowsePublicSetsLoading)?
    private let usesLiveServices: Bool
    private let refreshNonce: Int
    @State private var displayedSets: [BrowsePublicSet402A]
    @State private var hasResolvedInitialLoad: Bool
    @State private var lockedColdHeight: CGFloat? = nil
    @State private var wasBackgrounded = false
    @Environment(\.scenePhase) private var scenePhase
    @Environment(\.colorScheme) private var colorScheme
    @Environment(\.dynamicTypeSize) private var dynamicTypeSize

    private static let placeholderSets: [BrowsePublicSet402A] = [
        BrowsePublicSet402A(slug: "placeholder-0", title: "Loading featured public set\nacross markets", subtitle: "Category · 4 markets", imageURL: nil),
        BrowsePublicSet402A(slug: "placeholder-1", title: "Loading featured public set", subtitle: "Category · 6 markets", imageURL: nil),
        BrowsePublicSet402A(slug: "placeholder-2", title: "Loading featured public set", subtitle: "Category · 5 markets", imageURL: nil),
        BrowsePublicSet402A(slug: "placeholder-3", title: "Loading featured public set", subtitle: "Category · 6 markets", imageURL: nil),
    ]

    init(
        service: any ContainerDiscoveryLoading = ContainerDiscoveryService(),
        previewSets: [BrowsePublicSet402A] = [],
        preloadedSetImages: [String: Image] = [:],
        publicSetsService: (any BrowsePublicSetsLoading)? = nil,
        refreshNonce: Int = 0
    ) {
        _vm = StateObject(wrappedValue: ContainerDiscoveryViewModel(service: service))
        self.previewSets = previewSets
        self.preloadedSetImages = preloadedSetImages
        self.refreshNonce = refreshNonce
        let live: Bool
        if let publicSetsService {
            self.publicSetsService = publicSetsService
            live = false
        } else if service is ContainerDiscoveryService && previewSets.isEmpty {
            self.publicSetsService = FeedPublicSetsService402A()
            live = true
        } else {
            self.publicSetsService = nil
            live = false
        }
        self.usesLiveServices = live
        let seeded: [BrowsePublicSet402A] = {
            if !previewSets.isEmpty { return previewSets }
            if live { return BrowseSetsCache14341.load() }
            return []
        }()
        _displayedSets = State(initialValue: seeded)
        _hasResolvedInitialLoad = State(initialValue: !seeded.isEmpty)
    }

    static func mergeSets(
        previewSets: [BrowsePublicSet402A],
        publicSets: [BrowsePublicSet402A],
        discoveryEntries: [ContainerDiscoveryEntry]
    ) -> [BrowsePublicSet402A] {
        var seen = Set<String>()
        var result: [BrowsePublicSet402A] = []
        for s in previewSets where seen.insert(s.slug).inserted {
            result.append(s)
        }
        for s in publicSets where seen.insert(s.slug).inserted {
            result.append(s)
        }
        for entry in discoveryEntries where seen.insert(entry.collection.slug).inserted {
            result.append(
                BrowsePublicSet402A(
                    slug: entry.collection.slug,
                    title: entry.collection.name,
                    subtitle: entry.subtitle,
                    imageURL: nil
                )
            )
        }
        return result
    }

    /// 497: A — Browse shows only the top four sets first, with "See all sets" when more exist.
    static let initialVisibleSetCount = 4

    static func visibleSetsOnBrowse(_ sets: [BrowsePublicSet402A]) -> [BrowsePublicSet402A] {
        Array(sets.prefix(initialVisibleSetCount))
    }

    var body: some View {
        // #9989 — keep a concrete outer container so `.task` always starts on
        // cold open even before entries resolve.
        // #14341 — hold initial frame height until both set sources settle, and
        // never swap already-drawn sets or expand the header while open.
        let showPlaceholder = displayedSets.isEmpty && !hasResolvedInitialLoad
        let visibleSets = Self.visibleSetsOnBrowse(displayedSets)
        let hasMoreSets = displayedSets.count > Self.initialVisibleSetCount
        let isA11ySize = dynamicTypeSize.isAccessibilitySize

        VStack(alignment: .leading, spacing: 0) {
            if showPlaceholder {
                setsSectionContent(
                    visibleSets: Self.placeholderSets,
                    allSets: Self.placeholderSets,
                    hasMoreSets: false,
                    isPlaceholder: true,
                    isA11ySize: isA11ySize
                )
            } else if !visibleSets.isEmpty {
                setsSectionContent(
                    visibleSets: visibleSets,
                    allSets: displayedSets,
                    hasMoreSets: hasMoreSets,
                    isPlaceholder: false,
                    isA11ySize: isA11ySize
                )
            }
        }
        .frame(maxWidth: .infinity, minHeight: lockedColdHeight, alignment: .topLeading)
        .background {
            GeometryReader { geo in
                Color.clear.preference(key: BrowseCollectionsHeightKey14341.self, value: geo.size.height)
            }
        }
        .onPreferenceChange(BrowseCollectionsHeightKey14341.self) { measured in
            guard showPlaceholder, lockedColdHeight == nil, measured > 0 else { return }
            DispatchQueue.main.async {
                if !self.hasResolvedInitialLoad, self.displayedSets.isEmpty, self.lockedColdHeight == nil {
                    self.lockedColdHeight = measured
                }
            }
        }
        .task(id: refreshNonce) {
            let isExplicitRefresh = refreshNonce > 0
            if isExplicitRefresh {
                lockedColdHeight = nil
            }
            await loadAllSets(forceDisplayCommit: isExplicitRefresh)
        }
        .onChange(of: scenePhase) { _, phase in
            switch phase {
            case .background:
                wasBackgrounded = true
            case .active:
                if wasBackgrounded {
                    wasBackgrounded = false
                    Task {
                        lockedColdHeight = nil
                        await loadAllSets(forceDisplayCommit: true)
                    }
                }
            default:
                break
            }
        }
    }

    @ViewBuilder
    private func setsSectionContent(
        visibleSets: [BrowsePublicSet402A],
        allSets: [BrowsePublicSet402A],
        hasMoreSets: Bool,
        isPlaceholder: Bool,
        isA11ySize: Bool
    ) -> some View {
        VStack(alignment: .leading, spacing: 8) {
            let headerLayout = isA11ySize
                ? AnyLayout(VStackLayout(alignment: .leading, spacing: 4))
                : AnyLayout(HStackLayout(alignment: .firstTextBaseline))
            headerLayout {
                Text("Sets")
                    .font(.caption.weight(.bold))
                    .foregroundStyle(.secondary)
                    .textCase(.uppercase)
                    .tracking(0.6)
                if !isA11ySize {
                    Spacer()
                }
                if hasMoreSets {
                    NavigationLink {
                        BrowseAllSetsView(
                            sets: allSets,
                            preloadedSetImages: preloadedSetImages
                        )
                    } label: {
                        HStack(spacing: 4) {
                            Text("See all sets")
                            Image(systemName: "chevron.right")
                                .font(.caption2.weight(.semibold))
                                .accessibilityHidden(true)
                        }
                        .font(.caption.weight(.semibold))
                        .foregroundStyle(.blue)
                        .frame(minHeight: 44, alignment: .trailing)
                        .contentShape(Rectangle())
                    }
                    .buttonStyle(.plain)
                    .accessibilityIdentifier("browse-see-all-sets")
                } else {
                    // Reserve the exact "See all sets >" height across all Dynamic
                    // Type sizes (including AX stacks) so mounting it moves nothing
                    // underneath (#14341).
                    HStack(spacing: 4) {
                        Text("See all sets")
                        Image(systemName: "chevron.right")
                            .font(.caption2.weight(.semibold))
                    }
                    .font(.caption.weight(.semibold))
                    .frame(minHeight: 44, alignment: .trailing)
                    .opacity(0)
                    .accessibilityHidden(true)
                }
            }
            .frame(minHeight: 44)

            ForEach(visibleSets) { setItem in
                BrowseSetRow402A(
                    setItem: setItem,
                    preloadedImage: isPlaceholder ? nil : preloadedSetImages[setItem.slug],
                    compactRow: true
                )
            }
        }
        .redacted(reason: isPlaceholder ? .placeholder : [])
        .allowsHitTesting(!isPlaceholder)
        .accessibilityHidden(isPlaceholder)
    }

    private func loadAllSets(forceDisplayCommit: Bool) async {
        async let discoveryTask: Void = vm.load()
        async let publicSetsTask: (sets: [BrowsePublicSet402A], failed: Bool) = {
            guard let publicSetsService else { return ([], false) }
            do {
                return (try await publicSetsService.loadPublicSets(), false)
            } catch {
                return ([], true)
            }
        }()
        _ = await discoveryTask
        let publicSetsResult = await publicSetsTask
        guard !Task.isCancelled else { return }

        let merged = Self.mergeSets(
            previewSets: previewSets,
            publicSets: publicSetsResult.sets,
            discoveryEntries: vm.entries
        )
        let anyReadFailed = publicSetsResult.failed || !vm.failedLeagues.isEmpty

        if usesLiveServices && !merged.isEmpty {
            BrowseSetsCache14341.save(merged)
        }

        if !displayedSets.isEmpty && merged.isEmpty && anyReadFailed {
            hasResolvedInitialLoad = true
            lockedColdHeight = nil
            return
        }

        if forceDisplayCommit || !hasResolvedInitialLoad || displayedSets.isEmpty {
            displayedSets = merged
            hasResolvedInitialLoad = true
            if merged.isEmpty {
                lockedColdHeight = nil
            }
        }
    }
}

/// Shared row + full "All Sets" destination for Browse (`497: A`).
private struct BrowseSetRow402A: View {
    let setItem: BrowsePublicSet402A
    let preloadedImage: Image?
    var compactRow: Bool = false
    @Environment(\.colorScheme) private var colorScheme
    @Environment(\.dynamicTypeSize) private var dynamicTypeSize
    @ScaledMetric(relativeTo: .subheadline) private var compactRowMinHeight: CGFloat = 74

    var body: some View {
        NavigationLink(value: setItem.route) {
            HStack(alignment: dynamicTypeSize.isAccessibilitySize ? .top : .center, spacing: compactRow ? 10 : 12) {
                setThumbnail
                VStack(alignment: .leading, spacing: compactRow ? 2 : 4) {
                    Text(setItem.title)
                        .font(compactRow ? .subheadline.weight(.semibold) : .headline)
                        .foregroundStyle(.primary)
                        .lineLimit(dynamicTypeSize.isAccessibilitySize ? nil : 2)
                        .multilineTextAlignment(.leading)
                        .fixedSize(horizontal: false, vertical: true)
                    let trimmedSubtitle = setItem.subtitle.trimmingCharacters(in: .whitespacesAndNewlines)
                    if !trimmedSubtitle.isEmpty {
                        Text(trimmedSubtitle)
                            .font(compactRow ? .caption : .subheadline)
                            .foregroundStyle(.secondary)
                            .lineLimit(dynamicTypeSize.isAccessibilitySize ? nil : 1)
                            .multilineTextAlignment(.leading)
                            .fixedSize(horizontal: false, vertical: true)
                    }
                }
                Spacer(minLength: 4)
                Image(systemName: "chevron.right")
                    .font(.caption.weight(.semibold))
                    .foregroundStyle(.tertiary)
                    .accessibilityHidden(true)
            }
            .padding(.horizontal, compactRow ? 12 : 14)
            .padding(.vertical, compactRow ? 8 : 14)
            .frame(
                maxWidth: .infinity,
                minHeight: compactRow ? compactRowMinHeight : nil,
                alignment: .leading
            )
            .background(
                colorScheme == .dark ? Color.cardBackground : DS.cardBg,
                in: RoundedRectangle(cornerRadius: compactRow ? 12 : 14)
            )
            .overlay(
                RoundedRectangle(cornerRadius: compactRow ? 12 : 14)
                    .stroke(colorScheme == .dark ? Color.white.opacity(0.14) : DS.border, lineWidth: 1)
            )
        }
        .buttonStyle(.plain)
        .contextMenu {
            CollectionContextMenuItems(
                slug: setItem.slug,
                shareSentence: formatMarketShareFallback656A(setItem.title),
                onShare: {
                    ShareInstrumentation.recordShareOpened(
                        itemType: "collection",
                        itemId: setItem.slug,
                        itemName: setItem.title,
                        category: nil,
                        surface: .discoverCard
                    )
                }
            )
        }
        .accessibilityIdentifier("browse-collection-\(setItem.id)")
    }

    @ViewBuilder
    private var setThumbnail: some View {
        let thumbSize: CGFloat = compactRow ? 40 : 52
        let trackBg = colorScheme == .dark ? Color.white.opacity(0.08) : DS.trackBg
        let border = colorScheme == .dark ? Color.white.opacity(0.14) : DS.border
        Group {
            if let preloadedImage {
                preloadedImage
                    .resizable()
                    .scaledToFill()
            } else if let url = setItem.imageURL {
                AsyncImage(url: url) { phase in
                    switch phase {
                    case .success(let image):
                        image.resizable().scaledToFill()
                    default:
                        initialsBadge(bg: trackBg)
                    }
                }
            } else {
                initialsBadge(bg: trackBg)
            }
        }
        .frame(width: thumbSize, height: thumbSize)
        .clipShape(RoundedRectangle(cornerRadius: compactRow ? 8 : 10))
        .overlay(RoundedRectangle(cornerRadius: compactRow ? 8 : 10).stroke(border, lineWidth: 1))
        .accessibilityHidden(true)
    }

    private func initialsBadge(bg: Color) -> some View {
        let nonYearTitle = setItem.title
            .split(whereSeparator: { $0.isWhitespace })
            .filter { !$0.allSatisfy(\.isNumber) }
            .joined(separator: " ")
        let label = PairedMetricPresentation.initials(for: nonYearTitle.isEmpty ? setItem.title : nonYearTitle)
        return Text(label)
            .font(.system(size: compactRow ? 13 : 15, weight: .bold, design: .rounded))
            .foregroundStyle(colorScheme == .dark ? Color.white.opacity(0.85) : DS.textPrimary)
            .frame(maxWidth: .infinity, maxHeight: .infinity)
            .background(bg)
    }
}

struct BrowseAllSetsView: View {
    let sets: [BrowsePublicSet402A]
    var preloadedSetImages: [String: Image] = [:]

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 10) {
                ForEach(sets) { setItem in
                    BrowseSetRow402A(
                        setItem: setItem,
                        preloadedImage: preloadedSetImages[setItem.slug],
                        compactRow: false
                    )
                }
            }
            .padding(.horizontal, 22)
            .padding(.vertical, 16)
            .frame(maxWidth: 1100, alignment: .leading)
        }
        .background(Color.groupedBackground.opacity(0.35))
        .navigationTitle("All Sets")
    }
}
