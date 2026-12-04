import SwiftUI

/// Drawing 1 single-film box-office range columns card (#14555 / Ruling 603).
/// Every text label uses `DS.textPrimary`, `DS.textSecondaryReadable`, `DS.blueReadable`,
/// or `DS.textOnAccent` (nothing fainter).
struct FilmBoxOfficeCardView14555: View {
    let data: FilmBoxOfficeCardData14555
    var onLike: (() -> Void)?
    var onShare: (() -> Void)?

    @Environment(\.dynamicTypeSize) private var dynamicTypeSize

    private var columns: [FilmBoxOfficeRange14555] {
        Array(data.ranges.prefix(4))
    }

    private var leaderIndex: Int? {
        FilmBoxOfficeCard14555.leaderIndex(in: columns)
    }

    private var maxColumnPercent: Int {
        max(1, columns.map(\.percent).max() ?? 1)
    }

    private var posterSize: CGSize {
        dynamicTypeSize >= .xxxLarge ? CGSize(width: 56, height: 78) : CGSize(width: 50, height: 70)
    }

    private var columnAreaHeight: CGFloat {
        dynamicTypeSize >= .xxxLarge ? 78 : 66
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            headerRow
            filmRow
            highlightBand
            columnsChart
            Divider()
                .overlay(DS.border)
            footerRow
        }
        .padding(16)
        .background(DS.cardBg)
        .clipShape(RoundedRectangle(cornerRadius: 20))
        .overlay(
            RoundedRectangle(cornerRadius: 20)
                .stroke(DS.border, lineWidth: 1)
        )
        .shadow(color: .black.opacity(0.06), radius: 10, x: 0, y: 4)
    }

    // MARK: - Subviews

    @ViewBuilder
    private var headerRow: some View {
        let kickerLabel = Text(data.truthKicker)
            .textCase(.uppercase)
            .font(.caption.weight(.bold))
            .tracking(0.6)
            .foregroundStyle(DS.textSecondaryReadable)
            .fixedSize(horizontal: false, vertical: true)

        let categoryPill = Text(data.categoryTag)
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

    private var filmRow: some View {
        HStack(alignment: .top, spacing: 12) {
            posterBadge
            VStack(alignment: .leading, spacing: 4) {
                Text(data.filmTitle)
                    .font(.headline.weight(.bold))
                    .foregroundStyle(DS.textPrimary)
                    .fixedSize(horizontal: false, vertical: true)

                Text(data.weekendDetailLine)
                    .font(.subheadline.weight(.medium))
                    .foregroundStyle(DS.textSecondaryReadable)
                    .fixedSize(horizontal: false, vertical: true)
            }
            Spacer(minLength: 0)
        }
    }

    private var posterBadge: some View {
        let p = data.posterPalette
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
                Text(data.posterMonogram)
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
    private var highlightBand: some View {
        let rangeBlock = VStack(alignment: .leading, spacing: 2) {
            Text(data.summaryHeading)
                .font(.caption.weight(.semibold))
                .foregroundStyle(DS.blueReadable)
                .fixedSize(horizontal: false, vertical: true)

            Text(data.mostLikelyRangeLabel)
                .font(.title3.weight(.bold))
                .foregroundStyle(DS.textPrimary)
                .fixedSize(horizontal: false, vertical: true)
        }

        let chancePill = Text(data.badgeText)
            .font(.subheadline.weight(.bold))
            .foregroundStyle(DS.textOnAccent)
            .lineLimit(1)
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

    private var columnsChart: some View {
        VStack(spacing: 8) {
            HStack(alignment: .bottom, spacing: 8) {
                ForEach(Array(columns.enumerated()), id: \.element.id) { index, item in
                    let isLeader = (index == leaderIndex)
                    let ratio = Double(item.percent) / Double(maxColumnPercent)
                    let barHeight = max(16, CGFloat(ratio) * columnAreaHeight)

                    VStack(spacing: 6) {
                        Text("\(item.percent)%")
                            .font(.subheadline.weight(isLeader ? .bold : .semibold))
                            .foregroundStyle(isLeader ? DS.blueReadable : DS.textPrimary)
                            .lineLimit(1)
                            .minimumScaleFactor(0.8)

                        columnBarShape(isLeader: isLeader)
                            .frame(height: barHeight)
                    }
                    .frame(maxWidth: .infinity)
                    .accessibilityElement(children: .combine)
                    .accessibilityLabel("\(item.label), \(item.percent) percent")
                }
            }
            .frame(maxWidth: .infinity)

            Rectangle()
                .fill(DS.border)
                .frame(height: 1)

            HStack(alignment: .top, spacing: 6) {
                ForEach(Array(columns.enumerated()), id: \.element.id) { index, item in
                    let isLeader = (index == leaderIndex)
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
        .padding(.top, 2)
    }

    @ViewBuilder
    private func columnBarShape(isLeader: Bool) -> some View {
        let shape = RoundedRectangle(cornerRadius: 8)
        if isLeader {
            shape
                .fill(DS.blue)
        } else {
            shape
                .fill(DS.blue.opacity(0.18))
                .overlay(
                    shape.strokeBorder(DS.blue.opacity(0.55), lineWidth: 1.5)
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
