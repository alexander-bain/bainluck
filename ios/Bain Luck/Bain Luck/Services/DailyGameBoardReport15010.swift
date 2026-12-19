import Combine
import Foundation

/// Which daily-game standings board a name report came from (`#15010`, Decision `666: A`).
nonisolated enum DailyGameBoardReportKind15010: String, Sendable, Equatable {
    case publicBoard = "public"
    case group = "group"
}

/// Request body sent to `POST /api/guess/entries/{entry_id}/report` (Call 366 `807: A`).
/// `group_code` is sent for group-board reports and omitted on public-board reports.
nonisolated struct DailyGameGuessEntryReportRequest15642: Encodable, Equatable, Sendable {
    let day: String
    let groupCode: String?
}

/// Response returned by `POST /api/guess/entries/{entry_id}/report`.
nonisolated struct DailyGameGuessEntryReportResponse15642: Decodable, Equatable, Sendable {
    let status: String
    let entryId: Int
    let day: String

    enum CodingKeys: String, CodingKey {
        case status
        case entryId = "entry_id"
        case day
    }
}

/// Pure request builder for `POST /api/guess/entries/{entry_id}/report` (`#15642` Call 366, `807: A`):
/// sends `day` plus optional valid `group_code` on `.group` boards, omitting `group_code` on `.publicBoard`.
nonisolated enum DailyGameBoardReportPayload15010 {
    static func isReportableRow(
        isCurrentPlayer: Bool,
        isHouseRow: Bool = false,
        entryId: Int
    ) -> Bool {
        !isCurrentPlayer && !isHouseRow && entryId > 0
    }

    static func makeRequest(
        day: String,
        board: DailyGameBoardReportKind15010,
        groupCode: String? = nil
    ) -> DailyGameGuessEntryReportRequest15642 {
        let cleanDay = day.trimmingCharacters(in: .whitespacesAndNewlines)
        let cleanGroup: String? = {
            guard board == .group,
                  let groupCode,
                  DailyGameGroupBoardLogic12619.isValidGroupCode(groupCode) else {
                return nil
            }
            return groupCode
        }()
        return DailyGameGuessEntryReportRequest15642(day: cleanDay, groupCode: cleanGroup)
    }
}

/// Device-local per-day storage of reported board entry IDs so a reported entry leaves
/// the reporter's boards on that phone by `(day, entryId)`, never by display text (`#14822` Row 01).
final class DailyGameBoardReportedStore15010: @unchecked Sendable {
    static let shared = DailyGameBoardReportedStore15010()

    private static let keyPrefix = "bainluck_guess_reported_v1:"
    private static let legacyHiddenNamesKey = "bainluck_guess_hidden_names_v1"
    fileprivate let defaults: UserDefaults
    private let lock = NSLock()

    init(defaults: UserDefaults = .standard) {
        self.defaults = defaults
        defaults.removeObject(forKey: Self.legacyHiddenNamesKey)
    }

    private static func storageKey(for day: String) -> String? {
        let clean = day.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !clean.isEmpty else { return nil }
        return "\(keyPrefix)\(clean)"
    }

    func reportedEntryIds(for day: String) -> Set<Int> {
        guard let key = Self.storageKey(for: day) else { return [] }
        lock.lock()
        let stored = defaults.array(forKey: key) as? [Int] ?? []
        lock.unlock()
        return Set(stored.filter { $0 > 0 })
    }

    @discardableResult
    func markReported(day: String, entryId: Int) -> Set<Int> {
        guard entryId > 0, let key = Self.storageKey(for: day) else {
            return reportedEntryIds(for: day)
        }
        lock.lock()
        var current = (defaults.array(forKey: key) as? [Int] ?? []).filter { $0 > 0 }
        if !current.contains(entryId) {
            current.append(entryId)
            defaults.set(current, forKey: key)
        }
        lock.unlock()
        return Set(current)
    }

    func clearAll() {
        lock.lock()
        for key in defaults.dictionaryRepresentation().keys where key.hasPrefix(Self.keyPrefix) {
            defaults.removeObject(forKey: key)
        }
        defaults.removeObject(forKey: Self.legacyHiddenNamesKey)
        lock.unlock()
    }
}

/// One typed board name blocked on this device (`#15642` Call 366, Decision `806: A`).
nonisolated struct DailyGameBoardBlockedEntry15642: Codable, Equatable, Identifiable, Sendable {
    let key: String
    let displayName: String

    var id: String { key }
}

