import SwiftUI

/// Renders a daily game group's standings (`GET /api/guess/groups/{group_code}`) with honest
/// loading and failed-read states and AX5 stacking (`#12619` Slice 2).
struct DailyGameGroupBoardCard12619: View {
    @ObservedObject var vm: DailyGameGroupBoardViewModel12619
    let groupCode: String
    let day: String?
    let currentPlayerNickname: String?
    let senderNickname: String?
    let addScoreTitle: String?
    let onAddScore: (() -> Void)?
    @ObservedObject var reportController: DailyGameBoardReportController15010
    let onChangeName: (() -> Void)?
    let nameSavedNote: String?
    let onJoinFriendInput: ((String) async -> String?)?

    @Environment(\.dynamicTypeSize) private var dynamicTypeSize
    @State private var friendInputText: String = ""
    @State private var joinError: String?
    @State private var isJoiningFriend: Bool = false

    init(
        vm: DailyGameGroupBoardViewModel12619,
        groupCode: String,
        day: String? = nil,
        currentPlayerNickname: String? = nil,
        senderNickname: String? = nil,
        addScoreTitle: String? = nil,
        onAddScore: (() -> Void)? = nil,
        reportController: DailyGameBoardReportController15010 = .shared,
        onChangeName: (() -> Void)? = nil,
        nameSavedNote: String? = nil,
        onJoinFriendInput: ((String) async -> String?)? = nil
    ) {
        self.vm = vm
        self.groupCode = groupCode
        self.day = day
        self.currentPlayerNickname = currentPlayerNickname
        self.senderNickname = senderNickname
        self.addScoreTitle = addScoreTitle
        self.onAddScore = onAddScore
        self.reportController = reportController
        self.onChangeName = onChangeName
        self.nameSavedNote = nameSavedNote
        self.onJoinFriendInput = onJoinFriendInput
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
                        .lineLimit(1)
                        .minimumScaleFactor(0.6)
                        .accessibilityIdentifier("dailyGame12619.groupBoard.refreshedAt")
                }
            }

            stateContent

            if let currentName = currentPlayerNickname?.trimmingCharacters(in: .whitespacesAndNewlines),
               !currentName.isEmpty,
               let onChangeName {
                currentPlayerNameBar(currentName: currentName, onChangeName: onChangeName)
            }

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

            if let onJoinFriendInput {
                joinFriendBoardSection(onJoin: onJoinFriendInput)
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
            let rows = DailyGameGroupBoardLogic12619.annotatedRows(
                from: response.entries,
                currentPlayerNickname: currentPlayerNickname,
                senderNickname: senderNickname
            )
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
        _ row: DailyGameGroupBoardLogic12619.AnnotatedRow15024,
        day: String,
        groupCode: String,
        showCrown: Bool
    ) -> some View {
        let entry = row.ranked.entry
        let isSelf = row.isSelf
        let nameText = isSelf ? "\(entry.nickname) (You)" : entry.nickname
        let pointsText = "\(entry.points) points"
        let canReport = DailyGameBoardReportPayload15010.isReportableRow(
            isCurrentPlayer: isSelf,
            entryId: entry.entryId,
            nickname: entry.nickname
        )
        let reportState = canReport ? reportController.state(for: entry.entryId, day: day) : .idle

        VStack(alignment: .leading, spacing: 4) {
            if dynamicTypeSize.isAccessibilitySize {
                VStack(alignment: .leading, spacing: 4) {
                    HStack(spacing: 6) {
                        Text("\(row.ranked.rank).")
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
                    if row.isSender {
                        senderBadge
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
                        entryId: entry.entryId
                    )
                }
            } else {
                HStack(alignment: .center, spacing: 8) {
                    Text("\(row.ranked.rank).")
                        .font(.subheadline.weight(.bold).monospacedDigit())
                        .foregroundStyle(DS.textSecondaryReadable)
                    if showCrown {
                        Image(systemName: "crown.fill")
                            .font(.caption)
                            .foregroundStyle(DS.amber)
                            .accessibilityHidden(true)
                    }
                    VStack(alignment: .leading, spacing: 3) {
                        Text(nameText)
                            .font(.subheadline.weight(row.isLeader ? .bold : .medium))
                            .foregroundStyle(DS.textPrimary)
                            .fixedSize(horizontal: false, vertical: true)
                        if row.isSender {
                            senderBadge
                        }
                    }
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
                            entryId: entry.entryId
                        )
                    }
                }
                if canReport && reportState != .idle {
                    DailyGameBoardReportControl15010(
                        controller: reportController,
                        day: day,
                        board: .group,
                        groupCode: groupCode,
                        entryId: entry.entryId
                    )
                }
            }
        }
        .accessibilityIdentifier(isSelf ? "dailyGame12619.groupBoard.row.me" : "dailyGame12619.groupBoard.row.\(entry.entryId)")
    }

    private var senderBadge: some View {
        Text(DailyGameCopy12619.boardSenderBadge)
            .font(.caption2.weight(.bold))
            .foregroundStyle(DS.blueReadable)
            .fixedSize(horizontal: true, vertical: true)
            .padding(.horizontal, 7)
            .padding(.vertical, 2)
            .background(DS.blueReadable.opacity(0.12))
            .clipShape(Capsule())
            .accessibilityLabel(DailyGameCopy12619.boardSenderBadge)
            .accessibilityIdentifier("dailyGame12619.groupBoard.senderBadge")
    }

    @ViewBuilder
    private func currentPlayerNameBar(
        currentName: String,
        onChangeName: @escaping () -> Void
    ) -> some View {
        VStack(alignment: .leading, spacing: 4) {
            if dynamicTypeSize.isAccessibilitySize {
                VStack(alignment: .leading, spacing: 4) {
                    Text(DailyGameCopy12619.boardCurrentNameLine(currentName))
                        .font(.caption.weight(.medium))
                        .foregroundStyle(DS.textSecondaryReadable)
                        .fixedSize(horizontal: false, vertical: true)
                    changeNameButton(onChangeName: onChangeName)
                }
            } else {
                HStack(alignment: .firstTextBaseline, spacing: 8) {
                    Text(DailyGameCopy12619.boardCurrentNameLine(currentName))
                        .font(.caption.weight(.medium))
                        .foregroundStyle(DS.textSecondaryReadable)
                        .fixedSize(horizontal: false, vertical: true)
                    Spacer(minLength: 8)
                    changeNameButton(onChangeName: onChangeName)
                }
            }

            if let nameSavedNote {
                Text(nameSavedNote)
                    .font(.caption)
                    .foregroundStyle(DS.greenReadable)
                    .fixedSize(horizontal: false, vertical: true)
            }
        }
        .padding(.top, 2)
    }

    private func changeNameButton(onChangeName: @escaping () -> Void) -> some View {
        Button(DailyGameCopy12619.boardChangeNameCTA) {
            onChangeName()
        }
        .font(.caption.weight(.semibold))
        .foregroundStyle(DS.blueReadable)
        .buttonStyle(.plain)
        .frame(minHeight: 32)
        .contentShape(Rectangle())
        .accessibilityIdentifier("dailyGame12619.groupBoard.changeName")
    }

    @ViewBuilder
    private func joinFriendBoardSection(onJoin: @escaping (String) async -> String?) -> some View {
        VStack(alignment: .leading, spacing: 8) {
            Divider()

            Text(DailyGameCopy12619.boardJoinHeading)
                .font(.caption.weight(.bold))
                .foregroundStyle(DS.textSecondaryReadable)
                .fixedSize(horizontal: false, vertical: true)

            if dynamicTypeSize.isAccessibilitySize {
                VStack(alignment: .leading, spacing: 8) {
                    joinFriendField
                    joinFriendSubmitButton(fillWidth: true, onJoin: onJoin)
                }
            } else {
                HStack(spacing: 8) {
                    joinFriendField
                    joinFriendSubmitButton(fillWidth: false, onJoin: onJoin)
                }
            }

            if let joinError {
                Text(joinError)
                    .font(.caption.weight(.medium))
                    .foregroundStyle(DS.danger)
                    .fixedSize(horizontal: false, vertical: true)
                    .accessibilityIdentifier("dailyGame12619.groupBoard.joinError")
            }
        }
        .padding(.top, 2)
    }

    private var joinFriendField: some View {
        TextField(DailyGameCopy12619.boardJoinPlaceholder, text: $friendInputText)
            .font(.subheadline)
            .foregroundStyle(DS.textPrimary)
            .textFieldStyle(.plain)
            .padding(.horizontal, 10)
            .padding(.vertical, 9)
            .background(DS.surface)
            .clipShape(RoundedRectangle(cornerRadius: 10, style: .continuous))
            .overlay(
                RoundedRectangle(cornerRadius: 10, style: .continuous)
                    .stroke(DS.border, lineWidth: 1)
            )
            #if os(iOS)
            .textInputAutocapitalization(.never)
            #endif
            .autocorrectionDisabled()
            .accessibilityIdentifier("dailyGame12619.groupBoard.joinInput")
    }

    private func joinFriendSubmitButton(
        fillWidth: Bool,
        onJoin: @escaping (String) async -> String?
    ) -> some View {
        Button {
            let trimmed = friendInputText.trimmingCharacters(in: .whitespacesAndNewlines)
            guard !trimmed.isEmpty else {
                joinError = DailyGameCopy12619.boardJoinInvalidError
                return
            }
            joinError = nil
            Task {
                isJoiningFriend = true
                defer { isJoiningFriend = false }
                if let errorMessage = await onJoin(trimmed) {
                    joinError = errorMessage
                } else {
                    friendInputText = ""
                }
            }
        } label: {
            Text(DailyGameCopy12619.boardJoinCTA)
                .font(.subheadline.weight(.semibold))
                .frame(maxWidth: fillWidth ? .infinity : nil)
        }
        .buttonStyle(.borderedProminent)
        .tint(DS.blueReadable)
        .disabled(isJoiningFriend)
        .accessibilityIdentifier("dailyGame12619.groupBoard.joinSubmit")
    }
}
