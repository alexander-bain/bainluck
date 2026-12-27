import SwiftUI

// MARK: - Golf 2027 Slice 4 Live Leaderboard, Cut Line, Delay Banner & Movers (#16771)

/// Amber notice shown at the top of a tournament page when play is suspended/delayed.
/// Never shown on a settled tournament.
struct GolfRainDelayBannerView16771: View {
    let currentRound: Int?
    let delayReason: String?
    var playStatus: String? = nil

    private var titleText: String {
        if let round = currentRound, round >= 1 {
            return "Round \(round) · Play delayed"
        }
        return "Play delayed"
    }

    private var detailText: String {
        if let reason = delayReason?.trimmingCharacters(in: .whitespacesAndNewlines), !reason.isEmpty {
            return reason
        }
        if let status = playStatus?.trimmingCharacters(in: .whitespacesAndNewlines), !status.isEmpty {
            return status.replacingOccurrences(of: "_", with: " ").capitalized
        }
        return "Play is temporarily suspended."
    }

    var body: some View {
        HStack(alignment: .top, spacing: 10) {
            Image(systemName: "cloud.rain.fill")
                .font(.subheadline.weight(.semibold))
                .foregroundStyle(Color(hex: "#B45309"))
                .padding(.top, 2)

            VStack(alignment: .leading, spacing: 2) {
                Text(titleText)
                    .font(.subheadline.weight(.bold))
                    .foregroundStyle(.primary)
                    .fixedSize(horizontal: false, vertical: true)
                Text(detailText)
                    .font(.caption)
                    .foregroundStyle(DS.textSecondaryReadable)
                    .fixedSize(horizontal: false, vertical: true)
            }
            Spacer(minLength: 0)
        }
        .padding(.horizontal, 14)
        .padding(.vertical, 10)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(Color.orange.opacity(0.12), in: RoundedRectangle(cornerRadius: 12, style: .continuous))
        .overlay(
            RoundedRectangle(cornerRadius: 12, style: .continuous)
                .stroke(Color.orange.opacity(0.35), lineWidth: 1)
        )
        .accessibilityElement(children: .combine)
        .accessibilityIdentifier("golf.live.delayBanner")
    }
}

/// Compact `"What just moved"` strip highlighting 1-hour probability swings (`#16771` / `#16777`).
struct GolfWhatJustMovedStrip16771: View {
    let movers: [GolfOneHourMoverData]
    var onSelectGolfer: ((String) -> Void)? = nil

    @Environment(\.dynamicTypeSize) private var dynamicTypeSize

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            HStack(spacing: 6) {
                Text("What just moved")
                    .font(.subheadline.weight(.bold))
                    .foregroundStyle(.primary)
                    .fixedSize(horizontal: false, vertical: true)
                Text("1h")
                    .font(.caption2.weight(.semibold))
                    .foregroundStyle(DS.textSecondaryReadable)
                    .padding(.horizontal, 6)
                    .padding(.vertical, 2)
                    .background(Color.secondary.opacity(0.14), in: Capsule())
                Spacer(minLength: 0)
            }

