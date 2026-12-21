import SwiftUI

struct TasteArenaView: View {
    @StateObject private var model = TasteArenaViewModel()
    @Environment(\.dismiss) private var dismiss
    @State private var showOwnerSheet = false

    var body: some View {
        NavigationStack {
            ScrollView {
                VStack(spacing: 12) {
                    if let clover = model.clover {
                        CloverCompanionView(
                            clover: clover,
                            wallet: model.wallet,
                            xpPulse: model.xpPulse,
                            walletPulseCents: model.walletPulseCents,
                            stageUp: model.didStageUp
                        )
                    }

                    Text("Play both cards, pick which one is better, earn \(TasteArenaFormatting.usd(model.wallet?.rateCents ?? 25)) a duel.")
                        .font(.caption)
                        .foregroundStyle(DS.textSecondaryReadable)
                        .frame(maxWidth: .infinity, alignment: .leading)

                    if let error = model.errorMessage {
                        Text(error)
                            .font(.caption.weight(.medium))
                            .foregroundStyle(DS.danger)
                            .padding(10)
                            .frame(maxWidth: .infinity, alignment: .leading)
                            .background(DS.danger.opacity(0.1), in: RoundedRectangle(cornerRadius: 8))
                    }

                    if model.loading && model.currentDuel == nil {
                        ProgressView("Dealing your next duel…")
                            .padding(.vertical, 40)
                    } else if let duel = model.currentDuel {
                        duelCardView(
                            side: "A",
                            card: duel.cardA,
                            guess: model.guessA,
                            revealedOptions: model.turnResult?.optionsA,
                            actualPct: model.turnResult?.actualA,
                            revealLine: model.turnResult?.revealLineA,
                            accuracyPts: model.turnResult?.accuracyAPts,
                            onGuess: { model.setGuessA($0) }
                        )

                        duelCardView(
                            side: "B",
                            card: duel.cardB,
                            guess: model.guessB,
                            revealedOptions: model.turnResult?.optionsB,
                            actualPct: model.turnResult?.actualB,
                            revealLine: model.turnResult?.revealLineB,
                            accuracyPts: model.turnResult?.accuracyBPts,
                            onGuess: { model.setGuessB($0) }
                        )

                        verdictPanel
                    }
                }
                .padding(14)
            }
            .background(DS.surface.ignoresSafeArea())
            .navigationTitle("Taste Arena")
            #if os(iOS)
            .navigationBarTitleDisplayMode(.inline)
            #endif
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    Button("Done") { dismiss() }
                }
                if model.canGoBack {
                    ToolbarItem(placement: .navigation) {
                        Button {
                            Task { await model.goBackToPreviousDuel() }
                        } label: {
                            Label("Back", systemImage: "arrow.uturn.backward")
                        }
                        .accessibilityIdentifier("taste-arena-back-toolbar")
                    }
                }
                if model.isOwner {
                    ToolbarItem(placement: .primaryAction) {
                        Button("Impact & Helpers") {
                            showOwnerSheet = true
                            Task { await model.loadOwnerOverview() }
                        }
                    }
                }
            }
            .task {
                if model.currentDuel == nil {
                    await model.loadInitial()
                }
            }
            .sheet(isPresented: $showOwnerSheet) {
                OwnerArenaSheet(model: model)
            }
        }
    }

    private func duelCardView(
        side: String,
        card: TasteArenaDuelCard,
        guess: TasteArenaGuessValue?,
        revealedOptions: [TasteArenaRevealedOption]?,
        actualPct: Int?,
        revealLine: String?,
        accuracyPts: Int?,
        onGuess: @escaping (TasteArenaGuessValue) -> Void
    ) -> some View {
        let isRevealed = revealedOptions != nil

        return VStack(alignment: .leading, spacing: 10) {
            HStack {
                Text("CARD \(side)")
                    .font(.system(size: 10, weight: .semibold))
                    .padding(.horizontal, 7)
                    .padding(.vertical, 3)
                    .background(DS.trackBg, in: RoundedRectangle(cornerRadius: 5))
                    .foregroundStyle(DS.textSecondaryReadable)
                Spacer()
                Text("\(card.category) · \(card.dateLine)")
                    .font(.caption2)
                    .foregroundStyle(DS.textSecondaryReadable)
            }

            Text(card.title)
                .font(.subheadline.weight(.semibold))
                .foregroundStyle(DS.textPrimary)

            if card.isBinary {
                HStack(spacing: 6) {
                    ForEach(TasteArenaFormatting.binaryGuessChips, id: \.self) { pct in
                        let selected = guess == .percent(pct)
                        Button {
                            onGuess(.percent(pct))
                        } label: {
                            Text("\(pct)%")
                                .font(.caption.weight(.semibold))
                                .monospacedDigit()
                                .frame(maxWidth: .infinity, minHeight: 36)
                                .background(selected ? DS.emerald : DS.trackBg, in: RoundedRectangle(cornerRadius: 7))
                                .foregroundStyle(selected ? Color.white : DS.textPrimary)
                        }
                        .buttonStyle(.plain)
                        .disabled(isRevealed || model.submitting)
                    }
                }

                if let actualPct {
                    VStack(alignment: .leading, spacing: 6) {
                        HStack(alignment: .firstTextBaseline) {
                            Text("\(actualPct)%")
                                .font(.title2.bold())
                                .monospacedDigit()
                                .foregroundStyle(DS.textPrimary)
                            Spacer()
                            if let pts = accuracyPts {
                                let label = pts <= 8 ? "Spot on" : pts <= 20 ? "Close" : "Plot twist"
                                Text("\(label) · \(pts) pts off")
                                    .font(.caption2.weight(.semibold))
                                    .monospacedDigit()
                                    .padding(.horizontal, 7)
                                    .padding(.vertical, 3)
                                    .background((pts <= 8 ? DS.kalshiGreen : DS.amber).opacity(0.15), in: RoundedRectangle(cornerRadius: 6))
                                    .foregroundStyle(pts <= 8 ? DS.kalshiGreen : DS.amber)
                            }
                        }

                        GeometryReader { geo in
                            ZStack(alignment: .leading) {
                                Capsule().fill(DS.trackBg)
                                Capsule()
                                    .fill(DS.emerald)
                                    .frame(width: geo.size.width * max(0.02, Double(actualPct) / 100.0))
                                    .animation(.easeOut(duration: 0.4), value: actualPct)
                            }
                        }
                        .frame(height: 8)

                        if let revealLine {
                            Text(revealLine)
                                .font(.caption)
                                .foregroundStyle(DS.textSecondaryReadable)
                        }
                    }
                }
            } else {
                VStack(spacing: 6) {
                    ForEach(card.options) { option in
                        let selected = guess == .contender(option.label)
                        let pct = revealedOptions?.first(where: { $0.label == option.label })?.pct
                        Button {
                            onGuess(.contender(option.label))
                        } label: {
                            ZStack(alignment: .leading) {
                                if let pct {
                                    GeometryReader { geo in
                                        RoundedRectangle(cornerRadius: 8)
                                            .fill(DS.emerald.opacity(0.16))
                                            .frame(width: geo.size.width * max(0.04, Double(pct) / 100.0))
                                            .animation(.easeOut(duration: 0.4), value: pct)
                                    }
                                }
                                HStack {
                                    Text(option.label)
                                        .font(.caption.weight(.medium))
                                        .foregroundStyle(DS.textPrimary)
                                    Spacer()
                                    if let pct {
                                        Text("\(pct)%")
                                            .font(.caption.weight(.bold))
                                            .monospacedDigit()
                                            .foregroundStyle(DS.textPrimary)
                                    } else if selected {
                                        Text("Picked")
                                            .font(.caption2.weight(.semibold))
                                            .foregroundStyle(DS.emeraldDark)
                                    }
                                }
                                .padding(.horizontal, 10)
                                .padding(.vertical, 9)
                            }
                            .background(selected ? DS.emerald.opacity(0.12) : DS.trackBg, in: RoundedRectangle(cornerRadius: 8))
                            .overlay(
                                RoundedRectangle(cornerRadius: 8)
                                    .stroke(selected ? DS.emerald : DS.border, lineWidth: 1)
                            )
                        }
                        .buttonStyle(.plain)
                        .disabled(isRevealed || model.submitting)
                    }
                }

                if let revealLine {
                    Text(revealLine)
                        .font(.caption)
                        .foregroundStyle(DS.textSecondaryReadable)
                }
            }
        }
        .padding(14)
        .background(DS.cardBg, in: RoundedRectangle(cornerRadius: 10))
        .overlay(RoundedRectangle(cornerRadius: 10).stroke(DS.border, lineWidth: 1))
    }

    private var verdictPanel: some View {
        let verdictLocked = model.turnResult != nil && !model.isRevising

        return VStack(alignment: .leading, spacing: 10) {
            HStack(spacing: 8) {
                if model.canGoBack {
                    Button {
                        Task { await model.goBackToPreviousDuel() }
                    } label: {
                        Label("Back", systemImage: "arrow.uturn.backward")
                            .font(.caption.weight(.semibold))
                            .padding(.horizontal, 10)
                            .padding(.vertical, 6)
                            .background(DS.trackBg, in: Capsule())
                            .overlay(Capsule().stroke(DS.border, lineWidth: 1))
                            .foregroundStyle(DS.textPrimary)
                    }
                    .buttonStyle(.plain)
                    .accessibilityIdentifier("taste-arena-back")
                }

                Text(
                    model.isRevising
                        ? "Changed your mind? Pick a new verdict"
                        : model.turnResult == nil
                            ? "Which card belongs higher on Discover?"
                            : (model.turnResult?.revised == true ? "Verdict updated" : "Round saved & revealed")
                )
                .font(.subheadline.weight(.semibold))
                .foregroundStyle(DS.textPrimary)

                Spacer(minLength: 0)

                if let res = model.turnResult, !model.isRevising {
                    Text(
                        res.revised == true
                            ? (res.xpGained != 0
                                ? "Updated · \(res.xpGained > 0 ? "+" : "")\(res.xpGained) XP · no extra charge"
                                : "Updated · no extra charge")
                            : "+\(res.xpGained) XP · +\(TasteArenaFormatting.usd(res.earnedCents))"
                    )
                    .font(.caption2.weight(.bold))
                    .monospacedDigit()
                    .foregroundStyle(DS.kalshiGreen)
                }
            }

            LazyVGrid(columns: [GridItem(.flexible()), GridItem(.flexible())], spacing: 8) {
                ForEach(TasteArenaFormatting.verdictOptions, id: \.value) { option in
                    let active = model.selectedVerdict == option.value
                    let isPrior = model.isRevising && model.priorVerdict == option.value
                    Button {
                        Task { await model.submitVerdict(option.value) }
                    } label: {
                        HStack(spacing: 6) {
                            Text(option.label)
                                .font(.caption.weight(.semibold))
                            if isPrior {
                                Text("PRIOR")
                                    .font(.system(size: 8, weight: .bold))
                                    .padding(.horizontal, 5)
                                    .padding(.vertical, 2)
                                    .background(DS.emerald, in: Capsule())
                                    .foregroundStyle(Color.white)
                            }
                        }
                        .frame(maxWidth: .infinity, minHeight: 44)
                        .background(
                            active
                                ? (model.isRevising ? DS.emerald.opacity(0.16) : DS.emerald)
                                : DS.trackBg,
                            in: RoundedRectangle(cornerRadius: 8)
                        )
                        .overlay(
                            RoundedRectangle(cornerRadius: 8)
                                .stroke(isPrior ? DS.emerald : Color.clear, lineWidth: 1.5)
                        )
                        .foregroundStyle(active && !model.isRevising ? Color.white : DS.textPrimary)
                    }
                    .buttonStyle(.plain)
                    .disabled(model.submitting || verdictLocked)
                }
            }

            ScrollView(.horizontal, showsIndicators: false) {
                HStack(spacing: 6) {
                    ForEach(TasteArenaFormatting.issueTagOptions, id: \.value) { tag in
                        let active = model.selectedTags.contains(tag.value)
                        Button {
                            model.toggleIssueTag(tag.value)
                        } label: {
                            Text(tag.label)
                                .font(.caption2.weight(.medium))
                                .padding(.horizontal, 10)
                                .padding(.vertical, 6)
                                .background(active ? DS.amber.opacity(0.2) : DS.cardBg, in: Capsule())
                                .overlay(Capsule().stroke(active ? DS.amber : DS.border, lineWidth: 1))
                                .foregroundStyle(DS.textPrimary)
                        }
                        .buttonStyle(.plain)
                        .disabled(model.submitting || verdictLocked)
                    }
                }
            }

            if model.turnResult != nil {
                Button {
                    Task { await model.loadNextDuel() }
                } label: {
                    Text("Next duel →")
                        .font(.subheadline.weight(.semibold))
                        .frame(maxWidth: .infinity, minHeight: 44)
                        .background(DS.emerald, in: RoundedRectangle(cornerRadius: 8))
                        .foregroundStyle(Color.white)
                }
                .buttonStyle(.plain)
            }
        }
        .padding(14)
        .background(DS.cardBg, in: RoundedRectangle(cornerRadius: 10))
        .overlay(RoundedRectangle(cornerRadius: 10).stroke(DS.border, lineWidth: 1))
    }
}

