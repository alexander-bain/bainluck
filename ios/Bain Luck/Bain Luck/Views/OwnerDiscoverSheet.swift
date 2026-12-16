import SwiftUI

/// Presented only from the owner's row inside the shared inbox.
struct OwnerDiscoverSheet: View {
    @EnvironmentObject private var auth: AuthManager
    @Environment(\.scenePhase) private var phase
    @Environment(\.dismiss) private var dismiss
    @StateObject private var review = OwnerDiscoverReview()
    @State private var tracked = false

    private var owner: Bool {
        auth.user?.id != nil && auth.accessLevel == "owner" && auth.isListedLabeler && review.currentSession
    }

    var body: some View {
        NavigationStack {
            ScrollView {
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
                                              skip: { review.skip(marketId: card.id, owner: owner) }) { verdict, reason in
                                Task { await review.answer(verdict, marketId: card.id, reason: reason, owner: owner) }
                            }
                        } else if let round = review.round {
                            OwnerDiscoverSummary(empty: round.items.isEmpty, answered: review.answered,
                                                 skipped: review.index - review.answered, hidden: review.hidden,
                                                 counts: review.counts)
                            if review.counts == nil {
                                Button("Refresh totals") { Task { await review.refreshCounts(owner: owner) } }
                            }
                            startButton("Start a new round")
                        } else {
                            OwnerDiscoverGuide()
                            startButton("Start round")
                        }
                        if review.index > 0 && review.error == nil {
                            let step = review.index
                            Button { Task { await review.undo(step: step, owner: owner) } } label: {
                                Label("Undo", systemImage: "arrow.uturn.backward")
                                    .frame(maxWidth: .infinity, minHeight: 44)
                            }
                            .accessibilityIdentifier("discover-undo")
                        }
                    }
                    .disabled(review.busy)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .padding()
                }
            }
            .id("\(review.index)-\(review.current?.id ?? 0)-\(review.stopped)")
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
        .privacySensitive()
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
        VStack(alignment: .leading, spacing: 16) {
            meaning("Love", "Put this near the top.")
            meaning("Fine", "Worth showing, just not a highlight.")
            meaning("Bad", "Rank it lower. You can add a reason.")
            meaning("Kill", "Hide this card from everyone.")
        }
        .padding(16)
        .background(Color.cardBackground, in: RoundedRectangle(cornerRadius: 14))
        Text("Skip leaves a card unjudged. Undo takes back your last choice. Tap Finish to stop after any card.")
            .font(.subheadline).foregroundStyle(DS.textSecondaryReadable)
    }

    private func meaning(_ title: String, _ detail: String) -> some View {
        VStack(alignment: .leading, spacing: 3) {
            Text(title).font(.headline)
            Text(detail).font(.subheadline).foregroundStyle(DS.textSecondaryReadable)
        }
        .fixedSize(horizontal: false, vertical: true)
        .frame(maxWidth: .infinity, alignment: .leading)
        .accessibilityElement(children: .combine)
    }
}

struct OwnerDiscoverCard: View {
    let card: OwnerDiscoverRound.Card
    let position: Int
    let total: Int
    let skip: () -> Void
    let answer: (DiscoverVerdict, DiscoverBadReason?) -> Void
    @State private var addingReason = false
    @State private var confirmingKill = false
    @Environment(\.dynamicTypeSize) private var size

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
            if confirmingKill {
                OwnerDiscoverConfirmation(card: card, cancel: { confirmingKill = false }) {
                    answer(.kill, nil)
                }
            } else if addingReason {
                Text("Why is this bad?").font(.headline)
                LazyVGrid(columns: Array(repeating: GridItem(.flexible()), count: size.isAccessibilitySize ? 1 : 2)) {
                    ForEach(DiscoverBadReason.allCases, id: \.self) { reason in
                        Button { answer(.bad, reason) } label: {
                            Text(reason.title).fixedSize(horizontal: false, vertical: true)
                                .frame(maxWidth: .infinity, minHeight: 44)
                        }
                        .buttonStyle(.bordered)
                    }
                }
                HStack {
                    Button("Back") { addingReason = false }.frame(minHeight: 44)
                    Spacer()
                    Button("Skip reason") { answer(.bad, nil) }.frame(minHeight: 44)
                }
            } else {
                let layout = size.isAccessibilitySize ? AnyLayout(VStackLayout()) : AnyLayout(HStackLayout())
                layout {
                    choice("Love") { answer(.love, nil) }
                    choice("Fine") { answer(.fine, nil) }
                    choice("Bad") { addingReason = true }
                }
                HStack {
                    Button("Skip", action: skip).frame(minHeight: 44)
                    Spacer()
                    Button("Kill", role: .destructive) { confirmingKill = true }.frame(minHeight: 44)
                        .accessibilityHint(card.hideQuestion)
                }
            }
        }

    }

    private func choice(_ title: String, action: @escaping () -> Void) -> some View {
        Button(action: action) {
            Text(title).frame(maxWidth: .infinity, minHeight: 44)
        }
        .buttonStyle(.bordered)
    }
}

struct OwnerDiscoverConfirmation: View {
    let card: OwnerDiscoverRound.Card
    let cancel: () -> Void
    let confirm: () -> Void

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            Text(card.hideQuestion).font(.headline)
            Text(card.name).fixedSize(horizontal: false, vertical: true)
            Button("Cancel", role: .cancel, action: cancel).frame(minHeight: 44)
            Button("Hide from everyone", role: .destructive, action: confirm)
                .frame(minHeight: 44)
                .buttonStyle(.bordered)
        }
    }
}

struct OwnerDiscoverSummary: View {
    let empty: Bool
    let answered: Int
    let skipped: Int
    let hidden: Int
    let counts: OwnerDiscoverCounts?

    var body: some View {
        Text(empty ? "No fresh cards right now" : "Your round").font(.title2.bold())
        Text("Your judgments help rank Discover cards. Kill hides a card from everyone.")
        VStack(spacing: 12) {
            LabeledContent("Answered", value: answered.formatted())
            LabeledContent("Skipped", value: skipped.formatted())
            LabeledContent("Cards hidden", value: hidden.formatted())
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
