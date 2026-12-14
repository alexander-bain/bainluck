import SwiftUI

/// `#15642` Slice 5 & `#14341` late stats arrival:
/// - Signed in: fixed-height (`328pt` at standard sizes) `"You, over time"` card across
///   loading, unavailable, empty, and loaded states so late stats arrivals shift nothing below by `0pt`.
///   Leads with one finding, horizontal topic accuracy bars, and `Streak` / `Best` / `Average`.
/// - Signed out: places `"Add ... answers to your profile. Free."` + `"Sign in"` in the same slot
///   right after `"Your 15 cards"`.
struct DailyGameStatsSlotCard15642: View {
    static let fixedSlotHeight: CGFloat = 328

    let isSignedIn: Bool
    let stats: DailyGameMyStats15594?
    let isLoading: Bool
    let loadFailed: Bool
    let dayPossessive: String
    let isSigningIn: Bool
    let authErrorMessage: String?
    let onClearAuthError: () -> Void
    let onAppleSignIn: () -> Void
    let onGoogleSignIn: () -> Void
    let onRetryStats: () -> Void

    @Environment(\.dynamicTypeSize) private var dynamicTypeSize
    @State private var choicesOpen = false

    var body: some View {
        Group {
            if !isSignedIn {
                signedOutAskCard
            } else if loadFailed || (stats != nil && stats?.available == false) {
                fixedSignedInCard(identifier: "dailyGame15642.statsSlot.unavailable") {
                    unavailableContent
                }
            } else if let stats {
                if stats.daysPlayed <= 0 {
                    fixedSignedInCard(identifier: "dailyGame15642.statsSlot.empty") {
                        emptyContent
                    }
                } else {
                    fixedSignedInCard(identifier: "dailyGame15642.statsSlot.loaded") {
                        loadedContent(stats)
                    }
                }
            } else {
                fixedSignedInCard(identifier: "dailyGame15642.statsSlot.loading") {
                    loadingContent
                }
            }
        }
        .onChange(of: isSignedIn) { _, signedIn in
            if signedIn {
                choicesOpen = false
            }
        }
    }

    private func fixedSignedInCard<Content: View>(
        identifier: String,
        @ViewBuilder content: () -> Content
    ) -> some View {
        content()
            .padding(14)
            .frame(
                maxWidth: .infinity,
                minHeight: Self.fixedSlotHeight,
                maxHeight: dynamicTypeSize.isAccessibilitySize ? nil : Self.fixedSlotHeight,
                alignment: .topLeading
            )
            .background(DS.cardBg)
            .clipShape(RoundedRectangle(cornerRadius: 16, style: .continuous))
            .overlay(
                RoundedRectangle(cornerRadius: 16, style: .continuous)
                    .stroke(DS.border, lineWidth: 1)
            )
            .accessibilityElement(children: .contain)
            .accessibilityIdentifier(identifier)
    }

    // MARK: - Signed Out Slot

