import Foundation

// MARK: - Paired-Metric Visual Forms (#12642 / #12577 / 168-A)

/// The two highest-graded native grouped-card looks from Look Sheet 2 (#12642).
nonisolated enum PairedVisualFormId: String, Codable, CaseIterable, Equatable, Sendable {
    case pairedBarsTop5Expandable = "paired_bars_top5_expandable"
    case podiumAndTiers = "podium_and_tiers"
}

/// Supported art slot shapes on paired-metric contender cards (#12642).
nonisolated enum PairedArtKind: String, Codable, Equatable, Sendable {
    case tmdbPoster = "tmdb_poster"
    case tmdbHeadshot = "tmdb_headshot"
    case espnTeamLogo = "espn_team_logo"
}

/// Dynamic key wrapper so `PairedMetricSet` decodes identically under both
/// `APIClient`'s `.convertFromSnakeCase` decoder and raw snake_case fixtures.
private nonisolated struct PairedCodingKey: CodingKey {
    var stringValue: String
    var intValue: Int? { nil }

    init(_ string: String) {
        self.stringValue = string
    }

    init?(stringValue: String) {
        self.stringValue = stringValue
    }

    init?(intValue: Int) {
        return nil
    }
}

private extension KeyedDecodingContainer where Key == PairedCodingKey {
    nonisolated func decodeFirst<T: Decodable>(_ type: T.Type, keys: [String]) -> T? {
        for raw in keys {
            let key = PairedCodingKey(raw)
            if contains(key), (try? decodeNil(forKey: key)) != true,
               let val = try? decode(T.self, forKey: key) {
                return val
            }
        }
        return nil
    }
}

/// Per-entry visual art metadata gated through `#7461` (`resolveKidSafeVisualArt`).
nonisolated struct PairedArtAsset: Decodable, Equatable, Sendable {
    let kind: PairedArtKind
    let url: String
    let tmdbId: Int?
    let posterPath: String?
    let profilePath: String?
    let genreIds: [Int]?
    let adult: Bool
    let kidSafeVetted: Bool

    init(
        kind: PairedArtKind,
        url: String,
        tmdbId: Int? = nil,
        posterPath: String? = nil,
        profilePath: String? = nil,
        genreIds: [Int]? = nil,
        adult: Bool = false,
        kidSafeVetted: Bool = true
    ) {
        self.kind = kind
        self.url = url
        self.tmdbId = tmdbId
        self.posterPath = posterPath
        self.profilePath = profilePath
        self.genreIds = genreIds
        self.adult = adult
        self.kidSafeVetted = kidSafeVetted
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: PairedCodingKey.self)
        let rawKind = c.decodeFirst(String.self, keys: ["kind"]) ?? PairedArtKind.tmdbPoster.rawValue
        self.kind = PairedArtKind(rawValue: rawKind) ?? .tmdbPoster
        self.url = c.decodeFirst(String.self, keys: ["url"]) ?? ""
        self.tmdbId = c.decodeFirst(Int.self, keys: ["tmdbId", "tmdb_id"])
        self.posterPath = c.decodeFirst(String.self, keys: ["posterPath", "poster_path"])
        self.profilePath = c.decodeFirst(String.self, keys: ["profilePath", "profile_path"])
        self.genreIds = c.decodeFirst([Int].self, keys: ["genreIds", "genre_ids"])
        self.adult = c.decodeFirst(Bool.self, keys: ["adult"]) ?? true
        self.kidSafeVetted = c.decodeFirst(Bool.self, keys: ["kidSafeVetted", "kid_safe_vetted"]) ?? false
    }
}

