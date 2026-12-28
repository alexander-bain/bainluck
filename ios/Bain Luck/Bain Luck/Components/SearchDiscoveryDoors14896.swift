import SwiftUI

/// Optional server-provided leading answer for a pre-type Search category door (#14896, Design B).
///
/// The current server does not yet emit category door answers, so every door renders cleanly
/// with its colored gradient, icon emblem, and category descriptor today. When an answer
/// payload arrives (or in previews/tests), the door switches smoothly to the headline, chance,
/// optional live badge, and fixed-size artwork slot from owner-approved Design B.
struct SearchDoorAnswer14896: Equatable, Sendable {
    let headline: String
    let probabilityPercent: Int?
    let badgeText: String?
    let imageURL: URL?

    init(
        headline: String,
        probabilityPercent: Int? = nil,
        badgeText: String? = nil,
        imageURL: URL? = nil
    ) {
        self.headline = headline
        self.probabilityPercent = probabilityPercent
        self.badgeText = badgeText
        self.imageURL = imageURL
    }
}

/// One colored discovery door shown on the Search tab before a person types (#14896, Design B).
struct SearchCategoryDoor14896: Identifiable, Sendable {
    struct RGB: Equatable, Sendable {
        let r: Double
        let g: Double
        let b: Double

        var color: Color {
            Color(red: r, green: g, blue: b)
        }

        private static func linearize(_ channel: Double) -> Double {
            channel <= 0.03928 ? channel / 12.92 : pow((channel + 0.055) / 1.055, 2.4)
        }

        var relativeLuminance: Double {
            0.2126 * Self.linearize(r) + 0.7152 * Self.linearize(g) + 0.0722 * Self.linearize(b)
        }
    }

    enum Destination: Sendable {
        case route(Route)
        case tab(AppTab)
    }

    let id: String
    let title: String
    let subtitle: String
    let icon: String
    let destination: Destination
    let topRGB: RGB
    let bottomRGB: RGB
    let inkRGB: RGB
    let answer: SearchDoorAnswer14896?

    var gradient: LinearGradient {
        LinearGradient(
            colors: [topRGB.color, bottomRGB.color],
            startPoint: .topLeading,
            endPoint: .bottomTrailing
        )
    }

    var inkColor: Color {
        inkRGB.color
    }

    var usesDarkInk: Bool {
        inkRGB.relativeLuminance < 0.2
    }

    /// WCAG 2.1 contrast ratio between two sRGB colors.
    static func contrastRatio(_ a: RGB, _ b: RGB) -> Double {
        let l1 = max(a.relativeLuminance, b.relativeLuminance)
        let l2 = min(a.relativeLuminance, b.relativeLuminance)
        return (l1 + 0.05) / (l2 + 0.05)
    }

    /// The six colored doors from owner-approved Design B ("Doors with an answer").
    static func defaultDoors(
        answersByCategoryId: [String: SearchDoorAnswer14896] = [:]
    ) -> [SearchCategoryDoor14896] {
        let whiteInk = RGB(r: 1.0, g: 1.0, b: 1.0)
        let warmInk = RGB(r: 0.11, g: 0.08, b: 0.02)
        return [
            SearchCategoryDoor14896(
                id: "entertainment",
                title: "Entertainment",
                subtitle: "Awards, box office, culture",
                icon: "film.fill",
                destination: .route(.entertainment),
                topRGB: RGB(r: 0.92, g: 0.70, b: 0.22),
                bottomRGB: RGB(r: 0.85, g: 0.61, b: 0.13),
                inkRGB: warmInk,
                answer: answersByCategoryId["entertainment"]
            ),
            SearchCategoryDoor14896(
                id: "politics",
                title: "Politics",
                subtitle: "Elections, policy, geopolitics",
                icon: "building.columns.fill",
                destination: .route(.politics),
                topRGB: RGB(r: 0.14, g: 0.31, b: 0.61),
                bottomRGB: RGB(r: 0.10, g: 0.23, b: 0.48),
                inkRGB: whiteInk,
                answer: answersByCategoryId["politics"]
            ),
            SearchCategoryDoor14896(
                id: "sports",
                title: "Sports",
                subtitle: "Live games, leagues, titles",
                icon: "sportscourt.fill",
                destination: .tab(.feed),
                topRGB: RGB(r: 0.71, g: 0.27, b: 0.13),
                bottomRGB: RGB(r: 0.56, g: 0.20, b: 0.08),
                inkRGB: whiteInk,
                answer: answersByCategoryId["sports"]
            ),
            SearchCategoryDoor14896(
                id: "weather",
                title: "Weather",
                subtitle: "Temperature, rainfall, storms",
                icon: "cloud.sun.fill",
                destination: .route(.weather),
                topRGB: RGB(r: 0.10, g: 0.42, b: 0.68),
                bottomRGB: RGB(r: 0.07, g: 0.32, b: 0.54),
                inkRGB: whiteInk,
                answer: answersByCategoryId["weather"]
            ),
            SearchCategoryDoor14896(
                id: "economics",
                title: "Economics",
                subtitle: "Fed rates, inflation, GDP",
                icon: "chart.bar.fill",
                destination: .route(.economics),
                topRGB: RGB(r: 0.07, g: 0.41, b: 0.29),
                bottomRGB: RGB(r: 0.05, g: 0.31, b: 0.22),
                inkRGB: whiteInk,
                answer: answersByCategoryId["economics"]
            ),
            SearchCategoryDoor14896(
                id: "tech-and-business",
                title: "Tech and business",
                subtitle: "AI, frontier tech, big caps",
                icon: "cpu.fill",
                destination: .route(.sportCategory(key: "tech", name: "Tech and business")),
                topRGB: RGB(r: 0.15, g: 0.21, b: 0.28),
                bottomRGB: RGB(r: 0.10, g: 0.15, b: 0.20),
                inkRGB: whiteInk,
                answer: answersByCategoryId["tech-and-business"]
            ),
        ]
    }
}