            if dynamicTypeSize.isAccessibilitySize {
                VStack(alignment: .leading, spacing: 8) {
                    ForEach(movers) { mover in
                        moverChip(mover, expandHorizontally: true)
                    }
                }
            } else {
                ScrollView(.horizontal, showsIndicators: false) {
                    HStack(spacing: 8) {
                        ForEach(movers) { mover in
                            moverChip(mover, expandHorizontally: false)
                        }
                    }
                }
            }
        }
        .padding(14)
        .background(Color.cardBackground, in: RoundedRectangle(cornerRadius: 14, style: .continuous))
        .overlay(
            RoundedRectangle(cornerRadius: 14, style: .continuous)
                .stroke(Color.primary.opacity(0.08), lineWidth: 1)
        )
        .accessibilityIdentifier("golf.live.movers1hStrip")
    }

    private func moverChip(_ mover: GolfOneHourMoverData, expandHorizontally: Bool) -> some View {
        let swingText = GolfLiveSurfacing16771.formatOneHourSwing(
            delta: mover.movement1h,
            points: mover.movement1hPoints
        )
        let deltaVal = mover.movement1hPoints ?? mover.movement1h.map { $0 * 100.0 } ?? 0
        let winChance01: Double? = mover.probability ?? mover.winProb.map { $0 / 100.0 }
        let swingColor: Color = deltaVal > 0 ? DS.emeraldDark : (deltaVal < 0 ? DS.danger : DS.textSecondaryReadable)

        return Button {
            onSelectGolfer?(mover.name)
        } label: {
            VStack(alignment: .leading, spacing: 2) {
                Text(mover.name)
                    .font(.caption.weight(.semibold))
                    .foregroundStyle(.primary)
                    .lineLimit(expandHorizontally ? nil : 1)
                    .fixedSize(horizontal: false, vertical: true)
                HStack(spacing: 6) {
                    Text(GolfLiveSurfacing16771.formatFinishProbability(winChance01))
                        .font(.caption.weight(.bold).monospacedDigit())
                        .foregroundStyle(.primary)
                    if let swingText {
                        Text(swingText)
                            .font(.caption2.weight(.semibold).monospacedDigit())
                            .foregroundStyle(swingColor)
                    }
                }
            }
            .padding(.horizontal, 10)
            .padding(.vertical, 8)
            .frame(maxWidth: expandHorizontally ? .infinity : nil, alignment: .leading)
            .background(Color.groupedBackground, in: RoundedRectangle(cornerRadius: 10, style: .continuous))
            .overlay(
                RoundedRectangle(cornerRadius: 10, style: .continuous)
                    .stroke(Color.primary.opacity(0.06), lineWidth: 1)
            )
        }
        .buttonStyle(.plain)
    }
}

/// Fixed-frame circular verified golf portrait with deterministic green person monogram fallback.
/// Fixed dimensions guarantee zero layout shift when a remote portrait finishes loading.
struct GolfGolferHeadshotView16771: View {
    let golferName: String
    let headshotUrl: String?
    let headshotPresentation: String?
    let headshotMonogram: GolfHeadshotMonogram?
    var size: CGFloat = 28

    private var verifiedURL: URL? {
        GolfLiveSurfacing16771.verifiedHeadshotURL(from: headshotUrl, presentation: headshotPresentation)
    }

    private var initials: String {
        GolfLiveSurfacing16771.monogramInitials(for: golferName, monogram: headshotMonogram)
    }

    private var bgColor: Color {
        if let hex = headshotMonogram?.bgHex?.trimmingCharacters(in: .whitespacesAndNewlines), !hex.isEmpty {
            return Color(hex: hex)
        }
        return Color(hex: "#14532d")
    }

    private var accentColor: Color {
        if let hex = headshotMonogram?.accentHex?.trimmingCharacters(in: .whitespacesAndNewlines), !hex.isEmpty {
            return Color(hex: hex)
        }
        return Color(hex: "#16a34a")
    }

    var body: some View {
        Group {
            if let url = verifiedURL {
                AsyncImage(url: url) { phase in
                    switch phase {
                    case .success(let image):
                        image
                            .resizable()
                            .scaledToFill()
                    default:
                        monogramCircle
                    }
                }
            } else {
                monogramCircle
            }
        }
        .frame(width: size, height: size)
        .clipShape(Circle())
        .overlay(
            Circle()
                .stroke(accentColor.opacity(0.55), lineWidth: 1)
        )
        .accessibilityHidden(true)
    }

    private var monogramCircle: some View {
        ZStack {
            Circle().fill(bgColor)
            Text(initials)
                .font(.system(size: max(9, size * 0.36), weight: .bold, design: .rounded))
                .foregroundStyle(Color.white)
                .minimumScaleFactor(0.75)
                .lineLimit(1)
        }
    }
}

