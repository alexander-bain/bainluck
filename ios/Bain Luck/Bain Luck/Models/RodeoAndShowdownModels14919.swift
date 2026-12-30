import Foundation

/// Topic categories matching `frontend/lib/guess/rodeo.ts` (`RODEO_TOPICS`) and `/api/guess/rodeo/cards` (#14919).
nonisolated enum RodeoTopic14919: String, CaseIterable, Codable, Equatable, Hashable, Sendable {
    case sports = "Sports"
    case screenAndMusic = "Screen and music"
    case spaceAndTech = "Space and tech"
    case worldAndMoney = "World and money"

    /// The name a reader sees (#15557). The raw value stays the stored and served name, so plays
    /// already saved keep their topic. Same words as `topicLabel` in `frontend/lib/guess/rodeo.ts`.
    var label: String {
        self == .screenAndMusic ? "Movies, TV and music" : rawValue
    }

    /// The same for a topic that arrives as plain text; one this build does not know prints as sent.
    static func label(forServed topic: String) -> String {
        RodeoTopic14919(rawValue: topic)?.label ?? topic
    }
}

/// Recursive JSON value for arbitrary `tags` metadata dictionaries returned by `/api/guess/rodeo/cards`.
nonisolated enum RodeoTagValue14919: Codable, Equatable, Hashable, Sendable {
    case string(String)
    case int(Int)
    case double(Double)
    case bool(Bool)
    case array([RodeoTagValue14919])
    case object([String: RodeoTagValue14919])
    case null

    init(from decoder: Decoder) throws {
        let container = try decoder.singleValueContainer()
        if container.decodeNil() {
            self = .null
        } else if let boolValue = try? container.decode(Bool.self) {
            self = .bool(boolValue)
        } else if let intValue = try? container.decode(Int.self) {
            self = .int(intValue)
        } else if let doubleValue = try? container.decode(Double.self) {
            self = .double(doubleValue)
        } else if let stringValue = try? container.decode(String.self) {
            self = .string(stringValue)
        } else if let arrayValue = try? container.decode([RodeoTagValue14919].self) {
            self = .array(arrayValue)
        } else if let objectValue = try? container.decode([String: RodeoTagValue14919].self) {
            self = .object(objectValue)
        } else {
            throw DecodingError.dataCorruptedError(in: container, debugDescription: "Unsupported JSON tag value")
        }
    }

    func encode(to encoder: Encoder) throws {
        var container = encoder.singleValueContainer()
        switch self {
        case let .string(value):
            try container.encode(value)
        case let .int(value):
            try container.encode(value)
        case let .double(value):
            try container.encode(value)
        case let .bool(value):
            try container.encode(value)
        case let .array(value):
            try container.encode(value)
        case let .object(value):
            try container.encode(value)
        case .null:
            try container.encodeNil()
        }
    }
}

/// One slider card in the Rodeo / Showdown deck (#14919).
nonisolated struct RodeoCard14919: Codable, Equatable, Hashable, Identifiable, Sendable {
    let id: String
    let cardId: Int?
    let marketId: Int?
    let outcomeId: Int?
    let topic: RodeoTopic14919
    let prompt: String
    let sub: String
    let answer: Int
    let tags: [String: RodeoTagValue14919]?
    let version: Int?
    let cluster: String?

    enum CodingKeys: String, CodingKey {
        case id
        case cardId = "card_id"
        case marketId = "market_id"
        case outcomeId = "outcome_id"
        case topic
        case prompt
        case sub
        case answer
        case tags
        case version
        case cluster
    }

    init(
        id: String,
        cardId: Int? = nil,
        marketId: Int? = nil,
        outcomeId: Int? = nil,
        topic: RodeoTopic14919,
        prompt: String,
        sub: String,
        answer: Int,
        tags: [String: RodeoTagValue14919]? = nil,
        version: Int? = nil,
        cluster: String? = nil
    ) {
        self.id = id
        self.cardId = cardId
        self.marketId = marketId
        self.outcomeId = outcomeId
        self.topic = topic
        self.prompt = prompt
        self.sub = sub
        self.answer = answer
        self.tags = tags
        self.version = version
        self.cluster = cluster
    }

    /// Opaque Call 384 cluster key: explicit `cluster` (event > market group > market),
    /// else `marketId`, else `id` (matching `_deal_card_fields` in `guess_rodeo_rules.py`).
    var dealCluster14919: String {
        if let cluster, !cluster.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
            return cluster
        }
        if let marketId {
            return String(marketId)
        }
        return id
    }

    /// True when this card carries a served Rodeo/Showdown ID (`srv-<digits>`, matching
    /// `_RODEO_CARD_ID_RE` on `POST /api/guess/rate` and `isServedRodeoCardId` on web).
    var isServedCardId: Bool {
        Self.isServedCardId(id)
    }

    static func isServedCardId(_ cardId: String) -> Bool {
        let trimmed = cardId.trimmingCharacters(in: .whitespacesAndNewlines)
        return trimmed.range(of: #"^srv-\d+$"#, options: .regularExpression) != nil
    }
}

