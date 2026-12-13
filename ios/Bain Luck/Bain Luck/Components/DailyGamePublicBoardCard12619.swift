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

    @Environment(\.dynamicTypeSize) private var dynamicTypeSize

    init(
        vm: DailyGamePublicBoardViewModel12619,
        currentPlayerEntryId: Int?,
        onPageChange: @escaping (Int) -> Void,
        onRetry: @escaping () -> Void,
        reportController: DailyGameBoardReportController15010 = .shared,
        isToday: Bool = true,
        groupEntryIds: Set<Int> = []
    ) {
        self.vm = vm
        self.currentPlayerEntryId = currentPlayerEntryId
        self.onPageChange = onPageChange
        self.onRetry = onRetry
        self.reportController = reportController
        self.isToday = isToday
        self.groupEntryIds = groupEntryIds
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
            if let me = board.me {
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
                    let isMine = isCurrentPlayer(entry: entry, me: board.me)
                    return !reportController.isEntryHidden(
                        entryId: entry.entryId,
                        day: board.day,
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
            if rows.isEmpty {
                Text(DailyGameCopy12619.publicBoardEmpty)
                    .font(.subheadline)
                    .foregroundStyle(DS.textSecondaryReadable)
                    .fixedSize(horizontal: false, vertical: true)
            } else {
                VStack(alignment: .leading, spacing: 8) {
                    ForEach(rows) { row in
                        switch row {
                        case .human(let entry):
                            let isMine = isCurrentPlayer(entry: entry, me: board.me)
                            entryRow(entry, day: board.day, isMine: isMine)
                        case .pureLuck(let pureLuck):
                            pureLuckRow(pureLuck)
                        }
                    }
                }
            }

            if board.totalPages > 1 {
                pagerView(page: board.page, totalPages: board.totalPages)
            }
        }
    }

    private func isCurrentPlayer(
        entry: DailyGamePublicBoardEntry12619,
        me: DailyGamePublicBoardEntry12619?
    ) -> Bool {
        if let currentPlayerEntryId, entry.entryId == currentPlayerEntryId {
            return true
        }
        if let me, entry.entryId == me.entryId {
            return true
        }
        return false
    }

    @ViewBuilder
    private func entryRow(_ entry: DailyGamePublicBoardEntry12619, day: String, isMine: Bool) -> some View {
        let pointsText = "\(entry.points) points"
        let canReport = DailyGameBoardReportPayload15010.isReportableRow(
            isCurrentPlayer: isMine,
            isHouseRow: false,
            entryId: entry.entryId
        )
        let reportState = canReport ? reportController.state(for: entry.entryId, day: day) : .idle

        VStack(alignment: .leading, spacing: 4) {
            if dynamicTypeSize.isAccessibilitySize {
                VStack(alignment: .leading, spacing: 4) {
                    HStack(spacing: 6) {
                        Text("\(entry.rank).")
                            .font(.subheadline.weight(.bold).monospacedDigit())
                            .foregroundStyle(DS.textSecondaryReadable)
                        Text(entry.nickname)
                            .font(.subheadline.weight(isMine ? .bold : .medium))
                            .foregroundStyle(DS.textPrimary)
                            .fixedSize(horizontal: false, vertical: true)
                        if isMine {
                            youBadge
                        } else if groupEntryIds.contains(entry.entryId) {
                            yourGroupBadge
                        }
                    }
                    if !entry.stepPoints.isEmpty {
                        stepBreakdownRow(stepPoints: entry.stepPoints, stepLabels: entry.stepLabels)
                    }
                    Text(pointsText)
                        .font(.subheadline.weight(.semibold).monospacedDigit())
                        .foregroundStyle(isMine ? DS.greenReadable : DS.textPrimary)
                        .fixedSize(horizontal: false, vertical: true)
                }
                .frame(maxWidth: .infinity, alignment: .leading)
                if canReport {
                    DailyGameBoardReportControl15010(
                        controller: reportController,
                        day: day,
                        board: .publicBoard,
                        groupCode: nil,
                        entryId: entry.entryId
                    )
                }
            } else {
                HStack(alignment: .center, spacing: 8) {
                    Text("\(entry.rank).")
                        .font(.subheadline.weight(.bold).monospacedDigit())
                        .foregroundStyle(DS.textSecondaryReadable)
                    HStack(spacing: 6) {
                        Text(entry.nickname)
                            .font(.subheadline.weight(isMine ? .bold : .medium))
                            .foregroundStyle(DS.textPrimary)
                            .fixedSize(horizontal: false, vertical: true)
                        if isMine {
                            youBadge
                        } else if groupEntryIds.contains(entry.entryId) {
                            yourGroupBadge
                        }
                    }
                    Spacer(minLength: 8)
                    Text(pointsText)
                        .font(.subheadline.weight(.semibold).monospacedDigit())
                        .foregroundStyle(isMine ? DS.greenReadable : DS.textPrimary)
                    if canReport && reportState == .idle {
                        DailyGameBoardReportControl15010(
                            controller: reportController,
                            day: day,
                            board: .publicBoard,
                            groupCode: nil,
                            entryId: entry.entryId
                        )
                    }
                }
                if !entry.stepPoints.isEmpty {
                    stepBreakdownRow(stepPoints: entry.stepPoints, stepLabels: entry.stepLabels)
                        .padding(.leading, 22)
                }
                if canReport && reportState != .idle {
                    DailyGameBoardReportControl15010(
                        controller: reportController,
                        day: day,
                        board: .publicBoard,
                        groupCode: nil,
                        entryId: entry.entryId
                    )
                }
            }
        }
        .padding(.vertical, isMine ? 6 : 2)
        .padding(.horizontal, isMine ? 8 : 0)
        .background(isMine ? DS.surface : Color.clear)
        .clipShape(RoundedRectangle(cornerRadius: 10, style: .continuous))
        .accessibilityIdentifier(isMine ? "dailyGame.publicBoardRow.me" : "dailyGame.publicBoardRow.\(entry.entryId)")
    }

    @ViewBuilder
    private func pureLuckRow(_ pureLuck: DailyGamePublicBoardPureLuck12619) -> some View {
        let pointsText = "\(pureLuck.points) points"
        VStack(alignment: .leading, spacing: 4) {
            if dynamicTypeSize.isAccessibilitySize {
                VStack(alignment: .leading, spacing: 4) {
                    HStack(spacing: 6) {
                        PureLuckFaceView716A(pose: .idle, size: 22)
                        Text(pureLuck.nickname)
                            .font(.subheadline.weight(.semibold))
                            .foregroundStyle(DS.textPrimary)
                            .fixedSize(horizontal: false, vertical: true)
                        randomPillBadge
                    }
                    if !pureLuck.stepPoints.isEmpty {
                        stepBreakdownRow(stepPoints: pureLuck.stepPoints, stepLabels: pureLuck.stepLabels)
                    }
                    Text(pointsText)
                        .font(.subheadline.weight(.semibold).monospacedDigit())
                        .foregroundStyle(DS.textSecondaryReadable)
                        .fixedSize(horizontal: false, vertical: true)
                }
                .frame(maxWidth: .infinity, alignment: .leading)
            } else {
                HStack(alignment: .center, spacing: 8) {
                    PureLuckFaceView716A(pose: .idle, size: 22)
                    HStack(spacing: 6) {
                        Text(pureLuck.nickname)
                            .font(.subheadline.weight(.semibold))
                            .foregroundStyle(DS.textPrimary)
                            .fixedSize(horizontal: false, vertical: true)
                        randomPillBadge
                    }
                    Spacer(minLength: 8)
                    Text(pointsText)
                        .font(.subheadline.weight(.semibold).monospacedDigit())
                        .foregroundStyle(DS.textSecondaryReadable)
                }
                if !pureLuck.stepPoints.isEmpty {
                    stepBreakdownRow(stepPoints: pureLuck.stepPoints, stepLabels: pureLuck.stepLabels)
                        .padding(.leading, 30)
                }
            }
        }
        .padding(.vertical, 4)
        .padding(.horizontal, 8)
        .background(DS.surface)
        .clipShape(RoundedRectangle(cornerRadius: 10, style: .continuous))
        .accessibilityElement(children: .combine)
        .accessibilityIdentifier("dailyGame.publicBoardPureLuckRow")
    }

    private var randomPillBadge: some View {
        Text("Random")
            .font(.caption2.weight(.bold))
            .foregroundStyle(DS.textSecondaryReadable)
            .padding(.horizontal, 7)
            .padding(.vertical, 2)
            .background(DS.cardBg)
            .overlay(Capsule().stroke(DS.border, lineWidth: 1))
            .clipShape(Capsule())
    }

    private var youBadge: some View {
        Text(DailyGameCopy12619.publicBoardYouBadge)
            .font(.caption2.weight(.bold))
            .foregroundStyle(DS.textOnAccent)
            .padding(.horizontal, 7)
            .padding(.vertical, 2)
            .background(DS.blueReadable)
            .clipShape(Capsule())
    }

    private var yourGroupBadge: some View {
        Text(DailyGameCopy12619.yourGroupRowPill)
            .font(.caption2.weight(.bold))
            .foregroundStyle(DS.textSecondaryReadable)
            .padding(.horizontal, 7)
            .padding(.vertical, 2)
            .background(DS.surface)
            .overlay(Capsule().stroke(DS.border, lineWidth: 1))
            .clipShape(Capsule())
            .accessibilityIdentifier("dailyGame.publicBoardYourGroupPill")
    }

    @ViewBuilder
    private func stepBreakdownRow(stepPoints: [Int], stepLabels: [String]) -> some View {
        let names = ["Easy", "Medium", "Hard"]
        HStack(spacing: 10) {
            ForEach(Array(stepPoints.enumerated()), id: \.offset) { idx, pts in
                let lbl = stepLabels.indices.contains(idx) ? stepLabels[idx] : ""
                let showCount = !lbl.isEmpty && lbl != "\(pts)"
                VStack(alignment: .leading, spacing: 1) {
                    Text("\(names.indices.contains(idx) ? names[idx] : "Step \(idx + 1)") \(pts)")
                        .font(.caption2.weight(.bold).monospacedDigit())
                        .foregroundStyle(DS.textSecondaryReadable)
                        .fixedSize(horizontal: false, vertical: true)
                    if showCount {
                        Text(lbl)
                            .font(.caption2.monospacedDigit())
                            .foregroundStyle(DS.textSecondaryReadable)
                            .fixedSize(horizontal: false, vertical: true)
                    }
                }
            }
        }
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
