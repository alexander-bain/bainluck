import SwiftUI

/// Quiet reveal rating bar (`"Was this a good card?"` + thumb up/down, `#15018`) and optional
/// one-tap reasons after a thumb down (`#15020`, Decision `686: A`).
/// Meets 44pt tap targets, DS light/dark contrast tokens, and AX5 vertical stacking.
struct DailyGameCardRatingBar15018: View {
    @ObservedObject var controller: DailyGameCardRatingController15018
    let day: String
    let cardId: String

    @Environment(\.dynamicTypeSize) private var dynamicTypeSize

    var selectedVote: DailyGameCardRatingVote15018? {
        controller.vote(forDay: day, cardId: cardId)
    }

    var isLocked: Bool {
        controller.isLocked(day: day, cardId: cardId)
    }

    var selectedReason: DailyGameCardDownvoteReason15020? {
        controller.reason(forDay: day, cardId: cardId)
    }

    var errorMessage: String? {
        controller.errorMessage(forDay: day, cardId: cardId)
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            Group {
                if dynamicTypeSize.isAccessibilitySize {
                    VStack(alignment: .leading, spacing: 8) {
                        promptText
                        thumbButtons
                    }
                } else {
                    HStack(spacing: 10) {
                        promptText
                        Spacer(minLength: 8)
                        thumbButtons
                    }
                }
            }

            if selectedVote == .down {
                downvoteReasonsSection
            }

            if let errorMessage {
                Text(errorMessage)
                    .font(.caption.weight(.medium))
                    .foregroundStyle(DS.textPrimary)
                    .fixedSize(horizontal: false, vertical: true)
                    .accessibilityIdentifier("dailyGame.cardRating.error")
            }
        }
        .padding(.horizontal, 12)
        .padding(.vertical, 8)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(DS.surface)
        .clipShape(RoundedRectangle(cornerRadius: 12, style: .continuous))
        .overlay(
            RoundedRectangle(cornerRadius: 12, style: .continuous)
                .stroke(DS.border, lineWidth: 1)
        )
        .accessibilityIdentifier("dailyGame.cardRatingBar")
    }

    private var promptText: some View {
        Text(DailyGameCopy12619.cardRatingPrompt)
            .font(.caption.weight(.bold))
            .foregroundStyle(DS.textPrimary)
            .fixedSize(horizontal: false, vertical: true)
    }

    private var thumbButtons: some View {
        HStack(spacing: 8) {
            thumbButton(.up)
            thumbButton(.down)
        }
    }

    @ViewBuilder
    private func thumbButton(_ vote: DailyGameCardRatingVote15018) -> some View {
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
        let a11yLabel = vote == .up
            ? DailyGameCopy12619.cardRatingUpAccessibilityLabel
            : DailyGameCopy12619.cardRatingDownAccessibilityLabel

        Button {
            guard !isLocked else { return }
            Task {
                await controller.submitVote(day: day, cardId: cardId, vote: vote)
            }
        } label: {
            Image(systemName: symbolName)
                .font(.subheadline.weight(.semibold))
                .foregroundStyle(isSelected ? DS.blueReadable : DS.textPrimary)
                .frame(minWidth: 44, minHeight: 44)
                .background(isSelected ? DS.blueReadable.opacity(0.12) : DS.cardBg)
                .clipShape(RoundedRectangle(cornerRadius: 10, style: .continuous))
                .overlay(
                    RoundedRectangle(cornerRadius: 10, style: .continuous)
                        .stroke(isSelected ? DS.blueReadable : DS.border, lineWidth: isSelected ? 1.5 : 1)
                )
        }
        .buttonStyle(.plain)
        // Keep the chosen thumb at full-strength readable blue; SwiftUI's `.disabled` dims button labels.
        .allowsHitTesting(!isLocked)
        .opacity(lockedOther ? 0.45 : 1.0)
        .accessibilityLabel(a11yLabel)
        .accessibilityValue(isSelected ? "Selected" : "")
        .accessibilityAddTraits(isSelected ? .isSelected : [])
        .accessibilityIdentifier(vote == .up ? "dailyGame.cardRating.up" : "dailyGame.cardRating.down")
    }

    @ViewBuilder
    private var downvoteReasonsSection: some View {
        if selectedReason != nil {
            Text(DailyGameCopy12619.cardRatingReasonThanks)
                .font(.caption.weight(.semibold))
                .foregroundStyle(DS.textSecondaryReadable)
                .fixedSize(horizontal: false, vertical: true)
                .accessibilityIdentifier("dailyGame.cardRating.reasonThanks")
        } else if dynamicTypeSize.isAccessibilitySize {
            VStack(alignment: .leading, spacing: 8) {
                ForEach(DailyGameCardDownvoteReason15020.allCases) { reason in
                    reasonButton(reason)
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
                    reasonButton(reason)
                }
            }
        }
    }

    private func reasonButton(_ reason: DailyGameCardDownvoteReason15020) -> some View {
        let title = DailyGameCopy12619.cardRatingReasonTitle(reason)
        let isSending = controller.isSendingReason(day: day, cardId: cardId) || controller.isSending(day: day, cardId: cardId)

        return Button {
            Task {
                await controller.submitReason(day: day, cardId: cardId, reason: reason)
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
                .background(DS.cardBg)
                .clipShape(RoundedRectangle(cornerRadius: 10, style: .continuous))
                .overlay(
                    RoundedRectangle(cornerRadius: 10, style: .continuous)
                        .stroke(DS.border, lineWidth: 1)
                )
        }
        .buttonStyle(.plain)
        .disabled(isSending)
        .accessibilityIdentifier("dailyGame.cardRating.reason.\(reason.rawValue)")
    }
}
