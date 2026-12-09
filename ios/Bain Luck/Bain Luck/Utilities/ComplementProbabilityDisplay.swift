import Foundation

/// Display-only reconstruction for a known two-way probability. Computing the
/// complement at the contract's scaled precision avoids `1 - 0.445` falling
/// just below the 55.5% tie. The adopted probability itself never changes.
nonisolated func renderedComplementPercents(home: Double) -> [Int?] {
    renderedDuelPercents(away: (1000 - home * 1000) / 1000, home: home)
}

/// For chart/hero values whose away side may have been locally reconstructed.
/// Independent pairs and withheld away sides retain the ordinary duel contract.
/// A complete server-rendered pair always wins as one decision.
nonisolated func complementDisplayPercents(
    away: Double?, home: Double,
    servedAway: Int? = nil, servedHome: Int? = nil
) -> [Int?] {
    if let servedAway, let servedHome { return [servedAway, servedHome] }
    guard home.isFinite, (0...1).contains(home), let away,
          away == 1 - home else {
        return renderedDuelPercents(away: away, home: home)
    }
    return renderedComplementPercents(home: home)
}

/// Canonical ordering + complement guard for any two-outcome surface (#15205 / #15212).
///
/// - Only forms a pair when raw probabilities sum into the symmetric complement band
///   (`isComplementPair`), never fabricating complements or treating two ladder/independent
///   rungs (e.g. `0.63` and `0.94`) as a complementary two-way split.
/// - On a Yes/No market, Yes always goes first and No second.
/// - Otherwise the strictly likelier side goes first, preserving served order on exact ties.
/// - Fitted percents are resolved after canonical ordering so reversing the input order
///   produces identical rows.
nonisolated struct CanonicalTwoOutcomeEntry15205: Equatable, Sendable {
    let originalIndex: Int
    let name: String
    let probability: Double
    let renderedPercent: Int
}

nonisolated func canonicalTwoOutcomeOrder15205(
    names: [String],
    probabilities: [Double?],
    renderedPercents: [Int?] = [nil, nil]
) -> (CanonicalTwoOutcomeEntry15205, CanonicalTwoOutcomeEntry15205)? {
    guard names.count == 2, probabilities.count == 2 else { return nil }
    let n0 = names[0].trimmingCharacters(in: .whitespacesAndNewlines)
    let n1 = names[1].trimmingCharacters(in: .whitespacesAndNewlines)
    guard !n0.isEmpty, !n1.isEmpty else { return nil }
    guard let p0 = probabilities[0], p0.isFinite, (0...1).contains(p0),
          let p1 = probabilities[1], p1.isFinite, (0...1).contains(p1),
          isComplementPair([p0, p1]) else {
        return nil
    }

    let l0 = n0.lowercased()
    let l1 = n1.lowercased()
    let firstIndex: Int
    let secondIndex: Int
    if l0 == "yes" && l1 == "no" {
        firstIndex = 0
        secondIndex = 1
    } else if l0 == "no" && l1 == "yes" {
        firstIndex = 1
        secondIndex = 0
    } else if p1 > p0 {
        firstIndex = 1
        secondIndex = 0
    } else {
        firstIndex = 0
        secondIndex = 1
    }

    let rawNames = [n0, n1]
    let rawProbs = [p0, p1]
    let served = [
        renderedPercents.indices.contains(0) ? renderedPercents[0] : nil,
        renderedPercents.indices.contains(1) ? renderedPercents[1] : nil,
    ]
    let pct0: Int
    let pct1: Int
    if let s0 = served[firstIndex], let s1 = served[secondIndex] {
        pct0 = s0
        pct1 = s1
    } else {
        let fitted = renderedCardPercents([rawProbs[firstIndex], rawProbs[secondIndex]])
        guard fitted.count == 2, let f0 = fitted[0], let f1 = fitted[1] else {
            return nil
        }
        pct0 = f0
        pct1 = f1
    }

    return (
        CanonicalTwoOutcomeEntry15205(
            originalIndex: firstIndex,
            name: rawNames[firstIndex],
            probability: rawProbs[firstIndex],
            renderedPercent: pct0
        ),
        CanonicalTwoOutcomeEntry15205(
            originalIndex: secondIndex,
            name: rawNames[secondIndex],
            probability: rawProbs[secondIndex],
            renderedPercent: pct1
        )
    )
}