/// Two-column colored category door grid (single column at AX sizes) for Search empty state (#14896).
struct SearchCategoryDoorsGrid14896: View {
    let doors: [SearchCategoryDoor14896]
    let onSelect: (SearchCategoryDoor14896.Destination) -> Void

    @Environment(\.dynamicTypeSize) private var dynamicTypeSize

    private var doorPairs: [[SearchCategoryDoor14896]] {
        stride(from: 0, to: doors.count, by: 2).map { start in
            Array(doors[start..<min(start + 2, doors.count)])
        }
    }

    var body: some View {
        if dynamicTypeSize.isAccessibilitySize {
            VStack(spacing: 6) {
                ForEach(doors) { door in
                    doorTile(door)
                }
            }
        } else {
            Grid(alignment: .topLeading, horizontalSpacing: 8, verticalSpacing: 6) {
                ForEach(Array(doorPairs.enumerated()), id: \.offset) { _, pair in
                    GridRow {
                        ForEach(pair) { door in
                            doorTile(door)
                        }
                        if pair.count == 1 {
                            Color.clear
                                .gridCellUnsizedAxes([.vertical])
                        }
                    }
                }
            }
        }
    }

    private func doorTile(_ door: SearchCategoryDoor14896) -> some View {
        let shape = RoundedRectangle(
            cornerRadius: dynamicTypeSize.isAccessibilitySize ? 14 : 13,
            style: .continuous
        )
        let hasAnswer = door.answer != nil
        let isCompactLayout = !dynamicTypeSize.isAccessibilitySize
        let isSingleWordTitle = !door.title.contains(" ")

        return Button {
            onSelect(door.destination)
        } label: {
            VStack(alignment: .leading, spacing: hasAnswer ? 6 : (isCompactLayout ? 3 : 2)) {
                if let answer = door.answer {
                    HStack(alignment: .firstTextBaseline, spacing: 6) {
                        Text(door.title)
                            .font(.caption.weight(.bold))
                            .foregroundStyle(door.inkColor.opacity(door.usesDarkInk ? 0.92 : 0.95))
                            .lineLimit(isSingleWordTitle ? 1 : 2)
                            .minimumScaleFactor(0.75)
                            .allowsTightening(true)
                        Spacer(minLength: 4)
                        if let badge = answer.badgeText, !badge.isEmpty {
                            Text(badge)
                                .font(.caption2.weight(.bold))
                                .foregroundStyle(door.inkColor)
                                .padding(.horizontal, 6)
                                .padding(.vertical, 2)
                                .background(
                                    Capsule().fill(
                                        door.usesDarkInk
                                            ? Color.black.opacity(0.14)
                                            : Color.white.opacity(0.22)
                                    )
                                )
                                .fixedSize(horizontal: false, vertical: true)
                        }
                    }

                    Text(answer.headline)
                        .font(.subheadline.weight(.semibold))
                        .foregroundStyle(door.inkColor)
                        .multilineTextAlignment(.leading)
                        .fixedSize(horizontal: false, vertical: true)

                    Spacer(minLength: 4)

                    HStack(alignment: .bottom, spacing: 8) {
                        if let pct = answer.probabilityPercent {
                            HStack(alignment: .firstTextBaseline, spacing: 1) {
                                Text("\(pct)")
                                    .font(.title2.weight(.heavy).monospacedDigit())
                                Text("%")
                                    .font(.caption.weight(.bold).monospacedDigit())
                            }
                            .foregroundStyle(door.inkColor)
                        }
                        Spacer(minLength: 4)
                        doorArtworkBadge(door: door, imageURL: answer.imageURL)
                    }
                } else {
                    HStack(alignment: .firstTextBaseline, spacing: 4) {
                        Text(door.title)
                            .font(isCompactLayout ? .subheadline.weight(.bold) : .subheadline.weight(.bold))
                            .foregroundStyle(door.inkColor)
                            .multilineTextAlignment(.leading)
                            .lineLimit(isSingleWordTitle ? 1 : 2)
                            .minimumScaleFactor(0.72)
                            .allowsTightening(true)
                            .fixedSize(horizontal: false, vertical: true)
                        if isCompactLayout {
                            Spacer(minLength: 2)
                            Image(systemName: "chevron.right")
                                .font(.caption2.weight(.bold))
                                .foregroundStyle(door.inkColor.opacity(door.usesDarkInk ? 0.65 : 0.72))
                        }
                    }

                    HStack(alignment: .bottom, spacing: 6) {
                        Text(door.subtitle)
                            .font(.caption2.weight(.medium))
                            .foregroundStyle(door.inkColor.opacity(door.usesDarkInk ? 0.86 : 0.90))
                            .multilineTextAlignment(.leading)
                            .fixedSize(horizontal: false, vertical: true)
                        Spacer(minLength: 4)
                        Image(systemName: door.icon)
                            .font(.system(size: isCompactLayout ? 16 : 18, weight: .semibold))
                            .foregroundStyle(door.inkColor.opacity(door.usesDarkInk ? 0.28 : 0.34))
                    }
                }
            }
            .padding(.horizontal, isCompactLayout ? 10 : 12)
            .padding(.vertical, isCompactLayout ? 7 : 8)
            .frame(
                maxWidth: .infinity,
                minHeight: hasAnswer ? (isCompactLayout ? 116 : 148) : (isCompactLayout ? 58 : 0),
                maxHeight: .infinity,
                alignment: .topLeading
            )
            .background(door.gradient, in: shape)
            .overlay(
                shape.stroke(
                    door.usesDarkInk ? Color.black.opacity(0.08) : Color.white.opacity(0.16),
                    lineWidth: 1
                )
            )
            .contentShape(shape)
        }
        .buttonStyle(.plain)
        .accessibilityLabel(doorAccessibilityLabel(door))
        .accessibilityHint(door.answer == nil ? door.subtitle : "")
        .accessibilityIdentifier("search14896.categoryDoor.\(door.id)")
    }

