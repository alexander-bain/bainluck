import Foundation

/// Owner review of searches already collected by the server. Independent of local typed reviews.
nonisolated struct OwnerSearchSet: Decodable, Sendable {
    let total: Int
    let graded: Int
    let passDayPt: String?
    let items: [Item]
    var slateId: String? = nil

    // Only the guide acknowledgement is stored locally. Never save a search or result.
    private func guideKey(_ account: Int) -> String? {
        guard let slateId, !slateId.isEmpty else { return nil }
        return "label.search.guide.\(account).\(slateId)"
    }

    func needsGuide(for account: Int, defaults: UserDefaults = .standard) -> Bool {
        guard !items.isEmpty else { return false }
        guard let key = guideKey(account) else { return graded == 0 }
        return !defaults.bool(forKey: key)
    }

    func acknowledgeGuide(for account: Int, defaults: UserDefaults = .standard) {
        guard let key = guideKey(account) else { return }
        defaults.set(true, forKey: key)
    }

    nonisolated struct Item: Decodable, Sendable {
        let itemKey: String
        let query: String
        let cards: [Card]

        var valid: Bool {
            !itemKey.isEmpty && LabelDisplay.hasText(query) &&
            Set(cards.map(\.cardId)).count == cards.count &&
            cards.allSatisfy { !$0.cardId.isEmpty && LabelDisplay.hasText($0.title) }
        }
    }

    nonisolated struct Card: Decodable, Sendable {
        let cardId: String
        let kind: String
        let title: String
        let subtitle: String?
        let category: String?
        let outcomes: [String]?

        var context: String {
            let label = switch kind {
            case "team": "Team"
            case "event": "Game"
            case "event_concept", "tournament": "Tournament page"
            case "collection": "Collection"
            default: "Market"
            }
            var parts = [label]
            for raw in [subtitle, category].compactMap({ $0 }) {
                for word in raw.components(separatedBy: " · ") {
                    let part = word.trimmingCharacters(in: .whitespacesAndNewlines)
                    if LabelDisplay.hasText(part) && !part.contains("_") && !parts.contains(where: { $0.caseInsensitiveCompare(part) == .orderedSame }) {
                        parts.append(part)
                    }
                }
            }
            return parts.joined(separator: " · ")
        }

        var options: String {
            (outcomes ?? []).filter { LabelDisplay.hasText($0) && !title.localizedCaseInsensitiveContains($0) }.joined(separator: " · ")
        }
    }

    var displayDay: String? { LabelDisplay.calendarDay(passDayPt) }

    var valid: Bool {
        total >= 0 && (0...total).contains(graded) && items.count == total - graded &&
        Set(items.map(\.itemKey)).count == items.count && items.allSatisfy(\.valid)
    }
}

nonisolated struct OwnerSearchGrade: Encodable, Sendable {
    nonisolated enum Answer: String, Codable, Sendable { case pick, nothingFits = "nothing_fits", unclear }
    let itemKey: String
    let answer: Answer
    let chosenCardId: String?

    init?(item: OwnerSearchSet.Item, answer: Answer, cardId: String? = nil) {
        guard item.valid else { return nil }
        if answer == .pick {
            guard let cardId, item.cards.contains(where: { $0.cardId == cardId }) else { return nil }
        } else if cardId != nil { return nil }
        itemKey = item.itemKey
        self.answer = answer
        chosenCardId = cardId
    }
}

nonisolated struct OwnerSearchReceipt: Decodable, Sendable {
    let ok: Bool
    let itemKey: String
    let answer: OwnerSearchGrade.Answer
    let chosenCardId: String?

    func confirms(_ grade: OwnerSearchGrade) -> Bool {
        ok && itemKey == grade.itemKey && answer == grade.answer && chosenCardId == grade.chosenCardId
    }
}
