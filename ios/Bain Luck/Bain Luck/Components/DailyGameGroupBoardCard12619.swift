import SwiftUI

/// Renders a daily game group's standings (`GET /api/guess/groups/{group_code}`) with honest
/// loading and failed-read states and AX5 stacking (`#12619` Slice 2, `#14341`).
struct DailyGameGroupBoardCard12619: View {
    static let minStateContentHeight: CGFloat = 296
    static let axStateContentHeight: CGFloat = 440
    @ObservedObject var vm: DailyGameGroupBoardViewModel12619
    let groupCode: String
    let day: String?
    let currentPlayerEntryId: Int?
    let currentPlayerNickname: String?
    let senderNickname: String?
    let addScoreTitle: String?
    let onAddScore: (() -> Void)?
    @ObservedObject var reportController: DailyGameBoardReportController15010
    let onChangeName: (() -> Void)?
    let nameSavedNote: String?
    let onJoinFriendInput: ((String) async -> String?)?
    let onChallengeFriend: (() -> Void)?
    let isChallengeBusy: Bool
    let isChecklistOpen: Bool
    let stepNames: [String]
    let pureLuckRow: DailyGameStepBoardRowModel15642?
    let selfFallbackSteps: ([Int?], [String])?
    let isSubmittingAutoScore: Bool
    let isAutoScoreSubmitFailed: Bool
    let isPackChanged: Bool
    let sentScoreReadFailedNote: String?

    @Environment(\.dynamicTypeSize) private var dynamicTypeSize
    @State private var friendInputText: String = ""
    @State private var joinError: String?
    @State private var isJoiningFriend: Bool = false

