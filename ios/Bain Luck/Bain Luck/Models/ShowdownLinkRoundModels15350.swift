import Foundation

/// Public card snapshot returned by `/api/guess/showdown/rounds` (#15350).
/// `answer` stays nil before the caller submits a seat; after submission,
/// the server populates every card's frozen `answer` (`5...95`).
nonisolated struct ShowdownLinkPublicCard15350: Codable, Equatable, Hashable, Identifiable, Sendable {
    let id: String
    let cardId: Int
    let prompt: String
    let sub: String
    let topic: String
    let emoji: String
    let answer: Int?

    enum CodingKeys: String, CodingKey {
        case id
        case cardId = "card_id"
        case prompt
        case sub
        case topic
        case emoji
        case answer
    }

    var isServedCardId: Bool {
        RodeoCard14919.isServedCardId(id)
    }
}

/// Server-dealt 10-card round created by `POST /api/guess/showdown/rounds` (Call 273).
/// Answers and Pure Luck draws are strictly absent until an entry is submitted.
nonisolated struct ShowdownLinkRoundCreateResponse15350: Codable, Equatable, Sendable {
    let roundCode: String
    let sharePath: String
    let cards: [ShowdownLinkPublicCard15350]
    let createdAt: String
    let expiresAt: String

    enum CodingKeys: String, CodingKey {
        case roundCode = "round_code"
        case sharePath = "share_path"
        case cards
        case createdAt = "created_at"
        case expiresAt = "expires_at"
    }
}

/// Request body for `POST /api/guess/showdown/rounds`.
nonisolated struct ShowdownLinkRoundCreateRequest15350: Encodable, Sendable {
    let createKey: String

    enum CodingKeys: String, CodingKey {
        case createKey = "create_key"
    }
}

/// Request body for `POST /api/guess/showdown/rounds/{round_code}/entries`.
nonisolated struct ShowdownLinkEntrySubmission15350: Encodable, Sendable {
    let nickname: String
    let guesses: [Int]
    let seatToken: String

    enum CodingKeys: String, CodingKey {
        case nickname
        case guesses
        case seatToken = "seat_token"
    }
}

/// Seat entry in a link-shared Showdown round (`guesses` nil until caller submits).
nonisolated struct ShowdownLinkSeatView15350: Codable, Equatable, Identifiable, Sendable {
    let seatNumber: Int
    let nickname: String
    let guesses: [Int]?
    let submittedAt: String

    var id: Int { seatNumber }

    enum CodingKeys: String, CodingKey {
        case seatNumber = "seat_number"
        case nickname
        case guesses
        case submittedAt = "submitted_at"
    }
}

/// One row of Decision `743: A` standings returned inside `ShowdownLinkResult15350`.
nonisolated struct ShowdownLinkRankingRow15350: Codable, Equatable, Identifiable, Sendable {
    let seatNumber: Int
    let nickname: String
    let cardsWon: Int
    let totalMiss: Int

    var id: Int { seatNumber }

    enum CodingKeys: String, CodingKey {
        case seatNumber = "seat_number"
        case nickname
        case cardsWon = "cards_won"
        case totalMiss = "total_miss"
    }
}

nonisolated struct ShowdownLinkPureLuckSummary15350: Codable, Equatable, Sendable {
    let totalMiss: Int

    enum CodingKeys: String, CodingKey {
        case totalMiss = "total_miss"
    }
}

/// Decision `743: A` round summary returned once the viewer holds a submitted seat.
nonisolated struct ShowdownLinkResult15350: Codable, Equatable, Sendable {
    let rankings: [ShowdownLinkRankingRow15350]
    let winnerSeatNumbers: [Int]
    let isTie: Bool
    let pureLuck: ShowdownLinkPureLuckSummary15350

    enum CodingKeys: String, CodingKey {
        case rankings
        case winnerSeatNumbers = "winner_seat_numbers"
        case isTie = "is_tie"
        case pureLuck = "pure_luck"
    }
}

/// Payload from `GET /api/guess/showdown/rounds/{round_code}` and
/// `POST /api/guess/showdown/rounds/{round_code}/entries`.
nonisolated struct ShowdownLinkRoundState15350: Codable, Equatable, Sendable {
    let roundCode: String
    let sharePath: String
    let createdAt: String
    let expiresAt: String
    let seatCount: Int
    let seatsRemaining: Int
    let viewerSeat: Int?
    let cards: [ShowdownLinkPublicCard15350]
    let luckGuesses: [Int]?
    let seats: [ShowdownLinkSeatView15350]
    let result: ShowdownLinkResult15350?
    let rematchRoundCode: String?

    enum CodingKeys: String, CodingKey {
        case roundCode = "round_code"
        case sharePath = "share_path"
        case createdAt = "created_at"
        case expiresAt = "expires_at"
        case seatCount = "seat_count"
        case seatsRemaining = "seats_remaining"
        case viewerSeat = "viewer_seat"
        case cards
        case luckGuesses = "luck_guesses"
        case seats
        case result
        case rematchRoundCode = "rematch_round_code"
    }
}

