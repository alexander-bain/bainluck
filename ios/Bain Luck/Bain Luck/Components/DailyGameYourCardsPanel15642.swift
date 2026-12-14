import SwiftUI

/// `#15642` Slice 2 (`"Your 15 cards"`): expandable finished-card list on the Daily results screen.
/// Displays 3 cards initially (with `"Show all 15"` / `"Show first 3"` toggle), player guess,
/// real-world figure, integer points, thumbs up/down with 4 one-tap down reasons + `"Thanks."`,
/// and native `"Open market"` tap-through when `resolveCardMarketId` yields a market id.
struct DailyGameYourCardsPanel15642: View {
    private static let initialVisibleCount = 3

    let pack: DailyGamePack12619
    let dayPT: String
    let answers: [Int?]
    let hasGroup: Bool
    @ObservedObject var ratingController: DailyGameCardRatingController15018
    let onTapMarket: (Int) -> Void
    let onTrackTap: (_ tapTarget: String, _ cardIndex: Int?, _ marketId: Int?) -> Void

    @Environment(\.dynamicTypeSize) private var dynamicTypeSize
    @State private var expanded: Bool

    init(
        pack: DailyGamePack12619,
        dayPT: String,
        answers: [Int?],
        hasGroup: Bool = false,
        ratingController: DailyGameCardRatingController15018,
        initialExpanded: Bool = false,
        onTapMarket: @escaping (Int) -> Void,
        onTrackTap: @escaping (_ tapTarget: String, _ cardIndex: Int?, _ marketId: Int?) -> Void = { _, _, _ in }
    ) {
        self.pack = pack
        self.dayPT = dayPT
        self.answers = answers
        self.hasGroup = hasGroup
        self.ratingController = ratingController
        self._expanded = State(initialValue: initialExpanded)
        self.onTapMarket = onTapMarket
        self.onTrackTap = onTrackTap
    }

