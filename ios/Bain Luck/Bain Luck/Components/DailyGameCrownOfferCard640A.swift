import SwiftUI

/// `640: A` — Finished-screen offer shown when the player reaches #1 on today's
/// two-or-more-player group board and crown artwork is bundled. Never changes the
/// Home Screen icon until the player explicitly taps `"Wear the crown"`.
struct DailyGameCrownOfferCard640A: View {
    let isApplying: Bool
    let hasApplied: Bool
    let errorMessage: String?
    let onWearCrown: () -> Void

    @Environment(\.dynamicTypeSize) private var dynamicTypeSize

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            if dynamicTypeSize.isAccessibilitySize {
                VStack(alignment: .leading, spacing: 10) {
                    crownArtworkBadge(size: 64)
                    titleAndBody
                }
            } else {
                HStack(alignment: .center, spacing: 14) {
                    crownArtworkBadge(size: 60)
                    titleAndBody
                }
            }

            if hasApplied {
                HStack(spacing: 8) {
                    Image(systemName: "checkmark.circle.fill")
                        .foregroundStyle(DS.greenReadable)
                        .accessibilityHidden(true)
                    Text(DailyGameCopy12619.crownOfferAppliedNote)
                        .font(.subheadline.weight(.bold))
                        .foregroundStyle(DS.greenReadable)
                        .fixedSize(horizontal: false, vertical: true)
                }
                .accessibilityIdentifier("dailyGame.crownOfferApplied")
            } else {
                Button(action: onWearCrown) {
                    HStack(spacing: 8) {
                        if isApplying {
                            ProgressView()
                                .controlSize(.small)
                                .tint(DS.textOnAccent)
                        }
                        Text(DailyGameCopy12619.crownOfferButton)
                            .font(.subheadline.weight(.bold))
                            .fixedSize(horizontal: false, vertical: true)
                            .multilineTextAlignment(.center)
                    }
                    .frame(maxWidth: .infinity, minHeight: 44)
                    .padding(.horizontal, 14)
                    .padding(.vertical, 8)
                    .foregroundStyle(DS.textOnAccent)
                    .background(DS.blueReadable)
                    .clipShape(RoundedRectangle(cornerRadius: 12, style: .continuous))
                }
                .buttonStyle(.plain)
                .disabled(isApplying)
                .accessibilityIdentifier("dailyGame.crownOfferButton")
            }

            if let errorMessage, !errorMessage.isEmpty {
                Text(errorMessage)
                    .font(.footnote)
                    .foregroundStyle(DS.danger)
                    .fixedSize(horizontal: false, vertical: true)
                    .accessibilityIdentifier("dailyGame.crownOfferError")
            }

            Text(DailyGameCopy12619.crownOfferFootnote)
                .font(.footnote)
                .foregroundStyle(DS.textSecondaryReadable)
                .fixedSize(horizontal: false, vertical: true)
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
        .accessibilityIdentifier("dailyGame.crownOfferCard")
    }

    private var titleAndBody: some View {
        VStack(alignment: .leading, spacing: 4) {
            Text(DailyGameCopy12619.crownOfferTitle)
                .font(.headline.weight(.bold))
                .foregroundStyle(DS.textPrimary)
                .fixedSize(horizontal: false, vertical: true)
            Text(DailyGameCopy12619.crownOfferBody)
                .font(.subheadline)
                .foregroundStyle(DS.textSecondaryReadable)
                .fixedSize(horizontal: false, vertical: true)
        }
        .frame(maxWidth: .infinity, alignment: .leading)
    }

    private func crownArtworkBadge(size: CGFloat) -> some View {
        let cornerRadius = size * 0.225
        return Image(DailyGameWinnerCrownIcon640A.previewAssetName)
            .resizable()
            .interpolation(.high)
            .aspectRatio(1, contentMode: .fill)
            .frame(width: size, height: size)
            .clipShape(RoundedRectangle(cornerRadius: cornerRadius, style: .continuous))
            .overlay(
                RoundedRectangle(cornerRadius: cornerRadius, style: .continuous)
                    .stroke(Color.barTrack.opacity(0.6), lineWidth: 0.75)
            )
            .accessibilityHidden(true)
    }
}
