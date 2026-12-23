import SwiftUI

/// Renders one unified `#11996` / `#14562` labeling card (`keep_fix_drop`, `compare_pair`, or `claim_truth`)
/// faithfully matching web `UnifiedLabelCard.tsx`, safe in Light & Dark and AX5 dynamic type.
struct UnifiedLabelCard14562: View {
    let kind: String
    let prompt: String
    let card: UnifiedCardPayload14562

    private enum Face { case game, discover, review }

    /// Which face a saved card gets (#16316), by the same rule as the website: a Game card is
    /// played, a Discover card looks like one, and every other task keeps the review layout.
    private var face: Face {
        guard kind == "keep_fix_drop" || kind == "assigned_card" else { return .review }
        if Self.isGameCardLabelFace(prompt: prompt, source: card.source, category: card.category) { return .game }
        let source = (card.source ?? "").trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        return source == "discover" ? .discover : .review
    }

    var body: some View {
        switch face {
        case .game:
            PlayableGameLabelCard16316(prompt: prompt, card: card)
        case .discover:
            DiscoverLabelCard16316(prompt: prompt, card: card)
        case .review:
            reviewBody
        }
    }

    private var reviewBody: some View {
        VStack(alignment: .leading, spacing: 12) {
            Text(prompt)
                .font(.headline)
                .foregroundStyle(.primary)
                .fixedSize(horizontal: false, vertical: true)

            switch kind {
            case "claim_truth":
                claimTruthBody
            case "compare_pair":
                comparePairBody
            default:
                keepFixDropBody
            }

            if let checkSentence = card.whatToCheck?.first, !checkSentence.isEmpty {
                Text(checkSentence)
                    .font(.subheadline)
                    .foregroundStyle(DS.textSecondaryReadable)
                    .fixedSize(horizontal: false, vertical: true)
            }
        }
        .padding(16)
        .background(
            RoundedRectangle(cornerRadius: 16, style: .continuous)
                .fill(Color.cardBackground)
        )
        .overlay(
            RoundedRectangle(cornerRadius: 16, style: .continuous)
                .stroke(Color.barTrack.opacity(0.45), lineWidth: 1)
        )
    }

    /// Formats card probabilities through the app's shared formatter so open markets
    /// print `<1%` / `>99%` rather than `0%` or `100%` (#14562).
    static func formattedPercent(percent: Int) -> String {
        formatProbability(Double(percent) / 100.0)
    }

    private static let isoDateRegex: NSRegularExpression? = try? NSRegularExpression(
        pattern: #"\b(\d{4}-\d{2}-\d{2})(?:T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2}))?\b"#
    )

    private nonisolated static func isValidCalendarDate(_ ymd: String) -> Bool {
        let parts = ymd.split(separator: "-")
        guard parts.count == 3,
              let year = Int(parts[0]),
              let month = Int(parts[1]),
              let day = Int(parts[2]) else {
            return false
        }
        var cal = Calendar(identifier: .gregorian)
        cal.timeZone = TimeZone(secondsFromGMT: 0)!
        let comps = DateComponents(year: year, month: month, day: day)
        guard let date = cal.date(from: comps) else { return false }
        let back = cal.dateComponents([.year, .month, .day], from: date)
        return back.year == year && back.month == month && back.day == day
    }

    /// Call 371 item 7: replace raw wire ISO dates (e.g. `2028-07-26`) in a card's
    /// top line with the reader-facing format (`Jul 26, 2028`), leaving pre-formatted
    /// labels (`Nov 30, 2025`, `2026–27 Season`) intact. Matches web PR #15803.
    nonisolated static func formattedEyebrowDate(_ raw: String?) -> String {
        let trimmed = raw?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
        guard !trimmed.isEmpty, let regex = isoDateRegex else { return trimmed }
        let nsRange = NSRange(trimmed.startIndex..<trimmed.endIndex, in: trimmed)
        let matches = regex.matches(in: trimmed, range: nsRange)
        guard !matches.isEmpty else { return trimmed }

        var result = trimmed
        for match in matches.reversed() {
            guard match.numberOfRanges > 1,
                  let fullRange = Range(match.range(at: 0), in: result),
                  let ymdRange = Range(match.range(at: 1), in: result) else {
                continue
            }
            let ymd = String(result[ymdRange])
            guard isValidCalendarDate(ymd) else { continue }
            let token = String(result[fullRange])
            if let formatted = CalendarDeadline.format(token, style: .monthDayYear) {
                result.replaceSubrange(fullRange, with: formatted)
            }
        }
        return result
    }

