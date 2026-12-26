import Foundation

/// Device-local persistence for the `#12619` Piece 6b group board flow:
/// - `boardName`: the player's once-asked display name (cleaned to 12 chars via `cleanNickname`).
/// - `keptGroupCode`: the group created or joined on this phone, reused across days (`443: A`).
/// - Per-day/per-group submission dedup so a second share on the same day never re-posts.
final class DailyGameGroupStore12619: @unchecked Sendable {
    static let shared = DailyGameGroupStore12619()

    private enum DefaultsName {
        static let boardName = "bl_12619_group_board_name"
        static let defaultPlayerName = "bl_12619_default_player_name"
        static let keptGroupCode = "bl_12619_group_kept_code"
        static let submittedPairs = "bl_12619_group_submitted_pairs"
        static let submittedNicknames = "bl_12619_group_submitted_nicknames"
        static let submittedEntryIds = "bl_12619_group_submitted_entry_ids"
        static let submittedEntryKeys = "bl_12619_group_submitted_entry_keys"
        static let senderNicknames = "bl_12619_group_sender_nicknames"
        static let sendNameAsked = "bainluck_guess_send_name_asked_v1"
        static let multiPlayerPairs = "bl_12619_group_multi_pairs"
        static let confirmedSelfSnapshots = "bl_12619_group_confirmed_snapshots_545"
        static let submittedPackVersions = "bl_12619_group_submitted_pack_versions_545"
        static let freshRunGenerations = "bl_12619_group_fresh_run_generations_545"
        static let submittedRunGenerations = "bl_12619_group_submitted_run_generations_545"
    }

    private let defaults: UserDefaults
    private let lock = NSLock()

    init(defaults: UserDefaults = .standard) {
        self.defaults = defaults
    }

    var boardName: String? {
        lock.lock()
        let raw = defaults.string(forKey: DefaultsName.boardName)
        lock.unlock()
        return DailyGameChallengeLink639A.cleanNickname(raw)
    }

    var hasExplicitBoardName: Bool {
        boardName != nil
    }

    var hasAnsweredSendNameAsk: Bool {
        lock.lock()
        let answered = defaults.bool(forKey: DefaultsName.sendNameAsked)
        lock.unlock()
        return answered
    }

    func markSendNameAskAnswered() {
        lock.lock()
        defaults.set(true, forKey: DefaultsName.sendNameAsked)
        lock.unlock()
    }

    /// Stable device default (`"Player XXXX"`) reused across days when the player has not entered
    /// an explicit board name or account given name (`#15024` promise 2).
    func ensureDefaultPlayerName(generator: () -> Int = { Int.random(in: 1000...9999) }) -> String {
        lock.lock()
        defer { lock.unlock() }
        if let existing = defaults.string(forKey: DefaultsName.defaultPlayerName),
           let cleaned = DailyGameChallengeLink639A.cleanNickname(existing),
           cleaned.hasPrefix("Player ") {
            return cleaned
        }
        let formatted = Self.formatPlayerName(number: generator())
        defaults.set(formatted, forKey: DefaultsName.defaultPlayerName)
        return formatted
    }

    @discardableResult
    func regenerateDefaultPlayerName(
        excluding previous: String? = nil,
        generator: () -> Int = { Int.random(in: 1000...9999) }
    ) -> String {
        lock.lock()
        defer { lock.unlock() }
        var candidate = Self.formatPlayerName(number: generator())
        var attempts = 0
        while attempts < 16,
              let previous,
              candidate.caseInsensitiveCompare(previous) == .orderedSame {
            candidate = Self.formatPlayerName(number: generator())
            attempts += 1
        }
        defaults.set(candidate, forKey: DefaultsName.defaultPlayerName)
        return candidate
    }

    func effectiveBoardName(
        generator: () -> Int = { Int.random(in: 1000...9999) }
    ) -> String {
        if let explicit = boardName {
            return explicit
        }
        return ensureDefaultPlayerName(generator: generator)
    }

    /// Pre-filled text when the send-name prompt opens (`boardName`, else first token of
    /// signed-in account given name matching website `firstNameSuggestion`). Never posted without say-so.
    func prefilledChangeName(signedInGivenName: String?) -> String {
        if let explicit = boardName {
            return explicit
        }
        let trimmed = signedInGivenName?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
        let reserved: Set<String> = ["you", "pure luck", "together", "coin"]
        guard !trimmed.isEmpty,
              !trimmed.contains("@"),
              !reserved.contains(trimmed.lowercased()),
              let firstToken = trimmed.split(whereSeparator: { $0.isWhitespace }).first.map(String.init),
              DailyGameChallengeLink639A.isAllowedUnclippedNicknameChars(firstToken),
              let candidate = DailyGameChallengeLink639A.cleanNickname(firstToken),
              !reserved.contains(candidate.lowercased()) else {
            return ""
        }
        return candidate
    }