/// One contender in a paired-metric grouped card (Stage 1 + Stage 2, never blended with each other).
nonisolated struct PairedSubjectEntry: Decodable, Equatable, Identifiable, Sendable {
    let subjectKey: String
    let subject: String
    let detail: String
    let stage1MarketId: Int
    let stage1Outcome: String?
    let stage1Probability: Double?
    var stage1RenderedPercent: Int? = nil
    var stage1UnflooredPercent: Int? = nil
    /// `"yes"`, `"no"`, or `nil` while unsettled.
    let stage1SettledState: String?
    let stage1SourceMark: SourceMark?
    let stage2MarketId: Int
    let stage2Outcome: String?
    let stage2Probability: Double?
    var stage2RenderedPercent: Int? = nil
    let stage2SourceMark: SourceMark?
    let missingStage1Reason: String?
    let missingStage2Reason: String?
    let art: PairedArtAsset?

    var id: String { subjectKey }

    init(
        subjectKey: String,
        subject: String,
        detail: String,
        stage1MarketId: Int,
        stage1Outcome: String? = nil,
        stage1Probability: Double?,
        stage1SettledState: String? = nil,
        stage1SourceMark: SourceMark? = nil,
        stage2MarketId: Int,
        stage2Outcome: String? = nil,
        stage2Probability: Double?,
        stage2SourceMark: SourceMark? = nil,
        missingStage1Reason: String? = nil,
        missingStage2Reason: String? = nil,
        art: PairedArtAsset? = nil
    ) {
        self.subjectKey = subjectKey
        self.subject = subject
        self.detail = detail
        self.stage1MarketId = stage1MarketId
        self.stage1Outcome = stage1Outcome
        self.stage1Probability = stage1Probability
        self.stage1SettledState = stage1SettledState
        self.stage1SourceMark = stage1SourceMark
        self.stage2MarketId = stage2MarketId
        self.stage2Outcome = stage2Outcome
        self.stage2Probability = stage2Probability
        self.stage2SourceMark = stage2SourceMark
        self.missingStage1Reason = missingStage1Reason
        self.missingStage2Reason = missingStage2Reason
        self.art = art
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: PairedCodingKey.self)
        guard let subject = c.decodeFirst(String.self, keys: ["subject"]), !subject.isEmpty else {
            throw DecodingError.dataCorrupted(.init(codingPath: decoder.codingPath, debugDescription: "Missing paired entry subject"))
        }
        self.subject = subject
        self.subjectKey = c.decodeFirst(String.self, keys: ["subjectKey", "subject_key"]) ?? subject.lowercased()
        self.detail = c.decodeFirst(String.self, keys: ["detail"]) ?? ""
        self.stage1MarketId = c.decodeFirst(Int.self, keys: ["stage1MarketId", "stage_1_market_id"]) ?? 0
        self.stage1Outcome = c.decodeFirst(String.self, keys: ["stage1Outcome", "stage_1_outcome"])
        self.stage1Probability = c.decodeFirst(Double.self, keys: ["stage1Probability", "stage_1_probability"])
        self.stage1RenderedPercent = c.decodeFirst(Int.self, keys: ["stage1RenderedPercent", "stage_1_rendered_percent"])
        self.stage1UnflooredPercent = c.decodeFirst(Int.self, keys: ["stage1UnflooredPercent", "stage_1_unfloored_percent"])
        self.stage1SettledState = c.decodeFirst(String.self, keys: ["stage1SettledState", "stage_1_settled_state"])
        self.stage1SourceMark = c.decodeFirst(SourceMark.self, keys: ["stage1SourceMark", "stage_1_source_mark"])
        self.stage2MarketId = c.decodeFirst(Int.self, keys: ["stage2MarketId", "stage_2_market_id"]) ?? 0
        self.stage2Outcome = c.decodeFirst(String.self, keys: ["stage2Outcome", "stage_2_outcome"])
        self.stage2Probability = c.decodeFirst(Double.self, keys: ["stage2Probability", "stage_2_probability"])
        self.stage2RenderedPercent = c.decodeFirst(Int.self, keys: ["stage2RenderedPercent", "stage_2_rendered_percent"])
        self.stage2SourceMark = c.decodeFirst(SourceMark.self, keys: ["stage2SourceMark", "stage_2_source_mark"])
        self.missingStage1Reason = c.decodeFirst(String.self, keys: ["missingStage1Reason", "missing_stage_1_reason"])
        self.missingStage2Reason = c.decodeFirst(String.self, keys: ["missingStage2Reason", "missing_stage_2_reason"])
        self.art = c.decodeFirst(PairedArtAsset.self, keys: ["art"])
    }
}

/// Source-market metadata on a paired-metric set (`stage_1_market` / `stage_2_market` in #12849).
nonisolated struct PairedStageMarketRef: Decodable, Equatable, Sendable {
    let id: Int
    let name: String?
    let companionPolymarketId: Int?

    init(id: Int, name: String? = nil, companionPolymarketId: Int? = nil) {
        self.id = id
        self.name = name
        self.companionPolymarketId = companionPolymarketId
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: PairedCodingKey.self)
        guard let id = c.decodeFirst(Int.self, keys: ["id"]), id > 0 else {
            throw DecodingError.dataCorrupted(.init(codingPath: decoder.codingPath, debugDescription: "Missing stage market id"))
        }
        self.id = id
        let decodedName = c.decodeFirst(String.self, keys: ["name"])?.trimmingCharacters(in: .whitespacesAndNewlines)
        self.name = decodedName?.isEmpty == true ? nil : decodedName
        self.companionPolymarketId = c.decodeFirst(Int.self, keys: ["companionPolymarketId", "companion_polymarket_id"])
    }
}