    // MARK: - Variants

    private var keepFixDropBody: some View {
        discoverPreviewCard(
            prompt: prompt,
            source: card.source,
            category: card.category ?? "",
            eyebrowDate: card.dateLine ?? "",
            title: card.title ?? "",
            headline: card.headline,
            cardStyle: card.layout ?? "rows",
            rows: card.previewRows ?? [],
            footerNote: card.footerNote
        )
    }

    private var comparePairBody: some View {
        VStack(alignment: .leading, spacing: 12) {
            if let context = card.contextLine, !context.isEmpty {
                Text(context)
                    .font(.caption)
                    .foregroundStyle(DS.textSecondaryReadable)
                    .fixedSize(horizontal: false, vertical: true)
            }
            if card.layout == "fun_pair", let first = card.cardA, let second = card.cardB {
                HStack(alignment: .top, spacing: 8) {
                    ForEach([first, second], id: \.label) { side in
                        Text(side.title)
                            .font(.body.weight(.semibold))
                            .fixedSize(horizontal: false, vertical: true)
                            .frame(maxWidth: .infinity, alignment: .leading)
                            .padding(10)
                            .background(Color.barTrack.opacity(0.28), in: RoundedRectangle(cornerRadius: 12))
                    }
                }
            } else {
                ForEach([card.cardA, card.cardB].compactMap { $0 }, id: \.label) { side in
                    VStack(alignment: .leading, spacing: 6) {
                        Text(side.label)
                            .font(.caption.weight(.semibold))
                            .foregroundStyle(.primary)
                            .padding(.horizontal, 8)
                            .padding(.vertical, 3)
                            .background(
                                RoundedRectangle(cornerRadius: 6, style: .continuous)
                                    .fill(Color.barTrack.opacity(0.28))
                            )

                        discoverPreviewCard(
                            prompt: prompt,
                            source: side.source,
                            category: side.category ?? "",
                            eyebrowDate: side.eyebrowDate ?? "",
                            title: side.title,
                            headline: side.headline,
                            cardStyle: side.layout ?? "rows",
                            rows: side.previewRows ?? [],
                            footerNote: side.footerNote
                        )
                    }
                }
            }
        }
    }

    private var claimTruthBody: some View {
        VStack(alignment: .leading, spacing: 10) {
            VStack(alignment: .leading, spacing: 8) {
                let eyebrow = [card.category ?? "", Self.formattedEyebrowDate(card.dateLine)]
                    .filter { !$0.isEmpty }
                    .joined(separator: " · ")
                if !eyebrow.isEmpty {
                    Text(eyebrow.uppercased())
                        .font(.caption2.weight(.bold))
                        .foregroundStyle(Color.accentColor)
                }
                if let title = card.title, !title.isEmpty {
                    Text(title)
                        .font(.subheadline.weight(.semibold))
                        .foregroundStyle(.primary)
                        .fixedSize(horizontal: false, vertical: true)
                }
                if let outcomes = card.outcomes, !outcomes.isEmpty {
                    ScrollView(.horizontal, showsIndicators: false) {
                        HStack(spacing: 6) {
                            ForEach(outcomes, id: \.self) { outcome in
                                Text(outcome)
                                    .font(.caption.weight(.medium))
                                    .foregroundStyle(.primary)
                                    .padding(.horizontal, 8)
                                    .padding(.vertical, 4)
                                    .background(
                                        RoundedRectangle(cornerRadius: 6, style: .continuous)
                                            .fill(Color.cardBackground)
                                    )
                                    .overlay(
                                        RoundedRectangle(cornerRadius: 6, style: .continuous)
                                            .stroke(Color.barTrack.opacity(0.5), lineWidth: 1)
                                    )
                            }
                        }
                    }
                }
                if let rules = card.rulesNote, !rules.isEmpty {
                    Text(rules)
                        .font(.caption)
                        .foregroundStyle(DS.textSecondaryReadable)
                        .fixedSize(horizontal: false, vertical: true)
                }
            }
            .frame(maxWidth: .infinity, alignment: .leading)
            .padding(14)
            .background(
                RoundedRectangle(cornerRadius: 14, style: .continuous)
                    .fill(Color.barTrack.opacity(0.14))
            )

            if let claim = card.claimText, !claim.isEmpty {
                VStack(alignment: .leading, spacing: 4) {
                    Text("CLAIM TO CHECK")
                        .font(.caption2.weight(.semibold))
                        .foregroundStyle(DS.textSecondaryReadable)
                    Text("“\(claim)”")
                        .font(.subheadline.weight(.medium))
                        .foregroundStyle(.primary)
                        .fixedSize(horizontal: false, vertical: true)
                }
                .frame(maxWidth: .infinity, alignment: .leading)
                .padding(12)
                .background(
                    RoundedRectangle(cornerRadius: 12, style: .continuous)
                        .fill(Color.accentColor.opacity(0.08))
                )
                .overlay(
                    RoundedRectangle(cornerRadius: 12, style: .continuous)
                        .stroke(Color.accentColor.opacity(0.35), lineWidth: 1)
                )
            }
        }
    }

