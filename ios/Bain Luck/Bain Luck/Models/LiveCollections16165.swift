import Foundation

/// NOW 2.3 (#16165 / #16205) — Live kept-kind collections envelope decoded from
/// `GET /api/containers/live-sets`.
nonisolated enum LiveSetsEnvelopeStatus16165: String, Decodable, Equatable, Sendable {
    case live
    case empty
    case notAvailable = "not_available"
    case stale
    case unavailable
}

nonisolated struct LiveCollectionMember16165: Identifiable, Equatable, Sendable {
    let id: Int
    let name: String
    /// Formatted probability string (e.g. `"44%"` or `"—"`). Never `"0%"` when price is missing or invalid.
    let priceLabel: String
}

nonisolated enum LiveCollectionPriceFormatter16165 {
    static let noReading = "—"

    static func isUsableProbability(_ value: Double?) -> Bool {
        guard let value, value.isFinite else { return false }
        return value >= 0.0 && value <= 1.0
    }

    static func sanitizedRenderedPercent(_ value: Double?) -> Int? {
        guard let value, value.isFinite else { return nil }
        let rounded = value.rounded()
        guard rounded >= 0.0, rounded <= 100.0 else { return nil }
        return Int(rounded)
    }

    static func formatProbability(_ probability: Double, renderedPercent: Int?) -> String {
        DiscoverRoundupCardModel.probabilityText(probability: probability, renderedPercent: renderedPercent)
    }

    static func formatMemberPrice(
        probability: Double?,
        renderedPercent: Int?,
        outcomeId: Int?,
        primaryOutcomeId: Int?,
        outcomes: [LiveCollectionRawOutcome16165]?
    ) -> String {
        if isUsableProbability(probability), let probability {
            return formatProbability(probability, renderedPercent: renderedPercent)
        }
        guard let entries = outcomes, !entries.isEmpty else {
            return noReading
        }

        if let targetId = outcomeId ?? primaryOutcomeId {
            guard let matched = entries.first(where: { ($0.id ?? $0.outcomeId) == targetId }) else {
                return noReading
            }
            return resolveOutcomePrice(matched)
        }

        let named = entries.map { entry -> (entry: LiveCollectionRawOutcome16165, label: String) in
            let raw = entry.name ?? entry.label ?? ""
            return (entry, raw.trimmingCharacters(in: .whitespacesAndNewlines).lowercased())
        }
        let yesEntries = named.filter { $0.label == "yes" }
        let isBinaryYesNo =
            named.count >= 1
            && named.count <= 2
            && yesEntries.count == 1
            && named.allSatisfy { $0.label == "yes" || $0.label == "no" }

        if isBinaryYesNo, let yes = yesEntries.first?.entry {
            return resolveOutcomePrice(yes)
        }
        return noReading
    }

    private static func resolveOutcomePrice(_ entry: LiveCollectionRawOutcome16165) -> String {
        let prob = entry.currentProbability ?? entry.probability
        guard isUsableProbability(prob), let prob else {
            return noReading
        }
        return formatProbability(prob, renderedPercent: entry.resolvedRenderedPercent)
    }
}

nonisolated struct LiveCollectionRawOutcome16165: Decodable, Equatable, Sendable {
    let id: Int?
    let outcomeId: Int?
    let name: String?
    let label: String?
    let currentProbability: Double?
    let probability: Double?
    let renderedPercent: Double?

    var resolvedRenderedPercent: Int? {
        LiveCollectionPriceFormatter16165.sanitizedRenderedPercent(renderedPercent)
    }
}

private nonisolated struct LiveCollectionRawMember16165: Decodable, Sendable {
    let id: Int?
    let marketId: Int?
    let name: String?
    let title: String?
    let probability: Double?
    let renderedPercent: Double?
    let outcomeId: Int?
    let primaryOutcomeId: Int?
    let outcomes: [LiveCollectionRawOutcome16165]?

    var resolvedRenderedPercent: Int? {
        LiveCollectionPriceFormatter16165.sanitizedRenderedPercent(renderedPercent)
    }
}

private nonisolated struct LossyDecodable16165<Element: Decodable & Sendable>: Decodable, Sendable {
    let value: Element?

    init(from decoder: Decoder) {
        self.value = try? Element(from: decoder)
    }
}

