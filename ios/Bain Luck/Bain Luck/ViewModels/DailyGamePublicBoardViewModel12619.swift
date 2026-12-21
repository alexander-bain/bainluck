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
    @Published private(set) var lastLoadedRequestEntryId555: Int?

    private var requestNumber = 0
    private var trackedDay: String?
    private var lastLoadedRequestKey: String?
    private let loader: @Sendable (String?, Int, Int, Int?) async throws -> DailyGamePublicBoardResponse12619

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
        loader: (@Sendable (String?, Int, Int, Int?) async throws -> DailyGamePublicBoardResponse12619)? = nil
    ) {
        self.loader = loader ?? { day, page, pageSize, entryId in
            try await APIClient.shared.fetchDailyGamePublicBoard12619(
                day: day,
                page: page,
                pageSize: pageSize,
                entryId: entryId
            )
        }
    }

    func previousPageLastPoints(for page: Int) -> Int? {
        guard page > 1 else { return nil }
        return lastPointsByPage[page - 1]
    }

    /// Loads initial board state only if this exact `(day, page, entryId)` tuple is not
    /// already `.loaded`, preventing `.task` from flashing `ProgressView()` over an
    /// already-rendered board on view mounts or re-entries. Explicit pull-to-refresh, retry,
    /// and page-change actions continue to call `load(...)`.
    func loadIfNeeded(day: String? = nil, page: Int = 1, entryId: Int? = nil) async {
        let targetPage = max(1, page)
        let requestedDay = day ?? DailyGameBadge625A.pacificDayString()
        let requestKey = "\(requestedDay)|\(targetPage)|\(entryId ?? -1)"
        if case .loaded = state, lastLoadedRequestKey == requestKey {
            return
        }
        await load(day: requestedDay, page: targetPage, entryId: entryId)
    }

    func load(day: String? = nil, page: Int = 1, entryId: Int? = nil) async {
        let targetPage = max(1, page)
        let requestedDay = day ?? DailyGameBadge625A.pacificDayString()
        let requestKey = "\(requestedDay)|\(targetPage)|\(entryId ?? -1)"
        requestNumber += 1
        let currentRequest = requestNumber
        let hasExistingBoard: Bool = {
            if case .loaded(let board) = state { return board.day == requestedDay }
            return false
        }()

        if hasExistingBoard {
            isRefreshing = true
            refreshError = nil
        } else {
            state = .loading
            lastLoadedRequestEntryId555 = nil
            isRefreshing = false
            currentPage = 1
            lastPointsByPage.removeAll()
            refreshError = nil
        }

        do {
            let response = try await loader(requestedDay, targetPage, Self.defaultPageSize, entryId)
            guard currentRequest == requestNumber else { return }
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
            state = .loaded(response)
            lastLoadedRequestKey = requestKey
            lastLoadedRequestEntryId555 = entryId
            refreshError = nil
        } catch {
            guard currentRequest == requestNumber else { return }
            if hasExistingBoard {
                refreshError = DailyGameCopy12619.publicBoardRefreshError
            } else {
                state = .failed(DailyGameCopy12619.publicBoardLoadError)
                lastLoadedRequestEntryId555 = nil
            }
        }
        if currentRequest == requestNumber {
            isRefreshing = false
        }
    }
}
