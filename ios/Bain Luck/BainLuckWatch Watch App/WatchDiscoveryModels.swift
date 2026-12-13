import Foundation
#if DEBUG && canImport(Bain_Luck)
@testable import Bain_Luck
#endif

/// The one named probability supplied by Discover, with its producer clock.
nonisolated struct WatchDiscoveryReading: Codable, Identifiable, Sendable, Equatable {
    let id: Int
    let question: String
    let outcomeName: String?
    let probability: Double?
    var renderedPercent: Int? = nil
    var secondaryOutcomeName: String? = nil
    var secondaryProbability: Double? = nil
    var secondaryRenderedPercent: Int? = nil
    let observedAt: Date?
    let isSettled: Bool
    let winner: String?

    var resultLabel: String? {
        guard isSettled else { return nil }
        return winner.map { "Result: \($0)" } ?? "Settled · Result unavailable"
    }

    func observationLabel(now: Date = Date()) -> String {
        guard let observedAt, observedAt <= now else { return "Observation age unknown" }
        let seconds = Int(now.timeIntervalSince(observedAt))
        if seconds < 60 { return "Observed \(seconds)s ago" }
        if seconds < 3600 { return "Observed \(seconds / 60)m ago" }
        if seconds < 86400 { return "Observed \(seconds / 3600)h ago" }
        return "Observed \(seconds / 86400)d ago"
    }

    var isValid: Bool {
        id > 0 && !question.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
            && (isSettled || (outcomeName?.isEmpty == false
                && probability.map { $0.isFinite && (0...1).contains($0) } == true))
    }
}

nonisolated enum WatchDiscoveryDecoder {
    private struct Feed: Decodable { let items: [Item] }
    private struct Item: Decodable {
        let reading: WatchDiscoveryReading?
        private enum CodingKeys: String, CodingKey { case type, data }
        init(from decoder: Decoder) throws {
            // An unsupported or malformed sibling does not erase healthy rows.
            guard let container = try? decoder.container(keyedBy: CodingKeys.self),
                  (try? container.decode(String.self, forKey: .type)) == "futures",
                  let data = try? container.decode(Market.self, forKey: .data) else {
                reading = nil
                return
            }
            reading = data.reading
        }
    }
    private struct Market: Decodable {
        let id: Int
        let name: String
        let topOutcomes: [Outcome]?
        let outcomeCount: Int?
        let status: String?
        let resolved: Bool?
        let winner: String?
        // Deliberately do not decode resolution_date as settlement authority.
        var reading: WatchDiscoveryReading? {
            let namedWinner = winner?.trimmingCharacters(in: .whitespacesAndNewlines)
            let winner = namedWinner?.isEmpty == false ? namedWinner : nil
            let settled = resolved == true || winner != nil ||
                ["resolved", "closed", "settled", "finalized", "final"].contains(status?.lowercased() ?? "")
            let paired: (first: Outcome, second: Outcome, ordered: (CanonicalTwoOutcomeEntry15205, CanonicalTwoOutcomeEntry15205))? = {
                guard !settled,
                      (outcomeCount ?? topOutcomes?.count) == 2,
                      let outcomes = topOutcomes,
                      outcomes.count == 2,
                      let ordered = canonicalTwoOutcomeOrder15205(
                        names: outcomes.map(\.name),
                        probabilities: outcomes.map(\.probability),
                        renderedPercents: outcomes.map(\.renderedPercent)
                      ) else {
                    return nil
                }
                return (outcomes[ordered.0.originalIndex], outcomes[ordered.1.originalIndex], ordered)
            }()
            let leader = paired?.first ?? topOutcomes?.first
            let name = paired?.ordered.0.name ?? leader?.name.trimmingCharacters(in: .whitespacesAndNewlines)
            let reading = WatchDiscoveryReading(
                id: id, question: self.name.trimmingCharacters(in: .whitespacesAndNewlines),
                outcomeName: name?.isEmpty == false ? name : nil,
                probability: settled ? nil : (paired?.ordered.0.probability ?? leader?.probability),
                renderedPercent: settled ? nil : (paired?.ordered.0.renderedPercent ?? leader?.renderedPercent),
                secondaryOutcomeName: paired?.ordered.1.name,
                secondaryProbability: paired?.ordered.1.probability,
                secondaryRenderedPercent: paired?.ordered.1.renderedPercent,
                // A price observation is not a result observation clock.
                observedAt: settled ? nil : leader?.priceObservedAt.flatMap(Self.date),
                isSettled: settled, winner: winner
            )
            return reading.isValid ? reading : nil
        }
        private static func date(_ value: String) -> Date? {
            let formatter = ISO8601DateFormatter()
            formatter.formatOptions = [.withInternetDateTime, .withFractionalSeconds]
            return formatter.date(from: value) ?? ISO8601DateFormatter().date(from: value)
        }
    }
    private struct Outcome: Decodable {
        let name: String
        let probability: Double?
        let priceObservedAt: String?
        var renderedPercent: Int? = nil
    }

    static func decode(_ data: Data) throws -> [WatchDiscoveryReading] {
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        let feed = try decoder.decode(Feed.self, from: data)
        var seen = Set<Int>()
        return feed.items.compactMap(\.reading).filter { seen.insert($0.id).inserted }.prefix(3).map { $0 }
    }
}

/// Shared Watch Discover card presentation (#15205 / #15212), compiled into both Watch App and `BainLuckTests`.
nonisolated struct WatchDiscoveryCardDisplay15205 {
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
        let baseOutcome = name.flatMap { $0.isEmpty ? nil : $0 }
        let secondName = reading.secondaryOutcomeName?.trimmingCharacters(in: .whitespacesAndNewlines)
        let secondValidName = secondName.flatMap { $0.isEmpty ? nil : $0 }
        if reading.isSettled {
            outcome = baseOutcome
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
            if let baseOutcome, let p0 = validProbability,
               let secondValidName, let p1 = validSecondProb,
               let ordered = canonicalTwoOutcomeOrder15205(
                names: [baseOutcome, secondValidName],
                probabilities: [p0, p1],
                renderedPercents: [reading.renderedPercent, reading.secondaryRenderedPercent]
               ) {
                outcome = ordered.0.name
                probability = ExternalSurfaceProbabilityFormat.openProbability(
                    ordered.0.probability,
                    renderedPercent: ordered.0.renderedPercent
                )
                secondaryOutcome = ordered.1.name
                secondaryProbability = ExternalSurfaceProbabilityFormat.openProbability(
                    ordered.1.probability,
                    renderedPercent: ordered.1.renderedPercent
                )
            } else {
                outcome = baseOutcome
                probability = baseOutcome == nil ? nil : ExternalSurfaceProbabilityFormat.openProbability(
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
