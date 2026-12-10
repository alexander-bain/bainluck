import Combine
import Foundation

/// Which daily-game standings board a name report came from (`#15010`, Decision `666: A`).
nonisolated enum DailyGameBoardReportKind15010: String, Sendable, Equatable {
    case publicBoard = "public"
    case group = "group"
}

/// Pure payload builder matching web PR `#15012` (`reportGuessBoardName`):
/// sends day, board (`public` or `group` + valid `group_code`), and `entry_id` to
/// `POST /api/feedback/bug-report`, without requiring an account or including reporter answers.
nonisolated enum DailyGameBoardReportPayload15010 {
    static func isReportableRow(
        isCurrentPlayer: Bool,
        isHouseRow: Bool = false,
        entryId: Int
    ) -> Bool {
        !isCurrentPlayer && !isHouseRow && entryId > 0
    }

    static func makeSubmission(
        day: String,
        board: DailyGameBoardReportKind15010,
        entryId: Int,
        groupCode: String? = nil
    ) -> BugReportSubmission {
        let cleanDay = day.trimmingCharacters(in: .whitespacesAndNewlines)
        let cleanGroup: String? = {
            guard board == .group,
                  let groupCode,
                  DailyGameGroupBoardLogic12619.isValidGroupCode(groupCode) else {
                return nil
            }
            return groupCode
        }()
        var appState: [String: String] = [
            "kind": "guess_board_name_report",
            "surface": "ios",
            "day": cleanDay,
            "board": board.rawValue,
            "entry_id": String(entryId),
        ]
        if let cleanGroup {
            appState["group_code"] = cleanGroup
        }

        return BugReportSubmission(
            description: "Reported board name",
            screenshotBase64: nil,
            appState: appState,
            notifyOnFix: false
        )
    }
}

/// Device-local per-day storage of reported board entry IDs and normalized hidden names so a
/// reported entry leaves the reporter's boards immediately and entries carrying that name stay
/// hidden on later days on the same phone (`#15394` Row 3 / Call 278).
final class DailyGameBoardReportedStore15010: @unchecked Sendable {
    static let shared = DailyGameBoardReportedStore15010()

    private static let keyPrefix = "bainluck_guess_reported_v1:"
    private static let hiddenNamesKey = "bainluck_guess_hidden_names_v1"
    private let defaults: UserDefaults
    private let lock = NSLock()

    init(defaults: UserDefaults = .standard) {
        self.defaults = defaults
    }

    static func normalizedHiddenName(_ name: String?) -> String? {
        guard let trimmed = name?.trimmingCharacters(in: .whitespacesAndNewlines),
              !trimmed.isEmpty else {
            return nil
        }
        return trimmed.lowercased()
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

    func hiddenNames() -> Set<String> {
        lock.lock()
        let stored = defaults.array(forKey: Self.hiddenNamesKey) as? [String] ?? []
        lock.unlock()
        return Set(stored.compactMap { Self.normalizedHiddenName($0) })
    }

    @discardableResult
    func markReported(day: String, entryId: Int, displayName: String? = nil) -> Set<Int> {
        guard entryId > 0, let key = Self.storageKey(for: day) else {
            return reportedEntryIds(for: day)
        }
        lock.lock()
        var current = (defaults.array(forKey: key) as? [Int] ?? []).filter { $0 > 0 }
        if !current.contains(entryId) {
            current.append(entryId)
            defaults.set(current, forKey: key)
        }
        if let norm = Self.normalizedHiddenName(displayName) {
            var names = (defaults.array(forKey: Self.hiddenNamesKey) as? [String] ?? [])
                .compactMap { Self.normalizedHiddenName($0) }
            if !names.contains(norm) {
                names.append(norm)
                defaults.set(names, forKey: Self.hiddenNamesKey)
            }
        }
        lock.unlock()
        return Set(current)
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

    static let shared = DailyGameBoardReportController15010()

    @Published private(set) var confirmingEntryId: Int?
    @Published private(set) var sendingEntryIds: Set<Int> = []
    @Published private(set) var errorByEntryId: [Int: String] = [:]
    @Published private(set) var reportedByDay: [String: Set<Int>] = [:]
    @Published private(set) var hiddenNames: Set<String> = []
    @Published private(set) var confirmedBoardKeys: Set<String> = []

    private let store: DailyGameBoardReportedStore15010
    private let submitter: @MainActor (BugReportSubmission) async throws -> BugReportResponse

    init(
        store: DailyGameBoardReportedStore15010 = .shared,
        submitter: (@MainActor (BugReportSubmission) async throws -> BugReportResponse)? = nil
    ) {
        self.store = store
        self.hiddenNames = store.hiddenNames()
        self.submitter = submitter ?? { body in
            try await APIClient.shared.submitBugReport(body)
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

    func isEntryHidden(
        entryId: Int,
        displayName: String,
        day: String,
        isCurrentPlayer: Bool,
        isHouseRow: Bool = false
    ) -> Bool {
        guard !isCurrentPlayer, !isHouseRow else { return false }
        if state(for: entryId, day: day) == .reported {
            return true
        }
        if let norm = DailyGameBoardReportedStore15010.normalizedHiddenName(displayName),
           hiddenNames.contains(norm) || store.hiddenNames().contains(norm) {
            return true
        }
        return false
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
        entryId: Int,
        displayName: String? = nil
    ) async {
        let cleanDay = day.trimmingCharacters(in: .whitespacesAndNewlines)
        guard entryId > 0, !cleanDay.isEmpty, !sendingEntryIds.contains(entryId) else { return }

        confirmingEntryId = nil
        errorByEntryId[entryId] = nil
        sendingEntryIds.insert(entryId)

        let payload = DailyGameBoardReportPayload15010.makeSubmission(
            day: cleanDay,
            board: board,
            entryId: entryId,
            groupCode: groupCode
        )

        do {
            _ = try await submitter(payload)
            let updated = store.markReported(day: cleanDay, entryId: entryId, displayName: displayName)
            reportedByDay[cleanDay] = updated
            hiddenNames = store.hiddenNames()
            confirmedBoardKeys.insert(
                Self.boardConfirmationKey(board: board, groupCode: groupCode, day: cleanDay)
            )
        } catch {
            errorByEntryId[entryId] = DailyGameCopy12619.boardReportError
        }

        sendingEntryIds.remove(entryId)
    }
}
