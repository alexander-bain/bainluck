import Foundation

// MARK: - Group Board API Models (`GET /api/guess/groups/{group_code}`, `POST /api/guess/groups/{group_code}/entries`)

/// One finished player entry returned by the daily game's group board endpoint.
nonisolated struct DailyGameGroupBoardEntry12619: Decodable, Sendable, Identifiable, Equatable {
    let entryId: Int
    let nickname: String
    let answers: [Int?]
    let stepTimes: [Int]
    let points: Int
    let stepPoints: [Int]
    let stepLabels: [String]
    let totalTimeSeconds: Int

    var id: Int { entryId }

    enum CodingKeys: String, CodingKey {
        case entryId = "entry_id"
        case nickname
        case answers
        case stepTimes = "step_times"
        case points
        case stepPoints = "step_points"
        case stepLabels = "step_labels"
        case totalTimeSeconds = "total_time_seconds"
    }

    init(
        entryId: Int,
        nickname: String,
        answers: [Int?] = [],
        stepTimes: [Int] = [],
        points: Int,
        stepPoints: [Int] = [],
        stepLabels: [String] = [],
        totalTimeSeconds: Int
    ) {
        self.entryId = entryId
        self.nickname = nickname
        self.answers = answers
        self.stepTimes = stepTimes
        self.points = points
        self.stepPoints = stepPoints
        self.stepLabels = stepLabels
        self.totalTimeSeconds = totalTimeSeconds
    }
}

/// Outer payload returned by `GET /api/guess/groups/{group_code}`, `POST /api/guess/groups/{group_code}/entries`,
/// and `PATCH /api/guess/groups/{group_code}/entries/{entry_id}`.
nonisolated struct DailyGameGroupBoardResponse12619: Decodable, Sendable, Equatable {
    let day: String
    let editionCode: String
    let packVersion: String?
    let groupCode: String
    let entries: [DailyGameGroupBoardEntry12619]
    let entryId: Int?
    let entryKey: String?

    enum CodingKeys: String, CodingKey {
        case day
        case editionCode = "edition_code"
        case packVersion = "pack_version"
        case groupCode = "group_code"
        case entries
        case entryId = "entry_id"
        case entryKey = "entry_key"
    }

    init(
        day: String,
        editionCode: String,
        groupCode: String,
        entries: [DailyGameGroupBoardEntry12619],
        entryId: Int? = nil,
        entryKey: String? = nil,
        packVersion: String? = nil
    ) {
        self.day = day
        self.editionCode = editionCode
        self.packVersion = packVersion
        self.groupCode = groupCode
        self.entries = entries
        self.entryId = entryId
        self.entryKey = entryKey
    }
}

/// Request body for `PATCH /api/guess/groups/{group_code}/entries/{entry_id}` (`#15642` Slice 4).
nonisolated struct DailyGameGroupEntryRename15642: Encodable, Sendable, Equatable {
    let entryKey: String
    let nickname: String

    enum CodingKeys: String, CodingKey {
        case entryKey = "entry_key"
        case nickname
    }
}

/// Request body for `POST /api/guess/groups/{group_code}/entries`.
nonisolated struct DailyGameGroupEntrySubmission12619: Encodable, Sendable, Equatable {
    let day: String?
    let nickname: String
    let answers: [Int?]
    let stepTimes: [Int]
    let packVersion: String?

    enum CodingKeys: String, CodingKey {
        case day
        case nickname
        case answers
        case stepTimes = "step_times"
        case packVersion = "pack_version"
    }

    init(
        day: String? = nil,
        nickname: String,
        answers: [Int?],
        stepTimes: [Int] = [],
        packVersion: String? = nil
    ) {
        self.day = day
        self.nickname = nickname
        self.answers = answers
        self.stepTimes = stepTimes
        self.packVersion = packVersion
    }
}