/// Complete paired-metric grouped card payload (#12642 / #12577).
nonisolated struct PairedMetricSet: Decodable, Equatable, Identifiable, Sendable {
    let setId: String
    let category: String
    let kicker: String
    let title: String
    let subtitle: String
    let stage1Label: String
    let stage2Label: String
    let stage1SettledYesLabel: String
    let stage1SettledNoLabel: String
    let entries: [PairedSubjectEntry]
    let preferredVisualForm: String?
    let stage1Market: PairedStageMarketRef?
    let stage2Market: PairedStageMarketRef?
    let stage1Settled: Bool

    var id: String { setId }

    var primaryStage1MarketId: Int? {
        if let mid = stage1Market?.id, mid > 0 { return mid }
        return entries.first(where: { $0.stage1MarketId > 0 })?.stage1MarketId
    }

    var primaryStage2MarketId: Int? {
        if let mid = stage2Market?.id, mid > 0 { return mid }
        return entries.first(where: { $0.stage2MarketId > 0 })?.stage2MarketId
    }

    var coveredMarketIds: Set<Int> {
        var ids = Set<Int>()
        if let s1 = stage1Market?.id, s1 > 0 { ids.insert(s1) }
        if let comp = stage1Market?.companionPolymarketId, comp > 0 { ids.insert(comp) }
        if let s2 = stage2Market?.id, s2 > 0 { ids.insert(s2) }
        for entry in entries {
            if entry.stage1MarketId > 0 { ids.insert(entry.stage1MarketId) }
            if entry.stage2MarketId > 0 { ids.insert(entry.stage2MarketId) }
        }
        return ids
    }

    var usesTMDBArt: Bool {
        entries.contains { entry in
            guard let kind = entry.art?.kind else { return false }
            return kind == .tmdbPoster || kind == .tmdbHeadshot
        }
    }

    init(
        setId: String,
        category: String,
        kicker: String,
        title: String,
        subtitle: String,
        stage1Label: String,
        stage2Label: String,
        stage1SettledYesLabel: String,
        stage1SettledNoLabel: String,
        entries: [PairedSubjectEntry],
        preferredVisualForm: String? = nil,
        stage1Market: PairedStageMarketRef? = nil,
        stage2Market: PairedStageMarketRef? = nil,
        stage1Settled: Bool = false
    ) {
        self.setId = setId
        self.category = category
        self.kicker = kicker
        self.title = title
        self.subtitle = subtitle
        self.stage1Label = stage1Label
        self.stage2Label = stage2Label
        self.stage1SettledYesLabel = stage1SettledYesLabel
        self.stage1SettledNoLabel = stage1SettledNoLabel
        self.entries = entries
        self.preferredVisualForm = preferredVisualForm
        self.stage1Market = stage1Market
        self.stage2Market = stage2Market
        self.stage1Settled = stage1Settled
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: PairedCodingKey.self)
        guard let setId = c.decodeFirst(String.self, keys: ["setId", "set_id"]), !setId.isEmpty,
              let title = c.decodeFirst(String.self, keys: ["title"]), !title.isEmpty else {
            throw DecodingError.dataCorrupted(.init(codingPath: decoder.codingPath, debugDescription: "Missing set_id or title on PairedMetricSet"))
        }
        self.setId = setId
        self.category = c.decodeFirst(String.self, keys: ["category"]) ?? "entertainment"
        self.kicker = c.decodeFirst(String.self, keys: ["kicker"]) ?? ""
        self.title = title
        self.subtitle = c.decodeFirst(String.self, keys: ["subtitle"]) ?? ""
        self.stage1Label = c.decodeFirst(String.self, keys: ["stage1Label", "stage_1_label"]) ?? "Qualified"
        self.stage2Label = c.decodeFirst(String.self, keys: ["stage2Label", "stage_2_label"]) ?? "Wins"
        self.stage1SettledYesLabel = c.decodeFirst(String.self, keys: ["stage1SettledYesLabel", "stage_1_settled_yes_label"]) ?? self.stage1Label
        self.stage1SettledNoLabel = c.decodeFirst(String.self, keys: ["stage1SettledNoLabel", "stage_1_settled_no_label"]) ?? "Eliminated"
        self.entries = c.decodeFirst([PairedSubjectEntry].self, keys: ["entries"]) ?? []
        self.preferredVisualForm = c.decodeFirst(String.self, keys: ["visualForm", "visual_form", "preferredVisualForm", "preferred_visual_form"])
        self.stage1Market = c.decodeFirst(PairedStageMarketRef.self, keys: ["stage1Market", "stage_1_market"])
        self.stage2Market = c.decodeFirst(PairedStageMarketRef.self, keys: ["stage2Market", "stage_2_market"])
        self.stage1Settled = c.decodeFirst(Bool.self, keys: ["stage1Settled", "stage_1_settled"]) ?? false
    }
}