nonisolated enum LiveCollectionSlugMatcher16165 {
    static let machineryPrefix = "machinery-"

    static func safeCollectionSlug(_ value: String) -> Bool {
        guard !value.isEmpty, value.count <= 200 else { return false }
        return value.range(of: "^[a-z0-9]+(?:-[a-z0-9]+)*$", options: .regularExpression) != nil
    }

    static func publicContainerSlug(_ slug: String) -> String {
        if slug.hasPrefix(machineryPrefix) {
            return String(slug.dropFirst(machineryPrefix.count))
        }
        return slug
    }

    /// The address a reader sees and shares for a set (#15382): no internal word in it.
    static func publicContainerPath(_ slug: String) -> String {
        "/containers/\(publicContainerSlug(slug))"
    }

    static func normalizeQuestionKindSlug(_ kind: String?) -> String? {
        guard let raw = kind?.trimmingCharacters(in: .whitespacesAndNewlines), !raw.isEmpty else {
            return nil
        }
        let candidate = raw.lowercased().replacingOccurrences(of: "_", with: "-")
        return safeCollectionSlug(candidate) ? candidate : nil
    }

    static func matches(
        collectionSlug: String,
        questionKind: String?,
        requestedSlug: String
    ) -> Bool {
        guard safeCollectionSlug(requestedSlug) else { return false }
        let canonical = publicContainerSlug(requestedSlug)
        return publicContainerSlug(collectionSlug) == canonical
            || normalizeQuestionKindSlug(questionKind) == canonical
    }
}