    private var signedOutAskCard: some View {
        VStack(alignment: .leading, spacing: 10) {
            Text(DailyGameCopy12619.statsSlotHeading)
                .font(.headline.weight(.bold))
                .foregroundStyle(DS.textPrimary)
                .fixedSize(horizontal: false, vertical: true)

            Text(DailyGameCopy12619.statsSlotAddAnswersLine(dayPossessive: dayPossessive))
                .font(.subheadline)
                .foregroundStyle(DS.textPrimary)
                .fixedSize(horizontal: false, vertical: true)

            if !choicesOpen {
                Button {
                    choicesOpen = true
                } label: {
                    Text(DailyGameCopy12619.accountSignInCTA)
                        .font(.headline.weight(.bold))
                        .foregroundStyle(DS.textOnAccent)
                        .frame(maxWidth: .infinity, minHeight: 48)
                        .background(DS.blueReadable, in: RoundedRectangle(cornerRadius: 14, style: .continuous))
                }
                .buttonStyle(.plain)
                .accessibilityIdentifier("dailyGame15642.statsSlot.signInButton")
            } else {
                DailyGameSignInChoiceButtons14966(
                    isSigningIn: isSigningIn,
                    authErrorMessage: authErrorMessage,
                    appleIdentifier: "dailyGame15642.statsSlot.appleSignIn",
                    googleIdentifier: "dailyGame15642.statsSlot.googleSignIn",
                    choicesIdentifier: "dailyGame15642.statsSlot.signInChoices",
                    onClearAuthError: onClearAuthError,
                    onAppleSignIn: onAppleSignIn,
                    onGoogleSignIn: onGoogleSignIn
                )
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
        .accessibilityElement(children: .contain)
        .accessibilityIdentifier("dailyGame15642.statsSlot.signInAsk")
    }

    // MARK: - Signed In States

    private var loadingContent: some View {
        VStack(alignment: .leading, spacing: 12) {
            HStack(alignment: .firstTextBaseline, spacing: 8) {
                Text(DailyGameCopy12619.statsSlotHeading)
                    .font(.headline.weight(.bold))
                    .foregroundStyle(DS.textPrimary)
                Spacer(minLength: 8)
                Text(DailyGameCopy12619.statsSlotLoadingBadge)
                    .font(.caption.weight(.semibold))
                    .foregroundStyle(DS.textSecondaryReadable)
            }
            Text(DailyGameCopy12619.statsSlotLoadingBody)
                .font(.subheadline)
                .foregroundStyle(DS.textSecondaryReadable)
                .fixedSize(horizontal: false, vertical: true)
            VStack(alignment: .leading, spacing: 10) {
                RoundedRectangle(cornerRadius: 6, style: .continuous)
                    .fill(DS.trackBg)
                    .frame(height: 12)
                    .frame(maxWidth: 260)
                RoundedRectangle(cornerRadius: 6, style: .continuous)
                    .fill(DS.trackBg)
                    .frame(height: 12)
                    .frame(maxWidth: 200)
                RoundedRectangle(cornerRadius: 6, style: .continuous)
                    .fill(DS.trackBg)
                    .frame(height: 12)
                    .frame(maxWidth: 220)
            }
            .accessibilityHidden(true)
            Spacer(minLength: 0)
            placeholderTilesRow
        }
    }

    private var unavailableContent: some View {
        VStack(alignment: .leading, spacing: 12) {
            Text(DailyGameCopy12619.statsSlotHeading)
                .font(.headline.weight(.bold))
                .foregroundStyle(DS.textPrimary)
            Text(stats?.error ?? DailyGameCopy12619.statsSlotUnavailableFallback)
                .font(.subheadline)
                .foregroundStyle(DS.textSecondaryReadable)
                .fixedSize(horizontal: false, vertical: true)
            Spacer(minLength: 0)
            Button {
                onRetryStats()
            } label: {
                Text(DailyGameCopy12619.statsSlotRetryCTA)
                    .font(.subheadline.weight(.bold))
                    .foregroundStyle(DS.textPrimary)
                    .padding(.horizontal, 16)
                    .frame(minHeight: 44)
                    .background(DS.surface, in: RoundedRectangle(cornerRadius: 12, style: .continuous))
                    .overlay(
                        RoundedRectangle(cornerRadius: 12, style: .continuous)
                            .stroke(DS.border, lineWidth: 1)
                    )
            }
            .buttonStyle(.plain)
            .accessibilityIdentifier("dailyGame15642.statsSlot.retry")
        }
    }

    private var emptyContent: some View {
        VStack(alignment: .leading, spacing: 12) {
            Text(DailyGameCopy12619.statsSlotHeading)
                .font(.headline.weight(.bold))
                .foregroundStyle(DS.textPrimary)
            Text(DailyGameCopy12619.statsSlotEmptyBody)
                .font(.subheadline)
                .foregroundStyle(DS.textSecondaryReadable)
                .fixedSize(horizontal: false, vertical: true)
            Spacer(minLength: 0)
            tilesRow(streak: "0 days", best: "--", average: "--")
        }
    }

    private func loadedContent(_ stats: DailyGameMyStats15594) -> some View {
        let topics = stats.rankedTopics
        return VStack(alignment: .leading, spacing: 10) {
            headerRow(daysPlayed: stats.daysPlayed)

            Text(stats.statsLeadFinding15642)
                .font(.subheadline.weight(.bold))
                .foregroundStyle(DS.textPrimary)
                .fixedSize(horizontal: false, vertical: true)
                .accessibilityIdentifier("dailyGame15642.statsSlot.finding")

            if stats.isSparseTopicSample && !topics.isEmpty {
                Text(DailyGameCopy12619.statsSlotSparseNote(daysPlayed: stats.daysPlayed))
                    .font(.caption)
                    .foregroundStyle(DS.textSecondaryReadable)
                    .fixedSize(horizontal: false, vertical: true)
            }

            if topics.isEmpty {
                Spacer(minLength: 0)
            } else if dynamicTypeSize.isAccessibilitySize {
                VStack(alignment: .leading, spacing: 8) {
                    ForEach(topics) { topic in
                        topicRow(topic)
                    }
                }
            } else {
                ScrollView(.vertical, showsIndicators: false) {
                    VStack(alignment: .leading, spacing: 8) {
                        ForEach(topics) { topic in
                            topicRow(topic)
                        }
                    }
                }
                .frame(maxHeight: .infinity)
            }

            tilesRow(
                streak: PlayDoorCopy14973.dailyStatsStreakDaysValue(stats.currentStreak),
                best: stats.formattedBestScore,
                average: stats.formattedAverageScore
            )
        }
    }

    @ViewBuilder
    private func headerRow(daysPlayed: Int) -> some View {
        if dynamicTypeSize.isAccessibilitySize {
            VStack(alignment: .leading, spacing: 2) {
                Text(DailyGameCopy12619.statsSlotHeading)
                    .font(.headline.weight(.bold))
                    .foregroundStyle(DS.textPrimary)
                    .fixedSize(horizontal: false, vertical: true)
                Text(PlayDoorCopy14973.dailyStatsDaysPlayedLabel(daysPlayed))
                    .font(.caption.weight(.bold))
                    .foregroundStyle(DS.textSecondaryReadable)
                    .fixedSize(horizontal: false, vertical: true)
            }
        } else {
            HStack(alignment: .firstTextBaseline, spacing: 8) {
                Text(DailyGameCopy12619.statsSlotHeading)
                    .font(.headline.weight(.bold))
                    .foregroundStyle(DS.textPrimary)
                    .fixedSize(horizontal: false, vertical: true)
                Spacer(minLength: 8)
                Text(PlayDoorCopy14973.dailyStatsDaysPlayedLabel(daysPlayed))
                    .font(.caption.weight(.bold))
                    .foregroundStyle(DS.textSecondaryReadable)
            }
        }
    }

    private func topicRow(_ topic: DailyGameMyStats15594.RankedTopic) -> some View {
        let clampedRatio = CGFloat(min(100, max(0, topic.percent))) / 100.0
        let fillRatio = topic.percent > 0 ? max(0.04, clampedRatio) : 0.0
        return VStack(alignment: .leading, spacing: 4) {
            if dynamicTypeSize.isAccessibilitySize {
                VStack(alignment: .leading, spacing: 2) {
                    Text(topic.topic)
                        .font(.caption.weight(.bold))
                        .foregroundStyle(DS.textPrimary)
                        .fixedSize(horizontal: false, vertical: true)
                    Text("\(topic.percent)% (\(topic.hits) of \(topic.cards))")
                        .font(.caption.monospacedDigit())
                        .foregroundStyle(DS.textSecondaryReadable)
                        .fixedSize(horizontal: false, vertical: true)
                }
            } else {
                HStack(alignment: .firstTextBaseline, spacing: 8) {
                    Text(topic.topic)
                        .font(.caption.weight(.bold))
                        .foregroundStyle(DS.textPrimary)
                        .fixedSize(horizontal: false, vertical: true)
                    Spacer(minLength: 8)
                    Text("\(topic.percent)% (\(topic.hits) of \(topic.cards))")
                        .font(.caption.monospacedDigit())
                        .foregroundStyle(DS.textSecondaryReadable)
                        .fixedSize(horizontal: true, vertical: false)
                }
            }
            GeometryReader { geo in
                ZStack(alignment: .leading) {
                    Capsule()
                        .fill(DS.trackBg)
                    Capsule()
                        .fill(DS.textPrimary)
                        .frame(width: geo.size.width * fillRatio)
                }
            }
            .frame(height: 8)
        }
    }

    @ViewBuilder
    private func tilesRow(streak: String, best: String, average: String) -> some View {
        if dynamicTypeSize.isAccessibilitySize {
            VStack(alignment: .leading, spacing: 8) {
                statTile(label: DailyGameCopy12619.statsSlotStreakTile, value: streak)
                statTile(label: DailyGameCopy12619.statsSlotBestTile, value: best)
                statTile(label: DailyGameCopy12619.statsSlotAverageTile, value: average)
            }
        } else {
            HStack(spacing: 8) {
                statTile(label: DailyGameCopy12619.statsSlotStreakTile, value: streak)
                statTile(label: DailyGameCopy12619.statsSlotBestTile, value: best)
                statTile(label: DailyGameCopy12619.statsSlotAverageTile, value: average)
            }
        }
    }

    private func statTile(label: String, value: String) -> some View {
        VStack(alignment: .leading, spacing: 2) {
            Text(label)
                .font(.caption2.weight(.bold))
                .foregroundStyle(DS.textSecondaryReadable)
                .fixedSize(horizontal: false, vertical: true)
            Text(value)
                .font(.subheadline.weight(.bold).monospacedDigit())
                .foregroundStyle(DS.textPrimary)
                .fixedSize(horizontal: false, vertical: true)
        }
        .padding(.horizontal, 10)
        .padding(.vertical, 8)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(DS.surface, in: RoundedRectangle(cornerRadius: 12, style: .continuous))
        .overlay(
            RoundedRectangle(cornerRadius: 12, style: .continuous)
                .stroke(DS.border, lineWidth: 1)
        )
    }

    private var placeholderTilesRow: some View {
        HStack(spacing: 8) {
            ForEach(0..<3, id: \.self) { _ in
                RoundedRectangle(cornerRadius: 12, style: .continuous)
                    .fill(DS.surface)
                    .frame(height: 52)
                    .overlay(
                        RoundedRectangle(cornerRadius: 12, style: .continuous)
                            .stroke(DS.border, lineWidth: 1)
                    )
            }
        }
        .accessibilityHidden(true)
    }
}