/// Response payload from `GET /api/guess/rodeo/cards` (#14919).
/// Decodes `cards` element-by-element so one unreadable card never breaks the whole deck.
nonisolated struct RodeoCardsResponse14919: Codable, Equatable, Sendable {
    let cards: [RodeoCard14919]
    let readAt: String
    let count: Int
    let byTopic: [String: Int]
    let minPercent: Int
    let maxPercent: Int
    let readyForSwitch: Bool

    enum CodingKeys: String, CodingKey {
        case cards
        case readAt = "read_at"
        case count
        case byTopic = "by_topic"
        case minPercent = "min_percent"
        case maxPercent = "max_percent"
        case readyForSwitch = "ready_for_switch"
    }

    init(
        cards: [RodeoCard14919],
        readAt: String,
        count: Int,
        byTopic: [String: Int],
        minPercent: Int,
        maxPercent: Int,
        readyForSwitch: Bool
    ) {
        self.cards = cards
        self.readAt = readAt
        self.count = count
        self.byTopic = byTopic
        self.minPercent = minPercent
        self.maxPercent = maxPercent
        self.readyForSwitch = readyForSwitch
    }

    init(from decoder: Decoder) throws {
        let container = try decoder.container(keyedBy: CodingKeys.self)
        var cardsContainer = try container.nestedUnkeyedContainer(forKey: .cards)
        var decodedCards: [RodeoCard14919] = []
        while !cardsContainer.isAtEnd {
            do {
                decodedCards.append(try cardsContainer.decode(RodeoCard14919.self))
            } catch {
                // Skip malformed or unknown-topic cards rather than dropping the whole deck (#14980 / #14973).
                _ = try? cardsContainer.decode(RodeoTagValue14919.self)
            }
        }
        self.cards = decodedCards
        self.readAt = try container.decode(String.self, forKey: .readAt)
        self.count = try container.decode(Int.self, forKey: .count)
        self.byTopic = try container.decode([String: Int].self, forKey: .byTopic)
        self.minPercent = try container.decode(Int.self, forKey: .minPercent)
        self.maxPercent = try container.decode(Int.self, forKey: .maxPercent)
        self.readyForSwitch = try container.decode(Bool.self, forKey: .readyForSwitch)
    }
}

/// One card a player has answered in the Rodeo (#14919).
nonisolated struct RodeoPlay14919: Codable, Equatable, Hashable, Sendable {
    let cardId: String
    let topic: RodeoTopic14919
    let answer: Int
    let guess: Int
}

nonisolated struct RodeoTopicLine14919: Codable, Equatable, Sendable {
    let topic: RodeoTopic14919
    let cards: Int
    let averageMiss: Double
}

nonisolated enum RodeoLean14919: String, Codable, Equatable, Sendable {
    case high
    case low
}

nonisolated struct RodeoLeanLine14919: Codable, Equatable, Sendable {
    let lean: RodeoLean14919
    let by: Double
    let cards: Int
}

nonisolated enum RodeoRangeName14919: String, CaseIterable, Codable, Equatable, Sendable {
    case longShots = "long shots"
    case tossUps = "toss-ups"
    case favorites = "favorites"
}

nonisolated struct RodeoRangeLine14919: Codable, Equatable, Sendable {
    let range: RodeoRangeName14919
    let cards: Int
    let averageMiss: Double
    let signed: Double
}

nonisolated struct RodeoResume14919: Codable, Equatable, Sendable {
    let run: Int
    let best: Int
    let order: [Int]
}

/// One player seat (human or Pure Luck) in Showdown (#14919).
nonisolated struct ShowdownSeat14919: Codable, Equatable, Sendable {
    let name: String
    let misses: [Int]
    let isLuck: Bool
}

nonisolated struct ShowdownStanding14919: Codable, Equatable, Sendable {
    let seat: Int
    let name: String
    let isLuck: Bool
    let average: Double?
    let last: Int?
}
