import SwiftUI

/// Futures market card showing top outcomes with probability bars.
struct FuturesCardView: View {
    let futures: FeedFuturesData
    @Environment(\.dynamicTypeSize) private var dynamicTypeSize

    #if os(macOS)
    @State private var isHovered = false
    #endif

    init(futures: FeedFuturesData) {
        self.futures = futures
    }

    private var namesWrap: Bool { dynamicTypeSize >= .xxxLarge }

    /// #11920 / Ruling 141: collection & list cards never print raw `"both"` or venue names
    /// (`"Kalshi"` / `"Polymarket"`) on the card face.
    /// - When the server sends `source_mark` (`#12581`), the `ⓘ` ring beside the probability
    ///   replaces the header badge and opens `"Where this number comes from"` on tap.
    /// - While `source_mark` is absent, multi-source markets (`sourceCount > 1` or `source == "both"`)
    ///   say the source count in words (`"2 sources"`, matching web `FeedCard.tsx`), and non-venue
    ///   model/sportsbook labels still resolve through `SourceLabels.label(for:)`.
    static func cardFaceSourceBadge(for futures: FeedFuturesData) -> String? {
        if futures.sourceMark?.draws == true {
            return nil
        }
        if futures.topOutcomes?.contains(where: { $0.sourceMark?.draws == true }) == true {
            return nil
        }
        if let count = futures.sourceCount, count > 1 {
            return "\(count) sources"
        }
        let raw = futures.source?.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        if raw == "both" {
            return "2 sources"
        }
        if raw == "kalshi" || raw == "polymarket" {
            return nil
        }
        return SourceLabels.label(for: futures.source)
    }

    private var outcomeLimit: Int { FeedFuturesData.previewRowLimit(futures.previewOutcomeLimit) }

    var displayedOutcomes: (rows: [FeedFuturesOutcome], showsRank: Bool) {
        let outcomes = futures.topOutcomes ?? []
        let listed = SettledQuote.isSettled(futures.status) ? outcomes : outcomes.filter { $0.probability != nil }
        // Direction 228 #12885: numerical scales list ascending without #rank.
        let numerical = NumericalMarketScaleOrder228.orderedSlice(
            listed,
            limit: outcomeLimit,
            label: \.name,
            probability: \.probability,
            explicitSortKey: \.sortKey,
            marketType: futures.marketType,
            totalOutcomeCount: futures.outcomeCount ?? outcomes.count,
            isCumulative: futures.mutuallyExclusive == false
        )
        return (numerical?.map(\.element) ?? Array(listed.prefix(outcomeLimit)), numerical == nil)
    }

    var body: some View {
        let (shown, showsRank) = displayedOutcomes
        VStack(alignment: .leading, spacing: 8) {
            // Header
            if namesWrap {
                VStack(alignment: .leading, spacing: 4) {
                    HStack(spacing: 8) {
                        Text(futures.llmSportCategory.map(sportCategoryDisplayName) ?? "Futures")
                            .font(.caption)
                            .foregroundStyle(.secondary)
                            .fixedSize(horizontal: false, vertical: true)
                        SignalBarsView(tier: futures.confidenceTier)
                        Spacer(minLength: 4)
                        PinButton(type: "future", id: futures.id, compact: true)
                    }
                    if let badge = Self.cardFaceSourceBadge(for: futures) {
                        Text(badge)
                            .font(.caption2)
                            .foregroundStyle(.tertiary)
                    }
                }
            } else {
                HStack {
                    // #1938 (Alex, bug report 145): `.capitalized` rendered the raw
                    // key "mma" as "Mma". `sportCategoryDisplayName` is the shared
                    // resolver the Discover cards already use — it knows the league
                    // acronyms AND the non-sport Discover categories, and falls back
                    // to acronym-aware title casing rather than to `.capitalized`.
                    Text(futures.llmSportCategory.map(sportCategoryDisplayName) ?? "Futures")
                        .font(.caption)
                        .foregroundStyle(.secondary)
                    // #490: confidence signal (1-3 bars) — renders nothing when absent.
                    SignalBarsView(tier: futures.confidenceTier)
                    Spacer()
                    PinButton(type: "future", id: futures.id, compact: true)
                    if let badge = Self.cardFaceSourceBadge(for: futures) {
                        Text(badge)
                            .font(.caption2)
                            .foregroundStyle(.tertiary)
                    }
                }
            }

            // Market name
            Text(futures.name)
                .font(.subheadline)
                .fontWeight(.medium)
                .lineLimit(namesWrap ? nil : 3)
                .allowsTightening(namesWrap)
                .fixedSize(horizontal: false, vertical: true)

            if !shown.isEmpty {
                VStack(spacing: 4) {
                    ForEach(shown) { outcome in
                        outcomeRow(outcome, showsRank: showsRank)
                    }
                }
            }

            if let notice = futures.withdrawnProbabilityNotice {
                Text(notice)
                    .font(.caption2)
                    .foregroundStyle(DS.textSecondaryReadable)
            } else if let total = futures.outcomeCount,
                      let shown = futures.topOutcomes.map({ min($0.count, outcomeLimit) }),
                      total > shown {
                Text("+\(total - shown) more")
                    .font(.caption2)
                    .foregroundStyle(.tertiary)
            }
        }
        .padding(.vertical, 6)
        .contentShape(Rectangle())
        #if os(macOS)
        .background(isHovered ? Color.primary.opacity(0.04) : Color.clear)
        .clipShape(RoundedRectangle(cornerRadius: 8))
        .onHover { isHovered = $0 }
        #endif
    }