/// Pure helpers for group codes, standings ranking, and Decision `640: A` winner determination.
nonisolated enum DailyGameGroupBoardLogic12619 {
    private static let codeAlphabet = Array("abcdefghijkmnpqrstuvwxyz23456789")

    /// Mirrors `backend/app/utils/guess_daily.py` (`GROUP_CODE_RE = ^[a-z0-9]{8,24}$`).
    static func isValidGroupCode(_ raw: String?) -> Bool {
        guard let raw else { return false }
        return raw.range(of: "^[a-z0-9]{8,24}$", options: .regularExpression) != nil
    }

    /// Generates a 10-character lowercase alphanumeric group code.
    static func generateGroupCode() -> String {
        String((0..<10).map { _ in codeAlphabet.randomElement()! })
    }

    struct RankedRow: Identifiable, Equatable, Sendable {
        let rank: Int
        let isLeader: Bool
        let entry: DailyGameGroupBoardEntry12619
        var id: Int { entry.entryId }
    }

    struct AnnotatedRow15024: Identifiable, Equatable, Sendable {
        let ranked: RankedRow
        let isSelf: Bool
        let isSender: Bool
        var isLeader: Bool { ranked.isLeader }
        var id: Int { ranked.id }
    }

    struct ParsedGroupJoinInput15024: Equatable, Sendable {
        let groupCode: String
        let senderNickname: String?
        let day: String?
    }

    struct EarlierBoard: Identifiable {
        let group: String
        let day: String
        var id: String { "\(day)|\(group)" }
    }

    static func earlierBoard(for group: String?, day: String?, currentDay: String) -> EarlierBoard? {
        guard let group, isValidGroupCode(group),
              let day, !day.isEmpty, day != currentDay,
              parsePacificDay(day) != nil else {
            return nil
        }
        return EarlierBoard(group: group, day: day)
    }

    static func earlierBoardHeading(forDayPT dayPT: String) -> String {
        let pacific = DailyGameReturnPing12619.pacificTimeZone
        var calendar = Calendar(identifier: .gregorian)
        calendar.timeZone = pacific
        guard let noon = parsePacificDay(dayPT),
              let formattedDay = Optional(noon).map({ date -> String in
                  let formatter = DateFormatter()
                  formatter.calendar = calendar
                  formatter.timeZone = pacific
                  formatter.locale = Locale(identifier: "en_US")
                  formatter.dateFormat = "EEEE, MMMM d"
                  return formatter.string(from: date)
              }) else {
            return "Earlier board"
        }
        return "Board for \(formattedDay)"
    }

    private static func parsePacificDay(_ raw: String) -> Date? {
        guard raw.range(of: #"^\d{4}-\d{2}-\d{2}$"#, options: .regularExpression) != nil else {
            return nil
        }
        let pacific = DailyGameReturnPing12619.pacificTimeZone
        var calendar = Calendar(identifier: .gregorian)
        calendar.timeZone = pacific
        let parser = DateFormatter()
        parser.calendar = calendar
        parser.timeZone = pacific
        parser.locale = Locale(identifier: "en_US_POSIX")
        parser.dateFormat = "yyyy-MM-dd"
        parser.isLenient = false
        guard let midnight = parser.date(from: raw) else { return nil }
        return calendar.date(bySettingHour: 12, minute: 0, second: 0, of: midnight)
    }

    /// Extracts a group code (and optional sender name `n` / `day`) from a pasted `/guess` link,
    /// full challenge share text, scheme-less URL, or raw 8–24 char alphanumeric group code (`#15024`).
    static func parseJoinInput(_ raw: String) -> ParsedGroupJoinInput15024? {
        let trimmed = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty else { return nil }

        let directLower = trimmed.lowercased()
        if isValidGroupCode(directLower) {
            return ParsedGroupJoinInput15024(groupCode: directLower, senderNickname: nil, day: nil)
        }

        let tokens = trimmed
            .components(separatedBy: .whitespacesAndNewlines)
            .filter { !$0.isEmpty }

        for token in tokens {
            if let parsed = parseURLToken(token) {
                return parsed
            }
        }
        return nil
    }

    private static func parseURLToken(_ token: String) -> ParsedGroupJoinInput15024? {
        let trimmedToken = token.trimmingCharacters(in: CharacterSet(charactersIn: ".,!?;:()[]<>\"'"))
        guard !trimmedToken.isEmpty else { return nil }
        let normalized: String
        if trimmedToken.contains("://") {
            normalized = trimmedToken
        } else if trimmedToken.hasPrefix("/") {
            normalized = "https://bainluck.com\(trimmedToken)"
        } else if trimmedToken.lowercased().hasPrefix("bainluck.com") || trimmedToken.lowercased().hasPrefix("www.bainluck.com") {
            normalized = "https://\(trimmedToken)"
        } else {
            return nil
        }

        guard let components = URLComponents(string: normalized),
              let items = components.queryItems,
              let rawGroup = items.first(where: { $0.name == "group" })?.value?.trimmingCharacters(in: .whitespacesAndNewlines).lowercased(),
              isValidGroupCode(rawGroup) else {
            return nil
        }

        let sender = items.first(where: { $0.name == "n" })?.value
            .flatMap { DailyGameChallengeLink639A.cleanNickname($0) }
        let day = items.first(where: { $0.name == "day" })?.value?
            .trimmingCharacters(in: .whitespacesAndNewlines)
        let cleanDay = (day?.isEmpty == false) ? day : nil

        return ParsedGroupJoinInput15024(
            groupCode: rawGroup,
            senderNickname: sender,
            day: cleanDay
        )
    }

    static func annotatedRows(
        from entries: [DailyGameGroupBoardEntry12619],
        currentPlayerEntryId: Int? = nil,
        currentPlayerNickname: String?,
        senderNickname: String?
    ) -> [AnnotatedRow15024] {
        let resolvedSelfId = currentPlayerEntryId.flatMap { $0 > 0 ? $0 : nil }
        let selfNorm = currentPlayerNickname?
            .trimmingCharacters(in: .whitespacesAndNewlines)
            .lowercased()
        let senderNorm = senderNickname?
            .trimmingCharacters(in: .whitespacesAndNewlines)
            .lowercased()
        return rankedRows(from: entries).map { row in
            let entryNorm = row.entry.nickname
                .trimmingCharacters(in: .whitespacesAndNewlines)
                .lowercased()
            let isSelf: Bool
            if let resolvedSelfId {
                isSelf = (row.entry.entryId == resolvedSelfId)
            } else {
                isSelf = (selfNorm?.isEmpty == false) && (selfNorm == entryNorm)
            }
            let isSender = !isSelf && (senderNorm?.isEmpty == false) && (senderNorm == entryNorm)
            return AnnotatedRow15024(ranked: row, isSelf: isSelf, isSender: isSender)
        }
    }

    /// Ranks group entries by points (descending), total elapsed seconds (ascending), and nickname
    /// (matching the server/website board order). Equal points AND total elapsed seconds share a place;
    /// rows tied on top points alone still break on time.
    static func rankedRows(from entries: [DailyGameGroupBoardEntry12619]) -> [RankedRow] {
        guard !entries.isEmpty else { return [] }
        let sorted = entries.sorted { lhs, rhs in
            if lhs.points != rhs.points { return lhs.points > rhs.points }
            if lhs.totalTimeSeconds != rhs.totalTimeSeconds { return lhs.totalTimeSeconds < rhs.totalTimeSeconds }
            return lhs.nickname.localizedCaseInsensitiveCompare(rhs.nickname) == .orderedAscending
        }
        let topPoints = sorted[0].points
        var currentRank = 1
        return sorted.enumerated().map { idx, entry in
            if idx > 0 {
                let prev = sorted[idx - 1]
                if entry.points != prev.points || entry.totalTimeSeconds != prev.totalTimeSeconds {
                    currentRank = idx + 1
                }
            }
            return RankedRow(
                rank: currentRank,
                isLeader: entry.points == topPoints && currentRank == 1,
                entry: entry
            )
        }
    }

    /// Decision `640: A`: true only when this phone has added its score to today's
    /// group board, at least 2 players are on the board, and the current player leads (`rank == 1`).
    static func isCurrentPlayerDayWinner(
        entries: [DailyGameGroupBoardEntry12619],
        currentPlayerEntryId: Int? = nil,
        playerNickname: String?,
        hasSubmittedOnThisDevice: Bool = true
    ) -> Bool {
        guard hasSubmittedOnThisDevice,
              entries.count >= 2 else {
            return false
        }
        if let currentPlayerEntryId, currentPlayerEntryId > 0 {
            return rankedRows(from: entries).contains {
                $0.isLeader && $0.entry.entryId == currentPlayerEntryId
            }
        }
        guard let rawName = playerNickname?.trimmingCharacters(in: .whitespacesAndNewlines),
              !rawName.isEmpty else {
            return false
        }
        let normalized = rawName.lowercased()
        return rankedRows(from: entries).contains {
            $0.isLeader && $0.entry.nickname.trimmingCharacters(in: .whitespacesAndNewlines).lowercased() == normalized
        }
    }
}

