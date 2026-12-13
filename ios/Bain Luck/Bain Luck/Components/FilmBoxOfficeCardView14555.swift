import SwiftUI

/// Drawing 1 box-office range columns card (#14555 / Ruling 603), with optional Way B
/// multi-film switcher pills above the shared card body.
/// Every text label uses `DS.textPrimary`, `DS.textSecondaryReadable`, `DS.blueReadable`,
/// or `DS.textOnAccent` (nothing fainter).
struct FilmBoxOfficeCardView14555: View {
    let films: [FilmBoxOfficeCardData14555]
    var showsChromeCard: Bool = true
    var onLike: (() -> Void)?
    var onShare: (() -> Void)?

    @State private var selectedIndex: Int
    @State private var inspectedRangeIndex: Int?
    @Environment(\.dynamicTypeSize) private var dynamicTypeSize
    @Environment(\.machineryPreloadedImages12288) private var preloadedImages

    init(
        data: FilmBoxOfficeCardData14555,
        showsChromeCard: Bool = true,
        onLike: (() -> Void)? = nil,
        onShare: (() -> Void)? = nil
    ) {
        self.films = [data]
        self.showsChromeCard = showsChromeCard
        self.onLike = onLike
        self.onShare = onShare
        self._selectedIndex = State(initialValue: 0)
    }

    init(
        films: [FilmBoxOfficeCardData14555],
        initialSelectedIndex: Int = 0,
        showsChromeCard: Bool = true,
        onLike: (() -> Void)? = nil,
        onShare: (() -> Void)? = nil
    ) {
        self.films = films
        self.showsChromeCard = showsChromeCard
        self.onLike = onLike
        self.onShare = onShare
        let clamped = films.isEmpty ? 0 : max(0, min(films.count - 1, initialSelectedIndex))
        self._selectedIndex = State(initialValue: clamped)
    }

    private var activeIndex: Int {
        guard !films.isEmpty else { return 0 }
        return max(0, min(films.count - 1, selectedIndex))
    }

    private var posterSize: CGSize {
        dynamicTypeSize >= .xxxLarge ? CGSize(width: 56, height: 78) : CGSize(width: 50, height: 70)
    }

    private var columnAreaHeight: CGFloat {
        dynamicTypeSize >= .xxxLarge ? 78 : 66
    }

    var body: some View {
        let content = VStack(alignment: .leading, spacing: 14) {
            if films.count > 1 {
                filmSwitcherRow
            }

            if showsChromeCard {
                // Stack all films so standalone Way B pill switching keeps one fixed height.
                ZStack(alignment: .topLeading) {
                    ForEach(Array(films.enumerated()), id: \.element.id) { index, film in
                        let isActive = index == activeIndex
                        filmBody(for: film)
                            .opacity(isActive ? 1 : 0)
                            .allowsHitTesting(isActive)
                            .accessibilityHidden(!isActive)
                    }
                }
            } else if films.indices.contains(activeIndex) {
                // Size tightly to the active film inside DiscoverRoundupCardView so
                // a taller sibling film never creates a blank band above the footer.
                filmBody(for: films[activeIndex])
            }

            if showsChromeCard {
                Divider()
                    .overlay(DS.border)
                footerRow
            }
        }

        if showsChromeCard {
            content
                .padding(16)
                .background(DS.cardBg)
                .clipShape(RoundedRectangle(cornerRadius: 20))
                .overlay(
                    RoundedRectangle(cornerRadius: 20)
                        .stroke(DS.border, lineWidth: 1)
                )
                .shadow(color: .black.opacity(0.06), radius: 10, x: 0, y: 4)
        } else {
            content
        }
    }

    // MARK: - Subviews

