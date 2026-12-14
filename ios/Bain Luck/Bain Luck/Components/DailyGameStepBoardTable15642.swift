import SwiftUI

private struct HighlightedRowAnchorsKey15642: PreferenceKey {
    static let defaultValue: [String: [Anchor<CGRect>]] = [:]

    static func reduce(value: inout [String: [Anchor<CGRect>]], nextValue: () -> [String: [Anchor<CGRect>]]) {
        for (key, anchors) in nextValue() {
            value[key, default: []].append(contentsOf: anchors)
        }
    }
}

/// One row in a 5-column Daily results standings table (`Your group` or `Everyone today`).
struct DailyGameStepBoardRowModel15642: Identifiable {
    struct ReportConfig {
        let day: String
        let board: DailyGameBoardReportKind15010
        let groupCode: String?
        let entryId: Int
        let controller: DailyGameBoardReportController15010
    }

    let id: String
    let displayName: String
    let subtitle: String?
    let pillBadge: String?
    let dotColor: Color?
    let isSelf: Bool
    let isHouse: Bool
    let showCrown: Bool
    let stepPoints: [Int?]
    let stepLabels: [String]
    let totalPoints: Int
    let accessibilityId: String
    let reportConfig: ReportConfig?

    static func pureLuck(
        from pack: DailyGamePack12619,
        id: String = "pure-luck",
        pillBadge: String? = nil,
        accessibilityId: String = "dailyGame.groupBoard.pureLuckRow"
    ) -> DailyGameStepBoardRowModel15642 {
        let coinGuesses = DailyGameWinChanceA9.coinEntry(for: pack).guesses
        var points: [Int?] = []
        var labels: [String] = []
        var total = 0
        for idx in pack.steps.indices {
            let parts = DailyGameScoring12619.stepScoreParts(pack: pack, stepIndex: idx, answers: coinGuesses)
            points.append(parts.points)
            labels.append(parts.isTapStep ? parts.scoreText : "\(parts.points)")
            total += parts.points
        }
        return DailyGameStepBoardRowModel15642(
            id: id,
            displayName: DailyGameCopy12619.pureLuckName,
            subtitle: nil,
            pillBadge: pillBadge,
            dotColor: nil,
            isSelf: false,
            isHouse: true,
            showCrown: false,
            stepPoints: points,
            stepLabels: labels,
            totalPoints: total,
            accessibilityId: accessibilityId,
            reportConfig: nil
        )
    }
}

/// Shared 5-column standings table (`Player | Easy | Medium | Hard | Total`) used by both
/// `Your group` and `Everyone today` (`#15642` Slice 1, matches website `ChanceGame.tsx`).
struct DailyGameStepBoardTable15642: View {
    let columnTitle: String
    let stepNames: [String]
    let rows: [DailyGameStepBoardRowModel15642]
    let showHeaderTitleInColumn0: Bool

    @Environment(\.dynamicTypeSize) private var dynamicTypeSize
    @State private var openMenuEntryId: Int?

    init(
        columnTitle: String,
        stepNames: [String] = ["Easy", "Medium", "Hard"],
        rows: [DailyGameStepBoardRowModel15642],
        showHeaderTitleInColumn0: Bool = false
    ) {
        self.columnTitle = columnTitle
        self.stepNames = stepNames.isEmpty ? ["Easy", "Medium", "Hard"] : stepNames
        self.rows = rows
        self.showHeaderTitleInColumn0 = showHeaderTitleInColumn0
    }