/// Device-only storage for board names blocked by the reader (`#15642` Call 366, Decision `806: A`).
/// Hides matching typed names across every board and every future day on this device only.
final class DailyGameBoardBlockedNamesStore15642: @unchecked Sendable {
    static let shared = DailyGameBoardBlockedNamesStore15642()
    static let storageKey = "bainluck_guess_blocked_names_v1"

    private let defaults: UserDefaults
    private let lock = NSLock()

    init(defaults: UserDefaults = .standard) {
        self.defaults = defaults
    }

    static func normalizedKey(for nickname: String) -> String {
        nickname.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
    }

    func blockedEntries() -> [DailyGameBoardBlockedEntry15642] {
        lock.lock()
        defer { lock.unlock() }
        return readEntriesLocked()
    }

    func isBlocked(nickname: String) -> Bool {
        let key = Self.normalizedKey(for: nickname)
        guard !key.isEmpty else { return false }
        return blockedEntries().contains { $0.key == key }
    }

    @discardableResult
    func block(nickname: String) -> [DailyGameBoardBlockedEntry15642] {
        let trimmed = nickname.trimmingCharacters(in: .whitespacesAndNewlines)
        let key = trimmed.lowercased()
        guard !key.isEmpty else { return blockedEntries() }

        lock.lock()
        var current = readEntriesLocked()
        if !current.contains(where: { $0.key == key }) {
            current.append(DailyGameBoardBlockedEntry15642(key: key, displayName: trimmed))
            writeEntriesLocked(current)
        }
        lock.unlock()
        return current
    }

    @discardableResult
    func unblock(keyOrName: String) -> [DailyGameBoardBlockedEntry15642] {
        let key = Self.normalizedKey(for: keyOrName)
        guard !key.isEmpty else { return blockedEntries() }

        lock.lock()
        var current = readEntriesLocked()
        current.removeAll { $0.key == key }
        writeEntriesLocked(current)
        lock.unlock()
        return current
    }

    func clearAll() {
        lock.lock()
        defaults.removeObject(forKey: Self.storageKey)
        lock.unlock()
    }

    private func readEntriesLocked() -> [DailyGameBoardBlockedEntry15642] {
        guard let data = defaults.data(forKey: Self.storageKey),
              let decoded = try? JSONDecoder().decode([DailyGameBoardBlockedEntry15642].self, from: data) else {
            return []
        }
        var seen: Set<String> = []
        var clean: [DailyGameBoardBlockedEntry15642] = []
        for entry in decoded {
            let k = Self.normalizedKey(for: entry.key)
            let name = entry.displayName.trimmingCharacters(in: .whitespacesAndNewlines)
            guard !k.isEmpty, !name.isEmpty, !seen.contains(k) else { continue }
            seen.insert(k)
            clean.append(DailyGameBoardBlockedEntry15642(key: k, displayName: name))
        }
        return clean
    }

    private func writeEntriesLocked(_ entries: [DailyGameBoardBlockedEntry15642]) {
        if entries.isEmpty {
            defaults.removeObject(forKey: Self.storageKey)
        } else if let encoded = try? JSONEncoder().encode(entries) {
            defaults.set(encoded, forKey: Self.storageKey)
        }
    }
}

/// Clears all device-local Guess state (`Daily`, `Rodeo`, `Showdown`, board reports, and blocked names)
/// when an account is deleted (`#15642` Call 366).
enum DailyGameDeviceStorageCleanup15642 {
    private static let guessPrefixes = ["bl_12619_", "bl_14919_", "bainluck_guess_"]

    static func clearAll(defaults: UserDefaults = .standard) {
        for key in defaults.dictionaryRepresentation().keys {
            if guessPrefixes.contains(where: { key.hasPrefix($0) }) {
                defaults.removeObject(forKey: key)
            }
        }
    }
}

/// Coordinates the two-tap report workflow across public and group boards on iPhone.
@MainActor
final class DailyGameBoardReportController15010: ObservableObject {
    enum RowState: Equatable, Sendable {
        case idle
        case confirming
        case sending
        case reported
        case failed(String)
    }

    struct BoardReportRefreshEvent15642: Equatable, Sendable {
        let id: UUID
        let day: String
        let board: DailyGameBoardReportKind15010
        let groupCode: String?
        let entryId: Int
    }

    typealias EntryReportSubmitter15642 = @MainActor (
        _ entryId: Int,
        _ body: DailyGameGuessEntryReportRequest15642
    ) async throws -> DailyGameGuessEntryReportResponse15642