/// Projected or final cut-line divider rendered inline inside the live leaderboard.
struct GolfCutLineDividerView16771: View {
    let cutLine: GolfCutLineData

    @Environment(\.dynamicTypeSize) private var dynamicTypeSize

    private var labelText: String {
        let score = cutLine.resolvedDisplay ?? "—"
        if cutLine.isProjected {
            return "Projected cut · \(score)"
        }
        if cutLine.isFinal {
            return "Cut line · \(score) (Final)"
        }
        return "Cut line · \(score)"
    }

    private var countSuffix: String? {
        guard let making = cutLine.playersMakingCut, let missed = cutLine.playersMissedCut else {
            return nil
        }
        return "\(making) make · \(missed) miss"
    }

    private var accentColor: Color {
        cutLine.isFinal ? DS.textSecondaryReadable : Color(hex: "#B45309")
    }

    var body: some View {
        Group {
            if dynamicTypeSize.isAccessibilitySize {
                VStack(alignment: .leading, spacing: 4) {
                    dashedRule
                    Text(labelText)
                        .font(.caption.weight(.bold).monospacedDigit())
                        .foregroundStyle(accentColor)
                        .fixedSize(horizontal: false, vertical: true)
                    if let countSuffix {
                        Text(countSuffix)
                            .font(.caption2.monospacedDigit())
                            .foregroundStyle(DS.textSecondaryReadable)
                            .fixedSize(horizontal: false, vertical: true)
                    }
                    dashedRule
                }
            } else {
                HStack(spacing: 8) {
                    dashedRule
                    VStack(spacing: 1) {
                        Text(labelText)
                            .font(.caption2.weight(.bold).monospacedDigit())
                            .foregroundStyle(accentColor)
                            .lineLimit(1)
                            .fixedSize(horizontal: true, vertical: false)
                        if let countSuffix {
                            Text(countSuffix)
                                .font(.system(size: 10, weight: .medium).monospacedDigit())
                                .foregroundStyle(DS.textSecondaryReadable)
                                .lineLimit(1)
                                .fixedSize(horizontal: true, vertical: false)
                        }
                    }
                    .padding(.horizontal, 8)
                    .padding(.vertical, 3)
                    .background(
                        (cutLine.isFinal ? Color.secondary : Color.orange).opacity(0.10),
                        in: Capsule()
                    )
                    dashedRule
                }
            }
        }
        .padding(.vertical, 6)
        .accessibilityElement(children: .combine)
        .accessibilityIdentifier("golf.live.cutLineDivider")
    }

    private var dashedRule: some View {
        Rectangle()
            .fill(Color.clear)
            .frame(height: 1)
            .overlay(
                Rectangle()
                    .stroke(style: StrokeStyle(lineWidth: 1, dash: [4, 3]))
                    .foregroundStyle(accentColor.opacity(0.45))
                    .frame(height: 1)
            )
    }
}

/// Unified Golf 2027 Slice 4 live leaderboard (`#16771` / `#16777`):
/// `Pos · Headshot · Golfer · Total · Today · Thru · Win % · Top 10 % · Make Cut % · 1h swing`.
/// Two-tier row layout at default sizes avoids horizontal crushing at 320pt/390pt;
/// AX sizes stack vertically with full text wrapping and zero overflow.
struct GolfLiveLeaderboardCardView16771: View {
    let card: EventAtlasGolfTournament11666.LiveLeaderboardCard
    let liveState: GolfLiveState
    var selectedGolferName: String? = nil
    var onSelectGolfer: ((String) -> Void)? = nil
    var initialVisibleCount: Int = 10

    @State private var showAll = false
    @Environment(\.dynamicTypeSize) private var dynamicTypeSize

    private var isPreTournament: Bool { liveState == .preTournament }
    private var isSettled: Bool { liveState == .settled }
    private var showsLiveScoring: Bool { !isPreTournament }
    private var showsRoundColumns: Bool { liveState == .inPlay || liveState == .delayed }
    private var showsCutDivider: Bool {
        guard !isPreTournament, let cutLine = card.cutLine else { return false }
        return cutLine.resolvedDisplay != nil || card.rows.contains(where: { $0.isCut == true })
    }

