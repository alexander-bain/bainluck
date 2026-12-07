import SwiftUI

/// Quiet reveal rating bar (`"Was this a good card?"` + thumb up/down) shown on every Daily
/// card reveal (`#15018`). Meets 44x44pt hit targets, DS light/dark contrast, and AX5 stacking.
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

    var body: some View {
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
}