    private func doorAccessibilityLabel(_ door: SearchCategoryDoor14896) -> String {
        guard let answer = door.answer else { return door.title }
        if let pct = answer.probabilityPercent {
            return "\(door.title): \(answer.headline), \(pct) percent"
        }
        return "\(door.title): \(answer.headline)"
    }

    @ViewBuilder
    private func doorArtworkBadge(door: SearchCategoryDoor14896, imageURL: URL?) -> some View {
        let badgeSize: CGFloat = dynamicTypeSize.isAccessibilitySize ? 44 : 34
        let badgeShape = RoundedRectangle(cornerRadius: 8, style: .continuous)
        let fallback = ZStack {
            badgeShape.fill(
                door.usesDarkInk ? Color.black.opacity(0.12) : Color.white.opacity(0.20)
            )
            Image(systemName: door.icon)
                .font(.system(size: dynamicTypeSize.isAccessibilitySize ? 20 : 16, weight: .semibold))
                .foregroundStyle(door.inkColor.opacity(0.92))
        }
        .frame(width: badgeSize, height: badgeSize)

        if let imageURL {
            AsyncImage(url: imageURL) { phase in
                switch phase {
                case .success(let image):
                    image
                        .resizable()
                        .scaledToFill()
                        .frame(width: badgeSize, height: badgeSize)
                        .clipShape(badgeShape)
                default:
                    fallback
                }
            }
            .frame(width: badgeSize, height: badgeSize)
        } else {
            fallback
        }
    }
}