    private var stateBadge: (text: String, fg: Color, bg: Color) {
        switch liveState {
        case .preTournament:
            return ("PRE-TOURNAMENT", DS.textSecondaryReadable, Color.secondary.opacity(0.14))
        case .inPlay:
            if let round = card.currentRound, round >= 1 {
                return ("LIVE · R\(round)", DS.cardBg, DS.danger)
            }
            return ("LIVE", DS.cardBg, DS.danger)
        case .delayed:
            if let round = card.currentRound, round >= 1 {
                return ("DELAYED · R\(round)", Color.white, Color(hex: "#B45309"))
            }
            return ("DELAYED", Color.white, Color(hex: "#B45309"))
        case .settled:
            return ("FINAL", DS.textSecondaryReadable, Color.secondary.opacity(0.14))
        }
    }

    /// Ensures the projected/final cut-line boundary stays visible even before expanding.
    private var visibleCount: Int {
        if showAll || card.rows.count <= initialVisibleCount {
            return card.rows.count
        }
        if showsCutDivider,
           let firstCutIdx = cutBoundaryIndex,
           firstCutIdx >= initialVisibleCount - 1,
           firstCutIdx < card.rows.count {
            return min(card.rows.count, firstCutIdx + 2)
        }
        return initialVisibleCount
    }

    private var cutBoundaryIndex: Int? {
        guard showsCutDivider else { return nil }
        if let idx = card.rows.firstIndex(where: { $0.isCut == true }) {
            return idx
        }
        if let cutScore = card.cutLine?.cutLineScore,
           let idx = card.rows.firstIndex(where: { ($0.totalScoreRaw ?? Int.min) > cutScore }) {
            return idx
        }
        return nil
    }

