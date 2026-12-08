import Foundation

/// A reported reading, never a new observation inferred from fetch time.
nonisolated struct WatchDiscoveryCardPresentation {
    let outcome: String?
    let probability: String?
    let secondaryOutcome: String?
    let secondaryProbability: String?
    let result: String?
    let observation: String
    let spokenObservation: String
    let observationValue: String

    init(reading: WatchDiscoveryReading, now: Date) {
        let name = reading.outcomeName?.trimmingCharacters(in: .whitespacesAndNewlines)
        outcome = name.flatMap { $0.isEmpty ? nil : $0 }
        let secondName = reading.secondaryOutcomeName?.trimmingCharacters(in: .whitespacesAndNewlines)
        let secondValidName = secondName.flatMap { $0.isEmpty ? nil : $0 }
        if reading.isSettled {
            probability = nil
            secondaryOutcome = nil
            secondaryProbability = nil
            let winner = reading.winner?.trimmingCharacters(in: .whitespacesAndNewlines)
            result = winner.flatMap { $0.isEmpty ? nil : "Result: \($0)" }
                ?? "Settled · result unavailable"
        } else {
            result = nil
            let validProbability = reading.probability.flatMap {
                $0.isFinite && (0...1).contains($0) ? $0 : nil
            }
            let validSecondProb = reading.secondaryProbability.flatMap {
                $0.isFinite && (0...1).contains($0) ? $0 : nil
            }
            if let outcome, let p0 = validProbability,
               let secondValidName, let p1 = validSecondProb {
                _ = outcome
                let p0Int: Int?
                let p1Int: Int?
                if let r0 = reading.renderedPercent, let r1 = reading.secondaryRenderedPercent {
                    p0Int = r0
                    p1Int = r1
                } else {
                    let fitted = renderedCardPercents([p0, p1])
                    p0Int = fitted.indices.contains(0) ? fitted[0] : renderedPercent(p0)
                    p1Int = fitted.indices.contains(1) ? fitted[1] : renderedPercent(p1)
                }
                probability = ExternalSurfaceProbabilityFormat.openProbability(p0, renderedPercent: p0Int)
                secondaryOutcome = secondValidName
                secondaryProbability = ExternalSurfaceProbabilityFormat.openProbability(p1, renderedPercent: p1Int)
            } else {
                probability = outcome == nil ? nil : ExternalSurfaceProbabilityFormat.openProbability(
                    validProbability,
                    renderedPercent: reading.renderedPercent ?? renderedPercent(validProbability)
                )
                secondaryOutcome = nil
                secondaryProbability = nil
            }
        }
        let age = WatchObservationAge(observedAt: reading.observedAt, now: now)
        observation = age.compactText.map { "Observed \($0)" }
            ?? "Observation time unavailable"
        spokenObservation = age.spokenText.map { "Observed \($0)" }
            ?? "Observation time unavailable"
        observationValue = age.compactText == nil ? "unavailable"
            : reading.observedAt.map { ISO8601DateFormatter().string(from: $0) } ?? "unavailable"
    }
}