nonisolated struct LiveKeptCollection16165: Decodable, Equatable, Sendable {
    let kitPageVersion: Int
    let slug: String
    let kind: String
    let questionKind: String?
    let title: String
    let kicker: String
    let caption: String?
    let refilledAt: String?
    let marketCount: Int
    let sectionCount: Int
    let variants: [String]
    let coveredMarketIds: [Int]
    let sections: [KitV1CardSpec]
    let members: [LiveCollectionMember16165]

    init(
        kitPageVersion: Int = 1,
        slug: String,
        kind: String = "question_kind",
        questionKind: String? = nil,
        title: String,
        kicker: String = "COLLECTION",
        caption: String? = nil,
        refilledAt: String? = nil,
        marketCount: Int? = nil,
        sectionCount: Int? = nil,
        variants: [String] = [],
        coveredMarketIds: [Int] = [],
        sections: [KitV1CardSpec] = [],
        members: [LiveCollectionMember16165] = []
    ) {
        self.kitPageVersion = kitPageVersion
        self.slug = LiveCollectionSlugMatcher16165.publicContainerSlug(slug)
        self.kind = kind
        self.questionKind = questionKind
        self.title = title
        self.kicker = kicker
        self.caption = caption
        self.refilledAt = refilledAt
        self.coveredMarketIds = coveredMarketIds
        self.sections = sections
        let resolvedMembers = !members.isEmpty ? members : Self.extractMembers(from: sections)
        self.members = resolvedMembers
        self.marketCount = marketCount ?? (!resolvedMembers.isEmpty ? resolvedMembers.count : coveredMarketIds.count)
        self.sectionCount = sectionCount ?? sections.count
        self.variants = variants
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        let rawSlug = try c.decode(String.self, forKey: .slug)
        let rawTitle = (try c.decode(String.self, forKey: .title))
            .trimmingCharacters(in: .whitespacesAndNewlines)

        guard LiveCollectionSlugMatcher16165.safeCollectionSlug(rawSlug), !rawTitle.isEmpty else {
            throw DecodingError.dataCorruptedError(
                forKey: .slug,
                in: c,
                debugDescription: "Live collection requires valid slug and non-empty title"
            )
        }

        let decodedSections = (try c.decodeIfPresent([LossyDecodable16165<KitV1CardSpec>].self, forKey: .sections) ?? [])
            .compactMap(\.value)
        let rawMembers = try c.decodeIfPresent([LossyDecodable16165<LiveCollectionRawMember16165>].self, forKey: .members)?
            .compactMap(\.value)

        let explicitMembers = Self.parseExplicitMembers(rawMembers)
        let derivedMembers = explicitMembers ?? Self.extractMembers(from: decodedSections)

        guard !decodedSections.isEmpty || !derivedMembers.isEmpty else {
            throw DecodingError.dataCorruptedError(
                forKey: .sections,
                in: c,
                debugDescription: "Live collection must expose sections or members"
            )
        }

        let rawKicker = try c.decodeIfPresent(String.self, forKey: .kicker)?
            .trimmingCharacters(in: .whitespacesAndNewlines)
        let rawCaption = try c.decodeIfPresent(String.self, forKey: .caption)?
            .trimmingCharacters(in: .whitespacesAndNewlines)
        let rawKind = try c.decodeIfPresent(String.self, forKey: .kind)?
            .trimmingCharacters(in: .whitespacesAndNewlines)
        let rawQuestionKind = try c.decodeIfPresent(String.self, forKey: .questionKind)?
            .trimmingCharacters(in: .whitespacesAndNewlines)
        let rawCovered = (try c.decodeIfPresent([Int].self, forKey: .coveredMarketIds) ?? []).filter { $0 > 0 }

        self.kitPageVersion = try c.decodeIfPresent(Int.self, forKey: .kitPageVersion) ?? 1
        self.slug = LiveCollectionSlugMatcher16165.publicContainerSlug(rawSlug)
        self.kind = (rawKind?.isEmpty == false ? rawKind! : "question_kind")
        self.questionKind = (rawQuestionKind?.isEmpty == false ? rawQuestionKind : nil)
        self.title = rawTitle
        self.kicker = (rawKicker?.isEmpty == false ? rawKicker! : "COLLECTION")
        self.caption = (rawCaption?.isEmpty == false ? rawCaption : nil)
        self.refilledAt = try c.decodeIfPresent(String.self, forKey: .refilledAt)
        self.coveredMarketIds = rawCovered
        self.sections = decodedSections
        self.members = derivedMembers
        let servedMarketCount = try c.decodeIfPresent(Int.self, forKey: .marketCount)
        self.marketCount = servedMarketCount ?? (!derivedMembers.isEmpty ? derivedMembers.count : rawCovered.count)
        self.sectionCount = try c.decodeIfPresent(Int.self, forKey: .sectionCount) ?? decodedSections.count
        self.variants = try c.decodeIfPresent([String].self, forKey: .variants) ?? []
    }

    private enum CodingKeys: String, CodingKey {
        case kitPageVersion
        case slug
        case kind
        case questionKind
        case title
        case kicker
        case caption
        case refilledAt
        case marketCount
        case sectionCount
        case variants
        case coveredMarketIds
        case sections
        case members
    }

    func matches(slug requestedSlug: String) -> Bool {
        LiveCollectionSlugMatcher16165.matches(
            collectionSlug: slug,
            questionKind: questionKind,
            requestedSlug: requestedSlug
        )
    }

    private static func parseExplicitMembers(_ rawMembers: [LiveCollectionRawMember16165]?) -> [LiveCollectionMember16165]? {
        guard let rawMembers else { return nil }
        var seen = Set<Int>()
        var out: [LiveCollectionMember16165] = []
        for raw in rawMembers {
            guard let id = raw.id ?? raw.marketId, id > 0 else { continue }
            let rawName = (raw.name ?? raw.title ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
            guard !rawName.isEmpty, seen.insert(id).inserted else { continue }
            let priceLabel = LiveCollectionPriceFormatter16165.formatMemberPrice(
                probability: raw.probability,
                renderedPercent: raw.resolvedRenderedPercent,
                outcomeId: raw.outcomeId,
                primaryOutcomeId: raw.primaryOutcomeId,
                outcomes: raw.outcomes
            )
            out.append(LiveCollectionMember16165(id: id, name: rawName, priceLabel: priceLabel))
        }
        return out.isEmpty ? nil : out
    }

    private static func findPercentNumberMark(in marks: [KitV1Mark]) -> KitV1NumberMark? {
        for mark in marks {
            if case .number(let n) = mark, n.unit == .percent {
                return n
            }
        }
        return nil
    }

    private static func firstWordText(in marks: [KitV1Mark], excludingRank: Bool = false) -> String? {
        for mark in marks {
            if case .word(let w) = mark {
                if excludingRank && w.style == .rank { continue }
                let trimmed = w.text.trimmingCharacters(in: .whitespacesAndNewlines)
                if !trimmed.isEmpty {
                    return trimmed
                }
            }
        }
        return nil
    }

    static func extractMembers(from sections: [KitV1CardSpec]) -> [LiveCollectionMember16165] {
        var seen = Set<Int>()
        var out: [LiveCollectionMember16165] = []

        func consider(name: String?, marketId: Int?, numberMark: KitV1NumberMark?) {
            guard let marketId, marketId > 0,
                  let rawName = name?.trimmingCharacters(in: .whitespacesAndNewlines),
                  !rawName.isEmpty,
                  seen.insert(marketId).inserted else {
                return
            }
            let priceLabel = numberMark?.safeDisplayText ?? LiveCollectionPriceFormatter16165.noReading
            out.append(LiveCollectionMember16165(id: marketId, name: rawName, priceLabel: priceLabel))
        }

        for section in sections {
            switch section.body {
            case .stack(let stackBody):
                for item in stackBody.items {
                    let marketId = (item.route?.kind == .market ? item.route?.id : nil) ?? item.provenance?.marketId
                    let name = firstWordText(in: item.marks)
                    let pctMark = findPercentNumberMark(in: item.marks)
                    consider(name: name, marketId: marketId, numberMark: pctMark)
                }
            case .grid(let gridBody):
                for row in gridBody.rows {
                    let name = firstWordText(in: row.leading, excludingRank: true)
                    var marketId: Int?
                    var pctMark: KitV1NumberMark?
                    for cell in row.cells {
                        if marketId == nil {
                            marketId = cell.provenance?.marketId ?? (cell.route?.kind == .market ? cell.route?.id : nil)
                        }
                        if pctMark == nil {
                            pctMark = findPercentNumberMark(in: cell.marks)
                        }
                    }
                    consider(name: name, marketId: marketId, numberMark: pctMark)
                }
            case .axis(let axisBody):
                for series in axisBody.series ?? [] {
                    let name = firstWordText(in: series.leading ?? [])
                    var marketId: Int?
                    for mark in series.marks {
                        if case .dot(let dot) = mark, let dotMarketId = dot.provenance?.marketId {
                            marketId = dotMarketId
                            break
                        }
                    }
                    let pctMark = findPercentNumberMark(in: series.marks)
                    consider(name: name, marketId: marketId, numberMark: pctMark)
                }
            case .calendar:
                break
            }
        }

        return out
    }
}

nonisolated struct LiveSetsEnvelope16165: Decodable, Equatable, Sendable {
    let kitPageVersion: Int
    let status: LiveSetsEnvelopeStatus16165
    let refilledAt: String?
    let count: Int?
    let collections: [LiveKeptCollection16165]

    static let empty = LiveSetsEnvelope16165(
        kitPageVersion: 1,
        status: .empty,
        refilledAt: nil,
        count: 0,
        collections: []
    )

    init(
        kitPageVersion: Int = 1,
        status: LiveSetsEnvelopeStatus16165,
        refilledAt: String? = nil,
        count: Int? = nil,
        collections: [LiveKeptCollection16165] = []
    ) {
        self.kitPageVersion = kitPageVersion
        if status == .live && collections.isEmpty {
            self.status = .empty
        } else {
            self.status = status
        }
        self.refilledAt = refilledAt
        self.count = count
        self.collections = collections
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        let rawStatus = try c.decode(LiveSetsEnvelopeStatus16165.self, forKey: .status)
        let refilledAt = try c.decodeIfPresent(String.self, forKey: .refilledAt)
        let version = try c.decodeIfPresent(Int.self, forKey: .kitPageVersion) ?? 1
        let rawCount = try c.decodeIfPresent(Int.self, forKey: .count)

        if rawStatus == .unavailable || rawStatus == .empty || rawStatus == .notAvailable || rawStatus == .stale {
            self.init(
                kitPageVersion: version,
                status: rawStatus,
                refilledAt: refilledAt,
                count: rawCount,
                collections: []
            )
            return
        }

        let lossyCollections = try c.decodeIfPresent([LossyDecodable16165<LiveKeptCollection16165>].self, forKey: .collections) ?? []
        let parsed = lossyCollections.compactMap(\.value)
        self.init(
            kitPageVersion: version,
            status: rawStatus,
            refilledAt: refilledAt,
            count: rawCount,
            collections: parsed
        )
    }

    private enum CodingKeys: String, CodingKey {
        case kitPageVersion
        case status
        case refilledAt
        case count
        case collections
    }

    func findCollection(matchingSlug slug: String) -> LiveKeptCollection16165? {
        collections.first { $0.matches(slug: slug) }
    }
}