    private static func formatPlayerName(number: Int) -> String {
        let clamped = (1000...9999).contains(number) ? number : (1000 + (abs(number) % 9000))
        return "Player \(clamped)"
    }

    @discardableResult
    func saveBoardName(_ raw: String?) -> String? {
        let trimmed = raw?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
        if trimmed.isEmpty {
            lock.lock()
            defaults.removeObject(forKey: DefaultsName.boardName)
            lock.unlock()
            return nil
        }
        guard DailyGameChallengeLink639A.isAllowedNicknameChars(trimmed),
              let cleaned = DailyGameChallengeLink639A.cleanNickname(trimmed),
              cleaned.lowercased() != "you" else {
            return nil
        }
        lock.lock()
        defaults.set(cleaned, forKey: DefaultsName.boardName)
        lock.unlock()
        return cleaned
    }

    var keptGroupCode: String? {
        lock.lock()
        let raw = defaults.string(forKey: DefaultsName.keptGroupCode)
        lock.unlock()
        guard DailyGameGroupBoardLogic12619.isValidGroupCode(raw) else { return nil }
        return raw
    }

    func saveKeptGroupCode(_ raw: String?) {
        lock.lock()
        if let raw, DailyGameGroupBoardLogic12619.isValidGroupCode(raw) {
            defaults.set(raw, forKey: DefaultsName.keptGroupCode)
        } else {
            defaults.removeObject(forKey: DefaultsName.keptGroupCode)
        }
        lock.unlock()
    }

    /// Returns the kept valid group code or generates, persists, and returns a new one (`443: A`).
    func ensureKeptGroupCode(generator: () -> String = DailyGameGroupBoardLogic12619.generateGroupCode) -> String {
        lock.lock()
        defer { lock.unlock() }
        if let existing = defaults.string(forKey: DefaultsName.keptGroupCode),
           DailyGameGroupBoardLogic12619.isValidGroupCode(existing) {
            return existing
        }
        let created = generator()
        if DailyGameGroupBoardLogic12619.isValidGroupCode(created) {
            defaults.set(created, forKey: DefaultsName.keptGroupCode)
        }
        return created
    }

    func submittedGroupCodes(dayPT: String) -> [String] {
        let prefix = "\(dayPT)|"
        lock.lock()
        let stored = defaults.stringArray(forKey: DefaultsName.submittedPairs) ?? []
        lock.unlock()
        return stored.compactMap { token in
            guard token.hasPrefix(prefix) else { return nil }
            return String(token.dropFirst(prefix.count))
        }
    }

    func hasSubmittedAnyBoard(dayPT: String) -> Bool {
        !submittedGroupCodes(dayPT: dayPT).isEmpty
    }

    func hasSubmitted(groupCode: String, dayPT: String) -> Bool {
        let token = "\(dayPT)|\(groupCode)"
        lock.lock()
        let stored = defaults.stringArray(forKey: DefaultsName.submittedPairs) ?? []
        lock.unlock()
        return stored.contains(token)
    }

    func submittedPackVersion(groupCode: String, dayPT: String) -> String? {
        let token = "\(dayPT)|\(groupCode)"
        lock.lock()
        let map = defaults.dictionary(forKey: DefaultsName.submittedPackVersions) as? [String: String]
        let raw = map?[token]?.trimmingCharacters(in: .whitespacesAndNewlines)
        lock.unlock()
        if let raw, !raw.isEmpty {
            return raw
        }
        return confirmedSelfSnapshot(groupCode: groupCode, dayPT: dayPT)?.packVersion
    }

    func freshRunGeneration(dayPT: String) -> Int {
        let trimmedDay = dayPT.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmedDay.isEmpty else { return 0 }
        lock.lock()
        let map = defaults.dictionary(forKey: DefaultsName.freshRunGenerations) as? [String: Int]
        let value = map?[trimmedDay] ?? 0
        lock.unlock()
        return value
    }