private struct OwnerArenaSheet: View {
    @ObservedObject var model: TasteArenaViewModel
    @Environment(\.dismiss) private var dismiss

    var body: some View {
        NavigationStack {
            List {
                if let error = model.overviewError {
                    Text(error).foregroundStyle(DS.danger)
                }
                if let overview = model.ownerOverview {
                    Section("How Grades Power Bain Luck") {
                        LabeledContent("Open markets") {
                            Text("\(overview.impact.pipelineCounts["open_markets"] ?? 0)").monospacedDigit()
                        }
                        LabeledContent("Arena duels") {
                            Text("\(overview.impact.duelsCompleted)").monospacedDigit()
                        }
                        LabeledContent("Total grades") {
                            Text("\(overview.impact.totalGrades)").monospacedDigit()
                        }
                        if let surprise = overview.impact.meanSurprisePts {
                            LabeledContent("Mean surprise") {
                                Text(String(format: "%.1f pts", surprise)).monospacedDigit()
                            }
                        }
                    }

                    Section("Helpers & Payouts") {
                        ForEach(overview.helpers) { helper in
                            VStack(alignment: .leading, spacing: 8) {
                                HStack {
                                    VStack(alignment: .leading, spacing: 2) {
                                        Text(helper.displayName).font(.subheadline.weight(.semibold))
                                        Text("\(helper.duelsToday) today · \(helper.duelsTotal) total · \(helper.attentivenessPct)% attentive")
                                            .font(.caption2)
                                            .monospacedDigit()
                                            .foregroundStyle(DS.textSecondaryReadable)
                                    }
                                    Spacer()
                                    Text(TasteArenaFormatting.usd(helper.unpaidBalanceCents))
                                        .font(.subheadline.bold())
                                        .monospacedDigit()
                                }

                                HStack(spacing: 8) {
                                    ForEach([15, 25, 50], id: \.self) { cents in
                                        Button(TasteArenaFormatting.usd(cents)) {
                                            Task { await model.updateHelperRate(userId: helper.userId, rateCents: cents) }
                                        }
                                        .buttonStyle(.bordered)
                                        .tint(helper.rateCents == cents ? DS.emerald : DS.textSecondaryReadable)
                                    }
                                    Spacer()
                                    Button("Mark paid") {
                                        Task {
                                            await model.markHelperPaid(
                                                userId: helper.userId,
                                                amountCents: helper.unpaidBalanceCents
                                            )
                                        }
                                    }
                                    .buttonStyle(.borderedProminent)
                                    .tint(DS.emerald)
                                    .disabled(helper.unpaidBalanceCents <= 0)
                                }
                            }
                            .padding(.vertical, 4)
                        }
                    }
                } else if model.overviewLoading {
                    ProgressView("Loading overview…")
                }
            }
            .navigationTitle("Impact & Helpers")
            .toolbar {
                ToolbarItem(placement: .confirmationAction) {
                    Button("Done") { dismiss() }
                }
            }
        }
    }
}
