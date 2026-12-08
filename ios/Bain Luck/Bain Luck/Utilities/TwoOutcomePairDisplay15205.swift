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

        let firstName = outcomes[0].name.trimmingCharacters(in: .whitespacesAndNewlines)
        let secondName = outcomes[1].name.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !firstName.isEmpty, !secondName.isEmpty else { return nil }

        guard let firstProb = outcomes[0].probability, firstProb.isFinite, (0...1).contains(firstProb),
              let secondProb = outcomes[1].probability, secondProb.isFinite, (0...1).contains(secondProb) else {
            return nil
        }

        let resolvedPercents: (Int, Int)
        if let firstServed = outcomes[0].renderedPercent,
           let secondServed = outcomes[1].renderedPercent {
            resolvedPercents = (firstServed, secondServed)
        } else {
            let fitted = renderedCardPercents([firstProb, secondProb])
            guard fitted.count == 2, let p0 = fitted[0], let p1 = fitted[1] else {
                return nil
            }
            resolvedPercents = (p0, p1)
        }

        return Pair(
            first: Row(
                id: outcomes[0].id,
                name: firstName,
                probability: firstProb,
                renderedPercent: resolvedPercents.0,
                sourceMark: outcomes[0].sourceMark
            ),
            second: Row(
                id: outcomes[1].id,
                name: secondName,
                probability: secondProb,
                renderedPercent: resolvedPercents.1,
                sourceMark: outcomes[1].sourceMark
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
              let outcomes = futures.topOutcomes,
              outcomes.count == 2 else {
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
              detail.outcomes.count == 2 else {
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
                            }
                        }
                    }
                    .frame(maxWidth: .infinity, alignment: .leading)
                } else {
                    HStack(alignment: .firstTextBaseline, spacing: 8) {
                        Text(row.name)
                            .font(nameFont)
                            .foregroundStyle(.primary)
                            .lineLimit(1)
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
                            }
                        }
                    }
                }
            }
        }
    }
}
