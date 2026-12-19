import Foundation

nonisolated struct OwnerDiscoverCounts: Decodable, Sendable, Equatable {
    let total: Int
    let heldBack: Int

    var valid: Bool { total >= 0 && (0...total).contains(heldBack) }
}

/// The server samples and orders this round. Never fill a short group from another.
nonisolated struct OwnerDiscoverRound: Decodable, Sendable {
    let items: [Card]
    let choices: [Choice]

    nonisolated struct Choice: Decodable, Sendable {
        let value: DiscoverVerdict
        let label: String
        let hint: String
    }
    let total: Int
    let heldBack: Int

    var counts: OwnerDiscoverCounts { .init(total: total, heldBack: heldBack) }

    var valid: Bool {
        choices.count == DiscoverVerdict.allCases.count &&
        Set(choices.map(\.value)) == Set(DiscoverVerdict.allCases) &&
        choices.allSatisfy { $0.value.rawValue == $0.label.lowercased() && RodeoRules14919.hasReadableWords($0.hint) } &&
        counts.valid && items.count <= 20 && Set(items.map(\.marketId)).count == items.count &&
        items.allSatisfy(\.valid) &&
        items.filter { $0.selectionReason == .top }.count <= 10 &&
        items.filter { $0.selectionReason == .edge }.count <= 6 &&
        items.filter { $0.selectionReason == .random }.count <= 4
    }

    nonisolated enum Selection: String, Decodable, Sendable {
        case top, edge, random

        var line: String {
            switch self {
            case .top: "In today’s top 10"
            case .edge: "The ranker is unsure"
            case .random: "Picked at random"
            }
        }
    }

    nonisolated struct Card: Decodable, Sendable {
        let id: Int
        let marketId: Int
        let type: String
        let itemType: String
        let rank: Int
        let cardFingerprint: String
        let selectionReason: Selection
        let name: String
        let category: String?
        let headline: String?
        let commenceTime: String?
        let resolutionDate: String?
        let topOutcomes: [DiscoverLabelingOutcome]

        var valid: Bool {
            type == "futures" && itemType == type && marketId == id && id > 0 && rank > 0 &&
            !cardFingerprint.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty &&
            RodeoRules14919.hasReadableWords(name) && !topOutcomes.isEmpty &&
            topOutcomes.allSatisfy { row in
                RodeoRules14919.hasReadableWords(row.name) && row.renderedPercent.map { (0...100).contains($0) } != false
            }
        }

        var rows: [ReaderCardRow14562] {
            // Preserve the server's complete rendering when supplied. For older
            // responses apply the existing rounding rule once to the whole card.
            var percents = topOutcomes.map(\.renderedPercent)
            if !percents.contains(where: { $0 != nil }) {
                percents = renderedCardPercents(topOutcomes.map { outcome in
                    guard let raw = outcome.probability ?? outcome.currentProbability,
                          (0...1).contains(raw) else { return nil }
                    return raw
                })
            }
            return zip(topOutcomes, percents).map { row, percent in
                .init(label: row.name ?? "", percent: percent, displayValue: percent == nil ? "No number" : nil)
            }
        }
    }
}

nonisolated enum DiscoverVerdict: String, Codable, Sendable, CaseIterable { case great, keep, fix, dull, drop }

nonisolated struct OwnerDiscoverGrade: Encodable, Sendable {
    let marketId: Int
    let cardFingerprint: String
    let rankSeen: Int
    let label: DiscoverVerdict

    init?(card: OwnerDiscoverRound.Card, label: DiscoverVerdict) {
        guard card.valid else { return nil }
        marketId = card.marketId
        cardFingerprint = card.cardFingerprint
        rankSeen = card.rank
        self.label = label
    }
}

nonisolated struct OwnerDiscoverReceipt: Decodable, Sendable {
    let status: String
    let id: Int
    let label: DiscoverVerdict
    let total: Int
    let heldBack: Int

    var counts: OwnerDiscoverCounts { .init(total: total, heldBack: heldBack) }

    func confirms(_ grade: OwnerDiscoverGrade) -> Bool {
        status == "ok" && id > 0 && label == grade.label && counts.valid
    }
}
