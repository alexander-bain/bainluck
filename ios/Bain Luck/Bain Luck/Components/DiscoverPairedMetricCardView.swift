import SwiftUI

#if canImport(UIKit)
import UIKit
public typealias PairedPlatformImage = UIImage
#elseif canImport(AppKit)
import AppKit
public typealias PairedPlatformImage = NSImage
#endif

// MARK: - Native Grouped Looks on iPhone (#12642 / #12577 / 168-A)
//
// Look 1: `paired_bars_top5_expandable` — Top 5 Dual Bars + 'Show all N' Expander
// Look 2: `podium_and_tiers` — 3-Spot Podium (#2 · #1 Elevated · #3) + Ballot Tiers

enum PairedArtSlotSize: Equatable {
    case xs
    case md
    case lg

    func dimensions(for kind: PairedArtKind) -> (width: CGFloat, height: CGFloat, cornerRadius: CGFloat, isCircle: Bool, initialsSize: CGFloat) {
        switch (kind, self) {
        case (.tmdbPoster, .lg):
            return (56, 80, 6, false, 14)
        case (.tmdbPoster, .md):
            return (40, 56, 6, false, 12)
        case (.tmdbPoster, .xs):
            return (24, 36, 4, false, 10)
        case (.tmdbHeadshot, .lg):
            return (48, 48, 24, true, 14)
        case (.tmdbHeadshot, .md):
            return (40, 40, 20, true, 12)
        case (.tmdbHeadshot, .xs):
            return (24, 24, 12, true, 10)
        case (.espnTeamLogo, .lg):
            return (40, 40, 20, true, 14)
        case (.espnTeamLogo, .md):
            return (32, 32, 16, true, 12)
        case (.espnTeamLogo, .xs):
            return (20, 20, 10, true, 10)
        }
    }
}

/// Renders a contender poster, headshot, or team logo after passing `#7461` (`resolveKidSafeVisualArt`),
/// with a deterministic 2-letter uppercase monogram tile in the exact same slot frame whenever art is
/// absent, blocked, or still loading.
struct PairedArtThumbnailView: View {
    let entry: PairedSubjectEntry
    let size: PairedArtSlotSize
    var preloadedImages: [String: PairedPlatformImage] = [:]
    var showsPlaceholderMonogram: Bool = true
    var reservesSlotWidthWhenMissing: Bool = false
    var fallbackArtKind: PairedArtKind = .tmdbPoster
    @Environment(\.colorScheme) private var colorScheme

    private var trackBgColor: Color {
        colorScheme == .dark ? Color.white.opacity(0.08) : DS.trackBg
    }

    private var borderColor: Color {
        colorScheme == .dark ? Color.white.opacity(0.14) : DS.border
    }

    private var secondaryInk: Color {
        colorScheme == .dark ? Color(white: 0.72) : DS.textSecondaryReadable
    }

    private var kind: PairedArtKind {
        entry.art?.kind ?? fallbackArtKind
    }

    private var spec: (width: CGFloat, height: CGFloat, cornerRadius: CGFloat, isCircle: Bool, initialsSize: CGFloat) {
        size.dimensions(for: kind)
    }

    private var subjectKindForInitials: String? {
        switch kind {
        case .espnTeamLogo:
            return "team"
        case .tmdbHeadshot:
            return "person"
        case .tmdbPoster:
            return nil
        }
    }

    @ViewBuilder
    var body: some View {
        let safeURL = PairedMetricPresentation.resolveKidSafeVisualArt(entry)
        if safeURL == nil && !showsPlaceholderMonogram {
            if reservesSlotWidthWhenMissing {
                // Ruling 387: A — Where a sibling row has a picture, draw initials
                // inside a matching circle instead of leaving an empty slot.
                KitInitialsCircle366B(
                    name: entry.subject,
                    subjectKind: subjectKindForInitials,
                    box: CGSize(width: spec.width, height: spec.height)
                )
            } else {
                EmptyView()
            }
        } else {
            Group {
                if let safeURL, let preloaded = preloadedImages[safeURL.absoluteString] {
                    renderedImage(platformImage(preloaded))
                } else if let safeURL {
                    AsyncImage(url: safeURL) { phase in
                        switch phase {
                        case .success(let image):
                            renderedImage(image)
                        default:
                            if showsPlaceholderMonogram {
                                monogramTile
                            } else {
                                KitInitialsCircle366B(
                                    name: entry.subject,
                                    subjectKind: subjectKindForInitials,
                                    box: CGSize(width: spec.width, height: spec.height)
                                )
                            }
                        }
                    }
                } else {
                    monogramTile
                }
            }
            .frame(width: spec.width, height: spec.height)
            .background {
                if safeURL != nil {
                    GeometryReader { geo in
                        Color.clear.preference(
                            key: MachineryRenderedPictureFramesKey12288.self,
                            value: [geo.frame(in: .named("machineryPageRoot12288"))]
                        )
                    }
                }
            }
            .accessibilityHidden(true)
        }
    }

    private var emptyLoadingFrame: some View {
        Group {
            if spec.isCircle {
                Circle()
                    .fill(trackBgColor)
                    .frame(width: spec.width, height: spec.height)
                    .overlay(Circle().stroke(borderColor, lineWidth: 1))
            } else {
                RoundedRectangle(cornerRadius: spec.cornerRadius)
                    .fill(trackBgColor)
                    .frame(width: spec.width, height: spec.height)
                    .overlay(RoundedRectangle(cornerRadius: spec.cornerRadius).stroke(borderColor, lineWidth: 1))
            }
        }
    }

    @ViewBuilder
    private func renderedImage(_ image: Image) -> some View {
        if kind == .espnTeamLogo {
            image
                .resizable()
                .scaledToFit()
                .padding(2)
                .frame(width: spec.width, height: spec.height)
                .background(trackBgColor)
                .clipShape(Circle())
                .overlay(Circle().stroke(borderColor, lineWidth: 1))
        } else if spec.isCircle {
            image
                .resizable()
                .scaledToFill()
                .frame(width: spec.width, height: spec.height)
                .background(trackBgColor)
                .clipShape(Circle())
                .overlay(Circle().stroke(borderColor, lineWidth: 1))
        } else {
            image
                .resizable()
                .scaledToFill()
                .frame(width: spec.width, height: spec.height)
                .background(trackBgColor)
                .clipShape(RoundedRectangle(cornerRadius: spec.cornerRadius))
                .overlay(RoundedRectangle(cornerRadius: spec.cornerRadius).stroke(borderColor, lineWidth: 1))
        }
    }

    private var monogramTile: some View {
        let text = Text(PairedMetricPresentation.initials(for: entry.subject))
            .font(.system(size: spec.initialsSize, weight: .bold))
            .foregroundStyle(secondaryInk)
            .lineLimit(1)
            .minimumScaleFactor(0.75)

        return Group {
            if spec.isCircle {
                ZStack {
                    Circle().fill(trackBgColor)
                    text
                }
                .frame(width: spec.width, height: spec.height)
                .overlay(Circle().stroke(borderColor, lineWidth: 1))
            } else {
                ZStack {
                    RoundedRectangle(cornerRadius: spec.cornerRadius).fill(trackBgColor)
                    text
                }
                .frame(width: spec.width, height: spec.height)
                .overlay(RoundedRectangle(cornerRadius: spec.cornerRadius).stroke(borderColor, lineWidth: 1))
            }
        }
    }

    private func platformImage(_ img: PairedPlatformImage) -> Image {
        #if canImport(UIKit)
        return Image(uiImage: img)
        #elseif canImport(AppKit)
        return Image(nsImage: img)
        #endif
    }
}

// TMDB attribution footer removed from cards and set pages per #13644 (moved exclusively to AboutView + /picture-credits).

/// Subtle proportional bar-chart fill behind a percentage number box (`94%` almost full,
/// `36%` about a third full) across both winning grouped-card looks (`#12675` / `#12642`).
struct PairedQuietNumberBox<Label: View>: View {
    let fraction: Double
    let isPrimaryStage: Bool
    var trackColor: Color? = nil
    var fixedWidth: CGFloat? = nil
    var expandToFillWidth: Bool = false
    var contentAlignment: Alignment = .center
    var cornerRadius: CGFloat = 5
    var horizontalPadding: CGFloat = 6
    var verticalPadding: CGFloat = 3
    @ViewBuilder let label: () -> Label

