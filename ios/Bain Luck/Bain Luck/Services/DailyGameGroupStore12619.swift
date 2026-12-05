import Foundation

/// Device-local persistence for the `#12619` Piece 6b group board flow:
/// - `boardName`: the player's once-asked display name (cleaned to 12 chars via `cleanNickname`).
/// - `keptGroupCode`: the group created or joined on this phone, reused across days (`443: A`).
/// - Per-day/per-group submission dedup so a second share on the same day never re-posts.
final class DailyGameGroupStore12619: @unchecked Sendable {
    static let shared = DailyGameGroupStore12619()

    private enum DefaultsName {
        static let boardName = "bl_12619_group_board_name"
        static let keptGroupCode = "bl_12619_group_kept_code"
        static let submittedPairs = "bl_12619_group_submitted_pairs"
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

    @discardableResult
    func saveBoardName(_ raw: String?) -> String? {
        let cleaned = DailyGameChallengeLink639A.cleanNickname(raw)
        lock.lock()
        if let cleaned {
            defaults.set(cleaned, forKey: DefaultsName.boardName)
        } else {
            defaults.removeObject(forKey: DefaultsName.boardName)
        }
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

    func hasSubmitted(groupCode: String, dayPT: String) -> Bool {
        let token = "\(dayPT)|\(groupCode)"
        lock.lock()
        let stored = defaults.stringArray(forKey: DefaultsName.submittedPairs) ?? []
        lock.unlock()
        return stored.contains(token)
    }

    func recordSubmitted(groupCode: String, dayPT: String) {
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
        lock.unlock()
    }
}
