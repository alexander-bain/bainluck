import Combine
import Foundation

/// Manages loading paged public standings (`GET /api/guess/board`) for the daily game
/// before play and on the finished screen. Keeps the last loaded page on screen during
/// refreshes or page changes so transient errors never blank the board.
@MainActor
final class DailyGamePublicBoardViewModel12619: ObservableObject {
    enum LoadState: Equatable {
        case idle
        case loading
        case loaded(DailyGamePublicBoardResponse12619)
        case failed(String)
    }

    static let defaultPageSize = 20

    @Published private(set) var state: LoadState = .idle
    @Published private(set) var isRefreshing: Bool = false
    @Published private(set) var refreshError: String?
    @Published private(set) var currentPage: Int = 1
    @Published private(set) var lastPointsByPage: [Int: Int] = [:]
    @Published private(set) var lastLoadDetectedConflict545: Bool = false
    @Published private(set) var lastLoadedRequestEntryId555: Int?

    private(set) var requestNumber = 0
    private var trackedDay: String?
    private var lastLoadedRequestKey: String?
    private var inFlightRequestScope545: String?
    private var lastLoadedRequestEntryId545: Int?
    private var conflictedDayGroups545: Set<String> = []
    private(set) var activeGroupCode545: String?
    private var activeEntryId545: Int?
    private var activeIsRestoredAccount555: Bool = false
    private var hasExplicitActiveGroup545: Bool = false
    private let loader: @Sendable (String?, Int, Int, Int?) async throws -> DailyGamePublicBoardResponse12619
    private let snapshotStore: DailyGameGroupStore12619

    func setActiveGroupCode545(
        _ groupCode: String?,
        day: String?,
        entryId: Int? = nil,
        isRestoredAccount: Bool = false
    ) {
        activeGroupCode545 = groupCode
        activeEntryId545 = entryId
        activeIsRestoredAccount555 = isRestoredAccount
        hasExplicitActiveGroup545 = true
        let conflictDay = (day?.isEmpty == false ? day : nil) ?? trackedDay
        if let conflictDay, !conflictDay.isEmpty {
            let groupConflicted = conflictedDayGroups545.contains("\(conflictDay)|\(groupCode ?? "")")
                || conflictedDayGroups545.contains("\(conflictDay)|")
            lastLoadDetectedConflict545 = groupConflicted
            if !groupConflicted && refreshError == DailyGameGroupBoardViewModel12619.dailyPackChangedMessage {
                refreshError = nil
            }
        }
        if let day, !day.isEmpty {
            reconcileLoadedBoardWithSnapshots(
                day: day,
                entryId: entryId,
                groupCode: groupCode,
                isRestoredAccount: isRestoredAccount
            )
        }
    }

    private static func responseForActiveGroupCheck545(
        _ response: DailyGamePublicBoardResponse12619,
        requestEntryId: Int?,
        activeEntryId: Int?
    ) -> DailyGamePublicBoardResponse12619 {
        guard let me = response.me else { return response }
        guard requestEntryId != activeEntryId else { return response }
        if let activeEntryId, me.entryId == activeEntryId {
            return response
        }
        return DailyGamePublicBoardResponse12619(
            day: response.day,
            editionCode: response.editionCode,
            steps: response.steps,
            totalCount: response.totalCount,
            page: response.page,
            pageSize: response.pageSize,
            totalPages: response.totalPages,
            entries: response.entries,
            me: nil,
            pureLuck: response.pureLuck,
            scoreCurve: response.scoreCurve
        )
    }

    func hasConflict545(day: String, groupCode: String? = nil) -> Bool {
        if conflictedDayGroups545.contains("\(day)|\(groupCode ?? "")") {
            return true
        }
        if conflictedDayGroups545.contains("\(day)|") {
            return true
        }
        guard lastLoadDetectedConflict545 else { return false }
        guard trackedDay == nil || trackedDay == day else { return false }
        if let groupCode, hasExplicitActiveGroup545 {
            return activeGroupCode545 == groupCode
        }
        return groupCode == nil
    }

    func clearConflicts545() {
        lastLoadDetectedConflict545 = false
        conflictedDayGroups545.removeAll()
    }