    private var filmSwitcherRow: some View {
        ScrollView(.horizontal, showsIndicators: false) {
            HStack(spacing: 6) {
                ForEach(Array(films.enumerated()), id: \.element.id) { index, film in
                    let isSelected = index == activeIndex
                    Button {
                        selectedIndex = index
                        inspectedRangeIndex = nil
                    } label: {
                        Text(film.shortPillTitle)
                            .font(.footnote.weight(.semibold))
                            .foregroundStyle(isSelected ? DS.textOnAccent : DS.textPrimary)
                            .lineLimit(1)
                            .fixedSize(horizontal: true, vertical: false)
                            .padding(.horizontal, 10)
                            .padding(.vertical, 6)
                            .background(
                                isSelected ? DS.blueReadable : DS.trackBg,
                                in: Capsule()
                            )
                    }
                    .buttonStyle(.plain)
                    .accessibilityAddTraits(isSelected ? .isSelected : [])
                }
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
    }

    private func filmBody(for film: FilmBoxOfficeCardData14555) -> some View {
        VStack(alignment: .leading, spacing: 14) {
            headerRow(for: film)
            filmRow(for: film)
            highlightBand(for: film)
            columnsChart(for: film)
        }
    }

    @ViewBuilder
    private func headerRow(for film: FilmBoxOfficeCardData14555) -> some View {
        let kickerLabel = Text(film.truthKicker)
            .textCase(.uppercase)
            .font(.caption.weight(.bold))
            .tracking(0.6)
            .foregroundStyle(DS.textSecondaryReadable)
            .fixedSize(horizontal: false, vertical: true)

        let categoryPill = Text(film.categoryTag)
            .font(.caption2.weight(.bold))
            .tracking(0.5)
            .foregroundStyle(DS.textPrimary)
            .lineLimit(1)
            .padding(.horizontal, 9)
            .padding(.vertical, 4)
            .background(DS.trackBg, in: Capsule())

        ViewThatFits(in: .horizontal) {
            HStack(alignment: .center, spacing: 8) {
                kickerLabel
                Spacer(minLength: 8)
                categoryPill
            }

            VStack(alignment: .leading, spacing: 6) {
                kickerLabel
                categoryPill
            }
        }
    }

    private func filmRow(for film: FilmBoxOfficeCardData14555) -> some View {
        HStack(alignment: .top, spacing: 12) {
            posterBadge(for: film)
            VStack(alignment: .leading, spacing: 4) {
                Text(film.filmTitle)
                    .font(.headline.weight(.bold))
                    .foregroundStyle(DS.textPrimary)
                    .fixedSize(horizontal: false, vertical: true)

                Text(film.weekendDetailLine)
                    .font(.subheadline.weight(.medium))
                    .foregroundStyle(DS.textSecondaryReadable)
                    .fixedSize(horizontal: false, vertical: true)
            }
            Spacer(minLength: 0)
        }
    }

    @ViewBuilder
    private func posterBadge(for film: FilmBoxOfficeCardData14555) -> some View {
        if let url = film.verifiedPosterURL {
            Group {
                if let preloaded = preloadedImages[url.absoluteString] {
                    styledPosterImage(platformImage(preloaded))
                } else {
                    AsyncImage(url: url) { phase in
                        switch phase {
                        case .success(let image):
                            styledPosterImage(image)
                        default:
                            monogramBadge(for: film)
                        }
                    }
                }
            }
            .accessibilityHidden(true)
        } else {
            monogramBadge(for: film)
        }
    }

    private func styledPosterImage(_ image: Image) -> some View {
        image
            .resizable()
            .scaledToFill()
            .frame(width: posterSize.width, height: posterSize.height, alignment: .top)
            .background(DS.trackBg)
            .clipShape(RoundedRectangle(cornerRadius: 10))
            .overlay(RoundedRectangle(cornerRadius: 10).stroke(DS.border, lineWidth: 1))
    }

    private func platformImage(_ img: PairedPlatformImage) -> Image {
        #if canImport(UIKit)
        return Image(uiImage: img)
        #elseif canImport(AppKit)
        return Image(nsImage: img)
        #endif
    }

    private func monogramBadge(for film: FilmBoxOfficeCardData14555) -> some View {
        let p = film.posterPalette
        let topCol = Color(red: p.topRed, green: p.topGreen, blue: p.topBlue)
        let botCol = Color(red: p.bottomRed, green: p.bottomGreen, blue: p.bottomBlue)
        let dotCol = Color(red: p.accentRed, green: p.accentGreen, blue: p.accentBlue)

        return ZStack {
            VStack(spacing: 0) {
                topCol
                botCol
            }
            VStack(spacing: 4) {
                Circle()
                    .fill(dotCol)
                    .frame(width: posterSize.width * 0.44, height: posterSize.width * 0.44)
                Text(film.posterMonogram)
                    .font(.system(size: 11, weight: .heavy))
                    .foregroundStyle(.white)
                    .lineLimit(1)
                    .minimumScaleFactor(0.7)
            }
        }
        .frame(width: posterSize.width, height: posterSize.height)
        .clipShape(RoundedRectangle(cornerRadius: 10))
        .accessibilityHidden(true)
    }

    @ViewBuilder
    private func highlightBand(for film: FilmBoxOfficeCardData14555) -> some View {
        let rangeBlock = VStack(alignment: .leading, spacing: 2) {
            Text(film.summaryHeading)
                .font(.caption.weight(.semibold))
                .foregroundStyle(DS.blueReadable)
                .fixedSize(horizontal: false, vertical: true)

            Text(film.mostLikelyRangeLabel)
                .font(.title3.weight(.bold))
                .foregroundStyle(DS.textPrimary)
                .fixedSize(horizontal: false, vertical: true)
        }

        let chancePill = Text(film.badgeText)
            .font(.subheadline.weight(.bold))
            .foregroundStyle(DS.textOnAccent)
            .lineLimit(1)
            .minimumScaleFactor(0.75)
            .padding(.horizontal, 14)
            .padding(.vertical, 8)
            .background(DS.blueReadable, in: Capsule())

        ViewThatFits(in: .horizontal) {
            HStack(alignment: .center, spacing: 10) {
                rangeBlock
                Spacer(minLength: 8)
                chancePill
            }

            VStack(alignment: .leading, spacing: 10) {
                rangeBlock
                chancePill
            }
            .frame(maxWidth: .infinity, alignment: .leading)
        }
        .padding(.horizontal, 14)
        .padding(.vertical, 12)
        .background(DS.blue.opacity(0.11), in: RoundedRectangle(cornerRadius: 14))
    }

    @ViewBuilder
    private func columnsChart(for film: FilmBoxOfficeCardData14555) -> some View {
        let columns = film.ranges
        let resolvedLeader = FilmBoxOfficeCard14555.leaderIndex(in: columns)
        let activeInspected: Int? = {
            guard let inspectedRangeIndex, columns.indices.contains(inspectedRangeIndex) else { return nil }
            return inspectedRangeIndex
        }()
        let maxPct = max(1, columns.map(\.percent).max() ?? 1)
        let isDenseSlate = columns.count > 4
        let usesHorizontalOverflow = isDenseSlate && dynamicTypeSize.isAccessibilitySize

        let barAndAxis = VStack(spacing: 8) {
            HStack(alignment: .bottom, spacing: isDenseSlate ? 3 : 8) {
                ForEach(Array(columns.enumerated()), id: \.element.id) { index, item in
                    let isLeader = (index == resolvedLeader)
                    let isTapped = (index == activeInspected)
                    let isEmphasized = isTapped || (activeInspected == nil && isLeader)
                    let ratio = Double(item.percent) / Double(maxPct)
                    let barHeight: CGFloat = item.percent == 0
                        ? 6
                        : max(16, CGFloat(ratio) * columnAreaHeight)
                    let pctText = FilmBoxOfficeCard14555.columnPercentText(item.percent, isOpenMarket: film.isOpenMarket)

                    Button {
                        inspectedRangeIndex = (inspectedRangeIndex == index) ? nil : index
                    } label: {
                        VStack(spacing: 6) {
                            Text(pctText)
                                .font((isDenseSlate ? Font.footnote : Font.subheadline).weight(isEmphasized ? .bold : .semibold))
                                .monospacedDigit()
                                .foregroundStyle(isEmphasized ? DS.blueReadable : DS.textPrimary)
                                .lineLimit(1)
                                .fixedSize(horizontal: isDenseSlate, vertical: false)

                            columnBarShape(isLeader: isEmphasized, isEmptyMarket: item.percent == 0)
                                .frame(height: barHeight)
                        }
                        .frame(maxWidth: .infinity, minHeight: 44, alignment: .bottom)
                        .contentShape(Rectangle())
                    }
                    .buttonStyle(.plain)
                    .frame(minWidth: usesHorizontalOverflow ? 64 : 0)
                    .accessibilityLabel("\(item.label), \(FilmBoxOfficeCard14555.spokenPercentText(item.percent, isOpenMarket: film.isOpenMarket))")
                    .accessibilityHint("Shows range label")
                    .accessibilityAddTraits(isTapped ? [.isButton, .isSelected] : .isButton)
                }
            }
            .frame(maxWidth: .infinity)

            Rectangle()
                .fill(DS.border)
                .frame(height: 1)

            if isDenseSlate {
                denseAxisLabelsRow(
                    columns: columns,
                    leaderIndex: resolvedLeader,
                    inspectedIndex: activeInspected
                )
            } else {
                HStack(alignment: .top, spacing: 6) {
                    ForEach(Array(columns.enumerated()), id: \.element.id) { index, item in
                        let isLeader = (index == resolvedLeader)
                        Text(item.label)
                            .font(.caption2.weight(isLeader ? .bold : .semibold))
                            .foregroundStyle(isLeader ? DS.textPrimary : DS.textSecondaryReadable)
                            .multilineTextAlignment(.center)
                            .lineLimit(dynamicTypeSize >= .xxxLarge ? nil : 1)
                            .minimumScaleFactor(0.82)
                            .fixedSize(horizontal: false, vertical: true)
                            .frame(maxWidth: .infinity)
                    }
                }
            }

            if isDenseSlate, let activeIdx = activeInspected {
                let tapped = columns[activeIdx]
                HStack(spacing: 6) {
                    Text(tapped.label)
                        .font(.caption.weight(.bold))
                        .foregroundStyle(DS.textPrimary)
                    Text("·")
                        .font(.caption.weight(.bold))
                        .foregroundStyle(DS.textSecondaryReadable)
                    Text(FilmBoxOfficeCard14555.columnPercentText(tapped.percent, isOpenMarket: film.isOpenMarket))
                        .font(.caption.weight(.semibold))
                        .monospacedDigit()
                        .foregroundStyle(DS.blueReadable)
                }
                .padding(.horizontal, 10)
                .padding(.vertical, 4)
                .background(DS.trackBg, in: Capsule())
                .frame(maxWidth: .infinity, alignment: .center)
            }
        }
        .padding(.top, 2)

        if usesHorizontalOverflow {
            ScrollView(.horizontal, showsIndicators: false) {
                barAndAxis
            }
        } else {
            barAndAxis
        }
    }

    @ViewBuilder
    private func denseAxisLabelsRow(
        columns: [FilmBoxOfficeRange14555],
        leaderIndex: Int?,
        inspectedIndex: Int?
    ) -> some View {
        let highlightIndex = inspectedIndex ?? leaderIndex
        let showMiddle: Int? = {
            guard let hi = highlightIndex, hi > 0, hi < columns.count - 1 else { return nil }
            return hi
        }()

        HStack(alignment: .top, spacing: 8) {
            if let first = columns.first {
                let leftHighlighted = (highlightIndex == 0)
                Text(first.label)
                    .font(.caption2.weight(leftHighlighted ? .bold : .semibold))
                    .foregroundStyle(leftHighlighted ? DS.textPrimary : DS.textSecondaryReadable)
                    .fixedSize(horizontal: true, vertical: false)
            }

            Spacer(minLength: 8)

            if columns.count > 1, let last = columns.last {
                let rightHighlighted = (highlightIndex == columns.count - 1)
                Text(last.label)
                    .font(.caption2.weight(rightHighlighted ? .bold : .semibold))
                    .foregroundStyle(rightHighlighted ? DS.textPrimary : DS.textSecondaryReadable)
                    .fixedSize(horizontal: true, vertical: false)
            }
        }
        .frame(maxWidth: .infinity)
        .overlay {
            if let midIdx = showMiddle {
                GeometryReader { geo in
                    let rawCenter = geo.size.width * FilmBoxOfficeCard14555.denseLeaderCenterFraction(
                        index: midIdx,
                        count: columns.count
                    )
                    let clampedX = min(max(rawCenter, geo.size.width * 0.24), geo.size.width * 0.76)
                    Text(columns[midIdx].label)
                        .font(.caption2.weight(.bold))
                        .foregroundStyle(DS.textPrimary)
                        .fixedSize(horizontal: true, vertical: false)
                        .position(x: clampedX, y: geo.size.height * 0.5)
                }
            }
        }
    }

    @ViewBuilder
    private func columnBarShape(isLeader: Bool, isEmptyMarket: Bool = false) -> some View {
        let shape = RoundedRectangle(cornerRadius: 8)
        if isLeader {
            shape
                .fill(DS.blue)
        } else {
            shape
                .fill(DS.blue.opacity(isEmptyMarket ? 0.12 : 0.18))
                .overlay(
                    shape.strokeBorder(DS.blue.opacity(isEmptyMarket ? 0.70 : 0.55), lineWidth: 1.5)
                )
        }
    }

    private var footerRow: some View {
        HStack(spacing: 8) {
            Button {
                onLike?()
            } label: {
                HStack(spacing: 6) {
                    Image(systemName: "heart")
                        .font(.subheadline.weight(.semibold))
                    Text("Like")
                        .font(.subheadline.weight(.semibold))
                }
                .foregroundStyle(DS.textPrimary)
                .padding(.horizontal, 14)
                .padding(.vertical, 8)
                .background(DS.trackBg, in: Capsule())
            }
            .buttonStyle(.plain)

            Spacer()

            Button {
                onShare?()
            } label: {
                Image(systemName: "square.and.arrow.up")
                    .font(.subheadline.weight(.semibold))
                    .foregroundStyle(DS.textPrimary)
                    .padding(9)
                    .background(DS.trackBg, in: Circle())
            }
            .buttonStyle(.plain)
            .accessibilityLabel("Share")
        }
    }
}