    private var displayedRows: [EventAtlasGolfTournament11666.LiveLeaderboardRow] {
        Array(card.rows.prefix(visibleCount))
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            headerRow

            if !dynamicTypeSize.isAccessibilitySize {
                columnHeader
            }

            VStack(spacing: 0) {
                let boundary = cutBoundaryIndex
                ForEach(Array(displayedRows.enumerated()), id: \.element.id) { idx, row in
                    if let boundary, idx == boundary, let cutLine = card.cutLine {
                        GolfCutLineDividerView16771(cutLine: cutLine)
                    }
                    leaderboardRow(row)
                    if idx < displayedRows.count - 1 && (boundary == nil || idx + 1 != boundary) {
                        Divider()
                            .opacity(0.45)
                    }
                }
                if showsCutDivider,
                   let cutLine = card.cutLine,
                   cutLine.resolvedDisplay != nil,
                   (boundary == nil || (boundary ?? 0) >= displayedRows.count) {
                    GolfCutLineDividerView16771(cutLine: cutLine)
                }
            }

            if card.rows.count > initialVisibleCount {
                Button {
                    showAll.toggle()
                } label: {
                    Text(showAll ? "Show less" : "Show all \(card.rows.count) golfers")
                        .font(.caption.weight(.semibold))
                        .foregroundStyle(DS.blueReadable)
                        .frame(maxWidth: .infinity, alignment: .leading)
                        .padding(.top, 4)
                }
                .buttonStyle(.plain)
                .accessibilityIdentifier("golf.live.leaderboardExpandButton")
            }
        }
        .padding(14)
        .background(Color.cardBackground, in: RoundedRectangle(cornerRadius: 16, style: .continuous))
        .overlay(
            RoundedRectangle(cornerRadius: 16, style: .continuous)
                .stroke(Color.primary.opacity(0.08), lineWidth: 1)
        )
        .accessibilityElement(children: .contain)
        .accessibilityIdentifier("golf.live.leaderboardCard")
    }

    private var headerRow: some View {
        Group {
            if dynamicTypeSize.isAccessibilitySize {
                VStack(alignment: .leading, spacing: 6) {
                    Text("Leaderboard")
                        .font(.headline.weight(.bold))
                        .foregroundStyle(.primary)
                    Text(stateBadge.text)
                        .font(.caption2.weight(.bold))
                        .foregroundStyle(stateBadge.fg)
                        .padding(.horizontal, 8)
                        .padding(.vertical, 3)
                        .background(Capsule().fill(stateBadge.bg))
                }
            } else {
                HStack(spacing: 8) {
                    Text("Leaderboard")
                        .font(.headline.weight(.bold))
                        .foregroundStyle(.primary)
                    Text(stateBadge.text)
                        .font(.caption2.weight(.bold))
                        .foregroundStyle(stateBadge.fg)
                        .padding(.horizontal, 8)
                        .padding(.vertical, 3)
                        .background(Capsule().fill(stateBadge.bg))
                    Spacer(minLength: 4)
                    Text("\(card.rows.count)")
                        .font(.caption.weight(.semibold).monospacedDigit())
                        .foregroundStyle(DS.textSecondaryReadable)
                }
            }
        }
    }

    private var columnHeader: some View {
        VStack(spacing: 4) {
            HStack(spacing: 6) {
                Text("Pos")
                    .frame(width: 28, alignment: .leading)
                Text("Golfer")
                Spacer(minLength: 4)
                if showsLiveScoring {
                    Text("Tot")
                        .frame(width: 36, alignment: .trailing)
                }
                Text(isSettled ? "Result" : "Win")
                    .frame(width: 46, alignment: .trailing)
            }
            .font(.caption2.weight(.semibold))
            .foregroundStyle(DS.textSecondaryReadable)

            Rectangle()
                .fill(Color.primary.opacity(0.08))
                .frame(height: 0.5)
        }
    }

    /// Returns true only for a confirmed cut — never for an active golfer merely
    /// sitting below a projected cut line while still playing (#16771).
    nonisolated static func isConfirmedCut(
        row: EventAtlasGolfTournament11666.LiveLeaderboardRow,
        cutLine: GolfCutLineData?
    ) -> Bool {
        let normalizedPos = row.position
            .trimmingCharacters(in: .whitespacesAndNewlines)
            .uppercased()
        if normalizedPos == "CUT" || normalizedPos == "MC" {
            return true
        }
        guard row.isCut == true else { return false }
        if cutLine?.isProjected == true {
            return false
        }
        return true
    }

    nonisolated static func displayPosition(
        for row: EventAtlasGolfTournament11666.LiveLeaderboardRow,
        cutLine: GolfCutLineData?
    ) -> String {
        isConfirmedCut(row: row, cutLine: cutLine) ? "CUT" : row.position
    }

    private func leaderboardRow(_ row: EventAtlasGolfTournament11666.LiveLeaderboardRow) -> some View {
        let isSelected = selectedGolferName.map {
            EventAtlasGolfTournament11666.normalizeGolferName($0)
                == EventAtlasGolfTournament11666.normalizeGolferName(row.golferName)
        } == true
        let confirmedCut = Self.isConfirmedCut(row: row, cutLine: card.cutLine)
        let rowOpacity: Double = (confirmedCut && !isSettled) ? 0.72 : 1.0

        return Button {
            onSelectGolfer?(row.golferName)
        } label: {
            Group {
                if dynamicTypeSize.isAccessibilitySize {
                    axRow(row)
                } else {
                    compactRow(row)
                }
            }
            .padding(.vertical, 8)
            .padding(.horizontal, 4)
            .frame(maxWidth: .infinity, alignment: .leading)
            .background(
                isSelected ? Color.accentColor.opacity(0.08) : Color.clear,
                in: RoundedRectangle(cornerRadius: 8, style: .continuous)
            )
            .opacity(rowOpacity)
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .accessibilityIdentifier("golf.live.row.\(row.golferName)")
    }

    private func compactRow(_ row: EventAtlasGolfTournament11666.LiveLeaderboardRow) -> some View {
        let confirmedCut = Self.isConfirmedCut(row: row, cutLine: card.cutLine)
        let posText = Self.displayPosition(for: row, cutLine: card.cutLine)
        let swingText = isSettled ? nil : GolfLiveSurfacing16771.formatOneHourSwing(
            delta: row.movement1h,
            points: row.movement1hPoints
        )
        let swingVal = row.movement1hPoints ?? row.movement1h.map { $0 * 100.0 } ?? 0
        let showsSubRow = !isSettled && (
            showsRoundColumns
                || row.top10Probability != nil
                || row.makeCutProbability != nil
                || swingText != nil
                || row.top5Probability != nil
                || row.top20Probability != nil
        )

        return VStack(alignment: .leading, spacing: 4) {
            HStack(spacing: 6) {
                Text(posText)
                    .font(.caption.weight(.bold).monospacedDigit())
                    .foregroundStyle(confirmedCut ? Color(hex: "#B45309") : DS.textSecondaryReadable)
                    .frame(width: 28, alignment: .leading)
                    .lineLimit(1)
                    .minimumScaleFactor(0.75)

                GolfGolferHeadshotView16771(
                    golferName: row.golferName,
                    headshotUrl: row.headshotUrl,
                    headshotPresentation: row.headshotPresentation,
                    headshotMonogram: row.headshotMonogram,
                    size: 26
                )

                Text(row.golferName)
                    .font(.subheadline.weight(row.isWinner == true ? .bold : .semibold))
                    .foregroundStyle(.primary)
                    .lineLimit(1)
                    .minimumScaleFactor(0.82)

                Spacer(minLength: 4)

                if showsLiveScoring {
                    Text(row.parDisplay)
                        .font(.subheadline.weight(.bold).monospacedDigit())
                        .foregroundStyle(.primary)
                        .frame(width: 36, alignment: .trailing)
                }

                trailingMetric(row)
                    .frame(minWidth: 46, alignment: .trailing)
            }

            if showsSubRow {
                let compactMetrics = [
                    showsRoundColumns ? row.todayDisplay.map { "Today \($0)" } : nil,
                    showsRoundColumns ? row.thruDisplay.map { "Thru \($0)" } : nil,
                    "T10 \(GolfLiveSurfacing16771.formatFinishProbability(row.top10Probability))",
                    "Cut \(GolfLiveSurfacing16771.formatFinishProbability(row.makeCutProbability))",
                ].compactMap { $0 }

                HStack(alignment: .firstTextBaseline, spacing: 6) {
                    FlowLayout(spacing: 6) {
                        ForEach(Array(compactMetrics.enumerated()), id: \.offset) { idx, item in
                            Text(idx < compactMetrics.count - 1 ? "\(item) ·" : item)
                                .font(.caption2.monospacedDigit())
                                .foregroundStyle(DS.textSecondaryReadable)
                                .fixedSize(horizontal: true, vertical: false)
                        }
                    }
                    Spacer(minLength: 4)
                    if let swingText {
                        Text("1h \(swingText)")
                            .font(.caption2.weight(.semibold).monospacedDigit())
                            .foregroundStyle(swingVal > 0 ? DS.emeraldDark : DS.danger)
                            .fixedSize(horizontal: true, vertical: false)
                    }
                }
                .padding(.leading, 34)
            }
        }
    }

    private func axRow(_ row: EventAtlasGolfTournament11666.LiveLeaderboardRow) -> some View {
        let confirmedCut = Self.isConfirmedCut(row: row, cutLine: card.cutLine)
        let posText = Self.displayPosition(for: row, cutLine: card.cutLine)
        let swingText = isSettled ? nil : GolfLiveSurfacing16771.formatOneHourSwing(
            delta: row.movement1h,
            points: row.movement1hPoints
        )
        let swingVal = row.movement1hPoints ?? row.movement1h.map { $0 * 100.0 } ?? 0

        return VStack(alignment: .leading, spacing: 6) {
            HStack(spacing: 8) {
                Text(posText)
                    .font(.caption.weight(.bold).monospacedDigit())
                    .foregroundStyle(confirmedCut ? Color(hex: "#B45309") : DS.textSecondaryReadable)
                GolfGolferHeadshotView16771(
                    golferName: row.golferName,
                    headshotUrl: row.headshotUrl,
                    headshotPresentation: row.headshotPresentation,
                    headshotMonogram: row.headshotMonogram,
                    size: 32
                )
                Text(row.golferName)
                    .font(.subheadline.weight(.semibold))
                    .foregroundStyle(.primary)
                    .fixedSize(horizontal: false, vertical: true)
            }

            if showsLiveScoring {
                FlowLayout(spacing: 10) {
                    Text("Total \(row.parDisplay)")
                        .font(.subheadline.weight(.bold).monospacedDigit())
                        .foregroundStyle(.primary)
                    if showsRoundColumns {
                        Text("Today \(row.todayDisplay ?? "—")")
                            .font(.caption.monospacedDigit())
                            .foregroundStyle(DS.textSecondaryReadable)
                        Text("Thru \(row.thruDisplay ?? "—")")
                            .font(.caption.monospacedDigit())
                            .foregroundStyle(DS.textSecondaryReadable)
                    }
                }
            }

            FlowLayout(spacing: 10) {
                if isSettled {
                    trailingMetric(row)
                } else {
                    Text("Win \(GolfLiveSurfacing16771.formatFinishProbability(row.winProbability))")
                        .font(.subheadline.weight(.bold).monospacedDigit())
                        .foregroundStyle(DS.blueReadable)
                    Text("Top 10 \(GolfLiveSurfacing16771.formatFinishProbability(row.top10Probability))")
                        .font(.caption.monospacedDigit())
                        .foregroundStyle(DS.textSecondaryReadable)
                    Text("Make Cut \(GolfLiveSurfacing16771.formatFinishProbability(row.makeCutProbability))")
                        .font(.caption.monospacedDigit())
                        .foregroundStyle(DS.textSecondaryReadable)
                    if let swingText {
                        Text("1h \(swingText)")
                            .font(.caption.weight(.semibold).monospacedDigit())
                            .foregroundStyle(swingVal > 0 ? DS.emeraldDark : DS.danger)
                    }
                }
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
    }

    @ViewBuilder
    private func trailingMetric(_ row: EventAtlasGolfTournament11666.LiveLeaderboardRow) -> some View {
        if isSettled {
            if row.isWinner == true {
                Text("Won")
                    .font(.caption.weight(.bold))
                    .foregroundStyle(DS.emeraldDark)
            } else if Self.isConfirmedCut(row: row, cutLine: card.cutLine) {
                Text("CUT")
                    .font(.caption.weight(.semibold))
                    .foregroundStyle(DS.textSecondaryReadable)
            } else {
                Text("Final")
                    .font(.caption.weight(.medium))
                    .foregroundStyle(DS.textSecondaryReadable)
            }
        } else {
            Text(GolfLiveSurfacing16771.formatFinishProbability(row.winProbability))
                .font(.subheadline.weight(.bold).monospacedDigit())
                .foregroundStyle(row.winProbability == nil ? DS.textSecondaryReadable : DS.blueReadable)
                .lineLimit(1)
        }
    }
}

/// Auto-surfaced live / delayed golf tournament card for the top of Sports (`FeedView`) (#16771).
struct SportsLiveGolfTournamentCard16771: View {
    let tournament: FeedTournamentData

    @Environment(\.dynamicTypeSize) private var dynamicTypeSize

    private var isDelayed: Bool {
        tournament.liveState == .delayed
            || GolfLiveSurfacing16771.isDelayStatus(tournament.playStatus)
            || GolfLiveSurfacing16771.isDelayStatus(tournament.scheduleStatus)
    }

    private var badgeText: String {
        if isDelayed {
            if let round = tournament.currentRound, round >= 1 {
                return "DELAYED · R\(round)"
            }
            return "DELAYED"
        }
        if let round = tournament.currentRound, round >= 1 {
            return "LIVE · R\(round)"
        }
        return "LIVE"
    }

    private var tourLabel: String {
        if tournament.isMajor == true { return "Major" }
        if let label = tournament.tourLabel?.trimmingCharacters(in: .whitespacesAndNewlines), !label.isEmpty {
            return label
        }
        if let raw = tournament.tour?.trimmingCharacters(in: .whitespacesAndNewlines), !raw.isEmpty {
            return golfTourDisplayName(for: raw)
        }
        return "Golf"
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            FlowLayout(spacing: 6) {
                Text(badgeText)
                    .font(.caption2.weight(.bold))
                    .foregroundStyle(Color.white)
                    .padding(.horizontal, 7)
                    .padding(.vertical, 3)
                    .background(Capsule().fill(isDelayed ? Color(hex: "#B45309") : DS.danger))

                Text(tourLabel)
                    .font(.caption.weight(.semibold))
                    .foregroundStyle(DS.textSecondaryReadable)

                if let cut = tournament.cutLine?.resolvedDisplay {
                    Text(tournament.cutLine?.isFinal == true ? "Cut \(cut)" : "Proj. cut \(cut)")
                        .font(.caption2.weight(.semibold).monospacedDigit())
                        .foregroundStyle(Color(hex: "#B45309"))
                        .padding(.horizontal, 6)
                        .padding(.vertical, 2)
                        .background(Color.orange.opacity(0.12), in: Capsule())
                }
            }

            Text(properTitleCase(tournament.name))
                .font(.headline.weight(.bold))
                .foregroundStyle(.primary)
                .fixedSize(horizontal: false, vertical: true)

            if isDelayed, let reason = tournament.delayReason?.trimmingCharacters(in: .whitespacesAndNewlines), !reason.isEmpty {
                Text(reason)
                    .font(.caption)
                    .foregroundStyle(DS.textSecondaryReadable)
                    .fixedSize(horizontal: false, vertical: true)
            }

            if let golfers = tournament.golfers, !golfers.isEmpty {
                VStack(spacing: 5) {
                    ForEach(Array(golfers.prefix(3))) { golfer in
                        Group {
                            if dynamicTypeSize.isAccessibilitySize {
                                VStack(alignment: .leading, spacing: 2) {
                                    Text("\(golfer.rank). \(golfer.name)")
                                        .font(.subheadline.weight(.medium))
                                        .foregroundStyle(.primary)
                                        .fixedSize(horizontal: false, vertical: true)
                                    Text(formatProbability(golfer.probability, renderedPercent: golfer.renderedPercent))
                                        .font(.subheadline.weight(.bold).monospacedDigit())
                                        .foregroundStyle(DS.blueReadable)
                                }
                            } else {
                                HStack(spacing: 8) {
                                    Text("\(golfer.rank)")
                                        .font(.caption.weight(.semibold).monospacedDigit())
                                        .foregroundStyle(DS.textSecondaryReadable)
                                        .frame(width: 18, alignment: .trailing)
                                    Text(golfer.name)
                                        .font(.subheadline.weight(.medium))
                                        .foregroundStyle(.primary)
                                        .lineLimit(1)
                                    Spacer(minLength: 4)
                                    Text(formatProbability(golfer.probability, renderedPercent: golfer.renderedPercent))
                                        .font(.subheadline.weight(.bold).monospacedDigit())
                                        .foregroundStyle(DS.blueReadable)
                                }
                            }
                        }
                    }
                }
            }
        }
        .padding(.vertical, 4)
        .frame(maxWidth: .infinity, alignment: .leading)
        .contentShape(Rectangle())
        .accessibilityElement(children: .contain)
        .accessibilityIdentifier("sports.liveGolf.card.\(tournament.key)")
    }
}
