import SwiftUI

/// Fixed-height card slot for a saved pin in My Stuff (#14337).
/// Every state (`.loading`, `.event`, `.market`, `.unavailable`, `.failed`) shares
/// the exact height returned by `MyStuffPinnedSlotLayout14337.slotHeight(for:)`
/// so cards below Pinned move `0.0 pt` when pin content loads, times out, or fails.
/// A game's card is never cut to that height: one that needs more is drawn smaller for this
/// visit, and has the room it needs on the next (#16702).
struct MyStuffPinnedSlotCard14337: View {
    let pin: SavedPin
    let state: MyStuffPinnedSlotState14337
    let cardSurface: Color
    let cardBorder: Color
    let onOpenEvent: (Int) -> Void
    let onOpenMarket: (Int) -> Void
    let onRetry: () -> Void
    let onRemove: () -> Void
    var applyFixedSlotHeight: Bool = true

    @Environment(\.dynamicTypeSize) private var dynamicTypeSize
    @Environment(\.colorScheme) private var colorScheme
    @Environment(\.pinnedGameRooms16702) private var gameRooms
    /// How tall the game's card is at its full size.
    @State private var cardNeeds: CGFloat = 0

    private var slotHeight: CGFloat {
        if pin.type == "event", let room = gameRooms[PinnedGameRoom16702.name(pin, dynamicTypeSize)] {
            return max(room, MyStuffPinnedSlotLayout14337.leastGameHeight(for: dynamicTypeSize))
        }
        return MyStuffPinnedSlotLayout14337.slotHeight(for: pin, dynamicTypeSize: dynamicTypeSize)
    }

    private func measured(_ height: CGFloat) {
        cardNeeds = height
        PinnedGameRoom16702.keep(height, for: pin, at: dynamicTypeSize)
    }

    var body: some View {
        Group {
            switch state {
            case .event(let event):
                Button {
                    onOpenEvent(event.id)
                } label: {
                    EventCardView(
                        event: event,
                        reason: nil,
                        compactScheduleStyle: true,
                        showsTeamFollowBar: false
                    )
                    .padding(.horizontal, 14)
                    .padding(.vertical, 8)
                    .fixedSize(horizontal: false, vertical: true)
                    .background(GeometryReader { card in
                        Color.clear
                            .onAppear { measured(card.size.height) }
                            .onChange(of: card.size.height) { _, height in measured(height) }
                    })
                    .scaleEffect(MyStuffPinnedSlotLayout14337.gameScale(needs: cardNeeds, room: slotHeight))
                    .frame(maxWidth: .infinity, minHeight: slotHeight, maxHeight: slotHeight, alignment: .leading)
                    .background(RoundedRectangle(cornerRadius: 14, style: .continuous).fill(cardSurface))
                    .overlay(RoundedRectangle(cornerRadius: 14, style: .continuous).stroke(cardBorder, lineWidth: 1))
                    .clipShape(RoundedRectangle(cornerRadius: 14, style: .continuous))
                }
                .buttonStyle(.plain)

            case .market(let futures):
                Button {
                    onOpenMarket(futures.id)
                } label: {
                    unframedMarketContent(futures)
                        .frame(
                            maxWidth: .infinity,
                            minHeight: applyFixedSlotHeight ? slotHeight : nil,
                            maxHeight: applyFixedSlotHeight ? slotHeight : nil,
                            alignment: .topLeading
                        )
                        .background(RoundedRectangle(cornerRadius: 14, style: .continuous).fill(cardSurface))
                        .overlay(RoundedRectangle(cornerRadius: 14, style: .continuous).stroke(cardBorder, lineWidth: 1))
                        .clipShape(RoundedRectangle(cornerRadius: 14, style: .continuous))
                }
                .buttonStyle(.plain)

            case .loading:
                loadingSlotBody
                    .padding(.horizontal, 14)
                    .padding(.vertical, 10)
                    .frame(maxWidth: .infinity, minHeight: slotHeight, maxHeight: slotHeight, alignment: .topLeading)
                    .background(RoundedRectangle(cornerRadius: 14, style: .continuous).fill(cardSurface))
                    .overlay(RoundedRectangle(cornerRadius: 14, style: .continuous).stroke(cardBorder, lineWidth: 1))
                    .clipShape(RoundedRectangle(cornerRadius: 14, style: .continuous))
                    .accessibilityElement(children: .combine)
                    .accessibilityLabel(pin.type == "event" ? "Loading pinned game" : "Loading pinned market")

            case .unavailable:
                fallbackSlotBody(isFailed: false)
                    .padding(.horizontal, 14)
                    .padding(.vertical, 8)
                    .frame(maxWidth: .infinity, minHeight: slotHeight, maxHeight: slotHeight, alignment: .topLeading)
                    .background(RoundedRectangle(cornerRadius: 14, style: .continuous).fill(cardSurface))
                    .overlay(RoundedRectangle(cornerRadius: 14, style: .continuous).stroke(cardBorder, lineWidth: 1))
                    .clipShape(RoundedRectangle(cornerRadius: 14, style: .continuous))
                    .accessibilityIdentifier("pinnedFallback.\(pin.id)")

            case .failed:
                fallbackSlotBody(isFailed: true)
                    .padding(.horizontal, 14)
                    .padding(.vertical, 8)
                    .frame(maxWidth: .infinity, minHeight: slotHeight, maxHeight: slotHeight, alignment: .topLeading)
                    .background(RoundedRectangle(cornerRadius: 14, style: .continuous).fill(cardSurface))
                    .overlay(RoundedRectangle(cornerRadius: 14, style: .continuous).stroke(cardBorder, lineWidth: 1))
                    .clipShape(RoundedRectangle(cornerRadius: 14, style: .continuous))
                    .accessibilityIdentifier("pinnedFallback.\(pin.id)")
                    .noteReviewPromptTrouble12304()
            }
        }
        .accessibilityElement(children: .contain)
        .accessibilityIdentifier("myStuff295A.pinnedSlot.\(pin.id)")
    }

