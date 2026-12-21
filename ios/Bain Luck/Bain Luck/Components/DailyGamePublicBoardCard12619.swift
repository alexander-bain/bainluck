import SwiftUI

/// Renders today's paged public standings (`GET /api/guess/board`) before play and under
/// group standings on the finished screen, matching website placement and AX5 stacking.
struct DailyGamePublicBoardCard12619: View {
    @ObservedObject var vm: DailyGamePublicBoardViewModel12619
    let currentPlayerEntryId: Int?
    let onPageChange: (Int) -> Void
    let onRetry: () -> Void
    @ObservedObject var reportController: DailyGameBoardReportController15010
    let isToday: Bool
    let groupEntryIds: Set<Int>
    let playerScore: Int?
    let allowServerMeWithoutExplicitId: Bool

    @Environment(\.dynamicTypeSize) private var dynamicTypeSize

    init(
        vm: DailyGamePublicBoardViewModel12619,
        currentPlayerEntryId: Int?,
        onPageChange: @escaping (Int) -> Void,
        onRetry: @escaping () -> Void,
        reportController: DailyGameBoardReportController15010 = .shared,
        isToday: Bool = true,
        groupEntryIds: Set<Int> = [],
        playerScore: Int? = nil,
        allowServerMeWithoutExplicitId: Bool = true
    ) {
        self.vm = vm
        self.currentPlayerEntryId = currentPlayerEntryId
        self.onPageChange = onPageChange
        self.onRetry = onRetry
        self.reportController = reportController
        self.isToday = isToday
        self.groupEntryIds = groupEntryIds
        self.playerScore = playerScore
        self.allowServerMeWithoutExplicitId = allowServerMeWithoutExplicitId
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            headerView

            if vm.isRefreshing {
                HStack(spacing: 6) {
                    ProgressView()
                        .controlSize(.small)
                    Text("Refreshing…")
                        .font(.caption)
                        .foregroundStyle(DS.textSecondaryReadable)
                }
                .accessibilityIdentifier("dailyGame.publicBoardRefreshing")
            } else if let refreshError = vm.refreshError {
                Text(refreshError)
                    .font(.caption.weight(.medium))
                    .foregroundStyle(DS.danger)
                    .fixedSize(horizontal: false, vertical: true)
                    .accessibilityIdentifier("dailyGame.publicBoardRefreshError")
            }

            stateContent
        }
        .padding(14)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(DS.cardBg)
        .clipShape(RoundedRectangle(cornerRadius: 16, style: .continuous))
        .overlay(
            RoundedRectangle(cornerRadius: 16, style: .continuous)
                .stroke(DS.border, lineWidth: 1)
        )
        .accessibilityElement(children: .contain)
        .accessibilityIdentifier("dailyGame.publicBoardCard")
        .onChange(of: reportController.lastReportSuccess15642) { _, event in
            guard let event,
                  case .loaded(let board) = vm.state,
                  board.day == event.day else {
                return
            }
            Task {
                await vm.load(
                    day: board.day,
                    page: vm.currentPage,
                    entryId: currentPlayerEntryId
                )
            }
        }
    }

    @ViewBuilder
    private var headerView: some View {
        let loadedDay: String? = {
            guard case .loaded(let board) = vm.state else { return nil }
            return board.day
        }()
        let headingText = DailyGameCopy12619.publicBoardHeading(isToday: isToday, dayPT: loadedDay)
        let countText: String? = {
            guard case .loaded(let board) = vm.state else { return nil }
            return DailyGameCopy12619.publicBoardGamesCount(board.totalCount)
        }()

        if dynamicTypeSize.isAccessibilitySize {
            VStack(alignment: .leading, spacing: 4) {
                Text(headingText)
                    .font(.headline.weight(.bold))
                    .foregroundStyle(DS.textPrimary)
                    .fixedSize(horizontal: false, vertical: true)
                if let countText {
                    Text(countText)
                        .font(.caption.weight(.bold).monospacedDigit())
                        .foregroundStyle(DS.textSecondaryReadable)
                        .fixedSize(horizontal: false, vertical: true)
                        .accessibilityIdentifier("dailyGame.publicBoardCount")
                }
            }
        } else {
            HStack(alignment: .firstTextBaseline, spacing: 8) {
                Text(headingText)
                    .font(.headline.weight(.bold))
                    .foregroundStyle(DS.textPrimary)
                    .fixedSize(horizontal: false, vertical: true)
                Spacer(minLength: 8)
                if let countText {
                    Text(countText)
                        .font(.caption.weight(.bold).monospacedDigit())
                        .foregroundStyle(DS.textSecondaryReadable)
                        .accessibilityIdentifier("dailyGame.publicBoardCount")
                }
            }
        }
    }

    @ViewBuilder
    private var stateContent: some View {
        switch vm.state {
        case .idle, .loading:
            HStack(spacing: 8) {
                ProgressView()
                Text(DailyGameCopy12619.publicBoardLoading)
                    .font(.subheadline)
                    .foregroundStyle(DS.textSecondaryReadable)
                    .fixedSize(horizontal: false, vertical: true)
            }
            .accessibilityIdentifier("dailyGame.publicBoardLoading")

        case .failed(let message):
            VStack(alignment: .leading, spacing: 8) {
                Text(message)
                    .font(.subheadline)
                    .foregroundStyle(DS.textSecondaryReadable)
                    .fixedSize(horizontal: false, vertical: true)
                Button(DailyGameCopy12619.publicBoardRetry) {
                    onRetry()
                }
                .buttonStyle(.borderedProminent)
                .tint(DS.blueReadable)
                .accessibilityIdentifier("dailyGame.publicBoardRetry")
            }

        case .loaded(let board):
            let resolvedMe = effectiveMe(for: board)
            if let me = resolvedMe {
                Text(DailyGameCopy12619.publicBoardPlaceSummary(rank: me.rank, totalCount: board.totalCount))
                    .font(.subheadline.weight(.bold))
                    .foregroundStyle(DS.textPrimary)
                    .fixedSize(horizontal: false, vertical: true)
                    .padding(.horizontal, 12)
                    .padding(.vertical, 8)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .background(DS.surface)
                    .clipShape(RoundedRectangle(cornerRadius: 12, style: .continuous))
                    .overlay(
                        RoundedRectangle(cornerRadius: 12, style: .continuous)
                            .stroke(DS.border, lineWidth: 1)
                    )
                    .accessibilityIdentifier("dailyGame.publicBoardPlace")
            }

            let allRows = DailyGamePublicBoardLogic12619.mergedDisplayRows(
                entries: board.entries,
                pureLuck: board.pureLuck,
                page: board.page,
                totalPages: board.totalPages,
                pageSize: board.pageSize,
                previousPageLastPoints: vm.previousPageLastPoints(for: board.page),
                playerScoreCounts: board.scoreCurve?.parsedPlayerCounts
            )
            let rows = allRows.filter { row in
                switch row {
                case .human(let entry):
                    let isMine = isCurrentPlayer(entry: entry, me: resolvedMe)
                    return !reportController.isEntryHidden(
                        entryId: entry.entryId,
                        day: board.day,
                        nickname: entry.nickname,
                        isCurrentPlayer: isMine,
                        isHouseRow: false
                    )
                case .pureLuck:
                    return true
                }
            }
            if reportController.hasConfirmedReport(board: .publicBoard, groupCode: nil, day: board.day) {
                Text(DailyGameCopy12619.boardReportConfirmed)
                    .font(.caption.weight(.medium))
                    .foregroundStyle(DS.textSecondaryReadable)
                    .fixedSize(horizontal: false, vertical: true)
                    .accessibilityIdentifier("dailyGame.publicBoard.reportConfirmed")
            }
            DailyGameBoardBlockedBar15642(controller: reportController, board: .publicBoard)
            if rows.isEmpty {
                Text(allRows.isEmpty ? DailyGameCopy12619.publicBoardEmpty : DailyGameCopy12619.boardAllRowsHidden)
                    .font(.subheadline)
                    .foregroundStyle(DS.textSecondaryReadable)
                    .fixedSize(horizontal: false, vertical: true)
            } else {
                let resolvedPlayerScore: Int? = {
                    if let mePoints = resolvedMe?.points { return mePoints }
                    if let selfEntry = board.entries.first(where: { isCurrentPlayer(entry: $0, me: resolvedMe) }) {
                        return selfEntry.points
                    }
                    return playerScore
                }()
                let tableRows: [DailyGameStepBoardRowModel15642] = rows.map { row in
                    switch row {
                    case .human(let entry):
                        let isMine = isCurrentPlayer(entry: entry, me: resolvedMe)
                        let inGroup = !isMine && groupEntryIds.contains(entry.entryId)
                        let canReport = DailyGameBoardReportPayload15010.isReportableRow(
                            isCurrentPlayer: isMine,
                            isHouseRow: false,
                            entryId: entry.entryId
                        )
                        let isPreTypedDay = board.day < DailyGameCopy12619.typedNamesVisibilityCutoffDay
                        let isStandInSelf = isMine && (isPreTypedDay || DailyGameCopy12619.isStandInBoardNickname(entry.nickname))
                        return DailyGameStepBoardRowModel15642(
                            id: row.id,
                            displayName: isStandInSelf
                                ? DailyGameCopy12619.selfRowLabel
                                : DailyGameCopy12619.boardDisplayName(forEntryNickname: entry.nickname, isSelf: isMine),
                            subtitle: "#\(entry.rank)",
                            pillBadge: isMine
                                ? (isStandInSelf ? nil : DailyGameCopy12619.publicBoardYouBadge)
                                : (inGroup ? DailyGameCopy12619.yourGroupRowPill : nil),
                            dotColor: isMine ? DS.blueReadable : DS.textSecondaryReadable,
                            isSelf: isMine,
                            isHouse: false,
                            showCrown: false,
                            stepPoints: entry.stepPoints.map { Optional($0) },
                            stepLabels: entry.stepLabels,
                            totalPoints: entry.points,
                            accessibilityId: isMine
                                ? "dailyGame.publicBoardRow.me"
                                : "dailyGame.publicBoardRow.\(entry.entryId)",
                            reportConfig: canReport
                                ? DailyGameStepBoardRowModel15642.ReportConfig(
                                    day: board.day,
                                    board: .publicBoard,
                                    groupCode: nil,
                                    entryId: entry.entryId,
                                    nickname: entry.nickname,
                                    controller: reportController
                                )
                                : nil
                        )
                    case .pureLuck(let pureLuck):
                        let luckPose = resolvedPlayerScore.map {
                            PureLuckPose716A.finalResultPose(playerScore: $0, pureLuckScore: pureLuck.points)
                        } ?? .idle
                        return DailyGameStepBoardRowModel15642(
                            id: row.id,
                            displayName: pureLuck.nickname,
                            subtitle: nil,
                            pillBadge: "Random",
                            dotColor: nil,
                            isSelf: false,
                            isHouse: true,
                            showCrown: false,
                            stepPoints: pureLuck.stepPoints.map { Optional($0) },
                            stepLabels: pureLuck.stepLabels,
                            totalPoints: pureLuck.points,
                            accessibilityId: "dailyGame.publicBoardPureLuckRow",
                            reportConfig: nil,
                            pureLuckPose: luckPose
                        )
                    }
                }
                let stepNames = board.steps.isEmpty
                    ? ["Easy", "Medium", "Hard"]
                    : board.steps.map(\.name)
                DailyGameStepBoardTable15642(
                    columnTitle: DailyGameCopy12619.publicBoardHeading(isToday: isToday, dayPT: board.day),
                    stepNames: stepNames,
                    rows: tableRows
                )
            }

            if board.totalPages > 1 {
                pagerView(page: board.page, totalPages: board.totalPages)
            }
        }
    }

    private func effectiveMe(
        for board: DailyGamePublicBoardResponse12619
    ) -> DailyGamePublicBoardEntry12619? {
        guard let me = board.me else { return nil }
        if let currentPlayerEntryId {
            return me.entryId == currentPlayerEntryId ? me : nil
        }
        return allowServerMeWithoutExplicitId ? me : nil
    }

    private func isCurrentPlayer(
        entry: DailyGamePublicBoardEntry12619,
        me: DailyGamePublicBoardEntry12619?
    ) -> Bool {
        if let currentPlayerEntryId {
            return entry.entryId == currentPlayerEntryId
        }
        guard allowServerMeWithoutExplicitId, let me else {
            return false
        }
        return entry.entryId == me.entryId
    }

    @ViewBuilder
    private func pagerView(page: Int, totalPages: Int) -> some View {
        let prevButton = Button(DailyGameCopy12619.publicBoardPrevious) {
            onPageChange(max(1, page - 1))
        }
        .buttonStyle(.bordered)
        .disabled(page <= 1 || vm.isRefreshing)
        .accessibilityIdentifier("dailyGame.publicBoardPrev")

        let nextButton = Button(DailyGameCopy12619.publicBoardNext) {
            onPageChange(min(totalPages, page + 1))
        }
        .buttonStyle(.bordered)
        .disabled(page >= totalPages || vm.isRefreshing)
        .accessibilityIdentifier("dailyGame.publicBoardNext")

        let pageLabel = Text(DailyGameCopy12619.publicBoardPageLabel(page: page, totalPages: totalPages))
            .font(.caption.weight(.bold).monospacedDigit())
            .foregroundStyle(DS.textSecondaryReadable)
            .fixedSize(horizontal: false, vertical: true)

        if dynamicTypeSize.isAccessibilitySize {
            VStack(alignment: .leading, spacing: 8) {
                pageLabel
                VStack(spacing: 8) {
                    prevButton
                    nextButton
                }
            }
            .padding(.top, 4)
        } else {
            HStack(spacing: 8) {
                prevButton
                Spacer(minLength: 4)
                pageLabel
                Spacer(minLength: 4)
                nextButton
            }
            .padding(.top, 4)
        }
    }
}
