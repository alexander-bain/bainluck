import SwiftUI

/// Renders a daily game group's standings (`GET /api/guess/groups/{group_code}`) with honest
/// loading and failed-read states and AX5 stacking (`#12619` Slice 2).
struct DailyGameGroupBoardCard12619: View {
    @ObservedObject var vm: DailyGameGroupBoardViewModel12619
    let groupCode: String
    let day: String?
    let currentPlayerNickname: String?
    let addScoreTitle: String?
    let onAddScore: (() -> Void)?
    @ObservedObject var reportController: DailyGameBoardReportController15010

    @Environment(\.dynamicTypeSize) private var dynamicTypeSize

    init(
        vm: DailyGameGroupBoardViewModel12619,
        groupCode: String,
        day: String? = nil,
        currentPlayerNickname: String? = nil,
        addScoreTitle: String? = nil,
        onAddScore: (() -> Void)? = nil,
        reportController: DailyGameBoardReportController15010 = .shared
    ) {
        self.vm = vm
        self.groupCode = groupCode
        self.day = day
        self.currentPlayerNickname = currentPlayerNickname
        self.addScoreTitle = addScoreTitle
        self.onAddScore = onAddScore
        self.reportController = reportController
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            VStack(alignment: .leading, spacing: 4) {
                Text("Group standings")
                    .font(.headline.weight(.bold))
                    .foregroundStyle(DS.textPrimary)
                    .fixedSize(horizontal: false, vertical: true)

                if vm.isRefreshing {
                    HStack(spacing: 6) {
                        ProgressView()
                            .controlSize(.small)
                        Text("Refreshing…")
                            .font(.caption)
                            .foregroundStyle(DS.textSecondaryReadable)
                    }
                    .accessibilityIdentifier("dailyGame12619.groupBoard.refreshing")
                } else if let refreshError = vm.refreshError {
                    Text(refreshError)
                        .font(.caption.weight(.medium))
                        .foregroundStyle(DS.danger)
                        .fixedSize(horizontal: false, vertical: true)
                        .accessibilityIdentifier("dailyGame12619.groupBoard.refreshError")
                } else if let refreshedAt = vm.lastRefreshedAt {
                    Text("Updated \(Self.updatedTimeText(refreshedAt))")
                        .font(.caption)
                        .foregroundStyle(DS.textSecondaryReadable)
                        .accessibilityIdentifier("dailyGame12619.groupBoard.refreshedAt")
                }
            }

            stateContent

            if let submissionError = vm.submissionError {
                Text(submissionError)
                    .font(.caption.weight(.medium))
                    .foregroundStyle(DS.danger)
                    .fixedSize(horizontal: false, vertical: true)
            }

            if let onAddScore, let addScoreTitle {
                Button(addScoreTitle) {
                    onAddScore()
                }
                .buttonStyle(.borderedProminent)
                .tint(DS.blueReadable)
                .disabled(vm.isSubmitting)
                .accessibilityIdentifier("dailyGame12619.groupBoard.addScore")
            }
        }
        .padding(14)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(DS.cardBg)
        .clipShape(RoundedRectangle(cornerRadius: 16, style: .continuous))
        .overlay(
            RoundedRectangle(cornerRadius: 16, style: .continuous)
                .stroke(DS.border, lineWidth: 1)
        )
        .accessibilityIdentifier("dailyGame12619.groupBoard")
    }

    private static func updatedTimeText(_ date: Date) -> String {
        let formatter = DateFormatter()
        formatter.dateStyle = .none
        formatter.timeStyle = .short
        return formatter.string(from: date)
    }

    @ViewBuilder
    private var stateContent: some View {
        switch vm.state {
        case .idle, .loading:
            HStack(spacing: 8) {
                ProgressView()
                Text("Loading group standings…")
                    .font(.subheadline)
                    .foregroundStyle(DS.textSecondaryReadable)
            }

        case .failed(let message):
            VStack(alignment: .leading, spacing: 8) {
                Text(message)
                    .font(.subheadline)
                    .foregroundStyle(DS.textSecondaryReadable)
                    .fixedSize(horizontal: false, vertical: true)
                Button("Try again") {
                    Task { await vm.load(groupCode: groupCode, day: day) }
                }
                .buttonStyle(.borderedProminent)
                .tint(DS.blueReadable)
            }

        case .loaded(let response):
            let rows = DailyGameGroupBoardLogic12619.rankedRows(from: response.entries)
            if rows.isEmpty {
                Text("No scores on this group board yet.")
                    .font(.subheadline)
                    .foregroundStyle(DS.textSecondaryReadable)
                    .fixedSize(horizontal: false, vertical: true)
            } else {
                VStack(alignment: .leading, spacing: 10) {
                    ForEach(rows) { row in
                        standingRow(
                            row,
                            day: response.day,
                            groupCode: response.groupCode,
                            showCrown: rows.count >= 2 && row.isLeader
                        )
                    }
                }
            }
        }
    }

    @ViewBuilder
    private func standingRow(
        _ row: DailyGameGroupBoardLogic12619.RankedRow,
        day: String,
        groupCode: String,
        showCrown: Bool
    ) -> some View {
        let isSelf = currentPlayerNickname.map {
            $0.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
                == row.entry.nickname.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        } ?? false
        let nameText = isSelf ? "\(row.entry.nickname) (You)" : row.entry.nickname
        let pointsText = "\(row.entry.points) points"
        let canReport = DailyGameBoardReportPayload15010.isReportableRow(
            isCurrentPlayer: isSelf,
            entryId: row.entry.entryId,
            nickname: row.entry.nickname
        )
        let reportState = canReport ? reportController.state(for: row.entry.entryId, day: day) : .idle

        VStack(alignment: .leading, spacing: 4) {
            if dynamicTypeSize.isAccessibilitySize {
                VStack(alignment: .leading, spacing: 4) {
                    HStack(spacing: 6) {
                        Text("\(row.rank).")
                            .font(.subheadline.weight(.bold).monospacedDigit())
                            .foregroundStyle(DS.textSecondaryReadable)
                        if showCrown {
                            Image(systemName: "crown.fill")
                                .font(.subheadline)
                                .foregroundStyle(DS.amber)
                                .accessibilityHidden(true)
                        }
                        Text(nameText)
                            .font(.subheadline.weight(row.isLeader ? .bold : .medium))
                            .foregroundStyle(DS.textPrimary)
                            .fixedSize(horizontal: false, vertical: true)
                    }
                    Text(pointsText)
                        .font(.subheadline.weight(.semibold).monospacedDigit())
                        .foregroundStyle(row.isLeader ? DS.greenReadable : DS.textPrimary)
                }
                if canReport {
                    DailyGameBoardReportControl15010(
                        controller: reportController,
                        day: day,
                        board: .group,
                        groupCode: groupCode,
                        entryId: row.entry.entryId
                    )
                }
            } else {
                HStack(alignment: .center, spacing: 8) {
                    Text("\(row.rank).")
                        .font(.subheadline.weight(.bold).monospacedDigit())
                        .foregroundStyle(DS.textSecondaryReadable)
                    if showCrown {
                        Image(systemName: "crown.fill")
                            .font(.caption)
                            .foregroundStyle(DS.amber)
                            .accessibilityHidden(true)
                    }
                    Text(nameText)
                        .font(.subheadline.weight(row.isLeader ? .bold : .medium))
                        .foregroundStyle(DS.textPrimary)
                        .fixedSize(horizontal: false, vertical: true)
                    Spacer(minLength: 8)
                    Text(pointsText)
                        .font(.subheadline.weight(.semibold).monospacedDigit())
                        .foregroundStyle(row.isLeader ? DS.greenReadable : DS.textPrimary)
                    if canReport && reportState == .idle {
                        DailyGameBoardReportControl15010(
                            controller: reportController,
                            day: day,
                            board: .group,
                            groupCode: groupCode,
                            entryId: row.entry.entryId
                        )
                    }
                }
                if canReport && reportState != .idle {
                    DailyGameBoardReportControl15010(
                        controller: reportController,
                        day: day,
                        board: .group,
                        groupCode: groupCode,
                        entryId: row.entry.entryId
                    )
                }
            }
        }
        .accessibilityIdentifier(isSelf ? "dailyGame12619.groupBoard.row.me" : "dailyGame12619.groupBoard.row.\(row.entry.entryId)")
    }
}