// MARK: - Public Board Models (`GET /api/guess/board`)

nonisolated struct DailyGamePublicBoardStep12619: Decodable, Sendable, Equatable {
    let name: String
}

nonisolated struct DailyGamePublicBoardEntry12619: Decodable, Sendable, Identifiable, Equatable {
    let entryId: Int
    let rank: Int
    let nickname: String
    let points: Int
    let stepPoints: [Int]
    let stepLabels: [String]
    let totalTimeSeconds: Int

    var id: Int { entryId }

    enum CodingKeys: String, CodingKey {
        case entryId = "entry_id"
        case rank
        case nickname
        case points
        case stepPoints = "step_points"
        case stepLabels = "step_labels"
        case totalTimeSeconds = "total_time_seconds"
    }

    init(
        entryId: Int,
        rank: Int,
        nickname: String,
        points: Int,
        stepPoints: [Int] = [],
        stepLabels: [String] = [],
        totalTimeSeconds: Int = 0
    ) {
        self.entryId = entryId
        self.rank = rank
        self.nickname = nickname
        self.points = points
        self.stepPoints = stepPoints
        self.stepLabels = stepLabels
        self.totalTimeSeconds = totalTimeSeconds
    }
}

nonisolated struct DailyGamePublicBoardPureLuck12619: Decodable, Sendable, Equatable {
    let nickname: String
    let isPureLuck: Bool
    let rank: Int
    let points: Int
    let stepPoints: [Int]
    let stepLabels: [String]
    let totalTimeSeconds: Int

    enum CodingKeys: String, CodingKey {
        case nickname
        case isPureLuck = "is_pure_luck"
        case rank
        case points
        case stepPoints = "step_points"
        case stepLabels = "step_labels"
        case totalTimeSeconds = "total_time_seconds"
    }

    init(
        nickname: String = "Pure Luck",
        isPureLuck: Bool = true,
        rank: Int = 1,
        points: Int,
        stepPoints: [Int] = [],
        stepLabels: [String] = [],
        totalTimeSeconds: Int = 0
    ) {
        self.nickname = nickname
        self.isPureLuck = isPureLuck
        self.rank = rank
        self.points = points
        self.stepPoints = stepPoints
        self.stepLabels = stepLabels
        self.totalTimeSeconds = totalTimeSeconds
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        nickname = try c.decodeIfPresent(String.self, forKey: .nickname) ?? "Pure Luck"
        isPureLuck = try c.decodeIfPresent(Bool.self, forKey: .isPureLuck) ?? true
        rank = try c.decodeIfPresent(Int.self, forKey: .rank) ?? 1
        points = try c.decode(Int.self, forKey: .points)
        stepPoints = try c.decodeIfPresent([Int].self, forKey: .stepPoints) ?? []
        stepLabels = try c.decodeIfPresent([String].self, forKey: .stepLabels) ?? []
        totalTimeSeconds = try c.decodeIfPresent(Int.self, forKey: .totalTimeSeconds) ?? 0
    }
}

