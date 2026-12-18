import SwiftUI

/// Presented only from the owner's row inside the shared inbox.
struct OwnerDiscoverSheet: View {
    @EnvironmentObject private var auth: AuthManager
    @Environment(\.scenePhase) private var phase
    @Environment(\.dismiss) private var dismiss
    @StateObject private var review: OwnerDiscoverReview
    @State private var tracked = false

    init(skips: OwnerDiscoverReview.Skips) {
        _review = StateObject(wrappedValue: OwnerDiscoverReview(skips: skips))
    }

    #if DEBUG
    init(reviewForTest: OwnerDiscoverReview) {
        _review = StateObject(wrappedValue: reviewForTest)
    }
    #endif

    private var owner: Bool {
        auth.user?.id != nil && auth.accessLevel == "owner" && auth.isListedLabeler && review.currentSession
    }

    private var stepScrollToken: String {
        "\(review.index)-\(review.current?.id ?? 0)-\(review.stopped)"
    }

    var body: some View {
        NavigationStack {
            ScrollViewReader { proxy in
                ScrollView {
                    VStack(alignment: .leading, spacing: 0) {
                        Color.clear
                            .frame(height: 0)
                            .id("owner-discover-top")
                        if owner && phase == .active {
                            VStack(alignment: .leading, spacing: 16) {
                                if let notice = review.notice, review.error == nil {
                                    Label(notice, systemImage: "checkmark.circle")
                                        .font(.subheadline.weight(.medium))
                                }
                                if let error = review.error {
                                    Label(error, systemImage: "exclamationmark.triangle")
                                        .noteReviewPromptTrouble12304()
                                }
                                if let card = review.current, let round = review.round {
                                    OwnerDiscoverCard(card: card, position: review.index + 1, total: round.items.count,
                                                      choices: round.choices, skip: { review.skip(marketId: card.id, owner: owner) }) { verdict in
                                        Task { await review.answer(verdict, marketId: card.id, owner: owner) }
                                    }
                                } else if let round = review.round {
                                    OwnerDiscoverSummary(empty: round.items.isEmpty, answered: review.answered,
                                                         skipped: review.index - review.answered,
                                                         counts: review.counts)
                                    if review.counts == nil {
                                        Button("Refresh totals") { Task { await review.refreshCounts(owner: owner) } }
                                    }
                                    startButton("Start a new round")
                                } else {
                                    OwnerDiscoverGuide()
                                    startButton("Start round")
                                }
                            }
                            .disabled(review.busy)
                            .frame(maxWidth: .infinity, alignment: .leading)
                            .padding()
                            .privacySensitive()
                        }
                    }
                }
                .onChange(of: stepScrollToken) { _, _ in
                    proxy.scrollTo("owner-discover-top", anchor: .top)
                }
            }
            .navigationTitle("Discover cards")
            #if os(iOS)
            .navigationBarTitleDisplayMode(.inline)
            #endif
            .toolbar {
                ToolbarItem(placement: .confirmationAction) {
                    Button(review.current == nil ? "Done" : "Finish") {
                        if review.current != nil { review.stop() } else { dismiss() }
                    }
                    .disabled(review.busy)
                }
            }
            .overlay { if review.busy { ProgressView().padding().background(.regularMaterial, in: Capsule()) } }
        }
        .interactiveDismissDisabled(review.busy || review.current != nil)
        .onAppear {
            guard owner, !tracked else { return }
            tracked = true
            AnalyticsService.trackScreen(name: "labeling_discover_cards", type: "labeling")
        }
    }

    private func startButton(_ title: String) -> some View {
        Button { Task { await review.start(owner: owner) } } label: {
            Text(title).frame(maxWidth: .infinity, minHeight: 44)
        }
        .buttonStyle(.borderedProminent)
        .accessibilityIdentifier("discover-start")
    }
}

struct OwnerDiscoverGuide: View {
    var body: some View {
        Text("What belongs on Discover?").font(.title2.bold())
        Text("Review up to 20 cards from the current feed. Your choices help decide what readers see first.")
        Text("Drop records a grade. It does not remove the card. Skip leaves it ungraded. Tap Finish to stop after any card.")
    }
}

struct OwnerDiscoverCard: View {
    let card: OwnerDiscoverRound.Card
    let position: Int
    let total: Int
    let choices: [OwnerDiscoverRound.Choice]
    let skip: () -> Void
    let answer: (DiscoverVerdict) -> Void

    private var schedule: String? {
        var parts: [String] = []
        if let date = card.commenceTime?.asDate {
            parts.append("Starts " + date.formatted(date: .abbreviated, time: .shortened))
        }
        if let date = CalendarDeadline.format(card.resolutionDate, style: .monthDayYear) {
            parts.append("Resolves " + date)
        }
        return parts.isEmpty ? nil : parts.joined(separator: " · ")
    }

    private var preview: UnifiedCardPayload14562 {
        return .init(marketId: card.id, title: card.name,
                     headline: card.headline.flatMap { LabelDisplay.hasText($0) && $0 != card.name ? $0 : nil },
                     source: nil, category: card.category.flatMap { LabelDisplay.hasText($0) ? $0 : nil },
                     dateLine: schedule, layout: "bars", previewRows: card.rows, footerNote: nil,
                     probabilityText: nil, outcomes: nil, rulesNote: nil, claimText: nil, issueContext: nil,
                     contextLine: nil, cardA: nil, cardB: nil, whatToCheck: nil)
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            Text("Card \(position) of \(total)").font(.subheadline.weight(.semibold))
                .foregroundStyle(DS.textSecondaryReadable).monospacedDigit()
            UnifiedLabelCard14562(kind: "keep_fix_drop", prompt: card.selectionReason.line, card: preview)
            ForEach(choices, id: \.value) { choice in
                Button { answer(choice.value) } label: {
                    VStack(alignment: .leading, spacing: 3) {
                        Text(choice.label).font(.headline)
                        Text(choice.hint).font(.caption).foregroundStyle(DS.textSecondaryReadable)
                    }
                    .frame(maxWidth: .infinity, minHeight: 44, alignment: .leading)
                    .fixedSize(horizontal: false, vertical: true)
                }
                .buttonStyle(.bordered)
                .accessibilityIdentifier("discover-grade-\(choice.value.rawValue)")
            }
            Button("Skip", action: skip).frame(minHeight: 44)
        }
    }
}

struct OwnerDiscoverSummary: View {
    let empty: Bool
    let answered: Int
    let skipped: Int
    let counts: OwnerDiscoverCounts?

    var body: some View {
        Text(empty ? "No fresh cards right now" : "Your round").font(.title2.bold())
        Text("These grades help us check which cards belong on Discover.")
        VStack(spacing: 12) {
            LabeledContent("Answered", value: answered.formatted())
            LabeledContent("Skipped", value: skipped.formatted())
            Divider()
            if let counts {
                LabeledContent("Discover judgments stored", value: counts.total.formatted())
                LabeledContent("Held back", value: counts.heldBack.formatted())
            } else {
                Text("Discover totals are unavailable.")
            }
        }
        .monospacedDigit()
        .padding(16)
        .background(Color.cardBackground, in: RoundedRectangle(cornerRadius: 14))
    }
}