    @ViewBuilder
    private var loadingSlotBody: some View {
        VStack(alignment: .leading, spacing: pin.type == "future" ? 7 : 9) {
            HStack(spacing: 8) {
                RoundedRectangle(cornerRadius: 5, style: .continuous)
                    .fill(Color.secondary.opacity(0.16))
                    .frame(width: 96, height: 12)
                Spacer(minLength: 4)
                RoundedRectangle(cornerRadius: 5, style: .continuous)
                    .fill(Color.secondary.opacity(0.12))
                    .frame(width: 48, height: 12)
            }
            RoundedRectangle(cornerRadius: 6, style: .continuous)
                .fill(Color.secondary.opacity(0.12))
                .frame(maxWidth: .infinity)
                .frame(height: 18)
            if pin.type != "future" {
                RoundedRectangle(cornerRadius: 6, style: .continuous)
                    .fill(Color.secondary.opacity(0.09))
                    .frame(width: 180, height: 16)
            }
        }
        .accessibilityHidden(true)
    }

    private static let binarySideLabels: Set<String> = ["yes", "no"]

    static func isBinarySideLabel(_ name: String) -> Bool {
        binarySideLabels.contains(name.trimmingCharacters(in: .whitespacesAndNewlines).lowercased())
    }

    static func settledWinnerLabel(for futures: FeedFuturesData) -> String? {
        guard SettledQuote.isSettled(futures.status),
              let rawWinner = futures.winner?.trimmingCharacters(in: .whitespacesAndNewlines),
              !rawWinner.isEmpty else {
            return nil
        }
        return rawWinner
    }

    /// Top 2 or 3 options to draw for a pinned market (#13771 / Decision 710: A & Decision 659):
    /// a pinned card shows the whole market (both options for Yes/No, or top 2-3 for multi-option
    /// and ladder markets) and never renders a single row labelled `"Yes"` or `"No"` by itself.
    /// Settled markets with a known winner display the settled winner result instead of unpriced rows.
    static func displayedOptions(for futures: FeedFuturesData) -> [FeedFuturesOutcome] {
        if settledWinnerLabel(for: futures) != nil {
            return []
        }
        var rows = Array(FuturesCardView(futures: futures).displayedOutcomes.rows.filter { $0.probability != nil }.prefix(3))
        if rows.isEmpty, let fallback = futures.topOutcomes?.first, fallback.probability != nil {
            rows = [fallback]
        }
        if rows.count == 1, isBinarySideLabel(rows[0].name) {
            let only = rows[0]
            let lower = only.name.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
            let partnerName = lower == "yes" ? "No" : "Yes"
            if let prob = only.probability {
                let partnerProb = max(0.0, min(1.0, 1.0 - prob))
                let isYesOnly = (lower == "yes")
                let orderedProbs = isYesOnly ? [prob, partnerProb] : [partnerProb, prob]
                let fitted = renderedCardPercents(orderedProbs)
                var adjustedOnly = only
                if adjustedOnly.renderedPercent == nil {
                    let onlyIdx = isYesOnly ? 0 : 1
                    adjustedOnly.renderedPercent = fitted.indices.contains(onlyIdx) ? fitted[onlyIdx] : renderedPercent(prob)
                }
                var partner = FeedFuturesOutcome(
                    id: -abs(only.id == 0 ? 1 : only.id),
                    name: partnerName,
                    probability: partnerProb,
                    rank: 2,
                    movement: nil
                )
                let partnerIdx = isYesOnly ? 1 : 0
                partner.renderedPercent = fitted.indices.contains(partnerIdx) ? fitted[partnerIdx] : renderedPercent(partnerProb)
                return isYesOnly ? [adjustedOnly, partner] : [partner, adjustedOnly]
            }
            // Priceless single Yes/No outcome: withhold bare solitary side row.
            return []
        }
        if rows.count == 2 {
            let n0 = rows[0].name.trimmingCharacters(in: .whitespacesAndNewlines)
            let n1 = rows[1].name.trimmingCharacters(in: .whitespacesAndNewlines)
            let l0 = n0.lowercased()
            let l1 = n1.lowercased()
            let p0 = rows[0].probability ?? 0
            let p1 = rows[1].probability ?? 0
            if (l0 == "yes" && l1 == "no") || (l0 == "no" && l1 == "yes") {
                if l0 == "no" { rows = [rows[1], rows[0]] }
            } else if isBinarySideLabel(n0) || isBinarySideLabel(n1) {
                // Non-standard pair falls back to likelier first, preserving order on ties.
                if p1 > p0 { rows = [rows[1], rows[0]] }
            } else if isComplementPair([p0, p1]), p1 > p0 {
                rows = [rows[1], rows[0]]
            }
        }
        return rows
    }