nonisolated struct DailyGamePublicBoardScoreCurve12619: Decodable, Sendable, Equatable {
    let source: String
    let sampleCount: Int
    let playerCount: Int
    let playerThreshold: Int
    let randomGamesCount: Int
    let randomCounts: [String: Int]
    let playerCounts: [String: Int]

    enum CodingKeys: String, CodingKey {
        case source
        case sampleCount = "sample_count"
        case playerCount = "player_count"
        case playerThreshold = "player_threshold"
        case randomGamesCount = "random_games_count"
        case randomCounts = "random_counts"
        case playerCounts = "player_counts"
    }

    init(
        source: String = "random_games",
        sampleCount: Int = 0,
        playerCount: Int = 0,
        playerThreshold: Int = 30,
        randomGamesCount: Int = 10_000,
        randomCounts: [String: Int] = [:],
        playerCounts: [String: Int] = [:]
    ) {
        self.source = source
        self.sampleCount = sampleCount
        self.playerCount = playerCount
        self.playerThreshold = playerThreshold
        self.randomGamesCount = randomGamesCount
        self.randomCounts = randomCounts
        self.playerCounts = playerCounts
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        source = try c.decodeIfPresent(String.self, forKey: .source) ?? "random_games"
        sampleCount = try c.decodeIfPresent(Int.self, forKey: .sampleCount) ?? 0
        playerCount = try c.decodeIfPresent(Int.self, forKey: .playerCount) ?? 0
        playerThreshold = try c.decodeIfPresent(Int.self, forKey: .playerThreshold) ?? 30
        randomGamesCount = try c.decodeIfPresent(Int.self, forKey: .randomGamesCount) ?? 10_000
        randomCounts = try c.decodeIfPresent([String: Int].self, forKey: .randomCounts) ?? [:]
        playerCounts = try c.decodeIfPresent([String: Int].self, forKey: .playerCounts) ?? [:]
    }

    var parsedPlayerCounts: [Int: Int] {
        Self.parseCounts(playerCounts)
    }

    var parsedRandomCounts: [Int: Int] {
        Self.parseCounts(randomCounts)
    }

    private static func parseCounts(_ raw: [String: Int]) -> [Int: Int] {
        var result: [Int: Int] = [:]
        for (key, value) in raw {
            guard let score = Int(key), value > 0 else { continue }
            result[score, default: 0] += value
        }
        return result
    }
}