    func bumpFreshRunGeneration(dayPT: String) {
        let trimmedDay = dayPT.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmedDay.isEmpty else { return }
        lock.lock()
        var map = (defaults.dictionary(forKey: DefaultsName.freshRunGenerations) as? [String: Int]) ?? [:]
        map[trimmedDay] = (map[trimmedDay] ?? 0) + 1
        if map.count > 60 {
            for key in map.keys.sorted() where key != trimmedDay && map.count > 60 {
                map.removeValue(forKey: key)
            }
        }
        defaults.set(map, forKey: DefaultsName.freshRunGenerations)
        lock.unlock()
    }

    func hasSubmitted(groupCode: String, dayPT: String, packVersion: String?) -> Bool {
        guard hasSubmitted(groupCode: groupCode, dayPT: dayPT) else {
            return false
        }
        let token = "\(dayPT)|\(groupCode)"
        lock.lock()
        let runGenMap = defaults.dictionary(forKey: DefaultsName.submittedRunGenerations) as? [String: Int]
        let freshMap = defaults.dictionary(forKey: DefaultsName.freshRunGenerations) as? [String: Int]
        let recordedRunGen = runGenMap?[token] ?? 0
        let currentRunGen = freshMap?[dayPT.trimmingCharacters(in: .whitespacesAndNewlines)] ?? 0
        lock.unlock()
        guard recordedRunGen == currentRunGen else {
            return false
        }
        guard let expected = packVersion?.trimmingCharacters(in: .whitespacesAndNewlines),
              !expected.isEmpty else {
            return true
        }
        guard let recorded = submittedPackVersion(groupCode: groupCode, dayPT: dayPT) else {
            return false
        }
        return recorded == expected
    }

    func submittedNickname(groupCode: String, dayPT: String) -> String? {
        let token = "\(dayPT)|\(groupCode)"
        lock.lock()
        let map = defaults.dictionary(forKey: DefaultsName.submittedNicknames) as? [String: String]
        let raw = map?[token]
        lock.unlock()
        return DailyGameChallengeLink639A.cleanNickname(raw)
    }

    func submittedEntryId(groupCode: String, dayPT: String) -> Int? {
        let token = "\(dayPT)|\(groupCode)"
        lock.lock()
        let map = defaults.dictionary(forKey: DefaultsName.submittedEntryIds) as? [String: Int]
        let raw = map?[token]
        lock.unlock()
        guard let raw, raw > 0 else { return nil }
        return raw
    }

    func submittedEntryKey(groupCode: String, dayPT: String) -> String? {
        let token = "\(dayPT)|\(groupCode)"
        lock.lock()
        let map = defaults.dictionary(forKey: DefaultsName.submittedEntryKeys) as? [String: String]
        let raw = map?[token]?.trimmingCharacters(in: .whitespacesAndNewlines)
        lock.unlock()
        guard let raw, !raw.isEmpty else { return nil }
        return raw
    }

    func recordSubmitted(
        groupCode: String,
        dayPT: String,
        nickname: String? = nil,
        entryId: Int? = nil,
        entryKey: String? = nil,
        packVersion: String? = nil,
        preserveRunGeneration: Bool = false
    ) {
        let token = "\(dayPT)|\(groupCode)"
        lock.lock()
        var stored = defaults.stringArray(forKey: DefaultsName.submittedPairs) ?? []
        if !stored.contains(token) {
            stored.append(token)
            if stored.count > 60 {
                stored.removeFirst(stored.count - 60)
            }
            defaults.set(stored, forKey: DefaultsName.submittedPairs)
        }
        if let cleaned = DailyGameChallengeLink639A.cleanNickname(nickname) {
            var map = (defaults.dictionary(forKey: DefaultsName.submittedNicknames) as? [String: String]) ?? [:]
            map[token] = cleaned
            if map.count > 60 {
                let keep = Set(stored)
                map = map.filter { keep.contains($0.key) }
            }
            defaults.set(map, forKey: DefaultsName.submittedNicknames)
        }
        if let entryId, entryId > 0 {
            var idMap = (defaults.dictionary(forKey: DefaultsName.submittedEntryIds) as? [String: Int]) ?? [:]
            idMap[token] = entryId
            if idMap.count > 60 {
                let keep = Set(stored)
                idMap = idMap.filter { keep.contains($0.key) }
            }
            defaults.set(idMap, forKey: DefaultsName.submittedEntryIds)
        }
        if let cleanedKey = entryKey?.trimmingCharacters(in: .whitespacesAndNewlines), !cleanedKey.isEmpty {
            var keyMap = (defaults.dictionary(forKey: DefaultsName.submittedEntryKeys) as? [String: String]) ?? [:]
            keyMap[token] = cleanedKey
            if keyMap.count > 60 {
                let keep = Set(stored)
                keyMap = keyMap.filter { keep.contains($0.key) }
            }
            defaults.set(keyMap, forKey: DefaultsName.submittedEntryKeys)
        }
        if !preserveRunGeneration,
           let cleanedVersion = packVersion?.trimmingCharacters(in: .whitespacesAndNewlines), !cleanedVersion.isEmpty {
            var versionMap = (defaults.dictionary(forKey: DefaultsName.submittedPackVersions) as? [String: String]) ?? [:]
            versionMap[token] = cleanedVersion
            if versionMap.count > 60 {
                let keep = Set(stored)
                versionMap = versionMap.filter { keep.contains($0.key) }
            }
            defaults.set(versionMap, forKey: DefaultsName.submittedPackVersions)
        }
        if !preserveRunGeneration {
            let trimmedDay = dayPT.trimmingCharacters(in: .whitespacesAndNewlines)
            let freshMap = (defaults.dictionary(forKey: DefaultsName.freshRunGenerations) as? [String: Int]) ?? [:]
            var runGenMap = (defaults.dictionary(forKey: DefaultsName.submittedRunGenerations) as? [String: Int]) ?? [:]
            runGenMap[token] = freshMap[trimmedDay] ?? 0
            if runGenMap.count > 60 {
                let keep = Set(stored)
                runGenMap = runGenMap.filter { keep.contains($0.key) }
            }
            defaults.set(runGenMap, forKey: DefaultsName.submittedRunGenerations)
        }
        lock.unlock()
    }

