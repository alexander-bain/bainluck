import Foundation

// MARK: - Native Discover Labeling

nonisolated struct DiscoverLabelingFeedResponse: Decodable, Sendable {
    let feedRequestId: String?
    let debugItems: [DiscoverLabelingDebugItem]
    let total: Int
    let limit: Int
    let offset: Int
    let hasMore: Bool
    let reviewedFilter: DiscoverLabelingReviewedFilter?

    private enum CodingKeys: String, CodingKey {
        case feedRequestId, debugItems, items, total, totalAvailable, limit, offset, hasMore, reviewedFilter
    }

    init(from decoder: Decoder) throws {
        let container = try decoder.container(keyedBy: CodingKeys.self)
        feedRequestId = try container.decodeIfPresent(String.self, forKey: .feedRequestId)
        debugItems = try container.decodeIfPresent([DiscoverLabelingDebugItem].self, forKey: .debugItems)
            ?? container.decodeIfPresent([DiscoverLabelingDebugItem].self, forKey: .items)
            ?? []
        total = try container.decodeIfPresent(Int.self, forKey: .total)
            ?? container.decodeIfPresent(Int.self, forKey: .totalAvailable)
            ?? debugItems.count
        limit = try container.decodeIfPresent(Int.self, forKey: .limit) ?? debugItems.count
        offset = try container.decodeIfPresent(Int.self, forKey: .offset) ?? 0
        hasMore = try container.decodeIfPresent(Bool.self, forKey: .hasMore) ?? false
        reviewedFilter = try container.decodeIfPresent(DiscoverLabelingReviewedFilter.self, forKey: .reviewedFilter)
    }
}

nonisolated struct DiscoverLabelingReviewedFilter: Decodable, Sendable {
    let enabled: Bool
    let reviewer: String?
    let surface: String?
    let reviewedKeyCount: Int
    let filteredCount: Int
}

nonisolated struct DiscoverLabelingDebugItem: Decodable, Identifiable, Sendable {
    let rank: Int
    let type: String
    let id: Int?
    let score: Double
    let name: String
    let category: String
    let archetype: String?
    let source: String?
    let stratum: String?
    let selectionReason: String?
    let headline: String?
    let reason: String?
    let context: String?
    let hookDescription: String?
    let imageUrl: String?
    let hook: Bool?
    let image: Bool?
    let explanationOk: Bool?
    let qualityClass: String?
    let familyKey: String?
    let storyKey: String?
    let groupId: String?
    let renderedProbability: Double?
    let topOutcomes: [DiscoverLabelingOutcome]?
    let reasons: [String]?
    /// `card_fingerprint` — the server's opaque digest of the card THIS payload
    /// rendered (#1933). The app never computes it and never inspects it; it
    /// round-trips the string to `POST /api/admin/ranking-judgments`, where the
    /// card is re-derived from live rows and the judgment is refused with a 409
    /// if the question re-priced while it was on screen.
    ///
    /// Optional so an older server (or a payload from before the gate) decodes
    /// rather than throwing — but see `RankingJudgmentRequest.cardFingerprint`:
    /// this app always SENDS the key once it has one, and sending the key is
    /// what asks the server to gate.
    let cardFingerprint: String?

    /// `commence_time` — WHEN the thing being priced happens (#2060 item 2).
    ///
    /// The card used to carry only `resolution_date`, and on a Kalshi game market
    /// that is the CLOSE time rather than the start (gotcha #14) — so the single
    /// temporal fact on screen was the wrong one, and Alex's report was simply
    /// "a probability is ungradeable without a when".
    ///
    /// Optional: 3 of 50,779 open markets genuinely have no commence time, and a
    /// missing one must render as absent rather than as a guess.
    let commenceTime: String?

    /// `resolution_date` — kept beside `commenceTime` rather than replaced by it.
    /// They answer different questions and the card now shows both.
    let resolutionDate: String?

    /// `name_at_source` — what the provider actually shipped, before #2060's
    /// truncation repair rewrote `name`. Carried so a repair can be audited; a
    /// repair that silently replaces its input is indistinguishable from a
    /// corruption.
    let nameAtSource: String?

    var stableId: String {
        "\(type)-\(id.map(String.init) ?? name)-\(rank)"
    }
}

nonisolated struct DiscoverLabelingOutcome: Codable, Sendable {
    let name: String?
    let probability: Double?
    let currentProbability: Double?
    /// `probability_change_24h`. See `TolerantNumeric`.
    ///
    /// This is the one affected type with an encode path: it rides inside
    /// `DiscoverLabelingCardSnapshot` to `POST /api/admin/judgments`. That
    /// endpoint stores `top_outcomes` opaquely (`_normalize_card_snapshot`
    /// reads no inner key), so the encoded spelling is storage, not a contract —
    /// but it must round-trip back into this same property, which it does.
    @TolerantNumeric var probabilityChange24h: Double?

    /// `rendered_percent` — the whole percent the SERVER rendered for this
    /// outcome (#2060).
    ///
    /// Served rather than re-derived here. The server has to compute it anyway
    /// for the card fingerprint, and a client that recomputes it is a client that
    /// can disagree with the digest gating its own write: after the card rule, a
    /// complement pair summing to 1.01 renders 70/30, so re-rounding the raw
    /// leader would print 71 against a digest taken over 70 and refuse the
    /// judgment for a drift nobody could see.
    ///
    /// Optional, so a payload from a pre-#2060 server decodes and the view falls
    /// back to `renderedCardPercents` locally.
    ///
    /// `var` with a default rather than `let`: these are TRAILING additions to a
    /// struct whose memberwise initialiser is called by existing tests with the
    /// old four-argument arity. A `let` would have broken those call sites, and a
    /// `let` WITH a default is excluded from the synthesised `init(from:)`
    /// entirely — it would silently never decode. `var x = nil` keeps both.
    var renderedPercent: Int? = nil

    /// `name_at_source` — the provider's text before the truncation repair.
    var nameAtSource: String? = nil

    private enum CodingKeys: String, CodingKey {
        case name, probability, currentProbability
        case renderedPercent, nameAtSource
        case probabilityChange24h = "probabilityChange24H"
    }
}