    static let shared = DailyGameBoardReportController15010()

    @Published private(set) var confirmingEntryId: Int?
    @Published private(set) var sendingEntryIds: Set<Int> = []
    @Published private(set) var errorByEntryId: [Int: String] = [:]
    @Published private(set) var reportedByDay: [String: Set<Int>] = [:]
    @Published private(set) var confirmedBoardKeys: Set<String> = []
    @Published private(set) var blockedEntries: [DailyGameBoardBlockedEntry15642] = []
    @Published private(set) var lastBlockedEntry: DailyGameBoardBlockedEntry15642?
    @Published private(set) var lastReportSuccess15642: BoardReportRefreshEvent15642?

    private let store: DailyGameBoardReportedStore15010
    private let blockedStore: DailyGameBoardBlockedNamesStore15642
    private let submitter: EntryReportSubmitter15642

    init(
        store: DailyGameBoardReportedStore15010 = .shared,
        blockedStore: DailyGameBoardBlockedNamesStore15642? = nil,
        submitter: EntryReportSubmitter15642? = nil
    ) {
        self.store = store
        let resolvedBlockedStore: DailyGameBoardBlockedNamesStore15642 = if let blockedStore {
            blockedStore
        } else if store === DailyGameBoardReportedStore15010.shared {
            .shared
        } else {
            DailyGameBoardBlockedNamesStore15642(defaults: store.defaults)
        }
        self.blockedStore = resolvedBlockedStore
        self.blockedEntries = resolvedBlockedStore.blockedEntries()
        self.submitter = submitter ?? { entryId, body in
            try await APIClient.shared.reportDailyGameBoardEntry15642(
                entryId: entryId,
                day: body.day,
                groupCode: body.groupCode
            )
        }
    }

    private static func boardConfirmationKey(
        board: DailyGameBoardReportKind15010,
        groupCode: String?,
        day: String
    ) -> String {
        let cleanDay = day.trimmingCharacters(in: .whitespacesAndNewlines)
        let cleanGroup = groupCode?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
        return "\(board.rawValue)|\(cleanGroup)|\(cleanDay)"
    }

    func hasConfirmedReport(
        board: DailyGameBoardReportKind15010,
        groupCode: String? = nil,
        day: String
    ) -> Bool {
        confirmedBoardKeys.contains(
            Self.boardConfirmationKey(board: board, groupCode: groupCode, day: day)
        )
    }

    func isNameBlocked(_ nickname: String) -> Bool {
        let key = DailyGameBoardBlockedNamesStore15642.normalizedKey(for: nickname)
        guard !key.isEmpty else { return false }
        return blockedEntries.contains { $0.key == key }
    }

    func blockName(_ nickname: String) {
        let trimmed = nickname.trimmingCharacters(in: .whitespacesAndNewlines)
        let key = trimmed.lowercased()
        guard !key.isEmpty else { return }
        confirmingEntryId = nil
        blockedEntries = blockedStore.block(nickname: trimmed)
        lastBlockedEntry = blockedEntries.first(where: { $0.key == key })
            ?? DailyGameBoardBlockedEntry15642(key: key, displayName: trimmed)
    }

    func unblockName(_ keyOrName: String) {
        let key = DailyGameBoardBlockedNamesStore15642.normalizedKey(for: keyOrName)
        guard !key.isEmpty else { return }
        blockedEntries = blockedStore.unblock(keyOrName: key)
        if lastBlockedEntry?.key == key {
            lastBlockedEntry = nil
        }
    }

    func undoLastBlocked() {
        guard let recent = lastBlockedEntry else { return }
        unblockName(recent.key)
    }

    func clearAllDeviceState() {
        confirmingEntryId = nil
        sendingEntryIds = []
        errorByEntryId = [:]
        reportedByDay = [:]
        confirmedBoardKeys = []
        blockedEntries = []
        lastBlockedEntry = nil
        lastReportSuccess15642 = nil
        store.clearAll()
        blockedStore.clearAll()
    }

    func isEntryHidden(
        entryId: Int,
        day: String,
        nickname: String = "",
        isCurrentPlayer: Bool,
        isHouseRow: Bool = false
    ) -> Bool {
        guard !isCurrentPlayer, !isHouseRow else { return false }
        if state(for: entryId, day: day) == .reported {
            return true
        }
        return isNameBlocked(nickname)
    }

