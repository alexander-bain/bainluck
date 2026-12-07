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

/// Outer payload returned by `GET /api/guess/groups/{group_code}` and `POST /api/guess/groups/{group_code}/entries`.
nonisolated struct DailyGameGroupBoardResponse12619: Decodable, Sendable, Equatable {
    let day: String
    let editionCode: String
    let groupCode: String
    let entries: [DailyGameGroupBoardEntry12619]

    enum CodingKeys: String, CodingKey {
        case day
        case editionCode = "edition_code"
        case groupCode = "group_code"
        case entries
    }

    init(
        day: String,
        editionCode: String,
        groupCode: String,
        entries: [DailyGameGroupBoardEntry12619]
    ) {
        self.day = day
        self.editionCode = editionCode
        self.groupCode = groupCode
        self.entries = entries
    }
}

/// Request body for `POST /api/guess/groups/{group_code}/entries`.
nonisolated struct DailyGameGroupEntrySubmission12619: Encodable, Sendable, Equatable {
    let day: String?
    let nickname: String
    let answers: [Int?]
    let stepTimes: [Int]

    enum CodingKeys: String, CodingKey {
        case day
        case nickname
        case answers
        case stepTimes = "step_times"
    }

    init(day: String? = nil, nickname: String, answers: [Int?], stepTimes: [Int] = []) {
        self.day = day
        self.nickname = nickname
        self.answers = answers
        self.stepTimes = stepTimes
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
        playerNickname: String?,
        hasSubmittedOnThisDevice: Bool = true
    ) -> Bool {
        guard hasSubmittedOnThisDevice,
              entries.count >= 2,
              let rawName = playerNickname?.trimmingCharacters(in: .whitespacesAndNewlines),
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
        me: DailyGamePublicBoardEntry12619? = nil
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