    @Environment(\.dynamicTypeSize) private var dynamicTypeSize
    @Environment(\.colorScheme) private var colorScheme

    private var clampedFraction: CGFloat {
        CGFloat(min(1.0, max(0.0, fraction)))
    }

    private var resolvedTrackColor: Color {
        if let trackColor { return trackColor }
        return colorScheme == .dark ? Color.white.opacity(0.08) : DS.trackBg
    }

    private var borderColor: Color {
        colorScheme == .dark ? Color.white.opacity(0.14) : DS.border
    }

    private var fillTint: Color {
        if isPrimaryStage {
            return DS.emerald.opacity(colorScheme == .dark ? 0.28 : 0.20)
        }
        return colorScheme == .dark ? Color.white.opacity(0.14) : DS.textSecondary.opacity(0.16)
    }

    var body: some View {
        let resolvedWidth: CGFloat? = (dynamicTypeSize >= .xLarge) ? nil : fixedWidth
        label()
            .fixedSize(horizontal: !expandToFillWidth, vertical: false)
            .padding(.horizontal, horizontalPadding)
            .padding(.vertical, verticalPadding)
            .frame(
                minWidth: resolvedWidth,
                maxWidth: expandToFillWidth ? .infinity : nil,
                alignment: contentAlignment
            )
            .background {
                GeometryReader { geo in
                    ZStack(alignment: .leading) {
                        resolvedTrackColor
                        if clampedFraction > 0 {
                            Rectangle()
                                .fill(fillTint)
                                .frame(width: max(2, geo.size.width * clampedFraction))
                        }
                    }
                }
            }
            .clipShape(RoundedRectangle(cornerRadius: cornerRadius, style: .continuous))
            .overlay(
                RoundedRectangle(cornerRadius: cornerRadius, style: .continuous)
                    .stroke(borderColor, lineWidth: 1)
            )
    }
}

/// Entry view rendering either Look 1 (`paired_bars_top5_expandable`) or Look 2 (`podium_and_tiers`).
struct DiscoverPairedMetricCardView: View {
    let metricSet: PairedMetricSet
    let form: PairedVisualFormId
    var initialExpanded: Bool = false
    var collapsedCount: Int = 5
    var showsPlaceholderMonogram: Bool = true
    var showsCardHeader: Bool = true
    var currentMarketId: Int? = nil
    var allowsRouteLinks: Bool = false
    var isOscarsCollectionSurface: Bool = false
    var preloadedImages: [String: PairedPlatformImage] = [:]
    var containerDestination: (slug: String, name: String)? = nil
    var onOpenMarket: ((Int) -> Void)? = nil
    var onOpenCollection: ((String, String) -> Void)? = nil

    @State private var expanded: Bool
    @Environment(\.dynamicTypeSize) private var dynamicTypeSize
    @Environment(\.colorScheme) private var colorScheme
    @Environment(\.discoverCardLikeAction420D) private var likeAction
    @Environment(\.accessibilityReduceMotion) private var accessibilityReduceMotion

    @ScaledMetric(relativeTo: .caption2) private var badgeSize: CGFloat = 10
    @ScaledMetric(relativeTo: .caption2) private var kickerSize: CGFloat = 11
    @ScaledMetric(relativeTo: .caption) private var detailSize: CGFloat = 12
    @ScaledMetric(relativeTo: .subheadline) private var subjectSize: CGFloat = 14
    @ScaledMetric(relativeTo: .callout) private var podiumValueSize: CGFloat = 16
    @ScaledMetric(relativeTo: .headline) private var titleSize: CGFloat = 17

    private var cardBgColor: Color {
        colorScheme == .dark ? Color(red: 0.11, green: 0.11, blue: 0.12) : DS.cardBg
    }

    private var trackBgColor: Color {
        colorScheme == .dark ? Color.white.opacity(0.08) : DS.trackBg
    }

    private var borderColor: Color {
        colorScheme == .dark ? Color.white.opacity(0.12) : DS.border
    }

    private var primaryInk: Color {
        colorScheme == .dark ? Color.white : DS.textPrimary
    }

    private var secondaryInk: Color {
        colorScheme == .dark ? Color(white: 0.72) : DS.textSecondaryReadable
    }

    private var mutedInk: Color {
        colorScheme == .dark ? Color(white: 0.65) : DS.textSecondary
    }

    private var stage1BarColor: Color {
        colorScheme == .dark ? Color(white: 0.62) : DS.textSecondary
    }

    /// #14411 — footer links and stage-2 callouts need >= 4.5:1 on Light cards (`DS.greenReadable`, 5.49:1)
    /// while preserving `DS.emerald` (6.79:1+) on Dark cards.
    static func readableGreenInk(for colorScheme: ColorScheme) -> Color {
        colorScheme == .dark ? DS.emerald : DS.greenReadable
    }

    private var greenReadableInk: Color {
        Self.readableGreenInk(for: colorScheme)
    }

    init(
        set: PairedMetricSet,
        form: PairedVisualFormId? = nil,
        initialExpanded: Bool = false,
        collapsedCount: Int = 5,
        showsPlaceholderMonogram: Bool = true,
        showsCardHeader: Bool = true,
        currentMarketId: Int? = nil,
        allowsRouteLinks: Bool = false,
        isOscarsCollectionSurface: Bool = false,
        preloadedImages: [String: PairedPlatformImage] = [:],
        containerDestination: (slug: String, name: String)? = nil,
        onOpenMarket: ((Int) -> Void)? = nil,
        onOpenCollection: ((String, String) -> Void)? = nil
    ) {
        self.metricSet = set
        self.form = form ?? PairedMetricPresentation.resolvedForm(for: set)
        self.initialExpanded = initialExpanded
        self.collapsedCount = max(1, collapsedCount)
        self.showsPlaceholderMonogram = showsPlaceholderMonogram
        self.showsCardHeader = showsCardHeader
        self.currentMarketId = currentMarketId
        self.allowsRouteLinks = allowsRouteLinks
        self.isOscarsCollectionSurface = isOscarsCollectionSurface
        self.preloadedImages = preloadedImages
        self.containerDestination = containerDestination
        self.onOpenMarket = onOpenMarket
        self.onOpenCollection = onOpenCollection
        self._expanded = State(initialValue: initialExpanded)
    }

    private var effectiveBadgeSize: CGFloat { min(badgeSize, 16) }
    private var effectiveKickerSize: CGFloat { min(kickerSize, 17) }
    private var effectiveDetailSize: CGFloat { min(detailSize, 20) }
    private var effectiveSubjectSize: CGFloat { min(subjectSize, 24) }
    private var effectivePodiumValueSize: CGFloat { min(podiumValueSize, 26) }
    private var effectiveTitleSize: CGFloat { min(titleSize, 28) }

    private var effectiveForm: PairedVisualFormId {
        if form == .podiumAndTiers && metricSet.entries.count < 3 {
            return .pairedBarsTop5Expandable
        }
        return form
    }

    private var sortedEntries: [PairedSubjectEntry] {
        PairedMetricPresentation.sortPairedEntries(metricSet.entries)
    }

    private var cleanSubtitle: String {
        PairedMetricPresentation.formatCardFaceSubtitle(metricSet.subtitle)
    }

    private var listArtKind: PairedArtKind {
        sortedEntries.first(where: { PairedMetricPresentation.resolveKidSafeVisualArt($0) != nil })?.art?.kind ?? .tmdbPoster
    }