    func visibleSenderNickname(_ sender: String?) -> String? {
        guard let trimmed = sender?.trimmingCharacters(in: .whitespacesAndNewlines),
              !trimmed.isEmpty,
              !isNameBlocked(trimmed) else {
            return nil
        }
        return trimmed
    }

    func visibleGroupEntries(
        from entries: [DailyGameGroupBoardEntry12619],
        day: String,
        currentPlayerEntryId: Int? = nil,
        currentPlayerNickname: String? = nil
    ) -> [DailyGameGroupBoardEntry12619] {
        DailyGameGroupBoardLogic12619.annotatedRows(
            from: entries,
            currentPlayerEntryId: currentPlayerEntryId,
            currentPlayerNickname: currentPlayerNickname,
            senderNickname: nil
        )
        .filter { row in
            !isEntryHidden(
                entryId: row.ranked.entry.entryId,
                day: day,
                nickname: row.ranked.entry.nickname,
                isCurrentPlayer: row.isSelf,
                isHouseRow: false
            )
        }
        .map(\.ranked.entry)
    }

    func visibleGroupRows(
        from entries: [DailyGameGroupBoardEntry12619],
        day: String,
        currentPlayerEntryId: Int? = nil,
        currentPlayerNickname: String? = nil,
        senderNickname: String? = nil
    ) -> [DailyGameGroupBoardLogic12619.AnnotatedRow15024] {
        let visibleEntries = visibleGroupEntries(
            from: entries,
            day: day,
            currentPlayerEntryId: currentPlayerEntryId,
            currentPlayerNickname: currentPlayerNickname
        )
        return DailyGameGroupBoardLogic12619.annotatedRows(
            from: visibleEntries,
            currentPlayerEntryId: currentPlayerEntryId,
            currentPlayerNickname: currentPlayerNickname,
            senderNickname: visibleSenderNickname(senderNickname)
        )
    }

    func state(for entryId: Int, day: String) -> RowState {
        let cleanDay = day.trimmingCharacters(in: .whitespacesAndNewlines)
        if let cached = reportedByDay[cleanDay], cached.contains(entryId) {
            return .reported
        }
        if store.reportedEntryIds(for: cleanDay).contains(entryId) {
            return .reported
        }
        if sendingEntryIds.contains(entryId) {
            return .sending
        }
        if let err = errorByEntryId[entryId] {
            return .failed(err)
        }
        if confirmingEntryId == entryId {
            return .confirming
        }
        return .idle
    }

    func beginConfirm(entryId: Int, day: String) {
        guard case .idle = state(for: entryId, day: day) else { return }
        errorByEntryId[entryId] = nil
        confirmingEntryId = entryId
    }

    func cancelConfirm(entryId: Int) {
        if confirmingEntryId == entryId {
            confirmingEntryId = nil
        }
        errorByEntryId[entryId] = nil
    }

    func submitReport(
        day: String,
        board: DailyGameBoardReportKind15010,
        groupCode: String? = nil,
        entryId: Int
    ) async {
        let cleanDay = day.trimmingCharacters(in: .whitespacesAndNewlines)
        guard entryId > 0, !cleanDay.isEmpty, !sendingEntryIds.contains(entryId) else { return }

        confirmingEntryId = nil
        errorByEntryId[entryId] = nil
        sendingEntryIds.insert(entryId)

        let request = DailyGameBoardReportPayload15010.makeRequest(
            day: cleanDay,
            board: board,
            groupCode: groupCode
        )

        do {
            _ = try await submitter(entryId, request)
            let updated = store.markReported(day: cleanDay, entryId: entryId)
            reportedByDay[cleanDay] = updated
            confirmedBoardKeys.insert(
                Self.boardConfirmationKey(board: board, groupCode: request.groupCode, day: cleanDay)
            )
            lastReportSuccess15642 = BoardReportRefreshEvent15642(
                id: UUID(),
                day: cleanDay,
                board: board,
                groupCode: request.groupCode,
                entryId: entryId
            )
        } catch let apiError as APIError {
            if case .httpError(let statusCode, _) = apiError, statusCode == 429 {
                errorByEntryId[entryId] = DailyGameCopy12619.boardReportRateLimitedError
            } else {
                errorByEntryId[entryId] = DailyGameCopy12619.boardReportError
            }
        } catch {
            errorByEntryId[entryId] = DailyGameCopy12619.boardReportError
        }

        sendingEntryIds.remove(entryId)
    }
}