    var body: some View {
        if dynamicTypeSize.isAccessibilitySize {
            VStack(alignment: .leading, spacing: 8) {
                ForEach(rows) { row in
                    accessibilityStackedRow(row)
                }
            }
        } else {
            Grid(alignment: .leading, horizontalSpacing: 5, verticalSpacing: 6) {
                GridRow(alignment: .firstTextBaseline) {
                    Text(showHeaderTitleInColumn0 ? columnTitle : "Player")
                        .font(.caption2.weight(.bold))
                        .foregroundStyle(DS.textSecondaryReadable)
                        .lineLimit(1)
                        .frame(maxWidth: .infinity, alignment: .leading)
                        .padding(.leading, 8)
                    ForEach(Array(stepNames.enumerated()), id: \.offset) { _, name in
                        Text(name)
                            .font(.caption2.weight(.bold))
                            .foregroundStyle(DS.textSecondaryReadable)
                            .fixedSize(horizontal: true, vertical: false)
                            .gridColumnAlignment(.trailing)
                    }
                    Text("Total")
                        .font(.caption2.weight(.bold))
                        .foregroundStyle(DS.textSecondaryReadable)
                        .fixedSize(horizontal: true, vertical: false)
                        .padding(.trailing, 8)
                        .gridColumnAlignment(.trailing)
                }
                .accessibilityIdentifier("\(columnTitle).headerRow")

                Divider()
                    .gridCellUnsizedAxes(.horizontal)

                ForEach(Array(rows.enumerated()), id: \.element.id) { index, row in
                    if index > 0 {
                        Divider()
                            .gridCellUnsizedAxes(.horizontal)
                    }
                    tableRow(row)
                }
            }
            .backgroundPreferenceValue(HighlightedRowAnchorsKey15642.self) { anchorsByRow in
                GeometryReader { proxy in
                    ForEach(Array(anchorsByRow.keys.sorted()), id: \.self) { rowId in
                        if let cellAnchors = anchorsByRow[rowId], !cellAnchors.isEmpty {
                            let rects = cellAnchors.map { proxy[$0] }
                            let minY = rects.map(\.minY).min() ?? 0
                            let maxY = rects.map(\.maxY).max() ?? 0
                            RoundedRectangle(cornerRadius: 8, style: .continuous)
                                .fill(DS.surface)
                                .frame(width: proxy.size.width, height: max(0, maxY - minY))
                                .offset(x: 0, y: minY)
                        }
                    }
                }
            }
        }
    }

    static func totalTextColor(_ row: DailyGameStepBoardRowModel15642) -> Color {
        row.showCrown ? DS.greenReadable : DS.textPrimary
    }

