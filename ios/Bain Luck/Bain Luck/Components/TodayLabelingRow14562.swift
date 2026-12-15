import SwiftUI

/// Entry row shown only to listed labelers (`labeler` / `admin` / `owner`) in My Stuff and Settings (#14562).
struct TodayLabelingRow14562: View {
    let remainingCount: Int
    var dailyStreak: Int = 0
    var surfaceStyle: SurfaceStyle = .card
    var nextSetLabel: String? = nil

    enum SurfaceStyle {
        case listRow
        case card
    }

    static func streakText(_ days: Int) -> String {
        "\(days) \(days == 1 ? "day" : "days") in a row"
    }

    private var subtitleText: String {
        if remainingCount > 0 {
            let cardWord = remainingCount == 1 ? "card" : "cards"
            if let nextSetLabel = nextSetLabel?.trimmingCharacters(in: .whitespacesAndNewlines),
               !nextSetLabel.isEmpty {
                if dailyStreak > 0 {
                    return "\(remainingCount) \(cardWord) left in \(nextSetLabel) · \(Self.streakText(dailyStreak))"
                }
                return "\(remainingCount) \(cardWord) left in \(nextSetLabel)"
            }
            if dailyStreak > 0 {
                return "\(remainingCount) \(cardWord) left · \(Self.streakText(dailyStreak))"
            }
            return "\(remainingCount) \(cardWord) ready in today's set"
        }
        if dailyStreak > 0 {
            return "All caught up today · \(Self.streakText(dailyStreak))"
        }
        return "Review today's Discover cards"
    }

    @ViewBuilder
    private var rowContent: some View {
        HStack(spacing: 12) {
            Image(systemName: "checklist")
                .font(.system(size: 18, weight: .semibold))
                .foregroundStyle(Color.accentColor)
                .frame(width: 28, height: 28)
                .background(Color.accentColor.opacity(0.12))
                .clipShape(RoundedRectangle(cornerRadius: 8, style: .continuous))

            VStack(alignment: .leading, spacing: 2) {
                Text("Labeling")
                    .font(.subheadline.weight(.semibold))
                    .foregroundStyle(.primary)
                    .fixedSize(horizontal: false, vertical: true)
                Text(subtitleText)
                    .font(.caption)
                    .foregroundStyle(DS.textSecondaryReadable)
                    .fixedSize(horizontal: false, vertical: true)
            }
            .frame(maxWidth: .infinity, alignment: .leading)

            if remainingCount > 0 {
                Text("\(remainingCount)")
                    .font(.caption.weight(.bold))
                    .monospacedDigit()
                    .foregroundStyle(.white)
                    .padding(.horizontal, 8)
                    .padding(.vertical, 3)
                    .background(Capsule().fill(Color.red))
                    .fixedSize()
                    .accessibilityIdentifier("today-labeling-badge-14562")
                    .accessibilityLabel("\(remainingCount) remaining")
            }

            if surfaceStyle == .card {
                Image(systemName: "chevron.right")
                    .font(.caption2.weight(.semibold))
                    .foregroundStyle(DS.textSecondaryReadable)
            }
        }
        .accessibilityElement(children: .combine)
        .accessibilityIdentifier("today-labeling-row-14562")
    }

    var body: some View {
        switch surfaceStyle {
        case .listRow:
            rowContent
        case .card:
            rowContent
                .padding(.horizontal, 14)
                .padding(.vertical, 12)
                .background(
                    RoundedRectangle(cornerRadius: 12, style: .continuous)
                        .fill(Color.cardBackground)
                )
                .overlay(
                    RoundedRectangle(cornerRadius: 12, style: .continuous)
                        .stroke(Color.barTrack.opacity(0.45), lineWidth: 1)
                )
        }
    }
}
