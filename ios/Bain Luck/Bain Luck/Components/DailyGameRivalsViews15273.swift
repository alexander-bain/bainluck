import SwiftUI

// MARK: - 1. Beat the Crowd after Card 10 (`CrowdResult.tsx` parity, #15273)

/// Compact comparison card shown on the Card 10 stop when at least 25 real games exist.
/// Silently omitted when unavailable.
struct DailyGameCrowdCard15273: View {
    let right: Int
    let totalCards: Int
    let crowd: DailyGameCrowd15273
    let bots: [DailyGameBotGame15273]

    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            Text("You got \(right) of \(DailyGameCrowd15273.cardCount)")
                .font(.title3.weight(.bold).monospacedDigit())
                .foregroundStyle(DS.textPrimary)
                .fixedSize(horizontal: false, vertical: true)
                .accessibilityIdentifier("dailyGame15273.crowdScore")

            Text(DailyGameCrowd15273.verdict(mine: right, crowd: crowd))
                .font(.subheadline.weight(.bold))
                .foregroundStyle(DailyGameCrowd15273.aheadOf(mine: right, crowd: crowd) > 0 ? DS.greenReadable : DS.textPrimary)
                .fixedSize(horizontal: false, vertical: true)
                .accessibilityIdentifier("dailyGame15273.crowdVerdict")

            Text(DailyGameCrowd15273.averageLine(mine: right, crowd: crowd))
                .font(.subheadline.weight(.medium).monospacedDigit())
                .foregroundStyle(DS.textSecondaryReadable)
                .fixedSize(horizontal: false, vertical: true)
                .accessibilityIdentifier("dailyGame15273.crowdAverage")

            if !bots.isEmpty {
                let botPrompt = bots.count == 1
                    ? "Can you beat \(bots[0].name)? See after card \(totalCards)."
                    : "Can you beat the AI bots? See after card \(totalCards)."
                Text(botPrompt)
                    .font(.caption.weight(.semibold))
                    .foregroundStyle(DS.blueReadable)
                    .fixedSize(horizontal: false, vertical: true)
                    .padding(.top, 2)
                    .accessibilityIdentifier("dailyGame15273.crowdNextRival")
            }
        }
        .padding(12)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(DS.surface)
        .clipShape(RoundedRectangle(cornerRadius: 14, style: .continuous))
        .overlay(
            RoundedRectangle(cornerRadius: 14, style: .continuous)
                .stroke(DS.border, lineWidth: 1)
        )
        .accessibilityElement(children: .contain)
        .accessibilityIdentifier("dailyGame15273.crowdCard")
    }
}

// MARK: - 2. Beat the 3 AI Bots after Card 15 (`BotsResult.tsx` parity, #15273)

/// Ranked comparison against nightly AI bot runs with expandable per-card reasons.
/// Bots never appear on any leaderboard or rank count; hidden silently when empty.
struct DailyGameBotsCard15273: View {
    let pack: DailyGamePack12619
    let mine: Int
    let bots: [DailyGameBotGame15273]

    @Environment(\.dynamicTypeSize) private var dynamicTypeSize
    @State private var openBotKey: String?

    init(
        pack: DailyGamePack12619,
        mine: Int,
        bots: [DailyGameBotGame15273],
        initialOpenBotKey: String? = nil
    ) {
        self.pack = pack
        self.mine = mine
        self.bots = bots
        _openBotKey = State(initialValue: initialOpenBotKey)
    }

