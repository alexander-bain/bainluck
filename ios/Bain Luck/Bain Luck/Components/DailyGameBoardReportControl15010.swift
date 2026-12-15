import SwiftUI

/// Shared inline action buttons (`Report`, device-only `Block`, close) opened from a board row's
/// `...` button (`#15010` + `#15642` Call 366).
struct DailyGameBoardRowActionMenu15642: View {
    @ObservedObject var controller: DailyGameBoardReportController15010
    let day: String
    let entryId: Int
    let nickname: String
    let onDismiss: () -> Void

    var body: some View {
        HStack(spacing: 4) {
            Button(DailyGameCopy12619.boardReportButton) {
                onDismiss()
                controller.beginConfirm(entryId: entryId, day: day)
            }
            .font(.caption.weight(.semibold))
            .foregroundStyle(DS.textPrimary)
            .buttonStyle(.plain)
            .padding(.horizontal, 10)
            .frame(minWidth: 44, minHeight: 44)
            .background(DS.surface)
            .clipShape(RoundedRectangle(cornerRadius: 10, style: .continuous))
            .overlay(RoundedRectangle(cornerRadius: 10, style: .continuous).stroke(DS.border, lineWidth: 1))
            .contentShape(Rectangle())
            .accessibilityLabel("\(DailyGameCopy12619.boardReportButton) name")
            .accessibilityIdentifier("dailyGame.boardReport.trigger.\(entryId)")

            let trimmedNickname = nickname.trimmingCharacters(in: .whitespacesAndNewlines)
            if !trimmedNickname.isEmpty {
                Button(DailyGameCopy12619.boardBlockButton) {
                    onDismiss()
                    controller.blockName(trimmedNickname)
                }
                .font(.caption.weight(.semibold))
                .foregroundStyle(DS.textPrimary)
                .buttonStyle(.plain)
                .padding(.horizontal, 10)
                .frame(minWidth: 44, minHeight: 44)
                .background(DS.surface)
                .clipShape(RoundedRectangle(cornerRadius: 10, style: .continuous))
                .overlay(RoundedRectangle(cornerRadius: 10, style: .continuous).stroke(DS.border, lineWidth: 1))
                .contentShape(Rectangle())
                .accessibilityLabel("\(DailyGameCopy12619.boardBlockButton) \(trimmedNickname)")
                .accessibilityIdentifier("dailyGame.boardBlock.trigger.\(entryId)")
            }

            Button {
                onDismiss()
            } label: {
                Image(systemName: "xmark")
                    .font(.caption.weight(.bold))
                    .foregroundStyle(DS.textSecondaryReadable)
            }
            .buttonStyle(.plain)
            .frame(minWidth: 44, minHeight: 44)
            .contentShape(Rectangle())
            .accessibilityLabel("Close row actions")
            .accessibilityIdentifier("dailyGame.boardReport.menuClose.\(entryId)")
        }
        .accessibilityElement(children: .contain)
        .accessibilityIdentifier("dailyGame.boardReport.menuPanel.\(entryId)")
    }
}

/// Quiet two-tap `"Report"` control for another player's row on public or group standings
/// (`#15010`, Decision `666: A`). Meets 44pt hit targets and DS light/dark contrast rules.
struct DailyGameBoardReportControl15010: View {
    @ObservedObject var controller: DailyGameBoardReportController15010
    let day: String
    let board: DailyGameBoardReportKind15010
    let groupCode: String?
    let entryId: Int
    var nickname: String = ""

    @Environment(\.dynamicTypeSize) private var dynamicTypeSize
    @State private var menuOpen = false

    var state: DailyGameBoardReportController15010.RowState {
        controller.state(for: entryId, day: day)
    }

    var body: some View {
        switch state {
        case .idle:
            if menuOpen {
                DailyGameBoardRowActionMenu15642(
                    controller: controller,
                    day: day,
                    entryId: entryId,
                    nickname: nickname,
                    onDismiss: { menuOpen = false }
                )
            } else {
                Button {
                    menuOpen = true
                } label: {
                    Image(systemName: "ellipsis.circle")
                        .font(.subheadline.weight(.semibold))
                        .foregroundStyle(DS.textSecondaryReadable)
                }
                .buttonStyle(.plain)
                .frame(minWidth: 44, minHeight: 44)
                .contentShape(Rectangle())
                .accessibilityLabel("More row actions")
                .accessibilityIdentifier("dailyGame.boardReport.menu.\(entryId)")
            }

        case .confirming:
            confirmationView

        case .sending:
            HStack(spacing: 6) {
                ProgressView()
                    .controlSize(.small)
                Text(DailyGameCopy12619.boardReportSending)
                    .font(.caption.weight(.medium))
                    .foregroundStyle(DS.textSecondaryReadable)
                    .fixedSize(horizontal: false, vertical: true)
            }
            .frame(minHeight: 44, alignment: .leading)
            .accessibilityIdentifier("dailyGame.boardReport.sending.\(entryId)")

        case .reported:
            Text(DailyGameCopy12619.boardReportConfirmed)
                .font(.caption.weight(.medium))
                .foregroundStyle(DS.textSecondaryReadable)
                .fixedSize(horizontal: false, vertical: true)
                .padding(.top, 2)
                .accessibilityIdentifier("dailyGame.boardReport.confirmed.\(entryId)")

        case .failed(let message):
            VStack(alignment: .leading, spacing: 4) {
                Text(message)
                    .font(.caption.weight(.medium))
                    .foregroundStyle(DS.danger)
                    .fixedSize(horizontal: false, vertical: true)
                Button(DailyGameCopy12619.boardReportRetry) {
                    Task {
                        await controller.submitReport(
                            day: day,
                            board: board,
                            groupCode: groupCode,
                            entryId: entryId
                        )
                    }
                }
                .font(.caption.weight(.semibold))
                .foregroundStyle(DS.blueReadable)
                .buttonStyle(.plain)
                .frame(minWidth: 44, minHeight: 44, alignment: .leading)
                .contentShape(Rectangle())
                .accessibilityIdentifier("dailyGame.boardReport.retry.\(entryId)")
            }
            .accessibilityIdentifier("dailyGame.boardReport.error.\(entryId)")
        }
    }

