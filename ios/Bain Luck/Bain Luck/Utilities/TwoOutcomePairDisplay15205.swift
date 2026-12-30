import Foundation
import SwiftUI

/// #15205 (Decision 659): Every card or row with two outcomes prints both
/// percentages, each beside its outcome, using fitted whole percents when both
/// served `rendered_percent` values are present or complement-fitted locally.
enum TwoOutcomePairDisplay15205 {
    nonisolated struct Row: Identifiable, Equatable, Sendable {
        let id: String
        let name: String
        let probability: Double
        let renderedPercent: Int
        let sourceMark: SourceMark?
    }

    nonisolated struct Pair: Equatable, Sendable {
        let first: Row
        let second: Row

        var rows: [Row] { [first, second] }
    }

    /// Resolves a fitted two-outcome pair from `(name, probability, renderedPercent, sourceMark)`
    /// entries when `declaredCount` (or the slice count) is 2 and both outcomes have
    /// finite open probabilities. Preserves server-supplied `renderedPercent` pairs
    /// without re-rounding.
    nonisolated static func pair(
        outcomes: [(id: String, name: String, probability: Double?, renderedPercent: Int?, sourceMark: SourceMark?)],
        declaredCount: Int?
    ) -> Pair? {
        if let declaredCount, declaredCount != 2 { return nil }
        guard outcomes.count == 2 else { return nil }

        guard let ordered = canonicalTwoOutcomeOrder15205(
            names: outcomes.map(\.name),
            probabilities: outcomes.map(\.probability),
            renderedPercents: outcomes.map(\.renderedPercent)
        ) else {
            return nil
        }

        let first = outcomes[ordered.0.originalIndex]
        let second = outcomes[ordered.1.originalIndex]
        return Pair(
            first: Row(
                id: first.id,
                name: ordered.0.name,
                probability: ordered.0.probability,
                renderedPercent: ordered.0.renderedPercent,
                sourceMark: first.sourceMark
            ),
            second: Row(
                id: second.id,
                name: ordered.1.name,
                probability: ordered.1.probability,
                renderedPercent: ordered.1.renderedPercent,
                sourceMark: second.sourceMark
            )
        )
    }

    static func pair(for market: SearchFuturesMarket) -> Pair? {
        guard market.relatedGameListing == nil,
              !SettledQuote.isSettled(market.status),
              market.dateLadderAnswer == nil,
              market.numericalLadderAnswer == nil,
              let outcomes = market.topOutcomes,
              outcomes.count == 2,
              !NumericalMarketScaleOrder228.isNumericalScale(
                labels: outcomes.map(\.name),
                totalOutcomeCount: market.outcomeCount ?? outcomes.count
              ),
              outcomes[0].verdict(in: market) == nil,
              outcomes[1].verdict(in: market) == nil else {
            return nil
        }
        return pair(
            outcomes: outcomes.map {
                (id: String($0.id), name: $0.name, probability: $0.probability, renderedPercent: $0.renderedPercent, sourceMark: nil)
            },
            declaredCount: market.outcomeCount
        )
    }

    nonisolated static func pair(for futures: FeedFuturesData) -> Pair? {
        guard !SettledQuote.isSettled(futures.status),
              futures.mutuallyExclusive != false,
              !(futures.discoverCard?.thresholdPoints ?? []).contains(where: { $0.source == "date_bucket" }),
              let outcomes = futures.topOutcomes,
              outcomes.count == 2,
              !NumericalMarketScaleOrder228.isNumericalScale(
                labels: outcomes.map(\.name),
                marketType: futures.marketType,
                totalOutcomeCount: futures.outcomeCount ?? outcomes.count
              ) else {
            return nil
        }
        return pair(
            outcomes: outcomes.map {
                (id: String($0.id), name: $0.name, probability: $0.probability, renderedPercent: $0.renderedPercent, sourceMark: $0.sourceMark ?? futures.sourceMark)
            },
            declaredCount: futures.outcomeCount
        )
    }