    init(
        vm: DailyGameGroupBoardViewModel12619,
        groupCode: String,
        day: String? = nil,
        currentPlayerEntryId: Int? = nil,
        currentPlayerNickname: String? = nil,
        senderNickname: String? = nil,
        addScoreTitle: String? = nil,
        onAddScore: (() -> Void)? = nil,
        reportController: DailyGameBoardReportController15010 = .shared,
        onChangeName: (() -> Void)? = nil,
        nameSavedNote: String? = nil,
        onJoinFriendInput: ((String) async -> String?)? = nil,
        onChallengeFriend: (() -> Void)? = nil,
        isChallengeBusy: Bool = false,
        isChecklistOpen: Bool = false,
        stepNames: [String] = ["Easy", "Medium", "Hard"],
        pureLuckRow: DailyGameStepBoardRowModel15642? = nil,
        selfFallbackSteps: ([Int?], [String])? = nil,
        isSubmittingAutoScore: Bool = false,
        isAutoScoreSubmitFailed: Bool = false,
        isPackChanged: Bool = false,
        sentScoreReadFailedNote: String? = nil
    ) {
        self.vm = vm
        self.groupCode = groupCode
        self.day = day
        self.currentPlayerEntryId = currentPlayerEntryId
        self.currentPlayerNickname = currentPlayerNickname
        self.senderNickname = senderNickname
        self.addScoreTitle = addScoreTitle
        self.onAddScore = onAddScore
        self.reportController = reportController
        self.onChangeName = onChangeName
        self.nameSavedNote = nameSavedNote
        self.onJoinFriendInput = onJoinFriendInput
        self.onChallengeFriend = onChallengeFriend
        self.isChallengeBusy = isChallengeBusy
        self.isChecklistOpen = isChecklistOpen
        self.stepNames = stepNames
        self.pureLuckRow = pureLuckRow
        self.selfFallbackSteps = selfFallbackSteps
        self.isSubmittingAutoScore = isSubmittingAutoScore
        self.isAutoScoreSubmitFailed = isAutoScoreSubmitFailed
        self.isPackChanged = isPackChanged
        self.sentScoreReadFailedNote = sentScoreReadFailedNote
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            VStack(alignment: .leading, spacing: 4) {
                Text(DailyGameCopy12619.groupBoardHeading)
                    .font(.headline.weight(.bold))
                    .foregroundStyle(DS.textPrimary)
                    .fixedSize(horizontal: false, vertical: true)

                ZStack(alignment: .leading) {
                    Text("Updated 12:00 PM PT")
                        .font(.caption)
                        .lineLimit(1)
                        .hidden()
                        .accessibilityHidden(true)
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
            }

            let viewportHeight = dynamicTypeSize.isAccessibilitySize
                ? Self.axStateContentHeight
                : Self.minStateContentHeight
            ScrollView(.vertical, showsIndicators: true) {
                stateContent
                    .frame(maxWidth: .infinity, alignment: .topLeading)
            }
            .frame(
                maxWidth: .infinity,
                minHeight: viewportHeight,
                maxHeight: viewportHeight,
                alignment: .topLeading
            )

            let trimmedName = currentPlayerNickname?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
            let addScoreInsideNameSlot = (onChangeName != nil) && trimmedName.isEmpty && (onAddScore != nil && addScoreTitle != nil)
            if let onChangeName {
                let isWaitingOnName: Bool = isSubmittingAutoScore || isAutoScoreSubmitFailed || {
                    switch vm.state {
                    case .idle, .loading:
                        return true
                    case .loaded, .failed:
                        return false
                    }
                }()
                if !trimmedName.isEmpty || isWaitingOnName || addScoreInsideNameSlot {
                    ZStack(alignment: .topLeading) {
                        currentPlayerNameBar(currentName: "Player 0000", onChangeName: {})
                            .hidden()
                            .accessibilityHidden(true)
                        if !trimmedName.isEmpty {
                            currentPlayerNameBar(currentName: trimmedName, onChangeName: onChangeName)
                        } else if let onAddScore, let addScoreTitle {
                            addScoreButton(title: addScoreTitle, action: onAddScore)
                        }
                    }
                }
            }

            if let submissionError = vm.submissionError {
                Text(submissionError)
                    .font(.caption.weight(.medium))
                    .foregroundStyle(DS.danger)
                    .fixedSize(horizontal: false, vertical: true)
            }

            if !addScoreInsideNameSlot, let onAddScore, let addScoreTitle {
                addScoreButton(title: addScoreTitle, action: onAddScore)
            }

            if let onJoinFriendInput {
                DailyGameJoinFriendBoardSection12619(
                    vm: vm,
                    onJoin: onJoinFriendInput,
                    isDisabled: isSubmittingAutoScore || isChallengeBusy || vm.isSubmitting || isPackChanged
                )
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
        .onChange(of: vm.recoveryGeneration) { _, _ in
            joinError = nil
        }
        .onChange(of: reportController.lastReportSuccess15642) { _, event in
            guard let event,
                  case .loaded(let board) = vm.state,
                  board.day == event.day else {
                return
            }
            Task {
                await vm.load(groupCode: groupCode, day: day)
            }
        }
    }

    private static func updatedTimeText(_ date: Date) -> String {
        let formatter = DateFormatter()
        formatter.dateStyle = .none
        formatter.timeStyle = .short
        return "\(formatter.string(from: date)) \(clockZoneLabel(for: date))"
    }

    static func tableRows15642(
        rows: [DailyGameGroupBoardLogic12619.AnnotatedRow15024],
        day: String,
        groupCode: String,
        reportController: DailyGameBoardReportController15010,
        pureLuckRow: DailyGameStepBoardRowModel15642? = nil,
        selfFallbackSteps: ([Int?], [String])? = nil
    ) -> [DailyGameStepBoardRowModel15642] {
        let dotPalette: [Color] = [DS.blueReadable, DS.greenReadable, DS.amber, DS.textSecondaryReadable]
        let topHumanPoints = rows.map(\.ranked.entry.points).max() ?? Int.min
        let pureLuckPointsMax = pureLuckRow?.totalPoints ?? Int.min
        let humanRows: [DailyGameStepBoardRowModel15642] = Array(rows.enumerated()).map { index, row in
            let entry = row.ranked.entry
            let isSelf = row.isSelf
            let canReport = DailyGameBoardReportPayload15010.isReportableRow(
                isCurrentPlayer: isSelf,
                isHouseRow: false,
                entryId: entry.entryId
            )
            let usesFallback = isSelf && entry.stepPoints.isEmpty
            let rawPoints: [Int?] = usesFallback
                ? (selfFallbackSteps?.0 ?? [])
                : entry.stepPoints.map { Optional($0) }
            let rawLabels: [String] = usesFallback
                ? (selfFallbackSteps?.1 ?? [])
                : entry.stepLabels
            return DailyGameStepBoardRowModel15642(
                id: "group-\(row.id)",
                displayName: DailyGameCopy12619.boardDisplayName(forEntryNickname: entry.nickname, isSelf: isSelf),
                subtitle: row.isSender ? DailyGameCopy12619.boardSenderBadge : nil,
                pillBadge: nil,
                dotColor: isSelf ? DS.blueReadable : dotPalette[index % dotPalette.count],
                isSelf: isSelf,
                isHouse: false,
                showCrown: rows.count >= 2 && entry.points == topHumanPoints && entry.points >= pureLuckPointsMax,
                stepPoints: rawPoints,
                stepLabels: rawLabels,
                totalPoints: entry.points,
                accessibilityId: isSelf
                    ? "dailyGame12619.groupBoard.row.me"
                    : "dailyGame12619.groupBoard.row.\(entry.entryId)",
                reportConfig: canReport
                    ? DailyGameStepBoardRowModel15642.ReportConfig(
                        day: day,
                        board: .group,
                        groupCode: groupCode,
                        entryId: entry.entryId,
                        nickname: entry.nickname,
                        controller: reportController
                    )
                    : nil
            )
        }
        return humanRows + (pureLuckRow.map { [$0] } ?? [])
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
                if let sentScoreReadFailedNote {
                    Text(sentScoreReadFailedNote)
                        .font(.caption)
                        .foregroundStyle(DS.textSecondaryReadable)
                        .fixedSize(horizontal: false, vertical: true)
                        .accessibilityIdentifier("dailyGame12619.boardSentReadFailedNote")
                }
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
            let rows = reportController.visibleGroupRows(
                from: response.entries,
                day: response.day,
                currentPlayerEntryId: currentPlayerEntryId,
                currentPlayerNickname: currentPlayerNickname,
                senderNickname: senderNickname
            )
            let builtRows = response.entries.isEmpty
                ? []
                : Self.tableRows15642(
                    rows: rows,
                    day: response.day,
                    groupCode: response.groupCode,
                    reportController: reportController,
                    pureLuckRow: pureLuckRow,
                    selfFallbackSteps: selfFallbackSteps
                )
            if reportController.hasConfirmedReport(
                board: .group,
                groupCode: response.groupCode,
                day: response.day
            ) {
                Text(DailyGameCopy12619.boardReportConfirmed)
                    .font(.caption.weight(.medium))
                    .foregroundStyle(DS.textSecondaryReadable)
                    .fixedSize(horizontal: false, vertical: true)
                    .accessibilityIdentifier("dailyGame12619.groupBoard.reportConfirmed")
            }
            DailyGameBoardBlockedBar15642(controller: reportController, board: .group)
            if builtRows.isEmpty {
                Text(response.entries.isEmpty ? "No scores on this group board yet." : DailyGameCopy12619.boardAllRowsHidden)
                    .font(.subheadline)
                    .foregroundStyle(DS.textSecondaryReadable)
                    .fixedSize(horizontal: false, vertical: true)
            } else {
                VStack(alignment: .leading, spacing: 10) {
                    DailyGameStepBoardTable15642(
                        columnTitle: DailyGameCopy12619.groupBoardHeading,
                        stepNames: stepNames,
                        rows: builtRows
                    )

                    if rows.count == 1 {
                        if isChecklistOpen {
                            Text(DailyGameCopy12619.soloBoardWaitingLine)
                                .font(.subheadline)
                                .foregroundStyle(DS.textSecondaryReadable)
                                .fixedSize(horizontal: false, vertical: true)
                                .accessibilityIdentifier("dailyGame12619.groupBoard.soloInvitation")
                        } else {
                            DailyGameChecklistRowView728(
                                showStatusCircle: false,
                                isDone: false,
                                showActionButton: true,
                                title: DailyGameCopy12619.checklistChallengeTitle,
                                line: DailyGameCopy12619.checklistChallengeLine,
                                cta: DailyGameCopy12619.checklistChallengeCTA,
                                isBusy: isChallengeBusy,
                                isEnabled: onChallengeFriend != nil,
                                buttonAccessibilityId: "dailyGame12619.groupBoard.soloChallengeSend",
                                onTap: { onChallengeFriend?() }
                            )
                            .accessibilityIdentifier("dailyGame12619.groupBoard.soloInvitation")
                        }
                    }
                }
            }
        }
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

    private func addScoreButton(title: String, action: @escaping () -> Void) -> some View {
        Button(title, action: action)
            .buttonStyle(.borderedProminent)
            .tint(DS.blueReadable)
            .disabled(vm.isSubmitting)
            .accessibilityIdentifier("dailyGame12619.groupBoard.addScore")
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
        .disabled(isJoiningFriend || isSubmittingAutoScore || isChallengeBusy || vm.isSubmitting || isPackChanged)
        .accessibilityIdentifier("dailyGame12619.groupBoard.joinSubmit")
    }
}

/// Reusable `"Join a friend's board"` input + submit row shared between
/// `DailyGameGroupBoardCard12619` and the solo/1-person finished screen so players
/// can always paste a current group code or earlier board link (`#16981`).
struct DailyGameJoinFriendBoardSection12619: View {
    @ObservedObject var vm: DailyGameGroupBoardViewModel12619
    let onJoin: (String) async -> String?
    let isDisabled: Bool

    @Environment(\.dynamicTypeSize) private var dynamicTypeSize
    @State private var friendInputText: String = ""
    @State private var joinError: String?
    @State private var isJoiningFriend: Bool = false

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            Divider()

            Text(DailyGameCopy12619.boardJoinHeading)
                .font(.caption.weight(.bold))
                .foregroundStyle(DS.textSecondaryReadable)
                .fixedSize(horizontal: false, vertical: true)

            if dynamicTypeSize.isAccessibilitySize {
                VStack(alignment: .leading, spacing: 8) {
                    joinFriendField
                    joinFriendSubmitButton(fillWidth: true)
                }
            } else {
                HStack(spacing: 8) {
                    joinFriendField
                    joinFriendSubmitButton(fillWidth: false)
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
        .onChange(of: vm.recoveryGeneration) { _, _ in
            joinError = nil
        }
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

    private func joinFriendSubmitButton(fillWidth: Bool) -> some View {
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
        .disabled(isJoiningFriend || isDisabled)
        .accessibilityIdentifier("dailyGame12619.groupBoard.joinSubmit")
    }
}

/// Shared Decision 728 action row used by both the `"Back tomorrow?"` checklist (`#15229`)
/// and the single-player board invitation (`#15234`).
struct DailyGameChecklistRowView728: View {
    let showStatusCircle: Bool
    let isDone: Bool
    let showActionButton: Bool
    let title: String
    let line: String
    let cta: String
    let isBusy: Bool
    let isEnabled: Bool
    let buttonAccessibilityId: String
    let onTap: () -> Void

    @Environment(\.dynamicTypeSize) private var dynamicTypeSize
    @ScaledMetric(relativeTo: .body) private var markSize: CGFloat = 20

    var body: some View {
        let clampedMark = min(28, max(18, markSize))
        VStack(alignment: .leading, spacing: 8) {
            if dynamicTypeSize.isAccessibilitySize {
                HStack(alignment: .top, spacing: 10) {
                    if showStatusCircle {
                        statusCircle(size: clampedMark)
                            .padding(.top, 2)
                    }
                    textBlock
                }
                if showActionButton {
                    actionButton(fillWidth: true)
                }
            } else {
                HStack(alignment: .center, spacing: 10) {
                    if showStatusCircle {
                        statusCircle(size: clampedMark)
                    }
                    textBlock
                    Spacer(minLength: 8)
                    if showActionButton {
                        actionButton(fillWidth: false)
                    }
                }
            }
        }
    }

    @ViewBuilder
    private func statusCircle(size: CGFloat) -> some View {
        if isDone {
            ZStack {
                Circle()
                    .fill(DS.greenReadable)
                Image(systemName: "checkmark")
                    .font(.system(size: size * 0.58, weight: .bold))
                    .foregroundStyle(Color.white)
            }
            .frame(width: size, height: size)
            .accessibilityHidden(true)
        } else {
            Circle()
                .stroke(DS.border, lineWidth: 1.5)
                .frame(width: size, height: size)
                .accessibilityHidden(true)
        }
    }

    private var textBlock: some View {
        VStack(alignment: .leading, spacing: 2) {
            Text(title)
                .font(.subheadline.weight(.bold))
                .foregroundStyle(DS.textPrimary)
                .fixedSize(horizontal: false, vertical: true)
            Text(line)
                .font(.caption)
                .foregroundStyle(DS.textSecondaryReadable)
                .fixedSize(horizontal: false, vertical: true)
        }
        .frame(maxWidth: .infinity, alignment: .leading)
    }

    private func actionButton(fillWidth: Bool) -> some View {
        Button {
            onTap()
        } label: {
            Text(cta)
                .font(.subheadline.weight(.semibold))
                .frame(maxWidth: fillWidth ? .infinity : nil)
        }
        .buttonStyle(.borderedProminent)
        .tint(DS.blueReadable)
        .disabled(isBusy || !isEnabled)
        .accessibilityIdentifier(buttonAccessibilityId)
    }
}