    private func outcomeRow(_ outcome: FeedFuturesOutcome, showsRank: Bool = true) -> some View {
        FuturesCardOutcomeRow12312(
            futures: futures,
            outcome: outcome,
            showsRank: showsRank,
            categoryColor: categoryColor,
            namesWrap: namesWrap
        )
    }

    private var categoryColor: Color {
        switch futures.llmSportCategory?.lowercased() {
        case "basketball": return .orange
        case "football": return .brown
        case "baseball": return .red
        case "hockey": return .cyan
        case "soccer": return .green
        case "golf": return .mint
        case "tennis": return .yellow
        case "mma", "boxing": return .red
        case "politics": return .purple
        case "entertainment": return .pink
        case "crypto": return Color(hex: "#f59e0b")
        default: return .blue
        }
    }
}

private struct FuturesCardOutcomeRow12312: View {
    let futures: FeedFuturesData
    let outcome: FeedFuturesOutcome
    let showsRank: Bool
    let categoryColor: Color
    let namesWrap: Bool

    @ScaledMetric(relativeTo: .caption2) private var rankSize: CGFloat = 10
    @ScaledMetric(relativeTo: .caption2) private var rankColumnWidth: CGFloat = 20
    @ScaledMetric(relativeTo: .caption2) private var movementArrowSize: CGFloat = 8
    @ScaledMetric(relativeTo: .caption2) private var movementSize: CGFloat = 9
    @ScaledMetric(relativeTo: .caption) private var markNumberSize: CGFloat = 12

    private var rungDisplay: FuturesRungDisplay.Value? {
        FuturesRungDisplay.value(
            isWinner: outcome.isWinner,
            resolutionSource: outcome.resolutionSource,
            marketResolved: futures.status == "resolved",
            probability: outcome.probability,
            renderedPercent: outcome.renderedPercent
        )
    }

    var body: some View {
        let isGraded = rungDisplay?.verdict != nil
        HStack(alignment: namesWrap ? .firstTextBaseline : .center, spacing: 8) {
            if showsRank, let rank = outcome.rank, !isGraded {
                Text("#\(rank)")
                    .font(.system(size: rankSize, weight: .medium, design: .rounded))
                    .foregroundStyle(.tertiary)
                    .frame(minWidth: namesWrap ? rankColumnWidth : 20, maxWidth: namesWrap ? nil : 20, alignment: .trailing)
                    .fixedSize(horizontal: true, vertical: false)
            }
            if namesWrap {
                VStack(alignment: .leading, spacing: 2) {
                    Text(outcome.name)
                        .font(.caption)
                        .fixedSize(horizontal: false, vertical: true)
                    HStack(spacing: 8) {
                        probabilityGroup
                        if !isGraded {
                            movementIndicator(outcome.movement)
                        }
                    }
                }
                Spacer(minLength: 0)
            } else {
                Text(outcome.name)
                    .font(.caption)
                    .lineLimit(1)
                Spacer()
                if !isGraded {
                    movementIndicator(outcome.movement)
                }
                probabilityGroup
            }
        }
        .padding(.vertical, 2)
        .background(
            GeometryReader { geo in
                if !isGraded, let prob = outcome.probability {
                    Rectangle()
                        .fill(categoryColor.opacity(0.06))
                        .frame(width: geo.size.width * min(1, prob))
                }
            }
        )
    }

    @ViewBuilder
    private var probabilityGroup: some View {
        if let display = rungDisplay {
            let verdict = display.verdict
            HStack(spacing: 2) {
                Text(display.text)
                    .font(.caption)
                    .fontWeight(verdict == .won ? .bold : (verdict == .lost ? .regular : .semibold))
                    .monospacedDigit()
                    .foregroundStyle(verdict == .won ? DS.emerald : (verdict == .lost ? Color.secondary : .primary))
                    .fixedSize(horizontal: true, vertical: false)
                let resolvedMark = outcome.sourceMark ?? futures.sourceMark
                if verdict == nil, let prob = outcome.probability, let mark = SourceMarkButton(
                    resolvedMark,
                    number: resolvedMark?.state == .settled ? nil : prob,
                    renderedPercent: resolvedMark?.state == .settled ? nil : outcome.renderedPercent,
                    numberSize: markNumberSize,
                    compactRow: true
                ) {
                    mark
                }
            }
        }
    }

    @ViewBuilder
    private func movementIndicator(_ movement: Double?) -> some View {
        if let m = movement, abs(m) >= 0.005 {
            HStack(spacing: 1) {
                Image(systemName: m > 0 ? "arrow.up" : "arrow.down")
                    .font(.system(size: movementArrowSize))
                Text(formatProbability(abs(m)))
                    .font(.system(size: movementSize))
            }
            .foregroundStyle(m > 0 ? .green : .red)
            .fixedSize(horizontal: true, vertical: false)
        }
    }
}