    func verifiedMe555(
        for board: DailyGamePublicBoardResponse12619,
        expectedEntryId: Int?,
        allowWithoutExplicitId: Bool
    ) -> DailyGamePublicBoardEntry12619? {
        guard let me = board.me else { return nil }
        if let expectedEntryId {
            if me.entryId == expectedEntryId || lastLoadedRequestEntryId555 == expectedEntryId {
                return me
            }
            return nil
        }
        return allowWithoutExplicitId ? me : nil
    }

    init(
        loader: (@Sendable (String?, Int, Int, Int?) async throws -> DailyGamePublicBoardResponse12619)? = nil,
        snapshotStore: DailyGameGroupStore12619 = .shared
    ) {
        self.loader = loader ?? { day, page, pageSize, entryId in
            try await APIClient.shared.fetchDailyGamePublicBoard12619(
                day: day,
                page: page,
                pageSize: pageSize,
                entryId: entryId
            )
        }
        self.snapshotStore = snapshotStore
    }

    static func hasAlignedSelfRow545(
        incoming: DailyGamePublicBoardResponse12619,
        snapshots: [DailyGameGroupBoardViewModel12619.ConfirmedSelfBoardSnapshot545],
        entryId: Int?,
        groupCode: String? = nil
    ) -> Bool {
        let daySnapshots = snapshots.filter { snap in
            snap.day == incoming.day && (groupCode == nil || snap.groupCode == groupCode)
        }
        guard !daySnapshots.isEmpty else { return false }

        var candidates: [DailyGamePublicBoardEntry12619] = []
        if let me = incoming.me {
            candidates.append(me)
        }
        let targetIds = Set([entryId, incoming.me?.entryId].compactMap { $0 })
        if !targetIds.isEmpty {
            for row in incoming.entries where targetIds.contains(row.entryId) {
                if !candidates.contains(where: { $0.entryId == row.entryId && $0.points == row.points && $0.stepPoints == row.stepPoints }) {
                    candidates.append(row)
                }
            }
        }
        guard !candidates.isEmpty else { return false }
        for row in candidates {
            let matchingIdSnapshots = daySnapshots.filter { $0.entryId == row.entryId }
            let relevantSnapshots = matchingIdSnapshots.isEmpty ? daySnapshots : matchingIdSnapshots
            let alignedWithAtLeastOne = relevantSnapshots.contains { snap in
                guard row.points == snap.points else { return false }
                if !snap.stepPoints.isEmpty {
                    return row.stepPoints == snap.stepPoints
                }
                return true
            }
            if !alignedWithAtLeastOne {
                return false
            }
        }
        return !isConflictingPublicBoard545(
            incoming: incoming,
            snapshots: snapshots,
            entryId: entryId,
            groupCode: groupCode
        )
    }

    static func isConflictingPublicBoard545(
        incoming: DailyGamePublicBoardResponse12619,
        snapshots: [DailyGameGroupBoardViewModel12619.ConfirmedSelfBoardSnapshot545],
        entryId: Int?,
        groupCode: String? = nil,
        isRestoredAccount: Bool = false
    ) -> Bool {
        let daySnapshots = snapshots.filter { snap in
            snap.day == incoming.day && (groupCode == nil || snap.groupCode == groupCode)
        }
        guard !daySnapshots.isEmpty else { return false }

        if isRestoredAccount {
            guard let expectedId = entryId, expectedId > 0 else { return false }
            var restoredCandidates: [DailyGamePublicBoardEntry12619] = []
            if let me = incoming.me, me.entryId == expectedId {
                restoredCandidates.append(me)
            }
            for row in incoming.entries where row.entryId == expectedId {
                if !restoredCandidates.contains(where: { $0.entryId == row.entryId && $0.points == row.points && $0.stepPoints == row.stepPoints }) {
                    restoredCandidates.append(row)
                }
            }
            guard !restoredCandidates.isEmpty else { return false }
            for row in restoredCandidates {
                let matchingIdSnapshots = daySnapshots.filter { $0.entryId == row.entryId }
                guard !matchingIdSnapshots.isEmpty else { continue }
                for snap in matchingIdSnapshots {
                    if row.points != snap.points {
                        return true
                    }
                    if !snap.stepPoints.isEmpty && !row.stepPoints.isEmpty && row.stepPoints != snap.stepPoints {
                        return true
                    }
                }
            }
            return false
        }

        var candidates: [DailyGamePublicBoardEntry12619] = []
        if let me = incoming.me {
            candidates.append(me)
        }
        let targetIds = Set([entryId, incoming.me?.entryId].compactMap { $0 })
        if !targetIds.isEmpty {
            for row in incoming.entries where targetIds.contains(row.entryId) {
                if !candidates.contains(where: { $0.entryId == row.entryId && $0.points == row.points && $0.stepPoints == row.stepPoints }) {
                    candidates.append(row)
                }
            }
        }
        guard !candidates.isEmpty else { return false }

        for row in candidates {
            let matchingIdSnapshots = daySnapshots.filter { $0.entryId == row.entryId }
            if !matchingIdSnapshots.isEmpty {
                for snap in matchingIdSnapshots {
                    if row.points != snap.points {
                        return true
                    }
                    if !snap.stepPoints.isEmpty && !row.stepPoints.isEmpty && row.stepPoints != snap.stepPoints {
                        return true
                    }
                }
            } else {
                let alignsWithAny = daySnapshots.contains { snap in
                    row.points == snap.points &&
                        (snap.stepPoints.isEmpty || row.stepPoints.isEmpty || row.stepPoints == snap.stepPoints)
                }
                if !alignsWithAny {
                    return true
                }
            }
        }
        return false
    }