/// Where tapping `"All sets"` on Search navigates (#14896).
///
/// On iPad/Mac sidebars or on compact iPhones with Play off, Browse (`.leagues`) is a real tab.
/// On compact iPhones with Play on, `.leagues` is omitted and `PhoneTabLayout624A.normalizedTab`
/// redirects it back to `.search`, so Search must push `BrowseAllSetsView` on its own stack.
enum SearchAllSetsAction14896: Equatable, Sendable {
    case pushAllSetsScreen
    case switchToBrowseTab
}

/// Visual collection/set door cards for published sets (e.g. awards, elections, major events) (#14896).
struct SearchSetDoorsGrid14896: View {
    let sets: [BrowsePublicSet402A]
    let showsAllSets: Bool
    let onSelectSet: (BrowsePublicSet402A) -> Void
    let onSelectAllSets: () -> Void

    static func allSetsAction14896(
        dailyGameEnabled: Bool,
        usesSidebarQuickLinks: Bool
    ) -> SearchAllSetsAction14896 {
        if usesSidebarQuickLinks { return .switchToBrowseTab }
        let normalized = PhoneTabLayout624A.normalizedTab(
            .leagues,
            dailyGameEnabled: dailyGameEnabled
        )
        return normalized == .leagues ? .switchToBrowseTab : .pushAllSetsScreen
    }

    @Environment(\.colorScheme) private var colorScheme
    @Environment(\.dynamicTypeSize) private var dynamicTypeSize

    private static let accentPalette: [Color] = [
        Color(red: 0.78, green: 0.56, blue: 0.12), // warm gold
        Color(red: 0.16, green: 0.35, blue: 0.68), // cobalt
        Color(red: 0.71, green: 0.27, blue: 0.13), // terracotta
        Color(red: 0.10, green: 0.44, blue: 0.70), // ocean
        Color(red: 0.07, green: 0.45, blue: 0.32), // emerald
        Color(red: 0.34, green: 0.27, blue: 0.66), // indigo
    ]

    private func accent(for slug: String) -> Color {
        let sum = slug.unicodeScalars.reduce(0) { $0 + Int($1.value) }
        return Self.accentPalette[abs(sum) % Self.accentPalette.count]
    }

