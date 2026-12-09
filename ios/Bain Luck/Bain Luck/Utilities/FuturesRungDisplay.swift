import Foundation

/// Single app-wide decision for what one futures outcome / threshold rung prints (`#15189`).
///
/// Standing ruling ("settled means settled"): when the server marks a rung
/// `is_winner: true`, every card, row, and container renders `"Won"` in place of
/// a live percentage like `">99%"`, even when the parent market is still `open`
/// or a feed/card endpoint omits `resolution_source`.
nonisolated enum FuturesRungDisplay {
    enum Value: Equatable, Sendable {
        case won
        case lost
        case percent(String)

        var text: String {
            switch self {
            case .won: return OutcomeVerdict.won.label
            case .lost: return OutcomeVerdict.lost.label
            case .percent(let pct): return pct
            }
        }

        var verdict: OutcomeVerdict? {
            switch self {
            case .won: return .won
            case .lost: return .lost
            case .percent: return nil
            }
        }
    }

    static func verdict(
        isWinner: Bool?,
        resolutionSource: String? = nil,
        marketResolved: Bool = false
    ) -> OutcomeVerdict? {
        // CAL-P056: a retracted grade withholds any result.
        let trimmedSource = resolutionSource?.trimmingCharacters(in: .whitespacesAndNewlines)
        if trimmedSource == OutcomeVerdict.retractedResolutionSource {
            return nil
        }
        if isWinner == true {
            return .won
        }
        // Only treat `isWinner == false` on a resolved market as `.lost` when backed by
        // a real non-nil, non-empty, non-retracted `resolutionSource`.
        if isWinner == false && marketResolved,
           let trimmedSource, !trimmedSource.isEmpty {
            return .lost
        }
        return nil
    }

    static func value(
        isWinner: Bool?,
        resolutionSource: String? = nil,
        marketResolved: Bool = false,
        probability: Double?,
        renderedPercent: Int? = nil
    ) -> Value? {
        if let graded = verdict(
            isWinner: isWinner,
            resolutionSource: resolutionSource,
            marketResolved: marketResolved
        ) {
            return graded == .won ? .won : .lost
        }
        return probability.map { .percent(formatProbability($0, renderedPercent: renderedPercent)) }
    }
}