nonisolated struct DiscoverLabelingCardSnapshot: Encodable, Sendable {
    let schemaVersion: String
    let batchId: String
    let feedRequestId: String?
    let rank: Int
    let itemType: String
    let itemId: Int?
    let marketId: Int?
    let eventId: Int?
    let name: String
    let source: String?
    let category: String
    let archetype: String?
    let qualityClass: String?
    let headline: String?
    let reason: String?
    let context: String?
    let hookDescription: String?
    let imageUrl: String?
    let storyKey: String?
    let familyKey: String?
    let groupId: String?
    let score: Double
    let renderedProbability: Double?
    let topOutcomes: [DiscoverLabelingOutcome]
    let reasons: [String]
    let hasHook: Bool
    let hasImage: Bool
    let explanationOk: Bool
}

nonisolated struct RankingJudgmentRequest: Encodable, Sendable {
    let secret: String?
    let surface: String
    let rankSeen: Int
    let itemType: String
    let marketId: Int?
    let eventId: Int?
    let marketName: String
    let label: String
    let reasonTags: [String]
    let betterThan: String?
    let worseThan: String?
    let notes: String?
    let scoreAtReview: Double
    let categoryAtReview: String
    let archetypeAtReview: String?
    let qualityClassAtReview: String?
    let headlineAtReview: String?
    let feedRequestId: String?
    let cardSnapshot: DiscoverLabelingCardSnapshot
    let reviewer: String
    /// Echoed verbatim from `DiscoverLabelingDebugItem.cardFingerprint`.
    ///
    /// ** SENDING THE KEY IS THE CAPABILITY DECLARATION, so it is NOT an
    /// Optional. ** The server distinguishes three things: key absent (a build
    /// that predates the gate — written unbound, stamped and counted), key
    /// present but empty (a gate-aware build that had no digest — refused, with
    /// "reload" as the remedy), and key present with a value (gated). Swift's
    /// synthesised `Encodable` emits `encodeIfPresent` for Optionals, which OMITS
    /// a nil key — so declaring this `String?` would make a gate-aware build
    /// indistinguishable from a pre-gate one on exactly the payloads where the
    /// digest is missing, i.e. the stale-read case the gate exists for.
    ///
    /// The caller passes `item.cardFingerprint ?? ""`. Empty is a real claim:
    /// "I honour the gate and I have nothing to bind."
    let cardFingerprint: String
}

nonisolated struct RankingJudgmentResponse: Decodable, Sendable {
    let status: String
    let id: Int
    let label: String
}

nonisolated struct RankingJudgmentDeleteResponse: Decodable, Sendable {
    let status: String
    let id: Int
    let label: String?
}

/// The gold-set progress meter (#2060 item 4).
///
/// ** THE LEG THAT MATTERS IS `spreadMet`, NOT `total`. ** The Discover slate
/// turns over daily, so 250 labels from three sittings are 250 opinions about
/// three slates. Each leg carries its own flag rather than being folded into one
/// percentage, because the interesting failure (a big corpus, few days) and the
/// healthy state (a small corpus growing daily) produce almost the same
/// percentage.
nonisolated struct LabelingProgress: Decodable, Sendable {
    let total: Int
    let totalTarget: Int
    let totalMet: Bool
    let today: Int
    let dailyTarget: Int
    let dailyMet: Bool
    let distinctDays: Int
    let spreadTarget: Int
    let spreadMet: Bool
    let streak: Int
    let firstDay: String?
    let lastDay: String?
    /// The zone the day boundary is computed in — `America/Los_Angeles`.
    /// Carried so the surface can say so rather than implying the device's.
    let timezone: String?
}

// ── #2060 item 2: the card's WHEN, formatted ─────────────────────────────────

private let labelingISOParsers: [ISO8601DateFormatter] = {
    let plain = ISO8601DateFormatter()
    plain.formatOptions = [.withInternetDateTime]
    let fractional = ISO8601DateFormatter()
    fractional.formatOptions = [.withInternetDateTime, .withFractionalSeconds]
    return [plain, fractional]
}()

private let labelingDisplayFormatter: DateFormatter = {
    let f = DateFormatter()
    f.dateFormat = "EEE, MMM d 'at' h:mm a"
    return f
}()

/// `"2026-08-18T00:40:00+00:00"` -> `"Mon, Aug 17 at 5:40 PM"` (device timezone).
/// Returns nil for nil and for anything unparseable — never a placeholder date.
nonisolated func labelingShortDate(_ iso: String?) -> String? {
    guard let iso, !iso.isEmpty else { return nil }
    for parser in labelingISOParsers {
        if let date = parser.date(from: iso) {
            return labelingDisplayFormatter.string(from: date)
        }
    }
    return nil
}