    @ViewBuilder
    private var confirmationView: some View {
        let prompt = Text(DailyGameCopy12619.boardReportConfirmPrompt)
            .font(.caption.weight(.medium))
            .foregroundStyle(DS.textSecondaryReadable)
            .fixedSize(horizontal: false, vertical: true)

        let confirmButton = Button(DailyGameCopy12619.boardReportConfirmAction) {
            Task {
                await controller.submitReport(
                    day: day,
                    board: board,
                    groupCode: groupCode,
                    entryId: entryId
                )
            }
        }
        .font(.caption.weight(.semibold))
        .foregroundStyle(DS.danger)
        .buttonStyle(.plain)
        .frame(minWidth: 44, minHeight: 44)
        .contentShape(Rectangle())
        .accessibilityIdentifier("dailyGame.boardReport.confirm.\(entryId)")

        let cancelButton = Button(DailyGameCopy12619.boardReportCancel) {
            controller.cancelConfirm(entryId: entryId)
        }
        .font(.caption.weight(.medium))
        .foregroundStyle(DS.textSecondaryReadable)
        .buttonStyle(.plain)
        .frame(minWidth: 44, minHeight: 44)
        .contentShape(Rectangle())
        .accessibilityIdentifier("dailyGame.boardReport.cancel.\(entryId)")

        if dynamicTypeSize.isAccessibilitySize {
            VStack(alignment: .leading, spacing: 4) {
                prompt
                VStack(alignment: .leading, spacing: 2) {
                    confirmButton
                    cancelButton
                }
            }
        } else {
            HStack(spacing: 12) {
                prompt
                confirmButton
                cancelButton
            }
        }
    }
}

/// Device-only block feedback + undo controls shared across public and group boards (`#15642`, Call 366).
struct DailyGameBoardBlockedBar15642: View {
    @ObservedObject var controller: DailyGameBoardReportController15010
    let board: DailyGameBoardReportKind15010

    @State private var showBlockedList = false

    var body: some View {
        let entries = controller.blockedEntries
        let recent = controller.lastBlockedEntry

        if recent != nil || !entries.isEmpty {
            VStack(alignment: .leading, spacing: 6) {
                if let recent {
                    HStack(alignment: .firstTextBaseline, spacing: 10) {
                        Text(DailyGameCopy12619.boardBlockedConfirmed(recent.displayName))
                            .font(.caption.weight(.medium))
                            .foregroundStyle(DS.textSecondaryReadable)
                            .fixedSize(horizontal: false, vertical: true)
                            .accessibilityIdentifier("dailyGame.boardBlock.confirmed.\(board.rawValue)")

                        Button(DailyGameCopy12619.boardBlockUndo) {
                            controller.undoLastBlocked()
                        }
                        .font(.caption.weight(.semibold))
                        .foregroundStyle(DS.blueReadable)
                        .buttonStyle(.plain)
                        .frame(minWidth: 44, minHeight: 44, alignment: .leading)
                        .contentShape(Rectangle())
                        .accessibilityIdentifier("dailyGame.boardBlock.undo.\(board.rawValue)")
                    }
                }

                if !entries.isEmpty {
                    Button {
                        showBlockedList.toggle()
                    } label: {
                        HStack(spacing: 4) {
                            Text(DailyGameCopy12619.boardBlockedListToggle(count: entries.count))
                                .font(.caption.weight(.medium))
                            Image(systemName: showBlockedList ? "chevron.up" : "chevron.down")
                                .font(.caption2.weight(.semibold))
                        }
                        .foregroundStyle(DS.textSecondaryReadable)
                    }
                    .buttonStyle(.plain)
                    .frame(minHeight: 44, alignment: .leading)
                    .contentShape(Rectangle())
                    .accessibilityIdentifier("dailyGame.boardBlock.manage.\(board.rawValue)")

                    if showBlockedList {
                        VStack(alignment: .leading, spacing: 4) {
                            ForEach(entries) { entry in
                                HStack(alignment: .center, spacing: 8) {
                                    Text(entry.displayName)
                                        .font(.caption.weight(.semibold))
                                        .foregroundStyle(DS.textPrimary)
                                        .fixedSize(horizontal: false, vertical: true)
                                    Spacer(minLength: 8)
                                    Button(DailyGameCopy12619.boardUnblockButton) {
                                        controller.unblockName(entry.key)
                                    }
                                    .font(.caption.weight(.semibold))
                                    .foregroundStyle(DS.blueReadable)
                                    .buttonStyle(.plain)
                                    .frame(minWidth: 44, minHeight: 44, alignment: .trailing)
                                    .contentShape(Rectangle())
                                    .accessibilityLabel("\(DailyGameCopy12619.boardUnblockButton) \(entry.displayName)")
                                    .accessibilityIdentifier("dailyGame.boardBlock.unblock.\(entry.key)")
                                }
                            }
                        }
                        .padding(.leading, 4)
                    }
                }
            }
        }
    }
}
