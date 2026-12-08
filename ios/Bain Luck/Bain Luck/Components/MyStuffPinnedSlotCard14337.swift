import SwiftUI

/// Fixed-height card slot for a saved pin in My Stuff (#14337).
/// Every state (`.loading`, `.event`, `.market`, `.unavailable`, `.failed`) shares
/// the exact height returned by `MyStuffPinnedSlotLayout14337.slotHeight(for:)`
/// so cards below Pinned move `0.0 pt` when pin content loads, times out, or fails.
struct MyStuffPinnedSlotCard14337: View {
    let pin: SavedPin
    let state: MyStuffPinnedSlotState14337
    let cardSurface: Color
    let cardBorder: Color
    let onOpenEvent: (Int) -> Void
    let onOpenMarket: (Int) -> Void
    let onRetry: () -> Void
    let onRemove: () -> Void

    @Environment(\.dynamicTypeSize) private var dynamicTypeSize
    @Environment(\.colorScheme) private var colorScheme

    private var slotHeight: CGFloat {
        MyStuffPinnedSlotLayout14337.slotHeight(for: pin, dynamicTypeSize: dynamicTypeSize)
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
                    .frame(maxWidth: .infinity, minHeight: slotHeight, maxHeight: slotHeight, alignment: .center)
                    .background(RoundedRectangle(cornerRadius: 14, style: .continuous).fill(cardSurface))
                    .overlay(RoundedRectangle(cornerRadius: 14, style: .continuous).stroke(cardBorder, lineWidth: 1))
                    .clipShape(RoundedRectangle(cornerRadius: 14, style: .continuous))
                }
                .buttonStyle(.plain)

            case .market(let futures):
                Button {
                    onOpenMarket(futures.id)
                } label: {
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
                    .frame(maxWidth: .infinity, minHeight: slotHeight, maxHeight: slotHeight, alignment: .center)
                    .background(RoundedRectangle(cornerRadius: 14, style: .continuous).fill(cardSurface))
                    .overlay(RoundedRectangle(cornerRadius: 14, style: .continuous).stroke(cardBorder, lineWidth: 1))
                    .clipShape(RoundedRectangle(cornerRadius: 14, style: .continuous))
                }
                .buttonStyle(.plain)

            case .loading:
                loadingSlotBody
                    .padding(.horizontal, 14)
                    .padding(.vertical, 10)
                    .frame(maxWidth: .infinity, minHeight: slotHeight, maxHeight: slotHeight, alignment: .center)
                    .background(RoundedRectangle(cornerRadius: 14, style: .continuous).fill(cardSurface))
                    .overlay(RoundedRectangle(cornerRadius: 14, style: .continuous).stroke(cardBorder, lineWidth: 1))
                    .clipShape(RoundedRectangle(cornerRadius: 14, style: .continuous))
                    .accessibilityElement(children: .combine)
                    .accessibilityLabel(pin.type == "event" ? "Loading pinned game" : "Loading pinned market")

            case .unavailable:
                fallbackSlotBody(isFailed: false)
                    .padding(.horizontal, 14)
                    .padding(.vertical, 8)
                    .frame(maxWidth: .infinity, minHeight: slotHeight, maxHeight: slotHeight, alignment: .center)
                    .background(RoundedRectangle(cornerRadius: 14, style: .continuous).fill(cardSurface))
                    .overlay(RoundedRectangle(cornerRadius: 14, style: .continuous).stroke(cardBorder, lineWidth: 1))
                    .clipShape(RoundedRectangle(cornerRadius: 14, style: .continuous))
                    .accessibilityIdentifier("pinnedFallback.\(pin.id)")

            case .failed:
                fallbackSlotBody(isFailed: true)
                    .padding(.horizontal, 14)
                    .padding(.vertical, 8)
                    .frame(maxWidth: .infinity, minHeight: slotHeight, maxHeight: slotHeight, alignment: .center)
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

    @ViewBuilder
    private func marketSlotBody(_ futures: FeedFuturesData) -> some View {
        let sorted = futures.topOutcomes ?? []
        let leader = sorted.first(where: { $0.probability != nil }) ?? sorted.first
        let badge = FuturesCardView.cardFaceSourceBadge(for: futures)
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
                .lineLimit(2)
                .multilineTextAlignment(.leading)
                .fixedSize(horizontal: false, vertical: true)

            if let leader {
                HStack(alignment: .firstTextBaseline, spacing: 8) {
                    Text(leader.name)
                        .font(.subheadline)
                        .foregroundStyle(DS.textSecondaryReadable)
                        .lineLimit(1)
                    Spacer(minLength: 8)
                    let leaderDisplay = FuturesRungDisplay.value(
                        isWinner: leader.isWinner,
                        resolutionSource: leader.resolutionSource,
                        marketResolved: futures.status == "resolved",
                        probability: leader.probability,
                        renderedPercent: leader.renderedPercent
                    )
                    if let verdict = leaderDisplay?.verdict {
                        Text(verdict.label)
                            .font(.subheadline.weight(.semibold))
                            .foregroundStyle(
                                verdict == .won
                                    ? (colorScheme == .dark ? DS.emerald : DS.greenReadable)
                                    : DS.textSecondaryReadable
                            )
                            .lineLimit(1)
                    } else if let prob = leader.probability {
                        HStack(spacing: 4) {
                            Text(leaderDisplay?.text ?? formatProbability(prob, renderedPercent: leader.renderedPercent))
                                .font(.title3.weight(.bold).monospacedDigit())
                                .foregroundStyle(.primary)
                                .lineLimit(1)
                                .fixedSize(horizontal: true, vertical: false)
                            if let mark = SourceMarkButton(
                                leader.sourceMark ?? futures.sourceMark,
                                number: prob,
                                renderedPercent: leader.renderedPercent,
                                subject: leader.name,
                                subtitle: futures.name,
                                numberSize: 16,
                                compactRow: true
                            ) {
                                mark.buttonStyle(.borderless)
                            }
                        }
                    } else if let winner = futures.winner, SettledQuote.isSettled(futures.status) {
                        Text(winner)
                            .font(.subheadline.weight(.semibold))
                            .foregroundStyle(colorScheme == .dark ? DS.emerald : DS.greenReadable)
                            .lineLimit(1)
                    }
                }
            }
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