nonisolated struct DailyGamePublicBoardResponse12619: Decodable, Sendable, Equatable {
    let day: String
    let editionCode: String
    let steps: [DailyGamePublicBoardStep12619]
    let totalCount: Int
    let page: Int
    let pageSize: Int
    let totalPages: Int
    let entries: [DailyGamePublicBoardEntry12619]
    let me: DailyGamePublicBoardEntry12619?
    let pureLuck: DailyGamePublicBoardPureLuck12619?
    let scoreCurve: DailyGamePublicBoardScoreCurve12619?

    enum CodingKeys: String, CodingKey {
        case day
        case editionCode = "edition_code"
        case steps
        case totalCount = "total_count"
        case page
        case pageSize = "page_size"
        case totalPages = "total_pages"
        case entries
        case me
        case pureLuck = "pure_luck"
        case scoreCurve = "score_curve"
    }

    init(
        day: String,
        editionCode: String,
        steps: [DailyGamePublicBoardStep12619] = [],
        totalCount: Int,
        page: Int,
        pageSize: Int = 20,
        totalPages: Int,
        entries: [DailyGamePublicBoardEntry12619],
        me: DailyGamePublicBoardEntry12619? = nil,
        pureLuck: DailyGamePublicBoardPureLuck12619? = nil,
        scoreCurve: DailyGamePublicBoardScoreCurve12619? = nil
    ) {
        self.day = day
        self.editionCode = editionCode
        self.steps = steps
        self.totalCount = totalCount
        self.page = page
        self.pageSize = pageSize
        self.totalPages = totalPages
        self.entries = entries
        self.me = me
        self.pureLuck = pureLuck
        self.scoreCurve = scoreCurve
    }
}