    // MARK: - Shared Discover Preview Card

    /// Call 380 item 2 (#15876, parity with web `UnifiedLabelCard.tsx` PR #15881):
    /// distinguishes Rodeo / Daily game cards from regular market cards.
    nonisolated static func isGameCardLabelFace(
        prompt: String?,
        source: String?,
        category: String?
    ) -> Bool {
        if let cleanSource = source?.trimmingCharacters(in: .whitespacesAndNewlines).lowercased(),
           cleanSource.hasPrefix("guess") {
            return true
        }
        let cleanPrompt = (prompt ?? "").trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        if cleanPrompt.contains("game card") || cleanPrompt.contains("rodeo card") { return true }
        let cleanCategory = (category ?? "").trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        return cleanCategory == "rodeo"
            || cleanCategory.hasPrefix("rodeo ·")
            || cleanCategory.hasPrefix("rodeo ")
    }

    /// Market cards lead with the plain market name (`title`) and put `headline` second;
    /// game cards keep the game statement (`headline`) first and `title` second (#15876).
    nonisolated static func orderedCardLines(
        prompt: String?,
        source: String?,
        category: String?,
        title: String,
        headline: String?
    ) -> (primary: String, secondary: String?) {
        let trimmedTitle = title.trimmingCharacters(in: .whitespacesAndNewlines)
        let trimmedHeadline = headline?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
        let gameCard = isGameCardLabelFace(prompt: prompt, source: source, category: category)

        if gameCard {
            let primary = trimmedHeadline.isEmpty ? trimmedTitle : trimmedHeadline
            let secondary = (!trimmedHeadline.isEmpty && !trimmedTitle.isEmpty && trimmedTitle != primary)
                ? trimmedTitle
                : nil
            return (primary, secondary)
        }

        let primary = trimmedTitle.isEmpty ? trimmedHeadline : trimmedTitle
        let secondary = (!trimmedHeadline.isEmpty && !trimmedTitle.isEmpty && trimmedHeadline != primary)
            ? trimmedHeadline
            : nil
        return (primary, secondary)
    }