    @ViewBuilder
    private func unframedMarketContent(_ futures: FeedFuturesData) -> some View {
        Group {
            if MyStuffPinnedSlotLayout14337.usesExpandedMarketPreview(for: pin),
               futures.previewOutcomeLimit != nil {
                FuturesCardView(futures: futures)
            } else {
                marketSlotBody(futures)
            }
        }
        .padding(.horizontal, 14)
        .padding(.vertical, 8)
    }

    @ViewBuilder
    private func marketSlotBody(_ futures: FeedFuturesData) -> some View {
        let winnerLabel = Self.settledWinnerLabel(for: futures)
        let rows = Self.displayedOptions(for: futures)
        let badge = FuturesCardView.cardFaceSourceBadge(for: futures)
        let namesWrap = dynamicTypeSize >= .xxxLarge
        VStack(alignment: .leading, spacing: 6) {
            HStack(spacing: 6) {
                Text(futures.sportName ?? "Market")
                    .font(.caption)
                    .foregroundStyle(DS.textSecondaryReadable)
                    .lineLimit(1)
                if let badge {
                    Text(badge)
                        .font(.caption2)
                        .foregroundStyle(DS.textSecondaryReadable)
                        .lineLimit(1)
                }
                Spacer(minLength: 4)
                PinButton(type: "future", id: futures.id, compact: true)
            }

            Text(futures.name)
                .font(.subheadline.weight(.semibold))
                .foregroundStyle(.primary)
                .lineLimit(namesWrap ? nil : 2)
                .multilineTextAlignment(.leading)
                .fixedSize(horizontal: false, vertical: true)

            if let winner = winnerLabel {
                let wonText = FuturesRungDisplay.value(
                    isWinner: true,
                    marketResolved: true,
                    probability: nil
                )?.text ?? OutcomeVerdict.won.label
                let nameView = Text(winner)
                    .font(.subheadline.weight(.semibold))
                    .foregroundStyle(.primary)
                    .lineLimit(namesWrap ? 2 : 1)
                    .fixedSize(horizontal: false, vertical: namesWrap)
                let wonView = Text(wonText)
                    .font(.subheadline.weight(.semibold))
                    .foregroundStyle(colorScheme == .dark ? DS.emerald : DS.greenReadable)
                    .lineLimit(1)
                if namesWrap {
                    VStack(alignment: .leading, spacing: 2) {
                        nameView
                        wonView
                    }
                    .frame(maxWidth: .infinity, alignment: .leading)
                } else {
                    HStack(alignment: .firstTextBaseline, spacing: 8) {
                        nameView
                        Spacer(minLength: 8)
                        wonView
                    }
                }
            } else if !rows.isEmpty {
                VStack(alignment: .leading, spacing: 4) {
                    ForEach(rows) { outcome in
                        pinnedOutcomeRow(outcome, in: futures, namesWrap: namesWrap)
                    }
                }
            } else {
                Text(ExternalSurfaceProbabilityFormat.missingProbabilityText)
                    .font(.caption)
                    .foregroundStyle(DS.textSecondaryReadable)
                    .lineLimit(1)
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
    }

    @ViewBuilder
    private func pinnedOutcomeRow(
        _ outcome: FeedFuturesOutcome,
        in futures: FeedFuturesData,
        namesWrap: Bool
    ) -> some View {
        let labelView = Text(outcome.name)
            .font(.subheadline)
            .foregroundStyle(.primary)
            .lineLimit(namesWrap ? 2 : 1)
            .fixedSize(horizontal: false, vertical: namesWrap)

        if namesWrap {
            VStack(alignment: .leading, spacing: 2) {
                labelView
                pinnedOutcomeValue(outcome, in: futures)
            }
            .frame(maxWidth: .infinity, alignment: .leading)
        } else {
            HStack(alignment: .firstTextBaseline, spacing: 8) {
                labelView
                Spacer(minLength: 8)
                pinnedOutcomeValue(outcome, in: futures)
            }
        }
    }

    @ViewBuilder
    private func pinnedOutcomeValue(_ outcome: FeedFuturesOutcome, in futures: FeedFuturesData) -> some View {
        let outcomeDisplay = FuturesRungDisplay.value(
            isWinner: outcome.isWinner,
            resolutionSource: outcome.resolutionSource,
            marketResolved: futures.status == "resolved",
            probability: outcome.probability,
            renderedPercent: outcome.renderedPercent
        )
        if let verdict = outcomeDisplay?.verdict {
            Text(verdict.label)
                .font(.subheadline.weight(.semibold))
                .foregroundStyle(
                    verdict == .won
                        ? (colorScheme == .dark ? DS.emerald : DS.greenReadable)
                        : DS.textSecondaryReadable
                )
                .lineLimit(1)
        } else if let prob = outcome.probability {
            HStack(spacing: 4) {
                Text(outcomeDisplay?.text ?? formatProbability(prob, renderedPercent: outcome.renderedPercent))
                    .font(.subheadline.weight(.bold).monospacedDigit())
                    .foregroundStyle(.primary)
                    .lineLimit(1)
                    .fixedSize(horizontal: true, vertical: false)
                if let mark = SourceMarkButton(
                    outcome.sourceMark ?? futures.sourceMark,
                    number: prob,
                    renderedPercent: outcome.renderedPercent,
                    subject: outcome.name,
                    subtitle: futures.name,
                    numberSize: 15,
                    compactRow: true
                ) {
                    mark.buttonStyle(.borderless)
                }
            }
        } else {
            Text("—")
                .font(.subheadline.weight(.bold).monospacedDigit())
                .foregroundStyle(DS.textSecondaryReadable)
        }
    }

    @ViewBuilder
    private func fallbackSlotBody(isFailed: Bool) -> some View {
        let metadata: PinMetadata = isFailed ? .failed : .unavailable
        let accentColor = colorScheme == .dark ? DS.emerald : DS.greenReadable
        VStack(alignment: .leading, spacing: 4) {
            Text(pin.displayTitle(for: metadata))
                .font(.subheadline.weight(.semibold))
                .foregroundStyle(.primary)
                .lineLimit(pin.type == "future" && !dynamicTypeSize.isAccessibilitySize ? 1 : 2)
                .multilineTextAlignment(.leading)
                .fixedSize(horizontal: false, vertical: true)

            Text(isFailed ? "Couldn't load this pin." : "You can remove this pin.")
                .font(.caption)
                .foregroundStyle(DS.textSecondaryReadable)
                .lineLimit(dynamicTypeSize.isAccessibilitySize ? 2 : 1)
                .fixedSize(horizontal: false, vertical: true)

            Spacer(minLength: 0)

            HStack(spacing: 12) {
                if isFailed {
                    Button(action: onRetry) {
                        Text("Try again")
                            .font(.subheadline.weight(.semibold))
                            .foregroundStyle(accentColor)
                            .padding(.horizontal, 12)
                            .frame(minHeight: 44)
                            .background(Capsule().fill(accentColor.opacity(0.12)))
                    }
                    .buttonStyle(.plain)
                    .accessibilityIdentifier("pinnedFallback.retry.\(pin.id)")
                }
                Spacer(minLength: 4)
                Button(action: onRemove) {
                    Text("Remove")
                        .font(.subheadline.weight(.semibold))
                        .foregroundStyle(DS.textSecondaryReadable)
                        .padding(.horizontal, 10)
                        .frame(minHeight: 44)
                }
                .buttonStyle(.plain)
                .accessibilityLabel(pin.removeLabel(for: metadata))
                .accessibilityIdentifier("pinnedFallback.remove.\(pin.id)")
            }
        }
    }
}

/// Subscribes to `SavedPinContentViewModel` updates inside the `Pinned` section
/// so optional test callers of `MyStuffLandingView295A` without `pinContent` still compile unchanged.
struct MyStuffPinnedLiveObserver14337<Content: View>: View {
    @ObservedObject var pinContent: SavedPinContentViewModel
    let contentBuilder: ([SavedPin: SavedPinContent]) -> Content

    init(
        pinContent: SavedPinContentViewModel,
        @ViewBuilder content: @escaping ([SavedPin: SavedPinContent]) -> Content
    ) {
        self.pinContent = pinContent
        self.contentBuilder = content
    }

    var body: some View {
        contentBuilder(pinContent.content)
    }
}