    var body: some View {
        if !bots.isEmpty {
            let ranked = DailyGameBotGame15273.rankedRows(mine: mine, bots: bots)
            let shownBot = bots.first(where: { $0.key == openBotKey })

            VStack(alignment: .leading, spacing: 12) {
                VStack(alignment: .leading, spacing: 3) {
                    Text(DailyGameBotGame15273.headline(mine: mine, bots: bots))
                        .font(.title3.weight(.bold))
                        .foregroundStyle(DS.textPrimary)
                        .fixedSize(horizontal: false, vertical: true)
                        .accessibilityIdentifier("dailyGame15273.botsHeadline")

                    Text("They played the same \(pack.cards.count) cards, with no internet.")
                        .font(.footnote)
                        .foregroundStyle(DS.textSecondaryReadable)
                        .fixedSize(horizontal: false, vertical: true)
                }

                VStack(spacing: 6) {
                    ForEach(ranked) { row in
                        HStack(spacing: 8) {
                            Text(row.name)
                                .font(.subheadline.weight(row.isYou ? .bold : .semibold))
                                .foregroundStyle(DS.textPrimary)
                                .fixedSize(horizontal: false, vertical: true)
                            Spacer(minLength: 4)
                            Text("\(row.points)")
                                .font(.subheadline.weight(row.isYou ? .bold : .semibold).monospacedDigit())
                                .foregroundStyle(DS.textPrimary)
                        }
                        .padding(.horizontal, 12)
                        .padding(.vertical, 9)
                        .frame(maxWidth: .infinity, alignment: .leading)
                        .background(row.isYou ? DS.surface : Color.clear)
                        .clipShape(RoundedRectangle(cornerRadius: 12, style: .continuous))
                        .overlay(
                            RoundedRectangle(cornerRadius: 12, style: .continuous)
                                .stroke(row.isYou ? DS.textPrimary : DS.border, lineWidth: row.isYou ? 1.5 : 1)
                        )
                        .accessibilityElement(children: .combine)
                        .accessibilityIdentifier("dailyGame15273.botsRow.\(row.key)")
                    }
                }

                VStack(alignment: .leading, spacing: 8) {
                    Text("See how they thought")
                        .font(.footnote.weight(.bold))
                        .foregroundStyle(DS.textPrimary)

                    let botButtons = ForEach(bots) { bot in
                        let isSelected = openBotKey == bot.key
                        Button {
                            openBotKey = isSelected ? nil : bot.key
                        } label: {
                            Text(bot.name)
                                .font(.footnote.weight(.bold))
                                .foregroundStyle(isSelected ? DS.textOnAccent : DS.textPrimary)
                                .lineLimit(dynamicTypeSize.isAccessibilitySize ? 1 : 2)
                                .minimumScaleFactor(0.85)
                                .frame(maxWidth: .infinity, minHeight: 44)
                                .padding(.horizontal, 10)
                                .background(isSelected ? DS.blueReadable : DS.surface)
                                .clipShape(RoundedRectangle(cornerRadius: 12, style: .continuous))
                                .overlay(
                                    RoundedRectangle(cornerRadius: 12, style: .continuous)
                                        .stroke(isSelected ? DS.blueReadable : DS.border, lineWidth: 1)
                                )
                        }
                        .buttonStyle(.plain)
                        .accessibilityIdentifier("dailyGame15273.botsOpen.\(bot.key)")
                    }
                    if dynamicTypeSize.isAccessibilitySize {
                        VStack(spacing: 8) { botButtons }
                    } else {
                        HStack(spacing: 8) { botButtons }
                    }

                    if let shownBot {
                        VStack(alignment: .leading, spacing: 10) {
                            ForEach(Array(pack.cards.enumerated()), id: \.element.id) { idx, card in
                                let answer = idx < shownBot.answers.count ? shownBot.answers[idx] : nil
                                let isRight = answer.map {
                                    DailyGameScoring12619.pointsFor(card, guess: $0) == DailyGameScoring12619.fullPoints(card)
                                } ?? false
                                let guessLabel = DailyGameScoring12619.guessSummaryText(for: card, guess: answer)
                                let reason = idx < shownBot.reasons.count ? shownBot.reasons[idx] : ""

                                VStack(alignment: .leading, spacing: 2) {
                                    Text("\(card.short): \(guessLabel)\(isRight ? " ✓" : "")")
                                        .font(.footnote.weight(.bold))
                                        .foregroundStyle(DS.textPrimary)
                                        .fixedSize(horizontal: false, vertical: true)
                                    if !reason.isEmpty {
                                        Text(reason)
                                            .font(.footnote)
                                            .foregroundStyle(DS.textSecondaryReadable)
                                            .fixedSize(horizontal: false, vertical: true)
                                    }
                                }
                                .frame(maxWidth: .infinity, alignment: .leading)
                            }
                        }
                        .padding(10)
                        .background(DS.surface)
                        .clipShape(RoundedRectangle(cornerRadius: 12, style: .continuous))
                        .accessibilityElement(children: .contain)
                        .accessibilityIdentifier("dailyGame15273.botsReasons")
                    }
                }
            }
            .padding(14)
            .frame(maxWidth: .infinity, alignment: .leading)
            .background(DS.cardBg)
            .clipShape(RoundedRectangle(cornerRadius: 18, style: .continuous))
            .overlay(
                RoundedRectangle(cornerRadius: 18, style: .continuous)
                    .stroke(DS.border, lineWidth: 1.5)
            )
            .accessibilityElement(children: .contain)
            .accessibilityIdentifier("dailyGame15273.botsCard")
            .onChange(of: pack.id) { _, _ in
                openBotKey = nil
            }
        }
    }
}

