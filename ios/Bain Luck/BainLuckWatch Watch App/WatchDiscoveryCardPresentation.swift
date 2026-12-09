import Foundation
#if DEBUG && canImport(Bain_Luck)
@testable import Bain_Luck
#endif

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
        let display = WatchDiscoveryCardDisplay15205(reading: reading, now: now)
        outcome = display.outcome
        probability = display.probability
        secondaryOutcome = display.secondaryOutcome
        secondaryProbability = display.secondaryProbability
        result = display.result
        observation = display.observation
        spokenObservation = display.spokenObservation
        observationValue = display.observationValue
    }
}