    var body: some View {
        let total = pack.cards.count
        let visibleCount = expanded ? total : min(Self.initialVisibleCount, total)
        let visibleCards = Array(pack.cards.prefix(visibleCount))
        let canToggle = total > Self.initialVisibleCount

        VStack(alignment: .leading, spacing: 12) {
            HStack(alignment: .firstTextBaseline, spacing: 8) {
                Text(DailyGameCopy12619.yourCardsHeading(count: total))
                    .font(.headline.weight(.bold))
                    .foregroundStyle(DS.textPrimary)
                    .fixedSize(horizontal: false, vertical: true)
                    .accessibilityIdentifier("dailyGame12619.yourCardsHeading")
                Spacer(minLength: 8)
                Text(DailyGameCopy12619.yourCardsVisibleCount(visible: visibleCards.count, total: total))
                    .font(.caption.weight(.bold).monospacedDigit())
                    .foregroundStyle(DS.textSecondaryReadable)
            }

            VStack(spacing: 0) {
                ForEach(Array(visibleCards.enumerated()), id: \.element.id) { idx, card in
                    cardRow(card: card, cardIndex: idx)
                    if idx < visibleCards.count - 1 {
                        Divider()
                            .overlay(DS.border)
                            .padding(.vertical, 10)
                    }
                }
            }

            if canToggle {
                Button {
                    let nextExpanded = !expanded
                    expanded = nextExpanded
                    onTrackTap(nextExpanded ? "show_all_cards" : "show_fewer_cards", nil, nil)
                } label: {
                    Text(expanded ? DailyGameCopy12619.yourCardsShowFirstThree : DailyGameCopy12619.yourCardsShowAll(total: total))
                        .font(.subheadline.weight(.bold))
                        .foregroundStyle(DS.textPrimary)
                        .frame(maxWidth: .infinity, minHeight: 44)
                        .padding(.horizontal, 14)
                        .background(DS.surface)
                        .clipShape(RoundedRectangle(cornerRadius: 12, style: .continuous))
                        .overlay(
                            RoundedRectangle(cornerRadius: 12, style: .continuous)
                                .stroke(DS.border, lineWidth: 1)
                        )
                }
                .buttonStyle(.plain)
                .accessibilityIdentifier("dailyGame12619.yourCardsToggle")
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
        .accessibilityIdentifier("dailyGame12619.yourCardsPanel")
    }

    @ViewBuilder
    private func cardRow(card: DailyGameCard12619, cardIndex: Int) -> some View {
        let guess = answers.indices.contains(cardIndex) ? answers[cardIndex] : nil
        let myGuess = DailyGameScoring12619.cardResultGuessLabel(for: card, guess: guess)
        let world = DailyGameScoring12619.cardAnswerLabel(card)
        let pts = DailyGameScoring12619.pointsFor(card, guess: guess)
        let marketId = DailyGameScoring12619.resolveCardMarketId(card)

        let selectedVote = ratingController.vote(forDay: dayPT, cardId: card.id)
        let isLocked = ratingController.isLocked(day: dayPT, cardId: card.id)
        let selectedReason = ratingController.reason(forDay: dayPT, cardId: card.id)
        let errorMsg = ratingController.errorMessage(forDay: dayPT, cardId: card.id)

        VStack(alignment: .leading, spacing: 8) {
            if dynamicTypeSize.isAccessibilitySize {
                VStack(alignment: .leading, spacing: 6) {
                    Text(card.prompt)
                        .font(.subheadline.weight(.bold))
                        .foregroundStyle(DS.textPrimary)
                        .fixedSize(horizontal: false, vertical: true)
                    summaryMetadataText(myGuess: myGuess, world: world, pts: pts)
                    thumbButtonsRow(
                        card: card,
                        cardIndex: cardIndex,
                        marketId: marketId,
                        selectedVote: selectedVote,
                        isLocked: isLocked
                    )
                }
            } else {
                HStack(alignment: .top, spacing: 10) {
                    VStack(alignment: .leading, spacing: 4) {
                        Text(card.prompt)
                            .font(.subheadline.weight(.bold))
                            .foregroundStyle(DS.textPrimary)
                            .fixedSize(horizontal: false, vertical: true)
                        summaryMetadataText(myGuess: myGuess, world: world, pts: pts)
                    }
                    .frame(maxWidth: .infinity, alignment: .leading)

                    thumbButtonsRow(
                        card: card,
                        cardIndex: cardIndex,
                        marketId: marketId,
                        selectedVote: selectedVote,
                        isLocked: isLocked
                    )
                }
            }

            if let marketId {
                Button {
                    onTrackTap("open_market", cardIndex, marketId)
                    onTapMarket(marketId)
                } label: {
                    HStack(spacing: 4) {
                        Text(DailyGameCopy12619.yourCardsOpenMarket)
                        Image(systemName: "arrow.right")
                            .font(.caption.weight(.bold))
                            .accessibilityHidden(true)
                    }
                    .font(.caption.weight(.bold))
                    .foregroundStyle(DS.blueReadable)
                    .frame(minHeight: 44, alignment: .leading)
                    .contentShape(Rectangle())
                }
                .buttonStyle(.plain)
                .accessibilityLabel("Open market for \(card.short)")
                .accessibilityIdentifier("dailyGame12619.yourCardMarket.\(card.id)")
            }

            if selectedVote == .down {
                downvoteReasonsView(
                    card: card,
                    cardIndex: cardIndex,
                    marketId: marketId,
                    selectedReason: selectedReason
                )
            }

            if let errorMsg {
                Text(errorMsg)
                    .font(.caption.weight(.medium))
                    .foregroundStyle(DS.textPrimary)
                    .fixedSize(horizontal: false, vertical: true)
                    .accessibilityIdentifier("dailyGame12619.yourCardError.\(card.id)")
            }
        }
        .accessibilityElement(children: .contain)
        .accessibilityIdentifier("dailyGame12619.yourCardRow.\(card.id)")
    }

    private func summaryMetadataText(myGuess: String, world: String, pts: Int) -> some View {
        VStack(alignment: .leading, spacing: 2) {
            (
                Text("\(DailyGameCopy12619.yourCardsYouLabel) ")
                    .foregroundColor(DS.textSecondaryReadable)
                + Text(myGuess)
                    .fontWeight(.bold)
                    .foregroundColor(DS.textPrimary)
                + Text(" · \(DailyGameCopy12619.yourCardsWorldLabel) ")
                    .foregroundColor(DS.textSecondaryReadable)
                + Text(world)
                    .fontWeight(.bold)
                    .foregroundColor(DS.textPrimary)
            )
            .fixedSize(horizontal: false, vertical: true)

            Text(DailyGameCopy12619.yourCardsPoints(pts))
                .fontWeight(.bold)
                .foregroundColor(DS.textPrimary)
                .fixedSize(horizontal: false, vertical: true)
        }
        .font(.caption.monospacedDigit())
    }

    private func thumbButtonsRow(
        card: DailyGameCard12619,
        cardIndex: Int,
        marketId: Int?,
        selectedVote: DailyGameCardRatingVote15018?,
        isLocked: Bool
    ) -> some View {
        HStack(spacing: 6) {
            thumbButton(
                vote: .up,
                card: card,
                cardIndex: cardIndex,
                marketId: marketId,
                selectedVote: selectedVote,
                isLocked: isLocked
            )
            thumbButton(
                vote: .down,
                card: card,
                cardIndex: cardIndex,
                marketId: marketId,
                selectedVote: selectedVote,
                isLocked: isLocked
            )
        }
    }

    private func thumbButton(
        vote: DailyGameCardRatingVote15018,
        card: DailyGameCard12619,
        cardIndex: Int,
        marketId: Int?,
        selectedVote: DailyGameCardRatingVote15018?,
        isLocked: Bool
    ) -> some View {
        let isSelected = selectedVote == vote
        let lockedOther = selectedVote != nil && !isSelected
        let symbolName: String = {
            switch (vote, isSelected) {
            case (.up, true): return "hand.thumbsup.fill"
            case (.up, false): return "hand.thumbsup"
            case (.down, true): return "hand.thumbsdown.fill"
            case (.down, false): return "hand.thumbsdown"
            }
        }()
        let label = vote == .up ? "Thumbs up \(card.short)" : "Thumbs down \(card.short)"

        return Button {
            guard !isLocked else { return }
            onTrackTap(vote == .up ? "card_thumb_up" : "card_thumb_down", cardIndex, marketId)
            Task {
                await ratingController.submitVote(day: dayPT, cardId: card.id, vote: vote)
            }
        } label: {
            Image(systemName: symbolName)
                .font(.subheadline.weight(.semibold))
                .foregroundStyle(isSelected ? DS.blueReadable : DS.textPrimary)
                .frame(minWidth: 44, minHeight: 44)
                .background(isSelected ? DS.blueReadable.opacity(0.12) : DS.surface)
                .clipShape(RoundedRectangle(cornerRadius: 10, style: .continuous))
                .overlay(
                    RoundedRectangle(cornerRadius: 10, style: .continuous)
                        .stroke(isSelected ? DS.blueReadable : DS.border, lineWidth: isSelected ? 1.5 : 1)
                )
        }
        .buttonStyle(.plain)
        .allowsHitTesting(!isLocked)
        .opacity(lockedOther ? 0.45 : 1.0)
        .accessibilityLabel(label)
        .accessibilityValue(isSelected ? "Selected" : "")
        .accessibilityAddTraits(isSelected ? .isSelected : [])
        .accessibilityIdentifier(vote == .up ? "dailyGame12619.yourCardUp.\(card.id)" : "dailyGame12619.yourCardDown.\(card.id)")
    }

    @ViewBuilder
    private func downvoteReasonsView(
        card: DailyGameCard12619,
        cardIndex: Int,
        marketId: Int?,
        selectedReason: DailyGameCardDownvoteReason15020?
    ) -> some View {
        if selectedReason != nil {
            Text(DailyGameCopy12619.cardRatingReasonThanks)
                .font(.caption.weight(.semibold))
                .foregroundStyle(DS.textSecondaryReadable)
                .fixedSize(horizontal: false, vertical: true)
                .accessibilityIdentifier("dailyGame12619.yourCardThanks.\(card.id)")
        } else if dynamicTypeSize.isAccessibilitySize {
            VStack(alignment: .leading, spacing: 8) {
                ForEach(DailyGameCardDownvoteReason15020.allCases) { reason in
                    reasonButton(card: card, cardIndex: cardIndex, marketId: marketId, reason: reason)
                }
            }
        } else {
            LazyVGrid(
                columns: [
                    GridItem(.flexible(), spacing: 8),
                    GridItem(.flexible(), spacing: 8),
                ],
                alignment: .leading,
                spacing: 8
            ) {
                ForEach(DailyGameCardDownvoteReason15020.allCases) { reason in
                    reasonButton(card: card, cardIndex: cardIndex, marketId: marketId, reason: reason)
                }
            }
        }
    }

    private func reasonButton(
        card: DailyGameCard12619,
        cardIndex: Int,
        marketId: Int?,
        reason: DailyGameCardDownvoteReason15020
    ) -> some View {
        let title = DailyGameCopy12619.cardRatingReasonTitle(reason)
        let isSending = ratingController.isSendingReason(day: dayPT, cardId: card.id)
            || ratingController.isSending(day: dayPT, cardId: card.id)

        return Button {
            onTrackTap("card_down_reason", cardIndex, marketId)
            Task {
                await ratingController.submitReason(day: dayPT, cardId: card.id, reason: reason)
            }
        } label: {
            Text(title)
                .font(.caption.weight(.medium))
                .foregroundStyle(DS.textPrimary)
                .multilineTextAlignment(.leading)
                .fixedSize(horizontal: false, vertical: true)
                .frame(maxWidth: .infinity, minHeight: 44, alignment: .leading)
                .padding(.horizontal, 10)
                .padding(.vertical, 6)
                .background(DS.surface)
                .clipShape(RoundedRectangle(cornerRadius: 10, style: .continuous))
                .overlay(
                    RoundedRectangle(cornerRadius: 10, style: .continuous)
                        .stroke(DS.border, lineWidth: 1)
                )
        }
        .buttonStyle(.plain)
        .disabled(isSending)
        .accessibilityIdentifier("dailyGame12619.yourCardReason.\(card.id).\(reason.rawValue)")
    }
}