    nonisolated static func pair(for detail: FuturesMarketDetail) -> Pair? {
        guard !SettledQuote.isSettled(detail.status),
              detail.mutuallyExclusive != false,
              detail.outcomePricesAreIndependent != true,
              detail.outcomes.count == 2,
              !NumericalMarketScaleOrder228.isNumericalScale(
                labels: detail.outcomes.map(\.name),
                marketType: detail.marketType,
                totalOutcomeCount: detail.outcomeCount ?? detail.outcomes.count
              ) else {
            return nil
        }
        let outcomes = detail.outcomes
        guard outcomes.allSatisfy({
            OutcomeVerdict.verdict(isWinner: $0.isWinner, resolutionSource: $0.resolutionSource, marketResolved: false) == nil
        }) else {
            return nil
        }
        return pair(
            outcomes: outcomes.map {
                (id: String($0.id), name: $0.name, probability: $0.probability, renderedPercent: $0.renderedPercent, sourceMark: nil)
            },
            declaredCount: detail.outcomeCount
        )
    }
}

/// Shared SwiftUI two-outcome rows used by Search and My Stuff market rows (#15205).
struct TwoOutcomeRowsView15205: View {
    let rows: [TwoOutcomePairDisplay15205.Row]
    var nameFont: Font = .caption
    var percentFont: Font = .caption.weight(.semibold)
    var marketTitleForMark: String = ""
    var spacing: CGFloat = 3
    /// Only My Stuff draws marks here, inside a card button that offers each one to VoiceOver as
    /// a named action (#13727), so the drawn marks themselves are not spoken.
    var includeSourceMark: Bool = false

    @Environment(\.dynamicTypeSize) private var dynamicTypeSize

    private var stacksVertically: Bool {
        dynamicTypeSize.isAccessibilitySize
    }

    var body: some View {
        VStack(alignment: .leading, spacing: spacing) {
            ForEach(rows) { row in
                let percentText = formatProbability(row.probability, renderedPercent: row.renderedPercent)
                if stacksVertically {
                    VStack(alignment: .leading, spacing: 2) {
                        Text(row.name)
                            .font(nameFont)
                            .foregroundStyle(.primary)
                            .fixedSize(horizontal: false, vertical: true)
                        HStack(alignment: .firstTextBaseline, spacing: 4) {
                            Text(percentText)
                                .font(percentFont)
                                .monospacedDigit()
                                .foregroundStyle(.primary)
                                .fixedSize(horizontal: true, vertical: false)
                            if includeSourceMark,
                               let mark = SourceMarkButton(
                                row.sourceMark,
                                number: row.probability,
                                renderedPercent: row.renderedPercent,
                                subject: row.name,
                                subtitle: marketTitleForMark,
                                numberSize: 15,
                                compactRow: true
                               ) {
                                mark.buttonStyle(.borderless)
                                    .accessibilityHidden(true)
                            }
                        }
                    }
                    .frame(maxWidth: .infinity, alignment: .leading)
                } else {
                    HStack(alignment: .firstTextBaseline, spacing: 8) {
                        Text(row.name)
                            .font(nameFont)
                            .foregroundStyle(.primary)
                            .fixedSize(horizontal: false, vertical: true)
                        Spacer(minLength: 8)
                        HStack(alignment: .firstTextBaseline, spacing: 4) {
                            Text(percentText)
                                .font(percentFont)
                                .monospacedDigit()
                                .foregroundStyle(.primary)
                                .lineLimit(1)
                                .fixedSize(horizontal: true, vertical: false)
                            if includeSourceMark,
                               let mark = SourceMarkButton(
                                row.sourceMark,
                                number: row.probability,
                                renderedPercent: row.renderedPercent,
                                subject: row.name,
                                subtitle: marketTitleForMark,
                                numberSize: 15,
                                compactRow: true
                               ) {
                                mark.buttonStyle(.borderless)
                                    .accessibilityHidden(true)
                            }
                        }
                    }
                }
            }
        }
    }
}