    func senderNickname(forGroupCode groupCode: String) -> String? {
        guard DailyGameGroupBoardLogic12619.isValidGroupCode(groupCode) else { return nil }
        lock.lock()
        let map = defaults.dictionary(forKey: DefaultsName.senderNicknames) as? [String: String]
        let raw = map?[groupCode]
        lock.unlock()
        return DailyGameChallengeLink639A.cleanNickname(raw)
    }

    func saveSenderNickname(_ raw: String?, forGroupCode groupCode: String) {
        guard DailyGameGroupBoardLogic12619.isValidGroupCode(groupCode) else { return }
        guard let cleaned = DailyGameChallengeLink639A.cleanNickname(raw) else { return }
        lock.lock()
        var map = (defaults.dictionary(forKey: DefaultsName.senderNicknames) as? [String: String]) ?? [:]
        map[groupCode] = cleaned
        defaults.set(map, forKey: DefaultsName.senderNicknames)
        lock.unlock()
    }

    func hasKnownMultiPlayerGroup(groupCode: String, dayPT: String) -> Bool {
        guard DailyGameGroupBoardLogic12619.isValidGroupCode(groupCode), !dayPT.isEmpty else { return false }
        let token = "\(dayPT)|\(groupCode)"
        lock.lock()
        let stored = defaults.stringArray(forKey: DefaultsName.multiPlayerPairs) ?? []
        lock.unlock()
        return stored.contains(token)
    }

    func recordMultiPlayerGroup(groupCode: String, dayPT: String, entryCount: Int) {
        guard entryCount >= 2,
              DailyGameGroupBoardLogic12619.isValidGroupCode(groupCode),
              !dayPT.isEmpty else { return }
        let token = "\(dayPT)|\(groupCode)"
        lock.lock()
        var stored = defaults.stringArray(forKey: DefaultsName.multiPlayerPairs) ?? []
        if !stored.contains(token) {
            stored.append(token)
            if stored.count > 60 {
                stored.removeFirst(stored.count - 60)
            }
            defaults.set(stored, forKey: DefaultsName.multiPlayerPairs)
        }
        lock.unlock()
    }

    func saveConfirmedSelfSnapshot(_ snapshot: DailyGameGroupBoardViewModel12619.ConfirmedSelfBoardSnapshot545) {
        let trimmedDay = snapshot.day.trimmingCharacters(in: .whitespacesAndNewlines)
        guard DailyGameGroupBoardLogic12619.isValidGroupCode(snapshot.groupCode), !trimmedDay.isEmpty else { return }
        let token = "\(trimmedDay)|\(snapshot.groupCode)"
        var payload: [String: Any] = [
            "groupCode": snapshot.groupCode,
            "day": trimmedDay,
            "nickname": snapshot.nickname,
            "points": snapshot.points,
            "stepPoints": snapshot.stepPoints,
        ]
        if let packVersion = snapshot.packVersion {
            payload["packVersion"] = packVersion
        }
        if let entryId = snapshot.entryId {
            payload["entryId"] = entryId
        }
        lock.lock()
        var map = (defaults.dictionary(forKey: DefaultsName.confirmedSelfSnapshots) as? [String: [String: Any]]) ?? [:]
        map[token] = payload
        if map.count > 60 {
            let storedPairs = Set(defaults.stringArray(forKey: DefaultsName.submittedPairs) ?? [])
            map = map.filter { $0.key == token || storedPairs.contains($0.key) }
            if map.count > 60 {
                for key in map.keys.sorted() where key != token && map.count > 60 {
                    map.removeValue(forKey: key)
                }
            }
        }
        defaults.set(map, forKey: DefaultsName.confirmedSelfSnapshots)
        lock.unlock()
    }

