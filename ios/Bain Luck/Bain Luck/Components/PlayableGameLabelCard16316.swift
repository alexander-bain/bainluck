import SwiftUI

/// What a saved Game card asks, and what its reveal says (#16316). It reads only the rows saved
/// with the card, by the same rules as `classifyGameCard` in the website's `UnifiedLabelCard.tsx`,
/// so one saved card plays the same way in both places. Kept free of SwiftUI so it is testable.
nonisolated struct SavedGameCard16316: Sendable {
    enum Mode: Equatable, Sendable {
        case versus, leader, binary, side, four, chance, plain
    }

    enum Guess: Equatable, Sendable {
        case option(Int)
        case below
        case above
        case number(Int)
    }

    enum Verdict: Equatable, Sendable {
        case right
        case missed
        case off(Int)
    }

    struct RevealRow: Equatable, Sendable {
        let label: String
        let percent: Int?
        let words: String?
        let leads: Bool
        /// The choice this row was saved as. Nil on "The world says".
        let option: Int?
    }

    let mode: Mode
    let options: [ReaderCardRow14562]
    let numbers: [Int]
    let answer: Int?
    let note: String?

    init(_ card: UnifiedCardPayload14562) {
        let rows = card.previewRows ?? []
        let action = rows.first { Self.key($0) == "what the player does" }?.displayValue ?? ""
        let answerRow = rows.first { Self.key($0) == "the answer" }
        let choices = rows.filter { !["what the player does", "the answer"].contains(Self.key($0)) }
        let listed = Self.percents(in: action)
        let slides = action.range(of: #"slide\s*0"#, options: [.regularExpression, .caseInsensitive]) != nil
        let single = choices.first?.percent ?? answerRow?.percent

        let mode: Mode
        if choices.count >= 2 {
            mode = card.layout == "binary" ? .binary : (choices.count == 2 ? .versus : .leader)
        } else if choices.isEmpty, (2...4).contains(listed.count) {
            mode = .four
        } else if slides {
            mode = .chance
        } else {
            mode = single == nil ? .plain : .side
        }
        let footer = (card.footerNote ?? "").trimmingCharacters(in: .whitespacesAndNewlines)

        self.mode = mode
        self.options = choices
        self.numbers = mode == .four ? listed : []
        self.answer = choices.count >= 2 ? nil : single
        self.note = footer.isEmpty ? nil : footer
    }

    private static func key(_ row: ReaderCardRow14562) -> String {
        row.label.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
    }

    private static func percents(in text: String) -> [Int] {
        guard let regex = try? NSRegularExpression(pattern: #"(\d+)\s*%"#) else { return [] }
        let whole = NSRange(text.startIndex..<text.endIndex, in: text)
        return regex.matches(in: text, range: whole).compactMap { match in
            guard let digits = Range(match.range(at: 1), in: text) else { return nil }
            return Int(String(text[digits]))
        }
    }

    /// The first of the largest chances, as in the game. Nil unless every choice was saved with one.
    private var bestOption: Int? {
        let percents = options.compactMap(\.percent)
        guard percents.count == options.count, let most = percents.max() else { return nil }
        return percents.firstIndex(of: most)
    }

    private var choiceRows: [RevealRow] {
        let best = bestOption
        return options.enumerated().map { index, row in
            RevealRow(
                label: row.label, percent: row.percent, words: row.displayValue,
                leads: index == best, option: index
            )
        }
    }

    var revealRows: [RevealRow] {
        switch mode {
        case .plain:
            return []
        case .side, .four, .chance:
            guard let answer else { return [] }
            return [RevealRow(label: "The world says", percent: answer, words: nil, leads: true, option: nil)]
        case .versus, .binary:
            return choiceRows
        case .leader:
            return choiceRows.sorted { first, second in
                let left = first.percent ?? -1
                let right = second.percent ?? -1
                if left == right { return (first.option ?? 0) < (second.option ?? 0) }
                return left > right
            }
        }
    }

    var hasReveal: Bool { !revealRows.isEmpty || note != nil }

    /// Exactly 50% counts as Below, and the first largest chance wins a tie, as in the game.
    func verdict(for guess: Guess) -> Verdict? {
        switch guess {
        case .above:
            guard mode == .side, let answer else { return nil }
            return answer > 50 ? .right : .missed
        case .below:
            guard mode == .side, let answer else { return nil }
            return answer <= 50 ? .right : .missed
        case .number(let number):
            guard mode == .chance, let answer else { return nil }
            return .off(abs(number - answer))
        case .option(let index):
            if mode == .four {
                guard let answer, numbers.contains(answer), numbers.indices.contains(index) else { return nil }
                return numbers[index] == answer ? .right : .missed
            }
            guard options.count >= 2, let bestOption else { return nil }
            return index == bestOption ? .right : .missed
        }
    }
}

/// A saved Game card in the grading inbox, drawn as the card a player taps (#16316): two choices
/// with "or" between them, four in a two-by-two grid, and no chance on screen until a guess or a
/// peek. The guess is only for feel and is never sent. The grade is still one of the buttons
/// under the card.
struct PlayableGameLabelCard16316: View {
    let prompt: String
    let card: UnifiedCardPayload14562

    @Environment(\.dynamicTypeSize) private var dynamicTypeSize
    @State private var guess: SavedGameCard16316.Guess?
    @State private var peeked = false
    @State private var number = 50

    private var isRevealed: Bool { guess != nil || peeked }

    var body: some View {
        let saved = SavedGameCard16316(card)
        VStack(alignment: .leading, spacing: 10) {
            promptLine(canPeek: saved.hasReveal || isRevealed)
            VStack(alignment: .leading, spacing: 12) {
                SavedCardWords16316(
                    card: card, fallbackCategory: "Game",
                    date: UnifiedLabelCard14562.formattedEyebrowDate(card.dateLine),
                    titleFont: .title3.weight(.bold)
                )
                if isRevealed {
                    reveal(saved)
                } else {
                    choices(saved)
                }
            }
            .modifier(SavedCardFrame16316())
        }
        .onChange(of: card) { _, _ in
            number = 50
            hideReveal()
        }
    }

    private func hideReveal() {
        guess = nil
        peeked = false
    }

    // MARK: - Above the card

    @ViewBuilder
    private func promptLine(canPeek: Bool) -> some View {
        if dynamicTypeSize.isAccessibilitySize {
            VStack(alignment: .leading, spacing: 8) {
                promptText
                if canPeek { peekButton }
            }
        } else {
            HStack(alignment: .center, spacing: 8) {
                promptText
                Spacer(minLength: 0)
                if canPeek { peekButton }
            }
        }
    }

    private var promptText: some View {
        Text(prompt)
            .font(.subheadline.weight(.semibold))
            .foregroundStyle(DS.textSecondaryReadable)
            .fixedSize(horizontal: false, vertical: true)
    }

    private var peekButton: some View {
        Button {
            if isRevealed { hideReveal() } else { peeked = true }
        } label: {
            Text(isRevealed ? "Hide reveal" : "Peek reveal")
                .font(.caption.weight(.semibold))
                .foregroundStyle(DS.textPrimary)
                .fixedSize()
                .padding(.horizontal, 12)
                .frame(minHeight: 44)
                .background(DS.cardBg, in: Capsule())
                .overlay(Capsule().stroke(DS.border, lineWidth: 1.2))
        }
        .buttonStyle(.plain)
        .accessibilityIdentifier("label-game-peek-16316")
    }

    // MARK: - Before a guess

    @ViewBuilder
    private func choices(_ saved: SavedGameCard16316) -> some View {
        switch saved.mode {
        case .side:
            hint(DailyGameCopy12619.sideQuestionHint)
            pills([DailyGameCopy12619.sideBelowLabel, DailyGameCopy12619.sideAboveLabel], perRow: 2) { index in
                index == 0 ? .below : .above
            }
        case .four:
            hint(DailyGameCopy12619.fourQuestionHint)
            pills(saved.numbers.map { "\($0)%" }, perRow: 2) { .option($0) }
        case .binary:
            hint(DailyGameCopy12619.versusQuestionHint)
            pills(saved.options.map(\.label), perRow: 2) { .option($0) }
        case .versus:
            hint(DailyGameCopy12619.versusQuestionHint)
            pills(saved.options.map(\.label), perRow: 1, saysOr: true) { .option($0) }
        case .leader:
            hint(DailyGameCopy12619.leaderQuestionHint)
            pills(saved.options.map(\.label), perRow: 2) { .option($0) }
        case .chance:
            slider
        case .plain:
            EmptyView()
        }
    }

    private func hint(_ words: String) -> some View {
        Text(words)
            .font(.caption.weight(.medium))
            .foregroundStyle(DS.textSecondaryReadable)
            .fixedSize(horizontal: false, vertical: true)
    }

    /// Every choice is its own button in a plain stack, so VoiceOver reaches all of them.
    private func pills(
        _ titles: [String], perRow: Int, saysOr: Bool = false,
        pick: @escaping (Int) -> SavedGameCard16316.Guess
    ) -> some View {
        let columns = dynamicTypeSize.isAccessibilitySize ? 1 : perRow
        let rows: [[Int]] = stride(from: 0, to: titles.count, by: columns).map { start in
            Array(start..<min(start + columns, titles.count))
        }
        return VStack(spacing: 10) {
            ForEach(rows, id: \.self) { row in
                if saysOr, row.first != 0 { orMark }
                HStack(alignment: .top, spacing: 10) {
                    ForEach(row, id: \.self) { index in
                        pill(titles[index], centered: perRow > 1) { guess = pick(index) }
                            .accessibilityIdentifier("label-game-choice-\(index)-16316")
                    }
                }
                .fixedSize(horizontal: false, vertical: true)
            }
        }
    }

    private var orMark: some View {
        Text("or")
            .font(.subheadline.weight(.heavy))
            .foregroundStyle(DS.textSecondaryReadable)
            .accessibilityHidden(true)
    }

    private func pill(_ title: String, centered: Bool, action: @escaping () -> Void) -> some View {
        Button(action: action) {
            Text(title)
                .font(.subheadline.weight(.bold))
                .foregroundStyle(DS.textPrimary)
                .multilineTextAlignment(centered ? .center : .leading)
                .fixedSize(horizontal: false, vertical: true)
                .padding(.vertical, 10)
                .padding(.horizontal, 14)
                .frame(
                    maxWidth: .infinity, minHeight: 60, maxHeight: .infinity,
                    alignment: centered ? .center : .leading
                )
                .background(DS.cardBg, in: RoundedRectangle(cornerRadius: 22))
                .overlay(RoundedRectangle(cornerRadius: 22).stroke(DS.border, lineWidth: 2))
                .contentShape(RoundedRectangle(cornerRadius: 22))
        }
        .buttonStyle(.plain)
    }

    private var slider: some View {
        VStack(alignment: .leading, spacing: 10) {
            HStack {
                hint(DailyGameCopy12619.chanceSliderHint)
                Spacer(minLength: 8)
                Text("\(number)%")
                    .font(.title2.weight(.heavy).monospacedDigit())
                    .foregroundStyle(DS.blueReadable)
            }
            PercentSliderStepRow15315(
                value: number,
                range: 0...100,
                sliderLabel: DailyGameCopy12619.chanceSliderHint,
                sliderIdentifier: "label-game-slider-16316",
                stepDownIdentifier: "label-game-slider-down-16316",
                stepUpIdentifier: "label-game-slider-up-16316",
                onChange: { number = $0 }
            )
            Button {
                guess = .number(number)
            } label: {
                Text(DailyGameCopy12619.lockInButton)
                    .font(.headline)
                    .foregroundStyle(DS.textOnAccent)
                    .frame(maxWidth: .infinity, minHeight: 48)
                    .background(DS.blueReadable)
                    .clipShape(RoundedRectangle(cornerRadius: 14, style: .continuous))
            }
            .buttonStyle(.plain)
            .accessibilityIdentifier("label-game-lock-16316")
        }
    }

    // MARK: - After a guess or a peek

    @ViewBuilder
    private func reveal(_ saved: SavedGameCard16316) -> some View {
        if let guess, let verdict = saved.verdict(for: guess) {
            verdictLine(verdict)
        }
        if !saved.revealRows.isEmpty {
            VStack(spacing: 7) {
                ForEach(Array(saved.revealRows.enumerated()), id: \.offset) { _, row in
                    SavedChanceRow16316(
                        label: row.label, percent: row.percent, words: row.words,
                        leads: row.leads, isYours: isYours(row)
                    )
                }
            }
        }
        if let note = saved.note {
            hint(note)
        } else if saved.revealRows.isEmpty {
            hint("No answer was saved with this card.")
        }
    }

    private func isYours(_ row: SavedGameCard16316.RevealRow) -> Bool {
        guard let option = row.option else { return false }
        return guess == .option(option)
    }

    @ViewBuilder
    private func verdictLine(_ verdict: SavedGameCard16316.Verdict) -> some View {
        switch verdict {
        case .right:
            verdictLabel("Got it right", icon: "checkmark.circle.fill", tint: DS.greenReadable)
        case .missed:
            verdictLabel("Missed it", icon: "xmark.circle.fill", tint: DS.danger)
        case .off(let points):
            let distance = points == 0 ? "Exact!" : "\(RodeoCopy14973.points(points)) away"
            verdictLabel("\(distance) · Your guess: \(number)%", icon: "scope", tint: DS.blueReadable)
        }
    }

    private func verdictLabel(_ words: String, icon: String, tint: Color) -> some View {
        HStack(alignment: .firstTextBaseline, spacing: 8) {
            Image(systemName: icon)
                .foregroundStyle(tint)
                .accessibilityHidden(true)
            Text(words)
                .foregroundStyle(DS.textPrimary)
                .fixedSize(horizontal: false, vertical: true)
        }
        .font(.headline.weight(.bold))
        .accessibilityIdentifier("label-game-verdict-16316")
    }
}

/// A saved Discover card in the grading inbox, with the Discover card's type and spacing (#16316).
/// It draws the title, rows and chances saved with the card and never looks up newer ones.
struct DiscoverLabelCard16316: View {
    let prompt: String
    let card: UnifiedCardPayload14562

    /// "Resolves" goes in front of a plain date, not in front of words that already say it.
    nonisolated static func dateWords(_ formatted: String) -> String {
        let lower = formatted.lowercased()
        let saysIt = ["resolves", "final", "as it looked"].contains { lower.hasPrefix($0) }
        return formatted.isEmpty || saysIt ? formatted : "Resolves \(formatted)"
    }

    private static func leader(in rows: [ReaderCardRow14562]) -> Int? {
        let percents = rows.map { $0.percent ?? -1 }
        guard let most = percents.max(), most >= 0 else { return nil }
        return percents.firstIndex(of: most)
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            VStack(alignment: .leading, spacing: 12) {
                SavedCardWords16316(
                    card: card, fallbackCategory: "Discover",
                    date: Self.dateWords(UnifiedLabelCard14562.formattedEyebrowDate(card.dateLine)),
                    titleFont: .headline.weight(.bold)
                )
                if let rows = card.previewRows, !rows.isEmpty {
                    let leader = Self.leader(in: rows)
                    VStack(spacing: 7) {
                        ForEach(Array(rows.enumerated()), id: \.offset) { index, row in
                            SavedChanceRow16316(
                                label: row.label, percent: row.percent, words: row.displayValue,
                                leads: index == leader, isYours: false
                            )
                        }
                    }
                }
                if let footer = card.footerNote, !footer.isEmpty {
                    Text(footer)
                        .font(.caption)
                        .foregroundStyle(DS.textSecondaryReadable)
                        .fixedSize(horizontal: false, vertical: true)
                }
            }
            .modifier(SavedCardFrame16316())

            Text(prompt)
                .font(.caption.weight(.medium))
                .foregroundStyle(DS.textSecondaryReadable)
                .fixedSize(horizontal: false, vertical: true)
                .padding(.horizontal, 4)
        }
    }
}

// MARK: - Pieces both faces share

/// A saved card's category, date and words. The headline comes first when the card has one.
private struct SavedCardWords16316: View {
    let card: UnifiedCardPayload14562
    let fallbackCategory: String
    let date: String
    let titleFont: Font

    private static func clean(_ raw: String?) -> String {
        (raw ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
    }

    var body: some View {
        let category = Self.clean(card.category)
        let headline = Self.clean(card.headline)
        let title = Self.clean(card.title)
        VStack(alignment: .leading, spacing: 8) {
            ViewThatFits(in: .horizontal) {
                HStack(spacing: 8) {
                    chip(category)
                    dateText
                }
                VStack(alignment: .leading, spacing: 6) {
                    chip(category)
                    dateText
                }
            }
            Text(headline.isEmpty ? title : headline)
                .font(titleFont)
                .foregroundStyle(DS.textPrimary)
                .fixedSize(horizontal: false, vertical: true)
            if !headline.isEmpty, !title.isEmpty, title != headline {
                Text(title)
                    .font(.subheadline)
                    .foregroundStyle(DS.textSecondaryReadable)
                    .fixedSize(horizontal: false, vertical: true)
            }
        }
    }

    /// The app's own mark for the topic. "Daily · Weather" is read as Weather.
    private static func mark(for category: String) -> String {
        let topic = (category.split(separator: "·").last.map(String.init) ?? category)
            .trimmingCharacters(in: .whitespaces).lowercased()
        if let tile = OnboardingSportsData.sports.first(where: { $0.name.lowercased() == topic || $0.key == topic }) {
            return tile.emoji
        }
        return FuturesHero.emoji(for: topic.split(separator: " ").first.map(String.init))
    }

    private func chip(_ category: String) -> some View {
        HStack(spacing: 5) {
            Text(Self.mark(for: category))
                .accessibilityHidden(true)
            Text(category.isEmpty ? fallbackCategory : category)
        }
        .font(.caption.weight(.bold))
        .foregroundStyle(DS.greenReadable)
        .padding(.horizontal, 10)
        .padding(.vertical, 5)
        .background(DS.greenReadable.opacity(0.12), in: RoundedRectangle(cornerRadius: 12, style: .continuous))
    }

    @ViewBuilder
    private var dateText: some View {
        if !date.isEmpty {
            Text(date)
                .font(.caption.weight(.medium))
                .foregroundStyle(DS.textSecondaryReadable)
        }
    }
}

/// One saved name with its saved chance. Words such as "Unresolved option" print as they are.
private struct SavedChanceRow16316: View {
    let label: String
    let percent: Int?
    let words: String?
    let leads: Bool
    let isYours: Bool

    private var value: String {
        if let percent { return UnifiedLabelCard14562.formattedPercent(percent: percent) }
        return words ?? ""
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            HStack(alignment: .firstTextBaseline, spacing: 8) {
                Text(label)
                    .font(.subheadline.weight(leads ? .bold : .medium))
                    .fixedSize(horizontal: false, vertical: true)
                if isYours {
                    Text("You")
                        .font(.caption2.weight(.bold))
                        .fixedSize()
                        .padding(.horizontal, 7)
                        .padding(.vertical, 3)
                        .overlay(Capsule().stroke(DS.textPrimary, lineWidth: 1))
                }
                Spacer(minLength: 8)
                Text(value)
                    .font(.subheadline.weight(.bold).monospacedDigit())
            }
            .foregroundStyle(DS.textPrimary)
            if let percent { bar(percent) }
        }
        .padding(10)
        .background(DS.trackBg, in: RoundedRectangle(cornerRadius: 10, style: .continuous))
        .accessibilityElement(children: .combine)
    }

    private func bar(_ percent: Int) -> some View {
        GeometryReader { geo in
            ZStack(alignment: .leading) {
                Capsule().fill(DS.border)
                Capsule()
                    .fill(leads ? DS.emerald : DS.textMuted)
                    .frame(width: geo.size.width * CGFloat(min(100, max(2, percent))) / 100.0)
            }
        }
        .frame(height: 8)
        .accessibilityHidden(true)
    }
}

private struct SavedCardFrame16316: ViewModifier {
    func body(content: Content) -> some View {
        content
            .frame(maxWidth: .infinity, alignment: .leading)
            .padding(14)
            .background(Color.cardBackground)
            .clipShape(RoundedRectangle(cornerRadius: 18, style: .continuous))
            .overlay(
                RoundedRectangle(cornerRadius: 18, style: .continuous)
                    .stroke(Color.barTrack.opacity(0.55), lineWidth: 1)
            )
    }
}