/// Response payload from `POST /api/guess/showdown/rounds/{round_code}/rematch`.
nonisolated struct ShowdownLinkRematchResponse15350: Codable, Equatable, Sendable {
    let roundCode: String
    let sharePath: String
    let parentRoundCode: String
    let createdAt: String
    let expiresAt: String

    enum CodingKeys: String, CodingKey {
        case roundCode = "round_code"
        case sharePath = "share_path"
        case parentRoundCode = "parent_round_code"
        case createdAt = "created_at"
        case expiresAt = "expires_at"
    }
}

/// Local persisted record for a link-shared Showdown round on this device (#15350).
/// `seatToken` is persisted before calling `POST /entries` so retries recover idempotently.
nonisolated struct ShowdownLinkSavedRound15350: Codable, Equatable, Identifiable, Sendable {
    var id: String { roundCode }

    let roundCode: String
    var sharePath: String
    var createKey: String
    var seatToken: String
    var hasSubmitted: Bool
    var nickname: String
    var cards: [ShowdownLinkPublicCard15350]
    var draftGuesses: [Int]
    var draftIndex: Int
    var createdAt: String
    var expiresAt: String
    var lastKnownSeatCount: Int
    var lastKnownSeatNames: [String]
    /// True when `nickname` came from an untouched automatic signed-in default (never explicitly edited).
    var nicknameWasAutomatic: Bool? = nil

    init(
        roundCode: String,
        sharePath: String,
        createKey: String,
        seatToken: String,
        hasSubmitted: Bool,
        nickname: String,
        cards: [ShowdownLinkPublicCard15350],
        draftGuesses: [Int],
        draftIndex: Int,
        createdAt: String,
        expiresAt: String,
        lastKnownSeatCount: Int,
        lastKnownSeatNames: [String],
        nicknameWasAutomatic: Bool? = nil
    ) {
        self.roundCode = roundCode
        self.sharePath = sharePath
        self.createKey = createKey
        self.seatToken = seatToken
        self.hasSubmitted = hasSubmitted
        self.nickname = nickname
        self.cards = cards
        self.draftGuesses = draftGuesses
        self.draftIndex = draftIndex
        self.createdAt = createdAt
        self.expiresAt = expiresAt
        self.lastKnownSeatCount = lastKnownSeatCount
        self.lastKnownSeatNames = lastKnownSeatNames
        self.nicknameWasAutomatic = nicknameWasAutomatic
    }
}

/// Typed failures for link-shared Showdown routes (`backend/app/routes/guess_showdown.py`).
nonisolated enum ShowdownLinkError15350: LocalizedError, Equatable, Sendable {
    case notFound(String?)
    case expired(String?)
    case conflict(String?)
    case validation(String?)
    case forbidden(String?)
    case rateLimited(String?, retryAfterSeconds: Int?)
    case unavailable(String?)
    case network
    case decoding

    var errorDescription: String? {
        switch self {
        case .notFound(let detail):
            return detail ?? ShowdownLinkCopy15350.notFoundMessage
        case .expired(let detail):
            return detail ?? ShowdownLinkCopy15350.expiredMessage
        case .conflict(let detail):
            return detail ?? ShowdownLinkCopy15350.roundFullMessage
        case .validation(let detail):
            return detail ?? "Please check your name and guesses."
        case .forbidden(let detail):
            return detail ?? "Submit your ten guesses before starting a rematch."
        case .rateLimited(let detail, _):
            return detail ?? ShowdownLinkCopy15350.rateLimitedMessage
        case .unavailable(let detail):
            return detail ?? ShowdownLinkCopy15350.unavailableMessage
        case .network:
            return ShowdownLinkCopy15350.networkErrorMessage
        case .decoding:
            return ShowdownLinkCopy15350.unavailableMessage
        }
    }
}

/// Network interface for link-shared Showdown routes (`backend/app/routes/guess_showdown.py`, #15350).
protocol ShowdownLinkRoundServiceProtocol15350: Sendable {
    func createShowdownLinkRound15350(createKey: String) async throws -> ShowdownLinkRoundCreateResponse15350
    func fetchShowdownLinkRound15350(roundCode: String, seatToken: String?) async throws -> ShowdownLinkRoundState15350
    func submitShowdownLinkEntry15350(roundCode: String, submission: ShowdownLinkEntrySubmission15350) async throws -> ShowdownLinkRoundState15350
    func createShowdownLinkRematch15350(roundCode: String, seatToken: String) async throws -> ShowdownLinkRematchResponse15350
}