    func confirmedSelfSnapshot(
        groupCode: String,
        dayPT: String
    ) -> DailyGameGroupBoardViewModel12619.ConfirmedSelfBoardSnapshot545? {
        let trimmedDay = dayPT.trimmingCharacters(in: .whitespacesAndNewlines)
        guard DailyGameGroupBoardLogic12619.isValidGroupCode(groupCode), !trimmedDay.isEmpty else { return nil }
        let token = "\(trimmedDay)|\(groupCode)"
        lock.lock()
        let map = defaults.dictionary(forKey: DefaultsName.confirmedSelfSnapshots) as? [String: [String: Any]]
        let raw = map?[token]
        lock.unlock()
        guard let raw,
              let storedGroup = raw["groupCode"] as? String,
              let storedDay = raw["day"] as? String,
              let nickname = raw["nickname"] as? String,
              let points = raw["points"] as? Int,
              let stepPoints = raw["stepPoints"] as? [Int] else {
            return nil
        }
        return DailyGameGroupBoardViewModel12619.ConfirmedSelfBoardSnapshot545(
            groupCode: storedGroup,
            day: storedDay,
            packVersion: raw["packVersion"] as? String,
            entryId: raw["entryId"] as? Int,
            nickname: nickname,
            points: points,
            stepPoints: stepPoints
        )
    }

    func confirmedSelfSnapshots(
        dayPT: String
    ) -> [DailyGameGroupBoardViewModel12619.ConfirmedSelfBoardSnapshot545] {
        let trimmedDay = dayPT.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmedDay.isEmpty else { return [] }
        let prefix = "\(trimmedDay)|"
        lock.lock()
        let map = (defaults.dictionary(forKey: DefaultsName.confirmedSelfSnapshots) as? [String: [String: Any]]) ?? [:]
        let matching = map.filter { $0.key.hasPrefix(prefix) }.values
        lock.unlock()
        return matching.compactMap { raw in
            guard let storedGroup = raw["groupCode"] as? String,
                  let storedDay = raw["day"] as? String,
                  let nickname = raw["nickname"] as? String,
                  let points = raw["points"] as? Int,
                  let stepPoints = raw["stepPoints"] as? [Int] else {
                return nil
            }
            return DailyGameGroupBoardViewModel12619.ConfirmedSelfBoardSnapshot545(
                groupCode: storedGroup,
                day: storedDay,
                packVersion: raw["packVersion"] as? String,
                entryId: raw["entryId"] as? Int,
                nickname: nickname,
                points: points,
                stepPoints: stepPoints
            )
        }
    }

    func clearConfirmedSelfSnapshot(groupCode: String, dayPT: String) {
        let trimmedDay = dayPT.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !groupCode.isEmpty, !trimmedDay.isEmpty else { return }
        let token = "\(trimmedDay)|\(groupCode)"
        lock.lock()
        if var map = defaults.dictionary(forKey: DefaultsName.confirmedSelfSnapshots) as? [String: [String: Any]],
           map.removeValue(forKey: token) != nil {
            defaults.set(map, forKey: DefaultsName.confirmedSelfSnapshots)
        }
        lock.unlock()
    }

    func clearConfirmedSelfSnapshots(dayPT: String) {
        let trimmedDay = dayPT.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmedDay.isEmpty else { return }
        let prefix = "\(trimmedDay)|"
        lock.lock()
        if var map = defaults.dictionary(forKey: DefaultsName.confirmedSelfSnapshots) as? [String: [String: Any]] {
            let filtered = map.filter { !$0.key.hasPrefix(prefix) }
            if filtered.count != map.count {
                defaults.set(filtered, forKey: DefaultsName.confirmedSelfSnapshots)
            }
        }
        lock.unlock()
    }
}