    private var setPairs: [[BrowsePublicSet402A]] {
        stride(from: 0, to: sets.count, by: 2).map { start in
            Array(sets[start..<min(start + 2, sets.count)])
        }
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            if dynamicTypeSize.isAccessibilitySize {
                VStack(spacing: 6) {
                    ForEach(sets) { setItem in
                        setDoorCard(setItem)
                    }
                }
            } else {
                Grid(alignment: .topLeading, horizontalSpacing: 8, verticalSpacing: 6) {
                    ForEach(Array(setPairs.enumerated()), id: \.offset) { _, pair in
                        GridRow {
                            ForEach(pair) { setItem in
                                setDoorCard(setItem)
                            }
                            if pair.count == 1 {
                                Color.clear
                                    .gridCellUnsizedAxes([.vertical])
                            }
                        }
                    }
                }
            }

            if showsAllSets {
                allSetsDoorRow
            }
        }
    }

    private func setDoorCard(_ setItem: BrowsePublicSet402A) -> some View {
        let accentColor = accent(for: setItem.slug)
        let shape = RoundedRectangle(cornerRadius: 11, style: .continuous)
        let isAX = dynamicTypeSize.isAccessibilitySize

        return Button {
            onSelectSet(setItem)
        } label: {
            HStack(spacing: isAX ? 10 : 7) {
                setCoverBadge(setItem: setItem, accent: accentColor, size: isAX ? 34 : 24)

                VStack(alignment: .leading, spacing: 1) {
                    Text(setItem.title)
                        .font(isAX ? .subheadline.weight(.semibold) : .caption.weight(.semibold))
                        .foregroundStyle(colorScheme == .dark ? Color.primary : DS.textPrimary)
                        .multilineTextAlignment(.leading)
                        .fixedSize(horizontal: false, vertical: true)
                }

                Spacer(minLength: 0)
            }
            .padding(.horizontal, isAX ? 12 : 8)
            .padding(.vertical, isAX ? 8 : 5)
            .frame(maxWidth: .infinity, minHeight: isAX ? 48 : 38, maxHeight: .infinity, alignment: .leading)
            .background(colorScheme == .dark ? Color.cardBackground : DS.cardBg, in: shape)
            .overlay(alignment: .leading) {
                Rectangle()
                    .fill(accentColor)
                    .frame(width: 3.5)
            }
            .clipShape(shape)
            .overlay(
                shape.stroke(
                    colorScheme == .dark ? Color.white.opacity(0.14) : DS.border,
                    lineWidth: 1
                )
            )
            .contentShape(shape)
        }
        .buttonStyle(.plain)
        .accessibilityLabel(setItem.title)
        .accessibilityIdentifier("search14896.setDoor.\(setItem.slug)")
    }

    @ViewBuilder
    private func setCoverBadge(setItem: BrowsePublicSet402A, accent: Color, size: CGFloat) -> some View {
        let shape = RoundedRectangle(cornerRadius: 7, style: .continuous)
        let fallback = ZStack {
            shape.fill(accent.opacity(colorScheme == .dark ? 0.24 : 0.14))
            Image(systemName: "square.stack.3d.up.fill")
                .font(.system(size: size * 0.46, weight: .semibold))
                .foregroundStyle(accent)
        }
        .frame(width: size, height: size)

        if let imageURL = setItem.imageURL {
            AsyncImage(url: imageURL) { phase in
                switch phase {
                case .success(let image):
                    image
                        .resizable()
                        .scaledToFill()
                        .frame(width: size, height: size)
                        .clipShape(shape)
                default:
                    fallback
                }
            }
            .frame(width: size, height: size)
        } else {
            fallback
        }
    }

    private var allSetsDoorRow: some View {
        let shape = RoundedRectangle(cornerRadius: 12, style: .continuous)
        return Button {
            onSelectAllSets()
        } label: {
            HStack(spacing: 8) {
                Image(systemName: "square.grid.2x2.fill")
                    .font(.caption.weight(.semibold))
                    .foregroundStyle(colorScheme == .dark ? Color.blue : DS.blueReadable)
                Text("All sets")
                    .font(.subheadline.weight(.semibold))
                    .foregroundStyle(colorScheme == .dark ? Color.primary : DS.textPrimary)
                    .fixedSize(horizontal: false, vertical: true)
                Spacer(minLength: 4)
                Image(systemName: "chevron.right")
                    .font(.caption2.weight(.semibold))
                    .foregroundStyle(DS.textSecondaryReadable)
            }
            .padding(.horizontal, 12)
            .padding(.vertical, 6)
            .frame(maxWidth: .infinity, minHeight: 32, alignment: .leading)
            .background(colorScheme == .dark ? Color.cardBackground : DS.cardBg, in: shape)
            .overlay(
                shape.stroke(
                    colorScheme == .dark ? Color.white.opacity(0.14) : DS.border,
                    lineWidth: 1
                )
            )
            .contentShape(shape)
        }
        .buttonStyle(.plain)
        .accessibilityIdentifier("search14896.allSetsDoor")
    }
}

/// Warm-tinted live trending topic pills for the pre-type Search screen (#14896).
struct SearchTrendingTopicsSection14896: View {
    let items: [TrendingQuery]
    let formatLabel: (String) -> String
    let onSelect: (TrendingQuery) -> Void

    @Environment(\.colorScheme) private var colorScheme
    @Environment(\.dynamicTypeSize) private var dynamicTypeSize

    var body: some View {
        FlowLayout(spacing: 8) {
            ForEach(items) { trend in
                let label = formatLabel(trend.query)
                let shape = RoundedRectangle(
                    cornerRadius: dynamicTypeSize.isAccessibilitySize ? 16 : 19,
                    style: .continuous
                )
                Button {
                    onSelect(trend)
                } label: {
                    HStack(spacing: 6) {
                        Image(systemName: "flame.fill")
                            .font(.system(size: 12, weight: .semibold))
                            .foregroundStyle(Color(red: 0.85, green: 0.36, blue: 0.10))
                        Text(label)
                            .font(.subheadline.weight(.medium))
                            .foregroundStyle(colorScheme == .dark ? Color.primary : DS.textPrimary)
                            .multilineTextAlignment(.leading)
                            .fixedSize(horizontal: false, vertical: true)
                    }
                    .padding(.horizontal, 13)
                    .padding(.vertical, 8)
                    .frame(minHeight: 36)
                    .background(
                        shape.fill(
                            Color.orange.opacity(colorScheme == .dark ? 0.16 : 0.09)
                        )
                    )
                    .overlay(
                        shape.stroke(
                            Color.orange.opacity(colorScheme == .dark ? 0.36 : 0.28),
                            lineWidth: 1
                        )
                    )
                    .contentShape(shape)
                }
                .buttonStyle(.plain)
                .accessibilityIdentifier("search14896.trendingChip.\(label)")
            }
        }
    }
}