    private func discoverPreviewCard(
        prompt: String,
        source: String?,
        category: String,
        eyebrowDate: String,
        title: String,
        headline: String?,
        cardStyle: String,
        rows: [ReaderCardRow14562],
        footerNote: String?
    ) -> some View {
        let eyebrow = [category, Self.formattedEyebrowDate(eyebrowDate)].filter { !$0.isEmpty }.joined(separator: " · ")
        let lines = Self.orderedCardLines(
            prompt: prompt,
            source: source,
            category: category,
            title: title,
            headline: headline
        )

        return VStack(alignment: .leading, spacing: 8) {
            if !eyebrow.isEmpty {
                Text(eyebrow.uppercased())
                    .font(.caption2.weight(.bold))
                    .foregroundStyle(Color.accentColor)
                    .fixedSize(horizontal: false, vertical: true)
            }

            if !lines.primary.isEmpty {
                Text(lines.primary)
                    .font(.body.weight(.bold))
                    .foregroundStyle(.primary)
                    .fixedSize(horizontal: false, vertical: true)
            }
            if let secondary = lines.secondary, !secondary.isEmpty {
                Text(secondary)
                    .font(.caption)
                    .foregroundStyle(DS.textSecondaryReadable)
                    .fixedSize(horizontal: false, vertical: true)
            }

            if cardStyle == "binary", let first = rows.first {
                let second = rows.dropFirst().first
                if let pct = first.percent {
                    VStack(alignment: .leading, spacing: 6) {
                        HStack {
                            Text("\(first.label) \(Self.formattedPercent(percent: pct))")
                                .font(.caption.weight(.semibold))
                                .foregroundStyle(.primary)
                            Spacer(minLength: 8)
                            if let second, let secondPct = second.percent {
                                Text("\(second.label) \(Self.formattedPercent(percent: secondPct))")
                                    .font(.caption.weight(.semibold))
                                    .foregroundStyle(DS.textSecondaryReadable)
                            }
                        }
                        GeometryReader { geo in
                            ZStack(alignment: .leading) {
                                Capsule().fill(Color.barTrack.opacity(0.4))
                                Capsule()
                                    .fill(Color.accentColor)
                                    .frame(width: geo.size.width * CGFloat(min(100, max(0, pct))) / 100.0)
                            }
                        }
                        .frame(height: 8)
                    }
                } else {
                    binaryTextBoxes(rows)
                }
            } else if !rows.isEmpty {
                VStack(spacing: 6) {
                    ForEach(Array(rows.enumerated()), id: \.offset) { _, row in
                        VStack(alignment: .leading, spacing: 5) {
                            HStack(spacing: 8) {
                                Text(row.label)
                                    .font(.subheadline)
                                    .foregroundStyle(.primary)
                                    .fixedSize(horizontal: false, vertical: true)
                                Spacer(minLength: 8)
                                if let pct = row.percent {
                                    Text(Self.formattedPercent(percent: pct))
                                        .font(.subheadline.weight(.semibold))
                                        .monospacedDigit()
                                        .foregroundStyle(.primary)
                                } else if let displayValue = row.displayValue, !displayValue.isEmpty {
                                    Text(displayValue)
                                        .font(.subheadline.weight(.semibold))
                                        .foregroundStyle(.primary)
                                }
                            }
                            if cardStyle == "bars", let percent = row.percent {
                                ProgressView(value: Double(min(100, max(0, percent))), total: 100)
                                    .progressViewStyle(.linear)
                                    .tint(.accentColor)
                                    .accessibilityHidden(true)
                            }
                        }
                        .padding(.horizontal, 10)
                        .padding(.vertical, 8)
                        .background(
                            RoundedRectangle(cornerRadius: 8, style: .continuous)
                                .fill(Color.cardBackground)
                        )
                        .overlay(
                            RoundedRectangle(cornerRadius: 8, style: .continuous)
                                .stroke(Color.barTrack.opacity(0.45), lineWidth: 1)
                        )
                    }
                }
            }

            if let footerNote, !footerNote.isEmpty {
                Text(footerNote)
                    .font(.caption)
                    .foregroundStyle(DS.textSecondaryReadable)
                    .fixedSize(horizontal: false, vertical: true)
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .padding(14)
        .background(
            RoundedRectangle(cornerRadius: 14, style: .continuous)
                .fill(Color.barTrack.opacity(0.14))
        )
        .overlay(
            RoundedRectangle(cornerRadius: 14, style: .continuous)
                .stroke(Color.barTrack.opacity(0.35), lineWidth: 1)
        )
    }

    private func binaryTextBoxes(_ rows: [ReaderCardRow14562]) -> some View {
        ViewThatFits(in: .horizontal) {
            HStack(spacing: 8) {
                ForEach(Array(rows.enumerated()), id: \.offset) { _, row in
                    binaryBox(row)
                }
            }
            VStack(spacing: 6) {
                ForEach(Array(rows.enumerated()), id: \.offset) { _, row in
                    binaryBox(row)
                }
            }
        }
    }

    private func binaryBox(_ row: ReaderCardRow14562) -> some View {
        HStack {
            Text(row.label)
                .font(.caption.weight(.semibold))
                .foregroundStyle(.primary)
            Spacer(minLength: 6)
            if let displayValue = row.displayValue {
                Text(displayValue)
                    .font(.caption.weight(.semibold))
                    .foregroundStyle(.primary)
            }
        }
        .padding(.horizontal, 10)
        .padding(.vertical, 7)
        .frame(maxWidth: .infinity)
        .background(
            RoundedRectangle(cornerRadius: 8, style: .continuous)
                .fill(Color.cardBackground)
        )
        .overlay(
            RoundedRectangle(cornerRadius: 8, style: .continuous)
                .stroke(Color.barTrack.opacity(0.45), lineWidth: 1)
        )
    }
}