    func previousPageLastPoints(for page: Int) -> Int? {
        guard page > 1 else { return nil }
        return lastPointsByPage[page - 1]
    }

    /// Loads initial board state only if this exact `(day, page, entryId)` tuple is not
    /// already `.loaded`, preventing `.task` from flashing `ProgressView()` over an
    /// already-rendered board on view mounts or re-entries. Explicit pull-to-refresh, retry,
    /// and page-change actions continue to call `load(...)`.
    func reconcileLoadedBoardWithSnapshots(
        day: String,
        entryId: Int? = nil,
        groupCode: String? = nil,
        isRestoredAccount: Bool? = nil
    ) {
        guard case .loaded(let existing) = state, existing.day == day else { return }
        let resolvedRestored = isRestoredAccount ?? activeIsRestoredAccount555
        let sanitized = Self.responseForActiveGroupCheck545(
            existing,
            requestEntryId: lastLoadedRequestEntryId545,
            activeEntryId: entryId
        )
        let snapshots = snapshotStore.confirmedSelfSnapshots(dayPT: day)
        if Self.isConflictingPublicBoard545(
            incoming: sanitized,
            snapshots: snapshots,
            entryId: entryId,
            groupCode: groupCode,
            isRestoredAccount: resolvedRestored
        ) {
            state = .failed(DailyGameGroupBoardViewModel12619.dailyPackChangedMessage)
            lastLoadedRequestEntryId545 = nil
            lastLoadedRequestEntryId555 = nil
            lastLoadedRequestKey = nil
            refreshError = DailyGameGroupBoardViewModel12619.dailyPackChangedMessage
            conflictedDayGroups545.insert("\(day)|\(groupCode ?? "")")
            lastLoadDetectedConflict545 = true
            isRefreshing = false
        } else if sanitized != existing {
            state = .loaded(sanitized)
            lastLoadedRequestEntryId545 = entryId
            lastLoadedRequestEntryId555 = entryId
            lastLoadedRequestKey = nil
        }
    }

    func loadIfNeeded(
        day: String? = nil,
        page: Int = 1,
        entryId: Int? = nil,
        groupCode: String? = nil,
        isRestoredAccount: Bool? = nil
    ) async {
        let targetPage = max(1, page)
        let requestedDay = day ?? DailyGameBadge625A.pacificDayString()
        let resolvedRestored = isRestoredAccount ?? activeIsRestoredAccount555
        let requestKey = "\(requestedDay)|\(targetPage)|\(entryId ?? -1)|\(groupCode ?? "")|\(resolvedRestored ? 1 : 0)"
        let requestScope = "\(requestedDay)|\(entryId ?? -1)|\(groupCode ?? "")|\(resolvedRestored ? 1 : 0)"
        if case .loaded = state, lastLoadedRequestKey == requestKey {
            if isRefreshing && inFlightRequestScope545 == requestScope {
                return
            }
            requestNumber += 1
            inFlightRequestScope545 = nil
            isRefreshing = false
            return
        }
        await load(
            day: requestedDay,
            page: targetPage,
            entryId: entryId,
            groupCode: groupCode,
            isRestoredAccount: resolvedRestored
        )
    }