// MARK: - 3. Watch Your Live Calls Tomorrow (`LiveCallsPulseCard.tsx` parity, #15273)

/// Beat 4 card showing up to 3 live-moving or settled markets from today's edition.
/// Renders server `frozenDisplay`, `nowDisplay`, and `deltaPp` verbatim (`>99%` preserved).
/// Silently omitted when empty or unavailable.
struct DailyGameLiveCallsPulseCard15273: View {
    let pulse: DailyGameLivePulseResponse15273
    let onOpenDestination: (DailyGameLivePulseDestination15273) -> Void

    @Environment(\.dynamicTypeSize) private var dynamicTypeSize

    private func badgeColors(for item: DailyGameLivePulseItem15273) -> (bg: Color, fg: Color, border: Color) {
        switch item.status {
        case .settled:
            if item.nowPercent == 100 || item.nowDisplay == "100%" {
                return (DS.greenReadable.opacity(0.14), DS.greenReadable, DS.greenReadable.opacity(0.4))
            }
            if item.nowPercent == 0 || item.nowDisplay == "0%" {
                return (DS.danger.opacity(0.12), DS.danger, DS.danger.opacity(0.35))
            }
            return (DS.surface, DS.textPrimary, DS.border)
        case .closingSoon:
            return (DS.amber.opacity(0.16), DS.textPrimary, DS.amber.opacity(0.45))
        case .moved:
            if item.deltaPp > 0 {
                return (DS.greenReadable.opacity(0.14), DS.greenReadable, DS.greenReadable.opacity(0.4))
            }
            if item.deltaPp < 0 {
                return (DS.danger.opacity(0.12), DS.danger, DS.danger.opacity(0.35))
            }
            return (DS.surface, DS.textPrimary, DS.border)
        }
    }