nonisolated enum DailyGamePublicBoardDisplayRow12619: Identifiable, Equatable, Sendable {
    case human(DailyGamePublicBoardEntry12619)
    case pureLuck(DailyGamePublicBoardPureLuck12619)

    var id: String {
        switch self {
        case .human(let entry): return "human-\(entry.entryId)"
        case .pureLuck: return "pure-luck"
        }
    }
}

nonisolated enum DailyGamePublicBoardLogic12619 {
    static func ordinal(_ rank: Int) -> String {
        let mod100 = rank % 100
        if (11...13).contains(mod100) {
            return "\(rank)th"
        }
        switch rank % 10 {
        case 1: return "\(rank)st"
        case 2: return "\(rank)nd"
        case 3: return "\(rank)rd"
        default: return "\(rank)th"
        }
    }

    static func mergedDisplayRows(
        entries: [DailyGamePublicBoardEntry12619],
        pureLuck: DailyGamePublicBoardPureLuck12619?,
        page: Int,
        totalPages: Int,
        pageSize: Int = DailyGamePublicBoardViewModel12619.defaultPageSize,
        previousPageLastPoints: Int? = nil,
        playerScoreCounts: [Int: Int]? = nil
    ) -> [DailyGamePublicBoardDisplayRow12619] {
        var rows = entries.map(DailyGamePublicBoardDisplayRow12619.human)
        guard let pureLuck else { return rows }
        if entries.isEmpty {
            return page <= 1 ? [.pureLuck(pureLuck)] : rows
        }
        if page > 1, let firstPoints = entries.first?.points, pureLuck.points > firstPoints {
            let safePageSize = max(1, pageSize)
            let precedingCount = (page - 1) * safePageSize
            let shouldInsertAtTop: Bool
            if let counts = playerScoreCounts, !counts.isEmpty {
                let humansAtOrAbove = counts.reduce(0) { sum, item in
                    sum + (item.key >= pureLuck.points ? item.value : 0)
                }
                shouldInsertAtTop = (humansAtOrAbove == precedingCount)
            } else if let prevLast = previousPageLastPoints {
                shouldInsertAtTop = (prevLast >= pureLuck.points)
            } else {
                shouldInsertAtTop = (pureLuck.rank == precedingCount + 1)
            }
            if shouldInsertAtTop {
                rows.insert(.pureLuck(pureLuck), at: 0)
            }
            return rows
        }
        if let insertIdx = entries.firstIndex(where: { $0.points < pureLuck.points }) {
            rows.insert(.pureLuck(pureLuck), at: insertIdx)
            return rows
        }
        if page >= max(1, totalPages) || totalPages <= 1 {
            rows.append(.pureLuck(pureLuck))
        }
        return rows
    }

    static func currentPlayerEntryId(
        from groupBoard: DailyGameGroupBoardResponse12619?,
        playerNickname: String?
    ) -> Int? {
        guard let entries = groupBoard?.entries,
              let raw = playerNickname?.trimmingCharacters(in: .whitespacesAndNewlines),
              !raw.isEmpty else {
            return nil
        }
        let target = raw.lowercased()
        return entries.first {
            $0.nickname.trimmingCharacters(in: .whitespacesAndNewlines).lowercased() == target
        }?.entryId
    }
}