    func load(
        day: String? = nil,
        page: Int = 1,
        entryId: Int? = nil,
        groupCode: String? = nil,
        isRestoredAccount: Bool? = nil
    ) async {
        let targetPage = max(1, page)
        let requestedDay = day ?? DailyGameBadge625A.pacificDayString()
        let resolvedRestored = isRestoredAccount ?? activeIsRestoredAccount555
        let requestKey = "\(requestedDay)|\(targetPage)|\(entryId ?? -1)|\(groupCode ?? "")|\(resolvedRestored ? 1 : 0)"
        let requestScope = "\(requestedDay)|\(entryId ?? -1)|\(groupCode ?? "")|\(resolvedRestored ? 1 : 0)"
        requestNumber += 1
        let currentRequest = requestNumber
        inFlightRequestScope545 = requestScope
        if hasExplicitActiveGroup545 && activeGroupCode545 == groupCode {
            activeEntryId545 = entryId
            if let isRestoredAccount {
                activeIsRestoredAccount555 = isRestoredAccount
            }
        }
        let currentActiveGroupAtStart: String? = hasExplicitActiveGroup545 ? activeGroupCode545 : groupCode
        let conflictKey = "\(requestedDay)|\(groupCode ?? "")"
        let activeConflictKeyAtStart = "\(requestedDay)|\(currentActiveGroupAtStart ?? "")"
        lastLoadDetectedConflict545 = conflictedDayGroups545.contains(conflictKey)
            || conflictedDayGroups545.contains(activeConflictKeyAtStart)
            || conflictedDayGroups545.contains("\(requestedDay)|")
        let hasExistingBoard: Bool = {
            if case .loaded(let board) = state { return board.day == requestedDay }
            return false
        }()

        if hasExistingBoard {
            isRefreshing = true
            refreshError = nil
        } else {
            state = .loading
            lastLoadedRequestEntryId545 = nil
            lastLoadedRequestEntryId555 = nil
            isRefreshing = false
            currentPage = 1
            lastPointsByPage.removeAll()
            refreshError = nil
        }

        do {
            // In a task of its own: a pull's task ends when the page redraws under it (#16703).
            let response = try await Task {
                try await loader(requestedDay, targetPage, Self.defaultPageSize, entryId)
            }.value
            let daySnapshots = snapshotStore.confirmedSelfSnapshots(dayPT: response.day)
            let currentActiveGroup: String? = hasExplicitActiveGroup545 ? activeGroupCode545 : groupCode
            let responseConflictKey = "\(response.day)|\(groupCode ?? "")"
            let activeConflictKey = "\(response.day)|\(currentActiveGroup ?? "")"
            let detectedRequestConflict = Self.isConflictingPublicBoard545(
                incoming: response,
                snapshots: daySnapshots,
                entryId: entryId,
                groupCode: groupCode,
                isRestoredAccount: resolvedRestored
            )
            let currentActiveEntryId: Int? = hasExplicitActiveGroup545 ? activeEntryId545 : entryId
            let currentActiveRestored: Bool = hasExplicitActiveGroup545 ? activeIsRestoredAccount555 : resolvedRestored
            if detectedRequestConflict {
                let isDifferentGroupOrDay = currentActiveGroup != groupCode
                    || (trackedDay != nil && trackedDay != response.day)
                let sameEntryOrCurrentRequest = currentRequest == requestNumber
                    || isDifferentGroupOrDay
                    || entryId == nil
                    || currentActiveEntryId == nil
                    || entryId == currentActiveEntryId
                if sameEntryOrCurrentRequest {
                    conflictedDayGroups545.insert(responseConflictKey)
                    if !isDifferentGroupOrDay {
                        lastLoadDetectedConflict545 = true
                    }
                }
            }
            guard currentRequest == requestNumber else { return }
            let activeResponse = Self.responseForActiveGroupCheck545(
                response,
                requestEntryId: entryId,
                activeEntryId: currentActiveEntryId
            )
            let detectedActiveConflict: Bool = {
                guard currentActiveGroup != groupCode else { return false }
                return Self.isConflictingPublicBoard545(
                    incoming: activeResponse,
                    snapshots: daySnapshots,
                    entryId: currentActiveEntryId,
                    groupCode: currentActiveGroup,
                    isRestoredAccount: currentActiveRestored
                )
            }()
            if detectedActiveConflict {
                conflictedDayGroups545.insert(activeConflictKey)
            }
            let activeGroupConflict = (currentActiveGroup == groupCode)
                ? detectedRequestConflict
                : detectedActiveConflict
            if activeGroupConflict {
                lastLoadDetectedConflict545 = true
                refreshError = DailyGameGroupBoardViewModel12619.dailyPackChangedMessage
                if !hasExistingBoard {
                    state = .failed(DailyGameGroupBoardViewModel12619.dailyPackChangedMessage)
                    lastLoadedRequestEntryId545 = nil
                }
                if currentRequest == requestNumber {
                    inFlightRequestScope545 = nil
                    isRefreshing = false
                }
                return
            }
            if detectedRequestConflict {
                if currentRequest == requestNumber {
                    inFlightRequestScope545 = nil
                    isRefreshing = false
                }
                return
            }
            if trackedDay != response.day {
                trackedDay = response.day
                lastPointsByPage = [:]
            }
            if let lastPoints = response.entries.last?.points {
                lastPointsByPage[response.page] = lastPoints
            } else {
                lastPointsByPage.removeValue(forKey: response.page)
            }
            currentPage = max(1, response.page)
            state = .loaded(activeResponse)
            let strippedForeignMe = (activeResponse.me == nil && response.me != nil)
            lastLoadedRequestKey = strippedForeignMe ? nil : requestKey
            let resolvedLoadedEntryId = strippedForeignMe ? currentActiveEntryId : entryId
            lastLoadedRequestEntryId545 = resolvedLoadedEntryId
            lastLoadedRequestEntryId555 = resolvedLoadedEntryId
            let alignedForRequest = Self.hasAlignedSelfRow545(
                incoming: response,
                snapshots: daySnapshots,
                entryId: entryId,
                groupCode: groupCode
            )
            let alignedForActive: Bool = {
                guard currentActiveGroup != groupCode else { return alignedForRequest }
                return Self.hasAlignedSelfRow545(
                    incoming: activeResponse,
                    snapshots: daySnapshots,
                    entryId: currentActiveEntryId,
                    groupCode: currentActiveGroup
                )
            }()
            if alignedForRequest {
                conflictedDayGroups545.remove(responseConflictKey)
            }
            if currentActiveGroup != groupCode && alignedForActive {
                conflictedDayGroups545.remove(activeConflictKey)
            }
            if (alignedForRequest || alignedForActive)
                && (groupCode == nil
                    || (currentActiveGroup == nil && currentActiveGroup != groupCode && alignedForActive)
                    || Self.hasAlignedSelfRow545(
                        incoming: response,
                        snapshots: daySnapshots,
                        entryId: entryId,
                        groupCode: nil
                    )) {
                conflictedDayGroups545.remove("\(response.day)|")
            }
            let stillConflicted = (currentActiveGroup == groupCode && conflictedDayGroups545.contains(responseConflictKey))
                || conflictedDayGroups545.contains(activeConflictKey)
                || conflictedDayGroups545.contains("\(response.day)|")
            lastLoadDetectedConflict545 = stillConflicted
            refreshError = stillConflicted ? DailyGameGroupBoardViewModel12619.dailyPackChangedMessage : nil
        } catch {
            guard currentRequest == requestNumber else { return }
            if hasExistingBoard {
                refreshError = DailyGameCopy12619.publicBoardRefreshError
            } else {
                state = .failed(DailyGameCopy12619.publicBoardLoadError)
                lastLoadedRequestEntryId545 = nil
                lastLoadedRequestEntryId555 = nil
            }
        }
        if currentRequest == requestNumber {
            inFlightRequestScope545 = nil
            isRefreshing = false
        }
    }
}