    @ViewBuilder
    private func tableRow(_ row: DailyGameStepBoardRowModel15642) -> some View {
        let reportState: DailyGameBoardReportController15010.RowState? = row.reportConfig.map {
            $0.controller.state(for: $0.entryId, day: $0.day)
        }
        let isMenuOpen = row.reportConfig.map { openMenuEntryId == $0.entryId } ?? false
        let showExpandedActionRow: Bool = {
            guard let state = reportState else { return false }
            return isMenuOpen || state != .idle
        }()
        let verticalCellPad: CGFloat = row.isSelf ? 6 : 2

        GridRow(alignment: .firstTextBaseline) {
            playerColumnCell(row, isMenuOpen: isMenuOpen, reportState: reportState)
                .frame(maxWidth: .infinity, alignment: .leading)
                .padding(.leading, 8)
                .padding(.vertical, verticalCellPad)
                .anchorPreference(key: HighlightedRowAnchorsKey15642.self, value: .bounds) {
                    row.isSelf ? [row.id: [$0]] : [:]
                }

            ForEach(0..<stepNames.count, id: \.self) { stepIndex in
                stepNumericCell(row: row, stepIndex: stepIndex)
                    .padding(.vertical, verticalCellPad)
                    .anchorPreference(key: HighlightedRowAnchorsKey15642.self, value: .bounds) {
                        row.isSelf ? [row.id: [$0]] : [:]
                    }
                    .gridColumnAlignment(.trailing)
            }

            Text("\(row.totalPoints)")
                .font(.subheadline.weight(.bold).monospacedDigit())
                .foregroundStyle(Self.totalTextColor(row))
                .fixedSize(horizontal: true, vertical: false)
                .padding(.trailing, 8)
                .padding(.vertical, verticalCellPad)
                .anchorPreference(key: HighlightedRowAnchorsKey15642.self, value: .bounds) {
                    row.isSelf ? [row.id: [$0]] : [:]
                }
                .accessibilityLabel("\(row.totalPoints) points")
                .accessibilityIdentifier("\(row.accessibilityId).total")
                .gridColumnAlignment(.trailing)
        }

        if showExpandedActionRow, let cfg = row.reportConfig, let state = reportState {
            HStack(spacing: 8) {
                if isMenuOpen && state == .idle {
                    Button(DailyGameCopy12619.boardReportButton) {
                        openMenuEntryId = nil
                        cfg.controller.beginConfirm(entryId: cfg.entryId, day: cfg.day)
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
                    .accessibilityIdentifier("dailyGame.boardReport.trigger.\(cfg.entryId)")

                    Button {
                        openMenuEntryId = nil
                    } label: {
                        Image(systemName: "xmark")
                            .font(.caption.weight(.bold))
                            .foregroundStyle(DS.textSecondaryReadable)
                    }
                    .buttonStyle(.plain)
                    .frame(minWidth: 44, minHeight: 44)
                    .contentShape(Rectangle())
                    .accessibilityLabel("Close row actions")
                    .accessibilityIdentifier("dailyGame.boardReport.menuClose.\(cfg.entryId)")
                } else {
                    DailyGameBoardReportControl15010(
                        controller: cfg.controller,
                        day: cfg.day,
                        board: cfg.board,
                        groupCode: cfg.groupCode,
                        entryId: cfg.entryId
                    )
                }
                Spacer(minLength: 0)
            }
            .padding(.leading, 8)
            .gridCellColumns(stepNames.count + 2)
        }
    }

    @ViewBuilder
    private func playerColumnCell(
        _ row: DailyGameStepBoardRowModel15642,
        isMenuOpen: Bool,
        reportState: DailyGameBoardReportController15010.RowState?
    ) -> some View {
        HStack(alignment: .center, spacing: 4) {
            HStack(alignment: .firstTextBaseline, spacing: 6) {
                if row.isHouse {
                    PureLuckFaceView716A(pose: .idle, size: 16)
                        .alignmentGuide(.firstTextBaseline) { d in d[VerticalAlignment.bottom] - 2 }
                } else if row.showCrown {
                    Image(systemName: "crown.fill")
                        .font(.caption.weight(.bold))
                        .foregroundStyle(DS.amber)
                        .accessibilityHidden(true)
                } else if let dotColor = row.dotColor {
                    Circle()
                        .fill(dotColor)
                        .frame(width: 8, height: 8)
                        .accessibilityHidden(true)
                }

                VStack(alignment: .leading, spacing: 2) {
                    Text(row.displayName)
                        .font(.subheadline.weight(row.isSelf || row.showCrown ? .bold : .semibold))
                        .foregroundStyle(DS.textPrimary)
                        .fixedSize(horizontal: false, vertical: true)
                    if (row.subtitle?.isEmpty == false) || (row.pillBadge?.isEmpty == false) {
                        HStack(spacing: 4) {
                            if let subtitle = row.subtitle, !subtitle.isEmpty {
                                Text(subtitle)
                                    .font(.caption2.weight(.medium))
                                    .foregroundStyle(DS.textSecondaryReadable)
                                    .fixedSize(horizontal: true, vertical: false)
                            }
                            if let badge = row.pillBadge, !badge.isEmpty {
                                Text(badge)
                                    .font(.caption2.weight(.semibold))
                                    .foregroundStyle(DS.textPrimary)
                                    .fixedSize(horizontal: true, vertical: false)
                                    .padding(.horizontal, 5)
                                    .padding(.vertical, 1)
                                    .background(DS.surface)
                                    .clipShape(Capsule())
                                    .overlay(Capsule().stroke(DS.border, lineWidth: 1))
                            }
                        }
                    }
                }
            }
            .frame(maxWidth: .infinity, alignment: .leading)

            // Reserve identical trailing menu slot width in Column 0 for every row so numeric
            // columns (Easy, Medium, Hard, Total) stay vertically aligned across all rows.
            Group {
                if let cfg = row.reportConfig, reportState == .idle {
                    Button {
                        openMenuEntryId = (openMenuEntryId == cfg.entryId) ? nil : cfg.entryId
                    } label: {
                        Image(systemName: "ellipsis.circle")
                            .font(.subheadline.weight(.semibold))
                            .foregroundStyle(DS.textSecondaryReadable)
                            .frame(width: 44, height: 44)
                            .contentShape(Rectangle())
                    }
                    .buttonStyle(.plain)
                    .frame(width: 26, height: 32)
                    .accessibilityLabel(isMenuOpen ? "Close row actions" : "More row actions")
                    .accessibilityIdentifier("dailyGame.boardReport.menu.\(cfg.entryId)")
                } else {
                    Color.clear
                }
            }
            .frame(width: 26, height: 32, alignment: .trailing)
        }
    }

    @ViewBuilder
    private func stepNumericCell(row: DailyGameStepBoardRowModel15642, stepIndex: Int) -> some View {
        let pts: Int? = row.stepPoints.indices.contains(stepIndex) ? row.stepPoints[stepIndex] : nil
        let lbl: String = row.stepLabels.indices.contains(stepIndex) ? row.stepLabels[stepIndex] : ""
        let ptsText = pts.map { "\($0)" } ?? "–"
        let showCountSubLabel = !lbl.isEmpty && lbl != ptsText && lbl != "–"
        let stepName = stepNames.indices.contains(stepIndex) ? stepNames[stepIndex] : "Step \(stepIndex + 1)"

        VStack(alignment: .trailing, spacing: 1) {
            Text(ptsText)
                .font(.subheadline.weight(.bold).monospacedDigit())
                .foregroundStyle(DS.textPrimary)
                .fixedSize(horizontal: true, vertical: false)
                .accessibilityLabel("\(stepName) \(ptsText) points")
                .accessibilityIdentifier("\(row.accessibilityId).step.\(stepIndex)")
            if showCountSubLabel {
                Text(lbl)
                    .font(.caption2.weight(.medium).monospacedDigit())
                    .foregroundStyle(DS.textSecondaryReadable)
                    .fixedSize(horizontal: true, vertical: false)
            }
        }
    }

    @ViewBuilder
    private func accessibilityStackedRow(_ row: DailyGameStepBoardRowModel15642) -> some View {
        VStack(alignment: .leading, spacing: 4) {
            HStack(alignment: .firstTextBaseline, spacing: 6) {
                if row.isHouse {
                    PureLuckFaceView716A(pose: .idle, size: 18)
                } else if row.showCrown {
                    Image(systemName: "crown.fill")
                        .font(.subheadline)
                        .foregroundStyle(DS.amber)
                        .accessibilityHidden(true)
                }
                Text(row.displayName)
                    .font(.subheadline.weight(.bold))
                    .foregroundStyle(DS.textPrimary)
                    .fixedSize(horizontal: false, vertical: true)
            }
            if let subtitle = row.subtitle, !subtitle.isEmpty {
                Text(subtitle)
                    .font(.caption.weight(.medium))
                    .foregroundStyle(DS.textSecondaryReadable)
                    .fixedSize(horizontal: false, vertical: true)
            }
            Text("\(row.totalPoints) points")
                .font(.subheadline.weight(.semibold).monospacedDigit())
                .foregroundStyle(Self.totalTextColor(row))
            VStack(alignment: .leading, spacing: 4) {
                ForEach(Array(stepNames.enumerated()), id: \.offset) { idx, name in
                    let pts: Int? = row.stepPoints.indices.contains(idx) ? row.stepPoints[idx] : nil
                    let lbl: String = row.stepLabels.indices.contains(idx) ? row.stepLabels[idx] : ""
                    let ptsText = pts.map { "\($0)" } ?? "–"
                    let showCount = !lbl.isEmpty && lbl != ptsText && lbl != "–"
                    VStack(alignment: .leading, spacing: 1) {
                        Text("\(name) \(ptsText)")
                            .font(.caption.weight(.semibold).monospacedDigit())
                            .foregroundStyle(DS.textPrimary)
                            .fixedSize(horizontal: false, vertical: true)
                        if showCount {
                            Text(lbl)
                                .font(.caption2.weight(.medium).monospacedDigit())
                                .foregroundStyle(DS.textSecondaryReadable)
                                .fixedSize(horizontal: false, vertical: true)
                        }
                    }
                }
            }
            if let cfg = row.reportConfig {
                DailyGameBoardReportControl15010(
                    controller: cfg.controller,
                    day: cfg.day,
                    board: cfg.board,
                    groupCode: cfg.groupCode,
                    entryId: cfg.entryId
                )
            }
        }
        .padding(.vertical, row.isSelf ? 6 : 2)
        .padding(.horizontal, row.isSelf ? 8 : 0)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(row.isSelf ? DS.surface : Color.clear)
        .clipShape(RoundedRectangle(cornerRadius: 8, style: .continuous))
        .accessibilityElement(children: .contain)
        .accessibilityIdentifier(row.accessibilityId)
    }
}