    var resolvedContainerDestination: (slug: String, name: String)? {
        if let containerDestination {
            return containerDestination
        }
        if metricSet.setId.hasPrefix("oscars-"), !isOscarsCollectionSurface {
            return ("oscars-2027", "Oscars 2027")
        }
        return nil
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            if showsCardHeader {
                headerBlock
            }

            switch effectiveForm {
            case .pairedBarsTop5Expandable:
                pairedBarsBody
            case .podiumAndTiers:
                podiumAndTiersBody
            }

            footerBlock

            if let likeAction {
                DiscoverCardActionBar420D(
                    actions: likeAction,
                    topDivider: true,
                    horizontalPadding: 0,
                    verticalPadding: 8
                )
            }
        }
        .padding(16)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(cardBgColor)
        .clipShape(RoundedRectangle(cornerRadius: 12))
        .overlay(RoundedRectangle(cornerRadius: 12).stroke(borderColor, lineWidth: 1))
        .shadow(color: .black.opacity(colorScheme == .dark ? 0.22 : 0.04), radius: 6, x: 0, y: 2)
        .contentShape(RoundedRectangle(cornerRadius: 12))
        .onTapGesture {
            if let dest = resolvedContainerDestination, let onOpenCollection {
                onOpenCollection(dest.slug, dest.name)
            }
        }
        .accessibilityElement(children: .contain)
        .accessibilityIdentifier("discover.pairedMetric.\(effectiveForm.rawValue).\(metricSet.setId)")
    }

    // MARK: - Shared Header & Footer

    private var headerBlock: some View {
        let kickerText = metricSet.kicker.uppercased()
        let stageHeaderText = "\(metricSet.stage1Label) · \(metricSet.stage2Label)".uppercased()
        return VStack(alignment: .leading, spacing: 0) {
            ViewThatFits(in: .horizontal) {
                HStack(alignment: .firstTextBaseline, spacing: 8) {
                    Text(kickerText)
                        .font(.system(size: effectiveKickerSize, weight: .semibold))
                        .tracking(0.4)
                        .foregroundStyle(secondaryInk)
                        .lineLimit(1)
                        .fixedSize(horizontal: true, vertical: false)
                    Spacer(minLength: 8)
                    Text(stageHeaderText)
                        .font(.system(size: effectiveKickerSize, weight: .semibold))
                        .tracking(0.4)
                        .foregroundStyle(secondaryInk)
                        .lineLimit(1)
                        .fixedSize(horizontal: true, vertical: false)
                }

                VStack(alignment: .leading, spacing: 2) {
                    Text(kickerText)
                        .font(.system(size: effectiveKickerSize, weight: .semibold))
                        .tracking(0.4)
                        .foregroundStyle(secondaryInk)
                        .fixedSize(horizontal: false, vertical: true)
                    Text(stageHeaderText)
                        .font(.system(size: effectiveKickerSize, weight: .semibold))
                        .tracking(0.4)
                        .foregroundStyle(secondaryInk)
                        .fixedSize(horizontal: false, vertical: true)
                }
            }

            Text(metricSet.title)
                .font(.system(size: effectiveTitleSize, weight: .semibold))
                .lineSpacing(2)
                .foregroundStyle(primaryInk)
                .fixedSize(horizontal: false, vertical: true)
                .padding(.top, 4)

            if !cleanSubtitle.isEmpty {
                Text(cleanSubtitle)
                    .font(.system(size: effectiveDetailSize, weight: .regular))
                    .foregroundStyle(mutedInk)
                    .fixedSize(horizontal: false, vertical: true)
                    .padding(.top, 2)
            }
        }
    }

    private var isNominationAwardSet: Bool {
        metricSet.setId.hasPrefix("oscars-") || metricSet.stage1Label.lowercased().contains("nominat")
    }

    private var hasInteractiveFooterLinks: Bool {
        onOpenMarket != nil || onOpenCollection != nil || allowsRouteLinks
    }

    @ViewBuilder
    private func marketFooterLink(marketId: Int, title: String, identifier: String, wraps: Bool = false) -> some View {
        let label = Text(title)
            .font(.system(size: effectiveKickerSize, weight: .semibold))
            .foregroundStyle(greenReadableInk)
            .multilineTextAlignment(.leading)
            .fixedSize(horizontal: !wraps, vertical: wraps)
        if let onOpenMarket {
            Button {
                onOpenMarket(marketId)
            } label: {
                label.contentShape(Rectangle())
            }
            .buttonStyle(.plain)
            .accessibilityIdentifier(identifier)
        } else if allowsRouteLinks {
            NavigationLink(value: Route.futuresDetail(id: marketId)) {
                label.contentShape(Rectangle())
            }
            .buttonStyle(.plain)
            .accessibilityIdentifier(identifier)
        }
    }

    @ViewBuilder
    private func collectionFooterLink(dest: (slug: String, name: String), wraps: Bool = false) -> some View {
        let isOscars = metricSet.setId.hasPrefix("oscars-") || dest.slug == "oscars-2027"
        let title = isOscars ? "All Oscars categories ›" : "View the \(dest.name) collection ›"
        let identifier = isOscars ? "discover.pairedMetric.allOscarsCategories" : "discover.pairedMetric.collectionLink"
        let label = Text(title)
            .font(.system(size: effectiveKickerSize, weight: .semibold))
            .foregroundStyle(greenReadableInk)
            .multilineTextAlignment(.leading)
            .fixedSize(horizontal: !wraps, vertical: wraps)
        if let onOpenCollection {
            Button {
                onOpenCollection(dest.slug, dest.name)
            } label: {
                label.contentShape(Rectangle())
            }
            .buttonStyle(.plain)
            .accessibilityIdentifier(identifier)
        } else if allowsRouteLinks {
            NavigationLink(value: Route.containerHub(slug: dest.slug, name: dest.name)) {
                label.contentShape(Rectangle())
            }
            .buttonStyle(.plain)
            .accessibilityIdentifier(identifier)
        }
    }

    @ViewBuilder
    private var traceableMarketLinksRow: some View {
        let s2Id = metricSet.primaryStage2MarketId.flatMap { $0 != currentMarketId ? $0 : nil }
        let s1Id = metricSet.primaryStage1MarketId.flatMap { $0 != currentMarketId ? $0 : nil }
        let footerCollectionDest: (slug: String, name: String)? = {
            guard !isOscarsCollectionSurface, onOpenCollection != nil || allowsRouteLinks else { return nil }
            return resolvedContainerDestination
        }()
        if hasInteractiveFooterLinks && (s2Id != nil || s1Id != nil || footerCollectionDest != nil) {
            ViewThatFits(in: .horizontal) {
                HStack(spacing: 12) {
                    if let s2Id {
                        marketFooterLink(
                            marketId: s2Id,
                            title: "\(metricSet.stage2Label) market ›",
                            identifier: "discover.pairedMetric.stage2MarketLink"
                        )
                    }
                    if let s1Id {
                        marketFooterLink(
                            marketId: s1Id,
                            title: "\(metricSet.stage1Label) market ›",
                            identifier: "discover.pairedMetric.stage1MarketLink"
                        )
                    }
                    if let footerCollectionDest {
                        collectionFooterLink(dest: footerCollectionDest)
                    }
                    Spacer(minLength: 0)
                }

                VStack(alignment: .leading, spacing: 6) {
                    if let s2Id {
                        marketFooterLink(
                            marketId: s2Id,
                            title: "\(metricSet.stage2Label) market ›",
                            identifier: "discover.pairedMetric.stage2MarketLink",
                            wraps: true
                        )
                    }
                    if let s1Id {
                        marketFooterLink(
                            marketId: s1Id,
                            title: "\(metricSet.stage1Label) market ›",
                            identifier: "discover.pairedMetric.stage1MarketLink",
                            wraps: true
                        )
                    }
                    if let footerCollectionDest {
                        collectionFooterLink(dest: footerCollectionDest, wraps: true)
                    }
                }
            }
        }
    }

    private var footerBlock: some View {
        let showsOrderingFooter = !PairedMetricPresentation.subtitleStatesOrdering(cleanSubtitle)
        let s2Id = metricSet.primaryStage2MarketId.flatMap { $0 != currentMarketId ? $0 : nil }
        let s1Id = metricSet.primaryStage1MarketId.flatMap { $0 != currentMarketId ? $0 : nil }
        let showsCollectionFooter = !isOscarsCollectionSurface
            && resolvedContainerDestination != nil
            && (onOpenCollection != nil || allowsRouteLinks)
        let showsLinks = hasInteractiveFooterLinks && (s2Id != nil || s1Id != nil || showsCollectionFooter)
        return Group {
            if showsOrderingFooter || showsLinks {
                VStack(alignment: .leading, spacing: 6) {
                    Rectangle()
                        .fill(borderColor)
                        .frame(height: 1)
                        .padding(.bottom, 2)

                    if isNominationAwardSet && showsOrderingFooter {
                        Text("Several contenders are nominated; one wins.")
                            .font(.system(size: effectiveKickerSize, weight: .regular))
                            .foregroundStyle(secondaryInk)
                            .fixedSize(horizontal: false, vertical: true)
                    } else if showsOrderingFooter {
                        Text("Sorted by \(metricSet.stage2Label.lowercased()) %, ties broken by \(metricSet.stage1Label.lowercased()) %")
                            .font(.system(size: effectiveKickerSize, weight: .regular))
                            .foregroundStyle(secondaryInk)
                            .fixedSize(horizontal: false, vertical: true)
                    }

                    traceableMarketLinksRow
                }
                .padding(.top, 12)
            }
        }
    }

    // MARK: - Look 1: `paired_bars_top5_expandable`

    private var anyStage1Settled: Bool {
        metricSet.stage1Settled || metricSet.entries.contains { $0.stage1SettledState != nil }
    }

    private var stageLabelWidth: CGFloat {
        let maxChars = max(metricSet.stage1Label.count, metricSet.stage2Label.count)
        let base: CGFloat = maxChars > 10 ? 86 : 76
        let scale = max(1.0, min(effectiveDetailSize / 12.0, 1.3))
        return (base * scale).rounded()
    }

    private var stage1LegendItem: some View {
        HStack(spacing: 6) {
            RoundedRectangle(cornerRadius: 2.5)
                .fill(stage1BarColor)
                .frame(width: 10, height: 10)
            Text(anyStage1Settled ? "\(metricSet.stage1Label) (✓ / ✗ settled)" : "\(metricSet.stage1Label) %")
                .font(.system(size: effectiveDetailSize, weight: .medium))
                .foregroundStyle(primaryInk)
                .fixedSize(horizontal: false, vertical: true)
        }
    }

    private var stage2LegendItem: some View {
        HStack(spacing: 6) {
            RoundedRectangle(cornerRadius: 2.5)
                .fill(DS.emerald)
                .frame(width: 10, height: 10)
            Text("\(metricSet.stage2Label) %")
                .font(.system(size: effectiveDetailSize, weight: .medium))
                .foregroundStyle(primaryInk)
                .fixedSize(horizontal: false, vertical: true)
        }
    }

    private var pairedBarsBody: some View {
        let visible = expanded ? sortedEntries : Array(sortedEntries.prefix(collapsedCount))
        let listHasAnyArt = visible.contains { PairedMetricPresentation.resolveKidSafeVisualArt($0) != nil }
        return VStack(alignment: .leading, spacing: 0) {
            // Legend strip
            ViewThatFits(in: .horizontal) {
                HStack(spacing: 16) {
                    stage1LegendItem.fixedSize(horizontal: true, vertical: false)
                    stage2LegendItem.fixedSize(horizontal: true, vertical: false)
                    Spacer(minLength: 0)
                }

                VStack(alignment: .leading, spacing: 4) {
                    stage1LegendItem
                    stage2LegendItem
                }
                .frame(maxWidth: .infinity, alignment: .leading)
            }
            .padding(.top, showsCardHeader ? 12 : 0)
            .padding(.bottom, 8)
            .overlay(alignment: .bottom) {
                Rectangle().fill(borderColor).frame(height: 1)
            }

            // Contender rows
            ForEach(Array(visible.enumerated()), id: \.element.id) { idx, entry in
                dualBarRow(entry: entry, reservesArtSlotWidth: listHasAnyArt)
                    .padding(.vertical, 10)
                if idx < visible.count - 1 {
                    Rectangle().fill(borderColor).frame(height: 1)
                }
            }

            // Expander button
            if let copy = PairedMetricPresentation.expanderCopy(
                sortedEntries: sortedEntries,
                set: metricSet,
                expanded: expanded,
                collapsedCount: collapsedCount
            ) {
                Button {
                    ReduceMotionSupport.withMotion(.easeInOut(duration: 0.2), reduceMotion: accessibilityReduceMotion) {
                        expanded.toggle()
                    }
                } label: {
                    VStack(alignment: .leading, spacing: 2) {
                        Text(copy.primary)
                            .font(.system(size: effectiveDetailSize, weight: .semibold))
                            .foregroundStyle(primaryInk)
                            .fixedSize(horizontal: false, vertical: true)
                        if let notice = copy.unpricedNotice {
                            Text(notice)
                                .font(.system(size: effectiveDetailSize, weight: .regular))
                                .foregroundStyle(secondaryInk)
                                .fixedSize(horizontal: false, vertical: true)
                        }
                    }
                    .frame(maxWidth: .infinity, minHeight: 44, alignment: .leading)
                    .padding(.horizontal, 12)
                    .padding(.vertical, 8)
                    .background(trackBgColor)
                    .clipShape(RoundedRectangle(cornerRadius: 8))
                    .overlay(RoundedRectangle(cornerRadius: 8).stroke(borderColor, lineWidth: 1))
                    .contentShape(Rectangle())
                }
                .buttonStyle(.plain)
                .fixedSize(horizontal: false, vertical: true)
                .padding(.top, 10)
                .accessibilityIdentifier("discover.pairedMetric.expander")
            }
        }
    }

    @ViewBuilder
    private func dualBarRow(entry: PairedSubjectEntry, reservesArtSlotWidth: Bool) -> some View {
        let s1 = PairedMetricPresentation.formatStage1Display(entry: entry, set: metricSet)
        let s2 = PairedMetricPresentation.formatStage2Display(entry: entry, set: metricSet)
        let rowContent: some View = Group {
            if dynamicTypeSize >= .xLarge {
                VStack(alignment: .leading, spacing: 8) {
                    HStack(alignment: .top, spacing: 10) {
                        PairedArtThumbnailView(
                            entry: entry,
                            size: .md,
                            preloadedImages: preloadedImages,
                            showsPlaceholderMonogram: showsPlaceholderMonogram,
                            reservesSlotWidthWhenMissing: reservesArtSlotWidth,
                            fallbackArtKind: listArtKind
                        )
                        VStack(alignment: .leading, spacing: 2) {
                            Text(entry.subject)
                                .font(.system(size: effectiveSubjectSize, weight: .semibold))
                                .foregroundStyle(primaryInk)
                                .fixedSize(horizontal: false, vertical: true)

                            if !entry.detail.isEmpty {
                                Text(entry.detail)
                                    .font(.system(size: effectiveDetailSize, weight: .regular))
                                    .foregroundStyle(secondaryInk)
                                    .fixedSize(horizontal: false, vertical: true)
                            }
                        }
                        .frame(maxWidth: .infinity, alignment: .leading)
                    }

                    VStack(alignment: .leading, spacing: 8) {
                        stage1BarLine(entry: entry, s1: s1)
                        stage2BarLine(entry: entry, s2: s2)
                    }
                }
                .frame(maxWidth: .infinity, alignment: .leading)
            } else {
                HStack(alignment: .center, spacing: 12) {
                    PairedArtThumbnailView(
                        entry: entry,
                        size: .md,
                        preloadedImages: preloadedImages,
                        showsPlaceholderMonogram: showsPlaceholderMonogram,
                        reservesSlotWidthWhenMissing: reservesArtSlotWidth,
                        fallbackArtKind: listArtKind
                    )

                    VStack(alignment: .leading, spacing: 0) {
                        Text(entry.subject)
                            .font(.system(size: effectiveSubjectSize, weight: .semibold))
                            .foregroundStyle(primaryInk)
                            .lineLimit(showsPlaceholderMonogram ? 2 : nil)
                            .fixedSize(horizontal: false, vertical: true)

                        if !entry.detail.isEmpty {
                            Text(entry.detail)
                                .font(.system(size: effectiveDetailSize, weight: .regular))
                                .foregroundStyle(secondaryInk)
                                .lineLimit(showsPlaceholderMonogram ? 2 : nil)
                                .fixedSize(horizontal: false, vertical: true)
                        }

                        VStack(alignment: .leading, spacing: 6) {
                            stage1BarLine(entry: entry, s1: s1)
                            stage2BarLine(entry: entry, s2: s2)
                        }
                        .padding(.top, 6)
                    }
                    .frame(maxWidth: .infinity, alignment: .leading)
                }
            }
        }

        let targetMarketId = entry.stage2Probability != nil ? entry.stage2MarketId : entry.stage1MarketId
        if let onOpenMarket {
            Button {
                if targetMarketId > 0 {
                    onOpenMarket(targetMarketId)
                }
            } label: {
                rowContent.contentShape(Rectangle())
            }
            .buttonStyle(.plain)
        } else if allowsRouteLinks, targetMarketId > 0, targetMarketId != currentMarketId {
            NavigationLink(value: Route.futuresDetail(id: targetMarketId)) {
                rowContent.contentShape(Rectangle())
            }
            .buttonStyle(.plain)
        } else {
            rowContent
        }
    }

    @ViewBuilder
    private func stage1SourceMarkButton(for entry: PairedSubjectEntry) -> some View {
        let ctx = PairedMetricPresentation.sourceSheetContext(for: entry, in: metricSet, stage: .stage1)
        if let mark = SourceMarkButton(
            ctx.mark,
            number: ctx.number,
            renderedPercent: ctx.renderedPercent,
            subject: ctx.subject,
            subtitle: ctx.subtitle,
            numberSize: effectiveDetailSize,
            compactRow: true
        ) {
            mark
        }
    }

    @ViewBuilder
    private func stage2SourceMarkButton(for entry: PairedSubjectEntry, numberSize: CGFloat? = nil) -> some View {
        let ctx = PairedMetricPresentation.sourceSheetContext(for: entry, in: metricSet, stage: .stage2)
        if let mark = SourceMarkButton(
            ctx.mark,
            number: ctx.number,
            renderedPercent: ctx.renderedPercent,
            subject: ctx.subject,
            subtitle: ctx.subtitle,
            numberSize: numberSize ?? effectiveSubjectSize,
            compactRow: true
        ) {
            mark
        }
    }

    @ViewBuilder
    private func stage1Badge(entry: PairedSubjectEntry, s1: FormattedPairedStageDisplay, wraps: Bool = false) -> some View {
        switch s1.kind {
        case .percent:
            HStack(spacing: 3) {
                PairedQuietNumberBox(
                    fraction: PairedMetricPresentation.quietFillFraction(for: s1) ?? 0,
                    isPrimaryStage: false,
                    trackColor: trackBgColor,
                    fixedWidth: 48,
                    contentAlignment: .trailing,
                    horizontalPadding: 6,
                    verticalPadding: 2.5
                ) {
                    Text(s1.label)
                        .font(.system(size: effectiveDetailSize, weight: .semibold).monospacedDigit())
                        .foregroundStyle(primaryInk)
                        .lineLimit(1)
                        .accessibilityLabel(spokenProbabilityText(s1.label))
                }
                .fixedSize(horizontal: true, vertical: false)
                stage1SourceMarkButton(for: entry)
            }
        case .tick:
            HStack(spacing: 3) {
                Text(s1.label)
                    .font(.system(size: effectiveDetailSize, weight: .semibold))
                    .foregroundStyle(greenReadableInk)
                    .padding(.horizontal, 8)
                    .padding(.vertical, 2)
                    .background(trackBgColor)
                    .clipShape(RoundedRectangle(cornerRadius: 4))
                    .fixedSize(horizontal: !wraps, vertical: wraps)
                stage1SourceMarkButton(for: entry)
            }
        case .cross:
            HStack(spacing: 4) {
                Text(s1.label)
                    .font(.system(size: effectiveDetailSize, weight: .medium))
                    .strikethrough()
                    .foregroundStyle(secondaryInk)
                    .padding(.horizontal, 8)
                    .padding(.vertical, 2)
                    .background(trackBgColor)
                    .clipShape(RoundedRectangle(cornerRadius: 4))
                    .fixedSize(horizontal: !wraps, vertical: wraps)
                if let sublabel = s1.sublabel {
                    Text(sublabel)
                        .font(.system(size: effectiveDetailSize, weight: .regular).monospacedDigit())
                        .foregroundStyle(secondaryInk)
                        .fixedSize(horizontal: !wraps, vertical: wraps)
                }
                stage1SourceMarkButton(for: entry)
            }
            .fixedSize(horizontal: !wraps, vertical: wraps)
        case .missing:
            Text(s1.label)
                .font(.system(size: effectiveDetailSize, weight: .medium))
                .foregroundStyle(secondaryInk)
                .padding(.horizontal, 8)
                .padding(.vertical, 2)
                .background(trackBgColor)
                .clipShape(RoundedRectangle(cornerRadius: 4))
                .overlay(RoundedRectangle(cornerRadius: 4).stroke(borderColor, lineWidth: 1))
                .fixedSize(horizontal: !wraps, vertical: wraps)
        }
    }

    @ViewBuilder
    private func stage1BarLine(entry: PairedSubjectEntry, s1: FormattedPairedStageDisplay) -> some View {
        if dynamicTypeSize >= .xLarge {
            VStack(alignment: .leading, spacing: 4) {
                ViewThatFits(in: .horizontal) {
                    HStack(alignment: .firstTextBaseline, spacing: 8) {
                        Text(metricSet.stage1Label)
                            .font(.system(size: effectiveDetailSize, weight: .regular))
                            .foregroundStyle(mutedInk)
                            .fixedSize(horizontal: true, vertical: false)
                        Spacer(minLength: 6)
                        stage1Badge(entry: entry, s1: s1)
                    }

                    VStack(alignment: .leading, spacing: 4) {
                        Text(metricSet.stage1Label)
                            .font(.system(size: effectiveDetailSize, weight: .regular))
                            .foregroundStyle(mutedInk)
                            .fixedSize(horizontal: false, vertical: true)
                        stage1Badge(entry: entry, s1: s1, wraps: true)
                    }
                }
                if s1.kind == .percent {
                    let pct = CGFloat(s1.percent ?? 1)
                    GeometryReader { geo in
                        ZStack(alignment: .leading) {
                            Capsule().fill(trackBgColor)
                            Capsule()
                                .fill(stage1BarColor)
                                .frame(width: max(geo.size.width * 0.04, geo.size.width * min(pct / 100.0, 1.0)))
                        }
                    }
                    .frame(height: 9)
                    .accessibilityHidden(true)
                }
            }
        } else {
            HStack(alignment: .center, spacing: 6) {
                Text(metricSet.stage1Label)
                    .font(.system(size: effectiveDetailSize, weight: .regular))
                    .foregroundStyle(mutedInk)
                    .frame(width: stageLabelWidth, alignment: .leading)
                    .lineLimit(1)
                    .minimumScaleFactor(0.85)

                switch s1.kind {
                case .percent:
                    let pct = CGFloat(s1.percent ?? 1)
                    GeometryReader { geo in
                        ZStack(alignment: .leading) {
                            Capsule().fill(trackBgColor)
                            Capsule()
                                .fill(stage1BarColor)
                                .frame(width: max(geo.size.width * 0.04, geo.size.width * min(pct / 100.0, 1.0)))
                        }
                    }
                    .frame(height: 8)
                    .accessibilityHidden(true)

                    HStack(spacing: 3) {
                        PairedQuietNumberBox(
                            fraction: PairedMetricPresentation.quietFillFraction(for: s1) ?? 0,
                            isPrimaryStage: false,
                            trackColor: trackBgColor,
                            fixedWidth: 48,
                            contentAlignment: .trailing,
                            horizontalPadding: 6,
                            verticalPadding: 2.5
                        ) {
                            Text(s1.label)
                                .font(.system(size: effectiveDetailSize, weight: .semibold).monospacedDigit())
                                .foregroundStyle(primaryInk)
                                .lineLimit(1)
                                .accessibilityLabel(spokenProbabilityText(s1.label))
                        }
                        stage1SourceMarkButton(for: entry)
                    }

                case .tick:
                    Text(s1.label)
                        .font(.system(size: effectiveDetailSize, weight: .semibold))
                        .foregroundStyle(greenReadableInk)
                        .padding(.horizontal, 8)
                        .padding(.vertical, 2)
                        .background(trackBgColor)
                        .clipShape(RoundedRectangle(cornerRadius: 4))
                    stage1SourceMarkButton(for: entry)
                    Spacer(minLength: 0)

                case .cross:
                    Text(s1.label)
                        .font(.system(size: effectiveDetailSize, weight: .medium))
                        .strikethrough()
                        .foregroundStyle(secondaryInk)
                        .padding(.horizontal, 8)
                        .padding(.vertical, 2)
                        .background(trackBgColor)
                        .clipShape(RoundedRectangle(cornerRadius: 4))
                    Spacer(minLength: 4)
                    if let sublabel = s1.sublabel {
                        Text(sublabel)
                            .font(.system(size: effectiveDetailSize, weight: .regular).monospacedDigit())
                            .foregroundStyle(secondaryInk)
                    }
                    stage1SourceMarkButton(for: entry)

                case .missing:
                    Text(s1.label)
                        .font(.system(size: effectiveDetailSize, weight: .medium))
                        .foregroundStyle(secondaryInk)
                        .padding(.horizontal, 8)
                        .padding(.vertical, 2)
                        .background(trackBgColor)
                        .clipShape(RoundedRectangle(cornerRadius: 4))
                        .overlay(RoundedRectangle(cornerRadius: 4).stroke(borderColor, lineWidth: 1))
                    Spacer(minLength: 0)
                }
            }
        }
    }

    @ViewBuilder
    private func stage2Badge(entry: PairedSubjectEntry, s2: FormattedPairedStageDisplay, wraps: Bool = false) -> some View {
        switch s2.kind {
        case .percent:
            HStack(spacing: 3) {
                PairedQuietNumberBox(
                    fraction: PairedMetricPresentation.quietFillFraction(for: s2) ?? 0,
                    isPrimaryStage: true,
                    trackColor: trackBgColor,
                    fixedWidth: 48,
                    contentAlignment: .trailing,
                    horizontalPadding: 6,
                    verticalPadding: 2.5
                ) {
                    Text(s2.label)
                        .font(.system(size: effectiveSubjectSize, weight: .bold).monospacedDigit())
                        .foregroundStyle(primaryInk)
                        .lineLimit(1)
                        .accessibilityLabel(spokenProbabilityText(s2.label))
                }
                .fixedSize(horizontal: true, vertical: false)
                stage2SourceMarkButton(for: entry)
            }
        case .cross:
            Text(s2.label)
                .font(.system(size: effectiveDetailSize, weight: .medium))
                .foregroundStyle(secondaryInk)
                .fixedSize(horizontal: !wraps, vertical: wraps)
        case .missing, .tick:
            Text(s2.label)
                .font(.system(size: effectiveDetailSize, weight: .medium))
                .foregroundStyle(secondaryInk)
                .padding(.horizontal, 8)
                .padding(.vertical, 2)
                .background(trackBgColor)
                .clipShape(RoundedRectangle(cornerRadius: 4))
                .overlay(RoundedRectangle(cornerRadius: 4).stroke(borderColor, lineWidth: 1))
                .fixedSize(horizontal: !wraps, vertical: wraps)
        }
    }

    @ViewBuilder
    private func stage2BarLine(entry: PairedSubjectEntry, s2: FormattedPairedStageDisplay) -> some View {
        if dynamicTypeSize >= .xLarge {
            VStack(alignment: .leading, spacing: 4) {
                ViewThatFits(in: .horizontal) {
                    HStack(alignment: .firstTextBaseline, spacing: 8) {
                        Text(metricSet.stage2Label)
                            .font(.system(size: effectiveDetailSize, weight: .medium))
                            .foregroundStyle(primaryInk)
                            .fixedSize(horizontal: true, vertical: false)
                        Spacer(minLength: 6)
                        stage2Badge(entry: entry, s2: s2)
                    }

                    VStack(alignment: .leading, spacing: 4) {
                        Text(metricSet.stage2Label)
                            .font(.system(size: effectiveDetailSize, weight: .medium))
                            .foregroundStyle(primaryInk)
                            .fixedSize(horizontal: false, vertical: true)
                        stage2Badge(entry: entry, s2: s2, wraps: true)
                    }
                }
                if s2.kind == .percent {
                    let pct = CGFloat(s2.percent ?? 1)
                    GeometryReader { geo in
                        ZStack(alignment: .leading) {
                            Capsule().fill(trackBgColor)
                            Capsule()
                                .fill(DS.emerald)
                                .frame(width: max(geo.size.width * 0.04, geo.size.width * min(pct / 100.0, 1.0)))
                        }
                    }
                    .frame(height: 11)
                    .accessibilityHidden(true)
                }
            }
        } else {
            HStack(alignment: .center, spacing: 6) {
                Text(metricSet.stage2Label)
                    .font(.system(size: effectiveDetailSize, weight: .medium))
                    .foregroundStyle(primaryInk)
                    .frame(width: stageLabelWidth, alignment: .leading)
                    .lineLimit(1)
                    .minimumScaleFactor(0.85)

                switch s2.kind {
                case .percent:
                    let pct = CGFloat(s2.percent ?? 1)
                    GeometryReader { geo in
                        ZStack(alignment: .leading) {
                            Capsule().fill(trackBgColor)
                            Capsule()
                                .fill(DS.emerald)
                                .frame(width: max(geo.size.width * 0.04, geo.size.width * min(pct / 100.0, 1.0)))
                        }
                    }
                    .frame(height: 10)
                    .accessibilityHidden(true)

                    HStack(spacing: 3) {
                        PairedQuietNumberBox(
                            fraction: PairedMetricPresentation.quietFillFraction(for: s2) ?? 0,
                            isPrimaryStage: true,
                            trackColor: trackBgColor,
                            fixedWidth: 48,
                            contentAlignment: .trailing,
                            horizontalPadding: 6,
                            verticalPadding: 2.5
                        ) {
                            Text(s2.label)
                                .font(.system(size: effectiveSubjectSize, weight: .bold).monospacedDigit())
                                .foregroundStyle(primaryInk)
                                .lineLimit(1)
                                .accessibilityLabel(spokenProbabilityText(s2.label))
                        }
                        stage2SourceMarkButton(for: entry)
                    }

                case .cross:
                    Text(s2.label)
                        .font(.system(size: effectiveDetailSize, weight: .medium))
                        .foregroundStyle(secondaryInk)
                    Spacer(minLength: 0)

                case .missing, .tick:
                    Text(s2.label)
                        .font(.system(size: effectiveDetailSize, weight: .medium))
                        .foregroundStyle(secondaryInk)
                        .padding(.horizontal, 8)
                        .padding(.vertical, 2)
                        .background(trackBgColor)
                        .clipShape(RoundedRectangle(cornerRadius: 4))
                        .overlay(RoundedRectangle(cornerRadius: 4).stroke(borderColor, lineWidth: 1))
                    Spacer(minLength: 0)
                }
            }
        }
    }

    // MARK: - Look 2: `podium_and_tiers`

    @ViewBuilder
    private var podiumAndTiersBody: some View {
        if let partition = PairedMetricPresentation.podiumPartition(for: metricSet) {
            VStack(alignment: .leading, spacing: 0) {
                if dynamicTypeSize >= .xLarge {
                    VStack(spacing: 8) {
                        ForEach(partition.podiumSpots.sorted(by: { $0.rank < $1.rank }), id: \.entry.id) { spot in
                            podiumCard(spot: spot)
                        }
                    }
                    .padding(.top, showsCardHeader ? 12 : 0)
                } else {
                    HStack(alignment: .bottom, spacing: 8) {
                        ForEach(partition.podiumSpots, id: \.entry.id) { spot in
                            podiumCard(spot: spot)
                        }
                    }
                    .padding(.top, showsCardHeader ? 12 : 0)
                }

                if !partition.lockTier.isEmpty || !partition.bubbleTier.isEmpty {
                    VStack(alignment: .leading, spacing: 8) {
                        if !partition.lockTier.isEmpty {
                            tierContainer(entries: partition.lockTier, isLockTier: true)
                        }
                        if !partition.bubbleTier.isEmpty {
                            tierContainer(entries: partition.bubbleTier, isLockTier: false)
                        }
                    }
                    .padding(.top, 12)
                }
            }
        }
    }

    @ViewBuilder
    private func podiumCard(spot: PairedPodiumSpot) -> some View {
        let s1 = PairedMetricPresentation.formatStage1Display(entry: spot.entry, set: metricSet)
        let s2 = PairedMetricPresentation.formatStage2Display(entry: spot.entry, set: metricSet)
        let s1Short = PairedMetricPresentation.shortStage1Tag(for: metricSet)
        let s2Short = PairedMetricPresentation.shortStage2Tag(for: metricSet)

        let cardBody = VStack(alignment: .center, spacing: 0) {
            Text(spot.badge)
                .font(.system(size: effectiveBadgeSize, weight: .bold))
                .tracking(0.2)
                .foregroundStyle(spot.elevated ? Color.white : DS.textSecondaryReadable)
                .padding(.horizontal, 4)
                .padding(.vertical, 2)
                .background(spot.elevated ? DS.emeraldDark : DS.cardBg)
                .clipShape(RoundedRectangle(cornerRadius: 4))
                .lineLimit(1)
                .minimumScaleFactor(0.58)

            PairedArtThumbnailView(
                entry: spot.entry,
                size: spot.elevated ? .lg : .md,
                preloadedImages: preloadedImages,
                showsPlaceholderMonogram: showsPlaceholderMonogram
            )
            .padding(.top, 8)

            Text(spot.entry.subject)
                .font(.system(size: effectiveDetailSize, weight: .bold))
                .multilineTextAlignment(.center)
                .foregroundStyle(DS.textPrimary)
                .fixedSize(horizontal: false, vertical: true)
                .padding(.top, 6)

            Group {
                if s2.kind == .percent, let frac2 = PairedMetricPresentation.quietFillFraction(for: s2) {
                    PairedQuietNumberBox(
                        fraction: frac2,
                        isPrimaryStage: true,
                        trackColor: DS.cardBg,
                        expandToFillWidth: true,
                        contentAlignment: .center,
                        cornerRadius: 6,
                        horizontalPadding: 6,
                        verticalPadding: 3.5
                    ) {
                        ViewThatFits(in: .horizontal) {
                            HStack(alignment: .firstTextBaseline, spacing: 2) {
                                Text(s2.label)
                                    .font(.system(size: effectivePodiumValueSize, weight: .bold).monospacedDigit())
                                    .foregroundStyle(DS.textPrimary)
                                    .accessibilityLabel(spokenProbabilityText(s2.label))
                                Text(s2Short)
                                    .font(.system(size: effectiveKickerSize, weight: .medium))
                                    .foregroundStyle(DS.textSecondaryReadable)
                                stage2SourceMarkButton(for: spot.entry, numberSize: effectiveDetailSize)
                            }
                            .fixedSize(horizontal: true, vertical: false)

                            VStack(spacing: 1) {
                                HStack(alignment: .firstTextBaseline, spacing: 2) {
                                    Text(s2.label)
                                        .font(.system(size: effectivePodiumValueSize, weight: .bold).monospacedDigit())
                                        .foregroundStyle(DS.textPrimary)
                                        .lineLimit(1)
                                        .minimumScaleFactor(0.85)
                                        .accessibilityLabel(spokenProbabilityText(s2.label))
                                    stage2SourceMarkButton(for: spot.entry, numberSize: effectiveDetailSize)
                                }
                                Text(s2Short)
                                    .font(.system(size: effectiveKickerSize, weight: .medium))
                                    .foregroundStyle(DS.textSecondaryReadable)
                                    .lineLimit(1)
                                    .minimumScaleFactor(0.85)
                            }
                        }
                    }
                } else {
                    Text(s2.label)
                        .font(.system(size: effectiveKickerSize, weight: .medium))
                        .multilineTextAlignment(.center)
                        .foregroundStyle(DS.textSecondaryReadable)
                        .fixedSize(horizontal: false, vertical: true)
                }
            }
            .padding(.top, 6)

            Group {
                switch s1.kind {
                case .percent:
                    PairedQuietNumberBox(
                        fraction: PairedMetricPresentation.quietFillFraction(for: s1) ?? 0,
                        isPrimaryStage: false,
                        trackColor: DS.cardBg,
                        expandToFillWidth: true,
                        contentAlignment: .center,
                        cornerRadius: 6,
                        horizontalPadding: 6,
                        verticalPadding: 3
                    ) {
                        ViewThatFits(in: .horizontal) {
                            HStack(alignment: .firstTextBaseline, spacing: 2) {
                                Text("\(s1.label) \(s1Short)")
                                    .font(.system(size: effectiveDetailSize, weight: .medium).monospacedDigit())
                                    .foregroundStyle(DS.textPrimary)
                                    .lineLimit(1)
                                    .accessibilityLabel("\(spokenProbabilityText(s1.label)) \(s1Short)")
                                stage1SourceMarkButton(for: spot.entry)
                            }
                            .fixedSize(horizontal: true, vertical: false)

                            VStack(spacing: 0) {
                                HStack(alignment: .firstTextBaseline, spacing: 2) {
                                    Text(s1.label)
                                        .font(.system(size: effectiveDetailSize, weight: .medium).monospacedDigit())
                                        .foregroundStyle(DS.textPrimary)
                                        .lineLimit(1)
                                        .accessibilityLabel(spokenProbabilityText(s1.label))
                                    stage1SourceMarkButton(for: spot.entry)
                                }
                                Text(s1Short)
                                    .font(.system(size: effectiveKickerSize, weight: .regular))
                                    .foregroundStyle(DS.textSecondaryReadable)
                                    .lineLimit(1)
                                    .minimumScaleFactor(0.85)
                            }
                        }
                    }
                case .tick:
                    Text(s1.label)
                        .font(.system(size: effectiveKickerSize, weight: .semibold))
                        .foregroundStyle(DS.greenReadable)
                case .cross:
                    Text(s1.label)
                        .font(.system(size: effectiveKickerSize, weight: .medium))
                        .strikethrough()
                        .foregroundStyle(DS.textSecondaryReadable)
                case .missing:
                    Text(s1.label)
                        .font(.system(size: effectiveKickerSize, weight: .medium))
                        .foregroundStyle(DS.textSecondaryReadable)
                }
            }
            .multilineTextAlignment(.center)
            .padding(.top, 4)
        }
        .padding(.horizontal, 8)
        .padding(.top, spot.elevated ? 12 : 10)
        .padding(.bottom, spot.elevated ? 14 : 10)
        .frame(maxWidth: .infinity)
        .background(DS.trackBg)
        .clipShape(RoundedRectangle(cornerRadius: 12))
        .overlay(
            RoundedRectangle(cornerRadius: 12)
                .stroke(spot.elevated ? DS.emerald : DS.border, lineWidth: spot.elevated ? 1.5 : 1)
        )
        .shadow(color: spot.elevated ? .black.opacity(0.06) : .clear, radius: 4, x: 0, y: 2)

        let targetMarketId = spot.entry.stage2Probability != nil ? spot.entry.stage2MarketId : spot.entry.stage1MarketId
        if let onOpenMarket {
            Button {
                if targetMarketId > 0 {
                    onOpenMarket(targetMarketId)
                }
            } label: {
                cardBody.contentShape(Rectangle())
            }
            .buttonStyle(.plain)
        } else if allowsRouteLinks, targetMarketId > 0, targetMarketId != currentMarketId {
            NavigationLink(value: Route.futuresDetail(id: targetMarketId)) {
                cardBody.contentShape(Rectangle())
            }
            .buttonStyle(.plain)
        } else {
            cardBody
        }
    }

    @ViewBuilder
    private func tierContainer(entries: [PairedSubjectEntry], isLockTier: Bool) -> some View {
        let header = PairedMetricPresentation.tierHeaderCopy(for: metricSet, isLockTier: isLockTier)
        VStack(alignment: .leading, spacing: 8) {
            ViewThatFits(in: .horizontal) {
                HStack(alignment: .firstTextBaseline, spacing: 8) {
                    Text(header.left)
                        .font(.system(size: effectiveKickerSize, weight: .semibold))
                        .tracking(0.4)
                        .foregroundStyle(DS.textSecondaryReadable)
                        .lineLimit(1)
                        .fixedSize(horizontal: true, vertical: false)
                    Spacer(minLength: 6)
                    Text(header.right)
                        .font(.system(size: effectiveKickerSize, weight: .semibold))
                        .tracking(0.4)
                        .foregroundStyle(DS.textSecondaryReadable)
                        .lineLimit(1)
                        .fixedSize(horizontal: true, vertical: false)
                }

                VStack(alignment: .leading, spacing: 2) {
                    Text(header.left)
                        .font(.system(size: effectiveKickerSize, weight: .semibold))
                        .tracking(0.4)
                        .foregroundStyle(DS.textSecondaryReadable)
                        .fixedSize(horizontal: false, vertical: true)
                    Text(header.right)
                        .font(.system(size: effectiveKickerSize, weight: .semibold))
                        .tracking(0.4)
                        .foregroundStyle(DS.textSecondaryReadable)
                        .fixedSize(horizontal: false, vertical: true)
                }
            }

            VStack(spacing: 6) {
                let tierHasAnyArt = entries.contains { PairedMetricPresentation.resolveKidSafeVisualArt($0) != nil }
                ForEach(entries) { entry in
                    tierRow(entry: entry, reservesArtSlotWidth: tierHasAnyArt)
                }
            }
        }
        .padding(10)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(DS.trackBg)
        .clipShape(RoundedRectangle(cornerRadius: 8))
        .overlay(RoundedRectangle(cornerRadius: 8).stroke(DS.border, lineWidth: 1))
    }

    @ViewBuilder
    private func tierStage1Chip(entry: PairedSubjectEntry, s1: FormattedPairedStageDisplay) -> some View {
        if s1.kind == .percent, let frac1 = PairedMetricPresentation.quietFillFraction(for: s1) {
            HStack(spacing: 3) {
                PairedQuietNumberBox(
                    fraction: frac1,
                    isPrimaryStage: false,
                    trackColor: DS.trackBg,
                    fixedWidth: 46,
                    contentAlignment: .trailing,
                    horizontalPadding: 6,
                    verticalPadding: 2.5
                ) {
                    Text(s1.label)
                        .font(.system(size: effectiveDetailSize, weight: .medium).monospacedDigit())
                        .foregroundStyle(DS.textPrimary)
                        .lineLimit(1)
                        .accessibilityLabel(spokenProbabilityText(s1.label))
                }
                stage1SourceMarkButton(for: entry)
            }
        } else {
            Text(s1.label)
                .font(.system(size: effectiveKickerSize, weight: .medium).monospacedDigit())
                .foregroundStyle(DS.textSecondaryReadable)
                .accessibilityLabel(spokenProbabilityText(s1.label))
        }
    }

    @ViewBuilder
    private func tierStage2Chip(entry: PairedSubjectEntry, s2: FormattedPairedStageDisplay) -> some View {
        HStack(spacing: 3) {
            PairedQuietNumberBox(
                fraction: PairedMetricPresentation.quietFillFraction(for: s2) ?? 0,
                isPrimaryStage: true,
                trackColor: DS.trackBg,
                fixedWidth: 46,
                contentAlignment: .trailing,
                horizontalPadding: 6,
                verticalPadding: 2.5
            ) {
                Text(s2.label)
                    .font(.system(size: effectiveDetailSize, weight: .bold).monospacedDigit())
                    .foregroundStyle(DS.textPrimary)
                    .lineLimit(1)
                    .accessibilityLabel(spokenProbabilityText(s2.label))
            }
            stage2SourceMarkButton(for: entry, numberSize: effectiveDetailSize)
        }
    }

    @ViewBuilder
    private func tierRowValues(entry: PairedSubjectEntry, s1: FormattedPairedStageDisplay, s2: FormattedPairedStageDisplay) -> some View {
        if s2.kind == .percent {
            ViewThatFits(in: .horizontal) {
                HStack(spacing: 4) {
                    tierStage1Chip(entry: entry, s1: s1)
                    tierStage2Chip(entry: entry, s2: s2)
                }
                .fixedSize(horizontal: true, vertical: false)

                VStack(alignment: .trailing, spacing: 4) {
                    tierStage2Chip(entry: entry, s2: s2)
                    tierStage1Chip(entry: entry, s1: s1)
                }
            }
        } else if s1.kind == .percent, let frac1 = PairedMetricPresentation.quietFillFraction(for: s1) {
            ViewThatFits(in: .horizontal) {
                HStack(spacing: 5) {
                    PairedQuietNumberBox(
                        fraction: frac1,
                        isPrimaryStage: false,
                        trackColor: DS.trackBg,
                        fixedWidth: 46,
                        contentAlignment: .trailing,
                        horizontalPadding: 6,
                        verticalPadding: 2.5
                    ) {
                        Text(s1.label)
                            .font(.system(size: effectiveDetailSize, weight: .medium).monospacedDigit())
                            .foregroundStyle(DS.textPrimary)
                            .lineLimit(1)
                            .accessibilityLabel(spokenProbabilityText(s1.label))
                    }
                    stage1SourceMarkButton(for: entry)
                    Text(s2.label)
                        .font(.system(size: effectiveKickerSize, weight: .medium))
                        .foregroundStyle(DS.textSecondaryReadable)
                        .multilineTextAlignment(.trailing)
                }
                .fixedSize(horizontal: true, vertical: false)

                VStack(alignment: .trailing, spacing: 4) {
                    tierStage1Chip(entry: entry, s1: s1)
                    Text(s2.label)
                        .font(.system(size: effectiveKickerSize, weight: .medium))
                        .foregroundStyle(DS.textSecondaryReadable)
                        .multilineTextAlignment(.trailing)
                        .fixedSize(horizontal: false, vertical: true)
                }
            }
        } else {
            Text("\(s1.label) · \(s2.label)")
                .font(.system(size: effectiveDetailSize, weight: .medium).monospacedDigit())
                .foregroundStyle(DS.textSecondaryReadable)
                .multilineTextAlignment(.trailing)
                .fixedSize(horizontal: false, vertical: true)
        }
    }

    @ViewBuilder
    private func tierRow(entry: PairedSubjectEntry, reservesArtSlotWidth: Bool) -> some View {
        let s1 = PairedMetricPresentation.formatStage1Display(entry: entry, set: metricSet)
        let s2 = PairedMetricPresentation.formatStage2Display(entry: entry, set: metricSet)
        let rowBody: some View = Group {
            if dynamicTypeSize >= .xLarge {
                VStack(alignment: .leading, spacing: 4) {
                    HStack(alignment: .center, spacing: 8) {
                        PairedArtThumbnailView(
                            entry: entry,
                            size: .xs,
                            preloadedImages: preloadedImages,
                            showsPlaceholderMonogram: showsPlaceholderMonogram,
                            reservesSlotWidthWhenMissing: reservesArtSlotWidth,
                            fallbackArtKind: listArtKind
                        )
                        Text(entry.subject)
                            .font(.system(size: effectiveDetailSize, weight: .semibold))
                            .foregroundStyle(DS.textPrimary)
                            .fixedSize(horizontal: false, vertical: true)
                            .frame(maxWidth: .infinity, alignment: .leading)
                    }
                    HStack {
                        Spacer(minLength: 0)
                        tierRowValues(entry: entry, s1: s1, s2: s2)
                    }
                }
            } else {
                HStack(alignment: .center, spacing: 8) {
                    PairedArtThumbnailView(
                        entry: entry,
                        size: .xs,
                        preloadedImages: preloadedImages,
                        showsPlaceholderMonogram: showsPlaceholderMonogram,
                        reservesSlotWidthWhenMissing: reservesArtSlotWidth,
                        fallbackArtKind: listArtKind
                    )

                    Text(entry.subject)
                        .font(.system(size: effectiveDetailSize, weight: .semibold))
                        .foregroundStyle(DS.textPrimary)
                        .fixedSize(horizontal: false, vertical: true)
                        .frame(maxWidth: .infinity, alignment: .leading)

                    tierRowValues(entry: entry, s1: s1, s2: s2)
                }
            }
        }
        .padding(.horizontal, 8)
        .padding(.vertical, 6)
        .background(DS.cardBg)
        .clipShape(RoundedRectangle(cornerRadius: 6))
        .overlay(RoundedRectangle(cornerRadius: 6).stroke(DS.border, lineWidth: 1))

        let targetMarketId = entry.stage2Probability != nil ? entry.stage2MarketId : entry.stage1MarketId
        if let onOpenMarket {
            Button {
                if targetMarketId > 0 {
                    onOpenMarket(targetMarketId)
                }
            } label: {
                rowBody.contentShape(Rectangle())
            }
            .buttonStyle(.plain)
        } else if allowsRouteLinks, targetMarketId > 0, targetMarketId != currentMarketId {
            NavigationLink(value: Route.futuresDetail(id: targetMarketId)) {
                rowBody.contentShape(Rectangle())
            }
            .buttonStyle(.plain)
        } else {
            rowBody
        }
    }
}
