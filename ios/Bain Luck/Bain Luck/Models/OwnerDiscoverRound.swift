import Foundation

nonisolated struct OwnerDiscoverCounts: Decodable, Sendable, Equatable {
    let total: Int
    let heldBack: Int

    var valid: Bool { total >= 0 && (0...total).contains(heldBack) }
}

/// The server samples and orders this round. Never fill a short group from another.
nonisolated struct OwnerDiscoverRound: Decodable, Sendable {
    let items: [Card]
    let total: Int
    let heldBack: Int

    var counts: OwnerDiscoverCounts { .init(total: total, heldBack: heldBack) }

    var valid: Bool {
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
        let inRoundup: Bool
        var hideQuestion: String {
            inRoundup ? "Hide this card and the roundup it sits in from everyone?" : "Hide this card from everyone?"
        }
        let name: String
        let category: String?
        let headline: String?
        let commenceTime: String?
        let resolutionDate: String?
        let topOutcomes: [DiscoverLabelingOutcome]

        var valid: Bool {
            type == "futures" && itemType == type && marketId == id && id > 0 && rank > 0 &&
            !cardFingerprint.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty &&
            LabelDisplay.hasText(name) && !topOutcomes.isEmpty &&
            topOutcomes.allSatisfy { row in
                LabelDisplay.hasText(row.name ?? "") && row.renderedPercent.map { (0...100).contains($0) } != false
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

nonisolated enum DiscoverVerdict: String, Codable, Sendable { case love, fine, bad, kill }

nonisolated enum DiscoverBadReason: String, CaseIterable, Sendable {
    case stale, wrongProbability = "wrong_probability", unclear, duplicate, badImage = "bad_image", lowStakes = "low_stakes"

    var title: String {
        switch self {
        case .stale: "Stale"
        case .wrongProbability: "Wrong probability"
        case .unclear: "Confusing"
        case .duplicate: "Duplicate"
        case .badImage: "Bad image"
        case .lowStakes: "Boring"
        }
    }
}

nonisolated struct OwnerDiscoverGrade: Encodable, Sendable {
    let marketId: Int
    let cardFingerprint: String
    let rankSeen: Int
    let label: DiscoverVerdict
    let reasonTags: [String]

    init?(card: OwnerDiscoverRound.Card, label: DiscoverVerdict, reason: DiscoverBadReason?) {
        guard card.valid, label == .bad || reason == nil else { return nil }
        marketId = card.marketId
        cardFingerprint = card.cardFingerprint
        rankSeen = card.rank
        self.label = label
        reasonTags = reason.map { [$0.rawValue] } ?? []
    }
}

nonisolated struct OwnerDiscoverReceipt: Decodable, Sendable {
    let status: String
    let id: Int
    let label: DiscoverVerdict
    let total: Int
    let heldBack: Int
    let hidden: Bool?
    let inRoundup: Bool?

    var counts: OwnerDiscoverCounts { .init(total: total, heldBack: heldBack) }

    func confirms(_ grade: OwnerDiscoverGrade) -> Bool {
        status == "ok" && id > 0 && label == grade.label && hidden == (label == .kill) && counts.valid
    }

    func reverses(_ saved: Self) -> Bool {
        status == "deleted" && id == saved.id && label == saved.label && counts.valid
    }
}