    var body: some View {
        let items = pulse.displayItems
        if !items.isEmpty {
            VStack(alignment: .leading, spacing: 10) {
                VStack(alignment: .leading, spacing: 3) {
                    Text("Watch your live calls tomorrow")
                        .font(.headline.weight(.bold))
                        .foregroundStyle(DS.textPrimary)
                        .fixedSize(horizontal: false, vertical: true)
                        .accessibilityIdentifier("dailyGame15273.livePulseTitle")

                    Text("These numbers keep moving live — come back tomorrow to see how your 15 calls aged")
                        .font(.footnote)
                        .foregroundStyle(DS.textSecondaryReadable)
                        .fixedSize(horizontal: false, vertical: true)
                }

                VStack(spacing: 0) {
                    ForEach(Array(items.enumerated()), id: \.element.id) { idx, item in
                        let colors = badgeColors(for: item)
                        if idx > 0 {
                            Divider().overlay(DS.border)
                        }
                        Button {
                            onOpenDestination(item.safeDestination)
                        } label: {
                            VStack(alignment: .leading, spacing: 4) {
                                if dynamicTypeSize.isAccessibilitySize {
                                    VStack(alignment: .leading, spacing: 6) {
                                        Text(item.title)
                                            .font(.subheadline.weight(.bold))
                                            .foregroundStyle(DS.textPrimary)
                                            .multilineTextAlignment(.leading)
                                            .fixedSize(horizontal: false, vertical: true)
                                            .frame(maxWidth: .infinity, alignment: .leading)

                                        Text(item.badgeText)
                                            .font(.caption.weight(.bold).monospacedDigit())
                                            .foregroundStyle(colors.fg)
                                            .padding(.horizontal, 8)
                                            .padding(.vertical, 3)
                                            .background(colors.bg)
                                            .clipShape(Capsule())
                                            .overlay(Capsule().stroke(colors.border, lineWidth: 1))
                                            .fixedSize(horizontal: true, vertical: false)
                                            .accessibilityIdentifier("dailyGame15273.livePulseBadge.\(item.marketId)")
                                    }
                                } else {
                                    HStack(alignment: .top, spacing: 8) {
                                        Text(item.title)
                                            .font(.subheadline.weight(.bold))
                                            .foregroundStyle(DS.textPrimary)
                                            .multilineTextAlignment(.leading)
                                            .fixedSize(horizontal: false, vertical: true)
                                            .frame(maxWidth: .infinity, alignment: .leading)

                                        Text(item.badgeText)
                                            .font(.caption.weight(.bold).monospacedDigit())
                                            .foregroundStyle(colors.fg)
                                            .padding(.horizontal, 8)
                                            .padding(.vertical, 3)
                                            .background(colors.bg)
                                            .clipShape(Capsule())
                                            .overlay(Capsule().stroke(colors.border, lineWidth: 1))
                                            .fixedSize(horizontal: true, vertical: false)
                                            .accessibilityIdentifier("dailyGame15273.livePulseBadge.\(item.marketId)")
                                    }
                                }

                                if item.showsOutcomeSubtitle {
                                    Text(item.outcomeName)
                                        .font(.caption.weight(.semibold))
                                        .foregroundStyle(DS.textSecondaryReadable)
                                        .fixedSize(horizontal: false, vertical: true)
                                }

                                Text("Then \(item.frozenDisplay) → \(item.status == .settled ? "Final" : "Now") \(item.nowDisplay)")
                                    .font(.caption.weight(.medium).monospacedDigit())
                                    .foregroundStyle(DS.textSecondaryReadable)
                                    .fixedSize(horizontal: false, vertical: true)
                                    .accessibilityIdentifier("dailyGame15273.livePulseMove.\(item.marketId)")
                            }
                            .padding(.vertical, 9)
                            .frame(maxWidth: .infinity, minHeight: 44, alignment: .leading)
                            .contentShape(Rectangle())
                        }
                        .buttonStyle(.plain)
                        .accessibilityIdentifier("dailyGame15273.livePulseItem.\(item.marketId)")
                    }
                }
            }
            .padding(14)
            .frame(maxWidth: .infinity, alignment: .leading)
            .background(DS.cardBg)
            .clipShape(RoundedRectangle(cornerRadius: 18, style: .continuous))
            .overlay(
                RoundedRectangle(cornerRadius: 18, style: .continuous)
                    .stroke(DS.border, lineWidth: 1.5)
            )
            .accessibilityElement(children: .contain)
            .accessibilityIdentifier("dailyGame15273.livePulseCard")
        }
    }
}
